"""06O rule A (DESIGN SEC-7): Baton's one fixed environment for host Git.

Host Git opens only repositories Baton made (its line repositories, its
exports and private stores, the owner's target and nominated source), and it
runs with no system or global configuration and a HOME no worker can have
written: a `.gitconfig`, hook, filter or credential helper planted anywhere
cannot become host configuration. Nothing here opens `/dev/null` (a sandboxed
reader may not), so the global file is a path that cannot exist.
"""
import os

FIXED = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null/gitconfig",
         "HOME": "/dev/null", "XDG_CONFIG_HOME": "/dev/null",
         "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


def environment(**extra):
    """The fixed environment (plus `extra`, e.g. GIT_OPTIONAL_LOCKS="0")."""
    return dict(FIXED, PATH=os.environ.get("PATH") or os.defpath, **extra)


def is_git(argv):
    """Whether `argv` runs Git (directly, or under `env` as `closed_vector` does)."""
    words = [str(one) for one in (argv or ())]
    if words and os.path.basename(words[0]) == "env":
        words = [one for one in words[1:] if "=" not in one][:1]
    return bool(words) and os.path.basename(words[0]) == "git"


def environment_for(argv):
    """The fixed environment for a Git argv; `None` (inherited) for any other
    program a shared runner executes, such as a configured required test."""
    return environment() if is_git(argv) else None


def _identities(path):
    """The real path of `path` and the (device, inode) of it and every
    existing ancestor; a missing path answers its real path only."""
    real = os.path.realpath(path)
    chain, here = set(), real
    while True:
        try:
            held = os.stat(here)
            chain.add((held.st_dev, held.st_ino))
        except OSError:
            pass
        parent = os.path.dirname(here)
        if parent == here:
            return real, chain
        here = parent


def _own_identity(path):
    try:
        held = os.stat(os.path.realpath(path))
    except OSError:
        return None
    return (held.st_dev, held.st_ino)


def shared_storage(place, others):
    """06O rule A: physical isolation, proved BEFORE host Git opens `place`.

    Reads only the file system. Answers `(what, path)` for the first of
    `others` (pairs of what/path; a `None` path is skipped) that `place` is,
    contains or sits inside -- by real path or by the (device, inode) of the
    directory and its ancestors, so a symlink, a bind mount or another name
    is caught -- or `("a symbolic link", place)` when `place` itself is a link.
    `None` when `place` is physically distinct from all of them.
    """
    mine, my_chain = _identities(place)
    me = _own_identity(place)
    for what, other in others:
        if other is None:
            continue
        theirs, their_chain = _identities(other)
        them = _own_identity(other)
        if mine == theirs or mine.startswith(theirs.rstrip(os.sep) + os.sep) \
                or theirs.startswith(mine.rstrip(os.sep) + os.sep) \
                or (me is not None and me in their_chain) or (them is not None and them in my_chain):
            return (what, other)
    if os.path.islink(place):
        # Distinct from all of them, but a name that can be re-pointed later.
        return ("a symbolic link", place)
    return None
