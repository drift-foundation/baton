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
# slot: None, "work", "work?" (J optional), "run", "edge" or "pin" (job_command);
# "R" / "R?" (S6c): the Run, first operand after a `run` verb, validated as R.
# flag: the old operand that carried the item. say: refusal rewrites of other
# operands, as (("--old", "--new"), ...) with "--new" None to drop and extra
# placeholder operands appended under ("+", "...").
Rename = namedtuple("Rename", "old new purpose handler extra slot flag say",
                    defaults=(None, (), None, None, ()))


def _words(*words):
    return (("words", words),)


RENAMES = (
    Rename((), ("attempt", "end-integration"), "End a stopped direct integration through the Authority and destroy its credential slot, preserving held target evidence; also ends a managed apply the manager stopped over its temp space (settled as failed, its capacity released).",
           "tools.integration_ending:main"),
    Rename((), ("attempt", "resolve-start"), "Settle a direct integration start now, from Docker's answer for its journalled container name; prints what it did.",
           "tools.integration_ending:resolve_main"),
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
    # 02Y (owner 2026-12-16): new verbs, no old spelling.
    Rename((), ("pool", "lock"), "Lock a worker, or with --account every worker of one subscription, out of new admissions.",
           "tools.admission_control:main", (("command", "lock"),)),
    Rename((), ("pool", "unlock"), "Unlock a worker or an --account lock; running work was never touched.",
           "tools.admission_control:main", (("command", "unlock"),)),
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
    # 05N (owner rulings 2026-12-16): the Job's progress status. A new verb of
    # the annotation parser; its `work` spelling, like its siblings', refuses
    # naming this one.
    (("work", "progress"), ("job", "progress"),
     "Set the Job's progress status (at most 255 characters; --as P records another author, owner-attested).",
     "tools.work_annotations:main", _words("progress"), "work"),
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
    (("disposition", "approve"), ("job", "approve"), "Approve the exact reviewed candidate.", "tools.disposition_command:main",
     _words("approve"), "work"),
    (("disposition", "deny"), ("job", "reject"), "Reject the exact reviewed candidate.", "tools.disposition_command:main",
     _words("deny"), "work"),
    (("disposition", "integrated"), ("job", "integrated"), "Low-level: record the human integration of approved bytes; "
     "use `job record-integration`, which closes and archives the Job.",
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
           (("--comment", "--rationale"), ("--operation", "--request-id"),
            ("+", ("--participant", "<owner-participant>", "--outcome", "<outcome>")))),
    Rename(("manager", "create"), ("job", "create"),
           "Create a parked Job (no Run; --from FILE for many), or with --schedule create it and schedule its first Run "
           "from a template (--mode manual for a MANUAL Run).",
           "tools.job_manager:job_main", _words("create"), None, None, (("+", ("--schedule",)),)),
    # 015 (the CLI cutover): a parked Job's title/objective revision. New verb.
    Rename((), ("job", "revise"), "Record a new title/objective revision of a parked Job; every revision is kept.",
           "tools.job_capture_command:main", (("verb", "revise"),), "work", "--work"),
    Rename(("manager", "submit"), ("job", "submit"), "Record one versioned multi-Job submission document.",
           "tools.job_manager:job_main", _words("submit")),
    Rename(("manager", "start-work"), ("job", "schedule"), "Schedule a captured Job's first Run; exact replay keeps that Run.",
           "tools.start_work:main", (), "work", "--work"),
    Rename(("manager", "mark-done"), ("job", "mark-done"), "Low-level: record the Job's current Run as successfully DONE "
           "(manual recovery); an integrated candidate uses `job record-integration`, which closes and archives the Job.",
           "tools.prerequisite_command:main", _words("mark-done"), "run", "--job"),
    Rename(("manager", "cancel-job"), ("job", "cancel"), "Cancel the Job's current Run.",
           "tools.job_cancellation:main", _words("cancel-job"), "run", "--job"),
    Rename(("manager", "cancel-status"), ("job", "cancel-status"), "The current Run's cancellation and fence, read-only.",
           "tools.job_cancellation:main", _words("cancel-status"), "run", "--job"),
    Rename(("manager", "take-manual-control"), ("job", "take-manual-control"),
           "Pin the current Run under owner control and fence automatic admission.",
           "tools.manual_takeover:main", (), "run", "--job"),
    Rename(("manager", "record-integration"), ("job", "record-integration"),
           "Record that the current Run's accepted candidate was integrated, then close and archive the Job.",
           "tools.job_integration_command:main", _words("record-integration"), "run", "--job"),
    Rename(("manager", "decline-integration"), ("job", "decline-integration"),
           "Record that the current Run's accepted candidate will not be integrated.",
           "tools.job_integration_command:main", _words("decline-integration"), "run", "--job"),
    # 059 (owner ruling 2026-12-16): the Job ID is the whole command. A row
    # with no old spelling (`old` empty) is a new verb with nothing to refuse.
    Rename((), ("job", "finish"),
           "Record the Job's outcome from main (accepted candidate, host fix, or already closed), then archive it.",
           "tools.job_finish:finish", (), "pin"),
    Rename(("manager", "archive-work"), ("job", "archive"),
           "Hide a Job with a terminal outcome and all its Runs; ends its MANUAL host Runs.",
           "tools.job_finish:archive", (), "pin", "--job"),
    Rename(("manager", "restore-work"), ("job", "restore"), "Bring an archived Job and its Runs back; reopens nothing.",
           "tools.job_finish:restore", (), "pin", "--job"),
    Rename(("disposition", "pending"), ("job", "decisions"), "What owner act is due on one Job, agreeing with its status.",
           "tools.job_finish:decisions", (), "pin", "--work", (("--authority-store", None), ("--authority-uuid", None))),
    # 07A: the accepted candidate's exact bytes, read-only. A new verb.
    Rename((), ("job", "candidate"),
           "Write the accepted candidate's exact diff to a file (--diff FILE); print its base, head, tree, author, trailers, paths and sha256.",
           "tools.job_finish:candidate", (), "pin"),
    # 07D (owner 2026-12-18): end a host Run without closing its Job. A new verb.
    Rename((), ("job", "end-host-run"),
           "End the Job's open MANUAL host Runs and keep the Job open (it shows PARKED again); reopen with job open-host-run.",
           "tools.job_finish:end_host_run", (), "pin"),
    # 07H (owner rulings 2026-12-17/18): the owner's free-text completion of a Run that is not live. A new verb.
    # 06C (owner rulings 2026-12-17/19): the release upgrade path, export -> fresh install -> load. New verbs.
    Rename((), ("job", "export"),
           "Write every Job (open, parked, closed, archived) with its threads to one versioned JSON file; read-only.",
           "tools.job_export:main", (("verb", "export"),)),
    Rename((), ("job", "load"),
           "Load a `job export` file of this release's export version: closed Jobs closed, open ones parked; replays.",
           "tools.job_export:main", (("verb", "load"),)),
    # 094 (owner 2026-12-22): the implementer/reviewer exchange in plain words, read-only. A new verb.
    Rename((), ("job", "rounds"),
           "Print the Job's current Run (or --run R) round by round: the implementer's report and the review's verdict and findings, whole.",
           "tools.job_rounds:main", (), "pin"),
    Rename((), ("job", "complete-run"),
           "Mark a Run that is not live COMPLETED with your free-text message (--message TEXT); no commit proof needed.",
           "tools.job_finish:complete_run", (), "pin"),
)
# Old spellings whose `--job` named the JOB (not a Run).
JOB_VALUED = {("manager", "archive-work"), ("manager", "restore-work")}

RENAMES = RENAMES + _JOB


# 01L S6c: Run verbs on R (DESIGN section 15). The owning parsers keep their
# wire operand (`--job R`) for replay; R is the first operand after the verb.
def _run_row(old, new, purpose, handler, words, slot="R", flag="--job"):
    return Rename(old, new, purpose, handler, _words(*words) if words else (), slot, flag if slot else None)


_RUN = (
    _run_row(("manager", "add-phase"), ("run", "add-phase"), "Add a phase to a MANUAL research container Run.",
             "tools.manual_job:main", ("add-phase",)),
    _run_row(("manager", "start-phase"), ("run", "start-phase"),
             "Start a phase: ordinary owner Start (--request-id) or a research-container phase.",
             "tools.job_manager:main", ("start-phase",)),
    _run_row(("manager", "finish-phase"), ("run", "finish-phase"), "Record a MANUAL research container phase outcome.",
             "tools.manual_job:main", ("finish-phase",)),
    _run_row(("manager", "settle-attempt"), ("run", "settle-attempt"),
             "Settle an exact ended attempt (--phase P --attempt A) through its original owners.",
             "tools.owner_settlement:main", ()),
    _run_row(("manager", "withdraw-start"), ("run", "withdraw-start"), "Withdraw an unadmitted owner Start.",
             "tools.start_withdrawal:main", ()),
    _run_row(("manager", "reassign-worker"), ("run", "reassign-worker"), "Reassign a Run role to an eligible configured worker.",
             "tools.worker_assignment:main", ()),
    # 084E1 (DESIGN SCH-2n amendment, owner 2026-12-20): the owner approval of any stage a template marks
    # `"approval": "owner"`. `run approval R` writes the approval document; `run approve R --document FILE` approves
    # exactly it. The design-only verbs are refused naming these (the former `--document` was the proposed
    # assignment, which the approval document now carries itself).
    Rename(("manager", "design-proposal"), ("run", "approval"),
           "Write the Run's owner approval document: the approved stage's checkpoint, the next assignment and the rulings.",
           "tools.design_approval_command:main", _words("approval"), "R", "--job", (("--document", None),)),
    _run_row(("manager", "approve-design"), ("run", "approve"),
             "Approve exactly the approval document `run approval R` wrote (--document FILE).",
             "tools.design_approval_command:main", ("approve",)),
    Rename(("run", "design-proposal"), ("run", "approval"), None, "tools.design_approval_command:main",
           _words("approval"), None, None, (("--document", None),)),
    Rename(("run", "approve-design"), ("run", "approve"), None, "tools.design_approval_command:main", _words("approve")),
    _run_row(("manager", "recover-answered"), ("run", "recover-answered"), "Recover the exact retained answered attempt.",
             "tools.recover_answered:main", ()),
    _run_row(("manager", "thread", "read"), ("run", "thread", "read"), "Read the Run's conversation, live or stopped.",
             "tools.job_thread:main", ("read",)),
    _run_row(("manager", "thread", "note"), ("run", "thread", "note"), "Post an owner note to the Run's conversation.",
             "tools.job_thread:main", ("note",)),
    _run_row(("manager", "thread", "ruling"), ("run", "thread", "ruling"), "Post or supersede an owner ruling.",
             "tools.job_thread:main", ("ruling",)),
    _run_row(("manager", "thread", "withdraw"), ("run", "thread", "withdraw"), "Withdraw an owner ruling.",
             "tools.job_thread:main", ("withdraw",)),
    _run_row(("manager", "thread", "answer"), ("run", "thread", "answer"), "Answer a worker request at its checkpoint.",
             "tools.job_thread:main", ("answer",)),
    _run_row(("manager", "thread"), ("run", "thread", "read"), None, "tools.job_thread:main", ("read",)),
    _run_row(("manager", "credential-recovery-withdraw"), ("run", "credential-recovery-withdraw"),
             "Withdraw a failed credential initialization (--attempt A, receipt and decision).",
             "tools.credential_recovery:main", ("credential-recovery-withdraw",), slot=None),
    _run_row(("manager", "review-uncertainty-items"), ("run", "review-uncertainty-items"),
             "Read delivered review uncertainty decisions (read-only).",
             "tools.review_uncertainty:main", ("review-uncertainty-items",), slot=None),
    _run_row(("manager", "recovery-item"), ("run", "recovery-item"), "Read a retained verification failure's owner item (--failure).",
             "tools.recovery_decision:main", ("recovery-item",), slot=None),
    _run_row(("manager", "recovery-decide"), ("run", "recovery-decide"), "Record the owner's retained-recovery decision (--failure).",
             "tools.recovery_decision:main", ("recovery-decide",), slot=None),
    _run_row(("manager", "publication-inspect"), ("run", "publication-inspect"), "Inspect a Run's held output publication.",
             "tools.publication_decision:main", ("publication-inspect",)),
    _run_row(("manager", "publication-decide"), ("run", "publication-decide"), "Record the owner's publication recovery decision.",
             "tools.publication_decision:main", ("publication-decide",)),
    _run_row(("manager", "publication-status"), ("run", "publication-status"), "Read a Run's publication recovery status.",
             "tools.publication_decision:main", ("publication-status",)),
    _run_row(("manager", "settlement-preview"), ("run", "settlement-preview"), "Preview settlement evidence for a stopped attempt.",
             "tools.stopped_settlement:main", ("settlement-preview",)),
    _run_row(("manager", "settle-stopped"), ("run", "settle-stopped"),
             "Record settlement of a proved stopped attempt (R, or --document).",
             "tools.stopped_settlement:main", ("settle-stopped",), slot="R?"),
    _run_row(("manager", "settlement-status"), ("run", "settlement-status"),
             "Read stopped-attempt settlement status (R, or --document).",
             "tools.stopped_settlement:main", ("settlement-status",), slot="R?"),
    _run_row(("manager", "settlement-remove"), ("run", "settlement-remove"), "Remove a settled runtime through its owner.",
             "tools.stopped_settlement:main", ("settlement-remove",)),
    # The Job-level replacement: --job there is already the Job (Work 034).
    Rename(("manager", "replace-run"), ("job", "replace-run"),
           "Request a replacement Run for a Job whose current Run is --expect-run R.",
           "tools.replace_run:main", (), "work", "--job"),
    # Owner ruling 2026-12-15 (RULINGS): the 045 host verbs and the 03F
    # replacement withdrawal. A host Run is opened for a Job; its phases are
    # Run actions; a reserved replacement is withdrawn from its Job.
    Rename(("manager", "open-host-run"), ("job", "open-host-run"),
           "Open a MANUAL host Run for the Job; dispatches no worker.",
           "tools.host_phase:main", _words("open-host-run"), "work", "--work"),
    _run_row(("manager", "add-host-phase"), ("run", "add-host-phase"), "Declare a planned host phase on a MANUAL host Run.",
             "tools.host_phase:main", ("add-host-phase",)),
    _run_row(("manager", "start-host-phase"), ("run", "start-host-phase"), "Start a host phase; reserves no allocation.",
             "tools.host_phase:main", ("start-host-phase",)),
    _run_row(("manager", "note-host-phase"), ("run", "note-host-phase"), "Append an attributed note or finding to an open host phase.",
             "tools.host_phase:main", ("note-host-phase",)),
    _run_row(("manager", "finish-host-phase"), ("run", "finish-host-phase"),
             "Finish a host phase with outcome, evidence locators and a note.", "tools.host_phase:main", ("finish-host-phase",)),
    Rename(("manager", "withdraw-replacement"), ("job", "withdraw-replacement"),
           "Withdraw the Job's unadmitted replacement Run --expect-run R.",
           "tools.replacement_withdrawal:main", (), "work", "--job"),
    # 01L S6c review: fresh-attempt keeps its own semantics (caller-chosen
    # --job-id/--submission-id/--work-id, a Work it may create, --project and
    # --source-commit, and replay of an interrupted admission); only the
    # prior Run moves to R. Pending the owner's DESIGN row: if declined, this
    # one row moves to HELD.
    _run_row(("manager", "fresh-attempt"), ("run", "fresh-attempt"),
             "Admit a fresh attempt at a failed Run R; an interrupted admission finishes on the same operands.",
             "tools.job_manager:fresh_attempt_main", (), flag="--prior-job"),
)

RENAMES = RENAMES + _RUN

# 01L S6e (owner RULINGS 2026-12-15, no lifecycle exception): the instance
# lifecycle and the admission drain move like every other verb. Deployed
# justfiles are regenerated for the runtime they drive (tools/bootstrap.py
# `deployed_justfile`), and cross-version tooling asks the addressed runtime
# which spelling it speaks (`spoken_by`), never tries one and swallows a
# refusal.
_LIFECYCLE = (
    Rename(("manager", "drain-admissions"), ("scheduler", "drain"), "Hold first dispatch of newly submitted Runs.",
           "tools.admission_control:main", (("command", "drain-admissions"),)),
    Rename(("manager", "resume-admissions"), ("scheduler", "resume"), "Resume admissions for the selected drain epoch.",
           "tools.admission_control:main", (("command", "resume-admissions"),)),
    Rename(("manager", "drain-status"), ("scheduler", "drain-status"), "Read the current admission drain.",
           "tools.admission_control:main", (("command", "drain-status"),)),
    Rename(("start",), ("instance", "start"), "Start instance services.",
           "tools.stack_command:lifecycle", (("verb", "start"),)),
    Rename(("stop",), ("instance", "stop"), "Stop instance services.",
           "tools.stack_command:lifecycle", (("verb", "stop"),)),
    Rename(("publish",), ("instance", "publish"), "Publish status snapshots.",
           "tools.stack_command:lifecycle", (("verb", "publish"),)),
    Rename(("repository",), ("instance", "repository"), "Show the instance repository.",
           "tools.stack_command:lifecycle", (("verb", "repository"),)),
    Rename(("upgrade-runtime",), ("instance", "upgrade-runtime"), "Replace a stopped instance runtime.",
           "tools.stack_command:lifecycle", (("verb", "upgrade-runtime"),)),
    Rename(("bootstrap",), ("instance", "bootstrap"), "Install or validate an instance from explicit inputs.",
           "tools.bootstrap:main"),
)

RENAMES = RENAMES + _LIFECYCLE

# Designed, not applied, pending an owner decision. Empty since 01L S6e.
HELD = ()

# THE SPELLING A RUNTIME SPEAKS, as its `identity` document says it
# (`cli_spelling`). A runtime that does not say is older than 01L S6e and
# still serves the lifecycle and drain verbs under their old names. Every
# other renamed verb is not used across versions.
SPELLING = 3
# 035: spelling 3 also takes the one idempotency operand `--request-id`; a
# spelling-2 runtime (01L S6e) serves the new verbs with the former operands.
VERBS_SPELLING = 2


def speaks_new(identity, at=VERBS_SPELLING):
    """True when the runtime that answered `identity` serves 01L S6e names
    (`at` 3: and `--request-id`)."""
    held = (identity or {}).get("cli_spelling")
    return type(held) is int and held >= at


# THE FORMER IDEMPOTENCY OPERANDS (035). Every owner and operator command
# takes `--request-id`; `run thread answer --request` names the phase request
# being answered, not a retry identity, so it is kept there.
_FORMER_REQUEST = ("--operation", "--operation-id", "--request")
_KEEPS_REQUEST = (("run", "thread"),)


def former_request(argv):
    """The refusal for a former idempotency operand on an installed line, or None.

    Checked by the router before any instance is read, so the answer is the
    same with or without a running stack."""
    for before, after in zip(argv, request_spelling(argv)):
        if before != after:
            flag, _, value = before.partition("=")
            if not value:
                at = argv.index(before) + 1
                value = argv[at] if at < len(argv) else "ID"
            return ("renamed: `" + flag + "` is now `--request-id`; use `--request-id " + value + "` ("
                    + "a fresh UUID you generate; the same id with the same arguments replays the original result; "
                    "the same id with different arguments refuses)")
    return None


def request_spelling(argv):
    """`argv` with every former idempotency operand spelled `--request-id`."""
    keep = tuple(argv[:2]) in _KEEPS_REQUEST or tuple(argv[1:3]) in _KEEPS_REQUEST
    out = []
    for word in argv:
        flag, eq, value = word.partition("=")
        if flag in _FORMER_REQUEST and not (keep and flag == "--request"):
            word = "--request-id" + eq + value
        out.append(word)
    return out


def spoken_by(identity, argv):
    """`argv`, written in the OLD spelling, as the runtime that answered
    `identity` understands it: unchanged for an older runtime, else its
    current spelling. Detection is by the runtime's own identity, never by
    trying one spelling and reading a refusal."""
    argv = list(argv)
    if not speaks_new(identity):
        return argv
    found = match(argv)
    argv = list(found[1]) if found else argv
    return request_spelling(argv) if speaks_new(identity, SPELLING) else argv


NOUN_HELP = {
    "scheduler": "Run and control the scheduler service.",
    "instance": "Instance execution lifecycle and credential cleanup.",
    "admin": "Store conversion, display IDs, recovery sets and writer qualification.",
    "attempt": "Read one attempt's logs and diagnostics.",
    "job": "Act on one Job (J: display ID such as 0AB, or full <8 hex>-W<n>); Run verbs act on its pinned current Run.",
    "run": "Act on one Run (R: its full UUID); a Job ID in the R slot is refused, naming the Job's current Run.",
}

# Verb groups inside a noun (`job thread open`): their one-line purpose.
GROUP_HELP = {("job", "thread"): "Open or post to a Job's discussion threads.",
              ("job", "prerequisite"): "Add or remove a Job's prerequisite edges.",
              ("job", "record"): "A Job's dossier binding and citations.",
              ("run", "thread"): "Read or post to a Run's conversation, live or stopped."}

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
        if item is not None and row.flag == "--job" and row.slot in ("run", "pin") and row.old not in JOB_VALUED:
            # The old `--job` named a RUN (a Run verb, slot "R", keeps it as R). J alone means J's CURRENT Run, which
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
    if item is None and row.slot in ("R",):
        item = "<R>"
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
            if row.new[0] in ("job", "run"):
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
    for flag, said in (("--instance", "--instance"), ("--comment", "--comment"), ("--operation", "--request-id"), ("--request-id", "--request-id")):
        value, _ = _take(rest, flag)
        if value is not None:
            kept += [said, value]
    return spelled(["run", "close", run, *kept])


def _close_job_refusal(operands, run):
    """`manager close-job` of a Run a Job owns (or may own): that Run closes
    with its Job. Show `job close J`'s own operands, not the old ones; J is
    filled in when the instance names the owning Job."""
    job = _job_of_run(operands, run) if run else None
    comment, _ = _take(operands, "--comment")
    line = spelled(["job", "close", job or "<J>", "--instance", _take(operands, "--instance")[0] or "<instance.json>",
                    "--participant", "<owner-participant>", "--request-id", "<new-uuid>", "--outcome", "<outcome>",
                    "--rationale", comment or "<text>"])
    said = ("renamed: `manager close-job` is now `job close J`: a Run that a Job owns closes with its Job (its ended or "
            "owner-held Runs first, then the Job), with the operands below; use `" + line + "`")
    if job is None:
        said += ("; J is the Job that owns Run " + (run or "R") + ", which this refusal could not read: list Jobs with their Runs with `"
                 + spelled(["status", "--instance", "<instance.json>"]) + "`")
    return said + "; a MANUAL research container that belongs to no Job closes with `" + run_close_spelling(operands, run or "R") + "`"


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
    if moved_only and row.new[0] in ("job", "run"):
        return None
    if row.old == ("manager", "close-job"):
        operands = [word for word in argv[2:] if word != "--debug"]
        run, _ = _take(operands, "--job")
        if run and _jobless_run(operands, run):
            return ("renamed: `manager close-job` of a Run that belongs to no Job is now `run close R`; use `"
                    + run_close_spelling(operands, run) + "`")
        return _close_job_refusal(operands, run)
    said = "renamed: `" + " ".join(row.old) + "` is now `" + " ".join(row.new) + _item(row) + "`; use `" + spelled(flag_user(request_spelling(new))) + "`"
    if row.flag in ("--job", "--prior-job") and any(word.startswith("<Job-of-Run-") for word in new):
        said += ("; J is the Job that owns that Run, which this refusal could not read: list Jobs with their Runs with `"
                 + spelled(["status", "--instance", "<instance.json>"]) + "`")
    return said


def _item(row):
    """The item operand a new spelling names: J, R, [R] or nothing."""
    return {"R": " R", "R?": " [R]", None: ""}.get(row.slot, " J")


def moved_help(family):
    """{old verb: 'Renamed: use ...'} for help listings of a family that kept other verbs."""
    return {row.old[1]: "Renamed: use `" + spelled(row.new) + _item(row) + "`."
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
    if row.new[0] in ("job", "run"):
        from tools import job_command
        return job_command.run(row, list(rest))
    function = resolve(row)
    named = dict(row.extra)
    if "prog" in inspect.signature(function).parameters:
        named["prog"] = spelled(row.new)
    return function(list(rest), **named)


def map_lines(rows=RENAMES):
    return ["| `" + " ".join(row.old) + (" " + row.flag + " X" if row.flag else "") + "` | `" + " ".join(row.new)
            + _item(row) + "` |" for row in rows if row.old]


def spelling(words):
    """The CURRENT installed spelling of a command named by its old words."""
    found = match(list(words))
    return spelled([word for word in found[1] if word != "<J>"] if found else list(words))


# 05A (owner ruling 2026-12-16): user vocabulary is Job and Run only. A leaf's
# flag the owning parser still spells with a former word is renamed at the
# installed router: the user's spelling is translated to the wire spelling the
# owning parser (and its replay identity) keeps, the old spelling refuses
# naming the new one, and the leaf's help shows only the new spelling.
# (leaf words, old flag, new flag, old metavar, new metavar)
FLAGS = (
    (("job", "create"), "--job-id", "--run-id", "JOB_ID", "RUN_ID"),
    (("job", "create"), "--work-scope", "--job-scope", None, None),
    (("job", "schedule"), "--job-id", "--run-id", "JOB_ID", "RUN_ID"),
    (("job", "schedule"), "--work-scope", "--job-scope", None, None),
    (("run", "fresh-attempt"), "--job-id", "--run-id", "JOB_ID", "RUN_ID"),
    (("run", "fresh-attempt"), "--work-id", "--job", "WORK_ID", "J"),
    (("pool", "compose-worker"), "--work-id", "--job", "WORK_ID", "J"),
    (("view",), "--job", "--run", "JOB", "RUN"),
)


def _flag_rows(argv):
    words = [word for word in argv if word != "--debug"]
    return [row for row in FLAGS if tuple(words[:len(row[0])]) == row[0]]


def _flag_of(word):
    return word.partition("=")[0]


def flag_refusal(argv):
    """The refusal for a renamed flag on its leaf, or None."""
    for leaf, old, new, _, _ in _flag_rows(argv):
        for at, word in enumerate(argv):
            if _flag_of(word) == old:
                value = word.partition("=")[2] if "=" in word else (argv[at + 1] if at + 1 < len(argv) else new_value(new))
                return ("renamed: `" + old + "` on `" + " ".join(leaf) + "` is now `" + new + "`; use `" + new + " "
                        + shlex_quote(value) + "`")
    return None


def new_value(flag):
    return "<" + flag.lstrip("-") + ">"


def flag_user(argv):
    """`argv` (a suggested new spelling) with each renamed flag in its new spelling."""
    rows = _flag_rows(argv)
    if not rows:
        return list(argv)
    user = {old: new for _, old, new, _, _ in rows}
    out = []
    for word in argv:
        flag, eq, value = word.partition("=")
        out.append(user[flag] + eq + value if flag in user else word)
    return out


def shlex_quote(value):
    import shlex
    return shlex.quote(value)


def flag_wire(argv):
    """`argv` with each renamed flag's new spelling put back as the wire spelling."""
    rows = _flag_rows(argv)
    if not rows:
        return list(argv)
    wire = {new: old for _, old, new, _, _ in rows}
    out = []
    for word in argv:
        flag, eq, value = word.partition("=")
        out.append(wire[flag] + eq + value if flag in wire else word)
    return out


def flag_text(argv, text):
    """A leaf's help or diagnostic with its renamed flags shown in the new spelling."""
    import re
    for _, old, new, old_var, new_var in _flag_rows(argv):
        text = re.sub(r"(?<![\w-])" + re.escape(old) + r"(?![\w-])", new, text)
        if old_var:
            text = re.sub(r"\b" + re.escape(old_var) + r"\b", new_var, text)
    return text
