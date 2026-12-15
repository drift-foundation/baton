"""04S S1: refusals reachable from the installed bundle name installed commands.

A release user holds the frozen bundle and no checkout, so a refusal that names
`just bootstrap` or `just build` is a dead end. Frozen is simulated by patching
`stack_command.frozen` and the bundle location; nothing is built, installed or
run, and no engine, provider or network is reached.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from tools import bootstrap, command_errors, instance, stack, stack_command, stage_execution


class Frozen:
    """Run as the bundle at `distro/baton-v12-stack` would, with no checkout."""

    def __init__(self, distro):
        self.distro = str(distro)
        self.patches = [mock.patch.object(stack_command, "frozen", return_value=True),
                        mock.patch.object(sys, "executable", os.path.join(self.distro, "baton-v12-stack")),
                        mock.patch.object(stage_execution, "_checkout", return_value=self.distro)]

    def __enter__(self):
        for one in self.patches:
            one.start()
        return self

    def __exit__(self, *exc):
        for one in reversed(self.patches):
            one.stop()


class InstalledRefusalsNameInstalledCommands(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="04s-refusals-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        self.distro = self.root / "distro"
        self.distro.mkdir()

    def test_the_installed_line_is_the_running_bundle_when_frozen(self):
        with Frozen(self.distro):
            self.assertEqual(command_errors.installed_line(["instance", "bootstrap", "--inputs", "<inputs.json>"]),
                             str(self.distro / "baton-v12-stack") + " instance bootstrap --inputs <inputs.json>")
        self.assertEqual(command_errors.installed_line(["account", "list"]), "baton-v12-stack account list")

    def test_a_missing_instance_names_the_installed_bootstrap(self):
        with Frozen(self.distro):
            with self.assertRaises(instance.InstanceRefusal) as raised:
                instance.read(str(self.root / "missing" / "instance.json"))
        said = str(raised.exception)
        self.assertNotIn("just ", said)
        self.assertIn(str(self.distro / "baton-v12-stack") + " instance bootstrap --inputs <inputs.json> "
                      "--destination <absolute destination>", said)

    def test_an_unconfigured_workspace_does_not_name_a_source_recipe(self):
        with Frozen(self.distro):
            said = stack._repository_place(None, {"repository": "/i/repo", "destination": "/i"})
        self.assertNotIn("just ", said)
        self.assertIn("instance bootstrap", said)

    def test_frozen_install_defaults_the_runtime_to_the_running_bundle(self):
        with Frozen(self.distro):
            self.assertEqual(bootstrap.default_distro(None), self.distro.as_posix())
            self.assertEqual(bootstrap.default_distro("/named"), "/named")
        self.assertIsNone(bootstrap.default_distro(None))

    def test_frozen_install_without_a_repository_source_names_both_fixes(self):
        inputs = self.root / "inputs.json"
        inputs.write_text(json.dumps({"schema": "baton.v12.stack-bootstrap/1"}))
        err = io.StringIO()
        with Frozen(self.distro), mock.patch.object(bootstrap, "credential_preflight"), \
                mock.patch.object(bootstrap, "_routing_preflight"), \
                mock.patch.object(bootstrap, "workspace_bound", side_effect=AssertionError("no effect may run")):
            code = bootstrap.main(["--inputs", str(inputs), "--destination", str(self.root / "dest")], stream=err)
        self.assertEqual(code, 2)
        said = err.getvalue()
        self.assertIn("--repository-source <repository>", said)
        self.assertIn("--no-repositories", said)
        self.assertNotIn("just ", said)
        self.assertFalse((self.root / "dest").exists())


if __name__ == "__main__":
    unittest.main()
