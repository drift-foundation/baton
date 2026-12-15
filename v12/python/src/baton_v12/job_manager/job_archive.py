"""Durable owner visibility of Jobs (code: Work), independent of execution disposition.

03H (owner ruling 2026-12-13): archiving applies to Jobs only, never Runs
(code: Job). A Job is archivable once it has a terminal outcome AND every one
of its Runs has ended. An archived Job and all of its Runs leave the default
view together; `--archive archived|all` shows them and restore brings them
back. Nothing is deleted. A superseded, cancelled or failed Run is history
under its Job and is never archived on its own.

MIGRATION. Receipts written by the retired Run-level `archive-job` verb
(`LEGACY_KIND`) are honoured READ-ONLY and never written again: a Run with no
Job keeps its last legacy decision, and a Job none of whose own decisions
exists is archived when every Run it has was legacy-archived, so nothing that
was hidden before reappears. A Job-level receipt always wins.
"""

from ..records import read_rows
import json

from ..contracts import ContractRefusal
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
COMMAND = "manager archive-work --instance INSTANCE --job {job} --operation NEW_UUID"
RESTORE = "manager restore-work --instance INSTANCE --job {job} --operation NEW_UUID"


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _latest(store, kind, key):
    result = {}
    for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', kind), ('state', 'committed'),), order=('rowid',)):
        receipt = json.loads(row[0])
        result[receipt[key]] = receipt
    return result


def states(store):
    """Journal order, not wall time, decides the latest visibility of each Job."""
    return _latest(store, KIND, "work_id")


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

    The migration rule needs every Run of a Job; a status read scoped to some
    Runs (`complete=False`) falls back to each Run's own legacy decision.
    """
    runs = {}
    for job in jobs:
        runs.setdefault(run_work(job), []).append(job["job_id"])
    works = {work: receipt for work, receipt in decisions.items()}
    for work, members in runs.items():
        if work is None or work in works:
            continue
        old = [legacy.get(job_id) for job_id in members]
        if complete and members and all(receipt and receipt["archived"] for receipt in old):
            works[work] = dict(work_id=work, archived=True, migrated_from=old)
    archived = {work: receipt for work, receipt in works.items() if receipt["archived"]}
    visibility = {}
    for work, members in runs.items():
        for job_id in members:
            if work is None or (not complete and work not in works):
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


def terminal_outcome(work, runs, selection):
    """The Job's terminal outcome, or None. A Run's integration or owner-marked DONE is one."""
    if work.get("status") == "closed":
        return "closed: " + str(work.get("outcome") or "closed")
    if selection and (selection.get("done_receipt") or selection.get("satisfying_job_id")):
        return "done"
    for job in runs:
        if job.get("integration") is not None:
            return "integrated (Run " + job["job_id"] + ")"
        if job.get("successful_done") is not None:
            return "owner-marked DONE (Run " + job["job_id"] + ")"
    return None


def check(work, display, runs, selection, unknown=()):
    """Raise the refusal naming the failing condition and its resolving command."""
    job = display or work["work_id"]
    if terminal_outcome(work, runs, selection) is None:
        current = (selection or {}).get("acting_job_id") or (selection or {}).get("selected_job_id")
        how = ("record its outcome first: `manager mark-done --instance INSTANCE --job " + current + " --request NEW_UUID --reason REASON` "
               "when its Run delivered, or ") if current else "record its outcome first: "
        if work.get("status") == "open" and current and any(one.get("job_id") == current and (one.get("cancellation") or {}).get("shutdown") == "complete" for one in runs):
            _refuse("Job " + job + " cannot be archived: it is PARKED (Work open; its Run " + current + " was cancelled); resume it with "
                    "`manager replace-run --instance INSTANCE --job " + job + " --expect-run " + current + " --request-id NEW_UUID --reason TEXT` (or `start-work`), or close it with "
                    "`baton-v12-stack disposition close --participant OWNER --work " + job + " --operation-id NEW_UUID --outcome cancelled --rationale TEXT`, "
                    "then rerun `" + COMMAND.format(job=job) + "`")
        _refuse("Job " + job + " cannot be archived: it has no terminal outcome (status " + str(work.get("status")) + ", phase "
                + str(work.get("phase")) + "); " + how + "close it with `baton-v12-stack disposition close --participant OWNER --work "
                + job + " --operation-id NEW_UUID --outcome OUTCOME --rationale TEXT` or `baton-v12-stack disposition satisfied-elsewhere ...`, "
                "then rerun `" + COMMAND.format(job=job) + "`")
    for run in unknown:
        _refuse("Job " + job + " cannot be archived: Run " + run + " is reserved but was never admitted; withdraw it with "
                "`manager withdraw-replacement --instance INSTANCE --job " + job + " --expect-run " + run + " --reason REASON`, "
                "then rerun `" + COMMAND.format(job=job) + "`")
    for one in runs:
        if not run_ended(one):
            states_ = sorted({str(stage.get("state")) for stage in one.get("stages") or []}) or ["not started"]
            _refuse("Job " + job + " cannot be archived: Run " + one["job_id"] + " has not ended (" + ", ".join(states_) + "); stop it with "
                    "`manager cancel-job --instance INSTANCE --job " + one["job_id"] + " --reason REASON`, wait until `baton-v12-stack status` "
                    "shows it CANCELLED, then rerun `" + COMMAND.format(job=job) + "`")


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


def change(store, work, *, display, archived, operation_id, actor, operations, selection=None, run_ids=()):
    """Archive or restore Job `work` (the Authority's projected Work row).

    `run_ids` are the Runs the Authority currently selects for this Job; one
    this store never admitted is unfinished. Compare-and-commit: the Job's
    whole Run set, each Run's phase identity and pending Starts are read
    before the decision and re-derived inside the write transaction.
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
    before = _identity(store, work_id)
    document = projection.status(store, operations, observed_at=store._now())
    runs = [one for one in document["jobs"] if run_work(one) == work_id]
    known = {one["job_id"] for one in runs}
    unknown = [run for run in run_ids if run not in known]
    unknown += sorted(run for run, state in before[0] if state == "reserved" and run not in known and run not in unknown)
    if archived:
        check(work, display, runs, selection, unknown)
        for run in before[2]:
            _refuse("Job " + job + " cannot be archived: Run " + run + " has an owner Start pending; withdraw it with "
                    "`manager withdraw-start --instance INSTANCE --job " + run + " --start-operation START --operation NEW_UUID --reason REASON`, "
                    "then rerun `" + COMMAND.format(job=job) + "`")

    def apply(connection):
        if _identity(store, work_id) != before:
            _refuse("Job " + job + " changed while it was being archived (a Run was bound, reserved, admitted or changed phase); "
                    "check it with `baton-v12-stack status`, then rerun `" + (COMMAND if archived else RESTORE).format(job=job) + "` with a new operation")
        return dict(work_id=work_id, display_id=display, archived=archived, operation_id=operation_id,
                    runs=sorted(known | {run for run, _ in before[0]}), recorded_at=store._now(), recorded_by=actor)

    return store.transact(operation_id, KIND, signature, apply)


def select(document, mode="visible"):
    """Filter Jobs and, with them, their Runs; list views then collapse them (`current_runs`)."""
    if mode not in MODES:
        raise ValueError("unknown archive filter: " + str(mode))
    keep = lambda row: mode == "all" or bool(row.get("archived", False)) == (mode == "archived")
    result = dict(document, archive_filter=mode, known_job_ids=document.get("known_job_ids", [job["job_id"] for job in document.get("jobs", [])]),
                  jobs=[job for job in document.get("jobs", []) if keep(job)])
    if "works" in document:
        result["works"] = [work for work in document["works"] if keep(work)]
    return result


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
    for work, members in groups.items():
        latest = sorted(members, key=lambda job: str(job.get("created_at") or ""))
        # SCH-2h: an open host Run opened for the Job is its current Run.
        hosted = [job for job in latest if (job.get("host") or {}).get("run") and job.get("lifecycle") == "open"]
        chosen = (hosted[-1] if hosted else None) or (next((job for job in members if job.get("job_id") == selected.get(work)), None)
                  or next((job for job in reversed(latest) if not job.get("superseded")), None) or latest[-1])
        current[work] = chosen["job_id"]
        earlier[chosen["job_id"]] = [job for job in reversed(latest) if job is not chosen]
    rows = [job for job in jobs if run_work(job) is None or current[run_work(job)] == job["job_id"]]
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
# archived|all`, `view --job <archived Run>`, `status --snapshot`) sees the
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
    """Write only the live status document, compact and atomically (sibling
    temporary, then rename). 047c: the publisher's re-render of an unchanged
    store rewrites this alone; the archive beside it is left byte-for-byte."""
    import os
    from pathlib import Path
    place = Path(place)
    temporary = place.with_suffix(".json.tmp")
    temporary.write_bytes(compact(live) + b"\n")
    os.replace(temporary, place)


def publish(place, document):
    """Write `document` as the live status document at `place` and its archive beside it.

    Both are written compact and atomically (sibling temporary, then rename).
    The archive goes first, and only when its bytes changed, so a live
    document never names an archive that is not yet there; with nothing
    archived the archive file is removed after the live document no longer
    names it.
    """
    import os
    from pathlib import Path
    place = Path(place)
    live, archived = split(document) if isinstance(document, dict) else (document, None)
    beside = archive_path(place)
    if archived is not None:
        data = compact(archived)
        live[ARCHIVE_MARKER]["sha256"] = digest(data)
        try:
            current = beside.read_bytes() if beside.stat().st_size == len(data) else None
        except FileNotFoundError:
            current = None
        if current != data:
            temporary = beside.with_suffix(".json.tmp")
            temporary.write_bytes(data)
            os.replace(temporary, beside)
    write_live(place, live)
    if archived is None:
        try:
            beside.unlink()
        except FileNotFoundError:
            pass
    return live, archived
