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

09E (2026-12-22): RETIRED WITH SCHEMA 19. Job 084L (DESIGN SCH-1c, owner 2026-12-21) moved this build's Job store to
schema 20 with no converter from 19; the upgrade is `job export` / `job load` (DEP-3a), and DEP-3 keeps historical
converters as release records. This converter derives its target shape from this build's SCHEMA, so on this build
convert, verify and cutover (also of a record an earlier build verified) refuse at the format check (`_shapes`,
naming the move as exits). The cases that converted, verified or cut over a store, or refused past that check, pinned
the in-place 18 -> 19 behaviour and are removed. What remains is what this build still runs: the converter identity
read before the refusal, the refusal and its exits for each step, the Authority convert's refusal before any effect,
the lock-table readers, and the no-direct-read scan.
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
        # 09E: the identity is still read from the exact source; on this build (schema 20) convert then refuses at the
        # format check, records nothing and names the move.
        from tools import build_stamp
        expected = hashlib.sha256(Path(conversion.__file__).read_bytes()).hexdigest()
        with mock.patch.object(build_stamp, "stamped", side_effect=AssertionError("source must not read a stamp")):
            self.assertEqual(conversion._converter_sha256(), expected)
            self.assertWrongConverter()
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
            self.assertWrongConverter()
        self.assertSourceIntact()

    def assertWrongConverter(self):
        """09E: convert on this build refuses at the format check (`_shapes`): nothing recorded, the move named."""
        self.assertIn("wrong converter for this build", self.refused("convert"))
        self.assertFalse(Path(self.names["record"]).exists())
        self.assertFalse(Path(self.names["partial"]).exists())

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


class ASourceItCannotCarryIsRefusedUntouched(Fixture):

    def test_a_non_json_committed_result_is_refused_before_any_copy(self):
        before = Path(self.store_path).read_bytes()
        with self.assertRaisesRegex(sqlite3.OperationalError, "malformed JSON"):
            self.give_schema_18("INSERT INTO operations (operation_id, kind, signature, state, result, refusal, settled_at) VALUES ('foreign', 'sample', 'x', 'committed', 'not json', NULL, '2026-09-02T00:00:00.000Z')")
        self.assertFalse(Path(self.names["converted"]).exists())
        self.assertEqual(Path(self.store_path).read_bytes(), before)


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


    def test_a_major_minor_spelled_in_hex_matches_a_device_above_nine(self):
        # 259:2 (an NVMe partition) is printed 103:02 by the kernel.
        self.assertIn((259, 2), conversion._device_spellings("103:02"))
        self.assertIn((259, 2), conversion._device_spellings("259:2"))
        self.assertIn((0x10, 0x2a), conversion._device_spellings("10:2a"))


    def mountinfo(self, *mounts):
        """A simulated /proc/self/mountinfo of (mount point, "MAJ:MIN") rows."""
        place = self.root / "mountinfo"
        place.write_text("".join(str(20 + index) + " 1 " + device + " / " + point.replace("\\", "\\134").replace(" ", "\\040")
                                 + " rw,relatime shared:1 - btrfs /dev/sda2 rw\n" for index, (point, device) in enumerate(mounts)))
        self.enterContext(mock.patch.object(conversion, "MOUNTINFO", str(place)))
        return place


    def test_the_mount_is_the_longest_containing_mount_point_with_escapes_read(self):
        place = self.mountinfo(("/", "8:1"), ("/srv/a b", "0:40"), ("/srv/a b/c", "0:41"), ("/srv/a b/cd", "0:42"),
                               ("/srv/a b/c", "0:43"), ("/srv/a\\b", "0:44"))
        self.assertIn("/srv/a\\040b", place.read_text())
        self.assertEqual(conversion._mount_device("/srv/a b/c/store.sqlite3"), (0, 43))  # the last stacked mount
        self.assertEqual(conversion._mount_device("/srv/a b/cx/store.sqlite3"), (0, 40))
        self.assertEqual(conversion._mount_device("/srv/a\\b/store.sqlite3"), (0, 44))
        self.assertEqual(conversion._mount_device("/elsewhere/store.sqlite3"), (8, 1))


class TheConverterIsBoundToTheFormatsItWasWrittenFor(unittest.TestCase):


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


class AnEarlierBuildsVerifiedRecordIsNotCutOver(Fixture):
    """09E (review r1): a conversion record an earlier build left verified is refused at cutover on this build's
    format, before the store is touched, naming the move; so is verify."""

    def test_cutover_and_verify_refuse_at_the_format_check(self):
        Path(self.names["record"]).write_text(json.dumps({"state": "verified"}))
        for step in ("cutover", "verify"):
            with self.subTest(step=step):
                self.assertIn("wrong converter for this build", self.refused(step))
                self.assertSourceIntact()
        self.assertEqual(json.loads(Path(self.names["record"]).read_text()), {"state": "verified"})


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


    def test_wrong_instance_and_live_or_unknown_supervisor_refuse(self):
        # 09E (review r1): convert refuses at the Run store's format first on this build, so the supervisor, identity
        # and writer checks are proved on verify, which reaches them before reading any record.
        for owned in (stack.LIVE, stack.UNKNOWN):
            with self.subTest(owned=owned), mock.patch.object(stack, "ownership", return_value=owned):
                self.assertNotConverterRefusal(self.command("verify"))
        with closing(sqlite3.connect(self.authority_path, isolation_level=None)) as connection:
            connection.execute("UPDATE meta SET value=? WHERE key='authority_uuid'", ("b" * 32,))
        self.assertIn("Authority UUID differs from instance", self.assertNotConverterRefusal(self.command("verify")))

    def test_api_writer_refuses(self):
        connection = sqlite3.connect(self.authority_path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.assertNotConverterRefusal(self.command("verify"))
        finally:
            connection.close()
        self.assertEqual(Path(self.authority_path).read_bytes(), self.original)

    def assertNotConverterRefusal(self, answer):
        """A refusal (exit 2) by a check other than the format's, and not the missing record's: the step stopped there."""
        result, output = answer
        self.assertEqual(result, 2, output)
        self.assertNotIn("wrong converter for this build", output)
        self.assertNotIn("run admin authority-store convert first", output)
        return output

    def strand_authority(self):
        import time
        strand_in_wal(self, self.authority_path,
                      "UPDATE work SET rationale = 'only in the WAL' WHERE work_id = '0000000a-W99'",
                      at=time.time() - 30)
        self.assertNotEqual(main_file_only(self.authority_path, "SELECT rationale FROM work"), [("only in the WAL",)])
        return os.path.getsize(self.authority_path + "-wal")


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

