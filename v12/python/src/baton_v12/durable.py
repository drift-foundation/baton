"""THE durable file replacement (07O D1, Job 08E; owner rule 2026-12-19: no
duplicated code).

Every writer that publishes a file by "stage beside it, then rename" asks this
module, because the copies it replaces differed in what they made durable: a
fixed temporary name two writers shared, a write that ignored a short count, a
file synced but not its directory, a document written in place.

`replace` is the one complete form, promoted from `accepted_base._durable_write`:
exclusive no-follow staging beside the final name, EVERY byte written (a short
`os.write` is retried, and no progress refuses), the file synced, renamed over
the final name, and the DIRECTORY synced so the rename itself survives. Anything
that fails before the rename removes the staging name.

`create` is the same staged write published ONCE: linked to its final name,
so an existing entry is never replaced (`FileExistsError`).

`move` is the rename step alone, for a file some other writer already completed
and synced (a validated stream, a retired layout); it syncs both directories.
Directory moves (setting a tree aside, publishing a staged tree) are not file
replacements and stay where they are, listed in the scan's REMAINING map.

`sync_directory` syncs a directory named by path or held as a descriptor, and
`make_directory` makes a directory whose entry is durable before anything is
put inside it.

Every act takes an optional held directory DESCRIPTOR: names are then resolved
relative to it (openat-style, never through a path another process could swap),
and that descriptor is the one synced.

This module imports only the standard library, so any layer may use it.
"""

import errno
import itertools
import os

_SERIAL = itertools.count()


class NoProgress(OSError):
    """A write that accepted no bytes: refused rather than spun on (EIO)."""


def sync_directory(place, *, directory=None):
    """Make a directory's entries durable. `place` is a held descriptor (synced
    as is) or a path, relative to the held descriptor `directory` when given
    (opened read-only, synced, closed; `"."` syncs `directory` itself even when
    it is an `O_PATH` descriptor, which cannot be synced directly)."""
    if isinstance(place, int):
        os.fsync(place)
        return
    handle = os.open(place, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, **_at(directory))
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def make_directory(place, mode, *, directory=None):
    """Make the directory `place` if it is absent and then make its ENTRY
    durable by syncing its parent; returns whether it was made. An existing
    entry is left exactly as it is (its type and owner are the caller's to
    prove). With `directory`, `place` is one name relative to it."""
    try:
        os.mkdir(place, mode, **_at(directory))
    except FileExistsError:
        return False
    if directory is None:
        sync_directory(os.path.dirname(os.path.abspath(os.fspath(place))))
    else:
        sync_directory(".", directory=directory)
    return True


def write_whole(handle, payload):
    """Write every byte of `payload` to `handle`. `os.write` may write fewer
    bytes than asked and does not call that an error, so each step is counted
    and a step that makes no progress refuses (`NoProgress`, an OSError)."""
    view = memoryview(payload)
    written = 0
    while written < len(view):
        step = os.write(handle, view[written:])
        if type(step) is not int or step <= 0:
            raise NoProgress(errno.EIO, f"made no progress after {written} of {len(view)} bytes")
        written += step
    return written


def _parent(place, directory):
    return directory if directory is not None else (os.path.dirname(os.fspath(place)) or ".")


STAGING_SUFFIX = ".staging"


def _staged_name(target):
    head, name = os.path.split(target)
    return os.path.join(head, f".{name}.{os.getpid()}.{next(_SERIAL)}.{os.urandom(4).hex()}{STAGING_SUFFIX}")


def is_staging(name):
    """Whether directory entry `name` is a staging file this module makes (a
    leftover only a process death strands): never a published document."""
    return name.startswith(".") and name.endswith(STAGING_SUFFIX)


def _open_staged(staged, mode, directory):
    """Create `staged` exclusively and no-follow: a link or any entry there is
    refused, so a writer only ever writes (and later removes) its own file."""
    return os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode,
                   **_at(directory))


def _fill(handle, payload, exact_mode):
    """Write ALL of `payload`, set `exact_mode`, sync, close."""
    try:
        if callable(payload):
            with os.fdopen(handle, "wb", closefd=False) as stream:
                payload(stream)
        else:
            write_whole(handle, payload)
        if exact_mode is not None:
            os.fchmod(handle, exact_mode)
        os.fsync(handle)
    finally:
        os.close(handle)


def _unlink(staged, directory):
    try:
        os.unlink(staged, **_at(directory))
    except FileNotFoundError:
        pass


def _at(directory, *names):
    """The `dir_fd` keywords for a held directory, and none for a path, so a
    plain-path act is the plain call."""
    return {} if directory is None else {name: directory for name in names or ("dir_fd",)}


def replace(place, payload, *, mode, directory=None, exact_mode=None):
    """Make `place` hold exactly `payload`, durably and atomically; returns `place`.

    `place` is a path, or with `directory` (a held directory descriptor) a NAME
    relative to it. `payload` is bytes, or a callable that writes into the binary
    stream it is given (an archive, a bounded copy, a validating sink).

    `mode` is the creation mode, filtered by the process umask as `os.open`'s is.
    `exact_mode`, when given, is set on the written descriptor after the last
    byte and before the sync, so the file becomes readable exactly when it is
    complete and the umask cannot change it.

    The staging name is UNIQUE (pid, sequence, random) and created exclusively
    and no-follow: a link there is refused, never written through, and two
    writers never share one file -- so neither can publish the other's partial
    bytes. A failure before the rename removes it; only a process death strands
    one, and `is_staging` names such leftovers."""
    target = os.fspath(place)
    staged = _staged_name(target)
    handle = _open_staged(staged, mode, directory)
    try:
        _fill(handle, payload, exact_mode)
        os.replace(staged, target, **_at(directory, "src_dir_fd", "dst_dir_fd"))
    except BaseException:
        _unlink(staged, directory)
        raise
    sync_directory(_parent(target, directory))
    return place


def create(place, payload, *, mode, directory=None, exact_mode=None):
    """Publish `payload` at `place` ONCE, durably: staged and synced exactly as
    `replace` does, then LINKED to the final name, which never replaces an
    existing entry -- `FileExistsError` then, with nothing changed. The staging
    name is always removed. Returns `place`."""
    target = os.fspath(place)
    staged = _staged_name(target)
    handle = _open_staged(staged, mode, directory)
    try:
        _fill(handle, payload, exact_mode)
        os.link(staged, target, **_at(directory, "src_dir_fd", "dst_dir_fd"), follow_symlinks=False)
    except BaseException:
        _unlink(staged, directory)
        raise
    # PUBLISHED: the final name now exists, so the directory is synced whatever
    # removing the second (staging) name does; a failed removal leaves only a
    # leftover `is_staging` names, never an unsynced publication.
    try:
        _unlink(staged, directory)
    except OSError:
        pass
    sync_directory(_parent(target, directory))
    return place


def move(source, target, *, source_directory=None, target_directory=None):
    """Rename an already complete and synced FILE `source` over `target`, then
    sync the target directory and, when it differs, the source directory.
    Names are relative to the held descriptors when given."""
    os.replace(source, target, **_at(source_directory, "src_dir_fd"), **_at(target_directory, "dst_dir_fd"))
    after = _parent(target, target_directory)
    sync_directory(after)
    before = _parent(source, source_directory)
    if before != after:
        sync_directory(before)
    return target
