"""Real installed owner CLI, stores and manager; daemon/provider process simulated.

All repositories, selectors and stores are disposable. The worker adapter,
verification command, Git checkpoints, assignments and dispatch are real.
"""
import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import episodes, job_control, main_thread, worker_inbox
from tests.job_manager.fixtures import admitted_submit as submit
from tests.job_manager import fixtures
from tests.tools import test_native_handoffs as native
from tools import instance, job_manager, stage_execution
from baton_v12.job_manager.manager import sweep as manager_sweep
from tests.tools.test_command_refusals import installed  # 01L S6b: old argv -> job VERB J


class OwnerPhaseStart(native.HandoffJobCase):
    def setUp(self):
        super().setUp()
        self.places = instance.layout(self.root)
        Path(self.places['stores']).mkdir(mode=0o700)
        os.rename(self.authority_path, self.places['authority_store'])
        self.authority_path = self.config['authority_store'] = self.places['authority_store']
        self.job_path, self.control_path = self.places['job_store'], self.places['control_store']
        Path(self.places['distro']).mkdir()
        Path(self.places['command']).write_text('fixture installed runtime\n')
        instance.publish(self.places['instance'], instance.emit(self.root, authority_uuid=self.config['authority_uuid'],
                         identity={'fixture': True}, runtime=instance.manifest(self.places['distro']), now=1))
        instance.publish(self.places['install_inputs'], {'owner_participant': native.OWNER})
        instance.publish(self.places['deployment'], self.composed_document(line_declared_base=self.base))
        with Authority.open(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            authority.grant_capability(native.OWNER, 'start-phase', scope=authority.project_work(self.work)['scope'])
        self.job, self.control, self.ops = self.serving()
        # Ordinary owner delivery has implementation and review, with manual integration.
        self.submission['jobs'][0]['stages'] = [row for row in self.submission['jobs'][0]['stages'] if row['kind'] != 'integration']
        submit(self.job, self.submission)
        self.template_job(self.job)
        self.ops.close()
        from tools import stopped_settlement
        self.enterContext(mock.patch.object(stopped_settlement, '_composed', side_effect=lambda config, jobs, control:
            stage_execution.operations_from(config, jobs, control, engine_run=self.engine,
                credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)))
        original_engine = type(self.engine).__call__
        def engine_run(engine, argv, **kwargs):
            if argv[1] == 'ps' and argv[-1] == '{{.ID}}':
                return engine.answer(stdout='')
            return original_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), '__call__', engine_run))

    def select(self, phase='implementation', operation='first', body=None, evidence=()):
        args = ['start-phase', '--instance', self.places['instance'], '--job', self.JOB_ID, '--phase', phase, '--request-id', operation]
        if body is not None:
            args += ['--body', body]
        for reference in evidence:
            args += ['--evidence', json.dumps(reference)]
        stream = io.StringIO()
        from contextlib import redirect_stdout
        from tools import stack_command
        with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(stream):
            self.assertEqual(stack_command.main(installed(['manager', *args])), 0)
        return json.loads(stream.getvalue())

    def reconnect(self):
        self.ops = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), self.job, self.control,
            engine_run=self.engine, credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        self._composed = self.ops
        self.addCleanup(self.ops.close)

    def ended_answer(self, phase, *, collect_before_expiry=False):
        """Simulate fdc759f8's answered exchange, then expired runtime reclamation."""
        from datetime import datetime, timedelta
        from baton_v12.job_manager import sweep, scheduler
        from baton_v12.worker_manager import attempts, intake, tokens
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        producer = self.only_attempt(self.ops, 'implementation')
        self.assertEqual(self.turn(self.control, 'implementation', producer,
            self.mounted(self.ops, 'implementation', producer), edits={'harness.py': "print('retained candidate')\n"}), 0)
        attempt = producer
        if phase == 'review':
            self.drive(self.job, self.ops, 'review', 'waiting')
            attempt = self.only_attempt(self.ops, 'review')
            # A completed provider turn with no review-report.json is not a verdict.
            self.assertEqual(self.turn(self.control, 'review', attempt,
                self.mounted(self.ops, 'review', attempt)), 0)
        if collect_before_expiry:
            # The field review was frozen and collected before its token expired.
            from baton_v12.worker_manager import frozen_output_of
            sweep(self.job, self.ops, now=fixtures.NOW)
            self.assertEqual(frozen_output_of(self.control, attempt)['disposition'], 'unable')
            self.assertIsNotNone(intake.intake_receipt_of(self.control, attempt))
        self.ended_workspace = Path(self.mounted(self.ops, phase, attempt)['workspace'])
        self.ended_bytes = {str(p.relative_to(self.ended_workspace)): p.read_bytes() for p in self.ended_workspace.rglob('*') if p.is_file() and '.git' not in p.parts}
        runtime = attempts.attempt_runtime_of(self.control, attempt)['runtime_id']
        self.engine.__dict__.setdefault('gone', set()).add(runtime)
        later = (datetime.fromisoformat(fixtures.NOW.replace('Z', '+00:00')) + timedelta(seconds=tokens.LIFETIME_SECONDS + 60)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        adapter = job_manager._ReclaimAdapter('docker', self.engine, custodian_image_digest='sha256:' + 'c' * 64)
        with mock.patch.object(self.control, '_clock', return_value=later):
            intake.reclaim_expired_resource(self.control, adapter, attempt_id=attempt, govern=tokens.workspace_governance())
            intake.settle_revoked_resource(self.control, adapter, attempt_id=attempt, govern=tokens.workspace_governance())
            for _ in range(3):
                sweep(self.job, self.ops, now=later)
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['execution_runtime'], 'destroyed')
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        self.ops.close()
        self.enterContext(mock.patch.object(fixtures, 'NOW', later))
        return attempt

    def stopped_field(self, phase='review'):
        """Real answered/sealed field state, before the original token expires."""
        from baton_v12.job_manager import sweep, scheduler
        from baton_v12.worker_manager import attempts, frozen_output_of, intake
        real_engine = type(self.engine).__call__
        def filtered(engine, argv, **kwargs):
            # The fixture has no custody-helper containers. Honor Docker's
            # name filter instead of returning the execution as a helper.
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return real_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), '__call__', filtered))
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        producer = self.only_attempt(self.ops, 'implementation')
        self.assertEqual(self.turn(self.control, 'implementation', producer,
            self.mounted(self.ops, 'implementation', producer), edits={'harness.py': "print('retained candidate')\n"}), 0)
        attempt = producer
        if phase == 'review':
            self.drive(self.job, self.ops, 'review', 'waiting')
            attempt = self.only_attempt(self.ops, 'review')
            self.assertEqual(self.turn(self.control, 'review', attempt, self.mounted(self.ops, 'review', attempt)), 0)
            sweep(self.job, self.ops, now=fixtures.NOW)
            self.assertEqual(frozen_output_of(self.control, attempt)['disposition'], 'unable')
            self.assertIsNotNone(intake.intake_receipt_of(self.control, attempt))
        else:
            # Reconcile the exited engine without running publication/cleanup.
            self.engine.stopped = True
            self.worker_of(self.ops, phase).refresh_runtime(dict(episodes.live_of(self.job, 'job-a/' + phase), job_id='job-a', stage_id='job-a/' + phase, kind=phase))
        runtime = attempts.attempt_runtime_of(self.control, attempt)
        self.assertEqual(runtime['execution_runtime'], 'quiescent')
        token = next(one['token'] for one in attempts.runtime_recovery_inventory(self.control) if one['attempt_id'] == attempt)
        self.assertFalse(token['expired'])
        self.assertFalse(token['returned'])
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        self.ops.close()
        return attempt

    def settle_exact(self, attempt, phase='review', operation='settle-field'):
        from tools import stack_command
        from contextlib import redirect_stdout
        output = io.StringIO()
        with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(output):
            self.assertEqual(stack_command.main(['run', 'settle-attempt', self.JOB_ID, '--instance', self.places['instance'],
                '--phase', phase, '--attempt', attempt, '--request-id', operation]), 0)
        return json.loads(output.getvalue())

    def test_implementation_retry_on_a_dirty_private_line(self):
        """Owner ruling 2026-12-07: stop mid-write, settle the stale record,
        retry with the partial edits preserved and the interruption recorded.
        """
        import subprocess
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts
        real_engine = type(self.engine).__call__
        def filtered(engine, argv, **kwargs):
            # The fixture runs no custody-helper containers. Honor Docker's
            # name filter instead of returning the execution as a helper.
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return real_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), '__call__', filtered))
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        attempt = self.only_attempt(self.ops, 'implementation')
        workspace = Path(self.mounted(self.ops, 'implementation', attempt)['workspace'])
        # MID-WRITE: tracked and untracked partial edits, no provider answer,
        # no commit -- the private line is dirty.
        (workspace / 'harness.py').write_text("print('partial mid-write edit')\n")
        (workspace / 'NOTES.tmp').write_text('untracked partial state\n')
        self.ops.close()
        # The owner stopped the container while the manager was down: nothing
        # refreshed the record. settle-attempt checks the exact container and
        # reconciles the stale running record itself.
        self.engine.stopped = True
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['execution_runtime'],
                         'running')
        receipt = self.settle_exact(attempt, phase='implementation', operation='settle-dirty')
        self.assertEqual(receipt['attempt_id'], attempt)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')
        self.assertEqual(self.settle_exact(attempt, phase='implementation', operation='settle-dirty'),
                         receipt)
        # The deliberate retry needs no clean tree: the partial edits are the
        # recoverable work, retained as the line's own interruption commit.
        selected = self.select('implementation', 'dirty-retry', 'Complete the interrupted work.')
        self.assertNotEqual(selected['attempt_id'], attempt)
        self.assertEqual(self.select('implementation', 'dirty-retry', 'Complete the interrupted work.'),
                         selected)
        self.assertEqual((workspace / 'harness.py').read_text(), "print('partial mid-write edit')\n")
        self.assertEqual((workspace / 'NOTES.tmp').read_text(), 'untracked partial state\n')
        logged = subprocess.run(['git', '-C', str(workspace), 'log', '-1', '--format=%an%n%s%n%b'],
                                capture_output=True, text=True, check=True).stdout
        # 06R (FILE-6): the settlement that saw the runtime gone made the
        # partial edits Baton's commit; owner Start retains that commit.
        # 06O rule C: authored by the vendor model from Baton's records.
        self.assertIn('Files of a stopped turn retained by settlement', logged)
        from baton_v12 import checkpoint_profiles
        from baton_v12.worker_manager import model_attribution
        recorded = model_attribution.recorded_turn_attribution(self.control, attempt)
        self.assertEqual(logged.splitlines()[0], checkpoint_profiles.turn_author(recorded)[0])
        self.assertIn('Baton-Job: ' + str(recorded['job']), logged)
        self.assertIn('Model-Vendor: ', logged)
        # The successor really runs on the retained line and completes.
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
            self.mounted(self.ops, 'implementation', selected['attempt_id']),
            edits={'harness.py': "print('completed after interruption')\n"}), 0)
        self.drive(self.job, self.ops, 'implementation', 'completed')

    def test_01L_S6c_old_wire_settlement_and_start_replay_through_run_verbs(self):
        """01L S6c: receipts written by the old `manager settle-attempt` and
        `manager start-phase` operands (their owning parsers, unchanged) replay
        through `run settle-attempt R` / `run start-phase R` to the same
        answers; a Job ID in the R slot refuses naming the Job's current Run."""
        from contextlib import redirect_stderr, redirect_stdout
        from tools import command_errors, stack_command
        real_engine = type(self.engine).__call__
        def filtered(engine, argv, **kwargs):
            # As test_implementation_retry_on_a_dirty_private_line: no custody-helper containers.
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return real_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), '__call__', filtered))
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        attempt = self.only_attempt(self.ops, 'implementation')
        self.ops.close()
        self.engine.stopped = True

        def old(*argv):
            out = io.StringIO()
            self.assertEqual(job_manager.main(list(argv), clock=lambda: fixtures.NOW, stream=out), 0)
            return json.loads(out.getvalue())

        def new(*argv):
            out = io.StringIO()
            with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(out):
                self.assertEqual(stack_command.main(list(argv)), 0)
            return json.loads(out.getvalue())
        instance = self.places['instance']
        settled = old('settle-attempt', '--instance', instance, '--job', self.JOB_ID, '--phase', 'implementation',
                      '--attempt', attempt, '--request-id', 'compat-settle')
        self.assertEqual(new('run', 'settle-attempt', self.JOB_ID, '--instance', instance, '--phase', 'implementation',
                             '--attempt', attempt, '--request-id', 'compat-settle'), settled)
        started = old('start-phase', '--instance', instance, '--job', self.JOB_ID, '--phase', 'implementation',
                      '--request-id', 'compat-start', '--body', 'Continue.')
        self.assertEqual(new('run', 'start-phase', self.JOB_ID, '--instance', instance, '--phase', 'implementation',
                             '--request-id', 'compat-start', '--body', 'Continue.'), started)
        from baton_v12.authority import Authority
        with Authority.open_readonly(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            display = authority.work_display_id(self.work) or self.work
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(stack_command.cli(['run', 'start-phase', display, '--instance', instance, '--phase', 'implementation',
                                                '--request-id', 'compat-start', '--body', 'Continue.']), 2)
        self.assertIn(display + ' is a Job ID, and this action takes a Run identity; its current Run is ' + self.JOB_ID, err.getvalue())
        with self.assertRaisesRegex(command_errors.CommandRefusal, 'is now `run start-phase R`; use `baton-v12-stack run start-phase '
                                    + self.JOB_ID + ' --instance='):
            stack_command.main(['manager', 'start-phase', '--instance', instance, '--job', self.JOB_ID, '--phase', 'implementation',
                                '--request-id', 'compat-start', '--body', 'Continue.'])

    def test_upgrade_after_owner_settlement_and_replay_on_new_runtime(self):
        from copy import deepcopy
        from baton_v12.job_manager import owner_settlement
        from tools import job_status, runtime_upgrade
        from tests.tools.test_runtime_upgrade import said

        attempt = self.stopped_field()
        selector = self.places['instance']
        distro = Path(self.root) / 'new-runtime'
        distro.mkdir()
        (distro / 'baton-v12-stack').write_text('successor fixture runtime')
        def upgrade():
            return runtime_upgrade.upgrade(selector, str(distro), stream=io.StringIO(), identity_of=said)
        # Work 037: the published document alone still holds the stopped
        # answering review; the upgrade's own check admits it only with the
        # Worker Manager's inertness proof for that exact attempt.
        from baton_v12.worker_manager import attempts
        held = job_status.read(instance.settings(instance.read(selector)))
        self.assertIn('review is answering', '; '.join(runtime_upgrade.unresolved(held)))
        answering = next(stage for job in held['jobs'] for stage in job['stages'] if stage['state'] == 'answering')
        self.assertEqual(runtime_upgrade.unresolved(held, inert=lambda one: attempts.execution_inert(self.control, one['attempt_id'])), [])
        self.assertTrue(attempts.execution_inert(self.control, answering['attempt_id']))
        receipt = self.settle_exact(attempt)
        def review():
            status = job_status.read(instance.settings(instance.read(selector)))
            return next(stage for job in status['jobs'] for stage in job['stages'] if stage['stage_id'] == receipt['stage_id'])
        stage = review()
        self.assertEqual(stage['settlement']['operation_id'], receipt['operation_id'])
        self.assertTrue(runtime_upgrade._execution_ended(stage))
        for path, value in (
                (('settlement',), None), (('settlement', 'attempt_id'), 'other'),
                (('settlement', 'episode'), 99), (('settlement', 'generation'), 99),
                (('settlement', 'worker_id'), 'other'), (('runtime', 'execution_runtime'), 'running'),
                (('attempt_diagnostics', 'token', 'returned', 'value'), False),
                (('attempt_diagnostics', 'token', 'returned', 'known'), False),
                (('allocation', 'allocation_state'), 'reserved')):
            with self.subTest(path=path):
                changed = deepcopy(stage)
                row = changed
                for key in path[:-1]:
                    row = row[key]
                row[path[-1]] = value
                self.assertFalse(runtime_upgrade._execution_ended(changed))
        self.assertEqual(upgrade(), 0)
        self.assertNotEqual(instance.read(selector)['runtime']['digest'], receipt['binding']['runtime_digest'])
        self.assertEqual(self.settle_exact(attempt), receipt)
        self.assertEqual(review()['state'], 'answering')
        self.assertEqual(review()['review_verdict'], stage['review_verdict'])
        for operand in ('phase', 'attempt_id'):
            with self.subTest(operand=operand), self.assertRaises(ContractRefusal) as clash:
                owner_settlement.replay(self.job, dict(receipt['operands'], **{operand: 'other'}), receipt['actor'], receipt['binding'])
            self.assertEqual(clash.exception.code, 'operation-collision')
        with self.assertRaises(ContractRefusal) as clash:
            owner_settlement.replay(self.job, receipt['operands'], dict(receipt['actor'], participant='other'), receipt['binding'])
        self.assertEqual(clash.exception.code, 'operation-collision')
        for binding in ('deployment_digest', 'authority_uuid', 'control_store', 'job_store', 'instance'):
            with self.subTest(binding=binding), self.assertRaises(ContractRefusal) as clash:
                owner_settlement.replay(self.job, receipt['operands'], receipt['actor'], dict(receipt['binding'], **{binding: 'different'}))
            self.assertEqual(clash.exception.code, 'operation-collision')

    def test_standalone_settlement_missing_report_before_expiry_and_replay(self):
        from baton_v12.job_manager import scheduler, submission
        from baton_v12.worker_manager import attempts, frozen_output_of, intake, tokens
        attempt = self.stopped_field()
        frozen = frozen_output_of(self.control, attempt)
        receipt = intake.intake_receipt_of(self.control, attempt)
        from baton_v12.job_manager import review_verdicts
        generation = attempts.assignment_of(self.control, attempt)['generation']
        self.assertIsNone(review_verdicts.matching(self.control, attempt_id=attempt, generation=generation))
        prior = episodes.episodes_of(self.job, 'job-a/implementation')
        current = episodes.episodes_of(self.job, 'job-a/review')
        jobs = submission.job_rows(self.job)
        files = {}
        for artifact in receipt['artifacts']:
            from urllib.parse import unquote, urlparse
            locator = Path(unquote(urlparse(artifact['custody_locator']).path))
            self.assertTrue(locator.exists(), locator)
            for path in ([locator] if locator.is_file() else locator.rglob('*')):
                if path.is_file():
                    files[str(path)] = path.read_bytes()
        self.assertTrue(files)
        starts, prompts = list(self.engine.starts), list(self.prompts)
        result = self.settle_exact(attempt)
        self.assertEqual(result['actor']['participant'], native.OWNER)
        self.assertEqual(result['attempt_id'], attempt)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')
        self.assertTrue(tokens.token_of(self.control, result['cleanup']['token']['domain'], result['cleanup']['token']['generation'])['returned'])
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['cleanup'], 'retained')
        self.assertEqual(frozen_output_of(self.control, attempt), frozen)
        self.assertEqual(intake.intake_receipt_of(self.control, attempt), receipt)
        self.assertIsNone(review_verdicts.matching(self.control, attempt_id=attempt, generation=generation))
        self.assertIsNotNone(intake.removal_terminal_of(self.control, attempt_id=attempt))
        self.assertEqual(episodes.episodes_of(self.job, 'job-a/implementation'), prior)
        self.assertEqual(episodes.episodes_of(self.job, 'job-a/review'), current)
        self.assertEqual(submission.job_rows(self.job), jobs)
        effects = list(self.engine.vectors)
        self.assertEqual(self.settle_exact(attempt), result)  # lost reply, new store handles
        self.assertEqual(self.engine.vectors, effects)
        self.assertEqual(self.engine.starts, starts)
        self.assertEqual(self.prompts, prompts)
        self.assertEqual({path: Path(path).read_bytes() for path in files}, files)
        with self.assertRaises(ContractRefusal):
            self.settle_exact(attempt, phase='implementation')
        # Another eligible Job obtains this reviewer, with its own Work and
        # attempt. The stopped Job gets no new episode or invocation.
        other = fixtures.job('job-b', stages=[dict(self.submission['jobs'][0]['stages'][1], work_id=fixtures.WORK_C, depends_on=[])])
        submit(self.job, fixtures.submission('settlement-capacity', jobs=[other]))
        stage = submission.stages_of(self.job, 'job-b')[0]
        episode = episodes.live_of(self.job, stage['stage_id'])
        reserved = scheduler.reserve(self.job, episodes.attempting(stage, episode))
        self.assertEqual(reserved['worker_id'], result['allocation']['worker_id'])
        self.assertEqual(self.settle_exact(attempt), result)
        self.assertEqual(scheduler.allocation_of(self.job, episode['attempt_id']), reserved)



    def next_job_review(self):
        from baton_v12.contracts import job_input_identity
        from baton_v12.job_manager import creation, sweep
        from baton_v12.worker_manager import attempts

        work = creation.generated_work_id(self.config['authority_uuid'], 'job-b')
        with Authority.open(self.authority_path) as authority:
            authority.create_work(work, fixtures.ROUTE, contract='v12-assignment-1', operation_id='create-second-work')

        config = self.composed_document(line_declared_base=self.base)
        config['schema'] = stage_execution.MULTI_CONFIG_SCHEMA
        config['job_bindings'] = [
            dict(job_id=job_id, job_work_id=work_id, review_work_id=work_id, line_declared_base=self.base,
                 canonical_target_id='target-' + job_id, source_worker_id='implementation-worker')
            for job_id, work_id in [('job-a', self.work), ('job-b', work)]]
        for row in config['workers']:
            worker = row['deployment']
            worker['input_manifest'] = stage_execution._manifest_for_work(worker['input_manifest'], work)
        manifest = stage_execution._manifest_for_work(self.manifest, work)
        job = fixtures.job('job-b', input_digest=job_input_identity(manifest), policy_digest=fixtures.POLICY_DIGEST,
            stages=[fixtures.stage('implementation', work),
                    fixtures.stage('review', work, depends_on=[{'job_id': 'job-b', 'kind': 'implementation'}])])
        job['control'] = self.submission['jobs'][0]['control']
        job['execution_limits'] = self.submission['jobs'][0]['execution_limits']
        submission = dict(fixtures.submission('second-submission', jobs=[job]), schema=self.submission['schema'])
        submit(self.job, submission)
        with mock.patch.object(self, 'JOB_ID', 'job-b'), mock.patch.object(self, 'work', work), mock.patch.object(self, 'submission', submission):
            self.template_job(self.job)
        ops = stage_execution.operations_from(config, self.job, self.control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(ops.close)
        self._composed = ops
        def running(kind):
            attempt = episodes.live_of(self.job, 'job-b/' + kind)['attempt_id']
            for _ in range(14):
                sweep(self.job, ops, now=fixtures.NOW)
                runtime = attempts.attempt_runtime_of(self.control, attempt)
                if runtime and runtime['execution_runtime'] == 'running':
                    # Allow the manager to publish the command to the worker.
                    sweep(self.job, ops, now=fixtures.NOW)
                    return attempt
            self.fail(f'Job B {kind} did not start')
        implementation = running('implementation')
        self.assertEqual(self.turn(self.control, 'implementation', implementation, self.mounted(ops, 'implementation', implementation),
                                   edits={'harness.py': "print('B candidate')\n"}), 0)
        running('review')
        return work

    def test_settlement_admits_second_job_on_same_reviewer(self):
        attempt = self.stopped_field()
        receipt = self.settle_exact(attempt)
        second_work = self.next_job_review()
        with Authority.open(self.authority_path) as authority:
            self.assertIsNone(authority.assignment_of(self.work))
            second = authority.assignment_of(second_work)
            self.assertEqual(second['participant'], native.REVIEWER)
            self.assertEqual(self.settle_exact(attempt), receipt)
            self.assertEqual(authority.assignment_of(second_work), second)

    def test_new_settlement_recovers_claim_left_by_older_receipt(self):
        attempt = self.stopped_field()
        # Simulate the historical version before either exact-ending gate.
        from baton_v12.job_manager import scheduler
        with mock.patch.object(stage_execution.StageExecution, 'release_settled_assignment', return_value=None), mock.patch.object(scheduler, 'hold_settlement', return_value=None), mock.patch.object(scheduler, 'confirm_settlement', return_value=None):
            original = self.settle_exact(attempt)
        with Authority.open(self.authority_path) as authority:
            self.assertIsNotNone(authority.assignment_of(self.work))
            repaired = self.settle_exact(attempt, operation='reconcile-old-settlement')
            self.assertIsNone(authority.assignment_of(self.work))
        second_work = self.next_job_review()
        with Authority.open(self.authority_path) as authority:
            second = authority.assignment_of(second_work)
            self.assertEqual(second['participant'], native.REVIEWER)
            self.assertEqual(self.settle_exact(attempt), original)
            self.assertEqual(self.settle_exact(attempt, operation='reconcile-old-settlement'), repaired)
            self.assertEqual(authority.assignment_of(second_work), second)

    def test_settlement_interrupted_after_authority_release_resumes(self):
        from baton_v12.job_manager import scheduler
        attempt = self.stopped_field()
        with mock.patch.object(scheduler, 'release_settled', side_effect=RuntimeError('simulated interruption')):
            with self.assertRaisesRegex(RuntimeError, 'simulated interruption'):
                self.settle_exact(attempt)
        with Authority.open(self.authority_path) as authority:
            self.assertIsNone(authority.assignment_of(self.work))
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        receipt = self.settle_exact(attempt)
        self.assertEqual(receipt['allocation']['allocation_state'], 'released')
        self.assertEqual(self.settle_exact(attempt), receipt)

    def test_trust_classification_settles_through_real_owners_without_permission_changes(self):
        from types import SimpleNamespace
        from baton_v12.worker_manager import oci, writer_trust
        from baton_v12.job_manager import scheduler
        attempt = self.stopped_field()
        socket = Path(self.root, 'simulated-engine-socket'); socket.touch()
        config = dict(endpoints=[dict(socket=str(socket), engine_id='simulation')], managed_roots={'fixture': [self.root]})
        metadata = SimpleNamespace(observe=lambda _: dict(configuration='simulation', sockets=[]), path=lambda _: None)
        runtime = 'b' * 64
        original_engine = type(self.engine).__call__
        def projected(engine, argv, **kwargs):
            if argv[1] == 'context':
                return engine.answer(stdout=json.dumps('unix://' + str(socket)))
            if argv[1] == '--host':
                if 'info' in argv:
                    value = [] if argv[-1] == '{{json .SecurityOptions}}' else 'simulation' if argv[-1] == '{{json .ID}}' else '/root/engine'
                elif 'ps' in argv:
                    return engine.answer(stdout=runtime + '\n')
                elif argv[-1] == '{{json .Config.Labels}}':
                    value = {}
                else:
                    value = [dict(Type='bind', Source='/root/denied/storage', RW=True)]
                return engine.answer(stdout=json.dumps(value))
            return original_engine(engine, argv, **kwargs)
        real_regions = writer_trust.prospective_regions
        def regions(path):
            if path == '/root/denied/storage':
                writer_trust.unknown()
            return real_regions(path)
        def proof(adapter, root):
            adapter.writer_instance = 'fixture'
            return writer_trust.Proof(adapter, config, metadata).observe([root])
        classification = dict(kind='administrator-controlled', depth=2, owner=0, ancestry='simulated', topology='simulated')
        with mock.patch.object(type(self.engine), '__call__', projected), mock.patch.object(oci.OciAdapter, 'prove_no_writable_mount', proof), mock.patch.object(writer_trust, 'prospective_regions', side_effect=regions):
            with mock.patch.object(writer_trust, 'inaccessible', side_effect=ContractRefusal('refused', 'precondition', 'metadata unavailable')):
                with self.assertRaises(ContractRefusal):
                    self.settle_exact(attempt)
            self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
            with mock.patch.object(writer_trust, 'inaccessible', return_value=classification):
                receipt = self.settle_exact(attempt)
            self.assertEqual(receipt['cleanup']['writer_proof']['outcome'], 'absent')
            self.assertEqual(receipt['cleanup']['writer_proof']['classifications'][0]['container'], runtime)
            self.assertEqual(self.settle_exact(attempt), receipt)
        self.assertEqual(receipt['allocation']['allocation_state'], 'released')
        self.next_job_review()

    def test_historical_ending_by_another_operation_preserves_newer_claim(self):
        from baton_v12.job_manager import scheduler
        attempt = self.stopped_field()
        with Authority.open(self.authority_path) as authority:
            old = authority.assignment_of(self.work)
            session = authority.session(old['participant'])
            session.end(dict(expect=old, operation_id='independent-legitimate-ending'))
            session.claim(dict(work_id=self.work, operation_id='newer-claim'))
            newer = authority.assignment_of(self.work)
            self.assertGreater(newer['generation'], old['generation'])
            receipt = self.settle_exact(attempt)
            self.assertEqual(authority.assignment_of(self.work), newer)
            self.assertEqual(receipt['allocation']['allocation_state'], 'released')
            self.assertEqual(self.settle_exact(attempt), receipt)
            self.settle_exact(attempt, operation='fresh-settlement-request')
            self.assertEqual(authority.assignment_of(self.work), newer)

    def test_missing_historical_ending_holds_capacity_after_token_return(self):
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts
        attempt = self.stopped_field()
        with Authority.open(self.authority_path) as authority:
            old = authority.assignment_of(self.work)
            authority.session(old['participant']).end(dict(expect=old, operation_id='external-ending'))
        with mock.patch.object(Authority, 'assignment_events', return_value=[]):
            with self.assertRaisesRegex(ContractRefusal, 'attributable'):
                self.settle_exact(attempt)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        token = next(row['token'] for row in attempts.runtime_recovery_inventory(self.control) if row['attempt_id'] == attempt)
        self.assertTrue(token['returned'])
        # An ordinary scheduler restart cannot bypass the settlement intent.
        scheduler.reconcile_allocations(self.job, {'job-a/review': dict(attempt={}, observed=dict(runtime=dict(cleanup='retained')))})
        with self.assertRaisesRegex(ContractRefusal, 'authority ending'):
            scheduler.release(self.job, attempt, 'cleanup-retained')
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        receipt = self.settle_exact(attempt)
        self.assertEqual(receipt['allocation']['allocation_state'], 'released')

    def test_standalone_implementation_settlement(self):
        from baton_v12.job_manager import scheduler
        attempt = self.stopped_field('implementation')
        before = episodes.episodes_of(self.job, 'job-a/implementation')
        result = self.settle_exact(attempt, phase='implementation')
        self.assertEqual(result['attempt_id'], attempt)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')
        self.assertEqual(episodes.episodes_of(self.job, 'job-a/implementation'), before)
        self.assertEqual(self.settle_exact(attempt, phase='implementation'), result)

    def test_D45_a_foreign_plain_volume_under_a_closed_engine_root_does_not_block_settlement(self):
        """D45 (Drift Job 003 cancel), owner ruling 2026-12-20 "we
        trust Docker". SIMULATED engine inventory (fake engine): a foreign
        container keeps a plain local volume under an engine root this operator
        cannot traverse (root:710 /srv/docker-data). `run settle-attempt`
        refuses a mismatched mountpoint and an option volume there, then
        settles over the plain volume. Real settlement owners otherwise."""
        from baton_v12.job_manager import scheduler
        from tests.tools.test_stage_execution import InventoryEngine
        attempt = self.stopped_field('implementation')
        engine_root = Path(self.root, 'engine-root')
        data = engine_root / 'volumes' / 'drift-cache' / '_data'
        data.mkdir(parents=True)
        self.addCleanup(engine_root.chmod, 0o700)
        current = type(self.engine).__call__
        def settle(**inspected):
            foreign = {'f' * 64: [dict(Type='volume', Name='drift-cache', Source=str(data), RW=True, _volume=dict(dict(Driver='local', Options=None), **inspected))]}
            fake = InventoryEngine(lambda argv, **kwargs: current(self.engine, argv, **kwargs), foreign, engine_root=str(engine_root))
            with mock.patch.object(type(self.engine), '__call__', lambda engine, argv, **kwargs: fake(argv, **kwargs)):
                return self.settle_exact(attempt, phase='implementation', operation='settle-d45')
        engine_root.chmod(0o000)
        with self.assertRaises(PermissionError):
            os.path.realpath(data, strict=True)
        for label, inspected, words in [
                ('a mismatched mountpoint', dict(Mountpoint=str(Path(self.root, 'elsewhere', '_data'))), 'is not ' + repr(str(data)) + ' under the engine root'),
                ('an option volume', dict(Options={'type': 'none', 'o': 'bind', 'device': str(data)}), 'PermissionError')]:
            with self.subTest(label):
                with self.assertRaises(ContractRefusal) as refused:
                    settle(**inspected)
                self.assertIn('container ' + 'f' * 64 + ' volume mount', str(refused.exception))
                self.assertIn(words, str(refused.exception))
                self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        receipt = settle()
        self.assertEqual(receipt['attempt_id'], attempt)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')

    def stopped_settled_cancelled(self, *, observe=None):
        """Work 03U, the live shape of Run 97bc311e: a STARTED implementation
        stops (fixture engine exit), the owner settles it (`settle-attempt`,
        workspace retained), then cancels. Real owners; the provider and engine
        are the fixture's deterministic simulations."""
        from baton_v12.job_manager import cancellation
        attempt = self.stopped_field('implementation')
        self.settle_exact(attempt, phase='implementation')
        self.reconnect()
        cancellation.request(self.job, job_id=self.JOB_ID, reason='Owner cancels the stopped Run')
        with (observe if observe is not None else contextlib.nullcontext()):
            for _ in range(4):
                manager_sweep(self.job, self.ops, now=fixtures.NOW)
        return attempt

    def custody_holds(self):
        # This fixture's Authority never records a Run selection for job-a, so
        # its standing `selection moved or Job satisfied` hold is excluded; every
        # other hold of the whole barrier is asserted.
        return [hold for hold in self.barrier_holds() if hold['kind'] != 'selection moved or Job satisfied']

    def test_03U_stopped_settled_cancelled_run_releases_its_writer(self):
        from baton_v12.worker_manager import review_cycles
        attempt = self.stopped_settled_cancelled()
        self.assertEqual(self.custody_holds(), [])
        writer = self.control._connection.execute("SELECT state, revocation_reason FROM line_writers WHERE runtime_attempt_id=?", (attempt,)).fetchone()
        self.assertEqual((writer['state'], writer['revocation_reason']), ('revoked', 'released'))
        # Exact replay changes nothing.
        self.assertEqual(review_cycles.retire_ceased_writer(self.control, attempt_id=attempt)['attempt_id'], attempt)

    def live_axis_keeps_writer(self, axis):
        """Negative, REAL retirement and tick: only the runtime inventory read
        is simulated to report the stopped attempt's runtime as `axis`."""
        from baton_v12.worker_manager import attempts, review_cycles
        from baton_v12.job_manager import cancellation
        real = attempts.runtime_recovery_inventory
        attempt = self.stopped_field('implementation')
        self.settle_exact(attempt, phase='implementation')
        self.reconnect()
        def read(store):
            return [dict(one, runtime=dict(one['runtime'], execution_runtime=axis)) if one['attempt_id'] == attempt else one
                    for one in real(store)]
        with mock.patch.object(attempts, 'runtime_recovery_inventory', side_effect=read):
            cancellation.request(self.job, job_id=self.JOB_ID, reason='Owner cancels')
            for _ in range(3):
                manager_sweep(self.job, self.ops, now=fixtures.NOW)
            with self.assertRaises(ContractRefusal):
                review_cycles.retire_ceased_writer(self.control, attempt_id=attempt)
        self.assertEqual(self.control._connection.execute("SELECT state FROM line_writers WHERE runtime_attempt_id=?", (attempt,)).fetchone()['state'], 'active')
        self.assertIn('custody resource requires release', [hold['kind'] for hold in self.custody_holds()])

    def test_03U_an_uncertain_runtime_keeps_its_writer(self):
        self.live_axis_keeps_writer('uncertain')

    def test_03U_a_running_runtime_keeps_its_writer(self):
        self.live_axis_keeps_writer('running')

    def cancel_from_recovery_refusal(self, message):
        """Execute the diagnostic's actual command, without inventing operands.

        01L S6a: the commands are the INSTALLED spellings, and each is exactly
        what the rename table derives from the old spelling with the same
        operands -- so a later rename that this text misses fails here.
        """
        import shlex
        from tools import cli_renames, stack_command
        from baton_v12.job_manager import cancellation, sweep, owner_phase_start
        stack = cli_renames.COMMAND + ' '
        commands = [part for part in message.split('`') if part.startswith(stack)]
        self.assertFalse([part for part in message.split('`') if part.startswith('manager ')], message)
        cancel = next(command for command in commands if command.startswith(stack + 'job cancel '))
        argv = shlex.split(cancel)[1:]
        self.assertEqual(argv[2], self.work)
        # The exact Run, never J's current Run (a replacement may be current).
        self.assertEqual(argv[argv.index('--run') + 1], self.JOB_ID)
        self.assertEqual(argv[argv.index('--instance') + 1], self.places['instance'])
        self.assertNotIn('<', cancel)
        reason = argv[argv.index('--reason') + 1]
        old = ['manager', 'cancel-job', '--instance', self.places['instance'], '--job', self.JOB_ID, '--reason', reason]
        self.assertEqual(cancel, cli_renames.spelled(cli_renames.match(old, lookup=lambda rest, run: self.work)[1]))
        # This fixture's Run identity ('job-a') predates the Run-UUID rule;
        # only that shape check admits it -- membership in this Job's Runs and
        # in the Run store is still checked by `--run`.
        from tools import item_selector
        shaped = item_selector.looks_like_run
        fixture_run = mock.patch.object(item_selector, 'looks_like_run', lambda value: value == self.JOB_ID or shaped(value))
        with fixture_run, mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(stack_command.main(argv), 0)
        self.reconnect()
        for _ in range(4):
            sweep(self.job, self.ops, now=fixtures.NOW)
        report = cancellation.report(self.job, self.JOB_ID, now=fixtures.NOW,
            observed_of=lambda entry: cancellation.observed_from(self.control, entry['attempt']['attempt_id']))
        self.assertEqual(report['shutdown'], 'complete')
        self.assertEqual(owner_phase_start.pending(self.job, self.JOB_ID), [])
        status = next(command for command in commands if command.startswith(stack + 'job cancel-status '))
        old = ['manager', 'cancel-status', '--instance', self.places['instance'], '--job', self.JOB_ID]
        self.assertEqual(status, cli_renames.spelled(cli_renames.match(old, lookup=lambda rest, run: self.work)[1]))
        self.assertIn(' --run ' + self.JOB_ID + ' ', status)
        output = io.StringIO()
        with fixture_run, mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), contextlib.redirect_stdout(output):
            self.assertEqual(stack_command.main(shlex.split(status)[1:]), 0)
        self.assertEqual(json.loads(output.getvalue())['cancellation']['shutdown'], 'complete')
        replace = next(command for command in commands if ' replace-run ' in command)
        replacement = shlex.split(replace)
        # The table's own translation of the old spelling (01L S6c).
        old = ['manager', 'replace-run', '--instance', replacement[replacement.index('--instance') + 1], '--job', self.work,
               *replacement[replacement.index('--expect-run'):]]
        self.assertEqual(replace, cli_renames.spelling(old))
        self.assertEqual(replacement[1:4], ['job', 'replace-run', self.work])
        self.assertEqual(replacement[replacement.index('--expect-run') + 1], self.JOB_ID)
        self.assertNotIn('<', ' '.join(replacement))

    def test_03U_recovered_input_refusal_names_cancel_then_replace(self):
        from baton_v12.worker_manager import implementation_recovery, review_cycles
        _, _, line = self.failed_after_checkpoint()
        selected = self.select(operation='bound-successor')
        bound = implementation_recovery.current(self.control, line)
        self.assertEqual(bound['attempt_id'], selected['attempt_id'])
        # Exercise the exact stale-binding boundary against the real custody
        # journal. It must neither hand the bytes to another writer nor clear it.
        self.assertEqual(implementation_recovery.writer_input(self.control, line, selected['attempt_id']), bound)
        with self.assertRaises(ContractRefusal) as stale:
            implementation_recovery.writer_input(self.control, line, 'another-attempt')
        self.assertIn('belongs to another successor', stale.exception.message)
        self.assertIn(selected['attempt_id'], stale.exception.message)
        self.assertIn('Run ' + self.JOB_ID, stale.exception.message)
        # 01L S6a: the Run is named by `--expect-run`; `job cancel` takes its Job.
        self.assertIn('--expect-run ' + self.JOB_ID, stale.exception.message)
        self.assertIn('baton-v12-stack job cancel ' + self.work, stale.exception.message)
        self.assertEqual(implementation_recovery.current(self.control, line), bound)
        # The installed boundary knows the selector and prints a fully runnable
        # command. Its cancellation resolves this state through the real owners.
        with self.assertRaises(ContractRefusal) as refused:
            self.select(operation='competing-successor')
        self.assertIn(selected['attempt_id'], refused.exception.message)
        self.assertIn(self.places['instance'], refused.exception.message)
        # Exercise the preparation composition's selector enrichment as well:
        # inject the already-observed custody refusal at its driver boundary.
        self.reconnect()
        # 084L3: every template worker composes per lane (`StageWorkerComposition`); the implementation lane's.
        composition = self.worker_of(self.ops, 'implementation').stage.for_stage(dict(job_id=self.JOB_ID, kind='implementation'))
        with mock.patch.object(composition.deployment, 'generation_of', return_value=1), \
                mock.patch.object(composition, '_recovered', return_value=None), \
                mock.patch.object(stage_execution.review_driver, 'prepare_implementation', side_effect=stale.exception):
            with self.assertRaises(ContractRefusal) as preparation:
                # 09H: a stage row carries its key (084D1 `_writer_flags` reads its frozen record by it).
                composition._prepare(dict(job_id=self.JOB_ID, kind='implementation', attempt_id='another-attempt'))
        self.ops.close()
        self.assertIn('belongs to another successor', preparation.exception.message)
        self.assertIn(selected['attempt_id'], preparation.exception.message)
        self.cancel_from_recovery_refusal(preparation.exception.message)
        self.assertEqual(implementation_recovery.current(self.control, review_cycles.line_of(self.control, line['line_id'])), bound)

    def test_03C_failed_input_refusal_names_a_command_that_retires_pending_start(self):
        from baton_v12.job_manager import failure_analysis, owner_phase_start
        _, producer, _ = self.failed_after_checkpoint()
        failure = failure_analysis.classified_failure(self.control, producer)
        with mock.patch.object(failure_analysis, 'classified_failure', return_value=dict(failure, generation=failure['generation'] + 1)):
            with self.assertRaises(ContractRefusal) as refused:
                self.select(operation='foreign-generation')
        self.assertIn('another Authority, Work or generation', refused.exception.message)
        self.assertEqual(len(owner_phase_start.pending(self.job, self.JOB_ID)), 1)
        self.cancel_from_recovery_refusal(refused.exception.message)

    def test_standalone_refusals_and_interrupted_token_return(self):
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import intake, tokens
        from tools import owner_settlement
        attempt = self.stopped_field()
        with mock.patch.object(owner_settlement, '_owner_actor', side_effect=ContractRefusal('refused', 'precondition', 'unauthorized caller')):
            with self.assertRaisesRegex(ContractRefusal, 'unauthorized'):
                self.settle_exact(attempt)
        with self.assertRaisesRegex(ContractRefusal, 'does not belong'):
            self.settle_exact('wrong-attempt', operation='wrong')
        self.engine.stopped = False
        with self.assertRaisesRegex(ContractRefusal, 'termination'):
            self.settle_exact(attempt)
        self.engine.stopped = True
        original = type(self.engine).__call__
        for variant in ('uncertain', 'wrong-identity'):
            def bad_inspection(engine, argv, **kwargs):
                if argv[1] == 'inspect':
                    if variant == 'uncertain':
                        return engine.answer(status=1, stderr='engine unavailable')
                    answer = original(engine, argv, **kwargs)
                    body = json.loads(answer['stdout'])
                    body['Id'] = 'foreign-runtime'
                    return engine.answer(stdout=json.dumps(body))
                return original(engine, argv, **kwargs)
            with self.subTest(variant=variant), mock.patch.object(type(self.engine), '__call__', bad_inspection):
                with self.assertRaisesRegex(ContractRefusal, 'termination'):
                    self.settle_exact(attempt)
            self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        with mock.patch.object(intake, '_surviving_writers', return_value=([{'helper_identity': 'survivor'}], None)):
            with self.assertRaisesRegex(ContractRefusal, 'custody writers'):
                self.settle_exact(attempt)
        with mock.patch.object(intake, '_released', side_effect=RuntimeError('cut before token return')):
            with self.assertRaisesRegex(RuntimeError, 'cut before token'):
                self.settle_exact(attempt)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        result = self.settle_exact(attempt)
        self.assertTrue(tokens.token_of(self.control, result['cleanup']['token']['domain'], result['cleanup']['token']['generation'])['returned'])
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')

    def test_standalone_retirement_cut_and_surviving_mount_resume_without_second_remove(self):
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts, tokens, workspaces
        attempt = self.stopped_field()
        runtime = attempts.attempt_runtime_of(self.control, attempt)['runtime_id']
        root = workspaces.settlement_roots(self.control, attempt)['workspace']
        original = type(self.engine).__call__
        foreign = 'f' * 64
        def surviving(engine, argv, **kwargs):
            if argv[1] == 'ps' and argv[-1] == '{{.ID}}':
                return engine.answer(stdout=foreign + '\n')
            if argv[1] == 'inspect' and argv[-1] == foreign:
                return engine.answer(stdout=json.dumps([{'Type': 'bind', 'Source': root, 'RW': True}]))
            return original(engine, argv, **kwargs)
        with mock.patch.object(type(self.engine), '__call__', surviving):
            with self.assertRaisesRegex(ContractRefusal, 'writ|overlap'):
                self.settle_exact(attempt)
        self.assertIn(runtime, self.engine.gone)
        token = next(one['token'] for one in attempts.runtime_recovery_inventory(self.control) if one['attempt_id'] == attempt)
        self.assertFalse(token['returned'])
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        result = self.settle_exact(attempt)  # fresh composed owners after removal and failed proof
        self.assertTrue(tokens.token_of(self.control, token['domain'], token['generation'])['returned'])
        self.assertEqual(len([v for v in self.engine.vectors if v[1] == 'rm' and v[-1] == runtime]), 1)
        self.assertEqual(self.settle_exact(attempt), result)
        old = episodes.live_of(self.job, 'job-a/review')
        selected = self.select('review', 'separate-deliberate-start')
        self.assertNotEqual(selected['attempt_id'], old['attempt_id'])
        self.assertEqual(self.settle_exact(attempt), result)
        self.assertEqual(episodes.live_of(self.job, 'job-a/review')['attempt_id'], selected['attempt_id'])

    def test_standalone_recovery_hold_is_not_released(self):
        from baton_v12.job_manager import scheduler
        attempt = self.stopped_field()
        scheduler.require_recovery(self.job, attempt)
        before = scheduler.allocation_of(self.job, attempt)
        with self.assertRaisesRegex(ContractRefusal, 'recovery-required'):
            self.settle_exact(attempt)
        self.assertEqual(scheduler.allocation_of(self.job, attempt), before)

    def removal(self, attempt, *, remove=True):
        out = io.StringIO()
        code = job_manager.main(['settlement-preview', '--instance', self.places['instance'], '--job', 'job-a',
            '--attempt', attempt], clock=lambda: fixtures.NOW, stream=out)
        if code != 0 or not remove:
            return code, out.getvalue(), None
        previewed = json.loads(out.getvalue())
        out = io.StringIO()
        code = job_manager.main(['settlement-remove', '--instance', self.places['instance'], '--job', 'job-a',
            '--attempt', attempt, '--digest', previewed['digest'], '--reason', 'stopped sealed review'],
            clock=lambda: fixtures.NOW, stream=out)
        return code, out.getvalue(), previewed

    def test_03Y_stopped_sealed_review_in_recovery_is_removed_as_previewed(self):
        """02M (S4): a stopped field review, its output SEALED and cleanup
        pending, quarantined recovery-required. The removal the preview
        offers must succeed: allocation released, sealed output retained."""
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts, frozen_output_of
        attempt = self.stopped_field()
        scheduler.require_recovery(self.job, attempt)
        sealed = frozen_output_of(self.control, attempt)
        code, text, previewed = self.removal(attempt)
        self.assertEqual(code, 0, text)
        self.assertEqual(previewed['plan']['action'], 'remove-stopped-runtime')
        removed = json.loads(text)
        self.assertTrue(removed['removed'], removed)
        runtime = attempts.attempt_runtime_of(self.control, attempt)
        self.assertEqual(runtime['execution_runtime'], 'destroyed')
        self.assertIn(runtime['cleanup'], ('complete', 'retained'))
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')
        self.assertEqual(frozen_output_of(self.control, attempt), sealed)
        # The Run is now replaceable: the ordinary settlement owner releases
        # the exact assignment, cancel, then replace-run sees it ended.
        self.settle_exact(attempt)
        from baton_v12.job_manager import cancellation
        from tools import replace_run
        cancellation.request(self.job, job_id=self.JOB_ID, reason='Owner cancels the recovered review')
        self.reconnect()
        for _ in range(4):
            manager_sweep(self.job, self.ops, now=fixtures.NOW)
        self.ops.close()
        with Authority.open(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            # This fixture records no Run selection (selected_job_id None), so
            # the barrier's selection hold is the only one left; every
            # execution, custody and Authority-assignment hold is gone.
            self.assertIsNone(authority.job_runs(self.work)['selected_job_id'])
            self.assertEqual(replace_run.live_reason(self.job, self.control, authority, work_id=self.work, run=self.JOB_ID),
                             'Run job-a is live: selection moved or Job satisfied (' + self.work + ')')

    def stopped_sealed_review_now(self, execution_runtime):
        """Negative shape: only the runtime-axis read is simulated to report
        the sealed review's runtime as `execution_runtime`."""
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts
        attempt = self.stopped_field()
        scheduler.require_recovery(self.job, attempt)
        real = attempts.attempt_runtime_of
        def read(store, one):
            held = real(store, one)
            return dict(held, execution_runtime=execution_runtime) if one == attempt and held is not None else held
        self.enterContext(mock.patch.object(attempts, 'attempt_runtime_of', side_effect=read))
        return attempt

    def test_03Y_a_running_sealed_review_is_not_removed(self):
        from baton_v12.job_manager import scheduler
        attempt = self.stopped_sealed_review_now('running')
        with self.assertRaisesRegex(ContractRefusal, "recorded 'running'"):
            self.removal(attempt, remove=False)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'recovery-required')

    def test_03Y_an_uncertain_sealed_review_the_engine_cannot_describe_is_not_removed(self):
        from baton_v12.job_manager import scheduler
        attempt = self.stopped_sealed_review_now('uncertain')
        real_engine = type(self.engine).__call__
        def unanswered(engine, argv, **kwargs):
            if argv[1] == 'inspect':
                return engine.answer(status=1, stderr='engine unavailable')
            return real_engine(engine, argv, **kwargs)
        with mock.patch.object(type(self.engine), '__call__', unanswered):
            with self.assertRaisesRegex(ContractRefusal, 'UNCERTAIN'):
                self.removal(attempt, remove=False)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'recovery-required')

    def test_cancel_ended_review_releases_only_after_custody_is_proved(self):
        from baton_v12.job_manager import cancellation, scheduler, sweep, review_verdicts
        from baton_v12.worker_manager import attempts, review_cycles
        attempt = self.ended_answer('review', collect_before_expiry=True)
        generation = attempts.assignment_of(self.control, attempt)['generation']
        starts, turns = list(self.engine.starts), list(self.prompts)
        original_episodes = episodes.episodes_of(self.job, 'job-a/review')
        def shutdown():
            return cancellation.report(self.job, 'job-a', now=fixtures.NOW,
                observed_of=lambda entry: cancellation.observed_from(self.control, entry['attempt']['attempt_id']))['shutdown']
        cancellation.request(self.job, job_id='job-a', reason='retire the held review')
        self.reconnect()
        with mock.patch.object(self.ops, 'settle_ended_attempt', side_effect=ContractRefusal(
                'refused', 'precondition', 'writer inventory unavailable')):
            report = sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertIn('writer inventory unavailable', str(report['spoken']))
        self.assertNotEqual(shutdown(), 'complete')
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        # Losing the process after custody commits still leaves the attachment
        # and the worker reserved until a later sweep finishes retirement.
        with mock.patch.object(review_cycles, 'end_retained_review', side_effect=RuntimeError('interrupt retirement')):
            with self.assertRaisesRegex(RuntimeError, 'interrupt retirement'):
                sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['cleanup'], 'retained')
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        self.ops.close()
        self.reconnect()
        sweep(self.job, self.ops, now=fixtures.NOW)
        released = scheduler.allocation_of(self.job, attempt)
        self.assertEqual(released['allocation_state'], 'released')
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['cleanup'], 'retained')
        self.assertEqual(review_cycles.review_for_attempt(self.control, attempt_id=attempt, generation=generation)['state'], 'ended')
        self.ops.close()
        self.reconnect()
        sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertEqual(scheduler.allocation_of(self.job, attempt), released)
        self.assertEqual(episodes.episodes_of(self.job, 'job-a/review'), original_episodes)
        self.assertEqual(shutdown(), 'complete')
        self.assertIsNone(review_verdicts.matching(self.control, attempt_id=attempt, generation=generation))
        self.assertEqual({name: (self.ended_workspace / name).read_bytes() for name in self.ended_bytes}, self.ended_bytes)
        self.assertEqual((list(self.engine.starts), list(self.prompts)), (starts, turns))

    def test_missing_report_ended_review_can_start_again(self):
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.job_manager import review_verdicts, scheduler
        from baton_v12.worker_manager import attempts
        attempt = self.ended_answer('review')
        generation = attempts.assignment_of(self.control, attempt)['generation']
        self.assertIsNone(review_verdicts.matching(self.control, attempt_id=attempt, generation=generation))
        producer = episodes.live_of(self.job, 'job-a/implementation')
        evidence = Path(self.root, 'review-evidence.txt')
        evidence.write_text('The prior review returned no report. Review the retained candidate.\n')
        refs = [{'path': str(evidence), 'digest': digest_of_bytes(evidence.read_bytes())}]
        body = 'Write the missing independent review report.'
        # Crash after custody commits but before capacity release. The original
        # reservation stays held, and the exact owner request resumes it.
        with mock.patch.object(scheduler, 'release', side_effect=RuntimeError('simulated crash before allocation release')):
            with self.assertRaisesRegex(RuntimeError, 'simulated crash'):
                self.select('review', 'missing-report-retry', body, refs)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'reserved')
        selected = self.select('review', 'missing-report-retry', body, refs)
        self.assertNotEqual(selected['attempt_id'], attempt)
        self.assertEqual({name: (self.ended_workspace / name).read_bytes() for name in self.ended_bytes}, self.ended_bytes)
        released = scheduler.allocation_of(self.job, attempt)
        self.assertEqual(released['allocation_state'], 'released')
        self.assertEqual(self.select('review', 'missing-report-retry', body, refs), selected)
        self.assertEqual(scheduler.allocation_of(self.job, attempt), released)
        self.assertEqual(episodes.live_of(self.job, 'job-a/implementation'), producer)
        self.assertIsNone(review_verdicts.matching(self.control, attempt_id=attempt, generation=generation))
        self.reconnect()
        self.drive(self.job, self.ops, 'review', 'waiting')
        self.finish_review(selected['attempt_id'], 'accepted')
        self.assertTrue(any(body in prompt and 'prior review returned no report' in prompt for prompt in self.prompts))
        self.assertEqual(episodes.live_of(self.job, 'job-a/implementation'), producer)
        self.ops.close()
        second = self.select('review', 'second-review')
        self.assertNotEqual(second['attempt_id'], selected['attempt_id'])
        self.assertEqual((second['job_id'], second['work_id']), (selected['job_id'], selected['work_id']))
        self.assertEqual(self.select('review', 'missing-report-retry', body, refs), selected)

    def test_predecessor_restart_during_reviewer_admission(self):
        from baton_v12.job_manager import scheduler, sweep
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        producer = self.only_attempt(self.ops, 'implementation')
        self.assertEqual(self.turn(self.control, 'implementation', producer,
            self.mounted(self.ops, 'implementation', producer), edits={'harness.py': "print('candidate')\n"}), 0)
        reserve = scheduler.reserve
        intercepted = []
        def racing(store, stage, **kwargs):
            if stage['kind'] == 'review' and not intercepted:
                intercepted.append(stage.copy())
                self.assertIsNone(scheduler.allocation_of(store, stage['attempt_id']))
                selected = self.select('implementation', 'race-predecessor')
                self.assertNotEqual(selected['attempt_id'], producer)
                print('RACE owner restart committed', selected['attempt_id'], 'stale reviewer', stage['attempt_id'], flush=True)
            return reserve(store, stage, **kwargs)
        with mock.patch.object(scheduler, 'reserve', racing):
            for _ in range(12):
                sweep(self.job, self.ops, now=fixtures.NOW)
                if intercepted:
                    break
        self.assertTrue(intercepted)
        old = intercepted[0]
        print('RACE allocation', scheduler.allocation_of(self.job, old['attempt_id']),
              'offer', self.ops.receipt_of(self.ops.canonical_operation('admit', old['offer_id'])), flush=True)
        self.assertIsNone(scheduler.allocation_of(self.job, old['attempt_id']))
        self.assertIsNone(self.ops.receipt_of(self.ops.canonical_operation('admit', old['offer_id'])))

    def test_ended_implementation_can_start_again(self):
        from baton_v12.job_manager import scheduler
        attempt = self.ended_answer('implementation')
        selected = self.select('implementation', 'implementation-retry', 'Complete the retained work.')
        self.assertNotEqual(selected['attempt_id'], attempt)
        self.assertEqual({name: (self.ended_workspace / name).read_bytes() for name in self.ended_bytes}, self.ended_bytes)
        released = scheduler.allocation_of(self.job, attempt)
        self.assertEqual(released['allocation_state'], 'released')
        self.assertEqual(self.select('implementation', 'implementation-retry', 'Complete the retained work.'), selected)
        self.assertEqual(scheduler.allocation_of(self.job, attempt), released)
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
            self.mounted(self.ops, 'implementation', selected['attempt_id']), edits={'harness.py': "print('rerun')\n"}), 0)
        self.drive(self.job, self.ops, 'implementation', 'completed')

    def prelaunch_refused_implementation(self):
        """Work 030: the live shape. The implementation attempt is claimed and
        its writer granted, then preparation is refused before any runtime
        starts (`launch-failed-before-runtime`)."""
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts, review_cycles
        from tools import single_worker
        actual = single_worker.layout_delivery
        def refuse_implementation(given, group):
            if given.get('launch_role') == 'implementation':
                raise ContractRefusal('policy', 'denied', 'fixture credential registry mode refusal')
            return actual(given, group)
        self.reconnect()
        with mock.patch.object(single_worker, 'layout_delivery', side_effect=refuse_implementation):
            self.drive(self.job, self.ops, 'implementation', 'exceptional')
        failed = episodes.live_of(self.job, 'job-a/implementation')['attempt_id']
        self.assertEqual(scheduler.allocation_of(self.job, failed)['release_reason'], 'launch-failed-before-runtime')
        runtime = attempts.attempt_runtime_of(self.control, failed)
        self.assertEqual((runtime['execution_runtime'], runtime['runtime_id']), ('not-started', None))
        self.assertTrue(attempts.provider_home_cessation_of(self.control, failed)['ended_before_start'])
        writer = review_cycles.writer_for_attempt(self.control, attempt_id=failed, generation=runtime['assignment']['generation'])
        self.assertEqual(writer['state'], 'active')
        line = review_cycles.line_of(self.control, writer['line_id'])
        self.assertEqual(line['state'], 'writing')
        self.ops.close()
        return failed, writer, line

    def test_prelaunch_refusal_answer_resumes_from_the_checkpoint(self):
        """Work 030 (a): a writer whose runtime never started is clean."""
        import subprocess
        from baton_v12.worker_manager import review_cycles
        failed, writer, line = self.prelaunch_refused_implementation()
        head = subprocess.run(['git', '-C', line['line_path'], 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout
        try:
            selected = self.select('implementation', 'answer-after-preparation', 'The credential registry is fixed; continue.')
        except ContractRefusal as refused:
            self.fail('the owner answer after a pre-launch refusal was refused: ' + refused.message)
        self.assertNotEqual(selected['attempt_id'], failed)
        self.assertEqual(self.select('implementation', 'answer-after-preparation', 'The credential registry is fixed; continue.'), selected)
        revoked = review_cycles.writer_of(self.control, writer['writer_id'])
        self.assertEqual((revoked['state'], revoked['revocation_reason']), ('revoked', 'never-started'))
        resumed = review_cycles.line_of(self.control, line['line_id'])
        self.assertEqual(resumed['current_checkpoint_id'], line['current_checkpoint_id'])
        self.assertEqual(resumed['state'], 'correction-ready' if line['current_checkpoint_id'] else 'idle')
        # No interruption commit: nothing ran, so the line keeps its head.
        self.assertEqual(subprocess.run(['git', '-C', line['line_path'], 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout, head)
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
            self.mounted(self.ops, 'implementation', selected['attempt_id']), edits={'harness.py': "print('after preparation fix')\n"}), 0)
        self.drive(self.job, self.ops, 'implementation', 'completed')

    def lost_launch_then_retry(self):
        """Work 03P: the live shape of Runs 1b8146b1 and 9641e7c6.

        The FIRST implementation launch fails before its runtime started and
        its call's return is lost, so its dispatch intent stays in flight
        (simulated: `end_effect` is withheld for that launch only). The owner
        answers, a SECOND attempt runs, then the Run is cancelled.

        SIMULATION: the lost return is produced by withholding
        `admission_drain.end_effect` for that one launch call; the live
        thrown-call path is not reproduced. Real owners otherwise."""
        from baton_v12.job_manager import admission_drain, cancellation
        real_end = admission_drain.end_effect
        def lost(store, intent):
            return None if intent.get('action') == 'launch' else real_end(store, intent)
        with mock.patch.object(admission_drain, 'end_effect', side_effect=lost):
            failed, _, _ = self.prelaunch_refused_implementation()
        intent = 'instance.dispatch-intent:launch:' + failed
        self.assertIn(intent, [one['operation_id'] for one in admission_drain.pending_effects(self.job)])
        selected = self.select('implementation', 'answer-after-preparation', 'Fixed; continue.')
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        cancellation.request(self.job, job_id=self.JOB_ID, reason='Owner cancels after the later attempt')
        for _ in range(4):
            manager_sweep(self.job, self.ops, now=fixtures.NOW)
        return failed, selected['attempt_id'], intent

    def barrier_holds(self):
        from baton_v12.job_manager import scheduler
        with Authority.open(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            return scheduler.replacement_barrier(self.job, authority, self.control,
                dict(work_id=self.work, predecessor=self.JOB_ID, job_id=self.JOB_ID))['holds']

    def test_03P_cancel_after_an_earlier_prelaunch_failure_settles_its_launch_intent(self):
        from baton_v12.job_manager import admission_drain
        failed, later, intent = self.lost_launch_then_retry()
        self.assertNotEqual(failed, later)
        self.assertNotIn(intent, [one['operation_id'] for one in admission_drain.pending_effects(self.job)])
        self.assertEqual([hold for hold in self.barrier_holds() if hold['kind'] == 'dispatch intent requires reconciliation'], [])
        # 03Q: everything the never-started attempt held is settled through its
        # owners (offer included); remaining holds belong to the later, started
        # attempt, whose cessation this fixture does not drive.
        from baton_v12.worker_manager import attempts
        suffix = failed[len('attempt-'):]
        self.assertEqual([hold for hold in self.barrier_holds() if suffix in hold['identity']], [])
        self.assertEqual(attempts.attempt_runtime_of(self.control, failed)['cleanup'], 'complete')

    def test_03P_barrier_reads_the_failed_launch_as_over_before_any_tick(self):
        from baton_v12.job_manager import admission_drain
        with mock.patch.object(admission_drain, 'settle_failed_launches', create=True, return_value=dict(ended=[], refused=[])):
            failed, later, intent = self.lost_launch_then_retry()
        self.assertIn(intent, [one['operation_id'] for one in admission_drain.pending_effects(self.job)])
        self.assertNotIn(intent, [hold['identity'] for hold in self.barrier_holds()])

    def test_03P_an_uncertain_or_running_launch_still_blocks(self):
        """Negative: only the proved failed-before-runtime launch is over. An
        in-flight launch of an attempt whose allocation is still reserved, or
        whose runtime record shows an attached runtime, keeps holding."""
        from baton_v12.job_manager import admission_drain, scheduler
        failed, later, intent = self.lost_launch_then_retry()
        held = admission_drain.begin_effect(self.job, dict(attempt_id=later, job_id=self.JOB_ID), 'launch')
        for _ in range(2):
            manager_sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertEqual([hold['identity'] for hold in self.barrier_holds() if hold['kind'] == 'dispatch intent requires reconciliation'],
                         [held['operation_id']])
        released = dict(scheduler.allocation_of(self.job, later), allocation_state='released', release_reason='launch-failed-before-runtime')
        with mock.patch.object(scheduler, 'allocation_of', return_value=released), \
                mock.patch('baton_v12.worker_manager.attempts.attempt_runtime_of',
                           return_value=dict(runtime_id='container-1', execution_runtime='uncertain', cleanup='pending')):
            self.assertFalse(admission_drain.failed_before_runtime(self.job, held, self.control))
            self.assertEqual(admission_drain.settle_failed_launches(self.job, self.control)['ended'], [])
        self.assertIn(held['operation_id'], [one['operation_id'] for one in admission_drain.pending_effects(self.job)])

    def test_03P_a_start_failure_with_an_attached_runtime_keeps_its_intent(self):
        """Review blocker: a launch-failed-before-runtime release whose runtime
        record shows an attached runtime proves nothing. The serving tick and
        the barrier both keep its intent in flight."""
        from baton_v12.job_manager import admission_drain
        from baton_v12.worker_manager import attempts
        real = attempts.attempt_runtime_of
        def attached(control, attempt):
            found = real(control, attempt)
            return None if found is None else dict(found, runtime_id='container-attached', execution_runtime='destroyed')
        with mock.patch.object(admission_drain, 'settle_failed_launches', return_value=dict(ended=[], refused=[])), \
                mock.patch.object(admission_drain, 'settle_prelaunch_custody', return_value=dict(settled=[], refused=[])):
            failed, later, intent = self.lost_launch_then_retry()
        with mock.patch.object(attempts, 'attempt_runtime_of',
                               side_effect=lambda control, attempt: attached(control, attempt) if attempt == failed else real(control, attempt)):
            for _ in range(2):
                manager_sweep(self.job, self.ops, now=fixtures.NOW)
            self.assertIn(intent, [one['operation_id'] for one in admission_drain.pending_effects(self.job)])
            self.assertIn(intent, [hold['identity'] for hold in self.barrier_holds()])
            self.assertIn('offer-' + failed[len('attempt-'):], [hold['identity'] for hold in self.barrier_holds()])
            self.assertEqual(attempts.attempt_runtime_of(self.control, failed)['cleanup'], 'pending')
        self.assertEqual(admission_drain.settle_failed_launches(self.job, None)['ended'], [])
        self.assertIn(intent, [one['operation_id'] for one in admission_drain.pending_effects(self.job)])

    def test_prelaunch_refusal_status_names_cause_and_commands(self):
        """Work 030 (c): status names the recorded cause and the exact commands."""
        from baton_v12.job_manager import status as projected
        from tools import job_observation
        self.prelaunch_refused_implementation()
        self.reconnect()
        document = projected(self.job, self.ops, observed_at=fixtures.NOW)
        job = next(one for one in document['jobs'] if one['job_id'] == self.JOB_ID)
        view = job_observation.job_view(document, job)
        actions = [one for one in job_observation.decision_actions(job, view['phases']) if one['phase'] == 'job-a/implementation']
        self.assertEqual(len(actions), 1, actions)
        self.assertIn('preparation refused before the runtime started (policy/denied): fixture credential registry mode refusal', actions[0]['reason'])
        self.assertEqual(actions[0]['command'], 'run start-phase job-a --instance <instance> --phase implementation'
                         ' --request-id <stable-operation-id> --body <answer>; job cancel 0000000a-W1 --instance <instance> --reason <reason>')
        stage = next(one for one in job['stages'] if one['stage_id'] == 'job-a/implementation')
        self.assertTrue(job_observation._reason(stage, 'exceptional').startswith('failed: preparation refused before the runtime started'))

    def test_started_writer_still_needs_custody(self):
        """Work 030 (a), negative: a writer whose runtime started is not clean.

        Its exited runtime is unsettled, so an answer is refused and the
        writer, its line and the line's head are untouched."""
        import subprocess
        from baton_v12.worker_manager import attempts, review_cycles
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        attempt = self.only_attempt(self.ops, 'implementation')
        workspace = Path(self.mounted(self.ops, 'implementation', attempt)['workspace'])
        (workspace / 'harness.py').write_text("print('partial edit by a started writer')\n")
        self.ops.close()
        self.engine.stopped = True
        runtime = attempts.attempt_runtime_of(self.control, attempt)
        self.assertIsNotNone(runtime['runtime_id'])
        writer = review_cycles.writer_for_attempt(self.control, attempt_id=attempt, generation=runtime['assignment']['generation'])
        head = subprocess.run(['git', '-C', str(workspace), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout
        with self.assertRaises(ContractRefusal):
            self.select('implementation', 'answer-started-writer', 'Continue.')
        self.assertEqual(review_cycles.writer_of(self.control, writer['writer_id'])['state'], 'active')
        self.assertEqual(review_cycles.line_of(self.control, writer['line_id'])['state'], 'writing')
        self.assertEqual(subprocess.run(['git', '-C', str(workspace), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout, head)
        self.assertEqual((workspace / 'harness.py').read_text(), "print('partial edit by a started writer')\n")

    def test_ended_start_writer_uncertainty_and_provider_hold_preserve_reservation(self):
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts, intake
        attempt = self.ended_answer('review')
        before = scheduler.allocation_rows(self.job)
        state = attempts.attempt_runtime_of(self.control, attempt)
        original = type(self.engine).__call__
        def unknown(engine, argv, **kwargs):
            if argv[1] == 'ps' and argv[-1] == '{{.ID}}':
                return engine.answer(status=1, stderr='simulated inventory unavailable')
            return original(engine, argv, **kwargs)
        with mock.patch.object(type(self.engine), '__call__', unknown):
            with self.assertRaisesRegex(ContractRefusal, 'inventory unavailable'):
                self.select('review', 'unsafe-retry')
        self.assertEqual(scheduler.allocation_rows(self.job), before)
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt), state)
        self.assertIsNone(intake.owner_start_cleanup_of(self.control, attempt_id=attempt))
        scheduler.require_recovery(self.job, attempt)
        held = scheduler.allocation_rows(self.job)
        with self.assertRaisesRegex(ContractRefusal, 'recovery-required'):
            self.select('review', 'held-retry')
        self.assertEqual(scheduler.allocation_rows(self.job), held)
        self.assertIsNone(intake.owner_start_cleanup_of(self.control, attempt_id=attempt))

    def test_ended_start_preserves_unrelated_reservation(self):
        from baton_v12.job_manager import scheduler, submission
        attempt = self.ended_answer('review')
        other = fixtures.job('job-b', stages=[dict(self.submission['jobs'][0]['stages'][0], work_id=fixtures.WORK_C)])
        submit(self.job, fixtures.submission('unrelated-reservation', jobs=[other]))
        stage = submission.stages_of(self.job, 'job-b')[0]
        episode = episodes.live_of(self.job, stage['stage_id'])
        reserved = scheduler.reserve(self.job, episodes.attempting(stage, episode))
        selected = self.select('review', 'retry-with-neighbor')
        self.assertNotEqual(selected['attempt_id'], attempt)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')
        self.assertEqual(scheduler.allocation_of(self.job, episode['attempt_id']), reserved)

    def test_unaccounted_authority_claim_refuses_without_launch(self):
        from baton_v12.job_manager import owner_phase_start
        with Authority.open(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            worker = next(one for one in self.composed_document(line_declared_base=self.base)['workers'] if one['role'] == 'implementation')
            authority.session(worker['deployment']['participant']).claim({'work_id': self.work, 'operation_id': 'unaccounted-claim'})
        with self.assertRaisesRegex(ContractRefusal, 'accounted runtime cessation'):
            self.select()
        self.assertEqual(owner_phase_start.pending(self.job, 'job-a'), [])
        self.assertEqual(self.engine.starts, [])

    def test_missing_owner_capability_refuses_without_selection_or_launch(self):
        from baton_v12.job_manager import owner_phase_start
        before = episodes.live_of(self.job, 'job-a/implementation')
        with Authority.open(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            authority.revoke_capability(native.OWNER, 'start-phase', scope=authority.project_work(self.work)['scope'])
        with self.assertRaisesRegex(ContractRefusal, 'start-phase capability'):
            self.select()
        self.assertEqual(episodes.live_of(self.job, 'job-a/implementation'), before)
        self.assertEqual(owner_phase_start.pending(self.job, 'job-a'), [])
        self.assertEqual(owner_phase_start.selections(self.job, 'job-a'), [])
        self.assertEqual(self.engine.starts, [])

    def test_no_message_uses_normal_dispatch_and_replay(self):
        before = episodes.live_of(self.job, 'job-a/implementation')
        selected = self.select()
        self.assertEqual(selected['work_id'], self.work)
        self.assertEqual(selected['job_id'], 'job-a')
        self.assertNotEqual(selected['attempt_id'], before['attempt_id'])
        self.assertEqual(self.select(), selected)
        from baton_v12.job_manager import projection
        view = projection.materialized(self.job)['owned']['job-a/implementation']
        self.assertEqual(view['owner_starts'], [selected])
        self.assertEqual(view['owner_start_pending'], [])
        self.assertEqual(view['episode']['attempt_id'], selected['attempt_id'])
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.only_attempt(self.ops, 'implementation'), selected['attempt_id'])
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
                                  self.mounted(self.ops, 'implementation', selected['attempt_id']),
                                  edits={'harness.py': "print('owner Start verification')\n"}), 0)
        self.drive(self.job, self.ops, 'implementation', 'completed')
        self.assertEqual(job_control.rounds_used_in(self.job._connection, 'job-a'), 0)
        self.assertEqual(len(self.engine.starts), 1)

    def test_03R_owner_start_retires_question_and_completed_attempts_do_not_revive_it(self):
        from types import SimpleNamespace
        from baton_v12 import native_handoff
        from baton_v12.job_manager import native_handoffs, projection
        from tools import job_observation, job_tui, job_viewer
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        attempt = self.only_attempt(self.ops, 'implementation')
        question = 'Please supply the owner-required main commit 06a4b27b.'
        self.assertEqual(self.turn(self.control, 'implementation', attempt,
            self.mounted(self.ops, 'implementation', attempt), edits={
                'harness.py': "print('retained question')\n",
                'handoff/request.json': json.dumps(dict(native.REQUEST, kind=native_handoff.FINDING_KIND, body=question))}), 0)
        self.drive(self.job, self.ops, 'implementation', native_handoffs.AWAITING_STATE)
        self.drive(self.job, self.ops, 'review', 'waiting')
        review = self.only_attempt(self.ops, 'review')
        self.assertEqual(self.turn(self.control, 'review', review,
            self.mounted(self.ops, 'review', review), response=native.ESCALATION), 0)
        self.drive(self.job, self.ops, 'review', native_handoffs.ANSWERED_STATE, ticks=12)
        before = projection.status(self.job, self.ops, observed_at=fixtures.NOW)
        view = job_observation.job_view(before, before['jobs'][0])
        self.assertEqual(view['headline'], 'DECISION')
        self.assertIn(question, str(job_observation.decision_actions(before['jobs'][0], view['phases'])))
        self.ops.close()
        selected = self.select(operation='answer-question', body='The required commit is supplied; continue.')
        self.assertEqual(main_thread.outstanding(self.job, 'job-a'), [])
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
            self.mounted(self.ops, 'implementation', selected['attempt_id']),
            edits={'harness.py': "print('finished')\n"}), 0)
        self.drive(self.job, self.ops, 'implementation', 'completed')
        self.drive(self.job, self.ops, 'review', 'waiting')
        review = episodes.live_of(self.job, 'job-a/review')['attempt_id']
        self.finish_review(review, 'accepted')
        self.drive(self.job, self.ops, 'review', 'completed')
        doc = projection.status(self.job, self.ops, observed_at=fixtures.NOW)
        view = job_observation.job_view(doc, doc['jobs'][0])
        self.assertEqual([phase['state'] for phase in view['phases']], ['completed', 'completed'])
        self.assertEqual(job_observation.decision_actions(doc['jobs'][0], view['phases']), [])
        self.assertNotIn(view['headline'], ('DECISION', 'ANSWER RECORDED'))
        snap = job_viewer.Snapshot(doc, received_at=0)
        listing = job_tui.frame(job_tui.State(), snap, 0, 0, 40, 300)
        detail = job_tui.frame(job_tui.step(listing.state, 'open', job_tui.view_of(snap)), snap, 0, 0, 40, 300)
        for rendered in (listing, detail):
            self.assertNotIn('Pending action:', str(rendered))
            self.assertNotIn('DECISION', str(rendered))
        with Authority.open_readonly(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            thread = main_thread.read(self.job, authority, 'job-a')
        self.assertEqual(thread['requests'][0]['state'], 'superseded')
        self.assertEqual(thread['open_requests'], [])
        history = '\n'.join(job_tui._thread_lines(SimpleNamespace(thread=thread, thread_failure=None), 300))
        self.assertIn(question, history)
        self.assertIn('superseded', history)
        self.assertNotIn('OWNER DECISION REQUIRED', history)

    def test_instruction_is_bound_before_provider_and_notes_do_not_start(self):
        selected = self.select(body='Use the narrower correction and retain concise evidence.')
        with Authority.open_readonly(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            first = worker_inbox.phase_start(self.job, authority, 'job-a', selected['attempt_id'])
            self.assertIn(selected['attempt_id'], first['entries'][0]['body'])
            self.assertIn('narrower correction', first['entries'][0]['body'])
            actor = selected['actor']
            main_thread.note(self.job, authority, 'job-a', 'ordinary note', actor=actor, operation_id='note')
            self.assertEqual(worker_inbox.phase_start(self.job, authority, 'job-a', selected['attempt_id']), first)
        self.assertEqual(episodes.live_of(self.job, 'job-a/implementation')['attempt_id'], selected['attempt_id'])
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.only_attempt(self.ops, 'implementation'), selected['attempt_id'])
        roots = self.mounted(self.ops, 'implementation', selected['attempt_id'])
        self.ops.close()
        launches = len(self.engine.starts)
        with self.assertRaises(ContractRefusal):
            self.select(operation='conflicting')
        self.assertEqual(len(self.engine.starts), launches)
        self.assertEqual(self.select(body='Use the narrower correction and retain concise evidence.'), selected)
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'], roots,
                                  edits={'harness.py': "print('instruction delivered')\n"}), 0)
        self.assertTrue(any('Use the narrower correction' in prompt for prompt in self.prompts))

    def test_review_selection_preserves_producer_and_uses_review_worker(self):
        self.review_selection(False)

    def test_review_selection_without_message_uses_normal_review_contract(self):
        self.review_selection(True)

    def review_selection(self, no_message):
        selected = self.select()
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
                                  self.mounted(self.ops, 'implementation', selected['attempt_id']),
                                  edits={'harness.py': "print('candidate')\n"}), 0)
        self.drive(self.job, self.ops, 'implementation', 'completed')
        before = episodes.live_of(self.job, 'job-a/implementation')
        self.ops.close()
        review = self.select('review', 'review-selection', 'Review this exact retained candidate independently.')
        self.assertEqual(episodes.live_of(self.job, 'job-a/implementation'), before)
        # A second deliberate selection without a message uses the same normal
        # reviewer contract; the first receipt remains immutable.
        if no_message:
            first_review = review
            review = self.select('review', 'review-no-message')
            self.assertNotEqual(review['attempt_id'], first_review['attempt_id'])
            self.assertEqual(self.select('review', 'review-selection', 'Review this exact retained candidate independently.'), first_review)
        self.reconnect()
        self.drive(self.job, self.ops, 'review', 'waiting')
        self.assertEqual(self.only_attempt(self.ops, 'review'), review['attempt_id'])
        self.assertNotEqual(self.worker_of(self.ops, 'implementation').given['participant'],
                            self.worker_of(self.ops, 'review').given['participant'])
        from tests.tools.test_native_handoffs import composed
        report = dict(composed.TheComposedJobTraversesReviewAndAcceptance.REPORT, verdict='rejected' if no_message else 'accepted')
        self.assertEqual(self.turn(self.control, 'review', review['attempt_id'],
                                  self.mounted(self.ops, 'review', review['attempt_id']),
                                  edits={'review-report.json': json.dumps(report)}), 0)
        self.assertTrue(any(review['attempt_id'] in prompt for prompt in self.prompts))
        if not no_message:
            self.assertTrue(any('Review this exact retained candidate independently.' in prompt for prompt in self.prompts))
        else:
            from baton_v12.job_manager import sweep
            for _ in range(12):
                sweep(self.job, self.ops, now=fixtures.NOW)
            self.ops.close()
            launches = len(self.engine.starts)
            rerun = self.select('review', 'replace-verdict')
            self.assertNotEqual(rerun['attempt_id'], review['attempt_id'])
            self.assertEqual(len(self.engine.starts), launches)

    def completed_review(self, disposition, findings=None, attachments=None):
        from baton_v12.job_manager import sweep, review_verdicts
        from baton_v12.worker_manager import attempts
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        producer = self.only_attempt(self.ops, 'implementation')
        self.assertEqual(self.turn(self.control, 'implementation', producer,
                                  self.mounted(self.ops, 'implementation', producer),
                                  edits={'harness.py': "print('retained checkpoint')\n"}), 0)
        self.drive(self.job, self.ops, 'review', 'waiting')
        review = episodes.live_of(self.job, self.JOB_ID + '/review')['attempt_id']
        self.finish_review(review, disposition, findings, attachments)
        for _ in range(4):
            sweep(self.job, self.ops, now=fixtures.NOW)
        generation = attempts.assignment_of(self.control, review)['generation']
        verdict = review_verdicts.matching(self.control, attempt_id=review, generation=generation)
        self.assertEqual(verdict['disposition'], disposition)
        self.ops.close()
        return verdict

    def finish_review(self, attempt, disposition, findings=None, attachments=None):
        report = dict(native.composed.TheComposedJobTraversesReviewAndAcceptance.REPORT, verdict=disposition)
        if findings is not None:
            report['findings'] = findings
        self.assertEqual(self.turn(self.control, 'review', attempt,
                                  self.mounted(self.ops, 'review', attempt),
                                  edits={'review-report.json': json.dumps(report), **(attachments or {})}), 0)
        if disposition == 'accepted':
            self.drive(self.job, self.ops, 'review', 'completed')
        else:
            from baton_v12.job_manager import sweep
            for _ in range(12):
                sweep(self.job, self.ops, now=fixtures.NOW)

    def test_correction_hold_owner_continue_and_identical_resubmission(self):
        """Job 054 over the real composed Run and the installed owner CLI.

        The Job is admitted under native-handoff/1 (zero correction rounds), so
        its first changes-requested verdict HOLDS rather than re-dispatching.
        The owner's continue (`run start-phase --phase implementation`) admits
        exactly one round; an implementation that resubmits the rejected
        commit unchanged holds before any review; a changed one is reviewed,
        and its next changes-requested verdict holds again.
        """
        from baton_v12.job_manager import correction_hold, sweep
        from baton_v12.worker_manager import review_cycles
        from tools import job_observation
        rejected = self.completed_review('changes-requested')
        first = correction_hold.current(self.job, 'job-a')
        self.assertEqual((first['reason'], first['used'], first['allowance']),
                         (correction_hold.EXHAUSTED, 0, 0))
        self.assertEqual(first['verdict']['verdict_id'], rejected['verdict_id'])
        self.assertEqual(job_control.rounds_used_in(self.job._connection, 'job-a'), 0)
        self.assertEqual(episodes.live_of(self.job, 'job-a/implementation')['episode'], 1)
        # NOTHING IS RE-DISPATCHED, however long the manager serves.
        self.reconnect()
        for _ in range(6):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertEqual(episodes.live_of(self.job, 'job-a/implementation')['episode'], 1)
        self.assertEqual(episodes.live_of(self.job, 'job-a/review')['episode'], 1)
        from baton_v12.job_manager import status
        document = status(self.job, self.ops, observed_at=fixtures.NOW)
        job = document['jobs'][0]
        self.assertIn('baton-v12-stack run start-phase job-a', job['correction_hold']['message'])
        # THE STATUS AND TUI READ: a DECISION naming the hold and its commands.
        viewed = job_observation.job_view(document, job)
        self.assertEqual(viewed['headline'], 'DECISION')
        self.assertIn('Correction HOLD: correction-round allowance exhausted; rounds used 0 of 0',
                      viewed['headline_reason'])
        pending = [fact for fact in viewed['phases'][0]['facts'] if fact.startswith('Pending action:')]
        # 08W: the hold's own published commands (`correction_hold.commands`), its producer stage from the record,
        # each its own pending action whose command is its own fact.
        commands = [fact for fact in viewed['phases'][0]['facts'] if fact.startswith(job_observation.COMMAND_FACT)]
        self.assertEqual(sum('exit ' in fact and ' of 3: ' in fact for fact in pending), 3, pending)
        for needle in ("run start-phase job-a --instance '<instance>' --phase implementation", 'run thread ruling job-a',
                       '--run job-a --instance'):
            self.assertTrue(any(needle in fact for fact in commands), (needle, commands))
        self.ops.close()
        # THE OWNER CONTINUES: one implementation round, which resubmits the
        # rejected commit unchanged -- and holds before any review.
        selected = self.select('implementation', 'continue-1', 'Address the review findings.')
        self.reconnect()
        self.assertIsNone(correction_hold.current(self.job, 'job-a'))
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
                                   self.mounted(self.ops, 'implementation', selected['attempt_id']), edits={}), 0)
        for _ in range(8):
            sweep(self.job, self.ops, now=fixtures.NOW)
        identical = correction_hold.current(self.job, 'job-a')
        self.assertIsNotNone(identical)
        self.assertEqual(identical['reason'], correction_hold.IDENTICAL)
        self.assertTrue(identical['candidate']['same_commit'])
        self.assertEqual(identical['verdict']['verdict_id'], rejected['verdict_id'])
        review = episodes.live_of(self.job, 'job-a/review')
        for _ in range(4):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertEqual(episodes.live_of(self.job, 'job-a/review'), review)
        self.assertNotEqual(self.states(self.job, self.ops).get('review'), 'waiting')
        self.ops.close()
        # A CHANGED RESUBMISSION IS REVIEWED; ITS REJECTION HOLDS AGAIN.
        selected = self.select('implementation', 'continue-2', 'Change the code this time.')
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
                                   self.mounted(self.ops, 'implementation', selected['attempt_id']),
                                   edits={'harness.py': "print('changed after review')\n"}), 0)
        self.drive(self.job, self.ops, 'review', 'waiting')
        self.assertIsNone(correction_hold.current(self.job, 'job-a'))
        review = episodes.live_of(self.job, 'job-a/review')['attempt_id']
        self.finish_review(review, 'changes-requested')
        again = correction_hold.current(self.job, 'job-a')
        self.assertEqual(again['reason'], correction_hold.EXHAUSTED)
        self.assertNotEqual(again['checkpoint_id'], first['checkpoint_id'])
        self.assertEqual(job_control.rounds_used_in(self.job._connection, 'job-a'), 0)
        self.assertEqual(len(correction_hold.holds_of(self.job, 'job-a')), 3)
        self.assertEqual(review_cycles.verdict_of(self.control, again['verdict']['verdict_id'])['disposition'],
                         'changes-requested')
        self.ops.close()

    FINDINGS = "THE REVIEW'S FINDINGS:\n"

    def continued(self, operation, body, edits):
        """The owner's continue, driven through its fresh implementation turn;
        returns that turn's prompt."""
        selected = self.select('implementation', operation, body)
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
                                   self.mounted(self.ops, 'implementation', selected['attempt_id']), edits=edits), 0)
        return self.prompts[-1]

    def test_owner_continue_after_a_hold_is_told_the_held_findings(self):
        """Job 054b: the owner's continue after a correction hold carries the
        HELD verdict's findings -- after an exhausted hold and after an
        identical-resubmission hold, under the 0-round native-handoff/1
        profile, where no correction round is ever journalled."""
        from baton_v12.job_manager import correction_hold, sweep
        self.completed_review('changes-requested', 'F-first: name the Job, not the Run')
        self.assertEqual(correction_hold.current(self.job, 'job-a')['reason'], correction_hold.EXHAUSTED)
        # AFTER AN EXHAUSTED HOLD.
        prompt = self.continued('continue-1', 'Address the review findings.', {})
        self.assertIn(self.FINDINGS + 'F-first: name the Job, not the Run', prompt)
        for _ in range(8):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertEqual(correction_hold.current(self.job, 'job-a')['reason'], correction_hold.IDENTICAL)
        self.ops.close()
        # AFTER AN IDENTICAL-RESUBMISSION HOLD: still the verdict it repeats.
        prompt = self.continued('continue-2', 'Change the code this time.',
                                {'harness.py': "print('changed after review')\n"})
        self.assertIn(self.FINDINGS + 'F-first: name the Job, not the Run', prompt)
        self.drive(self.job, self.ops, 'review', 'waiting')
        review = episodes.live_of(self.job, 'job-a/review')['attempt_id']
        self.finish_review(review, 'changes-requested', 'F-second: keep the phase column')
        self.assertEqual(correction_hold.current(self.job, 'job-a')['reason'], correction_hold.EXHAUSTED)
        self.ops.close()
        # A LATER HOLD GOVERNS: the newest held verdict, never the earlier one.
        prompt = self.continued('continue-3', 'Keep going.', {'harness.py': "print('third')\n"})
        self.assertIn(self.FINDINGS + 'F-second: keep the phase column', prompt)
        self.assertNotIn('F-first', prompt)

    def test_owner_continue_after_a_hold_is_given_the_held_review_attachments(self):
        """Job 05H parity: the owner's continue after a correction hold is
        given every attachment of the HELD verdict's review, digest-bound
        beside its task and named in its prompt -- the same set a correction
        round would have been given."""
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.worker_manager import provider_context
        attached = {'attachments/review.md': 'rows.py:12 -- use the Job name\n'}
        self.completed_review('changes-requested', 'F-first: see attachments/review.md', attached)
        prompt = self.continued('continue-1', 'Address the review findings.', {})
        selected = episodes.live_of(self.job, 'job-a/implementation')['attempt_id']
        delivered = provider_context.correction_attachments_of(self.control, selected)
        self.assertEqual(delivered['verdict_id'],
                         provider_context.correction_delivery_of(self.control, selected)['verdict_id'])
        entry = next(one for one in delivered['attachments'] if one['name'] == 'attachments/review.md')
        self.assertEqual(entry['digest'], digest_of_bytes(attached['attachments/review.md'].encode()))
        inputs = self.mounted(self.ops, 'implementation', selected)['inputs']
        with open(os.path.join(inputs, entry['path'].rsplit('/', 1)[1]), 'rb') as handle:
            self.assertEqual(handle.read(), attached['attachments/review.md'].encode())
        self.assertIn(self.FINDINGS + 'F-first: see attachments/review.md', prompt)
        self.assertIn(provider_context._correction_sections(delivered['attachments']), prompt)

    def test_owner_continue_after_a_round_then_a_hold_is_told_the_held_findings(self):
        """Job 054b: a Run that used its one correction round and then held is
        continued with the HOLD's verdict, never the round's stale one."""
        prompt = self.round_then_hold_continued()
        self.assertIn(self.FINDINGS + 'F-held: the second rejection', prompt)
        self.assertNotIn('F-round', prompt)

    def test_superseded_attempts_say_why_they_ended(self):
        """Job 055: the attempt a correction superseded and the attempt the
        owner's continue after a correction hold superseded each read why
        they ended -- the review attempt whose changes-requested verdict did
        it and its retained findings -- on `status`, `job status` and the TUI
        detail; never the failure-cause shape."""
        from baton_v12.job_manager import status
        from tests.tools import test_job_observation as observation
        from tools import job_observation
        self.round_then_hold_continued()
        self.reconnect()
        document = json.loads(json.dumps(status(self.job, self.ops, observed_at=fixtures.NOW)))
        job = document['jobs'][0]
        recorded = job['superseded_attempts']
        self.assertEqual([(one['episode'], one['by'], one['hold_reason'], one['review_episode']) for one in recorded],
                         [(1, 'correction', None, 1), (2, 'owner-continue', 'allowance-exhausted', 2)])
        for one in recorded:
            self.assertTrue(one['findings'], one)
        first = ('superseded by correction: review attempt 1 changes-requested; verdict ' + recorded[0]['verdict_id']
                 + '; findings ' + recorded[0]['findings'])
        second = ('superseded by owner continue after correction hold (allowance-exhausted): review attempt 2 '
                  'changes-requested; verdict ' + recorded[1]['verdict_id'] + '; findings ' + recorded[1]['findings'])
        phase = next(one for one in job_observation.job_view(document, job)['phases'] if one.get('kind') == 'implementation')
        rows = job_observation.attempt_lines(phase, detail=True)
        self.assertIn('  ' + first, rows)
        self.assertIn('  ' + second, rows)
        attempts = [line for line in rows if line.startswith('attempt ')]
        self.assertEqual(len(attempts), 3, rows)
        self.assertEqual(rows.count('  other facts unknown'), 0, rows)
        self.assertNotIn(job_observation.NO_RECORDED_CAUSE, '\n'.join(rows))
        outcomes, _, detail = observation.views(document)
        for rendered in (outcomes, detail):
            flat = ' '.join(rendered.split())
            self.assertIn(' '.join(first.split()), flat)
            self.assertIn(' '.join(second.split()), flat)
            self.assertNotIn(job_observation.NO_RECORDED_CAUSE, rendered)

    def round_then_hold_continued(self):
        """One used correction round, an exhausted hold, then the owner's
        continue; returns the continue's prompt."""
        from baton_v12.job_manager import correction_hold
        with mock.patch.object(job_control, 'correction_allowance_in',
                               return_value={'allowance': 1, 'origin': 'fixture allowance'}):
            self.reconnect()
            self.drive(self.job, self.ops, 'implementation', 'waiting')
            producer = self.only_attempt(self.ops, 'implementation')
            self.assertEqual(self.turn(self.control, 'implementation', producer,
                                       self.mounted(self.ops, 'implementation', producer),
                                       edits={'harness.py': "print('first candidate')\n"}), 0)
            self.drive(self.job, self.ops, 'review', 'waiting')
            self.finish_review(episodes.live_of(self.job, 'job-a/review')['attempt_id'],
                               'changes-requested', 'F-round: the first rejection')
            self.assertIsNone(correction_hold.current(self.job, 'job-a'))
            self.assertEqual(job_control.rounds_used_in(self.job._connection, 'job-a'), 1)
            self.drive(self.job, self.ops, 'implementation', 'waiting')
            producer = episodes.live_of(self.job, 'job-a/implementation')['attempt_id']
            self.assertEqual(self.turn(self.control, 'implementation', producer,
                                       self.mounted(self.ops, 'implementation', producer),
                                       edits={'harness.py': "print('round one')\n"}), 0)
            self.assertIn(self.FINDINGS + 'F-round: the first rejection', self.prompts[-1])
            self.drive(self.job, self.ops, 'review', 'waiting')
            review = episodes.live_of(self.job, 'job-a/review')['attempt_id']
            self.finish_review(review, 'changes-requested', 'F-held: the second rejection')
            held = correction_hold.current(self.job, 'job-a')
            self.assertEqual((held['reason'], held['used'], held['allowance']), (correction_hold.EXHAUSTED, 1, 1))
            self.ops.close()
            return self.continued('continue-1', 'Address the held findings.', {'harness.py': "print('owner round')\n"})

    def test_accepted_checkpoint_rerun_rejects_and_negative_rerun_accepts(self):
        from baton_v12.job_manager import job_integration, review_verdicts, sweep
        from baton_v12.worker_manager import attempts, review_cycles
        old = self.completed_review('accepted')
        retained = [review_cycles.verdict_of(self.control, old['verdict_id'])]
        for number, disposition in enumerate(('rejected', 'accepted')):
            selected = self.select('review', 'rerun-' + str(number), 'Reassess this same checkpoint with new evidence.')
            self.assertEqual(selected['job_id'], 'job-a')
            self.assertEqual(selected['work_id'], self.work)
            self.assertIsNone(review_cycles.integration_checkpoint(self.control, old['line_id']))
            old_attempt = old['attempt_id']
            self.assertIsNone(review_verdicts.matching(self.control, attempt_id=old_attempt,
                              generation=attempts.assignment_of(self.control, old_attempt)['generation']))
            self.reconnect()
            with self.assertRaises(ContractRefusal):
                job_integration.accepted_candidate(self.job, 'job-a', self.ops, self.control)
            self.drive(self.job, self.ops, 'review', 'waiting')
            self.assertIsNone(review_cycles.integration_checkpoint(self.control, old['line_id']))
            with self.assertRaises(ContractRefusal):
                self.select('implementation', 'conflicting-writer-' + str(number))
            with self.assertRaises(ContractRefusal):
                self.select('review', 'conflicting-review-' + str(number))
            self.assertEqual(self.select('review', 'rerun-' + str(number), 'Reassess this same checkpoint with new evidence.'), selected)
            self.finish_review(selected['attempt_id'], disposition)
            for _ in range(4):
                sweep(self.job, self.ops, now=fixtures.NOW)
            current = review_verdicts.matching(self.control, attempt_id=selected['attempt_id'],
                      generation=attempts.assignment_of(self.control, selected['attempt_id'])['generation'])
            self.assertEqual(current['checkpoint_id'], old['checkpoint_id'])
            self.assertEqual(current['disposition'], disposition)
            self.assertEqual(current['importable'], disposition == 'accepted')
            self.assertIsNone(review_verdicts.matching(self.control, attempt_id=old_attempt,
                              generation=attempts.assignment_of(self.control, old_attempt)['generation']))
            for historic in retained:
                self.assertEqual(review_cycles.verdict_of(self.control, historic['verdict_id']), historic)
            retained.append(review_cycles.verdict_of(self.control, current['verdict_id']))
            old = current
            self.ops.close()
        self.assertEqual(job_control.rounds_used_in(self.job._connection, 'job-a'), 0)

    def test_standalone_cli_concurrent_requests_while_manager_serves(self):
        import signal
        import subprocess
        import sys
        import threading
        import time
        from baton_v12.job_manager import owner_settlement
        attempt = self.stopped_field()
        before = episodes.episodes_of(self.job, 'job-a/review')
        failed, answers = [], []
        ended = threading.Event()
        def before_serve(*_):
            pass
        def operator():
            try:
                limit = time.monotonic() + 30
                while signal.getsignal(signal.SIGTERM) is before_serve and not ended.wait(0.02):
                    self.assertLess(time.monotonic(), limit)
                code = "from tools import job_manager; from tests.job_manager import fixtures; import sys; raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))"
                args = [sys.executable, '-B', '-c', code, 'settle-attempt', '--instance', self.places['instance'],
                        '--job', 'job-a', '--phase', 'review', '--attempt', attempt, '--request-id', 'served-settlement']
                children = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
                for child in children:
                    out, err = child.communicate(timeout=50)
                    self.assertEqual(child.returncode, 0, err)
                    answers.append(json.loads(out))
            except BaseException as error:
                failed.append(error)
            finally:
                if not ended.is_set():
                    os.kill(os.getpid(), signal.SIGTERM)
        saved = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
        signal.signal(signal.SIGTERM, before_serve)
        beside = threading.Thread(target=operator)
        beside.start()
        def compose(_, jobs, control):
            ops = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), jobs, control,
                engine_run=self.engine, credential_provider=lambda *_: self.secret,
                clock=lambda: fixtures.NOW, checkout=self.checkout)
            self._composed = ops
            return ops
        try:
            with mock.patch.object(job_manager, '_operations_from', side_effect=compose):
                self.assertEqual(job_manager.serve_main(['--store', self.job_path, '--incarnation', 'serving-start',
                    '--authority-uuid', self.config['authority_uuid'], '--control', self.control_path,
                    '--operations', 'tools.stage_execution:factory', '--interval', '1'],
                    clock=lambda: fixtures.NOW, stream=io.StringIO()), 0)
        finally:
            ended.set()
            beside.join(60)
            for number, handler in saved.items():
                signal.signal(number, handler)
        if failed:
            raise failed[0]
        self.assertEqual(len(answers), 2)
        self.assertEqual(answers[0], answers[1])
        self.assertIn('attempt_id', answers[0])
        self.assertEqual(self.settle_exact(attempt, operation='served-settlement'), answers[0])
        self.assertEqual(owner_settlement.queued(self.job), [])
        self.assertEqual(episodes.episodes_of(self.job, 'job-a/review'), before)
        self.assertEqual(answers[0]['attempt_id'], attempt)

    # -- Job 00L: request-local failures stay the request's own ---------------

    def _serve_beside(self, operator, *, incarnation):
        """Run the real serve loop here while `operator` acts from a thread."""
        import signal
        import threading
        import time
        failed = []
        ended = threading.Event()
        def before_serve(*_):
            pass
        def driven():
            try:
                limit = time.monotonic() + 30
                while signal.getsignal(signal.SIGTERM) is before_serve and not ended.wait(0.02):
                    self.assertLess(time.monotonic(), limit, 'the manager never installed its stop handler')
                if not ended.is_set():
                    operator()
            except BaseException as error:
                failed.append(error)
            finally:
                if not ended.is_set():
                    os.kill(os.getpid(), signal.SIGTERM)
        saved = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
        signal.signal(signal.SIGTERM, before_serve)
        beside = threading.Thread(target=driven)
        beside.start()
        def compose(_, jobs, control):
            ops = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), jobs, control,
                engine_run=self.engine, credential_provider=lambda *_: self.secret,
                clock=lambda: fixtures.NOW, checkout=self.checkout)
            self._composed = ops
            return ops
        raised = None
        code = None
        try:
            with mock.patch.object(job_manager, '_operations_from', side_effect=compose):
                code = job_manager.serve_main(['--store', self.job_path, '--incarnation', incarnation,
                    '--authority-uuid', self.config['authority_uuid'], '--control', self.control_path,
                    '--operations', 'tools.stage_execution:factory', '--interval', '1'],
                    clock=lambda: fixtures.NOW, stream=io.StringIO())
        except BaseException as failure:
            raised = failure
        finally:
            ended.set()
            beside.join(60)
            for number, handler in saved.items():
                signal.signal(number, handler)
        if failed:
            raise failed[0]
        if raised is not None:
            raise raised
        self.assertEqual(code, 0)

    def _client(self, *args):
        import subprocess
        import sys
        code = ('from tools import job_manager; from tests.job_manager import fixtures; import sys; '
                'raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))')
        return subprocess.run([sys.executable, '-B', '-c', code, *args], capture_output=True, text=True, timeout=60)

    def test_00L_a_refused_acknowledgment_after_a_committed_start_cannot_stop_the_manager(self):
        """The admission commits, recording its acknowledgment refuses once, and
        the manager answers the request, serves the exact retry from the
        committed receipt and never repeats the admission."""
        from baton_v12.job_manager import owner_phase_start
        self.completed_review('accepted')
        before = episodes.episodes_of(self.job, 'job-a/review')
        real = owner_phase_start.answer_request
        injected = []
        def failing(store, request, answer):
            if 'receipt' in answer and not injected:
                injected.append(request['request_id'])
                raise ContractRefusal('refused', 'precondition',
                                      'injected: the acknowledgment row refused after the committed admission')
            return real(store, request, answer)
        argv = ('start-phase', '--instance', self.places['instance'], '--job', 'job-a',
                '--phase', 'review', '--request-id', 'served-ack', '--body', 'Review again under serving')
        answers = {}
        def operator():
            answers['refused'] = self._client(*argv)
            answers['retried'] = self._client(*argv)
        with mock.patch.object(owner_phase_start, 'answer_request', failing):
            self._serve_beside(operator, incarnation='serving-00l-ack')
        self.assertEqual(len(injected), 1)
        refused = answers['refused']
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('could not record its acknowledgment', refused.stderr)
        self.assertIn('run the same command again', refused.stderr)
        retried = answers['retried']
        self.assertEqual(retried.returncode, 0, retried.stderr)
        receipt = json.loads(retried.stdout)
        # The committed admission happened exactly once and is the retry's receipt.
        selections = [one for one in owner_phase_start.selections(self.job, 'job-a')
                      if one['operation_id'] == receipt['operation_id']]
        self.assertEqual(len(selections), 1)
        history = episodes.episodes_of(self.job, 'job-a/review')
        self.assertEqual(len(history), len(before) + 1)
        self.assertEqual(history[-1]['attempt_id'], receipt['attempt_id'])
        # The affected request is exposed with the bounded fallback refusal.
        fallback = owner_phase_start.request_answer(self.job, {'request_id': injected[0]})
        self.assertIn('could not record its acknowledgment', fallback['refusal']['message'])
        # The stopped-manager replay reads the same committed receipt.
        self.assertEqual(self.select('review', 'served-ack', 'Review again under serving'), receipt)
        # An exact retry replays before taking the guard, so its re-enqueued
        # row may outlive the serving window; one answering pass drains it
        # from the committed receipt without a second admission.
        from tools import owner_phase_start as start_command
        start_command.answer_requests(self.job, self.control, clock=lambda: fixtures.NOW)
        self.assertEqual(owner_phase_start.queued(self.job), [])
        self.assertEqual(len(episodes.episodes_of(self.job, 'job-a/review')), len(before) + 1)

    def test_00L_settlement_receipt_at_the_document_bounds_is_acknowledged_by_reference(self):
        """On the accepted Start receipt-reference fix: a committed settlement
        receipt at the configured document bounds is acknowledged by a bounded
        reference, so the answer never re-owns the receipt one level deeper."""
        from baton_v12.contracts import own
        from baton_v12.job_manager import owner_settlement
        from tools import owner_settlement as settlement_command
        from tools.manual_job import _owner_actor
        attempt = self.stopped_field()
        real = stage_execution.StageExecution.settle_ended_attempt
        def deep(operations, *, stage, retire_stopped=False):
            cleanup = real(operations, stage=stage, retire_stopped=retire_stopped)
            probe = 'retained at the configured document bound'
            for _ in range(14):
                probe = {'deeper': probe}
            return dict(cleanup, probe=probe)
        selector = self.places['instance']
        actor = _owner_actor(instance.read(selector), selector)
        operands = dict(job_id='job-a', phase='review', attempt_id=attempt, operation_id='bounded-receipt')
        request = owner_settlement.enqueue(self.job, selector, operands, actor)
        with mock.patch.object(stage_execution.StageExecution, 'settle_ended_attempt', deep):
            settlement_command.answer_requests(self.job, self.control, clock=lambda: fixtures.NOW)
        answer = owner_settlement.request_answer(self.job, request)
        self.assertIn('receipt', answer, answer)
        receipt = answer['receipt']
        self.assertEqual(receipt['attempt_id'], attempt)
        # The receipt sits exactly at the configured bound: one level deeper refuses.
        own(receipt, what='the committed settlement receipt')
        with self.assertRaises(ContractRefusal):
            own({'receipt': receipt}, what='the receipt re-owned one level deeper')
        # The acknowledgment row holds a bounded reference, never the receipt bytes.
        recorded = json.loads(self.job.operation_record(request['request_id'] + ':answer')['result'])
        self.assertEqual(set(recorded), {'receipt_operation', 'receipt_signature'})
        # The exact retry replays the same committed receipt.
        self.assertEqual(self.settle_exact(attempt, operation='bounded-receipt'), receipt)
        self.assertEqual(owner_settlement.queued(self.job), [])

    def test_00L_a_result_beyond_the_configured_limit_keeps_the_manager_serving_and_restarting(self):
        """A settlement whose receipt lands beyond the configured document bound
        is refused and exposed against its request; the manager stays alive,
        answers an independent request, and a restart preserves the committed
        effects without repeating any of them."""
        from baton_v12.job_manager import owner_settlement, scheduler
        from baton_v12.worker_manager import attempts
        attempt = self.stopped_field()
        real = stage_execution.StageExecution.settle_ended_attempt
        def deep(operations, *, stage, retire_stopped=False):
            cleanup = real(operations, stage=stage, retire_stopped=retire_stopped)
            probe = 'beyond the configured document bound'
            for _ in range(15):
                probe = {'deeper': probe}
            return dict(cleanup, probe=probe)
        starts = len(self.engine.starts)
        selector = self.places['instance']
        answers = {}
        def operator():
            answers['refused'] = self._client('settle-attempt', '--instance', selector, '--job', 'job-a',
                '--phase', 'review', '--attempt', attempt, '--request-id', 'oversized-receipt')
            answers['independent'] = self._client('take-manual-control', '--instance', selector,
                '--job', 'job-a', '--request-id', 'after-oversized')
        with mock.patch.object(stage_execution.StageExecution, 'settle_ended_attempt', deep):
            self._serve_beside(operator, incarnation='serving-00l-limit')
        refused = answers['refused']
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('frozen limit', refused.stderr)
        independent = answers['independent']
        self.assertEqual(independent.returncode, 0, independent.stderr)
        takeover = json.loads(independent.stdout)
        self.assertEqual(takeover['control_mode'], 'MANUAL')
        # The committed effects survive: custody settled, capacity released, and
        # no settlement receipt pretends the act finished.
        operands = dict(job_id='job-a', phase='review', attempt_id=attempt, operation_id='oversized-receipt')
        self.assertIsNone(self.job.operation_record(owner_settlement.identity(operands)))
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['execution_runtime'], 'destroyed')
        exposed = owner_settlement.request_answer(self.job, {'request_id': owner_settlement.identity(operands) + ':request'})
        self.assertIn('frozen limit', exposed['refusal']['message'])
        # Restart: the committed effects are preserved and the manager serves again.
        replayed = {}
        def second():
            replayed['takeover'] = self._client('take-manual-control', '--instance', selector,
                '--job', 'job-a', '--request-id', 'after-oversized')
        self._serve_beside(second, incarnation='serving-00l-limit-2')
        self.assertEqual(replayed['takeover'].returncode, 0, replayed['takeover'].stderr)
        self.assertEqual(json.loads(replayed['takeover'].stdout), takeover)
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')
        self.assertEqual(len(self.engine.starts), starts)

    def test_cli_start_while_manager_serves_and_lost_reply_replay(self):
        import signal
        import subprocess
        import sys
        import threading
        import time
        from baton_v12.job_manager import owner_phase_start
        old = self.completed_review('accepted')
        failed, answers = [], []
        ended = threading.Event()
        def before_serve(*_):
            pass
        def operator():
            try:
                limit = time.monotonic() + 30
                while signal.getsignal(signal.SIGTERM) is before_serve and not ended.wait(0.02):
                    self.assertLess(time.monotonic(), limit)
                code = "from tools import job_manager; from tests.job_manager import fixtures; import sys; raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))"
                args = [sys.executable, '-B', '-c', code, 'start-phase', '--instance', self.places['instance'],
                        '--job', 'job-a', '--phase', 'review', '--request-id', 'served-review', '--body', 'New serving review instructions']
                children = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
                for child in children:
                    out, err = child.communicate(timeout=50)
                    self.assertEqual(child.returncode, 0, err)
                    answers.append(json.loads(out))
            except BaseException as error:
                failed.append(error)
            finally:
                if not ended.is_set():
                    os.kill(os.getpid(), signal.SIGTERM)
        saved = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
        signal.signal(signal.SIGTERM, before_serve)
        beside = threading.Thread(target=operator)
        beside.start()
        def compose(_, jobs, control):
            ops = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), jobs, control,
                engine_run=self.engine, credential_provider=lambda *_: self.secret,
                clock=lambda: fixtures.NOW, checkout=self.checkout)
            self._composed = ops
            return ops
        try:
            with mock.patch.object(job_manager, '_operations_from', side_effect=compose):
                self.assertEqual(job_manager.serve_main(['--store', self.job_path, '--incarnation', 'serving-start',
                    '--authority-uuid', self.config['authority_uuid'], '--control', self.control_path,
                    '--operations', 'tools.stage_execution:factory', '--interval', '1'],
                    clock=lambda: fixtures.NOW, stream=io.StringIO()), 0)
        finally:
            ended.set()
            beside.join(60)
            for number, handler in saved.items():
                signal.signal(number, handler)
        if failed:
            raise failed[0]
        self.assertEqual(len(answers), 2)
        self.assertEqual(answers[0], answers[1])
        self.assertIn('attempt_id', answers[0])
        self.assertEqual(self.select('review', 'served-review', 'New serving review instructions'), answers[0])
        self.assertEqual(owner_phase_start.selections(self.job, 'job-a'), [answers[0]])
        self.assertEqual(owner_phase_start.queued(self.job), [])
        self.reconnect()
        self.drive(self.job, self.ops, 'review', 'waiting')
        self.assertEqual(episodes.live_of(self.job, 'job-a/review')['attempt_id'], answers[0]['attempt_id'])
        from baton_v12.worker_manager import review_cycles
        self.assertIsNone(review_cycles.integration_checkpoint(self.control, old['line_id']))

    def uncertain_review(self):
        """09V: a fresh Run's review that ends "uncertain", swept to its ending; the review attempt."""
        from baton_v12.job_manager import sweep
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        producer = self.only_attempt(self.ops, 'implementation')
        self.assertEqual(self.turn(self.control, 'implementation', producer, self.mounted(self.ops, 'implementation', producer),
                                   edits={'harness.py': "print('uncertain candidate')\n"}), 0)
        self.drive(self.job, self.ops, 'review', 'waiting')
        review = episodes.live_of(self.job, self.JOB_ID + '/review')['attempt_id']
        report = {'schema': 'baton.review-uncertainty/1', 'findings': 'One criterion cannot be verified inside the Run.'}
        self.assertEqual(self.turn(self.control, 'review', review, self.mounted(self.ops, 'review', review),
                                   edits={'review-report.json': json.dumps(report)}), 0)
        for _ in range(6):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.ops.close()
        return producer, review

    def uncertainty_view(self):
        """09V: the shared status view of this Run (`job_observation.shared_job_view`, the join every surface reads)
        and its DECISION actions for the held review uncertainty item."""
        from baton_v12.job_manager import review_uncertainty
        from tools import job_observation, job_status
        document = job_status.read(instance.settings(instance.read(self.places['instance'])))
        run = next(one for one in document['jobs'] if one['job_id'] == self.JOB_ID)
        row = job_observation.shared_job_view(document, dict(job_word='ACTIVE', acting_run=run, observation_state='available',
                                                             review_uncertainty=review_uncertainty.items_of(self.job)))
        return row, [one for one in row['next_actions'] if one['reason'].startswith('Review uncertain')]

    def run_printed(self, command, **operands):
        """Run one printed status command exactly as shown, its `<placeholder>` words replaced; its JSON answer."""
        import shlex
        from contextlib import redirect_stdout
        from tools import stack_command
        from baton_v12 import command_line
        words = shlex.split(command)
        self.assertEqual(words[0], command_line.executable())
        words = [operands.get(word, word) for word in words[1:]]
        self.assertFalse([word for word in words if command_line.placeholder(word)], words)
        stream = io.StringIO()
        with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(stream):
            self.assertEqual(stack_command.main(words), 0)
        return json.loads(stream.getvalue())

    def plain_status(self):
        """The plain `status` text, as the owner reads it (`stack.status` over the live read)."""
        from tools import job_status, stack
        document = job_status.read(instance.settings(instance.read(self.places['instance'])))
        stream = io.StringIO()
        self.assertEqual(stack.status(os.path.dirname(self.places['instance']), stream=stream, reader=lambda: document), 0)
        return stream.getvalue()

    def held_uncertainty_exits(self):
        """09V: an uncertain review, its Run at DECISION with exactly the item's four structured exits, each printed
        by plain `status` too."""
        producer, review = self.uncertain_review()
        row, actions = self.uncertainty_view()
        printed = self.plain_status()
        for one in actions:
            self.assertIn(one['command'], printed)
        self.assertEqual(row['run_word'], 'DECISION', row)
        # The explanation once in the headline, though the Job row and four exits all carry the item.
        from tools import job_observation
        self.assertEqual(row['run_reason'].count(job_observation.UNCERTAINTY_HELD), 1, row['run_reason'])
        self.assertEqual([one['reason'].rsplit(': ', 1)[1] for one in actions],
                         ['another round)', 're-review with owner verification)', 'cancel)', 'read the item)'])
        self.assertTrue(all(one['verbatim'] for one in actions))
        for one in actions:
            self.assertNotIn('settle-attempt', one['command'])
        # The phase names are the frozen records' keys, the Run and Job the Run's own.
        self.assertIn("--phase implementation", actions[0]['command'])
        self.assertIn("--phase review", actions[1]['command'])
        self.assertIn('--candidate', actions[1]['command'])
        self.assertIn('--verification', actions[1]['command'])
        self.assertIn('job cancel ' + self.work + ' --run ' + self.JOB_ID, actions[2]['command'])
        return producer, review, actions

    def test_09V_an_uncertain_review_settles_and_owner_start_is_admitted_without_settle_attempt(self):
        """09V: the uncertain ending settles its ATTEMPT (runtime destroyed, cleanup retained, allocation
        released, ending settled) while its review STAGE stays without a verdict: not completed, so nothing that
        depends on it opens and the Run admits nothing on its own. The owner's Start of another phase -- the
        DECISION's "another round" exit, run as printed -- is admitted directly, no `run settle-attempt` first; it
        answers the item and status follows the admitted attempt."""
        from uuid import uuid4
        from baton_v12.job_manager import ending, review_uncertainty, scheduler
        from baton_v12.worker_manager import attempts
        producer, review, actions = self.held_uncertainty_exits()
        [item] = review_uncertainty.items_of(self.job)
        self.assertEqual((item['state'], item['answered_by']), ('held-for-owner', None))
        runtime = attempts.attempt_runtime_of(self.control, review)
        self.assertEqual((runtime['execution_runtime'], runtime['cleanup']), ('destroyed', 'retained'))
        live = episodes.live_of(self.job, self.JOB_ID + '/review')
        self.assertEqual(live['attempt_id'], review)
        settled = ending.settlement_of(self.job, self.JOB_ID + '/review', live['episode'])
        self.assertEqual(settled['evidence']['outcome'], 'uncertain')
        self.assertEqual(scheduler.allocation_of(self.job, review)['allocation_state'], 'released')
        # While the item is held the review stage is answered, never completed, and the Run admits nothing on its own.
        self.assertEqual(review_uncertainty.held_of(self.job, self.JOB_ID)['stage_id'], item['stage_id'])
        from baton_v12.job_manager import native_handoffs
        self.reconnect()
        states = self.drive(self.job, self.ops, 'review', native_handoffs.ANSWERED_STATE)
        self.assertNotEqual(states['review'], 'completed')
        self.ops.close()
        self.assertEqual(episodes.live_of(self.job, self.JOB_ID + '/implementation')['attempt_id'], producer)
        # The read-only exit reads the held item.
        self.assertEqual(self.run_printed(actions[3]['command'])['items'], review_uncertainty.items_of(self.job))
        started = self.run_printed(actions[0]['command'], **{'<fresh-uuid>': str(uuid4()), '<ruling>': 'Owner ruling: the toolchain is certified.'})
        self.assertNotEqual(started['attempt_id'], producer)
        [item] = review_uncertainty.items_of(self.job)
        self.assertEqual((item['state'], item['answered_by']), ('answered', started['operation_id']))
        self.assertNotIn('exits', item)
        self.assertIsNone(review_uncertainty.held_of(self.job, self.JOB_ID))
        row, actions = self.uncertainty_view()
        self.assertEqual(actions, [])
        self.assertNotEqual(row['run_word'], 'DECISION', row)
        self.assertNotIn('uncertain', row['run_reason'] or '')
        self.assertEqual(episodes.live_of(self.job, self.JOB_ID + '/implementation')['attempt_id'], started['attempt_id'])

    def test_09V_the_re_review_exit_reviews_the_same_candidate_with_owner_verification(self):
        """09V: the DECISION's second exit, run as printed with the owner's candidate and verification, admits a
        fresh review of the same candidate and answers the item."""
        import subprocess, sys
        from uuid import uuid4
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.job_manager import review_uncertainty
        from baton_v12.worker_manager import attempts, review_cycles
        producer, review, actions = self.held_uncertainty_exits()
        writer = review_cycles.writer_for_attempt(self.control, attempt_id=producer, generation=attempts.assignment_of(self.control, producer)['generation'])
        line = review_cycles.line_of(self.control, writer['line_id'])
        candidate = dict(attempt_id=producer, base=line['declared_base'], correction=None,
                         head=stage_execution._profile_of(self.composed_document(line_declared_base=self.base), None).head_of(line['line_path']))
        argv = [sys.executable, '-c', "print('certified toolchain checked by the owner')"]
        checked = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        verification = Path(self.root, 'owner-verification.json')
        verification.write_text(json.dumps(dict(schema='baton.owner-verification/1', attempt_id=producer, base=candidate['base'],
            head=candidate['head'], argv=argv, status=checked.returncode, supplier='deterministic fixture',
            context='the criterion the reviewer could not verify', report=checked.stdout)))
        chosen = Path(self.root, 'candidate.json')
        chosen.write_text(json.dumps(candidate))
        started = self.run_printed(actions[1]['command'], **{'<fresh-uuid>': str(uuid4()), '<candidate.json>': str(chosen),
                                   '<verification.json>': str(verification), '<reason>': 'Review again with the owner verification'})
        self.assertNotEqual(started['attempt_id'], review)
        self.assertEqual(started['stage_id'], self.JOB_ID + '/review')
        self.assertEqual(started['evidence'][0]['digest'], digest_of_bytes(verification.read_bytes()))
        self.assertEqual(started['candidate'], candidate)
        # A re-review of a completed producer is no adoption: nothing was recovered or taken over.
        from baton_v12.job_manager import manual_takeover
        self.assertNotIn('adoption', started)
        self.assertIsNone(manual_takeover.receipt_of(self.job, self.JOB_ID))
        [item] = review_uncertainty.items_of(self.job)
        self.assertEqual((item['state'], item['answered_by']), ('answered', started['operation_id']))
        self.assertEqual(self.uncertainty_view()[1], [])

    def test_09V_the_cancel_exit_cancels_the_run_and_answers_the_item(self):
        """09V: the DECISION's cancel exit, run as printed, cancels this Run; the cancellation answers the item."""
        from baton_v12.job_manager import cancellation, review_uncertainty
        producer, review, actions = self.held_uncertainty_exits()
        self.run_printed(actions[2]['command'], **{'<text>': 'Owner cancels the uncertain Run'})
        self.assertIsNotNone(cancellation.fence_of(self.job, self.JOB_ID))
        [item] = review_uncertainty.items_of(self.job)
        self.assertEqual((item['state'], item['answered_by']), ('answered', cancellation.request_operation_id(self.JOB_ID)))
        self.assertIsNone(review_uncertainty.held_of(self.job, self.JOB_ID))

    def test_09V_every_built_in_review_exit_parses_and_its_start_takes_it(self):
        """09V (owner round 4, 2026-12-24): an exit is offered only if the command it names accepts it. For every
        built-in template's review phases, each printed Start exit is parsed by the Start command's own parser
        (`owner_phase_start.operands`, given the argv the installed `run` dispatcher hands it) and its inputs pass
        the real Start validation (`owner_phase_start.owner_inputs`: the phase's inputs, the candidate, and exactly
        one `baton.owner-verification/1` document bound to the candidate or the pinned design checkpoint); a bad
        verification document is refused. Nothing is mocked."""
        from baton_v12 import command_line
        from baton_v12.job_manager import design_approval, review_uncertainty, stage_roles
        from tools import owner_phase_start as start_command
        pin = dict(attempt_id='attempt-x', base='0' * 40, head='1' * 40)
        line = {'declared_base': pin['base']}
        valid = dict(schema='baton.owner-verification/1', **pin, argv=['true'], status=0, supplier='the owner',
                     context='the criterion the reviewer could not verify', report='verified')
        candidate, verification, bad = (Path(self.root, name) for name in ('candidate.json', 'verification.json', 'bad.json'))
        candidate.write_text(json.dumps(dict(pin, correction=None)))
        verification.write_text(json.dumps(valid))
        bad.write_text('{}')

        def given(one, document):
            words = list(one['command'])
            self.assertEqual(words[:3], [command_line.executable(), 'run', 'start-phase'])
            fill = {'<candidate.json>': str(candidate), '<verification.json>': str(document), '<fresh-uuid>': 'request-x'}
            rest = [fill.get(word, 'owner text' if command_line.placeholder(word) else word) for word in words[4:]]
            return start_command.operands(rest + ['--job', words[3]])  # what `job_command._run_verb` hands Start

        checked = []
        for version, stages in stage_roles.TEMPLATE_STAGES.items():
            pinned = pin if stage_roles.approval_review(stages) is not None else None
            for review in (one for one in stages if stage_roles.is_review(one)):
                exits = review_uncertainty.stage_exits(stages, self.JOB_ID, self.work, review['key'], self.places['instance'])
                self.assertEqual([one['label'] for one in exits], ['another round', 're-review with owner verification', 'cancel'])
                for one in exits[:2]:
                    operands = given(one, verification)
                    phase = operands['phase']
                    held = pinned if phase == design_approval.retried_pair_of(stages)[1] else None
                    taken, materials = start_command.owner_inputs(stages, phase, operands['candidate'], operands['evidence'],
                                                                  line=line, pinned=held)
                    checked.append((version, review['key'], one['label'], phase, taken is not None, len(materials)))
                    if materials:
                        refused = given(one, bad)
                        with self.assertRaisesRegex(ContractRefusal, 'verification evidence'):
                            start_command.owner_inputs(stages, phase, refused['candidate'], refused['evidence'], line=line, pinned=held)
        # The approval-followed design review of design-code/2 retries against its pinned checkpoint: no candidate.
        self.assertIn(('baton.v12.job-template.design-code/2', 'design-review', 're-review with owner verification', 'design-review', False, 1), checked)
        self.assertIn(('baton.v12.job-template.design-code/2', 'review', 're-review with owner verification', 'review', True, 1), checked)
        self.assertIn(('baton.v12.job-template.design-code/2', 'design-review', 'another round', 'design', False, 0), checked)
        self.assertEqual(len(checked), 2 * sum(stage_roles.is_review(one) for stages in stage_roles.TEMPLATE_STAGES.values() for one in stages))

    def test_unresolved_rerun_never_falls_back_to_prior_acceptance(self):
        from baton_v12.job_manager import job_integration, review_verdicts, review_uncertainty, sweep
        from baton_v12.worker_manager import attempts, review_cycles
        old = self.completed_review('accepted')
        saved = review_cycles.verdict_of(self.control, old['verdict_id'])
        selected = self.select('review', 'uncertain-review')
        self.reconnect()
        self.drive(self.job, self.ops, 'review', 'waiting')
        report = {'schema': 'baton.review-uncertainty/1', 'findings': 'The new evidence leaves acceptance unresolved.'}
        self.assertEqual(self.turn(self.control, 'review', selected['attempt_id'],
            self.mounted(self.ops, 'review', selected['attempt_id']), edits={'review-report.json': json.dumps(report)}), 0)
        for _ in range(5):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertIsNone(review_cycles.integration_checkpoint(self.control, old['line_id']))
        self.assertIsNone(review_verdicts.matching(self.control, attempt_id=old['attempt_id'],
            generation=attempts.assignment_of(self.control, old['attempt_id'])['generation']))
        self.assertEqual(review_cycles.verdict_of(self.control, old['verdict_id']), saved)
        self.assertEqual(len(review_uncertainty.items_of(self.job)), 1)
        with self.assertRaises(ContractRefusal):
            job_integration.accepted_candidate(self.job, 'job-a', self.ops, self.control)
        # 09V: the uncertain ending settled like a verdict ending, so the owner's next Start is admitted (it was
        # refused while the ending stayed owed) and answers the item -- and still nothing falls back to the prior
        # acceptance.
        rerun = self.select('review', 'after-unresolved-review')
        self.assertEqual([item['answered_by'] for item in review_uncertainty.items_of(self.job)], [rerun['operation_id']])
        with self.assertRaises(ContractRefusal):
            job_integration.accepted_candidate(self.job, 'job-a', self.ops, self.control)

    def test_completed_integration_is_immutable_and_exact_receipt_replays(self):
        from baton_v12.job_manager import job_integration
        verdict = self.completed_review('accepted')
        self.reconnect()
        args = dict(candidate=verdict['head_object'],
                    target={'commit': verdict['head_object'], 'tree': verdict['tree_object']},
                    actor={'participant': native.OWNER, 'principal': 'owner'}, operations=self.ops, control=self.control)
        from baton_v12.integration.ordinary_proof import GitProofAdapter
        from baton_v12.worker_manager import review_cycles
        args['adapter'] = GitProofAdapter(self.control, repository=review_cycles.line_of(self.control, verdict['line_id'])['line_path'])
        receipt = job_integration.record(self.job, 'job-a', **args)
        with self.assertRaisesRegex(ContractRefusal, 'final owner integration disposition'):
            self.select('review', 'after-integration')
        self.assertEqual(job_integration.record(self.job, 'job-a', **args), receipt)
        self.assertEqual(job_integration.receipt_of(self.job, 'job-a'), receipt)

    def test_schema19_read_and_start_upgrade_preserve_old_verdict_and_receipts(self):
        from baton_v12.worker_manager import ControlStore, review_cycles
        from baton_v12.worker_manager.schema import SCHEMA
        old = self.completed_review('accepted')
        saved = review_cycles.verdict_of(self.control, old['verdict_id'])
        # Construct the actual predecessor table in disposable fixture state,
        # copying only real product-produced rows and receipts unchanged.
        connection = self.control._connection
        connection.execute('PRAGMA foreign_keys=OFF')
        definition = SCHEMA[SCHEMA.index('CREATE TABLE checkpoint_verdicts ('):]
        definition = definition[:definition.index(') STRICT;') + len(') STRICT;')]
        definition = definition.replace('checkpoint_verdicts (', 'old_verdicts (', 1).replace(
            'checkpoint_id         TEXT NOT NULL REFERENCES', 'checkpoint_id         TEXT NOT NULL UNIQUE REFERENCES')
        connection.execute('BEGIN IMMEDIATE')
        connection.execute(definition)
        connection.execute('INSERT INTO old_verdicts SELECT * FROM checkpoint_verdicts')
        connection.execute('DROP TABLE checkpoint_verdicts')
        connection.execute('ALTER TABLE old_verdicts RENAME TO checkpoint_verdicts')
        connection.execute("UPDATE meta SET value='19' WHERE key='schema_version'")
        connection.execute('COMMIT')
        connection.execute('PRAGMA foreign_keys=ON')
        with ControlStore.open_readonly(self.control_path, incarnation='legacy-reader', clock=lambda: fixtures.NOW) as old_store:
            self.assertEqual(review_cycles.verdict_of(old_store, old['verdict_id']), saved)
        selected = self.select('review', 'upgrade-rerun')
        self.assertEqual(connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0], '20')
        self.assertEqual(review_cycles.verdict_of(self.control, old['verdict_id']), saved)
        self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.reconnect()
        self.drive(self.job, self.ops, 'review', 'waiting')
        self.finish_review(selected['attempt_id'], 'accepted')
        self.assertEqual(review_cycles.verdict_of(self.control, old['verdict_id']), saved)
        self.assertNotEqual(review_cycles.integration_checkpoint(self.control, old['line_id'])['verdict_id'], old['verdict_id'])

    def test_pending_start_crash_holds_old_acceptance_and_replays_after_restart(self):
        from baton_v12.job_manager import JobStore, job_integration, owner_phase_start
        from baton_v12.worker_manager import review_cycles
        old = self.completed_review('accepted')
        with mock.patch.object(owner_phase_start, 'admit', side_effect=RuntimeError('lost admission reply')):
            with self.assertRaisesRegex(RuntimeError, 'lost admission reply'):
                self.select('review', 'interrupted-start', 'Retain the new instruction')
        [pending] = owner_phase_start.pending(self.job, 'job-a')
        self.assertIsNone(review_cycles.integration_checkpoint(self.control, old['line_id']))
        self.reconnect()
        with self.assertRaises(ContractRefusal):
            job_integration.accepted_candidate(self.job, 'job-a', self.ops, self.control)
        self.ops.close()
        receipt = self.select('review', 'interrupted-start', 'Retain the new instruction')
        self.assertEqual(receipt['attempt_id'], pending['attempt_id'])
        with JobStore.open(self.job_path, authority_uuid=self.config['authority_uuid'], incarnation='restart', clock=lambda: fixtures.NOW) as reopened:
            self.assertEqual(owner_phase_start.selections(reopened, 'job-a'), [receipt])
            self.assertEqual(owner_phase_start.pending(reopened, 'job-a'), [])
        self.assertEqual(self.select('review', 'interrupted-start', 'Retain the new instruction'), receipt)

    def test_start_wins_race_against_stale_integration_decision(self):
        from baton_v12.job_manager import job_integration
        verdict = self.completed_review('accepted')
        self.reconnect()
        accepted = job_integration.accepted_candidate
        calls = []
        def racing(*args):
            value = accepted(*args)
            if not calls:
                calls.append(value)
                self.select('review', 'wins-integration-race')
            return value
        from baton_v12.integration.ordinary_proof import GitProofAdapter
        from baton_v12.worker_manager import review_cycles
        repository = review_cycles.line_of(self.control, verdict['line_id'])['line_path']
        with mock.patch.object(job_integration, 'accepted_candidate', side_effect=racing):
            with self.assertRaises(ContractRefusal):
                job_integration.record(self.job, 'job-a', candidate=verdict['head_object'],
                    target={'commit': verdict['head_object'], 'tree': verdict['tree_object']},
                    actor={'participant': native.OWNER, 'principal': 'owner'}, operations=self.ops, control=self.control,
                    adapter=GitProofAdapter(self.control, repository=repository))
        self.assertIsNone(job_integration.receipt_of(self.job, 'job-a'))

    def test_committed_owner_disposition_wins_race_and_replays_unchanged(self):
        from baton_v12.job_manager import job_integration, owner_phase_start
        verdict = self.completed_review('accepted')
        self.reconnect()
        original = owner_phase_start.request
        receipts = []
        def racing(*args, **kw):
            receipts.append(job_integration.decline(self.job, 'job-a', candidate=verdict['head_object'],
                reason='Keep this candidate historical', actor={'participant': native.OWNER, 'principal': 'owner'},
                operations=self.ops, control=self.control))
            return original(*args, **kw)
        with mock.patch.object(owner_phase_start, 'request', side_effect=racing):
            with self.assertRaisesRegex(ContractRefusal, 'final owner integration disposition'):
                self.select('review', 'loses-disposition-race')
        self.assertEqual(job_integration.declined_of(self.job, 'job-a'), receipts[0])
        self.assertEqual(owner_phase_start.pending(self.job, 'job-a'), [])
        self.assertEqual(owner_phase_start.selections(self.job, 'job-a'), [])
        from baton_v12.worker_manager import review_cycles
        self.assertEqual(review_cycles.integration_checkpoint(self.control, verdict['line_id'])['verdict_id'], verdict['verdict_id'])


    def test_settled_publication_fault_recovers_retained_head_on_same_job(self):
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.job_manager import sweep, submission
        from baton_v12.worker_manager import attempts, frozen_output_of, review_cycles
        from tools import stopped_settlement
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        original = self.only_attempt(self.ops, 'implementation')
        noisy = "print('project binding verification')\n"
        self.assertEqual(self.turn(self.control, 'implementation', original,
                                   self.mounted(self.ops, 'implementation', original),
                                   edits={'harness.py': noisy, 'big.txt': 'x' * (1048576 + 4096)}), 1)
        self.engine.stopped = True
        for _ in range(6):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertIsNone(frozen_output_of(self.control, original))
        self.assertEqual(self.states(self.job, self.ops)['review'], 'blocked')
        writer = review_cycles.writer_for_attempt(self.control, attempt_id=original,
                    generation=attempts.assignment_of(self.control, original)['generation'])
        line = review_cycles.line_of(self.control, writer['line_id'])
        profile = self.worker_of(self.ops, 'implementation').stage.deployment.profile
        # Supported installed removal, with only the daemon and credentials
        # replaced at their normal composition boundaries.
        self.ops.close()
        def compose(configuration, jobs, control):
            return stage_execution.operations_from(configuration, jobs, control, engine_run=self.engine,
                credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        with mock.patch.object(stopped_settlement, '_composed', side_effect=compose):
            out = io.StringIO()
            self.assertEqual(job_manager.main(['settlement-preview', '--instance', self.places['instance'], '--job', 'job-a',
                '--attempt', original], clock=lambda: fixtures.NOW, stream=out), 0, out.getvalue())
            previewed = json.loads(out.getvalue())
            out = io.StringIO()
            self.assertEqual(job_manager.main(['settlement-remove', '--instance', self.places['instance'], '--job', 'job-a',
                '--attempt', original, '--digest', previewed['digest'], '--reason', 'settled publication output fault'],
                clock=lambda: fixtures.NOW, stream=out), 0, out.getvalue())
        self.reconnect()
        for _ in range(3):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.ops.close()
        # 06R: once Docker answered the runtime gone, the faulted turn's files
        # are Baton's commit; that is the retained head.
        head = profile.head_of(line['line_path'])
        before = attempts.attempt_runtime_of(self.control, original)
        import subprocess
        clone = Path(self.root, 'prepared-correction')
        def git(*args):
            done = subprocess.run(['git', *args], capture_output=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout
        # 06R: the retained head lives in Baton's line repository.
        git('clone', '--no-hardlinks', '--', review_cycles.line_git(line['line_path']), str(clone))
        (clone / '.git/info/attributes').write_text('big.txt binary\n')
        (clone / 'big.txt').unlink()
        (clone / 'harness.py').write_text("print('project binding verified')\n")
        correction = Path(self.root, 'prepared-correction.patch')
        correction.write_bytes(git('-C', str(clone), 'diff', '--binary', head))
        evidence = Path(self.root, 'evidence-reference.txt')
        evidence.write_text('Original required verification passed; the oversized file remains in the retained original Git head.\n')
        selected = dict(attempt_id=original, base=self.base, head=head,
                        correction={'path': str(correction), 'digest': digest_of_bytes(correction.read_bytes())})
        descriptor = Path(self.root, 'candidate.json')
        descriptor.write_text(json.dumps(selected))
        argv = ['start-phase', '--instance', self.places['instance'], '--job', 'job-a', '--phase', 'implementation',
                '--request-id', 'recover-smaller', '--candidate', str(descriptor), '--evidence',
                json.dumps({'path': str(evidence), 'digest': digest_of_bytes(evidence.read_bytes())}),
                '--body', 'Apply the prepared smaller correction and keep bulky logs outside the proposal.']
        out = io.StringIO()
        self.assertEqual(job_manager.main(argv, clock=lambda: fixtures.NOW, stream=out), 0)
        selected = json.loads(out.getvalue())
        self.assertEqual(attempts.attempt_runtime_of(self.control, original), before)
        self.assertIsNone(frozen_output_of(self.control, original))
        self.engine.stopped = False
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        attempt = selected['attempt_id']
        self.assertEqual(self.only_attempt(self.ops, 'implementation'), attempt)
        provider = self.provider
        def correcting(*args, **kw):
            run = provider(*args, **kw)
            def apply(argv, **options):
                import claude_agent
                if argv[0] == claude_agent.PROVIDER_PROGRAM:
                    done = subprocess.run(['git', 'apply', '--binary', '-'], cwd=options['cwd'], input=correction.read_bytes(), capture_output=True)
                    self.assertEqual(done.returncode, 0, done.stderr)
                return run(argv, **options)
            return apply
        with mock.patch.object(self, 'provider', side_effect=correcting):
            self.assertEqual(self.turn(self.control, 'implementation', attempt, self.mounted(self.ops, 'implementation', attempt)), 0)
        self.drive(self.job, self.ops, 'implementation', 'completed')
        self.drive(self.job, self.ops, 'review', 'waiting')
        review = self.only_attempt(self.ops, 'review')
        attachment = review_cycles.review_for_attempt(self.control, attempt_id=review,
                    generation=attempts.assignment_of(self.control, review)['generation'])
        checkpoint = review_cycles.checkpoint_of(self.control, attachment['checkpoint_id'])
        corrected = review_cycles.writer_for_attempt(self.control, attempt_id=attempt,
                    generation=attempts.assignment_of(self.control, attempt)['generation'])
        self.assertEqual(checkpoint['writer_id'], corrected['writer_id'])
        self.assertNotEqual(checkpoint['evidence']['head'], head)
        self.assertEqual(len(submission.job_rows(self.job)), 1)
        self.assertIsNone(frozen_output_of(self.control, original))

    def failed_after_checkpoint(self):
        from baton_v12.job_manager import sweep, scheduler
        from baton_v12.worker_manager import attempts, review_cycles, frozen_output_of
        old = self.completed_review('accepted')
        selected = self.select(operation='second-producer')
        self.engine.stopped = False
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        attempt = selected['attempt_id']
        self.assertEqual(self.turn(self.control, 'implementation', attempt,
            self.mounted(self.ops, 'implementation', attempt), edits={'harness.py': "raise SystemExit(7)\n"}), 0)
        for _ in range(12):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertEqual(frozen_output_of(self.control, attempt)['disposition'], 'unable')
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['execution_runtime'], 'destroyed')
        self.assertEqual(scheduler.allocation_of(self.job, attempt)['allocation_state'], 'released')
        writer = review_cycles.writer_for_attempt(self.control, attempt_id=attempt,
            generation=attempts.assignment_of(self.control, attempt)['generation'])
        line = review_cycles.line_of(self.control, writer['line_id'])
        self.ops.close()
        return old, attempt, line

    def test_failed_input_replays_original_refusal_and_preserves_both_heads(self):
        from baton_v12.job_manager import owner_phase_start, job_integration
        from baton_v12.worker_manager import review_cycles, implementation_recovery
        from baton_v12.checkpoint_profiles import ProfileRefusal
        from tools import owner_phase_start as cli
        old, producer, line = self.failed_after_checkpoint()
        checkpoint = review_cycles.checkpoint_of(self.control, old['checkpoint_id'])
        verdict = review_cycles.verdict_of(self.control, old['verdict_id'])
        profile = stage_execution._profile_of(self.composed_document(line_declared_base=self.base), None)
        failed_head = profile.head_of(line['line_path'])
        self.assertNotEqual(failed_head, checkpoint['evidence']['head'])
        # Reproduce the predecessor refusal at the real checkpoint validator;
        # only the new recovery composition is disabled for this first request.
        with mock.patch.object(cli, '_failed_input', return_value=None):
            with self.assertRaises(ProfileRefusal):
                self.select(operation='recover-failure')
        original = owner_phase_start.pending(self.job, self.JOB_ID)[0]
        selected = self.select(operation='recover-failure')
        recovered = selected['recovery_input']
        self.assertEqual(selected['attempt_id'], original['attempt_id'])
        self.assertEqual(recovered['failure']['attempt_id'], producer)
        self.assertEqual(recovered['evidence']['head'], failed_head)
        self.assertEqual(recovered['historical_checkpoint'], checkpoint)
        self.assertEqual(recovered['failure']['verification']['status'], 7)
        self.assertEqual(review_cycles.verdict_of(self.control, old['verdict_id']), verdict)
        self.assertIsNone(review_cycles.integration_checkpoint(self.control, line['line_id']))
        with self.assertRaises(ContractRefusal):
            self.select('review', operation='premature-review')
        self.assertEqual(self.select(operation='recover-failure'), selected)
        self.engine.stopped = False
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(profile.head_of(line['line_path']), failed_head)
        self.assertEqual(self.turn(self.control, 'implementation', selected['attempt_id'],
            self.mounted(self.ops, 'implementation', selected['attempt_id']), edits={'harness.py': "print('corrected')\n"}), 0)
        self.drive(self.job, self.ops, 'review', 'waiting')
        self.finish_review(self.only_attempt(self.ops, 'review'), 'accepted')
        current = review_cycles.integration_checkpoint(self.control, line['line_id'])
        self.assertNotEqual(current['checkpoint_id'], old['checkpoint_id'])
        profile.validate(line['line_path'], recovered['evidence'])
        profile.validate(line['line_path'], checkpoint['evidence'])
        self.assertEqual(review_cycles.verdict_of(self.control, old['verdict_id']), verdict)
        self.assertEqual(implementation_recovery.of_operation(self.control, selected['operation_id'], selection=selected), recovered)
        self.ops.close()
        self.assertEqual(self.select(operation='recover-failure'), selected)

    def test_failed_input_recovery_keeps_the_original_captured_head_after_later_edits(self):
        """06O rule C/F: the failed turn's input is the head Baton captured for
        it. Tracked and untracked edits made in the
        workspace afterwards are never captured again: recovery takes the
        original head and Baton's repository gains no second commit."""
        from baton_v12.worker_manager import review_cycles
        from baton_v12.checkpoint_profiles import ProfileRefusal
        from tools import owner_phase_start as cli
        _old, producer, line = self.failed_after_checkpoint()
        profile = stage_execution._profile_of(self.composed_document(line_declared_base=self.base), None)
        failed_head = profile.head_of(line['line_path'])
        baton_line = review_cycles.line_git(line['line_path'])

        def commits():
            import subprocess
            return subprocess.run(['git', '-C', baton_line, 'rev-list', '--all', '--count'],
                                  capture_output=True, text=True, timeout=30).stdout.strip()
        before = commits()
        for name, body in [('scratch.txt', 'untracked'), ('harness.py', 'dirty')]:
            Path(line['line_path'], name).write_text(body)
        with mock.patch.object(cli, '_failed_input', return_value=None):
            with self.assertRaises(ProfileRefusal):
                self.select(operation='recover-failure')
        selected = self.select(operation='recover-failure')
        self.assertEqual(selected['recovery_input']['evidence']['head'], failed_head)
        self.assertEqual(profile.head_of(line['line_path']), failed_head)
        self.assertEqual(commits(), before, "a later edit became a second commit")

    def test_failed_input_custody_refusals_leave_one_pending_intent_and_no_launch(self):
        from baton_v12.job_manager import failure_analysis, owner_phase_start
        from baton_v12.worker_manager import implementation_recovery, answered_recovery
        from baton_v12.checkpoint_profiles import ProfileRefusal
        old, producer, line = self.failed_after_checkpoint()
        launches = len(self.engine.starts)
        failure = failure_analysis.classified_failure(self.control, producer)
        for key, value in [('authority_uuid', 'foreign'), ('work_id', 'foreign'), ('attempt_id', 'foreign'), ('generation', failure['generation'] + 1)]:
            with self.subTest(foreign=key), mock.patch.object(failure_analysis, 'classified_failure', return_value=dict(failure, **{key: value})):
                with self.assertRaises(ContractRefusal):
                    self.select(operation='custody-negatives')
        # 06O rule C/F: a later tracked or untracked edit is not input -- the
        # recovery input stays the head Baton captured for the failed turn
        # (test_failed_input_recovery_keeps_the_original_captured_head_after_
        # later_edits). The sealed protocol output is still evidence: an
        # unsealed file added there refuses.
        ignored = Path(line['line_path'], 'proposal', 'foreign.txt')
        ignored.write_text('unsealed extra')
        with self.assertRaises(ContractRefusal):
            self.select(operation='custody-negatives')
        ignored.unlink()
        token = answered_recovery.unable_workspace_token(self.control, producer)
        with mock.patch.object(answered_recovery, 'unable_workspace_token', return_value=dict(token, returned=False)):
            with self.assertRaises(ContractRefusal):
                self.select(operation='custody-negatives')
        pending = owner_phase_start.pending(self.job, self.JOB_ID)
        self.assertEqual(len(pending), 1)
        self.assertIsNone(implementation_recovery.current(self.control, line))
        self.assertEqual(len(self.engine.starts), launches)
        result = self.select(operation='custody-negatives')
        self.assertEqual(result['attempt_id'], pending[0]['attempt_id'])
        self.assertEqual(len(self.engine.starts), launches)

    def test_revoked_start_grant_after_routing_blocks_failed_input_admission(self):
        from baton_v12.job_manager import owner_phase_start
        self.failed_after_checkpoint()
        admit = owner_phase_start.admit
        def revoke_before_admission(store, custody, authority, selection):
            authority.revoke_capability(native.OWNER, 'start-phase', scope=authority.project_work(self.work)['scope'])
            return admit(store, custody, authority, selection)
        launches = len(self.engine.starts)
        with mock.patch.object(owner_phase_start, 'admit', side_effect=revoke_before_admission):
            with self.assertRaisesRegex(ContractRefusal, 'authority'):
                self.select(operation='revoked-after-route')
        self.assertEqual(len(owner_phase_start.pending(self.job, self.JOB_ID)), 1)
        self.assertEqual(len(self.engine.starts), launches)
        with Authority.open(self.authority_path) as authority:
            authority.grant_capability(native.OWNER, 'start-phase', scope=authority.project_work(self.work)['scope'])
        receipt = self.select(operation='revoked-after-route')
        self.assertEqual(self.select(operation='revoked-after-route'), receipt)

    def _admitted(self, operation):
        """02R: an owner Start that must be admitted; a refusal is the defect."""
        from baton_v12.checkpoint_profiles import ProfileRefusal
        try:
            return self.select(operation=operation)
        except (ContractRefusal, ProfileRefusal) as refusal:
            self.fail('implementation start-phase refused: ' + str(refusal))

    def _settled_verification_failure_restarts(self, legacy):
        from baton_v12.worker_manager import intake, review_cycles
        old, producer, line = self.failed_after_checkpoint()
        policy = self.composed_document(line_declared_base=self.base)['retention_policy_digest']
        before = review_cycles._recovery_exclusion(self.control, producer, policy, 'probe')
        from contextlib import nullcontext
        with mock.patch.object(intake, '_confirming', side_effect=lambda settled: settled, create=True) if legacy \
                else nullcontext():
            self.settle_exact(producer, phase='implementation', operation='settle-failed')
        proof = intake.owner_start_cleanup_of(self.control, attempt_id=producer)
        self.assertIsNotNone(proof)
        self.assertEqual(proof.get('confirms'), None if legacy else 'committed-removal')
        selected = self._admitted('recover-after-settle')
        self.assertEqual(selected['recovery_input']['failure']['attempt_id'], producer)
        # The collapsed answer is the same removal the ordinary release committed.
        self.assertEqual(selected['recovery_input']['settlement'], before)
        self.assertEqual(self.select(operation='recover-after-settle'), selected)

    def test_settled_verification_failure_admits_implementation_start(self):
        self._settled_verification_failure_restarts(legacy=False)

    def test_legacy_settlement_without_marker_admits_implementation_start(self):
        self._settled_verification_failure_restarts(legacy=True)

    def unable_after_commits(self):
        """02R live 028: the producer committed work, then declared unable."""
        import subprocess
        import claude_agent
        from baton_v12.job_manager import sweep, scheduler
        from baton_v12.worker_manager import attempts, review_cycles, frozen_output_of
        old = self.completed_review('accepted')
        selected = self.select(operation='second-producer')
        self.engine.stopped = False
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        attempt = selected['attempt_id']
        write = self.write_provider_response
        def unable(cwd, edits):
            write(cwd, edits)
            for message in ('first unverified step', 'second unverified step'):
                with open(os.path.join(cwd, 'notes.txt'), 'a') as notes:
                    notes.write(message + '\n')
                for argv in (['add', '--all'], ['-c', 'user.name=fixture', '-c', 'user.email=fixture@invalid',
                                                 '-c', 'commit.gpgsign=false', 'commit', '--quiet', '--no-verify', '-m', message]):
                    done = subprocess.run(['git', '-C', cwd, *argv], capture_output=True, timeout=30)
                    self.assertEqual(done.returncode, 0, done.stderr)
            channel = claude_agent.worker_response
            path = Path(channel.ROOT, channel.NAME)
            response = json.loads(path.read_text())
            response.update(outcome='unable', body={'category': 'other', 'reason': 'cannot finish', 'step': 'fixture', 'test_ids': []}, attachments=[])
            path.write_text(json.dumps(response))
        with mock.patch.object(self, 'write_provider_response', side_effect=unable):
            self.turn(self.control, 'implementation', attempt, self.mounted(self.ops, 'implementation', attempt),
                      edits={'harness.py': "print('unverified work')\n"})
        for _ in range(12):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertEqual(frozen_output_of(self.control, attempt)['disposition'], 'unable')
        self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['execution_runtime'], 'destroyed')
        writer = review_cycles.writer_for_attempt(self.control, attempt_id=attempt,
            generation=attempts.assignment_of(self.control, attempt)['generation'])
        line = review_cycles.line_of(self.control, writer['line_id'])
        checkpoint = review_cycles.checkpoint_of(self.control, line['current_checkpoint_id'])
        self.ops.close()
        if scheduler.allocation_of(self.job, attempt)['allocation_state'] != 'released':
            self.settle_exact(attempt, phase='implementation', operation='settle-unable')
        profile = stage_execution._profile_of(self.composed_document(line_declared_base=self.base), None)
        head = profile.head_of(line['line_path'])
        self.assertNotEqual(head, checkpoint['evidence']['head'])
        return attempt, line, checkpoint, profile, head

    def test_unable_after_commits_restarts_implementation_at_checkpoint(self):
        import subprocess
        from baton_v12.worker_manager import review_cycles
        attempt, line, checkpoint, profile, head = self.unable_after_commits()
        selected = self._admitted('restart-after-unable')
        self.assertNotIn('recovery_input', selected)
        self.assertEqual(profile.head_of(line['line_path']), checkpoint['evidence']['head'])
        profile.validate(line['line_path'], checkpoint['evidence'], current=True)
        reference = 'refs/baton/checkpoints/prior-' + attempt + '/1'
        held = subprocess.run(['git', '-C', review_cycles.line_git(line['line_path']), 'rev-parse', '--verify', reference + '^{commit}'],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(held.stdout.strip(), head)
        self.assertEqual(self.select(operation='restart-after-unable'), selected)

    def test_unable_after_commits_retains_batons_head_once(self):
        import subprocess
        from baton_v12.worker_manager import review_cycles
        from baton_v12.checkpoint_profiles import ProfileRefusal
        attempt, line, checkpoint, profile, head = self.unable_after_commits()
        reference = 'refs/baton/checkpoints/prior-' + attempt + '/1'
        def git(*argv):
            # 06R: Baton's own line repository, the one host Git may open.
            done = subprocess.run(['git', '-C', review_cycles.line_git(line['line_path']), *argv], capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.strip()
        self.assertEqual(profile.head_of(line['line_path']), head)
        # 06R (SEC-7): only Baton writes its line repository, and a capture
        # rebuilds its worktree from the workspace files, so there is no
        # worker-made head or dirty line left to refuse; the retention is
        # still exactly once.
        self.assertEqual(git('for-each-ref', reference), '')
        # The exact head is admitted and retained.
        self._admitted('unable-negatives')
        self.assertEqual(profile.head_of(line['line_path']), checkpoint['evidence']['head'])
        self.assertEqual(git('rev-parse', reference), head)

    def test_failed_input_restart_cuts_converge_on_one_successor(self):
        from baton_v12.job_manager import owner_phase_start
        from baton_v12.worker_manager import implementation_recovery
        from tools import owner_phase_start as cli
        old, producer, line = self.failed_after_checkpoint()
        original = cli.custody.prepare
        with mock.patch.object(cli.custody, 'prepare', side_effect=RuntimeError('after retention')):
            with self.assertRaises(RuntimeError):
                self.select(operation='lost-reply')
        pending = owner_phase_start.pending(self.job, self.JOB_ID)[0]
        bound = implementation_recovery.of_operation(self.control, pending['operation_id'], selection=pending)
        self.assertIsNotNone(bound)
        def custody_cut(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError('after custody preparation')
        with mock.patch.object(cli.custody, 'prepare', side_effect=custody_cut):
            with self.assertRaises(RuntimeError):
                self.select(operation='lost-reply')
        with mock.patch.object(owner_phase_start, 'admit', side_effect=RuntimeError('after Authority routing')):
            with self.assertRaises(RuntimeError):
                self.select(operation='lost-reply')
        original_admit = owner_phase_start.admit
        def admission_cut(*args, **kwargs):
            original_admit(*args, **kwargs)
            raise RuntimeError('after admission')
        with mock.patch.object(owner_phase_start, 'admit', side_effect=admission_cut):
            with self.assertRaises(RuntimeError):
                self.select(operation='lost-reply')
        selected = self.select(operation='lost-reply')
        self.assertEqual(selected['attempt_id'], pending['attempt_id'])
        self.assertEqual(selected['recovery_input'], bound)
        self.assertEqual(len(episodes.episodes_of(self.job, 'job-a/implementation')), 3)
        self.assertEqual(len(episodes.episodes_of(self.job, 'job-a/review')), 3)
        with self.assertRaises(ContractRefusal):
            self.select(operation='lost-reply', body='changed')
        self.engine.stopped = False
        launches = len(self.engine.starts)
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(len(self.engine.starts), launches + 1)
        self.ops.close()
        self.assertEqual(self.select(operation='lost-reply'), selected)
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        self.assertEqual(len(self.engine.starts), launches + 1)

    def test_failed_input_pending_expiry_and_cancellation_precede_retention(self):
        from baton_v12.job_manager import cancellation, owner_phase_start
        from baton_v12.worker_manager import implementation_recovery
        from baton_v12.checkpoint_profiles import ProfileRefusal
        from tools import owner_phase_start as cli
        _, _, line = self.failed_after_checkpoint()
        with mock.patch.object(cli, '_failed_input', return_value=None), self.assertRaises(ProfileRefusal):
            self.select(operation='pending-failure')
        launches = len(self.engine.starts)
        with mock.patch.object(cli, '_failed_input', side_effect=AssertionError('expired input reached retention')):
            with self.assertRaises(ContractRefusal):
                cli.start(self.places['instance'], job_id=self.JOB_ID, phase='implementation', operation_id='pending-failure',
                    clock=lambda: '2026-09-03T00:00:00.000Z')
        cancellation.request(self.job, job_id=self.JOB_ID, reason='cancel pending recovery')
        with mock.patch.object(cli, '_failed_input', side_effect=AssertionError('cancelled input reached retention')):
            with self.assertRaises(ContractRefusal):
                self.select(operation='pending-failure')
        # Work 039: the cancellation retires the unadmitted Start; it is no longer pending.
        self.assertEqual(owner_phase_start.pending(self.job, self.JOB_ID), [])
        from baton_v12.job_manager import start_withdrawal
        self.assertEqual([one['state'] for one in start_withdrawal.views(self.job, self.JOB_ID)], ['admitted', 'retired-by-cancellation'])
        self.assertIsNone(implementation_recovery.current(self.control, line))
        self.assertEqual(len(self.engine.starts), launches)

    def test_recovered_implementation_fails_again_without_inheriting_eligibility(self):
        from baton_v12.job_manager import sweep, job_integration
        from baton_v12.worker_manager import review_cycles
        old, producer, line = self.failed_after_checkpoint()
        first = self.select(operation='first-recovery')
        self.engine.stopped = False
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        with self.assertRaises(ContractRefusal):
            job_integration.accepted_candidate(self.job, self.JOB_ID, self.ops, self.control)
        self.assertEqual(self.turn(self.control, 'implementation', first['attempt_id'],
            self.mounted(self.ops, 'implementation', first['attempt_id']), edits={'harness.py': 'raise SystemExit(9)\n'}), 0)
        for _ in range(12):
            sweep(self.job, self.ops, now=fixtures.NOW)
        self.assertIsNone(review_cycles.integration_checkpoint(self.control, line['line_id']))
        self.ops.close()
        with self.assertRaises(ContractRefusal):
            self.select('review', 'failed-again-review')
        second = self.select(operation='second-recovery')
        self.assertEqual(second['recovery_input']['failure']['attempt_id'], first['attempt_id'])
        self.assertEqual(second['recovery_input']['failure']['verification']['status'], 9)
        self.assertEqual(first['recovery_input']['failure']['verification']['status'], 7)
        self.assertEqual(second['recovery_input']['checkpoint_id'], old['checkpoint_id'])
        profile = stage_execution._profile_of(self.composed_document(line_declared_base=self.base), None)
        for record in (first['recovery_input'], second['recovery_input']):
            profile.validate(line['line_path'], record['evidence'])
        self.assertEqual(self.select(operation='first-recovery'), first)

    def test_failed_input_equal_and_different_contenders_never_duplicate_admission(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from tools import owner_phase_start as cli
        from baton_v12.worker_manager.workspaces import ManagerActive
        _, _, line = self.failed_after_checkpoint()
        def race(operations):
            barrier = Barrier(2)
            def invoke(operation):
                barrier.wait(timeout=10)
                try:
                    return cli._start(self.places['instance'], job_id=self.JOB_ID, phase='implementation',
                        operation_id=operation, clock=lambda: fixtures.NOW)
                except (ManagerActive, ContractRefusal) as error:
                    return type(error).__name__
            with ThreadPoolExecutor(2) as pool:
                return list(pool.map(invoke, operations))
        results = race(['race-recovery', 'race-recovery'])
        winner = next(value for value in results if isinstance(value, dict))
        self.assertEqual(self.select(operation='race-recovery'), winner)
        results = race(['race-recovery', 'different-recovery'])
        # The original operation replays. The other cannot claim the typed
        # input reserved for the first successor before it has produced output.
        self.assertEqual(results[0], winner)
        self.assertFalse(isinstance(results[1], dict))
        self.assertEqual(len(episodes.episodes_of(self.job, 'job-a/implementation')), 3)
        self.assertEqual(len(episodes.episodes_of(self.job, 'job-a/review')), 3)

    def test_concurrent_installed_callers_replay_after_restart_and_second_start_is_fresh(self):
        import subprocess
        import sys
        from baton_v12.job_manager import JobStore, owner_phase_start
        code = "from tools import job_manager; from tests.job_manager import fixtures; import sys; raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))"
        args = [sys.executable, '-B', '-c', code, 'start-phase', '--instance', self.places['instance'],
                '--job', 'job-a', '--phase', 'implementation', '--request-id', 'concurrent']
        from baton_v12.worker_manager import workspaces
        while (guard := workspaces.held_manager_instance(self.config['workspace_storage'])) is not None:
            guard.release()
        children = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        results = [child.communicate(timeout=30) for child in children]
        answers = []
        for child, (out, err) in zip(children, results):
            self.assertEqual(child.returncode, 0, err)
            answers.append(json.loads(out))
        self.assertEqual(answers[0], answers[1])
        original = answers[0]
        with JobStore.open(self.job_path, authority_uuid=self.config['authority_uuid'], incarnation='restarted-reader', clock=lambda: fixtures.NOW) as reopened:
            self.assertEqual(owner_phase_start.selections(reopened, 'job-a'), [original])
        self.assertEqual(self.select(operation='concurrent'), original)
        second = self.select(operation='deliberate-second')
        self.assertNotEqual(second['attempt_id'], original['attempt_id'])
        self.assertEqual((second['job_id'], second['work_id']), (original['job_id'], original['work_id']))
        self.assertEqual(self.select(operation='concurrent'), original)
        self.assertEqual(job_control.rounds_used_in(self.job._connection, 'job-a'), 0)
        self.assertEqual(len(self.engine.starts), 0)

    def test_expiry_cancellation_changed_replay_and_legacy_read(self):
        from baton_v12.job_manager import JobStore, cancellation, owner_phase_start, submission
        before = submission.job_rows(self.job)
        with JobStore.open_readonly(self.job_path, authority_uuid=self.config['authority_uuid'], incarnation='old-reader', clock=lambda: fixtures.NOW) as legacy:
            self.assertEqual(owner_phase_start.selections(legacy, 'job-a'), [])
            self.assertEqual(submission.job_rows(legacy), before)
        selected = self.select()
        with self.assertRaises(ContractRefusal):
            self.select(body='changed replay')
        # A committed replay precedes the deadline gate, while a new invocation
        # on the same expired Job refuses without an extra episode or launch.
        from tools import owner_phase_start as command
        later = '2026-09-03T00:00:00.000Z'
        self.assertEqual(command.start(self.places['instance'], job_id='job-a', phase='implementation', operation_id='first', clock=lambda: later), selected)
        with self.assertRaises(ContractRefusal):
            command.start(self.places['instance'], job_id='job-a', phase='implementation', operation_id='expired', clock=lambda: later)
        self.assertEqual(len(owner_phase_start.selections(self.job, 'job-a')), 1)
        self.assertEqual(submission.job_rows(self.job), before)
        self.assertEqual(len(self.engine.starts), 0)
        cancellation.request(self.job, job_id='job-a', reason='owner cancellation')
        with self.assertRaises(ContractRefusal):
            self.select(operation='cancelled')
        self.assertEqual(self.select(), selected)


class InstalledFieldShape(unittest.TestCase):
    def test_project_binding_failure_preserves_approval_and_recovers_original_job(self):
        """Real creation, publication decision, rejected project binding and Start.

        The fault is the bootstrap's actual closed Job binding validator,
        not a substituted exception or hand-written approval/result row.
        """
        import subprocess
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.job_manager import creation, manager, publication_recovery, submission
        from baton_v12.worker_manager import attempts, frozen_output_of, review_cycles
        from tests.job_manager import test_publication_recovery_execution as field
        from tools import bootstrap, owner_phase_start, stopped_settlement

        case = field.TheConnectedRecoveryFromARealPooledProducer()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.enterContext(mock.patch.dict(os.environ, {'XDG_STATE_HOME': str(Path(case.root, 'local-state'))}))
        # The shared recovery fixture already installs the selector and catalog.
        from tests.job_manager.project_fixture import PROJECT
        # Select finite heavy-native limits through the ordinary create CLI.
        created = case.created
        def create():
            cli = case.cli
            def selected(*args, **kw):
                if 'create' in args:
                    args += ('--project', PROJECT, '--control-profile', job_control.HEAVY_NATIVE_HANDOFF_PROFILE, '--provider-turn-seconds', '7200')
                with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW):
                    return cli(*args, **kw)
            with mock.patch.object(case, 'cli', side_effect=selected):
                return created()
        with mock.patch.object(case, 'created', side_effect=create):
            job_id = case.failed_at_publication()
        original = case.attempt
        self.assertIsNone(frozen_output_of(case.control, original))
        case.operations.close()
        read = case.inspected(job_id)
        self.assertTrue(read['eligible'], read['holds'])
        # Reproduce the c01db50b project-binding boundary: catalog ownership
        # exists, but bootstrap's closed execution binding cannot carry a
        # candidate's project_uuid field. The approval is durable before this
        # real binding refusal. No recovery Job is submitted.
        inputs = Path(case.places['install_inputs'])
        document = json.loads(inputs.read_text())
        for row in document['jobs']:
            if row['job_id'] == job_id:
                row['project_uuid'] = '00000000-0000-4000-8000-000000000001'
        inputs.write_text(json.dumps(document))
        try:
            code, result = case.decided(job_id, read, decision='oversized-approval')
            self.assertNotEqual(code, 0, result)
        except bootstrap.BootstrapRefusal as refused:
            self.assertIn('project_uuid', str(refused))
        approval = publication_recovery.decision_of(case.jobs, 'oversized-approval')
        self.assertEqual(approval['disposition'], publication_recovery.APPROVED)
        self.assertIsNone(publication_recovery.admission_of(case.jobs, 'oversized-approval'))
        self.assertEqual(len(submission.job_rows(case.jobs)), 1)
        places = instance.layout(case.state)
        Path(places['destination']).chmod(0o700)
        Path(places['distro']).mkdir(exist_ok=True)
        Path(places['command']).write_text('fixture installed source entry point\n')
        instance.publish(places['instance'], instance.emit(case.state, authority_uuid=case.config['authority_uuid'],
                         identity={'fixture': True}, runtime=instance.manifest(places['distro']), now=1))
        # Let the actual manager reconcile the removal's capacity settlement.
        case.restarted(same_engine=True)
        for _ in range(2):
            manager.sweep(case.jobs, case.operations, now=case.now)
        case.operations.close()
        writer, line = case.line()
        head = read['producer']['head']
        clone = Path(case.root, 'prepared-small')
        def git(*args):
            done = subprocess.run(['git', *args], capture_output=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout
        # 06R: the retained head lives in Baton's line repository.
        git('clone', '--no-hardlinks', '--', review_cycles.line_git(line['line_path']), str(clone))
        (clone / '.git/info/attributes').write_text('big.txt binary\n')
        (clone / 'big.txt').unlink()
        (clone / 'harness.py').write_text("print('project binding correction verified')\n")
        patch = Path(case.root, 'small.patch')
        patch.write_bytes(git('-C', str(clone), 'diff', '--binary', head))
        note = Path(case.root, 'evidence.txt')
        note.write_text('Original overflow and successful verification are retained with the failed producer; publication approval remains historical.\n')
        candidate = Path(case.root, 'candidate.json')
        candidate.write_text(json.dumps({'attempt_id': original, 'base': case.base, 'head': head,
            'correction': {'path': str(patch), 'digest': digest_of_bytes(patch.read_bytes())}}))
        args = ['start-phase', '--instance', places['instance'], '--job', job_id, '--phase', 'implementation',
                '--request-id', 'small-correction', '--candidate', str(candidate), '--evidence',
                json.dumps({'path': str(note), 'digest': digest_of_bytes(note.read_bytes())})]
        out = io.StringIO()
        self.assertEqual(job_manager.main(args, clock=lambda: case.now, stream=out), 0)
        selected = json.loads(out.getvalue())
        self.assertEqual(selected['work_id'], approval['work_id'])
        self.assertEqual(publication_recovery.decision_of(case.jobs, 'oversized-approval'), approval)
        self.assertIsNone(publication_recovery.admission_of(case.jobs, 'oversized-approval'))
        self.assertIsNone(frozen_output_of(case.control, original))
        case.engine.stopped = False
        case.restarted(same_engine=True)
        case.drive(case.jobs, case.operations, 'implementation', 'waiting')
        stage = case.stage_of(job_id, 'implementation')
        self.assertEqual(stage['attempt_id'], selected['attempt_id'])
        provider = case.provider
        def correcting(*args, **kw):
            run = provider(*args, **kw)
            def apply(argv, **options):
                import claude_agent
                if argv[0] == claude_agent.PROVIDER_PROGRAM:
                    done = subprocess.run(['git', 'apply', '--binary', '-'], cwd=options['cwd'], input=patch.read_bytes(), capture_output=True)
                    self.assertEqual(done.returncode, 0, done.stderr)
                return run(argv, **options)
            return apply
        with mock.patch.object(case, 'provider', side_effect=correcting):
            self.assertEqual(case.producer_turn(stage), 0)
        case.drive(case.jobs, case.operations, 'implementation', 'completed')
        case.drive(case.jobs, case.operations, 'review', 'waiting')
        review = case.stage_of(job_id, 'review')
        attachment = review_cycles.review_for_attempt(case.control, attempt_id=review['attempt_id'],
                    generation=attempts.assignment_of(case.control, review['attempt_id'])['generation'])
        checkpoint = review_cycles.checkpoint_of(case.control, attachment['checkpoint_id'])
        corrected = review_cycles.writer_for_attempt(case.control, attempt_id=stage['attempt_id'],
                    generation=attempts.assignment_of(case.control, stage['attempt_id'])['generation'])
        self.assertEqual(checkpoint['writer_id'], corrected['writer_id'])
        self.assertNotEqual(checkpoint['evidence']['head'], head)
        self.assertEqual(len(submission.job_rows(case.jobs)), 1)
        self.assertEqual(publication_recovery.decision_of(case.jobs, 'oversized-approval'), approval)


class DependentOnUncertainReview(OwnerPhaseStart):
    """09V(review r2 1): a REAL dependent Job, `job-b`, submitted with this Run, its stage gated on the Run's
    review (`projection.gates_of`'s cross-Job gate). Only this class's own test runs here."""
    for _name in [one for one in dir(OwnerPhaseStart) if one.startswith('test_')]:
        locals()[_name] = None
    del _name

    def setUp(self):
        def with_dependent(store, given):
            if given is getattr(self, 'submission', None):
                producer = given['jobs'][0]['stages'][0]
                given = dict(given, jobs=[*given['jobs'], fixtures.job('job-b', stages=[
                    dict(producer, work_id=fixtures.WORK_C, depends_on=[{'job_id': self.JOB_ID, 'kind': 'review'}])])])
            return fixtures.admitted_submit(store, given)
        with mock.patch(__name__ + '.submit', side_effect=with_dependent):
            super().setUp()

    def test_09V_a_dependent_job_stays_waiting_after_the_uncertain_ending(self):
        """The uncertain ending settles the review attempt; the review stage is answered, never completed, so the
        dependent Job's gate stays closed and it is never allocated, until the owner acts."""
        from baton_v12.job_manager import native_handoffs, scheduler, status as projected_status, submission, sweep
        [waiting] = submission.stages_of(self.job, 'job-b')
        self.uncertain_review()
        self.reconnect()
        for _ in range(3):
            sweep(self.job, self.ops, now=fixtures.NOW)
        projected = next(one for one in projected_status(self.job, self.ops, observed_at=fixtures.NOW)['jobs'] if one['job_id'] == 'job-b')
        [gate] = [one for one in projected['stages'][0]['gates'] if one['stage_id'] == self.JOB_ID + '/review']
        self.assertEqual((gate['state'], gate['open']), (native_handoffs.ANSWERED_STATE, False))
        self.assertNotEqual(projected['stages'][0]['state'], 'completed')
        self.assertIsNone(scheduler.allocation_of(self.job, episodes.live_of(self.job, waiting['stage_id'])['attempt_id']))
        self.ops.close()


from tests.tools import test_design_approval as design_fixture


class DesignReviewRecovery(design_fixture.DedicatedDesignCase):
    def test_09V_an_uncertain_design_review_re_review_is_admitted_on_its_pinned_checkpoint(self):
        """09V(review r2 2): design-code/2's design review ends uncertain. Its re-review exit takes no candidate
        (the approval-followed review retries against its pinned design checkpoint). Run as printed with evidence that
        is no `baton.owner-verification/1` document for that checkpoint it is refused; with one it is admitted, pins
        that checkpoint and answers the item, and the approval gate is untouched."""
        from uuid import uuid4
        from contextlib import redirect_stdout
        from baton_v12 import command_line
        from baton_v12.job_manager import design_approval, review_uncertainty, sweep
        from tools import stack_command
        held = self.started_design()
        self.assertEqual(self.turn(held.control, 'design', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Design for review.\n', 'harness.py': "print('design')\n"}), 0)
        self.drive(held.job, held.composed, 'design-review', 'waiting')
        stage = self.job_id + '/design-review'
        review = episodes.live_of(held.job, stage)['attempt_id']
        report = {'review-report.json': json.dumps({'schema': 'baton.review-uncertainty/1', 'findings': 'Cannot verify one criterion.'})}
        self.assertEqual(self.turn(held.control, 'review', review, self.mounted(held.composed, 'review', review), edits=report), 0)
        for _ in range(6):
            sweep(held.job, held.composed, now=fixtures.NOW)
        [item] = review_uncertainty.items_of(held.job)
        self.assertEqual(item['state'], review_uncertainty.HELD)
        again = next(one for one in item['exits'] if one['label'] == 're-review with owner verification')
        self.assertNotIn('--candidate', again['command'])
        checkpoint = self.line(held)['current_checkpoint_id']
        from baton_v12.worker_manager import review_cycles
        evidence = review_cycles.checkpoint_of(held.control, checkpoint)['evidence']
        pinned = dict(attempt_id=held.attempt_id, base=evidence['base'], head=evidence['head'])
        held.composed.close()
        self.a = self.authority()
        self.a.grant_capability(native.OWNER, 'start-phase', scope=self.a.project_work(self.work)['scope'])
        words = list(again['command'])
        self.assertEqual(words[0], command_line.executable())

        def printed(document):
            verification = Path(self.root, str(uuid4()) + '.json')
            verification.write_text(json.dumps(document))
            fill = {'<fresh-uuid>': str(uuid4()), '<verification.json>': str(verification), '<reason>': 'Review again with the owner verification'}
            stream = io.StringIO()
            with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(stream):
                self.assertEqual(stack_command.main([fill.get(word, word) for word in words[1:]]), 0)
            return json.loads(stream.getvalue())
        # Evidence that is not a baton.owner-verification/1 document for the pinned design checkpoint is refused.
        with self.assertRaisesRegex(ContractRefusal, 'verification evidence'):
            printed({'checked': 'the criterion the reviewer could not verify'})
        self.assertEqual(episodes.live_of(held.job, stage)['attempt_id'], review)
        receipt = printed(dict(schema='baton.owner-verification/1', **pinned, argv=['true'], status=0, supplier='the owner',
                               context='the criterion the reviewer could not verify', report='verified'))
        self.assertEqual(set(receipt['opened']), {stage})
        self.assertIsNone(receipt['candidate'])
        self.assertEqual(receipt['design_input'], dict(checkpoint_id=checkpoint, producer=held.attempt_id))
        [item] = review_uncertainty.items_of(held.job)
        self.assertEqual((item['state'], item['answered_by']), (review_uncertainty.ANSWERED, receipt['operation_id']))
        self.assertIsNone(design_approval.continuation(held.job, self.job_id))

    def test_retry_before_launch_preserves_checkpoint_and_approval_gate(self):
        from baton_v12.job_manager import design_approval, scheduler
        from baton_v12.worker_manager import attempts
        from tools import single_worker, stack_command
        from contextlib import redirect_stdout
        held = self.started_design()
        self.assertEqual(self.turn(held.control, 'design', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Design for review.\n', 'harness.py': "print('design')\n"}), 0)
        actual = single_worker.layout_delivery
        def refuse_review(given, group):
            if given.get('launch_role') == 'review':
                raise ContractRefusal('policy', 'denied', 'fixture verifier-layout refusal')
            return actual(given, group)
        with mock.patch.object(single_worker, 'layout_delivery', side_effect=refuse_review):
            self.drive(held.job, held.composed, 'design-review', 'exceptional')
        stage = self.job_id + '/design-review'
        failed = episodes.live_of(held.job, stage)['attempt_id']
        binding = scheduler.allocation_of(held.job, failed)
        self.assertEqual(binding['release_reason'], 'launch-failed-before-runtime')
        self.assertTrue(attempts.provider_home_cessation_of(held.control, failed)['ended_before_start'])
        checkpoint = self.line(held)['current_checkpoint_id']
        others = {kind: episodes.episodes_of(held.job, self.job_id + '/' + kind)
                  for kind in ('design', 'implementation', 'review')}
        held.composed.close()
        self.a = self.authority()
        self.a.grant_capability(native.OWNER, 'start-phase', scope=self.a.project_work(self.work)['scope'])
        def retry():
            stream = io.StringIO()
            with redirect_stdout(stream):
                self.assertEqual(stack_command.main(installed(['manager', 'start-phase', '--instance', self.places['instance'],
                    '--job', self.job_id, '--phase', 'design-review', '--request-id', 'retry-layout'])), 0)
            return json.loads(stream.getvalue())
        with mock.patch.object(attempts, 'provider_home_cessation_of', return_value=None):
            with self.assertRaises(ContractRefusal):
                retry()
        self.assertEqual(episodes.live_of(held.job, stage)['attempt_id'], failed)
        from baton_v12.job_manager import owner_phase_start
        with mock.patch.object(owner_phase_start, 'admit', side_effect=RuntimeError('interrupted after routing')):
            with self.assertRaisesRegex(RuntimeError, 'interrupted after routing'):
                retry()
        self.assertEqual(episodes.live_of(held.job, stage)['attempt_id'], failed)
        receipt = retry()
        self.assertEqual(retry(), receipt)
        self.assertEqual(set(receipt['opened']), {stage})
        self.assertEqual(receipt['design_input'], dict(checkpoint_id=checkpoint, producer=held.attempt_id))
        self.reconnected(held)
        self.drive(held.job, held.composed, 'design-review', 'waiting')
        attempt = receipt['attempt_id']
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['worker_id'], binding['worker_id'])
        report = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted', findings='Checked the design.'))}
        self.assertEqual(self.turn(held.control, 'review', attempt, self.mounted(held.composed, 'review', attempt), edits=report), 0)
        self.drive(held.job, held.composed, 'design-review', 'completed')
        for kind, before in others.items():
            self.assertEqual(episodes.episodes_of(held.job, self.job_id + '/' + kind), before)
        self.assertIsNone(design_approval.continuation(held.job, self.job_id))
        # 084L (owner Round 11): ONE SHARED PRODUCER -- the implementation's binding is the design's; no code phase
        # ran (its episodes are unchanged above).
        self.assertEqual(scheduler.role_assignment(held.job, self.job_id, 'implementation'),
                         scheduler.role_assignment(held.job, self.job_id, 'design'))
        self.held = held
        self.actor = dict(authority_uuid=self.a.authority_uuid, participant=native.OWNER,
                          principal=self.a.principal_of(native.OWNER), uid=os.getuid())
        self.assertEqual(self.approve()['design']['checkpoint_id'], checkpoint)


class FailedCodeRecovery(design_fixture.DesignApprovalCase):
    def initial_configuration(self):
        given = super().initial_configuration()
        with Authority.open(self.authority_path) as authority:
            for index in range(6):
                role = 'implementation' if index < 3 else 'review'
                participant = 'baton.extra-' + str(index)
                principal = 'principal:extra-' + str(index)
                authority.bind_endpoint(participant, principal)
                authority.add_route_handler('impl' if role == 'implementation' else 'rview', participant)
                worker = self.worker(role, participant=participant, principal=principal)
                worker['worker_id'] = 'zz-extra-' + str(index)
                given['workers'].append(worker)
        return given

    def worker_of(self, composed, role, attempt_id=None):
        if attempt_id is not None or getattr(self, '_turning', None) is not None:
            return super().worker_of(composed, role, attempt_id)
        return next(one['operations']._worker for one in composed.workers if one['worker_id'] == role + '-worker')

    def failed_review_inputs(self):
        from baton_v12.job_manager import owner_phase_start, design_approval
        from tools import owner_phase_start as cli
        # 084E1: the approval binds the Job's own verification and scope, so the Job is created with the verification
        # its code fails and a test scope.
        self.selection_args = ['--verification', 'python3', '--verification', 'harness.py', '--test-scope', 'tests']
        held = self.reviewed_design()
        self.assertEqual(len(self.created_configuration['workers']), 9)
        receipt = self.approve()
        self.resumed(held)
        self.assertEqual(self.turn(held.control, 'implementation', held.resumed, held.resumed_roots,
            edits={'harness.py': 'raise SystemExit(7)\n'}), 0)
        from baton_v12.job_manager import sweep, failure_analysis
        for _ in range(12):
            sweep(held.job, held.composed, now=fixtures.NOW)
        producer = episodes.live_of(held.job, self.job_id + '/implementation')
        failure = failure_analysis.classified_failure(held.control, held.resumed)
        # 06R (FILE-6): the failed candidate is Baton's commit of that turn's
        # files, read from Baton's line head; the worker names no objects.
        candidate = dict(attempt_id=held.resumed, base=self.line(held)['declared_base'],
                         head=stage_execution._profile_of(self.composed_document(line_declared_base=self.base), None).head_of(self.line(held)['line_path']), correction=None)
        import subprocess, sys
        from baton_v12.contracts import digest_of_bytes
        argv = [sys.executable, '-c', "import ast, pathlib; ast.parse(pathlib.Path('harness.py').read_text()); print('syntax passed')"]
        checked = subprocess.run(argv, cwd=self.line(held)['line_path'], capture_output=True, text=True, timeout=10)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        evidence = Path(self.root, 'depth-verification.json')
        evidence.write_text(json.dumps(dict(schema='baton.owner-verification/1', attempt_id=held.resumed,
            base=candidate['base'], head=candidate['head'], argv=argv, status=checked.returncode,
            supplier='deterministic fixture', context='syntax only; required verification failed', report=checked.stdout)))
        reference = dict(path=str(evidence), digest=digest_of_bytes(evidence.read_bytes()))
        candidate_file = Path(self.root, 'depth-candidate.json')
        candidate_file.write_text(json.dumps(candidate))
        held.composed.close()
        def compose(configuration, jobs, control):
            return stage_execution.operations_from(configuration, jobs, control, engine_run=self.engine,
                credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        from tools import stopped_settlement, stack_command
        from contextlib import redirect_stdout
        original_engine = type(self.engine).__call__
        def engine_run(engine, argv, **kwargs):
            if argv[1] == 'ps' and argv[-1] == '{{.ID}}':
                return engine.answer(stdout='')
            return original_engine(engine, argv, **kwargs)
        return held, receipt, producer, candidate, evidence, candidate_file, reference, engine_run, compose

    def test_document_depth_retained_review_start_with_design_scope_lists(self):
        from baton_v12.job_manager import owner_phase_start, design_approval
        from contextlib import redirect_stdout
        from tools import stack_command, stopped_settlement, owner_phase_start as cli
        held, receipt, producer, candidate, evidence, candidate_file, reference, engine_run, compose = self.failed_review_inputs()
        with mock.patch.object(type(self.engine), '__call__', engine_run), mock.patch.object(stopped_settlement, '_composed', side_effect=compose):
            output = io.StringIO()
            with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(output):
                self.assertEqual(stack_command.main(installed(['manager', 'start-phase', '--instance', self.places['instance'],
                    '--job', self.job_id, '--phase', 'review', '--request-id', 'depth-review',
                    '--body', 'Review retained candidate', '--candidate', str(candidate_file), '--verification', str(evidence)])), 0)
            selected = json.loads(output.getvalue())
        scope = selected['adoption']['custody']['authority_context']['design']['receipt']['assignment']['scope']
        self.assertEqual(scope, receipt['assignment']['scope'])
        self.assertTrue(scope['work'])
        self.assertTrue(scope['tests'])
        history = episodes.episodes_of(held.job, self.job_id + '/review')
        self.assertEqual(episodes.live_of(held.job, self.job_id + '/implementation'), producer)
        self.reconnected(held)
        operands = dict(job_id=self.job_id, phase='review', operation_id='depth-review', body='Review retained candidate', candidate=candidate, evidence=[reference])
        request = owner_phase_start.enqueue(held.job, self.places['instance'], operands)
        cli.answer_requests(held.job, held.control, clock=lambda: fixtures.NOW)
        self.assertEqual(owner_phase_start.request_answer(held.job, request), {'receipt': selected})
        self.assertEqual(episodes.episodes_of(held.job, self.job_id + '/review'), history)
        self.assertEqual(len([r for r in owner_phase_start.selections(held.job, self.job_id) if r['operation_id'] == selected['operation_id']]), 1)
        self.assertEqual(design_approval.continuation(held.job, self.job_id)['receipt'], receipt)

    def test_withdraw_refused_review_with_provider_and_mark_done(self):
        from baton_v12.job_manager import owner_phase_start as start, scheduler, start_withdrawal, successful_done
        from tools import owner_phase_start as cli, single_worker, stopped_settlement, start_withdrawal as withdrawal
        from tools.manual_job import _owner_actor
        held, _, producer, candidate, _, _, reference, engine_run, compose = self.failed_review_inputs()
        selector = self.places['instance']
        actor = _owner_actor(instance.read(selector), selector)
        operands = dict(job_id=self.job_id, phase='review', operation_id='field-adoption', body='Review retained candidate',
                        candidate=candidate, evidence=[reference], provider='claude')
        with Authority.open(self.authority_path) as authority:
            authority.grant_capability(actor['participant'], 'close', scope=authority.project_work(self.work)['scope'])
            from baton_v12.job_manager import manual_takeover
            manual_takeover.take(held.job, authority, self.job_id, operation_id='take-before-review', actor=actor)
        pool = scheduler.active_pool_document(held.job)
        workers = [dict(worker, provider='claude' if 'review' in worker['eligible_kinds'] else 'codex') for worker in pool['workers']]
        original_manifest = single_worker._SingleWorker._adapter_manifest
        def historical_manifest(worker, given, roots, stage, attempt_id):
            if stage is not None and attempt_id == producer['attempt_id']:
                given = dict(given, input_manifest=dict(given['input_manifest'], manifest_digest='sha256:' + '1' * 64))
            return original_manifest(worker, given, roots, stage, attempt_id)
        request = start.enqueue(held.job, selector, operands)
        with mock.patch.object(scheduler, 'active_pool_document', return_value=dict(pool, workers=workers)), \
                mock.patch.object(type(self.engine), '__call__', engine_run), mock.patch.object(stopped_settlement, '_composed', side_effect=compose), \
                mock.patch.object(single_worker._SingleWorker, '_adapter_manifest', historical_manifest), \
                mock.patch.object(single_worker._SingleWorker, '_rolled_forward', return_value=False):
            # D-ag: an ENDED pre-rollout producer is now described by its proved
            # delivered input; only a live mismatched attempt still refuses, and
            # that refusal is what this withdrawal case needs.
            cli.answer_requests(held.job, held.control, clock=lambda: fixtures.NOW)
        reason = start.request_answer(held.job, request)['refusal']['message']
        self.assertIn('was recorded against input', reason)
        self.assertEqual(len(start.pending(held.job, self.job_id)), 1)
        parameters = dict(job_id=self.job_id, start_operation='field-adoption', operation_id='withdraw-field', reason='delivered independently', clock=lambda: fixtures.NOW)
        with mock.patch.object(start_withdrawal, 'finish', side_effect=InterruptedError), self.assertRaises(InterruptedError):
            withdrawal._withdraw(selector, **parameters)
        with Authority.open(self.authority_path) as authority:
            done_args = dict(operation_id='94299c52-5ef8-47e9-96c2-d1b41a73a8a8', reason='verified deployment', actor=actor)
            with self.assertRaisesRegex(ContractRefusal, 'pending'):
                successful_done.mark(held.job, authority, held.control, self.job_id, **done_args)
            result = withdrawal._withdraw(selector, **parameters)
            self.assertEqual(result['state'], 'withdrawn', result.get('unresolved'))
            self.assertEqual(result, withdrawal._withdraw(selector, **parameters))
            self.assertEqual(result['effects']['takeover']['control_mode'], 'MANUAL')
            self.assertEqual(start.pending(held.job, self.job_id), [])
            done = successful_done.mark(held.job, authority, held.control, self.job_id, **done_args)
            self.assertEqual(done['outcome'], 'success')
            self.assertEqual(done, successful_done.mark(held.job, authority, held.control, self.job_id, **done_args))
        self.assertEqual(start.request_answer(held.job, request)['refusal']['message'], reason)
        self.assertEqual(episodes.live_of(held.job, self.job_id + '/implementation'), producer)
        self.assertEqual(start.selections(held.job, self.job_id), [])

    def test_withdraw_after_provider_switch_and_adopted_freeze(self):
        from baton_v12.job_manager import owner_phase_start as start, scheduler
        from baton_v12.worker_manager import owner_phase_start as custody
        from tools import owner_phase_start as cli, stopped_settlement, start_withdrawal as withdrawal
        from tools.manual_job import _owner_actor
        held, _, producer, candidate, _, _, reference, engine_run, compose = self.failed_review_inputs()
        selector = self.places['instance']
        actor = _owner_actor(instance.read(selector), selector)
        original = scheduler.role_assignment(held.job, self.job_id, 'review')['worker_id']
        pool = scheduler.active_pool_document(held.job)
        workers = [dict(worker, provider='claude' if worker['worker_id'] != original else 'codex') for worker in pool['workers']]
        operands = dict(job_id=self.job_id, phase='review', operation_id='adopt-and-switch', body='Review retained candidate',
                        candidate=candidate, evidence=[reference], provider='claude')
        request = start.enqueue(held.job, selector, operands)
        with mock.patch.object(scheduler, 'active_pool_document', return_value=dict(pool, workers=workers)), \
                mock.patch.object(type(self.engine), '__call__', engine_run), mock.patch.object(stopped_settlement, '_composed', side_effect=compose), \
                mock.patch.object(custody, 'prepare', side_effect=ContractRefusal('refused', 'precondition', 'stop after freeze')):
            cli.answer_requests(held.job, held.control, clock=lambda: fixtures.NOW)
        self.assertIn('stop after freeze', start.request_answer(held.job, request)['refusal']['message'])
        changed = scheduler.role_assignment(held.job, self.job_id, 'review')['worker_id']
        self.assertNotEqual(original, changed)
        parameters = dict(job_id=self.job_id, start_operation='adopt-and-switch', operation_id='withdraw-switch', reason='superseded', clock=lambda: fixtures.NOW)
        result = withdrawal._withdraw(selector, **parameters)
        self.assertIn('restore the prior role binding', result['unresolved']['reason'])
        scheduler.reassign(held.job, operation_id='restore-switch', job_id=self.job_id, role='review', worker_id=original, expected_worker_id=changed, actor=actor)
        result = withdrawal._withdraw(selector, **parameters)
        self.assertEqual(result['state'], 'withdrawn', result.get('unresolved'))
        effects = result['effects']
        self.assertTrue(effects['adoption_digest'])
        self.assertEqual(effects['adopted_checkpoint'], self.line(held)['current_checkpoint_id'])
        self.assertEqual(effects['provider_nomination']['worker_id'], changed)
        self.assertEqual(effects['takeover']['control_mode'], 'MANUAL')
        self.assertEqual(start.selections(held.job, self.job_id), [])
        self.assertEqual(withdrawal._withdraw(selector, **parameters), result)

    def test_nine_worker_failed_code_keeps_approved_design_and_scope(self):
        from baton_v12.job_manager import design_approval, scheduler, sweep
        from baton_v12.worker_manager import attempts, review_cycles
        from tools import stopped_settlement, stack_command
        from contextlib import redirect_stdout
        # 084E1: the approval binds the Job's own verification, so the Job is created with the one its code fails.
        self.selection_args = ['--verification', 'python3', '--verification', 'harness.py']
        held = self.reviewed_design()
        self.assertEqual(len(self.created_configuration['workers']), 9)
        self.assertEqual(len({w['deployment']['principal'] for w in self.created_configuration['workers']}), 9)
        receipt = self.approve()
        self.resumed(held)
        producer = held.resumed
        self.assertEqual(self.turn(held.control, 'implementation', producer, held.resumed_roots,
            edits={'harness.py': 'raise SystemExit(7)\n'}), 0)
        for _ in range(12):
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(scheduler.allocation_of(held.job, producer)['allocation_state'], 'released')
        state = design_approval.continuation(held.job, self.job_id)
        verdict = review_cycles.verdict_of(held.control, receipt['design']['verdict_id'])
        producer_assignment = attempts.assignment_of(held.control, producer)
        self.assertEqual(producer_assignment['participant'], self.config['participant'])
        self.assertEqual(producer_assignment['principal'], self.config['principal'])
        held.composed.close()
        def compose(configuration, jobs, control):
            return stage_execution.operations_from(configuration, jobs, control, engine_run=self.engine,
                credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        original_engine = type(self.engine).__call__
        def engine_run(engine, argv, **kwargs):
            if argv[1] == 'ps' and argv[-1] == '{{.ID}}':
                return engine.answer(stdout='')
            return original_engine(engine, argv, **kwargs)
        with mock.patch.object(type(self.engine), '__call__', engine_run), mock.patch.object(stopped_settlement, '_composed', side_effect=compose):
            output = io.StringIO()
            with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(output):
                self.assertEqual(stack_command.main(installed(['manager', 'start-phase', '--instance', self.places['instance'],
                    '--job', self.job_id, '--phase', 'implementation', '--request-id', 'resume-code'])), 0)
            selected = json.loads(output.getvalue())
        # A serving manager can restart after admission but before replying to the client.
        from baton_v12.job_manager import owner_phase_start
        from tools import owner_phase_start as cli
        operands = dict(job_id=self.job_id, phase='implementation', operation_id='resume-code',
                        body=None, candidate=None, evidence=[])
        request = owner_phase_start.enqueue(held.job, self.places['instance'], operands)
        cli.answer_requests(held.job, held.control, clock=lambda: fixtures.NOW)
        self.assertEqual(owner_phase_start.request_answer(held.job, request), {'receipt': selected})
        self.assertEqual(owner_phase_start.queued(held.job), [])
        self.assertEqual(selected['recovery_input']['authority_context']['design'], state)
        self.assertEqual(design_approval.continuation(held.job, self.job_id), state)
        self.assertEqual(review_cycles.verdict_of(held.control, receipt['design']['verdict_id']), verdict)
        self.reconnected(held)
        self.drive(held.job, held.composed, 'implementation', 'waiting')
        new = selected['attempt_id']
        allocated = scheduler.allocation_of(held.job, new)
        self.assertEqual(allocated['worker_id'], 'implementation-worker')
        fixed = attempts.assignment_of(held.control, new)
        self.assertEqual((fixed['participant'], fixed['principal']), (producer_assignment['participant'], producer_assignment['principal']))
        self.assertEqual(self.turn(held.control, 'implementation', new, self.mounted(held.composed, 'implementation', new),
            edits={'harness.py': "print('corrected approved code')\n"}), 0)
        # 084E1: the continued stage's worker receives the owner approval receipt after its task.
        self.assertTrue(any('Owner approval: the owner approved stage' in prompt for prompt in self.prompts))
        self.drive(held.job, held.composed, 'review', 'waiting')
        reviewed = episodes.live_of(held.job, self.job_id + '/review')['attempt_id']
        reviewer = attempts.assignment_of(held.control, reviewed)
        self.assertNotEqual(reviewer['principal'], fixed['principal'])
        self.assertEqual(self.turn(held.control, 'review', reviewed, self.mounted(held.composed, 'review', reviewed),
            edits={'review-report.json': json.dumps({'schema': 'baton.review-report/1', 'verdict': 'accepted', 'findings': 'corrected code independently checked'})}), 0)
        self.drive(held.job, held.composed, 'review', 'completed')
        accepted = review_cycles.integration_checkpoint(held.control, receipt['design']['line_id'])
        self.assertNotEqual(accepted['verdict_id'], verdict['verdict_id'])
        self.assertEqual(design_approval.continuation(held.job, self.job_id), state)
        self.assertEqual(review_cycles.verdict_of(held.control, receipt['design']['verdict_id']), verdict)


class ExactInputs(unittest.TestCase):
    def test_digest_and_symlink_corrections_are_refused_without_import(self):
        import subprocess
        import tempfile
        from baton_v12.contracts import digest_of_bytes
        from tools.owner_phase_start import _inputs, _reference
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            repo = root / 'producer'
            def git(*args):
                done = subprocess.run(['git', *args], capture_output=True, check=True)
                return done.stdout.decode().strip()
            git('init', str(repo))
            (repo / 'file').write_text('original\n')
            git('-C', str(repo), 'add', 'file')
            git('-C', str(repo), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'base')
            head = git('-C', str(repo), 'rev-parse', 'HEAD')
            patch = root / 'correction.patch'
            patch.write_text('diff --git a/link b/link\nnew file mode 120000\n--- /dev/null\n+++ b/link\n@@ -0,0 +1 @@\n+/etc/passwd\n\\ No newline at end of file\n')
            reference = {'path': str(patch), 'digest': digest_of_bytes(patch.read_bytes())}
            with self.assertRaises(ContractRefusal):
                _reference(dict(reference, digest='sha256:' + '0' * 64))
            link = root / 'alias'
            link.symlink_to(patch)
            with self.assertRaises(ContractRefusal):
                _reference(dict(reference, path=str(link)))
            with self.assertRaisesRegex(ContractRefusal, 'symlink or Git submodule'):
                _inputs({'attempt_id': 'producer', 'base': head, 'head': head, 'correction': reference}, [],
                        {'line_path': str(repo), 'declared_base': head})
            self.assertFalse((repo / 'link').exists())
            self.assertEqual(git('-C', str(repo), 'status', '--porcelain'), '')


class StartWithdrawal(unittest.TestCase):
    """Disposable installed instance; no live provider, engine or field store."""
    def setUp(self):
        self.c = OwnerPhaseStart()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        from tools.manual_job import _owner_actor
        self.actor = _owner_actor(instance.read(self.c.places['instance']), self.c.places['instance'])
        with Authority.open(self.c.authority_path) as authority:
            authority.grant_capability(native.OWNER, 'close', scope=authority.project_work(self.c.work)['scope'])

    def command(self, verb, *args):
        out = io.StringIO()
        self.assertEqual(job_manager.main([verb, '--instance', self.c.places['instance'], '--job', self.c.JOB_ID, *args],
                                         clock=lambda: fixtures.NOW, stream=out), 0)
        return json.loads(out.getvalue())

    def take(self):
        return self.command('take-manual-control', '--request-id', 'take')

    def withdraw(self, operation='withdraw', reason='obsolete diagnosis', target='diagnosis'):
        return self.command('withdraw-start', '--start-operation', target, '--request-id', operation, '--reason', reason)

    def reserve(self, operation='diagnosis'):
        from baton_v12.job_manager import owner_phase_start
        with Authority.open(self.c.authority_path) as authority:
            return owner_phase_start.request(self.c.job, authority, self.c.JOB_ID, 'implementation',
                                             operation_id=operation, actor=self.actor)

    def test_intent_only_replay_conflicts_and_prospective_id_reuse(self):
        from baton_v12.job_manager import owner_phase_start, start_withdrawal
        self.take()
        selection = self.reserve()
        receipt = self.withdraw()
        self.assertEqual(receipt['state'], 'withdrawn', receipt)
        self.assertEqual(owner_phase_start.pending(self.c.job, self.c.JOB_ID), [])
        self.assertEqual(self.withdraw(), receipt)
        operands = dict(job_id=self.c.JOB_ID, phase='implementation', operation_id='diagnosis', body=None, candidate=None, evidence=[])
        with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
            owner_phase_start.enqueue(self.c.job, self.c.places['instance'], operands)
        self.assertIsNone(self.c.job.operation_record(owner_phase_start.request_identity(operands)))
        for changes in ({'reason': 'changed'}, {'operation': 'second'}, {'target': 'missing'}):
            with self.assertRaises(ContractRefusal):
                self.withdraw(**changes)
        with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
            self.c.select(operation='diagnosis')
        with self.assertRaisesRegex(ContractRefusal, 'different operands'):
            self.c.select(operation='diagnosis', body='changed')
        fresh = self.c.select(operation='fresh')
        self.assertEqual(fresh['attempt_id'], selection['attempt_id'])
        self.assertNotEqual(fresh['operation_id'], selection['operation_id'])
        with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
            start_withdrawal.require_active(self.c.job, selection)
        with self.assertRaisesRegex(ContractRefusal, 'admitted'):
            self.withdraw(operation='admitted-recovery', target='fresh')
        self.assertEqual(self.c.select(operation='fresh'), fresh)
        self.assertEqual(len(self.c.engine.starts), 0)

    def test_manual_authentication_contract_and_reason_guards(self):
        from baton_v12.job_manager import start_withdrawal
        self.reserve()
        with self.assertRaisesRegex(ContractRefusal, 'take-manual-control'):
            self.withdraw()
        self.take()
        for reason in ('', ' \n', 'x' * 1001):
            with self.assertRaisesRegex(ContractRefusal, 'reason'):
                self.withdraw(reason=reason)
        with mock.patch('tools.manual_job.os.geteuid', return_value=-1):
            with self.assertRaises(ContractRefusal):
                self.withdraw()
        with Authority.open(self.c.authority_path) as authority:
            with self.assertRaisesRegex(ContractRefusal, 'unsupported'):
                start_withdrawal.reserve(self.c.job, authority, job_id=self.c.JOB_ID, start_operation='diagnosis',
                    operation_id='withdraw', reason='obsolete', actor=self.actor, contract='future')
            authority.revoke_capability(native.OWNER, 'start-phase', scope=authority.project_work(self.c.work)['scope'])
        with self.assertRaisesRegex(ContractRefusal, 'start-phase authority'):
            self.withdraw()

    def test_partial_prepare_assignment_route_and_lost_final_reply(self):
        from baton_v12.job_manager import owner_phase_start, start_withdrawal
        from baton_v12.worker_manager import owner_phase_start as custody
        self.take()
        original = custody.prepare
        def interrupted(*args, **kw):
            original(*args, **kw)
            raise RuntimeError('after preparation')
        with mock.patch.object(custody, 'prepare', side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError, 'after preparation'):
                self.c.select(operation='diagnosis')
        receipt = self.withdraw()
        self.assertEqual(receipt['state'], 'withdrawn', receipt)
        self.assertEqual(receipt['effects']['preparation'], {'line_id': None})
        with mock.patch.object(owner_phase_start, 'admit', side_effect=RuntimeError('after Authority route')):
            with self.assertRaises(RuntimeError):
                self.c.select(operation='routed')
        real_finish = start_withdrawal.finish
        def lost(*args):
            real_finish(*args)
            raise RuntimeError('lost final reply')
        with mock.patch.object(start_withdrawal, 'finish', side_effect=lost):
            with self.assertRaisesRegex(RuntimeError, 'lost final reply'):
                self.withdraw(operation='withdraw-routed', target='routed')
        # Command reopens stores. Final replay must not consult mutable custody.
        with mock.patch.object(start_withdrawal, 'inventory', side_effect=AssertionError('repeated effects')):
            done = self.withdraw(operation='withdraw-routed', target='routed')
        self.assertEqual(done['state'], 'withdrawn')
        self.assertIsNotNone(done['effects']['routing'])
        self.assertIsNotNone(done['effects']['assignment_operand'])
        self.assertEqual(len(self.c.engine.starts), 0)

    def test_pending_fence_restart_holds_closure_and_retains_original_reason(self):
        from baton_v12.job_manager import owner_phase_start, start_withdrawal
        self.take()
        self.reserve()
        with mock.patch.object(start_withdrawal, 'inventory', side_effect=ContractRefusal('refused', 'precondition', 'custody freeze unresolved')):
            pending = self.withdraw(reason='  exact reason\n')
        self.assertEqual(pending['state'], 'withdrawal-pending')
        self.assertIn('custody freeze', pending['unresolved']['reason'])
        self.assertTrue(owner_phase_start.pending(self.c.job, self.c.JOB_ID))
        with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
            self.c.select(operation='diagnosis')
        with self.assertRaises(ContractRefusal):
            self.withdraw(operation='competing', reason='  exact reason\n')
        # Each installed invocation opens fresh stores; the same fence resumes.
        done = self.withdraw(reason='  exact reason\n')
        self.assertEqual(done['state'], 'withdrawn', done)
        self.assertEqual(done['recorded_at'], pending['recorded_at'])
        self.assertEqual(done['reason'], '  exact reason\n')

    def test_queue_retirement_preserves_old_refusals_and_never_retries(self):
        from baton_v12.job_manager import owner_phase_start, start_withdrawal
        from tools import owner_phase_start as start_command, start_withdrawal as command
        self.take()
        selection = self.reserve()
        operands = dict(job_id=self.c.JOB_ID, phase='implementation', operation_id='diagnosis', body=None, candidate=None, evidence=[])
        original = owner_phase_start.enqueue(self.c.job, self.c.places['instance'], operands)
        refusal = {'refusal': dict(category='refused', code='precondition', message='original checkpoint refusal')}
        owner_phase_start.answer_request(self.c.job, original, refusal)
        retry = owner_phase_start.enqueue(self.c.job, self.c.places['instance'], operands)
        request = start_withdrawal.enqueue(self.c.job, self.c.places['instance'], dict(job_id=self.c.JOB_ID, start_operation='diagnosis', operation_id='withdraw', reason='obsolete diagnosis'))
        command.answer_requests(self.c.job, self.c.control, clock=lambda: fixtures.NOW)
        done = start_withdrawal.request_answer(self.c.job, request)['receipt']
        self.assertEqual(done['state'], 'withdrawn', done)
        self.assertEqual(owner_phase_start.request_answer(self.c.job, original), refusal)
        self.assertIn('withdrawn', owner_phase_start.request_answer(self.c.job, retry)['refusal']['message'])
        for _ in range(2):
            with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
                owner_phase_start.enqueue(self.c.job, self.c.places['instance'], operands)
            start_command.answer_requests(self.c.job, self.c.control, clock=lambda: fixtures.NOW)
        self.assertEqual(owner_phase_start.queued(self.c.job), [])
        self.assertEqual(owner_phase_start.selections(self.c.job, self.c.JOB_ID), [])
        self.assertEqual(start_withdrawal.views(self.c.job, self.c.JOB_ID)[0]['answers'][0]['answer'], refusal)
        self.assertEqual(len(self.c.engine.starts), 0)

    def test_real_checkpoint_refusal_abandoned_without_validation_then_close_archive(self):
        self._refused_review_then_close_archive(historical_inputs=False)

    def test_manual_historical_candidate_mismatch_withdraws_then_closes(self):
        self._refused_review_then_close_archive(historical_inputs=True)

    def _refused_review_then_close_archive(self, *, historical_inputs):
        # Keep the richer original fixture's accepted checkpoint, but use an
        # ordinary UUID because the closure contract requires one. Its internal
        # phase helpers intentionally use job-a, so build through the closure
        # fixture with the configured UUID and fail the actual producer instead.
        from tests.tools import test_owner_commented_closure as closure_fixture
        from baton_v12.job_manager import owner_phase_start, projection, start_withdrawal, sweep
        from baton_v12.worker_manager import review_cycles
        case = closure_fixture.OwnerCommentedClosure()
        self.addCleanup(case.doCleanups)
        case.setUp()
        c = case.c
        real_engine = type(c.engine).__call__
        def filtered(engine, argv, **kwargs):
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return real_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(c.engine), '__call__', filtered))
        # Produce a checkpoint, then a failed review (missing report).
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        producer = c.only_attempt(c.ops, 'implementation')
        self.assertEqual(c.turn(c.control, 'implementation', producer, c.mounted(c.ops, 'implementation', producer), edits={'harness.py': "print('candidate')\n"}), 0)
        c.drive(c.job, c.ops, 'review', 'waiting')
        reviewer = c.only_attempt(c.ops, 'review')
        self.assertEqual(c.turn(c.control, 'review', reviewer, c.mounted(c.ops, 'review', reviewer)), 0)
        for _ in range(10):
            sweep(c.job, c.ops, now=fixtures.NOW)
        c.ops.close()
        c.settle_exact(reviewer)
        case.take()
        from baton_v12.worker_manager import attempts
        writer = review_cycles.writer_for_attempt(c.control, attempt_id=producer, generation=attempts.assignment_of(c.control, producer)['generation'])
        line = review_cycles.line_of(c.control, writer['line_id'])
        checkpoint = review_cycles.checkpoint_of(c.control, line['current_checkpoint_id'])
        if historical_inputs:
            # A legacy intent retains historical candidate operands. The actual
            # custody owner rejects them before preparation or Authority routing.
            from baton_v12.contracts import digest_of_bytes
            correction = Path(c.root, 'historical-correction.patch')
            correction.write_text('retained historical correction input\n')
            reference = dict(path=str(correction), digest=digest_of_bytes(correction.read_bytes()))
            candidate = dict(attempt_id=producer, base=c.base, head=c.base,
                             correction=dict(reference, text=correction.read_text()))
            with Authority.open(c.authority_path) as authority:
                selection = owner_phase_start.request(c.job, authority, c.JOB_ID, 'review',
                    operation_id='diagnosis', actor=case.actor, candidate=candidate)
            operands = dict(job_id=c.JOB_ID, phase='review', operation_id='diagnosis', body=None,
                            candidate=dict(candidate, correction=reference), evidence=[])
            queued = owner_phase_start.enqueue(c.job, c.places['instance'], operands)
            from tools import owner_phase_start as start_command
            start_command.answer_requests(c.job, c.control, clock=lambda: fixtures.NOW)
            refusal = owner_phase_start.request_answer(c.job, queued)
            self.assertIn('selected candidate differs from the retained checkpoint', refusal['refusal']['message'])
            self.assertIsNone(c.control.operation_record('review-line.owner-start:' + selection['operation_id']))
            with Authority.open(c.authority_path) as authority:
                self.assertIsNone(authority.operation_result(selection['operation_id']))
            correction.unlink()  # Withdrawal must not reopen historical inputs.
        else:
            # Dirty retained bytes trigger the real source-profile validation.
            # 06R: the retained bytes are Baton's line repository's.
            Path(review_cycles.line_git(line['line_path']), 'harness.py').write_text('obsolete diagnosis bytes\n')
            with self.assertRaises(Exception):
                c.select('review', 'diagnosis')
        [selection] = owner_phase_start.pending(c.job, c.JOB_ID)
        with self.assertRaises(ContractRefusal):
            case.close()
        before = episodes.episodes_of(c.job, c.JOB_ID + '/review')
        starts = list(c.engine.starts)
        done = case.command('withdraw-start', '--start-operation', 'diagnosis', '--request-id', 'withdraw', '--reason', 'fix reported landed at 24d36314; obsolete diagnosis')
        self.assertEqual(done['state'], 'withdrawn', done)
        self.assertEqual(done['intent_digest'], start_withdrawal.views(c.job, c.JOB_ID)[0]['intent_digest'])
        self.assertEqual(episodes.episodes_of(c.job, c.JOB_ID + '/review'), before)
        self.assertEqual(c.engine.starts, starts)
        self.assertTrue(start_withdrawal.views(c.job, c.JOB_ID)[0]['refusals'])
        comment = "Diagnosis no longer needed; unadmitted review withdrawn. Original refusal and execution history retained."
        closed = case.close(comment=comment)
        self.assertEqual(case.command('withdraw-start', '--start-operation', 'diagnosis', '--request-id', 'withdraw', '--reason', 'fix reported landed at 24d36314; obsolete diagnosis'), done)
        self.assertEqual(case.close(comment=comment), closed)
        self.assertFalse(case.status()['jobs'][0]['archived'])  # 03H: a closed Run is never archived on its own
        self.assertEqual(review_cycles.checkpoint_of(c.control, checkpoint['checkpoint_id']), checkpoint)
        if historical_inputs:
            self.assertEqual(owner_phase_start.request_answer(c.job, queued), refusal)
            self.assertEqual(done['selection']['candidate'], candidate)
            with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
                owner_phase_start.enqueue(c.job, c.places['instance'], operands)
        else:
            self.assertEqual(Path(review_cycles.line_git(line['line_path']), 'harness.py').read_text(), 'obsolete diagnosis bytes\n')
        from tools import job_viewer
        out = io.StringIO()
        job_viewer.main(['--job', c.JOB_ID], source=case.status, stream=out)
        for text in ('withdrawn', '24d36314', 'CLOSED', 'Original Start failure'):
            self.assertIn(text, out.getvalue())

    def test_two_connections_decide_both_admission_race_winners(self):
        import concurrent.futures
        import threading
        from baton_v12.job_manager import JobStore, owner_phase_start, start_withdrawal
        from baton_v12.worker_manager import ControlStore
        self.take()
        for winner in ('withdrawal', 'admission'):
            target = 'race-' + winner
            with mock.patch.object(owner_phase_start, 'admit', side_effect=RuntimeError('before admission commit')):
                with self.assertRaises(RuntimeError):
                    self.c.select(operation=target)
            [selection] = owner_phase_start.pending(self.c.job, self.c.JOB_ID)
            barrier, committed = threading.Barrier(2), threading.Event()
            def contender(which):
                with JobStore.open(self.c.job_path, authority_uuid=self.c.config['authority_uuid'], incarnation=which, clock=lambda: fixtures.NOW) as jobs, \
                        ControlStore.open_readonly(self.c.control_path, incarnation=which, clock=lambda: fixtures.NOW) as control, \
                        Authority.open_readonly(self.c.authority_path) as authority:
                    original = jobs.transact
                    def ordered(operation, kind, signature, act):
                        if kind == (owner_phase_start.KIND if which == 'admission' else start_withdrawal.INTENT):
                            barrier.wait(timeout=10)
                            if which != winner:
                                self.assertTrue(committed.wait(10))
                            try:
                                return original(operation, kind, signature, act)
                            finally:
                                if which == winner:
                                    committed.set()
                        return original(operation, kind, signature, act)
                    with mock.patch.object(jobs, 'transact', side_effect=ordered):
                        try:
                            if which == 'admission':
                                return owner_phase_start.admit(jobs, control, authority, selection)
                            return start_withdrawal.reserve(jobs, authority, job_id=self.c.JOB_ID, start_operation=target,
                                operation_id=target + '-withdraw', reason='obsolete diagnosis', actor=self.actor)
                        except ContractRefusal as error:
                            return str(error)
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                futures = {which: pool.submit(contender, which) for which in ('admission', 'withdrawal')}
                answers = {which: future.result(timeout=20) for which, future in futures.items()}
            self.assertIsInstance(answers[winner], dict, answers)
            self.assertIsInstance(answers['admission' if winner == 'withdrawal' else 'withdrawal'], str, answers)
            if winner == 'withdrawal':
                self.assertIn('permanently fenced', answers['admission'])
                self.assertEqual(self.withdraw(operation=target + '-withdraw', target=target)['state'], 'withdrawn')
            else:
                self.assertIn('admitted', answers['withdrawal'])
                self.assertEqual(self.c.select(operation=target), answers['admission'])
        self.assertEqual(len(self.c.engine.starts), 0)

    def test_two_installed_withdrawal_clients_converge(self):
        import subprocess
        import sys
        self.take()
        self.reserve()
        code = 'from tools import job_manager; from tests.job_manager import fixtures; import sys; raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))'
        args = [sys.executable, '-B', '-c', code, 'withdraw-start', '--instance', self.c.places['instance'],
                '--job', self.c.JOB_ID, '--start-operation', 'diagnosis', '--request-id', 'withdraw', '--reason', 'obsolete diagnosis']
        from baton_v12.worker_manager import workspaces
        while (guard := workspaces.held_manager_instance(self.c.config['workspace_storage'])) is not None:
            guard.release()
        children = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        for child in children:
            self.addCleanup(lambda child=child: child.poll() is None and child.kill())
        answers = []
        for child in children:
            out, err = child.communicate(timeout=20)
            self.assertEqual(child.returncode, 0, err)
            answers.append(json.loads(out))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(answers[0], self.withdraw())

    def test_real_recovered_freeze_cuts_hold_or_retain_without_resuming(self):
        from baton_v12.job_manager import owner_phase_start, start_withdrawal
        from baton_v12.worker_manager import attempts, review_cycles
        # A never-released implementation writer with positive cessation.
        attempt = self.c.stopped_field('implementation')
        self.c.settle_exact(attempt, phase='implementation')
        self.take()
        original = review_cycles.freeze_unreleased_recovered_checkpoint
        def after_freeze(*args, **kw):
            original(*args, **kw)
            raise RuntimeError('after recovered freeze')
        with mock.patch.object(review_cycles, 'freeze_unreleased_recovered_checkpoint', side_effect=after_freeze):
            with self.assertRaisesRegex(RuntimeError, 'after recovered freeze'):
                self.c.select(operation='diagnosis')
        fixed = attempts.assignment_of(self.c.control, attempt)
        writer = review_cycles.writer_for_attempt(self.c.control, attempt_id=attempt, generation=fixed['generation'])
        line = review_cycles.line_of(self.c.control, writer['line_id'])
        checkpoint = review_cycles.checkpoint_of(self.c.control, line['current_checkpoint_id'])
        done = self.withdraw()
        self.assertEqual(done['state'], 'withdrawn', done)
        self.assertIsNone(done['effects']['preparation'])
        self.assertTrue(done['effects']['recovered_freezes'])
        self.assertEqual(review_cycles.checkpoint_of(self.c.control, checkpoint['checkpoint_id']), checkpoint)
        self.assertEqual(len(self.c.engine.starts), 1)

    def test_review_gate_partial_route_holds_and_completed_discharge_is_retained(self):
        from baton_v12.job_manager import owner_phase_start
        from baton_v12.worker_manager import intake, owner_phase_start as custody
        self.c.completed_review('rejected')
        self.take()
        real = custody.discharge_review_gate
        # The cut follows route-held but precedes its owning cleanup discharge.
        with mock.patch.object(intake, 'discharge_quiescence_gate', side_effect=RuntimeError('after held route')):
            with self.assertRaisesRegex(RuntimeError, 'after held route'):
                self.c.select('review', operation='diagnosis')
        pending = self.withdraw()
        self.assertEqual(pending['state'], 'withdrawal-pending', pending)
        self.assertIn('gate', pending['unresolved']['reason'])
        with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
            self.c.select('review', operation='diagnosis')
        # Withdrawal itself grants no discharge authority. Use the already
        # selected exact runtime settlement owner's ordinary operation.
        selected = owner_phase_start.pending(self.c.job, self.c.JOB_ID)[0]
        from baton_v12.worker_manager import attempts, AuthorityPort
        from baton_v12.authority import claim_signature
        from tools import single_worker
        prior = next(one for key, one in selected['prior'].items() if key.endswith('/review'))
        fixed = attempts.assignment_of(self.c.control, prior['attempt_id'])
        with Authority.open(self.c.authority_path) as authority:
            port = AuthorityPort(single_worker._AuthoritySession(authority.session(fixed['participant'])), claim_signature)
            intake.discharge_quiescence_gate(self.c.control, port, attempt_id=prior['attempt_id'], retention_policy_digest=self.c.config['retention_policy_digest'])
        done = self.withdraw()
        self.assertEqual(done['state'], 'withdrawn', done)
        self.assertIsNotNone(done['effects']['held_routing'])
        self.assertIsNone(done['effects']['authority']['gate'])

    def test_active_writer_and_interrupted_freeze_remain_held(self):
        from baton_v12.worker_manager import owner_phase_start as custody, review_cycles
        from baton_v12.job_manager import owner_phase_start
        attempt = self.c.stopped_field('implementation')
        self.c.settle_exact(attempt, phase='implementation')
        self.take()
        with mock.patch.object(review_cycles, '_freeze_checkpoint', side_effect=RuntimeError('freeze interrupted')):
            with self.assertRaisesRegex(RuntimeError, 'freeze interrupted'):
                self.c.select(operation='diagnosis')
        before = [dict(row) for row in self.c.control._connection.execute('SELECT * FROM line_checkpoints')]
        done = self.withdraw()
        self.assertEqual(done['state'], 'withdrawal-pending', done)
        self.assertIn('incomplete checkpoint freeze', done['unresolved']['reason'])
        self.assertTrue(owner_phase_start.pending(self.c.job, self.c.JOB_ID))
        self.assertEqual([dict(row) for row in self.c.control._connection.execute('SELECT * FROM line_checkpoints')], before)
        with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
            self.c.select(operation='diagnosis')
        self.assertEqual(self.withdraw(), done)
        self.assertEqual(len(self.c.engine.starts), 1)

    def test_missing_runtime_token_and_cleanup_observations_hold_without_effects(self):
        from copy import deepcopy
        from baton_v12.worker_manager import attempts, owner_phase_start as custody
        from baton_v12.job_manager import owner_phase_start, start_withdrawal
        attempt = self.c.stopped_field('implementation')
        self.c.settle_exact(attempt, phase='implementation')
        self.take()
        with mock.patch.object(custody, 'prepare', side_effect=RuntimeError('before freeze')):
            with self.assertRaises(RuntimeError):
                self.c.select(operation='diagnosis')
        pending = self.withdraw()
        self.assertEqual(pending['state'], 'withdrawal-pending')
        self.assertIn('active writer', pending['unresolved']['reason'])
        real = attempts.runtime_recovery_inventory(self.c.control)
        for field, value in [('token', None), ('execution_runtime', 'running'), ('cleanup', 'pending')]:
            observed = deepcopy(real)
            selected = next(one for one in observed if one['attempt_id'] == attempt)
            if field == 'token':
                selected[field] = value
            else:
                selected['runtime'][field] = value
            # Fault injection at the custody read boundary: no fake receipt.
            with mock.patch.object(attempts, 'runtime_recovery_inventory', return_value=observed):
                held = self.withdraw()
            self.assertEqual(held['state'], 'withdrawal-pending')
            self.assertIn('positive cessation', held['unresolved']['reason'])
        self.assertEqual(attempts.runtime_recovery_inventory(self.c.control), real)
        self.assertEqual(len(self.c.engine.starts), 1)

    def test_new_foreign_assignment_and_stale_route_hold(self):
        from baton_v12.job_manager import start_withdrawal
        self.take()
        self.reserve()
        # A real claim after an old intent must not be mistaken for no effects.
        with Authority.open(self.c.authority_path) as authority:
            worker = next(one for one in self.c.composed_document(line_declared_base=self.c.base)['workers'] if one['role'] == 'implementation')
            authority.session(worker['deployment']['participant']).claim({'work_id': self.c.work, 'operation_id': 'foreign-claim'})
        pending = self.withdraw()
        self.assertEqual(pending['state'], 'withdrawal-pending', pending)
        self.assertIn('no accounted runtime cessation', pending['unresolved']['reason'])
        self.assertEqual(len(self.c.engine.starts), 0)

    def test_pending_blocks_stale_scheduler_and_closure_even_after_restart(self):
        from tests.tools import test_owner_commented_closure as closure_fixture
        from baton_v12.job_manager import owner_phase_start, scheduler, projection, start_withdrawal
        case = closure_fixture.OwnerCommentedClosure()
        self.addCleanup(case.doCleanups)
        case.setUp()
        c = case.c
        case.take()
        c.reconnect()
        stage = projection.stage_states(c.job, c.ops)[c.JOB_ID + '/implementation']['attempt']
        c.ops.close()
        with Authority.open(c.authority_path) as authority:
            owner_phase_start.request(c.job, authority, c.JOB_ID, 'implementation', operation_id='diagnosis', actor=case.actor)
        with mock.patch.object(start_withdrawal, 'finish', side_effect=RuntimeError('before final commit')):
            with self.assertRaisesRegex(RuntimeError, 'before final commit'):
                case.command('withdraw-start', '--start-operation', 'diagnosis', '--request-id', 'withdraw', '--reason', 'obsolete')
        with self.assertRaisesRegex(ContractRefusal, 'Start is pending'):
            case.close()
        with self.assertRaisesRegex(ContractRefusal, 'Start is pending'):
            scheduler.reserve(c.job, stage)
        done = case.command('withdraw-start', '--start-operation', 'diagnosis', '--request-id', 'withdraw', '--reason', 'obsolete')
        self.assertEqual(done['state'], 'withdrawn')
        case.close()
        with self.assertRaises(ContractRefusal):
            c.select(operation='late-start')
        self.assertEqual(len(c.engine.starts), 0)

    def test_retirement_cannot_restore_old_acceptance_or_win_an_integration_race(self):
        from baton_v12.job_manager import job_integration
        from baton_v12.worker_manager import review_cycles
        from baton_v12.integration.ordinary_proof import GitProofAdapter
        old = self.c.completed_review('accepted')
        self.take()
        self.c.reconnect()
        adapter = GitProofAdapter(self.c.control, repository=review_cycles.line_of(self.c.control, old['line_id'])['line_path'])
        original = adapter.prove
        launches = len(self.c.engine.starts)
        def retire_during_proof(*args):
            proof = original(*args)
            self.reserve()
            self.assertEqual(self.withdraw()['state'], 'withdrawn')
            return proof
        with mock.patch.object(adapter, 'prove', side_effect=retire_during_proof):
            with self.assertRaisesRegex(ContractRefusal, 'historical integration acceptance'):
                job_integration.record(self.c.job, self.c.JOB_ID, candidate=old['head_object'],
                    target={'commit': old['head_object'], 'tree': old['tree_object']}, actor=self.actor,
                    operations=self.c.ops, control=self.c.control, adapter=adapter)
        self.assertIsNone(job_integration.receipt_of(self.c.job, self.c.JOB_ID))
        with self.assertRaisesRegex(ContractRefusal, 'historical integration acceptance'):
            job_integration.accepted_candidate(self.c.job, self.c.JOB_ID, self.c.ops, self.c.control)
        self.assertEqual(len(self.c.engine.starts), launches)
        self.c.ops.close()
        fresh = self.c.select('review', 'fresh-after-withdrawal')
        self.c.reconnect()
        self.c.drive(self.c.job, self.c.ops, 'review', 'waiting')
        self.c.finish_review(fresh['attempt_id'], 'accepted')
        self.assertIsNotNone(job_integration.accepted_candidate(self.c.job, self.c.JOB_ID, self.c.ops, self.c.control))

    def test_prepared_checkpoint_and_deleted_eligibility_are_retained(self):
        from baton_v12.worker_manager import owner_phase_start as custody, review_cycles
        old = self.c.completed_review('accepted')
        self.take()
        with mock.patch.object(custody, 'discharge_review_gate', side_effect=RuntimeError('after committed preparation')):
            with self.assertRaisesRegex(RuntimeError, 'after committed preparation'):
                self.c.select('review', 'diagnosis')
        line = review_cycles.line_of(self.c.control, old['line_id'])
        checkpoint = review_cycles.checkpoint_of(self.c.control, line['current_checkpoint_id'])
        self.assertIsNone(review_cycles.integration_checkpoint(self.c.control, line['line_id']))
        result = self.withdraw()
        self.assertEqual(result['state'], 'withdrawn', result)
        self.assertEqual(result['effects']['preparation']['state'], 'review-ready')
        self.assertEqual(review_cycles.line_of(self.c.control, line['line_id']), line)
        self.assertEqual(review_cycles.checkpoint_of(self.c.control, checkpoint['checkpoint_id']), checkpoint)
        self.assertIsNone(review_cycles.integration_checkpoint(self.c.control, line['line_id']))
        self.assertEqual(review_cycles.verdict_of(self.c.control, old['verdict_id'])['disposition'], 'accepted')

    def test_legacy_checkpoint_refusal_reconstructs_only_original_owner_records(self):
        from baton_v12.job_manager import owner_phase_start, start_withdrawal
        from baton_v12.worker_manager import owner_phase_start as custody, review_cycles
        old = self.c.completed_review('accepted')
        self.take()
        selection = self.reserve()
        line = review_cycles.line_of(self.c.control, old['line_id'])
        Path(review_cycles.line_git(line['line_path']), 'harness.py').write_text('dirty obsolete candidate\n')
        profile = stage_execution._profile_of(self.c.composed_document(line_declared_base=self.c.base), None)
        # The predecessor journal had an intent but no additive observation.
        self.assertIsNone(start_withdrawal.record(self.c.job, selection['operation_id'] + ':observation'))
        operands = dict(job_id=self.c.JOB_ID, phase='implementation', operation_id='diagnosis', body=None, candidate=None, evidence=[])
        queued = owner_phase_start.enqueue(self.c.job, self.c.places['instance'], operands)
        with self.assertRaises(Exception) as refused:
            custody.prepare(self.c.control, selection=selection, profile=profile, retention_policy_digest=self.c.config['retention_policy_digest'])
        answer = {'refusal': dict(category='integrity', code='digest', message=str(refused.exception))}
        owner_phase_start.answer_request(self.c.job, queued, answer)
        result = self.withdraw()
        self.assertEqual(result['state'], 'withdrawn', result)
        self.assertEqual(owner_phase_start.request_answer(self.c.job, queued), answer)
        self.assertEqual(Path(review_cycles.line_git(line['line_path']), 'harness.py').read_text(), 'dirty obsolete candidate\n')

    def test_deleted_input_files_and_changed_start_operands_cannot_revive_retirement(self):
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.worker_manager import owner_phase_start as custody
        self.take()
        path = Path(self.c.root, 'obsolete-evidence.txt')
        path.write_text('retained exact evidence\n')
        evidence = [{'path': str(path), 'digest': digest_of_bytes(path.read_bytes())}]
        with mock.patch.object(custody, 'prepare', side_effect=RuntimeError('before preparation')):
            with self.assertRaises(RuntimeError):
                self.c.select(operation='diagnosis', evidence=evidence)
        path.unlink()
        done = self.withdraw()
        self.assertEqual(done['state'], 'withdrawn')
        self.assertEqual(done['selection']['evidence'][0]['text'], 'retained exact evidence\n')
        with self.assertRaisesRegex(ContractRefusal, 'permanently fenced'):
            self.c.select(operation='diagnosis', evidence=evidence)
        with self.assertRaisesRegex(ContractRefusal, 'different operands'):
            self.c.select(operation='diagnosis', evidence=[])
        self.assertEqual(len(self.c.engine.starts), 0)

    def test_frozen_assignment_and_lost_queue_answer_replay_without_routing(self):
        from baton_v12.authority.core import Core
        from baton_v12.job_manager import start_withdrawal
        from tools import start_withdrawal as command
        self.take()
        with mock.patch.object(Core, 'start_phase', side_effect=RuntimeError('before Authority route')):
            with self.assertRaisesRegex(RuntimeError, 'before Authority route'):
                self.c.select(operation='diagnosis')
        operands = dict(job_id=self.c.JOB_ID, start_operation='diagnosis', operation_id='withdraw', reason='obsolete diagnosis')
        request = start_withdrawal.enqueue(self.c.job, self.c.places['instance'], operands)
        original = start_withdrawal.answer_request
        def lost(*args):
            original(*args)
            raise RuntimeError('lost queue answer')
        with mock.patch.object(start_withdrawal, 'answer_request', side_effect=lost):
            # 00L: the lost reply stays the request's own; the answering pass
            # survives and the committed answer is already durable.
            command.answer_requests(self.c.job, self.c.control, clock=lambda: fixtures.NOW)
        self.assertEqual(start_withdrawal.enqueue(self.c.job, self.c.places['instance'], operands), request)
        done = start_withdrawal.request_answer(self.c.job, request)['receipt']
        self.assertEqual(done['state'], 'withdrawn', done)
        self.assertIsNotNone(done['effects']['assignment_operand'])
        self.assertIsNone(done['effects']['routing'])
        self.assertEqual(done, self.withdraw())
        self.assertEqual(len(self.c.engine.starts), 0)


class PrelaunchDone(design_fixture.DedicatedDesignCase):
    """Historical first design-review preparation failure; no live providers."""

    def failed_review(self, *, ordinary=False):
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts
        from tools import single_worker
        with mock.patch.object(self, 'design_role', 'implementation' if ordinary else 'design'):
            held = self.started_design(ordinary=ordinary)
        producer = 'implementation' if ordinary else 'design'
        review_stage = 'review' if ordinary else 'design-review'
        self.assertEqual(self.turn(held.control, producer, held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Retained design awaiting independent review.\n', 'harness.py': "print('design')\n"}), 0)
        actual = single_worker.layout_delivery
        def refuse_review(given, group):
            if given.get('launch_role') == 'review':
                raise ContractRefusal('policy', 'denied', 'fixture verifier-layout refusal')
            return actual(given, group)
        with mock.patch.object(single_worker, 'layout_delivery', side_effect=refuse_review):
            self.drive(held.job, held.composed, review_stage, 'exceptional')
        failed = episodes.live_of(held.job, self.job_id + '/' + review_stage)['attempt_id']
        self.assertEqual(scheduler.allocation_of(held.job, failed)['release_reason'], 'launch-failed-before-runtime')
        state = attempts.attempt_runtime_of(held.control, failed)
        self.assertEqual((state['execution_runtime'], state['runtime_id'], state['cleanup']), ('not-started', None, 'pending'))
        self.assertTrue(attempts.provider_home_cessation_of(held.control, failed)['ended_before_start'])
        if not ordinary:
            held.composed.close()
        return held, failed

    def mark_done(self, request, reason='Owner dispositions the retained historical failure'):
        from tools import stack_command
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(stack_command.main(installed(['manager', 'mark-done', '--instance', self.places['instance'],
                '--job', self.job_id, '--request-id', request, '--reason', reason])), 0)
        return json.loads(out.getvalue())

    def test_historical_owner_command_preserves_failure_review_and_replays(self):
        from uuid import uuid4
        from baton_v12.job_manager import scheduler, submission, successful_done, owner_phase_start
        from baton_v12.worker_manager import attempts
        held, failed = self.failed_review()
        failure = attempts.attempt_preparation_failure_of(held.control, failed)
        runtime = attempts.attempt_runtime_of(held.control, failed)
        history = {row['stage_id']: episodes.episodes_of(held.job, row['stage_id']) for row in submission.stages_of(held.job, self.job_id)}
        line = self.line(held)
        allocation = scheduler.allocation_of(held.job, failed)
        invocations = list(self.invocations)
        request = str(uuid4())
        done = self.mark_done(request)
        self.assertEqual(done, self.mark_done(request))  # CLI reopens all stores.
        self.assertEqual(successful_done.receipt_of(held.job, self.job_id)['kind'], 'owner-marked')
        with self.assertRaises(ContractRefusal):
            self.mark_done(request, reason='Changed disposition')
        self.assertEqual(failure, attempts.attempt_preparation_failure_of(held.control, failed))
        self.assertEqual(runtime, attempts.attempt_runtime_of(held.control, failed))
        self.assertEqual(line, self.line(held))
        self.assertEqual(allocation, scheduler.allocation_of(held.job, failed))
        self.assertEqual(invocations, self.invocations)
        for stage, before in history.items():
            self.assertEqual(before, episodes.episodes_of(held.job, stage))
        with self.authority() as authority, self.assertRaises(ContractRefusal):
            owner_phase_start.request(held.job, authority, self.job_id, 'design-review',
                operation_id='after-owner-done', actor=done['actor'])
        # This is the actual runtime launch gate, not a claim of no launch.
        adapter = mock.Mock()
        with self.assertRaises(ContractRefusal):
            attempts.request_runtime_start(held.control, adapter, attempt_id=failed)
        adapter.start.assert_not_called()

    def test_missing_failure_or_start_intent_refuses(self):
        from uuid import uuid4
        from baton_v12.worker_manager import attempts, ControlStore
        held, failed = self.failed_review()
        original = attempts.attempt_preparation_failure_of
        with mock.patch.object(attempts, 'attempt_preparation_failure_of', side_effect=lambda store, attempt: None if attempt == failed else original(store, attempt)):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))
        operation = attempts._start_operation_id(attempts._require_attempt(held.control, failed))
        read = ControlStore.operation_record
        def unresolved(store, identity):
            return {'state': 'pending'} if identity == operation else read(store, identity)
        with mock.patch.object(ControlStore, 'operation_record', unresolved):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))

    def test_unresolved_cleanup_live_runtime_and_other_episode_refuse(self):
        from uuid import uuid4
        from baton_v12.worker_manager import attempts
        held, failed = self.failed_review()
        original = attempts.attempt_runtime_of
        for attempt, changes in ((failed, {'cleanup': 'blocked-on-intake'}),
                                 (failed, {'cleanup': 'failed'}),
                                 (failed, {'execution_runtime': 'running', 'runtime_id': 'live-runtime'}),
                                 (held.attempt_id, {'cleanup': 'pending'})):
            with self.subTest(attempt=attempt, changes=changes):
                def observed(store, identity):
                    state = original(store, identity)
                    return dict(state, **changes) if identity == attempt else state
                with mock.patch.object(attempts, 'attempt_runtime_of', observed), self.assertRaises(ContractRefusal):
                    self.mark_done(str(uuid4()))

    def test_missing_wrong_or_unreleased_allocation_refuses(self):
        from uuid import uuid4
        from baton_v12.job_manager import scheduler
        held, failed = self.failed_review()
        allocation = scheduler.allocation_of(held.job, failed)
        for replacement in (None, dict(allocation, episode=allocation['episode'] + 1),
                            dict(allocation, assignment_id='another-attempt'),
                            dict(allocation, allocation_state='reserved'),
                            dict(allocation, release_reason='cleanup-complete')):
            with self.subTest(replacement=replacement):
                with mock.patch.object(scheduler, 'allocation_of', return_value=replacement), self.assertRaises(ContractRefusal):
                    self.mark_done(str(uuid4()))

    def expired_implementation(self):
        """1dc shape: settled producer, implementation episodes 2/3 expired
        while issued, admit receipts, no runtime rows, released allocations.
        All offers/expiry records are produced by real owners; no live calls.
        """
        from baton_v12.job_manager import submission, scheduler, manager
        from baton_v12.worker_manager import offers, events, attempts
        held, failed = self.failed_review(ordinary=True)
        with self.authority() as authority:
            assignment = attempts.attempt_runtime_of(held.control, failed)['assignment']
            authority.session(assignment['participant']).pass_work(dict(expect=assignment, operation_id='fixture-return-to-implementation', to_route='impl'))
        stage = next(s for s in submission.stages_of(held.job, self.job_id) if s['kind'] == 'implementation')
        prior = episodes.live_of(held.job, stage['stage_id'])
        prior = episodes.end_episode(held.job, prior, 'superseded-by-correction', 4)
        worker = self.operations_of(held.composed, 'implementation')
        expired = []
        for number in (2, 3):
            episode = episodes.open_next(held.job, stage['stage_id'], prior)
            bound = episodes.attempting(stage, episode)
            with mock.patch.object(worker, '_deliver_bearer', return_value=None):
                held.composed.admit(bound, submission.job_of(held.job, self.job_id))
            record = held.control.operation_record('offer.issue:' + episode['offer_id'])
            manager._record(held.job, dict(bound, act='admit'), record, 'performed')
            issued = offers._offer_row(held.control, episode['offer_id'])
            offers.expire_overdue(held.control, issued['expires_at'])
            prior = episodes.end_episode(held.job, episode, 'expired', events.offer_state_revision('expired'))
            scheduler.reconcile_allocations(held.job)
            self.assertEqual(prior['episode'], number)
            self.assertIsNone(attempts.attempt_runtime_of(held.control, prior['attempt_id']))
            self.assertEqual(scheduler.allocation_of(held.job, prior['attempt_id'])['release_reason'], 'expired')
            expired.append(prior)
        held.composed.close()
        return held, stage, expired

    def test_preclaim_expiry_episodes_two_and_three_replay_without_rewriting_history(self):
        from uuid import uuid4
        from baton_v12.job_manager import successful_done, scheduler
        from baton_v12.worker_manager import offers, attempts
        held, stage, expired = self.expired_implementation()
        history = episodes.episodes_of(held.job, stage['stage_id'])
        allocations = scheduler.allocation_rows(held.job)
        for episode in expired:
            self.assertTrue(successful_done._released_preclaim_expiry(held.job, held.control, stage, episode))
        self.assertIsNone(successful_done.receipt_of(held.job, self.job_id))
        request = str(uuid4())
        result = self.mark_done(request)
        self.assertEqual(result, self.mark_done(request))
        self.assertEqual(history, episodes.episodes_of(held.job, stage['stage_id']))
        self.assertEqual(allocations, scheduler.allocation_rows(held.job))
        with self.assertRaises(ContractRefusal):
            self.mark_done(request, reason='changed reason')
        for episode in expired:
            with self.assertRaises(ContractRefusal):
                offers.submit_claim(held.control, mock.Mock(), offer_id=episode['offer_id'])
            adapter = mock.Mock()
            with self.assertRaises(ContractRefusal):
                attempts.request_runtime_start(held.control, adapter, attempt_id=episode['attempt_id'])
            adapter.start.assert_not_called()

    def test_07h_a_run_whose_offers_expired_before_claim_is_completed_by_the_installed_command(self):
        """07H round 3 item 1 (review r2 A1): the 1dc shape (offers expired while issued, released allocations,
        no runtime) is not live (`run_states`), so `job complete-run` completes it -- over its failure, which the
        owner may do -- and it is terminal COMPLETED. Real owners and stores; the installed dispatcher."""
        import contextlib
        from baton_v12.job_manager import admission_drain, owner_closure
        held, stage, expired = self.expired_implementation()
        # Nothing executes or is owed: the stale launch intent of the review that failed before runtime holds a
        # released allocation and can never launch. Its failed phases make it terminal (FAILED) ...
        self.assertEqual(admission_drain.run_states(held.job, [self.job_id], admission_drain.observer(held.control))[self.job_id],
                         (False, True, 'failed'))
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        message = 'Implemented on the host after the offers lapsed; see 1dc'
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(['job', 'complete-run', self.work, '--run', self.job_id, '--instance', self.places['instance'],
                                      '--message', message, '--json'])
        self.assertEqual(code, 0, err.getvalue())
        receipt = json.loads(out.getvalue())['receipt']
        self.assertEqual((receipt['completed'], receipt['comment']), (True, message))
        self.assertEqual(owner_closure.receipt_in(held.job._connection, self.job_id), receipt)
        self.assertEqual(admission_drain.run_states(held.job, [self.job_id], admission_drain.observer(held.control))[self.job_id],
                         (False, True, 'completed'))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(['job', 'finish', self.work, '--instance', self.places['instance'], '--json'])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual((json.loads(out.getvalue())['outcome'], json.loads(out.getvalue())['archived']), ('satisfied-elsewhere', True))

    def test_preclaim_expiry_missing_or_inconsistent_proof_refuses(self):
        from uuid import uuid4
        from baton_v12.worker_manager import offers, ControlStore
        from baton_v12.job_manager import successful_done
        held, stage, expired = self.expired_implementation()
        target = expired[-1]
        original = offers._offer_row
        proof = original(held.control, target['offer_id'])
        replacements = [None] + [dict(proof, **change) for change in (
            {'state': 'claimed'}, {'state': 'accepted'}, {'runtime_attempt_id': 'another-attempt'},
            {'work_id': 'another-work'}, {'authority_uuid': 'another-authority'},
            {'participant': 'another-worker'}, {'verifier_spent': 0}, {'claim_generation': 1},
            {'claim_operation_id': 'uncertain-claim'}, {'accepted_at': proof['issued_at']})]
        for replacement in replacements:
            with self.subTest(replacement=replacement):
                with mock.patch.object(offers, '_offer_row', side_effect=lambda store, identity: replacement if identity == target['offer_id'] else original(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        read = ControlStore.operation_record
        key = 'offer.expired:' + target['offer_id']
        record = read(held.control, key)
        for replacement in (None, dict(record, state='refused'), dict(record, result=json.dumps({'offer_id': 'wrong', 'state': 'expired'}))):
            with self.subTest(record=replacement):
                with mock.patch.object(ControlStore, 'operation_record', lambda store, identity: replacement if identity == key else read(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        from baton_v12.job_manager import projection
        for contradictory_key in ('offer.accept:' + target['offer_id'], 'offer.settle:' + target['offer_id']):
            with self.subTest(operation=contradictory_key):
                with mock.patch.object(ControlStore, 'operation_record', lambda store, identity: record if identity == contradictory_key else read(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        receipts_read = projection.receipts_of
        receipts = receipts_read(held.job, stage['stage_id'], target['episode'])
        for replacement in ({}, dict(receipts, claim=receipts['admit']),
                            dict(admit=dict(receipts['admit'], operation_id='offer.issue:wrong'))):
            with self.subTest(receipts=replacement):
                with mock.patch.object(projection, 'receipts_of', side_effect=lambda store, identity, number: replacement if (identity, number) == (stage['stage_id'], target['episode']) else receipts_read(store, identity, number)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        episode_read = episodes.episodes_of
        history = episode_read(held.job, stage['stage_id'])
        for change in ({'ended_state': None}, {'ended_revision': 1}, {'ended_at': None}, {'offer_id': expired[0]['offer_id']}):
            altered = [dict(row, **change) if row['episode'] == target['episode'] else row for row in history]
            with self.subTest(episode=change):
                with mock.patch.object(episodes, 'episodes_of', side_effect=lambda store, identity: altered if identity == stage['stage_id'] else episode_read(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        claim_read = offers.claimed_offers_for
        with mock.patch.object(offers, 'claimed_offers_for', side_effect=lambda store, identity: [dict(proof, state='claimed')] if identity == target['attempt_id'] else claim_read(store, identity)):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))
        self.assertIsNone(successful_done.receipt_of(held.job, self.job_id))

    def test_preclaim_expiry_unreleased_wrong_allocation_or_runtime_refuses(self):
        from uuid import uuid4
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts
        held, stage, expired = self.expired_implementation()
        target = expired[-1]['attempt_id']
        read = scheduler.allocation_of
        allocation = read(held.job, target)
        for replacement in [None] + [dict(allocation, **change) for change in (
                {'stage_id': 'another-stage'}, {'episode': 2}, {'assignment_id': 'another-attempt'},
                {'participant': 'another-worker'}, {'allocation_state': 'reserved'},
                {'release_reason': 'cleanup-complete'})]:
            with self.subTest(allocation=replacement):
                with mock.patch.object(scheduler, 'allocation_of', side_effect=lambda store, identity: replacement if identity == target else read(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        runtime_read = attempts.attempt_runtime_of
        for cleanup in ('pending', 'failed', 'blocked-on-intake'):
            state = dict(attempt_id=target, execution_runtime='not-started', runtime_id=None, cleanup=cleanup, assignment=None)
            with mock.patch.object(attempts, 'attempt_runtime_of', side_effect=lambda store, identity: state if identity == target else runtime_read(store, identity)):
                with self.assertRaises(ContractRefusal):
                    self.mark_done(str(uuid4()))

        with mock.patch.object(scheduler, 'settlement_pending', return_value=True):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))
        rows = scheduler.allocation_rows(held.job)
        outstanding = [dict(row, allocation_state='reserved') if row['assignment_id'] == held.attempt_id else row for row in rows]
        with mock.patch.object(scheduler, 'allocation_rows', side_effect=lambda store, stage_id=None: [row for row in outstanding if stage_id is None or row['stage_id'] == stage_id]):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))

        with mock.patch.object(attempts, 'attempt_runtime_of', side_effect=lambda store, identity: None if identity == held.attempt_id else runtime_read(store, identity)):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))

    def settlement_expired_implementation(self):
        """1dc shape, the accepted half of the pre-claim case: implementation
        episodes 2/3 accepted during admission, never claimed, the exact claim
        identities retired in the Authority at the settlement deadline, episode
        ending `settlement-expired` revision 3, released allocations with
        release_reason `settlement-expired`, and NO runtime rows. A LATER
        retained attempt (episode 4) then really runs the correction and is
        independently accepted. All offers, acceptances, retirements,
        settlements and releases are produced by real owners; no live calls.
        """
        from baton_v12.job_manager import submission, scheduler, manager, sweep
        from baton_v12.worker_manager import offers, events, attempts
        with mock.patch.object(self, 'design_role', 'implementation'):
            held = self.started_design(ordinary=True)
        self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Retained design awaiting independent review.\n', 'harness.py': "print('design')\n"}), 0)
        self.drive(held.job, held.composed, 'implementation', 'completed')
        self.drive(held.job, held.composed, 'review', 'waiting')
        held.review = self.only_attempt(held.composed, 'review')
        self.assertEqual(self.turn(held.control, 'review', held.review, self.mounted(held.composed, 'review', held.review),
            edits={'review-report.json': json.dumps({'schema': 'baton.review-report/1', 'verdict': 'changes-requested', 'findings': 'Correct the code.'})}), 0)
        stage = next(s for s in submission.stages_of(held.job, self.job_id) if s['kind'] == 'implementation')
        # The real correction round ends episode 1 and opens episode 2. Stop
        # sweeping there so episode 2's offer is never claimed.
        episode = None
        for _ in range(8):
            sweep(held.job, held.composed, now=fixtures.NOW)
            episode = episodes.live_of(held.job, stage['stage_id'])
            if episode is not None and episode['episode'] == 2:
                break
        self.assertEqual(episode['episode'], 2)
        retired = []
        for number in (2, 3):
            bound = episodes.attempting(stage, episode)
            # Real admission: the single worker accepts the delivered bearer
            # synchronously, inside this admit call.
            held.composed.admit(bound, submission.job_of(held.job, self.job_id))
            accepted = offers._offer_row(held.control, episode['offer_id'])
            self.assertEqual(accepted['state'], 'accepted')
            manager._record(held.job, dict(bound, act='admit'),
                held.control.operation_record('offer.issue:' + episode['offer_id']), 'performed')
            # The settlement deadline is reached and the exact frozen claim
            # identity is retired in the real Authority; nothing ever claims.
            settled = held.composed.settle_offer(bound, now=accepted['settle_by'])
            self.assertEqual((settled['state'], settled['reason']),
                             ('settlement-expired', "the manager lost this claim's result"))
            if number == 2:
                # One episode keeps the sweep-recorded claim receipt; the other
                # models the ending applying before any receipt adoption.
                manager._record(held.job, dict(bound, act='claim'),
                    held.control.operation_record('offer.settle:' + episode['offer_id']), 'refused')
            ended = episodes.end_episode(held.job, episode, 'settlement-expired',
                                         events.offer_state_revision('settlement-expired'))
            scheduler.reconcile_allocations(held.job)
            self.assertEqual((ended['episode'], ended['ended_state'], ended['ended_revision']),
                             (number, 'settlement-expired', 3))
            self.assertIsNone(attempts.attempt_runtime_of(held.control, ended['attempt_id']))
            self.assertEqual(scheduler.allocation_of(held.job, ended['attempt_id'])['release_reason'], 'settlement-expired')
            with self.authority() as authority:
                record = authority.operation_record(accepted['claim_operation_id'])
                self.assertEqual((record['state'], record['detail']['disposition']),
                                 ('retired', 'settlement-expired'))
            retired.append(ended)
            if number == 2:
                episode = episodes.open_next(held.job, stage['stage_id'], ended)
        # The later retained attempt: episode 4 really runs the correction and
        # an independent review accepts it.
        fourth = episodes.open_next(held.job, stage['stage_id'], retired[-1])
        self.drive(held.job, held.composed, 'implementation', 'waiting', ticks=14)
        correction = self.only_attempt_of(held.composed, 'implementation', exclude=held.attempt_id)
        self.assertEqual(correction, fourth['attempt_id'])
        self.assertEqual(self.turn(held.control, 'implementation', correction,
            self.mounted(held.composed, 'implementation', correction),
            edits={'harness.py': "print('corrected code')\n"}), 0)
        self.drive(held.job, held.composed, 'review', 'waiting', ticks=14)
        final = self.only_attempt_of(held.composed, 'review', exclude=held.review)
        self.assertEqual(self.turn(held.control, 'review', final, self.mounted(held.composed, 'review', final),
            edits={'review-report.json': json.dumps({'schema': 'baton.review-report/1', 'verdict': 'accepted', 'findings': 'Code independently checked.'})}), 0)
        self.drive(held.job, held.composed, 'review', 'completed', ticks=14)
        for _ in range(8):
            sweep(held.job, held.composed, now=fixtures.NOW)
        runtime = attempts.attempt_runtime_of(held.control, fourth['attempt_id'])
        self.assertEqual((runtime['execution_runtime'], runtime['cleanup']), ('destroyed', 'retained'))
        self.assertEqual(scheduler.allocation_of(held.job, fourth['attempt_id'])['release_reason'], 'cleanup-retained')
        held.composed.close()
        return held, stage, retired

    def archive(self, request):
        from tools import stack_command
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(stack_command.main(['job', 'archive', self.work, '--instance', self.places['instance'],
                '--request-id', request, '--json']), 0)
        return json.loads(out.getvalue())

    def test_settlement_expiry_episodes_two_and_three_done_replay_and_archive(self):
        """Positive fixture: episode ending `settlement-expired` (revision 3)
        and allocation release_reason `settlement-expired`."""
        from uuid import uuid4
        from baton_v12.job_manager import successful_done, scheduler
        from baton_v12.worker_manager import offers, attempts
        held, stage, retired = self.settlement_expired_implementation()
        history = episodes.episodes_of(held.job, stage['stage_id'])
        allocations = scheduler.allocation_rows(held.job)
        self.assertIsNone(successful_done.receipt_of(held.job, self.job_id))
        # On d08864418 this very call raises the field refusal
        # 'mark-done lacks settled runtime evidence'; the candidate repairs it.
        request = str(uuid4())
        result = self.mark_done(request)
        with self.authority() as authority:
            for episode in retired:
                self.assertTrue(successful_done._released_settlement_expiry(held.job, authority, held.control, stage, episode))
                self.assertFalse(successful_done._released_preclaim_expiry(held.job, held.control, stage, episode))
        # d08864418's gate, reproduced on the candidate: without the
        # settlement-expiry proof this history refuses with that exact refusal.
        with mock.patch.object(successful_done, '_released_settlement_expiry', return_value=False):
            with self.assertRaisesRegex(ContractRefusal, 'mark-done lacks settled runtime evidence'):
                self.mark_done(str(uuid4()), reason='a second disposition the gate refuses')
        self.assertEqual(result, self.mark_done(request))  # CLI reopens all stores.
        self.assertEqual(successful_done.receipt_of(held.job, self.job_id)['kind'], 'owner-marked')
        with self.assertRaises(ContractRefusal):
            self.mark_done(request, reason='changed reason')
        self.assertEqual(history, episodes.episodes_of(held.job, stage['stage_id']))
        self.assertEqual(allocations, scheduler.allocation_rows(held.job))
        for episode in retired:
            with self.assertRaises(ContractRefusal):
                offers.submit_claim(held.control, mock.Mock(), offer_id=episode['offer_id'])
            adapter = mock.Mock()
            with self.assertRaises(ContractRefusal):
                attempts.request_runtime_start(held.control, adapter, attempt_id=episode['attempt_id'])
            adapter.start.assert_not_called()
        archive = str(uuid4())
        receipt = self.archive(archive)
        self.assertTrue(receipt['archived'])
        self.assertEqual(self.archive(archive)['result'], 'already archived')
        self.assertEqual(result, self.mark_done(request))
        self.assertEqual(history, episodes.episodes_of(held.job, stage['stage_id']))

    def test_settlement_expiry_missing_or_inconsistent_proof_refuses(self):
        from uuid import uuid4
        from baton_v12.authority import Authority
        from baton_v12.worker_manager import offers, ControlStore
        from baton_v12.job_manager import successful_done
        held, stage, retired = self.settlement_expired_implementation()
        target = retired[-1]
        original = offers._offer_row
        proof = original(held.control, target['offer_id'])
        replacements = [None] + [dict(proof, **change) for change in (
            {'state': 'claimed'}, {'state': 'accepted'}, {'state': 'expired'},
            {'runtime_attempt_id': 'another-attempt'}, {'work_id': 'another-work'},
            {'authority_uuid': 'another-authority'}, {'participant': 'another-worker'},
            {'verifier_spent': 0}, {'claim_generation': 1}, {'claim_event_seq': 7},
            {'claim_operation_id': 'uncertain-claim'}, {'accepted_at': None},
            {'settle_by': None}, {'decided_at': None},
            {'decision_reason': 'another account of the ending'})]
        for replacement in replacements:
            with self.subTest(replacement=replacement):
                with mock.patch.object(offers, '_offer_row', side_effect=lambda store, identity: replacement if identity == target['offer_id'] else original(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        read = ControlStore.operation_record
        settle_key = 'offer.settle:' + target['offer_id']
        accept_key = 'offer.accept:' + target['offer_id']
        settle_record = read(held.control, settle_key)
        accept_record = read(held.control, accept_key)
        for key, replacement in (
                (settle_key, None), (settle_key, dict(settle_record, state='refused')),
                (settle_key, dict(settle_record, result=json.dumps({'offer_id': target['offer_id'], 'state': 'claimed'}))),
                (settle_key, dict(settle_record, result=json.dumps({'offer_id': 'wrong', 'state': 'settlement-expired'}))),
                (accept_key, None), (accept_key, dict(accept_record, state='pending')),
                (accept_key, dict(accept_record, result=json.dumps({'offer_id': target['offer_id'], 'state': 'accepted'}))),
                ('offer.expired:' + target['offer_id'], settle_record)):
            with self.subTest(operation=key, record=replacement):
                with mock.patch.object(ControlStore, 'operation_record', lambda store, identity, key=key, replacement=replacement: replacement if identity == key else read(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        retirement_read = Authority.operation_record
        claim_operation = proof['claim_operation_id']
        retirement = None
        with self.authority() as authority:
            retirement = authority.operation_record(claim_operation)
        for replacement in (None, dict(retirement, state='committed'),
                            dict(retirement, signature='another-signature'),
                            dict(retirement, detail=dict(retirement['detail'], disposition='claim-refused')),
                            dict(retirement, detail=dict(retirement['detail'], reason='another reason')),
                            dict(retirement, detail=None)):
            with self.subTest(retirement=replacement):
                with mock.patch.object(Authority, 'operation_record', lambda authority, identity, replacement=replacement: replacement if identity == claim_operation else retirement_read(authority, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        from baton_v12.job_manager import projection
        receipts_read = projection.receipts_of
        receipts = receipts_read(held.job, stage['stage_id'], retired[0]['episode'])
        for replacement in ({}, dict(receipts, claim=dict(receipts['claim'], state='performed')),
                            dict(receipts, claim=dict(receipts['claim'], operation_id='offer.settle:wrong')),
                            dict(receipts, admit=dict(receipts['admit'], operation_id='offer.issue:wrong'))):
            with self.subTest(receipts=replacement):
                with mock.patch.object(projection, 'receipts_of', side_effect=lambda store, identity, number: replacement if (identity, number) == (stage['stage_id'], retired[0]['episode']) else receipts_read(store, identity, number)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        episode_read = episodes.episodes_of
        history = episode_read(held.job, stage['stage_id'])
        for change in ({'ended_state': None}, {'ended_state': 'expired', 'ended_revision': 3},
                       {'ended_revision': 1}, {'ended_at': None}, {'offer_id': retired[0]['offer_id']}):
            altered = [dict(row, **change) if row['episode'] == target['episode'] else row for row in history]
            with self.subTest(episode=change):
                with mock.patch.object(episodes, 'episodes_of', side_effect=lambda store, identity: altered if identity == stage['stage_id'] else episode_read(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        claim_read = offers.claimed_offers_for
        with mock.patch.object(offers, 'claimed_offers_for', side_effect=lambda store, identity: [dict(proof, state='claimed')] if identity == target['attempt_id'] else claim_read(store, identity)):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))
        self.assertIsNone(successful_done.receipt_of(held.job, self.job_id))

    def test_settlement_expiry_unreleased_wrong_allocation_or_runtime_refuses(self):
        from uuid import uuid4
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import attempts
        held, stage, retired = self.settlement_expired_implementation()
        target = retired[-1]['attempt_id']
        read = scheduler.allocation_of
        allocation = read(held.job, target)
        for replacement in [None] + [dict(allocation, **change) for change in (
                {'stage_id': 'another-stage'}, {'episode': 2}, {'assignment_id': 'another-attempt'},
                {'participant': 'another-worker'}, {'allocation_state': 'reserved'},
                {'release_reason': 'expired'}, {'release_reason': 'cleanup-complete'})]:
            with self.subTest(allocation=replacement):
                with mock.patch.object(scheduler, 'allocation_of', side_effect=lambda store, identity: replacement if identity == target else read(store, identity)):
                    with self.assertRaises(ContractRefusal):
                        self.mark_done(str(uuid4()))
        runtime_read = attempts.attempt_runtime_of
        for cleanup in ('pending', 'failed', 'blocked-on-intake'):
            state = dict(attempt_id=target, execution_runtime='not-started', runtime_id=None, cleanup=cleanup, assignment=None)
            with mock.patch.object(attempts, 'attempt_runtime_of', side_effect=lambda store, identity: state if identity == target else runtime_read(store, identity)):
                with self.assertRaises(ContractRefusal):
                    self.mark_done(str(uuid4()))
        with mock.patch.object(scheduler, 'settlement_pending', return_value=True):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))
        rows = scheduler.allocation_rows(held.job)
        outstanding = [dict(row, allocation_state='reserved') if row['assignment_id'] == held.attempt_id else row for row in rows]
        with mock.patch.object(scheduler, 'allocation_rows', side_effect=lambda store, stage_id=None: [row for row in outstanding if stage_id is None or row['stage_id'] == stage_id]):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))
        with mock.patch.object(attempts, 'attempt_runtime_of', side_effect=lambda store, identity: None if identity == held.attempt_id else runtime_read(store, identity)):
            with self.assertRaises(ContractRefusal):
                self.mark_done(str(uuid4()))


class RecoveryExclusionFamilies(unittest.TestCase):
    """02R: an owner-start settlement that confirms an existing removal is not a second one."""

    def exclusion(self, **families):
        from baton_v12.worker_manager import attempts, deadlines, intake, review_cycles
        readers = dict(abandoned='abandonment_cleanup_of', ordinary='cleanup_of', **{'owner-start': 'owner_start_cleanup_of'})
        with mock.patch.object(attempts, 'attempt_runtime_of', return_value={'execution_runtime': 'destroyed', 'cleanup': 'retained'}), \
                mock.patch.object(deadlines, 'deadline_cleanup_of', return_value=families.get('deadline')):
            with mock.patch.multiple(intake, **{name: mock.Mock(return_value=families.get(family)) for family, name in readers.items()}):
                return review_cycles._recovery_exclusion(object(), 'attempt-a', 'sha256:' + '0' * 64, 'probe')

    def test_confirming_owner_start_collapses_onto_the_one_removal(self):
        from baton_v12.contracts import digest
        ordinary = {'operation': 'runtime.destroy:attempt-a'}
        confirming = {'cleanup': 'retained', 'state': 'absent', 'kept': [], 'directory_custody': None,
                      'why': 'owner settlement of an already removed execution'}
        alone = digest({'family': 'ordinary', 'proof': ordinary})
        self.assertEqual(self.exclusion(ordinary=ordinary), alone)
        for name, record in (('marked', dict(confirming, confirms='committed-removal')), ('legacy', confirming)):
            with self.subTest(name):
                try:
                    self.assertEqual(self.exclusion(ordinary=ordinary, **{'owner-start': record}), alone)
                except ContractRefusal as refusal:
                    self.fail('confirming owner-start was counted as a second removal: ' + str(refusal))
        # An owner-start record alone remains the single proof.
        self.assertEqual(self.exclusion(**{'owner-start': confirming}), digest({'family': 'owner-start', 'proof': confirming}))
        # Two genuinely independent removals still refuse.
        independent = dict(confirming, why='owner retained ended execution')
        for others in ({'ordinary': ordinary, 'abandoned': {'operation': 'abandon'}},
                       {'ordinary': ordinary, 'owner-start': independent},
                       {'ordinary': ordinary, 'abandoned': {'operation': 'abandon'}, 'owner-start': confirming}):
            with self.subTest(sorted(others)), self.assertRaisesRegex(ContractRefusal, 'exactly one is required'):
                self.exclusion(**others)


class CancelRetiresPendingStart(unittest.TestCase):
    """Work 039: a completed cancel retires the Run's unadmitted owner Starts.

    Live shape (Runs 75a622a3, 23a3e9b2): a pre-launch refusal, an owner Start
    reserved but never admitted, then `cancel-job`. Real Run, Worker Manager and
    Authority owners; the provider and engine are the fixture's simulations.
    """

    def fixture(self):
        case = OwnerPhaseStart('test_ended_implementation_can_start_again')
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.failed = case.prelaunch_refused_implementation()[0]
        return case

    def unadmitted_start(self, case, operation):
        """The reservation commits; custody preparation refuses before any
        Authority routing, as on the live Runs."""
        from contextlib import redirect_stdout, redirect_stderr
        from baton_v12.worker_manager import owner_phase_start as custody
        from tools import stack_command
        refused = ContractRefusal('refused', 'precondition', 'Start needs exact retained writer custody')
        args = ['run', 'start-phase', case.JOB_ID, '--instance', case.places['instance'],
                '--phase', 'implementation', '--request-id', operation, '--body', 'Continue.']
        with mock.patch.object(custody, 'prepare', side_effect=refused), \
                mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            try:
                code = stack_command.main(args)
            except (ContractRefusal, SystemExit):
                code = 1
        self.assertNotEqual(code, 0)

    def cancelled(self, case):
        from baton_v12.job_manager import cancellation, sweep
        cancellation.request(case.job, job_id=case.JOB_ID, reason='Owner cancels the pre-launch failure')
        case.reconnect()
        for _ in range(3):
            sweep(case.job, case.ops, now=fixtures.NOW)

    def observed(self, case):
        from baton_v12.job_manager import cancellation, owner_phase_start, start_withdrawal
        from tools import replace_run
        report = cancellation.report(case.job, case.JOB_ID, now='2099-01-01T00:00:00.000Z',
            observed_of=lambda entry: cancellation.observed_from(case.control, entry['attempt']['attempt_id']))
        # This fixture's Job is not an Authority-selected Run, so the
        # replacement barrier always holds here; only the owner-Start and
        # cancellation reasons are this Work's (ReplaceRunCommand covers the
        # accepted replace-run end to end).
        with Authority.open(case.authority_path, expected_authority_uuid=case.config['authority_uuid']) as authority:
            live = replace_run.live_reason(case.job, case.control, authority, work_id=case.work, run=case.JOB_ID)
        return dict(shutdown=report['shutdown'], pending=owner_phase_start.pending(case.job, case.JOB_ID),
                    history=start_withdrawal.views(case.job, case.JOB_ID), live=live)

    def test_cancel_retires_pending_start_and_the_run_ends(self):
        from baton_v12.job_manager import owner_phase_start
        from tools import job_observation
        case = self.fixture()
        self.unadmitted_start(case, 'start-before-cancel')
        self.assertEqual(len(owner_phase_start.pending(case.job, case.JOB_ID)), 1)
        self.cancelled(case)
        seen = self.observed(case)
        self.assertEqual(seen['shutdown'], 'complete')
        self.assertEqual(seen['pending'], [])
        self.assertEqual([entry['state'] for entry in seen['history']], ['retired-by-cancellation'])
        retired = seen['history'][0]['retirement']
        self.assertEqual((retired['trigger'], retired['reason']), ('operator', 'Owner cancels the pre-launch failure'))
        self.assertEqual(seen['live'], 'Run job-a is live: selection moved or Job satisfied (0000000a-W1)')
        # Visible in view: the phase names the retired Start and its cancel.
        from baton_v12.job_manager import status as projected
        document = projected(case.job, case.ops, observed_at=fixtures.NOW)
        job = next(one for one in document['jobs'] if one['job_id'] == case.JOB_ID)
        stage = next(one for one in job['stages'] if one['stage_id'] == case.JOB_ID + '/implementation')
        self.assertEqual(stage['owner_start_pending'], [])
        view = job_observation.job_view(document, job)
        facts = [fact for phase in view['phases'] for fact in phase.get('facts', [])]
        self.assertIn('Retired by cancellation at ' + retired['requested_at'] + '; reason: "Owner cancels the pre-launch failure"', facts)
        # A Start requested after the cancel is refused and never pending.
        self.unadmitted_start(case, 'start-after-cancel')
        self.assertEqual(owner_phase_start.pending(case.job, case.JOB_ID), [])
        self.assertEqual(len(owner_phase_start.selections(case.job, case.JOB_ID)), 0)

    def test_replay_is_idempotent(self):
        case = self.fixture()
        self.unadmitted_start(case, 'start-before-cancel')
        self.cancelled(case)
        first = self.observed(case)
        self.assertNotIn('owner Start', first['live'])
        self.unadmitted_start(case, 'start-before-cancel')  # exact replay of the original request
        case.ops.close()
        self.cancelled(case)  # replayed cancel and further passes
        again = self.observed(case)
        # The replayed request adds only its own refusal; retirement is unchanged.
        self.assertEqual((again['shutdown'], again['pending'], again['live']), (first['shutdown'], first['pending'], first['live']))
        self.assertEqual([(one['selection'], one['state'], one['retirement']) for one in again['history']],
                         [(one['selection'], one['state'], one['retirement']) for one in first['history']])

    def test_admitted_start_keeps_the_cancel_path(self):
        from baton_v12.job_manager import cancellation, owner_phase_start, start_withdrawal
        case = self.fixture()
        selected = case.select('implementation', 'admitted-start', 'Continue.')
        case.reconnect()
        case.drive(case.job, case.ops, 'implementation', 'waiting')
        case.ops.close()
        self.cancelled(case)
        history = start_withdrawal.views(case.job, case.JOB_ID)
        self.assertEqual([(entry['state'], entry.get('retirement', 'absent')) for entry in history], [('admitted', None)])
        self.assertEqual(owner_phase_start.for_attempt(case.job, case.JOB_ID, selected['attempt_id'])['operation_id'], selected['operation_id'])
        report = cancellation.report(case.job, case.JOB_ID, now='2099-01-01T00:00:00.000Z',
            observed_of=lambda entry: cancellation.observed_from(case.control, entry['attempt']['attempt_id']))
        target = next(one for one in report['targets'] if one['attempt_id'] == selected['attempt_id'])
        self.assertNotIn(target['state'], ('fenced-unstarted', 'retired-before-admission'))


class RefusalExits(unittest.TestCase):
    """Work 03P, owner rule NO DEAD ENDS: each refusal names its exit."""

    def test_failed_review_attachment_refusal_names_cancel_then_replace(self):
        from baton_v12.worker_manager import attempts, owner_phase_start as custody, review_cycles
        lines = mock.Mock(fetchall=mock.Mock(return_value=[{'line_id': 'line-1'}]))
        active = mock.Mock(fetchall=mock.Mock(return_value=[{'runtime_attempt_id': 'attempt-r', 'checkpoint_id': 'cp-1'}]))
        store = mock.Mock()
        store._connection.execute.side_effect = [lines, active]
        with mock.patch.object(attempts, 'runtime_recovery_inventory', return_value=[]), \
                mock.patch.object(review_cycles, 'line_of', return_value=dict(line_id='line-1', current_checkpoint_id='cp-1', state='reviewing')):
            with self.assertRaises(ContractRefusal) as refused:
                custody.inspect(store, authority_uuid='a', work_id='w', attempt_ids=[])
        self.assertIn('active review attachment', refused.exception.message)
        self.assertIn('job cancel', refused.exception.message)
        self.assertIn('job replace-run', refused.exception.message)

    def test_unknown_verification_status_refusal_names_cancel_then_replace(self):
        from baton_v12.job_manager import failure_analysis
        from baton_v12.worker_manager import failure_cause
        members = dict(declared_ending=(True, failure_analysis.TRIGGER_ENDING), verification_attempted=(True, True),
                       verification_status=(False, None))
        with mock.patch.object(failure_cause, 'attempt_failure_cause_of', return_value=object()), \
                mock.patch.object(failure_cause, 'declaration_of', return_value=members), \
                mock.patch.object(failure_cause, 'decode', side_effect=lambda value: value):
            with self.assertRaises(ContractRefusal) as refused:
                failure_analysis._declared(None, 'attempt-8efa3c3a', dict(status=1))
        self.assertIn('no verification exit status', refused.exception.message)
        self.assertIn('job cancel', refused.exception.message)
        self.assertIn('job replace-run', refused.exception.message)

    def test_replace_run_dispatch_hold_refusal_names_its_exit(self):
        from tools import replace_run
        from baton_v12.job_manager import scheduler
        document = dict(jobs=[dict(job_id='run-1', stages=[dict(kind='implementation', state='exceptional')], cancellation=dict(shutdown='complete'))])
        hold = dict(kind='dispatch intent requires reconciliation', identity='instance.dispatch-intent:launch:attempt-x')
        with mock.patch.object(replace_run.projection, 'status', return_value=document), \
                mock.patch.object(scheduler, 'replacement_barrier', return_value=dict(holds=[hold])):
            reason = replace_run.live_reason(mock.Mock(_now=lambda: 'now'), None, None, work_id='w', run='run-1')
        # 082: the one renderer prints the whole installed argv, a template for the unknown instance.
        self.assertIn("`baton-v12-stack job status w --instance '<instance.json>'`", reason)
        self.assertIn('`attempt diagnostics`', reason)
        self.assertIn('same --request-id', reason)
        offer = dict(kind='offer requires settlement', identity='offer-x')
        with mock.patch.object(replace_run.projection, 'status', return_value=document), \
                mock.patch.object(scheduler, 'replacement_barrier', return_value=dict(holds=[offer])):
            reason = replace_run.live_reason(mock.Mock(_now=lambda: 'now'), None, None, work_id='w', run='run-1')
        for named in ('job cancel', 'job cancel-status', 'same --request-id'):
            self.assertIn(named, reason)

    def test_status_offers_cancel_then_replace_for_a_failed_review(self):
        from tools import job_observation
        stages = [dict(stage_id='run-1/implementation', kind='implementation', work_id='W1'),
                  dict(stage_id='run-1/review', kind='review', work_id='W1')]
        phases = [dict(stage_id='run-1/implementation', state='awaiting-answer', live_attempt=None),
                  dict(stage_id='run-1/review', state='exceptional', live_attempt=None)]
        actions = job_observation.decision_actions(dict(job_id='run-1', stages=stages), phases)
        self.assertEqual([one['command'] for one in actions if one['phase'] == 'run-1/review'],
                         ['job cancel W1 --instance <instance> --reason <reason>; job replace-run W1 --instance <instance> '
                          '--expect-run run-1 --request-id <fresh-uuid> --reason <reason>'])
        cancelled = job_observation.decision_actions(dict(job_id='run-1', stages=stages, cancellation=dict(shutdown='complete')), phases)
        self.assertEqual([one['command'] for one in cancelled if one['phase'] == 'run-1/review'],
                         ['job replace-run W1 --instance <instance> --expect-run run-1 --request-id <fresh-uuid> --reason <reason>'])


class TheRecoveredProducerIsReadFromFrozenRecords(unittest.TestCase):
    """084C3 (review r2 C-c): a Start's failed-input recovery classifies the selected stage and selects its exact
    producer from the Job's frozen records, whatever the team named its stages."""

    def test_a_team_producer_and_the_producer_its_review_judges(self):
        from types import MappingProxyType
        from unittest import mock
        from baton_v12.job_manager import owner_phase_start as selected_start, stage_roles

        def record(key, kind, depends_on=()):
            return MappingProxyType({"key": key, "name": key.title(), "role": key, "kind": kind,
                                     "depends_on": tuple(depends_on), "workers": "team"})
        stages = (record("draft", "produce"), record("qa", "review", ("draft",)))
        with mock.patch.object(stage_roles, "job_stages", return_value=stages):
            self.assertEqual(selected_start.recovered_producer(None, "job-t", "draft"), (stages[0], stages[0]))
            self.assertEqual(selected_start.recovered_producer(None, "job-t", "qa"), (stages[1], stages[0]))
            self.assertEqual(selected_start.recovered_producer(None, "job-t", "publication"), (None, None))


class HandInOfAnUnpublishedWriter(OwnerPhaseStart):
    """0A7 (Drift 00J, owner 2026-12-24): the owner hands a writer that never published in to review. Its provider
    turn TIMES OUT (a deterministic provider raising `subprocess.TimeoutExpired`, with the turn's files kept): the
    ending seals `unable` and the writer stays active on its `writing` line, never released; the owner settles it
    with `run settle-attempt`. `run start-phase R --phase review --candidate --verification --body` then publishes
    the checkpoint at the exact retained head through the never-released-writer freeze and opens review on it, with
    the owner verification as its input. Only this class's own tests run here."""
    for _name in [one for one in dir(OwnerPhaseStart) if one.startswith('test_')]:
        locals()[_name] = None
    del _name

    def filtered_engine(self):
        """As test_implementation_retry_on_a_dirty_private_line: no custody-helper containers."""
        real_engine = type(self.engine).__call__
        def filtered(engine, argv, **kwargs):
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return real_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), '__call__', filtered))

    def profile(self):
        return stage_execution._profile_of(self.composed_document(line_declared_base=self.base), None)

    def writing_line(self, *, timed_out=True):
        """`(attempt, writer, line)`: the implementation writer, its provider turn timed out, sealed and settled when
        TIMED_OUT, else still running."""
        import subprocess
        import claude_agent
        from baton_v12.job_manager import sweep
        from baton_v12.worker_manager import attempts, frozen_output_of, review_cycles
        self.filtered_engine()
        self.reconnect()
        self.drive(self.job, self.ops, 'implementation', 'waiting')
        attempt = self.only_attempt(self.ops, 'implementation')
        if timed_out:
            original, timeouts = self.provider, []
            def timing_out(*args, **kwargs):
                run = original(*args, **kwargs)
                def invoke(argv, **options):
                    if argv[0] == claude_agent.PROVIDER_PROGRAM:
                        Path(options['cwd'], 'harness.py').write_text("print('kept work of a writer that timed out')\n")
                        timeouts.append(list(argv))
                        raise subprocess.TimeoutExpired(argv, options.get('timeout') or 1)
                    return run(argv, **options)
                return invoke
            # The field shape (Drift 00J; test_cancel_retained_proposal's timeout): the ending seals `unable` and the
            # timed-out turn's model attribution is HELD (`model-attribution-invalid`: the provider reported nothing),
            # which stops the ending before `release_writer` (`review_driver`): the writer is never released and keeps
            # its writing line. SIMULATED: this fixture selects no attribution, so only that one assessment is
            # answered held at its owner; the timeout, sealing, settlement, freeze and review are real.
            from baton_v12.worker_manager import model_attribution
            real_assess = model_attribution.assess
            def held_timeout(control, attempt_id, frozen):
                if attempt_id != attempt:
                    return real_assess(control, attempt_id, frozen)
                return dict(attempt_id=attempt_id, outcome='held', cause='model-attribution-invalid',
                            result_id=frozen['result_id'], manifest_digest=frozen['manifest_digest'])
            with mock.patch.object(self, 'provider', timing_out):
                self.turn(self.control, 'implementation', attempt, self.mounted(self.ops, 'implementation', attempt))
            with mock.patch.object(model_attribution, 'assess', held_timeout):
                sweep(self.job, self.ops, now=fixtures.NOW)
            self.assertEqual(frozen_output_of(self.control, attempt)['disposition'], 'unable')
            self.assertEqual(len(timeouts), 1)
        self.ops.close()
        if timed_out:
            self.engine.stopped = True
            self.settle_exact(attempt, phase='implementation', operation='settle-timed-out')
            self.assertEqual(attempts.attempt_runtime_of(self.control, attempt)['cleanup'], 'retained')
        writer = review_cycles.writer_for_attempt(self.control, attempt_id=attempt,
                                                  generation=attempts.assignment_of(self.control, attempt)['generation'])
        line = review_cycles.line_of(self.control, writer['line_id'])
        # Never released: the timed-out writer still holds its writing line.
        self.assertEqual((writer['state'], line['state']), ('active', 'writing'))
        return attempt, writer, line

    def files(self, attempt, base, head, *, name='hand-in'):
        candidate, verification = Path(self.root, name + '-candidate.json'), Path(self.root, name + '-verification.json')
        candidate.write_text(json.dumps(dict(attempt_id=attempt, base=base, head=head, correction=None)))
        verification.write_text(json.dumps(dict(schema='baton.owner-verification/1', attempt_id=attempt, base=base, head=head,
            argv=['just', 'test-one', 'tests.example'], status=0, supplier='deterministic fixture',
            context='the writer timed out before handing in', report='focused tests pass')))
        return candidate, verification

    def hand_in(self, operation, candidate=None, verification=None, body='Hand in the timed-out writer'):
        from contextlib import redirect_stdout
        from tools import stack_command
        args = ['run', 'start-phase', self.JOB_ID, '--instance', self.places['instance'], '--phase', 'review', '--request-id', operation]
        args += [] if candidate is None else ['--candidate', str(candidate)]
        args += [] if verification is None else ['--verification', str(verification)]
        args += [] if body is None else ['--body', body]
        stream = io.StringIO()
        with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(stream):
            self.assertEqual(stack_command.main(args), 0)
        return json.loads(stream.getvalue())

    def refused(self, operation, candidate=None, verification=None, body='Hand in the timed-out writer'):
        """The refusal of a hand-in Start, raised by the Start owner itself (`owner_phase_start.start`); BODY None
        omits `--body`."""
        from tools import owner_phase_start as command
        given = command.operands(['--instance', self.places['instance'], '--job', self.JOB_ID, '--phase', 'review',
                                  '--request-id', operation] + ([] if body is None else ['--body', body])
                                 + ([] if candidate is None else ['--candidate', str(candidate)])
                                 + ([] if verification is None else ['--verification', str(verification)]))
        with self.assertRaises(ContractRefusal) as caught:
            command.start(given.pop('instance'), **given, clock=lambda: fixtures.NOW)
        return caught.exception

    def assertHandInExits(self, refusal):
        from baton_v12 import exits
        given = exits.exits_of(refusal)
        self.assertEqual([one['label'] for one in given], ['hand in', 'resume the writer'], str(refusal))
        self.assertEqual(given[0]['command'][given[0]['command'].index('--phase') + 1], 'review')
        self.assertIn('--candidate', given[0]['command'])
        self.assertIn('--verification', given[0]['command'])
        self.assertEqual(given[1]['command'][given[1]['command'].index('--phase') + 1], 'implementation')
        return given

    def assertUntouched(self, writer, line):
        from baton_v12.worker_manager import review_cycles
        self.assertEqual(review_cycles.writer_of(self.control, writer['writer_id'])['state'], 'active')
        self.assertEqual(review_cycles.line_of(self.control, line['line_id'])['state'], 'writing')

    def test_a_settled_timed_out_writer_is_handed_in_and_its_review_opens_on_that_head(self):
        """Positive and replay: after a real provider timeout and its settlement the review Start publishes the
        checkpoint at the retained head, binds the owner verification as the adoption's evidence, opens review on
        that checkpoint, and an identical retry replays."""
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.job_manager import manual_direction
        from baton_v12.worker_manager import review_cycles
        attempt, writer, line = self.writing_line()
        head = self.profile().head_of(line['line_path'])
        self.assertNotEqual(head, line['declared_base'])
        candidate, verification = self.files(attempt, line['declared_base'], head)
        started = self.hand_in('hand-in', candidate, verification)
        self.assertEqual(started['stage_id'], self.JOB_ID + '/review')
        self.assertNotEqual(started['attempt_id'], attempt)
        held = review_cycles.line_of(self.control, line['line_id'])
        checkpoint = review_cycles.checkpoint_of(self.control, held['current_checkpoint_id'])
        self.assertEqual(held['state'], 'review-ready')
        self.assertEqual((checkpoint['state'], checkpoint['writer_id']), ('frozen', writer['writer_id']))
        self.assertEqual((checkpoint['evidence']['base'], checkpoint['evidence']['head']), (line['declared_base'], head))
        self.assertEqual(checkpoint['fence']['intent']['kind'], review_cycles.RECOVERY_FENCE_KIND)
        self.assertEqual(review_cycles.writer_of(self.control, writer['writer_id'])['revocation_reason'], review_cycles.RECOVERED_REVOCATION)
        adoption = started['adoption']
        self.assertEqual(adoption['checkpoint_id'], checkpoint['checkpoint_id'])
        self.assertEqual(adoption['custody']['kind'], 'hand-in')
        self.assertEqual(adoption['verification']['digest'], digest_of_bytes(verification.read_bytes()))
        self.assertEqual(adoption['verification']['document']['head'], head)
        self.assertTrue(manual_direction.handing_in(self.control, started['candidate']))
        # Replay: the identical request answers the same record; other operands under its id refuse.
        self.assertEqual(self.hand_in('hand-in', candidate, verification), started)
        with self.assertRaisesRegex(ContractRefusal, 'different operands'):
            self.hand_in('hand-in', candidate, verification, body='Another reason')
        # The review opens on that checkpoint: it is dispatched and attached to the handed-in head.
        self.reconnect()
        self.drive(self.job, self.ops, 'review', 'waiting')
        review = self.only_attempt(self.ops, 'review')
        self.assertEqual(review, started['attempt_id'])
        prepared = self.worker_of(self.ops, 'review').stage._prepared[review]
        self.assertEqual(review_cycles.review_of(self.control, prepared['attachment_id'])['checkpoint_id'], checkpoint['checkpoint_id'])

    def test_wrong_head_missing_verification_and_no_candidate_refuse_with_the_hand_in_exits(self):
        """Negative: a candidate naming another head, a hand-in without its owner verification, and a plain review
        Start each refuse with the hand-in exits as data, the writer and line untouched; the printed hand-in exit,
        completed with the owner's files, is the command that hands in."""
        attempt, writer, line = self.writing_line()
        head = self.profile().head_of(line['line_path'])
        wrong, wrong_verification = self.files(attempt, line['declared_base'], line['declared_base'], name='wrong')
        refusal = self.refused('wrong-head', wrong, wrong_verification)
        self.assertIn('current retained producer and Git head', str(refusal))
        self.assertHandInExits(refusal)
        candidate, verification = self.files(attempt, line['declared_base'], head)
        refusal = self.refused('no-verification', candidate)
        self.assertIn('owner-verification evidence document', str(refusal))
        self.assertHandInExits(refusal)
        for number, blank in enumerate((None, '', '   ')):
            refusal = self.refused('blank-body-%d' % number, candidate, verification, body=blank)
            self.assertIn('nonblank owner reason', str(refusal))
            self.assertHandInExits(refusal)
        refusal = self.refused('plain-review')
        self.assertIn('still writing', str(refusal))
        given = self.assertHandInExits(refusal)
        self.assertUntouched(writer, line)
        fill = {'<fresh-uuid>': 'exit-hand-in', '<candidate.json>': str(candidate), '<verification.json>': str(verification),
                '<reason>': 'Hand in from the printed exit'}
        from contextlib import redirect_stdout
        from tools import stack_command
        stream = io.StringIO()
        with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(stream):
            self.assertEqual(stack_command.main([fill.get(word, word) for word in given[0]['command'][1:]]), 0)
        self.assertEqual(json.loads(stream.getvalue())['adoption']['custody']['kind'], 'hand-in')

    def test_a_live_writer_still_refuses_naming_its_settlement(self):
        """Negative: a running writer, given its exact current head, is not handed in; the refusal is the prior
        runtime's cessation and names its settlement exit; writer and line are untouched."""
        attempt, writer, line = self.writing_line(timed_out=False)
        candidate, verification = self.files(attempt, line['declared_base'], self.profile().head_of(line['line_path']))
        from baton_v12 import exits
        refusal = self.refused('live-writer', candidate, verification)
        self.assertIn('Start requires exact prior runtime cessation; attempt ' + attempt, str(refusal))
        settle = exits.exits_of(refusal)
        self.assertEqual([one['label'] for one in settle], ['settle'])
        self.assertEqual(settle[0]['command'][1:4], ['run', 'settle-attempt', self.JOB_ID])
        self.assertIn(attempt, settle[0]['command'])
        self.assertUntouched(writer, line)

    def test_the_serving_manager_answer_keeps_the_exits(self):
        """A Start the serving manager performs answers its refusal with the exits as data, and the client raises
        them again (`creation_requests.answered_refusal`, the one reader)."""
        from baton_v12 import exits
        from baton_v12.job_manager import creation_requests, owner_phase_start as selected_start
        from tools import owner_phase_start as command
        attempt, writer, line = self.writing_line()
        operands = dict(job_id=self.JOB_ID, phase='review', operation_id='served-plain-review', body='Review it',
                        candidate=None, evidence=[])
        request = selected_start.enqueue(self.job, self.places['instance'], operands)
        command.answer_requests(self.job, self.control, clock=lambda: fixtures.NOW)
        answer = selected_start.request_answer(self.job, request)
        self.assertEqual([one['label'] for one in answer['refusal']['exits']], ['hand in', 'resume the writer'])
        self.assertHandInExits(creation_requests.answered_refusal(answer['refusal']))
        self.assertUntouched(writer, line)

    def test_an_interrupted_hand_in_freeze_resumes_on_retry(self):
        """Edge: a freeze interrupted after its recovery act committed leaves the line `freezing`; the identical
        retry resumes that freeze through the same owner and opens the review on the retained head."""
        from baton_v12.worker_manager import review_cycles
        attempt, writer, line = self.writing_line()
        head = self.profile().head_of(line['line_path'])
        candidate, verification = self.files(attempt, line['declared_base'], head)
        with mock.patch.object(review_cycles, '_freeze_checkpoint', side_effect=RuntimeError('simulated freeze interruption')):
            with self.assertRaises(Exception):
                self.hand_in('interrupted', candidate, verification)
        self.assertEqual(review_cycles.line_of(self.control, line['line_id'])['state'], 'freezing')
        self.assertIsNotNone(self.control.operation_record(review_cycles.RECOVER_WRITER_KIND + ':' + writer['writer_id']))
        started = self.hand_in('interrupted', candidate, verification)
        held = review_cycles.line_of(self.control, line['line_id'])
        self.assertEqual(held['state'], 'review-ready')
        self.assertEqual(review_cycles.checkpoint_of(self.control, held['current_checkpoint_id'])['evidence']['head'], head)
        self.assertEqual(started['adoption']['checkpoint_id'], held['current_checkpoint_id'])
