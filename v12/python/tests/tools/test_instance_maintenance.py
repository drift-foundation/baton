"""02V: real SQLite stores and runtime owner, simulated process/provider boundary."""
from contextlib import closing
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from baton_v12.authority import Authority
from baton_v12.authority.catalog import _Owner
from baton_v12.integration.store import IntegrationStore
from baton_v12.job_manager import JobStore, admission_drain
from baton_v12.worker_manager import ControlStore
from tests.job_manager import fixtures
from tests.tools import test_runtime_upgrade
from tools import instance, instance_maintenance as maintenance, runtime_upgrade, stack, stack_command


class Fixture(test_runtime_upgrade.Fixture):
    def setUp(self):
        super().setUp()
        self.sentinel.unlink()
        authority = Authority.create(self.places['authority_store'], authority_uuid=self.authority_uuid)
        authority.create_work(fixtures.WORK_A, 'baton.impl', operation_id='create-work')
        authority.dispose()
        with JobStore.open(self.places['job_store'], authority_uuid=self.authority_uuid, incarnation='test', clock=lambda: fixtures.NOW) as jobs:
            fixtures.admitted_submit(jobs, fixtures.submission(jobs=[fixtures.job('job-a')]))
        ControlStore.open(self.places['control_store'], incarnation='test', clock=lambda: fixtures.NOW).close()
        IntegrationStore.open(self.places['integration_store'], incarnation='test', clock=lambda: fixtures.NOW).close()
        self.registry = self.root / 'private-credential-sources.json'
        self.registry.write_text('{"schema":"baton.user-credential-sources/1","sources":[]}')
        self.registry.chmod(0o600)
        for key in ('deployment', 'install_inputs'):
            Path(self.places[key]).write_text(json.dumps(dict(workers=[], credential_sources=str(self.registry), pool_generation='original')))
        for key in ('record', 'identity'):
            Path(self.places[key]).write_text('{}')
        self.selector = self.places['instance']
        self.calls = []
        self.spoken = []
        self.running = True
        self.pending = []
        self.owner = _Owner(self.authority_uuid, 'fixture.owner', 'principal:owner', 0, (self.destination,))

    @property
    def authority_uuid(self):
        return '0' * 31 + 'a'

    # 01L S6e: what each spelling means to the runtime that serves it.
    NEW = {('scheduler', 'drain'): ['manager', 'drain-admissions'], ('scheduler', 'resume'): ['manager', 'resume-admissions'],
           ('scheduler', 'drain-status'): ['manager', 'drain-status'], ('instance', 'start'): ['start'],
           ('instance', 'stop'): ['stop']}

    def command(self, command, operands):
        # THE RUNTIME'S OWN BYTES say which spelling it serves (the old stand-in
        # runtime is rc.1-shaped; the one installed from the new build serves
        # 01L S6e nouns). A command in the other spelling fails as it would.
        new = 'bytes of new' in Path(command).read_text()
        self.spoken.append((list(operands), new))
        if new:
            self.assertNotIn(operands[0], ('manager', 'start', 'stop'), 'the new runtime refuses ' + str(operands))
            if tuple(operands[:2]) in self.NEW:
                operands = self.NEW[tuple(operands[:2])] + list(operands[2:])
        else:
            self.assertNotIn(operands[0], ('scheduler', 'instance'), 'the rc.1 runtime refuses ' + str(operands))
        self.calls.append(list(operands))
        # 035: the new runtime (spelling 3) takes `--request-id`; the rc.1
        # runtime still takes `--operation-id` and would refuse the other.
        retry, other = ('--request-id', '--operation-id') if new else ('--operation-id', '--request-id')
        self.assertNotIn(other, operands, 'this runtime refuses ' + str(operands))
        if operands[0] == 'manager':
            with JobStore.open(self.places['job_store'], authority_uuid=self.authority_uuid, incarnation='test', clock=lambda: fixtures.NOW) as jobs:
                if operands[1] == 'drain-admissions':
                    result = admission_drain.drain_admissions(jobs, self.owner, instance_id=self.destination,
                        operation_id=operands[operands.index(retry) + 1], reason='forward runtime upgrade')
                elif operands[1] == 'resume-admissions':
                    result = admission_drain.resume_admissions(jobs, self.owner, instance_id=self.destination,
                        operation_id=operands[operands.index(retry) + 1],
                        epoch=int(operands[operands.index('--epoch') + 1]))
                else:
                    result = dict(drain=admission_drain.drain_state(jobs))
            return json.dumps(result)
        if operands[0] == 'status':
            return json.dumps(self.pending.pop(0) if self.pending else test_runtime_upgrade.quiet(None))
        if operands[0] in ('stop', 'start'):
            self.running = operands[0] == 'start'
            return ''
        self.fail(str(operands))

    def release(self, **options):
        # The built runtime says it serves the 01L S6e spelling; the installed
        # rc.1-shaped one recorded no such claim.
        with mock.patch('tools.job_status.read', test_runtime_upgrade.quiet), mock.patch('tools.bootstrap._identity_of', test_runtime_upgrade.new_said):
            self.said = io.StringIO()
            return maintenance.upgrade(self.selector, str(self.source), stream=self.said, command=self.command, **options)

    def snapshot(self, **options):
        return maintenance.snapshot(self.selector, stream=io.StringIO(), **options)


class OnlineSnapshot(Fixture):
    def test_running_wal_backup_is_standalone_and_copy_restorable(self):
        # An open connection keeps committed pages in WAL while the online
        # command copies. No stop is requested and no WAL sidecars are needed.
        with closing(sqlite3.connect(self.places['job_store'])) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute("INSERT INTO meta VALUES ('backup-test', 'committed-in-wal')")
            writer.commit()
            original_wal = Path(self.places['job_store'] + '-wal').read_bytes()
            snapshot = self.snapshot()
            self.assertTrue(self.running)
            self.assertFalse(self.calls)
            self.assertEqual(Path(self.places['job_store'] + '-wal').read_bytes(), original_wal)
            copy = self.root / 'restored.sqlite3'
            shutil.copy2(snapshot / 'db/jobs.sqlite3', copy)
            with closing(sqlite3.connect(copy)) as restored:
                self.assertEqual(restored.execute('PRAGMA integrity_check').fetchone(), ('ok',))
                self.assertEqual(restored.execute("SELECT value FROM meta WHERE key='backup-test'").fetchone(), ('committed-in-wal',))
            self.assertFalse(list(snapshot.rglob('*-wal')))
            self.assertFalse(list(snapshot.rglob('*-shm')))
        record = maintenance.verify_snapshot(self.selector, snapshot)
        self.assertEqual(record['commit'], 'a' * 40)
        self.assertEqual(record['identities']['jobs']['ids'], ['job-a'])
        self.assertEqual(record['identities']['work']['ids'], [fixtures.WORK_A])
        for key in maintenance.STORES:
            self.assertTrue((snapshot / 'db' / Path(self.places[key]).name).is_file())
        self.assertEqual((snapshot / 'credential-sources/0.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.registry.stat().st_mode & 0o777, 0o600)
        self.assertFalse((snapshot / 'repo').exists())
        self.assertFalse((snapshot / 'logs').exists())

    def test_concurrent_writers_refuse_publication_and_retry_keeps_a_common_cut(self):
        for key in maintenance.STORES:
            with closing(sqlite3.connect(self.places[key])) as connection:
                connection.execute('PRAGMA journal_mode=WAL')
                connection.execute("INSERT INTO meta VALUES ('snapshot-generation', 'before')")
                connection.commit()
        original = maintenance._backup
        wrote = []
        def backup(reader, destination):
            if not wrote:
                # No writer reservation or retained read transaction blocks
                # new commits. A changed source must refuse the whole capture.
                for key in maintenance.STORES:
                    with closing(sqlite3.connect(self.places[key], timeout=0)) as connection:
                        connection.execute("UPDATE meta SET value='after' WHERE key='snapshot-generation'")
                        connection.commit()
                    wrote.append(key)
            original(reader, destination)
        with mock.patch.object(maintenance, '_backup', side_effect=backup):
            target = self.root / 'snapshots' / 'concurrent-v1'
            with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'changed during capture; retry snapshot'):
                self.snapshot(output=target)
        self.assertFalse(target.exists())
        self.assertEqual(wrote, list(maintenance.STORES))
        snapshot = self.snapshot(output=target)
        for key in maintenance.STORES:
            with closing(sqlite3.connect(snapshot / 'db' / Path(self.places[key]).name)) as copy:
                self.assertEqual(dict(copy.execute('SELECT key,value FROM meta'))['snapshot-generation'], 'after')
            with closing(sqlite3.connect(self.places[key])) as live:
                self.assertEqual(dict(live.execute('SELECT key,value FROM meta'))['snapshot-generation'], 'after')

    def test_filesystem_and_cross_store_work_hold_no_source_transaction(self):
        readers = []
        original_read = maintenance._readonly
        original_copy = maintenance._copy
        original_digest = maintenance._digest
        def check():
            self.assertTrue(all(not reader.in_transaction for reader in readers))
        def reading(path):
            check()
            reader = original_read(path)
            if str(path) in [self.places[key] for key in maintenance.STORES]:
                readers.append(reader)
            return reader
        def copying(source, target):
            check()
            original_copy(source, target)
        def digest(path):
            check()
            return original_digest(path)
        with mock.patch.object(maintenance, '_readonly', side_effect=reading), \
             mock.patch.object(maintenance, '_copy', side_effect=copying), \
             mock.patch.object(maintenance, '_digest', side_effect=digest):
            self.snapshot()
        self.assertEqual(len(readers), 4)

    def test_replacing_a_store_during_capture_refuses_publication(self):
        original = maintenance._backup
        replaced = []
        def backup(reader, destination):
            original(reader, destination)
            if not replaced:
                source = Path(self.places['job_store'])
                replacement = source.with_suffix('.replacement')
                shutil.copy2(source, replacement)
                os.replace(replacement, source)
                replaced.append(source)
        target = self.root / 'snapshots' / 'replaced-v1'
        with mock.patch.object(maintenance, '_backup', side_effect=backup):
            with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'was replaced during capture; retry snapshot'):
                self.snapshot(output=target)
        self.assertFalse(target.exists())

    def test_exact_replay_and_foreign_snapshot_refusal(self):
        target = self.root / 'snapshots' / '20261213-v1'
        self.assertEqual(self.snapshot(output=target), self.snapshot(output=target))
        record = json.loads((target / 'snapshot.json').read_text())
        record['instance']['authority_uuid'] = 'f' * 32
        (target / 'snapshot.json').write_text(json.dumps(record))
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'another instance'):
            self.snapshot(output=target)

    def test_checksum_and_credential_mode_refusals(self):
        target = self.snapshot()
        (target / 'deployment.json').write_text('changed')
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'differs'):
            maintenance.verify_snapshot(self.selector, target)
        self.registry.chmod(0o644)
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'chmod 600'):
            self.snapshot()

    def test_store_link_outside_instance_refuses(self):
        path = Path(self.places['authority_store'])
        foreign = self.root / 'foreign.sqlite3'
        path.rename(foreign)
        path.symlink_to(foreign)
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'regular file'):
            self.snapshot()

    def test_interrupted_copy_publishes_nothing_and_releases_writers(self):
        target = self.root / 'snapshots' / 'interrupted-v1'
        with mock.patch.object(maintenance, '_copy', side_effect=OSError('interrupted copy')):
            with self.assertRaisesRegex(OSError, 'interrupted copy'):
                self.snapshot(output=target)
        self.assertFalse(target.exists())
        for key in maintenance.STORES:
            with closing(sqlite3.connect(self.places[key], timeout=0)) as connection:
                connection.execute('BEGIN IMMEDIATE')
        self.assertEqual(self.snapshot(output=target), target)

    def test_symlink_snapshot_and_incomplete_manifest_refuse(self):
        target = self.snapshot()
        link = target.parent / 'linked-snapshot'
        link.symlink_to(target)
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'symlink'):
            self.snapshot(output=link)
        record = json.loads((target / 'snapshot.json').read_text())
        del record['files']['db/control.sqlite3']
        (target / 'snapshot.json').write_text(json.dumps(record))
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'incomplete'):
            maintenance.verify_snapshot(self.selector, target)

    def test_optional_data_is_selected_explicitly_and_refuses_links(self):
        (Path(self.places['repository']) / 'kept').write_text('repository data')
        (Path(self.places['logs']) / 'log').write_text('log data')
        with mock.patch('tools.adapter_policy_upgrade.prior_status', return_value=test_runtime_upgrade.quiet(None)):
            target = self.snapshot(include_data=True)
            self.assertEqual((target / 'repo/kept').read_text(), 'repository data')
            self.assertEqual((target / 'logs/log').read_text(), 'log data')
            (Path(self.places['repository']) / 'link').symlink_to(self.registry)
            with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'symlink'):
                self.snapshot(include_data=True)

    def test_missing_snapshot_metadata_is_an_explicit_refusal(self):
        target = self.snapshot()
        record = json.loads((target / 'snapshot.json').read_text())
        del record['include_data']
        (target / 'snapshot.json').write_text(json.dumps(record))
        stream = io.StringIO()
        self.assertEqual(stack.main(['--instance', self.selector, 'snapshot', '--output', str(target)], stream=stream), 2)
        self.assertIn('manifest is incomplete', stream.getvalue())

    def test_installed_dispatch_reaches_snapshot_and_verify(self):
        self.assertIn('snapshot', stack_command.COMMANDS)
        target = self.root / 'snapshots' / 'cli-v1'
        stream = io.StringIO()
        self.assertEqual(stack.main(['--instance', self.selector, 'snapshot', '--output', str(target)], stream=stream), 0)
        self.assertEqual(stack.main(['--instance', self.selector, 'snapshot', '--verify', str(target)], stream=stream), 0)


class ForwardUpgrade(Fixture):
    def test_installed_upgrade_dispatch_and_invalid_wait(self):
        self.assertIn('upgrade', stack_command.COMMANDS)
        stream = io.StringIO()
        with mock.patch.object(maintenance, 'upgrade', return_value=0) as release:
            self.assertEqual(stack.main(['--instance', self.selector, 'upgrade', '--distro', str(self.source)], stream=stream), 0)
            self.assertEqual(release.call_args.args, (self.selector, str(self.source)))
            self.assertEqual(stack.main(['--instance', self.selector, 'upgrade', '--distro', str(self.source), '--wait-seconds', '-1'], stream=stream), 2)
            self.assertEqual(release.call_count, 1)

    def test_happy_path_preserves_identities_credentials_and_one_runtime_change(self):
        before = maintenance._ids(self.places)
        self.assertEqual(self.release(), 0)
        self.assertTrue(self.running)
        self.assertEqual(maintenance._ids(self.places), before)
        self.assertEqual(instance.read(self.selector)['runtime']['digest'], self.new['digest'])
        self.assertEqual(self.registry.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(Path(self.places['deployment']).read_text())['pool_generation'], 'original')
        self.assertEqual(self.release(), 0)
        self.assertEqual(sum(call[0] == 'stop' for call in self.calls), 1)
        self.assertEqual(sum(call[:2] == ['manager', 'drain-admissions'] for call in self.calls), 1)
        self.assertEqual(len((Path(self.destination) / runtime_upgrade.HISTORY).read_text().splitlines()), 1)
        with JobStore.open(self.places['job_store'], authority_uuid=self.authority_uuid, incarnation='test', clock=lambda: fixtures.NOW) as jobs:
            self.assertIsNotNone(admission_drain.drain_state(jobs)['open'])

    def test_01L_S6e_an_rc1_shaped_instance_drains_and_resumes_on_both_sides(self):
        # Owner RULINGS 2026-12-15: an rc.1-shaped instance (old justfile, old
        # runtime) upgraded to the new runtime: the drain runs on the old
        # runtime in its spelling, the post-upgrade drain check and the resume
        # on the new runtime in its spelling, and the justfile follows.
        import shlex
        from tools import bootstrap
        old_identity = instance.read(self.selector)['identity']
        Path(self.places['justfile']).write_text(bootstrap.deployed_justfile(self.places, old_identity))
        self.assertEqual(self.release(), 0)
        old = [operands for operands, new in self.spoken if not new]
        newer = [operands for operands, new in self.spoken if new]
        self.assertEqual([o[:2] for o in old if o[0] == 'manager'], [['manager', 'drain-status'], ['manager', 'drain-admissions']])
        self.assertIn('stop', [o[0] for o in old])
        self.assertEqual([o[:2] for o in newer], [['instance', 'start'], ['scheduler', 'drain-status']])
        with JobStore.open(self.places['job_store'], authority_uuid=self.authority_uuid, incarnation='test', clock=lambda: fixtures.NOW) as jobs:
            self.assertIsNotNone(admission_drain.drain_state(jobs)['open'])
        # The named resume is the new runtime's spelling, and it succeeds there.
        line = next(l for l in self.said.getvalue().splitlines() if l.startswith('Next: '))
        argv = shlex.split(line[len('Next: '):])
        self.assertEqual(argv[1:3], ['scheduler', 'resume'])
        argv[argv.index('--request-id') + 1] = 'owner-resume-1'
        self.command(argv[0], argv[1:])
        self.assertEqual(self.spoken[-1][1], True)
        with JobStore.open(self.places['job_store'], authority_uuid=self.authority_uuid, incarnation='test', clock=lambda: fixtures.NOW) as jobs:
            self.assertIsNone(admission_drain.drain_state(jobs)['open'])
        self.assertEqual(Path(self.places['justfile']).read_text(), bootstrap.deployed_justfile(self.places))

    def test_waits_for_positive_cessation_before_stopping(self):
        self.pending = [test_runtime_upgrade.document(test_runtime_upgrade.stage('implementation', 'running', runtime='running'))]
        sleeps = []
        self.assertEqual(self.release(sleep=lambda seconds: sleeps.append(seconds)), 0)
        self.assertEqual(len(sleeps), 1)
        self.assertLess(next(i for i, call in enumerate(self.calls) if call[0] == 'status'), next(i for i, call in enumerate(self.calls) if call[0] == 'stop'))

    def test_timeout_leaves_running_and_names_retry(self):
        self.pending = [test_runtime_upgrade.document(test_runtime_upgrade.stage('implementation', 'running', runtime='uncertain'))]
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'fix forward.*upgrade'):
            self.release(wait_seconds=0)
        self.assertTrue(self.running)
        self.assertFalse(any(call[0] == 'stop' for call in self.calls))
        self.assertEqual(self.release(), 0)

    def test_failed_conversion_leaves_original_runnable_and_retryable(self):
        from tools import job_store_conversion
        with mock.patch.object(maintenance, '_conversion_plan', return_value=[job_store_conversion]), \
             mock.patch.object(job_store_conversion, 'convert', side_effect=job_store_conversion.ConversionRefusal('conversion failed')):
            with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'conversion failed; fix forward.*upgrade'):
                self.release()
        # Drain is a legitimate pre-snapshot write. Compare with that snapshot,
        # not the pre-drain store, and reopen it with the old schema owner.
        record = json.loads((Path(self.destination) / 'upgrade.json').read_text())
        with closing(sqlite3.connect(self.places['job_store'])) as live, closing(sqlite3.connect(Path(record['snapshot']) / 'db/jobs.sqlite3')) as backup:
            self.assertEqual(list(live.iterdump()), list(backup.iterdump()))
        instance.verify(instance.read(self.selector))
        self.assertEqual(instance.read(self.selector)['runtime']['digest'], self.old['digest'])
        with JobStore.open(self.places['job_store'], authority_uuid=self.authority_uuid, incarnation='old', clock=lambda: fixtures.NOW):
            pass
        self.assertEqual(self.release(), 0)

    def test_interrupted_runtime_install_resumes_without_second_generation(self):
        original = runtime_upgrade.upgrade
        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError('lost reply after runtime installation')
        with mock.patch.object(runtime_upgrade, 'upgrade', side_effect=interrupted):
            with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'lost reply'):
                self.release()
        self.assertEqual(self.release(), 0)
        self.assertEqual(len((Path(self.destination) / runtime_upgrade.HISTORY).read_text().splitlines()), 1)
        self.assertEqual(sum(call[0] == 'stop' for call in self.calls), 1)

    def test_identity_loss_is_not_reported_as_success(self):
        original = maintenance._ids
        calls = []
        def identities(paths):
            value = original(paths)
            calls.append(value)
            if len(calls) > 1:
                value['jobs'] = dict(count=0, ids=[])
            return value
        with mock.patch.object(maintenance, '_ids', side_effect=identities):
            with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'identity sets or counts changed'):
                self.release()

    def test_failed_converter_can_be_superseded_by_repaired_forward_build(self):
        from tools import job_store_conversion
        with mock.patch.object(maintenance, '_conversion_plan', return_value=[job_store_conversion]), mock.patch.object(job_store_conversion, 'convert', side_effect=ValueError('broken converter')):
            with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'broken converter'):
                self.release()
        (self.source / '_internal/lib.so').write_text('repaired forward release')
        self.assertEqual(self.release(), 0)
        self.assertEqual(len(list(Path(self.destination).glob('upgrade-superseded-*.json'))), 1)
        self.assertEqual(sum(call[:2] == ['manager', 'drain-admissions'] for call in self.calls), 1)

    def test_unknown_journal_phase_cannot_report_success(self):
        self.release()
        path = Path(self.destination) / 'upgrade.json'
        record = json.loads(path.read_text())
        record['phase'] = 'unknown-phase'
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'unknown upgrade phase'):
            self.release()

    def test_runtime_uses_the_admitted_image_selection_when_input_file_changes(self):
        plan = self.root / 'images.json'
        wanted = dict(source=str(self.root), workers=[dict(worker='simulated-worker', from_image='sha256:' + '1' * 64,
                                                         image='sha256:' + '2' * 64, cli_build='1.2.3')])
        plan.write_text(json.dumps(wanted))
        original_command = self.command
        def command(program, operands):
            if operands[0] == 'status':
                plan.write_text(json.dumps(dict(wanted, source='/changed-after-admission')))
            return original_command(program, operands)
        self.command = command
        original = runtime_upgrade.upgrade
        selected = []
        def runtime(place, distro, *, stream, worker_images, prior_reader):
            selected.append(json.loads(Path(worker_images).read_text()))
            # The fixture has no provider workers; real image qualification
            # and generation publication have their existing gate coverage.
            return original(place, distro, stream=stream, prior_reader=prior_reader)
        with mock.patch.object(runtime_upgrade, 'upgrade', side_effect=runtime):
            self.assertEqual(self.release(worker_images=str(plan)), 0)
        self.assertEqual(selected, [wanted])

    def test_pending_upgrade_rejects_different_distro(self):
        self.pending = [test_runtime_upgrade.document(test_runtime_upgrade.stage('implementation', 'running', runtime='running'))]
        with self.assertRaises(maintenance.MaintenanceRefusal):
            self.release(wait_seconds=0)
        (self.source / '_internal/lib.so').write_text('different')
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'different upgrade is pending'):
            self.release()


class ConversionInUpgrade(unittest.TestCase):
    def setUp(self):
        from tests.tools import test_job_store_conversion
        self.fixture = test_job_store_conversion.Fixture()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        case = self.fixture
        self.places = case.places
        authority = Authority.create(self.places['authority_store'], authority_uuid=fixtures.UUID)
        for index, work in enumerate((fixtures.WORK_A, fixtures.WORK_B, fixtures.WORK_C)):
            authority.create_work(work, 'baton.impl', operation_id='work-' + str(index))
        authority.dispose()
        IntegrationStore.open(self.places['integration_store'], incarnation='conversion-test', clock=lambda: fixtures.NOW).close()
        for key in ('deployment', 'install_inputs'):
            Path(self.places[key]).write_text(json.dumps(dict(workers=[])))
        for key in ('record', 'identity'):
            Path(self.places[key]).write_text('{}')
        self.source = case.root / 'new-distro'
        self.source.mkdir()
        (self.source / 'baton-v12-stack').write_text('new fixture build')
        self.starts = 0

    def command(self, _program, operands):
        # Simulate the OLD engine's retained complete status, which the NEW
        # reader correctly cannot obtain from a schema-18 store. The converter
        # and all copy/verify/cutover/runtime publication steps remain real.
        if operands[:2] == ['manager', 'drain-status']:
            return json.dumps(dict(drain=dict(open=dict(epoch=1))))
        if operands[0] == 'status':
            return json.dumps(self.fixture.settled_document)
        if operands[0] == 'start':
            with JobStore.open(self.places['job_store'], authority_uuid=fixtures.UUID, incarnation='new', clock=lambda: fixtures.NOW):
                self.starts += 1
        return ''

    def release(self):
        from tests.tools import test_job_store_conversion
        with mock.patch('tools.job_status.read', test_job_store_conversion.reader), mock.patch('tools.bootstrap._identity_of', test_runtime_upgrade.said):
            return maintenance.upgrade(self.places['instance'], str(self.source), stream=io.StringIO(), command=self.command)

    def test_real_schema_conversion_precedes_runtime_and_preserves_every_id(self):
        before = maintenance._ids(self.places)
        self.assertEqual(self.release(), 0)
        self.assertEqual(maintenance._ids(self.places), before)
        self.assertEqual(self.starts, 1)
        with closing(sqlite3.connect(self.places['job_store'])) as connection:
            self.assertEqual(dict(connection.execute('SELECT key,value FROM meta'))['schema_version'], '19')
        self.assertEqual(self.release(), 0)
        self.assertEqual(self.starts, 1)

    def strand_run_store_wal(self):
        """Job 04V: a clean stop left committed rows only in the Run store's WAL."""
        from tests.tools import test_job_store_conversion
        from tools import job_store_conversion
        case = self.fixture
        with closing(sqlite3.connect(case.store_path)) as connection:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(operations)")]
        copied = ", ".join("'other-wal'" if name == "operation_id" else '"' + name + '"' for name in columns)
        stamp = job_store_conversion._instant(case.settled_document['observed_at'])
        test_job_store_conversion.strand_in_wal(case, case.store_path, "INSERT INTO operations SELECT " + copied + " FROM operations WHERE operation_id = 'other-1'", at=stamp - 30)
        return {name: Path(case.store_path + name).read_bytes() for name in ('', '-wal')}

    def carried(self):
        with closing(sqlite3.connect(self.places['job_store'])) as connection:
            return connection.execute("SELECT kind FROM operations WHERE operation_id = 'other-wal'").fetchall()

    def test_upgrade_folds_a_run_store_wal_when_no_process_holds_it(self):
        # The shared conversion Fixture's simulated lock table: no lock on the store.
        self.strand_run_store_wal()
        self.assertEqual(self.release(), 0)
        self.assertEqual(self.starts, 1)
        self.assertEqual(self.carried(), [('sample',)])

    def test_upgrade_refuses_while_a_process_holds_a_lock_on_the_run_store(self):
        before = self.strand_run_store_wal()
        self.fixture.lock(self.places['job_store'] + '-wal', pid=1)
        with self.assertRaises(maintenance.MaintenanceRefusal) as raised:
            self.release()
        said = str(raised.exception)
        for text in ("is open by pid 1 (", "stop it", "Nothing was changed", "fix forward", "upgrade --instance " + self.places['instance']):
            self.assertIn(text, said)
        self.assertNotIn("admin run-store", said)
        self.assertEqual({name: Path(self.places['job_store'] + name).read_bytes() for name in ('', '-wal')}, before)
        self.assertEqual(self.starts, 0)
        self.assertFalse(Path(self.places['job_store'] + '.schema-18').exists())
        self.fixture.locks.write_text('')
        self.assertEqual(self.release(), 0)
        self.assertEqual(self.starts, 1)
        self.assertEqual(self.carried(), [('sample',)])

    def test_upgrade_refuses_when_the_lock_table_cannot_be_read(self):
        before = self.strand_run_store_wal()
        os.chmod(self.fixture.locks, 0)
        self.addCleanup(os.chmod, self.fixture.locks, 0o600)
        with self.assertRaises(maintenance.MaintenanceRefusal) as raised:
            self.release()
        said = str(raised.exception)
        for text in (str(self.fixture.locks) + " cannot be read", "root's included", "Nothing was changed", "upgrade --instance " + self.places['instance']):
            self.assertIn(text, said)
        self.assertEqual({name: Path(self.places['job_store'] + name).read_bytes() for name in ('', '-wal')}, before)
        self.assertEqual(self.starts, 0)

    def test_actual_invalid_source_refuses_before_cutover_and_keeps_old_bytes(self):
        with closing(sqlite3.connect(self.places['job_store'])) as connection:
            connection.execute('CREATE TABLE unexpected(value TEXT)')
            connection.commit()
        from tools import job_store_conversion
        stamp = job_store_conversion._instant(self.fixture.settled_document['observed_at'])
        os.utime(self.places['job_store'], (stamp - 60, stamp - 60))
        before = Path(self.places['job_store']).read_bytes()
        with self.assertRaisesRegex(maintenance.MaintenanceRefusal, 'fix forward'):
            self.release()
        self.assertEqual(Path(self.places['job_store']).read_bytes(), before)
        self.assertEqual(self.starts, 0)
        self.assertFalse(Path(self.places['job_store'] + '.schema-18').exists())
        instance.verify(instance.read(self.places['instance']))
