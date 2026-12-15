"""Joined deterministic ordering proof through installed owner commands.

Runtime/provider work uses the connected fixture's deterministic engine, never
live models. Receipts are created by real owner APIs, not forged by fixtures.
"""
from tests.job_manager.fixtures import admitted_submit as admitted_document
import io
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
from unittest import mock

from baton_v12.authority import Authority, Refusal
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import scheduler, submission, successful_done, work_dependencies
from tools import prerequisite_command, job_manager
from tests.tools import test_parked_work_nomination as nomination
from tests.tools.test_command_refusals import installed  # 01L S6b: old argv -> job VERB J


class Dependencies(nomination.NominationCase):
    def command(self, *argv):
        out = io.StringIO()
        self.assertEqual(prerequisite_command.main([*argv, '--instance', self.selector], stream=out), 0)
        return json.loads(out.getvalue())

    def add(self, dependent=1, prerequisite=0, request=None):
        return self.command('prerequisite', 'add', '--work', self.captures[dependent]['work_id'],
                            '--requires', self.captures[prerequisite]['work_id'], '--request', request or str(uuid4()))

    def remove(self, edge, request=None):
        return self.command('prerequisite', 'remove', '--edge', edge['edge_id'], '--request', request or str(uuid4()))

    def mark(self, job, request=None, reason='Owner confirms successful completion'):
        return self.command('mark-done', '--job', job, '--request', request or str(uuid4()), '--reason', reason)

    def refresh(self, store):
        with Authority.open(self.owned['authority_store']) as authority:
            work_dependencies.refresh(store, authority)

    def nominate_a(self):
        return self.start(work=self.captures[0]['work_id'], job_id=str(uuid4()), request_file=str(Path(self.root, 'a-start.json')))

    def with_job(self, argv):
        """01L S6b: `job prerequisite remove J --edge E` names the edge's Job."""
        argv = list(argv)
        if argv[:2] == ['prerequisite', 'remove'] and '--work' not in argv:
            edge = argv[argv.index('--edge') + 1]
            with Authority.open_readonly(self.owned['authority_store']) as authority:
                try:
                    owner = authority.prerequisite_edge(edge)['work_id']
                except Refusal:
                    owner = self.captures[1]['work_id']
            argv += ['--work', owner]
        return argv

    def stack(self, *argv):
        from contextlib import redirect_stdout
        from tools import stack_command
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(stack_command.main(installed(['work', *self.with_job(argv), '--instance', self.selector])), 0)
        return json.loads(out.getvalue())

    def test_operation_id_round_trip_display_and_refusals(self):
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            a, b = [authority.work_display_id(c['work_id']) for c in self.captures]
        request = str(uuid4())
        args = ('prerequisite', 'add', '--work', b, '--requires', a, '--operation-id', request)
        edge = self.stack(*args)
        self.assertEqual(edge, self.stack(*args))
        self.assertEqual(edge, self.stack('prerequisite', 'add', '--work', self.captures[1]['work_id'],
            '--requires', self.captures[0]['work_id'], '--operation-id', request))
        view = self.stack('prerequisites', '--work', b)
        self.assertEqual(view['display_id'], b)
        self.assertFalse(view['ready'])
        detail = view['prerequisites'][0]
        self.assertEqual(detail['edge_id'], edge['edge_id'])
        self.assertEqual(detail['work_id'], self.captures[0]['work_id'])
        self.assertEqual(detail['display_id'], a)
        self.assertEqual(detail['state'], 'parked')
        self.assertEqual(detail['reason'], 'has no nominated Job')
        with self.assertRaisesRegex(Refusal, 'cycle'):
            self.stack('prerequisite', 'add', '--work', a, '--requires', b, '--operation-id', str(uuid4()))
        with self.assertRaises(Refusal):
            self.stack('prerequisite', 'add', '--work', a, '--requires', b, '--operation-id', request)
        with self.assertRaises(Refusal):
            self.stack('prerequisite', 'add', '--work', b, '--requires', 'unknown-work', '--operation-id', str(uuid4()))
        from tools.command_errors import CommandRefusal
        with self.assertRaisesRegex((Refusal, CommandRefusal), 'unknown prerequisite edge'):
            self.stack('prerequisite', 'remove', '--edge', str(uuid4()), '--operation-id', str(uuid4()))
        removal = str(uuid4())
        args = ('prerequisite', 'remove', '--edge', edge['edge_id'], '--operation-id', removal)
        receipt = self.stack(*args)
        self.assertEqual(receipt, self.stack(*args))
        view = self.stack('prerequisites', '--work', b)
        self.assertTrue(view['ready'])
        self.assertEqual(view['prerequisites'], [])
        replacement = self.add()
        with self.assertRaises((Refusal, ContractRefusal)):
            self.stack('prerequisite', 'remove', '--edge', replacement['edge_id'], '--operation-id', removal)
        with mock.patch('tools.project_catalog._authenticate', side_effect=Refusal('owner authentication refused')):
            for argv in (('prerequisite', 'add', '--work', b, '--requires', a),
                         ('prerequisite', 'remove', '--edge', replacement['edge_id'])):
                with self.assertRaisesRegex(Refusal, 'owner authentication'):
                    self.stack(*argv, '--operation-id', str(uuid4()))

    def test_graph_replay_cycle_removal_readd_and_parked_preservation(self):
        request = str(uuid4())
        edge = self.add(request=request)
        self.assertEqual(self.add(request=request), edge)
        with self.assertRaises(Refusal):
            self.add(dependent=0, prerequisite=1)
        with self.assertRaises(Refusal):
            self.add(dependent=0, prerequisite=0)
        with self.assertRaises(Refusal):
            self.add(dependent=0, prerequisite=1, request=request)
        removal_request = str(uuid4())
        removed = self.remove(edge, removal_request)
        self.assertEqual(self.remove(edge, removal_request), removed)
        new = self.add()
        self.assertNotEqual(new['edge_id'], edge['edge_id'])
        self.assertEqual(self.remove(edge), removed)
        self.assertEqual(self.add(request=request), edge)
        view = self.command('prerequisites', '--work', self.captures[1]['work_id'])
        self.assertFalse(view['ready'])
        self.assertEqual(view['graph']['revision'], 3)
        self.assertEqual(len(view['graph']['edges']), 2)
        inverse = self.command('dependents', '--work', self.captures[0]['work_id'])
        self.assertEqual(len(inverse['edges']), 2)
        self.parked(0)
        self.parked(1)
        store, _ = self.rows()
        self.assertEqual(submission.job_rows(store), [])
        self.assertEqual(scheduler.allocation_rows(store), [])

    def test_blocked_nomination_owner_done_and_exact_replay(self):
        edge = self.add()
        self.start()
        store, _ = self.rows()
        self.refresh(store)
        self.assertFalse(work_dependencies.gate(store, self.job)['open'])
        self.assertIn('no nominated Job', work_dependencies.gate(store, self.job)['state'])
        a = self.nominate_a()['job_id']
        self.refresh(store)
        self.assertFalse(work_dependencies.gate(store, self.job)['open'])
        before = submission.stages_of(store, a)
        request = str(uuid4())
        done = self.mark(a, request)
        self.assertEqual(done, self.mark(a, request))
        with self.assertRaises(ContractRefusal):
            self.mark(a, request, reason='Changed intent')
        self.assertEqual(before, submission.stages_of(store, a))
        from baton_v12.job_manager import owner_phase_start
        from tools import instance, manual_job
        actor = manual_job._owner_actor(instance.read(self.selector), self.selector)
        with Authority.open(self.owned['authority_store']) as authority, self.assertRaises(ContractRefusal):
            owner_phase_start.request(store, authority, a, 'implementation', operation_id='after-done', actor=actor)
        self.assertEqual(successful_done.receipt_of(store, a)['kind'], 'owner-marked')
        self.refresh(store)
        self.assertTrue(work_dependencies.gate(store, self.job)['open'])
        self.assertEqual(scheduler.allocation_rows(store), [])
        with self.assertRaises(Refusal):
            self.add()
        self.assertEqual(self.remove(edge)['edge_id'], edge['edge_id'])

    def test_all_remaining_prerequisites_and_removal_import_restart(self):
        with Authority.open(self.owned['authority_store']) as authority:
            self.captures.append(authority.capture_work(self.owner, project_uuid=self.creation_project, source=self.source,
                display_name='C', objective='C', operation_id=str(uuid4())))
        first, second = self.add(), self.add(prerequisite=2)
        self.start()
        a = self.nominate_a()['job_id']
        self.mark(a)
        store, _ = self.rows()
        self.refresh(store)
        self.assertFalse(work_dependencies.gate(store, self.job)['open'])
        request = str(uuid4())
        original = Authority.remove_prerequisite
        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError('cut after Authority removal')
        with mock.patch.object(Authority, 'remove_prerequisite', interrupted), self.assertRaises(RuntimeError):
            self.remove(second, request)
        self.assertTrue(work_dependencies.pending(store, self.job))
        with self.assertRaises(ContractRefusal):
            work_dependencies.require_ready(store, self.job)
        self.refresh(store)
        self.assertFalse(work_dependencies.pending(store, self.job))
        self.assertTrue(work_dependencies.gate(store, self.job)['open'])
        self.assertEqual(self.remove(second, request)['edge_id'], second['edge_id'])
        self.assertIsNone(successful_done.receipt_of(store, self.captures[2]['work_id']))
        self.parked(2)

    def test_direct_reservation_and_owner_authentication_refuse(self):
        self.add()
        self.start()
        store, _ = self.rows()
        from baton_v12.job_manager import episodes
        row = submission.stages_of(store, self.job)[0]
        stage = episodes.attempting(row, episodes.live_of(store, row['stage_id']))
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(store, stage)
        self.assertEqual(scheduler.allocation_rows(store), [])
        with mock.patch('tools.manual_job.os.getuid', return_value=987654), self.assertRaises((ContractRefusal, Refusal)):
            self.mark(self.job)

    def test_concurrent_opposite_edges(self):
        def argv(left, right):
            return [sys.executable, '-m', 'tools.stack_command', 'job', 'prerequisite', 'add', self.captures[left]['work_id'],
                    '--instance', self.selector, '--requires', self.captures[right]['work_id'], '--request', str(uuid4())]
        children = [subprocess.Popen(argv(a, b), cwd=Path(__file__).resolve().parents[2], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for a, b in ((0, 1), (1, 0))]
        outcomes = []
        try:
            for child in children:
                out, err = child.communicate(timeout=45)
                outcomes.append(child.returncode)
            self.assertEqual(outcomes.count(0), 1, outcomes)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()


    def test_manual_done_preserves_closed_and_never_selected_phases(self):
        from baton_v12.job_manager import manual, projection
        from baton_v12.job_manager.delegation import Unobserved
        from tools import job_observation
        store, _ = self.rows()
        admitted_manual(store, 'manual-report', dict(scope=['v12'], wall_seconds=600))
        manual.add_phase(store, 'manual-report', 'report', dict(kind='research', statement='Report', scope=['v12'], depends_on=[],
            work_id=self.captures[0]['work_id'], profile_name='research', profile_digest='sha256:'+'a'*64,
            input_digest='sha256:'+'b'*64, policy_digest='sha256:'+'c'*64))
        manual.close_job(store, 'manual-report')
        before = manual.snapshot(store)[0]
        self.assertIsNone(successful_done.receipt_of(store, 'manual-report'))
        self.mark('manual-report')
        after = manual.snapshot(store)[0]
        self.assertEqual(before['phases'], after['phases'])
        self.assertEqual(before['closed_at'], after['closed_at'])
        with self.assertRaises(ContractRefusal):
            manual.start_phase(store, 'manual-report', 'report')
        document = projection.status(store, Unobserved(), observed_at=store._now())
        job = next(job for job in document['jobs'] if job['job_id'] == 'manual-report')
        self.assertEqual(job_observation.job_view(document, job)['headline'], 'DONE')
        self.parked(0)

    def test_cancelled_prerequisite_is_not_done_and_owner_mark_retains_cancellation(self):
        from baton_v12.job_manager import cancellation, episodes, job_control
        self.add()
        self.start()
        a = self.nominate_a()['job_id']
        store, _ = self.rows()
        cancelled = cancellation.request(store, job_id=a, reason='Owner cancelled original attempt')
        self.refresh(store)
        self.assertFalse(work_dependencies.gate(store, self.job)['open'])
        self.mark(a)
        self.refresh(store)
        self.assertTrue(work_dependencies.gate(store, self.job)['open'])
        self.assertEqual(cancellation.request(store, job_id=a, reason='Owner cancelled original attempt'), cancelled)
        row = submission.stages_of(store, a)[0]
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(store, episodes.attempting(row, episodes.live_of(store, row['stage_id'])))
        self.assertEqual(job_control.closed_of(store, a)['cause'], 'owner-done')

    def test_generic_submission_alias_and_missing_evidence_stay_blocked(self):
        from baton_v12.job_manager import creation, episodes
        self.add()
        self.start()
        store, _ = self.rows()
        original = creation.resolution_of(store, self.job)['submission']
        document = json.loads(json.dumps(original))
        document['submission_id'] = 'generic-alias'
        document['jobs'][0]['job_id'] = 'generic-alias'
        for stage in document['jobs'][0]['stages']:
            for dependency in stage.get('depends_on', []):
                dependency['job_id'] = 'generic-alias'
        admitted_document(store, document)
        self.refresh(store)
        self.assertFalse(work_dependencies.gate(store, 'generic-alias')['open'])
        row = submission.stages_of(store, 'generic-alias')[0]
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(store, episodes.attempting(row, episodes.live_of(store, row['stage_id'])))
        with mock.patch.object(Authority, 'work_selection', side_effect=OSError('store unavailable')):
            self.refresh(store)
        self.assertIn('unavailable', work_dependencies.gate(store, self.job)['state'])
        self.assertEqual(scheduler.allocation_rows(store), [])

    def test_removal_intent_cut_before_authority_and_addition_nomination_race(self):
        edge = self.add()
        self.start()
        request = str(uuid4())
        with mock.patch.object(Authority, 'remove_prerequisite', side_effect=OSError('before Authority removal')), self.assertRaises(OSError):
            self.remove(edge, request)
        store, _ = self.rows()
        self.assertTrue(work_dependencies.pending(store, self.job))
        self.refresh(store)
        self.assertFalse(work_dependencies.pending(store, self.job))
        self.assertTrue(work_dependencies.gate(store, self.job)['open'])
        # Addition racing an already reserved nomination is refused even when
        # activation/submission is interrupted (the original selection wins).
        with self.assertRaises(Refusal):
            self.add()

    def test_owner_start_cannot_revive_done_and_pending_start_blocks_mark(self):
        from baton_v12.job_manager import owner_phase_start
        from tools import instance, manual_job
        self.start()
        store, _ = self.rows()
        actor = manual_job._owner_actor(instance.read(self.selector), self.selector)
        with Authority.open(self.owned['authority_store']) as authority:
            start = owner_phase_start.request(store, authority, self.job, 'implementation', operation_id='pending-start', actor=actor, body='Owner selects phase')
        with self.assertRaisesRegex(ContractRefusal, 'Start is pending'):
            self.mark(self.job)
        self.assertIsNone(successful_done.receipt_of(store, self.job))


    def test_shared_status_reads_are_inert_and_show_parked_and_nominated_reasons(self):
        import hashlib
        from baton_v12.job_manager import reading, work_views
        self.add()
        paths = [self.owned['authority_store'], self.owned['job_store']]
        before = [hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in paths]
        document = reading.read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
            incarnation='dependency-status', clock=job_manager._utc_clock(), authority_store=self.owned['authority_store'])
        work = next(work for work in document['works'] if work['work_id'] == self.captures[1]['work_id'])
        self.assertIn('no nominated Job', work_views.view(document, work)['headline'])
        self.assertEqual(before, [hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in paths])
        self.start()
        store, _ = self.rows()
        self.refresh(store)
        document = reading.read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
            incarnation='dependency-status', clock=job_manager._utc_clock(), authority_store=self.owned['authority_store'])
        from tools import job_observation
        job = next(job for job in document['jobs'] if job['job_id'] == self.job)
        view = job_observation.job_view(document, job)
        self.assertEqual(view['headline'], 'BLOCKED')
        self.assertIn('observed', view['headline_reason'])

    def test_external_owners_are_never_read_under_job_transaction(self):
        store, _ = self.rows()
        authority = mock.Mock()
        control = mock.Mock()
        with store.read_snapshot():
            for operation in (lambda: work_dependencies.evaluate(store, authority, self.captures[0]['work_id']),
                              lambda: work_dependencies.refresh(store, authority),
                              lambda: work_dependencies.remove(store, authority, self.owner, edge_id=str(uuid4()), operation_id=str(uuid4())),
                              lambda: successful_done.mark(store, authority, control, str(uuid4()), operation_id=str(uuid4()), reason='done', actor={})):
                with self.assertRaises(ContractRefusal):
                    operation()
        self.assertEqual(authority.mock_calls, [])
        self.assertEqual(control.mock_calls, [])


    def test_cross_path_changed_removal_request_never_strands_intent(self):
        first = self.add()
        request = str(uuid4())
        self.remove(first, request)
        second = self.add()
        self.start()
        with self.assertRaises((Refusal, ContractRefusal)):
            self.remove(second, request)
        store, _ = self.rows()
        self.assertEqual(work_dependencies.pending(store, self.job), [])
        # Reverse cut: retain a nominated intent before the Authority write,
        # then attempt to reuse its UUID for a different parked edge.
        with Authority.open(self.owned['authority_store']) as authority:
            self.captures.append(authority.capture_work(self.owner, project_uuid=self.creation_project, source=self.source,
                display_name='C', objective='Parked C', operation_id=str(uuid4())))
        parked = self.add(dependent=2)
        request = str(uuid4())
        with mock.patch.object(Authority, 'remove_prerequisite', side_effect=OSError('cut before Authority')), self.assertRaises(OSError):
            self.remove(second, request)
        with self.assertRaises(ContractRefusal):
            self.remove(parked, request)
        self.refresh(store)
        self.assertEqual(work_dependencies.pending(store, self.job), [])
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertIsNone(authority.prerequisite_edge(parked['edge_id'])['removal'])
            self.assertIsNotNone(authority.prerequisite_edge(second['edge_id'])['removal'])

    def test_concurrent_cross_path_removal_request_has_one_winner(self):
        nominated = self.add()
        self.start()
        with Authority.open(self.owned['authority_store']) as authority:
            self.captures.append(authority.capture_work(self.owner, project_uuid=self.creation_project, source=self.source,
                display_name='C', objective='Parked C', operation_id=str(uuid4())))
        parked = self.add(dependent=2)
        request = str(uuid4())
        children = [subprocess.Popen([sys.executable, '-m', 'tools.stack_command', 'job', 'prerequisite', 'remove', edge['work_id'],
            '--instance', self.selector, '--edge', edge['edge_id'], '--request', request],
            cwd=Path(__file__).resolve().parents[2], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for edge in (nominated, parked)]
        try:
            answers = []
            for child in children:
                out, err = child.communicate(timeout=45)
                answers.append(child.returncode)
            self.assertEqual(answers.count(0), 1)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        store, _ = self.rows()
        self.refresh(store)
        self.assertEqual(work_dependencies.pending(store, self.job), [])

    def test_legacy_generic_recovers_after_authority_becomes_available(self):
        from tests.job_manager import fixtures
        store, _ = self.rows()
        admitted_document(store, fixtures.submission())
        with mock.patch.object(Authority, 'work_capture', side_effect=OSError('unavailable')):
            self.refresh(store)
        self.assertFalse(work_dependencies.gate(store, 'job-a')['open'])
        self.refresh(store)
        self.assertTrue(work_dependencies.gate(store, 'job-a')['open'])


class JoinedDependencies(nomination.JoinedNomination):
    command = Dependencies.command
    add = Dependencies.add
    remove = Dependencies.remove
    mark = Dependencies.mark

    stack = Dependencies.stack
    with_job = Dependencies.with_job

    def test_owner_removal_releases_running_scheduler_without_restart(self):
        from baton_v12.job_manager import reading
        held = self.deployment()
        self.capture_pair()
        edge = self.stack('prerequisite', 'add', '--work', self.captures[1]['work_id'],
            '--requires', self.captures[0]['work_id'], '--operation-id', str(uuid4()))
        self.start()
        self.adopted(held)
        self.ticked(held, rounds=3)
        self.assertEqual(self.engine.starts, [])
        self.assertIn('has no nominated Job', work_dependencies.gate(held['jobs'], self.job)['state'])
        self.stack('prerequisite', 'remove', '--edge', edge['edge_id'], '--operation-id', str(uuid4()))
        self.assertTrue(work_dependencies.gate(held['jobs'], self.job)['open'])
        self.assertNotIn(self.captures[0]['work_id'], work_dependencies.gate(held['jobs'], self.job)['state'])
        document = reading.read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
            incarnation='removed-dependency-status', clock=job_manager._utc_clock(), authority_store=self.owned['authority_store'])
        from tools import job_observation
        job = next(job for job in document['jobs'] if job['job_id'] == self.job)
        self.assertNotIn('has no nominated Job', job_observation.job_view(document, job)['headline_reason'])
        # Keep the very same scheduler/composition alive across the owner command.
        self.driven(held, self.job)
        self.assertEqual(len(self.engine.starts), 1)

    def test_wait_restart_removal_and_completion_launch_once(self):
        held = self.deployment()
        self.capture_pair()
        edge = self.add()
        self.start()
        self.adopted(held)
        self.ticked(held, rounds=3)
        self.assertEqual(self.engine.starts, [])
        self.assertEqual(scheduler.allocation_rows(held['jobs']), [])
        self.adopted(held)
        self.ticked(held, rounds=3)
        self.assertEqual(self.engine.starts, [])
        self.remove(edge)
        implementation = self.driven(held, self.job)
        self.adopted(held)
        self.ticked(held, rounds=3)
        self.assertEqual(len(self.engine.starts), 1)
        self.assertEqual(len(scheduler.allocation_rows(held['jobs'])), 1)
        self.assertEqual(implementation['work_id'], self.captures[1]['work_id'])
        self.parked(0)
        self.assertEqual(self.remove(edge, str(uuid4()))['edge_id'], edge['edge_id'])

    def test_done_releases_all_edges_and_unrelated_work_reaches_review(self):
        from baton_v12.job_manager import creation, job_integration
        from baton_v12.worker_manager import review_cycles
        held = self.deployment()
        self.capture_pair()
        self.add()
        with Authority.open(self.owned['authority_store']) as authority:
            self.captures.append(authority.capture_work(self.owner, project_uuid=self.creation_project, source=self.source,
                display_name='C', objective='Independent C', operation_id=str(uuid4())))
        self.add(prerequisite=2)
        self.start()
        a = self.start(work=self.captures[0]['work_id'], job_id=str(uuid4()), request_file=str(Path(self.root, 'a.json')))['job_id']
        c = self.start(work=self.captures[2]['work_id'], job_id=str(uuid4()), request_file=str(Path(self.root, 'c.json')))['job_id']
        self.mark(a)
        self.adopted(held)
        producer = self.driven(held, c)
        self.assertEqual(len(self.engine.starts), 1)
        self.assertEqual(self.turn(held, 'implementation', producer['attempt_id'], c), 0)
        reviewer = self.driven(held, c, kind='review')
        worker = self.worker_of(held['composed'], 'review')
        attachment = review_cycles.review_for_attempt(held['control'], attempt_id=reviewer['attempt_id'], generation=worker.stage.deployment.generation_of(reviewer['attempt_id']))
        checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
        self._judging = self.reviewing_agent(checkpoint['evidence'], verdict='accepted')
        self.assertEqual(self.turn(held, 'review', reviewer['attempt_id'], c), 0)
        self.driven(held, c, kind='review', want='completed')
        self.assertEqual(scheduler.allocation_rows(held['jobs'], self.job + '/implementation'), [])
        self.assertIsNone(successful_done.receipt_of(held['jobs'], c))
        # Real accepted review is not DONE. A deterministic trusted integration
        # adapter proves the selected target at its normal product boundary.
        class Adapter:
            name = 'deterministic-ordering-test/1'
            def prove(self, accepted, target):
                return dict(adapter=self.name, verdict_id=accepted['verdict_id'], candidate=accepted['head_object'], target=target, evidence='deterministic fixture target')
        from tools.manual_job import _owner_actor
        from tools import instance
        actor = _owner_actor(instance.read(self.selector), self.selector)
        receipt = job_integration.record(held['jobs'], c, candidate=checkpoint['head_object'],
            target=dict(identity='test-target', revision='accepted-revision'), actor=actor,
            operations=held['composed'], control=held['control'], adapter=Adapter())
        self.assertEqual(successful_done.receipt_of(held['jobs'], c)['receipt'], receipt)
        self.adopted(held)
        self.driven(held, self.job)
        self.assertEqual(len(self.engine.starts), 3)
        self.ticked(held, rounds=3)
        self.assertEqual(len(self.engine.starts), 3)
        self.assertEqual(self.mark(c), receipt)
        self.assertIsNone(successful_done.owner_receipt(held['jobs']._connection, c))

    def test_removal_races_completion_and_allocation_after_restart(self):
        held = self.deployment()
        self.capture_pair()
        edge = self.add()
        self.start()
        a = self.start(work=self.captures[0]['work_id'], job_id=str(uuid4()), request_file=str(Path(self.root, 'a.json')))['job_id']
        self.adopted(held)
        # Both installed owner commands run in distinct processes; scheduler
        # ticks race them on separate SQLite handles. Do not tick before the
        # mark completes: A is intentionally owner-disposed before execution.
        commands = [ ['mark-done', '--job', a, '--reason', 'Successful owner disposition'],
                     ['prerequisite', 'remove', '--edge', edge['edge_id']] ]
        children = []
        for args in commands:
            route = 'manager' if args[0] == 'mark-done' else 'work'
            children.append(subprocess.Popen([sys.executable, '-m', 'tools.stack_command', *installed([route, *self.with_job(args),
                '--instance', self.selector, '--request', str(uuid4())])], cwd=Path(__file__).resolve().parents[2], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        try:
            out, err = children[0].communicate(timeout=45)
            self.assertEqual(children[0].returncode, 0, err)
            self.ticked(held, rounds=3)
            out, err = children[1].communicate(timeout=45)
            # Either removal reserves first, or allocation wins and removal
            # refuses. Both orderings leave canonical DONE sufficient.
            if children[1].returncode:
                self.assertIn('execution already admitted', err)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        self.adopted(held)
        self.driven(held, self.job)
        self.ticked(held, rounds=3)
        self.assertEqual(len(self.engine.starts), 1)
        self.assertEqual(len(scheduler.allocation_rows(held['jobs'])), 1)

    def test_allocation_wins_removal_and_running_mark_refuse(self):
        held = self.deployment()
        self.capture_pair()
        edge = self.add()
        self.start()
        a = self.start(work=self.captures[0]['work_id'], job_id=str(uuid4()), request_file=str(Path(self.root, 'a.json')))['job_id']
        self.mark(a)
        self.adopted(held)
        self.driven(held, self.job)
        with self.assertRaisesRegex(ContractRefusal, 'execution already admitted'):
            self.remove(edge)
        with self.assertRaises(ContractRefusal):
            self.mark(self.job)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertIsNone(authority.prerequisite_edge(edge['edge_id'])['removal'])
        self.assertEqual(len(self.engine.starts), 1)

    def test_cancelled_and_expired_dependents_do_not_revive(self):
        from baton_v12.job_manager import cancellation, job_control
        from tests.job_manager import fixtures
        held = self.deployment()
        self.capture_pair()
        edge = self.add()
        self.start()
        self.adopted(held)
        self.ticked(held, rounds=2)
        cancellation.request(held['jobs'], job_id=self.job, reason='Cancel while waiting')
        self.remove(edge)
        self.ticked(held, rounds=3)
        self.assertEqual(self.engine.starts, [])
        self.assertEqual(scheduler.allocation_rows(held['jobs']), [])
        # A separate nominated dependent reaches its ordinary deadline while
        # waiting. Removing its only edge does not reset that deadline.
        with Authority.open(self.owned['authority_store']) as authority:
            self.captures.append(authority.capture_work(self.owner, project_uuid=self.creation_project, source=self.source,
                display_name='D', objective='Expiry', operation_id=str(uuid4())))
        edge = self.add(dependent=2)
        other = self.start(work=self.captures[2]['work_id'], job_id=str(uuid4()), request_file=str(Path(self.root, 'expiry.json')), control_profile='documentation/1')['job_id']
        self.adopted(held)
        self.ticked(held, rounds=2)
        from baton_v12.job_manager import episodes
        row = submission.stages_of(held['jobs'], other)[0]
        attempt = episodes.attempting(row, episodes.live_of(held['jobs'], row['stage_id']))
        # Advance the trusted Job clock; no budget row is edited by this test.
        with mock.patch.object(held['jobs'], '_now', return_value='2099-01-01T00:00:00.000Z'):
            self.assertIsNotNone(job_control.closed_of(held['jobs'], other))
            self.remove(edge)
            with Authority.open(self.owned['authority_store']) as authority:
                work_dependencies.refresh(held['jobs'], authority)
            with self.assertRaises(ContractRefusal):
                scheduler.reserve(held['jobs'], attempt)
        self.assertEqual(self.engine.starts, [])
        self.assertEqual(scheduler.allocation_rows(held['jobs']), [])

    def completed_prerequisite(self):
        from baton_v12.worker_manager import review_cycles
        held = self.deployment()
        self.capture_pair()
        self.add()
        self.start()
        a = self.start(work=self.captures[0]['work_id'], job_id=str(uuid4()), request_file=str(Path(self.root, 'completed-a.json')))['job_id']
        self.adopted(held)
        producer = self.driven(held, a)
        self.assertEqual(self.turn(held, 'implementation', producer['attempt_id'], a), 0)
        reviewer = self.driven(held, a, kind='review')
        worker = self.worker_of(held['composed'], 'review')
        attachment = review_cycles.review_for_attempt(held['control'], attempt_id=reviewer['attempt_id'], generation=worker.stage.deployment.generation_of(reviewer['attempt_id']))
        checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
        self._judging = self.reviewing_agent(checkpoint['evidence'], verdict='accepted')
        self.assertEqual(self.turn(held, 'review', reviewer['attempt_id'], a), 0)
        self.driven(held, a, kind='review', want='completed')
        from tools import instance, manual_job
        actor = manual_job._owner_actor(instance.read(self.selector), self.selector)
        return held, a, checkpoint, actor

    def test_decline_then_owner_done_preserves_history_and_releases_dependents(self):
        from baton_v12.job_manager import job_integration, projection
        held, a, checkpoint, actor = self.completed_prerequisite()
        declined = job_integration.decline(held['jobs'], a, candidate=checkpoint['head_object'], reason='Do not integrate this report',
            actor=actor, operations=held['composed'], control=held['control'])
        self.ticked(held, rounds=2)
        self.assertEqual(len(self.engine.starts), 2)
        self.assertIsNone(successful_done.receipt_of(held['jobs'], a))
        self.mark(a)
        self.assertEqual(job_integration.declined_of(held['jobs'], a), declined)
        shown = projection._integration_of(held['jobs'], a)
        self.assertEqual(shown['integration_declined'], declined)
        self.assertEqual(shown['successful_done']['kind'], 'owner-marked')
        self.driven(held, self.job)
        self.assertEqual(len(self.engine.starts), 3)

    def test_mark_wins_racing_integration_and_decline_commit(self):
        from baton_v12.job_manager import job_integration
        held, a, checkpoint, actor = self.completed_prerequisite()
        original = job_integration._phase_identity
        triggered = False
        def cut(store, job_id):
            nonlocal triggered
            answer = original(store, job_id)
            if not triggered:
                triggered = True
                # A second installed owner process commits between disposition
                # preflight and compare-and-commit. All receipt APIs stay real.
                child = subprocess.run([sys.executable, '-m', 'tools.stack_command', *installed(['manager', 'mark-done',
                    '--instance', self.selector, '--job', a, '--request', str(uuid4()), '--reason', 'Successful report'])],
                    cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=45)
                self.assertEqual(child.returncode, 0, child.stderr)
            return answer
        class Adapter:
            name = 'deterministic-ordering-test/1'
            def prove(self, accepted, target):
                return dict(adapter=self.name, verdict_id=accepted['verdict_id'], candidate=accepted['head_object'], target=target, evidence='simulation')
        with mock.patch.object(job_integration, '_phase_identity', cut), self.assertRaisesRegex(ContractRefusal, 'owner-marked DONE'):
            job_integration.record(held['jobs'], a, candidate=checkpoint['head_object'], target=dict(identity='target', revision='revision'),
                actor=actor, operations=held['composed'], control=held['control'], adapter=Adapter())
        with self.assertRaisesRegex(ContractRefusal, 'owner-marked DONE'):
            job_integration.decline(held['jobs'], a, candidate=checkpoint['head_object'], reason='Late decline',
                actor=actor, operations=held['composed'], control=held['control'])
        self.assertIsNone(job_integration.receipt_of(held['jobs'], a))
        self.assertIsNone(job_integration.declined_of(held['jobs'], a))
        self.assertEqual(successful_done.receipt_of(held['jobs'], a)['kind'], 'owner-marked')


from tests.job_manager.fixtures import admitted_manual
