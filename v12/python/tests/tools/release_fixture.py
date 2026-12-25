"""Job 04A: shared disposable fixtures for `tests.tools.test_release` and `test_deploy`.

Not a test module. Everything is created under a temporary directory: a real
disposable Git repository standing in for the protected checkout (it is created,
committed and branched HERE, never the development repository), a release root,
and stand-in runtimes of ordinary files. The one command that would need a real
toolchain -- the bundle build, `just test-all`, `identity`, the clone's
worker-context writer (which fetches wheels), `docker build`, and an instance's
stop/start/status -- goes through an injected runner; Git is real. 04T: the
fixture commit carries the real worker recipes with a synthetic wheel lock
(`worker_context_fixture`), so the context is written by the real
`worker_image_context` from synthetic wheels and no package index is reached.
`just test-all` is stubbed at its process boundary: it writes the log (with the
source-identity header), the ledger and the before/after identities the real
recipe writes, for a two-group stand-in runner module the fixture commits.
"""
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from tests.tools import worker_context_fixture
from tools import build_stamp, instance, release, release_label, runtime_upgrade, worker_image_context

SCHEMAS = {"authority_store": 10, "job_store": 19, "control_store": 20, "integration_store": 6}
GIT_ENV = {"GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
           "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
           "GIT_AUTHOR_DATE": "2026-12-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-01T00:00:00Z",
           "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent"}


def git(repository, *operands):
    done = subprocess.run(["git", "-C", str(repository), *operands], capture_output=True, text=True,
                          env=dict(os.environ, **GIT_ENV), check=True)
    return done.stdout.strip()


# The tested commit's runner module, as far as a release reads it.
SUITE = '''GROUPS = ("alpha", "beta")
OPTIONAL_SKIPS = {"tests.alpha.test_a.C.test_optional": "owner ruling: needs a host feature"}
GROUP_MODULES = {}
GROUP_PACKAGES = {"alpha": ("tests.alpha",), "beta": ("tests.beta",)}


def module_of(test_id):
    parts = test_id.split(" (")[0].split(".")
    return ".".join(parts[:-2]) if parts[-2][:1].isupper() else ".".join(parts[:-1])


def group_of(module, explicit=GROUP_MODULES, packages=GROUP_PACKAGES):
    return next(name for name, held in packages.items() if module.startswith(held[0] + "."))
'''
IDS = {"alpha": ["tests.alpha.test_a.C.test_one", "tests.alpha.test_a.C.test_optional"],
       "beta": ["tests.beta.test_b.C.test_two"]}
DIGEST = "ab" * 32


# 07J: EXAMPLE VERSIONS, FIXTURE DATA -- the one place a test spells a version
# number that a fixture repository writes into its own VERSION, or a stand-in
# stamp carries. They are not copies of v12/python/VERSION: a test that needs
# the real version reads that file (`build_stamp.version()`), and
# test_version's guard allows the current number in tests ONLY on this line.
EXAMPLES = ("12.14.0", "12.14.1", "12.15.0")
FIRST_VERSION = EXAMPLES[0]
# Releases cut before 07J, which tests SEED as history (`Fixture.seed_history`) and never cut.
HISTORY = ("12.0.0-rc.1", "12.0.0-rc.13")


def write_sources(checkout, schemas=SCHEMAS, broker=2, version=FIRST_VERSION):
    """The constants a release reads from a commit's source."""
    (Path(checkout) / build_stamp.VERSION_FILE).parent.mkdir(parents=True, exist_ok=True)
    (Path(checkout) / build_stamp.VERSION_FILE).write_text(version + "\n")
    for store, (path, name) in release.STORE_SOURCES.items():
        place = Path(checkout) / path
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("%s = %d\n" % (name, schemas[store]))
    place = Path(checkout) / release.BROKER_SOURCE[0]
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text("BROKER_CONTRACT_VERSION = %d\n" % broker)
    (Path(checkout) / "v12" / "justfile").write_text("# fixture\n")
    (Path(checkout) / "v12" / release.INSTALL).write_text("# Installing the fixture release\n")
    # 04Z: the user documentation the commit ships, copied from this tree (INSTALL.md included).
    source = Path(__file__).resolve().parents[4]
    for page, _ in release.SHIPPED_DOCS:
        (Path(checkout) / page).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / page, Path(checkout) / page)
    worker_context_fixture.write_sources(Path(checkout) / "v12")
    # The commit's own context writer: its presence marks a commit made after 04T.
    place = Path(checkout) / release.CONTEXT_WRITER
    shutil.copyfile(Path(worker_image_context.__file__), place)
    (Path(checkout) / release.PARALLEL_TEST).write_text(SUITE)


def write_runtime(distro, which):
    """A stand-in one-folder runtime: a launcher, a library and an inner link."""
    distro = Path(distro)
    (distro / "_internal").mkdir(parents=True, exist_ok=True)
    (distro / release.COMMAND).write_text("#!/bin/sh\n# runtime " + which + "\n")
    os.chmod(distro / release.COMMAND, 0o755)
    (distro / "_internal" / "lib.so").write_text("library of " + which)
    os.symlink("lib.so", distro / "_internal" / "lib-link.so")


def unlock(directory):
    for place in [Path(directory)] + list(Path(directory).rglob("*")):
        if place.exists() and not place.is_symlink():
            os.chmod(place, 0o755 if place.is_dir() else 0o644)


def write_test_all(log, head, *, fail=None, skip=None, drift=False, exit=0):
    """What `just test-all LOG` leaves: the log with its identity header, the ledger, both identities."""
    stem = str(log)[:-4]
    collected = sorted(i for ids in IDS.values() for i in ids)
    optional = {"tests.alpha.test_a.C.test_optional": "needs a host feature"}
    required, failed = {}, []
    if skip:
        required[skip] = "skipped outside OPTIONAL_SKIPS"
    if fail:
        failed = [IDS[fail][0]]
    passed = sorted(set(collected) - set(optional) - set(required) - set(failed))
    ok = not (required or failed)
    ledger = {"collected": collected, "executed": collected, "passed": passed, "optional_skipped": optional,
              "required_skipped": required, "fixture_skipped": {}, "fixture_errors": {}, "failed": failed,
              "errors": [], "stray_errors": [], "expected_failures": [], "unexpected_successes": [],
              "duplicates": [], "unaccounted": [], "uncollected": [], "ok": ok, "groups": {"alpha": 2, "beta": 1}}
    after = ("cd" * 32) if drift else DIGEST
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    Path(stem + ".summary.json").write_text(json.dumps(ledger))
    for name, digest in ((".source.json", DIGEST), (".source-after.json", after)):
        Path(stem + name).write_text(json.dumps({"head": head, "changed_count": 0, "content_digest": digest}))
    Path(log).write_text(
        "[test-all] started 2026-12-15T00:00:00Z\n"
        "[test-all] source HEAD %s changed-files 0 consumed-input-files 2 content-digest %s scope v12\n"
        "[accounting] 3 collected -> %s\n%s"
        "[test-all] finished 2026-12-15T01:00:00Z exit %d\n" % (
            head, DIGEST, "OK" if ok else "FAILED",
            "[test-all] SOURCE DRIFT during the run\n" if drift
            else "[test-all] source unchanged during the run (content-digest %s)\n" % DIGEST,
            1 if not ok else exit))


class Runner:
    """Real Git; everything else answered here, and every call recorded."""

    def __init__(self, test):
        self.test = test
        self.calls = []
        # (verb, whether the addressed runtime serves the new spelling)
        self.spoken = []
        self.fail = {}
        self.stepped = []
        self.status = {"schema": "baton.v12.job-status/9", "canonical": True, "jobs": []}
        # How the stubbed `just test-all` run turns out.
        self.suite = {"fail": None, "skip": None, "drift": False, "exit": 0}
        self.test_runs = 0
        self.contexts = 0
        # 04X: each `--worker-images` plan upgrade-runtime was given, as it read it.
        self.plans = []
        # 0AD: the provider each worker image serves (claude unless named) and the images carrying other worker
        # code than this tree's (`read_image`), with each image `read_image` was asked for.
        self.image_providers = {}
        self.stale_images = set()
        self.unreadable_images = set()
        self.images_read = []

    def __call__(self, argv, *, cwd=None, env=None, timeout=None, log=None):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        if argv[0] == "git":
            return release._run(argv, cwd=cwd, env=dict(os.environ, **GIT_ENV), log=log)
        if argv[1:4] == ["-B", "-m", "tools.worker_image_context"]:
            # The clone's own context writer, at its process boundary: the real
            # writer of this tree, fed synthetic wheels for the clone's lock.
            self.contexts += 1
            if "context" in self.fail:
                return subprocess.CompletedProcess(argv, 1, "", self.fail["context"])
            clone, destination = Path(argv[4]), Path(argv[5])
            if not (clone / release.CONTEXT_WRITER).is_file():     # as `python -m` would answer
                return subprocess.CompletedProcess(argv, 1, "", "No module named tools.worker_image_context\n")
            wheels = destination.parent / "fixture-wheels"
            worker_context_fixture.write_wheels((clone / "v12/python/requirements.lock").read_text(), wheels)
            worker_image_context.write_context(clone, destination, wheels=wheels)
            return self.ok()
        if argv[0] == sys.executable and argv[1:4] == ["-I", "-B", "-c"]:
            # 04X: the adapter probe over a target's worker-context runs for
            # real: it imports only that context's own `provider_policy`.
            if "probe" in self.fail:
                return subprocess.CompletedProcess(argv, 1, "", self.fail["probe"])
            done = subprocess.run(argv, capture_output=True, text=True, timeout=120)
            return subprocess.CompletedProcess(argv, done.returncode, done.stdout, done.stderr)
        verb = next((a for a in argv[1:] if not a.startswith("-") and not a.startswith("/")), "")
        # 01L S6e: A RUNTIME SERVES ONE SPELLING. A runtime this fixture built
        # (it carries release.json) serves the new nouns; an installed
        # stand-in without one is rc.1-shaped and serves the old verbs. A
        # command in the other spelling is refused, as the real router does.
        new = release_label.read(Path(argv[0]).parent) is not None if argv[0] not in ("git", "just", "docker") else None
        if verb in ("instance", "scheduler"):
            if not new:
                return subprocess.CompletedProcess(argv, 2, "", "refused: no subcommand named " + repr(verb) + "\n")
            verb = argv[argv.index(verb) + 1]
        elif new and verb in ("start", "stop", "upgrade-runtime"):
            return subprocess.CompletedProcess(argv, 2, "", "refused: renamed: `" + verb + "` is now `instance "
                                               + verb + "`\n")
        self.spoken.append((verb, bool(new)))
        # AND THE INSTALLED COMMAND VERIFIES ITS SELECTOR FIRST, as
        # `instance.verify` does: a runtime swapped in under a selector that
        # still records the old one is refused by status, stop and start.
        if verb in ("status", "stop", "start") and "--instance" in argv:
            place = Path(argv[argv.index("--instance") + 1])
            if instance.read(place)["runtime"]["digest"] != instance.manifest(place.parent / "distro")["digest"]:
                return subprocess.CompletedProcess(argv, 2, "", "refused: the runtime at " + str(place.parent / "distro")
                                                   + " is not the one this instance records\n")
        if argv[0] == "just" and "test-all" in argv:
            self.test_runs += 1
            write_test_all(Path(argv[-1]), git(Path(argv[2]).parent.parent, "rev-parse", "HEAD"), **self.suite)
            return self.ok() if self.suite["exit"] == 0 and not self.suite["fail"] else \
                subprocess.CompletedProcess(argv, 1, "", "")
        if argv[0] == "just":
            out = Path(argv[-1]) / "out" / "distro"
            write_runtime(out, "built")
            return self.ok()
        if argv[0] == "docker":
            if "docker" in self.fail:
                return subprocess.CompletedProcess(argv, 1, "", self.fail["docker"])
            iid = argv[argv.index("--iidfile") + 1]
            Path(iid).write_text("sha256:" + ("c" if "codex" in " ".join(argv) else "d") * 64 + "\n")
            return self.ok()
        if verb == "pool" and argv[argv.index("pool") + 1] == "install-images":
            # 04X: the target runtime's installed command, at its process
            # boundary: the real one owner of image builds, with this runner's
            # docker stand-in.
            from tools import worker_image_install
            verb = "install-images"
            if verb in self.fail:
                return subprocess.CompletedProcess(argv, 1, "", self.fail[verb])
            option = {name: argv[argv.index(name) + 1] for name in ("--request-id", "--state", "--context")}
            record = worker_image_install.install(option["--context"], option["--state"], run=self,
                                                  request_id=option["--request-id"])
            return self.ok(json.dumps(record, sort_keys=True) + "\n")
        if verb in self.fail:
            return subprocess.CompletedProcess(argv, 1, "", self.fail[verb])
        if verb == "identity":
            label = release_label.read(Path(argv[0]).parent)
            commit = (label or {}).get("commit") or getattr(self.test, "commit", None)
            # 07J: the build stamp embeds the commit's VERSION file, as the real build does.
            embedded = self.embedded(commit)
            said = {"frozen": True, "version": embedded, "release": release_label.stated(label),
                    "build_stamp": {"commit": commit, "dirty": False, "version": embedded}}
            if new:
                said["cli_spelling"] = 2
            return self.ok(json.dumps(said))
        if verb == "status":
            return self.ok(json.dumps(self.status))
        if verb in ("stop", "start"):
            return self.ok(verb + "ped\n")
        if verb == "upgrade-runtime":
            place = argv[argv.index("--instance") + 1]
            distro = argv[argv.index("--distro") + 1]
            label = release_label.read(distro)

            def said(command, runtime, where):
                return {"frozen": True, "release": release_label.stated(label), "cli_spelling": 2,
                        "build_stamp": {"commit": label["commit"], "dirty": False}}
            stream = io.StringIO()
            # Job 015: these stand-in stores carry only a version, so the
            # Authority's in-place step is recorded here rather than run; it
            # is proven against a real rc.1-shaped store in test_runtime_upgrade.
            from unittest import mock
            from baton_v12.authority import Authority
            from tools import adapter_policy_upgrade as policy
            plan = argv[argv.index("--worker-images") + 1] if "--worker-images" in argv else None
            if plan is not None:
                self.plans.append(json.loads(Path(plan).read_text()))
            # 04X: the worker configuration batch is proven with a real
            # deployment in test_runtime_upgrade.AdapterPolicyCutover; here it
            # is a labelled stand-in that carries the request it was given.
            batch = mock.patch.multiple(
                policy, prepare=lambda document, place, wanted, prior_reader=None: dict(
                    request=wanted, before=["before"] * 2, after=[{}, {"workers": []}], qualification={}, previous_adapters={}),
                validate=lambda *_: None, publish=lambda *_: None, receipt=lambda batch: dict(request=batch["request"]))
            try:
                with mock.patch.object(Authority, "upgrade_store_in_place",
                                       side_effect=lambda path, **_: self.stepped.append(path)), batch:
                    runtime_upgrade.upgrade(place, distro, stream=stream, reader=lambda _s: self.status, identity_of=said,
                                            worker_images=plan, image_reader=self.read_image)
            except Exception as failure:                     # noqa: BLE001 -- a process exits non-zero
                from tools import command_errors
                return subprocess.CompletedProcess(argv, 1, stream.getvalue(), "\n".join(
                    ["error: " + str(failure)] + command_errors.exit_lines(failure)) + "\n")
            return self.ok(stream.getvalue())
        raise AssertionError("unexpected command " + repr(argv))

    def read_image(self, image):
        """0AD: a worker image's Baton files under /opt/baton, as `installed_worker.installed` answers, without an
        engine (a labelled stand-in): every file its provider's recipe installs (`installed_worker.layout`) with
        THIS tree's bytes -- the worker code a fixture release's worker-context carries -- or, for an image in
        `stale_images`, an older `claude_agent.py`."""
        from tools import installed_worker
        self.images_read.append(image)
        if image in self.unreadable_images:
            raise installed_worker.Unreadable("docker image inspect exited 1: Error: No such image: " + image)
        provider = self.image_providers.get(image, "claude")
        entry = installed_worker.PROVIDER_LAYOUTS[provider][0]
        files = {name: (worker_context_fixture.SOURCE / source).read_bytes()
                 for name, source in installed_worker.layout(worker_context_fixture.SOURCE, provider).items()}
        if image in self.stale_images:
            files["claude_agent.py"] += b"# the previous release's adapter\n"
        return {"Id": image, "Config": {"Entrypoint": ["python3", installed_worker.INSTALLED + "/" + entry]}}, files

    def embedded(self, commit):
        """What a build of `commit` embeds: its v12/python/VERSION (None when it has none)."""
        done = subprocess.run(["git", "-C", str(self.test.repository), "show", str(commit) + ":" + build_stamp.VERSION_FILE],
                              capture_output=True, text=True)
        return done.stdout[:-1] if done.returncode == 0 and done.stdout.endswith("\n") else (done.stdout or None)

    @staticmethod
    def ok(stdout=""):
        return subprocess.CompletedProcess([], 0, stdout, "")


class Fixture(unittest.TestCase):
    """A disposable repository on `main`, a release root and a gates directory."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="v12-release-")
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(unlock, self.temp.name)
        self.top = Path(self.temp.name)
        self.repository = self.top / "repo"
        self.repository.mkdir()
        git(self.repository, "init", "--quiet", "-b", "main")
        write_sources(self.repository)
        git(self.repository, "add", "-A")
        git(self.repository, "commit", "--quiet", "-m", "first")
        self.commit = git(self.repository, "rev-parse", "HEAD")
        self.tree = git(self.repository, "rev-parse", "HEAD^{tree}")
        self.base = self.top / "opt-baton"
        self.run = Runner(self)
        self.stream = io.StringIO()

    def build(self, sha=None, **operands):
        return release.build(sha or self.commit, base=self.base, repository=self.repository, stream=self.stream,
                             run=self.run, **operands)

    def release(self, **operands):
        """07J: no version is passed; the release is the repository HEAD's v12/python/VERSION (see `bump`)."""
        return release.release(base=self.base, repository=self.repository, stream=self.stream, run=self.run,
                               **operands)

    def seed_history(self, version, commit="0" * 40):
        """07J: an rc release made before 07J, written directly as it lies on disk (a manifest in
        releases/<version>/), because no new rc release can be cut."""
        place = self.base / "releases" / version
        place.mkdir(parents=True)
        (place / "MANIFEST.json").write_text(json.dumps({"schema": release.MANIFEST_SCHEMA, "version": version,
                                                         "commit": commit}) + "\n")
        return place

    def bump(self, version):
        """07J: a release's version is its commit's VERSION file, so a new version is a new commit on main."""
        (self.repository / build_stamp.VERSION_FILE).write_text(version + "\n")
        git(self.repository, "commit", "--quiet", "-am", "version " + version)
        self.commit = git(self.repository, "rev-parse", "HEAD")
        self.tree = git(self.repository, "rev-parse", "HEAD^{tree}")
        return self.commit

    def instance(self, name="acme", *, channel=None, schemas=SCHEMAS, homes=None):
        """A stopped stand-in instance with real SQLite stores carrying schema versions. 061: it is
        installed where a fresh bootstrap puts it, at <instances root>/<project>/instance."""
        homes = homes or self.top / "instances"
        destination = homes / name / "instance"
        places = instance.layout(str(destination))
        write_runtime(places["distro"], "installed " + name)
        for key in ("stores", "repository", "logs", "state"):
            Path(places[key]).mkdir(parents=True, exist_ok=True)
        for store, version in schemas.items():
            with sqlite3.connect(places[store]) as connection:
                connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
                connection.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(version),))
            connection.close()
        document = instance.emit(str(destination), authority_uuid="0" * 31 + "a",
                                 identity={"frozen": True, "build_stamp": {"commit": "a" * 40}},
                                 runtime=instance.manifest(places["distro"]), now=1.0)
        if channel is None:
            del document["channel"]          # a selector written before Job 04A
        else:
            document["channel"] = channel
        instance.publish(places["instance"], document)
        return Path(places["instance"])
