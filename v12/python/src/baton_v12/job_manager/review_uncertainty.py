"""Durable owner items for ordinary-review uncertainty, never verdicts.

Uses the Job store's owner-item journal mechanism. Evidence is re-read through
control owners outside the transaction; no worker text enters the owner item.

09V: THE ITEM IS ANSWERED BY THE OWNER'S ACT, read from that act's own committed record and never written
twice: any owner Start of the item's Run admitted after the item was delivered (`owner_phase_start.selections`,
journal order), or the Run's cancellation fence. `items_of` reports each item with its `state` (`held-for-owner` or
`answered`), `answered_by` (the act's operation id) and, while held, the owner's structured exits (`exits`); the
Run's status document carries its held item (`held_of`). The review's attempt settles like a verdict ending's; its
stage has no verdict and projects held (`projection`), so nothing depends on it.
"""
import json
from ..contracts import ContractRefusal
from ..records import read_rows
from ..worker_manager import attempts, boundaries, frozen_output_of, model_attribution
from . import episodes, review_driver, stage_roles, submission
from .store import job_signature

__all__ = ["KIND", "HELD", "ANSWERED", "deliver", "items_of", "held_of", "answer_of", "exits", "stage_exits"]
KIND = "review.uncertainty-owner-item"
HELD = "held-for-owner"
ANSWERED = "answered"

def deliver(store, control, *, stage, attachment_id, destination, recovery_digest=None):
    boundaries.identity(destination, "the configured review decision recipient")
    claim = review_driver.review_verdict_from_result(control, attachment_id=attachment_id,
        recovery_digest=recovery_digest, _allow_uncertain=True)
    if claim.get("outcome") != "uncertain":
        raise ContractRefusal("refused", "precondition", "only explicit uncertainty delivers this owner item")
    actual = next((row for row in submission.stages_of(store, stage["job_id"])
                   if row["stage_id"] == stage["stage_id"]), None)
    # 084C2: whether the stage is a review comes from the Job's frozen record (`stage_roles`), never its key.
    record = None if actual is None else stage_roles.stage_of(stage_roles.job_stages(store, stage["job_id"]),
                                                              actual["kind"])
    episode = episodes.episode_of(store, stage["stage_id"], stage["episode"])
    fixed = attempts.assignment_of(control, claim["attempt_id"])
    if (record is None or not stage_roles.is_review(record) or episode is None
            or episode["attempt_id"] != claim["attempt_id"]
            or actual["work_id"] != fixed["work_id"]
            or store.authority_uuid != fixed["authority_uuid"]
            or destination == fixed["participant"]):
        raise ContractRefusal("integrity", "schema", "uncertainty requires this Job's exact independent review and a distinct owner")
    frozen = frozen_output_of(control, claim["attempt_id"])
    if model_attribution.held(model_attribution.assess(control, claim["attempt_id"], frozen)) is not None:
        raise ContractRefusal("refused", "precondition", "review attribution remains held")
    record = dict(schema="baton.review-uncertainty-owner-item/1", job_id=stage["job_id"],
        stage_id=stage["stage_id"], episode=stage["episode"], destination=destination,
        evidence=claim, verdict=None, automatic_retry=None, state="held-for-owner")
    # Cross-store evidence is already immutable. Recheck the owned episode in
    # the commit, so a concurrent episode change cannot redirect delivery.
    def commit(connection):
        if episodes.episode_of(store, stage["stage_id"], stage["episode"]) != episode:
            raise ContractRefusal("refused", "precondition", "review episode changed before owner delivery")
        return dict(record, delivered_at=store._now())
    return store.transact(KIND + ":" + claim["attempt_id"], KIND,
                          job_signature(KIND, record), commit)

def _delivered(store):
    """Every delivered item in journal order, decoded once per store change (`journal_memo`)."""
    from .projection_cache import journal_memo
    def read(store):
        rows = read_rows(store._connection, "operations", columns=("result",), equal=(("kind", KIND), ("state", "committed")), order=("rowid",))
        return [json.loads(row["result"]) for row in rows]
    return journal_memo(store, "review_uncertainty.delivered", read)


def _position(store, operation_id):
    row = read_rows(store._connection, "operations", columns=("rowid",), equal=(("operation_id", operation_id), ("state", "committed"))).fetchone()
    return None if row is None else row[0]


def answer_of(store, item):
    """The operation id of the owner act that answered ITEM, or `None` while it is held. A read: the first owner Start
    of the item's Run, of any phase, admitted after the item was delivered (journal order), else the Run's
    cancellation fence."""
    from . import cancellation, owner_phase_start
    delivered = _position(store, KIND + ":" + item["evidence"]["attempt_id"])
    for start in owner_phase_start.selections(store, item["job_id"]):
        admitted = _position(store, start["operation_id"])
        if start.get("opened") is not None and None not in (admitted, delivered) and admitted > delivered:
            return start["operation_id"]
    fence = cancellation.fence_of(store, item["job_id"])
    if fence is not None:
        return fence.get("operation_id") or cancellation.request_operation_id(item["job_id"])
    return None


def items_of(store):
    """Read the retained owner queue without any execution capability: each delivered item with its `state`, the
    `answered_by` operation id, and while held its structured `exits`."""
    found = []
    for item in _delivered(store):
        answered = answer_of(store, item)
        item = dict(item, state=HELD if answered is None else ANSWERED, answered_by=answered)
        if answered is None:
            item["exits"] = exits(store, item)
        found.append(item)
    return found


def held_of(store, job_id):
    """This Run's latest item still held for its owner, with its exits, or `None`. A read."""
    return next((item for item in reversed(items_of(store)) if item["job_id"] == job_id and item["state"] == HELD), None)


def exits(store, item, *, instance=None):
    """The owner's structured exits for one held item (`stage_exits` over the Job's frozen stage records), the
    read-only `run review-uncertainty-items` last."""
    from .. import command_line
    from .job_words import word_exit
    from .worker_lock import selector_of
    selector = command_line.instance(instance or selector_of(store))
    row = submission.stage_row(store, item["stage_id"]) if item.get("stage_id") else None
    found = [] if row is None else stage_exits(stage_roles.job_stages(store, item["job_id"]), item["job_id"],
                                               row["work_id"], row["kind"], selector)
    return found + [word_exit("read the item", ["run", "review-uncertainty-items", "--jobs", str(getattr(store, "database", "<job-store>")),
                                                "--authority-uuid", store.authority_uuid],
                              "read the delivered item (read-only)")]


def stage_exits(stages, run, work_id, review, selector):
    """The owner exits of Run RUN's uncertain REVIEW stage, each THE ONE exit of an installed command's words
    (`job_words.word_exit`: `label`, argv `command`, `text`, `fill`): another round of the producer it judges
    (`owner_phase_start.producer_of`), the review again with the owner's verification, and cancel. A Start exit's words are
    `owner_phase_start.start_words`, so it offers exactly the inputs that Start takes (`start_inputs`)."""
    from .job_words import cancel_run, word_exit
    from .owner_phase_start import producer_of, start_inputs, start_words
    _, producer = producer_of(stages, review)
    found = []
    if producer is not None:
        found.append(word_exit("another round", start_words(stages, run, producer["key"], selector, body="<ruling>"),
                               "start another " + producer["key"] + " round with the owner's ruling (add --evidence "
                               "'<json-ref>' once per owner evidence reference); its review follows"))
    pinned = start_inputs(stages, review)["candidate"]
    found.append(word_exit("re-review with owner verification", start_words(stages, run, review, selector, body="<reason>"),
                           "review the same candidate again with the owner's verification (a baton.owner-verification/1 "
                           "document for it) as input" + (": the candidate file names the producing attempt and its "
                           "checkpoint's base and head with correction null" if pinned else
                           "; this phase retries against its own pinned checkpoint, so it takes no candidate")))
    found.append(word_exit("cancel", cancel_run(work_id, run, selector, reason="<text>"), "cancel this Run"))
    return found
