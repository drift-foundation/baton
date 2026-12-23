"""The one-time, forward-only Job store conversion from schema 18 to 19.

DETERMINISTIC AND OFFLINE, like `test_runtime_upgrade`: a stand-in runtime of
ordinary files, a real Job store built by this build and then given the exact
schema-18 shape (the admission lineage table removed and the stamp put back, which the
converter's pinned shape digest checks), and a status reader over the Job
store alone. The settled status is read before the store is given its older
shape, as the old engine would read it, and the store's modification time is
set back to before that read.

What is proved is the contract: the source is only read; a partial or
unverified file is never at the store's own path and cutover refuses it; every
step is rerun to continue; and the converted store is the source's rows, rowids,
receipts and dependency answers, plus reconciled admission lineage.
"""
import errno
from contextlib import closing, contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import struct
import sys
import tempfile
import unittest
from unittest import mock

_DISTRIBUTION = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_DISTRIBUTION))
sys.path.insert(1, str(_DISTRIBUTION / "src"))
from baton_v12.contracts import ContractRefusal  # noqa: E402
from baton_v12.job_manager import JobStore, job_archive, job_signature, submission, work_dependencies  # noqa: E402
from baton_v12.job_manager.reading import read_status  # noqa: E402
from baton_v12.worker_manager import ControlStore  # noqa: E402
from tests.job_manager import fixtures  # noqa: E402
from tools import instance, job_store_conversion as conversion, stack, stack_command  # noqa: E402

UUID = "0" * 31 + "a"
SETTLED_AT = "2026-12-03T00:00:00.000Z"
OBSERVE = work_dependencies.OBSERVE


def reader(settings, clock=None):
    """The durable status read over the Job and control stores, as `job_status.read` composes it."""
    return read_status(settings["BATON_V12_JOB_STORE"], authority_uuid=settings["BATON_V12_AUTHORITY_UUID"],
                       incarnation="v12-status-reader", clock=clock or (lambda: SETTLED_AT),
                       control_store=settings["BATON_V12_CONTROL_STORE"])


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="v12-job-store-conversion-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = str(self.root / "instance")
        self.places = instance.layout(self.destination)
        for name in ("baton-v12-stack", "_internal/lib.so"):
            place = Path(self.places["distro"]) / name
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text("bytes of " + name)
        for key in ("stores", "repository", "logs", "state"):
            Path(self.places[key]).mkdir(parents=True, exist_ok=True)
        document = instance.emit(self.destination, authority_uuid=UUID,
                                 identity={"frozen": True, "build_stamp": {"commit": "a" * 40}},
                                 runtime=instance.manifest(self.places["distro"]), now=1.0)
        instance.publish(self.places["instance"], document)
        self.document = instance.read(self.places["instance"])
        ControlStore.open(self.document["control_store"], incarnation="manager-1",
                          clock=lambda: fixtures.NOW).close()
        self.store_path = self.document["job_store"]
        self.names = conversion.names(self.store_path)
        self.simulate_lock_table()
        self.build_store()
        self.settled = str(self.root / "settled.json")
        self.settled_document = reader(instance.settings(self.document))
        Path(self.settled).write_text(json.dumps(self.settled_document, sort_keys=True))
        self.give_schema_18()

    def simulate_lock_table(self):
        """Job 04V: the kernel lock table the holder check reads, simulated.

        The converter reads the table this module-level seam names. Here it is
        a file this Fixture writes, empty until `lock` adds a line; `host_locks`
        restores the real /proc/locks for a case that holds the store with a
        real SQLite connection.
        """
        self.locks = self.root / "locks"
        self.locks.write_text("")
        self.enterContext(mock.patch.object(conversion, "LOCKS", str(self.locks)))

    def lock(self, place, *, pid=4242, spelling="hex", device=None, inode=None, waiting=False):
        """Add one /proc/locks line for `place` (or an explicit device/inode)."""
        held = os.stat(place)
        major, minor = device or (os.major(held.st_dev), os.minor(held.st_dev))
        number = "%02x:%02x" % (major, minor) if spelling == "hex" else "%d:%d" % (major, minor)
        lines = self.locks.read_text().splitlines()
        lines.append(str(len(lines) + 1) + ": " + ("-> " if waiting else "") + "POSIX  ADVISORY  READ " + str(pid) + " "
                     + number + ":" + str(held.st_ino if inode is None else inode) + " 128 128")
        self.locks.write_text("\n".join(lines) + "\n")

    def host_locks(self):
        return mock.patch.object(conversion, "LOCKS", "/proc/locks")

    @contextmanager
    def held_by_another_process(self, place, table):
        """05E: hold `place` open from a CHILD process, as the real host does.

        POSIX fcntl locks belong to a process, and ALL of a process's locks on a
        file are released when it closes ANY descriptor of that file. An
        in-process holder therefore loses its lock the moment the code under test
        reads the same file another way (a checksum), so the holder is a process
        of its own. Yields the child's pid once its read transaction is open.
        """
        code = ("import sqlite3, sys\n"
                "c = sqlite3.connect('file:' + sys.argv[1] + '?mode=ro', uri=True, isolation_level=None)\n"
                "c.execute('BEGIN')\n"
                "c.execute('SELECT count(*) FROM ' + sys.argv[2]).fetchall()\n"
                "print('held', flush=True)\n"
                "sys.stdin.readline()\n")
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", code, place, table], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "held")
            yield child.pid
        finally:
            child.stdin.close()
            child.wait(timeout=60)
            child.stdout.close()

    def build_store(self):
        """Historical rows: Jobs with and without observations, a fallback, refusals, other kinds."""
        store = JobStore.open(self.store_path, authority_uuid=UUID, incarnation="serving-1",
                              clock=lambda: fixtures.NOW)
        try:
            fixtures.admitted_submit(store, fixtures.submission(jobs=[
                fixtures.job("job-a"), fixtures.job("job-b", stages=[fixtures.stage(work_id=fixtures.WORK_B)]),
                fixtures.job("job-c", stages=[fixtures.stage(work_id=fixtures.WORK_C)])]))
            def observe(operation_id, value):
                store.transact(operation_id, OBSERVE, job_signature(OBSERVE, value), lambda connection: value)
            observe("obs-1", {"job_id": "job-a", "ready": False, "graph": {"revision": 1}})
            observe("obs-2", {"job_id": "job-c", "ready": True, "graph": {"revision": 9}})
            observe("obs-3", {"job_id": "job-a", "ready": False, "reason": "evidence unavailable"})
            store.transact("other-1", "sample", job_signature("sample", {}), lambda connection: {"job_id": "job-a"})
            with self.assertRaises(ContractRefusal):
                store.transact("obs-refused", OBSERVE, job_signature(OBSERVE, {"job_id": "job-a"}),
                               lambda connection: (_ for _ in ()).throw(
                                   ContractRefusal("refused", "precondition", "durable refusal", durable=True)))
        finally:
            store.close()

    def give_schema_18(self, *spoil):
        connection = sqlite3.connect(self.store_path, isolation_level=None)
        try:
            connection.execute("PRAGMA journal_mode = DELETE")
            connection.execute("DROP TABLE IF EXISTS run_lineage")
            connection.execute("UPDATE meta SET value = '18' WHERE key = 'schema_version'")
            for statement in spoil:
                connection.execute(statement)
        finally:
            connection.close()
        settled = conversion._instant(SETTLED_AT)
        os.utime(self.store_path, (settled - 60, settled - 60))
        self.source = self.bytes(self.store_path)

    def bytes(self, place):
        with open(place, "rb") as reading:
            return reading.read()

    def run_step(self, step, **operands):
        stream = io.StringIO()
        if step == "convert":
            code = conversion.convert(self.places["instance"], self.settled, stream=stream,
                                      now=lambda: SETTLED_AT, **operands)
        elif step == "verify":
            code = conversion.verify(self.places["instance"], stream=stream, now=lambda: SETTLED_AT,
                                     reader=operands.pop("reader", reader), **operands)
        else:
            code = getattr(conversion, step)(self.places["instance"], stream=stream, **operands)
        return code, stream.getvalue()

    def refused(self, step, **operands):
        with self.assertRaises(conversion.ConversionRefusal) as raised:
            self.run_step(step, **operands)
        return str(raised.exception)

    def assertSourceIntact(self):
        self.assertEqual(self.bytes(self.store_path), self.source)
        self.assertFalse(os.path.lexists(self.names["retired"]))

    def rows(self, place):
        connection = sqlite3.connect(place)
        try:
            return {table: connection.execute(f'SELECT rowid, * FROM "{table}" ORDER BY rowid').fetchall()
                    for (table,) in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
        finally:
            connection.close()


class ConverterIdentity(Fixture):
    def test_source_identity_is_exact_and_ignores_stale_stamps(self):
        from tools import build_stamp
        expected = hashlib.sha256(Path(conversion.__file__).read_bytes()).hexdigest()
        with mock.patch.object(build_stamp, "stamped", side_effect=AssertionError("source must not read a stamp")):
            self.assertEqual(conversion._converter_sha256(), expected)
            self.run_step("convert")
        record = json.loads(Path(self.names["record"]).read_text())
        self.assertEqual(record["converter"]["sha256"], expected)
        self.assertEqual(build_stamp.converter_sha256(_DISTRIBUTION), expected)

    def test_packaging_captures_exact_dirty_bytes_without_git(self):
        from tools import build_stamp
        source = self.root / "source"
        (source / "tools").mkdir(parents=True)
        path = source / "tools" / "job_store_conversion.py"
        for raw in (b"first source", b"dirty source"):
            path.write_bytes(raw)
            self.assertEqual(build_stamp.converter_sha256(source), hashlib.sha256(raw).hexdigest())
        path.unlink()
        with self.assertRaises(OSError):
            build_stamp.converter_sha256(source)

    def test_frozen_identity_uses_captured_bytes_without_a_source_file(self):
        from tools import build_stamp
        expected = build_stamp.converter_sha256(_DISTRIBUTION)
        stamp = dict(schema=build_stamp.SCHEMA, job_store_converter_sha256=expected)
        build_stamp.write(self.root / build_stamp.FILENAME, stamp)
        with mock.patch.object(stack_command, "frozen", return_value=True), mock.patch.object(stack_command, "resources", return_value=self.root), mock.patch.object(conversion, "__file__", str(self.root / "absent.py")):
            self.assertEqual(conversion._converter_sha256(), expected)
            self.run_step("convert")
        self.assertEqual(json.loads(Path(self.names["record"]).read_text())["converter"]["sha256"], expected)
        self.assertSourceIntact()

    def test_missing_or_malformed_frozen_identity_refuses_before_changing_outputs(self):
        from tools import build_stamp
        stamp_path = self.root / build_stamp.FILENAME
        Path(self.names["partial"]).write_bytes(b"retained partial")
        bad = [None, b"not json", b"[]", b'{"schema":"unknown"}']
        bad += [json.dumps(dict(schema=build_stamp.SCHEMA, job_store_converter_sha256=value)).encode()
                for value in (None, "", "a" * 63, "g" * 64, "A" * 64, 123, [], {})]
        with mock.patch.object(stack_command, "frozen", return_value=True), mock.patch.object(stack_command, "resources", return_value=self.root):
            for raw in bad:
                with self.subTest(stamp=raw):
                    if raw is not None:
                        stamp_path.write_bytes(raw)
                    self.assertIn("no valid converter source identity", self.refused("convert"))
                    self.assertEqual(Path(self.names["partial"]).read_bytes(), b"retained partial")
                    self.assertFalse(Path(self.names["record"]).exists())
                    self.assertFalse(Path(self.names["converted"]).exists())
                    self.assertSourceIntact()

    def test_unreadable_source_refuses_without_falling_back_to_a_stamp(self):
        with mock.patch.object(conversion, "__file__", str(self.root / "absent.py")):
            self.assertIn("source identity cannot be read", self.refused("convert"))
        self.assertFalse(Path(self.names["partial"]).exists())
        self.assertSourceIntact()


class HistoricalManualLineage(Fixture):
    def build_store(self):
        super().build_store()
        from baton_v12.job_manager import request_acceptance
        with JobStore.open(self.store_path, authority_uuid=UUID, incarnation="legacy-manual", clock=lambda: fixtures.NOW) as store:
            fixtures.admitted_manual(store, "research", dict(scope=["docs"], wall_seconds=3600))
            # Reconstruct schema 18 after the earlier 17 -> 18 converter:
            # its original manual.create root was retained, not re-authored.
            store._connection.execute("DELETE FROM operations WHERE operation_id=?", (request_acceptance.MANUAL_BIND + ":research",))
            store._connection.execute("INSERT INTO admission_legacy_roots SELECT 'research',kind,result FROM operations WHERE kind='manual.create' AND state='committed'")

    def test_original_create_receipt_becomes_legacy_lineage_without_backfill(self):
        from baton_v12.job_manager import request_acceptance, creation, manual
        for step in ("convert", "verify", "cutover"):
            code, said = self.run_step(step)
            self.assertEqual(code, 0, said)
        with JobStore.open(self.store_path, authority_uuid=UUID, incarnation="after-cut", clock=lambda: fixtures.NOW) as store:
            bound = request_acceptance.manual_binding(store, "research")
            self.assertIsNotNone(bound["legacy_receipt"])
            self.assertIsNone(bound["binding"])
            self.assertIsNone(creation.project_binding_of(store, "research"))
            self.assertEqual(manual.snapshot(store)[0]["job_id"], "research")


class TheStoreIsCarriedForwardWhole(Fixture):

    def test_convert_verify_cutover_carries_every_row_and_receipt(self):
        before = self.rows(self.store_path)
        code, said = self.run_step("convert")
        self.assertEqual(code, 0, said)
        self.assertSourceIntact()
        self.assertTrue(os.path.isfile(self.names["converted"]))
        self.assertFalse(os.path.lexists(self.names["partial"]))
        code, said = self.run_step("verify")
        self.assertEqual(code, 0, said)
        record = json.loads(Path(self.names["record"]).read_text())
        self.assertEqual(record["state"], "verified")
        lookups = record["verification"]["lookups"]
        self.assertEqual((lookups["observed_jobs"], lookups["unobserved_jobs"], lookups["fallback_jobs"]), (2, 1, 1))
        self.assertEqual(set(lookups["plans"]), {"hit", "miss"})
        self.assertEqual(lookups["plans"]["miss"]["job_id"], "job-b")
        self.assertEqual(record["verification"]["replays"], {"committed": 9, "refused": 1})
        self.assertSourceIntact()
        code, said = self.run_step("cutover")
        self.assertEqual(code, 0, said)
        # The source is kept, byte for byte, under its retired name; the store's own name is schema 19.
        self.assertEqual(self.bytes(self.names["retired"]), self.source)
        self.assertFalse(os.path.lexists(self.names["record"]))
        after = self.rows(self.store_path)
        meta = lambda rows: sorted((key, value) for _, key, value in rows["meta"])
        self.assertEqual({k: v for k, v in after.items() if k not in ("meta", conversion.ADMISSION_TABLE)}, {k: v for k, v in before.items() if k != "meta"})
        self.assertEqual([row[1:] for row in after[conversion.ADMISSION_TABLE]],
                         [(job, None, None, None, None) for job in ('job-a', 'job-b', 'job-c')])
        self.assertEqual(dict(meta(after)), dict(meta(before), schema_version="19"))
        [history] = (Path(self.destination) / conversion.HISTORY).read_text().splitlines()
        history = json.loads(history)
        self.assertEqual((history["state"], history["from_version"], history["to_version"]), ("cut-over", 18, 19))
        self.assertEqual(history["converter"]["shapes"], {str(k): v for k, v in conversion.SHAPE_DIGESTS.items()})
        # The new engine's read of the cut-over store at the settled instant is the settled read.
        self.assertEqual(reader(instance.settings(self.document)), self.settled_document)
        # THE NEW ENGINE serves it: indexed hits and misses, the fallback, replay, then a new write.
        with JobStore.open(self.store_path, authority_uuid=UUID, incarnation="serving-2", clock=lambda: fixtures.NOW) as store:
            self.assertEqual(store.schema_version, 19)
            self.assertEqual(work_dependencies.observation(store, "job-a"),
                             {"job_id": "job-a", "ready": False, "reason": "evidence unavailable"})
            self.assertEqual(work_dependencies._latest(store, OBSERVE, "job-a", lambda value: "graph" in value),
                             {"job_id": "job-a", "ready": False, "graph": {"revision": 1}})
            self.assertIsNone(work_dependencies.observation(store, "job-b"))
            self.assertEqual(store.transact("other-1", "sample", job_signature("sample", {}),
                                            lambda connection: self.fail("an exact retry replays")), {"job_id": "job-a"})
            with self.assertRaises(ContractRefusal):
                store.transact("obs-refused", OBSERVE, job_signature(OBSERVE, {"job_id": "job-a"}),
                               lambda connection: self.fail("a durable refusal replays"))
            value = {"job_id": "job-b", "ready": True, "graph": {"revision": 2}}
            store.transact("obs-4", OBSERVE, job_signature(OBSERVE, value), lambda connection: value)
            self.assertEqual(work_dependencies.observation(store, "job-b"), value)

    def test_every_step_repeats_as_an_ordinary_answer(self):
        for step in ("convert", "convert", "verify", "verify"):
            code, said = self.run_step(step)
            self.assertEqual(code, 0, said)
        self.assertIn("converted already", self.run_step("convert")[1])
        self.run_step("cutover")
        code, said = self.run_step("cutover")
        self.assertEqual(code, 0, said)
        self.assertIn("already cut over", said)
        self.assertIn("already cut over", self.run_step("convert")[1])
        self.assertEqual(len((Path(self.destination) / conversion.HISTORY).read_text().splitlines()), 1)

    def test_the_installed_command_reaches_every_step(self):
        self.assertIn("admin", stack_command.COMMANDS)      # 01L S6a: `admin run-store`
        self.assertNotIn("job-store", stack_command.COMMANDS)
        with mock.patch("tools.job_status.read", reader):
            for argv in (["convert", "--settled-status", self.settled], ["verify"], ["cutover"], ["show"]):
                stream = io.StringIO()
                code = stack.main(["--instance", self.places["instance"], "run-store"] + argv, stream=stream)
                self.assertEqual(code, 0, stream.getvalue())
        self.assertEqual(json.loads(stream.getvalue())["schema_version"], "19")


class ASourceItCannotCarryIsRefusedUntouched(Fixture):

    def test_a_non_json_committed_result_is_refused_before_any_copy(self):
        before = Path(self.store_path).read_bytes()
        with self.assertRaisesRegex(sqlite3.OperationalError, "malformed JSON"):
            self.give_schema_18("INSERT INTO operations (operation_id, kind, signature, state, result, refusal, settled_at) VALUES ('foreign', 'sample', 'x', 'committed', 'not json', NULL, '2026-09-02T00:00:00.000Z')")
        self.assertFalse(Path(self.names["converted"]).exists())
        self.assertEqual(Path(self.store_path).read_bytes(), before)

    def test_a_shape_that_is_not_schema_17_is_refused(self):
        for spoil, named in (("DROP INDEX operations_by_kind_state", "operations_by_kind_state"),
                             ("CREATE TABLE extra (x)", "extra"),
                             ("CREATE TABLE run_lineage (unexpected TEXT)", "run_lineage")):
            with self.subTest(named=named):
                self.setUp()
                self.give_schema_18(spoil)
                said = self.refused("convert")
                self.assertIn("are not schema 18's", said)
                self.assertIn(named, said)
                self.assertSourceIntact()

    def test_another_version_or_authority_is_refused(self):
        connection = sqlite3.connect(self.store_path, isolation_level=None)
        connection.execute("UPDATE meta SET value = '15' WHERE key = 'schema_version'")
        connection.close()
        os.utime(self.store_path, (0, 0))
        self.assertIn("is schema 15. This converter requires schema 18. Use the documented forward conversion "
                      "for your source version.", self.refused("convert"))
        connection = sqlite3.connect(self.store_path, isolation_level=None)
        connection.execute("UPDATE meta SET value = '18' WHERE key = 'schema_version'")
        connection.execute("UPDATE meta SET value = ? WHERE key = 'authority_uuid'", ("1" * 31 + "b",))
        connection.close()
        os.utime(self.store_path, (0, 0))
        self.assertIn("belongs to Authority", self.refused("convert"))

    def test_an_unsettled_or_stale_settled_read_is_refused(self):
        unsettled = dict(self.settled_document, jobs=[{"job_id": "job-a", "stages": [
            {"stage_id": "job-a/implementation", "state": "running", "runtime": None}]}])
        Path(self.settled).write_text(json.dumps(unsettled))
        self.assertIn("not settled: job-a/implementation is running", self.refused("convert"))
        Path(self.settled).write_text(json.dumps(self.settled_document))
        os.utime(self.store_path)          # written after the settled read
        self.assertIn("changed after", self.refused("convert"))
        self.assertFalse(os.path.lexists(self.names["partial"]))

    def test_a_filtered_status_view_is_refused(self):
        """`status --json` defaults to `--archive visible`; only the complete view is compared."""
        for view in (job_archive.select(self.settled_document, "visible"),
                     job_archive.select(self.settled_document, "archived"),
                     dict(self.settled_document, project_filter="unassigned")):
            Path(self.settled).write_text(json.dumps(view))
            self.assertIn("--json --archive all", self.refused("convert"))
            self.assertFalse(os.path.lexists(self.names["partial"]))
        self.assertSourceIntact()

    def test_a_running_stack_is_refused(self):
        with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
            self.assertIn("converted only under a stopped stack", self.refused("convert"))
        self.assertSourceIntact()

    def test_wal_bytes_without_a_valid_frame_carry_no_row_and_are_recorded(self):
        """SQLite's own recovery reads no committed frame from them; the fold records their digest."""
        before = self.rows(self.store_path)
        os.utime(self.store_path, (conversion._instant(SETTLED_AT) - 60,) * 2)
        Path(self.store_path + "-wal").write_bytes(b"frames")
        os.utime(self.store_path + "-wal", (0, 0))
        code, said = self.run_step("convert")
        self.assertEqual(code, 0, said)
        folded = json.loads(Path(self.names["record"]).read_text())["wal_checkpoint"]
        self.assertEqual((folded["wal_bytes_before"], folded["wal_sha256_before"]),
                         (6, hashlib.sha256(b"frames").hexdigest()))
        self.assertEqual(self.rows(self.store_path), before)


def strand_in_wal(test, place, *statements, at):
    """02L D-ai: what the rollout found. A writer commits in WAL mode and
    closes while a reader is still open, so SQLite leaves every committed
    frame in `-wal`; the reader's close cannot checkpoint. Simulated with
    real SQLite connections, not crafted bytes."""
    writer = sqlite3.connect(place, isolation_level=None)
    writer.execute("PRAGMA journal_mode = WAL")
    for statement in statements:
        writer.execute(statement)
    reader_ = sqlite3.connect("file:" + place + "?mode=ro", uri=True)
    reader_.execute("SELECT count(*) FROM meta").fetchone()
    writer.close()
    reader_.close()
    test.assertGreater(os.path.getsize(place + "-wal"), 0)
    for one in (place, place + "-wal"):
        os.utime(one, (at, at))


def main_file_only(place, sql):
    """Read the store FILE alone, ignoring any WAL."""
    with closing(sqlite3.connect("file:" + place + "?immutable=1", uri=True)) as connection:
        return connection.execute(sql).fetchall()


class AWalLeftByACleanStopIsFolded(Fixture):
    """02L D-ai: committed rows that exist only in the WAL are carried, never lost."""

    def strand(self):
        with closing(sqlite3.connect(self.store_path)) as connection:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(operations)")]
        copied = ", ".join("'other-wal'" if name == "operation_id" else '"' + name + '"' for name in columns)
        strand_in_wal(self, self.store_path,
                      "INSERT INTO operations SELECT " + copied + " FROM operations WHERE operation_id = 'other-1'",
                      at=conversion._instant(SETTLED_AT) - 30)
        self.assertEqual(main_file_only(self.store_path, "SELECT 1 FROM operations WHERE operation_id = 'other-wal'"), [])
        self.wal_bytes = os.path.getsize(self.store_path + "-wal")

    def assertCarried(self):
        with closing(sqlite3.connect(self.store_path)) as connection:
            self.assertEqual(connection.execute(
                "SELECT kind FROM operations WHERE operation_id = 'other-wal'").fetchall(), [("sample",)])
            self.assertEqual(connection.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'").fetchall(), [("19",)])

    def test_rows_only_in_the_wal_are_present_after_cutover_and_the_fold_is_recorded(self):
        self.strand()
        code, said = self.run_step("convert")
        self.assertEqual(code, 0, said)
        self.assertFalse(os.path.exists(self.store_path + "-wal") and os.path.getsize(self.store_path + "-wal"))
        record = json.loads(Path(self.names["record"]).read_text())
        self.assertEqual(record["wal_checkpoint"]["wal_bytes_before"], self.wal_bytes)
        self.assertEqual(record["wal_checkpoint"]["checkpoint"]["busy"], 0)
        self.assertEqual(record["wal_checkpoint"]["main_sha256_after"], record["source"]["files"]["main"])
        for step in ("verify", "cutover"):
            code, said = self.run_step(step)
            self.assertEqual(code, 0, said)
        self.assertCarried()

    def test_a_store_held_open_is_refused_naming_the_holder_and_nothing_is_lost(self):
        self.strand()
        before = (self.bytes(self.store_path), self.bytes(self.store_path + "-wal"))
        with self.held_by_another_process(self.store_path, "operations") as holder, self.host_locks():
            said = self.refused("convert")
        self.assertIn("nonempty WAL", said)
        self.assertIn("pid " + str(holder), said)
        self.assertIn("Nothing was changed", said)
        self.assertEqual((self.bytes(self.store_path), self.bytes(self.store_path + "-wal")), before)
        self.assertFalse(os.path.lexists(self.names["record"]))
        for step in ("convert", "verify", "cutover"):
            code, said = self.run_step(step)
            self.assertEqual(code, 0, said)
        self.assertCarried()

    def test_a_holder_in_this_process_loses_its_lock_to_a_plain_read_of_the_file_so_holders_are_children(self):
        """05E: why `held_by_another_process` exists. A plain open and close of the
        main file (the converter's checksum read) releases every lock this process
        holds on it, so an in-process SQLite holder stops being a holder."""
        def mine():
            return [one for one in Path("/proc/locks").read_text().splitlines() if " " + str(os.getpid()) + " " in one]
        holder = sqlite3.connect("file:" + self.store_path + "?mode=ro", uri=True, isolation_level=None)
        try:
            holder.execute("BEGIN")
            holder.execute("SELECT count(*) FROM operations").fetchall()
            inode = ":" + str(os.stat(self.store_path).st_ino) + " "
            self.assertTrue([one for one in mine() if inode in one], mine())
            conversion._sha256(self.store_path)
            self.assertFalse([one for one in mine() if inode in one], "a checksum read dropped the in-process holder's lock on the file")
        finally:
            holder.close()
        # The same holder in a child process keeps its lock through the same read.
        with self.held_by_another_process(self.store_path, "operations") as child, self.host_locks():
            conversion._sha256(self.store_path)
            self.assertEqual([one.split(" (")[0] for one in conversion._holders(self.store_path)], ["pid " + str(child)])

    def test_no_conversion_step_opens_the_shm_file_so_no_held_lock_can_be_dropped(self):
        """05E audit: POSIX locks are per process. A WAL connection keeps its read or
        write lock in `-shm` and a SHARED lock on the MAIN file (on close SQLite
        tries EXCLUSIVE on the main file to learn whether it is the last
        connection, and if so checkpoints and deletes the WAL). A plain open and
        close of either file in the holder's own process releases that file's
        lock. The converter reads the main file and `-wal`/`-journal` plainly
        (checksums), always as a process holding no connection of its own, after
        the stopped-instance admission lock and the /proc/locks holder check; it
        never opens `-shm`. This records every plain open of a store file across
        convert, verify and cutover and finds no `-shm`."""
        import builtins
        self.strand()
        opened, plain, low = [], builtins.open, os.open

        def watch(place):
            if isinstance(place, (str, bytes, os.PathLike)) and str(os.fsdecode(place)).startswith(self.store_path):
                opened.append(os.fsdecode(place))

        def opening(place, *arguments, **named):
            watch(place)
            return plain(place, *arguments, **named)

        def descriptor(place, *arguments, **named):
            watch(place)
            return low(place, *arguments, **named)

        with mock.patch.object(builtins, "open", opening), mock.patch.object(os, "open", descriptor):
            self.convertsAll()
        self.assertTrue(opened)
        self.assertEqual([one for one in opened if one.endswith("-shm")], [])

    def assertRefusedUnchanged(self, *expected):
        """Refused before any checkpoint, copy or write; the WAL still holds its rows."""
        before = {path.name: self.bytes(path) for path in Path(self.places["stores"]).iterdir() if path.is_file()}
        said = self.refused("convert")
        for text in expected:
            self.assertIn(text, said)
        self.assertIn("Nothing was changed", said)
        self.assertIn("baton-v12-stack admin run-store --instance " + self.places["instance"] + " convert --settled-status " + self.settled, said)
        self.assertEqual({path.name: self.bytes(path) for path in Path(self.places["stores"]).iterdir() if path.is_file()}, before)
        self.assertFalse(os.path.lexists(self.names["record"]))
        self.assertFalse(os.path.lexists(self.store_path + conversion.WAL_CHECKPOINTS))
        self.assertEqual(main_file_only(self.store_path, "SELECT 1 FROM operations WHERE operation_id = 'other-wal'"), [])
        return said

    def convertsAll(self):
        for step in ("convert", "verify", "cutover"):
            code, said = self.run_step(step)
            self.assertEqual(code, 0, said)
        self.assertCarried()

    def shm(self):
        # A WAL reader leaves the -shm a lock is taken on; give the strand one.
        with closing(sqlite3.connect("file:" + self.store_path + "?mode=ro", uri=True)) as reader_:
            reader_.execute("SELECT 1").fetchone()
        self.assertTrue(os.path.exists(self.store_path + "-shm"))
        return self.store_path + "-shm"

    def test_a_lock_on_the_shm_by_another_uid_refuses_naming_the_pid_and_what_to_stop(self):
        # Any uid counts, root's included: the lock table shows every process.
        # Pid 1 is root's init on this host; its name is world-readable.
        self.assertNotEqual(os.geteuid(), 0)
        self.strand()
        self.lock(self.shm(), pid=1)
        self.assertRefusedUnchanged("is open by pid 1 (" + Path("/proc/1/comm").read_text().strip() + ")", "stop it", "manager or publisher")
        self.locks.write_text("")
        self.convertsAll()

    def test_a_lock_by_a_pid_whose_name_cannot_be_read_is_named_unknown(self):
        self.strand()
        self.lock(self.store_path, pid=2 ** 30)
        self.assertRefusedUnchanged("is open by pid " + str(2 ** 30) + " (unknown)")

    def test_both_device_spellings_and_waiters_on_the_wal_and_database_refuse(self):
        self.strand()
        for place, spelling, waiting in ((self.store_path + "-wal", "hex", False), (self.store_path, "decimal", False), (self.store_path, "hex", True)):
            with self.subTest(place=place, spelling=spelling, waiting=waiting):
                self.locks.write_text("")
                self.lock(place, pid=2 ** 30, spelling=spelling, waiting=waiting)
                self.assertRefusedUnchanged("pid " + str(2 ** 30))

    def test_a_major_minor_spelled_in_hex_matches_a_device_above_nine(self):
        # 259:2 (an NVMe partition) is printed 103:02 by the kernel.
        self.assertIn((259, 2), conversion._device_spellings("103:02"))
        self.assertIn((259, 2), conversion._device_spellings("259:2"))
        self.assertIn((0x10, 0x2a), conversion._device_spellings("10:2a"))

    def test_the_same_inode_on_another_device_is_not_a_holder(self):
        self.strand()
        held = os.stat(self.store_path)
        other = (os.major(held.st_dev) + 7, os.minor(held.st_dev) + 3)
        for place in (self.store_path, self.store_path + "-wal"):
            self.lock(place, pid=2 ** 30, device=other)
            self.lock(place, pid=2 ** 30, spelling="decimal", device=other)
        self.lock(self.store_path, pid=2 ** 30, inode=held.st_ino + 1)
        self.convertsAll()

    def mountinfo(self, *mounts):
        """A simulated /proc/self/mountinfo of (mount point, "MAJ:MIN") rows."""
        place = self.root / "mountinfo"
        place.write_text("".join(str(20 + index) + " 1 " + device + " / " + point.replace("\\", "\\134").replace(" ", "\\040")
                                 + " rw,relatime shared:1 - btrfs /dev/sda2 rw\n" for index, (point, device) in enumerate(mounts)))
        self.enterContext(mock.patch.object(conversion, "MOUNTINFO", str(place)))
        return place

    def test_a_btrfs_subvolume_lock_is_matched_by_the_mounts_device(self):
        # On a btrfs subvolume st_dev is the subvolume's anonymous device, while
        # /proc/locks records the superblock's device, which mountinfo shows.
        self.strand()
        held = os.stat(self.store_path)
        superblock = (os.major(held.st_dev) + 5, os.minor(held.st_dev) + 0x2c)
        self.mountinfo(("/", "8:1"), (os.path.realpath(self.root), "%d:%d" % superblock))
        self.lock(self.shm(), pid=1, device=superblock)
        self.assertNotIn(superblock, conversion._device_spellings("%02x:%02x" % (os.major(held.st_dev), os.minor(held.st_dev))))
        self.assertRefusedUnchanged("is open by pid 1 (")
        self.locks.write_text("")
        self.convertsAll()

    def test_the_mount_is_the_longest_containing_mount_point_with_escapes_read(self):
        place = self.mountinfo(("/", "8:1"), ("/srv/a b", "0:40"), ("/srv/a b/c", "0:41"), ("/srv/a b/cd", "0:42"),
                               ("/srv/a b/c", "0:43"), ("/srv/a\\b", "0:44"))
        self.assertIn("/srv/a\\040b", place.read_text())
        self.assertEqual(conversion._mount_device("/srv/a b/c/store.sqlite3"), (0, 43))  # the last stacked mount
        self.assertEqual(conversion._mount_device("/srv/a b/cx/store.sqlite3"), (0, 40))
        self.assertEqual(conversion._mount_device("/srv/a\\b/store.sqlite3"), (0, 44))
        self.assertEqual(conversion._mount_device("/elsewhere/store.sqlite3"), (8, 1))

    def test_an_unreadable_mount_table_refuses_by_name_before_any_write(self):
        self.strand()
        place = self.mountinfo(("/", "8:1"))
        os.chmod(place, 0)
        self.addCleanup(os.chmod, place, 0o600)
        self.assertRefusedUnchanged(str(place) + " cannot be read", "Inside a container the host's holders are invisible")

    def test_no_locks_proceeds(self):
        self.strand()
        self.convertsAll()

    def test_an_unreadable_lock_table_refuses_by_name_before_any_write(self):
        self.strand()
        os.chmod(self.locks, 0)
        self.addCleanup(os.chmod, self.locks, 0o600)
        self.assertRefusedUnchanged(str(self.locks) + " cannot be read", "root's included")

    def test_a_lock_table_line_it_cannot_read_refuses(self):
        self.strand()
        self.locks.write_text("1: POSIX ADVISORY READ 12 not-a-device 0 EOF\n")
        self.assertRefusedUnchanged("cannot read")

    def test_without_a_wal_the_lock_table_is_not_needed_as_before(self):
        os.chmod(self.locks, 0)
        self.addCleanup(os.chmod, self.locks, 0o600)
        for step in ("convert", "verify", "cutover"):
            code, said = self.run_step(step)
            self.assertEqual(code, 0, said)

    def test_a_rerun_after_an_interrupted_convert_is_safe_and_keeps_the_fold_evidence(self):
        self.strand()
        def stop(*_args, **_named):
            raise KeyboardInterrupt("simulated stop after the fold")
        with mock.patch.object(conversion, "_source_checks", stop), self.assertRaises(KeyboardInterrupt):
            self.run_step("convert")
        self.assertFalse(os.path.lexists(self.names["record"]))
        for step in ("convert", "convert", "verify", "cutover"):
            code, said = self.run_step(step)
            self.assertEqual(code, 0, said)
        self.assertCarried()
        [history] = (Path(self.destination) / conversion.HISTORY).read_text().splitlines()
        self.assertEqual(json.loads(history)["wal_checkpoint"]["wal_bytes_before"], self.wal_bytes)


class AnInterruptionIsContinuedForward(Fixture):

    def crash(self, target, name):
        def stop(*_args, **_named):
            raise KeyboardInterrupt("simulated stop at " + name)
        return mock.patch.object(target, name, stop)

    def test_a_stop_before_the_copy_is_recorded_leaves_only_an_ineligible_partial(self):
        with self.crash(conversion, "_fsync"), self.assertRaises(KeyboardInterrupt):
            self.run_step("convert")
        self.assertSourceIntact()
        self.assertTrue(os.path.lexists(self.names["partial"]))
        self.assertFalse(os.path.lexists(self.names["record"]))
        self.assertIn("no converted store to verify", self.refused("verify"))
        self.assertIn("no conversion record", self.refused("cutover"))
        self.assertEqual(json.loads(self.run_step("show")[1])["next"],
                         "admin run-store convert --settled-status <status.json>")
        # RERUN: the stale partial is discarded and the conversion completes.
        self.assertEqual(self.run_step("convert")[0], 0)
        self.assertFalse(os.path.lexists(self.names["partial"]))
        self.assertEqual(self.run_step("verify")[0], 0)

    def test_a_stop_before_verification_is_never_cut_over(self):
        self.run_step("convert")
        self.assertIn("has not been verified", self.refused("cutover"))
        self.assertSourceIntact()
        self.assertEqual(json.loads(self.run_step("show")[1])["next"], "admin run-store verify")

    def test_a_tampered_or_differing_conversion_is_not_verified(self):
        self.run_step("convert")
        connection = sqlite3.connect(self.names["converted"], isolation_level=None)
        connection.execute("DELETE FROM operations WHERE operation_id = 'obs-2'")
        connection.close()
        self.assertIn("is not the file its record names", self.refused("verify"))
        self.assertIn("has not been verified", self.refused("cutover"))
        self.assertSourceIntact()

    def test_a_status_that_differs_is_not_eligible(self):
        self.run_step("convert")
        def differing(settings, clock=None):
            return dict(reader(settings, clock), jobs=[])
        self.assertIn("differs from the settled status", self.refused("verify", reader=differing))
        self.assertIn("has not been verified", self.refused("cutover"))

    def test_the_complete_status_view_is_compared_whole_but_for_the_works_read_instant(self):
        """What `status --instance I --json --archive all` writes: the archive view, and a Works read
        stamped when the Authority store was read, after the Job read. Only that instant is not compared."""
        def works(read):
            return dict(read, works=[], work_read={"schema": "baton.v12.work-read/1", "state": "available",
                                                   "observed_at": read["observed_at"],
                                                   "jobs_observed_at": read["observed_at"]})
        def with_works(settings, clock=None):
            return works(reader(settings, clock))
        settled = job_archive.select(works(self.settled_document), "all")
        settled["work_read"]["observed_at"] = "2026-12-03T00:00:01.200Z"
        Path(self.settled).write_text(json.dumps(settled, sort_keys=True))
        self.run_step("convert")
        later = dict(settled, work_read=dict(settled["work_read"], state="unavailable"))
        self.settled = str(self.root / "later.json")
        Path(self.settled).write_text(json.dumps(later, sort_keys=True))
        self.assertIn("recorded the settled status", self.run_step("convert")[1])
        self.assertIn("differs from the settled status the old engine wrote, in work_read",
                      self.refused("verify", reader=with_works))
        self.settled = str(self.root / "settled.json")
        self.assertIn("recorded the settled status", self.run_step("convert")[1])
        self.assertEqual(self.run_step("verify", reader=with_works)[0], 0)
        self.assertEqual(json.loads(Path(self.names["status"]).read_text())["archive_filter"], "all")

    def test_a_source_written_after_conversion_must_be_converted_again(self):
        self.run_step("convert")
        connection = sqlite3.connect(self.store_path, isolation_level=None)
        connection.execute("INSERT INTO meta (key, value) VALUES ('written', 'by the old engine')")
        connection.close()
        self.assertIn("changed after it was converted", self.refused("verify"))

    def test_a_stop_after_verification_before_the_switch_is_finished_by_rerunning(self):
        self.run_step("convert")
        self.run_step("verify")
        with self.crash(conversion.os, "replace"), self.assertRaises(KeyboardInterrupt):
            self.run_step("cutover")
        # The store's own name still names the whole schema-18 source.
        self.assertEqual(self.bytes(self.store_path), self.source)
        with self.assertRaises(ContractRefusal) as raised:
            JobStore.open(self.store_path, authority_uuid=UUID, incarnation="early", clock=lambda: fixtures.NOW)
        self.assertIn("admin run-store --instance <instance.json> convert", str(raised.exception))
        self.assertEqual(self.bytes(self.store_path), self.source)
        self.assertEqual(json.loads(self.run_step("show")[1])["next"], "admin run-store cutover")
        code, said = self.run_step("cutover")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.bytes(self.names["retired"]), self.source)
        with JobStore.open_readonly(self.store_path, authority_uuid=UUID, incarnation="after",
                                    clock=lambda: fixtures.NOW) as store:
            self.assertEqual(store.schema_version, 19)

    def test_a_wal_mode_source_is_the_same_source_with_or_without_its_empty_sidecars(self):
        """What a WAL-mode store that stopped cleanly leaves: an empty `-wal` and a `-shm`. A stop
        after cutover moved them aside, then any open of the source, may make them reappear empty."""
        connection = sqlite3.connect(self.store_path, isolation_level=None)
        connection.execute("PRAGMA journal_mode = WAL")
        connection.close()
        for suffix, size in (("-wal", 0), ("-shm", 32768)):
            Path(self.store_path + suffix).write_bytes(b"\0" * size)
        settled = conversion._instant(SETTLED_AT)
        os.utime(self.store_path, (settled - 60, settled - 60))
        self.source = self.bytes(self.store_path)
        self.run_step("convert")
        self.run_step("verify")
        with self.crash(conversion.os, "replace"), self.assertRaises(KeyboardInterrupt):
            self.run_step("cutover")
        recorded = json.loads(Path(self.names["record"]).read_text())["source"]["files"]
        self.assertEqual(recorded, {"main": hashlib.sha256(self.source).hexdigest()})
        # The interrupted cutover stopped at the sidecar move; a refused open's close may then remove
        # the empty WAL, and another open may create it again. Neither is a change to the store.
        with self.assertRaises(ContractRefusal):
            JobStore.open(self.store_path, authority_uuid=UUID, incarnation="early", clock=lambda: fixtures.NOW)
        for present in (False, True):
            if os.path.lexists(self.store_path + "-wal"):
                os.unlink(self.store_path + "-wal")
            if present:
                Path(self.store_path + "-wal").write_bytes(b"")
            self.assertEqual(conversion._files(self.store_path), recorded)
        self.assertEqual(self.bytes(self.store_path), self.source)
        code, said = self.run_step("cutover")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.bytes(self.names["retired"]), self.source)
        self.assertFalse(os.path.lexists(self.store_path + "-wal"))
        with JobStore.open_readonly(self.store_path, authority_uuid=UUID, incarnation="after",
                                    clock=lambda: fixtures.NOW) as store:
            self.assertEqual(store.schema_version, 19)

    def test_a_stop_after_the_switch_is_finished_by_rerunning(self):
        self.run_step("convert")
        self.run_step("verify")
        with self.crash(conversion, "_completed"), self.assertRaises(KeyboardInterrupt):
            self.run_step("cutover")
        converted = self.bytes(self.store_path)
        self.assertNotEqual(converted, self.source)
        self.assertFalse(os.path.lexists(Path(self.destination) / conversion.HISTORY))
        # A convert rerun now does nothing but point at the cutover.
        self.assertIn("finish it with `admin run-store cutover`", self.run_step("convert")[1])
        code, said = self.run_step("cutover")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.bytes(self.store_path), converted)
        self.assertEqual(len((Path(self.destination) / conversion.HISTORY).read_text().splitlines()), 1)
        self.assertEqual(json.loads(self.run_step("show")[1])["next"], "none: the store is schema 19")


class AnEarlierPassIsWithdrawnBeforeVerifyingAgain(Fixture):
    """Review 2026-12-03T16:41:40Z [1]: a refused or interrupted re-verification leaves nothing to cut over."""
    crash = AnInterruptionIsContinuedForward.crash

    def passed_once(self):
        self.run_step("convert")
        self.assertEqual(self.run_step("verify")[0], 0)
        self.assertEqual(json.loads(self.run_step("show")[1])["next"], "admin run-store cutover")

    def assertWithdrawn(self):
        record = json.loads(Path(self.names["record"]).read_text())
        self.assertEqual(record["state"], "converted")
        self.assertNotIn("verification", record)
        self.assertNotIn("verified_at", record)
        self.assertEqual(json.loads(self.run_step("show")[1])["next"], "admin run-store verify")
        self.assertIn("has not been verified", self.refused("cutover"))
        self.assertSourceIntact()

    def finishes_after_a_new_pass(self):
        self.assertEqual(self.run_step("verify")[0], 0)
        self.assertEqual(self.run_step("cutover")[0], 0)
        self.assertEqual(json.loads(self.run_step("show")[1])["next"], "none: the store is schema 19")

    def test_a_refused_reverification_withdraws_the_earlier_pass(self):
        self.passed_once()
        def one_fact_changed(settings, clock=None):
            read = reader(settings, clock)
            return dict(read, jobs=[dict(read["jobs"][0], archived=not read["jobs"][0].get("archived"))]
                        + read["jobs"][1:])
        self.assertIn("differs from the settled status", self.refused("verify", reader=one_fact_changed))
        self.assertWithdrawn()
        self.finishes_after_a_new_pass()

    def test_an_interrupted_reverification_withdraws_the_earlier_pass(self):
        for where in ("_recorded_status", "_replays", "_comparable"):
            with self.subTest(stopped_at=where):
                self.setUp() if where != "_recorded_status" else None
                self.passed_once()
                with self.crash(conversion, where), self.assertRaises(KeyboardInterrupt):
                    self.run_step("verify")
                self.assertWithdrawn()
                self.finishes_after_a_new_pass()

    def test_the_withdrawal_is_durable_before_anything_is_checked(self):
        self.passed_once()
        published = []
        real = conversion._publish
        def watching(place, document):
            published.append((place, document.get("state")))
            return real(place, document)
        def stop(*_args, **_named):
            raise KeyboardInterrupt("simulated stop at the first check")
        with mock.patch.object(conversion, "_publish", watching), \
                mock.patch.object(conversion, "_files", stop), self.assertRaises(KeyboardInterrupt):
            self.run_step("verify")
        self.assertEqual(published, [(self.names["record"], "converted")])
        self.assertWithdrawn()


class TheSettledStatusIsTheOneConvertAccepted(Fixture):
    """Review 2026-12-03T16:41:40Z [2]: verify compares the exact, complete bytes convert accepted."""

    def test_a_replaced_settled_status_is_refused_even_after_a_pass(self):
        self.run_step("convert")
        self.assertEqual(self.run_step("verify")[0], 0)
        original = Path(self.settled).read_bytes()
        replacements = {
            "visible view": json.dumps(job_archive.select(self.settled_document, "visible"), sort_keys=True),
            "other complete bytes": json.dumps(self.settled_document, sort_keys=True, indent=1),
        }
        for label, replacement in replacements.items():
            with self.subTest(replacement=label):
                Path(self.settled).write_text(replacement)
                said = self.refused("verify")
                self.assertIn("is not the settled status `admin run-store convert` accepted", said)
                self.assertIn("--settled-status", said)
                shown = json.loads(self.run_step("show")[1])
                self.assertEqual((shown["settled_status"], shown["next"]),
                                 ("replaced or missing", "admin run-store convert --settled-status <status.json>"))
                self.assertIn("has not been verified", self.refused("cutover"))
        os.unlink(self.settled)
        self.assertIn("cannot be read", self.refused("verify"))
        Path(self.settled).write_bytes(original)
        self.assertSourceIntact()

    def test_a_fresh_complete_status_is_recorded_for_an_unchanged_source(self):
        self.run_step("convert")
        converted = self.bytes(self.names["converted"])
        inode = os.stat(self.names["converted"]).st_ino
        Path(self.settled).write_text(json.dumps(job_archive.select(self.settled_document, "visible")))
        self.assertIn("is not the settled status", self.refused("verify"))
        # A filtered view is not accepted as the fresh status either.
        self.assertIn("--json --archive all", self.refused("convert"))
        fresh = str(self.root / "fresh.json")
        Path(fresh).write_text(json.dumps(job_archive.select(self.settled_document, "all"), sort_keys=True))
        self.settled = fresh
        code, said = self.run_step("convert")
        self.assertEqual(code, 0, said)
        self.assertIn("recorded the settled status " + fresh, said)
        record = json.loads(Path(self.names["record"]).read_text())
        self.assertEqual(record["settled_status"]["path"], fresh)
        self.assertEqual(record["settled_status"]["sha256"], hashlib.sha256(Path(fresh).read_bytes()).hexdigest())
        self.assertEqual(record["state"], "converted")
        # The copy is kept: same file, same bytes.
        self.assertEqual((os.stat(self.names["converted"]).st_ino, self.bytes(self.names["converted"])),
                         (inode, converted))
        self.assertIn("converted already", self.run_step("convert")[1])
        self.assertEqual(self.run_step("verify")[0], 0)
        self.assertEqual(self.run_step("cutover")[0], 0)
        self.assertSourceRetired()

    def test_the_digest_is_of_the_bytes_that_were_parsed(self):
        """A status replaced between the parse and a second read cannot be recorded under the old digest."""
        accepted = Path(self.settled).read_bytes()
        real = Path.read_bytes
        def once_then_replaced(path):
            data = real(path)
            if str(path) == self.settled:
                Path(self.settled).write_text(json.dumps(job_archive.select(self.settled_document, "visible")))
            return data
        with mock.patch.object(Path, "read_bytes", once_then_replaced):
            self.run_step("convert")
        record = json.loads(Path(self.names["record"]).read_text())
        self.assertEqual(record["settled_status"]["sha256"], hashlib.sha256(accepted).hexdigest())
        self.assertIn("is not the settled status", self.refused("verify"))

    def assertSourceRetired(self):
        self.assertEqual(self.bytes(self.names["retired"]), self.source)


class TheCopyKeepsTheStoresAccess(Fixture):
    """Review 2026-12-03T16:41:40Z [3]: the converted store is never more open than its source, at any instant.

    ASSUMPTIONS, stated: the store's owner is the instance's service identity, and the converter runs as
    that owner (or root, which can hand the copy over); a POSIX access ACL is the only access attribute
    copied, and others (an SELinux label) are the file system's to assign.
    """

    def setUp(self):
        held = os.umask(0o022)
        self.addCleanup(os.umask, held)
        super().setUp()

    def access(self, place):
        return conversion._access(place)

    def watched_convert(self):
        """Convert, recording the partial copy's access when SQLite first opens it."""
        seen = []
        real = conversion.sqlite3.connect
        def connect(place, *args, **named):
            if place == self.names["partial"]:
                seen.append(self.access(place))
            return real(place, *args, **named)
        with mock.patch.object(conversion.sqlite3, "connect", connect):
            code, said = self.run_step("convert")
        self.assertEqual(code, 0, said)
        return seen

    def through_cutover(self, expected):
        for name in ("converted",):
            self.assertEqual(self.access(self.names[name]), expected)
        self.assertEqual(json.loads(Path(self.names["record"]).read_text())["source"]["access"], expected)
        self.assertEqual(self.run_step("verify")[0], 0)
        self.assertEqual(self.run_step("cutover")[0], 0)
        self.assertEqual(self.access(self.store_path), expected)
        self.assertEqual(self.access(self.names["retired"]), expected)
        with JobStore.open(self.store_path, authority_uuid=UUID, incarnation="serving-19",
                           clock=lambda: fixtures.NOW) as store:
            store.transact("first-write", "sample", job_signature("sample", {"n": 1}), lambda c: {"job_id": "job-a"})
            for suffix in ("-wal", "-shm"):
                if os.path.exists(self.store_path + suffix):
                    self.assertEqual(stat.S_IMODE(os.stat(self.store_path + suffix).st_mode) & 0o077,
                                     expected["mode"] & 0o077, suffix)

    def test_a_0600_source_gives_a_0600_copy_from_the_outset_under_umask_022(self):
        os.chmod(self.store_path, 0o600)
        expected = self.access(self.store_path)
        seen = self.watched_convert()
        self.assertEqual(seen, [expected])
        self.through_cutover(expected)

    def test_a_group_readable_source_keeps_its_group_and_bits(self):
        other = [gid for gid in os.getgroups() if gid != os.getegid()]
        group = other[0] if other else os.getegid()
        os.chown(self.store_path, -1, group)
        os.chmod(self.store_path, 0o640)
        expected = self.access(self.store_path)
        self.assertEqual((expected["gid"], expected["mode"]), (group, 0o640))
        self.assertEqual(self.watched_convert(), [expected])
        self.through_cutover(expected)

    def test_an_access_acl_is_carried_through_cutover(self):
        acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", tag, perm, ident) for tag, perm, ident in (
            (0x01, 6, 0xffffffff), (0x02, 4, 65534), (0x04, 0, 0xffffffff), (0x10, 4, 0xffffffff),
            (0x20, 0, 0xffffffff)))
        os.chmod(self.store_path, 0o600)
        try:
            os.setxattr(self.store_path, conversion.ACL_XATTR, acl)
            os.setxattr(os.path.dirname(self.store_path), "system.posix_acl_default", acl)
        except OSError as failure:
            # THIS FILE SYSTEM KEEPS NO ACL: then neither file has one, and that is still checked.
            self.assertIn(failure.errno, (errno.ENOTSUP, errno.EOPNOTSUPP))
            expected = self.access(self.store_path)
            self.assertIsNone(expected["acl"])
            self.assertEqual(self.watched_convert(), [expected])
            self.through_cutover(expected)
            return
        expected = self.access(self.store_path)
        self.assertEqual(expected["acl"], acl.hex())
        self.assertEqual(self.watched_convert(), [expected])
        self.through_cutover(expected)

    def test_a_source_without_an_acl_gets_none_from_its_directory(self):
        os.chmod(self.store_path, 0o600)
        dflt = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", tag, perm, ident) for tag, perm, ident in (
            (0x01, 7, 0xffffffff), (0x02, 7, 65534), (0x04, 7, 0xffffffff), (0x10, 7, 0xffffffff),
            (0x20, 7, 0xffffffff)))
        try:
            os.setxattr(os.path.dirname(self.store_path), "system.posix_acl_default", dflt)
        except OSError as failure:
            self.assertIn(failure.errno, (errno.ENOTSUP, errno.EOPNOTSUPP))
        expected = self.access(self.store_path)
        self.assertIsNone(expected["acl"])
        self.assertEqual(self.watched_convert(), [expected])
        self.through_cutover(expected)

    def test_access_changed_after_conversion_or_verification_is_refused(self):
        os.chmod(self.store_path, 0o600)
        self.watched_convert()
        os.chmod(self.names["converted"], 0o644)
        self.assertIn("is not the access recorded at conversion", self.refused("verify"))
        os.chmod(self.names["converted"], 0o600)
        self.assertEqual(self.run_step("verify")[0], 0)
        os.chmod(self.names["converted"], 0o644)
        self.assertIn("no longer has the store's access", self.refused("cutover"))
        self.assertEqual(self.bytes(self.store_path), self.source)
        # Rerunning convert makes a correct copy again.
        os.chmod(self.names["converted"], 0o600)
        os.chmod(self.store_path, 0o640)
        self.assertEqual(self.watched_convert(), [self.access(self.store_path)])
        self.assertEqual(self.access(self.names["converted"])["mode"], 0o640)

    def test_source_access_tightened_after_verification_requires_reconversion(self):
        os.chmod(self.store_path, 0o640)
        self.run_step("convert")
        self.run_step("verify")
        os.chmod(self.store_path, 0o600)
        expected = self.access(self.store_path)
        self.assertIn("rerun", self.refused("cutover"))
        self.assertSourceIntact()
        self.assertEqual(self.access(self.store_path), expected)
        self.assertEqual(self.watched_convert(), [expected])
        self.through_cutover(expected)

    def test_a_converter_that_is_not_the_stores_owner_refuses_before_writing(self):
        # A stale partial from an earlier attempt is not even discarded by the wrong identity.
        Path(self.names["partial"]).write_bytes(b"earlier attempt")
        with mock.patch.object(conversion.os, "geteuid", lambda: self.access(self.store_path)["uid"] + 1):
            said = self.refused("convert")
        self.assertEqual(self.bytes(self.names["partial"]), b"earlier attempt")
        os.unlink(self.names["partial"])
        self.assertIn("Run it as the store's owner", said)
        self.assertFalse(os.path.lexists(self.names["partial"]))
        self.assertFalse(os.path.lexists(self.names["record"]))
        self.assertSourceIntact()


class TheConverterIsBoundToTheFormatsItWasWrittenFor(unittest.TestCase):

    def test_the_pinned_shapes_are_this_builds_and_differ_only_by_the_step(self):
        shapes = conversion._shapes()
        self.assertEqual(set(shapes[19]) - set(shapes[18]), {conversion.ADMISSION_TABLE})
        self.assertEqual({k: v for k, v in shapes[19].items() if k != conversion.ADMISSION_TABLE}, shapes[18])

    def test_a_drifted_build_refuses_to_convert(self):
        with mock.patch.dict(conversion.SHAPE_DIGESTS, {19: "0" * 64}):
            with self.assertRaises(conversion.ConversionRefusal) as raised:
                conversion._shapes()
        self.assertIn("not the converter's pinned", str(raised.exception))
        with mock.patch.object(conversion.schema, "SCHEMA_VERSION", 20):
            with self.assertRaises(conversion.ConversionRefusal):
                conversion._shapes()

    def test_under_a_later_format_the_refusal_names_the_move_as_exits(self):
        # 084L2 (DEP-3a): the export, fresh install and load as exits; the export runs the instance's own command.
        with mock.patch.object(conversion.schema, "SCHEMA_VERSION", 20):
            with self.assertRaises(conversion.ConversionRefusal) as raised:
                conversion._shapes({"destination": "/srv/old/instance"})
        self.assertIn("wrong converter for this build", str(raised.exception))
        from baton_v12 import exits
        carried = exits.exits_of(raised.exception)
        self.assertEqual([one["label"] for one in carried], ["export", "install", "load"])
        self.assertEqual(carried[0]["command"], ["/srv/old/instance/distro/baton-v12-stack", "job", "export", "--output",
                                                 "<jobs.json>", "--instance", "/srv/old/instance/instance.json"])
        # The load runs on the FRESH instance with that instance's own command (`job_export.load_argv`, review r1 #3).
        self.assertEqual(carried[2]["command"], ["NEW_INSTANCE_DIR/distro/baton-v12-stack", "job", "load", "--input",
                                                 "<jobs.json>", "--request-id", "NEW_UUID", "--instance",
                                                 "NEW_INSTANCE_DIR/instance.json"])
        self.assertEqual(carried[2]["fill"], ["NEW_INSTANCE_DIR", "NEW_UUID", "<jobs.json>"])


class AnAuthorityConvertWithoutTheRunStoreConverterChangesNothing(unittest.TestCase):
    """084L2 (review r2 EDGE): on a build whose Job store format this converter does not carry, the Authority
    `convert` (which converts the Run store with it) refuses before any lock, WAL fold or record, and names the export,
    fresh install and load as exits."""

    def test_it_refuses_before_any_effect_naming_the_move(self):
        from baton_v12 import exits
        from tools import authority_conversion
        with mock.patch.object(authority_conversion.instance, "read", return_value={"destination": "/srv/old/instance"}), \
                mock.patch.object(conversion.schema, "SCHEMA_VERSION", conversion.TARGET_VERSION + 1), \
                mock.patch.object(authority_conversion.stack, "admission") as admission:
            with self.assertRaises(conversion.ConversionRefusal) as raised:
                authority_conversion.convert("/srv/old/instance/instance.json", "/srv/settled.json", stream=io.StringIO())
        admission.assert_not_called()
        self.assertIn("Nothing was changed", str(raised.exception))
        self.assertEqual([one["label"] for one in exits.exits_of(raised.exception)], ["export", "install", "load"])


class NoLongLivedPathReadsAStoreFileDirectly(unittest.TestCase):
    """05E round 2 guard. A plain open/read/hash of a store file inside a process
    that holds a SQLite connection to it releases that process's SHARED lock on
    the main file (POSIX locks are per process), so another process's close can
    see itself as the last connection, checkpoint and delete the WAL under the
    holder. Only the stopped-instance converters read store bytes this way
    (after the admission lock and the holder check). This static (AST) scan
    covers the library `src/baton_v12` that the manager, status reader, TUI and
    viewer run on, plus `tools/job_status.py`, `job_viewer.py`, `job_tui.py` and
    `job_manager.py`: none may open/read/copy a store-like path directly, and
    none may import the converters. It is a heuristic over expression text
    (`store`, `sqlite`, `.db`), narrow by design; it does not scan admin tools."""

    ROOT = Path(__file__).resolve().parents[2]
    MODULES = ("job_status.py", "job_viewer.py", "job_tui.py", "job_manager.py")
    DIRECT = {"open", "read_bytes", "read_text", "copyfile", "copy2", "file_digest"}
    STORE = __import__("re").compile(r"store|sqlite|\.db\b", __import__("re").I)

    @classmethod
    def findings(cls, source):
        import ast
        found = []
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                named = [getattr(node, "module", None) or ""] + [one.name for one in node.names]
                if any(one.endswith(("job_store_conversion", "authority_conversion")) for one in named):
                    found.append((node.lineno, "imports a converter"))
            if isinstance(node, ast.Call):
                function = node.func
                name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", None)
                if name not in cls.DIRECT:
                    continue
                owner = ast.unparse(function.value) if isinstance(function, ast.Attribute) else ""
                if owner in ("json", "sqlite3") or owner.endswith("Store"):  # Store.open is the owning API
                    continue
                text = owner + " " + " ".join(ast.unparse(one) for one in node.args[:2])
                if cls.STORE.search(text):
                    found.append((node.lineno, ast.unparse(node)[:80]))
        return found

    def test_the_scan_sees_a_direct_read_of_a_store_file(self):
        self.assertTrue(self.findings("open(job_store_path, 'rb').read()"))
        self.assertTrue(self.findings("Path(self.store).read_bytes()"))
        self.assertTrue(self.findings("from tools import job_store_conversion"))
        self.assertFalse(self.findings("open(archive_path, 'rb')"))

    def test_no_long_lived_module_reads_a_store_file_directly(self):
        files = sorted((self.ROOT / "src" / "baton_v12").rglob("*.py")) + [self.ROOT / "tools" / name for name in self.MODULES]
        self.assertGreater(len(files), 50)
        bad = {str(one.relative_to(self.ROOT)): self.findings(one.read_text()) for one in files}
        self.assertEqual({key: value for key, value in bad.items() if value}, {})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class AuthorityCutover(Fixture):
    """Stopped installed dispatcher; optionally use a pinned old-build export."""
    def setUp(self):
        super().setUp()
        import subprocess
        from baton_v12.authority import Authority
        self.authority_path = self.places["authority_store"]
        base = os.environ.get("BATON_TEST_AUTHORITY_BASE")
        if base:
            subprocess.run([sys.executable, "-c",
                "from baton_v12.authority import Authority; import sys\n"
                "with Authority.create(sys.argv[1], authority_uuid=sys.argv[2]) as a:\n"
                " a.create_work('0000000a-W99','impl',operation_id='original')",
                self.authority_path, UUID], cwd=base,
                env=dict(os.environ, PYTHONPATH=str(Path(base) / "src")), check=True)
        else:
            with Authority.create(self.authority_path, authority_uuid=UUID) as authority:
                authority.create_work("0000000a-W99", "impl", operation_id="original")
            with closing(sqlite3.connect(self.authority_path, isolation_level=None)) as connection:
                connection.execute("DROP TABLE work_run_state")
                connection.execute("DROP TABLE work_run_history")
                connection.execute("DROP TABLE work_objective_revision")  # Job 015: schema 11 only
                connection.execute("DROP TABLE work_progress")  # Job 05N: schema 12 only
                connection.execute("UPDATE meta SET value='9' WHERE key='schema_version'")
        self.original = Path(self.authority_path).read_bytes()
        import datetime
        self.authority_status = str(self.root / "authority-settled.json")
        status = dict(self.settled_document, observed_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
        Path(self.authority_status).write_text(json.dumps(status))
        from tools import authority_conversion
        self.authority_names = authority_conversion.names(self.authority_path)

    def command(self, step):
        stream = io.StringIO()
        original = stack.main
        with mock.patch.object(stack, "main", side_effect=lambda argv, **named: original(argv, **dict(named, stream=stream))):
            result = stack_command.main(["admin", "authority-store", "--instance", self.places["instance"], step]
                                        + (["--settled-status", self.authority_status] if step == "convert" else []))
        return result, stream.getvalue()

    def steps(self):
        for step in ("convert", "verify", "cutover"):
            result, output = self.command(step)
            self.assertEqual(result, 0, output)

    def test_installed_steps_replay_restart_and_original_receipt(self):
        from baton_v12.authority import Authority
        for step in ("convert", "verify", "cutover", "cutover", "show"):
            result, output = self.command(step)
            self.assertEqual(result, 0, output)
        self.assertEqual(Path(self.authority_names["retired"]).read_bytes(), self.original)
        # Job 015: the cut-over schema-10 store then takes upgrade-runtime's in-place step.
        self.assertEqual(Authority.upgrade_store_in_place(self.authority_path, expected_authority_uuid=UUID), (10, 12))
        with Authority.open(self.authority_path, expected_authority_uuid=UUID) as authority:
            receipt = authority.create_work("0000000a-W99", "impl", operation_id="original")
            self.assertEqual(receipt["work_id"], "0000000a-W99")
        # Job conversion follows Authority conversion, retaining schema-18 source.
        for step in ("convert", "verify", "cutover"):
            self.run_step(step)

    def test_refuses_unverified_changed_source_and_target(self):
        self.assertEqual(self.command("convert")[0], 0)
        self.assertEqual(self.command("cutover")[0], 2)
        self.assertEqual(self.command("verify")[0], 0)
        target = Path(self.authority_names["converted"])
        with target.open("ab") as writing:
            writing.write(b"changed")
        self.assertEqual(self.command("cutover")[0], 2)
        self.assertEqual(Path(self.authority_path).read_bytes(), self.original)

    def test_changed_source_refuses_replay(self):
        self.assertEqual(self.command("convert")[0], 0)
        with closing(sqlite3.connect(self.authority_path, isolation_level=None)) as connection:
            connection.execute("UPDATE meta SET value='changed' WHERE key='schema_version'")
        self.assertEqual(self.command("convert")[0], 2)
        self.assertEqual(self.command("verify")[0], 2)
        self.assertEqual(self.command("cutover")[0], 2)

    def test_wrong_instance_and_live_or_unknown_supervisor_refuse(self):
        with mock.patch.object(stack, "ownership", return_value=stack.LIVE):
            self.assertEqual(self.command("convert")[0], 2)
        with mock.patch.object(stack, "ownership", return_value=stack.UNKNOWN):
            self.assertEqual(self.command("convert")[0], 2)
        with closing(sqlite3.connect(self.authority_path, isolation_level=None)) as connection:
            connection.execute("UPDATE meta SET value=? WHERE key='authority_uuid'", ("b" * 32,))
        self.assertEqual(self.command("convert")[0], 2)

    def test_api_writer_refuses(self):
        connection = sqlite3.connect(self.authority_path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.command("convert")[0], 2)
        finally:
            connection.close()
        self.assertEqual(Path(self.authority_path).read_bytes(), self.original)

    def strand_authority(self):
        import time
        strand_in_wal(self, self.authority_path,
                      "UPDATE work SET rationale = 'only in the WAL' WHERE work_id = '0000000a-W99'",
                      at=time.time() - 30)
        self.assertNotEqual(main_file_only(self.authority_path, "SELECT rationale FROM work"), [("only in the WAL",)])
        return os.path.getsize(self.authority_path + "-wal")

    def test_authority_rows_only_in_the_wal_are_present_after_cutover(self):
        wal_bytes = self.strand_authority()
        result, output = self.command("convert")
        self.assertEqual(result, 0, output)
        record = json.loads(output)
        [folded] = record["wal_checkpoints"]
        self.assertEqual((folded["store"], folded["wal_bytes_before"]), (self.authority_path, wal_bytes))
        for step in ("verify", "cutover"):
            result, output = self.command(step)
            self.assertEqual(result, 0, output)
        with closing(sqlite3.connect(self.authority_path)) as connection:
            self.assertEqual(connection.execute("SELECT rationale FROM work WHERE work_id = '0000000a-W99'").fetchall(),
                             [("only in the WAL",)])
            self.assertEqual(connection.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchall(), [("10",)])

    def test_the_authority_serialization_lock_survives_the_conversions_own_plain_reads_of_the_store(self):
        """05E audit: `_selected` holds `BEGIN IMMEDIATE` on the Authority store in this
        process while the step body checksums the same file with plain reads. In
        WAL mode the write lock lives in `-shm`, which no step opens, so a writer
        in another process stays locked out (it would not in rollback-journal
        mode, where the lock is on the main file; Authority stores are
        persistently WAL). The plain main-file reads do drop this process's
        SHARED lock on the main file; see the scan test for why that is bounded."""
        import subprocess
        from tools import authority_conversion
        probe = ("import sqlite3, sys\n"
                 "c = sqlite3.connect(sys.argv[1], timeout=0, isolation_level=None)\n"
                 "try:\n c.execute('BEGIN IMMEDIATE'); print('free')\n"
                 "except sqlite3.OperationalError: print('locked')\n")

        def writer_state():
            return subprocess.run([sys.executable, "-c", probe, self.authority_path], capture_output=True, text=True,
                                  check=True).stdout.strip()
        with authority_conversion._selected(self.places["instance"]) as (document, paths):
            self.assertEqual(writer_state(), "locked")
            authority_conversion._files(paths["store"])
            conversion._sha256(paths["store"])
            conversion._fsync(paths["store"])
            self.assertEqual(writer_state(), "locked")
        self.assertEqual(writer_state(), "free")

    def test_authority_held_open_with_a_wal_is_refused_naming_the_holder(self):
        self.strand_authority()
        before = Path(self.authority_path + "-wal").read_bytes()
        with self.held_by_another_process(self.authority_path, "work") as holder, self.host_locks():
            result, output = self.command("convert")
        self.assertEqual(result, 2)
        self.assertIn("pid " + str(holder), output)
        self.assertEqual(Path(self.authority_path + "-wal").read_bytes(), before)
        self.steps()

    def test_authority_rerun_after_an_interrupted_convert_is_safe(self):
        from tools import authority_conversion
        wal_bytes = self.strand_authority()
        with mock.patch.object(authority_conversion, "convert_copy", side_effect=OSError("interrupted copy")):
            self.assertEqual(self.command("convert")[0], 2)
        self.steps()
        with closing(sqlite3.connect(self.authority_path)) as connection:
            self.assertEqual(connection.execute("SELECT rationale FROM work").fetchall(), [("only in the WAL",)])
        retired = json.loads(self.command("show")[1])
        self.assertEqual(retired["wal_checkpoints"][0]["wal_bytes_before"], wal_bytes)

    def test_interrupted_preparation_replays(self):
        from tools import authority_conversion
        real = authority_conversion.convert_copy
        def interrupted(*args, **kwargs):
            real(*args, **kwargs)
            raise OSError("interrupted copy")
        with mock.patch.object(authority_conversion, "convert_copy", side_effect=interrupted):
            self.assertEqual(self.command("convert")[0], 2)
        self.steps()

    def test_interrupted_atomic_cutover_replays(self):
        from tools import authority_conversion
        self.assertEqual(self.command("convert")[0], 0)
        self.assertEqual(self.command("verify")[0], 0)
        real = os.replace
        def interrupted(source, target):
            real(source, target)
            if str(target) == self.authority_path:
                raise OSError("interrupted after replace")
        with mock.patch.object(authority_conversion.os, "replace", side_effect=interrupted):
            self.assertEqual(self.command("cutover")[0], 2)
        self.assertEqual(self.command("cutover")[0], 0)
        self.assertEqual(Path(self.authority_names["retired"]).read_bytes(), self.original)

    def test_process_entrypoint_restarts_between_steps(self):
        import subprocess
        command = os.environ.get("BATON_TEST_AUTHORITY_COMMAND")
        prefix = [command] if command else [sys.executable, "-m", "tools.stack_command"]
        for step in ("convert", "convert", "verify", "verify", "cutover", "cutover", "show"):
            result = subprocess.run(prefix + ["admin", "authority-store", "--instance", self.places["instance"], step]
                                    + (["--settled-status", self.authority_status] if step == "convert" else []),
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('"from_version": 9', result.stdout)
        self.assertEqual(Path(self.authority_names["retired"]).read_bytes(), self.original)

    def test_changed_settled_status_refuses(self):
        self.assertEqual(self.command("convert")[0], 0)
        Path(self.authority_status).write_text("{}")
        self.assertEqual(self.command("verify")[0], 2)
        self.assertEqual(self.command("cutover")[0], 2)

    def test_unsettled_or_stale_status_refuses(self):
        status = json.loads(Path(self.authority_status).read_text())
        status["jobs"] = [{"stages": [{"stage_id": "active", "state": "running"}]}]
        Path(self.authority_status).write_text(json.dumps(status))
        # 084L2 (review r2 EDGE): a build without the Run-store converter refuses convert before reading the
        # settled status, naming the supported move instead of a status the owner could never make convertible.
        for observed_at in (status["observed_at"], "2000-01-01T00:00:00Z"):
            status["observed_at"] = observed_at
            Path(self.authority_status).write_text(json.dumps(status))
            result, output = self.command("convert")
            self.assertEqual(result, 2)
            self.assertIn("wrong converter for this build", output)
            self.assertIn("job load", output)


class RunLineageConversion(Fixture):
    """Frozen recovery-journal simulation; conversion/replay use real stores."""
    def build_store(self):
        with JobStore.open(self.store_path, authority_uuid=UUID, incarnation='fixture', clock=lambda: fixtures.NOW) as store:
            fixtures.admitted_submit(store, fixtures.submission(jobs=[fixtures.job(job) for job in ('job-a', 'job-b', 'unbound')]))
            binding = dict(job_id='job-a', work_id=fixtures.WORK_A, authority_uuid=UUID)
            store.transact('bind-a', 'template_job.project-bind', job_signature('template_job.project-bind', binding), lambda db: binding)
            recovery = dict(job_id='job-b', prior_job_id='job-a', work_id=fixtures.WORK_A,
                            exclusion={'attempt-fixture': {'ceased': True}}, state='admitted')
            store.transact('recover-b', 'publication.admitted', job_signature('publication.admitted', recovery), lambda db: recovery)

    def test_lineage_is_durable_and_original_receipts_replay_after_cutover(self):
        before = self.rows(self.store_path)
        for step in ('convert', 'verify', 'cutover'):
            self.run_step(step)
        after = self.rows(self.store_path)
        self.assertEqual(before['operations'], after['operations'])
        self.assertEqual(before['jobs'], after['jobs'])
        with JobStore.open(self.store_path, authority_uuid=UUID, incarnation='reader', clock=lambda: fixtures.NOW) as store:
            lineage = {row['job_id']: row for row in store.run_lineage()}
            self.assertEqual(lineage['job-b']['predecessor'], 'job-a')
            self.assertEqual(lineage['job-b']['work_id'], fixtures.WORK_A)
            self.assertEqual(lineage['unbound']['association'], 'unbound')
            for operation in ('bind-a', 'recover-b'):
                row = store.operation_record(operation)
                found, value = store.replay(operation, row['signature'], kind=row['kind'])
                self.assertTrue(found)
                self.assertEqual(value, json.loads(row['result']))

    def test_ambiguous_acting_evidence_holds_conversion(self):
        with closing(sqlite3.connect(self.store_path)) as db:
            value = json.loads(db.execute("SELECT result FROM operations WHERE operation_id='recover-b'").fetchone()[0])
            value['exclusion']['attempt-fixture']['ceased'] = False
            db.execute("UPDATE operations SET result=? WHERE operation_id='recover-b'", (json.dumps(value),))
            db.commit()
        os.utime(self.store_path, (0, 0))
        before = self.bytes(self.store_path)
        with self.assertRaisesRegex(ContractRefusal, 'acting ownership'):
            self.run_step('convert')
        self.assertEqual(self.bytes(self.store_path), before)
        self.assertFalse(Path(self.names['converted']).exists())
