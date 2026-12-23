"""Authenticated Job visibility, serialized with closure and Run selection.

The existing operation journal is the archive journal: no schema conversion,
receipt rewriting, or inference from historical Run flags. Resource evidence is
acquired by trusted manager composition before entering this owner's transaction.
"""
import json

from ..records import read_rows
from .catalog import _owner
from .display import resolve, display_of
from .errors import Refusal
from .identity import signature_of, check_opaque_id, check_timestamp
from . import run_selection

SCHEMA = 'baton.v12.job-archive/1'
KIND = 'job-archive'


def step(name, **operands):
    """One named command, in backticks for a refusal: 082, an entry of the one archive command table
    (`job_manager.job_archive.STEPS`, parsed through the router by tests/tools/test_terminal_job_archive.py)."""
    from ..job_manager.job_archive import step as archive_step
    return archive_step(name, **dict(dict(outcome='<outcome>'), **operands))


def history(core, work_id):
    core._work(work_id)
    receipts = []
    for row in read_rows(core._store._db, 'operation', columns=('result',), equal=(('state', 'committed'),), order=('rowid',)):
        value = json.loads(row[0])
        if isinstance(value, dict) and value.get('schema') == SCHEMA and value.get('work_id') == work_id:
            receipts.append(value)
    return receipts


def read(core, work):
    work_id = resolve(core, work)
    def snapshot():
        receipts = history(core, work_id)
        return receipts[-1] if receipts else None
    return core._store.read_snapshot(snapshot)


def intent(core, owner, work, archived, operation_id):
    actor = _owner(core, owner)
    check_opaque_id(operation_id, 'archive requires a stable operation id')
    if type(archived) is not bool:
        raise Refusal('archive visibility must be boolean')
    work_id = resolve(core, work)
    core._work(work_id)
    signature = signature_of(KIND, dict(work_id=work_id, archived=archived, actor=actor))
    return work_id, actor, signature


def replay(core, operation_id, signature):
    record = core._store.operation_record(operation_id)
    if record is None:
        return None
    # Use the journal's own collision, refusal and retirement rules.
    return core._store.replay(operation_id, signature, lambda: None, at=core._now())


def pending(core, selection):
    from .nomination import work_selection
    nomination = work_selection(core, selection['work_id'])
    return [row for row in selection['history'] if row['disposition'] == 'replacement-pending'
            or row['disposition'] == 'reserved' and (nomination is None or nomination['activation'] is None)]


def require_closed(current):
    """THE closed-state guard of an archive: only a closed Job is archived."""
    work_id = current['work_id']
    if current['status'] != 'closed':
        raise Refusal('Job is open; close it with ' + step('close', job=work_id) + ' before ' + step('archive', job=work_id))


def _journal(core, owner, *, work, archived, operation_id, guard, at=None):
    """THE archive journal write, under the journal's replay rules. `guard(current, previous)` refuses, or returns the
    Runs the receipt names; `at` is an imported archive time (08Y), else now."""
    work_id, actor, signature = intent(core, owner, work, archived, operation_id)
    def act():
        current = core.project_work(work_id)
        previous = history(core, work_id)
        runs = guard(current, previous)
        return dict(schema=SCHEMA, authority_uuid=core.authority_uuid, work_id=work_id,
                    display_id=display_of(core, work_id), archived=archived, operation_id=operation_id,
                    authority_revision=len(previous) + 1, runs=sorted(runs), recorded_by=actor, recorded_at=at or core._now())
    return core._store.replay(operation_id, signature, act, at=core._now())


def record(core, owner, *, work, archived, operation_id, expected, runs):
    """Private trusted composition entry, never a session-supplied proof.

    `expected` pins the exact Authority cut at which manager evidence was read.
    No other store is opened or called inside the Authority write transaction.
    """
    def guard(current, previous):
        work_id = current['work_id']
        selection = run_selection.read(core, work_id)
        if expected != dict(work=current, selection=selection, archive=previous[-1] if previous else None):
            raise Refusal('Job changed during archive/restore; inspect ' + step('view', job=work_id) + ' and retry with a new operation id')
        if archived:
            require_closed(current)
            unfinished = pending(core, selection)
            if unfinished:
                raise Refusal('Run ' + unfinished[-1]['job_id'] + ' is pending; withdraw it with ' + step('withdraw_replacement', job=work_id, run=unfinished[-1]['job_id']))
            required = {row['job_id'] for row in selection['history'] if row['disposition'] != 'replacement-withdrawn'}
            if required - set(runs):
                raise Refusal('Run evidence is missing; inspect ' + step('view', job=work_id) + '; the serving scheduler must reconcile it ('
                              + step('status') + ' shows it)')
        return runs
    return _journal(core, owner, work=work, archived=archived, operation_id=operation_id, guard=guard)


def loaded(core, owner, *, work_id, archived_at, operation_id):
    """08Y (owner ruling 2026-12-21): a Job that a Job load records, inside the load's own transaction, archived
    as the source instance had it, at the source's archive time `archived_at` (a durable instant). The Job was recorded
    by that same load, so it has no Run. 093 (owner 2026-12-22, "we want to carry over archive"): open or closed alike,
    as the source archived it (an open Job with a terminal Run outcome is archivable there)."""
    check_timestamp(archived_at, what='a loaded archive time')
    return _journal(core, owner, work=work_id, archived=True, operation_id=operation_id,
                    guard=lambda current, previous: (), at=archived_at)
