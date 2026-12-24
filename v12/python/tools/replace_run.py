"""Owner replace-run: a fresh Run on the same Job (DESIGN JR-1, JR-2, JR-4).

Work 034. A thin installed surface over the existing S3 owners: Authority's
run selection elects one successor, `run_replacement.replace_run` reserves and
binds it, and the serving manager's `resume_replacements` settles the old Run's
barrier, admits the successor and launches it. This module only resolves the
operator's operands, refuses a Run that is still live, derives the retained
input the Worker Manager already attests, and reports the new Run.

`--request-id` is the idempotency key: the same id with the same arguments
replays the original receipt, including the reserved successor; the same id
with different arguments is refused. The successor's UUID is minted here once,
on the first acceptance, and is read back from the reservation on every replay.
"""
from tools import command_errors
from contextlib import ExitStack
import json
import sys
from uuid import uuid4

from baton_v12.authority import Authority, Refusal
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, cancellation, creation, documents, job_archive, projection, run_replacement, scheduler, templates
from baton_v12.job_manager.reading import _ReadOnly
from baton_v12.worker_manager import ControlStore, boundaries
from tools import instance, project_catalog

COMMAND = "replace-run"
SCHEMA = "baton.v12.replace-run/1"
# A stage in one of these states is still being worked, offered or answered:
# its Run is live and is not replaced. `blocked` is a dependent that a failed
# or cancelled phase will never open.
_LIVE_STATES = tuple(state for state in documents.STAGE_STATES
                     if state not in documents.TERMINAL_STAGE_STATES and state != "blocked")
_ENDED_STATES = ("exceptional", "cancelled")


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def live_reason(jobs, control, authority, *, work_id, run, instance=None):
    """Why Run `run` is still live, or None when it failed, was cancelled or (092 M3) completed held by mail.

    Replacement is for a Run that has ended: a cancellation whose shutdown is
    complete, or a failed phase with nothing still running, offered, answered
    or pending an owner Start. The S3 barrier is then read for the Run itself,
    so a runtime that may still execute, an unreleased allocation, an active
    writer, an unsettled offer or an Authority assignment keeps it live.
    """
    document = projection.status(jobs, _ReadOnly(control), observed_at=jobs._now(), job_ids=[run])
    job = next((one for one in document["jobs"] if one["job_id"] == run), None)
    if job is None:
        return "Run " + run + " is not recorded in this instance"
    # 03Y: a cancellation whose shutdown is COMPLETE has proved every runtime
    # ceased and settled; a phase still projected `answering` (a held review
    # answer the conclusion owner will never take after cancellation) is not
    # execution. The S3 barrier below still decides what keeps the Run live.
    ended = (job.get("cancellation") or {}).get("shutdown") == "complete"
    for stage in job["stages"]:
        if stage["state"] in _LIVE_STATES and not (ended and stage["state"] == "answering"):
            return "Run " + run + " is live: phase " + stage["kind"] + " is " + stage["state"]
        if stage.get("owner_start_pending"):
            return "Run " + run + " is live: phase " + stage["kind"] + " has a pending owner Start"
    # 07W: a cancellation whose cleanup is outstanding is THE ONE GUARD's (`cancellation.require_cleaned`,
    # asked by the command before this), never a separate check here.
    # 092 M3 (plan 3.3): A COMPLETED RUN HELD ONLY BY CROSS-TEAM MAIL it never handled (status's `mail.unhandled`,
    # read by the one rule `mail_delivery.unhandled`) is replaced too -- the exit that hold prints; its candidate was
    # never READY. Its integration is the replacement barrier's own rule (`run_replacement.acceptance`).
    held_by_mail = bool((job.get("mail") or {}).get("unhandled"))
    if job.get("cancellation") is None and not held_by_mail and not any(stage["state"] in _ENDED_STATES
                                                                          for stage in job["stages"]):
        return "Run " + run + " is live: no phase failed and it was not cancelled"
    barrier = scheduler.replacement_barrier(jobs, authority, control, dict(work_id=work_id, predecessor=run, job_id=run))
    if barrier["holds"]:
        hold = barrier["holds"][0]
        reason = "Run " + run + " is live: " + hold["kind"] + " (" + hold["identity"] + (
            " held by attempt " + hold["attempt_id"] if hold.get("attempt_id") else "") + ")"
        if hold["kind"] == "dispatch intent requires reconciliation":
            # 03P: an in-flight launch whose runtime may still act; no owner
            # command settles it, the serving manager does from positive evidence.
            reason += ("; the serving manager settles it from the runtime owner's positive ending -- follow it with "
                       + job_archive.step("view", job=work_id, instance=instance) + " and inspect the attempt with `attempt diagnostics`, then rerun this "
                       "replace-run with the same --request-id")
        elif hold["kind"] in ("offer requires settlement", "allocation requires settlement", "custody resource requires release",
                              "runtime custody requires positive cessation and returned resources"):
            # 03Q/03U: a cancelled Run's never-started attempts, and the writers
            # of its ceased started attempts, are settled by the serving
            # manager through the worker that holds their claim.
            reason += ("; the serving manager settles it through the worker that holds the attempt's claim once the Run is "
                       "cancelled -- if it is not, run " + job_archive.step("cancel", job=work_id, run=run, instance=instance) + "; follow it with "
                       + job_archive.step("cancel_status", job=work_id, run=run, instance=instance) + " "
                       "and `attempt diagnostics`, then rerun this replace-run with the same --request-id")
        return reason
    return None


def retained_input(jobs, control, *, work_id, run, base):
    """06O rule D / item 1: only a checkpoint on a Baton-made line is carried.

    A kept checkpoint on a line made before Baton captured each turn (no
    Baton repository) is never input: the successor starts FRESH from the
    Job's original base, its reservation records no retained input, and
    every ancestor lookup passes through here, so a later replacement can
    never resurrect that checkpoint."""
    found = _retained_input(jobs, control, work_id=work_id, run=run, base=base)
    return found if found is None or untrusted(control, found) is None else None


def untrusted(control, retained):
    """The line path holding `retained` when that line is not Baton-made,
    else None."""
    from baton_v12.checkpoint_profiles import baton_made
    row = control._connection.execute(
        "SELECT l.line_path FROM review_lines l JOIN line_writers w ON w.line_id=l.line_id WHERE w.runtime_attempt_id=?",
        (retained["producing_attempt"],)).fetchone()
    # A producer whose line row is gone is left to the existing refusals.
    return None if row is None or baton_made(row["line_path"]) else row["line_path"]


def _retained_input(jobs, control, *, work_id, run, base):
    """The predecessor line's current frozen checkpoint, as attributed input.

    The Worker Manager's own attestation decides: the line of `run` (its Run
    scope, or the Work's original line), its current checkpoint's head and
    tree, and the attempt whose writer froze it. A line with no checkpoint, or
    one whose head is the original review base, carries nothing and the new
    Run starts from that base. S3 re-proves custody, writer release, base and
    head before it materializes this input.
    """
    scope = creation.run_scope_of(jobs, run)
    line = control._connection.execute(
        "SELECT line_id,declared_base,current_checkpoint_id FROM review_lines WHERE authority_uuid=? AND work_id=? AND coalesce(run_id,'')=?",
        (jobs.authority_uuid, work_id, scope or "")).fetchone()
    if line is None and scope is not None:
        # 03I: a replacement Run refused before it created its own line still
        # holds its predecessor's retained input. Carry it forward from the
        # line that input came from, at that line's CURRENT checkpoint, so a
        # second replacement neither drops the candidate nor repeats a stale one.
        carried = _carried(jobs, control, work_id=work_id, run=run, base=base)
        if carried is None:
            return None
        line = control._connection.execute(
            "SELECT l.line_id,l.declared_base,l.current_checkpoint_id FROM review_lines l JOIN line_writers w ON w.line_id=l.line_id WHERE w.runtime_attempt_id=? AND l.authority_uuid=? AND l.work_id=?",
            (carried['producing_attempt'], jobs.authority_uuid, work_id)).fetchone()
        if line is None:
            _refuse("the retained input of Run " + run + " names a producer whose line is gone; replace Run " + run
                    + " is not possible with its candidate -- close the Job with " + job_archive.step("close", job=work_id, outcome="<outcome>")
                    + " or submit a successor Job")
    elif line is not None and scope is not None and line["current_checkpoint_id"] is None:
        # 03X: this Run's line froze nothing of its own (an `unable` ending
        # checkpoints nothing), so its only candidate is the input it was
        # given. Carry that input on; `line_for` re-proves it is still its
        # producer line's current frozen checkpoint.
        return _carried(jobs, control, work_id=work_id, run=run, base=base)
    if line is None or line["current_checkpoint_id"] is None:
        return None
    if line["declared_base"] != base:
        _refuse("the predecessor line's base differs from the original review base; carry it explicitly")
    checkpoint = control._connection.execute(
        "SELECT c.head_object,c.tree_object,c.state,w.runtime_attempt_id FROM line_checkpoints c JOIN line_writers w ON w.writer_id=c.writer_id WHERE c.checkpoint_id=?",
        (line["current_checkpoint_id"],)).fetchone()
    if checkpoint is None or checkpoint["state"] != "frozen":
        _refuse("the predecessor line's current checkpoint is not frozen")
    if checkpoint["head_object"] == base:
        # 03X: a line created at the base (its reserved input was dropped)
        # that froze only the base produced nothing; the candidate it should
        # have carried is still the nearest retained input up its lineage.
        if scope is not None and _reserved(jobs, run) is None:
            return _carried(jobs, control, work_id=work_id, run=run, base=base)
        return None
    return dict(head=checkpoint["head_object"], tree=checkpoint["tree_object"], producing_attempt=checkpoint["runtime_attempt_id"])


def _reserved(jobs, run):
    """The retained input recorded when Run `run` was reserved, or None."""
    return next((one['retained'] for one in run_replacement.reservations(jobs._connection) if one['job_id'] == run), None)


def _carried(jobs, control, *, work_id, run, base):
    """03X: the retained input Run `run` holds when its own line froze nothing.

    Its reservation's input when one was recorded; when that reservation
    dropped it (null), the candidate its PREDECESSOR carries, measured afresh
    by the same rules, so a newer frozen checkpoint on the predecessor's line
    still wins over an older input further up the lineage.
    """
    retained = _reserved(jobs, run)
    if retained is not None:
        return retained
    from baton_v12.job_manager import job_control
    lineage = job_control.run_lineage_in(jobs._connection, run)
    if len(lineage) < 2:
        return None
    return retained_input(jobs, control, work_id=work_id, run=lineage[1], base=base)


def _successor_resolution(original, successor):
    request = templates._request_of(original)
    request["task"] = dict(request["task"], job_id=successor, submission_id="replacement-" + successor)
    # 084B2c: a team template's Run is resolved again from the stages its resolution froze (`templates._pinned_file`).
    return templates.resolve(request, configuration=templates._configuration_of(original),
                             installed=templates._pinned_file(original))


def _next_action(jobs, control, authority, binding, display):
    barrier = scheduler.replacement_barrier(jobs, authority, control, binding)
    first = binding["selection"]["job_id"]
    if scheduler_active(jobs, binding):
        return "Run " + first + " is the acting Run of Job " + display + "; follow it with `job status " + display + "`"
    if barrier["holds"]:
        hold = barrier["holds"][0]
        return ("waiting: the serving manager launches Run " + first + " after the predecessor's "
                + hold["kind"] + " (" + hold["identity"] + ") settles")
    return "the serving manager admits Run " + first + " and launches its first phase on its next pass"


def scheduler_active(jobs, binding):
    return jobs.operation_record(scheduler.REPLACEMENT_ACTIVE + ":" + binding["operation_id"]) is not None


FLAGS = dict(job="the Job (J)", expect_run="--expect-run", reason="--reason", tier="--tier")


def _earlier(jobs, request_id, reserved):
    """`job replace-run` as a build before request bindings journalled it:
    its reservation (the Job, the expected Run, the reason) and the owner
    tier recorded under the request id. A reservation without a tier record
    named no --tier."""
    from baton_v12.job_manager import cost_tier
    records = cost_tier.requested(jobs, request_id)
    tier = records["tier"]

    def earlier(acts):
        if "ID" in acts:
            return None
        other = next((one for one in (tier, records["fit"]) if one is not None and one.get("origin") != "job replace-run"), None)
        if other is not None:
            return dict(verb=other.get("origin"), arguments={}, completed=True)
        if reserved is not None:
            return dict(verb="job replace-run", completed=True, arguments=dict(
                job=reserved["work_id"], expect_run=reserved["predecessor"], reason=reserved["reason"],
                tier=tier["tier"] if tier is not None else None))
        if tier is None:
            return None
        return dict(verb="job replace-run", completed=False, arguments=dict(job=tier["work_id"], tier=tier["tier"]))
    return earlier


def replace(selector_path, *, job, expect_run, request_id, reason, clock, tier=None):
    selector = instance.read(selector_path)
    instance.verify(selector)
    places = instance.layout(selector["destination"])
    owner = project_catalog._authenticate(selector, selector_path)
    boundaries.text(reason, "replacement reason")
    if not reason.strip():
        _refuse("replace-run requires a nonblank --reason")
    with ExitStack() as opened:
        authority = opened.enter_context(Authority.open(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]))
        jobs = opened.enter_context(JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="owner-replace-run", clock=clock))
        control = opened.enter_context(ControlStore.open_readonly(selector["control_store"], incarnation="owner-replace-run", clock=clock))
        from baton_v12.job_manager import cost_tier
        from tools import owner_request
        work_id = authority.resolve_work(job)
        display = authority.work_display_id(work_id)
        # Owner ruling 2026-12-16 (05Q review r6): ONE REQUEST ID, ONE
        # COMPLETE REQUEST. The owner is authenticated above; the Authority
        # then answers, in one transaction, what this id is -- matched on the
        # Job, --expect-run, --reason and --tier (present or absent) --
        # before anything is journalled and before the Run selection, the
        # Run's liveness or today's catalog is read. An id bound to exactly
        # this request replays (its reservation carries every operand); one
        # that means another command or other arguments refuses and nothing
        # is written; only a NEW replacement is checked against current
        # state, and it is bound before its first record.
        reserved = run_replacement.receipt(jobs, request_id, run_replacement.RESERVE)
        request = dict(request_id=request_id, verb="job replace-run", flags=FLAGS,
                       arguments=dict(job=work_id, expect_run=expect_run, reason=reason, tier=tier),
                       earlier=_earlier(jobs, request_id, reserved))
        attached, dropped = None, None
        try:
            held = owner_request.matched(authority, owner, **request)
            if held is not None and reserved is None:
                # Review r7 (A3): THE RESERVATION IS READ AGAIN ON A MATCH. An
                # identical request may have completed between the read above
                # and the Authority's answer; its reservation carries the
                # successor it elected, and that original receipt is replayed
                # before any selection check and before a new Run is minted.
                reserved = run_replacement.receipt(jobs, request_id, run_replacement.RESERVE)
            if held is None and tier is not None:
                # 05C (SCH-3c), 05Q review r3: a NEW request's tier is
                # checked against THE ONE SCALE it is then recorded under.
                # Review r4 (a): a stale active generation is no acceptance
                # gate once the configured pool was refreshed (JR-2); the
                # successor's dispatch waits for its activation.
                from tools import job_capture_command
                attached = job_capture_command.checked_tier(jobs, selector["destination"], tier, nothing="replaced")
        except ContractRefusal as refusal:
            _refuse(refusal.message + "; nothing was replaced")
        if reserved is not None:
            # Exact replay: every operand comes back from the reservation; a
            # changed argument is refused by the reservation's own signature.
            if (reserved["work_id"], reserved["predecessor"], reserved["reason"], reserved["instance_id"]) != (work_id, expect_run, reason, selector["destination"]):
                _refuse("request id " + request_id + " was used with different arguments")
            operands = dict(expect_revision=reserved["expect_revision"], resolution=reserved["resolution"],
                            source=reserved["source"], retained=reserved["retained"])
        else:
            # A NEW ACTION (also a bound request that never reserved): the
            # selection checks apply.
            # 05S round 4 (T1): THE STANDING CHECKS ARE `run_replacement.acceptance`,
            # the one function a printed `job replace-run` is asked of before it
            # is printed. Whether the Run has ended is asked between them, as before.
            cancellation.require_cleaned(jobs, expect_run, control)  # 07W: the one guard first, with its exits
            accepted = run_replacement.acceptance(jobs, authority, work_id=work_id, run=expect_run, display=display)
            if accepted["selection"] is not None:
                _refuse(accepted["selection"])
            reason_live = live_reason(jobs, control, authority, work_id=work_id, run=expect_run, instance=selector_path)
            if reason_live is not None:
                _refuse(reason_live + "; replace-run needs an ended Run")
            if accepted["refusals"]:
                _refuse(accepted["refusals"][0])
            # 084B2b (review r1 8): THE SUCCESSOR'S BINDING SET, before anything is recorded -- 084T's feasibility
            # function over the instance's pool at the successor's tier, with its fixes as data.
            from baton_v12.exits import exits_of, refusal as refused
            from tools import creation_ports
            try:
                creation_ports.refuse_infeasible_run(jobs, expect_run, work_id, selector["destination"], selector_path,
                                                     tier=tier, effect="nothing was replaced")
            except creation_ports.BindingRefusal as refusal:
                raise refused("refused", "precondition", str(refusal), exits_of(refusal)) from None
            runs, source = accepted["runs"], accepted["source"]
            successor = str(uuid4())
            kept = _retained_input(jobs, control, work_id=work_id, run=expect_run, base=source["revision"])
            dropped = None if kept is None else untrusted(control, kept)
            operands = dict(expect_revision=runs["revision"], resolution=_successor_resolution(accepted["resolution"], successor),
                            source=source, retained=None if dropped is not None else kept)
            try:
                held, created, _ = owner_request.bound(authority, owner, **request, attached=attached)
            except ContractRefusal as refusal:
                _refuse(refusal.message + "; nothing was replaced")
            # The same on a match found at the binding: an identical request
            # bound this id while this one was being checked.
            reserved = None if created else run_replacement.receipt(jobs, request_id, run_replacement.RESERVE)
            if reserved is not None:
                operands = dict(expect_revision=reserved["expect_revision"], resolution=reserved["resolution"],
                                source=reserved["source"], retained=reserved["retained"])
        if tier is not None:
            # 05C (SCH-3c): THE OWNER'S TIER FOR THE SUCCESSOR, journalled for
            # the Job before the replacement, so the new Run starts at it (an
            # owner tier wins over a design's). Derived from the bound
            # request: a retry replays it, and an interrupted request keeps it.
            cost_tier.record_asked(jobs, dict(held.get("attached") or {}, work_id=work_id, request_id=request_id,
                                              origin="job replace-run", tier=tier, fit=None))
        binding = run_replacement.replace_run(jobs, authority, owner, operation_id=request_id, instance_id=selector["destination"],
                                              work_id=work_id, expect_run=expect_run, reason=reason, **operands)
        waiting = cost_tier.awaited(jobs, work_id) if tier is not None else None
        waits = waiting is not None and waiting.get("request_id") == request_id
        return dict(**({"tier": tier} if tier is not None else {}),
                    # 06O item 1: the decision, said where the owner reads it.
                    **({"fresh_start": "the kept checkpoint " + kept["head"] + " of Run " + expect_run + " is on a line made "
                        "before Baton captured each turn, so it is not carried; the new Run starts from the Job's original "
                        "base"} if dropped is not None else {}),
                    # Review r4 (a): accepted, dispatch deferred until the
                    # refreshed pool is the active one.
                    **({"tier_awaits_pool_generation": waiting["awaits_generation"]} if waits else {}),
                    schema=SCHEMA, request_id=request_id, job=display, work_id=work_id, predecessor=expect_run,
                    run_id=binding["job_id"], revision=binding["selection"]["revision"],
                    original_review_base=binding["original_review_base"], retained=binding["retained"],
                    # 061 (review r2, R3): the instance's own justfile by absolute path, so both lines run from
                    # any directory and reach this instance, not whichever justfile is nearest.
                    # 07R: each line by the instance's channel (`instance.lifecycle`); a release instance has no justfile.
                    next_action=(("waiting: restart the stack (`" + instance.lifecycle(places, "stop", instance.channel(selector),
                                                                                        selector.get("identity"))
                                  + "`, then `" + instance.lifecycle(places, "start", instance.channel(selector),
                                                                     selector.get("identity"))
                                  + "`); its next start activates the refreshed pool generation "
                                  + str(waiting["awaits_generation"]) + ", and the successor Run starts at tier " + str(tier)
                                  + " once it is active") if waits
                                 else _next_action(jobs, control, authority, binding, display)))


# 085 (D46): operands that would change what a Run executes. replace-run takes none of them (JR-2).
NEW_TEXT = ("--title", "--objective", "--statement", "--task", "--acceptance", "--source-commit", "--job-scope",
            "--test-scope")


def _refuse_new_text(argv):
    """085 (owner 2026-12-20, D46): `job replace-run` reruns the same text, acceptance and source (DESIGN JR-2). A
    command naming new text, acceptance, scope or source is refused BEFORE the parser's generic error, with the
    supported path as exits on the selected instance: create a Job that supersedes it, then finish this one. No
    same-text rerun is offered: the caller asked for new text, and its --expect-run may be stale (review r2)."""
    named = sorted({word.split("=", 1)[0] for word in argv if word.split("=", 1)[0] in NEW_TEXT})
    if not named:
        return
    from baton_v12.job_manager import job_words
    pre = command_errors.ArgumentParser(prog="job replace-run", add_help=False)
    for flag in ("--instance", "--job"):
        pre.add_argument(flag, default=None)
    known, _ = pre.parse_known_args(argv)
    # 09K: the instance as given or handed over by the dispatcher; none (a release's command): the operand to fill.
    selected = known.instance or "<instance.json>"
    raise job_words.successor_refusal("`job replace-run` takes no " + ", ".join(named) + ": it reruns the Job's "
                                      "current text, acceptance and source", known.job or "<job>", selected)


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(prog="manager replace-run", description=__doc__.split("\n\n")[0])
    parser.add_argument("--instance", default=None,
                        help="installed instance.json selector (default: this command's own instance)")
    parser.add_argument("--job", required=True, help="the Job: its display id (e.g. 02M) or full Work id")
    parser.add_argument("--expect-run", required=True, help="the full UUID of the Job's current Run; a stale Run refuses with no effects")
    command_errors.request_id(parser, required=True)
    parser.add_argument("--reason", required=True, help="why the Run is replaced")
    parser.add_argument("--tier", type=int, default=None,
                        help="05C: the successor Run's starting cost tier (1 everyday, 2 strong, 3 hard, or any tier the "
                             "instance's model catalog places, 0 included); "
                             "omitted, the Job's owner tier, else a design's, else the instance's start tier")
    _refuse_new_text(argv)
    args = parser.parse_args(argv)
    try:
        # 059 (owner ruling 2026-12-16): omitted, the CLI's own instance -- handed over by the dispatcher (09K).
        result = replace(instance.selector_path(instance.given(args.instance)), job=args.job, expect_run=args.expect_run,
                         request_id=args.request_id, reason=args.reason, clock=clock or _utc_clock(), tier=args.tier)
    except Refusal as refusal:
        raise ContractRefusal("refused", "precondition", str(refusal)) from refusal
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0
