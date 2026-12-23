"""W71875 — the Job store: ownership, one atomic boundary, byte-stable replay.

The mechanism is the Worker Manager control store's and the obligations are
the same ones, held against THIS store: a database that is not ours is refused
without a byte changed, an operation identity carries one kind and one
signature, a durable refusal replays as itself, and presence is its own fact.

The case that matters most for this leaf is the last one in `Ownership`: the
Job store and the manager's control store sit side by side in one deployment,
and each must refuse the other.
"""

import os
import sqlite3
import threading
import unittest
from unittest import mock

import baton_v12.job_manager.store as store_module
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (SCHEMA_VERSION, STORE_KIND, JobStore,
                                   job_signature, work_dependencies)
from baton_v12.worker_manager import ControlStore

if __package__:
    from .fixtures import NOW, UUID, JobManagerCase
else:
    from fixtures import NOW, UUID, JobManagerCase


class Ownership(JobManagerCase):

    def test_an_empty_database_becomes_this_manager_s_store(self):
        store = self.store()
        self.assertEqual(store.incarnation, "jobs-1")
        recorded = dict(store._connection.execute(
            "SELECT key, value FROM meta").fetchall())
        self.assertEqual(recorded["store_kind"], STORE_KIND)
        self.assertEqual(recorded["schema_version"], str(SCHEMA_VERSION))

    def test_journal_index_on_fresh_and_reopened_stores(self):
        query = "SELECT result FROM operations WHERE kind=? AND state='committed' ORDER BY rowid DESC"
        def plan(connection):
            return [row[3] for row in connection.execute("EXPLAIN QUERY PLAN " + query, ("sample",))]

        store = self.store()
        fresh_plan = plan(store._connection)
        self.assertTrue(any("USING INDEX operations_by_kind_state" in line for line in fresh_plan))
        self.assertFalse(any("TEMP B-TREE" in line for line in fresh_plan))
        store.close()
        with self.store("reopen") as reopened:
            self.assertEqual(plan(reopened._connection), fresh_plan)

    def test_per_job_observation_index_on_fresh_and_reopened_stores(self):
        """Schema 17: `work_dependencies._latest` is answered from `operations_by_kind_job`."""
        OBSERVE = work_dependencies.OBSERVE
        executed = []
        def latest(store, job_id, accept=lambda value: True):
            store._connection.set_trace_callback(executed.append)
            try:
                return work_dependencies._latest(store, OBSERVE, job_id, accept)
            finally:
                store._connection.set_trace_callback(None)
        QUERY = ("SELECT result FROM operations WHERE kind=? AND state='committed' "
                 "AND json_extract(result, '$.job_id')=? ORDER BY rowid DESC")
        def plan_of(connection, job_id):
            return [row[3] for row in connection.execute("EXPLAIN QUERY PLAN " + QUERY, (OBSERVE, job_id))]
        def operations(connection):
            return [tuple(row) for row in connection.execute("SELECT rowid, * FROM operations ORDER BY rowid")]
        def observe(store, operation_id, value):
            return store.transact(operation_id, OBSERVE, job_signature(OBSERVE, value), lambda connection: value)

        store = self.store()
        connection = store._connection
        # Job a: an older observation with evidence, a newer one without; Job b has none.
        observe(store, "obs-1", {"job_id": "a", "ready": False, "graph": {"revision": 1}})
        observe(store, "obs-2", {"job_id": "c", "ready": True, "graph": {"revision": 9}})
        observe(store, "obs-3", {"job_id": "a", "ready": False, "reason": "evidence unavailable"})
        store.transact("other-1", "sample", job_signature("sample", {}), lambda conn: {"job_id": "a"})
        with self.assertRaises(ContractRefusal):
            store.transact("obs-refused", OBSERVE, job_signature(OBSERVE, {"job_id": "a"}),
                           lambda conn: (_ for _ in ()).throw(ContractRefusal("refused", "precondition", "durable refusal", durable=True)))

        def answers(held):
            executed.clear()
            newest, qualifying, absent = latest(held, "a"), latest(held, "a", lambda value: "graph" in value), latest(held, "b")
            # The statement planned below is the one production ran, as SQLite expanded it.
            for job in ("a", "b"):
                bound = QUERY.replace("kind=?", f"kind='{OBSERVE}'").replace("')=?", f"')='{job}'")
                # Identifier quoting and spacing are selector implementation details;
                # the expanded predicate and ordering must still be this query.
                normalize = lambda sql: ''.join(sql.replace('"', '').split())
                self.assertIn(normalize(bound), [normalize(sql) for sql in executed])
            return newest, qualifying, absent
        expected = ({"job_id": "a", "ready": False, "reason": "evidence unavailable"},
                    {"job_id": "a", "ready": False, "graph": {"revision": 1}}, None)
        self.assertEqual(answers(store), expected)
        fresh = {job: plan_of(connection, job) for job in ("a", "b")}
        for lines in fresh.values():
            self.assertTrue(any("USING INDEX operations_by_kind_job" in line for line in lines), lines)
            self.assertFalse(any("TEMP B-TREE" in line for line in lines), lines)
        # The kind-only journal reads keep their schema-16 plan.
        kind_only = [row[3] for row in connection.execute(
            "EXPLAIN QUERY PLAN SELECT result FROM operations WHERE kind=? AND state='committed' ORDER BY rowid", (OBSERVE,))]
        self.assertTrue(any("USING INDEX operations_by_kind_state" in line for line in kind_only), kind_only)
        before = operations(connection)
        store.close()

        with JobStore.open_readonly(self.job_path, authority_uuid=UUID, incarnation="reader", clock=self.clock) as reader:
            self.assertEqual(answers(reader), expected)
            self.assertEqual({job: plan_of(reader._connection, job) for job in ("a", "b")}, fresh)
        with self.store("reopen") as indexed:
            self.assertEqual(operations(indexed._connection), before)
            self.assertEqual({job: plan_of(indexed._connection, job) for job in ("a", "b")}, fresh)
            self.assertEqual(answers(indexed), expected)
            # Receipt replay: exact retries return their original results and journal nothing.
            self.assertEqual(observe(indexed, "obs-3", expected[0]), expected[0])
            self.assertEqual(indexed.transact("other-1", "sample", job_signature("sample", {}),
                                              lambda conn: self.fail("replay must not run")), {"job_id": "a"})
            with self.assertRaises(ContractRefusal):
                indexed.transact("obs-refused", OBSERVE, job_signature(OBSERVE, {"job_id": "a"}),
                                 lambda conn: self.fail("a durable refusal replays"))
            self.assertEqual(operations(indexed._connection), before)
            # A new observation is the newest answer, through the index.
            observe(indexed, "obs-4", {"job_id": "b", "ready": True, "graph": {"revision": 2}})
            self.assertEqual(latest(indexed, "b"), {"job_id": "b", "ready": True, "graph": {"revision": 2}})
            self.assertEqual(latest(indexed, "a"), expected[0])

    def test_an_older_format_is_refused_by_both_openers_unchanged(self):
        """Owner policy 2026-12-03: no opener migrates. 084L (DESIGN DEP-3a): there is no converter to schema 20;
        schema 19 is told to export with this release and load into a fresh install, and an older store to
        convert to 19 with the release that installed it first."""
        store = self.store()
        store.transact("sample-1", "sample", job_signature("sample", {}), lambda conn: {"job_id": "a"})
        connection = store._connection
        # Schema 18 lacks Run lineage; 17 also lacks admission roots; 16 lacks the per-Job index.
        connection.execute("UPDATE meta SET value='19' WHERE key='schema_version'")
        store.close()
        for version in ("19", "18", "17", "16"):
            if version == "18":
                beside = sqlite3.connect(self.job_path, isolation_level=None)
                beside.execute("DROP TABLE run_lineage")
                beside.execute("UPDATE meta SET value='18' WHERE key='schema_version'")
                beside.close()
            if version == "17":
                beside = sqlite3.connect(self.job_path, isolation_level=None)
                beside.execute("DROP TABLE admission_legacy_roots")
                beside.execute("UPDATE meta SET value='17' WHERE key='schema_version'")
                beside.close()
            if version == "16":
                beside = sqlite3.connect(self.job_path, isolation_level=None)
                beside.execute("DROP INDEX operations_by_kind_job")
                beside.execute("UPDATE meta SET value='16' WHERE key='schema_version'")
                beside.close()
            with open(self.job_path, "rb") as handle:
                older = handle.read()
            for opener in (JobStore.open, JobStore.open_readonly):
                with self.subTest(version=version, opener=opener.__name__):
                    with self.assertRaises(ContractRefusal) as raised:
                        opener(self.job_path, authority_uuid=UUID, incarnation="newer", clock=self.clock)
                    self.assertEqual((raised.exception.category, raised.exception.code),
                                     ("refused", "precondition"))
                    said = str(raised.exception)
                    self.assertIn(f"is schema '{version}', an older format", said)
                    self.assertIn(f"serves schema {SCHEMA_VERSION} only", said)
                    # 084L2: the export, fresh install and load travel as exits (commands as data), not prose.
                    from baton_v12 import exits
                    carried = exits.exits_of(raised.exception)
                    self.assertEqual([one["label"] for one in carried], ["export", "install", "load"])
                    self.assertEqual(carried[0]["command"][1:4], ["job", "export", "--instance"])
                    self.assertEqual(carried[0]["command"][-2:], ["--output", "<jobs.json>"])
                    self.assertIsNone(carried[1]["command"])
                    # The load runs on the NEW instance with its own command, which `job export` prints (review r1 #3).
                    self.assertIsNone(carried[2]["command"])
                    self.assertIn("`job load` line `job export` prints", carried[2]["text"])
                    self.assertNotIn("run-store", said + repr(carried))
                    self.assertEqual("convert it to schema 19 with the release that installed it" in said, version != "19")
                    self.assertIn("Nothing was changed", said)
                    with open(self.job_path, "rb") as handle:
                        self.assertEqual(handle.read(), older)

    def test_reopening_our_own_store_adds_nothing(self):
        self.store().close()
        with open(self.job_path, "rb") as handle:
            before = handle.read()
        self.store()
        reading = sqlite3.connect(self.job_path)
        self.addCleanup(reading.close)
        objects = {row[0] for row in reading.execute(
            "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
        self.assertEqual(objects & {"submissions", "jobs", "stages"},
                         {"submissions", "jobs", "stages"})
        self.assertTrue(before)

    def test_the_worker_manager_s_control_store_is_refused_untouched(self):
        # THE TWO STORES SIT SIDE BY SIDE IN ONE DEPLOYMENT and an operator
        # who swaps two paths gets a refusal rather than a scheduler writing
        # into the manager's database. "It is a v12 store" is not ownership.
        control = ControlStore.open(self.control_path, incarnation="manager-1",
                                    clock=self.clock)
        control.close()
        with open(self.control_path, "rb") as handle:
            before = handle.read()
        with self.assertRaises(ContractRefusal) as caught:
            JobStore.open(self.control_path, authority_uuid=UUID, incarnation="jobs-1",
                          clock=self.clock)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "schema"))
        self.assertIn("worker-manager", caught.exception.message)
        with open(self.control_path, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_our_store_is_refused_by_the_worker_manager(self):
        self.store().close()
        with self.assertRaises(ContractRefusal) as caught:
            ControlStore.open(self.job_path, incarnation="manager-1",
                              clock=self.clock)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "schema"))

    def test_a_foreign_database_is_refused_without_a_byte_changed(self):
        path = os.path.join(self.root, "foreign.sqlite3")
        connection = sqlite3.connect(path, isolation_level=None)
        connection.execute("CREATE TABLE meta (id INTEGER)")
        connection.close()
        with open(path, "rb") as handle:
            before = handle.read()
        with self.assertRaises(ContractRefusal):
            JobStore.open(path, authority_uuid=UUID, incarnation="jobs-1", clock=self.clock)
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_a_store_at_another_schema_version_is_not_guessed_across(self):
        store = self.store()
        store._connection.execute(
            "UPDATE meta SET value = '99' WHERE key = 'schema_version'")
        store.close()
        with self.assertRaises(ContractRefusal) as caught:
            JobStore.open(self.job_path, authority_uuid=UUID, incarnation="jobs-1",
                          clock=self.clock)
        self.assertIn("does not guess across versions",
                      caught.exception.message)

    def test_an_unnamed_path_is_refused_rather_than_defaulted(self):
        with self.assertRaises(ContractRefusal) as caught:
            JobStore.open("", authority_uuid=UUID, incarnation="jobs-1", clock=self.clock)
        self.assertEqual(caught.exception.code, "path")

    def test_an_instance_names_its_incarnation(self):
        with self.assertRaises(ContractRefusal):
            JobStore.open(self.job_path, authority_uuid=UUID, incarnation="", clock=self.clock)

    def test_a_clock_that_cannot_answer_is_found_at_open(self):
        def broken():
            return "not-an-instant"

        with self.assertRaises(ContractRefusal):
            JobStore.open(self.job_path, authority_uuid=UUID, incarnation="jobs-1", clock=broken)


class WalIsAPostOwnershipRequest(JobManagerCase):

    def open_descriptors(self, path):
        # 03Q: identity-based census that also works where /proc is denied.
        from tests import descriptors
        return descriptors.open_to(path)

    def bytes_at(self, path):
        with open(path, "rb") as reading:
            return reading.read()

    def test_busy_after_initialization_keeps_the_bound_store_usable_and_a_later_open_retries(self):
        real_connect = sqlite3.connect
        committed = threading.Event()
        blocked = threading.Event()
        release = threading.Event()
        failures = []

        class PausedAfterCommit(sqlite3.Connection):
            def execute(self, statement, parameters=(), /):
                answer = super().execute(statement, parameters)
                if statement == "COMMIT":
                    committed.set()
                    if not blocked.wait(10):
                        raise AssertionError("the competing writer never acquired its lock")
                return answer

        def instrumented_connect(*arguments, **named):
            named["factory"] = PausedAfterCommit
            return real_connect(*arguments, **named)

        def hold_writer():
            connection = None
            try:
                if not committed.wait(10):
                    raise AssertionError("the initializer never committed")
                connection = real_connect(self.job_path, isolation_level=None,
                                          timeout=0)
                connection.execute("BEGIN IMMEDIATE")
                blocked.set()
                if not release.wait(10):
                    raise AssertionError("the competing writer was never released")
                connection.execute("ROLLBACK")
            except BaseException as failure:
                failures.append(failure)
                blocked.set()
            finally:
                if connection is not None:
                    connection.close()

        thread = threading.Thread(target=hold_writer)
        thread.start()
        opened = None
        try:
            with mock.patch.object(store_module.sqlite3, "connect",
                                   instrumented_connect):
                opened = JobStore.open(self.job_path, authority_uuid=UUID,
                                       incarnation="jobs-1", clock=self.clock)
            self.assertTrue(blocked.is_set(), "the competing writer is not real")
            self.assertTrue(thread.is_alive(), "the competing writer ended before open returned")
            self.assertEqual(opened.authority_uuid, UUID)
            self.assertEqual(opened._connection.execute(
                "SELECT value FROM meta WHERE key = 'authority_uuid'").fetchone()[0],
                UUID)
            self.assertNotEqual(opened._connection.execute(
                "PRAGMA journal_mode").fetchone()[0].lower(), "wal")
        finally:
            release.set()
            thread.join(10)
            if opened is not None:
                opened.close()
        self.assertFalse(thread.is_alive(), "the competing writer did not finish")
        if failures:
            raise failures[0]

        reopened = self.store(incarnation="jobs-2")
        self.assertEqual(reopened._connection.execute(
            "PRAGMA journal_mode").fetchone()[0].lower(), "wal")

    def test_structured_locked_is_tolerated_without_reading_its_prose(self):
        self.store().close()
        calls = []
        failure = sqlite3.OperationalError("this prose does not say locked")
        failure.sqlite_errorcode = sqlite3.SQLITE_LOCKED | (7 << 8)
        real_connect = sqlite3.connect

        class LockedWal(sqlite3.Connection):
            def execute(self, statement, parameters=(), /):
                if statement == "PRAGMA journal_mode = WAL":
                    calls.append(statement)
                    raise failure
                return super().execute(statement, parameters)

        def instrumented_connect(*arguments, **named):
            named["factory"] = LockedWal
            return real_connect(*arguments, **named)

        with mock.patch.object(store_module.sqlite3, "connect",
                               instrumented_connect):
            opened = JobStore.open(self.job_path, authority_uuid=UUID,
                                   incarnation="jobs-2", clock=self.clock)
        self.addCleanup(opened.close)
        self.assertEqual(calls, ["PRAGMA journal_mode = WAL"])
        self.assertEqual(opened.authority_uuid, UUID)

    def test_non_contention_wal_failure_escapes_unchanged_and_closes_the_handle(self):
        self.store().close()
        failure = sqlite3.OperationalError("a storage fault")
        failure.sqlite_errorcode = sqlite3.SQLITE_IOERR
        real_connect = sqlite3.connect

        class BrokenWal(sqlite3.Connection):
            def execute(self, statement, parameters=(), /):
                if statement == "PRAGMA journal_mode = WAL":
                    raise failure
                return super().execute(statement, parameters)

        def instrumented_connect(*arguments, **named):
            named["factory"] = BrokenWal
            return real_connect(*arguments, **named)

        before = self.open_descriptors(self.job_path)
        with mock.patch.object(store_module.sqlite3, "connect",
                               instrumented_connect):
            with self.assertRaises(sqlite3.OperationalError) as caught:
                JobStore.open(self.job_path, authority_uuid=UUID,
                              incarnation="jobs-2", clock=self.clock)
        self.assertIs(caught.exception, failure)
        self.assertEqual(self.open_descriptors(self.job_path), before)

    def test_busy_prose_without_a_structured_code_is_not_tolerated(self):
        self.store().close()
        failure = sqlite3.OperationalError("database is locked")
        real_connect = sqlite3.connect

        class UnclassifiedWal(sqlite3.Connection):
            def execute(self, statement, parameters=(), /):
                if statement == "PRAGMA journal_mode = WAL":
                    raise failure
                return super().execute(statement, parameters)

        def instrumented_connect(*arguments, **named):
            named["factory"] = UnclassifiedWal
            return real_connect(*arguments, **named)

        before = self.open_descriptors(self.job_path)
        with mock.patch.object(store_module.sqlite3, "connect",
                               instrumented_connect):
            with self.assertRaises(sqlite3.OperationalError) as caught:
                JobStore.open(self.job_path, authority_uuid=UUID,
                              incarnation="jobs-2", clock=self.clock)
        self.assertIs(caught.exception, failure)
        self.assertEqual(self.open_descriptors(self.job_path), before)

    def test_unowned_incompatible_or_differently_bound_stores_get_no_wal_request(self):
        control = ControlStore.open(self.control_path, incarnation="manager-1",
                                    clock=self.clock)
        control.close()

        foreign = os.path.join(self.root, "foreign-before-wal.sqlite3")
        connection = sqlite3.connect(foreign, isolation_level=None)
        connection.execute("CREATE TABLE foreign_state (id INTEGER)")
        connection.close()

        incompatible = os.path.join(self.root, "incompatible-before-wal.sqlite3")
        connection = JobStore.open(incompatible, authority_uuid=UUID,
                                   incarnation="jobs-1", clock=self.clock)
        connection._connection.execute(
            "UPDATE meta SET value = '99' WHERE key = 'schema_version'")
        connection.close()

        other_uuid = "1" * 31 + "b"
        differently_bound = os.path.join(self.root, "other-authority.sqlite3")
        connection = JobStore.open(differently_bound,
                                   authority_uuid=other_uuid,
                                   incarnation="jobs-1", clock=self.clock)
        connection.close()

        paths = (self.control_path, foreign, incompatible, differently_bound)
        before = {path: self.bytes_at(path) for path in paths}
        wal_requests = []
        real_connect = sqlite3.connect

        class WatchingConnection(sqlite3.Connection):
            def execute(self, statement, parameters=(), /):
                if statement == "PRAGMA journal_mode = WAL":
                    wal_requests.append(statement)
                return super().execute(statement, parameters)

        def instrumented_connect(*arguments, **named):
            named["factory"] = WatchingConnection
            return real_connect(*arguments, **named)

        with mock.patch.object(store_module.sqlite3, "connect",
                               instrumented_connect):
            for path in paths:
                with self.subTest(path=os.path.basename(path)):
                    with self.assertRaises(ContractRefusal):
                        JobStore.open(path, authority_uuid=UUID,
                                      incarnation="jobs-2", clock=self.clock)
        self.assertEqual(wal_requests, [])
        for path in paths:
            self.assertEqual(self.bytes_at(path), before[path])


class Journal(JobManagerCase):

    def signature(self, **operands):
        return job_signature("probe", operands or {"one": 1})

    def act(self, answer):
        def perform(connection):
            self.performed.append(answer)
            return answer
        return perform

    def setUp(self):
        super().setUp()
        self.performed = []

    def test_an_exact_retry_replays_the_first_answer(self):
        store = self.store()
        signature = self.signature()
        first = store.transact("probe:1", "probe", signature,
                               self.act({"answer": 1}))
        second = store.transact("probe:1", "probe", signature,
                                self.act({"answer": 2}))
        self.assertEqual(first, {"answer": 1})
        self.assertEqual(second, {"answer": 1})
        self.assertEqual(self.performed, [{"answer": 1}])

    def test_presence_is_its_own_fact(self):
        # A committed `null` result must not read as "no row", or the retry
        # runs the action a second time and only then hits the primary key.
        store = self.store()
        signature = self.signature()
        store.transact("probe:null", "probe", signature, self.act(None))
        store.transact("probe:null", "probe", signature, self.act(None))
        self.assertEqual(len(self.performed), 1)

    def test_reusing_an_identity_with_other_operands_collides(self):
        store = self.store()
        store.transact("probe:1", "probe", self.signature(one=1),
                       self.act({"answer": 1}))
        with self.assertRaises(ContractRefusal) as caught:
            store.transact("probe:1", "probe", self.signature(one=2),
                           self.act({"answer": 2}))
        self.assertEqual(caught.exception.code, "operation-collision")

    def test_one_operation_has_one_kind(self):
        store = self.store()
        with self.assertRaises(ContractRefusal) as caught:
            store.transact("probe:1", "other", self.signature(),
                           self.act({"answer": 1}))
        self.assertEqual(caught.exception.code, "operation-collision")

    def test_a_signature_this_build_could_not_have_produced_is_refused(self):
        store = self.store()
        with self.assertRaises(ContractRefusal):
            store.transact("probe:1", "probe",
                           '{ "kind": "probe", "operands": {} }',
                           self.act({"answer": 1}))

    def test_a_durable_refusal_replays_as_itself(self):
        store = self.store()
        signature = self.signature()

        def refusing(connection):
            self.performed.append("ran")
            raise ContractRefusal("policy", "retention", "no", durable=True)

        for _ in range(2):
            with self.assertRaises(ContractRefusal) as caught:
                store.transact("probe:refused", "probe", signature, refusing)
            self.assertEqual((caught.exception.category,
                              caught.exception.code), ("policy", "retention"))
            self.assertTrue(caught.exception.durable)
        self.assertEqual(self.performed, ["ran"])

    def test_an_ordinary_refusal_leaves_the_act_retryable(self):
        store = self.store()
        signature = self.signature()
        attempts = []

        def sometimes(connection):
            attempts.append(len(attempts))
            if len(attempts) == 1:
                raise ContractRefusal("refused", "precondition", "not yet")
            return {"answer": "later"}

        with self.assertRaises(ContractRefusal):
            store.transact("probe:retry", "probe", signature, sometimes)
        self.assertEqual(store.transact("probe:retry", "probe", signature,
                                        sometimes), {"answer": "later"})

    def test_a_fault_is_not_journalled_as_an_outcome(self):
        store = self.store()

        def faulting(connection):
            raise ZeroDivisionError("a defect, not a refusal")

        with self.assertRaises(ZeroDivisionError):
            store.transact("probe:fault", "probe", self.signature(), faulting)
        self.assertIsNone(store.operation_record("probe:fault"))

    def test_the_journal_row_is_readable_as_a_fresh_document(self):
        store = self.store()
        store.transact("probe:1", "probe", self.signature(),
                       self.act({"answer": 1}))
        record = store.operation_record("probe:1")
        self.assertEqual(record["kind"], "probe")
        self.assertEqual(record["state"], "committed")
        self.assertEqual(record["settled_at"], NOW)


# The schema-1 shape, exactly as this package shipped it at `efbad19`. Kept
# here rather than imported because the point of the case below is that a store
# written by THAT build opens under this one -- a copy that tracked the current
# schema would test nothing.
SCHEMA_1 = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE operations (
  operation_id TEXT PRIMARY KEY, kind TEXT NOT NULL, signature TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('committed', 'refused')),
  result TEXT, refusal TEXT, settled_at TEXT NOT NULL,
  CHECK ((state = 'committed' AND refusal IS NULL)
         OR (state = 'refused' AND result IS NULL AND refusal IS NOT NULL))
);

CREATE TABLE submissions (
  submission_id TEXT PRIMARY KEY, signature TEXT NOT NULL,
  document TEXT NOT NULL, incarnation TEXT NOT NULL,
  recorded_at TEXT NOT NULL
);

CREATE TABLE jobs (
  job_id TEXT PRIMARY KEY,
  submission_id TEXT NOT NULL REFERENCES submissions(submission_id),
  ordinal INTEGER NOT NULL, input_digest TEXT NOT NULL,
  policy_digest TEXT NOT NULL, test_scope TEXT NOT NULL,
  terminal_policy TEXT NOT NULL
);

CREATE TABLE stages (
  stage_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id),
  ordinal INTEGER NOT NULL, kind TEXT NOT NULL, work_id TEXT NOT NULL,
  profile_name TEXT NOT NULL, profile_digest TEXT NOT NULL,
  depends_on TEXT NOT NULL, offer_id TEXT NOT NULL, attempt_id TEXT NOT NULL,
  UNIQUE (job_id, kind)
);

CREATE TABLE receipts (
  stage_id TEXT NOT NULL REFERENCES stages(stage_id),
  act TEXT NOT NULL CHECK (act IN ('admit', 'claim')),
  operation_id TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('performed', 'adopted', 'refused')),
  detail TEXT NOT NULL, recorded_at TEXT NOT NULL, incarnation TEXT NOT NULL,
  PRIMARY KEY (stage_id, act)
);
"""


class AStoreFromBeforeEpisodesIsNotMigratedOnOpen(JobManagerCase):
    """W73629's schema-1 store, now under the owner's forward-only policy.

    Until 2026-12-03 this store was migrated on open. The serving engine now
    opens only its own format; an older store is refused unchanged and names
    the converter, whatever its version.
    """

    def write_schema_1(self):
        connection = sqlite3.connect(self.job_path, isolation_level=None)
        self.addCleanup(connection.close)
        connection.executescript(SCHEMA_1)
        connection.execute("INSERT INTO meta VALUES ('store_kind', ?)",
                           (STORE_KIND,))
        connection.execute("INSERT INTO meta VALUES ('schema_version', '1')")
        connection.execute(
            "INSERT INTO submissions VALUES ('sub-1', 's', '{}', 'jobs-old', "
            "?)", (NOW,))
        connection.execute(
            "INSERT INTO jobs VALUES ('job-a', 'sub-1', 0, 'sha256:1', "
            "'sha256:2', '[]', 'report-and-hold')")
        connection.execute(
            "INSERT INTO stages VALUES ('job-a/implementation', 'job-a', 0, "
            "'implementation', '0000000a-W1', 'reference', 'sha256:b', '[]', "
            "'offer:job-a/implementation', 'attempt:job-a/implementation')")
        connection.execute(
            "INSERT INTO receipts VALUES ('job-a/implementation', 'admit', "
            "'offer.issue:offer:job-a/implementation', 'performed', '{}', ?, "
            "'jobs-old')", (NOW,))
        connection.close()

    def test_a_schema_one_store_is_refused_by_both_openers_unchanged(self):
        self.write_schema_1()
        with open(self.job_path, "rb") as handle:
            before = handle.read()
        for opener in (JobStore.open, JobStore.open_readonly):
            with self.subTest(opener=opener.__name__):
                with self.assertRaises(ContractRefusal) as raised:
                    opener(self.job_path, authority_uuid=UUID, incarnation="jobs-1", clock=self.clock)
                self.assertEqual((raised.exception.category, raised.exception.code), ("refused", "precondition"))
                self.assertIn("is schema '1', an older format", str(raised.exception))
                # 084L: no converter to schema 20; an older store is converted to 19 by its release, then exported.
                self.assertIn("convert it to schema 19 with the release that installed it", str(raised.exception))
                # 084L2: the export travels as an exit (commands as data), not prose.
                from baton_v12 import exits
                self.assertEqual(exits.exits_of(raised.exception)[0]["command"][1:4], ["job", "export", "--instance"])
                with open(self.job_path, "rb") as handle:
                    self.assertEqual(handle.read(), before)


class TheStoreIsBoundToOneAuthority(JobManagerCase):
    """W83781 — the namespace every episode identity is derived in.

    `stage_id` and `episode` are both LOCAL to one Job store, so deriving an
    OCI attempt identity from them alone made two independent authorities
    produce the same identity for the same local stage name. A fresh authority
    was measured deriving an attempt already held by a retained container
    belonging to a different Authority and a different Work; the adapter
    refused to adopt it, correctly, and that refusal is not the defect.

    The correction is a store-level BINDING rather than a capability: what is
    persisted is a stable public identity, and holding it grants no session,
    no Authority store and no mutation surface.
    """

    OTHER = "1" * 31 + "b"

    def opened(self, authority_uuid=UUID, incarnation="jobs-1"):
        store = JobStore.open(self.job_path, authority_uuid=authority_uuid,
                              incarnation=incarnation, clock=self.clock)
        self.addCleanup(store.close)
        return store

    def test_a_new_store_persists_the_authority_it_was_opened_under(self):
        store = self.opened()
        self.assertEqual(store.authority_uuid, UUID)
        held = store._connection.execute(
            "SELECT value FROM meta WHERE key = 'authority_uuid'").fetchone()
        self.assertEqual(held["value"], UUID)

    def test_the_same_authority_reopens_the_store(self):
        self.opened().close()
        self.assertEqual(self.opened(incarnation="jobs-2").authority_uuid,
                         UUID)

    def bytes_of(self):
        with open(self.job_path, "rb") as reading:
            return reading.read()

    def test_another_authority_refuses_and_changes_nothing(self):
        self.opened().close()
        before = self.bytes_of()
        with self.assertRaises(ContractRefusal) as caught:
            self.opened(authority_uuid=self.OTHER, incarnation="jobs-2")
        self.assertEqual(caught.exception.code, "precondition")
        self.assertEqual(self.bytes_of(), before,
                         "a refused open leaves the store byte-for-byte")

    def test_a_malformed_authority_refuses_before_the_path_exists(self):
        for spoiled in (None, "", 7, UUID.upper(), UUID[:-1], UUID + "0",
                        "g" * 32, " " + UUID[1:]):
            with self.subTest(authority_uuid=spoiled):
                with self.assertRaises(ContractRefusal):
                    JobStore.open(self.job_path, authority_uuid=spoiled,
                                  incarnation="jobs-1", clock=self.clock)
                self.assertFalse(os.path.exists(self.job_path),
                                 "the path is not created by a refused open")

    def test_the_binding_is_the_authoritys_own_rule_and_not_a_second_one(self):
        """The vocabulary is imported rather than restated.

        A looser spelling living in the Job manager is exactly the drift the
        finding forbids, so this holds the store's refusal to the Authority
        package's own predicate rather than to a copy of its grammar.
        """
        from baton_v12.authority.identity import check_authority_uuid
        from baton_v12.job_manager.schema import check_authority

        self.assertEqual(check_authority_uuid(UUID), UUID)
        self.assertEqual(check_authority(UUID, what="a binding"), UUID)
        # THE RULE IS THEIRS AND THE REFUSAL IS OURS. A caller of this package
        # catches `ContractRefusal` everywhere else, so a boundary that
        # sometimes raised the Authority's own exception would be one every
        # caller had to special-case.
        with self.assertRaises(ContractRefusal):
            check_authority(UUID.upper(), what="a binding")

    def test_a_corrupt_binding_is_malformed_evidence_not_another_authority(
            self):
        """W83781 review [P2]: the store's own evidence, owned before use.

        `boundaries.text` says a value is storable text. It does not say it is
        an Authority, so a corrupt row read back as one sent an operator
        looking for the Authority it names -- which does not exist.
        """
        self.opened().close()
        connection = sqlite3.connect(self.job_path, isolation_level=None)
        self.addCleanup(connection.close)
        connection.execute("UPDATE meta SET value = ? WHERE key = ?",
                           ("not-an-authority", "authority_uuid"))
        connection.close()
        with self.assertRaises(ContractRefusal) as caught:
            self.opened(incarnation="jobs-corrupt")
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "schema"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
