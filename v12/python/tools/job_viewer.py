"""W167896 — the minimal read-only Job viewer.

WHAT IT IS. A terminal list/detail view over the status document the Job
Manager already publishes. It exists because V12 runs Jobs in parallel and an
operator cannot see them, and it is the SMALLEST thing that fixes that.

WHAT IT IS NOT, and each of these is a decision rather than an omission:

  IT HAS NO BACKEND. `job_manager/projection.py:status` is the read path and
  this file does not have a second one -- no SQL, no projection, no observer.
  A viewer with its own reader would be a second answer to "what is running",
  and the two would disagree on the day it mattered.

  IT PERFORMS NO ACT. There is no submit, claim, cancel, serve, reconcile or
  clean here, and no serving factory is constructed. Refresh reads; that is
  the whole verb list. An operator surface that could act is a control plane,
  and this one was asked not to be.

  IT INVENTS NO FACTS. Every value it shows comes from the snapshot or is
  spelled `unknown`. That sounds obvious and it is the entire difficulty: the
  tempting thing for a viewer is to compute a plausible number when a real one
  is missing -- elapsed time from the wall clock, activity from the fact that
  polling returned -- and each of those reports the VIEWER'S behaviour as if it
  were the JOB'S. W61599's trusted activity source now exists and this view
  reads it out of the snapshot; where the manager has observed nothing, activity
  is still `unknown`, an empty stream is not progress, and a known zero remains
  an observed empty count. The instant is the MANAGER'S RECEIPT TIME, so a relative
  age is shown only while the stage is live and a terminal stage shows the
  instant marked `last`.

  AND IT DOES NOT HIDE ITS OWN AGE. A snapshot is exactly as fresh as the
  moment it was observed. When it stops being refreshed, the view says so
  conspicuously rather than continuing to show numbers that were true once.
"""
from tools import command_errors

import argparse
import datetime
import json
import os
import stat
import sys
import time

from baton_v12.job_manager import documents, project_views, work_views, job_archive
from baton_v12.fault_detail import sentence as fault_sentence
from tools import job_observation
from tools.job_observation import _elapsed, _instant, _duration, _activity, _stage_line, _reason, _live_episode, _allocated, MAX_ACTIVITY_BYTES, MAX_INSTANT_TEXT, ALLOCATION_FIELDS

__all__ = ["MAX_SNAPSHOT_BYTES", "MAX_LOCATOR_BYTES", "POLL_SECONDS",
           "STALE_FLOOR_SECONDS", "stale_after", "UNKNOWN", "ViewerRefusal",
           "Snapshot", "JobViewer", "read_snapshot", "render_list",
           "render_detail", "select_artifact", "locator_path", "read_locator",
           "main"]

# THE DISPLAY BOUNDS. These bound WHAT THIS PROGRAM HOLDS AND SHOWS and are not
# protocol limits: the manager's own input rules are untouched by anything here.
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
MAX_LOCATOR_BYTES = 64 * 1024

POLL_SECONDS = 1.0

# Owner M385273: UI poll frequency does not change source freshness.
STALE_FLOOR_SECONDS = job_observation.STALE_SECONDS


def stale_after(interval=POLL_SECONDS):
    return job_observation.STALE_SECONDS

UNKNOWN = "unknown"

# The one terminal-ish vocabulary this view borrows rather than restates.
TERMINAL_STATES = documents.TERMINAL_STAGE_STATES

# States where the operator is being WAITED ON, as opposed to states where the
# control plane owes the next act. Named here because "why is nothing moving"
# is the question a viewer exists to answer.
OPERATOR_ACTION_STATES = ("changes-requested",)
HELD_STATES = ("blocked", "queued")


class ViewerRefusal(Exception):
    """What this program answers with instead of showing something untrue."""


def _refuse(message):
    raise ViewerRefusal(message)


class Snapshot:
    """One reading, and everything known about HOW it was read.

    THERE ARE TWO CLOCKS HERE AND THEY ANSWER DIFFERENT QUESTIONS.
    `received_at` is this program's own monotonic clock -- when the bytes
    arrived. `observed_at` is the MANAGER'S wall clock -- when the store was
    actually looked at. A snapshot that arrived a moment ago can describe a
    store nobody has advanced in an hour, and conflating the two is exactly how
    stale bytes get reported as fresh.
    """

    def __init__(self, document, *, received_at, connected=True, failure=None, published_at=None, origin=None):
        self.document = document
        self.received_at = received_at
        self.connected = connected
        self.failure = failure
        self.published_at = published_at
        # 048: where a reading came from when that is worth saying -- an
        # instance view that fell back to its own in-process read says so.
        self.origin = origin

    @property
    def observed_at(self):
        return (self.document or {}).get("observed_at")

    @property
    def canonical(self):
        """Whether the manager was read at all. `false` is the difference
        between "nothing is running" and "nobody looked"."""
        return bool((self.document or {}).get("canonical"))

    def age_seconds(self, now):
        """How long since THIS PROGRAM read the bytes."""
        if self.received_at is None:
            return None
        return max(0.0, now - self.received_at)

    def observation_age(self, wall_now):
        """How long since THE MANAGER looked. Unknown when unparseable --
        and unknown is treated as stale, because a view that cannot tell how
        old its facts are must not present them as current."""
        age = job_observation.observation_age(self.observed_at, wall_now)
        return None if age is None else max(0.0, age)

    def stale(self, now, after=None, wall_now=None):
        # `after` is retained for callers, but the owner-selected policy is fixed.
        if not self.connected or job_observation.stale_ages(self.age_seconds(now)):
            return True
        if wall_now is None:
            return False
        ages = [job_observation.observation_age(self.observed_at, wall_now)]
        if self.published_at is not None:
            ages.append(wall_now - self.published_at)
        return job_observation.stale_ages(*ages)

    def jobs(self):
        return list((self.document or {}).get("jobs") or [])


def checked_snapshot_limit(value):
    """A finite byte budget; no unbounded sentinel or implicit truncation."""
    if type(value) is not int or not 1 <= value <= 1024 * 1024 * 1024:
        _refuse("--max-snapshot-bytes must be an integer from 1 to 1073741824")
    return value


def snapshot_limit_argument(parser):
    parser.add_argument("--max-snapshot-bytes", type=int, default=MAX_SNAPSHOT_BYTES,
                        help="maximum complete snapshot bytes (default: 16777216; maximum: 1073741824); oversized reads fail without replacing the prior view")


def read_snapshot(source, *, received_at, max_snapshot_bytes=MAX_SNAPSHOT_BYTES):
    """One status document, from bytes, text or an already-parsed mapping.

    OVERSIZE REFUSES RATHER THAN TRUNCATES. A view that quietly dropped the
    tail of a status document would silently omit Jobs -- and a Job an operator
    cannot see is exactly the failure this Work exists to fix. So the honest
    answer to "too big" is to say so.
    """
    limit = checked_snapshot_limit(max_snapshot_bytes)
    if isinstance(source, (bytes, bytearray)):
        if len(source) > limit:
            _refuse("this status document is " + str(len(source)) + " bytes "
                    "and this view holds " + str(limit) + "; "
                    "refusing rather than showing an unknown subset of the "
                    "Jobs and Runs")
        try:
            held = json.loads(bytes(source).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            _refuse("this status document is not readable as one document")
    elif isinstance(source, str):
        return read_snapshot(source.encode("utf-8"), received_at=received_at, max_snapshot_bytes=limit)
    elif isinstance(source, dict):
        held = source
    else:
        _refuse("a status snapshot is a document, not "
                + type(source).__name__)
    if not isinstance(held, dict):
        # A LIST IS VALID JSON AND IS NOT A STATUS DOCUMENT. `held.get` on one
        # raises AttributeError, which escapes as a crash rather than as the
        # refusal this is.
        _refuse("a status snapshot is one document, not "
                + type(held).__name__)
    schema = held.get("schema")
    if schema not in (documents.STATUS_SCHEMA, documents.MANUAL_STATUS_SCHEMA):
        # A VERSION THIS VIEW DOES NOT KNOW IS NOT A DOCUMENT TO READ THE
        # PARTS IT RECOGNISES OUT OF.
        _refuse("this view reads " + documents.STATUS_SCHEMA + " and " + documents.MANUAL_STATUS_SCHEMA + "; this is "
                + repr(schema))
    marker = held.get(job_archive.ARCHIVE_MARKER)
    if isinstance(marker, dict):
        # 046: the bound above is the LIVE document's; archived Jobs and
        # their Runs are read from the source's archive, on demand, and
        # merged back so every view and filter sees the whole document.
        # A source with no archive (an already-parsed document) is read as
        # the live document it is.
        fetch = getattr(source, "archive", None)
        if fetch is not None:
            try:
                held = job_archive.merge(held, fetch(marker))
            except ValueError as exc:
                _refuse(str(exc))
    _shaped(held)
    try:
        project_views.validate(held)
        work_views.validate(held)
    except ValueError as exc:
        _refuse(str(exc))
    return Snapshot(held, received_at=received_at, published_at=getattr(source, "published_at", None),
                    origin=getattr(source, "origin", None))


def _shaped(held):
    """THE NESTED SHAPE, CHECKED BEFORE THIS DOCUMENT REPLACES A GOOD ONE.

    REVIEW claim168169 [P2]: `{"schema": ..., "jobs": [null]}` carried the
    right schema, passed, REPLACED the last good snapshot, and then raised
    `AttributeError` from the renderer -- outside `refresh`'s handler, so the
    command died holding a view it had already thrown away. Validating the
    top level alone is not validating the document.

    This checks the shape the renderer walks and nothing more: it is not a
    second projection and it does not re-derive a single value.
    """
    jobs = held.get("jobs")
    if jobs is None:
        return held
    if not isinstance(jobs, list):
        _refuse("this document's Runs (`jobs`) are a list; this is "
                + type(jobs).__name__)
    for job in jobs:
        if not isinstance(job, dict):
            _refuse("every Run in this document is a document; one is "
                    + type(job).__name__)
        problem = job_observation.lifecycle_problem(job)
        if problem:
            _refuse(problem)
        stages = job.get("stages")
        if stages is None:
            continue
        if not isinstance(stages, list):
            _refuse("a Run's stages are a list; " + repr(job.get("job_id"))
                    + " carries " + type(stages).__name__)
        for stage in stages:
            if not isinstance(stage, dict):
                _refuse("every stage is a document; " + repr(job.get("job_id"))
                        + " carries " + type(stage).__name__)
            for member in ("episodes", "artifacts", "gates"):
                value = stage.get(member)
                if value is not None and not isinstance(value, list):
                    _refuse("a stage's " + member + " are a list; "
                            + repr(stage.get("stage_id")) + " carries "
                            + type(value).__name__)
                for one in (value or []):
                    if not isinstance(one, dict):
                        _refuse("every entry in a stage's " + member
                                + " is a document; "
                                + repr(stage.get("stage_id")) + " carries "
                                + type(one).__name__)
    return held


def run_row(document, job, observed):
    """081 (Drift pilot 30, 35): what a Run's list row says about its Job, for the viewer and `status` alike.

    `display`: the Job's display ID, on EVERY row whose Job the snapshot lists (else None), so two Jobs of one name
    are told apart by their IDs and not by a Run prefix. `words`: the row's status -- a closed Job's outcome word
    (`UNSATISFIED`, `DONE · ef0e36a4`, ...) once its Run settles, that word before the Run's own while the Run still
    runs or owes a decision (S5), `PARKED · ` before the Run's word for an open Job whose Run was cancelled
    (03W/07F), else the Run's labelled headline. `job_line`: the Job's own state for the row's detail --
    `Job: CLOSED, outcome <outcome>` or the PARKED hint -- else None. `observed`: `observed` with the closed
    marks (`job_observation.closed_marks`), which the row's bounded reason reads. `detail`: the lines printed
    under the row, in the row's word order -- the Job's own line first (081), then the Run's headline reason
    (08W D55: a FAILED headline always says why)."""
    work_id = job_observation.run_work_id(job)
    work = next((one for one in (document or {}).get("works", ()) if isinstance(one, dict) and one.get("work_id") == work_id), None) if work_id else None
    observed = dict(observed, **job_observation.closed_marks(work, job, observed))
    word, job_line = observed["closed_word"], None
    if word:
        job_line = "Job: CLOSED, outcome " + str(work.get("outcome") or "unknown")
    elif work is not None and work.get("status") == "open" and work_views.run_cancelled(job):
        word, job_line = "PARKED", "Job: PARKED; " + work_views.PARKED_HINT
    words = (job_observation.closed_index_word(observed) if observed["closed_settled"]
             else word + " · " + observed["labelled_headline"] if word else observed["labelled_headline"])
    detail = [line for line in (job_line, observed["headline_reason"]) if line]
    return {"display": (work or {}).get("display_id"), "words": words, "job_line": job_line, "detail": detail, "observed": observed}


def render_list(snapshot, *, now, width=100, wall_now=None,
                stale_seconds=None, todo=False):
    """The list view: every Job, and how old this reading is."""
    lines = [_banner(snapshot, now, wall_now=wall_now,
                     stale_seconds=stale_seconds)]
    from baton_v12.job_manager.admission_drain import summary
    lines.extend(summary(snapshot.document or {}))
    # 05J round 9 (A7): open temp-space remainders no selected stage carries.
    lines.extend(job_observation.temp_space_unattached_lines(snapshot.document or {}))
    # 05S: refused recoveries of never-started attempts that still hold a reservation.
    lines.extend(job_observation.temp_space_unstarted_lines(snapshot.document or {}))
    # 03L: one row per Job, its current Run; earlier Runs are named under it.
    jobs, earlier = job_archive.current_runs(job_archive.select(snapshot.document or {}, (snapshot.document or {}).get("archive_filter", "visible")))
    if (snapshot.document or {}).get("project_filter"):
        lines.append(project_views.filter_label(snapshot.document, snapshot.document["project_filter"]))
    if todo:
        jobs = [job for job in jobs if job.get("mode") == "MANUAL" and job.get("lifecycle") == "open"]
        if not jobs:
            return lines + ["  No open MANUAL Runs in this snapshot."]
    lines.append("Jobs: " + (snapshot.document or {}).get("archive_filter", "visible"))
    lines.append(work_views.availability(snapshot.document or {}))
    backlog = work_views.backlog(snapshot.document or {})
    for work in backlog:
        seen = work_views.view(snapshot.document, work)
        front = (seen.get('work_display') + ' ') if seen.get('work_display') else ''
        lines.append('JOB ' + front + seen['job_name'] + ' | ' + seen['project_name'] + ' | ' + seen['team_name'] + '   ' + seen['headline'])
    if not jobs:
        # S5: backlog rows above are Jobs too; then what is absent is any Run.
        noun = "Runs" if backlog else "Jobs"
        lines.append(("  (no " + noun + " in this filter" if (snapshot.document or {}).get("project_filter") else "  (this snapshot reports no " + noun)
                     + ("" if snapshot.canonical
                        else "; the manager was not read, so this is "
                             "'nobody looked' rather than 'nothing is "
                             "running'")
                     + ")")
        return lines
    observed_at = snapshot.observed_at
    for job in jobs:
        lines.append("")
        observed = job_observation.job_view(snapshot.document, job, fault_sentence=fault_sentence, labels=project_views.labels(snapshot.document, job))
        # S5/081: the Job's display ID and its closed or PARKED state (`run_row`, which `status` prints too); its
        # Run's own headline and reason stay in this row's detail lines and in --job.
        row = run_row(snapshot.document, job, observed)
        observed = row["observed"]
        front = (row["display"] + " ") if row["display"] else ""
        # 0AF/0AO (owner 2026-12-24, model and view): the JOB line carries the status words; under it, exactly what
        # the model gives -- the index reason (the TUI sub-row's text), then `run_row`'s detail. The view chooses
        # nothing; it only prints an exactly repeated line once (`_said_once`).
        said = set()
        detail = [line for line in [job_observation.index_reason(observed)] + row["detail"] if line and _said_once(said, line)]
        lines.append("JOB " + front + observed["job_name"] + " | " + observed["project_name"] + " | " + observed["team_name"]
                     + "   submission " + str(job.get("submission_id") or UNKNOWN)
                     # 04N: the Run's counts are their own field BEFORE the
                     # headline, which stays the row's last field.
                     + ("   " + observed["progress"] if observed["progress"] else "")
                     + "   " + row["words"])
        lines.extend("  " + line for line in detail)
        if earlier.get(job.get("job_id")):
            lines.append("  " + job_archive.earlier_line(earlier[job["job_id"]]) + " (Run detail: view --run RUN_UUID)")
        lines.append("  Run age " + job_observation.job_age(job, observed_at))
        lines.append("  " + observed["summary"])
        if observed.get("workers"):
            lines.append("  " + observed["workers"])
        if job.get("control_mode"):
            lines.append("  Control: " + job["control_mode"])
        for one in observed["phases"]:
            # THE LABEL IS PART OF THE VALUE, because which label is honest
            # depends on whether the invocation recorded an ending and a fixed
            # format string cannot ask. See `job_observation._INVOCATION_LABELS`.
            #
            # Keep timing and the phase identity in fixed columns. Positions
            # and evidence have their own lines so long words are not clipped.
            # Workflow phase naming (verify-001): the row leads with the
            # TEMPLATE'S phase name ("Design review", "Code implementation"),
            # or the role-derived label for a Run without one; the stage id --
            # which still spells the raw kind -- keeps the line's end.
            lines.append(
                "  {phase_label:<21} {duration:<19} "
                "activity {activity:<8} {stage_id}".format(**one)[:width])
            # BOUNDED AND ON ITS OWN LINE, for the reason the activity instant
            # is: it is the sentence a frozen duration under an open stage
            # owes, and the fixed columns above must keep the stage id.
            if one["duration_note"]:
                lines.append("      " + one["duration_note"])
            # BOUNDED, AND NOT CUT BY THE LINE WIDTH. Both of its parts are
            # already bounded at their source -- the count by its domain, the
            # instant by `MAX_INSTANT_TEXT` -- so this cannot be the line that
            # grows, and truncating it would lose exactly the fact it exists to
            # carry.
            if one["activity_when"]:
                lines.append("      activity " + one["activity_when"])
            lines.append("      " + one["timeout"])
            lines.append("      " + one["position"])
            lines.append("      " + str(one["attempt_count"]) + " admitted attempt(s)")
            lines.extend("      " + line for line in job_observation.attempt_lines(one))
            lines.extend("      " + line for line in one["facts"])
            lines.append("      operation " + one["operation"])
            if isinstance(one.get("model_attribution"), str):
                lines.append("      " + one["model_attribution"])
            if isinstance(one.get("worker_identity"), str):
                lines.append("      " + one["worker_identity"])

            if one["reason"] and _said_once(said, one["reason"]):
                lines.append("      " + one["reason"])
    return lines


def _said_once(said, line):
    """0AO: True the first time `line` is said for this Job (`said`, the Job's lines so far); an exact repeat only."""
    seen = line in said
    said.add(line)
    return not seen


def _banner(snapshot, now, wall_now=None, stale_seconds=None):
    """The shared stale-age policy applies to every rendering."""
    said = _freshness(snapshot, now, wall_now=wall_now, stale_seconds=stale_seconds)
    return said if not snapshot.origin else said + "   [" + str(snapshot.origin) + "]"


def _freshness(snapshot, now, wall_now=None, stale_seconds=None):
    if not snapshot.connected:
        return ("!! DISCONNECTED -- this view has not been refreshed"
                + (" (" + str(snapshot.failure) + ")" if snapshot.failure
                   else "")
                + "; everything below was true at "
                + str(snapshot.observed_at or UNKNOWN))
    age = snapshot.age_seconds(now)
    observed = snapshot.observation_age(wall_now)
    if snapshot.stale(now, after=stale_seconds, wall_now=wall_now):
        return ("!! STALE -- observed "
                + (_duration(observed) + " ago" if observed is not None
                   else "at an unreadable time")
                + "; this view last read it " + _duration(age) + " ago; "
                + "observed at " + str(snapshot.observed_at or UNKNOWN))
    banner = ("observed at " + str(snapshot.observed_at or UNKNOWN)
              + "   (" + (_duration(observed) + " old" if observed is not None
                          else "age unknown")
              + ", read " + _duration(age) + " ago)")
    if not snapshot.canonical:
        banner += "   [the manager was NOT read: absences here mean nobody looked]"
    return banner


def render_detail(snapshot, job_id, *, now, wall_now=None,
                  stale_seconds=None):
    """One Job, with its exact identities and its permitted locators."""
    banner = _banner(snapshot, now, wall_now=wall_now,
                     stale_seconds=stale_seconds)
    if snapshot.document is None:
        # NO OBSERVATION YET IS NOT A MISSING JOB, and this is checked BEFORE
        # the search rather than after it. Review claim168169 [P2]: detail mode
        # refused the requested Job as absent on its first unreadable snapshot
        # and exited before a second read that would have recovered. "I have
        # not managed to look" and "I looked and it is not there" are different
        # answers, and only the second is about the Job.
        return [banner, "",
                "  (no readable observation yet; this view has nothing to say "
                "about " + str(job_id) + " until it reads one)"]
    for job in snapshot.jobs():
        if job.get("job_id") == job_id:
            break
    else:
        # A CONNECTED SNAPSHOT THAT GENUINELY LACKS THE JOB STILL REFUSES. An
        # empty detail view for a Job that is not here reads exactly like a Job
        # that is here and idle.
        _refuse("this snapshot holds no Run named " + repr(job_id)
                + "; it holds "
                + (", ".join(repr(one.get("job_id"))
                             for one in snapshot.jobs()) or "nothing"))
    observed = job_observation.job_view(snapshot.document, job, fault_sentence=fault_sentence, labels=project_views.labels(snapshot.document, job))
    held = next((stage.get("work_id") for stage in (job.get("stages") or ())
                 if isinstance(stage, dict)), None) or (job.get("host") or {}).get("work_id")
    display = next((work.get("display_id") for work in snapshot.document.get("works", [])
                    if isinstance(work, dict) and work.get("work_id") == held and work.get("display_id")), None)
    lines = ["",
             "JOB " + ((display + " ") if display else "") + observed["job_name"] + " | " + observed["project_name"] + "   " + observed["labelled_headline"],
             *(["  " + observed["headline_reason"]] if observed["headline_reason"] else []),
             # 04H: the Job's identity and full objective lead the Run facts.
             *(part for line in job_observation.job_identity_lines(snapshot.document, job)
               for part in job_observation.wrapped("  " + line, 100, "    ")),
             *(["  Job ID       " + display] if display else []),
             "  Run UUID     " + str(job.get("job_id")),
             "  binding      " + json.dumps(job.get("project_binding"), sort_keys=True),
             "  submission   " + str(job.get("submission_id") or UNKNOWN),
             "  input        " + str(job.get("input_digest") or UNKNOWN),
             "  policy       " + str(job.get("policy_digest") or UNKNOWN),
             "  terminal     " + str(job.get("terminal_policy") or UNKNOWN)]
    observed_at = snapshot.observed_at
    lines.append("  Run age " + job_observation.job_age(job, observed_at))
    lines.append("  " + observed["summary"])
    if observed.get("workers"):
        lines.append("  " + observed["workers"])
    _, earlier = job_archive.current_runs(snapshot.document)
    lines.extend("  " + line for line in job_observation.earlier_run_progress(earlier.get(job_id, [])))
    for stage, one in zip(job.get("stages") or [], observed["phases"]):
        lines.append("")
        lines.append("  STAGE " + one["stage_id"] + "  [" + one["position"] + "]")
        lines.extend("    " + line for line in job_observation.attempt_lines(one, detail=True))
        lines.extend("    " + line for line in one["facts"])
        rows = [("job", one["work_id"]), ("phase", one["phase_label"]),
                ("role", one["role"]),
                ("dependencies", ", ".join(one["dependencies"]) or "none published"),
                ("operation", one["operation"]), ("duration" if one["invocation"] else "", one["duration"])]
        if one["admission"] == "admitted":
            rows.extend([(label, one[key]) for label, key in (
                ("episode", "episode"), ("offer", "offer_id"),
                ("assigned to", "assignment_participant"), ("assigned job", "assignment_work"),
                ("assigned gen", "assignment_generation"), ("reserved worker", "allocation_worker"),
                ("reserved as", "allocation_participant"), ("reservation", "allocation_assignment"),
                ("reservation state", "allocation_state"), ("lane", "allocation_lane"),
                ("pool generation", "allocation_generation"), ("selection", "allocation_selection"))])
        # THE SENTENCE KEEPS THE DURATION'S COMPANY rather than trailing the
        # stage, so the figure and what it does not say are read together.
        if one["duration_note"]:
            rows.append(("", one["duration_note"]))
        rows.extend([("limit", one["timeout"]),
                     ("activity", one["activity"]
                      + ("" if not one["activity_when"]
                         else " " + one["activity_when"])),
                     ("corrections", one["corrections"])])
        for label, value in rows:
            lines.append("    {:<12} {}".format(label, value))
        if one["reason"]:
            lines.append("    {:<12} {}".format("reason", one["reason"]))
        lines.extend("    " + line for line in one["verifier_details"])
        lines.extend(_artifact_lines(stage))
    # NOTHING IN THE DETAIL VIEW IS TRUNCATED. Review claim168071 [P2]: a
    # 100-column clamp cut exact identifiers and locators in half, which is
    # precisely the view an operator opened the detail for. The banner was
    # already exempt because clipping a warning cuts the warning off the front
    # of the warning; the same argument applies to an attempt id somebody has
    # to paste somewhere else.
    return [banner] + lines


def _artifact_lines(stage):
    """The manager-permitted locators, or an honest unavailable."""
    artifacts = stage.get("artifacts")
    if not artifacts:
        return ["    {:<12} {}".format(
            "results", "unavailable (no frozen output in this snapshot)")]
    lines = ["    results"]
    for one in artifacts:
        lines.append("      {:<20} {:>10}  {}".format(
            str(one.get("output_name") or UNKNOWN),
            str(one.get("bytes") if one.get("bytes") is not None else UNKNOWN),
            str(one.get("locator") or "unavailable (no locator)")))
    return lines


def select_artifact(snapshot, job_id, stage_id, output_name):
    """The ONE artifact the snapshot itself permits, chosen by identity.

    REVIEW claim168071 [P2]: the previous helper took any dict containing any
    `locator` and opened it. That is not manager permission -- it is whatever
    the caller handed over, and inspecting the function signature proved
    nothing about where the path came from. Selection now starts from the
    SNAPSHOT and walks explicit identities, so the only references reachable
    are ones the manager put in the document it published.
    """
    for job in snapshot.jobs():
        if job.get("job_id") != job_id:
            continue
        for stage in job.get("stages") or []:
            if stage.get("stage_id") != stage_id:
                continue
            for one in stage.get("artifacts") or []:
                if type(one) is dict and one.get("output_name") == output_name:
                    return one
            _refuse("stage " + repr(stage_id) + " publishes no artifact named "
                    + repr(output_name) + "; it has "
                    + (", ".join(repr(one.get("output_name"))
                                 for one in (stage.get("artifacts") or []))
                       or "none"))
        _refuse("Run " + repr(job_id) + " has no stage " + repr(stage_id))
    _refuse("this snapshot holds no Run named " + repr(job_id))


def locator_path(locator):
    """A supported LOCAL locator, resolved by the existing rules.

    `integration_bundle` already treats `file:///...` as a locator rather than
    as a pathname, and the viewer was opening the whole URI as a filename --
    so a perfectly ordinary retained-result locator failed. The supported form
    is the absolute local one; anything else is refused BY NAME rather than
    guessed at, because a locator this program does not understand is not one
    it should try to open.

    A RELATIVE REFERENCE IS NEVER RESOLVED AGAINST THE VIEWER'S CWD. Where
    this program happens to be running is not part of the manager's meaning,
    and resolving against it would make the same locator name different bytes
    depending on who ran the command.
    """
    if type(locator) is not str or not locator:
        _refuse("this artifact carries no locator, so there is nothing this "
                "view is permitted to read")
    if locator.startswith("file:///"):
        place = locator[len("file://"):]
    elif locator.startswith("/"):
        place = locator
    else:
        _refuse("this view reads absolute local locators (`file:///...` or an "
                "absolute path) and this is " + repr(locator[:80])
                + "; it does not resolve a reference against wherever the "
                "viewer happens to be running")
    if os.path.normpath(place) != place:
        _refuse("this locator is not canonically spelled: " + repr(place[:80]))
    return place


def read_locator(artifact, *, opener=None):
    """A bounded read of ONE locator THE MANAGER SUPPLIED.

    BOUNDED AND VISIBLY TRUNCATED. At most one screenful of evidence, and when
    there is more the output SAYS there is more: silent truncation is how a
    reader concludes a log ended where it merely stopped being shown.

    A REGULAR FILE AND NOTHING ELSE, opened without following a link. A fifo
    would block this program forever and a symlink would let the manager's
    locator name bytes outside what it published.
    """
    if type(artifact) is not dict:
        _refuse("an artifact is a document from the snapshot")
    place = locator_path(artifact.get("locator"))
    if opener is not None:
        with opener(place, "rb") as handle:
            body = handle.read(MAX_LOCATOR_BYTES + 1)
        return _shown(body)
    try:
        held = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as failure:
        _refuse("this locator could not be opened (" + type(failure).__name__
                + "); the view does not go looking elsewhere for it")
    try:
        if not stat.S_ISREG(os.fstat(held).st_mode):
            _refuse("this locator does not name a regular file, so there is "
                    "no bounded content for this view to show")
        body = os.read(held, MAX_LOCATOR_BYTES + 1)
    finally:
        os.close(held)
    return _shown(body)


def _shown(body):
    truncated = len(body) > MAX_LOCATOR_BYTES
    text = body[:MAX_LOCATOR_BYTES].decode("utf-8", "replace")
    if truncated:
        text += ("\n-- truncated at " + str(MAX_LOCATOR_BYTES)
                 + " bytes; this view shows a bounded read and this file "
                 "continues --")
    return text


def _named(failure):
    """What went wrong, said in a way an operator can act on."""
    if isinstance(failure, ViewerRefusal):
        return "refused: " + str(failure)[:200]
    return type(failure).__name__


def checked_interval(interval):
    """A FINITE POSITIVE interval, or a refusal.

    Zero is convenient in a test that does not want to sleep and is not a
    reason to admit it in the user command: a zero or negative interval turns
    the documented loop into a spin, and a NaN turns every comparison against
    it false, which is worse than either.
    """
    try:
        held = float(interval)
    except (TypeError, ValueError):
        _refuse("a refresh interval is a number of seconds")
    if held != held or held in (float("inf"), float("-inf")):
        _refuse("a refresh interval is finite; " + repr(interval)
                + " is not a length of time")
    if held <= 0:
        _refuse("a refresh interval is greater than zero; " + repr(interval)
                + " would make this loop spin")
    return held


class JobViewer:
    """The bounded refresh loop.

    IT SLEEPS BETWEEN READS AND NEVER SPINS. The interval is configured, the
    loop waits for it, and a read that fails does not become a hot retry --
    the view goes DISCONNECTED and the next attempt happens on the ordinary
    tick. A viewer that burned a core asking the same question would be worse
    than no viewer.
    """

    def __init__(self, source, *, clock=time.monotonic, interval=POLL_SECONDS,
                 sleeper=time.sleep, wall=time.time, max_snapshot_bytes=MAX_SNAPSHOT_BYTES):
        self._max_snapshot_bytes = checked_snapshot_limit(max_snapshot_bytes)
        self._source = source
        self._clock = clock
        self._wall = wall
        self._interval = checked_interval(interval)
        self._sleep = sleeper
        self.snapshot = Snapshot(None, received_at=None, connected=False,
                                 failure="not read yet")
        self.reads = 0
        self.failures = 0

    def refresh(self):
        """One read. Never an act, and never a partial view on failure.

        REVIEW claim168071 [P2]: the read was inside the handler and the PARSE
        was outside it, so a valid snapshot followed by a truncated one -- which
        the documented shell redirection produces while the file is being
        replaced -- escaped as a refusal and exited the command. A viewer that
        dies because it caught its source mid-write is worse than one that says
        so and looks again on the ordinary tick.
        """
        self.reads += 1
        try:
            taken = read_snapshot(self._source(), received_at=self._clock(), max_snapshot_bytes=self._max_snapshot_bytes)
        except Exception as failure:            # noqa: BLE001 -- reported
            # THE LAST GOOD READING IS KEPT AND MARKED, rather than replaced
            # by nothing. What it showed was true once, and saying when is more
            # useful than an empty screen -- as long as the view says so.
            self.failures += 1
            self.snapshot = Snapshot(self.snapshot.document,
                                     received_at=self.snapshot.received_at,
                                     connected=False,
                                     failure=_named(failure),
                                     published_at=self.snapshot.published_at,
                                     origin=self.snapshot.origin)
            return self.snapshot
        self.snapshot = taken
        return self.snapshot

    def run(self, *, ticks, render=None, stream=sys.stdout):
        """Bounded by a tick count so a test drives it and a person can stop
        it."""
        render = render or render_list
        for tick in range(ticks):
            self.refresh()
            for line in render(self.snapshot, now=self._clock(),
                               wall_now=self._wall(),
                               stale_seconds=stale_after(self._interval)):
                print(line, file=stream)
            # NO SLEEP AFTER THE LAST TICK. Waiting an interval to then exit
            # is time an operator spends for nothing; the sleep exists to pace
            # the NEXT read, and after the last one there is no next read.
            if tick + 1 < ticks:
                self._sleep(self._interval)
        return self.snapshot


def _source_from(place):
    """Snapshots from a file the operator names, re-read each tick.

    A FILE IS THE WHOLE ADAPTER. `tools/job_manager.py ... status` already emits
    this document; pointing the viewer at what it wrote keeps this program's
    verb list at `read` and means no store handle, no factory and no second
    reader exists here at all.
    """
    class PublishedBytes(bytes):
        pass

    def read():
        with open(place, "rb") as handle:
            source = PublishedBytes(handle.read(MAX_SNAPSHOT_BYTES + 1))
            source.published_at = os.fstat(handle.fileno()).st_mtime
            source.archive = lambda marker: job_archive.read_archive(place, marker)
            return source
    return read


def main(argv=None, *, stream=sys.stdout, source=None):
    """`source` is an instance's shared durable reader (W385263, M386429).

    Given one, every tick reads the current durable stores through it --
    exactly what `status` and the instance TUI read -- so a stopped instance
    is watchable and a retained export can never be shown over a newer durable
    fact. Without one, `--status` names a file to replay, as before.
    """
    parser = command_errors.ArgumentParser(
        prog="job_viewer",
        description="Read-only view of Jobs and their Runs. Performs no act.")
    parser.add_argument("--status", required=source is None,
                        help="path to a status document written by "
                             "`job_manager ... status`; replayed as a file")
    view = parser.add_mutually_exclusive_group()
    view.add_argument("--todo", action="store_true", help="list open MANUAL Runs")
    view.add_argument("--job", default=None,
                        help="show one Run in detail, by its Run UUID")
    parser.add_argument("--interval", type=float, default=POLL_SECONDS,
                        help="seconds between bounded refreshes; finite and "
                             "greater than zero")
    parser.add_argument("--stage", default=None,
                        help="with --job and --artifact, the stage whose "
                             "published artifact to read")
    parser.add_argument("--artifact", default=None,
                        help="the output_name of an artifact THIS SNAPSHOT "
                             "publishes; the locator comes from the document, "
                             "never from this operand")
    parser.add_argument("--ticks", type=int, default=1,
                        help="number of bounded refreshes; the default reads "
                             "once and exits")
    project_views.arguments(parser)
    job_archive.arguments(parser)
    taken = parser.parse_args(argv)
    try:
        viewer = JobViewer(source if source is not None else _source_from(taken.status),
                           interval=checked_interval(taken.interval))
        if taken.artifact is not None:
            return _drilled(viewer, taken, stream)
        def render(snapshot, **timing):
            try:
                if snapshot.document is not None and taken.project is not None:
                    snapshot = Snapshot(project_views.select(snapshot.document, taken.project), received_at=snapshot.received_at, connected=snapshot.connected, failure=snapshot.failure, published_at=snapshot.published_at, origin=snapshot.origin)
            except ValueError as exc:
                raise ViewerRefusal(str(exc)) from exc
            if taken.job is None:
                if snapshot.document is not None:
                    snapshot = Snapshot(dict(snapshot.document, archive_filter=taken.archive), received_at=snapshot.received_at, connected=snapshot.connected, failure=snapshot.failure, published_at=snapshot.published_at, origin=snapshot.origin)
                return render_list(snapshot, todo=taken.todo, **timing)
            return render_detail(snapshot, taken.job, **timing)
        viewer.run(ticks=max(1, taken.ticks), render=render, stream=stream)
    except ViewerRefusal as refusal:
        command_errors.diagnostic("refused: " + str(refusal), file=stream)
        return 2
    return 0


def _drilled(viewer, taken, stream):
    """ONE bounded read of one artifact this snapshot publishes.

    It is a one-shot, not a tail: the view reads the document once, selects by
    explicit identity, and shows a bounded amount. There is no idle log
    following here and no second refresh.
    """
    if taken.job is None or taken.stage is None:
        command_errors.diagnostic("refused: --artifact needs --job and --stage, because an "
              "artifact is selected by identity out of the snapshot rather "
              "than by a path", file=stream)
        return 2
    viewer.refresh()
    if not viewer.snapshot.connected:
        command_errors.diagnostic("refused: this snapshot could not be read ("
              + str(viewer.snapshot.failure) + ")", file=stream)
        return 2
    artifact = select_artifact(viewer.snapshot, taken.job, taken.stage,
                               taken.artifact)
    # THE SAME CONFIGURED THRESHOLD THE LIST AND DETAIL VIEWS USE. Review
    # claim168257 [P2]: this called `_banner` without it, so a 3 s-old
    # observation was fresh in the Job view and STALE in its artifact view at
    # `--interval 5`. One document cannot be two ages.
    print(_banner(viewer.snapshot, viewer._clock(),
                  wall_now=viewer._wall(),
                  stale_seconds=stale_after(viewer._interval)), file=stream)
    print("ARTIFACT " + str(artifact.get("output_name")) + "   "
          + str(artifact.get("bytes") if artifact.get("bytes") is not None
                else UNKNOWN) + " bytes   "
          + str(artifact.get("content_digest") or UNKNOWN), file=stream)
    print(read_locator(artifact), file=stream)
    return 0


if __name__ == "__main__":                                  # pragma: no cover
    sys.exit(main())
