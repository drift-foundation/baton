"""084A1 (DESIGN SCH-1c): `template add|check|list|show` through the installed dispatcher.

A minimal instance selector under this case's own disk-backed root (no store, service, engine or provider): `add`
installs a checked file's exact bytes, immutable, under `<instance>/config/templates/`; the same bytes again change
nothing; other bytes are refused naming the next version; every refusal carries its fix as a command.
"""
import contextlib
import io
import json
import os
import pathlib
import stat
import tempfile
import unittest

from baton_v12.job_manager import templates
from tests.manager import disk_roots
from tools import instance, stack_command

WRITES = {"produce": [{"output": "proposal", "max_bytes": 104857600}, {"output": "handoff"}],
          "review": [{"output": "findings"}, {"output": "logs"}, {"output": "response"}]}


def drift(name="drift-staged/1", research="Research"):
    """Drift's flow, as the proposal writes it (084B2a): research at tier 2, then design, implementation and the
    review; each stage writes its own kind's outputs and names no worker."""
    def stage(key, label, role, kind, depends, **more):
        return dict({"id": key, "name": label, "role": role, "kind": kind, "depends_on": depends,
                     "consumes": ["proposal"] if kind == "review" else [], "produces": WRITES[kind]}, **more)
    return {"schema": "baton.v12.job-template/1", "template": name, "stages": [
        stage("research", research, "research", "produce", [], tier=2, instructions="Reproduce it; do not fix it."),
        stage("design", "Design", "design", "produce", ["research"], approval="owner"),
        stage("implementation", "Implementation", "implementation", "produce", ["design"], tier=1),
        stage("review", "Review", "review", "review", ["implementation"], provider="codex")]}


class TemplateCommand(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="template-command-", dir=disk_roots.disk_backed_root()))
        self.addCleanup(disk_roots.remove_owned_root, str(self.root))
        destination = self.root / "instance"
        destination.mkdir()
        self.selector = instance.layout(str(destination))["instance"]
        pathlib.Path(self.selector).write_text(json.dumps(instance.emit(
            str(destination), authority_uuid="0" * 32, identity={"build": "fixture"},
            runtime={"files": 1, "digest": "sha256:" + "0" * 64})))
        self.installed = destination / "config" / "templates"

    def write(self, document, name="team.json"):
        place = self.root / name
        place.write_text(json.dumps(document, indent=1))
        return str(place)

    def invoke(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(["template", *argv])
        return code, out.getvalue(), err.getvalue()

    def refused(self, result, *said):
        code, out, err = result
        self.assertNotEqual(code, 0, result)
        self.assertEqual(out, "", result)
        self.assertTrue(err.startswith("refused: "), result)
        for one in said:
            self.assertIn(one, err)
        return err

    def test_template_is_a_dispatched_noun_with_four_verbs(self):
        self.assertIn("template", stack_command.COMMANDS)
        self.assertIn("template", stack_command.COMMAND_HELP)
        code, out, err = self.invoke("--help")
        self.assertEqual((code, err), (0, ""))
        for verb in ("add", "check", "list", "show"):
            self.assertIn(verb, out)

    def test_check_names_each_stage_and_the_install_command_and_installs_nothing(self):
        place = self.write(drift())
        code, out, err = self.invoke("check", place)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("drift-staged/1 is valid (sha256:", out)
        self.assertIn("research        'Research'  role research, produce, tier 2\n", out)
        self.assertIn("design          'Design'  role design, produce, then owner approval\n", out)
        self.assertIn("review          'Review'  role review, review, provider codex\n", out)
        self.assertNotIn("workers", out)
        self.assertIn("template add " + place + " --instance '<instance.json>'", out)
        self.assertFalse(self.installed.exists())

    def test_a_checked_built_in_names_no_install_it_would_refuse(self):
        place = self.root / "copy.json"
        place.write_bytes(templates.builtin_bytes("implementation-review/4"))
        code, out, err = self.invoke("check", str(place))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("implementation-review/4 is valid", out)
        self.assertNotIn("template add", out)

    def test_a_refused_check_names_the_rule_and_carries_the_recheck(self):
        document = drift()
        document["stages"][0]["produces"] = list(reversed(WRITES["produce"]))
        place = self.write(document)
        err = self.refused(self.invoke("check", place), "out of Baton's order")
        self.assertIn("baton-v12-stack template check " + place, err)
        document = drift()
        document["stages"][-1]["approval"] = "owner"
        self.refused(self.invoke("check", self.write(document)), "at most one approval")

    def test_a_worker_template_tier_and_provider_are_checked_by_the_file_rules(self):
        """084B2a: a stage names no worker template (an unknown member now), and its tier and provider are held to
        the file's own rules; each refusal carries the recheck, with or without --instance."""
        document = drift()
        document["stages"][2]["workers"] = "implementation-review/4"
        place = self.write(document)
        err = self.refused(self.invoke("check", place), "workers")
        self.assertIn("template check " + place, err)
        document = drift()
        document["stages"][0]["tier"] = -1
        place = self.write(document)
        err = self.refused(self.invoke("check", place, "--instance", self.selector), "non-negative integer")
        self.assertIn("template check " + place + " --instance " + self.selector, err)
        # A FRACTIONAL TIER names the tier and its fix (review r1 #5).
        document = drift()
        document["stages"][0]["tier"] = 1.5
        self.refused(self.invoke("check", self.write(document)), "'research''s tier is a non-negative integer",
                     "remove it to run at the Job's default tier")
        # A SELECTOR NAMING NO INSTANCE is refused, never echoed as valid (review r1 EDGE).
        code, out, err = self.invoke("check", self.write(drift()), "--instance",
                                     os.path.join(str(self.root), "absent", "instance.json"))
        self.assertNotEqual(code, 0)
        self.assertNotIn("is valid", out)
        # 084L2 (owner Round 13 decision 1): a delivery review on a producer's provider is valid in the file;
        # only the Run's `--provider-diversity required` asks for another provider.
        document = drift()
        document["stages"][2]["provider"] = "codex"
        code, out, err = self.invoke("check", self.write(document))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("drift-staged/1 is valid", out)

    def test_add_installs_the_exact_bytes_read_only_and_again_is_unchanged(self):
        place = self.write(drift())
        code, out, err = self.invoke("add", place, "--instance", self.selector)
        self.assertEqual((code, err), (0, ""))
        target = self.installed / "drift-staged-1.json"
        self.assertIn("installed drift-staged/1 (sha256:", out)
        self.assertEqual(target.read_bytes(), pathlib.Path(place).read_bytes())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o444)
        self.assertEqual([one.name for one in self.installed.iterdir()], ["drift-staged-1.json"])
        code, out, err = self.invoke("add", place, "--instance", self.selector)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("already installed", out)
        self.assertIn("unchanged", out)
        # OTHER BYTES UNDER THE SAME NAME/N: refused, naming the next version; the installed file is untouched.
        changed = self.write(drift(research="Investigate"), "changed.json")
        err = self.refused(self.invoke("add", changed, "--instance", self.selector), "'drift-staged/2'",
                           "never changes")
        self.assertIn("template add " + changed + " --instance " + self.selector, err)
        self.assertEqual(target.read_bytes(), pathlib.Path(place).read_bytes())
        self.assertEqual(self.invoke("add", self.write(drift("drift-staged/2", "Investigate"), "two.json"),
                                     "--instance", self.selector)[0], 0)

    def test_a_built_in_name_is_refused(self):
        document = drift("implementation-review/9")
        self.refused(self.invoke("add", self.write(document), "--instance", self.selector), "built-in template name")
        self.assertFalse(self.installed.exists())

    def test_list_and_show_read_the_built_ins_and_the_installed_templates(self):
        code, out, err = self.invoke("list")
        self.assertEqual((code, err), (0, ""))
        for name in templates.BUILTINS:
            self.assertIn(name + "  built-in  sha256:", out)
        self.assertIn("design-code/1  built-in", out)
        self.assertIn("design (implementation, produce) -> design-review (review, review) -> implementation "
                      "(implementation, produce) -> review (review, review)", out)
        place = self.write(drift())
        self.invoke("add", place, "--instance", self.selector)
        code, out, err = self.invoke("list", "--instance", self.selector)
        self.assertIn("drift-staged/1  installed  sha256:", out)
        code, out, err = self.invoke("show", "drift-staged/1", "--instance", self.selector)
        self.assertEqual((code, err, out), (0, "", pathlib.Path(place).read_text()))
        code, out, err = self.invoke("show", "implementation-review/4")
        self.assertEqual(out.encode(), templates.builtin_bytes("implementation-review/4"))
        err = self.refused(self.invoke("show", "drift-staged/1"), "name --instance")
        self.assertIn("template list --instance '<instance.json>'", err)

    def test_add_from_source_without_an_instance_names_the_operand(self):
        self.refused(self.invoke("add", self.write(drift())), "--instance")

    def test_an_unreadable_file_is_refused_with_the_fix(self):
        self.refused(self.invoke("check", os.path.join(str(self.root), "absent.json")), "cannot read the template file")


if __name__ == "__main__":
    unittest.main()
