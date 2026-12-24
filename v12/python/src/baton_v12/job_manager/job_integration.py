"""Owner integration dispositions for ordinary Jobs.

The journal serializes integration and decline under one operation identity.
Native receipts bind opaque selection operands to a configured adapter's proof;
Git interpretation belongs entirely to that adapter. Historical exact-tree
signatures and receipts remain replayable without changing their bytes.
"""
import json

from ..contracts import ContractRefusal, digest
from ..contracts.errors import refuse as _refuse
# Compatibility export; object syntax and Git commands live in the adapter.
from ..integration.ordinary_proof import target_commit
from ..worker_manager import boundaries
from . import job_control, projection, review_verdicts, stage_roles
from .store import job_signature

KIND = "job.integration-recorded"
DECLINE_KIND = "job.integration-declined"
MAX_REASON_CHARACTERS = 1000
# The refusal when every phase finished without an accepted, importable verdict (07A reads it).
NO_ACCEPTED = "has no accepted verdict on its retained, importable candidate"


def operation_of(job_id):
    """The one integration-disposition operation identity of this Job.

    Shared by `record` and `decline` (W386746): one Job, one disposition."""
    boundaries.identity(job_id, "a Job identity")
    return KIND + ":" + digest({"job_id": job_id}).split(":", 1)[1]


def accepted_candidate(store, job_id, operations, control, *, mail=True):
    """This Job's phases and its retained, importable accepted candidate, or a refusal. 092 M3 (plan 3.3): NO FALSE
    READY -- a cross-team message the Run never handled holds the candidate (`mail_delivery.require_handled`, the
    rule status reads), with its exits; only declining the candidate (`mail=False`) is not held by it."""
    from . import owner_phase_start, run_replacement
    run_replacement.require_unfenced(store._connection, job_id)
    if owner_phase_start.pending(store, job_id):
        _refuse('owner Start is pending; wait for its new outcome')
    from . import start_withdrawal
    start_withdrawal.require_fresh_integration(store, job_id)
    snapshot = projection.materialized(store, job_ids=[job_id])
    job = next((row for row in snapshot["jobs"] if row["job_id"] == job_id), None)
    if job is None:
        manual = store._connection.execute("SELECT 1 FROM manual_jobs WHERE job_id=?", (job_id,)).fetchone()
        _refuse(f"Job {job_id} is MANUAL and closes through close-job"
                if manual else f"no ordinary Job {job_id} is recorded in this store")
    if job["terminal_policy"] != "report-and-hold":
        _refuse(f"Job {job_id} is not a report-and-hold Job")
    held = projection.stage_states(store, operations, snapshot=snapshot)
    rows = snapshot["stages_by_job"][job_id]
    # 084C2: THE DECIDING REVIEW IS THE JOB'S DELIVERY REVIEW (`stage_roles.delivery_review`), whatever its key and
    # however many review pairs precede it (design-code/2's design review decides nothing here). A Job with no
    # template producer (a REC-8/REC-9 recovery Run) has no delivery review and is decided by its one review.
    frozen = stage_roles.job_stages(store, job_id)
    reviews = [one for one in frozen if stage_roles.is_review(one)]
    deciding = stage_roles.delivery_review(frozen) or (reviews[0] if len(reviews) == 1 else None)
    phases, review = [], []
    for row in rows:
        entry = held[row["stage_id"]]
        live = entry.get("episode") or {}
        assignment = ((entry.get("observed") or {}).get("runtime") or {}).get("assignment") or {}
        phases.append({"stage_id": row["stage_id"], "state": entry["state"], "attempt_id": live.get("attempt_id")})
        if deciding is not None and row["kind"] == deciding["key"]:
            review.append((live.get("attempt_id"), assignment.get("generation")))
    unfinished = [phase["stage_id"] + " (" + str(phase["state"]) + ")" for phase in phases if phase["state"] != "completed"]
    if not phases or unfinished:
        _refuse(f"Job {job_id} has phases that have not finished: {', '.join(unfinished) or 'none planned'}")
    if len(review) != 1:
        _refuse(f"Job {job_id} has no delivery review phase (nor, with no producer, one review); that review's "
                f"accepted verdict decides its candidate")
    verdict = review_verdicts.matching(control, attempt_id=review[0][0], generation=review[0][1])
    if verdict is not None and verdict["disposition"] == "accepted":
        # 00G: the import path revalidates retained evidence byte for byte and
        # refuses with the custody fix; status only reported a metadata fault.
        from baton_v12.worker_manager import review_response
        review_response.retained_for_checkpoint(control, verdict["checkpoint_id"])
    if verdict is None or verdict["disposition"] != "accepted" or verdict["importable"] is not True:
        _refuse(f"Job {job_id} {NO_ACCEPTED}")
    if mail:
        from . import mail_delivery
        mail_delivery.require_handled(store, control, job_id)
    return phases, verdict


def record(store, job_id, *, candidate, target, actor, operations, control, adapter=None):
    """Record the EXISTING target commit for this Job's accepted candidate; the receipt.

    `candidate` is the accepted opaque head reference; `target` selects the
    adapter's target identity/revision; `actor` is the verified owner binding.
    `adapter` is a trusted composition capability, never deserialized input;
    `operations` and `control` are the read-only surfaces the phases and the
    verdict are read through.
    """
    operation = operation_of(job_id)
    boundaries.text(candidate, "the accepted candidate reference")
    if type(target) is not dict:
        _refuse("the target is a selected identity and revision")
    # Old exact-tree signatures remain replayable; native signatures bind every
    # selected opaque operand and the configured adapter identity.
    legacy = set(target) == {"commit", "tree"}
    if not legacy and adapter is None:
        _refuse("recording an integration requires a configured trusted adapter")
    if not legacy:
        boundaries.text(target.get("revision"), "the selected opaque target revision")
        boundaries.text(adapter.name, "the configured proof adapter identity")
    operands = {"job_id": job_id, "candidate": candidate, "commit": target["commit"]} if legacy else {
        "job_id": job_id, "candidate": candidate, "target": target, "adapter": adapter.name}
    signature = job_signature(KIND, operands)
    existing = store.operation_record(operation)
    if existing is not None and existing["signature"] != signature:
        _refuse(disposition_of(store, job_id) + "; a different decision is refused")
    found, value = _replayed(store, job_id, operation, signature, KIND)
    if found:
        return value
    from .cancellation import require_cleaned
    require_cleaned(store, job_id, control)  # I141: the one guard
    if type(actor) is not dict or not actor.get("participant") or not actor.get("principal"):
        _refuse("recording an integration requires the verified owner binding")
    phase_identity = _phase_identity(store, job_id)
    phases, verdict = accepted_candidate(store, job_id, operations, control)
    if candidate != verdict["head_object"]:
        _refuse(f"candidate {candidate} is not Job {job_id}'s accepted candidate {verdict['head_object']}")
    if adapter is None:
        _refuse("recording an integration requires a configured trusted adapter")
    proof = adapter.prove(dict(verdict), dict(target))
    if type(proof) is not dict or proof.get("adapter") != adapter.name or proof.get("verdict_id") != verdict["verdict_id"] or proof.get("candidate") != candidate or proof.get("target") != target or not proof.get("evidence"):
        _refuse("the trusted adapter proof does not bind the exact verdict, candidate and selected target")
    # Freeze the adapter answer into JSON values before entering the journal.
    proof = json.loads(json.dumps(proof))

    def perform(connection):
        from .successful_done import owner_receipt
        if owner_receipt(connection, job_id):
            _refuse("Job is already owner-marked DONE")
        _recheck_current(store, job_id, phase_identity)
        from . import start_withdrawal
        start_withdrawal.require_fresh_integration(store, job_id)
        now = store._now()
        if job_control.advance_watermark(connection, now) > now:
            _refuse("the clock is earlier than the persisted Job Store watermark")
        return {"job_id": job_id, "action": "record-integration", "operation_id": operation, "recorded_at": now,
                "recorded_by": {"participant": actor["participant"], "principal": actor["principal"]},
                "candidate": {name: verdict[name] for name in ("checkpoint_id", "line_id", "verdict_id", "base_object", "head_object", "tree_object")},
                "target": dict(target), "proof": proof,
                "phases": phases}

    return _transacted(store, job_id, operation, KIND, signature, perform)


def _phase_identity(store, job_id):
    from . import episodes, submission
    return [(row['stage_id'], episodes.live_of(store, row['stage_id'])) for row in submission.stages_of(store, job_id)]


def _recheck_current(store, job_id, phase_identity):
    """Local compare-and-commit against Start, without cross-store I/O.

    Start's reservation and final owner disposition serialize in this Job
    journal. Its pending intent closes this gate before custody can change;
    its admission changes the attempt IDs. Either change invalidates the
    observation made before this transaction.
    """
    from . import owner_phase_start, run_replacement
    run_replacement.require_unfenced(store._connection, job_id)
    if owner_phase_start.pending(store, job_id):
        _refuse('owner Start is pending; wait for its new outcome')
    if _phase_identity(store, job_id) != phase_identity:
        _refuse('the current phase changed before the owner decision')


def _reason(reason):
    """The owner's own words, kept exactly: non-empty, bounded, no surrounding whitespace."""
    boundaries.text(reason, "the owner's reason")
    if reason != reason.strip() or len(reason) > MAX_REASON_CHARACTERS:
        _refuse(f"the owner's reason is 1 to {MAX_REASON_CHARACTERS} characters with no leading or trailing whitespace")
    return reason


def decline(store, job_id, *, candidate, reason, actor, operations, control):
    """W386746: record that this Job's accepted candidate will NOT be integrated; the receipt.

    FINAL for the Job. The same preconditions as `record` minus a target
    commit: an ordinary report-and-hold Job, every phase completed, the accepted
    verdict bound to this Job's review attempt on its retained, importable
    candidate, and `candidate` naming that verdict's head commit. Nothing about
    the Job's stages, attempts, line, custody or verdict changes.
    """
    operation = operation_of(job_id)
    boundaries.text(candidate, "the accepted candidate reference")
    reason = _reason(reason)
    signature = job_signature(DECLINE_KIND, {"job_id": job_id, "candidate": candidate, "reason": reason})
    existing = store.operation_record(operation)
    if existing is not None and existing["signature"] != signature:
        _refuse(disposition_of(store, job_id) + "; a different decision is refused")
    found, value = _replayed(store, job_id, operation, signature, DECLINE_KIND)
    if found:
        return value
    from .cancellation import require_cleaned
    require_cleaned(store, job_id, control)  # I141: the one guard
    if type(actor) is not dict or not actor.get("participant") or not actor.get("principal"):
        _refuse("declining an integration requires the verified owner binding")
    phase_identity = _phase_identity(store, job_id)
    phases, verdict = accepted_candidate(store, job_id, operations, control, mail=False)
    if candidate != verdict["head_object"]:
        _refuse(f"candidate {candidate} is not Job {job_id}'s accepted candidate {verdict['head_object']}")

    def perform(connection):
        from .successful_done import owner_receipt
        if owner_receipt(connection, job_id):
            _refuse("Job is already owner-marked DONE")
        _recheck_current(store, job_id, phase_identity)
        from . import start_withdrawal
        start_withdrawal.require_fresh_integration(store, job_id)
        now = store._now()
        if job_control.advance_watermark(connection, now) > now:
            _refuse("the clock is earlier than the persisted Job Store watermark")
        held = {name: verdict[name] for name in ("checkpoint_id", "line_id", "verdict_id", "base_object", "head_object", "tree_object")}
        held["review_attempt_id"] = verdict.get("attempt_id")
        return {"job_id": job_id, "action": "decline-integration", "operation_id": operation, "recorded_at": now,
                "recorded_by": {"participant": actor["participant"], "principal": actor["principal"]},
                "candidate": held, "reason": reason, "phases": phases}

    return _transacted(store, job_id, operation, DECLINE_KIND, signature, perform)


def _replayed(store, job_id, operation, signature, kind):
    try:
        return store.replay(operation, signature, kind=kind)
    except ContractRefusal as refusal:
        if refusal.code != "operation-collision":
            raise
        _refuse(disposition_of(store, job_id) + "; a different decision is refused")


def _transacted(store, job_id, operation, kind, signature, perform):
    """The journalled act; a RACE lost inside the lock reports the disposition that won."""
    try:
        return store.transact(operation, kind, signature, perform)
    except ContractRefusal as refusal:
        if refusal.code != "operation-collision":
            raise
        _refuse(disposition_of(store, job_id) + "; a different decision is refused")


def _committed(store, job_id, kind):
    record_ = store.operation_record(operation_of(job_id))
    if record_ is None or record_["kind"] != kind or record_["state"] != "committed":
        return None
    result = record_["result"]
    if isinstance(result, str):
        result = json.loads(result)
    return result if type(result) is dict and result.get("job_id") == job_id else None


def declined_of(store, job_id):
    """The committed decline receipt of this Job, or None."""
    return _committed(store, job_id, DECLINE_KIND)


def disposition_of(store, job_id):
    """One sentence naming the owner disposition this Job already has."""
    integrated = receipt_of(store, job_id)
    if integrated is not None:
        return (f"Job {job_id} already has an integration receipt (candidate "
                f"{(integrated.get('candidate') or {}).get('head_object')}, commit "
                f"{(integrated.get('target') or {}).get('revision', (integrated.get('target') or {}).get('commit'))})")
    declined = declined_of(store, job_id)
    if declined is not None:
        return (f"Job {job_id}'s integration was already declined by "
                f"{(declined.get('recorded_by') or {}).get('participant')} at {declined.get('recorded_at')} "
                f"(candidate {(declined.get('candidate') or {}).get('head_object')}; reason: {json.dumps(declined.get('reason'))})")
    return f"Job {job_id} already has another owner integration disposition"


def receipt_of(store, job_id):
    """The committed integration receipt of this Job, or None."""
    return _committed(store, job_id, KIND)
