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


def _waiting(document, job_ids):
    """[{run, phase, stage_id, state: "WAITING", reason, detail, causes: [{kind, reason, detail, fix}], fixes}] of these Runs.

    Read from the scheduler's own WAITING observation in the status document,
    scoped to the Job's current Runs; ordinary busy capacity names no cause
    and is not listed. `reason` names `account <A> is paused` and `fixes`
    holds the exact `account resume` command(s). Round 3: a wait is listed for
    a queued phase and for a held attempt of any phase (`attempt`: a recovery
    analysis, a judgment or an integration preparation on a paused account)."""
    from tools import job_observation
    job_ids = [job_ids] if isinstance(job_ids, str) else list(job_ids)  # one Run or several
    if isinstance(document, Exception):
        # This view is also the recovery view: a status that cannot be derived never hides the rest of it.
        return [dict(state="UNKNOWN", reason=_unread(document))]
    found = []
    for job in document.get("jobs", ()):
        for stage in job.get("stages", ()) if job.get("job_id") in job_ids else ():
            wait = stage.get("capacity_wait") if type(stage.get("capacity_wait")) is dict else {}
            held = wait.get("attempt") if type(wait.get("attempt")) is dict else None
            if (stage.get("state") == "queued" or held) and wait.get("state") == "WAITING" and any(
                    one.get("kind") != "capacity" for one in wait.get("causes") or ()):
                # 095: the reason status says (`job_observation.wait_reason`: a bound worker's wait in its own words).
                found.append(dict(run=job.get("job_id"), phase=stage.get("kind"), stage_id=stage.get("stage_id"), state="WAITING",
                                  reason=job_observation.wait_reason(stage) or wait.get("reason"), detail=wait.get("detail"), causes=wait["causes"],
                                  fixes=wait.get("fixes") or [], **({"attempt": held} if held else {})))
    return found


def _tiers(document, job_ids):
    """06K (owner ruling 2026-12-17): [{run, current, no_progress_rounds, nominated_tier?, nominate?}] of these
    Runs, from the status document's `cost_tier`: the no-progress count and, below a placed higher tier, the
    owner's structured exits (`{label, command, text}`, each command complete) that nominate it."""
    if isinstance(document, Exception):
        return [dict(state="UNKNOWN", reason=_unread(document))]
    keep = ("current", "no_progress_rounds", "nominated_tier", "nominate")
    return [dict(run=job["job_id"], **{key: job["cost_tier"][key] for key in keep if key in job["cost_tier"]})
            for job in document.get("jobs", ()) if job.get("job_id") in job_ids and type(job.get("cost_tier")) is dict
            and "no_progress_rounds" in job["cost_tier"]]


def _verification(document, job_ids):
    """081 (Drift pilot 28): the argv the Job's current Run is verified by, top-level rather than only inside its
    task document: the status document's `verification` (`creation.job_verification_of`) of the first current
    Run that carries one, else null (no Run yet, or no own task). UNKNOWN with its reason when the read failed."""
    if isinstance(document, Exception):
        return dict(state="UNKNOWN", reason=_unread(document))
    found = {job.get("job_id"): job.get("verification") for job in document.get("jobs", ())}
    return next((found[run] for run in job_ids if found.get(run)), None)


def _resources(document, job_ids):
    """099: [{run, phase, stage_id, caps}] of these Runs: the CPU and memory caps every attempt of each phase runs
    with, frozen at the Job's admission (`job_observation.phase_caps`; null when the Run publishes no limits)."""
    from tools import job_observation
    if isinstance(document, Exception):
        return [dict(state="UNKNOWN", reason=_unread(document))]
    return [dict(run=job.get("job_id"), phase=stage.get("kind"), stage_id=stage.get("stage_id"),
                 caps=job_observation.phase_caps(job, stage.get("kind")))
            for job in document.get("jobs", ()) if job.get("job_id") in job_ids for stage in job.get("stages", ())]


def _unread(failure):
    return "this Job's Run status could not be read: " + str(getattr(failure, "message", failure))


def _read(selected, job_ids, clock):
    """07F (R1): THE status read (`job_status.read`, what `status --json` reads: the same loaders, stores,
    Authority catalog and exchange observer), scoped to these Runs so it stays fast and no other Job's
    records can change it. Headlines, waits and tiers all come from this one document; a read that fails
    is returned as its exception, and each of them says UNKNOWN with its reason."""
    from tools import instance, job_status
    try:
        return job_status.read(instance.settings(selected), clock=clock, job_ids=list(job_ids))
    except Exception as failure:                              # noqa: BLE001
        return failure


def _headlines(document, job_ids):
    """07A/07F: [{run, headline, reason}] of these Runs; each word is `job_observation.job_view`'s
    (`run_word`), so `job status` says what every other surface says."""
    from tools import job_status
    if isinstance(document, Exception):
        return [dict(run=run, headline="UNKNOWN", reason=_unread(document)) for run in job_ids]
    words = job_status.run_words(document, job_ids)
    return [dict(run=run, headline=word, reason=reason) for run, (word, reason) in words.items()]


def main(argv):
    """Installed read-only capture/selection recovery view; no backlog polling."""
    from baton_v12.job_manager import creation, creation_requests, work_views
    from tools import instance
    parser = command_errors.ArgumentParser(prog="work show")
    parser.add_argument("--instance", required=True)
    parser.add_argument("--work", required=True)
    args = parser.parse_args(argv)
    selected = instance.read(args.instance)
    instance.verify(selected)
    instant = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    clock = lambda: instant                                  # noqa: E731 -- one instant for the whole read
    # 08B review r2: ONE read-only open of the instance's stores (`instance.read_stores`) for the whole view.
    with instance.read_stores(selected, incarnation="work-show", clock=clock) as (authority, jobs):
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
        # 08B: the Job's title and FULL current objective, for a Job created with its first Run too (no
        # capture): the one reading `work_views.job_text`, which the export and the TUI Details use.
        result["text"] = work_views.job_text(authority, jobs, work)
        # 093 (PushCoin D57): the Job's archive visibility, the latest decision status reads (`job_archive.states`).
        from baton_v12.job_manager import job_archive
        held = job_archive.states(jobs).get(work) if jobs is not None else None
        result["archive"] = dict(archived=bool(held and held["archived"]), recorded_at=held["recorded_at"] if held else None)
        # 05U round 4 (U3): the Runs that are current NOW, read from the Authority's own Run selection whether
        # or not a nomination exists. A selection that cannot be read is UNKNOWN below, never the nomination.
        try:
            current, unread = _current_runs(authority.job_runs(work)), None
        except Exception as failure:                         # noqa: BLE001
            current, unread = [], str(getattr(failure, "message", None) or failure) or type(failure).__name__
        nomination = result["nomination"]
        # 0AK: a `job schedule J --source-base ready` whose first Run waits to take its base (prerequisites, a base).
        scheduled = creation_requests.scheduled_for(jobs, work) if jobs is not None else None
        if nomination is not None or current:
            if nomination is not None:
                job_id = nomination["selection"]["job_id"]
                result["retained_request"] = creation_requests.retained_request(jobs, job_id)
                from baton_v12.job_manager.verification_profiles import for_job
                result["verification_profile"] = for_job(jobs, job_id) or {"state": "legacy-unselected"}
                created = creation.created_job_of(jobs, job_id)
                result["admission"] = ("accepted" if created is not None and created["state"] == "created"
                                       else "scheduled-waiting" if scheduled is not None and scheduled["job_id"] == job_id
                                       else "nominated-admission-incomplete")
                # 0AK: the source the Run was created from, and when it was taken.
                result["source"] = creation.run_source(jobs, job_id)
            # 05U round 2: a ready phase that WAITS on a named cause (a paused
            # account) says so here too, with each cause's own fix command.
            # Round 3: read for the Job's CURRENT Runs, so a replacement Run's wait is shown. A current Run this
            # store has not created yet has no phase that could wait.
            admitted = [run for run in current if creation.created_job_of(jobs, run) is not None]
            document = _read(selected, admitted, clock) if admitted else None
            result["waiting"] = _waiting(document, admitted) if admitted else []
            result["cost_tier"] = _tiers(document, admitted) if admitted else []
            result["runs"] = _headlines(document, admitted) if admitted else []
            result["verification"] = _verification(document, admitted) if admitted else None
            result["resources"] = _resources(document, admitted) if admitted else []
    if unread is not None:
        result["waiting"] = _selection_unknown(args.instance, unread)
        # 081 (review r1): which Run is current is unknown, so its verification is too -- never null.
        result["verification"] = dict(state="UNKNOWN", reason=result["waiting"][0]["reason"])
    result.setdefault("verification", None)
    if scheduled is not None:
        hold = scheduled.get("hold") or {}
        result["scheduled"] = dict(job_id=scheduled["job_id"], request_id=scheduled["request_id"],
                                   recorded_at=scheduled["recorded_at"], source_base=scheduled["request"]["source_base"],
                                   reason=hold.get("message"), exits=hold.get("exits") or [])
    if nomination is None:
        result["admission"] = "not-selected"
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0
