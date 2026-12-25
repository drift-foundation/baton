"""04Q: deterministic recorded snapshots, not a live 04K capture.

Replay the persisted ending cut shared by correction callers. Scheduling keeps
its exceptional fence; presentation must read the ending rather than call it a
Run failure. The real store test records that cut via the episode owner.
"""
import copy
import json
import unittest

from baton_v12.job_manager import status
from baton_v12.job_manager.episodes import end_episode, live_of
from tests.job_manager import fixtures
from tests.tools import test_job_observation as observation, test_row_blink as blink
from tools import job_observation as model


def gap():
    doc = observation.document()
    stage = doc['jobs'][0]['stages'][0]
    stage.update(state='exceptional', episode=None, attempt_id=None, allocation=None, runtime=None, exchange=None)
    stage['episodes'][0].update(ended_state='superseded-by-correction', ended_at=observation.NOW)
    return doc


def shared(doc):
    return model.shared_job_view(doc, dict(job_word='ACTIVE', observation_state='available', acting_run=doc['jobs'][0]))


class CorrectionSnapshots(unittest.TestCase):
    def assert_correcting(self, doc):
        # 08V (D54): a recorded correction ending reads WAITING with its reason, never FAILED or BLOCKED.
        before = copy.deepcopy(doc)
        seen = model.job_view(doc, doc['jobs'][0])
        self.assertEqual((seen['headline'], seen['headline_reason']), ('WAITING', 'correction pending admission'))
        self.assertEqual(shared(doc)['run_word'], 'WAITING')
        for rendered in observation.views(doc):
            self.assertIn('correction pending admission', rendered)
            self.assertNotIn('FAILED', rendered)
            self.assertNotIn('BLOCKED', rendered)
        self.assertEqual(doc, before)

    def test_changes_requested_ending_before_successor(self):
        doc = gap()
        doc['jobs'][0]['stages'][0]['kind'] = 'review'
        before = observation.document()
        before['jobs'][0]['stages'][0].update(kind='review', state='changes-requested')
        self.assertNotEqual(model.job_view(before, before['jobs'][0])['headline'], 'FAILED')
        self.assert_correcting(json.loads(json.dumps(doc)))

    def test_finding_request_ending_before_successor(self):
        before = observation.document()
        before['jobs'][0]['stages'][0]['state'] = 'awaiting-answer'
        self.assertNotEqual(model.job_view(before, before['jobs'][0])['headline'], 'FAILED')
        self.assert_correcting(gap())

    def test_provider_retry_ending_before_successor(self):
        doc = gap()
        # Before retry authorization a recorded fault remains a failure.
        before = observation.document()
        before['jobs'][0]['stages'][0].update(state='exceptional', result={'reason': 'provider-failed'})
        self.assertEqual(model.job_view(before, before['jobs'][0])['headline'], 'FAILED')
        self.assert_correcting(doc)

    def test_owner_start_phase_ending_before_successor(self):
        doc = gap()
        doc['jobs'][0].update(control_mode='MANUAL', mode='MANUAL', lifecycle='open')
        self.assert_correcting(doc)

    def test_successor_and_later_failure_supersede_old_correction(self):
        doc = gap()
        stage = doc['jobs'][0]['stages'][0]
        stage.update(state='running', episode=2, attempt_id='attempt-b', allocation={'episode': 2, 'assignment_id': 'attempt-b'}, runtime={'execution_runtime': 'running'})
        stage['episodes'].append({'episode': 2, 'attempt_id': 'attempt-b'})
        self.assertEqual(model.job_view(doc, doc['jobs'][0])['headline'], 'IN PROGRESS')
        stage['state'] = 'exceptional'
        for reason in ('retained fault', 'correction refused', 'retries exhausted'):
            stage['result'] = {'reason': reason}
            self.assertEqual(model.job_view(doc, doc['jobs'][0])['headline'], 'FAILED')
            self.assertEqual(shared(doc)['run_word'], 'FAILED')

    def test_recorded_refusal_or_exhaustion_at_the_cut_still_fails(self):
        for fact in ({'result': {'reason': 'retries exhausted'}},
                     {'receipts': [{'act': 'admit', 'state': 'refused'}]}):
            doc = gap()
            doc['jobs'][0]['stages'][0].update(fact)
            self.assertEqual(model.job_view(doc, doc['jobs'][0])['headline'], 'FAILED')
            self.assertEqual(shared(doc)['run_word'], 'FAILED')

    def test_another_phase_failure_is_not_hidden(self):
        doc = gap()
        failed = observation.document()['jobs'][0]['stages'][0]
        failed.update(stage_id='review', state='exceptional', result={'reason': 'retained fault'})
        doc['jobs'][0]['stages'].append(failed)
        self.assertEqual(model.job_view(doc, doc['jobs'][0])['headline'], 'FAILED')
        self.assertEqual(shared(doc)['run_word'], 'FAILED')

    def test_an_ended_phase_that_never_ran_an_episode_still_fails(self):
        # 04Q rebase: an empty, well-formed history means no episode ever ran,
        # so no correction can be underway; the exceptional state is the
        # pre-04Q failure fact (moved here from the partial-ending subtests).
        doc = gap()
        doc['jobs'][0]['stages'][0]['episodes'] = []
        self.assertEqual(model.job_view(doc, doc['jobs'][0])['headline'], 'FAILED')
        self.assertEqual(shared(doc)['run_word'], 'FAILED')

    def test_partial_endings_are_unknown(self):
        for history in (None, [None], [{}], [{'episode': [], 'ended_state': []}],
                        [{'episode': 1, 'attempt_id': 'a', 'ended_state': 'future-ending'}]):
            with self.subTest(history=history):
                doc = gap()
                doc['jobs'][0]['stages'][0]['episodes'] = history
                self.assertEqual(model.job_view(doc, doc['jobs'][0])['headline'], 'UNKNOWN')
                self.assertEqual(shared(doc)['run_word'], 'UNKNOWN')  # 07F: the one Run word


def superseded(ending, recorded=None):
    """An implementation stage whose first attempt `ending` superseded and
    whose second is running; `recorded` is the Run's published
    `superseded_attempts` entry for the first."""
    doc = observation.document()
    stage = doc['jobs'][0]['stages'][0]
    stage['episodes'] = [{'episode': 1, 'attempt_id': 'attempt-0', 'ended_state': ending, 'ended_at': observation.NOW},
                         {'episode': 2, 'attempt_id': 'attempt-a'}]
    stage.update(episode=2, allocation={'episode': 2, 'assignment_id': 'attempt-a'},
                 allocations=[{'episode': 1, 'assignment_id': 'attempt-0', 'worker_id': 'impl-a',
                               'allocation_state': 'released', 'release_reason': 'cleanup-retained'}])
    if recorded is not None:
        doc['jobs'][0]['superseded_attempts'] = [dict(attempt_id='attempt-0', episode=1, **recorded)]
    return doc


class SupersededAttemptRows(unittest.TestCase):
    """Job 055: 04R's superseded attempts read "release reason
    cleanup-retained; no specific diagnostic recorded; other facts unknown".
    A superseded attempt says why it ended; the failure shape is for failures."""

    def rendered(self, doc):
        phase = model.job_view(doc, doc['jobs'][0])['phases'][0]
        rows = model.attempt_lines(phase, detail=True)
        outcomes, _, detail = observation.views(doc)
        return rows, ' '.join(outcomes.split()), ' '.join(detail.split())

    def test_each_supersession_reads_why_on_every_surface(self):
        verdict = dict(verdict_id='verdict-r', checkpoint_id='checkpoint-r', review_attempt_id='attempt-r',
                       review_episode=7, findings='custody/review-attempt-7/findings')
        cases = (
            ('superseded-by-correction', dict(verdict, by='correction', hold_reason=None),
             'superseded by correction: review attempt 7 changes-requested; verdict verdict-r; findings custody/review-attempt-7/findings'),
            ('owner-started', dict(verdict, by='owner-continue', hold_reason='identical-resubmission'),
             'superseded by owner continue after correction hold (identical-resubmission): review attempt 7 '
             'changes-requested; verdict verdict-r; findings custody/review-attempt-7/findings'),
            ('owner-started', dict(verdict, by='owner-continue', hold_reason='allowance-exhausted', review_episode=None, findings=None),
             'superseded by owner continue after correction hold (allowance-exhausted): review attempt unknown '
             'changes-requested; verdict verdict-r; findings unavailable'),
            ('superseded-by-correction', None, 'superseded by correction; its verdict is not published'),
            ('owner-started', None, 'superseded by owner start-phase'))
        for ending, recorded, said in cases:
            with self.subTest(ending=ending, recorded=recorded):
                rows, outcomes, detail = self.rendered(superseded(ending, recorded))
                self.assertIn('  ' + said, rows)
                self.assertNotIn('  other facts unknown', rows)
                for text in (outcomes, detail):
                    self.assertIn(said, text)
                    self.assertNotIn(model.NO_RECORDED_CAUSE, text)

    def test_a_real_failure_keeps_the_failure_shape(self):
        rows, _, _ = self.rendered(superseded('expired'))
        self.assertIn('  ' + model.NO_RECORDED_CAUSE, rows)
        self.assertIn('  other facts unknown', rows)
        self.assertFalse(any('superseded' in row for row in rows), rows)


class RecordedStoreCut(fixtures.JobManagerCase):
    def test_persisted_ending_projects_correction_without_changing_scheduler_fence(self):
        store = self.store()
        fixtures.admitted_submit(store, fixtures.submission())
        end_episode(store, live_of(store, 'job-a/implementation'), 'superseded-by-correction', 2)
        doc = json.loads(json.dumps(status(store, fixtures.FakeOperations(), observed_at=fixtures.NOW)))
        run = next(one for one in doc['jobs'] if one['job_id'] == 'job-a')
        self.assertEqual(run['stages'][0]['state'], 'exceptional')
        self.assertIsNone(run['stages'][0]['attempt_id'])
        self.assertEqual(model.job_view(doc, run)['headline'], 'WAITING')


class BlinkTransition(blink.Case):
    def test_correction_gap_and_successor_never_paint_failure(self):
        before = observation.document()
        session = self.session(before)
        self.read(session)
        for doc in (gap(), gap(), before):
            self.fed.next = doc
            self.clocks.advance(1)
            self.read(session)
            painted = session.frame(24, 120)
            row = self.row_of(painted, 'job-a')
            self.assertNotIn('FAIL', painted.lines[row])
        self.assertTrue(session.blink_until)


def _name(kind, number):
    return kind + '-' + str(number)


def _released(kind, number, worker):
    return {'episode': number, 'assignment_id': _name(kind, number), 'allocation_state': 'released', 'worker_id': worker}


def _stage(kind, state, ended, live=None, gates=(), allocation=None, **extra):
    """One published stage row of Run job-a: its ended attempts (`ended`: (episode, ending)), its live one, gates."""
    history = [{'episode': number, 'attempt_id': _name(kind, number), 'ended_state': ending, 'ended_at': observation.NOW}
               for number, ending in ended]
    row = {'stage_id': 'job-a/' + kind, 'job_id': 'job-a', 'kind': kind, 'state': state, 'episode': None, 'attempt_id': None,
           'gates': list(gates), 'allocations': [_released(kind, number, 'worker-' + kind) for number, _ in ended]}
    if live is not None:
        history.append({'episode': live, 'attempt_id': _name(kind, live)})
        row.update(episode=live, attempt_id=_name(kind, live))
    if allocation is not None:
        row['allocation'] = dict(_released(kind, live, 'worker-' + kind), allocation_state=allocation)
        row['allocations'].append(row['allocation'])
    row.update(episodes=history, **extra)
    return row


def _snapshot(stages, **run):
    """A published status document holding Run job-a with these stages."""
    run = dict({'job_id': 'job-a', 'submission_id': 'submission-a', 'review_rounds': 2, 'stages': stages}, **run)
    return {'schema': observation.stack.STATUS_SCHEMA, 'observed_at': observation.NOW, 'canonical': True,
            'incarnation': 'publisher', 'jobs': [run],
            'job_rows': [{'job_word': 'ACTIVE', 'observation_state': 'available', 'acting_run': {'job_id': 'job-a', 'reference': 'jobs'}}]}


def _replay_00a():
    """08V: Job 00A's correction handoff as published snapshots, one per step (round 2 of an
    implementation-review Run): (label, document). Every ended attempt keeps its released allocation."""
    stage = _stage

    first = [(1, 'superseded-by-correction')]
    both = first + [(2, 'superseded-by-correction')]
    opened = [{'open': True, 'stage_id': 'job-a/implementation', 'state': 'completed'}]
    shut = [{'open': False, 'stage_id': 'job-a/implementation', 'state': 'queued'}]
    running = {'runtime_id': 'runtime', 'execution_runtime': 'running'}
    impl_done = stage('implementation', 'completed', first, 2, allocation='released')
    steps = [
        ('review running', [impl_done, stage('review', 'answering', first, 2, opened, 'active', runtime=running)]),
        # The poll that read BLOCKED: the reviewer's agent has exited, Baton has not yet recorded its verdict's ending.
        ('review exited, verdict pending', [impl_done, stage('review', 'answering', first, 2, opened, 'released',
                                                             runtime={'runtime_id': 'runtime', 'execution_runtime': 'destroyed'},
                                                             exchange={'state': 'answered', 'terminal': {'ending': 'answered', 'disposition': 'review'}})]),
        ('verdict recorded', [impl_done, stage('review', 'changes-requested', first, 2, opened, 'released')]),
        ('superseded', [stage('implementation', 'exceptional', both), stage('review', 'exceptional', both)]),
        ('correction queued', [stage('implementation', 'queued', both, 3), stage('review', 'blocked', both, 3, shut)]),
        ('correction admitted', [stage('implementation', 'queued', both, 3, allocation='reserved'), stage('review', 'blocked', both, 3, shut)]),
        ('correction running', [stage('implementation', 'running', both, 3, allocation='active', runtime=running),
                                stage('review', 'blocked', both, 3, shut)]),
    ]
    for label, stages in steps:
        yield label, _snapshot(stages)


class CorrectionHandoffNeverReadsBlocked(unittest.TestCase):
    """08V (D54): BLOCKED always with a reason; the correction itself (verdict, supersession, admission)
    reads IN PROGRESS / QUEUED / WAITING / ADMITTED with its reason, and `status` and `job status` give
    one word. An observed agent exit with no recorded refusal is HANDOFF with its sentence (0AN owner ruling)."""

    PENDING = 'correction round 2 pending admission'
    # step: (headline, reason, open admitted attempts, progress cell)
    EXPECTED = {'review running': ('IN PROGRESS', '', 1, 'review/2/2'),
                # 0AN (owner 2026-12-24): an observed agent exit with no recorded refusal is HANDOFF, with its sentence.
                'review exited, verdict pending': ('HANDOFF', 'review: agent exited; recording its hand-in', 1, 'review/2/2'),
                'verdict recorded': ('WAITING', PENDING, 0, 'review/2/2'),
                'superseded': ('WAITING', PENDING, 0, 'review/2/2'),
                'correction queued': ('QUEUED', PENDING, 0, 'review/2/2'),
                'correction admitted': ('ADMITTED', 'job-a/implementation: capacity reserved; offer not yet recorded', 1, 'review/2/2'),
                'correction running': ('IN PROGRESS', '', 1, 'impl/3/2')}

    def test_the_00A_sequence_reads_its_headline_and_reason_at_each_step(self):
        from tools import job_status
        for label, doc in _replay_00a():
            with self.subTest(step=label):
                run = doc['jobs'][0]
                seen = model.job_view(doc, run)
                headline, reason, _, _ = self.EXPECTED[label]
                self.assertEqual((seen['headline'], seen['headline_reason']), (headline, reason))
                # One reader: status --json's run word, `job status` runs[] and the index word agree.
                self.assertEqual(model.shared_job_view(doc, doc['job_rows'][0])['run_word'], seen['headline'])
                self.assertEqual(job_status.run_words(doc, ['job-a'])['job-a'], (seen['headline'], seen['headline_reason']))
                self.assertEqual(model.index_status(doc['job_rows'][0], seen)[0], seen['headline'])
                if headline == 'WAITING':
                    # The index says the transition, not a capacity wait it is not.
                    self.assertEqual(model.index_reason(seen), reason if len(reason) <= 48 else reason[:47] + '…')
                for rendered in observation.views(doc):
                    if headline != 'BLOCKED':
                        self.assertNotIn('BLOCKED', rendered)
                    if reason:
                        self.assertIn(reason, rendered)

    def test_superseded_attempts_are_not_open_and_progress_follows_the_last_finished_phase(self):
        for label, doc in _replay_00a():
            with self.subTest(step=label):
                seen = model.job_view(doc, doc['jobs'][0])
                _, _, open_admitted, cell = self.EXPECTED[label]
                self.assertEqual(seen['open_admitted'], open_admitted)
                self.assertEqual(model.run_progress(doc['jobs'][0]), cell)
                # Each phase's own history still counts every admitted attempt it ran (the viewer's per-phase line).
                for phase, stage in zip(seen['phases'], doc['jobs'][0]['stages']):
                    self.assertEqual(phase['attempt_count'], len(stage['allocations']))

    def test_an_exit_whose_ending_was_refused_still_reads_BLOCKED_with_the_refusal(self):
        _, doc = list(_replay_00a())[1]
        review = doc['jobs'][0]['stages'][1]
        review['deferral'] = [{'act': 'conclude', 'episode': 2, 'attempt_id': 'review-2', 'outstanding': True, 'operation_id': None,
                               'category': 'refused', 'code': 'precondition', 'message': 'custody unsettled',
                               'since': observation.NOW, 'observed': observation.NOW, 'incarnation': 'manager-1'}]
        seen = model.job_view(doc, doc['jobs'][0])
        self.assertEqual(seen['headline'], 'BLOCKED')
        self.assertIn('custody unsettled', seen['headline_reason'])

    def test_an_external_gate_reads_BLOCKED_naming_it_on_every_surface(self):
        doc = observation.document()
        doc['jobs'][0]['stages'][0].update(state='blocked', gates=[{'open': False, 'stage_id': 'other-job/implementation', 'state': 'exceptional'}])
        seen = model.job_view(doc, doc['jobs'][0])
        self.assertEqual((seen['headline'], seen['headline_reason']), ('BLOCKED', 'waiting on other-job/implementation (exceptional)'))
        for rendered in observation.views(doc):
            self.assertIn('waiting on other-job/implementation (exceptional)', rendered)

    def test_no_BLOCKED_headline_is_ever_returned_without_a_reason(self):
        # 08V scan: every `return "BLOCKED", <reason>` in the one headline derivation names a non-empty reason.
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(model))
        returns = [node.value for node in ast.walk(tree) if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple)
                   and node.value.elts and isinstance(node.value.elts[0], ast.Constant) and node.value.elts[0].value == 'BLOCKED']
        self.assertGreaterEqual(len(returns), 4)
        for value in returns:
            reason = value.elts[1]
            self.assertFalse(isinstance(reason, ast.Constant) and not reason.value, ast.unparse(value))

    def test_a_continuation_without_a_review_round_is_not_called_round_0(self):
        for rounds, reason in ((0, 'continuation pending admission'), (3, 'correction round 3 pending admission'), (None, 'correction pending admission')):
            with self.subTest(rounds=rounds):
                self.assertEqual(model.correction_pending({'review_rounds': rounds}), reason)

    def test_an_owner_paced_changes_requested_still_names_the_owner_start(self):
        _, doc = list(_replay_00a())[2]
        doc['jobs'][0].update(mode='MANUAL', lifecycle='open')
        seen = model.job_view(doc, doc['jobs'][0])
        self.assertEqual((seen['headline'], seen['headline_reason']), ('CHANGES REQUESTED', "awaiting the owner's next phase start"))

    def test_between_rounds_the_progress_cell_is_the_phase_that_ended_last(self):
        # An abandoned correction ends the implementation after the review: the implementation shows, not the older review.
        _, doc = list(_replay_00a())[4]
        implementation, review = doc['jobs'][0]['stages']
        implementation['episodes'][1]['ended_at'] = '2026-11-19T18:00:05.000Z'
        self.assertEqual(model.run_progress(doc['jobs'][0]), 'impl/2/2')
        review['episodes'][1]['ended_at'] = '2026-11-19T18:00:09.000Z'
        self.assertEqual(model.run_progress(doc['jobs'][0]), 'review/2/2')


def _replay_00a_round7():
    """08W (D55): Job 00A's implementation -> review handoff of the owner-started round (episode 7) as published
    snapshots, one per step: (label, document). The poll at 2026-12-21T17:28:57Z read FAILED at the second step."""
    ended = [(5, 'superseded-by-correction'), (6, 'owner-started')]
    shut = [{'open': False, 'stage_id': 'job-a/implementation', 'state': 'running'}]
    opened = [{'open': True, 'stage_id': 'job-a/implementation', 'state': 'completed'}]
    running = {'runtime_id': 'runtime', 'execution_runtime': 'running'}
    waiting = _stage('review', 'blocked', ended, 7, shut)
    done = _stage('implementation', 'completed', ended, 7, allocation='released')
    steps = [
        ('implementation running', [_stage('implementation', 'running', ended, 7, allocation='active', runtime=running), waiting]),
        # The FAILED poll: the worker has exited, the manager has not read its answer yet; nothing failed.
        ('implementation exited, answer not read', [_stage('implementation', 'exceptional', ended, 7, allocation='active',
                                                           runtime={'runtime_id': 'runtime', 'execution_runtime': 'quiescent'},
                                                           exchange={'state': 'working'}), waiting]),
        ('implementation answered, ending pending', [_stage('implementation', 'answering', ended, 7, allocation='released',
                                                            runtime={'runtime_id': 'runtime', 'execution_runtime': 'destroyed'},
                                                            exchange={'state': 'answered', 'terminal': {'ending': 'answered', 'disposition': 'completed'}}),
                                                     waiting]),
        ('implementation done, review waiting', [done, _stage('review', 'queued', ended, 7, opened)]),
        ('review admitted', [done, _stage('review', 'queued', ended, 7, opened, 'reserved')]),
        ('review running', [done, _stage('review', 'reviewing', ended, 7, opened, 'active', runtime=running)]),
    ]
    for label, stages in steps:
        yield label, _snapshot(stages, review_rounds=6)


class HandoffNeverReadsFailed(unittest.TestCase):
    """08W (D55): FAILED only for a recorded failure, always with its reason; the implementation -> review handoff
    reads its own word at each step, and every reader says the same one."""

    UNRECORDED = "job-a/implementation: no failure is recorded: this attempt's ending is not recorded yet (runtime quiescent)"
    EXPECTED = {'implementation running': ('IN PROGRESS', ''),
                'implementation exited, answer not read': ('UNKNOWN', UNRECORDED),
                # 0AN (owner 2026-12-24): an observed agent exit whose ending is not recorded yet is HANDOFF with its sentence.
                'implementation answered, ending pending': ('HANDOFF', 'implementation: agent exited; recording its hand-in'),
                'implementation done, review waiting': ('QUEUED', ''),
                'review admitted': ('ADMITTED', 'job-a/review: capacity reserved; offer not yet recorded'),
                'review running': ('IN PROGRESS', '')}

    def test_the_00A_round_7_handoff_reads_its_headline_and_reason_at_each_step(self):
        from tools import job_status
        steps = list(_replay_00a_round7())
        self.assertEqual([label for label, _ in steps], list(self.EXPECTED))
        for label, doc in steps:
            with self.subTest(step=label):
                seen = model.job_view(doc, doc['jobs'][0])
                self.assertEqual((seen['headline'], seen['headline_reason']), self.EXPECTED[label])
                self.assertEqual(model.shared_job_view(doc, doc['job_rows'][0])['run_word'], seen['headline'])
                self.assertEqual(job_status.run_words(doc, ['job-a'])['job-a'], (seen['headline'], seen['headline_reason']))
                self.assertEqual(model.index_status(doc['job_rows'][0], seen)[0], seen['headline'])
                for rendered in observation.views(doc):
                    self.assertNotIn('FAILED', rendered)
                    if seen['headline_reason']:
                        self.assertIn(seen['headline_reason'], rendered)

    def test_a_recorded_failure_at_the_same_step_is_FAILED_with_its_reason(self):
        from tools import job_status
        for fact, reason in (({'result': {'reason': 'provider-failed'}}, 'job-a/implementation: phase failed: provider-failed'),
                             ({'receipts': [{'act': 'conclude', 'state': 'refused'}]}, 'job-a/implementation: cause unknown'),
                             ({'exchange': {'state': 'faulted', 'terminal': {'ending': 'faulted', 'fault_code': 'agent'}}}, 'job-a/implementation: agent fault; cause unknown')):
            with self.subTest(fact=fact):
                _, doc = list(_replay_00a_round7())[1]
                doc['jobs'][0]['stages'][0].update(fact)
                seen = model.job_view(doc, doc['jobs'][0])
                self.assertEqual((seen['headline'], seen['headline_reason']), ('FAILED', reason))
                self.assertEqual(job_status.run_words(doc, ['job-a'])['job-a'], ('FAILED', reason))

    def test_no_FAILED_headline_is_ever_returned_without_a_reason(self):
        # 08W scan, as 08V's for BLOCKED: every `return "FAILED", <reason>` names a non-empty reason.
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(model))
        returns = [node.value for node in ast.walk(tree) if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple)
                   and node.value.elts and isinstance(node.value.elts[0], ast.Constant) and node.value.elts[0].value == 'FAILED']
        self.assertGreaterEqual(len(returns), 2)
        for value in returns:
            reason = value.elts[1]
            self.assertFalse(isinstance(reason, ast.Constant) and not reason.value, ast.unparse(value))
            self.assertFalse(isinstance(reason, ast.BoolOp) and isinstance(reason.values[-1], ast.Constant) and not reason.values[-1].value,
                             ast.unparse(value))


def _held(producer='code', reason='allowance-exhausted'):
    """A correction HOLD record as the manager journals it, its producer stage `producer` (no fixed stage name),
    published on the Run as the projection publishes it (`message`, `commands`)."""
    from baton_v12.job_manager import correction_hold
    held = fixtures.hold_record('job-a', producer=producer, reason=reason)
    return dict(held, message=correction_hold.message(held),
                commands=[dict(action=label, command=line) for label, line in correction_hold.commands(held)])


class CorrectionHoldInEveryReader(unittest.TestCase):
    """08W (D55): a correction HOLD is named with its three exits and their exact commands in status and in
    `job status` runs[].reason; the held stage is the record's, never a fixed name."""

    def held_doc(self, producer):
        ended = [(5, 'superseded-by-correction')]
        doc = _snapshot([_stage(producer, 'completed', ended, 6, allocation='released'),
                         _stage('review', 'changes-requested', ended, 6, [{'open': True, 'stage_id': 'job-a/' + producer, 'state': 'completed'}],
                                'released')], correction_hold=_held(producer))
        doc['jobs'][0]['stages'][0]['kind'] = 'implementation'
        return doc

    def test_the_exits_name_the_held_producer_stage_from_the_record(self):
        from baton_v12.job_manager import correction_hold
        for producer in ('code', 'implementation', 'draft-spec'):
            with self.subTest(producer=producer):
                lines = [line for _, line in correction_hold.commands(_held(producer))]
                self.assertEqual(lines[0], "baton-v12-stack run start-phase job-a --instance '<instance>' --phase " + producer
                                 + " --request-id '<fresh-uuid>' --body '<guidance>'")
                self.assertEqual(lines[1], "baton-v12-stack run thread ruling job-a --instance '<instance>' --body '<revised direction>' "
                                 "--request-id '<fresh-uuid>'")
                # The cancel pins the held Run: replayed after a replacement it never cancels the successor.
                self.assertEqual(lines[2], "baton-v12-stack job cancel 00A --run job-a --instance '<instance>' --reason '<reason>'")
                # Each line is its argv, exactly (07Z).
                import shlex
                self.assertEqual([shlex.split(line)[1:] for line in lines], [words for _, words in correction_hold.exits(_held(producer))])

    def test_status_and_job_status_name_the_hold_and_its_exact_commands(self):
        from tools import job_status
        doc = self.held_doc('code')
        lines = [one['command'] for one in doc['jobs'][0]['correction_hold']['commands']]
        seen = model.job_view(doc, doc['jobs'][0])
        self.assertEqual(seen['headline'], 'DECISION')
        self.assertIn('job-a/code: Correction HOLD: correction-round allowance exhausted; rounds used 5 of 5 (deployment)', seen['headline_reason'])
        self.assertIn('continue one round, revise the direction, or cancel', seen['headline_reason'])
        # Each exit is its own verbatim action, in order -- never one chained shell line.
        actions = model.decision_actions(doc['jobs'][0], seen['phases'])
        self.assertEqual([action['command'] for action in actions], lines)
        self.assertTrue(all(action.get('verbatim') for action in actions))
        self.assertEqual([action['reason'].split(' (exit ', 1)[1].join(('exit ', '')) for action in actions],
                         ['exit 1 of 3: continue one more round)', 'exit 2 of 3: revise the direction (then continue as above))', 'exit 3 of 3: cancel)'])
        self.assertNotIn('--phase implementation', ' '.join(lines))
        word, reason = job_status.run_words(doc, ['job-a'])['job-a']
        self.assertEqual(word, 'DECISION')
        self.assertTrue(reason.startswith(seen['headline_reason']), reason)
        for label, line in zip(('continue one more round', 'revise the direction (then continue as above)', 'cancel'), lines):
            self.assertIn(label + ': ' + line, reason)
        for rendered in observation.views(doc):
            self.assertIn('Correction HOLD', rendered)
            self.assertNotIn('FAILED', rendered)

    def test_a_run_without_a_hold_carries_no_exits(self):
        from tools import job_status
        _, doc = list(_replay_00a())[2]
        self.assertEqual(model.correction_hold_exits(doc['jobs'][0]), [])
        seen = model.job_view(doc, doc['jobs'][0])
        self.assertEqual(job_status.run_words(doc, ['job-a'])['job-a'], (seen['headline'], seen['headline_reason']))

    def test_a_cancellation_retires_the_hold_exits_everywhere(self):
        from tools import job_status
        doc = self.held_doc('code')
        doc['jobs'][0]['cancellation'] = {'trigger': 'owner', 'shutdown': 'pending'}
        seen = model.job_view(doc, doc['jobs'][0])
        self.assertEqual(model.correction_hold_exits(doc['jobs'][0]), [])
        self.assertNotIn('Correction HOLD', seen['headline_reason'])
        word, reason = job_status.run_words(doc, ['job-a'])['job-a']
        self.assertNotIn('start-phase', reason)
        for rendered in observation.views(doc):
            self.assertNotIn('run start-phase job-a', rendered)


class UnrecordedEndingEdges(unittest.TestCase):
    """08W r1: an uncertain runtime records no failure either; a recorded temp-space failure is one."""

    def step(self, **fact):
        _, doc = list(_replay_00a_round7())[1]
        doc['jobs'][0]['stages'][0].update(fact)
        return doc, model.job_view(doc, doc['jobs'][0])

    def test_an_uncertain_runtime_alone_is_not_FAILED(self):
        _, seen = self.step(runtime={'runtime_id': 'runtime', 'execution_runtime': 'uncertain'})
        self.assertEqual((seen['headline'], seen['headline_reason']),
                         ('UNKNOWN', "job-a/implementation: no failure is recorded: this attempt's ending is not recorded yet (runtime uncertain)"))

    def test_a_recorded_temp_space_failure_is_FAILED_with_its_recorded_detail(self):
        _, seen = self.step(temp_space_failure={'source': 'quota', 'detail': 'workspace over 2 GiB', 'fix': 'raise the cap'})
        self.assertEqual((seen['headline'], seen['headline_reason']),
                         ('FAILED', 'job-a/implementation: temp space FAILED (capacity, quota): workspace over 2 GiB'))

    def test_a_recorded_start_failure_under_an_uncertain_runtime_is_FAILED_with_it(self):
        _, seen = self.step(runtime={'runtime_id': 'runtime', 'execution_runtime': 'uncertain'},
                            attempt_diagnostics={'schema': 'baton.v12.attempt-failure-cause/1', 'attempt_id': 'implementation-7',
                                                 'start_failure_recorded': {'known': True, 'value': True}})
        self.assertEqual((seen['headline'], seen['headline_reason']), ('FAILED', 'job-a/implementation: runtime start failed'))
