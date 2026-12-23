"""Deterministic manager result-intake tests; no engine coverage is claimed."""
import copy
from contextlib import nullcontext
import os
import tempfile
import unittest

from baton_v12.contracts import ContractRefusal, digest
from baton_v12.worker_manager import private_verifier as verifier


def completed():
    identity = {key: key + "-fixture" for key in verifier.IDENTITY_MEMBERS}
    identity.update(generation=1, purpose="ordinary")
    source = {key: key + "-fixture" for key in verifier.SOURCE_MEMBERS}
    toolchain = {key: key + "-fixture" for key in verifier.TOOLCHAIN_MEMBERS}
    toolchain["image"] = "sha256:" + "a" * 64
    limits = {key: 60 for key in verifier.LIMIT_MEMBERS}
    limits.update(network="none", decision_digest="decision-fixture", clock_origin="2026-12-04T00:00:00Z")
    wanted = {"schema": verifier.REQUEST_SCHEMA, "identity": identity, "source": source,
              "toolchain": toolchain, "command": {"argv": ["sh", "check.sh"], "cwd": ".", "import_roots": [], "environment_policy": "private-verifier/1", "accounting_required": True}, "limits": limits}
    seen = {"schema": verifier.RESULT_SCHEMA, "request_digest": digest(wanted), "seal": source["seal"],
            "runtime": {"id": "runtime-fixture", "operation": identity["operation"], "generation": 1, "container_exit_status": 0},
            "context": "ready", "command_started": True, "exit_status": 0, "signal": None,
            "timed_out": False, "cancelled": False, "interrupted": False,
            "started_at": "2026-12-04T00:00:00Z", "ended_at": "2026-12-04T00:00:01Z", "duration_millis": 1000,
            "cessation": "confirmed", "cleanup": "pending",
            "evidence": {"manifest_digest": "evidence-fixture", "stdout_digest": "stdout-fixture", "stderr_digest": "stderr-fixture", "truncated": False},
            "accounting": {"required": True, "collected": 1, "executed": 1, "passed": 1, "failed": 0, "errors": 0, "skipped": 0, "unaccounted": 0}}
    return wanted, seen


def consume(wanted, seen):
    return verifier.consume(wanted, seen, runtime_id="runtime-fixture", generation=1, evidence_digest="evidence-fixture")


class Intake(unittest.TestCase):
    def test_matching_completed_command_admits_review_not_acceptance(self):
        wanted, seen = completed()
        handoff = consume(wanted, seen)
        self.assertEqual(handoff["seal"], wanted["source"]["seal"])
        self.assertNotIn("accepted", handoff)

    def test_mismatched_or_incomplete_result_never_passes(self):
        wanted, original = completed()
        for name, value in (("request_digest", "wrong"), ("seal", "wrong"), ("command_started", False), ("context", "refused"), ("exit_status", None), ("exit_status", 1), ("exit_status", True), ("signal", 9), ("timed_out", True), ("cancelled", True), ("interrupted", True), ("cessation", "unknown")):
            with self.subTest(name=name, value=value):
                seen = copy.deepcopy(original)
                seen[name] = value
                with self.assertRaises(ContractRefusal):
                    consume(wanted, seen)

    def test_container_exit_zero_is_not_command_evidence(self):
        wanted, seen = completed()
        seen["exit_status"] = None
        with self.assertRaises(ContractRefusal):
            consume(wanted, seen)

    def test_runtime_and_evidence_are_compared_to_manager_observations(self):
        wanted, original = completed()
        for path, key, value in (("runtime", "id", "another"), ("runtime", "operation", "another"), ("runtime", "generation", 2), ("evidence", "manifest_digest", "another"), ("accounting", "executed", 0), ("accounting", "skipped", 1)):
            with self.subTest(key=key):
                seen = copy.deepcopy(original)
                seen[path][key] = value
                with self.assertRaises(ContractRefusal):
                    consume(wanted, seen)

    def test_changed_command_image_and_limits_refuse(self):
        original, seen = completed()
        for group, key, value in (("command", "argv", ["true"]), ("toolchain", "image", "sha256:" + "b" * 64), ("limits", "command_seconds", 61)):
            with self.subTest(key=key):
                wanted = copy.deepcopy(original)
                wanted[group][key] = value
                with self.assertRaises(ContractRefusal):
                    consume(wanted, seen)

    def test_result_cannot_disable_required_accounting(self):
        wanted, seen = completed()
        seen["accounting"].update(required=False, collected=0, executed=0, passed=0)
        with self.assertRaises(ContractRefusal):
            consume(wanted, seen)

    def test_unknown_members_versions_and_path_escapes_refuse(self):
        wanted, seen = completed()
        for value in (dict(wanted, schema="unknown"), dict(wanted, extra=True), dict(wanted, command=dict(wanted["command"], cwd="../escape"))):
            with self.assertRaises(ContractRefusal):
                consume(value, seen)


class JournalledExecution(unittest.TestCase):
    """Real manager journal, deterministic custody/resource/engine ports.

    These tests prove service ordering and recovery, not Docker confinement or
    the source driver's seal. Every simulated external effect is counted.
    """
    def setUp(self):
        from baton_v12.worker_manager.store import ControlStore
        self.room = tempfile.TemporaryDirectory(prefix="private-verifier-")
        self.addCleanup(self.room.cleanup)
        self.path = os.path.join(self.room.name, "control.sqlite3")
        self.store = ControlStore.open(self.path, incarnation="verifier-test", clock=lambda: "2026-12-04T00:00:00.000Z")
        self.addCleanup(lambda: self.store.close())
        self.wanted, self.seen = completed()
        self.effects = []
        self.allowed = True
        self.lost_launch = False
        self.fail_settlement = False
        self.runtime = {"id": "runtime-fixture"}
        self.service = verifier.Service(self.store, resources=self, engine=self, custody=self)

    def exclusive(self, held):
        return nullcontext()

    def reserve(self, held):
        self.effects.append("reserve")
        return {"generation": 1}

    def permitted(self, held, lease):
        return self.allowed

    def settle(self, held, lease, runtime):
        if self.fail_settlement:
            self.fail_settlement = False
            raise RuntimeError("simulated interruption before resource settlement")
        self.effects.append("settle")

    def check_input(self, held):
        self.effects.append("check-input")

    def retain_result(self, held, seen):
        self.effects.append("retain-result")

    def check_result(self, held, seen):
        return "evidence-fixture"

    def launch(self, held, lease):
        self.assertIsNotNone(self.service._read(held, "launch"))
        self.assertIn("check-input", self.effects)
        self.effects.append("launch")
        if self.lost_launch:
            raise RuntimeError("simulated lost launch reply")
        return self.runtime

    def reconcile(self, held, lease):
        self.effects.append("reconcile")
        return self.runtime

    def observe(self, held, runtime):
        self.effects.append("observe")
        return copy.deepcopy(self.seen)

    def stop(self, held, runtime):
        self.assertIsNotNone(self.service._read(held, "fence"))
        self.effects.append("stop")

    def reopen(self):
        from baton_v12.worker_manager.store import ControlStore
        self.store.close()
        self.store = ControlStore.open(self.path, incarnation="verifier-restarted", clock=lambda: "2026-12-04T00:00:01.000Z")
        self.service = verifier.Service(self.store, resources=self, engine=self, custody=self)

    def test_pass_and_restart_replay_one_launch_and_one_handoff(self):
        handoff = self.service.review_handoff(self.wanted)
        self.reopen()
        self.assertEqual(self.service.review_handoff(self.wanted), handoff)
        self.assertEqual(self.effects.count("launch"), 1)
        self.assertEqual(self.effects.count("observe"), 1)
        self.assertEqual(handoff["result_digest"], digest(self.seen))

    def test_changed_operands_refuse_even_after_result_commits(self):
        self.service.review_handoff(self.wanted)
        changed = copy.deepcopy(self.wanted)
        changed["command"]["argv"] = ["another-command"]
        with self.assertRaises(ContractRefusal):
            self.service.review_handoff(changed)
        self.assertEqual(self.effects.count("launch"), 1)

    def test_failure_is_retained_and_settled_but_not_handed_to_review(self):
        self.seen["exit_status"] = 1
        with self.assertRaises(ContractRefusal):
            self.service.review_handoff(self.wanted)
        self.assertEqual(self.service._result(self.wanted), self.seen)
        self.assertIn("settle", self.effects)
        self.assertIsNone(self.service._read(self.wanted, "review-handoff"))
        self.reopen()
        self.assertEqual(self.service.advance(self.wanted), self.seen)
        self.assertEqual(self.effects.count("launch"), 1)

    def test_request_inventory_distinguishes_absence_from_uncertain_private_launch(self):
        operation = self.wanted['identity']['operation']
        self.assertIsNone(verifier.request_of(self.store, operation))
        self.lost_launch = True
        with self.assertRaises(RuntimeError):
            self.service.advance(self.wanted)
        self.reopen()
        self.assertEqual(verifier.request_of(self.store, operation), self.wanted)
        self.assertIsNone(verifier.request_of(self.store, 'unrelated-operation'))
        self.assertEqual(self.effects.count('launch'), 1)

    def test_lost_launch_reply_reconciles_original_operation_after_restart(self):
        self.lost_launch = True
        with self.assertRaises(RuntimeError):
            self.service.advance(self.wanted)
        self.reopen()
        self.service.review_handoff(self.wanted)
        self.assertEqual(self.effects.count("launch"), 1)
        self.assertEqual(self.effects.count("reconcile"), 1)

    def test_unknown_runtime_preserves_observation_then_reconciles(self):
        self.seen["cessation"] = "unknown"
        with self.assertRaises(ContractRefusal):
            self.service.advance(self.wanted)
        observation = "observation-" + digest(self.seen).split(":")[-1]
        self.assertEqual(self.service._read(self.wanted, observation), self.seen)
        self.assertNotIn("settle", self.effects)
        self.assertIsNone(self.service._result(self.wanted))
        self.reopen()
        self.seen["cessation"] = "confirmed"
        self.service.review_handoff(self.wanted)
        self.assertEqual(self.effects.count("launch"), 1)
        self.assertEqual(self.effects.count("observe"), 2)

    def test_result_commit_before_settlement_replays_without_command(self):
        self.fail_settlement = True
        with self.assertRaises(RuntimeError):
            self.service.advance(self.wanted)
        self.reopen()
        self.service.review_handoff(self.wanted)
        self.assertEqual(self.effects.count("observe"), 1)
        self.assertEqual(self.effects.count("launch"), 1)

    def test_fenced_running_execution_stops_and_never_hands_off(self):
        self.lost_launch = True
        with self.assertRaises(RuntimeError):
            self.service.advance(self.wanted)
        self.allowed = False
        self.seen["cancelled"] = True
        with self.assertRaises(ContractRefusal):
            self.service.review_handoff(self.wanted)
        self.assertIn("stop", self.effects)
        self.assertIn("settle", self.effects)
        self.assertEqual(self.effects.count("launch"), 1)

    def test_foreign_runtime_result_does_not_retain_or_settle(self):
        self.seen["runtime"]["id"] = "foreign-runtime"
        with self.assertRaises(ContractRefusal):
            self.service.advance(self.wanted)
        self.assertNotIn("retain-result", self.effects)
        self.assertNotIn("settle", self.effects)


    def _base(self):
        from tests.verification_profiles import modern
        modern(self.wanted, preflight=True)
        self.seen.update(request_digest=digest(self.wanted), command_started=False, exit_status=None)

    def prepare_base(self, stage, job, profile):
        self.effects.append('bind-current-base')
        if not self.allowed:
            verifier.refuse('cancelled before coding')
        return copy.deepcopy(self.wanted)

    def dispatch_permitted(self, wanted):
        return self.allowed

    def setup_diagnostic(self, wanted):
        return {'cause': getattr(self, 'cause', 'venv-absent')}

    def test_base_ready_is_distinct_and_replay_never_relaunches(self):
        self._base()
        ready = self.service.preflight(self.wanted)
        with self.assertRaises(ContractRefusal):
            consume(self.wanted, self.seen)
        self.reopen()
        self.assertEqual(self.service.preflight(self.wanted), ready)
        self.assertEqual(self.effects.count('launch'), 1)
        self.assertNotIn('accepted', ready)

    def test_shared_dispatch_blocks_setup_for_both_provider_selections(self):
        from tools.stage_execution import StageExecution
        from unittest import mock
        from types import SimpleNamespace
        self._base()
        stage = {'kind': 'implementation', 'job_id': 'job', 'attempt_id': 'attempt'}
        from itertools import product
        from pathlib import Path
        import json
        retained = json.loads((Path(__file__).parents[1] / 'tools/python_profile_retained_jobs.json').read_text())['examples']
        # Historical commands are preserved; setup causes below are explicitly
        # synthetic because the retained logs contain no stdout/stderr.
        for provider, example in product(('codex', 'claude'), retained):
            self.wanted['command']['argv'] = example['verification']['argv']
            prefix = example['job_id'] + '-' + provider
            operations = object.__new__(StageExecution)
            operations.deployment = SimpleNamespace(jobs=object(), private_verifier=self.service)
            operations.pooled = SimpleNamespace(dispatch=mock.Mock(return_value=provider))
            operations._inbox_tick = lambda: None
            # 084D1: the preflight is the delivering producer's; this stage is one (`scheduler.delivers`).
            with mock.patch('baton_v12.job_manager.verification_profiles.for_job', return_value=self.wanted['profile']), mock.patch('baton_v12.job_manager.design_approval.authorize_launch'), \
                    mock.patch('baton_v12.job_manager.scheduler.delivers', return_value=True):
                for cause in ('venv-absent', 'venv-stale', 'scratch-noexec', 'tool-unavailable', 'python-incompatible', 'shebang-probe-failed'):
                    # Each failed setup owns a distinct operation, never a retry.
                    self.wanted['identity']['operation'] = prefix + '-' + cause
                    self.seen['runtime']['operation'] = self.wanted['identity']['operation']
                    self.seen.update(request_digest=digest(self.wanted), context='refused')
                    self.cause = cause
                    with self.assertRaisesRegex(ContractRefusal, cause):
                        operations.dispatch(stage, {})
                    operations.pooled.dispatch.assert_not_called()
                self.wanted['identity']['operation'] = prefix + '-prepared'
                self.seen['runtime']['operation'] = self.wanted['identity']['operation']
                self.seen.update(request_digest=digest(self.wanted), context='ready')
                self.assertEqual(operations.dispatch(stage, {}), provider)
                operations.pooled.dispatch.assert_called_once()
                self.assertIn('settle', self.effects)

    def test_cancel_between_base_probe_and_coding_refuses(self):
        from tools.stage_execution import StageExecution
        from unittest import mock
        from types import SimpleNamespace
        self._base()
        operations = object.__new__(StageExecution)
        operations.deployment = SimpleNamespace(jobs=object(), private_verifier=self.service)
        operations.pooled = SimpleNamespace(dispatch=mock.Mock())
        operations._inbox_tick = lambda: None
        original = self.service.preflight
        def cancel_after(wanted):
            ready = original(wanted)
            self.allowed = False
            return ready
        with mock.patch.object(self.service, 'preflight', side_effect=cancel_after), mock.patch('baton_v12.job_manager.verification_profiles.for_job', return_value=self.wanted['profile']), mock.patch('baton_v12.job_manager.design_approval.authorize_launch'), \
                mock.patch('baton_v12.job_manager.scheduler.delivers', return_value=True):
            with self.assertRaises(ContractRefusal):
                operations.dispatch({'kind': 'implementation', 'job_id': 'job', 'attempt_id': 'attempt'}, {})
        operations.pooled.dispatch.assert_not_called()

    def dispatching(self):
        """084D1: a bare serving object over this service, its pooled dispatch counted."""
        from tools.stage_execution import StageExecution
        from unittest import mock
        from types import SimpleNamespace
        operations = object.__new__(StageExecution)
        operations.deployment = SimpleNamespace(jobs=object(), private_verifier=self.service)
        operations.pooled = SimpleNamespace(dispatch=mock.Mock(return_value='dispatched'))
        operations._inbox_tick = lambda: None
        return operations

    def test_084D1_only_the_delivering_producer_takes_the_verifier_preflight_whatever_its_key(self):
        # DESIGN "Execution" (proposal 2.3): an INTERMEDIATE producer's checkpoint takes no verification gate, so its
        # dispatch runs no verifier preflight -- no profile is asked, no base is prepared -- and its ending carries no
        # gate evidence (`private_verifier.require_candidate` answers None without a preflight). The DELIVERING
        # producer runs today's preflight, whatever its key. Decided by `scheduler.delivers` (the Job's frozen
        # records), never by the key `implementation`.
        from unittest import mock
        self._base()
        operations = self.dispatching()
        cases = ((dict(kind='implementation', job_id='job', attempt_id='attempt'), False),
                 (dict(kind='explore', job_id='job', attempt_id='attempt'), False),
                 (dict(kind='build', job_id='job', attempt_id='attempt'), True))
        for stage, delivers in cases:
            with self.subTest(stage=stage['kind'], delivers=delivers):
                operations.pooled.dispatch.reset_mock()
                with mock.patch('baton_v12.job_manager.verification_profiles.for_job', return_value=self.wanted['profile']) as asked, \
                        mock.patch('baton_v12.job_manager.design_approval.authorize_launch') as fence, \
                        mock.patch('baton_v12.job_manager.scheduler.delivers', return_value=delivers), \
                        mock.patch.object(self.service, 'preflight', side_effect=AssertionError('no preflight')) as preflight:
                    if delivers:
                        with self.assertRaisesRegex(AssertionError, 'no preflight'):
                            operations.dispatch(stage, {})
                        operations.pooled.dispatch.assert_not_called()
                        asked.assert_called_once_with(operations.deployment.jobs, 'job')
                    else:
                        self.assertEqual(operations.dispatch(stage, {}), 'dispatched')
                        asked.assert_not_called()
                        preflight.assert_not_called()
                        operations.pooled.dispatch.assert_called_once_with(stage, {})
                    # THE APPROVAL FENCE HOLDS EVERY STAGE'S DISPATCH, delivering or not.
                    self.assertEqual(fence.call_count, 1)

    def test_084D1_the_approval_fence_holds_every_stage_at_dispatch(self):
        # A stage after an approval -- a review, an intermediate producer -- is refused at dispatch when the owner's
        # approval does not cover it, before the pooled dispatch publishes its command. Integration has no approval.
        from unittest import mock
        operations = self.dispatching()
        refusal = ContractRefusal('refused', 'precondition', 'the approved continuation is not open yet')
        for kind in ('review', 'explore'):
            with self.subTest(kind=kind), mock.patch('baton_v12.job_manager.design_approval.authorize_launch', side_effect=refusal), \
                    mock.patch('baton_v12.job_manager.scheduler.delivers', return_value=False):
                with self.assertRaisesRegex(ContractRefusal, 'not open yet'):
                    operations.dispatch(dict(kind=kind, job_id='job', attempt_id='attempt'), {})
                operations.pooled.dispatch.assert_not_called()
        # Review r1 (C-c): the integration OPERATION is read from the frozen record, never the key -- a team's
        # producer keyed `integration` is an ordinary producer and is fenced. 09H: the double store holds the Job
        # (084B2d `stage_roles.holds`), so the frozen record decides.
        from baton_v12.job_manager import stage_roles
        producer = {'key': 'integration', 'name': 'Integration', 'role': 'integration', 'kind': stage_roles.PRODUCE, 'depends_on': ()}
        for record, fenced in ((stage_roles.key_stage('integration'), 0), (producer, 1)):
            with self.subTest(record=record['kind']), mock.patch('baton_v12.job_manager.design_approval.authorize_launch') as fence, \
                    mock.patch('baton_v12.job_manager.scheduler.stage_record', return_value=record), \
                    mock.patch('baton_v12.job_manager.stage_roles.holds', return_value=True), \
                    mock.patch('baton_v12.job_manager.scheduler.delivers', return_value=False):
                self.assertEqual(operations.dispatch(dict(kind='integration', job_id='job', attempt_id='attempt'), {}), 'dispatched')
                self.assertEqual(fence.call_count, fenced)


    def test_coding_rechecks_current_authority_and_exact_readiness(self):
        self._base()
        ready = self.service.preflight(self.wanted)
        self.service.authorize_coding(self.wanted, ready)
        self.allowed = False
        with self.assertRaises(ContractRefusal):
            self.service.authorize_coding(self.wanted, ready)
        self.allowed = True
        with self.assertRaises(ContractRefusal):
            self.service.authorize_coding(self.wanted, dict(ready, request_digest='wrong-attempt'))
        changed = copy.deepcopy(self.wanted)
        changed['source']['head'] = 'changed'
        with self.assertRaises(ContractRefusal):
            self.service.authorize_coding(changed, ready)


def smoke():
    wanted, seen = completed()
    consume(wanted, seen)
    for field, value in (("request_digest", "mismatch"), ("exit_status", None)):
        rejected = dict(seen, **{field: value})
        try:
            consume(wanted, rejected)
        except ContractRefusal:
            continue
        raise AssertionError("production intake accepted " + field)
    print("private verifier intake: matching completion accepted; mismatched and incomplete results refused (simulated)")


if __name__ == "__main__":
    smoke()
