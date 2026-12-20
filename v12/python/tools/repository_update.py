"""`instance repository update [--commit C] [--source PATH]`: an installed instance takes a new project commit.

Job 07S (owner ruling 2026-12-19, DESIGN "An installed instance takes new project commits"). After
`instance bootstrap` the instance's own repositories hold only the commit they were cloned at, and a
Job may start only from a commit they hold and the instance declares. This one owner-run command:

- reads the commit from the repository source recorded at bootstrap -- the instance target's
  `origin`, which `git clone --mirror <--repository-source>` recorded -- or from `--source PATH`;
  its HEAD, or exactly `--commit C`. The source is only read;
- fetches it into the repositories the instance owns, as bootstrap seeded them: the target from the
  source, the workspace and every worker source from the target. Each holds it under the one ref
  this command writes, the tag `refs/tags/baton/base/<C>`; no branch, HEAD or other ref moves. A TAG,
  because a worker's line and a later worker source are plain clones (`checkout.clone_vector`,
  `bootstrap._cloning`), which carry branches and tags and nothing else;
- makes it the instance's declared base through the install document's one owner
  (`DeploymentBinding.declare_base`): `job create --schedule` starts its Job from C; a Job parked
  earlier is pinned to it with `job schedule J --source-commit C`; a MANUAL creation names
  `--source-commit C`. Jobs already bound keep their own bases.

The installed owner is authenticated as `job create` authenticates it, and EVERYTHING is proved before
the first effect: the source (never one of the instance's own repositories), the exact object C (a
commit, not a tag naming one), every destination (present, of its kind, no conflicting tag) and the
declaration's lock. Every refusal names its fix, repeating the operands given. Running it again with
the same commit changes nothing and says so. It needs no stop: a fetch moves no ref a serving manager reads, and the
declared base is read only when a Job is created.
"""
import os
import shlex

from baton_v12 import host_git
from tools import command_errors

BASES = "refs/tags/baton/base/"
GIT_SECONDS = 1800


class UpdateRefusal(Exception):
    """The update was refused before any effect; the message names the fix."""


def _shown(words):
    """One installed command, as the line a paste runs."""
    return shlex.join(command_errors.installed_argv(list(words)))


def _line(*words):
    return "`" + _shown(words) + "`"


def _git(command, *, read=False, allow=False, exact=False, status=False):
    """One host Git command's answer (`host_git.answer`, the one shared helper): None when `allow`
    and it failed, `(exit status, text)` with `status`, else a failure is an `UpdateRefusal`. Only
    local (`file`) transport is allowed."""
    extra = dict(host_git.READ if read else {}, GIT_ALLOW_PROTOCOL="file")
    return host_git.answer(command, extra=extra, timeout=GIT_SECONDS, refuse=None if allow else UpdateRefusal,
                           exact=exact, status=status)


def planned(destination):
    """(role, path, kind) of every repository this instance owns, target first: `bootstrap.repository_plan`'s
    roles and paths, over the workers the instance configures, present or not."""
    from tools import bootstrap, instance
    from tools.fresh_attempt_ports import BindingRefusal, DeploymentBinding

    places = instance.layout(destination)
    try:
        workers = DeploymentBinding(destination).configuration().get("workers") or []
    except (BindingRefusal, OSError, ValueError) as failure:
        raise UpdateRefusal("this instance's configuration could not be read (" + str(failure) + "), so its "
                            "repositories are not known. Nothing was changed.")
    return [(role, place, "bare" if mirror else "worktree")
            for role, place, mirror in bootstrap.repository_plan({"workers": workers}, places)]


def _command(kind, place, *args):
    return (host_git.bare if kind == "bare" else host_git.worktree)(place, *args)


def recorded_source(target):
    """The source the target was mirrored from at bootstrap, exactly as recorded, or None."""
    return _git(host_git.bare(target, "config", "--get", "remote.origin.url"), read=True, allow=True,
                exact=True) or None


def update(selector, destination, *, revision=None, source=None, stream):
    """The command. `selector` is the instance.json the owner named, `destination` its directory, `revision`
    the `--commit` operand (None: the source's HEAD), `source` the `--source` operand (None: recorded)."""
    from baton_v12.authority import Refusal
    from baton_v12.contracts import ContractRefusal
    from baton_v12.source_profiles.checkout import ProfileRefusal, check_declared_base
    from tools import bootstrap, instance, project_catalog
    from tools.fresh_attempt_ports import BindingRefusal, DeploymentBinding

    named = source

    def again(**changed):
        """This command as given, with `changed` operands (a placeholder, or None to drop one)."""
        operands = dict({"--source": named, "--commit": revision}, **changed)
        words = ["instance", "repository", "update", "--instance", selector]
        for flag, value in operands.items():
            if value is not None:
                words += [flag, value]
        return _line(*words)

    # THE INSTALLED OWNER, authenticated as `job create` authenticates it, before anything is read or written.
    try:
        project_catalog._authenticate(instance.read(selector), selector)
    except (Refusal, ContractRefusal, instance.InstanceRefusal, OSError, ValueError) as refusal:
        raise UpdateRefusal("only this instance's installed owner brings commits into it: " + str(refusal)
                            + ". Nothing was changed.")
    repositories = planned(destination)
    target = repositories[0][1]
    if not os.path.isdir(target):
        raise UpdateRefusal(
            "this instance has no target repository at " + target + " (it was installed with --no-repositories), "
            "so there is nothing to bring a commit into. Install an instance with repositories: `"
            + bootstrap.fixed_form()[1] + "`. Nothing was changed.")
    absent = [(role, place) for role, place, _kind in repositories if not os.path.isdir(place)]
    if absent:
        # THE REPAIR THAT REALLY MAKES EACH ONE: the bootstrap repeat clones missing WORKER SOURCES from the
        # target; nothing re-creates the workspace, which bootstrap cloned from the target once.
        fixes = []
        if any(role == "workspace" for role, _place in absent):
            fixes.append("clone the workspace from the target as bootstrap did: `git clone --no-local "
                         + shlex.quote(target) + " " + shlex.quote(dict(absent)["workspace"]) + "`")
        if any(role != "workspace" for role, _place in absent):
            fixes.append("prepare the worker sources with the bootstrap repeat `" + shlex.join(
                command_errors.installed_argv(["instance", "bootstrap", "--inputs",
                                               instance.layout(destination)["install_inputs"]])) + "`")
        raise UpdateRefusal(
            "this instance configures repositories that are absent: " + ", ".join(
                role + " at " + shlex.quote(place) for role, place in absent)
            + ". " + "; ".join(fixes) + "; then rerun " + again() + ". Nothing was changed.")
    if source is None:
        source = recorded_source(target)
        if source is None:
            raise UpdateRefusal(
                "no repository source is recorded for this instance (its target " + target + " names no origin), "
                "so there is nowhere to read a commit from. Name the project checkout: "
                + again(**{"--source": "<project checkout>"}) + ". Nothing was changed.")
        how = "recorded at bootstrap"
    else:
        how = "named by --source"
    if not os.path.isdir(source):
        raise UpdateRefusal(
            "the repository source " + source + " (" + how + ") is not a directory here. Name the project "
            "checkout: " + again(**{"--source": "<project checkout>"}) + ". Nothing was changed.")
    # NEVER ONE OF THE INSTANCE'S OWN REPOSITORIES -- by name, alias or bind mount (`host_git.shared_storage`,
    # the one physical-isolation check), nor by sharing one's Git directory (a linked worktree or another
    # name for its `.git`): the fetch writes into them.
    def isolated(place, others, what):
        shared = host_git.shared_storage(place, others)
        if shared is not None:
            raise UpdateRefusal(
                "the repository source " + source + " (" + how + ")" + what + " is or shares storage with this "
                "instance's own " + shared[0] + " (" + shared[1] + "); the source is the project checkout. Name it: "
                + again(**{"--source": "<project checkout>"}) + ". Nothing was changed.")

    source = os.path.realpath(source)     # a link is followed once, here; the check below sees its target
    isolated(source, [(role + " repository", place) for role, place, _kind in repositories], "")
    try:
        code, common = _git(host_git.owner(source, "rev-parse", "--path-format=absolute", "--git-common-dir"),
                            read=True, exact=True, status=True)
    except host_git.Refused as refusal:
        code, common = None, str(refusal)
    if code != 0:
        raise UpdateRefusal("the repository source " + source + " (" + how + ") is not a Git repository here ("
                            + common + "). Name the project checkout: "
                            + again(**{"--source": "<project checkout>"}) + ". Nothing was changed.")
    isolated(common, [(role + " repository's Git directory", place if kind == "bare" else os.path.join(place, ".git"))
                      for role, place, kind in repositories], ", through its Git directory " + common + ",")
    try:
        if revision is None:
            commit = _git(host_git.owner(source, "rev-parse", "--verify", "--quiet", "HEAD^{commit}"), read=True,
                          allow=True)
            if not commit:
                raise UpdateRefusal("the repository source " + source + " has no HEAD commit. Commit there, then "
                                    "rerun " + again() + ". Nothing was changed.")
            origin = "HEAD of " + source
        else:
            commit = revision
            try:
                check_declared_base(commit)
            except ProfileRefusal as refusal:
                raise UpdateRefusal("--commit takes a full commit id (" + str(refusal) + "); print one with `git -C "
                                    + shlex.quote(source) + " rev-parse <name>^{commit}`, then rerun "
                                    + again(**{"--commit": "<full id>"}) + ". Nothing was changed.")
            # THE EXACT OBJECT, NOT WHAT IT PEELS TO: an annotated tag's id names a tag, and admission refuses it.
            kind = _git(host_git.owner(source, "cat-file", "-t", commit), read=True, allow=True)
            if kind != "commit":
                raise UpdateRefusal(
                    commit + " is " + ("a " + kind if kind else "not an object") + " in the repository source "
                    + source + ", not a commit. Name the commit itself (`git -C " + shlex.quote(source)
                    + " rev-parse <name>^{commit}` prints it): " + again(**{"--commit": "<full id>"})
                    + ", or bring in its HEAD: " + again(**{"--commit": None}) + ". Nothing was changed.")
            origin = "named, in " + source
        ref = BASES + commit
        # EVERY DESTINATION PROVED BEFORE THE FIRST FETCH: of its kind (a worktree has its own .git
        # directory) and holding no other object under the tag. Commands are built here, once.
        steps = []
        for role, place, kind in repositories:
            # THE PROBE MUST SUCCEED: 0 holds the tag, 1 is Git's "no such ref"; anything else (an empty or
            # broken `.git`: 128 "not a git repository") refuses here, before any repository is written.
            code, held = _git(_command(kind, place, "rev-parse", "--verify", "--quiet", ref), read=True, status=True)
            if code not in (0, 1):
                raise UpdateRefusal(
                    "the " + role + " repository " + place + " cannot be read as a repository (" + held + "); "
                    "nothing is fetched into any repository until every one can be. Restore it as bootstrap "
                    "prepared it, then rerun " + again() + ". Nothing was changed.")
            held = held if code == 0 else None
            if held and held != commit:
                raise UpdateRefusal(
                    "the " + role + " repository " + place + " already holds " + ref + " at " + held + ", not "
                    + commit + "; this command never moves it. Remove that tag there (`git -C " + shlex.quote(place)
                    + " tag -d baton/base/" + commit + "`), then rerun " + again() + ". Nothing was changed.")
            steps.append((role, held == commit, _command(
                kind, place, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                source if role == "target" else target, (commit if role == "target" else ref) + ":" + ref)))
    except host_git.Refused as refusal:
        raise UpdateRefusal(str(refusal) + "; this instance's repositories are not as bootstrap prepared them. "
                            "Nothing was changed.")
    said = []

    def fetched():
        # TARGET FROM THE SOURCE, every other repository FROM THE TARGET, as bootstrap cloned them.
        for role, holds, fetch in steps:
            if not holds:
                _git(fetch)
            said.append((role, "already holds it" if holds else "fetched"))

    try:
        changed = DeploymentBinding(destination).declare_base(commit, before=fetched)
    except BindingRefusal as refusal:
        raise UpdateRefusal(str(refusal) + ". Nothing was changed; rerun " + again() + " once that is done.")
    print("commit        " + commit + " (" + origin + ")", file=stream)
    for role, what in said:
        print("%-13s %s %s" % (role, what, ref), file=stream)
    print("declared base " + commit + (" (recorded in install-inputs.json)" if changed else " (already declared)"),
          file=stream)
    if not changed and all(what != "fetched" for _role, what in said):
        print("unchanged: this instance already holds and declares " + commit, file=stream)
    from tools import job_capture_command
    print("\nNext:", file=stream)
    print("  a new Job created and scheduled with `job create --schedule` starts from " + commit
          + " (Jobs already bound keep their bases);", file=stream)
    print("  a Job parked before now (`job create` without --schedule) is scheduled from it with:", file=stream)
    schedule = shlex.split(job_capture_command.STEPS["schedule"].format(job="J", instance=shlex.quote(selector)))[1:]
    print("    " + _shown([commit if word == "COMMIT" else word for word in schedule]), file=stream)
    print("  this instance's repositories and declared base: "
          + _shown(["instance", "repository", "--instance", selector]), file=stream)
    return 0
