"""Deterministic owner proof; no engine or provider is executed."""
import copy
import json
import os
import threading
import sqlite3
import unittest
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.worker_manager import attempts, tokens, workspaces
from baton_v12.worker_manager import stopped_settlement as settlement
from baton_v12.worker_manager.store import ControlStore
from .test_attempts import AttemptCase, Adapter, Agent, ATTEMPT
from .test_exchange import Home


class GovernedAdapter(Adapter):
    def start(self, operands, *, bind):
        bind(self.runtime_id)()
        return super().start(operands)


class StoppedSettlement(AttemptCase, Home):
    def setUp(self):
        AttemptCase.setUp(self)
        self.ATTEMPT = ATTEMPT
        self.control = self.store
        self.launch_home = os.path.join(self._root.name, "launch")
        os.mkdir(self.launch_home)
        self.claimed()
        attempts.activate_assignment(self.store, self.port, attempt_id=ATTEMPT, expect=self.expect())
        self.roots = workspaces.assignment_workspace(self.group, self.storage, ATTEMPT)
        workspaces.record_preparation(self.store, ATTEMPT, self.roots, ["input.json", "assignment.json"])
        self.workspace_identity = workspaces.preparation_completed(self.store, ATTEMPT)["workspace"]
        self.govern = tokens.Governance("workspace", lambda attempt: self.workspace_identity)
        self.adapter = GovernedAdapter()
        attempts.request_runtime_start(self.store, self.adapter, attempt_id=ATTEMPT, govern=self.govern)
        self.adapter.observation = {"state": "quiescent", "why": "deterministic stopped runtime"}
        self.delivery, command = self.commanded()
        self.chain(self.delivery, command, answered=[], ending="faulted", stopped="describe", disposition=None, manifest_digest=None, fault_code="agent")
        attempt = attempts._require_attempt(self.store, ATTEMPT)
        self.start = attempts._start_operation_id(attempt)
        self.domain = tokens.domain_of("workspace", self.workspace_identity)
        self.token = tokens.token_of(self.store, self.domain, 1)
        self.request = {"schema": settlement.SCHEMA, "operation_id": "settle-test", "attempt_id": ATTEMPT, "runtime_id": self.adapter.runtime_id, "start_operation_id": self.start, "assignment": self.expect(), "token": {key: self.token[key] for key in ("domain", "generation", "owner", "launch")}, "failure_digest": settlement.failure_digest(self.delivery)}

    def settle(self, **overrides):
        return settlement.settle_stopped(self.store, self.port, self.adapter, self.govern, request=overrides.get("request", self.request), delivery=self.delivery)

    def test_stopped_failure_preserves_axes_and_replays_without_observation(self):
        before = attempts.attempt_runtime_of(self.store, ATTEMPT)
        assignment = copy.deepcopy(self.session.live_assignment)
        output = os.path.join(self.roots["workspace"], "partial")
        with open(output, "w") as writing:
            writing.write("retained partial output")
        answer = self.settle()
        self.assertEqual(answer["state"], "settled")
        self.assertEqual(answer["outcome"]["execution_outcome"], "failed-stopped")
        self.assertEqual(before, attempts.attempt_runtime_of(self.store, ATTEMPT))
        self.assertEqual(assignment, self.session.live_assignment)
        self.assertEqual(self.adapter.stopped, [])
        self.assertEqual(self.adapter.normalized, [])
        self.assertTrue(os.path.exists(output))
        with mock.patch.object(self.adapter, "observe", side_effect=AssertionError("replayed observation")), mock.patch.object(self.port, "assignment_of", side_effect=AssertionError("replayed authority")):
            self.assertEqual(self.settle(), answer)

    def test_running_initial_observation_does_not_select_or_fence(self):
        self.adapter.observation["state"] = "running"
        self.assertEqual(self.settle()["state"], "held")
        self.assertIsNone(tokens.settlement_fence_of(self.store, self.domain, 1))
        self.assertEqual(settlement.status(self.store, self.request)["state"], "not-selected")

    def test_post_fence_observation_holds_and_all_acting_paths_refuse(self):
        observations = [{"state": "quiescent", "why": "first"}, {"state": "running", "why": "second"}]
        with mock.patch.object(self.adapter, "observe", side_effect=observations):
            self.assertEqual(self.settle()["state"], "held")
        self.assertFalse(tokens.effects_permitted(self.store, self.token))
        for action in (lambda: tokens.journal_launch(self.store, self.token, self.start), lambda: tokens.bind_container(self.store, self.token, self.adapter.runtime_id, launch=self.start), lambda: tokens.admit_activation(self.store, self.token, container=self.adapter.runtime_id), lambda: tokens.renew(self.store, self.token, execution=ATTEMPT, operation=self.start, expected_revision=0)):
            with self.assertRaises(ContractRefusal):
                action()
        self.session.live_assignment = None
        self.assertEqual(self.settle()["state"], "settled")

    def test_crash_at_each_durable_cut_resumes_same_selection(self):
        # Each subcase uses a newly built disposable fixture and the real journal.
        for cut in (settlement.INTENT, settlement.OUTCOME, tokens.RETURNED_KIND, settlement.RECEIPT):
            with self.subTest(cut=cut):
                case = StoppedSettlement("test_running_initial_observation_does_not_select_or_fence")
                case.setUp()
                try:
                    transact = case.store.transact
                    def interrupted(operation, kind, signature, action):
                        answer = transact(operation, kind, signature, action)
                        if kind == cut:
                            raise RuntimeError("simulated lost reply")
                        return answer
                    with mock.patch.object(case.store, "transact", side_effect=interrupted):
                        with self.assertRaises(RuntimeError):
                            case.settle()
                    state = settlement.status(case.store, case.request)["state"]
                    self.assertEqual(state, {settlement.INTENT: "held", settlement.OUTCOME: "release-pending", tokens.RETURNED_KIND: "returned-receipt-pending", settlement.RECEIPT: "settled"}[cut])
                    if cut in (tokens.RETURNED_KIND, settlement.RECEIPT):
                        with mock.patch.object(case.adapter, "observe", side_effect=AssertionError("new observation")):
                            self.assertEqual(case.settle()["state"], "settled")
                    else:
                        self.assertEqual(case.settle()["state"], "settled")
                finally:
                    case.doCleanups()

    def test_intent_failure_rolls_back_fence_and_selection(self):
        record = self.store._record
        def interrupted(operation, kind, *args):
            if kind == settlement.INTENT:
                raise RuntimeError("journal unavailable")
            return record(operation, kind, *args)
        with mock.patch.object(self.store, "_record", side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                self.settle()
        self.assertIsNone(tokens.settlement_fence_of(self.store, self.domain, 1))
        self.assertEqual(settlement.status(self.store, self.request)["state"], "not-selected")
        self.assertEqual(self.settle()["state"], "settled")

    def test_collision_stale_assignment_and_foreign_runtime_refuse(self):
        self.session.live_assignment = None
        with self.assertRaises(ContractRefusal):
            self.settle()
        self.session.live_assignment = self.expect()
        changed = dict(self.request, runtime_id="foreign-runtime")
        with self.assertRaises(ContractRefusal):
            self.settle(request=changed)
        self.settle()
        for changed in (dict(self.request, operation_id="second-selection"), dict(self.request, failure_digest="sha256:" + "a" * 64)):
            with self.assertRaises(ContractRefusal):
                self.settle(request=changed)

    def test_old_receipt_never_returns_a_successor_generation(self):
        self.settle()
        later = tokens.acquire(self.store, self.domain, execution="later", operation="later-start")
        self.settle()
        self.assertFalse(tokens.token_of(self.store, self.domain, later["generation"])["returned"])

    def test_callbacks_are_outside_transactions_and_status_has_no_writes(self):
        observe = self.adapter.observe
        def observed(runtime):
            self.assertFalse(self.store._connection.in_transaction)
            return observe(runtime)
        with mock.patch.object(self.adapter, "observe", side_effect=observed):
            self.settle()
        before = self.store._connection.total_changes
        settlement.status(self.store, self.request)
        settlement.status(self.store, self.request)
        self.assertEqual(before, self.store._connection.total_changes)

    def test_surviving_or_unknown_writer_holds(self):
        for answer in (None, [{"helper_identity": "late-helper", "why": "pending"}]):
            with mock.patch.object(self.adapter, "surviving_helpers", return_value=answer):
                self.assertEqual(self.settle()["state"], "held")
        self.assertFalse(tokens.token_of(self.store, self.domain, 1)["returned"])

    def test_unknown_activation_and_missing_preparation_refuse_before_fence(self):
        for owner, name in ((tokens, "settle_activation"), (workspaces, "record_preparation")):
            with self.subTest(cut=name):
                case = StoppedSettlement()
                if name == "record_preparation":
                    # A missing owner read cannot become a positive cessation claim.
                    with mock.patch.object(workspaces, "preparation_completed", return_value=None):
                        with self.assertRaises(ContractRefusal):
                            self.settle()
                    self.assertIsNone(tokens.settlement_fence_of(self.store, self.domain, 1))
                    continue
                try:
                    with mock.patch.object(owner, name, return_value=None):
                        case.setUp()
                    with self.assertRaises(ContractRefusal):
                        case.settle()
                    self.assertIsNone(tokens.settlement_fence_of(case.store, case.domain, 1))
                    self.assertFalse(tokens.token_of(case.store, case.domain, 1)["returned"])
                finally:
                    case.doCleanups()

    def test_fenced_token_still_allows_expiry_revocation_and_manager_cessation(self):
        with mock.patch.object(self.adapter, "observe", side_effect=[{"state": "quiescent", "why": "first"}, {"state": "running", "why": "second"}]):
            self.settle()
        with mock.patch.object(self.store, "_now", return_value="2026-10-28T00:00:00.000Z"):
            self.govern.revoke(self.store, attempts._require_attempt(self.store, ATTEMPT), operation=self.start)
            self.assertTrue(tokens.token_of(self.store, self.domain, 1)["revoked"])
            self.assertEqual(self.settle()["state"], "settled")

    def test_two_real_connections_replay_one_selection(self):
        barrier = threading.Barrier(2)
        results = []
        failures = []
        def run():
            store = None
            try:
                store = ControlStore.open(self.path, incarnation="settlement-concurrent", clock=self.store._now)
                class Observer:
                    calls = 0
                    def observe(inner, runtime):
                        self.assertFalse(store._connection.in_transaction)
                        inner.calls += 1
                        if inner.calls == 1:
                            barrier.wait(timeout=5)
                        return {"state": "quiescent", "why": "deterministic observer"}
                results.append(settlement.settle_stopped(store, self.port, Observer(), self.govern, request=self.request, delivery=self.delivery))
            except BaseException as failure:
                failures.append(failure)
            finally:
                if store is not None:
                    store.close()
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual([result["state"] for result in results], ["settled", "settled"])
        self.assertEqual(results[0]["intent"], results[1]["intent"])
        self.assertEqual(results[0]["receipt"], results[1]["receipt"])

    def test_cancellation_can_still_stop_after_settlement_fence(self):
        with mock.patch.object(self.adapter, "observe", side_effect=[{"state": "quiescent", "why": "first"}, {"state": "running", "why": "second"}]):
            self.settle()
        attempts.request_cancellation(self.store, self.port, Agent(), self.adapter, attempt_id=ATTEMPT)
        self.assertEqual(len(self.adapter.stopped), 1)
        self.assertEqual(self.settle()["state"], "settled")

    def test_fence_wins_over_preflighted_renewal_replay(self):
        tokens.renew(self.store, self.token, execution=ATTEMPT, operation=self.start, expected_revision=0)
        acting = tokens._acting_record
        def interleaved(*args, **kwargs):
            with mock.patch.object(self.adapter, "observe", side_effect=[{"state": "quiescent", "why": "first"}, {"state": "running", "why": "second"}]):
                self.settle()
            return acting(*args, **kwargs)
        with mock.patch.object(tokens, "_acting_record", side_effect=interleaved):
            with self.assertRaises(ContractRefusal):
                tokens.renew(self.store, self.token, execution=ATTEMPT, operation=self.start, expected_revision=0)
        self.assertEqual(tokens.token_of(self.store, self.domain, 1)["revision"], 1)
        self.assertFalse(tokens.effects_permitted(self.store, self.token))

    def test_request_members_and_nominal_capabilities_refuse(self):
        for path in (("operation_id",), ("attempt_id",), ("runtime_id",), ("start_operation_id",), ("schema",), ("failure_digest",), ("assignment",), ("assignment", "work_ref"), ("assignment", "participant"), ("assignment", "generation"), ("assignment", "work_ref", "authority_uuid"), ("assignment", "work_ref", "work_id"), ("token",), ("token", "domain"), ("token", "generation"), ("token", "owner"), ("token", "launch")):
            changed = copy.deepcopy(self.request)
            target = changed
            for member in path[:-1]:
                target = target[member]
            target[path[-1]] = None
            for function in (lambda: self.settle(request=changed), lambda: settlement.status(self.store, changed)):
                with self.subTest(path=path), self.assertRaises(ContractRefusal):
                    function()
        with self.assertRaises(ContractRefusal):
            settlement.failure_digest(object())
        for malformed in (None, True, 0, "1"):
            with self.assertRaises(ContractRefusal):
                tokens.settlement_fence_of(self.store, self.domain, malformed)
        with self.assertRaises(ContractRefusal):
            workspaces.settlement_preparation(self.store, None)
        self.assertEqual(settlement.status(self.store, self.request)["state"], "not-selected")

    def test_inaccessible_output_is_preserved_and_not_inspected(self):
        with mock.patch.object(self.adapter, "observe", side_effect=[{"state": "quiescent", "why": "first"}, {"state": "running", "why": "second"}]):
            self.settle()
        os.chmod(self.roots["workspace"], 0)
        try:
            with mock.patch("os.scandir", side_effect=AssertionError("output inspection")):
                self.assertEqual(self.settle()["state"], "settled")
        finally:
            os.chmod(self.roots["workspace"], 0o700)
        self.assertEqual(self.adapter.normalized, [])

    def test_existing_readonly_store_reports_without_repair(self):
        self.settle()
        reader = ControlStore.open_readonly(self.path, incarnation="settlement-reader", clock=self.store._now)
        try:
            self.assertEqual(settlement.status(reader, self.request)["state"], "settled")
        finally:
            reader.close()

    def test_local_request_and_capability_rules(self):
        for field, value in (("schema", "baton.v12.stopped-settlement-request/999"), ("failure_digest", "sha256:" + "A" * 64), ("failure_digest", "sha256:abc"), ("failure_digest", "md5:" + "a" * 64), ("operation_id", "x" * 513)):
            changed = dict(self.request, **{field: value})
            for call in (lambda: self.settle(request=changed), lambda: settlement.status(self.store, changed)):
                with self.subTest(field=field, value=value), self.assertRaises(ContractRefusal):
                    call()
        with self.assertRaises(ContractRefusal):
            settlement.settle_stopped(self.store, self.port, self.adapter, self.govern, request=self.request, delivery=object())
        with mock.patch.object(self.delivery, "attempt_id", "another-attempt"):
            with self.assertRaises(ContractRefusal):
                self.settle()
        result = settlement.settle_stopped(self.store, self.port, object(), self.govern, request=self.request, delivery=self.delivery)
        self.assertEqual(result["state"], "held")
        self.assertFalse(result["selected"])
        self.assertIsNone(tokens.settlement_fence_of(self.store, self.domain, 1))
        self.store._connection.close()
        for call in (lambda: tokens.settlement_fence_of(self.store, self.domain, 1), lambda: workspaces.settlement_preparation(self.store, ATTEMPT)):
            with self.assertRaises(sqlite3.ProgrammingError):
                call()


class RevokedGenerationReplay(unittest.TestCase):
    """OWNER-REVOKED-REPLAY-20261118.md (W384870 G3; DESIGN DB-7 clarified first).

    After revocation an EXACT same-operation/same-operands retry of a committed
    act answers the committed record and grants nothing; a new act, changed
    operands, a foreign owner, an activation and anything under a settlement
    fence still refuse. Deterministic: one disposable store, no engine.
    """
    EXECUTION, OPERATION, LAUNCH = "attempt-support", "runtime.start:support", "launch:support"

    def setUp(self):
        from .token_support import TokenFixture
        self.fixture = TokenFixture(self)
        self.store = self.fixture.store
        self.domain = self.fixture.domain
        self.held = self.fixture.held(seconds=900)          # 14:00 -> expires 14:15
        self.launch = tokens.journal_launch(self.store, self.held, self.LAUNCH)

    def current(self):
        return tokens.token_of(self.store, self.domain, self.held["generation"])

    def rows(self):
        return self.store._connection.execute(
            "SELECT operation_id, kind, result FROM operations ORDER BY rowid").fetchall()

    def revoked(self, instant="2026-09-26T14:20:00.000Z"):
        """The deadline sweep's first act: the overdue generation is revoked, not replaced."""
        self.fixture.instant = instant
        record = tokens.revoke(self.store, "line-7/workspace", "workspace",
                               execution=self.EXECUTION, operation=self.OPERATION)
        self.assertEqual(record["generation"], self.held["generation"])
        self.assertTrue(self.current()["revoked"])
        return record

    def test_an_exact_launch_replay_after_revocation_answers_the_committed_record_and_changes_nothing(self):
        self.revoked()
        before = [tuple(row) for row in self.rows()]
        state = self.current()
        replay = tokens.journal_launch(self.store, self.held, self.LAUNCH)
        self.assertEqual(replay, self.launch)
        self.assertEqual([tuple(row) for row in self.rows()], before, "a replay writes no row")
        after = self.current()
        self.assertEqual(after, state)
        self.assertTrue(after["revoked"])
        self.assertFalse(after["returned"])
        self.assertEqual((after["generation"], after["expires_at"]), (self.held["generation"], self.held["expires_at"]))
        self.assertIsNone(after["container"])
        self.assertFalse(tokens.effects_permitted(self.store, self.held))
        # and again: a replay of a replay is the same record, still nothing written
        self.assertEqual(tokens.journal_launch(self.store, self.held, self.LAUNCH), self.launch)
        self.assertEqual([tuple(row) for row in self.rows()], before)

    def test_a_new_act_changed_operands_or_a_foreign_owner_still_refuse_after_revocation(self):
        self.revoked()
        before = [tuple(row) for row in self.rows()]
        for name, act, fragment in (
                ("a binding never committed", lambda: tokens.bind_container(self.store, self.held, "container-support", launch=self.LAUNCH), "REVOKED"),
                ("a launch with changed operands", lambda: tokens.journal_launch(self.store, self.held, "launch:another"), "different kind or signature"),
                ("a renewal never committed", lambda: tokens.renew(self.store, self.held, execution=self.EXECUTION, operation=self.OPERATION, expected_revision=0), "REVOKED"),
                ("the committed launch under a foreign owner", lambda: tokens.journal_launch(self.store, dict(self.held, owner="somebody-else"), self.LAUNCH), "different kind or signature"),
                ("the committed launch under another generation", lambda: tokens.journal_launch(self.store, dict(self.held, generation=2), self.LAUNCH), "")):
            with self.subTest(act=name):
                with self.assertRaises(ContractRefusal) as caught:
                    act()
                self.assertIn(fragment, caught.exception.message)
        self.assertEqual([tuple(row) for row in self.rows()], before, "nothing was written by a refused act")
        self.assertFalse(tokens.effects_permitted(self.store, self.held))

    def test_a_committed_renewal_is_not_replayed_after_revocation_and_nothing_extends(self):
        """The smallest correction stops at the acting record. A renewal proves
        ownership in its own PREFLIGHT (`_extended`, before `_acting_record`), so
        an exact renewal retry after revocation refuses there -- the ruling says
        a committed act MAY be answered and selects no renewal change; what it
        requires is that nothing extends, revives or is written, measured here.
        The committed renewal stays readable through `token_of` and verified
        against its decision record (RenewalDecisionRecord)."""
        self.fixture.instant = "2026-09-26T14:10:00.000Z"
        renewed = tokens.renew(self.store, self.held, execution=self.EXECUTION, operation=self.OPERATION, expected_revision=0)
        self.assertEqual((renewed["revision"], renewed["expires_at"]), (1, "2026-09-26T14:25:00.000Z"))
        self.revoked("2026-09-26T14:30:00.000Z")
        before = [tuple(row) for row in self.rows()]
        for revision in (0, 1):
            with self.subTest(expected_revision=revision):
                with self.assertRaises(ContractRefusal) as caught:
                    tokens.renew(self.store, self.held, execution=self.EXECUTION, operation=self.OPERATION, expected_revision=revision)
                self.assertIn("REVOKED", caught.exception.message)
        self.assertEqual([tuple(row) for row in self.rows()], before)
        state = self.current()
        self.assertEqual((state["revision"], state["expires_at"], state["revoked"], state["returned"]),
                         (1, "2026-09-26T14:25:00.000Z", True, False))
        self.assertTrue(state["expired"])
        self.assertFalse(tokens.effects_permitted(self.store, self.held))
        # the committed launch, by contrast, is answered -- the ruled case
        self.assertEqual(tokens.journal_launch(self.store, self.held, self.LAUNCH), self.launch)
        self.assertEqual([tuple(row) for row in self.rows()], before)

    def test_a_revoked_generation_that_was_returned_keeps_every_guard(self):
        """Review 2026-11-18T04:17:54Z [P1], the reviewer's returned-probe as a witness:
        the reclaim revokes first and returns after, so the revocation record outlives
        the return. A RETURNED generation is not the ruled still-held case: its exact
        committed launch and binding refuse as they did, and so does everything else."""
        bound = tokens.bind_container(self.store, self.held, "container-support", launch=self.LAUNCH)
        cessation = {"domain": self.domain, "generation": self.held["generation"], "launch": self.LAUNCH,
                     "container": "container-support", "stopped": True, "helpers": []}
        self.revoked()
        tokens.returned(self.store, self.held, cessation=cessation, reclaiming=True)
        state = self.current()
        self.assertEqual((state["revoked"], state["returned"]), (True, True))
        self.assertIsNone(tokens.settlement_fence_of(self.store, self.domain, self.held["generation"]))
        before = [tuple(row) for row in self.rows()]
        for name, act in (("the committed launch", lambda: tokens.journal_launch(self.store, self.held, self.LAUNCH)),
                          ("the committed binding", lambda: tokens.bind_container(self.store, self.held, "container-support", launch=self.LAUNCH)),
                          ("a renewal", lambda: tokens.renew(self.store, self.held, execution=self.EXECUTION, operation=self.OPERATION, expected_revision=0)),
                          ("an activation", lambda: tokens.admit_activation(self.store, self.held, container="container-support"))):
            with self.subTest(act=name):
                with self.assertRaises(ContractRefusal) as caught:
                    act()
                # `_owning`'s refusal, in its own order: the revocation is read before the
                # return, so the sentence names the withdrawal; what matters is that the
                # branch was not taken and the guard refused
                self.assertEqual(caught.exception.code, "already-terminal")
                self.assertIn("is refused", caught.exception.message)
        self.assertEqual([tuple(row) for row in self.rows()], before)
        self.assertFalse(tokens.effects_permitted(self.store, self.held))
        # and once a REPLACEMENT generation holds the resource, the old one still answers nothing
        newer = self.fixture.held(operation="runtime.start:next", execution="attempt-next", attempt="attempt-next")
        self.assertEqual(newer["generation"], self.held["generation"] + 1)
        for name, act in (("the old committed launch", lambda: tokens.journal_launch(self.store, self.held, self.LAUNCH)),
                          ("the old committed binding", lambda: tokens.bind_container(self.store, self.held, "container-support", launch=self.LAUNCH))):
            with self.subTest(act=name):
                with self.assertRaises(ContractRefusal):
                    act()
        # while the replacement's own acts are untouched by any of this
        launched = tokens.journal_launch(self.store, newer, "launch:next")
        self.assertEqual(launched["generation"], newer["generation"])
        self.assertEqual(tokens.journal_launch(self.store, newer, "launch:next"), launched)
        self.assertTrue(self.current()["revoked"])

    def test_a_revoked_generation_superseded_without_a_return_record_keeps_every_guard(self):
        """The branch's own fourth condition, driven directly: a newer acquisition in
        the domain disqualifies the replay even if the return record were missing."""
        from baton_v12.worker_manager.store import _recorded, manager_signature
        self.revoked()
        self.assertTrue(tokens._revoked_and_still_held(self.store, self.domain, self.held["generation"]))
        self.assertEqual(tokens.journal_launch(self.store, self.held, self.LAUNCH), self.launch)
        # a newer acquisition record alone -- the shape the store holds after a return this test
        # hides from the predicate, so that the fourth condition is what decides
        following = self.held["generation"] + 1
        document = {"domain": self.domain, "generation": following, "owner": "next-owner",
                    "execution": "attempt-next", "operation": "runtime.start:next", "attempt": "attempt-next",
                    "acquired_at": self.fixture.instant, "expires_at": "2026-09-26T15:00:00.000Z", "permission": None}
        self.store._record(tokens._acquired_id(self.domain, following), tokens.ACQUIRED_KIND,
                           manager_signature(tokens.ACQUIRED_KIND, document), "committed", _recorded(document), None)
        with mock.patch.object(tokens, "_returned_id", side_effect=lambda domain, generation: f"hidden:{domain}:{generation}"):
            self.assertFalse(tokens._revoked_and_still_held(self.store, self.domain, self.held["generation"]))
            with self.assertRaises(ContractRefusal) as caught:
                tokens.journal_launch(self.store, self.held, self.LAUNCH)
            self.assertIn("REVOKED", caught.exception.message)

    def test_the_settlement_fence_still_refuses_an_exact_replay(self):
        self.revoked()
        self.store._connection.execute("BEGIN IMMEDIATE")
        tokens._fence_settlement(self.store, self.held, "release")
        self.store._connection.execute("COMMIT")
        self.assertIsNotNone(tokens.settlement_fence_of(self.store, self.domain, self.held["generation"]))
        for name, act in (("the committed launch", lambda: tokens.journal_launch(self.store, self.held, self.LAUNCH)),
                          ("a binding", lambda: tokens.bind_container(self.store, self.held, "container-support", launch=self.LAUNCH)),
                          ("a renewal", lambda: tokens.renew(self.store, self.held, execution=self.EXECUTION, operation=self.OPERATION, expected_revision=0))):
            with self.subTest(act=name):
                with self.assertRaises(ContractRefusal) as caught:
                    act()
                self.assertIn("fenced for stopped-execution settlement", caught.exception.message)

    def test_expiry_of_the_revoked_generation_grants_nothing_and_a_competitor_still_waits(self):
        self.revoked()
        self.fixture.instant = "2026-09-26T16:00:00.000Z"
        self.assertEqual(tokens.journal_launch(self.store, self.held, self.LAUNCH), self.launch)
        state = self.current()
        self.assertTrue(state["expired"] and state["revoked"] and not state["returned"])
        self.assertFalse(tokens.effects_permitted(self.store, self.held))
        with self.assertRaises(ContractRefusal):
            tokens.acquire(self.store, self.domain, operation="competitor", execution="other")
        self.assertEqual(self.current()["generation"], self.held["generation"])

    def test_a_bound_generations_activation_still_refuses_after_revocation(self):
        """Caller inspection, measured: `maintenance` starts through launch -> bind ->
        admit_activation; a replayed launch and a replayed binding answer their records,
        and the activation -- the act that would authorize the engine -- refuses."""
        bound = tokens.bind_container(self.store, self.held, "container-support", launch=self.LAUNCH)
        self.revoked()
        before = [tuple(row) for row in self.rows()]
        self.assertEqual(tokens.journal_launch(self.store, self.held, self.LAUNCH), self.launch)
        self.assertEqual(tokens.bind_container(self.store, self.held, "container-support", launch=self.LAUNCH), bound)
        with self.assertRaises(ContractRefusal) as caught:
            tokens.admit_activation(self.store, self.held, container="container-support")
        self.assertIn("REVOKED", caught.exception.message)
        self.assertEqual([tuple(row) for row in self.rows()], before)
        self.assertFalse(tokens.effects_permitted(self.store, self.held))


class RenewalDecisionRecord(unittest.TestCase):
    """Owner selection 2026-11-17 (RENEWAL-DECISION.md option A), review 2026-10-31T03:05:05Z P1.

    The renewal REQUEST keeps its identity, signed operands and lost-reply replay; the
    decided instants are a self-signed DECISION record written in the same transaction.
    Every reader and every replay verifies the request against its decision.
    """
    EXECUTION, OPERATION = "attempt-support", "runtime.start:support"

    def setUp(self):
        from .token_support import TokenFixture
        self.fixture = TokenFixture(self)
        self.store = self.fixture.store
        self.held = self.fixture.held(seconds=900)
        self.fixture.instant = "2026-09-26T14:10:00.000Z"

    def renew(self, revision=0):
        return tokens.renew(self.store, self.held, execution=self.EXECUTION, operation=self.OPERATION,
                            expected_revision=revision)

    def current(self):
        return tokens.token_of(self.store, self.fixture.domain, self.held["generation"])

    def rows(self, kind):
        return self.store._connection.execute(
            "SELECT operation_id, signature, result FROM operations WHERE kind = ? ORDER BY rowid", (kind,)).fetchall()

    def rewrite(self, kind, **changes):
        row = self.rows(kind)[0]
        document = json.loads(row["result"])
        document.update(changes)
        self.store._connection.execute("UPDATE operations SET result = ? WHERE operation_id = ?",
                                       (json.dumps(document, sort_keys=True), row["operation_id"]))

    def every_reader_refuses(self, fragment):
        """token_of, the direct renew retry (replay) and an owner-gated act all refuse with `fragment`."""
        for name, act in (("token_of", self.current), ("renew retry", lambda: self.renew(0)),
                          ("journal_launch through _owning", lambda: tokens.journal_launch(self.store, self.held, "launch:probe"))):
            with self.subTest(reader=name):
                with self.assertRaises(ContractRefusal) as caught:
                    act()
                self.assertIn(fragment, caught.exception.message)

    def test_an_honest_renewal_writes_request_and_decision_together_and_reads_through_both(self):
        first = self.renew(0)
        requests, decisions = self.rows(tokens.RENEWED_KIND), self.rows(tokens.RENEWAL_DECIDED_KIND)
        self.assertEqual((len(requests), len(decisions)), (1, 1))
        decision = json.loads(decisions[0]["result"])
        self.assertEqual(decision, json.loads(decisions[0]["signature"])["operands"], "the decision IS its signed operands")
        self.assertEqual(decision, {"version": tokens.TOKEN_VERSION, "domain": self.fixture.domain, "generation": 1,
                                    "revision": 1, "renewed_at": "2026-09-26T14:10:00.000Z",
                                    "expires_at": "2026-09-26T14:25:00.000Z"})
        self.assertNotIn("renewed_at", json.loads(requests[0]["signature"])["operands"], "the request signs the request, not the clock")
        self.assertEqual((first["expires_at"], first["renewed_at"]), (decision["expires_at"], decision["renewed_at"]))
        answer = self.current()
        self.assertEqual((answer["revision"], answer["expires_at"], answer["renewed_at"], answer["expired"]),
                         (1, decision["expires_at"], decision["renewed_at"], False))
        self.fixture.instant = "2026-09-26T14:25:00.000Z"
        self.assertTrue(self.current()["expired"])

    def test_a_lost_reply_replays_the_same_renewal_under_another_clock_without_a_second_decision(self):
        first = self.renew(0)
        self.fixture.instant = "2026-09-26T14:13:00.000Z"
        self.assertEqual(self.renew(0), first)
        self.assertEqual((len(self.rows(tokens.RENEWED_KIND)), len(self.rows(tokens.RENEWAL_DECIDED_KIND))), (1, 1))
        self.assertEqual(self.current()["revision"], 1)
        with self.assertRaises(ContractRefusal):
            self.renew(5)  # a revision ahead of the state is refused, not decided

    def test_a_rewritten_request_deadline_refuses_at_every_reader_and_replay(self):
        self.renew(0)
        self.fixture.instant = "2030-01-01T00:00:00.000Z"
        self.assertTrue(self.current()["expired"], "honest: expired")
        self.rewrite(tokens.RENEWED_KIND, expires_at="2099-01-01T00:00:00.000Z")
        self.every_reader_refuses("changed after the renewal was decided")

    def test_a_rewritten_request_renewed_at_refuses_too(self):
        self.renew(0)
        self.rewrite(tokens.RENEWED_KIND, renewed_at="2026-09-26T14:11:00.000Z")
        self.every_reader_refuses("changed after the renewal was decided")

    def test_a_corrupted_decision_refuses(self):
        self.renew(0)
        self.rewrite(tokens.RENEWAL_DECIDED_KIND, expires_at="2099-01-01T00:00:00.000Z")
        self.every_reader_refuses("signed operands")

    def test_a_renewal_without_a_decision_record_is_refused_not_adopted(self):
        """Every renewal committed before this correction looks like this: fail closed, no adoption."""
        self.renew(0)
        self.store._connection.execute("DELETE FROM operations WHERE kind = ?", (tokens.RENEWAL_DECIDED_KIND,))
        self.every_reader_refuses("no committed decision record")
        self.assertEqual(len(self.rows(tokens.RENEWAL_DECIDED_KIND)), 0, "nothing wrote a decision from the old bytes")

    def test_a_decision_about_another_renewal_does_not_verify_this_one(self):
        from baton_v12.worker_manager.store import _recorded, manager_signature
        self.renew(0)
        identity = tokens._renewal_decision_id(self.fixture.domain, 1, 1)
        self.store._connection.execute("DELETE FROM operations WHERE operation_id = ?", (identity,))
        for member, value in (("revision", 2), ("generation", 2), ("domain", "workspace:line-8/workspace")):
            with self.subTest(member=member):
                other = {"version": tokens.TOKEN_VERSION, "domain": self.fixture.domain, "generation": 1, "revision": 1,
                         "renewed_at": "2026-09-26T14:10:00.000Z", "expires_at": "2026-09-26T14:25:00.000Z", member: value}
                self.store._record(identity, tokens.RENEWAL_DECIDED_KIND, manager_signature(tokens.RENEWAL_DECIDED_KIND, other),
                                   "committed", _recorded(other), None)
                self.every_reader_refuses("a decision about another renewal")
                self.store._connection.execute("DELETE FROM operations WHERE operation_id = ?", (identity,))

    def test_a_fault_after_the_decision_rolls_both_halves_back(self):
        original = ControlStore._record

        def failing(self_store, operation_id, kind, *rest):
            if kind == tokens.RENEWED_KIND:
                raise RuntimeError("the request row could not be written")
            return original(self_store, operation_id, kind, *rest)
        with mock.patch.object(ControlStore, "_record", failing):
            with self.assertRaises(RuntimeError):
                self.renew(0)
        self.assertEqual((len(self.rows(tokens.RENEWED_KIND)), len(self.rows(tokens.RENEWAL_DECIDED_KIND))), (0, 0),
                         "neither half survives the rolled-back transaction")
        self.assertEqual(self.current()["revision"], 0)
        self.assertEqual(self.renew(0)["revision"], 1, "the next honest renewal is the first")
        self.assertEqual((len(self.rows(tokens.RENEWED_KIND)), len(self.rows(tokens.RENEWAL_DECIDED_KIND))), (1, 1))

    def test_the_expiry_judgement_reads_the_verified_renewal(self):
        """`_judge_expired` correlates against the renewed deadline; a corrupted renewal cannot feed it."""
        self.renew(0)
        self.rewrite(tokens.RENEWED_KIND, expires_at="2099-01-01T00:00:00.000Z")
        self.fixture.instant = "2030-01-01T00:00:00.000Z"
        with self.assertRaises(ContractRefusal) as caught:
            self.renew(1)
        self.assertIn("changed after the renewal was decided", caught.exception.message)
        self.assertEqual(self.rows(tokens.EXPIRED_KIND), [], "no expiry judgement was written from an unverifiable deadline")


class PhysicalMountReservations(AttemptCase):
    """Real durable owner with host filesystem aliases; no engine execution."""
    def test_nested_home_and_readonly_file_share_one_attempt_but_fence_other_attempts(self):
        from pathlib import Path
        from baton_v12.worker_manager import mount_reservations as reservations
        home = Path(self._root.name, 'home')
        home.mkdir(); (home / '.claude').mkdir()
        source = Path(self._root.name, 'synthetic-credential')
        source.touch()
        argv = ['docker', 'create', '--mount', f'type=bind,source={home},target=/home,readonly=false',
                '--mount', f'type=bind,source={home}/.claude,target=/home/.claude,readonly=false',
                '--mount', f'type=bind,source={source},target=/home/.claude/.credentials.json,readonly=true']
        mounts = reservations.vector_mounts(argv)
        first = reservations.reserve(self.store, 'first', mounts, phase='launch')
        self.assertEqual(len(first['domains']), 3)
        self.assertFalse(first['domains'][2]['writable'])
        self.assertEqual(reservations.reserve(self.store, 'first', mounts, phase='launch'), first)
        # A read-only file does not reserve the entire containing directory.
        other = Path(self._root.name, 'other-file'); other.touch()
        reservations.reserve(self.store, 'other', [dict(source=str(other), target='/file', writable=True)], phase='launch')
        alias = Path(self._root.name, 'alias'); alias.symlink_to(home, target_is_directory=True)
        with self.assertRaisesRegex(ContractRefusal, 'overlaps'):
            reservations.reserve(self.store, 'second', [dict(source=str(alias / '.claude'), target='/home', writable=True)], phase='launch')
        with self.assertRaisesRegex(ContractRefusal, 'overlaps'):
            reservations.reserve(self.store, 'second', [dict(source=str(source), target='/file', writable=True)], phase='launch')
        reservations.reserve(self.store, 'reader', [dict(source=str(source), target='/file', writable=False)], phase='launch')
        reservations.release(self.store, 'first', dict(assignment_id='first', allocation_state='released'))
        with self.assertRaisesRegex(ContractRefusal, 'released'):
            reservations.reserve(self.store, 'first', mounts, phase='launch')
        reservations.reserve(self.store, 'second', [dict(source=str(alias), target='/home', writable=True)], phase='launch')

    def test_missing_tail_and_changed_alias_refuse_replay(self):
        from pathlib import Path
        from baton_v12.worker_manager import mount_reservations as reservations
        parent = Path(self._root.name, 'parent'); parent.mkdir()
        mounts = [dict(source=str(parent / 'missing'), target='/home', writable=True)]
        reservations.reserve(self.store, 'first', mounts, phase='preparation')
        with self.assertRaisesRegex(ContractRefusal, 'overlaps'):
            reservations.reserve(self.store, 'second', [dict(source=str(parent), target='/home', writable=True)], phase='launch')
        (parent / 'missing').symlink_to(self.storage, target_is_directory=True)
        with self.assertRaises(ContractRefusal):
            reservations.reserve(self.store, 'first', mounts, phase='preparation')

    def test_two_connections_race_for_one_physical_domain_and_disjoint_progress(self):
        from pathlib import Path
        from baton_v12.worker_manager import mount_reservations as reservations
        from tests.manager.test_offers import NOW
        root = Path(self._root.name, 'contended'); root.mkdir()
        barrier = threading.Barrier(2)
        results = []
        database = self.store.database
        def compete(attempt):
            with ControlStore.open(database, incarnation=attempt, clock=lambda: NOW) as store:
                barrier.wait(timeout=5)
                try:
                    reservations.reserve(store, attempt, [dict(source=str(root), target='/home', writable=True)], phase='launch')
                    results.append('reserved')
                except ContractRefusal:
                    results.append('held')
        callers = [threading.Thread(target=compete, args=(name,)) for name in ('one', 'two')]
        for caller in callers:
            caller.start()
        for caller in callers:
            caller.join(timeout=10)
            self.assertFalse(caller.is_alive())
        self.assertEqual(sorted(results), ['held', 'reserved'])
        # Reopen after an uncertain launch; the durable reservation still holds.
        with ControlStore.open(database, incarnation='restart', clock=lambda: NOW) as store:
            with self.assertRaises(ContractRefusal):
                reservations.reserve(store, 'three', [dict(source=str(root), target='/home', writable=True)], phase='launch')
            reservations.reserve(store, 'disjoint', [dict(source=str(root.parent / 'other'), target='/home', writable=True)], phase='launch')

    def test_unknown_access_and_worker_endpoint_override_refuse(self):
        from baton_v12.worker_manager import mount_reservations as reservations
        for argv in (['docker', 'create', '--env', 'DOCKER_HOST=unix:///socket'],
                     ['docker', 'create', '--mount', 'type=bind,source=/a,target=/b']):
            with self.subTest(argv=argv), self.assertRaises(ContractRefusal):
                reservations.vector_mounts(argv)


class TrustScopedWriterProof(AttemptCase):
    """Simulated daemon projections; real physical resolution and classifier."""
    def setUp(self):
        super().setUp()
        from pathlib import Path
        from types import SimpleNamespace
        from baton_v12.worker_manager import writer_trust, oci
        self.trust = writer_trust
        self.root = Path(self._root.name)
        self.protected = self.root / 'protected'; self.protected.mkdir()
        self.socket = self.root / 'socket'; self.socket.touch()
        self.runtime = 'a' * 64
        self.mounts = []
        self.labels = {}
        self.volume = None
        self.config = dict(endpoints=[dict(socket=str(self.socket), engine_id='engine')], managed_roots={'fixture': [str(self.protected)]})
        self.metadata = SimpleNamespace(observe=lambda config: dict(configuration='simulated', sockets=[]), path=lambda path: None)
        self.adapter = SimpleNamespace(engine='docker', run=self.engine, writer_instance='fixture')
        self.adapter._local_option_regions = lambda name, options: oci.OciAdapter._local_option_regions(self.adapter, name, options)

    def engine(self, argv, **kwargs):
        template = argv[-1]
        if argv[1] == 'context':
            value = 'unix://' + str(self.socket)
        elif 'info' in argv:
            value = [] if template == '{{json .SecurityOptions}}' else 'engine' if template == '{{json .ID}}' else str(self.root / 'engine')
        elif 'ps' in argv:
            return dict(status=0, stdout=self.runtime + '\n', stderr='')
        elif 'volume' in argv:
            value = self.volume
        elif template == '{{json .Config.Labels}}':
            value = self.labels
        else:
            value = self.mounts
        return dict(status=0, stdout=json.dumps(value), stderr='')

    def proof(self):
        return self.trust.Proof(self.adapter, self.config, self.metadata).observe([str(self.protected)])

    def test_conventional_context_alias_requires_physical_match_to_primary_pin(self):
        self.config['endpoints'][0]['socket'] = '/run/docker.sock'
        alias = '/var/run/docker.sock'
        host = 'unix://' + alias
        realpath = os.path.realpath

        def resolve(path, **kwargs):
            if path == alias:
                self.assertTrue(kwargs['strict'])
                return destination
            return realpath(path, **kwargs)

        def engine(argv, **kwargs):
            if argv[1] == 'context':
                return dict(status=0, stdout=json.dumps(host), stderr='')
            self.assertEqual(argv[1:3], ['--host', 'unix:///run/docker.sock'])
            return self.engine(argv, **kwargs)

        destination = '/run/docker.sock'
        with mock.patch.object(self.trust.os.path, 'realpath', side_effect=resolve), mock.patch.object(self.adapter, 'run', side_effect=engine), mock.patch.object(self.trust, 'prospective_regions', side_effect=lambda path: [('fixture-device', path)]):
            self.assertEqual(self.proof()['outcome'], 'absent')
            destination = '/run/other.sock'
            with self.assertRaises(ContractRefusal):
                self.proof()
            destination = '/run/docker.sock'
            for host in ('unix:///run/other.sock', 'tcp://localhost:2375', 'unix:///elsewhere/docker.sock'):
                with self.subTest(host=host), self.assertRaises(ContractRefusal):
                    self.proof()

    def test_bind_aliases_both_directions_missing_tails_and_readonly(self):
        alias = self.root / 'alias'; alias.symlink_to(self.protected, target_is_directory=True)
        for path in (self.protected, self.root, self.protected / 'missing', alias / 'missing'):
            self.mounts = [dict(Type='bind', Source=str(path), RW=True)]
            with self.subTest(path=str(path)), self.assertRaisesRegex(ContractRefusal, 'writer-present|socket'):
                self.proof()
            self.mounts[0]['RW'] = False
            if path != self.root:  # parent also exposes the engine socket
                self.assertEqual(self.proof()['outcome'], 'absent')

    def test_socket_exposure_readonly_parent_and_alias_hold(self):
        alias = self.root / 'socket-alias'; alias.symlink_to(self.socket)
        hardlink = self.root / 'hardlink'; os.link(self.socket, hardlink)
        for path in (self.socket, self.root, alias, hardlink):
            self.mounts = [dict(Type='bind', Source=str(path), RW=False)]
            with self.subTest(path=str(path)), self.assertRaisesRegex(ContractRefusal, 'socket'):
                self.proof()

    def test_unlabelled_denied_ancestry_classifies_but_baton_never_exempts(self):
        self.mounts = [dict(Type='bind', Source='/root/denied/source', RW=True)]
        real = self.trust.prospective_regions
        def resolve(path):
            if path == '/root/denied/source':
                raise ContractRefusal('refused', 'precondition', 'simulated denied source')
            return real(path)
        with mock.patch.object(self.trust, 'prospective_regions', side_effect=resolve), mock.patch.object(self.trust, 'inaccessible', return_value=dict(kind='administrator-controlled', depth=2, owner=0)):
            self.assertEqual(self.proof()['classifications'][0]['container'], self.runtime)
            self.labels = {'baton.v12.runtime_attempt_id': 'lost-create'}
            with self.assertRaises(ContractRefusal):
                self.proof()

    def test_volume_devices_not_names_and_inconsistent_options_hold(self):
        point = str(self.root / 'engine/volumes/vol/_data')
        self.mounts = [dict(Type='volume', Name='vol', Source=point, RW=True)]
        self.volume = dict(Driver='local', Labels=None, Mountpoint=point, Options=dict(type='none', o='bind', device=str(self.protected)))
        with self.assertRaisesRegex(ContractRefusal, 'writer-present'):
            self.proof()
        for changed in (dict(Driver='plugin'), dict(Options=dict(type='tmpfs', o='bind', device=str(self.protected))), dict(Mountpoint='/different')):
            original = self.volume.copy(); self.volume.update(changed)
            with self.subTest(changed=changed), self.assertRaises(ContractRefusal):
                self.proof()
            self.volume = original
        self.volume['Options'] = dict(type='tmpfs', device='tmpfs', o='nosuid')
        self.assertEqual(self.proof()['outcome'], 'absent')

    def test_unrelated_running_and_stopped_named_and_anonymous_volumes_are_skipped(self):
        # ps --all deliberately includes both states; neither state grants an exemption.
        containers = {'b' * 64: 'running', 'c' * 64: 'exited'}
        original_engine = self.engine
        def engine(argv, **kwargs):
            if 'ps' in argv:
                self.assertIn('--all', argv)
                return dict(status=0, stdout=''.join(runtime + '\n' for runtime in containers), stderr='')
            return original_engine(argv, **kwargs)
        for name in ('d' * 64, 'unrelated-database'):
            with self.subTest(volume=name):
                point = str(self.root / 'engine' / 'volumes' / name / '_data')
                self.mounts = [dict(Type='volume', Name=name, Source=point, RW=True)]
                self.volume = dict(Driver='local', Mountpoint=point, Options=None, Labels=None)
                # Qualifying an unrelated filesystem used to fail the whole proof.
                def path(source):
                    if source == point:
                        self.trust.unknown()
                with mock.patch.object(self.metadata, 'path', side_effect=path), mock.patch.object(self.adapter, 'run', side_effect=engine):
                    proof = self.proof()
                self.assertEqual(proof['outcome'], 'absent')
                self.assertEqual(proof['skipped_containers'], list(containers))
                self.assertEqual(proof['classifications'], [])

    def test_unrelated_bind_skips_filesystem_qualification_but_owned_mounts_do_not(self):
        source = str(self.root / 'unrelated')
        self.mounts = [dict(Type='bind', Source=source, RW=True)]
        def path(value):
            if value == source:
                self.trust.unknown()
        with mock.patch.object(self.metadata, 'path', side_effect=path):
            self.labels = {'org.example.service': 'database'}
            self.assertEqual(self.proof()['skipped_containers'], [self.runtime])
            self.labels = {'baton.v12.any-label': 'unknown'}
            with self.assertRaises(ContractRefusal):
                self.proof()

    def test_baton_volume_labels_prevent_skip_even_on_unlabelled_container(self):
        point = str(self.root / 'engine/volumes/vol/_data')
        self.mounts = [dict(Type='volume', Name='vol', Source=point, RW=True)]
        self.volume = dict(Driver='local', Mountpoint=point, Options=None, Labels={'baton.v12.owner': 'unknown'})
        def path(source):
            if source == point:
                self.trust.unknown()
        with mock.patch.object(self.metadata, 'path', side_effect=path), self.assertRaises(ContractRefusal):
            self.proof()
        self.volume['Labels'] = {'org.example.owner': 'database'}
        self.assertEqual(self.proof()['skipped_containers'], [self.runtime])

    def test_unlabelled_mounts_of_other_managed_roots_still_refuse(self):
        # Instance, repository, workspace, launch and credential roots may extend
        # beyond the single attempt root passed to observe().
        for kind in ('instance', 'repos', 'workspaces', 'launch', 'credentials'):
            root = self.root / kind
            root.mkdir()
            self.config['managed_roots'][kind] = [str(root)]
            for volume in (False, True):
                with self.subTest(kind=kind, volume=volume):
                    if volume:
                        point = str(self.root / 'engine/volumes/vol/_data')
                        self.mounts = [dict(Type='volume', Name='vol', Source=point, RW=True)]
                        self.volume = dict(Driver='local', Mountpoint=point, Labels=None, Options=dict(type='none', o='bind', device=str(root)))
                    else:
                        self.mounts = [dict(Type='bind', Source=str(root), RW=True)]
                    with self.assertRaisesRegex(ContractRefusal, 'writer-present'):
                        self.proof()

    def test_unlabelled_volume_unknown_or_unreadable_inspect_still_refuses(self):
        point = str(self.root / 'engine/volumes/vol/_data')
        self.mounts = [dict(Type='volume', Name='vol', Source=point, RW=True)]
        for volume in (None, dict(Driver='plugin', Mountpoint=point, Options=None, Labels=None),
                       dict(Driver='local', Mountpoint=point, Options=None),
                       dict(Driver='local', Mountpoint=point, Options=None, Labels=['invalid'])):
            self.volume = volume
            with self.subTest(volume=volume), self.assertRaises(ContractRefusal):
                self.proof()
        original_engine = self.engine
        def engine(argv, **kwargs):
            if 'volume' in argv:
                return dict(status=1, stdout='', stderr='unreadable')
            return original_engine(argv, **kwargs)
        with mock.patch.object(self.adapter, 'run', side_effect=engine), self.assertRaises(ContractRefusal):
            self.proof()

    def test_changed_metadata_partial_inventory_and_unknown_access_hold(self):
        with mock.patch.object(self.metadata, 'observe', side_effect=[dict(version=1), dict(version=2)]), self.assertRaises(ContractRefusal):
            self.proof()
        self.mounts = [dict(Type='bind', Source=str(self.protected), RW='false')]
        with self.assertRaises(ContractRefusal):
            self.proof()
        with mock.patch.object(self.adapter, 'run', return_value=dict(status=1, stdout='', stderr='untrusted raw error')), self.assertRaises(ContractRefusal) as caught:
            self.proof()
        self.assertNotIn('raw error', str(caught.exception))

    def test_changed_manifest_and_unconfigured_instance_roots_hold(self):
        from baton_v12.worker_manager import mount_reservations
        from baton_v12.contracts import digest
        mount_reservations.enable(self.store, dict(path='/selected', digest=digest(self.config), instance='fixture'))
        with mock.patch.object(self.trust, 'load', return_value=self.config):
            self.assertEqual(self.trust.checked('/selected', self.store), self.config)
        changed = dict(self.config, managed_roots={'different-instance': [str(self.root)]})
        with mock.patch.object(self.trust, 'load', return_value=changed), self.assertRaises(ContractRefusal):
            self.trust.checked('/selected', self.store)
        self.config['managed_roots'] = {'fixture': [str(self.root / 'unrelated')]}
        with self.assertRaises(ContractRefusal):
            self.proof()

    def test_access_acl_mask_and_unknown_account_are_not_group_names(self):
        from types import SimpleNamespace
        info = SimpleNamespace(st_uid=0, st_gid=90, st_mode=0o660)
        entries = ((1, 6, 0), (2, 6, 200), (4, 6, 0), (16, 4, 0), (32, 0, 0))
        self.assertEqual(self.trust.access(info, entries, 200, set()), 4)
        self.assertEqual(self.trust.access(info, (), 201, {90}), 6)
        self.assertEqual(self.trust.access(info, (), 201, {91}), 0)

    def test_ancestry_checks_root_every_component_acl_and_first_denied_stat(self):
        from types import SimpleNamespace
        import stat
        seen = []
        def info(path):
            seen.append(path)
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0, st_gid=0, st_dev=1, st_ino=2)
        with mock.patch.object(self.trust.os, 'lstat', side_effect=info), mock.patch.object(self.trust, 'acl', return_value=()), mock.patch.object(self.trust.os, 'access', side_effect=lambda path, *a, **kw: path != '/trusted/denied'), mock.patch.object(self.trust, '_regions', return_value=[]):
            self.assertEqual(self.trust.inaccessible('/trusted/denied/hidden', [])['depth'], 2)
            self.assertIn('/', seen)
            self.assertNotIn('/trusted/denied/hidden', seen)
        for mode, uid, acl_entries in ((0o722, 0, ()), (0o700, 42, ()), (0o700, 0, ((2, 2, 42), (16, 2, 0)))):
            with self.subTest(mode=mode, uid=uid), mock.patch.object(self.trust.os, 'lstat', return_value=SimpleNamespace(st_mode=stat.S_IFDIR | mode, st_uid=uid)), mock.patch.object(self.trust, 'acl', return_value=acl_entries), self.assertRaises(ContractRefusal):
                self.trust.inaccessible('/trusted/denied/hidden', [])


class LinuxSocketTrust(unittest.TestCase):
    """Projected Linux metadata simulation; no actual host permissions touched."""
    def setUp(self):
        import stat
        from types import SimpleNamespace
        from baton_v12.worker_manager import writer_trust
        self.trust = writer_trust
        self.config = dict(profile=writer_trust.PROFILE, endpoints=[dict(socket='/run/docker.sock', pid=3, uid=0, gid=90, mode=0o660)], trusted_uids=[0, 1000])
        self.files = {
            '/etc/nsswitch.conf': 'passwd: files\ngroup: files\n',
            '/proc/sys/fs/protected_hardlinks': '1\n',
            '/proc/1/status': 'Name:\tsystemd\nUid:\t0 0 0 0\nGid:\t0 0 0 0\nGroups:\t0\n',
            '/proc/2/status': 'Name:\tmanager\nUid:\t1000 1000 1000 1000\nGid:\t1000 1000 1000 1000\nGroups:\t90 1000\n',
            '/proc/net/unix': 'header\n0: 2 0 00010000 0001 01 101 /run/docker.sock\n',
            '/proc/net/tcp': 'header\n', '/proc/net/tcp6': 'header\n'}
        # Synthetic projections shaped like stock docker-ce/systemd output;
        # not a capture or qualification of this worker's host.
        for who in ('self', '1', '3'):
            self.files['/proc/' + who + '/mountinfo'] = '29 1 8:1 / / rw,relatime - ext4 /dev/sda1 rw\n30 29 0:27 / /run rw,nosuid - tmpfs tmpfs rw\n'
            self.files['/proc/' + who + '/uid_map'] = '         0          0 4294967295\n'
        self.files['/proc/3/status'] = self.files['/proc/1/status'].replace('systemd', 'dockerd')
        self.files['/etc/docker/daemon.json'] = '{}'
        self.service = 'MainPID=3\nActiveState=active\nSubState=running\nExecStart={ path=/usr/bin/dockerd ; argv[]=/usr/bin/dockerd -H fd:// --containerd=/run/containerd/containerd.sock ; ignore_errors=no ; start_time=n/a ; }\n'
        self.socket_unit = 'Listen=/run/docker.sock (Stream)\nActiveState=active\nSubState=listening\n'
        self.accounts = 'root:x:0:0::/:/bin/sh\nmanager:x:1000:1000::/:/bin/sh\n'
        self.groups = 'root:x:0:root\ndocker:x:90:manager\nmanager:x:1000:\n'
        self.info = SimpleNamespace(st_uid=0, st_gid=90, st_mode=stat.S_IFSOCK | 0o660, st_ino=88, st_dev=1)
        self.enterContext(mock.patch.object(writer_trust, '_read', side_effect=lambda path, *args: self.files[path]))
        self.enterContext(mock.patch.object(writer_trust, '_command', side_effect=lambda argv: self.accounts if argv[-1] == 'passwd' else self.groups if argv[-1] == 'group' else self.initgroups(argv[-1]) if argv[1] == 'initgroups' else self.service if argv[2] == 'docker.service' else self.socket_unit))
        self.enterContext(mock.patch.object(writer_trust.os, 'listdir', side_effect=lambda path: ['1', '2', '3'] if path == '/proc' else self.fail('ptrace-gated descriptor enumeration')))
        self.enterContext(mock.patch.object(writer_trust.os, 'readlink', side_effect=AssertionError('ptrace-gated readlink')))
        self.real_stat = os.stat
        self.enterContext(mock.patch.object(writer_trust.os, 'stat', side_effect=lambda path, *a, **kw: self.info if str(path).startswith(('/proc/', '/run/')) else self.real_stat(path, *a, **kw)))
        self.enterContext(mock.patch.object(writer_trust, 'acl', return_value=()))
        self.enterContext(mock.patch.object(writer_trust, 'protected_ancestor', return_value=self.info))
        realpath = os.path.realpath
        self.enterContext(mock.patch.object(writer_trust.os.path, 'realpath', side_effect=lambda path, **kw: path.replace('/var/run/', '/run/', 1) if path.startswith(('/run/', '/var/run/')) else realpath(path, **kw)))
        self.enterContext(mock.patch.dict(os.environ, {}, clear=True))

    def initgroups(self, name):
        primary = next(row.split(':')[3] for row in self.accounts.splitlines() if row.split(':')[0] == name)
        gids = {primary} | {row.split(':')[2] for row in self.groups.splitlines() if name in row.split(':')[3].split(',')}
        return name + ' ' + ' '.join(sorted(gids)) + '\n'

    def observe(self):
        return self.trust.LinuxMetadata().observe(self.config)

    def test_glibc_initgroups_omits_primary_gid_and_still_observes(self):
        # Recorded stock glibc shape: only supplementary gids, possibly none.
        def supplementary(name):
            primary = next(row.split(':')[3] for row in self.accounts.splitlines() if row.split(':')[0] == name)
            gids = {row.split(':')[2] for row in self.groups.splitlines() if name in row.split(':')[3].split(',')} - {primary}
            return ' '.join([name] + sorted(gids)) + '\n'
        with mock.patch.object(self, 'initgroups', side_effect=supplementary):
            self.assertIn('context', self.observe())

    def test_docker_netns_nsfs_mount_still_observes(self):
        # Recorded Docker network namespace bind shape, not a live engine test.
        line = '638 30 0:4 net:[4026533111] /run/docker/netns/df072945dafd rw shared:332 - nsfs nsfs rw\n'
        for who in ('self', '1', '3'):
            self.files['/proc/' + who + '/mountinfo'] += line
        self.assertIn('context', self.observe())

    def test_nsfs_root_is_only_accepted_for_nsfs_and_valid_identity(self):
        for kind, root in (('tmpfs', 'net:[4026533111]'), ('nsfs', 'net:[unknown]'), ('nsfs', 'net:4026533111')):
            with self.subTest(kind=kind, root=root):
                mounts = {path: value + f'639 30 0:4 {root} /run/odd rw - {kind} {kind} rw\n' for path, value in self.files.items() if path.endswith('/mountinfo')}
                with mock.patch.dict(self.files, mounts), self.assertRaises(ContractRefusal):
                    self.observe()

    def test_unpinned_process_disappearing_during_scan_is_harmless(self):
        def read(path, *args):
            if path == '/proc/2/status':
                raise FileNotFoundError(path)
            return self.files[path]
        with mock.patch.object(self.trust, '_read', side_effect=read):
            self.assertIn('context', self.observe())

    def test_pinned_process_missing_or_scan_permission_failure_holds(self):
        for pid, error in (('3', FileNotFoundError), ('3', PermissionError), ('2', PermissionError)):
            with self.subTest(pid=pid, error=error):
                def read(path, *args):
                    if path == '/proc/' + pid + '/status':
                        raise error(path)
                    return self.files[path]
                with mock.patch.object(self.trust, '_read', side_effect=read), self.assertRaises(ContractRefusal):
                    self.observe()

    def test_complete_local_accounts_effective_memberships_and_unix_listener(self):
        proof = self.observe()
        self.assertEqual(proof['sockets'][0]['uid'], 0)
        self.assertNotIn('/run/docker.sock', json.dumps(proof))

    def test_untrusted_primary_supplementary_and_retained_process_memberships_hold(self):
        for cause in ('primary', 'supplementary', 'process'):
            with self.subTest(cause=cause):
                original = self.accounts, self.groups, self.files['/proc/2/status']
                if cause == 'primary':
                    self.accounts += 'worker:x:2000:90::/:/usr/sbin/nologin\n'
                elif cause == 'supplementary':
                    self.accounts += 'worker:x:2000:2000::/:/usr/sbin/nologin\n'
                    self.groups = self.groups.replace('90:manager', '90:manager,worker')
                else:
                    self.files['/proc/2/status'] = self.files['/proc/2/status'].replace('1000', '2000')
                with self.assertRaises(ContractRefusal):
                    self.observe()
                self.accounts, self.groups, self.files['/proc/2/status'] = original

    def test_tcp_extra_endpoint_nss_partial_and_context_override_hold(self):
        changes = (
            ('/proc/net/tcp', 'header\ntruncated\n'),
            ('/proc/net/unix', self.files['/proc/net/unix'] + '1: 2 0 00010000 0001 01 101 /run/docker-extra.sock\n'),
            ('/etc/nsswitch.conf', 'passwd: files sss\ngroup: files\n'),
            ('/proc/sys/fs/protected_hardlinks', '0\n'))
        for path, value in changes:
            with self.subTest(path=path), mock.patch.dict(self.files, {path: value}), self.assertRaises(ContractRefusal):
                self.observe()
        with mock.patch.dict(os.environ, {'DOCKER_HOST': 'tcp://foreign'}), self.assertRaises(ContractRefusal):
            self.observe()
        with mock.patch.object(self.trust, '_command', side_effect=PermissionError), self.assertRaises(ContractRefusal):
            self.observe()

    def test_unresolved_numeric_acl_wrong_mode_and_rootless_daemon_hold(self):
        from types import SimpleNamespace
        with mock.patch.object(self.trust, 'acl', return_value=((1, 6, 0), (2, 2, 12345), (4, 6, 0), (16, 6, 0), (32, 0, 0))), self.assertRaises(ContractRefusal):
            self.observe()
        self.info.st_mode |= 2
        with self.assertRaises(ContractRefusal):
            self.observe()
        self.info.st_mode &= ~2
        with mock.patch.dict(self.files, {'/proc/3/status': self.files['/proc/3/status'].replace('0 0 0 0', '1000 1000 1000 1000')}), self.assertRaises(ContractRefusal):
            self.observe()

    def test_service_projection_must_corroborate_pins(self):
        original = self.service
        for old, new in (('MainPID=3', 'MainPID=4'), ('active', 'inactive'), ('running', 'dead'), ('/usr/bin/dockerd', '/usr/bin/wrapper'), ('fd://', 'tcp://0.0.0.0:2375'), ('-H fd://', '--config-file=/other.json')):
            with self.subTest(new=new):
                self.service = original.replace(old, new)
                with self.assertRaises(ContractRefusal):
                    self.observe()
        self.service = original
        with mock.patch.dict(self.files, {'/etc/docker/daemon.json': '{"hosts":["tcp://0.0.0.0:2375"]}'}), self.assertRaises(ContractRefusal):
            self.observe()
        with mock.patch.dict(self.files, {'/proc/net/unix': 'header\n'}), self.assertRaises(ContractRefusal):
            self.observe()

    def test_two_pinned_endpoints_both_require_live_listeners(self):
        self.config['endpoints'].append(dict(self.config['endpoints'][0], socket='/run/second.sock'))
        self.socket_unit = self.socket_unit.replace(' (Stream)', ' (Stream) /run/second.sock (Stream)')
        with mock.patch.object(self.trust.os.path, 'realpath', side_effect=lambda path, **kw: path):
            with self.assertRaises(ContractRefusal):
                self.observe()
            self.files['/proc/net/unix'] += '1: 2 0 00010000 0001 01 102 /run/second.sock\n'
            self.assertEqual(len(self.observe()['sockets']), 2)

    def test_unrelated_tcp_is_not_falsely_attributed_to_daemon(self):
        self.files['/proc/net/tcp'] = 'header\n0: 00000000:0050 00000000:0000 0A 0 0 0 0 0 101\n'
        self.observe()

    def test_observed_engine_tcp_and_incomplete_process_status_hold(self):
        for path, value in (('/proc/net/tcp', 'header\n0: 00000000:0947 00000000:0000 0A 0 0 0 0 0 101\n'), ('/proc/3/status', self.files['/proc/3/status'].replace('0 0 0 0', '0')), ('/etc/docker/daemon.json', '{invalid')):
            with self.subTest(path=path), mock.patch.dict(self.files, {path: value}), self.assertRaises(ContractRefusal):
                self.observe()

    def test_unavailable_projection_and_duplicate_fields_hold(self):
        self.service += 'MainPID=3\n'
        with self.assertRaises(ContractRefusal):
            self.observe()
        with mock.patch.object(self.trust, '_command', side_effect=PermissionError), self.assertRaises(ContractRefusal):
            self.observe()

    def test_repeated_socket_unit_listen_fields_are_all_accounted(self):
        self.config['endpoints'].append(dict(self.config['endpoints'][0], socket='/run/second.sock'))
        self.socket_unit += 'Listen=/run/second.sock (Stream)\n'
        self.files['/proc/net/unix'] += '1: 2 0 00010000 0001 01 102 /run/second.sock\n'
        with mock.patch.object(self.trust.os.path, 'realpath', side_effect=lambda path, **kw: path):
            self.assertEqual(len(self.observe()['sockets']), 2)

    def test_stock_systemd_layout_and_local_dynamic_accounts_pass(self):
        self.socket_unit = self.socket_unit.replace('SubState=listening', 'SubState=running')
        self.files['/etc/nsswitch.conf'] = 'passwd: files systemd\ngroup: files systemd\n'
        self.accounts += 'dynamic:x:61184:61184::/:/usr/sbin/nologin\n'
        self.groups += 'dynamic:x:61184:\n'
        self.files['/proc/net/unix'] += '1: 2 0 00010000 0001 01 102 /var/run/docker/metrics.sock\n2: 2 0 00010000 0001 01 103 /var/run/docker/libnetwork/abc.sock\n3: 2 0 00010000 0001 01 104 /run/snapd.socket\n'
        self.assertIn('context', self.observe())
        # Drive the real proof to absence with a synthetic empty daemon inventory.
        # Filesystem identities are simulated; this is not engine qualification.
        from types import SimpleNamespace
        self.config['endpoints'][0]['engine_id'] = 'fixture-engine'
        self.config['managed_roots'] = {'fixture': ['/managed']}
        def run(argv, **kwargs):
            value = 'unix:///run/docker.sock' if argv[1] == 'context' else [] if argv[-1] == '{{json .SecurityOptions}}' else 'fixture-engine' if argv[-1] == '{{json .ID}}' else '/engine'
            return dict(status=0, stdout='' if 'ps' in argv else json.dumps(value), stderr='')
        adapter = SimpleNamespace(engine='docker', writer_instance='fixture', run=run)
        with mock.patch.object(self.trust, 'prospective_regions', side_effect=lambda path: [('fixture-device', path)]), mock.patch.object(self.trust, 'root_pins', return_value=[]):
            self.assertEqual(self.trust.Proof(adapter, self.config).observe(['/managed'])['outcome'], 'absent')

    def test_runtime_prefix_never_exempts_configured_api(self):
        for location in ('/run/docker/metrics.sock', '/var/run/docker/libnetwork/abc.sock'):
            with self.subTest(location=location):
                original = self.socket_unit
                self.socket_unit += 'Listen=' + location + ' (Stream)\n'
                with mock.patch.object(self.trust.os.path, 'realpath', side_effect=lambda path, **kw: path), self.assertRaises(ContractRefusal):
                    self.observe()
                self.socket_unit = original
        self.service = self.service.replace('-H fd://', '')
        self.files['/etc/docker/daemon.json'] = '{"hosts":["unix:///run/docker/metrics.sock"]}'
        with mock.patch.object(self.trust.os.path, 'realpath', side_effect=lambda path, **kw: path), self.assertRaises(ContractRefusal):
            self.observe()

    def test_context_missing_different_translated_or_changed_holds(self):
        for who in ('self', '1', '3'):
            for leaf, value in (('mountinfo', ''), ('mountinfo', self.files['/proc/self/mountinfo'].replace('29', '99')), ('uid_map', '0 100000 65536\n')):
                with self.subTest(who=who, leaf=leaf), mock.patch.dict(self.files, {'/proc/' + who + '/' + leaf: value}), self.assertRaises(ContractRefusal):
                    self.observe()
        original = self.files['/proc/self/mountinfo']
        for error in (PermissionError(), FileNotFoundError()):
            def read(path, *args):
                if path == '/proc/3/mountinfo':
                    raise error
                return self.files[path]
            with mock.patch.object(self.trust, '_read', side_effect=read), self.assertRaises(ContractRefusal):
                self.observe()
        calls = 0
        def changing(path, *args):
            nonlocal calls
            if path.endswith('/mountinfo'):
                calls += 1
                return original if calls <= 3 else original.replace('29', '99')
            return self.files[path]
        with mock.patch.object(self.trust, '_read', side_effect=changing), self.assertRaises(ContractRefusal):
            self.observe()

    def test_systemd_effective_lookup_incomplete_or_untrusted_holds(self):
        self.files['/etc/nsswitch.conf'] = 'passwd: files systemd\ngroup: files systemd\n'
        self.accounts += 'dynamic:x:61184:61184::/:/usr/sbin/nologin\n'
        self.groups += 'dynamic:x:61184:\n'
        original = self.initgroups
        for result in ('', 'dynamic 61184 90', 'dynamic 61184 99999'):
            with self.subTest(result=result), mock.patch.object(self, 'initgroups', side_effect=lambda name: result if name == 'dynamic' else original(name)), self.assertRaises(ContractRefusal):
                self.observe()
        self.files['/proc/2/status'] = self.files['/proc/2/status'].replace('1000', '61184')
        with self.assertRaises(ContractRefusal):
            self.observe()

    def test_endpoint_alias_requires_physical_correspondence(self):
        self.socket_unit = self.socket_unit.replace('/run/docker.sock', '/var/run/docker.sock')
        self.files['/proc/net/unix'] = self.files['/proc/net/unix'].replace('/run/docker.sock', '/var/run/docker.sock')
        self.observe()
        with mock.patch.object(self.trust.os.path, 'realpath', side_effect=lambda path, **kw: path), self.assertRaises(ContractRefusal):
            self.observe()
