"""This process's open descriptors, for leak checks, with or without /proc.

Work 03Q: where `/proc` is denied (a stricter confinement than the round-3
"deny credentials only" boundary, or a hidepid mount), a leak check that lists
`/proc/self/fd` fails before it checks anything.
These helpers keep the `/proc` reading where it is allowed and otherwise
probe every descriptor number below the open-file limit with `fstat`,
comparing file identity (device and inode) instead of a resolved path. They
answer the same question either way; none of them guesses.
"""
import os
import resource


def _numbers():
    """Every open descriptor number of this process."""
    try:
        return [int(name) for name in os.listdir("/proc/self/fd")]
    except PermissionError:
        pass
    soft, _hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    limit = soft if 0 < soft <= 1 << 20 else 1 << 16
    found = []
    for number in range(limit):
        try:
            os.fstat(number)
        except OSError:
            continue
        found.append(number)
    return found


def count():
    """How many descriptors this process holds open."""
    return len(_numbers())


def _identities(numbers):
    for number in numbers:
        try:
            held = os.fstat(number)
        except OSError:
            continue
        yield held.st_dev, held.st_ino


def open_to(path):
    """How many of this process's descriptors are open on `path`'s file."""
    try:
        named = os.stat(path)
    except FileNotFoundError:
        return 0  # nothing can be open on a file that does not exist
    target = (named.st_dev, named.st_ino)
    return sum(1 for identity in _identities(_numbers()) if identity == target)


def open_below(root):
    """How many of this process's descriptors are open on `root` or anything in it."""
    inside = set()
    for directory, names, files in os.walk(root):
        for name in (directory, *(os.path.join(directory, one) for one in names + files)):
            try:
                found = os.lstat(name)
            except OSError:
                continue
            inside.add((found.st_dev, found.st_ino))
    return sum(1 for identity in _identities(_numbers()) if identity in inside)
