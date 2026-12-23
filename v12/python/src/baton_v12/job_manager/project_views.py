"""Read-only project attribution and exact-identity predicates for every viewer."""
from baton_v12.contracts import ContractRefusal

SCHEMA = "baton.v12.job-project-view/1"


def validate(document):
    """Reject unreadable extensions before a viewer replaces its last good snapshot."""
    catalog = document.get("project_catalog")
    if catalog is not None:
        if not isinstance(catalog, dict) or catalog.get("state") not in ("available", "unavailable"):
            raise ValueError("unreadable project catalog")
        projects = catalog.get("projects", [])
        if not isinstance(projects, list) or any(not isinstance(row, dict) or not isinstance(row.get("project_uuid"), str) for row in projects):
            raise ValueError("unreadable project catalog identities")
    for job in document.get("jobs") or []:
        view = job.get("project_binding")
        if view is None:
            continue  # An older producer supplies no binding knowledge.
        if not isinstance(view, dict) or view.get("schema") != SCHEMA or view.get("state") not in ("bound", "unassigned", "unavailable"):
            raise ValueError("unreadable Job project binding")
        project = view.get("project_id")
        if project is not None and not isinstance(project, str):
            raise ValueError("unreadable Job project identity")
        if view["state"] == "bound" and (not project or not isinstance(view.get("team_id"), str)):
            raise ValueError("bound Job lacks project or team identity")
        if view["state"] == "unassigned" and project is not None:
            raise ValueError("unassigned Job carries a project identity")


def binding(store, job_id):
    from . import creation
    try:
        receipt = creation.project_binding_of(store, job_id)
    except (ContractRefusal, ValueError) as exc:
        return dict(schema=SCHEMA, state="unavailable", project_id=None, reason=str(exc))
    if receipt is None:
        return dict(schema=SCHEMA, state="unassigned", project_id=None)
    return dict(schema=SCHEMA, state="bound", project_id=receipt["project_uuid"],
                team_id=receipt["team_uuid"], project_name=receipt.get("project_name") or receipt["project_uuid"],
                receipt=receipt, names_source="admission receipt")


def catalog(document, path, authority_uuid, jobs=None, control=None, authority=None, recovery=None):
    """Enrich names and include empty projects, without changing admission facts."""
    from baton_v12.authority import Authority, Refusal
    import sqlite3
    from contextlib import nullcontext
    result = dict(document)
    try:
        with (nullcontext(authority) if authority is not None else Authority.open_readonly(path, expected_authority_uuid=authority_uuid, clock=jobs._now if jobs is not None else None)) as authority:
            from ..authority.read_snapshot import load
            authority = load(authority)
            if jobs is not None:
                from .read_snapshot import load as load_jobs
                jobs = load_jobs(jobs)
            work_snapshot = authority.work_snapshot()
            if jobs is not None:
                from . import work_dependencies
                for work in work_snapshot["works"]:
                    if work.get("capture"):
                        work["dependency_view"] = work_dependencies.evaluate(jobs, authority, work["work_id"])
            from . import work_views
            for work in work_snapshot["works"]:
                work["run_history"] = authority.job_runs(work["work_id"])
                if not work.get("capture") and jobs is not None:
                    # 08B: a Job created with its first Run has no capture; its objective is that Run's.
                    work["objective"] = work_views.scheduled_text(authority, jobs, work["work_id"])[1]
            projects = authority.catalog_projects()
            teams = {row["team_uuid"]: row["display_name"] for row in authority.catalog_teams()}
        from . import work_views
        result.update(work_views.join(document, work_snapshot, projects, teams))
        result.update(work_views.job_projection(result, jobs, authority, control, recovery))
        # 098: the catalog's teams too, so a viewer's page header names the instance's team and project.
        result["project_catalog"] = dict(state="available", projects=projects,
                                         teams=[dict(team_uuid=uuid, display_name=name) for uuid, name in teams.items()])
        indexed = {row["project_uuid"]: row for row in projects}
        works = {work.get("work_id"): work for work in result.get("works") or [] if isinstance(work, dict)}
        result["jobs"] = []
        for job in document["jobs"]:
            job = host_run_identity(job, works)
            # 095: a phase waiting for its bound worker names the busy Job by its display id.
            from .projection import bound_wait_names
            job = bound_wait_names(job, works)
            view = dict(job.get("project_binding") or {})
            if view.get("state") == "bound":
                row = indexed.get(view["project_id"])
                if row is None or row["team_uuid"] != view["team_id"] or row["team_uuid"] not in teams:
                    view.update(state="unavailable", reason="catalog binding is missing or inconsistent")
                else:
                    view.update(project_name=row["display_name"], team_name=teams[row["team_uuid"]], names_source="catalog")
            result["jobs"].append(dict(job, project_binding=view))
    except (Refusal, OSError, ValueError, sqlite3.Error) as exc:
        result["work_read"] = dict(schema="baton.v12.work-read/1", state="unavailable", reason=str(exc))
        result["works"] = []
        result["job_projection"] = dict(state="unavailable", reason=str(exc))
        result["job_rows"] = []
        result["unbound_runs"] = []
        result["project_catalog"] = dict(state="unavailable", reason=str(exc))
        result["jobs"] = [dict(job, project_binding=dict(job["project_binding"], state="unavailable", reason="catalog unavailable"))
                          if (job.get("project_binding") or {}).get("state") == "bound" else job for job in document["jobs"]]
    return result


def host_run_identity(job, works):
    """04H: a host Run has no admission receipt; it takes its Work's project
    binding, display id and display name at every read (nothing is stored),
    so existing host Runs render correctly without a new operation."""
    host = job.get("host") or {}
    work = works.get(host.get("work_id")) if host.get("run") else None
    if work is None:
        return job
    binding = dict(work.get("project_binding") or dict(schema=SCHEMA, state="unavailable", project_id=None, reason="Work binding unavailable"))
    binding["names_source"] = "host Run's Work"
    name = work.get("display_name") if isinstance(work.get("display_name"), str) and work["display_name"].strip() else job.get("display_name")
    return dict(job, project_binding=binding, display_name=name)


def project_ids(document):
    """Known stable identities, including empty catalog projects and offline bindings."""
    known = {row["project_uuid"] for row in (document.get("project_catalog") or {}).get("projects", [])}
    known.update((job.get("project_binding") or {}).get("project_id") for job in document.get("jobs") or [])
    known.update((work.get("project_binding") or {}).get("project_id") for work in document.get("works") or [])
    return sorted(known - {None})


def select(document, project=None):
    """None is All projects; unassigned selects only confirmed unbound Jobs."""
    if project is None:
        return document
    jobs = document.get("jobs") or []
    if project != "unassigned":
        if project not in project_ids(document):
            available = (document.get("project_catalog") or {}).get("state") == "available"
            raise ValueError("unknown project UUID: " + project if available else "project catalog unavailable; cannot resolve project UUID: " + project)
    def matches(job):
        view = job.get("project_binding") or {}
        return view.get("state") == "unassigned" if project == "unassigned" else view.get("project_id") == project
    unavailable = sum((job.get("project_binding") or {}).get("state") not in ("bound", "unassigned") for job in jobs)
    selected = dict(document, jobs=[job for job in jobs if matches(job)], project_filter=project, project_filter_unavailable=max(unavailable, document.get("project_filter_unavailable", 0)))
    if "works" in document:
        selected["works"] = [work for work in document["works"] if matches(work)]
    for key in ('job_rows', 'unbound_runs'):
        if key in document:
            selected[key] = [row for row in document[key] if matches(row)]
    return selected


def _named(works, job):
    """04R (owner ruling 2026-12-15): a row's name is its Job's (Work's)
    current captured display_name first, whichever Run is acting; the Run's
    own display_name only for an unbound Run or a Job with no name. None
    when neither has one."""
    from .job_archive import run_work
    work = works.get(run_work(job)) or {}
    for name in (work.get("display_name"), job.get("display_name")):
        if isinstance(name, str) and name.strip():
            return name
    return None


def labels(document, job):
    from .job_archive import run_work
    view = job.get("project_binding") or {}
    state = view.get("state")
    works = {work.get("work_id"): work for work in document.get("works") or [] if isinstance(work, dict)}
    name = _named(works, job)
    if name is None:
        name = "Unnamed (" + str(job.get("job_id")) + ")"
    # The suffix tells two JOBS with one name apart; one Job's Runs (a
    # replaced Run and its superseded predecessors) share its name plainly.
    elif len({run_work(one) or one.get("job_id") for one in document.get("jobs", []) if isinstance(one, dict) and _named(works, one) == name}) > 1:
        name += " (" + str(job.get("job_id"))[:8] + ")"
    project = view.get("project_name") or view.get("project_id") or "Binding unavailable"
    if state == "unassigned":
        project = "Unassigned"
    elif state != "bound":
        project += " (binding unavailable)" if view.get("project_id") else ""
    team = view.get("team_name") or view.get("team_id") or ("Unknown (no project binding)" if state == "unassigned" else "Unknown")
    return dict(job_name=name, project_name=project, team_name=team)


def arguments(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--project", help="filter by stable project UUID")
    group.add_argument("--unassigned", action="store_const", const="unassigned", dest="project", help="only confirmed unassigned Jobs")
    group.add_argument("--all-projects", action="store_const", const=None, dest="project", help="all projects (default)")


def argv(project):
    return [] if project is None else (["--unassigned"] if project == "unassigned" else ["--project", project])


def filter_label(document, project=None):
    selected = select(document, project) if document else {}
    name = "Unassigned" if project == "unassigned" else "All projects"
    if project is not None and project != "unassigned":
        catalog = document.get("project_catalog") or {}
        name = next((row.get("display_name") for row in catalog.get("projects", [])
                     if row["project_uuid"] == project), None) if catalog.get("state") == "available" else None
        if not isinstance(name, str) or not name.strip():
            name = f"Project name unavailable ({project})"
    label = "Filter: " + name
    unavailable = max(selected.get("project_filter_unavailable", 0), sum(
        (job.get("project_binding") or {}).get("state") not in ("bound", "unassigned")
        for job in document.get("jobs") or []))
    if unavailable:
        label += f"; {unavailable} Job(s) have unavailable bindings"
    return label
