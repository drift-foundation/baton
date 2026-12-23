"""Validate retained failed bytes for an explicit owner continuation.

Distinct typed receipts preserve implementation-only and adopted review input.
Checkpoint publication remains with review_cycles; this owner grants no verdict.
"""
import json
import os
import shlex
from functools import wraps
from uuid import NAMESPACE_URL, uuid5

from ..contracts import ContractRefusal, digest, digest_of_bytes
from ..contracts.errors import refuse
from ..records import read_rows
from . import attempts, intake, review_cycles, answered_recovery, model_attribution
from .store import manager_signature

KIND = 'review-line.implementation-input/1'
REVIEW_KIND = 'review-line.manual-review-input/1'


# 01L S6a: the installed spellings. `job cancel` and `job cancel-status` take
# the Job J and the exact Run as `--run R`; S6c: `job replace-run J` takes
# the Run it replaces as `--expect-run R`. This package cannot import `tools.cli_renames`, so the words are fixed
# here and tests/tools/test_owner_phase_start.py proves they are what that
# table derives from the old spellings (a later rename fails that test).
STACK = 'baton-v12-stack'
CANCEL = ('job', 'cancel')
CANCEL_STATUS = ('job', 'cancel-status')
REPLACE = ('job', 'replace-run')
CANCEL_REASON = 'Abandon blocked implementation recovery'
REPLACE_REASON = 'Replace blocked implementation recovery'


def _recovery_commands(record, instance):
    """(cancel, cancel-status, replace) argv for this binding, without the stack word."""
    work, run = record['work_id'], record['job_id']
    request = str(uuid5(NAMESPACE_URL, 'baton:failed-input-replacement:' + run))
    # `--run R`: J alone is J's CURRENT Run, which after a replacement or
    # beside an open host Run is not the Run this record names.
    return ([*CANCEL, work, '--run', run, '--instance', instance, '--reason', CANCEL_REASON],
            [*CANCEL_STATUS, work, '--run', run, '--instance', instance],
            [*REPLACE, work, '--instance', instance, '--expect-run', run,
             '--request-id', request, '--reason', REPLACE_REASON])


def next_action(record, *, instance=None):
    """Name the retained Run, never a guessed successor or a new Start.

    The custody store has no installed-instance selector. Installed callers
    supply it; library diagnostics explicitly leave that one deployment operand
    to the caller. All Run, Work and request operands come from this binding.
    """
    placeholder = '<instance>'
    cancel, status, replace = (shlex.join([STACK, *one]).replace(shlex.quote(placeholder), placeholder)
                               for one in _recovery_commands(record, placeholder if instance is None else str(instance)))
    return (f"; if Run {record['job_id']} of Job {record['work_id']} is not already cancelled, end it with `{cancel}`; "
            f"the serving manager must finish shutdown (check `{status}`), then request a fresh Run with `{replace}`. "
            "Cancellation preserves retained evidence; it does not accept the failed candidate")


class RecoveryRefusal(ContractRefusal):
    """A refusal whose installed caller can supply its deployment selector."""
    def __init__(self, category, code, reason, record, *, instance=None):
        super().__init__(category, code, reason + next_action(record, instance=instance))
        self.reason = reason
        self.record = record

    def at_instance(self, instance):
        # `instance` is the installed selector path, the same declared operand
        # `next_action` takes (tests/manager/test_dependencies.py OPERANDS).
        return RecoveryRefusal(self.category, self.code, self.reason, self.record, instance=instance)


def _actionable_prepare(function):
    @wraps(function)
    def wrapped(store, *, selection, **kwargs):
        try:
            return function(store, selection=selection, **kwargs)
        except ContractRefusal as error:
            raise RecoveryRefusal(error.category, error.code, error.message, selection) from error
    return wrapped


def of_operation(store, operation, *, selection):
    row = store.operation_record(KIND + ':' + operation)
    if row is None:
        return None
    if row['kind'] != KIND or row['state'] != 'committed':
        raise RecoveryRefusal('refused', 'precondition', 'implementation input has no committed custody binding for Start ' + operation, selection)
    return store.replay(row['operation_id'], row['signature'], kind=KIND)[1]


def current(store, line):
    rows = read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', KIND), ('state', 'committed')), order=('-rowid',))
    for row in rows:
        record = json.loads(row['result'])
        if record['line_id'] == line['line_id']:
            return record if record['checkpoint_id'] == line['current_checkpoint_id'] else None
    return None


def writer_input(store, line, attempt_id):
    record = current(store, line)
    if record is not None and record['attempt_id'] != attempt_id:
        raise RecoveryRefusal('refused', 'precondition', f"recovered implementation input belongs to another successor: attempt {record['attempt_id']} on Run {record['job_id']}; requested attempt {attempt_id} cannot consume it", record)
    return record


def protocol_residue(store, adapter, original, manifest):
    """Only exact, sealed protocol outputs may accompany Git input bytes.

    These are the worker contract's reserved outputs, not arbitrary ignore
    patterns. Extra files, symlinks and edited protocol bytes refuse.
    """
    from . import sealing, workspaces
    envelope, measured = sealing._completion_envelope(adapter.assignment_roots, adapter.declared_outputs,
        attempts._fixed_assignment(attempts._require_attempt(store, original)), 'unable')
    if envelope is None or measured != manifest['completion_manifest_digest']:
        refuse('failed input completion envelope changed')
    root = adapter.assignment_roots['workspace']
    residue = {sealing.COMPLETION_MANIFEST: digest_of_bytes(sealing._read_without_following(os.path.join(root, sealing.COMPLETION_MANIFEST)))}
    for output in envelope['outputs']:
        if output['status'] != 'present':
            continue
        place = os.path.join(root, output['path'])
        if os.path.realpath(place) != place or workspaces.directory_manifest(place) != output['content_manifest']:
            refuse('failed input protocol output differs from sealed evidence')
        for entry in output['content_manifest']['entries']:
            relative = output['path'] + '/' + entry['path']
            residue[relative] = digest_of_bytes(sealing._read_without_following(os.path.join(root, relative)))
    return residue


@_actionable_prepare
def prepare(store, *, selection, failure, authorization, profile, adapter, retention_policy_digest, stage_class):
    """Prepare the Start-pinned failed producer's input for its successor.

    084C3: `stage_class` is the selected stage's FROZEN KIND (`produce` or `review`), which the Job owner reads from
    the Job's records; the stage is classified by it, never by its key's word, and any other value refuses."""
    original = failure['attempt_id']
    from ..job_manager import stage_roles
    stage = {"kind": stage_class}
    review = stage_roles.is_review(stage) and (selection.get('candidate') or {}).get('correction', False) is None
    prior = selection.get('producer') if review else selection['prior'][selection['stage_id']]
    if (not stage_roles.is_producer(stage) and not review) or prior is None or original != prior['attempt_id']:
        refuse('failed input is not the Start pinned producer')
    fixed = attempts.assignment_of(store, original)
    if (failure['authority_uuid'], failure['work_id'], failure['generation']) != (selection['actor']['authority_uuid'], selection['work_id'], fixed['generation']):
        refuse('failed input belongs to another Authority, Work or generation')
    writer = review_cycles.writer_for_attempt(store, attempt_id=original, generation=fixed['generation'])
    if writer is None or writer['state'] != 'revoked':
        refuse('failed input requires the original released writer')
    line = review_cycles.line_of(store, writer['line_id'])
    review_cycles._validate_line_object(line)
    if writer['based_checkpoint_id'] != line['current_checkpoint_id']:
        refuse('failed producer is based on another historical checkpoint')
    latest = store._connection.execute('SELECT writer_id FROM line_writers WHERE line_id=? ORDER BY rowid DESC LIMIT 1', (line['line_id'],)).fetchone()
    if latest is None or latest['writer_id'] != writer['writer_id']:
        refuse('a later writer superseded the failed producer')
    if store._connection.execute("SELECT 1 FROM review_attachments WHERE line_id=? AND state='active'", (line['line_id'],)).fetchone():
        refuse('failed input cannot replace an active review')
    # The state the failed producer's release returned the line to (`review_cycles.released_state`), which for the
    # next producer's writer is the checkpoint it followed (084C3).
    if line['state'] != review_cycles.released_state(store, writer['writer_id'], line['current_checkpoint_id']):
        refuse('failed input line is not available for the failed producer')
    settlement = review_cycles._recovery_exclusion(store, original, retention_policy_digest, 'implementation input')
    token = answered_recovery.unable_workspace_token(store, original)
    if not token['returned'] or token['activating']:
        refuse('failed producer launch and token are not settled')
    observed, _, _ = attempts._observed(adapter, token['container'])
    helpers, unknown = intake._surviving_writers(adapter, store, original)
    if observed != 'absent' or helpers or unknown:
        refuse('failed producer runtime or custody writers remain uncertain')
    adapter.prove_no_writable_mount(os.path.dirname(line['line_path']))
    attribution = model_attribution.assess(store, original)
    if model_attribution.held(attribution) is not None:
        refuse('failed producer attribution is held')
    checkpoint = None if line['current_checkpoint_id'] is None else review_cycles.checkpoint_of(store, line['current_checkpoint_id'])
    if checkpoint is not None:
        profile.validate(line['line_path'], checkpoint['evidence'])
    candidate = failure['candidate']
    selected = selection['candidate']
    if selected is not None and selected['base'] != line['declared_base']:
        refuse('Start candidate differs from the sealed failed input')
    if selected is not None and selected['attempt_id'] != original:
        refuse('Start candidate belongs to another producer')
    from . import frozen_output_of, load_manifest
    frozen = frozen_output_of(store, original)
    manifest = load_manifest(store, frozen['manifest_digest'], 'resultManifest')
    receipt = intake.intake_receipt_of(store, original)
    retained = intake.retentions_of(store, original)
    if receipt is None or receipt['custody'] != 'accepted' or receipt['manifest_digest'] != failure['manifest_digest']:
        refuse('failed input has no exact accepted custody receipt')
    if {a['artifact_id'] for a in receipt['artifacts']} != {r['artifact_id'] for r in retained if r['disposition'] == 'retain'}:
        refuse('failed input artifacts are not all retained')
    # The established proposal consumer measures sealed transport and verifies
    # its exact correspondence, including all objects in an isolated repository.
    from ..job_manager.review_driver import _unable_proposal_head
    entry = checkpoint['evidence']['head'] if checkpoint else line['declared_base']
    # 06R (FILE-6): the failed input is Baton's commit of that turn's files.
    head = _unable_proposal_head(store, adapter, profile, original, manifest, receipt['artifacts'], line, entry)
    if selected is not None and selected['head'] != head:
        refuse('Start candidate differs from the sealed failed input')
    scope = authorization['scope_paths']
    if scope is not None:
        profile.validate_recovery_scope(line['line_path'], entry=entry, head=head, scope=scope)
    residue = protocol_residue(store, adapter, original, manifest)
    kind = REVIEW_KIND if review else KIND
    operation = kind + ':' + selection['operation_id']
    operands = dict(selection=selection, failure=failure, authority_context=authorization)
    signature = manager_signature(kind, operands)
    found, old = store.replay(operation, signature, kind=kind)
    if found:
        if old['protocol_residue'] != residue:
            refuse('failed input protocol residue changed')
        profile.validate_recovery_input(line['line_path'], old['evidence'], residue=residue)
        return old
    evidence = profile.retain_recovery_input(line['line_path'], identity=digest(operation)[7:], base=line['declared_base'], head=head, residue=residue)
    record = dict(schema=kind, operation_id=selection['operation_id'], job_id=selection['job_id'], work_id=selection['work_id'],
        authority_uuid=failure['authority_uuid'], stage_id=selection['stage_id'], line_id=line['line_id'],
        resource=list(review_cycles._line_object(line)), attempt_id=selection['attempt_id'], producer=writer,
        checkpoint_id=line['current_checkpoint_id'], historical_checkpoint=checkpoint, evidence=evidence,
        failure=failure, authority_context=authorization, attribution=attribution, settlement=settlement, protocol_residue=residue,
        receipt=receipt, reason='owner-adopted-for-independent-review' if review else 'resume-verification-failed-producer', eligibility='manual-review-input' if review else 'implementation-only')
    proved = review_cycles._proved_line_object(store, line)

    def commit(connection):
        if review_cycles.line_of(store, line['line_id']) != line or review_cycles.writer_of(store, writer['writer_id']) != writer:
            refuse('failed input custody changed during measurement')
        if review_cycles._line_object(line) != proved:
            refuse('failed input line object changed')
        latest = connection.execute('SELECT writer_id FROM line_writers WHERE line_id=? ORDER BY rowid DESC LIMIT 1', (line['line_id'],)).fetchone()
        if latest['writer_id'] != writer['writer_id'] or connection.execute("SELECT 1 FROM review_attachments WHERE line_id=? AND state='active'", (line['line_id'],)).fetchone():
            refuse('failed input acquired a competing consumer')
        if review_cycles._recovery_exclusion(store, original, retention_policy_digest, 'implementation input') != settlement:
            refuse('failed input settlement changed')
        connection.execute('DELETE FROM integration_eligibility WHERE line_id=?', (line['line_id'],))
        return record
    return store.transact(operation, kind, signature, commit)
