"""02T — the projection is regenerated only on new events.

SIMULATION LABEL. Real Job store, the real sweep/status derivations and the
real change-keyed caches; the provider/engine side is the deterministic
`FakeOperations` fixture, extended here so that every simulated event also
moves a real SQLite watermark -- exactly as every production event moves the
control store's. No live engine or provider is touched.

WHAT IS PROVED:

  * an unchanged store costs ~nothing: across many idle sweeps the retained
    snapshot is reused, no canonical observation is re-acquired, and the
    sweep's work does not grow with history;
  * every event kind invalidates: a submission, an admission, a claim, a
    canonical offer ending, a runtime attach, an exchange answer, a frozen
    output and an engine refresh each reach the very next sweep's projection
    and the very next status document;
  * a LIVE attempt is never cached: a runtime observed `running` is
    re-observed on every derivation even when no store changed, because its
    exchange moves through files no watermark covers;
  * the retained entry holds NO clock-derived value (owner ruling
    2026-12-14): `controls` is computed on every read and never retained, a
    deadline reached between ticks of an unchanged store is reached on the
    next read, and the trusted-clock watermark is read LIVE from the store
    on every read -- the sweep's discounted advance is never served from the
    detached copy's retained row (the reviewer's NOW+1000/NOW+500 rollback
    reproduction);
  * the serving inbox tick delivers only where a process can read: a
    `quiescent` or `destroyed` runtime's launch is not re-adopted, so the
    idle tick does not grow with finished history, while `running`,
    `start-requested` and `uncertain` runtimes keep receiving;
  * the idle-tick acceptance bound holds on the acceptance shape (~100
    Works/50 Jobs, no activity): the idle tick is bounded and performs no
    re-derivation at all. The STATUS acceptance bound is measured on the real
    detached status CLI read path in
    `tests.tools.test_offline_job_status.AcceptanceShapeStatusRead`, per the
    same ruling.
"""

import os
import sqlite3
import time
import unittest
from uuid import uuid4

from baton_v12.job_manager import projection, projection_cache, status, sweep
from baton_v12.job_manager.episodes import identities

from tests.job_manager.fixtures import admitted_submit as submit

if __package__:
    from .fixtures import (NOW, SOON, LATER, FakeOperations, JobManagerCase,
                           acceptance_fixture, job, stage, submission)
else:
    from fixtures import (NOW, SOON, LATER, FakeOperations, JobManagerCase,
                          acceptance_fixture, job, stage, submission)


class _Marked:
    """A real SQLite watermark the fake moves on every simulated event."""

    def __init__(self, path):
        self._connection = sqlite3.connect(path, isolation_level=None)
        self._connection.execute("CREATE TABLE IF NOT EXISTS marks (n)")

    def close(self):
        self._connection.close()

    def bump(self):
        self._connection.execute("INSERT INTO marks (n) VALUES (1)")


class WatermarkedFake(FakeOperations):
    """`FakeOperations` whose every configured event moves the watermark.

    In production every provider/engine event is journalled in the control
    store before a projection can see it; the fake records events in plain
    dictionaries, so this wrapper moves a real store's watermark beside each
    one. The observation cache is the production class over that store.
    """

    def __init__(self, marked):
        super().__init__()
        self.marked = marked
        self.observation_cache = projection_cache.ObservationCache(marked)
        self.observe_count = 0

    def observe(self, stage):
        self.observe_count += 1
        return super().observe(stage)

    def _bumped(self, name, *args, **kwargs):
        result = getattr(super(), name)(*args, **kwargs)
        self.marked.bump()
        return result

    def observed(self, *args, **kwargs):
        return self._bumped("observed", *args, **kwargs)

    def frozen(self, *args, **kwargs):
        return self._bumped("frozen", *args, **kwargs)

    def commanded(self, *args, **kwargs):
        return self._bumped("commanded", *args, **kwargs)

    def canonical_state(self, *args, **kwargs):
        return self._bumped("canonical_state", *args, **kwargs)

    def starts(self, *args, **kwargs):
        return self._bumped("starts", *args, **kwargs)

    def refreshed(self, *args, **kwargs):
        return self._bumped("refreshed", *args, **kwargs)


class CacheCase(JobManagerCase):

    def setUp(self):
        super().setUp()
        self.jobs = self.store()
        self.marked = _Marked(os.path.join(self.root, "marks.sqlite3"))
        self.addCleanup(self.marked.close)
        self.acts = WatermarkedFake(self.marked)

    def state_of(self, stage_id):
        held = projection.stage_states(self.jobs, self.acts)
        return held[stage_id]["state"]

    def status_state(self, stage_id):
        document = status(self.jobs, self.acts, observed_at=NOW)
        return {stage["stage_id"]: stage["state"]
                for one in document["jobs"] for stage in one["stages"]}[
            stage_id]


class EveryEventKindInvalidates(CacheCase):
    """Each simulated provider/engine event reaches the next tick's reads."""

    def test_lifecycle_events_each_reach_the_next_sweep_and_status(self):
        gated = job("job-a", stages=[
            stage("implementation"),
            stage("review", depends_on=[{"job_id": "job-a",
                                         "kind": "implementation"}])])
        # EVENT: a submission. The store moved, so the first derivation sees
        # the new Job at once.
        submit(self.jobs, submission(jobs=[gated]))
        self.assertEqual(self.state_of("job-a/implementation"), "queued")
        # EVENT: the admission (sweep act; writes this store's receipt).
        sweep(self.jobs, self.acts, now=NOW)
        self.assertEqual(self.state_of("job-a/implementation"), "offered")
        self.assertEqual(self.status_state("job-a/implementation"), "offered")
        # EVENT: the canonical claim, recorded by the manager (fake journal
        # plus watermark) and adopted by the next sweep.
        offer_id, attempt_id = identities(self.jobs.authority_uuid,
                                          "job-a/implementation", 1)
        self.acts.committed("claim", offer_id, {"offer_id": offer_id,
                                                "state": "claimed"})
        self.acts.observed("job-a/implementation", claimed_by=True)
        sweep(self.jobs, self.acts, now=NOW)
        self.assertEqual(self.state_of("job-a/implementation"), "claimed")
        # EVENT: the runtime attach (engine).
        self.acts.observed("job-a/implementation", claimed_by=True,
                           runtime={"attempt_id": attempt_id,
                                    "runtime_id": "runtime-1",
                                    "execution_runtime": "running",
                                    "cleanup": None, "assignment": None})
        self.assertEqual(self.state_of("job-a/implementation"), "starting")
        # EVENT: the exchange answer (provider).
        self.acts.commanded("job-a/implementation", state="answered")
        self.assertEqual(self.state_of("job-a/implementation"), "answering")
        # EVENT: the frozen output (provider ending; cleanup settled).
        self.acts.frozen("job-a/implementation", "completed")
        self.assertEqual(self.state_of("job-a/implementation"), "completed")
        self.assertEqual(self.status_state("job-a/implementation"),
                         "completed")
        # ...and the dependent gate opens on the very next sweep.
        report = sweep(self.jobs, self.acts, now=SOON)
        self.assertIn(("admit", "job-a/review"), self.acts.calls)
        self.assertEqual(self.state_of("job-a/review"), "offered")

    def test_a_canonical_offer_ending_reaches_the_next_sweep(self):
        submit(self.jobs, submission(jobs=[job("job-c")]))
        sweep(self.jobs, self.acts, now=NOW)
        offer_id, attempt_id = identities(self.jobs.authority_uuid,
                                          "job-c/implementation", 1)
        # EVENT: the canonical store ends the offer (a replaceable ending).
        self.acts.canonical_state(offer_id, attempt_id,
                                  "abandoned-after-restart")
        sweep(self.jobs, self.acts, now=SOON)
        # The ended episode was recorded and replaced on that same tick.
        from baton_v12.job_manager import episodes
        history = episodes.episodes_of(self.jobs, "job-c/implementation")
        self.assertEqual([one["ended_state"] for one in history][:1],
                         ["abandoned-after-restart"])
        self.assertEqual(len(history), 2)

    def test_an_engine_refresh_reaches_the_projection(self):
        submit(self.jobs, submission(jobs=[job("job-d")]))
        sweep(self.jobs, self.acts, now=NOW)
        offer_id, attempt_id = identities(self.jobs.authority_uuid,
                                          "job-d/implementation", 1)
        self.acts.committed("claim", offer_id, {"offer_id": offer_id,
                                                "state": "claimed"})
        self.acts.observed("job-d/implementation", claimed_by=True,
                           runtime={"attempt_id": attempt_id,
                                    "runtime_id": "runtime-d",
                                    "execution_runtime": "running",
                                    "cleanup": None, "assignment": None})
        self.acts.commanded("job-d/implementation", state="working")
        self.assertEqual(self.state_of("job-d/implementation"), "running")
        # EVENT: the engine reports the runtime gone (fake engine refresh).
        self.acts.refreshed("job-d/implementation", "quiescent")
        sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(self.state_of("job-d/implementation"), "exceptional")


class LiveAttemptsAreNeverCached(CacheCase):

    def test_a_running_attempt_is_reobserved_without_any_store_change(self):
        submit(self.jobs, submission(jobs=[job("job-e")]))
        sweep(self.jobs, self.acts, now=NOW)
        offer_id, attempt_id = identities(self.jobs.authority_uuid,
                                          "job-e/implementation", 1)
        self.acts.committed("claim", offer_id, {"offer_id": offer_id,
                                                "state": "claimed"})
        self.acts.observed("job-e/implementation", claimed_by=True,
                           runtime={"attempt_id": attempt_id,
                                    "runtime_id": "runtime-e",
                                    "execution_runtime": "running",
                                    "cleanup": None, "assignment": None})
        projection.stage_states(self.jobs, self.acts)
        before = self.acts.observe_count
        projection.stage_states(self.jobs, self.acts)
        self.assertGreater(self.acts.observe_count, before,
                           "a running attempt must be re-observed on every "
                           "derivation; its exchange moves through files no "
                           "store watermark covers")
        # The same attempt, quiescent with a settled cleanup, IS reused.
        self.acts.frozen("job-e/implementation", "completed")
        projection.stage_states(self.jobs, self.acts)
        settled = self.acts.observe_count
        projection.stage_states(self.jobs, self.acts)
        self.assertEqual(self.acts.observe_count, settled)


class IntegrationObservationsAreNeverCached(unittest.TestCase):
    """04I: an integration stage's observation also reads the integration
    coordinator and the Authority, which the control-store watermark does not
    cover. A model-free import completes there with no control-store write, so
    a cached quiet answer would hide the completion; a worker stage's quiet
    answer is still reused."""

    def test_an_integration_stage_is_reobserved_on_an_unchanged_control_store(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            control = _Marked(os.path.join(root, "marks.db"))
            self.addCleanup(control.close)
            control.bump()
            cache = projection_cache.ObservationCache(control)
            quiet = {"runtime": None, "exchange": None, "integration": None}
            for kind, expected in (("integration", 2), ("implementation", 1)):
                acquired = []
                stage = {"stage_id": "job-a/" + kind, "episode": 1, "attempt_id": "attempt-" + kind,
                         "offer_id": "offer-" + kind, "kind": kind}
                for _ in range(2):
                    cache.observed(stage, lambda: acquired.append(1) or dict(quiet))
                self.assertEqual(len(acquired), expected, kind)


class AnEndedRuntimeReadsNoInbox(CacheCase):
    """02T: the serving inbox tick delivers only where a process can read.

    `StageExecution._inbox_tick` re-adopts an attempt's launch to write inbox
    pages into its exchange. A `quiescent` or `destroyed` runtime has no
    process left to fetch them, and re-adopting every finished attempt's
    launch (manifest digests included) made the idle tick's cost proportional
    to history rather than to activity. An `uncertain` runtime keeps
    receiving: a container this manager cannot see may still be reading. The
    stores and the live episode are real; the allocation and runtime rows are
    the control store's seam, supplied here directly.
    """

    def test_only_a_runtime_a_process_can_read_receives_delivery(self):
        from types import SimpleNamespace
        from unittest import mock
        from tools import stage_execution

        submit(self.jobs, submission(jobs=[job("job-i")]))
        sweep(self.jobs, self.acts, now=NOW)
        worker = mock.Mock()
        worker._adopted.return_value = None
        composed = stage_execution.StageExecution(
            None, authority=None, integration=None,
            workers=[{"worker_id": "worker-1",
                      "operations": SimpleNamespace(_worker=worker)}],
            given={},
            deployment=SimpleNamespace(jobs=self.jobs, control=object(),
                                       publication=None,
                                       integration_profile=None))

        live = {row[0] for row in self.jobs._connection.execute(
            "SELECT attempt_id FROM episodes WHERE ended_state IS NULL")}
        self.assertTrue(live)

        visited = []

        def adoptions(runtime, readable=live):
            worker._adopted.reset_mock()
            with mock.patch.object(stage_execution, "inbox_readable_attempts",
                                   return_value=set(readable)), \
                 mock.patch.object(stage_execution, "allocation_of",
                                   return_value={"worker_id": "worker-1"}), \
                 mock.patch.object(stage_execution, "runtime_axes_of",
                                   side_effect=lambda *_: visited.append(1) or runtime), \
                 mock.patch.object(stage_execution, "attempt_runtime_of",
                                   side_effect=AssertionError("047b: the inbox tick composes no attribution diagnostic")):
                composed._inbox_tick()
            return worker._adopted.call_count

        def runtime(word):
            return {"runtime_id": "runtime-1", "execution_runtime": word,
                    "cleanup": None, "assignment": None}

        for word, delivered in (("running", 1), ("start-requested", 1),
                                ("uncertain", 1), ("quiescent", 0),
                                ("destroyed", 0)):
            with self.subTest(execution_runtime=word):
                self.assertEqual(adoptions(runtime(word)), delivered)
        # The prior skips are kept: no runtime row, and no started runtime.
        self.assertEqual(adoptions(None), 0)
        self.assertEqual(adoptions(dict(runtime("running"),
                                        runtime_id=None)), 0)
        # 047b: ONLY ATTEMPTS WITH POSSIBLE INBOX WORK ARE VISITED. When the
        # control store names no readable runtime, no stage is visited at all.
        visited.clear()
        self.assertEqual(adoptions(runtime("running"), readable=()), 0)
        self.assertEqual(adoptions(runtime("running"), readable={"attempt-elsewhere"}), 0)
        self.assertEqual(visited, [])


class IdleCostIsProportionalToChange(CacheCase):
    """The acceptance shape: ~100 Works/50 Jobs, no activity."""

    def test_idle_sweeps_reuse_the_snapshot_and_every_observation(self):
        acceptance_fixture(self)
        sweep(self.jobs, self.acts, now=NOW)
        retained = getattr(self.jobs, "_projection_snapshot_cache")
        kept = retained["snapshot"]
        # THE RETAINED ENTRY HOLDS NO CLOCK-DERIVED VALUE (owner ruling
        # 2026-12-14): the control evaluations are computed per read and
        # travel only on the returned copy.
        self.assertNotIn("controls", kept)
        self.assertNotIn("now", retained)
        observed = self.acts.observe_count
        started = time.monotonic()
        rounds = 20
        for _ in range(rounds):
            sweep(self.jobs, self.acts, now=NOW)
        elapsed = (time.monotonic() - started) / rounds
        # NO RE-DERIVATION AT ALL: the snapshot object is the retained one and
        # not one canonical observation was re-acquired across 20 idle ticks.
        self.assertIs(getattr(self.jobs, "_projection_snapshot_cache")
                      ["snapshot"], kept)
        self.assertEqual(self.acts.observe_count, observed)
        # The acceptance CPU bound, with margin for a loaded CI host: under
        # 2% of a 5-second tick is 0.1 s; an idle tick that re-derived would
        # cost this fixture far more than that.
        self.assertLess(elapsed, 0.1,
                        "an idle tick must cost ~nothing; measured %.3fs"
                        % elapsed)

    def test_one_event_updates_status_within_one_tick(self):
        # The status TIMING acceptance is deliberately not asserted here: a
        # warmed in-process projection is not the measured surface (owner
        # ruling 2026-12-14). The bound lives on the real detached status CLI
        # read path in tests.tools.test_offline_job_status.
        acceptance_fixture(self)
        sweep(self.jobs, self.acts, now=NOW)
        document = status(self.jobs, self.acts, observed_at=NOW)
        self.assertEqual(len(document["jobs"]), 50)
        self.assertEqual(
            {stage["state"] for one in document["jobs"]
             for stage in one["stages"]}, {"completed"})
        # ONE NEW EVENT -- a canonical offer expiry -- reaches the next tick.
        offer_id, attempt_id = identities(self.jobs.authority_uuid,
                                          "job-007/review", 1)
        self.acts.canonical_state(offer_id, attempt_id, "expired")
        sweep(self.jobs, self.acts, now=SOON)
        after = status(self.jobs, self.acts, observed_at=SOON)
        held = {stage["stage_id"]: stage for one in after["jobs"]
                for stage in one["stages"]}
        self.assertEqual(held["job-007/review"]["episodes"][0]["ended_state"],
                         "expired")

    def test_a_deadline_is_reached_on_an_unchanged_store(self):
        """Time-triggered facts are never served stale from the cache."""
        from tests.job_manager.test_job_control import JOB_SECONDS, at, controlled
        submit(self.jobs, controlled("job-t"))
        sweep(self.jobs, self.acts, now=NOW)
        snapshot = projection.materialized(self.jobs)
        evaluation = snapshot["controls"]["job-t"]
        self.assertIsNotNone(evaluation)
        deadline = evaluation["job"]["deadline_at"]
        self.assertFalse(evaluation["job"]["reached"])
        # No store write happens between the two reads; only the clock moves
        # past the deadline. The cache HIT is proved by the shared retained
        # members (each read returns its own copy, carrying evaluations the
        # retained entry never holds), and the evaluation at the later
        # instant reaches the deadline.
        self.instants.append(at(JOB_SECONDS + 60))
        again = projection.materialized(self.jobs)
        self.assertIsNot(again, snapshot)
        for member in ("stages", "jobs", "owned", "store"):
            self.assertIs(again[member], snapshot[member])
        self.assertNotIn(
            "controls",
            getattr(self.jobs, "_projection_snapshot_cache")["snapshot"])
        self.assertTrue(again["controls"]["job-t"]["job"]["reached"])
        self.assertFalse(snapshot["controls"]["job-t"]["job"]["reached"])

    def test_a_watermark_advance_is_read_live_on_a_cache_hit(self):
        """The reviewer's reproduction (owner ruling 2026-12-14): advance
        the trusted-clock watermark to NOW+1000 with the sweep's own
        discounted write, then read at NOW+500. The discount keeps the
        retained snapshot valid while its detached `meta` row still says
        NOW, so an evaluation against the detached row would call the
        rolled-back clock trusted; the cached read must instead answer
        exactly the live evaluation -- `uncertain` against the NOW+1000
        watermark -- because the watermark is read live on every read."""
        from baton_v12.job_manager import job_control
        from tests.job_manager.test_job_control import at, controlled
        submit(self.jobs, controlled("job-w"))
        sweep(self.jobs, self.acts, now=NOW)
        kept = getattr(self.jobs, "_projection_snapshot_cache")["snapshot"]
        # THE SWEEP'S OWN DISCOUNTED ADVANCE, exactly `manager._control`'s
        # sequence: the event watermark does not move, so the next read is
        # a cache HIT over a detached copy whose watermark row is behind.
        before = self.jobs._connection.total_changes
        self.assertEqual(job_control.observe(self.jobs, at(1000)), at(1000))
        projection_cache.note_benign_changes(
            self.jobs, self.jobs._connection.total_changes - before)
        self.assertEqual(job_control.watermark_in(kept["store"]._connection),
                         NOW)
        self.instants.append(at(500))
        held = projection.materialized(self.jobs)
        for member in ("stages", "jobs", "owned", "store"):
            self.assertIs(held[member], kept[member])
        live = job_control.evaluate(self.jobs._connection, "job-w", at(500))
        self.assertEqual(live["timing"], "uncertain")
        self.assertEqual(live["watermark"], at(1000))
        self.assertEqual(held["controls"]["job-w"], live)


if __name__ == "__main__":
    unittest.main()


class JournalScansAreKeyedOnTheWatermark(JobManagerCase):
    """047: whole-journal scans decode once per store CHANGE.

    SIMULATION LABEL: real Job store and real sweep, poll predicates and
    status derivation; FakeOperations stands in for the provider/engine side.
    The journal is grown with real dispatch intents/ends and real inbox
    `fetched` records. Cost is counted as JSON decodes, which is what grew.
    """

    def grown(self, size):
        import json as _json
        from baton_v12.job_manager import admission_drain, worker_inbox
        from baton_v12.job_manager.store import job_signature
        self.job_path = os.path.join(self.root, "jobs-%d.sqlite3" % size)
        store = self.store()
        operations = FakeOperations()
        submit(store, submission(jobs=[job("job-a")]))
        sweep(store, operations, now=NOW)
        for n in range(size // 4):
            intent = admission_drain.begin_effect(store, dict(attempt_id="old-%d" % n, job_id="job-old"), "admit")
            admission_drain.end_effect(store, intent)
        for n in range(size // 2):
            operands = dict(job_id="job-a", attempt_id="old-%d" % n, last_sequence=1)
            store.transact("fetched-%d" % n, worker_inbox.FETCHED, job_signature(worker_inbox.FETCHED, operands), lambda _, one=operands: one)
        return store, operations, _json

    def poll(self, store):
        from baton_v12.job_manager import admission_drain, owner_phase_start, owner_settlement, recovery_admission
        return (admission_drain.pending_effects(store), owner_phase_start.queued(store),
                owner_settlement.queued(store), recovery_admission.pending(store))

    def idle_decodes(self, size):
        from unittest import mock
        store, operations, json_module = self.grown(size)
        loads = json_module.loads
        for _ in range(2):  # warm: the first derivations after growth decode once
            sweep(store, operations, now=LATER)
            self.poll(store)
            status(store, operations, observed_at=LATER)
        counted = []
        with mock.patch("json.loads", side_effect=lambda *a, **k: counted.append(1) or loads(*a, **k)):
            for _ in range(3):
                sweep(store, operations, now=LATER)
                for _ in range(5):
                    self.poll(store)
                status(store, operations, observed_at=LATER)
        return len(counted), store

    def test_idle_tick_poll_and_status_cost_stays_flat_as_the_journal_grows(self):
        small, _ = self.idle_decodes(500)
        large, _ = self.idle_decodes(5000)
        self.assertLess(large, small + 50, "idle decodes grew with the journal: %d at 500 ops, %d at 5000" % (small, large))

    def test_a_single_new_event_is_seen_on_the_next_call(self):
        from baton_v12.job_manager import admission_drain, main_thread, worker_inbox
        from baton_v12.job_manager.store import job_signature
        _, store = self.idle_decodes(500)
        settled = admission_drain.pending_effects(store)
        intent = admission_drain.begin_effect(store, dict(attempt_id="new-1", job_id="job-new"), "admit")
        self.assertEqual([one["operation_id"] for one in admission_drain.pending_effects(store)],
                         [one["operation_id"] for one in settled] + [intent["operation_id"]])
        admission_drain.end_effect(store, intent)
        self.assertEqual(admission_drain.pending_effects(store), settled)
        # A write by ANOTHER connection (a CLI process) is seen too.
        before = worker_inbox.fetched_of(store, "job-a", "new-attempt")
        self.assertIsNone(before)
        other = self.store(incarnation="cli")
        operands = dict(job_id="job-a", attempt_id="new-attempt", last_sequence=7)
        other.transact("fetched-new", worker_inbox.FETCHED, job_signature(worker_inbox.FETCHED, operands), lambda _: operands)
        self.assertEqual(worker_inbox.fetched_of(store, "job-a", "new-attempt"), 7)
        # Callers own their copies: mutating an answer never changes the next one.
        main_thread._records(store, worker_inbox.FETCHED, "job-a").clear()
        self.assertTrue(main_thread._records(store, worker_inbox.FETCHED, "job-a"))

    def test_the_serving_poll_runs_its_predicates_only_after_the_store_moves(self):
        from tools.job_manager import _QuietPoll
        store = self.store()
        calls = []
        poll = _QuietPoll(store, lambda: calls.append(1) or False)
        for _ in range(10):
            self.assertFalse(poll())
        self.assertEqual(len(calls), 1)
        other = self.store(incarnation="cli")
        submit(other, submission(jobs=[job("job-z")]))
        self.assertFalse(poll())
        self.assertEqual(len(calls), 2)
        found = _QuietPoll(store, lambda: calls.append(1) or True)
        self.assertTrue(found())
        self.assertTrue(found())  # a true answer is never remembered
        self.assertEqual(len(calls), 4)


class AnOpenTransactionIsNeverCached(JobManagerCase):
    """047 review: rows written inside a transaction and rolled back are never
    served from a memo or a remembered quiet poll."""

    def uncommitted_effect(self, store):
        """BEGIN, then one dispatch intent copied from a committed one. Answers its id."""
        from baton_v12.job_manager import admission_drain
        connection = store._connection
        row = dict(connection.execute("SELECT * FROM operations WHERE kind = ? LIMIT 1", (admission_drain.EFFECT_KIND,)).fetchone())
        connection.execute("BEGIN")
        row["operation_id"] = admission_drain.EFFECT_KIND + ":admit:rolled-back"
        import json as _json
        row["result"] = _json.dumps(dict(_json.loads(row["result"]), operation_id=row["operation_id"], attempt_id="rolled-back"))
        connection.execute("INSERT INTO operations (" + ", ".join(row) + ") VALUES (" + ", ".join("?" for _ in row) + ")", tuple(row.values()))
        return row["operation_id"]

    def setUp(self):
        super().setUp()
        from baton_v12.job_manager import admission_drain
        self.jobs = self.store()
        intent = admission_drain.begin_effect(self.jobs, dict(attempt_id="seed", job_id="job-seed"), "admit")
        admission_drain.end_effect(self.jobs, intent)

    def test_each_memoized_scan_reflects_a_rollback(self):
        from baton_v12.job_manager import admission_drain, ending, main_thread, owner_phase_start, owner_settlement, recovery_admission, worker_inbox
        scans = [lambda: [one["operation_id"] for one in admission_drain.pending_effects(self.jobs)],
                 lambda: ending.pending_endings(self.jobs), lambda: recovery_admission.pending(self.jobs),
                 lambda: owner_phase_start.queued(self.jobs), lambda: owner_settlement.queued(self.jobs),
                 lambda: main_thread._records(self.jobs, worker_inbox.FETCHED, "job-a")]
        committed = [scan() for scan in scans]
        written = self.uncommitted_effect(self.jobs)
        self.assertIn(written, scans[0]())          # the transaction sees its own row
        for scan in scans[1:]:
            scan()                                   # every scan read inside it
        self.jobs._connection.rollback()
        self.assertEqual([scan() for scan in scans], committed)
        self.assertNotIn(written, scans[0]())

    def test_the_poll_reflects_a_rollback(self):
        from baton_v12.job_manager import admission_drain
        from tools.job_manager import _QuietPoll
        poll = _QuietPoll(self.jobs, lambda: bool(admission_drain.pending_effects(self.jobs)))
        self.assertFalse(poll())
        self.uncommitted_effect(self.jobs)
        self.assertTrue(poll())
        self.jobs._connection.rollback()
        self.assertFalse(poll())
        # A quiet answer read inside a transaction is not remembered either.
        quiet = []
        remembered = _QuietPoll(self.jobs, lambda: quiet.append(1) or False)
        self.jobs._connection.execute("BEGIN")
        remembered()
        self.jobs._connection.rollback()
        remembered()
        self.assertEqual(len(quiet), 2)


class ReEntryReconcilesOnlyWhenSomethingMoved(CacheCase):
    """047b: the serving loop re-entered after an early wake recovers again
    only when a store moved; otherwise it sweeps once and keeps serving."""

    def test_serve_sweeps_instead_of_reconciling_on_a_quiet_reentry(self):
        from unittest import mock
        from baton_v12.job_manager import manager
        called = []
        with mock.patch.object(manager, "reconcile", side_effect=lambda *a, **k: called.append("reconcile") or {}), \
             mock.patch.object(manager, "sweep", side_effect=lambda *a, **k: called.append("sweep") or {}):
            manager.serve(self.jobs, self.acts, clock=lambda: NOW, sleep=lambda _: None,
                          should_continue=lambda: False)
            manager.serve(self.jobs, self.acts, clock=lambda: NOW, sleep=lambda _: None,
                          should_continue=lambda: False, reconcile_first=False)
        self.assertEqual(called, ["reconcile", "sweep"])

    def test_the_serving_marks_move_with_either_store_and_not_inside_a_transaction(self):
        from tools.job_manager import _serving_marks
        control = self.control()
        quiet = _serving_marks(self.jobs, control)
        self.assertIsNotNone(quiet)
        self.assertEqual(_serving_marks(self.jobs, control), quiet)
        submit(self.jobs, submission(jobs=[job("job-moved")]))
        moved = _serving_marks(self.jobs, control)
        self.assertNotEqual(moved, quiet)
        self.jobs._connection.execute("BEGIN")
        self.assertIsNone(_serving_marks(self.jobs, control))
        self.jobs._connection.rollback()


class TheStackSamplerIsOptIn(unittest.TestCase):

    def test_off_by_default_and_writes_folded_stacks_when_asked(self):
        import tempfile
        import threading
        from tools.job_manager import STACK_SAMPLES, _stack_sampler
        self.assertIsNone(_stack_sampler({}))
        path = os.path.join(tempfile.mkdtemp(prefix="v12-sampler-"), "samples.txt")
        busy = threading.Event()

        def spin():
            while not busy.is_set():
                sum(range(1000))
        worker = threading.Thread(target=spin)
        worker.start()
        try:
            sampler = _stack_sampler({STACK_SAMPLES: path, "BATON_V12_STACK_SAMPLE_SECONDS": "0.01"}, thread_id=worker.ident)
            time.sleep(0.2)
            sampler.final()  # what atexit runs: stop and flush while the target still runs
            self.assertFalse(sampler.is_alive())
        finally:
            busy.set()
            worker.join()
        text = open(path, encoding="utf-8").read()
        self.assertTrue(text.startswith("# baton-v12 stack samples: "))
        self.assertIn(":spin:", text)
