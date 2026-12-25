"""Durable owner visibility of Jobs (code: Work), independent of execution disposition.

03H (owner ruling 2026-12-13): archiving applies to Jobs only, never Runs
(code: Job). A Job is archivable once it has a terminal outcome AND every one
of its Runs has ended. An archived Job and all of its Runs leave the default
view together; `--archive archived|all` shows them and restore brings them
back. Nothing is deleted. A superseded, cancelled or failed Run is history
under its Job and is never archived on its own.

Historical Run receipts remain read-only detail. They never imply a Job-level
act, even when all its Runs were hidden by the retired command (OBS-J2).
"""

from .. import durable
from ..records import read_rows
import json

from ..contracts.errors import refuse as _refuse
from ..worker_manager import boundaries
from .store import job_signature

KIND = "work.archive-visibility"
LEGACY_KIND = "job.archive-visibility"
MODES = ("visible", "archived", "all")
# Status reads scoped to some Runs still need every visibility decision and
# every Run-to-Job binding (`read_snapshot.load`).
ALWAYS_LOADED = (KIND, LEGACY_KIND)
ENDED_STAGE_STATES = ("changes-requested", "completed", "exceptional", "cancelled")
FAILED_STAGE_STATES = ("exceptional", "changes-requested")
WAITING_BEHIND_FAILURE = ("blocked", "planned")
# Release 31 review: every command an archive refusal names is an installed
# spelling with its exact operands (J is the Job, R a Run, A an attempt). This
# package cannot import `tools.cli_renames`, so STEPS is the one list, and
# tests/tools/test_terminal_job_archive.py parses each entry through the router.
# 082: each entry is the command's exact words, rendered by the one renderer (`command_line.filled`): a fresh
# request id, the `<instance>` blank unless the caller holds the selector, every operand quoted.
STEPS = dict(
    archive=("job", "archive", "{job}", "--instance", "{instance}"),
    restore=("job", "restore", "{job}", "--instance", "{instance}"),
    status=("status", "--instance", "{instance}"),
    view=("job", "status", "{job}", "--instance", "{instance}"),
    mark_done=("job", "mark-done", "{job}", "--run", "{run}", "--instance", "{instance}", "--request-id", "{request_id}", "--reason", "{reason}"),
    # 0AK: a dependent's wait on a Job that cannot be marked DONE (host Runs only), removed by the owner.
    release_edge=("job", "prerequisite", "remove", "{job}", "--edge", "{edge}", "--instance", "{instance}", "--request-id", "{request_id}"),
    replace=("job", "replace-run", "{job}", "--instance", "{instance}", "--expect-run", "{run}", "--request-id", "{request_id}", "--reason", "{reason}"),
    close=("job", "close", "{job}", "--instance", "{instance}", "--participant", "<owner-participant>", "--request-id", "{request_id}",
           "--outcome", "{outcome}", "--rationale", "<rationale>"),
    elsewhere=("job", "satisfied-elsewhere", "--help"),
    withdraw_replacement=("job", "withdraw-replacement", "{job}", "--instance", "{instance}", "--expect-run", "{run}", "--reason", "{reason}"),
    withdraw_start=("run", "withdraw-start", "{run}", "--instance", "{instance}", "--start-operation", "<start-operation>",
                    "--request-id", "{request_id}", "--reason", "{reason}"),
    take_manual=("job", "take-manual-control", "{job}", "--run", "{run}", "--instance", "{instance}", "--request-id", "{request_id}"),
    cancel=("job", "cancel", "{job}", "--run", "{run}", "--instance", "{instance}", "--reason", "{reason}"),
    complete=("job", "complete-run", "{job}", "--run", "{run}", "--instance", "{instance}", "--message", "<message>"),
    cancel_status=("job", "cancel-status", "{job}", "--run", "{run}", "--instance", "{instance}"),
    removal=("run", "settlement-preview", "{run}", "--instance", "{instance}", "--attempt", "{attempt}"),
)


def step(name, **operands):
    """One named command, in backticks for a refusal (082: `command_line.inline` of its filled words)."""
    from .. import command_line
    return command_line.inline(command_line.filled(STEPS[name], **dict(dict(reason="<reason>"), **operands)))


def _latest(store, kind, key):
    result = {}
    for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', kind), ('state', 'committed'),), order=('rowid',)):
        receipt = json.loads(row[0])
        result[receipt[key]] = receipt
    return result


def states(store):
    """Journal order, not wall time, decides the latest visibility of each Job."""
    result, highest = {}, {}
    for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', KIND), ('state', 'committed')), order=('rowid',)):
        receipt = json.loads(row[0])
        work = receipt['work_id']
        # A delayed mirror/replay must not undo a newer Authority decision: an Authority receipt below the highest
        # Authority revision seen for the Job is skipped. A native decision (no revision) is newer by journal order,
        # so it follows any earlier one, a loaded one included (08Y r1/r2).
        if 'authority_revision' in receipt:
            if highest.get(work, 0) > receipt['authority_revision']:
                continue
            highest[work] = receipt['authority_revision']
        result[work] = receipt
    return result


def legacy_states(store):
    """Read-only: the latest retired Run-level decision of each Run."""
    return _latest(store, LEGACY_KIND, "job_id")


def run_work(job):
    """The Job (Work id) a projected Run belongs to, or None for a Run with no Job."""
    receipt = (job.get("project_binding") or {}).get("receipt") or {}
    if receipt.get("work_id"):
        return receipt["work_id"]
    if (job.get("superseded") or {}).get("work_id"):
        return job["superseded"]["work_id"]
    if (job.get("host") or {}).get("work_id"):
        return job["host"]["work_id"]  # SCH-2h: a host Run has no stages
    for stage in job.get("stages") or []:
        if stage.get("work_id"):
            return stage["work_id"]
    return None


def decide(jobs, decisions, legacy, complete=True):
    """`{work_id: receipt}` of Job decisions, and the visibility of each Run.

    Scoped reads obey the same explicit Job decisions as complete reads.
    Legacy flags only apply to unbound historical Runs.
    """
    runs = {}
    for job in jobs:
        runs.setdefault(run_work(job), []).append(job["job_id"])
    works = {work: receipt for work, receipt in decisions.items()}
    archived = {work: receipt for work, receipt in works.items() if receipt["archived"]}
    visibility = {}
    for work, members in runs.items():
        for job_id in members:
            if work is None:
                receipt = legacy.get(job_id)
                visibility[job_id] = (bool(receipt and receipt["archived"]), receipt)
            else:
                visibility[job_id] = (work in archived, works.get(work))
    return works, visibility


def run_ended(job):
    """Every way a Run ends: completed, cancelled-and-settled, failed or superseded."""
    if job.get("superseded") is not None or job.get("owner_closure") or job.get("lifecycle") == "closed":
        return True
    if job.get("integration") is not None or job.get("integration_declined") is not None or job.get("successful_done") is not None:
        return True
    if (job.get("cancellation") or {}).get("shutdown") == "complete":
        return True
    stages = job.get("stages") or []
    if not stages:
        return False
    states_ = [stage.get("state") for stage in stages]
    if all(state in ENDED_STAGE_STATES for state in states_):
        return True
    # A failed Run is ended when its failure is terminal and what remains is
    # only blocked or planned behind it: nothing running, admitted or queued.
    # (A pending owner Start is refused separately, by `change`.)
    return any(state in FAILED_STAGE_STATES for state in states_) and all(state in ENDED_STAGE_STATES or state in WAITING_BEHIND_FAILURE for state in states_)


def terminal_outcome(work, runs, selection, states=None):
    """The Job's terminal outcome, or None. A Run's integration or owner-marked DONE is one;
    07H: a Run's disposition is `admission_drain.run_states`' (`states`), never read here."""
    if work.get("status") == "closed":
        return "closed: " + str(work.get("outcome") or "closed")
    if selection and (selection.get("done_receipt") or selection.get("satisfying_job_id")):
        return "done"
    for job in runs:
        how = (states or {}).get(job["job_id"], (None, None, None))[2]
        if how == "integrated":
            return "integrated (Run " + job["job_id"] + ")"
        if how == "done":
            return "owner-marked DONE (Run " + job["job_id"] + ")"
    return None


def integration_closure(store, work_id, run=None):
    """093 (PushCoin D57, owner 2026-12-22): the satisfying closure a Job's recorded integration makes, or None. THE one
    reading, used by job finish and job close (which close the Job on it, its receipt as the acceptance) and job
    export (which carries an archived open integrated Job closed on it). `{run, commit, receipt, rationale}`: the
    newest integration receipt (`job_integration.receipt_of`) of a Run the Job store binds to the Job (`run`: that Run
    only). The rationale is owner prose naming the integrated commit; candidate, verdict and Run identities ride the
    closure's acceptance line, never the prose an export carries."""
    from . import job_integration
    found = sorted(((receipt.get("recorded_at") or "", one, receipt) for one, _state in run_set(store, work_id) if run in (None, one)
                    for receipt in [job_integration.receipt_of(store, one)] if receipt is not None), key=lambda one: one[:2])
    if not found:
        return None
    at, run, receipt = found[-1]
    target = receipt.get("target") or {}
    commit = str(target.get("revision") or target.get("commit"))
    rationale = ("Integrated as " + commit + " (recorded by " + str((receipt.get("recorded_by") or {}).get("participant"))
                 + " with job record-integration at " + at + ")")
    return dict(run=run, commit=commit, receipt=receipt, rationale=rationale)


def check(work, display, runs, selection, unknown=(), states=None):
    """Raise the refusal naming the failing condition and its resolving command.
    `states` is `admission_drain.run_states` of these Runs."""
    states = states or {}
    job = display or work["work_id"]
    if terminal_outcome(work, runs, selection, states) is None:
        current = (selection or {}).get("acting_job_id") or (selection or {}).get("selected_job_id")
        how = ("record its outcome first: " + step("mark_done", job=job, run=current) + " "
               "when its Run delivered, or ") if current else "record its outcome first: "
        if work.get("status") == "open" and current and any(one.get("job_id") == current and (one.get("cancellation") or {}).get("shutdown") == "complete" for one in runs):
            _refuse("Job " + job + " cannot be archived: it is PARKED (Job open; its Run " + current + " was cancelled); resume it with "
                    + step("replace", job=job, run=current) + ", or close it with "
                    + step("close", job=job, outcome="cancelled") + ", then rerun " + step("archive", job=job))
        _refuse("Job " + job + " cannot be archived: it has no terminal outcome (status " + str(work.get("status")) + ", phase "
                + str(work.get("phase")) + "); " + how + "close it with " + step("close", job=job, outcome="<outcome>")
                + " or record delivery elsewhere (" + step("elsewhere") + "), then rerun " + step("archive", job=job))
    for run in unknown:
        _refuse("Job " + job + " cannot be archived: Run " + run + " is reserved but was never admitted; withdraw it with "
                + step("withdraw_replacement", job=job, run=run) + ", then rerun " + step("archive", job=job))
    for one in runs:
        if not run_ended(one) and is_host_run(one):
            # 057: a MANUAL host Run has no worker to stop; `job cancel` is never its exit.
            _refuse("Job " + job + " cannot be archived: its MANUAL host Run " + one["job_id"] + " is still open, and archive ends it "
                    "only as the authenticated owner; rerun " + step("archive", job=job) + " as the instance owner, or end it with "
                    + step("close", job=job, outcome="<outcome>") + " if the Job is still open")
        # 07H: every other Run must be terminal (`admission_drain.run_states`): cancel a live one, complete any other.
        live, terminal, _how = states.get(one["job_id"], (True, False, None))
        if is_host_run(one) or terminal:
            continue
        if live:
            _refuse("Job " + job + " cannot be archived: Run " + one["job_id"] + " is live; stop it with "
                    + step("cancel", job=job, run=one["job_id"]) + ", wait until " + step("cancel_status", job=job, run=one["job_id"])
                    + " reports shutdown complete, then rerun " + step("archive", job=job))
        _refuse("Job " + job + " cannot be archived: Run " + one["job_id"] + " is not terminal; record its completion with "
                + step("complete", job=job, run=one["job_id"]) + ", then rerun " + step("archive", job=job))


def _states(store, runs, operations):
    from .admission_drain import run_states
    return run_states(store, [one["job_id"] for one in runs], operations)


def is_host_run(job):
    """A projected 045 host Run: MANUAL, opened for a Job, with no stages."""
    return bool((job.get("host") or {}).get("run")) and not job.get("stages")


def host_ending(work, display, outcome):
    """The deterministic (reason, evidence) with which archiving a Job ends
    its open host Runs: the Job's terminal outcome, and a satisfied-elsewhere
    Job's typed delivering evidence. Deterministic so an exact retry replays."""
    job = display or work["work_id"]
    evidence = ["Job " + job + " " + outcome]
    if work.get("outcome") == "satisfied-elsewhere" and work.get("rationale"):
        from ..authority.satisfied_elsewhere import parse
        try:
            cited = parse(work["rationale"], work["work_id"])[1]
            evidence.append(cited["kind"] + " " + cited["reference"])
        except Exception:
            pass
    reason = ("Ended by the owner's archive of Job " + job + " (" + outcome + "): a MANUAL host Run has no worker to stop, "
              "so the Job's outcome ends it (owner ruling 2026-12-16)")
    return reason, evidence


def end_host_runs(store, authority, work, display, runs, selection, actor, states=None):
    """057: archiving a Job with a terminal outcome ends its open MANUAL host
    Runs (`host_phases.end_with_job`). Returns the Runs it ended."""
    from . import host_phases
    outcome = terminal_outcome(work, runs, selection, states)
    if outcome is None or authority is None:
        return []
    reason, evidence = host_ending(work, display, outcome)
    ended = []
    for run in host_phases.open_host_runs(store, work["work_id"]):
        host_phases.end_with_job(store, authority, run, reason=reason, evidence=evidence, actor=actor)
        ended.append(run)
    return ended


def job_document(store, operations, work_id, run_ids=()):
    """059 (performance): the status document of THIS Job's Runs only. A whole
    store's document derives every Run's attempt causes (seconds on a live
    store); archive needs the Runs bound, reserved or admitted for this Job,
    its host Runs and the Runs the Authority selects for it."""
    from . import host_phases, projection
    members = {run for run, _ in run_set(store, work_id)} | set(run_ids)
    members |= {run for run in host_phases.host_run_ids(store) if (host_phases.host_run_of(store, run) or {}).get("work_id") == work_id}
    return projection.status(store, operations, observed_at=store._now(), job_ids=sorted(members))


def run_set(store, work_id):
    """Every Run the Run store binds, reserves or admits for Job `work_id`, with its disposition.

    Read from the journals themselves (not a projection), so it can be
    re-derived inside the archive transaction and compared.
    """
    from . import creation, run_replacement
    connection = store._connection
    found = set()
    for row in read_rows(connection, 'operations', columns=('result',), equal=(('kind', creation.PROJECT_BIND_KIND), ('state', 'committed')), order=('rowid',)):
        value = json.loads(row[0])
        if isinstance(value, dict) and value.get('work_id') == work_id:
            found.add((value['job_id'], 'bound'))
    for row in read_rows(connection, 'stages', columns=('job_id',), equal=(('work_id', work_id),)):
        found.add((row[0], 'bound'))
    for reserved in run_replacement.reservations(connection):
        if reserved.get('work_id') != work_id:
            continue
        operation = reserved['operation_id']
        state = ('withdrawn' if run_replacement.withdrawn_in(connection, operation) is not None
                 else 'admitted' if run_replacement.admitted_in(connection, operation) else 'reserved')
        found.add((reserved['job_id'], state))
    return found


def _identity(store, work_id):
    from . import job_integration, owner_phase_start
    runs = run_set(store, work_id)
    members = sorted({job_id for job_id, _ in runs})
    phases = {job_id: job_integration._phase_identity(store, job_id) for job_id in members}
    pending = sorted(job_id for job_id in members if owner_phase_start.pending(store, job_id))
    return runs, phases, pending


def change(store, work, *, display, archived, operation_id, actor, operations, selection=None, run_ids=(), authority=None):
    """Archive or restore Job `work` (the Authority's projected Work row).

    `run_ids` are the Runs the Authority currently selects for this Job; one
    this store never admitted is unfinished. Compare-and-commit: the Job's
    whole Run set, each Run's phase identity and pending Starts are read
    before the decision and re-derived inside the write transaction.

    057 (owner ruling 2026-12-16): with `authority` (to authenticate the
    owner), archiving a Job with a terminal outcome ends its open MANUAL host
    Runs, but only once every other condition passes, so a refused archive
    ends nothing.
    """
    boundaries.identity(operation_id, "archive operation identity")
    if type(archived) is not bool or not isinstance(actor, dict) or actor.get("authority_uuid") != store.authority_uuid or not actor.get("principal") or not actor.get("participant"):
        _refuse("archive requires the authenticated owner binding; run it as the instance owner")
    work_id = work["work_id"]
    job = display or work_id
    signature = job_signature(KIND, dict(work_id=work_id, archived=archived, actor=actor))
    found, receipt = store.replay(operation_id, signature, kind=KIND)
    if found:
        return receipt
    from . import projection
    if archived and authority is not None:
        before = _identity(store, work_id)
        document = job_document(store, operations, work_id, run_ids)
        runs = [one for one in document["jobs"] if run_work(one) == work_id]
        unknown = [run for run in run_ids if run not in {one["job_id"] for one in runs}]
        unknown += sorted(run for run, state in before[0] if state == "reserved" and run not in unknown and run not in {one["job_id"] for one in runs})
        states = _states(store, runs, operations)
        check(work, display, [one for one in runs if not is_host_run(one)], selection, unknown, states)
        if not before[2]:
            end_host_runs(store, authority, work, display, runs, selection, actor, states)
    before = _identity(store, work_id)
    document = job_document(store, operations, work_id, run_ids)
    runs = [one for one in document["jobs"] if run_work(one) == work_id]
    known = {one["job_id"] for one in runs}
    unknown = [run for run in run_ids if run not in known]
    unknown += sorted(run for run, state in before[0] if state == "reserved" and run not in known and run not in unknown)
    if archived:
        check(work, display, runs, selection, unknown, _states(store, runs, operations))
        for run in before[2]:
            _refuse("Job " + job + " cannot be archived: Run " + run + " has an owner Start pending; withdraw it with "
                    + step("withdraw_start", run=run) + ", then rerun " + step("archive", job=job))

    def apply(connection):
        if _identity(store, work_id) != before:
            _refuse("Job " + job + " changed while it was being archived (a Run was bound, reserved, admitted or changed phase); "
                    "check it with " + step("status") + ", then rerun " + step("archive" if archived else "restore", job=job) + " with a new operation")
        return dict(work_id=work_id, display_id=display, archived=archived, operation_id=operation_id,
                    runs=sorted(known | {run for run, _ in before[0]}), recorded_at=store._now(), recorded_by=actor)

    return store.transact(operation_id, KIND, signature, apply)


def _archive_safety(store, control, work_id, runs, integration_account):
    """Positive cessation from the actual resource owners, including old episodes. 07W: a cancelled Run whose
    cleanup is outstanding refuses first through THE ONE GUARD (`cancellation.require_cleaned`, naming
    `run settle-attempt`), never through this check's removal advice."""
    from . import admission_drain, cancellation, ending, episodes, scheduler, submission
    from ..worker_manager import attempts, owner_phase_start as custody
    members = {run['job_id'] for run in runs}
    for run in runs:
        cancellation.require_cleaned(store, run['job_id'], control)
    def refuse(condition, identity, how):
        _refuse('Job ' + work_id + ' cannot be archived: ' + condition + ' ' + identity + '; ' + how + ', then retry ' + step('archive', job=work_id))
    # The serving scheduler (a daemon, not an operator step) owns these.
    scheduled = 'the serving scheduler must finish it (' + step('status') + ' shows it)'
    def removal(attempt, run=None):
        # The attempt's own removal (02U): the preview is read-only and, with
        # the manager stopped, prints the `run settlement-remove R` that
        # settles the runtime, its allocation and any review custody.
        if run is None:
            allocation = scheduler.allocation_of(store, attempt)
            stage = allocation and submission.stage_row(store, allocation['stage_id'])
            run = stage['job_id'] if stage else None
        if run is None:
            return scheduled
        return 'preview its removal with ' + step('removal', run=run, attempt=attempt) + ' and run the removal it prints'
    for effect in admission_drain.pending_effects(store):
        if effect['job_id'] in members:
            refuse('outstanding launch', effect['operation_id'], scheduled)
    for pending in ending.pending_endings(store):
        if pending['job_id'] in members:
            refuse('unfinished ending', pending['attempt_id'], scheduled)
    for run in runs:
        for stage in submission.stages_of(store, run['job_id']):
            for allocation in scheduler.allocation_rows(store, stage['stage_id']):
                if allocation['allocation_state'] != 'released' or scheduler.settlement_pending(store, allocation['assignment_id']):
                    refuse('unsettled allocation', allocation['assignment_id'], removal(allocation['assignment_id'], run['job_id']))
            if stage['kind'] == 'integration':
                for episode in episodes.episodes_of(store, stage['stage_id']):
                    if scheduler.allocation_of(store, episode['attempt_id']) is None:
                        continue
                    account = None if integration_account is None else integration_account(episodes.attempting(stage, episode))
                    if integration_account is None or account is not None and not account.get('committed'):
                        refuse('pending or uncertain integration', episode['attempt_id'], scheduled)
    runtimes = attempts.runtime_recovery_inventory(control)
    for record in runtimes:
        fixed = record['runtime']['assignment']
        if fixed['work_ref'] == dict(authority_uuid=store.authority_uuid, work_id=work_id):
            if not (admission_drain._settled_runtime(record) or custody._ceased(control, record)):
                refuse('live or uncertain runtime', record['attempt_id'], removal(record['attempt_id']))
    for offer in admission_drain._unsettled_offers(control, runtimes):
        if offer['work_id'] == work_id and offer['authority_uuid'] == store.authority_uuid:
            refuse('unsettled offer', offer['offer_id'], scheduled)
    for line in read_rows(control._connection, 'review_lines', columns=('line_id',), equal=(('authority_uuid', store.authority_uuid), ('work_id', work_id))):
        for table, key in (('line_writers', 'writer_id'), ('review_attachments', 'attachment_id')):
            for active in read_rows(control._connection, table, columns=(key, 'runtime_attempt_id'), equal=(('line_id', line['line_id']), ('state', 'active'))):
                refuse('unreleased custody', active[0], removal(active[1]))


def mirror(store, receipt):
    """The exact Authority receipt, with Authority order independent of mirror order."""
    from ..contracts import digest
    operation = 'authority-archive:' + digest(dict(operation=receipt['operation_id']))[7:]
    return store.transact(operation, KIND, job_signature(KIND, receipt), lambda connection: receipt)


def change_authorized(store, authority, owner, *, work, archived, operation_id, operations, control, integration_account=None):
    """S7 owner API; S6 wires the CLI after this slice. No cross-store locks.

    Commit at Authority, then mirror its immutable receipt. Exact retry heals
    the crash cut without rechecking old eligibility or undoing a later restore.
    """
    from ..authority import job_archive as archive, Refusal
    from . import projection
    core = authority._core
    work_id, actor, signature = archive.intent(core, owner, work, archived, operation_id)
    if store.authority_uuid != authority.authority_uuid:
        raise Refusal('archive stores belong to different Authorities')
    receipt = archive.replay(core, operation_id, signature)
    if receipt is not None:
        mirror(store, receipt)
        return receipt
    expected = core._store.read_snapshot(lambda: dict(work=authority.project_work(work_id), selection=authority.job_runs(work_id), archive=authority.job_archive(work_id)))
    from . import admission_drain
    versions = (admission_drain.revision(store), admission_drain.revision(control))
    before = _identity(store, work_id)
    if archived and expected['work']['status'] != 'closed':
        raise Refusal('Job is open; close it with ' + step('close', job=work_id, outcome='<outcome>') + ' before ' + step('archive', job=work_id))
    document = job_document(store, operations, work_id, [row['job_id'] for row in expected['selection']['history']])
    runs = [one for one in document['jobs'] if run_work(one) == work_id]
    known = {one['job_id'] for one in runs}
    if archived:
        pending = archive.pending(core, expected['selection'])
        if pending:
            _refuse('pending replacement Run ' + pending[-1]['job_id'] + '; withdraw it with ' + step('withdraw_replacement', job=work_id, run=pending[-1]['job_id']))
        required = {row['job_id'] for row in expected['selection']['history'] if row['disposition'] != 'replacement-withdrawn'}
        unknown = sorted(required - known | {run for run, state in before[0] if state == 'reserved'})
        if before[2]:
            _refuse('pending owner Start for Run ' + before[2][0] + '; withdraw it with ' + step('withdraw_start', run=before[2][0]))
        _archive_safety(store, control, work_id, runs, integration_account)
        display = authority.work_display_id(work_id)
        states = _states(store, runs, operations)
        check(expected['work'], display, [one for one in runs if not is_host_run(one)], expected['selection'], unknown, states)
        if any(is_host_run(one) and not run_ended(one) for one in runs) and (
                _identity(store, work_id) != before or versions != (admission_drain.revision(store), admission_drain.revision(control))):
            _refuse('Run state changed; inspect ' + step('view', job=work_id) + ' and retry with a new operation id')
        if end_host_runs(store, authority, expected['work'], display, runs, expected['selection'], actor, states):
            # The host records just written are this act's own; compare from here.
            versions, before = (admission_drain.revision(store), admission_drain.revision(control)), _identity(store, work_id)
            document = job_document(store, operations, work_id, [row['job_id'] for row in expected['selection']['history']])
            runs = [one for one in document['jobs'] if run_work(one) == work_id]
        check(expected['work'], display, runs, expected['selection'], unknown, _states(store, runs, operations))
    if _identity(store, work_id) != before or versions != (admission_drain.revision(store), admission_drain.revision(control)):
        _refuse('Run state changed; inspect ' + step('view', job=work_id) + ' and retry with a new operation id')
    receipt = archive.record(core, owner, work=work_id, archived=archived, operation_id=operation_id, expected=expected, runs=known)
    mirror(store, receipt)
    return receipt


def select(document, mode="visible"):
    """Filter Jobs and, with them, their Runs; list views then collapse them (`current_runs`)."""
    if mode not in MODES:
        raise ValueError("unknown archive filter: " + str(mode))
    keep = lambda row: mode == "all" or bool(row.get("archived", False)) == (mode == "archived")
    result = dict(document, archive_filter=mode, known_job_ids=document.get("known_job_ids", [job["job_id"] for job in document.get("jobs", [])]),
                  jobs=[job for job in document.get("jobs", []) if keep(job)])
    for member in ("works", "job_rows"):  # 08Y r2: a Job row carries its Job's archived flag
        if member in document:
            result[member] = [row for row in document[member] if keep(row)]
    return result


def host_ended_open_jobs(document):
    """07D (owner 2026-12-18): the open Jobs whose every Run is an ended host
    Run (ended by the owner's end-host-run). Their Runs are history only: the Job is listed
    by its own row (PARKED), never by a closed host Run."""
    members = {}
    for job in document.get("jobs", []):
        if isinstance(job, dict) and run_work(job) is not None:
            members.setdefault(run_work(job), []).append(job)
    return {work.get("work_id") for work in document.get("works", []) if isinstance(work, dict) and work.get("status") == "open"
            and members.get(work.get("work_id"))
            and all(is_host_run(job) and job.get("lifecycle") == "closed" for job in members[work.get("work_id")])}


def current_runs(document):
    """`(rows, earlier)`: ONE list row per Job, its current Run; older Runs only in detail.

    Owner ruling 2026-12-13 (03L): the list is Job -> current Run. The current
    Run is the one the Authority currently selects for the Job (the Work row's
    `run_selection`: acting, else selected; never the nomination's first Run)
    when it has a row, otherwise the latest not superseded, otherwise the latest.
    `earlier[current_job_id]` lists that Job's other Runs, newest first. A Run
    with no Job keeps its own row. Rows keep document order; nothing is removed
    from the document, so every Run stays reachable by its full UUID.
    """
    jobs = [job for job in document.get("jobs", []) if isinstance(job, dict)]
    selected = {work.get("work_id"): (work.get("run_selection") or {}).get("acting_job_id") or (work.get("run_selection") or {}).get("selected_job_id")
                for work in document.get("works", []) if isinstance(work, dict)}
    groups = {}
    for job in jobs:
        work = run_work(job)
        if work is not None:
            groups.setdefault(work, []).append(job)
    current, earlier = {}, {}
    ended = host_ended_open_jobs(document)
    for work, members in groups.items():
        if work in ended:
            continue  # 07D: listed by the Job's own row (work_views.backlog)
        latest = sorted(members, key=lambda job: str(job.get("created_at") or ""))
        # SCH-2h: an open host Run opened for the Job is its current Run.
        hosted = [job for job in latest if (job.get("host") or {}).get("run") and job.get("lifecycle") == "open"]
        chosen = (hosted[-1] if hosted else None) or (next((job for job in members if job.get("job_id") == selected.get(work)), None)
                  or next((job for job in reversed(latest) if not job.get("superseded")), None) or latest[-1])
        current[work] = chosen["job_id"]
        earlier[chosen["job_id"]] = [job for job in reversed(latest) if job is not chosen]
    rows = [job for job in jobs if run_work(job) is None or current.get(run_work(job)) == job["job_id"]]
    return rows, earlier


def earlier_line(runs):
    return "Earlier Runs: " + "; ".join(str(job.get("job_id")) + (" SUPERSEDED" if job.get("superseded") else "") for job in runs)


def arguments(parser):
    parser.add_argument("--archive", choices=MODES, default="visible",
                        help="Job visibility: visible (default), archived, or all; an archived Job's Runs go with it")


def argv(mode):
    return [] if mode == "visible" else ["--archive", mode]


# 046: archived Jobs and their Runs are published BESIDE the live status
# document, not in it. Live, 74 archived Runs were 7.9 MB of a 12 MB compact
# document and pushed it over the TUI's 16 MiB view bound. `split` takes them
# out; `merge` puts them back, so every reader that needs them (`--archive
# archived|all`, `view --run <archived Run>`, `status --snapshot`) sees the
# same document as before through an explicit second read.
ARCHIVE_SCHEMA = "baton.v12.status-archive/1"
ARCHIVE_MARKER = "archive_document"
_ARCHIVED_MEMBERS = ("jobs", "works", "job_rows")
_ARCHIVED_TABLES = ("recovery_endings", "recovery_outputs")


def _archived_works(document):
    works = {work.get("work_id") for work in document.get("works") or [] if isinstance(work, dict) and work.get("archived")}
    works.update(work for work, receipt in (document.get("work_archives") or {}).items() if isinstance(receipt, dict) and receipt.get("archived"))
    return works - {None}


def split(document):
    """`(live, archived)`: the live document without archived Jobs, their Runs, Job rows and attempt recovery facts.

    `archived` is None when nothing is archived; then `live` is `document`
    itself, unchanged. Otherwise `live` carries `archive_document` naming what
    left it (counts; the publisher adds the archive's digest) and the full
    `known_job_ids`, so a Run's Job is never mistaken for backlog when the
    archive is not read.
    """
    works = _archived_works(document)
    archived_jobs = [job for job in document.get("jobs") or [] if isinstance(job, dict) and job.get("archived") is True]
    if not archived_jobs and not works:
        return document, None
    archived = {"schema": ARCHIVE_SCHEMA, "jobs": archived_jobs,
                "works": [work for work in document.get("works") or [] if isinstance(work, dict) and work.get("work_id") in works],
                "job_rows": [row for row in document.get("job_rows") or [] if isinstance(row, dict) and row.get("work_id") in works]}
    live = dict(document)
    archived["positions"] = {}
    for member in _ARCHIVED_MEMBERS:
        if member in document:
            moved = {id(one) for one in archived[member]}
            live[member] = [one for one in document[member] if id(one) not in moved]
            archived["positions"][member] = [index for index, one in enumerate(document[member]) if id(one) in moved]
    # A Job row repeats the document's `observed_at`; held out of the archive
    # (and restored by `merge`) so an unchanged archive keeps its bytes and is
    # neither rewritten nor re-read on every publication.
    observed = document.get("observed_at")
    if archived["job_rows"] and all(row.get("observed_at") == observed for row in archived["job_rows"]):
        archived["job_rows"] = [{key: value for key, value in row.items() if key != "observed_at"} for row in archived["job_rows"]]
        archived["job_rows_observed_at"] = "document"
    # The instance-wide recovery tables are keyed by attempt; an archived
    # Run's attempts go with it.
    attempts = {stage.get("attempt_id") for job in archived_jobs for stage in job.get("stages") or [] if isinstance(stage, dict)} - {None}
    for member in _ARCHIVED_TABLES:
        table = document.get(member)
        if isinstance(table, dict):
            archived[member] = {key: value for key, value in table.items() if key in attempts}
            live[member] = {key: value for key, value in table.items() if key not in attempts}
    added = "known_job_ids" not in document
    if added:
        live["known_job_ids"] = [job.get("job_id") for job in document.get("jobs") or [] if isinstance(job, dict)]
    live[ARCHIVE_MARKER] = dict(schema=ARCHIVE_SCHEMA, jobs=len(archived["jobs"]), works=len(archived["works"]),
                                job_rows=len(archived["job_rows"]), known_job_ids_added=added)
    return live, archived


def merge(live, archived):
    """The whole document again: `live` with the archived members it names restored.

    Each archived entry returns to its original position, so list order is
    the order of the document `split` was given; an id present in both (a Job
    restored between the two publications) keeps its live entry.
    """
    marker = live.get(ARCHIVE_MARKER)
    if not isinstance(marker, dict):
        return live
    if not isinstance(archived, dict) or archived.get("schema") != ARCHIVE_SCHEMA:
        raise ValueError("the archive document beside this status document is not " + ARCHIVE_SCHEMA)
    document = {key: value for key, value in live.items() if key != ARCHIVE_MARKER}
    if marker.get("known_job_ids_added"):
        document.pop("known_job_ids", None)
    keys = {"jobs": "job_id", "works": "work_id", "job_rows": "work_id"}
    for member, key in keys.items():
        extra = archived.get(member) or []
        if not isinstance(extra, list) or not all(isinstance(one, dict) for one in extra):
            raise ValueError("the archive document's " + member + " are a list of documents")
        if member not in live and not extra:
            continue
        present = {one.get(key) for one in live.get(member) or [] if isinstance(one, dict)}
        positions = (archived.get("positions") or {}).get(member) or []
        if not isinstance(positions, list) or len(positions) != len(extra) or not all(type(index) is int for index in positions):
            positions = [len(live.get(member) or []) + len(extra)] * len(extra)
        if member == "job_rows" and archived.get("job_rows_observed_at") == "document":
            extra = [dict(one, observed_at=live.get("observed_at")) for one in extra]
        merged = list(live.get(member) or [])
        for index, one in sorted(zip(positions, extra), key=lambda pair: pair[0]):
            if one.get(key) not in present:
                merged.insert(min(index, len(merged)), one)
        document[member] = merged
    for member in _ARCHIVED_TABLES:
        extra = archived.get(member)
        if extra is None:
            continue
        if not isinstance(extra, dict) or not isinstance(live.get(member), dict):
            raise ValueError("the archive document's " + member + " are a table by attempt")
        document[member] = dict(extra, **live[member])
    return document


# The published pair: `status.json` (live) and `status-archive.json` beside it.
ARCHIVE_FILE = "status-archive.json"
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
_archive_cache = {}


def published(document):
    """08B: what a status document publishes -- every Job objective as its summary (`work_views.summarized`)."""
    from .work_views import summarized
    return summarized(document)


def compact(document):
    """The published serialization: no indentation, no padding (046)."""
    return json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def archive_path(place):
    """The archive document published beside the status document at `place`."""
    from pathlib import Path
    return Path(place).with_name(ARCHIVE_FILE)


def digest(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()


def read_archive(place, marker, *, limit=MAX_ARCHIVE_BYTES):
    """The archive beside status document `place` that `marker` names, verified by digest.

    Read on demand and held by digest: an unchanged archive is parsed once,
    not on every refresh. Raises ValueError when it is missing, oversized or
    not the one the live document names (a publication in between; the next
    read pairs them again).
    """
    wanted = marker.get("sha256") if isinstance(marker, dict) else None
    path = archive_path(place)
    held = _archive_cache.get(str(path))
    if wanted is not None and held is not None and held[0] == wanted:
        return held[1]
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
    except OSError as failure:
        raise ValueError("the archive document " + str(path) + " could not be read (" + type(failure).__name__ + ")") from failure
    if len(data) > limit:
        raise ValueError("the archive document " + str(path) + " is over " + str(limit) + " bytes")
    found = digest(data)
    if wanted is not None and found != wanted:
        raise ValueError("the archive document " + str(path) + " is not the one this status document names; it was republished in between")
    try:
        archived = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as failure:
        raise ValueError("the archive document " + str(path) + " is not one JSON document") from failure
    _archive_cache[str(path)] = (found, archived)
    return archived


def write_live(place, live):
    """Write only the live status document, compact, atomically and durably
    (`baton_v12.durable.replace`). 047c: the publisher's re-render of an
    unchanged store rewrites this alone; the archive beside it is left
    byte-for-byte."""
    durable.replace(place, compact(live) + b"\n", mode=0o666)


def publish(place, document):
    """Write `document` as the live status document at `place` and its archive beside it.

    Both are written compact, atomically and durably (`baton_v12.durable.replace`).
    The archive goes first, and only when its bytes changed, so a live
    document never names an archive that is not yet there; with nothing
    archived the archive file is removed after the live document no longer
    names it.
    """
    from pathlib import Path
    place = Path(place)
    live, archived = split(published(document)) if isinstance(document, dict) else (document, None)
    beside = archive_path(place)
    if archived is not None:
        data = compact(archived)
        live[ARCHIVE_MARKER]["sha256"] = digest(data)
        try:
            current = beside.read_bytes() if beside.stat().st_size == len(data) else None
        except FileNotFoundError:
            current = None
        if current != data:
            durable.replace(beside, data, mode=0o666)
    write_live(place, live)
    if archived is None:
        try:
            beside.unlink()
        except FileNotFoundError:
            pass
    return live, archived
