"""The ONE table of CLI renames (01L slice S6a; owner ruling 2026-12-15).

Code calls an item a Work and an execution a Job; the CLI says Job (J) and
Run (R). Old verbs and flags are REMOVED, not aliased: an old spelling is
refused with the exact new spelling, and that refusal, the help lines that
point at the new home and the old->new map are all derived from `RENAMES`
below, so they cannot drift apart.

Two kinds of row:

* PREFIX rows (`old` has one word): the whole old top-level command moved
  under `new`; everything after it is kept in place, e.g.
  `logs --logs L --attempt A read` -> `attempt logs --logs L --attempt A read`.
* VERB rows (`old` is family + verb): the verb moved; the new spelling is
  `new` followed by every other operand in its original order, e.g.
  `manager --store S ... serve --control C` -> `scheduler serve --store S ... --control C`.

* JOB rows (01L S6b, `new` starts with `job`): the item is the positional J
  right after the verb. `slot` says how the owning parser receives it: `work`
  passes the resolved full Work ID as `--work`, `run` passes the Job's
  pinned selected Run as `--job` (tools/job_command.py resolves, pins the
  selection revision and rechecks it before the effect). `flag` is the OLD
  operand that carried the item, so an old spelling is refused naming the new
  one with J in place: `work show --instance I --work 0AB` ->
  `job status 0AB --instance I`. An old `--job R` is never reinterpreted as a
  Job: the refusal names the Job that owns R when the instance can say so.

`HELD` rows are designed but not applied, pending an owner decision. Moving one
line from `HELD` to `RENAMES` applies it everywhere (dispatch, refusal, help,
map) -- provided its handler exists.

Data compatibility is untouched: retained request documents and receipts keep
their original parser-era operands; only argv spelling changes here.
"""
from collections import namedtuple
import shlex

COMMAND = "baton-v12-stack"

# handler: "module:function" called as function(rest, prog=..., **extra) for
# the new spelling; `extra` carries the internal verb an owning module keeps.
# slot: None, "work", "work?" (J optional), "run", "edge" or "pin" (job_command).
# flag: the old operand that carried the item. say: refusal rewrites of other
# operands, as (("--old", "--new"), ...) with "--new" None to drop and extra
# placeholder operands appended under ("+", "...").
Rename = namedtuple("Rename", "old new purpose handler extra slot flag say",
                    defaults=(None, (), None, None, ()))


def _words(*words):
    return (("words", words),)


RENAMES = (
    Rename(("manager", "serve"), ("scheduler", "serve"), "Run the persistent scheduler control loop.",
           "tools.job_manager:serve_main"),
    Rename(("manager", "prepare-stop"), ("instance", "prepare-stop"), "Prepare lossless execution stop.",
           "tools.admission_control:main", (("command", "prepare-stop"),)),
    Rename(("manager", "lossless-stop"), ("instance", "lossless-stop"), "Stop execution with retained recovery evidence.",
           "tools.admission_control:main", (("command", "lossless-stop"),)),
    Rename(("manager", "resume-execution"), ("instance", "resume-execution"), "Resume execution after a lossless stop.",
           "tools.admission_control:main", (("command", "resume-execution"),)),
    Rename(("manager", "credential-sweep"), ("instance", "credential-sweep"),
           "Remove credential slots of attempts the store shows ended.",
           "tools.credential_sweep:main", (("command", "credential-sweep"),)),
    Rename(("manager", "close-worker"), ("pool", "close-worker"), "Close a worker to new allocations.",
           "tools.admission_control:main", (("command", "close-worker"),)),
    Rename(("manager", "reopen-worker"), ("pool", "reopen-worker"), "Reopen a worker for allocations.",
           "tools.admission_control:main", (("command", "reopen-worker"),)),
    Rename(("manager", "retire-worker"), ("pool", "retire-worker"), "Retire a closed worker after its allocations end.",
           "tools.admission_control:main", (("command", "retire-worker"),)),
    Rename(("work", "upgrade-display-ids"), ("admin", "upgrade-display-ids"),
           "Assign stable three-character Job IDs to the existing backlog; never renumbers.",
           "tools.work_annotations:main", (("verb", "upgrade-display-ids"),)),
    Rename(("record", "recovery-manifest"), ("admin", "recovery-manifest"), "The recovery set of a retained instance.",
           "tools.dossier_command:main", (("verb", "recovery-manifest"),)),
    Rename(("record", "recovery-check"), ("admin", "recovery-check"), "Is a restored set complete and unclaimed.",
           "tools.dossier_command:main", (("verb", "recovery-check"),)),
    Rename(("job-store",), ("admin", "run-store"), "Convert, verify, cut over or show the Run store (stopped instance).",
           "tools.stack:admin_main", (("verb", "run-store"),)),
    Rename(("authority-store",), ("admin", "authority-store"),
           "Convert, verify, cut over or show the Authority store (stopped instance).",
           "tools.stack:admin_main", (("verb", "authority-store"),)),
    Rename(("writer-preflight",), ("admin", "writer-preflight"), "Qualify a selected writer-trust manifest.",
           "tools.writer_preflight:main"),
    Rename(("logs",), ("attempt", "logs"), "Read one attempt's retained raw output.",
           "tools.attempt_logs_command:main"),
    Rename(("attempt-diagnostics",), ("attempt", "diagnostics"), "Report attempt diagnostics from a retained status document.",
           "tools.attempt_diagnostics:main"),
)

_JOB_WORK = (
    (("work", "list"), ("job", "list"), "List Jobs a label filter selects.", "tools.work_command:main", _words("list"), None),
    (("work", "show"), ("job", "status"), "One Job's capture, selection, Runs, prerequisites and discussion.",
     "tools.work_show:main", (), "work"),
    (("work", "label-work"), ("job", "label"), "Add labels to one Job.", "tools.work_command:main", _words("label-work"), "work"),
    (("work", "unlabel-work"), ("job", "unlabel"), "Remove labels from one Job.", "tools.work_command:main",
     _words("unlabel-work"), "work"),
    (("work", "labels"), ("job", "labels"), "One Job's live labels and their history.", "tools.work_command:main",
     _words("labels"), "work"),
    (("work", "tag-work"), ("job", "tag"), "Set key=value tags on one Job.", "tools.work_annotations:main", _words("tag-work"), "work"),
    (("work", "untag-work"), ("job", "untag"), "Remove tag keys from one Job.", "tools.work_annotations:main",
     _words("untag-work"), "work"),
    (("work", "tags"), ("job", "tags"), "One Job's current tags.", "tools.work_annotations:main", _words("tags"), "work"),
    (("work", "open-thread"), ("job", "thread", "open"), "Open one named discussion thread on a Job.",
     "tools.work_annotations:main", _words("open-thread"), "work"),
    (("work", "post"), ("job", "thread", "post"), "Post to one open thread of a Job.", "tools.work_annotations:main",
     _words("post"), "work"),
    (("work", "discussion"), ("job", "discussion"), "One Job's threads and posts, in order.", "tools.work_annotations:main",
     _words("discussion"), "work"),
    (("work", "prerequisite", "add"), ("job", "prerequisite", "add"), "Make a Job wait for another (--requires J).",
     "tools.prerequisite_command:main", _words("prerequisite", "add"), "work"),
    (("work", "prerequisite", "remove"), ("job", "prerequisite", "remove"), "Remove one prerequisite edge of a Job.",
     "tools.prerequisite_command:main", _words("prerequisite", "remove"), "edge"),
    (("work", "prerequisites"), ("job", "prerequisites"), "A Job's prerequisites and whether they are met.",
     "tools.prerequisite_command:main", _words("prerequisites"), "work"),
    (("work", "dependents"), ("job", "dependents"), "The Jobs waiting for this one.", "tools.prerequisite_command:main",
     _words("dependents"), "work"),
    (("record", "bind"), ("job", "record", "bind"), "Bind one Job to one flat dossier.", "tools.dossier_command:main",
     _words("bind"), "work"),
    (("record", "read"), ("job", "record", "read"), "Resolve a Job's dossier (or --locator alone).", "tools.dossier_command:main",
     _words("read"), "work?"),
    (("record", "cite"), ("job", "record", "cite"), "Digest a file and cite it on a Job.", "tools.dossier_command:main",
     _words("cite"), "work"),
    (("record", "verify"), ("job", "record", "verify"), "Resolve every citation of a Job.", "tools.dossier_command:main",
     _words("verify"), "work"),
    (("disposition", "pending"), ("job", "decisions"), "What owner act is due on one Job.", "tools.disposition_command:main",
     _words("pending"), "work"),
    (("disposition", "approve"), ("job", "approve"), "Approve the exact reviewed candidate.", "tools.disposition_command:main",
     _words("approve"), "work"),
    (("disposition", "deny"), ("job", "reject"), "Reject the exact reviewed candidate.", "tools.disposition_command:main",
     _words("deny"), "work"),
    (("disposition", "integrated"), ("job", "integrated"), "Record the human integration of approved bytes.",
     "tools.disposition_command:main", _words("integrated"), "work"),
    (("disposition", "satisfied-elsewhere"), ("job", "satisfied-elsewhere"),
     "Close a Job already delivered elsewhere, with owner-attested evidence.", "tools.disposition_command:main",
     _words("satisfied-elsewhere"), "work"),
)

_JOB = tuple(Rename(old, new, purpose, handler, extra, slot, "--work" if slot else None)
             for old, new, purpose, handler, extra, slot in _JOB_WORK) + (
    Rename(("disposition", "close"), ("job", "close"),
           "Close a Job: its ended or owner-held Run first when one needs it, then the Job, refusing while a Run is live.",
           "tools.job_command:close", (), "pin", "--work",
           (("--authority-store", None), ("--authority-uuid", None), ("+", ("--instance", "<instance.json>")))),
    Rename(("manager", "close-job"), ("job", "close"), None, "tools.job_command:close", (), "pin", "--job",
           (("--comment", "--rationale"), ("--operation", "--operation-id"),
            ("+", ("--participant", "<owner-participant>", "--outcome", "<outcome>")))),
    Rename(("manager", "create"), ("job", "create"),
           "Create a Job and schedule its first Run from a template (--schedule; --mode manual for a MANUAL Run).",
           "tools.job_manager:job_main", _words("create"), None, None, (("+", ("--schedule",)),)),
    Rename(("manager", "submit"), ("job", "submit"), "Record one versioned multi-Job submission document.",
           "tools.job_manager:job_main", _words("submit")),
    Rename(("manager", "start-work"), ("job", "schedule"), "Schedule a captured Job's first Run; exact replay keeps that Run.",
           "tools.start_work:main", (), "work", "--work"),
    Rename(("manager", "mark-done"), ("job", "mark-done"), "Record the Job's current Run as successfully DONE.",
           "tools.prerequisite_command:main", _words("mark-done"), "run", "--job"),
    Rename(("manager", "cancel-job"), ("job", "cancel"), "Cancel the Job's current Run.",
           "tools.job_cancellation:main", _words("cancel-job"), "run", "--job"),
    Rename(("manager", "cancel-status"), ("job", "cancel-status"), "The current Run's cancellation and fence, read-only.",
           "tools.job_cancellation:main", _words("cancel-status"), "run", "--job"),
    Rename(("manager", "take-manual-control"), ("job", "take-manual-control"),
           "Pin the current Run under owner control and fence automatic admission.",
           "tools.manual_takeover:main", (), "run", "--job"),
    Rename(("manager", "record-integration"), ("job", "record-integration"),
           "Record that the current Run's accepted candidate was integrated.",
           "tools.job_integration_command:main", _words("record-integration"), "run", "--job"),
    Rename(("manager", "decline-integration"), ("job", "decline-integration"),
           "Record that the current Run's accepted candidate will not be integrated.",
           "tools.job_integration_command:main", _words("decline-integration"), "run", "--job"),
)

RENAMES = RENAMES + _JOB

# Designed, not applied. Instance lifecycle waits for the owner's decision on
# deployed justfiles and release.deploy (they invoke these through whichever
# runtime is installed). The drain trio waits for the same decision class:
# `instance_maintenance.upgrade` executes them on the old AND the new runtime.
HELD = (
    Rename(("manager", "drain-admissions"), ("scheduler", "drain"), "Hold first dispatch of newly submitted Runs.",
           "tools.admission_control:main", (("command", "drain-admissions"),)),
    Rename(("manager", "resume-admissions"), ("scheduler", "resume"), "Resume admissions for the selected drain epoch.",
           "tools.admission_control:main", (("command", "resume-admissions"),)),
    Rename(("manager", "drain-status"), ("scheduler", "drain-status"), "Read the current admission drain.",
           "tools.admission_control:main", (("command", "drain-status"),)),
    Rename(("start",), ("instance", "start"), "Start instance services."),
    Rename(("stop",), ("instance", "stop"), "Stop instance services."),
    Rename(("publish",), ("instance", "publish"), "Publish status snapshots."),
    Rename(("repository",), ("instance", "repository"), "Show the instance repository."),
    Rename(("upgrade-runtime",), ("instance", "upgrade-runtime"), "Replace a stopped instance runtime."),
    Rename(("bootstrap",), ("instance", "bootstrap"), "Install or validate an instance from explicit inputs."),
)

NOUN_HELP = {
    "scheduler": "Run and control the scheduler service.",
    "instance": "Instance execution lifecycle and credential cleanup.",
    "admin": "Store conversion, display IDs, recovery sets and writer qualification.",
    "attempt": "Read one attempt's logs and diagnostics.",
    "job": "Act on one Job (J: display ID such as 0AB, or full <8 hex>-W<n>); Run verbs act on its pinned current Run.",
}

# Verb groups inside a noun (`job thread open`): their one-line purpose.
GROUP_HELP = {("job", "thread"): "Open or post to a Job's discussion threads.",
              ("job", "prerequisite"): "Add or remove a Job's prerequisite edges.",
              ("job", "record"): "A Job's dossier binding and citations."}

# Options before a family's verb that take a value (the manager's store triple).
_VALUED = {"--store", "--incarnation", "--authority-uuid", "--logs", "--attempt", "--instance", "--root"}


def spelled(words):
    return shlex.join([COMMAND, *words])


def nouns():
    """New noun -> {verb: Rename}, for dispatch and noun help."""
    found = {}
    for row in RENAMES:
        if row.purpose is not None:
            found.setdefault(row.new[0], {})[" ".join(row.new[1:])] = row
    return found


def _verb_at(operands):
    """Index of the first positional word, skipping options and their values."""
    index = 0
    while index < len(operands):
        word = operands[index]
        if word == "--":
            return None
        if word.startswith("-"):
            index += 2 if word in _VALUED else 1
            continue
        return index
    return None


def _take(operands, flag):
    """(value, operands without `flag VALUE` / `flag=VALUE`)."""
    for index, word in enumerate(operands):
        if word == flag and index + 1 < len(operands):
            return operands[index + 1], operands[:index] + operands[index + 2:]
        if word.startswith(flag + "="):
            return word.split("=", 1)[1], operands[:index] + operands[index + 1:]
    return None, operands


def _rewritten(row, rest, lookup):
    """The new argv for a JOB row: J after the verb, other operands kept in order."""
    item, run = None, None
    if row.flag:
        item, rest = _take(rest, row.flag)
        if item is not None and row.flag == "--job":
            # The old `--job` named a RUN. J alone means J's CURRENT Run, which
            # after a replacement (or beside an open host Run) is another Run,
            # so a Run-acting verb carries the named Run as `--run R`. `job
            # close` (slot "pin") closes the whole Job and takes no --run.
            run = item if row.slot == "run" else None
            item = (lookup(rest, item) if lookup else None) or "<Job-of-Run-" + item + ">"
    added = []
    for old, new in row.say:
        if old == "+":
            added += list(new)
            continue
        value, rest = _take(rest, old)
        if value is not None and new is not None:
            rest = rest + [new, value]
    if item is None and row.slot in ("work", "run", "edge", "pin"):
        item = "<J>"
    return list(row.new) + ([item] if item is not None else []) + (["--run", run] if run is not None else []) + rest + added


def match(argv, lookup=None):
    """(row, new argv) when `argv` uses a renamed spelling, else None."""
    argv = list(argv)
    while argv and argv[0] == "--debug":
        argv = argv[1:]
    if not argv:
        return None
    family, rest = argv[0], argv[1:]
    for row in RENAMES:
        if len(row.old) == 1 and row.old[0] == family:
            return row, list(row.new) + rest
    at = _verb_at(rest)
    if at is None:
        return None
    for row in RENAMES:
        if len(row.old) == 3 and row.old[:2] == (family, rest[at]):
            after = rest[at + 1:]
            nxt = _verb_at(after)
            if nxt is not None and after[nxt] == row.old[2]:
                rest = rest[:at] + after[:nxt] + after[nxt + 1:]
                return row, _rewritten(row, rest, lookup)
    for row in RENAMES:
        if len(row.old) == 2 and row.old == (family, rest[at]):
            rest = rest[:at] + rest[at + 1:]
            if row.new[0] == "job":
                return row, _rewritten(row, rest, lookup)
            return row, list(row.new) + rest
    return None


def _jobless_run(rest, run):
    """True when `--instance` names a MANUAL research container `run` that no
    Job owns (it closes with `run close R`); False when unknown or owned."""
    selector, _ = _take(rest, "--instance")
    if not selector or _job_of_run(rest, run):
        return False
    try:
        from baton_v12.job_manager import JobStore
        from tools import instance
        read = instance.read(instance.selector_path(selector))
        with JobStore.open_readonly(read["job_store"], authority_uuid=read["authority_uuid"], incarnation="rename-hint",
                                    clock=lambda: "1970-01-01T00:00:00.000Z") as jobs:
            return jobs._connection.execute("SELECT 1 FROM manual_jobs WHERE job_id=?", (run,)).fetchone() is not None
    except Exception:          # a refusal hint never fails the refusal
        return False


def run_close_spelling(rest, run):
    """`run close R` with the old close-job operands it keeps."""
    kept = []
    for flag in ("--instance", "--comment", "--operation"):
        value, _ = _take(rest, flag)
        if value is not None:
            kept += [flag, value]
    return spelled(["run", "close", run, *kept])


def _job_of_run(rest, run):
    """The display ID of the Job whose Run history names `run`, read through
    the Authority of the `--instance` the old spelling named; None if unknown."""
    selector, _ = _take(rest, "--instance")
    if not selector:
        return None
    try:
        from baton_v12.authority import Authority
        from tools import instance, item_selector
        read = instance.read(instance.selector_path(selector))
        places = instance.layout(read["destination"])
        with Authority.open_readonly(places["authority_store"], expected_authority_uuid=read["authority_uuid"]) as authority:
            found = item_selector._owning_job(authority, run)
            if found is None:
                # A Run that predates recorded selections: its stages name its
                # Job; a 045 host Run records the Job it was opened for.
                from baton_v12.job_manager import JobStore, host_phases, submission
                with JobStore.open_readonly(read["job_store"], authority_uuid=read["authority_uuid"], incarnation="rename-hint",
                                            clock=lambda: "1970-01-01T00:00:00.000Z") as jobs:
                    works = {row["work_id"] for row in submission.stages_of(jobs, run)}
                    hosted = (host_phases.host_run_of(jobs, run) or {}).get("work_id")
                if hosted:
                    works.add(hosted)
                if len(works) == 1:
                    work = works.pop()
                    found = authority.work_display_id(work) or work
            return found
    except Exception:          # a refusal hint never fails the refusal
        return None


# Families whose every verb moved: their bare name says where.
def _gone(family):
    from tools import stack_command
    if family in stack_command.COMMANDS:
        return None
    homes = sorted({row.new[0] for row in RENAMES if len(row.old) > 1 and row.old[0] == family})
    return homes or None


def refusal(argv, moved_only=False):
    """The one-line refusal for an old spelling, or None.

    `moved_only` is a module entry's own check: it refuses only verbs that
    module no longer serves. Job verbs keep their owning parser (with its
    wire operands), reachable publicly only as `job VERB J`, so they are
    refused at the installed router alone."""
    found = match(argv, lookup=_job_of_run)
    if found is None:
        words = [word for word in argv if word != "--debug"]
        homes = None if moved_only or not words else _gone(words[0])
        if homes:
            return ("renamed: the `" + words[0] + "` commands moved to " + " and ".join("`" + home + "`" for home in homes)
                    + "; see " + " and ".join("`" + spelled([home, "--help"]) + "`" for home in homes))
        return None
    row, new = found
    if moved_only and row.new[0] == "job":
        return None
    if row.old == ("manager", "close-job"):
        operands = [word for word in argv[2:] if word != "--debug"]
        run, _ = _take(operands, "--job")
        if run and _jobless_run(operands, run):
            return ("renamed: `manager close-job` of a Run that belongs to no Job is now `run close R`; use `"
                    + run_close_spelling(operands, run) + "`")
    said = "renamed: `" + " ".join(row.old) + "` is now `" + " ".join(row.new) + (" J" if row.slot else "") + "`; use `" + spelled(new) + "`"
    if row.flag == "--job" and any(word.startswith("<Job-of-Run-") for word in new):
        said += ("; J is the Job that owns that Run, which this refusal could not read: list Jobs with their Runs with `"
                 + spelled(["status", "--instance", "<instance.json>"]) + "`")
        if row.old == ("manager", "close-job"):
            run, _ = _take([word for word in argv[2:]], "--job")
            said += "; a MANUAL research container that belongs to no Job closes with `" + run_close_spelling(argv[2:], run or "R") + "`"
    return said


def moved_help(family):
    """{old verb: 'Renamed: use ...'} for help listings of a family that kept other verbs."""
    return {row.old[1]: "Renamed: use `" + spelled(row.new) + (" J" if row.slot else "") + "`."
            for row in RENAMES if len(row.old) == 2 and row.old[0] == family}


def moved(family):
    return {row.old[1] for row in RENAMES if len(row.old) >= 2 and row.old[0] == family}


def top_level_moved():
    return {row.old[0]: "Renamed: use `" + spelled(row.new) + "`." for row in RENAMES if len(row.old) == 1}


def handler_modules():
    """Every module the table imports by name. A frozen build cannot see a
    `module:function` string, so packaging/stack.spec bundles these."""
    return sorted({row.handler.split(":")[0] for row in RENAMES if row.handler} | {"tools.job_command"})


def resolve(row):
    import importlib
    module, function = row.handler.split(":")
    return getattr(importlib.import_module(module), function)


def call(row, rest):
    """Serve the new spelling through its owning module.

    A module that does not take `prog` (an unowned parser) is called with the
    operands alone; the internal verb it keeps always rides `extra`."""
    import inspect
    if row.new[0] == "job":
        from tools import job_command
        return job_command.run(row, list(rest))
    function = resolve(row)
    named = dict(row.extra)
    if "prog" in inspect.signature(function).parameters:
        named["prog"] = spelled(row.new)
    return function(list(rest), **named)


def map_lines(rows=RENAMES):
    return ["| `" + " ".join(row.old) + (" " + row.flag + " X" if row.flag else "") + "` | `" + " ".join(row.new)
            + (" J" if row.slot else "") + "` |" for row in rows]


def spelling(words):
    """The CURRENT installed spelling of a command named by its old words."""
    found = match(list(words))
    return spelled([word for word in found[1] if word != "<J>"] if found else list(words))
