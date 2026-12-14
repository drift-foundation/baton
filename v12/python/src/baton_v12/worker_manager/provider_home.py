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
            return {"home": str(place / "home"), "target": TARGET,
                    "identity": bound, "holder": attempt_id, "retained": True}
        finally:
            os.close(lock)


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
