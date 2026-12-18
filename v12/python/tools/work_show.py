"""Read captured Work and its nomination without mutation."""
from tools import command_errors
import argparse
import json
from datetime import datetime, timezone


def _current_runs(runs):
    """THE JOB'S CURRENT RUNS, from the Authority's Run selection (03L) and
    from nothing else: the acting Run and the selected Run when a replacement
    is not acting yet. Round 4 (U3): the nomination is never used in their
    place. It keeps the FIRST Run, which a replacement leaves behind, so
    falling back to it would show a superseded Run's state as the Job's."""
    found = [run for run in (runs.get("acting_job_id"), runs.get("selected_job_id")) if run]
    return [run for at, run in enumerate(found) if run not in found[:at]]


def _selection_unknown(selector, why):
    """What `waiting` says when the current Run selection could not be read: UNKNOWN, with where to look."""
    import os
    import shlex
    from baton_v12.job_manager import worker_lock
    status = shlex.join([worker_lock.executable(), "status", "--instance", os.path.abspath(selector)])
    return [dict(state="UNKNOWN", reason="this Job's current Run selection could not be read (" + why + "), so which Run is "
                 "current and what it waits on is unknown, not absent",
                 detail="the original nomination is not shown in its place, because a replacement Run may be the current one; "
                        "`" + status + "` lists every Run of this instance with its own state and wait and does not need the "
                        "selection. No supported command repairs a Run selection: report this Authority store fault",
                 causes=[], fixes=[status])]


def _waiting(jobs, job_ids):
    """[{run, phase, stage_id, state: "WAITING", reason, detail, causes: [{kind, reason, detail, fix}], fixes}] of these Runs.

    Read from the scheduler's own WAITING observation in the status document,
    scoped to the Job's current Runs; ordinary busy capacity names no cause
    and is not listed. `reason` names `account <A> is paused` and `fixes`
    holds the exact `account resume` command(s). Round 3: a wait is listed for
    a queued phase and for a held attempt of any phase (`attempt`: a recovery
    analysis, a judgment or an integration preparation on a paused account)."""
    from baton_v12.job_manager import Unobserved, status
    job_ids = [job_ids] if isinstance(job_ids, str) else list(job_ids)  # one Run or several
    try:
        document = status(jobs, Unobserved(), observed_at=jobs._now(), job_ids=job_ids)
    except Exception as failure:                              # noqa: BLE001
        # This view is also the recovery view: a status that cannot be derived never hides the rest of it.
        return [dict(state="UNKNOWN", reason="this Job's Run status could not be read: " + str(getattr(failure, "message", failure)))]
    found = []
    for job in document.get("jobs", ()):
        for stage in job.get("stages", ()) if job.get("job_id") in job_ids else ():
            wait = stage.get("capacity_wait") if type(stage.get("capacity_wait")) is dict else {}
            held = wait.get("attempt") if type(wait.get("attempt")) is dict else None
            if (stage.get("state") == "queued" or held) and wait.get("state") == "WAITING" and any(
                    one.get("kind") != "capacity" for one in wait.get("causes") or ()):
                found.append(dict(run=job.get("job_id"), phase=stage.get("kind"), stage_id=stage.get("stage_id"), state="WAITING",
                                  reason=wait.get("reason"), detail=wait.get("detail"), causes=wait["causes"],
                                  fixes=wait.get("fixes") or [], **({"attempt": held} if held else {})))
    return found


def _tiers(jobs, job_ids):
    """06K (owner ruling 2026-12-17): [{run, current, no_progress_rounds, nominated_tier?, nominate?}] of these
    Runs, from the status document's `cost_tier`: the no-progress count and, below a placed higher tier, the
    owner's structured exits (`{label, command, text}`, each command complete) that nominate it."""
    from baton_v12.job_manager import Unobserved, status
    try:
        document = status(jobs, Unobserved(), observed_at=jobs._now(), job_ids=list(job_ids))
    except Exception as failure:                              # noqa: BLE001
        return [dict(state="UNKNOWN", reason="this Job's Run status could not be read: " + str(getattr(failure, "message", failure)))]
    keep = ("current", "no_progress_rounds", "nominated_tier", "nominate")
    return [dict(run=job["job_id"], **{key: job["cost_tier"][key] for key in keep if key in job["cost_tier"]})
            for job in document.get("jobs", ()) if job.get("job_id") in job_ids and type(job.get("cost_tier")) is dict
            and "no_progress_rounds" in job["cost_tier"]]


def _headlines(selected, places, job_ids, clock):
    """07A: [{run, headline, reason}] of these Runs, from the read status and the TUI use
    (`read_status` and `job_observation.job_view`), so a READY FOR INTEGRATION Run names
    `job candidate J --diff <file>` here exactly as it does there."""
    from baton_v12.job_manager.reading import read_status
    from tools import job_observation
    try:
        document = read_status(selected["job_store"], authority_uuid=selected["authority_uuid"], incarnation="work-show-status",
                               clock=clock, control_store=selected["control_store"], authority_store=places["authority_store"],
                               job_ids=list(job_ids))
    except Exception as failure:                              # noqa: BLE001
        return [dict(headline="UNKNOWN", reason="this Job's Run status could not be read: " + str(getattr(failure, "message", failure)))]
    found = []
    for job in document.get("jobs", ()):
        if job.get("job_id") in job_ids:
            seen = job_observation.job_view(document, job)
            found.append(dict(run=job["job_id"], headline=seen["headline"], reason=seen["headline_reason"]))
    return found


def main(argv):
    """Installed read-only capture/selection recovery view; no backlog polling."""
    from baton_v12.authority import Authority
    from baton_v12.job_manager import JobStore, creation, creation_requests
    from tools import instance
    parser = command_errors.ArgumentParser(prog="work show")
    parser.add_argument("--instance", required=True)
    parser.add_argument("--work", required=True)
    args = parser.parse_args(argv)
    selected = instance.read(args.instance)
    instance.verify(selected)
    places = instance.layout(selected["destination"])
    with Authority.open_readonly(places["authority_store"], expected_authority_uuid=selected["authority_uuid"]) as authority:
        # `--work` takes the compact operator-facing Work ID or the full
        # canonical identity; everything below reads the one resolved Work.
        work = authority.resolve_work(args.work)
        result = dict(work_id=work, display_id=authority.work_display_id(work),
                      work=authority.project_work(work), capture=authority.work_capture(work),
                      nomination=authority.work_selection(work), prerequisites=authority.prerequisites(work),
                      discussion=authority.work_discussion(work), tags=authority.work_tags(work)["tags"],
                      # Job 015: every title/objective the Job has had, oldest
                      # first; `capture` above is the current revision.
                      objective_history=authority.work_objective_history(work),
                      # 05N: every progress status, oldest first; the last is current.
                      progress=authority.work_progress(work)["progress"])
        # 05U round 4 (U3): the Runs that are current NOW, read from the Authority's own Run selection whether
        # or not a nomination exists. A selection that cannot be read is UNKNOWN below, never the nomination.
        try:
            current, unread = _current_runs(authority.job_runs(work)), None
        except Exception as failure:                         # noqa: BLE001
            current, unread = [], str(getattr(failure, "message", None) or failure) or type(failure).__name__
    nomination = result["nomination"]
    if nomination is not None or current:
        instant = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        clock = lambda: instant                              # noqa: E731 -- one instant for the whole read
        with JobStore.open_readonly(selected["job_store"], authority_uuid=selected["authority_uuid"],
                                   incarnation="work-show", clock=clock) as jobs:
            if nomination is not None:
                job_id = nomination["selection"]["job_id"]
                result["retained_request"] = creation_requests.retained_request(jobs, job_id)
                from baton_v12.job_manager.verification_profiles import for_job
                result["verification_profile"] = for_job(jobs, job_id) or {"state": "legacy-unselected"}
                created = creation.created_job_of(jobs, job_id)
                result["admission"] = "accepted" if created is not None and created["state"] == "created" else "nominated-admission-incomplete"
            # 05U round 2: a ready phase that WAITS on a named cause (a paused
            # account) says so here too, with each cause's own fix command.
            # Round 3: read for the Job's CURRENT Runs, so a replacement Run's wait is shown. A current Run this
            # store has not created yet has no phase that could wait.
            admitted = [run for run in current if creation.created_job_of(jobs, run) is not None]
            result["waiting"] = _waiting(jobs, admitted) if admitted else []
            result["cost_tier"] = _tiers(jobs, admitted) if admitted else []
        result["runs"] = _headlines(selected, places, admitted, clock) if admitted else []
    if unread is not None:
        result["waiting"] = _selection_unknown(args.instance, unread)
    if nomination is None:
        result["admission"] = "not-selected"
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0
