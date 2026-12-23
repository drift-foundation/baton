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
from baton_v12.contracts import ContractRefusal, digest, digest_of_bytes
from baton_v12.source_profiles import ProfileRefusal
from baton_v12.job_manager import JobStore, creation, scheduler
from tools import instance, pool, project_catalog, single_worker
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

    def git_task(self, revision):
        task = json.loads(Path(self.task_document).read_bytes())
        task.update(source_profile='git-line', declared_base=revision)
        raw = json.dumps(task).encode()
        Path(self.task_document).write_bytes(raw)
        manifest = copy.deepcopy(self.config['input_manifest'])
        manifest['human_contract'].update(bytes=len(raw), content_digest=digest_of_bytes(raw))
        manifest['manifest_digest'] = digest({k: v for k, v in manifest.items() if k != 'manifest_digest'})
        self.config['input_manifest'] = manifest

    def test_successive_nominations_pin_distinct_commits_without_reconfiguration(self):
        self.git_task(self.BASE)
        held = self.deployment()
        self.capture_pair()
        first = self.start()
        original = self.BASE
        old_task = single_worker.job_task_reader(held['jobs'])(job_id=first['job_id'])
        self.running(held, [first])
        initial_starts = list(self.engine.starts)
        (self.seed / 'project.txt').write_text('second nomination content\n')
        self.git('-C', self.seed, 'commit', '-am', 'second nomination')
        second_commit = self.git('-C', self.seed, 'rev-parse', 'HEAD')
        options = dict(work=self.captures[0]['work_id'], job_id=str(uuid4()),
                       request_file=str(Path(self.root, 'second.json')), source_commit=second_commit)
        second = self.start(**options)
        self.assertEqual(self.start(), first)
        self.assertEqual(self.start(**options), second)
        self.assertEqual(single_worker.job_task_reader(held['jobs'])(job_id=first['job_id']), old_task)
        # Same installed instance; ordinary admission refresh discovers both Jobs.
        # No bootstrap/reconfiguration/restart command or changed default is used.
        self.adopted(held)
        self.driven(held, second['job_id'])
        for receipt, commit, content in ((first, original, 'original project\n'),
                                         (second, second_commit, 'second nomination content\n')):
            job = receipt['job_id']
            self.assertEqual(receipt['binding']['project_source']['revision'], commit)
            self.assertEqual(creation.project_source_of(held['jobs'], job)['revision'], commit)
            frozen = single_worker.job_task_reader(held['jobs'])(job_id=job)
            self.assertEqual(json.loads(frozen)['declared_base'], commit)
            line = held['composed'].deployment.line_for(job)
            self.assertEqual(line['declared_base'], commit)
            self.assertEqual(self.git('-C', line['line_path'], 'rev-parse', 'HEAD'), commit)
            self.assertEqual((Path(line['line_path']) / 'project.txt').read_text(), content)
            for role in ('implementation', 'review'):
                worker = next(w['operations']._worker for w in held['composed'].workers if w['role'] == role)
                _, raw = worker._for_job(dict(job_id=job))
                self.assertEqual(raw.decode(), frozen)
        self.assertEqual(len(self.engine.starts), 2)
        self.assertEqual(self.engine.starts[:1], initial_starts)

    def test_advanced_install_freezes_task_base_for_both_roles_and_restart(self):
        import claude_agent

        original = self.BASE
        self.git_task(original)
        held = self.deployment()
        old = self.create_on('impl-a')
        reader = single_worker.job_task_reader(held['jobs'])
        old_bytes = reader(job_id=old['job_id'])
        self.assertEqual(json.loads(old_bytes)['declared_base'], original)
        self.git('-C', self.seed, 'commit', '--allow-empty', '-m', 'new admitted base')
        self.BASE = self.git('-C', self.seed, 'rev-parse', 'HEAD')
        self.assertNotEqual(self.BASE, original)
        install = Path(self.state, 'install-inputs.json')
        document = json.loads(install.read_text())
        document.update(line_declared_base=self.BASE, canonical_target_id='target-1')
        install.write_text(json.dumps(document))
        job_id = str(uuid4())
        operands = dict(job_id=job_id, implementation_worker='impl-1', project=self.creation_project)
        receipt = self.answered(**operands)
        frozen = reader(job_id=job_id)
        self.assertEqual(json.loads(frozen)['declared_base'], self.BASE)
        self.assertEqual(reader(job_id=old['job_id']), old_bytes)
        observed = self.running(held, [receipt])[0]
        producer = self.launched_workers[observed['worker_id']]
        roots = producer.stage._prepared[observed['attempt_id']]['boundary']['roots']
        self.assertEqual(Path(roots['inputs'], single_worker.TASK_DOCUMENT).read_text(), frozen)
        for role in ('implementation', 'review'):
            worker = next(w['operations']._worker for w in held['composed'].workers if w['role'] == role)
            manifest, raw = worker._for_job(dict(job_id=job_id))
            self.assertEqual(raw.decode(), frozen)
            self.assertEqual(manifest['human_contract']['content_digest'], digest_of_bytes(raw))
            task = json.loads(raw)
            with mock.patch.object(claude_agent, 'OUTPUT_ROOT', observed['workspace']):
                agent = claude_agent.ClaudeAgent(run=subprocess.run)
                checkout = agent._checkout(task, self.source)
                self.assertEqual(checkout['base'], self.BASE)
                self.assertEqual(agent._observed(observed['workspace'], task)['base'], self.BASE)
        # 06R (DESIGN FILE-6): the worker publishes no objects, so the old
        # worker-bundle transport check against this base is gone.
        self.adopted(held)
        self.assertEqual(self.answered(**operands), receipt)
        self.assertEqual(single_worker.job_task_reader(held['jobs'])(job_id=job_id), frozen)
        self.assertEqual(reader(job_id=old['job_id']), old_bytes)
        self.ticked(held, rounds=2)
        self.assertEqual(len(self.engine.starts), 2)

    def test_repository_update_declares_the_base_a_new_job_starts_from(self):
        """07S review r1: a real Job created after `instance repository update` starts from the new
        commit, and a Job bound before it keeps its base. The instance's repositories are prepared
        the way bootstrap seeds them (a mirror target, clones of it); the update is the real one."""
        from tools import repository_update

        original = self.BASE
        self.git_task(original)
        held = self.deployment()
        old = self.create_on('impl-a')
        reader = single_worker.job_task_reader(held['jobs'])
        old_bytes = reader(job_id=old['job_id'])
        planned = repository_update.planned(self.state)
        target = planned[0][1]
        self.git('clone', '-q', '--mirror', '--no-local', self.seed, target)
        for _role, place, _kind in planned[1:]:
            self.git('clone', '-q', '--no-local', target, place)
        self.git('-C', self.seed, 'commit', '--allow-empty', '-m', 'brought in by the update')
        self.BASE = self.git('-C', self.seed, 'rev-parse', 'HEAD')
        said = io.StringIO()
        self.assertEqual(repository_update.update(instance.layout(self.state)['instance'], self.state, stream=said),
                         0, said.getvalue())
        self.assertIn('declared base ' + self.BASE + ' (recorded in install-inputs.json)', said.getvalue())
        job_id = str(uuid4())
        receipt = self.answered(job_id=job_id, implementation_worker='impl-1', project=self.creation_project)
        self.assertEqual(receipt['binding']['project_source']['revision'], self.BASE)
        self.assertEqual(json.loads(reader(job_id=job_id))['declared_base'], self.BASE)
        self.assertEqual(creation.project_source_of(held['jobs'], old['job_id'])['revision'], original)
        self.assertEqual(reader(job_id=old['job_id']), old_bytes)

    def profile_run(self, argv):
        from tests import host_git_support  # 07C: a host_git Command runs only through host_git
        result = host_git_support.spawn(argv, capture_output=True, text=True, timeout=20)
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
            # 06O: the clone of the source is Baton's line repository; the
            # workspace holds only a fresh checkout of its commit.
            from baton_v12.checkpoint_profiles import line_repository
            self.assertEqual(self.git('-C', line_repository(line['line_path']), 'rev-parse', 'HEAD'), self.BASE)
            self.assertEqual(self.git('-C', line_repository(line['line_path']), 'remote', 'get-url', 'origin'), self.source)
            self.assertEqual((Path(line['line_path']) / 'project.txt').read_text(), 'original project\n')
            self.assertEqual(creation.project_binding_of(held['jobs'], job)['project_uuid'], self.creation_project)
            observations.append(dict(job_id=job, work_id=receipt['work_id'], worker_id=allocation['worker_id'],
                attempt_id=stage['attempt_id'], source=line['source_path'], revision=line['declared_base'], workspace=line['line_path']))
        self.assertEqual(len({o['worker_id'] for o in observations}), len(receipts))
        self.assertEqual(len({o['workspace'] for o in observations}), len(receipts))
        self.assertEqual(len({o['attempt_id'] for o in observations}), len(receipts))
        return observations

    def test_unpinned_nomination_uses_idle_worker_then_waits_across_restart(self):
        held = self.deployment()
        first = self.create_on('impl-a')
        initial = self.running(held, [first])[0]
        self.capture_pair()
        nominated = self.start()
        observed = self.running(held, [first, nominated])
        self.assertEqual(observed[0], initial)
        self.assertEqual(observed[1]['worker_id'], 'impl-1')
        self.assertEqual(observed[1]['work_id'], self.captures[1]['work_id'])
        # This worker's installed source is an unrelated empty directory.
        # It must execute the registered project, not substitute its checkout.
        self.assertNotEqual(next(w['deployment']['nominated_source'] for w in
            self.configuration()['workers'] if w['worker_id'] == 'impl-1'), self.source)
        self.assertTrue(creation.project_pool_of(held['jobs'], nominated['job_id']))
        before = copy.deepcopy(scheduler.allocation_rows(held['jobs']))
        # 09H: any worker serves any stage (084L5; 084B2d serves every worker the Run's own outputs), so the first
        # unpinned Job takes the one idle worker left, review-a; the next one waits.
        taken = self.answered(job_id=str(uuid4()), project=self.creation_project)
        self.adopted(held)
        self.ticked(held, rounds=3)
        self.assertEqual([(one['stage_id'], one['worker_id']) for one in scheduler.allocation_rows(held['jobs']) if one not in before],
                         [(taken['job_id'] + '/implementation', 'review-a')])
        before, starts = copy.deepcopy(scheduler.allocation_rows(held['jobs'])), len(self.engine.starts)
        queued = self.answered(job_id=str(uuid4()), project=self.creation_project)
        pinned = self.create_on('impl-a')
        self.adopted(held)
        self.ticked(held, rounds=3)
        self.assertEqual(scheduler.allocation_rows(held['jobs']), before)
        self.assertIsNone(scheduler.role_assignment(held['jobs'], queued['job_id'], 'implementation'))
        self.assertFalse(creation.project_pool_of(held['jobs'], pinned['job_id']))
        self.assertEqual(self.start(), nominated)
        self.assertEqual(len(self.engine.starts), starts)
        # Recovery-required capacity remains occupied after manager restart.
        scheduler.require_recovery(held['jobs'], observed[1]['attempt_id'])
        self.adopted(held)
        self.ticked(held, rounds=2)
        self.assertIsNone(scheduler.role_assignment(held['jobs'], queued['job_id'], 'implementation'))
        self.assertEqual(len(self.engine.starts), starts)
        for item in observed:
            self.assertEqual(scheduler.role_assignment(held['jobs'], item['job_id'], 'implementation')['worker_id'], item['worker_id'])

    def test_unpinned_direct_jobs_reserve_distinct_private_lines(self):
        held = self.deployment()
        receipts = [self.answered(job_id=str(uuid4()), project=self.creation_project) for _ in range(2)]
        observed = self.running(held, receipts)
        self.assertEqual({one['worker_id'] for one in observed}, {'impl-a', 'impl-1'})
        self.assertEqual(len(self.engine.starts), 2)
        assignments = copy.deepcopy(scheduler.allocation_rows(held['jobs']))
        self.adopted(held)
        self.ticked(held, rounds=2)
        self.assertEqual(scheduler.allocation_rows(held['jobs']), assignments)
        self.assertEqual(len(self.engine.starts), 2)
        for item in observed:
            self._turn_worker = item['worker_id']
            self.assertEqual(self.turn(held, 'implementation', item['attempt_id'], item['job_id']), 0)
        self.assertEqual(len(self.produced), 2)

    def test_owner_reassignment_changes_execution_but_not_pinned_project_input(self):
        from baton_v12.job_manager import episodes, submission
        from tools import worker_assignment
        held = self.deployment()
        receipt = self.create_on('impl-a')
        self.adopted(held)
        job = receipt['job_id']
        stage = next(s for s in submission.stages_of(held['jobs'], job) if s['kind'] == 'implementation')
        attempt = episodes.attempting(stage, episodes.live_of(held['jobs'], stage['stage_id']))
        allocation = scheduler.reserve(held['jobs'], attempt, excluded={'worker_ids': ['impl-1']})
        scheduler.release(held['jobs'], allocation['assignment_id'], 'offer-settled-without-execution')
        source = creation.project_source_of(held['jobs'], job)
        worker_assignment.reassign(instance.layout(self.state)['instance'], job_id=job,
            role='implementation', worker_id='impl-1', expected_worker_id='impl-a',
            operation_id='owner-reassign-implementation', clock=lambda: '2026-09-02T00:00:00.000Z')
        from tools import stage_execution
        _, workers = stage_execution._job_workers(held['composed'].deployment, stage)
        self.assertEqual([w['worker_id'] for w in workers], ['impl-1'])
        self.assertEqual(creation.project_source_of(held['jobs'], job), source)
        self.assertEqual(held['composed'].deployment.binding_for(job)['source_worker_id'], 'impl-a')

    def test_historical_pool_ambiguity_keeps_source_worker_restriction(self):
        from tools import stage_execution
        held = self.deployment()
        receipt = self.answered(job_id=str(uuid4()), project=self.creation_project)
        self.adopted(held)
        binding = held['composed'].deployment.binding_for(receipt['job_id'])
        from baton_v12.job_manager import submission, stage_roles
        stage = next(s for s in submission.stages_of(held['jobs'], receipt['job_id']) if s['kind'] == 'implementation')
        legacy = dict(binding)
        legacy.pop('project_pool')
        # 09H: 084B2d judges the stage over the Run's frozen records and outputs (`worker_assignment`'s call), not a
        # template version.
        workers = stage_execution.servable_workers(held['composed'].deployment.given, legacy, stage,
            submission.job_of(held['jobs'], receipt['job_id']), creation.job_task_of(held['jobs'], receipt['job_id']),
            record=scheduler.stage_record(held['jobs'], stage), records=stage_roles.job_stages(held['jobs'], receipt['job_id']),
            outputs=stage_roles.job_outputs(held['jobs'], receipt['job_id']))
        self.assertEqual([w['worker_id'] for w in workers], [binding['source_worker_id']])
        # Removing or adding pool semantics in configuration cannot reinterpret
        # the retained admission, even before a first allocation exists.
        with mock.patch.object(held['composed'].deployment, 'binding_for', return_value=legacy):
            with self.assertRaisesRegex(ContractRefusal, 'execution selection'):
                stage_execution._job_workers(held['composed'].deployment, stage)
        self.assertEqual(self.engine.starts, [])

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
        self.git_task("a" * 40)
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
        self.assertEqual(json.loads(single_worker.job_task_reader(held["jobs"])(job_id=job))["declared_base"], self.BASE)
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
