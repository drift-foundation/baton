"""`job export` and `job load`: the release upgrade path (Job 06C; DESIGN DEP-3a).

Owner rulings 2026-12-17 and 2026-12-19: a team moves to a new release by
exporting its Jobs, installing the new release fresh and loading them. Baton
loads its OWN current export version only; a file of any other version is
converted by an importer first (no built-in conversion chain). Jobs only:
no Run, evidence record, credential, pool or catalog configuration is carried.

`job export --instance I --output FILE` is read-only. Owner ruling 2026-12-20
(option A): it is the one command that reads an instance an EARLIER release
installed (stores in the formats `source_formats` names), so the NEW release's export reads the old
instance; it verifies no runtime, opens the stores read-only through
`instance.read_stores` and starts, stops, migrates and writes nothing there.
Every old-format rule lives here and in the load, nowhere else.
`job load --instance I --input FILE --request-id O` checks the whole file,
then records every new Job in one Authority transaction (`Authority.load_works`).
A Job already present with the same content is left unchanged; one present
with other content, or whose display ID another Job holds, refuses the load.
08Y (owner ruling 2026-12-21, superseding 06C's "archive visibility not
carried"): an archived Job carries `archived_at`, read from the Job
store's archive journal (`job_archive.states`, the read the status projection
uses); the load records it through the archive owner and mirrors it. 093
(owner 2026-12-22): open or closed alike; an archived open Job with a recorded
integration is carried closed satisfying on it (`job_archive.integration_closure`).
084S (owner 2026-12-21, no default template): each Job carries its `template` (`job_template`: its latest Run's in
the Authority's Run selection, MANUAL's `research.TEMPLATE` included, else the one a load recorded on it; null for a
Job that never had a Run). `job load` refuses an entry without the member or with null (naming every such Job and
the member to set), records design-code/1 as design-code/2, refuses a template the destination neither carries nor
has installed (naming `template add`), and records it on the Job in the Job store's journal (`job.template`).
The schema is v12/docs/job-export.schema.json, described in v12/docs/JOB-EXPORT.md (both ship in a release).
"""
import hashlib
import json
import sys

from tools import cli_renames, command_errors

SCHEMA = 'baton.v12.job-export'
EXPORT_VERSION = 1
STATES = ('open', 'closed')
# Every member of one exported Job, in the schema's order; nothing else is written or accepted.
JOB_MEMBERS = ('job_id', 'display_id', 'title', 'objective', 'tier', 'fit', 'template', 'labels', 'tags',
               'prerequisites', 'state', 'outcome', 'rationale', 'evidence', 'threads', 'messages')
# 08Y: optional members, written only when they hold something; a file without them means what it meant before.
OPTIONAL_JOB_MEMBERS = ('archived_at',)
FILE_MEMBERS = ('schema', 'export_version', 'app_version', 'source_authority_uuid', 'exported_at', 'jobs')
# Delivering evidence that names the same thing in every instance: a main commit, a Job (IDs are kept), or (08X) the
# owner's own statement, attributed to the stating owner participant.
CARRIED_EVIDENCE = ('main-commit', 'work', 'owner-statement')
LOAD_FLAGS = dict(input='--input', project='--project')
# Owner ruling 2026-12-20 (option A): `job export` reads an instance any release installed whose stores are in the formats
# this release reads. Named by format, never by release number (07J: the version lives in VERSION alone).
def source_formats():
    from baton_v12.authority import schema as authority_schema
    from baton_v12.job_manager.store import EXPORT_READABLE
    # Job 09C (084L DEP-3a): the Job store formats `_read_jobs` reads, the previous release's included.
    return ('Authority store schema ' + str(authority_schema.SCHEMA_VERSION) + ' and Job store schema '
            + ' or '.join(str(version) for version in EXPORT_READABLE))


class LoadRefusal(command_errors.CommandRefusal):
    """A file `job load` cannot load; nothing was recorded."""


def _refuse(message):
    raise LoadRefusal(message + '; nothing was loaded')


# -- one Job, as exported -----------------------------------------------------

# 084S: the Job store journal record of the template `job load` recorded on a Job (one per Job: a load never changes
# an existing Job), read back by `job_template`.
KIND_TEMPLATE = 'job.template'
# Owner 2026-12-21: design-code/1 is retired; a loaded Job that used it continues as design-code/2.
RETIRED_TEMPLATES = {'design-code/1': 'design-code/2'}


def _template_record(work_id):
    return KIND_TEMPLATE + ':' + work_id


def run_template(store, run):
    """084S: the template Run RUN was created under, as an operator types it (`implementation-review/4`,
    `research.TEMPLATE` for a MANUAL Run), or None: its creation's (a retry's through its origin,
    `stage_roles.origin_job`), else its retained request (a creation interrupted before it was recorded)."""
    from baton_v12.job_manager import creation, creation_requests, request_acceptance, research, stage_roles, templates
    if request_acceptance.is_manual_request(store, run):
        return research.TEMPLATE
    version = creation.template_version_of(store, stage_roles.origin_job(store, run) or run)
    if version is None:
        version = ((creation_requests.retained_request(store, run) or {}).get('request') or {}).get('template')
    return None if version is None else templates.short_name(version)


def job_template(authority, store, work_id):
    """084S: THE JOB'S TEMPLATE: its latest Run's (the Authority's Run selection history, `job_runs`; a refused
    reservation is no Run), else the one `job load` recorded on it (`job.template`); None for a Job that never had a
    Run, which a load refuses until the file names one."""
    from baton_v12.job_manager import cost_tier
    if store is None:
        return None
    for entry in reversed(authority.job_runs(work_id)['history']):
        held = run_template(store, entry['job_id'])
        if held is not None:
            return held
    return (cost_tier.committed_result(store, _template_record(work_id)) or {}).get('template')


def _closure(work):
    """(outcome, the owner's prose, carried evidence or None) of a closed Job (review C-c). Receipt and Run
    identities of the source instance are not carried: an acceptance line is dropped, and a satisfied-elsewhere
    closure citing a Run (07H) is carried as `satisfying` with its prose."""
    from baton_v12.authority import satisfied_elsewhere
    from tools import disposition_command
    if work['outcome'] == satisfied_elsewhere.OUTCOME:
        prose, cited = satisfied_elsewhere.parse(work['rationale'], work['work_id'])
        if cited['kind'] in CARRIED_EVIDENCE:
            return work['outcome'], prose, dict(kind=cited['kind'], reference=cited['reference'])
        return 'satisfying', prose, None
    return work['outcome'], disposition_command._rationale_parts(work['rationale'])[0], None


def archives(store):
    """`{work_id: latest visibility receipt}` of the Job store (`store` None: no Job store, nothing archived)."""
    from baton_v12.job_manager import job_archive
    return job_archive.states(store) if store is not None else {}


def job_document(authority, store, work_id, archived, repair=False):
    """One Job's carried fields, read through the Authority's read API and the
    Job store's tier, kind and creation readers (`store` None: an instance with no Job store).
    `archived`: `archives(store)`, read once per command. `repair` (export only, 093): an ARCHIVED open Job with a
    recorded integration (an earlier finish archived it open) is carried closed satisfying on it, as `job finish`
    closes it; a load compares the destination's own Jobs as they are."""
    from baton_v12.job_manager import cost_tier, job_archive
    work = authority.project_work(work_id)
    from baton_v12.job_manager import work_views
    text = work_views.job_text(authority, store, work_id)
    title, objective = text['title'], text['objective']
    said = authority.work_discussion(work_id)
    receipt = archived.get(work_id)
    integrated = (job_archive.integration_closure(store, work_id) if repair and work['status'] == 'open' and receipt
                  and receipt['archived'] else None)
    if integrated is not None:
        # 093 (PushCoin D57): carried closed satisfying with the prose `job finish` closes it with; the acceptance line
        # (source Run and candidate identities) is never carried.
        work = dict(work, status='closed', outcome='satisfying', rationale=integrated['rationale'])
    closed = work['status'] != 'open'
    outcome, rationale, evidence = _closure(work) if closed else (None, None, None)
    # 093 (owner 2026-12-22, "we want to carry over archive"): the archive is carried whatever the close state.
    return dict(job_id=work_id, display_id=work['display_id'], title=title, objective=objective,
                tier=(cost_tier.owner_tier(store, work_id) or {}).get('tier') if store is not None else None,
                fit=cost_tier.fit_of(store, work_id) if store is not None else None,
                template=job_template(authority, store, work_id),
                labels=list(work['labels']),
                tags=[dict(key=tag['key'], value=tag['value']) for tag in authority.work_tags(work_id)['tags']],
                prerequisites=[edge['requires'] for edge in authority.prerequisites(work_id)['edges'] if not edge['removal']],
                state='closed' if closed else 'open', outcome=outcome, rationale=rationale, evidence=evidence,
                threads=[dict(name=thread['thread'], opened_by=thread['opened_by'], opened_at=thread['opened_at'])
                         for thread in said['threads']],
                # Publication order across every thread (review C-b).
                messages=[dict(thread=post['thread'], author=post['author'], at=post['recorded_at'], body=post['body'])
                          for post in said['posts']],
                **({'archived_at': receipt['recorded_at']} if receipt and receipt['archived'] else {}))


# The placeholder the export's next step names for the fresh instance's directory.
NEW_INSTANCE_DIR = 'NEW_INSTANCE_DIR'
# 084L2: the words its next step's request id leaves to fill; both blanks of `load_argv`.
NEW_UUID = 'NEW_UUID'
LOAD_FILL = (NEW_INSTANCE_DIR, NEW_UUID)


def _load(target):
    """Review r3 K, 084L2: THE ONE `job load` of an exported file TARGET: the FRESH instance's places (its own installed
    command, `instance.own_argv`) and the words, its directory and request id left blank (`LOAD_FILL`)."""
    from tools import instance
    return instance.layout(NEW_INSTANCE_DIR), ['job', 'load', '--input', target, '--request-id', NEW_UUID]


def load_argv(target):
    """`_load` as an argv: the converter's refusal carries it as an exit; the export's next step prints the same."""
    from tools import instance
    return instance.own_argv(*_load(target))


def _installed(words):
    """Review r2 K: a printed command, as this installed release runs it (`command_errors.installed_argv`)."""
    import shlex
    return shlex.join(command_errors.installed_argv(words))


# -- job export ---------------------------------------------------------------

def _export_parser(prog):
    parser = command_errors.ArgumentParser(prog=prog, description='Write every Job of the instance (open, parked, '
                                           'closed and archived) to one versioned JSON file; read-only. It also reads '
                                           'an instance an earlier release installed whose stores are in the formats this release reads (' + source_formats()
                                           + ').')
    parser.add_argument('--instance', required=True, help='the instance.json of the instance to read, of this release '
                        'or an earlier one; nothing in it is started, stopped, migrated or written')
    parser.add_argument('--output', required=True, metavar='FILE',
                        help='a NEW file outside the instance directory (mode 0600; an existing file is refused)')
    return parser


def _read_jobs(selector, path):
    """Every Job of the instance, through the shared read-only opener (`instance.read_stores`). Owner ruling
    2026-12-20 (option A): the one command that reads an instance an EARLIER release installed, so its runtime is
    not verified; a store it cannot read is refused, naming why, and nothing is written."""
    from baton_v12.authority import Refusal
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import store as job_store
    from tools import instance
    try:
        with instance.read_stores(selector, incarnation='job-export', readable=job_store.EXPORT_READABLE) as (authority, store):
            archived = archives(store)
            return [job_document(authority, store, work_id, archived, repair=True) for work_id in authority.works_with_labels()]
    except (Refusal, ContractRefusal, instance.InstanceRefusal) as exc:
        raise command_errors.CommandRefusal(
            'this `job export` cannot read the instance at ' + path + ': ' + str(getattr(exc, 'message', None) or exc)
            + '. It reads an instance whose stores are in the formats this release reads (' + source_formats() + '), opening them '
            'read-only; an earlier store is exported by an importer written against docs/JOB-EXPORT.md. Nothing was '
            'written') from exc


def export_main(argv, *, prog=None, stream=None):
    import os
    from datetime import datetime, timezone
    from tools import build_stamp, instance, job_finish
    stream = stream or sys.stdout
    prog = prog or cli_renames.spelled(['job', 'export'])
    args = _export_parser(prog).parse_args(argv)
    # Option A: never `instance.selector_path`, which verifies the runtime an earlier release installed.
    path = os.path.abspath(args.instance)
    selector = instance.read(path)
    again = command_errors.installed_argv(['job', 'export', '--instance', path, '--output', 'FILE'])
    directory, held = job_finish.open_new_output(args.output, '--output', selector['destination'], again, 'the export')
    try:
        jobs = _read_jobs(selector, path)
        document = dict(schema=SCHEMA, export_version=EXPORT_VERSION,
                        app_version=build_stamp.stamped(observe=False).get('version'),
                        source_authority_uuid=selector['authority_uuid'],
                        exported_at=datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                        jobs=jobs)
        data = (json.dumps(document, indent=1, sort_keys=True, ensure_ascii=False) + '\n').encode('utf-8')
        name = os.path.basename(args.output)
        job_finish._write_new(directory, name, data)
    finally:
        os.close(directory)
    target = os.path.join(held, name)
    print('exported ' + str(len(jobs)) + ' Jobs (' + str(sum(job['state'] == 'closed' for job in jobs)) + ' closed, '
          + str(sum('archived_at' in job for job in jobs)) + ' archived) to '
          + target + ' (sha256 ' + hashlib.sha256(data).hexdigest() + ', export version ' + str(EXPORT_VERSION) + ')',
          file=stream)
    # 084S (review r2): a Job with a null template is refused by the load, so the export names those edits first.
    unnamed = unnamed_templates(target, jobs)
    if unnamed:
        print('first, ' + unnamed + '; `job load` refuses the file until then', file=stream)
    # Review r3 K: the load runs on the FRESH instance, so it names that instance's own installed command.
    print(('then' if unnamed else 'next') + ', with this release installed fresh, replace NEW_INSTANCE_DIR with the directory holding its '
          'instance.json and run: ' + instance.own_command(*_load(target)) + ' (NEW_UUID from uuidgen)',
          file=stream)
    return 0


# -- job load: the file -------------------------------------------------------

def _text(value, where, *, nullable=False):
    if value is None and nullable:
        return value
    if type(value) is not str or not value.strip():
        _refuse(where + ' must be nonblank text')
    return value


def _list(value, where):
    if type(value) is not list:
        _refuse(where + ' must be a list')
    return value


def _members(value, members, where, optional=()):
    if type(value) is not dict:
        _refuse(where + ' must be an object')
    if not set(members) <= set(value) <= set(members) | set(optional):
        missing, extra = sorted(set(members) - set(value)), sorted(set(value) - set(members) - set(optional))
        _refuse(where + (' lacks ' + ', '.join(missing) if missing else '') + (' and' if missing and extra else '')
                + (' has unknown member(s) ' + ', '.join(extra) if extra else '') + ' (export version '
                + str(EXPORT_VERSION) + ' members: ' + ', '.join(members)
                + ('; optional: ' + ', '.join(optional) if optional else '') + ')')
    return value


def _job(raw, where):
    if type(raw) is dict and 'template' not in raw:
        # 084S (owner 2026-12-21): there is no default template; a missing member is refused with every other Job
        # naming none (`read_export`, `unnamed_templates`).
        raw = dict(raw, template=None)
    job = _members(raw, JOB_MEMBERS, where, OPTIONAL_JOB_MEMBERS)
    _text(job['job_id'], where + ' job_id')
    where = where + ' (' + job['job_id'] + ')'
    _text(job['display_id'], where + ' display_id', nullable=True)
    for name in ('title', 'objective'):
        if type(job[name]) is not str or not job[name].strip():
            _refuse(where + ' has no ' + name + ' (the source instance did not record one); write one into the file, '
                    'or remove this Job from it, then rerun the load')
    if job['tier'] is not None and type(job['tier']) is not int:
        _refuse(where + ' tier must be an integer or null')
    _text(job['fit'], where + ' fit', nullable=True)
    job['template'] = _template_of(job['template'], where)
    for name in ('labels', 'prerequisites'):
        for one in _list(job[name], where + ' ' + name):
            _text(one, where + ' ' + name + ' entry')
    for tag in _list(job['tags'], where + ' tags'):
        _members(tag, ('key', 'value'), where + ' tag')
        _text(tag['key'], where + ' tag key')
        _text(tag['value'], where + ' tag value')
    if job['state'] not in STATES:
        _refuse(where + ' state is ' + repr(job['state']) + '; it is one of ' + ', '.join(STATES))
    closed = job['state'] == 'closed'
    for name in ('outcome', 'rationale'):
        if closed:
            _text(job[name], where + ' ' + name)
        elif job[name] is not None:
            _refuse(where + ' is open, so its ' + name + ' is null')
    evidence = job['evidence']
    if (job['outcome'] == 'satisfied-elsewhere') != (evidence is not None):
        _refuse(where + ' carries evidence exactly when its outcome is satisfied-elsewhere')
    if evidence is not None:
        _members(evidence, ('kind', 'reference'), where + ' evidence')
        if evidence['kind'] not in CARRIED_EVIDENCE:
            _refuse(where + ' evidence kind is ' + repr(evidence['kind']) + '; it is one of ' + ', '.join(CARRIED_EVIDENCE))
        _text(evidence['reference'], where + ' evidence reference')
    if job.get('archived_at') is not None:
        from baton_v12.authority import Refusal
        from baton_v12.authority.identity import check_timestamp
        try:
            check_timestamp(job['archived_at'], what='archived_at')
        except Refusal as exc:
            _refuse(where + ' ' + str(getattr(exc, 'message', None) or exc))
    names = set()
    for thread in _list(job['threads'], where + ' threads'):
        _members(thread, ('name', 'opened_by', 'opened_at'), where + ' thread')
        for name in ('name', 'opened_by', 'opened_at'):
            _text(thread[name], where + ' thread ' + name)
        names.add(thread['name'])
    for message in _list(job['messages'], where + ' messages'):
        _members(message, ('thread', 'author', 'at', 'body'), where + ' message')
        for name in ('thread', 'author', 'at', 'body'):
            _text(message[name], where + ' message ' + name)
        if message['thread'] not in names:
            _refuse(where + ' has a message in thread ' + repr(message['thread']) + ', which its threads do not list')
    return job


def _template_of(value, where):
    """084S: a Job entry's template, as `job_template` writes it: `NAME/N` (an exact built-in version is read as its
    short name), `research.TEMPLATE` for a MANUAL Job, or null, which `read_export` refuses with every Job lacking
    one; design-code/1 is read as design-code/2 (`RETIRED_TEMPLATES`)."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import research, templates
    if value is None or value == research.TEMPLATE:
        return value
    _text(value, where + ' template')
    named = templates.short_name(value)
    try:
        templates.versioned(named, 'a Job\'s template')
    except ContractRefusal as exc:
        _refuse(where + ' template: ' + exc.message)
    return RETIRED_TEMPLATES.get(named, named)


def _check_templates(jobs, destination, selector_path, path):
    """084S: before anything is written, every template a new Job names is one this instance can resolve: a built-in
    of this release (MANUAL's `research.TEMPLATE` included), or a team template installed in it (`template add`,
    INSTALL's step before the load). A built-in's name with a number this release lacks cannot be installed, so it is
    refused naming the built-ins instead."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import research, templates
    named = sorted({job['template'] for job in jobs} - set(templates.BUILTINS) - {research.TEMPLATE})
    if not named:
        return
    def jobs_of(one):
        return one + ' (Job ' + ', '.join(job['job_id'] for job in jobs if job['template'] == one) + ')'
    builtin = [one for one in named if templates.reserved_name(templates.versioned(one, 'a Job\'s template')[0])]
    if builtin:
        _refuse(path + ' names ' + ', '.join(jobs_of(one) for one in builtin) + ', a built-in template this release '
                'does not carry (it carries ' + ', '.join(sorted(templates.BUILTINS)) + ' and ' + research.TEMPLATE
                + '); set that Job\'s template in the file to one of them, then rerun the load')
    try:
        installed = templates.installed_templates(destination)
    except (ContractRefusal, OSError) as exc:
        _refuse('cannot read the templates installed in this instance: ' + str(getattr(exc, 'message', None) or exc))
    missing = [one for one in named if one not in installed]
    if missing:
        from baton_v12.exits import attach, exit
        words = ['template', 'add', '<file>', '--instance', selector_path]
        raise attach(LoadRefusal(path + ' names the template(s) ' + ', '.join(jobs_of(one) for one in missing)
                                 + ', which this instance neither carries nor has installed. Install each team '
                                 'template first: ' + _installed(words) + ', then rerun this load; or set that Job\'s '
                                 'template in the file to one `template list` names; nothing was loaded'),
                     [exit('template-add', command_errors.installed_argv(words), 'install the team template', ['<file>'])])


def _record_templates(jobs, store, request_id):
    """084S: the template of each Job THIS load recorded, on the Job (the Job store journal, `job.template`, through
    `cost_tier.journal_once`), or its replay; a rerun of the same command completes an interrupted load."""
    from baton_v12.job_manager import cost_tier
    for job in jobs:
        operands = dict(work_id=job['job_id'], template=job['template'])
        cost_tier.journal_once(store, _template_record(job['job_id']), KIND_TEMPLATE, operands,
                               dict(operands, kind=KIND_TEMPLATE, origin='job load', request_id=request_id,
                                    recorded_at=store._now()))


def unnamed_templates(path, jobs):
    """084S: the instruction naming every Job of JOBS whose template is missing or null in the file PATH, or None.
    Printed by `job export` before the load it names, and refused by `job load` before anything is written."""
    unnamed = [job['job_id'] for job in jobs if job.get('template') is None]
    if not unnamed:
        return None
    return (path + ' names no template for Job ' + ', '.join(unnamed) + ' (a Job that never had a Run exports null); '
            'there is no default template, so set each one\'s `template` member to the template its next Run uses '
            '(for example "template": "implementation-review/4"; `template list` names them)')


def read_export(path):
    """Every Job of an export FILE of the current version, checked; refuses the whole file on any defect."""
    try:
        with open(path, encoding='utf-8') as handle:
            document = json.load(handle)
    except (OSError, UnicodeError, ValueError) as exc:
        _refuse('cannot read the export file ' + path + ' as JSON: ' + str(exc))
    if type(document) is not dict or document.get('schema') != SCHEMA:
        _refuse(path + ' is not a Job export (its schema is not ' + SCHEMA + ')')
    found = document.get('export_version')
    # An integer, and exactly this one (review C-d: JSON true is not version 1).
    if type(found) is not int or found != EXPORT_VERSION:
        _refuse(path + ' is export version ' + json.dumps(found) + ' (written by Baton ' + str(document.get('app_version'))
                + '), and this Baton loads export version ' + str(EXPORT_VERSION) + ' only. An importer must convert the '
                'file to export version ' + str(EXPORT_VERSION) + ' first (docs/JOB-EXPORT.md describes the schema); Baton has '
                'no built-in conversion')
    _members(document, FILE_MEMBERS, path)
    jobs = [_job(raw, path + ' Job ' + str(number)) for number, raw in enumerate(_list(document['jobs'], path + ' jobs'), 1)]
    for name in ('job_id', 'display_id'):
        seen = [job[name] for job in jobs if job[name] is not None]
        twice = sorted({one for one in seen if seen.count(one) > 1})
        if twice:
            _refuse(path + ' names ' + name + ' ' + ', '.join(twice) + ' more than once; each Job appears once')
    # 084S (owner 2026-12-21, RULINGS 1221): a Job without a template (member missing or null) is refused, every such
    # Job named at once.
    unnamed = unnamed_templates(path, jobs)
    if unnamed:
        _refuse(unnamed + ', then rerun the load')
    known = {job['job_id'] for job in jobs}
    for job in jobs:
        for requires in job['prerequisites']:
            if requires not in known:
                _refuse(path + ' Job ' + job['job_id'] + ' requires ' + requires + ', which the file does not carry; '
                        'add that Job or remove the prerequisite')
    return jobs


# -- job load: against the instance --------------------------------------------

def _present(authority, work_id):
    from baton_v12.authority import Refusal
    try:
        authority.project_work(work_id)
    except Refusal:
        return False
    return True


def _differences(held, wanted):
    """The carried members that differ. A file's null display ID asks for none, so it matches any (review C-e); so
    does an absent or null optional member (08Y r1: a file written before `archived_at` matches an archived Job)."""
    return [name for name in JOB_MEMBERS + OPTIONAL_JOB_MEMBERS if held.get(name) != wanted.get(name)
            and not (name in ('display_id',) + OPTIONAL_JOB_MEMBERS and wanted.get(name) is None)]


def _load_words(selector_path, path, request_id, project):
    """The words of this exact `job load` (a rerun replays it)."""
    return ['job', 'load', '--instance', selector_path, '--input', path, '--request-id', request_id] + (['--project', project] if project else [])


def _load_command(selector_path, path, request_id, project):
    return _installed(_load_words(selector_path, path, request_id, project))


def _rerun_refusal(said, words):
    """A refusal of a load that committed its Jobs: `said`, then the same command (`words`) that finishes it, in the
    prose and as a structured exit (A143 r1 C-d), so a cut diagnostic still carries it."""
    from baton_v12.exits import attach, exit
    return attach(command_errors.CommandRefusal(said + _installed(words)),
                  [exit('rerun', command_errors.installed_argv(words), 'rerun this same load; it replays and finishes')])


def _interrupted(authority, owner, store, job, loaded_by, arguments, archived):
    """Review r2 C-f: is `job` (present, differing from the file in tier, kind, template or archive only) a Job the load
    `loaded_by` recorded and did not finish? Only when that load was bound to THIS file and project (its rerun
    replays) and a tier or kind it asked for has no record under its request id, (084S) a template it names none, or (08Y) the archive it recorded
    was not mirrored into the Job store (`archived`: `archives(store)`)."""
    from baton_v12.job_manager import cost_tier
    if authority.owner_request(owner, request_id=loaded_by, verb='job load', arguments=arguments)['state'] != 'bound':
        return False
    return ((job['tier'] is not None and cost_tier.owner_receipt(store, job['job_id'], loaded_by) is None)
            or (job['fit'] is not None and cost_tier.fit_receipt(store, job['job_id'], loaded_by) is None)
            or cost_tier.committed_result(store, _template_record(job['job_id'])) is None
            or (job.get('archived_at') is not None and job['job_id'] not in archived))


def _sorted_by_need(jobs, authority, owner, store, path, selector_path, project, arguments):
    """New Jobs, or a refusal naming the Job that clashes and the fix."""
    from baton_v12.authority import Refusal
    new = []
    archived = archives(store)
    fresh = ' Load into a fresh instance (`instance bootstrap` of the new release), or remove that Job from ' + path + ' and rerun'
    for job in jobs:
        shown = (job['display_id'] or '-') + ' (' + job['job_id'] + ')'
        if _present(authority, job['job_id']):
            differs = _differences(job_document(authority, store, job['job_id'], archived), job)
            loaded_by = authority.work_loaded_by(job['job_id'])
            if differs and loaded_by and set(differs) <= {'tier', 'fit', 'template', 'archived_at'} and _interrupted(
                    authority, owner, store, job, loaded_by, arguments, archived):
                # Review C-f: only the load that recorded this Job completes its tier, kind, template and archive.
                _refuse('Job ' + shown + ' was recorded by the load ' + loaded_by + ', which did not finish recording its '
                        + ' and '.join(filter(None, (', '.join(differs[:-1]), differs[-1]))) + '; complete it by rerunning that load: ' + _load_command(
                            selector_path, path, loaded_by, project))
            if differs:
                _refuse('this instance already holds Job ' + shown + ' with other ' + ', '.join(differs) + ' than '
                        + path + '; a load never changes an existing Job.' + fresh + ' ('
                        + _installed(['job', 'status', job['display_id'] or job['job_id'], '--instance', selector_path])
                        + ' shows the instance\'s Job)')
            continue
        if job['display_id'] is not None:
            try:
                other = authority.resolve_work(job['display_id'])
            except Refusal:                                    # an unknown display ID is free
                other = None
            if other is not None:
                _refuse('Job ID ' + job['display_id'] + ' of ' + job['job_id'] + ' is held by another Job of this instance ('
                        + other + ').' + fresh)
        new.append(job)
    return new


def _check_tiers(jobs, store, destination, path):
    """A tier or kind to record must mean something on this instance, checked before anything is written. Review r3
    D: a tier is checked as `job create` checks it (`job_capture_command.checked_tier`, the one owner scale); returns
    the scale facts the binding keeps for recording (one scale for every Job of the load), or None for no tier."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import cost_tier
    from tools import job_capture_command
    facts = None
    for job in jobs:
        try:
            if job['tier'] is not None:
                facts = job_capture_command.checked_tier(store, destination, job['tier'])
            if job['fit'] is not None:
                cost_tier.check_fit(job['fit'])
        except ContractRefusal as exc:
            _refuse(path + ' Job ' + job['job_id'] + ': ' + exc.message
                    + '; set its tier or fit to null (or a value this instance places) in the file and rerun')
    return facts


def _record_tiers(jobs, store, request_id, proved):
    """The tier and kind of each Job THIS load recorded, into the Job store (journalled under this request id, so
    a rerun of the same command completes an interrupted load and replays a finished one). `proved`: the scale
    facts `_check_tiers` kept in the request's binding, so a rerun records under the scale that was checked."""
    from baton_v12.job_manager import cost_tier
    for job in jobs:
        if job['tier'] is not None or job['fit'] is not None:
            # Review r2 D: both in one act (`cost_tier.record_asked`), as `job create` records them.
            cost_tier.record_asked(store, dict(proved, work_id=job['job_id'], request_id=request_id, origin='job load',
                                               tier=job['tier'], fit=job['fit']))


# -- job load: the team name (08D, finding D51) ---------------------------------------------------------------

def _team_name_free(selector, stream):
    """BEFORE anything is loaded: the team name this instance recorded (`bootstrap --team`) can move here. It is
    refused, nothing loaded, when it is no team name or names an earlier instance that still serves; the refusal
    carries that instance's own stop command. Returns the team name to move, or None: none was recorded, or the name
    names neither this instance nor its recorded predecessor (`team_predecessor`, reviews r1 #1 and r2 #1: an
    instance a later one superseded, its load completed or interrupted, never takes the name back; the load says so
    on `stream`)."""
    import os
    from pathlib import Path
    from tools import instance, instance_name, stack
    team = selector.get('team')
    if not team:
        return None
    folder, directory = instance_name.beside(selector['destination'])
    try:
        held = instance_name.team_name(folder, team, directory)
    except instance_name.Refusal as refusal:
        _refuse('the team name of this instance cannot move here: ' + refusal.why)
    if held in (None, directory):
        return team
    if held != selector.get('team_predecessor'):
        print(instance.team_notice(selector) + '; the team name was not moved', file=stream)
        return None
    places = instance.layout(os.path.join(folder, held, instance_name.HOME))
    live = stack.serving(Path(places['state']))
    if not live:
        return team
    refusal = LoadRefusal('the team name ' + os.path.join(folder, team) + ' names ' + os.path.join(folder, held)
                          + ', whose ' + ' and '.join(name + ' is ' + state for name, state in live) + '; the name '
                          'moves to this instance only once that one is stopped, so its Jobs no longer change. Stop it, '
                          'then rerun this command; nothing was loaded')
    old = instance.installed(places['destination'])
    if old is not None:
        from baton_v12.exits import attach, exit
        attach(refusal, [exit('stop', instance.lifecycle_argv(places, 'stop', instance.channel(old), old.get('identity')),
                              'stop the team\'s earlier instance')])
    raise refusal


def _move_team_name(selector, team, rerun, stream):
    """AFTER the load: the one move (`instance_name.name_instance`). A failure says the Jobs are loaded, whether the
    name already names this instance (the rename happened, its sync did not), and that rerunning the same load (a
    replay; `rerun` its words) moves the name or makes the move durable."""
    import os
    from tools import instance_name
    folder, directory = instance_name.beside(selector['destination'])
    try:
        before = instance_name.name_instance(selector['destination'], team)
    except (instance_name.Refusal, OSError) as failure:
        moved = instance_name.names_instance(selector['destination'], team)
        state = ('now names this instance, but that change may not be durable' if moved
                 else 'was not moved to this instance')
        raise _rerun_refusal('the Jobs are loaded, and the team name ' + team + ' ' + state + ': '
                             + str(getattr(failure, 'why', failure)) + '; rerun this same command to '
                             + ('make it durable' if moved else 'move it') + ': ', rerun) from None
    if before != directory:
        print('team name ' + os.path.join(folder, team) + ' now names this instance (' + directory + ')'
              + ('' if before is None else '; ' + os.path.join(folder, before) + ' is retired and kept as it was'),
              file=stream)


def _load_parser(prog):
    parser = command_errors.ArgumentParser(prog=prog, description='Load the Jobs of a `job export` file of the current '
                                           'export version: closed Jobs closed, open Jobs parked (no Runs are carried).')
    parser.add_argument('--instance', required=True)
    parser.add_argument('--input', required=True, metavar='FILE', help='a `job export` file of this release\'s export version')
    command_errors.request_id(parser, required=True)
    parser.add_argument('--project', help='project UUID or name the Jobs belong to; omitted selects the only registered project')
    parser.add_argument('--json', action='store_true', help='print the load receipt as JSON')
    return parser


def load_main(argv, *, prog=None, stream=None):
    from baton_v12.authority.job_load import jobs_sha256
    from baton_v12.contracts import ContractRefusal
    from tools import job_capture_command, owner_request
    stream = stream or sys.stdout
    prog = prog or cli_renames.spelled(['job', 'load'])
    args = _load_parser(prog).parse_args(argv)
    job_capture_command._request_id(args.request_id, prog)
    jobs = read_export(args.input)
    selector_path, owner, opened = job_capture_command._open(args.instance)
    request = dict(request_id=args.request_id, verb='job load', flags=LOAD_FLAGS,
                   arguments=dict(input=jobs_sha256(jobs), project=args.project))
    with opened as authority, job_capture_command._Jobs(selector_path) as held_jobs:
        team = _team_name_free(held_jobs.selector, sys.stderr if args.json else stream)
        try:
            held = owner_request.matched(authority, owner, **request)
            receipt = authority.operation_result(args.request_id) if held is not None else None
            if receipt is None:
                store = held_jobs.ensure()
                new = _sorted_by_need(jobs, authority, owner, store, args.input, selector_path, args.project,
                                      request['arguments'])
                attached = _check_tiers(new, store, held_jobs.selector['destination'], args.input)
                _check_templates(new, held_jobs.selector['destination'], selector_path, args.input)
                project, source = job_capture_command.select_project(authority, owner, args.project)
                act = lambda: authority.load_works(owner, project_uuid=project, source=source, jobs=new,  # noqa: E731
                                                   operation_id=args.request_id)
                held, created, receipt = owner_request.bound(authority, owner, **request, attached=attached, act=act)
                receipt = receipt if created else authority.operation_result(args.request_id)
        except ContractRefusal as refusal:
            raise command_errors.CommandRefusal(refusal.message + '; nothing was loaded') from refusal
        mine = {one['job_id'] for one in receipt['loaded']}
        try:
            _record_tiers([job for job in jobs if job['job_id'] in mine], held_jobs.ensure(), args.request_id,
                          held.get('attached') or {})
            _record_templates([job for job in jobs if job['job_id'] in mine], held_jobs.ensure(), args.request_id)
            # 08Y: the Job store mirrors each archive receipt the load recorded (what status reads); a replay mirrors again.
            from baton_v12.job_manager import job_archive
            for one in receipt['loaded']:
                if one.get('archive'):
                    job_archive.mirror(held_jobs.ensure(), one['archive'])
        except ContractRefusal as refusal:
            # The Authority transaction committed: say so, and how to finish (review concern 1).
            raise _rerun_refusal(str(len(mine)) + ' Jobs were loaded, but recording their tiers, kinds, templates and archives failed: '
                                 + refusal.message + '; rerun this same command to complete them: ',
                                 _load_words(selector_path, args.input, args.request_id, args.project)) from refusal
    if team is not None:
        _move_team_name(held_jobs.selector, team, _load_words(selector_path, args.input, args.request_id, args.project),
                        sys.stderr if args.json else stream)
    loaded = {one['job_id']: one['state'] + (', archived' if one.get('archive') else '') for one in receipt['loaded']}
    if args.json:
        print(json.dumps(receipt, sort_keys=True), file=stream)
        return 0
    for job in jobs:
        state = loaded.get(job['job_id'])
        print(('loaded ' + state if state else 'unchanged') + ' Job ' + str(job['display_id']) + ' (' + job['job_id'] + '): '
              + job['title'], file=stream)
    # 08Y r1/r2: the default view hides archived Jobs, and the text view lists only Jobs with Runs, so a file carrying
    # archived Jobs names the JSON view of them all.
    shown = ['--archive', 'all', '--json'] if any(job.get('archived_at') is not None for job in jobs) else []
    print(str(len(loaded)) + ' loaded, ' + str(len(jobs) - len(loaded)) + ' unchanged; '
          + _installed(['status', '--instance', selector_path] + shown) + ' lists them', file=stream)
    return 0


def main(argv, *, verb, prog=None, stream=None):
    """The installed entry: `job export` (`verb` export) and `job load` (`verb` load)."""
    return (export_main if verb == 'export' else load_main)(argv, prog=prog, stream=stream)
