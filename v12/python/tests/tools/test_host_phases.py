"""SCH-2h host phases: deterministic real stores and owner CLI; simulated engine and provider."""
import io
import json
import unittest
import unittest.mock
import uuid

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, host_phases, projection, scheduler, submission, sweep
from tests.job_manager import fixtures
from tests.tools import test_owner_phase_start as start_fixture
from tools import job_manager, job_observation, job_tui


OPERATION = str(uuid.UUID(int=0x45, version=4))


class HostPhases(unittest.TestCase):
    def setUp(self):
        self.case = start_fixture.OwnerPhaseStart()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def manager(self, *argv):
        out = io.StringIO()
        self.assertEqual(job_manager.main([*argv[:1], '--instance', self.case.places['instance'], *argv[1:]],
                                          clock=lambda: fixtures.NOW, stream=out), 0)
        return json.loads(out.getvalue())

    def refused(self, pattern, *argv):
        with self.assertRaisesRegex(ContractRefusal, pattern) as caught:
            self.manager(*argv)
        # Owner rule: no dead-end fences; every refusal names its fix command.
        self.assertRegex(str(caught.exception), r'(manager|baton-v12-stack|job|run) [a-z-]+')
        return str(caught.exception)

    def status(self, store=None):
        c = self.case
        store = store or c.job
        c.reconnect()
        return projection.status(store, c.ops, observed_at=fixtures.NOW)

    def job(self, document, job_id):
        return next(job for job in document['jobs'] if job['job_id'] == job_id)

    def view(self, document, job_id):
        return job_observation.job_view(document, self.job(document, job_id))

    def no_allocation(self, job_id='job-a'):
        c = self.case
        c.reconnect()
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        self.assertEqual(len(c.engine.starts), 0)
        for row in submission.stages_of(c.job, job_id) if job_id == 'job-a' else []:
            self.assertEqual(scheduler.allocation_rows(c.job, row['stage_id']), [])

    def take(self):
        return self.manager('take-manual-control', '--job', 'job-a', '--request-id', 'take')

    def test_takeover_run_add_start_note_finish_without_any_allocation(self):
        c = self.case
        refusal = self.refused('take-manual-control', 'start-host-phase', '--job', 'job-a', '--phase', 'implementation',
                               '--statement', 'Fix on the host')
        self.assertIn("job take-manual-control '<job>' --run job-a --instance", refusal)
        self.take()
        self.refused('is not declared.*--statement', 'start-host-phase', '--job', 'job-a', '--phase', 'review')
        added = self.manager('add-host-phase', '--job', 'job-a', '--phase', 'review', '--statement', 'Host review')
        self.assertEqual(self.manager('add-host-phase', '--job', 'job-a', '--phase', 'review', '--statement', 'Host review'), added)
        self.refused('already declared.*another --phase', 'add-host-phase', '--job', 'job-a', '--phase', 'review', '--statement', 'Other')
        self.refused('planned, not open.*start-host-phase', 'note-host-phase', '--job', 'job-a', '--phase', 'review',
                     '--body', 'early', '--request-id', 'n0')
        self.refused('planned, not open.*start-host-phase', 'finish-host-phase', '--job', 'job-a', '--phase', 'review',
                     '--outcome', 'success', '--evidence', 'x', '--note', 'early')
        started = self.manager('start-host-phase', '--job', 'job-a', '--phase', 'implementation', '--statement', 'Fix on the host')
        self.assertEqual(self.manager('start-host-phase', '--job', 'job-a', '--phase', 'implementation', '--statement', 'Fix on the host'), started)
        self.refused('already started.*note-host-phase', 'start-host-phase', '--job', 'job-a', '--phase', 'implementation',
                     '--statement', 'Something else')
        note = self.manager('note-host-phase', '--job', 'job-a', '--phase', 'implementation', '--body', 'Edited manual.py', '--request-id', 'n1')
        self.assertEqual(note['actor']['participant'], start_fixture.native.OWNER)
        self.assertEqual(self.manager('note-host-phase', '--job', 'job-a', '--phase', 'implementation', '--body', 'Edited manual.py', '--request-id', 'n1'), note)
        self.manager('note-host-phase', '--job', 'job-a', '--phase', 'implementation', '--kind', 'finding',
                     '--body', 'start-phase reserves an allocation', '--request-id', 'n2')
        self.refused('new --request-id', 'note-host-phase', '--job', 'job-a', '--phase', 'implementation', '--body', 'changed', '--request-id', 'n1')
        self.no_allocation()
        open_view = self.view(self.status(), 'job-a')
        self.assertEqual(open_view['headline'], 'HOST')
        self.assertNotIn('Owner Start required', json.dumps(open_view['wait_reasons']))
        self.assertTrue(open_view['wait_reasons'][0].startswith('implementation (host)'))
        self.assertIn('start-phase reserves an allocation', open_view['headline_reason'])
        host_rows = [phase for phase in open_view['phases'] if phase['role'] == 'host']
        self.assertEqual([(one['stage_id'], one['state']) for one in host_rows],
                         [('job-a/review', 'planned'), ('job-a/implementation', 'open')])
        self.refused('evidence locator is one nonblank line', 'finish-host-phase', '--job', 'job-a', '--phase', 'implementation',
                     '--outcome', 'success', '--evidence', ' ', '--note', 'done')
        finished = self.manager('finish-host-phase', '--job', 'job-a', '--phase', 'implementation', '--outcome', 'success',
                                '--evidence', 'v12/work/scratch/045.diff', '--evidence', 'sha256:' + 'a' * 64, '--note', 'Diff delivered')
        self.assertEqual(self.manager('finish-host-phase', '--job', 'job-a', '--phase', 'implementation', '--outcome', 'success',
                                      '--evidence', 'v12/work/scratch/045.diff', '--evidence', 'sha256:' + 'a' * 64, '--note', 'Diff delivered'), finished)
        self.refused('already finished success.*start-host-phase', 'finish-host-phase', '--job', 'job-a', '--phase', 'implementation',
                     '--outcome', 'failure', '--evidence', 'x', '--note', 'changed my mind')
        self.refused('finished success.*new phase', 'note-host-phase', '--job', 'job-a', '--phase', 'implementation',
                     '--body', 'late', '--request-id', 'n3')
        self.no_allocation()
        done = self.view(self.status(), 'job-a')
        self.assertEqual(done['headline'], 'HOST')
        self.assertIn('implementation (host) finished success', done['headline_reason'])
        self.assertIn('v12/work/scratch/045.diff', done['headline_reason'])

    def test_open_host_run_directly_for_a_work_and_close_it(self):
        c = self.case
        self.take()  # nothing automatic remains, so any start would be the host Run's
        before = submission.job_rows(c.job)
        opened = self.manager('open-host-run', '--work', c.work, '--request-id', OPERATION, '--statement', 'Host-managed 045',
                              '--phase', 'implementation')
        run = opened['run']['job_id']
        self.assertEqual(run, host_phases.run_id_for(OPERATION))
        self.assertEqual(self.manager('open-host-run', '--work', c.work, '--request-id', OPERATION, '--statement', 'Host-managed 045',
                                      '--phase', 'implementation'), opened)
        self.assertEqual(submission.job_rows(c.job), before)
        self.assertEqual(opened['phase']['phase'], 'implementation')
        self.no_allocation()
        document = self.status()
        status = self.job(document, run)
        self.assertEqual((status['mode'], status['control_mode'], status['stages']), ('MANUAL', 'MANUAL', []))
        self.assertEqual(status['host']['work_id'], c.work)
        seen = job_observation.job_view(document, status)
        self.assertEqual((seen['headline'], seen['wait_reasons']), ('HOST', ['implementation (host)']))
        # 04W: a host Run's progress cell is "host" and its open host phase, never "?/?/?".
        self.assertEqual(seen['progress'], 'host/impl')
        self.renders(document, run, 'implementation (host)', 'Host-managed 045', 'host/impl')
        self.refused('still open.*finish-host-phase', 'close-job', '--job', run, '--comment', 'done')
        self.manager('finish-host-phase', '--job', run, '--phase', 'implementation', '--outcome', 'abandoned',
                     '--evidence', 'commit ' + 'b' * 40, '--note', 'Superseded')
        self.assertEqual(self.view(self.status(), run)['progress'], 'host')
        closed = self.manager('close-job', '--job', run, '--comment', 'Finished on the host')
        self.assertEqual(closed['comment'], 'Finished on the host')
        ended = job_observation.job_view(self.status(), self.job(self.status(), run))
        self.assertEqual((ended['headline'], ended['progress']), ('CLOSED', 'host'))
        self.assertNotIn('?', ended['summary'])
        self.refused('closed.*open-host-run', 'start-host-phase', '--job', run, '--phase', 'review', '--statement', 'x')
        self.refused('no such Run.*open-host-run', 'start-host-phase', '--job', 'nope', '--phase', 'review', '--statement', 'x')

    def test_01L_S6c_host_verbs_on_job_and_run_replay_the_old_wire(self):
        """Owner ruling 2026-12-15: `job open-host-run J` and `run
        add-|start-|note-|finish-host-phase R`. The installed spellings replay
        receipts written through the old wire; a Job ID in the R slot refuses
        naming the Job's current Run (its open host Run); old spellings refuse
        with the runnable line."""
        from contextlib import redirect_stderr, redirect_stdout
        from baton_v12.authority import Authority
        from tools import command_errors, stack_command
        c = self.case
        self.take()
        instance = c.places['instance']
        with Authority.open_readonly(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            display = authority.work_display_id(c.work) or c.work

        def new(*argv):
            out = io.StringIO()
            with redirect_stdout(out), unittest.mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW):
                self.assertEqual(stack_command.main(list(argv)), 0)
            return json.loads(out.getvalue())
        opened = self.manager('open-host-run', '--work', c.work, '--request-id', OPERATION, '--statement', 'Host-managed',
                              '--phase', 'implementation')
        run = opened['run']['job_id']
        self.assertEqual(new('job', 'open-host-run', display, '--instance', instance, '--request-id', OPERATION,
                             '--statement', 'Host-managed', '--phase', 'implementation'), opened)
        planned = new('run', 'add-host-phase', run, '--instance', instance, '--phase', 'review', '--statement', 'Review on host')
        self.assertEqual(self.manager('add-host-phase', '--job', run, '--phase', 'review', '--statement', 'Review on host'), planned)
        noted = new('run', 'note-host-phase', run, '--instance', instance, '--phase', 'implementation', '--body', 'Edited',
                    '--request-id', 'note-1')
        self.assertEqual(self.manager('note-host-phase', '--job', run, '--phase', 'implementation', '--body', 'Edited',
                                      '--request-id', 'note-1'), noted)
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(stack_command.cli(['run', 'finish-host-phase', display, '--instance', instance, '--phase',
                                                'implementation', '--outcome', 'success', '--evidence', 'e', '--note', 'n']), 2)
        self.assertIn(display + ' is a Job ID, and this action takes a Run identity; its current Run is ' + run, err.getvalue())
        finished = new('run', 'finish-host-phase', run, '--instance', instance, '--phase', 'implementation', '--outcome', 'success',
                       '--evidence', 'commit ' + 'c' * 40, '--note', 'Done')
        self.assertEqual(self.manager('finish-host-phase', '--job', run, '--phase', 'implementation', '--outcome', 'success',
                                      '--evidence', 'commit ' + 'c' * 40, '--note', 'Done'), finished)
        started = new('run', 'start-host-phase', run, '--instance', instance, '--phase', 'review')
        self.assertEqual(started, self.manager('start-host-phase', '--job', run, '--phase', 'review'))
        with self.assertRaisesRegex(command_errors.CommandRefusal, 'is now `run start-host-phase R`; use `baton-v12-stack '
                                    'run start-host-phase ' + run + ' --instance='):
            stack_command.main(['manager', 'start-host-phase', '--instance', instance, '--job', run, '--phase', 'review'])
        with self.assertRaisesRegex(command_errors.CommandRefusal, 'is now `job open-host-run J`; use `baton-v12-stack '
                                    'job open-host-run ' + c.work + ' --instance='):
            stack_command.main(['manager', 'open-host-run', '--instance', instance, '--work', c.work, '--request-id', OPERATION,
                                '--statement', 'Host-managed'])

    def test_declared_host_run_without_phase_and_thread_link(self):
        c = self.case
        refusal = self.refused('no thread host.*job thread open', 'open-host-run', '--work', c.work, '--request-id', OPERATION,
                               '--statement', 'Host work', '--thread', 'host')
        self.assertIn('baton-v12-stack job thread open ' + c.work, refusal)
        from tools import work_annotations
        self.assertEqual(work_annotations.main(['open-thread', '--instance', c.places['instance'], '--work', c.work,
                                                '--thread', 'host', '--request-id', str(uuid.uuid4())], stream=io.StringIO()), 0)
        self.assertEqual(work_annotations.main(['post', '--instance', c.places['instance'], '--work', c.work, '--thread', 'host',
                                                '--body', 'Owner: work this on the host', '--request-id', str(uuid.uuid4())], stream=io.StringIO()), 0)
        opened = self.manager('open-host-run', '--work', c.work, '--request-id', OPERATION, '--statement', 'Host work', '--thread', 'host')
        self.assertEqual(opened['threads'][0]['thread'], 'host')
        self.assertGreaterEqual(opened['threads'][0]['through'], 1)
        document = self.status()
        seen = job_observation.job_view(document, self.job(document, opened['job_id']))
        self.assertEqual((seen['headline'], seen['wait_reasons']), ('HOST', ['host-managed; no phase started']))

    def test_labels_and_decision_counts(self):
        c = self.case
        self.take()
        document = self.status()
        decided = self.view(document, 'job-a')
        # A real owner choice on a MANUAL Run is still DECISION.
        self.assertEqual(decided['headline'], 'DECISION')
        self.assertIn('Owner Start required', decided['headline_reason'])
        self.assertEqual(self.decision_count(document), 1)
        self.manager('start-host-phase', '--job', 'job-a', '--phase', 'implementation', '--statement', 'Host implementation')
        self.manager('note-host-phase', '--job', 'job-a', '--phase', 'implementation', '--body', 'Halfway', '--request-id', 'n1')
        document = self.status()
        hosted = self.view(document, 'job-a')
        self.assertEqual(hosted['headline'], 'HOST')
        self.assertEqual(job_observation.decision_actions(self.job(document, 'job-a'), hosted['phases']), [])
        self.assertEqual(self.decision_count(document), 0)
        row = job_observation.shared_job_view(document, dict(acting_run=dict(reference='jobs', job_id='job-a'), acting_run_id='job-a',
                                                             job_id='job-a', job_word='ACTIVE', observation_state='available'))
        self.assertEqual(row['run_word'], 'HOST')
        # 05N (owner 2026-12-16): the row drops only the open phase's name,
        # which its host/impl column says; the latest note stays.
        self.assertEqual(job_observation.index_reason(hosted), 'Halfway')
        line = self.list_line(document)
        # 0AF (owner 2026-12-24): the row ends at its status word; the note is the indented sub-row under it.
        self.assertIn('host/impl  M HOST\n      Halfway', line)
        self.assertNotIn('implementation (host)', line)
        self.assertNotIn('DECISION', line)
        self.renders(document, 'job-a', 'implementation (host)', 'Halfway')

    def renders(self, document, job_id, *words):
        from tools import job_viewer
        snapshot = job_viewer.Snapshot(document, received_at=0.0)
        shown = '\n'.join(job_viewer.render_list(snapshot, now=0.0, width=200)
                          + job_viewer.render_detail(snapshot, job_id, now=0.0))
        state = job_tui.State(screen=job_tui.DETAIL, job_id=job_id)
        frame = job_tui.frame(state, snapshot, 0.0, None, 60, 200)
        painted = '\n'.join(frame.lines)
        for word in words:
            self.assertIn(word, shown)
            self.assertIn(word, painted)
        self.assertIn('HOST', painted)

    def test_failures_decisions_and_cancellation_keep_priority_over_host(self):
        import copy
        self.take()
        self.manager('start-host-phase', '--job', 'job-a', '--phase', 'implementation', '--statement', 'Host implementation')
        hosted = self.status()
        self.assertEqual(self.view(hosted, 'job-a')['headline'], 'HOST')

        def variant(change):
            with_host = copy.deepcopy(hosted)
            change(self.job(with_host, 'job-a'))
            without = copy.deepcopy(with_host)
            del self.job(without, 'job-a')['host']
            return with_host, without

        def failed(phase):
            def change(job):
                stage = next(one for one in job['stages'] if one['kind'] == phase)
                stage['state'] = 'exceptional'
            return change

        def question(job):
            job['owner_questions'] = [dict(state='open', kind='escalation', destination='baton.slaw', phase='job-a/implementation',
                                           question='Which base should the fix use?')]

        def cancelling(job):
            job['cancellation'] = dict(trigger='operator', shutdown='pending')
        for name, change, expected in (('failed implementation', failed('implementation'), 'FAILED'),
                                       ('failed review', failed('review'), 'FAILED'),
                                       ('owner question', question, 'DECISION'),
                                       ('cancellation', cancelling, 'CANCELLATION REQUESTED')):
            with self.subTest(name):
                with_host, without = variant(change)
                seen = self.view(with_host, 'job-a')
                self.assertEqual(seen['headline'], expected)
                if name != 'cancellation':
                    # Only "Owner Start required" is removed; without it the
                    # pending cancellation request is the honest headline.
                    self.assertEqual(seen['headline'], self.view(without, 'job-a')['headline'])
                    self.assertEqual(self.decision_count(with_host), self.decision_count(without))
                row = job_observation.shared_job_view(with_host, dict(acting_run=dict(reference='jobs', job_id='job-a'),
                                                                     acting_run_id='job-a', job_id='job-a', job_word='ACTIVE', observation_state='available'))
                self.assertNotEqual(row.get('run_word'), 'HOST')
        with_host, _ = variant(question)
        self.assertEqual(self.decision_count(with_host), 1)
        actions = job_observation.decision_actions(self.job(with_host, 'job-a'), self.view(with_host, 'job-a')['phases'])
        self.assertEqual([one['reason'] for one in actions], ['Which base should the fix use?'])

    def test_running_attempt_reads_in_progress_not_host(self):
        c = self.case
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        self.assertEqual([one['attempt_id'] for one in self.take()['in_flight']], [attempt])
        c.ops.close()
        self.manager('start-host-phase', '--job', 'job-a', '--phase', 'review', '--statement', 'Review on the host meanwhile')
        admitted = self.status()
        # The real in-flight attempt the takeover let finish is still admitted.
        self.assertEqual(self.view(admitted, 'job-a')['headline'], 'ADMITTED')
        # Its agent observed running (simulated runtime observation) reads IN PROGRESS.
        import copy
        running = copy.deepcopy(admitted)
        stage = next(one for one in self.job(running, 'job-a')['stages'] if one['kind'] == 'implementation')
        stage['state'] = 'running'
        stage['runtime'] = dict(stage.get('runtime') or {}, execution_runtime='running')
        for document, expected in ((admitted, 'ADMITTED'), (running, 'IN PROGRESS')):
            self.assertEqual(self.view(document, 'job-a')['headline'], expected)
            row = job_observation.shared_job_view(document, dict(acting_run=dict(reference='jobs', job_id='job-a'),
                                                                 acting_run_id='job-a', job_id='job-a', job_word='ACTIVE', observation_state='available'))
            self.assertNotEqual(row['run_word'], 'HOST')
            self.assertEqual(row['run_word'], expected)  # 07F: the one Run word, as every surface says it
            self.assertEqual(self.decision_count(document), 0)

    def test_manual_container_close_refused_while_host_phase_open(self):
        c = self.case
        fixtures.admitted_manual(c.job, 'study', dict(scope=['docs'], wall_seconds=100))
        self.manager('start-host-phase', '--job', 'study', '--phase', 'research', '--statement', 'Read the docs on the host')
        self.refused('host phase research of Run study is still open.*run finish-host-phase study', 'close-job', '--job', 'study')
        self.assertIsNone(c.job._connection.execute("SELECT closed_at FROM manual_jobs WHERE job_id='study'").fetchone()[0])
        self.manager('finish-host-phase', '--job', 'study', '--phase', 'research', '--outcome', 'success',
                     '--evidence', 'docs/notes.md', '--note', 'Read')
        self.assertEqual(self.manager('close-job', '--job', 'study')['action'], 'close-job')
        self.assertIsNotNone(c.job._connection.execute("SELECT closed_at FROM manual_jobs WHERE job_id='study'").fetchone()[0])

    def test_project_bound_work_host_run_shows_work_identity_project_and_host(self):
        """04H: a host Run joins its Work's project binding, display id and name at read time."""
        from baton_v12.authority import Authority
        from baton_v12.job_manager import project_views
        from tools import instance, project_catalog
        c = self.case
        selector = instance.read(c.places['instance'])
        owner = project_catalog._authenticate(selector, c.places['instance'])
        self.assertTrue(owner.sources, 'the fixture deployment names a nominated source')
        team, project = str(uuid.uuid4()), str(uuid.uuid4())
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            authority.register_team(owner, team, 'Baton', operation_id=str(uuid.uuid4()))
            authority.register_project(owner, project, 'Baton-v12', team, owner.sources[0], operation_id=str(uuid.uuid4()))
            capture = authority.capture_work(owner, project_uuid=project, source=owner.sources[0], display_name='Complete v12 setup first',
                                             objective='Setup works before the first manager start.', operation_id=str(uuid.uuid4()))
            work, display = capture['work_id'], authority.work_display_id(capture['work_id'])
        self.assertTrue(display)
        opened = self.manager('open-host-run', '--work', display, '--request-id', OPERATION,
                              '--statement', 'Fresh install: register-team works on a fresh bootstrap', '--phase', 'implementation')
        run = opened['run']['job_id']
        self.manager('note-host-phase', '--job', run, '--phase', 'implementation', '--body', 'Repro captured', '--request-id', 'n1')
        raw = self.status()
        # The Job store alone never claims the host Run is unassigned.
        self.assertEqual(self.job(raw, run)['project_binding']['state'], 'unavailable')
        document = project_views.catalog(raw, c.authority_path, c.config['authority_uuid'], jobs=c.job)
        status = self.job(document, run)
        self.assertEqual((status['project_binding']['state'], status['project_binding']['project_name'], status['display_name']),
                         ('bound', 'Baton-v12', 'Complete v12 setup first'))
        self.assertEqual(project_views.select(document, project)['jobs'][0]['job_id'], run)
        lines = self.list_line(document).splitlines()
        at = next(index for index, one in enumerate(lines) if 'HOST' in one)
        line = lines[at]
        self.assertTrue(line.startswith('  ' + display + ' '), line)
        self.assertIn('Complete v12 setup first', line)
        # 09H: 098 (owner 2026-12-22) drops the row's `project | team` cell; the page header names them.
        self.assertNotIn(' | ', line)
        # 05N: the phase name goes, the note stays -- 0AF: on the row's sub-row, never inline.
        self.assertTrue(line.endswith('host/impl  M HOST'), line)
        self.assertEqual(lines[at + 1], ' ' * 6 + 'Repro captured')
        self.assertNotIn('implementation (host)', line)
        self.assertNotIn('AWAITING ASSIGNMENT', line)
        self.assertNotIn(run[:3] + ' ', line[:6])
        view = job_tui.view_of(type('S', (), {'document': document})())
        self.assertEqual(job_tui.search_hits(view, display), [run])
        self.assertEqual(job_tui.search_hits(view, work), [run])
        from tools import job_viewer
        snapshot = job_viewer.Snapshot(document, received_at=0.0)
        listed = '\n'.join(job_viewer.render_list(snapshot, now=0.0, width=200))
        detail = '\n'.join(job_viewer.render_detail(snapshot, run, now=0.0))
        for shown in (listed, detail):
            self.assertIn('JOB ' + display + ' Complete v12 setup first | Baton-v12', shown)
            self.assertIn('HOST', shown)
            self.assertNotIn('AWAITING ASSIGNMENT', shown)

    def objective_shown(self, document, run, objective, *, archive='visible'):
        """The Run detail (viewer and TUI) leads with its Job and the full objective."""
        from tools import job_viewer
        snapshot = job_viewer.Snapshot(document, received_at=0.0)
        detail = job_viewer.render_detail(snapshot, run, now=0.0)
        at = next(index for index, line in enumerate(detail) if line.startswith('JOB '))
        # The JOB header and its headline reason, then the Job identity before every Run fact.
        identity = next(index for index, line in enumerate(detail) if line.startswith('  Job '))
        self.assertLessEqual(identity, at + 2, detail[at:at + 4])
        self.assertLess(identity, next(index for index, line in enumerate(detail) if line.startswith('  Run UUID')))
        flat = lambda text: ' '.join(text.split())
        self.assertIn(flat('Objective (revision 1): ' + objective), flat('\n'.join(detail)))
        frame = job_tui.frame(job_tui.State(screen=job_tui.DETAIL, job_id=run, archive=archive), snapshot, 0.0, None, 80, 60)
        painted = ' '.join(line.strip() for line in frame.lines)
        self.assertIn(' '.join(('Objective (revision 1): ' + objective).split()), ' '.join(painted.split()))
        return detail

    def test_run_detail_leads_with_job_objective(self):
        """04H: ordinary, host, closed and archived Runs show their Job's objective; missing Work is said."""
        import copy
        from baton_v12.authority import Authority
        from baton_v12.job_manager import project_views
        from tools import instance, job_viewer, project_catalog
        c = self.case
        selector = instance.read(c.places['instance'])
        owner = project_catalog._authenticate(selector, c.places['instance'])
        team, project = str(uuid.uuid4()), str(uuid.uuid4())
        objective = ('Setup must be possible without running the manager. ' * 6).strip()
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            authority.register_team(owner, team, 'Baton', operation_id=str(uuid.uuid4()))
            authority.register_project(owner, project, 'Baton-v12', team, owner.sources[0], operation_id=str(uuid.uuid4()))
            capture = authority.capture_work(owner, project_uuid=project, source=owner.sources[0], display_name='Setup first',
                                             objective=objective, operation_id=str(uuid.uuid4()))
            ordinary_objective = authority.work_snapshot()
        ordinary_objective = next(one for one in ordinary_objective['works'] if one['work_id'] == c.work).get('objective')
        run = self.manager('open-host-run', '--work', capture['work_id'], '--request-id', OPERATION, '--statement', 'Host fix',
                           '--phase', 'implementation')['run']['job_id']
        document = project_views.catalog(self.status(), c.authority_path, c.config['authority_uuid'], jobs=c.job)
        # Host Run.
        self.objective_shown(document, run, objective)
        # Ordinary Run of the fixture's Job, when that Work records an objective.
        detail = job_viewer.render_detail(job_viewer.Snapshot(document, received_at=0.0), 'job-a', now=0.0)
        self.assertTrue(any(line.startswith('  Job ') for line in detail))
        # The fixture's ordinary Job was created without a capture, so it says so ...
        self.assertIsNone(ordinary_objective)
        self.assertIn('  Objective unavailable (not recorded on this Job)', detail)
        # ... and with a recorded objective (joined by the Run's stage Work id) it leads the detail.
        recorded = copy.deepcopy(document)
        work = next(one for one in recorded['works'] if one['work_id'] == c.work)
        work.update(objective='Deliver the ordinary implementation and its independent review.', objective_revision=1)
        self.objective_shown(recorded, 'job-a', work['objective'])
        # Archived (and closed) Run: the archive view still leads with the objective.
        archived = copy.deepcopy(document)
        self.job(archived, run).update(archived=True, lifecycle='closed')
        # Archiving needs a terminal outcome, so its Job is closed too (07D: an OPEN Job whose host Runs
        # all ended is listed by its own PARKED row instead; test_terminal_job_archive.HostRunEnd).
        next(one for one in archived['works'] if one['work_id'] == capture['work_id']).update(status='closed', archived=True)
        self.objective_shown(archived, run, objective, archive='all')
        # A Work absent from the snapshot is said, never silently omitted.
        absent = dict(copy.deepcopy(document), works=[])
        lines = job_viewer.render_detail(job_viewer.Snapshot(absent, received_at=0.0), run, now=0.0)
        self.assertIn('  Objective unavailable (Job not in this snapshot)', lines)
        # Closed for real: finish, close, read again.
        self.manager('finish-host-phase', '--job', run, '--phase', 'implementation', '--outcome', 'success',
                     '--evidence', 'x.diff', '--note', 'done')
        self.manager('close-job', '--job', run, '--comment', 'Fixed on host')
        closed = project_views.catalog(self.status(), c.authority_path, c.config['authority_uuid'], jobs=c.job)
        self.assertEqual(self.view(closed, run)['headline'], 'CLOSED')
        # 07D (owner 2026-12-18): its Job is still open, so the TUI lists the Job by its own (PARKED)
        # row, not the ended host Run; the Run's viewer detail still leads with the objective, and a
        # TUI selection on the Run follows its Job's row.
        detail = job_viewer.render_detail(job_viewer.Snapshot(closed, received_at=0.0), run, now=0.0)
        self.assertIn(' '.join(('Objective (revision 1): ' + objective).split()), ' '.join(' '.join(detail).split()))
        view = job_tui.view_of(job_viewer.Snapshot(closed, received_at=0.0, connected=True))
        key = (c.config['authority_uuid'], capture['work_id'])
        self.assertNotIn(run, view.ids())
        self.assertIn(key, view.ids())
        self.assertEqual(job_tui.settle(job_tui.State(job_id=run), view).job_id, key)

    def test_objective_is_terminal_safe_with_paragraphs_and_archived_host_run_keeps_identity(self):
        """04H R1: paragraphs survive and control characters are visible escapes, in TUI and viewer;
        an archived Work's host Run keeps its Work's binding and objective in the archive view."""
        import copy
        from baton_v12.authority import Authority
        from baton_v12.job_manager import job_archive, project_views
        from tools import instance, job_viewer, project_catalog
        c = self.case
        selector = instance.read(c.places['instance'])
        owner = project_catalog._authenticate(selector, c.places['instance'])
        team, project = str(uuid.uuid4()), str(uuid.uuid4())
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            authority.register_team(owner, team, 'Baton', operation_id=str(uuid.uuid4()))
            authority.register_project(owner, project, 'Baton-v12', team, owner.sources[0], operation_id=str(uuid.uuid4()))
            capture = authority.capture_work(owner, project_uuid=project, source=owner.sources[0], display_name='Escapes',
                                             objective='a\n\nb\x1b[2J', operation_id=str(uuid.uuid4()))
        run = self.manager('open-host-run', '--work', capture['work_id'], '--request-id', OPERATION, '--statement', 'Host fix',
                           '--phase', 'implementation')['run']['job_id']
        document = project_views.catalog(self.status(), c.authority_path, c.config['authority_uuid'], jobs=c.job)
        snapshot = job_viewer.Snapshot(document, received_at=0.0)
        viewer = job_viewer.render_detail(snapshot, run, now=0.0)
        painted = list(job_tui.frame(job_tui.State(screen=job_tui.DETAIL, job_id=run), snapshot, 0.0, None, 60, 100).lines)
        for lines in (viewer, painted):
            at = next(index for index, line in enumerate(lines) if 'Objective (revision 1): a' in line)
            self.assertEqual([line.strip() for line in lines[at + 1:at + 3]], ['', 'b\\x1b[2J'])
            self.assertTrue(lines[at].rstrip().endswith('Objective (revision 1): a'))
            self.assertFalse(any('\x1b' in line for line in lines))
        # An archived Work's host Run leaves the live view with its Work and keeps both in the archive view.
        archived = copy.deepcopy(document)
        self.job(archived, run)['archived'] = True
        next(one for one in archived['works'] if one['work_id'] == capture['work_id'])['archived'] = True
        live, kept = job_archive.split(archived)
        self.assertNotIn(run, [one['job_id'] for one in live['jobs']])
        self.assertEqual(([one['job_id'] for one in kept['jobs']], [one['work_id'] for one in kept['works']]), ([run], [capture['work_id']]))
        merged = job_archive.merge(live, kept)
        status = self.job(merged, run)
        self.assertEqual((status['project_binding']['state'], status['project_binding']['project_name']), ('bound', 'Baton-v12'))
        detail = job_viewer.render_detail(job_viewer.Snapshot(merged, received_at=0.0), run, now=0.0)
        self.assertIn('  Objective (revision 1): a', detail)
        self.assertIn('ARCHIVED', detail[[index for index, line in enumerate(detail) if line.startswith('JOB ')][0]])

    def decision_count(self, document):
        view = job_tui.view_of(type('S', (), {'document': document})())
        return sum(1 for one in view.jobs if one[1]['headline'] == job_tui.DECISION_NEEDED)

    def list_line(self, document):
        view = job_tui.view_of(type('S', (), {'document': document})())
        blocks, _, _ = job_tui._list_blocks(job_tui.State(), view, 200)
        return '\n'.join(line for block in blocks for line in block)

    def test_replay_and_restart(self):
        c = self.case
        self.take()
        self.manager('start-host-phase', '--job', 'job-a', '--phase', 'review', '--statement', 'Host review')
        self.manager('note-host-phase', '--job', 'job-a', '--phase', 'review', '--kind', 'finding', '--body', 'F1', '--request-id', 'f1')
        opened = self.manager('open-host-run', '--work', c.work, '--request-id', OPERATION, '--statement', 'Run', '--phase', 'research')
        before = self.status()
        c.ops.close()
        c.job.close()
        with JobStore.open(c.job_path, authority_uuid=c.config['authority_uuid'], incarnation='restart', clock=lambda: fixtures.NOW) as reopened:
            after = projection.status(reopened, self.reopened_ops(reopened), observed_at=fixtures.NOW)
            for job_id in ('job-a', opened['run']['job_id']):
                self.assertEqual(self.job(after, job_id)['host'], self.job(before, job_id)['host'])
                self.assertEqual(job_observation.job_view(after, self.job(after, job_id))['headline'], 'HOST')
            self.assertEqual(host_phases.report(reopened, 'job-a')['latest_note']['body'], 'F1')

    def reopened_ops(self, store):
        from tools import stage_execution
        c = self.case
        ops = stage_execution.operations_from(c.composed_document(line_declared_base=c.base), store, c.control,
            engine_run=c.engine, credential_provider=lambda *_: c.secret, clock=lambda: fixtures.NOW, checkout=c.checkout)
        self.addCleanup(ops.close)
        return ops



class HostPhaseDone(start_fixture.design_fixture.DedicatedDesignCase):
    """Owner DONE (successful_done.mark) refuses while a host phase is open."""
    failed_review = start_fixture.PrelaunchDone.failed_review
    mark_done = start_fixture.PrelaunchDone.mark_done

    def manager(self, *argv):
        out = io.StringIO()
        self.assertEqual(job_manager.main([argv[0], '--instance', self.places['instance'], '--job', self.job_id, *argv[1:]],
                                          clock=lambda: fixtures.NOW, stream=out), 0)
        return json.loads(out.getvalue())

    def test_mark_done_refused_while_host_phase_open(self):
        from baton_v12.job_manager import successful_done
        held, _ = self.failed_review(ordinary=True)
        self.manager('take-manual-control', '--request-id', 'take')
        self.manager('start-host-phase', '--phase', 'review', '--statement', 'Independent review on the host')
        request = str(uuid.uuid4())
        with self.assertRaisesRegex(ContractRefusal, 'host phase review of Run ' + self.job_id + ' is still open.*run finish-host-phase ' + self.job_id):
            self.mark_done(request)
        self.assertIsNone(successful_done.receipt_of(held.job, self.job_id))
        self.manager('finish-host-phase', '--phase', 'review', '--outcome', 'success', '--evidence', 'review-2026-12-14.md',
                     '--note', 'Accepted on the host')
        self.mark_done(request)
        self.assertEqual(successful_done.receipt_of(held.job, self.job_id)['kind'], 'owner-marked')


if __name__ == '__main__':
    unittest.main()
