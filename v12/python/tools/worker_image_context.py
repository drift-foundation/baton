"""Portable, content-pinned worker build inputs (04E slice 1; packaged by 04T).

`release.build` writes one of these into every staged build and release
(`worker-context/`), and `worker_image_install` builds from it. Network is used
only by the explicitly injected wheel fetcher or Docker build runner. The
context pins source and Python wheels; upstream apt/npm/base inputs retain the
existing Dockerfiles' network policy.
"""
import argparse
import ast
import fnmatch
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


class ContextRefusal(ValueError):
    pass


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()


def relative(name):
    path = PurePosixPath(name)
    if not name or path.is_absolute() or '..' in path.parts or str(path) != name:
        raise ContextRefusal('unsafe context path: ' + name)
    return name


def copy_sources(text):
    """Parse actual logical COPY instructions; unsupported dynamic sources refuse.

    Shell and JSON forms, continuations and ordinary COPY flags are supported.
    Stage/external COPY is refused: it cannot be resolved against this context.
    """
    for sources, _ in copy_instructions(text):
        yield from sources


def copy_instructions(text):
    """`copy_sources`' one parser: (sources, destination) of each logical COPY instruction."""
    held = ''
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith('#'):
            continue
        held += raw.strip()
        if held.endswith('\\'):
            held = held[:-1] + ' '
            continue
        instruction, _, value = held.partition(' ')
        held = ''
        if instruction.upper() == 'ADD':
            raise ContextRefusal('ADD is not supported; use explicit local COPY')
        if instruction.upper() != 'COPY':
            continue
        while value.startswith('--'):
            flag, _, value = value.partition(' ')
            value = value.lstrip()
            if not flag.startswith(('--chown=', '--chmod=')):
                raise ContextRefusal('unsupported COPY flag: ' + flag)
        words = json.loads(value) if value.startswith('[') else shlex.split(value)
        if len(words) < 2:
            raise ContextRefusal('COPY needs sources and destination')
        for word in words[:-1]:
            if '$' in word or any(c in word for c in '*?['):
                raise ContextRefusal('dynamic COPY source: ' + word)
        yield [relative(word.rstrip('/')) for word in words[:-1]], words[-1]
    if held:
        raise ContextRefusal('unfinished Dockerfile continuation')


def installed_layout(names, text, root, patterns=''):
    """0AD: {path under `root`: context path} of every file a recipe (`text`) COPYs under `root` from a context whose
    files are `names` (context paths; a directory source is each file under it that `patterns`, Docker ignore
    rules, keeps, caches never)."""
    names = sorted(names)
    layout = {}
    for sources, destination in copy_instructions(text):
        if destination != root and not destination.startswith(root + '/'):
            continue
        place = destination[len(root):].strip('/')
        for source in sources:
            below = [n for n in names if n.startswith(source + '/') and included(n, patterns)
                     and '__pycache__' not in PurePosixPath(n).parts and not n.endswith(('.pyc', '.pyo'))]
            if below:
                for name in below:
                    layout['/'.join(filter(None, (place, name[len(source) + 1:])))] = name
            elif destination.endswith('/') or len(sources) > 1:
                layout['/'.join(filter(None, (place, PurePosixPath(source).name)))] = source
            else:
                layout[place] = source
    return layout


def included(name, patterns):
    """Ordered Docker ignore rules, including directory ancestors and ** globs."""
    parts = PurePosixPath(name).parts
    ancestors = ['/'.join(parts[:i]) for i in range(1, len(parts) + 1)]
    keep = True
    for raw in patterns.splitlines():
        raw = raw.strip()
        if not raw or raw.startswith('#') or raw == '.':
            continue
        allow = raw.startswith('!')
        pattern = raw[1:] if allow else raw
        pattern = pattern.strip('/')
        if any(fnmatch.fnmatchcase(path, pattern) for path in ancestors):
            keep = allow
    return keep


def inventory(root):
    found = {}
    for path in sorted(root.rglob('*')):
        name = path.relative_to(root).as_posix()
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ContextRefusal('not a regular context entry: ' + name)
        if path.is_file() and name != 'CONTEXT.json':
            found[name] = digest(path)
    return found


def verify(directory):
    root = Path(directory)
    try:
        if (root / 'CONTEXT.json').is_symlink():
            raise ContextRefusal('not a regular context entry: CONTEXT.json')
        record = json.loads((root / 'CONTEXT.json').read_bytes())
        if record['schema'] != 'baton.worker-image-context/1':
            raise ContextRefusal('unsupported CONTEXT.json schema')
        expected = record['files']
        actual = inventory(root)
        for name in sorted(set(expected) | set(actual)):
            relative(name)
            if name not in actual:
                raise ContextRefusal('missing context file: ' + name)
            if name not in expected:
                raise ContextRefusal('extra context file: ' + name)
            if expected[name] != actual[name]:
                raise ContextRefusal('changed context file: ' + name)
        if not record['providers']:
            raise ContextRefusal('CONTEXT.json has no providers')
        for provider, recipe in record['providers'].items():
            relative(provider)
            if not re.fullmatch(r'[a-z][a-z0-9_-]*', provider):
                raise ContextRefusal('invalid provider: ' + provider)
            dockerfile = relative(recipe['dockerfile'])
            if dockerfile not in expected:
                raise ContextRefusal('missing Dockerfile: ' + dockerfile)
            for source in copy_sources((root / dockerfile).read_text()):
                if not any(n == source or n.startswith(source + '/') for n in expected):
                    raise ContextRefusal('missing COPY source: ' + source)
        return record
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ContextRefusal('invalid CONTEXT.json: ' + str(error)) from error


def worker_images(source):
    """Read the release inventory without importing or executing release tooling."""
    tree = ast.parse((source / 'python/tools/release.py').read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'WORKER_IMAGES' for t in node.targets):
            return ast.literal_eval(node.value)
    raise ContextRefusal('release.WORKER_IMAGES is missing')


def wheel_download_argv(lock, destination, python=None):
    """The one pip download of a runtime lock's x86-64 CPython 3.13 wheels (network)."""
    return [python or sys.executable, '-m', 'pip', 'download', '--require-hashes', '--no-deps',
            '--only-binary=:all:', '--platform', 'manylinux_2_28_x86_64',
            '--platform', 'manylinux2014_x86_64', '--python-version', '313',
            '--implementation', 'cp', '--abi', 'cp313', '-r', str(lock), '-d', str(destination)]


def fetch_wheels(lock, destination):
    subprocess.run(wheel_download_argv(lock, destination), check=True)


def write_context(checkout, destination, *, wheels=None, fetch=fetch_wheels):
    """Write a NEW context; wheels may be an operator cache (no network needed).

    Destination must not exist. The wheel inventory is verified against the
    runtime lock before publication. Byte output has no timestamps or host paths.
    """
    source = Path(checkout).resolve()
    if (source / 'v12').is_dir():
        source /= 'v12'
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise ContextRefusal('context destination already exists: ' + str(destination))
    if destination.is_relative_to(source):
        raise ContextRefusal('context destination must be outside the source checkout')
    spec = importlib.util.spec_from_file_location('context_dependency_lock', source / 'worker/dependency_lock.py')
    lock_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lock_module)
    lock_text = lock_module.runtime_requirements((source / 'python/requirements.lock').read_text())
    patterns = (source / '.dockerignore').read_text()
    providers = dict(worker_images(source))
    selected = {'python/requirements.lock', 'python/tools/environment.py'}
    for recipe in providers.values():
        selected.add(recipe)
        for name in copy_sources((source / recipe).read_text()):
            path = source / name
            if not path.exists():
                raise ContextRefusal('missing COPY source: ' + name)
            if path.is_dir():
                selected.update(p.relative_to(source).as_posix() for p in path.rglob('*')
                                if p.is_file() and included(p.relative_to(source).as_posix(), patterns))
            else:
                selected.add(name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.worker-context-', dir=destination.parent) as temp:
        root = Path(temp)
        for name in sorted(selected):
            relative(name)
            path = source / name
            if path.is_symlink() or any(p.is_symlink() for p in path.parents if p != source.parent):
                raise ContextRefusal('symlink source: ' + name)
            if not included(name, patterns):
                # Ignored cache files under COPY directories are deliberately omitted.
                if '__pycache__' in Path(name).parts or name.endswith(('.pyc', '.pyo')):
                    continue
                raise ContextRefusal('COPY source excluded by .dockerignore: ' + name)
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        (root / 'wheels').mkdir()
        (root / 'runtime.lock').write_text(lock_text)
        if wheels is None:
            fetch(root / 'runtime.lock', root / 'wheels')
        else:
            for path in Path(wheels).iterdir():
                if path.is_symlink() or not path.is_file():
                    raise ContextRefusal('not a wheel file: ' + str(path))
                shutil.copyfile(path, root / 'wheels' / path.name)
        mismatches = lock_module.wheels(lock_text, root / 'wheels')
        if mismatches:
            raise ContextRefusal('wheel lock mismatch: ' + lock_module.describe(mismatches))
        # New generated recipes only: original source Dockerfiles remain untouched.
        for recipe in providers.values():
            path = root / recipe
            text = path.read_text()
            needle = 'RUN python3 /opt/baton-image/dependency_lock.py runtime'
            executable = '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))
            if executable.count(needle) != 1 or executable.count('--require-hashes') != 1:
                raise ContextRefusal('unsupported Python install recipe: ' + recipe)
            text = text.replace(needle, 'COPY wheels /opt/baton-image/wheels\n' + needle)
            text = ''.join(line if line.lstrip().startswith('#') else line.replace('--require-hashes', '--require-hashes --no-index --find-links=/opt/baton-image/wheels')
                           for line in text.splitlines(keepends=True))
            path.write_text(text)
        (root / '.dockerignore').write_text(patterns + '\n!wheels\n!runtime.lock\n')
        record = {'schema': 'baton.worker-image-context/1', 'providers': {p: {'dockerfile': d} for p, d in sorted(providers.items())}, 'files': inventory(root)}
        (root / 'CONTEXT.json').write_bytes(encoded(record))
        verify(root)
        shutil.copytree(root, destination)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('checkout')
    parser.add_argument('destination')
    parser.add_argument('--wheels')
    args = parser.parse_args()
    write_context(args.checkout, args.destination, wheels=args.wheels)


if __name__ == '__main__':
    main()
