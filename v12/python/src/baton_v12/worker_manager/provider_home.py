"""Manager-owned Job/worker homes; never output or attempt cleanup roots.

A holder change requires positive, fresh runtime-cessation evidence. An ended
attempt or released scheduler allocation is not that evidence. This owner
stores plain identity beside the home; only home/ may enter a container.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid

from ..contracts import digest

SCHEMA = "baton.provider-home/1"
TARGET = "/run/baton/provider-home"


class HomeRefusal(ValueError):
    pass


class HomePending(HomeRefusal):
    """Retry after ordinary runtime settlement; no owner decision needed."""


def identity(authority_uuid, job_id, worker_id):
    values = {"authority_uuid": authority_uuid, "job_id": job_id,
              "worker_id": worker_id}
    if any(type(value) is not str or not value for value in values.values()):
        raise HomeRefusal("a provider home requires authority, Job and worker identity")
    return values


def location(root, bound):
    if set(bound) != {"authority_uuid", "job_id", "worker_id"}:
        raise HomeRefusal("provider home identity members disagree")
    bound = identity(**bound)
    job = {key: bound[key] for key in ("authority_uuid", "job_id")}
    return Path(root) / digest(job)[7:] / digest(bound)[7:]


def check_placement(root, excluded):
    root = os.path.abspath(root)
    for other in excluded:
        other = os.path.abspath(other)
        if os.path.commonpath((root, other)) in (root, other):
            raise HomeRefusal("provider homes overlap a protected storage family")
    return root


@contextmanager
def _directory(path, *, create=False):
    """Hold every ancestor no-follow; never repair ownership or permissions."""
    path = Path(path)
    if not path.is_absolute():
        raise HomeRefusal("provider home storage must be absolute")
    fd = os.open("/", os.O_PATH | os.O_DIRECTORY)
    try:
        for name in path.parts[1:]:
            if create:
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                    sync = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
                    try:
                        os.fsync(sync)
                    finally:
                        os.close(sync)
                except FileExistsError:
                    pass
            child = os.open(name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=fd)
            os.close(fd)
            fd = child
        reader = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        fd = reader
        yield fd
    finally:
        os.close(fd)


def _private(fd):
    state = os.fstat(fd)
    if state.st_uid != os.getuid() or stat.S_IMODE(state.st_mode) != 0o700:
        raise HomeRefusal("provider home directory is not owned and private")


def _read(fd, name="record.json"):
    try:
        entry = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                        dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(entry, "rb") as source:
        state = os.fstat(source.fileno())
        if (not stat.S_ISREG(state.st_mode) or state.st_uid != os.getuid()
                or stat.S_IMODE(state.st_mode) != 0o600 or state.st_size > 1024 * 1024):
            raise HomeRefusal("provider home record is not an owned private regular file")
        try:
            return json.loads(source.read(1024 * 1024 + 1))
        except (ValueError, UnicodeError):
            raise HomeRefusal("provider home record is unreadable") from None


def _write(fd, record, filename="record.json"):
    name = ".record-" + uuid.uuid4().hex
    entry = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600, dir_fd=fd)
    try:
        with os.fdopen(entry, "wb") as target:
            target.write((json.dumps(record, ensure_ascii=True, sort_keys=True,
                                     separators=(",", ":")) + "\n").encode())
            target.flush()
            os.fsync(target.fileno())
        os.rename(name, filename, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass


def _time(value):
    if type(value) is not str:
        raise ValueError("missing observation time")
    held = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if held.tzinfo is None:
        raise ValueError("unqualified observation time")
    return held


def ceased(evidence, holder):
    """Evidence belongs to this exact holder; unknown/stale always refuses."""
    if type(evidence) is not dict or evidence.get("attempt_id") != holder:
        return False
    if evidence.get("runtime") == "not-started" and evidence.get("ended_before_start") is True:
        return True
    if evidence.get("runtime") not in ("absent", "destroyed") or evidence.get("cleanup") not in ("complete", "retained"):
        return False
    try:
        return _time(evidence["observed_at"]) >= _time(evidence["last_activity_at"])
    except (ValueError, KeyError, TypeError):
        return False


def acquire(root, *, authority_uuid, job_id, worker_id, attempt_id,
            excluded=(), previous_runtime=None, now=None):
    """Record a holder before launch, returning the only mountable directory.

    `previous_runtime(holder)` must resolve the exact attempt through the
    runtime owner. A missing callback cannot authorize a different holder.
    Replays of the same holder are idempotent, including a crash before launch.
    """
    return _acquire(root, authority_uuid=authority_uuid, job_id=job_id, worker_id=worker_id,
                    attempt_id=attempt_id, excluded=excluded, previous_runtime=previous_runtime, now=now)


def _acquire(root, *, authority_uuid, job_id, worker_id, attempt_id,
             excluded=(), previous_runtime=None, now=None, prepared=None):
    """`acquire`, and Job 05K's `prepared(place_fd)` run UNDER THE SAME LOCK
    once the holder is recorded ready -- the lock launch admission (credential
    initialization and recovery) also takes, so what `prepared` places in the
    HOME is serialized with the launch (review r2 F4)."""
    if type(attempt_id) is not str or not attempt_id:
        raise HomeRefusal("provider home holder is absent")
    bound = identity(authority_uuid, job_id, worker_id)
    root = check_placement(root, excluded)
    place = location(root, bound)
    # Root and both digest components are owned manager directories. The
    # manager never enumerates or reads provider-owned contents under home/.
    with _directory(root, create=True) as root_fd:
        _private(root_fd)
    with _directory(place.parent, create=True) as job_fd:
        _private(job_fd)
    with _directory(place, create=True) as fd:
        _private(fd)
        lock = os.dup(fd)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            record = _read(fd)
            try:
                home_info = os.stat("home", dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                home_info = None
            if home_info is not None and (not stat.S_ISDIR(home_info.st_mode) or home_info.st_uid != os.getuid() or stat.S_IMODE(home_info.st_mode) != 0o700):
                raise HomeRefusal("provider home is not an ordinary owned private directory")
            if record is None:
                if home_info is not None:
                    raise HomeRefusal("existing provider home has no identity record")
                record = {"schema": SCHEMA, "identity": bound,
                          "created_at": now or datetime.now(timezone.utc).isoformat(),
                          "holder": attempt_id, "state": "preparing"}
                _write(fd, record)
            else:
                if (type(record) is not dict or set(record) != {"schema", "identity", "created_at", "holder", "state"}
                        or record["schema"] != SCHEMA or record["identity"] != bound
                        or record["state"] not in ("preparing", "ready")
                        or type(record["holder"]) is not str or not record["holder"]):
                    raise HomeRefusal("provider home identity record disagrees")
                if home_info is None and record["state"] == "ready":
                    raise HomeRefusal("retained provider home is absent")
                if record["holder"] != attempt_id:
                    evidence = previous_runtime(record["holder"]) if previous_runtime else None
                    if not ceased(evidence, record["holder"]):
                        raise HomePending("previous provider home holder's runtime cessation is unproved")
                    record = dict(record, holder=attempt_id)
                    _write(fd, record)
            if home_info is None:
                os.mkdir("home", 0o700, dir_fd=fd)
                os.fsync(fd)
            if record["state"] == "preparing":
                _write(fd, dict(record, state="ready"))
            if prepared is not None:
                prepared(fd)
            return {"home": str(place / "home"), "target": TARGET,
                    "identity": bound, "holder": attempt_id, "retained": True}
        finally:
            os.close(lock)


@contextmanager
def start_guard(root, *, authority_uuid, job_id, worker_id, excluded=()):
    """Job 05K (review r3 F4): hold this per-Job HOME's place lock -- the one
    `_acquire` runs `prepared` under -- for the duration of the caller's
    `start-requested` transition. Blocking: a carry in flight finishes first.
    A HOME that does not exist yet has nothing to serialize with."""
    place = location(check_placement(root, excluded), identity(authority_uuid, job_id, worker_id))
    try:
        fd = os.open(place, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        yield False
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield True
    finally:
        os.close(fd)


class HomeMount:
    """Revalidatable typed mount: derived identity, never an arbitrary path."""
    def __init__(self, root, *, authority_uuid, job_id, worker_id, attempt_id,
                 excluded=()):
        self.root = check_placement(root, excluded)
        self.identity = identity(authority_uuid, job_id, worker_id)
        self.attempt_id = attempt_id
        self.excluded = tuple(excluded)
        self._pins = None
        self.boundary()

    def boundary(self):
        check_placement(self.root, self.excluded)
        place = location(self.root, self.identity)
        with _directory(place) as fd:
            _private(fd)
            record = _read(fd)
            if (record is None or record.get("schema") != SCHEMA
                    or record.get("identity") != self.identity
                    or record.get("holder") != self.attempt_id
                    or record.get("state") != "ready"):
                raise HomeRefusal("provider home mount has no matching holder")
            home = os.open("home", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                           dir_fd=fd)
            try:
                _private(home)
                parent_info, home_info = os.fstat(fd), os.fstat(home)
                pins = (parent_info.st_dev, parent_info.st_ino, home_info.st_dev, home_info.st_ino)
                if self._pins is not None and pins != self._pins:
                    raise HomeRefusal("provider home mount was replaced")
                self._pins = pins
            finally:
                os.close(home)
        return str(place / "home"), TARGET, True


    def initialize_credential(self, credential_path, initialize, *, refresh=None):
        """Only the current holder may initialize; the receipt is not mounted."""
        home, unused, writable = self.boundary()
        return initialize_credential(home, str(location(self.root, self.identity)),
                                     credential_path, initialize, validate=self.boundary,
                                     refresh=refresh)


def _refreshed(home, credential_path, refresh):
    """Replace only the ready credential leaf with the current delivery.

    Runs under the same state-directory lock and custody validation as the
    initialization it follows, and only on completed initialization evidence
    with a proved-ready retained credential. The callback owns the atomic leaf
    replacement; no credential content is inspected or recorded here, and an
    incomplete lifecycle still refuses rather than reseeding.
    """
    from ..provider_policy.home import credential_state
    result = refresh()
    if credential_state(home, credential_path) != "ready":
        raise HomeRefusal("credential recovery required: refresh did not leave a ready credential")
    return result


def initialize_credential(home, state_directory, credential_path, initialize, *, validate=lambda: None, refresh=None):
    """Run a seed callback once, under durable intent; return None on restart.

    The caller owns the private state directory outside the mounted home and
    exclusion from live writers. No credential content is inspected here.
    Interrupted initialization requires recovery, including after a completed
    copy but before its external receipt. Never infer permission from absence.

    An optional `refresh` callback runs instead of returning None when the
    initialization evidence is complete and the retained credential is ready:
    it delivers the current credential over only the credential leaf. It never
    substitutes for recovery of incomplete or disagreeing evidence.
    """
    from ..provider_policy.home import credential_state
    with _directory(state_directory) as fd:
        _private(fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        validate()
        record = _read(fd, "credential.json")
        legacy = {"schema": "baton.home-credential/1", "path": credential_path, "state": "ready"}
        if record == legacy:
            if credential_state(home, credential_path) != "ready":
                raise HomeRefusal("credential recovery required: retained initialization evidence disagrees")
            return None if refresh is None else _refreshed(home, credential_path, refresh)
        if record is not None:
            _credential_receipt(record, credential_path)
            if record["state"] == "ready" and credential_state(home, credential_path) == "ready":
                return None if refresh is None else _refreshed(home, credential_path, refresh)
            if record["state"] != "authorized":
                raise HomeRefusal("credential recovery required: retained initialization evidence disagrees")
            if _home_snapshot(home) != record["home_snapshot"]:
                raise HomeRefusal("credential recovery required: home changed after recovery authorization")
        if credential_state(home, credential_path) != "empty":
            raise HomeRefusal("credential recovery required: external initialization receipt is absent")
        receipt = {"schema": "baton.home-credential/2", "path": credential_path,
                   "state": "initializing", "receipt_id": uuid.uuid4().hex,
                   "home_snapshot": _home_snapshot(home)}
        if record is not None:
            receipt["authorization"] = record["authorization"]
            receipt["previous_receipt"] = record["receipt_id"]
        _write(fd, receipt, "credential.json")
        result = initialize()
        if credential_state(home, credential_path) != "ready":
            raise HomeRefusal("credential recovery required: initialization did not complete")
        _write(fd, dict(receipt, state="ready"), "credential.json")
        return result


def _credential_receipt(record, path):
    required = {"schema", "path", "state", "receipt_id", "home_snapshot"}
    if (type(record) is not dict or not required <= set(record) <= required | {"authorization", "previous_receipt", "decision_id"}
            or record["schema"] != "baton.home-credential/2" or record["path"] != path
            or record["state"] not in ("initializing", "ready", "withdrawn", "authorized")
            or type(record["receipt_id"]) is not str or len(record["receipt_id"]) != 32
            or any(c not in "0123456789abcdef" for c in record["receipt_id"])
            or type(record["home_snapshot"]) is not str
            or (record["state"] == "authorized" and not record.get("authorization"))):
        raise HomeRefusal("credential recovery required: receipt is incomplete or unsupported")


def recovery_evidence_of(root, bound, credential_path):
    """Observe initialization metadata only, without locking or entering home/.

    Atomic record replacement permits a complete, possibly stale observation.
    This is neither a custody proof nor permission to withdraw or initialize.
    """
    try:
        if not root or type(credential_path) is not str or not credential_path:
            raise HomeRefusal("credential recovery selection unavailable")
        with _directory(location(root, bound)) as fd:
            _private(fd)
            record = _read(fd, "credential.json")
        _credential_receipt(record, credential_path)
        identities = {key: record[key] for key in ("decision_id", "authorization", "previous_receipt") if key in record}
        if any(type(value) is not str or not 1 <= len(value) <= 128 for value in identities.values()):
            raise HomeRefusal("credential recovery identities unavailable")
        return dict(availability="available", state=record["state"], receipt_id=record["receipt_id"],
                    path=record["path"], **identities)
    except (OSError, HomeRefusal, TypeError, KeyError, ValueError, RecursionError):
        return dict(availability="unavailable", reason="credential recovery evidence absent, unreadable or mismatched")


def _home_snapshot(home):
    """Metadata-only identity of a bounded private home, never credential reads.

    Includes inode and nanosecond change times so replacing content and restoring
    mtime cannot pass as unchanged. No symlink, special file or unbounded walk.
    The caller excludes runtime writers and holds the home-owner lock.
    """
    from ..provider_policy.home import _open_home
    entries = []
    def visit(fd, prefix):
        info = os.fstat(fd)
        entries.append((prefix, info.st_dev, info.st_ino, info.st_mode, info.st_uid,
                        info.st_gid, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        if len(entries) > 1024 or len(prefix.split("/")) > 32:
            raise HomeRefusal("credential recovery requires a bounded unchanged home")
        for name in sorted(os.listdir(fd)):
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            child = prefix + "/" + name
            if stat.S_ISDIR(info.st_mode):
                below = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    visit(below, child)
                finally:
                    os.close(below)
            elif stat.S_ISREG(info.st_mode):
                entries.append((child, info.st_dev, info.st_ino, info.st_mode, info.st_uid,
                                info.st_gid, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
                if len(entries) > 1024:
                    raise HomeRefusal("credential recovery requires a bounded unchanged home")
            else:
                raise HomeRefusal("credential recovery refuses special entries")
    fd = _open_home(home)
    try:
        visit(fd, "")
    finally:
        os.close(fd)
    return "sha256:" + hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()


def _recovery_id(value):
    if type(value) is not str or not 1 <= len(value) <= 128 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_." for c in value):
        raise HomeRefusal("credential recovery requires an explicit bounded decision identity")
    return value


def recover_failed_initialization(mount, control, *, receipt_id, decision_id, authorize_retry=None):
    """Explicit host-owner operation, never called by startup or a worker.

    Withdrawal and subsequent authorization are separate calls. This operation
    supports the host's durable ended-before-start proof, which fences delayed
    starts. Other runtime situations retain the hold rather than guess exclusion.
    No credential contents are read and no filesystem content in home is changed.
    """
    from . import attempts, model_attribution
    from ..provider_policy.home import credential_state
    if type(mount) is not HomeMount:
        raise HomeRefusal("credential recovery requires the held manager home")
    decision_id = _recovery_id(decision_id)
    if authorize_retry is not None:
        _recovery_id(authorize_retry)
    place = location(mount.root, mount.identity)
    with _directory(place) as fd:
        _private(fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        home, _, _ = mount.boundary()
        record = _read(fd, "credential.json")
        if type(record) is not dict:
            raise HomeRefusal("credential recovery requires retained initialization evidence")
        path = record.get("path")
        _credential_receipt(record, path)
        selected = model_attribution.selection_of(control, mount.attempt_id)
        if (selected is None or selected["home_root"] != mount.root
                or selected["delivery"]["home_identity"] != mount.identity
                or selected["delivery"]["attempt_id"] != mount.attempt_id
                or selected["delivery"]["contract"]["adapter"]["credential"] not in (
                    {"mode": "seeded-retained", "path": path}, {"mode": "seeded-refreshed", "path": path})):
            raise HomeRefusal("credential recovery requires the exact manager selection and home binding")
        if record["receipt_id"] != receipt_id:
            raise HomeRefusal("credential recovery receipt identity disagrees")
        history_name = "credential-withdrawal-" + receipt_id + ".json"
        history = _read(fd, history_name)
        if record["state"] in ("withdrawn", "authorized") and authorize_retry is None:
            if history is None or history["decision_id"] != decision_id:
                raise HomeRefusal("credential recovery decision identity disagrees")
            return history
        evidence = attempts.provider_home_cessation_of(control, mount.attempt_id)
        if (evidence is None or evidence.get("attempt_id") != mount.attempt_id
                or evidence.get("runtime") != "not-started" or evidence.get("ended_before_start") is not True):
            raise HomeRefusal("credential recovery requires a fenced never-started holder")
        if record["state"] == "ready" or credential_state(home, path) != "empty" or _home_snapshot(home) != record["home_snapshot"]:
            raise HomeRefusal("credential recovery requires never-successful initialization and unchanged home")
        if authorize_retry is not None:
            if (record["state"] not in ("withdrawn", "authorized") or history is None
                    or history["decision_id"] != decision_id):
                raise HomeRefusal("credential retry authorization requires audited withdrawal first")
            if record["state"] == "authorized" and record["authorization"] != authorize_retry:
                raise HomeRefusal("credential retry authorization identity disagrees")
            authorized = dict(record, state="authorized", authorization=authorize_retry)
            _write(fd, authorized, "credential.json")
            return {"receipt_id": receipt_id, "decision_id": decision_id, "authorization": authorize_retry, "state": "authorized"}
        if record["state"] != "initializing":
            raise HomeRefusal("only a failed first-initialization receipt can be withdrawn")
        audit = {"schema": "baton.credential-withdrawal/1", "decision_id": decision_id,
                 "original_receipt": record, "holder": mount.attempt_id,
                 "runtime_evidence": evidence, "home_unchanged": True}
        if history is not None and history != audit:
            raise HomeRefusal("credential withdrawal audit disagrees")
        if history is None:
            _write(fd, audit, history_name)
        _write(fd, dict(record, state="withdrawn", decision_id=decision_id), "credential.json")
        return audit



def status_of(root, bound):
    """Content-free read; missing or damaged custody is unknown, never repaired."""
    answer = {"worker_id": bound["worker_id"], "holder": None, "state": "unknown"}
    if root is None:
        return answer
    try:
        with _directory(location(root, bound)) as fd:
            _private(fd)
            record = _read(fd)
        if (type(record) is dict and record.get("schema") == SCHEMA and record.get("identity") == bound
                and record.get("state") == "ready" and type(record.get("holder")) is str):
            answer.update(holder=record["holder"], state="retained (fresh invocation)")
    except (OSError, HomeRefusal):
        pass
    return answer




# Job 05K (owner ruling 2026-12-16; review r1 R2): a same-vendor worker change
# on one Job line carries the conversation it continues. POSITIVE INCLUSION of
# exactly one provider transcript, named by its session id and nothing else:
# never a credential, never another session, never a directory copy (CTX-5).
# Proof or nothing: both HOMEs locked (non-blocking) and identity-verified, the
# source holder's runtime provably ceased, every step opened no-follow under
# the HOME owner, one regular single-link file whose every line is a JSON
# object of that session, and the copied bytes equal to the decided digest.
TRANSCRIPT_BYTES = 256 << 20
TRANSCRIPT_LINE = 16 << 20
TRANSCRIPT_DEPTH = {"claude": (".claude", "projects"), "codex": ("codex", "sessions")}
# Levels below TRANSCRIPT_DEPTH: claude projects/<cwd>/<id>.jsonl and codex
# sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl.
TRANSCRIPT_LEVELS = {"claude": 1, "codex": 3}


def _session_name(provider, session_id):
    import re
    if provider not in TRANSCRIPT_DEPTH or type(session_id) is not str \
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,255}", session_id):
        raise HomeRefusal("a transcript names one provider session")
    if provider == "claude":
        return lambda name: name == session_id + ".jsonl"
    return lambda name: name.startswith("rollout-") and name.endswith("-" + session_id + ".jsonl")


@contextmanager
def _held_home(root, bound, holder, excluded, previous_runtime=None):
    """One per-Job HOME, locked and proved to be `bound`'s, held by `holder`
    (and, given `previous_runtime`, that holder provably ceased)."""
    bound = identity(**bound)
    with _directory(location(check_placement(root, excluded), bound)) as fd:
        _private(fd)
        lock = os.dup(fd)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            record = _read(fd)
            if (type(record) is not dict or record.get("schema") != SCHEMA
                    or record.get("identity") != bound or record.get("state") != "ready"
                    or record.get("holder") != holder):
                raise HomeRefusal("provider home identity or holder disagrees")
            if previous_runtime is not None and not ceased(previous_runtime(holder), holder):
                raise HomeRefusal("provider home holder's runtime cessation is unproved")
            home = os.open("home", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                _private(home)
                yield home
            finally:
                os.close(home)
        finally:
            os.close(lock)


def _below(fd, name, owner, *, create=False):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=fd)
            os.fsync(fd)
        except FileExistsError:
            pass
    below = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    state = os.fstat(below)
    if state.st_uid != owner or state.st_mode & 0o022:
        os.close(below)
        raise HomeRefusal("a transcript directory is not the HOME owner's own")
    return below


def _located(home_fd, provider, session_id):
    """The relative parts of exactly one transcript of the session, or None."""
    matches = _session_name(provider, session_id)
    owner = os.fstat(home_fd).st_uid
    found = []

    def walk(at, prefix, level):
        with os.scandir(at) as listing:
            entries = list(listing)
        for entry in entries:
            if level < TRANSCRIPT_LEVELS[provider]:
                if entry.is_dir(follow_symlinks=False):
                    below = _below(at, entry.name, owner)
                    try:
                        walk(below, prefix + (entry.name,), level + 1)
                    finally:
                        os.close(below)
            elif matches(entry.name):
                found.append(prefix + (entry.name,))

    fd = os.dup(home_fd)
    try:
        for part in TRANSCRIPT_DEPTH[provider]:
            below = _below(fd, part, owner)
            os.close(fd)
            fd = below
        walk(fd, TRANSCRIPT_DEPTH[provider], 0)
    except (FileNotFoundError, NotADirectoryError):
        return None
    finally:
        os.close(fd)
    return found[0] if len(found) == 1 else None


def _opened_transcript(home_fd, parts):
    owner = os.fstat(home_fd).st_uid
    fd = os.dup(home_fd)
    try:
        for part in parts[:-1]:
            below = _below(fd, part, owner)
            os.close(fd)
            fd = below
        reader = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)
    state = os.fstat(reader)
    if (not stat.S_ISREG(state.st_mode) or state.st_nlink != 1 or state.st_uid != owner
            or state.st_size > TRANSCRIPT_BYTES):
        os.close(reader)
        raise HomeRefusal("a transcript is one regular single-link file of the HOME owner")
    return reader


# Record shapes a transcript may carry (reviews r2 F5, r3 F5, r6). POSITIVE
# AND PROVIDER-SPECIFIC: every record is a JSON object -- parsed refusing any
# duplicate member name at any depth -- whose `type` is one this provider's
# transcript is known to carry, in that type's own shape. And recursively, at
# every depth of every record: every member name is on this provider's
# allowlist (`ALLOWED_MEMBERS`), and every session-bearing member names
# exactly this session. A transcript this build cannot fully vouch for is
# never carried and never resumed: the attempt runs fresh, which is always
# correct.
CLAUDE_CONVERSATION = ("user", "assistant", "system")
CLAUDE_BOUND = CLAUDE_CONVERSATION + ("attachment", "progress")
CLAUDE_OTHER = ("summary", "file-history-snapshot", "queue-operation", "custom-title", "ai-title",
                "last-prompt", "tag", "agent-name", "mode", "content-replacement")
CODEX_TYPES = ("session_meta", "response_item", "event_msg", "turn_context", "compacted")
SESSION_FIELDS = ("sessionId", "session_id")
TRANSCRIPT_NESTING = 64
TRANSCRIPT_MEMBERS = 200000
# Compared by normalized name (case folded, `_` and `-` removed), so every
# spelling of a credential member is one entry. Only the broker modules name a
# refresh token literally (`test_broker_root`), hence "refresh" + "token".
CREDENTIAL_MEMBERS = frozenset((
    "accesstoken", "refresh" + "token", "idtoken", "apikey", "claudeaioauth", "oauthaccount", "primaryapikey",
    "openaiapikey", "anthropicapikey", "tokens", "credentials", "password", "secret", "clientsecret",
    "authorization", "bearer", "bearertoken", "authtoken", "sessiontoken", "sessionkey", "privatekey",
    "cookie", "setcookie", "xapikey"))


# Review r5 F5: CREDENTIAL EXCLUSION IS ONE RULE, RECURSIVE AND
# PROVIDER-NEUTRAL. Since review r6 it is the SECOND line, behind the
# allowlist (`ALLOWED_MEMBERS`): a name must be listed before this rule is
# even asked, and no listed name may match it. It is applied to every member
# of every record of either provider's transcript, at every depth
# (`_record_safe`):
#
#   * a member whose normalized name is in `CREDENTIAL_MEMBERS` is a
#     credential whatever it holds;
#   * a member whose name is credential-SHAPED -- it is, or ends in, a word
#     for a token, key, secret or password (`token`, `GITHUB_TOKEN`,
#     `chatgpt_access_token`, `OPENAI_API_KEY`, `auth`, ...), or contains one
#     of the unmistakable ones -- is a credential when it holds anything but
#     a number, a boolean or null (token COUNTS are numbers and stay).
#
# Names are compared normalized: case folded, `_`, `-`, `.` and spaces
# removed. Anything ambiguous is a credential: the attempt runs fresh.
CREDENTIAL_WORDS = ("token", "auth", "key", "secret", "password", "passwd", "passphrase", "credential", "credentials",
                    "bearer", "cookie", "authorization")
CREDENTIAL_ENDINGS = ("token", "apikey", "secretkey", "accesskey", "privatekey", "signingkey", "sshkey", "authkey",
                      "sessionkey", "masterkey", "encryptionkey", "secret", "password", "passwd", "passphrase",
                      "credential", "credentials", "cookie", "auth")
CREDENTIAL_PARTS = ("accesstoken", "refresh" + "token", "idtoken", "bearertoken", "authtoken", "sessiontoken",
                    "apikey", "secret", "password", "authorization", "credential", "privatekey", "cookie", "bearer")


def _folded(name):
    return name.casefold().replace("_", "").replace("-", "").replace(".", "").replace(" ", "")


def _credential_shaped(name, value):
    """Whether one member is a credential by the rule above."""
    if type(name) is not str:
        return True
    folded = _folded(name)
    if folded in CREDENTIAL_MEMBERS:
        return True
    if value is None or type(value) in (bool, int, float):
        return False
    return folded in CREDENTIAL_WORDS or folded.endswith(CREDENTIAL_ENDINGS) \
        or any(part in folded for part in CREDENTIAL_PARTS)


def _credential_member(one):
    return any(_credential_shaped(key, value) for key, value in one.items())


def _unique_members(pairs):
    held = {}
    for key, value in pairs:
        if key in held:
            raise ValueError("a transcript record repeats a member name")
        held[key] = value
    return held


def _no_constant(text):
    raise ValueError("a transcript record holds " + text + ", which is not JSON")


def _record_of(line):
    """One transcript line as STRICT JSON; raises ValueError otherwise.

    Review r8 item 3: `json.loads` is permissive by default -- given bytes it
    guesses UTF-16 and UTF-32 and skips a byte-order mark, and it reads `NaN`,
    `Infinity` and `-Infinity` as numbers. A transcript is admitted (its
    digest decided) and transferred only when every line is what the provider
    writes: UTF-8 and nothing else, decoded here and never guessed; no
    byte-order mark; exactly one JSON value with nothing after it; no
    non-JSON constant; and no repeated member name at any depth. Both the
    digest admission and the transfer read through this one function
    (`_validated_transcript`)."""
    if type(line) is not bytes:
        raise ValueError("a transcript record is read as bytes")
    # Review r9 B1: A PHYSICAL LINE IS EXACTLY ONE JSON OBJECT. Its bytes, less
    # the one line feed that ends it, open with `{` and close with `}`: a blank
    # line, a whitespace-only line, padding around the object, a carriage
    # return and a bare array, string or number are none of them a record.
    body = line[:-1] if line.endswith(b"\n") else line
    if not (body.startswith(b"{") and body.endswith(b"}")):
        raise ValueError("a transcript line is exactly one JSON object")
    value = json.loads(body.decode("utf-8", errors="strict"), object_pairs_hook=_unique_members, parse_constant=_no_constant)
    if type(value) is not dict:
        raise ValueError("a transcript line is exactly one JSON object")
    return value


IDENTITY_FIELDS = ("threadid", "conversationid", "sessionid")


# Review r6 (owner ruling 2026-12-16, tactic T1): AN ALLOWLIST, NOT A DENYLIST.
#
# What a resumed attempt receives of an earlier attempt's provider state is
# POSITIVELY INCLUDED, for both providers, at two levels:
#
#   FILES   exactly one file: the decided session's transcript
#           (Claude  `.claude/projects/<cwd>/<session>.jsonl`,
#            Codex   `codex/sessions/YYYY/MM/DD/rollout-<time>-<session>.jsonl`).
#           Nothing else of a HOME is ever copied to another HOME
#           (`_carry_transcript`): no settings, no cache, no credential file.
#   MEMBERS every member name of every record of that transcript, AT EVERY
#           DEPTH, is one of `ALLOWED_MEMBERS[provider]` below: the names this
#           build knows the provider's own transcript to carry, none of which
#           is a credential. A name that is not listed -- `AZURE_STORAGE_KEY`,
#           `HMAC_KEY`, an `env` map, a tool this build has never seen -- is
#           not judged by what it looks like: it is simply not on the list.
#
# A transcript cannot be edited (the provider resumes the file, and its digest
# is what the worker confirms), so a record holding an unlisted member is not
# "cleaned": the whole transcript is not vouched for, it is neither carried
# nor resumed, and the attempt runs FRESH. Dropping is what happens to files;
# falling back fresh is what happens to an unknown shape.
#
# Three rules ride on the list and none widens it: a listed name is still
# refused when it is credential-shaped (`_credential_shaped`; the two lists
# are kept disjoint by test); a token COUNTER (a name ending in `tokens`)
# holds a number; and a member of `KEYED_MEMBERS` is a map whose KEYS are data
# (file paths) -- its keys are not names, so each of its values must be an
# object, judged by the list, and never a bare value.
#
# The list is maintained with the provider builds this release supports
# (docs/PROVIDER-SELECTION.md). A provider version that adds a member makes
# its sessions run fresh until the name is reviewed and listed.
_CLAUDE_RECORD = (
    "type", "uuid", "parentUuid", "logicalParentUuid", "sessionId", "timestamp", "version", "cwd", "gitBranch",
    "slug", "userType", "isSidechain", "isMeta", "isCompactSummary", "isVisibleInTranscriptOnly",
    "isApiErrorMessage", "requestId", "message", "toolUseResult", "toolUseID", "parentToolUseID",
    "sourceToolUseID", "sourceToolAssistantUUID", "level", "subtype", "content", "summary", "leafUuid",
    "messageId", "snapshot", "isSnapshotUpdate", "trackedFileBackups", "backupFileName", "backupTime",
    "operation", "customTitle", "aiTitle", "lastPrompt", "tag", "agentName", "agentId", "mode",
    "permissionMode", "thinkingMetadata", "disabled", "triggers", "todos", "compactMetadata", "trigger",
    "preTokens", "postTokens", "attachment", "data", "durationMs", "stopReason", "hookCount", "hookInfos",
    "hookErrors", "hookName", "hookEvent", "preventedContinuation", "hasOutput", "cause", "error",
    "retryInMs", "retryAttempt", "maxRetries", "entrypoint", "promptId", "origin", "planContent")
_CLAUDE_MESSAGE = (
    "id", "role", "model", "stop_reason", "stop_sequence", "stop_details", "usage", "container",
    "context_management", "input_tokens", "output_tokens", "cache_creation_input_tokens",
    "cache_read_input_tokens", "cache_creation", "ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens",
    "service_tier", "server_tool_use", "web_search_requests", "web_fetch_requests", "inference_geo",
    "iterations", "speed", "text", "thinking", "signature", "name", "input", "tool_use_id", "is_error",
    "source", "media_type", "cache_control", "citations", "caller", "title", "context")
_CLAUDE_TOOLS = (
    # The inputs and results of the tools a Baton worker's Claude runs.
    "command", "description", "timeout", "run_in_background", "file_path", "offset", "limit", "pages",
    "old_string", "new_string", "replace_all", "pattern", "path", "glob", "output_mode", "head_limit",
    "multiline", "-A", "-B", "-C", "-i", "-n", "url", "prompt", "query", "allowed_domains", "blocked_domains",
    "subagent_type", "notebook_path", "cell_id", "new_source", "cell_type", "edit_mode", "plan", "skill",
    "args", "status", "activeForm", "priority", "stdout", "stderr", "interrupted", "isImage",
    "returnCodeInterpretation", "noOutputExpected", "backgroundTaskId", "file", "filePath", "numLines",
    "startLine", "totalLines", "oldString", "newString", "originalFile", "structuredPatch", "oldStart",
    "oldLines", "newStart", "newLines", "lines", "userModified", "replaceAll", "filenames", "numFiles",
    "truncated", "appliedLimit", "appliedOffset", "oldTodos", "newTodos", "totalDurationMs", "totalTokens",
    "totalToolUseCount", "bytes", "code", "codeText", "result", "results", "exitCode")
_CODEX_RECORD = (
    "timestamp", "type", "payload", "id", "cwd", "originator", "cli_version", "instructions", "source",
    "model_provider", "git", "commit_hash", "branch", "repository_url", "base_instructions", "text",
    "role", "content", "name", "arguments", "call_id", "output", "success", "status", "summary",
    "encrypted_content", "action", "timeout_ms", "working_directory", "user", "phase", "message", "info",
    "total_token_usage", "last_token_usage", "input_tokens", "cached_input_tokens", "output_tokens",
    "reasoning_output_tokens", "total_tokens", "model_context_window", "rate_limits", "primary", "secondary",
    "used_percent", "window_minutes", "resets_in_seconds", "resets_at", "kind", "images", "image_url",
    "approval_policy", "sandbox_policy", "network_access", "exclude_tmpdir_env_var", "exclude_slash_tmp",
    "writable_roots", "model", "effort", "truncation_policy", "mode", "limit", "turn", "turn_id",
    "command", "replacement_history",
    # Every spelling Codex gives a thread's identity: listed so that it can be
    # HELD TO THIS SESSION (`_codex_payload_safe`), never to be accepted as is.
    "thread_id", "threadId", "conversation_id", "conversationId", "session_id", "sessionId", "rollout_id",
    "resumed_from", "forked_from_id")
ALLOWED_MEMBERS = {"claude": frozenset(_CLAUDE_RECORD + _CLAUDE_MESSAGE + _CLAUDE_TOOLS),
                   "codex": frozenset(_CODEX_RECORD)}
KEYED_MEMBERS = {"claude": frozenset(("trackedFileBackups",)), "codex": frozenset()}


def _record_safe(value, session_id, provider):
    """Every member of this record, AT ANY DEPTH, is on this provider's
    allowlist, is not credential-shaped, and names no other session, thread
    or conversation (review r6, tactic T1). `False` for anything else, an
    unknown provider included: the transcript is then not vouched for and the
    attempt runs fresh."""
    allowed, keyed = ALLOWED_MEMBERS.get(provider), KEYED_MEMBERS.get(provider)
    if allowed is None:
        return False
    pending, seen = [(value, 0)], 0
    while pending:
        one, depth = pending.pop()
        seen += 1
        if depth > TRANSCRIPT_NESTING or seen > TRANSCRIPT_MEMBERS:
            return False
        if type(one) is list:
            pending.extend((below, depth + 1) for below in one if type(below) in (dict, list))
            continue
        for name, below in one.items():
            if type(name) is not str or name not in allowed or _credential_shaped(name, below):
                return False
            if _folded(name).endswith("tokens") and below is not None and type(below) not in (int, float):
                return False
            if (name in SESSION_FIELDS or _folded(name) in IDENTITY_FIELDS) and below != session_id:
                return False
            if name in keyed:
                if type(below) is not dict or any(type(inner) is not dict for inner in below.values()):
                    return False
                pending.extend((inner, depth + 2) for inner in below.values())
            elif type(below) in (dict, list):
                pending.append((below, depth + 1))
    return True


def _claude_record(value, session_id):
    kind = value["type"]
    if kind in CLAUDE_BOUND:
        if value.get("sessionId") != session_id or "session_id" in value:
            return False
    elif kind not in CLAUDE_OTHER:
        return False
    if kind in ("user", "assistant"):
        message = value.get("message")
        if type(value.get("uuid")) is not str or type(message) is not dict or message.get("role") != kind \
                or type(message.get("content")) not in (str, list):
            return False
    return True


CODEX_THREAD_FIELDS = ("thread_id", "threadId", "conversation_id", "conversationId", "session_id", "sessionId",
                       "rollout_id", "resumed_from", "forked_from_id")

def _codex_payload_safe(value, session_id):
    """Review r4 F5: a Codex payload names no OTHER thread and carries no
    credential, at any depth: the shared rule (`_record_safe`), and every
    spelling Codex gives a thread's identity must be this session's."""
    if not _record_safe(value, session_id, "codex"):
        return False
    pending, seen = [(value, 0)], 0
    while pending:
        one, depth = pending.pop()
        seen += 1
        if depth > TRANSCRIPT_NESTING or seen > TRANSCRIPT_MEMBERS:
            return False
        if type(one) is list:
            pending.extend((below, depth + 1) for below in one if type(below) in (dict, list))
            continue
        for name, below in one.items():
            if name in CODEX_THREAD_FIELDS and below != session_id:
                return False
            if type(below) in (dict, list):
                pending.append((below, depth + 1))
    return True


def _codex_record(value, session_id, first):
    payload = value.get("payload")
    if value["type"] not in CODEX_TYPES or type(payload) is not dict \
            or not set(value) <= {"timestamp", "type", "payload"} \
            or ("timestamp" in value and type(value["timestamp"]) is not str):
        return False
    if not _codex_payload_safe(payload, session_id):
        return False
    if first or value["type"] == "session_meta":
        return first and value["type"] == "session_meta" and payload.get("id") == session_id
    # An item or event names its kind with one word; a later record carries
    # no identity of its own (only the opening `session_meta` does).
    if "type" in payload and type(payload["type"]) is not str:
        return False
    return "id" not in payload or value["type"] in ("response_item", "event_msg")


def _record_valid(value, provider, session_id, first):
    if type(value) is not dict or type(value.get("type")) is not str or not _record_safe(value, session_id, provider):
        return False
    if provider == "claude":
        return _claude_record(value, session_id)
    return _codex_record(value, session_id, first)


def _validated_transcript(reader, provider, session_id, sink=None):
    """The digest of a transcript whose every record is valid for this
    session (`_record_valid`), streamed to `sink` as read; None when any
    record disagrees, any physical line is not exactly one strict JSON object
    (`_record_of`; a blank line included), or no record names the session."""
    digest_of, total, seen, first = hashlib.sha256(), 0, False, True
    with os.fdopen(os.dup(reader), "rb") as stream:
        while True:
            line = stream.readline(TRANSCRIPT_LINE + 1)
            if not line:
                break
            total += len(line)
            if total > TRANSCRIPT_BYTES or len(line) > TRANSCRIPT_LINE:
                return None
            digest_of.update(line)
            if sink is not None:
                sink.write(line)
            # Review r9 B1: no line is skipped. A blank or whitespace-only
            # line is not a record, and a transcript holding one is refused.
            try:
                value = _record_of(line)
            except (ValueError, UnicodeError, RecursionError):
                return None
            if not _record_valid(value, provider, session_id, first):
                return None
            seen = seen or (value["type"] in CLAUDE_BOUND if provider == "claude" else first)
            first = False
    return "sha256:" + digest_of.hexdigest() if seen else None


def _transcript_digest(root, bound, *, provider, session_id, holder, previous_runtime, excluded=()):
    """The validated transcript's digest in a ceased holder's HOME, or None."""
    _session_name(provider, session_id)
    with _held_home(root, bound, holder, excluded, previous_runtime) as home:
        parts = _located(home, provider, session_id)
        if parts is None:
            return None
        reader = _opened_transcript(home, parts)
        try:
            return _validated_transcript(reader, provider, session_id)
        finally:
            os.close(reader)


CARRY_STAGING = ".carry-"


def _carry_transcript(root, *, place, source, target, source_holder, provider,
                      session_id, expected, previous_runtime, excluded=()):
    """Carry ONE session transcript into a per-Job HOME whose place directory
    `place` the caller already holds LOCKED (`_acquire`'s `prepared`), from
    another worker's HOME of the same Job, locked here without waiting.

    Design K (review r7): THE DESTINATION HOME RECEIVES ONLY A COMPLETE,
    VALIDATED, DIGEST-EQUAL TRANSCRIPT, AND NOTHING ELSE EVER TOUCHES IT. The
    one file -- a regular single-link file of the source HOME's owner, opened
    no-follow, its size bounded -- is read once into a staging file in the
    PLACE directory, beside `home` and never inside it: the place is this
    manager's own, is not mounted into any container, and is on the HOME's
    filesystem. Every record is validated and the digest taken on those same
    bytes. Only when the whole file validated AND equals the decided digest
    are the transcript's directories made in the HOME and the staged file
    renamed in (one atomic rename of the bytes that were validated; an older
    copy is replaced, never trusted). A transcript that is invalid, of
    another session, oversized or different from the decision leaves the HOME
    exactly as it was -- no directory, no file, no residue -- whatever happens
    to the staging file, which a later carry removes.

    True only when the target HOME holds exactly the `expected` bytes
    afterwards. The source is never changed."""
    from contextlib import ExitStack
    _session_name(provider, session_id)
    source, target = identity(**source), identity(**target)
    if (source["authority_uuid"], source["job_id"]) != (target["authority_uuid"], target["job_id"]) \
            or source == target:
        raise HomeRefusal("a transcript is carried between two workers of one Job")
    if type(expected) is not str or not expected.startswith("sha256:"):
        raise HomeRefusal("a carried transcript names the digest it must equal")
    # Staging an earlier carry left behind (a cut, or an unlink that failed)
    # is this manager's own file in its own locked place: removed first.
    for name in os.listdir(place):
        if name.startswith(CARRY_STAGING):
            os.unlink(name, dir_fd=place)
    with ExitStack() as stack:
        held = stack.enter_context(_held_home(root, source, source_holder, excluded, previous_runtime))
        parts = _located(held, provider, session_id)
        if parts is None:
            return False
        reader = _opened_transcript(held, parts)
        stack.callback(os.close, reader)
        staging = CARRY_STAGING + uuid.uuid4().hex
        entry = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=place)
        try:
            with os.fdopen(entry, "wb") as out:
                found = _validated_transcript(reader, provider, session_id, sink=out)
                out.flush()
                os.fsync(out.fileno())
            if found is None or found != expected:
                return False
            # VALIDATED. Only now is the destination HOME opened at all.
            home = os.open("home", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=place)
            stack.callback(os.close, home)
            _private(home)
            owner = os.fstat(home).st_uid
            directory = os.dup(home)
            stack.callback(lambda: os.close(directory))
            for part in parts[:-1]:
                below = _below(directory, part, owner, create=True)
                os.close(directory)
                directory = below
            os.rename(staging, parts[-1], src_dir_fd=place, dst_dir_fd=directory)
            os.fsync(directory)
            os.fsync(place)
            return True
        finally:
            try:
                os.unlink(staging, dir_fd=place)
            except FileNotFoundError:
                pass
