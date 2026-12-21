"""SCH-2h: host phases of MANUAL Runs. Work done outside every worker, in Baton.

A host phase is free-form owner or host-agent activity (implementation,
coding, research, review, integration or anything else) in whatever order the
owner chooses. Declaring, starting, annotating and finishing one dispatches no
worker, reserves no allocation and is charged to no worker or provider limit:
every act here is one ordinary journalled operation of the Job Store and
touches no stage, episode, allocation or scheduler row. Status derives each
Run's host state from those records alone, so a restart replays it exactly.

A host phase lives on:
- a host Run: a MANUAL Run opened directly for an existing Work, with no
  stages and therefore no automatic dispatch window (`open_run`);
- an ordinary Run under explicit manual control (`manual_takeover`);
- an open MANUAL research container, beside its research phases.

Every refusal names the command that resolves it.
"""

import hashlib
import json
import uuid

from ..contracts import digest
from ..contracts.errors import refuse
from ..records import read_rows
from ..worker_manager import boundaries
from . import main_thread
from .store import job_signature

OPEN = 'host.open-run'
ADD = 'host.add-phase'
START = 'host.start-phase'
NOTE = 'host.note'
FINISH = 'host.finish-phase'
CLOSE = 'host.close-run'
KINDS = (OPEN, ADD, START, NOTE, FINISH, CLOSE)
OUTCOMES = ('success', 'failure', 'abandoned')
# 057 (owner ruling 2026-12-16): a host phase still open when its Job is
# closed or archived is finished by that act, never by an owner's own finish.
SUPERSEDED = 'superseded'
NOTE_KINDS = ('note', 'finding')
MAX_EVIDENCE = 64
MAX_LOCATOR_BYTES = 1024
MAX_STATEMENT_BYTES = 4096
# 082: every command a host-phase refusal names, as its exact words (`command_line.filled`: a fresh request id, the
# `<instance>` blank, every operand quoted); Job-level commands are the archive table's (`job_archive.STEPS`).
STEPS = dict(
    open_run=('job', 'open-host-run', '<job>', '--instance', '{instance}', '--phase', '<phase>', '--statement', '<text>',
              '--request-id', '{request_id}'),
    reopen_run=('job', 'open-host-run', '<job>', '--instance', '{instance}', '--statement', '<text>', '--request-id', '{request_id}'),
    start=('run', 'start-host-phase', '{run}', '--instance', '{instance}', '--phase', '{phase}', '--request-id', '{request_id}'),
    declare=('run', 'start-host-phase', '{run}', '--instance', '{instance}', '--phase', '{phase}', '--statement', '<text>',
             '--request-id', '{request_id}'),
    note=('run', 'note-host-phase', '{run}', '--instance', '{instance}', '--phase', '{phase}', '--body', '<text>',
          '--request-id', '{request_id}'),
    finish=('run', 'finish-host-phase', '{run}', '--instance', '{instance}', '--phase', '{phase}', '--outcome', '{outcome}',
            '--evidence', '<locator>', '--note', '<text>'),
    # A MANUAL research container closes with no ordinary closure operands (`tools.manual_job` refuses them).
    close_research=('run', 'close', '{run}', '--instance', '{instance}'),
)


def step(name, **operands):
    """One named command in backticks for a refusal: a host-phase one (STEPS) or a Job-level one (`job_archive.step`)."""
    from .. import command_line
    if name not in STEPS:
        from .job_archive import step as archive_step
        return archive_step(name, **operands)
    return command_line.inline(command_line.filled(STEPS[name], **operands))


def _phase_name(phase):
    boundaries.identity(phase, 'host phase')
    if '/' in phase or len(phase) > 128:
        refuse('a host phase name is one bounded word without "/"; rerun run start-host-phase with another --phase <name>')
    return phase


def _statement(text):
    if type(text) is not str or not text.strip() or len(text.encode('utf-8')) > MAX_STATEMENT_BYTES:
        refuse(f'a host phase statement is nonblank text of at most {MAX_STATEMENT_BYTES} UTF-8 bytes; rerun run start-host-phase with --statement <text>')
    return text


def _body(text, what):
    if type(text) is not str or not text.strip() or len(text.encode('utf-8')) > 16384:
        refuse(f'a host {what} is nonblank text of at most 16384 UTF-8 bytes; rerun ' + ('run finish-host-phase with --note <text>' if what == 'finish note' else 'run note-host-phase with --body <text>'))
    return text


def run_id_for(operation_id):
    """The host Run's UUID, derived from its open operation so retries converge."""
    boundaries.identity(operation_id, 'open-host-run operation')
    raw = hashlib.sha256(('baton.v12.host-run\0' + operation_id).encode('utf-8')).digest()[:16]
    return str(uuid.UUID(bytes=raw, version=4))


def _identity(kind, **target):
    return kind + ':' + digest(target)[7:]


def _sequence(connection):
    return connection.execute('SELECT coalesce(max(rowid),0)+1 FROM operations').fetchone()[0]


def _live(connection, kind, job_id):
    """Inside a write transaction: the committed records, never a memo."""
    return [json.loads(row[0]) for row in connection.execute(
        "SELECT result FROM operations WHERE kind=? AND state='committed' AND json_extract(result,'$.job_id')=? ORDER BY rowid",
        (kind, job_id))]


def _all(store, kind):
    from .projection_cache import journal_memo
    return journal_memo(store, ('main_thread', kind), lambda one: main_thread._by_job(one, kind), copy=False)


def records_of(store, job_id):
    """Every host record of one Run, in journal order (status and replay)."""
    found = [one for kind in KINDS for one in _all(store, kind).get(job_id, [])]
    return sorted((json.loads(json.dumps(one)) for one in found), key=lambda one: one['sequence'])


def host_run_ids(store):
    return list(_all(store, OPEN))


def host_run_of(store, job_id):
    records = _all(store, OPEN).get(job_id)
    return json.loads(json.dumps(records[0])) if records else None


def fold(records):
    """The host state of one Run from its records alone (pure; used by status)."""
    if not records:
        return None
    run = next((one for one in records if one['kind'] == OPEN), None)
    closed = next((one for one in records if one['kind'] == CLOSE), None)
    phases = {}

    def declare(one):
        return phases.setdefault(one['phase'], dict(
            phase=one['phase'], statement=one['statement'], threads=one.get('threads', []),
            declared_by=one['actor']['participant'], declared_at=one['recorded_at'],
            state='planned', started_at=None, started_by=None, notes=[], finish=None))

    for one in records:
        if one['kind'] == ADD:
            declare(one)
        elif one['kind'] == START:
            held = phases.get(one['phase']) or declare(one)
            held.update(state='open', started_at=one['recorded_at'], started_by=one['actor']['participant'])
        elif one['kind'] == NOTE:
            phases[one['phase']]['notes'].append(dict(kind=one['note_kind'], body=one['body'], author=one['actor']['participant'],
                                                      recorded_at=one['recorded_at'], operation_id=one['operation_id']))
        elif one['kind'] == FINISH:
            phases[one['phase']].update(state='finished', finish=dict(
                outcome=one['outcome'], evidence=one['evidence'], note=one['note'],
                actor=one['actor']['participant'], recorded_at=one['recorded_at']))
    ordered = sorted(phases.values(), key=lambda one: one['declared_at'])
    started = [one for one in ordered if one['started_at']]
    current = None
    opened = [one for one in started if one['state'] == 'open']
    if opened:
        current = max(opened, key=lambda one: one['started_at'])
    elif started:
        current = max(started, key=lambda one: one['finish']['recorded_at'] if one['finish'] else one['started_at'])
    latest = None
    for one in ordered:
        for note in one['notes']:
            if latest is None or note['recorded_at'] >= latest['recorded_at']:
                latest = dict(note, phase=one['phase'])
        if one['finish'] and (latest is None or one['finish']['recorded_at'] >= latest['recorded_at']):
            latest = dict(kind='finish', body=one['finish']['note'], author=one['finish']['actor'],
                          recorded_at=one['finish']['recorded_at'], phase=one['phase'])
    return dict(schema='baton.v12.host-state/1', managed=True,
                run=None if run is None else dict(work_id=run['work_id'], display_id=run.get('display_id'),
                                                  statement=run['statement'], opened_by=run['actor']['participant'],
                                                  opened_at=run['recorded_at'], threads=run.get('threads', [])),
                work_id=run['work_id'] if run else None,
                closure=None if closed is None else dict(comment=closed['comment'], recorded_by=closed['actor']['participant'],
                                                         recorded_at=closed['recorded_at']),
                phases=ordered, current=None if current is None else current['phase'],
                open_phases=[one['phase'] for one in opened], latest_note=latest)


def report(store, job_id):
    return fold(records_of(store, job_id))


def _target(store, connection, job_id):
    """Which MANUAL Run carries host phases, refused with its fix otherwise."""
    from . import manual_takeover, owner_closure, successful_done
    fix_open = 'open a new host Run: ' + step('open_run')
    if _live(connection, OPEN, job_id):
        if _live(connection, CLOSE, job_id):
            refuse('host Run ' + job_id + ' is closed; ' + fix_open)
        return 'host-run', _live(connection, OPEN, job_id)[0]['work_id']
    container = connection.execute('SELECT closed_at FROM manual_jobs WHERE job_id=?', (job_id,)).fetchone()
    if container is not None:
        if container['closed_at'] or successful_done.owner_receipt(connection, job_id):
            refuse('MANUAL Job ' + job_id + ' is closed; ' + fix_open)
        return 'manual-container', None
    if connection.execute('SELECT 1 FROM jobs WHERE job_id=?', (job_id,)).fetchone() is None:
        refuse('no such Run ' + job_id + '; list Runs with ' + step('status') + ', or ' + fix_open)
    if owner_closure.receipt_in(connection, job_id) or successful_done.owner_receipt(connection, job_id):
        refuse('Run ' + job_id + ' is closed or DONE; ' + fix_open)
    takeover = manual_takeover.receipt_of(store, job_id)
    if takeover is None:
        refuse('host phases need a MANUAL Run; take manual control first: ' + step('take_manual', job='<job>', run=job_id))
    return 'takeover', takeover['work_id']


def work_of(store, job_id):
    """The Work a Run's host threads belong to (None for a research container)."""
    with store.read_snapshot():
        return _target(store, store._connection, job_id)[1]


def _actor(store, authority, actor):
    return main_thread._actor(store, authority, actor)


def open_run(store, authority, *, work_id, display_id, statement, threads, operation_id, actor):
    """A MANUAL host Run for an existing Work: no stages, no dispatch window."""
    actor = _actor(store, authority, actor)
    statement = _statement(statement)
    job_id = run_id_for(operation_id)
    operands = dict(job_id=job_id, work_id=work_id, statement=statement, threads=list(threads), actor=actor)
    operation = _identity(OPEN, job_id=job_id)

    def perform(connection):
        if connection.execute('SELECT 1 FROM jobs WHERE job_id=? UNION ALL SELECT 1 FROM manual_jobs WHERE job_id=?',
                              (job_id, job_id)).fetchone():
            refuse('Run identity ' + job_id + ' is already in use; rerun job open-host-run with another --request-id <uuid>')
        return dict(operands, kind=OPEN, display_id=display_id, operation_id=operation, control_mode='MANUAL',
                    recorded_at=store._now(), sequence=_sequence(connection))
    return store.transact(operation, OPEN, job_signature(OPEN, operands), perform)


def _declared(connection, job_id, phase):
    for kind in (ADD, START):
        for one in _live(connection, kind, job_id):
            if one['phase'] == phase and 'statement' in one:
                return one
    return None


def add_phase(store, authority, job_id, phase, *, statement, threads, actor):
    """Declare one host phase (planned). No order is imposed among phases."""
    actor = _actor(store, authority, actor)
    boundaries.identity(job_id, 'Run')
    phase, statement = _phase_name(phase), _statement(statement)
    operands = dict(job_id=job_id, phase=phase, statement=statement, threads=list(threads), actor=actor)
    operation = _identity(ADD, job_id=job_id, phase=phase)
    signature = job_signature(ADD, operands)

    def perform(connection):
        _target(store, connection, job_id)
        if _declared(connection, job_id, phase) is not None:
            refuse('host phase ' + phase + ' is already declared on Run ' + job_id + ' with another statement; '
                   'choose another --phase name, or start it: ' + step('start', run=job_id, phase=phase))
        return dict(operands, kind=ADD, operation_id=operation, recorded_at=store._now(), sequence=_sequence(connection))
    return _replaying(store, operation, ADD, signature, perform, conflict=lambda: (
        'host phase ' + phase + ' is already declared on Run ' + job_id + ' with another statement; rerun run add-host-phase with another --phase name'))


def _replaying(store, operation, kind, signature, perform, *, conflict):
    """Exact retry replays; a conflicting reuse refuses naming the fix."""
    record = store.operation_record(operation)
    if record is not None and record['signature'] != signature:
        refuse(conflict())
    return store.transact(operation, kind, signature, perform)


def start_phase(store, authority, job_id, phase, *, actor, statement=None, threads=()):
    """Open a host phase. Records actor, statement and start time; dispatches nothing."""
    actor = _actor(store, authority, actor)
    boundaries.identity(job_id, 'Run')
    phase = _phase_name(phase)
    if statement is not None:
        statement = _statement(statement)
    operands = dict(job_id=job_id, phase=phase, actor=actor)
    if statement is not None:
        operands.update(statement=statement, threads=list(threads))
    elif threads:
        refuse('--thread declares a phase; rerun run start-host-phase with --statement <text>, or link threads with run add-host-phase')
    operation = _identity(START, job_id=job_id, phase=phase)
    signature = job_signature(START, operands)
    more = dict(run=job_id, phase=phase)

    def perform(connection):
        _target(store, connection, job_id)
        declared = _declared(connection, job_id, phase)
        if declared is None and statement is None:
            refuse('host phase ' + phase + ' is not declared on Run ' + job_id + '; declare and start it in one step: '
                   + step('declare', **more))
        if declared is not None and statement is not None and (declared['statement'], declared.get('threads', [])) != (statement, list(threads)):
            refuse('host phase ' + phase + ' is declared with another statement; start it without --statement: '
                   + step('start', **more))
        record = dict(operands, kind=START, operation_id=operation, recorded_at=store._now(), sequence=_sequence(connection))
        if declared is not None:
            record.pop('statement', None)
            record.pop('threads', None)
        return record
    return _replaying(store, operation, START, signature, perform, conflict=lambda: (
        'host phase ' + phase + ' on Run ' + job_id + ' was already started; add a note with ' + step('note', **more)
        + ', finish it with ' + step('finish', outcome='success', **more) + ', or start another --phase'))


def _require_open(connection, job_id, phase, act):
    more = dict(run=job_id, phase=phase)
    if not any(one['phase'] == phase for one in _live(connection, START, job_id)):
        if _declared(connection, job_id, phase) is None:
            refuse('host phase ' + phase + ' is not declared on Run ' + job_id + '; start it first: ' + step('declare', **more))
        refuse('host phase ' + phase + ' is planned, not open; ' + act + ' needs it started: ' + step('start', **more))
    finished = next((one for one in _live(connection, FINISH, job_id) if one['phase'] == phase), None)
    if finished is not None:
        refuse('host phase ' + phase + ' finished ' + finished['outcome'] + ' at ' + finished['recorded_at']
               + '; continue under a new phase: ' + step('declare', run=job_id, phase='<new-phase>'))


def note(store, authority, job_id, phase, *, body, note_kind, operation_id, actor):
    """Append one attributed, timestamped note or finding to an open host phase."""
    actor = _actor(store, authority, actor)
    boundaries.identity(job_id, 'Run')
    boundaries.identity(operation_id, 'note operation')
    phase = _phase_name(phase)
    if note_kind not in NOTE_KINDS:
        refuse('a host note kind is note or finding; rerun run note-host-phase with --kind note or --kind finding')
    body = _body(body, note_kind)
    operands = dict(job_id=job_id, phase=phase, note_kind=note_kind, body=body, actor=actor)
    operation = _identity(NOTE, job_id=job_id, phase=phase, operation=operation_id)

    def perform(connection):
        _target(store, connection, job_id)
        _require_open(connection, job_id, phase, 'a ' + note_kind)
        return dict(operands, kind=NOTE, operation_id=operation, request=operation_id,
                    recorded_at=store._now(), sequence=_sequence(connection))
    return _replaying(store, operation, NOTE, job_signature(NOTE, operands), perform, conflict=lambda: (
        'note operation ' + operation_id + ' already recorded different text; rerun run note-host-phase with a new --request-id <uuid> for a new note'))


def _locators(evidence):
    if type(evidence) not in (list, tuple) or not evidence or len(evidence) > MAX_EVIDENCE:
        refuse(f'finishing a host phase needs 1 to {MAX_EVIDENCE} evidence locators (paths, commits, digests); rerun run finish-host-phase with --evidence <locator> (repeatable)')
    held = []
    for one in evidence:
        if type(one) is not str or not one.strip() or len(one.encode('utf-8')) > MAX_LOCATOR_BYTES or '\n' in one:
            refuse(f'an evidence locator is one nonblank line of at most {MAX_LOCATOR_BYTES} UTF-8 bytes; rerun run finish-host-phase with --evidence <path|commit|digest>')
        if one not in held:
            held.append(one)
    return held


def finish(store, authority, job_id, phase, *, outcome, evidence, note, actor, _ending=False):
    """Finish an open host phase: outcome, evidence locators and a note. Exact retry replays."""
    actor = _actor(store, authority, actor)
    boundaries.identity(job_id, 'Run')
    phase = _phase_name(phase)
    if outcome not in OUTCOMES and not (_ending and outcome == SUPERSEDED):
        refuse('rerun run finish-host-phase with --outcome success, failure or abandoned')
    operands = dict(job_id=job_id, phase=phase, outcome=outcome, evidence=_locators(evidence),
                    note=_body(note, 'finish note'), actor=actor)
    operation = _identity(FINISH, job_id=job_id, phase=phase)

    def perform(connection):
        _target(store, connection, job_id)
        _require_open(connection, job_id, phase, 'finishing')
        return dict(operands, kind=FINISH, operation_id=operation, recorded_at=store._now(), sequence=_sequence(connection))

    def conflict():
        held = json.loads(store.operation_record(operation)['result'] or 'null') or {}
        return ('host phase ' + phase + ' already finished ' + str(held.get('outcome')) + ' at ' + str(held.get('recorded_at'))
                + ' with other evidence or note; add a note under a new phase: ' + step('declare', run=job_id, phase='<new-phase>'))
    return _replaying(store, operation, FINISH, job_signature(FINISH, operands), perform, conflict=conflict)


def require_no_open_phase(connection, job_id):
    """Every closure path (host Run, ordinary owner closure, MANUAL container,
    owner DONE) refuses while a host phase is open, inside its own transaction."""
    started = {one['phase'] for one in _live(connection, START, job_id)}
    finished = {one['phase'] for one in _live(connection, FINISH, job_id)}
    if started - finished:
        phase = sorted(started - finished)[0]
        refuse('host phase ' + phase + ' of Run ' + job_id + ' is still open; finish it first: '
               + step('finish', run=job_id, phase=phase, outcome='<success|failure|abandoned>'))


def close_run(store, authority, job_id, *, comment, actor):
    """Close a host Run with an owner comment once no host phase is open."""
    actor = _actor(store, authority, actor)
    boundaries.identity(job_id, 'Run')
    if type(comment) is not str or not comment.strip() or len(comment.encode('utf-8')) > 16384:
        refuse('closing a host Run needs a nonblank owner comment; a host Run closes with its Job: ' + step('close', job='<job>', outcome='<outcome>'))
    operands = dict(job_id=job_id, comment=comment, actor=actor)
    operation = _identity(CLOSE, job_id=job_id)

    def perform(connection):
        if not _live(connection, OPEN, job_id):
            refuse('Run ' + job_id + ' is not a host Run; a Run that a Job owns closes with its Job: ' + step('close', job='<job>', outcome='<outcome>')
                   + '; a research container that belongs to no Job closes with ' + step('close_research', run=job_id))
        require_no_open_phase(connection, job_id)
        return dict(operands, kind=CLOSE, operation_id=operation, recorded_at=store._now(), sequence=_sequence(connection))
    return _replaying(store, operation, CLOSE, job_signature(CLOSE, operands), perform, conflict=lambda: (
        'host Run ' + job_id + ' was already closed with another comment; it stays closed; open a new one with ' + step('reopen_run')))


def open_phases(store, job_id):
    """The host phases of one Run started and not finished, in name order."""
    with store.read_snapshot():
        started = {one['phase'] for one in _live(store._connection, START, job_id)}
        finished = {one['phase'] for one in _live(store._connection, FINISH, job_id)}
    return sorted(started - finished)


def open_host_runs(store, work_id):
    """The host Runs opened for Job `work_id` that are not yet closed."""
    closed = _all(store, CLOSE)
    return sorted(run for run, records in _all(store, OPEN).items()
                  if records and records[0]['work_id'] == work_id and not closed.get(run))


def end_with_job(store, authority, job_id, *, reason, evidence, actor):
    """057 (owner ruling 2026-12-16): a MANUAL host Run has no worker to stop,
    so closing or archiving its Job ends it; 07D: so does `job end-host-run J`,
    which keeps the Job open. Each host phase still open is
    finished `superseded` with the Job's outcome as its evidence and `reason`
    as its note, then the Run closes with `reason` as its comment; every step is
    one ordinary attributed host record, and an exact retry replays each.
    Returns the closure record (an already-closed Run keeps its own)."""
    if host_run_of(store, job_id) is None:
        refuse('Run ' + job_id + ' is not a host Run; nothing was ended')
    held = _all(store, CLOSE).get(job_id)
    if held:
        return json.loads(json.dumps(held[0]))
    for phase in open_phases(store, job_id):
        finish(store, authority, job_id, phase, outcome=SUPERSEDED, evidence=evidence, note=reason, actor=actor, _ending=True)
    return close_run(store, authority, job_id, comment=reason, actor=actor)


def run_status(store, job_id, host):
    """The status document of one host Run (no stages; MANUAL; owner-closed)."""
    from . import documents, project_views
    run = host['run']
    closure = host['closure']
    return documents.job_status(
        job_id=job_id, submission_id=None, input_digest=None, policy_digest=None, test_scope=[],
        terminal_policy='owner-close', execution_limits=None, stages=[], cancellation=None, mode='MANUAL',
        control_mode='MANUAL', lifecycle='closed' if closure else 'open', created_at=run['opened_at'],
        closed_at=closure['recorded_at'] if closure else None, display_name=run['statement'].splitlines()[0][:120],
        # 04H: never claim "unassigned"; the read joins the Work's binding (project_views.host_run_identity).
        project_binding=dict(schema=project_views.SCHEMA, state='unavailable', project_id=None,
                             reason="a host Run takes its Work's project binding from the Authority read"), host=host)


def attach(store, jobs):
    """Status: each Run's host state, and every host Run as its own MANUAL Run."""
    known = {job['job_id'] for job in jobs}
    for job in jobs:
        host = report(store, job['job_id'])
        if host is not None:
            job['host'] = host
    for job_id in host_run_ids(store):
        if job_id not in known:
            jobs.append(run_status(store, job_id, report(store, job_id)))
    return jobs
