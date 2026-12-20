"""Job 07S (owner ruling 2026-12-19): `instance repository update` brings a new project commit into an
installed instance and declares it, so a Job can start from it.

Real fixture repositories in a temporary directory and a real instance install (`--repository-source`,
real `git clone`); the bundle is a stand-in and no manager runs. The command is driven through the
installed router (`stack_command.cli`), the way an owner types it.
"""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.tools import test_bootstrap
from tools import bootstrap, stack_command


def git(*argv, capture=True):
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *argv],
                          capture_output=capture, text=True, check=True)
    return (done.stdout or "").strip()


class RepositoryUpdate(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory(prefix="v12-07S-", dir=os.environ.get("BATON_V12_STACK_TEST_ROOT", "/var/tmp"))
        self.addCleanup(held.cleanup)
        self.root = held.name
        self.source = os.path.join(self.root, "project")
        git("init", "-q", "-b", "main", self.source)
        git("-C", self.source, "commit", "-q", "--allow-empty", "-m", "first")
        self.first = git("-C", self.source, "rev-parse", "HEAD")
        self.destination = os.path.join(self.root, "folder", "proj", "instance")
        self.selector = os.path.join(self.destination, "instance.json")
        self.install(self.destination, ["--repository-source", self.source])
        self.target = os.path.join(self.destination, "repo", "target.git")
        self.workspace = os.path.join(self.destination, "repo", "workspace")
        self.inputs = Path(self.destination, "install-inputs.json")

    def install(self, destination, repositories):
        distro = Path(self.root, "distro")
        (distro / "_internal").mkdir(parents=True, exist_ok=True)
        (distro / "baton-v12-stack").write_text("a stand-in for the launcher")
        (distro / "_internal" / "lib.so").write_text("stand-in bytes")
        from tools import pool_apply
        printed = io.StringIO()
        pool_apply.example_inputs(printed)      # the minimal document, naming owner_participant
        document = json.loads(printed.getvalue())
        document.pop("state_root", None)
        inputs = os.path.join(self.root, "inputs-" + uuid.uuid4().hex + ".json")
        Path(inputs).write_text(json.dumps(document))
        said = {"command": "baton-v12-stack", "frozen": True, "python": "3.13.7", "platform": "Linux",
                "machine": "x86_64", "schema_assets": {"agent-session-1.0": 10, "input-manifest-template": 30,
                                                       "worker-control-1.0": 20},
                "native_rpds": str(distro / "_internal" / "lib.so")}
        out = io.StringIO()
        with mock.patch.object(bootstrap, "_identity_of", lambda command, runtime=None, distro=None: said):
            code = bootstrap.main(["--inputs", inputs, *test_bootstrap.placing(destination), "--distro", str(distro),
                                   *repositories], stream=out)
        self.assertEqual(code, 0, out.getvalue())

    def invoke(self, *words, selector=None):
        """`instance repository WORDS --instance I` as the installed router hands it to `stack.main`."""
        from tools import stack

        out = io.StringIO()
        code = stack.main(["--instance", selector or self.selector, "repository", *words], stream=out)
        return code, out.getvalue(), ""

    def commit(self, message):
        git("-C", self.source, "commit", "-q", "--allow-empty", "-m", message)
        return git("-C", self.source, "rev-parse", "HEAD")

    def refs(self, repository):
        return git("-C", repository, "for-each-ref", "--format=%(objectname) %(refname)")

    def state(self):
        """Everything a refused update must leave exactly as it was."""
        return (self.inputs.read_bytes(), self.refs(self.target), self.refs(self.workspace), self.refs(self.source),
                git("-C", self.source, "rev-parse", "HEAD"))

    def admitted(self, commit, source):
        """`job schedule J --source-commit C`'s own check of C in the registered project source."""
        from tools.creation_ports import ProjectAdmission
        return ProjectAdmission.nomination_source(SimpleNamespace(source=source, project_uuid="p"), commit)

    def test_a_new_commit_is_brought_in_and_declared_and_jobs_start_from_it(self):
        from baton_v12.contracts import ContractRefusal
        from tools.creation_ports import NewJobBinding

        second = self.commit("second")
        source_refs = self.refs(self.source)
        main = git("-C", self.target, "rev-parse", "refs/heads/main")
        with self.assertRaises(ContractRefusal):
            self.admitted(second, self.workspace)
        self.assertEqual(NewJobBinding(self.destination).source_binding("p", "s")["revision"], self.first)

        code, out, err = self.invoke("update")
        self.assertEqual(code, 0, out + err)
        self.assertIn("commit        " + second + " (HEAD of " + self.source + ")", out)
        self.assertIn("declared base " + second + " (recorded in install-inputs.json)", out)
        self.assertIn("instance repository --instance " + self.selector, out)
        self.assertIn("job schedule '<job>' --instance " + self.selector, out)
        # 080 (review r2 C-e): filling only the words its label names resolves; nothing else is left to guess.
        from tests.tools.test_pool_apply import filled_template
        hint = out.splitlines()[out.splitlines().index("  a Job parked before now (`job create` without --schedule) is scheduled from it with:") + 1]
        self.assertIn("first replace <job> and ", hint)
        filled_template(self, hint, {"<job>": "0AB", "<task>": "t", "<criterion>": "c", "<path>": "p",
                                     "<template>": "implementation-review/4", "<new-file>": "/r.json"})
        self.assertIn("`job create --schedule` starts from " + second, out)
        self.assertIn("--source-commit " + second, out)
        tag = "refs/tags/baton/base/" + second
        for repository in (self.target, self.workspace):
            self.assertEqual(git("-C", repository, "rev-parse", tag), second)
        # New Jobs start from it, and `job schedule --source-commit` admits it.
        self.assertEqual(NewJobBinding(self.destination).source_binding("p", "s")["revision"], second)
        self.assertEqual(self.admitted(second, self.workspace)["revision"], second)
        held = json.loads(self.inputs.read_bytes())
        self.assertEqual((held["line_declared_base"], held["canonical_target_id"]), (second, second))
        # The source is only read; no branch of the instance moves.
        self.assertEqual(self.refs(self.source), source_refs)
        self.assertEqual(git("-C", self.target, "rev-parse", "refs/heads/main"), main)
        self.assertEqual(git("-C", self.workspace, "rev-parse", "HEAD"), self.first)

        # An exact older commit is named the same way.
        code, out, err = self.invoke("update", "--commit", self.first)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(NewJobBinding(self.destination).source_binding("p", "s")["revision"], self.first)

    def test_the_same_commit_again_is_the_same_answer_and_no_new_effect(self):
        second = self.commit("second")
        self.assertEqual(self.invoke("update", "--commit", second)[0], 0)
        before = self.state()
        stamp = self.inputs.stat().st_mtime_ns
        code, out, err = self.invoke("update", "--commit", second)
        self.assertEqual(code, 0, out + err)
        self.assertIn("unchanged: this instance already holds and declares " + second, out)
        self.assertIn("target        already holds it", out)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.inputs.stat().st_mtime_ns, stamp)

    def test_an_unknown_or_abbreviated_commit_is_refused_with_no_effect(self):
        self.commit("second")
        before = self.state()
        code, out, err = self.invoke("update", "--commit", "b" * 40)
        self.assertEqual(code, 2)
        self.assertIn("is not an object in the repository source " + self.source + ", not a commit", err + out)
        self.assertIn("instance repository update --instance " + self.selector, err + out)
        self.assertEqual(self.state(), before)
        code, out, err = self.invoke("update", "--commit", self.first[:12])
        self.assertEqual(code, 2)
        self.assertIn("--commit takes a full commit id", err + out)
        self.assertEqual(self.state(), before)

    def test_no_recorded_source_is_refused_naming_source(self):
        second = self.commit("second")
        git("-C", self.target, "remote", "remove", "origin")
        before = self.state()
        code, out, err = self.invoke("update")
        self.assertEqual(code, 2)
        self.assertIn("no repository source is recorded for this instance", err + out)
        self.assertIn("instance repository update --instance " + self.selector + " --source", err + out)
        self.assertEqual(self.state(), before)
        code, out, err = self.invoke("update", "--source", self.source)
        self.assertEqual(code, 0, out + err)
        self.assertIn("commit        " + second, out)

    def test_an_instance_without_repositories_is_refused_naming_the_install(self):
        destination = os.path.join(self.root, "folder", "bare", "instance")
        self.install(destination, ["--no-repositories"])
        selector = os.path.join(destination, "instance.json")
        held = Path(destination, "install-inputs.json").read_bytes()
        code, out, err = self.invoke("update", "--source", self.source, selector=selector)
        self.assertEqual(code, 2)
        self.assertIn("has no target repository", err + out)
        self.assertIn("--repository-source", err + out)
        self.assertEqual(Path(destination, "install-inputs.json").read_bytes(), held)

    def test_instance_repository_lists_the_new_declared_base(self):
        code, out, err = self.invoke()
        self.assertEqual(code, 0, out + err)
        self.assertIn("declared bases " + self.first, out)
        self.assertNotIn("OPERATOR-INDEPENDENT-REPOSITORY", out)
        self.assertIn("instance repository update --instance " + self.selector, out)
        second = self.commit("second")
        self.assertEqual(self.invoke("update")[0], 0)
        code, out, err = self.invoke()
        self.assertEqual(code, 0, out + err)
        self.assertIn("declared bases " + second, out)

    def test_the_installed_spelling_reaches_the_update(self):
        from tools import stack

        with mock.patch.object(stack, "main", return_value=0) as called, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = stack_command.cli(["instance", "repository", "update", "--commit", self.first,
                                      "--instance", self.selector])
        self.assertEqual(code, 0)
        self.assertEqual(called.call_args.args[0],
                         ["--instance=" + self.selector, "repository", "update", "--commit", self.first])

    def test_worker_sources_take_it_and_a_line_clone_reaches_it(self):
        """A worker source is cloned from the target; its Job's line is a plain clone of it
        (`checkout.clone_vector`) detached at the base, which only works if a clone carries C."""
        from tools import repository_update
        from tools.fresh_attempt_ports import DeploymentBinding

        worker = os.path.join(self.destination, "repo", "source-impl-a")
        git("clone", "-q", "--no-local", self.target, worker)
        configured = DeploymentBinding(self.destination).configuration()
        second = self.commit("second")
        with mock.patch.object(DeploymentBinding, "configuration",
                               lambda _self: dict(configured, workers=[{"worker_id": "impl-a", "role": "implementation"}])):
            self.assertEqual([one[0] for one in repository_update.planned(self.destination)],
                             ["target", "workspace", "source-impl-a"])
            code, out, err = self.invoke("update")
        self.assertEqual(code, 0, out + err)
        self.assertIn("source-impl-a fetched", out)
        self.assertEqual(self.admitted(second, worker)["revision"], second)
        line = os.path.join(self.root, "line")
        git("clone", "-q", "--no-hardlinks", "--no-local", worker, line)
        git("-C", line, "checkout", "-q", "--detach", second + "^{commit}")
        self.assertEqual(git("-C", line, "rev-parse", "HEAD"), second)

    # -- review r1 (2026-12-20): everything is proved before the first effect ------------------

    def worker(self, present=True):
        """One configured worker, impl-a, whose source is (or is not) cloned from the target."""
        from tools.fresh_attempt_ports import DeploymentBinding

        place = os.path.join(self.destination, "repo", "source-impl-a")
        if present:
            git("clone", "-q", "--no-local", self.target, place)
        configured = DeploymentBinding(self.destination).configuration()
        return place, mock.patch.object(DeploymentBinding, "configuration", lambda _self: dict(
            configured, workers=[{"worker_id": "impl-a", "role": "implementation"}]))

    def test_a_recorded_source_path_is_used_exactly_as_recorded(self):
        source = os.path.join(self.root, "spaced ")
        git("init", "-q", "-b", "main", source)
        git("-C", source, "commit", "-q", "--allow-empty", "-m", "first")
        destination = os.path.join(self.root, "folder", "spaced", "instance")
        self.install(destination, ["--repository-source", source])
        os.makedirs(os.path.join(self.root, "spaced"))      # what a stripped path would name instead
        second = git("-C", source, "commit", "-q", "--allow-empty", "-m", "second") or \
            git("-C", source, "rev-parse", "HEAD")
        code, out, err = self.invoke("update", selector=os.path.join(destination, "instance.json"))
        self.assertEqual(code, 0, out + err)
        self.assertIn("commit        " + second + " (HEAD of " + os.path.realpath(source) + ")", out)

    def test_a_source_that_is_or_overlaps_an_instance_repository_is_refused(self):
        self.commit("second")
        worker, configured = self.worker()
        with configured:
            before = self.state()
            for named in (self.workspace, worker, os.path.join(self.destination, "repo"), self.target):
                code, out, err = self.invoke("update", "--source", named)
                self.assertEqual(code, 2, named)
                self.assertIn("is or shares storage with this instance's own", out)
                self.assertIn("--source '<project checkout>'", out)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.refs(worker), self.refs(self.workspace))

    def test_an_alias_or_a_linked_worktree_of_an_instance_repository_is_refused(self):
        """Review r2: `host_git.shared_storage` (paths, links, (device, inode)) over the repositories
        and over their Git directories, so another name for one is refused as the source."""
        self.commit("second")
        alias = os.path.join(self.root, "alias")
        os.symlink(self.workspace, alias)
        linked = os.path.join(self.root, "linked")
        git("-C", self.workspace, "worktree", "add", "-q", "--detach", linked)
        before = self.state()
        for named, said in ((alias, "is or shares storage with this instance's own workspace repository"),
                            (linked, "through its Git directory " + os.path.join(self.workspace, ".git"))):
            code, out, err = self.invoke("update", "--source", named)
            self.assertEqual(code, 2, named)
            self.assertIn(said, out)
            self.assertEqual(self.state(), before)

    def test_an_unreadable_destination_refuses_before_the_target_fetches(self):
        """Review r2 C-b: Git's 128 (not a repository) is not its 1 (no such tag)."""
        self.commit("second")
        worker, configured = self.worker()
        before = self.state()
        os.rename(os.path.join(worker, ".git"), os.path.join(self.root, "kept.git"))
        os.mkdir(os.path.join(worker, ".git"))                 # an empty .git directory
        with configured:
            code, out, err = self.invoke("update")
        self.assertEqual(code, 2, out)
        self.assertIn("the source-impl-a repository " + worker + " cannot be read as a repository", out)
        self.assertEqual(self.state(), before)

    def test_a_missing_workspace_names_the_clone_that_recreates_it(self):
        self.commit("second")
        moved = os.path.join(self.root, "moved workspace")
        os.rename(self.workspace, moved)
        before = (self.inputs.read_bytes(), self.refs(self.target))
        code, out, err = self.invoke("update")
        self.assertEqual(code, 2, out)
        self.assertIn("`git clone --no-local " + self.target + " " + self.workspace + "`", out)
        self.assertNotIn("bootstrap repeat", out)
        self.assertEqual((self.inputs.read_bytes(), self.refs(self.target)), before)

    def test_a_recorded_source_path_that_is_not_utf_8_is_used_exactly(self):
        raw = os.path.join(os.fsencode(self.root), b"proj\xff")
        source = os.fsdecode(raw)
        git("init", "-q", "-b", "main", source)
        git("-C", source, "commit", "-q", "--allow-empty", "-m", "first")
        os.makedirs(os.path.join(self.root, "proj\ufffd"))     # what a replaced byte would name instead
        destination = os.path.join(self.root, "folder", "bytes", "instance")
        self.install(destination, ["--repository-source", source])
        git("-C", source, "commit", "-q", "--allow-empty", "-m", "second")
        second = git("-C", source, "rev-parse", "HEAD")
        code, out, err = self.invoke("update", selector=os.path.join(destination, "instance.json"))
        self.assertEqual(code, 0, out)
        self.assertIn("commit        " + second, out)

    def test_an_annotated_tag_id_is_refused_and_retry_lines_keep_the_operands(self):
        git("-C", self.source, "tag", "-a", "-m", "release", "v1")
        tag = git("-C", self.source, "rev-parse", "refs/tags/v1")
        before = self.state()
        code, out, err = self.invoke("update", "--source", self.source, "--commit", tag)
        self.assertEqual(code, 2)
        self.assertIn(tag + " is a tag in the repository source", out)
        self.assertIn("--source " + self.source + " --commit '<full id>'", out)
        self.assertIn("update --instance " + self.selector + " --source " + self.source + "`", out)
        self.assertEqual(self.state(), before)

    def test_a_missing_configured_worker_source_is_refused_before_any_fetch(self):
        self.commit("second")
        _place, configured = self.worker(present=False)
        before = self.state()
        with configured:
            code, out, err = self.invoke("update")
        self.assertEqual(code, 2)
        self.assertIn("configures repositories that are absent: source-impl-a", out)
        self.assertIn("instance bootstrap --inputs " + str(self.inputs), out)
        self.assertEqual(self.state(), before)

    def test_every_destination_is_proved_before_the_target_fetches(self):
        second = self.commit("second")
        worker, configured = self.worker()
        before = self.state()
        # A worker source whose .git is not a directory of its own (a gitfile) refuses before any fetch.
        os.rename(os.path.join(worker, ".git"), os.path.join(self.root, "moved.git"))
        Path(worker, ".git").write_text("gitdir: " + os.path.join(self.root, "moved.git") + "\n")
        with configured:
            code, out, err = self.invoke("update")
        self.assertEqual(code, 2, out)
        self.assertIn("not as bootstrap prepared them", out)
        self.assertEqual(self.state(), before)
        # A tag that already names another object anywhere refuses, and is never moved.
        os.remove(os.path.join(worker, ".git"))
        os.rename(os.path.join(self.root, "moved.git"), os.path.join(worker, ".git"))
        git("-C", worker, "tag", "baton/base/" + second, self.first)
        with configured:
            code, out, err = self.invoke("update")
        self.assertEqual(code, 2, out)
        self.assertIn("already holds refs/tags/baton/base/" + second + " at " + self.first, out)
        self.assertEqual(self.state(), before)
        self.assertEqual(git("-C", worker, "rev-parse", "refs/tags/baton/base/" + second), self.first)

    def test_only_the_installed_owner_may_update(self):
        from baton_v12.authority import Refusal
        from tools import project_catalog

        self.commit("second")
        before = self.state()
        with mock.patch.object(project_catalog, "_authenticate", side_effect=Refusal("not the installed owner")):
            code, out, err = self.invoke("update")
        self.assertEqual(code, 2)
        self.assertIn("only this instance's installed owner brings commits into it: not the installed owner", out)
        self.assertEqual(self.state(), before)

    def test_an_unreadable_install_document_is_said_not_reported_as_none(self):
        self.inputs.write_text("{not json")
        code, out, err = self.invoke()
        self.assertEqual(code, 0, out)
        self.assertIn(str(self.inputs) + " could not be read (JSONDecodeError)", out)
        self.assertNotIn("none configured", out)

    def test_the_declaration_under_umask_002_keeps_an_owner_mode_the_owner_check_accepts(self):
        """07S round 4 (Drift pilot): the one install-document writer set no mode, so umask 002 left it
        0664 and every later owner command refused it. It keeps the replaced file's mode, never wider."""
        import stat
        from tools import instance, project_catalog

        def mode():
            return stat.S_IMODE(self.inputs.stat().st_mode)

        selector = os.path.join(self.destination, "instance.json")
        for kept, message in ((0o644, "second"), (0o600, "third")):
            commit = self.commit(message)
            os.chmod(self.inputs, kept)
            previous = os.umask(0o002)
            try:
                code, out, err = self.invoke("update")
            finally:
                os.umask(previous)
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(self.inputs.read_bytes())["line_declared_base"], commit)
            self.assertEqual(mode(), kept)
            project_catalog._authenticate(instance.read(selector), selector)   # the owner check accepts it


if __name__ == "__main__":
    unittest.main()
