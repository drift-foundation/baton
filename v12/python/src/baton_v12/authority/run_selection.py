"""Job Run history, separate from the immutable ordinary-start winner.

S1 supplies storage and reads, not replacement authorization or dispatch. A
selected reference is never evidence that a Run has permission to execute.
Conversion uses original owner receipts, never names or timestamp sorting.
"""
import hashlib
import json

from ..records import read_rows
from .errors import Refusal
from .identity import check_work_id


def digest_bytes(value):
    return 'sha256:' + hashlib.sha256(value.encode('utf-8')).hexdigest()


def first_selection(connection, work_id):
    """Return the original association and its exact serialized receipt."""
    candidates = []
    for table in ('work_job_selection', 'work_project'):
        row = read_rows(connection, table, columns=('job_id', 'receipt'), equal=(('work_id', work_id),)).fetchone()
        if row is not None:
            candidates.append((row[0], row[1], table))
    if len(candidates) > 1 and len({row[0] for row in candidates}) != 1:
        raise Refusal('ambiguous original Run association for ' + work_id)
    return candidates[0] if candidates else None


def original_entry(connection, work_id):
    first = first_selection(connection, work_id)
    if first is None:
        return None
    job_id, raw, table = first
    receipt = json.loads(raw)
    operation = receipt.get('operation_id')
    if not operation:
        raise Refusal('original Run association lacks its operation')
    row = read_rows(connection, 'operation', columns=('signature', 'result', 'state'), equal=(('operation_id', operation),)).fetchone()
    if row is None or row[2] != 'committed':
        raise Refusal('original Run association lacks its operation signature')
    if receipt.get('job_id') != job_id or receipt.get('work_id') != work_id or json.loads(row[1]) != receipt:
        raise Refusal('original Run association differs from its committed receipt')
    disposition = 'bound'
    if table == 'work_job_selection':
        activation = read_rows(connection, 'work_job_selection', columns=('activation',), equal=(('work_id', work_id),)).fetchone()[0]
        disposition = 'activated' if activation else 'reserved'
    return dict(work_id=work_id, revision=1, job_id=job_id, predecessor=None,
                operation_id=operation, operands_digest=digest_bytes(row[0]),
                receipt_store='authority', receipt=raw, disposition=disposition)


def insert_entry(connection, entry):
    keys = ('work_id', 'revision', 'job_id', 'predecessor', 'operation_id',
            'operands_digest', 'receipt_store', 'receipt', 'disposition')
    connection.execute('INSERT INTO work_run_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', tuple(entry[key] for key in keys))


def read(core, work_id):
    check_work_id(work_id)
    def snapshot():
        core._work(work_id)
        connection = core._store._db
        history = [dict(row) for row in read_rows(connection, 'work_run_history', equal=(('work_id', work_id),), order=('revision',))]
        state = read_rows(connection, 'work_run_state', equal=(('work_id', work_id),)).fetchone()
        first = first_selection(connection, work_id)
        # Ordinary creation still writes its original association. Its receipt
        # is durable; no read manufactures a selection or execution permission.
        if not history and first is not None:
            entry = original_entry(connection, work_id)
            history = [entry]
            state = dict(revision=1, selected_job_id=entry['job_id'], acting_job_id=entry['job_id'] if entry['disposition'] != 'reserved' else None,
                         satisfying_job_id=None, done_receipt=None)
        if history and state is None:
            raise Refusal('Run history has no current selection state')
        return dict(work_id=work_id, revision=state['revision'] if state else 0,
                    selected_job_id=state['selected_job_id'] if state else None,
                    acting_job_id=state['acting_job_id'] if state else None,
                    satisfying_job_id=state['satisfying_job_id'] if state else None,
                    done_receipt=json.loads(state['done_receipt']) if state and state['done_receipt'] else None,
                    first_selection=json.loads(first[1]) if first else None,
                    history=[dict(row, receipt=json.loads(row['receipt'])) for row in history])
    return core._store.read_snapshot(snapshot)

def import_history(connection, lineage, job_operations):
    """Offline-only backfill into a separate conversion copy.

    Inputs are captured from the stopped Run store before opening this write
    transaction. Every new reference points to an unchanged original receipt.
    No API for replacement or transfer of acting authority is exposed here.
    """
    by_work = {}
    for row in lineage:
        if row['work_id'] is not None:
            by_work.setdefault(row['work_id'], {})[row['job_id']] = row
    ops = {row['operation_id']: row for row in job_operations}
    known_works = {row[0] for row in connection.execute('SELECT work_id FROM work')}
    if set(by_work) - known_works:
        raise Refusal('Run association names a missing Job')
    for work_id in sorted(known_works):
        entry = original_entry(connection, work_id)
        linked = by_work.get(work_id, {})
        if entry is None:
            if linked:
                raise Refusal('Run association has no proved first selection for ' + work_id)
            continue
        first_job = entry['job_id']
        entries = [entry]
        remaining = dict(linked)
        remaining.pop(first_job, None)
        current = first_job
        while remaining:
            successors = [row for row in remaining.values() if row['predecessor'] == current]
            if len(successors) != 1:
                raise Refusal('ambiguous Run order for ' + work_id)
            row = successors[0]
            op = ops.get(row['receipt_operation'])
            if op is None or op['result'] != row['receipt']:
                raise Refusal('recovery history lacks original receipt')
            entries.append(dict(work_id=work_id, revision=len(entries) + 1, job_id=row['job_id'], predecessor=current,
                                operation_id=op['operation_id'], operands_digest=digest_bytes(op['signature']),
                                receipt_store='job', receipt=op['result'], disposition='recovery-admitted'))
            current = row['job_id']
            remaining.pop(current)
        if len(entries) > 1:
            work = connection.execute('SELECT live_generation FROM work WHERE work_id=?', (work_id,)).fetchone()
            if work[0] is not None or entry['disposition'] == 'reserved':
                raise Refusal('ambiguous acting ownership at the Authority for ' + work_id)
        completions = [op for op in job_operations if op['state'] == 'committed'
                       and op['kind'] in ('owner.mark-done', 'job.integration-recorded')
                       and json.loads(op['result']).get('job_id') in {row['job_id'] for row in entries}
                       and (op['kind'] != 'owner.mark-done' or json.loads(op['result']).get('outcome') == 'success')]
        if len(completions) > 1:
            raise Refusal('ambiguous satisfying Run receipts for ' + work_id)
        done = completions[0]['result'] if completions else None
        satisfying = json.loads(done)['job_id'] if done else None
        if satisfying is not None and satisfying != current:
            raise Refusal('completed predecessor conflicts with later Run selection')
        for row in entries:
            insert_entry(connection, row)
        # Retain the historical acting reservation conservatively. It is a
        # reference, not new execution permission, and a DONE does not prove
        # resource cessation. S3 owns transfer/release and all dispatch checks.
        acting = current if entries[-1]['disposition'] != 'reserved' else None
        connection.execute('INSERT INTO work_run_state VALUES (?, ?, ?, ?, ?, ?)',
                           (work_id, len(entries), current, acting, satisfying, done))


def validate(core, owner, reservation):
    """Current-state checks; called again under the election transaction."""
    from .catalog import _owner, select_project
    _owner(core, owner)
    work_id = reservation['work_id']
    check_work_id(work_id)
    work = core._work(work_id)
    if work['status'] != 'open':
        raise Refusal('replacement requires an open Job')
    current = read(core, work_id)
    if (current['selected_job_id'] != reservation['predecessor']
            or current['revision'] != reservation['expect_revision']):
        raise Refusal('replacement expected Run or selection revision is stale or foreign')
    if current['satisfying_job_id'] is not None:
        raise Refusal('completed Job cannot select a replacement')
    if current['history'][-1]['disposition'] == 'replacement-pending':
        raise Refusal('a replacement is already pending')
    prior_permit = core._store._db.execute('SELECT instance_id FROM admission_permits WHERE job_id=?', (reservation['predecessor'],)).fetchone()
    if prior_permit is not None and prior_permit[0] != reservation['instance_id']:
        raise Refusal('replacement belongs to another instance')
    first = current['first_selection']
    source = reservation['source']
    if first is None or first['project_uuid'] != source['project_uuid']:
        raise Refusal('replacement belongs to another project')
    select_project(core, owner, source['project_uuid'], source['source'])
    from .capture import work_capture
    capture = work_capture(core, work_id)
    if capture is not None and capture['objective'] != reservation['resolution']['task']['statement']:
        raise Refusal('changed objective requires a successor Job')
    if core._store._db.execute('SELECT 1 FROM work_run_history WHERE job_id=? UNION ALL '
                              'SELECT 1 FROM work_project WHERE job_id=? UNION ALL '
                              'SELECT 1 FROM work_job_selection WHERE job_id=? LIMIT 1',
                              (reservation['job_id'],) * 3).fetchone():
        raise Refusal('replacement Run identity already has a selection')
    return current


def replace(core, owner, reservation):
    """Elect one reserved successor; leave acting ownership entirely alone.

    Trusted Run-manager composition supplies the inert reservation. This owner
    records its complete digest and frozen operands, never claims its dispatch.
    """
    from .catalog import _owner
    from .identity import signature_of
    from ..contracts import digest
    actor = _owner(core, owner)
    if reservation['authority_uuid'] != core.authority_uuid or reservation['actor'] != actor:
        raise Refusal('replacement reservation belongs to another Authority or owner')
    operation = 'run-replacement:' + reservation['operation_id']
    operands = dict(reservation=reservation, actor=actor)
    signature = signature_of('run-replacement', operands)
    at = core._now()
    def act():
        current = validate(core, owner, reservation)
        connection = core._store._db
        work_id = reservation['work_id']
        # Old dynamically-read first selections are materialized without
        # altering the original receipt or the original selection epoch.
        if connection.execute('SELECT 1 FROM work_run_state WHERE work_id=?', (work_id,)).fetchone() is None:
            insert_entry(connection, original_entry(connection, work_id))
            connection.execute('INSERT INTO work_run_state VALUES (?,?,?,?,?,?)',
                               (work_id, current['revision'], current['selected_job_id'], current['acting_job_id'], None, None))
        revision = current['revision'] + 1
        # Admission permits are accepted-input lineage, never dispatch grants.
        # Their global Run key also prevents a later direct first creation in
        # another instance from reusing this elected replacement identity.
        from .drain import permit
        admission = permit(core, instance_id=reservation['instance_id'], job_id=reservation['job_id'],
                           request_digest=digest(reservation), operation_id=operation, work_id=work_id)
        receipt = dict(schema='baton.v12.run-replacement-selection/1', authority_uuid=core.authority_uuid,
                       work_id=work_id, job_id=reservation['job_id'], predecessor=reservation['predecessor'],
                       revision=revision, operation_id=operation, reservation_operation=reservation['operation_id'],
                       reservation_digest=digest(reservation), admission=admission, actor=actor, at=at)
        insert_entry(connection, dict(work_id=work_id, revision=revision, job_id=reservation['job_id'],
            predecessor=reservation['predecessor'], operation_id=operation, operands_digest=digest_bytes(signature),
            receipt_store='authority', receipt=json.dumps(receipt, sort_keys=True), disposition='replacement-pending'))
        connection.execute('UPDATE work_run_state SET revision=?,selected_job_id=? WHERE work_id=?',
                           (revision, reservation['job_id'], work_id))
        return receipt
    return core._store.replay(operation, signature, act, at=at)


def record_done(core, *, work_id, job_id, receipt):
    """Import the Run owner's immutable successful disposition, replayably.

    Trusted manager composition calls this after the Run-store commit. The
    receipt is evidence, never an inferred success from Work status.
    """
    from .identity import signature_of
    if receipt.get('job_id') != job_id:
        raise Refusal('DONE receipt names another Run')
    operation = 'run-done:' + work_id
    operands = dict(work_id=work_id, job_id=job_id, receipt=receipt)
    def act():
        current = read(core, work_id)
        if current['selected_job_id'] != job_id or current['acting_job_id'] != job_id:
            raise Refusal('stale Run cannot satisfy the Job')
        connection = core._store._db
        if connection.execute('SELECT 1 FROM work_run_state WHERE work_id=?', (work_id,)).fetchone() is None:
            insert_entry(connection, original_entry(connection, work_id))
            connection.execute('INSERT INTO work_run_state VALUES (?,?,?,?,?,?)',
                (work_id, current['revision'], job_id, job_id, None, None))
        connection.execute('UPDATE work_run_state SET satisfying_job_id=?,done_receipt=? WHERE work_id=?',
            (job_id, json.dumps(receipt, sort_keys=True), work_id))
        return operands
    return core._store.replay(operation, signature_of('run-done', operands), act, at=core._now())


def transfer_acting(core, *, binding, barrier):
    """CAS one acting reference only after the manager's durable barrier.

    This capability is private manager composition, not an owner command.
    No cross-store transaction or resource observation happens here.
    """
    from .identity import signature_of
    work_id, job_id = binding['work_id'], binding['job_id']
    operation = 'run-acting:' + binding['operation_id']
    operands = dict(binding=binding, barrier=barrier)
    def act():
        current = read(core, work_id)
        selected = binding['selection']
        work = core._work(work_id)
        if (work['status'] != 'open' or work['phase'] != 'queued' or work['gate'] is not None or current['satisfying_job_id'] is not None
                or current['revision'] != selected['revision'] or current['selected_job_id'] != job_id
                or current['acting_job_id'] not in (None, binding['predecessor'])):
            raise Refusal('replacement no longer names an open selected Job and its acting predecessor')
        if current['history'][-1]['receipt'] != selected or barrier.get('binding') != binding or barrier.get('holds') != []:
            raise Refusal('acting transfer lacks the exact election and settled barrier')
        connection = core._store._db
        route = current['first_selection'].get('route')
        if route is None:
            created = core.work_creation(work_id)
            record = None if created is None else core.operation_record(created['operation_id'])
            if record is not None and record['state'] == 'committed':
                route = (record.get('result') or {}).get('route')
        if route is None:
            raise Refusal('replacement lacks its original admission route')
        connection.execute('UPDATE work SET route=? WHERE work_id=?', (route, work_id))
        connection.execute('UPDATE work_run_state SET acting_job_id=? WHERE work_id=?', (job_id, work_id))
        connection.execute("UPDATE work_run_history SET disposition='replacement-active' WHERE work_id=? AND revision=?",
                           (work_id, current['revision']))
        return dict(work_id=work_id, job_id=job_id, predecessor=binding['predecessor'], revision=current['revision'])
    return core._store.replay(operation, signature_of('run-acting', operands), act, at=core._now())


def withdraw(core, owner, *, reservation, reason):
    """Owner-authenticated entry; see `complete_withdrawal`."""
    from .catalog import _owner
    return complete_withdrawal(core, actor=_owner(core, owner), reservation=reservation, reason=reason)


def complete_withdrawal(core, *, actor, reservation, reason):
    """03F: return a pending, never-acting replacement election to its predecessor.

    The Run owner has already journaled its withdrawal, which admission checks
    under its own lock, so the successor can no longer be admitted. The
    elected history row keeps its receipt and is marked withdrawn (the same
    kind of disposition update acting transfer makes); the selection names the
    predecessor again at the same revision, which a fresh replacement expects.
    The withdrawal receipt is this operation's own journal. A reservation that was never elected changes
    nothing here. Exact replay returns the same receipt.
    """
    from .identity import signature_of
    from ..contracts import digest
    work_id = reservation['work_id']
    check_work_id(work_id)
    operation = 'run-replacement-withdrawn:' + reservation['operation_id']
    operands = dict(reservation_digest=digest(reservation), actor=actor, reason=reason)
    at = core._now()
    def act():
        current = read(core, work_id)
        elected = [row for row in current['history'] if row['receipt'].get('reservation_operation') == reservation['operation_id']]
        if not elected:
            return dict(work_id=work_id, job_id=reservation['job_id'], predecessor=reservation['predecessor'], elected=False, revision=current['revision'])
        if (current['selected_job_id'] != reservation['job_id'] or current['acting_job_id'] == reservation['job_id']
                or current['history'][-1]['disposition'] != 'replacement-pending'
                or current['history'][-1]['receipt'].get('reservation_operation') != reservation['operation_id']):
            from .job_archive import step as archive_step
            raise Refusal('replacement Run ' + reservation['job_id'] + ' is no longer a pending election (selected Run '
                          + str(current['selected_job_id']) + ', acting Run ' + str(current['acting_job_id'])
                          + '), so there is nothing to withdraw; the selected Run is ' + str(current['selected_job_id'])
                          + ': follow it with ' + archive_step('view', job=work_id) + ', stop it with '
                          + archive_step('cancel', job=work_id, run=str(current['selected_job_id']))
                          + ', or once it has ended replace it with ' + archive_step('replace', job=work_id, run=str(current['selected_job_id'])))
        revision = current['revision']
        receipt = dict(schema='baton.v12.run-replacement-withdrawal/1', authority_uuid=core.authority_uuid, work_id=work_id,
                       job_id=reservation['predecessor'], withdrawn_job_id=reservation['job_id'], revision=revision,
                       operation_id=operation, reservation_operation=reservation['operation_id'], reason=reason, actor=actor, at=at)
        connection = core._store._db
        connection.execute("UPDATE work_run_history SET disposition='replacement-withdrawn' WHERE work_id=? AND revision=?", (work_id, revision))
        connection.execute('UPDATE work_run_state SET selected_job_id=? WHERE work_id=?', (reservation['predecessor'], work_id))
        return dict(receipt, elected=True)
    return core._store.replay(operation, signature_of('run-replacement-withdrawn', operands), act, at=at)
