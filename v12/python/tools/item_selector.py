"""Typed Job (J) and Run (R) selectors for the CLI (01L slice S6a).

DESIGN section 15 notation: J is an existing full Work ID or its exact stable
display ID; R is an existing Run (code: Job) identity. A Job action resolves J
exactly in the selected Authority and PINS the current Run selection revision
once; before its effect the pin is checked again, so a concurrent replacement
refuses instead of silently retargeting the effect to the new Run. A Run
action takes R and refuses a J in that slot; a Job action refuses an R.

Reads only: every lookup goes through the Authority's own read API
(`resolve_work`, `job_runs`, `work_snapshot`), never the store's tables.
"""
from collections import namedtuple
import re

from baton_v12.contracts import ContractRefusal

# A Run identity minted for new Runs is a canonical UUIDv4.
_RUN_UUID = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
# The two J spellings (authority/display.py): full canonical and compact display.
_FULL_JOB = re.compile(r"\A([0-9a-f]{8})-W[1-9][0-9]*\Z")
_DISPLAY_JOB = re.compile(r"\A(?:[A-Z0-9]{3}|W[1-9][0-9]*(?:-[1-9][0-9]*)?)\Z")

Pin = namedtuple("Pin", "authority_uuid work_id display_id revision selected_run acting_run")


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def looks_like_job(value):
    return type(value) is str and bool(_FULL_JOB.match(value) or _DISPLAY_JOB.match(value))


def looks_like_run(value):
    return type(value) is str and bool(_RUN_UUID.match(value))


def _status_hint(job):
    """`job status J` in its CURRENT spelling, read from the rename table."""
    from tools import cli_renames
    return "`" + cli_renames.spelling(("work", "show")) + " " + job + " --instance <instance.json>`"


def _owning_job(authority, run):
    """The J whose Run history names `run`, read through the Authority."""
    for work in authority.work_snapshot()["works"]:
        history = authority.job_runs(work["work_id"])
        if any(entry.get("job_id") == run for entry in history["history"]) or run in (
                history["selected_job_id"], history["acting_job_id"]):
            return work.get("display_id") or work["work_id"]
    return None


def job(authority, value):
    """Resolve J exactly in this Authority and pin its current Run selection."""
    from baton_v12.authority import Refusal

    if type(value) is not str or not value:
        _refuse("a Job action takes a Job ID (a display ID such as 0AB or the full <8 hex>-W<n> identity)")
    if looks_like_run(value):
        owner = _owning_job(authority, value)
        _refuse(value + " is a Run identity, and this action takes a Job ID"
                + ("; that Run belongs to Job " + owner + ": retry with " + owner if owner
                   else "; no Job of this Authority names that Run. List Jobs with `baton-v12-stack status --instance <instance.json>`"))
    found = _FULL_JOB.match(value)
    if not found and not _DISPLAY_JOB.match(value):
        _refuse(repr(value) + " is not a Job ID; use a display ID such as 0AB or the full <8 hex>-W<n> identity "
                "(names are not identifiers). List Jobs with `baton-v12-stack status --instance <instance.json>`")
    try:
        work_id = authority.resolve_work(value)
        runs = authority.job_runs(work_id)
        display = authority.work_display_id(work_id)
    except Refusal as refusal:
        # A full ID this Authority does not hold, minted under another
        # Authority's prefix, is named as foreign (never prefix-selected).
        if found and found.group(1) != authority.authority_uuid[:8]:
            _refuse("Job " + value + " is not in this Authority: its prefix " + found.group(1) + " is another Authority's, "
                    "not this instance's " + authority.authority_uuid[:8] + "...; select the instance that owns it with --instance")
        _refuse(str(refusal) + ". List Jobs with `baton-v12-stack status --instance <instance.json>`")
    return Pin(authority.authority_uuid, work_id, display, runs["revision"], runs["selected_job_id"], runs["acting_job_id"])


def unread_selection(authority, value):
    """The work id of a well-formed J this Authority holds whose Run selection cannot be read, else None.

    Job 05U round 4 (U3): `job status J` is the recovery view, and a Run
    selection that cannot be read is that view's own UNKNOWN to report with
    where to look. Every act on J still goes through `job`, which refuses."""
    from baton_v12.authority import Refusal

    if type(value) is not str or looks_like_run(value) or not (_FULL_JOB.match(value) or _DISPLAY_JOB.match(value)):
        return None
    try:
        work_id = authority.resolve_work(value)
    except Refusal:
        return None
    try:
        authority.job_runs(work_id)
    except Refusal:
        return work_id
    return None


def recheck(authority, pin):
    """Refuse unless the Job's Run selection is still the pinned one."""
    if authority.authority_uuid != pin.authority_uuid:
        _refuse("this pin was read from Authority " + pin.authority_uuid[:8] + "... and the action reached "
                + authority.authority_uuid[:8] + "...; nothing was done. Retry against the instance that owns the Job")
    runs = authority.job_runs(pin.work_id)
    if (runs["revision"], runs["selected_job_id"]) != (pin.revision, pin.selected_run):
        name = pin.display_id or pin.work_id
        _refuse("Job " + name + "'s Run selection changed after it was read (revision " + str(pin.revision)
                + ", Run " + str(pin.selected_run) + " -> revision " + str(runs["revision"]) + ", Run "
                + str(runs["selected_job_id"]) + "); nothing was done. Re-read it with " + _status_hint(name)
                + " and retry with a new operation ID")
    return pin


def pinned_operands(pin):
    """The selection facts a Job action folds into its operation signature, so
    replaying one operation ID against a changed selection collides."""
    return {"work_id": pin.work_id, "selection_revision": pin.revision, "selected_run": pin.selected_run}


def run(value, *, authority=None, jobs=None, current=None):
    """Accept R only: a Run this instance's Run store holds and whose Job (if it
    has one) belongs to this Authority; a value the store does not hold must at
    least be a canonical Run UUID. A J in the R slot refuses, naming that Job's
    current Run (`current(pin)`, when the caller can read it). Each refusal
    names its fix."""
    if type(value) is not str or not value:
        _refuse("a Run action takes a Run identity (the Run's UUID)")
    if looks_like_job(value):
        hint = ""
        if authority is not None:
            try:
                pin = job(authority, value)
                chosen = current(pin) if current is not None else pin.selected_run
                hint = ("; its current Run is " + chosen + ": retry with that Run" if chosen else "; it has no Run yet")
            except (ContractRefusal, Exception):
                hint = ""
        _refuse(value + " is a Job ID, and this action takes a Run identity" + hint
                + ". List the Job's Runs with " + _status_hint(value))
    listing = "List Jobs with their Runs with `baton-v12-stack status --instance <instance.json>`"
    shape = ("is not a Run identity: a Run is named by its full lowercase UUID "
             "(xxxxxxxx-xxxx-4xxx-xxxx-xxxxxxxxxxxx), never by a prefix or a name. " + listing)
    if jobs is not None:
        from baton_v12.authority import Refusal
        from baton_v12.job_manager import host_phases, submission
        from baton_v12.records import read_rows
        held = read_rows(jobs._connection, "jobs", columns=("job_id",), equal=(("job_id", value),)).fetchone() is not None
        container = jobs._connection.execute("SELECT 1 FROM manual_jobs WHERE job_id=?", (value,)).fetchone() is not None
        hosted = (host_phases.host_run_of(jobs, value) or {}).get("work_id")
        if not (held or container or hosted):
            if not looks_like_run(value):
                _refuse(repr(value) + " " + shape)
            _refuse("no Run " + value + " in this instance's Run store; check the --instance you selected. " + listing)
        if authority is not None:
            works = sorted({row["work_id"] for row in submission.stages_of(jobs, value)} | ({hosted} if hosted else set()))
            for work in works:
                try:
                    authority.project_work(work)
                except Refusal:
                    _refuse("Run " + value + " belongs to a Job of another Authority (" + work + "), not this instance's "
                            + authority.authority_uuid[:8] + "...; select the instance that owns it with --instance")
        return value
    if not looks_like_run(value):
        _refuse(repr(value) + " " + shape)
    if authority is not None and _owning_job(authority, value) is None:
        _refuse("no Job of this Authority (" + authority.authority_uuid[:8] + "...) names Run " + value
                + "; select the instance that owns it with --instance. " + listing)
    return value
