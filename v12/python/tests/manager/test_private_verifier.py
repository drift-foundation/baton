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
