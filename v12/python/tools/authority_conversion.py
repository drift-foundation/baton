"""Installed, stopped-instance Authority 7 -> 9 conversion and retained cutover."""
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from baton_v12.authority import Authority
from baton_v12.job_manager import JobStore
from tools import admission_conversion, instance, job_store_conversion as preservation, stack

ConversionRefusal = preservation.ConversionRefusal


def names(source):
    return dict(store=source, partial=source + ".to-9.partial", converted=source + ".to-9",
                record=source + ".to-9.json", retired=source + ".schema-7")


def _require(condition, message):
    if not condition:
        raise ConversionRefusal(message)


def _files(path):
    _require(Path(path).is_file() and not Path(path).is_symlink(), "store must be a regular non-symlink file")
    for suffix in preservation.SUFFIXES:
        _require(not Path(path + suffix).is_symlink(), "symlink sidecar refused")
    for suffix in ("-wal", "-journal"):
        _require(not os.path.exists(path + suffix) or os.path.getsize(path + suffix) == 0,
                 "nonempty journal: stop cleanly with the original build first")
    return preservation._files(path)


@contextmanager
def _selected(place):
    document = instance.read(place)
    paths = names(instance.layout(document["destination"])["authority_store"])
    with stack.admission(Path(document["state"])):
        preservation._stopped(Path(document["state"]))
        _files(paths["store"])
        # Serialize against API writers as well as the stack. No schema/open
        # migration is run, and no transaction is committed to the original.
        connection = sqlite3.connect(Path(paths["store"]).as_uri() + "?mode=rw", uri=True, timeout=0)
        try:
            connection.execute("BEGIN IMMEDIATE")
            meta = dict(connection.execute("SELECT key,value FROM meta"))
            _require(meta.get("authority_uuid") == document["authority_uuid"], "Authority UUID differs from instance")
            yield document, paths
        finally:
            connection.close()


def _binding(document, paths):
    return dict(authority_uuid=document["authority_uuid"], destination=document["destination"],
                state=document["state"], store=paths["store"])


def _record(document, paths):
    record = preservation._load(paths["record"])
    _require(record is not None and record.get("schema") == "baton.v12.authority-conversion/1",
             "run authority-store convert first")
    _require(record["instance"] == _binding(document, paths), "conversion instance binding changed")
    preservation._recorded_status(record)
    return record


def _unchanged(paths, record):
    _require(_files(paths["store"]) == record["source_files"], "source changed since conversion")
    _require(preservation._access(paths["store"]) == record["access"], "source access changed")


def _target(path, record):
    _require(_files(path) == {"main": record["destination_sha256"]}, "converted bytes changed")
    _require(preservation._access(path) == record["access"], "converted access changed")


def _verify(source, target, authority_uuid):
    from baton_v12.authority import schema
    with closing(preservation._readonly(source)) as old, closing(preservation._readonly(target)) as new:
        old_rows, old_meta = preservation._contents(old)
        new_rows, new_meta = preservation._contents(new)
        _require(old_meta["schema_version"] == "7" and new_meta["schema_version"] == "9",
                 "expected Authority schema 7 to 9")
        _require(old_meta["store_kind"] == new_meta["store_kind"] == schema.STORE_KIND,
                 "wrong store kind")
        _require(old_meta["authority_uuid"] == new_meta["authority_uuid"] == authority_uuid,
                 "wrong Authority identity")
        _require({k: v for k, v in new_rows.items() if k != "admission_permits"} == old_rows,
                 "historical rows or rowids changed")
        _require(new.execute("SELECT count(*) FROM admission_permits").fetchone()[0] == 0,
                 "converted permits must start empty")
        model = sqlite3.connect(":memory:")
        model.row_factory = sqlite3.Row
        try:
            model.executescript(schema.SCHEMA)
            _require(JobStore._schema_shape(new) == JobStore._schema_shape(model), "wrong target shape")
        finally:
            model.close()
        _require(new.execute("PRAGMA integrity_check").fetchall()[0][0] == "ok", "integrity failure")
    with Authority.open_readonly(target, expected_authority_uuid=authority_uuid):
        pass


def convert(place, settled_status, *, stream):
    with _selected(place) as (document, paths):
        status, status_digest = preservation._settled(document, settled_status, paths)
        accepted_status = dict(path=str(settled_status), sha256=status_digest, observed_at=status["observed_at"])
        record = preservation._load(paths["record"])
        if record is not None:
            record = _record(document, paths)
            _require(record["state"] != "cut-over", "already cut over; use authority-store show")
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
                          access=preservation._access(paths["store"]), settled_status=accepted_status)
            preservation._publish(paths["record"], record)
        # Only a recorded interrupted preparation owns these disposable files.
        for key in ("partial", "converted"):
            for suffix in ("",) + preservation.SUFFIXES:
                path = paths[key] + suffix
                if os.path.lexists(path):
                    _require(not Path(path).is_symlink(), "symlink conversion file refused")
                    os.unlink(path)
        result = admission_conversion.convert(paths["store"], paths["partial"], kind="authority")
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
        _verify(paths["store"], paths["converted"], document["authority_uuid"])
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
            _verify(paths["store"], paths["converted"], document["authority_uuid"])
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
