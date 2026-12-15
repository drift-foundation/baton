"""04T: disposable worker-image build sources with a synthetic wheel lock.

Not a test module. Shared by `test_worker_image_delivery`, `test_release`
(through `release_fixture`) and `test_packaged_worker_images`. The real worker
recipes and their complete COPY inventory are copied unchanged; only the
runtime lock's hashes are replaced by the digests of synthetic wheel bytes, so
a context can be written with no package index and no network.
"""
import hashlib
import importlib.util
from pathlib import Path
import shutil

SOURCE = Path(__file__).resolve().parents[3]
TREES = ('worker', 'python/src/baton_v12/source_profiles', 'python/src/baton_v12/provider_policy')
FILES = ('.dockerignore', 'python/requirements.lock', 'python/tools/environment.py', 'python/tools/release.py',
         'python/src/baton_v12/attempt_log_format.py', 'python/src/baton_v12/verification_context.py',
         'python/src/baton_v12/worker_response.py')


def lock_module():
    spec = importlib.util.spec_from_file_location('worker_context_fixture_lock', SOURCE / 'worker/dependency_lock.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wheel_bytes(name, version):
    return (name + version).encode()


def write_sources(v12):
    """Copy the worker build sources into `v12` and rewrite its lock to synthetic hashes."""
    v12 = Path(v12)
    for name in TREES:
        shutil.copytree(SOURCE / name, v12 / name, ignore=shutil.ignore_patterns('__pycache__'), dirs_exist_ok=True)
    for name in FILES:
        target = v12 / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / name, target)
    text = (v12 / 'python/requirements.lock').read_text()
    for name, entry in lock_module().parse_lock(text).items():
        if entry['section'] != 'runtime':
            continue
        for old in entry['hashes']:
            text = text.replace(old, hashlib.sha256(wheel_bytes(name, entry['version'])).hexdigest())
    (v12 / 'python/requirements.lock').write_text(text)


def write_wheels(lock_text, destination):
    """The synthetic wheels a synthetic lock pins (a runtime lock or the whole lock)."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for name, entry in lock_module().parse_lock(lock_text).items():
        if entry['section'] not in (None, 'runtime'):
            continue
        filename = name.replace('-', '_') + '-' + entry['version'] + '-py3-none-any.whl'
        (destination / filename).write_bytes(wheel_bytes(name, entry['version']))
