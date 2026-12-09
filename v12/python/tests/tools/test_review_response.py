"""D-v: real review preparation and custody; simulated engine/provider only."""
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

from baton_v12 import worker_response
from baton_v12.contracts import ContractRefusal, digest_of_bytes
from baton_v12.job_manager import episodes
from baton_v12.worker_manager import review_response
from tests.tools import test_owner_phase_start as starts
from tests.tools import test_same_job_retry as retries


class RetainedResponseBounds(unittest.TestCase):
    def setUp(self):
        self.room = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = {'attachments/test.log': b'passed\x00\xff\n',
                      'response.json': json.dumps(dict(schema=worker_response.SCHEMA,
                          outcome='proposal', body={}, attachments=['attachments/test.log'])).encode()}

    def deliver(self, files=None, disposition='completed', adoption=None, claimed=True):
        files = self.files if files is None else files
        claim = worker_response.manifest(files)
        evidence = []
        for index, (name, raw) in enumerate(sorted(files.items())):
            place = self.room / str(index)
            place.write_bytes(raw)
            evidence.append({'artifact': dict(artifact_id=f'producer:response-{index}',
                bytes=len(raw), content_digest=claim[name], locator=place.as_uri())})
        result = dict(result_id='result-producer', outputs=[{'result_metadata': {worker_response.SCHEMA: claim}}] if claimed else [], evidence=evidence)
        patches = [mock.patch.object(review_response.review_cycles, 'checkpoint_of', return_value=dict(writer_id='writer', line_id='line', evidence=dict(base='base', head='head', tree='tree'))),
                   mock.patch.object(review_response.review_cycles, 'writer_of', return_value={'runtime_attempt_id': 'producer'}),
                   mock.patch.object(review_response.output, 'frozen_output_of', return_value=dict(result_id='result-producer', manifest_digest='frozen-digest', disposition=disposition)),
                   mock.patch.object(review_response.manifests, 'load_manifest', return_value=result)]
        for patch in patches:
            self.enterContext(patch)
        return review_response.files_for(None, 'checkpoint', adoption=adoption)

    def adoption(self):
        return dict(checkpoint_id='checkpoint', custody=dict(line_id='line',
            producer=dict(writer_id='writer', runtime_attempt_id='producer'),
            evidence=dict(base='base', head='head', tree='tree')),
            verification=dict(document=dict(attempt_id='producer', base='base', head='head')))

    def test_adopted_failed_proposal_delivers_exact_evidence(self):
        delivered = self.deliver(disposition='unable', adoption=self.adoption())
        document = json.loads(delivered[review_response.DOCUMENT])
        self.assertEqual(document['worker_response_manifest'], worker_response.manifest(self.files))
        self.assertEqual(document['producer_attempt'], 'producer')

    def test_adoption_cannot_authorize_another_checkpoint_or_producer(self):
        for part, key in [('root', 'checkpoint_id'), ('producer', 'runtime_attempt_id'),
                          ('producer', 'writer_id'), ('custody', 'line_id'), ('evidence', 'head'),
                          ('evidence', 'tree'), ('verification', 'base')]:
            adoption = self.adoption()
            target = {'root': adoption, 'producer': adoption['custody']['producer'],
                      'custody': adoption['custody'], 'evidence': adoption['custody']['evidence'],
                      'verification': adoption['verification']['document']}[part]
            target[key] = 'another'
            with self.subTest(part=part, key=key), self.assertRaisesRegex(ContractRefusal, 'does not bind'):
                self.deliver(disposition='unable', adoption=adoption)

    def test_adopted_nonproposal_missing_claim_and_empty_attachments_explain_absence(self):
        for outcome, claimed in [('unable', True), ('request', True), ('handoff', True), ('proposal', False), ('proposal', True)]:
            raw = json.dumps(dict(schema=worker_response.SCHEMA, outcome=outcome, body={}, attachments=[])).encode()
            with self.subTest(outcome=outcome, claimed=claimed):
                delivered = self.deliver({'response.json': raw}, disposition='unable', adoption=self.adoption(), claimed=claimed)
                self.assertEqual(set(delivered), {review_response.DOCUMENT})
                document = json.loads(delivered[review_response.DOCUMENT])
                self.assertEqual(document['files'], {})
                self.assertTrue(document['reason'])

    def test_yielded_request_and_handoff_deliver_nothing(self):
        for outcome in ('request', 'handoff'):
            raw = json.dumps(dict(schema=worker_response.SCHEMA, outcome=outcome, body={}, attachments=[])).encode()
            with self.subTest(outcome=outcome):
                self.assertEqual(self.deliver({'response.json': raw}), {})

    def test_adoption_does_not_waive_proposal_integrity(self):
        self.files['attachments/unlisted'] = b'unlisted'
        with self.assertRaisesRegex(ContractRefusal, 'unlisted'):
            self.deliver(disposition='unable', adoption=self.adoption())

    def test_sealed_binary_bytes_and_manifest(self):
        delivered = self.deliver()
        document = json.loads(delivered[review_response.DOCUMENT])
        self.assertEqual(document['worker_response_manifest'], worker_response.manifest(self.files))
        for name, item in document['files'].items():
            self.assertEqual(delivered[Path(item['path']).name], self.files[name])
            self.assertEqual(item['digest'], digest_of_bytes(self.files[name]))

    def test_per_file_and_total_bounds_refuse_before_delivery(self):
        for sizes in [(worker_response.MAX_FILE + 1,), (worker_response.MAX_FILE,) * 4 + (1,)]:
            files = {f'attachments/{i}': b'x' * size for i, size in enumerate(sizes)}
            files['response.json'] = json.dumps(dict(schema=worker_response.SCHEMA, outcome='proposal', body={}, attachments=list(files))).encode()
            with self.subTest(sizes=sizes), self.assertRaisesRegex(ContractRefusal, 'byte limit'):
                self.deliver(files)

    def test_unlisted_manifest_file_refuses_visibly(self):
        self.files['attachments/not-declared'] = b'not evidence'
        with self.assertRaisesRegex(ContractRefusal, 'unlisted'):
            self.deliver()

    def test_failed_attempt_is_not_evidence(self):
        with self.assertRaisesRegex(ContractRefusal, 'completed producer'):
            self.deliver(disposition='unable')

    def test_missing_corrupt_and_symlink_custody_refuse(self):
        self.deliver()
        original = self.room / '0'
        original.write_bytes(b'changed')
        with self.assertRaisesRegex(ContractRefusal, 'recorded digest or size'):
            review_response.files_for(None, 'checkpoint')
        original.unlink()
        with self.assertRaisesRegex(ContractRefusal, 'unreadable'):
            review_response.files_for(None, 'checkpoint')
        original.symlink_to(self.room / '1')
        with self.assertRaisesRegex(ContractRefusal, 'unreadable'):
            review_response.files_for(None, 'checkpoint')

    def test_no_attachments_keeps_delivery_unchanged(self):
        raw = json.dumps(dict(schema=worker_response.SCHEMA, outcome='proposal', body={}, attachments=[])).encode()
        self.assertEqual(self.deliver({'response.json': raw}), {})


class ReviewResponseDelivery(unittest.TestCase):
    def setUp(self):
        self.expected = {}
        self.observed = []
        original = starts.OwnerPhaseStart.write_provider_response
        finish = starts.OwnerPhaseStart.finish_review

        def respond(case, cwd, edits):
            original(case, cwd, edits)
            import claude_agent
            room = Path(claude_agent.worker_response.ROOT)
            document = json.loads((room / 'response.json').read_text())
            if document['outcome'] != 'proposal':
                return
            attempt = room.name
            files = {'attachments/instructions.patch': b'patch from ' + attempt.encode(),
                     'attachments/check.log': b'collected 3, executed 3, passed 3\n',
                     'attachments/nested/ledger.json': b'{"passed":3}\n',
                     'attachments/source.json': b'{"identity":"simulated"}\n'}
            for name, raw in files.items():
                path = room / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(raw)
            # An unlisted file in the original room must never become evidence.
            (room / 'attachments/unlisted.txt').write_text('not retained')
            document['attachments'].extend(files)
            (room / 'response.json').write_text(json.dumps(document))
            self.expected[attempt] = files

        def finishing(case, attempt, disposition):
            self.inspect(case, attempt)
            return finish(case, attempt, disposition)

        self.enterContext(mock.patch.object(starts.OwnerPhaseStart, 'write_provider_response', respond))
        self.enterContext(mock.patch.object(starts.OwnerPhaseStart, 'finish_review', finishing))

    def inspect(self, case, reviewer):
        roots = case.mounted(case.ops, 'review', reviewer)
        inputs = Path(roots['inputs'])
        document = json.loads((inputs / review_response.DOCUMENT).read_text())
        producer = episodes.live_of(case.job, 'job-a/implementation')['attempt_id']
        self.assertEqual(document['producer_attempt'], producer)
        self.assertIn(producer, self.expected)
        self.assertFalse(any('unlisted' in name for name in document['files']))
        for name, item in document['files'].items():
            path = inputs / Path(item['path']).name
            raw = path.read_bytes()
            self.assertEqual(digest_of_bytes(raw), item['digest'])
            self.assertEqual(item['digest'], document['worker_response_manifest'][name])
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o444)
            if name in self.expected[producer]:
                self.assertEqual(raw, self.expected[producer][name])
        self.assertTrue(set(self.expected[producer]) <= set(document['files']))
        # The actual engine argv protects the whole input tree, including the
        # evidence, and the candidate. chmod alone is not confinement.
        rendered = '\n'.join(str(item) for item in case.engine.vectors)
        self.assertIn('target=/input,readonly=true', rendered)
        self.assertIn('target=/input/source,readonly=true', rendered)
        # Exercise the common Claude/Codex review prompt against these real
        # inputs (the daemonless fixture normally represents mounts as links).
        import claude_agent
        with mock.patch.object(claude_agent, 'INPUT_ROOT', str(inputs)):
            prompt = claude_agent._review_prompt({'instructions': 'Review it', 'verification': ['true']}, '/input/source', None)
        for item in document['files'].values():
            self.assertIn(item['path'], prompt)
            self.assertIn(item['digest'], prompt)
        self.assertIn('read-only', prompt)
        self.assertIn('three members', prompt)
        self.assertNotIn('four members', prompt)
        self.observed.append(document)
        return document

    def case(self):
        case = starts.OwnerPhaseStart()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_real_review_receives_sealed_bytes_and_preparation_replays(self):
        case = self.case()
        case.reconnect()
        case.drive(case.job, case.ops, 'implementation', 'waiting')
        producer = case.only_attempt(case.ops, 'implementation')
        self.assertEqual(case.turn(case.control, 'implementation', producer,
            case.mounted(case.ops, 'implementation', producer), edits={'harness.py': "print('changed')\n"}), 0)
        case.drive(case.job, case.ops, 'review', 'waiting')
        reviewer = case.only_attempt(case.ops, 'review')
        first = self.inspect(case, reviewer)
        # Later room changes cannot change the sealed review evidence.
        room = Path(case.config['launch_home'], 'responses', producer)
        (room / 'attachments/instructions.patch').write_text('changed after seal')
        from baton_v12.worker_manager import workspaces
        worker = case.worker_of(case.ops, 'review')
        roots = case.mounted(case.ops, 'review', reviewer)
        manifest, assignment = workspaces.read_input_root(roots['inputs'])
        stage = dict(episodes.live_of(case.job, 'job-a/review'), job_id='job-a')
        # Drop process-local preparation state. Replay must recover the exact
        # attachment from the control store, then prove the installed inputs.
        prepared = worker.stage._prepared.pop(reviewer)
        try:
            self.assertEqual(worker._input(roots, assignment, None, stage), manifest)
        finally:
            worker.stage._prepared[reviewer] = prepared
        self.assertEqual(self.inspect(case, reviewer), first)
        case.finish_review(reviewer, 'accepted')

    def test_owner_continuation_selects_latest_accepted_response(self):
        case = retries.ContinuationDelivery()
        self.addCleanup(case.doCleanups)
        case.exercise(True)
        self.assertEqual(len(self.observed), 1)
        self.assertGreaterEqual(len(self.expected), 2)

    def test_same_job_implementation_retry_selects_latest_response(self):
        case = retries.SameJobRetry()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.test_008_interrupted_writer_yields_one_replacement_on_the_retained_commit()
        self.assertEqual(len(self.observed), 1)

    def test_review_retry_keeps_the_accepted_producer_evidence(self):
        case = retries.SameJobRetry()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.test_review_retry_stays_pinned_to_the_exact_candidate()
        self.assertEqual(len(self.observed), 1)


class AdoptedAndYieldedReviews(unittest.TestCase):
    def adopted(self, attachments):
        from tests.tools import test_manual_takeover as manual
        case = manual.ManualDirection()
        self.addCleanup(case.doCleanups)
        case.setUp()
        c = case.case
        original = c.write_provider_response
        drive = c.drive
        seen = []

        def respond(cwd, edits):
            original(cwd, edits)
            import claude_agent
            root = Path(claude_agent.worker_response.ROOT)
            path = root / 'response.json'
            document = json.loads(path.read_text())
            if document['outcome'] == 'proposal':
                document['attachments'] = []
                if attachments:
                    (root / 'attachments').mkdir(exist_ok=True)
                    (root / 'attachments/producer.log').write_bytes(b'producer evidence; required verification failed\n')
                    document['attachments'] = ['attachments/producer.log']
                path.write_text(json.dumps(document))

        def driving(job, ops, phase, state, **kwargs):
            result = drive(job, ops, phase, state, **kwargs)
            if phase == 'review' and state == 'waiting':
                reviewer = c.only_attempt(ops, phase)
                root = Path(c.mounted(ops, phase, reviewer)['inputs'])
                document = json.loads((root / review_response.DOCUMENT).read_text())
                if attachments:
                    item = document['files']['attachments/producer.log']
                    self.assertEqual((root / Path(item['path']).name).read_bytes(), b'producer evidence; required verification failed\n')
                else:
                    self.assertEqual(document['files'], {})
                    self.assertIn('no attachments', document['reason'])
                import claude_agent
                with mock.patch.object(claude_agent, 'INPUT_ROOT', str(root)):
                    prompt = claude_agent._review_prompt({'instructions': 'review independently', 'verification': ['true']}, '/input/source', None)
                self.assertIn('not an independent verdict', prompt)
                if not attachments:
                    self.assertIn(document['reason'], prompt)
                seen.append(document)
            return result

        import claude_agent
        import worker_inbox
        retain_exit = worker_inbox.retain_exit

        def retaining(root, outcomes, state, turns, reason=None):
            # Model retained proposals from before automatic inbox-exit
            # attachments. Real custody/Start/review still consume the bytes.
            if not attachments and json.loads(Path(root, 'response.json').read_text())['outcome'] == 'proposal':
                return
            return retain_exit(root, outcomes, state, turns, reason)

        with mock.patch.object(c, 'write_provider_response', side_effect=respond), mock.patch.object(c, 'drive', side_effect=driving), mock.patch.object(worker_inbox, 'retain_exit', side_effect=retaining):
            case.modelled('reply-size-df82b7b5')
        self.assertEqual(len(seen), 1)

    def test_owner_adopted_failed_proposal_with_evidence_is_independently_rejected(self):
        self.adopted(True)

    def test_owner_adopted_failed_proposal_without_evidence_is_independently_rejected(self):
        self.adopted(False)

    def test_finding_question_review_concludes_and_delivers_answer(self):
        from tests.tools import test_native_handoffs as handoffs
        from baton_v12.worker_manager import review_cycles
        case = handoffs.HandoffJobCase()
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.yielded(kind=handoffs.native_handoff.FINDING_KIND)
        checkpoint = case.line(held)['current_checkpoint_id']
        self.assertEqual(review_response.files_for(held.control, checkpoint), {})
        case.answered(held)
        roots = case.mounted(held.composed, 'review', held.review)
        self.assertFalse(Path(roots['inputs'], review_response.DOCUMENT).exists())
        case.resumed(held)
        request, reply = case.messages()
        self.assertEqual(reply['reply_to'], request['message_id'])
        delivered = json.loads(Path(held.resumed_roots['inputs'], 'handoff.json').read_text())
        self.assertEqual(delivered['continuation']['reply']['message_id'], reply['message_id'])
        from baton_v12.job_manager import ending
        answered = next(one for one in episodes.episodes_of(held.job, 'job-a/review') if one['attempt_id'] == held.review)
        self.assertEqual(answered['ended_state'], episodes.CORRECTION_ENDING)
        self.assertIsNotNone(ending.settlement_of(held.job, 'job-a/review', answered['episode']))
        self.assertIsNone(review_cycles.current_verdict(held.control, checkpoint))
        self.assertIsNone(review_cycles.integration_checkpoint(held.control, case.line(held)['line_id']))
        self.assertEqual(case.operations(held.job, handoffs.native_handoffs.CONTINUE_KIND), 1)
