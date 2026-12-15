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
