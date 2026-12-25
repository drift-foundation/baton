"""Custody preparation for an owner-selected phase under the instance guard."""
from ..contracts import ContractRefusal
from ..provider_policy import assignment as _assignment
from . import attempts, review_cycles, intake, manager_signature


def refuse(message):
    raise ContractRefusal('refused', 'precondition', message)


def _ceased(store, record):
    state, token = record['runtime'], record['token']
    # Work 030: a fenced never-started attempt keeps its positive absence after
    # the fence moved its axis (and after its settlement made it terminal).
    if token is None and state.get('runtime_id') is None and state['execution_runtime'] in ('not-started', 'cancel-requested', 'destroyed'):
        return attempts.ended_before_start(store, record['attempt_id'])
    return (state['execution_runtime'] == 'destroyed' and state['cleanup'] in ('complete', 'retained')
            and token is not None and token['returned'])


def inspect(store, *, authority_uuid, work_id, attempt_ids, failed_review=None, line_id=None):
    """Refuse uncertainty before changing any line or admitting an episode."""
    wanted = set(attempt_ids)
    for record in attempts.runtime_recovery_inventory(store):
        state = record['runtime']
        assignment = state['assignment']
        if assignment['work_ref'] != dict(authority_uuid=authority_uuid, work_id=work_id):
            continue
        wanted.discard(record['attempt_id'])
        if not _ceased(store, record):
            refuse('Start requires positive cessation, settled cleanup and returned writer resources: ' + record['attempt_id'])
    # An episode that was never admitted has no runtime and holds no writer.
    for attempt in wanted:
        if attempts.attempt_runtime_of(store, attempt) is not None:
            refuse('Start could not account for the selected attempt')
    rows = store._connection.execute('SELECT line_id FROM review_lines WHERE authority_uuid=? AND work_id=?', (authority_uuid, work_id)).fetchall()
    if line_id is not None:
        rows = [row for row in rows if row['line_id'] == line_id]
    if len(rows) > 1:
        refuse('Start found ambiguous development lines')
    line = None if not rows else review_cycles.line_of(store, rows[0]['line_id'])
    if line is not None:
        active = store._connection.execute("SELECT runtime_attempt_id, checkpoint_id FROM review_attachments WHERE line_id=? AND state='active'", (line['line_id'],)).fetchall()
        if active and not (failed_review is not None and active[0]["runtime_attempt_id"] == failed_review
                and active[0]["checkpoint_id"] == line["current_checkpoint_id"] and line["state"] == "reviewing"
                and (attempts.provider_home_cessation_of(store, failed_review) or {}).get("ended_before_start")):
            refuse('Start cannot replace an active review attachment; no Start resolves it: end the Run with '
                   '`job cancel <job> --instance <instance> --reason <why>` and, once its shutdown is complete, '
                   '`job replace-run <job> --instance <instance> --expect-run <run> --request-id <fresh-uuid> --reason <why>`')
        if line['state'] in ('integrated', 'integrating'):
            refuse('Start cannot replace an integrated candidate')
    return line


def _unstarted_writer(store, selection):
    """Work 030: the one active writer of a selected attempt that never started.

    Never started is the runtime owner's positive absence
    (`provider_home_cessation_of(...)['ended_before_start']`): no attached
    runtime and no committed start, so nothing executed against the line. A
    writer whose runtime started answers None here and still needs exact
    retained custody.
    """
    found = []
    for one in selection['prior'].values():
        runtime = attempts.attempt_runtime_of(store, one['attempt_id'])
        if runtime is None:
            continue
        writer = review_cycles.writer_for_attempt(store, attempt_id=one['attempt_id'], generation=runtime['assignment']['generation'])
        if writer is not None and writer['state'] == 'active':
            found.append((writer, runtime))
    if len(found) != 1:
        return None
    writer, runtime = found[0]
    proof = attempts.provider_home_cessation_of(store, writer['runtime_attempt_id'])
    if runtime['runtime_id'] is not None or not (proof and proof.get('ended_before_start')):
        return None
    return writer


def prove_assignment(store, assignment):
    if assignment is None:
        return
    matches = [record for record in attempts.runtime_recovery_inventory(store)
               if all(record['runtime']['assignment'].get(key) == value for key, value in assignment.items())]
    if not matches:
        refuse('the current Authority assignment has no accounted runtime cessation')
    for record in matches:
        if not _ceased(store, record):
            refuse('the current Authority assignment still has unresolved writer safety')


def reviewable(store, line):
    from . import implementation_recovery
    if line is not None and implementation_recovery.current(store, line) is not None:
        refuse('recovered implementation input is not a review checkpoint')
    if line is None or line['current_checkpoint_id'] is None:
        refuse('review requires a retained verified publication')
    checkpoint = review_cycles.checkpoint_of(store, line['current_checkpoint_id'])
    latest = store._connection.execute('SELECT writer_id FROM line_writers WHERE line_id=? ORDER BY rowid DESC LIMIT 1', (line['line_id'],)).fetchone()
    if latest is not None and latest['writer_id'] != checkpoint['writer_id']:
        refuse('review cannot reuse a historical checkpoint after an unpublished writer')


def _retain_unverified_prior(store, line, checkpoint, selection, profile, retention_policy_digest):
    """02R: retain a released producer's committed but unverified head, then
    return the line to its checkpoint.

    A producer that committed and then declared itself unable leaves the line
    at its own sealed proposal head. That head is not a checkpoint and is not
    verified, so it is never frozen as one; it is kept reachable under a
    durable reserved reference and offered as non-verified prior work while
    the line goes back to the checkpoint the next writer is granted on. Any
    other mismatch (another head, a dirty tree, a live or unsettled writer)
    answers None and the checkpoint validation refuses exactly as before.
    """
    from ..integration import driver
    from . import frozen_output_of, load_manifest
    latest = store._connection.execute('SELECT writer_id FROM line_writers WHERE line_id=? ORDER BY rowid DESC LIMIT 1', (line['line_id'],)).fetchone()
    if latest is None or latest['writer_id'] == checkpoint['writer_id']:
        return None
    writer = review_cycles.writer_of(store, latest['writer_id'])
    original = writer['runtime_attempt_id']
    if (writer['state'] != 'revoked' or writer['based_checkpoint_id'] != line['current_checkpoint_id']
            or original not in [one['attempt_id'] for one in selection['prior'].values()]):
        return None
    from . import failure_cause
    # A declared verification failure is recovered as implementation input
    # (`implementation_recovery`), never rewound here.
    declaration = failure_cause.declaration_of(failure_cause.attempt_failure_cause_of(store, original))
    if declaration is not None and failure_cause.decode(declaration['declared_ending']) == (True, 'verification-failed'):
        return None
    frozen = frozen_output_of(store, original)
    receipt = intake.intake_receipt_of(store, original)
    if frozen is None or receipt is None or receipt['custody'] != 'accepted':
        return None
    manifest = load_manifest(store, frozen['manifest_digest'], 'resultManifest')
    claims = [one for one in manifest['outputs'] if driver.CLAIM_NAMESPACE in one.get('result_metadata', {})]
    if len(claims) != 1:
        return None
    driver._claim_of(claims[0])
    # Positive runtime absence of the producer before any write to its line.
    review_cycles._recovery_exclusion(store, original, retention_policy_digest, 'unverified prior work')
    # 06R (FILE-6): the prior work is Baton's commit of the stopped
    # workspace's files, never the head the worker's claim names.
    # 06O rule C: authored by the vendor model, from the attempt's records.
    capture = getattr(profile, 'capture', None)
    if capture is not None:
        from ..checkpoint_profiles import attributed
        from .model_attribution import recorded_turn_attribution
        with attributed(recorded_turn_attribution(store, original)):
            head = capture(line['line_path'], message='Unverified prior work retained by owner Start', turn=original)
    else:
        head = profile.head_of(line['line_path'])
    retained = profile.retain_unverified_head(line['line_path'], identity='prior-' + original, head=head,
                                              checkpoint=checkpoint['evidence'])
    if retained is None:
        return None
    return dict(attempt_id=original, head=head, base=line['declared_base'], reference=retained, restored='checkpoint restored with clean -fdx; ignored files removed',
                verified=False, eligibility='non-verified-prior-work')


def _kind(selection):
    """084E1 (review r1 C-b): the Start's phase's frozen kind (`produce`, `review`) its selection carries
    (`stage_record_kind`), never its stage key; a selection recorded before it carried one keeps the keys it named."""
    kind = selection.get('stage_record_kind')
    if kind is not None:
        return kind
    return {'review': _assignment.REVIEW, 'design-review': _assignment.REVIEW, 'implementation': _assignment.PRODUCE,
            'design': _assignment.PRODUCE}.get(selection['stage_kind'])


def _reviewing(selection):
    return _kind(selection) == _assignment.REVIEW


def prepare(store, *, selection, profile, retention_policy_digest, recovery=None):
    _upgrade_verdicts(store)
    kind = 'review-line.owner-start'
    operation = kind + ':' + selection['operation_id']
    signature = manager_signature(kind, selection)
    found, result = store.replay(operation, signature, kind=kind)
    if found:
        return result
    # 084E1 (review r1 C-b): an approval review's retry is the one Start whose selection pins the design input.
    failed_review = selection['prior'][selection['stage_id']]['attempt_id'] if selection.get('design_input') else None
    line = inspect(store, line_id=selection.get('line_id'), failed_review=failed_review, authority_uuid=selection['actor']['authority_uuid'], work_id=selection['work_id'],
                   attempt_ids=[one['attempt_id'] for one in selection['prior'].values()])
    phase = selection['stage_kind']
    candidate = selection['candidate']
    reviewing = _reviewing(selection)
    # 0A7 (Drift 00J): a review Start adopting the exact candidate of a writer that never published hands it in: the
    # never-released-writer freeze below publishes its checkpoint, then the review opens on it. A freeze interrupted
    # after its recovery act committed (`freezing`) resumes through the same call, which replays that act.
    from ..job_manager.manual_direction import adopting
    handing_in = reviewing and line is not None and line['state'] in ('writing', 'freezing') and adopting(candidate)
    if reviewing and not handing_in:
        reviewable(store, line)
    if line is None:
        if reviewing or candidate is not None:
            refuse('the selected phase has no retained candidate')
        return store.transact(operation, kind, signature, lambda _: {'line_id': None})
    if line['state'] == 'writing' or handing_in:
        if reviewing and not handing_in:
            refuse('a writing line must first resume its retained writer phase')
        if candidate is None and _unstarted_writer(store, selection) is not None:
            # Work 030 (owner, pilot gate): a writer whose runtime never
            # started cannot have edited the line. It is clean: the answer
            # resumes from the line's last frozen checkpoint, with no
            # interruption commit; the revocation happens in the Start act.
            pass
        elif candidate is None:
            writers = []
            for one in selection['prior'].values():
                runtime = attempts.attempt_runtime_of(store, one['attempt_id'])
                if runtime is None:
                    continue
                writer = review_cycles.writer_for_attempt(store, attempt_id=one['attempt_id'], generation=runtime['assignment']['generation'])
                if writer is not None and writer['state'] == 'active':
                    writers.append(writer)
            if len(writers) != 1 or intake.owner_start_cleanup_of(store, attempt_id=writers[0]['runtime_attempt_id']) is None:
                refuse('Start needs exact retained writer custody')
            original = writers[0]['runtime_attempt_id']
            # Owner ruling 2026-12-07: a writer stopped MID-WRITE leaves partial
            # tracked and untracked edits no checkpoint can freeze. They are the
            # recoverable work; retain them as the line's own interruption
            # commit -- recorded as an interruption, never as the worker's
            # answer -- and freeze that exact head.
            from ..checkpoint_profiles import attributed
            from .model_attribution import recorded_turn_attribution
            with attributed(recorded_turn_attribution(store, original)):
                head = profile.retain_interrupted(line['line_path'], message=(
                    'Baton interruption: attempt ' + original + ' was stopped mid-write; '
                    'partial edits retained by owner Start ' + selection['operation_id']), turn=original)
            candidate = dict(attempt_id=original, base=line['declared_base'], head=head)
        else:
            original = candidate['attempt_id']
        if candidate is not None:
            fixed = attempts.assignment_of(store, original)
            # A hand-in's producer is the adoption's recorded producer episode; a review Start advances only its review.
            owned = [selection['producer']] if handing_in else selection['prior'].values()
            if original not in [one['attempt_id'] for one in owned if one]:
                refuse('the retained candidate belongs to another attempt')
            checkpoint = review_cycles.freeze_unreleased_recovered_checkpoint(
                store, attempt_id=original, generation=fixed['generation'], profile=profile,
                candidate={key: candidate[key] for key in ('base', 'head')}, retention_policy_digest=retention_policy_digest)
            line = review_cycles.line_of(store, checkpoint['line_id'])
            if handing_in:
                reviewable(store, line)
    checkpoint = None if line['current_checkpoint_id'] is None else review_cycles.checkpoint_of(store, line['current_checkpoint_id'])
    if candidate is not None and recovery is None:
        if checkpoint is None or any(checkpoint['evidence'][key] != candidate[key] for key in ('base', 'head')):
            refuse('selected candidate differs from the retained checkpoint')
        writer = review_cycles.writer_of(store, checkpoint['writer_id'])
        if writer['runtime_attempt_id'] != candidate['attempt_id']:
            refuse('selected candidate has another producer')
    if reviewing and checkpoint is None:
        refuse('review requires a verified published checkpoint')
    clean = _unstarted_writer(store, selection) if line['state'] == 'writing' else None
    if clean is not None and clean['line_id'] != line['line_id']:
        refuse('the never-started writer holds another line')
    if not (failed_review and line['state'] == 'reviewing') and clean is None and line['state'] not in ('idle', 'correction-ready', 'review-ready', 'rejected', 'held', 'accepted'):
        refuse('the retained line is not available for the selected phase')
    prior_work = None
    if recovery is not None:
        if recovery['line_id'] != line['line_id'] or recovery['attempt_id'] != selection['attempt_id']:
            refuse('recovered input belongs to another line or successor')
        profile.validate_recovery_input(line['line_path'], recovery['evidence'], residue=recovery['protocol_residue'])
    elif checkpoint is not None:
        if _kind(selection) == _assignment.PRODUCE:
            prior_work = _retain_unverified_prior(store, line, checkpoint, selection, profile, retention_policy_digest)
        profile.validate(line['line_path'], checkpoint['evidence'], current=True)
    before = line['state']
    target = ('review-ready' if reviewing else 'correction-ready' if checkpoint else 'idle')

    def act(connection):
        current = review_cycles.line_of(store, line['line_id'])
        if current['state'] != before or current['current_checkpoint_id'] != line['current_checkpoint_id']:
            refuse('the retained line moved during Start preparation')
        if clean is not None:
            # Re-prove never-started under the lock before revoking.
            if _unstarted_writer(store, selection) != clean:
                refuse('the never-started writer changed during Start preparation')
            revoked = connection.execute(
                "UPDATE line_writers SET state='revoked', revoked_at=?, revocation_reason='never-started' "
                "WHERE writer_id=? AND line_id=? AND state='active'", (store._now(), clean['writer_id'], line['line_id']))
            if revoked.rowcount != 1:
                refuse('the never-started writer no longer holds this line')
        if connection.execute("SELECT 1 FROM line_writers WHERE line_id=? AND state='active'", (line['line_id'],)).fetchone():
            refuse('an active writer still owns the line')
        if failed_review and before == 'reviewing':
            ended = connection.execute("UPDATE review_attachments SET state='ended',ended_at=? WHERE line_id=? AND checkpoint_id=? AND runtime_attempt_id=? AND state='active'",
                                       (store._now(), line['line_id'], line['current_checkpoint_id'], failed_review))
            if ended.rowcount != 1:
                refuse('the failed design reviewer no longer owns this attachment')
        connection.execute('DELETE FROM integration_eligibility WHERE line_id=?', (line['line_id'],))
        connection.execute('UPDATE review_lines SET state=? WHERE line_id=?', (target, line['line_id']))
        answer = {'line_id': line['line_id'], 'checkpoint_id': line['current_checkpoint_id'], 'state': target, 'attempt_id': selection['attempt_id'], 'phase': phase}
        if prior_work is not None:
            answer['prior_work'] = prior_work
        return answer
    return store.transact(operation, kind, signature, act)


def _upgrade_verdicts(store):
    """Exact 19 -> 20 upgrade under the caller's exclusive instance guard.

    Only the obsolete per-checkpoint UNIQUE constraint changes. Old readers
    remain supported; this is not a general migration or a rewritten verdict.
    Transactional DDL and the version recheck make interruption/replay atomic.
    """
    from .schema import SCHEMA
    connection = store._connection
    if connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] != '19':
        return
    connection.execute('PRAGMA foreign_keys=OFF')
    try:
        connection.execute('BEGIN IMMEDIATE')
        if connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '19':
            definition = SCHEMA[SCHEMA.index('CREATE TABLE checkpoint_verdicts ('):]
            definition = definition[:definition.index(') STRICT;') + len(') STRICT;')]
            connection.execute(definition.replace('CREATE TABLE checkpoint_verdicts (', 'CREATE TABLE checkpoint_verdicts_v20 (', 1))
            connection.execute('INSERT INTO checkpoint_verdicts_v20 SELECT * FROM checkpoint_verdicts ORDER BY rowid')
            connection.execute('DROP TABLE checkpoint_verdicts')
            connection.execute('ALTER TABLE checkpoint_verdicts_v20 RENAME TO checkpoint_verdicts')
            if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
                refuse('verdict cardinality upgrade found inconsistent custody references')
            connection.execute("UPDATE meta SET value='20' WHERE key='schema_version'")
        connection.execute('COMMIT')
    except BaseException:
        if connection.in_transaction:
            connection.execute('ROLLBACK')
        raise
    finally:
        connection.execute('PRAGMA foreign_keys=ON')


def discharge_review_gate(store, authority, selection, route, retention_policy_digest, port_for):
    """Finish a negative review's stopped-runtime handoff, not its verdict.

    A rejected review deliberately leaves the Work held. Start selects its new
    route, then the existing cleanup owner carries its exact absence proof to
    Authority. Other gate kinds and uncertain runtimes remain closed.
    """
    work = authority.project_work(selection['work_id'])
    if work['gate'] is None:
        return
    for prior in selection['prior'].values():
        attempt = prior['attempt_id']
        runtime = attempts.attempt_runtime_of(store, attempt)
        fixed = None if runtime is None else runtime['assignment']
        if not intake._holds_quiescence_gate(work, fixed):
            continue
        attachment = review_cycles.review_for_attempt(store, attempt_id=attempt, generation=fixed['generation'])
        if attachment is None:
            continue
        row = store._connection.execute('SELECT verdict_id FROM checkpoint_verdicts WHERE attachment_id=?',
                                        (attachment['attachment_id'],)).fetchone()
        if row is None:
            continue
        verdict = review_cycles.verdict_of(store, row['verdict_id'])
        from . import claimed_offers_for
        claimed = claimed_offers_for(store, attempt)
        if len(claimed) != 1:
            refuse('Start requires the rejected reviewer exact original route')
        session = authority.session(fixed['participant'])
        session.route_fenced(dict(expect=fixed, operation_id=selection['operation_id'] + ':route-held',
            fence_operation_id=verdict['review_fence']['intent']['authority_operation_id'],
            from_route=claimed[0]['work_route'], to_route=route))
        intake.discharge_quiescence_gate(store, port_for(fixed['participant']), attempt_id=attempt,
                                        retention_policy_digest=retention_policy_digest)
        return
    refuse('Start cannot discharge an unrelated or unresolved Work gate')


def withdrawal_inventory(store, *, selection, attempt_ids):
    """Read exact custody effects without validating mutable candidate bytes.

    In particular an interrupted recovered freeze is not an absent prepare:
    its preparing checkpoint and revoked writer remain a hold.
    """
    import json
    line = inspect(store, line_id=selection.get('line_id'), authority_uuid=selection['actor']['authority_uuid'], work_id=selection['work_id'], attempt_ids=attempt_ids)
    runtimes = [one for one in attempts.runtime_recovery_inventory(store)
                if one['runtime']['assignment']['work_ref'] == dict(authority_uuid=selection['actor']['authority_uuid'], work_id=selection['work_id'])]
    if any(one['attempt_id'] not in attempt_ids and not (selection.get('line_id') and _ceased(store, one)) for one in runtimes):
        refuse('withdrawal held: runtime outside the original Job history requires settlement')
    prepared = store.operation_record('review-line.owner-start:' + selection['operation_id'])
    prepared = None if prepared is None else json.loads(prepared['result'])
    writers, checkpoints, recoveries = [], [], []
    if line is not None:
        writers = [review_cycles.writer_of(store, row['writer_id']) for row in store._connection.execute('SELECT writer_id FROM line_writers WHERE line_id=?', (line['line_id'],))]
        if any(one['state'] == 'active' for one in writers):
            refuse('withdrawal held: active writer requires custody settlement on ' + line['line_id'])
        rows = store._connection.execute('SELECT checkpoint_id,state FROM line_checkpoints WHERE line_id=?', (line['line_id'],)).fetchall()
        if line['state'] in ('writing', 'freezing') or any(one['state'] != 'frozen' for one in rows):
            refuse('withdrawal held: incomplete checkpoint freeze requires custody settlement on ' + line['line_id'])
        checkpoints = [review_cycles.checkpoint_of(store, one['checkpoint_id']) for one in rows]
        for writer in writers:
            recovery = store.operation_record(review_cycles.RECOVER_WRITER_KIND + ':' + writer['writer_id'])
            if recovery is not None:
                recoveries.append(dict(recovery))
        if prepared is not None and any(prepared[key] != value for key, value in
                (('line_id', line['line_id']), ('checkpoint_id', line['current_checkpoint_id']), ('state', line['state']))):
            refuse('withdrawal held: prepared line or checkpoint drift')
    elif prepared is not None and prepared['line_id'] is not None:
        refuse('withdrawal held: prepared line is missing')
    from ..contracts import digest
    from . import implementation_recovery
    adoption = store.operation_record(implementation_recovery.REVIEW_KIND + ':' + selection['operation_id'])
    if implementation_recovery.of_operation(store, selection['operation_id'], selection=selection) is not None:
        refuse('withdrawal held: retained implementation successor input requires custody settlement')
    adopted_checkpoint = None
    if adoption is not None:
        if adoption['state'] != 'committed' or adoption['kind'] != implementation_recovery.REVIEW_KIND:
            refuse('withdrawal held: adoption input has no committed custody binding')
        retained = store.replay(adoption['operation_id'], adoption['signature'], kind=implementation_recovery.REVIEW_KIND)[1]
        candidate = selection['candidate']
        if (line is None or not candidate or candidate.get('correction') is not None
                or any(retained[key] != selection[key] for key in ('operation_id', 'job_id', 'work_id', 'stage_id'))
                or retained['authority_uuid'] != selection['actor']['authority_uuid'] or retained['line_id'] != line['line_id'] or retained['attempt_id'] != selection['attempt_id']
                or retained['producer']['runtime_attempt_id'] != candidate['attempt_id']
                or any(retained['evidence'][key] != candidate[key] for key in ('base', 'head'))):
            refuse('withdrawal held: retained adoption input differs from the exact Start')
        if line['current_checkpoint_id'] != retained['checkpoint_id']:
            current = review_cycles.checkpoint_of(store, line['current_checkpoint_id'])
            if (not current or current['writer_id'] != retained['producer']['writer_id'] or current['state'] != 'frozen'
                    or any(current['evidence'][key] != candidate[key] for key in ('base', 'head'))
                    or retained['producer']['based_checkpoint_id'] != retained['checkpoint_id']):
                refuse('withdrawal held: adoption checkpoint drift')
            adopted_checkpoint = current['checkpoint_id']
    return dict(line=line, writers=writers, checkpoints=checkpoints, recovered_freezes=recoveries,
                adoption_digest=digest(retained) if adoption is not None else None, adopted_checkpoint=adopted_checkpoint,
                adoption_base_checkpoint=retained['checkpoint_id'] if adoption is not None else None,
                preparation=prepared, runtimes=runtimes,
                schema_version=store._connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0])
