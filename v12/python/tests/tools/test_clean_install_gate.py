"""The runner is simulated: no Docker, engine, network, runtime or shared state."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from tools import clean_install_gate


class CleanInstallPlan(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.archive = Path(self.temporary.name) / 'release.tar.gz'
        self.archive.write_bytes(b'simulated archive transport')

    def test_exact_isolated_plan_and_success(self):
        expected = [
            {'name': 'fresh-container', 'operation': 'create', 'mounts': [], 'environment': {}, 'docker_daemon': 'private', 'network': 'build-only'},
            {'name': 'unpack', 'operation': 'unpack-archive', 'sha256': hashlib.sha256(self.archive.read_bytes()).hexdigest(), 'destination': '/opt/release', 'reject_links_and_traversal': True},
            {'name': 'build-images', 'operation': 'install-worker-context', 'context': '/opt/release/worker-context', 'state': '/var/lib/baton/image-install'},
            {'name': 'bootstrap', 'operation': 'bootstrap-probe', 'provider': 'deterministic-fake', 'runtime': '/opt/release/distro/baton-v12-stack', 'destination': '/var/lib/baton/instance', 'workspace_group': 'allocate-local', 'broker_root': '/var/lib/baton/broker', 'credentials': []},
            {'name': 'job-end-to-end', 'operation': 'run-probe-job', 'jobs': 1, 'require': ['terminal-run', 'retained-result', 'independent-review'], 'live_provider': False},
            {'name': 'status', 'operation': 'read-status', 'require': ['probe-job', 'terminal-run']},
            {'name': 'tui', 'operation': 'read-tui', 'require': ['probe-job', 'terminal-run']},
            {'name': 'cleanup', 'operation': 'remove-owned-container-and-daemon'},
        ]
        calls = []
        def run(step):
            calls.append(step)
            return {'returncode': 0, 'evidence': 'simulated'}
        record = clean_install_gate.gate(self.archive, run=run)
        self.assertEqual(calls, expected)
        self.assertEqual(record['plan'], expected)
        self.assertTrue(record['passed'])
        self.assertIsNone(record['failed_step'])
        self.assertEqual(calls[0]['mounts'], [])
        self.assertNotIn('/home/', repr(calls))
        self.assertNotIn(str(Path(__file__).resolve().parents[4]), repr(calls))
        self.assertNotIn('venv', repr(calls))

    def test_every_step_failure_is_named_and_cleanup_runs(self):
        steps = clean_install_gate.plan(self.archive)
        for index, failed in enumerate(steps):
            with self.subTest(step=failed['name']):
                calls = []
                def run(step):
                    calls.append(step['name'])
                    return {'returncode': 1 if step['name'] == failed['name'] else 0}
                record = clean_install_gate.gate(self.archive, run=run)
                self.assertFalse(record['passed'])
                self.assertEqual(record['failed_step'], failed['name'])
                self.assertEqual(calls, [s['name'] for s in steps[:min(index + 1, len(steps) - 1)]] + ['cleanup'])

    def test_exception_and_malformed_runner_result_fail_closed(self):
        for result in [None, {}, {'returncode': False}, OSError('simulated launch failure')]:
            with self.subTest(result=result):
                def run(step):
                    if isinstance(result, Exception):
                        raise result
                    return result
                record = clean_install_gate.gate(self.archive, run=run)
                self.assertFalse(record['passed'])
                self.assertEqual(record['failed_step'], 'fresh-container')
                self.assertEqual(len(record['steps']), 2)
