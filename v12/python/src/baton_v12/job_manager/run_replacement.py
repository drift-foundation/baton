"""Explicit owner replacement acceptance. No submission, allocation or dispatch.

Three independently replayable cuts: reserve inert inputs, elect at Authority,
then bind the exact election to the reservation. A stranded/losing reservation
keeps both names forever; only S3 may consume a bound selection after its barrier.
"""
import json
import os
import re
import subprocess

from ..contracts import ContractRefusal, digest
from ..records import read_rows
from ..worker_manager import boundaries
from ..authority import run_selection
from ..authority.catalog import _owner, _uuid
from . import creation, manual, templates
from .store import job_signature

RESERVE = 'run-replacement.reserved'
BIND = 'run-replacement.bound'


def _refuse(message):
    raise ContractRefusal('refused', 'precondition', message)


def receipt(store, operation_id, kind):
    row = store.operation_record(kind + ':' + operation_id)
    if row is None:
        return None
    if row['kind'] != kind or row['state'] != 'committed':
        _refuse('replacement journal is not committed')
    return json.loads(row['result'])


def reservations(connection):
    return [json.loads(row[0]) for row in read_rows(connection, "operations", columns=("result",), equal=(("kind", RESERVE), ("state", "committed")), order=("rowid",))]


def fence_in(connection, job_id):
    """An inert reservation closes new predecessor effects, not settlement.

    This reads the same journal as completion and integration commits. A
    reservation is not dispatch permission, even if election never succeeds.
    """
    from .publication_recovery import prior_job_in
    fences = {one['predecessor']: one for one in reversed(reservations(connection))}
    if not fences:
        return None
    seen = set()
    while job_id is not None:
        if job_id in seen:
            _refuse('cyclic linked publication lineage')
        seen.add(job_id)
        if job_id in fences:
            return fences[job_id]
        # REC-9 is a linked Run: its new review/admission effects are fenced
        # with the producer, while its already-admitted ending stays available.
        job_id = prior_job_in(connection, job_id)
    return None


def require_unfenced(connection, job_id):
    fence = fence_in(connection, job_id)
    if fence is not None:
        _refuse('Run is fenced by replacement reservation ' + fence['operation_id'])


def final_disposition_in(connection, job_id):
    kinds = ('owner.mark-done', 'job.integration-recorded', 'job.integration-declined', 'owner.close-job')
    for row in connection.execute("SELECT kind,result FROM operations WHERE state='committed' ORDER BY rowid"):
        if row['kind'] not in kinds:
            continue
        value = json.loads(row['result'])
        if value.get('job_id') == job_id and (row['kind'] != 'owner.mark-done' or value.get('outcome') == 'success'):
            return value
    return None


def _commit(value, label):
    if type(value) is not str or re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', value) is None:
        _refuse(label + ' requires an exact Git object ID')
    return value


def _verify_source(source):
    # A source selection names a local exact commit, never a ref, replacement
    # object, ambient repository override or an implicit network fetch. These
    # reads happen before reservation and outside either owner's transaction.
    environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    environment.update(GIT_OPTIONAL_LOCKS='0', GIT_NO_REPLACE_OBJECTS='1', GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='')
    try:
        root = subprocess.run(['git', '-C', source['source'], 'rev-parse', '--show-prefix'],
                              env=environment, capture_output=True, text=True, timeout=30)
        if root.returncode != 0 or root.stdout.strip():
            _refuse('registered replacement source is not a Git repository root')
        result = subprocess.run(['git', '-C', source['source'], 'cat-file', '--batch-check=%(objectname) %(objecttype)'],
                                input=source['revision'] + '\n', env=environment, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ContractRefusal('refused', 'precondition', 'cannot verify exact replacement source') from exc
    if result.returncode != 0 or result.stdout.strip() != source['revision'] + ' commit':
        _refuse('replacement source commit is unavailable in the registered source')


def _original(store, prior):
    # Replacement contracts remain distinct from historical recovery receipts.
    for reserved in reservations(store._connection):
        if reserved['job_id'] == prior:
            if receipt(store, reserved['operation_id'], BIND) is None:
                _refuse('predecessor replacement has no binding')
            return reserved['resolution'], reserved['original_review_base']
    root = creation._creation_behind(store, prior)
    if root is None:
        _refuse('predecessor has no retained objective and acceptance contract')
    resolution = creation.resolution_of(store, root['job_id'])
    source = creation.project_source_of(store, root['job_id'])
    if resolution is None or source is None:
        _refuse('predecessor lacks a frozen contract or original review base')
    return resolution, source['revision']


def replace_run(store, authority, owner, *, operation_id, instance_id, work_id, expect_run,
                expect_revision, reason, resolution, source, retained=None):
    """Accept a resolved successor while Scheduler is stopped or draining.

    `resolution` is the existing template owner's complete frozen contract;
    `source` is the exact project/source/revision selected by the trusted host.
    Retained provenance (head, tree, producing attempt) is input attribution,
    not custody, writer exclusion, approval or permission to materialize it.
    """
    core = authority._core
    actor = _owner(core, owner)
    if store.authority_uuid != authority.authority_uuid:
        _refuse('Run store belongs to another Authority')
    _uuid(operation_id)
    boundaries.text(instance_id, 'replacement instance identity')
    _uuid(expect_run)
    boundaries.text(reason, 'replacement reason')
    if not reason.strip():
        _refuse('replacement requires a nonblank reason')
    if type(expect_revision) is not int or expect_revision < 1:
        _refuse('replacement requires a positive expected selection revision')
    resolution = templates.owned_resolution(resolution)
    document = resolution['submission']
    job_id = _uuid(resolution['task']['job_id'])
    if resolution['task']['work_id'] != work_id or job_id == expect_run:
        _refuse('replacement requires a fresh Run on the same Job')
    source = boundaries.document(source, 'replacement source', required=('project_uuid', 'source', 'revision'))
    _uuid(source['project_uuid'])
    boundaries.text(source['source'], 'registered source')
    _commit(source['revision'], 'source revision')
    if retained is not None:
        retained = boundaries.document(retained, 'retained input provenance', required=('head', 'tree', 'producing_attempt'))
        _commit(retained['head'], 'retained head')
        _commit(retained['tree'], 'retained tree')
        boundaries.identity(retained['producing_attempt'], 'producing attempt')
    operands = dict(operation_id=operation_id, instance_id=instance_id, authority_uuid=store.authority_uuid, actor=actor,
                    work_id=work_id, predecessor=expect_run, expect_revision=expect_revision,
                    job_id=job_id, submission_id=document['submission_id'], reason=reason,
                    resolution=resolution, source=source, retained=retained)
    signature = job_signature(RESERVE, operands)
    found, reserved = store.replay(RESERVE + ':' + operation_id, signature, kind=RESERVE)
    if not found:
        # Authenticate and check the current Job before reserving any identity.
        run_selection.validate(core, owner, operands)
        templates.submission_for_admission(resolution)
        _verify_source(source)
        original, base = _original(store, expect_run)
        if (original['task']['statement'] != resolution['task']['statement']
                or any(original[key] != resolution[key] for key in ('acceptance', 'scope'))):
            _refuse('changed objective, acceptance or scope requires a successor Job')
        _commit(base, 'original review base')
        if retained is not None and source['revision'] != base:
            _refuse('retained input on a newer base requires the explicit carry operation')
        def reserve(connection):
            if final_disposition_in(connection, expect_run) is not None:
                _refuse('predecessor has a final owner disposition; replacement is refused')
            manual.refuse_reserved(connection, job_id, document['submission_id'])
            manual._require_available(connection, job_id, document['submission_id'])
            for row in connection.execute("SELECT result FROM operations WHERE kind='admission.document-reserved' AND state='committed'"):
                held = json.loads(row[0])
                if job_id in held['job_ids'] or held['submission_id'] == document['submission_id']:
                    _refuse('identity is reserved by a document acceptance request')
            if connection.execute('SELECT 1 FROM creation_requests WHERE job_id=?', (job_id,)).fetchone():
                _refuse('identity belongs to a creation request')
            return dict(operands, original_review_base=base, request_digest=digest(operands), at=store._now())
        reserved = store.transact(RESERVE + ':' + operation_id, RESERVE, signature, reserve)
    # No Run-store transaction spans the Authority call. Exact replay must be
    # attempted even if the Job has since closed or the selection has advanced.
    selection = run_selection.replace(core, owner, reserved)
    def bind(connection):
        current = receipt(store, operation_id, RESERVE)
        if fence_in(connection, expect_run) is None:
            _refuse('replacement reservation fence is missing')
        if current != reserved or selection['reservation_digest'] != digest(reserved):
            _refuse('replacement election differs from its reserved inputs')
        return dict(schema='baton.v12.run-replacement-binding/1', operation_id=operation_id,
                    work_id=work_id, job_id=job_id, predecessor=expect_run,
                    reservation_digest=digest(reserved), selection=selection,
                    original_review_base=reserved['original_review_base'], retained=retained)
    return store.transact(BIND + ':' + operation_id, BIND,
                          job_signature(BIND, dict(reservation=reserved, selection=selection)), bind)
