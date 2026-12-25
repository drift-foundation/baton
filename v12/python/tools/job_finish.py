"""`job finish J`, `job archive J`, `job restore J`, `job decisions J` and
`job candidate J --diff FILE`: the Job ID is the whole command (059, owner
ruling 2026-12-16; 07A).

    job finish J     record the Job's outcome from what is on main, then archive it
    job archive J    hide a Job with a terminal outcome, and its Runs (ends its host Runs)
    job restore J    bring an archived Job and its Runs back
    job decisions J  what owner act is due on the Job, agreeing with status
    job candidate J --diff FILE
                     write the accepted candidate's `git diff --binary base head`
                     to FILE; print base, head, tree, author, trailers, paths, sha256
    job end-host-run J
                     end the Job's open MANUAL host Runs and keep the Job open
                     (07D); reopen later with `job open-host-run J`
    job complete-run J [--run R] --message TEXT
                     mark a Run that is not live COMPLETED with the owner's
                     free-text message (07H); a Job is finished or archived
                     only when every Run is terminal

Defaults: the instance is the command's own instance (--instance overrides);
the participant is the installed owner binding; a request id is generated and
printed when --request-id is omitted; the rationale is composed. A rerun on a
Job already in the requested state answers "already ..." and exits 0.

`job finish J` decides from durable facts only:
- a Job already closed (or owner-marked DONE) is archived;
- a Job with a recorded integration (`job record-integration`) closes
  satisfying on it (`job close --integration-run R`), then archives; one an
  earlier finish archived open is closed the same way (093);
- a Job whose Run has an accepted, importable Baton candidate records that
  candidate's integration on main (the 04D proof, which accepts a candidate
  that landed inside a batch commit), closes on it, then archives;
- a host-fixed Job (its only Runs are MANUAL host Runs) closes
  satisfied-elsewhere on its main commit (`job close --outcome satisfying
  --evidence`, 057), then archives;
- a Job whose Runs are all terminal (completed, cancelled, failed, ...) never
  goes through candidate proof: it closes satisfied-elsewhere citing the
  delivering commit (--commit C, else the newest commit on main naming it),
  else the owner's --message TEXT (else the newest `job complete-run`
  message) citing its Run, then archives; with neither it refuses naming
  both forms (07H);
- anything it cannot prove refuses, naming its exits as commands.

07H (owner rulings 2026-12-17/18): finish never ends or declines a Run itself;
while any Run of the Job is not terminal it refuses, naming `job cancel J --run
R --reason <text>` for a live Run and `job complete-run J --run R --message
<text>` otherwise. MANUAL host Runs are the one exception (057): the closing
or archiving act ends them.

The main commit is --commit C, else (host fix) the commit a host phase
recorded, else the newest commit on the Job's source repository's current
branch whose subject ends with a list of Job IDs naming this Job, e.g.
"... (057, 058)".
"""
import contextlib
import io
import json
import re
import shlex
import subprocess
import sys
import uuid

from tools import cli_renames, command_errors
from baton_v12.status_words import INTEGRATE
from baton_v12.exits import attach, exit as _exit

VERBS = ("finish", "archive", "restore", "decisions", "candidate", "end-host-run", "complete-run")
_TRAILER = re.compile(r"\(([^()]*)\)\s*$")
_FULL = re.compile(r"(?<![0-9a-f])([0-9a-f]{40}|[0-9a-f]{64})(?![0-9a-f])")
_SHORT = re.compile(r"(?<![0-9A-Za-z])([0-9a-f]{7,39})(?![0-9A-Za-z])")
SEARCHED_COMMITS = 2000


def subject_names(subject, job):
    """True when the subject's FINAL parenthesised list has a token equal to `job`.
    Parts are separated by ',' or ';'; tokens that are no Job ID (SCH-3b) just
    never match; a Job ID outside the final parentheses never counts."""
    trailer = _TRAILER.search(subject)
    return bool(trailer) and job in [one.strip() for one in re.split(r"[,;]", trailer.group(1))]


def _refuse(message):
    raise command_errors.CommandRefusal(message)


def parser_for(verb):
    parser = command_errors.ArgumentParser(prog=cli_renames.spelled(["job", verb]), description=_DESCRIPTIONS[verb])
    parser.add_argument("--instance", default=None, help="instance.json selector (default: this command's own instance)")
    if verb not in ("decisions", "candidate", "end-host-run"):
        command_errors.request_id(parser, dest="operation_id")
    if verb == "complete-run":
        parser.add_argument("--run", default=None, metavar="R", help="the Run to complete (default: the Job's current Run)")
        parser.add_argument("--message", required=True, metavar="TEXT",
                            help="the owner's free-text completion message (a commit, or anything else); shown with the Run")
    if verb not in ("decisions", "candidate"):
        parser.add_argument("--json", action="store_true", help="print the JSON receipt instead of one human line")
    if verb == "end-host-run":
        # No --request-id: ending is keyed by the host Run itself, so a rerun
        # finds nothing open and answers "already ..." (exit 0).
        parser.add_argument("--reason", default=None,
                            help="why the host Run ends (default: composed); also the finish note of an open host phase")
    if verb == "finish":
        parser.add_argument("--commit", default=None, metavar="C",
                            help="the main commit that delivered the Job, when it cannot be found from the Job's records; the Job "
                                 "closes satisfied-elsewhere with this commit once every Run is terminal")
        parser.add_argument("--repository", default=None, metavar="PATH",
                            help="the repository where main lives (read only); once a finish succeeds with it, this "
                                 "instance remembers it, so later finishes need no operand")
        parser.add_argument("--participant", default=None, help="the owner participant (default: the installed owner binding)")
        parser.add_argument("--rationale", default=None, help="why the Job closes (default: composed from the commit)")
        parser.add_argument("--message", default=None, metavar="TEXT",
                            help="07H: when every Run is terminal and no main commit delivered the Job, the owner's free-text "
                                 "statement of its outcome; the Job closes satisfied-elsewhere citing its Run with this message")
    if verb == "decisions":
        parser.add_argument("--participant", default=None, help="also report which owner acts this participant holds")
    if verb == "candidate":
        parser.add_argument("--diff", required=True, metavar="FILE",
                            help="a NEW file outside the instance directory to receive `git diff --binary base head` of "
                                 "the accepted candidate (mode 0600; an existing file is refused)")
        parser.add_argument("--json", action="store_true", help="print one JSON document instead of labelled lines")
        parser.add_argument("--draft", action="store_true",
                            help="write the Run's latest UNACCEPTED candidate instead, read-only, for owner review: "
                                 "labelled not accepted and not importable (record-integration refuses it)")
    return parser


_DESCRIPTIONS = {
    "finish": "Record the Job's outcome from what is on main (integration, host fix, or already closed), then archive it.",
    "archive": "Hide a Job with a terminal outcome, and all its Runs; ends its MANUAL host Runs. Restore brings them back.",
    "restore": "Bring an archived Job and all its Runs back to the default view; reopens nothing.",
    "decisions": "What owner act is due on one Job, agreeing with its status.",
    "candidate": "Write the accepted candidate's exact diff to a file (read-only); print its base, head, tree, author, trailers, paths and sha256.",
    "complete-run": "Mark a Run that is not live COMPLETED with the owner's free-text message (a commit or anything else); "
                    "no commit proof or retained candidate is needed. A live Run refuses, naming job cancel.",
    "end-host-run": "End the Job's open MANUAL host Runs (an open host phase finishes superseded) and keep the Job open, "
                    "so it shows PARKED again; its history and labels stay. Reopen later with job open-host-run J.",
}


def with_own_instance(rest, *, required=True):
    """`rest` with --instance defaulted to the command's own instance, as the dispatcher resolved it
    (`command_line.take_own`, 09K: never resolved here). With none -- a release's command -- REQUIRED refuses naming
    --instance; otherwise `rest` stays as given, so the caller's refusal names it."""
    if command_errors.flags_given(rest, ("--instance", "--authority-store")):
        return list(rest)
    from baton_v12 import command_line
    from tools import instance
    own = command_line.take_own()
    if own is None and required:
        raise instance.InstanceRefusal(instance.NO_OWN)
    return list(rest) + (["--instance", own] if own else [])


def _request(args):
    """(request id, generated?) -- a fresh UUID when --request-id is omitted."""
    if args.operation_id:
        return args.operation_id, False
    return str(uuid.uuid4()), True


def _derived(request, step):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "baton-v12:job-finish:" + step + ":" + request))


def _clock():
    from tools.job_manager import _utc_clock
    return _utc_clock()


def _human(answer):
    """One line per Job (plus a note per skipped repository), and (0AK) the steps that release waiting dependents."""
    text = _headline(answer)
    if answer.get("releases"):
        # 0AK: a satisfied-elsewhere finish does not satisfy a prerequisite; the steps that release them are named.
        waiting = answer["waiting_dependents"]
        text += ("\nnote: " + ", ".join(waiting) + " still wait" + ("s" if len(waiting) == 1 else "") + " on " + answer["job"]
                 + ": only an integration or `job mark-done` satisfies a prerequisite. Release " + ("it" if len(waiting) == 1 else "them")
                 + " with: " + "; ".join(command_errors.named(one["command"], one.get("fill") or ()) for one in answer["releases"]))
    if answer.get("dependents_unread"):
        # Review r2 (EDGE): a release that could not be worked out is said, never silently left out.
        listed = answer["dependents_exit"]
        text += ("\nnote: the Jobs waiting on " + answer["job"] + " could not be read (" + answer["dependents_unread"] + "); list them "
                 "with " + command_errors.named(listed["command"], listed.get("fill") or ()))
    return text


def _headline(answer):
    job, result = answer["job"], answer["result"]
    if result.startswith("already"):
        return job + ": " + result
    if "outcome" not in answer:
        return job + ": " + result
    text = job + ": finished: " + answer["outcome"]
    if answer.get("commit"):
        text += " at " + answer["commit"][:8]
    source = answer.get("evidence_from")
    if answer["outcome"] == "integrated":
        source = "accepted candidate"
    elif source == "commit subject":
        source = "commit subject match: " + answer["matched_subject"] if answer.get("matched_subject") else "commit subject match"
    if source:
        text += " (" + source + ")"
    return text + (", archived" if answer.get("archived") else "")


def _say(answer, stream=None, as_json=True):
    if as_json:
        print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
    else:
        print(_human(answer), file=stream or sys.stdout)
        for gone in answer.get("skipped_repositories", []):
            print("note: skipped remembered repository " + gone + " (path is gone)", file=stream or sys.stdout)
    if answer.get("request_id_generated"):
        command_errors.diagnostic("request id " + answer["request_id"] + " was generated; a rerun needs none", file=sys.stderr)
    return 0


def _archived(selector, work_id, clock):
    from baton_v12.job_manager import JobStore, job_archive
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs:
        held = job_archive.states(jobs).get(work_id)
    return bool(held and held["archived"])


def _visibility(selector, pin, request, archived, clock):
    """Run the owning archive/restore; its receipt."""
    from tools import job_archive_command
    out = io.StringIO()
    job_archive_command.main(["archive-work" if archived else "restore-work", "--instance", selector["path"],
                              "--job", pin.work_id, "--request-id", request], clock=clock, stream=out)
    return json.loads(out.getvalue())


def archive(pin, rest, *, authority, selector, clock=None, restore=False):
    verb = "restore" if restore else "archive"
    args = parser_for(verb).parse_args(rest)
    clock = clock or _clock()
    job = pin.display_id or pin.work_id
    request, generated = _request(args)
    if not restore:
        # 07H: archive -- even a repeat on an already archived Job -- only when every Run is terminal;
        # each other Run's exit is named as argv (never an "already archived" success over it).
        from tools import job_command
        unfinished = job_command.unfinished_runs(pin, selector, clock=clock)
        if unfinished:
            job_command.refuse_unfinished(pin, selector["path"], unfinished, "archived")
    if _archived(selector, pin.work_id, clock) != restore:
        return _say(dict(job=job, work_id=pin.work_id, archived=not restore, request_id=request,
                         result="already " + ("archived" if not restore else "visible (not archived)")), as_json=args.json)
    receipt = _visibility(selector, pin, request, not restore, clock)
    return _say(dict(job=job, work_id=pin.work_id, archived=not restore, request_id=request, request_id_generated=generated,
                     result=verb + "d", receipt=receipt), as_json=args.json)


def restore(pin, rest, *, authority, selector, clock=None):
    return archive(pin, rest, authority=authority, selector=selector, clock=clock, restore=True)


# -- end-host-run ---------------------------------------------------------------

def end_host_run(pin, rest, *, authority, selector, clock=None):
    """07D (owner 2026-12-18): end the Job's open MANUAL host Runs and keep
    the Job open. A host Run has no worker to stop, so `job cancel` has nothing
    to act on and `job close` would close the Job; this ends only the host Runs
    (057's `host_phases.end_with_job`): an open host phase finishes
    `superseded` and the Run closes, both attributed to the owner, history
    kept. The Job, its phase and its labels are not touched, so a parked Job
    shows PARKED again. A rerun finds nothing open and answers "already ..."."""
    from baton_v12.job_manager import JobStore, host_phases
    from tools import item_selector, job_command
    from tools.manual_job import _owner_actor
    args = parser_for("end-host-run").parse_args(rest)
    clock = clock or _clock()
    job = pin.display_id or pin.work_id
    instance = ["--instance", selector["path"]]
    work = authority.project_work(pin.work_id)
    if work.get("status") == "closed":
        refusal = command_errors.CommandRefusal(
            "Job " + job + " is already closed (" + str(work.get("outcome")) + "); archiving it ends its open host Runs: `"
            + cli_renames.spelled(["job", "archive", job, *instance]) + "`; nothing was done")
        attach(refusal, [_exit("Archive", command_errors.installed_argv(["job", "archive", job, *instance]),
                               "archive the closed Job, which ends its open host Runs")])
        raise refusal
    runs = job_command.runs_of(pin, selector, clock=clock)
    if not runs["open_host"]:
        return _say(dict(job=job, work_id=pin.work_id, ended=[], result="already no open host Run; the Job stays open"),
                    as_json=args.json)
    reason = args.reason or ("Ended by the owner with job end-host-run; Job " + job + " stays open (reopen with job open-host-run)")
    evidence = ["Job " + job + " host Run ended; the Job stays open"]
    closures = []
    for run in runs["open_host"]:
        item_selector.recheck(authority, pin)
        with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="job-end-host-run",
                           clock=clock) as jobs:
            closures.append(host_phases.end_with_job(jobs, authority, run, reason=reason, evidence=evidence,
                                                     actor=_owner_actor(selector, selector["path"])))
    return _say(dict(job=job, work_id=pin.work_id, ended=runs["open_host"], closures=closures,
                     result="ended host Run " + ", ".join(runs["open_host"]) + "; the Job stays open"), as_json=args.json)


# -- complete-run ----------------------------------------------------------------

def complete_run(pin, rest, *, authority, selector, clock=None):
    """07H (owner rulings 2026-12-17/18): `job complete-run J [--run R] --message TEXT`
    makes a Run that is not live terminal as COMPLETED, with the owner's free-text
    message, attributed to the owner, on an open or closed Job
    (`owner_closure.complete`). No commit proof or retained candidate is needed.
    A live Run refuses naming `job cancel`; a host Run names its own ending. An
    exact replay (same --request-id) returns the original receipt; a rerun with
    the same message answers "already completed"."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import JobStore, owner_closure
    from baton_v12.worker_manager import ControlStore
    from tools import item_selector, job_command
    from tools.manual_job import _owner_actor, owner_close_repair
    args = parser_for("complete-run").parse_args(rest)
    clock = clock or _clock()
    job = pin.display_id or pin.work_id
    place = selector["path"]
    runs = job_command.runs_of(pin, selector, clock=clock)
    request, generated = _request(args)
    if not generated:
        # 07H: an exact replay is answered from the receipt its request id recorded, BEFORE a Run is
        # chosen, so a Run opened since (a host Run, a replacement) never changes the answer.
        with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                    incarnation="job-complete-reader", clock=clock) as jobs:
            replayed = owner_closure.receipt_of_operation(jobs._connection, request)
        if replayed is not None:
            if (replayed.get("completed") and replayed.get("comment") == args.message and replayed.get("job_id") in runs["stage"]
                    and args.run in (None, replayed.get("job_id"))):
                return _say(dict(job=job, work_id=pin.work_id, run=replayed["job_id"], message=args.message, request_id=request,
                                 request_id_generated=False, result="completed", receipt=replayed), as_json=args.json)
            _refuse("request id " + request + " already recorded another owner closure (Run " + str(replayed.get("job_id"))
                    + ", message " + json.dumps(replayed.get("comment")) + "); rerun with a new --request-id, or omit it; nothing was done")
    run = job_command.current_run(pin, selector, clock=clock, verb=("job", "complete-run"), explicit=args.run, authority=authority)
    if run is None:
        _refuse("Job " + job + " has no Run, so there is nothing to complete; nothing was done")
    if run in runs["host"]:
        job_command._host_run_refusal(pin, [run], ("job", "complete-run"), selector, authority=authority)
    answer = dict(job=job, work_id=pin.work_id, run=run, message=args.message, request_id=request, request_id_generated=generated)
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-complete-reader", clock=clock) as jobs:
        held = owner_closure.receipt_in(jobs._connection, run)
    if held is not None and held.get("operation_id") != args.operation_id:
        if not held.get("completed") or held.get("comment") == args.message:
            return _say(dict(answer, request_id=held["operation_id"], request_id_generated=False, receipt=held,
                             result="already completed" if held.get("completed") else "already terminal (closed by the owner)"),
                        as_json=args.json)
        # A completion is final: its message is never replaced. The Job's next step is named.
        finish = ["job", "finish", job, "--instance", place]
        refusal = command_errors.CommandRefusal(
            "Run " + run + " of Job " + job + " was already completed by " + str(held["recorded_by"].get("participant")) + " at "
            + str(held["recorded_at"]) + " with the message " + json.dumps(held["comment"]) + "; a completion is final and its "
            "message is kept, so nothing was done. Finish the Job with `" + shlex.join(command_errors.installed_argv(finish)) + "`")
        attach(refusal, [_exit("Finish", command_errors.installed_argv(finish), "close (if still open) and archive the Job")])
        raise refusal
    # 07H: `run_states` alone decides. A failed Run is terminal, yet the owner may still record its completion
    # (work done elsewhere, the 1dc field case); any other final disposition has nothing to complete.
    is_live, terminal, how = job_command.run_states(pin, selector, clock=clock, runs=runs).get(run, (True, False, None))
    if held is None and terminal and how != "failed":
        return _say(dict(answer, request_id_generated=False, result="already terminal (" + str(how) + "); nothing to complete"),
                    as_json=args.json)
    cancel = job_command.unfinished_exits(pin, place, [(run, True)])

    def live():
        refusal = command_errors.CommandRefusal("Run " + run + " of Job " + job + " is live (a worker may still execute it, or its "
                                                "runtime cleanup is pending), so it cannot be completed; stop it with `"
                                                + shlex.join(cancel[0]["command"]) + "`, then rerun this command once `"
                                                + cli_renames.spelled(["job", "cancel-status", job, "--run", run]) + "` reports "
                                                "shutdown complete; nothing was done")
        attach(refusal, cancel)
        return refusal
    # I141: a cancelled Run whose cleanup is outstanding refuses with that reason (the one guard), not "live".
    job_command.require_cleaned(place, [run], clock=clock)
    if is_live:
        raise live()
    item_selector.recheck(authority, pin)
    try:
        with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="job-complete-run",
                           clock=clock) as jobs, \
                ControlStore.open_readonly(selector["control_store"], incarnation="job-complete-run", clock=clock) as control:
            actor = _owner_actor(selector, place)
            with owner_close_repair(authority, actor, place):
                receipt = owner_closure.complete(jobs, authority, control, run, operation_id=request, message=args.message,
                                                 actor=actor)
    except ContractRefusal as refusal:
        if refusal.message == owner_closure.LIVE:
            raise live() from None
        raise
    if not receipt.get("completed") or receipt.get("job_id") != run:
        _refuse("Run " + run + " already has another final disposition (" + json.dumps(receipt.get("comment")) + "); nothing was done")
    return _say(dict(answer, result="completed", receipt=receipt), as_json=args.json)


# -- the facts finish decides on ---------------------------------------------

def source_of(authority, work_id):
    """The Job's source repository: its capture or project binding."""
    capture = authority.work_capture(work_id) or {}
    if capture.get("source"):
        return capture["source"]
    bound = authority.work_project(work_id) or {}
    if isinstance(bound, dict) and bound.get("source"):
        return bound["source"]
    return None


def _git(repository, *argv):
    """One read-only Git read of the OWNER's repository (07C `host_git.owner`: it may be bare or a
    linked worktree; Git never looks above it)."""
    from baton_v12 import host_git
    try:
        command = host_git.owner(repository, "--no-replace-objects", *argv)
    except host_git.Refused:
        return None
    return host_git.answer(command)


def branch_of(repository):
    """`refs/heads/main`. 07H: a repository with no local main is refused, never read through its current
    branch (an abandoned branch must not report delivery on main); the refusal names the fixes."""
    if _git(repository, "rev-parse", "--verify", "--quiet", "refs/heads/main^{commit}"):
        return "refs/heads/main"
    _refuse("repository " + repository + " has no local main branch (refs/heads/main), so nothing in it can be proved "
            "delivered on main; restore it with `git -C " + shlex.quote(repository) + " fetch origin main:main"
            + "`, or name the repository where main lives with `--repository <path>`, then rerun; nothing was done")


RECORD = "integration-repository.json"


def _recorded(selector):
    import os
    from tools import instance
    place = os.path.join(instance.layout(selector["destination"])["state"], RECORD)
    try:
        with open(place) as held:
            value = json.load(held).get("repository")
    except (OSError, ValueError, AttributeError):
        return None
    return value if type(value) is str else None


def recorded_repository(selector):
    """The repository a successful `job finish --repository R` recorded for this instance, or None."""
    import os
    value = _recorded(selector)
    return value if value and os.path.isdir(value) else None


class Searched(list):
    """The repositories looked in; `skipped` names a remembered one whose path is gone."""
    skipped = ()


def remember_repository(selector, repository):
    import os
    from tools import instance
    state = instance.layout(selector["destination"])["state"]
    os.makedirs(state, exist_ok=True)
    temporary = os.path.join(state, RECORD + ".tmp")
    with open(temporary, "w") as held:
        json.dump({"schema": "baton.v12.integration-repository/1", "repository": repository}, held)
    os.replace(temporary, os.path.join(state, RECORD))


def _local_origin(repository):
    import os
    url = _git(repository, "remote", "get-url", "origin")
    if not url:
        return None
    if url.startswith("file://"):
        url = url[len("file://"):]
    if not os.path.isabs(url):
        return None
    return url if os.path.isdir(url) else None


def _deployed_target(selector):
    """The integration target the instance's deployment records, if any."""
    try:
        with open(selector["deployment"]) as held:
            value = json.load(held).get("integration_target")
    except (KeyError, TypeError, OSError, ValueError, AttributeError):
        return None
    return value if type(value) is str else None


def repositories(selector, authority, work_id, given=None):
    """Where to look for main, in order (059 review): `--repository`; else the
    repository this instance recorded, then its deployment's integration target;
    then the Job's source mirror and each local-path origin behind them. Every
    one is only read."""
    import os
    if given is not None:
        if not os.path.isdir(given) or _git(given, "rev-parse", "--git-dir") is None:
            _refuse("--repository " + given + " is not a Git repository; name the repository where main lives; nothing was done")
        return Searched([os.path.realpath(given)])
    found = Searched()
    remembered = _recorded(selector)
    if remembered and not os.path.isdir(remembered):
        found.skipped = [remembered]
    recorded = recorded_repository(selector)
    held = [recorded] if recorded else []
    deployed = _deployed_target(selector)
    if deployed and deployed not in held:
        held.append(deployed)
    for source in [*held, source_of(authority, work_id)]:
        while source and len(held) < 8:
            if source not in held:
                held.append(source)
            source = _local_origin(source)
            if source in held:
                break
    for one in held:
        real = os.path.realpath(one)
        if real not in found and _git(real, "rev-parse", "--git-dir") is not None:
            found.append(real)
    return found


def commits_naming(repository, reference, job):
    """Newest first: commits on `reference` whose subject ends with a Job ID list naming `job`."""
    log = _git(repository, "log", "-n", str(SEARCHED_COMMITS), "--format=%H%x1f%s", reference, "--")
    found = []
    for line in (log or "").splitlines():
        commit, _, subject = line.partition("\x1f")
        if subject_names(subject, job):
            found.append(commit)
    return found


def subject_of(repository, commit):
    return _git(repository, "log", "-n", "1", "--format=%s", commit, "--") or ""


def full_commit(repository, value):
    return _git(repository, "rev-parse", "--verify", "--quiet", value + "^{commit}")


def on_branch(repository, commit, reference):
    from baton_v12 import host_git
    try:
        done = host_git.run(host_git.owner(repository, "merge-base", "--is-ancestor", commit, reference),
                            extra=host_git.READ, capture_output=True, timeout=120)
    except host_git.Refused:
        return False
    return done.returncode == 0


def host_commits(selector, host_runs, clock):
    """Commit locators a SUCCESSFUL host phase recorded, newest finish first (07H: an unsuccessful
    phase's commit is not delivery evidence)."""
    from baton_v12.job_manager import JobStore, host_phases
    finishes = []
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs:
        for run in host_runs:
            for phase in (host_phases.report(jobs, run) or {}).get("phases", []):
                if (phase.get("finish") or {}).get("outcome") == "success":
                    finishes.append(phase["finish"])
    finishes.sort(key=lambda one: one["recorded_at"], reverse=True)
    found = []
    for finish in finishes:
        for locator in finish["evidence"]:
            for pattern in (_FULL, _SHORT):
                found += [one for one in pattern.findall(locator) if one not in found]
    return found


def run_state(selector, run_id, clock):
    """`(verdict or None, why)` for one scheduled Run: its accepted, importable candidate (the rule
    status shows as INTEGRATE). 07H: whether the Run is live, terminal or disposed of is
    `admission_drain.run_states`' answer (`job_command.run_states`), never read here."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import JobStore, job_integration
    from baton_v12.job_manager.reading import _ReadOnly
    from baton_v12.worker_manager import ControlStore
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs, \
            ControlStore.open_readonly(selector["control_store"], incarnation="job-finish-reader", clock=clock) as control:
        try:
            _phases, verdict = job_integration.accepted_candidate(jobs, run_id, _ReadOnly(control), control)
        except ContractRefusal as refusal:
            return None, refusal.message
    return verdict, None


def correction_hold_of(selector, run_id, clock):
    """08W: the Run's correction HOLD in force (`correction_hold.current`), or None. Read-only. A Run whose
    cancellation was requested (`cancellation.fence_of`) no longer waits for the owner: None, as status says."""
    from baton_v12.job_manager import JobStore, cancellation, correction_hold
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs:
        return None if cancellation.fence_of(jobs, run_id) else correction_hold.current(jobs, run_id)


def _hold_exits(held, selector):
    """08W: a hold's three exits (`correction_hold.exits`) as refusal/answer exits: argv data and `fill`, built by
    the one command-template builder (`pool.template`)."""
    from baton_v12.job_manager import correction_hold
    from tools import pool
    return [_exit(label, argv, "the correction HOLD's exit: " + label, fill)
            for label, (argv, fill) in ((label, pool.template(words)) for label, words in correction_hold.exits(held, instance=selector["path"]))]


def _record_integration(selector, run_id, verdict, repository, reference, commit, clock):
    from baton_v12.integration.ordinary_proof import GitProofAdapter
    from baton_v12.job_manager import JobStore, job_integration
    from baton_v12.job_manager.reading import _ReadOnly
    from baton_v12.worker_manager import ControlStore
    from tools.manual_job import _owner_actor
    actor = _owner_actor(selector, selector["path"])
    target = {"repository": repository, "reference": reference, "revision": commit}
    with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="job-finish",
                       clock=clock) as jobs, \
            ControlStore.open_readonly(selector["control_store"], incarnation="job-finish", clock=clock) as control:
        return job_integration.record(jobs, run_id, candidate=verdict["head_object"], target=target, actor=actor,
                                      operations=_ReadOnly(control), control=control,
                                      adapter=GitProofAdapter(control, repository=repository))


def _missing_commit(job, why, searched, place, unsettled=None, message=False):
    """Refuse a finish that found no delivering commit, naming its exits as argv templates; `unsettled`
    `(pin, [(run, live)])` adds each such Run's own exit (07H: cancel a live one, complete any other)."""
    from tools import job_command
    looked = ("searched " + ", ".join(searched)) if searched else "no repository could be resolved from the Job's records"
    if getattr(searched, "skipped", None):
        looked += "; skipped remembered repository " + ", ".join(searched.skipped) + " (path is gone)"
    finish = ["job", "finish", job, "--instance", place]
    exits = [_exit("Repository", command_errors.installed_argv(finish + ["--repository", "<path>"]),
                   "name the repository where main lives (remembered for this instance)", ["<path>"]),
             _exit("Commit", command_errors.installed_argv(finish + ["--commit", "<commit>", "--repository", "<path>"]),
                   "name the main commit that delivered it", ["<commit>", "<path>"])]
    if message:
        exits.append(_exit("Message", command_errors.installed_argv(finish + ["--message", "<text>"]),
                           "state the Job's outcome in your own words (no commit)", ["<text>"]))
    if unsettled and unsettled[1]:
        exits += job_command.unfinished_exits(unsettled[0], place, unsettled[1])
    fixes = "; or ".join(one["text"] + ": `" + shlex.join(one["command"]) + "`" for one in exits)
    refusal = command_errors.CommandRefusal("Job " + job + " cannot be finished: " + why + " (" + looked + "). "
                                            + fixes[0].upper() + fixes[1:] + "; nothing was done")
    attach(refusal, exits)
    raise refusal


def finish(pin, rest, *, authority, selector, clock=None):
    """`job finish J`: record the right outcome from main, then archive."""
    from tools import job_command
    args = parser_for("finish").parse_args(rest)
    clock = clock or _clock()
    job = pin.display_id or pin.work_id
    if args.message is not None and args.rationale is not None:
        # 08X (review r2): the message IS the recorded reason; a second one would be persisted in its place.
        _refuse("give --message or --rationale, not both: the message is recorded as the Job's reason; nothing was done")
    request, generated = _request(args)
    answer = dict(job=job, work_id=pin.work_id, request_id=request, request_id_generated=generated)
    work = authority.project_work(pin.work_id)
    hidden = _archived(selector, pin.work_id, clock)
    place = selector["path"]
    # 07H: every Run's state is `admission_drain.run_states`' answer; nothing here decides it.
    runs = job_command.runs_of(pin, selector, clock=clock)
    states = job_command.run_states(pin, selector, clock=clock, runs=runs)
    unfinished = [(run_, live) for run_, (live, terminal, _how) in states.items() if not terminal]
    # 07W: the one guard first -- before --commit is resolved or any other refusal names its own exits.
    job_command.require_cleaned(place, [run_ for run_, _live in unfinished], clock=clock)
    if work["status"] == "closed":
        # A closed Job -- archived or not -- is finished only when every Run is terminal (no historical shortcut).
        if unfinished:
            job_command.refuse_unfinished(pin, place, unfinished, "finished")
        if hidden:
            return _said(pin, dict(answer, request_id_generated=False, result="already finished and archived", archived=True), authority, selector, clock, args)
        answer.update(outcome="closed: " + str(work.get("outcome") or "closed"), result="already closed")
    else:
        from baton_v12.job_manager import job_archive
        # An archived Job whose Runs have no terminal outcome still owes one.
        resumed = _declined_by_finish(selector, pin, clock)
        outcome = None if unfinished or resumed else job_archive.terminal_outcome(
            work, [dict(job_id=run_) for run_ in states], authority.job_runs(pin.work_id), states)
        integrated = None if outcome is None else _integration(selector, pin, clock)
        if integrated is not None:
            # 093 (PushCoin D57): `job record-integration` ended the Run; this finish closes the Job on that recorded
            # integration, then archives it. A Job an earlier finish archived open is closed the same way (repair).
            answer.update(_close_integrated(pin, job, args, authority, selector, request, clock, integrated))
        elif outcome is not None:
            if hidden:
                return _said(pin, dict(answer, request_id_generated=False, result="already finished and archived", archived=True), authority, selector, clock, args)
            # 08A (PushCoin D52): `job mark-done` finished it; this finish archives it, and says so. A rerun on the
            # archived Job answers "already finished and archived".
            answer.update(outcome=outcome, result="already finished; archived")
        else:
            answer.update(_finish_open(pin, job, runs, unfinished, resumed, args, authority, selector, request, clock, answer))
    answer["archive"] = None if hidden else _visibility(selector, pin, _derived(request, "archive"), True, clock)
    answer["archived"] = True
    if "result" not in answer:
        answer["result"] = "finished"
    return _said(pin, answer, authority, selector, clock, args)


def _said(pin, answer, authority, selector, clock, args):
    """0AK: print a finish's answer -- a first finish or its archived replay (review r1: a lost first reply) -- with
    the Jobs that still wait on it and the steps that release them (`_waiting_dependents`)."""
    try:
        answer.update(_waiting_dependents(pin, answer["job"], authority, selector, clock))
    except Exception as failure:                     # noqa: BLE001 -- the finish is done; the unread fact is said
        from baton_v12.job_manager import job_words
        answer["dependents_unread"] = type(failure).__name__ + ": " + str(failure)
        answer["dependents_exit"] = job_words.word_exit("Dependents", ["job", "dependents", answer["job"], "--instance", selector["path"]],
                                                        "lists the Jobs waiting on this one")
    return _say(answer, as_json=args.json)


def _waiting_dependents(pin, job, authority, selector, clock):
    """0AK (owner 2026-12-25): the Jobs that still wait on J after this finish, and the step that releases them.
    A finish closing J satisfied-elsewhere (`--commit`, `--message`) leaves its dependents waiting: only an
    integration receipt or `job mark-done` satisfies a prerequisite (`successful_done.receipt_of`). Each dependent is
    asked through the one readiness read (`work_dependencies.evaluate`); nothing here decides what satisfies it.
    Review r1: the steps are the command table's (`job_archive.STEPS`, rendered by `command_line.filled`) --
    `job mark-done J --run R` for J's last stage Run; a Job with host Runs only cannot be marked DONE, so each waiting
    dependent's edge removal (`job prerequisite remove D --edge E`) is named instead."""
    from baton_v12 import command_line
    from baton_v12.job_manager import JobStore, job_archive, work_dependencies
    from tools import job_command
    edges = [edge for edge in authority.dependents(pin.work_id)["edges"] if not edge.get("removal")]
    if not edges:
        return {}
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs:
        waiting = [edge for edge in edges
                   if any(one["edge_id"] == edge["edge_id"] and one["done"] is None
                          for one in work_dependencies.evaluate(jobs, authority, edge["work_id"])["prerequisites"])]
    if not waiting:
        return {}
    shown = list(dict.fromkeys(authority.work_display_id(edge["work_id"]) or edge["work_id"] for edge in waiting))
    # Review r2: the Job's SELECTED Run (`job_runs`), the one whose DONE satisfies its dependents -- never a superseded one.
    selected = authority.job_runs(pin.work_id)["selected_job_id"]
    if selected is not None and selected in job_command.runs_of(pin, selector, clock=clock)["stage"]:
        steps = [("mark_done", dict(job=job, run=selected), "Release its dependents",
                  "record Job " + job + " successfully DONE, which satisfies the prerequisite of " + ", ".join(shown))]
    else:
        steps = [("release_edge", dict(job=authority.work_display_id(edge["work_id"]) or edge["work_id"], edge=edge["edge_id"]),
                  "Remove the prerequisite", "Job " + job + " has no Run `job mark-done` can mark DONE; this removes "
                  + (authority.work_display_id(edge["work_id"]) or edge["work_id"]) + "'s wait on it") for edge in waiting]
    from baton_v12.job_manager import job_words
    return dict(waiting_dependents=shown, releases=[
        job_words.word_exit(label, command_line.filled(job_archive.STEPS[name], instance=selector["path"], reason="<reason>", **operands), text)
        for name, operands, label, text in steps])


def after_integration(place, run, operation, clock, job=None):
    """0A8 (Drift 00K): what a successful `job record-integration` of Run `run` does next -- THE finish of Job `job`
    (the Job the router resolved; else the Run's owning Job): closed satisfying on that recorded integration, then
    archived, under a request id derived (`_derived`) from the integration receipt's `operation`. A Job already closed
    is only answered, never archived again (a replay after `job restore J` keeps it visible and names `job archive J`).
    A Run still not terminal (`job_command._require_terminal_runs`) or any other refusal leaves the record standing and
    names `job finish J` as the exact next step after the refusal's own exits. The answer is `{job, closed, archived,
    result or reason, exits}`: `closed`/`archived` are read back from the stores (None when unreadable), never assumed."""
    from tools import instance, item_selector, job_command
    from baton_v12.exits import exits_of
    place = instance.selector_path(place)
    job = job or cli_renames._job_of_run(["--instance", place], run)
    if job is None:
        again = _exit("Finish", command_errors.installed_argv(["job", "finish", "<J>", "--instance", place]),
                      "close the Job on its recorded integration and archive it", ["<J>"])
        return dict(job=None, closed=False, archived=False, exits=[again],
                    reason="the Job that owns Run " + run + " could not be resolved; name it")
    again = _exit("Finish", command_errors.installed_argv(["job", "finish", job, "--instance", place]),
                  "close the Job on its recorded integration and archive it")

    def refused(error):
        if not command_errors._expected(error):
            raise error
        return dict(reason=getattr(error, "message", None) or str(error), exits=exits_of(error) + [again])

    def state(pin, selector):
        """(closed, archived) as the stores hold them now."""
        opened, _ = job_command._opened(["--instance", place])
        with opened as authority:
            closed = authority.project_work(pin.work_id)["status"] == "closed"
        return closed, _archived(selector, pin.work_id, clock)

    pin = selector = None
    try:
        opened, selector = job_command._opened(["--instance", place])
        with opened as authority:
            pin = item_selector.job(authority, job)
        before = state(pin, selector)
        if before[0]:
            answer = dict(result="already finished and archived" if before[1] else "already closed", exits=[])
        else:
            with job_command._opened(["--instance", place])[0] as authority:
                job_command._require_terminal_runs(pin, selector, "closed")
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    finish(pin, ["--instance", place, "--request-id", _derived(str(operation), "record-integration"), "--json"],
                           authority=authority, selector=selector, clock=clock)
            answer = dict(json.loads(out.getvalue()), exits=[])
    except Exception as error:
        answer = refused(error)
    if pin is None:
        return dict(answer, job=job, closed=False, archived=False)
    try:
        closed, archived = state(pin, selector)
    except Exception as error:  # review r2 #4: an unreadable state keeps the refusal and its `job finish J` exit
        unread = refused(error)
        return dict(answer, job=job, closed=None, archived=None, reason=answer.get("reason") or "closure state unreadable: " + unread["reason"],
                    exits=answer["exits"] if "reason" in answer else unread["exits"])
    if closed and not archived and "reason" not in answer:
        # A closed Job left visible (`job restore J`): said and offered as a command, never archived again here.
        answer["result"] = "already closed; not archived (restored)"
        answer["exits"] = [_exit("Archive", command_errors.installed_argv(["job", "archive", job, "--instance", place]),
                                 "hide the closed Job and its Runs again")]
    return dict(answer, job=job, closed=closed, archived=archived)


def _finish_open(pin, job, runs, unfinished, resumed, args, authority, selector, request, clock, answer):
    """An open Job with no terminal outcome yet: record it from main (or the owner's message)."""
    from tools import job_command
    place = selector["path"]
    searched = repositories(selector, authority, pin.work_id, args.repository)
    if searched.skipped:
        answer["skipped_repositories"] = list(searched.skipped)
    given = None
    if args.commit is not None:
        given = next(((repository, full) for repository in searched
                      for full in [full_commit(repository, args.commit)] if full is not None), None)
        if given is None:
            _missing_commit(job, "--commit " + args.commit + " is not a commit in any repository it looked in", searched, place,
                            (pin, unfinished))
    # 07H: every Run must be terminal, except the one Run whose accepted candidate this finish integrates.
    chosen = pin.selected_run or (runs["stage"][0] if len(runs["stage"]) == 1 else None)
    if [one for one in unfinished if one[0] != chosen]:
        job_command.refuse_unfinished(pin, place, [one for one in unfinished if one[0] != chosen], "finished")
    if resumed:
        done = _close_elsewhere(pin, job, args, authority, selector, request, clock, *resumed)
    elif unfinished:
        done = _finish_candidate(pin, job, runs, args, authority, selector, searched, given, request, clock, unfinished)
    elif runs["stage"]:
        done = _finish_settled(pin, job, runs, args, authority, selector, searched, given, request, clock)
    else:
        done = _finish_host(pin, job, runs, args, authority, selector, searched, given, request, clock)
    if args.repository is not None and done.get("repository"):
        remember_repository(selector, done["repository"])
    return done


def _finish_candidate(pin, job, runs, args, authority, selector, searched, given, request, clock, unfinished):
    """The chosen Run is the Job's only unsettled Run: record its accepted candidate's integration
    on main, or refuse naming that Run's own exit (07H: cancel a live one, complete any other)."""
    from baton_v12.contracts import ContractRefusal
    from tools import job_command
    run = unfinished[0][0]
    verdict, _why = run_state(selector, run, clock)
    if verdict is None:
        job_command.refuse_unfinished(pin, selector["path"], unfinished, "finished")
    failures, landed = [], None
    for repository in ([given[0]] if given else searched):
        reference = branch_of(repository)
        named = [given[1]] if given else commits_naming(repository, reference, job)
        if not named:
            failures.append(repository + ": no commit on " + reference + " names Job " + job + " in its subject (e.g. \"(" + job + ")\")")
        for commit in named:
            try:
                receipt = _record_integration(selector, run, verdict, repository, reference, commit, clock)
            except ContractRefusal as refusal:
                failures.append(repository + " " + commit[:12] + ": " + refusal.message)
                landed = landed or (repository, commit)
                continue
            matched = {} if given else dict(matched_subject=subject_of(repository, commit))
            # 093: the integration just recorded closes the Job, as after `job record-integration`.
            closed = _close_integrated(pin, job, args, authority, selector, request, clock, _integration(selector, pin, clock))
            return dict(closed, candidate=verdict["head_object"], commit=commit, repository=repository, integration=receipt, **matched)
    why = "accepted candidate " + verdict["head_object"] + " of Run " + run + " is not proved on main" + (" (" + "; ".join(failures) + ")" if failures else "")
    if given or landed:
        # The commit is on main but holds other bytes than the reviewed
        # candidate (a host fix or an edited batch). 07H (owner ruling
        # 2026-12-18): finish never ends or declines a Run itself; the owner
        # completes the Run with a message, then finish closes the Job.
        repository, commit = given or landed
        again = ["job", "finish", job, "--commit", commit, "--repository", repository, "--instance", selector["path"]]
        if unfinished[0][1]:
            ended = job_command.unfinished_exits(pin, selector["path"], unfinished)
        else:
            complete = ["job", "complete-run", job, "--run", run, "--instance", selector["path"], "--message", "Delivered on main at " + commit]
            ended = [_exit("Complete", command_errors.installed_argv(complete), "mark Run " + run + " COMPLETED, citing the commit")]
        refusal = command_errors.CommandRefusal(
            "Job " + job + " cannot be finished as integrated: " + why + ". If " + commit + " delivered the Job, make Run " + run
            + " terminal (`" + shlex.join(ended[0]["command"]) + "`), then finish it (`"
            + shlex.join(command_errors.installed_argv(again)) + "`); nothing was done")
        attach(refusal, ended + [_exit("Finish", command_errors.installed_argv(again), "then close the Job satisfied-elsewhere and archive it")])
        raise refusal
    _missing_commit(job, why, searched, selector["path"], (pin, unfinished))


ELSEWHERE = "Delivered on main at "


def _declined_by_finish(selector, pin, clock):
    """`(repository, commit)` when an interrupted `job finish --commit` declined this
    Job's selected Run for a delivery elsewhere and has yet to close the Job."""
    from baton_v12.job_manager import JobStore, job_integration
    if pin.selected_run is None:
        return None
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs:
        declined = job_integration.declined_of(jobs, pin.selected_run) or {}
    reason = declined.get("reason") or ""
    if not reason.startswith(ELSEWHERE) or " in " not in reason:
        return None
    commit, _, rest = reason[len(ELSEWHERE):].partition(" in ")
    return rest.partition(" (job finish --commit)")[0], commit


def _finish_settled(pin, job, runs, args, authority, selector, searched, given, request, clock):
    """07H A3: every Run is terminal, so no candidate proof: cite the delivering commit (--commit, else
    the newest commit on main naming the Job); none -> the owner's --message (else the newest
    `job complete-run` message) citing the Job's Run; neither -> refuse naming both forms."""
    from baton_v12.job_manager import JobStore, owner_closure
    place = selector["path"]
    if given is not None and not on_branch(given[0], given[1], branch_of(given[0])):
        _missing_commit(job, "commit " + given[1] + " (from --commit) is not on " + branch_of(given[0]) + " of " + given[0], searched, place)
    found = given if given is not None or args.message is not None else next(
        ((repository, named[0]) for repository in searched for named in [commits_naming(repository, branch_of(repository), job)] if named), None)
    if found is not None:
        return _close_elsewhere(pin, job, args, authority, selector, request, clock, *found)
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs:
        completed = [receipt for run in runs["stage"] for receipt in [owner_closure.receipt_in(jobs._connection, run)]
                     if receipt is not None and receipt.get("completed")]
    run = pin.selected_run or (completed[-1]["job_id"] if completed else runs["stage"][-1])
    message = args.message or next((one["comment"] for one in reversed(completed) if one["job_id"] == run), None)
    if message is None:
        finish = ["job", "finish", job, "--instance", place]
        exits = [_exit("Commit", command_errors.installed_argv(finish + ["--commit", "<commit>", "--repository", "<path>"]),
                       "cite the main commit that delivered the Job", ["<commit>", "<path>"]),
                 _exit("Message", command_errors.installed_argv(finish + ["--message", "<text>"]),
                       "state the Job's outcome in your own words (no commit)", ["<text>"])]
        refusal = command_errors.CommandRefusal(
            "Job " + job + " has every Run terminal but no commit on main delivered it and no owner message was given; name "
            "the commit (`" + shlex.join(exits[0]["command"]) + "`) or state the outcome (`" + shlex.join(exits[1]["command"])
            + "`); nothing was done")
        attach(refusal, exits)
        raise refusal
    return _close_elsewhere(pin, job, args, authority, selector, request, clock, None, run, message=message)


def _integration(selector, pin, clock):
    """093: the closure the Job's recorded integration makes (`job_archive.integration_closure`), or None."""
    from baton_v12.job_manager import JobStore, job_archive
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs:
        return job_archive.integration_closure(jobs, pin.work_id)


def _close(pin, job, args, authority, selector, request, clock, operands):
    """THE one close a finish makes: `job close` (`job_command.close`) as the finishing participant (`_closer`) under
    this finish's derived request id, with `operands` (outcome, rationale and its proof); its receipt, or a refusal."""
    from tools import job_command
    participant, refused = _closer(args, job, selector, request)
    close = ["--instance", selector["path"], "--participant", participant, "--request-id", _derived(request, "close"), *operands]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = job_command.close(pin, close, authority=authority, selector=selector, clock=clock, refused=refused)
    if code != 0:
        _refuse("Job " + job + "'s closure was refused (see above); rerun `"
                + cli_renames.spelled(["job", "finish", job]) + "` once the cause is fixed; nothing was archived")
    return json.loads(out.getvalue())


def _close_integrated(pin, job, args, authority, selector, request, clock, integrated):
    """093 (PushCoin D57, owner 2026-12-22): close an integrated Job `satisfying`, its Run's recorded integration the
    acceptance (`job close --integration-run R`), the rationale naming the integrated commit."""
    closure = _close(pin, job, args, authority, selector, request, clock,
                     ["--outcome", "satisfying", "--integration-run", integrated["run"],
                      "--rationale", args.rationale or args.message or integrated["rationale"]])
    return dict(outcome="integrated", run=integrated["run"], commit=integrated["commit"], evidence_from="recorded integration",
                closure=closure)


def _close_elsewhere(pin, job, args, authority, selector, request, clock, repository, evidence, message=None):
    """Close the Job satisfied-elsewhere citing a main commit, or (07H, `message`) the Job's Run `evidence`
    with the owner's message as the rationale, as `job close --evidence` does. 08X (owner ruling 2026-12-21, option
    a): a Job that never had a Run (`evidence` None) cites the owner's own statement, attributed to the owner."""
    if message is not None:
        rationale = args.rationale or message
    else:
        rationale = args.rationale or args.message or ("Delivered on main at " + evidence + " outside the reviewed candidate (recorded by job finish)")
    from baton_v12.authority.satisfied_elsewhere import OWNER_STATEMENT
    kind = None if message is None else "job" if evidence is not None else OWNER_STATEMENT
    evidence = _closer(args, job, selector, request)[0] if kind == OWNER_STATEMENT else evidence
    closure = _close(pin, job, args, authority, selector, request, clock,
                     ["--outcome", "satisfied-elsewhere", "--evidence", evidence, "--rationale", rationale]
                     + (["--evidence-kind", kind] if kind is not None else []))
    if message is not None:
        cited = dict(evidence_kind=OWNER_STATEMENT, stated_by=evidence) if kind == OWNER_STATEMENT else dict(run=evidence)
        return dict(outcome="satisfied-elsewhere", evidence_from="owner message", message=message, closure=closure, **cited)
    return dict(outcome="satisfied-elsewhere", commit=evidence, repository=repository, evidence_from="--commit" if args.commit else "commit subject",
                closure=closure)


def _closer(args, job, selector, request):
    """08X: the participant a finish closes as -- `--participant`, else the installed owner -- and what `job close`'s
    one close-capability check offers when it lacks `close` (`job_command.close(refused=...)`): this same FINISH as
    the owner (so it still archives, and an owner statement is the owner's), with the same request id."""
    from tools import manual_job
    participant = args.participant or manual_job._owner_actor(selector, selector["path"])["participant"]
    passed = [word for flag, value in (("--commit", args.commit), ("--repository", args.repository), ("--rationale", args.rationale),
                                       ("--message", args.message)) if value is not None for word in (flag, value)]
    return participant, dict(
        retry=lambda owner: ["job", "finish", job, "--instance", selector["path"], "--participant", owner, "--request-id", request, *passed],
        tail="nothing was closed or archived")


def _finish_host(pin, job, runs, args, authority, selector, searched, given, request, clock):
    if not runs["host"] and not given and args.message is not None:
        # 08X (review r2): a Job that never had a Run, finished with the owner's message, is closed on that statement;
        # no commit found on main overrides what the owner said (`--commit` does, as given).
        return _close_elsewhere(pin, job, args, authority, selector, request, clock, None, None, message=args.message)
    found = None
    if given:
        found = (given[0], given[1], "--commit", False)
    else:
        hosted = host_commits(selector, runs["host"], clock)
        for repository in searched:
            # 07H: only a commit REACHABLE FROM MAIN delivers; reachability is checked first, so an off-main
            # (abandoned branch) host-phase commit is ignored and `--message` still applies.
            # Each host commit's reachability is checked ONCE; a found commit is already proved on main.
            reference = branch_of(repository)
            full = next((full for full in (full_commit(repository, one) for one in hosted)
                         if full is not None and on_branch(repository, full, reference)), None)
            if full is not None:
                found = (repository, full, "host phase", True)
                break
            named = commits_naming(repository, reference, job)
            if named:
                found = (repository, named[0], "commit subject", True)  # read from main itself
                break
    if found is None and args.message is not None:
        # 07H: no delivering commit, but the owner states the outcome: close citing the newest host Run; 08X: a Job
        # that never had a Run (parked, created or loaded) cites the owner's own statement.
        return _close_elsewhere(pin, job, args, authority, selector, request, clock, None, (runs["host"] or [None])[-1],
                                message=args.message)
    if found is None:
        _missing_commit(job, "neither its host phases nor any commit on main records the commit that fixed it", searched, selector["path"],
                        message=True)
    repository, commit, source, proved = found
    reference = branch_of(repository)
    if not proved and not on_branch(repository, commit, reference):
        _missing_commit(job, "commit " + commit + " (from its " + source + ") is not on " + reference + " of " + repository, searched, selector["path"])
    rationale = args.rationale or ("Fixed on main at " + commit + " (recorded by job finish)")
    closure = _close(pin, job, args, authority, selector, request, clock,
                     ["--outcome", "satisfying", "--evidence", commit, "--rationale", rationale])
    matched = dict(matched_subject=subject_of(repository, commit)) if source == "commit subject" else {}
    return dict(outcome="satisfied-elsewhere", commit=commit, evidence_from=source, repository=repository, closure=closure, **matched)


# -- decisions ----------------------------------------------------------------

def decisions(pin, rest, *, authority, selector, clock=None):
    """`job decisions J`: the disposition read, with the Run's accepted state
    deciding the owner action exactly as status does (059)."""
    from tools import disposition_command, job_command
    args = parser_for("decisions").parse_args(rest)
    clock = clock or _clock()
    import argparse
    taken = argparse.Namespace(authority_store=selector["authority_store"], authority_uuid=selector["authority_uuid"],
                               work=pin.work_id, root=None, participant=args.participant)
    answer = disposition_command.pending_answer(taken)
    job = pin.display_id or pin.work_id
    # 05A: user vocabulary is Job and Run; the Authority's Work row is the Job.
    held = answer.pop("work")
    answer["job"] = dict(held, id=held.pop("work_id"), display_id=pin.display_id)
    runs = job_command.runs_of(pin, selector, clock=clock)
    run = pin.selected_run or (runs["stage"][0] if len(runs["stage"]) == 1 else None)
    if run is not None and run in runs["stage"]:
        # 07H: the Run's state is `admission_drain.run_states`' answer; a terminal Run (cancelled,
        # completed, integrated, ...) never advertises integration due, whatever verdict it kept.
        live, terminal, how = job_command.run_states(pin, selector, clock=clock, runs=runs)[run]
        verdict, why = (None, "Run " + run + " is terminal (" + str(how) + ")") if terminal else run_state(selector, run, clock)
        answer["run"] = dict(run=run, accepted_candidate=None if verdict is None else verdict["head_object"],
                             live=live, terminal=terminal, disposition=how, reason=why)
        if not terminal:
            # 095: a ready phase waiting on a named cause (its bound worker busy with another Job, a paused account)
            # says why in plain words, from the one status read `job status` lists it from (`work_show._waiting`).
            from tools import work_show
            waits = work_show._waiting(work_show._read(selector, [run], clock), run)
            # An unreadable status says so (UNKNOWN with its reason), never reads as no wait.
            said = [("" if one.get("state") == "WAITING" else str(one.get("state")) + ": ") + one["reason"]
                    for one in waits if one.get("reason")]
            if said:
                answer["run"]["waiting"] = said
        held = None if terminal else correction_hold_of(selector, run, clock)
        if held is not None and answer["owner_action"] != disposition_command.CLOSED:
            # 08W: a Run held at its correction HOLD owes the owner one of its three exits, never a verification.
            from baton_v12.job_manager import correction_hold
            answer["owner_action"] = disposition_command.CORRECTION_HOLD
            answer["due"] = correction_hold.message(held, instance=selector["path"])
            answer["run"]["correction_hold"] = dict(reason=held["reason"], used=held["used"], allowance=held["allowance"],
                                                    origin=held["origin"], exits=_hold_exits(held, selector))
        elif answer["owner_action"] != disposition_command.CLOSED:
            if terminal:
                answer["owner_action"] = disposition_command.CLOSURE_DUE
                answer["due"] = ("Run " + run + "'s final disposition (" + str(how) + ") is recorded; `"
                                 + cli_renames.spelled(["job", "finish", job]) + "` archives the Job")
            elif verdict is not None:
                answer["owner_action"] = disposition_command.INTEGRATION_DUE
                answer["due"] = ("Run " + run + " has accepted candidate " + verdict["head_object"] + " (status: "
                                 + INTEGRATE + "); write its diff with `" + cli_renames.spelled(["job", "candidate", job, "--diff", "<file>"])
                                 + "`, commit it on main (one commit for this Job; your own edits go in a separate commit), record it with `"
                                 + cli_renames.spelled(["job", "record-integration", job, "--candidate", verdict["head_object"],
                                                        "--commit", "<commit>", "--repository", "<repository>"])
                                 + "` (add `--reference refs/heads/main` when main moved past the candidate's base), which closes "
                                 "and archives the Job (0A8)")
    print(json.dumps(answer, indent=2, sort_keys=True))
    return 0


# -- candidate ----------------------------------------------------------------

def _candidate_refusal(message, exits):
    """A usage refusal (exit 2) carrying its fix commands as data (`{label, command, text, fill?}`;
    a `None` command is a none-exit), printed whole under it. Nothing has been written."""
    refusal = command_errors.CommandRefusal(message + "; nothing was written")
    attach(refusal, [_exit(*one) for one in exits])
    return refusal


def _replace_exits(job, run, instance):
    """The supported recovery when the candidate's bytes are gone, in order: cancel the Run, confirm
    its shutdown, then replace it (a fresh Run from the Job's original base, 06O rule D)."""
    return [("Cancel", [cli_renames.COMMAND, "job", "cancel", job, "--run", run, *instance, "--reason", "REASON"],
             "first, cancel the Run whose candidate is gone", ["REASON"]),
            ("Confirm", [cli_renames.COMMAND, "job", "cancel-status", job, "--run", run, *instance],
             "then wait until this reports shutdown complete"),
            ("Replace", [cli_renames.COMMAND, "job", "replace-run", job, *instance, "--expect-run", run,
                         "--request-id", str(uuid.uuid4()), "--reason", "REASON"],
             "then run the Job again from its original base for a fresh candidate", ["REASON"])]


def _no_recovery(why):
    """A structured none-exit: no supported command recovers this safely (a replacement Run would
    reopen the same rejected line repository)."""
    return [("None", None, "no supported command recovers this safely: " + why + "; report it as a line custody fault")]


def _line_repository(line_path):
    """`(work tree, git dir, None, None)` for Baton's own line repository (06O `checkpoint_profiles._own`),
    or `(None, None, why, recoverable)`. Only an ABSENT repository is recoverable (a replacement Run
    starts fresh, 06O rule D); a symbolic link, a non-directory or a repository without its own `.git`
    directory is refused unrecoverable, and host Git never discovers an enclosing repository."""
    import os
    from baton_v12 import checkpoint_profiles
    from baton_v12.worker_manager import review_cycles
    try:
        repository = checkpoint_profiles._own(review_cycles.line_git(line_path))
    except Exception as refused:                              # noqa: BLE001 -- 06O rule D: no Baton-made repository
        return None, None, str(refused).split(". Fix:", 1)[0], True
    if type(repository) is not str or not os.path.lexists(repository):
        return None, None, "the line repository " + str(repository) + " is missing", True
    if os.path.islink(repository) or not os.path.isdir(repository):
        return None, None, "the line repository " + repository + " is not a directory of its own", False
    git_dir = os.path.join(repository, ".git")
    if os.path.islink(git_dir) or not os.path.isdir(git_dir):
        return None, None, "the line repository " + repository + " has no .git directory of its own", False
    return repository, git_dir, None, None


def _line_git(repository, *argv):
    """Stdout bytes of one read of Baton's line repository through host_git (07C `worktree`: fixed
    environment, GIT_DIR/GIT_WORK_TREE pinned, cwd at the verified line repository), or None."""
    from baton_v12 import host_git
    try:
        done = host_git.run(host_git.worktree(repository, "--no-replace-objects", *argv), extra=host_git.READ,
                            capture_output=True, timeout=120)
    except host_git.Refused:
        return None
    return done.stdout if done.returncode == 0 else None


def _output_directory(parent):
    """Open `parent` once, component by component with O_DIRECTORY|O_NOFOLLOW from `/`; its fd and the
    real path the kernel reports for that fd, or (None, OSError)."""
    import os
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in [one for one in parent.split(os.sep) if one]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd, os.readlink("/proc/self/fd/" + str(fd))
    except OSError as failure:
        os.close(fd)
        return None, failure


def _inside(home, place):
    import os
    return os.path.commonpath([home, place]) == home


def _write_new(directory, name, data):
    """Create `name` new in the open directory (O_CREAT|O_EXCL|O_NOFOLLOW, mode 0600) holding `data`."""
    import os
    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "wb") as out:
            out.write(data)
    except BaseException:
        os.unlink(name, dir_fd=directory)
        raise


def candidate(pin, rest, *, authority, selector, clock=None):
    """`job candidate J --diff FILE`: the accepted candidate's exact bytes (07A).

    Read-only. The candidate is the one status shows INTEGRATE
    (`run_state`); its line repository is the one its retained checkpoint
    record names (`review_cycles.integration_checkpoint` / `line_of`), opened
    only as 06O opens it -- never a directory search -- and read only through
    `_line_git`. FILE's directory is opened once, checked outside the instance
    by its descriptor, and FILE is created new relative to it, mode 0600;
    every refusal writes nothing."""
    import os
    args = parser_for("candidate").parse_args(rest)
    directory, held = _open_output(args, pin, selector)
    try:
        return _candidate(pin, selector, args, directory, held, clock)
    finally:
        os.close(directory)


def _open_output(args, pin, selector):
    """The output directory's fd and its real path for `job candidate --diff` (`open_new_output`)."""
    job = pin.display_id or pin.work_id
    again = [cli_renames.COMMAND, "job", "candidate", job, "--instance", selector["path"], "--diff", "FILE"] + (["--draft"] if args.draft else [])
    return open_new_output(args.diff, "--diff", selector["destination"], again, "the diff")


def open_new_output(path, flag, destination, again, what):
    """The directory fd and real path for a NEW owner file `path` (operand `flag`), refused (naming the fix, `again`
    with FILE to fill in) when missing, unwritable, inside the instance `destination`, or when the file already
    exists. `_write_new` then creates it; `what` names its content in the refusals. 06C: `job export` too."""
    import os
    name = os.path.basename(path)
    parent = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    home = os.path.realpath(destination)
    if not name or name in (".", ".."):
        raise _candidate_refusal(flag + " " + path + " names a directory, not a file", [("New file", again, "writes " + what + " to a new file", ["FILE"])])
    directory, held = _output_directory(parent)
    if directory is None:
        raise _candidate_refusal("the directory " + parent + " for " + flag + " cannot be opened (" + (held.strerror or str(held)) + "); create it or choose "
                                 "a writable one", [("Create", ["mkdir", "-p", "--", parent], "creates the directory, then rerun this command"),
                                                    ("Elsewhere", again, "writes " + what + " to a new file in a writable directory", ["FILE"])])
    try:
        if _inside(home, held):
            raise _candidate_refusal(flag + " " + path + " is inside the instance directory " + home + "; name a file outside it",
                                     [("Outside", again, "writes " + what + " outside the instance", ["FILE"])])
        if not os.access(held, os.W_OK):
            raise _candidate_refusal("the directory " + held + " for " + flag + " is not writable; choose a writable one",
                                     [("Elsewhere", again, "writes " + what + " to a new file in a writable directory", ["FILE"])])
        try:
            os.stat(name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            target = os.path.join(held, name)
            raise _candidate_refusal(flag + " " + target + " already exists; choose a new file or remove " + target,
                                     [("New file", again, "writes " + what + " to a new file", ["FILE"])])
    except BaseException:
        os.close(directory)
        raise
    return directory, held


def _candidate(pin, selector, args, directory, held_directory, clock):
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import job_integration
    from baton_v12.worker_manager import ControlStore, review_cycles
    from tools import job_command
    clock = clock or _clock()
    job = pin.display_id or pin.work_id
    instance = ["--instance", selector["path"]]
    again = [cli_renames.COMMAND, "job", "candidate", job, *instance, "--diff", "FILE"]
    status = ("Wait", [cli_renames.COMMAND, "job", "status", job, *instance],
              "shows " + INTEGRATE + " once the review accepts a candidate; rerun this command then")
    runs = job_command.runs_of(pin, selector, clock=clock)
    run = pin.selected_run or (runs["stage"][0] if len(runs["stage"]) == 1 else None)
    if run is None or run not in runs["stage"]:
        raise _candidate_refusal("Job " + job + " has no selected scheduled Run (" + str(len(runs["stage"])) + " scheduled Runs), so it has "
                                 "no Baton candidate", [("None", None, "no command produces a candidate for a Job without a selected "
                                                         "scheduled Run; a host fix is finished with `job finish`")])
    if args.draft:
        return _draft(pin, selector, args, directory, held_directory, clock, run, again + ["--draft"])
    verdict, why = run_state(selector, run, clock)
    held = correction_hold_of(selector, run, clock) if verdict is None else None
    if held is not None:
        # 08W: a Run at its correction HOLD has not finished: it waits for the owner, and its exits are the hold's
        # three, never cancel + replace (which would throw its reviewed rounds away).
        from baton_v12.job_manager import correction_hold
        raise _candidate_refusal("Job " + job + "'s Run " + run + " has no accepted candidate: it is held for the owner at a "
                                 "correction HOLD (" + correction_hold.message(held, instance=selector["path"]) + ")",
                                 [(one["label"], one["command"], one["text"], one.get("fill")) for one in _hold_exits(held, selector)]
                                 + [("Draft", again + ["--draft"], "writes the latest unaccepted candidate read-only for review", ["FILE"])])
    if verdict is None and job_integration.NO_ACCEPTED in why:
        # Every phase finished, yet no accepted, importable verdict holds (a missing line record reads the
        # same): nothing will make one appear, so waiting is no fix.
        raise _candidate_refusal("Job " + job + "'s Run " + run + " finished without an accepted, importable candidate (" + why + ")",
                                 _replace_exits(job, run, instance))
    if verdict is None:
        raise _candidate_refusal("Job " + job + "'s Run " + run + " has no accepted candidate yet (" + why + "); wait until `"
                                 + cli_renames.spelled(["job", "status", job]) + "` shows " + INTEGRATE, [status])
    head, base = verdict["head_object"], verdict["base_object"]
    with ControlStore.open_readonly(selector["control_store"], incarnation="job-candidate-reader", clock=clock) as control:
        try:
            eligible = review_cycles.integration_checkpoint(control, verdict["line_id"])
            line = review_cycles.line_of(control, verdict["line_id"])
        except ContractRefusal as refusal:
            eligible, line, why = None, None, refusal.message
        else:
            why = "its line has no accepted checkpoint eligible for integration"
    evidence = (eligible or {}).get("evidence") or {}
    if eligible is None or eligible.get("checkpoint_id") != verdict["checkpoint_id"] or evidence.get("head") != head or evidence.get("base") != base:
        raise _candidate_refusal("Job " + job + "'s accepted candidate " + head + " has no line record " + verdict["line_id"] + " holding it ("
                                 + why + "), so its bytes cannot be read", _replace_exits(job, run, instance))
    return _export(dict(job=job, run=run, checkpoint=verdict["checkpoint_id"], line=verdict["line_id"], base=base, head=head),
                   "accepted candidate", line, evidence["reference"], verdict["tree_object"], sorted(evidence.get("paths") or []),
                   _replace_exits(job, run, instance), args, directory, held_directory, selector, again)


DRAFT_LABEL = ("DRAFT -- NOT ACCEPTED, NOT IMPORTABLE: the Run's latest unaccepted candidate, for owner review only; "
               "record-integration refuses it")


def _draft(pin, selector, args, directory, held_directory, clock, run, again):
    """08W: `job candidate J --draft --diff FILE`: the Run's latest UNACCEPTED candidate -- its line's current frozen
    checkpoint -- written read-only for owner review and labelled not accepted and not importable. Nothing is
    recorded: record-integration reads only the accepted verdict (`run_state`), so it still refuses these bytes."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import JobStore, owner_phase_start, submission
    from baton_v12.worker_manager import ControlStore, review_cycles
    job = pin.display_id or pin.work_id
    instance = ["--instance", selector["path"]]
    wait = [("Wait", [cli_renames.COMMAND, "job", "status", job, *instance],
             "shows the Run's phases; rerun this command once its producer has frozen a candidate")]
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-candidate-reader", clock=clock) as jobs:
        work = next((row["work_id"] for row in submission.stages_of(jobs, run)), pin.work_id)
        line_id = owner_phase_start.selected_line(jobs, run, work)
    with ControlStore.open_readonly(selector["control_store"], incarnation="job-candidate-reader", clock=clock) as control:
        try:
            line = review_cycles.line_of(control, line_id)
            current = line.get("current_checkpoint_id")
            checkpoint = review_cycles.checkpoint_of(control, current) if current else None
            # 08W (r1): accepted is the checkpoint's current verdict, not the line state (an approved design
            # stays current while its line moves to correction-ready).
            verdict = review_cycles.current_verdict(control, current) if current else None
        except ContractRefusal as refusal:
            raise _candidate_refusal("Job " + job + "'s Run " + run + " has no readable draft candidate (" + refusal.message + ")", wait) from None
    evidence = (checkpoint or {}).get("evidence")
    if checkpoint is None or checkpoint["state"] != "frozen" or evidence is None:
        raise _candidate_refusal("Job " + job + "'s Run " + run + " has no frozen candidate on its line " + line_id + " yet", wait)
    if line["state"] == "accepted":
        raise _candidate_refusal("Job " + job + "'s Run " + run + "'s latest candidate " + evidence["head"] + " is accepted, not a draft; "
                                 "write it as the accepted candidate", [("Accepted", [word for word in again if word != "--draft"],
                                                                        "writes the accepted candidate's exact diff", ["FILE"])])
    if (verdict or {}).get("disposition") == "accepted":
        # 08W r2: an approved checkpoint the Run has moved on from (a design whose code phase follows): not a draft,
        # and not importable either until the Run's delivery review accepts its own candidate.
        raise _candidate_refusal("Job " + job + "'s Run " + run + "'s latest checkpoint " + evidence["head"] + " is accepted by verdict "
                                 + str(verdict.get("verdict_id")) + ", not a draft; the Run has not frozen a newer candidate yet",
                                 wait)
    return _export(dict(job=job, run=run, checkpoint=checkpoint["checkpoint_id"], line=line_id, base=evidence["base"], head=evidence["head"]),
                   "latest unaccepted candidate", line, evidence["reference"], evidence["tree"], sorted(evidence["paths"]), wait,
                   args, directory, held_directory, selector, again, label=DRAFT_LABEL)


def _export(facts, what, line, reference, tree_object, recorded_paths, recoverable_exits, args, directory, held_directory, selector, again,
            label=None):
    """Write `git diff --binary base head` of one checkpoint (`facts`: job, run, checkpoint, line, base, head) from
    Baton's own line repository to the new `--diff` file, after proving the reference, tree and path set it recorded;
    print what was written. `what` names the candidate in every refusal; `label` (08W --draft) is printed first and
    carried in the JSON."""
    import hashlib
    import os
    job, run, head, base = facts["job"], facts["run"], facts["head"], facts["base"]
    name = os.path.basename(args.diff)
    target = os.path.join(held_directory, name)
    repository, git_dir, why, recoverable = _line_repository(line["line_path"])
    if repository is None:
        raise _candidate_refusal("Job " + job + "'s " + what + " " + head + " cannot be read from its line repository (" + why + ")",
                                 recoverable_exits if recoverable else _no_recovery(why))
    held = _line_git(repository, "rev-parse", "--verify", "--quiet", reference)
    tree = _line_git(repository, "rev-parse", "--verify", "--quiet", head + "^{tree}") if held else None
    if held is None or held.decode().strip() != head or tree is None or tree.decode().strip() != tree_object:
        why = "reference " + reference + " or the reviewed tree is not held as recorded in " + repository
        raise _candidate_refusal("Job " + job + "'s " + what + " " + head + " cannot be read from its line repository (" + why + ")",
                                 _no_recovery(why))
    names = _line_git(repository, "diff", "--name-only", "-z", "--no-renames", base, head)
    diff = _line_git(repository, "diff", "--binary", base, head)
    shown = _line_git(repository, "show", "-s", "--format=%an <%ae>%x00%(trailers:only,unfold)", head)
    paths = sorted(one.decode("utf-8", "surrogateescape") for one in (names or b"").split(b"\0") if one)
    if diff is None or shown is None or paths != recorded_paths:
        why = "the path set or commit in " + repository + " does not match the retained record"
        raise _candidate_refusal("Job " + job + "'s " + what + " " + head + " cannot be read as recorded (" + why + ")", _no_recovery(why))
    # The directory was opened before Git ran; its path must still name that same directory, outside the instance.
    home = os.path.realpath(selector["destination"])
    try:
        now = os.stat(os.path.dirname(os.path.abspath(args.diff)))
    except OSError:
        now = None
    opened = os.fstat(directory)
    if now is None or (now.st_dev, now.st_ino) != (opened.st_dev, opened.st_ino) or _inside(home, os.readlink("/proc/self/fd/" + str(directory))):
        raise _candidate_refusal("the directory of --diff " + args.diff + " changed while the candidate was read", [
            ("Again", again, "writes the diff to a new file in a directory nobody else is changing", ["FILE"])])
    try:
        _write_new(directory, name, diff)
    except FileExistsError:
        raise _candidate_refusal("--diff " + target + " already exists; choose a new file or remove " + target,
                                 [("New file", again, "writes the diff to a new file", ["FILE"])]) from None
    except PermissionError:
        raise _candidate_refusal("the directory " + held_directory + " for --diff is not writable; choose a writable one",
                                 [("Elsewhere", again, "writes the diff to a new file in a writable directory", ["FILE"])]) from None
    author, _, trailers = shown.decode("utf-8", "replace").partition("\0")
    # 08A (PushCoin D52 addendum): the reviewed tree, checked above against the line repository, so an owner can
    # compare `git write-tree` of the staged commit with it before committing.
    answer = dict(facts, tree=tree_object, author=author.strip(), trailers=[one for one in trailers.splitlines() if one.strip()], paths=paths,
                  diff=target, sha256=hashlib.sha256(diff).hexdigest(), bytes=len(diff))
    if label is not None:
        answer.update(label=label, accepted=False, importable=False)
    if args.json:
        print(json.dumps(answer, sort_keys=True))
        return 0
    lines = ([label] if label is not None else []) + ["Job " + job + " Run " + run + ": " + what + " on " + answer["checkpoint"],
             "base:     " + base, "head:     " + head, "tree:     " + answer["tree"], "author:   " + answer["author"]]
    lines += ["trailer:  " + one for one in answer["trailers"]]
    lines += ["paths:    " + str(len(paths))] + ["  " + one for one in paths]
    lines += ["diff:     " + target + " (" + str(answer["bytes"]) + " bytes, mode 0600)", "sha256:   " + answer["sha256"]]
    print("\n".join(lines))
    return 0


def main(argv=None):
    """`job finish|archive|restore|decisions|candidate J ...` through the installed router."""
    from tools import stack_command
    return stack_command.cli(["job", *(sys.argv[1:] if argv is None else argv)])
