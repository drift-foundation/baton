"""Read captured Work and its nomination without mutation."""
from tools import command_errors
import argparse
import json
from datetime import datetime, timezone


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
                      objective_history=authority.work_objective_history(work))
    nomination = result["nomination"]
    if nomination is not None:
        job_id = nomination["selection"]["job_id"]
        with JobStore.open_readonly(selected["job_store"], authority_uuid=selected["authority_uuid"],
                                   incarnation="work-show", clock=lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")) as jobs:
            result["retained_request"] = creation_requests.retained_request(jobs, job_id)
            from baton_v12.job_manager.verification_profiles import for_job
            result["verification_profile"] = for_job(jobs, job_id) or {"state": "legacy-unselected"}
            created = creation.created_job_of(jobs, job_id)
            result["admission"] = "accepted" if created is not None and created["state"] == "created" else "nominated-admission-incomplete"
    else:
        result["admission"] = "not-selected"
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0
