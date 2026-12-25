"""Worker images: build a verified worker context and record what a worker needs.

04E slice 1 wrote the standalone installer; 04T (04E slice 2) makes this module
THE ONE OWNER OF `docker build` FOR WORKER IMAGES. `release.build` (`just build`,
`just release`) and the installed `pool install-images` both call `install`,
which builds every provider recipe a verified context (`worker_image_context`)
pins and writes one record, `worker-images.json` (`baton.v12.worker-images/1`):

    {"schema": ..., "context_sha256": <sha256 of CONTEXT.json>,
     "providers": {<provider>: {"reference": <local tag>,
                                "digest": <image ID, sha256:...>,
                                "cli_build": <provider CLI version the recipe pins>,
                                "marker": <the verifier-layout marker document the
                                           recipe copies to /opt/baton, or null>}}}

`pool add-worker` (Job 04S) reads these four fields as defaults for
`--image-reference`, `--image-digest`, `--cli-build` and `--verifier-layout`.
A release writes the record its own build produced into `distro/` beside the
executable, with `context_files` (0AD: CONTEXT.json's file pins, which
`installed_worker.runtime_pins` compares each worker image with); an installation writes the one ITS build produced into the state
directory it names. Image IDs are local build results: rebuilt images on another
machine have other IDs, so a pool uses the installation's record.

The state directory is separate from the immutable context. Rerunning with the
same context and state replays the record without rebuilding. No deploy effects.
"""
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

from tools.worker_image_context import ContextRefusal, digest, encoded, verify

SCHEMA = 'baton.v12.worker-images/1'
RECORD = 'worker-images.json'
REPOSITORY = 'baton-v12-worker'
MARKER = 'worker/verifier-layout-marker.json'
MARKER_SCHEMA = 'baton.v12.verifier-layout-marker/1'
IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')
CLI_BUILD = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+')
VERB = 'install-images'
FIELDS = ('reference', 'digest', 'cli_build', 'marker')


class InstallRefusal(ValueError):
    pass


def command(argv, *, cwd, log, timeout):
    """The real engine runner: one process, its output appended to `log`.

    From the frozen runtime the engine gets the host's library path back, as
    every other child of the bundle does, not the bundle's own libraries.
    """
    environment = dict(os.environ)
    if 'LD_LIBRARY_PATH_ORIG' in environment:
        environment['LD_LIBRARY_PATH'] = environment['LD_LIBRARY_PATH_ORIG']
    elif getattr(sys, 'frozen', False):
        environment.pop('LD_LIBRARY_PATH', None)
    with Path(log).open('ab') as output:
        return subprocess.run(argv, cwd=cwd, env=environment, stdout=output, stderr=subprocess.STDOUT,
                              timeout=timeout, check=False)


def save(path, value):
    temporary = path.with_suffix('.pending')
    with temporary.open('wb') as output:
        output.write(encoded(value))
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def reference(provider, identity):
    return f'{REPOSITORY}:{provider}-{identity[:16]}'


def build_argv(dockerfile, iid, tag):
    """THE one `docker build` argv for a worker image; the context is the cwd."""
    return ['docker', 'build', '-f', dockerfile, '--iidfile', str(iid), '-t', tag, '.']


def cli_build(text, recipe='recipe'):
    """The provider CLI version a recipe pins: its one `npm install -g "@scope/cli@VERSION"`.

    `ARG NAME=VALUE` defaults are substituted (`${NAME}` or `$NAME`); anything
    else is refused rather than guessed.
    """
    arguments = dict(re.findall(r'(?m)^\s*ARG\s+([A-Za-z_][A-Za-z0-9_]*)=(\S+)\s*$', text))
    found = re.findall(r'npm install -g "?@[a-z0-9._-]+/[a-z0-9._-]+@([^"\s]+)"?', text)
    if len(found) != 1:
        raise ContextRefusal(f'{recipe} pins {len(found)} provider CLI installs; expected one `npm install -g "@scope/cli@VERSION"`')
    version = re.sub(r'\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?', lambda m: arguments.get(m.group(1), m.group(0)), found[0])
    if not CLI_BUILD.fullmatch(version):
        raise ContextRefusal(f'{recipe} pins provider CLI build {version!r}, not an exact MAJOR.MINOR.PATCH version')
    return version


def facts(context, manifest):
    """{provider: {cli_build, marker}}: what each recipe in a verified context declares."""
    found = {}
    for provider, recipe in manifest['providers'].items():
        text = (Path(context) / recipe['dockerfile']).read_text()
        marker = None
        # The marker is the image's statement only when its recipe copies it in.
        if re.search(r'(?m)^\s*COPY\s+(?:--\S+\s+)*' + re.escape(MARKER) + r'(\s|\\)', text):
            try:
                marker = json.loads((Path(context) / MARKER).read_bytes())
            except (OSError, ValueError) as error:
                raise ContextRefusal(f'{MARKER} cannot be read: {error}') from error
            if type(marker) is not dict or marker.get('schema') != MARKER_SCHEMA:
                raise ContextRefusal(f'{MARKER} is not a {MARKER_SCHEMA} document')
        found[provider] = {'cli_build': cli_build(text, recipe['dockerfile']), 'marker': marker}
    return found


def build(provider, dockerfile, *, context, state, tag, run=command, timeout=3600):
    """Build one provider image from `context`; its image ID, or InstallRefusal naming the log."""
    iid, log = Path(state) / (provider + '.iid'), Path(state) / (provider + '.log')
    iid.unlink(missing_ok=True)
    try:
        done = run(build_argv(dockerfile, iid, tag), cwd=str(context), log=str(log), timeout=timeout)
        image = iid.read_text().strip() if iid.is_file() else ''
    except (OSError, subprocess.SubprocessError) as error:
        raise InstallRefusal(f'{provider} worker image: {error}; log: {log}') from error
    if done.returncode != 0 or not IMAGE_ID.fullmatch(image):
        raise InstallRefusal(f'{provider} worker image: build failed or did not write a valid image ID; log: {log}')
    return image


def _held(path, identity, providers, declared):
    record = {'schema': SCHEMA, 'context_sha256': identity, 'providers': {}, 'requests': {}}
    if not path.exists():
        return record
    try:
        record = json.loads(path.read_bytes())
        if record['schema'] != SCHEMA or record['context_sha256'] != identity:
            raise ValueError('record names another context')
        if set(record['providers']) - set(providers):
            raise ValueError('record names unknown providers')
        for provider, entry in record['providers'].items():
            if set(entry) != set(FIELDS) or entry['reference'] != reference(provider, identity) \
                    or not IMAGE_ID.fullmatch(entry['digest']):
                raise ValueError('invalid image record for ' + provider)
            if {k: entry[k] for k in ('cli_build', 'marker')} != declared[provider]:
                raise ValueError('record disagrees with the context for ' + provider)
        if type(record.setdefault('requests', {})) is not dict:
            raise ValueError('invalid request record')
    except (ValueError, KeyError, TypeError) as error:
        raise InstallRefusal(f'{path}: {error}; use a separate, empty --state directory') from error
    return record


def install(context, state, *, run=command, request_id=None, rerun=None, report=None):
    """Build every provider image a verified context pins, once; the record, replayed when complete.

    `request_id` is the installed command's `--request-id`: the same id with the
    same context replays; with another context it refuses. `rerun` is the
    caller's own command line, named by a failed build's refusal. 07T (Drift 8):
    given a `report` list, one line per provider is appended saying whether
    this call built it or replayed it from the record.
    """
    context, state = Path(context).resolve(), Path(state).resolve()
    if state == context or state.is_relative_to(context):
        raise InstallRefusal('install state must be outside the context: ' + str(state))
    manifest = verify(context)
    identity = digest(context / 'CONTEXT.json')
    declared = facts(context, manifest)
    state.mkdir(parents=True, exist_ok=True)
    with (state / 'install.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = state / RECORD
        record = _held(path, identity, manifest['providers'], declared)
        if request_id is not None:
            used = record['requests'].get(request_id)
            if used is not None and used != {'context': str(context)}:
                raise InstallRefusal(f'--request-id {request_id} was used with --context {used.get("context")}; '
                                     'the same id with different arguments refuses: generate a fresh UUID')
        for provider, recipe in manifest['providers'].items():
            if provider in record['providers']:
                if report is not None:
                    report.append(f"replayed {provider} {record['providers'][provider]['digest']} from {path}; "
                                  "nothing was built")
                continue
            tag = reference(provider, identity)
            try:
                image = build(provider, recipe['dockerfile'], context=context, state=state, tag=tag, run=run)
                # Catch ordinary accidental context drift during a build before recording success.
                verify(context)
                if digest(context / 'CONTEXT.json') != identity:
                    raise ContextRefusal('CONTEXT.json changed during build')
            except (InstallRefusal, ContextRefusal) as error:
                raise InstallRefusal(str(error) + ('; rerun: ' + rerun if rerun else '')) from error
            record['providers'][provider] = dict(reference=tag, digest=image, **declared[provider])
            save(path, record)
            if report is not None:
                report.append(f"built    {provider} {image} by docker build; its log {state / (provider + '.log')} "
                              "shows any layer Docker took from its cache")
        if request_id is not None and request_id not in record['requests']:
            record['requests'][request_id] = {'context': str(context)}
            save(path, record)
        return record


def released(record):
    """The record a release writes beside its runtime: no request history."""
    return {key: record[key] for key in ('schema', 'context_sha256', 'providers')}


def read(path):
    """A worker-images record, validated; None when there is none."""
    try:
        held = json.loads(Path(path).read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise InstallRefusal(f'{path} cannot be read ({type(error).__name__})') from error
    try:
        if held['schema'] != SCHEMA or not re.fullmatch(r'[0-9a-f]{64}', held['context_sha256']):
            raise ValueError('not a ' + SCHEMA + ' record')
        for provider, entry in held['providers'].items():
            if set(entry) != set(FIELDS) or not CLI_BUILD.fullmatch(entry['cli_build']) \
                    or (entry['digest'] is not None and not IMAGE_ID.fullmatch(entry['digest'])):
                raise ValueError('invalid entry for ' + provider)
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise InstallRefusal(f'{path}: {error}') from error
    return held


# -- the installed command: `baton-v12-stack pool install-images` ------------


def arguments(verbs):
    from tools import command_errors
    parser = verbs.add_parser(VERB, help="build (once) the worker images of the release this runtime was unpacked "
                                         "from and record each provider's reference, digest, CLI build and "
                                         "verifier-layout marker in STATE/" + RECORD)
    command_errors.request_id(parser, required=True)
    parser.add_argument('--state', required=True, metavar='DIR',
                        help='a directory outside the release that keeps the build logs and ' + RECORD
                             + '; rerunning with it replays without rebuilding')
    parser.add_argument('--context', default=None, metavar='DIR',
                        help='the worker-context directory to build; default: the one unpacked beside this '
                             'runtime (<release>/worker-context)')


def _beside_runtime():
    """(default context, the runtime's own record path): beside the frozen executable, else (None, None)."""
    from tools import stack_command
    if not stack_command.frozen():
        return None, None
    distro = Path(stack_command.executable()).parent
    return distro.parent / 'worker-context', distro / RECORD


def run_command(taken, stream, *, run=None):
    default, own = _beside_runtime()
    context = taken.context or default
    if context is None or not (Path(context) / 'CONTEXT.json').is_file():
        where = (' (none at ' + str(context) + ')') if context is not None else ''
        from tools import command_errors
        raise InstallRefusal('no worker-context to build' + where + '; name the one unpacked from the release: '
                             + command_errors.shown(['pool', 'install-images', '--request-id', taken.request_id,
                                                     '--state', taken.state, '--context', '<release>/worker-context']))
    shipped = read(own) if own is not None else None
    if shipped is not None and shipped['context_sha256'] != digest(Path(context) / 'CONTEXT.json'):
        raise InstallRefusal('the worker-context at ' + str(context) + ' is not the one released with this runtime ('
                             + str(own) + ' names CONTEXT.json sha256 ' + shipped['context_sha256'][:16]
                             + '); name the worker-context unpacked from the same release with --context')
    rerun = shlex.join(['baton-v12-stack', 'pool', VERB, '--request-id', taken.request_id, '--state', taken.state,
                        '--context', str(context)])
    said = []
    record = install(context, taken.state, run=run or command, request_id=taken.request_id, rerun=rerun,
                     report=said)
    # 07T: stdout stays the one JSON record; what was built or replayed goes to stderr.
    for line in said:
        print(line, file=sys.stderr)
    print(json.dumps(record, sort_keys=True), file=stream)
    return 0
