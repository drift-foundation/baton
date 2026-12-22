"""Real stores/CLI/scheduling, with deterministic simulated engine and provider.

The field UUID is a disposable fixture, not an operation on the field instance.
"""
import io
import json
import shlex
import unittest
from unittest import mock

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, episodes, job_control, manual_takeover, owner_closure, owner_phase_start, projection, scheduler, sweep
from baton_v12.worker_manager import attempts, frozen_output_of
from tests.job_manager import fixtures
from tests.tools import test_owner_phase_start as fixture
from tools import instance, job_manager, job_observation, job_viewer
from tools.manual_job import _owner_actor

JOB = 'befab126-82c4-4869-a981-c8bf0d3f7703'
COMMENT = '  Candidate landed via independent offline review in 46689432.\nClose the failed execution.  '


class OwnerCommentedClosure(unittest.TestCase):
    def setUp(self):
        self.c = fixture.OwnerPhaseStart()
        self.c.JOB_ID = JOB
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        with Authority.open(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            authority.grant_capability('baton.slaw', 'close', scope=authority.project_work(self.c.work)['scope'])
        self.actor = _owner_actor(instance.read(self.c.places['instance']), self.c.places['instance'])

    def command(self, verb, *args):
        out = io.StringIO()
        self.assertEqual(job_manager.main([verb, '--instance', self.c.places['instance'], '--job', JOB, *args],
                                         clock=lambda: fixtures.NOW, stream=out), 0)
        return json.loads(out.getvalue())

    def take(self):
        return self.command('take-manual-control', '--request-id', 'take')

    def close(self, comment=COMMENT, operation='close'):
        return self.command('close-job', '--request-id', operation, '--comment', comment)

    def status(self):
        return projection.status(self.c.job, self.c.ops, observed_at=fixtures.NOW)

    def failed(self):
        c = self.c
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        self.assertEqual(c.turn(c.control, 'implementation', attempt, c.mounted(c.ops, 'implementation', attempt), status=1), 0)
        c.drive(c.job, c.ops, 'implementation', 'exceptional')
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        c.ops.close()
        return attempt

    def test_host_phase_open_refuses_closure_and_failure_keeps_priority(self):
        """045: every closure path refuses an open host phase; a failed phase stays FAILED."""
        self.failed()
        self.take()
        self.command('start-host-phase', '--phase', 'review', '--statement', 'Review the retained candidate on the host')
        self.assertEqual(job_observation.job_view(self.status(), self.status()['jobs'][0])['headline'], 'FAILED')
        with self.assertRaisesRegex(ContractRefusal, 'host phase review of Run ' + JOB + ' is still open.*run finish-host-phase ' + JOB):
            self.close()
        self.assertIsNone(owner_closure.receipt_in(self.c.job._connection, JOB))
        self.command('finish-host-phase', '--phase', 'review', '--outcome', 'success', '--evidence', 'review-2026-12-14.md',
                     '--note', 'Accepted on the host')
        self.assertEqual(self.close()['comment'], COMMENT)
        view = job_observation.job_view(self.status(), self.status()['jobs'][0])
        self.assertNotEqual(view['headline'], 'HOST')

    def test_field_failure_replay_restart_archive_restore_and_detail(self):
        c = self.c
        attempt = self.failed()
        before = self.status()['jobs'][0]['stages']
        frozen = frozen_output_of(c.control, attempt)
        history = episodes.episodes_of(c.job, JOB + '/implementation')
        receipts = list(c.job._connection.execute('SELECT * FROM operations ORDER BY rowid'))
        with self.assertRaisesRegex(ContractRefusal, 'take-manual-control'):
            self.close()
        self.assertEqual(list(c.job._connection.execute('SELECT * FROM operations ORDER BY rowid')), receipts)
        takeover = self.take()
        receipt = self.close()
        self.assertEqual(receipt['comment'], COMMENT)
        self.assertEqual(receipt['recorded_by'], self.actor)
        self.assertEqual(receipt['work_id'], c.work)
        self.assertEqual(receipt['recorded_at'], fixtures.NOW)
        self.assertEqual(self.close(), receipt)
        for comment, operation in [('different', 'close'), (COMMENT, 'another')]:
            with self.assertRaises(ContractRefusal):
                self.close(comment, operation)
        with JobStore.open(c.job_path, authority_uuid=c.config['authority_uuid'], incarnation='restart', clock=lambda: fixtures.NOW) as restarted:
            self.assertEqual(owner_closure.receipt_in(restarted._connection, JOB), receipt)
        c.reconnect()
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        self.assertEqual(len(c.engine.starts), 1)
        c.ops.close()
        with self.assertRaisesRegex(ContractRefusal, 'owner closed'):
            c.select(operation='after-close')
        document = self.status()
        job = document['jobs'][0]
        for old, new in zip(before, job['stages']):
            for key in old.keys() - {'gates'}:
                self.assertEqual(new[key], old[key], key)
        self.assertEqual(job['manual_takeover'], takeover)
        self.assertEqual(episodes.episodes_of(c.job, JOB + '/implementation'), history)
        self.assertEqual(frozen_output_of(c.control, attempt), frozen)
        self.assertEqual(frozen['disposition'], 'unable')
        self.assertEqual(job_observation.job_view(document, job)['headline'], 'FAILED')
        out = io.StringIO()
        job_viewer.main(['--job', JOB], source=lambda: document, stream=out)
        for text in ('CLOSED', 'FAILED', '46689432', 'baton.slaw'):
            self.assertIn(text, out.getvalue())
        self.assertFalse(job['archived'])
        # 03H: a closed Run is not archivable on its own; its Job has no terminal outcome yet.
        with self.assertRaisesRegex(ContractRefusal, 'Runs are never archived.*job archive J'):
            self.command('archive-job', '--request-id', 'archive')
        with self.assertRaisesRegex(ContractRefusal, 'no terminal outcome.*baton-v12-stack job close '):
            job_manager.main(['archive-work', '--instance', self.c.places['instance'], '--job', c.work, '--request-id', 'archive'], clock=lambda: fixtures.NOW, stream=io.StringIO())
        self.assertFalse(self.status()['jobs'][0]['archived'])
        self.assertEqual(self.close(), receipt)
        self.assertEqual(self.status()['jobs'][0]['stages'], job['stages'])
        for old in receipts:
            self.assertEqual(c.job._connection.execute('SELECT * FROM operations WHERE operation_id=?', (old['operation_id'],)).fetchone(), old)

    # -- 01L S6b: `job close J` composes the Run closure and the Job closure --

    CLOSE_OP = '7d0f3a52-1c7e-4f43-9b0e-2f1e64c8a4d1'

    def job(self, *argv):
        import contextlib
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(['job', *argv])
        return code, out.getvalue(), err.getvalue()

    def job_close(self, operation=None, outcome='cancelled'):
        return self.job('close', self.c.work, '--instance', self.c.places['instance'], '--participant', 'baton.slaw',
                        '--request-id', operation or self.CLOSE_OP, '--outcome', outcome, '--rationale', COMMENT)

    def display(self):
        with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            return authority.work_display_id(self.c.work) or self.c.work

    def work_status(self):
        with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            return authority.project_work(self.c.work)

    def run_exits(self, err, text):
        """07H: run every exit the refusal printed, through the installed dispatcher, with
        `<text>` filled; `(argv, code, stdout, stderr)` per exit."""
        lines = [line[line.index('baton-v12-stack '):] for line in err.splitlines()[1:] if 'baton-v12-stack ' in line]
        self.assertTrue(lines, err)
        ran = []
        for line in lines:
            argv = [text if word == '<text>' else word for word in shlex.split(line)][1:]
            ran.append((argv, *self.job(*argv[1:])))
        return ran

    def test_job_close_refuses_a_live_run_and_names_its_exits(self):
        c = self.c
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        c.ops.close()
        code, out, err = self.job_close()
        self.assertEqual((code, out), (2, ''), err)
        # 07H: one refusal line, then each exit as its own command line (argv data); a live Run names
        # `job cancel J --run R --reason <text>` only.
        refused, *exits = err.splitlines()
        display = self.display()
        for text in ('Run ' + JOB + ' is live', 'nothing was done', 'baton-v12-stack job cancel ' + display + ' --run ' + JOB):
            self.assertIn(text, refused)
        self.assertNotIn('take-manual-control', err)
        self.assertTrue(any(line.endswith("baton-v12-stack job cancel " + display + " --run " + JOB + " --instance "
                                          + c.places['instance'] + " --reason '<text>'") for line in exits), err)
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))
        self.assertEqual(self.work_status()['status'], 'open')
        # The printed exit runs as printed: the cancellation is requested.
        [(argv, code, out, err)] = self.run_exits(err, 'Not needed')
        self.assertEqual((argv[:2], code), (['job', 'cancel'], 0), err)
        from baton_v12.job_manager import cancellation
        self.assertIsNotNone(cancellation.requests_of(c.job).get(JOB))

    def test_job_close_never_closes_an_owner_held_run_and_its_printed_completion_does(self):
        """07H (owner ruling 2026-12-19 05:30): a Run the owner holds (take-manual-control) is not live and
        not terminal; `job close` refuses naming `job complete-run`, and that printed command makes it so."""
        c = self.c
        code, out, err = self.job('take-manual-control', c.work, '--instance', c.places['instance'], '--request-id', 'take')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['job_id'], JOB)
        code, out, err = self.job_close()
        self.assertEqual((code, out), (2, ''), err)
        self.assertIn('Run ' + JOB + ' is not live and has no final disposition', err)
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))
        self.assertEqual(self.work_status()['status'], 'open')
        [(argv, code, out, said)] = self.run_exits(err, COMMENT)
        self.assertEqual((argv[:2], argv[argv.index('--run') + 1], code), (['job', 'complete-run'], JOB, 0), said)
        completed = owner_closure.receipt_in(c.job._connection, JOB)
        self.assertEqual((completed['completed'], completed['comment']), (True, COMMENT))
        code, out, err = self.job_close()
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual([(one['run'], one['run_state']) for one in answer['runs']], [(JOB, 'ended')])
        work = self.work_status()
        # The outcome is recorded as given: a cancellation is never DONE.
        self.assertEqual((work['status'], work['outcome']), ('closed', 'cancelled'))
        # The same request replays and changes nothing.
        operations = list(c.job._connection.execute('SELECT * FROM operations ORDER BY rowid'))
        code, again, err = self.job_close()
        self.assertEqual(code, 0, err)
        again, first = json.loads(again), dict(answer)
        replay, original = again.pop('job_closure'), first.pop('job_closure')
        self.assertEqual((replay.pop('replayed'), original.pop('replayed')), (True, False))
        self.assertEqual(again, first)
        self.assertEqual(owner_closure.receipt_in(c.job._connection, JOB), completed)
        self.assertEqual(list(c.job._connection.execute('SELECT * FROM operations ORDER BY rowid')), operations)

    def test_job_close_of_a_failed_run_needs_nothing_more(self):
        """07H: a FAILED Run (observed through the manager) is terminal; `job close` closes the Job and adds no Run closure."""
        c = self.c
        self.failed()
        code, out, err = self.job_close()
        self.assertEqual(code, 0, err)
        self.assertEqual([(one['run'], one['run_state']) for one in json.loads(out)['runs']], [(JOB, 'ended')])
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))
        self.assertEqual(self.work_status()['status'], 'closed')

    def test_job_close_keeps_an_ended_runs_own_closure(self):
        c = self.c
        self.failed()
        self.take()
        receipt = self.close()
        code, out, err = self.job_close()
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual([(one['run_state'], one['run_closure']) for one in answer['runs']], [('ended', None)])
        self.assertEqual(owner_closure.receipt_in(c.job._connection, JOB), receipt)
        self.assertEqual(self.work_status()['status'], 'closed')

    def manager(self, verb, *args):
        out = io.StringIO()
        self.assertEqual(job_manager.main([verb, '--instance', self.c.places['instance'], *args],
                                         clock=lambda: fixtures.NOW, stream=out), 0)
        return json.loads(out.getvalue())

    def host_only_job(self):
        """A captured Job whose only Run is an open 045 host Run with an open phase."""
        import uuid
        from tools import project_catalog
        c = self.c
        owner = project_catalog._authenticate(instance.read(c.places['instance']), c.places['instance'])
        team, project = str(uuid.uuid4()), str(uuid.uuid4())
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            authority.register_team(owner, team, 'Baton', operation_id=str(uuid.uuid4()))
            authority.register_project(owner, project, 'Baton-v12', team, owner.sources[0], operation_id=str(uuid.uuid4()))
            work = authority.capture_work(owner, project_uuid=project, source=owner.sources[0], display_name='Host only',
                                          objective='A Job managed entirely on the host.', operation_id=str(uuid.uuid4()))['work_id']
            authority.grant_capability('baton.slaw', 'close', scope=authority.project_work(work)['scope'])
            self.captured_in = (owner, project)
        run = self.manager('open-host-run', '--work', work, '--request-id', str(uuid.uuid4()), '--statement', 'Host fix',
                           '--phase', 'implementation')['run']['job_id']
        return work, run

    def host_close(self, work, outcome, *extra, operation=None):
        return self.job('close', work, '--instance', self.c.places['instance'], '--participant', 'baton.slaw',
                        '--request-id', operation or self.CLOSE_OP, '--outcome', outcome, '--rationale', COMMENT, *extra)

    def test_job_close_of_a_host_only_job_ends_its_open_phase_and_closes_both(self):
        """057 (owner ruling 2026-12-16): a MANUAL host Run has no worker to stop,
        so closing its Job ends it; an open host phase finishes superseded."""
        from baton_v12.job_manager import host_phases
        work, run = self.host_only_job()
        code, out, err = self.host_close(work, 'non-satisfying')
        self.assertEqual(code, 0, err)
        [closed] = json.loads(out)['runs']
        self.assertEqual((closed['run'], closed['run_state'], closed['run_closure']['comment']), (run, 'held', COMMENT))
        [phase] = host_phases.report(self.c.job, run)['phases']
        self.assertEqual((phase['finish']['outcome'], phase['finish']['actor'], phase['finish']['evidence']),
                         ('superseded', 'baton.slaw', ['Job ' + self.display_of(work) + ' close: non-satisfying']))
        self.assertTrue(host_phases._all(self.c.job, host_phases.CLOSE).get(run))
        with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            self.assertEqual((authority.project_work(work)['status'], authority.project_work(work)['outcome']),
                             ('closed', 'non-satisfying'))
        # Replay changes nothing and answers the same Run closure.
        operations = list(self.c.job._connection.execute('SELECT * FROM operations ORDER BY rowid'))
        code, again, err = self.host_close(work, 'non-satisfying')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(again)['runs'][0]['run_closure'], closed['run_closure'])
        self.assertEqual(list(self.c.job._connection.execute('SELECT * FROM operations ORDER BY rowid')), operations)

    def test_a_misattributed_owner_statement_refuses_before_any_host_run_is_ended(self):
        """08X (review r3): every refusal the closure can raise -- the owner-statement attribution among them -- is
        validated before this close ends an open host Run, so a refused close leaves the Run and its phase open."""
        from baton_v12.job_manager import host_phases
        work, run = self.host_only_job()
        code, _out, err = self.host_close(work, 'satisfied-elsewhere', '--evidence', 'baton.other', '--evidence-kind', 'owner-statement')
        self.assertNotEqual(code, 0)
        self.assertIn("is the closing participant's own", err)
        self.assertFalse(host_phases._all(self.c.job, host_phases.CLOSE).get(run))
        [phase] = host_phases.report(self.c.job, run)['phases']
        self.assertIsNone(phase.get('finish'))
        with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            self.assertEqual(authority.project_work(work)['status'], 'open')
        # Attributed to the closing owner, the same statement closes the Job and ends its Run.
        code, _out, err = self.host_close(work, 'satisfied-elsewhere', '--evidence', 'baton.slaw', '--evidence-kind', 'owner-statement',
                                          operation='close-attributed')
        self.assertEqual(code, 0, err)
        self.assertTrue(host_phases._all(self.c.job, host_phases.CLOSE).get(run))

    def display_of(self, work):
        with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            return authority.work_display_id(work) or work

    def test_host_job_closes_satisfying_with_a_commit_in_one_command_then_archives(self):
        """057: `job close J --outcome satisfying --evidence <commit>` on a host-fixed
        Job takes no Baton candidate; it ends the host Run, closes the Job with
        the satisfied-elsewhere citation (SATISFIED), and a plain archive works."""
        from baton_v12.authority import satisfied_elsewhere
        from baton_v12.job_manager import host_phases
        work, run = self.host_only_job()
        commit = 'd' * 40
        code, out, err = self.host_close(work, 'satisfying', '--evidence', commit)
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual((answer['requested_outcome'], answer['recorded_outcome']), ('satisfying', 'satisfied-elsewhere'))
        self.assertEqual(answer['note'], 'recorded as satisfied-elsewhere (no Baton candidate)')
        code, helped, err = self.job('close', '--help')
        self.assertEqual(code, 0, err)
        self.assertIn('recorded as satisfied-elsewhere (no Baton candidate)', ' '.join(helped.split()))
        self.assertEqual(answer['runs'][0]['run_closure']['comment'], COMMENT)
        [phase] = host_phases.report(self.c.job, run)['phases']
        self.assertEqual((phase['finish']['outcome'], phase['finish']['evidence']),
                         ('superseded', ['Job ' + self.display_of(work) + ' close: satisfied-elsewhere', 'main-commit ' + commit]))
        with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            closed = authority.project_work(work)
        self.assertEqual((closed['status'], closed['outcome']), ('closed', 'satisfied-elsewhere'))
        self.assertEqual(satisfied_elsewhere.parse(closed['rationale'], work)[1],
                         dict(schema=satisfied_elsewhere.SCHEMA, kind='main-commit', reference=commit))
        code, again, err = self.host_close(work, 'satisfying', '--evidence', commit)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(again)['runs'], answer['runs'])
        out = io.StringIO()
        self.assertEqual(job_manager.main(['archive-work', '--instance', self.c.places['instance'], '--job', work, '--request-id', 'archive-057'],
                                         clock=lambda: fixtures.NOW, stream=out), 0)
        self.assertTrue(json.loads(out.getvalue())['archived'])

    def delivering_job(self):
        """06H: a second captured Job of the same project, the one a `work` citation names."""
        import uuid
        owner, project = self.captured_in
        with Authority.open(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            return authority.capture_work(owner, project_uuid=project, source=owner.sources[0], display_name='Delivering',
                                          objective='The Job that delivered it.', operation_id=str(uuid.uuid4()))['work_id']

    def refusal_of(self, *argv):
        """(exit code, stderr, the refusal's exits as data) from the installed dispatcher."""
        from tools import command_errors
        seen, original = [], command_errors.exit_lines
        with mock.patch.object(command_errors, 'exit_lines', side_effect=lambda error: seen.append(error) or original(error)):
            code, out, err = self.job(*argv)
        self.assertEqual(out, '', err)
        return code, err, getattr(seen[0], 'exits', None) if seen else None

    def replay(self, exit_, value=None):
        """Run one printed exit through the installed dispatcher, its placeholder (if any) filled with `value`."""
        import contextlib
        from tools import stack_command
        self.assertEqual(exit_['command'][0], 'baton-v12-stack')
        fill = (exit_.get('fill') or [None])[0]
        argv = [word if fill is None else word.replace(fill, value) for word in exit_['command'][1:]]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(argv)
        return code, out.getvalue(), err.getvalue()

    def test_close_cites_a_delivering_job_by_display_id_and_records_its_canonical_id(self):
        """06H (owner 2026-12-17): `job close J --outcome satisfied-elsewhere --evidence 04J --evidence-kind work`
        resolves the display ID like every other job verb and records the full Job ID."""
        from baton_v12.authority import satisfied_elsewhere
        work, run = self.host_only_job()
        delivering = self.delivering_job()
        shown = self.display_of(delivering)
        self.assertNotEqual(shown, delivering)
        code, out, err = self.host_close(work, 'satisfied-elsewhere', '--evidence', shown, '--evidence-kind', 'work')
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual(answer['job_closure']['delivery_evidence'], dict(schema=satisfied_elsewhere.SCHEMA, kind='work', reference=delivering))
        with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            closed = authority.project_work(work)
        self.assertEqual((closed['status'], closed['outcome']), ('closed', 'satisfied-elsewhere'))
        self.assertEqual(satisfied_elsewhere.parse(closed['rationale'], work)[1]['reference'], delivering)
        from baton_v12.job_manager import host_phases
        self.assertIn('work ' + delivering, host_phases.report(self.c.job, run)['phases'][0]['finish']['evidence'])
        # The same request with the full ID is the same request: it replays.
        code, again, err = self.host_close(work, 'satisfied-elsewhere', '--evidence', delivering, '--evidence-kind', 'work')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(again)['job_closure']['closed'], answer['job_closure']['closed'])

    def test_close_citing_an_unknown_or_its_own_job_refuses_with_runnable_exits(self):
        work, run = self.host_only_job()
        delivering = self.delivering_job()
        for given, texts in (('ZZZ', ('--evidence ZZZ names no Job of this instance', 'nothing was closed')),
                             (self.display_of(work), ('--evidence ' + self.display_of(work) + ' is Job ' + work, 'the Job being closed'))):
            code, err, exits = self.refusal_of('close', work, '--instance', self.c.places['instance'], '--participant', 'baton.slaw',
                                               '--request-id', self.CLOSE_OP, '--outcome', 'satisfied-elsewhere', '--rationale',
                                               'Delivered by the other Job', '--evidence', given, '--evidence-kind', 'work')
            self.assertEqual(code, 2, err)
            for text in texts:
                self.assertIn(text, err)
            self.assertEqual([one['label'] for one in exits], ['list', 'retry'])
            self.assertEqual(exits[0]['command'], ['baton-v12-stack', 'job', 'list', '--instance=' + self.c.places['instance']])
            self.assertIn('--instance=' + self.c.places['instance'], exits[1]['command'])
            self.assertIn('--evidence <Job ID>', ' '.join(exits[1]['command']))
            self.assertIn('first replace <Job ID>', err)
            self.assertIn(shlex.join(exits[1]['command']), err)
            with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
                self.assertEqual(authority.project_work(work)['status'], 'open')
            from baton_v12.job_manager import host_phases
            self.assertEqual(host_phases.report(self.c.job, run)['open_phases'], ['implementation'])
        # Both exits run as printed: the listing, then the retry with the delivering Job's display ID.
        code, listed, err = self.replay(exits[0])
        self.assertEqual(code, 0, err)
        self.assertIn(self.display_of(delivering), listed)
        code, out, err = self.replay(exits[1], self.display_of(delivering))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['job_closure']['delivery_evidence']['reference'], delivering)

    def test_satisfied_elsewhere_verb_cites_a_job_by_display_id(self):
        """A3 (review r2): every carried selector is printed `--flag=VALUE`, so a dash-leading
        store path (`-archive.db`, a copy of the Authority, selected relative to its directory) replays."""
        import os
        import sqlite3
        work, _ = self.host_only_job()
        delivering = self.delivering_job()
        here = os.path.dirname(self.c.authority_path)
        with sqlite3.connect(self.c.authority_path) as source, sqlite3.connect(os.path.join(here, '-archive.db')) as copy:
            source.backup(copy)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(here)
        uuid_ = self.c.config['authority_uuid']
        base = ['satisfied-elsewhere', self.display_of(work), '--authority-store=-archive.db', '--authority-uuid', uuid_,
                '--participant', 'baton.slaw', '--request-id', self.CLOSE_OP, '--rationale', 'Delivered by the other Job',
                '--evidence-kind', 'work']
        for given, text in (('ZZZ', '--evidence-reference ZZZ names no Job of this instance'),
                            (self.display_of(work), '--evidence-reference ' + self.display_of(work) + ' is Job ' + work)):
            code, err, exits = self.refusal_of(*base, '--evidence-reference', given)
            self.assertEqual(code, 2, err)
            self.assertIn(text, err)
            self.assertEqual([(one['label'], one.get('fill')) for one in exits], [('list', None), ('retry', ['<Job ID>'])])
            self.assertEqual(exits[0]['command'], ['baton-v12-stack', 'job', 'list', '--authority-store=-archive.db',
                                                   '--authority-uuid=' + uuid_])
            for selector in ('--authority-store=-archive.db', '--authority-uuid=' + uuid_):
                self.assertIn(selector, exits[1]['command'])
            self.assertIn(shlex.join(exits[1]['command']), err)
            code, listed, err = self.replay(exits[0])
            self.assertEqual(code, 0, err)
            self.assertIn(self.display_of(delivering), listed)
        code, out, err = self.replay(exits[1], self.display_of(delivering))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['delivery_evidence']['reference'], delivering)
        with Authority.open_readonly('-archive.db', expected_authority_uuid=uuid_) as authority:
            self.assertEqual(authority.project_work(work)['outcome'], 'satisfied-elsewhere')

    def test_a_full_id_citation_is_left_unchanged(self):
        from tools import job_command
        words = ['job', 'close', '001', '--evidence', '0123abcd-W2', '--evidence-kind', 'work']
        # A full ID is never resolved: the Authority is not even read.
        self.assertEqual(job_command.cited_job(None, None, words, '--evidence', selector=None), words)
        self.assertEqual(job_command.cited_job(None, None, ['job', 'close', '001', '--evidence', '04J'], '--evidence', selector=None),
                         ['job', 'close', '001', '--evidence', '04J'])  # main-commit kind: not a Job citation

    def test_a_repeated_evidence_flag_resolves_the_value_argparse_keeps(self):
        """Review r1 item 10: the LAST --evidence is the effective one, so it is the one resolved."""
        work, _ = self.host_only_job()
        delivering = self.delivering_job()
        shown = self.display_of(delivering)
        close = ['close', work, '--instance', self.c.places['instance'], '--participant', 'baton.slaw', '--request-id', self.CLOSE_OP,
                 '--outcome', 'satisfied-elsewhere', '--rationale', 'Delivered by the other Job', '--evidence-kind', 'work']
        code, err, _ = self.refusal_of(*close, '--evidence', shown, '--evidence=ZZZ')
        self.assertEqual(code, 2, err)
        self.assertIn('--evidence ZZZ names no Job of this instance', err)
        code, out, err = self.job(*close, '--evidence', 'ZZZ', '--evidence=' + shown)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['job_closure']['delivery_evidence']['reference'], delivering)

    def test_a_later_refusal_is_mains_refusal_for_the_full_id_command(self):
        """A1: once resolved, the command IS the full-ID command, so a later refusal (--proposal) is word for word the same."""
        work, _ = self.host_only_job()
        delivering = self.delivering_job()
        said = []
        for cited in (self.display_of(delivering), delivering):
            code, out, err = self.host_close(work, 'satisfied-elsewhere', '--evidence', cited, '--evidence-kind', 'work', '--proposal', 'p')
            self.assertEqual((code, out), (2, ''), err)
            said.append(err)
        self.assertIn('does not take --proposal', said[0])
        self.assertEqual(said[0], said[1])

    def test_satisfying_on_a_host_job_without_evidence_names_the_one_command(self):
        work, run = self.host_only_job()
        code, out, err = self.host_close(work, 'satisfying')
        self.assertEqual((code, out), (2, ''), err)
        for text in ('only Runs are MANUAL host Runs', "--outcome satisfying --evidence '<commit>'", 'nothing was closed'):
            self.assertIn(text, err)
        for operands, text in ((['--evidence', 'not-a-commit'], 'full lowercase Git commit hash'),
                               (['--evidence', 'd' * 40, '--proposal', 'p'], 'does not take --proposal')):
            code, out, err = self.host_close(work, 'satisfying', *operands)
            self.assertEqual((code, out), (2, ''), err)
            self.assertIn(text, err)
        from baton_v12.job_manager import host_phases
        self.assertEqual(host_phases.report(self.c.job, run)['open_phases'], ['implementation'])
        with Authority.open_readonly(self.c.authority_path, expected_authority_uuid=self.c.config['authority_uuid']) as authority:
            self.assertEqual(authority.project_work(work)['status'], 'open')

    def test_evidence_on_a_job_with_scheduled_runs_still_needs_its_candidate(self):
        c = self.c
        self.failed()
        self.take()
        code, out, err = self.host_close(c.work, 'satisfying', '--evidence', 'd' * 40)
        self.assertEqual((code, out), (2, ''), err)
        for text in ('has scheduled Runs (' + JOB + ')', '--proposal', '--outcome satisfied-elsewhere --evidence'):
            self.assertIn(text, err)
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))
        self.assertEqual(self.work_status()['status'], 'open')

    def test_run_verbs_never_act_on_a_stage_run_behind_an_open_host_run(self):
        import uuid
        from baton_v12.job_manager import cancellation
        c = self.c
        self.failed()
        self.take()
        host = self.manager('open-host-run', '--work', c.work, '--request-id', str(uuid.uuid4()), '--statement', 'Host review',
                            '--phase', 'review')['run']['job_id']
        for verb in (['cancel', '--reason', 'stop'], ['mark-done', '--request-id', str(uuid.uuid4()), '--reason', 'done']):
            code, out, err = self.job(verb[0], c.work, '--instance', c.places['instance'], *verb[1:])
            self.assertEqual((code, out), (2, ''), err)
            for text in ('Run ' + host + " is Job", 'host Run', 'Close the Job in one command',
                         'job close ' + self.display(), "--outcome satisfying --evidence '<commit>'", '--run ' + JOB):
                self.assertIn(text, err)
        self.assertIsNone(cancellation.requests_of(c.job).get(JOB))
        # 057: `job close` ends the host Run (its open phase superseded) and closes the Job; the stage Run
        # FAILED, so it is terminal and gets no closure of its own (07H: no Run is closed implicitly).
        code, out, err = self.job_close()
        self.assertEqual(code, 0, err)
        from baton_v12.job_manager import host_phases
        self.assertEqual(host_phases.report(c.job, host)['phases'][0]['finish']['outcome'], 'superseded')
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))
        self.assertEqual(self.work_status()['status'], 'closed')

    def test_a_job_closure_it_would_refuse_closes_no_run(self):
        c = self.c
        self.failed()
        self.take()
        for outcome, participant, rationale, text in (
                ('bogus', 'baton.slaw', COMMENT, "'bogus' is not a Job closing outcome"),
                ('satisfied-elsewhere', 'baton.slaw', COMMENT, 'job satisfied-elsewhere'),
                ('cancelled', 'baton.slaw', '   ', '--rationale must say why'),
                ('cancelled', 'baton.nobody', COMMENT, 'does not hold the close capability')):
            code, out, err = self.job('close', c.work, '--instance', c.places['instance'], '--participant', participant,
                                      '--request-id', self.CLOSE_OP, '--outcome', outcome, '--rationale', rationale)
            self.assertEqual((code, out), (2, ''), err)
            self.assertIn(text, err)
            self.assertIn('nothing was closed', err)
            self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))
            self.assertEqual(self.work_status()['status'], 'open')

    def test_old_close_job_spelling_names_the_job_not_the_run(self):
        code, out, err = self.job('close', JOB, '--instance', self.c.places['instance'])
        self.assertNotEqual(code, 0)
        self.assertTrue(err.startswith('refused: ') and len(err.splitlines()) == 1, err)
        self.assertIn('is a Run identity', err)
        self.assertIn('belongs to Job ' + self.display(), err)
        from tools import stack_command
        import contextlib
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(stack_command.cli(['manager', 'close-job', '--instance', self.c.places['instance'], '--job', JOB,
                                                '--comment', 'c', '--request-id', 'o']), 2)
        self.assertIn('use `baton-v12-stack job close ' + self.display() + ' --instance', said.getvalue())
        self.assertNotIn('job close ' + JOB, said.getvalue())

    def test_running_and_pending_cleanup_refuse_without_receipt(self):
        c = self.c
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        self.take()
        with self.assertRaisesRegex(ContractRefusal, 'active execution|cleanup'):
            self.close()
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))
        c.engine.stopped = True
        c.worker_of(c.ops, 'implementation').refresh_runtime(dict(episodes.live_of(c.job, JOB + '/implementation'), job_id=JOB, stage_id=JOB + '/implementation', kind='implementation'))
        runtime = attempts.attempt_runtime_of(c.control, attempt)
        self.assertEqual(runtime['execution_runtime'], 'quiescent')
        self.assertNotIn(runtime['cleanup'], ('complete', 'retained'))
        with self.assertRaisesRegex(ContractRefusal, 'cleanup'):
            self.close()
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))

    def test_blank_unauthenticated_and_missing_capability_refuse(self):
        self.take()
        for comment in ('', ' \n\t'):
            with self.assertRaisesRegex(ContractRefusal, 'nonblank'):
                self.close(comment)
        with mock.patch('tools.manual_job.os.geteuid', return_value=-1):
            with self.assertRaises(ContractRefusal):
                self.close()
        c = self.c
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            authority.revoke_capability(self.actor['participant'], 'close', scope=authority.project_work(c.work)['scope'])
        # 08X: the installed owner lacking close is answered with the owner repair as an argv exit.
        from tools import bootstrap, command_errors
        with self.assertRaisesRegex(command_errors.CommandRefusal, 'close authority') as raised:
            self.close()
        self.assertEqual([(one['label'], one['command']) for one in raised.exception.exits],
                         [('Repair', bootstrap.owner_repair_argv(c.places['instance']))])
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))

    def test_start_wins_transaction_race(self):
        c = self.c
        self.take()
        # Start's reservation commits after closure's observation, before its
        # transaction. The real pending intent must make closure fail closed.
        original = c.job.transact
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            def race(operation, kind, signature, perform):
                if kind == owner_closure.KIND:
                    owner_phase_start.request(c.job, authority, JOB, 'implementation', operation_id='start-race', actor=self.actor)
                return original(operation, kind, signature, perform)
            with mock.patch.object(c.job, 'transact', side_effect=race):
                with self.assertRaisesRegex(ContractRefusal, 'Start is pending'):
                    owner_closure.close(c.job, authority, c.control, JOB, operation_id='close', comment=COMMENT, actor=self.actor)
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))

    def test_closed_job_refuses_stale_reservation_and_start_after_restart(self):
        c = self.c
        self.take()  # held: nothing executes and nothing is owed (07H: not live), so the owner may close it
        c.reconnect()
        stale = projection.stage_states(c.job, c.ops)[JOB + '/implementation']['attempt']
        c.ops.close()
        receipt = self.close()
        self.assertEqual(job_control.closed_of(c.job, JOB)['cause'], 'owner-closed')
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(c.job, stale)
        with self.assertRaisesRegex(ContractRefusal, 'owner closed'):
            c.select(operation='after-close')
        c.reconnect()
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        self.assertEqual(len(c.engine.starts), 0)
        self.assertEqual(self.close(), receipt)

    def test_closure_refuses_an_owner_selected_phase_that_is_owed(self):
        """07H: an owner-selected phase is execution still owed, so the Run is live (`run_states`); closing it refuses."""
        c = self.c
        self.take()
        c.select()
        with self.assertRaisesRegex(ContractRefusal, 'active execution'):
            self.close()
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))

    def test_reservation_wins_race_with_closure(self):
        """SIMULATED pre-lock read: `run_states` answered before the owner's selection (not live); a reservation
        then lands before the closure's lock, and the closure refuses rather than closing a Run that changed."""
        from baton_v12.job_manager import admission_drain
        c = self.c
        self.take()
        c.select()
        c.reconnect()
        stage = projection.stage_states(c.job, c.ops)[JOB + '/implementation']['attempt']
        original = c.job.transact
        def race(operation, kind, signature, perform):
            if kind == owner_closure.KIND:
                scheduler.reserve(c.job, stage)
            return original(operation, kind, signature, perform)
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            with mock.patch.object(c.job, 'transact', side_effect=race), \
                    mock.patch.object(admission_drain, 'run_states', return_value={JOB: (False, False, None)}):
                with self.assertRaisesRegex(ContractRefusal, 'changed while it was being closed'):
                    owner_closure.close(c.job, authority, c.control, JOB, operation_id='close', comment=COMMENT, actor=self.actor)
        self.assertIsNone(owner_closure.receipt_in(c.job._connection, JOB))
        self.assertEqual(scheduler.allocation_of(c.job, stage['attempt_id'])['allocation_state'], 'reserved')

    def test_concurrent_exact_cli_replays_share_one_receipt(self):
        import subprocess
        import sys
        self.take()
        code = 'from tools import job_manager; from tests.job_manager import fixtures; import sys; raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))'
        args = [sys.executable, '-B', '-c', code, 'close-job', '--instance', self.c.places['instance'],
                '--job', JOB, '--request-id', 'close', '--comment', COMMENT]
        children = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        for child in children:
            self.addCleanup(lambda child=child: child.poll() is None and child.kill())
        answers = []
        for child in children:
            out, err = child.communicate(timeout=30)
            self.assertEqual(child.returncode, 0, err)
            answers.append(json.loads(out))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(self.close(), answers[0])
        self.assertEqual(self.c.job._connection.execute('SELECT count(*) FROM operations WHERE kind=?', (owner_closure.KIND,)).fetchone()[0], 1)

    # -- 07H round 3, item 7: the field case end to end -----------------------

    def cli(self, *argv):
        """(exit code, stdout, stderr) of one installed command line (`stack_command.cli`)."""
        import contextlib
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(list(argv))
        return code, out.getvalue(), err.getvalue()

    def printed(self, err, verb):
        """The one runnable `baton-v12-stack job <verb>` line a refusal printed, as argv for the dispatcher."""
        [line] = [one for one in err.splitlines() if one.startswith('Run exactly as shown: baton-v12-stack job ' + verb)]
        return shlex.split(line[line.index('baton-v12-stack '):])[1:]

    def test_07h_field_archived_ready_run_completes_finishes_and_frees_its_worker(self):
        """07H round 3 item 7, the field case (12 closed archived Jobs). The Run reaches READY FOR INTEGRATION
        through the real owners (a real accepted review verdict, recorded the way review records it). The Job is
        then closed satisfied-elsewhere and archived as the pre-07H build did: SIMULATED, that build's archive
        never asked `admission_drain.run_states` (this build refuses it, as asserted first). The candidate's
        reference is deleted from Baton's line repository. Then, through `stack_command.cli` on the real stores:
        record-integration refuses naming complete-run -> the printed complete-run -> finish -> `pool check
        --inputs` and the installed `pool remove-worker` of the Run's reviewer -> manager activation.
        SIMULATED for the pool step only: the composed fixture was never installed by the installer, so its
        installer-document validation (`bootstrap.held`) and the installer repeat (`pool_apply._applied`, which
        writes the amended pool into the instance) are stand-ins, and the identity the installer persists is
        written with its own `bootstrap.persist_identity`; the pin check is the real `bootstrap.pool_change_faults`
        over the real stores, which refuses before completion."""
        import os
        import subprocess
        from pathlib import Path
        from uuid import uuid4
        from baton_v12.authority import satisfied_elsewhere
        from baton_v12.job_manager import admission_drain, job_archive
        from baton_v12.worker_manager import review_cycles
        from tools import bootstrap, pool_apply, stage_execution
        c, place = self.c, self.c.places['instance']
        job = ['--instance', place]
        with Authority.open_readonly(c.authority_path) as authority:
            display = authority.work_display_id(c.work)
        verdict = c.completed_review('accepted')
        self.assertEqual(json.loads(self.cli('job', 'decisions', c.work, *job)[1])['owner_action'], 'integration-due')
        self.assertEqual(admission_drain.run_states(c.job, [JOB], admission_drain.observer(c.control)), {JOB: (False, False, None)})
        # The field state, as the pre-07H build left it: closed satisfied-elsewhere, then archived.
        with Authority.open(c.authority_path) as authority:
            authority.session('baton.slaw').close(dict(work_id=c.work, operation_id=str(uuid4()), outcome='satisfied-elsewhere',
                rationale=satisfied_elsewhere.compose('Delivered on main', 'main-commit', 'b' * 40, c.work)))
        code, out, err = self.cli('job', 'archive', c.work, *job)
        self.assertEqual((code, out), (2, ''), err)  # this build: the Run is not terminal
        self.assertIn('job complete-run', err)
        with mock.patch.object(admission_drain, 'run_states', side_effect=lambda store, ids, operations=None: {one: (False, True, 'completed') for one in ids}):
            code, out, err = self.cli('job', 'archive', c.work, *job)  # SIMULATED pre-07H archive
        self.assertEqual(code, 0, err)
        with JobStore.open_readonly(c.job_path, authority_uuid=c.config['authority_uuid'], incarnation='read', clock=lambda: fixtures.NOW) as store:
            self.assertTrue(job_archive.states(store)[c.work]['archived'])
        self.assert_repeat_archive_refuses(display)
        # Item 3: finish on the archived closed Job refuses (no historical shortcut), naming complete-run.
        code, out, err = self.cli('job', 'finish', c.work, *job)
        self.assertEqual((code, out), (2, ''), err)
        self.assertIn('baton-v12-stack job complete-run ' + display + ' --run ' + JOB, err)
        # The candidate's bytes are gone (the field's pruned reference).
        eligible = review_cycles.integration_checkpoint(c.control, verdict['line_id'])
        line = review_cycles.line_git(review_cycles.line_of(c.control, verdict['line_id'])['line_path'])
        subprocess.run(['git', '-C', line, 'update-ref', '-d', eligible['evidence']['reference']], check=True)
        head = subprocess.run(['git', '-C', c.source, 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
        branch = subprocess.run(['git', '-C', c.source, 'symbolic-ref', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
        code, out, err = self.cli('job', 'record-integration', c.work, '--run', JOB, *job, '--candidate', verdict['head_object'],
                                  '--commit', head, '--repository', c.source, '--reference', branch)
        self.assertEqual((code, out), (2, ''), err)
        self.assertIn('the retained candidate reference is unavailable or changed', err)
        complete = self.printed(err, 'complete-run')
        # The pool: before completion the Run's reviewer is pinned (real pin check), after it is not.
        document = dict(json.loads(Path(c.places['deployment']).read_text()), state_root=c.root, owner_participant='baton.slaw')
        instance.publish(c.places['install_inputs'], document)
        bootstrap.persist_identity(bootstrap.layout(c.root), c.config['authority_uuid'])  # what the installer persists
        amended = os.path.join(c.root, 'without-review-worker.json')
        Path(amended).write_text(json.dumps(dict(document, workers=[w for w in document['workers'] if w['worker_id'] != 'review-worker'])))
        def installed(held, changed, stream, runner):  # SIMULATED installer repeat: it writes the amended pool
            instance.publish(held.places['install_inputs'], changed)
            current = json.loads(Path(held.places['deployment']).read_text())
            instance.publish(held.places['deployment'], dict(current, workers=changed['workers'], pool_generation=changed['pool_generation']))
            return 0
        remove = ['pool', 'remove-worker', 'review-worker', *job, '--request-id', str(uuid4())]
        with mock.patch.object(bootstrap, 'held', side_effect=lambda given: given), mock.patch.object(pool_apply, '_applied', side_effect=installed):
            for argv in (['pool', 'check', '--inputs', amended], remove):
                code, out, err = self.cli(*argv)
                self.assertEqual(code, 2, out + err)
                self.assertIn("'review-worker' cannot be removed: it is pinned by " + JOB + '/review', out + err)
            code, out, err = self.cli(*complete)
            self.assertEqual(code, 0, err)
            self.assertEqual(admission_drain.run_states(c.job, [JOB], admission_drain.observer(c.control))[JOB], (False, True, 'completed'))
            code, out, err = self.cli('job', 'finish', c.work, *job, '--json')
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)['result'], 'already finished and archived')
            code, out, err = self.cli('pool', 'check', '--inputs', amended)
            self.assertEqual(code, 0, out + err)
            code, out, err = self.cli(*remove)
            self.assertEqual(code, 0, out + err)
            self.assertIn('removed   review-worker', out + err)
        configuration = json.loads(Path(c.places['deployment']).read_text())
        self.assertEqual(sorted(one['worker_id'] for one in configuration['workers']), ['implementation-worker', 'integration-worker'])
        # The manager's activation over the smaller pool (`scheduler.activate_pool` inside the composition).
        stage_execution.operations_from(configuration, c.job, c.control, engine_run=c.engine, credential_provider=lambda *_: c.secret,
                                        clock=lambda: fixtures.NOW, checkout=c.checkout).close()

    # -- 07H round 4 (a): a repeat archive of an archived Job with a non-terminal Run --------

    def assert_repeat_archive_refuses(self, display):
        """`job archive J` on the already archived Job refuses (never "already archived"), naming the Run and
        printing `job complete-run`; nothing changes. Answers the printed command's argv with <text> filled."""
        from baton_v12.job_manager import owner_closure
        code, out, err = self.cli('job', 'archive', self.c.work, '--instance', self.c.places['instance'])
        self.assertEqual((code, out), (2, ''), err)
        self.assertNotIn('already archived', err)
        self.assertIn('Run ' + JOB, err)
        self.assertIn('nothing was done', err)
        [line] = [one for one in err.splitlines() if one.endswith("--message '<text>'") and 'baton-v12-stack job complete-run' in one]
        argv = shlex.split(line[line.index('baton-v12-stack '):])[1:]
        self.assertEqual(argv[:5], ['job', 'complete-run', display, '--run', JOB])
        self.assertIsNone(owner_closure.receipt_in(self.c.job._connection, JOB))
        return [('Delivered on main at ' + 'b' * 40) if one == '<text>' else one for one in argv]

    def test_07h_repeat_archive_of_an_archived_job_with_a_non_terminal_run_refuses_then_completes(self):
        """07H round 4 (a). The historical state of the field test (a READY FOR INTEGRATION Run through the real
        owners; the Job closed, then archived by the pre-07H build: SIMULATED, its archive never asked
        `run_states`). A repeat `job archive` refuses naming the Run and printing complete-run; the printed
        command (its <text> filled) succeeds; `job archive` then answers already archived."""
        from uuid import uuid4
        from baton_v12.authority import satisfied_elsewhere
        from baton_v12.job_manager import admission_drain, job_archive
        c, job = self.c, ['--instance', self.c.places['instance']]
        with Authority.open_readonly(c.authority_path) as authority:
            display = authority.work_display_id(c.work)
        c.completed_review('accepted')
        with Authority.open(c.authority_path) as authority:
            authority.session('baton.slaw').close(dict(work_id=c.work, operation_id=str(uuid4()), outcome='satisfied-elsewhere',
                rationale=satisfied_elsewhere.compose('Delivered on main', 'main-commit', 'b' * 40, c.work)))
        with mock.patch.object(admission_drain, 'run_states', side_effect=lambda store, ids, operations=None: {one: (False, True, 'completed') for one in ids}):
            code, out, err = self.cli('job', 'archive', c.work, *job)  # SIMULATED pre-07H archive
        self.assertEqual(code, 0, err)
        complete = self.assert_repeat_archive_refuses(display)
        code, out, err = self.cli(*complete)
        self.assertEqual(code, 0, err)
        self.assertEqual(admission_drain.run_states(c.job, [JOB], admission_drain.observer(c.control))[JOB], (False, True, 'completed'))
        code, out, err = self.cli('job', 'archive', c.work, *job, '--json')
        self.assertEqual(code, 0, err)
        self.assertEqual((json.loads(out)['result'], json.loads(out)['archived']), ('already archived', True))
        with JobStore.open_readonly(c.job_path, authority_uuid=c.config['authority_uuid'], incarnation='read', clock=lambda: fixtures.NOW) as store:
            self.assertTrue(job_archive.states(store)[c.work]['archived'])
