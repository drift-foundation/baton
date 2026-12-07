"""W146904611990824743757091302167922811610: prerequisite observations grow.

An unchanged prerequisite state must not append a new observation on every
serving sweep, and deriving a Job's CURRENT gate must not decode that Job's
whole observation history. Both costs were found in a field profile of an
aged serving manager. These fixtures reproduce them deterministically.

SIMULATION LABEL. Real Job and control stores, the real Authority, the real
`reconcile`/`sweep` serving path and the real status read (`projection.status`)
over a disposable installed instance; the engine is the connected-startup
fixture's fake. No live engine, provider or field store is touched.

The aged history is seeded with the exact pre-correction writer
(`work_dependencies.refresh`'s journal of an identical value under a new
operation id and `observed_at`), so it reproduces what an instance served
by the uncorrected build has already stored.
"""
from tests.job_manager.fixtures import admitted_submit as admitted_document
import json
import sys
import time
from pathlib import Path
from unittest import mock
from uuid import uuid4

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import status as projected
from baton_v12.job_manager import submission, sweep, work_dependencies
from baton_v12.job_manager.store import job_signature
from tests.job_manager import fixtures
from tests.tools import test_parked_work_nomination as nomination
from tests.tools import test_parked_work_dependencies as _dependencies


class _CountingJson:
    """`work_dependencies.json`, counting every document it decodes."""

    def __init__(self):
        self.decoded = 0

    def __getattr__(self, name):
        return getattr(json, name)

    def loads(self, *args, **kwargs):
        self.decoded += 1
        return json.loads(*args, **kwargs)


def _observations(store, job_id=None):
    rows = store._connection.execute(
        "SELECT result FROM operations WHERE kind=? AND state='committed' ORDER BY rowid",
        (work_dependencies.OBSERVE,)).fetchall()
    values = [json.loads(row[0]) for row in rows]
    return [value for value in values if job_id is None or value["job_id"] == job_id]


def _measure(case, **facts):
    print("MEASURE " + json.dumps(dict(case=case, **facts), sort_keys=True), file=sys.stderr, flush=True)


def _hide_inherited(namespace, *bases):
    for base in bases:
        for name in dir(base):
            if name.startswith("test_") and name not in namespace:
                namespace[name] = None


class ServingSweepsDoNotGrowObservations(nomination.JoinedNomination):
    """The real serving sweep and status read, two gated Jobs.

    A: nominated with an EMPTY prerequisite list (open gate, admitted).
    B: nominated with one unmet prerequisite on A (closed gate).
    """
    command = _dependencies.Dependencies.command
    add = _dependencies.Dependencies.add

    def two_gated_jobs(self):
        held = self.deployment()
        self.capture_pair()
        self.edge = self.add()
        self.start()
        self.a = self.start(work=self.captures[0]["work_id"], job_id=str(uuid4()),
                            request_file=str(Path(self.root, "a.json")))["job_id"]
        self.adopted(held)
        self.ticked(held, rounds=3)
        store = held["jobs"]
        self.assertEqual(work_dependencies.observation(store, self.a)["prerequisites"], [])
        self.assertTrue(work_dependencies.gate(store, self.a)["open"])
        self.assertFalse(work_dependencies.gate(store, self.job)["open"])
        return held

    def counts(self, store):
        return {"A_empty_list": len(_observations(store, self.a)), "B_blocked": len(_observations(store, self.job))}

    def test_allocation_rechecks_evidence_after_an_open_observation(self):
        from baton_v12.job_manager import scheduler, submission
        held = self.deployment()
        self.capture_pair()
        self.start()
        self.adopted(held)
        store = held["jobs"]
        with Authority.open(self.owned["authority_store"]) as authority:
            work_dependencies.refresh(store, authority)
        self.assertTrue(work_dependencies.gate(store, self.job)["open"])
        stage = submission.stages_of(store, self.job)[0]
        with mock.patch.object(Authority, "work_selection", side_effect=OSError("evidence lost before allocation")):
            with self.assertRaisesRegex(ContractRefusal, "evidence unavailable"):
                held["composed"].pooled.admit(stage, {})
        self.assertFalse(work_dependencies.gate(store, self.job)["open"])
        self.assertEqual(scheduler.allocation_rows(store), [])
        self.assertEqual(self.engine.starts, [])

    def test_one_hundred_unchanged_sweeps_append_no_observation(self):
        held = self.two_gated_jobs()
        gates = {job: work_dependencies.gate(held["jobs"], job) for job in (self.a, self.job)}
        before = self.counts(held["jobs"])
        started = time.monotonic()
        self.ticked(held, rounds=100)
        seconds = time.monotonic() - started
        after = self.counts(held["jobs"])
        _measure("writes-across-100-unchanged-sweeps", before=before, after=after,
                 appended={key: after[key] - before[key] for key in after}, seconds=round(seconds, 3))
        # The decision did not change, so neither may its evidence.
        for job, gate in gates.items():
            now = work_dependencies.gate(held["jobs"], job)
            self.assertEqual((now["open"], now["state"]), (gate["open"], gate["state"]))
        self.assertEqual(after, before)

    def seed_history(self, store, rounds):
        """The uncorrected writer, `rounds` times for each Job, interleaved."""
        latest = {job: _observations(store, job)[-1] for job in (self.a, self.job)}
        for _ in range(rounds):
            for value in latest.values():
                value = dict(value, observed_at=store._now())
                store.transact(str(uuid4()), work_dependencies.OBSERVE,
                               job_signature(work_dependencies.OBSERVE, value),
                               lambda connection, value=value: value)

    def decoded(self, call):
        counter = _CountingJson()
        started = time.monotonic()
        with mock.patch.object(work_dependencies, "json", counter):
            call()
        return counter.decoded, round(time.monotonic() - started, 4)

    def test_lookup_skips_other_jobs_even_when_this_job_has_no_observation(self):
        store = self.two_gated_jobs()["jobs"]
        self.seed_history(store, 1000)
        history = _observations(store)
        latest_a = next(value for value in reversed(history) if value["job_id"] == self.a)
        self.assertEqual(history[-1]["job_id"], self.job)
        missing = str(uuid4())
        admitted_document(store, fixtures.submission(jobs=[fixtures.job(missing)]))
        misses, miss_seconds = self.decoded(
            lambda: self.assertIsNone(work_dependencies.gate(store, missing)))
        hits, hit_seconds = self.decoded(
            lambda: self.assertEqual(work_dependencies.observation(store, self.a), latest_a))
        _measure("mixed-job-lookup", rows=len(history), miss_decodes=misses, hit_decodes=hits,
                 miss_seconds=miss_seconds, hit_seconds=hit_seconds)
        self.assertEqual((misses, hits), (0, 1))

    def test_current_gates_do_not_decode_the_observation_history(self):
        held = self.two_gated_jobs()
        store = held["jobs"]
        measured = []
        for rounds in (0, 250, 2250):
            self.seed_history(store, rounds)
            history = len(_observations(store))
            status_decodes, status_seconds = self.decoded(
                lambda: projected(store, held["composed"], observed_at=fixtures.NOW))
            sweep_decodes, sweep_seconds = self.decoded(
                lambda: sweep(store, held["composed"], now=fixtures.NOW))
            measured.append(dict(observation_rows=history, status_decodes=status_decodes,
                                 status_seconds=status_seconds, sweep_decodes=sweep_decodes,
                                 sweep_seconds=sweep_seconds))
        _measure("decodes-for-current-gates", points=measured)
        smallest, largest = measured[0], measured[-1]
        self.assertGreater(largest["observation_rows"], 4000)
        # What a current gate costs must not depend on how long the instance
        # has been serving. A small constant slack covers the sweep's own
        # admissions, which are independent of history.
        self.assertEqual(largest["status_decodes"], smallest["status_decodes"])
        self.assertLessEqual(largest["sweep_decodes"], smallest["sweep_decodes"] + 8)
        self.assertLess(largest["status_decodes"], 200)

    def test_schema_reuse_in_aged_sweeps_and_fresh_observations(self):
        from collections import Counter
        from statistics import median
        from baton_v12.contracts import validate
        from baton_v12.job_manager import reconcile

        held = self.two_gated_jobs()
        self.seed_history(held["jobs"], 2500)
        validate._SCHEMA_SUCCESSES.clear()
        self.addCleanup(validate._SCHEMA_SUCCESSES.clear)
        original = type(validate._WORKER_CONTROL).iter_errors
        checks = Counter()
        requests = Counter()
        original_validate = validate._validate_with
        def requested(validator, document, **kwargs):
            requests[(validator.schema["$id"], validator.schema.get("$ref"),
                      json.dumps(document, sort_keys=True))] += 1
            return original_validate(validator, document, **kwargs)
        def counted(validator, document, *args, **kwargs):
            if any(validator is owned for owned in validate._OWNED_VALIDATORS):
                checks[(validator.schema["$id"], validator.schema.get("$ref"),
                        json.dumps(document, sort_keys=True))] += 1
            return original(validator, document, *args, **kwargs)

        results = {}
        reports = {}
        decisions = {}
        for mode, limit in (("off", 0), ("cold", 1024), ("warm", 1024), ("eviction", 2)):
            if mode != "warm":
                validate._SCHEMA_SUCCESSES.clear()
            checks.clear()
            requests.clear()
            elapsed, per_sweep, observed = [], [], []
            with mock.patch.object(validate, "_SCHEMA_CACHE_LIMIT", limit), mock.patch.object(type(validate._WORKER_CONTROL), "iter_errors", counted), mock.patch.object(validate, "_validate_with", requested):
                for _ in range(4):
                    before = sum(checks.values())
                    started = time.perf_counter()
                    observed.append(sweep(held["jobs"], held["composed"], now=fixtures.NOW))
                    elapsed.append(time.perf_counter() - started)
                    per_sweep.append(sum(checks.values()) - before)
                results[mode] = dict(validations=sum(checks.values()), per_sweep=per_sweep,
                                     requests=sum(requests.values()), distinct_documents=len({key[2] for key in requests}),
                                     schema_identities=sorted({str(key[:2]) for key in requests}),
                                     median_seconds=round(median(elapsed), 6), retained=len(validate._SCHEMA_SUCCESSES))
                checks.clear()
                requests.clear()
                started = time.perf_counter()
                decisions[mode] = projected(held["jobs"], held["composed"], observed_at=fixtures.NOW)
                results[mode]["status"] = dict(seconds=round(time.perf_counter() - started, 6),
                                              validations=sum(checks.values()), requests=sum(requests.values()))
            reports[mode] = observed
        for mode in ("cold", "warm", "eviction"):
            self.assertEqual(reports[mode], reports["off"])
            self.assertEqual(decisions[mode], decisions["off"])
            self.assertEqual(results[mode]["distinct_documents"], results["off"]["distinct_documents"])
            self.assertEqual(results[mode]["schema_identities"], results["off"]["schema_identities"])
        self.assertGreater(results["off"]["validations"], 0)
        self.assertGreater(results["cold"]["per_sweep"][0], 0)
        self.assertEqual(results["cold"]["per_sweep"][1:], [0, 0, 0])
        self.assertEqual(results["warm"]["validations"], 0)
        self.assertGreater(results["eviction"]["validations"], results["cold"]["validations"])
        self.assertLessEqual(results["eviction"]["retained"], 2)
        _measure("schema-reuse-aged-5000-observations", modes=results)

        # A warm contract cache cannot stand in for a new engine observation.
        # This is the fixture's fake runtime, changed at its normal boundary.
        before = len(self.engine.vectors)
        self.engine.stopped = True
        reconcile(held["jobs"], held["composed"], now=fixtures.NOW)
        after = projected(held["jobs"], held["composed"], observed_at=fixtures.NOW)
        self.assertGreater(len(self.engine.vectors), before)
        def states(report):
            return [(job["job_id"], stage["kind"], stage["state"])
                    for job in report["jobs"] for stage in job["stages"]]
        self.assertNotEqual(states(after), states(decisions["warm"]))

    _hide_inherited(locals(), nomination.JoinedNomination)


class ObservationsRecordChangesOnly(nomination.NominationCase):
    """The prerequisite refresh itself, across the changes that DO matter."""
    command = _dependencies.Dependencies.command
    add = _dependencies.Dependencies.add
    remove = _dependencies.Dependencies.remove
    mark = _dependencies.Dependencies.mark
    refresh = _dependencies.Dependencies.refresh
    nominate_a = _dependencies.Dependencies.nominate_a

    def blocked_pair(self):
        self.edge = self.add()
        self.start()
        self.a = self.nominate_a()["job_id"]
        store, _ = self.rows()
        self.refresh(store)
        return store

    def appended(self, store, action, job_id=None):
        before = len(_observations(store, job_id))
        action()
        return len(_observations(store, job_id)) - before

    def test_empty_list_and_blocked_jobs_append_nothing_when_unchanged(self):
        store = self.blocked_pair()
        self.assertEqual(work_dependencies.observation(store, self.a)["prerequisites"], [])
        appended = self.appended(store, lambda: [self.refresh(store) for _ in range(100)])
        _measure("writes-across-100-direct-refreshes", appended=appended)
        self.assertEqual(appended, 0)
        self.assertTrue(work_dependencies.gate(store, self.a)["open"])
        self.assertFalse(work_dependencies.gate(store, self.job)["open"])

    def test_prerequisite_completion_is_recorded_once(self):
        store = self.blocked_pair()
        self.mark(self.a)
        self.assertEqual(self.appended(store, lambda: self.refresh(store)), 1)
        self.assertTrue(work_dependencies.gate(store, self.job)["open"])
        self.assertEqual(self.appended(store, lambda: [self.refresh(store) for _ in range(5)]), 0)
        self.assertTrue(work_dependencies.gate(store, self.job)["open"])

    def test_a_to_b_to_a_preserves_history_and_first_recorded_timestamps(self):
        store = self.blocked_pair()
        before = _observations(store, self.job)
        first = before[-1]
        lost_at, recovered_at = "2026-12-02T12:00:00Z", "2026-12-02T12:01:00Z"
        with mock.patch.object(store, "_now", return_value=lost_at):
            self.refresh(store)
            self.assertEqual(_observations(store, self.job), before)
            with mock.patch.object(Authority, "work_selection", side_effect=OSError("temporary outage")):
                self.refresh(store)
                self.refresh(store)
        with mock.patch.object(store, "_now", return_value=recovered_at):
            self.refresh(store)
            self.refresh(store)
        history = _observations(store, self.job)
        self.assertEqual(history[:-2], before)
        self.assertEqual([value["observed_at"] for value in history[-2:]], [lost_at, recovered_at])
        self.assertEqual(history[-2]["last_evidence"], first)
        self.assertEqual({key: value for key, value in history[-1].items() if key != "observed_at"},
                         {key: value for key, value in first.items() if key != "observed_at"})

    def test_unavailable_evidence_is_recorded_once_and_recovery_once(self):
        store = self.blocked_pair()
        healthy = work_dependencies.gate(store, self.job)
        def unavailable(*args, **kwargs):
            raise ValueError("authority briefly unavailable")
        with mock.patch.object(Authority, "work_selection", unavailable):
            # Both Jobs lose their evidence: one record each, then nothing.
            self.assertEqual(self.appended(store, lambda: self.refresh(store), self.job), 1)
            self.assertEqual(work_dependencies.observation(store, self.a)["ready"], False)
            down = work_dependencies.gate(store, self.job)
            self.assertFalse(down["open"])
            self.assertIn("prerequisite evidence unavailable", down["state"])
            self.assertEqual(down["observation"]["last_evidence"]["graph"], healthy["observation"]["graph"])
            self.assertEqual(self.appended(store, lambda: [self.refresh(store) for _ in range(5)]), 0)
        self.assertEqual(self.appended(store, lambda: self.refresh(store), self.job), 1)
        self.assertEqual(self.appended(store, lambda: [self.refresh(store) for _ in range(5)]), 0)
        recovered = work_dependencies.gate(store, self.job)
        self.assertEqual((recovered["open"], recovered["state"]), (healthy["open"], healthy["state"]))
        self.assertEqual(recovered["observation"]["graph"], healthy["observation"]["graph"])

    def test_pending_removal_closes_the_gate_and_its_import_is_recorded(self):
        store = self.blocked_pair()
        self.mark(self.a)
        self.refresh(store)
        self.assertTrue(work_dependencies.gate(store, self.job)["open"])
        before = work_dependencies.observation(store, self.job)
        original = Authority.remove_prerequisite
        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("cut after Authority removal")
        request = str(uuid4())
        with mock.patch.object(Authority, "remove_prerequisite", interrupted), self.assertRaises(RuntimeError):
            self.remove(self.edge, request)
        # Unchanged OBSERVATION, but the durable intent alone closes the gate.
        self.assertEqual(work_dependencies.gate(store, self.job)["state"], "removal pending")
        self.assertFalse(work_dependencies.gate(store, self.job)["open"])
        self.assertEqual(self.appended(store, lambda: self.refresh(store)), 1)
        self.assertFalse(work_dependencies.pending(store, self.job))
        self.assertTrue(work_dependencies.gate(store, self.job)["open"])
        removed = work_dependencies.observation(store, self.job)
        self.assertEqual(removed["prerequisites"], [])
        self.assertGreater(removed["graph"]["revision"], before["graph"]["revision"])

    def test_a_restarted_manager_does_not_record_unchanged_facts(self):
        store = self.blocked_pair()
        restarted, _ = self.rows()
        self.assertIsNot(restarted, store)
        self.assertEqual(self.appended(restarted, lambda: self.refresh(restarted)), 0)
        self.assertFalse(work_dependencies.gate(restarted, self.job)["open"])

    _hide_inherited(locals(), nomination.NominationCase)
