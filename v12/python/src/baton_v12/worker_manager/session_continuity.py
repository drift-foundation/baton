"""Job 05K: best-effort resume of a stage's provider conversation.

Owner rulings 2026-12-16 (DESIGN section 9, "Best-effort session resume";
design K): keep each attempt's provider session id with its worker and hand
it back to the NEXT attempt of the same stage. Owner ruling 2026-12-24: a
worker is used like a person in one continuous chat. EVERY stage is sticky
and resumes its own session -- a review stage exactly like a coder or
researcher stage -- and a MANUAL operation by its frozen stage key. A session
belongs to one worker in one stage of a Job: a stage resumes only its own
earlier rounds on the same worker, never another stage's session, and a
session is never shared or copied between workers or stages.
THE RESUME RUNS IN PLACE: the resuming attempt is an ordinary attempt on the
ordinary line, in the ordinary container; the only difference is the provider
session it is handed. One container per attempt: it runs only the resumed
turn. A resume that succeeds ends like any attempt. A resume that fails ends
as an ABANDONED CORRECTION the manager itself declares ("resume discarded:
<reason>", `abandon`), the existing `review_cycles.restore_abandoned_correction`
puts the line back at the checkpoint the correction was based on, and ONE
fresh successor attempt of the same round runs over the restored line.
Nothing here holds, refuses or blocks a Run: the provider transcript is a
cache, and the reviewed checkpoint plus the correction inputs (task, handoff,
findings, attachments) stay the accepted state. A review writes no line, so
its failed resume has nothing to put back: it is abandoned and its one fresh
successor runs over the same frozen checkpoint.

Records, all in the control store's operations journal (no schema change):

  * `provider-resume.decided` -- what one attempt was told before launch, as
    the `provider-resume.json` document beside its task. Resume is decided
    only on PROOF (review r1 R2): the source is the immediately preceding
    attempt of this stage on this worker, its settled record names a session of the same
    vendor, its runtime has provably ceased while it still holds its HOME,
    its HOME holds exactly one provenance- and content-validated transcript
    whose digest the document carries, the line can be put back if the
    resume fails (`unrestorable`), and the Run's allowance for the fresh
    successor is reserved. Anything short of that is fresh with the reason.
    Journalled first, so a restart replays it.
  * `provider-session.settled` -- written once when an attempt settles (its
    worker answered, or its runtime ended): worker, requested and actual
    session, the outcome the worker's invocation ledger proves, the fallback
    reason, and per-invocation usage, cost and elapsed time with whether each
    is measured, incomplete or unavailable (review r1 R3). Status, attempt
    detail and the TUI read only this record (and the decision while the
    attempt runs); nothing is inferred from a partial stdout.
  * `provider-resume.abandoned` -- THE MANAGER-MADE ABANDONMENT RECORD
    (design K): this manager's decision that one attempt's resume failed and
    that the attempt ends as an abandoned correction. It is journalled
    BEFORE anything about the attempt's answer is recorded, and it is the
    declaration the manager then makes through the abandoned ending's own
    owner (`intake.abandon_attempt`): see `abandon`.

The worker's invocation ledger is the `provider.session` attempt log stream:
one JSON line per provider invocation and one `settled` line, written by the
adapter as each invocation ends.
"""
import json
import os
import re

from ..contracts import ContractRefusal, digest
from .store import manager_signature
from . import attempt_logs, model_attribution

DOCUMENT = "provider-resume.json"
SCHEMA = "baton.provider-resume/1"
MEMBERS = ("schema", "attempt_id", "mode", "session_id", "from_attempt",
           "from_worker", "carry", "transcript_digest", "reason")
RECORD_SCHEMA = "baton.provider-session/1"
EVENT_SCHEMA = "baton.provider-session-event/1"
LEDGER = "provider.session"
LEDGER_BYTES = 1 << 16
DECISION_KIND = "provider-resume.decided"
RECORD_KIND = "provider-session.settled"
ABANDON_KIND = "provider-resume.abandoned"
ABANDON_SCHEMA = "baton.provider-resume-abandoned/1"
HELD_KIND = "provider-resume.restore-held"
HELD_SCHEMA = "baton.provider-resume-restore-held/1"
# Round 10 (review r9 B2, owner decision A): the exits of a decided resume
# whose preparing manager is not proved ended, so the attempt stays held.
UNPROVED_KIND = "provider-resume.writer-unproved"
UNPROVED_SCHEMA = "baton.provider-resume-writer-unproved/1"
UNPROVED = "writer-unproved"
# Round 11 (review r10 item 9): the exits of a proved resume whose ending is
# stopped at its attribution judgement (not made, not committed, not verified).
UNJUDGED_KIND = "provider-resume.judgement-refused"
UNJUDGED_SCHEMA = "baton.provider-resume-judgement-refused/1"
UNJUDGED = "judgement-refused"
ABANDON_MEMBERS = ("schema", "attempt_id", "requested", "reason", "declaration", "session_record_digest")
# The reason every manager-made abandonment declares, and every label reads.
DISCARDED = "resume discarded: "
# A decided resume whose preparing manager is PROVED ended before the attempt started (`abandon_interrupted`).
# Job 0AE: never read from a worker's ledger -- an unanswered invocation start proves no restart (a worker can
# return without logging an invocation). Stopgap until Job 05T reconciles such an attempt itself.
INTERRUPTED = "interrupted by restart"
# Job 0AE: a decided resume whose worker completed its turn(s) and wrote no outcome line. It dispatched no resume
# (no probe), so it ran the fresh vector: a fresh attempt whose results are kept; context reuse just did not happen.
UNREPORTED = "the worker reported no resume outcome"
NO_OUTCOME = UNREPORTED + "; its image may predate this runtime"
KINDS = ("turn", "probe", "fresh", "repair", "catchup")
STATES = ("measured", "incomplete", "unavailable")
MAX_INVOCATIONS = 8
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,255}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
CLAUDE_TOKENS = ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                 "cache_read_input_tokens")
CODEX_TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens",
                "reasoning_output_tokens")
TOKENS = tuple(dict.fromkeys(CLAUDE_TOKENS + CODEX_TOKENS))


def _id(kind, attempt):
    return kind + ":" + digest(attempt)[7:]


def _read(control, kind, attempt):
    operation = _id(kind, attempt)
    row = control.operation_record(operation)
    if row is None:
        return None
    if row["kind"] != kind or row["state"] != "committed":
        raise ContractRefusal("integrity", "schema", "provider session record disagrees")
    return control.replay(operation, row["signature"], kind=kind)[1]


def _write(control, kind, attempt, value):
    return control.transact(_id(kind, attempt), kind, manager_signature(kind, value),
                            lambda connection: value)


def _count(value):
    return type(value) is int and 0 <= value < 10 ** 15


def _session(value):
    return value if type(value) is str and _SESSION.fullmatch(value) else None


def _reason(value):
    return value[:200] if type(value) is str and value else None


def _ledger(selected, attempt):
    """The worker's invocation ledger: `(invocations, outcome, complete)`.

    Only a captured (writer-finished) stream counts; every line is checked
    against the closed event shape and an unreadable one makes the ledger
    incomplete rather than guessed at."""
    try:
        raw = attempt_logs.complete_record(
            attempt_logs.AttemptLogs(root=selected["logs_root"], attempt_id=attempt),
            LEDGER, limit=LEDGER_BYTES)
    except (ContractRefusal, OSError, ValueError, TypeError):
        raw = None
    if raw is None:
        return [], None, False
    invocations, settled, complete, starts, probed = [], None, True, 0, False
    for line in raw.split(b"\n"):
        if not line.strip():
            continue
        try:
            event = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            complete = False
            continue
        if (type(event) is not dict or event.get("schema") != EVENT_SCHEMA
                or event.get("attempt_id") != attempt):
            complete = False
            continue
        if event.get("event") == "outcome" and settled is None:
            settled = {"outcome": event.get("outcome") if event.get("outcome") in ("resumed", "fresh", "discarded") else None,
                       "requested": _session(event.get("requested")),
                       "reason": _reason(event.get("reason"))}
        elif event.get("event") == "invocation" and event.get("kind") in KINDS \
                and len(invocations) < MAX_INVOCATIONS:
            usage = event.get("usage") if type(event.get("usage")) is dict else {}
            invocations.append({
                "kind": event["kind"],
                "completed": event.get("completed") is True,
                "ok": event.get("ok") is True,
                "status": event.get("status") if type(event.get("status")) is int else None,
                "session_id": _session(event.get("session_id")),
                "elapsed_ms": event.get("elapsed_ms") if _count(event.get("elapsed_ms")) else None,
                "usage": {name: usage[name] for name in TOKENS if _count(usage.get(name))},
                "usage_state": event.get("usage_state") if event.get("usage_state") in STATES else "unavailable",
                "cost_microusd": event.get("cost_microusd") if _count(event.get("cost_microusd")) else None,
                "cost_state": event.get("cost_state") if event.get("cost_state") in STATES else "unavailable",
                "turns": event.get("turns") if _count(event.get("turns")) else None,
                # Where this invocation's bytes sit in the retained
                # `provider.stdout` (review r2 F9): attribution is bound here.
                "stdout_start": event.get("stdout_start") if _count(event.get("stdout_start")) else None,
                "stdout_end": event.get("stdout_end") if _count(event.get("stdout_end")) else None})
        elif event.get("event") == "start" and event.get("kind") in KINDS:
            # Review r3 F8: every invocation's start is persisted before it is
            # dispatched; a start no invocation line answers is an invocation
            # whose usage was never measured.
            starts += 1
            probed = probed or event["kind"] == "probe"
        else:
            complete = False
    if starts > len(invocations):
        complete = False
    if settled is None:
        settled = _unreported(invocations, complete, probed)
    return invocations, settled, complete


def _unreported(invocations, complete, probed):
    """Job 0AE: what a ledger WITHOUT an outcome line proves, as a settled member, or None when it proves nothing.

    One rule for every stage. A worker that answered every invocation it started, started no resume (no probe,
    by its start lines or its invocation lines) and completed a turn ran the fresh vector: `fresh` with
    NO_OUTCOME (an image older than this runtime writes no outcome line for a stage it does not resume).
    Anything else proves neither a resume nor a restart (`_composed` discards it as UNREPORTED). `reported`
    False marks it as the host's reading, not the worker's report."""
    if complete and not probed and not any(one["kind"] == "probe" for one in invocations) \
            and any(one["kind"] in ("turn", "fresh") and one["completed"] for one in invocations):
        return {"outcome": "fresh", "requested": None, "reason": NO_OUTCOME, "reported": False}
    return None


def _state(states):
    """Measured only when EVERY invocation was measured; unavailable only when
    none was; any mix (a priced fresh turn after an unpriced resume) is
    incomplete, and the known subtotal is kept beside it (review r2 F8)."""
    states = list(states)
    if not states or all(one == "unavailable" for one in states):
        return "unavailable"
    return "measured" if all(one == "measured" for one in states) else "incomplete"


def _composed(selected, attempt, decision, invocations, settled, complete):
    delivery = selected["delivery"]
    phase = selected["phase"]
    requested = decision["session_id"] if decision is not None and decision["mode"] == "resume" else None
    if decision is None:
        outcome, reason = "fresh", "no resume decision (started before Job 05K or under a provider context)"
    elif decision["mode"] == "fresh":
        outcome, reason = "fresh", decision["reason"]
    else:
        # The attempt ran ONE turn, in place on its line. It is `resumed`
        # only on a completed successful turn in the requested session;
        # `fresh` only when the worker proves it dispatched no resume at all
        # (its HOME did not hold the decided transcript) and ran the fresh
        # vector instead; anything else -- a failed resume, or a ledger that
        # cannot say -- is `discarded`.
        probes = [one for one in invocations if one["kind"] == "probe"]
        # Review r3 F7: a response repair or catch-up of the resumed turn is
        # part of it, and each must itself have succeeded in that session.
        proved = (len(probes) == 1 and probes[0]["completed"] and probes[0]["ok"]
                  and probes[0]["session_id"] == requested
                  and all(one["completed"] and one["ok"] and one["session_id"] == requested
                          for one in invocations if one["kind"] in ("repair", "catchup")))
        if settled is None:
            # No outcome line and nothing proved (no ledger, an unreadable
            # line, an unanswered start, a probe that left no outcome):
            # never called a restart (Job 0AE). It ends the way any unproved resume ends, and
            # whatever attempt comes next is decided fresh.
            outcome, reason = "discarded", UNREPORTED
        elif settled["outcome"] == "resumed" and proved and settled["requested"] == requested and complete:
            outcome, reason = "resumed", None
        elif settled["outcome"] == "fresh" and not probes and complete:
            outcome, reason = "fresh", settled["reason"] or "resume not attempted"
        elif settled["outcome"] == "resumed":
            outcome, reason = "discarded", "resume claimed without a completed turn returning the requested session"
        else:
            outcome, reason = "discarded", settled["reason"] or "resume not proved"
    usage = {}
    for one in invocations:
        for name, count in one["usage"].items():
            usage[name] = usage.get(name, 0) + count
    costs = [one["cost_microusd"] for one in invocations if one["cost_microusd"] is not None]
    elapsed = [one["elapsed_ms"] for one in invocations if one["elapsed_ms"] is not None]
    turns = [one["turns"] for one in invocations if one["turns"] is not None]
    # The conversation the published result ran in (review r2 F7): the
    # requested one when it resumed, else the last completed successful
    # invocation that produced it -- the fresh turn, or a response repair of it.
    if outcome == "resumed":
        session = requested
    elif outcome == "discarded":
        # A discarded resume leaves no conversation to hand on: the fresh
        # successor starts its own.
        session = None
    else:
        session = next((one["session_id"] for one in reversed(invocations)
                        if one["kind"] in ("turn", "fresh", "repair") and one["completed"] and one["ok"]
                        and one["session_id"] is not None), None)
    ledger_state = None if complete and (settled is not None or decision is None
                                         or decision["mode"] != "resume") else "incomplete"
    return {"schema": RECORD_SCHEMA, "attempt_id": attempt,
            "job_id": delivery["home_identity"]["job_id"], "phase": phase,
            "provider": delivery["contract"]["selection"]["provider"],
            "worker_id": delivery["home_identity"]["worker_id"],
            "requested": requested,
            "carried_from": decision["from_worker"] if decision is not None and decision["mode"] == "resume" and decision["carry"] else None,
            "outcome": outcome, "reason": _reason(reason),
            "session_id": session,
            "invocations": invocations,
            "usage": usage,
            "usage_state": ledger_state or _state(one["usage_state"] for one in invocations),
            "cost_microusd": sum(costs) if costs else None,
            "cost_state": ledger_state or _state(one["cost_state"] for one in invocations),
            "elapsed_ms": sum(elapsed) if elapsed else None,
            "elapsed_state": ledger_state or _state("measured" if one["elapsed_ms"] is not None else "unavailable"
                                                    for one in invocations),
            "turns": sum(turns) if turns else None}


def settle(control, attempt):
    """The attempt's settled session record, written once.

    Written when the attempt has settled -- its worker answered (a frozen
    result exists) or its runtime ended -- including attempts that froze no
    result. None for an attempt with no provider selection or one still
    running. Called by attribution assessment, every settlement ending and
    the next attempt's decision; an exact replay answers the same record."""
    held = _read(control, RECORD_KIND, attempt)
    if held is not None:
        return held
    selected = model_attribution.selection_of(control, attempt)
    if selected is None:
        return None
    from .attempts import attempt_runtime_of, ENDED_RUNTIMES
    from . import frozen_output_of
    runtime = attempt_runtime_of(control, attempt)
    if (runtime is None or runtime["execution_runtime"] not in ENDED_RUNTIMES) \
            and frozen_output_of(control, attempt) is None:
        return None
    value = _composed(selected, attempt, decision_of(control, attempt), *_ledger(selected, attempt))
    return _write(control, RECORD_KIND, attempt, value)


def settled_of(control, attempt):
    return _read(control, RECORD_KIND, attempt)


def _fresh(document, reason, **members):
    document.update(members, reason=reason)
    return document


# Owner ruling 2026-12-24: the reason of a fresh decision whose resume was possible (same vendor, same worker,
# the previous attempt settled with a session) but whose proof failed. Status shows it as a WARNING (`label_of`'s
# `warning`, its headline), never as a routine fresh start.
TRANSCRIPT_UNPROVED = "transcript unproved"
NOT_RESUMED = "context not resumed"
# Owner ruling 2026-12-24: a session belongs to one worker in one stage, and is never copied to another worker.
WORKER_CHANGED = "worker changed"
# Neither a line restore nor an attachment ending undoes this attempt's failed resume.
UNDOABLE = "a failed resume of this attempt could not be undone"


def _unproved_reason(check, detail):
    return TRANSCRIPT_UNPROVED + ": " + check + " (" + detail + ")"


def decide(control, *, delivery, phase, names, home_root=None, excluded=(), frozen=None, reserve=None):
    """The resume decision for one attempt of any stage (owner ruling 2026-12-24: every stage is sticky).

    `names` are the SAME STAGE's earlier attempt ids, oldest first -- never
    another stage's, so one worker serving two stages keeps two sessions; only
    the IMMEDIATELY preceding one is a source (an older conversation across a
    vendor change, or behind an attempt with no session, is never reached
    for). Resume requires that attempt to have run on THIS worker (a session
    is never copied to another: a changed worker is fresh, WORKER_CHANGED), its
    settled record to name a session of this vendor, its runtime to have
    provably ceased while it still holds its per-Job HOME, and exactly one
    validated transcript there, whose digest the document carries for the
    worker to confirm before resuming. Anything short of that proof is fresh
    with the reason. Journalled before delivery; a replay answers the same
    decision. `phase` is the attempt's launch lane, recorded only.

    `frozen` is the caller's reason this attempt may not resume at all (its
    Run's allowances predate the resume allowance; its line could not be put
    back, `unrestorable`). `reserve` (review r4 F1) reserves the Run's
    allowance for the one fresh successor a failed resume is owed: it is
    called last, only for a decision that would otherwise resume, and a
    reservation that cannot be made is a fresh attempt."""
    attempt = delivery["attempt_id"]
    held = _read(control, DECISION_KIND, attempt)
    if held is not None:
        return held
    worker = delivery["home_identity"]["worker_id"]
    provider = delivery["contract"]["selection"]["provider"]
    document = dict.fromkeys(MEMBERS)
    document.update(schema=SCHEMA, attempt_id=attempt, mode="fresh", carry=False)
    earlier = [one for one in names if one != attempt]
    previous = earlier[-1] if earlier else None
    if previous is None:
        return _write(control, DECISION_KIND, attempt, _fresh(document, "first attempt"))
    document["from_attempt"] = previous
    if frozen is not None:
        # Review r3 F1: this Run's allowances cannot pay for a discarded
        # resume AND its fresh successor, so it is never offered one. Design
        # K: nor is an attempt whose line could not be put back.
        return _write(control, DECISION_KIND, attempt, _fresh(document, frozen))
    selected = model_attribution.selection_of(control, previous)
    if selected is None:
        # Round 9: an attempt ended before it started (its resume was
        # interrupted by a manager restart) has no selection; its own
        # abandonment says why the successor is fresh.
        abandoned = abandoned_of(control, previous)
        return _write(control, DECISION_KIND, attempt, _fresh(
            document, abandoned["declaration"] if abandoned is not None else "previous attempt had no provider selection"))
    source = selected["delivery"]["home_identity"]
    document["from_worker"] = source["worker_id"]
    settled = settle(control, previous)
    source_provider = selected["delivery"]["contract"]["selection"]["provider"]
    if source["worker_id"] != worker:
        # Before any HOME is opened: the source HOME is another worker's.
        reason = WORKER_CHANGED + " (" + source["worker_id"] + " to " + worker + ")"
    elif source_provider != provider:
        reason = "different vendor (" + source_provider + " to " + provider + ")"
    elif settled is None:
        reason = "previous attempt has not settled"
    elif abandoned_of(control, previous) is not None:
        # What that conversation did was reset with the line; continuing it
        # would continue work the line lacks. Never a second try.
        reason = abandoned_of(control, previous)["declaration"]
    elif settled["outcome"] == "discarded":
        # Never a second try: the successor of a discarded resume is fresh.
        reason = DISCARDED + (settled["reason"] or "the resumed turn failed")
    elif settled["session_id"] is None:
        reason = "previous attempt settled no provider session"
    else:
        reason = None
    if reason is not None:
        return _write(control, DECISION_KIND, attempt, _fresh(document, reason))
    from . import provider_home
    from .attempts import provider_home_cessation_of
    root = selected.get("home_root") or home_root
    # Owner ruling 2026-12-24: a resume was possible here, so a failed proof is
    # a WARNING, and its reason names the ONE check that failed.
    try:
        if root is None or root != home_root:
            raise provider_home.TranscriptUnproved("source HOME", "the source HOME is not under this manager's HOME root")
        found = provider_home._transcript_digest(
            root, source, provider=provider, session_id=settled["session_id"], holder=previous,
            previous_runtime=lambda holder: provider_home_cessation_of(control, holder), excluded=excluded)
    except provider_home.TranscriptUnproved as failed:
        return _write(control, DECISION_KIND, attempt, _fresh(document, _unproved_reason(failed.check, str(failed))))
    except (ValueError, OSError) as failed:
        return _write(control, DECISION_KIND, attempt, _fresh(document, _unproved_reason("source HOME", str(failed) or type(failed).__name__)))
    if reserve is not None and not reserve():
        return _write(control, DECISION_KIND, attempt, _fresh(document, "allowance frozen before 05K"))
    document.update(mode="resume", session_id=settled["session_id"], transcript_digest=found)
    return _write(control, DECISION_KIND, attempt, document)


def decision_of(control, attempt):
    return _read(control, DECISION_KIND, attempt)


def requested_of(control, attempt):
    """The session this attempt was decided to resume, or None."""
    decision = decision_of(control, attempt)
    return decision["session_id"] if decision is not None and decision["mode"] == "resume" else None


def unrestorable(control, attempt, generation):
    """Design K: why this attempt's line could NOT be put back if its resume
    failed, or None when it can.

    A failed resume is undone by `review_cycles.restore_abandoned_correction`,
    which returns a CORRECTION's line to the frozen checkpoint the correction
    was based on. So only an attempt whose line writer is based on a frozen
    checkpoint that a changes-requested verdict sent back is offered a
    resume. A first writer (nothing reviewed to return to) runs fresh.

    A REVIEW writes no line (owner ruling 2026-12-24: it resumes like any
    stage): an attempt attached as the reviewer of a frozen checkpoint, read
    only, with no line writer, has nothing to put back, so a failed resume
    is undone by abandoning the attempt alone (`episodes.discard_resumed`).
    Asked once, before the decision is journalled; reads only."""
    from . import review_cycles
    try:
        writer = review_cycles.writer_for_attempt(control, attempt_id=attempt, generation=generation)
        if writer is None and reads_only(control, attempt, generation):
            return None
        if writer is None:
            return UNDOABLE
        if writer["state"] != "active" or writer["based_checkpoint_id"] is None:
            return "no reviewed checkpoint to restore the line to"
        verdict = review_cycles.current_verdict(control, writer["based_checkpoint_id"])
    except ContractRefusal:
        return "the line's reviewed checkpoint could not be proved"
    if verdict is None or verdict["disposition"] != "changes-requested" or verdict["line_id"] != writer["line_id"]:
        return "no reviewed checkpoint to restore the line to"
    return None


def reads_only(control, attempt, generation):
    """Whether this attempt writes no line: it is attached as the reviewer of a frozen checkpoint (read-only mount)
    and no line writer was granted to it. Reads only; a record that cannot be read answers False."""
    from . import review_cycles
    try:
        return review_cycles.review_for_attempt(control, attempt_id=attempt, generation=generation) is not None \
            and review_cycles.writer_for_attempt(control, attempt_id=attempt, generation=generation) is None
    except ContractRefusal:
        return False


def resume_verdict(control, attempt):
    """What an ending owes an attempt that was decided to resume (review r3
    F7): `None` (it was decided fresh, or has no decision), `("keep",)` or
    `("discard", reason)`.

    The line is kept as the attempt left it only for a turn the settled
    record proves: a complete, successful, non-error result in the requested
    session (a successful response repair included), or the fresh vector the
    worker ran because it dispatched no resume. A resume that was dispatched
    and is not so proved is discarded -- whatever its worker answered -- and
    one fresh successor attempt is owed. A recorded abandonment (`abandon`)
    answers before anything else: the decision is made once."""
    held = abandoned_of(control, attempt)
    if held is not None:
        return ("discard", held["reason"])
    if requested_of(control, attempt) is None:
        return None
    settled = settle(control, attempt)
    if settled is None:
        return None
    if settled["outcome"] in ("resumed", "fresh"):
        return ("keep",)
    return ("discard", settled["reason"] or "the resumed turn failed")


def abandon(control, attempt):
    """THE MANAGER-MADE ABANDONMENT RECORD (design K), or None.

    Journals, once, this manager's decision that `attempt`'s resume failed
    and that the attempt ends as an abandoned correction. Called by the
    implementation ending after the runtime is positively quiescent and
    BEFORE the worker's disposition is observed, its output frozen or
    anything of its workspace read: the evidence is the worker's
    `provider.session` ledger in the log room and the settled record written
    from it, whose digest the record carries.

    WHAT IT IS FOR. `review_cycles.restore_abandoned_correction` gives a
    line back only behind a declared abandonment this manager committed
    (`intake.abandonment_cleanup_of`) and its gate discharge. Until design K
    only an operator could make that declaration. The `declaration` member
    here IS the reason the composition then declares through that same owner
    (`intake.abandon_attempt`): the attempt is eligible because nothing of
    its answer was recorded, its generation is fenced, its exact runtime is
    removed and proved absent, its roots are retained unread, and its gate is
    discharged -- so the restore's proof is satisfied by the records it
    already requires, unchanged, and by no parallel evidence.

    None when the attempt owes nothing: it was decided fresh, or its resumed
    turn is proved. A replay answers the first record."""
    held = abandoned_of(control, attempt)
    if held is not None:
        return held
    verdict = resume_verdict(control, attempt)
    if verdict is None or verdict[0] != "discard":
        return None
    reason = _reason(verdict[1]) or "the resumed turn failed"
    return _write(control, ABANDON_KIND, attempt, {
        "schema": ABANDON_SCHEMA, "attempt_id": attempt, "requested": requested_of(control, attempt),
        "reason": reason, "declaration": DISCARDED + reason,
        "session_record_digest": digest(settled_of(control, attempt))})


PREPARER_KIND = "provider-resume.preparing"
PREPARER_SCHEMA = "baton.provider-resume-preparing/1"
PROCESS_MEMBERS = ("pid", "started", "pid_namespace", "boot")


def _preparer_id(attempt, ordinal):
    return PREPARER_KIND + ":" + digest({"attempt_id": attempt, "ordinal": ordinal})[7:]


def _process(value):
    return (type(value) is dict and set(value) == set(PROCESS_MEMBERS)
            and all(type(value[name]) is int and value[name] > 0 for name in ("pid", "started"))
            and all(type(value[name]) is str and value[name] for name in ("pid_namespace", "boot")))


def record_preparer(control, attempt, ordinal, process):
    """Round 9 (review r8 item 4): WHICH MANAGER PROCESS is writing this
    attempt's host preparation window `ordinal`, journalled once, before the
    resume decision it is about to make. `process` is that process as its
    kernel identifies it (`PROCESS_MEMBERS`: the process number, its start
    instant, and the PID namespace and boot those two are meaningful in).

    WHY IT EXISTS. A manager that dies after deciding a resume leaves a
    standing preparation window nobody can continue. An interrupted resume
    is ended and the next attempt runs fresh (owner ruling 2026-12-16), and
    that ending is admitted only behind proof that THIS writer has ended --
    which needs the writer named while it is alive. A replay answers the
    first record: a window has one writer."""
    if not _process(process) or type(ordinal) is not int or ordinal < 1:
        raise ContractRefusal("integrity", "schema", "a preparing manager process is its kernel identity")
    held = preparer_of(control, attempt, ordinal)
    if held is not None:
        return held
    value = {"schema": PREPARER_SCHEMA, "attempt_id": attempt, "ordinal": ordinal, "process": dict(process)}
    return control.transact(_preparer_id(attempt, ordinal), PREPARER_KIND, manager_signature(PREPARER_KIND, value),
                            lambda connection: value)["process"]


def preparer_of(control, attempt, ordinal):
    """The manager process recorded as writing this preparation window, or None."""
    operation = _preparer_id(attempt, ordinal)
    row = control.operation_record(operation)
    if row is None:
        return None
    if row["kind"] != PREPARER_KIND or row["state"] != "committed":
        raise ContractRefusal("integrity", "schema", "provider resume preparer record disagrees")
    held = control.replay(operation, row["signature"], kind=PREPARER_KIND)[1]
    if type(held) is not dict or set(held) != {"schema", "attempt_id", "ordinal", "process"} \
            or held["schema"] != PREPARER_SCHEMA or held["attempt_id"] != attempt or held["ordinal"] != ordinal \
            or not _process(held["process"]):
        raise ContractRefusal("integrity", "schema", "provider resume preparer record disagrees")
    return held["process"]


def abandon_interrupted(control, attempt):
    """Round 9 (review r8 item 4; owner ruling 2026-12-16, split): the
    abandonment record of an attempt that was DECIDED to resume and whose
    manager died before it started, or None for an attempt decided no
    resume. Until Job 05T reconciles such an attempt itself it is ended and
    the next attempt runs fresh; the reason is `INTERRUPTED`, the same words
    a resume interrupted inside its turn settles with.

    THE CALLER HOLDS THE PROOF and this only journals the decision: the
    attempt never started, and the manager process that was preparing it is
    proved ended (`StageComposition.resume_interrupted`). A replay answers
    the first record, whatever its reason."""
    held = abandoned_of(control, attempt)
    if held is not None:
        return held
    requested = requested_of(control, attempt)
    if requested is None:
        return None
    return _write(control, ABANDON_KIND, attempt, {
        "schema": ABANDON_SCHEMA, "attempt_id": attempt, "requested": requested,
        "reason": INTERRUPTED, "declaration": DISCARDED + INTERRUPTED,
        "session_record_digest": digest(settled_of(control, attempt))})


REJECTED = "the resumed turn's model attribution was not accepted by the host ("


def _envelope_outputs(control, attempt, generation, workspace=None):
    """The outputs the worker's completion envelope on this attempt's line
    (or, for a review, in its own output `workspace`) answers, each with the
    status the freeze would give it, or None when the
    envelope is present and not a readable document (the freeze refuses that
    for any attempt). An absent envelope answers no outputs. Reads only, from
    a descriptor that follows no link, as the freeze itself reads it."""
    from . import review_cycles, sealing
    try:
        line = workspace if workspace is not None else review_cycles.consumption_subject(
            control, attempt_id=attempt, generation=generation)["line_path"]
        raw = sealing._read_without_following(os.path.join(line, sealing.COMPLETION_MANIFEST))
        if raw is None:
            return []
        if len(raw) > sealing.MAX_COMPLETION_BYTES:
            return None
        outputs = json.loads(raw.decode("utf-8"))["outputs"]
        answered = []
        for one in outputs:
            path, metadata = one["path"], one["result_metadata"]
            if type(path) is not str or os.path.isabs(path) or ".." in path.split("/") or type(metadata) is not dict:
                return None
            answered.append({"status": "present" if _directory_beneath(line, path) else "missing-optional",
                             "result_metadata": metadata})
        return answered
    except (ContractRefusal, OSError, ValueError, RecursionError, KeyError, TypeError):
        return None


def _directory_beneath(root, path):
    """Whether `path` names a directory under `root` reached through no link: every component is opened
    `O_NOFOLLOW` beneath the one before (the worker writes this tree, so `os.path.isdir`, which follows
    a link, would answer about wherever the worker pointed it)."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in (one for one in path.split("/") if one not in ("", ".")):
            try:
                below = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except OSError:
                return False
            os.close(fd)
            fd = below
        return True
    finally:
        os.close(fd)


def abandon_rejected(control, attempt, generation, workspace=None):
    """Round 9 (review r8 item 9; owner ruling 2026-12-16): the abandonment
    record of a PROVED resume whose model attribution this host would not
    accept, or None.

    A resume is best effort and never the reason a Run is held. So before
    the worker's answer is recorded -- at the one point `abandon` decides,
    for the same reason: the abandoned ending admits only an attempt whose
    disposition is unrecorded and whose output is still open -- the host
    judges the turn's attribution ONCE (`model_attribution.prejudge`, round
    10: a committed, evidence-bound judgement the frozen assessment then
    uses instead of judging again), over the envelope the quiescent worker
    left on the line. A rejection is journalled as this manager's
    abandonment, and the attempt then ends as every failed resume does:
    abandoned, the line restored, one fresh successor.

    None for an attempt decided fresh and one that ran the fresh vector:
    their attribution is judged by the frozen assessment alone, and a hold
    there stays a hold. None too for a proved resume whose committed
    judgement accepts the turn; the frozen assessment then records that
    judgement and makes no other. RAISES when the judgement of a proved
    resume cannot be made, committed or verified (round 11): the caller
    must not observe the answer without it."""
    held = abandoned_of(control, attempt)
    if held is not None:
        return held
    requested = requested_of(control, attempt)
    if requested is None:
        return None
    settled = settle(control, attempt)
    if settled is None or settled["outcome"] != "resumed":
        return None
    # Round 11 (review r10 item 9): THE COMMITTED JUDGEMENT IS THE STEP. From
    # here this attempt is a proved resume, and its answer is observed only
    # behind a judgement that is durably journalled. Nothing below is
    # swallowed: a judgement that cannot be made, committed or verified
    # RAISES, so the ending stops before the disposition is observed, no
    # evidence is read a second time, and the next tick retries from here
    # (the committed record replays; an uncommitted one is made again).
    try:
        # The committed judgement decides; the envelope is read only to make it.
        if model_attribution.judgment_of(control, attempt) is None:
            outputs = _envelope_outputs(control, attempt, generation, workspace)
            if outputs is None:
                raise ContractRefusal(
                    "refused", "precondition",
                    f"the completion envelope of resumed attempt {attempt} is not a readable document, so its model "
                    f"attribution cannot be judged; nothing of its answer is observed without that judgement")
            if model_attribution.selection_of(control, attempt) is None:
                return None
            model_attribution.prejudge(control, attempt, outputs)
        # Round 12 (review r11 item 9): THE JUDGEMENT IS REQUIRED HERE. A
        # missing one is refused, never read as "rejects nothing".
        cause = model_attribution.rejection_of(control, attempt)
    except ContractRefusal as refused:
        # Named for the composition, which adds the owner's exits to it.
        refused.unjudged = True
        raise
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as failure:
        refused = ContractRefusal(
            "refused", "precondition",
            f"the model attribution of resumed attempt {attempt} could not be judged and committed before its answer "
            f"is observed ({type(failure).__name__}); nothing of the answer is observed and the step is asked again")
        refused.unjudged = True
        raise refused from failure
    if cause is None:
        return None
    reason = _reason(REJECTED + str(cause) + ")")
    return _write(control, ABANDON_KIND, attempt, {
        "schema": ABANDON_SCHEMA, "attempt_id": attempt, "requested": requested,
        "reason": reason, "declaration": DISCARDED + reason,
        "session_record_digest": digest(settled)})


def abandoned_of(control, attempt):
    """The manager-made abandonment record of this attempt, or None. A
    present record that is not this manager's whole document refuses."""
    held = _read(control, ABANDON_KIND, attempt)
    if held is None:
        return None
    if type(held) is not dict or set(held) != set(ABANDON_MEMBERS) or held["schema"] != ABANDON_SCHEMA \
            or held["attempt_id"] != attempt or _reason(held["reason"]) != held["reason"] \
            or held["declaration"] != DISCARDED + held["reason"]:
        raise ContractRefusal("integrity", "schema", "provider resume abandonment record disagrees")
    return held


def hold_restore(control, attempt, exits):
    """Journal, once, that this abandoned attempt's line could not be put
    back yet, with the owner's exits: `[{"label", "command", "text"}]`, the
    shape a credential hold publishes (05U), each command its own member and
    never inside a sentence. Only a status reader uses it (`labels_of`); the
    manager asks for the restore again on every tick either way."""
    held = _read(control, HELD_KIND, attempt)
    return held if held is not None else _write(control, HELD_KIND, attempt, {
        "schema": HELD_SCHEMA, "attempt_id": attempt, "exits": [dict(one) for one in exits]})


def hold_unproved(control, attempt, exits):
    """Round 10 (review r9 B2, owner decision A). Journal, once, the owner's
    exits of a decided resume that never started and whose preparing manager
    process is NOT PROVED ENDED (another PID namespace, no recorded writer, a
    writer the kernel still shows, or no instance guard): the attempt is
    neither started nor ended, and its window is not taken over. Same shape
    as `hold_restore`: `[{"label", "command", "text"}]`, each complete
    Run-pinned command its own member. Read by status only (`labels_of`)."""
    held = _read(control, UNPROVED_KIND, attempt)
    return held if held is not None else _write(control, UNPROVED_KIND, attempt, {
        "schema": UNPROVED_SCHEMA, "attempt_id": attempt, "exits": [dict(one) for one in exits]})


def hold_unjudged(control, attempt, exits):
    """Round 11 (review r10 item 9). Journal, once, the owner's exits of a
    proved resume whose ending stopped at its attribution judgement, in the
    shape every refusal's exits have (`{label, command: <argv> | None,
    text}`). Read by status only (`labels_of`), and only while that ending
    is still owed: the attempt is neither abandoned nor assessed."""
    held = _read(control, UNJUDGED_KIND, attempt)
    return held if held is not None else _write(control, UNJUDGED_KIND, attempt, {
        "schema": UNJUDGED_SCHEMA, "attempt_id": attempt, "exits": [dict(one) for one in exits]})


def document_bytes(document):
    return (json.dumps(document, sort_keys=True) + "\n").encode("utf-8")


def acquire_home(control, delivery, *, home_root, excluded=(), previous_runtime=None):
    """`provider_home.acquire` for this attempt's per-Job HOME. Nothing is
    carried into it: a session is resumed only in the HOME of the worker that
    made it (owner ruling 2026-12-24)."""
    from . import provider_home
    return provider_home._acquire(home_root, **delivery["home_identity"], attempt_id=delivery["attempt_id"],
                                  excluded=excluded, previous_runtime=previous_runtime)


def attribution_binding(control, attempt):
    """What the worker's durable ledger says this attempt's invocations were,
    for attribution to be bound to (review r3 F9): the outcome it settled and
    its resumed turn's own ending. One container per attempt, so the ledger
    and the retained stream hold this attempt's invocations only. None when
    the attempt was decided no resume."""
    if requested_of(control, attempt) is None:
        return None
    selected = model_attribution.selection_of(control, attempt)
    if selected is None:
        return None
    invocations, settled, complete = _ledger(selected, attempt)
    probes = [one for one in invocations if one["kind"] == "probe"]
    return {"outcome": settled["outcome"] if settled is not None else None,
            "reported": settled is None or settled.get("reported", True),
            "complete": complete,
            "probe": probes[-1] if probes else None}


def label_of(control, attempt):
    """`_label_of` plus its `warning` (owner ruling 2026-12-24), the headline of a fresh label whose
    resume was possible but did not happen: NOT_RESUMED when the manager's proof failed (its `reason` names the
    failed check) or a resume was decided and the worker's own check of the
    decided transcript ran it fresh (its `reason` says why)."""
    label = _label_of(control, attempt)
    if label is None or label["outcome"] != "fresh":
        return label
    reason = label.get("reason") if type(label.get("reason")) is str else ""
    if label.get("requested") is not None or reason.startswith(TRANSCRIPT_UNPROVED):
        label["warning"] = NOT_RESUMED
    return label


def _label_of(control, attempt):
    """The attempt's resume label, read from records only; None before 05K
    for an attempt with neither a decision nor a settled record.

    Settled: the settled record. Still running: the decision ("resume
    requested" or "fresh, reason"), never a guess from partial output."""
    settled = settled_of(control, attempt)
    if settled is not None:
        label = {key: settled[key] for key in (
            "attempt_id", "phase", "worker_id", "requested", "carried_from", "outcome", "reason",
            "session_id", "usage", "usage_state", "cost_microusd", "cost_state", "elapsed_ms",
            "elapsed_state", "turns")}
        if label["outcome"] == "resumed":
            # Round 9: a proved resume this manager then discarded (its
            # attribution was not accepted by the host) is labelled as that.
            abandoned = abandoned_of(control, attempt)
            if abandoned is not None:
                label.update(outcome="discarded", reason=abandoned["reason"], session_id=None)
        return label
    decision = decision_of(control, attempt)
    if decision is None:
        return None
    selected = model_attribution.selection_of(control, attempt)
    base = {"attempt_id": attempt, "phase": selected["phase"] if selected is not None else None,
            "worker_id": selected["delivery"]["home_identity"]["worker_id"] if selected is not None else None,
            "session_id": None, "usage": {}, "usage_state": "unavailable", "cost_microusd": None,
            "cost_state": "unavailable", "elapsed_ms": None, "elapsed_state": "unavailable", "turns": None}
    if decision["mode"] == "fresh":
        return dict(base, requested=None, carried_from=None, outcome="fresh", reason=decision["reason"])
    # Round 9: a decided resume this manager ended before it settled (it was
    # interrupted by a restart before it started) is labelled as that.
    abandoned = abandoned_of(control, attempt)
    return dict(base, requested=decision["session_id"],
                carried_from=decision["from_worker"] if decision["carry"] else None,
                outcome="requested" if abandoned is None else "discarded",
                reason=None if abandoned is None else abandoned["reason"])


def labels_of(control, stage):
    """Every episode's label of one stage, oldest first; reads only, and an
    unreadable record is left out rather than failing the status read."""
    labels = []
    for row in stage.get("episodes") or ():
        attempt = row.get("attempt_id") if type(row) is dict else None
        if type(attempt) is not str or not attempt:
            continue
        try:
            label = label_of(control, attempt)
            # A failed resume whose episode is still open while its restore
            # was refused: the owner's exits, until the restore ends it.
            held = _read(control, HELD_KIND, attempt) if label is not None and row.get("ended_state") is None else None
            if held is not None:
                label["exits"] = [dict(one) for one in held["exits"]]
            # Round 10 (B2): a decided resume still held because its preparing
            # manager is not proved ended names its exits too, and says which
            # hold it is.
            unproved = (_read(control, UNPROVED_KIND, attempt) if label is not None and held is None
                        and row.get("ended_state") is None and label["outcome"] == "requested" else None)
            if unproved is not None:
                label.update(hold=UNPROVED, exits=[dict(one) for one in unproved["exits"]])
            # Round 11: a proved resume whose ending is stopped at its
            # attribution judgement, while that ending is still owed.
            unjudged = (_read(control, UNJUDGED_KIND, attempt) if label is not None and held is None and unproved is None
                        and row.get("ended_state") is None and label["outcome"] == "resumed"
                        and model_attribution.assessment_of(control, attempt) is None else None)
            if unjudged is not None:
                label.update(hold=UNJUDGED, exits=[dict(one) for one in unjudged["exits"]])
        except (ContractRefusal, OSError, ValueError, KeyError, TypeError):
            label = None
        if label is not None:
            labels.append(label)
    return labels
