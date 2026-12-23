"""06O rule A (DESIGN SEC-7): Baton's one fixed environment for host Git.

Host Git opens only repositories Baton made (its line repositories, its
exports and private stores, the owner's target and nominated source), and it
runs with no system or global configuration and a HOME no worker can have
written: a `.gitconfig`, hook, filter or credential helper planted anywhere
cannot become host configuration. Nothing here opens `/dev/null` (a sandboxed
reader may not), so the global file is a path that cannot exist.
"""
import os
import re

FIXED = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null/gitconfig",
         "HOME": "/dev/null", "XDG_CONFIG_HOME": "/dev/null",
         "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


def environment(**extra):
    """The fixed environment (plus `extra`, e.g. GIT_OPTIONAL_LOCKS="0")."""
    return dict(FIXED, PATH=os.environ.get("PATH") or os.defpath, **extra)


def is_git(argv):
    """Whether `argv` runs Git: a host_git `Command`, or a raw argv (directly,
    or under `env`) that a not-yet-routed module still builds (07C REMAINING)."""
    if isinstance(argv, Command):
        return True
    words = [str(one) for one in (argv or ())]
    if words and os.path.basename(words[0]) == "env":
        words = [one for one in words[1:] if "=" not in one and not one.startswith("-")][:1]
    return bool(words) and os.path.basename(words[0]) == "git"


class Refused(ValueError):
    """07C: the repository is not the kind its caller named; no Git ran."""


# 07C (owner rule 2026-12-18; round 3: by construction): THIS IS THE ONLY
# MODULE THAT BUILDS OR SPAWNS A GIT COMMAND (`tests/manager/
# test_source_boundary.py` HostGitIsTheOnlyGitSpawner). Every call names its
# repository's KIND -- nothing is inferred from what is on disk -- and the
# builders return a `Command` that only this module can make; `run`, `spawn`
# and `run_at` accept nothing else, so no argv SHAPE is ever trusted. Every kind
# sets GIT_CEILING_DIRECTORIES to the target's parent: Git never looks above the
# target. Checked once, when the command is built.

_KEY = object()


class Command:
    """One Git command host_git built: its kind, words, pinned environment and
    working directory. Opaque: not iterable, not indexable, not buildable
    outside this module; `argv` and `env` are for reading only."""
    __slots__ = ("kind", "argv", "env", "cwd")

    def __init__(self, key, kind, argv, env, cwd):
        if key is not _KEY:
            raise TypeError("only baton_v12.host_git builds a Git Command")
        for name, value in (("kind", kind), ("argv", tuple(argv)), ("env", tuple(sorted(env.items()))), ("cwd", cwd)):
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        raise AttributeError("a host_git Command is immutable")

    def __eq__(self, other):
        return isinstance(other, Command) and (self.kind, self.argv, self.env, self.cwd) == \
            (other.kind, other.argv, other.env, other.cwd)

    def __hash__(self):
        return hash((self.kind, self.argv, self.env, self.cwd))

    def __repr__(self):
        return f"host_git.Command({self.kind}: {' '.join(self.argv)})"


def _ceiling(place):
    return os.path.dirname(os.path.realpath(place))


_HELD = re.compile(r"/proc/(self|[0-9]+)/fd/[0-9]+")


def _directory(place, what):
    """An absolute directory of its own; a held descriptor's `/proc/.../fd/N`
    name is that directory (the kernel's link to an open inode, not a name a
    writer can re-point)."""
    if not isinstance(place, str) or not os.path.isabs(place):
        raise Refused(f"{what} is an absolute path")
    if (os.path.islink(place) and not _HELD.fullmatch(place)) or not os.path.isdir(place):
        raise Refused(f"{what} {place} is not a directory of its own")
    return place


def _words(args):
    if not all(isinstance(one, str) for one in args):
        raise Refused("a Git command's words are strings")
    return args


def worktree(repository, *args):
    """A repository Baton made with a worktree (its line repositories and
    workspaces, judgment snapshots): GIT_DIR=<repo>/.git, GIT_WORK_TREE=<repo>,
    cwd <repo>. `.git` must be a real directory -- not a gitfile, not a link --
    or this refuses; it is never opened bare (its root can hold a worker's
    files) and never left to discovery."""
    _directory(repository, "the repository")
    git_dir = os.path.join(repository, ".git")
    if os.path.islink(git_dir) or not os.path.isdir(git_dir):
        raise Refused(f"the repository {repository} has no .git directory of its own; "
                      "host Git never opens another repository in its place")
    return Command(_KEY, "worktree", ("git", "-C", repository, *_words(args)),
                   {"GIT_DIR": git_dir, "GIT_WORK_TREE": repository,
                    "GIT_CEILING_DIRECTORIES": _ceiling(repository)}, repository)


def beside(repository, work_tree, *args):
    """09A (DESIGN FILE-3): Baton's own worktree repository read AGAINST a
    worker-written work tree: GIT_DIR=<repository>/.git (a real directory, as
    `worktree` requires), GIT_WORK_TREE=<work_tree>, cwd <work_tree>. Only for
    asking Baton's Git which of that tree's paths its .gitignore rules exclude:
    the work tree's own `.git` is never opened (GIT_DIR is Baton's)."""
    worktree(repository)
    _directory(work_tree, "the work tree")
    return Command(_KEY, "beside", ("git", "-C", work_tree, *_words(args)),
                   {"GIT_DIR": os.path.join(repository, ".git"), "GIT_WORK_TREE": work_tree,
                    "GIT_CEILING_DIRECTORIES": _ceiling(work_tree)}, work_tree)


def bare(store, *args):
    """A store Baton itself created bare (`fresh("init", "--bare", ...)`):
    GIT_DIR=<store>, cwd <store>."""
    _directory(store, "the bare store")
    return Command(_KEY, "bare", ("git", "-C", store, *_words(args)),
                   {"GIT_DIR": store, "GIT_CEILING_DIRECTORIES": _ceiling(store)}, store)


def owner(repository, *args):
    """The owner-named repository (`--repository`, the owner's target, the
    development checkout): it may be bare or have a gitfile, so Git finds it AT
    the directory itself and never above it."""
    if not isinstance(repository, str) or not os.path.isdir(repository):
        raise Refused(f"the repository {repository} is not a directory")
    repository = os.path.abspath(repository)
    return Command(_KEY, "owner", ("git", "-C", repository, *_words(args)),
                   {"GIT_CEILING_DIRECTORIES": _ceiling(repository)}, repository)


def fresh(*args):
    """`init` or `clone` only: they make the repository they name."""
    words, index, place = list(_words(args)), 0, None
    while index < len(words) and words[index].startswith("-"):
        if words[index] == "-C":
            place = words[index + 1]
        index += 2 if words[index] in ("-C", "-c") else 1
    if index >= len(words) or words[index] not in ("init", "clone"):
        raise Refused("fresh() runs only git init or git clone")
    return Command(_KEY, "fresh", ("git", *words),
                   {"GIT_CEILING_DIRECTORIES": _ceiling(os.path.abspath(place or words[-1]))}, None)


def here(*args, bare=False):
    """The repository a DESCRIPTOR names; it runs only through `run_at`. A
    worktree repository by default; `bare=True` for a store Baton made bare."""
    return Command(_KEY, "here-bare" if bare else "here", ("git", *_words(args)),
                   {"GIT_DIR": "."} if bare else {"GIT_DIR": ".git", "GIT_WORK_TREE": "."}, None)


READ = {"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"}


def _spawnable(command, options):
    if not isinstance(command, Command):
        raise Refused("host Git runs only a host_git Command, never an argv")
    if command.kind.startswith("here"):
        raise Refused("a descriptor's command runs only through host_git.run_at")
    if {"env", "cwd", "args", "executable", "pass_fds"} & set(options):
        raise Refused("a host_git Command carries its own environment and directory")


def run(command, *, extra=None, **options):
    """Run one `worktree`/`bare`/`owner`/`fresh` Command under the fixed
    environment plus its pins (and `extra`, e.g. `READ`). `options` are
    subprocess.run's (capture_output, input, timeout, check, text)."""
    import subprocess
    _spawnable(command, options)
    return subprocess.run(list(command.argv), env=environment(**dict(command.env), **(extra or {})),
                          cwd=command.cwd, **options)


def spawn(command, *, prefix=(), extra=None, **options):
    """`run`, as a Popen, under a launcher `prefix` that `exec`s its operands
    (the journalled restoration gate)."""
    import subprocess
    _spawnable(command, options)
    return subprocess.Popen([*prefix, *command.argv], env=environment(**dict(command.env), **(extra or {})),
                            cwd=command.cwd, **options)


def answer(command, *, extra=READ, timeout=120, refuse=None, exact=False, status=False, input=None):
    """THE ONE "run a host Git command and read its answer" helper (07S round 2; formerly
    `job_finish._git` and `ordinary_proof._git`, which were this code twice): `run` the Command
    (with `extra`, a read's `READ` by default) and answer its stripped stdout, or None when Git
    exits non-zero or the repository is not the Command's kind (`Refused`). With `refuse` (an
    exception class), a failure -- or Git that cannot be started -- raises
    `refuse("<argv> failed: <stderr tail>")` instead. `exact`: only the one trailing newline Git
    ends a line with is removed and bytes that are not UTF-8 are kept (`surrogateescape`), so a
    recorded path names exactly the directory it recorded. `status` (07S round 5): answer
    `(exit status, text)` -- stdout on success, the stderr tail otherwise, `(None, why)` when the
    Command is refused -- so a caller can tell Git's "no such ref" (1) from "not a repository" (128).
    `input` (09A): bytes for the command's stdin (`check-ignore --stdin`)."""
    try:
        done = run(command, extra=extra, capture_output=True, timeout=timeout, input=input)
    except (Refused, OSError) as failure:
        if status and isinstance(failure, Refused):
            return None, str(failure)
        if refuse is None and isinstance(failure, Refused):
            return None
        if refuse is None:
            raise
        raise refuse(" ".join(command.argv) + " could not run (" + type(failure).__name__ + ": " + str(failure) + ")")
    if done.returncode == 0:
        said = done.stdout.decode("utf-8", "surrogateescape" if exact else "replace")
        said = (said[:-1] if said.endswith("\n") else said) if exact else said.strip()
        return (0, said) if status else said
    failed = (done.stderr or done.stdout or b"").decode("utf-8", "replace").strip()[-600:]
    if status:
        return done.returncode, failed
    if refuse is None:
        return None
    said = failed
    raise refuse(" ".join(command.argv) + " failed: " + said)


def run_at(command, directory, *, extra=None, **options):
    """Run one `here` Command in the repository open as `directory` (a
    descriptor): a worktree's `.git` must be a real directory, checked through
    the descriptor (a bare store is opened as itself); the ceiling is the
    descriptor's parent."""
    import stat
    import subprocess
    if not isinstance(command, Command) or not command.kind.startswith("here"):
        raise Refused("run_at runs only a host_git.here Command")
    if {"env", "cwd", "args", "executable", "pass_fds"} & set(options):
        raise Refused("a host_git Command carries its own environment and directory")
    if command.kind == "here":
        try:
            held = os.stat(".git", dir_fd=directory, follow_symlinks=False)
        except OSError:
            held = None
        if held is None or not stat.S_ISDIR(held.st_mode):
            raise Refused("the repository open here has no .git directory of its own; "
                          "host Git never opens another repository in its place")
    place = f"/proc/self/fd/{directory}"
    return subprocess.run(list(command.argv), cwd=place, pass_fds=(directory,),
                          env=environment(**dict(command.env), GIT_CEILING_DIRECTORIES=os.path.dirname(os.readlink(place)),
                                          **(extra or {})), **options)


def environment_for(argv):
    """The fixed environment for a raw Git argv a not-yet-routed module still
    builds; `None` (inherited) for any other program a shared runner executes,
    such as a configured required test. A host_git `Command` is never given an
    environment here: it runs only through `run`/`spawn`/`run_at`."""
    if isinstance(argv, Command):
        raise Refused("a host_git Command runs only through host_git.run")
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
