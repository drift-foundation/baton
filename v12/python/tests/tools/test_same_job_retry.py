"""The same-Job retry ruling: one replacement attempt per phase, settled first.

Owner ruling (Work ba2410b7-W222363668025047995574513278866249514604): retry
opens ONE replacement attempt for the same phase of the same Job. The original
inputs, approvals, discussion, attempt history and recoverable progress are
preserved; a replacement is admitted only after the exact prior writer can no
longer write; a retry held on that proof names the outstanding settlement to
the operator. Implementation resumes its edits against the original base,
review stays pinned to the exact candidate and can resume notes or test
evidence, and design resumes its draft against the original brief. Replaying
the same retry, including across manager interruption and restart, yields one
replacement. A deliberate change of base or objective uses derived Work.

The 008 and 00V identities the ruling names (entry checkpoint b1b7e347,
retained commit c5d81fe0, the interrupted phases) identify the retained historical pair. The portable cases below reproduce
its SHAPE using disposable repositories and assert generated full identities;
the separate historical smoke imports and exercises the actual pair.
Settlement reuses the accepted 00V owners (`_settle_prior`,
`intake.settle_ended_attempt`, the scheduler's hold/confirm/release) through
the installed `start-phase` entry point. Engine and provider are deterministic
fixtures at their normal boundaries; stores, scheduler, worker adapter, Git
and verification subprocesses are real. No daemon, network or live provider.
"""
import io
import json
import os
import re
import subprocess
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from baton_v12.contracts import ContractRefusal, digest_of_bytes
from baton_v12.job_manager import episodes, submission, sweep
from tests.job_manager import fixtures
from tests.tools import test_design_approval as design_fixture
from tests.tools import test_native_handoffs as native
from tests.tools import test_owner_phase_start as starts
from tools import job_manager
from tests.tools.test_command_refusals import installed  # 01L S6: old argv -> new spelling


def _git(case, root, path, *args):
    """Read one disposable repository with no ambient Git configuration.

    06O: a line's history is Baton's line repository; a history read on the
    mounted workspace is answered there (worker-side commands stay put)."""
    if args and args[0] in ('rev-parse', 'show', 'log', 'cat-file') and '--is-shallow-repository' not in args:
        from baton_v12.worker_manager import review_cycles
        path = review_cycles.line_git(str(path))
    done = subprocess.run(
        ['git', '-C', str(path), *args], capture_output=True, text=True,
        timeout=30, env={'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                         'HOME': str(root), 'GIT_CONFIG_GLOBAL': os.devnull,
                         'GIT_CONFIG_SYSTEM': os.devnull,
                         'GIT_TERMINAL_PROMPT': '0'})
    case.assertEqual(done.returncode, 0, done.stderr)
    return done.stdout.strip()


def _expired(case, control, composed, job, engine, attempt):
    """Drive the interrupted runtime to settled cessation through its owners.

    The 00V shape: the container is gone, the workspace token expires, and the
    ordinary reclaim/settle owners record positive absence and return the
    token. Nothing here releases the reservation: that settlement belongs to
    the retry itself.
    """
    from baton_v12.worker_manager import attempts, intake, tokens
    runtime_id = attempts.attempt_runtime_of(control, attempt)['runtime_id']
    engine.__dict__.setdefault('gone', set()).add(runtime_id)
    later = (datetime.fromisoformat(fixtures.NOW.replace('Z', '+00:00'))
             + timedelta(seconds=tokens.LIFETIME_SECONDS + 60)
             ).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    adapter = job_manager._ReclaimAdapter(
        'docker', engine, custodian_image_digest='sha256:' + 'c' * 64)
    with mock.patch.object(control, '_clock', return_value=later):
        intake.reclaim_expired_resource(control, adapter, attempt_id=attempt,
                                        govern=tokens.workspace_governance())
        intake.settle_revoked_resource(control, adapter, attempt_id=attempt,
                                       govern=tokens.workspace_governance())
        for _ in range(3):
            sweep(job, composed, now=later)
    case.assertEqual(attempts.attempt_runtime_of(control, attempt)
                     ['execution_runtime'], 'destroyed')
    case.enterContext(mock.patch.object(fixtures, 'NOW', later))


def _dropping_big(provider):
    """The replacement's own correction: it drops the oversized transient.

    The mid-write interruption retained `big.txt` inside the committed
    progress; the resumed worker removes it in its own turn, so the corrected
    proposal is the retained edits without the transient — committed progress
    preserved, never silently discarded, never accepted as-is.
    """
    def corrected(*args, **named):
        run = provider(*args, **named)

        def apply(argv, **options):
            import claude_agent
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                os.remove(os.path.join(options['cwd'], 'big.txt'))
            return run(argv, **options)

        return apply

    return corrected


class SameJobRetry(unittest.TestCase):
    """The ruling through the installed CLI over one ordinary two-stage Job."""

    def setUp(self):
        self.c = starts.OwnerPhaseStart()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()

    def git(self, path, *args):
        return _git(self, self.c.root, path, *args)

    def test_008_interrupted_writer_yields_one_replacement_on_the_retained_commit(self):
        """Shape 008: entry checkpoint, one retained commit, mid-write stop.

        The writer enters at the line's declared base (the b1b7e347 shape),
        retains exactly one commit past it (the c5d81fe0 shape), and its
        runtime is interrupted mid-write: the proposal never publishes and the
        writer is never released. The retry is HELD naming the outstanding
        settlement while the writer could still write; once the exact prior
        execution is settled, one replacement attempt resumes its edits
        against the original base with the retained commit preserved —
        across a manager interruption and exact replay.
        """
        from baton_v12.job_manager import owner_phase_start, scheduler
        from baton_v12.worker_manager import (attempts, frozen_output_of,
                                              intake, review_cycles)
        c = self.c
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        original = c.only_attempt(c.ops, 'implementation')
        self.assertEqual(c.turn(
            c.control, 'implementation', original,
            c.mounted(c.ops, 'implementation', original),
            edits={'harness.py': "print('008 retained candidate')\n",
                   'big.txt': 'x' * (1048576 + 4096)}), 1)
        generation = attempts.assignment_of(c.control, original)['generation']
        writer = review_cycles.writer_for_attempt(
            c.control, attempt_id=original, generation=generation)
        line = review_cycles.line_of(c.control, writer['line_id'])
        self.assertEqual((line['state'], writer['state']),
                         ('writing', 'active'))
        # 06O: nothing becomes Baton's commit while the runtime may still
        # write; the retained commit is made once its cessation is settled.
        self.assertEqual(self.git(line['line_path'], 'rev-parse', 'HEAD'), c.base)
        self.assertIsNone(frozen_output_of(c.control, original))
        body = 'Resume the retained 008 candidate and finish the task.'

        def retry():
            return c.select('implementation', 'retry-008', body)

        # HELD: the prior writer can still write. The refusal names the exact
        # attempt and the outstanding settlement obligation, and nothing is
        # selected or advanced.
        with self.assertRaisesRegex(
                ContractRefusal,
                'exact prior runtime cessation; attempt ' + re.escape(original)):
            retry()
        self.assertEqual(episodes.live_of(c.job, 'job-a/implementation')
                         ['attempt_id'], original)
        self.assertEqual(owner_phase_start.pending(c.job, 'job-a'), [])

        _expired(self, c.control, c.ops, c.job, c.engine, original)
        self.assertEqual(scheduler.allocation_of(c.job, original)
                         ['allocation_state'], 'reserved')
        c.ops.close()

        # A manager interruption after settlement, custody and routing keeps
        # the durable progress and admits nothing twice.
        with mock.patch.object(owner_phase_start, 'admit',
                               side_effect=RuntimeError('interrupted before admission')):
            with self.assertRaisesRegex(RuntimeError, 'interrupted before admission'):
                retry()
        self.assertEqual(episodes.live_of(c.job, 'job-a/implementation')
                         ['attempt_id'], original)

        selected = retry()
        self.assertEqual(retry(), selected)
        history = episodes.episodes_of(c.job, 'job-a/implementation')
        self.assertEqual([one['attempt_id'] for one in history],
                         [original, selected['attempt_id']])
        self.assertEqual(history[0]['ended_state'], 'owner-started')
        self.assertEqual(set(selected['opened']),
                         {'job-a/implementation', 'job-a/review'})
        self.assertEqual(len(submission.job_rows(c.job)), 1)

        # The retained commit is preserved as recoverable progress — frozen as
        # the original writer's recovery checkpoint, not accepted, and the
        # line's declared base never moves.
        line = review_cycles.line_of(c.control, writer['line_id'])
        self.assertEqual(line['declared_base'], c.base)
        retained = self.git(line['line_path'], 'rev-parse', 'HEAD')
        self.assertEqual(self.git(line['line_path'], 'rev-parse', retained + '^'), c.base)
        self.assertNotEqual(retained, c.base)
        checkpoint = review_cycles.checkpoint_of(
            c.control, line['current_checkpoint_id'])
        self.assertEqual(checkpoint['evidence']['head'], retained)
        self.assertEqual(checkpoint['evidence']['base'], c.base)
        self.assertEqual(review_cycles.writer_of(
            c.control, checkpoint['writer_id'])['runtime_attempt_id'], original)
        self.assertIsNone(review_cycles.integration_checkpoint(
            c.control, line['line_id']))

        # 00V settlement evidence is retained through its accepted owners.
        self.assertIsNotNone(intake.owner_start_cleanup_of(
            c.control, attempt_id=original))
        released = scheduler.allocation_of(c.job, original)
        self.assertEqual((released['allocation_state'],
                          released['release_reason']),
                         ('released', 'cleanup-retained'))

        # The replacement resumes the edits: its checkout is the retained
        # commit, carrying the mid-write bytes, and its own correction lands
        # one commit past the retained one.
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        self.assertEqual(attempt, selected['attempt_id'])
        workspace = Path(c.mounted(c.ops, 'implementation', attempt)['workspace'])
        self.assertEqual((workspace / 'harness.py').read_text(),
                         "print('008 retained candidate')\n")
        self.assertEqual(self.git(workspace, 'rev-parse', 'HEAD'), retained)
        with mock.patch.object(c, 'provider',
                               side_effect=_dropping_big(c.provider)):
            self.assertEqual(c.turn(
                c.control, 'implementation', attempt,
                c.mounted(c.ops, 'implementation', attempt),
                edits={'harness.py': "print('008 corrected')\n"}), 0)
        c.drive(c.job, c.ops, 'implementation', 'completed')
        c.drive(c.job, c.ops, 'review', 'waiting')
        reviewer = c.only_attempt(c.ops, 'review')
        c.finish_review(reviewer, 'accepted')
        line = review_cycles.line_of(c.control, writer['line_id'])
        corrected = review_cycles.checkpoint_of(
            c.control, line['current_checkpoint_id'])
        self.assertNotEqual(corrected['evidence']['head'], retained)
        self.assertEqual(self.git(line['line_path'], 'rev-parse',
                                  corrected['evidence']['head'] + '^'),
                         retained)

    def test_review_retry_stays_pinned_to_the_exact_candidate(self):
        """The 00V interrupted-review shape: the replacement keeps the pin.

        A reviewer whose exchange answered but whose report never arrived is
        settled, and the one replacement review attempt is attached to exactly
        the candidate checkpoint the interrupted reviewer was pinned to. The
        producer's episode is untouched and the owner's notes resume with the
        replacement.
        """
        from baton_v12.worker_manager import attempts, review_cycles
        c = self.c
        ended = c.ended_answer('review')
        producer = episodes.live_of(c.job, 'job-a/implementation')
        line_id = review_cycles.writer_for_attempt(
            c.control, attempt_id=producer['attempt_id'],
            generation=attempts.assignment_of(
                c.control, producer['attempt_id'])['generation'])['line_id']
        candidate = review_cycles.line_of(c.control, line_id)['current_checkpoint_id']
        self.assertIsNotNone(candidate)
        notes = Path(c.root, 'retry-notes.txt')
        notes.write_text('Prior review notes: checks ran clean; the report never arrived.\n')
        refs = [{'path': str(notes), 'digest': digest_of_bytes(notes.read_bytes())}]
        body = 'Write the missing review of the exact retained candidate.'
        selected = c.select('review', 'retry-review', body, refs)
        self.assertEqual(c.select('review', 'retry-review', body, refs), selected)
        self.assertNotEqual(selected['attempt_id'], ended)
        self.assertEqual(set(selected['opened']), {'job-a/review'})
        self.assertEqual(episodes.live_of(c.job, 'job-a/implementation'), producer)
        history = episodes.episodes_of(c.job, 'job-a/review')
        self.assertEqual([one['attempt_id'] for one in history],
                         [ended, selected['attempt_id']])
        self.assertEqual(review_cycles.line_of(c.control, line_id)
                         ['current_checkpoint_id'], candidate)
        c.reconnect()
        c.drive(c.job, c.ops, 'review', 'waiting')
        self.assertEqual(c.only_attempt(c.ops, 'review'), selected['attempt_id'])
        attached = review_cycles.review_for_attempt(
            c.control, attempt_id=selected['attempt_id'],
            generation=attempts.assignment_of(
                c.control, selected['attempt_id'])['generation'])
        self.assertEqual(attached['checkpoint_id'], candidate)
        c.finish_review(selected['attempt_id'], 'accepted')
        self.assertTrue(any(body in prompt for prompt in c.prompts))
        self.assertEqual(review_cycles.line_of(c.control, line_id)
                         ['current_checkpoint_id'], candidate)


class NamedPhaseRetry(unittest.TestCase):
    """Template labels select the existing contract, with no name-specific code."""

    def setUp(self):
        from baton_v12.job_manager import templates, role_contract
        self.name = 'investigate-runtime-invariants'
        version = 'baton.v12.job-template.retry-fixture/1'
        definition = templates.template_document(templates.IMPLEMENTATION_REVIEW_3)
        definition['version'] = version
        definition['roles'][0]['role'] = self.name
        definition['roles'][1]['depends_on'] = [self.name]
        # A custom template names its own phases (SCH-1b, verify-001).
        definition['roles'][0]['phase'] = 'Investigate runtime invariants'
        definition['roles'][1]['phase'] = 'Review'
        templates.check_template(definition)
        self.enterContext(mock.patch.object(templates, 'TEMPLATES',
            dict(templates.TEMPLATES, **{version: templates._frozen(definition)})))
        # 09I: every registered built-in has its packaged file (084B2e: a built-in Run's output declaration is its
        # pinned version's file, `stage_roles.declared_outputs`); this one's is implementation-review/3's, renamed.
        self.enterContext(mock.patch.object(templates, 'BUILTINS', dict(templates.BUILTINS, **{
            templates.short_name(version): dict(templates.BUILTINS['implementation-review/3'],
                                                template=templates.short_name(version), version=version)})))

        revision = dict(role_contract._HANDOFF, template=version,
            schema='baton.v12.development-role-contract.retry-fixture/1',
            roles=(dict(role_contract._HANDOFF_ROLES[0], role=self.name),
                   dict(role_contract._HANDOFF_ROLES[1],
                        consumes=({'role': self.name, 'output': role_contract.CANDIDATE_OUTPUT},))))
        self.enterContext(mock.patch.object(role_contract, 'TEMPLATE_CONTRACTS',
            (*role_contract.TEMPLATE_CONTRACTS, version)))
        self.enterContext(mock.patch.dict(role_contract._BY_TEMPLATE, {version: revision}))
        self.enterContext(mock.patch.dict(role_contract._REVISIONS, {revision['schema']: revision}))
        role_contract.check_any_role_contract(role_contract.contract_for(version))

        class NamedFixture(starts.OwnerPhaseStart):
            def template_job(fixture, job, **kwargs):
                return super().template_job(job, version=version)

        self.c = NamedFixture()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()

        original_engine = type(self.c.engine).__call__
        def filtered(engine, argv, **kwargs):
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return original_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.c.engine), '__call__', filtered))

    def exercise(self, *, partial):
        from baton_v12.job_manager import owner_phase_start, scheduler
        from baton_v12.worker_manager import attempts, review_cycles, frozen_output_of
        c = self.c
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        old = c.only_attempt(c.ops, 'implementation')
        original_job = submission.job_of(c.job, 'job-a')
        review_before = episodes.episodes_of(c.job, 'job-a/review')
        roots = c.mounted(c.ops, 'implementation', old)
        workspace = Path(roots['workspace'])
        original_bytes = (workspace / 'harness.py').read_bytes()
        if partial:
            (workspace / 'harness.py').write_text("print('unfinished draft')\n")
            (workspace / 'draft-notes.txt').write_text('incomplete; no approval\n')
        c.ops.close()
        # The manager is down and its durable record still says running.
        with self.assertRaisesRegex(ContractRefusal, 'still running'):
            c.settle_exact(old, phase=self.name, operation='settle-named')
        self.assertEqual(scheduler.allocation_of(c.job, old)['allocation_state'], 'reserved')
        c.engine.stopped = True
        settled = c.settle_exact(old, phase=self.name, operation='settle-named')
        self.assertEqual(settled['attempt_id'], old)
        self.assertIsNone(frozen_output_of(c.control, old))
        # A stopped manager and settlement alone never open a replacement.
        self.assertEqual(episodes.live_of(c.job, 'job-a/implementation')['attempt_id'], old)
        self.assertEqual(episodes.episodes_of(c.job, 'job-a/review'), review_before)
        body = 'Continue the same phase using the original inputs and any unfinished draft.'
        with mock.patch.object(owner_phase_start, 'admit', side_effect=RuntimeError('manager interrupted')):
            with self.assertRaisesRegex(RuntimeError, 'manager interrupted'):
                c.select(self.name, 'retry-named', body)
        # Close and reopen the durable owners before replaying the same request.
        c.job.close()
        c.control.close()
        c.job, c.control = c.stores('named-phase-restart')
        selected = c.select(self.name, 'retry-named', body)
        self.assertEqual(c.select(self.name, 'retry-named', body), selected)
        self.assertEqual(selected['stage_id'], 'job-a/implementation')
        self.assertEqual(selected['phase'], self.name)
        self.assertEqual(len(episodes.episodes_of(c.job, selected['stage_id'])), 2)
        self.assertEqual(len(submission.job_rows(c.job)), 1)
        self.assertEqual(submission.job_of(c.job, 'job-a'), original_job)
        self.assertEqual(scheduler.allocation_of(c.job, old), settled['allocation'])
        writer = review_cycles.writer_for_attempt(c.control, attempt_id=old,
            generation=attempts.assignment_of(c.control, old)['generation'])
        line = review_cycles.line_of(c.control, writer['line_id'])
        checkpoint = review_cycles.checkpoint_of(c.control, line['current_checkpoint_id'])
        self.assertEqual(line['declared_base'], c.base)
        self.assertEqual(review_cycles.writer_of(c.control, checkpoint['writer_id'])['runtime_attempt_id'], old)
        self.assertIsNone(review_cycles.integration_checkpoint(c.control, line['line_id']))
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        new = c.only_attempt(c.ops, 'implementation')
        self.assertEqual(new, selected['attempt_id'])
        resumed = c.mounted(c.ops, 'implementation', new)
        path = Path(resumed['workspace'])
        if partial:
            self.assertEqual((path / 'harness.py').read_text(), "print('unfinished draft')\n")
            self.assertEqual((path / 'draft-notes.txt').read_text(), 'incomplete; no approval\n')
        else:
            self.assertEqual((path / 'harness.py').read_bytes(), original_bytes)
            self.assertEqual(checkpoint['evidence']['head'], c.base)
        self.assertEqual(c.turn(c.control, 'implementation', new, resumed,
            edits={'harness.py': "print('finished named phase')\n"}), 0)
        c.drive(c.job, c.ops, 'implementation', 'completed')
        self.assertTrue(any(body in prompt for prompt in c.prompts))
        self.assertEqual(len(episodes.episodes_of(c.job, selected['stage_id'])), 2)

    def test_newly_named_phase_preserves_partial_output_across_restart(self):
        self.exercise(partial=True)

    def test_newly_named_phase_without_draft_uses_original_inputs(self):
        self.exercise(partial=False)


class DesignRetry(design_fixture.DedicatedDesignCase):
    """The ruling for the design role: the draft resumes against the brief."""

    def git(self, path, *args):
        return _git(self, self.root, path, *args)

    def test_design_retry_resumes_the_draft_against_the_original_brief(self):
        from baton_v12.job_manager import design_approval, scheduler
        from baton_v12.worker_manager import attempts, review_cycles
        from tools import stack_command, stage_execution, stopped_settlement
        held = self.started_design()
        self.enterContext(mock.patch.object(
            stopped_settlement, '_composed',
            side_effect=lambda config, jobs, control: stage_execution.operations_from(
                config, jobs, control, engine_run=self.engine,
                credential_provider=lambda *_: self.secret,
                clock=lambda: fixtures.NOW, checkout=self.checkout)))
        self.held = held
        self.a = self.authority()
        self.actor = dict(authority_uuid=self.a.authority_uuid,
                          participant=native.OWNER,
                          principal=self.a.principal_of(native.OWNER),
                          uid=os.getuid())
        self.a.grant_capability(native.OWNER, 'start-phase',
                                scope=self.a.project_work(self.work)['scope'])
        self.rule('style-ruling', 'Keep the design terse; name the invariants first.')
        task = submission.job_of(held.job, self.job_id)

        # The drafted-but-interrupted design: one committed draft commit past
        # the base, the proposal never published, the writer never released.
        self.assertEqual(self.turn(
            held.control, 'design', held.attempt_id, held.roots,
            edits={'DESIGN.md': 'Draft: invariants first.\n',
                   'big.txt': 'x' * (1048576 + 4096)}), 1)
        generation = attempts.assignment_of(held.control, held.attempt_id)['generation']
        writer = review_cycles.writer_for_attempt(
            held.control, attempt_id=held.attempt_id, generation=generation)
        line = review_cycles.line_of(held.control, writer['line_id'])
        self.assertEqual((line['state'], writer['state']), ('writing', 'active'))
        # 06O: nothing becomes Baton's commit while the designer may write.
        self.assertEqual(self.git(line['line_path'], 'rev-parse', 'HEAD'), self.base)

        def retry(operation='retry-design'):
            stream = io.StringIO()
            with mock.patch.object(job_manager, '_utc_clock',
                                   return_value=lambda: fixtures.NOW), \
                    redirect_stdout(stream):
                self.assertEqual(stack_command.main(installed(
                    ['manager', 'start-phase', '--instance', self.places['instance'],
                     '--job', self.job_id, '--phase', 'design',
                     '--request-id', operation,
                     '--body', 'Resume the retained draft against the original brief.'])), 0)
            return json.loads(stream.getvalue())

        # HELD while the designer could still write, naming the obligation.
        with self.assertRaisesRegex(
                ContractRefusal,
                'exact prior runtime cessation; attempt '
                + re.escape(held.attempt_id)):
            retry()
        design_stage = self.job_id + '/design'
        self.assertEqual(episodes.live_of(held.job, design_stage)['attempt_id'],
                         held.attempt_id)

        _expired(self, held.control, held.composed, held.job, self.engine,
                 held.attempt_id)
        selected = retry()
        self.assertEqual(retry(), selected)
        self.assertEqual(set(selected['opened']),
                         {design_stage, self.job_id + '/design-review'})
        history = episodes.episodes_of(held.job, design_stage)
        self.assertEqual([one['attempt_id'] for one in history],
                         [held.attempt_id, selected['attempt_id']])
        self.assertEqual(history[0]['ended_state'], 'owner-started')
        self.assertEqual(len(submission.job_rows(held.job)), 1)
        self.assertEqual(submission.job_of(held.job, self.job_id), task)

        # The draft is retained, the base unchanged, and the standing owner
        # ruling and discussion survive the retry untouched.
        line = review_cycles.line_of(held.control, writer['line_id'])
        self.assertEqual(line['declared_base'], self.base)
        draft = self.git(line['line_path'], 'rev-parse', 'HEAD')
        self.assertEqual(self.git(line['line_path'], 'rev-parse', draft + '^'), self.base)
        checkpoint = review_cycles.checkpoint_of(
            held.control, line['current_checkpoint_id'])
        self.assertEqual(checkpoint['evidence']['head'], draft)
        rulings = design_approval.rulings(held.job, self.job_id)
        self.assertTrue(any('invariants first' in one['record']['body']
                            for one in rulings))
        self.assertIsNone(design_approval.continuation(held.job, self.job_id))

        # The replacement designer resumes the draft under the same brief.
        self.reconnected(held)
        self.drive(held.job, held.composed, 'design', 'waiting')
        attempt = self.only_attempt(held.composed, 'design')
        self.assertEqual(attempt, selected['attempt_id'])
        roots = self.mounted(held.composed, 'design', attempt)
        workspace = Path(roots['workspace'])
        self.assertEqual((workspace / 'DESIGN.md').read_text(),
                         'Draft: invariants first.\n')
        self.assertEqual(self.git(workspace, 'rev-parse', 'HEAD'), draft)
        with mock.patch.object(self, 'provider',
                               side_effect=_dropping_big(self.provider)):
            self.assertEqual(self.turn(
                held.control, 'design', attempt, roots,
                edits={'DESIGN.md': 'Draft: invariants first.\nFinished design.\n',
                       'harness.py': "print('design')\n"}), 0)
        self.drive(held.job, held.composed, 'design', 'completed')
        self.drive(held.job, held.composed, 'design-review', 'waiting')
        review = self.only_attempt(held.composed, 'review')
        accepted = {'review-report.json': json.dumps(dict(
            schema='baton.review-report/1', verdict='accepted',
            findings='Independently checked the resumed draft.'))}
        self.assertEqual(self.turn(held.control, 'review', review,
                                   self.mounted(held.composed, 'review', review),
                                   edits=accepted), 0)
        self.drive(held.job, held.composed, 'design-review', 'completed')
        self.assignment = dict(statement='Implement the design.',
                               scope={'work': ['harness.py'], 'tests': []},
                               verification=['python3', 'harness.py'])
        receipt = self.approve()
        line = review_cycles.line_of(held.control, writer['line_id'])
        self.assertEqual(receipt['design']['checkpoint_id'],
                         line['current_checkpoint_id'])
        self.assertEqual(self.git(line['line_path'], 'rev-parse',
                                  receipt['design']['head'] + '^'), draft)

        # An approved design is final for this Job: a further design retry is
        # refused; a deliberate change of objective uses derived Work.
        self.assertIsNotNone(design_approval.continuation(held.job, self.job_id))
        with self.assertRaisesRegex(ContractRefusal, 'already been approved'):
            retry('retry-after-approval')


class ShallowUnableRetry(unittest.TestCase):
    """D-m: unable commits beyond base, then owner Start on the same Job."""

    def setUp(self):
        self.c = starts.OwnerPhaseStart()
        self.addCleanup(self.c.doCleanups)
        vcs = self.c.vcs
        def with_parent(*args):
            answer = vcs(*args)
            if args[0] == 'commit':
                vcs('commit', '--allow-empty', '--quiet', '-m', 'Declared base above historical root')
            return answer
        # The ordinary fixture's base is a root commit. D-m requires a base
        # with a real parent that the shallow boundary cuts off.
        with mock.patch.object(self.c, 'vcs', side_effect=with_parent):
            self.c.setUp()

    def retry(self, shallow, *, ignored=False, pending=False, unknown=False):
        from baton_v12.worker_manager import frozen_output_of, review_cycles
        c = self.c
        completed, respond = c.completed_review, c.write_provider_response
        agent_heads = []
        failed_program = "import py_compile\npy_compile.compile('harness.py', cfile='__pycache__/harness.pyc', doraise=True)\nraise SystemExit(7)\n" if ignored else 'raise SystemExit(7)\n'

        def prepare(disposition):
            old = completed(disposition)
            if shallow:
                line = review_cycles.line_of(c.control, old['line_id'])
                # Mark the boundary before the failed provider runs. The
                # adapter fixture also uses clone --depth=1 with absent parents.
                Path(line['line_path'], '.git', 'shallow').write_text(c.base + '\n')
            return old

        def agent_commit(cwd, edits):
            respond(cwd, edits)
            if (edits or {}).get('harness.py') == 'raise SystemExit(7)\n':
                if ignored:
                    Path(cwd, 'harness.py').write_text(failed_program)
                    with Path(cwd, '.git', 'info', 'exclude').open('a') as stream:
                        stream.write('\n__pycache__/\nunknown-owner-notes.txt\n')
                _git(self, c.root, cwd, 'add', 'harness.py')
                _git(self, c.root, cwd, '-c', 'user.name=Simulated agent',
                     '-c', 'user.email=agent@example.invalid', 'commit', '--quiet',
                     '-m', 'Retained agent commit before failed verification')
                agent_heads.append(_git(self, c.root, cwd, 'rev-parse', 'HEAD'))

        with mock.patch.object(c, 'completed_review', side_effect=prepare), \
                mock.patch.object(c, 'write_provider_response', side_effect=agent_commit):
            old, producer, line = c.failed_after_checkpoint()
        path = Path(line['line_path'])
        git = lambda *args: _git(self, c.root, path, *args)
        # 06R (FILE-6): the failed turn's files are Baton's commit; the
        # agent's own (possibly shallow) commit is never read or kept.
        failed_head = git('rev-parse', 'HEAD')
        self.assertEqual(len(agent_heads), 1)
        self.assertNotEqual(agent_heads, [failed_head])
        self.assertNotEqual(git('show', '-s', '--format=%an', failed_head), 'Simulated agent')
        self.assertEqual(git('show', failed_head + ':harness.py'), failed_program.rstrip('\n'))
        checkpoint = review_cycles.checkpoint_of(c.control, old['checkpoint_id'])
        self.assertEqual(git('rev-parse', 'HEAD^'), checkpoint['head_object'])
        self.assertNotEqual(checkpoint['head_object'], c.base)
        frozen = frozen_output_of(c.control, producer)
        self.assertEqual(frozen['disposition'], 'unable')
        exchange = {}
        if ignored:
            # Field 017: 154 ignored files, consisting of sealed exchange
            # output and Python bytecode left by the failed verification.
            import py_compile
            import sys
            # The fixture's normal verifier uses a separate view. Reproduce
            # the field's retained-line byproducts with the same failing
            # command on that line, before asking the real owner Start to retry.
            checked = subprocess.run([sys.executable, 'harness.py'], cwd=path, capture_output=True, timeout=30)
            self.assertEqual(checked.returncode, 7, checked.stderr)
            with (path / '.git' / 'info' / 'exclude').open('a') as stream:
                stream.write('\n__pycache__/\nunknown-owner-notes.txt\n')
            exchange_paths = git('ls-files', '--others', '--ignored', '--exclude-standard', '-z').strip('\0').split('\0')
            self.assertIn('output.json', exchange_paths)
            self.assertTrue(any(name.startswith('proposal/') for name in exchange_paths))
            exchange = {name: (path / name).read_bytes() for name in exchange_paths if '__pycache__/' not in name}
            cache = path / '__pycache__'
            self.assertTrue(list(cache.glob('*.pyc')), 'the failed verifier itself left bytecode')
            # Pad the same regenerable byproduct to the observed field count.
            for number in range(154 - len(exchange_paths)):
                py_compile.compile(str(path / 'harness.py'), cfile=str(cache / f'failed-{number}.pyc'), doraise=True)
            self.assertEqual(len(git('ls-files', '--others', '--ignored', '--exclude-standard', '-z').strip('\0').split('\0')), 154)
        if pending or unknown:
            from baton_v12.checkpoint_profiles import GitCheckpointProfile, ProfileRefusal
            from baton_v12.job_manager import owner_phase_start
            if unknown:
                (path / 'unknown-owner-notes.txt').write_text('Preserve this unknown output.\n')
                with self.assertRaisesRegex(ProfileRefusal, 'unknown-owner-notes.txt'):
                    c.select(operation='retry-shallow-unable')
                self.assertTrue(any((path / '__pycache__').iterdir()))
                (path / 'unknown-owner-notes.txt').unlink()
            else:
                # Reproduce the predecessor's exact set comparison at its
                # adapter boundary, leaving the real Start intent pending.
                validate = GitCheckpointProfile.validate_recovery_input
                def old_validator(profile, repository, evidence, *, residue=None):
                    paths = profile._run(['git', '-C', repository, 'ls-files', '--others', '--ignored', '--exclude-standard', '-z'], 'ignored recovery input')
                    if set(filter(None, paths.split('\0'))) != set(residue or {}):
                        raise ProfileRefusal('recovered input contains unaccounted ignored output')
                    return validate(profile, repository, evidence, residue=residue)
                with mock.patch.object(GitCheckpointProfile, 'validate_recovery_input', old_validator):
                    with self.assertRaisesRegex(ProfileRefusal, 'unaccounted ignored output'):
                        c.select(operation='retry-shallow-unable')
            reserved = owner_phase_start.pending(c.job, c.JOB_ID)[0]
            # Reopen durable stores before replaying the exact pending operation.
            c.job.close()
            c.control.close()
            c.job, c.control = c.stores('ignored-output-restart')
        selected = c.select(operation='retry-shallow-unable')
        self.assertEqual(c.select(operation='retry-shallow-unable'), selected)
        if pending or unknown:
            self.assertEqual(selected['attempt_id'], reserved['attempt_id'])
            self.assertFalse(owner_phase_start.pending(c.job, c.JOB_ID))
        if ignored:
            self.assertFalse(list((path / '__pycache__').iterdir()))
            self.assertEqual({name: (path / name).read_bytes() for name in exchange}, exchange)
        self.assertEqual(selected['recovery_input']['evidence']['head'], failed_head)
        self.assertEqual(selected['recovery_input']['evidence']['base'], c.base)
        self.assertEqual(selected['recovery_input']['failure']['attempt_id'], producer)
        c.engine.stopped = False
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        successor = selected['attempt_id']
        self.assertEqual(c.only_attempt(c.ops, 'implementation'), successor)
        workspace = Path(c.mounted(c.ops, 'implementation', successor)['workspace'])
        self.assertEqual(_git(self, c.root, workspace, 'rev-parse', 'HEAD'), failed_head)
        self.assertEqual((workspace / 'harness.py').read_text(), failed_program)
        self.assertEqual(c.turn(c.control, 'implementation', successor,
            c.mounted(c.ops, 'implementation', successor), edits={'harness.py': "print('corrected shallow retry')\n"}), 0)
        c.drive(c.job, c.ops, 'review', 'waiting')
        c.finish_review(c.only_attempt(c.ops, 'review'), 'accepted')
        current = review_cycles.integration_checkpoint(c.control, line['line_id'])
        self.assertEqual(git('rev-parse', current['evidence']['head'] + '^'), failed_head)
        self.assertEqual(frozen_output_of(c.control, producer), frozen)
        self.assertEqual(review_cycles.checkpoint_of(c.control, old['checkpoint_id']), checkpoint)
        self.assertEqual(len(submission.job_rows(c.job)), 1)

    # 06O/06R: the three ignored-residue variants (154 ignored paths, a
    # pending Start over unaccounted ignored output, an unknown ignored file
    # refused by name) tested residue accounting in the worker's own `.git`.
    # Host Git never reads it now and untracked/ignored files do not carry
    # over (DESIGN FILE-5), so those variants were removed.

    def test_owner_start_resumes_shallow_unable_proposal(self):
        self.retry(True)

    def test_owner_start_resumes_full_history_unable_proposal(self):
        self.retry(False)


class ContinuationDelivery(unittest.TestCase):
    """00E/c7d85aa3 shape: two commits, empty response, owner Start, no commit.

    Generated identities stand for 2c0a3e3 -> b8d663a -> 61aa0f5;
    this is deterministic simulation, not a replay of field objects.
    """

    def exercise(self, retained):
        from baton_v12.worker_manager import attempts, frozen_output_of, review_cycles
        c = starts.OwnerPhaseStart()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        original = c.only_attempt(c.ops, 'implementation')
        roots = c.mounted(c.ops, 'implementation', original)
        path = Path(roots['workspace'])
        git = lambda *args: _git(self, c.root, path, *args)
        heads = []
        respond = c.write_provider_response

        def empty_output(cwd, edits):
            import claude_agent
            respond(cwd, edits)
            if not heads:
                for number in ((1, 2) if retained else ()):
                    (Path(cwd) / 'harness.py').write_text(f"print('retained step {number}')\n")
                    git('add', 'harness.py')
                    git('-c', 'user.name=Simulated agent', '-c', 'user.email=agent@example.invalid',
                        'commit', '-qm', f'Retained step {number}')
                    heads.append(git('rev-parse', 'HEAD'))
            Path(claude_agent.worker_response.ROOT, 'response.json').unlink()

        with mock.patch.object(c, 'write_provider_response', empty_output):
            self.assertEqual(c.turn(c.control, 'implementation', original, roots), 0)
        for _ in range(12):
            sweep(c.job, c.ops, now=fixtures.NOW)
        frozen = frozen_output_of(c.control, original)
        self.assertEqual(frozen['disposition'], 'unable')
        # 06R (FILE-6): the agent's two commits are not kept; Baton commits the
        # unable turn's files once, on the base.
        baton_head = git('rev-parse', 'HEAD')
        if retained:
            self.assertNotIn(baton_head, heads)
            self.assertEqual(git('rev-parse', baton_head + '^'), c.base)
        else:
            self.assertEqual(baton_head, c.base)
        heads.append(baton_head)
        c.ops.close()
        selected = c.select(operation='continue-00E-verification')
        self.assertEqual(c.select(operation='continue-00E-verification'), selected)
        c.engine.stopped = False
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        successor = selected['attempt_id']
        self.assertEqual(c.only_attempt(c.ops, 'implementation'), successor)
        self.assertEqual(git('rev-parse', 'HEAD'), heads[-1])
        self.assertEqual(c.turn(c.control, 'implementation', successor,
                               c.mounted(c.ops, 'implementation', successor)), 0)
        result = json.loads((path / 'proposal' / 'result.json').read_text())
        self.assertFalse((path / 'proposal' / 'objects.bundle').exists())
        if not retained:
            self.assertEqual(result['disposition'], 'no-candidate')
            for _ in range(12):
                sweep(c.job, c.ops, now=fixtures.NOW)
            self.assertEqual(frozen_output_of(c.control, successor)['disposition'], 'unable')
            review = episodes.live_of(c.job, 'job-a/review')
            self.assertNotIn(review['attempt_id'], c.worker_of(c.ops, 'review').stage._prepared)
            return
        self.assertEqual(result['disposition'], 'candidate')
        self.assertNotIn('head', result)
        self.assertEqual(result['base'], c.base)
        self.assertEqual(result['verification']['status'], 0)
        c.drive(c.job, c.ops, 'review', 'waiting')
        reviewer = c.only_attempt(c.ops, 'review')
        attached = review_cycles.review_for_attempt(c.control, attempt_id=reviewer,
            generation=attempts.assignment_of(c.control, reviewer)['generation'])
        checkpoint = review_cycles.checkpoint_of(c.control, attached['checkpoint_id'])
        self.assertEqual(checkpoint['evidence']['head'], heads[-1])
        self.assertEqual(checkpoint['evidence']['base'], c.base)
        c.finish_review(reviewer, 'accepted')
        self.assertEqual(git('rev-parse', 'HEAD'), heads[-1])
        self.assertEqual(frozen_output_of(c.control, original), frozen)
        self.assertEqual(len(submission.job_rows(c.job)), 1)

    def test_owner_continuation_delivers_two_retained_commits_without_new_commit(self):
        self.exercise(True)

    def test_owner_continuation_at_base_without_commit_stays_no_candidate(self):
        self.exercise(False)


if __name__ == '__main__':
    unittest.main()
