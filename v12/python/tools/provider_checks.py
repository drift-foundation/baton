"""Credential checks of the Baton broker sources, saved login only (no CLI); opt-in live checks of interactive homes.

Job 043 (owner): the default is the non-interactive Baton broker credentials. With
no configuration file the sources are discovered under
`~/.config/baton/broker/<label>` and checked in timing mode -- no CLI is ever
launched in a broker source. Live (CLI) checks of interactive homes run only
behind `--live` or an explicit `"mode": "live"` entry. Every account names the
credential SOURCE it read; credential contents are never printed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import broker_accounts, broker_custody, credential_broker, user_credentials  # noqa: E402

LIMIT = 1024 * 1024
PROMPT = 'Reply with pong. Do not use tools, inspect files, or perform any other action.'
# Selection must not accidentally become a check of an ambient API key/backend.
OVERRIDES = (
    'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'OPENAI_API_KEY', 'CODEX_API_KEY',
    'CODEX_ACCESS_TOKEN', 'OPENAI_BASE_URL', 'ANTHROPIC_API_KEY',
    'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'CLAUDE_CODE_OAUTH_TOKEN',
    'CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR', 'CLAUDE_CODE_USE_BEDROCK',
    'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY', 'CLAUDECODE',
)


def location(value):
    """A configured home: an absolute path, resolved to its real path. 06I (owner): Baton never expands `~`, in a
    configuration either; a home that holds one is refused with the home directory to write in its place."""
    if not isinstance(value, str) or not value or '\0' in value:
        raise ValueError('home must be an absolute path')
    if '~' in Path(value).parts:
        raise ValueError(f'home {value!r} holds a ~, which Baton never expands; write the full path '
                         f'(your home directory is {Path.home()})')
    if not Path(value).is_absolute():
        raise ValueError(f'home {value!r} must be an absolute path')
    return os.path.realpath(value)


def accounts_at(path):
    with path.open('rb') as source:
        raw = source.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError('configuration exceeds 1 MiB')
    doc = json.loads(raw)
    if not isinstance(doc, dict) or set(doc) != {'accounts'}:
        raise ValueError('configuration must contain only accounts')
    entries = doc['accounts']
    if not isinstance(entries, list) or not entries:
        raise ValueError('accounts must be a nonempty array')
    labels, result = set(), []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {'provider', 'label', 'home', 'mode'}:
            raise ValueError('each account needs provider, label, optional home and optional mode')
        # `timing` is for broker sources (Job 03B): the broker must stay the ONLY
        # refresher, so no CLI is launched there -- only the saved login is read.
        # Job 043: live is opt-in; an entry without a mode is `None` here and
        # becomes live only under `--live`.
        mode = entry.get('mode')
        if mode not in (None, 'live', 'timing'):
            raise ValueError('mode must be live or timing')
        provider, label = entry.get('provider'), entry.get('label')
        if provider not in ('codex', 'claude'):
            raise ValueError('provider must be codex or claude')
        if not isinstance(label, str) or not re.fullmatch(r'[\w .-]{1,64}', label, re.ASCII) or not label.strip() or label in labels:
            raise ValueError('labels must be unique, 1-64 letters/digits/spaces/dots/hyphens/underscores')
        labels.add(label)
        home = location(entry.get('home', str(Path.home() / ('.' + provider))))
        result.append((provider, label, home, mode))
    return result


def config_root():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'baton'


# Resolved by `tools/broker_accounts.py`'s own rule (06I: a typed root as typed, never `~`-expanded).
BROKER_ROOT_ENV = 'BATON_BROKER_ROOT'
# The broker's own lock and in-flight marker beside a credential file
# (`credential_broker._lock_path` / `_inflight_path`).
BROKER_MARKERS = ('.broker-lock', '.broker-inflight')


def broker_root():
    """Where the Baton broker keeps its non-interactive credential sources."""
    return broker_accounts.root_of(argparse.Namespace(root=None))


def _inferred(source):
    """codex/claude from the label prefix, else from the credential file inside."""
    for provider in ('codex', 'claude'):
        if source.name.startswith(provider + '-'):
            return provider
    found = [provider for provider, name in (('codex', 'auth.json'), ('claude', '.credentials.json'))
             if (source / name).is_file()]
    return found[0] if len(found) == 1 else None


def discovered(root=None):
    """Broker sources as (provider, label, home, 'timing'), plus skipped names.

    A missing broker directory discovers nothing; a source whose provider
    cannot be inferred is reported by name and skipped (nothing is read)."""
    root = broker_root() if root is None else root
    accounts, skipped = [], []
    try:
        entries = sorted(one for one in root.iterdir() if one.is_dir())
    except OSError:
        return accounts, skipped
    for source in entries:
        provider = _inferred(source)
        if provider is None or not re.fullmatch(r'[\w .-]{1,64}', source.name, re.ASCII):
            skipped.append(source.name)
            continue
        accounts.append((provider, source.name, str(source), 'timing'))
    return accounts, skipped


INSTANCE_ENV = 'BATON_INSTANCE'
REGISTRY_ENV = 'BATON_CREDENTIAL_SOURCES'


def selected_root(instance=None, registry=None):
    """Job 049: (broker root, where it came from). An instance's registry names it explicitly."""
    registries = [registry] if registry else broker_custody.instance_registries(instance) if instance else []
    if instance and not registries:
        raise ValueError(f'instance {instance} names no credential-sources registry')
    roots = {}
    for place in registries:
        held = user_credentials._registry(user_credentials._proved_read(
            place, limit=user_credentials.MAX_REGISTRY_BYTES, what=f'credential source registry {place!r}'))
        brokered = [one for one in held if one.get('format') in credential_broker.BROKER_FORMATS]
        if brokered and 'broker_root' in brokered[0]:
            roots.setdefault(brokered[0]['broker_root'], []).append(f'named by {shown(place)}')
        elif brokered:
            derived = credential_broker.root_of_source(brokered[0]['path']) or os.path.dirname(brokered[0]['path'])
            roots.setdefault(derived, []).append(f'derived from {shown(place)}; name it there as "broker_root"')
    if len(roots) > 1:
        raise ValueError('the instance registries name more than one broker root: ' + ', '.join(sorted(roots)))
    if roots:
        (root, origins), = roots.items()
        return Path(root), '; '.join(origins)
    if os.environ.get(BROKER_ROOT_ENV):
        return broker_root(), f'${BROKER_ROOT_ENV}'
    return broker_root(), 'default; name an instance with --instance to use its registry'


def in_broker(home, root=None):
    """A broker source: under the broker root, or -- whatever its root -- a
    home holding the broker's own lock or in-flight marker."""
    try:
        Path(home).resolve().relative_to((broker_root() if root is None else Path(root)).resolve())
        return True
    except ValueError:
        pass
    try:
        return any(one.name.endswith(BROKER_MARKERS) for one in Path(home).iterdir())
    except OSError:
        return False


def fix_line(args, instance, *, root=None):
    """06I: the run that was refused, as it will work, runnable from anywhere: this file by full path with the
    options that were given (their paths as resolved at entry), WITHOUT the configuration it is fixing -- neither
    --config nor an inherited PROVIDER_CHECKS_CONFIG -- and, when `root` is given, that broker root in full."""
    import shlex
    environment = ['-u', 'PROVIDER_CHECKS_CONFIG'] + ([BROKER_ROOT_ENV + '=' + str(root)] if root is not None else [])
    words = ['--timeout', format(args.timeout, 'g')] + (['--live'] if args.live else [])
    words += ['--instance', instance] if instance else []
    words += ['--credential-sources', args.credential_sources] if args.credential_sources else []
    return shlex.join(['env', *environment, 'python3', str(Path(__file__).resolve()), *words])


# 06I: the account a retry logs in first when there is nothing to check yet (the owner may rename it before running).
FIRST_ACCOUNT = 'claude-main'


def usable_fix(args, instance, root, *, typed_root=False):
    """06I (owner): a printed retry is the run that works. The run without a typed configuration reads the default
    configuration, else the broker sources under `root`. So it is printed as it stands only when one of those is
    usable; first, in the same line: a default configuration that exists and is invalid (selected explicitly or
    not) is set aside under a new name -- never reloaded, never deleted -- and with no broker source either, the one
    step that creates a source (the root and one account directory, logged in by broker_accounts)."""
    import shlex
    retry = fix_line(args, instance, root=root if typed_root else None)
    steps = []
    default = config_root() / 'provider-checks.json'
    if os.path.lexists(default):
        try:
            accounts_at(default)
            return retry
        except (OSError, ValueError):
            aside = str(default) + '.invalid-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
            steps.append(['test', '!', '-e', aside])
            steps.append(['mv', '-T', str(default), aside])
    if not discovered(Path(root))[0]:
        steps += broker_accounts.created(root, [FIRST_ACCOUNT])
    return ' && '.join([shlex.join(step) for step in steps] + [retry])


def shown(path):
    """A source path for display, `~`-abbreviated under HOME."""
    try:
        return '~/' + str(Path(path).relative_to(Path.home()))
    except ValueError:
        return str(path)


def child_environment(provider, home):
    env = os.environ.copy()
    for name in OVERRIDES:
        env.pop(name, None)
    env['CODEX_HOME' if provider == 'codex' else 'CLAUDE_CONFIG_DIR'] = home
    env['NO_COLOR'] = '1'
    return env


def commands(provider):
    if provider == 'codex':
        return (['codex', 'login', 'status'],
                ['codex', 'exec', '--json', '--ephemeral', '--ignore-user-config',
                 '--ignore-rules', '--skip-git-repo-check', '--sandbox', 'read-only', PROMPT])
    return (['claude', 'auth', 'status', '--json'],
            ['claude', '--print', '--output-format', 'stream-json', '--verbose', '--no-session-persistence',
             '--tools', '', '--disable-slash-commands', '--setting-sources', '',
             '--settings', '{"disableAllHooks":true}', '--strict-mcp-config',
             '--mcp-config', '{"mcpServers":{}}', '--', PROMPT])


def kill_group(process, sig):
    try:
        os.killpg(process.pid, sig)
    except ProcessLookupError:
        pass


def run(argv, env, cwd, seconds, *, rate_limits=False):
    """Drain bounded output; kill the private process group on every exit path."""
    try:
        process = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE if rate_limits else subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
    except FileNotFoundError:
        return None, '', '', 'missing-cli'
    except OSError:
        return None, '', '', 'launch-error'
    captured = {'stdout': bytearray(), 'stderr': bytearray()}
    status = None
    deadline = time.monotonic() + seconds
    pending = bytearray()
    response = None
    waiting_id = 1
    def send(message):
        process.stdin.write(json.dumps(message).encode() + b'\n')
        process.stdin.flush()
    try:
        if rate_limits:
            send({'id': 1, 'method': 'initialize', 'params': {
                'clientInfo': {'name': 'baton_provider_checks', 'version': '1'}}})
        with selectors.DefaultSelector() as selector:
            for stream, name in ((process.stdout, 'stdout'), (process.stderr, 'stderr')):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, name)
            while selector.get_map() or process.poll() is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    status = 'timeout'
                    break
                for key, _ in selector.select(min(remaining, 0.1)):
                    data = os.read(key.fileobj.fileno(), 65536)
                    if not data:
                        selector.unregister(key.fileobj)
                    else:
                        captured[key.data].extend(data)
                    if rate_limits and key.data == 'stdout':
                        pending.extend(data)
                if sum(map(len, captured.values())) > LIMIT:
                    status = 'output-limit'
                    break
                if rate_limits:
                    while b'\n' in pending:
                        line, _, pending = pending.partition(b'\n')
                        message = json.loads(line)
                        if not isinstance(message, dict):
                            raise ValueError('invalid RPC message')
                        # Ignore notifications and unrelated replies. A reply must
                        # have our integer id, a result, and no competing error.
                        if type(message.get('id')) is not int or message['id'] != waiting_id:
                            continue
                        if 'error' in message:
                            status = 'provider-error'
                            break
                        if not isinstance(message.get('result'), dict):
                            raise ValueError('invalid RPC result')
                        if waiting_id == 1:
                            send({'method': 'initialized', 'params': {}})
                            send({'id': 2, 'method': 'account/rateLimits/read'})
                            waiting_id = 2
                        else:
                            response = message['result']
                            break
                    if status or response is not None:
                        break
    except (OSError, ValueError):
        status = 'transport-error'
    finally:
        # Includes descendants left behind after a leader exits or closes pipes.
        kill_group(process, signal.SIGTERM)
        try:
            process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
        kill_group(process, signal.SIGKILL)
        process.wait()
        process.stdout.close()
        process.stderr.close()
        if process.stdin is not None:
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
    if rate_limits:
        return (0, json.dumps(response), '', None) if response is not None else (process.returncode, '', '', status or 'missing-response')
    return (process.returncode, captured['stdout'].decode('utf-8', 'replace'),
            captured['stderr'].decode('utf-8', 'replace'), status)


def failure(text, code):
    text = text.lower()
    # Fixed messages only: parser output can contain private paths or values.
    if any(word in text for word in ('invalid mcp configuration', '--mcp-config validation failed', 'error parsing mcp config', 'failed to parse mcp config')):
        return 'invocation-error (MCP config; check probe argv and docs/PROVIDER-CHECKS.md)'
    if any(word in text for word in ('invalid json provided to --settings', 'invalid --setting-sources', 'error processing --settings')):
        return 'invocation-error (settings; check probe argv and docs/PROVIDER-CHECKS.md)'
    if any(word in text for word in ('unknown option', 'unrecognized option', 'unexpected argument', 'requires an argument', 'missing required argument')):
        return 'invocation-error (CLI options; check installed CLI --help and docs/PROVIDER-CHECKS.md)'
    if any(word in text for word in ('usage limit', 'rate limit', 'rate_limit', 'quota', 'insufficient_quota', '429', 'credit balance')):
        return 'usage-limited'
    if any(word in text for word in ('not logged in', 'unauthorized', 'authentication', 'invalid api key', 'invalid_api_key', 'token expired', '401')):
        return 'authentication-error'
    return f'failed (unclassified; exit={code}; check CLI version and docs/PROVIDER-CHECKS.md)'


def classify(provider, phase, result):
    code, out, err, status = result
    if status:
        return status
    if phase == 'login' and provider == 'codex':
        if code == 0 and 'logged in' in (out + err).lower() and 'not logged in' not in (out + err).lower():
            return 'ok'
        return failure(out + err, code) if code else 'inconclusive'
    try:
        if provider == 'claude':
            if phase == 'login':
                doc = json.loads(out)
                if not isinstance(doc, dict):
                    return 'inconclusive'
                if code == 0 and doc.get('loggedIn') is True:
                    return 'ok'
                if doc.get('loggedIn') is False:
                    return 'not-logged-in'
            else:
                _, doc = claude_events(out)
                if doc is None:
                    # R1 (review 2026-09-25T14-07-55Z): stdout carries the
                    # provider's structured diagnostic, so dropping it here made
                    # a recognized failure unclassified. `failure` returns fixed
                    # sanitized text, and success still needs a unique terminal
                    # result below, so including `out` classifies without
                    # disclosing anything or relaxing success.
                    return failure(out + err, code) if code else 'inconclusive'
                if code == 0 and doc.get('subtype') == 'success' and doc.get('is_error') is False and isinstance(doc.get('result'), str) and doc['result'].strip():
                    return 'ok'
            if code != 0 or doc.get('is_error') is True:
                return failure(json.dumps(doc) + err, code)
        else:
            events = [json.loads(line) for line in out.splitlines() if line.strip()]
            if any(not isinstance(event, dict) for event in events):
                return 'inconclusive'
            if code != 0 or any(e.get('type') in ('error', 'turn.failed') for e in events):
                return failure(out + err, code)
            completed = any(e.get('type') == 'turn.completed' for e in events)
            messages = [e.get('item') for e in events if e.get('type') == 'item.completed']
            if completed and any(isinstance(item, dict) and item.get('type') == 'agent_message' and isinstance(item.get('text'), str) and item['text'].strip() for item in messages):
                return 'ok'
    except (ValueError, TypeError):
        pass
    return failure(out + err, code) if code else 'inconclusive'


def claude_events(out):
    events = [json.loads(line) for line in out.splitlines() if line.strip()]
    if any(not isinstance(event, dict) for event in events):
        raise ValueError('invalid stream event')
    results = [event for event in events if event.get('type') == 'result']
    return events, results[0] if len(results) == 1 else None


def claude_allowance(result, observed):
    empty = allowance(None, observed)
    _, out, _, status = result
    if status:
        return empty
    try:
        events, terminal = claude_events(out)
    except (ValueError, TypeError):
        return empty
    if terminal is None:
        return empty
    session = terminal.get('session_id')
    if not isinstance(session, str) or not session:
        return empty
    # All explicitly attributed events must belong to this terminal's session.
    if any('session_id' in e and e['session_id'] != session for e in events):
        return empty
    bucket, conflicts = {}, set()
    for event in events:
        if event.get('type') != 'rate_limit_event':
            continue
        if event.get('session_id') != session:
            return empty
        info = event.get('rate_limit_info')
        if not isinstance(info, dict):
            continue
        # Current CLIs report every window under unifiedWindows; older ones one window per event.
        unified = info.get('unifiedWindows')
        if isinstance(unified, dict):
            entries = [(kind, value) for kind, value in unified.items() if isinstance(value, dict)]
        else:
            entries = [(info.get('rateLimitType'), info)]
        for kind, entry in entries:
            if kind not in ('five_hour', 'seven_day'):
                continue
            position = 'primary' if kind == 'five_hour' else 'secondary'
            used = entry.get('utilization')
            valid = type(used) in (int, float) and 0 <= used <= 1
            window = {'usedPercent': used * 100 if valid else None,
                      'windowDurationMins': 300 if kind == 'five_hour' else 10080,
                      'resetsAt': entry.get('resetsAt')}
            if position in bucket and bucket[position] != window:
                conflicts.add(position)
            bucket[position] = window
    for position in conflicts:
        bucket.pop(position, None)
    return allowance({'rateLimits': bucket}, observed)


def utc_time(epoch):
    if type(epoch) not in (int, float) or not 0 <= epoch <= 253402300799:
        return None
    try:
        return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    except (ValueError, OverflowError, OSError):
        return None


def allowance(result, observed):
    """Return only validated subscription fields, never tokens or credits."""
    windows = {kind: {'remaining': None, 'reset': None, 'minutes': None, 'reason': 'unavailable'}
               for kind in ('session', 'weekly')}
    if not isinstance(result, dict):
        return windows
    if 'rateLimitsByLimitId' in result and result['rateLimitsByLimitId'] is not None:
        buckets = result['rateLimitsByLimitId']
        bucket = buckets.get('codex') if isinstance(buckets, dict) else None
    else:
        bucket = result.get('rateLimits')
    if not isinstance(bucket, dict) or bucket.get('limitId') not in (None, 'codex'):
        return windows
    seen = set()
    for position in ('primary', 'secondary'):
        window = bucket.get(position)
        if not isinstance(window, dict):
            continue
        minutes = window.get('windowDurationMins')
        if type(minutes) is not int:
            continue
        kind = 'weekly' if minutes == 10080 else 'session' if 0 < minutes < 1440 else None
        if kind is None:
            continue
        if kind in seen:
            windows[kind] = {'remaining': None, 'reset': None, 'minutes': None, 'reason': 'ambiguous-windows'}
            continue
        seen.add(kind)
        used = window.get('usedPercent')
        reset = utc_time(window.get('resetsAt'))
        valid = type(used) in (int, float) and 0 <= used <= 100
        stale = reset is not None and window['resetsAt'] <= observed
        windows[kind] = {'remaining': 100 - used if valid and not stale else None,
                         'reset': reset, 'minutes': minutes,
                         'reason': 'stale-reset' if stale else 'reported' if valid else 'invalid-percentage'}
    return windows


def usage_lines(provider, home, cwd, seconds, live_result=None):
    """Optional informational query, separate from login/live pass/fail."""
    result = None
    reason = None
    if provider == 'claude':
        observed = time.time()
        return render_usage(claude_allowance(live_result, observed) if live_result is not None else allowance(None, observed), observed)
    if provider == 'codex':
        if not Path(home).is_dir():
            reason = 'missing-home'
        else:
            _, text, _, status = run(['codex', 'app-server', '--listen', 'stdio://'],
                                    child_environment(provider, home), cwd, seconds, rate_limits=True)
            reason = status
            if status is None:
                result = json.loads(text)
    observed = time.time()
    return render_usage(allowance(result, observed), observed, reason)


def login_account(provider, home, root, instance=None):
    """06Q: (account, broker, selector) for the broker's one long-term login decision and fix.

    `account login --instance I` acts on I's OWN broker root (the one I's registry names), so
    it is named only when this home lies directly in that root -- never because a
    `--credential-sources` or environment override selected another root to check."""
    broker = in_broker(home, root)
    own = None
    if instance and broker:
        try:
            own = selected_root(instance)[0]
        except (OSError, ValueError, user_credentials.SourceRefusal):
            own = None
    same = own is not None and os.path.realpath(Path(home).parent) == os.path.realpath(own)
    # 06I: `instance` was resolved to its real path at entry (`main`); it is passed on as it is.
    return broker_accounts.Account(Path(home), provider), broker, (instance if same else None)


def readable_time(value):
    return value.replace('T', ' ').removesuffix('Z') + ' UTC'


def render_usage(windows, observed, reason=None):
    # Unknowns remain in the validated data, but are omitted from human output.
    if reason:
        return []
    lines = []
    for kind, window in windows.items():
        if window['remaining'] is None:
            continue
        value = f"{window['remaining']:g}% remaining"
        if window['reset'] is not None:
            value += '; resets ' + readable_time(window['reset'])
        else:
            value += '; reset not reported'
        lines.append(kind.capitalize() + ': ' + value)
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--timeout', type=float, default=45, help='seconds per check (default 45, max 300)')
    parser.add_argument('--live', action='store_true',
                        help='opt in: live CLI checks of configured interactive homes whose entry names no mode')
    parser.add_argument('--instance', help=f'instance.json whose credential registry names the broker root (default ${INSTANCE_ENV})')
    parser.add_argument('--credential-sources', help=f'a credential-sources registry naming the broker root (default ${REGISTRY_ENV})')
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or not 0 < args.timeout <= 300:
        parser.error('--timeout must be greater than zero and at most 300')
    # Job 049: the broker root this instance uses, where it came from, its
    # contract, and every second copy of its accounts in the known locations.
    # 06I (owner): every typed path -- option or environment -- is resolved ONCE, here, to its real path, and only
    # that is passed on (`/lib/../x` is the link's parent's `x`, never the lexical `/x`).
    instance = args.instance or os.environ.get(INSTANCE_ENV) or None
    instance = os.path.realpath(instance) if instance else None
    typed_sources = args.credential_sources or os.environ.get(REGISTRY_ENV) or None
    args.credential_sources = os.path.realpath(typed_sources) if typed_sources else None
    try:
        root, origin = selected_root(instance, args.credential_sources)
    except (OSError, ValueError, user_credentials.SourceRefusal) as refusal:
        print(f'broker root unavailable: {refusal}', file=sys.stderr)
        return 2
    print(f'broker root: {shown(root)} ({origin})', flush=True)
    attention = 0
    try:
        version, compatible = credential_broker.check_contract(str(root))
        print(f'broker contract: root {version} (compatible with {compatible}); '
              f'this release {credential_broker.BROKER_CONTRACT_VERSION}', flush=True)
    except credential_broker.ContractRefusal as refusal:
        print(f'broker contract: REFUSED: {refusal}', flush=True)
        attention += 1
    for fault in broker_custody.custody_faults(root, extra_instances=[str(Path(instance).resolve().parents[1])] if instance else ()):
        print(f'CUSTODY {fault}', flush=True)
        attention += 1
    selected = args.config or os.environ.get('PROVIDER_CHECKS_CONFIG')
    # 06I: a typed --config or PROVIDER_CHECKS_CONFIG is taken as typed (never `~`-expanded), resolved once here.
    path = Path(os.path.realpath(selected)) if selected else config_root() / 'provider-checks.json'
    if selected or path.exists():
        try:
            accounts = accounts_at(path)
        except (OSError, ValueError) as failure:
            # Don't echo a configuration's content or provider diagnostics: only this tool's own reason.
            reason = (': ' + str(failure)) if isinstance(failure, ValueError) and not isinstance(failure, json.JSONDecodeError) else ''
            print('Configuration unavailable or invalid: ' + str(path) + broker_accounts.tilde_note(path) + reason
                  + '. See docs/PROVIDER-CHECKS.md; expected accounts with provider, label, optional home.'
                  # The fix is the run without the typed configuration: the default one if usable, else (an
                  # invalid default set aside first) the broker's sources.
                  + ' Fix: ' + usable_fix(args, instance, root), file=sys.stderr)
            return 2
        print(f'config: {shown(path)}', flush=True)
    else:
        accounts, skipped = discovered(root)
        for name in skipped:
            print(f'skipped broker source {name!r}: provider not inferable (name it codex-<x> or claude-<x>)', flush=True)
        if not accounts:
            literal = broker_accounts.tilde_note(root)
            print(f'No config ({shown(path)}) and no broker sources under {root if literal else shown(root)}' + literal
                  + '. See docs/PROVIDER-CHECKS.md.'
                  # A literal `~` root is retried at Baton's default root, by its full path; any other root is
                  # given its first account, then the same run.
                  + (' Fix (the default root, by full path): ' + usable_fix(args, instance, broker_accounts.default_root(), typed_root=True)
                     if literal else ' Fix: ' + usable_fix(args, instance, root)), file=sys.stderr)
            return 2
        print(f'no config: discovered {len(accounts)} broker sources under {shown(root)}', flush=True)
    # Job 043: a broker source is never checked live; an entry without a mode is
    # live only under `--live`; everything else reads the saved login only.
    accounts = [(provider, label, home, 'timing' if in_broker(home, root) else mode if mode is not None else ('live' if args.live else 'timing'))
                for provider, label, home, mode in accounts]
    failed = 0
    checks = 0
    def interrupted(_signal, _frame):
        raise KeyboardInterrupt
    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        with tempfile.TemporaryDirectory(prefix='baton-provider-checks-') as cwd:
            for provider, label, home, mode in accounts:
                kind = ('broker, timing only' if in_broker(home, root) else
                        'interactive home, timing only' if mode == 'timing' else 'interactive home, live check')
                print(f'[{provider}/{label}] source {shown(home)} ({kind})', flush=True)
                account, broker, selector = login_account(provider, home, root, instance)
                if mode == 'timing':
                    state, line = account.login_words(selector=selector, broker=broker)
                    print('  ' + line, flush=True)
                    failed += state is not None
                    checks += 1
                    continue
                checks += 2
                verdicts = []
                live_result = None
                for phase, command in zip(('login', 'live'), commands(provider)):
                    if not Path(home).is_dir():
                        verdict = 'missing-home'
                    else:
                        result = run(command, child_environment(provider, home), cwd, args.timeout)
                        verdict = classify(provider, phase, result)
                        if phase == 'live':
                            live_result = result
                    verdicts.append(f'{phase}: {verdict}')
                    failed += verdict != 'ok'
                print('  ' + '; '.join(verdicts), flush=True)
                if verdicts[0] in ('login: not-logged-in', 'login: authentication-error'):
                    # 06Q: the provider itself says this home is not logged in.
                    print('  ' + account.login_fix(broker_accounts.REQUIRED, broker=False), flush=True)
                for line in usage_lines(provider, home, cwd, args.timeout, live_result):
                    print('  ' + line, flush=True)
    except KeyboardInterrupt:
        print('Interrupted; current check process group stopped.', file=sys.stderr)
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous)
    print(f'{len(accounts)} accounts, {checks} checks, {failed} failed/inconclusive'
          + (f', {attention} broker custody/contract findings' if attention else ''))
    print('Report completed: ' + readable_time(utc_time(time.time())))
    return 1 if failed or attention else 0


if __name__ == '__main__':
    raise SystemExit(main())
