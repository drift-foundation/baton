"""00K owner attempt control: design roles settle through their actual allocation.

The field shape this regression pins: a dedicated design worker (the field
instance's `design-claude`) serves a `design` stage in the IMPLEMENTATION
allocation lane; its runtime is destroyed while the allocation stays reserved.
`settle-attempt` used to refuse because the stage kind `design` differs from
the lane `implementation`, and `settlement-preview` rejected the design
worker's configured `launch_role` outright -- so the worker was held forever.

Real installed owner CLI, selectors, Authority, Job/Control stores, Git
checkpoints and dispatch. Engine and provider responses are deterministic
simulations at their normal boundaries. Every repository, instance and store
is disposable under this case's own root; no field instance is read or
changed.
"""
import io
import json
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import episodes, scheduler, submission, sweep
from tests.job_manager import fixtures
from tests.tools import test_design_approval as design_fixture
from tests.tools import test_native_handoffs as native
from tools import job_manager, stage_execution
from tests.tools.test_command_refusals import installed  # 01L S6b: old argv -> job VERB J


class OwnerAttemptControlCase(design_fixture.DedicatedDesignCase):
    """The 00K field shape rebuilt in a disposable instance."""

    def initial_configuration(self):
        given = super().initial_configuration()
        # The field worker's own name: the designing Claude worker, which the
        # scheduler reserves in the implementation allocation lane. 084L (owner
        # Round 11): it is the stage worker (no role), the Run's shared producer.
        for worker in given['workers']:
            if worker['role'] is None:
                worker['worker_id'] = 'design-claude'
        return given

    # -- the owner entry points, exactly as an operator invokes them ----------

    def owner_cli(self, argv, *, expect=0):
        from tools import stack_command
        stream = io.StringIO()
        with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), \
                redirect_stdout(stream):
            if argv[0] == 'close-job':
                # 01L S6b: the Run closure step `job close J` composes (that
                # composition is proved in test_owner_commented_closure).
                self.assertEqual(job_manager.main(list(argv)), expect)
            else:
                self.assertEqual(stack_command.main(installed(['manager', *argv])), expect)
        return json.loads(stream.getvalue()) if expect == 0 else stream.getvalue()

    def settle(self, attempt, phase='design', operation='settle-00k'):
        return self.owner_cli(['settle-attempt', '--instance', self.places['instance'],
                               '--job', self.job_id, '--phase', phase,
                               '--attempt', attempt, '--request-id', operation])

    # -- fixture plumbing ------------------------------------------------------

    def ready(self, held):
        """Owner capabilities, serving-side composition and engine quiescence."""
        from tools import stopped_settlement
        self.enterContext(mock.patch.object(stopped_settlement, '_composed',
            side_effect=lambda config, jobs, control: stage_execution.operations_from(
                config, jobs, control, engine_run=self.engine,
                credential_provider=lambda *_: self.secret,
                clock=lambda: fixtures.NOW, checkout=self.checkout)))
        original = type(self.engine).__call__
        def engine_run(engine, argv, **kwargs):
            # The fixture runs no custody-helper containers: honor Docker's
            # listing filters instead of echoing the execution back.
            if argv[1] == 'ps' and (argv[-1] == '{{.ID}}'
                                    or any(str(word).startswith('name=') for word in argv)):
                return engine.answer(stdout='')
            return original(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), '__call__', engine_run))
        with Authority.open(self.authority_path, expected_authority_uuid=self.config['authority_uuid']) as authority:
            scope = authority.project_work(self.work)['scope']
            authority.grant_capability(native.OWNER, 'start-phase', scope=scope)
            authority.grant_capability(native.OWNER, 'close', scope=scope)
        return held

    def destroyed(self, held, attempt):
        """Expired-token reclamation of one exact runtime; allocation reserved."""
        from baton_v12.worker_manager import attempts, intake, tokens
        runtime = attempts.attempt_runtime_of(held.control, attempt)['runtime_id']
        self.engine.__dict__.setdefault('gone', set()).add(runtime)
        later = (datetime.fromisoformat(fixtures.NOW.replace('Z', '+00:00'))
                 + timedelta(seconds=tokens.LIFETIME_SECONDS + 60)
                 ).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        adapter = job_manager._ReclaimAdapter('docker', self.engine,
                                              custodian_image_digest='sha256:' + 'c' * 64)
        with mock.patch.object(held.control, '_clock', return_value=later):
            intake.reclaim_expired_resource(held.control, adapter, attempt_id=attempt,
                                            govern=tokens.workspace_governance())
            intake.settle_revoked_resource(held.control, adapter, attempt_id=attempt,
                                           govern=tokens.workspace_governance())
            for _ in range(3):
                sweep(held.job, held.composed, now=later)
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['execution_runtime'],
                         'destroyed')
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'],
                         'reserved')
        held.composed.close()
        self.enterContext(mock.patch.object(fixtures, 'NOW', later))
        return attempt

    def field_shape(self):
        """00K: design episode 1 answered, runtime destroyed, design-claude reserved."""
        held = self.ready(self.started_design())
        self.assertEqual(self.turn(held.control, 'design', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Interrupted design draft.\n',
                   'harness.py': "print('design mid-write')\n"}), 0)
        workspace = Path(held.roots['workspace'])
        held.recoverable = {str(path.relative_to(workspace)): path.read_bytes()
                            for path in workspace.rglob('*')
                            if path.is_file() and '.git' not in path.parts}
        self.assertIn('DESIGN.md', held.recoverable)
        self.destroyed(held, held.attempt_id)
        allocation = scheduler.allocation_of(held.job, held.attempt_id)
        self.assertEqual(allocation['worker_id'], 'design-claude')
        self.assertEqual(allocation['lane'], 'implementation')
        self.assertEqual(allocation['episode'], 1)
        return held

    def second_design_job(self, held, job_id='4b342fb6-1ac6-467e-844a-3b1e241b3db2'):
        """A different eligible Job, created through the ordinary owner CLI."""
        import contextlib
        from baton_v12.job_manager import creation, role_contract
        from tests.job_manager.project_fixture import PROJECT
        argv = ['--store', self.job_path, '--incarnation', 'second-create',
                '--authority-uuid', self.config['authority_uuid'],
                'create', '--instance', self.places['destination'], '--control', self.control_path,
                '--authority', self.authority_path, '--project', PROJECT, '--task', 'second-design',
                '--job-id', job_id, '--request-file', str(Path(self.root, job_id + '.json')),
                '--statement', 'Write DESIGN.md.', '--acceptance', 'Independent design review.',
                '--work-scope', 'DESIGN.md', '--work-scope', 'harness.py',
                '--template', role_contract.DESIGN_TEMPLATE_2]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(job_manager.main(argv, clock=lambda: fixtures.NOW, stream=io.StringIO()), 0)
        self.assertIsNotNone(creation.created_job_of(held.job, job_id))
        self.created_configuration = json.loads(Path(self.places['deployment']).read_text())
        composed = stage_execution.operations_from(self.created_configuration, held.job, held.control,
            engine_run=self.engine, credential_provider=lambda *_: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(composed.close)
        self._composed = composed
        held.composed = composed
        return job_id

    def design_review_destroyed(self):
        """Design completed; its design-review runtime destroyed while reserved."""
        held = self.ready(self.started_design())
        self.assertEqual(self.turn(held.control, 'design', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Reviewed design.\n', 'harness.py': "print('design')\n"}), 0)
        self.drive(held.job, held.composed, 'design', 'completed')
        self.drive(held.job, held.composed, 'design-review', 'waiting')
        held.review = self.only_attempt(held.composed, 'review')
        # A completed provider turn with no review-report.json is not a verdict.
        self.assertEqual(self.turn(held.control, 'review', held.review,
            self.mounted(held.composed, 'review', held.review)), 0)
        self.destroyed(held, held.review)
        return held


class OwnerInterruption(OwnerAttemptControlCase):
    """Owner stop/kill/removal while the manager is down, and the retry after.

    The durable record still reads `running`; `settle-attempt` asks the ENGINE
    about the exact container, reconciles the stale record, and holds with an
    actionable reason on ambiguity. After settlement the owner retries through
    a deliberate Start where that contract serves the phase -- with no
    automatic restart -- or dismisses the Job; partial work is preserved.
    """

    def manual(self, operation):
        return self.owner_cli(['take-manual-control', '--instance', self.places['instance'],
                               '--job', self.job_id, '--request-id', operation])

    def start_phase(self, phase, operation):
        return self.owner_cli(['start-phase', '--instance', self.places['instance'],
                               '--job', self.job_id, '--phase', phase, '--request-id', operation])

    def test_stale_running_record_holds_on_ambiguity_and_settles_the_exact_container(self):
        from baton_v12.worker_manager import attempts
        held = self.ready(self.started_design())
        attempt = held.attempt_id
        runtime_id = attempts.attempt_runtime_of(held.control, attempt)['runtime_id']
        self.manual('manual-stale')
        held.composed.close()
        # The owner stopped the container while the manager was down: nothing
        # refreshed the record, which still says `running`.
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['execution_runtime'],
                         'running')
        # AMBIGUITY: the engine cannot describe the exact container. Settlement
        # holds with the actionable fact and keeps the reservation; it neither
        # stops anything nor trusts the stale record.
        original = type(self.engine).__call__
        def outage(engine, argv, **kwargs):
            if argv[1] in ('inspect', 'ps'):
                return engine.answer(status=1, stderr='simulated engine outage')
            return original(engine, argv, **kwargs)
        with mock.patch.object(type(self.engine), '__call__', outage):
            with self.assertRaisesRegex(ContractRefusal, 'retry this exact settlement'):
                self.settle(attempt, operation='settle-stale')
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'reserved')
        self.assertEqual([vector for vector in self.engine.vectors
                          if vector[1] in ('stop', 'kill', 'rm') and runtime_id in vector], [])
        # The engine answers again: the exact container is exited. The SAME
        # operation retries, reconciles the stale record and settles.
        self.engine.stopped = True
        receipt = self.settle(attempt, operation='settle-stale')
        self.assertEqual(receipt['attempt_id'], attempt)
        released = scheduler.allocation_of(held.job, attempt)
        self.assertEqual(released['allocation_state'], 'released')
        self.assertEqual(released['worker_id'], 'design-claude')
        runtime = attempts.attempt_runtime_of(held.control, attempt)
        self.assertEqual(runtime['execution_runtime'], 'destroyed')
        self.assertEqual(runtime['cleanup'], 'retained')
        # Idempotent: the exact repeat answers the committed receipt with no
        # second engine effect.
        effects = list(self.engine.vectors)
        self.assertEqual(self.settle(attempt, operation='settle-stale'), receipt)
        self.assertEqual(self.engine.vectors, effects)

    def test_stale_running_record_of_a_removed_container_settles(self):
        from baton_v12.worker_manager import attempts
        held = self.ready(self.started_design())
        attempt = held.attempt_id
        runtime_id = attempts.attempt_runtime_of(held.control, attempt)['runtime_id']
        self.manual('manual-removed')
        held.composed.close()
        # The owner removed the container (docker rm -f) while the manager was
        # down; the record still says `running` and the engine names absence.
        self.engine.__dict__.setdefault('gone', set()).add(runtime_id)
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['execution_runtime'],
                         'running')
        receipt = self.settle(attempt, operation='settle-removed-stale')
        self.assertEqual(receipt['attempt_id'], attempt)
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'released')
        runtime = attempts.attempt_runtime_of(held.control, attempt)
        self.assertEqual(runtime['execution_runtime'], 'destroyed')
        self.assertEqual(runtime['cleanup'], 'retained')
        self.assertEqual(self.settle(attempt, operation='settle-removed-stale'), receipt)

    def test_settled_design_start_preserves_history_and_opens_one_replacement(self):
        held = self.field_shape()
        self.settle(held.attempt_id, operation='settle-before-design-start')
        selected = self.start_phase('design', 'start-design')
        self.assertEqual(self.start_phase('design', 'start-design'), selected)
        self.assertEqual(episodes.live_of(held.job, self.job_id + '/design')['episode'], 2)
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id)['allocation_state'], 'released')

    def test_design_review_retry_after_launch_completes_with_a_fresh_reviewer(self):
        from baton_v12.worker_manager import attempts
        held = self.ready(self.started_design())
        self.assertEqual(self.turn(held.control, 'design', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Reviewed design.\n', 'harness.py': "print('design')\n"}), 0)
        self.drive(held.job, held.composed, 'design', 'completed')
        self.drive(held.job, held.composed, 'design-review', 'waiting')
        held.review = self.only_attempt(held.composed, 'review')
        producer = scheduler.allocation_of(held.job, held.attempt_id)
        # MANUAL control fences automatic continuation; the owner stops the
        # LAUNCHED reviewer mid-review while the manager is down. No provider
        # answer exists and none is fabricated.
        self.manual('manual-dr')
        self.engine.stopped = True
        held.composed.close()
        receipt = self.settle(held.review, phase='design-review', operation='settle-dr-retry')
        self.assertEqual(receipt['attempt_id'], held.review)
        self.assertEqual(scheduler.allocation_of(held.job, held.review)['allocation_state'],
                         'released')
        # No automatic restart: ordinary ticks open no new design-review episode.
        self.reconnected(held)
        for _ in range(3):
            sweep(held.job, held.composed, now=fixtures.NOW)
        held.composed.close()
        self.assertEqual(episodes.live_of(held.job, self.job_id + '/design-review')['episode'], 1)
        # The deliberate owner Start retries the design-review of the SAME
        # retained design; the exact repeat answers the committed receipt.
        selected = self.start_phase('design-review', 'retry-dr')
        self.assertEqual(selected['stage_kind'], 'design-review')
        self.assertEqual(selected['opened'][self.job_id + '/design-review']['episode'], 2)
        self.assertEqual(self.start_phase('design-review', 'retry-dr'), selected)
        fresh = selected['opened'][self.job_id + '/design-review']['attempt_id']
        # The fresh reviewer really runs and answers; the design producer's own
        # settled allocation and episode history are exactly as they were.
        self.reconnected(held)
        self.drive(held.job, held.composed, 'design-review', 'waiting')
        accepted = {'review-report.json': json.dumps(dict(schema='baton.review-report/1',
            verdict='accepted', findings='Independently checked after the interruption.'))}
        self.assertEqual(self.turn(held.control, 'review', fresh,
            self.mounted(held.composed, 'review', fresh), edits=accepted), 0)
        self.drive(held.job, held.composed, 'design-review', 'completed')
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id), producer)
        self.assertEqual(attempts.attempt_runtime_of(held.control, held.review)['cleanup'],
                         'retained')


class DesignSettlement(OwnerAttemptControlCase):
    def test_00k_design_settlement_frees_design_claude_for_the_next_job(self):
        from baton_v12.job_manager import projection
        from baton_v12.worker_manager import attempts, tokens
        held = self.field_shape()
        attempt = held.attempt_id
        before = {kind: episodes.episodes_of(held.job, self.job_id + '/' + kind)
                  for kind in ('design', 'design-review', 'implementation', 'review')}
        jobs_before = submission.job_rows(held.job)
        # settlement-preview no longer rejects the design configuration: the
        # design worker's launch role is admitted, and what answers is the
        # retain-only stopped-settlement owner's OWN eligibility -- this
        # answered exchange is not a faulted one, named as such rather than
        # as a configuration this command cannot read.
        with self.assertRaisesRegex(ContractRefusal, 'faulted file exchange'):
            self.owner_cli(['settlement-preview', '--instance', self.places['instance'],
                            '--job', self.job_id, '--stage', self.job_id + '/design',
                            '--episode', '1', '--request-id', 'preview-00k'])
        # A foreign attempt is refused by name; the reserved allocation is kept.
        with self.assertRaises(ContractRefusal):
            self.settle('attempt-of-another-line', operation='settle-foreign')
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'reserved')
        receipt = self.settle(attempt)
        self.assertEqual(receipt['attempt_id'], attempt)
        self.assertEqual(receipt['stage_id'], self.job_id + '/design')
        self.assertEqual(receipt['episode'], 1)
        released = scheduler.allocation_of(held.job, attempt)
        self.assertEqual(released['allocation_state'], 'released')
        self.assertEqual(released['worker_id'], 'design-claude')
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['cleanup'], 'retained')
        self.assertTrue(tokens.token_of(held.control, receipt['cleanup']['token']['domain'],
                                        receipt['cleanup']['token']['generation'])['returned'])
        # Recoverable work is preserved: the retained workspace keeps the
        # interrupted draft's exact bytes.
        workspace = Path(held.roots['workspace'])
        self.assertEqual({str(path.relative_to(workspace)): path.read_bytes()
                          for path in workspace.rglob('*')
                          if path.is_file() and '.git' not in path.parts},
                         held.recoverable)
        # Original attempt identity and every other phase's history are intact,
        # and the Job was not cancelled.
        for kind, history in before.items():
            self.assertEqual(episodes.episodes_of(held.job, self.job_id + '/' + kind), history)
        self.assertEqual(submission.job_rows(held.job), jobs_before)
        # Idempotent: the exact repeat answers the committed receipt with no
        # second engine effect.
        effects = list(self.engine.vectors)
        self.assertEqual(self.settle(attempt), receipt)
        self.assertEqual(self.engine.vectors, effects)
        # Superseded closure: MANUAL control fences automatic continuation and
        # the owner dismisses the Job beside its recorded interruption.
        taken = self.owner_cli(['take-manual-control', '--instance', self.places['instance'],
                                '--job', self.job_id, '--request-id', 'manual-00k'])
        self.assertEqual(taken['control_mode'], 'MANUAL')
        closure = self.owner_cli(['close-job', '--instance', self.places['instance'],
                                  '--job', self.job_id, '--request-id', 'close-00k',
                                  '--comment', 'Superseded: the design episode was interrupted and is retired.'])
        self.assertEqual(closure['job_id'], self.job_id)
        # The settlement freed that worker; a different eligible Job's design claims a producer -- 084L (owner
        # Round 12): that worker or any other of the producer lane, whatever its configured role.
        from baton_v12.job_manager import admission_drain
        self.assertEqual(list(admission_drain.live_allocations(held.job, 'design-claude')), [])
        second = self.second_design_job(held)
        self.drive(held.job, held.composed, 'design', 'waiting')
        claimed = episodes.live_of(held.job, second + '/design')['attempt_id']
        allocation = scheduler.allocation_of(held.job, claimed)
        self.assertIn(allocation['worker_id'], ('design-claude', 'implementation-worker'))
        self.assertEqual(allocation['allocation_state'], 'reserved')
        self.assertEqual(allocation['stage_id'], second + '/design')
        # The settled Job kept its original attempt identity throughout.
        self.assertEqual(episodes.episodes_of(held.job, self.job_id + '/design'), before['design'])
        status = projection.status(held.job, held.composed, observed_at=fixtures.NOW)
        states = {one['job_id']: one for one in status['jobs']}
        self.assertEqual(states[self.job_id]['control_mode'], 'MANUAL')

    def test_live_exited_and_removed_design_runtimes(self):
        from baton_v12.worker_manager import attempts
        held = self.ready(self.started_design())
        attempt = held.attempt_id
        stage = dict(episodes.live_of(held.job, self.job_id + '/design'),
                     job_id=self.job_id, stage_id=self.job_id + '/design', kind='design')
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['execution_runtime'],
                         'running')
        held.composed.close()
        # LIVE: settlement refuses by name and stops or releases nothing.
        runtime_id = attempts.attempt_runtime_of(held.control, attempt)['runtime_id']
        with self.assertRaises(ContractRefusal):
            self.settle(attempt, operation='settle-live')
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'reserved')
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['execution_runtime'],
                         'running')
        self.assertEqual([vector for vector in self.engine.vectors
                          if vector[1] in ('stop', 'kill', 'rm') and runtime_id in vector], [])
        # MANUAL control first, then the owner kills the runtime mid-write:
        # no provider answer exists and none is fabricated.
        taken = self.owner_cli(['take-manual-control', '--instance', self.places['instance'],
                                '--job', self.job_id, '--request-id', 'manual-kill'])
        self.assertIn(attempt, {one['attempt_id'] for one in taken['in_flight']})
        self.engine.stopped = True
        self.reconnected(held)
        self.worker_of(held.composed, 'design').refresh_runtime(stage)
        held.composed.close()
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['execution_runtime'],
                         'quiescent')
        # EXITED: already stopped, so the owner proceeds to settlement.
        receipt = self.settle(attempt, operation='settle-exited')
        self.assertEqual(receipt['attempt_id'], attempt)
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'released')
        runtime = attempts.attempt_runtime_of(held.control, attempt)
        self.assertEqual(runtime['execution_runtime'], 'destroyed')
        self.assertEqual(runtime['cleanup'], 'retained')
        self.assertEqual(self.settle(attempt, operation='settle-exited'), receipt)

    def test_removed_design_runtime_proceeds_to_settlement(self):
        from baton_v12.worker_manager import attempts
        held = self.ready(self.started_design())
        attempt = held.attempt_id
        stage = dict(episodes.live_of(held.job, self.job_id + '/design'),
                     job_id=self.job_id, stage_id=self.job_id + '/design', kind='design')
        self.engine.stopped = True
        self.worker_of(held.composed, 'design').refresh_runtime(stage)
        held.composed.close()
        preview = self.owner_cli(['settlement-preview', '--instance', self.places['instance'],
                                  '--job', self.job_id, '--attempt', attempt, '--phase', 'design'])
        self.assertEqual(preview['plan']['action'], 'remove-stopped-runtime')
        removal = self.owner_cli(['settlement-remove', '--instance', self.places['instance'],
                                  '--job', self.job_id, '--attempt', attempt, '--digest', preview['digest'],
                                  '--reason', 'owner kill mid-write'])
        self.assertTrue(removal['removed'])
        self.assertEqual(removal['attempt_id'], attempt)
        self.assertEqual(removal['after']['execution_runtime'], 'destroyed')
        # REMOVED: settlement completes and releases the exact reservation.
        receipt = self.settle(attempt, operation='settle-removed')
        self.assertEqual(receipt['attempt_id'], attempt)
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'released')

    def test_design_review_settlement_never_touches_the_producer(self):
        held = self.design_review_destroyed()
        producer = scheduler.allocation_of(held.job, held.attempt_id)
        self.assertEqual(producer['allocation_state'], 'released')
        # A foreign attempt under the selected phase is refused before any act.
        with self.assertRaises(ContractRefusal):
            self.settle(held.attempt_id, phase='design-review', operation='settle-wrong-attempt')
        receipt = self.settle(held.review, phase='design-review', operation='settle-dr')
        self.assertEqual(receipt['attempt_id'], held.review)
        self.assertEqual(receipt['stage_id'], self.job_id + '/design-review')
        self.assertEqual(scheduler.allocation_of(held.job, held.review)['allocation_state'],
                         'released')
        # The design producer's own settled allocation is exactly as it was.
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id), producer)
        self.assertEqual(self.settle(held.review, phase='design-review', operation='settle-dr'),
                         receipt)


class EngineRuntimeLoss(OwnerAttemptControlCase):
    """02U (recovery audit G3): the engine loses the runtime.

    Reconciliation could not describe the exact container, so its record is
    `uncertain` and the allocation `recovery-required`; `settle-attempt` and
    `start-phase` correctly refuse. The owner recovers with supported commands
    that take the Job and attempt directly: `settlement-preview` derives the
    removal from recorded state and returns a digest, `settlement-remove`
    requires that digest. Engine and provider are deterministic simulations at
    their normal boundaries; stores, Authority and CLI are real.
    """

    def outage(self):
        original = type(self.engine).__call__
        def failing(engine, argv, **kwargs):
            if argv[1] == 'inspect':
                return engine.answer(status=1, stderr='simulated engine outage')
            return original(engine, argv, **kwargs)
        return mock.patch.object(type(self.engine), '__call__', failing)

    def lost(self):
        from baton_v12.worker_manager import attempts
        from tools import single_worker
        held = self.ready(self.started_design())
        self.enterContext(mock.patch.object(single_worker, 'effective_engine_run', return_value=self.engine))
        held.stage = dict(episodes.live_of(held.job, self.job_id + '/design'),
                          job_id=self.job_id, stage_id=self.job_id + '/design', kind='design')
        with self.outage():
            try:
                self.worker_of(held.composed, 'design').refresh_runtime(held.stage)
            except ContractRefusal:
                pass
            for _ in range(3):
                sweep(held.job, held.composed, now=fixtures.NOW)
        held.composed.close()
        self.assertEqual(attempts.attempt_runtime_of(held.control, held.attempt_id)['execution_runtime'],
                         'uncertain')
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id)['allocation_state'],
                         'recovery-required')
        held.runtime_id = attempts.attempt_runtime_of(held.control, held.attempt_id)['runtime_id']
        return held

    def cli(self, argv):
        """Exit code and answer; a usage refusal is a code, not an error."""
        try:
            return 0, self.owner_cli(argv)
        except SystemExit as exited:
            return exited.code, None

    def refused(self, argv, pattern):
        try:
            self.owner_cli(argv)
        except ContractRefusal as refusal:
            self.assertRegex(str(refusal), pattern)
            return str(refusal)
        except SystemExit as exited:
            self.fail(f'{argv[0]} refused its usage (exit {exited.code}), not the state')
        self.fail(f'{argv[0]} was not refused')

    def preview_argv(self, held):
        return ['settlement-preview', '--instance', self.places['instance'], '--job', self.job_id,
                '--attempt', held.attempt_id, '--phase', 'design']

    def remove_argv(self, held, digest, reason='engine lost the runtime'):
        return ['settlement-remove', '--instance', self.places['instance'], '--job', self.job_id,
                '--attempt', held.attempt_id, '--digest', digest, '--reason', reason]

    def effects(self, held):
        return [vector for vector in self.engine.vectors
                if vector[1] in ('stop', 'kill', 'rm') and held.runtime_id in vector]

    def test_lost_runtime_recovers_through_preview_digest_removal_settlement_and_start(self):
        from baton_v12.worker_manager import attempts
        held = self.lost()
        attempt = held.attempt_id
        # Settlement and Start refuse, and settlement names the supported recovery.
        self.refused(['settle-attempt', '--instance', self.places['instance'], '--job', self.job_id,
                      '--phase', 'design', '--attempt', attempt, '--request-id', 'settle-lost'],
                     'recovery-required.*run settlement-preview ' + self.job_id + ' --attempt ' + attempt)
        # The engine answers again: the exact container is exited.
        self.engine.stopped = True
        before = (scheduler.allocation_rows(held.job), attempts.attempt_runtime_of(held.control, attempt))
        code, preview = self.cli(self.preview_argv(held))
        self.assertEqual(code, 0)
        plan = preview['plan']
        self.assertEqual((plan['job_id'], plan['attempt_id'], plan['stage_id'], plan['episode'], plan['phase']),
                         (self.job_id, attempt, self.job_id + '/design', 1, 'design'))
        self.assertEqual((plan['runtime_id'], plan['recorded']['execution_runtime'], plan['observed'],
                          plan['allocation_state'], plan['action']),
                         (held.runtime_id, 'uncertain', 'quiescent', 'recovery-required',
                          'record-stopped-then-remove'))
        self.assertIsNone(plan['refusal'])
        self.assertTrue(preview['digest'].startswith('sha256:'))
        self.assertEqual(preview['command'][:3], ['run', 'settlement-remove', self.job_id])
        self.assertIn(preview['digest'], preview['command'])
        # The preview is read-only and deterministic.
        self.assertEqual((scheduler.allocation_rows(held.job), attempts.attempt_runtime_of(held.control, attempt)),
                         before)
        self.assertEqual(self.effects(held), [])
        self.assertEqual(self.cli(self.preview_argv(held)), (0, preview))
        code, removal = self.cli(self.remove_argv(held, preview['digest']))
        self.assertEqual(code, 0)
        self.assertTrue(removal['removed'], removal)
        self.assertEqual(removal['before'], {'execution_runtime': 'uncertain', 'cleanup': 'pending'})
        self.assertEqual(removal['after'], {'execution_runtime': 'destroyed', 'cleanup': 'retained'})
        self.assertEqual(removal['allocation_state'], 'released')
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'released')
        # Replay: the identical command answers the committed removal, no new effect.
        effects = list(self.engine.vectors)
        self.assertEqual(self.cli(self.remove_argv(held, preview['digest'])), (0, removal))
        self.assertEqual(self.engine.vectors, effects)
        # Then the ordinary owner flow, as for any ended attempt.
        receipt = self.settle(attempt, operation='settle-after-loss')
        self.assertEqual(receipt['attempt_id'], attempt)
        selected = self.owner_cli(['start-phase', '--instance', self.places['instance'],
                                   '--job', self.job_id, '--phase', 'design', '--request-id', 'retry-after-loss'])
        self.assertEqual(episodes.live_of(held.job, self.job_id + '/design')['episode'], 2)
        self.assertNotEqual(selected['opened'][self.job_id + '/design']['attempt_id'], attempt)

    def test_a_stale_or_foreign_digest_removes_nothing(self):
        from baton_v12.worker_manager import attempts
        held = self.lost()
        self.engine.stopped = True
        code, preview = self.cli(self.preview_argv(held))
        self.assertEqual(code, 0)
        rows = scheduler.allocation_rows(held.job)
        recorded = attempts.attempt_runtime_of(held.control, held.attempt_id)
        self.refused(self.remove_argv(held, 'sha256:' + '0' * 64), 'stale settlement preview')
        # The engine's answer changes after the preview: the digest is stale.
        self.engine.__dict__.setdefault('gone', set()).add(held.runtime_id)
        self.refused(self.remove_argv(held, preview['digest']), 'stale settlement preview.*confirm-absent-then-discharge')
        self.assertEqual(self.effects(held), [])
        self.assertEqual(scheduler.allocation_rows(held.job), rows)
        self.assertEqual(attempts.attempt_runtime_of(held.control, held.attempt_id), recorded)

    def test_a_live_or_unobservable_runtime_refuses_by_name(self):
        from baton_v12.worker_manager import attempts
        held = self.lost()
        rows = scheduler.allocation_rows(held.job)
        recorded = attempts.attempt_runtime_of(held.control, held.attempt_id)
        # The engine answers again and the exact container is still running.
        self.refused(self.preview_argv(held), 'is running: removal is not a way to stop work')
        self.refused(self.remove_argv(held, 'sha256:' + '1' * 64), 'stale settlement preview.*is running')
        with self.outage():
            self.refused(self.preview_argv(held), 'UNCERTAIN.*sudo docker inspect ' + held.runtime_id
                         + '.*run settlement-preview ' + self.job_id + ' --instance .* --attempt ' + held.attempt_id)
        self.assertEqual(self.effects(held), [])
        self.assertEqual(scheduler.allocation_rows(held.job), rows)
        self.assertEqual(attempts.attempt_runtime_of(held.control, held.attempt_id), recorded)

    def gone(self, held):
        self.engine.__dict__.setdefault('gone', set()).add(held.runtime_id)

    def test_a_container_the_engine_lost_entirely_is_confirmed_absent_and_discharged(self):
        from baton_v12.worker_manager import attempts
        held = self.lost()
        attempt = held.attempt_id
        # Owner ruling 2026-12-12: the engine answers, by this exact id, that
        # the container does not exist. Not a dead end -- but ordinary manager
        # reconciliation never discharges it: only the owner's command does.
        self.gone(held)
        self.reconnected(held)
        self.worker_of(held.composed, 'design').refresh_runtime(held.stage)
        for _ in range(3):
            sweep(held.job, held.composed, now=fixtures.NOW)
        held.composed.close()
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['execution_runtime'], 'uncertain')
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'recovery-required')
        self.assertEqual(self.effects(held), [])
        code, preview = self.cli(self.preview_argv(held))
        self.assertEqual(code, 0)
        plan = preview['plan']
        self.assertEqual((plan['recorded']['execution_runtime'], plan['observed'], plan['state'], plan['action']),
                         ('uncertain', 'absent', 'UNCERTAIN', 'confirm-absent-then-discharge'))
        self.assertIn(preview['digest'], preview['command'])
        code, removal = self.cli(self.remove_argv(held, preview['digest']))
        self.assertEqual(code, 0)
        self.assertTrue(removal['removed'], removal)
        self.assertEqual(removal['after'], {'execution_runtime': 'destroyed', 'cleanup': 'retained'})
        self.assertEqual(scheduler.allocation_of(held.job, attempt)['allocation_state'], 'released')
        self.assertEqual(attempts.attempt_runtime_of(held.control, attempt)['runtime_id'], held.runtime_id)
        # Replay with a different reason answers the committed removal.
        effects = list(self.engine.vectors)
        self.assertEqual(self.cli(self.remove_argv(held, preview['digest'], reason='another reason')), (0, removal))
        self.assertEqual(self.engine.vectors, effects)
        self.assertEqual(self.settle(attempt, operation='settle-after-absent')['attempt_id'], attempt)
        self.owner_cli(['start-phase', '--instance', self.places['instance'],
                        '--job', self.job_id, '--phase', 'design', '--request-id', 'retry-after-absent'])
        self.assertEqual(episodes.live_of(held.job, self.job_id + '/design')['episode'], 2)

    def test_an_empty_listing_without_a_by_id_answer_is_not_absence(self):
        from baton_v12.worker_manager import attempts
        held = self.lost()
        rows = scheduler.allocation_rows(held.job)
        recorded = attempts.attempt_runtime_of(held.control, held.attempt_id)
        original = type(self.engine).__call__
        def listing_only(engine, argv, **kwargs):
            if argv[1] == 'ps':
                return engine.answer(stdout='')
            if argv[1] == 'inspect':
                return engine.answer(status=1, stderr='Error: unexpected engine answer')
            return original(engine, argv, **kwargs)
        with mock.patch.object(type(self.engine), '__call__', listing_only):
            self.refused(self.preview_argv(held), 'UNCERTAIN.*cannot describe')
            self.refused(self.remove_argv(held, 'sha256:' + '2' * 64), 'stale settlement preview.*UNCERTAIN')
        self.assertEqual(self.effects(held), [])
        self.assertEqual(scheduler.allocation_rows(held.job), rows)
        self.assertEqual(attempts.attempt_runtime_of(held.control, held.attempt_id), recorded)

    def test_absence_is_asked_again_under_the_guard(self):
        from baton_v12.worker_manager import attempts
        held = self.lost()
        self.gone(held)
        code, preview = self.cli(self.preview_argv(held))
        self.assertEqual(code, 0)
        recorded = attempts.attempt_runtime_of(held.control, held.attempt_id)
        from tools import stopped_settlement
        real = attempts._observed
        calls = []
        def second_differs(adapter, runtime_id, **kw):
            calls.append(runtime_id)
            if len(calls) >= 3:     # preview inside remove twice, then under the guard
                return 'uncertain', 'uncertain', 'simulated unanswered engine'
            return real(adapter, runtime_id, **kw)
        with mock.patch.object(attempts, '_observed', side_effect=second_differs):
            self.refused(self.remove_argv(held, preview['digest']), 'UNCERTAIN.*now answers uncertain')
        self.assertEqual(attempts.attempt_runtime_of(held.control, held.attempt_id), recorded)
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id)['allocation_state'], 'recovery-required')

    def test_a_removal_cut_after_its_intent_finishes_on_the_identical_command(self):
        from baton_v12.worker_manager import intake
        held = self.lost()
        self.engine.stopped = True
        code, preview = self.cli(self.preview_argv(held))
        self.assertEqual(code, 0)
        with mock.patch.object(intake, 'abandon_attempt', side_effect=RuntimeError('cut after intent')):
            with self.assertRaisesRegex(RuntimeError, 'cut after intent'):
                self.owner_cli(self.remove_argv(held, preview['digest']))
        code, removal = self.cli(self.remove_argv(held, preview['digest']))
        self.assertEqual(code, 0)
        self.assertTrue(removal['removed'], removal)
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id)['allocation_state'], 'released')

    def test_an_attempt_of_another_job_is_refused(self):
        held = self.lost()
        self.engine.stopped = True
        other = self.second_design_job(held)
        held.composed.close()
        self.refused(['settlement-preview', '--instance', self.places['instance'], '--job', other,
                      '--attempt', held.attempt_id], 'does not belong to Job')
        self.refused(['settlement-remove', '--instance', self.places['instance'], '--job', other,
                      '--attempt', held.attempt_id, '--digest', 'sha256:' + '3' * 64, '--reason', 'x'],
                     'does not belong to Job')
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id)['allocation_state'], 'recovery-required')
