"""S3 transactional finality checks using real Authority and Run owners.

The installed fixture simulates deployment/provider boundaries. No provider or
engine is invoked. Interpositions order real owner commits, not forged receipts.
"""
import io
from unittest import TestCase, mock
from uuid import uuid4

from baton_v12.contracts import ContractRefusal
from baton_v12.authority import Refusal
from baton_v12.job_manager import admission_drain, episodes, run_replacement, submission, successful_done
from baton_v12.worker_manager import ControlStore
from tests.job_manager import test_run_replacement


class Finality(TestCase):
    def setUp(self):
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        self.control = ControlStore.open_readonly(self.case.fixture.owned['control_store'], incarnation='s3-finality', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(self.control.close)
        self.done_args = dict(operation_id=str(uuid4()), reason='Owner confirms success', actor={key: getattr(self.case.owner, key) for key in ('authority_uuid', 'participant', 'principal', 'uid')})

    def done(self):
        return successful_done.mark(self.store, self.case.authority, self.control, self.case.prior, **self.done_args)

    def test_done_first_refuses_replacement_without_reservation(self):
        done = self.done()
        with self.assertRaisesRegex((ContractRefusal, Refusal), 'final owner disposition|completed Job'):
            self.case.accept(self.case.operands())
        self.assertEqual(run_replacement.reservations(self.store._connection), [])
        self.assertEqual(self.done(), done)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['selected_job_id'], self.case.prior)

    def test_replacement_first_refuses_late_done_and_retains_binding(self):
        operands = self.case.operands()
        binding = self.case.accept(operands)
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            self.done()
        self.assertIsNone(successful_done.receipt_of(self.store, self.case.prior))
        self.assertEqual(self.case.accept(operands), binding)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], self.case.prior)

    def test_replacement_wins_between_completion_observation_and_commit(self):
        transact = self.store.transact
        operands = self.case.operands()
        def interpose(operation, kind, signature, action):
            if kind == successful_done.KIND:
                self.case.accept(operands)
            return transact(operation, kind, signature, action)
        with mock.patch.object(self.store, 'transact', interpose):
            with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
                self.done()
        self.assertIsNone(successful_done.receipt_of(self.store, self.case.prior))
        self.assertIsNotNone(run_replacement.receipt(self.store, operands['operation_id'], run_replacement.BIND))

    def test_completion_wins_between_replacement_validation_and_reservation(self):
        transact = self.store.transact
        def interpose(operation, kind, signature, action):
            if kind == run_replacement.RESERVE:
                self.done()
            return transact(operation, kind, signature, action)
        with mock.patch.object(self.store, 'transact', interpose):
            with self.assertRaisesRegex((ContractRefusal, Refusal), 'final owner disposition|completed Job'):
                self.case.accept(self.case.operands())
        self.assertEqual(run_replacement.reservations(self.store._connection), [])
        self.assertIsNotNone(successful_done.receipt_of(self.store, self.case.prior))


class DispatchIntents(TestCase):
    def setUp(self):
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        stage = submission.stages_of(self.store, self.case.prior)[0]
        self.stage = episodes.attempting(stage, episodes.live_of(self.store, stage['stage_id']))

    def test_replacement_refuses_new_intent_without_journalling_refusal(self):
        self.case.accept(self.case.operands())
        before = self.store._connection.execute('SELECT COUNT(*) FROM operations').fetchone()[0]
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement') as raised:
            admission_drain.begin_effect(self.store, self.stage, 'launch')
        self.assertFalse(raised.exception.durable)
        self.assertEqual(self.store._connection.execute('SELECT COUNT(*) FROM operations').fetchone()[0], before)
        self.assertEqual(admission_drain.pending_effects(self.store), [])

    def test_replacement_wins_immediately_before_intent_commit(self):
        transact = self.store.transact
        def interpose(operation, kind, signature, action):
            if kind == admission_drain.EFFECT_KIND:
                self.case.accept(self.case.operands())
            return transact(operation, kind, signature, action)
        with mock.patch.object(self.store, 'transact', interpose):
            with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
                admission_drain.begin_effect(self.store, self.stage, 'dispatch')
        self.assertEqual(admission_drain.pending_effects(self.store), [])

    def test_unresolved_intent_is_retained_but_replay_cannot_call_again(self):
        intent = admission_drain.begin_effect(self.store, self.stage, 'launch')
        before = dict(self.store.operation_record(intent['operation_id']))
        self.case.accept(self.case.operands())
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            admission_drain.begin_effect(self.store, self.stage, 'launch')
        self.assertEqual(dict(self.store.operation_record(intent['operation_id'])), before)
        self.assertEqual(admission_drain.pending_effects(self.store), [intent])
        self.assertEqual(admission_drain.end_effect(self.store, intent), intent)
        self.assertEqual(admission_drain.end_effect(self.store, intent), intent)
        self.assertEqual(admission_drain.pending_effects(self.store), [])

    def test_nested_admitted_call_and_settlement_survive_racing_replacement(self):
        with admission_drain.effect(self.store, self.stage, 'launch'):
            self.case.accept(self.case.operands())
            with admission_drain.effect(self.store, self.stage, 'launch'):
                self.assertEqual(len(admission_drain.pending_effects(self.store)), 1)
        self.assertEqual(admission_drain.pending_effects(self.store), [])
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            admission_drain.begin_effect(self.store, self.stage, 'launch')

    def test_failed_admitted_call_stays_pending_and_other_run_progresses(self):
        with self.assertRaisesRegex(RuntimeError, 'uncertain'):
            with admission_drain.effect(self.store, self.stage, 'launch'):
                self.case.accept(self.case.operands())
                raise RuntimeError('uncertain external call')
        pending = admission_drain.pending_effects(self.store)
        self.assertEqual(len(pending), 1)
        # This owner takes a stage identity, not a runtime fixture. A separate
        # Run's journal remains available; no instance-wide stop is synthesized.
        other = dict(self.stage, job_id=str(uuid4()), attempt_id='other-attempt')
        with admission_drain.effect(self.store, other, 'launch'):
            self.assertEqual(len(admission_drain.pending_effects(self.store)), 2)
        self.assertEqual(admission_drain.pending_effects(self.store), pending)


class Successor(TestCase):
    def setUp(self):
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        self.control = ControlStore.open_readonly(self.case.fixture.owned['control_store'], incarnation='s3-successor', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(self.control.close)

    def test_admission_transfer_and_restart_keep_exact_frozen_inputs(self):
        from baton_v12.job_manager import creation, scheduler, work_dependencies
        binding = self.case.accept(self.case.operands(retained=None))
        with self.assertRaisesRegex(ContractRefusal, 'acting-Run'):
            scheduler.require_run_dispatch(self.store, binding['job_id'])
        before = creation.job_task_of(self.store, self.case.prior)
        results = scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(results[0]['holds'], [])
        runs = self.case.authority.job_runs(self.case.work)
        self.assertEqual(runs['acting_job_id'], binding['job_id'])
        self.assertEqual(creation.job_task_of(self.store, binding['job_id']), before)
        self.assertEqual(creation.resolution_of(self.store, binding['job_id']), run_replacement.receipt(self.store, binding['operation_id'], run_replacement.RESERVE)['resolution'])
        scheduler.require_run_dispatch(self.store, binding['job_id'])
        work_dependencies.refresh(self.store, self.case.authority)
        work_dependencies.require_ready(self.store, binding['job_id'])
        self.assertEqual(scheduler.resume_replacements(self.store, self.case.authority, self.control), [])
        self.assertEqual(self.case.fixture.start(), self.case.first)

    def test_uncertain_old_dispatch_holds_then_exact_end_allows_transfer(self):
        from baton_v12.job_manager import scheduler
        stage = submission.stages_of(self.store, self.case.prior)[0]
        stage = episodes.attempting(stage, episodes.live_of(self.store, stage['stage_id']))
        intent = admission_drain.begin_effect(self.store, stage, 'launch')
        binding = self.case.accept(self.case.operands(retained=None))
        result = scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(result[0]['holds'][0]['identity'], intent['operation_id'])
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], self.case.prior)
        self.assertEqual(submission.stages_of(self.store, binding['job_id']), [])
        admission_drain.end_effect(self.store, intent)
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], binding['job_id'])


class SuccessorName(TestCase):
    """04R (owner ruling 2026-12-15): after replace-run the Job's row shows
    the Job's (Work's) current captured name, whichever Run is acting; it read
    'Unnamed (<successor Run id>)' because the successor journals no creation
    receipt and the row took the Run's name. Real stores and owners."""
    setUp = Successor.setUp

    def document(self):
        from baton_v12.job_manager import read_status
        return read_status(self.case.fixture.owned['job_store'], authority_uuid=self.store.authority_uuid,
                           incarnation='04R-reader', clock=lambda: '2026-09-02T00:00:00.000Z',
                           authority_store=self.case.fixture.owned['authority_store'])

    def test_a_replaced_jobs_rows_show_the_jobs_captured_name(self):
        from baton_v12.job_manager import creation, project_views, scheduler
        binding = self.case.accept(self.case.operands(retained=None))
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        successor = binding['job_id']
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], successor)
        self.assertIsNone(creation.display_name_of(self.store, successor))  # the cause: no receipt of its own
        document = self.document()
        work = next(one for one in document['works'] if one['work_id'] == self.case.work)
        name = work['display_name']
        self.assertTrue(name.strip())
        self.assertNotEqual(creation.display_name_of(self.store, self.case.prior), name)  # Run and Job names differ
        for run_id in (successor, self.case.prior):
            run = next(one for one in document['jobs'] if one['job_id'] == run_id)
            self.assertEqual(project_views.labels(document, run)['job_name'], name)

    def test_a_job_with_no_name_keeps_the_unnamed_fallback(self):
        from baton_v12.job_manager import project_views, scheduler
        binding = self.case.accept(self.case.operands(retained=None))
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        successor = binding['job_id']
        document = self.document()
        unnamed = dict(document, jobs=[dict(one, display_name=None) for one in document['jobs']],
                       works=[dict(one, display_name=None) for one in document.get('works', [])])
        run = next(one for one in unnamed['jobs'] if one['job_id'] == successor)
        self.assertEqual(project_views.labels(unnamed, run)['job_name'], 'Unnamed (' + successor + ')')


class RunLines(TestCase):
    def test_successors_have_distinct_lines_and_original_replay_is_unchanged(self):
        from tests.manager import test_review_cycles as fixture
        from baton_v12.worker_manager import review_cycles, source_boundary, owner_phase_start
        case = fixture.ReviewCycles('runTest')
        case.setUp()
        self.addCleanup(case.tearDown)
        first = case.line()
        from baton_v12.worker_manager import schema
        connection = case.store._connection
        original_operations = [tuple(row) for row in connection.execute('SELECT * FROM operations ORDER BY rowid')]
        definition = schema.SCHEMA[schema.SCHEMA.index('CREATE TABLE review_lines ('):]
        definition = definition[:definition.index(') STRICT;') + len(') STRICT;')]
        definition = definition.replace('    run_id              TEXT,\n', '').replace('UNIQUE (authority_uuid, work_id, run_id)', 'UNIQUE (authority_uuid, work_id)')
        columns = ','.join(row[1] for row in connection.execute('PRAGMA table_info(review_lines)') if row[1] != 'run_id')
        connection.execute('PRAGMA foreign_keys=OFF')
        connection.execute('BEGIN IMMEDIATE')
        connection.execute(definition.replace('CREATE TABLE review_lines (', 'CREATE TABLE legacy_lines ('))
        connection.execute('INSERT INTO legacy_lines (' + columns + ') SELECT ' + columns + ' FROM review_lines')
        connection.execute('DROP TABLE review_lines')
        connection.execute('ALTER TABLE legacy_lines RENAME TO review_lines')
        connection.execute('COMMIT')
        connection.execute('PRAGMA foreign_keys=ON')
        self.assertEqual(review_cycles.line_of(case.store, first['line_id'])['line_id'], first['line_id'])
        second = review_cycles.create_line(case.store, source=source_boundary.nominate_source(case.source), declared_base=fixture.BASE,
            profile=case.profile, authority_uuid=fixture.AUTHORITY, work_id=fixture.WORK, run_id=str(uuid4()))
        self.assertNotEqual(first['line_id'], second['line_id'])
        self.assertNotEqual(review_cycles.line_of(case.store, first['line_id'])['line_path'], review_cycles.line_of(case.store, second['line_id'])['line_path'])
        self.assertEqual(case.line(), first)
        self.assertEqual([tuple(row) for row in connection.execute('SELECT * FROM operations ORDER BY rowid')][:len(original_operations)], original_operations)
        self.assertIsNone(connection.execute('PRAGMA foreign_key_check').fetchone())
        self.assertIsNone(owner_phase_start.inspect(case.store, authority_uuid=fixture.AUTHORITY, work_id=fixture.WORK,
            attempt_ids=[], line_id=review_cycles.line_identity(fixture.AUTHORITY, fixture.WORK, run_id=str(uuid4()))))
        self.assertEqual(owner_phase_start.inspect(case.store, authority_uuid=fixture.AUTHORITY, work_id=fixture.WORK,
            attempt_ids=[], line_id=first['line_id'])['line_id'], first['line_id'])


class JoinedDispatch(TestCase):
    def test_live_predecessor_settles_before_one_successor_and_fresh_review(self):
        self.joined()

    def test_retained_candidate_keeps_original_base_and_producer_in_separate_line(self):
        self.joined(retained=True)

    def test_retained_candidate_launches_when_predecessor_line_head_moved_past_checkpoint(self):
        # 03I: a released producer's unverified commit past the frozen
        # checkpoint leaves the predecessor's HEAD elsewhere; the successor
        # still materializes the exact retained checkpoint.
        self.joined(retained=True, moved=True)

    def test_prior_review_round_survives_replacement(self):
        self.joined(correction=True)

    def test_drain_accepts_replacement_but_resume_is_required_for_first_launch(self):
        self.joined(draining=True)

    def joined(self, retained=False, correction=False, draining=False, moved=False):
        from tests.tools.test_parked_work_nomination import JoinedNomination
        from baton_v12.job_manager import creation, templates, scheduler
        from baton_v12.worker_manager import review_cycles
        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        old = case.driven(held, case.job)
        from baton_v12.job_manager import job_control
        carried = None
        if retained:
            # Deterministic checkpoint-profile boundary; all custody owners are real.
            case.profile_seam.head_of = lambda path: f'{0xbad:040x}' if moved else case.profile_seam.held[case.profile_seam.current_revision]['head']
            carried = dict(head=f'{1:040x}', tree=f'{101:040x}', producing_attempt=old['attempt_id'])
        if correction:
            self.assertEqual(case.turn(held, 'implementation', old['attempt_id'], case.job), 0)
            prior_review = case.driven(held, case.job, kind='review')
            reviewer = case.worker_of(held['composed'], 'review')
            attachment = review_cycles.review_for_attempt(held['control'], attempt_id=prior_review['attempt_id'], generation=reviewer.stage.deployment.generation_of(prior_review['attempt_id']))
            checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
            case._judging = case.reviewing_agent(checkpoint['evidence'], verdict='changes-requested')
            self.assertEqual(case.turn(held, 'review', prior_review['attempt_id'], case.job), 0)
            case._judging = None
            old = case.driven(held, case.job)
            self.assertEqual(job_control.rounds_used_in(held['jobs']._connection, case.job), 1)
        previous_starts = len(case.engine.starts)
        original = creation.resolution_of(held['jobs'], case.job)
        request = templates._request_of(original)
        successor = str(uuid4())
        request['task'] = dict(request['task'], job_id=successor, submission_id='replacement-' + successor)
        resolved = templates.resolve(request, configuration=templates._configuration_of(original))
        drain = admission_drain.drain_admissions(held['jobs'], case.owner, operation_id='s3-drain', instance_id=case.owned['root'], reason='Hold first dispatch') if draining else None
        binding = run_replacement.replace_run(held['jobs'], held['composed'].authority, case.owner,
            operation_id=str(uuid4()), instance_id=case.owned['root'], work_id=first['work_id'], expect_run=case.job,
            expect_revision=1, reason='Fresh execution of unchanged objective', resolution=resolved,
            source=creation.project_source_of(held['jobs'], case.job), retained=carried)
        case.ticked(held, rounds=2)
        self.assertEqual(len(case.engine.starts), previous_starts)
        self.assertEqual(held['composed'].authority.job_runs(first['work_id'])['acting_job_id'], case.job)
        self.assertEqual(case.turn(held, 'implementation', old['attempt_id'], case.job), 0)
        if draining:
            case.ticked(held, rounds=3)
            self.assertEqual(len(case.engine.starts), previous_starts)
            self.assertFalse(any(one['stage_id'].startswith(successor) for one in scheduler.allocation_rows(held['jobs'])))
            admission_drain.resume_admissions(held['jobs'], case.owner, operation_id='s3-resume', instance_id=case.owned['root'], epoch=drain['epoch'])
        new = case.driven(held, successor)
        self.assertEqual(len(case.engine.starts), previous_starts + 1)
        self.assertEqual(held['composed'].authority.job_runs(first['work_id'])['acting_job_id'], successor)
        old_line = held['composed'].deployment.line_for(case.job)
        new_line = held['composed'].deployment.line_for(successor)
        self.assertNotEqual(old_line['line_id'], new_line['line_id'])
        self.assertNotEqual(old_line['line_path'], new_line['line_path'])
        if retained:
            import json
            record = held['control'].operation_record('review-line.run-input-measured:' + new_line['line_id'])
            measured = json.loads(record['result'])
            self.assertEqual(measured['retained'], carried)
            self.assertEqual(measured['evidence']['base'], binding['original_review_base'])
            self.assertEqual(measured['evidence']['head'], carried['head'])
            self.assertEqual(new_line['revision'], 0)  # input is not an accepted checkpoint
        self.assertEqual(job_control.rounds_used_in(held['jobs']._connection, successor), 1 if correction else 0)
        if correction:
            from baton_v12.job_manager import worker_inbox
            history = worker_inbox.read(held['jobs'], held['composed'].authority, successor)['entries']
            reviews = [entry for entry in history if entry['kind'] == 'review-history']
            self.assertEqual(len(reviews), 1)
            self.assertIn('changes-requested', reviews[0]['body'])
            self.assertIn('the scripted reviewer read the frozen line', reviews[0]['body'])
            self.assertIn(prior_review['attempt_id'], reviews[0]['body'])
        self.assertEqual(case.turn(held, 'implementation', new['attempt_id'], successor), 0)
        review = case.driven(held, successor, kind='review')
        reviewer = case.worker_of(held['composed'], 'review')
        attachment = review_cycles.review_for_attempt(held['control'], attempt_id=review['attempt_id'],
            generation=reviewer.stage.deployment.generation_of(review['attempt_id']))
        checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
        case._judging = case.reviewing_agent(checkpoint['evidence'], verdict='accepted')
        self.assertEqual(case.turn(held, 'review', review['attempt_id'], successor), 0)
        case.driven(held, successor, kind='review', want='completed')
        self.assertEqual(len(case.engine.starts), previous_starts + 2)
        allocations = scheduler.allocation_rows(held['jobs'])
        self.assertEqual(len([one for one in allocations if one['stage_id'].startswith(successor)]), 2)
        self.assertEqual(len({one['canonical_principal'] for one in allocations if one['stage_id'].startswith(successor)}), 2)
        self.assertIsNone(successful_done.receipt_of(held['jobs'], case.job))
        self.assertEqual(binding['predecessor'], case.job)
        if not retained and not draining:
            from baton_v12.job_manager import job_integration
            from tests.job_manager import test_job_integration as proof_fixture
            request = templates._request_of(creation.resolution_of(held['jobs'], successor))
            request['task'] = dict(request['task'], job_id=str(uuid4()), submission_id='replacement-' + str(uuid4()))
            resolved = templates.resolve(request, configuration=templates._configuration_of(original))
            def replace_again():
                return run_replacement.replace_run(held['jobs'], held['composed'].authority, case.owner,
                    operation_id=str(uuid4()), instance_id=case.owned['root'], work_id=first['work_id'], expect_run=successor,
                    expect_revision=2, reason='Another fresh execution', resolution=resolved,
                    source=creation.project_source_of(held['jobs'], successor))
            def integrate():
                return job_integration.record(held['jobs'], successor, candidate=checkpoint['evidence']['head'],
                    target=dict(commit='d' * 40, tree=checkpoint['evidence']['tree']),
                    actor=dict(participant=case.owner.participant, principal=case.owner.principal),
                    operations=held['composed'], control=held['control'], adapter=proof_fixture.ExactTreeTestAdapter())
            if correction:
                # Replacement wins after proof/observation but before the real
                # integration owner commits. The provider/profile are simulated;
                # accepted_candidate and the committing owners are not patched.
                transact = held['jobs'].transact
                def interpose(operation, kind, signature, action):
                    if kind == job_integration.KIND:
                        replace_again()
                    return transact(operation, kind, signature, action)
                with mock.patch.object(held['jobs'], 'transact', interpose):
                    with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
                        integrate()
                self.assertIsNone(job_integration.receipt_of(held['jobs'], successor))
            else:
                integrated = integrate()
                with self.assertRaisesRegex((ContractRefusal, Refusal), 'final owner disposition|completed Job'):
                    replace_again()
                self.assertEqual(integrate(), integrated)


class PrelaunchCancellation(TestCase):
    """Work 030 (b): a Run whose acting attempt was refused in preparation,
    before its runtime started, is cancelled to a terminal settlement and a
    new Run for the same Job is admitted and launched. Real owners; the
    provider and engine are the fixture's deterministic simulations."""

    def prelaunch_refused(self):
        from tests.tools.test_parked_work_nomination import JoinedNomination
        from tools import single_worker
        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        actual = single_worker.layout_delivery
        def refuse_implementation(given, group):
            if given.get('launch_role') == 'implementation':
                raise ContractRefusal('policy', 'denied', 'fixture credential registry mode refusal')
            return actual(given, group)
        with mock.patch.object(single_worker, 'layout_delivery', side_effect=refuse_implementation):
            case.driven(held, case.job, want='exceptional')
        failed = episodes.live_of(held['jobs'], case.job + '/implementation')['attempt_id']
        return case, held, first, failed

    def test_cancel_completes_and_a_new_run_is_admitted(self):
        from baton_v12.job_manager import cancellation, creation, scheduler, templates
        from baton_v12.worker_manager import attempts
        case, held, first, failed = self.prelaunch_refused()
        self.assertEqual(scheduler.allocation_of(held['jobs'], failed)['release_reason'], 'launch-failed-before-runtime')
        starts = len(case.engine.starts)
        cancellation.request(held['jobs'], job_id=case.job, reason='Owner cancels the pre-launch failure')
        case.ticked(held, rounds=3)
        runtime = attempts.attempt_runtime_of(held['control'], failed)
        self.assertEqual((runtime['runtime_id'], runtime['execution_runtime'], runtime['cleanup']), (None, 'destroyed', 'complete'))
        self.assertTrue(attempts.provider_home_cessation_of(held['control'], failed)['ended_before_start'])
        report = cancellation.report(held['jobs'], case.job, observed_of=lambda entry: cancellation.observed_from(held['control'], entry['attempt']['attempt_id']), now='2099-01-01T00:00:00.000Z')
        target = next(one for one in report['targets'] if one['attempt_id'] == failed)
        self.assertEqual((target['state'], target['cleanup']), ('ceased', 'complete'))
        self.assertEqual(report['shutdown'], 'complete')
        work = held['composed'].authority.project_work(first['work_id'])
        self.assertEqual((work['status'], work['phase'], work['gate']), ('open', 'queued', None))
        # Idempotent: further passes and an exact replay change nothing.
        case.ticked(held, rounds=2)
        self.assertEqual(attempts.attempt_runtime_of(held['control'], failed), runtime)
        stage = episodes.attempting(submission.stages_of(held['jobs'], case.job)[0], episodes.live_of(held['jobs'], case.job + '/implementation'))
        replayed = held['composed'].settle_unstarted_attempt(stage)
        self.assertEqual(held['composed'].settle_unstarted_attempt(stage), replayed)
        self.assertTrue(replayed['ended_before_start'])
        self.assertEqual(replayed['discharge']['gate'], 'runtime-quiescence:' + str(runtime['assignment']['generation']))
        self.assertEqual(admission_drain.pending_effects(held['jobs']), [])
        # W386766: the recorded pre-launch failure keeps reading as failed;
        # the completed cancellation is reported beside it.
        self.assertEqual(case.states(held, case.job)['implementation'], 'exceptional')
        original = creation.resolution_of(held['jobs'], case.job)
        request = templates._request_of(original)
        successor = str(uuid4())
        request['task'] = dict(request['task'], job_id=successor, submission_id='replacement-' + successor)
        resolved = templates.resolve(request, configuration=templates._configuration_of(original))
        run_replacement.replace_run(held['jobs'], held['composed'].authority, case.owner,
            operation_id=str(uuid4()), instance_id=case.owned['root'], work_id=first['work_id'], expect_run=case.job,
            expect_revision=1, reason='New Run after the cancelled pre-launch failure', resolution=resolved,
            source=creation.project_source_of(held['jobs'], case.job))
        new = case.driven(held, successor)
        self.assertEqual(held['composed'].authority.job_runs(first['work_id'])['acting_job_id'], successor)
        self.assertEqual(len(case.engine.starts), starts + 1)
        self.assertNotEqual(new['attempt_id'], failed)


class CancelledBeforeAdmission(TestCase):
    """09G (PushCoin 00P): a Run whose admission was refused (its frozen tier
    carried by no worker) and then cancelled is replaceable. The refused admit
    call left its intent in flight and no runtime will ever end it; the
    complete cancellation is its settlement. Real owners; the refusal is a
    simulated ContractRefusal at the admission boundary (`manager._perform`),
    the provider and engine the fixture's deterministic simulations."""

    REFUSAL = 'fixture: no implementation worker carrying the frozen profile is of tier 1 (tiers present: 2)'

    def admission_refused(self):
        from baton_v12.job_manager import manager
        from tests.tools.test_parked_work_nomination import JoinedNomination
        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        actual = manager._perform
        def refuse(operations, act, stage, job):
            if act == 'admit' and stage['job_id'] == case.job:
                raise ContractRefusal('refused', 'precondition', self.REFUSAL)
            return actual(operations, act, stage, job)
        with mock.patch.object(manager, '_perform', refuse):
            case.ticked(held, rounds=3)
        intent, = admission_drain.pending_effects(held['jobs'])
        self.assertEqual((intent['action'], intent['job_id']), ('admit', case.job))
        self.assertEqual(case.engine.starts, [])
        return case, held, first, intent

    def dispatch_holds(self, held, case, first):
        return [hold for hold in PrelaunchReviewCancellation.barrier(self, held, first, case) if hold['kind'] == 'dispatch intent requires reconciliation']

    def test_cancel_before_admission_ends_the_admit_intent_and_replace_run_launches(self):
        from baton_v12.job_manager import cancellation
        case, held, first, intent = self.admission_refused()
        request_id = str(uuid4())
        # Before the cancel the Run is live, as PushCoin's first try was.
        with self.assertRaises(ContractRefusal) as refused:
            ReplaceRunCommand.command(self, case, request_id=request_id)
        self.assertEqual(refused.exception.message, 'Run ' + case.job + ' is live: phase implementation is queued; replace-run needs an ended Run')
        cancellation.request(held['jobs'], job_id=case.job, reason='no implementation worker at cost tier 1')
        report = admission_drain.cancellation_report(held['jobs'], case.job, admission_drain.observer(held['control']))
        self.assertEqual(report['shutdown'], 'complete')
        self.assertIn(('retired-before-admission', intent['attempt_id']), [(one['state'], one['attempt_id']) for one in report['targets']])
        # The barrier no longer waits on it even before a tick ends it (a Run
        # already in this state when the upgrade lands is replaceable at once).
        self.assertTrue(admission_drain.failed_before_runtime(held['jobs'], intent, held['control']))
        self.assertEqual(self.dispatch_holds(held, case, first), [])
        # The serving tick ends it with the shared durable end record, once.
        case.ticked(held, rounds=2)
        self.assertEqual(admission_drain.pending_effects(held['jobs']), [])
        ended = held['jobs'].operation_record(admission_drain.END_KIND + intent['operation_id'][len(admission_drain.EFFECT_KIND):])
        self.assertEqual(ended['state'], 'committed')
        self.assertEqual(admission_drain.settle_failed_launches(held['jobs'], held['control'])['ended'], [])
        # The same request id, refused while live, now succeeds and replays.
        answer = ReplaceRunCommand.command(self, case, request_id=request_id)
        replayed = ReplaceRunCommand.command(self, case, request_id=request_id)
        self.assertEqual(replayed['run_id'], answer['run_id'])
        ReplaceRunCommand.launched(self, case, held, first, answer, intent['attempt_id'])
        self.assertEqual(admission_drain.pending_effects(held['jobs']), [])

    def test_an_interrupted_settling_tick_is_idempotent(self):
        from baton_v12.job_manager import cancellation
        case, held, first, intent = self.admission_refused()
        cancellation.request(held['jobs'], job_id=case.job, reason='no implementation worker at cost tier 1')
        # Interrupted before the intent ended: still pending, never waited on.
        with mock.patch.object(admission_drain, 'end_effect', side_effect=RuntimeError('simulated stop before the end commits')):
            with self.assertRaisesRegex(RuntimeError, 'simulated stop'):
                admission_drain.settle_failed_launches(held['jobs'], held['control'])
        self.assertEqual(admission_drain.pending_effects(held['jobs']), [intent])
        self.assertEqual(self.dispatch_holds(held, case, first), [])
        # Interrupted after the intent ended: the next pass ends nothing more.
        ended = admission_drain.settle_failed_launches(held['jobs'], held['control'])
        self.assertEqual(ended, dict(ended=[intent], refused=[]))
        self.assertEqual(admission_drain.settle_failed_launches(held['jobs'], held['control']), dict(ended=[], refused=[]))
        self.assertEqual(admission_drain.end_effect(held['jobs'], intent), intent)
        before = held['jobs']._connection.execute('SELECT COUNT(*) FROM operations WHERE kind=?', (admission_drain.END_KIND,)).fetchone()[0]
        case.ticked(held, rounds=2)
        self.assertEqual(held['jobs']._connection.execute('SELECT COUNT(*) FROM operations WHERE kind=?', (admission_drain.END_KIND,)).fetchone()[0], before)
        self.assertEqual(admission_drain.pending_effects(held['jobs']), [])
        ReplaceRunCommand.command(self, case)

    def test_a_started_runtime_still_holds_until_its_ending(self):
        from baton_v12.job_manager import cancellation
        case, held, first, _refused = self.admission_refused()
        live = case.driven(held, case.job)
        stage = episodes.attempting(submission.stages_of(held['jobs'], case.job)[0], episodes.live_of(held['jobs'], case.job + '/implementation'))
        self.assertEqual(stage['attempt_id'], live['attempt_id'])
        # An admit call of the started attempt whose reply was lost.
        intent = admission_drain.begin_effect(held['jobs'], stage, 'admit')
        cancellation.request(held['jobs'], job_id=case.job, reason='Owner cancels a started Run')
        report = admission_drain.cancellation_report(held['jobs'], case.job, admission_drain.observer(held['control']))
        self.assertNotEqual(report['shutdown'], 'complete')
        self.assertFalse(admission_drain.failed_before_runtime(held['jobs'], intent, held['control']))
        self.assertEqual(admission_drain.settle_failed_launches(held['jobs'], held['control'])['ended'], [])
        self.assertIn(intent, admission_drain.pending_effects(held['jobs']))
        self.assertIn(dict(kind='dispatch intent requires reconciliation', identity=intent['operation_id']), self.dispatch_holds(held, case, first))
        with self.assertRaisesRegex(ContractRefusal, 'cancellation cleanup is outstanding'):
            ReplaceRunCommand.command(self, case)

    def test_a_fenced_unstarted_attempt_whose_cleanup_completed_is_over(self):
        """Review r1 EDGE 1: a fenced never-started attempt reads `ceased` once
        its cleanup completes; an admit intent left behind (a settlement
        interrupted before it ended the intent) is still over by the fence
        order and the runtime owner's `ended_before_start`."""
        from baton_v12.job_manager import cancellation
        from baton_v12.worker_manager import attempts
        case, held, first, failed = ReplaceRunCommand.cancelled_run(self)
        report = admission_drain.cancellation_report(held['jobs'], case.job, admission_drain.observer(held['control']))
        target = next(one for one in report['targets'] if one['attempt_id'] == failed)
        self.assertEqual((report['shutdown'], target['state']), ('complete', 'ceased'))
        self.assertIn(cancellation.FENCE_UNSTARTED, [one['effect'] for one in target['orders']])
        self.assertTrue(attempts.ended_before_start(held['control'], failed))
        stage = episodes.attempting(submission.stages_of(held['jobs'], case.job)[0], episodes.live_of(held['jobs'], case.job + '/implementation'))
        intent = admission_drain.begin_effect(held['jobs'], stage, 'admit')
        self.assertTrue(admission_drain.failed_before_runtime(held['jobs'], intent, held['control']))
        self.assertEqual(self.dispatch_holds(held, case, first), [])
        case.ticked(held, rounds=2)
        self.assertEqual(admission_drain.pending_effects(held['jobs']), [])
        ReplaceRunCommand.command(self, case)


class SnapshotBoundary(TestCase):
    setUp = Successor.setUp

    # This is a focused boundary reproduction. The assertion is the required
    # inherited independence contract, not permission to change snapshot scope.
    def test_scoped_snapshot_preserves_predecessor_producer_exclusions(self):
        from baton_v12.job_manager import scheduler, work_dependencies, read_snapshot
        rows = submission.stages_of(self.store, self.case.prior)
        producer = next(row for row in rows if row['kind'] == 'implementation')
        reviewer = next(row for row in rows if row['kind'] == 'review')
        workers = [dict(worker_id=name, lane=lane, participant='baton.' + name,
                        profile_name=stage['profile_name'], profile_digest=stage['profile_digest'], eligible_kinds=[stage['kind']])
                   for name, lane, stage in [('impl-a', 'implementation', producer), ('impl-b', 'implementation', producer), ('review-a', 'review', reviewer)]]
        pool = dict(schema=scheduler.ORDINARY_POOL_SCHEMA, variant='s3-snapshot', separation_class='provider-diverse', workers=workers)
        scheduler.activate_pool(self.store, pool, {one['participant']: 'principal:' + one['worker_id'] for one in workers})
        work_dependencies.refresh(self.store, self.case.authority)
        old = episodes.attempting(producer, episodes.live_of(self.store, producer['stage_id']))
        allocation = scheduler.reserve(self.store, old)
        self.assertEqual(allocation['worker_id'], 'impl-a')
        scheduler.release(self.store, old['attempt_id'], 'declined')
        binding = self.case.accept(self.case.operands(retained=None))
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        work_dependencies.refresh(self.store, self.case.authority)
        successor_rows = submission.stages_of(self.store, binding['job_id'])
        successor_producer = next(row for row in successor_rows if row['kind'] == 'implementation')
        successor_producer = episodes.attempting(successor_producer, episodes.live_of(self.store, successor_producer['stage_id']))
        scheduler.reserve(self.store, successor_producer, excluded={'worker_ids': ['impl-a']})
        successor_review = next(row for row in successor_rows if row['kind'] == 'review')
        live = scheduler._exclusions(self.store._connection, successor_review, None)
        scoped = read_snapshot.load(self.store, job_ids=[binding['job_id']])
        detached = scheduler._exclusions(scoped._connection, successor_review, None)
        self.assertIn('impl-a', live[0])
        self.assertIn('impl-b', live[0])
        self.assertEqual(detached, live, 'a scoped successor read must retain all carried-producer independence facts')


class HistoryAndDependencies(TestCase):
    setUp = Successor.setUp

    def assert_authority_snapshot(self):
        from baton_v12.authority.read_snapshot import load
        from baton_v12.authority import run_selection
        authority = self.case.authority
        detached = load(authority)
        self.assertEqual(detached.job_runs(self.case.work), authority.job_runs(self.case.work))
        for reader in (run_selection.first_selection, run_selection.original_entry):
            self.assertEqual(reader(detached._core._store._db, self.case.work), reader(authority._core._store._db, self.case.work))
        return detached

    def test_original_and_pending_selection_match_detached_authority(self):
        from baton_v12.job_manager import scheduler
        original = self.assert_authority_snapshot().job_runs(self.case.work)
        self.assertEqual(original['selected_job_id'], self.case.prior)
        binding = self.case.accept(self.case.operands(retained=None))
        pending = self.assert_authority_snapshot().job_runs(self.case.work)
        self.assertEqual(pending['selected_job_id'], binding['job_id'])
        self.assertEqual(pending['acting_job_id'], self.case.prior)
        self.assertIsNone(pending['satisfying_job_id'])
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        acting = self.assert_authority_snapshot().job_runs(self.case.work)
        self.assertEqual(acting['acting_job_id'], binding['job_id'])
        self.assertEqual(original['first_selection'], acting['first_selection'])

    def test_inherited_rulings_keep_identity_and_late_entries_remain_visible(self):
        from baton_v12.job_manager import main_thread, worker_inbox, scheduler
        actor = {key: getattr(self.case.owner, key) for key in ('authority_uuid', 'participant', 'principal', 'uid')}
        ruling = main_thread.ruling(self.store, self.case.authority, self.case.prior, 'Keep the original acceptance', actor=actor, operation_id='original-ruling')
        binding = self.case.accept(self.case.operands(retained=None))
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        page = worker_inbox.read(self.store, self.case.authority, binding['job_id'])
        self.assertEqual([entry['message_id'] for entry in page['entries']], [ruling['message_id']])
        self.assertEqual(page['entries'][0]['kind'], main_thread.RULING)
        note = main_thread.note(self.store, self.case.authority, self.case.prior, 'Retained unresolved finding', actor=actor, operation_id='late-note')
        later = worker_inbox.read(self.store, self.case.authority, binding['job_id'], after=page['last_sequence'])
        self.assertEqual([entry['message_id'] for entry in later['entries']], [note['message_id']])
        self.assertEqual(worker_inbox.read(self.store, self.case.authority, binding['job_id'], after=later['last_sequence'])['entries'], [])

    def test_successor_done_satisfies_item_edge_once_and_stale_run_never_does(self):
        from baton_v12.job_manager import scheduler, work_dependencies
        fixture = self.case.fixture
        edge = self.case.authority.add_prerequisite(self.case.owner, work_id=fixture.captures[0]['work_id'], requires=self.case.work, operation_id=str(uuid4()))
        binding = self.case.accept(self.case.operands(retained=None))
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertFalse(work_dependencies.evaluate(self.store, self.case.authority, fixture.captures[0]['work_id'])['ready'])
        actor = {key: getattr(self.case.owner, key) for key in ('authority_uuid', 'participant', 'principal', 'uid')}
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            successful_done.mark(self.store, self.case.authority, self.control, self.case.prior, operation_id=str(uuid4()), reason='Late old completion', actor=actor)
        operation = str(uuid4())
        done = successful_done.mark(self.store, self.case.authority, self.control, binding['job_id'], operation_id=operation, reason='Owner confirms successor', actor=actor)
        self.assertEqual(successful_done.mark(self.store, self.case.authority, self.control, binding['job_id'], operation_id=operation, reason='Owner confirms successor', actor=actor), done)
        state = self.case.authority.job_runs(self.case.work)
        self.assertEqual(state['satisfying_job_id'], binding['job_id'])
        self.assertEqual(state['done_receipt'], done)
        detached = self.assert_authority_snapshot()
        ready = work_dependencies.evaluate(self.store, self.case.authority, fixture.captures[0]['work_id'])
        self.assertTrue(ready['ready'])
        self.assertEqual(work_dependencies.evaluate(self.store, detached, fixture.captures[0]['work_id']), ready)
        self.assertEqual(ready['prerequisites'][0]['edge_id'], edge['edge_id'])
        self.assertEqual(ready['prerequisites'][0]['job_id'], binding['job_id'])
        before = self.case.authority.operation_record('run-done:' + self.case.work)
        work_dependencies.refresh(self.store, self.case.authority)
        work_dependencies.refresh(self.store, self.case.authority)
        self.assertEqual(self.case.authority.operation_record('run-done:' + self.case.work), before)


class PublicationBarrier(TestCase):
    """Real publication owners with the existing deterministic engine ports.

    The fixture's catalog and execution Authority ports are separate simulated
    deployment capabilities. Replacement uses the catalog's actual election;
    no reservation, launch or settlement receipt is fabricated.
    """
    def setUp(self):
        import os
        import subprocess
        from baton_v12.authority import Authority
        from tests.job_manager import project_fixture, test_publication_recovery_execution as publication
        from tests.job_manager import test_creation as creation_fixture
        constructor = project_fixture.ProjectAdmission
        create_binding = creation_fixture.FakeBinding.create_binding
        selected = {}
        def isolated(root, authority_uuid):
            source = os.path.join(root, 'catalog-source')
            os.mkdir(source)
            for args in (['init'], ['config', 'user.name', 'Fixture'], ['config', 'user.email', 'fixture@example.invalid'], ['commit', '--allow-empty', '-m', 'base']):
                subprocess.run(['git', '-C', source, *args], check=True, capture_output=True)
            self.head = subprocess.run(['git', '-C', source, 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
            selected.update(project_uuid=project_fixture.PROJECT, source=source, revision=self.head)
            return constructor(source, authority_uuid)
        def bind(port, job_id, *, project_source, project_pool=False, **kwargs):
            bound = create_binding(port, job_id, **kwargs)
            bound.update(project_source=project_source, project_pool=project_pool)
            return bound
        self.case = publication.PublicationExecutionCase('runTest')
        self.addCleanup(self.case.doCleanups)
        with mock.patch.object(project_fixture, 'ProjectAdmission', isolated), mock.patch.object(creation_fixture.FakeBinding, 'source_binding', lambda port, project, source: dict(selected), create=True), mock.patch.object(creation_fixture.FakeBinding, 'create_binding', bind):
            self.case.setUp()
        port = self.case.project_admission
        self.authority = Authority.open(port.path)
        self.addCleanup(self.authority.dispose)

    def replace(self):
        from baton_v12.job_manager import creation, templates
        case = self.case
        original = creation.resolution_of(case.jobs, case.job_id)
        request = templates._request_of(original)
        request['task'] = dict(request['task'], job_id=str(uuid4()), submission_id='replacement-' + str(uuid4()))
        resolved = templates.resolve(request, configuration=templates._configuration_of(original))
        source = dict(creation.project_source_of(case.jobs, case.job_id), revision=self.head)
        return run_replacement.replace_run(case.jobs, self.authority, case.project_admission.owner,
            operation_id=str(uuid4()), instance_id=case.project_admission.source, work_id=original['task']['work_id'],
            expect_run=case.job_id, expect_revision=1, reason='New Run', resolution=resolved, source=source)

    def test_old_publication_holds_successor_and_settles_without_operator_cancellation(self):
        from baton_v12.job_manager import publication_execution as publication, cancellation, scheduler
        case = self.case
        case.ready()
        case.launched()
        binding = self.replace()
        held = scheduler.replacement_barrier(case.jobs, self.authority, case.control, binding)
        self.assertTrue(any(one['kind'] == 'publication requires settlement' for one in held['holds']))
        self.assertIsNone(cancellation.fenced(case.jobs._connection, case.job_id))
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            scheduler.require_run_dispatch(case.jobs, case.recovery_job_id)
        self.assertEqual(publication.publication_readiness(case.jobs, 'D1')['owed'], 'settle')
        seam = case.seam()
        with mock.patch.object(seam.runtime, 'observation_of', return_value=dict(known=False, why='simulated unreachable engine')):
            with self.assertRaises(ContractRefusal):
                publication.settle(case.jobs, seam, decision_id='D1')
        self.assertIsNone(publication.settlement_of(case.jobs, case.recovery_job_id))
        item = publication.settle(case.jobs, seam, decision_id='D1')
        self.assertEqual(item['outcome'], 'superseded')
        self.assertEqual(publication.settle(case.jobs, case.seam(), decision_id='D1'), item)
        self.assertIsNotNone(publication.settlement_of(case.jobs, case.recovery_job_id))
        self.assertEqual(len(case.oci.starts), 1)
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            publication.prepare_launch(case.jobs, case.seam(), decision_id='D1')

    def test_adopted_output_before_replacement_is_retained_and_can_settle(self):
        from baton_v12.job_manager import publication_execution as publication
        case = self.case
        case.ready()
        adopted = case.published_once()
        self.replace()
        self.assertEqual(publication.record_adoption(case.jobs, case.seam(), decision_id='D1'), adopted)
        self.assertEqual(publication.publication_readiness(case.jobs, 'D1')['owed'], 'settle')
        item = publication.settle(case.jobs, case.seam(), decision_id='D1')
        self.assertEqual(item['outcome'], 'superseded')
        self.assertEqual(publication.result_of(case.jobs, case.recovery_job_id), adopted)
        self.assertIsNone(publication.handoff_of(case.jobs, case.recovery_job_id))
        self.assertEqual(publication.publication_readiness(case.jobs, 'D1')['owed'], None)

    def test_replacement_wins_immediately_before_publication_launch_commit(self):
        from baton_v12.job_manager import publication_execution as publication
        case = self.case
        case.ready()
        case.staged()
        transact = case.jobs.transact
        def interpose(operation, kind, signature, action):
            if kind == publication.LAUNCH_KIND:
                self.replace()
            return transact(operation, kind, signature, action)
        with mock.patch.object(case.jobs, 'transact', interpose):
            with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
                publication.prepare_launch(case.jobs, case.seam(), decision_id='D1')
        self.assertIsNone(publication.launch_of(case.jobs, case.recovery_job_id))
        self.assertEqual(len(case.oci.starts), 0)
        item = publication.settle(case.jobs, case.seam(), decision_id='D1')
        self.assertEqual(item['outcome'], 'superseded')
        self.assertEqual(publication.publication_readiness(case.jobs, 'D1')['owed'], None)


class RecoveryCuts(TestCase):
    setUp = Successor.setUp

    def test_scoped_load_follows_only_bound_ancestors_and_keeps_requested_set(self):
        from baton_v12.authority import run_selection
        from baton_v12.job_manager import read_snapshot
        operands = self.case.operands(retained=None)
        successor = operands['resolution']['task']['job_id']
        with mock.patch.object(run_selection, 'replace', side_effect=RuntimeError('election cut')):
            with self.assertRaisesRegex(RuntimeError, 'election cut'):
                self.case.accept(operands)
        inert = read_snapshot.load(self.store, job_ids=[successor])
        self.assertEqual(submission.job_rows(inert), [])
        self.case.accept(operands)
        related = read_snapshot.load(self.store, job_ids=[successor])
        self.assertEqual({row['job_id'] for row in submission.job_rows(related)}, {self.case.prior})
        self.assertEqual(related._status_selected_jobs, {successor})
        original = read_snapshot.load(self.store, job_ids=[self.case.prior])
        self.assertEqual(original._status_selected_jobs, {self.case.prior})

    def test_lost_acting_transfer_reply_replays_exactly_once(self):
        from baton_v12.authority import run_selection
        from baton_v12.job_manager import scheduler
        binding = self.case.accept(self.case.operands(retained=None))
        transfer = run_selection.transfer_acting
        def lost(*args, **kwargs):
            transfer(*args, **kwargs)
            raise RuntimeError('lost acting reply')
        with mock.patch.object(run_selection, 'transfer_acting', lost):
            with self.assertRaisesRegex(RuntimeError, 'lost acting reply'):
                scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], binding['job_id'])
        with self.assertRaisesRegex(ContractRefusal, 'acting-Run'):
            scheduler.require_run_dispatch(self.store, binding['job_id'])
        self.case.reopen()
        self.store = self.case.store
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        scheduler.require_run_dispatch(self.store, binding['job_id'])
        self.assertEqual(scheduler.resume_replacements(self.store, self.case.authority, self.control), [])
        self.assertEqual(len(submission.stages_of(self.store, binding['job_id'])), 2)

    def test_two_dispatchers_converge_on_one_acting_transfer(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from baton_v12.authority import Authority, run_selection
        from baton_v12.job_manager import JobStore, scheduler
        binding = self.case.accept(self.case.operands(retained=None))
        meeting = threading.Barrier(2)
        transfer = run_selection.transfer_acting
        def together(*args, **kwargs):
            meeting.wait(timeout=30)
            return transfer(*args, **kwargs)
        def caller(number):
            with Authority.open(self.case.fixture.owned['authority_store']) as authority:
                with JobStore.open(self.case.fixture.owned['job_store'], authority_uuid=self.store.authority_uuid, incarnation='dispatcher-' + str(number), clock=lambda: '2026-09-02T00:00:00.000Z') as store:
                    with ControlStore.open_readonly(self.case.fixture.owned['control_store'], incarnation='dispatcher-' + str(number), clock=lambda: '2026-09-02T00:00:00.000Z') as control:
                        return scheduler.resume_replacements(store, authority, control)
        with mock.patch.object(run_selection, 'transfer_acting', together), ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(pool.map(caller, range(2)))
        self.assertEqual([answer[0]['holds'] for answer in answers], [[], []])
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], binding['job_id'])
        self.assertEqual(self.store._connection.execute('SELECT count(*) FROM operations WHERE kind=?', (scheduler.REPLACEMENT_ACTIVE,)).fetchone()[0], 1)
        scheduler.require_run_dispatch(self.store, binding['job_id'])



class ReplaceRunCommand(TestCase):
    """Work 034: `manager replace-run` over the existing S3 owners.

    The installed command runs against the fixture's real instance, Authority,
    Run store and Worker Manager; only the provider and engine are the
    fixture's deterministic simulations. Each test fails on a tree without the
    command (`replace-run` is not a manager verb there).
    """

    def failed_run(self, reviewed=False):
        """An implementation whose worker declared `unable`: a FAILED Run.

        `reviewed` first freezes a checkpoint that a review returned with
        changes requested, so the failed correction leaves retained commits.
        """
        from tests.tools.test_parked_work_nomination import JoinedNomination
        from baton_v12.worker_manager import review_cycles
        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        old = case.driven(held, case.job)
        self.checkpoint = None
        if reviewed:
            self.producer = old['attempt_id']
            self.assertEqual(case.turn(held, 'implementation', old['attempt_id'], case.job), 0)
            review = case.driven(held, case.job, kind='review')
            reviewer = case.worker_of(held['composed'], 'review')
            attachment = review_cycles.review_for_attempt(held['control'], attempt_id=review['attempt_id'], generation=reviewer.stage.deployment.generation_of(review['attempt_id']))
            self.checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
            case._judging = case.reviewing_agent(self.checkpoint['evidence'], verdict='changes-requested')
            self.assertEqual(case.turn(held, 'review', review['attempt_id'], case.job), 0)
            case._judging = None
            old = case.driven(held, case.job)
        producing = case.producing_agent
        def unable():
            agent = producing()
            work = agent.work
            agent.work = lambda seen, declared: dict(work(seen, declared), disposition='unable')
            return agent
        case.producing_agent = unable
        self.assertEqual(case.turn(held, 'implementation', old['attempt_id'], case.job), 0)
        case.ticked(held, rounds=3)
        case.producing_agent = producing
        self.assertEqual(case.states(held, case.job)['implementation'], 'exceptional')
        return case, held, first, old['attempt_id']

    def cancelled_run(self):
        from baton_v12.job_manager import cancellation
        case, held, first, failed = PrelaunchCancellation.prelaunch_refused(self)
        cancellation.request(held['jobs'], job_id=case.job, reason='Owner cancels the pre-launch failure')
        case.ticked(held, rounds=3)
        return case, held, first, failed

    def command(self, case, *, job=None, expect_run=None, request_id=None, reason='Fresh Run of the unchanged objective'):
        import io
        import json
        from tools import job_manager
        out = io.StringIO()
        argv = ['replace-run', '--instance', case.selector, '--job', job or case.captures[1]['work_id'],
                '--expect-run', expect_run or case.job, '--request-id', request_id or str(uuid4()), '--reason', reason]
        try:
            code = job_manager.main(argv, stream=out)
        except SystemExit as exit:
            code = exit.code  # a tree without the verb rejects it in its parser
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def unchanged(self, case, held, first, runs):
        from baton_v12.job_manager import run_replacement
        self.assertEqual(held['composed'].authority.job_runs(first['work_id']), runs)
        self.assertEqual(run_replacement.reservations(held['jobs']._connection), [])

    def launched(self, case, held, first, answer, prior_attempt):
        starts = len(case.engine.starts)
        successor = answer['run_id']
        self.assertNotEqual(successor, case.job)
        self.assertEqual(answer['predecessor'], case.job)
        new = case.driven(held, successor)
        self.assertEqual(held['composed'].authority.job_runs(first['work_id'])['acting_job_id'], successor)
        self.assertEqual(len(case.engine.starts), starts + 1)
        self.assertNotEqual(new['attempt_id'], prior_attempt)
        self.assertNotEqual(held['composed'].deployment.line_for(case.job)['line_id'], held['composed'].deployment.line_for(successor)['line_id'])
        self.assertEqual(case.turn(held, 'implementation', new['attempt_id'], successor), 0)
        return new

    def test_084B2b_replace_run_refuses_a_successor_its_pool_cannot_run_before_anything_is_recorded(self):
        """084B2b (review r1 8, r3 C-e): the installed `job replace-run` asks THE ONE up-front check
        (`creation_ports.refuse_infeasible_run`) of the Job's frozen stage records over the instance's own configured
        pool, read from its destination -- here with a tier map holding tier 0 only, below the start tier's floor
        (owner Round 13: a stage's tier is a floor, any entry at or above it serves). Refused naming
        the stage and its tier, with the fixes as data; no Run, reservation or binding is recorded."""
        from tools import creation_ports, job_manager
        case, held, first, _failed = self.failed_run()
        runs = held['composed'].authority.job_runs(first['work_id'])
        real = creation_ports.instance_pool
        read = []

        def mapped(root):
            read.append(str(root))
            pool = real(root)
            providers = {one.get('provider') for one in pool['workers']} - {None} or {'claude'}
            return dict(pool, catalog=dict(pool['catalog'], tier_map={
                provider: {'0': {'model': 'm', 'level': 'high', 'reported_identity': 'm'}} for provider in providers}))
        argv = ['replace-run', '--instance', case.selector, '--job', case.captures[1]['work_id'], '--expect-run',
                case.job, '--request-id', str(uuid4()), '--reason', 'Fresh Run of the unchanged objective']
        with mock.patch.object(creation_ports, 'instance_pool', side_effect=mapped), \
                self.assertRaises(ContractRefusal) as caught:
            job_manager.main(argv, stream=io.StringIO())
        text = str(caught.exception)
        self.assertIn("this instance's pool cannot run this Job's template: stage implementation (Implementation) "
                      "runs at tier 1", text)
        self.assertIn('nothing was replaced', text)
        self.assertTrue(caught.exception.exits, text)
        from tools import instance
        self.assertEqual(read, [instance.read(case.selector)['destination']])
        self.unchanged(case, held, first, runs)

    def test_05H_a_correction_refused_its_attachments_cancels_and_replace_run_moves_on(self):
        """Job 05H review round 2: the exit every 05H refusal names works.
        A correction attempt whose findings would be delivered without their
        attachments index is refused before launch; the installed `job
        cancel J` reaches a TERMINAL cancellation, and `job replace-run J
        --expect-run R` admits, launches and acts a new Run. Real owners; the
        provider, engine and the missing index (the stage owner answering no
        attachment files) are simulations."""
        import contextlib
        import json
        import re
        import shlex
        import uuid
        from baton_v12.job_manager import cancellation, scheduler
        from baton_v12.worker_manager import review_cycles
        from tests.tools.test_connected_startup import fixtures, reconcile, sweep
        from tests.tools.test_parked_work_nomination import JoinedNomination
        from tools import instance, stack_command, stage_execution
        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        old = case.driven(held, case.job)
        self.assertEqual(case.turn(held, 'implementation', old['attempt_id'], case.job), 0)
        review = case.driven(held, case.job, kind='review')
        reviewer = case.worker_of(held['composed'], 'review')
        attachment = review_cycles.review_for_attempt(held['control'], attempt_id=review['attempt_id'], generation=reviewer.stage.deployment.generation_of(review['attempt_id']))
        checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
        case._judging = case.reviewing_agent(checkpoint['evidence'], verdict='changes-requested')
        self.assertEqual(case.turn(held, 'review', review['attempt_id'], case.job), 0)
        case._judging = None
        starts = len(case.engine.starts)
        reports = []
        with mock.patch.object(stage_execution.StageComposition, 'correction_attachment_files_for', return_value={}):
            for _ in range(14):
                reports.append(reconcile(held['jobs'], held['composed'], now=fixtures.NOW))
                reports.append(sweep(held['jobs'], held['composed'], now=fixtures.NOW))
                if case.states(held, case.job).get('implementation') == 'exceptional':
                    break
        self.assertEqual(case.states(held, case.job)['implementation'], 'exceptional', reports[-1])
        refused = episodes.live_of(held['jobs'], case.job + '/implementation')['attempt_id']
        self.assertEqual(scheduler.allocation_of(held['jobs'], refused)['release_reason'], 'launch-failed-before-runtime')
        self.assertEqual(len(case.engine.starts), starts)  # refused before launch
        # THE PRINTED EXIT, EXACTLY: the real Job display id and full Run id.
        work = first['work_id']
        display = held['composed'].authority.work_display_id(work)
        request = str(uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL, 'baton:05H:replace-run:' + refused).bytes, version=4))
        cancel_line = 'baton-v12-stack job cancel ' + display + ' --reason <reason>'
        replace_line = ('baton-v12-stack job replace-run ' + display + ' --expect-run ' + case.job
                        + ' --request-id ' + request + ' --reason <reason>')
        expected = ("a correction's findings are never delivered without its review attachments index; "
                    'fix: `' + cancel_line + '`, then `' + replace_line + '`')
        said = json.dumps(reports, default=str)
        self.assertIn(json.dumps(expected)[1:-1], said)
        # The commands are taken from what the refusal ACTUALLY printed.
        printed = list(re.search(r'fix: `(baton-v12-stack job cancel [^`]*)`, then `(baton-v12-stack job replace-run [^`]*)`',
                                 said).groups())
        self.assertEqual(printed, [cancel_line, replace_line])

        def run_printed(line, reason):
            # VERBATIM, only `<reason>` substituted. The installed CLI's own
            # instance (059) is this fixture's; a source tree has none.
            argv = [reason if word == '<reason>' else word for word in shlex.split(line)][1:]
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(instance, 'own_selector', return_value=case.selector), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = stack_command.cli(argv)
            self.assertEqual(code, 0, err.getvalue() + out.getvalue())
            return out.getvalue()
        # `job cancel J`, to a terminal cancellation...
        run_printed(printed[0], 'retire the refused correction')
        case.ticked(held, rounds=3)
        report = cancellation.report(held['jobs'], case.job, observed_of=lambda entry: cancellation.observed_from(held['control'], entry['attempt']['attempt_id']), now='2099-01-01T00:00:00.000Z')
        self.assertEqual(report['shutdown'], 'complete', report['targets'])
        target = next(one for one in report['targets'] if one['attempt_id'] == refused)
        self.assertEqual((target['state'], target['cleanup']), ('ceased', 'complete'))
        # ...then `job replace-run J --expect-run R`: a new Run admitted, launched and acting.
        answer = json.loads(run_printed(printed[1], 'Fresh Run after the refused correction'))
        self.launched(case, held, first, answer, refused)
        # The printed command replays rather than repeats.
        self.assertEqual(json.loads(run_printed(printed[1], 'Fresh Run after the refused correction'))['run_id'], answer['run_id'])

    def verifier_refused(self, kind, damage, during=None):
        """05S: a Job's real selected Run whose `kind` attempt meets a damaged
        verifier directory (`damage`: 'invalid' at the delivery, 'missing' at
        the mount proof before the start is journalled), under `during` (a
        context the refusal is completed in). (case, held, first, the refused
        attempt, the failure it recorded). The damage is a simulation."""
        import contextlib
        import os
        from baton_v12.worker_manager import attempt_preparation_failure_of, temp_space
        from tests.tools.test_parked_work_nomination import JoinedNomination

        deliver = temp_space.deliver

        def invalid(storage, scratch, attempt_id, *given):
            with open(os.path.join(scratch, temp_space.VERIFIER_DIRECTORY), 'w'):
                pass
            return deliver(storage, scratch, attempt_id, *given)

        def missing(storage, scratch, attempt_id, *given):
            answered = deliver(storage, scratch, attempt_id, *given)
            os.rmdir(os.path.join(scratch, temp_space.VERIFIER_DIRECTORY))
            return answered

        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        if kind == 'review':
            done = case.driven(held, case.job)
            self.assertEqual(case.turn(held, 'implementation', done['attempt_id'], case.job), 0)
        with mock.patch.object(temp_space, 'deliver', dict(invalid=invalid, missing=missing)[damage]), during or contextlib.nullcontext():
            case.driven(held, case.job, kind=kind, want='exceptional')
        refused = episodes.live_of(held['jobs'], case.job + '/' + kind)['attempt_id']
        self.assertEqual(held['composed'].authority.job_runs(first['work_id'])['selected_job_id'], case.job)
        return case, held, first, refused, attempt_preparation_failure_of(held['control'], refused)['failure']

    def exits_read(self, case, refused, authority=True):
        """The refused attempt's stage and its exits as a REAL status read
        prints them (`read_status` over the instance's stores; with or
        without the Authority)."""
        document = self.status_read(case, authority)
        stage = next(one for job in document['jobs'] if job['job_id'] == case.job for one in job['stages'] if one['attempt_id'] == refused)
        return stage, stage['temp_space_exits']

    def status_read(self, case, authority=True):
        """One REAL status read of the instance's stores, whole."""
        from baton_v12.job_manager import reading
        from tests.tools.test_connected_startup import fixtures
        return reading.read_status(case.owned['job_store'], authority_uuid=case.owned['authority_uuid'], incarnation='05S-reader',
                                   clock=lambda: fixtures.NOW, control_store=case.owned['control_store'],
                                   **({'authority_store': case.owned['authority_store']} if authority else {}))

    def run_printed(self, line, code=0):
        import contextlib
        import shlex
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            answered = stack_command.cli(shlex.split(line)[1:])
        self.assertEqual(answered, code, err.getvalue() + out.getvalue())
        return out.getvalue() if code == 0 else err.getvalue() + out.getvalue()

    def succeeded(self, case, held, first, refused, cancel, replace):
        """The printed pair, RUN AS PRINTED, to a successor the Authority
        selects, which launches and acts; pasted again it replays."""
        import json
        from baton_v12.job_manager import temp_space_ledger
        from tools import single_worker
        self.run_printed(cancel)
        with mock.patch.object(single_worker, 'TEMP_SPACE_MEASURE_SECONDS', 0):
            case.ticked(held, rounds=3)
        self.assertTrue(temp_space_ledger.closed(held['jobs'], refused), 'the manager emptied the scratch itself')
        answer = json.loads(self.run_printed(replace))
        self.launched(case, held, first, answer, refused)
        self.assertEqual(held['composed'].authority.job_runs(first['work_id'])['selected_job_id'], answer['run_id'])
        self.assertEqual(json.loads(self.run_printed(replace))['run_id'], answer['run_id'])
        return answer

    def test_05S_both_printed_commands_of_a_verifier_directory_refusal_open_a_successor_run(self):
        """05S review r1, item 5: THE PRINTED EXIT, RUN AS PRINTED, against the
        Job's real selected Run. An implementation's verifier directory is
        invalid at the delivery, or gone at the mount proof before its start
        is journalled. Status carries two complete commands; each is run
        VERBATIM through the installed router: `job cancel` reaches a terminal
        cancellation, and `job replace-run` admits a successor the Authority
        selects, which launches and acts. Real owners, instance and CLI; the
        provider, the engine and the damaged directory are simulations.

        Round 4 (T1), THE PAIR IS PRINTED BECAUSE `job replace-run`'s OWN
        CHECKS ACCEPT, each time it is printed: by the refusal (the function
        the command refuses on, `run_replacement.acceptance`, refuses
        nothing), and by each real status read, which asks again. A reader
        with no Authority prints no command and says why. Once the Job was
        re-run the same read prints none for the replaced Run, in the words
        the command itself then refuses a new request with."""
        from baton_v12.job_manager import run_replacement, status
        from baton_v12.worker_manager import temp_space
        from tests.tools.test_connected_startup import fixtures

        # For each kind of attempt of a Run: its implementation attempt and,
        # after a completed implementation, its review attempt. (No
        # integration attempt exists in either Run.)
        for damage, kind in (('invalid', 'implementation'), ('missing', 'implementation'), ('invalid', 'review')):
            with self.subTest(damage=damage, kind=kind):
                case, held, first, refused, failed = self.verifier_refused(kind, damage)
                accepted = run_replacement.acceptance(held['jobs'], held['composed'].authority, work_id=first['work_id'], run=case.job)
                self.assertEqual((accepted['selection'], accepted['refusals']), (None, []))
                stage, (cancel, replace) = self.exits_read(case, refused)
                self.assertEqual((stage['kind'], cancel['label'], replace['label']), (kind, 'cancel', 're-run'))
                # The refusal printed exactly this pair, and nothing withheld.
                self.assertTrue(failed['message'].endswith(f": run `{cancel['command']}` and, once the Run has ended, `{replace['command']}`"))
                self.assertNotIn(temp_space.VERIFIER_AGAIN, failed['message'])
                # NO AUTHORITY, NO COMMAND: the bare projection and a status
                # read without the Authority store print none, and say why.
                bare = status(held['jobs'], held['composed'], observed_at=fixtures.NOW)
                bare = next(one for job in bare['jobs'] if job['job_id'] == case.job for one in job['stages'] if one['attempt_id'] == refused)
                for unevaluated in (bare['temp_space_exits'], self.exits_read(case, refused, authority=False)[1]):
                    self.assertEqual([(one['label'], one['command'], one['text']) for one in unevaluated], [('none', None, temp_space.EXITS_UNEVALUATED)])
                answer = self.succeeded(case, held, first, refused, cancel['command'], replace['command'])
                # THE JOB WAS RE-RUN: the replaced Run is no longer the Job's
                # current Run, so the same read prints no command for it, and a
                # NEW request for it is refused by the command in those words.
                gone, = self.exits_read(case, refused)[1]
                moved = f"--expect-run {case.job} is not the current Run of Job"
                self.assertEqual((gone['label'], gone['command']), ('none', None))
                self.assertTrue(gone['text'].startswith(temp_space.EXITS_REFUSED + ': ' + moved), gone['text'])
                self.assertIn(f"(current: {answer['run_id']}). {temp_space.EXITS_AGAIN}", gone['text'])
                again = replace['command'].replace(replace['command'].split('--request-id ')[1].split()[0], str(uuid4()))
                # ONE FUNCTION: the command refuses on the very answer the read printed.
                with mock.patch.object(run_replacement, 'acceptance', wraps=run_replacement.acceptance) as asked:
                    said = self.run_printed(again, code=1)
                self.assertEqual([(call.kwargs['run'], call.kwargs['work_id']) for call in asked.call_args_list], [(case.job, first['work_id'])])
                self.assertIn(moved, said)
                self.assertIn(f"(current: {answer['run_id']})", said)

    def test_05S_a_retained_review_whose_run_is_not_the_jobs_current_run_gets_no_command(self):
        """05S round 4, T1 (review r3, item 3): A RETAINED REVIEW WITH A
        SELECTION MISMATCH. A review attempt's verifier directory is invalid
        while the Authority answers that ANOTHER Run is the Job's current Run
        (SIMULATED: that one answer of the worker's session; the damaged
        directory; the provider and engine). `job replace-run --expect-run`
        refuses such a Run for its selection whatever else is true of it, so
        the refusal prints NO command and says so in the command's own
        sentence -- where round 3 printed the pair because the attempt held an
        allocation and no integration was attempted.

        AND THAT ANSWER IS NOT KEPT EITHER: the journal holds the pair and its
        Run, and a real status read, for which this Run IS the Job's current
        Run, prints the pair and it runs to a successor. From then on the
        mismatch is real, and the same read prints none."""
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        from tools import single_worker

        answered, elsewhere = single_worker._AuthoritySession.job_runs, str(uuid4())
        moved = mock.patch.object(single_worker._AuthoritySession, 'job_runs',
                                  lambda session, work: dict(answered(session, work), selected_job_id=elsewhere))
        case, held, first, refused, failed = self.verifier_refused('review', 'invalid', during=moved)
        said = failed['message']
        self.assertEqual((failed['kind'], failed['category'], failed['code']), ('refusal', 'integrity', 'path'))
        self.assertIn("is not an ordinary directory, so the verifier's disk TMPDIR cannot be delivered", said)
        mismatch = f"--expect-run {case.job} is not the current Run of Job {first['work_id']} (current: {elsewhere})"
        self.assertIn(f". {temp_space.VERIFIER_NO_COMMAND}: {mismatch}. {temp_space.VERIFIER_AGAIN}: `", said)
        self.assertTrue(said.endswith(' status --instance ' + case.selector + '`'), said)
        for unproved in (' job cancel ', 'replace-run ' + first['work_id'], '--request-id', temp_space.VERIFIER_EXIT):
            self.assertNotIn(unproved, said)
        record = temp_space_ledger.verifier_refusal_of(held['jobs'], refused, said)
        self.assertEqual([one['label'] for one in record['exits']], ['cancel', 're-run'])
        # NOT KEPT: this Run is the Job's current Run, so the read prints the pair.
        stage, (cancel, replace) = self.exits_read(case, refused)
        self.assertEqual((stage['kind'], [cancel, replace]), ('review', record['exits']))
        answer = self.succeeded(case, held, first, refused, cancel['command'], replace['command'])
        # NOW THE MISMATCH IS REAL, and the same read prints none.
        gone, = self.exits_read(case, refused)[1]
        self.assertEqual((gone['label'], gone['command']), ('none', None))
        self.assertEqual(gone['text'], f"{temp_space.EXITS_REFUSED}: --expect-run {case.job} is not the current Run of Job {first['work_id']} "
                                       f"(current: {answer['run_id']}). {temp_space.EXITS_AGAIN}")

    def test_05S_a_read_that_fails_prints_no_command_and_is_not_kept_as_a_refusal(self):
        """05S round 4, T1 (review r3, D): A TRANSIENT READ ERROR IS NO
        VERDICT. A retained review attempt's verifier directory is invalid
        while `job replace-run`'s acceptance cannot be read (SIMULATED: that
        one function raises a disk error; the damaged directory; the
        provider and engine).

        NOW: the refusal keeps its classification and cause, prints NO
        command, says the answer could not be read and is not kept, and names
        the status command that asks again. A status read that still cannot
        ask prints none either, with its own cause. NOTHING RECORDED SAYS
        "none applies": what the journal holds is the pair and its Run.

        THEN, once the read works: the same status read prints the pair --
        exactly the journalled one -- and both commands, RUN AS PRINTED,
        cancel the Run and open the successor the Authority selects."""
        from baton_v12.job_manager import run_replacement, temp_space_ledger
        from baton_v12.worker_manager import temp_space

        unreadable = lambda: mock.patch.object(run_replacement, 'acceptance', side_effect=OSError('disk I/O error'))
        case, held, first, refused, failed = self.verifier_refused('review', 'invalid', during=unreadable())
        said = failed['message']
        self.assertEqual((failed['kind'], failed['category'], failed['code']), ('refusal', 'integrity', 'path'))
        self.assertIn("is not an ordinary directory, so the verifier's disk TMPDIR cannot be delivered", said)
        self.assertIn(temp_space.VERIFIER_UNREAD + ' (OSError: disk I/O error). ' + temp_space.VERIFIER_AGAIN + ': `', said)
        self.assertTrue(said.endswith(' status --instance ' + case.selector + '`'), said)
        for unproved in ('job cancel', 'replace-run ' + first['work_id'], '--expect-run', '--request-id', 'No supported command applies', temp_space.VERIFIER_EXIT):
            self.assertNotIn(unproved, said)
        # THE JOURNAL HOLDS THE PAIR AND ITS RUN, bound to this refusal: no verdict.
        held_record = temp_space_ledger.verifier_refusal_of(held['jobs'], refused, said)
        self.assertEqual([one['label'] for one in held_record['exits']], ['cancel', 're-run'])
        self.assertTrue(all(one['command'] for one in held_record['exits']))
        # A status read that cannot ask either prints none, and says so.
        with unreadable():
            unread, = self.exits_read(case, refused)[1]
        self.assertEqual((unread['label'], unread['command']), ('none', None))
        self.assertEqual(unread['text'], temp_space.EXITS_UNREAD + ': OSError: disk I/O error. ' + temp_space.EXITS_AGAIN)
        # ELIGIBILITY PROVEN: the next read prints the journalled pair.
        stage, (cancel, replace) = self.exits_read(case, refused)
        self.assertEqual((stage['kind'], [cancel, replace]), ('review', held_record['exits']))
        self.assertIn(' job cancel ', cancel['command'])
        self.assertIn(' --expect-run ' + case.job + ' ', replace['command'])
        self.succeeded(case, held, first, refused, cancel['command'], replace['command'])

    def test_05S_a_transient_error_in_the_first_job_lookup_still_records_the_refusal_and_status_asks_again(self):
        """05S round 5 (review r4, item 3): THE FIRST READ OF THE COMPLETION
        IS ISOLATED TOO. An attempt's verifier directory is invalid while the
        lookup of its Run's Job -- the first read the completion makes of the
        Job store, before `job replace-run`'s acceptance is asked -- fails
        with a transient error (SIMULATED: that one read raises, for the
        duration of the completion only; the damaged directory; the provider
        and engine). Round 4 let that error leave the completion, so the
        attempt ended on a disk error and no verifier refusal was recorded.

        NOW: the attempt's recorded failure IS the verifier refusal, with its
        classification and cause; it prints NO command, says the answer could
        not be read (with the error) and is not kept, and names the status
        command that asks again. The journal holds the pair -- composed from
        the Job the attempt's own stage names, without reading -- and its Run.

        THEN, once the read works: a real status read prints exactly that
        pair, and both commands, RUN AS PRINTED, cancel the Run and open the
        successor the Authority selects."""
        import sqlite3
        from baton_v12.job_manager import account_pause, temp_space_ledger
        from baton_v12.worker_manager import temp_space
        from tools import single_worker

        for kind, fault in (('implementation', sqlite3.OperationalError('disk I/O error')), ('review', OSError('the store went away'))):
            with self.subTest(kind=kind):
                completes, asked = single_worker._TempSpaceOwner.new_run, []

                def unreadable(owner, *given, completes=completes, asked=asked, fault=fault):
                    with mock.patch.object(account_pause, 'job_of_run', side_effect=fault) as lookup:
                        try:
                            return completes(owner, *given)
                        finally:
                            asked.append(lookup.call_count)

                case, held, first, refused, failed = self.verifier_refused(
                    kind, 'invalid', during=mock.patch.object(single_worker._TempSpaceOwner, 'new_run', unreadable))
                self.assertEqual(asked, [1], 'one completion; its first lookup failed and nothing was read for the pair after it')
                said, cause = failed['message'], f"{type(fault).__name__}: {fault}"
                # RECORDED, AS THE VERIFIER REFUSAL IT IS.
                self.assertEqual((failed['kind'], failed['category'], failed['code']), ('refusal', 'integrity', 'path'))
                self.assertIn("is not an ordinary directory, so the verifier's disk TMPDIR cannot be delivered", said)
                self.assertIn(f"{temp_space.VERIFIER_UNREAD} ({cause}). {temp_space.VERIFIER_AGAIN}: `", said)
                self.assertTrue(said.endswith(' status --instance ' + case.selector + '`'), said)
                for unproved in ('job cancel', 'replace-run ' + first['work_id'], '--expect-run', '--request-id', 'No supported command applies', temp_space.VERIFIER_EXIT):
                    self.assertNotIn(unproved, said)
                # THE JOURNAL HOLDS THE PAIR AND ITS RUN, bound to this refusal: no verdict.
                record = temp_space_ledger.verifier_refusal_of(held['jobs'], refused, said)
                self.assertEqual([one['label'] for one in record['exits']], ['cancel', 're-run'])
                # RE-EVALUATED LATER: the read works now, and prints the journalled pair.
                stage, (cancel, replace) = self.exits_read(case, refused)
                self.assertEqual((stage['kind'], stage['state'], [cancel, replace]), (kind, 'exceptional', record['exits']))
                self.assertIn(f" job cancel {first['work_id']} --run {case.job} --instance {case.selector} ", cancel['command'])
                self.assertIn(f" job replace-run {first['work_id']} --instance {case.selector} --expect-run {case.job} --request-id ", replace['command'])
                self.succeeded(case, held, first, refused, cancel['command'], replace['command'])

    def test_05S_a_failure_to_read_the_journalled_commands_again_is_said_in_place_and_the_rest_of_status_is_read(self):
        """05S round 5 (review r4, D): AN I/O ERROR REREADING THE JOURNALLED
        EXITS DOES NOT ABORT STATUS. A real status read evaluates a
        verifier-directory refusal by reading its journalled commands again
        from the live Job store. That read fails (SIMULATED: the live read
        of the entry raises a disk error; the damaged directory; the provider
        and engine). Round 4 let the error leave `read_status`.

        NOW the read answers, whole: the refusal's own line says that the
        journalled commands could not be read again, with the error, prints
        no command and says status asks again -- and every other member of
        the document is what an undisturbed read gives. NOT KEPT: the next
        read prints the pair, and both commands run to a successor."""
        import sqlite3
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.records import Records
        from baton_v12.worker_manager import temp_space

        case, held, first, refused, failed = self.verifier_refused('implementation', 'invalid')
        undisturbed = self.status_read(case)
        read, raised = temp_space_ledger.verifier_refusal, []

        def unreadable(store, refusal):
            if isinstance(store._connection, Records):
                return read(store, refusal)        # the read's own detached snapshot: no I/O
            raised.append(refusal)
            raise sqlite3.OperationalError('disk I/O error')

        with mock.patch.object(temp_space_ledger, 'verifier_refusal', unreadable):
            document = self.status_read(case)
        record = temp_space_ledger.verifier_refusal_of(held['jobs'], refused, failed['message'])
        self.assertEqual(raised, [record['refusal']])
        mine = lambda held: next(one for job in held['jobs'] if job['job_id'] == case.job for one in job['stages'] if one['attempt_id'] == refused)
        self.assertEqual(mine(document)['temp_space_exits'], [{'label': 'none', 'command': None, 'text': (
            f"{temp_space.EXITS_UNREAD_JOURNAL}: OperationalError: disk I/O error. {temp_space.EXITS_AGAIN}")}])
        # THE REST OF STATUS: everything but that one line is the undisturbed read's.
        self.assertEqual(mine(undisturbed)['temp_space_exits'], record['exits'])
        mine(document)['temp_space_exits'] = mine(undisturbed)['temp_space_exits']
        self.assertEqual(document, undisturbed)
        self.assertGreater(len(document), 3, sorted(document))
        # NOT KEPT: the next read prints the pair, and it works.
        stage, (cancel, replace) = self.exits_read(case, refused)
        self.assertEqual([cancel, replace], record['exits'])
        self.succeeded(case, held, first, refused, cancel['command'], replace['command'])

    def test_01L_S6c_job_withdraw_replacement_replays_the_old_wire(self):
        """Owner ruling 2026-12-15: `job withdraw-replacement J --expect-run R`
        withdraws the unadmitted replacement; the old wire's operands replay
        the same receipt, and the old spelling refuses naming the new line."""
        import io
        import json
        from contextlib import redirect_stdout
        from tools import command_errors, replacement_withdrawal, stack_command
        case, held, first, failed = self.failed_run()
        work = case.captures[1]['work_id']
        answer = self.command(case)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(stack_command.main(['job', 'withdraw-replacement', work, '--instance', case.selector,
                                                 '--expect-run', answer['run_id'], '--reason', 'Abandon it']), 0)
        receipt = json.loads(out.getvalue())
        self.assertEqual((receipt['withdrawn_run'], receipt['predecessor']), (answer['run_id'], case.job))
        old = io.StringIO()
        self.assertEqual(replacement_withdrawal.main(['--instance', case.selector, '--job', work, '--expect-run', answer['run_id'],
                                                      '--reason', 'Abandon it'], stream=old), 0)
        self.assertEqual(json.loads(old.getvalue()), receipt)
        with self.assertRaisesRegex(command_errors.CommandRefusal, 'is now `job withdraw-replacement J`; use `baton-v12-stack '
                                    'job withdraw-replacement ' + work + ' --instance='):
            stack_command.main(['manager', 'withdraw-replacement', '--instance', case.selector, '--job', work,
                                '--expect-run', answer['run_id'], '--reason', 'Abandon it'])

    def test_replace_after_cancel_admits_launches_and_acts(self):
        case, held, first, failed = self.cancelled_run()
        answer = self.command(case, job=held['composed'].authority.work_display_id(first['work_id']))
        self.assertEqual(answer['retained'], None)
        self.assertIn(answer['run_id'], answer['next_action'])
        self.launched(case, held, first, answer, failed)

    def test_replace_after_failed_run_admits_launches_and_acts(self):
        from baton_v12.job_manager import main_thread, worker_inbox
        case, held, first, failed = self.failed_run()
        owner = case.owner
        actor = dict(authority_uuid=owner.authority_uuid, participant=owner.participant, principal=owner.principal, uid=owner.uid)
        main_thread.note(held['jobs'], held['composed'].authority, case.job, 'Owner guidance given to the failed Run',
                         actor=actor, operation_id=str(uuid4()))
        answer = self.command(case)
        self.launched(case, held, first, answer, failed)
        # Inherited owner guidance reaches the new Run's inbox.
        inbox = worker_inbox.read(held['jobs'], held['composed'].authority, answer['run_id'])['entries']
        self.assertTrue(any('Owner guidance given to the failed Run' in str(entry['body']) for entry in inbox))

    def test_failed_run_after_review_carries_its_checkpoint_head(self):
        case, held, first, failed = self.failed_run(reviewed=True)
        # Deterministic checkpoint-profile boundary, as in JoinedDispatch.
        case.profile_seam.head_of = lambda path: case.profile_seam.held[case.profile_seam.current_revision]['head']
        answer = self.command(case)
        evidence = self.checkpoint['evidence']
        self.assertEqual(answer['retained'], dict(head=evidence['head'], tree=evidence['tree'], producing_attempt=self.producer))
        self.assertEqual(answer['original_review_base'], evidence['base'])
        self.launched(case, held, first, answer, failed)

    def replaced_with_retained_input(self):
        case, held, first, failed = self.failed_run(reviewed=True)
        # The live shape: the predecessor line's HEAD is an unverified commit past its checkpoint.
        case.profile_seam.head_of = lambda path: 'b' * 40
        answer = self.command(case)
        self.assertIsNotNone(answer['retained'])
        return case, held, first, answer

    def test_03I_stale_retained_checkpoint_refuses_naming_cancel_and_replace(self):
        from baton_v12.worker_manager import review_cycles
        case, held, first, answer = self.replaced_with_retained_input()
        actual = review_cycles.checkpoint_of
        def advanced(store, checkpoint_id):
            held_checkpoint = actual(store, checkpoint_id)
            return dict(held_checkpoint, evidence=dict(held_checkpoint['evidence'], head='e' * 40))
        with mock.patch.object(review_cycles, 'checkpoint_of', side_effect=advanced):
            case.ticked(held, rounds=3)  # admission; its preparation is refused the same way
            self.assertEqual(case.states(held, answer['run_id'])['implementation'], 'exceptional')
            with self.assertRaises(ContractRefusal) as raised:
                held['composed'].deployment.line_for(answer['run_id'])
        message = raised.exception.message
        self.assertIn('no longer the predecessor line', message)
        self.assertIn('job cancel ' + first['work_id'] + ' --run ' + answer['run_id'] + ' --instance <instance.json> --reason <reason>', message)
        self.assertIn('job replace-run ' + first['work_id'] + ' --instance <instance.json> --expect-run ' + answer['run_id']
                      + ' --request-id <new-uuid> --reason <reason>', message)

    def test_03I_unverifiable_retained_checkpoint_refuses_naming_start_phase(self):
        from baton_v12.checkpoint_profiles import ProfileRefusal
        case, held, first, answer = self.replaced_with_retained_input()
        def unverifiable(repository, evidence, *, current=False):
            raise ProfileRefusal('the retained checkpoint reference moved')
        case.profile_seam.validate = unverifiable
        case.ticked(held, rounds=3)  # admission; its preparation is refused the same way
        self.assertEqual(case.states(held, answer['run_id'])['implementation'], 'exceptional')
        with self.assertRaises(ContractRefusal) as raised:
            held['composed'].deployment.line_for(answer['run_id'])
        message = raised.exception.message
        self.assertIn('no longer verifies (the retained checkpoint reference moved)', message)
        self.assertIn('run start-phase ' + answer['run_id'] + ' --instance <instance.json>'
                      + ' --phase implementation --request-id <new-uuid> --body <answer>', message)

    def test_03I_replacing_a_run_refused_before_its_line_carries_the_retained_input(self):
        """The live shape of 1b8146b1/1d4ed2ce: a replacement refused while
        proving its retained input never creates a line; cancelling and
        replacing it again keeps the candidate instead of the original base."""
        from baton_v12.checkpoint_profiles import ProfileRefusal
        from baton_v12.job_manager import cancellation
        case, held, first, answer = self.replaced_with_retained_input()
        validate = case.profile_seam.validate
        def unverifiable(repository, evidence, *, current=False):
            raise ProfileRefusal('fixture: transient reference failure')
        case.profile_seam.validate = unverifiable
        case.ticked(held, rounds=3)
        case.profile_seam.validate = validate
        self.assertEqual(case.states(held, answer['run_id'])['implementation'], 'exceptional')
        cancellation.request(held['jobs'], job_id=answer['run_id'], reason='Owner cancels the refused replacement')
        case.ticked(held, rounds=3)
        again = self.command(case, expect_run=answer['run_id'])
        self.assertEqual(again['retained'], answer['retained'])
        self.assertEqual(again['original_review_base'], answer['original_review_base'])
        case.driven(held, again['run_id'])

    def test_06O_a_pre_06O_kept_checkpoint_is_replaced_fresh_and_never_resurrected(self):
        """06O item 1: a kept checkpoint on a line made before Baton captured
        each turn (SIMULATED by removing that line's Baton repository) is
        refused with the cancel and replace-run commands; the printed
        replace-run starts the new Run fresh from the Job's original base;
        and a further replacement never carries that checkpoint again."""
        import shutil
        from baton_v12.checkpoint_profiles import line_repository
        from baton_v12.job_manager import cancellation
        case, held, first, answer = self.replaced_with_retained_input()
        deployment = held['composed'].deployment
        shutil.rmtree(line_repository(deployment.line_for(case.job)['line_path']))
        case.ticked(held, rounds=3)
        self.assertEqual(case.states(held, answer['run_id'])['implementation'], 'exceptional')
        with self.assertRaises(ContractRefusal) as raised:
            deployment.line_for(answer['run_id'])
        message = raised.exception.message
        self.assertIn('made before Baton captured each turn', message)
        self.assertIn('job cancel ' + first['work_id'] + ' --run ' + answer['run_id'], message)
        self.assertIn('job replace-run ' + first['work_id'] + ' --instance <instance.json> --expect-run ' + answer['run_id'], message)
        self.assertIn("fresh from the Job's original base", message)
        cancellation.request(held['jobs'], job_id=answer['run_id'], reason='Owner cancels the refused replacement')
        case.ticked(held, rounds=3)
        again = self.command(case, expect_run=answer['run_id'])
        self.assertIsNone(again['retained'])
        self.assertIn('fresh_start', again)
        self.assertEqual(again['original_review_base'], answer['original_review_base'])
        # The fresh Run launches and runs; it then ends `unable`, so a
        # further replacement walks the lineage again.
        self.assertIsNone(self.unable_successor(case, held, again['run_id']))
        line = deployment.line_for(again['run_id'])
        self.assertEqual(line['declared_base'], answer['original_review_base'])
        self.assertIsNone(line['current_checkpoint_id'])
        third = self.command(case, expect_run=again['run_id'])
        self.assertIsNone(third['retained'], 'a later replacement resurrected the pre-06O checkpoint')

    def unable_successor(self, case, held, run, *, reviewed=False):
        """Drive Run `run`'s implementation to `unable`; `reviewed` first
        freezes a newer checkpoint that review returns with changes requested."""
        from baton_v12.worker_manager import review_cycles
        new = case.driven(held, run)
        frozen = None
        if reviewed:
            case.profile_seam.head_of = lambda path: case.profile_seam.held[case.profile_seam.current_revision]['head']
            self.assertEqual(case.turn(held, 'implementation', new['attempt_id'], run), 0)
            review = case.driven(held, run, kind='review')
            reviewer = case.worker_of(held['composed'], 'review')
            attachment = review_cycles.review_for_attempt(held['control'], attempt_id=review['attempt_id'], generation=reviewer.stage.deployment.generation_of(review['attempt_id']))
            frozen = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
            case._judging = case.reviewing_agent(frozen['evidence'], verdict='changes-requested')
            self.assertEqual(case.turn(held, 'review', review['attempt_id'], run), 0)
            case._judging = None
            producer, new = new['attempt_id'], case.driven(held, run)
            frozen = dict(head=frozen['evidence']['head'], tree=frozen['evidence']['tree'], producing_attempt=producer)
        producing = case.producing_agent
        def unable():
            agent = producing()
            work = agent.work
            agent.work = lambda seen, declared: dict(work(seen, declared), disposition='unable')
            return agent
        case.producing_agent = unable
        self.assertEqual(case.turn(held, 'implementation', new['attempt_id'], run), 0)
        case.ticked(held, rounds=3)
        case.producing_agent = producing
        self.assertEqual(case.states(held, run)['implementation'], 'exceptional')
        return frozen

    def test_03X_middle_unable_run_that_froze_nothing_still_carries_the_original_head(self):
        """The live shape of 02V (6d14962b -> 1b8146b1 -> b42f675b): the middle
        Run materialized the retained input, ended `unable` with no checkpoint
        of its own, and its replacement must still carry the original head."""
        from baton_v12.worker_manager import review_cycles
        case, held, first, answer = self.replaced_with_retained_input()
        case.profile_seam.head_of = lambda path: case.profile_seam.held[case.profile_seam.current_revision]['head']
        self.assertIsNone(self.unable_successor(case, held, answer['run_id']))
        middle = held['composed'].deployment.line_for(answer['run_id'])
        self.assertIsNone(review_cycles.line_of(held['control'], middle['line_id'])['current_checkpoint_id'])
        again = self.command(case, expect_run=answer['run_id'])
        self.assertEqual(again['retained'], answer['retained'])
        self.assertEqual(again['original_review_base'], answer['original_review_base'])
        case.driven(held, again['run_id'])
        self.assertEqual(held['composed'].deployment.line_for(again['run_id'])['line_id'] != middle['line_id'], True)

    def test_03X_a_run_reserved_without_its_input_defers_up_the_lineage(self):
        """b42f675b: a replacement reserved BEFORE this fix carried null; once
        it too ends without a checkpoint, replacing it walks up the lineage."""
        from tools import replace_run
        case, held, first, answer = self.replaced_with_retained_input()
        case.profile_seam.head_of = lambda path: case.profile_seam.held[case.profile_seam.current_revision]['head']
        self.unable_successor(case, held, answer['run_id'])
        with mock.patch.object(replace_run, '_retained_input', return_value=None):
            dropped = self.command(case, expect_run=answer['run_id'])
        self.assertIsNone(dropped['retained'])
        self.unable_successor(case, held, dropped['run_id'])
        again = self.command(case, expect_run=dropped['run_id'])
        self.assertEqual(again['retained'], answer['retained'])
        case.driven(held, again['run_id'])

    def test_03X_a_run_reserved_without_its_input_that_froze_only_the_base_defers_up_the_lineage(self):
        """b42f675b exactly: reserved with null before this fix, its line froze
        checkpoint 1 AT THE BASE; replacing it still carries the original head."""
        from tools import replace_run
        from baton_v12.worker_manager import review_cycles
        case, held, first, answer = self.replaced_with_retained_input()
        case.profile_seam.head_of = lambda path: case.profile_seam.held[case.profile_seam.current_revision]['head']
        self.unable_successor(case, held, answer['run_id'])
        with mock.patch.object(replace_run, '_retained_input', return_value=None):
            dropped = self.command(case, expect_run=answer['run_id'])
        self.assertIsNone(dropped['retained'])
        seam = case.profile_seam
        freeze = type(seam).freeze
        def at_base(profile, repository, *, line_id, revision, declared_base):
            # Deterministic profile boundary: this round's commit is the base itself.
            evidence = dict(freeze(profile, repository, line_id=line_id, revision=revision, declared_base=declared_base), head=declared_base)
            profile.held[revision] = profile.by_reference[evidence['reference']] = evidence
            return dict(evidence)
        validate = type(seam).validate
        def by_reference(profile, repository, evidence, *, current=False):
            if evidence['head'] == evidence['base'] and profile.by_reference.get(evidence['reference']) == evidence:
                return dict(evidence)
            return validate(profile, repository, evidence, current=current)
        with mock.patch.object(type(seam), 'freeze', at_base), mock.patch.object(type(seam), 'validate', by_reference):
            frozen = self.unable_successor(case, held, dropped['run_id'], reviewed=True)
        line = review_cycles.line_of(held['control'], held['composed'].deployment.line_for(dropped['run_id'])['line_id'])
        self.assertIsNotNone(line['current_checkpoint_id'])
        self.assertEqual(frozen['head'], answer['original_review_base'])
        again = self.command(case, expect_run=dropped['run_id'])
        self.assertEqual(again['retained'], answer['retained'])
        case.driven(held, again['run_id'])

    def test_03X_middle_run_that_froze_a_newer_checkpoint_carries_that_one(self):
        """Negative: the middle Run DID freeze a newer checkpoint before it
        ended `unable`; that checkpoint, not the older input, is carried."""
        case, held, first, answer = self.replaced_with_retained_input()
        frozen = self.unable_successor(case, held, answer['run_id'], reviewed=True)
        self.assertNotEqual(frozen['producing_attempt'], answer['retained']['producing_attempt'])
        again = self.command(case, expect_run=answer['run_id'])
        self.assertEqual(again['retained'], frozen)
        case.driven(held, again['run_id'])

    def test_stale_expected_run_refuses_without_effects(self):
        case, held, first, failed = self.cancelled_run()
        runs = held['composed'].authority.job_runs(first['work_id'])
        with self.assertRaisesRegex(ContractRefusal, 'is not the current Run'):
            self.command(case, expect_run=str(uuid4()))
        self.unchanged(case, held, first, runs)

    def test_replay_is_idempotent_and_changed_arguments_refuse(self):
        case, held, first, failed = self.cancelled_run()
        request = str(uuid4())
        answer = self.command(case, request_id=request)
        runs = held['composed'].authority.job_runs(first['work_id'])
        again = self.command(case, request_id=request)
        self.assertEqual(again['run_id'], answer['run_id'])
        self.assertEqual({k: v for k, v in again.items() if k != 'next_action'}, {k: v for k, v in answer.items() if k != 'next_action'})
        self.assertEqual(held['composed'].authority.job_runs(first['work_id']), runs)
        with self.assertRaisesRegex(ContractRefusal, 'different arguments'):
            self.command(case, request_id=request, reason='Another reason')
        self.assertEqual(held['composed'].authority.job_runs(first['work_id']), runs)
        self.launched(case, held, first, answer, failed)

    def test_two_concurrent_replacements_of_one_run_have_one_winner(self):
        import threading
        case, held, first, failed = self.cancelled_run()
        gate = threading.Barrier(2)
        outcomes = []
        def attempt():
            gate.wait()
            try:
                outcomes.append(('won', self.command(case)))
            except (ContractRefusal, Refusal) as refusal:
                outcomes.append(('lost', str(refusal)))
        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(sorted(kind for kind, _ in outcomes), ['lost', 'won'], outcomes)
        winner = next(value for kind, value in outcomes if kind == 'won')
        runs = held['composed'].authority.job_runs(first['work_id'])
        self.assertEqual((runs['selected_job_id'], runs['revision']), (winner['run_id'], 2))
        self.launched(case, held, first, winner, failed)

    def test_cancel_retires_a_pending_owner_start_and_replace_run_succeeds(self):
        """Work 039, the live shape of Runs 75a622a3 and 23a3e9b2: an owner
        Start reserved after the pre-launch failure, refused in custody
        preparation before any Authority routing, then `cancel-job`. The
        completed cancel retires it and replace-run needs no manual takeover."""
        from baton_v12.job_manager import cancellation, manual_takeover, owner_phase_start, start_withdrawal
        from tools import replace_run
        case, held, first, failed = PrelaunchCancellation.prelaunch_refused(self)
        owner = case.owner
        actor = dict(authority_uuid=owner.authority_uuid, participant=owner.participant, principal=owner.principal, uid=owner.uid)
        def start(operation):
            # The Job owner's reservation; the installed admission is never
            # reached (live: custody preparation refused before routing).
            return owner_phase_start.request(held['jobs'], held['composed'].authority, case.job, 'implementation',
                                             operation_id=operation, actor=actor, body='Continue.')
        start('start-before-cancel')
        self.assertEqual(len(owner_phase_start.pending(held['jobs'], case.job)), 1)
        cancellation.request(held['jobs'], job_id=case.job, reason='Owner cancels the pre-launch failure')
        case.ticked(held, rounds=3)
        self.assertEqual(owner_phase_start.pending(held['jobs'], case.job), [])
        self.assertEqual([one['state'] for one in start_withdrawal.views(held['jobs'], case.job)], ['retired-by-cancellation'])
        self.assertIsNone(manual_takeover.receipt_of(held['jobs'], case.job))
        self.assertIsNone(replace_run.live_reason(held['jobs'], held['control'], held['composed'].authority, work_id=first['work_id'], run=case.job))
        # A Start requested after the cancel is refused and never pending.
        with self.assertRaisesRegex(ContractRefusal, 'not admitted after an explicit cancellation'):
            start('start-after-cancel')
        self.assertEqual(owner_phase_start.pending(held['jobs'], case.job), [])
        answer = self.command(case)
        self.launched(case, held, first, answer, failed)

    def test_live_run_is_refused_with_its_reason(self):
        from tests.tools.test_parked_work_nomination import JoinedNomination
        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        case.driven(held, case.job)
        runs = held['composed'].authority.job_runs(first['work_id'])
        with self.assertRaisesRegex(ContractRefusal, 'is live: phase implementation is (starting|waiting|running)'):
            self.command(case)
        self.unchanged(case, held, first, runs)


class UpgradeOverAFencedNeverStartedAttempt(TestCase):
    """Work 037 (a): the live deadlock. A build without Work 030's settlement
    fenced a never-started attempt (`cancel-requested`) and could not settle
    it; the runtime upgrade that brings the settlement must not refuse it.
    Real owners; the settlement is withheld as that older build withheld it."""

    def test_a_fenced_never_started_attempt_is_proven_inert_for_the_upgrade(self):
        from baton_v12.job_manager import cancellation, status
        from baton_v12.worker_manager import attempts, intake
        from tools import runtime_upgrade
        case, held, first, failed = PrelaunchCancellation.prelaunch_refused(self)
        withheld = ContractRefusal('refused', 'precondition', 'fixture: a runtime without the Work 030 settlement')
        with mock.patch.object(intake, 'settle_fenced_unstarted', side_effect=withheld):
            cancellation.request(held['jobs'], job_id=case.job, reason='Owner cancels the pre-launch failure')
            case.ticked(held, rounds=3)
        runtime = attempts.attempt_runtime_of(held['control'], failed)
        self.assertEqual((runtime['runtime_id'], runtime['execution_runtime']), (None, 'cancel-requested'))
        self.assertTrue(attempts.provider_home_cessation_of(held['control'], failed)['ended_before_start'])
        self.assertTrue(attempts.execution_inert(held['control'], failed))
        document = status(held['jobs'], held['composed'], observed_at='2099-01-01T00:00:00.000Z')
        self.assertIs(document['canonical'], True)
        stage = next(one for job in document['jobs'] if job['job_id'] == case.job for one in job['stages'] if one['kind'] == 'implementation')
        self.assertEqual((stage['state'], stage['runtime']['execution_runtime']), ('exceptional', 'cancel-requested'))
        mine = dict(document, jobs=[job for job in document['jobs'] if job['job_id'] == case.job])
        self.assertEqual(runtime_upgrade.unresolved(mine), [case.job + '/implementation (exceptional) has a runtime cancel-requested'])
        self.assertEqual(runtime_upgrade.unresolved(mine, inert=lambda one: attempts.execution_inert(held['control'], one['attempt_id'])), [])
        # The upgraded runtime's next pass then settles it (Work 030).
        case.ticked(held, rounds=3)
        self.assertEqual(attempts.attempt_runtime_of(held['control'], failed)['execution_runtime'], 'destroyed')
        self.assertTrue(attempts.execution_inert(held['control'], failed))


class ContainedReplacementAdmission(TestCase):
    """03F: one refused replacement admission never stops the serving tick.

    Real Authority, Run store and creation owners. The refusal itself is an
    interposition on `creation.admit_replacement` for one binding only (the
    live 028 refusal is corrected below, so it can no longer be reproduced).
    """
    def setUp(self):
        from pathlib import Path
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        fixture = self.case.fixture
        self.other = fixture.start(work=fixture.captures[0]['work_id'], task='Selected A', job_id=str(uuid4()),
                                   request_file=str(Path(fixture.root, 'nomination-a.json')))
        self.control = ControlStore.open_readonly(fixture.owned['control_store'], incarnation='s3-contained', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(self.control.close)

    def operands_for(self, prior, work):
        from baton_v12.job_manager import creation, templates
        original = creation.resolution_of(self.store, prior)
        request = templates._request_of(original)
        request['task'] = dict(request['task'], job_id=str(uuid4()), submission_id='replacement-' + str(uuid4()))
        resolution = templates.resolve(request, configuration=templates._configuration_of(original))
        return dict(operation_id=str(uuid4()), instance_id=self.case.fixture.owned['root'], work_id=work, expect_run=prior,
                    expect_revision=1, reason='Retry unchanged acceptance', resolution=resolution,
                    source=creation.project_source_of(self.store, prior), retained=None)

    def status_of(self, store, job_id):
        from baton_v12.job_manager import projection
        from baton_v12.job_manager.reading import _ReadOnly
        document = projection.status(store, _ReadOnly(self.control), observed_at=store._now(), job_ids=[job_id])
        return next(one for one in document['jobs'] if one['job_id'] == job_id)

    def refusing_pair(self):
        from baton_v12.job_manager import creation
        refusing = self.case.accept(self.case.operands(retained=None))
        admitted = self.case.accept(self.operands_for(self.other['job_id'], self.other['work_id']))
        real = creation.admit_replacement
        calls = []
        def admit(store, binding):
            calls.append(binding['operation_id'])
            if binding['operation_id'] == refusing['operation_id']:
                raise ContractRefusal('refused', 'precondition', 'fixture refusal of this one replacement')
            return real(store, binding)
        return refusing, admitted, calls, mock.patch.object(creation, 'admit_replacement', admit)

    def tick(self, store=None):
        """One resume pass; a refusal escaping it is what would stop serve."""
        from baton_v12.job_manager import scheduler
        try:
            scheduler.resume_replacements(store or self.store, self.case.authority, self.control)
        except ContractRefusal as refusal:
            return refusal
        return None

    def test_a_refusing_replacement_does_not_stop_the_tick_and_others_proceed(self):
        refusing, admitted, calls, patched = self.refusing_pair()
        with patched:
            escaped = self.tick()
        self.assertIsNone(escaped, 'one refused replacement stopped the serving tick')
        self.assertEqual(self.case.authority.job_runs(self.other['work_id'])['acting_job_id'], admitted['job_id'])
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], self.case.prior)

    def test_the_refusal_is_visible_on_the_run_with_a_next_action(self):
        from tools import job_observation
        refusing, admitted, calls, patched = self.refusing_pair()
        with patched:
            self.tick()
        shown = self.status_of(self.store, self.case.prior).get('replacement')
        self.assertIsNotNone(shown, 'the refusal is not visible in status')
        self.assertEqual((shown['state'], shown['run_id']), ('refused', refusing['job_id']))
        self.assertIn('fixture refusal of this one replacement', shown['refusal']['message'])
        self.assertIn('withdraw-replacement', shown['next_action'])
        headline, reason = job_observation._job_headline(self.status_of(self.store, self.case.prior), [])
        self.assertEqual(headline, 'REPLACEMENT REFUSED')
        self.assertIn('withdraw-replacement', reason)

    def test_no_hot_loop_retry_only_after_restart_and_admits_once_fixed(self):
        from baton_v12.job_manager import JobStore
        refusing, admitted, calls, patched = self.refusing_pair()
        with patched:
            for _ in range(4):
                self.tick()
            self.assertEqual(calls.count(refusing['operation_id']), 1, 'a refused replacement is retried every tick')
            # A manager restart (new incarnation) retries it exactly once.
            restarted = JobStore.open(self.case.fixture.owned['job_store'], authority_uuid=self.store.authority_uuid,
                                      incarnation='s3-contained-restart', clock=lambda: '2026-09-02T00:00:01.000Z')
            self.addCleanup(restarted.close)
            self.tick(restarted)
            self.tick(restarted)
            self.assertEqual(calls.count(refusing['operation_id']), 2)
        # Once the cause is gone, the next start admits it with no owner action.
        fixed = JobStore.open(self.case.fixture.owned['job_store'], authority_uuid=self.store.authority_uuid,
                              incarnation='s3-contained-fixed', clock=lambda: '2026-09-02T00:00:02.000Z')
        self.addCleanup(fixed.close)
        self.assertIsNone(self.tick(fixed))
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], refusing['job_id'])
        # 03F2: once admitted, the predecessor is superseded (was 'active').
        self.assertEqual(self.status_of(fixed, self.case.prior)['replacement']['state'], 'superseded')


class PreO2OManifestReplacement(TestCase):
    """03F root cause, Job 028's shape: the predecessor's per-Job manifest was
    admitted under the pre-02O Job input projection, so its recorded
    `input_digest` is the legacy identity of that manifest. Real owners; the
    pre-02O projection is selected only while the predecessor is created."""
    def test_legacy_recorded_identity_admits_its_replacement(self):
        from baton_v12.contracts import manifest
        from baton_v12.job_manager import creation, scheduler
        import json
        case = test_run_replacement.Replacement('runTest')
        self.addCleanup(case.doCleanups)
        with mock.patch.object(manifest, 'JOB_INPUT_EXCLUDED', manifest._LEGACY_JOB_INPUT_EXCLUDED):
            case.setUp()
        store = case.store
        snapshots = [store.operation_record(kind + ':' + case.prior) for kind in (creation.SOURCE_SNAPSHOT, creation.START_SNAPSHOT)]
        derived = json.loads(json.loads(next(one for one in snapshots if one is not None)['result'])['derived'])
        recorded = creation.resolution_of(store, case.prior)['submission']['jobs'][0]['input_digest']
        # Precondition: the shape the live refusal named -- a per-Job manifest
        # whose current identity differs from the identity the Run recorded.
        self.assertIn('input_manifest', derived)
        self.assertNotEqual(manifest.job_input_identity(derived['input_manifest']), recorded)
        self.assertTrue(manifest.names_job_input(derived['input_manifest'], recorded))
        control = ControlStore.open_readonly(case.fixture.owned['control_store'], incarnation='s3-legacy', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(control.close)
        binding = case.accept(case.operands(retained=None))
        before = creation.job_task_of(store, case.prior)
        try:
            scheduler.resume_replacements(store, case.authority, control)
        except ContractRefusal as refusal:
            self.fail('the 028-shaped replacement was refused: ' + refusal.message)
        self.assertEqual(case.authority.job_runs(case.work)['acting_job_id'], binding['job_id'])
        self.assertEqual(creation.job_task_of(store, binding['job_id']), before)
        self.assertEqual(creation.resolution_of(store, binding['job_id'])['submission']['jobs'][0]['input_digest'], recorded)


class ReplacementWithdrawal(TestCase):
    """03F owner verb: withdraw an unadmitted replacement reservation."""
    def setUp(self):
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        self.control = ControlStore.open_readonly(self.case.fixture.owned['control_store'], incarnation='s3-withdraw', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(self.control.close)

    def withdraw(self, binding, reason='Replacement admission refused; abandon it'):
        return run_replacement.withdraw(self.store, self.case.authority, self.case.owner, work_id=self.case.work, run=binding['job_id'], reason=reason)

    def test_01L_S6c_an_admitted_fence_names_the_scheduler_pass_and_status(self):
        """Not `manager serve` (refused now): the scheduler records the
        predecessor superseded on its next pass, and `status` shows it."""
        from baton_v12.job_manager import scheduler
        binding = self.case.accept(self.case.operands(retained=None))
        with mock.patch.object(run_replacement, 'supersede_admitted', return_value=None):
            scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertIsNotNone(self.store.operation_record(run_replacement.ADMITTED + ':' + binding['operation_id']))
        with self.assertRaises(ContractRefusal) as raised:
            run_replacement.require_unfenced(self.store._connection, self.case.prior)
        self.assertIn('the scheduler records Run ' + self.case.prior + ' as superseded on its next pass; Template, not runnable as '
                      "shown; first replace <instance.json>: `baton-v12-stack status --instance '<instance.json>'` shows it", raised.exception.message)
        self.assertNotIn('manager serve', raised.exception.message)

    def test_withdraw_before_admission_unfences_and_allows_another_replacement(self):
        from baton_v12.job_manager import scheduler
        binding = self.case.accept(self.case.operands(retained=None))
        self.assertIsNotNone(run_replacement.fence_in(self.store._connection, self.case.prior))
        receipt = self.withdraw(binding)
        self.assertEqual(receipt['predecessor'], self.case.prior)
        runs = self.case.authority.job_runs(self.case.work)
        self.assertEqual((runs['selected_job_id'], runs['acting_job_id']), (self.case.prior, self.case.prior))
        self.assertIsNone(run_replacement.fence_in(self.store._connection, self.case.prior))
        run_replacement.require_unfenced(self.store._connection, self.case.prior)
        # Never admitted afterwards, however often the manager ticks.
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertIsNone(self.store.operation_record(run_replacement.ADMITTED + ':' + binding['operation_id']))
        self.assertEqual(submission.stages_of(self.store, binding['job_id']), [])
        # The ended predecessor can be replaced again, and that one is admitted.
        again = self.case.accept(self.case.operands(retained=None, expect_revision=runs['revision']))
        self.store.run_lineage()
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], again['job_id'])

    def test_withdraw_replays_exactly_and_refuses_changed_reason(self):
        binding = self.case.accept(self.case.operands(retained=None))
        first = self.withdraw(binding)
        self.assertEqual(self.withdraw(binding), first)
        changed = self.withdraw(binding, reason='A different reason')
        self.assertEqual(changed['reason'], first['reason'])
        self.assertIn('original reason', changed['note'])

    def test_wrong_run_names_the_reserved_replacement_and_its_command(self):
        binding = self.case.accept(self.case.operands(retained=None))
        with self.assertRaisesRegex(ContractRefusal, 'reserved replacement is Run ' + binding['job_id'] + '.*replacement.run_id.*withdraw-replacement'):
            run_replacement.withdraw(self.store, self.case.authority, self.case.owner, work_id=self.case.work, run=str(uuid4()), reason='x')
        self.withdraw(binding)
        with self.assertRaisesRegex(ContractRefusal, 'no unadmitted replacement.*replacement.run_id.*job close.*replace-run'):
            run_replacement.withdraw(self.store, self.case.authority, self.case.owner, work_id=self.case.work, run=str(uuid4()), reason='x')

    def test_crash_between_halves_heals_on_the_next_tick_and_status_never_offers_a_refusing_close(self):
        from baton_v12.authority import run_selection
        from baton_v12.job_manager import scheduler, projection
        from baton_v12.job_manager.reading import _ReadOnly
        binding = self.case.accept(self.case.operands(retained=None))
        with mock.patch.object(run_selection, 'complete_withdrawal', side_effect=RuntimeError('injected crash between halves')):
            with self.assertRaisesRegex(RuntimeError, 'injected crash'):
                self.withdraw(binding)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['selected_job_id'], binding['job_id'])
        def shown():
            document = projection.status(self.store, _ReadOnly(self.control), observed_at=self.store._now(), job_ids=[self.case.prior])
            return next(one for one in document['jobs'] if one['job_id'] == self.case.prior)['replacement']
        self.assertEqual(shown()['state'], 'withdrawing')
        self.assertNotIn('job close', shown()['next_action'])
        self.assertIn('withdraw-replacement', shown()['next_action'])
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        runs = self.case.authority.job_runs(self.case.work)
        self.assertEqual(runs['selected_job_id'], self.case.prior)
        self.assertEqual(shown()['state'], 'withdrawn')
        self.assertIn('job close', shown()['next_action'])
        self.assertIsNone(self.store.operation_record(run_replacement.ADMITTED + ':' + binding['operation_id']))
        again = self.case.accept(self.case.operands(retained=None, expect_revision=runs['revision']))
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], again['job_id'])

    def test_withdraw_is_refused_once_admitted(self):
        from baton_v12.job_manager import scheduler
        binding = self.case.accept(self.case.operands(retained=None))
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        with self.assertRaisesRegex(ContractRefusal, 'already admitted.*job status .*job cancel .* --run '):
            self.withdraw(binding)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], binding['job_id'])


class InterruptedWithdrawal(TestCase):
    """03F: only the Run-store half committed; a second withdraw (other reason) finishes it."""
    def test_second_withdraw_completes_with_recorded_reason_and_replace_run_works(self):
        from baton_v12.authority import run_selection
        from baton_v12.job_manager import scheduler
        case = test_run_replacement.Replacement('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        control = ControlStore.open_readonly(case.fixture.owned['control_store'], incarnation='s3-interrupted', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(control.close)
        binding = case.accept(case.operands(retained=None))
        with mock.patch.object(run_selection, 'complete_withdrawal', side_effect=RuntimeError('injected crash after the Run-store half')):
            with self.assertRaises(RuntimeError):
                run_replacement.withdraw(case.store, case.authority, case.owner, work_id=case.work, run=binding['job_id'], reason='Recorded reason')
        self.assertEqual(case.authority.job_runs(case.work)['selected_job_id'], binding['job_id'])
        finished = run_replacement.withdraw(case.store, case.authority, case.owner, work_id=case.work, run=binding['job_id'], reason='Another reason')
        self.assertEqual(finished['reason'], 'Recorded reason')
        self.assertEqual(finished['selection']['reason'], 'Recorded reason')
        runs = case.authority.job_runs(case.work)
        self.assertEqual(runs['selected_job_id'], case.prior)
        again = case.accept(case.operands(retained=None, expect_revision=runs['revision']))
        scheduler.resume_replacements(case.store, case.authority, control)
        self.assertEqual(case.authority.job_runs(case.work)['acting_job_id'], again['job_id'])


class RefusedWithdrawalHealing(TestCase):
    """03F: a refused tick heal of a half-done withdrawal is recorded and shown."""
    def test_refused_heal_is_recorded_once_and_shown_on_withdrawing_status(self):
        from baton_v12.authority import run_selection
        from baton_v12.job_manager import projection, scheduler
        from baton_v12.job_manager.reading import _ReadOnly
        case = test_run_replacement.Replacement('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        control = ControlStore.open_readonly(case.fixture.owned['control_store'], incarnation='s3-heal', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(control.close)
        binding = case.accept(case.operands(retained=None))
        with mock.patch.object(run_selection, 'complete_withdrawal', side_effect=RuntimeError('crash after the Run-store half')):
            with self.assertRaises(RuntimeError):
                run_replacement.withdraw(case.store, case.authority, case.owner, work_id=case.work, run=binding['job_id'], reason='Recorded reason')
        calls = []
        def refuse(*args, **kwargs):
            calls.append(1)
            raise Refusal('fixture refusal of the Authority half')
        with mock.patch.object(run_selection, 'complete_withdrawal', refuse):
            for _ in range(3):
                scheduler.resume_replacements(case.store, case.authority, control)
        self.assertEqual(len(calls), 1)
        document = projection.status(case.store, _ReadOnly(control), observed_at=case.store._now(), job_ids=[case.prior])
        shown = next(one for one in document['jobs'] if one['job_id'] == case.prior)['replacement']
        self.assertEqual(shown['state'], 'withdrawing')
        self.assertIn('fixture refusal of the Authority half', shown['refusal']['message'])
        self.assertIn('withdraw-replacement', shown['next_action'])


class SupersededPredecessor(TestCase):
    """03F2: an admitted replacement supersedes its predecessor (03H: kept as history, not archived).

    Real Authority, Run store, scheduler, closure and projection owners. The
    pre-fix shape (admitted, no disposition) is produced by the real
    single-binding admission step `scheduler._resume_one`.
    """
    setUp = ContainedReplacementAdmission.setUp
    operands_for = ContainedReplacementAdmission.operands_for
    status_of = ContainedReplacementAdmission.status_of
    tick = ContainedReplacementAdmission.tick

    def close(self, job_id, operation='close-superseded'):
        from baton_v12.job_manager import owner_closure
        participant = run_replacement.receipt(self.store, self.reserved['operation_id'], run_replacement.RESERVE)['actor']['participant']
        actor = dict(authority_uuid=self.store.authority_uuid, participant=participant,
                     principal=self.case.authority.principal_of(participant), uid=0)
        return owner_closure.close(self.store, self.case.authority, self.control, job_id, operation_id=operation, comment='replaced', actor=actor)

    def accept(self, operands=None):
        binding = self.case.accept(operands or self.case.operands(retained=None))
        self.reserved = binding
        return binding

    def admit_pre_fix(self, binding):
        from baton_v12.job_manager import scheduler
        scheduler._resume_one(self.store, self.case.authority, self.control, binding)
        self.assertEqual(self.case.authority.job_runs(binding['work_id'])['acting_job_id'], binding['job_id'])

    def assert_superseded(self, prior, successor, store=None):
        from baton_v12.job_manager import job_archive
        from tools import job_observation
        shown = self.status_of(store or self.store, prior)
        self.assertEqual((shown.get('superseded') or {}).get('superseded_by'), successor, 'the replaced Run has no superseded disposition')
        record = shown['superseded']
        owner = record['requested_by']['participant']
        self.assertTrue(owner)
        self.assertEqual(record['requested_by']['request_id'], record['operation_id'])
        # The tick records it: the manager incarnation, never the owner.
        self.assertEqual(record['recorded_by'], dict(manager_incarnation=(store or self.store).incarnation))
        wording = 'replaced by ' + owner + '; superseded recorded by manager ' + (store or self.store).incarnation + ' at ' + record['recorded_at']
        self.assertEqual(record['summary'], wording)
        self.assertEqual(shown['replacement']['state'], 'superseded')
        # 03H: a superseded Run is never archived on its own (03L collapses it out of list rows).
        self.assertFalse(shown['archived'])
        document = dict(jobs=[shown])
        self.assertEqual(job_archive.select(document, 'visible')['jobs'], [shown])
        self.assertEqual(job_archive.select(document, 'archived')['jobs'], [])
        headline, reason = job_observation._job_headline(shown, [])
        self.assertEqual(headline, 'SUPERSEDED')
        self.assertEqual(job_observation.index_status(shown, dict(headline=headline, headline_reason=reason))[0], 'SUPERSEDED')
        self.assertIn(successor, reason)
        self.assertIn(wording, reason)

    def real_document(self):
        """The status read the TUI and `status` consume: the Run store projection joined with the real Work read."""
        from baton_v12.job_manager import projection, project_views
        from baton_v12.job_manager.reading import _ReadOnly
        document = projection.status(self.store, _ReadOnly(self.control), observed_at=self.store._now())
        owned = self.case.fixture.owned
        return project_views.catalog(document, owned['authority_store'], self.store.authority_uuid, self.store)

    def test_two_runs_of_one_job_list_as_one_row_with_the_current_run(self):
        """03L (owner 2026-12-13): the list is Job -> current Run; older Runs only in detail."""
        from baton_v12.job_manager import job_archive
        from tools import job_tui, job_viewer, stack
        from tests.tools.test_job_tui import Fed, read
        binding = self.accept()
        self.tick()
        current, prior = binding['job_id'], self.case.prior
        document = self.real_document()
        work = next(one for one in document['works'] if one['work_id'] == self.case.work)
        # The nomination still names the FIRST Run; the Authority's current selection names the replacement.
        self.assertEqual(work['job_id'], prior)
        self.assertEqual(work['run_selection']['acting_job_id'], current)
        mine = lambda ids: [one for one in ids if one in (prior, current)]
        for mode in ('visible', 'all'):
            self.assertEqual(mine(job_tui.view_of(job_viewer.Snapshot(document, received_at=0, connected=True), archive=mode).ids()), [current])
        listed = '\n'.join(job_viewer.render_list(job_viewer.read_snapshot(dict(document, archive_filter='all'), received_at=0), now=0, wall_now=0))
        self.assertIn('Earlier Runs: ' + prior + ' SUPERSEDED', listed)
        self.assertNotIn('Earlier Runs: ' + current, listed)
        out = io.StringIO()
        stack._print_job_outcomes(dict(state='fresh', canonical=True, document=document), out)
        self.assertIn('Earlier Runs: ' + prior + ' SUPERSEDED', out.getvalue())
        # The older Run stays reachable in detail by its full UUID, and in the Job's detail facts.
        self.assertIn(prior, '\n'.join(job_viewer.render_detail(job_viewer.read_snapshot(document, received_at=0), prior, now=0, wall_now=0)))
        rows = {key: seen for key, seen, _ in job_tui.view_of(job_viewer.Snapshot(document, received_at=0, connected=True)).jobs}
        self.assertEqual(rows[current]['earlier_runs'], [prior])
        self.assertNotIn(prior, rows)
        # TUI search and next/back land on the Job's current Run.
        session = job_tui.Session(Fed(document))
        self.addCleanup(session.close)
        read(session)
        for text in (work['display_id'], self.case.work):
            session.key('search')
            session.key('text:' + text)
            session.key('open')
            session.key('next')
            self.assertEqual(session.state.job_id, current, text)
            self.assertIn(current, job_tui.search_hits(session.view, text))
            self.assertNotIn(prior, job_tui.search_hits(session.view, text))
            session.key('back')
        # An archived Job hides every one of its Runs, the current one included.
        _, visibility = job_archive.decide([one for one in document['jobs'] if one['job_id'] in (prior, current)], {self.case.work: dict(work_id=self.case.work, archived=True)}, {})
        archived = dict(document, jobs=[dict(one, archived=visibility[one['job_id']][0]) if one['job_id'] in visibility else one for one in document['jobs']])
        self.assertEqual(mine(job_tui.view_of(job_viewer.Snapshot(archived, received_at=0, connected=True)).ids()), [])
        self.assertEqual(mine(job_tui.view_of(job_viewer.Snapshot(archived, received_at=0, connected=True), archive='archived').ids()), [current])

    def test_a_pending_replacement_leaves_the_live_predecessor_current(self):
        """The Authority may select a reserved, unadmitted replacement with no row: fall back to the latest not superseded."""
        from tools import job_tui, job_viewer
        binding = self.accept()
        document = self.real_document()
        work = next(one for one in document['works'] if one['work_id'] == self.case.work)
        self.assertEqual(work['run_selection']['selected_job_id'], binding['job_id'])
        self.assertNotIn(binding['job_id'], {one['job_id'] for one in document['jobs']})
        self.assertIn(self.case.prior, job_tui.view_of(job_viewer.Snapshot(document, received_at=0, connected=True)).ids())

    def test_admitted_replacement_supersedes_its_predecessor_without_archiving_it(self):
        binding = self.accept()
        self.assertIsNone(self.tick())
        self.assert_superseded(self.case.prior, binding['job_id'])

    def test_close_of_a_superseded_run_returns_its_receipt_idempotently(self):
        binding = self.accept()
        self.tick()
        try:
            first = self.close(self.case.prior)
            again = self.close(self.case.prior, operation='close-superseded-again')
        except ContractRefusal as refusal:
            self.fail('close-job refused a superseded Run: ' + refusal.message)
        self.assertEqual(first, again)
        self.assertEqual((first['job_id'], first['superseded_by']), (self.case.prior, binding['job_id']))
        self.assertEqual(first['recorded_by'], dict(manager_incarnation=self.store.incarnation))
        self.assertTrue(first['summary'].startswith('replaced by ' + first['requested_by']['participant'] + '; superseded recorded by manager '))

    def test_unadmitted_fence_refusal_names_withdraw_replacement(self):
        binding = self.accept()
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement reservation.*job withdraw-replacement '
                                    + self.case.work + " --instance '<instance.json>' --expect-run " + binding['job_id']):
            self.close(self.case.prior)

    def test_already_admitted_replacements_heal_on_the_next_tick(self):
        binding = self.accept()
        self.admit_pre_fix(binding)
        self.assertNotIn('superseded', self.status_of(self.store, self.case.prior))
        self.assertIsNone(self.tick())
        self.assert_superseded(self.case.prior, binding['job_id'])

    def test_healing_is_contained_per_item(self):
        refusing = self.accept()
        other = self.case.accept(self.operands_for(self.other['job_id'], self.other['work_id']))
        self.admit_pre_fix(refusing)
        self.admit_pre_fix(other)
        real = self.store.transact
        calls = []
        def transact(operation, kind, signature, action):
            if kind == 'run-replacement.superseded' and refusing['operation_id'] in operation:
                calls.append(operation)
                raise ContractRefusal('refused', 'precondition', 'fixture refusal of this one disposition')
            return real(operation, kind, signature, action)
        with mock.patch.object(self.store, 'transact', transact):
            self.assertIsNone(self.tick(), 'one refused disposition stopped the serving tick')
            self.assertIsNone(self.tick())
        self.assert_superseded(self.other['job_id'], other['job_id'])
        self.assertNotIn('superseded', self.status_of(self.store, self.case.prior))
        self.assertEqual(len(calls), 1, 'a refused disposition is retried every tick')


class PrelaunchReviewCancellation(TestCase):
    """Work 03Q: the live shape of Run 9641e7c6 (02M), real owners.

    The implementation completes; the review's FIRST launch fails before its
    runtime started and the call's return is lost. SIMULATION: the lost
    return is produced by withholding `admission_drain.end_effect` for that
    launch; the provider and engine are the fixture's deterministic ones.
    The owner then cancels and replaces the Run."""

    def lost_review_launch(self):
        from tests.tools.test_parked_work_nomination import JoinedNomination
        from tools import single_worker
        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        old = case.driven(held, case.job)
        self.assertEqual(case.turn(held, 'implementation', old['attempt_id'], case.job), 0)
        actual, real_end = single_worker.layout_delivery, admission_drain.end_effect
        def refuse_review(given, group):
            if given.get('launch_role') == 'review':
                raise ContractRefusal('policy', 'denied', 'fixture credential registry mode refusal')
            return actual(given, group)
        def lost(store, intent):
            return None if intent.get('action') == 'launch' else real_end(store, intent)
        with mock.patch.object(single_worker, 'layout_delivery', side_effect=refuse_review), \
                mock.patch.object(admission_drain, 'end_effect', side_effect=lost):
            case.driven(held, case.job, kind='review', want='exceptional')
        failed = episodes.live_of(held['jobs'], case.job + '/review')['attempt_id']
        return case, held, first, failed

    def barrier(self, held, first, case):
        from baton_v12.job_manager import scheduler
        return scheduler.replacement_barrier(held['jobs'], held['composed'].authority, held['control'],
                                             dict(work_id=first['work_id'], predecessor=case.job, job_id=case.job))['holds']

    def test_lost_review_launch_cancel_then_replace_run_passes_the_whole_barrier(self):
        from baton_v12.job_manager import cancellation
        case, held, first, failed = self.lost_review_launch()
        cancellation.request(held['jobs'], job_id=case.job, reason='Owner cancels the pre-launch review failure')
        case.ticked(held, rounds=4)
        self.assertEqual(self.barrier(held, first, case), [])
        answer = ReplaceRunCommand.command(self, case, job=held['composed'].authority.work_display_id(first['work_id']))
        self.assertEqual(answer['predecessor'], case.job)

    def test_a_raising_authority_crossing_is_contained_and_settled_on_a_later_tick(self):
        from baton_v12.authority import Refusal
        from baton_v12.job_manager import cancellation
        case, held, first, failed = self.lost_review_launch()
        composed = held['composed']
        real = composed.settle_prelaunch_custody
        calls = []
        def flaky(stage, *, reason):
            calls.append(stage['attempt_id'])
            if len(calls) == 1:
                raise Refusal('fixture: Authority unavailable')
            if len(calls) == 2:
                raise OSError('fixture: Authority socket reset')
            return real(stage, reason=reason)
        with mock.patch.object(composed, 'settle_prelaunch_custody', side_effect=flaky):
            cancellation.request(held['jobs'], job_id=case.job, reason='Owner cancels the pre-launch review failure')
            case.ticked(held, rounds=5)  # raises nothing: serve keeps running
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual(self.barrier(held, first, case), [])

    def test_an_attached_runtime_is_skipped_by_the_real_settlement_and_holds(self):
        """Negative, real settlement: only the runtime READ is simulated to show
        an attached runtime for the failed review attempt."""
        from baton_v12.job_manager import cancellation
        from baton_v12.worker_manager import attempts
        case, held, first, failed = self.lost_review_launch()
        real = attempts.attempt_runtime_of
        def attached(control, attempt):
            found = real(control, attempt)
            return dict(found, runtime_id='container-attached') if attempt == failed and found else found
        with mock.patch.object(attempts, 'attempt_runtime_of', side_effect=attached):
            cancellation.request(held['jobs'], job_id=case.job, reason='Owner cancels')
            case.ticked(held, rounds=4)
        self.assertEqual(real(held['control'], failed)['cleanup'], 'pending')
        self.assertIn('offer-' + failed[len('attempt-'):], [hold['identity'] for hold in self.barrier(held, first, case)])

    def test_an_absent_or_unreadable_assignment_read_fences_and_never_finishes(self):
        """(c): without positive evidence that the exact generation ended, the
        owner fences through the Authority and never takes the unfenced finish.
        The worker seam is called directly on the never-started (unfenced)
        attempt; simulated: only the Authority projection read."""
        from baton_v12.worker_manager import attempts, authority_port, intake
        for answer in ('absent', 'raises', 'superseded'):
            with self.subTest(answer=answer):
                case, held, first, failed = self.lost_review_launch()
                stage = episodes.attempting(submission.stages_of(held['jobs'], case.job)[1],
                                            episodes.live_of(held['jobs'], case.job + '/review'))
                self.assertEqual(stage['attempt_id'], failed)
                real = authority_port.AuthorityPort.project_work
                generation = attempts.attempt_runtime_of(held['control'], failed)['assignment']['generation']
                def read(port, work_id):
                    if answer == 'raises':
                        raise OSError('fixture: unreadable projection')
                    counter = generation + 1 if answer == 'superseded' else None
                    return dict(real(port, work_id), generation_counter=counter, fenced_generations=None)
                finished = mock.Mock(side_effect=intake.finish_prelaunch_unfenced)
                with mock.patch.object(authority_port.AuthorityPort, 'project_work', autospec=True, side_effect=read), \
                        mock.patch.object(intake, 'finish_prelaunch_unfenced', finished):
                    if answer == 'raises':
                        with self.assertRaises(OSError):
                            held['composed'].settle_prelaunch_custody(stage, reason='Owner cancels')
                    else:
                        held['composed'].settle_prelaunch_custody(stage, reason='Owner cancels')
                runtime = attempts.attempt_runtime_of(held['control'], failed)
                if answer == 'superseded':
                    finished.assert_called_once()
                    self.assertEqual((runtime['execution_runtime'], runtime['cleanup']), ('not-started', 'complete'))
                elif answer == 'absent':
                    finished.assert_not_called()
                    self.assertEqual((runtime['execution_runtime'], runtime['cleanup']), ('destroyed', 'complete'))
                    self.assertIsNone(held['composed'].authority.assignment_of(first['work_id']))
                else:
                    finished.assert_not_called()
                    self.assertEqual((runtime['execution_runtime'], runtime['cleanup']), ('not-started', 'pending'))
