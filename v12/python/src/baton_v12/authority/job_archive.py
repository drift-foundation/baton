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
from .identity import signature_of, check_opaque_id
from . import run_selection

SCHEMA = 'baton.v12.job-archive/1'
KIND = 'job-archive'
# Release 31 review: every command a refusal names is an installed spelling
# with its exact operands; tests/tools/test_terminal_job_archive.py parses
# each entry through the router. (The archive itself is `manager
# archive-work` until 01L S7 exposes a Job spelling.)
STEPS = dict(
    archive='baton-v12-stack manager archive-work --instance INSTANCE --job {job} --operation NEW_UUID',
    view='baton-v12-stack job status {job} --instance INSTANCE',
    status='baton-v12-stack status --instance INSTANCE',
    close='baton-v12-stack job close {job} --instance INSTANCE --participant OWNER --operation-id NEW_UUID --outcome OUTCOME --rationale TEXT',
    withdraw_replacement='baton-v12-stack manager withdraw-replacement --instance INSTANCE --job {job} --expect-run {run} --reason REASON',
)


def step(name, **operands):
    """One named command, quoted for a refusal."""
    return '`' + STEPS[name].format(**operands) + '`'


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


def record(core, owner, *, work, archived, operation_id, expected, runs):
    """Private trusted composition entry, never a session-supplied proof.

    `expected` pins the exact Authority cut at which manager evidence was read.
    No other store is opened or called inside the Authority write transaction.
    """
    work_id, actor, signature = intent(core, owner, work, archived, operation_id)
    def act():
        current = core.project_work(work_id)
        selection = run_selection.read(core, work_id)
        previous = history(core, work_id)
        if expected != dict(work=current, selection=selection, archive=previous[-1] if previous else None):
            raise Refusal('Job changed during archive/restore; inspect ' + step('view', job=work_id) + ' and retry with a new operation id')
        if archived:
            if current['status'] != 'closed':
                raise Refusal('Job is open; close it with ' + step('close', job=work_id) + ' before ' + step('archive', job=work_id))
            unfinished = pending(core, selection)
            if unfinished:
                raise Refusal('Run ' + unfinished[-1]['job_id'] + ' is pending; withdraw it with ' + step('withdraw_replacement', job=work_id, run=unfinished[-1]['job_id']))
            required = {row['job_id'] for row in selection['history'] if row['disposition'] != 'replacement-withdrawn'}
            if required - set(runs):
                raise Refusal('Run evidence is missing; inspect ' + step('view', job=work_id) + '; the serving scheduler must reconcile it ('
                              + step('status') + ' shows it)')
        return dict(schema=SCHEMA, authority_uuid=core.authority_uuid, work_id=work_id,
                    display_id=display_of(core, work_id), archived=archived, operation_id=operation_id,
                    authority_revision=len(previous) + 1, runs=sorted(runs), recorded_by=actor, recorded_at=core._now())
    return core._store.replay(operation_id, signature, act, at=core._now())
