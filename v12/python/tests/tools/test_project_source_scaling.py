"""Joined project admission and scheduling with fake engine/providers, real Git.

No live providers or Docker. Optional BATON_V12_SOURCE_SCALING_REPORT retains
attempt-bound launch and workspace observations before fixture cleanup.
"""
import copy
import io
import json
import os
from pathlib import Path
import subprocess
from unittest import mock
from uuid import uuid4

from baton_v12.authority import Authority
from baton_v12.checkpoint_profiles import GitCheckpointProfile
from baton_v12.contracts import ContractRefusal
from baton_v12.source_profiles import ProfileRefusal
from baton_v12.job_manager import JobStore, creation, scheduler
from tools import instance, pool, project_catalog
from tests.tools import test_connected_startup, test_parked_work_nomination


class ProjectSourceScaling(test_connected_startup.ConnectedStartupCase):
    capture_pair = test_parked_work_nomination.NominationCase.capture_pair
    start_argv = test_parked_work_nomination.NominationCase.start_argv
    start = test_parked_work_nomination.NominationCase.start
    parked = test_parked_work_nomination.NominationCase.parked

    def no_version_control(self):
        # This suite exercises the production Git materializer on private fixtures.
        pass

    def git(self, *argv):
        result = subprocess.run(['git', *map(str, argv)], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def setUp(self):
        super().setUp()
        self.launched_workers = {}
        self.seed = Path(self.source)
        self.git('init', self.seed)
        self.git('-C', self.seed, 'config', 'user.name', 'Fixture')
        self.git('-C', self.seed, 'config', 'user.email', 'fixture@example.invalid')
        (self.seed / 'project.txt').write_text('original project\n')
        self.git('-C', self.seed, 'add', 'project.txt')
        self.git('-C', self.seed, 'commit', '-m', 'base')
        self.BASE = self.git('-C', self.seed, 'rev-parse', 'HEAD')
        self.profile_seam = GitCheckpointProfile(self.profile_run)

    def profile_run(self, argv):
        result = subprocess.run(argv, capture_output=True, text=True, timeout=20)
        return dict(returncode=result.returncode, stdout=result.stdout, stderr=result.stderr)

    def job(self, *args, **kwargs):
        kwargs.setdefault('base', self.BASE)
        return super().job(*args, **kwargs)

    def register_creation_project(self):
        # Exactly one project registration, irrespective of pool size.
        from tests.job_manager.project_fixture import PROJECT, TEAM
        with JobStore.open(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'], incarnation='fixture', clock=lambda: '2026-09-02T00:00:00.000Z'):
            pass
        selector = instance.layout(self.state)['instance']
        owner = project_catalog._authenticate(instance.read(selector), selector)
        self.source = next(w['deployment']['nominated_source'] for w in self.configuration()['workers'] if w['worker_id'] == 'impl-a')
        with Authority.open(self.owned['authority_store']) as authority:
            authority.register_team(owner, TEAM, 'Fixture team', operation_id='team')
            authority.register_project(owner, PROJECT, 'One project', TEAM, self.source, operation_id='project')
        self.creation_project = PROJECT
        self.creation_projects = {}

    def publishing_workers(self):
        workers = super().publishing_workers()
        second = self.stage_worker('impl-1', 'implementation', 'baton.impl-1')
        second['deployment']['input_manifest'] = copy.deepcopy(workers[0]['deployment']['input_manifest'])
        alternate = Path(self.root, 'alternate-worker-source')
        alternate.mkdir(exist_ok=True)
        second['deployment']['nominated_source'] = str(alternate)
        return workers + [second]

    def add_worker(self, held, number):
        worker = self.stage_worker(f'impl-{number}', 'implementation', f'baton.impl-{number}')
        worker['deployment']['input_manifest'] = copy.deepcopy(self.publishing_workers()[0]['deployment']['input_manifest'])
        # Real provisioned capacity, distinct roots and an unrelated empty folder.
        original = self.configuration()['workers'][0]['deployment']
        for key in ('launch_home', 'credential_home', 'nominated_source'):
            place = Path(self.root, f'worker-{number}', key)
            place.mkdir(parents=True)
            worker['deployment'][key] = str(place)
        worker['deployment']['workspace_storage'] = original['workspace_storage']
        worker['deployment']['task_document'] = original['task_document']
        with Authority.open(self.owned['authority_store']) as authority:
            authority.add_route_handler('impl', worker['participant'])
        pool.admit(instance.layout(self.state)['deployment'], worker, store=held['jobs'], stream=io.StringIO())

    def worker_of(self, composed, role):
        return self.launched_workers[self._turn_worker]

    def create_on(self, worker, **changes):
        return self.answered(job_id=str(uuid4()), implementation_worker=worker, project=self.creation_project, **changes)

    def running(self, held, receipts):
        self.adopted(held)
        self.driven(held, receipts[-1]['job_id'])
        for receipt in receipts:
            self.assertEqual(self.states(held, receipt['job_id'])['implementation'], 'waiting')
        allocations = {a['stage_id'].rsplit('/', 1)[0]: a for a in scheduler.allocation_rows(held['jobs'])}
        observations = []
        for receipt in receipts:
            job = receipt['job_id']
            allocation = allocations[job]
            stage = self.stage_of(held, job)
            worker = next(w['operations']._worker for w in held['composed'].workers if w['worker_id'] == allocation['worker_id'])
            if stage['attempt_id'] in worker.stage._prepared:
                self.launched_workers[allocation['worker_id']] = worker
            line = held['composed'].deployment.line_for(job)
            self.assertEqual(line['source_path'], self.source)
            self.assertEqual(line['declared_base'], self.BASE)
            self.assertEqual(self.git('-C', line['line_path'], 'rev-parse', 'HEAD'), self.BASE)
            self.assertEqual(self.git('-C', line['line_path'], 'remote', 'get-url', 'origin'), self.source)
            self.assertEqual((Path(line['line_path']) / 'project.txt').read_text(), 'original project\n')
            self.assertEqual(creation.project_binding_of(held['jobs'], job)['project_uuid'], self.creation_project)
            observations.append(dict(job_id=job, work_id=receipt['work_id'], worker_id=allocation['worker_id'],
                attempt_id=stage['attempt_id'], source=line['source_path'], revision=line['declared_base'], workspace=line['line_path']))
        self.assertEqual(len({o['worker_id'] for o in observations}), len(receipts))
        self.assertEqual(len({o['workspace'] for o in observations}), len(receipts))
        self.assertEqual(len({o['attempt_id'] for o in observations}), len(receipts))
        return observations

    def test_two_to_ten_concurrent_workers_keep_project_revision_and_sticky_assignments(self):
        held = self.deployment()
        receipts = [self.create_on(w) for w in ('impl-a', 'impl-1')]
        initial = self.running(held, receipts)
        self.assertEqual(len(self.engine.starts), 2)
        assignments = copy.deepcopy(scheduler.allocation_rows(held['jobs']))
        sticky = {r['job_id']: scheduler.role_assignment(held['jobs'], r['job_id'], 'implementation') for r in receipts}
        (self.seed / 'project.txt').write_text('later source tip\n')
        self.git('-C', self.seed, 'commit', '-am', 'advance source after admission')
        for number in range(2, 10):
            self.add_worker(held, number)
            receipts.append(self.create_on(f'impl-{number}'))
        expanded = self.running(held, receipts)
        self.assertEqual(len(self.engine.starts), 10)
        self.assertEqual(expanded[:2], initial)
        for assignment in assignments:
            self.assertIn(assignment, scheduler.allocation_rows(held['jobs']))
        for observed in expanded:
            (Path(observed['workspace']) / 'private.txt').write_text(observed['job_id'])
        for observed in expanded:
            self.assertEqual((Path(observed['workspace']) / 'private.txt').read_text(), observed['job_id'])
        for job, assignment in sticky.items():
            self.assertEqual(scheduler.role_assignment(held['jobs'], job, 'implementation'), assignment)
        before = copy.deepcopy(scheduler.allocation_rows(held['jobs']))
        running = dict(held)
        self.adopted(held)
        self.ticked(held, rounds=3)
        self.assertEqual(scheduler.allocation_rows(held['jobs']), before)
        self.assertEqual(len(self.engine.starts), 10)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertEqual(len(authority.catalog_projects()), 1)
        queued = self.create_on('impl-a')
        self.adopted(held)
        self.ticked(held, rounds=2)
        self.assertEqual(scheduler.allocation_rows(held['jobs']), before)
        self.assertEqual(len(self.engine.starts), 10)
        self.assertEqual(sum(r['running'] and not r['gone'] for r in self.engine.records.values()), 10)
        for observed in expanded:
            self._turn_worker = observed['worker_id']
            self.assertEqual(self.turn(running, 'implementation', observed['attempt_id'], observed['job_id']), 0)
        self.assertEqual(len(self.produced), 10)
        named = os.environ.get('BATON_V12_SOURCE_SCALING_REPORT')
        if named:
            Path(named).write_text(json.dumps(dict(simulated=['engine', 'provider'], initial=initial,
                expanded=expanded, starts=self.engine.starts, allocations=before, provider_turns=len(self.produced), capacity_waiting_job=queued['job_id']), indent=2, default=str) + '\n')

    def test_parked_work_selects_alternate_worker_and_replays_after_restart(self):
        held = self.deployment()
        self.capture_pair()
        self.parked(0)
        self.parked(1)
        receipt = self.start(implementation_worker='impl-1')
        observed = self.running(held, [receipt])[0]
        self.assertEqual(observed['worker_id'], 'impl-1')
        self.assertEqual(observed['work_id'], self.captures[1]['work_id'])
        self.adopted(held)
        self.assertEqual(self.start(implementation_worker='impl-1'), receipt)
        self.ticked(held, rounds=3)
        self.assertEqual(len(self.engine.starts), 1)
        self.parked(0)

    def test_interrupted_admission_keeps_original_source_revision(self):
        from tools.creation_ports import ProjectAdmission
        held = self.deployment()
        job = str(uuid4())
        operands = dict(job_id=job, implementation_worker='impl-1', project=self.creation_project)
        with mock.patch.object(ProjectAdmission, 'bind', side_effect=RuntimeError('after reservation')):
            with self.assertRaisesRegex(RuntimeError, 'after reservation'):
                self.answered(**operands)
        install = Path(self.state, 'install-inputs.json')
        document = json.loads(install.read_text())
        document['line_declared_base'] = 'f' * 40
        document['canonical_target_id'] = 'target-1'
        install.write_text(json.dumps(document))
        with mock.patch('tools.creation_ports.DeploymentDerivation.derived', side_effect=AssertionError('must reuse admission')):
            receipt = self.answered(**operands)
        self.assertEqual(receipt, self.answered(**operands))
        self.assertEqual(creation.project_source_of(held['jobs'], job),
            dict(project_uuid=self.creation_project, source=self.source, revision=self.BASE))
        self.running(held, [receipt])

    def test_foreign_project_source_same_commit_refuses_before_workspace_reuse(self):
        held = self.deployment()
        receipt = self.create_on('impl-1')
        self.adopted(held)
        foreign = Path(self.root, 'foreign-project')
        self.git('clone', '--no-local', self.seed, foreign)
        self.assertEqual(self.git('-C', foreign, 'rev-parse', 'HEAD'), self.BASE)
        binding = held['composed'].deployment.binding_for(receipt['job_id'])
        altered = copy.deepcopy(binding)
        altered['project_source']['source'] = str(foreign)
        with mock.patch.object(held['composed'].deployment, 'binding_for', return_value=altered):
            with self.assertRaisesRegex(ContractRefusal, 'project source'):
                held['composed'].deployment.line_for(receipt['job_id'])
        omitted = dict(binding)
        omitted.pop('project_source')
        with mock.patch.object(held['composed'].deployment, 'binding_for', return_value=omitted):
            with self.assertRaisesRegex(ContractRefusal, 'project source'):
                held['composed'].deployment.line_for(receipt['job_id'])
        self.assertEqual(self.engine.starts, [])
        foreign_workspace = Path(self.root, 'foreign-workspace')
        self.git('clone', '--no-local', foreign, foreign_workspace)
        with self.assertRaisesRegex(ProfileRefusal, 'another project source'):
            self.profile_seam.materialize(self.source, str(foreign_workspace), self.BASE)
        self.assertEqual(self.git('-C', foreign_workspace, 'remote', 'get-url', 'origin'), str(foreign))
        self.assertEqual(self.git('-C', foreign_workspace, 'rev-parse', 'HEAD'), self.BASE)
        self.running(held, [receipt])
