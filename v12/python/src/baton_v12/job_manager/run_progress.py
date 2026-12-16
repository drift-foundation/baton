"""Read-only, Run-local review rounds from retained owner records (04N)."""
import json
import sqlite3

from ..contracts import ContractRefusal
from ..records import read_rows
from ..worker_manager import review_cycles
from . import episodes, native_handoffs


# What a store that cannot answer for its corrections gathers: every Job reads
# unknown ('?'), never zero and never a failed status read.
UNAVAILABLE = "unavailable"


def corrections(store):
    """Every committed correction, gathered in ONE pass for a status build:
    {job_id: {verdict_id: corrected_at}}, or UNAVAILABLE."""
    held = {}
    try:
        for row in read_rows(store._connection, "operations", equal=(("kind", episodes.CORRECT_KIND), ("state", "committed"))):
            correction = json.loads(row["result"])
            held.setdefault(correction["job_id"], {}).setdefault(correction["verdict_id"], correction["corrected_at"])
    except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
        return UNAVAILABLE
    return held


def review_rounds(store, control, job_id, stages, *, gathered=None):
    """Count distinct returned reviews/findings since the last acceptance.

    A correction is the consequence of a verdict, not another review round.
    Finding continuations likewise do not count again. No inherited Run history
    or policy allowance is a count. Missing/refused evidence stays unknown.

    A store that cannot answer (`sqlite3.Error`) is unknown too: this Job
    reads '?' and the status read goes on. `gathered` is `corrections(store)`,
    taken once per status build; without it this Job's are gathered alone.
    """
    if control is None:
        return None
    try:
        events = {}
        accepted = []
        for stage in stages:
            for episode in stage["episodes"]:
                attempt = episode["attempt_id"]
                if stage["kind"] in ("review", "design-review"):
                    for verdict in review_cycles.verdicts_for_attempt(control, attempt):
                        if verdict["disposition"] == "accepted":
                            accepted.append(verdict["recorded_at"])
                        elif verdict["disposition"] == "changes-requested":
                            events[verdict["verdict_id"]] = verdict["recorded_at"]
                yielded = native_handoffs.yield_of(store, stage["stage_id"], episode["episode"])
                if yielded and yielded["kind"] == "finding-request":
                    operation = store.operation_record(native_handoffs.yield_operation_id(stage["stage_id"], episode["episode"]))
                    events[yielded["message_id"]] = operation["settled_at"]
        # A committed correction remains evidence even if its historical review
        # attachment is unavailable. Use the same verdict identity to deduplicate.
        if gathered is None:
            gathered = {}
            for row in read_rows(store._connection, "operations", equal=(("kind", episodes.CORRECT_KIND), ("state", "committed"), ("result.job_id", job_id))):
                correction = json.loads(row["result"])
                if correction["job_id"] == job_id:
                    gathered.setdefault(job_id, {}).setdefault(correction["verdict_id"], correction["corrected_at"])
        if gathered == UNAVAILABLE:
            return None
        for verdict_id, corrected_at in gathered.get(job_id, {}).items():
            events.setdefault(verdict_id, corrected_at)
        boundary = max(accepted, default="")
        if boundary and any(when == boundary for when in events.values()):
            return None  # timestamp precision cannot order these decisions
        return sum(when > boundary for when in events.values())
    except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
        return None


SUPERSESSIONS = ("correction", "owner-continue")


def superseded_attempts(store, control, job_id, stages):
    """Job 055: why each superseded implementation attempt of one Run ended.

    A correction round ends its implementation episode `superseded-by-
    correction`; the owner's continue after a correction hold (`run
    start-phase --phase implementation`) ends it `owner-started`. Neither is
    a failure, and an attempt row that only had the failure-cause shape read
    "no specific diagnostic recorded" for every one of 04R's 25 rounds. Each
    entry names the changes-requested verdict that superseded the attempt,
    the review attempt that returned it and that verdict's retained findings
    (from the Worker Manager's typed verdict reader; `None` when `control` is
    absent or cannot prove it). A read; a store that cannot answer gives [].
    """
    from . import correction_hold
    by_kind = {stage["kind"]: stage for stage in stages
               if stage.get("job_id") == job_id and stage.get("kind") in ("implementation", "review")}
    if "implementation" not in by_kind:
        return []
    implementation = {one["episode"]: one for one in by_kind["implementation"]["episodes"]}
    reviews = by_kind.get("review", {}).get("episodes", [])

    def verdict_facts(verdict_id, review_attempt=None, findings=None):
        verdict = None
        if control is not None:
            try:
                verdict = review_cycles.verdict_of(control, verdict_id)
            except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
                verdict = None
        if verdict is not None:
            review_attempt = verdict["review_result"]["attempt_id"]
            held = correction_hold._findings(verdict)
            findings = held["locator"] if held else None
        review = next((one for one in reviews if one["attempt_id"] == review_attempt), None)
        return {"verdict_id": verdict_id, "review_attempt_id": review_attempt,
                "review_episode": review["episode"] if review else None,
                "findings": findings}

    found = []
    try:
        for row in read_rows(store._connection, "operations", equal=(("kind", episodes.CORRECT_KIND), ("state", "committed"))):
            correction = json.loads(row["result"])
            ended = implementation.get((correction.get("ended") or {}).get("implementation"))
            if correction.get("job_id") != job_id or ended is None \
                    or ended["ended_state"] != episodes.CORRECTION_ENDING:
                continue
            review = next((one for one in reviews if one["episode"] == correction["ended"].get("review")), None)
            found.append(dict(attempt_id=ended["attempt_id"], episode=ended["episode"], by="correction", hold_reason=None,
                              checkpoint_id=correction["checkpoint_id"],
                              **verdict_facts(correction["verdict_id"], review["attempt_id"] if review else None)))
        from .owner_phase_start import ENDING as OWNER_STARTED
        for held in correction_hold.holds_of(store, job_id):
            bound = (held.get("bound") or {}).get("implementation") or {}
            ended = implementation.get(bound.get("episode"))
            if ended is None or ended["attempt_id"] != bound.get("attempt_id") \
                    or ended["ended_state"] != OWNER_STARTED:
                continue
            verdict = held.get("verdict") or {}
            found.append(dict(attempt_id=ended["attempt_id"], episode=ended["episode"], by="owner-continue",
                              hold_reason=held.get("reason"), checkpoint_id=verdict.get("checkpoint_id"),
                              **verdict_facts(verdict.get("verdict_id"), verdict.get("attempt_id"),
                                              (verdict.get("findings") or {}).get("locator"))))
    except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
        return []
    return sorted(found, key=lambda one: one["episode"])
