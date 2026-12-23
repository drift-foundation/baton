"""Installed, stopped-instance Authority 9 -> 10 conversion and retained cutover."""
import json
import os
import shlex
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from baton_v12.authority import Authority
from baton_v12.job_manager import JobStore
from tools import instance, job_store_conversion as preservation, stack

ConversionRefusal = preservation.ConversionRefusal


def names(source):
    return dict(store=source, partial=source + ".to-10.partial", converted=source + ".to-10",
                record=source + ".to-10.json", retired=source + ".schema-9")


def _require(condition, message):
    if not condition:
        raise ConversionRefusal(message)


def _files(path):
    _require(Path(path).is_file() and not Path(path).is_symlink(), "store must be a regular non-symlink file")
    for suffix in preservation.SUFFIXES:
        _require(not Path(path + suffix).is_symlink(), "symlink sidecar refused")
    for suffix in ("-wal", "-journal"):
        _require(not os.path.exists(path + suffix) or os.path.getsize(path + suffix) == 0,
                 path + ": nonempty journal; `admin authority-store convert` folds a WAL left by a "
                 "clean stop, a rollback journal is refused for investigation")
    return preservation._files(path)


@contextmanager
def _selected(place, settled_status=None, retry=None):
    document = instance.read(place)
    if settled_status is not None:
        # 084L2 (review r2 EDGE): convert on a build without the Run-store converter refuses BEFORE any lock, WAL fold
        # or record, so its "Nothing was changed" holds.
        preservation._shapes(document)
    paths = names(instance.layout(document["destination"])["authority_store"])
    with stack.admission(Path(document["state"])):
        preservation._stopped(Path(document["state"]))
        settled = folded = None
        if settled_status is not None:
            # 02L D-ai: convert, and only convert, folds a WAL a clean stop
            # left behind -- in the Authority store and in the Run store it
            # reads -- under this lock and after the proof above. The settled
            # read is checked first, so a stale one refuses untouched.
            settled = preservation._settled(document, settled_status, paths)
            retry = retry or shlex.join(["baton-v12-stack", "admin", "authority-store", "--instance", str(place), "convert", "--settled-status", str(settled_status)])
            folded = [one for one in (preservation.fold_wal(place, retry=retry) or preservation.folded_into(place)
                                      for place in (paths["store"], document["job_store"])) if one]
        _files(paths["store"])
        # 05E: POSIX locks are per process, and a plain open+close of a file here
        # releases every lock THIS process holds on it. In WAL mode this connection
        # keeps its write lock in `-shm` (no step opens `-shm`, so it holds) and a
        # SHARED lock on the MAIN file; the steps' plain checksum reads of the main
        # file drop that shared lock, and another process's close could then take
        # EXCLUSIVE, see itself as last, checkpoint and delete the WAL. That is
        # bounded: this runs under the stopped-instance admission lock with the
        # holder check made first (no other process has the store open), and
        # long-lived processes never read store bytes directly (guarded by
        # test_job_store_conversion.NoLongLivedPathReadsAStoreFileDirectly).
        # Serialize against API writers as well as the stack. No schema/open
        # migration is run, and no transaction is committed to the original.
        connection = sqlite3.connect(Path(paths["store"]).as_uri() + "?mode=rw", uri=True, timeout=0)
        try:
            connection.execute("BEGIN IMMEDIATE")
            meta = dict(connection.execute("SELECT key,value FROM meta"))
            _require(meta.get("authority_uuid") == document["authority_uuid"], "Authority UUID differs from instance")
            if settled_status is None:
                yield document, paths
            else:
                yield document, paths, settled, folded
        finally:
            connection.close()


def _binding(document, paths):
    return dict(authority_uuid=document["authority_uuid"], destination=document["destination"],
                state=document["state"], store=paths["store"])


def _record(document, paths):
    record = preservation._load(paths["record"])
    _require(record is not None and record.get("schema") == "baton.v12.authority-conversion/1",
             "run admin authority-store convert first")
    _require(record["instance"] == _binding(document, paths), "conversion instance binding changed")
    preservation._recorded_status(record)
    return record


def _unchanged(paths, record):
    if 'run_store' in record:
        _require(_files(record['run_store']['path']) == record['run_store']['files'], 'Run store changed since Authority conversion')
    _require(_files(paths["store"]) == record["source_files"], "source changed since conversion")
    _require(preservation._access(paths["store"]) == record["access"], "source access changed")


def _target(path, record):
    _require(_files(path) == {"main": record["destination_sha256"]}, "converted bytes changed")
    _require(preservation._access(path) == record["access"], "converted access changed")


def _verify(source, target, authority_uuid, *, job_store):
    from baton_v12.authority import schema, run_selection
    from baton_v12.job_manager.reading import legacy_run_lineage
    with closing(preservation._readonly(job_store)) as jobs:
        lineage = legacy_run_lineage(jobs)
        operations = [dict(row) for row in jobs.execute('SELECT * FROM operations')]
    with closing(preservation._readonly(source)) as old, closing(preservation._readonly(target)) as new:
        old_rows, old_meta = preservation._contents(old)
        new_rows, new_meta = preservation._contents(new)
        _require(old_meta["schema_version"] == "9" and new_meta["schema_version"] == "10",
                 "expected Authority schema 9 to 10")
        _require(old_meta["store_kind"] == new_meta["store_kind"] == schema.STORE_KIND,
                 "wrong store kind")
        _require(old_meta["authority_uuid"] == new_meta["authority_uuid"] == authority_uuid,
                 "wrong Authority identity")
        _require({k: v for k, v in new_rows.items() if k not in ("work_run_history", "work_run_state")} == old_rows,
                 "historical rows or rowids changed")
        model = sqlite3.connect(":memory:")
        model.row_factory = sqlite3.Row
        try:
            model.executescript(schema.SCHEMA_10)
            _require(JobStore._schema_shape(new) == JobStore._schema_shape(model), "wrong target shape")
            old.backup(model)
            model.executescript(schema.RUN_HISTORY_SCHEMA)
            run_selection.import_history(model, lineage, operations)
            for table in ('work_run_history', 'work_run_state'):
                _require([tuple(row) for row in model.execute('SELECT * FROM ' + table + ' ORDER BY rowid')] ==
                         [tuple(row) for row in new.execute('SELECT * FROM ' + table + ' ORDER BY rowid')],
                         'Run history differs from original owner receipts')
            _require(new.execute('PRAGMA foreign_key_check').fetchall() == [], 'foreign key failure')
        finally:
            model.close()
        _require(new.execute("PRAGMA integrity_check").fetchall()[0][0] == "ok", "integrity failure")
    with Authority.open_readonly(target, expected_authority_uuid=authority_uuid):
        pass


def convert(place, settled_status, *, stream, retry=None):
    with _selected(place, settled_status, retry) as (document, paths, (status, status_digest), folded):
        accepted_status = dict(path=str(settled_status), sha256=status_digest, observed_at=status["observed_at"])
        record = preservation._load(paths["record"])
        if record is not None:
            record = _record(document, paths)
            _require(record["state"] != "cut-over", "already cut over; use admin authority-store show")
            _unchanged(paths, record)
            _require(record["settled_status"] == accepted_status, "settled status changed")
            if record["state"] != "preparing":
                _target(paths["converted"], record)
                print(json.dumps(record, sort_keys=True), file=stream)
                return 0
        else:
            _require(not any(os.path.lexists(paths[key]) for key in ("partial", "converted", "retired")),
                     "unrecorded conversion files exist; preserve and investigate")
            record = dict(schema="baton.v12.authority-conversion/1", state="preparing",
                          instance=_binding(document, paths), source_files=_files(paths["store"]),
                          access=preservation._access(paths["store"]), settled_status=accepted_status,
                          run_store=dict(path=document['job_store'], files=_files(document['job_store'])))
            if folded:
                record["wal_checkpoints"] = folded
            preservation._publish(paths["record"], record)
        # Only a recorded interrupted preparation owns these disposable files.
        for key in ("partial", "converted"):
            for suffix in ("",) + preservation.SUFFIXES:
                path = paths[key] + suffix
                if os.path.lexists(path):
                    _require(not Path(path).is_symlink(), "symlink conversion file refused")
                    os.unlink(path)
        result = convert_copy(paths["store"], paths["partial"], job_store=document["job_store"], document=document)
        _unchanged(paths, record)
        os.replace(paths["partial"], paths["converted"])
        preservation._fsync_directory(paths["store"])
        record.update(result, state="converted")
        record["destination"] = paths["converted"]
        preservation._publish(paths["record"], record)
        print(json.dumps(record, sort_keys=True), file=stream)
    return 0


def verify(place, *, stream):
    with _selected(place) as (document, paths):
        record = _record(document, paths)
        _require(record["state"] in ("converted", "verified"), "convert before verify")
        _unchanged(paths, record)
        _target(paths["converted"], record)
        _verify(paths["store"], paths["converted"], document["authority_uuid"], job_store=record["run_store"]["path"])
        record["state"] = "verified"
        preservation._publish(paths["record"], record)
        print(json.dumps(record, sort_keys=True), file=stream)
    return 0


def cutover(place, *, stream):
    with _selected(place) as (document, paths):
        record = _record(document, paths)
        _require(record["state"] in ("verified", "cut-over"), "verify before cutover")
        if preservation._sha256(paths["store"]) != record["destination_sha256"]:
            _require(record["state"] == "verified", "cut-over store changed")
            _unchanged(paths, record)
            _target(paths["converted"], record)
            _verify(paths["store"], paths["converted"], document["authority_uuid"], job_store=record["run_store"]["path"])
            if os.path.lexists(paths["retired"]):
                _require(not Path(paths["retired"]).is_symlink() and
                         os.path.samefile(paths["store"], paths["retired"]), "retained source differs")
            else:
                os.link(paths["store"], paths["retired"])
            for suffix in preservation.SUFFIXES:
                if os.path.lexists(paths["store"] + suffix):
                    os.replace(paths["store"] + suffix, paths["retired"] + suffix)
            preservation._fsync_directory(paths["store"])
            os.replace(paths["converted"], paths["store"])
            preservation._fsync_directory(paths["store"])
        _target(paths["store"], record)
        _require(_files(paths["retired"]) == record["source_files"], "retained original changed")
        record["state"] = "cut-over"
        preservation._publish(paths["record"], record)
        print(json.dumps(record, sort_keys=True), file=stream)
    return 0


def show(place, *, stream):
    document = instance.read(place)
    paths = names(instance.layout(document["destination"])["authority_store"])
    print(json.dumps(_record(document, paths), sort_keys=True), file=stream)
    return 0


def convert_copy(source, destination, *, job_store, document=None):
    """Explicit offline copy; the installed caller supplies stopped ownership. DOCUMENT, the instance's selector
    document when known, lets a refusal name that instance's own commands (084L2)."""
    from baton_v12.authority import schema, run_selection
    from baton_v12.job_manager import reading, schema as job_schema
    source, destination = str(Path(source).absolute()), str(Path(destination).absolute())
    before, access = _files(source), preservation._access(source)
    _require(not os.path.lexists(destination), 'conversion destination already exists')
    with closing(preservation._readonly(job_store)) as jobs:
        meta = dict(jobs.execute('SELECT key,value FROM meta'))
        _require(meta.get('store_kind') == job_schema.STORE_KIND and meta.get('schema_version') == '18',
                 'Authority history conversion requires the retained schema-18 Run store; convert Authority first')
        _require(JobStore._schema_shape(jobs) == preservation._shapes(document)[18], 'unsupported Run source shape')
        lineage = reading.legacy_run_lineage(jobs)
        operations = [dict(row) for row in jobs.execute('SELECT * FROM operations')]
        run_authority = meta['authority_uuid']
    with closing(preservation._readonly(source)) as old, closing(sqlite3.connect(':memory:')) as model:
        model.row_factory = sqlite3.Row
        model.executescript(schema.SCHEMA_10)
        shape = JobStore._schema_shape(model)
        meta = dict(old.execute('SELECT key,value FROM meta'))
        _require(meta.get('schema_version') == '9' and meta.get('store_kind') == schema.STORE_KIND,
                 'conversion requires Authority schema 9')
        _require(meta.get('authority_uuid') == run_authority, 'Run store belongs to another Authority')
        _require(JobStore._schema_shape(old) == {key: value for key, value in shape.items() if key not in ('work_run_history', 'work_run_state')},
                 'unsupported Authority source shape')
        preservation._restricted(destination, access)
        with closing(sqlite3.connect(destination, isolation_level=None)) as new:
            new.row_factory = sqlite3.Row
            old.backup(new)
            new.execute('BEGIN IMMEDIATE')
            try:
                for statement in schema.RUN_HISTORY_SCHEMA.split(';'):
                    if statement.strip():
                        new.execute(statement)
                run_selection.import_history(new, lineage, operations)
                new.execute("UPDATE meta SET value='10' WHERE key='schema_version'")
                new.execute('COMMIT')
            except BaseException:
                new.execute('ROLLBACK')
                raise
    _verify(source, destination, run_authority, job_store=job_store)
    _require(_files(source) == before and preservation._access(source) == access, 'Authority source changed during conversion')
    _require(preservation._access(destination) == access, 'converted access differs')
    preservation._fsync(destination)
    preservation._fsync_directory(destination)
    return dict(kind='authority', from_version=9, to_version=10, destination_sha256=preservation._sha256(destination))
