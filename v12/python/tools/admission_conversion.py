"""Offline Authority 7 -> 9 copy; never an implicit opener or Job-store converter.

The installed caller must own a stopped instance. This produces and verifies a
separate file, preserving source access and every historical row/receipt.
Job stores use the installed convert/verify/cutover workflow instead.
"""
import json
import os
import sqlite3
from pathlib import Path


def convert(source, destination, *, kind):
    from baton_v12.authority import schema
    from baton_v12.job_manager import JobStore
    from tools import job_store_conversion as preservation
    if kind != "authority":
        raise ValueError("Run stores require `admin run-store --instance <instance.json>` convert, verify and cutover")
    source = Path(source).absolute()
    destination = Path(destination).absolute()
    if source.is_symlink() or not source.is_file() or destination.exists() or destination.is_symlink():
        raise ValueError("conversion needs a regular source and an absent destination")
    source_files = preservation._files(str(source))
    access = preservation._access(source)
    reading = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    reading.row_factory = sqlite3.Row
    model = sqlite3.connect(":memory:")
    model.row_factory = sqlite3.Row
    try:
        model.executescript(schema.SCHEMA_10)  # Job 015: the 7 -> 9 shapes predate schema 11
        # Keep the historical 7 -> 9 step usable on the S1 build. Run history
        # needs the separate 9 -> 10 converter and its retained Run-store proof.
        target_shape = {key: value for key, value in JobStore._schema_shape(model).items()
                        if key not in ("work_run_history", "work_run_state")}
        added = {"admission_permits"}
        source_shape = {key: value for key, value in target_shape.items() if key not in added}
        meta = dict(reading.execute("SELECT key,value FROM meta"))
        if schema.SCHEMA_VERSION not in (9, 10, 11, 12) or meta.get("store_kind") != schema.STORE_KIND or meta.get("schema_version") != "7":
            raise ValueError("conversion requires Authority format 7 and a format-9, -10, -11 or -12 build")
        if JobStore._schema_shape(reading) != source_shape or reading.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("source Authority has an unsupported shape or failed integrity")
        original, _ = preservation._contents(reading)
        preservation._restricted(destination, access)
        written = sqlite3.connect(destination, isolation_level=None)
        written.row_factory = sqlite3.Row
        try:
            reading.backup(written)
            written.execute("BEGIN IMMEDIATE")
            try:
                for statement in schema.SCHEMA_10.split('CREATE TABLE IF NOT EXISTS meta')[0].split(';'):
                    if statement.strip():
                        written.execute(statement)
                written.execute("UPDATE meta SET value='9' WHERE key='schema_version'")
                written.execute("COMMIT")
            except BaseException:
                written.execute("ROLLBACK")
                raise
            carried, _ = preservation._contents(written)
            if ({key: value for key, value in carried.items() if key not in added} != original
                    or JobStore._schema_shape(written) != target_shape
                    or written.execute("PRAGMA integrity_check").fetchone()[0] != "ok"):
                raise ValueError("converted Authority failed row, receipt or shape verification")
        finally:
            written.close()
        if preservation._files(str(source)) != source_files or preservation._access(source) != access or preservation._access(destination) != access:
            raise ValueError("source or access changed during conversion; output is not eligible")
        preservation._fsync(destination)
        preservation._fsync_directory(destination)
    finally:
        reading.close()
        model.close()
    return dict(kind=kind, from_version=7, to_version=9, source=str(source), destination=str(destination),
                source_files=source_files, destination_sha256=preservation._sha256(destination), access=access,
                verification="every historical row and rowid retained; format-9 shape and integrity verified")


def main(argv=None):
    import argparse
    from tools import instance, stack, job_store_conversion
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--destination", required=True)
    args = parser.parse_args(argv)
    selected = instance.read(args.instance)
    instance.verify(selected)
    with stack.admission(Path(selected["state"])):
        job_store_conversion._stopped(Path(selected["state"]))
        result = convert(instance.layout(selected["destination"])["authority_store"], args.destination, kind="authority")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
