"""Work 024: fake providers, real verification children, sealed results and views."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from baton_v12 import worker_response
from baton_v12.worker_manager import attempt_logs, failure_cause, launch, model_attribution, review_response
from tests.manager import test_claude_agent as adapter
from tests.manager import test_attempt_failure_cause as sealed
from tests.manager import test_attempt_logs as log_fixture
from tests.tools import test_job_observation as observation
from tests.tools import test_job_tui as tui

import claude_agent
import baton_worker
import worker_inbox
import attempt_log_format


class FailureCause(adapter.LineCase):
    def setUp(self):
        super().setUp()
        # These private descriptor-layout fixtures have no selected topology.
        # Never inherit the containing worker image's marker or Job selection.
        self.enterContext(mock.patch.object(claude_agent.ClaudeAgent, 'LAYOUT_DOCUMENT',
                                            os.path.join(self.home, 'no-layout-selection')))
        self.enterContext(mock.patch.object(claude_agent.ClaudeAgent, 'LAYOUT_MARKER',
                                            os.path.join(self.home, 'no-layout-marker')))
        # Exercise explicit enablement while full compatibility acceptance is pending.
        self.enterContext(mock.patch.dict(os.environ, {claude_agent.VERIFICATION_ISOLATION_VARIABLE: 'landlock'}))
        self.logs = Path(self.home, 'logs')
        self.logs.mkdir()
        owner = log_fixture.LogRoom()
        owner.setUp()
        self.addCleanup(owner.doCleanups)
        self.delivery = attempt_logs.materialize(str(self.logs), attempt_id=sealed.ATTEMPT, workspace_group=owner.group)
        self.enterContext(mock.patch.dict(os.environ, {claude_agent.ROOM_VARIABLE: self.delivery.log_root}))
        self.command = Path(self.home, 'command')
        self.command.mkdir()
        (self.command / '.inbox.json').write_text(json.dumps({'attempt_id': sealed.ATTEMPT}))
        (self.command / '.fault-slots.json').write_text(json.dumps({'attempt_id': sealed.ATTEMPT, 'slots': ['fixture']}))
        Path(self.credentials, 'fixture').write_text(json.dumps({'token': 'opaque-fixture-credential-value'}))
        self.enterContext(mock.patch.object(baton_worker, '_CREDENTIAL_ROOT', self.credentials))
        self.enterContext(worker_inbox.channel(str(self.command), str(self.command)))
        self.task_doc = dict(adapter.LINE_TASK, declared_base=self.base, verification=[sys.executable, 'harness.py'])
        self.task(self.task_doc)

    def run_turn(self, code, *, missing=False, timeout=False, unable=None):
        if missing:
            self.task_doc['verification'] = ['definitely-no-such-verifier-024']
            self.task(self.task_doc)
        fake = self.provider(edits={'harness.py': code})
        def run(argv, **options):
            if argv[0] == "git":
                return subprocess.run(argv, env=self.environment(), **options)
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                result = fake(argv, **options)
                if unable:
                    Path(claude_agent.worker_response.PATH).write_text(json.dumps(dict(
                        schema=worker_response.SCHEMA, outcome='unable', body=unable, attachments=[])))
                return result
            return subprocess.run(argv, **options)
        agent = claude_agent.ClaudeAgent(run=run, home=self.scratch)
        if timeout:
            self.enterContext(mock.patch.object(agent, '_bound', return_value=1))
        answered = agent.work({'contract': 'the frozen task'}, list(adapter.DECLARED))
        self.assertEqual(answered['disposition'], 'unable')
        return self.result()

    def surfaces(self, record, expected):
        # Freeze the bytes the adapter actually wrote through the real manager.
        holder = sealed.TheWorkerDeclaredAxisIsComposedFromSEALEDEVIDENCE()
        holder.setUp()
        self.addCleanup(holder.doCleanups)
        holder.freeze(holder.candidate(json.dumps(record).encode()))
        diagnostic = holder.composed()
        line = failure_cause.decode(diagnostic['worker_declaration']['failure_cause'])[1]
        self.assertIsNotNone(line, record)
        self.assertIn(expected, line)
        self.assertEqual(line, failure_cause.retained_cause_of(holder.store, sealed.ATTEMPT))
        doc = observation.document()
        stage = doc['jobs'][0]['stages'][0]
        stage.update(state='exceptional', attempt_id=sealed.ATTEMPT, attempt_diagnostics=diagnostic,
                     episodes=[{'episode': 1, 'attempt_id': sealed.ATTEMPT}],
                     allocation={'episode': 1, 'assignment_id': sealed.ATTEMPT})
        # JSON round trip represents publisher bytes, not an invented display cause.
        doc = json.loads(json.dumps(doc))
        self.assertIn(expected, json.dumps(doc))
        for rendered in observation.views(doc):
            self.assertIn(expected, rendered)
            self.assertNotIn('its verification command and a failing test ID are not recorded', rendered)
        screen = tui.Case()
        self.addCleanup(screen.doCleanups)
        session = screen.session(doc)
        tui.read(session)
        session.key('open')
        self.assertIn(expected, screen.text(session, rows=80, columns=500))
        with mock.patch.object(review_response.review_cycles, 'checkpoint_of', return_value={'writer_id': 'writer'}), \
                mock.patch.object(review_response.review_cycles, 'writer_of', return_value={'runtime_attempt_id': sealed.ATTEMPT}):
            files = review_response.files_for(holder.store, 'checkpoint')
        self.assertEqual(json.loads(files[review_response.DOCUMENT])['failure_cause'], line)
        return line

    def test_missing_executable_has_specific_cause_everywhere(self):
        record = self.run_turn("print('changed')\n", missing=True)
        cause = record['verification']['cause']
        self.assertEqual(cause['category'], 'dependency/tooling')
        self.assertIn('FileNotFoundError', cause['reason'])
        self.assertIn('definitely-no-such-verifier-024', cause['step'])
        self.surfaces(record, 'FileNotFoundError')

    def test_failed_test_retains_id_and_redacted_tails_everywhere(self):
        code = '''import unittest, sys
print('Authorization: Bearer sk-fixture-token')
print('opaque-fixture-credential-value')
class Check(unittest.TestCase):
    def test_expected_behavior(self):
        self.assertEqual(1, 2)
unittest.main()
'''
        record = self.run_turn(code)
        details = record['verification']
        self.assertEqual(details['status'], 1)
        self.assertEqual(details['cause']['category'], 'test-failure')
        self.assertIn('test_expected_behavior', details['cause']['test_ids'][0])
        self.assertIn('AssertionError', details['stderr_tail'])
        self.assertIn('[redacted]', details['stdout_tail'])
        self.assertNotIn('sk-fixture-token', json.dumps(record))
        self.assertNotIn('opaque-fixture-credential-value', json.dumps(record))
        self.surfaces(record, 'test_expected_behavior')
        # Settlement destroys launch exchange only; its sibling raw log room survives.
        launch_root = Path(self.home, 'attempt-launch')
        launch_root.mkdir()
        (launch_root / 'launch.json').write_text('{}')
        self.assertTrue(launch.discard(str(launch_root)))
        self.assertIn('AssertionError', attempt_logs.read(self.delivery, 'verification.stderr')['text'])
        with mock.patch.object(model_attribution, 'selection_of', return_value={'logs_root': str(self.logs)}):
            self.assertIn('raw logs partly readable', failure_cause.raw_logs_of(None, sealed.ATTEMPT))
            shutil.rmtree(self.delivery.log_root)
            line = failure_cause.raw_logs_of(None, sealed.ATTEMPT)
            self.assertIn('FileNotFoundError', line)
            self.assertIn('--logs ' + str(self.logs), line)

    def test_timeout_is_distinct_from_a_test_failure(self):
        record = self.run_turn("import time\nprint('started verification', flush=True)\ntime.sleep(5)\n", timeout=True)
        self.assertIsNone(record['verification']['status'])
        self.assertEqual(record['verification']['cause']['category'], 'environment/resource')
        self.assertIn('started verification', record['verification']['stdout_tail'])
        self.surfaces(record, 'verification timed out after 1s')
        self.assertEqual(attempt_logs.capture_state(self.delivery, 'verification.stdout')['state'], 'partial')

    def test_denied_read_names_enforced_boundary_everywhere(self):
        denied = Path(self.home, 'outside-verification-roots')
        denied.write_text('not a credential')
        # Readable without isolation, denied by the real child boundary.
        self.assertEqual(denied.read_text(), 'not a credential')
        record = self.run_turn(f'from pathlib import Path\nPath({str(denied)!r}).read_text()\n')
        details = record['verification']
        self.assertEqual(details['cause']['category'], 'environment/resource')
        self.assertIn('PermissionError', details['stderr_tail'])
        self.surfaces(record, 'Linux Landlock read isolation: permission denied')

    def test_gate_preserves_tmpdir_under_real_boundary(self):
        repo = Path(__file__).resolve().parents[4]
        agent = claude_agent.ClaudeAgent(run=subprocess.run)
        environment = {'PATH': os.path.dirname(sys.executable) + os.pathsep + '/usr/bin:/bin',
                       'TMPDIR': str(self.command), 'HOME': str(self.command)}
        # This real gate has both the shell fallback and a Python temporary
        # directory. /scratch itself is deliberately absent from the allowlist.
        status = agent._ran(['sh', 'v12/python/verify-tui-refresh.sh'], cwd=repo, seconds=120, env=environment)
        self.assertEqual(status, 0, agent._verification_tails)
        self.assertIn('-> OK', agent._verification_tails['stdout_tail'])
        self.assertEqual(agent._verification_isolation, 'enforced: Linux Landlock read allowlist')

    def test_pty_and_disk_probe_in_verifier_and_descendant(self):
        repo = Path(__file__).resolve().parents[4]
        agent = claude_agent.ClaudeAgent(run=subprocess.run)
        environment = {'PATH': os.path.dirname(sys.executable) + os.pathsep + '/usr/bin:/bin',
                       'TMPDIR': str(self.command), 'HOME': str(self.command),
                       'PYTHONPATH': os.pathsep.join((str(repo / 'v12/python'), str(repo / 'v12/python/src')))}
        probe = """import os, pty
from pathlib import Path
from baton_v12.worker_manager import workspaces, source_boundary
from tests.tools.test_stack import _disk_root_outside_the_checkout
# Landlock REFER must permit ordinary fixture moves and hard links.
import tempfile
with tempfile.TemporaryDirectory() as room:
    a, b = Path(room, 'a'), Path(room, 'b')
    a.mkdir(); b.mkdir()
    Path(a, 'original').write_text('fixture')
    os.rename(a / 'original', b / 'moved')
    os.link(b / 'moved', a / 'linked')
    assert Path(a, 'linked').read_text() == 'fixture'
master, slave = pty.openpty()
try:
    os.write(slave, b'pty-ready\\n')
    assert b'pty-ready' in os.read(master, 128)
finally:
    os.close(master)
    os.close(slave)
root = _disk_root_outside_the_checkout()
assert source_boundary.filesystem_of(root) not in source_boundary.MEMORY_FILESYSTEMS
assert workspaces.mount_table()
for forbidden in ('/proc/self/environ', '/proc/self/mountinfo', '/proc/1/environ'):
    try: Path(forbidden).read_bytes()
    except PermissionError: pass
    else: raise AssertionError('general process access was granted')
print('pty and disk probe passed')
"""
        code = probe + f"\nimport subprocess, sys\nsubprocess.run([sys.executable, '-c', {probe!r}], check=True)\n"
        self.assertEqual(agent._ran([sys.executable, '-c', code], cwd=repo, seconds=30, env=environment), 0,
                         agent._verification_tails)
        self.assertEqual(agent._verification_tails['stdout_tail'].count('pty and disk probe passed'), 2)

    def test_ancestor_pinning_needs_no_directory_listing(self):
        repo = Path(__file__).resolve().parents[4]
        agent = claude_agent.ClaudeAgent(run=subprocess.run)
        environment = {'PATH': os.path.dirname(sys.executable) + os.pathsep + '/usr/bin:/bin',
                       'TMPDIR': str(self.command), 'HOME': str(self.command),
                       'PYTHONPATH': os.pathsep.join((str(repo / 'v12/python'), str(repo / 'v12/python/src'), str(repo / 'v12/worker'), str(repo / 'v12/python/src/baton_v12')))}
        code = """import os, tempfile
from pathlib import Path
from baton_v12.contracts import digest_of_bytes, ContractRefusal
from tools import integration_bundle
import integration_contract, reconciliation_task, claude_agent
import multiprocessing
lock = multiprocessing.get_context("fork").Lock()
with lock: pass
from baton_v12.provider_policy import home
from baton_v12.worker_manager import provider_home, context_delivery, review_response, answered_recovery, workspaces
with tempfile.TemporaryDirectory() as room:
    target = str(Path(room, 'private'))
    with provider_home._directory(target, create=True) as fd:
        assert os.fstat(fd).st_ino == os.stat(target).st_ino
    assert home.checked_home(target) == target
    held = integration_bundle._held_directory(target, 'fixture')
    assert os.listdir(held) == []
    os.close(held)
    assert answered_recovery.prospective_regions(target)
    held, pins = context_delivery._open_absolute(target)
    os.close(held)
    assert pins[-1] == [os.stat(target).st_dev, os.stat(target).st_ino]
    for fd in (integration_contract.open_bundle_root(target), reconciliation_task._directory(target, 'fixture')):
        assert os.listdir(fd) == []
        os.close(fd)
    claude_agent.CONTEXT_ROOT = target
    fd = claude_agent.ClaudeAgent()._context_open()
    os.close(fd)
    path = Path(target, 'evidence')
    path.write_bytes(b'fixture')
    assert home._file_identity(str(path)) == (path.stat().st_dev, path.stat().st_ino)
    record = dict(locator=path.as_uri(), bytes=7, content_digest=digest_of_bytes(b'fixture'))
    assert review_response._read(record, 100) == b'fixture'
original = os.environ['BATON_VERIFICATION_MOUNTINFO']
try:
    os.environ['BATON_VERIFICATION_MOUNTINFO'] = '/etc/passwd'
    try: workspaces.mount_table()
    except ContractRefusal: pass
    else: raise AssertionError('an arbitrary mount-table substitute was accepted')
finally:
    os.environ['BATON_VERIFICATION_MOUNTINFO'] = original
try: os.listdir('/')
except PermissionError: pass
else: raise AssertionError('root listing was granted')
print('ancestor pinning passed without directory-listing access')
"""
        self.assertEqual(agent._ran([sys.executable, '-c', code], cwd=repo, seconds=30, env=environment), 0,
                         agent._verification_tails)

    def test_field_tmpfs_environment_can_use_private_disk_scratch(self):
        import verification_isolation
        from tests.manager import disk_roots
        repo = Path(__file__).resolve().parents[4]
        # Model the image's separate disk scratch with a real external disk
        # directory, so host tests need not create the fixed /scratch mount.
        # HOME/TMPDIR stay separate; no mount or credential access is mocked.
        with tempfile.TemporaryDirectory(dir=disk_roots.disk_backed_root()) as disk, tempfile.TemporaryDirectory(dir='/tmp') as room:
            self.enterContext(mock.patch.object(verification_isolation, '_DISK_SCRATCH', disk))
            home = Path(room, 'home'); home.mkdir()
            secret = Path(room, 'secret'); secret.write_text('fixture-secret')
            env = {'PATH': '/usr/bin:/bin', 'HOME': str(home), 'TMPDIR': str(home),
                   'PYTHONPATH': os.pathsep.join((str(repo / 'v12/python'), str(repo / 'v12/python/src')))}
            code = """import os, subprocess, tempfile
from pathlib import Path
from tests.tools.test_stack import _disk_root_outside_the_checkout
from baton_v12.worker_manager.source_boundary import filesystem_of, MEMORY_FILESYSTEMS
os.environ['BATON_V12_STACK_TEST_ROOT'] = SCRATCH
root = _disk_root_outside_the_checkout()
assert filesystem_of(root) not in MEMORY_FILESYSTEMS
with tempfile.TemporaryDirectory(dir=root) as place:
    program = Path(place, 'probe')
    program.write_text('#!/bin/sh\\nprintf disk-ready\\n')
    program.chmod(0o700)
    assert subprocess.check_output([str(program)]) == b'disk-ready'
try: Path(SECRET).read_bytes()
except PermissionError: pass
else: raise AssertionError('credential read permitted')
""".replace('SECRET', repr(str(secret))).replace('SCRATCH', repr(disk))
            forbidden = [str(secret), '/run/baton/credentials', '/run/baton/provider-home']
            def run(script, protected):
                boundary = verification_isolation.Boundary(cwd=repo, environment=env, pass_fds=(), forbidden=protected)
                try:
                    env[verification_isolation.MOUNTINFO_VARIABLE] = boundary.mountinfo
                    return subprocess.run([sys.executable, '-B', '-c', script], cwd=repo, env=env,
                        pass_fds=(boundary.fd,), preexec_fn=boundary.enter, capture_output=True, timeout=30)
                finally:
                    boundary.close()
            result = run(code, forbidden)
            self.assertEqual(result.returncode, 0, result.stderr)
            # A selected provider home beneath disk scratch removes that
            # optional grant; it never turns the whole parent into a read root.
            protected = Path(disk, 'provider-home'); protected.mkdir()
            (protected / 'credential').write_text('fixture-provider-secret')
            denied = f"import os\ntry: os.listdir({disk!r})\nexcept PermissionError: pass\nelse: raise AssertionError('protected scratch was granted')\n"
            result = run(denied, forbidden + [str(protected)])
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_provider_unable_keeps_its_structured_reason(self):
        record = self.run_turn("print('changed')\n", unable=dict(category='dependency/tooling',
            reason='required fixture package is absent', step='python -m fixture_tests', test_ids=['tests.example.case']))
        self.assertIsNone(record['verification'])
        self.surfaces(record, 'required fixture package is absent')

    def test_tail_bound_and_next_invocation_do_not_reuse_old_bytes(self):
        agent = claude_agent.ClaudeAgent(run=subprocess.run)
        first = [sys.executable, '-c', "print('old-marker'); print('x' * 70000); print('token=sk-hidden'); print('new-marker')"]
        agent._ran(first, cwd=self.command, seconds=5, env={})
        tail = agent._verification_tails['stdout_tail']
        self.assertLessEqual(len(tail.encode()), 4096)
        self.assertNotIn('old-marker', tail)
        self.assertNotIn('sk-hidden', tail)
        self.assertIn('new-marker', tail)
        agent._ran([sys.executable, '-c', "print('next invocation')"], cwd=self.command, seconds=5, env={})
        self.assertEqual(agent._verification_tails['stdout_tail'], 'next invocation')

    def test_unreadable_registered_credential_suppresses_output(self):
        Path(self.credentials, 'fixture').unlink()
        agent = claude_agent.ClaudeAgent(run=subprocess.run)
        agent._ran([sys.executable, '-c', "print('opaque-fixture-credential-value')"], cwd=self.command, seconds=5, env={})
        self.assertEqual(agent._verification_tails['stdout_tail'], '[redacted]')


    def test_verifier_cannot_read_credentials_or_parent_process(self):
        credential = str(Path(self.credentials, 'fixture'))
        link = self.command / 'credential-alias'
        link.symlink_to(credential)
        code = f'''import os, pathlib, subprocess, sys
paths = {[credential, str(link)]!r}
paths += [f'/proc/{{os.getppid()}}/environ', '/proc/self/root' + paths[0]]
for path in paths:
    try:
        pathlib.Path(path).read_bytes()
    except PermissionError:
        print('denied credential/process read')
    else:
        raise AssertionError('credential boundary allowed a read')
# REFER must not let a verifier move or link a credential into a readable root.
for operation in (os.link, os.rename):
    try: operation(paths[0], 'stolen-credential')
    except OSError: pass
    else: raise AssertionError('credential relinking was permitted')
probe = subprocess.run([sys.executable, '-c', 'open(' + repr(paths[0]) + ').read()'], capture_output=True)
assert probe.returncode != 0
assert b'PermissionError' in probe.stderr
assert 'opaque-fixture-credential-value' not in str(dict(os.environ))
print('credential isolation proved for verifier and descendant')
sys.exit(1)
'''
        record = self.run_turn(code)
        details = record['verification']
        self.assertIn('isolation proved for verifier and descendant', details['stdout_tail'])
        self.assertNotIn('AssertionError', details['stderr_tail'])
        self.assertEqual(details['isolation'], 'enforced: Linux Landlock read allowlist')
        self.assertNotIn('opaque-fixture-credential-value', json.dumps(details))

    def test_isolation_remains_opt_in_until_compatibility_is_complete(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(claude_agent.VERIFICATION_ISOLATION_VARIABLE, None)
            self.assertFalse(claude_agent.verification_isolation_enabled())
            for value in ('off', '', 'typo'):
                os.environ[claude_agent.VERIFICATION_ISOLATION_VARIABLE] = value
                self.assertFalse(claude_agent.verification_isolation_enabled())
            os.environ[claude_agent.VERIFICATION_ISOLATION_VARIABLE] = 'landlock'
            self.assertTrue(claude_agent.verification_isolation_enabled())

    def test_explicit_isolation_opt_out_withholds_output_but_names_the_cause(self):
        # With explicit opt-out the verifier could read
        # credentials, so no tail is retained; the failure is still explained.
        with mock.patch.dict(os.environ):
            os.environ[claude_agent.VERIFICATION_ISOLATION_VARIABLE] = 'off'
            self.assertFalse(claude_agent.verification_isolation_enabled())
            record = self.run_turn('import sys\nprint("SECRET-SHAPED-OUTPUT")\nsys.exit(3)\n')
        details = json.dumps(record)
        self.assertNotIn('SECRET-SHAPED-OUTPUT', details)
        self.assertIn('off: isolation not enabled; output withheld', details)
        self.assertIn('exited 3', details)

    def test_unavailable_isolation_refuses_without_running_task(self):
        import verification_isolation
        with mock.patch.object(verification_isolation, 'Boundary', side_effect=verification_isolation.IsolationError('verification requires Linux Landlock')):
            record = self.run_turn("print('must not execute')\n")
        details = record['verification']
        self.assertIsNone(details['status'])
        self.assertEqual(details['stdout_tail'], '')
        self.assertEqual(details['stderr_tail'], '')
        self.surfaces(record, 'verification requires Linux Landlock')

    def test_failed_enforcement_and_overlapping_root_never_run_task(self):
        import verification_isolation
        agent = claude_agent.ClaudeAgent(run=subprocess.run)
        with mock.patch.object(verification_isolation.Boundary, 'enter', side_effect=OSError('refused')):
            with self.assertRaises(verification_isolation.IsolationError):
                agent._ran([sys.executable, '-c', "print('must not execute')"], cwd=self.command, seconds=5, env={})
        self.assertEqual(agent._verification_tails, {})
        with self.assertRaisesRegex(verification_isolation.IsolationError, 'overlaps'):
            agent._ran([sys.executable, '-c', "print('must not execute')"], cwd=self.home, seconds=5, env={})
        self.assertEqual(agent._verification_tails, {})

    def test_selected_provider_home_never_becomes_verifier_home(self):
        # Real environment composition, descriptor pinning and Landlock child;
        # only the provider selection/home mount is a deterministic fixture.
        for provider in ('claude', 'codex'):
            with self.subTest(provider=provider):
                scratch = Path(self.scratch, provider)
                scratch.mkdir(mode=0o700)
                retained = Path(self.home, provider + '-retained')
                retained.mkdir(mode=0o700)
                secret = retained / 'credential'
                secret.write_text('fixture-provider-secret')
                policy = {'CODEX_HOME': 'selected'} if provider == 'codex' else {}
                agent = claude_agent.ClaudeAgent()
                selected = {'contract': {'adapter': {'environment_policy': policy}}}
                with mock.patch.object(agent, '_provider_selection', return_value=selected), mock.patch.object(
                        agent, '_retained_home', return_value=str(retained)), mock.patch.object(
                        agent, '_prepared_home', return_value=str(retained)):
                    environments = agent._child_environments(str(scratch))
                    self.assertEqual(environments['provider']['HOME'], str(retained))
                    self.assertEqual('CODEX_HOME' in environments['provider'], provider == 'codex')
                    self.assertNotIn('CODEX_HOME', environments['verification'])
                    self.assertEqual(environments['verification']['HOME'], str(scratch / claude_agent.VERIFICATION_HOME))
                    environment, directories = agent._pinned_environment(str(scratch), environments['verification'])
                    try:
                        script = ("import os; from pathlib import Path\n"
                                  "Path(os.environ['HOME'], 'ok').write_text('ok')\n"
                                  f"try: open({str(secret)!r}).read()\n"
                                  "except PermissionError: pass\n"
                                  "else: raise AssertionError('provider home readable')")
                        self.assertEqual(agent._ran([sys.executable, '-c', script], cwd=self.command, seconds=10,
                                                    env=environment, pass_fds=tuple(fd for _, fd in directories)), 0)
                    finally:
                        for _, fd in directories:
                            os.close(fd)

    def test_missing_working_directory_is_a_launch_failure(self):
        agent = claude_agent.ClaudeAgent()
        with self.assertRaises(FileNotFoundError):
            agent._ran([sys.executable, '-c', "raise AssertionError('must not run')"],
                       cwd=str(self.command / 'absent'), seconds=5, env={})
        self.assertEqual(agent._verification_tails, {})

    def test_verifier_refuses_inherited_secret_environment(self):
        import verification_isolation
        agent = claude_agent.ClaudeAgent(run=subprocess.run)
        with self.assertRaisesRegex(verification_isolation.IsolationError, 'undeclared keys'):
            agent._ran([sys.executable, '-c', "print('must not execute')"], cwd=self.command, seconds=5, env={'TOKEN': 'opaque-fixture-credential-value'})
        self.assertEqual(agent._verification_tails, {})


class ResponseContract(unittest.TestCase):
    def test_new_unable_requires_category_reason_step_and_ids(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, 'response.json')
            body = dict(category='test-failure', reason='assertion failed', step='python -m unittest', test_ids=['tests.example.case'])
            envelope = dict(schema=worker_response.SCHEMA, outcome='unable', body=body, attachments=[])
            path.write_text(json.dumps(envelope))
            self.assertEqual(worker_response.collect(root, ('proposal',))[0]['body'], body)
            checked = subprocess.run([sys.executable, worker_response.__file__, '--check', 'proposal', '--root', root], capture_output=True, text=True, timeout=10)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertIn('VALID: unable', checked.stdout)
            for key in body:
                with self.subTest(missing=key):
                    path.write_text(json.dumps(dict(envelope, body={k: v for k, v in body.items() if k != key})))
                    with self.assertRaisesRegex(worker_response.Refusal, 'unable requires'):
                        worker_response.collect(root, ('proposal',))
            for changes in ({'category': 'unknown'}, {'reason': 'two\nlines'}, {'test_ids': ['x'] * 21}):
                path.write_text(json.dumps(dict(envelope, body=dict(body, **changes))))
                with self.assertRaises(worker_response.Refusal):
                    worker_response.collect(root, ('proposal',))

    def test_historical_response_and_result_remain_readable(self):
        raw = json.dumps(dict(schema=worker_response.SCHEMA, outcome='unable', body={'reason': 'historical reason'}, attachments=[])).encode()
        response, _ = worker_response.collect_retained(lambda name, limit: raw, ('proposal',))
        self.assertEqual(response['body'], {'reason': 'historical reason'})
        doc = observation.document()
        stage = doc['jobs'][0]['stages'][0]
        stage['state'] = 'exceptional'
        stage['attempt_diagnostics'] = dict(schema='baton.v12.attempt-failure-cause/1', attempt_id='attempt-a',
            worker_declaration=observation.TheWorkerDeclaredEndingReachesBothSurfaces.wrapped(
                dict(disposition='unable', declared_ending='verification-failed', verification_attempted=True, verification_status=2)))
        for rendered in observation.views(doc):
            self.assertIn('verification ended 2', rendered)
        self.assertIn('its verification command and a failing test ID are not recorded',
                      observation.model.attempt_cause_lines(stage, 'attempt-a')[0])

    def test_summary_is_bounded_single_line_and_shape_redacted(self):
        cause = dict(category='other', reason='Authorization: Bearer sk-sensitive ' + 'a' * 1900,
                     step='x' * 2000, test_ids=['tests.' + 'a' * 1900] * 20)
        line = worker_response.cause_line(cause)
        self.assertLessEqual(len(line), 512)
        self.assertNotIn('sk-sensitive', line)
        self.assertIn('...', line)


    def test_log_availability_never_copies_sidecar_prose(self):
        for state in ('failed', 'inaccessible'):
            with self.subTest(state=state), mock.patch.object(model_attribution, 'selection_of', return_value={'logs_root': '/scratch/logs'}), mock.patch.object(
                    attempt_logs, 'locators', return_value={'streams': [{'stream': 'verification.stderr', 'state': state,
                        'why': 'PermissionError opaque-fixture-credential-value'}],
                        'native': {'state': 'absent', 'why': 'opaque-fixture-credential-value'}}):
                line = failure_cause.raw_logs_of(None, 'attempt-fixture')
                self.assertNotIn('opaque-fixture-credential-value', line)
                self.assertIn(state, line)
                if state == 'inaccessible':
                    self.assertIn('PermissionError', line)


class RawLogGuidance(unittest.TestCase):
    def test_partial_capture_names_present_and_absent_streams_and_exact_command(self):
        import shlex
        root = "/scratch/instance with ' quotes/state/launch/worker/logs"
        streams = [dict(stream=prefix + suffix, state=state) for prefix, state in
                   (("worker", "absent"), ("provider", "captured"), ("verification", "captured"))
                   for suffix in (".stdout", ".stderr")]
        with mock.patch.object(model_attribution, 'selection_of', return_value={'logs_root': root}), mock.patch.object(
                attempt_logs, 'locators', return_value=dict(streams=streams, native=dict(state='present'))):
            line = failure_cause.raw_logs_of(None, 'attempt-fixture')
        self.assertIn('raw logs partly readable', line)
        for stream in streams:
            self.assertIn(stream['stream'] + ': ' + stream['state'], line)
        self.assertEqual(shlex.split(line.split('; inspect: ')[1]),
                         ['baton-v12-stack', 'attempt', 'logs', '--logs', root, '--attempt', 'attempt-fixture', 'locators'])

    def test_long_manager_log_root_reaches_composed_status_without_truncation(self):
        holder = sealed.TheWorkerDeclaredAxisIsComposedFromSEALEDEVIDENCE()
        holder.setUp()
        self.addCleanup(holder.doCleanups)
        holder.freeze(holder.candidate(holder.result_document()))
        root = '/scratch/' + '/'.join(['long-component' * 8] * 6) + '/logs'
        with mock.patch.object(model_attribution, 'selection_of', return_value={'logs_root': root}):
            diagnostic = holder.composed()
        known, line = failure_cause.decode(diagnostic['worker_declaration']['raw_logs'])
        self.assertTrue(known)
        self.assertIn('--logs ' + root, line)
        self.assertIn('--attempt ' + sealed.ATTEMPT + ' locators', line)
        doc = observation.document()
        stage = doc['jobs'][0]['stages'][0]
        stage.update(state='exceptional', attempt_id=sealed.ATTEMPT, attempt_diagnostics=diagnostic,
                     episodes=[{'episode': 1, 'attempt_id': sealed.ATTEMPT}],
                     allocation={'episode': 1, 'assignment_id': sealed.ATTEMPT})
        for rendered in observation.views(doc):
            self.assertIn('--logs ' + root, rendered)

    def test_successful_capture_still_names_its_root(self):
        with mock.patch.object(model_attribution, 'selection_of', return_value={'logs_root': '/scratch/logs'}), mock.patch.object(
                attempt_logs, 'locators', return_value=dict(streams=[dict(stream='verification.stdout', state='captured')], native=dict(state='present'))):
            line = failure_cause.raw_logs_of(None, 'attempt-fixture')
        self.assertIn('raw logs readable', line)
        self.assertIn('baton-v12-stack attempt logs --logs /scratch/logs --attempt attempt-fixture locators', line)

    def test_missing_selection_never_guesses_a_root(self):
        with mock.patch.object(model_attribution, 'selection_of', return_value=None):
            self.assertEqual(failure_cause.raw_logs_of(None, 'attempt-fixture'),
                             'raw logs availability unknown: no retained log delivery locator')


class PublishedLogPaths(unittest.TestCase):
    def room(self):
        fixture = log_fixture.LogRoom()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture, fixture.made(sealed.ATTEMPT)

    def test_current_phase_paths_reach_snapshot_status_viewer_and_tui_without_contents(self):
        fixture, delivery = self.room()
        for stream in ('provider.stdout', 'provider.stderr', 'verification.stdout', 'verification.stderr'):
            fixture.wrote(delivery, stream, b'private transcript must not reach snapshot')
            attempt_logs.record_capture(delivery, stream, 'finished')
        holder = sealed.TheWorkerDeclaredAxisIsComposedFromSEALEDEVIDENCE()
        holder.setUp()
        self.addCleanup(holder.doCleanups)
        holder.attempt()
        with mock.patch.object(model_attribution, 'selection_of', return_value={'logs_root': fixture.root}), mock.patch.object(
                attempt_logs, 'read', side_effect=AssertionError('status must not read stream contents')):
            diagnostic = holder.composed()
        self.assertNotIn('private transcript', json.dumps(diagnostic))
        doc = observation.document()
        stage = doc['jobs'][0]['stages'][0]
        stage.update(attempt_id=sealed.ATTEMPT, attempt_diagnostics=diagnostic,
                     episodes=[{'episode': 1, 'attempt_id': sealed.ATTEMPT}],
                     allocation={'episode': 1, 'assignment_id': sealed.ATTEMPT})
        # Published snapshot round trip: consumers have no access to the room.
        doc = json.loads(json.dumps(doc))
        with mock.patch.object(attempt_logs, 'locators', side_effect=AssertionError('snapshot consumer performed log I/O')):
            rendered = list(observation.views(doc))
            screen = tui.Case()
            self.addCleanup(screen.doCleanups)
            session = screen.session(doc)
            tui.read(session)
            session.key('open')
            rendered.append(screen.text(session, rows=100, columns=1000))
        for text in rendered:
            for stream in ('provider.stdout', 'provider.stderr', 'verification.stdout', 'verification.stderr'):
                self.assertIn(delivery.place(stream), text)
                self.assertIn('attempt logs --logs ' + fixture.root + ' --attempt ' + sealed.ATTEMPT + ' follow --stream ' + stream, text)
            for stream in ('worker.stdout', 'worker.stderr'):
                self.assertIn('Log ' + stream + ': absent', text)
                self.assertNotIn(delivery.place(stream), text)
        stage['attempt_id'] = 'another-attempt'
        self.assertEqual(observation.model.attempt_log_lines(stage), [])

    def test_retained_selection_and_paths_survive_store_restart(self):
        import shlex
        from tests.manager import test_attempts
        fixture, delivery = self.room()
        holder = test_attempts.AttemptCase()
        holder.setUp()
        self.addCleanup(holder.doCleanups)
        holder.recorded()
        model_attribution.select(holder.store, {'attempt_id': sealed.ATTEMPT}, phase='implementation', logs_root=fixture.root)
        fixture.wrote(delivery, 'verification.stderr', b'failed check: exit 1\n')
        attempt_logs.record_capture(delivery, 'verification.stderr', 'finished')
        before = failure_cause.log_files_of(holder.store, sealed.ATTEMPT)
        with test_attempts.ControlStore.open_readonly(holder.path, incarnation='restarted', clock=lambda: test_attempts.NOW) as restarted:
            self.assertEqual(before, failure_cause.log_files_of(restarted, sealed.ATTEMPT))
        stream = next(one for one in before['streams'] if failure_cause.decode(one['stream'])[1] == 'verification.stderr')
        command = shlex.split(failure_cause.decode(stream['follow'])[1])
        self.assertEqual(command, ['baton-v12-stack', 'attempt', 'logs', '--logs', fixture.root, '--attempt', sealed.ATTEMPT, 'follow', '--stream', 'verification.stderr'])
        self.assertEqual(failure_cause.decode(stream['path']), (True, delivery.place('verification.stderr')))

    def test_absent_symlink_failed_and_empty_files_have_honest_paths(self):
        fixture, delivery = self.room()
        Path(delivery.place('provider.stdout')).touch()
        Path(delivery.place('provider.stderr')).symlink_to('/not/a/credential/to/read')
        fixture.wrote(delivery, 'verification.stderr', b'partial output')
        attempt_logs.record_capture(delivery, 'verification.stderr', 'failed')
        with mock.patch.object(model_attribution, 'selection_of', return_value={'logs_root': fixture.root}):
            streams = failure_cause.log_files_of(None, sealed.ATTEMPT)['streams']
        by_name = {failure_cause.decode(one['stream'])[1]: one for one in streams}
        for name, state, present in [('worker.stdout', 'absent', False), ('provider.stderr', 'inaccessible', False),
                                     ('provider.stdout', 'empty', True), ('verification.stderr', 'failed', True)]:
            self.assertEqual(failure_cause.decode(by_name[name]['state']), (True, state))
            self.assertEqual(failure_cause.decode(by_name[name]['path'])[0], present)
            self.assertEqual(failure_cause.decode(by_name[name]['follow'])[0], present)

    def test_unknown_or_relative_root_never_invents_absolute_paths(self):
        for selection in (None, {'logs_root': 'relative/logs'}):
            with mock.patch.object(model_attribution, 'selection_of', return_value=selection):
                observed = failure_cause.log_files_of(None, 'attempt-fixture')
            self.assertFalse(observed['root']['known'])
            self.assertEqual(observed['streams'], [])

    def test_display_preserves_shell_quoting_in_runnable_follow_command(self):
        import shlex
        root = "/scratch/instance with ' quotes and \\slashes/logs"
        command = shlex.join(['baton-v12-stack', 'attempt', 'logs', '--logs', root,
                              '--attempt', 'attempt-a', 'follow', '--stream', 'provider.stdout'])
        wrap = lambda value: dict(known=True, value=value, source='fixture')
        stage = dict(attempt_id='attempt-a', attempt_diagnostics={
            'schema': 'baton.v12.attempt-failure-cause/1', 'attempt_id': 'attempt-a',
            'log_files': {'root': wrap(root), 'streams': [{'stream': wrap('provider.stdout'),
                'state': wrap('live'), 'path': wrap(root + '/attempt-a/provider.stdout.log'), 'follow': wrap(command)}]}})
        lines = observation.model.attempt_log_lines(stage)
        rendered = next(line.removeprefix('Follow: ') for line in lines if line.startswith('Follow: '))
        self.assertEqual(shlex.split(rendered), shlex.split(command))
        self.assertIn(root + '/attempt-a/provider.stdout.log', '\n'.join(lines))
