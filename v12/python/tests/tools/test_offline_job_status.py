"""Offline installed-instance acceptance; engine and provider are deterministic.

The installer/runtime stand-in and worker seams are the existing connected
creation and composed lifecycle fixtures. No live engine or provider is used.
"""
import hashlib
import io
import json
import os
import select
import pty
import struct
import termios
import time
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from baton_v12.job_manager import JobStore, project_views, status
from baton_v12.worker_manager import ControlStore
from tests.tools import test_connected_creation, test_stage_execution
from tools import instance, job_manager, job_observation, stack, stage_execution


def job_facts(job):
    return dict(job_id=job['job_id'], lifecycle=job.get('lifecycle'),
                stages=[dict(stage_id=stage['stage_id'], work_id=stage['work_id'], state=stage['state'],
                             result=stage.get('result'), artifacts=stage.get('artifacts'),
                             activity=(stage.get('runtime') or {}).get('activity')) for stage in job['stages']])


def guarded_client(module, operands, *, reading):
    """Fresh-process instrumentation: any execution or writable read fails closed."""
    import sqlite3
    from tools import single_worker

    def forbidden(*args, **kw):
        raise AssertionError('an offline client attempted execution or a process record')

    stack._spawn = stack.write_record = job_manager._serve = forbidden
    stage_execution.factory = stage_execution.operations_from = forbidden
    single_worker.operations_from = forbidden
    connections = []
    connect = sqlite3.connect

    def connecting(database, *args, **kw):
        if reading and database != ':memory:':
            assert kw.get('uri') is True and 'mode=ro' in str(database), database
            connections.append(str(database))
        return connect(database, *args, **kw)

    sqlite3.connect = connecting

    def audit(event, args):
        if event in ('subprocess.Popen', 'os.system', 'os.fork', 'os.posix_spawn', 'socket.connect'):
            forbidden()
        if reading and event in ('os.mkdir', 'os.remove', 'os.rename', 'os.rmdir', 'os.truncate'):
            forbidden()
        if reading and event == 'open' and isinstance(args[0], (str, bytes)) and args[0] != '/dev/tty':
            flags = args[2] if isinstance(args[2], int) else 0
            assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND), args

    sys.addaudithook(audit)
    import importlib
    try:
        raise SystemExit(importlib.import_module(module).main(operands))
    except SystemExit as ended:
        if ended.code not in (0, None):
            raise
    if reading:
        assert len(connections) >= 2, connections



class OfflineJobStatus(test_connected_creation.ConnectedCreationCase,
                       test_stage_execution.ComposedOneJobCase):
    def setUp(self):
        # The serving fixture runs in its own process, which exits before reads.
        pass

    now = test_stage_execution.OwnerPacedResearchTurns.now
    ticks = test_stage_execution.OwnerPacedResearchTurns.ticks
    projection = test_stage_execution.OwnerPacedResearchTurns.projection
    enter_worker = test_stage_execution.OwnerPacedResearchTurns.enter_worker
    finish_worker = test_stage_execution.OwnerPacedResearchTurns.finish_worker

    def completed_instance(self):
        from baton_v12 import provider_policy
        from baton_v12.authority import Authority
        from baton_v12.contracts import digest, job_input_identity
        from baton_v12.job_manager import manual, research
        from tests.manager import provider_fixtures
        from tools import single_worker

        self.seconds, self.providers = 0, {}
        selected, identities = provider_fixtures.identities()
        profile = dict(identities['runtime_profile'], image_digest=self.config['image_digest'], network=self.config['network'])
        adapter = provider_policy.adapter(selected, network=self.config['network'], research=True)
        manifest = dict(self.manifest, outputs=research.outputs(), runtime_profile_digest=digest(profile),
                        tool_policy_digest=digest(provider_policy.POLICY))
        manifest.pop('manifest_digest')
        manifest['manifest_digest'] = digest(manifest)
        worker = self.stage_worker('research-0', 'research', 'baton.research-0', input_manifest=manifest,
                                  launch_home=os.path.join(self.root, 'research-launch'),
                                  credential_home=os.path.join(self.root, 'research-credentials'))
        worker['deployment'].update(schema=single_worker.PROVIDER_CONFIG_SCHEMA, provider_context=None, verifier_layout=None,
            profile_name=profile['name'], profile_digest=digest(profile), adapter_name='report-only-claude', adapter_digest=digest(adapter),
            credential_slots=['claude'], credential_profile={'claude': {'provider': 'fixture', 'reference': 'test-key'}},
            provider_home_root=os.path.join(self.root, 'job-work'),
            provider_contract={'selection': selected, 'runtime_profile': profile, 'adapter': adapter})
        self.installed(workers=self.workers()[:2] + [worker], jobs=[], owner_participant='baton.slaw',
                       line_declared_base=self.base, canonical_target_id=self.base)
        with Authority.open(self.owned['authority_store'], expected_authority_uuid=self.owned['authority_uuid']) as authority:
            authority.create_work(self.work, 'research', contract='v12-assignment-1', operation_id='offline-research-work')
        self.engine = test_stage_execution._ConcurrentEngine()
        self.job = JobStore.open(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'], incarnation='fixture', clock=self.now)
        self.control = ControlStore.open(self.owned['control_store'], incarnation='fixture', clock=self.now)
        self.addCleanup(self.job.close)
        self.addCleanup(self.control.close)
        self.composed = stage_execution.operations_from(self.configuration(), self.job, self.control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret, clock=self.now, checkout=self.checkout)
        self.addCleanup(self.composed.close)
        admitted_manual(self.job, 'study', {'scope': ['worker-task.txt'], 'wall_seconds': 100})
        installed = self.composed.deployment.given['workers'][-1]['deployment']
        descriptor = dict(kind='research', statement='Summarize routing', scope=['worker-task.txt'], source_commit=self.base,
                          depends_on=[], work_id=self.work, policy_digest=installed['policy_digest'],
                          profile_name=installed['profile_name'], profile_digest=installed['profile_digest'])
        descriptor['input_digest'] = job_input_identity(research.delivery(installed, descriptor)['input_manifest'])
        manual.add_phase(self.job, 'study', 'routing', descriptor)
        manual.start_phase(self.job, 'study', 'routing')
        self.ticks()
        self.enter_worker('routing')
        attempt = self.finish_worker('routing')
        from baton_v12.worker_manager import observe_activity
        observe_activity(self.control, attempt_id=attempt, bytes_observed=73)
        self.seconds = 7
        self.ticks()
        self.assertEqual(self.projection()['stages'][0]['state'], 'completed')
        manual.close_job(self.job, 'study')
        completed = status(self.job, self.composed, observed_at=self.now())
        self.assertEqual(completed['jobs'][0]['lifecycle'], 'closed')
        self.composed.close()
        self.control.close()
        self.job.close()
        return completed

    def client_argv(self, module, operands, *, reading=True):
        code = ('from tests.tools.test_offline_job_status import guarded_client; '
                + 'guarded_client(' + repr(module) + ', ' + repr(list(operands)) + ', reading=' + repr(reading) + ')')
        return [sys.executable, '-B', '-c', code]

    def client(self, *args):
        operands = ['--instance', str(Path(self.state, 'instance.json')), *args]
        done = subprocess.run(self.client_argv('tools.stack', operands), capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def terminal(self, locator):
        import fcntl
        from tests.tools import test_job_tui
        master, slave = pty.openpty()
        child = None
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 35, 400, 0, 0))
            operands = ['--instance', str(Path(self.state, 'instance.json')), 'tui']
            child = subprocess.Popen(self.client_argv('tools.stack', operands), stdin=slave, stdout=slave, stderr=slave,
                                     env=dict(os.environ, TERM=test_job_tui._terminal()), start_new_session=True)
            drawn = b''

            def until(needle):
                nonlocal drawn
                deadline = time.monotonic() + 15
                while needle.encode() not in drawn and time.monotonic() < deadline:
                    if select.select([master], [], [], 0.1)[0]:
                        drawn += os.read(master, 65536)
                    if child.poll() is not None:
                        break
                self.assertIn(needle.encode(), drawn, drawn.decode(errors='replace'))

            until('study')
            until('offline-queued')
            until('CLOSED')
            until('QUEUED')
            # 094: the retained findings locator and the phase's lifecycle are diagnostics: `d` shows them as before.
            # 09R: in the selected phase's pane, below the Phases list; `/` finds the locator there.
            os.write(master, b'G\nd/Phase COMPLETED\n')
            until('Phase COMPLETED')
            os.write(master, b'/Retained findings\n')
            until('Retained findings: ' + locator)
            os.write(master, b'q')
            deadline = time.monotonic() + 10
            while child.poll() is None and time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    drawn += os.read(master, 65536)
                if len(drawn) > 1024 * 1024:
                    self.fail('unbounded terminal output')
            self.assertEqual(child.wait(timeout=10), 0, drawn.decode(errors='replace'))
            self.assertNotIn(b'DISCONNECTED', drawn)
            return drawn
        finally:
            if child is not None and child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            os.close(master)
            os.close(slave)

    def durable_bytes(self):
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in Path(self.state).rglob('*') if path.is_file() and not path.name.endswith(('-shm', '-wal'))}

    def test_stopped_instance_reads_durable_jobs_without_execution(self):
        from tests.manager import disk_roots
        code = 'from tests.tools.test_offline_job_status import prepare_fixture; prepare_fixture()'
        prepared = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, timeout=60)
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        held = json.loads(prepared.stdout)
        self.root, self.state, self.owned = held['root'], held['state'], held['owned']
        self.addCleanup(disk_roots.remove_owned_root, self.root)
        completed = held['completed']
        selector = instance.read(Path(self.state, 'instance.json'))
        root = Path(selector['state'])
        self.assertEqual(stack.stop(root, stream=io.StringIO()), 0)
        stack.snapshot_path(root).unlink(missing_ok=True)
        made = subprocess.run(self.client_argv('tools.job_manager', self.argv(task='offline-queued'), reading=False),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(made.returncode, 0, made.stderr)
        queued = json.loads(made.stdout)
        before = self.durable_bytes()
        self.assertEqual(queued['job_id'], test_connected_creation.fixture_job_id('job-offline-queued'))
        self.assertEqual(queued['binding']['job_work_id'], self.job_work(test_connected_creation.fixture_job_id('job-offline-queued')))
        shown = self.client('status')
        # 081: every row leads with its Job's display ID.
        self.assertIn('Job 000 Unnamed (study) | Unassigned | Unknown (no project binding): MANUAL · CLOSED', shown)
        self.assertIn('offline-queued |', shown)
        self.assertIn('Retained findings:', shown)
        exported = json.loads(self.client('status', '--json'))
        manager = subprocess.run(self.client_argv('tools.job_manager', [
            '--store', self.owned['job_store'], '--incarnation', 'fresh-reader',
            '--authority-uuid', self.owned['authority_uuid'], 'status',
            '--control', self.owned['control_store'], '--observe', 'tools.stage_execution:observing_factory']),
            capture_output=True, text=True, timeout=60, env=dict(os.environ, **instance.settings(selector)))
        self.assertEqual(manager.returncode, 0, manager.stderr)
        self.assertEqual([job_facts(job) for job in json.loads(manager.stdout)['jobs']],
                         [job_facts(job) for job in exported['jobs']])
        self.assertEqual({one['job_id'] for one in exported['jobs']}, {'study', test_connected_creation.fixture_job_id('job-offline-queued')})
        by_id = {one['job_id']: one for one in exported['jobs']}
        self.assertEqual(job_facts(by_id['study']), job_facts(completed['jobs'][0]))
        result = by_id['study']['stages'][0]['result']
        locator = result['locator']
        self.assertIn(locator, shown)
        self.assertEqual(Path(locator.removeprefix('file://'), 'report.txt').read_text(), 'Findings for routing')
        activity = by_id['study']['stages'][0]['runtime']['activity']
        self.assertEqual(activity['bytes_observed'], 73)
        self.assertNotEqual(activity['observed_at'], exported['observed_at'])
        self.assertIn('last at ' + activity['observed_at'], shown)
        for job in exported['jobs']:
            view = job_observation.job_view(exported, job, labels=project_views.labels(exported, job))
            from tools import job_viewer
            row = job_viewer.run_row(exported, job, view)  # 081: the Job's display ID and the row's word
            self.assertIn('Job ' + row['display'] + ' ' + view['job_name'] + ' | ' + view['project_name'] + ' | ' + view['team_name'] + ': ' + row['words'], shown)
            for phase in view['phases']:
                self.assertIn(phase['stage_id'] + ': ' + phase['position'], shown)
                for fact in phase['facts']:
                    self.assertIn(fact, shown)
        self.terminal(locator)
        self.assertEqual(self.durable_bytes(), before)
        # An explicitly old export must never shadow the newer queued Job.
        stack.snapshot_path(root).write_text(json.dumps(completed))
        old = stack.snapshot_path(root).read_bytes()
        self.assertIn('offline-queued |', self.client('status'))
        self.assertEqual([job_facts(job) for job in json.loads(self.client('status', '--json'))['jobs']],
                         [job_facts(job) for job in exported['jobs']])
        self.terminal(locator)
        self.assertEqual(stack.snapshot_path(root).read_bytes(), old)
        stack.snapshot_path(root).unlink()
        for name in stack.PROCESSES:
            self.assertIsNone(stack.read_record(root, name))
        self.assertFalse(stack.snapshot_path(root).exists())


def prepare_fixture():
    from contextlib import redirect_stdout
    fixture = OfflineJobStatus()
    # The normal inherited installer and composed-worker setup, in this process only.
    test_connected_creation.ConnectedCreationCase.setUp(fixture)
    try:
        with redirect_stdout(io.StringIO()):
            completed = fixture.completed_instance()
        print(json.dumps(dict(root=fixture.root, state=fixture.state, owned=fixture.owned, completed=completed)))
    except BaseException:
        fixture.doCleanups()
        raise
    # Preserve the installed root for the parent; all worker children have joined,
    # the composition is closed, and process exit releases the serving guard.


class AcceptanceShapeStatusRead(test_connected_creation.ConnectedCreationCase):
    """02T acceptance (owner ruling 2026-12-14): the status bound is measured
    on the REAL detached status CLI read path -- the exact reader
    `baton-v12-stack status` composes (`job_status.read` over the installed
    configuration and stores, opened read-only in a cold process-equivalent:
    no serving manager, no retained projection) -- never on a warmed
    in-process projection. SIMULATION LABEL: provider/engine events are the
    deterministic fake fixture; the instance, installer, configuration,
    stores, Authority and the whole read path are real.
    """

    def test_detached_status_read_is_bounded_on_the_acceptance_shape(self):
        from tests.job_manager import fixtures
        from tools import bootstrap, job_status

        self.installed(jobs=[])
        places = bootstrap.layout(self.state)
        self.session = fixtures.FakeSession()
        self.jobs = JobStore.open(self.owned["job_store"],
                                  authority_uuid=self.owned["authority_uuid"],
                                  incarnation="fixture",
                                  clock=lambda: fixtures.NOW)
        self.addCleanup(self.jobs.close)
        self.acts = fixtures.FakeOperations(self.owned["authority_uuid"])
        fixtures.acceptance_fixture(self)
        # The deployment's own act, before any serve: the status readers
        # construct each worker's observation surface over the recorded group.
        from baton_v12.worker_manager import configure_workspace_group
        with ControlStore.open(self.owned["control_store"],
                               incarnation="fixture",
                               clock=lambda: fixtures.NOW) as control:
            configure_workspace_group(control, os.getgid())
        settings = {
            "BATON_V12_STAGE_EXECUTION_CONFIG": str(places["configuration"]),
            "BATON_V12_JOB_STORE": self.owned["job_store"],
            "BATON_V12_CONTROL_STORE": self.owned["control_store"],
            "BATON_V12_AUTHORITY_UUID": self.owned["authority_uuid"]}
        started = time.monotonic()
        document = job_status.read(settings)
        elapsed = time.monotonic() - started
        self.assertEqual(len(document["jobs"]), 50)
        # NOTHING IS ACTIVE: every stage is durably claimed with no runtime.
        # (The fixture's frozen results live on the fake control plane the
        # serving derivations read; the stores alone carry the claims.)
        self.assertEqual({stage["state"] for job in document["jobs"]
                          for stage in job["stages"]}, {"claimed"})
        self.assertEqual(sum(len(job["stages"]) for job in document["jobs"]),
                         100)
        self.assertLess(elapsed, 0.5,
                        "the detached status CLI read on the acceptance "
                        "shape (~100 Works/50 Jobs, nothing active) must "
                        "answer in under 0.5 s; measured %.3fs" % elapsed)
        # EVERY COMMITTED EVENT IS ON THE NEXT READ. The detached path holds
        # no cache; a Job-store commit after the measured read is in the very
        # next document.
        self.session.open_work(fixtures.WORK_A)
        fixtures.admitted_submit(self.jobs, fixtures.submission(
            submission_id="one-more", jobs=[fixtures.job("job-one-more")]))
        after = job_status.read(settings)
        self.assertIn("job-one-more",
                      {job["job_id"] for job in after["jobs"]})


class ReadOnlyLaunchAdoption(unittest.TestCase):
    def setUp(self):
        from tests.manager import test_exchange
        self.fixture = test_exchange.Home()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        from baton_v12.worker_manager import exchange, launch
        self.launch = launch
        self.operands = dict(attempt_id='attempt-offline', session='session-offline',
                             contract='fixture', role='implementation',
                             transport=exchange.EXCHANGE_TRANSPORT, workspace_group=self.fixture.group)
        self.delivery = launch.materialize(self.fixture.launch_home, **self.operands)

    def read(self, **changed):
        with mock.patch('os.makedirs', side_effect=AssertionError('read created storage')):
            return self.launch.adopt(self.fixture.launch_home, **dict(self.operands, **changed), read_only=True)

    def test_existing_and_absent_log_storage_are_read_without_repair(self):
        logs = self.delivery.logs
        self.assertEqual(self.read().logs, logs)
        os.rmdir(logs.native_root)
        self.assertEqual(self.read().logs, logs)
        self.assertFalse(Path(logs.native_root).exists())
        # Execution adoption still repairs the missing native directory.
        self.assertEqual(self.launch.adopt(self.fixture.launch_home, **self.operands).logs, logs)
        self.assertTrue(Path(logs.native_root).is_dir())
        os.rmdir(logs.native_root)
        os.remove(os.path.join(logs.log_root, self.launch.ROOM_MARKER))  # 06E: the room's own marker
        os.rmdir(logs.log_root)
        os.rmdir(logs.root)
        self.assertIsNone(self.read().logs)
        self.assertFalse(Path(logs.root).exists())
        self.assertIsNone(self.read(attempt_id='attempt-absent'))
        self.assertFalse(Path(self.fixture.launch_home, 'attempt-absent').exists())

    def test_canonical_launch_bytes_are_required_on_both_paths(self):
        from baton_v12.contracts import ContractRefusal
        path = Path(self.delivery.place)
        os.chmod(path, 0o600)
        path.write_text(json.dumps(self.delivery.document, indent=2))
        os.chmod(path, self.launch.READ_ONLY_FILE)
        for read_only in (True, False):
            with self.subTest(read_only=read_only), self.assertRaisesRegex(ContractRefusal, 'not the one this manager'):
                self.launch.adopt(self.fixture.launch_home, **self.operands, read_only=read_only)

    def test_exchange_workspace_group_is_required_on_both_paths(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import exchange
        for read_only in (True, False):
            with self.subTest(read_only=read_only):
                # Force a different validated deployment gid, without needing host groups.
                with mock.patch.object(exchange.workspaces, 'check_workspace_group', return_value=os.getgid() + 1):
                    with self.assertRaisesRegex(ContractRefusal, 'event namespace is in group'):
                        self.launch.adopt(self.fixture.launch_home, **self.operands, read_only=read_only)

    def test_execution_and_observation_refuse_changed_log_room_mode(self):
        from baton_v12.contracts import ContractRefusal
        os.chmod(self.delivery.logs.log_root, 0o700)
        for read_only in (True, False):
            with self.subTest(read_only=read_only), self.assertRaisesRegex(ContractRefusal, 'log room is mode'):
                self.launch.adopt(self.fixture.launch_home, **self.operands, read_only=read_only)


class MissingStatusStores(unittest.TestCase):
    def test_missing_stores_refuse_without_creating_storage(self):
        from tests.manager import disk_roots
        from baton_v12.job_manager.reading import read_status
        from baton_v12.contracts import ContractRefusal
        root = disk_roots.disk_backed_under(self)
        job = str(Path(root, 'jobs.sqlite3'))
        control = str(Path(root, 'absent', 'control.sqlite3'))
        operands = dict(authority_uuid='1' * 32,
                        incarnation='offline', clock=lambda: '2026-11-26T00:00:00.000Z')
        with mock.patch('os.makedirs', side_effect=AssertionError('read created storage')):
            with self.assertRaises(ContractRefusal):
                read_status(job, control_store=control, **operands)
        self.assertFalse(Path(job).exists())
        with JobStore.open(job, **operands):
            pass
        before = {str(p) for p in Path(root).rglob('*')}
        with mock.patch('os.makedirs', side_effect=AssertionError('read created storage')):
            with self.assertRaises(ContractRefusal):
                read_status(job, control_store=control, **operands)
        self.assertFalse(Path(control).parent.exists())
        self.assertEqual({str(p) for p in Path(root).rglob('*') if not p.name.endswith(('-wal', '-shm'))},
                         {p for p in before if not p.endswith(('-wal', '-shm'))})


from tests.job_manager.fixtures import admitted_manual


class SharedJobDisplay(unittest.TestCase):
    """S4 display contract; synthetic observations are not recovery proofs."""

    def document(self):
        from tests.tools import test_job_observation
        document = test_job_observation.document()
        run = dict(document['jobs'][0], activity_word='CODING')
        document['jobs'] = [run]
        document['job_rows'] = [dict(work_id='stable-work', display_id='00H', job_word='ACTIVE',
                                     selected_run_id=run['job_id'], acting_run_id=run['job_id'],
                                     acting_run=run, observation_state='available')]
        return document, run, run['stages'][0]

    def view(self, document, **kwargs):
        return job_observation.project_jobs(document, **kwargs)['job_rows'][0]

    def test_activity_and_review_words_do_not_include_run_or_attempt_numbers(self):
        # 07F: the Run word is `run_word`'s, the TUI's own: confirmed running is IN PROGRESS for every phase kind.
        document, run, stage = self.document()
        row = self.view(document)
        self.assertEqual((row['job_word'], row['run_word']), ('ACTIVE', 'IN PROGRESS'))
        for kind in ('review', 'research'):
            stage['kind'] = kind
            self.assertEqual(self.view(document)['run_word'], 'IN PROGRESS')
            self.assertNotRegex(self.view(document)['run_word'], '[0-9]')

    def test_stale_and_absent_running_evidence_are_uncertain_without_mutating_input(self):
        import copy
        from tests.tools import test_job_observation
        document, run, stage = self.document()
        before = copy.deepcopy(document)
        row = self.view(document, now=test_job_observation.EPOCH + 60)
        # 07F: the Run word is the TUI's; the age is `evidence_state`'s (the STALE banner), not a second word.
        self.assertEqual((row['run_word'], row['evidence_state']), ('IN PROGRESS', 'stale'))
        self.assertEqual(document, before)
        stage['runtime'] = None
        self.assertEqual((self.view(document)['run_word'], self.view(document)['run_reason']),
                         ('UNKNOWN', 'implementation: agent not confirmed running; runtime not observed'))
        document['job_rows'][0]['acting_run'] = None
        self.assertEqual(self.view(document)['evidence_state'], 'unavailable')

    def test_closed_job_words_ignore_stale_or_failed_run_evidence(self):
        document, run, stage = self.document()
        stage['state'] = 'exceptional'
        for word in ('PARKED', 'DONE', 'SATISFIED', 'CANCELLED', 'REJECTED', 'UNSATISFIED'):
            with self.subTest(word=word):
                document['job_rows'][0]['job_word'] = word
                row = self.view(document, now=0)
                self.assertEqual(row['job_word'], word)
                # 07F: the Run keeps its own word beside the Job's; a closed Job offers no Run action.
                self.assertEqual(row['run_word'], 'FAILED')
                self.assertEqual(row['next_actions'], [])

    def test_decision_has_exactly_three_owner_choices_and_never_fresh_attempt(self):
        document, run, stage = self.document()
        stage['state'] = 'awaiting-answer'
        row = self.view(document)
        # 07F: the stage state alone is no external decision (DECISION-STATUS.md); the Run word is the
        # TUI's, and the three owner choices are still offered.
        self.assertEqual(row['run_word'], 'WAITING FOR AN ANSWER')
        self.assertEqual([action['choice'] for action in row['next_actions']], ['answer', 'success', 'failed'])
        self.assertIn('run start-phase job-a --instance <instance> --phase implementation --request-id <uuid> --body <answer>', row['next_actions'][0]['command'])
        self.assertNotIn('fresh-attempt', json.dumps(row))

    def test_pending_cancellation_and_ready_are_separate_from_job_closure(self):
        document, run, stage = self.document()
        run['cancellation'] = dict(shutdown='pending')
        self.assertEqual(self.view(document)['run_word'], 'CANCELLATION REQUESTED')
        run.pop('cancellation')
        stage['state'] = 'completed'
        self.assertEqual(self.view(document)['run_word'], job_observation.ALL_PHASES_COMPLETE)
        self.assertEqual(self.view(document)['job_word'], 'ACTIVE')

    def test_project_selection_filters_shared_rows_and_unbound_diagnostics(self):
        document, run, stage = self.document()
        bound = dict(schema=project_views.SCHEMA, state='bound', project_id='p', team_id='t')
        run['project_binding'] = bound
        document['job_rows'][0]['project_binding'] = bound
        document['job_rows'].append(dict(work_id='other', project_binding=dict(bound, project_id='q')))
        document['unbound_runs'] = [dict(job_id='historical', project_binding=dict(schema=project_views.SCHEMA, state='unassigned', project_id=None))]
        selected = project_views.select(document, 'p')
        self.assertEqual([one['work_id'] for one in selected['job_rows']], ['stable-work'])
        self.assertEqual(selected['unbound_runs'], [])

    def test_settlement_predicate_uses_custody_facts_not_ending_text(self):
        document, run, stage = self.document()
        stage['state'] = 'awaiting-answer'
        stage['allocation'] = dict(allocation_state='released')
        for execution, cleanup, pending in (('destroyed', 'retained', False), ('quiescent', 'complete', False),
                                             ('not-started', 'pending', False), ('quiescent', 'pending', True)):
            with self.subTest(execution=execution, cleanup=cleanup):
                stage['runtime'].update(execution_runtime=execution, cleanup=cleanup)
                command = self.view(document)['next_actions'][1]['command']
                self.assertEqual(command.startswith('run settle-attempt '), pending)
        stage['runtime'].update(execution_runtime='destroyed', cleanup='retained')
        stage['allocation']['allocation_state'] = 'reserved'
        self.assertTrue(self.view(document)['next_actions'][1]['command'].startswith('run settle-attempt '))


class DecisionCommandAdmission(unittest.TestCase):
    """Installed commands and real custody owners; engine/provider are simulated."""

    def setUp(self):
        from tests.tools import test_owner_phase_start
        from tests.tools import test_native_handoffs
        from baton_v12.authority import Authority
        self.case = test_owner_phase_start.OwnerPhaseStart()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        with Authority.open(self.case.authority_path) as authority:
            authority.grant_capability(test_native_handoffs.OWNER, 'close', scope=authority.project_work(self.case.work)['scope'])

    def view(self):
        from tools import job_status
        document = job_status.read(instance.settings(instance.read(self.case.places['instance'])))
        run = next(one for one in document['jobs'] if one['job_id'] == self.case.JOB_ID)
        # The legacy fixture is intentionally unbound. Exercise the shared Run
        # interpretation without inventing an Authority selection receipt.
        return job_observation.shared_job_view(document, dict(job_word='ACTIVE', acting_run=run, observation_state='available', recovery_endings=document.get('recovery_endings', {}), recovery_outputs=document.get('recovery_outputs', {})))

    def command(self, command):
        import shlex
        from uuid import uuid4
        from contextlib import redirect_stdout
        from tools import stack_command, job_manager
        from tests.job_manager import fixtures
        operands = shlex.split(command)
        replacements = {'<instance>': self.case.places['instance'], '<uuid>': str(uuid4()),
                        '<text>': 'Owner reviewed retained result', '<answer>': 'Continue the retained work',
                        '<stable-operation-id>': str(uuid4()), **getattr(self, 'operands', {})}
        operands = [replacements.get(word, word) for word in operands]
        out = io.StringIO()
        stack_main = stack.main
        with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW), redirect_stdout(out), \
             mock.patch.object(stack, 'main', side_effect=lambda argv: stack_main(argv, stream=out)):
            self.assertEqual(stack_command.main(operands), 0)
        return json.loads(out.getvalue())

    def test_one_unreadable_ending_record_does_not_fail_the_status_read(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import ending
        from tools import job_status
        attempt = self.case.stopped_field()
        import sys
        real = ending.ending_of
        def faulty(*args):
            # Only the shared Job projection's read is faulted.
            frame = sys._getframe(1)
            while frame is not None and frame.f_code.co_name != 'ending_or_unavailable':
                frame = frame.f_back
            if frame is not None:
                raise ContractRefusal('refused', 'precondition', 'invalid half-record')
            return real(*args)
        with mock.patch.object(ending, 'ending_of', side_effect=faulty):
            document = job_status.read(instance.settings(instance.read(self.case.places['instance'])))
        self.assertNotIn('unavailable', document['job_projection'].get('state'))
        self.assertEqual(document['recovery_endings'][attempt]['availability'], 'unavailable')
        self.assertIn('invalid half-record', document['recovery_endings'][attempt]['reason'])
        self.assertIn(self.case.JOB_ID, [run['job_id'] for run in document['jobs']])
        run = next(one for one in document['jobs'] if one['job_id'] == self.case.JOB_ID)
        row = job_observation.shared_job_view(document, dict(job_word='ACTIVE', acting_run=run, observation_state='available',
                                              recovery_endings=document['recovery_endings'], recovery_outputs=document.get('recovery_outputs', {})))
        # Every faulted attempt gets inspection; none is treated as "no ending".
        inspect = {action['phase']: action for action in row['next_actions'] if action.get('choice') == 'inspect'}
        faulted = {stage['stage_id'] for stage in run['stages'] if stage.get('attempt_id') in document['recovery_endings']}
        self.assertEqual(set(inspect), faulted, row['next_actions'])
        self.assertIn('Ending record unavailable', inspect[next(iter(faulted))]['reason'])
        self.assertFalse([action for action in row['next_actions'] if attempt in action['command']], row['next_actions'])

    def test_held_success_settles_before_mark_done(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import scheduler, successful_done
        from baton_v12.worker_manager import attempts
        attempt = self.case.stopped_field()
        row = self.view()
        self.assertEqual(row['run_word'], 'DECISION')
        self.assertEqual([one['choice'] for one in row['next_actions']], ['answer', 'success', 'failed'])
        commands = row['next_actions'][1]['command'].split('; ')
        self.assertEqual(len(commands), 2)
        self.assertTrue(commands[0].startswith('run settle-attempt '))
        self.assertTrue(row['next_actions'][0]['command'].startswith(commands[0]))
        # Admission evidence, not a defect: custody must be settled first.
        with self.assertRaisesRegex(ContractRefusal, 'mark-done requires settled runtime and cleanup'):
            self.command(commands[1])
        self.command(commands[0])
        runtime = attempts.attempt_runtime_of(self.case.control, attempt)
        self.assertEqual((runtime['execution_runtime'], runtime['cleanup']), ('destroyed', 'retained'))
        self.assertEqual(scheduler.allocation_of(self.case.job, attempt)['allocation_state'], 'released')
        self.command(commands[1])
        self.assertEqual(successful_done.receipt_of(self.case.job, self.case.JOB_ID)['kind'], 'owner-marked')
        from tools import job_status
        document = job_status.read(instance.settings(instance.read(self.case.places['instance'])))
        run = next(one for one in document['jobs'] if one['job_id'] == self.case.JOB_ID)
        self.assertEqual(job_observation.job_view(document, run)['headline'], 'DONE')

    def test_settled_decision_success_is_bare_and_admitted(self):
        attempt = self.case.stopped_field()
        self.case.settle_exact(attempt)
        actions = self.view()['next_actions']
        self.assertEqual([one['choice'] for one in actions], ['answer', 'success', 'failed'])
        self.assertTrue(all('; ' not in one['command'] for one in actions))
        self.command(actions[1]['command'])

    def test_held_answer_settles_then_admits_same_run_retry(self):
        attempt = self.case.stopped_field()
        commands = self.view()['next_actions'][0]['command'].split('; ')
        self.assertEqual(len(commands), 2)
        self.command(commands[0])
        selected = self.command(commands[1])
        self.assertNotEqual(selected['attempt_id'], attempt)

    def test_settled_decision_answer_is_bare_and_admitted(self):
        attempt = self.case.stopped_field()
        self.case.settle_exact(attempt)
        command = self.view()['next_actions'][0]['command']
        self.assertNotIn('; ', command)
        self.assertNotEqual(self.command(command)['attempt_id'], attempt)

    def test_held_failed_choice_admits_cancellation(self):
        self.case.stopped_field()
        command = self.view()['next_actions'][2]['command']
        self.assertNotIn('; ', command)
        self.command(command)
        from baton_v12.job_manager import cancellation
        self.assertIsNotNone(cancellation.requests_of(self.case.job).get(self.case.JOB_ID))

    def test_settled_failed_choice_admits_cancellation(self):
        attempt = self.case.stopped_field()
        self.case.settle_exact(attempt)
        self.command(self.view()['next_actions'][2]['command'])

    def unable(self, commits):
        import claude_agent
        import subprocess
        from baton_v12.job_manager import sweep
        from tests.job_manager import fixtures
        self.case.reconnect()
        self.case.drive(self.case.job, self.case.ops, 'implementation', 'waiting')
        attempt = self.case.only_attempt(self.case.ops, 'implementation')
        original = self.case.write_provider_response
        def response(cwd, edits):
            original(cwd, edits)
            if commits:
                Path(cwd, 'harness.py').write_text("print('partial committed work')\n")
                for args in (['add', 'harness.py'], ['-c', 'user.name=fixture', '-c', 'user.email=fixture@invalid',
                             '-c', 'commit.gpgsign=false', 'commit', '--quiet', '--no-verify', '-m', 'partial work']):
                    subprocess.run(['git', '-C', cwd, *args], check=True, capture_output=True)
            channel = claude_agent.worker_response
            path = Path(channel.ROOT, channel.NAME)
            document = json.loads(path.read_text())
            document.update(outcome='unable', body=dict(category='other', reason='Need owner guidance', step='fixture', test_ids=[]))
            path.write_text(json.dumps(document))
        with mock.patch.object(self.case, 'write_provider_response', side_effect=response):
            self.case.turn(self.case.control, 'implementation', attempt, self.case.mounted(self.case.ops, 'implementation', attempt))
        for _ in range(12):
            sweep(self.case.job, self.case.ops, now=fixtures.NOW)
        self.case.ops.close()
        return attempt

    def unable_choice(self, commits, choice):
        attempt = self.unable(commits)
        row = self.view()
        actions = row['next_actions']
        self.assertEqual([one['choice'] for one in actions], ['answer', 'success', 'failed'])
        self.assertIn('worker declared unable: other:', json.dumps(row['causes']))
        for command in actions[choice]['command'].split('; '):
            result = self.command(command)
        if choice == 0:
            self.assertNotEqual(result['attempt_id'], attempt)

    def test_unable_with_commits_answer_recovers_same_run(self):
        self.unable_choice(True, 0)

    def test_unable_with_commits_success_is_admitted(self):
        self.unable_choice(True, 1)

    def test_unable_with_commits_failed_is_admitted(self):
        self.unable_choice(True, 2)

    def test_unable_without_commits_answer_recovers_same_run(self):
        self.unable_choice(False, 0)

    def test_unable_without_commits_success_is_admitted(self):
        self.unable_choice(False, 1)

    def test_unable_without_commits_failed_is_admitted(self):
        self.unable_choice(False, 2)

    def test_verification_failure_settlement_and_retry_preserve_recovery_input(self):
        old, attempt, line = self.case.failed_after_checkpoint()
        row = self.view()
        [action] = row['next_actions']
        self.assertIn('verification-failed', action['reason'])
        self.assertIn('verification exited 7', json.dumps(row['causes']))
        commands = action['command'].split('; ')
        self.assertEqual(len(commands), 2)
        self.command(commands[0])
        selected = self.command(commands[1])
        self.assertEqual(selected['recovery_input']['failure']['attempt_id'], attempt)

    def yielded(self, kind):
        from tests.tools import test_native_handoffs as native
        self.case.reconnect()
        self.case.drive(self.case.job, self.case.ops, 'implementation', 'waiting')
        attempt = self.case.only_attempt(self.case.ops, 'implementation')
        self.assertEqual(self.case.turn(self.case.control, 'implementation', attempt,
            self.case.mounted(self.case.ops, 'implementation', attempt),
            edits={'harness.py': "print('partial work')\n", 'handoff/request.json': json.dumps(dict(native.REQUEST, kind=kind))}), 0)
        self.case.drive(self.case.job, self.case.ops, 'implementation', 'awaiting-answer')
        self.case.ops.close()
        return attempt

    def test_question_answer_choice_is_admitted(self):
        attempt = self.yielded('clarification-request')
        actions = self.view()['next_actions']
        self.assertEqual([one['choice'] for one in actions], ['answer', 'success', 'failed'])
        for command in actions[0]['command'].split('; '):
            result = self.command(command)
        self.assertNotEqual(result['attempt_id'], attempt)

    def test_question_success_choice_is_admitted(self):
        self.yielded('clarification-request')
        for command in self.view()['next_actions'][1]['command'].split('; '):
            self.command(command)

    def test_question_failed_choice_is_admitted(self):
        self.yielded('clarification-request')
        self.command(self.view()['next_actions'][2]['command'])

    def test_finding_answer_choice_is_admitted(self):
        attempt = self.yielded('finding-request')
        for command in self.view()['next_actions'][0]['command'].split('; '):
            result = self.command(command)
        self.assertNotEqual(result['attempt_id'], attempt)

    def test_finding_success_choice_is_admitted(self):
        self.yielded('finding-request')
        for command in self.view()['next_actions'][1]['command'].split('; '):
            self.command(command)

    def test_finding_failed_choice_is_admitted(self):
        self.yielded('finding-request')
        self.command(self.view()['next_actions'][2]['command'])

    def test_recovery_required_sealed_review_is_removed_as_previewed(self):
        """03Y fixed on main: the displayed preview's removal is admitted and settles."""
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import frozen_output_of
        from tools import single_worker
        attempt = self.case.stopped_field()
        scheduler.require_recovery(self.case.job, attempt)
        sealed = frozen_output_of(self.case.control, attempt)
        row = self.view()
        [action] = row['next_actions']
        self.assertTrue(action['command'].startswith('run settlement-preview '))
        self.assertNotIn('blocked_dependency', action)
        self.assertIn('settlement removal', action['reason'])
        with mock.patch.object(single_worker, 'effective_engine_run', return_value=self.case.engine):
            preview = self.command(action['command'])
            self.assertEqual(preview['plan']['action'], 'remove-stopped-runtime')
            import shlex
            removal = [('<text>' if word == '<why>' else word) for word in preview['command']]
            removed = self.command(shlex.join(removal))
        self.assertTrue(removed['removed'], removed)
        self.assertEqual(scheduler.allocation_of(self.case.job, attempt)['allocation_state'], 'released')
        self.assertEqual(frozen_output_of(self.case.control, attempt), sealed)

    def held_review(self, category):
        original_engine = type(self.case.engine).__call__
        def filtered(engine, argv, **kwargs):
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return original_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.case.engine), '__call__', filtered))
        from baton_v12.job_manager import sweep, review_driver
        from baton_v12.contracts import ContractRefusal
        from tests.job_manager import fixtures
        from tests.tools import test_native_handoffs as native
        self.case.reconnect()
        self.case.drive(self.case.job, self.case.ops, 'implementation', 'waiting')
        producer = self.case.only_attempt(self.case.ops, 'implementation')
        self.case.turn(self.case.control, 'implementation', producer,
            self.case.mounted(self.case.ops, 'implementation', producer), edits={'harness.py': "print('candidate')\n"})
        self.case.drive(self.case.job, self.case.ops, 'review', 'waiting')
        attempt = self.case.only_attempt(self.case.ops, 'review')
        report = (dict(schema='baton.review-uncertainty/1', findings='Owner must resolve this evidence') if category == 'uncertainty'
                  else dict(native.composed.TheComposedJobTraversesReviewAndAcceptance.REPORT,
                            verdict='rejected' if category == 'verdict' else 'accepted'))
        self.case.turn(self.case.control, 'review', attempt, self.case.mounted(self.case.ops, 'review', attempt),
            edits={'review-report.json': json.dumps(report)})
        import contextlib
        patch = (mock.patch.object(review_driver, 'authorize_cleanup', return_value={'state': 'present', 'cleanup': 'pending'})
                 if category == 'cleanup' else mock.patch.object(review_driver, 'authorize_cleanup',
                    side_effect=ContractRefusal('refused', 'precondition', 'simulated finishing step refused'))
                 if category == 'refused' else contextlib.nullcontext())
        with patch:
            for _ in range(3):
                sweep(self.case.job, self.case.ops, now=fixtures.NOW)
        self.case.ops.close()
        return attempt

    def held_choice(self, category, choice):
        from baton_v12.job_manager import successful_done, cancellation
        attempt = self.held_review(category)
        row = self.view()
        self.assertEqual([a['choice'] for a in row['next_actions']], ['answer', 'success', 'failed'])
        self.assertIn('cleanup/unsettled' if category == 'cleanup' else 'verdict/rejected', json.dumps(row['causes']))
        for command in row['next_actions'][choice]['command'].split('; '):
            result = self.command(command)
        if choice == 0:
            if category == 'cleanup':
                from baton_v12.job_manager import ending
                self.assertNotIn('start-phase', row['next_actions'][0]['command'])
                self.assertEqual(ending.settlement_of(self.case.job, 'job-a/review', 1)['evidence']['outcome'], 'accepted')
            else:
                self.assertNotEqual(result['attempt_id'], attempt)
        elif choice == 1:
            self.assertIsNotNone(successful_done.receipt_of(self.case.job, self.case.JOB_ID))
        else:
            self.assertIsNotNone(cancellation.requests_of(self.case.job).get(self.case.JOB_ID))

    def test_cleanup_hold_answer_choice(self):
        """03Z: an accepted review interrupted at cleanup settles and its
        accepted ending commits; the Run reaches its next state."""
        self.settled_cleanup('cleanup')

    def test_cleanup_hold_success_choice(self):
        self.held_choice('cleanup', 1)

    def test_cleanup_hold_failed_choice(self):
        self.held_choice('cleanup', 2)

    def test_rejected_verdict_hold_answer_choice(self):
        self.held_choice('verdict', 0)

    def test_rejected_verdict_hold_success_choice(self):
        self.held_choice('verdict', 1)

    def test_rejected_verdict_hold_failed_choice(self):
        self.held_choice('verdict', 2)

    def settled_cleanup(self, category):
        from baton_v12.job_manager import ending, sweep, scheduler
        from baton_v12.worker_manager import attempts
        from tests.job_manager import fixtures
        attempt = self.held_review(category)
        row = self.view()
        action = row['next_actions'][0]
        # 03Z: no longer a blocked dependency; the settlement is the exit.
        self.assertNotIn('blocked_dependency', action)
        self.assertIn('settle-attempt', action['command'])
        if category == 'refused':
            self.assertIn('simulated finishing step refused', json.dumps(row['causes']))
        self.command(action['command'])
        runtime = attempts.attempt_runtime_of(self.case.control, attempt)
        self.assertEqual((runtime['execution_runtime'], runtime['cleanup']), ('destroyed', 'retained'))
        self.assertEqual(scheduler.allocation_of(self.case.job, attempt)['allocation_state'], 'released')
        self.case.reconnect()
        for _ in range(3):
            sweep(self.case.job, self.case.ops, now=fixtures.NOW)
        self.case.ops.close()
        # The accepted ending commits through its owning path.
        self.assertEqual(ending.settlement_of(self.case.job, 'job-a/review', 1)['evidence']['outcome'], 'accepted')
        view = self.view()
        self.assertNotIn('historical review has no committed positive cleanup', json.dumps(view['causes']))
        self.assertFalse(any(one.get('blocked_dependency') for one in view['next_actions']))
        self.assertEqual(self.case.states(self.case.job, self.case.ops)['review'], 'completed')
        from tools import job_status
        document = job_status.read(instance.settings(instance.read(self.case.places['instance'])))
        run = next(one for one in document['jobs'] if one['job_id'] == self.case.JOB_ID)
        # The Run reaches its next state: both phases completed, READY FOR
        # INTEGRATION. This fixture has no real target repository for
        # `record-integration`, so the owner completes it with mark-done.
        self.assertEqual(job_observation.job_view(document, run)['headline'], 'READY FOR INTEGRATION')
        if category == 'cleanup':
            from baton_v12.job_manager import successful_done
            self.command('job mark-done ' + job_observation.run_work_id(run) + ' --instance <instance> --request-id <uuid> --reason <text>')
            self.assertEqual(successful_done.receipt_of(self.case.job, self.case.JOB_ID)['kind'], 'owner-marked')
            document = job_status.read(instance.settings(instance.read(self.case.places['instance'])))
            run = next(one for one in document['jobs'] if one['job_id'] == self.case.JOB_ID)
            self.assertEqual(job_observation.job_view(document, run)['headline'], 'DONE')
        # The original verdict remains readable.
        from baton_v12.worker_manager import review_cycles
        from baton_v12.contracts import digest
        attachment = review_cycles.review_for_attempt(self.case.control, attempt_id=attempt,
            generation=attempts.assignment_of(self.case.control, attempt)['generation'])
        verdict = review_cycles.verdict_of(self.case.control, 'verdict-' + digest(dict(
            attachment_id=attachment['attachment_id'], disposition='accepted')).split(':', 1)[1])
        self.assertEqual(verdict['disposition'], 'accepted')

    def live_axis_refuses(self, axis):
        """Negative: the simulated engine reports the exact runtime running,
        or cannot describe it (uncertain); settlement refuses, nothing is
        removed or released and no ending commits."""
        from baton_v12.job_manager import ending, scheduler
        from baton_v12.worker_manager import attempts
        from baton_v12.contracts import ContractRefusal
        attempt = self.held_review('cleanup')
        before = scheduler.allocation_of(self.case.job, attempt)['allocation_state']
        axes = {k: attempts.attempt_runtime_of(self.case.control, attempt)[k] for k in ('execution_runtime', 'cleanup')}
        action = self.view()['next_actions'][0]
        engine = type(self.case.engine).__call__
        def observed(fake, argv, **kwargs):
            if argv[1] == 'inspect':
                return (fake.answer(status=1, stderr='engine unavailable') if axis == 'uncertain'
                        else fake.answer(stdout=json.dumps([{'Id': argv[-1], 'State': {'Status': 'running', 'Running': True}}])))
            return engine(fake, argv, **kwargs)
        with mock.patch.object(type(self.case.engine), '__call__', observed):
            with self.assertRaises(ContractRefusal) as refused:
                self.command(action['command'])
        self.assertIn('job cancel' if axis == 'running' else 'run settlement-preview', refused.exception.message)
        self.assertEqual(scheduler.allocation_of(self.case.job, attempt)['allocation_state'], before)
        self.assertEqual({k: attempts.attempt_runtime_of(self.case.control, attempt)[k] for k in ('execution_runtime', 'cleanup')}, axes)
        self.assertIsNone(ending.settlement_of(self.case.job, 'job-a/review', 1))

    def test_03Z_an_owner_settlement_without_positive_absence_names_its_exits(self):
        from baton_v12.job_manager import sweep
        from baton_v12.worker_manager import intake
        from tests.job_manager import fixtures
        attempt = self.held_review('cleanup')
        self.command(self.view()['next_actions'][0]['command'])
        real = intake.owner_start_cleanup_of
        def unproved(store, *, attempt_id, retention_policy_digest=None):
            held = real(store, attempt_id=attempt_id)
            return None if held is None else dict(held, state='present')
        self.case.reconnect()
        with mock.patch.object(intake, 'owner_start_cleanup_of', side_effect=unproved):
            report = sweep(self.case.job, self.case.ops, now=fixtures.NOW)
        self.case.ops.close()
        message = json.dumps(report['spoken'])
        self.assertIn('does not prove positive absence', message)
        self.assertIn('run settlement-preview <run> --instance <instance> --attempt ' + attempt, message)
        self.assertIn('run settle-attempt <run> --instance <instance> --phase review --attempt ' + attempt, message)

    def test_03Z_a_running_runtime_still_refuses(self):
        self.live_axis_refuses('running')

    def test_03Z_an_uncertain_runtime_still_refuses(self):
        self.live_axis_refuses('uncertain')

    def test_refused_finishing_step_settles_and_retains_verdict(self):
        """03Z: the refused-finishing-step variant reaches the same committed ending."""
        self.settled_cleanup('refused')

    def test_review_uncertainty_displays_admitted_inspection_without_acceptance(self):
        from baton_v12.job_manager import review_uncertainty
        self.held_review('uncertainty')
        from tools import job_status
        document = job_status.read(instance.settings(instance.read(self.case.places['instance'])))
        run = next(one for one in document['jobs'] if one['job_id'] == self.case.JOB_ID)
        items = review_uncertainty.items_of(self.case.job)
        self.assertEqual(len(items), 1)
        row = job_observation.shared_job_view(document, dict(job_word='ACTIVE', acting_run=run,
            observation_state='available', review_uncertainty=items))
        actions = [one for one in row['next_actions'] if 'review-uncertainty-items' in one['command']]
        self.assertEqual(len(actions), 1)
        # 09V: the read-only exit is the item's own structured exit, the installed command as printed (its store and
        # Authority named), one of the DECISION's exits.
        from baton_v12 import command_line
        import shlex
        printed = shlex.split(actions[0]['command'])
        self.assertEqual(printed[0], command_line.executable())
        self.assertEqual(self.command(shlex.join(printed[1:]))['items'], items)
        self.assertIsNone(items[0]['verdict'])
        self.assertIsNone(items[0]['automatic_retry'])

    def test_answered_held_implementation_recovers_exact_registered_ending(self):
        from baton_v12.job_manager import ending
        from baton_v12.worker_manager import attempts, review_cycles
        attempt = self.case.ended_answer('implementation')
        writer = review_cycles.writer_for_attempt(self.case.control, attempt_id=attempt,
            generation=attempts.assignment_of(self.case.control, attempt)['generation'])
        line = review_cycles.line_of(self.case.control, writer['line_id'])
        import subprocess
        # 06O: the retained head is Baton's commit, in Baton's line repository.
        head = subprocess.check_output(['git', '-C', review_cycles.line_git(line['line_path']), 'rev-parse', 'HEAD'], text=True).strip()
        self.operands = {'<retained-head>': head}
        [action] = self.view()['next_actions']
        self.assertIn('recover-answered', action['command'])
        result = self.command(action['command'])
        checkpoint = result['settlement']['evidence']['checkpoint_id']
        self.assertEqual(review_cycles.checkpoint_of(self.case.control, checkpoint)['evidence']['head'], head)
        self.assertIsNotNone(ending.settlement_of(self.case.job, 'job-a/implementation', 1))

    def test_answered_held_review_answer_is_admitted(self):
        attempt = self.case.ended_answer('review', collect_before_expiry=True)
        for command in self.view()['next_actions'][0]['command'].split('; '):
            result = self.command(command)
        self.assertNotEqual(result['attempt_id'], attempt)

    def test_answered_held_review_success_is_admitted(self):
        self.case.ended_answer('review', collect_before_expiry=True)
        for command in self.view()['next_actions'][1]['command'].split('; '):
            self.command(command)

    def test_answered_held_review_failed_is_admitted(self):
        self.case.ended_answer('review', collect_before_expiry=True)
        self.command(self.view()['next_actions'][2]['command'])

    def test_failure_before_launch_can_be_cancelled_without_inventing_custody(self):
        from tools import single_worker
        from baton_v12.contracts import ContractRefusal
        self.case.reconnect()
        with mock.patch.object(single_worker, 'layout_delivery', side_effect=ContractRefusal('refused', 'precondition', 'simulated preparation failure')):
            self.case.drive(self.case.job, self.case.ops, 'implementation', 'exceptional')
        self.case.ops.close()
        row = self.view()
        # 030: one action, answer-resume or cancel; no duplicate cancel row.
        [action] = row['next_actions']
        resume, cancel = action['command'].split('; ')
        self.assertTrue(resume.startswith('run start-phase '), row)
        self.assertTrue(cancel.startswith('job cancel '), row)  # 01L S6b: the Job verb, run as shown below
        self.assertIn('preparation failure', json.dumps(row['causes']))
        self.command(cancel.replace('<reason>', '<text>'))

    def test_destroyed_without_terminal_is_explicitly_blocked(self):
        """Base defect diagnostic, NOT a successful recovery acceptance test."""
        from baton_v12.job_manager import scheduler, submission
        from baton_v12.worker_manager import attempts
        from baton_v12.contracts import ContractRefusal
        from tools import single_worker
        self.case.reconnect()
        self.case.drive(self.case.job, self.case.ops, 'implementation', 'waiting')
        attempt = self.case.only_attempt(self.case.ops, 'implementation')
        runtime = attempts.attempt_runtime_of(self.case.control, attempt)['runtime_id']
        self.case.engine.__dict__.setdefault('gone', set()).add(runtime)
        original = type(self.case.engine).__call__
        with mock.patch.object(type(self.case.engine), '__call__', lambda engine, argv, **kw:
                engine.answer(stdout='') if argv[1] == 'ps' else original(engine, argv, **kw)):
            self.case.worker_of(self.case.ops, 'implementation').refresh_runtime(dict(next(stage for stage in
                submission.stages_of(self.case.job, 'job-a') if stage['kind'] == 'implementation'), attempt_id=attempt))
            scheduler.require_recovery(self.case.job, attempt)
            self.case.ops.close()
            [action] = self.view()['next_actions']
            self.assertEqual(action['blocked_dependency'], 'reported pre-existing gap pending owner capture')
            self.command(action['command'])
            with mock.patch.object(single_worker, 'effective_engine_run', return_value=self.case.engine):
                with self.assertRaisesRegex(ContractRefusal, 'exact validated faulted file exchange'):
                    self.command('run settlement-preview job-a --instance <instance> --attempt ' + attempt)
        self.assertEqual(scheduler.allocation_of(self.case.job, attempt)['allocation_state'], 'recovery-required')

    def runtime_loss(self, unavailable):
        from baton_v12.job_manager import scheduler, submission
        from baton_v12.worker_manager import attempts
        from baton_v12.contracts import ContractRefusal
        from tools import single_worker
        self.case.reconnect()
        self.case.drive(self.case.job, self.case.ops, 'implementation', 'waiting')
        attempt = self.case.only_attempt(self.case.ops, 'implementation')
        runtime = attempts.attempt_runtime_of(self.case.control, attempt)['runtime_id']
        original = type(self.case.engine).__call__
        def inspect(engine, argv, **kw):
            if argv[1] == 'inspect' and runtime in argv:
                return engine.answer(status=1, stderr='simulated engine unavailable')
            return original(engine, argv, **kw)
        with mock.patch.object(type(self.case.engine), '__call__', inspect):
            self.case.worker_of(self.case.ops, 'implementation').refresh_runtime(dict(next(stage for stage in
                submission.stages_of(self.case.job, 'job-a') if stage['kind'] == 'implementation'), attempt_id=attempt))
        self.assertEqual(attempts.attempt_runtime_of(self.case.control, attempt)['execution_runtime'], 'uncertain')
        scheduler.require_recovery(self.case.job, attempt)
        self.case.ops.close()
        [action] = self.view()['next_actions']
        self.assertIn('settlement-preview', action['command'])
        if unavailable:
            with mock.patch.object(type(self.case.engine), '__call__', inspect), \
                 mock.patch.object(single_worker, 'effective_engine_run', return_value=self.case.engine):
                with self.assertRaisesRegex(ContractRefusal, 'engine cannot describe'):
                    self.command(action['command'])
            self.assertEqual(scheduler.allocation_of(self.case.job, attempt)['allocation_state'], 'recovery-required')
        # A recovered engine now positively reports absence of this exact id.
        self.case.engine.__dict__.setdefault('gone', set()).add(runtime)
        with mock.patch.object(single_worker, 'effective_engine_run', return_value=self.case.engine):
            preview = self.command(action['command'])
            self.assertEqual(preview['plan']['action'], 'confirm-absent-then-discharge')
            import shlex
            self.command(shlex.join(['<text>' if word == '<why>' else word for word in preview['command']]))
        self.assertEqual(scheduler.allocation_of(self.case.job, attempt)['allocation_state'], 'released')
        self.assertIn(attempts.attempt_runtime_of(self.case.control, attempt)['cleanup'], ('complete', 'retained'))

    def test_runtime_lost_preview_and_removal_settle_exact_attempt(self):
        self.runtime_loss(False)

    def test_engine_unavailable_holds_until_positive_cessation_then_removal(self):
        self.runtime_loss(True)


class ProviderRecoveryAdmission(unittest.TestCase):
    """Real installed recovery with selected-provider terminal evidence."""
    command = DecisionCommandAdmission.command
    view = DecisionCommandAdmission.view

    def setUp(self):
        from tests.tools import test_provider_selection, test_native_handoffs
        from baton_v12.authority import Authority
        from tools import stage_execution, stopped_settlement
        from tests.job_manager import fixtures
        self.case = c = test_provider_selection.SelectedHandoffCase()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.JOB_ID = 'job-a'
        c.places = instance.layout(c.root)
        Path(c.places['stores']).mkdir(mode=0o700)
        os.rename(c.authority_path, c.places['authority_store'])
        c.authority_path = c.config['authority_store'] = c.places['authority_store']
        c.job_path, c.control_path = c.places['job_store'], c.places['control_store']
        Path(c.places['distro']).mkdir()
        Path(c.places['command']).write_text('fixture installed runtime\n')
        instance.publish(c.places['instance'], instance.emit(c.root, authority_uuid=c.config['authority_uuid'],
            identity={'fixture': True}, runtime=instance.manifest(c.places['distro']), now=1))
        instance.publish(c.places['install_inputs'], {'owner_participant': test_native_handoffs.OWNER})
        instance.publish(c.places['deployment'], c.composed_document(line_declared_base=c.base))
        with Authority.open(c.authority_path) as authority:
            authority.grant_capability(test_native_handoffs.OWNER, 'start-phase', scope=authority.project_work(c.work)['scope'])
        self.enterContext(mock.patch.object(stopped_settlement, '_composed', side_effect=lambda config, jobs, control:
            stage_execution.operations_from(config, jobs, control, engine_run=c.engine,
                credential_provider=lambda *_: c.secret, clock=lambda: fixtures.NOW, checkout=c.checkout)))
    def failure(self, message, kind):
        from baton_v12.job_manager import sweep
        from tests.job_manager import fixtures
        c = self.case
        c.reported = []
        c.terminal_changes = {'is_error': True, 'result': message}
        held = c.started()
        c.job, c.control, c.ops, attempt = held.job, held.control, held.composed, held.attempt_id
        original = type(c.engine).__call__
        def filtered(engine, argv, **kwargs):
            if argv[1] == 'ps' and (argv[-1] == '{{.ID}}' or any(str(word).startswith('name=') for word in argv)):
                return engine.answer(stdout='')
            return original(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(c.engine), '__call__', filtered))
        c.turn(c.control, 'implementation', attempt, c.mounted(c.ops, 'implementation', attempt),
               edits={'harness.py': "print('retained work')\n"})
        for _ in range(4):
            sweep(c.job, c.ops, now=fixtures.NOW)
        c.ops.close()
        row = self.view()
        self.assertIn(kind, json.dumps(row['causes']))
        commands = [one['command'] for one in row['next_actions'] if 'start-phase' in one['command']]
        self.assertEqual(len(commands), 1, row)
        for command in commands[0].split('; '):
            result = self.command(command)
        self.assertNotEqual(result['attempt_id'], attempt)

    def test_authentication_failure_names_real_cause_and_retries(self):
        # 038: an authentication fault is a provider failure of category
        # 'credential'; the real provider cause is shown with it.
        self.failure('Failed to authenticate: OAuth token revoked', 'Provider failure: credential (Failed to authenticate: OAuth token revoked)')

    def test_limit_failure_names_real_cause_and_retries(self):
        self.failure('Rate limit exceeded', 'Rate limit exceeded')
