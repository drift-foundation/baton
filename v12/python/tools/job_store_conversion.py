"""The one-time, forward-only conversion of a Job store from schema 18 to 19.

OWNER POLICY, 2026-12-03. Baton upgrades move forward. The serving engine
opens only the current store format, so format-specific knowledge of an older
store lives here, in a converter an operator runs once against a STOPPED and
SETTLED instance, and not in the runtime. There is no downgrade, reverse
conversion, dual writing or post-cutover restore: once the new engine accepts
writes, schema 19 is authoritative.

WHAT 18 -> 19 IS. One additive Run lineage table and the version stamp.
Original creation and recovery receipts supply lineage; original rows stay unchanged.
No row is transformed, so the conversion is a consistent SQLite copy (the
backup API copies pages, so every rowid -- and with it the journal order -- is
the source's) followed by the lineage table and the stamp, in one transaction, in a
SEPARATE file. The source is only ever read.

THREE STEPS, each rerunnable, each under the stack's admission lock and only
while the manager and publisher are stopped:

  convert   checks the source (kind, version 18, Authority, exact schema-18
            shape, integrity, JSON results) and the settled status document the
            OLD engine wrote, then writes `<store>.to-19.partial`, converts it,
            records `<store>.to-19.json` and only then renames the file to
            `<store>.to-19`.
  verify    the NEW engine opens the converted store read-only and proves its
            shape, rows (rowid included), operation receipts, the indexed
            newest-qualifying dependency lookups, and a status read equal to
            the old engine's settled document; the record is then marked
            verified.
  cutover   links the source to `<store>.schema-18`, moves its idle sidecars
            beside it, and atomically replaces `<store>` with the verified
            file; the record is appended to `job-store-conversions.jsonl`.

A partial or unverified file is never at the store's own path and cutover
refuses it. A stop at any point leaves either the untouched schema-18 store or
the verified schema-19 store at that path; rerunning the same step continues.
"""
import datetime
import errno
import hashlib
import json
import os
import re
import shlex
import sqlite3
import stat
from pathlib import Path
from urllib.parse import quote

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, job_archive, schema, work_dependencies
from baton_v12.job_manager.schema import STORE_KIND, check_authority
from tools import build_stamp, instance, runtime_upgrade, stack, stack_command

RECORD_SCHEMA = "baton.v12.job-store-conversion/1"
SOURCE_VERSION = 18
TARGET_VERSION = 19
# THE STEP, held here rather than read from a migration table the runtime no
# longer has. `_shapes` proves it is exactly the difference between the two
# formats this build knows.
STEP = schema.RUN_LINEAGE_SCHEMA
STEP_INDEX = "operations_by_kind_job"
ADMISSION_TABLE = "run_lineage"
SHAPE_DIGESTS = {18: 'e86bb9ed3c6028b79048228f48e27dba18ce4fb898629a7af0bdf2b894549229', 19: 'fc92c8d2b056ef1a12d48aca4e681fa26b9b24b5b7f22d2bbb3fa2c205735a60'}
HISTORY = "job-store-conversions.jsonl"
WAL_CHECKPOINTS = ".wal-checkpoints.jsonl"
SUFFIXES = ("-wal", "-shm", "-journal")
# The POSIX access ACL, where the file system keeps one. A default ACL is a
# directory's and a file has none; other attributes (an SELinux label, for
# one) are the file system's to assign and are not copied.
ACL_XATTR = "system.posix_acl_access"
CHUNK = 1 << 20


class ConversionRefusal(Exception):
    pass


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")


def names(job_store):
    store = str(job_store)
    return {"store": store, "partial": store + ".to-19.partial",
            "converted": store + ".to-19", "record": store + ".to-19.json",
            "status": store + ".to-19.status.json",
            "retired": store + ".schema-" + str(SOURCE_VERSION)}


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as reading:
        for block in iter(lambda: reading.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _converter_sha256():
    """Source and frozen runs name the same source bytes; never guess provenance."""
    if stack_command.frozen():
        stamp = build_stamp.stamped()
        digest = stamp.get("job_store_converter_sha256") if isinstance(stamp, dict) else None
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ConversionRefusal("this build has no valid converter source identity; rebuild the runtime. Nothing was changed.")
        return digest
    try:
        # Ignore any stale build stamp beside a mutable source checkout.
        return _sha256(__file__)
    except OSError as failure:
        raise ConversionRefusal("the converter source identity cannot be read; nothing was changed.") from failure


def _files(store):
    """The store file and its journal sidecars that hold bytes, by digest.

    Not `-shm`: it is SQLite's shared-memory index, rewritten by any reader,
    and holds no row. Not an EMPTY `-wal` or `-journal` either: it holds no
    frame, a WAL-mode store that stopped cleanly leaves one, cutover moves it
    aside with the source, and any later open of the source may create it
    again, so its presence is not a change to the store.
    """
    held = {"main": _sha256(store)}
    for suffix in ("-wal", "-journal"):
        if os.path.lexists(store + suffix) and os.path.getsize(store + suffix):
            held[suffix] = {"bytes": os.path.getsize(store + suffix),
                            "sha256": _sha256(store + suffix)}
    return held


# The kernel's lock table, read by the holder check. A seam for tests only:
# the shared test Fixture points it at a simulated table.
LOCKS = "/proc/locks"
# This process's mount table: the device a lock on a btrfs subvolume is
# recorded under. A seam for tests only, like LOCKS.
MOUNTINFO = "/proc/self/mountinfo"


class HoldersUnknown(Exception):
    """The store's holders cannot be determined; never read as "no holder"."""


def _comm(pid):
    try:
        return Path("/proc", pid, "comm").read_text().strip() or "unknown"
    except (OSError, ValueError):
        return "unknown"


def _device_spellings(field):
    """Every (major, minor) a /proc/locks MAJ:MIN spelling can mean.

    Linux prints major and minor in hex (`%02x:%02x`, so 259:2 reads `103:02`);
    a decimal spelling is accepted too. Matching either reading can only add a
    refusal, never hide a holder.
    """
    major, minor = field.split(":")
    found = set()
    for base in (16, 10):
        try:
            found.add((int(major, base), int(minor, base)))
        except ValueError:
            pass
    if not found:
        raise ValueError("unreadable device " + repr(field))
    return found


def _unescaped(field):
    """A mountinfo path: space, tab, newline and backslash are written as octal escapes."""
    return re.sub(r"\\([0-7]{3})", lambda escape: chr(int(escape.group(1), 8)), field)


def _mount_device(place):
    """The (major, minor) of the superblock under the mount holding `place`.

    /proc/locks records a lock under the superblock's device. On most file
    systems that is the file's st_dev; on a btrfs subvolume st_dev is the
    subvolume's anonymous device instead, so the mount table's own major:minor
    for the longest mount point containing the file (the last such mount when
    several are stacked there) is matched as well.
    """
    real = os.path.realpath(place)
    try:
        table = Path(MOUNTINFO).read_text()
    except (OSError, ValueError) as failure:
        raise HoldersUnknown(MOUNTINFO + " cannot be read (" + str(failure) + ")") from failure
    chosen = None
    for line in table.splitlines():
        if not line.strip():
            continue
        try:
            fields = line.split(" ")
            major, minor = (int(one) for one in fields[2].split(":"))
            point = _unescaped(fields[4])
        except (IndexError, ValueError) as failure:
            raise HoldersUnknown(MOUNTINFO + " has a line this converter cannot read (" + repr(line) + ": "
                                 + str(failure) + ")") from failure
        if real == point or real.startswith(point.rstrip("/") + "/"):
            if chosen is None or len(point) >= len(chosen[0]):
                chosen = (point, (major, minor))
    if chosen is None:
        raise HoldersUnknown(MOUNTINFO + " shows no mount holding " + real)
    return chosen[1]


def _holders(store):
    """OWNER RULING 2026-12-15 (Job 04V): who holds a lock on the store, from /proc/locks.

    The store is held when any process, of any uid and root included, holds or
    waits for a lock on the database, its `-wal` or its `-shm` (a SQLite WAL
    connection keeps a lock on `-shm` while it is open), matched by inode and
    by the file's st_dev or its mount's superblock device (`_mount_device`). No other process's descriptors are read. An unreadable or
    unparseable table raises HoldersUnknown: an unseen holder is never "none".
    Returns the holders as "pid N (comm)".
    """
    wanted = set()
    mounted = _mount_device(store)
    for suffix in ("",) + SUFFIXES:
        try:
            held = os.stat(store + suffix)
        except FileNotFoundError:
            continue
        except OSError as failure:
            raise HoldersUnknown(store + suffix + " cannot be examined (" + str(failure) + ")") from failure
        wanted.add((os.major(held.st_dev), os.minor(held.st_dev), held.st_ino))
        wanted.add(mounted + (held.st_ino,))
    try:
        table = Path(LOCKS).read_text()
    except (OSError, ValueError) as failure:
        raise HoldersUnknown(LOCKS + " cannot be read (" + str(failure) + ")") from failure
    found = []
    for line in table.splitlines():
        fields = [one for one in line.split() if one != "->"]
        if not fields:
            continue
        try:
            pid, (device, _, inode) = fields[4], fields[5].rpartition(":")
            devices, inode = _device_spellings(device), int(inode)
        except (IndexError, ValueError) as failure:
            raise HoldersUnknown(LOCKS + " has a line this converter cannot read (" + repr(line) + ": "
                                 + str(failure) + ")") from failure
        if any(major_minor + (inode,) in wanted for major_minor in devices):
            holder = ("pid " + pid + " (" + _comm(pid) + ")") if pid.isdigit() else ("an open-file-description lock with no pid (" + line.strip() + ")")
            if holder not in found:
                found.append(holder)
    return found


def _holding(store):
    try:
        found = _holders(store)
    except HoldersUnknown as unknown:
        return "of unknown holders: " + str(unknown)
    if found:
        return "open by " + ", ".join(found)
    return "not locked by any process in " + LOCKS


def fold_wal(store, *, retry="rerun the same convert command"):
    """02L D-ai: fold a stopped store's nonempty WAL into the store file, or refuse.

    Called only under the stopped-instance admission lock, after the proof that
    no supervisor is live. A WAL left by a reader that closed after the last
    writer (or by a writer that was killed) holds COMMITTED frames; SQLite's
    own TRUNCATE checkpoint copies every one into the store and empties the
    WAL. It must be complete -- not busy, every frame checkpointed, the WAL
    empty afterwards -- or nothing is claimed and the refusal names what holds
    the store. A hot rollback `-journal` is not folded and stays a refusal.

    The store's modification time is set to the newer of its own and the
    WAL's from before the fold: the content is the same committed state the
    settled status read, and the settled-status freshness check must keep
    meaning "no write after the read". Returns None when there was nothing to
    fold, otherwise the evidence the conversion record keeps.
    """
    wal = store + "-wal"
    if os.path.islink(wal):
        raise ConversionRefusal(wal + " is a symlink; refused. Nothing was changed.")
    if not os.path.exists(wal) or not os.path.getsize(wal):
        return None
    if os.path.exists(store + "-journal") and os.path.getsize(store + "-journal"):
        raise ConversionRefusal(
            store + "-journal is a nonempty rollback journal beside a WAL; "
            "refused for investigation. Nothing was changed.")
    try:
        found = _holders(store)
    except HoldersUnknown as unknown:
        # Job 04V: refused before any checkpoint, copy or write.
        raise ConversionRefusal(
            store + " has a nonempty WAL (" + str(os.path.getsize(wal)) + " bytes) "
            "and who holds it cannot be determined: " + str(unknown) + ". Folding it "
            "needs proof from the kernel lock table that no process, root's included, "
            "holds the store. Inside a container the host's holders are invisible; run on "
            "the host, where " + LOCKS + " and " + MOUNTINFO + " are readable, and rerun: "
            + retry + ". Nothing was changed.") from unknown
    if found:
        raise ConversionRefusal(
            store + " has a nonempty WAL (" + str(os.path.getsize(wal)) + " bytes) "
            "and is open by " + ", ".join(found) + "; stop it (a status reader, TUI, API writer, "
            "or a manager or publisher still running) and rerun" + ("" if retry.startswith("rerun") else ": " + retry) + ". Nothing was changed.")
    evidence = {"store": store, "wal_bytes_before": os.path.getsize(wal),
                "wal_sha256_before": _sha256(wal), "main_sha256_before": _sha256(store)}
    mtime = max(os.stat(store).st_mtime_ns, os.stat(wal).st_mtime_ns)
    answer = None
    try:
        connection = sqlite3.connect("file:" + quote(os.path.abspath(store), safe="/")
                                     + "?mode=rw", uri=True, isolation_level=None,
                                     timeout=0)
        try:
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if mode == "wal":
                answer = tuple(connection.execute(
                    "PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
        finally:
            connection.close()
    except sqlite3.Error as failure:
        raise ConversionRefusal(
            store + ": the WAL could not be checkpointed (" + str(failure)
            + "); the store is " + _holding(store) + ". Its committed data is "
            "still in " + wal + "; nothing was lost. Close the holder and rerun.")
    remaining = os.path.getsize(wal) if os.path.exists(wal) else 0
    if answer is None or answer[0] != 0 or answer[1] != answer[2] or remaining:
        raise ConversionRefusal(
            store + ": the WAL checkpoint was incomplete (journal mode "
            + repr(mode) + ", busy/log/checkpointed " + repr(answer) + ", "
            + str(remaining) + " WAL bytes remain); the store is "
            + _holding(store) + ". Its committed data is still in the store "
            "and " + wal + "; nothing was lost. Close the holder and rerun.")
    os.utime(store, ns=(os.stat(store).st_atime_ns, mtime))
    _fsync(store)
    _fsync_directory(store)
    evidence.update(checkpoint={"busy": answer[0], "log": answer[1],
                                "checkpointed": answer[2]},
                    main_sha256_after=_sha256(store), performed_at=_now())
    # DURABLE BEFORE ANY LATER STEP CAN BE INTERRUPTED: the conversion record
    # also carries it, but a stop before that record is written must not
    # erase the fact that the store file was rewritten by a checkpoint.
    with open(store + WAL_CHECKPOINTS, "a") as log:
        log.write(json.dumps(evidence, sort_keys=True) + "\n")
        log.flush()
        os.fsync(log.fileno())
    return evidence


def folded_into(store):
    """The logged checkpoint that produced the store file as it is now, if any.

    A rerun after an interrupted convert finds nothing left to fold; the
    record it writes still says the source it copied was made by a fold.
    """
    try:
        lines = Path(store + WAL_CHECKPOINTS).read_text().splitlines()
    except FileNotFoundError:
        return None
    current = _sha256(store)
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if type(entry) is dict and entry.get("main_sha256_after") == current:
            return entry
    return None


def _fsync_directory(place):
    descriptor = os.open(os.path.dirname(os.path.abspath(place)), os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _fsync(place):
    with open(place, "rb") as held:
        os.fsync(held.fileno())


def _readonly(path):
    uri = "file:" + quote(os.path.abspath(path), safe="/") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, isolation_level=None)
    connection.row_factory = sqlite3.Row
    return connection


def _access(path):
    """Who may open a store file: its permission bits, owner, group, and POSIX access ACL."""
    held = os.stat(path)
    acl = None
    if hasattr(os, "getxattr"):
        try:
            acl = os.getxattr(path, ACL_XATTR).hex()
        except OSError as failure:
            if failure.errno not in (errno.ENODATA, errno.ENOTSUP,
                                     errno.EOPNOTSUPP):
                raise
    return {"mode": stat.S_IMODE(held.st_mode) & 0o777, "uid": held.st_uid,
            "gid": held.st_gid, "acl": acl}


def _may_hand_over(access):
    """Only the store's owner, or root, can give a copy the owner the service runs as."""
    if os.geteuid() not in (0, access["uid"]):
        raise ConversionRefusal(
            "the store belongs to uid " + str(access["uid"]) + " and this "
            "converter runs as uid " + str(os.geteuid()) + "; a copy it made "
            "could not be handed to the store's owner. Run it as the store's "
            "owner (the instance's service identity). Nothing was changed.")


def _restricted(place, access):
    """Create the partial copy with the source's access, and never wider at any instant.

    It is created 0600 by this process (a umask can only narrow that), handed
    to the source's owner and group, then given the source's exact permission
    bits and access ACL. SQLite then opens the existing file, and gives its own
    journal the same mode and owner. The service identity that could open the
    source can open the copy; nobody else can.
    """
    _may_hand_over(access)
    descriptor = os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        held = os.fstat(descriptor)
        if (held.st_uid, held.st_gid) != (access["uid"], access["gid"]):
            try:
                os.fchown(descriptor, access["uid"], access["gid"])
            except PermissionError:
                raise ConversionRefusal(
                    "the store's group is gid " + str(access["gid"]) + " and "
                    "this converter cannot give its copy that group; run it as "
                    "the store's owner with that group available. Nothing was "
                    "changed.")
        os.fchmod(descriptor, access["mode"])
        if hasattr(os, "setxattr"):
            if access["acl"] is not None:
                os.setxattr(descriptor, ACL_XATTR, bytes.fromhex(access["acl"]))
            else:
                try:
                    # A directory's default ACL is inherited at creation; the
                    # source had none, so neither does its copy.
                    os.removexattr(descriptor, ACL_XATTR)
                except OSError as failure:
                    if failure.errno not in (errno.ENODATA, errno.ENOTSUP,
                                             errno.EOPNOTSUPP):
                        raise
        elif access["acl"] is not None:
            raise ConversionRefusal("the store carries an access ACL this "
                                    "platform cannot copy; nothing was changed.")
    except BaseException:
        os.close(descriptor)
        os.unlink(place)
        raise
    os.close(descriptor)
    if _access(place) != access:
        os.unlink(place)
        raise ConversionRefusal(
            "the copy could not be given the store's access ("
            + json.dumps(access, sort_keys=True) + "); nothing was changed.")


def _legacy_receipts(connection):
    from baton_v12.job_manager.reading import legacy_run_lineage
    return [tuple(row[key] for key in ('job_id', 'work_id', 'predecessor', 'receipt_operation', 'receipt'))
            for row in legacy_run_lineage(connection)]


def _legacy_roots(connection):
    connection.row_factory = sqlite3.Row
    connection.executemany("INSERT INTO run_lineage VALUES (?, ?, ?, ?, ?)", _legacy_receipts(connection))


def _verify_legacy_roots(connection):
    expected = _legacy_receipts(connection)
    actual = [tuple(row) for row in connection.execute("SELECT * FROM run_lineage ORDER BY job_id")]
    if expected != actual:
        raise ConversionRefusal("Run lineage differs from original binding and recovery receipts")


def _shapes(document=None):
    """Both formats' normalized shapes, derived from this build's SCHEMA. 084L2 (DEP-3a): under a later format the
    refusal carries the supported move as exits (`store.move_exits`): the release that installed the instance
    (DOCUMENT's, when known) exports its Jobs, this release is installed fresh and loads them."""
    if schema.SCHEMA_VERSION != TARGET_VERSION:
        from baton_v12 import exits
        from baton_v12.job_manager.store import move_exits
        from tools import job_export
        export = (instance.own_argv(instance.layout(document["destination"]), ["job", "export", "--output", "<jobs.json>"])
                  if document else None)
        raise exits.attach(ConversionRefusal(
            "this converter carries schema 18 to 19 and this build's Job store "
            "format is " + str(schema.SCHEMA_VERSION) + "; it is the wrong "
            "converter for this build, which converts no store in place. Move the "
            "instance's Jobs by export, fresh install and load. Nothing was changed."),
            move_exits(export, "export the instance's Jobs with the release that installed it (its own command)"
                       + ("" if document else "; no command can be printed without the instance"),
                       job_export.load_argv("<jobs.json>"), job_export.LOAD_FILL))
    beside = sqlite3.connect(":memory:")
    try:
        beside.row_factory = sqlite3.Row
        beside.executescript(schema.SCHEMA)
        whole = JobStore._schema_shape(beside)
    finally:
        beside.close()
    step = sqlite3.connect(":memory:")
    try:
        step.row_factory = sqlite3.Row
        step.execute(STEP)
        index = JobStore._schema_shape(step)[ADMISSION_TABLE]
    finally:
        step.close()
    if whole.get(ADMISSION_TABLE) != index:
        raise ConversionRefusal(
            "this build's schema-19 admission table " + ADMISSION_TABLE + " is not the "
            "converter's step; nothing was changed.")
    source = {name: shape for name, shape in whole.items() if name != ADMISSION_TABLE}
    shapes = {SOURCE_VERSION: source, TARGET_VERSION: whole}
    for version, shape in shapes.items():
        if _shape_digest(shape) != SHAPE_DIGESTS[version]:
            raise ConversionRefusal(
                "this build's schema-" + str(version) + " shape digests as "
                + _shape_digest(shape) + ", not the converter's pinned "
                + SHAPE_DIGESTS[version] + "; nothing was changed.")
    return shapes


def _shape_digest(shape):
    return hashlib.sha256(json.dumps(sorted(shape.items()), sort_keys=True)
                          .encode("utf-8")).hexdigest()


def _cell(value):
    if isinstance(value, bytes):
        return {"blob": value.hex()}
    if isinstance(value, float):
        return {"real": repr(value)}
    return value


def _contents(connection):
    """Every table's rows, rowid first, in rowid order, as count and digest.

    `meta` is digested without its `schema_version` row, which is the one row
    the conversion changes; the meta rows themselves are reported in full.
    """
    tables = {}
    for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
        digest = hashlib.sha256()
        count = 0
        cursor = connection.execute(
            'SELECT rowid, * FROM "' + name.replace('"', '""')
            + '" ORDER BY rowid')
        for row in cursor:
            values = [_cell(value) for value in tuple(row)]
            if name == "meta" and values[1] == "schema_version":
                continue
            digest.update(json.dumps(values, ensure_ascii=False).encode("utf-8"))
            digest.update(b"\n")
            count += 1
        tables[name] = {"rows": count, "sha256": digest.hexdigest()}
    meta = {row["key"]: row["value"] for row in connection.execute(
        "SELECT key, value FROM meta")}
    return tables, meta


def _foreign_keys(connection):
    return [list(row) for row in connection.execute("PRAGMA foreign_key_check")]


def _publish(place, document):
    instance.publish(place, document)
    _fsync_directory(place)


def _load(place):
    try:
        return json.loads(Path(place).read_text())
    except FileNotFoundError:
        return None


def _held(document):
    """The instance's Job store, Authority and state root, from its selector."""
    check_authority(document["authority_uuid"],
                    what="the instance's Authority binding")
    return names(document["job_store"]), document["authority_uuid"]


def _stopped(root):
    """Manager and publisher absent or provably gone; anything else refuses."""
    for name in stack.PROCESSES:
        held = stack.ownership(stack.read_record(root, name))
        if held in (stack.LIVE, stack.UNKNOWN):
            raise ConversionRefusal(
                "the " + name + " of this instance is " + held + "; a Job store "
                "is converted only under a stopped stack. Stop it with its own "
                "build first; nothing was changed.")


def _history(document):
    return Path(document["destination"]) / HISTORY


def _completed(document, conversion_id):
    try:
        lines = _history(document).read_text().splitlines()
    except FileNotFoundError:
        return None
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if type(record) is dict and record.get("conversion_id") == conversion_id:
            return record
    return None


def _cut_over(document, current):
    """The history record of the cutover that put `current` at the store's name."""
    try:
        lines = _history(document).read_text().splitlines()
    except FileNotFoundError:
        return None
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if type(record) is dict and record.get("state") == "cut-over" \
                and record.get("converted", {}).get("sha256") == current:
            return record
    return None


def _recorded_version(path):
    """The store's own meta answer, read without any engine: kind and version."""
    connection = _readonly(path)
    try:
        meta = {row["key"]: row["value"] for row in connection.execute(
            "SELECT key, value FROM meta")}
    finally:
        connection.close()
    return meta.get("store_kind"), meta.get("schema_version")


def _instant(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


# -- convert ------------------------------------------------------------------


def _settled(document, status_place, places):
    """The OLD engine's own status read, settled and taken after the last write."""
    try:
        raw = Path(status_place).read_bytes()
        status = json.loads(raw)
    except (OSError, ValueError) as failure:
        raise ConversionRefusal(
            str(status_place) + " is not a readable status document ("
            + type(failure).__name__ + "); write it with the running build: "
            "`baton-v12-stack status --instance <instance.json> --json --archive all`. "
            "Nothing was changed.")
    _complete(status, status_place)
    found = runtime_upgrade.unresolved(status)
    if found:
        raise ConversionRefusal(
            "not settled: " + "; ".join(found) + ". A store is converted only "
            "when nothing is, or may be, executing. Nothing was changed.")
    at = _instant(status["observed_at"])
    for place in [places["store"]] + [places["store"] + one for one in SUFFIXES
                                      if one != "-shm"]:
        if os.path.exists(place) and os.path.getsize(place) \
                and os.path.getmtime(place) > at + 0.001:
            raise ConversionRefusal(
                place + " changed after " + str(status_place) + " was observed "
                "(" + status["observed_at"] + "); read the status again with the stopped "
                "instance's own build and rerun. Nothing was changed.")
    # THE DIGEST OF THE BYTES JUST PARSED, not of a second read that another
    # writer could have replaced in between.
    return status, hashlib.sha256(raw).hexdigest()


def _complete(status, status_place):
    """THE WHOLE INSTANCE, NOT A VIEW OF IT.

    `status --json` filters by default (`--archive visible`) and can select one
    project; either would leave Jobs out of the comparison `verify` makes, so
    only the complete view is taken, at convert and again at verify.
    """
    if type(status) is not dict or "project_filter" in status \
            or status.get("archive_filter", "all") != "all":
        raise ConversionRefusal(
            str(status_place) + " is a filtered view of the instance; write the "
            "complete one with the stopped instance's own build: `baton-v12-stack "
            "status --instance <instance.json> --json --archive all`. Nothing was "
            "changed.")
    if type(status.get("observed_at")) is not str:
        raise ConversionRefusal(
            str(status_place) + " carries no observed_at; nothing was changed.")


def _recorded_status(record):
    """The settled status `convert` accepted: the same bytes, by digest, and the complete view."""
    accepted = record["settled_status"]
    place = accepted["path"]
    rerun = ("; record a fresh complete status read by the stopped instance's "
             "own build with `admin run-store convert --settled-status <status.json>`. "
             "A conversion whose source is unchanged is kept.")
    try:
        raw = Path(place).read_bytes()
    except OSError as failure:
        raise ConversionRefusal(place + " cannot be read ("
                                + type(failure).__name__ + ")" + rerun)
    if hashlib.sha256(raw).hexdigest() != accepted["sha256"]:
        raise ConversionRefusal(place + " is not the settled status `admin run-store "
                                "convert` accepted: its sha256 differs from the "
                                "record's" + rerun)
    status = json.loads(raw)
    _complete(status, place)
    if status["observed_at"] != accepted["observed_at"]:
        raise ConversionRefusal(place + " does not carry the observed_at the "
                                "record names" + rerun)
    return status


def _unverified(record):
    """The record with any earlier verification withdrawn: only `verify` may grant it again."""
    return {key: value for key, value in dict(record, state="converted").items()
            if key not in ("verified_at", "verification")}


def _source_checks(places, authority_uuid, shapes):
    store = places["store"]
    if not os.path.isfile(store):
        raise ConversionRefusal(store + " is not a Job store file; nothing was "
                                "changed.")
    for suffix in ("-wal", "-journal"):
        if os.path.exists(store + suffix) and os.path.getsize(store + suffix):
            raise ConversionRefusal(
                store + suffix + " holds " + str(os.path.getsize(store + suffix))
                + " bytes the store file does not, after convert folded the "
                "WAL: something wrote to the stopped store; find it with "
                "`fuser`, stop it, then rerun. Nothing was changed.")
    connection = _readonly(store)
    try:
        meta = {row["key"]: row["value"] for row in connection.execute(
            "SELECT key, value FROM meta")}
        if meta.get("store_kind") != STORE_KIND:
            raise ConversionRefusal(store + " is not a " + STORE_KIND
                                    + " store; nothing was changed.")
        if meta.get("schema_version") != str(SOURCE_VERSION):
            raise ConversionRefusal(
                store + " is schema " + str(meta.get("schema_version"))
                + ". This converter requires schema " + str(SOURCE_VERSION)
                + ". Use the documented forward conversion for your source "
                "version. Nothing was changed.")
        if meta.get("authority_uuid") != authority_uuid:
            raise ConversionRefusal(
                store + " belongs to Authority " + str(meta.get("authority_uuid"))
                + " and the instance names " + authority_uuid
                + "; nothing was changed.")
        found = JobStore._schema_shape(connection)
        if found != shapes[SOURCE_VERSION]:
            raise ConversionRefusal(
                store + " says it is schema 18 and its objects are not schema "
                "18's (" + ", ".join(sorted(
                    set(found) ^ set(shapes[SOURCE_VERSION])
                    | {name for name in set(found) & set(shapes[SOURCE_VERSION])
                       if found[name] != shapes[SOURCE_VERSION][name]}))
                + "); nothing was changed.")
        checked = [row[0] for row in connection.execute("PRAGMA integrity_check")]
        if checked != ["ok"]:
            raise ConversionRefusal(store + " fails SQLite's integrity check ("
                                    + "; ".join(checked[:5]) + "); nothing was "
                                    "changed.")
        # THE ONE THING THE STEP CAN FAIL ON: the index evaluates json_extract
        # over every committed result, and a non-JSON one would abort it.
        malformed = [row[0] for row in connection.execute(
            "SELECT operation_id FROM operations WHERE state = 'committed' "
            "AND result IS NOT NULL AND NOT json_valid(result) LIMIT 5")]
        if malformed:
            raise ConversionRefusal(
                store + " has committed results that are not JSON ("
                + ", ".join(malformed) + "); the schema-19 index cannot cover "
                "them. Nothing was changed.")
        tables, meta = _contents(connection)
        return {"tables": tables, "meta": meta,
                "foreign_key_check": _foreign_keys(connection)}
    finally:
        connection.close()


def _discard(*places):
    for place in places:
        for suffix in ("",) + SUFFIXES:
            if os.path.lexists(place + suffix):
                os.unlink(place + suffix)


def convert(place, settled_status, *, stream, now=_now, retry=None):
    converter_digest = _converter_sha256()
    document = instance.read(place)
    places, authority_uuid = _held(document)
    shapes = _shapes(document)
    with stack.admission(Path(document["state"])):
        _stopped(Path(document["state"]))
        record = _load(places["record"])
        if record is not None and record.get("state") == "verified" \
                and os.path.isfile(places["store"]) \
                and _sha256(places["store"]) == record["converted"]["sha256"]:
            print("cutover   in progress; finish it with `admin run-store cutover`",
                  file=stream)
            return 0
        if os.path.isfile(places["store"]) and record is None:
            done = _cut_over(document, _sha256(places["store"]))
            if done is not None:
                print("already cut over: " + places["store"] + " is schema 19; "
                      "there is nothing to convert", file=stream)
                return 0
        status, status_digest = _settled(document, settled_status, places)
        retry = retry or shlex.join(["baton-v12-stack", "admin", "run-store", "--instance", str(place), "convert", "--settled-status", str(settled_status)])
        folded = fold_wal(places["store"], retry=retry) or folded_into(places["store"])
        before = _files(places["store"])
        access = _access(places["store"])
        _may_hand_over(access)
        if record is not None and os.path.isfile(places["converted"]) \
                and record["source"]["files"] == before \
                and record["source"].get("access") == access \
                and _access(places["converted"]) == access \
                and _sha256(places["converted"]) == record["converted"]["sha256"]:
            accepted = {"path": str(settled_status), "sha256": status_digest,
                        "observed_at": status["observed_at"]}
            if record["settled_status"] == accepted:
                print("converted already " + places["converted"] + " ("
                      + record["state"] + "); next: `admin run-store "
                      + ("cutover" if record["state"] == "verified" else "verify")
                      + "`", file=stream)
                return 0
            # THE SOURCE IS UNCHANGED AND THE STATUS IS NEW: the copy is kept,
            # the new status is recorded, and any verification against the old
            # one is withdrawn in the same durable write.
            _publish(places["record"],
                     dict(_unverified(record), settled_status=accepted))
            print("converted already " + places["converted"] + "; recorded the "
                  "settled status " + str(settled_status) + " in place of "
                  + record["settled_status"]["path"] + ". Next: `admin run-store "
                  "verify`", file=stream)
            return 0
        # ANYTHING OLDER IS STALE: a previous attempt's partial or unverified
        # output names a source that is not the one here now.
        _discard(places["partial"], places["converted"])
        if os.path.lexists(places["record"]):
            os.unlink(places["record"])
        source = _source_checks(places, authority_uuid, shapes)
        _restricted(places["partial"], access)
        reading = _readonly(places["store"])
        try:
            written = sqlite3.connect(places["partial"], isolation_level=None)
            try:
                reading.backup(written)
                written.execute("PRAGMA journal_mode = DELETE")
                written.execute("BEGIN IMMEDIATE")
                try:
                    written.execute(STEP)
                    _legacy_roots(written)
                    stamped = written.execute(
                        "UPDATE meta SET value = ? WHERE key = 'schema_version' "
                        "AND value = ?", (str(TARGET_VERSION),
                                          str(SOURCE_VERSION))).rowcount
                    if stamped != 1:
                        raise ConversionRefusal("the copy's version stamp was "
                                                "not 18; nothing was changed.")
                    written.execute("COMMIT")
                except BaseException:
                    written.execute("ROLLBACK")
                    raise
            finally:
                written.close()
        finally:
            reading.close()
        _fsync(places["partial"])
        if _files(places["store"]) != before or _access(places["store"]) != access \
                or _access(places["partial"]) != access:
            raise ConversionRefusal(
                places["store"] + " or its copy changed while it was being copied; the "
                "partial copy at " + places["partial"] + " is not eligible for "
                "cutover. Rerun convert.")
        converted = _sha256(places["partial"])
        record = {"schema": RECORD_SCHEMA, "state": "converted",
                  "from_version": SOURCE_VERSION, "to_version": TARGET_VERSION,
                  "authority_uuid": authority_uuid,
                  "converter": {"module": "tools/job_store_conversion.py",
                                "sha256": converter_digest, "step": STEP,
                                "shapes": SHAPE_DIGESTS},
                  "settled_status": {"path": str(settled_status),
                                     "sha256": status_digest,
                                     "observed_at": status["observed_at"]},
                  "source": dict(source, path=places["store"], files=before,
                                 access=access),
                  "converted": {"path": places["converted"], "sha256": converted},
                  "converted_at": now()}
        if folded is not None:
            record["wal_checkpoint"] = folded
        record["conversion_id"] = "job-store-conversion:" + hashlib.sha256(
            json.dumps([before, converted, record["converted_at"]],
                       sort_keys=True).encode("utf-8")).hexdigest()
        _publish(places["record"], record)
        os.rename(places["partial"], places["converted"])
        _fsync_directory(places["converted"])
        print("converted " + places["store"] + " (schema 18) -> "
              + places["converted"] + " (schema 19), sha256 " + converted[:16]
              + "; the source is unchanged. Next: `admin run-store verify`",
              file=stream)
        return 0


# -- verify -------------------------------------------------------------------


def _replays(store):
    """Every journalled operation answers its first outcome, by the engine."""
    rows = store._connection.execute(
        "SELECT operation_id, kind, signature, state, result, refusal "
        "FROM operations ORDER BY rowid").fetchall()
    committed = refused = 0
    for row in rows:
        if row["state"] == "committed":
            found = store.replay(row["operation_id"], row["signature"],
                                 kind=row["kind"])
            expected = (True, None if row["result"] is None
                        else json.loads(row["result"]))
            if found != expected:
                raise ConversionRefusal(
                    "operation " + row["operation_id"] + " does not replay its "
                    "committed result from the converted store.")
            committed += 1
        else:
            try:
                store.replay(row["operation_id"], row["signature"],
                             kind=row["kind"])
            except ContractRefusal:
                refused += 1
                continue
            raise ConversionRefusal(
                "refused operation " + row["operation_id"] + " does not replay "
                "as its durable refusal from the converted store.")
    return {"committed": committed, "refused": refused}


def _dependency_lookups(store):
    """The indexed newest-qualifying lookup, for every Job and for a miss.

    The plan is taken of the statement production actually ran (traced), for
    a Job with observations and for one with none. Every answer is compared
    with a brute-force walk that uses no index at all, both for the newest
    row and for production's fallback to an older row that has a graph.
    """
    connection = store._connection
    miss = "00000000-0000-4000-8000-000000000000"
    jobs = [row[0] for row in connection.execute(
        "SELECT job_id FROM jobs ORDER BY rowid")]
    kinds = (work_dependencies.OBSERVE, work_dependencies.REQUEST,
             work_dependencies.REMOVE, work_dependencies.IMPORT)
    newest = {}
    for row in connection.execute(
            "SELECT kind, result FROM operations NOT INDEXED WHERE state = "
            "'committed' AND kind IN (?, ?, ?, ?) ORDER BY rowid DESC", kinds):
        value = json.loads(row["result"]) if row["result"] is not None else None
        job = value.get("job_id") if isinstance(value, dict) else None
        if job is not None:
            newest.setdefault((row["kind"], job), []).append(value)
    observed = [job for job in jobs if (work_dependencies.OBSERVE, job) in newest]
    unobserved = [job for job in jobs if job not in observed]
    plans = {}
    for label, job in (("hit", observed[0] if observed else None),
                       ("miss", unobserved[0] if unobserved else miss)):
        if job is None:
            continue
        statements = []
        connection.set_trace_callback(statements.append)
        try:
            work_dependencies.observation(store, job)
        finally:
            connection.set_trace_callback(None)
        plan = " | ".join(row[3] for row in connection.execute(
            "EXPLAIN QUERY PLAN " + statements[-1]))
        if STEP_INDEX not in plan or "TEMP B-TREE" in plan:
            raise ConversionRefusal(
                "the dependency lookup for a " + label + " does not use "
                + STEP_INDEX + " without a sort: " + plan)
        plans[label] = {"job_id": job, "statement": statements[-1],
                        "plan": plan}
    graphed = lambda value: isinstance(value, dict) and "graph" in value
    answers = 0
    for kind in kinds:
        for job in jobs + [miss]:
            expected = newest.get((kind, job), [])
            if work_dependencies._latest(store, kind, job) != (
                    expected[0] if expected else None):
                raise ConversionRefusal("the newest " + kind + " for Job " + job
                                        + " differs on the converted store.")
            qualifying = [value for value in expected if graphed(value)]
            if work_dependencies._latest(store, kind, job, graphed) != (
                    qualifying[0] if qualifying else None):
                raise ConversionRefusal("the newest qualifying " + kind
                                        + " for Job " + job + " differs on the "
                                        "converted store.")
            answers += 2
    fallbacks = sum(1 for job in jobs
                    if newest.get((work_dependencies.OBSERVE, job))
                    and not graphed(newest[(work_dependencies.OBSERVE, job)][0])
                    and any(graphed(one) for one in
                            newest[(work_dependencies.OBSERVE, job)]))
    return {"plans": plans, "jobs": len(jobs), "observed_jobs": len(observed),
            "unobserved_jobs": len(unobserved), "fallback_jobs": fallbacks,
            "answers_compared": answers}


def verify(place, *, stream, now=_now, reader=None):
    from tools import job_status

    reader = reader or job_status.read
    document = instance.read(place)
    places, authority_uuid = _held(document)
    shapes = _shapes(document)
    with stack.admission(Path(document["state"])):
        _stopped(Path(document["state"]))
        record = _load(places["record"])
        if record is None or not os.path.isfile(places["converted"]):
            raise ConversionRefusal(
                "there is no converted store to verify at " + places["converted"]
                + "; run `admin run-store convert` first. A partial copy is never "
                "verified.")
        # AN EARLIER PASS IS WITHDRAWN BEFORE ANYTHING IS CHECKED AGAIN, and
        # durably: a refusal below, or a stop anywhere in this run, leaves the
        # record unverified, so `show` names `verify` and `cutover` refuses
        # until a verification succeeds again.
        if record.get("state") != "converted":
            record = _unverified(record)
            _publish(places["record"], record)
        if _sha256(places["converted"]) != record["converted"]["sha256"]:
            raise ConversionRefusal(
                places["converted"] + " is not the file its record names; rerun "
                "`admin run-store convert`.")
        if _files(places["store"]) != record["source"]["files"]:
            raise ConversionRefusal(
                places["store"] + " changed after it was converted; rerun "
                "`admin run-store convert`.")
        if _access(places["converted"]) != record["source"]["access"] \
                or _access(places["store"]) != record["source"]["access"]:
            raise ConversionRefusal(
                "the access of " + places["store"] + " or of its converted copy "
                "is not the access recorded at conversion ("
                + json.dumps(record["source"]["access"], sort_keys=True)
                + "); rerun `admin run-store convert`.")
        settled = _recorded_status(record)
        clock = lambda: record["settled_status"]["observed_at"]
        # THE NEW ENGINE'S OWN READ-ONLY OPENER: exactly schema 19, this
        # product's kind, this instance's Authority.
        with JobStore.open_readonly(places["converted"],
                                    authority_uuid=authority_uuid,
                                    incarnation="job-store-conversion",
                                    clock=clock) as store:
            connection = store._connection
            if JobStore._schema_shape(connection) != shapes[TARGET_VERSION]:
                raise ConversionRefusal("the converted store's objects are not "
                                        "schema 19's.")
            checked = [row[0] for row in connection.execute(
                "PRAGMA integrity_check")]
            if checked != ["ok"]:
                raise ConversionRefusal("the converted store fails SQLite's "
                                        "integrity check: " + "; ".join(checked[:5]))
            tables, meta = _contents(connection)
            expected_meta = dict(record["source"]["meta"],
                                 schema_version=str(TARGET_VERSION))
            historical_tables = {key: value for key, value in tables.items() if key != ADMISSION_TABLE}
            if historical_tables != record["source"]["tables"] or meta != expected_meta:
                raise ConversionRefusal(
                    "the converted store's rows are not the source's: "
                    + ", ".join(sorted(name for name in set(tables)
                                       | set(record["source"]["tables"])
                                       if tables.get(name) != record["source"]
                                       ["tables"].get(name))))
            if _foreign_keys(connection) != record["source"]["foreign_key_check"]:
                raise ConversionRefusal("the converted store's foreign-key "
                                        "check differs from the source's.")
            _verify_legacy_roots(connection)
            replays = _replays(store)
            lookups = _dependency_lookups(store)
        settings = dict(instance.settings(document),
                        BATON_V12_JOB_STORE=places["converted"])
        status = reader(settings, clock=clock)
        if "archive_filter" in settled:
            status = job_archive.select(status, settled["archive_filter"])
        _publish(places["status"], status)
        if _comparable(status) != _comparable(settled):
            ours, theirs = _comparable(status), _comparable(settled)
            differing = sorted(key for key in set(ours) | set(theirs)
                               if ours.get(key) != theirs.get(key))
            raise ConversionRefusal(
                "the new engine's status read of the converted store differs "
                "from the settled status the old engine wrote, in "
                + ", ".join(differing) + " (" + places["status"] + "); the "
                "converted store is not eligible for cutover.")
        record = dict(record, state="verified", verified_at=now(),
                      verification={"tables": len(tables),
                                    "rows": sum(one["rows"] for one in
                                                tables.values()),
                                    "replays": replays, "lookups": lookups,
                                    "status": "equal",
                                    "status_sha256": _sha256(places["status"])})
        _publish(places["record"], record)
        print("verified  " + places["converted"] + ": schema 19, "
              + str(record["verification"]["rows"]) + " rows in "
              + str(len(tables)) + " tables with their rowids, "
              + str(replays["committed"] + replays["refused"]) + " receipts "
              "replayed, " + str(lookups["answers_compared"]) + " dependency "
              "lookups equal, status equal to the settled read. Next: "
              "`admin run-store cutover`", file=stream)
        return 0


def _comparable(status):
    """The status document without the one stamp that is not the stores' content.

    `work_read.observed_at` is the wall-clock instant the Works were read from
    the Authority store, a separate store this conversion neither reads nor
    writes; `status --json` takes it after the Job read, so no re-read at the
    settled instant reproduces it. The Works themselves are compared in full.
    """
    status = {key: value for key, value in status.items() if key != "admission_control"}
    work_read = status.get("work_read")
    if type(work_read) is not dict or "observed_at" not in work_read:
        return status
    return dict(status, work_read={key: value for key, value in work_read.items()
                                   if key != "observed_at"})


# -- cutover ------------------------------------------------------------------


def cutover(place, *, stream, now=_now):
    document = instance.read(place)
    places, _ = _held(document)
    # 09E (review r1): a record an earlier build verified is refused here too; on a later format the store is moved.
    _shapes(document)
    with stack.admission(Path(document["state"])):
        _stopped(Path(document["state"]))
        record = _load(places["record"])
        if record is None:
            current = _sha256(places["store"]) \
                if os.path.isfile(places["store"]) else None
            done = _cut_over(document, current)
            if done is not None:
                print("already cut over: " + places["store"] + " is the schema-19 "
                      "store converted at " + done["converted_at"], file=stream)
                return 0
            raise ConversionRefusal(
                "there is no conversion record at " + places["record"] + "; run "
                "`admin run-store convert` and `admin run-store verify` first.")
        if record.get("state") != "verified":
            raise ConversionRefusal(
                places["converted"] + " has not been verified; run "
                "`admin run-store verify`. Nothing was changed.")
        target = record["converted"]["sha256"]
        current = _sha256(places["store"]) if os.path.isfile(places["store"]) \
            else None
        if current != target:
            if _files(places["store"]) != record["source"]["files"]:
                raise ConversionRefusal(
                    places["store"] + " is neither the converted source nor the "
                    "verified result; rerun `admin run-store convert`. Nothing was "
                    "changed.")
            if not os.path.isfile(places["converted"]) \
                    or _sha256(places["converted"]) != target:
                raise ConversionRefusal(
                    places["converted"] + " is not the verified file; rerun "
                    "`admin run-store convert`. Nothing was changed.")
            if _access(places["store"]) != record["source"]["access"]:
                raise ConversionRefusal(
                    places["store"] + " access changed after conversion; "
                    "rerun `admin run-store convert`. Nothing was changed.")
            if _access(places["converted"]) != record["source"]["access"]:
                raise ConversionRefusal(
                    places["converted"] + " no longer has the store's access ("
                    + json.dumps(record["source"]["access"], sort_keys=True)
                    + "); rerun `admin run-store convert`. Nothing was changed.")
            # THE SOURCE IS KEPT, UNDER ITS RETIRED NAME, before anything moves:
            # a link, so the store's own name never stops naming a whole store.
            if os.path.lexists(places["retired"]):
                if not os.path.samefile(places["retired"], places["store"]):
                    raise ConversionRefusal(
                        places["retired"] + " is already there and is not this "
                        "source; it is left as it is and nothing was changed.")
            else:
                os.link(places["store"], places["retired"])
            # Idle sidecars belong to the source file; they must not be beside
            # the converted one when it takes the name.
            for suffix in SUFFIXES:
                if os.path.lexists(places["store"] + suffix):
                    os.replace(places["store"] + suffix,
                               places["retired"] + suffix)
            _fsync_directory(places["store"])
            os.replace(places["converted"], places["store"])
            _fsync_directory(places["store"])
        conversion_id = record["conversion_id"]
        if _completed(document, conversion_id) is None:
            journal = _history(document)
            torn = journal.exists() and journal.stat().st_size \
                and not journal.read_bytes().endswith(b"\n")
            with open(journal, "a") as appending:
                appending.write(("\n" if torn else "") + json.dumps(
                    dict(record, state="cut-over", cut_over_at=now(),
                         retired=places["retired"]), sort_keys=True) + "\n")
                appending.flush()
                os.fsync(appending.fileno())
        os.unlink(places["record"])
        print("cut over  " + places["store"] + " is schema 19 (sha256 "
              + target[:16] + "); the schema-18 file is kept as a record at "
              + places["retired"] + " and is not a restore path. Next: "
              "`instance upgrade-runtime`, then `instance start`.", file=stream)
        return 0


# -- show ---------------------------------------------------------------------


def show(place, *, stream):
    """Where an instance's conversion stands, and the one command that continues it."""
    document = instance.read(place)
    places, _ = _held(document)
    record = _load(places["record"])
    kind, version = (_recorded_version(places["store"])
                     if os.path.isfile(places["store"]) else (None, None))
    said = {"store": places["store"], "schema_version": version,
            "partial": os.path.lexists(places["partial"]),
            "converted": os.path.lexists(places["converted"]),
            "record": None if record is None else record.get("state"),
            "retired": os.path.lexists(places["retired"])}
    if record is not None:
        try:
            same = _sha256(record["settled_status"]["path"]) \
                == record["settled_status"]["sha256"]
        except OSError:
            same = False
        said["settled_status"] = "accepted" if same else "replaced or missing"
    if version == str(TARGET_VERSION) and record is None:
        said["next"] = "none: the store is schema 19"
    elif record is not None and record.get("state") == "verified":
        # Verification already compared the accepted bytes; what happens to
        # that file afterwards does not change the verified store.
        said["next"] = "admin run-store cutover"
    elif record is not None and said["settled_status"] != "accepted":
        said["next"] = "admin run-store convert --settled-status <status.json>"
    elif record is not None and said["converted"]:
        said["next"] = "admin run-store verify"
    else:
        said["next"] = "admin run-store convert --settled-status <status.json>"
    print(json.dumps(said, indent=2, sort_keys=True), file=stream)
    return 0
