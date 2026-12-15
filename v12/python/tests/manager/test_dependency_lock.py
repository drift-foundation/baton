"""Job 03A: worker images install, and check, exactly `requirements.lock`.

Run 162ffca4's worker could not account the required `scans` group because
its image carried Debian's jsonschema while the lock pins 4.26.0. These cases
hold the comparison (`worker/dependency_lock.py`) over simulated inventories,
the runner's and the verifier's message, and every `worker/Dockerfile*`: each
one runs the check as a build step after its last install. No image is built
and no container runs.
"""

import ast
import hashlib
import importlib.util
import io
import json
import pathlib
import re
import shlex
import sys
import tempfile
import unittest
from unittest import mock

from tests.manager import test_worker_packaging as packaging
from tools import parallel_test

DISTRIBUTION = pathlib.Path(__file__).resolve().parents[2]
WORKER = DISTRIBUTION.parent / "worker"
LOCK = DISTRIBUTION / "requirements.lock"

_spec = importlib.util.spec_from_file_location("dependency_lock_under_test", WORKER / "dependency_lock.py")
lock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lock)

LOCKED = {"jsonschema": "4.26.0", "jsonschema-specifications": "2025.9.1", "referencing": "0.37.0",
          "attrs": "26.1.0", "rpds-py": "2026.6.3"}
# What Debian trixie's `python3-jsonschema` brought, as `pip list` would show it.
DEBIAN = {"jsonschema": "4.19.2", "jsonschema_specifications": "2023.12.1", "referencing": "0.36.2",
          "attrs": "25.3.0", "rpds_py": "0.21.0"}


def pip_list(pairs):
    """A simulated `pip list --format=json` read back as an inventory."""
    text = json.dumps([{"name": name, "version": version} for name, version in pairs])
    found = {}
    for one in json.loads(text):
        found.setdefault(one["name"], []).append(one["version"])
    return found


class TheLockIsReadAsWritten(unittest.TestCase):

    def test_the_runtime_section_is_the_ruled_closure_and_pip_is_build(self):
        entries = lock.parse_lock(LOCK.read_text(encoding="utf-8"))
        runtime = {name: one["version"] for name, one in entries.items() if one["section"] == "runtime"}
        self.assertEqual(runtime, LOCKED)
        self.assertEqual({name for name, one in entries.items() if one["section"] == "build"},
                         {"pip", "setuptools"})
        for one in entries.values():
            self.assertTrue(one["hashes"], one)

    def test_the_install_input_is_the_runtime_section_with_its_hashes(self):
        text = lock.runtime_requirements(LOCK.read_text(encoding="utf-8"))
        lines = text.splitlines()
        self.assertEqual(sorted(line.split("==")[0] for line in lines), sorted(LOCKED))
        for line in lines:
            self.assertRegex(line, r"^[A-Za-z0-9._-]+==\S+ --hash=sha256:[0-9a-f]{64}$")

    def test_a_lock_that_cannot_be_read_is_refused(self):
        for text in ("", "jsonschema>=4\n", "jsonschema==4.26.0\n",
                     "a==1 --hash=sha256:" + "0" * 64 + "\na==2 --hash=sha256:" + "1" * 64 + "\n",
                     "a==1 \\\n"):
            with self.subTest(text=text), self.assertRaises(lock.LockError):
                lock.parse_lock(text)
        with self.assertRaises(lock.LockError):
            lock.runtime_requirements("a==1 --hash=sha256:" + "0" * 64 + "\n")


class TheComparison(unittest.TestCase):

    def lock_text(self):
        return LOCK.read_text(encoding="utf-8")

    def test_matching(self):
        self.assertEqual(lock.check(self.lock_text(), pip_list(LOCKED.items())), [])
        # pip and setuptools at their locked versions are allowed, not required.
        self.assertEqual(lock.check(self.lock_text(), pip_list([*LOCKED.items(), ("pip", "25.1.1")])), [])

    def test_missing(self):
        found = lock.check(self.lock_text(), pip_list((k, v) for k, v in LOCKED.items() if k != "rpds-py"))
        self.assertEqual(found, [("rpds-py", "2026.6.3", None)])
        self.assertEqual(lock.describe(found), "rpds-py expected 2026.6.3, not installed")

    def test_extra(self):
        found = lock.check(self.lock_text(), pip_list([*LOCKED.items(), ("PyYAML", "6.0.2")]))
        self.assertEqual(found, [("pyyaml", None, "6.0.2")])
        self.assertEqual(lock.describe(found), "pyyaml not in requirements.lock, installed 6.0.2")

    def test_wrong_version_names_every_package_with_both_versions(self):
        found = lock.check(self.lock_text(), pip_list(DEBIAN.items()))
        self.assertEqual(found, [("attrs", "26.1.0", "25.3.0"),
                                 ("jsonschema", "4.26.0", "4.19.2"),
                                 ("jsonschema-specifications", "2025.9.1", "2023.12.1"),
                                 ("referencing", "0.37.0", "0.36.2"),
                                 ("rpds-py", "2026.6.3", "0.21.0")])
        self.assertIn("jsonschema expected 4.26.0, installed 4.19.2", lock.describe(found))
        # A locked build tool at another version is a mismatch too.
        found = lock.check(self.lock_text(), pip_list([*LOCKED.items(), ("pip", "24.0")]))
        self.assertEqual(found, [("pip", "25.1.1", "24.0")])

    def test_installed_twice_is_a_mismatch_even_when_one_copy_matches(self):
        found = lock.check(self.lock_text(), pip_list([*LOCKED.items(), ("jsonschema", "4.19.2")]))
        self.assertEqual(found, [("jsonschema", "4.26.0", "4.19.2 and 4.26.0")])

    def test_the_none_mode_refuses_any_distribution(self):
        self.assertEqual(lock.compare({}, {}, []), [])
        self.assertEqual(lock.compare({}, pip_list([("pip", "25.2")]), []), [("pip", None, "25.2")])

    def test_the_real_inventory_reader_sees_this_interpreter(self):
        found = lock.installed()
        self.assertIsInstance(found, dict)
        for name, versions in found.items():
            self.assertEqual(name, lock.normalize(name))
            self.assertTrue(versions)


class TheBuildStepFailsTheBuild(unittest.TestCase):

    def run_main(self, argv, inventory):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(lock, "installed", return_value=inventory):
            code = lock.main(argv, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def test_a_mismatch_exits_nonzero_naming_each_package(self):
        code, _, err = self.run_main(["check", str(LOCK)], pip_list(DEBIAN.items()))
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("image build refused: installed Python distributions differ from "
                                       "requirements.lock: "), err)
        for name, expected in LOCKED.items():
            self.assertIn(f"{name} expected {expected}, installed ", err)

    def test_the_locked_set_passes(self):
        self.assertEqual(self.run_main(["check", str(LOCK)], pip_list(LOCKED.items()))[0], 0)
        self.assertEqual(self.run_main(["check", "--none"], {})[0], 0)
        code, _, err = self.run_main(["check", "--none"], pip_list([("pip", "25.2")]))
        self.assertEqual(code, 1)
        self.assertIn("pip not in requirements.lock, installed 25.2", err)

    def test_runtime_prints_the_install_input(self):
        code, out, _ = self.run_main(["runtime", str(LOCK)], {})
        self.assertEqual((code, out), (0, lock.runtime_requirements(LOCK.read_text(encoding="utf-8"))))

    def test_usage_and_unreadable_lock_are_refusals_not_passes(self):
        self.assertEqual(self.run_main(["check"], {})[0], 2)
        self.assertEqual(self.run_main(["check", "/nonexistent/requirements.lock"], {})[0], 2)

    def test_the_offline_wheels_are_held_to_the_whole_lock(self):
        with tempfile.TemporaryDirectory() as room:
            room = pathlib.Path(room)
            good, other = b"good wheel bytes", b"other bytes"
            digest = hashlib.sha256(good).hexdigest()
            text = (f"# --- runtime\nfoo-bar==1.0 --hash=sha256:{digest}\n"
                    f"baz==2.0 --hash=sha256:{digest}\n# --- build\npip==25.1.1 --hash=sha256:{digest}\n")
            (room / "requirements.lock").write_text(text)
            wheels = room / "wheels"
            wheels.mkdir()
            (wheels / "foo_bar-1.0-py3-none-any.whl").write_bytes(good)
            (wheels / "baz-2.0-py3-none-any.whl").write_bytes(other)
            (wheels / "extra-1.0-py3-none-any.whl").write_bytes(good)
            found = lock.wheels(text, str(wheels))
            self.assertEqual([one[0] for one in found], ["baz", "extra", "pip"])
            code, _, err = self.run_main(["wheels", str(room / "requirements.lock"), str(wheels)], {})
            self.assertEqual(code, 1)
            self.assertIn("pip expected 25.1.1, not installed", err)
            (wheels / "baz-2.0-py3-none-any.whl").write_bytes(good)
            (wheels / "extra-1.0-py3-none-any.whl").unlink()
            (wheels / "pip-25.1.1-py3-none-any.whl").write_bytes(good)
            self.assertEqual(lock.wheels(text, str(wheels)), [])


class TheRunnerAndTheVerifierSayWhichPackages(unittest.TestCase):

    def test_the_runner_names_the_mismatch_and_the_rebuild(self):
        said = parallel_test.dependency_mismatch(DISTRIBUTION, pip_list(DEBIAN.items()))
        self.assertTrue(said.startswith("worker image dependencies differ from requirements.lock: "), said)
        self.assertIn("jsonschema expected 4.26.0, installed 4.19.2", said)
        self.assertIn("rebuild the image with `docker build -t <tag> -f v12/worker/Dockerfile.claude v12` from the "
                      "repository root (`Dockerfile.codex` for Codex)", said)
        # Distributions the lock does not name are the image build's to refuse,
        # not a development environment's.
        self.assertIsNone(parallel_test.dependency_mismatch(
            DISTRIBUTION, pip_list([*LOCKED.items(), ("coverage", "7.0"), ("setuptools", "84.0.0")])))
        said = parallel_test.dependency_mismatch(DISTRIBUTION, pip_list((k, v) for k, v in LOCKED.items()
                                                                        if k != "attrs"))
        self.assertIn(": attrs expected 26.1.0, not installed; rebuild the image with ", said)

    def test_the_accounting_prints_it_before_the_generic_lines(self):
        ledger = parallel_test.account([], [])
        ledger["dependencies"] = parallel_test.dependency_mismatch(DISTRIBUTION, pip_list(DEBIAN.items()))
        out = io.StringIO()
        parallel_test.present_accounting(ledger, out)
        first = out.getvalue().splitlines()[1]
        self.assertTrue(first.startswith("[DEPENDENCIES] worker image dependencies differ from requirements.lock: "),
                        first)

    def test_a_checkout_without_the_lock_or_checker_reports_nothing(self):
        with tempfile.TemporaryDirectory() as room:
            self.assertIsNone(parallel_test.dependency_mismatch(pathlib.Path(room) / "python", {}))

    def test_the_verifier_names_each_package(self):
        source = (WORKER / "verifier_prepare.py").read_text(encoding="utf-8")
        # verifier_prepare loads its probe from the image path at import, so
        # the report function is compiled out of the file and run alone.
        node = next(one for one in ast.parse(source).body
                    if isinstance(one, ast.FunctionDef) and one.name == "report_dependencies")
        scope = {"importlib": importlib, "json": json, "sys": sys}
        exec(compile(ast.Module([node], []), "verifier_prepare.py", "exec"), scope)
        err = io.StringIO()
        scope["report_dependencies"]({"jsonschema": "4.26.0", "pip": "25.1.1"},
                                     {"jsonschema": "4.19.2", "pip": "25.1.1"},
                                     err=err, locator=str(WORKER / "dependency_lock.py"))
        said = err.getvalue()
        self.assertIn("worker image dependencies differ from requirements.lock: jsonschema expected 4.26.0, "
                      "installed 4.19.2; rebuild the image with `docker build -t <tag> -f "
                      "v12/worker/Dockerfile.verifier", said)


def instructions(recipe):
    """(VERB, operand) pairs, comments dropped and continuations joined."""
    held, joined = [], ""
    for line in recipe.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            joined += stripped[:-1].strip() + " "
            continue
        verb, _, operand = (joined + stripped).partition(" ")
        held.append((verb.upper(), operand.strip()))
        joined = ""
    return held


def argv(operand):
    return json.loads(operand) if operand.startswith("[") else shlex.split(operand)


class EveryRecipeRunsTheCheck(unittest.TestCase):
    """Derived from the directory, so a new `Dockerfile*` cannot skip it."""

    def recipes(self):
        found = sorted(one for one in WORKER.iterdir() if one.name.startswith("Dockerfile"))
        self.assertGreaterEqual(len(found), 7, found)
        self.assertEqual({one.name for one in found}, set(packaging.CONTEXT))
        return found

    def test_every_recipe_runs_the_check_after_its_last_install_and_before_user(self):
        for recipe in self.recipes():
            with self.subTest(recipe=recipe.name):
                steps = instructions(recipe)
                verbs = [verb for verb, _ in steps]
                checks = [index for index, (verb, operand) in enumerate(steps)
                          if verb == "RUN" and "dependency_lock.py" in operand
                          and argv(operand)[2:3] in (["check"], ["wheels"])]
                self.assertEqual(len(checks), 1, f"{recipe.name} must run `dependency_lock.py check` once")
                check = checks[0]
                installs = [index for index, (verb, operand) in enumerate(steps)
                            if verb == "RUN" and re.search(r"\b(pip|apt-get|npm) (un)?install\b", operand)]
                self.assertTrue(all(index < check for index in installs), recipe.name)
                self.assertLess(check, verbs.index("USER"), recipe.name)
                command = argv(steps[check][1])
                self.assertEqual(command[:2], ["python3", "/opt/baton-image/dependency_lock.py"])
                copied = {target: source for source, target in packaging._directives(recipe)}
                if command[1] not in copied:
                    # A recipe over a selected provider base re-runs the
                    # checker and lock that base's own recipe installed.
                    self.assertIn("FROM ${PROVIDER_BASE}", [" ".join(one) for one in steps], recipe.name)
                    copied = {target: source for source, target
                              in packaging._directives(WORKER / "Dockerfile.claude")}
                    self.assertIn(command[1], copied, recipe.name)
                    context = packaging.CONTEXT["Dockerfile.claude"]
                else:
                    context = packaging.CONTEXT[recipe.name]
                self.assertEqual((context / copied[command[1]]).resolve(), (WORKER / "dependency_lock.py").resolve())
                if command[2:] != ["check", "--none"]:
                    # The lock it compares with is THIS distribution's lock.
                    self.assertEqual((context / copied[command[3]]).resolve(), LOCK.resolve(), recipe.name)

    def test_python_packages_never_come_from_apt(self):
        for recipe in self.recipes():
            for verb, operand in instructions(recipe):
                if verb == "RUN" and "apt-get install" in operand:
                    with self.subTest(recipe=recipe.name):
                        packages = [one for one in operand.split() if one.startswith("python3")]
                        self.assertEqual(sorted(packages), ["python3", "python3-venv"], operand)

    def test_a_recipe_that_installs_python_packages_installs_the_lock_by_hash(self):
        installing = []
        for recipe in self.recipes():
            for verb, operand in instructions(recipe):
                if verb == "RUN" and "pip install" in operand:
                    installing.append(recipe.name)
                    with self.subTest(recipe=recipe.name):
                        for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:",
                                     "dependency_lock.py runtime /opt/baton-image/requirements.lock"):
                            self.assertIn(flag, operand)
                        self.assertIn("rm -rf /tmp/installer", operand)
        self.assertEqual(sorted(installing), ["Dockerfile.claude", "Dockerfile.codex"])

    def test_a_recipe_with_no_python_dependency_carries_none(self):
        for name in ("Dockerfile", "Dockerfile.publication"):
            with self.subTest(recipe=name):
                steps = instructions(WORKER / name)
                runs = [operand for verb, operand in steps if verb == "RUN"]
                self.assertEqual(runs[-1], '["python3", "/opt/baton-image/dependency_lock.py", "check", "--none"]')
                self.assertIn("pip uninstall --yes", runs[0])


if __name__ == "__main__":
    unittest.main()
