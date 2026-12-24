"""Parked Job creation and revision (Job 015), over Authority capture.

`job create` records one parked Job (or many, `--from FILE`) with no Run;
`job schedule J` starts it. `job revise J` appends a title/objective
revision; `job status J` shows every revision. Owner decision 2026-12-15 in
DESIGN ("Parked Job nomination") governs revision.

Every request carries `--request-id`: a fresh UUID you generate; the same id
with the same arguments replays the original result; the same id with different
arguments refuses (`command_errors.REQUEST_ID_HELP`, ruling 035).

`--from FILE` is NOT atomic: the whole file is parsed and checked first, and
nothing is recorded if any entry is malformed. Each Job is then recorded in its
own Authority transaction under its own request id and gets its own result line
(created, replayed or refused). A refusal does not stop the others. Rerunning
the same file replays every recorded Job and retries only the refused ones.

FILE is JSON (a list of Jobs, or {"jobs": [...]}, each with `title`,
`objective`, `request_id` and optional `labels`, `project`) or plain text with
one Job per block. Blocks are separated by a line holding only `---`. A block
starts with `key: value` header lines (`title`, `request-id`, `project`,
`label` repeatable or `labels: a, b`). The objective follows the first blank
line and runs to the end of the block.
"""
import argparse
import json
import sys
from uuid import UUID

from tools import command_errors

REQUEST_ID_HELP = command_errors.REQUEST_ID_HELP
# Every command this module names, with its operands; the tests parse each one
# under the installed router (review 2026-12-15). 082: each is its exact words, rendered by `step` through the one
# renderer (a fresh request id, every operand quoted, `<placeholder>` blanks only for what the owner chooses).
STEPS = dict(
    register=('catalog', 'register-project', '--instance', '{instance}', '--project', '{project}', '--name', '<name>',
              '--team', '<team-uuid>', '--source', '<source>', '--request-id', '{request_id}'),
    # 05C (SCH-3c): a parked Job's tier and kind; a scheduled Job's retry at a tier.
    revise_tier=('job', 'revise', '{job}', '--instance', '{instance}', '--tier', '{tier}', '--fit', '{fit}', '--request-id', '{request_id}'),
    replace_tier=('job', 'replace-run', '{job}', '--instance', '{instance}', '--expect-run', '{run}', '--reason', '<reason>',
                  '--tier', '{tier}', '--request-id', '{request_id}'),
)


def step(name, **operands):
    """One named command in backticks (082: `command_line.inline` of its filled words); a new project's UUID is fresh;
    `status` is the archive table's Job-status argv (`job_archive.STEPS['view']`, the one definition)."""
    from baton_v12 import command_line
    if name == 'status':
        from baton_v12.job_manager import job_archive
        return job_archive.step('view', **operands)
    return command_line.inline(command_line.filled(STEPS[name], **dict(dict(project=command_line.fresh_request_id()), **operands)))


class FileRefusal(command_errors.CommandRefusal):
    """A `--from` file that cannot be read as Jobs; nothing was recorded."""


def _parser(prog, *, revise):
    parser = command_errors.ArgumentParser(prog=prog, description=__doc__.split('\n\n')[0])
    parser.add_argument('--instance', required=True)
    if revise:
        parser.add_argument('--work', required=True, help=argparse.SUPPRESS)
    parser.add_argument('--title', help='the Job name shown in lists and the TUI'
                        + ('; omitted keeps the current title' if revise else ''))
    parser.add_argument('--objective', help='what the Job must achieve'
                        + ('; omitted keeps the current objective' if revise else ''))
    command_errors.request_id(parser)
    # 05C (SCH-3c): the owner's starting cost tier and the Job's reserved task kind.
    parser.add_argument('--tier', type=int, help='the starting cost tier (1 everyday, 2 strong, 3 hard, or any tier the '
                        'instance\'s model catalog places, 0 included); omitted, a design phase\'s proposal or the instance\'s start tier (the catalog\'s everyday tier). '
                        'An owner tier always wins, and is how a Job asks for a lower tier'
                        + ('; omitted keeps the current one' if revise else ''))
    parser.add_argument('--fit', help='the Job\'s task kind, a short slug (reserved: shown, not yet used to pick '
                        'workers)' + ('; omitted keeps the current one' if revise else ''))
    if not revise:
        parser.add_argument('--label', dest='labels', action='append', default=[], help='an ordinary label (repeatable)')
        parser.add_argument('--project', help='project UUID or name; omitted selects the only registered project')
        parser.add_argument('--from', dest='source_file', metavar='FILE', help='record many Jobs: JSON or one Job per block')
    parser.add_argument('--json', action='store_true', help='print the receipts as JSON')
    return parser


def _request_id(value, where):
    try:
        parsed = UUID(value) if type(value) is str else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        raise FileRefusal(where + ': --request-id is ' + repr(value) + '; ' + REQUEST_ID_HELP
                          + ' (a canonical lowercase UUIDv4, e.g. from `uuidgen`)')
    return value


def _entry(raw, where):
    if type(raw) is not dict:
        raise FileRefusal(where + ': a Job is an object with title, objective and request_id')
    unknown = set(raw) - {'title', 'objective', 'request_id', 'labels', 'project'}
    if unknown:
        raise FileRefusal(where + ': unknown field(s) ' + ', '.join(sorted(unknown))
                          + '; a Job has title, objective, request_id, labels and project')
    for name in ('title', 'objective'):
        if type(raw.get(name)) is not str or not raw[name].strip():
            raise FileRefusal(where + ': ' + name + ' must be nonblank text')
    labels = raw.get('labels', [])
    if type(labels) is not list or any(type(label) is not str for label in labels):
        raise FileRefusal(where + ': labels must be a list of text')
    if raw.get('project') is not None and type(raw['project']) is not str:
        raise FileRefusal(where + ': project must be a project UUID or name')
    return dict(title=raw['title'], objective=raw['objective'], request_id=_request_id(raw.get('request_id'), where),
                labels=list(labels), project=raw.get('project'))


def _blocks(text, path):
    entries = []
    for number, block in enumerate(_split(text), 1):
        where = path + ' block ' + str(number)
        lines = block.split('\n')
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            continue
        fields, labels, index = {}, [], 0
        while index < len(lines) and lines[index].strip():
            key, colon, value = lines[index].partition(':')
            key, value = key.strip().lower(), value.strip()
            if not colon or key not in ('title', 'request-id', 'project', 'label', 'labels'):
                raise FileRefusal(where + ': header line ' + repr(lines[index]) + ' is not one of title:, request-id:, '
                                  'project:, label:, labels:; put a blank line before the objective')
            if key == 'label':
                labels.append(value)
            elif key == 'labels':
                labels += [one.strip() for one in value.split(',') if one.strip()]
            elif key in fields:
                raise FileRefusal(where + ': ' + key + ': appears twice')
            else:
                fields[key] = value
            index += 1
        objective = '\n'.join(lines[index:]).strip('\n')
        entries.append(_entry(dict(title=fields.get('title'), objective=objective, request_id=fields.get('request-id'),
                                   labels=labels, **({'project': fields['project']} if 'project' in fields else {})), where))
    return entries


def _split(text):
    block = []
    for line in text.split('\n'):
        if line.strip() == '---':
            yield '\n'.join(block)
            block = []
        else:
            block.append(line)
    yield '\n'.join(block)


def read_file(path):
    """Every Job in FILE, checked; refuses the whole file on any defect."""
    try:
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
    except (OSError, UnicodeError) as exc:
        from baton_v12 import command_line
        raise FileRefusal('cannot read ' + command_line.operand('--from', path) + ': ' + str(exc)) from None
    if text.lstrip().startswith(('[', '{')):
        try:
            document = json.loads(text)
        except ValueError as exc:
            raise FileRefusal(path + ' is not valid JSON: ' + str(exc)) from None
        jobs = document.get('jobs') if type(document) is dict else document
        if type(jobs) is not list:
            raise FileRefusal(path + ': JSON is a list of Jobs or {"jobs": [...]}')
        entries = [_entry(raw, path + ' Job ' + str(number)) for number, raw in enumerate(jobs, 1)]
    else:
        entries = _blocks(text, path)
    if not entries:
        raise FileRefusal(path + ' names no Jobs')
    seen = {}
    for number, entry in enumerate(entries, 1):
        if entry['request_id'] in seen:
            raise FileRefusal(path + ': Jobs ' + str(seen[entry['request_id']]) + ' and ' + str(number)
                              + ' share request id ' + entry['request_id'] + '; each Job needs its own')
        seen[entry['request_id']] = number
    return entries


def select_project(authority, owner, wanted):
    """(project UUID, registered source) for `--project`, or the only one."""
    from baton_v12.authority import Refusal
    usable = [dict(row) for row in authority.catalog_projects() if row['source'] in owner.sources]
    if wanted is not None:
        chosen = [row for row in usable if wanted in (row['project_uuid'], row['display_name'])]
        if len(chosen) == 1:
            return chosen[0]['project_uuid'], chosen[0]['source']
        reason = 'names ' + str(len(chosen)) + ' projects' if chosen else 'is not a registered project of this instance'
        from baton_v12 import command_line
        raise Refusal(command_line.operand('--project', wanted) + ' ' + reason + '; use one project UUID of: '
                      + (', '.join(row['project_uuid'] + ' (' + row['display_name'] + ')' for row in usable) or 'none'))
    if len(usable) == 1:
        return usable[0]['project_uuid'], usable[0]['source']
    if not usable:
        raise Refusal('this instance has no registered project for its installed source; register one with ' + step('register'))
    raise Refusal('this instance has ' + str(len(usable)) + ' projects; name one with --project: '
                  + ', '.join(row['project_uuid'] + ' (' + row['display_name'] + ')' for row in usable))


def _open(selector_path):
    from baton_v12.authority import Authority
    from tools import instance, project_catalog
    selector_path = instance.selector_path(selector_path)
    selector = instance.read(selector_path)
    instance.verify(selector)
    owner = project_catalog._authenticate(selector, selector_path)
    places = instance.layout(selector['destination'])
    return selector_path, owner, Authority.open(places['authority_store'], expected_authority_uuid=selector['authority_uuid'])


def work_number(operation_id):
    """THE ONE operation-UUID-to-Job-number rule (`-W<number>`, the canonical Job id after the Authority's prefix):
    the same under any Authority, so a capture is still recognised after a move (09N r3 K)."""
    return '-W' + str(UUID(operation_id).int)


def _work_of(authority, request_id):
    """The Job a `job create` request id names (the Authority's own rule)."""
    return authority.authority_uuid[:8] + work_number(request_id)


# Owner ruling 2026-12-16 (05Q review r6): ONE REQUEST ID, ONE COMPLETE
# REQUEST (`tools/owner_request.py`). The canonical argument set of each
# command, every omitted argument spelled None, and how a refusal names each.
CREATE_FLAGS = dict(project='--project', title='--title', objective='--objective', labels='--label', tier='--tier', fit='--fit')
REVISE_FLAGS = dict(job='the Job (J)', title='--title', objective='--objective', tier='--tier', fit='--fit')


def _earlier_records(jobs, request_id):
    """What a build before request bindings journalled in the Job store under
    this request id (`verb`, `work_id`, `tier`, `fit`), or None."""
    from baton_v12.job_manager import cost_tier
    held = cost_tier.requested(jobs.store, request_id)
    one = held['tier'] or held['fit']
    if one is None:
        return None
    return dict(verb=one.get('origin'), work_id=one.get('work_id'), tier=(held['tier'] or {}).get('tier'),
                fit=(held['fit'] or {}).get('fit'))


def _earlier_create(authority, jobs, work_id, entry):
    """`job create` as a build before bindings journalled it: the capture
    under the bare request id (title, objective, labels, the RESOLVED
    project) and the Job's tier and kind records. Whether --project was
    named or defaulted was not recorded, so only a --project naming another
    project differs."""
    records = _earlier_records(jobs, entry['request_id'])

    def earlier(acts):
        act = acts.get('ID')
        if (act is not None and act['kind'] != 'work-capture') or (act is None and acts):
            return None
        if records is not None and (records['verb'], records['work_id']) != ('job create', work_id):
            return dict(verb=records['verb'], arguments={}, completed=True)
        if act is None and records is None:
            return None
        known = dict(tier=records['tier'] if records else None, fit=records['fit'] if records else None)
        if act is not None:
            operands = act['operands']
            known.update(title=operands['display_name'], objective=operands['objective'], labels=operands['labels'])
            names = {operands['project_uuid']} | {row['display_name'] for row in authority.catalog_projects()
                                                  if row['project_uuid'] == operands['project_uuid']}
            if entry['project'] is not None and entry['project'] not in names:
                known['project'] = operands['project_uuid']
        return dict(verb='job create', arguments=known, completed=act is not None)
    return earlier


def _earlier_revise(jobs, request_id):
    """`job revise` as a build before bindings journalled it: the objective
    revision under the bare request id, and the Job's tier and kind records
    (a tier/kind-only revision journalled nothing else)."""
    records = _earlier_records(jobs, request_id)

    def earlier(acts):
        act = acts.get('ID')
        if (act is not None and act['kind'] != 'work-objective-revise') or (act is None and acts):
            return None
        if records is not None and records['verb'] != 'job revise':
            return dict(verb=records['verb'], arguments={}, completed=True)
        if act is None and records is None:
            return None
        operands = act['operands'] if act is not None else {}
        return dict(verb='job revise', completed=True, arguments=dict(
            job=operands.get('work_id') or records['work_id'], title=operands.get('display_name'),
            objective=operands.get('objective'), tier=records['tier'] if records else None,
            fit=records['fit'] if records else None))
    return earlier


def _asked(held, work_id, request_id):
    """The tier and kind a bound request asked, with the scale facts proved
    when it was bound: what `cost_tier.record_asked` journals. None when it
    asked neither."""
    asked = held['arguments']
    if asked.get('tier') is None and asked.get('fit') is None:
        return None
    return dict(held.get('attached') or {}, work_id=work_id, request_id=request_id, origin=held['verb'],
                tier=asked.get('tier'), fit=asked.get('fit'))


def _line(state, receipt, selector_path):
    return (state + ' parked Job ' + str(receipt.get('display_id')) + ' (' + receipt['work_id'] + '): '
            + receipt['display_name'] + '; start it with ' + _schedule(receipt.get('display_id') or receipt['work_id'], selector_path))


def _schedule(job, selector):
    """080 (review r1 K/C-e): `job schedule J`, built once (`templates.schedule_words`) and rendered by the one
    renderer, its selector quoted and its template label naming what to fill."""
    from baton_v12.job_manager import templates
    return command_errors.shown(templates.schedule_words(job, selector))


def create_main(argv, *, prog='baton-v12-stack job create', stream=None):
    from baton_v12.authority import Refusal
    stream = stream or sys.stdout
    args = _parser(prog, revise=False).parse_args(argv)
    if args.source_file is not None:
        if args.title is not None or args.objective is not None or args.request_id is not None or args.labels or args.project is not None:
            raise command_errors.CommandRefusal('--from FILE carries each Job\'s title, objective, request id, labels and '
                                                'project; drop --title/--objective/--request-id/--label/--project')
        if args.tier is not None or args.fit is not None:
            raise command_errors.CommandRefusal('--tier and --fit name one Job; record the file\'s Jobs, then set each '
                                                'with ' + step('revise_tier', job='<job>', instance=args.instance, tier=_or(args.tier, '<tier>'),
                                                                    fit=_or(args.fit, '<kind>')))
        entries = read_file(args.source_file)
    else:
        missing = [flag for flag, value in (('--title', args.title), ('--objective', args.objective),
                                            ('--request-id', args.request_id)) if value is None]
        if missing:
            raise command_errors.CommandRefusal(prog + ' requires ' + ', '.join(missing) + ' (or --from FILE)')
        entries = [_entry(dict(title=args.title, objective=args.objective, request_id=args.request_id,
                               labels=args.labels, project=args.project), 'job create')]
    from baton_v12.contracts import ContractRefusal
    from tools import owner_request
    selector_path, owner, opened = _open(args.instance)
    results, refused = [], 0
    with opened as authority, _Jobs(selector_path) as jobs:
        for entry in entries:
            try:
                # Owner ruling 2026-12-16 (05Q review r6). AUTHENTICATED
                # (`_open`), THEN THE WHOLE REQUEST IS MATCHED, THEN CURRENT
                # STATE. Nothing is journalled and nothing current is read
                # before the Authority answers what this request id is. An
                # id bound to exactly this request returns its receipt; one
                # that means anything else refuses, writing nothing; only a
                # NEW action is checked (catalog, kinds, projects) and it is
                # bound in the Authority transaction that captures the Job.
                from baton_v12.authority.labels import canonical_label_set
                request_id, work_id = entry['request_id'], _work_of(authority, entry['request_id'])
                request = dict(request_id=request_id, verb='job create', flags=CREATE_FLAGS,
                               arguments=dict(project=entry['project'], title=entry['title'], objective=entry['objective'],
                                              labels=list(canonical_label_set(entry['labels'])), tier=args.tier, fit=args.fit),
                               earlier=_earlier_create(authority, jobs, work_id, entry))
                held = owner_request.matched(authority, owner, **request)
                receipt = authority.operation_result(request_id) if held is not None else None
                if receipt is not None:
                    state = 'replayed'
                else:
                    attached = _checked(jobs, args, held)
                    project, source = select_project(authority, owner, entry['project'])
                    act = lambda: authority.capture_work(owner, project_uuid=project, source=source, display_name=entry['title'],
                                                         objective=entry['objective'], operation_id=request_id,
                                                         labels=tuple(entry['labels']))
                    held, created, receipt = owner_request.bound(authority, owner, **request, attached=attached, act=act)
                    state = 'created' if created else 'replayed'
                    receipt = receipt if created else authority.operation_result(request_id) or act()
                results.append(dict(state=state, request_id=request_id,
                                    receipt=dict(receipt, **_recorded(jobs, _asked(held, work_id, request_id)))))
            except (Refusal, ContractRefusal) as exc:
                said = exc.message if isinstance(exc, ContractRefusal) else str(exc)
                if args.source_file is None:
                    if isinstance(exc, ContractRefusal):
                        raise command_errors.relayed(exc, said + '; nothing was recorded') from exc
                    raise
                refused += 1
                from baton_v12 import exits
                held_exits = exits.exits_of(exc)
                results.append(dict(state='refused', request_id=entry['request_id'], title=entry['title'], reason=said,
                                    **({'exits': held_exits} if held_exits else {})))
    for result in results:
        if args.json:
            continue
        if result['state'] == 'refused':
            print('refused ' + result['request_id'] + ' (' + result['title'] + '): ' + result['reason'], file=stream)
        else:
            print(_line(result['state'], result['receipt'], selector_path) + _tier_fit_text(result['receipt']), file=stream)
    if args.json:
        print(json.dumps(results if args.source_file is not None else results[0]['receipt'], sort_keys=True), file=stream)
    if refused:
        print(str(refused) + ' of ' + str(len(results)) + ' Jobs refused; fix them in ' + args.source_file
              + ' and rerun it: recorded Jobs replay unchanged', file=sys.stderr)
        return 1
    return 0


def revise_main(argv, *, prog='baton-v12-stack job revise', stream=None):
    stream = stream or sys.stdout
    args = _parser(prog, revise=True).parse_args(argv)
    if args.request_id is None:
        raise command_errors.CommandRefusal(prog + ' requires --request-id: ' + REQUEST_ID_HELP)
    if args.title is None and args.objective is None and args.tier is None and args.fit is None:
        raise command_errors.CommandRefusal(prog + ' requires --title, --objective, --tier or --fit')
    _request_id(args.request_id, prog)
    from baton_v12.contracts import ContractRefusal
    from tools import owner_request
    selector_path, owner, opened = _open(args.instance)
    textual = args.title is not None or args.objective is not None
    with opened as authority, _Jobs(selector_path) as jobs:
        try:
            # Owner ruling 2026-12-16 (05Q review r6): authenticated, then
            # the whole request is matched in one Authority transaction,
            # then current state. An id bound to exactly this request
            # returns its receipt whatever became of the Job since
            # (scheduled, no longer parked, another catalog); one that
            # means another command or other arguments refuses and nothing
            # is written; only a NEW revision is checked, and it is bound in
            # the Authority transaction that revises (or, for a tier/kind-
            # only one, that proves the Job is still parked).
            work_id = authority.resolve_work(args.work)
            shown = dict(work_id=work_id, display_id=authority.work_display_id(work_id))
            request = dict(request_id=args.request_id, verb='job revise', flags=REVISE_FLAGS,
                           arguments=dict(job=work_id, title=args.title, objective=args.objective, tier=args.tier, fit=args.fit),
                           earlier=_earlier_revise(jobs, args.request_id))
            if textual:
                act = lambda: authority.revise_work(owner, work=work_id, operation_id=args.request_id,
                                                    display_name=args.title, objective=args.objective)
            else:
                act = lambda: _parked(authority, work_id, selector_path, args.tier)
            held = owner_request.matched(authority, owner, **request)
            receipt = (authority.operation_result(args.request_id) if textual else shown) if held is not None else None
            if receipt is None:
                if not textual:
                    _parked(authority, work_id, selector_path, args.tier)
                held, created, receipt = owner_request.bound(authority, owner, **request, attached=_checked(jobs, args, held),
                                                             act=act)
                receipt = receipt if created else (authority.operation_result(args.request_id) or act() if textual else shown)
            receipt = dict(receipt, **_recorded(jobs, _asked(held, work_id, args.request_id)))
        except ContractRefusal as refusal:
            raise command_errors.relayed(refusal, refusal.message + '; nothing was recorded') from refusal
    if args.json:
        print(json.dumps(receipt, sort_keys=True), file=stream)
    elif args.title is None and args.objective is None:
        print('revised Job ' + str(receipt.get('display_id')) + ' (' + receipt['work_id'] + ')'
              + _tier_fit_text(receipt) + '; '
              + step('status', job=receipt.get('display_id') or receipt['work_id'], instance=selector_path)
              + ' shows it', file=stream)
    else:
        print('revised Job ' + str(receipt.get('display_id')) + ' (' + receipt['work_id'] + ') to revision '
              + str(receipt['revision']) + ': ' + receipt['display_name'] + '; '
              + step('status', job=receipt.get('display_id') or receipt['work_id'], instance=selector_path)
              + ' shows every revision' + _tier_fit_text(receipt), file=stream)
    return 0


# -- 05C (SCH-3c): the owner's starting tier and the reserved task kind --------

class _Jobs:
    """The instance's Job store for one command: opened when it exists, and
    created only when a tier or kind is about to be recorded (a refused
    request leaves no store behind)."""

    def __init__(self, selector_path):
        from contextlib import ExitStack
        from tools import instance
        self.selector, self.store, self._opened = instance.read(selector_path), None, ExitStack()

    def __enter__(self):
        from tools import instance
        # 06C review r2 D: the one absence rule; an inaccessible store refuses instead of reading as absent.
        if instance.job_store_place(self.selector) is not None:
            self.ensure()
        return self

    def __exit__(self, *raised):
        self._opened.close()

    def ensure(self):
        if self.store is None:
            from baton_v12.job_manager import JobStore
            from tools.job_manager import _utc_clock
            self.store = self._opened.enter_context(JobStore.open(
                self.selector['job_store'], authority_uuid=self.selector['authority_uuid'],
                incarnation='owner-job-tier', clock=_utc_clock()))
        return self.store


def _checked(jobs, args, held):
    """THE CURRENT-STATE CHECKS OF A NEW ACTION, made after the request was
    matched and before it is bound: the kind against the catalog's kinds;
    the tier against THE ONE SCALE it is recorded under
    (`cost_tier.owner_scale` -- 05Q review r3, r4 (a) and owner ruling R2).
    Returns the scale facts the binding keeps, so an exact retry journals
    the tier without asking again; None when no tier is named. `held`: a
    request a build before bindings left unfinished keeps the tier it
    already recorded."""
    from baton_v12.job_manager import cost_tier
    if held is not None:
        return None
    if args.fit is not None:
        cost_tier.check_fit(args.fit)
    if args.tier is None:
        return None
    return checked_tier(jobs.store, jobs.selector['destination'], args.tier)


def checked_tier(store, destination, tier, *, nothing='recorded'):
    """THE ONE CHECK of an owner tier before a request is bound (`job create`, `job revise`, `job load`): `tier`
    against THE ONE SCALE it is recorded under (`cost_tier.owner_scale`, with the configured pool a refresh has
    already re-derived). Returns the scale facts the binding keeps (`attached`), which `cost_tier.record_asked`
    journals with the tier, so a retry records it without asking again. `nothing`: what the refused command did not do
    (`replace-run`: replaced), for its rerun advice."""
    from baton_v12.job_manager import cost_tier
    from tools import pool
    rerun = 'rerun this command (nothing was ' + nothing + ', so the same --request-id is still unused)'
    scale = cost_tier.owner_scale(store, destination, rerun=rerun,
                                  configured=lambda: pool.configured_scale(destination, store=store))
    cost_tier.check_tier(tier, tiers=scale['tiers'], instance=scale.get('instance'))
    return dict(catalog_version=scale['version'],
                **({'awaits_generation': scale['awaits_generation']} if scale.get('awaits_generation') else {}))


def _recorded(jobs, held):
    """The receipt members of what the request asked: its tier and kind
    records, journalled in one act or replayed; {} when it asked neither."""
    if held is None:
        return {}
    from baton_v12.job_manager import cost_tier
    store = jobs.ensure()
    tier, fit = cost_tier.record_asked(store, held)
    recorded = {}
    if tier is not None:
        recorded['tier'] = tier['tier']
        waiting = cost_tier.awaited(store, held['work_id'])
        if waiting is not None and waiting.get('request_id') == held['request_id']:
            # Review r4 (a): accepted for the refreshed pool; applied
            # once the next start activates it.
            recorded['tier_awaits_pool_generation'] = waiting['awaits_generation']
    if fit is not None:
        recorded['fit'] = fit['fit']
    return recorded


def _or(value, blank):
    """The operand the owner gave, else the template blank naming it."""
    return blank if value is None else value


def _parked(authority, work, selector_path, tier=None):
    """A tier/fit-only revision: the Job must be captured, open and parked."""
    from baton_v12.authority import Refusal
    work_id = authority.resolve_work(work)
    shown = authority.work_display_id(work_id) or work_id
    captured = authority.work_capture(work_id)
    selected = authority.work_selection(work_id)
    if captured is None or selected is not None:
        run = authority.job_runs(work_id)['selected_job_id'] if selected is not None else None
        raise Refusal('Job ' + shown + ' is not a parked Job, and its tier and kind are revised only while parked; '
                      'retry a scheduled Job at another tier with '
                      + step('replace_tier', job=shown, instance=selector_path, run=run or '<run>', tier=_or(tier, '<tier>')))
    return dict(work_id=work_id, display_id=authority.work_display_id(work_id))


def _tier_fit_text(receipt):
    said = (('; starting cost tier ' + str(receipt['tier'])
             + (' (recorded for the refreshed pool generation ' + str(receipt['tier_awaits_pool_generation'])
                + ': its Runs start once the next stack start activates it)' if 'tier_awaits_pool_generation' in receipt else ''))
            if 'tier' in receipt else '') \
        + (('; task kind ' + str(receipt['fit'])) if 'fit' in receipt else '')
    return said


def main(argv, *, verb, prog=None, stream=None):
    """The installed entry: `job create` without --schedule (`verb` create)
    and `job revise J` (`verb` revise)."""
    if verb == 'create':
        return create_main(argv, prog=prog or 'baton-v12-stack job create', stream=stream)
    return revise_main(argv, prog=prog or 'baton-v12-stack job revise', stream=stream)
