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
        before = copy.deepcopy(doc)
        seen = model.job_view(doc, doc['jobs'][0])
        self.assertEqual(seen['headline'], 'CORRECTING')
        self.assertEqual(shared(doc)['run_word'], 'CORRECTING')
        for rendered in observation.views(doc):
            self.assertIn('CORRECTING', rendered)
            self.assertNotIn('FAILED', rendered)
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
                self.assertEqual(shared(doc)['run_word'], 'UNCERTAIN')


class RecordedStoreCut(fixtures.JobManagerCase):
    def test_persisted_ending_projects_correction_without_changing_scheduler_fence(self):
        store = self.store()
        fixtures.admitted_submit(store, fixtures.submission())
        end_episode(store, live_of(store, 'job-a/implementation'), 'superseded-by-correction', 2)
        doc = json.loads(json.dumps(status(store, fixtures.FakeOperations(), observed_at=fixtures.NOW)))
        run = next(one for one in doc['jobs'] if one['job_id'] == 'job-a')
        self.assertEqual(run['stages'][0]['state'], 'exceptional')
        self.assertIsNone(run['stages'][0]['attempt_id'])
        self.assertEqual(model.job_view(doc, run)['headline'], 'CORRECTING')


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
