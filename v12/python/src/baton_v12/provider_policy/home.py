"""Worker-side home preparation. Never copies provider state outward."""
import fcntl
import hashlib
import json
import os
from pathlib import PurePosixPath
import stat
import uuid

from . import PolicyRefusal


def _parts(path):
    if type(path) is not str or not path or path.startswith("/"):
        raise PolicyRefusal("provider-owned paths must be relative")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PolicyRefusal("provider-owned path is not canonical")
    return parts


def private_directory(path):
    """THE OWNED-PATH CHECK (Job 09M names it for every host caller; the worker images copy this package, so it stays
    here): `path` is an absolute canonical directory, walked from `/` without following any link, owned by this user
    with mode exactly 0700. Returns a held read descriptor of it (the caller closes it); a PolicyRefusal otherwise."""
    if not os.path.isabs(path) or os.path.normpath(path) != path:
        raise PolicyRefusal("provider home must be absolute and canonical")
    fd = os.open("/", os.O_PATH | os.O_DIRECTORY)
    try:
        for part in PurePosixPath(path).parts[1:]:
            below = os.open(part, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = below
        reader = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        fd = reader
        state = os.fstat(fd)
        if state.st_uid != os.getuid() or stat.S_IMODE(state.st_mode) != 0o700:
            raise PolicyRefusal("provider home ownership or permissions disagree")
        return fd
    except BaseException:
        os.close(fd)
        raise


def checked_home(path):
    fd = private_directory(path)
    os.close(fd)
    return path


def _parent(fd, parts, *, create=True):
    here = os.dup(fd)
    try:
        for part in parts[:-1]:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=here)
                    os.fsync(here)
                except FileExistsError:
                    pass
            below = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=here)
            os.close(here)
            here = below
            state = os.fstat(here)
            if state.st_uid != os.getuid() or stat.S_IMODE(state.st_mode) != 0o700:
                raise PolicyRefusal("provider home child is not private")
        return here
    except BaseException:
        os.close(here)
        raise


def _overlap(left, right):
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


# Owned lifecycle metadata, never provider output or credential contents.
CREDENTIAL_STATE = ".baton-credential.json"
MAX_SUBSCRIPTION_BYTES = 1048576


def _recovery():
    raise PolicyRefusal("credential recovery required: initialization evidence or retained credential is missing or invalid")


def _state(fd, parts):
    try:
        marker = os.open(CREDENTIAL_STATE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        record = None
    else:
        with os.fdopen(marker, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096:
                _recovery()
            try:
                record = json.loads(stream.read(4097))
            except (ValueError, UnicodeError):
                _recovery()
        if record != {"schema": "baton.credential-seed/1", "path": "/".join(parts), "state": "ready"}:
            _recovery()
    try:
        parent = _parent(fd, parts, create=False)
    except FileNotFoundError:
        credential = None
    else:
        try:
            try:
                credential = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                credential = None
        finally:
            os.close(parent)
    if record is None and credential is None:
        return "empty"
    if record is None or credential is None:
        _recovery()
    if not stat.S_ISREG(credential.st_mode) or credential.st_uid != os.getuid() or stat.S_IMODE(credential.st_mode) & 0o077:
        _recovery()
    if not 0 < credential.st_size <= MAX_SUBSCRIPTION_BYTES:
        _recovery()
    return "ready"


def credential_state(path, credential_path):
    """Read lifecycle metadata and stat the credential; never open its contents."""
    parts = _parts(credential_path)
    if _overlap(credential_path, CREDENTIAL_STATE):
        raise PolicyRefusal("credential collides with lifecycle metadata")
    fd = private_directory(path)
    try:
        return _state(fd, parts)
    finally:
        os.close(fd)


def _record_seed(fd, parts, state):
    temporary = ".seed-record-" + uuid.uuid4().hex
    entry = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(entry, "wb") as stream:
            stream.write(json.dumps({"schema": "baton.credential-seed/1", "path": "/".join(parts), "state": state}).encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.rename(temporary, CREDENTIAL_STATE, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass


def mountpoint(path, credential_path, delivered, *, reconcile=False):
    """Host-only preparation under exclusive HomeMount custody; no secret reads.

    Replace only the credential leaf, never follow it. The empty inode prevents
    stale secrets being exposed if a mount is absent. Provider state stays put.
    """
    parts = _parts(credential_path)
    fd = private_directory(path)
    try:
        parent = _parent(fd, parts, create=reconcile)
        try:
            leaf = parts[-1]
            try:
                state = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                state = None
            if state is not None:
                correct_link = stat.S_ISLNK(state.st_mode) and os.readlink(leaf, dir_fd=parent) == delivered
                if not (correct_link or stat.S_ISREG(state.st_mode)):
                    raise PolicyRefusal("credential mountpoint has an unexpected type or link")
                if not reconcile and (not stat.S_ISREG(state.st_mode) or state.st_size != 0 or state.st_nlink != 1):
                    raise PolicyRefusal("credential mountpoint is not prepared")
            elif not reconcile:
                raise PolicyRefusal("credential mountpoint is absent")
            if reconcile:
                temporary = ".credential-mount-" + uuid.uuid4().hex
                entry = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                try:
                    os.fsync(entry)
                    os.rename(temporary, leaf, src_dir_fd=parent, dst_dir_fd=parent)
                    os.fsync(parent)
                finally:
                    os.close(entry)
                    try:
                        os.unlink(temporary, dir_fd=parent)
                    except FileNotFoundError:
                        pass
        finally:
            os.close(parent)
    finally:
        os.close(fd)
    return os.path.join(path, credential_path)


def _file_identity(path):
    # Walk every component without following links, including the source slot.
    parts = PurePosixPath(path).parts
    if not os.path.isabs(path) or os.path.normpath(path) != path:
        raise PolicyRefusal("credential mount path is not canonical")
    fd = os.open("/", os.O_PATH | os.O_DIRECTORY)
    try:
        for part in parts[1:-1]:
            below = os.open(part, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = below
        info = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_SUBSCRIPTION_BYTES:
            raise PolicyRefusal("credential mount is not a bounded regular file")
        return info.st_dev, info.st_ino
    finally:
        os.close(fd)


def _mount_options():
    result = {}
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        for line in stream:
            fields = line.split()
            point = fields[4]
            for escaped, literal in ((r"\040", " "), (r"\011", "\t"), (r"\012", "\n"), (r"\134", "\\")):
                point = point.replace(escaped, literal)
            result[point] = set(fields[5].split(","))
    return result


def validate_readonly_mount(path, credential_path, delivered):
    """Bind consumer to delivered inode and kernel read-only file mounts.

    The state directory must itself be mounted: otherwise renaming it could
    move the protected leaf away and replace the provider's consumption path.
    """
    target = os.path.join(path, credential_path)
    facts = _mount_options()
    if (any("ro" not in facts.get(one, set()) for one in (target, delivered))
            or any("rw" not in facts.get(one, set()) for one in (path, os.path.dirname(target)))
            or _file_identity(target) != _file_identity(delivered)
            or not os.access(target, os.R_OK)):
        raise PolicyRefusal("Claude credential requires matching read-only source and consumer mounts; incompatible manager/image or missing delivery")


def prepare(path, *, credential_path, delivered, mode, managed=(), provider_paths=()):
    """Prepare one already held home using exact adapter-owned paths.

    Managed tuples are (relative path, bytes, sha256). Existing seeded-retained
    credentials are never opened, compared or replaced, including when the
    delivery changes. A seeded-refreshed credential replaces ONLY the ready
    credential leaf with a fresh private copy of the current delivery, without
    opening, comparing or logging the retained bytes; every other entry of the
    home stays untouched.
    """
    parts = _parts(credential_path)
    if mode not in ("delivered", "seeded-retained", "seeded-refreshed", "mounted-readonly"):
        raise PolicyRefusal("unsupported provider credential mode")
    if any(_overlap(name, CREDENTIAL_STATE) for name in (credential_path, *provider_paths)):
        raise PolicyRefusal("provider path collides with lifecycle metadata")
    names = []
    for name, payload, expected in managed:
        _parts(name)
        if (type(payload) is not bytes or "sha256:" + hashlib.sha256(payload).hexdigest() != expected
                or any(_overlap(name, other) for other in [credential_path, CREDENTIAL_STATE, *provider_paths, *names])):
            raise PolicyRefusal("managed entry digest or ownership conflicts")
        names.append(name)
    fd = private_directory(path)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        seeded = _state(fd, parts) if mode in ("seeded-retained", "seeded-refreshed") else None
        parent = _parent(fd, parts)
        try:
            leaf = parts[-1]
            try:
                state = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                state = None
            if mode == "mounted-readonly":
                validate_readonly_mount(path, credential_path, delivered)
            elif mode == "delivered":
                if not os.path.isabs(delivered) or not os.access(delivered, os.R_OK):
                    raise PolicyRefusal("delivered credential is absent or unreadable")
                if state is None:
                    os.symlink(delivered, leaf, dir_fd=parent)
                    os.fsync(parent)
                elif not stat.S_ISLNK(state.st_mode) or os.readlink(leaf, dir_fd=parent) != delivered:
                    raise PolicyRefusal("delivered credential reference disagrees")
            elif seeded == "ready" and mode == "seeded-retained":
                pass
            else:
                # A first seed for either seeded mode, or a seeded-refreshed
                # replacement of a proved-ready leaf with the current delivery.
                refreshing = seeded == "ready"
                seed = os.open(delivered, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                temporary = ".seed-" + uuid.uuid4().hex
                target = None
                try:
                    if not stat.S_ISREG(os.fstat(seed).st_mode) or not 0 < os.fstat(seed).st_size <= MAX_SUBSCRIPTION_BYTES:
                        raise PolicyRefusal("credential seed is not a bounded regular file")
                    if not refreshing:
                        _record_seed(fd, parts, "initializing")
                    target = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                    copied = 0
                    while chunk := os.read(seed, 65536):
                        copied += len(chunk)
                        if copied > MAX_SUBSCRIPTION_BYTES:
                            raise PolicyRefusal("credential seed exceeds copy bound")
                        view = memoryview(chunk)
                        while view:
                            count = os.write(target, view)
                            if count <= 0:
                                raise OSError("credential seed write made no progress")
                            view = view[count:]
                    if copied == 0:
                        raise PolicyRefusal("credential seed is incomplete")
                    os.fsync(target)
                    if refreshing:
                        # Replace exactly the ready leaf, atomically: an
                        # interruption leaves one complete credential, old or
                        # new, and the ready lifecycle marker stays true.
                        os.rename(temporary, leaf, src_dir_fd=parent, dst_dir_fd=parent)
                        os.fsync(parent)
                    else:
                        # No replacing even if a competing entry appeared.
                        os.link(temporary, leaf, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                        os.fsync(parent)
                        _record_seed(fd, parts, "ready")
                finally:
                    os.close(seed)
                    if target is not None:
                        os.close(target)
                    try:
                        os.unlink(temporary, dir_fd=parent)
                        os.fsync(parent)
                    except FileNotFoundError:
                        pass
        finally:
            os.close(parent)
        for name, payload, unused in managed:
            parts = _parts(name)
            parent = _parent(fd, parts)
            temporary = ".managed-" + uuid.uuid4().hex
            try:
                target = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                with os.fdopen(target, "wb") as output:
                    output.write(payload)
                    output.flush()
                    os.fsync(output.fileno())
                os.rename(temporary, parts[-1], src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
            finally:
                try:
                    os.unlink(temporary, dir_fd=parent)
                except FileNotFoundError:
                    pass
                os.close(parent)
    finally:
        os.close(fd)
    return path
