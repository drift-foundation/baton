"""05J: worker builds get a disk-backed, executable, sized TMPDIR.

LABELLED SIMULATION. The provider is the adapter's injected process-running
capability, as in `test_claude_agent`: simulated-provider coverage, never live
evidence. The mounts are `worker_temp`'s simulated ones (a real disk-backed
directory standing in for `/scratch`, and a mount-table line standing in for
the verifier's bind). What is REAL: the build probe writes more than the
64 MiB the runtime `/tmp` holds and EXECUTES A COPIED ELF BINARY out of
`TMPDIR`, as a configure check does; the polling guard; the confirmed stop of
real double-forked, `setsid` and late-forking processes; the Job store's
reservation held by the scheduler allocation (real `JobStore`, real
`scheduler.reserve`); the delivery document, reclaim, and every refusal.
Docker itself (that a mount point cannot be renamed, EBUSY) is not
exercised; the composed `--mount` argv is.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

from tests.manager import disk_roots
from tests.manager import test_claude_agent as adapter_cases
from tests.manager import worker_temp

import claude_agent                                          # noqa: E402
import codex_agent                                           # noqa: E402
from claude_agent import ClaudeAgent, TaskRefusal, TempSpaceRefusal  # noqa: E402

MIB = 1024 * 1024
# More than the whole runtime `/tmp` (64 MiB), which is the defect's size.
PROBE_BYTES = 80 * MIB
TRUE = shutil.which("true", path="/usr/bin:/bin")


def build_probe(environment):
    """What a compiler and a configure check do with TMPDIR, for real: write
    a large object, then copy in a REAL ELF executable and run it."""
    temporary = environment["TMPDIR"]
    chunk = os.urandom(MIB)
    with open(os.path.join(temporary, "object.o"), "wb") as written:
        for _ in range(PROBE_BYTES // MIB):
            written.write(chunk)
    program = os.path.join(temporary, "conftest")
    shutil.copyfile(TRUE, program)
    os.chmod(program, 0o700)
    with open(program, "rb") as reading:
        assert reading.read(4) == b"\x7fELF", "the probe runs a real binary"
    return subprocess.run([program], env={"PATH": "/usr/bin:/bin", **environment},
                          capture_output=True, timeout=30).returncode


def memory_backed(place):
    from baton_v12.worker_manager import source_boundary
    return source_boundary.filesystem_of(place) in source_boundary.MEMORY_FILESYSTEMS


def inside(place, root):
    place, root = os.path.realpath(place), os.path.realpath(root)
    return os.path.commonpath((place, root)) == root


def delivery(scratch, size, command=worker_temp.COMMAND):
    """Rewrite the delivered document with a bound the manager's floor would
    refuse, so a small probe can cross it. The worker holds what it reads."""
    place = os.path.join(scratch, claude_agent.TEMP_SPACE_DOCUMENT)
    attempt = os.path.basename(os.path.dirname(scratch))
    if os.path.exists(place):
        os.chmod(place, 0o644)
    with open(place, "w", encoding="utf-8") as written:
        json.dump({"schema": claude_agent.TEMP_SPACE_SCHEMA, "attempt_id": attempt, "bytes": size,
                   "setting": claude_agent.TEMP_SPACE_SETTING, "command": command}, written)


def alive(pid):
    """Whether `pid` is a live (non-zombie) process."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as reading:
            raw = reading.read()
    except FileNotFoundError:
        return False
    return raw[raw.rindex(b")") + 2:].split()[0] != b"Z"


def reap(case, pidfile):
    """Cleanup: never leave a test's daemon behind, whatever the outcome."""
    def kill():
        try:
            pid = int(open(pidfile).read())
        except (OSError, ValueError):
            return
        try:
            os.kill(pid, 9)
        except OSError:
            pass
    case.addCleanup(kill)


class DiskTemp(adapter_cases.AdapterCase):
    """An AdapterCase (which already has the delivered temp space)."""

    def small(self, size):
        """A bound below the floor, held by the worker as delivered."""
        self.enterContext(mock.patch.object(claude_agent, "TEMP_SPACE_MIN_BYTES", 1))
        delivery(self.temp_scratch, size)

    def probing(self, seen):
        """A provider and verifier that each run the build probe."""
        inner = self.provider(edits={"preflight.py": "def _observed_readable():\n    return False\n"})

        def run(argv, **options):
            answered = inner(argv, **options)
            environment = self.calls[-1][1]["resolved_env"]
            seen.append((argv[0], environment, dict(self.calls[-1][1]["env"]),
                         build_probe(environment)))
            return answered

        return run


class TheBuildTempIsOnDiskAndExecutable(DiskTemp):

    def test_a_real_binary_runs_from_tmpdir_in_the_provider_and_the_verifier(self):
        seen = []
        answer = ClaudeAgent(run=self.probing(seen), home=self.scratch).work(
            {"contract": "the frozen task"}, list(adapter_cases.DECLARED))
        self.assertEqual(answer["disposition"], "completed", answer)
        self.assertEqual([one[0] for one in seen], [claude_agent.PROVIDER_PROGRAM, "python3"])
        temporaries = set()
        for program, environment, named, status in seen:
            with self.subTest(child=program):
                self.assertEqual(status, 0)
                temporary = environment["TMPDIR"]
                # An ordinary pathname a compiler's grandchildren resolve.
                self.assertEqual(named["TMPDIR"], temporary)
                temporaries.add(temporary)
                self.assertTrue(inside(temporary, self.temp_scratch), temporary)
                self.assertFalse(memory_backed(temporary), temporary)
                self.assertGreater(os.path.getsize(os.path.join(temporary, "object.o")), 64 * MIB)
                for protected in (claude_agent.CREDENTIAL_ROOT, environment["HOME"]):
                    self.assertFalse(inside(temporary, protected))
                    self.assertFalse(inside(protected, temporary))
                if program == claude_agent.PROVIDER_PROGRAM:
                    # The provider's HOME is adapter bookkeeping on the private scratch.
                    self.assertTrue(inside(environment["HOME"], self.scratch))
                else:
                    # 07X: the verifier's HOME and caches are its own disk mounts.
                    self.assertEqual({name: environment[name] for name, _target in claude_agent.VERIFIER_ROOT_TARGETS},
                                     dict(claude_agent.VERIFIER_ROOT_TARGETS))
                    for name, place in claude_agent.VERIFIER_ROOT_TARGETS:
                        self.assertTrue(inside(place, self.temp_scratch), place)
                        self.assertFalse(memory_backed(place), place)
        # The verifier's TMPDIR is the manager's fixed mount, the provider's
        # its own per-run disk root.
        self.assertEqual(seen[1][1]["TMPDIR"], self.verifier_temp)
        self.assertTrue(inside(seen[0][1]["TMPDIR"], self.temp_parent()))
        self.assertEqual(len(temporaries), 2)

    def test_the_codex_adapter_launches_its_provider_with_the_disk_tmpdir(self):
        """Through the shared launch path (`_ran_provider` -> `_run_provider`)
        with Codex's own selection and retained provider home."""
        import provider_policy as policy
        from tests.manager import codex_fixtures as fixture
        home = os.path.join(self.home, "provider-home")
        os.mkdir(home, 0o700)
        slots = os.path.join(self.home, "slots")
        os.mkdir(slots)
        with open(os.path.join(slots, "codex"), "wb") as written:
            written.write(b"SYNTHETIC SEED ONLY")
        launched = []

        def run(argv, **options):
            launched.append((list(argv), options["env"], build_probe(options["env"])))
            return subprocess.CompletedProcess(argv, 0, None, None)

        with fixture.simulated(policy, home=home), mock.patch.object(claude_agent, "CREDENTIAL_ROOT", slots):
            agent = codex_agent.CodexAgent(run=run)
            agent._seen = {"schema": "baton.worker-launch/6", "role": "implementation",
                           "provider_selection": fixture.delivered(policy),
                           "job_execution": {"attempt_id": "fixture-attempt", "job_id": "fixture-job"}}
            environments = agent._child_environments(self.scratch)
            provider = agent._revalidated_environment(self.scratch, environments["provider"])
            status, _record, _partial = agent._ran_provider(
                ["codex", "exec", "work"], cwd=self.outputs, seconds=60, env=provider)
        self.assertEqual(status, 0)
        (argv, environment, probed), = launched
        self.assertEqual(argv[0], "codex")
        self.assertEqual(probed, 0)
        self.assertEqual(environment["HOME"], home)
        temporary = environment["TMPDIR"]
        self.assertTrue(inside(temporary, self.temp_parent()), temporary)
        self.assertFalse(memory_backed(temporary))
        for protected in (home, slots):
            self.assertFalse(inside(temporary, protected))
            self.assertFalse(inside(protected, temporary))

    def test_the_selected_verifier_layout_gets_the_disk_mount(self):
        """The selected trusted layout's tmpfs roots are still proved, and
        back no variable (07X): TMPDIR, HOME and the caches are the disk
        mounts, proved and held the same way."""
        agent = ClaudeAgent(home=self.scratch)
        base = os.path.join(self.home, "selected")
        os.makedirs(base)
        roots = {}
        for name in ("HOME", "TMPDIR", "XDG_CACHE_HOME", "PYTHONPYCACHEPREFIX"):
            roots[name] = os.path.join(base, name.lower())
            os.mkdir(roots[name], 0o700)
        digest = adapter_cases.TheVerifierLayoutIsSelectedAndProved.digest_for(roots)
        selection = {"schema": ClaudeAgent.LAYOUT_SCHEMA, "layout_digest": digest, "roots": roots,
                     "filesystem": "tmpfs", "options": ["rw", "noexec", "nosuid", "nodev"], "mode": 0o700,
                     "uid": os.getuid(), "gid": os.getgid(), "image_digest": "sha256:" + "a" * 64,
                     "profile_digest": "sha256:" + "d" * 64, "policy_digest": "sha256:" + "c" * 64,
                     "adapter_digest": "sha256:" + "b" * 64}
        document = os.path.join(self.home, "verifier-layout.json")
        marker = os.path.join(self.home, "layout-marker.json")
        with open(document, "w", encoding="utf-8") as written:
            json.dump(selection, written)
        with open(marker, "w", encoding="utf-8") as written:
            json.dump({"schema": ClaudeAgent.MARKER_SCHEMA, "layout_digest": digest, "roots": roots,
                       "filesystem": ClaudeAgent.LAYOUT_FILESYSTEM, "options": list(ClaudeAgent.LAYOUT_OPTIONS),
                       "mode": ClaudeAgent.LAYOUT_MODE}, written)
        facts = dict(ClaudeAgent._mount_facts())
        for index, place in enumerate(roots.values()):
            facts[place] = {"mount_id": str(100 + index), "parent_id": "0", "device": "0:99", "root": "/",
                            "point": place, "options": {"rw", "noexec", "nosuid", "nodev", "relatime"},
                            "filesystem": "tmpfs", "super_options": {"rw", "size=4096k"}}
        with mock.patch.object(ClaudeAgent, "LAYOUT_DOCUMENT", document), \
                mock.patch.object(ClaudeAgent, "LAYOUT_MARKER", marker), \
                mock.patch.object(ClaudeAgent, "LAYOUT_ROOTS", roots), \
                mock.patch.object(ClaudeAgent, "_mount_facts", classmethod(lambda cls, place=None: facts)), \
                mock.patch.object(ClaudeAgent, "_proved_ancestors", lambda self, place, facts: None):
            environments = agent._child_environments(self.scratch)
            pinned, held = agent._verifier_temp_pinned(
                *agent._pinned_environment(self.scratch, environments["verification"]))
            self.addCleanup(lambda: [os.close(one) for _n, one in held])
            self.assertEqual(pinned["TMPDIR"], self.verifier_temp)
            for name, place in claude_agent.VERIFIER_ROOT_TARGETS:
                self.assertEqual(pinned[name], place)
                self.assertNotEqual(pinned[name], roots[name])
            self.assertEqual(sorted(name for name, _one in held), sorted(("TMPDIR", *dict(claude_agent.VERIFIER_ROOT_TARGETS))))
            agent._revalidated_directories(pinned, held)
            self.assertEqual(build_probe({"TMPDIR": pinned["TMPDIR"]}), 0)
            # 07X: and 6 MiB in each of HOME and the caches -- past the 4 and
            # 8 MiB tmpfs roots this layout selected -- lands on the disk mounts.
            report = os.path.join(self.home, "gate.json")
            probe = subprocess.run([sys.executable, "-I", "-c", GATE_PROBE, self.slot, report, "6"],
                                   env=dict(pinned, PATH="/usr/bin:/bin"), capture_output=True, timeout=120)
            self.assertEqual(probe.returncode, 0, probe.stderr)
            with open(report, encoding="utf-8") as reading:
                seen = json.load(reading)
            seen.pop("credential")
            self.assertEqual(seen, {name: [place, 6 * MIB] for name, place in claude_agent.VERIFIER_ROOT_TARGETS})


# 07X: what a package manager does in a verification gate, for real: fill a
# cache under HOME, XDG_CACHE_HOME and the bytecode root well past the 4 and
# 8 MiB the image's tmpfs roots held, then try the credential slot.
GATE_PROBE = """
import json, os, sys
seen = {}
for name in ("HOME", "XDG_CACHE_HOME", "PYTHONPYCACHEPREFIX"):
    room = os.path.join(os.environ[name], "pip", "http")
    os.makedirs(room)
    with open(os.path.join(room, "blob"), "wb") as written:
        for _ in range(int(sys.argv[3])):
            written.write(os.urandom(1024 * 1024))
    seen[name] = [os.environ[name], os.path.getsize(os.path.join(room, "blob"))]
try:
    with open(sys.argv[1], "rb") as reading:
        reading.read()
    seen["credential"] = "read"
except PermissionError:
    seen["credential"] = "denied"
with open(sys.argv[2], "w") as written:
    json.dump(seen, written)
"""


class TheGateCachesAreOnTheDiskTempSpace(DiskTemp):

    def test_07x_a_gate_filling_its_home_and_caches_passes_and_cannot_read_credentials(self):
        """The Drift pilot's Job 000: pip/npm caches filled the 4 MiB tmpfs
        HOME and XDG_CACHE_HOME at once. Each root is now the Run's disk temp
        space, so 6 MiB in each passes, the bytes count in the manager's
        measurement of the attempt, and the real Landlock boundary the
        adapter composes still denies the credential slot."""
        from baton_v12.worker_manager import temp_space
        report = os.path.join(self.home, "gate.json")
        inner = self.provider(edits={"harness.py": "print('now covered')\n"})

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                return inner(argv, **options)
            return subprocess.run([sys.executable, "-I", "-c", GATE_PROBE, self.slot, report, "6"], **options)

        answer = ClaudeAgent(run=run, home=self.scratch).work({"contract": "t"}, list(adapter_cases.DECLARED))
        self.assertEqual(answer["disposition"], "completed", answer)
        with open(report, encoding="utf-8") as reading:
            seen = json.load(reading)
        self.assertEqual(seen.pop("credential"), "denied")
        self.assertEqual(seen, {name: [place, 6 * MIB] for name, place in claude_agent.VERIFIER_ROOT_TARGETS})
        for place, _size in seen.values():
            self.assertTrue(inside(place, self.temp_scratch), place)
            self.assertFalse(memory_backed(place), place)
        self.assertGreaterEqual(temp_space.attempt_usage(self.temp_storage, self.temp_attempt_id).total, 18 * MIB)


    def test_07x_a_home_or_cache_mount_that_is_memory_or_no_mount_refuses_before_the_provider(self):
        """The layout proof discipline, for each new root: a verifier HOME,
        cache or bytecode root that the kernel lists as tmpfs, or does not
        list as a mount at all, refuses before any child, as TMPDIR does."""
        table = ClaudeAgent.MOUNTINFO
        with open(table, encoding="utf-8") as reading:
            shipped = reading.read()

        def restore():
            with open(table, "w", encoding="utf-8") as writing:
                writing.write(shipped)

        self.addCleanup(restore)
        for name, place in claude_agent.VERIFIER_ROOT_TARGETS:
            line = next(one for one in shipped.splitlines(True) if f" / {place} " in one)
            for changed, said in ((line.replace(" - ext4 ", " - tmpfs "), "is on tmpfs, not disk"),
                                  ("", "is not a mount point")):
                with self.subTest(root=name, said=said):
                    with open(table, "w", encoding="utf-8") as writing:
                        writing.write(shipped.replace(line, changed))
                    run = mock.Mock(side_effect=AssertionError("no child may start"))
                    with self.assertRaisesRegex(TempSpaceRefusal, said):
                        ClaudeAgent(run=run, home=self.scratch).work({"contract": "t"}, list(adapter_cases.DECLARED))
                    run.assert_not_called()


class TheVerifierTempCannotBeReplaced(DiskTemp):

    def test_replacing_the_verifier_tmpdir_during_the_provider_turn_refuses(self):
        """A provider (same uid) renames the verifier directory aside and puts
        a fresh one at the name. The re-proof finds another object, and the
        verifier never runs. In a real runtime the name is a mount point and
        the rename itself fails (EBUSY); that kernel fact is not driven here."""
        calls = []

        def run(argv, **options):
            calls.append(argv[0])
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"), "print('now covered')\n")
                os.rename(self.verifier_temp, self.verifier_temp + "-moved")
                os.mkdir(self.verifier_temp, 0o700)
                return subprocess.CompletedProcess(argv, 0, None, None)
            self.fail("the verifier ran over a replaced TMPDIR")

        with self.assertRaisesRegex(TaskRefusal, "no longer names the mounted directory"):
            ClaudeAgent(run=run, home=self.scratch).work({"contract": "t"}, list(adapter_cases.DECLARED))
        self.assertEqual(calls, [claude_agent.PROVIDER_PROGRAM])

    def test_a_verifier_tmpdir_that_is_not_a_mount_point_refuses_before_the_provider(self):
        self.enterContext(worker_temp.bound(self.temp_scratch, mounted=False))
        run = mock.Mock(side_effect=AssertionError("no child may start"))
        with self.assertRaisesRegex(TaskRefusal, "is not a mount point"):
            ClaudeAgent(run=run, home=self.scratch).work({"contract": "t"}, list(adapter_cases.DECLARED))
        run.assert_not_called()

    def test_what_the_provider_plants_in_the_verifier_tmpdir_is_removed(self):
        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"), "print('now covered')\n")
                os.symlink(claude_agent.CREDENTIAL_ROOT, os.path.join(self.verifier_temp, "planted"))
                return subprocess.CompletedProcess(argv, 0, None, None)
            self.assertEqual(os.listdir(options["env"]["TMPDIR"]), [])
            return subprocess.CompletedProcess(argv, 0, None, None)

        answer = ClaudeAgent(run=run, home=self.scratch).work({"contract": "t"}, list(adapter_cases.DECLARED))
        self.assertEqual(answer["disposition"], "completed", answer)


class NoDeliveryNoFallback(DiskTemp):

    def test_a_missing_scratch_refuses_before_any_child_with_the_reason(self):
        with mock.patch.object(claude_agent, "TEMP_DISK_ROOT", os.path.join(self.home, "absent")):
            run = mock.Mock(side_effect=AssertionError("no child may start"))
            with self.assertRaises(TaskRefusal) as raised:
                ClaudeAgent(run=run, home=self.scratch).work({"contract": "t"}, list(adapter_cases.DECLARED))
        said = str(raised.exception)
        self.assertIn("/absent/.baton-temp-space.json is absent", said)
        self.assertIn("never falls back to the 64 MiB noexec /tmp", said)
        self.assertIn("No supported command fixes this", said)
        run.assert_not_called()

    def test_a_missing_or_malformed_delivery_refuses(self):
        place = os.path.join(self.temp_scratch, claude_agent.TEMP_SPACE_DOCUMENT)
        os.chmod(place, 0o644)
        os.unlink(place)
        with self.assertRaisesRegex(TempSpaceRefusal, "is absent"):
            ClaudeAgent()._temp_space_delivered()
        with open(place, "w", encoding="utf-8") as written:
            json.dump({"schema": claude_agent.TEMP_SPACE_SCHEMA, "bytes": "big"}, written)
        with self.assertRaisesRegex(TempSpaceRefusal, "is not a baton.v12.temp-space/3 document"):
            ClaudeAgent()._temp_space_delivered()

    def test_a_memory_or_noexec_scratch_refuses(self):
        real = os.path.realpath(self.temp_scratch)
        facts = {real: {"filesystem": "tmpfs", "options": {"rw"}}}
        with mock.patch.object(ClaudeAgent, "_mount_facts", classmethod(lambda cls, place=None: facts)):
            with self.assertRaisesRegex(TaskRefusal, "on tmpfs, not disk"):
                ClaudeAgent(home=self.scratch)._temp_root()
        facts = {real: {"filesystem": "ext4", "options": {"rw", "noexec"}}}
        with mock.patch.object(ClaudeAgent, "_mount_facts", classmethod(lambda cls, place=None: facts)):
            with self.assertRaisesRegex(TaskRefusal, "mounted noexec"):
                ClaudeAgent(home=self.scratch)._temp_root()

    def test_a_provider_rewrite_of_the_delivery_does_not_move_the_bound(self):
        agent = ClaudeAgent(home=self.scratch)
        agent._child_environments(self.scratch)
        delivery(self.temp_scratch, 2 ** 50, "forged --bytes")
        self.assertEqual(agent._temp_space_delivered()["bytes"], 256 * MIB)

    def test_a_scratch_overlapping_a_credential_or_provider_home_refuses(self):
        for overlapping in (os.path.join(self.temp_scratch, "credentials"), os.path.dirname(self.temp_scratch)):
            with self.subTest(credential_root=overlapping), \
                    mock.patch.object(claude_agent, "CREDENTIAL_ROOT", overlapping):
                with self.assertRaisesRegex(TaskRefusal, "overlaps the credential or provider-home root"):
                    ClaudeAgent(home=self.scratch)._temp_root()
        with mock.patch.object(ClaudeAgent, "_retained_home", return_value=self.temp_scratch):
            with self.assertRaisesRegex(TaskRefusal, "overlaps the credential or provider-home root"):
                ClaudeAgent(home=self.scratch)._temp_root()


class Engine:
    """A SIMULATED engine and control record for one composition: `runtime`
    maps attempt id -> (execution_runtime, positively ended before start),
    `ids` gives an attempt a runtime id, `stops` records every stop ordered,
    and `after_stop` is the state the engine answers once a stop is ordered
    (None: it keeps answering what `runtime` says)."""

    def __init__(self, runtime):
        self.runtime, self.ids, self.stops, self.after_stop, self.down = runtime, {}, [], None, False
        # `cleanups`: an attempt's cleanup axis where it is not the default
        # (`destroyed` complete, anything else pending).
        self.cleanups = {}
        # `accepts`: the engine accepts a stop order; `observes`: what it
        # answers the runtime is after one (None: what `runtime` records).
        self.accepts, self.observes = True, None

    def state(self, control, attempt):
        if attempt not in self.runtime:
            return None
        return {"execution_runtime": self.runtime[attempt][0], "runtime_id": self.ids.get(attempt),
                "cleanup": self.cleanups.get(attempt, "complete" if self.runtime[attempt][0] == "destroyed" else "pending")}

    def stop(self, request):
        """The engine's answer in the real adapter's shape (`OciAdapter.
        _stopped`): whether it ACCEPTED the order (`accepts`), and what it
        observed of the exact runtime afterwards."""
        if self.down:
            raise OSError("engine down")
        self.stops.append(request)
        observed = "running"
        for attempt, runtime_id in self.ids.items():
            if runtime_id == request["runtime_id"]:
                if self.after_stop is not None and self.accepts:
                    self.runtime[attempt] = (self.after_stop, False)
                observed = self.observes or self.runtime[attempt][0]
        return {"runtime_id": request["runtime_id"], "ordered": self.accepts, "state": observed, "why": None}


def composition(storage, owner, runtime, engine=None):
    """A worker composition's temp-space surface over REAL owners: the real
    `_SingleWorker` methods and a real `_TempSpaceOwner` (Job store), with
    the control store's runtime record and the engine SIMULATED (`Engine`)."""
    import functools
    from tools import single_worker
    engine = engine or Engine(runtime)
    held = types.SimpleNamespace(given={"workspace_storage": storage}, stage=None, _temp_owner=owner,
                                 control=None, group=None, engine=engine, judgment_document=None,
                                 _TEMP_NO_WRITER=single_worker._SingleWorker._TEMP_NO_WRITER,
                                 _TEMP_STOPPED=single_worker._SingleWorker._TEMP_STOPPED,
                                 _TEMP_SWEEP=single_worker._SingleWorker._TEMP_SWEEP,
                                 _TEMP_SETTLED=single_worker._SingleWorker._TEMP_SETTLED,
                                 _TEMP_FAILURE_REASON=getattr(single_worker._SingleWorker, "_TEMP_FAILURE_REASON", None),
                                 _TEMP_UNSTARTED_NO_FIX=getattr(single_worker._SingleWorker, "_TEMP_UNSTARTED_NO_FIX", None),
                                 _temp_runtime=lambda attempt: runtime.get(attempt, (None, False)),
                                 _adapter=lambda *_operands, **_named: engine)
    for name in ("_temp_space", "_temp_space_reclaimed", "_temp_space_settled", "_temp_space_swept", "_temp_space_remainder", "_temp_space_ticked",
                 "_temp_space_judged", "_temp_space_gate", "_temp_space_enforced", "_temp_space_stopped",
                 "_temp_space_ceased", "_temp_space_read", "_temp_space_final", "_temp_stop_adapter", "_temp_reconcile",
                 "_temp_space_at_cessation", "_temp_space_ending_adapter",
                 "_temp_space_failure_settled", "temp_space_failure_refused",
                 "release_unstarted_temp_space", "recover_unstarted_temp_space", "_reconcile_stale_runtime"):
        if hasattr(single_worker._SingleWorker, name):      # a tree without it fails the test that needs it
            setattr(held, name, functools.partial(getattr(single_worker._SingleWorker, name), held))
    return held


class EveryRoleProvesItsDelivery(DiskTemp):

    def test_every_role_entry_proves_the_delivery_before_its_first_child(self):
        """`_child_environments` proves the document and the verifier mount;
        every role entry calls it before any provider or verification child
        (read from the adapter's own source, so a new role path that skipped
        it fails here)."""
        import ast
        import inspect
        import textwrap
        children = {"_provider", "_ran", "_ran_provider", "_reviewer_check", "_verify",
                    "_verified_context", "invoke_provider"}
        for name in ("_work", "_research", "_review", "invoke_provider"):
            with self.subTest(entry=name):
                tree = ast.parse(textwrap.dedent(inspect.getsource(getattr(ClaudeAgent, name))))
                calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                         and isinstance(node.func, ast.Attribute)]
                proved = min((node.lineno for node in calls if node.func.attr == "_child_environments"),
                             default=None)
                first = min((node.lineno for node in calls if node.func.attr in children
                             and node.func.attr != name), default=None)
                self.assertIsNotNone(proved)
                if first is not None:
                    self.assertLessEqual(proved, first)

    def test_the_proof_refuses_without_the_mount_or_the_document(self):
        agent = ClaudeAgent(home=self.scratch)
        with worker_temp.bound(self.temp_scratch, mounted=False):
            with self.assertRaisesRegex(TempSpaceRefusal, "is not a mount point"):
                agent._child_environments(self.scratch)
        os.chmod(os.path.join(self.temp_scratch, claude_agent.TEMP_SPACE_DOCUMENT), 0o644)
        os.unlink(os.path.join(self.temp_scratch, claude_agent.TEMP_SPACE_DOCUMENT))
        with self.assertRaisesRegex(TempSpaceRefusal, "is absent"):
            ClaudeAgent(home=self.scratch)._child_environments(self.scratch)


class TheAdapterAndTheManagerSpellOneContract(unittest.TestCase):

    def test_the_constants_agree(self):
        from baton_v12.worker_manager import oci, source_boundary, temp_space
        self.assertEqual(claude_agent.TEMP_SPACE_DOCUMENT, temp_space.DOCUMENT)
        self.assertEqual(claude_agent.TEMP_SPACE_SCHEMA, temp_space.DELIVERY_SCHEMA)
        self.assertEqual(claude_agent.TEMP_SPACE_SETTING, temp_space.SETTING)
        self.assertEqual(claude_agent.TEMP_SPACE_PREFIX, temp_space.TEMP_PREFIX)
        self.assertEqual(claude_agent.TEMP_SPACE_VERIFIER_DIRECTORY, temp_space.VERIFIER_DIRECTORY)
        self.assertEqual(claude_agent.TEMP_SPACE_MIN_BYTES, temp_space.MIN_BYTES)
        self.assertEqual(temp_space.DEFAULT_BYTES, 20 * 1024 ** 3)
        # The SHIPPED values: this process emulates a delivery over them.
        self.assertEqual(worker_temp.SHIPPED["TEMP_DISK_ROOT"], oci.SCRATCH_TARGET)
        self.assertEqual(worker_temp.SHIPPED["VERIFIER_TEMP_TARGET"], oci.VERIFIER_TEMP_TARGET)
        # 07X: TMPDIR's target first, then HOME's and the caches', in the
        # order of the manager's directories; each directly under `/`.
        self.assertEqual((worker_temp.SHIPPED["VERIFIER_TEMP_TARGET"],
                          *(target for _name, target in worker_temp.SHIPPED["VERIFIER_ROOT_TARGETS"])),
                         oci.VERIFIER_TARGETS)
        self.assertEqual([name for name, _target in worker_temp.SHIPPED["VERIFIER_ROOT_TARGETS"]],
                         ["HOME", "XDG_CACHE_HOME", "PYTHONPYCACHEPREFIX"])
        self.assertEqual(temp_space.VERIFIER_DIRECTORIES[0], temp_space.VERIFIER_DIRECTORY)
        self.assertEqual(len(set(oci.VERIFIER_TARGETS)), len(temp_space.VERIFIER_DIRECTORIES))
        self.assertEqual({os.path.dirname(one) for one in oci.VERIFIER_TARGETS}, {"/"})
        self.assertEqual(worker_temp.SHIPPED["MOUNTINFO"], "/proc/self/mountinfo")
        # Directly under the image's read-only, root-owned `/`.
        self.assertEqual(os.path.dirname(oci.VERIFIER_TEMP_TARGET), "/")
        self.assertEqual(claude_agent.TEMP_MEMORY_FILESYSTEMS, source_boundary.MEMORY_FILESYSTEMS)
        # `/tmp` stays the small private tmpfs it was; TMPDIR left it.
        self.assertEqual(dict(source_boundary.SCRATCH_MOUNTS)["/tmp"], 64 * MIB)
        self.assertGreater(temp_space.MIN_BYTES, source_boundary.SCRATCH_AGGREGATE_BYTES)

    def test_the_runtime_binds_the_verifier_directory_at_the_fixed_target(self):
        from baton_v12.worker_manager import oci, temp_space
        storage = disk_roots.disk_backed_under(self)
        scratch = os.path.join(storage, "attempt-1", "scratch")
        os.makedirs(scratch)
        from baton_v12.contracts import ContractRefusal
        # An absent verifier directory is REFUSED, never silently omitted.
        with self.assertRaisesRegex(ContractRefusal, "carries no verifier temp directory") as missing:
            oci._scratch_mount(scratch)
        # 05S (review r5 finding 7): MISSING and INVALID (a file, a link to a
        # directory, a dangling link) each say which they are, and that the
        # attempt ends and a new Run is the exit. This boundary knows no Run;
        # it marks the refusal for the composition that adds the commands.
        verifier = os.path.join(scratch, temp_space.VERIFIER_DIRECTORY)
        elsewhere = os.path.join(storage, "elsewhere")
        os.mkdir(elsewhere)
        refused = [missing.exception]
        for plant in (lambda: open(verifier, "w").close(), lambda: os.symlink(elsewhere, verifier),
                      lambda: os.symlink(os.path.join(storage, "nowhere"), verifier)):
            plant()
            with self.assertRaisesRegex(ContractRefusal, "something that is not a directory") as invalid:
                oci._scratch_mount(scratch)
            refused.append(invalid.exception)
            os.unlink(verifier)
        for one in refused:
            self.assertTrue(one.message.endswith(temp_space.VERIFIER_EXIT), one.message)
            self.assertEqual((one.temp_space_fix, one.temp_space_new_run), (None, True))
            self.assertEqual((one.category, one.code), ("integrity", "path"))
        # 07X: and every one of the verifier's directories is required.
        os.mkdir(verifier, 0o700)
        for directory in temp_space.VERIFIER_DIRECTORIES[1:]:
            with self.assertRaisesRegex(ContractRefusal, "carries no verifier temp directory " + directory):
                oci._scratch_mount(scratch)
            os.mkdir(os.path.join(scratch, directory), 0o700)
        self.assertEqual(oci._scratch_mount(scratch), (
            (scratch, oci.SCRATCH_TARGET, True),
            *((os.path.join(scratch, directory), target, True) for directory, target
              in zip(temp_space.VERIFIER_DIRECTORIES, oci.VERIFIER_TARGETS, strict=True))))


class TheManagerReservesDeliversAndReclaims(unittest.TestCase):

    def setUp(self):
        from baton_v12.worker_manager import temp_space
        self.temp_space = temp_space
        self.storage = disk_roots.disk_backed_under(self)
        os.chmod(self.storage, 0o700)
        self.command = worker_temp.COMMAND

    def scratch(self, name):
        place = os.path.join(self.storage, name, "scratch")
        os.makedirs(place)
        return place

    def free(self, size):
        real = os.statvfs(self.storage)
        flagged = types.SimpleNamespace(f_flag=real.f_flag & ~os.ST_NOEXEC, f_bavail=size // 4096, f_frsize=4096)
        return mock.patch.object(self.temp_space.os, "statvfs", return_value=flagged)

    def test_a_reservation_counts_its_limit_less_what_it_already_uses(self):
        limit = self.temp_space.MIN_BYTES
        first = self.scratch("attempt-1")
        live = [("attempt-1", 2 * limit)]
        with self.free(3 * limit):
            said = self.temp_space.shortage(self.storage, 2 * limit, self.command, live)
            self.assertIn("live attempts attempt-1 still reserve", said)
            # The refusal offers the largest value admission would accept.
            self.assertIn(f"lower the setting with `{self.command} {limit}`", said)
            used = os.path.join(first, self.temp_space.TEMP_PREFIX + "x")
            os.mkdir(used)
            with open(os.path.join(used, "object.o"), "wb") as written:
                written.write(os.urandom(4 * MIB))
            # The same free reading, so used bytes lower the reservation.
            said = self.temp_space.shortage(self.storage, 2 * limit, self.command, live)
            credited = self.temp_space.attempt_usage(self.storage, "attempt-1").credited
            self.assertGreaterEqual(credited, 4 * MIB)
            self.assertIn(f"still reserve {2 * limit - credited} bytes", said)
            offered = int(said.split(self.command + " ")[1].split("`")[0])
            self.assertIsNone(self.temp_space.shortage(self.storage, offered, self.command, live))

    def test_an_invalid_verifier_directory_refuses_delivery_and_says_a_new_run_is_the_exit(self):
        """05S (review r5 finding 7). Something that is not a directory holds
        the name the delivery makes the verifier's directory under. Nothing is
        delivered; the refusal says the attempt ends, that nothing is removed
        by hand, and that the exit is a new Run. (With the two exact commands,
        through a real start, in `tests.tools.test_stage_execution`.)"""
        from baton_v12.contracts import ContractRefusal
        limit = self.temp_space.MIN_BYTES
        scratch = self.scratch("attempt-1")
        verifier = os.path.join(scratch, self.temp_space.VERIFIER_DIRECTORY)
        elsewhere = os.path.join(self.storage, "elsewhere")
        os.mkdir(elsewhere)
        for plant in (lambda: open(verifier, "w").close(), lambda: os.symlink(elsewhere, verifier), lambda: os.mkfifo(verifier)):
            plant()
            with self.assertRaises(ContractRefusal) as refused:
                self.temp_space.deliver(self.storage, scratch, "attempt-1", limit, self.command)
            said = refused.exception
            self.assertEqual(said.message, f"{verifier} is not an ordinary directory, so the verifier's disk TMPDIR cannot be "
                                           f"delivered. {self.temp_space.VERIFIER_EXIT}")
            self.assertEqual((said.temp_space_fix, said.temp_space_new_run), (None, True))
            self.assertFalse(os.path.exists(os.path.join(scratch, self.temp_space.DOCUMENT)), "nothing was delivered")
            os.unlink(verifier)

    def test_an_unmeasurable_reservation_counts_its_whole_limit(self):
        limit = self.temp_space.MIN_BYTES
        first = self.scratch("attempt-1")
        hidden = os.path.join(first, self.temp_space.TEMP_PREFIX + "x", "hidden")
        os.makedirs(hidden)
        with open(os.path.join(hidden, "object.o"), "wb") as written:
            written.write(os.urandom(MIB))
        os.chmod(hidden, 0)
        self.addCleanup(os.chmod, hidden, 0o700)
        with self.free(2 * limit - 4096):
            said = self.temp_space.shortage(self.storage, limit + 1, self.command, [("attempt-1", limit)])
        self.assertIn(f"still reserve {limit} bytes", said)
        # Less than the floor remains: no setting fits, said plainly.
        self.assertIn("no setting fits", said)

    def test_the_guarded_emptying_is_the_only_removal_there_is(self):
        """Round 8, rule X (r7 blocker 4). The removal of the manager's
        named temp roots that ran before settlement, around the mount
        guard, is GONE: `settle` is the one way anything leaves a scratch,
        it always goes through `empty`, and it follows nothing."""
        for gone in ("reclaim", "_removed", "_temp_roots"):
            self.assertFalse(hasattr(self.temp_space, gone), gone)
        scratch = self.scratch("attempt-1")
        self.temp_space.deliver(self.storage, scratch, "attempt-1", self.temp_space.MIN_BYTES, self.command)
        made = os.path.join(scratch, self.temp_space.TEMP_PREFIX + "abc")
        os.makedirs(os.path.join(made, "deep"))
        os.symlink("/", os.path.join(made, "link"))
        with open(os.path.join(scratch, "review-copy"), "w", encoding="utf-8") as written:
            written.write("disposable like everything else here")
        called = []
        real = self.temp_space.empty
        with mock.patch.object(self.temp_space, "empty", lambda *operands: called.append(operands) or real(*operands)):
            settled = self.temp_space.settle(self.storage, "attempt-1")
        self.assertEqual(called, [(self.storage, "attempt-1")])
        self.assertEqual((settled["whole"], settled["retained"], settled["why"]), (True, 0, None))
        self.assertEqual(settled["scratch"], os.path.join(os.path.abspath(self.storage), "attempt-1", "scratch"))
        self.assertEqual(os.listdir(scratch), [])
        self.assertTrue(os.path.isdir("/"))

    def test_delivery_is_exactly_the_attempts_own_scratch(self):
        from baton_v12.contracts import ContractRefusal
        scratch = self.scratch("attempt-1")
        for attempt in ("attempt-2", "..", "a/b", "", "a b"):
            with self.subTest(attempt=attempt), self.assertRaises(ContractRefusal):
                self.temp_space.deliver(self.storage, scratch, attempt, self.temp_space.MIN_BYTES, self.command)
        delivered = self.temp_space.deliver(self.storage, scratch, "attempt-1", self.temp_space.MIN_BYTES, self.command)
        self.assertEqual(delivered, {"schema": self.temp_space.DELIVERY_SCHEMA, "attempt_id": "attempt-1",
                                     "bytes": self.temp_space.MIN_BYTES, "setting": "pool temp-space",
                                     "command": self.command})

    def test_memory_and_noexec_storage_refuse_saying_no_command_fixes_it(self):
        from baton_v12.contracts import ContractRefusal
        scratch = self.scratch("attempt-1")
        real = os.path.realpath(scratch)
        with mock.patch.object(self.temp_space.workspaces, "mount_table", return_value=[("/", "ext4"), (real, "tmpfs")]):
            with self.assertRaisesRegex(ContractRefusal, "is on tmpfs, not disk.*No command changes this"):
                self.temp_space.deliver(self.storage, scratch, "attempt-1", self.temp_space.MIN_BYTES, self.command)
        found = os.statvfs(real)
        flagged = types.SimpleNamespace(f_flag=found.f_flag | os.ST_NOEXEC, f_bavail=found.f_bavail,
                                        f_frsize=found.f_frsize)
        with mock.patch.object(self.temp_space.os, "statvfs", return_value=flagged):
            with self.assertRaisesRegex(ContractRefusal, "noexec mount.*No command changes this"):
                self.temp_space.deliver(self.storage, scratch, "attempt-1", self.temp_space.MIN_BYTES, self.command)

    def test_05r_every_delivery_refusal_states_its_remedy_as_a_sentence_and_as_a_structured_exit(self):
        """05R round 4 (G3c; review r3, item 9): a delivery that cannot be
        made says what to do about it, never only what is wrong. Something
        else standing at the verifier's name, a scratch that is not the
        attempt's own, storage that is memory or noexec: NO SUPPORTED COMMAND
        repairs any of them, and each refusal says so in its message (its own
        sentence where it already had one) and as its `exits` (no argv). A
        reserved size that is not valid HAS a command, and carries it as
        argv, word for word what the sentence prints."""
        import shlex
        from baton_v12.contracts import ContractRefusal
        temp_space = self.temp_space
        none = [{"label": "none", "command": None, "text": temp_space.NO_DELIVERY_COMMAND}]
        scratch = self.scratch("attempt-1")
        deliver = lambda **changed: temp_space.deliver(**dict(dict(storage=self.storage, scratch_delivered=scratch, attempt_id="attempt-1",
                                                                   limit=temp_space.MIN_BYTES, command=self.command), **changed))
        verifier = os.path.join(scratch, temp_space.VERIFIER_DIRECTORY)
        for kind in ("file", "link"):
            with self.subTest(verifier=kind):
                if kind == "file":
                    with open(verifier, "w", encoding="utf-8") as written:
                        written.write("not a directory")
                else:
                    os.symlink(self.storage, verifier)
                with self.assertRaises(ContractRefusal) as refused:
                    deliver()
                os.unlink(verifier)
                # rc.11 batch (owner option C, 2026-12-17): the verifier remedy is split by role. The
                # boundary raises 05S's refusal (a phase attempt's exit is a new Run); an integration
                # attempt states this remedy, `temp_space._for_integration`, word for word as before.
                self.assertIs(refused.exception.temp_space_new_run, True)
                said = temp_space._for_integration(refused.exception)
                self.assertEqual(said.message, verifier + " is not an ordinary directory. " + temp_space.NO_DELIVERY_COMMAND)
                self.assertEqual((said.category, said.code, said.exits), ("integrity", "path", none))
                self.assertFalse(os.path.exists(os.path.join(scratch, temp_space.DOCUMENT)))
        with self.subTest("another attempt's scratch"), self.assertRaises(ContractRefusal) as refused:
            deliver(attempt_id="attempt-2")
        self.assertTrue(refused.exception.message.endswith(". " + temp_space.NO_DELIVERY_COMMAND), refused.exception.message)
        self.assertEqual(refused.exception.exits, none)
        real = os.path.realpath(scratch)
        with mock.patch.object(temp_space.workspaces, "mount_table", return_value=[("/", "ext4"), (real, "tmpfs")]), \
                self.assertRaises(ContractRefusal) as refused:
            deliver()
        # Its own sentence already says it; the statement is not repeated.
        self.assertIn("No command changes this: put the instance's workspace storage", refused.exception.message)
        self.assertNotIn(temp_space.NO_DELIVERY_COMMAND, refused.exception.message)
        self.assertEqual(refused.exception.exits, none)
        # A COMMAND, WHERE ONE EXISTS: the exit is its argv.
        with self.assertRaises(ContractRefusal) as refused:
            deliver(limit=temp_space.MIN_BYTES - 1)
        [exit] = refused.exception.exits
        self.assertEqual((exit["label"], exit["command"]), ("fix", shlex.split(self.command) + [str(temp_space.DEFAULT_BYTES)]))
        self.assertEqual(sorted(exit), ["command", "label", "text"])
        self.assertIn(f"run `{self.command} {temp_space.DEFAULT_BYTES}`", refused.exception.message)
        # And the delivery itself is unchanged where nothing is wrong.
        self.assertEqual(deliver()["attempt_id"], "attempt-1")

    def test_a_deployment_with_no_installed_instance_says_no_command_exists(self):
        with self.free(self.temp_space.MIN_BYTES):
            said = self.temp_space.shortage(self.storage, self.temp_space.DEFAULT_BYTES, None, [])
        self.assertIn("no supported command changes the setting of this deployment", said)
        self.assertNotIn("<", said)

    def test_the_setting_defaults_round_trips_and_refuses_nonsense_with_a_fix(self):
        from baton_v12.contracts import ContractRefusal
        destination = os.path.join(self.storage, "instance")
        os.mkdir(destination)
        self.assertEqual(self.temp_space.configured(destination, self.command), 20 * 1024 ** 3)
        self.temp_space.write_setting(destination, 40 * 1024 ** 3, self.command)
        self.assertEqual(self.temp_space.configured(destination, self.command), 40 * 1024 ** 3)
        valid = f"`{self.command} {self.temp_space.DEFAULT_BYTES}`"
        for bad in (64 * MIB, 0, True, "1"):
            with self.subTest(bytes=bad), self.assertRaises(ContractRefusal) as raised:
                self.temp_space.write_setting(destination, bad, self.command)
            self.assertIn(valid, str(raised.exception))
        for malformed in ("{}", "not json", '{"schema": "x"}'):
            with open(os.path.join(destination, self.temp_space.CONFIG), "w", encoding="utf-8") as written:
                written.write(malformed)
            with self.subTest(document=malformed), self.assertRaises(ContractRefusal) as raised:
                self.temp_space.configured(destination, self.command)
            self.assertIn(valid, str(raised.exception))
        with self.assertRaises(ContractRefusal) as raised:
            self.temp_space.configured(destination, None)
        self.assertIn("No supported command changes the setting", str(raised.exception))
        # A deployment capability answering nonsense refuses the same way.
        for answered in ((1, self.command), (self.temp_space.MIN_BYTES, "rm -rf /"), None):
            with self.subTest(answered=answered), self.assertRaises(ContractRefusal):
                self.temp_space.resolved(lambda: answered)

    def test_every_role_is_reserved_in_the_job_store_and_delivered_with_real_paths(self):
        """Research workers compose with `stage=None` and judgments have no
        allocation: their reservation is the Job store's own act, made before
        their runtime, with the setting and the command read from the
        installed instance whose Job store it is; and released after."""
        from baton_v12.job_manager import JobStore, temp_space_ledger
        from tests.job_manager.fixtures import NOW, UUID
        from tools import instance, single_worker
        destination = os.path.join(self.storage, "acme")
        places = instance.layout(destination)
        os.makedirs(os.path.dirname(places["job_store"]))
        with open(places["instance"], "w", encoding="utf-8") as written:
            written.write("{}")
        jobs = JobStore.open(places["job_store"], authority_uuid=UUID, incarnation="t", clock=lambda: NOW)
        self.addCleanup(jobs.close)
        command = (f"{destination}/distro/baton-v12-stack pool set-temp-space "
                   f"--instance {destination}/instance.json --bytes")
        self.temp_space.write_setting(destination, 512 * MIB, command)
        source = getattr(single_worker.temp_space_source, "_baton_05j_original",
                         single_worker.temp_space_source)
        self.assertEqual(source(jobs), (512 * MIB, command))
        owner = single_worker._TempSpaceOwner(jobs, self.storage)
        runtime = {}
        research = composition(self.storage, lambda: owner, runtime)
        scratch = self.scratch("attempt-1")
        with self.free(768 * MIB), mock.patch.object(single_worker, "temp_space_source", source):
            delivered = single_worker._SingleWorker._temp_space(research, "attempt-1", scratch)
            self.assertEqual((delivered["bytes"], delivered["command"]), (512 * MIB, command))
            self.assertEqual(temp_space_ledger.live(jobs._connection), [("attempt-1", 512 * MIB)])
            # A second allocation-less attempt is refused while the first holds it.
            with self.assertRaisesRegex(Exception, "live attempts attempt-1 still reserve"):
                single_worker._SingleWorker._temp_space(research, "attempt-2", self.scratch("attempt-2"))
        self.assertTrue(os.path.isdir(os.path.join(scratch, self.temp_space.VERIFIER_DIRECTORY)))
        # Its runtime is confirmed stopped: the bytes go and, having no
        # allocation, its reservation ends with the recorded release.
        runtime["attempt-1"] = ("quiescent", False)
        # rc.11 batch C: its ending has settled (SIMULATED: the control record's terminal
        # cleanup); a pending cleanup is `test_a_stopped_research_attempt_waits_for_its_cleanup`.
        self.enterContext(mock.patch.object(single_worker, "attempt_runtime_of",
                                            lambda _control, _attempt: {"runtime_id": None, "cleanup": "complete"}))
        # (Round 7: nothing goes before its final measurement is journalled.)
        self.assertIsNone(single_worker._SingleWorker._temp_space_reclaimed(research, "attempt-1"))
        self.assertTrue(single_worker._SingleWorker._temp_space_settled(research, "attempt-1"))
        self.assertEqual(temp_space_ledger.final_of(jobs, "attempt-1")["outcome"], "within")
        self.assertEqual(os.listdir(scratch), [])
        self.assertEqual(temp_space_ledger.live(jobs._connection), [])
        # No Job-store owner: no unreserved fallback.
        bare = composition(self.storage, lambda: None, {})
        with self.assertRaisesRegex(Exception, "has no Job-store temp-space owner"):
            single_worker._SingleWorker._temp_space(bare, "attempt-3", self.scratch("attempt-3"))
        # Not an installed instance: the default, and no command.
        other = JobStore.open(os.path.join(self.storage, "elsewhere.sqlite3"), authority_uuid=UUID,
                              incarnation="t", clock=lambda: NOW)
        self.addCleanup(other.close)
        self.assertEqual(source(other), (self.temp_space.DEFAULT_BYTES, None))

    def test_pool_set_temp_space_writes_the_instance_setting(self):
        import io
        from tools import pool, pool_apply
        destination = os.path.join(self.storage, "instance")
        os.mkdir(destination)
        installed = types.SimpleNamespace(destination=destination)
        said = io.StringIO()
        with mock.patch.object(pool_apply, "Instance", return_value=installed):
            self.assertEqual(pool.main(["set-temp-space", "--instance", destination + "/instance.json",
                                        "--bytes", str(30 * 1024 ** 3)], stream=said), 0)
            self.assertEqual(self.temp_space.configured(destination), 30 * 1024 ** 3)
            self.assertEqual(pool.main(["set-temp-space", "--instance", destination + "/instance.json",
                                        "--bytes", "1"], stream=said), 2)
        self.assertIn("Nothing was changed", said.getvalue())
        self.assertEqual(self.temp_space.configured(destination), 30 * 1024 ** 3)



class LedgerCase(unittest.TestCase):
    """A REAL `JobStore` with a two-worker pool and two ready Jobs, a real
    temp-space `Policy` over disk storage, and the free-space reading
    SIMULATED (`free`) so a shortage needs no full disk."""

    def setUp(self):
        from baton_v12.job_manager import JobStore, POOL_SCHEMA, activate_pool
        from baton_v12.worker_manager import temp_space
        from tests.job_manager.fixtures import NOW, UUID, admitted_submit, job, stage, submission
        self.temp_space = temp_space
        self.limit = temp_space.MIN_BYTES
        self.storage = disk_roots.disk_backed_under(self)
        os.chmod(self.storage, 0o700)
        self.path = os.path.join(self.storage, "jobs.sqlite3")
        self.open = lambda name="jobs-1": JobStore.open(self.path, authority_uuid=UUID, incarnation=name,
                                                        clock=lambda: NOW)
        self.jobs = self.open()
        self.addCleanup(lambda: self.jobs.close())
        workers = [{"worker_id": f"impl-{n}", "lane": "implementation", "participant": f"baton.impl{n}",
                    "profile_name": "reference", "profile_digest": "sha256:" + "f" * 64,
                    "eligible_kinds": ["implementation"]} for n in (1, 2)]
        from tests.job_manager import fixtures
        for one in workers:
            one["profile_digest"] = fixtures.PROFILE
        activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "primary",
                                  "separation_class": "provider-diverse", "workers": workers},
                      {one["participant"]: "principal:" + one["worker_id"] for one in workers})
        admitted_submit(self.jobs, submission("sub-temp", jobs=[
            job("a", stages=[stage("implementation", "work:a")]),
            job("b", stages=[stage("implementation", "work:b")])]))
        self.setting = [(self.limit, worker_temp.COMMAND)]
        self.policy = temp_space.Policy(self.storage, lambda: self.setting[0])

    def free(self, size):
        real = os.statvfs(self.storage)
        flagged = types.SimpleNamespace(f_flag=real.f_flag & ~os.ST_NOEXEC, f_bavail=size // 4096, f_frsize=4096)
        return mock.patch.object(self.temp_space.os, "statvfs", return_value=flagged)

    def stage(self, name):
        from baton_v12.job_manager import attempting, live_of, stage_rows
        from tests.job_manager.fixtures import planned
        row = {one["stage_id"]: one for one in stage_rows(self.jobs)}[f"{name}/implementation"]
        return planned(self.jobs, attempting(row, live_of(self.jobs, row["stage_id"])))

    def reserve(self, name, **more):
        from baton_v12.job_manager import scheduler
        return scheduler.reserve(self.jobs, self.stage(name), temp_space=lambda generation, worker: self.policy, **more)

    def worker(self):
        """The worker composition's temp-space surface over this Job store
        (`composition`), with its owner, runtime states and exchanges."""
        from tools import single_worker
        self.owner = single_worker._TempSpaceOwner(self.jobs, self.storage)
        self.owner.policy = self.policy
        from tools import single_worker
        self.runtime = {}
        self.engine = Engine(self.runtime)
        # `self.reconcile` (None: nothing) stands in for runtime
        # reconciliation: a test makes it identify a runtime or refuse.
        self.reconcile = None
        for name, fake in (("attempt_runtime_of", self.engine.state),
                           ("reconcile_runtime", lambda control, adapter, *, attempt_id:
                            self.reconcile(attempt_id) if self.reconcile else None)):
            self.enterContext(mock.patch.object(single_worker, name, fake))
        self.enterContext(mock.patch.object(single_worker.workspaces, "assignment_workspace", lambda *_a, **_k: None))
        return composition(self.storage, lambda: self.owner, self.runtime, self.engine)

    def written(self, attempt, size, name="run"):
        """Deliver `attempt`'s reserved temp space and write `size` bytes."""
        scratch = self.policy.scratch_of(attempt)
        os.makedirs(scratch, 0o700, exist_ok=True)
        from baton_v12.job_manager import temp_space_ledger
        held = temp_space_ledger.reservation_of(self.jobs, attempt)
        self.temp_space.deliver(self.storage, scratch, attempt, held["bytes"], held["command"])
        root = os.path.join(scratch, self.temp_space.TEMP_PREFIX + name)
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, "object.o"), "wb") as written:
            written.write(os.urandom(size))
        return scratch


class TheJobStoreHoldsTheReservationWithTheAllocation(LedgerCase):
    """The reservation is part of the scheduler's own allocation act (REAL
    `JobStore`, REAL `scheduler.reserve`, REAL release paths): authoritative,
    crash-safe, reclaimed by whatever releases the allocation, and never read
    back from anything a worker can write."""

    def test_status_projects_the_actual_reservations_and_the_installed_policy(self):
        """Round-3 finding 3. WAITING names its blockers and carries the real
        ledger rows -- each reservation at the bytes it was MADE with, not the
        current setting -- the installed policy, and its remedy as one
        complete command or the explicit statement that none is needed. A
        detached status snapshot, whole or scoped to another Job, projects
        the same rows."""
        from baton_v12.job_manager import read_snapshot, scheduler
        a, b = self.stage("a"), self.stage("b")
        with self.free(4 * self.limit):
            self.reserve("a")
        self.written(a["attempt_id"], 3 * MIB)
        used = self.temp_space.attempt_usage(self.storage, a["attempt_id"]).credited
        # Free space such that exactly `limit + 8192` bytes remain beside a.
        with self.free(2 * self.limit - used + 8192):
            # The setting changes AFTER a's reservation: a still holds what it reserved.
            self.setting[0] = (self.limit + MIB, worker_temp.COMMAND)
            live = scheduler.temp_space_wait(self.jobs, b, self.policy)
            whole = scheduler.temp_space_wait(read_snapshot.load(self.jobs, None), b, self.policy)
            scoped = scheduler.temp_space_wait(read_snapshot.load(self.jobs, [b["job_id"]]), b, self.policy)
        self.assertEqual(live["state"], "WAITING")
        self.assertEqual(live["blockers"], [a["attempt_id"]])
        self.assertEqual(live["temp_space"]["reservations"],
                         [{"attempt_id": a["attempt_id"], "bytes": self.limit, "used": used, "still": self.limit - used}])
        self.assertEqual((live["temp_space"]["storage"], live["temp_space"]["bytes"], live["temp_space"]["command"]),
                         (self.storage, self.limit + MIB, worker_temp.COMMAND))
        room = live["temp_space"]["room"]
        self.assertEqual(room, self.limit + 8192)
        self.assertEqual(live["remedies"], [f"{worker_temp.COMMAND} {room}"])
        # The command is carried APART from the sentence (rendered verbatim).
        self.assertNotIn(worker_temp.COMMAND, live["reason"])
        self.assertIn(f"it is admitted when attempts {a['attempt_id']} end and their temp space is reclaimed", live["reason"])
        self.assertIsNone(live["no_fix"])
        self.assertNotIn("<", json.dumps(live))
        self.assertEqual(whole, live)
        self.assertEqual(scoped, live)

    def test_a_snapshot_that_could_not_read_the_ledger_assumes_nothing(self):
        from baton_v12.job_manager import read_snapshot, scheduler, temp_space_ledger
        snapshot = read_snapshot.load(self.jobs, None)
        del snapshot._connection.tables[temp_space_ledger.SNAPSHOT_LIVE]
        found = scheduler.temp_space_wait(snapshot, self.stage("b"), self.policy)
        self.assertEqual(found["state"], "DECISION")
        self.assertIn("could not read the temp-space reservations", found["cause"])

    def test_read_only_status_is_handed_the_installed_policy(self):
        """`status` composes an observation, never a serving worker: it gets
        the policy from the installed instance the Job store belongs to (real
        paths in the command), through `_Observing.temp_space`."""
        from baton_v12.job_manager import JobStore, reading
        from tests.job_manager.fixtures import NOW, UUID
        from tools import instance, stage_execution
        destination = os.path.join(self.storage, "acme")
        places = instance.layout(destination)
        os.makedirs(os.path.dirname(places["job_store"]))
        with open(places["instance"], "w", encoding="utf-8") as written:
            written.write("{}")
        jobs = JobStore.open(places["job_store"], authority_uuid=UUID, incarnation="t", clock=lambda: NOW)
        self.addCleanup(jobs.close)
        command = f"{places['command']} pool set-temp-space --instance {places['instance']} --bytes"
        self.temp_space.write_setting(destination, 512 * MIB, command)
        observed = types.SimpleNamespace(given={"workers": [{"deployment": {"workspace_storage": self.storage}}]},
                                         jobs=jobs)
        policy = stage_execution.StageObservation.temp_space.fget(observed)
        self.assertEqual((policy.storage, policy.setting()), (self.storage, (512 * MIB, command)))
        observing = types.SimpleNamespace(_observed=types.SimpleNamespace(temp_space=policy))
        self.assertIs(reading._Observing.temp_space.fget(observing), policy)
        self.assertIsNone(reading._Observing.temp_space.fget(types.SimpleNamespace(_observed=object())))
        empty = types.SimpleNamespace(given={"workers": []}, jobs=jobs)
        self.assertIsNone(stage_execution.StageObservation.temp_space.fget(empty))

    def test_admission_reserves_with_the_allocation_and_a_shortage_waits_naming_the_holder(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import allocation_of, scheduler, temp_space_ledger
        a, b = self.stage("a"), self.stage("b")
        with self.free(self.limit + self.limit // 2):
            self.assertEqual(self.reserve("a")["allocation_state"], "reserved")
            self.assertEqual(temp_space_ledger.reservation_of(self.jobs, a["attempt_id"]),
                             {"attempt_id": a["attempt_id"], "bytes": self.limit, "command": worker_temp.COMMAND})
            with self.assertRaises(ContractRefusal) as raised:
                self.reserve("b")
            # A wait, not an ending: neither the allocation nor the
            # reservation of B was written (one transaction).
            self.assertFalse(raised.exception.durable)
            self.assertIn(f"live attempts {a['attempt_id']} still reserve", raised.exception.message)
            self.assertIsNone(allocation_of(self.jobs, b["attempt_id"]))
            self.assertIsNone(temp_space_ledger.reservation_of(self.jobs, b["attempt_id"]))
            # Status says WAITING and names the blocking attempt.
            waiting = scheduler.temp_space_wait(self.jobs, b, self.policy)
            self.assertEqual(waiting["state"], "WAITING")
            self.assertIn(a["attempt_id"], waiting["reason"])
            # Replay of A's reservation returns the same allocation.
            self.assertEqual(self.reserve("a")["assignment_id"], a["attempt_id"])

    def test_05r_a_pool_command_too_long_for_a_sentence_is_named_there_and_carried_whole_as_its_exit(self):
        """05R rounds 7 and 8 (reviews r5, r6 C-a): THE DIAGNOSTIC IS BOUNDED;
        THE ARGV IS NOT CUT. An installed pool command may be as long as
        `_MAX_COMMAND`, and a refusal's message is bounded
        (`MESSAGE_LIMIT`): the sentence that printed a 3,987-character
        command grew past the bound and raised `AssertionError` instead of
        the refusal. Round 8: THE REFUSAL'S CONSTRUCTOR BOUNDS ITS OWN
        SENTENCE (`contracts.errors._sentence`); no raising site does. A
        command too long for a sentence is named there, and the `fix` exit
        carries it complete -- for a setting that is not a valid size, a
        setting document that cannot be read, and a storage that cannot hold
        the setting (admission and reservation alike). And with the
        workspace path such a command implies, the shortage sentence is
        still over the bound with its command named (the review's 4,284
        characters): the constructor cuts it there, and the exit is whole."""
        import shlex
        from baton_v12.contracts import ContractRefusal, errors
        from baton_v12.job_manager import temp_space_ledger
        temp_space = self.temp_space
        tail = "/distro/baton-v12-stack pool set-temp-space --instance /srv/instance.json --bytes"
        command = "/" + "d" * (3987 - 1 - len(tail)) + tail
        self.assertEqual((len(command), temp_space._command(command)), (3987, command))
        named = "the command this refusal carries as its `fix` exit (too long to print in this sentence)"

        def refused(act):
            with self.assertRaises(ContractRefusal) as raised:
                act()
            return raised.exception

        def whole(refusal, size):
            [exit] = refusal.exits
            self.assertEqual((exit["label"], exit["command"]), ("fix", shlex.split(command) + [str(size)]))
            self.assertEqual(shlex.join(exit["command"]), f"{command} {size}")
            self.assertLessEqual(len(refusal.message), errors.MESSAGE_LIMIT)
            self.assertIn(named, refusal.message)
            self.assertNotIn(command, refusal.message)

        self.setting[0] = (self.limit - 1, command)
        with self.free(4 * self.limit):
            whole(refused(lambda: self.reserve("b")), temp_space.DEFAULT_BYTES)
            whole(refused(lambda: temp_space_ledger.reserve(self.jobs, "judgment-1", self.policy)), temp_space.DEFAULT_BYTES)
        destination = os.path.join(self.storage, "instance")
        os.makedirs(os.path.join(destination, os.path.dirname(temp_space.CONFIG)))
        with open(os.path.join(destination, temp_space.CONFIG), "w", encoding="utf-8") as written:
            written.write("not json")
        whole(refused(lambda: temp_space.configured(destination, command)), temp_space.DEFAULT_BYTES)
        self.setting[0] = (4 * self.limit, command)
        with self.free(2 * self.limit):
            whole(refused(lambda: self.reserve("b")), 2 * self.limit)
            whole(refused(lambda: temp_space_ledger.reserve(self.jobs, "judgment-1", self.policy)), 2 * self.limit)
        # THE CONSTRUCTOR'S OWN RULE. A command that fits is still printed, word for word (the case below too);
        # one over the bound is named by its exit's label, with or without the quotes a sentence put around it.
        fits, over = ["x" * errors._SAID_LIMIT], ["x" * (errors._SAID_LIMIT + 1)]
        exits = lambda argv: [{"label": "fix", "command": argv, "text": "the remedy"}]
        self.assertEqual(ContractRefusal("refused", "precondition", f"run `{fits[0]}`.", exits=exits(fits)).message, f"run `{fits[0]}`.")
        for said in (f"run `{over[0]}`.", f"run {over[0]}."):
            refusal = ContractRefusal("refused", "precondition", said, exits=exits(over))
            self.assertEqual((refusal.message, str(refusal), refusal.exits), (f"run {named}.", f"run {named}.", exits(over)))
        # A refusal handed no exits is what it always was: an over-long message is its raising site's defect.
        with self.assertRaisesRegex(AssertionError, "at most 4096"):
            ContractRefusal("refused", "precondition", "x" * (errors.MESSAGE_LIMIT + 1))
        # REVIEW r6 C-a: THE 3,987-CHARACTER COMMAND WITH THE WORKSPACE PATH IT IMPLIES. The instance root is
        # 1,955 characters, so its storage is printed twice in the shortage sentence beside the named command.
        root = self.storage
        while len(root) < 1955:
            root = os.path.join(root, "r" * min(200, 1955 - len(root) - 1))
        implied, storage = f"{root}/distro/baton-v12-stack pool set-temp-space --instance {root}/instance.json --bytes", root + "/workspaces"
        os.makedirs(storage)
        self.assertEqual((len(root), len(implied), temp_space._command(implied)), (1955, 3987, implied))
        policy = temp_space.Policy(storage, lambda: (4 * self.limit, implied))
        with self.free(2 * self.limit):
            diagnostic = temp_space.shortage(storage, 4 * self.limit, implied, [])
            self.assertGreater(len(diagnostic.replace(f"`{implied} {2 * self.limit}`", named)), errors.MESSAGE_LIMIT)
            from baton_v12.job_manager import scheduler
            for act in (lambda: temp_space_ledger.reserve(self.jobs, "judgment-2", policy),                  # reservation
                        lambda: scheduler.reserve(self.jobs, self.stage("b"), temp_space=lambda *_: policy),  # admission
                        lambda: (_ for _ in ()).throw(temp_space_ledger._short(storage, 4 * self.limit, implied, []))):
                refusal = refused(act)
                [exit] = refusal.exits
                self.assertEqual((exit["label"], shlex.join(exit["command"])), ("fix", f"{implied} {2 * self.limit}"))
                self.assertEqual(len(refusal.message), errors.MESSAGE_LIMIT)
                self.assertTrue(refusal.message.endswith(errors._CUT))
                self.assertNotIn(implied, refusal.message)

    def test_05r_a_setting_or_a_shortage_refuses_admission_and_reservation_with_the_pool_command_as_argv(self):
        """05R round 5 (C-a; review r4): THE POOL COMMAND IS A STRUCTURED EXIT
        BEFORE ANY DELIVERY. A setting that is not a valid size, a setting
        document that cannot be read and a storage that cannot hold the
        setting each refuse naming `pool set-temp-space`, and each refusal
        carries that command as `exits` -- label `fix`, the complete command
        as argv, word for word what the sentence prints -- through the
        scheduler's admission (REAL `scheduler.reserve`, one transaction with
        the allocation) and through the reservation an unadmitted attempt
        makes as its own act (REAL `temp_space_ledger.reserve`). Where no
        command exists the exit is `none` and says why. The free-space
        reading is SIMULATED (`free`); the argv is RUN through the installed
        command's own entry in `test_stage_execution`."""
        import shlex
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import allocation_of, manager, temp_space_ledger
        temp_space, words = self.temp_space, shlex.split(worker_temp.COMMAND)
        b = self.stage("b")

        def refused(act):
            with self.assertRaises(ContractRefusal) as raised:
                act()
            return raised.exception

        def both():
            """The admission's refusal and the reservation's, which agree."""
            admitted = refused(lambda: self.reserve("b"))
            reserved = refused(lambda: temp_space_ledger.reserve(self.jobs, "judgment-1", self.policy))
            self.assertEqual((admitted.category, admitted.code, admitted.message, admitted.exits),
                             (reserved.category, reserved.code, reserved.message, reserved.exits))
            # Nothing was written by either, and neither is an ending.
            self.assertFalse(admitted.durable)
            self.assertIsNone(allocation_of(self.jobs, b["attempt_id"]))
            self.assertIsNone(temp_space_ledger.reservation_of(self.jobs, b["attempt_id"]))
            self.assertIsNone(temp_space_ledger.reservation_of(self.jobs, "judgment-1"))
            # The manager's report of it keeps the structure (`_reason`).
            self.assertEqual(manager._reason(admitted)["exits"], admitted.exits)
            [exit] = admitted.exits
            self.assertEqual(sorted(exit), ["command", "label", "text"])
            return admitted, exit

        def fixed(exit, size):
            self.assertEqual((exit["label"], exit["command"]), ("fix", words + [str(size)]))
            self.assertEqual(sorted(exit), ["command", "label", "text"])
            self.assertEqual(shlex.join(exit["command"]), f"{worker_temp.COMMAND} {size}")

        # 1. VALIDATION: the setting is not a valid size.
        self.setting[0] = (self.limit - 1, worker_temp.COMMAND)
        with self.free(4 * self.limit):
            admitted, exit = both()
        fixed(exit, temp_space.DEFAULT_BYTES)
        self.assertEqual((admitted.category, admitted.code), ("integrity", "schema"))
        self.assertIn(f"To set a valid one, run `{shlex.join(exit['command'])}`.", admitted.message)
        self.assertIn("it is read again at the next admission, reservation and delivery", exit["text"])
        # ... and the setting DOCUMENT that cannot be read (`configured`).
        destination = os.path.join(self.storage, "instance")
        os.makedirs(os.path.join(destination, os.path.dirname(temp_space.CONFIG)))
        with open(os.path.join(destination, temp_space.CONFIG), "w", encoding="utf-8") as written:
            written.write("not json")
        unread = refused(lambda: temp_space.configured(destination, worker_temp.COMMAND))
        [exit] = unread.exits
        fixed(exit, temp_space.DEFAULT_BYTES)
        self.assertIn(f"To rewrite it with the default, run `{shlex.join(exit['command'])}`.", unread.message)
        # 2. THE SHORTAGE: the storage cannot hold the setting; the fix is
        # the largest setting it admits now.
        self.setting[0] = (4 * self.limit, worker_temp.COMMAND)
        with self.free(2 * self.limit):
            admitted, exit = both()
            found = temp_space.assessment(self.storage, 4 * self.limit, worker_temp.COMMAND, [])
        fixed(exit, 2 * self.limit)
        self.assertEqual((admitted.category, admitted.code), ("refused", "precondition"))
        self.assertEqual((found["text"], found["exits"], found["fix"]), (admitted.message, admitted.exits, shlex.join(exit["command"])))
        self.assertIn(f"lower the setting with `{shlex.join(exit['command'])}`", admitted.message)
        self.assertIn(f"otherwise wait for those attempts to end or free disk space on {self.storage}", exit["text"])
        # 3. NO COMMAND EXISTS, said as the exit and not only in the sentence:
        # less than the floor remains ...
        with self.free(self.limit // 2):
            admitted, exit = both()
        self.assertEqual((exit["label"], exit["command"]), ("none", None))
        self.assertIn("no setting fits because less than", exit["text"])
        self.assertIn(exit["text"].split("; ", 1)[1], admitted.message)
        # ... or the deployment is not an installed instance, for a shortage
        # and for a size that is not valid.
        self.setting[0] = (4 * self.limit, None)
        with self.free(2 * self.limit):
            admitted, exit = both()
        self.assertEqual((exit["label"], exit["command"]), ("none", None))
        self.assertIn("no supported command changes the setting of this deployment", exit["text"])
        self.setting[0] = (self.limit - 1, None)
        with self.free(4 * self.limit):
            admitted, exit = both()
        self.assertEqual(exit, {"label": "none", "command": None, "text": temp_space.NO_SETTING_COMMAND})
        self.assertIn(temp_space.NO_SETTING_COMMAND + ".", admitted.message)
        # 4. AND WHERE IT FITS nothing refuses: the same two acts reserve.
        self.setting[0] = (self.limit, worker_temp.COMMAND)
        with self.free(4 * self.limit):
            self.assertEqual(self.reserve("b")["allocation_state"], "reserved")
            self.assertEqual(temp_space_ledger.reserve(self.jobs, "judgment-1", self.policy)["bytes"], self.limit)

    def test_tampering_with_the_workers_copy_changes_nothing(self):
        from baton_v12.contracts import ContractRefusal
        a = self.stage("a")
        with self.free(self.limit + self.limit // 2):
            self.reserve("a")
            scratch = self.policy.scratch_of(a["attempt_id"])
            os.makedirs(scratch, 0o700)
            self.temp_space.deliver(self.storage, scratch, a["attempt_id"], self.limit, worker_temp.COMMAND)
            # The worker rewrites its copy to claim nothing, then removes it.
            delivery(scratch, 1)
            with self.assertRaises(ContractRefusal):
                self.reserve("b")
            os.unlink(os.path.join(scratch, claude_agent.TEMP_SPACE_DOCUMENT))
            with self.assertRaises(ContractRefusal):
                self.reserve("b")

    def test_a_crash_after_reservation_before_attachment_is_reclaimed_by_the_allocation_paths(self):
        """The process dies after the allocation+reservation committed and
        before any runtime: a restarted store still holds it, and the
        existing never-started release path frees both."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import scheduler
        a = self.stage("a")
        with self.free(self.limit + self.limit // 2):
            self.reserve("a")
            self.jobs.close()
            self.jobs = self.open("jobs-2")
            with self.assertRaises(ContractRefusal):
                self.reserve("b")
            # Recovery-required keeps capacity (and the space) held ...
            scheduler.require_recovery(self.jobs, a["attempt_id"])
            with self.assertRaises(ContractRefusal):
                self.reserve("b")
            # ... and the release that ends the never-started attempt frees it:
            # round 8, once the sweep that runs before every reservation
            # (`PooledManagerOperations._allocation`) has found its scratch
            # empty and COMMITTED that. The allocation's release alone does not.
            scheduler.release(self.jobs, a["attempt_id"], "never-started")
            with self.assertRaises(ContractRefusal):
                self.reserve("b")
            self.assertEqual(self.worker()._temp_space_swept(), [a["attempt_id"]])
            self.assertEqual(self.reserve("b")["allocation_state"], "reserved")

    def test_a_setting_the_storage_can_never_hold_is_a_decision_with_its_fix(self):
        from baton_v12.job_manager import scheduler
        b = self.stage("b")
        self.setting[0] = (4 * self.limit, worker_temp.COMMAND)
        with self.free(2 * self.limit):
            found = scheduler.temp_space_wait(self.jobs, b, self.policy)
        self.assertEqual(found["state"], "DECISION")
        # ONE complete command, shown verbatim (02Y's alternatives form): the
        # largest setting the storage admits now. No placeholder anywhere.
        self.assertEqual(found["fixes"], [f"{worker_temp.COMMAND} {2 * self.limit}"])
        self.assertIs(found["alternatives"], True)
        self.assertIsNone(found["no_fix"])
        self.assertNotIn(worker_temp.COMMAND, found["cause"])
        self.assertNotIn("<", json.dumps(found))
        self.assertFalse(hasattr(scheduler, "TEMP_SPACE_FIX"))
        # The installed policy and the actual numbers are projected.
        self.assertEqual({name: found["temp_space"][name] for name in ("storage", "bytes", "command", "free", "room")},
                         {"storage": self.storage, "bytes": 4 * self.limit, "command": worker_temp.COMMAND,
                          "free": 2 * self.limit, "room": 2 * self.limit})
        self.assertEqual(found["temp_space"]["reservations"], [])
        # A deployment with no installed instance has NO command, said so.
        self.setting[0] = (4 * self.limit, None)
        with self.free(2 * self.limit):
            bare = scheduler.temp_space_wait(self.jobs, b, self.policy)
        self.assertEqual(bare["fixes"], [])
        self.assertIn("no supported command changes the setting", bare["no_fix"])
        self.assertIn("no command is printed", bare["message"])
        self.assertNotIn("<", json.dumps(bare))

    def test_an_allocation_less_reservation_is_live_until_its_release(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import temp_space_ledger
        with self.free(self.limit + self.limit // 2):
            held = temp_space_ledger.reserve(self.jobs, "judgment-1", self.policy)
            self.assertEqual(temp_space_ledger.reserve(self.jobs, "judgment-1", self.policy), held)
            with self.assertRaises(ContractRefusal):
                self.reserve("a")
            # Round 7: "reclaimed" is only ever said of a scratch measured empty.
            with self.assertRaisesRegex(ContractRefusal, "only when the manager measured the scratch empty"):
                temp_space_ledger.release(self.jobs, "judgment-1", True)
            with self.assertRaises(ContractRefusal):
                temp_space_ledger.release(self.jobs, "judgment-1", True, 5, 3)
            temp_space_ledger.release(self.jobs, "judgment-1", True, 0, 0)
            self.assertEqual(self.reserve("a")["allocation_state"], "reserved")
        with self.assertRaises(ContractRefusal):
            temp_space_ledger.release(self.jobs, "judgment-1", "yes")

    def test_a_composition_with_no_policy_reserves_no_space_but_the_attempt_cannot_start(self):
        """`temp_space=None` (or a worker without a policy) reserves the
        allocation only; that attempt's start then refuses, since the worker
        composition finds no reservation it may deliver without an owner."""
        from baton_v12.job_manager import scheduler, temp_space_ledger
        a = self.stage("a")
        scheduler.reserve(self.jobs, a)
        self.assertIsNone(temp_space_ledger.reservation_of(self.jobs, a["attempt_id"]))


class TheMeasurementFollowsNoLink(unittest.TestCase):
    """Round-3 finding 1: the manager measures a live attempt's temp roots to
    know how much of its reservation is used up. A worker owns that
    directory, so nothing in it is followed and no inode counts twice."""

    def setUp(self):
        from baton_v12.worker_manager import temp_space
        self.temp_space = temp_space
        self.storage = disk_roots.disk_backed_under(self)
        os.chmod(self.storage, 0o700)
        self.scratch = os.path.join(self.storage, "attempt-1", "scratch")
        self.root = os.path.join(self.scratch, temp_space.TEMP_PREFIX + "real")
        os.makedirs(self.root)
        with open(os.path.join(self.root, "own.o"), "wb") as written:
            written.write(os.urandom(4 * MIB))
        self.elsewhere = os.path.join(self.storage, "attempt-2", "scratch", temp_space.TEMP_PREFIX + "theirs")
        os.makedirs(self.elsewhere)
        with open(os.path.join(self.elsewhere, "big.o"), "wb") as written:
            written.write(os.urandom(16 * MIB))

    def free(self, size):
        real = os.statvfs(self.storage)
        flagged = types.SimpleNamespace(f_flag=real.f_flag & ~os.ST_NOEXEC, f_bavail=size // 4096, f_frsize=4096)
        return mock.patch.object(self.temp_space.os, "statvfs", return_value=flagged)

    def test_a_planted_temp_link_is_neither_followed_nor_double_counted(self):
        limit = self.temp_space.MIN_BYTES
        honest = self.temp_space.attempt_usage(self.storage, "attempt-1").credited
        # The worker plants: a root-named link to another attempt's big tree,
        # a root-named link back to its own root, and a link inside its root.
        os.symlink(self.elsewhere, os.path.join(self.scratch, self.temp_space.TEMP_PREFIX + "far"))
        os.symlink(self.root, os.path.join(self.scratch, self.temp_space.TEMP_PREFIX + "again"))
        os.symlink(self.elsewhere, os.path.join(self.root, "inside"))
        usage = self.temp_space.attempt_usage(self.storage, "attempt-1")
        self.assertGreaterEqual(usage.credited, honest)
        self.assertLess(usage.credited, honest + 64 * 1024, "a planted link was followed or a root counted twice")
        # ADMISSION: attempt-1 holds `limit`, 4 MiB of it used. Followed, the
        # links would claim 20 MiB more used and admit a competitor into space
        # attempt-1 may still fill.
        live = [("attempt-1", limit)]
        with self.free(2 * limit - honest - 8 * MIB):
            said = self.temp_space.shortage(self.storage, limit, "x --bytes", live)
        self.assertIsNotNone(said)
        self.assertIn(f"still reserve {limit - usage.credited} bytes", said)

    def test_a_scratch_or_root_that_is_itself_a_link_is_not_entered(self):
        os.rename(self.scratch, self.scratch + ".aside")
        os.symlink(os.path.dirname(self.elsewhere), self.scratch)
        self.assertIsNone(self.temp_space.attempt_usage(self.storage, "attempt-1"),
                          "a linked scratch is uncertain, never measured through")
        limit = self.temp_space.MIN_BYTES
        with self.free(2 * limit - 4096):
            said = self.temp_space.shortage(self.storage, limit, "x --bytes", [("attempt-1", limit)])
        self.assertIn(f"still reserve {limit} bytes", said, "uncertain keeps the whole reservation")

    def test_a_hard_link_to_a_file_outside_is_not_credited_as_used_temp(self):
        """A hard link costs the worker nothing: a workspace file linked into
        a temp root is not temp space the attempt has used up, so the
        reservation still covers it; a guard, held to the larger number,
        counts it."""
        outside = os.path.join(self.storage, "attempt-1", "workspace")
        os.makedirs(outside)
        with open(os.path.join(outside, "artifact.bin"), "wb") as written:
            written.write(os.urandom(8 * MIB))
        honest = self.temp_space.attempt_usage(self.storage, "attempt-1")
        os.link(os.path.join(outside, "artifact.bin"), os.path.join(self.root, "artifact.bin"))
        linked = self.temp_space.attempt_usage(self.storage, "attempt-1")
        self.assertLess(linked.credited, honest.credited + 64 * 1024)
        self.assertGreaterEqual(linked.shared, 8 * MIB)
        self.assertGreaterEqual(linked.total, honest.credited + 8 * MIB)
        # Both links inside the roots: it is the attempt's own, counted once.
        # (05S C-e: once neither link has changed for longer than a clock tick.)
        os.link(os.path.join(self.root, "own.o"), os.path.join(self.root, "own-again.o"))
        self.assertTrue(self.temp_space.attempt_usage(self.storage, "attempt-1").unsettled)
        time.sleep(0.05)
        again = self.temp_space.attempt_usage(self.storage, "attempt-1")
        self.assertLess(abs(again.credited - honest.credited), 64 * 1024)

    def test_the_guards_measure_follows_no_link_either(self):
        alone = self.temp_space.measured(self.root)
        os.symlink(self.elsewhere, os.path.join(self.root, "inside"))
        self.assertLess(self.temp_space.measured(self.root), alone + 64 * 1024)
        hidden = os.path.join(self.root, "hidden")
        os.mkdir(hidden)
        os.chmod(hidden, 0)
        self.addCleanup(os.chmod, hidden, 0o700)
        self.assertIsNone(self.temp_space.measured(self.root))


class ReservationComposesWithExclusionPublication(LedgerCase):
    """Round-3 finding 8: `scheduler.reserve` is one transaction carrying
    BOTH 02Y's exclusion publication and 05J's reservation. Admitted, all
    three rows commit; refused -- by a temp-space shortage or by anything
    after the reservation -- the allocation and the reservation roll back
    together and the exclusion set that refusal was decided under still
    commits."""

    EXCLUDED = {"worker_ids": ["impl-2"]}

    def test_an_admission_commits_the_allocation_the_reservation_and_the_exclusions(self):
        from baton_v12.job_manager import allocation_of, scheduler, temp_space_ledger
        a = self.stage("a")
        with self.free(2 * self.limit):
            held = self.reserve("a", excluded=self.EXCLUDED, publish_exclusions=True)
        self.assertEqual((held["allocation_state"], held["worker_id"]), ("reserved", "impl-1"))
        self.assertEqual(allocation_of(self.jobs, a["attempt_id"])["allocation_state"], "reserved")
        self.assertEqual(temp_space_ledger.reservation_of(self.jobs, a["attempt_id"])["bytes"], self.limit)
        self.assertEqual(scheduler.current_exclusions(self.jobs, a["stage_id"]), (1, self.EXCLUDED))

    def test_a_temp_space_refusal_rolls_back_both_rows_and_still_publishes_the_exclusions(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import allocation_of, scheduler, temp_space_ledger
        a, b = self.stage("a"), self.stage("b")
        with self.free(self.limit + self.limit // 2):
            self.reserve("a", publish_exclusions=True)
            # impl-1 is excluded for b and impl-2 is free: a worker IS
            # selected, and only then is the temp space found short.
            excluded = {"worker_ids": ["impl-1"]}
            with self.assertRaises(ContractRefusal) as raised:
                self.reserve("b", excluded=excluded, publish_exclusions=True)
            self.assertIn("worker temp space on", raised.exception.message)
            self.assertFalse(raised.exception.durable)
            self.assertIsNone(allocation_of(self.jobs, b["attempt_id"]))
            self.assertIsNone(temp_space_ledger.reservation_of(self.jobs, b["attempt_id"]))
            self.assertEqual(scheduler.current_exclusions(self.jobs, b["stage_id"]), (1, excluded))
            self.assertEqual(temp_space_ledger.live(self.jobs._connection), [(a["attempt_id"], self.limit)])
        # The wait ends and the same act admits it, exclusions unchanged.
        with self.free(3 * self.limit):
            self.assertEqual(self.reserve("b", excluded=excluded, publish_exclusions=True)["worker_id"], "impl-2")
        self.assertEqual(temp_space_ledger.reservation_of(self.jobs, b["attempt_id"])["bytes"], self.limit)
        self.assertEqual(scheduler.current_exclusions(self.jobs, b["stage_id"])[1], excluded)

    def test_a_refusal_after_the_reservation_takes_the_reservation_back_with_the_allocation(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import allocation_of, scheduler, temp_space_ledger
        a = self.stage("a")
        with self.free(2 * self.limit), mock.patch.object(
                scheduler, "bind_role", side_effect=ContractRefusal("refused", "precondition", "binding refused")):
            with self.assertRaisesRegex(ContractRefusal, "binding refused"):
                self.reserve("a", excluded=self.EXCLUDED, publish_exclusions=True)
        self.assertIsNone(allocation_of(self.jobs, a["attempt_id"]))
        self.assertIsNone(temp_space_ledger.reservation_of(self.jobs, a["attempt_id"]))
        self.assertEqual(temp_space_ledger.live(self.jobs._connection), [])
        self.assertEqual(scheduler.current_exclusions(self.jobs, a["stage_id"]), (1, self.EXCLUDED))
        with self.free(2 * self.limit):
            self.assertEqual(self.reserve("a", excluded=self.EXCLUDED, publish_exclusions=True)["allocation_state"],
                             "reserved")
        self.assertEqual(temp_space_ledger.reservation_of(self.jobs, a["attempt_id"])["bytes"], self.limit)

    def test_without_publication_a_shortage_still_writes_nothing(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import allocation_of, scheduler
        b = self.stage("b")
        with self.free(self.limit + self.limit // 2):
            self.reserve("a")
            with self.assertRaises(ContractRefusal):
                self.reserve("b", excluded=self.EXCLUDED)
        self.assertIsNone(allocation_of(self.jobs, b["attempt_id"]))
        self.assertEqual(scheduler.current_exclusions(self.jobs, b["stage_id"]), (0, None))


class EveryEndingReclaimsOnce(LedgerCase):
    """Round-3 finding 2: reclamation is idempotent and reached from EVERY
    confirmed-stopped or never-started ending and recovery path -- each
    ending act, a refused start, and a sweep that needs no ending to have
    remembered it. The control store's runtime record is SIMULATED
    (`self.runtime`); the Job store, the ledger and the disk are real."""

    ENDINGS = (("cancel_attempt", {"attempt_id": "x", "reason": "r"}),
               ("fence_unstarted_attempt", {"stage": {"attempt_id": "x"}, "reason": "r"}),
               ("settle_prelaunch_custody", {"stage": {"attempt_id": "x"}, "reason": "r"}),
               ("settle_unstarted_attempt", {"stage": {"attempt_id": "x"}}),
               ("settle_ended_attempt", {"stage": {"attempt_id": "x"}}),
               ("abandon_attempt", {"attempt_id": "x", "reason": "r", "stage": {"attempt_id": "x"}}),
               ("_ending", {"stage": {"attempt_id": "x"}, "job": {}}),
               ("_held_research_ending", {"stage": {"attempt_id": "x"}, "assignment": {}, "hold": {}}))

    def roots(self, attempt):
        scratch = self.policy.scratch_of(attempt)
        return sorted(os.listdir(scratch)) if os.path.isdir(scratch) else []

    def test_every_ending_act_settles_the_temp_space_however_it_ends(self):
        """Each ending of the composition -- the composed `_ending` that hands
        over to `stage.end` included -- settles when it returns AND when it
        refuses. Driven over a self that has nothing else, so each act fails
        at its first step: the settlement still runs."""
        from tools import single_worker
        for name, operands in self.ENDINGS:
            with self.subTest(ending=name):
                settled = []
                bare = types.SimpleNamespace(_temp_space_settled=settled.append)
                with self.assertRaises(AttributeError):
                    getattr(single_worker._SingleWorker, name)(bare, **operands)
                self.assertEqual(settled, ["x"])
        positional = []
        bare = types.SimpleNamespace(_temp_space_settled=positional.append)
        with self.assertRaises(AttributeError):
            single_worker._SingleWorker._ending(bare, {"attempt_id": "y"}, {})
        self.assertEqual(positional, ["y"])

    def test_a_refused_start_settles_before_it_re_raises_and_the_gate_precedes_the_reservation(self):
        import inspect
        from tools import single_worker
        source = inspect.getsource(single_worker._SingleWorker._prepared)
        unwound = source.index("self._unwound(adapter, delivery, launched, fresh)")
        self.assertLess(unwound, source.index("self._temp_space_settled(attempt_id)", unwound))
        self.assertLess(source.index("self._temp_space_settled(attempt_id)", unwound), source.index("raise", unwound))
        gate = source.index("self._temp_space_gate(attempt_id, ")
        self.assertLess(gate, source.index("self._temp_space(attempt_id, scratch)"))
        self.assertLess(gate, source.index("request_runtime_start("))
        self.assertLess(gate, source.index("reconcile_runtime(self.control, adapter,"))

    def test_a_possible_writer_keeps_every_byte(self):
        worker = self.worker()
        a = self.stage("a")["attempt_id"]
        with self.free(2 * self.limit):
            self.reserve("a")
        self.written(a, MIB)
        before = self.roots(a)
        for state in ("start-requested", "running", "uncertain"):
            with self.subTest(state=state):
                self.runtime[a] = (state, False)
                self.assertIsNone(worker._temp_space_reclaimed(a))
                self.assertIsNone(worker._temp_space_settled(a))
                self.assertEqual(worker._temp_space_swept(), [])
                self.assertEqual(self.roots(a), before)
                self.assertIsNone(self.owner.released(a))

    def test_an_allocated_attempt_is_reclaimed_at_its_stop_and_released_with_its_allocation(self):
        from baton_v12.job_manager import scheduler, temp_space_ledger
        worker = self.worker()
        a = self.stage("a")["attempt_id"]
        with self.free(2 * self.limit):
            self.reserve("a")
        self.written(a, MIB)
        self.runtime[a] = ("quiescent", False)
        # Round 7: stopped, but not measured since: every byte is kept.
        self.assertIsNone(worker._temp_space_reclaimed(a))
        before = self.roots(a)
        self.assertNotEqual(before, [])
        # Round 8 (rule X): measured now, but NOT SETTLED (its allocation is
        # still held): NOTHING is removed, by any name, and nothing released.
        self.assertIsNone(worker._temp_space_settled(a))
        final = temp_space_ledger.final_of(self.jobs, a)
        self.assertEqual((final["outcome"], final["bytes"]), ("within", self.limit))
        self.assertGreaterEqual(final["total"], MIB)
        self.assertEqual(self.roots(a), before)
        self.assertEqual(temp_space_ledger.live(self.jobs._connection), [(a, self.limit)])
        self.assertIsNone(self.owner.released(a))
        self.assertIsNone(worker._temp_space_reclaimed(a))
        # THE ALLOCATION'S RELEASE DOES NOT END THE HOLD (r7 blocker 6): the
        # bytes are still on the disk and no removal is on record.
        scheduler.release(self.jobs, a, "settled")
        self.assertEqual(temp_space_ledger.live(self.jobs._connection), [(a, self.limit)])
        self.assertIs(self.owner.live(a), False, "it is not delivered again")
        self.assertEqual(worker._temp_space_swept(), [a])
        # The release says what actually went: the bytes of the final
        # measurement, with nothing left behind -- and only now is it free.
        self.assertEqual(self.owner.released(a), {"attempt_id": a, "reclaimed": True, "removed": final["total"],
                                                  "retained": 0})
        self.assertEqual(self.roots(a), [])
        self.assertEqual(temp_space_ledger.live(self.jobs._connection), [])
        self.assertEqual(worker._temp_space_swept(), [])

    def test_the_sweep_reclaims_what_an_ending_path_never_did(self):
        """Attempts ended through paths that reclaimed nothing (allocation
        released, bytes still on disk): one never started, one whose runtime
        was destroyed. The next reservation's sweep removes both, once; a
        possible writer and a recovery-required allocation are left alone."""
        from baton_v12.job_manager import scheduler
        worker = self.worker()
        a, b = self.stage("a")["attempt_id"], self.stage("b")["attempt_id"]
        with self.free(4 * self.limit):
            self.reserve("a")
            self.reserve("b")
        self.written(a, MIB)
        self.written(b, MIB)
        scheduler.require_recovery(self.jobs, b)
        self.runtime[b] = ("destroyed", False)
        scheduler.release(self.jobs, a, "ended-by-a-path-that-reclaimed-nothing")
        self.runtime[a] = ("running", False)
        self.assertEqual(worker._temp_space_swept(), [])
        self.assertNotEqual(self.roots(a), [])
        self.runtime[a] = ("not-started", False)
        self.assertEqual(worker._temp_space_swept(), [a])
        self.assertEqual(self.roots(a), [])
        self.assertEqual((self.owner.released(a)["reclaimed"], self.owner.released(a)["retained"]), (True, 0))
        self.assertNotEqual(self.roots(b), [], "a recovery-required attempt keeps its bytes and its reservation")
        scheduler.release(self.jobs, b, "recovered")
        self.assertEqual(worker._temp_space_swept(), [b])
        self.assertEqual(self.roots(b), [])
        self.assertEqual(worker._temp_space_swept(), [])

    def test_the_scheduler_sweeps_every_worker_before_it_reserves(self):
        import inspect
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import scheduler
        swept = []

        def refusing():
            raise ContractRefusal("refused", "precondition", "this worker cannot sweep now")

        pooled = types.SimpleNamespace(workers={("g", "w1"): types.SimpleNamespace(temp_space_sweep=lambda: swept.append("w1")),
                                                ("g", "w2"): types.SimpleNamespace(temp_space_sweep=refusing),
                                                ("g", "w3"): types.SimpleNamespace(),
                                                ("g", "w4"): types.SimpleNamespace(temp_space_sweep=lambda: swept.append("w4"))})
        scheduler.PooledManagerOperations._temp_space_swept(pooled)
        self.assertEqual(swept, ["w1", "w4"])
        source = inspect.getsource(scheduler.PooledManagerOperations._allocation)
        self.assertLess(source.index("self._temp_space_swept()"), source.index("reserve(self.store, stage"))

    def test_a_failed_allocation_less_start_is_released_and_one_in_flight_is_kept(self):
        """A judgment or an analysis has no scheduler allocation: its
        reservation is its own act and nothing else would ever release it."""
        from baton_v12.job_manager import temp_space_ledger
        worker = self.worker()
        with self.free(self.limit + self.limit // 2):
            scratch = self.policy.scratch_of("judgment-1")
            os.makedirs(scratch, 0o700)
            worker._temp_space("judgment-1", scratch)
            # Refused before its runtime, no failure recorded yet: it may be
            # retried, so the reservation stays (and replays on the retry).
            self.runtime["judgment-1"] = ("not-started", False)
            self.assertIsNone(worker._temp_space_settled("judgment-1"))
            self.assertEqual(worker._temp_space_swept(), [])
            self.assertEqual(temp_space_ledger.live(self.jobs._connection), [("judgment-1", self.limit)])
            self.assertEqual(worker._temp_space("judgment-1", scratch)["bytes"], self.limit)
            # Its start is recorded FAILED: never started, nothing will start
            # it, so the ending releases it -- and so does the sweep alone.
            self.runtime["judgment-1"] = ("not-started", True)
            self.assertEqual(worker._temp_space_swept(), ["judgment-1"])
            self.assertEqual(temp_space_ledger.live(self.jobs._connection), [])
            self.assertEqual((self.owner.released("judgment-1")["reclaimed"],
                              self.owner.released("judgment-1")["retained"]), (True, 0))
            self.assertEqual(self.roots("judgment-1"), [])
            # An ended reservation is never delivered again: no unreserved start.
            with self.assertRaisesRegex(Exception, "temp-space reservation has ended.*start a new Run"):
                worker._temp_space("judgment-1", scratch)
            self.assertEqual(self.roots("judgment-1"), [])

    def test_a_stranded_allocation_less_reservation_is_swept_before_the_next_one_reserves(self):
        worker = self.worker()
        with self.free(self.limit + self.limit // 2):
            first = self.policy.scratch_of("judgment-1")
            os.makedirs(first, 0o700)
            worker._temp_space("judgment-1", first)
            second = self.policy.scratch_of("judgment-2")
            os.makedirs(second, 0o700)
            # Its runtime ended (confirmed) through a path that reclaimed nothing.
            self.runtime["judgment-1"] = ("quiescent", False)
            self.assertEqual(worker._temp_space("judgment-2", second)["attempt_id"], "judgment-2")
        self.assertEqual((self.owner.released("judgment-1")["reclaimed"],
                          self.owner.released("judgment-1")["retained"]), (True, 0))

    def test_an_unremovable_root_is_reported_not_hidden(self):
        worker = self.worker()
        a = self.stage("a")["attempt_id"]
        with self.free(2 * self.limit):
            self.reserve("a")
        scratch = self.written(a, MIB)
        locked = os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run", "locked")
        os.mkdir(locked)
        open(os.path.join(locked, "kept"), "w").close()
        os.chmod(locked, 0o500)
        self.addCleanup(os.chmod, locked, 0o700)
        self.runtime[a] = ("destroyed", False)
        if os.access(locked, os.W_OK):
            self.skipTest("this process writes through mode 500 (root); the unremovable entry cannot be simulated")
        with mock.patch.object(self.temp_space.os, "chmod", side_effect=PermissionError(1, "not ours")):
            self.assertIsNone(worker._temp_space_settled(a), "nothing is removed before settlement")
        from baton_v12.job_manager import scheduler, temp_space_ledger
        scheduler.release(self.jobs, a, "settled")
        with mock.patch.object(self.temp_space.os, "chmod", side_effect=PermissionError(1, "not ours")):
            self.assertEqual(worker._temp_space_swept(), [a])
        # What could not be removed is RETAINED, in bytes, and is a remainder
        # the ledger keeps open: it is never reported as reclaimed.
        released = self.owner.released(a)
        self.assertIs(released["reclaimed"], False)
        self.assertGreater(released["retained"], 0)
        self.assertEqual(temp_space_ledger.remainders(self.jobs), [(a, released["retained"])])
        # Round 8: and it stays HELD, listed with its directory and reason.
        self.assertEqual(temp_space_ledger.live(self.jobs._connection), [(a, self.limit)])
        listed = temp_space_ledger.remaining(self.jobs)[0]
        self.assertEqual(listed["scratch"], os.path.join(os.path.abspath(self.storage), a, "scratch"))
        self.assertIn("locked", listed["why"])


class TheManagerOwnsTheTerminalCapacityFailure(LedgerCase):
    """Round-3 finding 7: a terminal capacity failure is the MANAGER's record,
    in its Job store. It outlives the worker's scratch, its report and the
    worker; it keeps its `temp-space` classification; and from it alone no
    further runtime is started and no further command published for the
    attempt. On the 05J tree alone (no resume code)."""

    def setUp(self):
        from baton_v12.worker_manager import temp_space
        patched = mock.patch.object(temp_space, "MIN_BYTES", MIB)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()
        from tools import single_worker
        self.single_worker = single_worker
        single_worker._TEMP_SPACE_MEASURED.clear()
        self.addCleanup(single_worker._TEMP_SPACE_MEASURED.clear)
        self.manager = self.worker()
        self.a = self.stage("a")
        self.attempt = self.a["attempt_id"]
        with self.free(64 * MIB):
            self.reserve("a")

    def restarted(self):
        """A restarted manager: a fresh store handle, owner and composition."""
        self.jobs.close()
        self.jobs = self.open("jobs-restarted")
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        return self.worker()

    def publishing(self, manager):
        """`command` over this composition; answers what it adopted (the step
        after the gate, so [] means nothing was published)."""
        adopted = []
        manager._matches = lambda stage, job: None
        manager._adopted = lambda stage: adopted.append(stage["attempt_id"])
        return adopted, lambda: self.single_worker._SingleWorker.command(manager, self.a, {})

    def test_05r_the_gate_names_a_command_too_long_for_its_sentence_and_carries_it_whole_as_its_exit(self):
        """05R rounds 7b and 8: 05J'S GATE SENTENCE HAS THE SAME BOUND AS THE
        POOL REFUSALS, the refusal constructor's own. The gate printed the failure's
        whole fix command after "run exactly:", so a 3,987-character installed
        command grew the refusal past `MESSAGE_LIMIT` and raised
        `AssertionError` instead of the refusal. A command over the bound is
        named, not printed, and the refusal's `fix` exit carries it whole; a
        command within the bound is printed as before and is the same exit.
        The same on a restarted manager."""
        import shlex
        from baton_v12.contracts import ContractRefusal, errors
        tail = "/distro/baton-v12-stack pool set-temp-space --instance /srv/instance.json --bytes"
        command = "/" + "d" * (3987 - 1 - len(tail)) + tail
        self.assertEqual((len(command), self.temp_space._command(command)), (3987, command))
        self.setting[0] = (self.limit, command)
        with self.free(64 * MIB):
            self.reserve("b")
        long = self.stage("b")["attempt_id"]
        failures = {}
        for attempt in (self.attempt, long):
            self.written(attempt, 3 * MIB)
            failures[attempt] = self.manager._temp_space_judged(attempt)
        self.assertEqual(failures[long]["fix"].rsplit(" ", 1)[0], command)
        self.assertEqual(failures[self.attempt]["fix"].rsplit(" ", 1)[0], worker_temp.COMMAND)
        for manager in (self.manager, self.restarted()):
            for attempt, failed in failures.items():
                with self.subTest(restarted=manager is not self.manager, long=attempt == long):
                    with self.assertRaises(ContractRefusal) as raised:
                        manager._temp_space_gate(attempt, "starting or restarting its runtime")
                    refusal = raised.exception
                    # THE EXIT CARRIES THE COMMAND WHOLE, whatever the sentence prints.
                    [exit] = refusal.exits
                    self.assertEqual((exit["label"], exit["command"]), ("fix", shlex.split(failed["fix"])))
                    self.assertEqual(shlex.join(exit["command"]), failed["fix"])
                    self.assertLessEqual(len(refusal.message), errors.MESSAGE_LIMIT)
                    if attempt == long:
                        self.assertIn("To give the next Run more, run exactly: the command this refusal carries as its `fix` exit "
                                      "(too long to print in this sentence)", refusal.message)
                        self.assertNotIn(command, refusal.message)
                    else:
                        self.assertIn("To give the next Run more, run exactly: " + failed["fix"], refusal.message)

    def test_the_manager_judges_on_its_own_measurement_and_refuses_every_later_launch(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import temp_space_ledger
        self.assertIsNone(self.manager._temp_space_judged(self.attempt))
        scratch = self.written(self.attempt, 3 * MIB)
        failed = self.manager._temp_space_judged(self.attempt)
        self.assertEqual((failed["classification"], failed["source"]), ("temp-space", "manager-measured"))
        self.assertIn(f"above its reserved pool temp-space of {self.limit} bytes", failed["detail"])
        # The remedy is the manager's own command, apart from the sentence.
        self.assertNotIn(worker_temp.COMMAND, failed["detail"])
        self.assertRegex(failed["fix"], rf"\A{worker_temp.COMMAND} \d+\Z")
        self.assertGreaterEqual(int(failed["fix"].rsplit(" ", 1)[1]), 2 * 3 * MIB)
        self.assertEqual(temp_space_ledger.failure_of(self.jobs, self.attempt), failed)
        # THE WORKER DELETES EVERYTHING IT CAN: its scratch, its temp roots.
        shutil.rmtree(os.path.dirname(scratch))
        for manager in (self.manager, self.restarted()):
            with self.subTest(restarted=manager is not self.manager):
                self.assertEqual(manager._temp_space_judged(self.attempt), failed)
                with self.assertRaises(ContractRefusal) as raised:
                    manager._temp_space_gate(self.attempt, "starting or restarting its runtime")
                said = raised.exception.message
                self.assertIn("terminal temp-space (capacity) failure", said)
                self.assertIn("no further provider turn is launched", said)
                self.assertIn("run exactly: " + failed["fix"], said)
                adopted, publish = self.publishing(manager)
                with self.assertRaisesRegex(ContractRefusal, "publishing its command is refused"):
                    publish()
                self.assertEqual(adopted, [], "no command, so no provider turn")

    def test_a_full_disk_cannot_lose_the_failure(self):
        """The Job store cannot take the row (SIMULATED `disk is full`). The
        decision is kept ON DISK in the manager's own marker (round 7), it
        refuses every launch, and the over-limit bytes are NOT reclaimed. A
        RESTARTED manager -- a reopened store, a fresh owner, no process
        memory -- reads the decision back, even after the worker deleted
        every byte that proved it, and writes the row once the store has
        room."""
        import sqlite3
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import scheduler, temp_space_ledger
        scratch = self.written(self.attempt, 3 * MIB)
        evidence = os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run", "object.o")
        with mock.patch.object(temp_space_ledger, "fail", side_effect=sqlite3.OperationalError("database or disk is full")):
            failed = self.manager._temp_space_judged(self.attempt)
            self.assertEqual((failed["classification"], failed["source"]), ("temp-space", "manager-measured"))
            self.assertIsNone(temp_space_ledger.failure_of(self.jobs, self.attempt))
            self.assertEqual(self.temp_space.pending_of(self.storage, self.attempt), failed)
            with self.assertRaises(ContractRefusal):
                self.manager._temp_space_gate(self.attempt, "starting or restarting its runtime")
            adopted, publish = self.publishing(self.manager)
            with self.assertRaises(ContractRefusal):
                publish()
            self.assertEqual(adopted, [])
            # Every ending keeps the evidence while the record is unwritten.
            self.runtime[self.attempt] = ("destroyed", False)
            scheduler.release(self.jobs, self.attempt, "settled")
            self.assertIsNone(self.manager._temp_space_reclaimed(self.attempt))
            self.assertEqual(self.manager._temp_space_swept(), [])
            self.assertTrue(os.path.exists(evidence))
            # RESTARTED WHILE THE STORE IS STILL FULL: the marker answers.
            again = self.restarted()
            self.runtime[self.attempt] = ("destroyed", False)
            with self.assertRaisesRegex(ContractRefusal, "terminal temp-space \\(capacity\\) failure"):
                again._temp_space_gate(self.attempt, "starting or restarting its runtime")
            self.assertIsNone(temp_space_ledger.failure_of(self.jobs, self.attempt))
            self.assertEqual(again._temp_space_swept(), [])
            self.assertTrue(os.path.exists(evidence), "an unrecorded decision keeps its evidence across a restart")
        # THE WORKER'S BYTES ARE GONE (nothing left to measure over the bound).
        os.unlink(evidence)
        again = self.restarted()
        self.runtime[self.attempt] = ("destroyed", False)
        with self.assertRaisesRegex(ContractRefusal, "terminal temp-space \\(capacity\\) failure"):
            again._temp_space_gate(self.attempt, "starting or restarting its runtime")
        self.assertEqual(temp_space_ledger.failure_of(self.jobs, self.attempt), failed)
        self.assertIsNone(self.temp_space.pending_of(self.storage, self.attempt))
        # Recorded now, its container confirmed gone and its final
        # measurement journalled (taken while the evidence was still there),
        # so the gate itself reclaimed what was left.
        self.assertEqual(temp_space_ledger.final_of(self.jobs, self.attempt)["outcome"], "over")
        self.assertIs(self.owner.released(self.attempt)["reclaimed"], True)
        self.assertFalse(os.path.exists(os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run")))
        self.assertEqual(temp_space_ledger.failure_of(self.jobs, self.attempt)["classification"], "temp-space")

    def test_a_marker_too_starved_for_its_document_still_fails_the_attempt(self):
        """The disk had no block for the marker's document: the EMPTY marker
        is still the decision, and a restarted manager fails the attempt on
        it and says what it knows."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import temp_space_ledger
        os.makedirs(os.path.join(self.storage, self.temp_space.PENDING), 0o700)
        open(os.path.join(self.storage, self.temp_space.PENDING, self.attempt), "w").close()
        self.assertEqual(self.temp_space.pending_of(self.storage, self.attempt), {})
        with self.assertRaisesRegex(ContractRefusal, "only the marker was kept.*No supported command changes this"):
            self.restarted()._temp_space_gate(self.attempt, "publishing its command")
        self.assertEqual(temp_space_ledger.failure_of(self.jobs, self.attempt)["source"], "manager-measured")

    def test_the_store_write_is_retried_in_the_same_process_once_the_disk_has_room(self):
        import sqlite3
        from baton_v12.job_manager import temp_space_ledger
        self.written(self.attempt, 3 * MIB)
        with mock.patch.object(temp_space_ledger, "fail", side_effect=sqlite3.OperationalError("database or disk is full")):
            failed = self.manager._temp_space_judged(self.attempt)
        self.assertTrue(self.owner.unrecorded(self.attempt))
        self.assertEqual(self.manager._temp_space_judged(self.attempt), failed)
        self.assertFalse(self.owner.unrecorded(self.attempt))
        self.assertEqual(temp_space_ledger.failure_of(self.jobs, self.attempt), failed)

    def test_the_serving_loops_walk_is_paced_and_every_gate_measures_at_once(self):
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        self.addCleanup(self.single_worker._TEMP_SPACE_MEASURED.clear)
        self.assertIsNone(self.manager._temp_space_judged(self.attempt, paced=True))
        self.written(self.attempt, 3 * MIB)
        # Within the pacing interval the serving loop does not walk again ...
        self.assertIsNone(self.manager._temp_space_judged(self.attempt, paced=True))
        # ... but a gate always measures.
        self.assertEqual(self.manager._temp_space_judged(self.attempt)["source"], "manager-measured")

    def test_the_first_record_stands_and_nothing_a_worker_says_is_a_source(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import temp_space_ledger
        fix = f"{worker_temp.COMMAND} {2 * self.limit}"
        first = temp_space_ledger.fail(self.jobs, self.attempt, "manager-measured", "first", fix)
        self.assertEqual(temp_space_ledger.fail(self.jobs, self.attempt, "manager-measured", "second", None), first)
        self.assertEqual(temp_space_ledger.failures(self.jobs._connection), [first])
        self.assertEqual(temp_space_ledger.FAILURE_SOURCES, ("manager-measured", "manager-unmeasurable"))
        for source, detail, remedy in (("worker-report", "x", None), ("manager-measured", "", None),
                                       ("manager-measured", 7, None), ("manager-measured", "x", "rm -rf /"),
                                       ("manager-measured", "x", "")):
            with self.assertRaises(ContractRefusal):
                temp_space_ledger.fail(self.jobs, "attempt-other", source, detail, remedy)
        # The composition has no path from a worker's exchange into the row.
        self.assertFalse(hasattr(self.single_worker._SingleWorker, "_temp_space_reported"))

    def test_an_overage_stops_the_exact_container_through_the_engine_and_reclaims_only_after(self):
        """THE STOP IS THE MANAGER'S, THROUGH THE ENGINE: on the serving read
        a measured overage records the terminal row FIRST, then orders the
        exact container stopped (SIMULATED engine and control record), and
        the temp space goes only once the engine's answer is a positive
        stop. Nothing is asked of the worker."""
        from baton_v12.job_manager import temp_space_ledger
        self.enterContext(mock.patch.object(self.single_worker, "TEMP_SPACE_MEASURE_SECONDS", 0))
        self.runtime[self.attempt] = ("running", False)
        self.engine.ids[self.attempt] = "rt-1"
        # Within its bound: nothing is recorded, nothing stopped.
        self.manager._temp_space_enforced(self.attempt)
        self.assertEqual(self.engine.stops, [])
        scratch = self.written(self.attempt, 3 * MIB)
        recorded_at_stop = []
        real_stop = self.engine.stop
        self.engine.stop = lambda request: (recorded_at_stop.append(
            temp_space_ledger.failure_of(self.jobs, self.attempt)), real_stop(request))[1]
        # The engine still answers running: the stop is ordered, nothing reclaimed.
        self.manager._temp_space_enforced(self.attempt)
        self.assertEqual(self.runtime[self.attempt][0], "running")
        self.assertEqual(self.engine.stops, [{"runtime_id": "rt-1", "operation_id": f"temp-space:{self.attempt}"}])
        self.assertEqual(recorded_at_stop[0]["source"], "manager-measured", "the row precedes the stop")
        self.assertEqual(temp_space_ledger.stop_of(self.jobs, self.attempt),
                         {"intended": "rt-1", "accepted": "rt-1", "confirmed": None})
        self.assertTrue(os.path.isdir(os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run")))
        self.assertIsNone(temp_space_ledger.final_of(self.jobs, self.attempt), "no final measurement of a live writer")
        # The engine confirms the stop: the final measurement, then the bytes go.
        self.engine.after_stop = "quiescent"
        self.manager._temp_space_enforced(self.attempt)
        self.assertEqual(self.runtime[self.attempt][0], "quiescent")
        self.assertEqual(len(self.engine.stops), 2)
        self.assertEqual(temp_space_ledger.stop_of(self.jobs, self.attempt)["confirmed"], "rt-1")
        self.assertEqual(temp_space_ledger.final_of(self.jobs, self.attempt)["outcome"], "over")
        # Round 8 (rule X): stopped and measured, NOT settled: nothing is
        # removed until its allocation is released, and then all of it is.
        self.assertTrue(os.path.exists(os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run")))
        from baton_v12.job_manager import scheduler
        scheduler.release(self.jobs, self.attempt, "settled")
        self.assertEqual(self.manager._temp_space_swept(), [self.attempt])
        self.assertEqual(os.listdir(scratch), [])

    def test_a_refused_gate_stops_the_container_before_it_refuses(self):
        """Round-4 finding 4. A judgment or an analysis DISPATCHES BEFORE IT
        REFRESHES, so a gate that only refused would leave the container
        running for good. The gate orders the stop and reconciles cessation
        itself, then refuses saying which it is."""
        from baton_v12.contracts import ContractRefusal
        self.runtime[self.attempt] = ("running", False)
        self.engine.ids[self.attempt] = "rt-1"
        scratch = self.written(self.attempt, 3 * MIB)
        adopted, publish = self.publishing(self.manager)
        with self.assertRaisesRegex(ContractRefusal, "ordered stopped and the engine has not confirmed it"):
            publish()
        self.assertEqual((adopted, len(self.engine.stops)), ([], 1))
        self.assertTrue(os.path.isdir(os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run")))
        self.engine.after_stop = "quiescent"
        with self.assertRaisesRegex(ContractRefusal, "its container is confirmed stopped"):
            publish()
        # Round 8 (rule X): stopped, not settled: nothing is removed yet.
        self.assertTrue(os.path.exists(os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run")))

    def test_an_unreachable_engine_never_turns_the_refusal_into_a_pass(self):
        from baton_v12.contracts import ContractRefusal
        self.runtime[self.attempt] = ("running", False)
        self.engine.ids[self.attempt] = "rt-1"
        self.written(self.attempt, 3 * MIB)
        adopted, publish = self.publishing(self.manager)
        self.engine.down = True
        with self.assertRaisesRegex(ContractRefusal, "could NOT be ordered stopped \\(the engine could not be reached"):
            publish()
        self.assertEqual(adopted, [])

    def test_a_successful_ending_is_gated_on_the_terminal_row_before_it_publishes(self):
        """Round-4 finding 9. An answered terminal beside the manager's
        capacity row owes no successful ending: `_ending` asks the gate
        after it has proved the answered terminal and before the stage's
        ending (seal, freeze, proposal, route) is entered, and the
        projection reads the row before the owed ending."""
        import inspect
        from baton_v12.job_manager import projection
        ending = inspect.getsource(self.single_worker._SingleWorker._ending)
        gate = ending.index('self._temp_space_gate(attempt_id, "publishing its successful ending")')
        self.assertLess(ending.index("only a correlated answered terminal"), gate)
        self.assertLess(gate, ending.index("adapter = self._temp_space_ending_adapter("))
        # And on every entry, a replay included, the row is asked first.
        self.assertLess(ending.index('"resuming or publishing its successful ending", measure=False, stage=stage)'),
                        ending.index('if manual_phase(getattr(self, "job_task", None), stage) is not None:'))  # 084: was kind == "research"
        self.assertLess(gate, ending.rindex("return self.stage.end("))
        state = inspect.getsource(projection._observed_state)
        self.assertLess(state.index('entry.get("temp_space_failure") is not None'), state.index("_ending_owed(entry)"))
        self.assertLess(state.index('observed.get("start_failure") is not None'),
                        state.index('entry.get("temp_space_failure") is not None'))

    def test_a_stale_observation_orders_no_stop(self):
        """Round-4 finding 9: settlement's stale reconciliation promises
        observation only, so it asks the engine WITHOUT the temp-space
        enforcement; the serving read is the one that enforces."""
        import inspect
        stale = inspect.getsource(self.single_worker._SingleWorker._reconcile_stale_runtime)
        self.assertIn("self.refresh_runtime(stage, enforce=False)", stale)
        self.assertNotIn("_temp_space_enforced", stale)
        self.assertNotIn("_temp_space_stopped", stale)
        # Round 7: the serving read enforces FIRST, before it validates a
        # workspace or reconciles anything; the observation half enforces nothing.
        refresh = inspect.getsource(self.single_worker._SingleWorker.refresh_runtime)
        self.assertLess(refresh.index("if enforce:"), refresh.index("self._temp_space_enforced(attempt_id)"))
        self.assertLess(refresh.index("self._temp_space_enforced(attempt_id)"),
                        refresh.index("self._refreshed_runtime(attempt_id, state)"))
        observed = inspect.getsource(self.single_worker._SingleWorker._refreshed_runtime)
        self.assertIn("reconcile_runtime(self.control, adapter, attempt_id=attempt_id)", observed)
        self.assertNotIn("_temp_space", observed)
        command = inspect.getsource(self.single_worker._SingleWorker.command)
        self.assertLess(command.index("self._temp_space_gate(attempt_id, "), command.index("exchange.publish_command("))


class TheWorkerEnforcesNothing(DiskTemp):
    """Owner ruling 2026-12-16: "workers shouldn't do killing... we
    ultimately don't trust it, manager must do it via docker". The worker
    proves its delivery at start and then runs normally."""

    GONE = ("_temp_guarded", "_temp_children_stopped", "_temp_process_table", "_temp_subreaper", "_temp_space_over",
            "_temp_space_used", "_temp_space_roots", "_temp_space_refusal", "_temp_space_terminal", "_temp_space_failed",
            "_temp_marked", "_temp_space_fix", "_ran_child")

    def test_no_in_worker_enforcement_remains(self):
        import inspect
        for name in self.GONE:
            self.assertFalse(hasattr(ClaudeAgent, name), name)
        for name in ("TEMP_POLL_SECONDS", "TEMP_STOP_SECONDS", "TEMP_STOP_INTERVAL", "TEMP_STOP_STABLE_SCANS",
                     "TEMP_ATTEMPT_VARIABLE", "TEMP_WALK_DEPTH", "_TEMP_SPACE_ENDED", "_TEMP_SUBREAPER", "TEMP_SPACE_FAILED"):
            self.assertFalse(hasattr(claude_agent, name), name)
        source = inspect.getsource(claude_agent)
        for word in ("PR_SET_CHILD_SUBREAPER", "SIGSTOP", "prctl", "BATON_ATTEMPT="):
            self.assertNotIn(word, source)

    def test_a_turn_past_the_bound_runs_normally_in_the_worker(self):
        """The provider writes past the delivered bound. The worker neither
        measures nor signals: the turn completes; enforcing the bound is the
        manager's measurement and its engine stop."""
        self.small(16 * MIB)
        seen = []

        def run(argv, **options):
            with open(os.path.join(options["env"]["TMPDIR"], "huge.o"), "wb") as written:
                written.write(os.urandom(24 * MIB))
            seen.append(sorted(options["env"]))
            self.submit_proposal()
            return subprocess.CompletedProcess(argv, 0, None, None)

        ClaudeAgent(run=run, home=self.scratch).work({"contract": "t"}, list(adapter_cases.DECLARED))
        self.assertTrue(seen)
        self.assertNotIn("BATON_ATTEMPT", seen[0])


class TheVerifierExits(LedgerCase):
    """05S (review r5 finding 7): the structured exits of a refused verifier directory."""

    def test_the_exits_are_recorded_once_read_back_live_and_detached_and_a_malformed_one_is_refused(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import read_snapshot, temp_space_ledger
        exits = [{"label": "cancel", "command": "baton-v12-stack job cancel W1 --run r", "text": "cancel this Run"},
                 {"label": "re-run", "command": None, "text": "then re-run its Job"}]
        said = "the verifier directory is missing"
        for bad in ([], None, [{"label": "cancel"}], [dict(exits[0], command="")], [dict(exits[0], command="two\nlines")],
                    [dict(exits[0], text=None)], [dict(exits[0], more=1)]):
            with self.subTest(bad=bad), self.assertRaises(ContractRefusal) as refused:
                temp_space_ledger.verifier_refused(self.jobs, "attempt-1", said, bad)
            self.assertIn(temp_space_ledger.NO_CALLER_FIX, refused.exception.message)
        self.assertIsNone(temp_space_ledger.verifier_exits_of(self.jobs, "attempt-1", said))
        with self.assertRaises(ContractRefusal):
            temp_space_ledger.verifier_refused(self.jobs, "attempt-1", "", exits)
        for _again in range(2):
            temp_space_ledger.verifier_refused(self.jobs, "attempt-1", said, exits)
        self.assertEqual(temp_space_ledger.verifier_exits_of(self.jobs, "attempt-1", said), exits)
        detached = read_snapshot.load(self.jobs, None)
        self.assertEqual(temp_space_ledger.verifier_exits_of(detached, "attempt-1", said), exits)
        # THEY BELONG TO THAT ONE REFUSAL (review r1): no other attempt's, and
        # no other failure of the same attempt.
        for store in (self.jobs, detached):
            self.assertIsNone(temp_space_ledger.verifier_exits_of(store, "attempt-2", said))
            self.assertIsNone(temp_space_ledger.verifier_exits_of(store, "attempt-1", "the credential source refused"))

    def test_an_attempt_that_is_no_phase_of_a_run_gets_the_plain_cause_and_nothing_else(self):
        """05S round 6 (owner 2026-12-17): a failure analysis or a
        derived-result judgment that meets the refusal is GIVEN UP. Its
        composition (marked by its `judgment_document`) answers the plain
        cause with its classification: no command in the sentence or beside
        it, no promise of one, nothing journalled, and no read made of the
        Authority, the instance or the Job store to compose any."""
        from baton_v12.job_manager import temp_space_ledger
        from tools import single_worker
        space, manager = self.temp_space, self.worker()
        manager.judgment_document = b"{}"
        manager.session = types.SimpleNamespace(job_runs=mock.Mock(side_effect=AssertionError("no command is composed for it")))
        with mock.patch.object(single_worker._SingleWorker, "_temp_owner", side_effect=AssertionError("nothing is journalled for it")):
            refused = single_worker._SingleWorker._verifier_refused(
                manager, {"attempt_id": "analysis-1", "job_id": "a", "work_id": "work:analyst"}, space._verifier_refusal("the verifier directory is missing"))
        self.assertEqual((refused.category, refused.code, refused.message), ("integrity", "path", "the verifier directory is missing"))
        self.assertEqual((refused.temp_space_fix, refused.temp_space_new_run, hasattr(refused, "temp_space_fixes")), (None, False, False))
        self.assertEqual(temp_space_ledger._kind_rows(self.jobs._connection, temp_space_ledger.VERIFIER_REFUSED_KIND), [])
        # ANY OTHER REFUSAL IS ANSWERED AS IT IS, for it as for a stage attempt.
        other = space.ContractRefusal("integrity", "limit", "over its temp space")
        self.assertIs(single_worker._SingleWorker._verifier_refused(manager, {"attempt_id": "analysis-1"}, other), other)

    def test_the_pair_is_printed_only_while_replace_runs_own_checks_accept_and_no_answer_is_kept(self):
        """05S round 4 (T1): the worker composition prints the cancel and
        re-run pair ONLY when `run_replacement.acceptance` -- the standing
        checks `job replace-run` itself refuses on -- refuses nothing, and a
        status read asks the same function again each time. Over a real Job
        store, ledger and scheduler rows (SIMULATED: the Authority session's
        selection read, the instance selector, and, where a case says so, the
        Run's frozen source and resolution, which this bare store has none of):

        - NO FROZEN RESOLUTION, and A SELECTION THAT IS ANOTHER RUN: no
          command, and that function's own sentence;
        - A READ THAT FAILS: no command, the cause, and NOT a refusal;
        - ACCEPTED: the pair.

        Each refusal journals the SAME thing -- the pair and its Run -- so the
        evaluation of every one of them follows what is true at the read, not
        what was true when it was refused."""
        from baton_v12.job_manager import creation, projection, run_replacement, temp_space_ledger, worker_lock
        from tools import job_observation, job_viewer, single_worker, stack
        space, manager = self.temp_space, self.worker()
        selected = ["a"]
        manager.session = types.SimpleNamespace(job_runs=lambda work: {"selected_job_id": selected[0], "acting_job_id": None,
                                                                       "satisfying_job_id": None, "revision": 1, "work": work})
        phase = self.stage("a")["attempt_id"]
        with self.free(2 * self.limit):
            self.reserve("a")
        self.enterContext(mock.patch.object(worker_lock, "selector_of", lambda store: "/srv/one/instance.json"))
        frozen = lambda: mock.patch.multiple(creation, project_source_of=lambda store, run: {"project_uuid": "p", "source": "s", "revision": "r"},  # noqa: E731
                                             resolution_of=lambda store, run: {"resolved": run})
        completes = lambda cause: single_worker._SingleWorker._verifier_refused(  # noqa: E731
            manager, {"attempt_id": phase, "job_id": "a"}, space._verifier_refusal(cause))
        again = f"{space.VERIFIER_AGAIN}: `baton-v12-stack status --instance /srv/one/instance.json`"
        # THE REAL FUNCTION on this store: Run `a` has no frozen source or resolution.
        unfrozen = ["Run a has no frozen project source", "Run a has no frozen resolution to replace"]
        self.assertEqual(run_replacement.acceptance(self.jobs, manager.session, work_id="work:a", run="a")["refusals"], unfrozen)
        refused = completes("the verifier directory is missing")
        self.assertEqual((refused.category, refused.code), ("integrity", "path"))
        self.assertEqual(refused.message, f"the verifier directory is missing. {space.VERIFIER_NO_COMMAND}: {'; and '.join(unfrozen)}. {again}")
        self.assertEqual((refused.temp_space_fix, refused.temp_space_fixes, refused.temp_space_new_run), (None, (), False))
        # ANOTHER RUN IS THE JOB'S CURRENT RUN: asked nothing else.
        selected[0] = "b"
        moved = "--expect-run a is not the current Run of Job work:a (current: b)"
        with frozen():
            elsewhere = completes("the verifier directory is not a directory")
        self.assertEqual(elsewhere.message, f"the verifier directory is not a directory. {space.VERIFIER_NO_COMMAND}: {moved}. {again}")
        # A READ THAT FAILS proves nothing: no command, the cause, no refusal.
        selected[0] = "a"
        with frozen(), mock.patch.object(manager.session, "job_runs", side_effect=OSError("disk I/O error")):
            unread = completes("the verifier directory is a symlink")
        self.assertEqual(unread.message, f"the verifier directory is a symlink. {space.VERIFIER_UNREAD} (OSError: disk I/O error). {again}")
        self.assertEqual((unread.temp_space_fixes, unread.temp_space_new_run), ((), False))
        # ACCEPTED: the pair, in the sentence and apart from it.
        with frozen():
            served = completes("the verifier directory is gone")
        cancel, replace = served.temp_space_fixes
        self.assertEqual(served.message, f"the verifier directory is gone. {space.VERIFIER_EXIT}: run `{cancel}` and, once the Run has ended, `{replace}`")
        self.assertEqual(cancel.split(" --reason ")[0], "baton-v12-stack job cancel work:a --run a --instance /srv/one/instance.json")
        self.assertTrue(replace.startswith("baton-v12-stack job replace-run work:a --instance /srv/one/instance.json --expect-run a --request-id "))
        # WHAT EACH OF THE FOUR JOURNALLED: the pair. No verdict.
        pair = [{"label": "cancel", "command": cancel, "text": "cancel this Run"},
                {"label": "re-run", "command": replace, "text": "then, once the Run has ended, re-run its Job"}]
        records = [temp_space_ledger.verifier_refusal_of(self.jobs, phase, one.message) for one in (refused, elsewhere, unread, served)]
        self.assertEqual([one["exits"] for one in records], [pair] * 4)
        self.assertEqual(len({one["refusal"] for one in records}), 4)
        # A READER WITH NO AUTHORITY withholds the pair and says why; one that
        # has it asks NOW, whatever the refusal said when it was made.
        withheld = projection._exits_unevaluated(records[0])
        self.assertEqual(withheld, [{"label": "none", "command": None, "text": space.EXITS_UNEVALUATED, "refusal": records[0]["refusal"]}])
        document = {"schema": stack.STATUS_SCHEMA, "canonical": True, "observed_at": "2026-09-02T00:00:00.000Z", "incarnation": "publisher",
                    "jobs": [{"job_id": "a", "display_name": "a", "stages": [
                        {"stage_id": "a/implementation", "state": "exceptional", "kind": "implementation", "attempt_id": phase, "episode": 1,
                         "gates": [], "episodes": [{"attempt_id": phase, "episode": 1}], "allocation": None, "temp_space_exits": withheld}]}]}
        shown = lambda held: [line.strip() for line in job_viewer.render_detail(job_viewer.read_snapshot(held, received_at=0), "a", now=0)]  # noqa: E731
        exits_of = lambda held: held["jobs"][0]["stages"][0]["temp_space_exits"]  # noqa: E731
        self.assertIn("Exit (none): " + space.EXITS_UNEVALUATED, " ".join(shown(document)))
        self.assertFalse([line for line in shown(document) if line.startswith(job_observation.COMMAND_FACT)])
        now = projection.temp_space_exits_now(document, self.jobs, manager.session)
        self.assertEqual(exits_of(now), [{"label": "none", "command": None, "text": f"{space.EXITS_REFUSED}: {'; and '.join(unfrozen)}. {space.EXITS_AGAIN}"}])
        self.assertEqual(exits_of(document), withheld, "the document read is not changed in place")
        self.assertFalse([line for line in shown(now) if line.startswith(job_observation.COMMAND_FACT)])
        with frozen():
            selected[0] = "b"
            self.assertEqual(exits_of(projection.temp_space_exits_now(document, self.jobs, manager.session))[0]["text"],
                             f"{space.EXITS_REFUSED}: {moved}. {space.EXITS_AGAIN}")
            selected[0] = "a"
            with mock.patch.object(manager.session, "job_runs", side_effect=OSError("disk I/O error")):
                self.assertEqual(exits_of(projection.temp_space_exits_now(document, self.jobs, manager.session))[0]["text"],
                                 f"{space.EXITS_UNREAD}: OSError: disk I/O error. {space.EXITS_AGAIN}")
            self.assertEqual(exits_of(projection.temp_space_exits_now(document, self.jobs, None))[0]["text"],
                             f"{space.EXITS_UNREAD}: OSError: the Authority could not be read. {space.EXITS_AGAIN}")
            now = projection.temp_space_exits_now(document, self.jobs, manager.session)
            self.assertEqual(exits_of(now), pair)
            self.assertEqual([line[len(job_observation.COMMAND_FACT):] for line in shown(now) if line.startswith(job_observation.COMMAND_FACT)], [cancel, replace])

    def test_a_transient_error_in_the_first_lookup_still_records_the_refusal_prints_no_command_and_is_asked_again(self):
        """05S round 5 (review r4, item 3): THE FIRST READ IS ISOLATED LIKE
        THE REST. Completing a verifier-directory refusal reads the instance
        selector, then the Run's Job, then `job replace-run`'s own checks. A
        transient error in ANY of them -- the first included -- leaves the
        refusal a refusal: it is returned to be recorded as the attempt's
        failure with its classification and cause, prints no command, says
        which read failed, and is not kept as an answer.

        - THE RUN'S JOB COULD NOT BE READ: the pair is composed from the Job
          the attempt's own stage names, reading nothing, and journalled with
          its Run, so the next status read evaluates and prints it;
        - THE SELECTOR COULD NOT BE READ, or the stage names no Job: no pair
          can be composed, none is journalled, and the sentence says exactly
          that instead of promising a later evaluation.

        (Real store, ledger and `run_replacement.acceptance`; SIMULATED: the
        failing reads, the Authority session's selection read, the selector
        and the Run's frozen source and resolution.)"""
        import sqlite3
        from baton_v12.job_manager import account_pause, creation, projection, temp_space_ledger, worker_lock
        from tools import single_worker
        space, manager = self.temp_space, self.worker()
        manager.session = types.SimpleNamespace(job_runs=lambda work: {"selected_job_id": "a", "acting_job_id": None,
                                                                       "satisfying_job_id": None, "revision": 1, "work": work})
        phase = self.stage("a")["attempt_id"]
        with self.free(2 * self.limit):
            self.reserve("a")
        self.enterContext(mock.patch.object(worker_lock, "selector_of", lambda store: "/srv/one/instance.json"))
        self.enterContext(mock.patch.multiple(creation, project_source_of=lambda store, run: {"project_uuid": "p", "source": "s", "revision": "r"},
                                              resolution_of=lambda store, run: {"resolved": run}))
        completes = lambda cause, **stage: single_worker._SingleWorker._verifier_refused(  # noqa: E731
            manager, dict({"attempt_id": phase, "job_id": "a", "work_id": "work:a"}, **stage), space._verifier_refusal(cause))
        again = f"{space.VERIFIER_AGAIN}: `baton-v12-stack status --instance /srv/one/instance.json`"
        # UNDISTURBED, for comparison: the pair this Run is given.
        cancel, replace = completes("the verifier directory is gone").temp_space_fixes
        pair = [{"label": "cancel", "command": cancel, "text": "cancel this Run"},
                {"label": "re-run", "command": replace, "text": "then, once the Run has ended, re-run its Job"}]
        # THE FIRST JOB LOOKUP FAILS, whatever the error is.
        for number, fault in enumerate((sqlite3.OperationalError("disk I/O error"), OSError("the store went away"), KeyError("stages"))):
            cause = f"the verifier directory is missing ({number})"
            with self.subTest(fault=fault), mock.patch.object(account_pause, "job_of_run", side_effect=fault) as lookup:
                unread = completes(cause)
                self.assertEqual(lookup.call_count, 1, "the composition from the stage's own Job reads nothing")
            self.assertEqual((unread.category, unread.code), ("integrity", "path"))
            self.assertEqual(unread.message, f"{cause}. {space.VERIFIER_UNREAD} ({single_worker.failure_cause(fault)}). {again}")
            self.assertEqual((unread.temp_space_fix, unread.temp_space_fixes, unread.temp_space_new_run), (None, (), False))
            for promised in (space.VERIFIER_EXIT, " job cancel ", "--request-id"):
                self.assertNotIn(promised, unread.message)
            # JOURNALLED: the pair and its Run, no verdict -- exactly what an undisturbed refusal journals.
            record = temp_space_ledger.verifier_refusal_of(self.jobs, phase, unread.message)
            self.assertEqual(record["exits"], pair)
            # ASKED AGAIN BY STATUS, which can read now: the pair.
            withheld = projection._exits_unevaluated(record)
            self.assertEqual(withheld, [{"label": "none", "command": None, "text": space.EXITS_UNEVALUATED, "refusal": record["refusal"]}])
            document = {"jobs": [{"job_id": "a", "stages": [{"stage_id": "a/implementation", "attempt_id": phase, "temp_space_exits": withheld}]}]}
            self.assertEqual(projection.temp_space_exits_now(document, self.jobs, manager.session)["jobs"][0]["stages"][0]["temp_space_exits"], pair)
        # NO PAIR CAN BE COMPOSED: said, and nothing is promised.
        uncomposed = []
        with mock.patch.object(worker_lock, "selector_of", side_effect=OSError("the instance record went away")):
            uncomposed.append((completes("the verifier directory is a symlink"), "OSError: the instance record went away"))
        with mock.patch.object(account_pause, "job_of_run", side_effect=sqlite3.OperationalError("database is locked")):
            uncomposed.append((completes("the verifier directory is a file", work_id=None), "OperationalError: database is locked"))
        for refused, fault in uncomposed:
            cause = refused.message.split(". ")[0]
            self.assertEqual((refused.category, refused.code), ("integrity", "path"))
            self.assertEqual(refused.message, f"{cause}. {space.VERIFIER_UNREAD} ({fault}). {space.VERIFIER_UNCOMPOSED}")
            self.assertEqual((refused.temp_space_fixes, refused.temp_space_new_run), ((), False))
            self.assertNotIn(space.VERIFIER_AGAIN, refused.message)
            record = temp_space_ledger.verifier_refusal_of(self.jobs, phase, refused.message)
            self.assertEqual([one["command"] for one in record["exits"]], [None, None])
            self.assertIn(space.VERIFIER_UNCOMPOSED, record["exits"][0]["text"])
            self.assertEqual(projection._exits_unevaluated(record), record["exits"], "nothing to evaluate, and it says so itself")

    def test_a_failure_to_read_the_journalled_commands_again_is_said_on_its_own_line_and_the_rest_of_status_is_kept(self):
        """05S round 5 (review r4, D): the status read that evaluates a
        refusal's commands reads them from the journal again. When THAT read
        fails -- an I/O error, whatever it is -- the failure is the line of
        the one refusal it concerns, with its cause and no command, and every
        other refusal, stage and Run of the document is what it was. The next
        read asks again. (Real store and ledger; SIMULATED selection read,
        frozen inputs and the failing read.)"""
        import sqlite3
        from baton_v12.job_manager import creation, projection, temp_space_ledger
        from tools import job_observation, job_viewer, stack
        space = self.temp_space
        pair = lambda run: [{"label": "cancel", "command": f"baton-v12-stack job cancel work:{run} --run {run}", "text": "cancel this Run"},  # noqa: E731
                            {"label": "re-run", "command": f"baton-v12-stack job replace-run work:{run} --expect-run {run}", "text": "then, once the Run has ended, re-run its Job"}]
        attempts = {run: self.stage(run)["attempt_id"] for run in ("a", "b")}
        held = {}
        for run, attempt in attempts.items():
            temp_space_ledger.verifier_refused(self.jobs, attempt, "the verifier directory is missing", pair(run))
            held[attempt] = temp_space_ledger.verifier_refusal_of(self.jobs, attempt, "the verifier directory is missing")
        withheld = lambda attempt: projection._exits_unevaluated(held[attempt])  # noqa: E731
        document = {"schema": stack.STATUS_SCHEMA, "canonical": True, "observed_at": "2026-09-02T00:00:00.000Z", "incarnation": "publisher", "jobs": [
            {"job_id": run, "display_name": run, "stages": [
                {"stage_id": run + "/implementation", "state": "exceptional", "kind": "implementation", "attempt_id": attempt, "episode": 1,
                 "gates": [], "episodes": [{"attempt_id": attempt, "episode": 1}], "allocation": None, "temp_space_exits": withheld(attempt)}]}
            for run, attempt in attempts.items()]}
        session = types.SimpleNamespace(job_runs=lambda work: {"selected_job_id": work.split(":")[1], "acting_job_id": None, "satisfying_job_id": None, "revision": 1})
        read, lost = temp_space_ledger.verifier_refusal, {held[attempts["a"]]["refusal"]: sqlite3.OperationalError("disk I/O error")}

        def fails(store, refusal):
            if refusal in lost:
                raise lost[refusal]
            return read(store, refusal)

        unread = lambda cause: [{"label": "none", "command": None, "text": f"{space.EXITS_UNREAD_JOURNAL}: {cause}. {space.EXITS_AGAIN}"}]  # noqa: E731
        with mock.patch.multiple(creation, project_source_of=lambda store, run: {"project_uuid": "p", "source": "s", "revision": "r"},
                                 resolution_of=lambda store, run: {"resolved": run}):
            with mock.patch.object(temp_space_ledger, "verifier_refusal", fails):
                now = projection.temp_space_exits_now(document, self.jobs, session)
            first, second = now["jobs"]
            # EACH FAILED READ, IN PLACE, WITH ITS CAUSE AND NO COMMAND ...
            self.assertEqual(first["stages"][0]["temp_space_exits"], unread("OperationalError: disk I/O error"))
            self.assertNotIn("temp_space_exits", first, "a Run carries none of its own (round 6)")
            # ... AND THE REST OF STATUS: the other Run's refusal is evaluated and printed.
            self.assertEqual(second["stages"][0]["temp_space_exits"], pair("b"))
            self.assertEqual([one["job_id"] for one in now["jobs"]], ["a", "b"])
            self.assertEqual({key: value for key, value in now.items() if key != "jobs"}, {key: value for key, value in document.items() if key != "jobs"})
            lines = [line.strip() for line in job_viewer.render_detail(job_viewer.read_snapshot(now, received_at=0), "a", now=0)]
            self.assertIn("Exit (none): " + space.EXITS_UNREAD_JOURNAL + ": OperationalError: disk I/O error", " ".join(lines))
            self.assertFalse([line for line in lines if line.startswith(job_observation.COMMAND_FACT)])
            # NOT KEPT: the next read, which can read them, prints them.
            again = projection.temp_space_exits_now(document, self.jobs, session)
        self.assertEqual(again["jobs"][0]["stages"][0]["temp_space_exits"], pair("a"))
        self.assertIn("could not be read again", space.EXITS_UNREAD_JOURNAL)


class TheUnstartedExit(LedgerCase):
    """Round-4 finding 3 (owner-approved exit): a never-started attempt whose
    reservation no allocation will end is released by REUSING the
    pre-attachment fence and settlement, never on age or a missing runtime
    id alone. The fence, the settlement and the control record are
    SIMULATED; the Job store, the ledger and the disk are real.

    05S (review r5 finding 3): every cut of that exit REPLAYS -- from
    `cancel-requested` and from a runtime-less `destroyed` the declared
    fence is carried to the Authority again before the settlement -- its
    intent is journalled before anything is fenced, and a refusal is the
    caller's and is recorded, never swallowed. (The same exit over the REAL
    fence, settlement, control store and Authority, reached through the
    manager's own tick and restart, is in
    `tests.tools.test_stage_execution`.)"""

    def setUp(self):
        super().setUp()
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import temp_space_ledger
        self.refusal, self.ledger = ContractRefusal, temp_space_ledger
        self.manager = self.worker()
        self.acts = []
        self.fence_refuses = self.settle_refuses = False
        # The attempts whose pre-attach fence is DECLARED in the control store.
        self.declared = set()

        def fence(stage, *, reason):
            self.assertIsNotNone(self.ledger.unstarted_of(self.jobs, stage["attempt_id"])["intended"], "intent first")
            if self.fence_refuses:
                raise ContractRefusal("refused", "precondition", "the Authority refused the fence")
            self.acts.append(("fence", stage["attempt_id"], reason))
            self.declared.add(stage["attempt_id"])
            self.runtime[stage["attempt_id"]] = ("cancel-requested", False)

        def refence(stage):
            if stage["attempt_id"] not in self.declared:
                return None
            if self.fence_refuses:
                raise ContractRefusal("refused", "precondition", "the Authority refused the fence")
            self.acts.append(("refence", stage["attempt_id"]))
            return {"fenced": True}

        def settle(stage):
            if self.settle_refuses or stage["attempt_id"] not in self.declared:
                raise ContractRefusal("refused", "precondition", "no positive never-started fence")
            self.acts.append(("settle", stage["attempt_id"]))
            self.runtime[stage["attempt_id"]] = ("destroyed", False)

        self.manager.fence_unstarted_attempt, self.manager.settle_unstarted_attempt = fence, settle
        self.manager.refence_unstarted_attempt = refence
        with self.free(2 * self.limit):
            self.scratch = self.policy.scratch_of("judgment-1")
            os.makedirs(self.scratch, 0o700)
            self.manager._temp_space("judgment-1", self.scratch)
        self.stage_1 = {"attempt_id": "judgment-1"}

    def live(self):
        return self.ledger.live(self.jobs._connection)

    def test_fence_then_settle_then_release_and_it_replays(self):
        self.runtime["judgment-1"] = ("not-started", False)
        # Nothing else ever releases it: not the sweep, not an ending.
        self.assertEqual(self.manager._temp_space_swept(), [])
        self.manager._temp_space_settled("judgment-1")
        self.assertEqual(self.live(), [("judgment-1", self.limit)])
        released = self.manager.release_unstarted_temp_space(self.stage_1, reason="stale recovery")
        self.assertEqual(self.acts, [("fence", "judgment-1", "stale recovery"), ("settle", "judgment-1")])
        # Round 8: the delivery document and the verifier directory go AT
        # this settlement, not before it, so the release counts them.
        self.assertGreater(released["removed"], 0)
        self.assertEqual(released, {"attempt_id": "judgment-1", "reclaimed": True, "removed": released["removed"],
                                    "retained": 0})
        self.assertEqual(self.live(), [])
        # Replayed: no second fence, the same release.
        self.assertEqual(self.manager.release_unstarted_temp_space(self.stage_1, reason="again"), released)
        self.assertEqual(len(self.acts), 2)
        # 05S: the intent is the first record and it stands.
        self.assertEqual(self.ledger.unstarted_of(self.jobs, "judgment-1"),
                         {"intended": {"attempt_id": "judgment-1", "reason": "stale recovery"}, "refused": None,
                          "carried": {"attempt_id": "judgment-1"}})
        self.assertEqual(self.ledger.unstarted_owed(self.jobs), [])

    def test_a_crash_between_the_fence_and_the_settlement_replays_the_fence_then_settles(self):
        """05S (review r5 finding 3). The fence commits its declaration
        (`cancel-requested`) BEFORE it reaches the Authority, so a crash
        there left the assignment live. Resuming at the settlement alone
        never carried it: the declared fence is carried again FIRST."""
        self.runtime["judgment-1"] = ("cancel-requested", False)
        self.declared.add("judgment-1")
        self.manager.release_unstarted_temp_space(self.stage_1, reason="stale recovery")
        self.assertEqual(self.acts, [("refence", "judgment-1"), ("settle", "judgment-1")])
        self.assertEqual(self.live(), [])

    def test_a_crash_after_the_settlement_replays_both_before_the_release(self):
        """05S. The settlement commits (`destroyed`, no runtime) before it
        discharges the Authority's gate, and the release comes after both:
        a crash there replays the declared fence and the settlement (each by
        its own identity), then releases. A runtime-less `destroyed` attempt
        that NO pre-attach fence declared is released as it always was,
        with nothing fenced or settled on a guess."""
        self.runtime["judgment-1"] = ("destroyed", False)
        self.declared.add("judgment-1")
        released = self.manager.release_unstarted_temp_space(self.stage_1, reason="stale recovery")
        self.assertEqual(self.acts, [("refence", "judgment-1"), ("settle", "judgment-1")])
        self.assertIs(released["reclaimed"], True)
        self.assertEqual(self.live(), [])
        with self.free(2 * self.limit):
            scratch = self.policy.scratch_of("judgment-2")
            os.makedirs(scratch, 0o700)
            self.manager._temp_space("judgment-2", scratch)
        self.runtime["judgment-2"] = ("destroyed", False)
        del self.acts[:]
        self.assertIs(self.manager.release_unstarted_temp_space({"attempt_id": "judgment-2"}, reason="r")["reclaimed"], True)
        self.assertEqual(self.acts, [])

    def test_a_cancel_requested_attempt_no_fence_declared_is_refused_by_the_settlement_itself(self):
        """05S: an attempt some OTHER act left `cancel-requested` has no
        pre-attach declaration to replay. The settlement is still asked, so
        its own refusal says what is missing -- and nothing is released."""
        self.runtime["judgment-1"] = ("cancel-requested", False)
        with self.assertRaises(self.refusal) as raised:
            self.manager.release_unstarted_temp_space(self.stage_1, reason="r")
        self.assertIn("no positive never-started fence", raised.exception.message)
        self.assertEqual((self.acts, self.live()), ([], [("judgment-1", self.limit)]))

    def test_an_attempt_that_ended_before_any_start_is_released_without_a_fence(self):
        """05S: a recorded start or preparation failure, or a completed
        pre-launch settlement, is already a positive ending before any
        start (`_temp_runtime`). It is released as it is: the fence would
        refuse an attempt that has ended, and hold its reservation."""
        self.runtime["judgment-1"] = ("not-started", True)
        released = self.manager.release_unstarted_temp_space(self.stage_1, reason="r")
        self.assertEqual((self.acts, released["reclaimed"], self.live()), ([], True, []))
        self.assertIsNone(self.ledger.unstarted_of(self.jobs, "judgment-1")["intended"])

    def test_a_store_that_cannot_take_the_intent_fences_nothing(self):
        import sqlite3
        self.runtime["judgment-1"] = ("not-started", False)
        with mock.patch.object(self.ledger, "unstarted_intended", side_effect=sqlite3.OperationalError("disk is full")), \
                self.assertRaises(self.refusal) as raised:
            self.manager.release_unstarted_temp_space(self.stage_1, reason="r")
        self.assertIn("could not record the intent", raised.exception.message)
        self.assertEqual((self.acts, self.live()), ([], [("judgment-1", self.limit)]))

    def test_a_refused_fence_a_runtime_identity_or_no_record_keeps_the_reservation(self):
        from baton_v12.contracts import ContractRefusal
        # No control record at all: a missing runtime is not a proof.
        self.assertIsNone(self.manager.release_unstarted_temp_space(self.stage_1, reason="r"))
        self.assertEqual((self.acts, self.live()), ([], [("judgment-1", self.limit)]))
        # A runtime identity exists: this is not a never-started attempt.
        self.runtime["judgment-1"] = ("not-started", False)
        self.engine.ids["judgment-1"] = "rt-9"
        self.assertIsNone(self.manager.release_unstarted_temp_space(self.stage_1, reason="r"))
        self.assertEqual((self.acts, self.live()), ([], [("judgment-1", self.limit)]))
        # A start that may be in flight.
        del self.engine.ids["judgment-1"]
        self.runtime["judgment-1"] = ("start-requested", False)
        self.assertIsNone(self.manager.release_unstarted_temp_space(self.stage_1, reason="r"))
        self.assertEqual(self.live(), [("judgment-1", self.limit)])
        # The fence refuses: the refusal is the caller's, nothing is released.
        self.runtime["judgment-1"] = ("not-started", False)
        self.fence_refuses = True
        with self.assertRaises(ContractRefusal):
            self.manager.release_unstarted_temp_space(self.stage_1, reason="r")
        self.assertEqual(self.live(), [("judgment-1", self.limit)])

    def test_an_allocated_attempt_is_never_fenced_by_this_exit(self):
        a = self.stage("a")
        with self.free(4 * self.limit):
            self.reserve("a")
        self.runtime[a["attempt_id"]] = ("not-started", False)
        self.assertIsNone(self.manager.release_unstarted_temp_space(a, reason="r"))
        self.assertEqual(self.acts, [])

    def test_a_refused_recovery_is_raised_recorded_and_listed_until_it_succeeds(self):
        """05S (review r5 finding 3): SURFACE REFUSALS. The recovery act
        raises the refusal naming the attempt, that its reservation is KEPT,
        the refusing owner's own words and that no command exists; it is a
        Job-store row, so status lists the held reservation with its CURRENT
        cause (real ledger, real snapshot, real projection, real renderer);
        the same cause on a later pass costs no second row; and a recovery
        that then succeeds is no longer listed."""
        from baton_v12.job_manager import projection, read_snapshot
        from tools import job_observation, job_viewer
        self.runtime["judgment-1"] = ("not-started", False)
        self.fence_refuses = True
        for _again in range(2):
            with self.assertRaises(self.refusal) as raised:
                self.manager.recover_unstarted_temp_space(self.stage_1, reason="its Job was cancelled")
        said = raised.exception.message
        self.assertIn("never-started attempt judgment-1", said)
        self.assertIn("was refused (the Authority refused the fence), so the reservation is KEPT", said)
        self.assertIn("No supported command ends a never-started attempt or releases its reservation", said)
        self.assertIsNone(raised.exception.temp_space_fix)
        self.assertEqual((raised.exception.category, raised.exception.code), ("refused", "precondition"))
        held = [{"attempt_id": "judgment-1", "bytes": self.limit, "released": False, "reason": "its Job was cancelled",
                 "why": "the Authority refused the fence"}]
        self.assertEqual(self.ledger.unstarted_owed(self.jobs), ["judgment-1"])
        self.assertEqual(self.ledger.unstarted(self.jobs), held)
        self.assertEqual(self.ledger.unstarted(read_snapshot.load(self.jobs, None)), held)
        self.assertEqual(self.ledger.unstarted_of(self.jobs, "judgment-1")["refused"]["pass"], 1, "one row per reason")
        # A DIFFERENT obstacle is a new row, and the current one is shown.
        self.fence_refuses, self.settle_refuses = False, True
        with self.assertRaises(self.refusal):
            self.manager.recover_unstarted_temp_space(self.stage_1, reason="its Job was cancelled")
        held[0]["why"] = "no positive never-started fence"
        self.assertEqual(self.ledger.unstarted(self.jobs), held)
        # THE REAL STATUS DOCUMENT AND ITS REAL RENDERING. (SIMULATED: the
        # serving side a status asks about each stage, `fixtures.FakeOperations`.)
        from tests.job_manager import fixtures
        operations = fixtures.FakeOperations()
        document = projection.status(self.jobs, operations, observed_at=fixtures.NOW)
        self.assertEqual(document["temp_space_unstarted"], held)
        self.assertEqual(projection.status(self.jobs, operations, observed_at=fixtures.NOW, job_ids=[])["temp_space_unstarted"],
                         held, "shown whatever is selected: no stage owns such an attempt")
        line, = job_observation.temp_space_unstarted_lines(document)
        self.assertIn(f"attempt judgment-1 is not recorded as started and still holds its {self.limit}-byte reservation", line)
        self.assertIn("(its Job was cancelled) was refused: no positive never-started fence", line)
        self.assertIn("NOT released", line)
        self.assertIn("No supported command ends a never-started attempt or releases its reservation; the manager "
                      "repeats this recovery on its next tick and after a restart", line)
        listed = job_viewer.render_list(job_viewer.read_snapshot(document, received_at=0), now=0, wall_now=0)
        self.assertIn(line, listed)
        self.assertLess(listed.index(line), next(index for index, said in enumerate(listed) if said.startswith("Jobs: ")))
        # It succeeds: released, and no longer listed.
        self.settle_refuses = False
        released = self.manager.recover_unstarted_temp_space(self.stage_1, reason="its Job was cancelled")
        self.assertIs(released["reclaimed"], True)
        self.assertEqual(self.ledger.unstarted(self.jobs), [])
        self.assertNotIn("temp_space_unstarted", projection.status(self.jobs, operations, observed_at=fixtures.NOW))

    def test_a_release_that_left_bytes_behind_is_shown_as_held_while_its_ending_is_owed(self):
        """05S review r1. A settled attempt's release row says `reclaimed`
        False: something could not be removed, so admission still counts the
        reservation. With the Authority's gate discharge still owed, the
        listing, the refusal and TEXT STATUS WITH NO JOB LISTED all say it is
        held; none calls the instance idle."""
        import io
        from baton_v12.job_manager import projection
        from tests.job_manager import fixtures
        from tools import job_observation, stack
        self.runtime["judgment-1"] = ("not-started", False)
        settle = self.manager.settle_unstarted_attempt

        def half(stage):
            settle(stage)
            raise self.refusal("refused", "precondition", "the authority refused the gate discharge")
        self.manager.settle_unstarted_attempt = half
        self.ledger.unstarted_intended(self.jobs, "judgment-1", "its Job was cancelled")
        self.ledger.release(self.jobs, "judgment-1", reclaimed=False, removed=0, retained=8192, why="a mount was in the way",
                            scratch=os.path.join(self.storage, "judgment-1", "scratch"))
        with mock.patch.object(self.manager, "_temp_space_settled", lambda _attempt: None), self.assertRaises(self.refusal) as raised:
            self.manager.recover_unstarted_temp_space(self.stage_1, reason="its Job was cancelled")
        self.assertIn("so the reservation is KEPT", raised.exception.message)
        self.assertNotIn("already released", raised.exception.message)
        self.assertEqual(self.live(), [("judgment-1", self.limit)], "admission counts it")
        listed, = self.ledger.unstarted(self.jobs)
        self.assertEqual((listed["released"], listed["bytes"]), (False, self.limit))
        document = projection.status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW, job_ids=[])
        self.assertEqual((document["jobs"], document["temp_space_unstarted"]), ([], [listed]))
        line, = job_observation.temp_space_unstarted_lines(document)
        self.assertIn(f"still holds its {self.limit}-byte reservation", line)
        self.assertIn("NOT released: the reservation stays held and counted", line)

        def text(document):
            out = io.StringIO()
            stack._print_job_outcomes({"state": "fresh", "canonical": True, "document": document}, out)
            return out.getvalue().splitlines()
        shown = text(document)
        self.assertIn("  " + line, shown)
        self.assertTrue(any("8192 bytes" in one for one in shown), shown)
        self.assertIn("  No Jobs observed; not idle: the temp space listed above is not settled", shown)
        self.assertFalse(any(one.endswith("; idle") for one in shown))
        # Nothing held and nothing owed: idle is said again, exactly as before.
        bare = {name: held for name, held in document.items() if not name.startswith("temp_space")}
        self.assertIn("  No Jobs observed; idle", text(bare))

    def test_an_ending_not_carried_is_taken_up_again_after_its_reservation_was_released(self):
        """05S. THE ENDING'S OUTCOME IS NOT THE RELEASE. The settlement
        commits (`destroyed`, no runtime) and its discharge of the
        Authority's gate is refused. A settled attempt can have no writer,
        so 05J's own settlement and every worker's sweep release its bytes
        on that evidence -- with the ending still half carried. The exit is
        owed by its intent with no carried row: it is listed (saying the
        reservation IS released and the ending is not complete), entered
        again, and closed only when the fence and the settlement both
        answered."""
        from tools import job_observation
        self.runtime["judgment-1"] = ("not-started", False)
        settle = self.manager.settle_unstarted_attempt

        def half(stage):
            settle(stage)                       # the control store's half commits ...
            raise self.refusal("refused", "precondition", "the authority refused the gate discharge")   # ... the Authority's does not
        self.manager.settle_unstarted_attempt = half
        with self.assertRaises(self.refusal):
            self.manager.recover_unstarted_temp_space(self.stage_1, reason="its Job was cancelled")
        self.assertEqual(self.manager._temp_space_swept(), ["judgment-1"])       # any worker's sweep, on `destroyed`
        self.assertEqual(self.live(), [])
        journal = self.ledger.unstarted_of(self.jobs, "judgment-1")
        self.assertIsNone(journal["carried"])
        self.assertEqual(self.ledger.unstarted_owed(self.jobs), ["judgment-1"])
        listed, = self.ledger.unstarted(self.jobs)
        self.assertEqual((listed["released"], listed["why"]), (True, "the authority refused the gate discharge"))
        line, = job_observation.temp_space_unstarted_lines({"temp_space_unstarted": [listed]})
        self.assertIn("attempt judgment-1 is not recorded as started and its ending is not complete", line)
        self.assertIn("Its reservation is already released (a settled attempt can have no writer)", line)
        self.assertNotIn("NOT released", line)
        self.assertIn("No supported command ends a never-started attempt", line)
        # Refused again, it says the same of the reservation: not KEPT.
        del self.acts[:]
        with self.assertRaises(self.refusal) as raised:
            self.manager.recover_unstarted_temp_space(self.stage_1, reason="its Job was cancelled")
        self.assertEqual(self.acts, [("refence", "judgment-1"), ("settle", "judgment-1")])
        self.assertIn("the attempt's ending is NOT complete; its reservation is already released", raised.exception.message)
        self.assertNotIn("KEPT", raised.exception.message)
        # The Authority answers: carried, no longer owed or listed, and never asked again.
        self.manager.settle_unstarted_attempt = settle
        del self.acts[:]
        self.assertIs(self.manager.recover_unstarted_temp_space(self.stage_1, reason="its Job was cancelled")["reclaimed"], True)
        self.assertEqual(self.acts, [("refence", "judgment-1"), ("settle", "judgment-1")])
        self.assertEqual((self.ledger.unstarted_owed(self.jobs), self.ledger.unstarted(self.jobs)), ([], []))
        self.manager.recover_unstarted_temp_space(self.stage_1, reason="its Job was cancelled")
        self.assertEqual(len(self.acts), 2)
        # A store that cannot take the outcome leaves it owed, and says so.
        import sqlite3
        with self.free(8 * self.limit):
            scratch = self.policy.scratch_of("judgment-2")
            os.makedirs(scratch, 0o700)
            self.manager._temp_space("judgment-2", scratch)
        self.runtime["judgment-2"] = ("not-started", False)
        with mock.patch.object(self.ledger, "unstarted_carried", side_effect=sqlite3.OperationalError("disk is full")), \
                self.assertRaises(self.refusal) as raised:
            self.manager.recover_unstarted_temp_space({"attempt_id": "judgment-2"}, reason="r")
        self.assertIn("could not record that the ending of never-started attempt judgment-2 was carried", raised.exception.message)
        self.assertEqual(self.ledger.unstarted_owed(self.jobs), ["judgment-2"])

    def test_stale_recovery_reenters_the_exit_from_every_cut_and_does_not_swallow_its_refusal(self):
        """05S (review r5 finding 3), THE REAL `_reconcile_stale_runtime`
        (not its source text). 05J entered the exit from `not-started` only
        and swallowed whatever it refused, so a crash inside the exit was
        never resumed and a held reservation was silent. Each state a cut
        leaves re-enters it, and a refusal reaches the settlement that asked."""
        for state, declared, expected in (("not-started", False, ["fence", "settle"]),
                                          ("cancel-requested", True, ["refence", "settle"]),
                                          ("destroyed", True, ["refence", "settle"])):
            with self.subTest(state=state):
                attempt = "judgment-" + state
                with self.free(8 * self.limit):
                    scratch = self.policy.scratch_of(attempt)
                    os.makedirs(scratch, 0o700)
                    self.manager._temp_space(attempt, scratch)
                self.runtime[attempt] = (state, False)
                if declared:
                    self.declared.add(attempt)
                del self.acts[:]
                self.manager._reconcile_stale_runtime({"attempt_id": attempt}, attempt)
                self.assertEqual([one[0] for one in self.acts], expected)
                self.assertIs(self.ledger.released(self.jobs, attempt)["reclaimed"], True)
        # A refusal is raised to the settlement, and the reservation is kept.
        self.runtime["judgment-1"] = ("not-started", False)
        self.fence_refuses = True
        with self.assertRaises(self.refusal) as raised:
            self.manager._reconcile_stale_runtime(self.stage_1, "judgment-1")
        self.assertIn("the reservation is KEPT", raised.exception.message)
        self.assertIn("the Authority refused the fence", raised.exception.message)
        self.assertEqual(self.live(), [("judgment-1", self.limit)])
        self.assertEqual([one["attempt_id"] for one in self.ledger.unstarted(self.jobs)], ["judgment-1"])

    def test_a_prelaunch_settlement_is_a_positive_ending_before_any_start(self):
        from tools import single_worker
        # `finish_prelaunch_unfenced` leaves `not-started` with cleanup complete:
        # a positive ending before any start, which the real `_temp_runtime` reads.
        state = {"execution_runtime": "not-started", "runtime_id": None, "cleanup": "complete"}
        bare = types.SimpleNamespace(control=None)
        with mock.patch.object(single_worker, "attempt_runtime_of", lambda control, attempt: state), \
             mock.patch.object(single_worker, "attempt_start_failure_of", lambda control, attempt: None), \
             mock.patch.object(single_worker, "attempt_preparation_failure_of", lambda control, attempt: None):
            self.assertEqual(single_worker._SingleWorker._temp_runtime(bare, "x"), ("not-started", True))
            state["cleanup"] = "pending"
            self.assertEqual(single_worker._SingleWorker._temp_runtime(bare, "x"), ("not-started", False))
            state.update(cleanup="complete", runtime_id="rt-1")
            self.assertEqual(single_worker._SingleWorker._temp_runtime(bare, "x"), ("not-started", False))


class TheArithmeticIsConservative(LedgerCase):
    """Round-4 findings 1, 2 and 5 over the real walk and the real ledger,
    with the free-space reading SIMULATED."""

    def frees(self, *sizes):
        real = os.statvfs(self.storage)
        answers = [types.SimpleNamespace(f_flag=real.f_flag & ~os.ST_NOEXEC, f_bavail=size // 4096, f_frsize=4096)
                   for size in sizes]
        return mock.patch.object(self.temp_space.os, "statvfs", side_effect=answers + [answers[-1]] * 64)

    def test_free_is_reread_after_measuring_and_a_disagreement_credits_nothing(self):
        a = self.stage("a")["attempt_id"]
        with self.free(4 * self.limit):
            self.reserve("a")
        self.written(a, 3 * MIB)
        used = self.temp_space.attempt_usage(self.storage, a).credited
        live = [(a, self.limit)]
        big = 8 * self.limit
        # Agreeing readings: the measured usage is credited.
        with self.frees(big, big):
            found = self.temp_space.assessment(self.storage, self.limit, worker_temp.COMMAND, live)
        self.assertEqual((found["settled"], found["free"], found["holders"][0]["used"]), (True, big, used))
        # The disk moved once and then held still: measured again, credited.
        with self.frees(big, big - 4096, big - 4096, big - 4096):
            found = self.temp_space.assessment(self.storage, self.limit, worker_temp.COMMAND, live)
        self.assertEqual((found["settled"], found["free"], found["holders"][0]["used"]), (True, big - 4096, used))
        # It keeps moving (a writer growing while it is measured): NOTHING is
        # credited, the smaller reading is used, the full reservation stays.
        with self.frees(big, big - 4096, big - 8192, big - 3 * 4096):
            found = self.temp_space.assessment(self.storage, self.limit, worker_temp.COMMAND, live)
        self.assertIs(found["settled"], False)
        self.assertEqual(found["free"], big - 3 * 4096)
        self.assertEqual(found["holders"], [{"attempt_id": a, "bytes": self.limit, "used": None, "still": self.limit}])
        self.assertEqual(found["reserved"], self.limit)
        self.assertIn("the disk changed while it was measured", found["cause"])

    def test_a_wide_tree_is_measured_with_one_descriptor_per_level(self):
        """513 sibling directories (and 600 below one of them) are a valid
        build. The walk holds the current path's descriptors only, proved
        under a descriptor limit far below the sibling count."""
        import resource
        a = self.stage("a")["attempt_id"]
        with self.free(4 * self.limit):
            self.reserve("a")
        scratch = self.written(a, MIB)
        root = os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run")
        for index in range(513):
            os.mkdir(os.path.join(root, f"d{index:04}"))
        for index in range(600):
            os.mkdir(os.path.join(root, "d0000", f"e{index:04}"))
        with open(os.path.join(root, "d0512", "leaf"), "wb") as written:
            written.write(os.urandom(MIB))
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        opened = len(os.listdir("/proc/self/fd"))
        resource.setrlimit(resource.RLIMIT_NOFILE, (opened + 16, hard))
        try:
            usage = self.temp_space.attempt_usage(self.storage, a)
            whole = self.temp_space.measured(root)
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
        self.assertIsNotNone(usage)
        self.assertGreaterEqual(usage.total, 2 * MIB)
        self.assertGreaterEqual(whole, 2 * MIB)
        self.assertEqual(len(os.listdir("/proc/self/fd")), opened, "every descriptor is closed")

    def deep(self, root, levels, name="n" * 200):
        """A chain `levels` deep under `root`, far past the recursion limit
        and PATH_MAX, made descriptor-relative; answers nothing."""
        current = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for _level in range(levels):
                os.mkdir(name, dir_fd=current)
                below = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=current)
                os.close(current)
                current = below
            leaf = os.open("leaf.o", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=current)
            os.write(leaf, os.urandom(MIB))
            os.close(leaf)
        finally:
            os.close(current)

    def test_a_tree_deeper_than_any_recursion_or_path_is_measured_and_removed_iteratively(self):
        """Round-5 finding 1: 1500 levels of 200-character names (300,000
        characters of path) are measured with one descriptor and removed
        with no recursion."""
        import sys
        a = self.stage("a")["attempt_id"]
        with self.free(4 * self.limit):
            self.reserve("a")
        scratch = self.written(a, MIB)
        root = os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run")
        self.addCleanup(self.temp_space.empty, self.storage, a)
        self.assertGreater(1500, sys.getrecursionlimit())
        self.deep(root, 1500)
        opened = len(os.listdir("/proc/self/fd"))
        usage = self.temp_space.attempt_usage(self.storage, a)
        self.assertIsNotNone(usage)
        self.assertGreaterEqual(usage.total, 2 * MIB + 1500 * 4096)
        self.assertEqual(len(os.listdir("/proc/self/fd")), opened)
        self.assertIsNone(self.temp_space.empty(self.storage, a))
        self.assertFalse(os.path.exists(root))
        self.assertEqual(len(os.listdir("/proc/self/fd")), opened)

    def test_a_directory_moved_under_the_walk_is_uncertain_never_somewhere_else(self):
        """The walk returns through `..` and proves it is where it came
        from: a directory moved while it is walked fails the measurement
        rather than continuing in the wrong place."""
        a = self.stage("a")["attempt_id"]
        with self.free(4 * self.limit):
            self.reserve("a")
        scratch = self.written(a, MIB)
        inner = os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run", "inner")
        os.mkdir(inner)
        aside = os.path.join(self.storage, "aside")
        os.mkdir(aside)
        real_open, moved = os.open, []
        # 07X: the scratch holds other (empty) verifier directories, so the
        # move waits for the walk's return out of `inner` itself.
        walked = os.stat(inner).st_ino

        def opening(path, flags, *more, **named):
            if path == ".." and not moved and os.fstat(named["dir_fd"]).st_ino == walked:
                moved.append(True)
                os.rename(inner, os.path.join(aside, "inner"))
            return real_open(path, flags, *more, **named)

        with mock.patch.object(self.temp_space.os, "open", opening):
            self.assertIsNone(self.temp_space.attempt_usage(self.storage, a))
        self.assertTrue(moved)

    def test_space_that_endings_will_free_is_a_wait_not_a_decision(self):
        """Round-4 finding 5. The disk is short only because attempts still
        occupy it: a live one's used bytes, and an ended one's roots not yet
        reclaimed. Both come back, so the stage WAITS naming them; only a
        storage that could not hold the setting even then needs the owner."""
        from baton_v12.job_manager import read_snapshot, scheduler, temp_space_ledger
        a, b = self.stage("a"), self.stage("b")
        with self.free(4 * self.limit):
            self.reserve("a")
        self.written(a["attempt_id"], 8 * MIB)
        occupied = self.temp_space.attempt_usage(self.storage, a["attempt_id"]).total
        # a ENDED (its allocation is released) and nobody reclaimed it yet.
        scheduler.release(self.jobs, a["attempt_id"], "settled")
        # Round 8: its reservation stays HELD until its removal is committed.
        self.assertEqual(temp_space_ledger.live(self.jobs._connection), [(a["attempt_id"], self.limit)])
        self.assertEqual(temp_space_ledger.ended(self.jobs._connection), [a["attempt_id"]])
        short = self.limit - occupied + 4096          # fits once a's bytes are back
        with self.free(short):
            waiting = scheduler.temp_space_wait(self.jobs, b, self.policy)
            snapshot = scheduler.temp_space_wait(read_snapshot.load(self.jobs, None), b, self.policy)
        self.assertEqual(waiting["state"], "WAITING")
        self.assertEqual(waiting["blockers"], [a["attempt_id"]])
        self.assertEqual(waiting["temp_space"]["reclaimable"], occupied)
        self.assertIn(f"{occupied} bytes of attempt temp space come back", waiting["reason"])
        self.assertEqual(snapshot, waiting)
        # Even with a's bytes back the storage cannot hold it: the owner decides.
        with self.free(self.limit - occupied - 4096):
            decision = scheduler.temp_space_wait(self.jobs, b, self.policy)
        self.assertEqual(decision["state"], "DECISION")
        # Reclaimed and released: it is no longer waited for.
        worker = self.worker()
        self.runtime[a["attempt_id"]] = ("destroyed", False)
        self.assertEqual(worker._temp_space_swept(), [a["attempt_id"]])
        self.assertEqual(temp_space_ledger.ended(self.jobs._connection), [])
        self.assertEqual(temp_space_ledger.live(self.jobs._connection), [])

    def test_a_remedy_is_the_managers_command_verbatim_on_its_own_line_or_none(self):
        """Round-4 finding 6. A command with characters JSON would escape is
        rendered exactly as it would be pasted, as its own command fact; and
        no remedy is said in so many words."""
        from tools import job_observation
        awkward = '/srv/a "b"\\c/distro/baton-v12-stack pool set-temp-space --instance \'/srv/a "b"\\c/instance.json\' --bytes 536870912'
        lines = job_observation.temp_space_remedy_lines([awkward], "Optional remedy")
        self.assertEqual(lines, ["Optional remedy:", job_observation.COMMAND_FACT + awkward])
        self.assertTrue(job_observation.is_command_fact(lines[1]))
        for none in ([], None, [None], ["two\nlines"]):
            self.assertEqual(job_observation.temp_space_remedy_lines(none, "Remedy for the next Run"),
                             ["Remedy for the next Run: none; no supported command changes this"])
        # The scheduler's waits and the failure row carry it apart from prose.
        from baton_v12.job_manager import scheduler
        a, b = self.stage("a"), self.stage("b")
        with self.free(4 * self.limit):
            self.reserve("a")
        self.setting[0] = (self.limit + MIB, worker_temp.COMMAND)
        with self.free(2 * self.limit + 8192):
            waiting = scheduler.temp_space_wait(self.jobs, b, self.policy)
        self.assertEqual(waiting["remedies"], [f"{worker_temp.COMMAND} {self.limit + 8192}"])
        self.assertNotIn(worker_temp.COMMAND, waiting["reason"])
        # An unusable setting: the fix is the refusal's own structured command.
        self.setting[0] = (7, worker_temp.COMMAND)
        with self.free(4 * self.limit):
            decision = scheduler.temp_space_wait(self.jobs, b, self.policy)
        self.assertEqual(decision["fixes"], [f"{worker_temp.COMMAND} {self.temp_space.DEFAULT_BYTES}"])
        self.setting[0] = (7, None)
        with self.free(4 * self.limit):
            bare = scheduler.temp_space_wait(self.jobs, b, self.policy)
        self.assertEqual((bare["fixes"], bare["no_fix"]), ([], "no supported command fixes this"))

    def test_a_reader_with_no_installed_policy_says_the_assessment_is_unavailable(self):
        from baton_v12.job_manager import reading
        bare = types.SimpleNamespace(_observed=types.SimpleNamespace())
        self.assertIsNone(reading._Observing.temp_space.fget(bare))
        bare.temp_space = None
        self.assertIs(reading._Observing.temp_space_unassessed.fget(bare), True)
        bare.temp_space = self.policy
        self.assertIs(reading._Observing.temp_space_unassessed.fget(bare), False)

    def test_every_real_status_reader_without_a_policy_marks_the_assessment_unavailable(self):
        """05S (review r5 finding 6), THROUGH REAL `read_status` CALLS over
        this Job store. A ready stage a free worker could take is read by
        each of the three readers `read_status` can compose: no control store
        (`delegation.Unobserved`), a control store and no observation
        (`reading._ReadOnly`) -- the two BARE readers, neither of which can
        hold an installed policy -- and an observation, with and without one.
        The bare two and the policy-less observation say the assessment is
        unavailable; only the reader that assessed shows the assessed wait."""
        from baton_v12.job_manager import delegation, reading, scheduler
        from baton_v12.worker_manager import ControlStore
        from tests.job_manager.fixtures import NOW, UUID
        from tools import job_observation
        a, b = self.stage("a"), self.stage("b")
        with self.free(4 * self.limit):
            self.reserve("a")
        control = os.path.join(self.storage, "control.sqlite3")
        ControlStore.open(control, incarnation="manager-1", clock=lambda: NOW).close()
        composed = []
        real_status = reading.status

        def status(jobs, operations, **named):
            composed.append(type(operations))
            return real_status(jobs, operations, **named)

        def read(**named):
            with mock.patch.object(reading, "status", status), self.free(self.limit - 4096):
                document = reading.read_status(self.path, authority_uuid=UUID, incarnation="reader", clock=lambda: NOW, **named)
            (job,) = [one for one in document["jobs"] if one["job_id"] == "b"]
            (stage,) = job["stages"]
            return stage

        no_control = read()
        read_only = read(control_store=control)
        # An observation contributes its exchange read (never called: no
        # attempt here ever started) and, when installed, the policy.
        observing = lambda **more: lambda jobs, held: types.SimpleNamespace(observe_exchange=lambda *a, **k: None, **more)
        no_policy = read(control_store=control, observation_factory=observing())
        assessed = read(control_store=control, observation_factory=observing(temp_space=self.policy))
        self.assertEqual(composed, [delegation.Unobserved, reading._ReadOnly, reading._Observing, reading._Observing])
        for stage in (no_control, read_only, no_policy):
            self.assertEqual(stage["state"], "queued")
            self.assertEqual(stage["temp_space_assessment"], "unavailable")
            self.assertIsNone(stage["capacity_wait"], "a free worker could take it: no capacity wait is claimed")
            self.assertNotIn("admission_impossible", stage)
            self.assertIn("Temp space: assessment unavailable to this reader (no installed policy); decided at admission",
                          job_observation._stage_line(stage, NOW)["facts"])
        # The reader that holds the policy assessed it: a's reservation is
        # what b waits for, and nothing is called unavailable.
        self.assertNotIn("temp_space_assessment", assessed)
        self.assertFalse([fact for fact in job_observation._stage_line(assessed, NOW)["facts"] if "assessment unavailable" in fact])
        held = assessed.get("capacity_wait") or assessed["admission_impossible"]
        self.assertEqual(held["temp_space"]["reservations"][0]["attempt_id"], a["attempt_id"])
        self.assertEqual(scheduler.temp_space_wait(self.jobs, b, None), None)

    def test_bytes_linked_from_outside_a_scratch_are_not_reclaimable(self):
        """05S (review r5 finding 6). An ended attempt's scratch holds its own
        bytes and a hard link to a file that also has a name OUTSIDE the
        scratch. Emptying the scratch gives back the first and nothing of the
        second, so only the first is `reclaimable`: a shortage that the linked
        bytes alone would cover is the owner's decision, never a wait for a
        reclamation that frees nothing."""
        from baton_v12.job_manager import scheduler
        a, b = self.stage("a"), self.stage("b")
        with self.free(4 * self.limit):
            self.reserve("a")
        scratch = self.written(a["attempt_id"], 8 * MIB)
        outside = os.path.join(self.storage, a["attempt_id"], "workspace")
        os.makedirs(outside)
        with open(os.path.join(outside, "artifact.bin"), "wb") as written:
            written.write(os.urandom(16 * MIB))
        os.link(os.path.join(outside, "artifact.bin"), os.path.join(scratch, self.temp_space.TEMP_PREFIX + "run", "artifact.bin"))
        usage = self.temp_space.attempt_usage(self.storage, a["attempt_id"])
        self.assertGreaterEqual(usage.shared, 16 * MIB)
        self.assertGreaterEqual(usage.credited, 8 * MIB)
        self.assertEqual(usage.total, usage.credited + usage.shared)
        scheduler.release(self.jobs, a["attempt_id"], "settled")
        found = self.temp_space.assessment(self.storage, self.limit, worker_temp.COMMAND, [], ended=[a["attempt_id"]])
        self.assertEqual(found["reclaimable"], usage.credited)
        # Short by less than the linked bytes: counting them made this a wait.
        with self.free(self.limit - usage.total + 4096):
            decision = scheduler.temp_space_wait(self.jobs, b, self.policy)
        self.assertEqual(decision["state"], "DECISION")
        self.assertEqual(decision["temp_space"]["reclaimable"], usage.credited)
        self.assertIn(f"{usage.credited} bytes of attempt temp space come back", decision["message"])
        # Short by no more than its OWN bytes: those do come back, so it waits.
        with self.free(self.limit - usage.credited + 4096):
            waiting = scheduler.temp_space_wait(self.jobs, b, self.policy)
        self.assertEqual(waiting["state"], "WAITING")
        self.assertEqual(waiting["blockers"], [a["attempt_id"]])
        self.assertEqual(waiting["temp_space"]["reclaimable"], usage.credited)
        # The last outside name gone, the same bytes are the scratch's own.
        os.unlink(os.path.join(outside, "artifact.bin"))
        again = self.temp_space.assessment(self.storage, self.limit, worker_temp.COMMAND, [], ended=[a["attempt_id"]])
        self.assertEqual(again["reclaimable"], usage.total)


class AMovingLinkIsNeverCredited(LedgerCase):
    """05S review r1, C-e. A walk is not a snapshot: the worker's one inside
    link to a file that also has a name OUTSIDE the scratch, moved into a
    directory the walk has not entered yet, is met twice. The file has two
    links; two meetings of one of them are not both. (REAL files, links,
    renames and walk; SIMULATED: when the worker moves it -- at the instant
    the walk meets it, on EVERY walk.)"""

    def setUp(self):
        super().setUp()
        self.a, self.b = self.stage("a")["attempt_id"], self.stage("b")
        with self.free(4 * self.limit):
            self.reserve("a")
        scratch = self.written(self.a, 8 * MIB)
        self.own = self.temp_space.attempt_usage(self.storage, self.a).credited
        self.outside = os.path.join(self.storage, self.a, "workspace")
        os.makedirs(self.outside)
        with open(os.path.join(self.outside, "artifact.bin"), "wb") as written:
            written.write(os.urandom(16 * MIB))
        self.inode = os.stat(os.path.join(self.outside, "artifact.bin")).st_ino
        self.shallow, self.deep = os.path.join(scratch, "artifact.bin"), os.path.join(scratch, "child", "artifact.bin")
        os.mkdir(os.path.dirname(self.deep))

    def moving(self):
        """Every walk meets the link at the top, has it moved into the child
        it has not entered, meets it there again, and has it moved back."""
        real, case = self.temp_space._Tally._add, self
        self.met = []

        def add(tally, found, parent, name):
            real(tally, found, parent, name)
            if found.st_ino == case.inode:
                top = os.path.lexists(case.shallow)
                case.met.append("top" if top else "child")
                os.rename(*((case.shallow, case.deep) if top else (case.deep, case.shallow)))
        return mock.patch.object(self.temp_space._Tally, "_add", add)

    def test_one_outside_link_moved_under_the_walk_is_neither_reclaimable_nor_used_up(self):
        from baton_v12.job_manager import scheduler
        os.link(os.path.join(self.outside, "artifact.bin"), self.shallow)
        time.sleep(0.05)
        with self.moving():
            usage = self.temp_space.attempt_usage(self.storage, self.a)
            self.assertEqual(self.met, ["top", "child"], "the walk met the one inside link twice")
            self.assertLess(usage.credited, self.own + MIB)
            self.assertLess(usage.total, self.own + 17 * MIB, "and the guard counts the file once")
            self.assertGreaterEqual(usage.total, self.own + 16 * MIB)
            self.assertTrue(usage.unsettled)
            # Against a live reservation, and as bytes an ended one gives back.
            # (SIMULATED: the disk's free bytes, held still. Read from the real disk they move whenever anything
            # else on it writes, and a reading that moved credits no usage at all, which is another rule's test.)
            with self.free(4 * self.limit):
                live = self.temp_space.assessment(self.storage, self.limit, worker_temp.COMMAND, [(self.a, self.limit)])
            self.assertLess(live["holders"][0]["used"], self.own + MIB)
            self.assertLess(live["reclaimable"], self.own + MIB)
            self.assertEqual(self.met, ["top", "child"] * 3, "and measuring once more met the same race")
            scheduler.release(self.jobs, self.a, "settled")
            with self.free(self.limit - self.own - 8 * MIB):
                self.assertEqual(scheduler.temp_space_wait(self.jobs, self.b, self.policy)["state"], "DECISION")

    def test_a_directory_holding_the_link_moved_under_the_walk_is_one_name(self):
        """The rename of a PARENT leaves the link's own change time alone; the
        link is still one name in one directory, so it is one link."""
        folder, moved = os.path.join(os.path.dirname(self.shallow), "a-folder"), os.path.join(os.path.dirname(self.deep), "a-folder")
        os.mkdir(folder)
        os.link(os.path.join(self.outside, "artifact.bin"), os.path.join(folder, "artifact.bin"))
        time.sleep(0.05)
        tally = self.temp_space._Tally()
        for place in (folder, moved):
            parent = os.open(place, os.O_RDONLY | os.O_DIRECTORY)
            tally._add(os.stat(os.path.join(place, "artifact.bin")), parent, "artifact.bin")
            os.close(parent)
            if place == folder:
                os.rename(folder, moved)
        self.assertFalse(tally.unsettled)
        self.assertEqual((tally.credited, tally.shared >= 16 * MIB), (0, True))

    def test_two_settled_links_inside_are_the_scratchs_own(self):
        """The honest case keeps its credit: both names inside, at rest."""
        os.link(os.path.join(self.outside, "artifact.bin"), self.shallow)
        os.link(self.shallow, self.deep)
        os.unlink(os.path.join(self.outside, "artifact.bin"))
        found = self.temp_space.assessment(self.storage, self.limit, worker_temp.COMMAND, [], ended=[self.a])
        self.assertGreaterEqual(found["reclaimable"], self.own + 16 * MIB)
        self.assertLess(found["reclaimable"], self.own + 17 * MIB)


class NoNameInTheScratchHidesUsage(LedgerCase):
    """Round-5 finding 2. The scratch is bound writable into the worker, so
    every name in it is the worker's to rename or replace. The manager
    measures the scratch DIRECTORY ITSELF (the one identity the worker
    cannot change), so neither a rename nor a substitution hides a byte --
    the verifier's still-mounted directory included."""

    def setUp(self):
        super().setUp()
        self.a = self.stage("a")["attempt_id"]
        with self.free(4 * self.limit):
            self.reserve("a")
        self.scratch = self.written(self.a, 4 * MIB)
        self.root = os.path.join(self.scratch, self.temp_space.TEMP_PREFIX + "run")
        self.verifier = os.path.join(self.scratch, self.temp_space.VERIFIER_DIRECTORY)
        with open(os.path.join(self.verifier, "probe.o"), "wb") as written:
            written.write(os.urandom(2 * MIB))
        self.honest = self.temp_space.attempt_usage(self.storage, self.a).total
        self.assertGreaterEqual(self.honest, 6 * MIB)

    def near(self):
        found = self.temp_space.attempt_usage(self.storage, self.a)
        self.assertIsNotNone(found)
        self.assertGreaterEqual(found.total, self.honest - 64 * 1024)
        return found.total

    def test_a_renamed_temp_root_is_still_counted(self):
        os.rename(self.root, os.path.join(self.scratch, "not-a-temp-name"))
        self.near()
        os.makedirs(os.path.join(self.scratch, "a", "b"))
        os.rename(os.path.join(self.scratch, "not-a-temp-name"), os.path.join(self.scratch, "a", "b", "c"))
        self.near()

    def test_a_substituted_temp_root_is_still_counted(self):
        os.rename(self.root, os.path.join(self.scratch, ".hidden"))
        os.mkdir(self.root)                                  # an empty directory in its place
        self.near()

    def test_the_verifiers_directory_renamed_or_substituted_is_still_counted(self):
        """The bind at `/scratch-verifier` follows the inode, so a verifier
        keeps writing into a directory whose scratch name has changed."""
        os.rename(self.verifier, os.path.join(self.scratch, "v"))
        os.mkdir(self.verifier)
        with open(os.path.join(self.scratch, "v", "more.o"), "wb") as written:
            written.write(os.urandom(2 * MIB))               # the still-mounted directory grows
        self.assertGreaterEqual(self.near(), self.honest + 2 * MIB - 64 * 1024)

    def test_hidden_usage_past_the_bound_is_judged_and_the_container_stopped(self):
        worker = self.worker()
        self.enterContext(mock.patch.object(self.temp_space, "MIN_BYTES", MIB))
        self.runtime[self.a] = ("running", False)
        self.engine.ids[self.a] = "rt-1"
        self.engine.after_stop = "quiescent"
        os.rename(self.root, os.path.join(self.scratch, "renamed"))
        os.mkdir(self.root)
        with open(os.path.join(self.scratch, "renamed", "grow.o"), "wb") as written:
            written.truncate(self.limit)
            written.seek(0)
            for _block in range(0, self.limit, 8 * MIB):
                written.write(os.urandom(8 * MIB))
        failed = worker._temp_space_judged(self.a)
        self.assertEqual(failed["source"], "manager-measured")
        stopped = worker._temp_space_stopped(self.a)
        self.assertEqual((stopped["recorded"], stopped["accepted"], stopped["confirmed"]), ("quiescent", True, True))
        self.assertEqual(self.engine.stops, [{"runtime_id": "rt-1", "operation_id": f"temp-space:{self.a}"}])

    def test_the_scratch_itself_cannot_be_swapped_for_a_link(self):
        os.rename(self.scratch, self.scratch + ".aside")
        os.symlink(self.scratch + ".aside", self.scratch)
        self.assertIsNone(self.temp_space.attempt_usage(self.storage, self.a))


class UnmeasurableFailsClosedAndEveryAttachedRuntimeIsStopped(LedgerCase):
    """Round-5 findings 1 and 4 (owner 2026-12-16): three consecutive
    unmeasurable measurements are a terminal capacity failure handled like
    an overage, publication is held while the usage is unresolved, and a
    runtime that is attached and not positively stopped is ordered stopped
    whatever its axis says. Engine and control record SIMULATED."""

    def setUp(self):
        super().setUp()
        from tools import single_worker
        self.single_worker = single_worker
        for held in (single_worker._TEMP_SPACE_MEASURED,):
            held.clear()
            self.addCleanup(held.clear)
        self.manager = self.worker()
        self.a = self.stage("a")
        self.attempt = self.a["attempt_id"]
        with self.free(4 * self.limit):
            self.reserve("a")
        self.scratch = self.written(self.attempt, MIB)
        self.hidden = os.path.join(self.scratch, self.temp_space.TEMP_PREFIX + "run", "hidden")
        os.mkdir(self.hidden)
        self.addCleanup(lambda: os.path.isdir(self.hidden) and os.chmod(self.hidden, 0o700))
        self.runtime[self.attempt] = ("running", False)
        self.engine.ids[self.attempt] = "rt-1"

    def test_three_consecutive_unmeasurable_polls_fail_the_attempt_and_stop_it(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import temp_space_ledger
        self.enterContext(mock.patch.object(self.single_worker, "TEMP_SPACE_MEASURE_SECONDS", 0))
        os.chmod(self.hidden, 0)
        if os.access(self.hidden, os.R_OK):
            self.skipTest("this process reads through mode 000 (root); the unreadable entry cannot be simulated")
        self.manager._temp_space_enforced(self.attempt)
        self.assertEqual((self.runtime[self.attempt][0], self.owner.strikes(self.attempt)), ("running", 1))
        self.assertEqual(self.engine.stops, [])
        self.assertIsNone(temp_space_ledger.failure_of(self.jobs, self.attempt))
        # UNRESOLVED HOLDS PUBLICATION, without being terminal (the gate's
        # own read is the second strike) ...
        with self.assertRaisesRegex(ContractRefusal, "could not be measured \\(2 of 3 consecutive.*is held until"):
            self.manager._temp_space_gate(self.attempt, "publishing its successful ending")
        self.assertIsNone(temp_space_ledger.failure_of(self.jobs, self.attempt))
        # ... and a measurement that succeeds closes the run.
        os.chmod(self.hidden, 0o700)
        self.manager._temp_space_gate(self.attempt, "publishing its successful ending")
        self.assertEqual(self.owner.strikes(self.attempt), 0)
        os.chmod(self.hidden, 0)
        self.engine.after_stop = "quiescent"
        for poll in (1, 2):
            self.manager._temp_space_enforced(self.attempt)
            self.assertEqual((self.runtime[self.attempt][0], self.owner.strikes(self.attempt)), ("running", poll))
        # THE THIRD: the terminal row, then the engine stop, like an overage.
        self.manager._temp_space_enforced(self.attempt)
        self.assertEqual(self.runtime[self.attempt][0], "quiescent")
        failed = temp_space_ledger.failure_of(self.jobs, self.attempt)
        self.assertEqual((failed["classification"], failed["source"], failed["fix"]),
                         ("temp-space", "manager-unmeasurable", None))
        self.assertIn("could not measure", failed["detail"])
        self.assertEqual(self.engine.stops, [{"runtime_id": "rt-1", "operation_id": f"temp-space:{self.attempt}"}])
        with self.assertRaisesRegex(ContractRefusal, "terminal temp-space \\(capacity\\) failure.*No supported command changes this"):
            self.manager._temp_space_gate(self.attempt, "publishing its command")
        from tools import job_observation
        self.assertEqual(job_observation.temp_space_remedy_lines([failed["fix"]], "Remedy for the next Run"),
                         ["Remedy for the next Run: none; no supported command changes this"])

    def test_an_attached_runtime_in_any_state_but_stopped_is_ordered_stopped(self):
        """Round-5 finding 4: `cancel-requested` and `stopping` with an
        identity name a container that can still execute."""
        from baton_v12.contracts import ContractRefusal
        self.written(self.attempt, 3 * self.limit // 2)
        self.assertEqual(self.manager._temp_space_judged(self.attempt)["source"], "manager-measured")
        for state in ("cancel-requested", "stopping", "start-requested", "uncertain", "running"):
            with self.subTest(recorded=state):
                del self.engine.stops[:]
                self.engine.after_stop = None
                self.runtime[self.attempt] = (state, False)
                stopped = self.manager._temp_space_stopped(self.attempt)
                self.assertEqual((stopped["recorded"], stopped["asked"], stopped["accepted"], stopped["confirmed"]),
                                 (state, True, True, False))
                self.assertEqual(self.engine.stops, [{"runtime_id": "rt-1", "operation_id": f"temp-space:{self.attempt}"}])
                with self.assertRaisesRegex(ContractRefusal, f"ordered stopped and the engine has not confirmed it \\(recorded {state}\\)"):
                    self.manager._temp_space_gate(self.attempt, "publishing its command")
                self.assertEqual(len(self.engine.stops), 2)
        # Positively stopped: nothing is ordered again.
        del self.engine.stops[:]
        self.runtime[self.attempt] = ("quiescent", False)
        stopped = self.manager._temp_space_stopped(self.attempt)
        self.assertEqual((stopped["recorded"], stopped["asked"], stopped["confirmed"]), ("quiescent", False, True))
        self.assertEqual(self.engine.stops, [])

    def test_the_refusal_never_claims_a_stop_it_did_not_order(self):
        from baton_v12.contracts import ContractRefusal
        self.written(self.attempt, 3 * self.limit // 2)
        self.manager._temp_space_judged(self.attempt)
        # No runtime was ever requested: there is no container, and it says so.
        del self.engine.ids[self.attempt]
        self.runtime[self.attempt] = ("not-started", False)
        with self.assertRaises(ContractRefusal) as raised:
            self.manager._temp_space_gate(self.attempt, "publishing its command")
        self.assertIn("no runtime was ever requested for it (recorded not-started), so there is no container to stop",
                      raised.exception.message)
        # A START WAS REQUESTED AND NO IDENTITY IS RECORDED (round 7): that
        # is not absence. The engine is asked to identify it; while it
        # cannot, the refusal says a container MAY exist and was NOT stopped.
        asked = []
        self.reconcile = asked.append
        for state in ("cancel-requested", "start-requested", "uncertain"):
            self.runtime[self.attempt] = (state, False)
            with self.assertRaises(ContractRefusal) as raised:
                self.manager._temp_space_gate(self.attempt, "publishing its command")
            self.assertIn(f"no runtime identity is recorded for it while its start is {state}, so a container MAY "
                          f"exist and it was NOT stopped", raised.exception.message)
            self.assertNotIn("no container to stop", raised.exception.message)
            self.assertNotIn("ordered stopped", raised.exception.message)
        self.assertEqual((self.engine.stops, asked), ([], [self.attempt] * 3))
        self.reconcile = None
        # The engine cannot be reached: the order did NOT happen, and it says so.
        self.engine.ids[self.attempt] = "rt-1"
        self.runtime[self.attempt] = ("stopping", False)
        self.engine.down = True
        with self.assertRaises(ContractRefusal) as raised:
            self.manager._temp_space_gate(self.attempt, "publishing its command")
        self.assertIn("could NOT be ordered stopped", raised.exception.message)
        self.assertEqual(self.engine.stops, [])

    def test_a_ceased_runtime_owes_one_final_measurement_and_no_more(self):
        """Round 7 (supersedes round 6's "never measured once ceased"): a
        runtime that ceased with no final measurement is measured by the
        serving read, once, and that is journalled; an attempt that has its
        final measurement is never measured again, so no row can appear
        behind an ending that published on it."""
        from baton_v12.job_manager import temp_space_ledger
        self.enterContext(mock.patch.object(self.single_worker, "TEMP_SPACE_MEASURE_SECONDS", 0))
        self.runtime[self.attempt] = ("quiescent", False)
        self.manager._temp_space_enforced(self.attempt)
        final = temp_space_ledger.final_of(self.jobs, self.attempt)
        self.assertEqual((final["outcome"], final["ceased"]), ("within", "the control store records its runtime quiescent"))
        self.written(self.attempt, 3 * self.limit // 2)       # (no writer exists; SIMULATED late bytes)
        self.manager._temp_space_enforced(self.attempt)
        self.assertIsNone(temp_space_ledger.failure_of(self.jobs, self.attempt))
        self.assertEqual(temp_space_ledger.final_of(self.jobs, self.attempt), final)


class Round7Case(LedgerCase):
    """Round 7 harness: one reserved, delivered, running attempt (`rt-1`)
    over a REAL Job store that a test REOPENS to restart the manager. The
    engine and the control record are SIMULATED (`Engine`); the ledger, the
    journal, the marker and the disk are real."""

    def setUp(self):
        patched = mock.patch.object(__import__("baton_v12.worker_manager.temp_space", fromlist=["x"]), "MIN_BYTES", MIB)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()
        from baton_v12.job_manager import temp_space_ledger
        from tools import single_worker
        self.single_worker, self.ledger = single_worker, temp_space_ledger
        single_worker._TEMP_SPACE_MEASURED.clear()
        self.addCleanup(single_worker._TEMP_SPACE_MEASURED.clear)
        self.manager = self.worker()
        self.a = self.stage("a")
        self.attempt = self.a["attempt_id"]
        with self.free(64 * MIB):
            self.reserve("a")
        self.scratch = self.written(self.attempt, MIB // 4)
        self.root = os.path.join(self.scratch, self.temp_space.TEMP_PREFIX + "run")
        self.runtime[self.attempt] = ("running", False)
        self.engine.ids[self.attempt] = "rt-1"

    def restarted(self, state):
        """A RESTARTED MANAGER: the Job store is closed and reopened, the
        owner and the composition are new, and the process's pacing memory
        is gone. Only what is on disk is left. `state` is what the control
        record says of the attempt's runtime."""
        self.jobs.close()
        self.jobs = self.open("jobs-restarted-" + os.urandom(3).hex())
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        self.manager = self.worker()
        self.runtime[self.attempt] = (state, False)
        self.engine.ids[self.attempt] = "rt-1"
        return self.manager

    def unreadable(self):
        hidden = os.path.join(self.root, "hidden")
        os.mkdir(hidden)
        os.chmod(hidden, 0)
        self.addCleanup(lambda: os.path.isdir(hidden) and os.chmod(hidden, 0o700))
        if os.access(hidden, os.R_OK):
            self.skipTest("this process reads through mode 000 (root); the unreadable entry cannot be simulated")
        return hidden

    def refused(self, manager=None, what="publishing its successful ending"):
        from baton_v12.contracts import ContractRefusal
        with self.assertRaises(ContractRefusal) as raised:
            (manager or self.manager)._temp_space_gate(self.attempt, what)
        return raised.exception.message


class EveryEnforcementFactIsDurable(Round7Case):
    """R1 and R3 (review r6 findings 1 and 5): the strike count, a decision
    the store could not take, the stop and the final measurement are
    journalled before they are acted on and read back by a restarted manager;
    nothing is removed, released or let through before the durable last word."""

    def test_the_strike_count_survives_a_restart(self):
        """Finding 5: two unmeasurable reads, a restart, and the NEXT read is
        the third -- the count is the Job store's, not the process's."""
        self.unreadable()
        self.enterContext(mock.patch.object(self.single_worker, "TEMP_SPACE_MEASURE_SECONDS", 0))
        for poll in (1, 2):
            self.manager._temp_space_enforced(self.attempt)
            self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), poll)
        again = self.restarted("running")
        self.assertEqual(self.owner.strikes(self.attempt), 2)
        from tools import job_observation
        self.assertIn("Temp space: UNRESOLVED; 2 of 3 consecutive measurements could not be taken",
                      job_observation.temp_space_enforcement_lines(
                          self.ledger.enforcement_of(self.jobs, self.attempt), False)[0])
        self.engine.after_stop = "quiescent"
        again._temp_space_enforced(self.attempt)
        failed = self.ledger.failure_of(self.jobs, self.attempt)
        self.assertEqual((failed["source"], failed["fix"]), ("manager-unmeasurable", None))
        self.assertEqual(self.engine.stops, [{"runtime_id": "rt-1", "operation_id": f"temp-space:{self.attempt}"}])

    def test_a_final_strike_without_its_row_is_retried_without_another_read(self):
        """The third strike was journalled and the process died before the
        failure row: the restarted manager writes the row from the count."""
        for _strike in range(3):
            self.ledger.strike(self.jobs, self.attempt)
        self.assertEqual(self.ledger.strike(self.jobs, self.attempt), 3, "the final strike is never exceeded")
        self.assertEqual(self.ledger.cleared(self.jobs, self.attempt), 3, "and never cleared")
        again = self.restarted("running")
        with mock.patch.object(self.temp_space, "attempt_usage", side_effect=AssertionError("no read is needed")):
            self.assertIn("terminal temp-space (capacity) failure", self.refused(again, "publishing its command"))
        self.assertEqual(self.ledger.failure_of(self.jobs, self.attempt)["source"], "manager-unmeasurable")

    def test_a_strike_the_store_cannot_take_fails_closed(self):
        import sqlite3
        self.unreadable()
        with mock.patch.object(self.ledger, "strike", side_effect=sqlite3.OperationalError("database or disk is full")), \
                mock.patch.object(self.ledger, "fail", side_effect=sqlite3.OperationalError("database or disk is full")):
            said = self.refused(what="publishing its command")
        self.assertIn("the Job store could not journal that read", said)
        self.assertIn("No supported command changes this", said)
        self.assertEqual(len(self.engine.stops), 1, "an unjournalled count is not a count: the container is stopped")
        self.assertEqual(self.temp_space.pending_of(self.storage, self.attempt)["source"], "manager-unmeasurable")
        # Restarted with a store that works: the kept decision becomes the row.
        self.assertIn("terminal temp-space", self.refused(self.restarted("running"), "publishing its command"))
        self.assertEqual(self.ledger.failure_of(self.jobs, self.attempt)["source"], "manager-unmeasurable")

    def test_a_stopped_unmeasurable_attempt_keeps_its_evidence_until_the_final_strike(self):
        """Finding 1 at the composition: an attempt that stopped with a tree
        the manager cannot read. Every ending settles it (`finally`), every
        sweep and serving read comes back to it, the manager restarts -- and
        not one byte goes before the third strike is journalled."""
        from baton_v12.job_manager import scheduler
        hidden = self.unreadable()
        self.runtime[self.attempt] = ("quiescent", False)
        scheduler.release(self.jobs, self.attempt, "settled")
        self.assertIsNone(self.manager._temp_space_settled(self.attempt))
        self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 1)
        # Its own `finally`, a moment later, reads nothing more and removes nothing.
        self.assertIsNone(self.manager._temp_space_settled(self.attempt))
        self.assertEqual(self.manager._temp_space_swept(), [])
        self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 1)
        self.assertIn("could not be measured (2 of 3", self.refused())       # a gate always reads a stopped attempt
        self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 2)
        self.assertTrue(os.path.isdir(hidden))
        again = self.restarted("quiescent")
        self.assertEqual(self.owner.strikes(self.attempt), 2)
        self.assertFalse(self.owner.concluded(self.attempt))
        self.assertIsNone(again._temp_space_reclaimed(self.attempt))
        self.assertTrue(os.path.isdir(hidden), "replay and restart find the evidence where it was")
        again._temp_space_enforced(self.attempt)        # the serving read retries a stopped attempt
        self.assertEqual(self.ledger.failure_of(self.jobs, self.attempt)["source"], "manager-unmeasurable")
        self.assertTrue(self.owner.concluded(self.attempt))
        self.assertTrue(os.path.isdir(hidden), "the serving read measures; it removes nothing")
        self.assertEqual(again._temp_space_swept(), [self.attempt])
        self.assertFalse(os.path.exists(self.root))

    def test_a_tree_that_becomes_readable_is_measured_where_it_was_left(self):
        """Finding 1's replay: refused once as unmeasurable, then readable.
        The replay measures THE SAME BYTES (over the bound), not an emptied
        scratch, and the attempt ends on the capacity failure."""
        hidden = self.unreadable()
        with open(os.path.join(self.root, "big.o"), "wb") as written:
            written.write(os.urandom(3 * MIB))
        self.runtime[self.attempt] = ("quiescent", False)
        self.assertIn("could not be measured (1 of 3", self.refused())
        self.assertIsNone(self.manager._temp_space_settled(self.attempt))       # the ending's `finally`
        self.assertTrue(os.path.exists(os.path.join(self.root, "big.o")))
        os.chmod(hidden, 0o700)
        again = self.restarted("quiescent")
        self.assertIn("terminal temp-space (capacity) failure", self.refused(again))
        self.assertEqual(self.ledger.failure_of(self.jobs, self.attempt)["source"], "manager-measured")
        final = self.ledger.final_of(self.jobs, self.attempt)
        self.assertEqual(final["outcome"], "over")
        self.assertGreater(final["total"], 3 * MIB)
        self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 0, "the successful measurement closed the run")

    def test_nothing_passes_or_is_removed_before_the_final_measurement_is_journalled(self):
        """R3: a stopped attempt within its bound whose final measurement the
        store cannot take. The gate holds, the bytes stay, and after a
        restart the same gate records it and lets the ending through."""
        import sqlite3
        self.runtime[self.attempt] = ("quiescent", False)
        with mock.patch.object(self.ledger, "finalize", side_effect=sqlite3.OperationalError("database or disk is full")):
            said = self.refused()
            self.assertIn("final temp-space measurement could not be recorded in the Job store", said)
            self.assertIn("No command is needed", said)
            self.assertIsNone(self.manager._temp_space_settled(self.attempt))
            self.assertEqual(self.manager._temp_space_swept(), [])
        self.assertTrue(os.path.isdir(self.root))
        self.assertIsNone(self.ledger.final_of(self.jobs, self.attempt))
        again = self.restarted("quiescent")
        again._temp_space_gate(self.attempt, "publishing its successful ending")
        final = self.ledger.final_of(self.jobs, self.attempt)
        self.assertEqual((final["outcome"], final["bytes"]), ("within", self.limit))
        # Round 8: recorded, but not settled yet: still nothing is removed.
        self.assertIsNone(again._temp_space_settled(self.attempt))
        self.assertTrue(os.path.isdir(self.root))
        from baton_v12.job_manager import scheduler
        scheduler.release(self.jobs, self.attempt, "settled")
        self.assertIs(again._temp_space_settled(self.attempt), True)
        self.assertFalse(os.path.exists(self.root))

    def test_a_decision_kept_for_the_store_is_retried_for_a_stopped_attempt(self):
        """Finding 5: the decision is pending (a full disk), the container
        has since stopped and the worker's bytes are gone. The serving read
        of the restarted manager writes the row before anything is reclaimed."""
        import sqlite3
        from baton_v12.job_manager import scheduler
        with open(os.path.join(self.root, "big.o"), "wb") as written:
            written.write(os.urandom(3 * MIB))
        with mock.patch.object(self.ledger, "fail", side_effect=sqlite3.OperationalError("database or disk is full")):
            self.assertEqual(self.manager._temp_space_judged(self.attempt)["source"], "manager-measured")
        os.unlink(os.path.join(self.root, "big.o"))
        scheduler.release(self.jobs, self.attempt, "settled")
        again = self.restarted("quiescent")
        self.assertIsNone(self.ledger.failure_of(self.jobs, self.attempt))
        again._temp_space_enforced(self.attempt)
        self.assertEqual(self.ledger.failure_of(self.jobs, self.attempt)["source"], "manager-measured")
        self.assertIsNone(self.temp_space.pending_of(self.storage, self.attempt))
        self.assertEqual(self.ledger.final_of(self.jobs, self.attempt)["outcome"], "within")


class TheStopDependsOnNothingElse(Round7Case):
    """R2 (review r6 findings 3 and 4): measuring and stopping the exact
    container need neither a valid workspace nor a reconciliation that
    succeeds; the engine's own `ordered` and `quiescent` answers are what is
    honoured, and they are kept across reconciliation errors and restarts."""

    def over(self):
        with open(os.path.join(self.root, "big.o"), "wb") as written:
            written.write(os.urandom(3 * MIB))

    def refusing(self, attempt_id):
        from baton_v12.contracts import ContractRefusal
        raise ContractRefusal("integrity", "schema", "execution_runtime cannot go from stopping to running")

    def test_an_order_the_engine_did_not_accept_is_never_called_ordered(self):
        self.over()
        self.engine.accepts = False
        said = self.refused(what="publishing its command")
        self.assertIn("its container could NOT be ordered stopped (the engine did not accept the stop order)", said)
        self.assertNotIn("was ordered stopped", said)
        self.assertEqual(self.ledger.stop_of(self.jobs, self.attempt),
                         {"intended": "rt-1", "accepted": None, "confirmed": None})

    def test_an_accepted_order_stands_across_a_refused_reconciliation_and_a_restart(self):
        self.over()
        self.runtime[self.attempt] = ("stopping", False)
        self.reconcile = self.refusing
        said = self.refused(what="publishing its command")
        self.assertIn("its container was ordered stopped and the engine has not confirmed it (recorded stopping) "
                      "(the control store could not reconcile the stop (execution_runtime cannot go from stopping "
                      "to running))", said)
        self.assertEqual(self.ledger.stop_of(self.jobs, self.attempt),
                         {"intended": "rt-1", "accepted": "rt-1", "confirmed": None})
        # Restarted, with the engine unreachable: the order it accepted is still on record.
        again = self.restarted("stopping")
        self.engine.down = True
        said = self.refused(again, "publishing its command")
        self.assertIn("was ordered stopped and the engine has not confirmed it (recorded stopping) "
                      "(the engine could not be reached", said)
        self.assertNotIn("could NOT be ordered", said)

    def test_the_engines_quiescent_answer_is_cessation_whatever_reconciliation_says(self):
        """The engine stops the container and says so; the control store
        refuses to record it. The stop is confirmed, the final measurement is
        taken and journalled on the ENGINE's proof -- and nothing is removed
        while the control store still shows a possible writer."""
        self.over()
        self.runtime[self.attempt] = ("stopping", False)
        self.reconcile, self.engine.observes = self.refusing, "quiescent"
        said = self.refused(what="publishing its command")
        self.assertIn("its container is confirmed stopped", said)
        self.assertEqual(self.ledger.stop_of(self.jobs, self.attempt)["confirmed"], "rt-1")
        final = self.ledger.final_of(self.jobs, self.attempt)
        self.assertEqual((final["outcome"], final["ceased"]),
                         ("over", "the engine observed runtime rt-1 quiescent after its stop"))
        self.assertTrue(os.path.exists(os.path.join(self.root, "big.o")))
        self.assertEqual(len(self.engine.stops), 1)
        # Replayed after a restart: confirmed from the journal, no second stop.
        again = self.restarted("stopping")
        self.assertIn("its container is confirmed stopped", self.refused(again, "publishing its command"))
        self.assertEqual(self.engine.stops, [])

    def test_a_workspace_that_no_longer_validates_cannot_prevent_the_stop(self):
        from baton_v12.contracts import ContractRefusal
        self.over()
        self.engine.after_stop = "quiescent"
        refusing = mock.Mock(side_effect=ContractRefusal("integrity", "path", "the workspace is not this attempt's"))
        with mock.patch.object(self.single_worker.workspaces, "assignment_workspace", refusing):
            self.manager._temp_space_enforced(self.attempt)
        self.assertEqual(self.engine.stops, [{"runtime_id": "rt-1", "operation_id": f"temp-space:{self.attempt}"}])
        refusing.assert_not_called()
        self.assertEqual(self.runtime[self.attempt][0], "quiescent")

    def test_an_uncertain_start_is_identified_and_stopped(self):
        """Finding 4: a start was requested and no identity is recorded. The
        engine is asked to identify the runtime (SIMULATED reconciliation
        attaching `rt-7`), and it is stopped."""
        self.over()
        del self.engine.ids[self.attempt]
        self.runtime[self.attempt] = ("start-requested", False)
        self.reconcile = lambda attempt_id: self.engine.ids.__setitem__(attempt_id, "rt-7")
        self.engine.after_stop = "quiescent"
        self.assertIn("its container is confirmed stopped", self.refused(what="starting or restarting its runtime"))
        self.assertEqual(self.engine.stops, [{"runtime_id": "rt-7", "operation_id": f"temp-space:{self.attempt}"}])


class TheScratchIsEmptiedAtSettlement(Round7Case):
    """Owner ruling 2026-12-16 (round 7b), replacing round 7's "the scratch is
    not emptied": WHEN AN ATTEMPT SETTLES, BATON EMPTIES ITS WHOLE SCRATCH.
    The order is the ruling's -- final measurement durable, the attempt
    settled, the scratch emptied, what was removed recorded, the reservation
    released for exactly that -- and an emptying that fails or is interrupted
    leaves its bytes counted and is run again on later ticks and after a
    restart. Nothing that is still there is ever called reclaimed."""

    def left_by_the_worker(self):
        """Content under names of the worker's own choosing: its temp root
        renamed, the verifier directory's content, a loose file, and a link
        to a file OUTSIDE the scratch (which must survive, with its bytes)."""
        self.renamed = os.path.join(self.scratch, "kept-by-the-worker")
        os.rename(self.root, self.renamed)
        with open(os.path.join(self.scratch, self.temp_space.VERIFIER_DIRECTORY, "v.o"), "wb") as written:
            written.write(os.urandom(MIB // 8))
        with open(os.path.join(self.scratch, "loose.o"), "wb") as written:
            written.write(os.urandom(MIB // 16))
        self.outside = os.path.join(self.storage, "outside-the-scratch.txt")
        with open(self.outside, "w") as written:
            written.write("not the attempt's")
        os.symlink(self.outside, os.path.join(self.scratch, "a-link-out"))
        os.symlink(self.storage, os.path.join(self.renamed, "a-link-to-the-storage"))

    def settled(self):
        """THE ATTEMPT SETTLES: its runtime is confirmed stopped and its
        scheduler allocation is released."""
        from baton_v12.job_manager import scheduler
        self.runtime[self.attempt] = ("quiescent", False)
        scheduler.release(self.jobs, self.attempt, "settled")

    def obstacle(self, stuck="stuck.o"):
        """SIMULATED: one entry this manager may not unlink (another
        identity's, an immutable file). Every other removal is real."""
        real = os.unlink

        def unlink(path, *more, **named):
            if os.path.basename(path) == stuck:
                raise PermissionError(1, "Operation not permitted", path)
            return real(path, *more, **named)
        return mock.patch.object(self.temp_space.os, "unlink", unlink)

    def test_the_whole_scratch_is_emptied_once_the_attempt_has_settled_in_the_rulings_order(self):
        self.left_by_the_worker()
        # STOPPED BUT NOT SETTLED (its allocation is still held): round 8,
        # NOTHING goes -- not even the manager's own named roots -- and
        # nothing is released.
        before = sorted(os.listdir(self.scratch))
        self.runtime[self.attempt] = ("quiescent", False)
        self.assertIsNone(self.manager._temp_space_settled(self.attempt))
        self.assertEqual(sorted(os.listdir(self.scratch)), before)
        self.assertTrue(os.path.exists(os.path.join(self.renamed, "object.o")))
        self.assertIsNone(self.owner.released(self.attempt))
        final = self.ledger.final_of(self.jobs, self.attempt)
        self.assertIsNotNone(final)
        # IT SETTLES. The emptying runs with the final measurement already
        # journalled and the release not yet written.
        seen, real = [], self.temp_space.empty

        def emptying(storage, attempt_id):
            seen.append((self.ledger.final_of(self.jobs, attempt_id) is not None,
                         self.owner.released(attempt_id) is None))
            return real(storage, attempt_id)

        self.settled()
        with mock.patch.object(self.temp_space, "empty", emptying):
            self.assertEqual(self.manager._temp_space_swept(), [self.attempt])
        self.assertEqual(seen, [(True, True)], "final measurement -> empty -> record and release")
        self.assertEqual(os.listdir(self.scratch), [], "the scratch directory stays, empty")
        self.assertEqual(self.temp_space.attempt_usage(self.storage, self.attempt).total, 0)
        released = self.owner.released(self.attempt)
        self.assertEqual(released, {"attempt_id": self.attempt, "reclaimed": True, "removed": final["total"],
                                    "retained": 0})
        self.assertEqual(self.ledger.remainders(self.jobs), [])
        # NO LINK WAS FOLLOWED: what the links named is untouched.
        with open(self.outside) as kept:
            self.assertEqual(kept.read(), "not the attempt's")
        self.assertTrue(os.path.isdir(os.path.join(self.storage, self.attempt, "workspace"))
                        or os.path.isdir(os.path.join(self.storage, self.attempt)))
        # Replayed, it is the same record and nothing more is done.
        self.assertEqual(self.manager._temp_space_swept(), [])
        self.assertEqual(self.owner.released(self.attempt), released)

    def test_renamed_content_is_removed_and_counted(self):
        """What the worker moved to another name is content like any other:
        it goes, and its bytes are in `removed` -- which is exactly what the
        final measurement counted."""
        self.left_by_the_worker()
        self.settled()
        before = self.temp_space.attempt_usage(self.storage, self.attempt).total
        self.assertGreaterEqual(before, MIB // 4 + MIB // 8 + MIB // 16)
        self.assertEqual(self.manager._temp_space_swept(), [self.attempt])
        final, released = self.ledger.final_of(self.jobs, self.attempt), self.owner.released(self.attempt)
        self.assertEqual(final["total"], before)
        self.assertEqual((released["reclaimed"], released["removed"], released["retained"]), (True, before, 0))
        self.assertFalse(os.path.lexists(self.renamed))
        self.assertEqual(os.listdir(self.scratch), [])
        enforced = self.ledger.enforcement_of(self.jobs, self.attempt)
        self.assertEqual((enforced["remainder"], enforced["retained"], enforced["removed"]), (False, 0, before))
        from tools import job_observation
        self.assertEqual(job_observation.temp_space_enforcement_lines(enforced, False), [])

    def test_nothing_is_emptied_before_the_final_measurement_is_durable(self):
        """Settled, but its tree cannot be measured yet: every byte stays,
        the reservation stays whole, and nothing is recorded as released."""
        self.left_by_the_worker()
        self.root = self.renamed
        self.unreadable()
        self.settled()
        self.assertEqual(self.manager._temp_space_swept(), [])
        self.assertTrue(os.path.exists(os.path.join(self.renamed, "object.o")))
        self.assertTrue(os.path.exists(os.path.join(self.scratch, "loose.o")))
        self.assertIsNone(self.owner.released(self.attempt))
        self.assertEqual([one[0] for one in self.ledger.unreleased(self.jobs)], [self.attempt])

    def test_a_failed_emptying_stays_counted_and_is_retried_after_a_reopened_store(self):
        from baton_v12.job_manager import read_snapshot, scheduler
        from tools import job_observation
        self.left_by_the_worker()
        with open(os.path.join(self.renamed, "stuck.o"), "wb") as written:
            written.write(os.urandom(MIB // 8))
        self.settled()
        with self.obstacle():
            self.assertEqual(self.manager._temp_space_swept(), [self.attempt])
        final, released = self.ledger.final_of(self.jobs, self.attempt), self.owner.released(self.attempt)
        # WHAT WENT IS COUNTED, WHAT STAYED IS COUNTED, AND NOTHING THAT
        # STAYED IS CALLED RECLAIMED. Its siblings did go.
        self.assertTrue(os.path.exists(os.path.join(self.renamed, "stuck.o")))
        self.assertFalse(os.path.exists(os.path.join(self.renamed, "object.o")))
        self.assertFalse(os.path.exists(os.path.join(self.scratch, "loose.o")))
        kept = self.temp_space.attempt_usage(self.storage, self.attempt).total
        self.assertGreaterEqual(kept, MIB // 8)
        self.assertIs(released["reclaimed"], False)
        self.assertEqual((released["retained"], released["removed"]), (kept, final["total"] - kept))
        self.assertIn("stuck.o", released["why"])
        place = os.path.join(os.path.abspath(self.storage), self.attempt, "scratch")
        self.assertEqual(released["scratch"], place)
        self.assertEqual(self.ledger.remainders(self.jobs), [(self.attempt, kept)])
        self.assertEqual(self.ledger.live(self.jobs._connection), [(self.attempt, self.limit)], "still held")
        for store in (self.jobs, read_snapshot.load(self.jobs)):
            with self.subTest(snapshot=store is not self.jobs):
                enforced = self.ledger.enforcement_of(store, self.attempt)
                self.assertEqual((enforced["remainder"], enforced["retained"]), (True, kept))
                lines = job_observation.temp_space_enforcement_lines(enforced, False)
                self.assertEqual(len(lines), 1)
                # Round 8 (r7 blocker 7): WHERE it is, absolutely, and WHY.
                self.assertIn(f"{kept} bytes remain in this attempt's scratch, {place}, after settlement: "
                              f"emptying it did not finish", lines[0])
                self.assertIn("stuck.o", lines[0])
                self.assertIn("NOT reclaimed: its reservation stays held and counted, and the manager empties "
                              "that directory again", lines[0])
                self.assertIn(f"No Baton command removes what is left; if this persists, remove the contents of "
                              f"{place} by hand", lines[0])
        # A stage that cannot be admitted is told who still holds the space.
        with self.free(self.limit // 2):
            waiting = scheduler.temp_space_wait(self.jobs, self.stage("b"), self.policy)
        self.assertEqual(waiting["temp_space"]["retained"],
                         [{"attempt_id": self.attempt, "bytes": kept, "why": released["why"], "scratch": place}])
        self.assertIn(f"{self.attempt} keeps {kept} bytes in {place} ({released['why']})",
                      waiting.get("reason") or waiting["cause"])
        self.assertIn("their reservations stay held and counted", waiting.get("reason") or waiting["cause"])
        # A LATER TICK, the obstacle still there: it is tried again (the
        # pacing window has passed -- SIMULATED by clearing it), nothing
        # changes, and NO ROW is written for a pass that removed nothing.
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        with self.obstacle():
            self.manager._temp_space_swept()
        self.assertEqual(self.ledger.remainders(self.jobs), [(self.attempt, kept)])
        self.assertEqual(self.ledger._passes(self.jobs, self.attempt), [])
        # THE MANAGER RESTARTS over a reopened store; the obstacle is gone.
        again = self.restarted("quiescent")
        self.assertEqual(self.ledger.remainders(self.jobs), [(self.attempt, kept)], "the remainder is the store's")
        again._temp_space_swept()
        self.assertEqual(os.listdir(self.scratch), [])
        self.assertEqual(self.ledger.remainders(self.jobs), [])
        self.assertEqual(self.ledger._passes(self.jobs, self.attempt),
                         [{"attempt_id": self.attempt, "pass": 1, "removed": kept, "retained": 0, "why": None,
                           "scratch": place}])
        self.assertEqual(self.ledger.live(self.jobs._connection), [], "closed: the hold is gone")
        enforced = self.ledger.enforcement_of(self.jobs, self.attempt)
        self.assertEqual((enforced["remainder"], enforced["retained"], enforced["removed"]),
                         (False, 0, final["total"]))
        self.assertEqual(job_observation.temp_space_enforcement_lines(enforced, False), [])
        self.assertIs(self.owner.released(self.attempt)["reclaimed"], False,
                      "the release row is history, not rewritten")

    def test_an_interrupted_emptying_is_run_again_and_accounted_once(self):
        """The manager dies IN THE MIDDLE of the emptying (SIMULATED: the
        third removal raises out of the process). No release was written, so
        the reservation is still whole; the restarted manager empties what
        is left and records ONE release, for all the bytes that went."""
        self.left_by_the_worker()
        for name in ("a.o", "b.o", "c.o", "d.o"):
            with open(os.path.join(self.renamed, name), "wb") as written:
                written.write(os.urandom(MIB // 16))
        self.settled()

        class Died(BaseException):
            pass

        real, removed = os.unlink, []

        def unlink(path, *more, **named):
            if len(removed) == 2:
                raise Died()
            removed.append(path)
            return real(path, *more, **named)

        with mock.patch.object(self.temp_space.os, "unlink", unlink), self.assertRaises(Died):
            self.manager._temp_space_swept()
        self.assertIsNone(self.owner.released(self.attempt), "nothing was recorded as released")
        self.assertEqual([one[0] for one in self.ledger.unreleased(self.jobs)], [self.attempt])
        left = self.temp_space.attempt_usage(self.storage, self.attempt).total
        final = self.ledger.final_of(self.jobs, self.attempt)
        self.assertTrue(0 < left < final["total"], (left, final))
        again = self.restarted("quiescent")
        self.assertEqual(again._temp_space_swept(), [self.attempt])
        self.assertEqual(os.listdir(self.scratch), [])
        self.assertEqual(self.owner.released(self.attempt),
                         {"attempt_id": self.attempt, "reclaimed": True, "removed": final["total"], "retained": 0})

    def test_no_mount_is_crossed(self):
        """A filesystem mounted under the scratch (SIMULATED in this
        manager's mount table), or a mount table that cannot be read: nothing
        is removed at all, every byte stays counted, and it is said why. A
        directory on ANOTHER DEVICE met during the walk (SIMULATED) is
        neither entered nor removed while everything beside it goes."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import workspaces
        self.left_by_the_worker()
        self.settled()
        before = self.temp_space.attempt_usage(self.storage, self.attempt).total
        real = workspaces.mount_table
        unreadable = mock.Mock(side_effect=ContractRefusal("integrity", "path", "this build cannot read mountinfo"))
        with mock.patch.object(workspaces, "mount_table", unreadable):
            self.assertIn("could not read its mount table", self.temp_space.empty(self.storage, self.attempt))
        mounted = lambda **named: real(**named) + [(os.path.realpath(self.renamed), "ext4")]    # noqa: E731
        with mock.patch.object(workspaces, "mount_table", mounted):
            self.assertEqual(self.manager._temp_space_swept(), [self.attempt])
        released = self.owner.released(self.attempt)
        self.assertEqual((released["reclaimed"], released["removed"], released["retained"]), (False, 0, before))
        self.assertIn(f"a filesystem is mounted at {os.path.realpath(self.renamed)}", released["why"])
        self.assertTrue(os.path.exists(os.path.join(self.scratch, "loose.o")), "nothing was removed at all")
        # The walk's own barrier: the scratch's device is SIMULATED to differ
        # from its directories', as a mount missing from the table would.
        # (Round 9: the scratch is now pinned component by component, each
        # proved on the storage's device first; the device that differs here
        # is the one `empty` reads off the scratch it was handed.)
        real_fstat, asked, pinned, real_pinned = os.fstat, [], [], self.temp_space._pinned_scratch

        def pin(storage, attempt):
            pinned.append(real_pinned(storage, attempt))
            return pinned[-1]

        def fstat(descriptor):
            found = real_fstat(descriptor)
            if pinned and not asked:
                asked.append(descriptor)
                values = list(found)
                values[2] = found.st_dev + 1
                return os.stat_result(values)
            return found

        with mock.patch.object(self.temp_space.os, "fstat", fstat), mock.patch.object(self.temp_space, "_pinned_scratch", pin):
            said = self.temp_space.empty(self.storage, self.attempt)
        self.assertIn("on another filesystem", said)
        self.assertTrue(os.path.exists(os.path.join(self.renamed, "object.o")), "not entered")
        self.assertFalse(os.path.exists(os.path.join(self.scratch, "loose.o")), "what is beside it went")
        # The mount gone, a later tick empties it and closes the remainder.
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        self.manager._temp_space_swept()
        self.assertEqual(os.listdir(self.scratch), [])
        self.assertEqual(self.ledger.remainders(self.jobs), [])

    def test_a_tree_deeper_than_any_recursion_or_path_is_emptied_with_one_descriptor(self):
        self.left_by_the_worker()
        self.addCleanup(self.temp_space.empty, self.storage, self.attempt)
        TheArithmeticIsConservative.deep(self, self.renamed, 1500)
        self.assertGreater(1500, sys.getrecursionlimit())
        self.settled()
        opened = len(os.listdir("/proc/self/fd"))
        self.assertEqual(self.manager._temp_space_swept(), [self.attempt])
        self.assertEqual(len(os.listdir("/proc/self/fd")), opened, "every descriptor is closed")
        self.assertEqual(os.listdir(self.scratch), [])
        self.assertIs(self.owner.released(self.attempt)["reclaimed"], True)

    def test_a_directory_the_manager_may_not_enter_does_not_keep_its_siblings(self):
        """One obstacle stays and is counted; the walk goes on past it."""
        self.left_by_the_worker()
        locked = os.path.join(self.scratch, "aaa-locked")
        os.mkdir(locked)
        with open(os.path.join(locked, "kept.o"), "wb") as written:
            written.write(os.urandom(MIB // 16))
        os.chmod(locked, 0o500)
        self.addCleanup(lambda: os.path.isdir(locked) and os.chmod(locked, 0o700))
        if os.access(locked, os.W_OK):
            self.skipTest("this process writes through mode 500 (root); the obstacle cannot be simulated")
        self.settled()
        real = os.chmod

        def chmod(path, mode, *more, **named):          # SIMULATED: it is another identity's
            if os.path.basename(path) == "aaa-locked":
                raise PermissionError(1, "Operation not permitted", path)
            return real(path, mode, *more, **named)

        with mock.patch.object(self.temp_space.os, "chmod", chmod):
            self.assertEqual(self.manager._temp_space_swept(), [self.attempt])
        self.assertEqual(sorted(os.listdir(self.scratch)), ["aaa-locked"])
        released = self.owner.released(self.attempt)
        self.assertIs(released["reclaimed"], False)
        self.assertGreaterEqual(released["retained"], MIB // 16)
        self.assertIn("aaa-locked (this manager may not enter it)", released["why"])

    def test_an_attempt_with_no_allocation_is_emptied_at_its_stop_whatever_its_cleanup_axis_says(self):
        """06L (owner 2026-12-17: cleanup never gates the reservation
        release; this was 05J round 7b's "emptied when its cleanup axis is
        terminal"). A judgment or an analysis has no scheduler allocation.
        Running, it keeps everything; stopped, it is measured, and once that
        final measurement is durable it is emptied and released, though its
        cleanup is still pending (SIMULATED: the runtime record)."""
        worker = self.manager
        with self.free(64 * MIB):
            scratch = self.policy.scratch_of("judgment-1")
            os.makedirs(scratch, 0o700)
            worker._temp_space("judgment-1", scratch)
        os.makedirs(os.path.join(scratch, "kept-by-the-worker"))
        with open(os.path.join(scratch, "kept-by-the-worker", "object.o"), "wb") as written:
            written.write(os.urandom(MIB // 8))
        self.runtime["judgment-1"] = ("running", False)
        self.assertEqual(worker._temp_space_swept(), [])
        self.assertTrue(os.path.exists(os.path.join(scratch, "kept-by-the-worker", "object.o")))
        self.assertIn("judgment-1", [one[0] for one in self.ledger.live(self.jobs._connection)])
        self.runtime["judgment-1"] = ("quiescent", False)
        self.assertEqual(worker._temp_space_swept(), ["judgment-1"])
        self.assertIsNotNone(self.ledger.final_of(self.jobs, "judgment-1"), "its final measurement is taken first")
        self.assertEqual(os.listdir(scratch), [])
        released = self.owner.released("judgment-1")
        self.assertEqual((released["reclaimed"], released["retained"]), (True, 0))
        self.assertEqual(released["removed"], self.ledger.final_of(self.jobs, "judgment-1")["total"])
        self.assertFalse(hasattr(self.single_worker._SingleWorker, "_temp_settled"), "no per-worker cleanup gate is consulted")

    # rc.11 batch C (merge review r1): the owning attempt decides, whichever caller sweeps.
    MIXED_EARLY = ("judgment-mixed", "analysis-" + "a" * 64)
    # A direct integrator (`episodes`: `attempt-`), a managed preparation child
    # (`integration_worker`: `prepare-`), and (merge review r2) an ATTACHED managed
    # child whose start failure was recorded after its runtime attached, its runtime
    # `destroyed` with its cleanup unfinished (`intake` W6636).
    MIXED_KEPT = ("attempt-" + "1" * 64, "prepare-" + "2" * 64, "prepare-" + "5" * 64)
    ATTACHED_FAILED = "prepare-" + "5" * 64

    def _mixed_ledger(self):
        """A judgment, a failure analysis, a direct integrator, a managed
        preparation child and an attached failed-start managed child, none
        holding an allocation: ALL RESERVED (running) BEFORE ANY IS MARKED
        STOPPED, so no reservation's own sweep sees another stopped; then each
        stopped with its bytes written and its cleanup still pending
        (SIMULATED: the runtime record, `Engine.state`)."""
        scratches = {}
        for attempt in self.MIXED_EARLY + self.MIXED_KEPT:
            with self.free(64 * MIB):
                scratch = self.policy.scratch_of(attempt)
                os.makedirs(scratch, 0o700)
                self.manager._temp_space(attempt, scratch)
            with open(os.path.join(scratch, "evidence.o"), "wb") as written:
                written.write(os.urandom(MIB // 16))
            scratches[attempt] = scratch
            self.runtime[attempt] = ("running", False)
        for attempt in self.MIXED_EARLY + self.MIXED_KEPT:
            self.runtime[attempt] = ("quiescent", False)
        self.engine.ids[self.ATTACHED_FAILED] = "rt-attached-child"
        self.runtime[self.ATTACHED_FAILED] = ("destroyed", True)       # a recorded start failure: `_temp_runtime`
        self.engine.cleanups[self.ATTACHED_FAILED] = "pending"
        for attempt in self.MIXED_EARLY + self.MIXED_KEPT:
            self.assertEqual(self.engine.state(None, attempt)["cleanup"], "pending")
        return scratches

    def _only_judgment_and_analysis_released(self, sweeper):
        scratches = self._mixed_ledger()
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        live = [one[0] for one in self.ledger.live(self.jobs._connection)]
        for attempt in self.MIXED_EARLY + self.MIXED_KEPT:
            self.assertIn(attempt, live, f"{attempt} is live immediately before the sweep under test")
            self.assertIsNone(self.owner.released(attempt), attempt)
        late = "attempt-" + "3" * 64
        with self.free(64 * MIB):
            scratch = self.policy.scratch_of(late)
            os.makedirs(scratch, 0o700)
            sweeper._temp_space(late, scratch)          # the pre-reservation sweep of this caller
        for attempt in self.MIXED_EARLY:
            self.assertIsNotNone(self.ledger.final_of(self.jobs, attempt), attempt)
            self.assertIsNotNone(self.owner.released(attempt), f"{attempt} is released before its cleanup")
            self.assertIs(self.owner.released(attempt)["reclaimed"], True, attempt)
            self.assertEqual(os.listdir(scratches[attempt]), [], attempt)
        for attempt in self.MIXED_KEPT:
            self.assertIsNone(self.owner.released(attempt), attempt)
            self.assertTrue(os.path.isfile(os.path.join(scratches[attempt], "evidence.o")), attempt)
            self.assertIn(attempt, [one[0] for one in self.ledger.live(self.jobs._connection)])
        # Once their cleanup is terminal, the same sweep releases them too.
        for attempt in self.MIXED_KEPT:
            self.runtime[attempt] = ("destroyed", attempt == self.ATTACHED_FAILED)
            self.engine.cleanups[attempt] = "complete"
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        self.assertEqual(sorted(sweeper._temp_space_swept()), sorted(self.MIXED_KEPT))

    def test_a_stopped_research_attempt_waits_for_its_cleanup(self):
        """rc.11 batch C (merge review r2): a research attempt (no allocation,
        no judgment or analysis) is measured at its stop and keeps every byte
        while its cleanup is pending; it is released once that is terminal."""
        attempt = "attempt-" + "4" * 64
        with self.free(64 * MIB):
            scratch = self.policy.scratch_of(attempt)
            os.makedirs(scratch, 0o700)
            self.manager._temp_space(attempt, scratch)
        with open(os.path.join(scratch, "evidence.o"), "wb") as written:
            written.write(os.urandom(MIB // 16))
        self.runtime[attempt] = ("quiescent", False)
        self.assertEqual(self.manager._temp_space_swept(), [])
        self.assertIsNotNone(self.ledger.final_of(self.jobs, attempt), "its final measurement is taken")
        self.assertTrue(os.path.isfile(os.path.join(scratch, "evidence.o")), "every byte stays")
        self.assertIsNone(self.owner.released(attempt))
        self.engine.cleanups[attempt] = "complete"
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        self.assertEqual(self.manager._temp_space_swept(), [attempt])
        self.assertEqual(os.listdir(scratch), [])

    def test_the_ordinary_workers_sweep_releases_only_a_stopped_judgment_and_analysis_before_cleanup(self):
        self._only_judgment_and_analysis_released(self.manager)

    def test_the_integration_ports_sweep_releases_only_a_stopped_judgment_and_analysis_before_cleanup(self):
        """05R's `TempSpaceEnforcement` (the direct integration port's
        composition, `integration_worker._temp_enforcement`) over the same
        Job store: the same owning-attempt rule, not the port's."""
        enforced = self.single_worker.TempSpaceEnforcement(None, self.storage, lambda: self.owner, lambda _attempt: self.engine)
        enforced._temp_runtime = lambda attempt: self.runtime.get(attempt, (None, False))
        self._only_judgment_and_analysis_released(enforced)

    def test_the_serving_tick_empties_without_waiting_for_a_later_reservation(self):
        """`manager.sweep` asks `temp_space_tick` on every tick, after the
        allocations that tick released; the pooled surface asks every worker
        composition; a composition sweeps at most once per pacing window."""
        import inspect
        from baton_v12.job_manager import manager, scheduler
        source = inspect.getsource(manager._sweep)    # 06M: `sweep` is the tick's body under `projection.sweeping`
        self.assertLess(source.index("scheduler.reconcile_allocations(store, held)"), source.index("temp_space_tick()"))
        asked = []
        pooled = types.SimpleNamespace(workers={("g", "w1"): types.SimpleNamespace(temp_space_tick=lambda: asked.append("w1")),
                                                ("g", "w2"): types.SimpleNamespace(),
                                                ("g", "w3"): types.SimpleNamespace(temp_space_tick=lambda: asked.append("w3"))})
        scheduler.PooledManagerOperations.temp_space_tick(pooled)
        self.assertEqual(asked, ["w1", "w3"])
        self.left_by_the_worker()
        self.settled()
        self.assertEqual(self.manager._temp_space_ticked(), [self.attempt])
        self.assertEqual(os.listdir(self.scratch), [])
        with mock.patch.object(self.manager, "_temp_space_swept", side_effect=AssertionError("paced")):
            self.assertEqual(self.manager._temp_space_ticked(), [], "one sweep per pacing window")
        # A sweep that cannot run never fails the tick.
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        from baton_v12.contracts import ContractRefusal
        with mock.patch.object(self.manager, "_temp_space_swept",
                               side_effect=ContractRefusal("integrity", "schema", "a damaged row")):
            self.assertEqual(self.manager._temp_space_ticked(), [])

    def test_a_scratch_measured_empty_is_the_only_thing_called_reclaimed(self):
        self.settled()
        self.assertEqual(self.manager._temp_space_swept(), [self.attempt])
        released = self.owner.released(self.attempt)
        self.assertEqual((released["reclaimed"], released["retained"]), (True, 0))
        self.assertEqual(released["removed"], self.ledger.final_of(self.jobs, self.attempt)["total"])
        self.assertEqual(self.ledger.remainders(self.jobs), [])
        self.assertEqual(os.listdir(self.scratch), [])
        from baton_v12.contracts import ContractRefusal
        with self.assertRaises(ContractRefusal):
            self.ledger.release(self.jobs, "attempt-other", True, 1, 1)


class Round8Case(Round7Case):
    """Round 8 harness (review r7, owner rules W and X): `Round7Case` with
    the settlement helpers of `TheScratchIsEmptiedAtSettlement`, and A STORE
    WHOSE WRITES FAIL (SIMULATED: the named ledger writes raise what SQLite
    raises on a full disk; every read, every other write, the markers and
    the disk are real)."""

    left_by_the_worker = TheScratchIsEmptiedAtSettlement.left_by_the_worker
    settled = TheScratchIsEmptiedAtSettlement.settled
    obstacle = TheScratchIsEmptiedAtSettlement.obstacle

    def setUp(self):
        super().setUp()
        unwritten = getattr(self.single_worker, "_TEMP_SPACE_UNWRITTEN", {})
        unwritten.clear()
        self.addCleanup(unwritten.clear)
        self.place = os.path.join(os.path.abspath(self.storage), self.attempt, "scratch")

    def restarted(self, state):
        getattr(self.single_worker, "_TEMP_SPACE_UNWRITTEN", {}).clear()     # process memory does not survive
        return super().restarted(state)

    def failing(self, *names):
        """SIMULATED: the Job store cannot take these ledger writes."""
        import contextlib
        import sqlite3
        stack = contextlib.ExitStack()
        for name in names:
            stack.enter_context(mock.patch.object(
                self.ledger, name, side_effect=sqlite3.OperationalError("database or disk is full")))
        return stack

    def no_marker(self):
        """SIMULATED: the workspace storage takes no marker either."""
        return mock.patch.object(self.temp_space, "pending_put", lambda *_operands, **_named: False)

    def over(self):
        """The attempt now holds more than its reservation."""
        with open(os.path.join(self.root, "more.o"), "wb") as written:
            written.write(os.urandom(self.limit + MIB))

    def held(self):
        return self.ledger.live(self.jobs._connection)

    def tick(self, manager=None):
        """A LATER TICK (SIMULATED: the pacing window has passed)."""
        self.single_worker._TEMP_SPACE_MEASURED.clear()
        return (manager or self.manager)._temp_space_swept()


class AFailedWriteNeverBecomesSuccess(Round8Case):
    """Rule W (r7 blockers 1 and 2). Every transition is intent, effect,
    durable outcome; a write that fails leaves the prior safe state and is
    retried, and SUCCESS IS A POSITIVE RECORD: a stopped attempt passes only
    on a durable `within`, never on "no failure row was found". What the
    engine answered is kept and recorded later, never reported as a refusal."""

    def test_an_over_verdict_fails_the_attempt_though_its_failure_row_and_marker_were_lost(self):
        """Blocker 1. The final measurement says `over`; neither the failure
        row nor its marker could be written. Round 7b then found "no failure
        row" and a concluded attempt, and let it through."""
        from baton_v12.job_manager import scheduler
        self.over()
        self.runtime[self.attempt] = ("quiescent", False)
        with self.failing("fail"), self.no_marker():
            self.assertIn("terminal temp-space (capacity) failure", self.refused())
            self.assertEqual(self.ledger.final_of(self.jobs, self.attempt)["outcome"], "over")
            self.assertEqual(self.ledger.verdict_of(self.jobs, self.attempt), "over")
            self.assertIsNone(self.ledger.failure_of(self.jobs, self.attempt))
            self.assertIsNone(self.temp_space.pending_of(self.storage, self.attempt))
            # A RESTARTED MANAGER, the store still refusing the row: the
            # verdict alone fails it, at every gate.
            again = self.restarted("quiescent")
            for what in ("publishing its successful ending", "publishing its command",
                         "starting or restarting its runtime"):
                with self.subTest(what=what):
                    self.assertIn("terminal temp-space (capacity) failure", self.refused(again, what))
            # And nothing is removed or released while the failure is not a
            # row, though the attempt has settled.
            scheduler.release(self.jobs, self.attempt, "settled")
            self.assertEqual(self.tick(again), [])
            self.assertTrue(os.path.isfile(os.path.join(self.root, "more.o")))
            self.assertIsNone(self.owner.released(self.attempt))
            self.assertEqual(self.held(), [(self.attempt, self.limit)])
        # THE STORE TAKES WRITES AGAIN (and the process that judged is gone):
        # the next read derives the failure from the verdict and writes it.
        again = self.restarted("quiescent")
        owed = self.ledger.owed_failure(self.jobs, self.attempt)
        self.assertEqual(owed["source"], "manager-measured")
        failed = again._temp_space_judged(self.attempt)
        self.assertEqual(failed, owed)
        self.assertEqual(self.ledger.failure_of(self.jobs, self.attempt), failed)
        self.assertIsNone(self.ledger.owed_failure(self.jobs, self.attempt))
        self.assertIn(f"above its reserved pool temp-space of {self.limit} bytes", failed["detail"])
        self.assertEqual(self.tick(again), [self.attempt])
        self.assertEqual(os.listdir(self.scratch), [])

    def test_a_final_strike_keeps_its_evidence_until_its_failure_is_a_row(self):
        """Blocker 1, the unmeasurable verdict: three strikes are durable,
        the failure row and marker are not. The attempt fails at every gate
        and NOTHING is removed on the strength of the strikes alone."""
        from baton_v12.job_manager import scheduler
        self.unreadable()
        self.enterContext(mock.patch.object(self.single_worker, "TEMP_SPACE_MEASURE_SECONDS", 0))
        self.runtime[self.attempt] = ("quiescent", False)
        with self.failing("fail"), self.no_marker():
            for _poll in range(self.ledger.UNMEASURED_LIMIT):
                said = self.refused()
            self.assertIn("terminal temp-space (capacity) failure", said)
            self.assertEqual(self.ledger.verdict_of(self.jobs, self.attempt), "unmeasurable")
            self.assertIsNone(self.ledger.failure_of(self.jobs, self.attempt))
            again = self.restarted("quiescent")
            scheduler.release(self.jobs, self.attempt, "settled")
            self.assertEqual(self.tick(again), [])
            self.assertTrue(os.path.isdir(self.root), "the evidence stays")
            self.assertIsNone(self.owner.released(self.attempt))
            self.assertIn("terminal temp-space (capacity) failure", self.refused(again))
        again = self.restarted("quiescent")
        self.assertEqual(again._temp_space_judged(self.attempt)["source"], "manager-unmeasurable")
        self.assertEqual(self.ledger.failure_of(self.jobs, self.attempt)["source"], "manager-unmeasurable")

    def test_only_a_durable_within_is_success(self):
        """The positive record, read straight: no verdict holds the gate, a
        durable `within` opens it, and `concluded` alone is not asked."""
        self.runtime[self.attempt] = ("quiescent", False)
        self.assertIsNone(self.ledger.verdict_of(self.jobs, self.attempt))
        with self.failing("finalize"):
            self.assertIn("final temp-space measurement could not be recorded", self.refused())
            self.assertIsNone(self.ledger.verdict_of(self.jobs, self.attempt))
        self.manager._temp_space_gate(self.attempt, "publishing its successful ending")
        self.assertEqual(self.ledger.verdict_of(self.jobs, self.attempt), "within")
        self.assertIs(self.owner.judged(self.attempt), True)
        import inspect
        gate = inspect.getsource(self.single_worker._SingleWorker._temp_space_gate)
        self.assertIn('owner.verdict(attempt_id) != "within"', gate)
        self.assertNotIn("owner.concluded(", gate)

    def test_a_stop_the_engine_accepted_is_never_reported_refused_and_its_record_is_retried(self):
        """Blocker 2. The engine accepted the stop; the journal could not
        take that. Round 7b read the journal back, found nothing, and
        reported the stop as one the engine did not accept."""
        self.over()
        self.manager._temp_space_judged(self.attempt)
        accepted = self.temp_space.STOP_ACCEPTED
        with self.failing("stop_answered"):
            report = self.manager._temp_space_stopped(self.attempt)
            self.assertEqual((report["asked"], report["accepted"], report["confirmed"]), (True, True, False))
            said = self.refused(what="publishing its command")
            self.assertIn("ordered stopped and the engine has not confirmed it", said)
            self.assertNotIn("could NOT be ordered stopped", said)
            self.assertIsNone(self.ledger.stop_of(self.jobs, self.attempt)["accepted"])
            # KEPT where a restarted manager finds it, and read as the answer it is.
            self.assertEqual(self.temp_space.pending_of(self.storage, self.attempt, accepted), {"runtime_id": "rt-1"})
            self.assertEqual(self.owner.stop(self.attempt)["accepted"], "rt-1")
            self.assertIs(self.owner.unrecorded(self.attempt), True)
        # A RESTARTED MANAGER over the reopened store records it on its first read.
        again = self.restarted("running")
        self.assertIsNone(self.ledger.stop_of(self.jobs, self.attempt)["accepted"])
        again._temp_space_enforced(self.attempt)
        self.assertEqual(self.ledger.stop_of(self.jobs, self.attempt)["accepted"], "rt-1")
        self.assertIsNone(self.temp_space.pending_of(self.storage, self.attempt, accepted))
        self.assertIs(self.owner.unrecorded(self.attempt), False)

    def test_an_accepted_stop_is_reported_accepted_even_when_nothing_at_all_could_be_written(self):
        self.over()
        self.manager._temp_space_judged(self.attempt)
        with self.failing("stop_answered", "stop_intended"), self.no_marker():
            report = self.manager._temp_space_stopped(self.attempt)
        self.assertEqual((report["asked"], report["accepted"]), (True, True))
        # Nothing was kept, so the engine is simply asked again (a stop is
        # idempotent) and its answer recorded then.
        self.assertEqual(self.manager._temp_space_stopped(self.attempt)["accepted"], True)
        self.assertEqual(self.ledger.stop_of(self.jobs, self.attempt)["accepted"], "rt-1")
        self.assertEqual(len(self.engine.stops), 2)

    def test_a_quiescent_answer_the_journal_could_not_take_is_measured_on_and_recorded_later(self):
        """The engine observed the exact runtime quiescent; the journal
        could not take it and the control record still says `running`. The
        answer is honoured -- the final measurement is taken on it -- kept,
        and recorded by a later read."""
        self.over()
        self.manager._temp_space_judged(self.attempt)
        self.engine.observes = "quiescent"
        confirmed = self.temp_space.STOP_CONFIRMED
        with self.failing("stop_answered"):
            report = self.manager._temp_space_stopped(self.attempt)
        self.assertEqual((report["accepted"], report["confirmed"]), (True, True))
        self.assertEqual(self.ledger.final_of(self.jobs, self.attempt)["outcome"], "over")
        self.assertIsNone(self.ledger.stop_of(self.jobs, self.attempt)["confirmed"])
        self.assertEqual(self.temp_space.pending_of(self.storage, self.attempt, confirmed), {"runtime_id": "rt-1"})
        self.assertTrue(os.path.isfile(os.path.join(self.root, "more.o")), "nothing is removed on an unrecorded answer")
        again = self.restarted("running")
        again._temp_space_enforced(self.attempt)
        self.assertEqual(self.ledger.stop_of(self.jobs, self.attempt)["confirmed"], "rt-1")
        self.assertIsNone(self.temp_space.pending_of(self.storage, self.attempt, confirmed))

    def test_an_ending_whose_answer_and_measurement_could_not_be_recorded_is_refused(self):
        """The ending's stop was answered `quiescent`; the journal took
        neither that answer nor the final measurement, no marker could be
        written, and the control store could not reconcile (SIMULATED).
        Nothing durable says the writer ceased -- and round 7b's gate then
        asked nothing and let the ending publish. The answer is in hand:
        the ending is held to its durable `within`."""
        from baton_v12.contracts import ContractRefusal

        def unreconciled(_attempt):
            raise ContractRefusal("refused", "precondition", "the control store refused the observation")
        self.reconcile = unreconciled
        with self.failing("stop_answered", "finalize"), self.no_marker():
            with self.assertRaisesRegex(ContractRefusal, "final temp-space measurement could not be recorded"):
                self.manager._temp_space_at_cessation(
                    self.attempt, {"runtime_id": "rt-1"}, {"ordered": True, "state": "quiescent"}, self.engine)
        self.assertIsNone(self.ledger.final_of(self.jobs, self.attempt))
        self.assertTrue(os.path.isdir(self.root))
        # Asked again with the store taking writes: recorded, and it passes.
        self.manager._temp_space_at_cessation(
            self.attempt, {"runtime_id": "rt-1"}, {"ordered": True, "state": "quiescent"}, self.engine)
        self.assertEqual(self.ledger.verdict_of(self.jobs, self.attempt), "within")

    def test_the_ending_s_own_quiescent_stop_is_kept_the_same_way(self):
        """`_temp_space_at_cessation` (the ending's adapter): the engine's
        answer to the ENDING's stop, lost to the journal, is kept too."""
        with self.failing("stop_answered"):
            self.manager._temp_space_at_cessation(
                self.attempt, {"runtime_id": "rt-1"}, {"ordered": True, "state": "quiescent"}, self.engine)
        self.assertEqual(self.ledger.verdict_of(self.jobs, self.attempt), "within")
        self.assertEqual(self.temp_space.pending_of(self.storage, self.attempt, self.temp_space.STOP_CONFIRMED),
                         {"runtime_id": "rt-1"})
        self.assertEqual(self.owner.stop(self.attempt), {"intended": None, "accepted": "rt-1", "confirmed": "rt-1"})
        self.assertEqual(self.ledger.stop_of(self.jobs, self.attempt)["confirmed"], "rt-1")


class NothingLeavesAScratchButThroughTheGuardedSettlement(Round8Case):
    """Rule X (r7 blockers 4, 5, 6 and 7). One removal path, at settlement,
    guarded; bytes are reclaimed and the hold released only after the
    removal succeeded, the directory was read back empty, and that is
    committed -- in that order; and every remainder is listed with its
    absolute manager-derived path and its current reason."""

    def test_before_settlement_nothing_is_removed_and_no_removal_code_runs(self):
        """Blocker 4. Round 7b removed the manager's named roots of a
        stopped, unsettled attempt through a path with no mount guard. Now
        NO removal runs before settlement -- with a filesystem mounted on
        the named root (SIMULATED in the mount table) or without."""
        from baton_v12.worker_manager import workspaces
        self.left_by_the_worker()
        os.makedirs(os.path.join(self.scratch, self.temp_space.TEMP_PREFIX + "again"))
        with open(os.path.join(self.scratch, self.temp_space.TEMP_PREFIX + "again", "x.o"), "wb") as written:
            written.write(os.urandom(MIB // 16))
        before = sorted(os.listdir(self.scratch))
        self.runtime[self.attempt] = ("quiescent", False)
        real, emptied = workspaces.mount_table, []
        mounted = lambda **named: real(**named) + [(os.path.join(os.path.realpath(self.scratch), self.temp_space.TEMP_PREFIX + "again"), "tmpfs")]    # noqa: E731,E501
        for table in (real, mounted):
            with self.subTest(mounted=table is mounted), mock.patch.object(workspaces, "mount_table", table), \
                    mock.patch.object(self.temp_space, "empty", lambda *operands: emptied.append(operands)):
                self.assertIsNone(self.manager._temp_space_settled(self.attempt))
                self.assertEqual(self.tick(), [])
                self.assertEqual(sorted(os.listdir(self.scratch)), before)
                self.assertEqual(emptied, [])
        # AT SETTLEMENT the one guarded path runs, and the mount stops it whole.
        self.settled()
        with mock.patch.object(workspaces, "mount_table", mounted):
            self.assertEqual(self.tick(), [self.attempt])
        self.assertEqual(sorted(os.listdir(self.scratch)), before)
        released = self.owner.released(self.attempt)
        self.assertIs(released["reclaimed"], False)
        self.assertIn("a filesystem is mounted at", released["why"])
        self.assertEqual(self.held(), [(self.attempt, self.limit)])

    def test_the_emptying_is_intent_then_removal_then_its_committed_outcome(self):
        """Rule W on the removal itself: the intent is a Job-store row
        before the first entry goes; a store that cannot take it removes
        nothing; and the release follows the removal."""
        self.left_by_the_worker()
        self.settled()
        before = sorted(os.listdir(self.scratch))
        with self.failing("emptying_intended"):
            self.assertEqual(self.tick(), [])
        self.assertEqual(sorted(os.listdir(self.scratch)), before, "no intent, no removal")
        self.assertIsNone(self.ledger.emptying_of(self.jobs, self.attempt))
        seen, real = [], self.temp_space.empty

        def emptying(storage, attempt_id):
            seen.append((self.ledger.emptying_of(self.jobs, attempt_id), self.owner.released(attempt_id)))
            return real(storage, attempt_id)
        with mock.patch.object(self.temp_space, "empty", emptying):
            self.assertEqual(self.tick(), [self.attempt])
        self.assertEqual(seen, [({"attempt_id": self.attempt, "scratch": self.place}, None)])
        self.assertIs(self.owner.released(self.attempt)["reclaimed"], True)
        self.assertEqual(os.listdir(self.scratch), [])

    def test_an_entry_that_occupies_no_bytes_and_stays_is_not_reclaimed(self):
        """Blocker 5. A zero-length entry the manager could not remove
        measures as zero bytes; round 7b called that reclaimed. The
        directory is read back, and an entry is an entry."""
        from tools import job_observation
        shutil.rmtree(self.root)
        for directory in self.temp_space.VERIFIER_DIRECTORIES:
            shutil.rmtree(os.path.join(self.scratch, directory))
        os.chmod(os.path.join(self.scratch, self.temp_space.DOCUMENT), 0o644)
        os.unlink(os.path.join(self.scratch, self.temp_space.DOCUMENT))
        open(os.path.join(self.scratch, "stuck.o"), "w").close()
        self.assertEqual(self.temp_space.attempt_usage(self.storage, self.attempt).total, 0)
        self.settled()
        with self.obstacle():
            self.assertEqual(self.tick(), [self.attempt])
        released = self.owner.released(self.attempt)
        self.assertEqual((released["reclaimed"], released["retained"], released["scratch"]), (False, 0, self.place))
        self.assertIn("stuck.o", released["why"])
        self.assertEqual(self.ledger.remainders(self.jobs), [(self.attempt, 0)])
        self.assertEqual(self.held(), [(self.attempt, self.limit)], "the hold stays")
        line = job_observation.temp_space_enforcement_lines(self.ledger.enforcement_of(self.jobs, self.attempt), False)[0]
        self.assertIn(f"entries that occupy no bytes remain in this attempt's scratch, {self.place},", line)
        # A later pass that still cannot remove it closes nothing either.
        with self.obstacle():
            self.tick()
        self.assertEqual(self.ledger.remainders(self.jobs), [(self.attempt, 0)])
        # The obstacle goes: removed, READ BACK EMPTY, committed, closed.
        self.tick()
        self.assertEqual(os.listdir(self.scratch), [])
        self.assertEqual(self.ledger.remainders(self.jobs), [])
        self.assertEqual(self.held(), [])
        # And `settle` alone says so: zero bytes with an entry left is not whole.
        open(os.path.join(self.scratch, "stuck.o"), "w").close()
        with self.obstacle():
            settled = self.temp_space.settle(self.storage, self.attempt)
        self.assertEqual((settled["whole"], settled["retained"]), (False, 0))
        with mock.patch.object(self.temp_space, "empty", lambda *_operands: None):    # SIMULATED: a removal that lied
            settled = self.temp_space.settle(self.storage, self.attempt)
        self.assertEqual((settled["whole"], settled["retained"]), (False, 0))
        self.assertIn("1 entry remained after it was emptied, the first stuck.o", settled["why"])

    def test_the_hold_outlives_the_allocation_until_the_removal_is_committed(self):
        """Blocker 6, first half. Admission dropped the reservation when its
        allocation was released, before any reclamation was on record. The
        hold now ends at the committed release, and a release the store
        could not take leaves it -- the next tick records what went."""
        from baton_v12.job_manager import scheduler
        self.left_by_the_worker()
        self.runtime[self.attempt] = ("quiescent", False)
        self.manager._temp_space_settled(self.attempt)
        final = self.ledger.final_of(self.jobs, self.attempt)
        used = self.temp_space.attempt_usage(self.storage, self.attempt).credited
        scheduler.release(self.jobs, self.attempt, "settled")
        self.assertEqual(self.held(), [(self.attempt, self.limit)])
        self.assertEqual(self.ledger.ended(self.jobs._connection), [self.attempt])
        self.assertIs(self.ledger.active(self.jobs, self.attempt), False, "held, but never delivered again")
        # Admission arithmetic still reserves it (less what it provably used).
        with self.free(2 * self.limit - used - 4096):
            self.assertIsNotNone(self.ledger.blocking(self.jobs._connection, self.stage("b")["attempt_id"], self.policy))
        with self.failing("release"):
            self.assertEqual(self.tick(), [], "the removal is not on record")
        self.assertEqual(os.listdir(self.scratch), [], "it did happen")
        self.assertIsNone(self.owner.released(self.attempt))
        self.assertEqual(self.held(), [(self.attempt, self.limit)], "and the hold did not move")
        again = self.restarted("quiescent")
        self.assertEqual(self.tick(again), [self.attempt])
        self.assertEqual(self.owner.released(self.attempt),
                         {"attempt_id": self.attempt, "reclaimed": True, "removed": final["total"], "retained": 0})
        self.assertEqual(self.held(), [])
        with self.free(2 * self.limit - used - 4096):
            self.assertIsNone(self.ledger.blocking(self.jobs._connection, self.stage("b")["attempt_id"], self.policy))

    def test_a_remainder_closes_only_after_its_removal_is_committed(self):
        """Blocker 6, second half. Round 7b wrote `remainder_ended` although
        the pass that removed the bytes had not been recorded."""
        self.left_by_the_worker()
        with open(os.path.join(self.renamed, "stuck.o"), "wb") as written:
            written.write(os.urandom(MIB // 8))
        self.settled()
        with self.obstacle():
            self.assertEqual(self.tick(), [self.attempt])
        kept = self.owner.released(self.attempt)["retained"]
        self.assertGreater(kept, 0)
        # The obstacle is gone, and the store cannot take the pass.
        with self.failing("emptied"):
            self.tick()
        self.assertEqual(os.listdir(self.scratch), [], "removed on the disk")
        self.assertEqual(self.ledger._passes(self.jobs, self.attempt), [])
        self.assertEqual(self.ledger.remainders(self.jobs), [(self.attempt, kept)], "not closed: nothing is on record")
        self.assertIs(self.ledger.closed(self.jobs, self.attempt), False)
        self.assertEqual(self.held(), [(self.attempt, self.limit)])
        # The pass is on record but the closure is not: still open.
        with self.failing("remainder_ended"):
            self.tick()
        self.assertEqual(self.ledger._passes(self.jobs, self.attempt),
                         [{"attempt_id": self.attempt, "pass": 1, "removed": kept, "retained": 0, "why": None,
                           "scratch": self.place}])
        self.assertEqual(self.held(), [(self.attempt, self.limit)])
        # A restarted manager closes it, with no second pass row.
        again = self.restarted("quiescent")
        self.tick(again)
        self.assertEqual(len(self.ledger._passes(self.jobs, self.attempt)), 1)
        self.assertIs(self.ledger.closed(self.jobs, self.attempt), True)
        self.assertEqual((self.ledger.remainders(self.jobs), self.held()), ([], []))

    def remainder_of(self, attempt, state=("destroyed", False)):
        """Leave `attempt` settled with one entry the manager cannot remove."""
        scratch = self.policy.scratch_of(attempt)
        os.makedirs(scratch, 0o700, exist_ok=True)
        with open(os.path.join(scratch, "stuck.o"), "wb") as written:
            written.write(os.urandom(MIB // 16))
        self.runtime[attempt] = state
        return os.path.join(os.path.abspath(self.storage), attempt, "scratch")

    def test_every_remainder_is_listed_with_its_absolute_directory_and_current_reason(self):
        """Blocker 7. The current attempt of a stage, an EARLIER attempt of
        another, and an attempt NO stage owns (a judgment: no allocation)
        each leave a remainder; status lists all three, each with the
        directory to clean and the reason it is still there NOW."""
        from baton_v12.job_manager import projection, read_snapshot, scheduler
        from baton_v12.worker_manager import workspaces
        from tools import job_observation
        b = self.stage("b")["attempt_id"]
        with self.free(64 * MIB):
            self.reserve("b")
            os.makedirs(self.policy.scratch_of("judgment-1"), 0o700)
            self.manager._temp_space("judgment-1", self.policy.scratch_of("judgment-1"))
        places = {self.attempt: self.remainder_of(self.attempt, ("quiescent", False)),
                  b: self.remainder_of(b), "judgment-1": self.remainder_of("judgment-1")}
        for attempt in (self.attempt, b):
            scheduler.release(self.jobs, attempt, "settled")
        with self.obstacle():
            self.assertEqual(sorted(self.tick()), sorted(places))
        listed = {one["attempt_id"]: one for one in self.ledger.remaining(self.jobs)}
        self.assertEqual({attempt: one["scratch"] for attempt, one in listed.items()}, places)
        for one in listed.values():
            self.assertTrue(os.path.isabs(one["scratch"]))
            self.assertIn("stuck.o (PermissionError)", one["why"])
        for store in (self.jobs, read_snapshot.load(self.jobs)):
            with self.subTest(snapshot=store is not self.jobs):
                # SIMULATED status stages: `a` shows its current attempt, `x`
                # is a running stage whose EARLIER attempt was `b`, `y` ended.
                jobs = [{"stages": [
                    {"stage_id": "a/implementation", "attempt_id": self.attempt, "state": "completed", "episodes": [],
                     "temp_space_enforcement": self.ledger.enforcement_of(store, self.attempt)},
                    {"stage_id": "x/implementation", "attempt_id": "attempt-x-2", "state": "active",
                     "episodes": [{"attempt_id": b}, {"attempt_id": "attempt-x-2"}]},
                    {"stage_id": "y/implementation", "attempt_id": "attempt-y", "state": "completed", "episodes": []}]}]
                projection._temp_space_remainders(store, jobs)
                first, second, third = jobs[0]["stages"]
                self.assertNotIn("remainders", first["temp_space_enforcement"])
                self.assertNotIn("temp_space_enforcement", third)
                self.assertEqual([(one["attempt_id"], one["of"], one["scratch"]) for one in
                                  second["temp_space_enforcement"]["remainders"]],
                                 [(b, "earlier", places[b]), ("judgment-1", "other", places["judgment-1"])])
                lines = (job_observation.temp_space_enforcement_lines(first["temp_space_enforcement"], False)
                         + job_observation.temp_space_enforcement_lines(second["temp_space_enforcement"], False))
                self.assertEqual(len(lines), 3)
                for line, (attempt, whose) in zip(lines, ((self.attempt, "this attempt's scratch"),
                                                          (b, f"earlier attempt {b}'s scratch"),
                                                          ("judgment-1", "attempt judgment-1's scratch (not this stage's attempt)"))):
                    self.assertIn(f"remain in {whose}, {places[attempt]}, after settlement", line)
                    self.assertIn("stuck.o (PermissionError)", line)
                    self.assertIn(f"remove the contents of {places[attempt]} by hand", line)
                # With every stage ended, one nobody owns is still shown once.
                ended = [{"stages": [{"stage_id": "y/implementation", "attempt_id": "attempt-y", "state": "completed"}]}]
                projection._temp_space_remainders(store, ended)
                self.assertEqual(sorted(one["attempt_id"] for one in
                                        ended[0]["stages"][0]["temp_space_enforcement"]["remainders"]), sorted(places))
        # The admission that cannot fit names all three, path and reason.
        with self.free(self.limit // 2):
            waiting = scheduler.temp_space_wait(self.jobs, self.stage("b"), self.policy)
        said = waiting.get("reason") or waiting["cause"]
        for attempt, place in places.items():
            self.assertIn(f"{attempt} keeps ", said)
            self.assertIn(f" bytes in {place} (1 entry could not be removed, the first stuck.o (PermissionError))", said)
        self.assertEqual({one["attempt_id"]: one["scratch"] for one in waiting["temp_space"]["retained"]}, places)
        # THE REASON IS THE CURRENT ONE: the entry can be removed now, but a
        # filesystem is mounted there (SIMULATED). The bytes are the same;
        # the reason shown is the new one.
        real = workspaces.mount_table
        mounted = lambda **named: real(**named) + [(os.path.realpath(places[b]), "tmpfs")]    # noqa: E731
        with mock.patch.object(workspaces, "mount_table", mounted), self.obstacle():
            self.tick()
        now = {one["attempt_id"]: one for one in self.ledger.remaining(self.jobs)}
        self.assertIn("a filesystem is mounted at", now[b]["why"])
        self.assertEqual(now[b]["retained"], listed[b]["retained"])
        self.assertIn("stuck.o (PermissionError)", now["judgment-1"]["why"])
        self.assertEqual(len(self.ledger._passes(self.jobs, "judgment-1")), 0, "no row for a pass that changed nothing")


class AFailedStoppedJudgmentReachesTerminalCleanup(Round8Case):
    """R4 (r7 blocker 3). A derived judgment or a failure analysis has no
    scheduler allocation and no orchestrated ending: `poll` dispatches, and
    every dispatch of an attempt that failed on its temp space is refused.
    Round 7b left it there for ever -- cleanup never terminal, scratch never
    emptied, reservation never released. The gate that refuses now SETTLES
    it first, restartably. (SIMULATED: the stopped-runtime settlement
    itself, `settle_ended_attempt(retire_stopped=True)`, and the disk's free
    bytes; the journal, the owner, the gate, the sweep and the emptying are
    real. The real settlement is driven through the real judgment poll in
    `tests.tools.test_stage_execution`.)"""

    JUDGE = "judgment-1"

    def setUp(self):
        super().setUp()
        from baton_v12.contracts import ContractRefusal
        self.refusal = ContractRefusal
        self.judge_scratch = self.policy.scratch_of(self.JUDGE)
        os.makedirs(self.judge_scratch, 0o700)
        with self.free(64 * MIB):
            self.manager._temp_space(self.JUDGE, self.judge_scratch)
        with open(os.path.join(self.judge_scratch, "big.o"), "wb") as written:
            written.write(os.urandom(self.limit + MIB))
        self.occupied = self.temp_space.attempt_usage(self.storage, self.JUDGE).total
        self.ended, self.ending_refuses = [], False
        self.judging(self.manager, "running")

    def judging(self, manager, state):
        """This composition serves a judgment, whose runtime is `state`."""
        manager.judgment_document = b'{"kind":"review"}'
        self.runtime[self.JUDGE] = (state, False)
        self.engine.ids[self.JUDGE] = "rt-j"

        def settle_ended_attempt(*, stage, retire_stopped=False):
            attempt_id = stage["attempt_id"]
            self.ended.append((attempt_id, stage))
            self.assertIs(retire_stopped, True)
            self.assertIsNotNone(self.ledger.settlement_of(self.jobs, attempt_id)["intended"], "intent first")
            if self.ending_refuses:
                raise self.refusal("refused", "precondition", "settlement cannot exclude custody writers")
            self.runtime[attempt_id] = ("destroyed", False)       # cleanup terminal (`Engine.state`)
        manager.settle_ended_attempt = settle_ended_attempt
        return manager

    def dispatched(self, manager=None, attempt=None):
        """What the judgment's `poll` meets at its dispatch (`command`)."""
        attempt = attempt or self.JUDGE
        with self.assertRaises(self.refusal) as raised:
            (manager or self.manager)._temp_space_gate(attempt, "publishing its command", stage={"attempt_id": attempt})
        return raised.exception.message

    def disk(self, base):
        """SIMULATED disk: `base` bytes free, plus what the judgment's
        scratch held once that has been emptied (as a real disk answers)."""
        real = os.statvfs(self.storage)

        def statvfs(_path):
            free = base + (0 if os.listdir(self.judge_scratch) else self.occupied)
            return types.SimpleNamespace(f_flag=real.f_flag & ~os.ST_NOEXEC, f_bavail=free // 4096, f_frsize=4096)
        return mock.patch.object(self.temp_space.os, "statvfs", statvfs)

    def next_admission(self, manager):
        """The next judgment's reservation, on a disk that holds it only
        once the failed one's bytes are back."""
        scratch = self.policy.scratch_of("judgment-2")
        os.makedirs(scratch, 0o700, exist_ok=True)
        with self.disk(self.limit):          # `a` still reserves its own, so `limit` free is not enough
            return manager._temp_space("judgment-2", scratch)

    def test_the_refused_dispatch_settles_it_restartably_and_the_next_admission_fits(self):
        # Ordered stopped, not confirmed yet: nothing is ended on a runtime that may run.
        said = self.dispatched()
        self.assertIn("ordered stopped and the engine has not confirmed it", said)
        self.assertEqual(self.ended, [])
        self.assertEqual(self.ledger.settlement_of(self.jobs, self.JUDGE), {"intended": None, "settled": None})
        with self.assertRaisesRegex(self.refusal, "worker temp space on .* is short"):
            self.next_admission(self.manager)
        # CONFIRMED STOPPED; the ending is refused part-way (SIMULATED: its
        # writer proof refuses). The intent is on record, the temp-space
        # refusal is the one made, and it says what is owed.
        self.engine.after_stop, self.ending_refuses = "quiescent", True
        said = self.dispatched()
        self.assertIn("terminal temp-space (capacity) failure", said)
        self.assertIn("its container is confirmed stopped; its failure settlement did not finish (settlement cannot "
                      "exclude custody writers) and is repeated when this is asked again", said)
        self.assertEqual(self.ended, [(self.JUDGE, {"attempt_id": self.JUDGE})])
        settlement = self.ledger.settlement_of(self.jobs, self.JUDGE)
        self.assertEqual(settlement["intended"]["attempt_id"], self.JUDGE)
        self.assertIsNone(settlement["settled"])
        self.assertEqual(self.ledger.final_of(self.jobs, self.JUDGE)["outcome"], "over")
        # 06L (owner 2026-12-17): CLEANUP NEVER GATES THE RELEASE. Docker has
        # shown it stopped, so its scratch is emptied and its reservation
        # released although its settlement is still owed (and repeated below).
        self.assertEqual(os.listdir(self.judge_scratch), [], "stopped: emptied whatever its settlement")
        self.assertNotIn(self.JUDGE, [attempt for attempt, _bytes in self.held()])
        # A RESTARTED MANAGER, the next poll: it resumes from the journal and
        # the control record, ends the attempt, empties it and releases it.
        again = self.judging(self.restarted("running"), "quiescent")
        self.ending_refuses = False
        said = self.dispatched(again)
        self.assertIn("terminal temp-space (capacity) failure", said)
        self.assertIn("its container is confirmed stopped", said)
        self.assertNotIn("did not finish", said)
        self.assertEqual(len(self.ended), 2)
        self.assertEqual(self.ledger.settlement_of(self.jobs, self.JUDGE)["settled"],
                         {"attempt_id": self.JUDGE, "cleanup": "complete"})
        self.assertEqual(os.listdir(self.judge_scratch), [])
        released = self.owner.released(self.JUDGE)
        self.assertEqual((released["reclaimed"], released["retained"]), (True, 0))
        self.assertGreaterEqual(released["removed"], self.limit + MIB)
        self.assertNotIn(self.JUDGE, [attempt for attempt, _bytes in self.held()])
        # THE SUBSEQUENT ADMISSION WORKS.
        self.assertEqual(self.next_admission(again)["bytes"], self.limit)
        # Asked again it still refuses for its cause -- via `poll`'s settled
        # branch too -- and ends nothing twice.
        self.assertIn("terminal temp-space (capacity) failure", self.dispatched(again))
        with self.assertRaisesRegex(self.refusal, "terminal temp-space .capacity. failure, so reading its result"):
            again.temp_space_failure_refused({"attempt_id": self.JUDGE})
        self.assertEqual(len(self.ended), 2)

    def test_an_intent_the_store_cannot_take_ends_nothing(self):
        self.engine.after_stop = "quiescent"
        with self.failing("settlement_intended"):
            said = self.dispatched()
        self.assertIn("did not finish (the Job store could not record its intent, so nothing was ended)", said)
        self.assertEqual(self.ended, [])
        self.dispatched()
        self.assertEqual(len(self.ended), 1)

    def test_an_outcome_the_store_cannot_take_is_recorded_by_the_next_ask(self):
        self.engine.after_stop = "quiescent"
        with self.failing("settlement_recorded"):
            self.assertIn("the Job store could not record its outcome yet", self.dispatched())
        self.assertIsNone(self.ledger.settlement_of(self.jobs, self.JUDGE)["settled"])
        self.assertNotIn("did not finish", self.dispatched())
        self.assertEqual(self.ledger.settlement_of(self.jobs, self.JUDGE)["settled"]["cleanup"], "complete")
        self.assertEqual(len(self.ended), 1, "the ending is not run twice")

    def test_only_a_durably_failed_stopped_attempt_nobody_else_ends_is_settled_here(self):
        """A stage's attempt (it has a scheduler allocation) is its
        orchestrator's; a composition that serves no judgment has its own
        serving loop; a failure that is not a row yet settles nothing."""
        self.engine.after_stop = "quiescent"
        self.over()
        self.assertIn("terminal temp-space (capacity) failure", self.dispatched(attempt=self.attempt))
        self.assertEqual(self.ended, [], "an allocated attempt is never ended by this")
        with self.failing("fail"):
            self.assertIn("terminal temp-space (capacity) failure", self.dispatched())
        self.assertEqual(self.ended, [], "a failure still waiting for the store ends nothing")
        self.manager.judgment_document = None
        self.assertIn("terminal temp-space (capacity) failure", self.dispatched())
        self.assertEqual(self.ended, [])
        self.manager.judgment_document = b"{}"
        self.assertNotIn("did not finish", self.dispatched())
        self.assertEqual([attempt for attempt, _stage in self.ended], [self.JUDGE])

    def test_the_judgment_and_the_analysis_ask_at_dispatch_at_their_ending_and_once_settled(self):
        """Read from the sources: the dispatch gate and the ending's entry
        gate are handed the stage; both polls name the failure once the
        attempt has settled instead of dispatching for ever."""
        import inspect
        from tools import stage_execution
        worker = self.single_worker._SingleWorker
        self.assertIn('self._temp_space_gate(attempt_id, "publishing its command", stage=stage)',
                      inspect.getsource(worker.command))
        self.assertIn("measure=False, stage=stage)", inspect.getsource(worker._ending))
        for poll in (self.single_worker.JudgmentExecution.poll, stage_execution.AnalysisExecution.poll):
            source = inspect.getsource(poll)
            # 06L: both polls dispatch inside the one shared ending, and name
            # the failure of an attempt whose cleanup has ended.
            self.assertIn("operations.temp_space_failure_refused(intent)", source)
            self.assertIn("unphased_ending(", source)
        ending = inspect.getsource(self.single_worker.unphased_ending)
        self.assertIn("operations.dispatch(intent, given_input)", ending)
        # ...and a stopped attempt is settled by its temp-space failure's own
        # journalled settlement before the generic one.
        self.assertLess(ending.index("operations.temp_space_failure_refused(intent)"),
                        ending.index("operations.settle_ended_attempt("))


class AFinalVerdictOutranksAnOpenStrikeRun(Round8Case):
    """Round 9, A1 (rule W; review r8s). A strike run is closed by the first
    measurement that succeeds. When the store could not take that reset and
    then took the `within` verdict, round 8 never retried the reset: the
    gate found the open run and refused "could not be measured" for ever,
    over a durable `within`."""

    def rows(self):
        return self.jobs._connection.execute("SELECT COUNT(*) FROM operations").fetchone()[0]

    def struck(self, times=2):
        for _strike in range(times):
            self.ledger.strike(self.jobs, self.attempt)
        self.runtime[self.attempt] = ("quiescent", False)

    def test_a_durable_within_passes_over_an_open_strike_run_and_the_reset_is_retried(self):
        """SEEDED: the state round 8 left -- two strikes journalled, their
        reset lost, the final `within` committed."""
        self.struck()
        self.ledger.finalize(self.jobs, self.attempt, "within", MIB // 4, self.limit,
                             "SEEDED: the control store records its runtime quiescent")
        self.assertEqual((self.ledger.strikes(self.jobs, self.attempt), self.ledger.verdict_of(self.jobs, self.attempt)),
                         (2, "within"))
        # A reset the store still cannot take does not turn `within` into "unmeasured".
        with self.failing("cleared"):
            self.manager._temp_space_gate(self.attempt, "publishing its successful ending")
            self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 2)
        # THE NEXT GATE CALL retries the reset, without a measurement.
        with mock.patch.object(self.temp_space, "attempt_usage", side_effect=AssertionError("no measurement is needed")):
            self.manager._temp_space_gate(self.attempt, "publishing its successful ending")
        self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 0)
        self.assertEqual(self.ledger.verdict_of(self.jobs, self.attempt), "within")
        self.assertIsNone(self.ledger.failure_of(self.jobs, self.attempt))
        # A SECOND CALL WRITES NOTHING NEW, and a restarted manager passes too.
        rows = self.rows()
        self.manager._temp_space_gate(self.attempt, "publishing its successful ending")
        self.assertEqual(self.rows(), rows)
        again = self.restarted("quiescent")
        again._temp_space_gate(self.attempt, "publishing its successful ending")
        self.assertEqual(self.rows(), rows)

    def test_a_reset_the_store_cannot_take_finalizes_nothing_and_the_next_read_retries(self):
        """The read itself: the measurement succeeded, the reset could not
        be written. The prior state holds (an open run); nothing is
        finalized on that read, and the next one resets and finalizes."""
        self.struck()
        with self.failing("cleared"):
            self.assertIn("could not be measured (2 of 3 consecutive measurements", self.refused())
            self.assertIsNone(self.ledger.final_of(self.jobs, self.attempt))
            self.assertIsNone(self.ledger.verdict_of(self.jobs, self.attempt))
            self.assertIsNone(self.ledger.failure_of(self.jobs, self.attempt))
            self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 2)
        self.manager._temp_space_gate(self.attempt, "publishing its successful ending")
        self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 0)
        self.assertEqual(self.ledger.verdict_of(self.jobs, self.attempt), "within")

    def test_an_overage_read_whose_reset_failed_is_not_failed_on_that_read(self):
        """The same read over the reservation: nothing is failed while the
        reset is unwritten, and the next read fails it with its final row."""
        self.over()
        self.struck()
        with self.failing("cleared"):
            self.assertIn("could not be measured (2 of 3 consecutive measurements", self.refused())
            self.assertIsNone(self.ledger.failure_of(self.jobs, self.attempt))
            self.assertIsNone(self.temp_space.pending_of(self.storage, self.attempt))
            self.assertIsNone(self.ledger.final_of(self.jobs, self.attempt))
        self.assertIn("terminal temp-space (capacity) failure", self.refused())
        self.assertEqual(self.ledger.verdict_of(self.jobs, self.attempt), "over")
        self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 0)


class StatusAssertsNoRefusalItCannotKnow(Round8Case):
    """Round 9, A2 (rule W; review r8s). Status reads only the journal. An
    order the journal shows intended and not accepted may have been accepted
    by the engine -- the answer is kept by the manager until the store takes
    it -- so status says the answer is not recorded, never "not accepted"."""

    UNKNOWN = ("whether the engine accepted the order is not recorded in the Job store yet (an answer the store "
               "could not take is kept by the manager and recorded on its next read)")

    def line(self):
        from tools import job_observation
        lines = job_observation.temp_space_enforcement_lines(self.ledger.enforcement_of(self.jobs, self.attempt), True)
        return next(line for line in lines if "ordered by the manager" in line)

    def test_an_intended_stop_whose_answer_is_not_journalled_is_not_called_unaccepted(self):
        self.over()
        self.manager._temp_space_judged(self.attempt)
        with self.failing("stop_answered"):
            report = self.manager._temp_space_stopped(self.attempt)
            self.assertEqual((report["asked"], report["accepted"], report["confirmed"]), (True, True, False))
            self.assertIsNone(self.ledger.stop_of(self.jobs, self.attempt)["accepted"])
            said = self.line()
        self.assertIn("stop of runtime rt-1 ordered by the manager; " + self.UNKNOWN + "; not confirmed stopped yet", said)
        self.assertNotIn("has not accepted", said)
        # THE STORE TAKES THE KEPT ANSWER: the accepted wording, unchanged.
        self.assertEqual(self.owner.stop(self.attempt)["accepted"], "rt-1")
        self.assertEqual(self.ledger.stop_of(self.jobs, self.attempt)["accepted"], "rt-1")
        said = self.line()
        self.assertIn("stop of runtime rt-1 ordered by the manager; the engine accepted the order; not confirmed stopped yet", said)
        self.assertNotIn("not recorded in the Job store", said)


class NoLinkOnTheWayToAScratchIsFollowed(Round8Case):
    """Round 9, A4 (rule X; review r8s). Round 8 opened
    `<storage>/<attempt>/scratch` by path, no-follow on its LAST component
    only: an attempt home swapped for a link led the emptying, the
    read-back and the measurement into another tree. Every component is now
    pinned no-follow under its parent's descriptor (`_pinned_scratch`)."""

    def swapped(self):
        """`<storage>/<attempt>` becomes a link to a directory, outside the
        workspace storage, that holds `scratch/` with a file in it."""
        elsewhere = os.path.join(disk_roots.disk_backed_under(self), "elsewhere")
        os.makedirs(os.path.join(elsewhere, "scratch"))
        victim = os.path.join(elsewhere, "scratch", "file")
        with open(victim, "wb") as written:
            written.write(os.urandom(MIB // 16))
        home = os.path.join(self.storage, self.attempt)
        os.rename(home, home + ".moved")
        os.symlink(elsewhere, home)
        return victim

    def test_an_attempt_home_that_is_a_link_is_neither_emptied_nor_measured(self):
        victim = self.swapped()
        why = self.temp_space.empty(self.storage, self.attempt)
        self.assertIn("the scratch is not a directory this manager can open", why)
        self.assertTrue(os.path.isfile(victim), "nothing was removed through the link")
        self.assertIsNone(self.temp_space._left(self.storage, self.attempt), "never read back as empty")
        self.assertIsNone(self.temp_space.attempt_usage(self.storage, self.attempt), "the measurement is uncertain")
        settled = self.temp_space.settle(self.storage, self.attempt)
        self.assertEqual((settled["whole"], settled["removed"], settled["retained"]), (False, None, None))
        self.assertIn("the scratch is not a directory this manager can open", settled["why"])
        self.assertTrue(os.path.isfile(victim))
        # THE WHOLE RESERVATION STAYS HELD: the read is a strike, never a
        # measurement of somewhere else, and the settled attempt keeps its hold.
        self.assertIsNone(self.manager._temp_space_judged(self.attempt))
        self.assertEqual(self.ledger.strikes(self.jobs, self.attempt), 1)
        self.settled()
        self.assertEqual(self.tick(), [])
        self.assertEqual(self.held(), [(self.attempt, self.limit)])
        self.assertTrue(os.path.isfile(victim))

    def test_the_scratch_itself_a_link_is_still_refused(self):
        elsewhere = os.path.join(disk_roots.disk_backed_under(self), "elsewhere")
        os.makedirs(elsewhere)
        victim = os.path.join(elsewhere, "file")
        with open(victim, "wb") as written:
            written.write(b"not the attempt's")
        os.rename(self.scratch, self.scratch + ".moved")
        os.symlink(elsewhere, self.scratch)
        self.assertIn("the scratch is not a directory this manager can open", self.temp_space.empty(self.storage, self.attempt))
        self.assertIsNone(self.temp_space.attempt_usage(self.storage, self.attempt))
        self.assertIsNone(self.temp_space._left(self.storage, self.attempt))
        self.assertTrue(os.path.isfile(victim))

    def test_an_ordinary_scratch_is_pinned_and_an_absent_one_is_absent(self):
        descriptor = self.temp_space._pinned_scratch(self.storage, self.attempt)
        try:
            self.assertEqual(os.fstat(descriptor).st_ino, os.stat(self.scratch).st_ino)
        finally:
            os.close(descriptor)
        self.assertIsNone(self.temp_space._pinned_scratch(self.storage, "attempt-never-made"))
        os.makedirs(os.path.join(self.storage, "attempt-no-scratch"))
        self.assertIsNone(self.temp_space._pinned_scratch(self.storage, "attempt-no-scratch"))
        self.assertEqual(self.temp_space.attempt_usage(self.storage, "attempt-no-scratch").total, 0)


class ARemainderIsShownWithoutAnyStage(Round8Case):
    """Round 9, A7 (rule X; review r8s). Round 8 attached every open
    remainder to a stage of the status selection, and showed none when the
    selection had no stage. They are now answered for the document's
    optional top-level `temp_space_remainders` and printed before the Job
    list; with a stage to carry them nothing changes."""

    remainder_of = NothingLeavesAScratchButThroughTheGuardedSettlement.remainder_of

    def left(self):
        os.makedirs(self.policy.scratch_of("judgment-1"), 0o700)
        with self.free(64 * MIB):
            self.manager._temp_space("judgment-1", self.policy.scratch_of("judgment-1"))
        place = self.remainder_of("judgment-1")
        with self.obstacle():
            self.assertEqual(self.tick(), ["judgment-1"])
        return place

    def test_a_selection_with_no_stage_answers_every_open_remainder_and_one_with_stages_none(self):
        from baton_v12.job_manager import documents, projection, read_snapshot
        from tests.job_manager import fixtures
        from tools import job_observation
        place = self.left()
        for store in (self.jobs, read_snapshot.load(self.jobs)):
            with self.subTest(snapshot=store is not self.jobs):
                for jobs in ([], [{"job_id": "job-x", "stages": []}]):
                    unattached = projection._temp_space_remainders(store, jobs)
                    self.assertEqual(unattached, self.ledger.remaining(store))
                    self.assertEqual([(one["attempt_id"], one["scratch"]) for one in unattached], [("judgment-1", place)])
                    self.assertTrue(os.path.isabs(unattached[0]["scratch"]))
                    self.assertIn("stuck.o (PermissionError)", unattached[0]["why"])
                # WITH A STAGE, it is carried there and the top level stays as it was.
                staged = [{"stages": [{"stage_id": "y/implementation", "attempt_id": "attempt-y", "state": "completed"}]}]
                self.assertEqual(projection._temp_space_remainders(store, staged), [])
                self.assertEqual([one["attempt_id"] for one in staged[0]["stages"][0]["temp_space_enforcement"]["remainders"]],
                                 ["judgment-1"])
        # THE DOCUMENT'S CONTRACT names the optional member, as it names `work_archives`.
        unattached = projection._temp_space_remainders(self.jobs, [])
        document = documents.status(schema=documents.STATUS_SCHEMA, observed_at=fixtures.NOW, incarnation="jobs-1",
                                    canonical=True, jobs=[], temp_space_remainders=unattached)
        self.assertEqual(list(document)[-1], "temp_space_remainders")
        lines = job_observation.temp_space_unattached_lines(document)
        self.assertEqual(len(lines), 1)
        self.assertIn(f"remain in attempt judgment-1's scratch (no selected Job), {place}, after settlement", lines[0])
        self.assertIn("stuck.o (PermissionError)", lines[0])
        self.assertIn(f"remove the contents of {place} by hand", lines[0])
        self.assertEqual(job_observation.temp_space_unattached_lines(
            documents.status(schema=documents.STATUS_SCHEMA, observed_at=fixtures.NOW, incarnation="jobs-1",
                             canonical=True, jobs=[])), [])

    def test_the_real_status_of_an_empty_selection_prints_the_remainder_before_the_job_list(self):
        """THE REAL `projection.status` and the REAL list renderer, over a
        selection of zero Jobs. (SIMULATED: the serving side a status asks
        about each stage, `fixtures.FakeOperations`.)"""
        from baton_v12.job_manager import projection
        from tests.job_manager import fixtures
        from tools import job_viewer
        place = self.left()
        operations = fixtures.FakeOperations()
        document = projection.status(self.jobs, operations, observed_at=fixtures.NOW, job_ids=[])
        self.assertEqual(document["jobs"], [])
        self.assertEqual([(one["attempt_id"], one["scratch"]) for one in document["temp_space_remainders"]],
                         [("judgment-1", place)])
        listed = job_viewer.render_list(job_viewer.read_snapshot(document, received_at=0), now=0, wall_now=0)
        said = next(line for line in listed if "judgment-1" in line)
        self.assertIn(f"remain in attempt judgment-1's scratch (no selected Job), {place}, after settlement", said)
        self.assertIn("stuck.o (PermissionError)", said)
        self.assertLess(listed.index(said), next(index for index, line in enumerate(listed) if line.startswith("Jobs: ")))
        # WITH STAGES PRESENT THE OUTPUT IS UNCHANGED: no top-level member,
        # and the list prints no such line.
        whole = projection.status(self.jobs, operations, observed_at=fixtures.NOW)
        self.assertTrue(any(job.get("stages") for job in whole["jobs"]))
        self.assertNotIn("temp_space_remainders", whole)
        carried = [one["attempt_id"] for job in whole["jobs"] for stage in job["stages"]
                   for one in (stage.get("temp_space_enforcement") or {}).get("remainders", ())]
        self.assertIn("judgment-1", carried)
        self.ledger.remainder_ended(self.jobs, "judgment-1", "SIMULATED: cleared by hand and observed empty")
        self.assertNotIn("temp_space_remainders", projection.status(self.jobs, operations, observed_at=fixtures.NOW, job_ids=[]))


class EveryLedgerRefusalSaysWhatToDo(Round7Case):
    """Every integrity refusal of `temp_space_ledger` names a runnable fix,
    or says plainly that none exists inside Baton and what the operator does
    instead. Each one is provoked and its text read; and the module raises
    no integrity refusal any other way (`_broken`)."""

    def said(self, act, *operands, **named):
        from baton_v12.contracts import ContractRefusal
        with self.assertRaises(ContractRefusal) as raised:
            act(*operands, **named)
        self.assertEqual((raised.exception.category, raised.exception.code), ("integrity", "schema"))
        return raised.exception.message

    def test_a_row_this_build_does_not_journal_says_baton_has_no_fix_and_what_to_do(self):
        ledger = self.ledger
        damaged = {"operation_id": "temp-space.x:attempt-1", "result": "[]", "state": "committed"}
        store = types.SimpleNamespace(operation_record=lambda operation_id: damaged)
        for message in (self.said(ledger._held, damaged), self.said(ledger._failure, damaged),
                        self.said(ledger._document, store, "temp-space.final:attempt-1"),
                        self.said(ledger.final_of, store, "attempt-1"),
                        self.said(ledger.stop_of, store, "attempt-1")):
            with self.subTest(message=message[:60]):
                self.assertIn("temp-space.x:attempt-1", message)
                self.assertTrue(message.endswith(ledger.NO_STORE_FIX), message)
        self.assertIn("No Baton command repairs or rewrites a Job-store row", ledger.NO_STORE_FIX)
        self.assertIn("stop this instance's manager, then either run the Baton release that wrote the row or "
                      "restore the instance's Job store from your own backup", ledger.NO_STORE_FIX)

    def test_a_call_the_ledger_cannot_record_says_it_is_a_baton_defect_and_no_command_fixes_it(self):
        ledger = self.ledger
        for message in (self.said(ledger.release, self.jobs, self.attempt, "yes"),
                        self.said(ledger.release, self.jobs, self.attempt, False, -1, 0),
                        self.said(ledger.release, self.jobs, self.attempt, True, 5, 5),
                        self.said(ledger.finalize, self.jobs, self.attempt, "perhaps", 1, 1, "it stopped"),
                        self.said(ledger.finalize, self.jobs, self.attempt, "within", 1, 1, ""),
                        self.said(ledger.failure, self.attempt, "a worker said so", "detail", None),
                        self.said(ledger.fail, self.jobs, self.attempt, "manager-measured", "", None),
                        self.said(ledger.emptied, self.jobs, self.attempt, -1, 0)):
            with self.subTest(message=message[:60]):
                self.assertTrue(message.endswith(ledger.NO_CALLER_FIX), message)
        self.assertIn("No command or setting changes this: it is a defect in the Baton code", ledger.NO_CALLER_FIX)
        self.assertIn("report this message", ledger.NO_CALLER_FIX)
        self.assertIsNone(self.ledger.released(self.jobs, self.attempt), "and nothing was recorded")

    def test_a_snapshot_without_its_reservations_names_the_command_to_run(self):
        from baton_v12.records import Records
        message = self.said(self.ledger.live, Records({}))
        self.assertTrue(message.endswith("Run the same status command again; no other command is needed"), message)

    def test_no_integrity_refusal_is_raised_without_its_fix(self):
        """The whole module, by its syntax: `ContractRefusal("integrity", ...)`
        is constructed in `_broken` alone, and every `_broken(...)` passes one
        of the three fix texts."""
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(self.ledger))
        built, broken = [], []
        for function in [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]:
            for node in ast.walk(function):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", getattr(node.func, "attr", None))
                if name == "ContractRefusal" and node.args and getattr(node.args[0], "value", None) == "integrity":
                    built.append(function.name)
                if name == "_broken":
                    broken.append((function.name, getattr(node.args[1], "id", None)))
        self.assertEqual(built, ["_broken"])
        self.assertGreaterEqual(len(broken), 8)
        for function, remedy in broken:
            with self.subTest(function=function):
                self.assertIn(remedy, ("NO_STORE_FIX", "NO_CALLER_FIX", "READ_AGAIN_FIX"))
