"""Job 02Y (owner 2026-12-16): `pool lock` / `pool unlock` per worker and per account.

Real Job store, scheduler and status owners; no provider, engine or broker is
involved, and the CLI case proves none is touched.
"""
import io
import json
import os
import shlex
from pathlib import Path
from unittest import mock

from baton_v12.authority.catalog import _Owner
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import admission_drain, scheduler, status, submission, episodes, worker_lock
from tests.job_manager import fixtures, test_scheduling as pools


SELECTOR_OF = worker_lock.selector_of


def identified(worker_id, lane, kinds, account):
    worker = pools.worker(worker_id, lane, "baton." + worker_id, kinds)
    worker["identity"] = {"vendor": "anthropic", "family": None, "model": None, "account": account, "worker": worker_id}
    return worker


def pool(*extra):
    return pools.pool(workers=[identified("impl-a", "implementation", ["implementation"], "claude-team"),
                               identified("impl-b", "implementation", ["implementation"], "claude-team"),
                               identified("impl-c", "implementation", ["implementation"], "codex-solo"),
                               identified("review-a", "review", ["review"], "codex-solo"), *extra])


class Locking:
    """084L4: THE OWNER'S LOCK FIXTURE, for any `PoolCase`: the fixture owner, a real selector path (the fixture store
    is not under an installed instance, so printed commands are the installed ones) and its lock/unlock acts."""

    def locking(self):
        self.owner = _Owner(fixtures.UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        self.selector = os.path.join(self.root, "instance.json")
        patcher = mock.patch.object(worker_lock, "selector_of", lambda store: self.selector)
        patcher.start()
        self.addCleanup(patcher.stop)

    def lock(self, operation, reason="subscription exhausted", **target):
        return worker_lock.lock(self.jobs, self.owner, operation_id=operation, reason=reason, **target)

    def unlock(self, operation, **target):
        return worker_lock.unlock(self.jobs, self.owner, operation_id=operation, **target)


class _LockCase(Locking, pools.PoolCase):
    def setUp(self):
        super().setUp()
        self.locking()
        self.activate(pool())

    def attempt(self, name, kind="implementation"):
        fixtures.admitted_submit(self.jobs, fixtures.submission(submission_id="submission-" + name,
            jobs=[fixtures.job(name, stages=[fixtures.stage(kind, "work:" + name)])]))
        stage = submission.stages_of(self.jobs, name)[0]
        return episodes.attempting(stage, episodes.live_of(self.jobs, stage["stage_id"]))

    def lock_the_reviewer(self, operation="lock-r"):
        """084L5: any worker serves any role (owner ruling 2026-12-22), so review-a also takes an implementation Run; a
        case that needs every eligible worker locked locks it too."""
        return self.lock(operation, worker_id="review-a")

    def unlock_line(self, operation, *target):
        words = ["pool", "unlock", *target]
        return shlex.join(["baton-v12-stack", *words, "--instance", self.selector,
                           "--request-id", worker_lock.request_id(*words, operation)])

    def assertPasteable(self, text):
        for placeholder in ("<instance", "<new-uuid>", "<eligible-worker>", "<reason>", "<run>", "<job>"):
            self.assertNotIn(placeholder, text)


class WorkerLock(_LockCase):
    def test_a_locked_worker_gets_no_new_admission_and_unlock_restores_it(self):
        receipt = self.lock("lock-a", worker_id="impl-a")
        self.assertEqual((receipt["scope"], receipt["target"], receipt["workers"]), ("worker", "impl-a", ["impl-a"]))
        self.assertEqual(receipt["actor"]["participant"], "fixture.owner")
        self.assertEqual(receipt["undo"], "`" + self.unlock_line("lock-a", "impl-a") + "`")
        self.lock("lock-c", worker_id="impl-c", reason="provider outage")
        first = self.attempt("one")
        self.assertEqual(scheduler.reserve(self.jobs, first)["worker_id"], "impl-b")
        scheduler.release(self.jobs, first["attempt_id"], "completed")
        self.lock("lock-team", account="claude-team", reason="weekly limit")
        second = self.attempt("two")
        # Role-free: with every implementation-role worker locked, review-a still serves the implementation Run.
        self.assertIsNone(scheduler.admission_impossible(self.jobs, second))
        self.lock_the_reviewer()
        # Every eligible worker is locked: never a silent QUEUED or WAITING.
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, second)
        self.assertIn("every eligible implementation worker", caught.exception.message)
        self.assertIn("run exactly ONE of these:\n  1. " + self.unlock_line("lock-a", "impl-a") + " && "
                      + self.unlock_line("lock-team", "--account", "claude-team") + "\n  2. ", caught.exception.message)
        self.assertFalse(caught.exception.durable)
        self.assertIsNone(scheduler.capacity_wait(self.jobs, second))
        impossible = scheduler.admission_impossible(self.jobs, second)
        self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "locked-workers"))
        for said in ("impl-a locked: subscription exhausted (by fixture.owner at " + fixtures.NOW + "); account claude-team locked",
                     "impl-c locked: provider outage"):
            self.assertIn(said, impossible["cause"])
        # One fix per alternative worker (every pool worker is eligible, role-free), sorted by id; one worker's steps together.
        self.assertEqual(impossible["fixes"], [
            self.unlock_line("lock-a", "impl-a") + " && " + self.unlock_line("lock-team", "--account", "claude-team"),
            self.unlock_line("lock-team", "--account", "claude-team"),
            self.unlock_line("lock-c", "impl-c"),
            self.unlock_line("lock-r", "review-a")])
        self.assertIn("no command is printed", impossible["advice"])
        self.assertPasteable(impossible["message"])
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW)
        stage = next(one for job in doc["jobs"] if job["job_id"] == "two" for one in job["stages"])
        self.assertEqual(stage["admission_impossible"]["filter"], "locked-workers")
        # Unlock (no recomposition: the pool generation is unchanged) re-admits.
        generation = scheduler.active_generation(self.jobs)["generation"]
        released = self.unlock("unlock-team", account="claude-team")
        self.assertEqual(released["still_locked"], ["impl-a"])
        self.assertEqual(released["still_held"], {"impl-a": [self.unlock_line("lock-a", "impl-a")]})
        self.assertIsNone(scheduler.admission_impossible(self.jobs, second))
        self.assertEqual(scheduler.reserve(self.jobs, second)["worker_id"], "impl-b")
        self.assertEqual(scheduler.active_generation(self.jobs)["generation"], generation)

    def test_a_closed_and_locked_worker_needs_both_steps(self):
        self.lock("lock-team", account="claude-team")
        self.lock("lock-c", worker_id="impl-c")
        admission_drain.close_worker(self.jobs, self.owner, operation_id="close-c", worker_id="impl-c", reason="maintenance")
        self.lock_the_reviewer()  # role-free: review-a would otherwise serve
        impossible = scheduler.admission_impossible(self.jobs, self.attempt("both"))
        reopen = shlex.join(["baton-v12-stack", "pool", "reopen-worker", "impl-c", "--instance", self.selector, "--request-id",
                             worker_lock.request_id("pool", "reopen-worker", "impl-c", "close-c")])
        self.assertIn(self.unlock_line("lock-c", "impl-c") + " && " + reopen, impossible["fixes"])
        self.assertIn("impl-c locked: subscription exhausted (by fixture.owner at " + fixtures.NOW + "); closed", impossible["cause"])

    def test_status_uses_the_deployment_exclusions_reservation_used(self):
        self.lock("lock-team", account="claude-team")
        self.lock_the_reviewer()  # role-free: review-a would otherwise serve
        held = self.attempt("excluded")
        # impl-c is unlocked but this deployment cannot serve the Run on it.
        self.assertIsNone(scheduler.admission_impossible(self.jobs, held))
        scheduler.record_exclusions(self.jobs, held, {"worker_ids": ["impl-c"]})
        scheduler.record_exclusions(self.jobs, held, {"worker_ids": ["impl-c"]})  # unchanged: replays
        self.assertEqual(len([one for one in self.jobs._connection.execute(
            "SELECT 1 FROM operations WHERE kind=?", (scheduler.EXCLUSIONS_KIND,))]), 1)
        self.assertIsNone(scheduler.capacity_wait(self.jobs, held))
        impossible = scheduler.admission_impossible(self.jobs, held)
        self.assertEqual(impossible["filter"], "locked-workers")
        self.assertNotIn("impl-c", impossible["cause"])
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW)
        stage = next(one for job in doc["jobs"] if job["job_id"] == "excluded" for one in job["stages"])
        self.assertEqual(stage["admission_impossible"]["filter"], "locked-workers")
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(self.jobs, held, excluded={"worker_ids": ["impl-c"]})

    def test_live_stage_continues_and_the_receipt_names_how_to_move_it(self):
        live = self.attempt("live")
        held = scheduler.reserve(self.jobs, live)
        self.assertEqual(held["worker_id"], "impl-a")
        receipt = self.lock("lock-live", worker_id="impl-a")
        moved, = receipt["live_stages"]
        self.assertEqual((moved["run"], moved["phase"], moved["attempt"], moved["state"]),
                         ("live", "implementation", live["attempt_id"], "reserved"))
        settle = ["run", "settle-attempt", "live", "--phase", "implementation", "--attempt", live["attempt_id"]]
        reassign = ["run", "reassign-worker", "live", "--role", "implementation", "--worker", "impl-b", "--expected-worker", "impl-a"]
        self.assertEqual(moved["settle"], shlex.join(["baton-v12-stack", *settle, "--instance", self.selector, "--request-id",
                                                      worker_lock.request_id(*settle, "settle")]))
        self.assertEqual(moved["reassign"], shlex.join(["baton-v12-stack", *reassign, "--instance", self.selector, "--request-id",
                                                        worker_lock.request_id(*reassign, "binding-revision", worker_lock.binding_revision(self.jobs, "live", "implementation"))]))
        self.assertNotEqual(moved["settle"].split()[-1], moved["reassign"].split()[-1])
        self.assertPasteable(moved["next"])
        # The lock left the allocation alone, and it settles normally.
        self.assertEqual(scheduler.allocation_of(self.jobs, live["attempt_id"])["allocation_state"], "reserved")
        scheduler.release(self.jobs, live["attempt_id"], "completed")
        self.assertEqual(scheduler.allocation_of(self.jobs, live["attempt_id"])["allocation_state"], "released")

    def test_a_live_stage_with_nowhere_to_go_says_so(self):
        self.lock("lock-b", worker_id="impl-b")
        self.lock("lock-c", worker_id="impl-c")
        self.lock_the_reviewer()  # role-free: review-a could otherwise take the implementation role
        live = self.attempt("stuck")
        self.assertEqual(scheduler.reserve(self.jobs, live)["worker_id"], "impl-a")
        moved, = self.lock("lock-a", worker_id="impl-a")["live_stages"]
        self.assertIsNone(moved["reassign"])
        self.assertIn("no open, unlocked worker can take this implementation role", moved["next"])

    def test_a_bound_locked_worker_is_a_decision_naming_unlock_and_reassign(self):
        self.activate(pool(identified("review-b", "review", ["review"], "claude-team")))
        review = self.attempt("bound", kind="review")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-a")
        scheduler.release(self.jobs, review["attempt_id"], "completed")
        self.lock("lock-review", account="codex-solo", reason="codex outage")
        impossible = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(impossible["filter"], "locked-worker")
        self.assertIn("bound to worker review-a account codex-solo locked: codex outage", impossible["cause"])
        # Role-free: the target is the first open, unlocked worker by id (no producer to exclude): impl-a, not review-b.
        reassign = ["run", "reassign-worker", "bound", "--role", "review", "--worker", "impl-a", "--expected-worker", "review-a"]
        self.assertEqual(impossible["fixes"], [
            self.unlock_line("lock-review", "--account", "codex-solo"),
            shlex.join(["baton-v12-stack", *reassign, "--instance", self.selector, "--request-id",
                        worker_lock.request_id(*reassign, "binding-revision", worker_lock.binding_revision(self.jobs, "bound", "review"))])])
        self.assertIsNone(scheduler.capacity_wait(self.jobs, review))
        # Reassignment onto a locked worker is refused with its way back.
        self.lock("lock-team", account="claude-team")
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reassign(self.jobs, operation_id="re", job_id="bound", role="review", worker_id="review-b",
                               expected_worker_id="review-a", actor=dict(participant="o", principal="p", uid=0, authority_uuid=fixtures.UUID))
        self.assertIn(self.unlock_line("lock-team", "--account", "claude-team"), caught.exception.message)
        no_move = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(len(no_move["fixes"]), 1)
        self.assertIn("no open, unlocked worker can take this review role", no_move["advice"])

    def test_status_of_a_bound_locked_worker_with_a_replacement_reads_the_snapshot(self):
        """R3: the reassignment's binding revision is read from the detached
        status snapshot (full and scoped), never by SQL on it."""
        from tools import job_observation
        self.activate(pool(identified("review-b", "review", ["review"], "claude-team")))
        review = self.attempt("snap", kind="review")
        # Fixture: the Run's review role is already bound to review-a (as after an
        # earlier review round) while this ready review attempt is not yet reserved.
        worker = next(one for one in scheduler.pool_workers(self.jobs) if one["worker_id"] == "review-a")
        with self.jobs._connection:
            scheduler.bind_role(self.jobs._connection, review, worker, fixtures.NOW)
        self.lock("lock-review", worker_id="review-a")
        expected = scheduler.admission_impossible(self.jobs, review)["fixes"]
        self.assertIn("reassign-worker", expected[-1])
        for job_ids in (None, ["snap"]):
            with self.subTest(scoped=job_ids is not None):
                doc = status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW, job_ids=job_ids)
                job = next(one for one in doc["jobs"] if one["job_id"] == "snap")
                stage = next(one for one in job["stages"] if one["kind"] == "review")
                self.assertEqual(stage["admission_impossible"]["filter"], "locked-worker")
                self.assertEqual(stage["admission_impossible"]["fixes"], expected)
                self.assertEqual(job_observation.impossible_commands(stage["admission_impossible"], job), expected)

    def test_without_a_selector_status_keeps_the_decision_and_its_cause(self):
        """R3: zero printable commands still make a DECISION, never QUEUED."""
        from tools import job_observation
        with mock.patch.object(worker_lock, "selector_of", lambda store: None):
            self.lock("lock-team", account="claude-team")
            self.lock("lock-c", worker_id="impl-c")
            self.lock_the_reviewer()  # role-free: review-a would otherwise serve
            self.attempt("nosel")
            doc = status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW)
        job = next(one for one in doc["jobs"] if one["job_id"] == "nosel")
        stage = job["stages"][0]
        self.assertEqual(stage["admission_impossible"]["fixes"], [])
        view = job_observation.job_view(doc, job)
        self.assertEqual(view["headline"], "DECISION")
        self.assertIn("every eligible implementation worker is locked or closed", view["headline_reason"])
        self.assertIn(worker_lock.NO_SELECTOR, json.dumps(view))
        self.assertNotIn("QUEUED", json.dumps(view))

    def test_an_addressed_answer_whose_worker_is_locked_is_a_decision_and_unlock_admits(self):
        from baton_v12.job_manager import native_handoffs
        review = self.attempt("answer", kind="review")
        self.lock("lock-review", worker_id="review-a")
        with mock.patch.object(native_handoffs, "pending_answer_destination", lambda store, stage: "baton.review-a"):
            impossible = scheduler.admission_impossible(self.jobs, review)
            self.assertEqual(impossible["filter"], "locked-workers")
            self.assertEqual(impossible["fixes"], [self.unlock_line("lock-review", "review-a")])
            self.assertIsNone(scheduler.capacity_wait(self.jobs, review))
            with self.assertRaises(ContractRefusal):
                scheduler.reserve(self.jobs, review)
            self.unlock("unlock-review", worker_id="review-a")
            self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
            self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-a")


    def test_one_current_versioned_exclusion_set_per_stage_and_admission_checks_its_version(self):
        stage = self.attempt("versions")
        first, second = {"worker_ids": ["impl-a"]}, {"worker_ids": ["impl-b"]}
        self.assertEqual(scheduler.record_exclusions(self.jobs, stage, first), 1)
        self.assertEqual(scheduler.record_exclusions(self.jobs, stage, second), 2)
        # A -> B -> A is the third version, never a replay of the first.
        self.assertEqual(scheduler.record_exclusions(self.jobs, stage, first), 3)
        self.assertEqual(scheduler.recorded_exclusions(self.jobs, stage), {"worker_ids": ["impl-a"]})
        self.assertEqual(scheduler.record_exclusions(self.jobs, stage, first), 3)  # unchanged: nothing written
        # None clears it.
        self.assertEqual(scheduler.record_exclusions(self.jobs, stage, None), 4)
        self.assertIsNone(scheduler.recorded_exclusions(self.jobs, stage))
        # A reservation publishes its set in its OWN transaction: what status reads is what admission used.
        held = scheduler.reserve(self.jobs, stage, excluded=second, publish_exclusions=True)
        self.assertEqual(held["worker_id"], "impl-a")
        self.assertEqual(scheduler.current_exclusions(self.jobs, stage["stage_id"]), (5, {"worker_ids": ["impl-b"]}))

    def test_sustained_exclusion_churn_never_starves_admission(self):
        """Two deployments alternately publishing different sets: every admission
        succeeds on its first try, with the set it was decided under current."""
        sets = ({"worker_ids": ["impl-a"]}, {"worker_ids": ["impl-b"]})
        for turn in range(12):
            stage = self.attempt("churn-" + str(turn))
            # The other deployment publishes its set for this stage just before.
            scheduler.record_exclusions(self.jobs, stage, sets[(turn + 1) % 2])
            held = scheduler.reserve(self.jobs, stage, excluded=sets[turn % 2], publish_exclusions=True)
            self.assertNotIn(held["worker_id"], sets[turn % 2]["worker_ids"])
            self.assertEqual(scheduler.recorded_exclusions(self.jobs, stage), sets[turn % 2])
            scheduler.release(self.jobs, stage["attempt_id"], "completed")

    def test_a_refused_reservation_still_publishes_the_set_status_uses(self):
        self.lock("lock-team", account="claude-team")
        self.lock_the_reviewer()  # role-free: review-a would otherwise serve
        stage = self.attempt("refused")
        operations = scheduler.PooledManagerOperations.__new__(scheduler.PooledManagerOperations)
        operations.store, operations._independence = self.jobs, (lambda stage: {"worker_ids": ["impl-c"]})
        with self.assertRaises(ContractRefusal):
            operations._allocation(stage, create=True)
        self.assertEqual(scheduler.recorded_exclusions(self.jobs, stage), {"worker_ids": ["impl-c"]})
        self.assertEqual(scheduler.admission_impossible(self.jobs, stage)["filter"], "locked-workers")

    def test_interleaved_refusals_commit_their_sets_in_decision_order_under_the_writer_lock(self):
        """R4: a refusal's set commits BEFORE the writer lock is released, so a
        later decision's set is never overwritten by an earlier refusal, and a
        failed publication never masks the refusal."""
        from baton_v12.job_manager import JobStore
        self.lock("lock-team", account="claude-team")
        self.lock("lock-c", worker_id="impl-c")
        self.lock_the_reviewer()  # role-free: review-a would otherwise serve
        stage = self.attempt("ordered")
        other = JobStore.open(self.job_path, authority_uuid=fixtures.UUID, incarnation="other-manager", clock=lambda: fixtures.NOW)
        self.addCleanup(other.close)
        first, second = {"worker_ids": ["impl-a"]}, {"worker_ids": ["impl-b"]}
        seen = []
        publish = scheduler._publish_within

        def watched(store, connection, stage, excluded, refusal=None):
            # Still inside the refused decision's own write transaction.
            seen.append((store.holds_transaction(), refusal is not None, _normal(excluded)))
            return publish(store, connection, stage, excluded, refusal)
        _normal = scheduler._normal_exclusions
        with mock.patch.object(scheduler, "_publish_within", watched):
            with self.assertRaises(ContractRefusal) as older:
                scheduler.reserve(self.jobs, stage, excluded=first, publish_exclusions=True)
            with self.assertRaises(ContractRefusal):
                scheduler.reserve(other, stage, excluded=second, publish_exclusions=True)
        self.assertTrue(all(held for held, _, _ in seen), seen)
        self.assertEqual([one for one in seen if one[1]], [(True, True, first), (True, True, second)])
        # The later decision's set is current; the earlier refusal has no later write.
        self.assertEqual(scheduler.current_exclusions(self.jobs, stage["stage_id"])[1], second)
        row = json.loads(self.jobs._connection.execute(
            "SELECT result FROM operations WHERE kind=? ORDER BY rowid DESC LIMIT 1", (scheduler.EXCLUSIONS_KIND,)).fetchone()[0])
        self.assertEqual(row["refused"]["code"], "precondition")
        self.assertIsNone(scheduler.allocation_of(self.jobs, stage["attempt_id"]))
        # A publication that fails (e.g. a collision) commits nothing and the ORIGINAL refusal is raised.
        def collides(*args, **kwargs):
            raise ContractRefusal("refused", "operation-collision", "simulated publication collision")
        with mock.patch.object(self.jobs, "journal_within", collides):
            with self.assertRaises(ContractRefusal) as caught:
                scheduler.reserve(self.jobs, stage, excluded=first, publish_exclusions=True)
        self.assertEqual(caught.exception.code, "precondition")
        self.assertEqual(caught.exception.message, older.exception.message)
        self.assertEqual(scheduler.current_exclusions(self.jobs, stage["stage_id"])[1], second)

    def test_a_refusal_hook_failure_after_sqlite_rolled_back_on_its_own_keeps_the_original_refusal(self):
        """R5: an interrupted write inside the hook makes SQLite roll the whole
        transaction back by itself (the savepoint is gone); the store still
        ends with no open transaction and re-raises the ORIGINAL refusal."""
        from baton_v12.job_manager.store import job_signature
        original = ContractRefusal("refused", "precondition", "the act's own refusal")

        def act(connection):
            connection.execute("INSERT INTO meta (key, value) VALUES ('02y-probe', 'x')")
            raise original

        def hook(connection, refusal):
            connection.set_progress_handler(lambda: 1, 1)
            try:
                connection.execute("INSERT INTO meta (key, value) SELECT '02y-' || value, 'y' FROM json_each('[1,2,3,4,5,6,7,8]')")
            finally:
                connection.set_progress_handler(None, 1)

        with self.assertRaises(ContractRefusal) as caught:
            self.jobs.transact("probe-op", "worker.lock-control", job_signature("worker.lock-control", {"probe": 1}), act,
                               on_refusal=hook)
        self.assertIs(caught.exception, original)
        self.assertFalse(self.jobs._connection.in_transaction)
        self.assertEqual(list(self.jobs._connection.execute("SELECT 1 FROM meta WHERE key GLOB '02y-*'")), [])
        self.assertIsNone(self.jobs.operation_record("probe-op"))
        # The store is usable afterwards.
        self.lock("after-probe", worker_id="impl-a")

    def test_without_an_installed_instance_only_the_explanation_is_printed(self):
        with mock.patch.object(worker_lock, "selector_of", lambda store: None):
            receipt = self.lock("lock-team", account="claude-team")
            self.lock("lock-c", worker_id="impl-c")
            self.lock_the_reviewer()  # role-free: review-a would otherwise serve
            impossible = scheduler.admission_impossible(self.jobs, self.attempt("bare"))
            locks = worker_lock.state(self.jobs)
            shown = worker_lock.published(worker_lock.applying(self.jobs, locks)["impl-c"], None)
        self.assertEqual(receipt["undo"], "(" + worker_lock.NO_SELECTOR + ")")
        self.assertEqual(impossible["fixes"], [])
        self.assertIn(worker_lock.NO_SELECTOR, impossible["advice"])
        self.assertIsNone(shown[0]["unlock"])
        for text in (json.dumps(receipt), json.dumps(impossible)):
            self.assertNotIn("baton-v12-stack", text)
            self.assertNotIn("--instance", text)

    def test_a_reassignment_command_is_keyed_to_the_binding_revision(self):
        self.activate(pool(identified("review-b", "review", ["review"], "claude-team")))
        review = self.attempt("flip", kind="review")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-a")
        scheduler.release(self.jobs, review["attempt_id"], "completed")
        first, _ = worker_lock.reassign_line(self.jobs, review, "review-a", self.selector)
        words = shlex.split(first)
        target = words[words.index("--worker") + 1]
        # Role-free: the printed target is the first open, unlocked worker by id (no producer to exclude).
        self.assertEqual(target, "impl-a")
        actor = dict(participant="o", principal="p", uid=0, authority_uuid=fixtures.UUID)
        # Run exactly what was printed: its target and its request id.
        scheduler.reassign(self.jobs, operation_id=words[-1], job_id="flip", role="review", worker_id=target,
                           expected_worker_id="review-a", actor=actor)
        scheduler.reassign(self.jobs, operation_id="back", job_id="flip", role="review", worker_id="review-a",
                           expected_worker_id=target, actor=actor)
        again, _ = worker_lock.reassign_line(self.jobs, review, "review-a", self.selector)
        # The same words for a distinct act: a fresh id, so it moves instead of replaying the first move.
        self.assertEqual(first.split()[:-1], again.split()[:-1])
        self.assertNotEqual(first.split()[-1], again.split()[-1])
        moved = scheduler.reassign(self.jobs, operation_id=again.split()[-1], job_id="flip", role="review", worker_id=target,
                                   expected_worker_id="review-a", actor=actor)
        self.assertEqual(moved["worker_id"], target)
        self.assertEqual(scheduler.role_assignment(self.jobs, "flip", "review")["worker_id"], target)

    def test_an_addressed_answer_on_a_locked_worker_is_not_offered_a_role_reassignment(self):
        from baton_v12.job_manager import native_handoffs
        self.activate(pool(identified("review-b", "review", ["review"], "claude-team")))
        review = self.attempt("asked", kind="review")
        with mock.patch.object(native_handoffs, "pending_answer_destination", lambda store, stage: "baton.review-a"):
            held = scheduler.reserve(self.jobs, review)
        self.assertEqual(held["worker_id"], "review-a")
        self.assertTrue(scheduler.answer_allocation(self.jobs, held["assignment_id"]))
        moved, = self.lock("lock-a", worker_id="review-a")["live_stages"]
        self.assertIsNone(moved["reassign"])
        self.assertIn("answers a request addressed to this worker, so its role cannot be reassigned", moved["next"])

    def test_a_mixed_locked_and_closed_pool_refuses_reservation_with_the_decision_alternatives(self):
        self.lock("lock-team", account="claude-team")
        admission_drain.close_worker(self.jobs, self.owner, operation_id="close-c", worker_id="impl-c", reason="maintenance")
        self.lock_the_reviewer()  # role-free: review-a would otherwise serve
        stage = self.attempt("mixed")
        impossible = scheduler.admission_impossible(self.jobs, stage)
        reopen = shlex.join(["baton-v12-stack", "pool", "reopen-worker", "impl-c", "--instance", self.selector, "--request-id",
                             worker_lock.request_id("pool", "reopen-worker", "impl-c", "close-c")])
        self.assertIn(reopen, impossible["fixes"])
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, stage)
        self.assertIn("run exactly ONE of these:\n" + "\n".join(f"  {index}. {fix}" for index, fix in enumerate(impossible["fixes"], 1)),
                      caught.exception.message)

    def test_a_bound_worker_closed_and_locked_needs_only_the_unlock(self):
        review = self.attempt("bound-closed", kind="review")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-a")
        scheduler.release(self.jobs, review["attempt_id"], "completed")
        admission_drain.close_worker(self.jobs, self.owner, operation_id="close-r", worker_id="review-a", reason="maintenance")
        self.lock("lock-r", worker_id="review-a")
        impossible = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(impossible["fixes"][0], self.unlock_line("lock-r", "review-a"))
        self.assertNotIn("reopen-worker", json.dumps(impossible["fixes"]))
        self.unlock("unlock-r", worker_id="review-a")
        self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
        self.assertIsNone(scheduler.capacity_wait(self.jobs, review))


class AccountLock(_LockCase):
    def test_account_lock_covers_every_worker_and_later_ones_and_keeps_worker_locks(self):
        self.lock("lock-a", worker_id="impl-a", reason="own lock")
        receipt = self.lock("lock-team", account="claude-team")
        self.assertEqual((receipt["scope"], receipt["workers"]), ("account", ["impl-a", "impl-b"]))
        self.assertEqual(sorted(worker_lock.applying(self.jobs)), ["impl-a", "impl-b"])
        # A worker added later on that account is locked too (a new pool
        # generation; the lock is not part of it).
        self.activate(pool(identified("impl-d", "implementation", ["implementation"], "claude-team")))
        self.assertEqual(sorted(worker_lock.applying(self.jobs)), ["impl-a", "impl-b", "impl-d"])
        one = self.attempt("one")
        self.assertEqual(scheduler.reserve(self.jobs, one)["worker_id"], "impl-c")
        released = self.unlock("unlock-team", account="claude-team")
        self.assertEqual(released["still_locked"], ["impl-a"])
        self.assertEqual(sorted(worker_lock.applying(self.jobs)), ["impl-a"])
        with self.assertRaises(ContractRefusal) as caught:
            self.unlock("unlock-a-wrong", account="claude-team")
        self.assertIn("account claude-team is not locked", caught.exception.message)

    def test_an_account_locked_before_its_first_worker_blocks_that_worker(self):
        receipt = self.lock("lock-new", account="claude-spare", reason="weekly limit")
        self.assertEqual(receipt["workers"], [])
        self.assertIn("no worker delivers account claude-spare yet", receipt["note"])
        self.assertEqual(worker_lock.applying(self.jobs), {})
        # Another team's first worker on that subscription arrives in a later generation.
        self.activate(pool(identified("impl-d", "implementation", ["implementation"], "claude-spare")))
        self.assertEqual(list(worker_lock.applying(self.jobs)), ["impl-d"])
        self.lock("lock-abc", worker_id="impl-a")
        self.lock("lock-b", worker_id="impl-b")
        self.lock("lock-c", worker_id="impl-c")
        self.lock_the_reviewer()  # role-free: review-a would otherwise serve, so impl-d is the only way
        held = self.attempt("first-on-spare")
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(self.jobs, held)
        self.assertIn(self.unlock_line("lock-new", "--account", "claude-spare"),
                      scheduler.admission_impossible(self.jobs, held)["fixes"])
        self.unlock("unlock-new", account="claude-spare")
        self.assertEqual(scheduler.reserve(self.jobs, held)["worker_id"], "impl-d")

    def test_unlocking_a_worker_held_only_by_its_account_names_the_account(self):
        self.lock("lock-team", account="claude-team")
        with self.assertRaises(ContractRefusal) as caught:
            self.unlock("unlock-b", worker_id="impl-b")
        self.assertIn("held by account claude-team: `" + self.unlock_line("lock-team", "--account", "claude-team") + "`",
                      caught.exception.message)


class Replay(_LockCase):
    def test_idempotent_by_request_id_and_refusals_name_commands(self):
        first = self.lock("lock-a", worker_id="impl-a")
        self.instants.append("2026-09-02T00:00:09.000Z")
        self.assertEqual(self.lock("lock-a", worker_id="impl-a"), first)
        with self.assertRaises(ContractRefusal) as caught:
            self.lock("lock-a", worker_id="impl-a", reason="another reason")
        self.assertEqual(caught.exception.code, "operation-collision")
        with self.assertRaises(ContractRefusal) as caught:
            self.lock("lock-a-again", worker_id="impl-a")
        self.assertIn("already locked: subscription exhausted", caught.exception.message)
        self.assertIn(self.unlock_line("lock-a", "impl-a"), caught.exception.message)
        unlocked = self.unlock("unlock-a", worker_id="impl-a")
        self.assertEqual(self.unlock("unlock-a", worker_id="impl-a"), unlocked)
        with self.assertRaises(ContractRefusal) as caught:
            self.unlock("unlock-a-again", worker_id="impl-a")
        self.assertIn("worker impl-a is not locked", caught.exception.message)
        with self.assertRaises(ContractRefusal) as caught:
            self.lock("unknown", worker_id="impl-z")
        self.assertIn("no worker impl-z is configured", caught.exception.message)
        self.assertIn("`baton-v12-stack pool check --instance " + self.selector + "`", caught.exception.message)
        self.assertNotIn("pool lock impl-a", caught.exception.message)  # never another worker as the fix
        with self.assertRaises(ContractRefusal) as caught:
            self.lock("blank", worker_id="impl-a", reason=" ")
        self.assertIn("--reason 'subscription exhausted'", caught.exception.message)
        with self.assertRaises(ContractRefusal) as caught:
            worker_lock.lock(self.jobs, self.owner, operation_id="both", worker_id="impl-a", account="claude-team", reason="x")
        self.assertIn("name exactly one worker W or one --account ACCOUNT", caught.exception.message)
        history = worker_lock.state(self.jobs)["history"]
        self.assertEqual([(one["action"], one["target"]) for one in history], [("lock", "impl-a"), ("unlock", "impl-a")])

    def test_a_lock_survives_restart(self):
        self.lock("lock-team", account="claude-team", reason="weekly limit")
        self.lock("lock-c", worker_id="impl-c")
        self.lock_the_reviewer()  # role-free: review-a would otherwise serve
        self.jobs.close()
        self.jobs = self.store("jobs-2")
        # Every lock survives: the account's two workers, impl-c and review-a.
        self.assertEqual(sorted(worker_lock.applying(self.jobs)), ["impl-a", "impl-b", "impl-c", "review-a"])
        held = self.attempt("after-restart")
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(self.jobs, held)
        self.assertEqual(scheduler.admission_impossible(self.jobs, held)["filter"], "locked-workers")

    def test_the_selector_is_the_installed_instance_of_the_store(self):
        root = Path(self.root, "installed")
        (root / "db").mkdir(parents=True)
        (root / "instance.json").write_text("{}")
        store = mock.Mock(database=str(root / "db" / "jobs.sqlite3"))
        self.assertEqual(SELECTOR_OF(store), str(root / "instance.json"))
        self.assertIsNone(SELECTOR_OF(mock.Mock(database=self.job_path)))


class Visibility(_LockCase):
    def test_status_summary_and_worker_page_show_locked_with_reason_time_actor_and_whole_unlock(self):
        from tools import job_observation, job_tui
        long_reason = "weekly limit reached on the shared subscription; resets Monday 09:00 UTC per the provider notice"
        self.lock("lock-team", account="claude-team", reason=long_reason)
        self.lock("lock-c", worker_id="impl-c", reason="provider outage")
        control = self.control()
        locks = worker_lock.state(self.jobs)
        held = dict(drain=dict(open=None), stop=dict(open=None), requests=[], creation_requests=[], recovery_requests=[],
                    safety=dict(safe_to_stop=True), switch=dict(ready_to_switch=False),
                    locks=dict(workers=locks["workers"], accounts=locks["accounts"]),
                    workers=[admission_drain.worker_safety(self.jobs, control, worker, locks=locks, selector=self.selector)
                             for worker in ("impl-a", "impl-b", "impl-c", "review-a")])
        document = dict(admission_control=held, jobs=[], works=[])
        lines = admission_drain.summary(document)
        self.assertIn("impl-c: IDLE; LOCKED provider outage (by fixture.owner at " + fixtures.NOW + "; unlock: "
                      + self.unlock_line("lock-c", "impl-c") + "); outstanding bindings: 0", lines)
        self.assertIn("review-a: IDLE; outstanding bindings: 0", lines)
        self.assertIn("account claude-team: LOCKED " + long_reason + " (by fixture.owner at " + fixtures.NOW + ")", lines)
        self.assertIn(" · LOCKED 3", job_observation.worker_header(document))
        page = job_tui._worker_lines(document, 60)
        self.assertTrue(any(line.startswith("impl-c") and line.endswith(" · LOCKED") for line in page), page)
        # Wrapped at 60 columns, nothing is cut: the reason survives, and the command is split
        # only between shell words with ` \` continuations, so pasting the lines runs it exactly.
        joined = " ".join(line.strip() for line in page)
        self.assertIn(long_reason, joined)
        self.assertTrue(all(len(line) <= 60 for line in page), page)
        start = page.index("        unlock:")
        pasted = "\n".join(page[start + 1:start + 12])
        pasted = pasted[:pasted.index("\n      profile")]
        self.assertEqual(" ".join(part.strip() for part in pasted.split(" \\\n")), self.unlock_line("lock-team", "--account", "claude-team"))
        self.assertFalse(any(line.startswith("review-a") and "LOCKED" in line for line in page))
        header = job_observation.admission_header(document, lines)
        self.assertIn("account claude-team: LOCKED " + long_reason + " (by fixture.owner at " + fixtures.NOW + ")", header)


class InstalledCommand(_LockCase):
    """The installed `pool lock` / `pool unlock` against a really installed
    instance: owner authentication, receipts, refusals with real values, the
    `pool check` LOCKED line, and nothing outside the Job store changes."""

    def test_lock_and_unlock_through_the_installed_command_leave_everything_else_untouched(self):
        from baton_v12.job_manager import JobStore
        from tests.tools import test_connected_creation
        from tools import admission_control, instance, pool_apply
        fixture = test_connected_creation.ConnectedCreationCase("setUp")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.installed()
        jobs = JobStore.open(fixture.owned["job_store"], authority_uuid=fixture.owned["authority_uuid"],
                             incarnation="lock-fixture", clock=lambda: fixtures.NOW)
        document = pool()
        scheduler.activate_pool(jobs, document, pools.principals(document))
        jobs.close()
        selector = instance.layout(fixture.state)["instance"]
        store = os.path.realpath(fixture.owned["job_store"])

        def tree():
            seen = {}
            for top in {fixture.state, fixture.root}:
                for base, _, names in os.walk(top):
                    for name in names:
                        path = os.path.join(base, name)
                        # Opening the stores (as every owner command does) leaves SQLite
                        # sidecars; the store files themselves must not change.
                        if (not os.path.realpath(path).startswith(store) and os.path.isfile(path)
                                and not name.endswith(("-wal", "-shm"))):
                            seen[path] = Path(path).read_bytes()
            return seen

        def run(argv, verb):
            out = io.StringIO()
            code = admission_control.main(argv, stream=out, command=verb)
            return code, out.getvalue()

        before = tree()
        from tools import credential_broker, account_command
        def forbidden(*args, **kwargs):
            raise AssertionError("a lock must never reach the broker or the account registry")
        with mock.patch.object(credential_broker, "check_contract", forbidden), \
                mock.patch.object(account_command, "Context", forbidden):
            code, said = run(["--account", "claude-team", "--instance", selector, "--reason", "weekly limit"], "lock")
            self.assertEqual(code, 2)
            self.assertIn("supply --request-id: rerun as `baton-v12-stack pool lock --account claude-team --instance "
                          + selector + " --reason 'weekly limit' --request-id ", said)
            code, said = run(["--account", "bogus", "--instance", selector, "--reason", "x", "--request-id", "b"], "lock")
            self.assertEqual(code, 2)
            self.assertIn("`baton-v12-stack account list --instance " + selector + "`", said)
            code, said = run(["--account", "claude-team", "--instance", selector, "--reason", "weekly limit",
                              "--request-id", "lock-team"], "lock")
            self.assertEqual(code, 0, said)
            receipt = json.loads(said)
            self.assertEqual((receipt["workers"], receipt["actor"]["participant"]), (["impl-a", "impl-b"], "baton.slaw"))
            unlock = shlex.join(["baton-v12-stack", "pool", "unlock", "--account", "claude-team", "--instance", selector,
                                 "--request-id", worker_lock.request_id("pool", "unlock", "--account", "claude-team", "lock-team")])
            self.assertEqual(receipt["undo"], "`" + unlock + "`")
            # Exact replay answers the same receipt.
            self.assertEqual(run(["--account", "claude-team", "--instance", selector, "--reason", "weekly limit",
                                  "--request-id", "lock-team"], "lock"), (0, said))
            # The same id with different operands is a distinct act: the requested command with a fresh id.
            code, refused = run(["--account", "claude-team", "--instance", selector, "--reason", "other words",
                                 "--request-id", "lock-team"], "lock")
            self.assertEqual(code, 2)
            self.assertIn("request id 'lock-team' already recorded a different act", refused)
            words = shlex.split(refused.split("`")[1])
            self.assertEqual(words[:-1], ["baton-v12-stack", "pool", "lock", "--account", "claude-team", "--instance", selector,
                                          "--reason", "other words", "--request-id"])
            self.assertNotEqual(words[-1], "lock-team")
            code, said = run(["impl-z", "--instance", selector, "--reason", "x", "--request-id", "lock-z"], "lock")
            self.assertEqual(code, 2)
            self.assertIn("no worker impl-z is configured", said)
            self.assertIn("`baton-v12-stack pool check --instance " + selector + "`", said)
            self.assertNotIn("pool lock impl-a", said)
            # The owner's exhaustion case: a subscription locked before any worker uses it.
            code, said = run(["--account", "codex-later", "--instance", selector, "--reason", "exhausted",
                              "--request-id", "lock-later"], "lock")
            self.assertEqual(code, 0, said)
            self.assertEqual(json.loads(said)["workers"], [])
        out = io.StringIO()
        with mock.patch.object(pool_apply, "_stale_generation", lambda instance: None):
            pool_apply.check_instance(selector, stream=out)
        self.assertIn("LOCKED    account claude-team: weekly limit (by baton.slaw at ", out.getvalue())
        self.assertIn("; workers impl-a, impl-b; unlock: `" + unlock + "`", out.getvalue())
        self.assertIn("LOCKED    account codex-later: exhausted", out.getvalue())
        self.assertIn("no worker delivers it yet", out.getvalue())
        with mock.patch.object(credential_broker, "check_contract", forbidden):
            code, said = run(["--account", "claude-team", "--instance", selector, "--request-id", "unlock-team"], "unlock")
        self.assertEqual(code, 0, said)
        self.assertEqual(json.loads(said)["still_locked"], [])
        after = tree()
        self.assertEqual(sorted(set(after) ^ set(before)), [])
        self.assertEqual(sorted(path for path in after if after[path] != before[path]), [])
        # The installed router serves both verbs through this handler.
        from tools import cli_renames
        self.assertEqual({verb: row.handler for verb, row in cli_renames.nouns()["pool"].items() if verb in ("lock", "unlock")},
                         {"lock": "tools.admission_control:main", "unlock": "tools.admission_control:main"})
