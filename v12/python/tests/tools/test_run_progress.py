"""04N: deterministic Run counters, real journals and pure terminal snapshots."""
import copy
import io
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from baton_v12.job_manager import JobStore, episodes, run_progress, reading, job_signature
from tests.job_manager import test_review_verdicts as verdicts, test_native_handoffs as handoffs
from tests.tools import test_job_tui as tui
from tools import job_observation, job_tui, job_viewer, stack


class RecordedRounds(unittest.TestCase):
    def setUp(self):
        self.case = verdicts.AVerdictIsShownOnlyForItsOwnAttemptAndCandidate()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.jobs = JobStore.open(str(Path(self.temp.name, 'jobs.sqlite3')), authority_uuid='a' * 32, incarnation='test', clock=lambda: tui.NOW)
        self.addCleanup(self.jobs.close)
        self.stages = [dict(stage_id='run/review', kind='review', episodes=[])]

    def round(self, line, number, prior=None, disposition='changes-requested'):
        self.case.store._clock = lambda: f'2026-12-15T12:00:{number:02d}.000Z'
        result = self.case.round(line, number, prior=prior, disposition=disposition)
        self.stages[0]['episodes'].append(dict(episode=number, attempt_id=f'review-attempt-{number}'))
        return result

    def count(self):
        return reading._ReadOnly(self.case.store).review_rounds(self.jobs, 'run', self.stages)

    def test_first_attempt_and_two_reviews_then_acceptance(self):
        line = self.case.cycles.line()
        self.assertEqual(self.count(), 0)
        first, _, one = self.round(line, 1)
        self.assertEqual(self.count(), 1)
        second, _, two = self.round(line, 2, first['checkpoint_id'])
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.count(), 2, 'refresh is read-only and idempotent')
        self.round(line, 3, second['checkpoint_id'], 'accepted')
        self.assertEqual(self.count(), 0)
        self.assertEqual(len(self.case.store._connection.execute('SELECT * FROM checkpoint_verdicts').fetchall()), 3)

    def test_recorded_correction_does_not_count_its_verdict_twice(self):
        line = self.case.cycles.line()
        checkpoint, _, verdict = self.round(line, 1)
        # A deterministic Job-journal fixture; the review itself is recorded by
        # the real custody owner above. No scheduler execution is claimed.
        correction = dict(job_id='run', verdict_id=verdict['verdict_id'], corrected_at='2026-12-15T12:00:02.000Z')
        self.jobs.transact('test-correction', episodes.CORRECT_KIND, job_signature(episodes.CORRECT_KIND, correction), lambda connection: correction)
        self.assertEqual(self.count(), 1)
        self.assertEqual(run_progress.review_rounds(self.jobs, self.case.store, 'replacement', []), 0)

    def test_094_the_exchange_reads_each_review_attempts_own_recorded_verdicts(self):
        # The real verdict owner records both rounds; the reader returns each attempt's own, with its
        # findings read from the locator the verdict retains (said with its path when the file is absent).
        line = self.case.cycles.line()
        first, _, one = self.round(line, 1)
        _, _, two = self.round(line, 2, first['checkpoint_id'], 'accepted')
        for attempt, verdict, disposition in (('review-attempt-1', one, 'changes-requested'), ('review-attempt-2', two, 'accepted')):
            [held] = run_progress._verdicts(self.case.store, attempt)
            self.assertEqual((held['verdict_id'], held['disposition']), (verdict['verdict_id'], disposition))
            self.assertRegex(held['recorded_at'], r'^2026-12-15T12:00:0[12]')
            self.assertEqual(set(held['findings']), {'path', 'text', 'problem'})
            self.assertTrue(held['findings']['text'] is not None or held['findings']['path'], held['findings'])
            # The round is the reviewed checkpoint's writer's attempt, read from the verdict's own checkpoint.
            from baton_v12.worker_manager import review_cycles
            writer = review_cycles.writer_of(self.case.store, review_cycles.checkpoint_of(self.case.store, verdict['checkpoint_id'])['writer_id'])
            self.assertEqual(held['reviewed_attempt'], writer['runtime_attempt_id'])
            self.assertIsNotNone(held['reviewed_attempt'])
        self.assertEqual(run_progress._verdicts(self.case.store, 'review-attempt-3'), [])
        self.assertIsNone(run_progress._response(self.case.store, 'never-ran'), 'no sealed result: no report')
        self.assertEqual(run_progress.exchange(self.jobs, self.case.store, 'run'), {'job_id': 'run', 'stages': []})

    def test_missing_control_or_refused_history_is_unknown(self):
        self.assertIsNone(run_progress.review_rounds(self.jobs, None, 'run', self.stages))
        line = self.case.cycles.line()
        _, _, verdict = self.round(line, 1)
        self.case.store._connection.execute('UPDATE checkpoint_verdicts SET disposition = ? WHERE verdict_id = ?', ('accepted', verdict['verdict_id']))
        self.assertIsNone(self.count())

    def test_finding_request_counts_once_across_continuation(self):
        case = handoffs.HandoffCase()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        held = case.yielded(kind='finding-request')
        stages = [dict(stage_id='job-a/implementation', kind='implementation', episodes=[dict(episode=held['episode'], attempt_id=held['round']['attempt_id'])])]
        self.assertEqual(run_progress.review_rounds(case.jobs, case.control, 'job-a', stages), 1)
        case.answered(held)
        handoffs.native_handoffs.advance_continuation(case.jobs, case.control, case.authority, job_id='job-a')
        self.assertEqual(run_progress.review_rounds(case.jobs, case.control, 'job-a', stages), 1)


class AStoreThatCannotAnswer(unittest.TestCase):
    """04N fix-up: an unreadable store makes its Job's count unknown ('?');
    the status read still answers for every Job, and corrections are read
    once per status build, not once per Job."""

    def setUp(self):
        import sqlite3
        from tests.job_manager import fixtures
        self.sqlite3, self.fixtures = sqlite3, fixtures
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.jobs = JobStore.open(str(Path(self.temp.name, 'jobs.sqlite3')), authority_uuid=fixtures.UUID, incarnation='jobs-1', clock=lambda: fixtures.NOW)
        self.addCleanup(self.jobs.close)
        fixtures.admitted_submit(self.jobs, fixtures.submission(jobs=[fixtures.job('job-a'), fixtures.job('job-b')]))
        correction = dict(job_id='job-a', verdict_id='verdict-a', corrected_at='2026-09-02T00:00:01.000Z')
        self.jobs.transact('correct-a', episodes.CORRECT_KIND, job_signature(episodes.CORRECT_KIND, correction), lambda connection: correction)
        from baton_v12.worker_manager import ControlStore
        self.control = ControlStore.open(str(Path(self.temp.name, 'control.sqlite3')), incarnation='manager-1', clock=lambda: fixtures.NOW)
        self.addCleanup(self.control.close)

    def status(self, broken=()):
        """A status build whose control store cannot answer for `broken` Jobs:
        a review attempt is shown for each, and the review-attachment table is gone."""
        from baton_v12.job_manager import projection
        control, gathered = self.control, []

        class Operations(self.fixtures.FakeOperations):
            def review_rounds(self, store, job_id, stages, **named):
                gathered.append(named.get('gathered'))
                if job_id in broken:
                    stages = [dict(stage_id=job_id + '/review', kind='review', episodes=[dict(episode=1, attempt_id=job_id + '-review-1')])]
                return run_progress.review_rounds(store, control, job_id, stages, **named)
        document = projection.status(self.jobs, Operations(), observed_at=self.fixtures.NOW)
        return {one['job_id']: one.get('review_rounds') for one in document['jobs']}, gathered

    def test_an_operational_error_is_unknown_for_that_job_only(self):
        self.control._connection.execute('DROP TABLE review_attachments')
        with self.assertRaises(self.sqlite3.OperationalError):
            self.control._connection.execute('SELECT * FROM review_attachments')
        rounds, _ = self.status(broken=('job-b',))
        self.assertEqual(rounds, {'job-a': 1, 'job-b': None})
        run = tui.running_job('run-1')
        run['review_rounds'] = rounds['job-b']
        self.assertTrue(job_observation.run_progress(run).endswith('/?'))

    def test_corrections_that_cannot_be_read_are_unknown_never_zero(self):
        def refuse(*args, **kwargs):
            raise self.sqlite3.OperationalError('database is locked')
        with unittest.mock.patch.object(run_progress, 'read_rows', refuse):
            self.assertEqual(run_progress.corrections(self.jobs), run_progress.UNAVAILABLE)
            self.assertIsNone(run_progress.review_rounds(self.jobs, self.control, 'job-a', []))
            rounds, _ = self.status()
        self.assertEqual(rounds, {'job-a': None, 'job-b': None})

    def test_corrections_are_gathered_once_per_status_build(self):
        real, calls = run_progress.corrections, []

        def counted(store):
            calls.append(store)
            return real(store)
        with unittest.mock.patch.object(run_progress, 'corrections', counted):
            rounds, gathered = self.status()
        self.assertEqual(rounds, {'job-a': 1, 'job-b': 0})
        self.assertEqual(len(calls), 1)
        self.assertEqual(gathered, [{'job-a': {'verdict-a': '2026-09-02T00:00:01.000Z'}}] * 2)
        # Alone (no gathered map), one Job still reads its own corrections.
        self.assertEqual(run_progress.review_rounds(self.jobs, self.control, 'job-a', []), 1)


class CounterViews(unittest.TestCase):
    def run_doc(self, episode=1, rounds=0):
        run = tui.running_job('run-1')
        stage = run['stages'][0]
        stage['episode'] = episode
        stage['episodes'] = [dict(episode=i, attempt_id=stage['attempt_id'] if i == episode else f'old-{i}') for i in range(1, episode + 1)]
        run['review_rounds'] = rounds
        stage['allocation']['episode'] = episode
        return run

    def test_first_and_retried_phase_share_all_summary_surfaces(self):
        for attempt, rounds in ((1, 0), (3, 2)):
            run = self.run_doc(attempt, rounds)
            doc = tui.document(run)
            snapshot = job_viewer.Snapshot(doc, received_at=100)
            expected = f'impl/{attempt}/{rounds}'
            observed = job_observation.job_view(doc, run)
            self.assertEqual(observed['progress'], expected)
            self.assertIn(expected, observed['summary'])
            self.assertTrue(any(line.startswith('JOB ') and expected in line for line in job_viewer.render_list(snapshot, now=100)))
            stream = io.StringIO()
            stack._print_job_outcomes(dict(state='fresh', canonical=True, document=doc), stream)
            self.assertIn(expected, stream.getvalue())
            view = job_tui.view_of(snapshot)
            for width in (60, 80, 160):
                blocks, _, _ = job_tui._list_blocks(job_tui.settle(job_tui.State(), view), view, width)
                self.assertIn(expected, '\n'.join(blocks[0]))
                self.assertIn('PROGRESS', '\n'.join(blocks[0]))
                self.assertTrue(all(len(line) <= width for line in blocks[0]))

    def test_missing_facts_never_become_zero_or_a_guessed_attempt(self):
        run = self.run_doc()
        del run['review_rounds']
        run['stages'][0]['episodes'] = []
        self.assertEqual(job_observation.run_progress(run), 'impl/?/?')
        run['review_rounds'] = True
        self.assertEqual(job_observation.run_progress(run), 'impl/?/?')
        run['stages'].append(copy.deepcopy(run['stages'][0]))
        self.assertEqual(job_observation.run_progress(run), '?/?/?')
        # Damaged fields degrade to '?', never raise (a dict kind is unhashable).
        damaged = self.run_doc()
        damaged['stages'][0]['kind'] = {'not': 'a kind'}
        self.assertEqual(job_observation.run_progress(damaged), '?/1/0')
        self.assertEqual(job_observation.run_progress('not a job'), '?/?/?')

    def host_run(self, state='open', closure=None):
        run = self.run_doc()
        run['stages'] = []
        run['host'] = dict(managed=True, current='implementation', closure=closure,
                           phases=[dict(phase='implementation', state=state)])
        return run

    def test_04W_a_host_run_shows_host_and_its_open_phase(self):
        self.assertEqual(job_observation.run_progress(self.host_run()), 'host/impl')
        named = self.host_run()
        named['host']['phases'][0]['phase'] = named['host']['current'] = 'migration'
        self.assertEqual(job_observation.run_progress(named), 'host/migration')
        self.assertEqual(job_observation.earlier_run_progress([self.host_run()]), ['Earlier Run run-1: host/impl'])

    def test_04W_a_host_run_without_an_open_phase_shows_host(self):
        self.assertEqual(job_observation.run_progress(self.host_run('finished')), 'host')
        self.assertEqual(job_observation.run_progress(self.host_run(closure=dict(comment='done'))), 'host')
        unstarted = self.host_run()
        unstarted['host'].update(current=None, phases=[])
        self.assertEqual(job_observation.run_progress(unstarted), 'host')

    def two_phase_run(self, state):
        run = self.run_doc()
        second = copy.deepcopy(run['stages'][0])
        second.update(kind='review', stage_id='run-1/review')
        run['stages'].append(second)
        for one in run['stages']:
            one['state'] = state
        return run

    def test_04W_an_ended_run_shows_its_last_finished_phase(self):
        run = self.two_phase_run('exceptional')
        run['lifecycle'] = 'closed'
        self.assertEqual(job_observation.run_progress(run), 'review/1/0')
        self.assertEqual(job_observation.earlier_run_progress([run]), ['Earlier Run run-1: review/1/0'])
        # A finished phase whose live attempt fields were cleared shows its last episode.
        run['stages'][1].update(episode=None, attempt_id=None)
        self.assertEqual(job_observation.run_progress(run), 'review/1/0')

    def test_04W_a_cancelled_run_shows_its_last_finished_phase(self):
        run = self.two_phase_run('cancelled')
        run['cancellation'] = dict(shutdown='complete')
        self.assertEqual(job_observation.run_progress(run), 'review/1/0')
        doc = tui.document(run)
        line = next(one for one in job_viewer.render_list(job_viewer.Snapshot(doc, received_at=100), now=100) if one.startswith('JOB '))
        self.assertIn('review/1/0', line)
        self.assertNotIn('?', line)

    def queued_without_attempt(self, stage, gate_open):
        stage.update(state='queued', episode=None, attempt_id=None, episodes=[], allocation=None,
                     gates=[dict(kind='dependency', open=gate_open)])
        return stage

    def test_04W_r3_a_run_with_nothing_started_shows_an_empty_cell(self):
        for gate_open in (False, True):
            waiting = self.run_doc()
            self.queued_without_attempt(waiting['stages'][0], gate_open)
            self.assertEqual(job_observation.run_progress(waiting), '')
            waiting['stages'][0]['state'] = 'blocked'
            self.assertEqual(job_observation.run_progress(waiting), '')
        nothing = self.run_doc()
        nothing['stages'] = []
        self.assertEqual(job_observation.run_progress(nothing), '')
        observed = job_observation.job_view(tui.document(nothing), nothing)
        self.assertEqual(observed['progress'], '')
        self.assertNotIn('?', observed['summary'])

    def test_04W_r3_review_waiting_behind_a_gate_shows_the_finished_implementation(self):
        reviewing = self.run_doc(2, 1)
        reviewing['stages'][0]['state'] = 'completed'
        review = self.queued_without_attempt(copy.deepcopy(reviewing['stages'][0]), False)
        review.update(kind='review', stage_id='run-1/review')
        reviewing['stages'].append(review)
        self.assertEqual(job_observation.run_progress(reviewing), 'impl/2/1')
        observed = job_observation.job_view(tui.document(reviewing), reviewing)
        self.assertEqual(observed['progress'], 'impl/2/1')
        # Once review is launched and running it is the active phase.
        review.update(state='reviewing', episode=1, attempt_id='review-a', episodes=[dict(episode=1, attempt_id='review-a')])
        self.assertEqual(job_observation.run_progress(reviewing), 'review/1/1')

    def test_04W_r4_review_between_rounds_shows_the_finished_implementation(self):
        for gate_open in (False, True):
            for state in ('queued', 'blocked'):
                with self.subTest(gate_open=gate_open, state=state):
                    run = self.run_doc(2, 1)
                    run['stages'][0]['state'] = 'completed'
                    review = copy.deepcopy(run['stages'][0])
                    review.update(kind='review', stage_id='run-1/review', state=state, episode=None, attempt_id=None,
                                  allocation=None, gates=[dict(kind='dependency', open=gate_open)],
                                  episodes=[dict(episode=1, attempt_id='review-1', ended_state='changes-requested')])
                    run['stages'].append(review)
                    self.assertEqual(job_observation.run_progress(run), 'impl/2/1')

    def test_04W_r3_an_attempt_contradicting_its_episodes_is_unknown(self):
        run = self.run_doc()
        run['stages'][0]['attempt_id'] = 'not-in-history'
        self.assertEqual(job_observation.run_progress(run), 'impl/?/0')
        run = self.run_doc()
        run['stages'][0]['episodes'] = []
        self.assertEqual(job_observation.run_progress(run), 'impl/?/0')

    def test_04W_damaged_or_contradictory_facts_still_read_unknown(self):
        damaged = self.run_doc()
        damaged['stages'][0]['kind'] = {'not': 'a kind'}
        self.assertEqual(job_observation.run_progress(damaged), '?/1/0')
        live = self.run_doc()
        live['stages'].append(copy.deepcopy(live['stages'][0]))
        self.assertEqual(job_observation.run_progress(live), '?/?/0')
        self.assertEqual(job_observation.run_progress('not a job'), '?/?/?')
        broken = self.host_run()
        broken['host']['phases'][0]['phase'] = broken['host']['current'] = ''
        self.assertEqual(job_observation.run_progress(broken), 'host/?')

    def test_04W_the_tui_help_key_explains_the_progress_cell(self):
        wording = ("phase/attempt/round: the active phase, else the last finished; that phase's attempt number (every worker launch: "
                   "retries, restarts, start-phase and corrections); review rounds that requested changes")
        self.assertIn(wording, job_tui.HELP)
        self.assertEqual(job_tui._NAMED['?'], 'help')
        self.assertIn('? help', job_tui.LIST_KEYS)
        doc = tui.document(self.run_doc(3, 2))
        snapshot = job_viewer.Snapshot(doc, received_at=100)
        frame = job_tui.frame(job_tui.State(message=job_tui.HELP), snapshot, 100, None, 30, 80)
        shown = ' '.join(' '.join(frame.lines).split())
        self.assertIn(wording, shown)
        self.assertEqual(len(frame.lines), 30)
        self.assertTrue(all(len(line) <= 80 for line in frame.lines))
        stack_doc = (Path(__file__).resolve().parents[3] / 'docs' / 'STACK.md').read_text()
        self.assertIn('phase/attempt/round', stack_doc)

    def test_replacement_has_own_counts_and_detail_retains_earlier_run(self):
        case = tui.JobRunWording()
        doc = case.doc(('run-1', tui.NOW), ('run-2', '2026-11-27T12:00:00.000Z'), selection='run-2')
        doc['jobs'][0] = dict(self.run_doc(3, 2), created_at=tui.NOW)
        doc['jobs'][0]['stages'][0]['work_id'] = '0000000a-W1'
        doc['jobs'][1]['review_rounds'] = 0
        snapshot = job_viewer.Snapshot(doc, received_at=100)
        view = job_tui.view_of(snapshot)
        current = view.job('run-2')[1]
        self.assertEqual(current['progress'], 'impl/1/0')
        self.assertIsNone(view.job('run-1'))
        self.assertIn('Earlier Run run-1: impl/3/2', '\n'.join(current['phases'][0]['facts']))
        self.assertIn('Earlier Run run-1: impl/3/2', '\n'.join(job_viewer.render_detail(snapshot, 'run-2', now=100)))

    def test_the_counts_are_a_column_before_the_status_which_stays_last(self):
        doc = tui.document(self.run_doc(3, 2))
        snapshot = job_viewer.Snapshot(doc, received_at=100)
        line = next(one for one in job_viewer.render_list(snapshot, now=100) if one.startswith('JOB '))
        observed = job_observation.job_view(doc, doc['jobs'][0])
        self.assertIn('   impl/3/2   ', line)
        self.assertTrue(line.endswith(observed['labelled_headline']), line)
        view = job_tui.view_of(snapshot)
        for width in (60, 80, 160):
            with self.subTest(width=width):
                blocks, _, _ = job_tui._list_blocks(job_tui.settle(job_tui.State(), view), view, width)
                self.assertEqual(len(blocks[0]), 1, blocks[0])
                row = blocks[0][0]
                self.assertLessEqual(len(row), width)
                status = job_observation.tui_job_headline(job_observation.index_status(doc['jobs'][0], view.jobs[0][1])[0])
                self.assertTrue(row.endswith(status), row)
                self.assertIn('impl/3/2  ', row[:len(row) - len(status)])

    def test_narrow_terminal_keeps_long_state_and_counter(self):
        doc = tui.document(self.run_doc(3, 2))
        view = job_tui.view_of(job_viewer.Snapshot(doc, received_at=100))
        seen = view.jobs[0][1]
        seen['headline'] = 'ALL PHASES COMPLETE'
        seen['wait_reasons'] = ['Owner Start required']
        blocks, _, _ = job_tui._list_blocks(job_tui.settle(job_tui.State(), view), view, 60)
        text = ' '.join(' '.join(blocks[0]).split())
        self.assertIn('impl/3/2', text)
        self.assertIn('ALL PHASES COMPLETE', text)
        self.assertIn('Owner Start required', text)
        self.assertTrue(all(len(line) <= 60 for line in blocks[0]))

    def test_queued_phase_and_review_response_select_recorded_phase(self):
        run = self.run_doc()
        run['stages'][0]['state'] = 'queued'
        self.assertEqual(job_observation.run_progress(run), 'impl/1/0')
        review = copy.deepcopy(run['stages'][0])
        review.update(kind='review', state='reviewing', stage_id='run-1/review')
        run['stages'][0]['state'] = 'awaiting-answer'
        run['stages'].append(review)
        self.assertEqual(job_observation.run_progress(run), 'review/1/0')
        run['stages'][0]['state'] = 'completed'
        review['state'] = 'changes-requested'
        self.assertEqual(job_observation.run_progress(run), 'review/1/0')
