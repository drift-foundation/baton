"""Image-owned readiness probes; executed only as the sandbox's non-root user."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

CAUSES = ('tool-unavailable', 'python-incompatible', 'venv-absent', 'venv-incomplete',
          'venv-stale', 'venv-foreign', 'venv-broken', 'lock-invalid', 'wheels-unavailable',
          'dependency-invalid', 'scratch-not-disk', 'scratch-unwritable', 'scratch-noexec',
          'interpreter-probe-failed', 'shebang-probe-failed', 'setup-timed-out')


class Refusal(Exception):
    def __init__(self, cause):
        self.cause = cause
        super().__init__(cause)


def run(argv, *, cwd=None, env=None):
    try:
        return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=45)
    except FileNotFoundError:
        raise Refusal('tool-unavailable') from None
    except subprocess.TimeoutExpired:
        raise Refusal('setup-timed-out') from None


def scratch(root):
    root = Path(root)
    mounts = []
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        left, right = line.split(' - ', 1)
        path = left.split()[4].replace('\\040', ' ')
        if str(root) == path or str(root).startswith(path.rstrip('/') + '/'):
            mounts.append((len(path), right.split()[0]))
    if not mounts or max(mounts)[1] in ('tmpfs', 'ramfs'):
        raise Refusal('scratch-not-disk')
    try:
        for parent in (root, *root.parents):
            if os.path.lexists(parent / '.git') or ((parent / 'HEAD').exists() and (parent / 'objects').exists()):
                raise Refusal('scratch-not-disk')
        probe = root / 'write-probe'
        with probe.open('x') as stream:
            stream.write('probe')
        probe.unlink()
    except OSError:
        raise Refusal('scratch-unwritable') from None


def probe(environment, distribution, *, just_version, root='/scratch', execute=run):
    began = time.monotonic()
    scratch(root)
    versions = {}
    for tool, args in (('git', ['--version']), ('just', ['--version']), ('bash', ['--version']), ('python3', ['--version'])):
        path = shutil.which(tool)
        if path is None:
            raise Refusal('tool-unavailable')
        done = execute([path] + args)
        if done.returncode:
            raise Refusal('tool-unavailable')
        versions[tool] = done.stdout.splitlines()[0]
    if versions['just'] != 'just ' + just_version:
        raise Refusal('tool-unavailable')
    try:
        if environment.required_python() < (3, 13):
            # The toolchain always has the profile's floor, even if metadata lowers it.
            if environment._version_of('python3')[:2] < (3, 13):
                raise Refusal('python-incompatible')
        expected = io.StringIO()
        environment.interpreter(root=Path(root) / 'venv', stream=expected)
    except environment.SetupRefusal:
        raise Refusal('interpreter-probe-failed') from None
    clean = dict(os.environ)
    for name in list(clean):
        if name.startswith(('PYTHON', 'GIT_')):
            del clean[name]
    clean.update(PYTHONNOUSERSITE='1', BATON_V12_VENV=str(Path(root) / 'venv'), JUST_TEMPDIR=str(Path(root) / 'tmp'))
    resolved = execute(['python3', '-s', '-m', 'tools.environment', 'interpreter'], cwd=distribution, env=clean)
    interpreter = expected.getvalue().strip()
    if resolved.returncode or resolved.stdout.strip() != interpreter:
        raise Refusal('interpreter-probe-failed')
    smoke = execute([interpreter, '-I', '-c', 'import sys,jsonschema; print(sys.prefix)'], env=clean)
    if smoke.returncode or smoke.stdout.strip() != str(Path(root) / 'venv'):
        raise Refusal('interpreter-probe-failed')
    shebang(root, interpreter, execute=execute, env=clean)
    return {'versions': versions, 'just_tempdir': clean['JUST_TEMPDIR'], 'probe_millis': int((time.monotonic() - began) * 1000)}


def shebang(root, interpreter, *, execute=run, env=None):
    clean = dict(os.environ if env is None else env)
    clean.update(TMPDIR=str(Path(root) / 'tmp'), JUST_TEMPDIR=str(Path(root) / 'tmp'), BATON_PROBE_PYTHON=str(interpreter))
    justfile = Path(root) / 'probe.just'
    justfile.write_text('probe:\n    #!/usr/bin/env bash\n    set -euo pipefail\n    case "$0" in "$JUST_TEMPDIR"/*) ;; *) exit 19 ;; esac\n    "$BATON_PROBE_PYTHON" -I -c \'print("baton-verifier-ready/1")\'\n')
    done = execute(['just', '--justfile', str(justfile), '--working-directory', root, 'probe'], cwd=root, env=clean)
    if done.returncode or done.stdout.strip() != 'baton-verifier-ready/1':
        raise Refusal('scratch-noexec' if os.statvfs(root).f_flag & os.ST_NOEXEC else 'shebang-probe-failed')
