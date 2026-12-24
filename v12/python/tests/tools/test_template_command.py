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
from unittest import mock

from baton_v12.job_manager import templates
from tests.manager import disk_roots
from tests.tools.test_creation_ports import entry, stand_in_pool
from tools import creation_ports, instance, stack_command, template_command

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
        self.destination = destination
        self.selector = instance.layout(str(destination))["instance"]
        pathlib.Path(self.selector).write_text(json.dumps(instance.emit(
            str(destination), authority_uuid="0" * 32, identity={"build": "fixture"},
            runtime={"files": 1, "digest": "sha256:" + "0" * 64})))
        self.installed = destination / "config" / "templates"
        # 084B2b: `check --instance` and `add` ask whether the instance's pool can run every stage. This minimal
        # instance has no deployment, so its configured pool is stood in for (`test_creation_ports.stand_in_pool`, the
        # shape `stage_execution._pool` freezes); `test_connected_creation` drives the real one. A claude producer and
        # a codex reviewer, mapped at tiers 1 and 2, run drift.
        self.pool = stand_in_pool({"claude": {"1": entry("opus"), "2": entry("opus")},
                                   "codex": {"1": entry("gpt"), "2": entry("gpt")}})
        self.asked = []
        patched = mock.patch.object(creation_ports, "instance_pool",
                                    side_effect=lambda root: self.asked.append(str(root)) or self.pool)
        patched.start()
        self.addCleanup(patched.stop)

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
        code, out, err = self.invoke("check", place, "--instance", self.selector)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("drift-staged/1 is valid (sha256:", out)
        self.assertIn("research        'Research'  role research, produce, tier 2\n", out)
        self.assertIn("design          'Design'  role design, produce, then owner approval\n", out)
        self.assertIn("review          'Review'  role review, review, provider codex\n", out)
        self.assertNotIn("workers", out)
        self.assertIn("template add " + place + " --instance " + self.selector, out)  # 09K: the instance checked against
        self.assertFalse(self.installed.exists())

    def test_a_checked_built_in_names_no_install_it_would_refuse(self):
        place = self.root / "copy.json"
        place.write_bytes(templates.builtin_bytes("implementation-review/4"))
        code, out, err = self.invoke("check", str(place), "--instance", self.selector)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("implementation-review/4 is valid", out)
        self.assertNotIn("template add", out)

    def test_a_refused_check_names_the_rule_and_carries_the_recheck(self):
        document = drift()
        document["stages"][0]["produces"] = list(reversed(WRITES["produce"]))
        place = self.write(document)
        err = self.refused(self.invoke("check", place, "--instance", self.selector), "out of Baton's order")
        self.assertIn("baton-v12-stack template check " + place, err)
        document = drift()
        document["stages"][-1]["approval"] = "owner"
        self.refused(self.invoke("check", self.write(document), "--instance", self.selector), "at most one approval")

    def test_a_worker_template_tier_and_provider_are_checked_by_the_file_rules(self):
        """084B2a: a stage names no worker template (an unknown member now), and its tier and provider are held to
        the file's own rules; each refusal carries the recheck, with or without --instance."""
        document = drift()
        document["stages"][2]["workers"] = "implementation-review/4"
        place = self.write(document)
        err = self.refused(self.invoke("check", place, "--instance", self.selector), "workers")
        self.assertIn("template check " + place, err)
        document = drift()
        document["stages"][0]["tier"] = -1
        place = self.write(document)
        err = self.refused(self.invoke("check", place, "--instance", self.selector), "non-negative integer")
        self.assertIn("template check " + place + " --instance " + self.selector, err)
        # A FRACTIONAL TIER names the tier and its fix (review r1 #5).
        document = drift()
        document["stages"][0]["tier"] = 1.5
        self.refused(self.invoke("check", self.write(document), "--instance", self.selector), "'research''s tier is a non-negative integer",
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
        # SIMULATED, AND ONLY THIS: this file rule's case asks nothing of the pool (09K: check always names an instance).
        with mock.patch.object(template_command, "_runnable", return_value=None):
            code, out, err = self.invoke("check", self.write(document), "--instance", self.selector)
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

    def test_084B2b_check_with_an_instance_refuses_a_template_its_pool_cannot_run(self):
        """The infeasible pair: codex serves no tier 2, and drift's review (on codex) asks for it. Refused naming the
        stage, its tier and the provider, with `pool set-tier` and the recheck as data; without --instance the file
        is only checked."""
        place = self.write(drift())
        code, out, err = self.invoke("check", place, "--instance", self.selector)
        self.assertEqual((code, err), (0, ""), out)
        # Review r2 2/3: the pool read is the instance's own (its destination's deployment.json), never `state/`.
        self.assertEqual(self.asked, [str(self.destination)])
        document = drift()
        document["stages"][-1]["tier"] = 3
        place = self.write(document)
        err = self.refused(self.invoke("check", place, "--instance", self.selector),
                           "this instance's pool cannot run drift-staged/1: stage review (Review) runs at tier 3, and "
                           "no tier map entry serves it for codex", "the file is valid and nothing was installed")
        self.assertIn("pool set-tier codex 3 '<model>@<level>' --reported-identity '<identity>' --instance "
                      + self.selector, err)
        self.assertIn("template check " + place + " --instance " + self.selector, err)
        asked = len(self.asked)
        # 09K (owner 2026-12-23): without --instance -- a release's command -- check reads no pool and is refused.
        self.refused(self.invoke("check", place), "--instance")
        self.assertEqual(len(self.asked), asked)

    def test_084B2b_add_refuses_a_template_its_pool_cannot_run_before_any_effect(self):
        document = drift()
        document["stages"][1]["provider"] = "gemini"
        place = self.write(document)
        err = self.refused(self.invoke("add", place, "--instance", self.selector),
                           "stage design (Design) names provider gemini, and the pool has no implementation worker of "
                           "it", "nothing was installed")
        self.assertIn("pool add-worker", err)
        self.assertIn("template add " + place + " --instance " + self.selector, err)
        self.assertFalse(self.installed.exists())
        self.assertEqual(self.asked, [str(self.destination)])

    def test_084B2b_add_to_an_instance_with_no_configured_pool_is_refused(self):
        """The real reader (`creation_ports.instance_pool`): an instance with no deployment configuration has no
        pool to run a template; refused, nothing installed."""
        mock.patch.stopall()
        err = self.refused(self.invoke("add", self.write(drift()), "--instance", self.selector),
                           str(self.destination / "deployment.json") + " does not exist",
                           "this instance has emitted no deployment configuration")
        self.assertIn("template add ", err)
        self.assertFalse(self.installed.exists())

    def test_a_built_in_name_is_refused(self):
        document = drift("implementation-review/9")
        self.refused(self.invoke("add", self.write(document), "--instance", self.selector), "built-in template name")
        self.assertFalse(self.installed.exists())

    def test_list_and_show_read_the_built_ins_and_the_installed_templates(self):
        code, out, err = self.invoke("list", "--instance", self.selector)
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
        code, out, err = self.invoke("show", "implementation-review/4", "--instance", self.selector)
        self.assertEqual(out.encode(), templates.builtin_bytes("implementation-review/4"))
        # 09K (owner 2026-12-23): every verb reads one instance; a release's command names it or is refused.
        for verb in (["list"], ["show", "drift-staged/1"], ["show", "implementation-review/4"], ["check", place]):
            self.refused(self.invoke(*verb), "--instance")
        err = self.refused(self.invoke("show", "absent/1", "--instance", self.selector), "or one installed in this instance")
        self.assertIn("template list --instance " + self.selector, err)

    def test_add_from_source_without_an_instance_names_the_operand(self):
        self.refused(self.invoke("add", self.write(drift())), "--instance")

    def test_an_unreadable_file_is_refused_with_the_fix(self):
        self.refused(self.invoke("check", os.path.join(str(self.root), "absent.json"), "--instance", self.selector), "cannot read the template file")


if __name__ == "__main__":
    unittest.main()
