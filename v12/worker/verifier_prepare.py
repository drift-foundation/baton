"""Trusted image preparation; no provider bootstrap or outer layout marker."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import sys


def prepare():
    request = json.loads(Path('/input/request.json').read_text())
    context = json.loads(Path('/input/context.json').read_text())
    encoded = json.dumps(context, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    if 'sha256:' + hashlib.sha256(encoded).hexdigest() != request['source']['context_digest']:
        raise RuntimeError('verification context differs from the sealed request')
    source = Path('/input/view')
    destination = Path('/work/view')
    if destination.exists():
        raise RuntimeError('a verification view is created exactly once')
    for root, directories, files in os.walk(source, followlinks=False):
        for name in directories + files:
            mode = os.lstat(os.path.join(root, name)).st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise RuntimeError('verification input contains a nonregular entry')
    shutil.copytree(source, destination, symlinks=False)
    for path in destination.rglob('*'):
        os.chmod(path, 0o700 if path.is_dir() else 0o700 if path.stat().st_mode & 0o111 else 0o600)
    for name in ('tmp', 'cache', 'state', 'pycache'):
        Path('/scratch', name).mkdir(mode=0o700)
    distribution = destination / context['candidate_destination'] / 'v12/python'
    lock = distribution / 'requirements.lock'
    measured = 'sha256:' + hashlib.sha256(lock.read_bytes()).hexdigest()
    if measured != request['toolchain']['lock_digest']:
        raise RuntimeError('the exact candidate lock differs from admission')
    # Load the reviewed tool from the immutable image, then explicitly bind its
    # checkout inputs. Never import tools.environment from candidate PYTHONPATH.
    spec = importlib.util.spec_from_file_location('verifier_environment', '/opt/baton/environment.py')
    environment = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(environment)
    environment.DISTRIBUTION = distribution
    environment.PROJECT = distribution / 'pyproject.toml'
    environment.LOCK_PATH = lock
    environment.setup(root='/scratch/venv', chosen=sys.executable)
    environment.interpreter(root='/scratch/venv')


if __name__ == '__main__':
    prepare()
