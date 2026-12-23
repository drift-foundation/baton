"""Installed selection over real stores and exchange files; synthetic OCI only."""
import copy
import io
import json
import os
from pathlib import Path
from unittest import TestCase, mock

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import episodes, scheduler, submission
from tests.job_manager.fixtures import admitted_submit as submit
from baton_v12.worker_manager import attempts, exchange, stopped_settlement as owner, tokens
from tools import instance, job_manager, single_worker, stopped_settlement as command
from .test_stage_execution import ServingCase
from .test_single_worker import Engine
from tests.manager.test_exchange import Home
from tests.job_manager import fixtures
from tests.tools.test_command_refusals import installed  # 01L S6: old argv -> new spelling


class InstalledSettlement(ServingCase, Home):
    def setUp(self):
        super().setUp()
        self.places = instance.layout(self.root)
        Path(self.places['stores']).mkdir()
        os.rename(self.authority_path, self.places['authority_store'])
        self.authority_path = self.places['authority_store']
        self.config['authority_store'] = self.authority_path
        self.job_path = self.places['job_store']
        self.control_path = self.places['control_store']
        distro = Path(self.places['distro'])
        distro.mkdir(parents=True)
        Path(self.places['command']).write_text('deterministic packaged fixture')
        selector = instance.emit(self.root, authority_uuid=self.config['authority_uuid'], identity={'fixture': True}, runtime=instance.manifest(distro), now=1)
        instance.publish(self.places['instance'], selector)
        self.document = self.composed_document()
        Path(self.places['deployment']).write_text(json.dumps(self.document))
        # This fixture's scratch is outside its nominated checkout, exactly
        # as existing deployment tests arrange it. No validation is bypassed.
        self.patch_checkout = mock.patch('tools.stage_execution._checkout', return_value=self.checkout)
        self.patch_checkout.start()
        self.addCleanup(self.patch_checkout.stop)
        self.jobs, self.control = self.stores('settlement-fixture')
        submit(self.jobs, self.submission)
        self.engine = Engine()
        self.operations = self.operations(self.jobs, self.control, self.engine)
        self.addCleanup(self.operations.close)
        self.commanded(self.jobs, self.operations)
        self.stage = episodes.attempting(submission.stages_of(self.jobs, 'job-a')[0], episodes.episode_of(self.jobs, 'job-a/implementation', 1))
        # The real scheduler supplies the recorded owner that an installed
        # pooled deployment uses. The execution itself used ordinary owners.
        pool = {'schema': scheduler.POOL_SCHEMA, 'variant': 'fixture', 'separation_class': 'same-provider/same-model-fresh-context', 'workers': [
            {'worker_id': 'implementation-worker', 'lane': 'implementation', 'participant': self.config['participant'],
             'profile_name': self.config['profile_name'], 'profile_digest': self.config['profile_digest'], 'eligible_kinds': ['implementation']}]}
        scheduler.activate_pool(self.jobs, pool, {self.config['participant']: self.principal})
        scheduler.reserve(self.jobs, self.stage)
        self.delivery = single_worker.settlement_delivery(self.config, self.jobs, self.control, self.stage)
        request = exchange.observation(self.delivery)['command']
        self.ATTEMPT = self.stage['attempt_id']
        self.SESSION = single_worker._Observation._session_of(self.ATTEMPT)
        self.chain(self.delivery, request, answered=[], ending='faulted', stopped='describe', disposition=None, manifest_digest=None, fault_code='agent')
        self.engine.running = False
        self.operations.close()
        from baton_v12.worker_manager import workspaces
        workspaces.held_manager_instance(self.storage).release()
        from baton_v12.worker_manager import ControlStore
        self.control.close()
        self.control = ControlStore.open_readonly(self.control_path, incarnation="fixture-reader", clock=lambda: fixtures.NOW)
        self.addCleanup(self.control.close)
        self.engine_calls = []
        def reading(argv, *, seconds=None):
            self.engine_calls.append(argv)
            if argv[1] == 'ps':
                return Engine.answer()
            if argv[1] != 'inspect':
                raise AssertionError('settlement engine effect: ' + repr(argv))
            return self.engine(argv, seconds=seconds)
        self.runner = mock.patch.object(single_worker, 'effective_engine_run', return_value=reading)
        self.runner.start()
        self.addCleanup(self.runner.stop)

    def bound(self, document, **members):
        return {"session": self.SESSION, "attempt_id": self.ATTEMPT,
                "sequence_id": document["sequence_id"],
                "command_digest": exchange.observation(self.delivery)["command"]["command_digest"], **members}

    def call(self, verb, request=None, **selection):
        return command.execute(verb, self.places['instance'], document=request,
            clock=lambda: fixtures.NOW, **selection)

    def preview(self):
        return self.call('settlement-preview', job_id='job-a', stage_id=self.stage['stage_id'], episode=1, operation_id='operator-selection')

    def logical(self):
        return tuple(tuple(owner._connection.iterdump()) for owner in (self.jobs, self.control))

    def test_preview_settle_status_and_exact_replay(self):
        before = self.logical()
        preview = self.preview()
        self.assertEqual(preview['eligibility']['eligibility'], 'eligible')
        self.assertFalse(preview['eligibility']['reserved'])
        self.assertEqual(self.logical(), before)
        request = preview['request']
        self.assertEqual(self.call('settlement-status', request)['settlement']['state'], 'not-selected')
        before_axes = attempts.attempt_runtime_of(self.control, self.stage['attempt_id'])
        settled = self.call('settle-stopped', request)
        self.assertEqual(settled['settlement']['state'], 'settled')
        self.assertEqual(settled['settlement']['outcome']['execution_outcome'], 'failed-stopped')
        self.assertEqual(attempts.attempt_runtime_of(self.control, self.stage['attempt_id']), before_axes)
        self.assertEqual(exchange.observation(self.delivery)['state'], 'faulted')
        before = self.logical()
        with mock.patch.object(Authority, 'open_readonly', side_effect=AssertionError('replay Authority')), mock.patch.object(single_worker, 'settlement_delivery', side_effect=AssertionError('replay launch')):
            self.assertEqual(self.call('settle-stopped', request), settled)
            self.assertEqual(self.call('settlement-status', request), settled)
        self.assertEqual(self.logical(), before)

    def test_running_preview_and_settlement_hold_without_selection(self):
        self.engine.running = True
        preview = self.preview()
        self.assertEqual(preview['eligibility']['eligibility'], 'held')
        before = self.logical()
        self.assertFalse(self.call('settle-stopped', preview['request'])['settlement']['selected'])
        self.assertEqual(self.logical(), before)

    def test_foreign_selection_and_changed_request_refuse(self):
        request = self.preview()['request']
        for key, value in (('job_id', 'other'), ('stage_id', 'other'), ('episode', 2)):
            changed = copy.deepcopy(request)
            changed[key] = value
            with self.subTest(key=key), self.assertRaises(ContractRefusal):
                self.call('settle-stopped', changed)
        for key, value in (('attempt_id', 'other'), ('runtime_id', 'other'), ('failure_digest', 'sha256:' + 'f' * 64)):
            changed = copy.deepcopy(request)
            changed['request'][key] = value
            with self.subTest(key=key), self.assertRaises(ContractRefusal):
                self.call('settle-stopped', changed)
        self.call('settle-stopped', request)
        changed = copy.deepcopy(request)
        changed['request']['token']['generation'] += 1
        with self.assertRaises(ContractRefusal):
            self.call('settlement-status', changed)

    def test_packaged_manager_dispatch_reads_status(self):
        from tools import stack_command
        request = self.preview()['request']
        path = Path(self.root) / 'request.json'
        path.write_text(json.dumps(request))
        output = io.StringIO()
        with mock.patch('sys.stdout', output):
            self.assertEqual(stack_command.main(installed(['manager', 'settlement-status', '--instance', self.places['instance'], '--document', str(path)])), 0)
        self.assertEqual(json.loads(output.getvalue())['settlement']['state'], 'not-selected')

    def test_installed_argv_preview_and_settle_with_package_identity(self):
        from tools import stack_command
        output = io.StringIO()
        with mock.patch.object(stack_command, 'frozen', return_value=True), mock.patch.object(stack_command, 'executable', return_value=self.places['command']), mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), mock.patch('sys.stdout', output):
            self.assertEqual(stack_command.main(installed(['manager', 'settlement-preview', '--instance', self.places['instance'], '--job', 'job-a', '--stage', self.stage['stage_id'], '--episode', '1', '--request-id', 'installed-argv'])), 0)
            preview = json.loads(output.getvalue())
            self.assertEqual(preview['eligibility']['eligibility'], 'eligible')
            path = Path(self.root) / 'argv-request.json'
            path.write_text(json.dumps(preview['request']))
            output.seek(0)
            output.truncate()
            self.assertEqual(stack_command.main(installed(['manager', 'settle-stopped', '--instance', self.places['instance'], '--document', str(path)])), 0)
            self.assertEqual(json.loads(output.getvalue())['settlement']['state'], 'settled')
            with mock.patch.object(stack_command, 'executable', return_value='/another/package'):
                with self.assertRaises(instance.InstanceRefusal):
                    stack_command.main(installed(['manager', 'settlement-status', '--instance', self.places['instance'], '--document', str(path)]))

    def test_stale_assignment_refuses_new_selection_but_committed_replay_survives(self):
        request = self.preview()['request']
        with mock.patch.object(command._AssignmentReader, 'assignment_of', return_value=None):
            with self.assertRaises(ContractRefusal) as refused:
                self.call('settle-stopped', request)
            self.assertEqual(refused.exception.category, 'stale-assignment')
        self.assertEqual(self.call('settlement-status', request)['settlement']['state'], 'not-selected')
        self.call('settle-stopped', request)
        with mock.patch.object(command._AssignmentReader, 'assignment_of', side_effect=AssertionError('independent disposition read')):
            self.assertEqual(self.call('settle-stopped', request)['settlement']['state'], 'settled')

    def test_readonly_surfaces_never_open_writable_handles_or_runtime_status(self):
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore
        request = self.preview()['request']
        before = self.logical()
        with mock.patch.object(ControlStore, 'open', side_effect=AssertionError('writable control')), mock.patch.object(JobStore, 'open', side_effect=AssertionError('writable Jobs')), mock.patch.object(Authority, 'open', side_effect=AssertionError('writable Authority')):
            self.preview()
            with mock.patch.object(command, '_runtime', side_effect=AssertionError('status inspected engine')):
                self.call('settlement-status', request)
        self.assertEqual(self.logical(), before)

    def test_return_pending_recovery_and_operation_collision(self):
        request = self.preview()['request']
        with mock.patch.object(tokens.Governance, 'release', side_effect=RuntimeError('interrupted before return')):
            with self.assertRaises(RuntimeError):
                self.call('settle-stopped', request)
        self.assertEqual(self.call('settlement-status', request)['settlement']['state'], 'release-pending')
        changed = copy.deepcopy(request)
        changed['operation_id'] = 'second-selection'
        changed['request']['operation_id'] = command._operation(changed)
        with self.assertRaises(ContractRefusal):
            self.call('settle-stopped', changed)
        with mock.patch.object(Authority, 'open_readonly', side_effect=AssertionError('resumed Authority')), mock.patch.object(single_worker, 'settlement_delivery', side_effect=AssertionError('resumed launch')):
            self.assertEqual(self.call('settle-stopped', request)['settlement']['state'], 'settled')

    def test_malformed_request_and_changed_package_refuse_before_writes(self):
        from baton_v12.worker_manager import ControlStore
        request = self.preview()['request']
        changed = copy.deepcopy(request)
        del changed['request']['attempt_id']
        with mock.patch.object(ControlStore, 'open', side_effect=AssertionError('opened writable')):
            with self.assertRaises(ContractRefusal):
                self.call('settle-stopped', changed)
            Path(self.places['command']).write_text('replaced package')
            with self.assertRaises(instance.InstanceRefusal):
                self.call('settle-stopped', request)

    def test_instance_busy_refuses_and_invocation_is_exclusive(self):
        import subprocess
        import sys
        from tools.fresh_attempt_ports import InstanceOwnership
        request = self.preview()['request']
        # An actual separate process owns the product guard; no engine is run.
        script = '''import sys
from baton_v12.worker_manager import ControlStore, workspaces
with ControlStore.open_readonly(sys.argv[1], incarnation="guard-proof", clock=lambda: "2026-09-02T00:00:00.000Z") as c:
 with workspaces.hold_manager_instance(c, sys.argv[2]):
  print("held", flush=True)
  sys.stdin.readline()
'''
        child = subprocess.Popen([sys.executable, '-c', script, self.control_path, self.storage], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'held')
            with self.assertRaises(ContractRefusal):
                self.call('settle-stopped', request)
        finally:
            child.communicate('\n', timeout=10)
        ownership = InstanceOwnership.of(self.control, self.document)
        with ownership.invocation('settlement:' + request['request']['attempt_id']):
            with self.assertRaises(ContractRefusal):
                self.call('settle-stopped', request)
        self.assertEqual(self.call('settlement-status', request)['settlement']['state'], 'not-selected')

    def test_running_removal_refuses_before_serving_composition(self):
        before = self.logical()
        with mock.patch.object(command, '_composed', side_effect=AssertionError('serving composition')):
            with self.assertRaisesRegex(ContractRefusal, 'positively stopped'):
                command.preview_removal(self.places['instance'], job_id='job-a', attempt_id=self.ATTEMPT, clock=lambda: fixtures.NOW)
            with self.assertRaisesRegex(ContractRefusal, 'stale settlement preview.*positively stopped'):
                command.remove(self.places['instance'], job_id='job-a', attempt_id=self.ATTEMPT, digest_given='sha256:' + '0' * 64, reason='ineligible', clock=lambda: fixtures.NOW)
        self.assertEqual(self.logical(), before)

    def test_removal_revalidates_under_exclusion_before_composition(self):
        from contextlib import contextmanager
        from tools.fresh_attempt_ports import InstanceOwnership
        real_held = InstanceOwnership.held
        real_runtime = attempts.attempt_runtime_of
        under_guard = False
        observations = []
        @contextmanager
        def held(ownership):
            nonlocal under_guard
            with real_held(ownership):
                under_guard = True
                yield
        def runtime(control, attempt):
            observations.append(under_guard)
            return dict(real_runtime(control, attempt), execution_runtime='running' if under_guard else 'quiescent')
        before = self.logical()
        with mock.patch.object(InstanceOwnership, 'held', held), mock.patch.object(attempts, 'attempt_runtime_of', side_effect=runtime), mock.patch.object(command, '_composed', side_effect=AssertionError('serving composition')):
            previewed = command.preview_removal(self.places['instance'], job_id='job-a', attempt_id=self.ATTEMPT, clock=lambda: fixtures.NOW)
            with self.assertRaisesRegex(ContractRefusal, 'stale settlement preview.*positively stopped'):
                command.remove(self.places['instance'], job_id='job-a', attempt_id=self.ATTEMPT, digest_given=previewed['digest'], reason='changed selection', clock=lambda: fixtures.NOW)
        self.assertEqual(observations, [False, False, True])
        self.assertEqual(self.logical(), before)

    def test_unknown_and_foreign_engine_answers_hold_exact_generation(self):
        for runtime, running in (('foreign-runtime', False), (self.engine.runtime_id, None)):
            with self.subTest(runtime=runtime, running=running):
                self.engine.runtime_id, self.engine.running = runtime, running
                preview = self.preview()
                self.assertEqual(preview['eligibility']['eligibility'], 'held')
                before = self.logical()
                result = self.call('settle-stopped', preview['request'])['settlement']
                self.assertFalse(result['selected'])
                self.assertEqual(self.logical(), before)


class BacklogRecovery(TestCase):
    """Real owners, disposable stores/Git, deterministic engine and failed agent.

    No scheduler release, writer revocation or cleanup receipt is supplied
    by the test. Recovery uses normal installed command dispatch.
    """

    def test_destroyed_expired_fault_recovers_through_abandonment(self):
        self.exercise(uncertain=False)

    def test_uncertain_writer_listing_holds_until_reconciled_after_restart(self):
        self.exercise(uncertain=True)

    def test_missing_conflicting_and_ineligible_evidence_holds_allocation(self):
        self.exercise(uncertain=False, invalid=True)

    def test_provider_bound_preview_and_expired_recovery(self):
        self.exercise(uncertain=False, provider_bound=True)

    def test_foreign_provider_worker_holds_preview_and_removal(self):
        self.exercise(uncertain=False, provider_bound=True, foreign_worker=True)

    def exercise(self, *, uncertain, invalid=False, provider_bound=False, foreign_worker=False):
        from datetime import datetime, timedelta
        from baton_v12.job_manager import creation, status, sweep
        from baton_v12.worker_manager import intake, review_cycles
        from . import test_stage_execution as execution
        from tools import stage_execution, creation_ports
        from baton_v12.job_manager import templates
        import uuid

        from . import test_provider_selection as providers
        case = providers.SelectedBase() if provider_bound else execution.ComposedOneJobCase()
        self.addCleanup(case.doCleanups)
        case.setUp()
        places = instance.layout(case.root)
        Path(places['stores']).mkdir()
        os.rename(case.authority_path, places['authority_store'])
        case.authority_path = case.config['authority_store'] = places['authority_store']
        case.job_path, case.control_path = places['job_store'], places['control_store']
        Path(places['distro']).mkdir()
        Path(places['command']).write_text('deterministic packaged fixture')
        selector = instance.emit(case.root, authority_uuid=case.config['authority_uuid'], identity={'fixture': True}, runtime=instance.manifest(places['distro']), now=1)
        instance.publish(places['instance'], selector)
        queued_id = str(uuid.uuid4())
        queued_work = creation.generated_work_id(case.config['authority_uuid'], queued_id)
        selection = dict(schema=stage_execution.MULTI_CONFIG_SCHEMA,
            job_bindings=[dict(job_id=job, job_work_id=work, review_work_id=work,
                               line_declared_base=case.base, canonical_target_id='target-a', source_worker_id='implementation-worker')
                          for job, work in [('job-a', case.work), (queued_id, queued_work)]])
        secret = Path(case.root) / 'provider.token'
        secret.write_text(case.secret)
        secret.chmod(0o600)
        registry = Path(case.root) / 'credential-sources.json'
        registry.write_text(json.dumps({'schema': 'baton.user-credential-sources/1', 'sources': [
            {'provider': 'fixture', 'reference': 'fixture/one', 'path': str(secret)}]}))
        registry.chmod(0o600)
        case.config['credential_sources'] = str(registry)
        from tests.job_manager.project_fixture import PROJECT
        # 09E (084L3, owner Round 12: any stage worker serves any template stage): the queued Job is bound to
        # `implementation-worker` (the request's `implementation_worker`, not the project pool), so it waits for the capacity the
        # held fault pins instead of taking the idle review worker. Admission reads back the same source pin.
        selection['job_bindings'][1].update(
            project_source=dict(project_uuid=PROJECT, source=case.source, revision=case.base))
        document = case.composed_document(line_declared_base=case.base, **selection)
        instance.publish(places['deployment'], document)
        jobs, control, operations = case.serving(**dict(selection, job_bindings=selection['job_bindings'][:1]))
        submit(jobs, case.submission)
        case.drive(jobs, operations, 'implementation', 'waiting')
        attempt = case.only_attempt(operations, 'implementation')
        operations.close()
        identity = creation_ports.instance_identity(case.root)
        authorization = creation_ports.WorkAuthorization.opened(case.authority_path,
            authority_uuid=case.config['authority_uuid'], route=fixtures.ROUTE, identity=identity,
            producers=job_manager._producers_of(document))
        self.addCleanup(authorization.dispose)
        from tests.job_manager.project_fixture import PROJECT, TEAM
        from tools import project_catalog
        instance.publish(places['install_inputs'], {'owner_participant': 'baton.slaw', 'line_declared_base': case.base})
        owner = project_catalog._authenticate(selector, places['instance'])
        source = next(w['deployment']['nominated_source'] for w in document['workers'] if w['worker_id'] == 'implementation-worker')
        with Authority.open(case.authority_path) as authority:
            authority.register_team(owner, TEAM, 'Fixture team', operation_id='team')
            authority.register_project(owner, PROJECT, 'Fixture project', TEAM, source, operation_id='project')
        request = dict(schema=creation.PROJECT_REQUEST_SCHEMA, project_uuid=PROJECT,
            template=creation.templates.IMPLEMENTATION_REVIEW,  # 084S: a request names its template (084B2b: no default)
            task=dict(task_id='queued-backlog', job_id=queued_id, statement='Wait for the original worker.'),
            source_selection=creation.INSTALLED_SOURCE, implementation_worker='implementation-worker',
            scope=dict(work=['harness.py'], tests=['harness.py']), acceptance=['Run after capacity is safely released.'])
        with mock.patch.object(stage_execution, '_checkout', return_value=case.checkout), mock.patch.object(jobs, '_clock', return_value=fixtures.SOON):
            creation.create_template_job(jobs, None, request=request,
                derivation=creation_ports.DeploymentDerivation(case.root, identity=identity),
                authorization=authorization, project_admission=creation_ports.ProjectAdmission(case.root, authorization, document, request),
                binding=creation_ports.NewJobBinding(case.root, identity=identity),
                ownership=creation_ports.InstanceOwnership.of(control, document, identity=identity))
        jobs.close()
        control.close()
        engine = case.engine
        with mock.patch.object(case, 'quiescing', return_value=engine):
            jobs, control, operations = case.serving(**selection)
        stage = episodes.attempting(submission.stages_of(jobs, 'job-a')[0], episodes.episode_of(jobs, 'job-a/implementation', 1))
        deployment = next(w['deployment'] for w in document['workers'] if w['worker_id'] == 'implementation-worker')
        delivery = single_worker.settlement_delivery(deployment, jobs, control, stage, worker_id=scheduler.allocation_of(jobs, attempt)["worker_id"])

        case.worker_of(operations, 'implementation')._mounted(stage, attempt, checkpoint=False)

        writer = review_cycles.writer_for_attempt(control, attempt_id=attempt, generation=attempts.assignment_of(control, attempt)['generation'])
        self.assertEqual(writer['state'], 'active')
        workspace = Path(review_cycles.line_of(control, writer['line_id'])['line_path'])
        marker = workspace / 'partial-failed-output'
        # The real worker exchange records the fault after the deterministic
        # provider writes partial output. Git and all product owners remain real.
        import claude_agent
        original_provider = case.provider()
        def failed_provider(argv, **kwargs):
            if argv[0] == claude_agent.PROVIDER_PROGRAM and argv != ['claude', '--version']:
                marker.write_bytes(b'preserve failed implementation')
                raise RuntimeError('deterministic handoff fault')
            return original_provider(argv, **kwargs)
        with mock.patch.object(case, 'provider', return_value=failed_provider):
            self.assertEqual(case.turn(control, 'implementation', attempt, case.mounted(operations, 'implementation', attempt)), 1)
        queued_episode = episodes.episode_of(jobs, queued_id + '/implementation', 1)
        queued_spec = submission.job_of(jobs, queued_id)
        failure = exchange.observation(delivery)
        self.assertEqual(failure['state'], 'faulted')
        self.assertEqual(marker.read_bytes(), b'preserve failed implementation')
        def files():
            return {str(p.relative_to(workspace)): p.read_bytes() for p in workspace.rglob('*') if p.is_file()}
        preserved_files = files()
        def installed_preview():
            with mock.patch.object(stage_execution, '_checkout', return_value=case.checkout), mock.patch.object(single_worker, 'effective_engine_run', return_value=case.engine):
                return command.execute('settlement-preview', places['instance'], job_id='job-a', stage_id=stage['stage_id'], episode=1, operation_id='provider-preview', clock=lambda: fixtures.NOW)

        if provider_bound:
            # Use the ordinary preview over the original provider-backed launch.
            self.assertEqual(installed_preview()['request']['request']['attempt_id'], attempt)
        if foreign_worker:
            from baton_v12.worker_manager import launch
            from baton_v12 import provider_policy
            launch_path = Path(deployment['launch_home']) / attempt / Path(launch.LAUNCH_TARGET).name
            original_launch = launch_path.read_bytes()
            def write_launch(content):
                mode = launch_path.stat().st_mode & 0o777
                launch_path.chmod(0o600)
                try:
                    launch_path.write_bytes(content)
                finally:
                    launch_path.chmod(mode)
            payload = launch.payload_of(json.loads(original_launch))
            foreign = provider_policy.delivery(deployment['provider_contract'],
                adapter_digest=deployment['adapter_digest'], profile_digest=deployment['profile_digest'],
                tool_policy_digest=deployment['input_manifest']['tool_policy_digest'],
                authority_uuid=case.config['authority_uuid'], job_id='job-a',
                worker_id='foreign-worker', attempt_id=attempt)
            changed = launch.launch_document(session=payload['session'], contract=payload['contract'],
                role=payload['role'], transport=payload['transport'],
                job_execution=payload['job_execution'], provider_selection=foreign)
            write_launch(launch._bytes(changed))
            with self.assertRaises(ContractRefusal):
                installed_preview()
            self.assertEqual(scheduler.allocation_of(jobs, attempt)['allocation_state'], 'reserved')
            self.assertEqual(review_cycles.writer_of(control, writer['writer_id']), writer)
            write_launch(original_launch)
        runtime = attempts.attempt_runtime_of(control, attempt)['runtime_id']
        later = (datetime.fromisoformat(fixtures.NOW.replace('Z', '+00:00')) + timedelta(seconds=tokens.LIFETIME_SECONDS + 60)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        self.enterContext(mock.patch.object(fixtures, 'NOW', later))
        adapter = job_manager._ReclaimAdapter('docker', case.engine, custodian_image_digest='sha256:' + 'c' * 64)
        with mock.patch.object(control, '_clock', return_value=later):
            intake.reclaim_expired_resource(control, adapter, attempt_id=attempt, govern=tokens.workspace_governance())
            settled = intake.settle_revoked_resource(control, adapter, attempt_id=attempt, govern=tokens.workspace_governance())
        self.assertEqual(settled['settled'], 'returned', settled)
        token = next(r['token'] for r in attempts.runtime_recovery_inventory(control) if r['attempt_id'] == attempt)
        self.assertTrue(token['expired'])
        self.assertTrue(token['revoked'])
        self.assertTrue(token['returned'])
        self.assertEqual(token['container'], runtime)
        permission = {key: token[key] for key in ('domain', 'generation', 'owner', 'launch')}
        self.assertFalse(tokens.effects_permitted(control, permission))
        with self.assertRaises(ContractRefusal):
            tokens.admit_activation(control, permission, container=runtime)

        for restart in range(2):
            if restart:
                engine = case.engine
                operations.close()
                jobs.close()
                control.close()
                with mock.patch.object(case, 'quiescing', return_value=engine):
                    jobs, control, operations = case.serving(**selection)
            for _ in range(3):
                sweep(jobs, operations, now=later)
            observed = status(jobs, operations, observed_at=later)
            original = next(j for j in observed['jobs'] if j['job_id'] == 'job-a')['stages'][0]
            queued = next(j for j in observed['jobs'] if j['job_id'] == queued_id)['stages'][0]
            self.assertEqual(attempts.attempt_runtime_of(control, attempt)['execution_runtime'], 'destroyed')
            self.assertEqual(attempts.attempt_runtime_of(control, attempt)['cleanup'], 'pending')
            self.assertIsNone(episodes.episode_of(jobs, stage['stage_id'], 1)['ended_state'])
            self.assertEqual(scheduler.allocation_of(jobs, attempt)['allocation_state'], 'reserved')
            self.assertEqual(review_cycles.writer_of(control, writer['writer_id']), writer)
            self.assertEqual(exchange.observation(delivery), failure)
            self.assertEqual(marker.read_bytes(), b'preserve failed implementation')
            self.assertEqual(original['state'], 'exceptional')
            self.assertEqual(queued['state'], 'queued', queued)
            self.assertIsNone(queued['allocation'])
            self.assertIn('capacity', str(queued['deferral']))
            self.assertEqual(episodes.episode_of(jobs, queued_id + '/implementation', 1), queued_episode)
            self.assertEqual(len(case.engine.starts), 1)
            operations.close()
        jobs.close()
        control.close()
        engine = case.engine
        with mock.patch.object(case, 'quiescing', return_value=engine):
            jobs, control, operations = case.serving(**selection)
        def installed_remove(reason='recover expired fault'):
            from tools import stack_command
            operations.close()
            output = io.StringIO()
            answers = []
            real_abandon = intake.abandon_attempt
            def recording(*args, **kwargs):
                answer = real_abandon(*args, **kwargs)
                answers.append(answer)
                return answer
            previewed = io.StringIO()
            with mock.patch.object(stage_execution, '_checkout', return_value=case.checkout), mock.patch.object(single_worker, 'effective_engine_run', return_value=engine), mock.patch.object(stack_command, 'frozen', return_value=True), mock.patch.object(stack_command, 'executable', return_value=places['command']), mock.patch.object(job_manager, '_utc_clock', return_value=lambda: later), mock.patch.object(intake, 'abandon_attempt', side_effect=recording):
                with mock.patch('sys.stdout', previewed):
                    self.assertEqual(stack_command.main(installed(['manager', 'settlement-preview', '--instance', places['instance'], '--job', 'job-a', '--attempt', attempt])), 0)
                with mock.patch('sys.stdout', output):
                    self.assertEqual(stack_command.main(installed(['manager', 'settlement-remove', '--instance', places['instance'], '--job', 'job-a', '--attempt', attempt, '--digest', json.loads(previewed.getvalue())['digest'], '--reason', reason])), 0)
            report = json.loads(output.getvalue())
            self.assertTrue(report['removed'])
            self.assertEqual(report['attempt_id'], attempt)
            self.assertEqual(report['after'], {'execution_runtime': 'destroyed', 'cleanup': 'retained'})
            self.assertEqual(report['reason'], 'recover expired fault')
            return answers[0]

        if foreign_worker:
            write_launch(launch._bytes(changed))
            effects = list(engine.vectors)
            with mock.patch.object(command, '_composed', side_effect=AssertionError('ineligible composition')):
                with self.assertRaises(ContractRefusal):
                    installed_remove()
            self.assertIsNone(intake.abandonment_declared(control, attempt_id=attempt))
            self.assertEqual(scheduler.allocation_of(jobs, attempt)['allocation_state'], 'reserved')
            self.assertEqual(review_cycles.writer_of(control, writer['writer_id']), writer)
            self.assertEqual(files(), preserved_files)
            self.assertEqual(engine.vectors, effects)
            write_launch(original_launch)

        if invalid:
            # Corrupt only read-boundary answers; never manufacture a receipt
            # or change the real token/attempt. Every refusal precedes intent.
            real_token = tokens.token_of
            variants = [None] + [dict(token, **{key: value}) for key, value in (
                ('execution', 'another-attempt'), ('container', 'another-runtime'),
                ('operation', 'another-start'),
                ('launch', None), ('expired', False), ('revoked', False),
                ('returned', False), ('activating', True), ('activation_started', None))]
            for changed in variants:
                def reading_token(store, domain, generation):
                    if (domain, generation) == (token['domain'], token['generation']):
                        return copy.deepcopy(changed)
                    return real_token(store, domain, generation)
                with self.subTest(token=changed), mock.patch.object(tokens, 'token_of', side_effect=reading_token):
                    with self.assertRaises(ContractRefusal):
                        installed_remove()
                self.assertIsNone(intake.abandonment_declared(control, attempt_id=attempt))
                self.assertEqual(scheduler.allocation_of(jobs, attempt)['allocation_state'], 'reserved')
                self.assertEqual(files(), preserved_files)
                self.assertEqual(len(engine.starts), 1)
            real_request = command._core_request
            for key in ('owner', 'launch', 'generation'):
                def conflicting_request(*args):
                    result = real_request(*args)
                    result['token'][key] = 999 if key == 'generation' else 'another-identity'
                    return result
                with self.subTest(binding=key), mock.patch.object(command, '_core_request', side_effect=conflicting_request):
                    with self.assertRaises(ContractRefusal):
                        installed_remove()
                self.assertIsNone(intake.abandonment_declared(control, attempt_id=attempt))
                self.assertEqual(scheduler.allocation_of(jobs, attempt)['allocation_state'], 'reserved')
            real_runtime = attempts.attempt_runtime_of
            for runtime_state in ('running', 'uncertain', 'not-started'):
                def reading_runtime(store, identity):
                    result = real_runtime(store, identity)
                    return dict(result, execution_runtime=runtime_state) if identity == attempt else result
                with self.subTest(runtime=runtime_state), mock.patch.object(attempts, 'attempt_runtime_of', side_effect=reading_runtime):
                    with self.assertRaises(ContractRefusal):
                        installed_remove()
                self.assertIsNone(intake.abandonment_declared(control, attempt_id=attempt))
                self.assertEqual(scheduler.allocation_of(jobs, attempt)['allocation_state'], 'reserved')
            with mock.patch.object(single_worker, 'settlement_delivery', return_value=None):
                with self.assertRaises(ContractRefusal):
                    installed_remove()
            self.assertIsNone(intake.abandonment_declared(control, attempt_id=attempt))

        if uncertain:
            real_engine = type(engine).__call__
            def unknown_listing(engine, argv, **kwargs):
                if argv[1] == 'ps':
                    return engine.answer(status=1, stderr='deterministic writer inventory unavailable')
                return real_engine(engine, argv, **kwargs)
            with mock.patch.object(type(engine), '__call__', unknown_listing):
                with self.assertRaises(ContractRefusal) as refused:
                    installed_remove()
            self.assertEqual((refused.exception.category, refused.exception.code), ('policy', 'denied'))
            self.assertIn('existing helpers this manager could not observe', refused.exception.message)
            self.assertEqual(attempts.attempt_runtime_of(control, attempt)['cleanup'], 'pending')
            self.assertEqual(scheduler.allocation_of(jobs, attempt)['allocation_state'], 'reserved')
            operations.close()
            jobs.close()
            control.close()
            with mock.patch.object(case, 'quiescing', return_value=engine):
                jobs, control, operations = case.serving(**selection)
        answer = installed_remove()
        self.assertEqual(answer['cleanup']['cleanup'], 'retained')
        cessation = intake.historical_writer_cessation(control, answer['cleanup']['operation'])
        self.assertEqual((cessation['attempt_id'], cessation['container'], cessation['state']), (attempt, runtime, 'absent'))
        # Expiry already returned this token: abandonment establishes fresh
        # cessation for its destroy, with no outstanding resource schedule.
        self.assertEqual((cessation['generation'], cessation['launch']), (None, None))
        self.assertEqual(tokens.token_of(control, token['domain'], token['generation']), token)
        self.assertEqual(cessation['helpers'], [])
        retained = intake.removal_terminal_of(control, attempt_id=attempt)
        self.assertEqual((retained['ending'], retained['fault_code'], retained['answered'], retained['manifest_digest']),
                         ('faulted', 'agent', ['describe'], None))
        self.assertEqual(retained['command_digest'], failure['command']['command_digest'])
        self.assertEqual(retained['sequence_id'], failure['command']['sequence_id'])
        self.assertEqual(files(), preserved_files)
        # The logical line writer is retained, not silently revoked or reused.
        # Physical writer exclusion comes from exact cessation, revoked token
        # and the abandonment's Authority fence; B has its own Work and line.
        self.assertEqual(review_cycles.writer_of(control, writer['writer_id']), writer)
        self.assertTrue(answer['fenced']['fenced'])
        self.assertEqual(scheduler.allocation_of(jobs, attempt)['allocation_state'], 'reserved')
        releases = []
        real_release = scheduler.release
        def releasing(store, assignment_id, reason):
            if assignment_id == attempt:
                self.assertEqual(intake.historical_writer_cessation(control, answer['cleanup']['operation']), cessation)
                self.assertEqual(attempts.attempt_runtime_of(control, attempt)['cleanup'], 'retained')
                self.assertFalse(tokens.effects_permitted(control, permission))
                releases.append(assignment_id)
            return real_release(store, assignment_id, reason)
        with mock.patch.object(scheduler, 'release', side_effect=releasing):
            for restart in range(2):
                operations.close()
                jobs.close()
                control.close()
                with mock.patch.object(case, 'quiescing', return_value=engine):
                    jobs, control, operations = case.serving(**selection)
                effects = [v for v in engine.vectors if v[1] in ('create', 'start', 'stop', 'rm')]
                self.assertEqual(installed_remove(reason='retry does not replace original reason'), answer)
                jobs.close()
                control.close()
                with mock.patch.object(case, 'quiescing', return_value=engine):
                    jobs, control, operations = case.serving(**selection)
                self.assertEqual([v for v in engine.vectors if v[1] in ('create', 'start', 'stop', 'rm')], effects)
                for _ in range(6):
                    sweep(jobs, operations, now=later)
                view = status(jobs, operations, observed_at=later)
                queued = next(j for j in view['jobs'] if j['job_id'] == queued_id)['stages'][0]
                original = next(j for j in view['jobs'] if j['job_id'] == 'job-a')['stages'][0]
                self.assertEqual(queued['state'], 'waiting', queued)
                self.assertEqual(queued['attempt_id'], queued_episode['attempt_id'])
                self.assertEqual(queued['allocation']['worker_id'], 'implementation-worker')
                self.assertEqual(submission.job_of(jobs, queued_id), queued_spec)
                self.assertEqual(original['state'], 'exceptional')
                self.assertEqual(original['removal']['terminal'], retained)
                self.assertEqual(len(engine.starts), 2)
                self.assertEqual(files(), preserved_files)
        self.assertEqual(releases, [attempt])
        release = jobs.operation_record('allocation.released:' + attempt)
        self.assertEqual(release['state'], 'committed')
        self.assertEqual(scheduler.allocation_of(jobs, attempt)['release_reason'], 'cleanup-retained')


class InstalledWriterPreflight(TestCase):
    """Packaged dispatch reaches the real proof owner, external metadata simulated."""
    def test_command_runs_collector_as_calling_uid_and_safe_unknown_is_nonzero(self):
        from tools import stack_command, writer_preflight
        from baton_v12.worker_manager import writer_trust
        configuration = dict(managed_roots={'selected-instance': ['/managed']})
        seen = []
        def observe(proof, roots):
            seen.append((os.geteuid(), proof.adapter.writer_instance, roots, type(proof.metadata)))
            writer_trust.unknown()
        stream = io.StringIO()
        with mock.patch.object(writer_trust, 'load', return_value=configuration), mock.patch.object(writer_trust.Proof, 'observe', observe), mock.patch('sys.stdout', stream):
            self.assertEqual(stack_command.main(['admin', 'writer-preflight', '--configuration', '/selected-manifest']), 1)
        self.assertEqual(seen, [(os.geteuid(), 'selected-instance', ['/managed'], writer_trust.LinuxMetadata)])
        self.assertEqual(json.loads(stream.getvalue())['outcome'], 'unknown')
        self.assertNotIn('/managed', stream.getvalue())
        self.assertNotIn('/selected-manifest', stream.getvalue())

    def test_manifest_alone_cannot_supply_a_preflight_result(self):
        from tools import stack_command
        from baton_v12.worker_manager import writer_trust
        configuration = dict(managed_roots={'selected-instance': ['/managed']})
        stream = io.StringIO()
        with mock.patch.object(writer_trust, 'load', return_value=configuration), mock.patch.object(writer_trust, 'governed'), mock.patch.object(writer_trust.LinuxMetadata, 'path'), mock.patch.object(writer_trust, 'prospective_regions', return_value=[]), mock.patch.object(writer_trust, 'root_pins', return_value=[]), mock.patch.object(writer_trust.LinuxMetadata, 'service', side_effect=PermissionError), mock.patch('sys.stdout', stream):
            self.assertEqual(stack_command.main(['admin', 'writer-preflight', '--configuration', '/selected-manifest']), 1)
        self.assertEqual(json.loads(stream.getvalue())['outcome'], 'unknown')
