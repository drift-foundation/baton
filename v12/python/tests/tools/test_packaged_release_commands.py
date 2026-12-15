"""04S S1/S2 through the BUILT bundle, run from an unpacked copy as a release user runs it.

What the source tests can only simulate by patching `frozen()`, this proves
with the real executable: the bundle at `build/out/distro` (or
`BATON_V12_STACK_DISTRO`) is copied to a fresh directory -- standing in for an
unpacked release tarball -- and run there with cwd `/`, `HOME` inside a
disposable root, `PATH=/usr/bin:/bin`, and nothing of this checkout in its
environment (`test_packaging`'s rule):

  (a) `account list` dispatches inside the bundle, so PyInstaller collected
      `tools.account_command` and the broker, custody and registry owners it
      reaches;
  (b) `instance bootstrap` without `--distro` installs the RUNNING bundle
      (`sys.executable` / `checkout()` resolved by the frozen runtime itself);
  (c) without `--repository-source` or `--no-repositories` it refuses before
      any effect, naming both and the bundle's own path.

No engine, provider, credential or network is reached: the broker root is an
empty fixture directory and the installed instance has an empty pool.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

from tests.manager import disk_roots
from tests.tools import test_packaging
from tools import instance, stack_command

# The complete instance document STACK.md specifies for an empty pool.
INPUTS = {
    "schema": "baton.v12.stack-bootstrap/1",
    "checkpoint_profile": "git",
    "integration_profile": {"profile_kind": "git", "profile_version": 1,
                            "integrator_participant": "baton.integrator",
                            "instructions_digest": "sha256:" + "0" * 64},
    "retention_policy_digest": "sha256:" + "0" * 64,
    "retention_disposition": "retain",
    "pool_generation": 1,
    "policy_generation": 1,
    "receipt_participants": {"verification": "baton.verifier", "review": "baton.reviewer",
                             "approval": "baton.approver"},
}


class TheUnpackedBundleServesTheReleaseCommands(unittest.TestCase):
    def setUp(self):
        built = test_packaging.built()
        if built is None:
            missing = ("no built runtime -- run `just test-packaging` from v12/, or name one with "
                       + test_packaging.VARIABLE)
            if os.environ.get(test_packaging.REQUIRED):
                self.fail(missing + "; " + test_packaging.REQUIRED + " is set, so a skip would be a false pass")
            raise unittest.SkipTest(missing)
        self.root = Path(disk_roots.disk_backed_under(self))
        # THE UNPACKED RELEASE: a copy, so nothing can resolve back to the build tree.
        self.unpacked = self.root / "release" / "distro"
        shutil.copytree(built, self.unpacked, symlinks=True)
        self.command = self.unpacked / stack_command.COMMAND
        self.home = self.root / "home"
        self.home.mkdir()
        self.inputs = self.root / "inputs.json"
        self.inputs.write_text(json.dumps(INPUTS, indent=1, sort_keys=True))

    def ran(self, *operands, **env):
        return subprocess.run([str(self.command), *operands], capture_output=True, text=True, timeout=600,
                              cwd="/", env={"HOME": str(self.home), "PATH": "/usr/bin:/bin", **env})

    def test_b_and_a_install_without_distro_installs_the_running_bundle_and_account_list_dispatches(self):
        destination = self.root / "instances" / "team-a"
        destination.parent.mkdir()
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--destination", str(destination),
                        "--channel", "release", "--no-repositories")
        self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
        selector = json.loads((destination / instance.FILENAME).read_text())
        self.assertEqual(selector["command"], str(destination / "distro" / stack_command.COMMAND))
        # (b) WHAT WAS INSTALLED IS THE BUNDLE THAT RAN: the same runtime manifest.
        self.assertEqual(selector["runtime"]["digest"], instance.manifest(str(self.unpacked))["digest"])
        self.assertEqual(instance.manifest(str(destination / "distro"))["digest"],
                         instance.manifest(str(self.unpacked))["digest"])
        # (a) THE ACCOUNT NOUN RUNS INSIDE THE BUNDLE, over an empty fixture broker root.
        broker = self.root / "broker"
        broker.mkdir(mode=0o700)
        listed = self.ran("account", "list", "--instance", str(destination / instance.FILENAME),
                          BATON_BROKER_ROOT=str(broker), BATON_INSTANCES_ROOT=str(destination.parent))
        self.assertEqual(listed.returncode, 0, listed.stderr or listed.stdout)
        self.assertIn("broker root: " + str(broker), listed.stdout)
        self.assertIn("0 accounts, 0 registered here", listed.stdout)
        self.assertIn(str(self.command) + " account add claude-<label> --instance", listed.stdout)
        self.assertEqual(listed.stderr, "")
        checked = self.ran("account", "check", "--instance", str(destination / instance.FILENAME),
                           BATON_BROKER_ROOT=str(broker), BATON_INSTANCES_ROOT=str(destination.parent))
        self.assertEqual(checked.returncode, 2)
        self.assertIn("refused: no account is registered with this instance", checked.stderr)
        self.assertIn(str(self.command) + " account add ACCOUNT --instance", checked.stderr)
        self.assertNotIn("Traceback", checked.stderr)

    def test_c_without_a_repository_source_the_refusal_names_both_fixes_and_the_bundle(self):
        destination = self.root / "instances" / "team-b"
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--destination", str(destination))
        self.assertEqual(done.returncode, 2, done.stderr or done.stdout)
        self.assertIn("refused: this is an installed bundle, not a repository checkout", done.stderr)
        self.assertIn(str(self.command) + " instance bootstrap --inputs <inputs.json> --destination "
                      "<absolute destination> --repository-source <repository>", done.stderr)
        self.assertIn("--no-repositories", done.stderr)
        self.assertNotIn("just ", done.stderr)
        self.assertFalse(destination.exists())

    def test_a_missing_instance_names_the_bundles_own_bootstrap(self):
        done = self.ran("account", "list", "--instance", str(self.root / "missing" / "instance.json"))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("refused: there is no instance at", done.stderr)
        self.assertIn(str(self.command) + " instance bootstrap --inputs <inputs.json>", done.stderr)
        self.assertNotIn("Traceback", done.stderr)


if __name__ == "__main__":
    unittest.main()
