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
# under the installed router (review 2026-12-15).
STEPS = dict(
    schedule=('baton-v12-stack job schedule {job} --instance {instance} --task TASK --acceptance TEXT'
              ' --job-scope PATH --source-commit COMMIT --request-file NEW_FILE'),
    status='baton-v12-stack job status {job} --instance {instance}',
    register=('baton-v12-stack catalog register-project --instance INSTANCE --project NEW_UUID --name NAME'
              ' --team TEAM_UUID --source SOURCE --request-id NEW_UUID'),
    # 05C (SCH-3c): a parked Job's tier and kind; a scheduled Job's retry at a tier.
    revise_tier='baton-v12-stack job revise {job} --instance {instance} --tier 2 --fit KIND --request-id NEW_UUID',
    replace_tier=('baton-v12-stack job replace-run {job} --instance {instance} --expect-run {run} --reason REASON'
                  ' --tier 2 --request-id NEW_UUID'),
)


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
    parser.add_argument('--tier', type=int, help='the starting cost tier (1 cheap and fast .. the model catalog\'s '
                        'highest); omitted, a design phase\'s proposal or 1. An owner tier always wins'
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
        raise FileRefusal('cannot read --from ' + path + ': ' + str(exc)) from None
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
        raise Refusal('--project ' + wanted + ' ' + reason + '; use one project UUID of: '
                      + (', '.join(row['project_uuid'] + ' (' + row['display_name'] + ')' for row in usable) or 'none'))
    if len(usable) == 1:
        return usable[0]['project_uuid'], usable[0]['source']
    if not usable:
        raise Refusal('this instance has no registered project for its installed source; register one with '
                      '`' + STEPS['register'] + '`')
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


def capture_one(authority, owner, entry):
    """('created' | 'replayed', receipt) for one checked entry."""
    project, source = select_project(authority, owner, entry['project'])
    work_id = authority.authority_uuid[:8] + '-W' + str(UUID(entry['request_id']).int)
    existed = authority.work_capture(work_id) is not None
    receipt = authority.capture_work(owner, project_uuid=project, source=source, display_name=entry['title'],
                                     objective=entry['objective'], operation_id=entry['request_id'],
                                     labels=tuple(entry['labels']))
    return ('replayed' if existed else 'created'), receipt


def _line(state, receipt, selector_path):
    return (state + ' parked Job ' + str(receipt.get('display_id')) + ' (' + receipt['work_id'] + '): '
            + receipt['display_name'] + '; start it with `' + STEPS['schedule'].format(job=receipt.get('display_id') or receipt['work_id'],
                                                                                 instance=selector_path) + '`')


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
                                                'with `' + STEPS['revise_tier'].format(job='J', instance=args.instance)
                                                + '`')
        entries = read_file(args.source_file)
    else:
        missing = [flag for flag, value in (('--title', args.title), ('--objective', args.objective),
                                            ('--request-id', args.request_id)) if value is None]
        if missing:
            raise command_errors.CommandRefusal(prog + ' requires ' + ', '.join(missing) + ' (or --from FILE)')
        entries = [_entry(dict(title=args.title, objective=args.objective, request_id=args.request_id,
                               labels=args.labels, project=args.project), 'job create')]
    _check_tier_fit(args)
    selector_path, owner, opened = _open(args.instance)
    results, refused = [], 0
    with opened as authority:
        for entry in entries:
            try:
                state, receipt = capture_one(authority, owner, entry)
                tiered = _record_tier_fit(selector_path, receipt['work_id'], args, 'job create')
                results.append(dict(state=state, request_id=entry['request_id'], receipt=dict(receipt, **tiered)))
            except Refusal as exc:
                if args.source_file is None:
                    raise
                refused += 1
                results.append(dict(state='refused', request_id=entry['request_id'], title=entry['title'], reason=str(exc)))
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
    _check_tier_fit(args)
    selector_path, owner, opened = _open(args.instance)
    with opened as authority:
        if args.title is None and args.objective is None:
            receipt = _parked(authority, args.work, selector_path)
        else:
            receipt = authority.revise_work(owner, work=args.work, operation_id=args.request_id,
                                            display_name=args.title, objective=args.objective)
    receipt = dict(receipt, **_record_tier_fit(selector_path, receipt['work_id'], args, 'job revise'))
    if args.json:
        print(json.dumps(receipt, sort_keys=True), file=stream)
    elif args.title is None and args.objective is None:
        print('revised Job ' + str(receipt.get('display_id')) + ' (' + receipt['work_id'] + ')'
              + _tier_fit_text(receipt) + '; `'
              + STEPS['status'].format(job=receipt.get('display_id') or receipt['work_id'], instance=selector_path)
              + '` shows it', file=stream)
    else:
        print('revised Job ' + str(receipt.get('display_id')) + ' (' + receipt['work_id'] + ') to revision '
              + str(receipt['revision']) + ': ' + receipt['display_name'] + '; `'
              + STEPS['status'].format(job=receipt.get('display_id') or receipt['work_id'], instance=selector_path)
              + '` shows every revision' + _tier_fit_text(receipt), file=stream)
    return 0


# -- 05C (SCH-3c): the owner's starting tier and the reserved task kind --------

def _check_tier_fit(args):
    """Refused before anything is recorded."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import cost_tier
    try:
        if args.tier is not None:
            cost_tier.check_tier(args.tier)
        if args.fit is not None:
            cost_tier.check_fit(args.fit)
    except ContractRefusal as refusal:
        raise command_errors.CommandRefusal(refusal.message + '; nothing was recorded') from refusal


def _parked(authority, work, selector_path):
    """A tier/fit-only revision: the Job must be captured, open and parked."""
    from baton_v12.authority import Refusal
    work_id = authority.resolve_work(work)
    shown = authority.work_display_id(work_id) or work_id
    captured = authority.work_capture(work_id)
    selected = authority.work_selection(work_id)
    if captured is None or selected is not None:
        run = authority.job_runs(work_id)['selected_job_id'] if selected is not None else None
        raise Refusal('Job ' + shown + ' is not a parked Job, and its tier and kind are revised only while parked; '
                      'retry a scheduled Job at another tier with `'
                      + STEPS['replace_tier'].format(job=shown, instance=selector_path, run=run or 'RUN') + '`')
    return dict(work_id=work_id, display_id=authority.work_display_id(work_id))


def _record_tier_fit(selector_path, work_id, args, origin):
    """Journal --tier/--fit in the Job store, keyed by the Job; {} when neither."""
    if args.tier is None and args.fit is None:
        return {}
    from baton_v12.job_manager import JobStore, cost_tier
    from tools import instance
    from tools.job_manager import _utc_clock
    selector = instance.read(selector_path)
    recorded = {}
    with JobStore.open(selector['job_store'], authority_uuid=selector['authority_uuid'],
                       incarnation='owner-job-tier', clock=_utc_clock()) as store:
        if args.tier is not None:
            recorded['tier'] = cost_tier.record_owner_tier(store, work_id=work_id, tier=args.tier,
                                                           request_id=args.request_id, origin=origin)['tier']
        if args.fit is not None:
            recorded['fit'] = cost_tier.record_fit(store, work_id=work_id, fit=args.fit,
                                                   request_id=args.request_id, origin=origin)['fit']
    return recorded


def _tier_fit_text(receipt):
    said = (('; starting cost tier ' + str(receipt['tier'])) if 'tier' in receipt else '') \
        + (('; task kind ' + str(receipt['fit'])) if 'fit' in receipt else '')
    return said


def main(argv, *, verb, prog=None, stream=None):
    """The installed entry: `job create` without --schedule (`verb` create)
    and `job revise J` (`verb` revise)."""
    if verb == 'create':
        return create_main(argv, prog=prog or 'baton-v12-stack job create', stream=stream)
    return revise_main(argv, prog=prog or 'baton-v12-stack job revise', stream=stream)
