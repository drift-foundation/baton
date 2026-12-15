"""Trusted image preparation; no provider bootstrap or outer layout marker."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import time

_probe_spec = importlib.util.spec_from_file_location('verifier_probe', '/opt/baton/verifier_probe.py')
verifier_probe = importlib.util.module_from_spec(_probe_spec)
_probe_spec.loader.exec_module(verifier_probe)


def report_dependencies(expected, actual, err=sys.stderr, locator='/opt/baton-image/dependency_lock.py'):
    """Job 03A: name each package that differs from requirements.lock."""
    try:
        spec = importlib.util.spec_from_file_location('dependency_lock', locator)
        lock = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lock)
        found = lock.compare(expected, actual, list(expected))
        if found:
            print(lock.message(found, lock.VERIFIER_RECIPE), file=err)
    except (OSError, ImportError, AttributeError):
        print('worker image dependencies differ from requirements.lock: expected '
              + json.dumps(expected, sort_keys=True) + ', installed ' + json.dumps(actual, sort_keys=True), file=err)


def prepare():
    began = time.monotonic()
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
    try:
        measured = 'sha256:' + hashlib.sha256(lock.read_bytes()).hexdigest()
    except OSError:
        raise verifier_probe.Refusal('lock-invalid') from None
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
    if request['schema'] in ('baton.private-verifier-request/2', 'baton.verifier-base-preflight/1'):
        try:
            metadata = 'sha256:' + hashlib.sha256(environment.PROJECT.read_bytes()).hexdigest()
            required = environment.required_python()
        except (OSError, environment.SetupRefusal):
            raise verifier_probe.Refusal('lock-invalid') from None
        if metadata != request['toolchain']['metadata_digest']:
            raise verifier_probe.Refusal('lock-invalid')
        wheel_files = {}
        try:
            for wheel in sorted(Path('/opt/baton/wheels').iterdir()):
                if wheel.is_symlink() or not wheel.is_file():
                    raise verifier_probe.Refusal('wheels-unavailable')
                wheel_files[wheel.name] = 'sha256:' + hashlib.sha256(wheel.read_bytes()).hexdigest()
        except OSError:
            raise verifier_probe.Refusal('wheels-unavailable') from None
        wheel_digest = 'sha256:' + hashlib.sha256(json.dumps(wheel_files, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
        if wheel_digest != request['profile']['profile']['wheels_digest']:
            raise verifier_probe.Refusal('wheels-unavailable')
        verifier_probe.scratch('/scratch')
        verifier_probe.shebang('/scratch', sys.executable)
        try:
            if sys.version_info[:2] < max((3, 13), required):
                raise verifier_probe.Refusal('python-incompatible')
            inventory = environment.exact_setup('/scratch/venv', chosen=sys.executable)
        except environment.SetupRefusal as failure:
            cause = str(failure)
            if cause == 'dependency-invalid' and getattr(failure, 'expected', None):
                report_dependencies(failure.expected, failure.actual)
            raise verifier_probe.Refusal(cause if cause in verifier_probe.CAUSES else 'dependency-invalid') from None
        evidence = verifier_probe.probe(environment, distribution, just_version=request['profile']['profile']['just_version'])
        evidence.update(inventory=inventory, preparation_millis=int((time.monotonic() - began) * 1000))
        print(json.dumps(evidence, sort_keys=True))
    else:
        environment.setup(root='/scratch/venv', chosen=sys.executable)
        environment.interpreter(root='/scratch/venv')


if __name__ == '__main__':
    try:
        prepare()
    except verifier_probe.Refusal as failure:
        print('Verifier setup error: ' + failure.cause, file=sys.stderr)
        sys.exit(80 + verifier_probe.CAUSES.index(failure.cause))
