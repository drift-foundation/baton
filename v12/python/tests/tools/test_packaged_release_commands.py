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
import shlex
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
        destination = self.root / "instances" / "team-a" / "instance"
        (self.root / "instances").mkdir()
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--destination", str(self.root / "instances"), "--project", "team-a",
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
                          BATON_BROKER_ROOT=str(broker), BATON_INSTANCES_ROOT=str(self.root / "instances"))
        self.assertEqual(listed.returncode, 0, listed.stderr or listed.stdout)
        self.assertIn("broker root: " + str(broker), listed.stdout)
        self.assertIn("0 accounts, 0 registered here", listed.stdout)
        self.assertIn(str(self.command) + " account add 'claude-<label>' --instance", listed.stdout)  # 080: quoted, labelled
        self.assertEqual(listed.stderr, "")
        checked = self.ran("account", "check", "--instance", str(destination / instance.FILENAME),
                           BATON_BROKER_ROOT=str(broker), BATON_INSTANCES_ROOT=str(self.root / "instances"))
        self.assertEqual(checked.returncode, 2)
        self.assertIn("refused: no account is registered with this instance", checked.stderr)
        self.assertIn(str(self.command) + " account add 'claude-<label>' --instance", checked.stderr)
        self.assertNotIn("Traceback", checked.stderr)

    def test_c_without_a_repository_source_the_refusal_names_both_fixes_and_the_bundle(self):
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--destination", str(self.root / "instances"), "--project", "team-b")
        self.assertEqual(done.returncode, 2, done.stderr or done.stdout)
        self.assertIn("refused: this is an installed bundle, not a repository checkout", done.stderr)
        self.assertIn(str(self.command) + " instance bootstrap --inputs <inputs.json> --project "
                      "<project> --repository-source <repository>", done.stderr)
        self.assertIn("--no-repositories", done.stderr)
        self.assertNotIn("just ", done.stderr)
        self.assertFalse((self.root / "instances" / "team-b").exists())

    def test_d_the_destination_is_the_folder_and_a_refusal_prints_the_bundles_own_fixed_form_which_installs(self):
        """061 rounds 6 and 7 (owner 2026-12-17): from the bundle a release team runs. `--destination` is the
        folder a project's directory is placed in; an abbreviation is no option; a name that is no project name
        is invalid, with the reason; and every refusal prints THE BUNDLE'S OWN FIXED FORM, its words left to fill
        in and nothing that was typed put back into it. Filled in, that line is run and installs the project."""
        folder = self.root / "instances"
        form = str(self.command) + " instance bootstrap --inputs <inputs.json> --project <project> --repository-source <repository>"
        labelled = " The command, replacing <inputs.json>, <project> and <repository>: `" + form + "`.\n"
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--dest", str(folder), "--project", "team-d", "--no-repositories")
        self.assertEqual(done.returncode, 2, done.stderr or done.stdout)
        self.assertIn("unrecognized arguments: --dest", done.stderr + done.stdout)
        # Round 8 (review r7, C-d): THE PARSER'S REFUSALS PRINT THE FORM TOO, and a flag is given once like any option.
        self.assertTrue((done.stderr + done.stdout).endswith("." + labelled), done.stderr + done.stdout)
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--destination", str(folder), "--destination", str(self.root / "other"),
                        "--project", "team-d", "--no-repositories")
        self.assertEqual(done.returncode, 2, done.stderr or done.stdout)
        self.assertIn("--destination is given twice", done.stderr + done.stdout)
        self.assertTrue((done.stderr + done.stdout).endswith("." + labelled), done.stderr + done.stdout)
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--project", "team-d", "--no-repositories", "--no-repositories")
        self.assertEqual(done.returncode, 2, done.stderr or done.stdout)
        self.assertIn("refused: --no-repositories is given twice; each option is taken once." + labelled, done.stderr + done.stdout)
        # Round 8 (review r7, C-d): A MISSING INSTANCE names the same complete form, not one that a bundle refuses
        # for want of a repository.
        done = self.ran("status", "--instance", str(folder / "team-d" / "instance" / instance.FILENAME))
        self.assertEqual(done.returncode, 2, done.stderr or done.stdout)
        self.assertIn("there is no instance at " + str(folder / "team-d" / "instance" / instance.FILENAME) + ". `" + form + "` prepares one", done.stderr + done.stdout)
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--destination", str(folder), "--project", "current", "--no-repositories")
        self.assertEqual(done.returncode, 2, done.stderr or done.stdout)
        said = done.stderr + done.stdout
        self.assertIn("refused: invalid project name 'current': `current` is the retired instance link's name, which no recipe takes or "
                      "follows (a project name is one directory name matching [a-z0-9][a-z0-9._-]{0,62}, not 'current'). Nothing was", said)
        self.assertTrue(said.endswith("." + labelled), said)
        self.assertEqual(said.count("`" + str(self.command)), 1, said)   # the one command printed is the form
        done = self.ran("instance", "bootstrap", "--inputs", str(self.inputs), "--destination", str(folder), "--channel", "release", "--no-repositories")
        self.assertEqual(done.returncode, 2, done.stderr or done.stdout)
        said = done.stderr + done.stdout
        self.assertIn("refused: --destination names the folder an installation is placed in, as <folder>/<project>/instance, and no project "
                      "was named. Nothing was followed, built or changed. The command", said)
        self.assertTrue(said.endswith("." + labelled), said)
        self.assertEqual(said.count("`" + str(self.command)), 1, said)
        self.assertNotIn(str(folder), said.split("`")[1])                # nothing typed is put back into a command
        self.assertEqual(len(said.strip().splitlines()), 1, said)        # an installed refusal is one line
        self.assertNotIn("just ", said)
        self.assertNotIn("Traceback", said)
        self.assertFalse(folder.exists())
        # THE FORM, FILLED IN, INSTALLS: under the instances root, which is where a project is placed.
        project = self.root / "project"
        project.mkdir()
        (project / "README").write_text("fixture\n")
        author = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                  "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
        for argv in (["git", "init", "-q", "-b", "main"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "fixture project"]):
            subprocess.run(argv, cwd=project, env=author, check=True, capture_output=True)
        line = form
        for blank, value in (("<inputs.json>", self.inputs), ("<project>", "team-d"), ("<repository>", project)):
            self.assertEqual(line.count(blank), 1, line)
            line = line.replace(blank, shlex.quote(str(value)))
        done = subprocess.run(["bash", "-c", line], capture_output=True, text=True, timeout=600, cwd="/",
                              env={"HOME": str(self.home), "PATH": "/usr/bin:/bin", "BATON_INSTANCES_ROOT": str(folder)})
        self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
        selector = json.loads((folder / "team-d" / "instance" / instance.FILENAME).read_text())
        self.assertEqual(selector["destination"], str(folder / "team-d" / "instance"))
        self.assertEqual(sorted(one.name for one in folder.iterdir()), ["team-d"])

    def test_e_an_empty_runtime_directory_is_refused_in_one_line_and_the_way_on_it_names_installs(self):
        """061 round 6b: `--distro` naming an empty directory ended in a traceback. From the bundle, which builds
        nothing: one line, no `just`, and the way on it names (leave --distro out) is run and installs."""
        folder, empty = self.root / "instances-e", self.root / "empty-runtime"
        empty.mkdir()
        words = ["instance", "bootstrap", "--inputs", str(self.inputs), "--destination", str(folder), "--project", "team-e", "--no-repositories"]
        done = self.ran(*words, "--distro", str(empty))
        said = done.stderr + done.stdout
        self.assertEqual(done.returncode, 2, said)
        self.assertNotIn("Traceback", said)
        self.assertEqual(len(said.strip().splitlines()), 1, said)
        self.assertIn("refused: the bundled runtime at " + str(empty) + " is empty. Nothing was installed or changed. Leave --distro out to install "
                      "the bundle this command runs from, or name the `distro` directory of another unpacked release.", said)
        self.assertNotIn("just ", said)
        self.assertFalse(folder.exists())
        done = self.ran(*words)
        self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
        self.assertTrue((folder / "team-e" / "instance" / instance.FILENAME).is_file())

    def test_a_missing_instance_names_the_bundles_own_bootstrap(self):
        done = self.ran("account", "list", "--instance", str(self.root / "missing" / "instance.json"))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("refused: there is no instance at", done.stderr)
        self.assertIn(str(self.command) + " instance bootstrap --inputs <inputs.json>", done.stderr)
        self.assertNotIn("Traceback", done.stderr)


if __name__ == "__main__":
    unittest.main()
