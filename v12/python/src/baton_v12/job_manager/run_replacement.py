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
from ..contracts.errors import refuse as _refuse
from ..records import read_rows
from ..worker_manager import boundaries
from ..authority import run_selection
from ..authority.catalog import _owner, _uuid
from . import creation, job_words, manual, templates
from .job_archive import step
from .store import job_signature

RESERVE = 'run-replacement.reserved'
BIND = 'run-replacement.bound'
# 03F: an owner's withdrawal of an unadmitted replacement, and the serving
# manager's durable record of a refused replacement admission.
WITHDRAWN = 'run-replacement.withdrawn'
REFUSED = 'run-replacement.admission-refused'
WITHDRAWN_COMPLETE = 'run-replacement.withdrawal-completed'
HEAL_REFUSED = 'run-replacement.withdrawal-refused'
ADMITTED = 'run-replacement.admitted'
# 03F2: the predecessor's final disposition once its replacement is admitted.
SUPERSEDED = 'run-replacement.superseded'
SUPERSEDE_REFUSED = 'run-replacement.supersede-refused'


def receipt(store, operation_id, kind):
    row = store.operation_record(kind + ':' + operation_id)
    if row is None:
        return None
    if row['kind'] != kind or row['state'] != 'committed':
        _refuse('replacement journal is not committed')
    return json.loads(row['result'])


def acceptance(store, authority, *, work_id, run, display=None):
    """05S round 4 (T1): WHETHER `job replace-run WORK --expect-run RUN` WOULD
    ADMIT A NEW REPLACEMENT, AS FAR AS WAITING CANNOT CHANGE IT. The command's
    own standing checks, in one place: the command refuses on them
    (`tools.replace_run.replace`), and whoever prints that command as an exit
    asks exactly this first and prints it only when nothing here refuses.

    - THE SELECTION: `run` is the Job's current Run. A Run that is not is asked
      nothing else -- the rest is about the Run a successor would replace.
    - THE INTEGRATION RULE (`scheduler.integration_holds`, the replacement
      barrier's own): no integration of the Run's lineage was attempted. The
      command is handed no account to read an integration's disposition from,
      so its barrier holds on every such attempt, however the Run ended.
    - ITS FROZEN PROJECT SOURCE AND ITS FROZEN RESOLUTION exist: what the
      successor is made from.

    NOT HERE, because it passes: whether the Run has ENDED (a phase still
    worked, a cancellation not complete, an allocation or a runtime not yet
    settled). The command answers that itself with what to follow (a cancellation
    whose cleanup is outstanding: THE ONE GUARD, `cancellation.require_cleaned`;
    the rest: `tools.replace_run.live_reason`); it is what the printed cancel is for.

    {"selection": that refusal or None, "refusals": every refusal as the
    command says it (selection first; [] accepts), "runs", "source",
    "resolution"}. NOTHING IS REMEMBERED: each answer is this reading's, and a
    read that fails raises -- which is no answer, never a refusal."""
    from . import scheduler, submission
    runs = authority.job_runs(work_id)
    if runs['selected_job_id'] != run:
        from .. import command_line
        selection = (command_line.operand('--expect-run', run) + ' is not the current Run of Job ' + (display or work_id)
                     + ' (current: ' + str(runs['selected_job_id']) + ')')
        return dict(selection=selection, refusals=[selection], runs=runs, source=None, resolution=None)
    refusals = ['Run ' + run + ' is not replaced by `job replace-run`: ' + kind + ' (' + attempt + '), because an integration of it was '
                'attempted and that command reads no integration\'s disposition'
                for job_id in sorted(scheduler.replacement_lineage(store, run)) for stage in submission.stages_of(store, job_id)
                for kind, attempt in scheduler.integration_holds(store, stage)]
    source = creation.project_source_of(store, run)
    if source is None:
        refusals.append('Run ' + run + ' has no frozen project source')
    resolution = creation.resolution_of(store, run)
    if resolution is None:
        refusals.append('Run ' + run + ' has no frozen resolution to replace')
    return dict(selection=None, refusals=refusals, runs=runs, source=source, resolution=resolution)


def reservations(connection):
    return [json.loads(row[0]) for row in read_rows(connection, "operations", columns=("result",), equal=(("kind", RESERVE), ("state", "committed")), order=("rowid",))]


def withdrawn_in(connection, operation_id):
    """03F: the owner's committed withdrawal of this reservation, or None."""
    row = read_rows(connection, "operations", columns=("result",), equal=(("operation_id", WITHDRAWN + ':' + operation_id), ("state", "committed"))).fetchone()
    return None if row is None else json.loads(row[0])


def fence_in(connection, job_id):
    """An inert reservation closes new predecessor effects, not settlement.

    This reads the same journal as completion and integration commits. A
    reservation is not dispatch permission, even if election never succeeds.
    """
    from .publication_recovery import prior_job_in
    # 03F: a withdrawn reservation no longer fences its predecessor.
    fences = {one['predecessor']: one for one in reversed(reservations(connection))
              if withdrawn_in(connection, one['operation_id']) is None}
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


def admitted_in(connection, operation_id):
    row = read_rows(connection, "operations", columns=("state",), equal=(("operation_id", ADMITTED + ':' + operation_id),)).fetchone()
    return row is not None and row[0] == 'committed'


def pending(connection, job_id):
    """09T: THE ONE PREDICATE of a replacement in progress for Run `job_id`: the reservation fencing it (`fence_in`:
    reserved, not withdrawn) with `admitted` (whether its replacement Run is admitted), or None. Integration refuses
    on it (`require_unfenced`) and status holds an accepted Run's DECISION on it (`projection._mail_facts`)."""
    fence = fence_in(connection, job_id)
    return None if fence is None else dict(fence, admitted=admitted_in(connection, fence['operation_id']))


def require_unfenced(connection, job_id):
    fence = pending(connection, job_id)
    if fence is not None:
        if fence['admitted']:
            # 03F2: the serving manager records the predecessor superseded on
            # its next pass; close-job then returns that receipt.
            _refuse('Run is fenced by replacement reservation ' + fence['operation_id'] + ': replacement Run ' + fence['job_id']
                    + ' is admitted and the scheduler records Run ' + fence['predecessor']
                    + ' as superseded on its next pass; ' + step('status') + ' shows it')
        _refuse('Run is fenced by replacement reservation ' + fence['operation_id'] + ' (replacement Run ' + fence['job_id']
                + ', not yet admitted); to abandon that replacement run ' + _command(fence['work_id'], fence['job_id']))


def superseded_in(connection, job_id):
    """03F2: the committed superseded disposition of Run `job_id`, or None."""
    for row in read_rows(connection, "operations", columns=("result",), equal=(("kind", SUPERSEDED), ("state", "committed")), order=("rowid",)):
        value = json.loads(row[0])
        if value['job_id'] == job_id:
            return value
    return None


def superseded_summary(requested, incarnation, at):
    return ('replaced by ' + str(requested.get('participant')) + '; superseded recorded by manager '
            + str(incarnation) + ' at ' + str(at))


def supersede(store, reserved, control):
    """03F2: record the predecessor of an ADMITTED replacement as superseded.

    The final disposition of the replaced Run: it names its successor and the
    owner who replaced it; it leaves the default view (03L) and is never archived on its own. Replay-safe;
    refused (and nothing written) unless the replacement is admitted, or (07W, THE ONE GUARD,
    `cancellation.require_cleaned`) while a cancelled predecessor's cleanup is outstanding.
    """
    from . import cancellation
    cancellation.require_cleaned(store, reserved['predecessor'], control)
    operation = reserved['operation_id']
    operands = dict(operation_id=operation, job_id=reserved['predecessor'], superseded_by=reserved['job_id'], work_id=reserved['work_id'])
    def act(connection):
        if not admitted_in(connection, operation):
            _refuse('replacement Run ' + reserved['job_id'] + ' is not admitted; its predecessor is not superseded')
        # Attribution: the owner REQUESTED the replacement; the serving
        # manager, not the owner, records this disposition.
        at = store._now()
        requested = dict(reserved['actor'], request_id=operation)
        return dict(operands, schema='baton.v12.run-superseded/1', requested_by=requested,
                    recorded_by=dict(manager_incarnation=store.incarnation), recorded_at=at,
                    summary=superseded_summary(requested, store.incarnation, at))
    return store.transact(SUPERSEDED + ':' + operation, SUPERSEDED, job_signature(SUPERSEDED, operands), act)


def supersede_admitted(store, control):
    """03F2: every admitted, not yet superseded replacement supersedes its predecessor.

    Called by every serving tick, so instances whose replacements were
    admitted before this existed heal with no owner action. CONTAINED per
    item: a refusal is recorded once per incarnation and the rest proceed.
    """
    from ..authority import Refusal
    from . import cancellation
    done = []
    for reserved in reservations(store._connection):
        operation = reserved['operation_id']
        if (store.operation_record(SUPERSEDED + ':' + operation) is not None or not admitted_in(store._connection, operation)
                or refused_this_incarnation(store, operation, SUPERSEDE_REFUSED)):
            continue
        if cancellation.cleanup_outstanding(store, reserved['predecessor'], control) is not None:
            # 07W: level-triggered, nothing recorded -- the first pass after the cleanup is done supersedes it
            # (status names the leftover and its `run settle-attempt`); `supersede` itself still refuses.
            continue
        try:
            done.append(supersede(store, reserved, control))
        except (ContractRefusal, Refusal) as refusal:
            record_refusal(store, reserved, refusal, SUPERSEDE_REFUSED)
    return done


def final_disposition_in(connection, job_id):
    kinds = ('owner.mark-done', 'job.integration-recorded', 'job.integration-declined', 'owner.close-job')
    for row in read_rows(connection, "operations", columns=("kind", "result"), equal=(("state", "committed"),), order=("rowid",)):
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
    from .. import host_git
    environment = host_git.environment(GIT_OPTIONAL_LOCKS='0', GIT_NO_REPLACE_OBJECTS='1', GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='')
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
            _refuse('changed objective, acceptance or scope requires a successor Job: ' + job_words.SUCCESSOR)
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


def refusals(store, operation_id, kind=REFUSED):
    """03F: every recorded refusal (admission, or withdrawal completion) of one replacement, oldest first."""
    return [json.loads(row[0]) for row in read_rows(store._connection, "operations", columns=("result",), equal=(("kind", kind), ("state", "committed")), order=("rowid",))
            if json.loads(row[0])['operation_id'] == operation_id]


def record_refusal(store, binding, refusal, kind=REFUSED):
    """03F: durably record one refused admission of `binding` for this incarnation.

    One record per binding per serving incarnation: the serving manager skips a
    binding already refused under its own incarnation, so a refusal is retried
    only after a restart (for example after deploying a fix) or never, once the
    owner withdraws the replacement. Nothing else is written.
    """
    value = dict(schema='baton.v12.run-replacement-refusal/1', operation_id=binding['operation_id'],
                 work_id=binding['work_id'], job_id=binding['job_id'], predecessor=binding['predecessor'],
                 category=getattr(refusal, 'category', 'refused'), code=getattr(refusal, 'code', 'precondition'),
                 message=getattr(refusal, 'message', str(refusal)), incarnation=store.incarnation, at=store._now())
    operation = kind + ':' + binding['operation_id'] + ':' + digest(store.incarnation)[7:23]
    operands = dict(operation_id=binding['operation_id'], incarnation=store.incarnation)
    return store.transact(operation, kind, job_signature(kind, operands), lambda connection: value)


def refused_this_incarnation(store, operation_id, kind=REFUSED):
    return any(one['incarnation'] == store.incarnation for one in refusals(store, operation_id, kind))


def reported(store, job_id):
    """03F: the replacement of Run `job_id` as status reports it, or None.

    Names the successor Run, its state (pending, refused, admitted, withdrawn)
    and, for a refused or pending one, the owner's next action.
    """
    from . import scheduler
    held = [one for one in reservations(store._connection) if one['predecessor'] == job_id]
    if not held:
        return None
    reserved = held[-1]
    operation = reserved['operation_id']
    withdrawn = withdrawn_in(store._connection, operation)
    found = dict(operation_id=operation, run_id=reserved['job_id'], predecessor=job_id)
    if withdrawn is not None:
        if store.operation_record(WITHDRAWN_COMPLETE + ':' + operation) is None:
            # The Authority half has not been recorded yet: close/replace would
            # still refuse, so they are not offered.
            healing = refusals(store, operation, HEAL_REFUSED)
            if healing:
                found = dict(found, refusal=dict(message=healing[-1]['message'], category=healing[-1]['category'],
                                                 code=healing[-1]['code'], at=healing[-1]['at'], incarnation=healing[-1]['incarnation']))
            return dict(found, state='withdrawing', reason=withdrawn['reason'], withdrawn_at=withdrawn['at'],
                        next_action=('the serving manager completes this withdrawal on its next pass; or rerun '
                                     + _command(reserved['work_id'], reserved['job_id'], withdrawn['reason'])))
        return dict(found, state='withdrawn', reason=withdrawn['reason'], withdrawn_at=withdrawn['at'],
                    next_action=('Run ' + job_id + ' is ended and unfenced: close the Job with ' + step('close', job=reserved['work_id'], outcome='<outcome>')
                                 + ' or replace the Run again with ' + step('replace', job=reserved['work_id'], run=job_id)))
    superseded = superseded_in(store._connection, job_id)
    if superseded is not None and superseded['operation_id'] == operation:
        return dict(found, state='superseded', superseded_at=superseded['recorded_at'],
                    next_action='Run ' + job_id + ' is superseded (shown with --archive all); follow Run ' + reserved['job_id'])
    if store.operation_record(scheduler.REPLACEMENT_ACTIVE + ':' + operation) is not None:
        return dict(found, state='active', next_action='follow Run ' + reserved['job_id'])
    admitted = store.operation_record(ADMITTED + ':' + operation)
    if admitted is not None and admitted['state'] == 'committed':
        return dict(found, state='admitted', next_action='the serving manager transfers acting authority to Run ' + reserved['job_id'])
    withdraw = _command(reserved['work_id'], reserved['job_id'])
    refused = refusals(store, operation)
    if refused:
        last = refused[-1]
        return dict(found, state='refused', refusal=dict(message=last['message'], category=last['category'], code=last['code'],
                    at=last['at'], incarnation=last['incarnation']),
                    next_action=('admission is retried once after the next manager restart; to abandon this replacement run '
                                 + withdraw))
    return dict(found, state='pending', next_action='the serving manager admits Run ' + reserved['job_id'] + ' on its next pass; to abandon it run ' + withdraw)


def _command(work_id, run, reason='<reason>'):
    """The `job withdraw-replacement` a refusal names, in backticks (082: the one archive command table)."""
    return step('withdraw_replacement', job=work_id, run=run, reason=reason)


def complete_withdrawal(store, authority, withdrawn, reserved):
    """03F: the Authority half of a withdrawal, then its Run-store completion mark.

    Replay-safe, needs no owner session (the authenticated actor is the one the
    Run-store withdrawal recorded), and called by the owner verb and by every
    serving tick, so a crash between the halves heals itself.
    """
    selection = run_selection.complete_withdrawal(authority._core, actor=withdrawn['actor'], reservation=reserved, reason=withdrawn['reason'])
    store.transact(WITHDRAWN_COMPLETE + ':' + reserved['operation_id'], WITHDRAWN_COMPLETE,
                   job_signature(WITHDRAWN_COMPLETE, dict(operation_id=reserved['operation_id'])), lambda connection: selection)
    return selection


def withdraw(store, authority, owner, *, work_id, run, reason):
    """03F: withdraw an unadmitted replacement reservation (owner verb).

    The Run store's withdrawal commits first and is what admission checks under
    its own lock, so a withdrawal and an admission cannot both win. The
    Authority's pending election is then returned to the predecessor
    (`complete_withdrawal`, which the serving tick also completes after a
    crash). Exact replay returns the same receipt; every refusal names the
    command that resolves it.
    """
    from . import scheduler
    core = authority._core
    actor = _owner(core, owner)
    _uuid(run)
    boundaries.text(reason, 'withdrawal reason')
    if not reason.strip():
        _refuse('withdrawal requires a nonblank reason; rerun ' + _command(work_id, run) + ' with a nonblank reason')
    held = [one for one in reservations(store._connection) if one['job_id'] == run and one['work_id'] == work_id]
    if not held:
        open_ones = [one for one in reservations(store._connection) if one['work_id'] == work_id
                     and withdrawn_in(store._connection, one['operation_id']) is None
                     and store.operation_record(ADMITTED + ':' + one['operation_id']) is None]
        if open_ones:
            _refuse('Run ' + run + ' is not a reserved replacement of this Job; its reserved replacement is Run '
                    + open_ones[-1]['job_id'] + ' (replacement.run_id on predecessor Run ' + open_ones[-1]['predecessor']
                    + ' in `manager status`): run ' + _command(work_id, open_ones[-1]['job_id']))
        _refuse('Run ' + run + ' is not a reserved replacement of this Job and the Job has no unadmitted replacement to withdraw; '
                'the replacement.run_id on the predecessor Run in `manager status` names any replacement, and the current Run is closed with '
                '`job close J` or replaced with `job replace-run J`')
    reserved = held[-1]
    operation = reserved['operation_id']
    prior = withdrawn_in(store._connection, operation)
    if prior is not None:
        # The Run-store half is committed: finish the Authority half with the
        # RECORDED reason and actor, whatever reason this call gives.
        selection = complete_withdrawal(store, authority, prior, reserved)
        note = None if prior['reason'] == reason else ('already withdrawn with the original reason ' + json.dumps(prior['reason']) + '; that reason is kept')
        return dict(prior, selection=selection, **({'note': note} if note else {}))
    operands = dict(operation_id=operation, work_id=work_id, job_id=run, predecessor=reserved['predecessor'], actor=actor, reason=reason)
    def act(connection):
        admitted = read_rows(connection, "operations", columns=("state",), equal=(("operation_id", ADMITTED + ':' + operation),)).fetchone()
        if admitted is not None and admitted[0] == 'committed':
            _refuse('replacement Run ' + run + ' is already admitted, so it can no longer be withdrawn; follow Run ' + run
                    + ' with ' + step('view', job=work_id) + ', or stop it with ' + step('cancel', job=work_id, run=run))
        return dict(operands, schema='baton.v12.run-replacement-withdrawal/1', at=store._now())
    withdrawn = store.transact(WITHDRAWN + ':' + operation, WITHDRAWN, job_signature(WITHDRAWN, operands), act)
    selection = complete_withdrawal(store, authority, withdrawn, reserved)
    return dict(withdrawn, selection=selection)


def inherited_stage_upgrades(connection, pool):
    """03K: an admitted successor's stage inherits its predecessor stage's image upgrade.

    `stage_image_upgrades` is keyed by stage id, and the owner recorded it for
    the predecessor Run's stages. A successor carries the predecessor's frozen
    workload profile verbatim (admission never re-resolves the deployment), so
    without this the successor names a profile no configured worker offers any
    more and every worker disagrees on "the workload profile". EXACT RULE: only
    a committed admission's successor inherits, only the same stage kind, only
    when the successor's stage has no upgrade of its own; chains follow
    admission order. Returns `pool` unchanged when nothing is inherited.
    """
    upgrades = pool.get('stage_image_upgrades') if type(pool) is dict else None
    if not upgrades:
        return pool
    inherited = dict(upgrades)
    for row in read_rows(connection, 'operations', columns=('result',), equal=(('kind', ADMITTED), ('state', 'committed')), order=('rowid',)):
        admitted = json.loads(row[0])
        prefix = admitted['predecessor'] + '/'
        for stage_id, change in list(inherited.items()):
            if stage_id.startswith(prefix):
                kind = stage_id[len(prefix):]
                if change.get('kind') == kind:
                    inherited.setdefault(admitted['job_id'] + '/' + kind, change)
    return pool if inherited == upgrades else dict(pool, stage_image_upgrades=inherited)
