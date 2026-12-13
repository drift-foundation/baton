"""Shared read-only Work interpretation; no scheduling capability."""
from . import project_views

SCHEMA = 'baton.v12.work-read/1'


def identity(work):
    return (work['authority_uuid'], work['work_id'])


def join(document, snapshot, projects, teams):
    indexed = {row['project_uuid']: row for row in projects}
    jobs = {row['job_id'] for row in document.get('jobs', [])}
    # 03H: the Job's own visibility decision (Runs follow it in the projection).
    archives = document.get('work_archives') or {}
    works = []
    for raw in snapshot['works']:
        capture = raw.get('capture') or {}
        nomination = raw.get('nomination') or {}
        link = (nomination.get('selection') or {}).get('job_id')
        project = capture.get('project_uuid')
        binding = dict(schema=project_views.SCHEMA, state='unassigned', project_id=None)
        if project:
            row = indexed.get(project)
            valid = row is not None and row['team_uuid'] == capture['team_uuid'] and row['team_uuid'] in teams
            binding.update(state='bound' if valid else 'unavailable', project_id=project,
                           team_id=capture['team_uuid'], project_name=row['display_name'] if valid else project,
                           team_name=teams.get(capture['team_uuid']), receipt=capture)
        works.append(dict(raw, authority_uuid=snapshot['authority_uuid'], display_name=capture.get('display_name'),
                          objective=capture.get('objective'), objective_revision=capture.get('objective_revision'),
                          project_binding=binding, job_id=link,
                          admission='linked' if link in jobs else 'admission incomplete / join pending' if link else 'not nominated',
                          archived=bool((archives.get(raw['work_id']) or {}).get('archived')),
                          **({'archive_receipt': archives[raw['work_id']]} if raw['work_id'] in archives else {})))
    return dict(works=works, work_read=dict(schema=SCHEMA, state='available', observed_at=snapshot['observed_at'],
                                          jobs_observed_at=document.get('observed_at')))


def backlog(document):
    jobs = set(document.get('known_job_ids', [])) | {job['job_id'] for job in document.get('jobs', [])}
    return [work for work in document.get('works', []) if work.get('job_id') not in jobs
            and (work.get('phase') == 'parked' or work.get('job_id') or work.get('outcome') == 'satisfied-elsewhere')]


def availability(document):
    envelope = document.get('work_read') or {}
    if envelope.get('state') != 'available':
        return 'Backlog unavailable: ' + envelope.get('reason', 'producer supplies no Work snapshot')
    return 'Works observed ' + str(envelope.get('observed_at', 'unknown'))


def view(document, work):
    labels = project_views.labels(dict(document, jobs=document.get('works', [])), dict(work, job_id=work['work_id']))
    state = 'NOMINATED — admission incomplete / join pending' if work.get('job_id') else str(work.get('phase', 'unknown')).upper()
    elsewhere = work.get("status") == "closed" and work.get("outcome") == "satisfied-elsewhere"
    if elsewhere:
        state = "CLOSED — SATISFIED ELSEWHERE"
    dependencies = work.get('dependency_view')
    if dependencies is not None and not elsewhere:
        state += ' — ' + (('prerequisites complete; not nominated' if not work.get('job_id') else 'prerequisites complete') if dependencies['ready'] else dependencies['reason'])
    elif not elsewhere and work.get('prerequisites', {}).get('edges'):
        state += ' — prerequisite observation unavailable'
    if work.get('archived'):
        state += ' · ARCHIVED'
    # The compact operator-facing Work ID leads the detail, before every other
    # fact; the full canonical identity stays beside it on its own line.
    display = work.get('display_id')
    details = ['Work ID: ' + str(display or 'none (written by an earlier producer)'),
               'Name: ' + str(work.get('display_name')), 'Reason: ' + state,
               'Prerequisites: ' + str(dependencies or work.get('prerequisites')), 'Authority: ' + work['authority_uuid'], 'Work: ' + work['work_id'],
               'Project: ' + str((work.get('project_binding') or {}).get('project_id')),
               'Team: ' + str((work.get('project_binding') or {}).get('team_id')),
               'Objective: ' + str(work.get('objective') or 'unknown'),
               'Objective revision: ' + str(work.get('objective_revision')),
               'Status: ' + str(work.get('status')), 'Phase: ' + str(work.get('phase')),
               'Association: ' + str(work.get('project_binding')), 'Nomination: ' + str(work.get('nomination')),
               'Job: ' + str(work.get('job_id') or 'none'), 'Gate: ' + str(work.get('gate'))]
    if elsewhere:
        details += ["Outcome: satisfied-elsewhere", "Delivery evidence: " + str(work.get("delivery_evidence")),
                    "Rationale: " + str(work.get("rationale"))]
    return dict(labels, kind='work', work_display=display, headline=state, labelled_headline=state, headline_reason='', phases=[], details=details)


def validate(document):
    if 'work_read' not in document and 'works' not in document:
        return
    envelope = document.get('work_read')
    if not isinstance(envelope, dict) or envelope.get('schema') != SCHEMA or envelope.get('state') not in ('available', 'unavailable'):
        raise ValueError('unreadable Work availability')
    works = document.get('works')
    if not isinstance(works, list):
        raise ValueError('unreadable Works')
    identities = set()
    for work in works:
        if not isinstance(work, dict) or any(not isinstance(work.get(key), str) for key in ('authority_uuid', 'work_id')):
            raise ValueError('unreadable Work identity')
        if identity(work) in identities:
            raise ValueError('duplicate Work identity')
        identities.add(identity(work))
        if work.get('job_id') is not None and not isinstance(work['job_id'], str):
            raise ValueError('unreadable Work Job link')
        # Absent in snapshots an earlier producer published; when present it
        # is the compact Work ID and nothing else.
        if work.get('display_id') is not None and not isinstance(work['display_id'], str):
            raise ValueError('unreadable Work display ID')
    project_views.validate(dict(jobs=works))
