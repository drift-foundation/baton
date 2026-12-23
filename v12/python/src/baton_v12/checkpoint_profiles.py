"""Profile-owned immutable review checkpoints.

W71918 keeps Git out of the generic review-cycle manager.  This module owns
the exact Git commands and turns their bounded answers into opaque checkpoint
evidence.  A deployment supplies the command runner; the manager sees only
``materialize``, ``freeze`` and ``validate`` capabilities and never an argv.

The first checkout is the one materialization of a development line.  Later
correction rounds reuse it.  A checkpoint is a retained ref to the exact commit
and tree, not a copy of the worktree and not the mutable checkout pathname.

06O, owner design 2026-12-17 (DESIGN "Worker results are files"): HOST GIT
ONLY EVER OPENS REPOSITORIES BATON CREATED AND NO WORKER EVER WROTE. A
development line has two directories under its 0700 line home: the mounted
workspace (`checkout`, the line path every record names) and Baton's own line
repository (`baton-line`), which is never mounted. Every Git act of this
profile on a line runs on Baton's repository. Before a turn Baton fills the
workspace with the commit's files plus a fresh Baton-made `.git` holding that
commit (`deliver`), and never reads that `.git` back. After Docker says the
runtime stopped Baton copies the workspace files into its own repository
without following links, keeps the worker's `.git` only as an opaque tarball,
and commits one commit attributed to the vendor model (`capture`).
"""

import contextlib
import contextvars
import errno
import fnmatch
import os
import re
import shutil
import stat
import tarfile
import tempfile

from . import durable, host_git
from .contracts import digest
from .source_profiles.checkout import (GIT_PROFILE, ProfileRefusal,
                                       check_declared_base, clone_vector,
                                       detach_vector, verify_vector)

__all__ = ["GitCheckpointProfile", "attributed", "checkpoint_ref",
           "clean_vector", "copy_result", "diff_vector", "is_line_workspace",
           "line_repository", "reset_vector", "status_vector", "tree_vector",
           "update_ref_vector"]

# The review-line layout (`review_cycles.LINE_HOME`/`_line_place`): a line's
# workspace is `<storage>/.baton-review-lines/<line id>/checkout`.
LINE_HOME = ".baton-review-lines"
LINE_CHECKOUT = "checkout"
# Baton's own repository beside it, in the same 0700 line home. Never mounted.
LINE_REPOSITORY = "baton-line"
# The worker's `.git` from each captured turn, as opaque tarballs.
WORKER_GIT_EVIDENCE = "worker-git"
# 06O rule E: present beside Baton's repository while a refill of the
# workspace is in progress. A capture that finds it finishes the refill from
# Baton's commit and records nothing from a half-emptied workspace.
REFILLING = "refilling"
# Batch D: the marker's second line when the refill is a restoration's.
RESTORING = "restore"


def _restoring(marker):
    """Whether the refill marker `marker` is a restoration's (batch D)."""
    try:
        with open(marker, encoding="utf-8") as note:
            return RESTORING in note.read().split()
    except OSError:
        # Unreadable: treated as a restoration, which leaves the workspace
        # alone; its owner rewrites the marker when it finishes.
        return True
COMMITTER = ("Baton", "baton@baton.invalid")

# The worker protocol's own names in a workspace, never candidate content:
# the completion envelope, its staging name and the manager's result roots
# (`claude_agent._reserved`). The attempt's declared output paths join them.
PROTOCOL_RESERVED = ("output.json", "output.json.publishing", "result-*")

_ATTRIBUTION = contextvars.ContextVar("baton_turn_attribution", default=None)


def is_line_workspace(place):
    """Whether `place` is a development line's mounted workspace."""
    return (type(place) is str and os.path.basename(place) == LINE_CHECKOUT
            and os.path.basename(os.path.dirname(os.path.dirname(place))) == LINE_HOME)


def line_repository(workspace):
    """Baton's own repository for the line whose workspace is `workspace`."""
    if not is_line_workspace(workspace):
        raise ProfileRefusal("only a development line's workspace has a Baton line repository")
    return os.path.join(os.path.dirname(workspace), LINE_REPOSITORY)


def baton_made(place):
    """Whether line path `place` has Baton's own repository (06O): a line
    made before Baton captured each turn has none, and nothing on it is
    trusted as a candidate."""
    return type(place) is str and is_line_workspace(place) and os.path.isdir(line_repository(place))


def _own(place):
    """The repository host Git may open for `place`: Baton's, for a line.

    06O rule D: a line whose Baton repository does not exist (created before
    Baton captured each turn, or removed) is refused with its fix; host Git
    never falls back to the worker's checkout."""
    if not is_line_workspace(place):
        return place
    repository = line_repository(place)
    if not os.path.isdir(repository):
        from .job_manager.job_archive import step
        raise ProfileRefusal(
            "this line has no Baton-made repository (it predates Baton capturing each turn, or the "
            "repository is missing), so nothing on it is verified, integrated or published. Fix: cancel "
            "the Run with " + step("cancel", job="JOB", run="RUN") + ", then re-run the Job with "
            + step("replace", job="JOB", run="RUN") + ", which starts the new Run fresh from the Job's original base")
    return repository


@contextlib.contextmanager
def attributed(attribution):
    """Name, from Baton's own records, whom the turns captured here are by.

    `attribution` is `{"job", "run", "vendor", "model", "level"}` (any may be
    None) and never comes from a worker's output. No worker name and no
    account: those stay in Baton's records.
    """
    token = _ATTRIBUTION.set(dict(attribution) if attribution else None)
    try:
        yield
    finally:
        _ATTRIBUTION.reset(token)


# Baton's fixed configuration words. The fixed environment (no system or global
# config, so a filter, driver or hook a worker's `.gitattributes` names is
# defined nowhere) is host_git's own and applies to every Command it runs.
_CLOSED = ("-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
           "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false",
           "-c", "gc.auto=0", "-c", "maintenance.auto=false",
           "-c", "advice.detachedHead=false")


def _turn_ref(turn):
    """`refs/baton/turns/<attempt id>`: where a turn's captured head is pinned."""
    if type(turn) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", turn) or ".." in turn \
            or turn.endswith((".lock", ".")):
        raise ProfileRefusal("a turn pin names one attempt id")
    return "refs/baton/turns/" + turn


def _worktree(repository, *argv):
    """07C: one Git argv on a WORKTREE repository Baton made (its line
    repository or workspace), built by `host_git.worktree`: pinned to its own
    real `.git` directory, refused when there is none."""
    from . import host_git
    try:
        return host_git.worktree(repository, *argv)
    except host_git.Refused as refused:
        raise ProfileRefusal(str(refused)) from None


def closed_vector(repository, *argv):
    """One Git command on a WORKTREE repository Baton made, under Baton's fixed
    config (07C: `_worktree`; `init` alone is `host_git.fresh`). The fixed
    environment is host_git's own; the config words travel in the command."""
    from . import host_git
    if argv[:1] == ("init",):
        return host_git.fresh(*_CLOSED, "-C", repository, *argv)
    return _worktree(repository, *_CLOSED, *argv)


def _remove_tree(place):
    """Remove one directory tree without following links, even read-only ones."""
    os.chmod(place, stat.S_IMODE(os.lstat(place).st_mode) | stat.S_IRWXU)
    for root, directories, _files in os.walk(place, followlinks=False):
        for name in directories:
            child = os.path.join(root, name)
            found = os.lstat(child)
            if stat.S_ISDIR(found.st_mode):
                os.chmod(child, stat.S_IMODE(found.st_mode) | stat.S_IRWXU)
    shutil.rmtree(place)


def _empty(directory, keep=()):
    """Remove every entry of `directory` except `keep` (names or patterns)."""
    for name in os.listdir(directory):
        if any(fnmatch.fnmatchcase(name, one) for one in keep):
            continue
        place = os.path.join(directory, name)
        if stat.S_ISDIR(os.lstat(place).st_mode):
            _remove_tree(place)
        else:
            os.unlink(place)


def ignored_paths(workspace):
    """09A (DESIGN FILE-3): THE ONE answer to "which of this line workspace's
    paths do its .gitignore rules exclude", as Git interprets them.

    Asked of BATON'S OWN Git (`host_git.beside`: Baton's line repository as
    GIT_DIR, the workspace as the work tree, Baton's fixed config), never the
    worker's `.git`. The workspace's own `.gitignore` files at every depth,
    negations included, decide; a path Baton's commit tracks is never ignored.
    A wholly ignored directory is one entry ending in `/` and Git does not
    descend into it. The worker protocol's reserved outputs at the root are
    never answered as ignored (they are read by sealing), and neither is a
    `.gitignore` file (review r1 item 3: capture copies every one, so staging
    in Baton's repository reads the same rules this answer was made from).

    AN EMBEDDED REPOSITORY (a directory holding its own `.git`) is a directory
    Git's listing does not enter; capture copies it as plain files (its `.git`
    skipped). Review r1/r2 item 1: its entries are asked of the same Git, the
    same work tree and so the same rules (the line root's and every nested
    `.gitignore`), level by level with `check-ignore`; an ignored directory is
    not entered, one holding a path Baton's commit tracks is entered instead.

    Answers a frozenset of workspace-relative paths; an empty one when the
    workspace has no Baton line repository or Git cannot answer, which is the
    behaviour before 09A (everything counted and copied), never a dead end.
    Every walk that counts or copies a line's files skips exactly these
    (`copied`).
    """
    if not baton_made(workspace) or os.path.islink(workspace) or not os.path.isdir(workspace):
        return frozenset()
    repository = line_repository(workspace)

    def git(*words, given=None):
        try:
            command = host_git.beside(repository, workspace, *_CLOSED, *words, "-z")
        except host_git.Refused:
            return None
        code, said = host_git.answer(command, exact=True, timeout=600, status=True, input=given)
        if code == 1 and words[0] == "check-ignore":
            return []
        if code != 0:
            return None
        return [one for one in said.split("\0") if one and ".." not in one.split("/") and not one.startswith("/")]

    found = git("ls-files", "--others", "--ignored", "--exclude-standard", "--directory")
    others = git("ls-files", "--others", "--exclude-standard")
    if found is None or others is None:
        return frozenset()
    found = set(found)
    level = [one for one in others if one.endswith("/") and _embedded(workspace, one)]
    held = None
    for _depth in range(_EMBEDDED_DEPTH):
        if not level:
            break
        if held is None:
            tracked = git("ls-files", "--cached") or []
            held = {one[:index + 1] for one in tracked for index, ch in enumerate(one) if ch == "/"}
        entries = []
        for directory in level:
            with contextlib.suppress(OSError), os.scandir(os.path.join(workspace, directory)) as listing:
                entries.extend(directory + one.name + ("/" if one.is_dir(follow_symlinks=False) else "")
                               for one in listing if one.name != ".git")
        if len(entries) > _EMBEDDED_ENTRIES:
            break
        asked = git("check-ignore", "--stdin", given=("\0".join(entries) + "\0").encode("utf-8", "surrogateescape"))
        if asked is None:
            break
        hit = set(asked) - held
        found |= hit
        level = [one for one in entries if one.endswith("/") and one not in hit]
    return frozenset(one for one in found if one.rstrip("/").rsplit("/", 1)[-1] != ".gitignore" and not any(
        fnmatch.fnmatchcase(one.rstrip("/").split("/", 1)[0], reserved) for reserved in PROTOCOL_RESERVED))


# 09A: bounds on asking about embedded repositories; past either, the rest is
# simply counted and copied (the behaviour before 09A), never refused here.
_EMBEDDED_DEPTH = 64
_EMBEDDED_ENTRIES = 200_000


def _embedded(workspace, directory):
    """Whether workspace-relative `directory` (ending in `/`) holds its own `.git`."""
    place = os.path.join(workspace, directory.rstrip("/"))
    return not os.path.islink(place) and os.path.lexists(os.path.join(place, ".git"))


# 09A review r2 item 2: the attempt protocol's declared output paths this
# profile reserves (`reserved`), recorded inside Baton's own `.git` at every
# delivery, so the workspace proofs count by the same reservations capture
# copies by. Never in a worktree, never mounted.
RESERVATIONS = "baton-reserved"


def _reservations(repository):
    return os.path.join(repository, ".git", RESERVATIONS)


def line_reserved(workspace):
    """The reserved output paths recorded for line `workspace` at its last
    delivery (`GitCheckpointProfile.deliver`); empty when none is recorded
    (a line delivered before 09A: its declared outputs are then counted)."""
    if not baton_made(workspace):
        return frozenset()
    try:
        with open(_reservations(line_repository(workspace)), "rb") as held:
            said = held.read(1 << 20).decode("utf-8", "surrogateescape")
    except OSError:
        return frozenset()
    return frozenset(one for one in said.split("\0") if one)


def is_ignored(ignored, relative, directory):
    """Whether workspace-relative `relative` (a directory when `directory`) is
    in `ignored`, the set `ignored_paths` answered."""
    return (relative + "/" if directory else relative) in ignored


def copied(relative, mode, *, reserved=(), ignored=frozenset()):
    """09A review r1 item 2: THE ONE rule for whether capture copies the
    workspace entry `relative` (its `lstat` mode `mode`): not a `.git` entry at
    any depth, not a protocol-reserved output at the root nor a `reserved`
    path, a regular file, link or directory, and not in `ignored`
    (`ignored_paths`). `copy_result` copies exactly these; the workspace
    proofs count exactly these against the ceilings."""
    name = relative.rsplit("/", 1)[-1]
    if name == ".git" or relative in reserved or ("/" not in relative and any(
            fnmatch.fnmatchcase(name, one) for one in PROTOCOL_RESERVED)):
        return False
    if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode)):
        return False
    return not (ignored and is_ignored(ignored, relative, stat.S_ISDIR(mode)))


def copy_result(source, destination, *, reserved=(), ignored=frozenset()):
    """Copy a stopped worker's workspace into `destination`, as data.

    Regular files with their executable bit; symlinks as links, never
    followed; directories recursively through no-follow descriptors. Every
    `.git` entry, at any depth, is skipped (a nested one would make host Git
    open it as an embedded repository), and so is anything that is not a
    regular file, link or directory. The worker protocol's reserved outputs
    (`PROTOCOL_RESERVED` at the root, plus `reserved` relative paths) are not
    candidate files and are skipped, and so is every path in `ignored`
    (`ignored_paths`, 09A): an ignored directory is not entered. Answers the
    skipped special paths.
    """
    skipped = []
    exact = set(reserved)

    def walk(handle, into, prefix):
        for name in sorted(os.listdir(handle)):
            found = os.stat(name, dir_fd=handle, follow_symlinks=False)
            if not copied(prefix + name, found.st_mode, reserved=exact, ignored=ignored):
                if copied(prefix + name, stat.S_IFREG, reserved=exact, ignored=ignored):
                    skipped.append(prefix + name)
                continue
            target = os.path.join(into, name)
            if stat.S_ISLNK(found.st_mode):
                os.symlink(os.readlink(name, dir_fd=handle), target)
            elif stat.S_ISREG(found.st_mode):
                descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=handle)
                try:
                    opened = os.fstat(descriptor)
                    if not stat.S_ISREG(opened.st_mode) or opened.st_ino != found.st_ino:
                        raise ProfileRefusal(f"the worker's file {prefix + name!r} changed while it was copied")
                    mode = 0o755 if found.st_mode & 0o111 else 0o644
                    written = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
                    with os.fdopen(written, "wb") as out, os.fdopen(os.dup(descriptor), "rb") as given:
                        shutil.copyfileobj(given, out)
                finally:
                    os.close(descriptor)
            elif stat.S_ISDIR(found.st_mode):
                os.mkdir(target, 0o755)
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=handle)
                try:
                    walk(child, target, prefix + name + "/")
                finally:
                    os.close(child)

    root = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        walk(root, destination, "")
    finally:
        os.close(root)
    return skipped


def _relative_path(value):
    if type(value) is not str or not value or value.startswith("/") or ".." in value.split("/"):
        raise ProfileRefusal("a reserved output path is a relative path inside the workspace")
    return value.rstrip("/")


def _token(value):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip("-.") or "unknown"


def current_attribution():
    """The attribution `attributed` currently holds, or None."""
    return _ATTRIBUTION.get()


def turn_message(attribution, *, subject=None):
    """The commit message for one captured turn, from Baton's records only.

    The worker's own summary, when given, is quoted data and never a trailer.
    """
    held = attribution or {}
    model = held.get("model") or "unknown"
    lines = [subject or f"Run {held.get('run') or 'unknown'} turn by {model}", ""]
    summary = held.get("summary")
    if type(summary) is str and summary.strip():
        lines += ["Worker summary (quoted, as reported):"]
        lines += ["> " + one for one in summary.strip().splitlines()[:40]] + [""]
    for trailer, member in (("Baton-Job", "job"), ("Baton-Run", "run"),
                            ("Model-Vendor", "vendor"), ("Model", "model"),
                            ("Model-Level", "level")):
        lines.append(f"{trailer}: {_token(held.get(member) or 'unknown')}")
    return "\n".join(lines) + "\n"


def turn_author(attribution):
    """`<model> (<Vendor>)`, the official vendor model; never a worker name."""
    held = attribution or {}
    model, vendor = held.get("model"), held.get("vendor")
    if not model:
        return ("unattributed model", "unattributed@models.baton.invalid")
    name = f"{model} ({vendor})" if vendor else str(model)
    return (name, f"{_token(model)}@{_token(vendor or 'unknown').lower()}.models.baton.invalid")


def _path(place, what):
    if type(place) is not str or not place or not os.path.isabs(place):
        raise ProfileRefusal(f"{what} is an absolute non-empty path")
    if "\x00" in place or ".." in place.split("/") or ":" in place:
        raise ProfileRefusal(f"{what} is a canonical engine-safe path")
    if os.path.normpath(place) != place:
        raise ProfileRefusal(f"{what} has one canonical spelling")
    return place


def _identity(value, what):
    if type(value) is not str or not value or "/" in value or "\x00" in value:
        raise ProfileRefusal(f"{what} is non-empty opaque text without a slash")
    return value


def _reference(value):
    if (type(value) is not str or not value.startswith("refs/baton/checkpoints/")
            or "\x00" in value or ".." in value.split("/")
            or value.endswith("/") or value.startswith("-")):
        raise ProfileRefusal("a checkpoint reference is in the reserved Baton namespace")
    return value


def _revision(value, what):
    if (type(value) is not str or not value or "\x00" in value
            or value.startswith("-") or value.endswith("^{tree}")
            or value.endswith("^{commit}")):
        raise ProfileRefusal(f"{what} is one unambiguous Git revision")
    return value


def checkpoint_ref(line_id, revision):
    _identity(line_id, "a development line identity")
    if type(revision) is not int or type(revision) is bool or revision < 1:
        raise ProfileRefusal("a checkpoint revision is a positive integer")
    return f"refs/baton/checkpoints/{line_id}/{revision}"


def status_vector(repository):
    return _worktree(_path(repository, "a private line repository"),
            "status", "--porcelain=v1", "-z", "--untracked-files=all")


def tree_vector(repository, commit="HEAD"):
    return _worktree(_path(repository, "a private line repository"),
            "rev-parse", "--verify", f"{_revision(commit, 'a commit')}^{{tree}}")


def diff_vector(repository, base, head):
    return _worktree(_path(repository, "a private line repository"),
            "diff", "--name-only", "-z", "--no-renames",
            f"{check_declared_base(base)}..{check_declared_base(head)}")


def update_ref_vector(repository, reference, head):
    return _worktree(_path(repository, "a private line repository"),
            "update-ref", _reference(reference),
            check_declared_base(head))


def reset_vector(repository, head):
    """Put the tracked worktree and index back on one exact commit.

    W128692. `--hard` IS THE POINT AND IS ALSO THE WHOLE DANGER, so the operand
    is not a caller's string: `check_declared_base` admits one full object name
    and nothing else, which is what stops a revision expression, a ref name, a
    pathspec or a leading dash arriving here. The repository is the same
    `_path` every other vector in this module takes.

    IT WRITES NO OBJECT AND MOVES NO REF THIS MODULE RETAINS. `reset --hard`
    moves HEAD and the index; the checkpoint refs live under
    `refs/baton/checkpoints/` and are not HEAD, and no object is deleted --
    which is what makes a restore reversible in the only sense that matters
    here, that the checkpoint it restores to is still there afterwards.
    """
    return _worktree(_path(repository, "a private line repository"),
            "reset", "--hard", check_declared_base(head), "--")


def clean_vector(repository):
    """Remove the untracked scratch `reset --hard` deliberately leaves.

    `-x` INCLUDES IGNORED FILES, and that is the decision rather than an
    oversight: an abandoned worker's build output, virtualenv or editor state
    is exactly the uncommitted scratch this restore exists to discard, and a
    checkout that still carried it would not be the retained checkpoint's tree.

    `--` ENDS THE OPTIONS AND NO PATHSPEC FOLLOWS, so this is the whole
    nominated checkout and never a caller-chosen subtree. Git never removes
    `.git` itself, so the repository's objects and the retained checkpoint refs
    survive this by the tool's own rule rather than by one stated here.
    """
    return _worktree(_path(repository, "a private line repository"),
            "clean", "-f", "-d", "-x", "--")


class _HeldCheckout:
    """One nominated checkout, HELD AS AN OBJECT for as long as it is written.

    W128692 review 2026-09-09T16:04Z, and it is right that my previous cut was
    the same gap one boundary further along. Comparing `lstat` before and after
    the command is still a PATHNAME comparison: the interval between the check
    and the child's own resolution belongs to whoever can rename the directory,
    and the reviewer's runner replaced it in exactly that interval.

    SO THE OBJECT IS OPENED, NOT NAMED. An `O_DIRECTORY | O_NOFOLLOW` descriptor
    IS the checkout -- a rename cannot redirect it and a symlink cannot become
    it -- and the path handed to each command is derived FROM that descriptor
    immediately before the command runs. Substituting the original name no
    longer substitutes the target: the commands follow the object this profile
    was nominated over, wherever that object has been moved to.

    THE RUNNER CONTRACT IS UNCHANGED. It receives argv and nothing else, so the
    descriptor cannot cross into the child; what crosses is a path this process
    derives from the descriptor at the last possible moment and proves is still
    that same object. `/proc/self/fd` is what makes that derivation possible,
    and a platform without it is told exactly which capability is missing
    rather than quietly getting the weaker pathname behaviour.
    """

    def __init__(self, repository):
        if os.path.islink(repository):
            raise ProfileRefusal(
                "the private line repository is a directory of its own and "
                "not a link to one")
        try:
            self._fd = os.open(repository,
                               os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            raise ProfileRefusal(
                "the private line repository is a real directory this "
                "restore can hold open") from None
        try:
            status = os.fstat(self._fd)
        except OSError:
            os.close(self._fd)
            raise ProfileRefusal(
                "the private line repository could not be identified") from None
        self._identity = (status.st_dev, status.st_ino)

    def __enter__(self):
        return self

    def __exit__(self, *ended):
        os.close(self._fd)
        return False

    def place(self):
        """THE DESCRIPTOR ITSELF, as a path the child resolves to the object.

        Review 2026-09-09T16:16Z [P1]. My previous cut called `readlink` and
        handed the resulting NAME to the command -- which converts the binding
        back into exactly the thing it was meant to replace, and the child then
        resolved that name at its own leisure. A held descriptor that is only
        consulted before the command is not a binding.

        `/proc/<pid>/fd/<n>` IS THE BINDING, and the reviewer demonstrated it
        works in this deployment's argv-only runner: the child resolves the
        LIVE PARENT'S descriptor reference, so a rename or a symlink at the
        original name redirects nothing. The descriptor is held open for the
        whole restoration, which is what keeps that reference meaningful.

        AND ITS ABSENCE IS NAMED. A deployment without `/proc/<pid>/fd` cannot
        bind a command to an object through an argv-only runner at all, and is
        told exactly that rather than quietly given pathname behaviour.
        """
        place = f"/proc/{os.getpid()}/fd/{self._fd}"
        if not os.path.lexists(place):
            raise ProfileRefusal(
                "this deployment cannot address an open directory descriptor "
                "as a path, so a restore cannot bind its commands to the "
                "checkout it holds rather than to a name")
        try:
            status = os.stat(place)
        except OSError:
            raise ProfileRefusal(
                "the held private line repository could not be reached") from None
        if (status.st_dev, status.st_ino) != self._identity:
            raise ProfileRefusal(
                "the held private line repository now resolves to another "
                "object; a restore writes the exact checkout it was nominated "
                "over")
        return _path(place, "a private line repository")


class GitCheckpointProfile:
    """The Git profile as injected, bounded command capabilities.

    ``runner`` receives one tuple argv and returns exactly ``returncode``,
    ``stdout`` and ``stderr``.  stderr is used only in a local refusal and is
    never returned as checkpoint evidence.
    """

    name = GIT_PROFILE

    def __init__(self, runner, *, supplement=None, reserved=()):
        if not callable(runner):
            raise ProfileRefusal("a Git checkpoint profile needs a command runner")
        self._runner = runner
        # 06O: the deployment's declared output paths. They are the worker
        # protocol's own output in a line workspace, never candidate files.
        self._reserved = tuple(sorted({_relative_path(one) for one in reserved}))
        # THE SUPPLEMENT IS PROFILE CONFIGURATION, NOT LINE IDENTITY. W202663
        # owner212383/review212486: the approved direct-target finalization
        # delivers an accepted candidate into the deployment's DEDICATED
        # target repository, and deliberately not into the separate nominated
        # source -- so a next Job declaring that advanced base cloned a source
        # that does not hold it. The composition names the deployment's own
        # configured integration target here, at construction; `materialize`
        # reaches for it ONLY when the declared base is absent after the
        # source clone, fetching exactly that commit. `create_line`'s operands
        # and committed signature are untouched, so retries replay and
        # recovery resumes exactly as before.
        if supplement is not None:
            supplement = _path(supplement, "a supplement repository")
        self._supplement = supplement
        # W257624, review 2026-09-26T03:37:41Z: THE RESTORATION LAUNCH BOUNDARY, and it
        # is optional so every existing deployment and suite keeps today's behaviour.
        #
        # A restoration's external work can outlive the manager that started it, and a
        # runner that reports nothing until it returns cannot account for a manager
        # killed during the call. A launcher records the work BEFORE the child exists;
        # absent one, this profile claims no covered lifetime and the recovery that
        # depends on such an account holds rather than proceeding.
    def _run(self, argv, what, *, runner=None):
        # W257624, review 2026-09-26T03:46:49Z [P1]: THE RUNNER IS AN OPERAND, NEVER
        # INSTANCE STATE. A flag on this profile was shared between concurrent
        # restorations, so one invocation clearing it on its way out left another --
        # still active -- routing its remaining commands through the ordinary
        # UNRECORDED runner, and the account then covered nothing. Nothing about one
        # invocation is stored here; the runner travels down the call chain.
        # 07C: a host_git Command is handed over as itself (never as words).
        answer = (runner or self._runner)(argv if isinstance(argv, host_git.Command) else tuple(argv))
        if type(answer) is not dict or set(answer) != {
                "returncode", "stdout", "stderr"}:
            raise ProfileRefusal(
                f"the Git runner's {what} answer has the closed command-result shape")
        if type(answer["returncode"]) is not int or type(answer["returncode"]) is bool:
            raise ProfileRefusal(f"the Git runner's {what} status is an integer")
        if type(answer["stdout"]) is not str or type(answer["stderr"]) is not str:
            raise ProfileRefusal(f"the Git runner's {what} streams are text")
        if answer["returncode"] != 0:
            detail = answer["stderr"].strip()[:240]
            raise ProfileRefusal(f"Git {what} failed" +
                                 (f": {detail}" if detail else ""))
        return answer["stdout"]

    def _present(self, repository, base):
        """Whether the repository provably HOLDS this commit object.

        THE CLASSIFICATION IS COMPLETE, review212593 [R2]: `--verify
        --quiet` answers 0 for a resolvable commit and 1 for a SPECIFIC
        absence; every other status -- 128's fatal repository or query
        failure above all -- is neither, and treating it as absence
        permitted a fetch over an unanswerable clone and a false absence
        assertion afterwards. A query failure raises AS ITSELF, before any
        supplemental delivery. Every runner field is validated, exactly as
        `_run` validates them.
        """
        answer = self._runner((
            _worktree(repository, "rev-parse", "--verify", "--quiet",
             base + "^{commit}")))
        if type(answer) is not dict or set(answer) != {
                "returncode", "stdout", "stderr"}:
            raise ProfileRefusal(
                "the Git runner's object-presence answer has the closed "
                "command-result shape")
        if type(answer["returncode"]) is not int \
                or type(answer["returncode"]) is bool:
            raise ProfileRefusal(
                "the Git runner's object-presence status is an integer")
        if type(answer["stdout"]) is not str or type(answer["stderr"]) is not str:
            raise ProfileRefusal(
                "the Git runner's object-presence streams are text")
        if answer["returncode"] == 0:
            return True
        if answer["returncode"] == 1:
            return False
        detail = answer["stderr"].strip()[:240]
        raise ProfileRefusal(
            f"the object-presence query failed (exit {answer['returncode']}"
            + (f": {detail}" if detail else "")
            + "); this is not absence, and no supplemental delivery is "
              "attempted over a clone that cannot answer")

    def _head(self, repository, *, runner=None):
        found = self._run(_worktree(repository, "rev-parse", "--verify", "HEAD"), "HEAD verification",
                          runner=runner).strip()
        return check_declared_base(found)

    def _clean(self, repository, *, runner=None):
        if self._run(status_vector(repository), "clean-worktree check",
                     runner=runner) != "":
            raise ProfileRefusal(
                "a checkpoint freezes a clean committed candidate; the private "
                "line still has tracked or untracked worktree changes")

    def materialize(self, source, repository, declared_base):
        """Materialize a repository; for a line, Baton's own plus the workspace.

        06O: a line's checkout is the worker's mounted workspace. Baton's line
        repository beside it is cloned and placed on the declared base exactly
        as a checkout used to be, and the workspace is then filled from it
        (`deliver`). Any other repository is materialized as before.
        """
        if not is_line_workspace(repository):
            return self._materialized(source, repository, declared_base)
        workspace = _path(repository, "a development line workspace")
        answer = self._materialized(source, line_repository(workspace), declared_base)
        if not os.path.lexists(workspace):
            os.mkdir(workspace, 0o755)
        self.deliver(workspace)
        return answer

    def deliver(self, workspace, *, restore=False, runner=None):
        """Fill a line's workspace with Baton's current commit, as files.

        `restore=True` (the refill of a restoration; batch D merge of 06O with
        05K): the worker protocol's own outputs are emptied too, so a restored
        line carries nothing the abandoned turn left, as the earlier
        `clean -fdx` restore did; every command goes through the
        restoration's own `runner` (its launcher), so the whole restoration is
        journalled; and the refill marker names it a restoration, which only
        the restoration's owner finishes (`capture` leaves it alone).

        The workspace is emptied (it is reached only after its runtime has
        stopped, or before the first one starts), keeps its directory object,
        and receives the commit's files plus a fresh `.git` that Baton makes
        and that holds the commit. Nothing of what was there is read, and the
        new `.git` is never read back.
        """
        workspace = _path(workspace, "a development line workspace")
        repository = line_repository(workspace)
        if os.path.islink(workspace) or not os.path.isdir(workspace):
            raise ProfileRefusal("a line workspace is a directory of its own")
        self._clean(repository, runner=runner)
        head = self._head(repository, runner=runner)
        marker = os.path.join(os.path.dirname(repository), REFILLING)
        # Written whole or not at all (a sibling then a rename), so a reader
        # never meets a marker whose kind it cannot tell.
        durable.replace(marker, (head + "\n" + (RESTORING + "\n" if restore else "")).encode("utf-8"), mode=0o666)
        if os.path.isdir(os.path.join(repository, ".git")) and not os.path.islink(os.path.join(repository, ".git")):
            durable.replace(_reservations(repository), "\0".join(self._reserved).encode("utf-8", "surrogateescape"),
                            mode=0o600)
        # The worker protocol's own outputs (completion envelope, result roots,
        # declared outputs) are not candidate files and stay where the sealed
        # account and recovery read them, as they did in a persistent line.
        _empty(workspace, keep=() if restore else PROTOCOL_RESERVED + tuple(one.split("/")[0] for one in self._reserved))
        self._run(closed_vector(workspace, "init", "--quiet"), "fresh workspace repository", runner=runner)
        self._run(closed_vector(workspace, "fetch", "--quiet", "--no-tags", "--no-write-fetch-head",
                                repository, head), "fresh workspace commit", runner=runner)
        self._run(closed_vector(workspace, "checkout", "--quiet", "--detach", head),
                  "fresh workspace checkout", runner=runner)
        # The removal is made durable too: a marker resurrected by a power loss
        # would make the next capture refill over a completed turn (08E).
        os.unlink(marker)
        durable.sync_directory(os.path.dirname(marker))
        return head

    def capture(self, workspace, *, message=None, turn=None):
        """Commit a stopped worker's workspace files in Baton's repository.

        06O rule C: `turn` (an attempt id) PINS the capture. The first capture
        of that attempt records its head as `refs/baton/turns/<turn>` in
        Baton's repository; every later capture of the same attempt
        (settlement, unable retention, failed-input recovery) answers that
        head and never reads the workspace again, so an edit made after the
        turn was captured can never become its input or a second commit.

        Called only after Docker says the runtime stopped. The worker's `.git`
        (if any) is kept as an opaque tarball and never opened; its files are
        copied without following links (`copy_result`) into Baton's worktree,
        and Baton commits one commit with its fixed config: Author is the
        vendor model (`attributed`), Committer is Baton, the trailers come from
        Baton's records. A turn that changed nothing commits nothing. Answers
        the head.
        """
        workspace = _path(workspace, "a development line workspace")
        repository = line_repository(workspace)
        if os.path.islink(workspace) or not os.path.isdir(workspace):
            raise ProfileRefusal("a line workspace is a directory of its own")
        attribution = _ATTRIBUTION.get()
        marker = os.path.join(os.path.dirname(repository), REFILLING)
        if os.path.lexists(marker):
            pinned = self._turn_head(repository, turn)
            if _restoring(marker):
                # Batch D (06O x 05K): AN INTERRUPTED RESTORATION is finished
                # only by its owner (`restore_abandoned_correction`), under its
                # exclusion and after settlement proved the earlier execution
                # stopped. A capture neither reads nor rewrites the workspace
                # and commits nothing.
                return pinned if pinned is not None else self._head(repository)
            # 06O rule E: an interrupted refill. The workspace is part Baton's
            # commit and part emptied, never a turn's files: finish the refill
            # from Baton's commit and commit nothing.
            head = self.deliver(workspace)
            return pinned if pinned is not None else head
        pinned = self._turn_head(repository, turn)
        if pinned is not None:
            return pinned
        head = self._captured(workspace, repository, attribution, message, turn)
        if turn is not None:
            self._run(closed_vector(repository, "update-ref", _turn_ref(turn), head), "turn pin")
        return head

    def _turn_head(self, repository, turn):
        """The head pinned for attempt `turn`, or None (no turn, or not yet)."""
        if turn is None:
            return None
        found = self._runner((closed_vector(repository, "rev-parse", "--verify", "--quiet",
                                                 _turn_ref(turn) + "^{commit}")))
        if type(found) is not dict or found.get("returncode") not in (0, 1):
            raise ProfileRefusal("Baton's turn pin could not be read")
        return check_declared_base(found["stdout"].strip()) if found["returncode"] == 0 else None

    def _captured(self, workspace, repository, attribution, message, turn=None):
        before = self._head(repository)
        worker_git = os.path.join(workspace, ".git")
        evidence = os.path.join(os.path.dirname(repository), WORKER_GIT_EVIDENCE)
        # Batch D (06O x 05K): ONE ARCHIVE PER ATTEMPT. A capture of a turn
        # that is retried (a held restoration asks again every tick) reuses the
        # archive -- or the gap note -- its first try left.
        name = None if turn is None else f"turn-{_turn_ref(turn).rsplit('/', 1)[1]}.tar"
        kept = name is not None and any(os.path.lexists(os.path.join(evidence, one))
                                        for one in (name, name + ".incomplete"))
        if os.path.lexists(worker_git) and not kept:
            os.makedirs(evidence, 0o700, exist_ok=True)
            if name is None:
                name = f"{before}-{digest(attribution or {})[7:23]}.tar"
                # Evidence is never overwritten: a repeated capture keeps both.
                count = 1
                while os.path.lexists(os.path.join(evidence, name)):
                    count += 1
                    name = f"{before}-{digest(attribution or {})[7:23]}-{count}.tar"
            def archived(stream):
                # 09A review r2 concern: the ceilings no longer count `.git`,
                # so the evidence archive is bounded by the byte ceiling
                # itself; past it the gap is recorded below, never the turn.
                from .worker_manager import workspaces
                left = [workspaces.MAX_BYTES]

                def bounded(member):
                    left[0] -= member.size
                    if left[0] < 0:
                        raise OSError(errno.EFBIG, "the worker's .git exceeds the byte ceiling")
                    return member
                with tarfile.open(fileobj=stream, mode="w") as archive:
                    archive.add(worker_git, arcname=".git", recursive=True, filter=bounded)
            try:
                durable.replace(os.path.join(evidence, name), archived, mode=0o600)
            except OSError as failure:
                # Evidence is kept when it can be read; an unreadable worker
                # `.git` never blocks the turn's files. The gap is recorded
                # (the facility already removed its staging file).
                with open(os.path.join(evidence, name + ".incomplete"), "w") as note:
                    note.write(f"the worker's .git could not be archived: {type(failure).__name__}"
                               f"{' (' + failure.strerror + ')' if failure.strerror else ''}\n")
        _empty(repository, keep=(".git",))
        copy_result(workspace, repository, reserved=self._reserved, ignored=ignored_paths(workspace))
        self._run(closed_vector(repository, "add", "--all"), "turn staging")
        changed = self._runner((closed_vector(repository, "diff", "--cached", "--quiet")))
        if type(changed) is not dict or changed.get("returncode") not in (0, 1):
            raise ProfileRefusal("Baton's turn change check did not answer changed or unchanged")
        if changed["returncode"] == 0:
            self._clean(repository)
            return before
        author = turn_author(attribution)
        handle, message_file = tempfile.mkstemp(dir=os.path.dirname(repository), suffix=".message")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(turn_message(attribution, subject=message))
            self._run(closed_vector(repository, "-c", "user.name=" + COMMITTER[0],
                                    "-c", "user.email=" + COMMITTER[1], "commit", "--quiet",
                                    "--no-verify", "--author", f"{author[0]} <{author[1]}>",
                                    "--file", message_file), "turn commit")
        finally:
            os.unlink(message_file)
        self._clean(repository)
        return self._head(repository)

    def reviewed(self, workspace, head):
        """Note on Baton's commit `head` who accepted it (FILE-7).

        A Git note (`refs/notes/commits`) in Baton's line repository, so the
        commit and every recorded head stay as they are. The reviewer comes
        from `attributed` (Baton's records); re-noting replaces the note.
        """
        repository = line_repository(_path(workspace, "a development line workspace"))
        held = _ATTRIBUTION.get() or {}
        note = "Reviewed-by: " + ", ".join(
            f"{trailer}={_token(held.get(member) or 'unknown')}"
            for trailer, member in (("Model-Vendor", "vendor"), ("Model", "model"), ("Model-Level", "level")))
        self._run(closed_vector(repository, "-c", "user.name=" + COMMITTER[0], "-c", "user.email=" + COMMITTER[1],
                                "notes", "add", "--force", "--message", note, head), "review note")
        return note

    def _materialized(self, source, repository, declared_base):
        source = _path(source, "a nominated source")
        repository = _path(repository, "a private line repository")
        base = check_declared_base(declared_base)
        if not os.path.lexists(repository):
            from . import host_git
            self._run(host_git.fresh("clone", "--no-hardlinks", "--no-local", source, repository), "line materialization")
        elif not os.path.isdir(repository) or os.path.islink(repository):
            raise ProfileRefusal(
                "the private line repository is not a directory of its own")
        # A matching commit is not project ownership. Recovery may reuse only
        # a checkout acquired from this nominated source, before any checkout
        # or fetch can modify it.
        origin = self._run(_worktree(repository, "remote", "get-url", "origin"), "workspace source ownership").strip()
        if origin != source:
            raise ProfileRefusal("private workspace belongs to another project source")
        # Also run on recovery. A process may have completed the clone and
        # stopped before detaching its worktree to the declared base; the one
        # existing checkout is resumed, never cloned or copied again.
        try:
            self._run(_worktree(repository, "checkout", "--detach", f"{check_declared_base(base)}^{{commit}}"),
                      "declared-base checkout")
        except ProfileRefusal:
            # ONLY A PROVED-ABSENT OBJECT EARNS THE SUPPLEMENT. Review212545
            # [R2] measured the earlier catch-all's failure: a detach can
            # refuse for reasons that are not absence -- the probe held a
            # private index.lock with the base present in BOTH repositories --
            # and fetching then masked the true cause and ended in a false
            # "in neither". The object's absence is proved first; every other
            # refusal propagates as ITSELF.
            if self._present(repository, base):
                raise
            # THE NOMINATED SOURCE IS REFRESHED FIRST, W202663 claim225345
            # (review225331): an existing checkout is resumed and never
            # re-cloned, so an object that reached the SOURCE after the
            # clone -- the PR flow's human-acceptance transport -- could
            # never arrive here, and the retry looped on the same refusal
            # forever. The refresh fetches the source's refs into the line
            # (the same transport that carries the owner's accepted ref and
            # its objects). A refresh that itself fails is preserved
            # VERBATIM in whichever refusal follows -- never swallowed, per
            # the review212545 no-masking rule -- and a base still absent
            # after a clean refresh falls to the supplement exactly as
            # before.
            # ALL HEADS, EXPLICITLY, into a private namespace: a refspec-less
            # URL fetch transfers only the remote's HEAD branch (measured),
            # which is exactly the branch the clone already has -- the
            # accepted ref would never arrive. The private namespace keeps
            # the transferred objects reachable without touching the line's
            # own branches.
            refresh_failure = None
            try:
                self._run(_worktree(repository, "fetch", "--no-tags",
                           "--quiet", source,
                           "+refs/heads/*:refs/baton/source/*"),
                          "nominated-source refresh")
            except ProfileRefusal as failure:
                refresh_failure = failure
            if self._present(repository, base):
                # THE REFRESH DELIVERED IT: the source gained the base after
                # the clone (the human acceptance), and the same line
                # resumes without any supplement involvement.
                self._run(_worktree(repository, "checkout", "--detach", f"{check_declared_base(base)}^{{commit}}"),
                          "declared-base checkout")
            else:
                if self._supplement is None:
                    if refresh_failure is not None:
                        raise ProfileRefusal(
                            f"the declared base {base!r} is absent from the "
                            f"existing clone, the nominated-source refresh "
                            f"from {source!r} failed ({refresh_failure}), "
                            f"and no supplement is configured")
                    raise
                try:
                    self._run(_worktree(repository, "fetch", "--no-tags",
                               "--quiet", self._supplement, base),
                              "supplement object delivery")
                except ProfileRefusal as failure:
                    # THE DELIVERY'S OWN CAUSE IS PRESERVED verbatim inside
                    # the named refusal: a supplement that does not hold the
                    # commit and one that cannot be reached are different
                    # operator facts, and both are in `failure`'s text. A
                    # FAILED SOURCE REFRESH travels too (review225408): an
                    # operator reading only the supplement half would miss
                    # that the source could not even be asked.
                    refreshed = ("" if refresh_failure is None else
                                 f"; the nominated-source refresh also "
                                 f"failed ({refresh_failure})")
                    raise ProfileRefusal(
                        f"the declared base {base!r} is absent from the "
                        f"clone of the nominated source at {source!r} and "
                        f"the supplement delivery from "
                        f"{self._supplement!r} did not provide it "
                        f"({failure}){refreshed}")
                if not self._present(repository, base):
                    # Review212593 [R2]: a completed delivery followed by a
                    # still-absent base proves nothing about what the
                    # SUPPLEMENT holds; only what this clone now answers is
                    # claimed.
                    raise ProfileRefusal(
                        f"the supplement delivery from {self._supplement!r} "
                        f"completed and the declared base {base!r} is still "
                        f"not present in the private line cloned from "
                        f"{source!r}; what the supplement holds is not "
                        f"established by this")
                # The base is now provably here; a detach refusing past this
                # point has a non-absence cause and speaks as itself.
                self._run(_worktree(repository, "checkout", "--detach", f"{check_declared_base(base)}^{{commit}}"),
                          "declared-base checkout")
        head = self._head(repository)
        if head != base:
            raise ProfileRefusal(
                f"the private line is at {head!r}, not declared base {base!r}")
        self._clean(repository)
        return {"profile": GIT_PROFILE, "base": base, "head": head}

    def head_of(self, repository):
        """The clean checkout's current commit, read and nothing else.

        W385695 R1. A recovery freeze must know the head it would freeze BEFORE
        it revokes a writer, and `freeze` retains a reference as it answers.
        This runs the same two reads `freeze` starts with and writes nothing.
        """
        repository = _own(_path(repository, "a private line repository"))
        self._clean(repository)
        return self._head(repository)

    def retain_interrupted(self, repository, *, message, turn=None):
        """Commit an interrupted writer's partial worktree edits, then answer HEAD.

        Owner ruling 2026-12-07 (owner attempt control): recoverable work is
        preserved and the interruption recorded honestly. An owner Start retry
        on a line whose writer was stopped mid-write finds tracked and
        untracked partial edits that no checkpoint can freeze; this retains
        them as the line's own commit -- authored by the recovery and labelled
        as an interruption, never as the worker's answer -- so the freeze that
        follows reads a clean committed candidate holding the exact bytes.
        A clean tree commits nothing and answers its existing head, which is
        what makes an interrupted retry of this same operation converge.
        """
        repository = _path(repository, "a private line repository")
        if type(message) is not str or not message.strip():
            raise ProfileRefusal("an interruption retention needs its own message")
        if not is_line_workspace(repository):
            # 06O rule A: host Git never commits in a worker-written checkout.
            from .job_manager.job_archive import step
            raise ProfileRefusal(
                "this line has no Baton-made repository (it predates Baton capturing each turn), so its "
                "interrupted edits cannot be retained. Fix: cancel the Run with "
                + step("cancel", job="JOB", run="RUN") + ", then re-run the Job with "
                + step("replace", job="JOB", run="RUN") + ", which starts the new Run fresh from the Job's original base")
        # 06O: the interrupted worker's files are captured like any turn's,
        # attributed by the caller (`attributed`) from Baton's records.
        return self.capture(repository, message=message.strip().splitlines()[0], turn=turn)

    def retain_unverified_head(self, repository, *, identity, head, checkpoint):
        """02R: keep a released producer's unverified committed head, then restore the checkpoint.

        The line must be clean and at exactly `head` (or, on a replay after the
        restoration, at the checkpoint with the retention already present).
        The head is retained under a reserved reference that is never a
        published checkpoint; no commit is deleted, but restoring the
        checkpoint runs `clean -fdx`, so ignored files on the line are
        removed. Answers the reference, or
        None when the line is neither shape, leaving it untouched.
        """
        workspace = _path(repository, "a private line repository")
        repository = _own(workspace)
        head = check_declared_base(head)
        reference = checkpoint_ref(identity, 1)
        self.validate(repository, checkpoint)
        existing = self._run(_worktree(repository, "for-each-ref", "--format=%(objectname)", reference),
                             "unverified prior retention read").strip()
        # head_of refuses a dirty line: cleanliness is enforced here.
        current = self.head_of(repository)
        if current == checkpoint["head"]:
            return reference if existing else None
        if existing and existing != head:
            raise ProfileRefusal("unverified prior retention already names another head")
        if current != head:
            return None
        self._run(_worktree(repository, "merge-base", "--is-ancestor", checkpoint["head"], head),
                  "unverified prior ancestry")
        self._run(update_ref_vector(repository, reference, head), "unverified prior retention")
        self._restored_checkpoint(repository, checkpoint)
        if repository != workspace:
            self.deliver(workspace)
        return reference

    def verify_retained_proposal(self, repository, transport, *, base, entry, head):
        """Read a failed turn's transport correspondence, without importing or accepting it."""
        repository = _own(_path(repository, "a private line repository"))
        transport = _path(transport, "a retained proposal bundle")
        for value in (base, entry, head):
            check_declared_base(value)
        if self.head_of(repository) != head:
            raise ProfileRefusal("unable implementation line differs from its retained proposal head")
        self._run(_worktree(repository, "merge-base", "--is-ancestor", base, entry), "proposal entry ancestry")
        self._run(_worktree(repository, "merge-base", "--is-ancestor", entry, head), "proposal head ancestry")
        self._run(_worktree(repository, "bundle", "verify", transport), "retained proposal bundle verification")
        heads = self._run(_worktree(repository, "bundle", "list-heads", transport), "retained proposal bundle heads")
        if heads.splitlines() != [head + " HEAD"]:
            raise ProfileRefusal("retained proposal bundle does not name the exact failed turn head")
        # The live line already has the head. Check the transport where only
        # the declared base and its history can satisfy prerequisites.
        with tempfile.TemporaryDirectory(prefix=".verify-proposal-", dir=os.path.dirname(repository)) as isolated:
            from . import host_git
            self._run(host_git.fresh("init", "--bare", "--quiet", isolated), "retained proposal repository")
            # A shallow source requires permission to copy its boundary. Git
            # can otherwise reject the ref with only a warning and exit zero,
            # leaving objects present but unreachable for bundle prerequisites.
            self._run(host_git.bare(isolated, "fetch", "--update-shallow", "--no-tags", "--quiet", repository,
                                    base + ":refs/heads/base"), "retained proposal prerequisite")
            fetched = self._run(host_git.bare(isolated, "rev-parse", "--verify", "refs/heads/base^{commit}"),
                                "retained proposal prerequisite refs/heads/base").strip()
            if fetched != base:
                raise ProfileRefusal("retained proposal prerequisite refs/heads/base differs from the declared base")
            self._run(host_git.bare(isolated, "bundle", "unbundle", transport), "retained proposal unpack")
            self._run(host_git.bare(isolated, "cat-file", "-e", head + "^{tree}"), "retained proposal tree")
            self._run(host_git.bare(isolated, "fsck", "--connectivity-only", "--no-dangling", head),
                      "retained proposal connectivity")
        return head

    def validate_recovery_input(self, repository, evidence, *, residue=None):
        from .contracts import digest_of_bytes
        workspace = repository
        repository = _own(repository)
        self.validate(repository, evidence, current=True)
        if repository != workspace:
            # 06R (FILE-1/SEC-7): Baton's own repository holds only what Baton
            # committed, so there is no ignored output to account for there;
            # the sealed protocol outputs are plain files in the workspace and
            # are held to their digests without Git.
            for relative, expected in (residue or {}).items():
                place = os.path.join(workspace, relative)
                if os.path.realpath(place) != place:
                    raise ProfileRefusal('recovered protocol output path changed')
                descriptor = os.open(place, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(descriptor, 'rb') as source:
                    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                        raise ProfileRefusal('recovered protocol output is not a regular file')
                    if digest_of_bytes(source.read()) != expected:
                        raise ProfileRefusal('recovered protocol output changed')
            return evidence
        ignored = self._run(_worktree(repository, 'ls-files', '--others', '--ignored', '--exclude-standard', '-z'), 'ignored recovery input').split('\0')
        # Sealed exchange outputs are accounted by their exact manifest paths
        # and digests, never by a blanket handoff/ or proposal/ exemption.
        present = set(filter(None, ignored))
        accounted = set(residue or {})
        disposable = {path for path in present - accounted
                      if '__pycache__' in path.split('/')[:-1] and path.endswith('.pyc')}
        unknown = present - accounted - disposable
        missing = accounted - present
        if unknown or missing:
            details = []
            if unknown:
                details.append('unaccounted ignored output: ' + ', '.join(map(repr, sorted(unknown))))
            if missing:
                details.append('missing ignored protocol output: ' + ', '.join(map(repr, sorted(missing))))
            raise ProfileRefusal('recovered input contains ' + '; '.join(details))
        # Validate every bytecode path before removing any of it. A cache name
        # does not authorize following links or deleting a directory/other type.
        for relative in sorted(disposable):
            place = os.path.join(repository, relative)
            if os.path.realpath(place) != place or not stat.S_ISREG(os.lstat(place).st_mode):
                raise ProfileRefusal(f'recovered bytecode is not a regular contained file: {relative!r}')
        for relative, expected in (residue or {}).items():
            place = os.path.join(repository, relative)
            if os.path.realpath(place) != place:
                raise ProfileRefusal('recovered protocol output path changed')
            descriptor = os.open(place, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(descriptor, 'rb') as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise ProfileRefusal('recovered protocol output is not a regular file')
                measured = digest_of_bytes(source.read())
            if measured != expected:
                raise ProfileRefusal('recovered protocol output changed')
        # The writer-excluded recovery owns this private input. Interrupted
        # deletion is replayable: only remaining ignored bytecode is discarded.
        for relative in sorted(disposable):
            os.unlink(os.path.join(repository, relative))
        return evidence

    def validate_recovery_scope(self, repository, *, entry, head, scope):
        repository = _own(repository)
        paths = filter(None, self._run(diff_vector(repository, entry, head), 'recovery scope').split('\0'))
        if any(not any(path == root or path.startswith(root + '/') for root in scope) for path in paths):
            raise ProfileRefusal('failed producer changed paths outside the admitted implementation scope')

    def retain_recovery_input(self, repository, *, identity, base, head, residue=None):
        workspace = repository
        repository = _own(repository)
        if self.head_of(repository) != head:
            raise ProfileRefusal('recovery input differs from its sealed head')
        reference = checkpoint_ref('input-' + identity, 1)
        # A stable, separate source-owner ref retains the object graph. It is
        # not a published checkpoint, and an interrupted retry cannot move it.
        existing = self._run(_worktree(repository, 'for-each-ref', '--format=%(objectname)', reference), 'recovery retention read').strip()
        if existing and existing != head:
            raise ProfileRefusal('recovery retention already names another head')
        evidence = self.freeze(repository, line_id='input-' + identity, revision=1, declared_base=base)
        return self.validate_recovery_input(workspace, evidence, residue=residue)

    def freeze(self, repository, *, line_id, revision, declared_base):
        repository = _own(_path(repository, "a private line repository"))
        base = check_declared_base(declared_base)
        self._clean(repository)
        head = self._head(repository)
        tree = check_declared_base(
            self._run(tree_vector(repository), "tree verification").strip())
        paths_text = self._run(diff_vector(repository, base, head),
                               "reviewed-path inventory")
        paths = paths_text.split("\x00")
        if paths and paths[-1] == "":
            paths.pop()
        if any(not path or path.startswith("/") or ".." in path.split("/")
               for path in paths) or len(set(paths)) != len(paths):
            raise ProfileRefusal("Git returned a non-canonical reviewed path set")
        paths.sort()
        reference = checkpoint_ref(line_id, revision)
        self._run(update_ref_vector(repository, reference, head),
                  "checkpoint-reference retention")
        evidence = {"profile": GIT_PROFILE, "base": base, "head": head,
                    "tree": tree, "paths": paths,
                    "path_set_digest": digest(paths), "reference": reference}
        self.validate(repository, evidence, current=True)
        return evidence

    def restore_checkpoint(self, repository, evidence, *, runner=None):
        """W257624: the restoration, with its external work optionally ACCOUNTED FOR.

        `runner` is the per-INVOCATION runner its caller built for this one restoration --
        a launcher bound to the exact store, recovery and episode, which commits each
        command's intent before that command's child exists. It is an OPERAND and is
        never stored on this profile: review 2026-09-26T03:46:49Z [P1] found an instance
        flag being shared between concurrent restorations, so one invocation clearing it
        left another routing its remaining commands through the ordinary unrecorded
        runner.

        AND THE LAYERING IS WHY IT IS A RUNNER RATHER THAN A RECORDER. The launcher lives
        with the deployment, so this module never reaches for it; the caller builds it and
        hands it down. Absent one, behaviour is exactly what it was and this profile
        claims NO covered lifetime -- which is what its consumer holds on rather than
        works around.

        ONLY THIS ACT IS ROUTED. The runner reaches the reset and the scratch removal --
        the commands that write the checkout -- and no other act of this profile sees it.
        Batch D (06O x 05K): for a line, the refill of the workspace from Baton's
        repository is part of this act, so its commands take the same runner.
        """
        restored = self._restored_checkpoint(_own(repository), evidence, runner=runner)
        if is_line_workspace(repository):
            # 06O: Baton's repository is back on the checkpoint; the workspace
            # is refilled from it, so nothing the worker left carries over.
            self.deliver(repository, restore=True, runner=runner)
        return restored

    def _restored_checkpoint(self, repository, evidence, *, runner=None):
        """Discard this private checkout's scratch back to a retained
        checkpoint.

        W128692, `work/records/2026/09/finding-v12-abandoned-checkpoint-
        restore/`. A declared abandoned correction leaves a dirty checkout and
        an active writer, and `grant_writer` admits nobody while the line is
        `writing` -- but simply moving those rows would hand the next writer a
        tree full of somebody else's unfinished work, and
        `validate(current=True)` would refuse it anyway. This is the missing
        act: put the checkout back exactly on the checkpoint the correction was
        based on.

        THE CHECKPOINT IS VERIFIED BEFORE ANY WRITE, and that ordering is the
        contract rather than a preference. `validate` re-reads the retained
        reference, its commit and its tree, and re-derives the reviewed path
        set -- so a moved reference, a changed tree, a foreign profile or
        evidence that is not this profile's shape all refuse while the
        worktree is still untouched. A restore that discovered its target was
        wrong AFTER discarding the scratch would have destroyed the only copy
        of the thing it could not replace.

        AND SO IS THE OBJECT, which two rounds of review are about. Validating
        the PATHNAME and the checkpoint CONTENTS let a rename plus a symlink at
        the old name point the destructive commands at a tree outside the line;
        and comparing that pathname's identity before and after the commands
        was the same gap one boundary along, because the interval between the
        check and the child's own resolution belongs to whoever can rename the
        directory.

        SO THE CHECKOUT IS HELD AS AN OBJECT, by an `O_DIRECTORY | O_NOFOLLOW`
        descriptor, and every command's path is derived from that descriptor
        immediately before it runs. A rename cannot redirect a descriptor and a
        symlink cannot become one, so the commands follow the checkout this
        profile was nominated over rather than whatever its old name now
        points at.

        WHAT IS WRITTEN IS THE NOMINATED CHECKOUT AND NOTHING ELSE. Two
        commands, both `-C` this repository, both option-terminated with no
        pathspec: `reset --hard <head>` for tracked state and `clean -fdx` for
        untracked. No object is deleted, no ref this module retains is moved,
        and nothing outside the repository is named at all -- so the immutable
        sibling custody beside a line, and every path outside it, are untouched
        because they are never operands.

        AND THE ANSWER IS EARNED RATHER THAN ASSERTED. The same evidence comes
        back only after `validate(current=True)` succeeds, which is the
        profile's own proof that the checkout is now CLEAN and at the
        checkpoint's exact head. A restore that returned before proving that
        would be reporting an intention.
        """
        repository = _path(repository, "a private line repository")
        with _HeldCheckout(repository) as checkout:
            # BEFORE THE FIRST WRITE. `validate` owns the evidence shape, the
            # profile, the retained reference, its commit and tree, and the
            # reviewed path set -- and it is asked over the HELD object, so it
            # verifies the same checkout the writes will reach.
            held = self.validate(checkout.place(), evidence, runner=runner)
            head = check_declared_base(held["head"])
            self._run(reset_vector(checkout.place(), head),
                      "checkpoint restoration", runner=runner)
            self._run(clean_vector(checkout.place()), "scratch removal",
                      runner=runner)
            return self.validate(checkout.place(), held, current=True,
                                 runner=runner)

    def validate(self, repository, evidence, *, current=False, runner=None):
        # W257624. THE PER-INVOCATION RUNNER REACHES VALIDATION TOO, pinned by review
        # 2026-09-26T03:56:38Z and unfinished until now. A restoration validates the
        # checkpoint it is restoring, and those commands are part of THAT restoration's
        # account; reading them through the constructor runner would leave them
        # unaccounted while the act beside them was accounted. `runner=None` keeps the
        # constructor runner, so every existing caller is unchanged.
        repository = _own(_path(repository, "a private line repository"))
        if type(evidence) is not dict or set(evidence) != {
                "profile", "base", "head", "tree", "paths",
                "path_set_digest", "reference"}:
            raise ProfileRefusal("Git checkpoint evidence has its closed shape")
        if evidence["profile"] != GIT_PROFILE:
            raise ProfileRefusal("Git validates only Git checkpoint evidence")
        base = check_declared_base(evidence["base"])
        head = check_declared_base(evidence["head"])
        tree = check_declared_base(evidence["tree"])
        reference = _reference(evidence["reference"])
        held = self._run(_worktree(repository, "rev-parse", "--verify",
                          f"{reference}^{{commit}}"),
                         "checkpoint-reference verification", runner=runner).strip()
        if check_declared_base(held) != head:
            raise ProfileRefusal("the retained checkpoint reference moved")
        held_tree = self._run(tree_vector(repository, reference),
                              "checkpoint-tree verification",
                              runner=runner).strip()
        if check_declared_base(held_tree) != tree:
            raise ProfileRefusal("the retained checkpoint tree changed")
        paths_text = self._run(diff_vector(repository, base, head),
                               "checkpoint-path verification", runner=runner)
        paths = sorted(path for path in paths_text.split("\x00") if path)
        if evidence["paths"] != paths or evidence["path_set_digest"] != digest(paths):
            raise ProfileRefusal("the checkpoint's reviewed path set changed")
        if current:
            self._clean(repository, runner=runner)
            if self._head(repository, runner=runner) != head:
                raise ProfileRefusal(
                    "the mutable line no longer matches the checkpoint requested "
                    "for current read-only review")
        return dict(evidence)
