"""Append-only title/objective revisions of a captured parked Job (Job 015).

Owner decision 2026-12-15 (DESIGN, "Parked Job nomination"): the capture
receipt stays revision 1 with its original bytes; each later revision is one
immutable row here, numbered from 2. Readers see the CURRENT revision through
`current`, which `capture.work_capture` applies, so status, TUI, viewer and
nomination all agree; `history` keeps every earlier text.

A revision refuses once the Job is terminal or has a nominated Run: that Run
executes the revision bound at nomination, and replacement Runs keep it.
"""
import json

from ..records import read_documents as read_rows
from .catalog import _name, _owner, _uuid
from .errors import Refusal
from .identity import check_work_id, signature_of

SCHEMA = 'baton.v12.work-objective-revision/1'
TABLE = 'work_objective_revision'
# Every command a refusal here names, with its operands (review 2026-12-15:
# tests/tools/test_job_capture_command.py parses each one under the installed
# router). `create` (the parked `job create`, tools/job_capture_command) is `job_words.create`, in `step`.
STEPS = dict(
    ruling=('run', 'thread', 'ruling', '{run}', '--instance', '{instance}', '--body', '<text>', '--request-id', '{request_id}'),
    # 08B: `job revise J`, the exit of a Job whose objective is past the bound a schedule holds.
    revise=('job', 'revise', '{job}', '--objective', '<text>', '--request-id', '{request_id}', '--instance', '{instance}'),
)


def words(name, **operands):
    """The exact words of one command-table entry (`STEPS`), filled by the one filler (`command_line.filled`)."""
    from .. import command_line
    return command_line.filled(STEPS[name], **operands)


def step(name, **operands):
    """One named command, in backticks for a refusal (082: the one renderer, `command_line.inline`); `close` is the
    archive owner's, and so is `status` (its `view`: one Job-status argv); `schedule` (080) is the one `job schedule J` argv (`templates.schedule_words`)."""
    from .. import command_line
    if name == 'schedule':
        from ..job_manager import templates
        return command_line.inline(templates.schedule_words(operands['job'], command_line.instance(operands.get('instance')),
                                                            run_id='<new-uuid>'))
    if name in ('close', 'status'):
        from .job_archive import step as archive_step
        return archive_step('view' if name == 'status' else name, **operands)
    if name == 'create':
        # 085: the one `job create` argv (`job_words.create`), with 082's selector and fresh request id.
        from ..job_manager import job_words
        return command_line.inline(job_words.create(command_line.instance(operands.get('instance')), title='<title>',
                                                    objective='<objective>', request=command_line.fresh_request_id()))
    return command_line.inline(words(name, **operands))


def stale_nomination(capture, current):
    """The refusal for a schedule request composed before a revision.

    The request (its Run id and retained request file) is bound to the text
    it was composed with, so an exact retry refuses forever: the exit is a
    NEW request on the current text.
    """
    job = (current or capture or {}).get('display_id') or (capture or {}).get('work_id') or 'J'
    then = (capture or {}).get('objective_revision')
    now = (current or {}).get('objective_revision')
    return ('Job ' + str(job) + ' was revised after this schedule request was composed (the request binds objective revision '
            + str(then) + ', the Job is at revision ' + str(now) + '), and this request id stays refused. Re-read it with '
            + step('status', job=job) + ', then retry ' + step('schedule', job=job)
            + ' with your other operands unchanged and a NEW request id (--run-id and --request-file)')


def revisions(core, work_id):
    """Revision receipts after the capture, oldest first; [] before any."""
    check_work_id(work_id)
    if read_rows(core._store._db, 'sqlite_master', columns=('name',), equal=(('type', 'table'), ('name', TABLE),)).fetchone() is None:
        return []
    return [json.loads(row['receipt']) for row in read_rows(core._store._db, TABLE, columns=('receipt',),
                                                             equal=(('work_id', work_id),), order=('revision',))]


def current(core, receipt):
    """The capture receipt as of its latest revision.

    An unrevised Job returns the capture receipt itself, byte-identical, so
    every historical comparison and digest is unchanged.
    """
    if receipt is None:
        return None
    later = revisions(core, receipt['work_id'])
    if not later:
        return receipt
    last = later[-1]
    return dict(receipt, display_name=last['display_name'], objective=last['objective'],
                objective_revision=last['revision'])


def history(core, receipt):
    """Every revision the Job has had: revision 1 (capture) then each revision, oldest first.

    08B (owner 2026-12-20): the CURRENT revision carries its full `objective`; each earlier one
    carries `objective_sha256` and `objective_chars` instead, so a 32 KiB brief revised N times is
    not shown N times. The stored rows keep every text unchanged."""
    if receipt is None:
        return []
    from ..contracts import digest_of_bytes
    first = dict(revision=1, display_name=receipt['display_name'], objective=receipt['objective'],
                 operation_id=receipt['operation_id'], actor=receipt['actor'], at=receipt['at'])
    every = [first] + [dict(revision=row['revision'], display_name=row['display_name'], objective=row['objective'],
                            operation_id=row['operation_id'], actor=row['actor'], at=row['at'])
                       for row in revisions(core, receipt['work_id'])]
    for one in every[:-1]:
        text = one.pop('objective')
        one.update(objective_sha256=digest_of_bytes(text.encode('utf-8')), objective_chars=len(text))
    return every


def revise(core, owner, *, work, operation_id, display_name=None, objective=None):
    from .capture import work_capture
    from .display import display_of, resolve
    actor = _owner(core, owner)
    _uuid(operation_id)
    if display_name is None and objective is None:
        raise Refusal('a revision names a new title (--title), a new objective (--objective) or both')
    if display_name is not None:
        _name(display_name)
    if objective is not None:
        from .capture import check_objective
        check_objective(objective, 'revised objective')
    work_id = resolve(core, work)
    operands = dict(work_id=work_id, display_name=display_name, objective=objective, actor=actor)
    at = core._now()

    def act():
        shown = display_of(core, work_id) or work_id
        captured = work_capture(core, work_id)
        if captured is None:
            raise Refusal('Job ' + shown + ' was not captured as a parked Job, so it has no revisable objective; '
                          'record the new text as a new Job with ' + step('create'))
        row = core._work(work_id)
        from . import job_archive
        archived = (job_archive.history(core, work_id) or [{}])[-1].get('archived')
        if row['status'] != 'open' or archived:
            raise Refusal('Job ' + shown + ' is ' + ('archived' if archived else 'closed') + '; a terminal Job keeps its text. '
                          'Record the new text as a new Job with ' + step('create'))
        from .nomination import work_selection
        selected = work_selection(core, work_id)
        if selected is not None or row['phase'] != 'parked':
            # Owner ruling 2026-12-15 (a): revise only while parked. Two exits.
            chosen = (selected or {}).get('selection', {})
            bound = chosen.get('objective_revision', captured['objective_revision'])
            run = chosen.get('job_id') or 'RUN'
            raise Refusal('Job ' + shown + ' already has a nominated Run executing objective revision ' + str(bound)
                          + ', and a Job is revised only while parked. To redirect that Run, post an owner ruling: '
                          + step('ruling', run=run) + '; to change the Job itself, create a successor with ' + step('create')
                          + ' and close this Job with ' + step('close', job=shown))
        title = captured['display_name'] if display_name is None else display_name
        text = captured['objective'] if objective is None else objective
        if title == captured['display_name'] and text == captured['objective']:
            raise Refusal('Job ' + shown + ' revision ' + str(captured['objective_revision'])
                          + ' already has this title and objective; nothing to revise')
        revision = captured['objective_revision'] + 1
        receipt = dict(schema=SCHEMA, authority_uuid=core.authority_uuid, work_id=work_id,
                       display_id=display_of(core, work_id), revision=revision, previous_revision=revision - 1,
                       display_name=title, objective=text,
                       changed=[name for name, value in (('title', display_name), ('objective', objective)) if value is not None],
                       operation_id=operation_id, actor=actor, at=at)
        core._store.run('INSERT INTO ' + TABLE + ' VALUES (?, ?, ?, ?)', work_id, revision, operation_id,
                        json.dumps(receipt, sort_keys=True))
        return receipt

    return core._store.replay(operation_id, signature_of('work-objective-revise', operands), act, at=at)
