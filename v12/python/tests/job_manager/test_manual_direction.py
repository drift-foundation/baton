"""Offline input-to-review boundary: same validator used before owner admission."""

from tests.job_manager.fixtures import admitted_submit
import json
import unittest

from baton_v12.contracts import ContractRefusal, digest_of_bytes
from baton_v12.job_manager import manual_direction, stage_roles, templates


class ManualEvidence(unittest.TestCase):
    def setUp(self):
        self.candidate = dict(attempt_id='attempt-original', base='a' * 40, head='b' * 40, correction=None)
        self.document = dict(schema=manual_direction.SCHEMA, attempt_id='attempt-original',
            base='a' * 40, head='b' * 40, argv=['sh', 'verify.sh'], status=0,
            supplier='external verifier', context='offline exact candidate checkout', report='all required cases passed')
        self.actor = dict(participant='owner', principal='principal:owner', uid=1000, authority_uuid='fixture')

    def check(self, document=None, candidate=None):
        text = json.dumps(self.document if document is None else document)
        return manual_direction.verification(self.candidate if candidate is None else candidate,
            [dict(path='/retained/evidence.json', text=text, digest=digest_of_bytes(text.encode()))], actor=self.actor)

    def test_exact_candidate_and_supplier_are_bound_without_promoting_evidence(self):
        result = self.check()
        self.assertEqual(result['supplied_by'], self.actor)
        self.assertEqual(result['document'], self.document)
        self.assertIn('not adapter-observed', result['basis'])
        self.assertEqual(self.check(), result)

    def test_stale_or_foreign_candidate_and_attempt_refuse(self):
        for key, value in [('attempt_id', 'other'), ('base', 'c' * 40), ('head', 'c' * 40)]:
            with self.subTest(key=key), self.assertRaisesRegex(ContractRefusal, 'another attempt or candidate'):
                self.check(dict(self.document, **{key: value}))

    def test_digest_mismatch_refuses(self):
        with self.assertRaisesRegex(ContractRefusal, 'digest'):
            manual_direction.verification(self.candidate,
                [dict(text=json.dumps(self.document), digest='sha256:' + '0' * 64)], actor=self.actor)

    def test_failed_unknown_boolean_status_and_missing_command_refuse(self):
        for change in [dict(status=1), dict(status=None), dict(status=False), dict(argv=[]), dict(argv=['']),
                       dict(argv='sh verify.sh'), dict(supplier=''), dict(context=''), dict(report='')]:
            with self.subTest(change=change), self.assertRaises(ContractRefusal):
                self.check(dict(self.document, **change))

    def test_malformed_extra_and_unbound_input_refuse(self):
        for document in [{}, [], dict(self.document, verdict='accepted')]:
            with self.subTest(document=document), self.assertRaises(ContractRefusal):
                self.check(document)
        with self.assertRaises(ContractRefusal):
            self.check(candidate=dict(self.candidate, correction={'path': '/patch'}))
        with self.assertRaises(ContractRefusal):
            manual_direction.verification(self.candidate, [], actor=self.actor)

    def test_review_gate_requires_exact_selected_attempt_and_original_producer(self):
        stages = stage_roles.template_stages(templates.DESIGN_CODE_2)
        selection = dict(adoption={'checkpoint_id': 'cp'}, stage_kind='review', attempt_id='review-2', candidate=self.candidate)
        predecessor = dict(episode=dict(attempt_id='attempt-original'))
        def covers(selection=selection, attempt='review-2', predecessor=predecessor, gate='implementation'):
            return manual_direction.covers(selection, dict(attempt_id=attempt), predecessor, stages, gate)
        self.assertTrue(covers())
        self.assertFalse(covers(attempt='review-1'))
        self.assertFalse(covers(predecessor=dict(episode=dict(attempt_id='new-writer'))))
        self.assertFalse(covers(selection=dict(selection, adoption=None)))
        self.assertFalse(covers(predecessor=None))
        # ONLY THE DELIVERY REVIEW AND ITS DELIVERING PRODUCER, as before: design-code/2's design review and its
        # design gate are not adopted here.
        self.assertFalse(covers(selection=dict(selection, stage_kind='design-review'), gate='design'))
        self.assertFalse(covers(gate='design'))
        self.assertFalse(manual_direction.covers(selection, dict(attempt_id='review-2'), predecessor, (), 'implementation'))

    def test_review_gate_reads_the_frozen_records_not_the_stage_words(self):
        # 084C4 (review r1): a template whose review is keyed `design` and whose producer is keyed `draft`.
        stages = (dict(key='draft', name='Draft', role='writer', kind='produce', depends_on=(), workers='w'),
                  dict(key='design', name='Design', role='critic', kind='review', depends_on=('draft',), workers='w'))
        selection = dict(adoption={'checkpoint_id': 'cp'}, stage_kind='design', attempt_id='review-2', candidate=self.candidate)
        predecessor = dict(episode=dict(attempt_id='attempt-original'))
        self.assertTrue(manual_direction.covers(selection, dict(attempt_id='review-2'), predecessor, stages, 'draft'))
        self.assertFalse(manual_direction.covers(dict(selection, stage_kind='review'), dict(attempt_id='review-2'),
                                                 predecessor, stages, 'draft'))
        self.assertFalse(manual_direction.covers(selection, dict(attempt_id='review-2'), predecessor, stages,
                                                 'implementation'))


    def test_an_unreadable_adoption_keeps_the_gate_closed_and_says_why(self):
        # 084C4 (review r2 EDGE): the projection's adopted review gate, when the Job's frozen records were refused.
        from baton_v12.job_manager import projection
        selection = dict(adoption={'checkpoint_id': 'cp'}, stage_kind='review', attempt_id='review-2', candidate=self.candidate)
        review = dict(stage_id='job-a/review', job_id='job-a', kind='review',
                      depends_on=json.dumps([dict(job_id='job-a', kind='implementation')]))
        producer = dict(state='failed', episode=dict(attempt_id='attempt-original'))
        def gates(**entry):
            held = {'job-a/review': dict(dict(owner_starts=[selection], attempt=dict(attempt_id='review-2')), **entry),
                    'job-a/implementation': producer}
            return [one for one in projection.gates_of(review, held) if one['stage_id'] == 'job-a/implementation']
        [closed] = gates(frozen_stages=(), frozen_stages_refusal='a job template resolution needs schema')
        self.assertFalse(closed['open'])
        self.assertEqual(closed['state'], 'stage-records-unreadable: a job template resolution needs schema')
        [opened] = gates(frozen_stages=stage_roles.template_stages(templates.DESIGN_CODE_2), frozen_stages_refusal=None)
        self.assertTrue(opened['open'])
        self.assertEqual(opened['state'], 'failed')


class ProviderEligibility(unittest.TestCase):
    def test_real_pool_excludes_producer_alias_and_accepts_independent_provider(self):
        from tests.job_manager import fixtures, test_scheduling as scheduling
        from baton_v12.job_manager import scheduler, submit, submission
        case = scheduling.PoolCase()
        self.addCleanup(case.doCleanups)
        case.setUp()
        document = scheduling.pool()
        for worker in document['workers']:
            worker['provider'] = 'independent' if worker['worker_id'] == 'review-b' else 'producer'
        case.activate(document, scheduling.principals(document, {'baton.review-a': 'principal:impl-a'}))
        admitted_submit(case.jobs, fixtures.submission())
        producer = case.attempting(case.jobs)
        scheduler.reserve(case.jobs, producer)
        stage = next(row for row in submission.stages_of(case.jobs, 'job-a') if row['kind'] == 'review')
        allowed = manual_direction.provider_workers(case.jobs, stage, 'independent')
        self.assertEqual([w['worker_id'] for w in allowed], ['review-b'])
        # 084L3 (owner Round 12): the producer's alias (review-a, its principal) stays excluded; impl-b, another
        # worker of that provider, is independent and may review whatever its configured role.
        self.assertEqual([w['worker_id'] for w in manual_direction.provider_workers(case.jobs, stage, 'producer')],
                         ['impl-b'])
        with self.assertRaisesRegex(ContractRefusal, 'eligible independent worker'):
            manual_direction.provider_workers(case.jobs, stage, 'missing')

    def test_explicit_provider_reassignment_requires_settled_role_and_is_replayable(self):
        from tests.job_manager import fixtures, test_scheduling as scheduling
        from baton_v12.job_manager import scheduler, submit
        case = scheduling.PoolCase()
        self.addCleanup(case.doCleanups)
        case.setUp()
        document = scheduling.pool()
        for worker in document['workers']:
            worker['provider'] = worker['worker_id']
        case.activate(document)
        admitted_submit(case.jobs, fixtures.submission())
        stage = case.attempting(case.jobs, 'job-a/review')
        stage = fixtures.planned(case.jobs, stage)
        allocated = scheduler.reserve(case.jobs, stage)
        self.assertEqual(allocated['worker_id'], 'review-a')
        actor = dict(participant='owner', principal='principal:owner', uid=1000, authority_uuid=fixtures.UUID)
        with self.assertRaisesRegex(ContractRefusal, 'safe settlement'):
            manual_direction.nominate_provider(case.jobs, stage, 'review-b', operation='choose', actor=actor)
        scheduler.release(case.jobs, stage['attempt_id'], 'completed')
        manual_direction.nominate_provider(case.jobs, stage, 'review-b', operation='choose', actor=actor)
        self.assertEqual(scheduler.role_assignment(case.jobs, 'job-a', 'review')['worker_id'], 'review-b')
        manual_direction.nominate_provider(case.jobs, stage, 'review-b', operation='choose', actor=actor)
        receipt = case.jobs.operation_record('role.reassign:choose:provider')
        self.assertIsNotNone(receipt)

    def test_missing_pool_has_actionable_refusal(self):
        from tests.job_manager import test_scheduling as scheduling
        case = scheduling.PoolCase()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with self.assertRaisesRegex(ContractRefusal, 'active worker pool'):
            manual_direction.provider_workers(case.jobs, {}, 'missing')
