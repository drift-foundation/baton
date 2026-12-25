"""W386447: the owner-run in-place runtime upgrade of a STOPPED instance.

DETERMINISTIC AND OFFLINE, like `test_instance`: a one-folder runtime is stood in for by a directory of files, the
built command's `identity` answer is substituted, and the durable status read is substituted where a case is about
what the upgrade does with its answer. What is proved is the contract: what is replaced, what is kept, what is
refused before any effect, and how an interrupted upgrade is finished.
"""
import contextlib
import io
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

_DISTRIBUTION = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_DISTRIBUTION))
sys.path.insert(1, str(_DISTRIBUTION / "src"))
from tools import instance, runtime_upgrade, stack, stack_command  # noqa: E402


def stage(name, state, *, episode=1, runtime="destroyed"):
    # THE MEMBERS THE DURABLE STAGE DOCUMENT PUBLISHES (`baton.v12.job-status/9`), not a projection of them: there is
    # no top-level live attempt, only the state, the episode/attempt and the recorded runtime's execution axis.
    return {"stage_id": "job-a/" + name, "state": state, "episode": episode, "attempt_id": "attempt-" + name + str(episode),
            "episodes": [{"episode": n, "attempt_id": "attempt-" + name + str(n), "ended_state": None, "ended_at": None}
                         for n in range(1, episode + 1)],
            "runtime": None if runtime is None else {"runtime_id": "runtime-" + name, "execution_runtime": runtime}}


def document(*stages):
    return {"schema": "baton.v12.job-status/9", "canonical": True, "observed_at": "2026-11-26T00:00:00.000Z",
            "jobs": [{"job_id": "job-a", "stages": list(stages)}]}


def quiet(_settings):
    # M386446's shape: implementation held for the owner, review answered, both runtimes destroyed.
    return document(stage("implementation", "awaiting-answer"), stage("review", "answered"),
                    stage("integration", "blocked", episode=0, runtime=None))


def said(command, runtime, distro):
    return {"frozen": True, "build_stamp": {"commit": "c" * 40}, "sha256": "e" * 64, "command": "baton-v12-stack"}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="v12-runtime-upgrade-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = str(self.root / "instance")
        self.places = instance.layout(self.destination)
        self.write_runtime(Path(self.places["distro"]), "old")
        for key in ("stores", "repository", "logs", "state"):
            Path(self.places[key]).mkdir(parents=True, exist_ok=True)
        # THE STORES ARE NOT THE RUNTIME'S: a sentinel stands for every byte the upgrade must not touch.
        self.sentinel = Path(self.places["job_store"])
        self.sentinel.write_bytes(b"the held Job's store")
        self.old = instance.manifest(self.places["distro"])
        document = instance.emit(self.destination, authority_uuid="0" * 31 + "a",
                                 identity={"frozen": True, "build_stamp": {"commit": "a" * 40}},
                                 runtime=self.old, now=1.0)
        instance.publish(self.places["instance"], document)
        self.source = self.root / "built" / "distro"
        self.write_runtime(self.source, "new")
        self.new = instance.manifest(self.source)

    def write_runtime(self, distro, which):
        for name in ("baton-v12-stack", "_internal/lib.so"):
            place = distro / name
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text("bytes of " + which + " " + name)

    def upgrade(self, **operands):
        stream = io.StringIO()
        operands.setdefault("reader", quiet)
        operands.setdefault("identity_of", said)
        code = runtime_upgrade.upgrade(self.places["instance"], str(self.source), stream=stream,
                                       now=lambda: "2026-11-26T00:00:00.000Z", **operands)
        return code, stream.getvalue()

    def refused(self, **operands):
        with self.assertRaises(runtime_upgrade.UpgradeRefusal) as raised:
            self.upgrade(**operands)
        return str(raised.exception)

    def assertUnchanged(self):
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.old["digest"])
        self.assertEqual(instance.read(self.places["instance"])["runtime"]["digest"], self.old["digest"])
        self.assertFalse((Path(self.destination) / runtime_upgrade.INTENT).exists())
        self.assertFalse((Path(self.destination) / runtime_upgrade.HISTORY).exists())
        self.assertEqual([one.name for one in Path(self.destination).iterdir() if one.name.startswith("distro")],
                         ["distro"])
        self.assertEqual(self.sentinel.read_bytes(), b"the held Job's store")

    def retired(self):
        return Path(self.destination) / ("distro.retired-" + self.old["digest"][:16])


class TheRuntimeIsReplacedAndEverythingElseIsKept(Fixture):

    def test_the_new_runtime_is_installed_and_the_old_one_retired(self):
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.new["digest"])
        self.assertEqual(instance.manifest(self.retired())["digest"], self.old["digest"])
        selector = instance.read(self.places["instance"])
        self.assertEqual(selector["runtime"], {"files": self.new["files"], "digest": self.new["digest"]})
        self.assertEqual(selector["identity"]["build_stamp"]["commit"], "c" * 40)
        # The selector's other members, the stores and the configuration places are exactly as they were.
        self.assertEqual({k: v for k, v in selector.items() if k not in ("identity", "runtime")},
                         {k: v for k, v in instance.emit(self.destination, authority_uuid="0" * 31 + "a",
                                                         identity={}, runtime=self.old, now=1.0).items()
                          if k not in ("identity", "runtime")})
        self.assertEqual(self.sentinel.read_bytes(), b"the held Job's store")
        instance.verify(selector)
        [record] = (Path(self.destination) / runtime_upgrade.HISTORY).read_text().splitlines()
        record = json.loads(record)
        self.assertEqual((record["from"]["runtime"]["digest"], record["to"]["runtime"]["digest"]),
                         (self.old["digest"], self.new["digest"]))
        self.assertFalse((Path(self.destination) / runtime_upgrade.INTENT).exists())
        self.assertIn("retired runtime kept at", said_out)

    def test_the_pool_generation_is_re_derived_by_the_runtime_installed(self):
        """05C review R1: a new runtime may mint a new pool document (worker
        identity and cost tier frozen from its model catalog), so the upgrade
        re-derives the configured generation (`pool.rederive`) before it
        completes; start then activates it."""
        from tools import pool
        with mock.patch.object(pool, "rederive", return_value=None) as rederive:
            code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        rederive.assert_called_once()
        self.assertEqual(rederive.call_args.args, (self.places["destination"],))

    def test_a_repeat_is_an_ordinary_unchanged_answer(self):
        self.upgrade()
        code, said_out = self.upgrade()
        self.assertEqual(code, 0)
        self.assertIn("already runs runtime", said_out)
        self.assertEqual(len((Path(self.destination) / runtime_upgrade.HISTORY).read_text().splitlines()), 1)

    def test_the_installed_command_reaches_it(self):
        # 01L S6e: `instance upgrade-runtime`; the old top-level verb is gone.
        from tools import cli_renames
        self.assertNotIn("upgrade-runtime", stack_command.COMMANDS)
        self.assertEqual(cli_renames.nouns()["instance"]["upgrade-runtime"].handler, "tools.stack_command:lifecycle")
        stream = io.StringIO()
        with mock.patch("tools.job_status.read", quiet), mock.patch("tools.bootstrap._identity_of", said), \
                contextlib.redirect_stdout(stream):
            code = stack_command.main(["instance", "upgrade-runtime", "--instance", self.places["instance"],
                                       "--distro", str(self.source)])
        self.assertEqual(code, 0, stream.getvalue())
        self.assertEqual(instance.read(self.places["instance"])["runtime"]["digest"], self.new["digest"])

    def test_a_refusal_through_the_command_is_said_and_changes_nothing(self):
        stream = io.StringIO()
        with mock.patch("tools.job_status.read", side_effect=RuntimeError("no such table")), \
                mock.patch("tools.bootstrap._identity_of", said):
            code = stack.main(["--instance", self.places["instance"], "upgrade-runtime", "--distro",
                               str(self.source)], stream=stream)
        self.assertEqual(code, 2)
        self.assertIn("refused: this runtime cannot read the instance's stores", stream.getvalue())
        self.assertUnchanged()


class NothingIsReplacedUnderSomethingRunning(Fixture):

    def test_a_live_supervisor_refuses(self):
        for answer in (stack.LIVE, stack.UNKNOWN):
            with self.subTest(answer=answer), mock.patch.object(
                    stack, "ownership", side_effect=lambda record, a=answer: a):
                self.assertIn("is " + answer, self.refused())
                self.assertUnchanged()

    def test_a_held_and_quiescent_job_is_settled(self):
        self.assertEqual(runtime_upgrade.unresolved(quiet(None)), [])

    def test_a_waiting_attempt_refuses(self):
        # Review 2026-11-27 [1]: the resumed implementation waiting with a named attempt and no runtime yet -- the
        # interrupted fixture's real document -- carries no `live_attempt` member and was accepted.
        def waiting(_settings):
            return document(stage("implementation", "waiting", episode=2, runtime=None), stage("review", "answered"))
        said_out = self.refused(reader=waiting)
        self.assertIn("job-a/implementation is waiting", said_out)
        self.assertUnchanged()

    def test_every_executing_or_unknown_phase_refuses(self):
        cases = {"running": document(stage("implementation", "running", episode=2, runtime="running")),
                 "starting": document(stage("implementation", "starting", episode=2, runtime=None)),
                 "offered": document(stage("review", "offered", episode=2, runtime=None)),
                 "a state this code does not know": document(stage("implementation", "resuming")),
                 "a held phase whose runtime still runs": document(stage("implementation", "awaiting-answer",
                                                                         runtime="running")),
                 "a held phase whose container is still there": document(stage("review", "answered",
                                                                               runtime="quiescent")),
                 "an uncertain runtime": document(stage("implementation", "awaiting-answer", runtime="uncertain")),
                 "a runtime with no execution axis": document(dict(stage("implementation", "awaiting-answer"),
                                                                   runtime={"runtime_id": "r"})),
                 "a partial document": dict(quiet(None), canonical=False),
                 "no Jobs member": {"canonical": True}}
        for name, answer in cases.items():
            with self.subTest(name):
                self.assertNotEqual(runtime_upgrade.unresolved(answer), [])
                self.assertIn("not settled", self.refused(reader=lambda _s, a=answer: a))
                self.assertUnchanged()

    def test_stores_this_runtime_cannot_read_refuse(self):
        def unreadable(_settings):
            raise ValueError("unknown schema version 99")
        self.assertIn("unknown schema version 99", self.refused(reader=unreadable))
        self.assertUnchanged()

    def test_the_lifecycle_lock_is_held_throughout(self):
        held = []

        def reading(settings):
            # A start racing the upgrade meets the same exclusive lock and is refused.
            with self.assertRaises(stack.StackRefusal):
                with stack.admission(Path(self.places["state"]), wait=0.1):
                    pass
            held.append(True)
            return quiet(settings)
        self.assertEqual(self.upgrade(reader=reading)[0], 0)
        self.assertEqual(held, [True])


class EndedExecutionCanKeepItsWorkflowHold(Fixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prepare_ended_job()

    @classmethod
    def prepare_ended_job(cls):
        from tests.tools import test_owner_phase_start
        from tools import job_status

        # Real disposable stores and host settlement; only the engine/provider
        # are simulated. Never manufacture a live receipt or edit a database.
        from types import MethodType
        from tests.tools import test_stage_execution
        from tests.job_manager.fixtures import admitted_submit as submit

        fixture = cls.job_fixture = test_stage_execution.ComposedOneJobCase()
        cls.addClassCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.places = instance.layout(fixture.root)
        Path(fixture.places['stores']).mkdir(mode=0o700)
        os.rename(fixture.authority_path, fixture.places['authority_store'])
        fixture.authority_path = fixture.config['authority_store'] = fixture.places['authority_store']
        fixture.job_path, fixture.control_path = fixture.places['job_store'], fixture.places['control_store']
        Path(fixture.places['distro']).mkdir()
        Path(fixture.places['command']).write_text('fixture installed runtime\n')
        instance.publish(fixture.places['instance'], instance.emit(fixture.root,
            authority_uuid=fixture.config['authority_uuid'], identity={'fixture': True},
            runtime=instance.manifest(fixture.places['distro']), now=1))
        instance.publish(fixture.places['deployment'], fixture.composed_document(line_declared_base=fixture.base))
        fixture.job, fixture.control, fixture.ops = fixture.serving()
        fixture.submission['jobs'][0]['stages'] = [row for row in fixture.submission['jobs'][0]['stages'] if row['kind'] != 'integration']
        submit(fixture.job, fixture.submission)
        fixture.ops.close()
        fixture.reconnect = MethodType(test_owner_phase_start.OwnerPhaseStart.reconnect, fixture)
        cls.attempt = test_owner_phase_start.OwnerPhaseStart.ended_answer(fixture, 'review')
        cls.settings = instance.settings(instance.read(cls.job_fixture.places['instance']))
        cls.status = job_status.read(cls.settings)

    def setUp(self):
        super().setUp()
        self.review = next(s for s in self.status['jobs'][0]['stages'] if s['kind'] == 'review')
        self.assertEqual(self.review['state'], 'answering')
        self.assertEqual(self.review['attempt_id'], self.attempt)
        self.assertEqual(self.review['allocation']['allocation_state'], 'reserved')
        self.assertEqual(self.review['attempt_diagnostics']['cause']['outcome']['value'], 'ceased-absent')
        self.assertIs(self.review['attempt_diagnostics']['completion']['value'], True)

    def test_supported_upgrade_preserves_original_job_and_every_held_fact(self):
        from tools import job_status
        fixture = self.job_fixture
        before_files = {p: p.read_bytes() for p in Path(fixture.places['stores']).rglob('*') if p.is_file()}
        launches = list(fixture.engine.starts)
        stream = io.StringIO()
        with mock.patch('tools.bootstrap._identity_of', said):
            code = stack.main(['--instance', fixture.places['instance'], 'upgrade-runtime', '--distro', str(self.source)], stream=stream)
        self.assertEqual(code, 0, stream.getvalue())
        after = job_status.read(self.settings)
        # Observation time changes; all Job identities, attempts, reservations,
        # evidence, prior outcomes and lack of a review verdict must survive.
        self.assertEqual(after['jobs'], self.status['jobs'])
        self.assertEqual({p: p.read_bytes() for p in before_files}, before_files)
        self.assertEqual(fixture.engine.starts, launches)
        self.assertEqual(instance.read(fixture.places['instance'])['runtime']['digest'], self.new['digest'])

    def test_phase_label_does_not_replace_execution_evidence(self):
        for state in ('answering', 'waiting', 'running', 'starting', 'resuming'):
            with self.subTest(state=state):
                status = copy.deepcopy(self.status)
                review = next(s for s in status['jobs'][0]['stages'] if s['kind'] == 'review')
                review['state'] = state
                self.assertEqual(runtime_upgrade.unresolved(status), [])

    def test_worker_image_reservation_gate_is_still_separate(self):
        for state in ('reserved', 'recovery-required'):
            with self.subTest(state=state):
                status = copy.deepcopy(self.status)
                review = next(s for s in status['jobs'][0]['stages'] if s['kind'] == 'review')
                review['allocation']['allocation_state'] = state
                for row in review['allocations']:
                    if row['assignment_id'] == self.attempt:
                        row['allocation_state'] = state
                found = runtime_upgrade.unresolved(status, worker_id=review['allocation']['worker_id'])
                self.assertTrue(any('has a ' + state + ' allocation' in reason for reason in found), found)

    def test_incoherent_or_missing_evidence_refuses_before_upgrade_effects(self):
        cases = [
            (('runtime', 'execution_runtime'), value) for value in ('running', 'uncertain', 'quiescent', 'not-started')
        ] + [
            (('attempt_id',), 'stale-attempt'),
            (('runtime', 'attempt_id'), 'stale-attempt'),
            (('runtime', 'runtime_id'), 'other-runtime'),
            (('attempt_diagnostics', 'attempt_id'), 'stale-attempt'),
            (('allocation', 'assignment_id'), 'stale-attempt'),
            (('allocation', 'episode'), 999),
            (('attempt_diagnostics',), None),
            (('attempt_diagnostics', 'completion', 'known'), False),
            (('attempt_diagnostics', 'completion', 'value'), False),
            (('attempt_diagnostics', 'cause'), None),
            (('attempt_diagnostics', 'cause', 'runtime_id', 'value'), 'other-runtime'),
            (('attempt_diagnostics', 'cause', 'cessation', 'value'), 'unknown'),
            (('attempt_diagnostics', 'cause', 'outcome', 'value'), 'ordered-without-outcome'),
            (('attempt_diagnostics', 'execution', 'runtime_id', 'value'), 'other-runtime'),
            (('attempt_diagnostics', 'execution', 'execution_runtime', 'value'), 'running'),
            (('attempt_diagnostics', 'execution', 'token_bound_runtime_id'), {'known': True, 'value': 'other-runtime'}),
            (('attempt_diagnostics', 'token', 'returned'), {'known': True, 'value': False}),
            (('attempt_diagnostics', 'token', 'activating'), {'known': True, 'value': True}),
            (('attempt_diagnostics', 'revoked_container'), {'known': True, 'value': 'other-runtime'}),
            (('attempt_diagnostics', 'token', 'container'), {'known': True, 'value': 'other-runtime'}),
        ]
        for path, value in cases:
            with self.subTest(path=path, value=value):
                status = copy.deepcopy(self.status)
                target = next(s for s in status['jobs'][0]['stages'] if s['kind'] == 'review')
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                self.assertIn('not settled', self.refused(reader=lambda _: status))
                self.assertUnchanged()
        status = copy.deepcopy(self.status)
        status['jobs'][0]['stages'].append(stage('other', 'waiting', runtime=None))
        self.assertIn('other is waiting', self.refused(reader=lambda _: status))
        self.assertUnchanged()


class ProvenInertPhasesAreSettled(Fixture):
    """Work 037: a phase the Worker Manager PROVES inert (`attempts.execution_inert`) does not block an upgrade.

    The proof itself is the store owner's and is exercised on real stores in
    `test_run_replacement_dispatch.UpgradeOverAFencedNeverStartedAttempt` and
    `test_provider_selection.ProviderFailureRetry`; here the published document's own guards are proved around it.
    """

    @staticmethod
    def held(name, state, runtime, *, job="job-a", other=False):
        one = stage(name, state, runtime=runtime)
        one["stage_id"] = job + "/" + name
        one["allocations"] = [{"assignment_id": "attempt-other" if other else one["attempt_id"], "episode": 1,
                               "allocation_state": "reserved", "worker_id": "claude-implementer-1"}]
        return one

    def test_a_fenced_never_started_attempt_is_settled_only_with_its_proof(self):
        fenced = document(dict(stage("implementation", "exceptional", runtime="cancel-requested"), allocations=[]))
        self.assertEqual(runtime_upgrade.unresolved(fenced), ["job-a/implementation (exceptional) has a runtime cancel-requested"])
        self.assertEqual(runtime_upgrade.unresolved(fenced, inert=lambda one: False),
                         ["job-a/implementation (exceptional) has a runtime cancel-requested"])
        self.assertEqual(runtime_upgrade.unresolved(fenced, inert=lambda one: True), [])

    def test_a_held_quiescent_phase_with_only_its_own_reservation_is_settled(self):
        for axis in ("quiescent", "destroyed"):
            with self.subTest(axis):
                held = document(self.held("implementation", "answering", axis))
                self.assertEqual(runtime_upgrade.unresolved(held), ["job-a/implementation is answering"])
                self.assertEqual(runtime_upgrade.unresolved(held, inert=lambda one: True), [])
                self.assertNotEqual(runtime_upgrade.unresolved(held, inert=lambda one: False), [])
        foreign = document(self.held("implementation", "answering", "quiescent", other=True))
        self.assertEqual(runtime_upgrade.unresolved(foreign, inert=lambda one: True), ["job-a/implementation is answering"])

    def test_running_uncertain_and_start_requested_refuse_even_beside_a_proof(self):
        for state, axis in (("running", "running"), ("answering", "running"), ("answering", "uncertain"),
                            ("exceptional", "uncertain"), ("starting", "start-requested"),
                            ("answering", "start-requested"), ("answering", "stopping")):
            with self.subTest(state=state, axis=axis):
                found = runtime_upgrade.unresolved(document(self.held("implementation", state, axis)),
                                                   inert=lambda one: True)
                self.assertNotEqual(found, [])

    def test_the_worker_image_reservation_gate_still_applies(self):
        held = document(self.held("implementation", "answering", "quiescent"))
        self.assertEqual(runtime_upgrade.unresolved(held, inert=lambda one: True, worker_id="claude-implementer-1"),
                         ["stage job-a/implementation, attempt attempt-implementation1 has a reserved allocation on claude-implementer-1"])

    def test_a_mix_like_the_live_instance_upgrades(self):
        jobs = [{"job_id": job, "stages": [dict(self.held("implementation", state, axis, job=job),
                                                allocations=[] if state == "exceptional" else
                                                self.held("implementation", state, axis, job=job)["allocations"]),
                                           dict(stage("review", "blocked", episode=0, runtime=None), stage_id=job + "/review")]}
                for job, state, axis in (("23a3e9b2", "exceptional", "cancel-requested"), ("6d14962b", "answering", "quiescent"),
                                         ("75a622a3", "exceptional", "cancel-requested"), ("b29b2fca", "answering", "quiescent"))]
        live = dict(document(), jobs=jobs)
        # This fixture has no control store: the proof fails closed and the deadlock's refusal is said.
        said_out = self.refused(reader=lambda _s: live)
        self.assertIn("23a3e9b2/implementation (exceptional) has a runtime cancel-requested", said_out)
        self.assertIn("b29b2fca/implementation is answering", said_out)
        self.assertUnchanged()
        with mock.patch.object(runtime_upgrade, "_inert_reader", lambda document: (lambda one: True)):
            code, _ = self.upgrade(reader=lambda _s: live)
        self.assertEqual(code, 0)
        self.assertEqual(instance.read(self.places["instance"])["runtime"]["digest"], self.new["digest"])


class WhatIsNotIdentifiedIsNotReplaced(Fixture):

    def test_an_installed_runtime_that_is_not_the_recorded_one_refuses(self):
        (Path(self.places["distro"]) / "_internal" / "lib.so").write_text("tampered")
        self.assertIn("is not the one this instance records", self.refused())

    def test_a_source_that_is_not_a_frozen_bundle_refuses(self):
        from tools import bootstrap

        def unfrozen(*_a):
            raise bootstrap.BootstrapRefusal("the command at x is not a frozen build")
        self.assertIn("not a frozen build", self.refused(identity_of=unfrozen))
        self.assertUnchanged()

    def test_a_frozen_command_must_be_the_runtime_it_installs(self):
        with mock.patch.object(stack_command, "frozen", return_value=True), \
                mock.patch.object(stack_command, "executable",
                                  return_value=os.path.join(self.places["distro"], "baton-v12-stack")):
            self.assertIn("installs itself", self.refused())
        self.assertUnchanged()

    def test_a_foreign_staging_directory_refuses(self):
        staging = Path(self.destination) / ("distro.upgrade-" + self.new["digest"][:16])
        self.write_runtime(staging, "somebody else's")
        self.assertIn("is not this runtime", self.refused())
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.old["digest"])


class AStaleWorkerImageNeedsReplacementImages(Fixture):
    """0AD (field defect 2026-12-24): an upgrade without --worker-images keeps every worker image, so each must carry
    the target's worker code. Here the target has no pins of its own (a runtime from before 0AD) and the
    worker-context unpacked beside it is compared; the image is read by a labelled stand-in (no engine)."""

    IMAGE = "sha256:" + "5" * 64

    def setUp(self):
        super().setUp()
        context = self.source.parent / "worker-context"
        (context / "worker").mkdir(parents=True)
        (context / "CONTEXT.json").write_text("{}")
        self.code = {"dogfood_entry.py": b"the entry of this release\n", "claude_agent.py": b"the adapter of this release\n"}
        for name, data in self.code.items():
            (context / "worker" / name).write_bytes(data)
        contract = {"selection": {"provider": "claude", "cli_build": "2.1.0"}, "adapter": {"provider": "claude"},
                    "runtime_profile": {"provider": "claude", "image_digest": self.IMAGE}}
        Path(instance.read(self.places["instance"])["deployment"]).write_text(json.dumps({"workers": [
            {"worker_id": "claude-1", "role": "implementation",
             "deployment": {"image_digest": self.IMAGE, "provider_contract": contract}}]}))
        self.read = []

    def image(self, **files):
        def read(image):
            self.read.append(image)
            return ({"Id": image, "Config": {"Entrypoint": ["python3", "/opt/baton/dogfood_entry.py"]}},
                    dict(self.code, **files))
        return read

    def written(self, error):
        """Review r2: the plan an exit writes, run as printed (its file placeholder named): complete JSON."""
        import subprocess
        from baton_v12 import exits
        [writer] = [one["command"] for one in exits.exits_of(error) if one["label"] == "Plan"]
        place = self.root / "written-plan.json"
        subprocess.run([str(place) if word == "<plan.json>" else word for word in writer], check=True)
        return json.loads(place.read_text())

    def test_a_long_plan_travels_whole_whatever_the_number_of_workers(self):
        # Review r2: ten workers and one stale image made a plan longer than a bounded prose line, so it was cut
        # into invalid JSON. The plan's writer is an exit: its command is never cut.
        from tools import command_errors
        place = Path(instance.read(self.places["instance"])["deployment"])
        document = json.loads(place.read_text())
        other = "sha256:" + "4" * 64
        for number in range(2, 11):
            worker = copy.deepcopy(document["workers"][0])
            worker["worker_id"] = "claude-%02d-with-a-long-name-for-the-plan" % number
            worker["deployment"]["image_digest"] = other
            worker["deployment"]["provider_contract"]["runtime_profile"]["image_digest"] = other
            document["workers"].append(worker)
        place.write_text(json.dumps(document))
        stale = {self.IMAGE: {"claude_agent.py": b"the adapter of the previous release\n"}, other: {}}
        with self.assertRaises(runtime_upgrade.UpgradeRefusal) as raised:
            self.upgrade(image_reader=lambda image: self.image(**stale[image])(image))
        self.assertGreater(len(json.dumps(self.written(raised.exception))), command_errors.MAX_DIAGNOSTIC)
        plan = self.written(raised.exception)
        self.assertEqual(len(plan["workers"]), 10)
        self.assertEqual(plan["workers"][0], {"worker": "claude-1", "from_image": self.IMAGE, "image": "<new image ID>",
                                              "cli_build": "<its CLI build>"})
        self.assertEqual({row["image"] for row in plan["workers"][1:]}, {other})
        # Printed as the CLI prints it: the writer's line holds the whole plan.
        lines = command_errors.exit_lines(raised.exception)
        self.assertTrue(any(json.dumps(plan, sort_keys=True) in line for line in lines))

    def test_a_stale_image_is_refused_before_anything_changes_naming_the_steps(self):
        from tools import command_errors
        with self.assertRaises(runtime_upgrade.UpgradeRefusal) as raised:
            self.upgrade(image_reader=self.image(**{"claude_agent.py": b"the adapter of the previous release\n"}))
        said = "\n".join([str(raised.exception)] + command_errors.exit_lines(raised.exception))
        self.assertUnchanged()
        self.assertEqual(self.read, [self.IMAGE])
        self.assertIn("stale worker images: claude-1 (image " + self.IMAGE + ": claude_agent.py differs from "
                      "worker/claude_agent.py)", said)
        self.assertIn("pool install-images --request-id '<new-uuid>'", said)
        self.assertIn('{"source": "<release>/worker-context", "workers": [{"cli_build": "<its CLI build>", '
                      '"from_image": "' + self.IMAGE + '", "image": "<new image ID>", "worker": "claude-1"}]}', said)
        self.assertIn("instance upgrade-runtime --instance " + self.places["instance"] + " --distro "
                      + str(self.source) + " --worker-images '<plan.json>'", said)

    def test_selected_replacement_images_are_judged_against_the_target_not_their_own_source(self):
        # Review r1 item 1: a --worker-images plan naming an old image with that image's old source qualifies against
        # its own source; the images the prepared deployment selects are compared with the target too.
        from tools import adapter_policy_upgrade as policy
        old = "sha256:" + "6" * 64
        plan = self.root / "plan.json"
        plan.write_text(json.dumps({"source": str(self.root / "old-release" / "worker-context"), "workers": [
            {"worker": "claude-1", "from_image": self.IMAGE, "image": old, "cli_build": "2.1.0"}]}))
        selected = json.loads(Path(instance.read(self.places["instance"])["deployment"]).read_text())
        selected["workers"][0]["deployment"]["provider_contract"]["runtime_profile"]["image_digest"] = old
        selected["workers"][0]["deployment"]["image_digest"] = old
        batch = dict(request=policy.selection(plan), before=["b"] * 2, after=[{}, selected], qualification={},
                     previous_adapters={})
        with mock.patch.object(policy, "prepare", return_value=batch), mock.patch.object(policy, "validate") as checked, \
                self.assertRaises(runtime_upgrade.UpgradeRefusal) as raised:
            self.upgrade(image_reader=self.image(**{"claude_agent.py": b"the adapter of the previous release\n"}),
                         worker_images=plan)
        checked.assert_not_called()
        self.assertUnchanged()
        self.assertEqual(self.read, [old])
        self.assertIn("the selected replacement images: claude-1 (image " + old + ": claude_agent.py differs",
                      str(raised.exception))
        # Review r2: the retry's plan moves the worker from the image it runs NOW, never from the rejected one.
        self.assertEqual(self.written(raised.exception)["workers"], [
            {"worker": "claude-1", "from_image": self.IMAGE, "image": "<new image ID>", "cli_build": "<its CLI build>"}])

    def test_an_image_carrying_the_targets_worker_code_is_kept(self):
        code, said_out = self.upgrade(image_reader=self.image())
        self.assertEqual(code, 0, said_out)
        self.assertEqual(self.read, [self.IMAGE])
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.new["digest"])


class AnInterruptedUpgradeIsFinishedByTheNextOne(Fixture):

    def test_a_crash_between_retiring_and_installing_rolls_forward(self):
        renames = []
        real = os.rename

        def failing(source, target):
            renames.append((source, target))
            if len(renames) == 2:
                raise OSError("interrupted")
            return real(source, target)
        with mock.patch.object(os, "rename", failing):
            with self.assertRaises(OSError):
                self.upgrade()
        # The runtime is aside, the new one staged, the intent durable and the selector not yet republished.
        self.assertFalse(os.path.lexists(self.places["distro"]))
        self.assertTrue((Path(self.destination) / runtime_upgrade.INTENT).exists())
        self.assertEqual(instance.read(self.places["instance"])["runtime"]["digest"], self.old["digest"])
        reads = []
        code, said_out = self.upgrade(reader=lambda s: reads.append(s) or quiet(s))
        self.assertEqual(code, 0, said_out)
        self.assertEqual(len(reads), 1, "a resumed upgrade rereads the stores under the lock")
        self.assertIn("resuming", said_out)
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.new["digest"])
        self.assertEqual(instance.read(self.places["instance"])["runtime"]["digest"], self.new["digest"])
        self.assertEqual(instance.manifest(self.retired())["digest"], self.old["digest"])
        self.assertFalse((Path(self.destination) / runtime_upgrade.INTENT).exists())

    def test_a_crash_after_the_selector_still_completes_once(self):
        real = instance.publish
        calls = []

        def publishing(place, document):
            real(place, document)
            calls.append(place)
            if str(place) == self.places["instance"]:
                raise OSError("interrupted after publishing")
        with mock.patch.object(instance, "publish", publishing):
            with self.assertRaises(OSError):
                self.upgrade()
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertEqual(len((Path(self.destination) / runtime_upgrade.HISTORY).read_text().splitlines()), 1)
        self.assertEqual(instance.read(self.places["instance"])["runtime"]["digest"], self.new["digest"])

    def interrupt_after_retiring(self):
        renames = []
        real = os.rename

        def failing(source, target):
            renames.append(source)
            if len(renames) == 2:
                raise OSError("interrupted")
            return real(source, target)
        with mock.patch.object(os, "rename", failing), self.assertRaises(OSError):
            self.upgrade()
        self.assertTrue((Path(self.destination) / runtime_upgrade.INTENT).exists())

    def assertHeldPending(self):
        # Nothing more was done: the old runtime aside, the new one still staged, the intent kept, no history.
        self.assertFalse(os.path.lexists(self.places["distro"]))
        self.assertEqual(instance.read(self.places["instance"])["runtime"]["digest"], self.old["digest"])
        self.assertTrue((Path(self.destination) / runtime_upgrade.INTENT).exists())
        self.assertFalse((Path(self.destination) / runtime_upgrade.HISTORY).exists())

    def test_a_pending_intent_does_not_finish_under_a_supervisor_started_since(self):
        # Review 2026-11-27 [1]: the intent is not a licence; a stack running NOW refuses the remaining mutations.
        self.interrupt_after_retiring()
        for answer in (stack.LIVE, stack.UNKNOWN):
            with self.subTest(answer=answer), mock.patch.object(stack, "ownership", side_effect=lambda r, a=answer: a):
                self.assertIn("is " + answer, self.refused())
                self.assertHeldPending()

    def test_a_pending_intent_does_not_finish_over_an_executing_phase(self):
        self.interrupt_after_retiring()
        waiting = document(stage("implementation", "waiting", episode=2, runtime=None))
        self.assertIn("job-a/implementation is waiting", self.refused(reader=lambda _s: waiting))
        self.assertHeldPending()
        self.assertEqual(self.upgrade()[0], 0)

    def test_a_pending_intent_is_finished_only_by_the_runtime_it_installs(self):
        self.interrupt_after_retiring()
        self.write_runtime(self.source, "a third build")
        self.assertIn("is not that runtime", self.refused())
        self.assertHeldPending()

    def test_an_interruption_after_the_history_append_completes_once(self):
        # Review 2026-11-27 [2]: the cut at the intent's removal, after the record was committed.
        real = os.unlink

        def failing(place, *a, **k):
            if Path(place).name == runtime_upgrade.INTENT:
                raise OSError("interrupted before the intent was removed")
            return real(place, *a, **k)
        with mock.patch.object(os, "unlink", failing), self.assertRaises(OSError):
            self.upgrade()
        journal = Path(self.destination) / runtime_upgrade.HISTORY
        [committed] = journal.read_text().splitlines()
        self.assertTrue((Path(self.destination) / runtime_upgrade.INTENT).exists())
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertEqual(journal.read_text().splitlines(), [committed], "the committed record is reused, not repeated")
        self.assertTrue(json.loads(committed)["upgrade_id"].startswith("runtime-upgrade:"))
        self.assertFalse((Path(self.destination) / runtime_upgrade.INTENT).exists())
        self.assertEqual(self.upgrade()[1].count("already runs runtime"), 1)
        self.assertEqual(len(journal.read_text().splitlines()), 1)

    def test_a_torn_history_line_is_not_a_completion(self):
        self.interrupt_after_retiring()
        journal = Path(self.destination) / runtime_upgrade.HISTORY
        journal.write_text('{"upgrade_id": "runtime-upgrade:tor')
        self.assertEqual(self.upgrade()[0], 0)
        lines = journal.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["to"]["runtime"]["digest"], self.new["digest"])

    def test_a_staged_copy_left_by_an_earlier_attempt_is_reused(self):
        from tools import bootstrap

        staging = Path(self.destination) / ("distro.upgrade-" + self.new["digest"][:16])
        bootstrap.copy_runtime(str(self.source), str(staging), made={})
        self.assertEqual(self.upgrade()[0], 0)
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.new["digest"])

    def test_an_intent_for_another_runtime_is_left_alone(self):
        (Path(self.destination) / runtime_upgrade.INTENT).write_text(json.dumps({
            "schema": runtime_upgrade.SCHEMA, "from": {"runtime": {"digest": "f" * 64}},
            "to": {"runtime": {"digest": "9" * 64}}}))
        self.assertIn("does not describe an upgrade of this selector's runtime", self.refused())
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.old["digest"])




def new_said(command, runtime, distro):
    """A runtime built after 01L S6e: it says which command spelling it serves."""
    from tools import cli_renames
    return dict(said(command, runtime, distro), cli_spelling=cli_renames.SPELLING)


def recipes(text, instance_path):
    """Each deployed justfile recipe's command line, as the router receives it."""
    import shlex
    found, name = {}, None
    for line in text.splitlines():
        if line and line[0] not in "\t# " and ":" in line and ":=" not in line and not line.startswith("set "):
            name = line.split(":")[0].split(" ")[0]
        elif line.startswith("\t") and name:
            words = shlex.split(line.replace("{{quote(COMMAND)}}", "baton-v12-stack").replace("{{quote(INSTANCE)}}", shlex.quote(instance_path))
                                .replace("{{quote(INTERVAL)}}", "5"))
            found[name] = words[1:]
    return found


class AnExistingOwnerGainsTheLabelGrant(Fixture):
    """05O, 08X: an existing instance's configured owner gains exactly its
    missing `bootstrap.OWNER_GRANTS` from `instance upgrade-runtime` (which
    `just deploy` runs): in the deployment scope whether or not a Job is
    bound, and in every existing Work's own scope. No other participant gains
    a grant. An unchanged runtime adds them too, so a refusal can name the
    command. (08X supersedes 05O's "a revoked owner grant stays revoked".)"""

    OWNER = "baton.slaw"
    DEPLOYMENT = "scope:deployment"
    PLATFORM = "scope:platform"

    def setUp(self):
        super().setUp()
        from baton_v12.authority import Authority, V12
        self.authority_uuid = instance.read(self.places["instance"])["authority_uuid"]
        self.work = self.authority_uuid[:8] + "-W1"
        self.scoped = self.authority_uuid[:8] + "-W2"
        authority = Authority.create(self.places["authority_store"], authority_uuid=self.authority_uuid)
        try:
            authority.create_work(self.work, "impl", contract=V12, operation_id="create-w1")
            authority.create_work(self.scoped, "impl", contract=V12, operation_id="create-w2", scope=self.PLATFORM)
            # WHAT AN EARLIER RUNTIME GRANTED: the four owner grants, no label grant.
            for capability in ("approve", "integrate", "close", "start-phase"):
                authority.grant_capability(self.OWNER, capability, scope=self.DEPLOYMENT)
        finally:
            authority.dispose()
        self.inputs(jobs=[{"job_id": "job-a", "work_id": self.work}])

    def inputs(self, **document):
        Path(self.places["install_inputs"]).write_text(json.dumps(dict({"owner_participant": self.OWNER}, **document)))

    def holds(self, capability="manage-work-labels", scope=DEPLOYMENT):
        from baton_v12.authority import Authority
        with Authority.open_readonly(self.places["authority_store"], expected_authority_uuid=self.authority_uuid) as one:
            return one.holds_capability(self.OWNER, capability, scope=scope)

    def revoke(self, capability, scope=DEPLOYMENT):
        from baton_v12.authority import Authority
        with Authority.open(self.places["authority_store"], expected_authority_uuid=self.authority_uuid) as one:
            one.revoke_capability(self.OWNER, capability, scope=scope)

    def test_the_upgrade_grants_the_label_grant_once_in_every_scope(self):
        self.assertFalse(self.holds())
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertTrue(self.holds())
        self.assertTrue(self.holds(scope=self.PLATFORM))
        self.assertIn("owner     baton.slaw granted manage-work-labels in scope:deployment", said_out)
        self.assertIn("owner     baton.slaw granted approve/integrate/close/start-phase/manage-work-labels in scope:platform", said_out)
        # A repeat (an unchanged runtime) finds it held and says nothing about it.
        code, again = self.upgrade()
        self.assertEqual(code, 0, again)
        self.assertNotIn("granted", again)

    def test_with_no_bound_job_the_deployment_scope_is_still_granted(self):
        self.inputs(jobs=[])
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertTrue(self.holds())

    def test_exactly_the_missing_owner_grants_are_added_and_nobody_else_gains_one(self):
        """08X (pilot D56): an instance whose owner lacks `close` in the
        deployment scope, where `job create` and `job load` make Jobs, gains
        exactly that from the unchanged-runtime repair; a rerun writes
        nothing and moves no policy generation; no other participant gains
        a grant."""
        from baton_v12.authority import Authority
        from tools import bootstrap
        self.upgrade()
        self.revoke("close")
        with Authority.open_readonly(self.places["authority_store"], expected_authority_uuid=self.authority_uuid) as one:
            generation = one.policy_generation()
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertIn("owner     baton.slaw granted close in scope:deployment", said_out)
        self.assertTrue(self.holds("close"))
        with Authority.open_readonly(self.places["authority_store"], expected_authority_uuid=self.authority_uuid) as one:
            self.assertEqual(one.policy_generation(), generation + 1)
            self.assertEqual(sorted((g["capability"], g["scope"]) for g in one.grants_of(self.OWNER)),
                             sorted((c, s) for c in bootstrap.OWNER_GRANTS for s in (self.DEPLOYMENT, self.PLATFORM)))
            self.assertFalse(one.holds_capability("baton.approver-review", "close", scope=self.DEPLOYMENT))
            generation = one.policy_generation()
        code, again = self.upgrade()
        self.assertEqual(code, 0, again)
        self.assertNotIn("granted", again)
        with Authority.open_readonly(self.places["authority_store"], expected_authority_uuid=self.authority_uuid) as one:
            self.assertEqual(one.policy_generation(), generation)

    def test_an_unchanged_runtime_still_grants_it(self):
        self.upgrade()
        self.revoke("manage-work-labels")
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertIn("already runs runtime", said_out)
        self.assertTrue(self.holds())

    def test_no_owner_configured_grants_nothing(self):
        Path(self.places["install_inputs"]).write_text(json.dumps({"jobs": [{"job_id": "job-a", "work_id": self.work}]}))
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertIn("owner     none configured", said_out)
        self.assertFalse(self.holds())


class TheDeployedJustfileFollowsTheRuntime(Fixture):
    """01L S6e, owner RULINGS 2026-12-15: an rc.1-shaped instance (the justfile
    the old bootstrap wrote, a runtime that serves the old spellings) upgraded
    to a runtime that serves the new ones ends with a justfile whose recipes
    the new runtime's router serves."""

    def setUp(self):
        super().setUp()
        from tools import bootstrap
        self.bootstrap = bootstrap
        self.justfile = Path(self.places["justfile"])
        # What the rc.1 bootstrap wrote: the identity it recorded says nothing
        # about a spelling, so this is exactly the pre-S6e text.
        self.justfile.write_text(bootstrap.deployed_justfile(self.places, instance.read(self.places["instance"])["identity"]))

    def served(self, argv):
        """(refusal, the `tools.stack` argv a recipe reached) through the real router."""
        from tools import cli_renames
        said_refusal = cli_renames.refusal(argv)
        if said_refusal is not None:
            return said_refusal, None
        reached = []
        with mock.patch("tools.stack.main", lambda words: reached.append(list(words)) or 0):
            self.assertEqual(stack_command.main(argv), 0)
        return None, reached[0]

    def test_an_rc1_shaped_instance_ends_with_recipes_the_new_runtime_serves(self):
        held = recipes(self.justfile.read_text(), self.places["instance"])
        self.assertEqual(held["start"][:1], ["start"])
        # The old recipe is what the new router refuses -- which is why it is rewritten.
        self.assertIn("is now `instance start`", self.served(held["start"])[0])
        code, out = self.upgrade(identity_of=new_said)
        self.assertEqual(code, 0, out)
        self.assertIn("justfile   " + self.places["justfile"] + " rewritten", out)
        text = self.justfile.read_text()
        self.assertEqual(text, self.bootstrap.deployed_justfile(self.places))
        self.assertEqual(self.justfile.stat().st_mode & 0o777, 0o644)
        now = recipes(text, self.places["instance"])
        for name, verb in (("start", "start"), ("stop", "stop"), ("status", "status"), ("monitor", "monitor"),
                           ("repository", "repository")):
            with self.subTest(recipe=name):
                refused, reached = self.served(now[name])
                self.assertIsNone(refused)
                # Job 078: the dispatcher hands the one selector as `--instance=<real path>`.
                self.assertEqual(reached[:2], ["--instance=" + os.path.realpath(self.places["instance"]), verb])
        self.assertEqual(now["monitor"][-2:], ["--interval", "5"])
        self.assertEqual(now["identity"], ["identity"])
        # A repeat is unchanged and rewrites nothing.
        code, out = self.upgrade(identity_of=new_said)
        self.assertNotIn("rewritten", out)
        self.assertFalse(self.bootstrap.rewrite_justfile(self.places, instance.read(self.places["instance"])["identity"]))

    def test_a_rollback_to_an_older_runtime_gets_the_recipes_it_serves(self):
        self.assertEqual(self.upgrade(identity_of=new_said)[0], 0)
        newer = self.justfile.read_text()
        self.assertIn('{{quote(COMMAND)}} instance start --instance', newer)
        older = self.root / "older" / "distro"
        self.write_runtime(older, "older")
        self.source = older
        code, out = self.upgrade(identity_of=said)
        self.assertEqual(code, 0, out)
        held = recipes(self.justfile.read_text(), self.places["instance"])
        self.assertEqual((held["start"][0], held["stop"][0], held["repository"][0]), ("start", "stop", "repository"))
        self.assertNotIn("instance start", self.justfile.read_text())

    def test_01L_S6d_an_edited_justfile_is_kept_beside_the_rewrite(self):
        edited = self.justfile.read_text() + "\n# the owner's own recipe\nbackup:\n\techo hi\n"
        self.justfile.write_text(edited)
        code, out = self.upgrade(identity_of=new_said)
        self.assertEqual(code, 0, out)
        kept = [one for one in Path(self.destination).iterdir() if one.name.startswith("justfile.replaced-")]
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), edited)
        self.assertIn("kept the replaced text, which neither spelling generates, at " + str(kept[0]), out)
        self.assertEqual(self.justfile.read_text(), self.bootstrap.deployed_justfile(self.places))

    def test_01L_S6d_a_generated_justfile_is_replaced_without_a_copy(self):
        self.assertEqual(self.upgrade(identity_of=new_said)[0], 0)
        self.assertEqual([one.name for one in Path(self.destination).iterdir() if ".replaced-" in one.name], [])

    def test_a_missing_justfile_is_written(self):
        self.justfile.unlink()
        self.assertEqual(self.upgrade(identity_of=new_said)[0], 0)
        self.assertEqual(self.justfile.read_text(), self.bootstrap.deployed_justfile(self.places))

if __name__ == "__main__":
    unittest.main()


class AdapterPolicyCutover(unittest.TestCase):
    """Real configuration, history, status, image preparation and publication; fixture engine and policies."""

    def setUp(self):
        from tests.tools import test_provider_selection as selected
        from baton_v12 import provider_policy
        import provider_policy as image_policy
        self.new_bytes = provider_policy.worker_instructions()
        old_bytes = self.new_bytes + b"\nPrevious fixture instructions.\n"
        self.case = selected.CodexToClaude()
        self.addCleanup(self.case.doCleanups)
        with mock.patch.object(provider_policy, "worker_instructions", return_value=old_bytes), mock.patch.object(image_policy, "worker_instructions", return_value=old_bytes):
            self.case.setUp()
            self.places, self.document, self.held, self.layouts, self.prior, self.allocation = self.case.delivered_layout_instance()
        self.root = Path(self.case.root)
        self.source = self.root / "new-runtime"
        self.source.mkdir()
        (self.source / "baton-v12-stack").write_text("new fixture executable")
        self.request = self.root / "worker-images.json"
        rows = []
        self.engines = {}
        for provider in ("claude", "codex"):
            argv, engine, image, build = self.case.image_upgrade_engine(self.places, self.document, provider)
            rows.append(dict(worker=argv[4], from_image=argv[6], image=image, cli_build=build))
            self.engines[image] = engine
        self.request.write_text(json.dumps(dict(source=argv[-1], workers=rows)))
        # The installed fixture executable runs the normal old CLI in a separate
        # interpreter. Its packaged instruction bytes remain A during the change.
        import sys
        python_root = Path(__file__).resolve().parents[2]
        program = Path(self.places["command"])
        program.write_text(f"#!{sys.executable}\nimport sys\nsys.path[:0] = {list(map(str, (python_root, python_root/'src')))!r}\n"
                           f"from baton_v12 import provider_policy\nprovider_policy.worker_instructions = lambda: {old_bytes!r}\n"
                           "from tools import stack_command\nraise SystemExit(stack_command.main())\n")
        program.chmod(0o700)
        selector = instance.read(self.places["instance"])
        manifest = instance.manifest(self.places["distro"])
        instance.publish(self.places["instance"], dict(selector, runtime={k: manifest[k] for k in ("files", "digest")}))

    def upgrade(self):
        from tools import worker_image_upgrade as images
        # Route image executions to each scripted engine through the actual
        # qualifier; the image fixtures contain the same two adapter binaries.
        def engine(program, *args):
            if "-I" in args:
                self.assertEqual(args[:3], ("run", "--rm", "--init"))  # Job 063
                import subprocess
                import sys
                source = Path(__file__).resolve().parents[2] / "src/baton_v12"
                script = args[-2].replace("'/opt/baton'", repr(str(source)))
                return subprocess.check_output([sys.executable, "-I", "-B", "-c", script, args[-1]])
            runner = self.engines.get(next((a for a in args if a in self.engines), ""), next(iter(self.engines.values())))
            return runner(program, *args)
        with mock.patch.object(images.installed_worker, "_docker", side_effect=engine):
            return runtime_upgrade.upgrade(self.places["instance"], str(self.source), stream=io.StringIO(),
                                           worker_images=self.request, identity_of=said)

    def test_interrupted_batch_replays_and_only_future_turns_use_new_policy(self):
        from baton_v12 import provider_policy
        from tests.job_manager import fixtures
        from baton_v12.worker_manager import model_attribution
        from tools import worker_image_upgrade as images, stage_execution
        original = images.retire_stale_layout
        def cut(deployment, image):
            result = original(deployment, image)
            if result is not None:
                raise InterruptedError("after first worker")
            return result
        with mock.patch.object(images, "retire_stale_layout", side_effect=cut), self.assertRaises(InterruptedError):
            self.upgrade()
        self.assertTrue((self.root / runtime_upgrade.INTENT).exists())
        self.assertEqual(self.upgrade(), 0)
        self.assertEqual(self.upgrade(), 0)
        self.case.assert_new_layouts_and_prior_evidence(self.held, self.places, self.layouts, self.prior, self.allocation)
        installed = json.loads(Path(self.places["deployment"]).read_bytes())
        for row in json.loads(self.request.read_bytes())["workers"]:
            deployment = images.worker_in(installed, row["worker"])["deployment"]
            self.assertEqual(deployment["image_digest"], row["image"])
            adapter = deployment["provider_contract"]["adapter"]
            self.assertEqual(provider_policy.managed_payloads(adapter)[0][1], self.new_bytes)
        self.assertEqual(model_attribution.assessment_of(self.held.control, self.held.attempt_id), self.prior)
        self.assertEqual(instance.read(self.places["instance"])["runtime"]["digest"], instance.manifest(self.source)["digest"])
        self.assertEqual(len((self.root / runtime_upgrade.HISTORY).read_text().splitlines()), 1)

        serving = stage_execution.operations_from(installed, self.held.job, self.held.control, engine_run=self.case.engine,
            credential_provider=lambda *_: self.case.secret, clock=lambda: fixtures.NOW, checkout=self.case.checkout)
        self.addCleanup(serving.close)
        self.case._composed = serving
        self.case.drive(self.held.job, serving, "review", "waiting")
        attempt = self.case.only_attempt(serving, "review")
        delivered = self.case.provider_delivery_for("review", attempt)
        previous = model_attribution.selection_of(self.held.control, self.held.attempt_id)["delivery"]
        self.assertNotEqual(previous["contract"]["adapter"]["managed_entries"][0]["sha256"],
                            delivered["contract"]["adapter"]["managed_entries"][0]["sha256"])
        self.assertEqual(provider_policy.managed_payloads(delivered["contract"]["adapter"])[0][1], self.new_bytes)
        self.assertEqual(self.case.engine.image, delivered["contract"]["runtime_profile"]["image_digest"])
        self.case.measured_build = delivered["contract"]["selection"]["cli_build"]
        review = images.worker_in(installed, delivered["home_identity"]["worker_id"])["deployment"]
        with mock.patch.dict(self.case.config, launch_home=review["launch_home"]):
            report = json.dumps(dict(schema="baton.review-report/1", verdict="accepted", findings="simulated"))
            self.assertEqual(self.case.turn(self.held.control, "review", attempt, self.case.mounted(serving, "review", attempt),
                                            edits={"review-report.json": report}), 0)
        self.assertEqual(self.case.instructions_at_start[-1], self.new_bytes)

    def test_matching_forged_pins_in_both_files_are_refused_by_installed_build(self):
        from baton_v12.contracts import digest
        for key in ("deployment", "install_inputs"):
            path = Path(self.places[key])
            document = json.loads(path.read_bytes())
            worker = next(w["deployment"] for w in document["workers"] if "provider_contract" in w["deployment"])
            adapter = worker["provider_contract"]["adapter"]
            adapter["managed_entries"][0]["sha256"] = "sha256:" + "f" * 64
            worker["adapter_digest"] = digest(adapter)
            instance.publish(path, document)
        with self.assertRaisesRegex(runtime_upgrade.UpgradeRefusal, "installed runtime refused"):
            self.upgrade()
        self.assertFalse((self.root / runtime_upgrade.INTENT).exists())


    def test_partial_configuration_and_changed_retry_operands(self):
        from tools import stack
        install = instance.publish
        def cut(path, value):
            if Path(path) == Path(self.places["deployment"]):
                raise InterruptedError("between the two configuration files")
            install(path, value)
        with mock.patch.object(instance, "publish", side_effect=cut), self.assertRaises(InterruptedError):
            self.upgrade()
        selector = instance.read(self.places["instance"])
        with self.assertRaisesRegex(stack.StackRefusal, "pending runtime upgrade"):
            stack.start(Path(selector["state"]), instance.settings(selector))
        original = self.request.read_bytes()
        changed = json.loads(original)
        changed["workers"][0]["image"] = "sha256:" + "a" * 64
        self.request.write_text(json.dumps(changed))
        with self.assertRaisesRegex(runtime_upgrade.UpgradeRefusal, "original worker image selection"):
            self.upgrade()
        self.request.write_bytes(original)
        self.assertEqual(self.upgrade(), 0)
        instance.verify(instance.read(self.places["instance"]))

    def test_last_worker_image_with_another_adapter_refuses_before_publication(self):
        from tools import adapter_policy_upgrade
        qualifier = adapter_policy_upgrade.images.installed_worker
        # Route only the adapter query through this negative control.
        real = adapter_policy_upgrade.qualify
        def qualify(worker, source, build):
            if worker["role"] == "review":
                active_engine = qualifier._docker
                def wrong(program, *args):
                    if "-I" in args:
                        return b"sha256:wrong"
                    return active_engine(program, *args)
                with mock.patch.object(qualifier, "_docker", side_effect=wrong):
                    return real(worker, source, build)
            return real(worker, source, build)
        before = [Path(self.places[k]).read_bytes() for k in ("instance", "install_inputs", "deployment")]
        with mock.patch.object(adapter_policy_upgrade, "qualify", side_effect=qualify), self.assertRaisesRegex(runtime_upgrade.UpgradeRefusal, "does not realize"):
            self.upgrade()
        self.assertEqual(before, [Path(self.places[k]).read_bytes() for k in ("instance", "install_inputs", "deployment")])
        self.assertFalse((self.root / runtime_upgrade.INTENT).exists())


def schema_10_store(path, authority_uuid):
    """An rc.1-shaped (schema 10) Authority store holding one parked Work.

    Written by this build and stepped back by removing exactly what schema 11
    added; its shape is then checked against `SCHEMA_10`, so it is the store an
    rc.1 runtime wrote, not an approximation of one.
    """
    import sqlite3
    from contextlib import closing
    from baton_v12.authority import Authority, schema
    from baton_v12.authority.identity import V12
    from baton_v12.job_manager import JobStore
    with Authority.create(path, authority_uuid=authority_uuid) as authority:
        authority.create_work(authority_uuid[:8] + "-W7", "impl", contract=V12, phase="parked", operation_id="held-work")
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        connection.execute("DROP TABLE work_objective_revision")
        connection.execute("DROP TABLE work_progress")  # Job 05N: schema 12 only
        connection.execute("UPDATE meta SET value='10' WHERE key='schema_version'")
    with closing(sqlite3.connect(path)) as connection, closing(sqlite3.connect(":memory:")) as model:
        connection.row_factory = model.row_factory = sqlite3.Row
        model.executescript(schema.SCHEMA_10)
        assert JobStore._schema_shape(connection) == JobStore._schema_shape(model), "not the schema-10 shape"
    return authority_uuid[:8] + "-W7"


def schema_11_store(path, authority_uuid):
    """An rc.10-shaped (schema 11) Authority store holding one parked Work:
    this build's store less exactly what schema 12 added, checked against
    `SCHEMA_11`."""
    import sqlite3
    from contextlib import closing
    from baton_v12.authority import Authority, schema
    from baton_v12.authority.identity import V12
    from baton_v12.job_manager import JobStore
    with Authority.create(path, authority_uuid=authority_uuid) as authority:
        authority.create_work(authority_uuid[:8] + "-W7", "impl", contract=V12, phase="parked", operation_id="held-work")
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        connection.execute("DROP TABLE work_progress")
        connection.execute("UPDATE meta SET value='11' WHERE key='schema_version'")
    with closing(sqlite3.connect(path)) as connection, closing(sqlite3.connect(":memory:")) as model:
        connection.row_factory = model.row_factory = sqlite3.Row
        model.executescript(schema.SCHEMA_11)
        assert JobStore._schema_shape(connection) == JobStore._schema_shape(model), "not the schema-11 shape"
    return authority_uuid[:8] + "-W7"


class AWorkerWithNoRoleIsUpgradedInPlace(unittest.TestCase):
    """084B1c: `pool upgrade-image` and the adapter-policy probe take a worker naming no role and no model: its
    replacement keeps its adapter's own variant (`provider_policy.adapter_options`, never the role), and its stage
    reservations cover every stage of the Job's FROZEN records it serves -- never an operation's, never a built-in
    key's -- with approval membership from the Job's own approval review."""

    OLD, NEW = "sha256:" + "1" * 64, "sha256:" + "2" * 64
    from baton_v12.provider_policy import CLAUDE_BUILDS, CODEX_BUILDS
    # Supported builds only: an agent refuses any other (review r2).
    BUILDS = {name: (sorted(builds)[0], sorted(builds)[-1])
              for name, builds in (("claude", CLAUDE_BUILDS), ("codex", CODEX_BUILDS))}
    del CLAUDE_BUILDS, CODEX_BUILDS

    def worker(self, worker_id, role, *, provider="claude", model=True, **options):
        from baton_v12 import provider_policy
        from baton_v12.contracts import digest
        selection = {"provider": provider, "cli_build": self.BUILDS[provider][0]}
        if model:
            selection.update(requested_model="model-a", reported_identity="model-a")
        adapter = provider_policy.adapter(selection, network="net-a", **options)
        profile = {"name": provider + "-fixture", "image_digest": self.OLD, "image_reference": self.OLD,
                   **({"model": "model-a"} if model else {})}
        manifest = {"worker_image_digest": self.OLD, "runtime_profile_digest": digest(profile)}
        manifest["manifest_digest"] = digest(manifest)
        return {"worker_id": worker_id, "role": role, "participant": "baton." + worker_id,
                "deployment": {"network": "net-a", "participant": "baton." + worker_id, "image_digest": self.OLD,
                               "profile_name": profile["name"], "profile_digest": digest(profile),
                               "adapter_digest": digest(adapter), "input_manifest": manifest,
                               "provider_contract": {"selection": selection, "adapter": adapter,
                                                     "runtime_profile": profile}}}

    def test_the_replacement_and_probe_keep_the_adapters_own_variant(self):
        from baton_v12 import provider_policy
        from tools import adapter_policy_upgrade, worker_image_upgrade as images
        for provider in self.BUILDS:
            for role, model, options in ((None, False, {}), (None, True, {}), ("design", True, {"design": True}),
                                         ("implementation", False, {})):
                with self.subTest(provider=provider, role=role, model=model):
                    worker = self.worker("w", role, provider=provider, model=model, **options)
                    changed = images.replacement(worker, self.NEW, self.BUILDS[provider][1])
                    self.assertEqual(changed["image_digest"], self.NEW)
                    self.assertEqual(changed["provider_contract"]["selection"]["cli_build"], self.BUILDS[provider][1])
                    self.assertEqual("requested_model" in changed["provider_contract"]["selection"], model)
                    self.assertEqual(provider_policy.adapter_options(changed["provider_contract"]["adapter"]),
                                     dict({"research": False, "design": False}, **options))
                    # THE PROBE OPERAND REPRODUCES THE STORED ADAPTER, so an unchanged build reports no change.
                    selection, given = json.loads(adapter_policy_upgrade.probe_operand(worker))
                    self.assertEqual(provider_policy.digest(provider_policy.adapter(selection, **given)),
                                     worker["deployment"]["adapter_digest"])

    def test_an_unchanged_report_only_adapter_probes_unchanged(self):
        from baton_v12 import provider_policy
        from tools import adapter_policy_upgrade
        from baton_v12.provider_policy import CLAUDE_BUILDS
        with mock.patch.dict(self.BUILDS, claude=(sorted(CLAUDE_BUILDS)[0], sorted(CLAUDE_BUILDS)[0])):
            worker = self.worker("w", "research", research=True)
        selection, given = json.loads(adapter_policy_upgrade.probe_operand(worker))
        self.assertTrue(given["research"])
        self.assertEqual(provider_policy.digest(provider_policy.adapter(selection, **given)),
                         worker["deployment"]["adapter_digest"])

    def test_an_operation_worker_is_still_refused(self):
        from tools import pool, worker_image_upgrade as images
        for role in ("integration", "research", "publication"):
            with self.subTest(role=role), self.assertRaises(pool.PoolRefusal) as raised:
                images.replacement(self.worker("w", role), self.NEW, self.BUILDS["claude"][1])
            self.assertIn("serves template stages", str(raised.exception))

    def frozen(self, records, keys):
        """Each key's stage row annotated as `upgrade_stages` annotates it, from the Job's own RECORDS."""
        from tools import worker_image_upgrade as images
        from baton_v12.job_manager import stage_roles
        old = self.worker("any-a", None)["deployment"]
        stages = [{"stage_id": "job-a/" + key, "job_id": "job-a", "kind": key, "profile_name": old["profile_name"],
                   "profile_digest": old["profile_digest"]} for key in keys]
        with mock.patch.object(stage_roles, "job_stages", return_value=records):
            return images.frozen_stages(None, "job-a", stages)

    def replaced(self, stages, workers):
        from tools import worker_image_upgrade as images
        document = {"workers": workers}
        after, inputs = copy.deepcopy(document), copy.deepcopy(document)
        images._replace_worker(document, copy.deepcopy(document), stages,
                               {"worker": "any-a", "from_image": self.OLD, "image": self.NEW,
                                "cli_build": self.BUILDS["claude"][1]}, after, inputs)
        self.assertEqual(images.worker_in(after, "any-a")["deployment"]["image_digest"], self.NEW)
        self.assertEqual(images.worker_in(inputs, "any-a")["deployment"]["image_digest"], self.NEW)
        return after.get("stage_image_upgrades", {})

    @staticmethod
    def record(key, role, kind, depends_on=(), **facts):
        return dict({"key": key, "name": key.title(), "role": role, "kind": kind, "depends_on": tuple(depends_on)},
                    **facts)

    def test_a_team_templates_stages_are_reserved_from_its_frozen_records(self):
        """Review r1 item 7: Drift's ordinary `research` producer and a validated `draft` -> `qa` template are
        template stages of the Job, whatever their keys; an operation (integration) is not."""
        records = (self.record("research", "researcher", "produce"),
                   self.record("draft", "writer", "produce", ["research"]),
                   self.record("qa", "critic", "review", ["draft"]))
        stages = self.frozen(records, ("research", "draft", "qa", "integration"))
        self.assertFalse(any(one["approval_gated"] for one in stages))
        # 084L (DESIGN SCH-1c, owner 2026-12-21, superseding "a configured role serves its own role's stages"): a
        # worker configured `review` serves every template stage too; an operation worker (integration) serves none.
        updates = self.replaced(stages, [self.worker("any-a", None), self.worker("rev-a", "review"),
                                         self.worker("int-a", "integration")])
        self.assertEqual(sorted(updates), ["job-a/draft", "job-a/qa", "job-a/research"])
        self.assertEqual(updates["job-a/research"]["worker_ids"], ["any-a", "rev-a"])
        self.assertEqual(updates["job-a/qa"]["worker_ids"], ["any-a", "rev-a"], "a configured role serves every stage")

    def test_approval_membership_comes_from_the_jobs_own_approval_review(self):
        """Review r1 item 10: a `design` producer of a template with no approval is not gated; design-code/2's
        design pair is, by its own records."""
        from baton_v12.job_manager import stage_roles, templates
        ungated = self.frozen((self.record("design", "designer", "produce"),
                               self.record("review", "critic", "review", ["design"])), ("design", "review"))
        self.assertEqual([one["approval_gated"] for one in ungated], [False, False])
        gated = self.frozen(stage_roles.template_stages(templates.DESIGN_CODE_2),
                            ("design", "design-review", "implementation", "review"))
        self.assertEqual([one["approval_gated"] for one in gated], [True, True, False, False])
        # 084L (SCH-1c): a `review` worker would serve every stage here, so the second worker is an operation's,
        # which serves none, leaving one serving worker: only the gated pair records it as membership.
        updates = self.replaced(gated, [self.worker("any-a", None), self.worker("int-a", "integration")])
        self.assertEqual(updates["job-a/design"]["worker_ids"], ["any-a"], "an approval-gated stage keeps membership")
        self.assertEqual(updates["job-a/design-review"]["worker_ids"], ["any-a"])
        self.assertEqual(updates["job-a/implementation"]["worker_id"], "any-a")
        self.assertEqual(updates["job-a/review"]["worker_id"], "any-a")

    def test_an_approval_on_a_producer_gates_it(self):
        """Review r2 item 10: Drift's `design` producer carries `approval: owner` itself, so its reservation keeps
        membership; the review after it is not approved and stays ungated."""
        stages = self.frozen((self.record("design", "designer", "produce", approval="owner"),
                              self.record("critique", "critic", "review", ["design"])), ("design", "critique"))
        self.assertEqual([one["approval_gated"] for one in stages], [True, False])
        updates = self.replaced(stages, [self.worker("any-a", None)])
        self.assertEqual(updates["job-a/design"]["worker_ids"], ["any-a"])
        self.assertEqual(updates["job-a/critique"]["worker_id"], "any-a")


class TheAuthorityStepsFromElevenToTwelveInPlace(Fixture):
    """Job 05N: the progress table arrives only through upgrade-runtime (11 -> 12),
    an older store stays readable, and an open never adds it."""

    def setUp(self):
        super().setUp()
        self.authority_uuid = instance.read(self.places["instance"])["authority_uuid"]
        self.work = schema_11_store(self.places["authority_store"], self.authority_uuid)

    version = lambda self: TheAuthorityStepsFromTenToElevenInPlace.version(self)

    def test_an_rc10_store_reads_without_progress_refuses_writing_and_steps_once(self):
        import sqlite3
        from contextlib import closing
        from baton_v12.authority import Authority, Refusal
        with Authority.open_readonly(self.places["authority_store"], expected_authority_uuid=self.authority_uuid) as authority:
            self.assertEqual(authority.work_progress(self.work)["progress"], [])
            self.assertIsNone(next(one for one in authority.work_snapshot()["works"] if one["work_id"] == self.work)["progress"])
        with self.assertRaisesRegex(Refusal, "schema '11'.*instance upgrade-runtime"):
            Authority.open(self.places["authority_store"], expected_authority_uuid=self.authority_uuid)
        with closing(sqlite3.connect(Path(self.places["authority_store"]).as_uri() + "?mode=ro", uri=True)) as connection:
            self.assertIsNone(connection.execute("SELECT name FROM sqlite_master WHERE name='work_progress'").fetchone())
        self.assertEqual(self.version(), "11")
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertIn("migrated   authority store schema 11 -> 12 in place", said_out)
        self.assertEqual(self.version(), "12")
        with closing(sqlite3.connect(Path(self.places["authority_store"]).as_uri() + "?mode=ro", uri=True)) as connection:
            self.assertEqual({row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'work_progress%'")}, {"work_progress", "work_progress_by_work"})
        self.assertIsNone(Authority.upgrade_store_in_place(self.places["authority_store"],
                                                           expected_authority_uuid=self.authority_uuid))

    def test_a_schema_12_store_is_too_new_for_an_rc10_runtime(self):
        from tools import release
        self.assertEqual(release.compatibility({"authority_store": 12}, {"authority_store": 11})[0], "too-old")
        self.assertEqual(release.compatibility({"authority_store": 11}, {"authority_store": 12}), ("ok", ""))
        self.assertEqual(release.compatibility({"authority_store": 10}, {"authority_store": 12}), ("ok", ""))


class TheAuthorityStepsFromTenToElevenInPlace(Fixture):
    """Job 015 (owner ruling 2026-12-15 (b)): the forward path migrates 10 -> 11."""

    def setUp(self):
        super().setUp()
        self.authority_uuid = instance.read(self.places["instance"])["authority_uuid"]
        self.work = schema_10_store(self.places["authority_store"], self.authority_uuid)

    def version(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(Path(self.places["authority_store"]).as_uri() + "?mode=ro", uri=True)) as connection:
            return connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]

    def test_an_rc1_store_is_read_refused_for_writing_and_stepped_once_by_the_upgrade(self):
        from baton_v12.authority import Authority, Refusal
        with Authority.open_readonly(self.places["authority_store"], expected_authority_uuid=self.authority_uuid) as authority:
            self.assertEqual(authority.project_work(self.work)["phase"], "parked")
            self.assertEqual(authority.work_objective_history(self.work), [])
        with self.assertRaisesRegex(Refusal, "schema '10'.*instance upgrade-runtime"):
            Authority.open(self.places["authority_store"], expected_authority_uuid=self.authority_uuid)
        self.assertEqual(self.version(), "10")
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertIn("migrated   authority store schema 10 -> 12 in place", said_out)  # 05N: 10 -> 12 in one step
        self.assertEqual(self.version(), "12")
        with Authority.open(self.places["authority_store"], expected_authority_uuid=self.authority_uuid) as authority:
            self.assertEqual(authority.project_work(self.work)["phase"], "parked")
        self.assertIsNone(Authority.upgrade_store_in_place(self.places["authority_store"],
                                                           expected_authority_uuid=self.authority_uuid))

    def test_an_interrupted_upgrade_keeps_the_step_and_the_rerun_finishes_without_repeating_it(self):
        def failing(source, target):
            raise OSError("interrupted before the swap")
        with mock.patch.object(os, "rename", failing), self.assertRaises(OSError):
            self.upgrade()
        # Stepped under the intent, the old runtime still installed: an rc.1
        # runtime now refuses this store, so the rerun is the way on.
        self.assertEqual(self.version(), "12")
        self.assertTrue((Path(self.destination) / runtime_upgrade.INTENT).exists())
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.old["digest"])
        code, said_out = self.upgrade()
        self.assertEqual(code, 0, said_out)
        self.assertIn("resuming", said_out)
        self.assertNotIn("migrated", said_out)
        self.assertEqual(instance.manifest(self.places["distro"])["digest"], self.new["digest"])

    def test_a_refused_upgrade_leaves_the_rc1_store_at_ten(self):
        self.assertIn("not settled", self.refused(reader=lambda _s: document(stage("implementation", "running", runtime="running"))))
        self.assertEqual(self.version(), "10")

    def test_a_store_from_a_newer_runtime_is_refused_as_too_old_naming_the_fix(self):
        import sqlite3
        from contextlib import closing
        from baton_v12.authority import Authority, Refusal, schema
        with closing(sqlite3.connect(self.places["authority_store"], isolation_level=None)) as connection:
            connection.execute("UPDATE meta SET value=? WHERE key='schema_version'", (str(schema.SCHEMA_VERSION + 1),))
        for opening in (Authority.open, Authority.open_readonly, Authority.upgrade_store_in_place):
            with self.subTest(opening=opening.__name__), self.assertRaisesRegex(Refusal, "too old for this store.*from its unpacked release: `'<that release>/distro/baton-v12-stack' instance upgrade-runtime --instance '<instance.json>' --distro '<that release>/distro'` \\(from a Baton source checkout: `just --justfile <baton-checkout>/v12/justfile deploy <project> <version>`\\)"):
                opening(self.places["authority_store"], expected_authority_uuid=self.authority_uuid)
        # 07Z (07R/07Z review): a release is never handed the checkout's `just` line.
        from baton_v12 import command_line
        with mock.patch.object(command_line, "frozen", lambda: True):
            for opening in (Authority.open, Authority.open_readonly):
                with self.subTest(frozen=opening.__name__), self.assertRaises(Refusal) as raised:
                    opening(self.places["authority_store"], expected_authority_uuid=self.authority_uuid)
                self.assertIn("instance upgrade-runtime", str(raised.exception))
                self.assertNotIn("just", str(raised.exception))
