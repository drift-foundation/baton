"""One provider-independent, read-only Job inbox fetch; no host capability."""
import argparse
import contextlib
import contextvars
import json
import os
import re
import stat

COMMAND_ROOT = '/run/baton/exchange/command'
EVENT_ROOT = '/run/baton/exchange/events'
MAX_BYTES = 65536
MAX_ENTRIES = 128
INSTRUCTIONS = ('Use python3 /opt/baton/worker_inbox.py --after SEQUENCE to fetch newer '
                'entries from your own Job main thread and owner posts on its Work threads during this turn. Before handing off '
                'a candidate or verdict, check for newer entries with this fetch. Continue '
                'from last_sequence until no entries are returned. The recorded cursor is '
                'delivery evidence only; it does not imply comprehension or action. Notes '
                'have no scheduling effect. Entries of kind mail.message are messages from another team about this '
                'Job (cross-team mail), not owner guidance: handle them like any other entry. '
                'Read standing owner rulings with python3 /opt/baton/worker_inbox.py --rulings. Apply active rulings; superseded rulings remain readable as history. If active rulings conflict without an explicit replacement, ask the owner before proceeding.')


# The closed origins of a Work post entry: (its members, the entry kind it is delivered as).
ORIGINS = {'work-thread': ({'kind', 'work_id', 'thread'}, 'main.ruling'),
           'mail': ({'kind', 'work_id', 'thread', 'team', 'message_id'}, 'mail.message')}


_channel = contextvars.ContextVar('worker_inbox_channel', default=None)


@contextlib.contextmanager
def channel(command_root, event_root):
    """The wrapper binds the already governed exchange for this invocation."""
    token = _channel.set((command_root, event_root))
    try:
        yield
    finally:
        _channel.reset(token)


def roots():
    return _channel.get() or (COMMAND_ROOT, EVENT_ROOT)


def bound():
    """Only wrapper-bound invocations own this attempt's enforcement."""
    return _channel.get() is not None


def available():
    return os.path.isfile(os.path.join(roots()[0], '.inbox.json'))


def _read(root, name, limit=MAX_BYTES):
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise ValueError('inbox document is not regular')
        raw = os.read(handle, limit + 1)
    finally:
        os.close(handle)
    if len(raw) > limit:
        raise ValueError('inbox document exceeds its bound')
    return json.loads(raw)


def _binding(command_root):
    binding = _read(command_root, '.inbox.json', 1024)
    if type(binding) is not dict or set(binding) != {'attempt_id'} or type(binding['attempt_id']) is not str:
        raise ValueError('invalid inbox binding')
    return binding


def _entries(command_root, binding, after):
    if type(after) is not int or not 0 <= after < 2**63:
        raise ValueError('invalid inbox cursor')
    numbers = sorted(int(name[7:-5]) for name in os.listdir(command_root)
                     if re.fullmatch(r'\.inbox-[1-9][0-9]{0,18}\.json', name))
    if after > (numbers[-1] if numbers else 0):
        raise ValueError('cursor beyond this attempt inbox')
    for number in numbers:
        if number <= after:
            continue
        item = _read(command_root, f'.inbox-{number}.json')
        if set(item) != {'attempt_id', 'entry'} or item['attempt_id'] != binding['attempt_id']:
            raise ValueError('foreign inbox entry')
        entry = item['entry']
        members = {'message_id', 'sequence', 'author', 'kind', 'body', 'phase'}
        if type(entry) is not dict or set(entry) not in (members, members | {'origin'}) or entry['sequence'] != number:
            raise ValueError('invalid inbox entry')
        if 'origin' in entry:
            origin = entry['origin']
            # An owner post on a Work thread is a ruling; 092 M3: a cross-team mail post is a message from
            # another team (kind mail.message), never owner guidance.
            shape = ORIGINS.get(origin.get('kind')) if type(origin) is dict else None
            if (shape is None or set(origin) != shape[0] or entry['kind'] != shape[1]
                    or any(type(origin[key]) is not str or not origin[key] for key in shape[0])):
                raise ValueError('invalid inbox origin')
        yield entry


def rulings(after=0, *, command_root=None):
    """Read a bounded history page with the standing status at this observation."""
    entries = []
    replaced = set()
    page_full = False
    last = after
    # Include later replacements even when their text falls on another page.
    if type(after) is not int or not 0 <= after < 2**63:
        raise ValueError('invalid ruling cursor')
    command_root = command_root or roots()[0]
    latest = 0
    for entry in _entries(command_root, _binding(command_root), 0):
        latest = entry['sequence']
        if entry['kind'] != 'main.ruling':
            continue
        replaced.update(entry['body']['supersedes'])
        if entry['sequence'] <= after or page_full:
            continue
        candidate = dict(entry, status='superseded')
        proposed = {'entries': entries + [candidate], 'last_sequence': entry['sequence']}
        if len(entries) == MAX_ENTRIES or len(json.dumps(proposed).encode()) > MAX_BYTES:
            page_full = True
            continue
        entries.append(candidate)
        last = entry['sequence']
    if after > latest:
        raise ValueError('cursor beyond this attempt inbox')
    for entry in entries:
        if entry['message_id'] not in replaced:
            entry['status'] = 'withdrawn' if entry['body'].get('withdrawal') else 'active'
    return {'entries': entries, 'last_sequence': last}


def fetch(after=0, *, command_root=None, event_root=None):
    configured_command, configured_event = roots()
    command_root = configured_command if command_root is None else command_root
    event_root = configured_event if event_root is None else event_root
    page = {'entries': [], 'last_sequence': after}
    binding = _binding(command_root)
    for entry in _entries(command_root, binding, after):
        number = entry['sequence']
        proposed = {'entries': page['entries'] + [entry], 'last_sequence': number}
        if len(json.dumps(proposed).encode()) > MAX_BYTES:
            break
        page = proposed
        if len(page['entries']) == MAX_ENTRIES:
            break
    # Evidence is explicitly untrusted at the host. Preserve a higher local
    # claim on a repeated fetch; only the manager decides whether it is valid.
    last = page['last_sequence']
    try:
        prior = _read(event_root, 'inbox-fetched.json', 1024)
    except FileNotFoundError:
        prior = None
    if prior is not None and prior.get('attempt_id') == binding['attempt_id'] and type(prior.get('last_sequence')) is int:
        last = max(last, prior['last_sequence'])
    document = dict(binding, last_sequence=last)
    directory = os.open(event_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        name = '.inbox-fetched.json.tmp'
        handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        with os.fdopen(handle, 'w') as output:
            json.dump(document, output)
            output.flush()
            os.fsync(output.fileno())
        os.rename(name, 'inbox-fetched.json', src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        os.close(directory)
    return page


def prompt(conversation=False):
    """The inbox addendum of a turn's prompt. CONVERSATION (092 M3): the turn's prompt already carries the Job's whole
    mail conversation, so the phase-start page's mail.message entries are not repeated in it (they stay delivered)."""
    try:
        document = _read(roots()[0], '.inbox-start.json')
    except FileNotFoundError:
        document = None
    page = None if document is None else {key: document[key] for key in ('entries', 'last_sequence')}
    if page is not None and conversation:
        page['entries'] = [entry for entry in page['entries'] if entry.get('kind') != 'mail.message']
    return '\n\n' + INSTRUCTIONS + CATCHUP_INSTRUCTIONS + ('\nPhase-start inbox: ' + json.dumps(page) if page else '')


# Two bounded opportunities cover a late post and a second post racing the first
# catch-up. They are part of the original invocation, never a fresh deadline.
CATCHUP_TURNS = 2
CATCHUP_ATTACHMENT = 'attachments/inbox-catchup.json'
EXIT_ATTACHMENT = 'attachments/inbox-exit.json'
CATCHUP_INSTRUCTIONS = '''
Every role (design, design-review, implementation, review and research) must read
its Job inbox after the delivered last_sequence and standing ruling history at
phase start, at every agent turn end and immediately before any terminal response
(proposal, verdict, request or unable). Page both reads until a page is empty.
Apply new entries or explain why not; escalate conflicting active rulings.
Before returning, list attachments/inbox-catchup.json in response.json and write
that bounded JSON attachment (at most 65536 bytes) with exactly these members:
{"last_sequence_read": 0, "last_ruling_sequence_read": 0, "entries": []}.
Use the actual last sequences read (0 for no entries/rulings). For every main
entry newer than the phase-start delivered cursor, entries must contain exactly
{"sequence": N, "disposition": "applied|not-applicable|escalated", "reason": "explanation"}.
Record your own handling; delivery alone is not comprehension. Ruling entries
also need handling. Continue from your cursors; read ruling history from 0 at
phase start so superseded rulings and active conflicts remain visible.
The worker may resume this same session at most twice for missed entries, under
the original deadline; remaining omissions are recorded as unread_at_exit.
'''


def catchup_state(root, outcomes):
    """Compare agent claims with delivered bytes, without advancing fetch evidence."""
    import worker_response
    command = roots()[0]
    binding = _binding(command)
    try:
        start = _read(command, '.inbox-start.json')['last_sequence']
    except FileNotFoundError:
        start = 0
    _response, files = worker_response.collect(root, outcomes)
    report = None
    invalid = None
    try:
        raw = files.get(CATCHUP_ATTACHMENT)
        if raw is not None:
            if len(raw) > MAX_BYTES:
                raise ValueError('catch-up attachment exceeds 65536 bytes')
            report = json.loads(raw, object_pairs_hook=worker_response._members)
            if type(report) is not dict or set(report) != {'last_sequence_read', 'last_ruling_sequence_read', 'entries'}:
                raise ValueError('invalid catch-up members')
            for key in ('last_sequence_read', 'last_ruling_sequence_read'):
                if type(report[key]) is not int or not 0 <= report[key] < 2**63:
                    raise ValueError('invalid catch-up cursor')
            if type(report['entries']) is not list:
                raise ValueError('invalid handling entries')
            seen = set()
            for item in report['entries']:
                if (type(item) is not dict or set(item) != {'sequence', 'disposition', 'reason'}
                        or type(item['sequence']) is not int or item['sequence'] <= start
                        or item['sequence'] > report['last_sequence_read'] or item['sequence'] in seen
                        or item['disposition'] not in ('applied', 'not-applicable', 'escalated')
                        or type(item['reason']) is not str or not item['reason'].strip() or len(item['reason']) > 4096):
                    raise ValueError('invalid entry handling')
                seen.add(item['sequence'])
    except (ValueError, TypeError, RecursionError, UnicodeError):
        invalid = 'invalid agent catch-up attachment'
        report = None
    cursor = report['last_sequence_read'] if report else 0
    ruling_cursor = report['last_ruling_sequence_read'] if report else 0
    handled = {item['sequence'] for item in report['entries']} if report else set()
    highest = highest_ruling = missing = 0
    unread = []
    delivered = {0}
    ruling_sequences = {0}
    for entry in _entries(command, binding, 0):
        number = entry['sequence']
        highest = number
        delivered.add(number)
        ruling = entry['kind'] == 'main.ruling'
        if ruling:
            highest_ruling = number
            ruling_sequences.add(number)
        if number > cursor or (ruling and number > ruling_cursor) or (number > start and number not in handled):
            missing += 1
            if len(unread) < MAX_ENTRIES and len(json.dumps(unread + [entry]).encode()) < MAX_BYTES:
                unread.append(entry)
    if cursor not in delivered or ruling_cursor not in ruling_sequences or not handled <= delivered:
        invalid = 'agent catch-up claims an undelivered sequence'
    return dict(last_sequence_read=cursor, last_ruling_sequence_read=ruling_cursor,
                highest_delivered_sequence=highest, highest_delivered_ruling_sequence=highest_ruling,
                missing_entries=missing, unread=unread, invalid=invalid,
                needs_catchup=bool(missing or invalid), agent_report_present=report is not None)


def catchup_prompt(state):
    return (CATCHUP_INSTRUCTIONS + '\nCatch up before returning the terminal response. '
            'These delivered entries remain unaccounted for; fetch further pages until empty.\n'
            + json.dumps({key: state[key] for key in ('last_sequence_read', 'last_ruling_sequence_read', 'unread', 'invalid')}))


def catchup_spent(root):
    return any(os.path.lexists(os.path.join(root, '.inbox-continuation-' + str(number) + '.json'))
               for number in range(1, CATCHUP_TURNS + 1))


def reserve_catchup(root, number):
    import worker_response
    with worker_response.opened(root, os.O_RDONLY | os.O_DIRECTORY) as directory:
        # Intent before dispatch; an uncertain replay cannot buy extra turns.
        with worker_response.opened('.inbox-continuation-' + str(number) + '.json',
                                    os.O_WRONLY | os.O_CREAT | os.O_EXCL, directory) as handle:
            os.fchmod(handle, 0o600)
            os.write(handle, b'{"reserved":true}\n')
            os.fsync(handle)
        os.fsync(directory)


def retain_exit(root, outcomes, state, turns, reason=None):
    """Adapter observation, separate from the agent's unchanged handling claims."""
    import worker_response
    response, _files = worker_response.collect(root, outcomes)
    document = {key: value for key, value in state.items() if key not in ('unread', 'needs_catchup')}
    document.update(schema='baton.inbox-exit/1', continuation_turns=turns,
                    unread_at_exit=state['needs_catchup'], reason=reason,
                    basis='agent claims and adapter delivery comparison; comprehension not verified')
    with worker_response.opened(root, os.O_RDONLY | os.O_DIRECTORY) as directory:
        try:
            os.mkdir('attachments', mode=0o700, dir_fd=directory)
        except FileExistsError:
            pass
        with worker_response.opened('attachments', os.O_RDONLY | os.O_DIRECTORY, directory) as attachments:
            _replace_json(attachments, 'inbox-exit.json', document)
        if EXIT_ATTACHMENT not in response['attachments']:
            response['attachments'].append(EXIT_ATTACHMENT)
        _replace_json(directory, 'response.json', response)


def _replace_json(directory, name, document):
    import worker_response
    temporary = '.' + name + '.inbox-tmp'
    with worker_response.opened(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, directory) as handle:
        os.fchmod(handle, 0o600)
        with os.fdopen(handle, 'w', closefd=False) as stream:
            json.dump(document, stream)
            stream.flush()
            os.fsync(handle)
    os.rename(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)


def resume_argv(argv, program, session, prompt):
    """Resume the explicitly observed session; never select a global latest one."""
    if type(session) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,255}', session):
        raise ValueError('provider session identity unavailable')
    prefix = argv[:-1]
    if program == 'codex':
        index = prefix.index('exec')
        if prefix[index + 1:index + 2] == ['resume']:
            # Job 05K: a turn that already resumed its thread continues it.
            return prefix[:-1] + [session, prompt]
        return prefix[:index + 1] + ['resume'] + prefix[index + 1:] + [session, prompt]
    if '--session-id' in prefix:
        prefix[prefix.index('--session-id')] = '--resume'
    elif '--resume' not in prefix:
        prefix += ['--resume', session]
    return prefix + [prompt]


def session_id(program, record):
    import worker_response
    try:
        if program == 'codex':
            event = json.loads(record.split(b'\n', 1)[0], object_pairs_hook=worker_response._members)
            return event.get('thread_id') if event.get('type') == 'thread.started' else None
        return json.loads(record, object_pairs_hook=worker_response._members).get('session_id')
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=INSTRUCTIONS, allow_abbrev=False)
    parser.add_argument('--after', type=int, default=0)
    parser.add_argument('--rulings', action='store_true', help='read standing ruling history without advancing the conversation cursor')
    args = parser.parse_args()
    print(json.dumps(rulings(args.after) if args.rulings else fetch(args.after)))
