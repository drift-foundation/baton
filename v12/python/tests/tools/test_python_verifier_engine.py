"""Selected real Docker scratch qualification; never a simulated daemon.

Requires an already built immutable verifier image and separately provisioned
executable/noexec disk roots. This test builds no image and changes no mounts.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid

from tests.manager.disk_roots import disk_backed_root


class PythonVerifierMounts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docker = shutil.which('docker')
        cls.image = os.environ.get('BATON_PROFILE_VERIFIER_IMAGE', '')
        cls.socket = os.environ.get('BATON_PROFILE_DOCKER_SOCKET', '')
        if not cls.docker or not cls.image.startswith('sha256:') or len(cls.image) != 71 or not os.path.isabs(cls.socket):
            raise AssertionError('select Docker executable, BATON_PROFILE_DOCKER_SOCKET, immutable BATON_PROFILE_VERIFIER_IMAGE '
                                 'and a writable noexec disk BATON_PROFILE_NOEXEC_ROOT, then run '
                                 '`just test-group verifier-qualification`; required qualification is not skipped')
        cls.uid, cls.gid = os.getuid(), os.getgid()
        if cls.uid == 0 or cls.gid == 0:
            raise AssertionError('run qualification as the selected non-root verifier user/group')

    def docker_call(self, *argv, timeout=60):
        return subprocess.run([self.docker, '--host', 'unix://' + self.socket, *argv],
                              capture_output=True, text=True, timeout=timeout)

    def probe(self, root, *, tmpfs=False, wrong_user=False):
        name = 'baton-profile-test-' + uuid.uuid4().hex
        label = 'baton.verifier.qualification=' + name
        def cleanup():
            found = self.docker_call('inspect', name)
            if found.returncode:
                return
            held = json.loads(found.stdout)[0]
            self.assertEqual(held['Config']['Labels'].get('baton.verifier.qualification'), name)
            removed = self.docker_call('rm', '-f', held['Id'])
            self.assertEqual(removed.returncode, 0, removed.stderr)
        self.addCleanup(cleanup)
        script = """import importlib.util,os,pathlib,sys
s=importlib.util.spec_from_file_location('probe','/opt/baton/verifier_probe.py')
p=importlib.util.module_from_spec(s);s.loader.exec_module(p)
try:
 p.scratch('/scratch')
 pathlib.Path('/scratch/tmp').mkdir()
 p.shebang('/scratch',sys.executable)
 print('qualified')
except p.Refusal as e:
 print(e.cause);sys.exit(1)
"""
        uid = self.uid + 1 if wrong_user else self.uid
        args = ['create', '--name', name, '--label', label, '--network', 'none', '--read-only',
                '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--user', f'{uid}:{self.gid}',
                '--pids-limit', '64', '--memory', '256m', '--cpus', '1', '--entrypoint', '/usr/bin/python3']
        if tmpfs:
            args += ['--tmpfs', f'/scratch:rw,exec,uid={uid},gid={self.gid},mode=700']
        else:
            args += ['--mount', f'type=bind,source={root},target=/scratch']
        created = self.docker_call(*args, self.image, '-I', '-c', script)
        self.assertEqual(created.returncode, 0, created.stderr)
        cid = created.stdout.strip()
        started = self.docker_call('start', '-a', cid)
        inspected = self.docker_call('inspect', cid)
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        observed = json.loads(inspected.stdout)[0]
        self.assertEqual(observed['Image'], self.image)
        self.assertFalse(observed['State']['Running'])
        return observed['State']['ExitCode'], started.stdout.strip()

    def test_executable_disk_shebang(self):
        with tempfile.TemporaryDirectory(dir=disk_backed_root()) as root:
            self.assertFalse(os.statvfs(root).f_flag & os.ST_NOEXEC)
            self.assertEqual(self.probe(root), (0, 'qualified'))

    def test_noexec_disk_rejects_real_just_script(self):
        root = os.environ.get('BATON_PROFILE_NOEXEC_ROOT')
        if not root or not os.path.isabs(root) or not os.statvfs(root).f_flag & os.ST_NOEXEC:
            self.fail('provision BATON_PROFILE_NOEXEC_ROOT on a writable noexec disk mount')
        with tempfile.TemporaryDirectory(dir=root) as owned:
            self.assertEqual(self.probe(owned), (1, 'scratch-noexec'))

    def test_tmpfs_is_not_disk_scratch(self):
        self.assertEqual(self.probe(None, tmpfs=True), (1, 'scratch-not-disk'))

    def test_wrong_user_cannot_write_scratch(self):
        with tempfile.TemporaryDirectory(dir=disk_backed_root()) as root:
            self.assertEqual(self.probe(root, wrong_user=True), (1, 'scratch-unwritable'))
