"""SCH-2n deterministic joined acceptance; no Docker or live provider calls."""
import copy
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from baton_v12.contracts import ContractRefusal, canonical_text
from baton_v12.job_manager import design_approval as approval, episodes, main_thread, sweep, role_contract
from baton_v12.worker_manager import review_cycles
from baton_v12.job_manager import Unobserved, status  # 07F: `job status`'s waits come from the read's document
from tests.tools import test_native_handoffs as fixture
from tests.tools import test_provider_selection as providers


class DesignApprovalCase(fixture.HandoffJobCase):
    def setUp(self):
        super().setUp()
        from baton_v12.worker_manager import exchange
        self.published_commands = []
        self.invocations = []
        publish = exchange.publish_command
        def observed(delivery, document):
            result = publish(delivery, document)
            if result['published']:
                self.published_commands.append(dict(document, command_digest=result['command_digest']))
            return result
        patch = mock.patch.object(exchange, 'publish_command', observed)
        patch.start()
        self.addCleanup(patch.stop)
        from tools import instance
        root = Path(self.root, 'owner-instance')
        root.mkdir(mode=0o700)
        self.job_id = "5ecfbab5-f5ed-4c64-b756-4799615c5231"
        self.places = instance.layout(root)
        Path(self.places['stores']).mkdir()
        # Relocate before opening any execution stores. All clients and the
        # manager use these exact files; no authority data is fabricated.
        os.rename(self.authority_path, self.places['authority_store'])
        self.authority_path = self.places['authority_store']
        self.config['authority_store'] = self.authority_path
        self.job_path = self.places['job_store']
        self.control_path = self.places['control_store']
        Path(self.places['distro']).mkdir()
        Path(self.places['command']).write_text('fixture runtime identity; never executed\n')
        Path(self.places['install_inputs']).write_text(json.dumps({'owner_participant': fixture.OWNER}))
        instance.create(self.places['instance'], instance.emit(root, authority_uuid=self.config['authority_uuid'],
            identity={'fixture': True}, runtime=instance.manifest(self.places['distro']), now=fixture.fixtures.NOW))

    def status_document(self):
        """The status document an owner reads (`reading.read_status`), the one reader every case here uses."""
        from baton_v12.job_manager import reading
        return reading.read_status(self.job_path, authority_uuid=self.config['authority_uuid'], incarnation='status',
                                   clock=lambda: fixture.fixtures.NOW, control_store=self.control_path)

    def status_view(self):
        """The Run's published view (`job_observation.job_view`) of `status_document`."""
        from tools import job_observation
        status = self.status_document()
        return job_observation.job_view(status, status['jobs'][0])

    def provider(self, edits=None, status=0):
        run = super().provider(edits, status)
        def observed(argv, **options):
            self.invocations.append(list(argv))
            return run(argv, **options)
        return observed

    def cli(self, action, document=None):
        """084E1: `run approval R` (ACTION `approval`, no document) or `run approve R --document FILE` (`approve`),
        through the module the installed router hands them to."""
        import subprocess
        import sys
        extra = []
        if document is not None:
            path = Path(self.root, 'approval-input.json')
            path.write_text(json.dumps(document))
            extra = ['--document', str(path)]
        code = "from tools.design_approval_command import main; import sys; raise SystemExit(main(sys.argv[1:], clock=lambda: '" + fixture.fixtures.NOW + "'))"
        result = subprocess.run([sys.executable, '-B', '-c', code, action, '--instance', self.places['instance'],
            '--job', self.job_id, *extra], capture_output=True, text=True, timeout=30, env=dict(os.environ, PYTHONPATH=os.pathsep.join((str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[2] / 'src')))))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def started_design(self, *, ordinary=False):
        import io
        from types import SimpleNamespace
        from tools import bootstrap, job_manager, stage_execution
        from baton_v12.job_manager import creation
        # Real creation and real installed binding publication, all under the
        # disposable fixture root. Only engine/provider execution is fake.
        document = self.bootstrap_document()
        document['state_root'] = self.places['destination']
        document['owner_participant'] = fixture.OWNER
        configured = self.initial_configuration()
        document['workers'] = [dict(worker, participant=worker['deployment']['participant']) for worker in configured['workers']]
        document['jobs'][0]['source_worker_id'] = 'implementation-worker'
        bootstrap.persist_identity(bootstrap.layout(document['state_root']), self.config['authority_uuid'])
        Path(self.places['install_inputs']).write_text(json.dumps(document))
        bootstrap.prepare(document, stream=io.StringIO())
        from tools import instance, project_catalog
        from tests.job_manager.project_fixture import PROJECT, TEAM
        from baton_v12.authority import Authority
        job, control = self.stores('design-create')
        owner = project_catalog._authenticate(instance.read(self.places['instance']), self.places['instance'])
        with Authority.open(self.authority_path) as authority:
            authority.register_team(owner, TEAM, 'Fixture team', operation_id='design-team')
            authority.register_project(owner, PROJECT, 'Design fixture', TEAM, self.source, operation_id='design-project')
        result = io.StringIO()
        argv = ['--store', self.job_path, '--incarnation', 'creation-client', '--authority-uuid', self.config['authority_uuid'],
            'create', '--instance', self.places['destination'], '--control', self.control_path, '--authority', self.authority_path,
            '--project', PROJECT, '--task', 'design-code', '--job-id', self.job_id, '--request-file', str(Path(self.root, 'creation.json')),
            '--statement', 'Write DESIGN.md and submit it for independent review.', '--acceptance', 'Review the exact design.',
            '--work-scope', 'DESIGN.md', '--work-scope', 'harness.py', '--template', role_contract.HANDOFF_TEMPLATE if ordinary else getattr(self, "template", role_contract.DESIGN_TEMPLATE)]
        argv.extend(getattr(self, 'selection_args', ()))
        import contextlib
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(job_manager.main(argv, clock=lambda: fixture.fixtures.NOW, stream=result), 0)
        created = creation.created_job_of(job, self.job_id)
        self.work = created['work_id']
        self.engine = self.quiescing()
        self.created_configuration = json.loads(Path(self.places['deployment']).read_text())
        composed = stage_execution.operations_from(self.created_configuration, job, control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret, clock=lambda: fixture.fixtures.NOW, checkout=self.checkout)
        self.addCleanup(composed.close)
        self._composed = composed
        producer = getattr(self, 'design_role', 'implementation')
        self.drive(job, composed, producer, 'waiting')
        attempt = self.only_attempt(composed, producer)
        return SimpleNamespace(job=job, control=control, composed=composed, attempt_id=attempt,
            roots=self.mounted(composed, producer, attempt))

    def initial_configuration(self):
        return super().composed_document(line_declared_base=self.base)

    def composed_document(self, **members):
        if hasattr(self, 'created_configuration'):
            return self.created_configuration
        return super().composed_document(**members)

    def reconnected(self, held):
        held.job.close()
        held.control.close()
        held.job, held.control = self.stores('design-restart')
        return super().reconnected(held)

    def starts(self):
        return [v for v in self.engine.vectors if v[1] == 'start']

    def worker_of(self, composed, role, attempt_id=None):
        """084L (owner Round 11): the worker holding this attempt WHATEVER ITS ROLE -- a stage worker (configured with
        no role) is the Run's one shared producer and holds both its producers' attempts -- else the role's default
        worker, or the stage worker for a role no worker is configured for."""
        attempt_id = attempt_id or getattr(self, '_turning', None)
        held = [(one['role'], one['operations']._worker) for one in composed.workers
                if one['operations']._worker.stage is not None]
        if attempt_id is not None:
            for _, one in held:
                if attempt_id in one.stage._prepared:
                    return one
        bound = self.bound_of(composed, role)
        if bound is not None:
            return bound['operations']._worker
        return next((one for named, one in held if named == role), None) or next(one for _, one in held)

    def bound_of(self, composed, role):
        """084L: the composed entry holding the Run's binding of ROLE (a stage worker when the shared producer binding
        went to one), or None before the Run is bound."""
        from baton_v12.job_manager import scheduler
        # 084L (owner Round 12): any worker of the lane may hold it, whatever its configured role.
        entries = [one for one in composed.workers if one['operations']._worker.stage is not None]
        if not entries or not hasattr(self, 'job_id'):
            return None
        bound = scheduler.role_assignment(entries[0]['operations']._worker.stage.deployment.jobs, self.job_id, role)
        return next((one for one in entries if bound is not None and one['worker_id'] == bound['worker_id']), None)

    def operations_of(self, composed, role):
        bound = self.bound_of(composed, role)
        return bound['operations'] if bound is not None else super().operations_of(composed, role)

    def only_attempt(self, composed, role):
        """084L: the one attempt prepared in this role's lane, on whichever worker holds it (owner Round 12: a
        configured role restricts nothing within its lane)."""
        from baton_v12.job_manager import scheduler, stage_roles
        jobs = composed.workers[0]['operations']._worker.stage.deployment.jobs
        # 084B2c: a stage key's lane is its frozen record's (a producer keyed `review` runs in the producer lane).
        record = stage_roles.stage_of(stage_roles.job_stages(jobs, self.job_id), role) if hasattr(self, 'job_id') else None
        lane = stage_roles.lane(record) if record is not None else 'review' if role == 'review' else 'implementation'
        held = sorted(attempt for one in composed.workers if one['operations']._worker.stage is not None
                      for attempt in one['operations']._worker.stage._prepared
                      if scheduler.allocation_of(one['operations']._worker.stage.deployment.jobs, attempt)['lane'] == lane)
        if len(held) > 1:
            # 084L3: design and implementation share the one producer binding, so its worker holds both; the key decides.
            held = [attempt for attempt in held if scheduler.allocation_of(jobs, attempt)['stage_id'].endswith('/' + role)]
        self.assertEqual(len(held), 1, held)
        return held[0]

    def mounted(self, composed, role, attempt_id):
        """The roots this attempt's container was started over, on the worker holding it (`worker_of`)."""
        return self.worker_of(composed, role, attempt_id).stage._prepared[attempt_id]['boundary']['roots']

    def turn(self, control, role, attempt_id, roots, **operands):
        """084L: a stage worker launches each attempt in its stage's lane (`single_worker._given_for`), so its design
        turn is the producer lane's (the allocation's lane)."""
        from baton_v12.job_manager import scheduler
        composed = getattr(self, '_composed', None)
        if composed is not None:
            # Owner Round 12: whichever worker holds it, under the role it launches in the allocation's lane
            # (084L3: `single_worker.lane_given`, whatever its configured role).
            from tools import single_worker
            worker = self.worker_of(composed, role, attempt_id)
            lane = scheduler.allocation_of(worker.stage.deployment.jobs, attempt_id)['lane']
            role = single_worker.lane_given(worker.given, lane)['launch_role']
        # Every lookup during the turn reads the attempt's own worker (`worker_of`), whatever its role.
        self._turning = attempt_id
        try:
            return super().turn(control, role, attempt_id, roots, **operands)
        finally:
            self._turning = None

    def job_execution_for(self, role, attempt_id):
        from baton_v12.job_manager import scheduler, submission
        worker = self.worker_of(self._composed, role)
        jobs = worker.stage.deployment.jobs
        allocation = scheduler.allocation_of(jobs, attempt_id)
        stage = next(dict(s) for s in submission.stage_rows(jobs) if s['stage_id'] == allocation['stage_id'])
        stage['attempt_id'] = attempt_id
        return worker._job_execution(stage)

    def line(self, held):
        deployment = self.deployment_of(held)
        return review_cycles.line_of(held.control, deployment.line_for(self.job_id)['line_id'])

    def reviewed_design(self, *, ordinary=False):
        held = self.started_design(ordinary=ordinary)
        self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
            edits={'harness.py': "print('design')\n", 'DESIGN.md': 'Approved design bytes.\n'}), 0)
        self.drive(held.job, held.composed, 'implementation', 'completed')
        self.drive(held.job, held.composed, 'review', 'waiting')
        held.review = self.only_attempt(held.composed, 'review')
        self.assertEqual(self.turn(held.control, 'review', held.review, self.mounted(held.composed, 'review', held.review),
            edits={'review-report.json': json.dumps({'schema': 'baton.review-report/1', 'verdict': 'accepted', 'findings': 'design independently checked'})}), 0)
        self.drive(held.job, held.composed, 'review', 'completed')
        self.a = self.authority()
        self.actor = dict(authority_uuid=self.a.authority_uuid, participant=fixture.OWNER,
                          principal=self.a.principal_of(fixture.OWNER), uid=os.getuid())
        self.held = held
        self.design_starts = len(self.starts())
        self.design_commands = len(self.published_commands)
        self.design_work = self.work
        return held

    def configured_worker(self):
        """The deployment's configured-worker lookup, as `run approval` / `run approve` pass it."""
        import functools
        from tools import worker_image_upgrade
        return functools.partial(worker_image_upgrade.worker_in, json.loads(Path(self.places['deployment']).read_text()))

    def propose(self):
        return approval.proposal(self.held.job, self.held.control, self.job_id, worker_of=self.configured_worker())

    def approve(self, request=None, actor=None):
        return approval.approve(self.held.job, self.held.control, self.a, request or self.propose(), actor=actor or self.actor,
                                worker_of=self.configured_worker())

    def ticks(self, n=3):
        for _ in range(n):
            sweep(self.held.job, self.held.composed, now=fixture.fixtures.NOW)

    def code_turn(self, held):
        self.assertEqual(self.turn(held.control, 'implementation', held.resumed, held.resumed_roots,
            edits={'harness.py': "print('approved code')\n"}), 0)
        self.assertEqual(self.effects(), dict.fromkeys(('episodes', 'attempts', 'reservations', 'commands', 'launches', 'provider_calls'), 1))

    def effects(self):
        from baton_v12.job_manager import scheduler
        return dict(episodes=len(episodes.episodes_of(self.held.job, self.job_id + '/implementation')) - 1,
            attempts=self.held.control._connection.execute('SELECT count(*) FROM attempts').fetchone()[0] - 2,
            reservations=len(scheduler.allocation_rows(self.held.job)) - 2,
            commands=len(self.published_commands) - self.design_commands,
            launches=len(self.starts()) - self.design_starts, provider_calls=len(self.prompts) - 2)

    def assert_zero(self):
        self.assertEqual(episodes.live_of(self.held.job, self.job_id + '/implementation')['episode'], 1)
        self.assertEqual(self.effects(), dict.fromkeys(('episodes', 'attempts', 'reservations', 'commands', 'launches', 'provider_calls'), 0))
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(len(self.starts()), self.design_starts)
        self.assertEqual(len(self.published_commands), self.design_commands)
        from baton_v12.job_manager import scheduler
        self.assertEqual(len(scheduler.allocation_rows(self.held.job)), 2)
        self.assertEqual(self.held.control._connection.execute('SELECT count(*) FROM attempts').fetchone()[0], 2)

    def rule(self, operation, body, supersedes=()):
        return main_thread.ruling(self.held.job, self.a, self.job_id, body, actor=self.actor, operation_id=operation, supersedes=supersedes)


class DesignApproval(DesignApprovalCase):
    def test_approval_restart_before_dispatch(self):
        held = self.reviewed_design()
        from baton_v12.job_manager import reading
        from tools import job_observation, job_tui, job_viewer
        status = self.status_document()
        view = job_observation.job_view(status, status['jobs'][0])
        self.assertEqual(view['headline'], 'DECISION')
        self.assertIn('DECISION', str(job_tui.frame(job_tui.State(), job_viewer.Snapshot(status, received_at=0), 0, 0, 30, 300)))
        earlier = self.rule('prior-rule', 'Original scope note')
        self.rule('current-rule', 'Implement within the approved scopes.', [earlier['message_id']])
        expected = self.propose()
        self.assertEqual(self.cli('approval'), expected)
        # 084E1: the document binds the approved stage (a review: its accepted verdict) and the next assignment from
        # frozen facts -- stage key, role, tier, provider, model@level, scope and the Job's verification; no
        # design-proposed tier.
        self.assertEqual(expected['stage'], dict(key='review', name=expected['stage']['name'], kind='review'))
        self.assertIn('verdict_id', expected['design'])
        self.assertEqual(set(expected['assignment']), set(approval.ASSIGNMENT))
        from baton_v12.job_manager import creation
        self.assertEqual((expected['assignment']['stage'], expected['assignment']['role'], expected['assignment']['tier']),
                         ('implementation', 'implementation', 1))
        self.assertEqual(expected['assignment']['verification'], creation.job_verification_of(held.job, self.job_id))
        self.assertEqual(expected['assignment']['scope']['work'], ['DESIGN.md', 'harness.py'])
        receipt = self.cli('approve', expected)
        self.assert_zero()
        # The post-commit seam belongs to the approval owner, and no code
        # effect is hidden in it. Exact replay never reaches it again.
        with mock.patch.object(approval, 'after_commit', side_effect=AssertionError('replay reached commit')):
            self.assertEqual(self.approve(expected), receipt)
        self.assertEqual(approval.continuation(held.job, self.job_id)['receipt'], receipt)
        print('SCH-2n post-commit ' + json.dumps(dict(receipt=receipt, effects=self.effects()), sort_keys=True))
        held.composed.close()
        self.reconnected(held)
        self.assertEqual(canonical_text(self.cli('approve', expected)), canonical_text(receipt))
        self.resumed(held)
        self.assertEqual(len(self.starts()) - self.design_starts, 1)
        self.assertEqual(len(self.published_commands) - self.design_commands, 1)
        self.assertEqual(self.published_commands[-1]['attempt_id'], held.resumed)
        from baton_v12.job_manager import scheduler
        allocation = scheduler.allocation_of(held.job, held.resumed)
        self.assertEqual(allocation['episode'], 2)
        self.assertEqual(held.job._connection.execute('SELECT work_id FROM stages WHERE stage_id = ?', (allocation['stage_id'],)).fetchone()[0], self.design_work)
        context = json.loads(Path(held.resumed_roots['inputs'], 'handoff.json').read_text())
        self.assertEqual(context['design_approval'], receipt)
        self.ticks()
        held.composed.close()
        self.reconnected(held)
        self.ticks()
        self.assertEqual(len(self.starts()) - self.design_starts, 1)
        self.assertEqual(sum(c['attempt_id'] == held.resumed for c in self.published_commands), 1)
        self.assertEqual(Path(self.line(held)['line_path'], 'DESIGN.md').read_text(), 'Approved design bytes.\n')
        self.assertEqual(review_cycles.writer_for_attempt(held.control, attempt_id=held.resumed,
            generation=self.deployment_of(held).generation_of(held.resumed))['based_checkpoint_id'], receipt['design']['checkpoint_id'])
        self.assertEqual(self.turn(held.control, 'implementation', held.resumed, held.resumed_roots,
            edits={'harness.py': "print('implemented')\n"}), 0)
        # The continued stage's worker receives the receipt after its task (084E1), and runs its verification.
        self.assertIn('Owner approval: the owner approved stage review', self.prompts[-1])
        self.assertIn('The approved continuation (the next assignment after that approval;', self.prompts[-1])
        self.assertIn('stage implementation, role implementation, tier 1, worker ' + receipt['assignment']['worker'], self.prompts[-1])
        self.assertEqual(len(self.prompts), 3)
        self.assertIn(receipt['assignment']['verification'], self.invocations)
        self.assertEqual(set(self.effects().values()), {1})
        print('SCH-2n first code effect ' + json.dumps(dict(job_id=self.job_id, work_id=self.design_work, attempt_id=held.resumed, command=self.published_commands[-1], effects=self.effects()), sort_keys=True))
        self.ticks()
        self.assertEqual(canonical_text(self.approve(expected)), canonical_text(receipt))
        self.assertEqual(len(self.attempts_of(held, 'implementation')), 1)
        design_verdict = review_cycles.verdict_of(held.control, receipt['design']['verdict_id'])
        self.assertEqual(design_verdict['checkpoint_id'], receipt['design']['checkpoint_id'])
        self.drive(held.job, held.composed, 'review', 'waiting')
        reviewer = self.only_attempt_of(held.composed, 'review', exclude=held.review)
        self.assertEqual(self.turn(held.control, 'review', reviewer, self.mounted(held.composed, 'review', reviewer),
            edits={'review-report.json': json.dumps({'schema': 'baton.review-report/1', 'verdict': 'changes-requested', 'findings': 'Correct the code.'})}), 0)
        self.drive(held.job, held.composed, 'implementation', 'waiting', ticks=12)
        correction = self.only_attempt_of(held.composed, 'implementation', exclude=held.resumed)
        self.assertEqual(self.turn(held.control, 'implementation', correction, self.mounted(held.composed, 'implementation', correction),
            edits={'harness.py': "print('corrected code')\n"}), 0)
        self.drive(held.job, held.composed, 'review', 'waiting', ticks=12)
        final = self.only_attempt_of(held.composed, 'review', exclude=reviewer)
        self.assertEqual(self.turn(held.control, 'review', final, self.mounted(held.composed, 'review', final),
            edits={'review-report.json': json.dumps({'schema': 'baton.review-report/1', 'verdict': 'accepted', 'findings': 'Code independently checked.'})}), 0)
        self.drive(held.job, held.composed, 'review', 'completed')
        from baton_v12.job_manager import review_verdicts
        code_verdict = review_verdicts.matching(held.control, attempt_id=final, generation=self.deployment_of(held).generation_of(final))
        self.assertEqual(code_verdict['disposition'], 'accepted')
        print('SCH-2n independent verdicts ' + json.dumps(dict(design_verdict_id=design_verdict['verdict_id'], design_checkpoint_id=design_verdict['checkpoint_id'], code_verdict=code_verdict), sort_keys=True))
        self.assertNotEqual(code_verdict['checkpoint_id'], design_verdict['checkpoint_id'])
        self.assertEqual(review_cycles.verdict_of(held.control, receipt['design']['verdict_id']), design_verdict)
        self.assertEqual(sum(c['attempt_id'] == held.resumed for c in self.published_commands), 1)


    def test_an_approved_design_whose_code_phase_waits_on_a_paused_account_says_waiting(self):
        """05U round 2 (review item 4): after design approval the Run used to
        read "Design approved / pending code continuation" while its code phase
        could not start on a paused account. The headline, the detail and the
        installed `job status J` name the account and the exact resume."""
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import account_pause, reading, scheduler, worker_lock
        from tools import job_observation, work_show
        held = self.reviewed_design()
        receipt = self.cli('approve', self.propose())
        selector = str(Path(self.root, 'instance.json'))
        owner = _Owner(held.job.authority_uuid, 'fixture.owner', 'principal:owner', 0, (str(self.root),))
        workers = scheduler.active_pool_document(held.job)['workers']
        # Each worker's canonical broker account, as a serving deployment freezes it.
        account_pause.record_identities(held.job, {one['worker_id']: dict(
            accounts=['claude-team' if one['lane'] == 'implementation' else 'codex-solo'], unresolved=[]) for one in workers},
            source='fixture')
        # Round 4 (U2'): every delivery resolves the worker's mapping again, so the SIMULATION is at the resolver
        # too, and says what was frozen.
        from unittest import mock
        from tools import account_identities
        lanes = {one['worker_id']: one['lane'] for one in workers}
        simulated = mock.patch.object(account_identities, 'of_deployment', lambda deployment, *, worker_id, **given: dict(
            accounts=['claude-team' if lanes.get(worker_id) == 'implementation' else 'codex-solo'], unresolved=[]))
        simulated.start()
        self.addCleanup(simulated.stop)

        view = self.status_view

        with mock.patch.object(worker_lock, 'selector_of', lambda store: selector):
            account_pause.pause(held.job, owner, operation_id='pause-team', account='claude-team', reason='weekly limit')
            resume = worker_lock.line(selector, ['account', 'resume', 'claude-team'], 'pause-team')
            self.ticks()
            # Approved, the continuation is open, and NOTHING was launched on the paused account.
            self.assertEqual(approval.continuation(held.job, self.job_id)['receipt'], receipt)
            self.assertIsNone(approval.continuation(held.job, self.job_id)['launched'])
            self.assertEqual(len(self.starts()), self.design_starts)
            seen = view()
            self.assertEqual((seen['headline'], seen['headline_reason']), ('WAITING', 'account claude-team is paused'))
            facts = [fact for phase in seen['phases'] for fact in phase['facts']]
            self.assertTrue(any(fact.endswith('account claude-team is paused (by fixture.owner at ' + fixture.fixtures.NOW + ': weekly limit)')
                                for fact in facts), facts)
            self.assertIn(job_observation.COMMAND_FACT + resume, facts)
            # The installed `job status J` reads the same observation, Job-scoped.
            waiting, = work_show._waiting(status(held.job, Unobserved(), observed_at=held.job._now(), job_ids=[self.job_id]), self.job_id)
            self.assertEqual((waiting['state'], waiting['phase'], waiting['reason'], waiting['fixes']),
                             ('WAITING', 'implementation', 'account claude-team is paused', [resume]))
            self.assertEqual([(one['kind'], one['fix']) for one in waiting['causes']], [('account-paused', resume)])
            account_pause.resume(held.job, owner, operation_id='resume-team', account='claude-team')
            self.assertEqual(work_show._waiting(status(held.job, Unobserved(), observed_at=held.job._now(), job_ids=[self.job_id]), self.job_id), [])
            self.ticks()
        self.assertEqual(len(self.starts()) - self.design_starts, 1)
        self.assertIsNotNone(approval.continuation(held.job, self.job_id)['launched'])
        self.assertNotEqual(view()['headline'], 'WAITING')

    def test_precommit_rollback(self):
        self.reviewed_design()
        with mock.patch.object(approval, 'before_commit', side_effect=RuntimeError('precommit cut')):
            with self.assertRaises(RuntimeError):
                self.approve()
        self.assertIsNone(approval.continuation(self.held.job, self.job_id))
        self.assertEqual(self.operations(self.held.job, approval.APPROVE), 0)
        self.assert_zero()
        request = self.propose()
        with mock.patch.object(approval, 'after_commit', side_effect=RuntimeError('committed before reply')):
            with self.assertRaises(RuntimeError):
                self.approve(request)
        committed = approval.continuation(self.held.job, self.job_id)['receipt']
        self.assert_zero()
        self.assertEqual(self.cli('approve', request), committed)

    def test_concurrent_approval_and_conflicts(self):
        from concurrent.futures import ThreadPoolExecutor
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore
        from baton_v12.authority import Authority
        self.reviewed_design()
        request = self.propose()
        def client():
            with JobStore.open(self.job_path, authority_uuid=self.a.authority_uuid, incarnation='concurrent', clock=lambda: fixture.fixtures.NOW) as jobs:
                with ControlStore.open_readonly(self.control_path, incarnation='reader', clock=lambda: fixture.fixtures.NOW) as control:
                    with Authority.open_readonly(self.authority_path, expected_authority_uuid=self.a.authority_uuid) as authority:
                        return approval.approve(jobs, control, authority, request, actor=self.actor)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: client(), range(2)))
        self.assertEqual(canonical_text(results[0]), canonical_text(results[1]))
        self.assertEqual(self.operations(self.held.job, approval.APPROVE), 1)
        for member, value in [('tier', 3), ('model', 'other@high'), ('verification', ['false']), ('scope', {'work': ['other'], 'tests': []})]:
            changed = copy.deepcopy(request)
            changed['assignment'][member] = value
            with self.assertRaises(ContractRefusal) as error:
                self.approve(changed)
            self.assertIn(results[0]['receipt_id'], str(error.exception))
        self.assert_zero()

    def test_unauthorized_or_stale(self):
        self.reviewed_design()
        request = self.propose()
        wrong = dict(self.actor, participant=fixture.REVIEWER, principal=self.a.principal_of(fixture.REVIEWER))
        with self.assertRaises(ContractRefusal):
            self.approve(request, wrong)
        for field, value in [('head', '0' * 40), ('verdict_id', 'verdict-foreign'), ('checkpoint_id', 'checkpoint-foreign'), ('work_id', 'foreign-work')]:
            changed = copy.deepcopy(request)
            changed['design'][field] = value
            with self.assertRaises(ContractRefusal):
                self.approve(changed)
        with self.assertRaises(ContractRefusal):
            self.approve(dict(request, epoch=5))
        # Review r1 7: canonical content, not Python equality -- JSON `true` is not the tier `1`.
        self.assertEqual(request['assignment']['tier'], 1)
        with self.assertRaises(ContractRefusal):
            self.approve(dict(request, assignment=dict(request['assignment'], tier=True)))
        self.assertIsNone(approval.continuation(self.held.job, self.job_id))
        self.assert_zero()

    def test_replacement_chain_restart_and_reapproval(self):
        held = self.reviewed_design()
        a0 = self.rule('A0', 'Original text')
        original = self.propose()
        r0 = self.approve(original)
        b1 = self.rule('B1', 'Replacement', [a0['message_id']])
        delayed = self.propose()
        a2 = self.rule('A2', 'Original text', [b1['message_id']])
        held.composed.close()
        self.reconnected(held)
        self.assertEqual(self.rule('B1', 'Replacement', [a0['message_id']]), b1)
        self.assertEqual(self.rule('A2', 'Original text', [b1['message_id']]), a2)
        self.assertEqual(approval.continuation(held.job, self.job_id)['epoch'], 2)
        with self.assertRaises(ContractRefusal):
            self.approve(delayed)
        self.assertEqual(self.approve(original), r0)
        self.ticks()
        self.assert_zero()
        fresh = self.propose()
        self.assertEqual([r['message_id'] for r in fresh['rulings']], [a2['message_id']])
        r2 = self.approve(fresh)
        self.assertNotEqual(r2['receipt_id'], r0['receipt_id'])
        self.resumed(held)
        self.assertEqual(self.approve(original), r0)
        self.assertEqual(self.approve(fresh), r2)
        self.code_turn(held)
        self.assertEqual(len(self.attempts_of(held, 'implementation')), 1)

    def test_withdrawal_before_launch(self):
        held = self.reviewed_design()
        bound = self.rule('bound', 'Must be approved')
        request = self.propose()
        original = self.approve(request)
        authorize = approval.authorize_launch
        withdrawals = []
        def invalidate(store, stage, **given):
            if stage['kind'] == 'implementation' and stage['episode'] == 2:
                withdrawals.append(main_thread.withdraw(store, self.a, self.job_id, bound['message_id'], actor=self.actor, operation_id='withdraw'))
            return authorize(store, stage, **given)
        with mock.patch.object(approval, 'authorize_launch', invalidate):
            self.ticks(6)
        self.assertTrue(withdrawals)
        withdrawn = withdrawals[0]
        self.assertEqual(len(self.starts()), self.design_starts)
        self.assertEqual(len(self.prompts), 2)
        held.composed.close()
        self.reconnected(held)
        self.assertEqual(main_thread.withdraw(held.job, self.a, self.job_id, bound['message_id'], actor=self.actor, operation_id='withdraw'), withdrawn)
        self.ticks()
        self.assertEqual(len(self.starts()), self.design_starts)
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(self.approve(request), original)
        self.assertEqual(self.propose()['epoch'], 1)
        self.assertEqual(self.propose()['rulings'], [])
        self.approve()
        self.resumed(held)
        self.code_turn(held)
        import worker_inbox
        # Inspect the actual delivered inbox, through the worker reader.
        commands = [p.parent for p in Path(self.config['launch_home']).rglob('.inbox.json') if json.loads(p.read_text())['attempt_id'] == held.resumed]
        self.assertEqual(len(commands), 1)
        page = worker_inbox.rulings(command_root=str(commands[0]))
        self.assertFalse([r for r in page['entries'] if r['status'] == 'active'])

    def test_unrelated_same_text_ruling(self):
        held = self.reviewed_design()
        self.rule('bound', 'Same text')
        request = self.propose()
        original = self.approve(request)
        other = self.rule('unrelated', 'Same text')
        self.assertEqual(approval.continuation(held.job, self.job_id)['epoch'], 0)
        self.assertEqual(self.approve(request), original)
        self.resumed(held)
        from baton_v12.job_manager import worker_inbox
        page = worker_inbox.read(held.job, self.a, self.job_id)
        self.assertIn(other['message_id'], [r['message_id'] for r in page['entries']])
        context = json.loads(Path(held.resumed_roots['inputs'], 'handoff.json').read_text())
        self.assertEqual(context['design_approval']['rulings'], original['rulings'])
        self.code_turn(held)
        self.assertIn(other['message_id'], self.prompts[-1])

    def test_the_binding_names_the_tier_maps_model_and_a_changed_map_is_stale(self):
        """084E1: with a tier map frozen, the next assignment binds the provider's model@level at its tier; a map
        change after `run approval` makes the document stale (refused, naming `run approval`) and no effect occurs."""
        from baton_v12.job_manager import cost_tier, scheduler
        held = self.reviewed_design()
        bound = scheduler.slot_assignment(held.job, self.job_id, 'implementation')
        workers = dict(cost_tier._pool(held.job))
        worker = dict(workers[bound['worker_id']], provider='claude')
        mapped = {'claude': {'1': {'model': 'model-a', 'level': 'medium', 'reported_identity': 'model-a-id'}}}
        with mock.patch.object(cost_tier, '_pool', lambda store: dict(workers, **{bound['worker_id']: worker})), \
                mock.patch.object(cost_tier, 'tier_map', lambda store: mapped):
            request = self.propose()
            self.assertEqual((request['assignment']['provider'], request['assignment']['tier'], request['assignment']['model']),
                             ('claude', 1, 'model-a@medium'))
            mapped['claude']['1'] = dict(mapped['claude']['1'], model='model-b')
            with self.assertRaises(ContractRefusal) as stale:
                self.approve(request)
            self.assertIn('run approval R', str(stale.exception))
            self.assertIsNone(approval.continuation(held.job, self.job_id))
            receipt = self.approve(self.propose())
        self.assertEqual(receipt['assignment']['model'], 'model-b@medium')
        self.assertNotIn('tier_catalog_version', receipt)
        self.assert_zero()

    def test_a_launch_that_would_run_another_assignment_is_refused_and_the_epoch_advances(self):
        """084E1 review r1 5: the receipt is enforced at launch. An attempt reserved with another selection than the
        approved one (a tier map changed after approval) is refused naming `run approval` and `run approve` as
        argv exits; the epoch advances so the owner approves what now runs, which then launches. SIMULATED at the
        reservation's selection (`cost_tier.assigned_selection`, `scheduler.allocation_of`)."""
        from baton_v12 import exits
        from baton_v12.job_manager import cost_tier, scheduler
        held = self.reviewed_design()
        receipt = self.approve()
        bound = receipt['assignment']
        self.assertEqual(scheduler.slot_assignment(held.job, self.job_id, 'implementation')['worker_id'], bound['worker'])
        approval.reconcile(held.job, held.control)
        opened = approval.continuation(held.job, self.job_id)['opened']['implementation']
        stage = dict(job_id=self.job_id, kind='implementation', stage_id=opened['stage_id'], attempt_id=opened['attempt_id'])
        other = dict(provider='claude', tier=bound['tier'], requested_model='model-c', reasoning_level='medium', reported_identity='c')
        with mock.patch.object(scheduler, 'allocation_of', lambda store, attempt: dict(worker_id=bound['worker'])), \
                mock.patch.object(cost_tier, 'attempt_record', lambda store, attempt: dict(tier=bound['tier'])), \
                mock.patch.object(cost_tier, 'assigned_selection', lambda store, attempt: other):
            with self.assertRaises(ContractRefusal) as refused:
                approval.authorize_launch(held.job, stage)
            self.assertIn('claude model-c@medium', str(refused.exception))
            self.assertEqual([one['command'][1:3] for one in exits.exits_of(refused.exception)], [['run', 'approval'], ['run', 'approve']])
            state = approval.continuation(held.job, self.job_id)
            self.assertEqual((state['epoch'], state['launched']), (1, None))
            with self.assertRaises(ContractRefusal):
                approval.authorize_launch(held.job, stage)
            self.assertEqual(approval.continuation(held.job, self.job_id)['epoch'], 1)
            mapped = {'claude': {str(bound['tier']): {'model': 'model-c', 'level': 'medium', 'reported_identity': 'c'}}}
            workers = dict(cost_tier._pool(held.job))
            worker = dict(workers[bound['worker']], provider='claude')
            with mock.patch.object(cost_tier, '_pool', lambda store: dict(workers, **{bound['worker']: worker})), \
                    mock.patch.object(cost_tier, 'tier_map', lambda store: mapped):
                again = self.approve(self.propose())
                self.assertEqual((again['epoch'], again['assignment']['model']), (1, 'model-c@medium'))
                approval.authorize_launch(held.job, stage)
        self.assertEqual(approval.continuation(held.job, self.job_id)['launched']['attempt_id'], opened['attempt_id'])

    def test_an_unmapped_launch_is_checked_against_the_selection_it_runs(self):
        """084E1 review r2 4/5: an unmapped attempt is checked against the selection it actually runs -- the serving
        deployment's composed one, its model as configured -- never a normalized identity or the active pool: the same
        model with a `[1m]` suffix is another assignment, and the reservation's own pool generation is read. SIMULATED
        at the composed selection the deployment passes and at the reservation (`scheduler.allocation_of`)."""
        from baton_v12.job_manager import scheduler
        held = self.reviewed_design()
        receipt = self.approve()
        bound = receipt['assignment']
        approval.reconcile(held.job, held.control)
        opened = approval.continuation(held.job, self.job_id)['opened']['implementation']
        stage = dict(job_id=self.job_id, kind='implementation', stage_id=opened['stage_id'], attempt_id=opened['attempt_id'])
        plain = dict(provider='claude', requested_model='claude-fable-5', reasoning_level='medium')
        self.assertEqual(approval.running(held.job, bound['worker'], 1, selection=plain), ('claude', 'claude-fable-5@medium'))
        self.assertEqual(approval.running(held.job, bound['worker'], 1, selection=dict(plain, requested_model='claude-fable-5[1m]')),
                         ('claude', 'claude-fable-5[1m]@medium'))
        # The reservation's generation, not the active pool: a generation whose worker runs another model.
        generation = {bound['worker']: dict(worker_id=bound['worker'], provider='claude', identity=dict(
            vendor='anthropic', family=None, model='claude-fable-5@medium', account=None, worker=bound['worker']))}
        with mock.patch.object(scheduler, 'allocation_of', lambda store, attempt: dict(worker_id=bound['worker'], generation=7)), \
                mock.patch.object(scheduler, '_generation_workers', lambda store, number, digest=None: generation if number == 7 else None):
            with self.assertRaises(ContractRefusal) as reserved:
                approval.authorize_launch(held.job, stage)
            self.assertIn('claude claude-fable-5@medium', str(reserved.exception))
            self.assertEqual(approval.continuation(held.job, self.job_id)['epoch'], 1)
            again = self.approve(self.propose())
            suffixed = dict(plain, requested_model='claude-fable-5[1m]')
            with self.assertRaises(ContractRefusal) as composed:
                approval.authorize_launch(held.job, stage, selection=lambda: suffixed)
            self.assertIn('claude-fable-5[1m]@medium', str(composed.exception))
            self.assertEqual(approval.continuation(held.job, self.job_id)['epoch'], 2)
        self.assertIsNone(approval.continuation(held.job, self.job_id)['launched'])
        self.assertEqual(again['epoch'], 1)

    def test_the_approval_reads_the_jobs_own_frozen_records_through_its_lineage(self):
        """084E1 review r1 1: the approval follows the Job's frozen stage records (`stage_roles.job_stages`), not its
        admitted template version: a fresh attempt (no creation row of its own) and a direct submission carrying the
        records still wait for the owner. SIMULATED at the version and lineage reads."""
        from baton_v12.job_manager import stage_roles
        held = self.reviewed_design()
        self.assertEqual(approval._stages(held.job, self.job_id), stage_roles.job_stages(held.job, self.job_id))
        with mock.patch.object(approval.creation, 'template_version_of', lambda store, job_id: None):
            self.assertEqual(approval.approving(held.job, self.job_id)['key'], 'review')
        with mock.patch.object(stage_roles, 'origin_job', lambda store, job_id: None):
            self.assertEqual(approval.approving(held.job, self.job_id)['key'], 'review')

    def test_the_design_verbs_are_refused_naming_the_approval_verbs(self):
        import contextlib, io
        from tools import stack_command
        run = '11111111-1111-4111-8111-111111111111'
        for old, new in ((['run', 'design-proposal', run, '--instance', '/missing/i.json', '--document', 'a.json'],
                          'use `baton-v12-stack run approval ' + run + ' --instance='),
                         (['run', 'approve-design', run, '--instance', '/missing/i.json', '--document', 'a.json'],
                          'use `baton-v12-stack run approve ' + run + ' --instance='),
                         (['manager', 'approve-design', '--job', run, '--instance', '/missing/i.json', '--document', 'a.json'],
                          'use `baton-v12-stack run approve ' + run + ' --instance=')):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertNotEqual(stack_command.cli(old), 0)
            self.assertIn(new, err.getvalue())

    def test_ordinary_template_unchanged(self):
        from baton_v12.job_manager import templates
        from baton_v12.contracts import digest
        # Frozen documents measured from checkpoint a0930310, before SCH-2n.
        expected = ['83a737b83b7615981e1437895ceb0ddb5ba8a13fd47097366e817135a308c1eb',
                    '2388d55d0a469efec272bb0f67bfa3ec2b5c3d6c8c8afbd3d5f244117ae4e2fe',
                    '0589d8544907d5753688a234addfb879760691c41c687805c243a98b0cc3240b',
                    '53ddac5c23e3b8065ff1579f65e6240978e608b59b2c853418b514262d51ed35']
        for number, value in enumerate(expected, 1):
            self.assertEqual(digest(templates.template_document('baton.v12.job-template.implementation-review/' + str(number))), 'sha256:' + value)
        self.assertEqual(digest(templates.template_document(role_contract.DESIGN_TEMPLATE)), 'sha256:2a0796003cc191f9c8c4af5710e387b7825efd5ec605274c5ad8902bd5caf3cc')
        self.assertEqual(digest(role_contract.contract_for(role_contract.DESIGN_TEMPLATE)), 'sha256:f24e17e0855621e7bec95acff09409f11dfec5f2fb9fc7651708dea8e3e68a3f')
        held = self.reviewed_design(ordinary=True)
        with self.assertRaises(ContractRefusal):
            self.propose()
        self.ticks()
        self.assertIsNone(approval.continuation(held.job, self.job_id))
        self.assertEqual(episodes.live_of(held.job, self.job_id + '/implementation')['episode'], 1)


class ProviderPairingCase(DesignApprovalCase, providers.SelectedBase):
    """Offline qualification: real selection/receipts, simulated engine and CLIs.

    Each subscription supplies separate implementation/review workers. No live
    pool, provider credential, container or backend model is exercised.
    """
    def initial_configuration(self):
        from baton_v12.authority import Authority
        from baton_v12 import provider_policy
        from baton_v12.contracts import digest
        from tests.manager import codex_fixtures
        given = super().initial_configuration()
        given['workers'] = [w for w in given['workers'] if w['role'] != 'integration']
        with Authority.open(self.authority_path) as authority:
            for role in ('implementation', 'review'):
                participant = 'baton.pushcoin-' + role
                principal = authority.principal_of(participant)
                authority.add_route_handler('impl' if role == 'implementation' else 'rview', participant)
                worker = self.worker(role, participant=participant, principal=principal)
                worker['worker_id'] = 'pushcoin-' + role
                deployment = worker['deployment']
                selected = dict(codex_fixtures.SELECTED)
                adapter = provider_policy.adapter(selected, network=deployment['network'])
                profile = dict(deployment['provider_contract']['runtime_profile'], provider='codex', cli_build=selected['cli_build'])
                deployment.update(provider_contract=dict(selection=selected, adapter=adapter, runtime_profile=profile),
                    profile_name='pushcoin-' + role, profile_digest=digest(profile), adapter_digest=digest(adapter),
                    credential_slots=['codex'], credential_profile={'codex': {'provider': 'fixture', 'reference': 'pushcoin'}})
                manifest = deployment['input_manifest']
                manifest['runtime_profile_digest'] = digest(profile)
                manifest.pop('manifest_digest')
                manifest['manifest_digest'] = digest(manifest)
                given['workers'].append(worker)
        return given

    def quiescing(self):
        class ImageEngine(fixture.composed._ConcurrentEngine):
            def __call__(self, argv, **options):
                answer = super().__call__(argv, **options)
                if argv[1:4] == ['inspect', '--type', 'container'] and answer['status'] == 0:
                    record = self.records[argv[-1]]
                    document = json.loads(answer['stdout'])
                    document.update(Image=record['image'], Config={'Labels': record['labels']})
                    document['State']['StartedAt'] = '2026-09-02T00:00:00Z'
                    return dict(answer, stdout=json.dumps(document))
                return answer
        self.engine = ImageEngine()
        return self.engine

    def started_design(self, **options):
        # The production file-credential capability, backed only by fake bytes.
        from tools import stage_execution
        original = stage_execution.operations_from
        secret = self.secret
        class SyntheticSources:
            def __call__(self, *args): return secret
            def resolve_file(self, *args): return b'SYNTHETIC SUBSCRIPTION FILE\n'
        def compose(*args, **kwargs):
            kwargs['credential_provider'] = SyntheticSources()
            return original(*args, **kwargs)
        self.enterContext(mock.patch.object(stage_execution, 'operations_from', side_effect=compose))
        self.calls = []
        return super().started_design(**options)

    def worker_of(self, composed, role, attempt_id=None):
        from baton_v12.job_manager import scheduler
        if attempt_id or getattr(self, '_turning', None):
            # 084L: an attempt's own worker, whatever its role (`DesignApprovalCase.worker_of`).
            return super().worker_of(composed, role, attempt_id)
        jobs = composed.workers[0]['operations']._worker.stage.deployment.jobs
        assigned = scheduler.role_assignment(jobs, self.job_id, role)
        if assigned is not None:
            return next(w['operations']._worker for w in composed.workers if w['worker_id'] == assigned['worker_id'])
        return super().worker_of(composed, role)

    def states(self, job, composed):
        from baton_v12.job_manager import status
        projected = status(job, composed, observed_at=fixture.fixtures.NOW)
        selected = next(j for j in projected['jobs'] if j['job_id'] == self.job_id)
        return {s['kind']: s['state'] for s in selected['stages']}

    def provider_delivery_for(self, role, attempt):
        return providers.SelectedBase.provider_delivery_for(self, role, attempt)

    def provider(self, **operands):
        import subprocess
        original = providers.SelectedBase.provider(self, **operands)
        def run(argv, **options):
            if argv[0] in ('claude', 'codex') and '--version' not in argv:
                from baton_v12.contracts import digest
                self.calls.append(dict(attempt_id=self.current_attempt, argv_prefix=list(argv[:-1]), argv_digest=digest(list(argv)), provider=argv[0]))
            if argv[0] != 'codex':
                return original(argv, **options)
            if argv == ['codex', '--version']:
                os.write(options['stdout'], b'codex-cli 0.169.0\n')
            else:
                self.write_provider_response(options['cwd'], operands.get('edits'))
                raw = (Path(__file__).parents[1] / 'manager/fixtures/codex-0.169.0/turn-success.sanitized.jsonl').read_bytes()
                os.write(options['stdout'], raw)
            return subprocess.CompletedProcess(argv, 0)
        return run

    def turn(self, control, role, attempt_id, roots, **operands):
        import claude_agent, codex_agent
        self.current_attempt = attempt_id
        delivered = self.provider_delivery_for(role, attempt_id)
        if delivered['contract']['selection']['provider'] == 'codex':
            credentials = Path(self.root, 'credential-' + attempt_id[:12])
            credentials.mkdir(exist_ok=True)
            (credentials / 'codex').write_text('SYNTHETIC ONLY\n')
            with mock.patch.object(claude_agent, 'ClaudeAgent', codex_agent.CodexAgent):
                return super().turn(control, role, attempt_id, roots, **operands)
        return super().turn(control, role, attempt_id, roots, **operands)

    def finish_turn(self, held, role, edits, kind=None):
        """Drive the stage keyed KIND (the ROLE's own key by default) to its turn and run it on ROLE's worker."""
        self.drive(held.job, held.composed, kind or role, 'waiting', ticks=16)
        attempts = self.worker_of(held.composed, role).stage._prepared
        pending = [a for a in attempts if a not in {c['attempt_id'] for c in self.calls}]
        self.assertEqual(len(pending), 1, pending)
        attempt = pending[0]
        self.assertEqual(self.turn(held.control, role, attempt, self.mounted(held.composed, role, attempt), edits=edits), 0)
        return attempt

    def create_second(self, held, job_id=None, template=None, selection_args=()):
        import contextlib, io
        from tools import job_manager
        from baton_v12.job_manager import creation
        from tests.job_manager.project_fixture import PROJECT
        self.job_id = job_id or '4b342fb6-1ac6-467e-844a-3b1e241b3db2'
        held.composed.close()
        argv = ['--store', self.job_path, '--incarnation', 'second-create', '--authority-uuid', self.config['authority_uuid'],
            'create', '--instance', self.places['destination'], '--control', self.control_path, '--authority', self.authority_path,
            '--project', PROJECT, '--task', 'second-design', '--job-id', self.job_id, '--request-file', str(Path(self.root, self.job_id + '.json')),
            '--statement', 'Write DESIGN.md.', '--acceptance', 'Independent design and code review.',
            '--work-scope', 'DESIGN.md', '--work-scope', 'harness.py', '--template', template or role_contract.DESIGN_TEMPLATE]
        argv.extend(selection_args)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(job_manager.main(argv, clock=lambda: fixture.fixtures.NOW, stream=io.StringIO()), 0)
        self.work = creation.created_job_of(held.job, self.job_id)['work_id']
        self.created_configuration = json.loads(Path(self.places['deployment']).read_text())
        self.reconnected(held)

class ProviderPairings(ProviderPairingCase):
    def test_two_unpinned_design_code_jobs_reverse_providers_and_keep_correction(self):
        from baton_v12.job_manager import scheduler, submission, review_verdicts
        held = self.started_design()
        pairs = []
        evidence = []
        accepted = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted', findings='Independently checked.'))}
        correction = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='changes-requested', findings='Correct the code.'))}
        for index in range(2):
            if index:
                self.create_second(held)
            self.held = held
            self.a = self.authority()
            self.actor = dict(authority_uuid=self.a.authority_uuid, participant=fixture.OWNER, principal=self.a.principal_of(fixture.OWNER), uid=os.getuid())
            for stage in submission.stages_of(held.job, self.job_id):
                if stage['kind'] in ('implementation', 'review'):
                    # 084L3 (owner Round 12): every configured worker's profile -- a configured role restricts nothing.
                    self.assertEqual(len(stage['eligible_profiles']), 3)
            design = self.finish_turn(held, 'implementation', {'DESIGN.md': 'Reviewed design.\n', 'harness.py': "print('design')\n"})
            design_review = self.finish_turn(held, 'review', accepted)
            self.drive(held.job, held.composed, 'review', 'completed')
            request = self.propose()
            receipt = self.approve(request)
            self.assertEqual(self.approve(request), receipt)
            code = self.finish_turn(held, 'implementation', {'harness.py': "print('code')\n"})
            review = self.finish_turn(held, 'review', correction if index == 0 else accepted)
            author = scheduler.role_assignment(held.job, self.job_id, 'implementation')
            reviewer = scheduler.role_assignment(held.job, self.job_id, 'review')
            self.assertNotEqual(author['canonical_principal'], reviewer['canonical_principal'])
            if index == 0:
                # Restart after the correction verdict, before its next dispatch.
                held.composed.close()
                self.reconnected(held)
                self.assertEqual(scheduler.role_assignment(held.job, self.job_id, 'implementation'), author)
                code = self.finish_turn(held, 'implementation', {'harness.py': "print('corrected')\n"})
                self.assertEqual(scheduler.allocation_of(held.job, code)['worker_id'], author['worker_id'])
                review = self.finish_turn(held, 'review', accepted)
            self.drive(held.job, held.composed, 'review', 'completed')
            verdict = review_verdicts.matching(held.control, attempt_id=review, generation=self.deployment_of(held).generation_of(review))
            self.assertEqual(verdict['disposition'], 'accepted')
            calls = {c['attempt_id']: c for c in self.calls}
            pair = (calls[design]['provider'], calls[design_review]['provider'])
            self.assertEqual((calls[code]['provider'], calls[review]['provider']), pair)
            pairs.append(pair)
            evidence.append(dict(job_id=self.job_id, approval=receipt, author=author, reviewer=reviewer, code_verdict=verdict))
            before = len(self.calls), len(self.starts()), len(self.published_commands)
            held.composed.close()
            self.reconnected(held)
            self.ticks()
            self.assertEqual((len(self.calls), len(self.starts()), len(self.published_commands)), before)
        self.assertEqual(pairs, [('claude', 'codex'), ('codex', 'claude')])
        self.assertEqual(len(self.calls), 10)
        self.assertEqual(len({c['attempt_id'] for c in self.calls}), 10)
        self.assertEqual(len(self.published_commands), 10)
        self.assertEqual({c['attempt_id'] for c in self.published_commands}, {c['attempt_id'] for c in self.calls})
        from baton_v12.worker_manager import model_attribution
        for call in self.calls:
            account = model_attribution.assessment_of(held.control, call['attempt_id'])
            self.assertEqual(account['outcome'], 'matched', account)
            selected = model_attribution.selection_of(held.control, call['attempt_id'])['delivery']
            self.assertEqual(selected['contract']['selection']['provider'], call['provider'])
            call['attribution'] = account['attribution']
            if call['provider'] == 'codex':
                invocation = account['attribution']['invocation']
                self.assertEqual(invocation['argv_digest'], call['argv_digest'])
                self.assertEqual(invocation['argv_prefix'], call['argv_prefix'])
                self.assertEqual(invocation['status'], 0)
            call['allocation'] = scheduler.allocation_of(held.job, call['attempt_id'])
        print('SIMULATED provider pairings ' + json.dumps(dict(jobs=evidence, calls=self.calls), sort_keys=True))


class DedicatedDesignCase(DesignApprovalCase):
    """084L (owner Round 11): design-code/2's design and implementation share the Run's ONE producer binding, which
    any producer-lane worker holds through both (owner Round 12: its configured role restricts nothing)."""
    template = role_contract.DESIGN_TEMPLATE_2
    design_role = 'design'

    def initial_configuration(self):
        from baton_v12.authority import Authority
        given = super().initial_configuration()
        with Authority.open(self.authority_path) as authority:
            participant = 'baton.designer'
            principal = authority.principal_of(participant)
            authority.add_route_handler('impl', participant)
        designer = self.worker('design', participant=participant, principal=principal)
        designer['role'] = designer['deployment']['launch_role'] = None
        given['workers'].append(designer)
        return given

    def exercise_workflow(self):
        from baton_v12.job_manager import scheduler
        held = self.started_design()
        # 084L: ONE SHARED PRODUCER -- the design's dispatch bound the producer slot the implementation shares.
        producer = scheduler.role_assignment(held.job, self.job_id, 'design')
        self.assertEqual(scheduler.role_assignment(held.job, self.job_id, 'implementation'), producer)
        self.assertEqual(self.turn(held.control, 'design', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Reviewed design.\n', 'harness.py': "print('design')\n"}), 0)
        self.drive(held.job, held.composed, 'design', 'completed')
        self.drive(held.job, held.composed, 'design-review', 'waiting')
        review = self.only_attempt(held.composed, 'review')
        accepted = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted', findings='Independently checked.'))}
        self.assertEqual(self.turn(held.control, 'review', review, self.mounted(held.composed, 'review', review), edits=accepted), 0)
        self.drive(held.job, held.composed, 'design-review', 'completed')
        self.assertEqual(scheduler.role_assignment(held.job, self.job_id, 'implementation'), producer)
        self.held = held
        self.a = self.authority()
        self.actor = dict(authority_uuid=self.a.authority_uuid, participant=fixture.OWNER, principal=self.a.principal_of(fixture.OWNER), uid=os.getuid())
        receipt = self.approve()
        reviewer = scheduler.role_assignment(held.job, self.job_id, 'review')
        self.drive(held.job, held.composed, 'implementation', 'waiting')
        # The code attempt is the shared producer's second, beside its design attempt.
        code, = [a for a in self.worker_of(held.composed, 'implementation', held.attempt_id).stage._prepared if a != held.attempt_id]
        self.assertEqual(scheduler.role_assignment(held.job, self.job_id, 'implementation'), producer)
        self.assertEqual(self.turn(held.control, 'implementation', code, self.mounted(held.composed, 'implementation', code), edits={'harness.py': "print('code')\n"}), 0)
        self.drive(held.job, held.composed, 'review', 'waiting')
        attempts = self.worker_of(held.composed, 'review').stage._prepared
        code_review = next(a for a in attempts if a != review)
        self.assertEqual(self.turn(held.control, 'review', code_review, self.mounted(held.composed, 'review', code_review), edits=accepted), 0)
        self.drive(held.job, held.composed, 'review', 'completed')
        self.assertEqual(scheduler.role_assignment(held.job, self.job_id, 'review'), reviewer)
        self.assertEqual(review_cycles.verdict_of(held.control, receipt['design']['verdict_id'])['disposition'], 'accepted')


class DedicatedDesign(DedicatedDesignCase):
    def test_separate_designer_and_code_with_sticky_review(self):
        self.exercise_workflow()


class NineWorkerCase(ProviderPairingCase, DedicatedDesignCase):
    def initial_configuration(self):
        from baton_v12.authority import Authority
        from baton_v12 import provider_policy
        from baton_v12.contracts import digest
        # Start with the qualified synthetic Claude and Pushcoin deployments.
        given = ProviderPairingCase.initial_configuration(self)
        given['workers'] = [w for w in given['workers'] if w['role'] in ('implementation', 'review')]
        seeds = {}
        for worker in given['workers']:
            subscription = 'codex-pushcoin' if worker['worker_id'].startswith('pushcoin') else 'claude'
            seeds[subscription, worker['role']] = worker
        workers = []
        # 084L (owner Round 11): per subscription a PRODUCER -- a stage worker, configured with no role, the one
        # worker of a design-code/2 Run's shared producer binding (design and implementation) -- an implementer and
        # a reviewer.
        with Authority.open(self.authority_path) as authority:
            for subscription in ('codex-default', 'codex-pushcoin', 'claude'):
                for role in (None, 'implementation', 'review'):
                    worker = copy.deepcopy(seeds['codex-pushcoin' if subscription == 'codex-default' else subscription,
                                                 role or 'implementation'])
                    worker_id = (role or 'producer') + '-' + subscription
                    participant = fixture.REVIEWER if worker_id == 'review-claude' else 'baton.' + worker_id
                    authority.add_route_handler('rview' if role == 'review' else 'impl', participant)
                    worker.update(worker_id=worker_id, role=role)
                    deployment = worker['deployment']
                    deployment.update(participant=participant, principal=authority.principal_of(participant), launch_role=role, profile_name=worker_id)
                    contract = deployment.get('provider_contract')
                    if contract is not None:
                        adapter = provider_policy.adapter(contract['selection'], network=deployment['network'])
                        contract['adapter'] = adapter
                        deployment['adapter_digest'] = digest(adapter)
                        if contract['selection']['provider'] == 'codex':
                            deployment['credential_profile']['codex']['reference'] = subscription
                    workers.append(worker)
        if getattr(self, 'pool_size', 9) == 3:
            workers = [w for w in workers if w['worker_id'] in ('implementation-codex-default', 'implementation-codex-pushcoin', 'review-claude')]
        given['workers'] = workers
        # The fixture's original source-worker name is retained as the immutable
        # source binding only; ordinary project creation freezes that source.
        next(w for w in workers if w['worker_id'] == 'implementation-codex-default')['worker_id'] = 'implementation-worker'
        return given



class NineWorkerQualification(NineWorkerCase):
    def test_upgrade_records_follow_the_design_and_review_workers(self):
        from baton_v12.job_manager.submission import stages_of
        from tools import worker_image_upgrade as upgrade
        self.selection_args = ['--design-profile', 'producer-codex-default', '--implementation-profile', 'producer-codex-default', '--review-profile', 'review-claude']
        held = self.started_design()
        # 084B1c: the stage rows as `upgrade_stages` reads them, each with its Job's frozen record.
        stages = upgrade.frozen_stages(held.job, self.job_id, stages_of(held.job, self.job_id))
        document = self.created_configuration
        inputs = json.loads(Path(self.places['install_inputs']).read_bytes())
        # 084L: the shared producer's new image covers both producer stages it holds the binding for.
        for worker_id, kinds in [('producer-codex-default', ['design', 'implementation']), ('review-claude', ['design-review', 'review'])]:
            deployment = upgrade.worker_in(document, worker_id)['deployment']
            selected = dict(worker=worker_id, image='sha256:' + '8' * 64, from_image=deployment['image_digest'],
                            cli_build=deployment['provider_contract']['selection']['cli_build'])
            inputs, document = upgrade.prepare(document, inputs, stages, selected)
            for kind in kinds:
                record = document['stage_image_upgrades'][self.job_id + '/' + kind]
                self.assertEqual(record['kind'], kind)
                self.assertEqual(record.get('worker_ids', [record.get('worker_id')]), [worker_id])
            self.assertEqual(inputs['stage_image_upgrades'], document['stage_image_upgrades'])
            updated = upgrade.worker_in(document, worker_id)['deployment']
            self.assertEqual(updated['provider_contract']['adapter'], deployment['provider_contract']['adapter'])
        self.assertEqual(set(document['stage_image_upgrades']), {self.job_id + '/' + kind for kind in ('design', 'implementation', 'design-review', 'review')})

    def test_default_slots(self):
        self.selection_args = ['--design-profile', 'producer-codex-default', '--implementation-profile', 'producer-codex-default', '--review-profile', 'review-claude']
        self.exercise_workflow()

    def test_pushcoin_slots(self):
        self.selection_args = ['--design-profile', 'producer-codex-pushcoin', '--implementation-profile', 'producer-codex-pushcoin', '--review-profile', 'review-codex-default']
        self.exercise_workflow()

    def test_claude_slots(self):
        self.selection_args = ['--design-profile', 'producer-claude', '--implementation-profile', 'producer-claude', '--review-profile', 'review-codex-pushcoin']
        self.exercise_workflow()


class OneEligibility(NineWorkerCase):
    """084L (owner Round 12, 2026-12-22): execution and the worker read THE ONE ELIGIBILITY (`scheduler.eligible`). In
    a pool of stage producers, implementation and review workers, a design-code/2 Run's design and implementation are
    held by its one bound producer whatever its configured role (`stage_execution._job_workers`), its review by every
    worker independent of it; and each worker -- implementation- or review-configured -- accepts the design stage
    itself (`single_worker._matches`, 084L3: routed and composed in every lane)."""

    def test_execution_and_the_worker_hold_the_one_eligibility(self):
        from baton_v12.job_manager import scheduler, submission
        from tools import stage_execution
        held = self.started_design()
        deployment = held.composed.workers[0]['operations']._worker.stage.deployment
        stages = {s['kind']: s for s in submission.stages_of(held.job, self.job_id)}
        producer = scheduler.role_assignment(held.job, self.job_id, 'design')['worker_id']
        roles = {one['worker_id']: one['role'] for one in held.composed.workers}
        self.assertIn(roles[producer], ('implementation', 'design', None))
        self.assertEqual([one['worker_id'] for one in stage_execution._job_workers(deployment, stages['design'])[1]], [producer])
        self.assertEqual([one['worker_id'] for one in stage_execution._job_workers(deployment, stages['implementation'])[1]], [producer])
        reviewers = [one['worker_id'] for one in stage_execution._job_workers(deployment, stages['design-review'])[1]]
        # Every worker but the bound producer, whose review would not be independent (084L3: whatever its role).
        self.assertEqual(sorted(reviewers), sorted(one for one in roles if one != producer))
        job = submission.job_of(held.job, self.job_id)
        for role in ('implementation', 'review'):
            worker = next(one['operations']._worker for one in held.composed.workers if one['role'] == role)
            with self.subTest(role=role):
                # The design stage under the worker's own profile: accepted outright, never refused for its kind.
                worker._matches(dict(stages['design'], profile_name=worker.given['profile_name'],
                                     profile_digest=worker.given['profile_digest']), job)


class DesignCorrections(NineWorkerCase):
    def test_both_phase_corrections_and_restart_keep_three_private_homes(self):
        """084L: the shared producer and the reviewer keep two private homes (three before one producer binding)."""
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import model_attribution, provider_home
        held = self.started_design()
        self.held = held
        self.a = self.authority()
        self.actor = dict(authority_uuid=self.a.authority_uuid, participant=fixture.OWNER, principal=self.a.principal_of(fixture.OWNER), uid=os.getuid())
        accepted = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted', findings='Checked.'))}
        rejected = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='changes-requested', findings='Correct the candidate.'))}
        def finish(kind, role, edits):
            return self.finish_turn(held, role, edits, kind=kind)
        finish('design', 'design', {'DESIGN.md': 'First design.\n', 'harness.py': "print('design')\n"})
        finish('design-review', 'review', rejected)
        designer = scheduler.role_assignment(held.job, self.job_id, 'design')
        reviewer = scheduler.role_assignment(held.job, self.job_id, 'review')
        held.composed.close()
        self.reconnected(held)
        finish('design', 'design', {'DESIGN.md': 'Corrected design.\n'})
        finish('design-review', 'review', accepted)
        self.drive(held.job, held.composed, 'design-review', 'completed')
        request = self.propose()
        receipt = self.approve(request)
        held.composed.close()
        self.reconnected(held)
        self.assertEqual(self.approve(request), receipt)
        finish('implementation', 'implementation', {'harness.py': "print('code')\n"})
        finish('review', 'review', rejected)
        implementer = scheduler.role_assignment(held.job, self.job_id, 'implementation')
        held.composed.close()
        self.reconnected(held)
        finish('implementation', 'implementation', {'harness.py': "print('corrected code')\n"})
        finish('review', 'review', accepted)
        self.drive(held.job, held.composed, 'review', 'completed')
        # 084L: ONE SHARED PRODUCER -- the designer is the implementer, through both corrections and both restarts.
        self.assertEqual(implementer, designer)
        for role, expected in [('design', designer), ('implementation', implementer), ('review', reviewer)]:
            self.assertEqual(scheduler.role_assignment(held.job, self.job_id, role), expected)
        homes = {}
        for call in self.calls:
            selected = model_attribution.selection_of(held.control, call['attempt_id'])
            identity = selected['delivery']['home_identity']
            locator = provider_home.location(selected['home_root'], identity).resolve()
            homes.setdefault(identity['worker_id'], set()).add(str(locator))
            self.assertEqual(model_attribution.assessment_of(held.control, call['attempt_id'])['outcome'], 'matched')
        # Two workers (the shared producer and the reviewer), each with its one private home.
        self.assertEqual(len(homes), 2)
        self.assertTrue(all(len(paths) == 1 for paths in homes.values()), homes)
        self.assertEqual(len(set.union(*homes.values())), 2)
        self.assertEqual(len(self.calls), 8)
        self.assertEqual(len(self.published_commands), 8)


class DeliveryOnAnotherProvider(NineWorkerCase):
    def test_084D1_the_delivery_review_judges_the_accumulated_change_on_another_provider(self):
        """084D1 (review r1, 10): design-code/2 under `--provider-diversity required` -- two producers on one sticky
        binding, the design an INTERMEDIATE checkpoint (never integration-eligible, not even once its review accepts
        it), the code the DELIVERING one, whose delivery review runs on ANOTHER PROVIDER than both and is the only act
        that makes a checkpoint eligible. SIMULATED providers and engine, real serving path."""
        from baton_v12.job_manager import review_verdicts, scheduler
        self.selection_args = ['--provider-diversity', 'required']
        held = self.started_design()
        self.held = held
        self.a = self.authority()
        self.actor = dict(authority_uuid=self.a.authority_uuid, participant=fixture.OWNER, principal=self.a.principal_of(fixture.OWNER), uid=os.getuid())
        accepted = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted', findings='Independently checked.'))}

        def finish(kind, role, edits):
            return self.finish_turn(held, role, edits, kind=kind)

        def checkpoint(attempt):
            verdict = review_verdicts.matching(held.control, attempt_id=attempt, generation=self.deployment_of(held).generation_of(attempt))
            self.assertEqual(verdict['disposition'], 'accepted')
            return review_cycles.checkpoint_of(held.control, verdict['checkpoint_id'])
        design = finish('design', 'design', {'DESIGN.md': 'Reviewed design.\n'})
        design_review = finish('design-review', 'review', accepted)
        self.drive(held.job, held.composed, 'design-review', 'completed')
        intermediate = checkpoint(design_review)
        self.assertTrue(review_cycles.intermediate_checkpoint(held.control, intermediate['checkpoint_id']))
        self.assertIsNone(review_cycles.integration_checkpoint(held.control, intermediate['line_id']))
        self.approve(self.propose())
        code = finish('implementation', 'implementation', {'harness.py': "print('code')\n"})
        self.assertIsNone(review_cycles.integration_checkpoint(held.control, intermediate['line_id']))
        review = finish('review', 'review', accepted)
        self.drive(held.job, held.composed, 'review', 'completed')
        delivered = checkpoint(review)
        self.assertFalse(review_cycles.intermediate_checkpoint(held.control, delivered['checkpoint_id']))
        self.assertEqual(review_cycles.integration_checkpoint(held.control, delivered['line_id'])['checkpoint_id'], delivered['checkpoint_id'])
        # The accumulated change: the delivered checkpoint carries the design's and the code's edits since the source.
        self.assertLessEqual({'DESIGN.md', 'harness.py'}, set(delivered['evidence']['paths']))
        calls = {c['attempt_id']: c['provider'] for c in self.calls}
        self.assertEqual(calls[design], calls[code])
        self.assertNotIn(calls[review], {calls[design], calls[code]})
        self.assertNotIn(calls[design_review], {calls[design]})
        self.assertEqual(scheduler.run_diversity(held.job, self.job_id), 'required')


class TeamTemplateDelivery(NineWorkerCase):
    """084B2c (084D1 C-b; review r2 rule): a Run created from a team's INSTALLED template (`template add`) is
    dispatched from that template's frozen records and reaches READY FOR INTEGRATION only once its delivery review
    accepts, whatever its stage keys spell -- TABLE-DRIVEN over the subclasses' SPEC `(key, kind, extra)`: non-built-in
    keys, and built-in keys used for other kinds (a producer keyed `review`, a review keyed `implementation`); a
    provider binding (`provider` codex) is the creation check's own table (`test_creation_ports`), since dispatch
    applies one only under a tier map. SIMULATED providers and engine, real creation (its up-front check included)
    and serving path."""
    template = 'team-staged/1'
    spec = (('draft', 'produce', {}), ('plan', 'produce', {}), ('code', 'produce', {}), ('check', 'review', {}))
    # 084B2d: an output's max_bytes every stage writing it declares (unset: the file's default).
    limits = {}

    @property
    def design_role(self):
        return self.spec[0][0]

    def team_file(self):
        stages, before = [], []
        for key, kind, extra in self.spec:
            produces = [dict({'output': name}, **({'max_bytes': self.limits[name]} if name in self.limits else {}))
                        for name in (('proposal', 'handoff') if kind == 'produce' else ('findings', 'logs', 'response'))]
            stages.append(dict({'id': key, 'name': key.title(), 'role': key, 'kind': kind, 'depends_on': before,
                                'consumes': ['proposal'] if kind == 'review' else [], 'produces': produces}, **extra))
            before = [key]
        place = Path(self.root, 'team-staged.json')
        place.write_text(json.dumps({'schema': 'baton.v12.job-template/1', 'template': self.template, 'stages': stages}))
        return place

    def started_design(self, **options):
        import contextlib, io
        from tools import bootstrap, stack_command
        prepare = bootstrap.prepare

        def installed(*args, **kwargs):
            answer = prepare(*args, **kwargs)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = stack_command.cli(['template', 'add', str(self.team_file()), '--instance', self.places['instance']])
            self.assertEqual(code, 0, (out.getvalue(), err.getvalue()))
            return answer
        with mock.patch.object(bootstrap, 'prepare', side_effect=installed):
            return super().started_design(**options)

    ACCEPTED = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted',
                                                      findings='Independently checked.'))}

    def run_to(self, held, keys):
        """Run each stage of KEYS (in order) to completion: a producer writes its own file, a review accepts."""
        kinds = {key: kind for key, kind, _ in self.spec}
        for key in keys:
            edits = self.ACCEPTED if kinds[key] == 'review' else {key + '.txt': key + '\n'}
            self.attempts[key] = self.finish_turn(held, key, edits, kind=key)
            self.drive(held.job, held.composed, key, 'completed', ticks=16)

    def test_084B2c_an_installed_template_reaches_ready_only_after_its_delivery_review(self):
        from baton_v12.job_manager import review_verdicts, scheduler, stage_roles
        from tools import job_observation
        held = self.started_design()
        self.held = held
        self.attempts = {}
        keys = [key for key, _, _ in self.spec]
        self.assertEqual([one['key'] for one in stage_roles.job_stages(held.job, self.job_id)], keys)
        for key in keys[:-1]:
            self.run_to(held, [key])
            # No checkpoint is integration-eligible before the delivery review accepts, nor published READY.
            self.assertFalse(self.eligible(held))
            self.assertNotEqual(self.status_view()['headline'], job_observation.READY_FOR_INTEGRATION)
        delivery = keys[-1]
        self.run_to(held, [delivery])
        # Review r1 C-b: the published Run status reads READY once its delivery review accepts, whatever its key.
        self.assertEqual(self.status_view()['headline'], job_observation.READY_FOR_INTEGRATION)
        verdict = review_verdicts.matching(held.control, attempt_id=self.attempts[delivery],
                                           generation=self.deployment_of(held).generation_of(self.attempts[delivery]))
        self.assertEqual(verdict['disposition'], 'accepted')
        delivered = review_cycles.checkpoint_of(held.control, verdict['checkpoint_id'])
        self.assertEqual(review_cycles.integration_checkpoint(held.control, delivered['line_id'])['checkpoint_id'],
                         delivered['checkpoint_id'])
        # The accumulated change of every producer, on the one producer binding, reviewed by another worker.
        producers = [key for key, kind, _ in self.spec if kind == 'produce']
        self.assertLessEqual({key + '.txt' for key in producers}, set(delivered['evidence']['paths']))
        worker = {key: scheduler.allocation_of(held.job, attempt)['worker_id'] for key, attempt in self.attempts.items()}
        self.assertEqual(len({worker[key] for key in producers}), 1, worker)
        self.assertNotEqual(worker[delivery], worker[producers[-1]])

    def test_084B2d_an_ended_attempt_is_settled_by_its_frozen_lane_whatever_its_key(self):
        """084B2d r1 3: owner settlement of an ended attempt compares the allocation's lane with the stage's FROZEN
        record's (`scheduler.stage_lane`), never its key's built-in lane -- so `writer`, or a producer keyed `review`,
        is settled instead of refused as differing from its allocation."""
        from baton_v12.job_manager import scheduler
        held = self.started_design()
        self.held, self.attempts = held, {}
        first = self.spec[0][0]
        self.run_to(held, [first])
        attempt = self.attempts[first]
        row = scheduler.allocation_of(held.job, attempt)
        settled = held.composed.settle_ended_attempt(stage={'job_id': self.job_id, 'kind': first, 'stage_id': row['stage_id'],
                                                            'episode': row['episode'], 'attempt_id': attempt})
        self.assertEqual((settled['attempt_id'], settled['cleanup']), (attempt, 'retained'))

    def eligible(self, held):
        lines = {one['line_id'] for one in held.control._connection.execute('SELECT line_id FROM review_lines')}
        return any(review_cycles.integration_checkpoint(held.control, line) for line in lines)


class CrossedKeyTemplateDelivery(TeamTemplateDelivery):
    """Built-in keys used for OTHER kinds: a producer keyed `review`, its review keyed `implementation`."""
    spec = (('review', 'produce', {}), ('implementation', 'review', {}))


class TeamWordTemplateDelivery(TeamTemplateDelivery):
    """Non-built-in keys, `writer` then `audit`."""
    spec = (('writer', 'produce', {}), ('audit', 'review', {}))


class SmallLimitTemplateDelivery(TeamTemplateDelivery):
    """084B2d (084B2c r1 C-a; owner: any worker serves any stage): a team template whose review writes its findings
    at 4 KiB -- an output declaration no worker of the pool makes (each declares its built-in's, 1 MiB) -- is
    created and dispatched all the same, reaching READY (the inherited case), and THE STAGE'S FROZEN LIMIT GOVERNS:
    the Run's own manifest, which every worker is served and its result is sealed against, and the review's
    assignment declare 4 KiB, never the worker's limit."""
    spec = (('writer', 'produce', {}), ('audit', 'review', {}))
    limits = {'findings': 4096}

    def test_084B2d_the_stages_4_kib_limit_is_what_every_worker_is_served(self):
        from baton_v12.job_manager import creation, native_handoffs, stage_roles
        held = self.started_design()
        self.held = held
        self.attempts = {}

        def findings(outputs):
            return next((one['constraints']['max_bytes'] for one in outputs if one['name'] == 'findings'), None)
        declared = {findings(one['deployment']['input_manifest']['outputs']) for one in self.created_configuration['workers']}
        self.assertNotIn(4096, declared)
        self.run_to(held, ['writer', 'audit'])
        self.assertEqual(findings(stage_roles.job_outputs(held.job, self.job_id)), 4096)
        self.assertEqual(findings(creation._snapshot_derived(held.job, self.job_id)['input_manifest']['outputs']), 4096)
        stage = native_handoffs.delivered_stage(held.control, self.attempts['audit'])
        self.assertEqual([one for one in stage['produces'] if one['output'] == 'findings'],
                         [{'output': 'findings', 'max_bytes': 4096}])


class SharedOutputLimitDelivery(TeamTemplateDelivery):
    """084B2d (r1 2, C-a): SUCCESSIVE REVIEWS WRITING ONE OUTPUT AT DIFFERENT LIMITS -- `audit` writes `findings` at
    4 KiB, `recheck` at the file's default 1 MiB, so the Run's manifest declares `findings` at 1 MiB -- and the HOST
    seals each assignment at its own stage's limit (`stage_roles.assigned_outputs`): 4,096 bytes of findings pass the
    4 KiB review and 4,097 are refused there (`integrity`/`limit`), while the 1 MiB review takes 4,097. The inherited
    case reaches READY."""
    spec = (('writer', 'produce', {}),
            ('audit', 'review', {'produces': [{'output': 'findings', 'max_bytes': 4096}, {'output': 'logs'},
                                              {'output': 'response'}]}),
            ('fix', 'produce', {}), ('recheck', 'review', {}))

    def findings_of(self, total):
        """An accepted review whose `findings` output (`findings.txt` with the text and a newline, `report.json` with
        it JSON-escaped, 80 bytes more) totals exactly TOTAL bytes: N ASCII characters are 2N + 81 bytes; one newline
        inside them (two bytes escaped) makes an even TOTAL."""
        half = (total - 82) // 4
        text = 'x' * ((total - 81) // 2) if total % 2 else 'x' * half + '\n' + 'x' * ((total - 82) // 2 - 1 - half)
        return {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted', findings=text))}

    def reviewed(self, held, key, total):
        """Run review KEY's turn writing TOTAL bytes of findings; the measured findings directory is TOTAL."""
        attempt = self.finish_turn(held, key, self.findings_of(total), kind=key)
        place = Path(self.mounted(held.composed, key, attempt)['workspace'], 'findings')
        self.assertEqual(sum(one.stat().st_size for one in place.rglob('*') if one.is_file()), total)
        self.attempts[key] = attempt
        return attempt

    def test_084B2d_4096_bytes_pass_the_4_kib_review_and_4097_pass_the_1_mib_review(self):
        held = self.started_design()
        self.held, self.attempts = held, {}
        self.run_to(held, ['writer'])
        self.reviewed(held, 'audit', 4096)
        self.drive(held.job, held.composed, 'audit', 'completed', ticks=16)
        self.run_to(held, ['fix'])
        self.reviewed(held, 'recheck', 4097)
        self.drive(held.job, held.composed, 'recheck', 'completed', ticks=16)

    def test_084B2d_4097_bytes_at_the_4_kib_review_are_refused_by_the_host(self):
        from baton_v12.job_manager import stage_roles
        held = self.started_design()
        self.held, self.attempts = held, {}
        self.run_to(held, ['writer'])
        # The Run's served manifest declares findings at 1 MiB (the larger stage's); the assignment is held to 4 KiB.
        self.assertEqual([one['constraints']['max_bytes'] for one in stage_roles.job_outputs(held.job, self.job_id)
                          if one['name'] == 'findings'], [1048576])
        attempt = self.reviewed(held, 'audit', 4097)
        spoken = []
        for _ in range(16):
            spoken += [one for one in sweep(held.job, held.composed, now=fixture.fixtures.NOW).get('spoken', [])
                       if one.get('attempt_id') == attempt]
        self.assertNotEqual(self.states(held.job, held.composed)['audit'], 'completed')
        refused = [one['detail'] for one in spoken if one.get('outcome') == 'deferred' and one.get('detail')]
        self.assertTrue(refused, spoken)
        self.assertEqual({(one['category'], one['code']) for one in refused}, {('integrity', 'limit')})
        self.assertIn('4096', refused[0]['message'])


class CrossedKeyOwnerApproval(TeamTemplateDelivery):
    """An owner approval after a review keyed `implementation` (a built-in key used for a review): once it accepts,
    the published status names both approval commands, each its own verbatim decision line."""
    spec = (('review', 'produce', {}), ('implementation', 'review', {'approval': 'owner'}),
            ('writer', 'produce', {}), ('audit', 'review', {}))

    def test_084B2c_an_installed_template_reaches_ready_only_after_its_delivery_review(self):
        import shlex
        from tools import job_observation
        held = self.started_design()
        self.held = held
        self.attempts = {}
        self.run_to(held, ['review', 'implementation'])
        doc = self.status_document()
        job = doc['jobs'][0]
        view = job_observation.job_view(doc, job)
        approvals = [one for one in job_observation.decision_actions(job, view['phases']) if one['phase'] == 'implementation']
        self.assertEqual([one['reason'].split(' (step')[0] for one in approvals], ['Awaiting owner approval: Implementation'] * 2)
        self.assertEqual([shlex.split(one['command'])[1:3] for one in approvals], [['run', 'approval'], ['run', 'approve']])
        self.assertNotEqual(view['headline'], job_observation.READY_FOR_INTEGRATION)


class TheLaunchedAssignmentIsTheReservations(unittest.TestCase):
    def test_084B2c_without_a_selection_the_active_tier_map_is_never_read(self):
        """084E1 r3 EDGE: an attempt with no tier record and no supplied selection runs what its reservation's pool
        generation froze (`_launched`): the ACTIVE tier map's entry (opus) never answers for a reserved fable."""
        from baton_v12.job_manager import cost_tier, scheduler
        with mock.patch.object(scheduler, 'allocation_of', return_value={'worker_id': 'w', 'generation': 2}), \
                mock.patch.object(cost_tier, 'attempt_record', return_value=None), \
                mock.patch.object(cost_tier, 'assigned_selection', return_value=None), \
                mock.patch.object(scheduler, '_generation_workers', return_value={'w': {'provider': 'claude'}}), \
                mock.patch.object(scheduler, 'identity_of', return_value={'model': 'claude-fable-5@medium'}), \
                mock.patch.object(cost_tier, 'tier_map', return_value={'claude': {'1': {'model': 'claude-opus-5-5', 'level': 'high'}}}):
            launched = approval._launched(object(), {'attempt_id': 'a'}, {'tier': 1})
        self.assertEqual(launched, dict(worker='w', tier=1, provider='claude', model='claude-fable-5@medium'))


class AnAcceptedIntermediateReviewIsNotForward(unittest.TestCase):
    """084D1 (review r1, C-a): an accepted review of an INTERMEDIATE checkpoint (its writer's grant says so) sends the
    Work back to that producer's claim route, as an accepted design awaiting its owner's approval does; only the
    delivery review's accepted answer moves forward (`StageComposition._next_route`)."""

    def routed(self, *, intermediate=False, designing=False, outcome="accepted"):
        from types import SimpleNamespace
        from tools.stage_execution import StageComposition
        from baton_v12.job_manager import design_approval
        operations = object.__new__(StageComposition)
        operations.role = "review"
        operations.deployment = SimpleNamespace(jobs=object(), control=object())
        operations._claim_route = lambda attempt_id: "claimed:" + attempt_id
        worker = SimpleNamespace(_given_for=lambda stage: {"review_route": "forward"})
        with mock.patch.object(review_cycles, "checkpoint_of", return_value={"writer_id": "writer"}), \
                mock.patch.object(review_cycles, "writer_of", return_value={"runtime_attempt_id": "producer"}), \
                mock.patch.object(review_cycles, "intermediate_checkpoint", return_value=intermediate), \
                mock.patch.object(design_approval, "selected", return_value=designing), \
                mock.patch.object(design_approval, "continuation", return_value=None):
            return operations._next_route(worker, {"outcome": outcome, "checkpoint_id": "checkpoint",
                                                   "attempt_id": "review"}, {"job_id": "job"})

    def test_only_the_delivery_reviews_acceptance_is_forward(self):
        self.assertEqual(self.routed(), "forward")
        self.assertEqual(self.routed(intermediate=True), "claimed:producer")
        self.assertEqual(self.routed(designing=True), "claimed:producer")
        self.assertEqual(self.routed(outcome="correction"), "claimed:producer")

    def test_an_accepted_intermediate_review_owes_no_source_receipts(self):
        """Review r2 (C-a): under reconciliation an accepted intermediate review hands off without the receipts the
        delivery review owes; the delivery review still refuses a line with no accepted integration checkpoint."""
        from types import SimpleNamespace
        from tools.stage_execution import StageComposition
        operations = object.__new__(StageComposition)
        operations.deployment = SimpleNamespace(control=object(), given={}, reconciles=lambda: True, line=lambda: {"line_id": "line-1"})
        answered = {"outcome": "accepted", "line_id": "line-1", "checkpoint_id": "checkpoint", "verdict_id": "verdict"}
        with mock.patch.object(review_cycles, "intermediate_checkpoint", return_value=True), \
                mock.patch.object(review_cycles, "integration_checkpoint", side_effect=AssertionError("read")):
            self.assertIs(operations._source_receipts(None, {"kind": "review"}, answered), answered)
        with mock.patch.object(review_cycles, "intermediate_checkpoint", return_value=False), \
                mock.patch.object(review_cycles, "integration_checkpoint", return_value=None), \
                mock.patch("tools.stage_execution._bound_id", return_value=None):
            with self.assertRaisesRegex(ContractRefusal, "holds no accepted integration checkpoint"):
                operations._source_receipts(None, {"kind": "review"}, answered)


class ProducerApproval(DedicatedDesignCase):
    """084E1: AN APPROVAL AFTER A PRODUCER binds its frozen checkpoint and no verdict. Simulated by marking
    design-code/2's design (a producer) `"approval": "owner"` in the records the approval reads: the stage after it
    (the design review) waits, gated, until the owner approves; then exactly one attempt of it launches, and its
    worker receives the receipt."""

    def setUp(self):
        super().setUp()
        from types import MappingProxyType
        from baton_v12.job_manager import stage_roles
        moved = tuple(MappingProxyType({key: value for key, value in dict(one, **({'approval': 'owner'} if one['key'] == 'design' else {})).items()
                                        if not (key == 'approval' and one['key'] != 'design')})
                      for one in stage_roles.TEMPLATE_STAGES[role_contract.DESIGN_TEMPLATE_2])
        stages = approval._stages
        patch = mock.patch.object(approval, '_stages', lambda store, job_id: moved if stages(store, job_id) else ())
        patch.start()
        self.addCleanup(patch.stop)

    def test_an_approval_after_a_producer_binds_its_checkpoint_and_holds_the_next_stage(self):
        held = self.started_design()
        self.assertEqual(self.turn(held.control, 'design', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Design to approve.\n', 'harness.py': "print('design')\n"}), 0)
        self.drive(held.job, held.composed, 'design', 'completed')
        self.held = held
        self.a = self.authority()
        self.actor = dict(authority_uuid=self.a.authority_uuid, participant=fixture.OWNER, principal=self.a.principal_of(fixture.OWNER), uid=os.getuid())
        self.ticks(4)
        # The design review is the gated next stage: nothing launched for it before the approval.
        reviewers = [a for one in held.composed.workers if one['operations']._worker.stage is not None
                     for a in one['operations']._worker.stage._prepared if a != held.attempt_id]
        self.assertEqual(reviewers, [])
        request = self.propose()
        self.assertEqual(request['stage'], dict(key='design', name=request['stage']['name'], kind='produce'))
        self.assertNotIn('verdict_id', request['design'])
        line = self.line(held)
        self.assertEqual(request['design']['checkpoint_id'], line['current_checkpoint_id'])
        self.assertEqual((request['assignment']['stage'], request['assignment']['role']), ('design-review', 'review'))
        with self.assertRaises(ContractRefusal):
            self.approve(dict(request, epoch=1))
        changed = copy.deepcopy(request)
        changed['design']['head'] = '0' * 40
        with self.assertRaises(ContractRefusal):
            self.approve(changed)
        self.assertIsNone(approval.continuation(held.job, self.job_id))
        # Review r1 2: a producer stopped at a question is answered by its review, never approved, and that answer
        # review is not the gated continuation. SIMULATED at the yield record and the answer address.
        from baton_v12.job_manager import scheduler, submission
        row = next(one for one in submission.stages_of(held.job, self.job_id) if one['kind'] == 'design-review')
        with mock.patch.object(approval.native_handoffs, 'yield_of', lambda *args: dict(message_id='question')):
            with self.assertRaises(ContractRefusal) as asked:
                self.propose()
        self.assertIn('stopped at a question', str(asked.exception))
        # Review r2 2: and only after its settled, successful ending -- a frozen checkpoint whose ending is not
        # settled (or did not complete) is no approved production. SIMULATED at the ending record.
        from baton_v12.job_manager import ending
        with mock.patch.object(ending, 'ending_of', lambda *args: None), self.assertRaises(ContractRefusal) as unsettled:
            self.propose()
        self.assertIn('has not completed', str(unsettled.exception))
        self.assertTrue(approval.gated(held.job, row))
        with mock.patch.object(approval.native_handoffs, 'pending_answer_destination', lambda store, stage: 'reviewer'):
            self.assertFalse(approval.gated(held.job, row))
        receipt = self.approve(request)
        self.assertEqual(self.approve(request), receipt)
        # Review r1 4: the binding names the worker the review slot is bound to -- bound first by the approval when
        # the Run had not bound it -- and the reservation keeps it.
        self.assertEqual(scheduler.slot_assignment(held.job, self.job_id, 'review')['worker_id'], receipt['assignment']['worker'])
        # Review r1 9: restart between the approval's commit and the continuation's dispatch.
        held.composed.close()
        self.reconnected(held)
        starts = len(self.starts())
        self.drive(held.job, held.composed, 'design-review', 'waiting')
        review = self.only_attempt(held.composed, 'review')
        self.assertEqual(scheduler.allocation_of(held.job, review)['worker_id'], receipt['assignment']['worker'])
        roots = self.mounted(held.composed, 'review', review)
        self.ticks()
        held.composed.close()
        self.reconnected(held)
        self.ticks()
        self.assertEqual(len(self.starts()) - starts, 1)
        state = approval.continuation(held.job, self.job_id)
        self.assertEqual(state['launched']['attempt_id'], review)
        context = json.loads(Path(roots['inputs'], 'handoff.json').read_text())
        self.assertEqual(context['design_approval'], receipt)
