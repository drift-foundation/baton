"""Shared read-only Work interpretation; no scheduling capability."""
from . import project_views

SCHEMA = 'baton.v12.work-read/1'


# 08B (owner 2026-12-20): a Job objective is up to 32 KiB, and the status document repeats it in every
# receipt that carries it (capture, nomination, Run selection, project binding: ~7 copies a Job), so 45
# full briefs made a 10 MB status.json. The published document keeps the first lines and a last line
# naming the full length and where the full text is read; `objective_length` beside it is that length. `job status J`, the TUI Details (`read_objective`) and
# the worker's task read the full text from the Authority.
SUMMARY_LINES = 3
SUMMARY_CHARS = 240
FULL_TEXT = 'job status J'


def summary(text):
    """The first lines of an objective, at most SUMMARY_LINES lines and SUMMARY_CHARS characters."""
    return '\n'.join(text.splitlines()[:SUMMARY_LINES])[:SUMMARY_CHARS].rstrip()


def summarized(document):
    """The published form of a status document: every `objective` longer than its summary is replaced
    by the summary and its note, with `objective_length` beside it. A short objective is left byte-identical; the
    document passed in is not changed."""
    def walk(value):
        if isinstance(value, list):
            return [walk(one) for one in value]
        if not isinstance(value, dict):
            return value
        held = {key: walk(one) for key, one in value.items()}
        text = value.get('objective')
        if isinstance(text, str) and summary(text) != text:
            # The note is part of the published text, so every renderer shows it as it shows any objective.
            held.update(objective=summary(text) + '\n(first lines of ' + str(len(text)) + ' characters; full text: '
                        + FULL_TEXT + ')', objective_length=len(text))
        return held
    return walk(document)


def scheduled_text(authority, store, work_id):
    """(title, objective) of a Job created with its first Run (`job create --schedule`), which has no
    capture: that Run's committed creation receipt, else (a creation interrupted before it committed)
    the Run's retained request. (None, None) with no Job store or no Run."""
    from . import creation, creation_requests
    run = (authority.work_project(work_id) or {}).get('job_id')
    if store is None or not run:
        return None, None
    created = creation.created_receipt(store, run)
    if created is not None:
        return created.get('display_name'), (created.get('task') or {}).get('statement')
    task = ((creation_requests.retained_request(store, run) or {}).get('request') or {}).get('task') or {}
    return task.get('task_id'), task.get('statement')


def job_text(authority, store, work_id):
    """08B: THE reading of a Job's title and FULL current objective, for every Job: its capture at the
    current revision, else its scheduled Run's text (`scheduled_text`, revision None)."""
    captured = authority.work_capture(work_id)
    if captured is not None:
        return dict(title=captured['display_name'], objective=captured['objective'],
                    objective_revision=captured['objective_revision'])
    title, objective = scheduled_text(authority, store, work_id)
    return dict(title=title, objective=objective, objective_revision=None)


def identity(work):
    return (work['authority_uuid'], work['work_id'])


def join(document, snapshot, projects, teams):
    indexed = {row['project_uuid']: row for row in projects}
    jobs = {row['job_id'] for row in document.get('jobs', [])}
    # 03H: the Job's own visibility decision (Runs follow it in the projection).
    archives = document.get('work_archives') or {}
    # 081 (review r1): a Job created and scheduled directly has no capture; its project is its Run's
    # admission receipt, so a project filter keeps the Job beside its Run instead of only the Run.
    from .job_archive import run_work
    admitted = {run_work(job): job['project_binding'] for job in document.get('jobs', [])
                if (job.get('project_binding') or {}).get('state') == 'bound' and run_work(job)}
    works = []
    for raw in snapshot['works']:
        capture = raw.get('capture') or {}
        nomination = raw.get('nomination') or {}
        link = (nomination.get('selection') or {}).get('job_id')  # 03L: the Work row keeps its nominated Run; the current Run is run_selection's
        project = capture.get('project_uuid')
        binding = dict(schema=project_views.SCHEMA, state='unassigned', project_id=None)
        if project:
            row = indexed.get(project)
            valid = row is not None and row['team_uuid'] == capture['team_uuid'] and row['team_uuid'] in teams
            binding.update(state='bound' if valid else 'unavailable', project_id=project,
                           team_id=capture['team_uuid'], project_name=row['display_name'] if valid else project,
                           team_name=teams.get(capture['team_uuid']), receipt=capture)
        elif raw['work_id'] in admitted:
            binding = dict(admitted[raw['work_id']])
        works.append(dict(raw, authority_uuid=snapshot['authority_uuid'], display_name=capture.get('display_name'),
                          objective=capture.get('objective') or raw.get('objective'), objective_revision=capture.get('objective_revision'),
                          project_binding=binding, job_id=link,
                          admission='linked' if link in jobs else 'admission incomplete / join pending' if link else 'not nominated',
                          archived=bool((archives.get(raw['work_id']) or {}).get('archived')),
                          **({'archive_receipt': archives[raw['work_id']]} if raw['work_id'] in archives else {})))
    return dict(works=works, work_read=dict(schema=SCHEMA, state='available', observed_at=snapshot['observed_at'],
                                          jobs_observed_at=document.get('observed_at')))


def backlog(document):
    jobs = set(document.get('known_job_ids', [])) | {job['job_id'] for job in document.get('jobs', [])}
    from .job_archive import host_ended_open_jobs
    # 07D: an open Job whose host Runs all ended is listed here again (PARKED).
    hosted = {(job.get('host') or {}).get('work_id') for job in document.get('jobs', []) if (job.get('host') or {}).get('run')} \
        - host_ended_open_jobs(document)
    # 09K (review r2): and an open Job no Run row lists (queued, never nominated) is a Job too, never "No Jobs".
    from .job_archive import run_work
    with_runs = {run_work(job) for job in document.get('jobs', [])} - host_ended_open_jobs(document)
    return [work for work in document.get('works', []) if work.get('job_id') not in jobs and work.get('work_id') not in hosted
            and (work.get('phase') == 'parked' or work.get('job_id') or work.get('outcome') == 'satisfied-elsewhere'
                 or (work.get('status') == 'open' and work.get('work_id') not in with_runs))]


def mail_of(work):
    """092 M4: a Job's published mail `{total, new, waiting}` (`mail.summary`), or None when it has none."""
    held = work.get('mail') if isinstance(work, dict) else None
    return held if isinstance(held, dict) and isinstance(held.get('total'), int) and held['total'] > 0 else None


def mail_cell(held):
    """092 M4 (owner 2026-12-23): THE MAIL cell of a Job, `total/new` (e.g. 3/1); blank without mail."""
    return '%d/%d' % (held['total'], held.get('new') or 0) if held else ''


def mail_words(held):
    """092 M4: a Job's mail in words: "3 messages, 1 new for us, 1 waiting for the other team"."""
    total, new, waiting = held['total'], held.get('new') or 0, held.get('waiting') or 0
    return ('%d message%s' % (total, '' if total == 1 else 's') + (', %d new for us' % new if new else '')
            + (', %d waiting for the other team' % waiting if waiting else ''))


def for_us(document):
    """092 M4: the Jobs (work ids) with new mail for us -- incoming messages no outgoing one answers yet."""
    return {work.get('work_id') for work in document.get('works') or () if (mail_of(work) or {}).get('new')}


def works_by_id(document):
    """THE lookup of a status document's Jobs by Work id: {work_id: Job}."""
    return {work.get('work_id'): work for work in (document or {}).get('works') or () if isinstance(work, dict)}


def mail_member(document, mailbox=None):
    """092 M4: THE instance `mail` member of a status document, composed once by the shared status read
    (`reading.read_status`) before any filter: `{team, waiting_intake, bad, unconfirmed, for_us, jobs, waiting,
    held_unhandled}` -- `for_us` the new messages, `jobs` the Jobs holding them, `waiting` ours no other team has
    answered yet, `held_unhandled` the Runs held before READY by mail they never handled, beside this instance's
    `mailbox` (`tools/mail_command.mailbox_state`: None when mail is not set up, else its `team` and entry counts).
    When either cannot be read -- the mailbox (`unavailable` in it) or the Jobs (no Job snapshot) -- the member is
    `{team?, unavailable}` with the reason and NO count: nothing is shown that was not read. None when there is no
    mailbox, no Job has mail and no Run is held."""
    held = sum(1 for run in document.get('jobs') or () if isinstance(run, dict) and (run.get('mail') or {}).get('unhandled'))
    team = {'team': mailbox['team']} if mailbox and mailbox.get('team') else {}
    if mailbox and mailbox.get('unavailable'):
        return dict(team, unavailable=mailbox['unavailable'])
    if (document.get('work_read') or {}).get('state') != 'available':
        return dict(team, unavailable='Job mail unknown: ' + availability(document)) if mailbox or held else None
    rows = [mail_of(work) for work in document.get('works') or ()]
    rows = [one for one in rows if one]
    if not rows and not held and not mailbox:
        return None
    return dict(mailbox or {}, for_us=sum(one.get('new') or 0 for one in rows), jobs=sum(1 for one in rows if one.get('new')),
                waiting=sum(one.get('waiting') or 0 for one in rows), held_unhandled=held)


def mail_unknown(document):
    """092 M4: why a status document cannot say which Jobs have new mail for us -- its instance `mail` member says
    `unavailable`, or it has no Job snapshot -- or None. An empty "for us" list then says this, never "no new mail"."""
    member = document.get('mail')
    if isinstance(member, dict) and member.get('unavailable'):
        return str(member['unavailable'])
    if (document.get('work_read') or {}).get('state') != 'available':
        return availability(document)
    return None


def select_for_us(document):
    """092 M4: `status --for-us`: only the Jobs with new mail for us (`for_us`), with their Runs, whatever else is chosen."""
    from .job_archive import run_work
    wanted = for_us(document)
    result = dict(document, mail_filter='for-us', jobs=[job for job in document.get('jobs') or [] if run_work(job) in wanted])
    for member in ('works', 'job_rows'):
        if member in document:
            result[member] = [row for row in document[member] if isinstance(row, dict) and row.get('work_id') in wanted]
    return result


def availability(document):
    envelope = document.get('work_read') or {}
    if envelope.get('state') != 'available':
        return 'Backlog unavailable: ' + envelope.get('reason', 'producer supplies no Job snapshot')
    return 'Jobs observed ' + str(envelope.get('observed_at', 'unknown'))


# 03W; 081 review r2: the state alone. A snapshot names no instance and cannot prove a replacement is not
# already pending, so no command this line could print would be grounded and runnable as shown.
PARKED_HINT = 'Run cancelled; Job open: it runs again only when its Run is replaced, and ends only when the Job is closed'


def run_cancelled(run):
    """03W: the Run's cancellation shutdown is complete (full Run or 040 summary)."""
    return isinstance(run, dict) and ((run.get('cancellation') or {}).get('shutdown') == 'complete' or run.get('cancellation_shutdown') == 'complete')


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
    details = ['Job ID: ' + str(display or 'none (written by an earlier producer)'),
               'Name: ' + str(work.get('display_name')), 'Reason: ' + state,
               'Prerequisites: ' + str(dependencies or work.get('prerequisites')), 'Authority: ' + work['authority_uuid'], 'Full Job ID: ' + work['work_id'],
               'Project: ' + str((work.get('project_binding') or {}).get('project_id')),
               'Team: ' + str((work.get('project_binding') or {}).get('team_id')),
               'Objective: ' + str(work.get('objective') or 'unknown'),
               'Objective revision: ' + str(work.get('objective_revision')),
               'Status: ' + str(work.get('status')), 'Phase: ' + str(work.get('phase')),
               'Association: ' + str(work.get('project_binding')), 'Nomination: ' + str(work.get('nomination')),
               'Run: ' + str(work.get('job_id') or 'none'), 'Gate: ' + str(work.get('gate'))]
    if mail_of(work):
        details.append('Mail: ' + mail_words(mail_of(work)))
    if elsewhere:
        details += ["Outcome: satisfied-elsewhere", "Delivery evidence: " + str(work.get("delivery_evidence")),
                    "Rationale: " + str(work.get("rationale"))]
    return dict(labels, kind='work', work_display=display, headline=state, labelled_headline=state, headline_reason='', phases=[], details=details)


def validate(document):
    if 'work_read' not in document and 'works' not in document:
        return
    envelope = document.get('work_read')
    if not isinstance(envelope, dict) or envelope.get('schema') != SCHEMA or envelope.get('state') not in ('available', 'unavailable'):
        raise ValueError('unreadable Job availability')
    works = document.get('works')
    if not isinstance(works, list):
        raise ValueError('unreadable Jobs')
    identities = set()
    for work in works:
        if not isinstance(work, dict) or any(not isinstance(work.get(key), str) for key in ('authority_uuid', 'work_id')):
            raise ValueError('unreadable Job identity')
        if identity(work) in identities:
            raise ValueError('duplicate Job identity')
        identities.add(identity(work))
        if work.get('job_id') is not None and not isinstance(work['job_id'], str):
            raise ValueError('unreadable Job Run link')
        # Absent in snapshots an earlier producer published; when present it
        # is the compact Work ID and nothing else.
        if work.get('display_id') is not None and not isinstance(work['display_id'], str):
            raise ValueError('unreadable Job display ID')
    project_views.validate(dict(jobs=works))


def run_summary(run):
    """040: a Job row REFERENCES its Runs; the whole Run document lives once,
    in the status document's `jobs`, and is read from there by `run_id`
    (`run_document`). Repeating it per row made the document grow with
    rows x Runs (96 MB live, past every reader's bound)."""
    if not isinstance(run, dict):
        return None
    cancellation = run.get('cancellation') or {}
    return dict(reference='jobs', job_id=run.get('job_id'), display_name=run.get('display_name'),
                lifecycle=run.get('lifecycle'), project_binding=run.get('project_binding'),
                cancellation_shutdown=cancellation.get('shutdown') if isinstance(cancellation, dict) else None,
                stages=[dict(stage_id=stage.get('stage_id'), kind=stage.get('kind'), state=stage.get('state'),
                             attempt_id=stage.get('attempt_id')) for stage in run.get('stages') or [] if isinstance(stage, dict)])


def run_document(document, summary):
    """The full Run a row's summary references, from `jobs`; `None` when the
    document carries no such Run (an absent observation, never a guess).
    A row built before 040 carried the full Run and is answered as is."""
    if not isinstance(summary, dict):
        return None
    if summary.get('reference') != 'jobs':
        return summary
    return next((run for run in (document or {}).get('jobs') or [] if run.get('job_id') == summary.get('job_id')), None)


def job_projection(document, store, authority, control=None, recovery=None):
    """One durable Job row, with Run evidence kept in detail.

    Cross-owner snapshots are observations, not dispatch permission. In
    particular, missing custody evidence cannot discharge a replacement hold.
    Historical per-Run archive receipts never hide a Job.
    """
    from . import run_replacement, scheduler, review_uncertainty, ending
    runs = {run['job_id']: run for run in document.get('jobs', [])}
    from ..contracts import ContractRefusal

    def ending_or_unavailable(stage):
        # One unreadable ending record is labelled on its own attempt; it
        # never fails the whole status read.
        try:
            return ending.ending_of(store, stage["stage_id"], stage["episode"])
        except ContractRefusal as exc:  # decode faults arrive as ContractRefusal (boundaries.adopted)
            return dict(availability='unavailable', reason='ending record unreadable: ' + str(exc))
    recovery_endings = {stage["attempt_id"]: ending_or_unavailable(stage)
                        for run in runs.values() for stage in run.get("stages", [])
                        if store is not None and stage.get("attempt_id") and stage.get("episode")}
    from ..records import read_rows
    recovery_outputs = {one['runtime_attempt_id']: one['output'] for one in read_rows(control._connection, 'attempts',
                        columns=('runtime_attempt_id', 'output'))} if control is not None else {}
    rows, bound = [], set()
    uncertainties = review_uncertainty.items_of(store) if store is not None else []
    for work in document.get('works', []):
        history = work['run_history']
        selected, acting = history['selected_job_id'], history['acting_job_id']
        identities = [entry['job_id'] for entry in history['history']]
        bound.update(identities)
        pending = bool(history['history'] and history['history'][-1]['disposition'] == 'replacement-pending')
        barrier = dict(state='not-pending')
        if pending:
            entry = history['history'][-1]['receipt']
            operation = entry.get('reservation_operation')
            binding = run_replacement.receipt(store, operation, run_replacement.BIND) if store is not None and operation else None
            if binding is None or control is None:
                barrier = dict(state='unavailable', reason='replacement binding or control snapshot unavailable')
            else:
                try:
                    barrier = dict(scheduler.replacement_barrier(store, authority, control, binding), state='observed',
                                   observed_at=document.get('observed_at'), meaning='recorded evidence; no runtime refresh')
                except ContractRefusal as exc:  # decode faults arrive as ContractRefusal (boundaries.adopted)
                    barrier = dict(state='unavailable', reason='replacement evidence unreadable: ' + str(exc))
        current = runs.get(acting or selected)
        outcome = work.get('outcome')
        if history['satisfying_job_id'] and history['done_receipt'] and outcome in (None, 'satisfying'):
            word = 'DONE'
        elif work.get('status') == 'closed':
            word = {'satisfied-elsewhere': 'SATISFIED', 'cancelled': 'CANCELLED', 'rejected': 'REJECTED', 'non-satisfying': 'UNSATISFIED'}.get(outcome)
            if outcome == 'satisfying' and history['satisfying_job_id'] and history['done_receipt']:
                word = 'DONE'
        else:
            # 03W (owner, 2026-12-13): an open Work whose current Run was cancelled is PARKED, not
            # CANCELLED; CANCELLED belongs to a Work closed as cancelled.
            word = 'PARKED' if not identities or run_cancelled(current) else 'ACTIVE'
        own = {stage.get('attempt_id') for run_id in identities for stage in (runs.get(run_id) or {}).get('stages', [])} - {None}
        rows.append(dict(work, job_word=word, outcome_evidence='available' if word else 'unavailable',
                         selected_run_id=selected, acting_run_id=acting, satisfying_run_id=history['satisfying_job_id'],
                         runs=[dict(selection=entry, observation=run_summary(runs.get(entry['job_id']))) for entry in history['history']],
                         acting_run=run_summary(current),
                         recovery_endings={key: value for key, value in recovery_endings.items() if key in own},
                         recovery_outputs={key: value for key, value in recovery_outputs.items() if key in own}, replacement_barrier=barrier,
                         # 08Y r1: the Job's own visibility decision, as joined (`join`); never a Run's.
                         archived=bool(work.get('archived')), archive_receipt=work.get('archive_receipt'),
                         credential_recovery={stage['attempt_id']: (recovery or {}).get(stage['attempt_id'], dict(availability='unavailable'))
                                              for stage in (current or {}).get('stages', []) if stage.get('attempt_id')},
                         review_uncertainty=[item for item in uncertainties if item['job_id'] in identities],
                         inherited_decisions=[dict(run_id=run_id, decisions=runs[run_id].get('owner_decisions', []),
                                                   questions=runs[run_id].get('owner_questions', [])) for run_id in identities if run_id in runs],
                         observation_state='available' if current is not None or not identities else 'unavailable',
                         observed_at=document.get('observed_at')))
    return dict(job_projection=dict(state='available', schema='baton.v12.job-projection/1',
                                    observed_at=document.get('observed_at'), meaning='recorded evidence; no runtime refresh'),
                job_rows=rows, recovery_endings=recovery_endings, recovery_outputs=recovery_outputs, unbound_runs=[dict(run_summary(run), diagnostic='unbound historical Run') for key, run in runs.items() if key not in bound and not (run.get('host') or {}).get('run')])
