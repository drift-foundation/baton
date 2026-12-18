"""`job finish J`, `job archive J`, `job restore J` and `job decisions J`:
the Job ID is the whole command (059, owner ruling 2026-12-16).

    job finish J     record the Job's outcome from what is on main, then archive it
    job archive J    hide a Job with a terminal outcome, and its Runs (ends its host Runs)
    job restore J    bring an archived Job and its Runs back
    job decisions J  what owner act is due on the Job, agreeing with status

Defaults: the instance is the command's own instance (--instance overrides);
the participant is the installed owner binding; a request id is generated and
printed when --request-id is omitted; the rationale is composed. A rerun on a
Job already in the requested state answers "already ..." and exits 0.

`job finish J` decides from durable facts only:
- a Job already closed (or with a recorded integration or DONE) is archived;
- a Job whose Run has an accepted, importable Baton candidate records that
  candidate's integration on main (the 04D proof, which accepts a candidate
  that landed inside a batch commit), then archives;
- a host-fixed Job (its only Runs are MANUAL host Runs) closes
  satisfied-elsewhere on its main commit (`job close --outcome satisfying
  --evidence`, 057), then archives;
- anything it cannot prove refuses, naming the one missing value (--commit C).

The main commit is --commit C, else (host fix) the commit a host phase
recorded, else the newest commit on the Job's source repository's current
branch whose subject ends with a list of Job IDs naming this Job, e.g.
"... (057, 058)".
"""
import contextlib
import io
import json
import re
import subprocess
import sys
import uuid

from tools import cli_renames, command_errors

VERBS = ("finish", "archive", "restore", "decisions")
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
    if verb != "decisions":
        command_errors.request_id(parser, dest="operation_id")
        parser.add_argument("--json", action="store_true", help="print the JSON receipt instead of one human line")
    if verb == "finish":
        parser.add_argument("--commit", default=None, metavar="C",
                            help="the main commit that delivered the Job, when it cannot be found from the Job's records; if main "
                                 "holds other bytes than the reviewed candidate, the candidate is declined and the Job closes "
                                 "satisfied-elsewhere with this commit")
        parser.add_argument("--repository", default=None, metavar="PATH",
                            help="the repository where main lives (read only); once a finish succeeds with it, this "
                                 "instance remembers it, so later finishes need no operand")
        parser.add_argument("--participant", default=None, help="the owner participant (default: the installed owner binding)")
        parser.add_argument("--rationale", default=None, help="why the Job closes (default: composed from the commit)")
    if verb == "decisions":
        parser.add_argument("--participant", default=None, help="also report which owner acts this participant holds")
    return parser


_DESCRIPTIONS = {
    "finish": "Record the Job's outcome from what is on main (integration, host fix, or already closed), then archive it.",
    "archive": "Hide a Job with a terminal outcome, and all its Runs; ends its MANUAL host Runs. Restore brings them back.",
    "restore": "Bring an archived Job and all its Runs back to the default view; reopens nothing.",
    "decisions": "What owner act is due on one Job, agreeing with its status.",
}


def with_own_instance(rest):
    """`rest` with --instance defaulted to the command's own instance."""
    if any(word == flag or word.startswith(flag + "=") for word in rest for flag in ("--instance", "--authority-store")):
        return list(rest)
    from tools import instance
    return list(rest) + ["--instance", instance.own_selector()]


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
    """One line per Job (plus a note per skipped repository)."""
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
    if _archived(selector, pin.work_id, clock) != restore:
        return _say(dict(job=job, work_id=pin.work_id, archived=not restore, request_id=request,
                         result="already " + ("archived" if not restore else "visible (not archived)")), as_json=args.json)
    receipt = _visibility(selector, pin, request, not restore, clock)
    return _say(dict(job=job, work_id=pin.work_id, archived=not restore, request_id=request, request_id_generated=generated,
                     result=verb + "d", receipt=receipt), as_json=args.json)


def restore(pin, rest, *, authority, selector, clock=None):
    return archive(pin, rest, authority=authority, selector=selector, clock=clock, restore=True)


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
    """One read-only Git read: no optional locks, no ambient GIT_* overrides."""
    import os
    from baton_v12 import host_git
    environment = host_git.environment(GIT_OPTIONAL_LOCKS="0")
    done = subprocess.run(["git", "-C", repository, *argv], capture_output=True, text=True, env=environment)
    return done.stdout.strip() if done.returncode == 0 else None


def branch_of(repository):
    """`refs/heads/main` when the repository has it, else its current branch."""
    if _git(repository, "rev-parse", "--verify", "--quiet", "refs/heads/main^{commit}"):
        return "refs/heads/main"
    held = _git(repository, "symbolic-ref", "-q", "HEAD")
    return held if held and held.startswith("refs/heads/") else "refs/heads/main"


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
    return subprocess.run(["git", "-C", repository, "merge-base", "--is-ancestor", commit, reference],
                          capture_output=True, env=host_git.environment()).returncode == 0


def host_commits(selector, host_runs, clock):
    """Commit locators a host phase recorded, newest finish first, successes first."""
    from baton_v12.job_manager import JobStore, host_phases
    finishes = []
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs:
        for run in host_runs:
            for phase in (host_phases.report(jobs, run) or {}).get("phases", []):
                if phase.get("finish"):
                    finishes.append(phase["finish"])
    finishes.sort(key=lambda one: (one["outcome"] == "success", one["recorded_at"]), reverse=True)
    found = []
    for finish in finishes:
        for locator in finish["evidence"]:
            for pattern in (_FULL, _SHORT):
                found += [one for one in pattern.findall(locator) if one not in found]
    return found


def run_state(selector, run_id, clock):
    """`(verdict or None, why, disposition)` for one scheduled Run: its accepted,
    importable candidate (the rule status shows as READY FOR INTEGRATION) and its
    recorded integration disposition, from the same owner reads."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import JobStore, job_integration
    from baton_v12.job_manager.reading import _ReadOnly
    from baton_v12.worker_manager import ControlStore
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs, \
            ControlStore.open_readonly(selector["control_store"], incarnation="job-finish-reader", clock=clock) as control:
        disposition = job_integration.receipt_of(jobs, run_id) or job_integration.declined_of(jobs, run_id)
        try:
            _phases, verdict = job_integration.accepted_candidate(jobs, run_id, _ReadOnly(control), control)
        except ContractRefusal as refusal:
            return None, refusal.message, disposition
    return verdict, None, disposition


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


def _terminal(selector, authority, pin, clock):
    """The Job's terminal outcome as archive reads it, or None. Reads only this
    Job's Runs (`job_archive.job_document`): a whole-store document derives
    every Run's attempt causes and takes seconds on a live store."""
    from baton_v12.job_manager import JobStore, job_archive
    from baton_v12.job_manager.reading import _ReadOnly
    from baton_v12.worker_manager import ControlStore
    selection = authority.job_runs(pin.work_id)
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-finish-reader", clock=clock) as jobs, \
            ControlStore.open_readonly(selector["control_store"], incarnation="job-finish-reader", clock=clock) as control:
        document = job_archive.job_document(jobs, _ReadOnly(control), pin.work_id, [row["job_id"] for row in selection["history"]])
    runs = [one for one in document["jobs"] if job_archive.run_work(one) == pin.work_id]
    return job_archive.terminal_outcome(dict(authority.project_work(pin.work_id)), runs, selection)


def _missing_commit(job, why, searched):
    looked = ("searched " + ", ".join(searched)) if searched else "no repository could be resolved from the Job's records"
    if getattr(searched, "skipped", None):
        looked += "; skipped remembered repository " + ", ".join(searched.skipped) + " (path is gone)"
    _refuse("Job " + job + " cannot be finished: " + why + " (" + looked + "). Name the repository where main lives: `"
            + cli_renames.spelled(["job", "finish", job, "--repository", "<path>"]) + "` (remembered for this instance), "
            "or the main commit that delivered it: `" + cli_renames.spelled(["job", "finish", job, "--commit", "C", "--repository", "<path>"])
            + "`; nothing was done")


def finish(pin, rest, *, authority, selector, clock=None):
    """`job finish J`: record the right outcome from main, then archive."""
    from tools import job_command
    args = parser_for("finish").parse_args(rest)
    clock = clock or _clock()
    job = pin.display_id or pin.work_id
    request, generated = _request(args)
    answer = dict(job=job, work_id=pin.work_id, request_id=request, request_id_generated=generated)
    work = authority.project_work(pin.work_id)
    hidden = _archived(selector, pin.work_id, clock)
    if hidden and work["status"] == "closed":
        return _say(dict(answer, request_id_generated=False, result="already finished and archived", archived=True), as_json=args.json)
    # An archived Job whose Runs have no terminal outcome still owes one.
    resumed = _declined_by_finish(selector, pin, clock) if work["status"] == "open" else None
    outcome = None if resumed else _terminal(selector, authority, pin, clock)
    if hidden and outcome is not None:
        return _say(dict(answer, request_id_generated=False, result="already finished and archived", archived=True), as_json=args.json)
    if outcome is None:
        runs = job_command.runs_of(pin, selector, clock=clock)
        searched = repositories(selector, authority, pin.work_id, args.repository)
        if searched.skipped:
            answer["skipped_repositories"] = list(searched.skipped)
        given = None
        if args.commit is not None:
            given = next(((repository, full) for repository in searched
                          for full in [full_commit(repository, args.commit)] if full is not None), None)
            if given is None:
                _missing_commit(job, "--commit " + args.commit + " is not a commit in any repository it looked in", searched)
        if resumed:
            answer.update(_close_elsewhere(pin, job, args, authority, selector, request, clock, *resumed))
        elif runs["stage"]:
            answer.update(_finish_candidate(pin, job, runs, args, authority, selector, searched, given, request, clock))
        else:
            answer.update(_finish_host(pin, job, runs, args, authority, selector, searched, given, request, clock))
        if args.repository is not None:
            remember_repository(selector, answer["repository"])
        outcome = answer["outcome"]
    else:
        answer.update(outcome=outcome, result="already " + ("closed" if work["status"] == "closed" else "finished"))
    answer["archive"] = None if hidden else _visibility(selector, pin, _derived(request, "archive"), True, clock)
    answer["archived"] = True
    if "result" not in answer:
        answer["result"] = "finished"
    return _say(answer, as_json=args.json)


def _finish_candidate(pin, job, runs, args, authority, selector, searched, given, request, clock):
    from baton_v12.contracts import ContractRefusal
    from tools import job_command
    run = pin.selected_run or (runs["stage"][0] if len(runs["stage"]) == 1 else None)
    if run is None:
        _refuse("Job " + job + " has " + str(len(runs["stage"])) + " Runs and no selected Run, so no candidate is chosen; nothing was done")
    verdict, why, _disposition = run_state(selector, run, clock)
    if verdict is None:
        if given is not None and job_command.run_state(selector, run, clock=clock) != "live":
            # A cancelled or never-reviewed Run has no candidate to integrate: the fix landed elsewhere.
            reference = branch_of(given[0])
            if not on_branch(given[0], given[1], reference):
                _missing_commit(job, "commit " + given[1] + " (from --commit) is not on " + reference + " of " + given[0], searched)
            return dict(_close_elsewhere(pin, job, args, authority, selector, request, clock, given[0], given[1]), run=run,
                        not_integrated_because="Run " + run + " has no accepted Baton candidate (" + why + ")")
        if given is not None:
            _refuse("Job " + job + "'s Run " + run + " is still live, so it cannot be finished as delivered elsewhere yet; stop it first with `"
                    + cli_renames.spelled(["job", "cancel", job, "--reason", "<text>"]) + "`, wait until `"
                    + cli_renames.spelled(["job", "cancel-status", job]) + "` reports shutdown complete, then rerun `"
                    + cli_renames.spelled(["job", "finish", job, "--commit", given[1]]) + "`; nothing was done")
        _refuse("Job " + job + "'s Run " + run + " has no accepted Baton candidate to integrate (" + why + "); finish it once "
                "status shows READY FOR INTEGRATION, or, if the fix landed on main another way, cancel the Run (`"
                + cli_renames.spelled(["job", "cancel", job, "--reason", "<text>"]) + "`) and rerun with `"
                + cli_renames.spelled(["job", "finish", job, "--commit", "C"]) + "`, or close it with `" + cli_renames.spelled(
                    ["job", "close", job, "--outcome", "<outcome>", "--rationale", "<text>"]) + "`; nothing was done")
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
            return dict(outcome="integrated", run=run, candidate=verdict["head_object"], commit=commit, repository=repository,
                        integration=receipt, **matched)
    why = "accepted candidate " + verdict["head_object"] + " of Run " + run + " is not proved on main" + (" (" + "; ".join(failures) + ")" if failures else "")
    if given:
        # The owner named the delivering commit, but main holds other bytes
        # than the reviewed candidate (a host fix or an edited batch): the Job
        # was delivered outside Baton. Decline the candidate, then close the
        # Job satisfied-elsewhere with that commit (059 review round 1).
        _decline_for(selector, run, verdict, given[0], given[1], clock)
        return dict(_close_elsewhere(pin, job, args, authority, selector, request, clock, given[0], given[1]),
                    run=run, candidate=verdict["head_object"], not_integrated_because="; ".join(failures))
    if landed:
        _refuse("Job " + job + " cannot be finished as integrated: " + why + ". If " + landed[1] + " delivered the Job, finish it as "
                "delivered outside Baton (declines the reviewed candidate, closes satisfied-elsewhere, archives): `"
                + cli_renames.spelled(["job", "finish", job, "--commit", landed[1], "--repository", landed[0]]) + "`; nothing was done")
    _missing_commit(job, why, searched)


ELSEWHERE = "Delivered on main at "


def _decline_for(selector, run_id, verdict, repository, commit, clock):
    from baton_v12.job_manager import JobStore, job_integration
    from baton_v12.job_manager.reading import _ReadOnly
    from baton_v12.worker_manager import ControlStore
    from tools.manual_job import _owner_actor
    reason = ELSEWHERE + commit + " in " + repository + " (job finish --commit); the reviewed candidate is not on main as reviewed"
    with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="job-finish",
                       clock=clock) as jobs, \
            ControlStore.open_readonly(selector["control_store"], incarnation="job-finish", clock=clock) as control:
        return job_integration.decline(jobs, run_id, candidate=verdict["head_object"], reason=reason,
                                       actor=_owner_actor(selector, selector["path"]), operations=_ReadOnly(control), control=control)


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


def _close_elsewhere(pin, job, args, authority, selector, request, clock, repository, commit):
    from tools import job_command, manual_job
    participant = args.participant or manual_job._owner_actor(selector, selector["path"])["participant"]
    rationale = args.rationale or ("Delivered on main at " + commit + " outside the reviewed candidate (recorded by job finish)")
    out = io.StringIO()
    close = ["--instance", selector["path"], "--participant", participant, "--request-id", _derived(request, "close"),
             "--outcome", "satisfied-elsewhere", "--evidence", commit, "--rationale", rationale]
    with contextlib.redirect_stdout(out):
        code = job_command.close(pin, close, authority=authority, selector=selector, clock=clock)
    if code != 0:
        _refuse("Job " + job + "'s closure was refused (see above); its candidate is declined, so rerun `"
                + cli_renames.spelled(["job", "finish", job]) + "` once the cause is fixed; nothing was archived")
    return dict(outcome="satisfied-elsewhere", commit=commit, repository=repository, evidence_from="--commit",
                closure=json.loads(out.getvalue()))


def _finish_host(pin, job, runs, args, authority, selector, searched, given, request, clock):
    from tools import job_command, manual_job
    found = None
    if given:
        found = (given[0], given[1], "--commit")
    else:
        hosted = host_commits(selector, runs["host"], clock)
        for repository in searched:
            full = next((full for full in (full_commit(repository, one) for one in hosted) if full is not None), None)
            if full is not None:
                found = (repository, full, "host phase")
                break
            named = commits_naming(repository, branch_of(repository), job)
            if named:
                found = (repository, named[0], "commit subject")
                break
    if found is None:
        _missing_commit(job, "neither its host phases nor any commit on main records the commit that fixed it", searched)
    repository, commit, source = found
    reference = branch_of(repository)
    if not on_branch(repository, commit, reference):
        _missing_commit(job, "commit " + commit + " (from its " + source + ") is not on " + reference + " of " + repository, searched)
    participant = args.participant or manual_job._owner_actor(selector, selector["path"])["participant"]
    rationale = args.rationale or ("Fixed on main at " + commit + " (recorded by job finish)")
    out = io.StringIO()
    close = ["--instance", selector["path"], "--participant", participant, "--request-id", _derived(request, "close"),
             "--outcome", "satisfying", "--evidence", commit, "--rationale", rationale]
    with contextlib.redirect_stdout(out):
        code = job_command.close(pin, close, authority=authority, selector=selector, clock=clock)
    if code != 0:
        _refuse("Job " + job + "'s closure was refused (see above); nothing was archived")
    matched = dict(matched_subject=subject_of(repository, commit)) if source == "commit subject" else {}
    return dict(outcome="satisfied-elsewhere", commit=commit, evidence_from=source, repository=repository,
                closure=json.loads(out.getvalue()), **matched)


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
        verdict, why, disposition = run_state(selector, run, clock)
        answer["run"] = dict(run=run, accepted_candidate=None if verdict is None else verdict["head_object"],
                             integration=disposition, reason=why)
        if answer["owner_action"] != disposition_command.CLOSED:
            if disposition is not None:
                answer["owner_action"] = disposition_command.CLOSURE_DUE
                answer["due"] = ("Run " + run + "'s integration disposition is recorded; `"
                                 + cli_renames.spelled(["job", "finish", job]) + "` archives the Job")
            elif verdict is not None:
                answer["owner_action"] = disposition_command.INTEGRATION_DUE
                answer["due"] = ("Run " + run + " has accepted candidate " + verdict["head_object"] + " (status: READY FOR "
                                 "INTEGRATION); commit it on main, then `" + cli_renames.spelled(["job", "finish", job])
                                 + "` records the integration and archives the Job")
    print(json.dumps(answer, indent=2, sort_keys=True))
    return 0


def main(argv=None):
    """`job finish|archive|restore|decisions J ...` through the installed router."""
    from tools import stack_command
    return stack_command.cli(["job", *(sys.argv[1:] if argv is None else argv)])
