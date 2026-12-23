"""Job 054: the correction-round HOLD, a needs-decision state for the owner.

WHAT HAPPENED. Run e34175e3 (Job 04R, 2026-12-15) went through 25
consecutive `changes-requested` rounds with the same finding; after each one
the implementer was re-dispatched and resubmitted the identical candidate
(commit 6eab960), and nothing bounded the loop because a Run admitted under
no control profile had no correction-round allowance at all.

WHAT THIS OWNS. One journalled record per held decision, kind `KIND`, at the
operation identity `operation_id(job_id, checkpoint_id)`. Two reasons hold:

  * `allowance-exhausted` -- a `changes-requested` verdict arrived and this
    Run has already used its whole correction-round allowance
    (`job_control.correction_allowance_in`). The record is keyed by the
    checkpoint the verdict rejected: the same key a correction round from
    that verdict is journalled under (`episodes.correction_operation_id`).
  * `identical-resubmission` -- an implementation attempt that followed a
    `changes-requested` verdict froze a candidate with the same commit or the
    same tree as the checkpoint that verdict rejected. Held immediately,
    before any review is dispatched on it. Keyed by the new checkpoint.

EXACTLY ONE OUTCOME PER VERDICT. A hold and a correction round from the same
rejected checkpoint exclude each other inside the Job store's write lock:
`record` refuses when the round is committed, and `episodes.advance_correction`
refuses when the hold is (`refuse_held`). Whichever commits first decides;
the other refuses ordinarily and changes nothing.

WHEN A HOLD IS CURRENT. A record binds the live implementation and review
episodes it held. It is current while both are still live with exactly those
attempts; any owner act that opens a new episode -- `run start-phase`, which
is the owner's "one more round" -- makes it history. Nothing is deleted: the
record stays readable beside the episodes that superseded it.

WHAT A HOLD DOES. It closes every stage of its Run to admission (projection
gate `correction-hold`, the sweep's owed acts, and `scheduler.reserve` under
its lock), and it is published on the Run's status as `correction_hold` with
the owner's exact commands. It does not change the verdict, the candidate,
the line or any clock.
"""

import json

from .. import command_line
from ..contracts.errors import name_value, refuse as _refuse
from ..records import read_rows
from ..worker_manager import boundaries
from . import stage_roles
from .store import job_signature

__all__ = ["KIND", "REASONS", "EXHAUSTED", "IDENTICAL", "GATE_STATE",
           "operation_id", "record", "hold_exhausted", "hold_identical",
           "identical_to_rejected", "holds_of", "current", "current_in",
           "refuse_held", "require_unheld", "exits", "commands", "message"]

KIND = "run.correction-hold"
EXHAUSTED = "allowance-exhausted"
IDENTICAL = "identical-resubmission"
REASONS = (EXHAUSTED, IDENTICAL)
# The dependency-gate state a held stage shows; `projection.gates_of`.
GATE_STATE = "correction-hold"
SCHEMA = "baton.v12.correction-hold/1"


def operation_id(job_id, checkpoint_id):
    return f"{KIND}:{job_id}:{checkpoint_id}"


def _findings(verdict):
    """The rejected verdict's retained findings, named by reference."""
    held = [one for one in verdict["review_result"]["artifacts"]
            if one["output_name"] == "findings"]
    if len(held) != 1:
        return None
    one = held[0]
    return {"artifact_id": one["artifact_id"],
            "content_digest": one["content_digest"],
            "locator": one["locator"]}


def _verdict_reference(verdict):
    return {"verdict_id": verdict["verdict_id"],
            "disposition": verdict["disposition"],
            "checkpoint_id": verdict["checkpoint_id"],
            "head": verdict["head_object"], "tree": verdict["tree_object"],
            "attempt_id": verdict["review_result"]["attempt_id"],
            "findings": _findings(verdict)}


def record(store, custody, *, job_id, reason, verdict_id, checkpoint_id,
           allowance, used, origin, candidate=None):
    """Journal one hold, or replay the one already journalled. The act.

    `custody` is the Worker Manager control store that recorded the verdict;
    the verdict is read through its own typed reader, never believed.
    """
    from ..worker_manager import review_cycles
    from . import episodes
    if reason not in REASONS:
        _refuse(f"a correction hold reason is one of {', '.join(REASONS)}; "
                f"this is {name_value(reason)}", category="integrity",
                code="schema")
    boundaries.identity(job_id, "a Run identity")
    boundaries.identity(checkpoint_id, "a held checkpoint identity")
    verdict = review_cycles.verdict_of(custody, verdict_id)
    if verdict["disposition"] != "changes-requested":
        _refuse(f"verdict {name_value(verdict_id)} is "
                f"{name_value(verdict['disposition'])}; a correction hold "
                f"follows a changes-requested verdict and nothing else")
    if reason == EXHAUSTED and verdict["checkpoint_id"] != checkpoint_id:
        _refuse(f"verdict {name_value(verdict_id)} rejected checkpoint "
                f"{name_value(verdict['checkpoint_id'])}, not "
                f"{name_value(checkpoint_id)}")
    # 084C2: THE PAIR THE REJECTING REVIEW JUDGES (`episodes._stored_pair` by the verdict's review attempt).
    stages = episodes._stored_pair(store, job_id, attempt_id=verdict["review_result"]["attempt_id"])
    producer_slot = stage_roles.PAIR_SLOTS[0]
    operands = {"job_id": job_id, "reason": reason,
                "line_id": verdict["line_id"],
                "checkpoint_id": checkpoint_id,
                "verdict_id": verdict["verdict_id"]}
    signature = job_signature(KIND, operands)
    identity = operation_id(job_id, checkpoint_id)
    found, recorded = store.replay(identity, signature, kind=KIND)
    if found:
        return recorded
    rejected = verdict["checkpoint_id"]

    def act(connection):
        # EXACTLY ONE OUTCOME: a correction round already opened from this
        # verdict's checkpoint is the outcome, and this hold is refused. (An
        # identical resubmission is held AFTER that verdict's round ran; its
        # other outcome is a review admitted on the new checkpoint, which
        # `scheduler.reserve` refuses under its lock once this commits.)
        opened = (store.operation_record(
            episodes.correction_operation_id(job_id, rejected))
            if reason == EXHAUSTED else None)
        if opened is not None and opened["state"] == "committed":
            _refuse(f"a correction round was already opened from verdict "
                    f"{name_value(verdict['verdict_id'])} on checkpoint "
                    f"{name_value(rejected)}; that round is the outcome and "
                    f"no hold is recorded. Nothing to do: the round proceeds, "
                    f"and `job status <job> --instance <instance>` shows it")
        bound = {}
        for kind in stage_roles.PAIR_SLOTS:
            live = episodes.live_of(store, stages[kind]["stage_id"])
            if live is None:
                _refuse(f"stage {name_value(stages[kind]['stage_id'])} has "
                        f"no live episode; a hold binds the episodes it "
                        f"stops")
            bound[kind] = {"stage_id": stages[kind]["stage_id"],
                           "episode": live["episode"],
                           "attempt_id": live["attempt_id"]}
        return {"schema": SCHEMA, "kind": KIND, "operation_id": identity,
                "job_id": job_id, "work_id": stages[producer_slot]["work_id"],
                "reason": reason, "line_id": verdict["line_id"],
                "checkpoint_id": checkpoint_id,
                "allowance": allowance, "used": used, "origin": origin,
                "verdict": _verdict_reference(verdict),
                "candidate": candidate, "bound": bound,
                "held_at": store._now()}

    return store.transact(identity, KIND, signature, act)


def rounds_counted_against_allowance(store, job_id):
    """05C-2: THE ONE PLACE deciding which correction rounds count against
    the allowance once cost tiers exist (owner decision A/B/C pending).
    Current rule: every round of the Run counts, at every tier."""
    from . import job_control
    return job_control.rounds_used_in(store._connection, job_id)


def hold_exhausted(store, custody, *, job_id, answered, configured=None):
    """Hold on a changes-requested verdict when the allowance is spent.

    Returns the hold record, or None when the Run still has a round to open.
    """
    from . import episodes, job_control
    # A ROUND THIS VERDICT ALREADY OPENED IS ITS OUTCOME. A manager that
    # opened it and stopped before settling the review ending re-enters here
    # with that round now counted; the caller must replay the round, never
    # hold on it (the hold would refuse forever and the ending never settle).
    opened = store.operation_record(episodes.correction_operation_id(
        job_id, answered["checkpoint_id"]))
    if opened is not None and opened["state"] == "committed":
        return None
    allowance = job_control.correction_allowance_in(store._connection,
                                                    job_id, configured)
    used = rounds_counted_against_allowance(store, job_id)
    if used < allowance["allowance"]:
        return None
    return record(store, custody, job_id=job_id, reason=EXHAUSTED,
                  verdict_id=answered["verdict_id"],
                  checkpoint_id=answered["checkpoint_id"],
                  allowance=allowance["allowance"], used=used,
                  origin=allowance["origin"])


def identical_to_rejected(custody, checkpoint_id):
    """The rejected verdict a new checkpoint repeats unchanged, or None. A read.

    The new checkpoint's writer was granted from the checkpoint it corrects
    (`based_checkpoint_id`); when the latest verdict on that checkpoint is
    `changes-requested` and the new candidate has the same commit or the same
    tree, the implementation resubmitted what was just rejected.
    """
    from ..worker_manager import review_cycles
    checkpoint = review_cycles.checkpoint_of(custody, checkpoint_id)
    if checkpoint["state"] != "frozen" or checkpoint["evidence"] is None:
        return None
    writer = review_cycles.writer_of(custody, checkpoint["writer_id"])
    based = writer.get("based_checkpoint_id")
    if based is None:
        return None
    # THE LATEST VERDICT RECORDED ON THAT CHECKPOINT, proved by its owner's
    # typed reader. Not `current_verdict`: an owner Start that opened this
    # very attempt supersedes the verdict as the line's CURRENT outcome, and
    # it is still the verdict this candidate answers.
    row = read_rows(custody._connection, "checkpoint_verdicts",
                    columns=("verdict_id",), equal=(("checkpoint_id", based),),
                    order=("-rowid",), limit=1).fetchone()
    if row is None:
        return None
    verdict = review_cycles.verdict_of(custody, row["verdict_id"])
    if verdict["disposition"] != "changes-requested":
        return None
    evidence = checkpoint["evidence"]
    if evidence["head"] != verdict["head_object"] \
            and evidence["tree"] != verdict["tree_object"]:
        return None
    return verdict, {"checkpoint_id": checkpoint_id,
                     "head": evidence["head"], "tree": evidence["tree"],
                     "same_commit": evidence["head"] == verdict["head_object"],
                     "same_tree": evidence["tree"] == verdict["tree_object"]}


def hold_identical(store, custody, *, job_id, checkpoint_id, configured=None):
    """Hold an implementation ending that resubmitted the rejected candidate.

    Returns the hold record, or None when the candidate changed.
    """
    from . import job_control
    found = identical_to_rejected(custody, checkpoint_id)
    if found is None:
        return None
    verdict, candidate = found
    allowance = job_control.correction_allowance_in(store._connection,
                                                    job_id, configured)
    return record(store, custody, job_id=job_id, reason=IDENTICAL,
                  verdict_id=verdict["verdict_id"],
                  checkpoint_id=checkpoint_id,
                  allowance=allowance["allowance"],
                  used=job_control.rounds_used_in(store._connection, job_id),
                  origin=allowance["origin"], candidate=candidate)


def holds_of(store, job_id):
    """Every hold this Run recorded, in journal order. A read."""
    from . import main_thread
    return main_thread._records(store, KIND, job_id)


def _is_current(store, held):
    from . import episodes
    for bound in held["bound"].values():
        live = episodes.live_of(store, bound["stage_id"])
        if live is None or live["attempt_id"] != bound["attempt_id"]:
            return False
    return True


def current(store, job_id):
    """This Run's hold in force, or None. A read.

    Episodes only advance, so only the latest record can still be current.
    """
    held = holds_of(store, job_id)
    if not held or not _is_current(store, held[-1]):
        return None
    return held[-1]


def current_in(store, job_id):
    """`current` from inside the caller's own transaction: no memo is used."""
    rows = read_rows(store._connection, "operations", columns=("result",),
                     equal=(("kind", KIND), ("state", "committed")),
                     order=("-rowid",)).fetchall()
    for row in rows:
        held = json.loads(row["result"])
        if held.get("job_id") == job_id:
            return held if _is_current(store, held) else None
    return None


def refuse_held(store, job_id, checkpoint_id):
    """Refuse a correction round from a checkpoint this Run is held on.

    Called inside `advance_correction`'s transaction: the other half of
    "exactly one outcome".
    """
    held = store.operation_record(operation_id(job_id, checkpoint_id))
    if held is not None and held["state"] == "committed":
        _refuse(message(json.loads(held["result"])))
    now = current_in(store, job_id)
    if now is not None:
        _refuse(message(now))


def require_unheld(store, job_id, what):
    """Refuse `what` ORDINARILY while this Run holds for the owner."""
    held = current_in(store, job_id)
    if held is not None:
        _refuse(f"{what} is not admitted: " + message(held))


def exits(held, *, instance="<instance>"):
    """The owner's three exits for one hold, as (label, words): each the exact words of an installed command, whose
    printed line `commands` renders (`command_line.text`) and whose argv a refusal carries as data (08W).

    The continue starts the held producer stage the record binds (its `bound` stage identity, `documents.stage_id`),
    never a fixed stage name."""
    run = held["job_id"]
    phase = held["bound"][stage_roles.PAIR_SLOTS[0]]["stage_id"].removeprefix(f"{run}/")
    job = held.get("work_id") or "<job>"
    return [
        ("continue one more round",
         ["run", "start-phase", run, "--instance", instance, "--phase", phase, "--request-id", "<fresh-uuid>", "--body", "<guidance>"]),
        ("revise the direction (then continue as above)",
         ["run", "thread", "ruling", run, "--instance", instance, "--body", "<revised direction>", "--request-id", "<fresh-uuid>"]),
        ("cancel", ["job", "cancel", job, "--run", run, "--instance", instance, "--reason", "<reason>"]),
    ]


def commands(held, *, instance="<instance>"):
    """The owner's exact installed commands for one hold, as (label, line): `exits` rendered."""
    return [(label, command_line.text(words)) for label, words in exits(held, instance=instance)]


def message(held, *, instance="<instance>"):
    """The hold, said once: why, the rounds, the last verdict, the exits."""
    verdict = held["verdict"]
    if held["reason"] == IDENTICAL:
        candidate = held.get("candidate") or {}
        same = ("the same commit" if candidate.get("same_commit")
                else "the same tree")
        why = (f"Run {held['job_id']} HOLDS for the owner: the implementation "
               f"after changes-requested resubmitted {same} as the rejected "
               f"candidate (head {candidate.get('head')}, tree "
               f"{candidate.get('tree')}); no review is dispatched on it")
    else:
        why = (f"Run {held['job_id']} HOLDS for the owner: its correction-"
               f"round allowance is exhausted and the changes-requested "
               f"verdict opened no round")
    findings = verdict.get("findings") or {}
    text = (f"{why}. Correction rounds used {held['used']} of "
            f"{held['allowance']} ({held['origin']}; rounds count this Run "
            f"and its predecessor Runs in the replacement lineage). Repeated "
            f"finding: last "
            f"verdict {verdict['verdict_id']} (changes-requested on "
            f"checkpoint {verdict['checkpoint_id']}, head {verdict['head']}), "
            f"findings {findings.get('locator', 'unavailable')}"
            + (f" ({findings['content_digest']})" if findings else "")
            + ". Owner: ")
    return text + "; ".join(f"{label}: `{line}`"
                            for label, line in commands(held,
                                                        instance=instance))
