"""05C-2 (DESIGN SCH-3c): cost tiers, a Run's tier and its escalation.

A worker's cost tier comes from the model catalog and is frozen in its pool
generation (`cost_tier`); a model the catalog does not know has no tier and is
never picked by tier. Every decision here is a record in the Job store's
operations journal, so no table and no schema version changes:

  * `job.cost-tier` -- the OWNER's starting tier for a Job (`job create
    --tier`, `job revise --tier`, `job replace-run --tier`), keyed by the Job
    (Work). The latest one wins over a design proposal's.
  * `job.fit` -- a Job's reserved task kind (`--fit`). Inert: nothing reads it
    but the Job detail.
  * `run.cost-tier` -- one Run's tier: its start (owner, design or the default
    1), a design approval's proposal and each escalation, journalled by the
    implementation reservation that applies it. A Run with none is UNTIERED:
    it reserved a worker before 05C, and it keeps that frozen meaning.
  * `attempt.cost-tier` -- each attempt's tier and why it was chosen,
    journalled with its allocation.
  * `run.review-round` -- one per changes-requested verdict of a tiered Run:
    the reviewed implementation attempt and whether its findings repeat the
    previous round's (same findings content digest).
  * `run.unchanged-candidate` -- an implementation attempt of a tiered Run
    below its top tier that resubmitted the rejected candidate.

THE RULES (SCH-3c and its clarifications 7 and 10). A fresh implementation
attempt uses workers of the Run's tier, else the nearest higher tier present
among its eligible workers, else the nearest lower. A round makes no progress
when its findings repeat the previous round's, it returned an unchanged
candidate, or its attempt ended without a candidate (an abandoned attempt that
the sweep replaces). After two consecutive no-progress rounds the next fresh
implementation attempt moves one tier up -- to the next higher tier present --
and an unchanged candidate escalates immediately: it gets one review, and the
correction round that review opens starts the next attempt one tier up. At the
highest tier present nothing escalates and Job 054's allowance and hold apply
unchanged. Escalation rebinds implementation to a worker of the new tier; a
fresh review uses a reviewer of at least the reviewed attempt's tier, and a
bound reviewer below it is re-picked (recorded), one at or above stays bound.
"""

import json
import re

from ..contracts import ContractRefusal
from ..contracts.errors import name_value
from ..records import read_rows
from .store import job_signature

KIND_JOB = "job.cost-tier"
KIND_FIT = "job.fit"
KIND_RUN = "run.cost-tier"
KIND_ATTEMPT = "attempt.cost-tier"
KIND_ROUND = "run.review-round"
KIND_UNCHANGED = "run.unchanged-candidate"
SCHEMA = "baton.v12.cost-tier/1"
DEFAULT_TIER = 1
NO_PROGRESS_ROUNDS = 2
PRODUCER_KINDS = ("design", "implementation")
REVIEW_KINDS = ("design-review", "review")
REASONS = ("start", "owner", "design", "escalation")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _catalog():
    from . import model_catalog
    return model_catalog


def check_tier(tier, what="--tier"):
    """An owner tier: an integer from 1 to the catalog's highest."""
    top = _catalog().top_tier()
    if type(tier) is not int or not 1 <= tier <= top:
        _refuse(f"{what} {tier!r} is not a cost tier; name a tier from 1 to {top} "
                f"(the model catalog's highest), e.g. {what} 2")
    return tier


def check_fit(fit):
    """A short slug; any while the catalog declares no kinds, else a declared one."""
    if type(fit) is not str or not _SLUG.match(fit):
        _refuse(f"--fit {fit!r} is not a task kind: name a short slug (lowercase letters, digits and '-', "
                f"at most 40 characters), e.g. --fit tui-column")
    kinds = _catalog().kinds()
    if kinds and fit not in kinds:
        _refuse(f"--fit {fit} is not a task kind the model catalog declares; name one of: "
                f"{', '.join(sorted(kinds))} (or add it to \"kinds\" in {_catalog().FILE})")
    return fit


def _records(store, kind, job_id):
    from . import main_thread
    return main_thread._records(store, kind, job_id)


def _work_records(store, kind, work_id):
    return [one for one in _records(store, kind, None) if one.get("work_id") == work_id]


def _journal(store, identity, kind, operands, result):
    """Journal one committed record in its own act, or replay it."""
    signature = job_signature(kind, operands)
    found, recorded = store.replay(identity, signature, kind=kind)
    if found:
        return recorded
    return store.transact(identity, kind, signature, lambda connection: result)


# -- the Job's owner tier and fit ---------------------------------------------

def record_owner_tier(store, *, work_id, tier, request_id, origin):
    """Journal the owner's starting tier for a Job; it applies to the Job's
    next Run (`job schedule`, `job replace-run`)."""
    check_tier(tier)
    return _journal(store, f"{KIND_JOB}:{work_id}:{request_id}", KIND_JOB,
                    {"work_id": work_id, "tier": tier, "origin": origin},
                    {"schema": SCHEMA, "kind": KIND_JOB, "job_id": None, "work_id": work_id, "tier": tier,
                     "origin": origin, "request_id": request_id, "recorded_at": store._now()})


def owner_tier(store, work_id):
    held = _work_records(store, KIND_JOB, work_id) if work_id else []
    return held[-1] if held else None


def record_fit(store, *, work_id, fit, request_id, origin):
    check_fit(fit)
    return _journal(store, f"{KIND_FIT}:{work_id}:{request_id}", KIND_FIT,
                    {"work_id": work_id, "fit": fit, "origin": origin},
                    {"schema": SCHEMA, "kind": KIND_FIT, "job_id": None, "work_id": work_id, "fit": fit,
                     "origin": origin, "request_id": request_id, "recorded_at": store._now()})


def fit_of(store, work_id):
    held = _work_records(store, KIND_FIT, work_id) if work_id else []
    return held[-1]["fit"] if held else None


def design_tier(store, job_id):
    """`(tier, reason)` an approved design proposed for this Run, or None."""
    from . import design_approval
    try:
        state = design_approval.continuation(store, job_id)
    except ContractRefusal:
        return None
    assignment = ((state or {}).get("receipt") or {}).get("assignment") or {}
    if type(assignment.get("tier")) is int:
        return assignment["tier"], assignment.get("tier_reason") or "design proposal"
    return None


def start_of(store, work_id, job_id):
    """A new Run's starting tier: the owner's, else its design's, else 1."""
    owner = owner_tier(store, work_id)
    if owner is not None:
        return {"tier": owner["tier"], "reason": "owner", "detail": "owner --tier (" + owner["origin"] + ")"}
    designed = design_tier(store, job_id)
    if designed is not None:
        return {"tier": designed[0], "reason": "design", "detail": designed[1]}
    return {"tier": DEFAULT_TIER, "reason": "start", "detail": "default starting tier"}


# -- reading the pool -----------------------------------------------------------

def worker_tier(worker):
    value = worker.get("cost_tier") if type(worker) is dict else None
    return value if type(value) is int else None


def _pool(store):
    from . import scheduler
    return {one["worker_id"]: one for one in scheduler.active_pool_document(store).get("workers", [])}


def _run_allocations(store, job_id, kinds):
    stages = {row["stage_id"]: row["kind"] for row in read_rows(store._connection, "stages", equal=(("job_id", job_id),))
              if row["kind"] in kinds}
    if not stages:
        return []
    return [dict(row) for row in read_rows(store._connection, "stage_allocations", within=(("stage_id", set(stages)),),
                                           order=("rowid",))]


def _allocation_tier(store, row):
    held = attempt_record(store, row["assignment_id"])
    if held is not None:
        return held["tier"]
    from . import scheduler
    workers = scheduler._generation_workers(store, row["generation"]) or {}
    return worker_tier(workers.get(row["worker_id"]))


# -- the Run's tier ------------------------------------------------------------

def run_records(store, job_id):
    return _records(store, KIND_RUN, job_id)


def tiered(store, job_id):
    return bool(run_records(store, job_id))


def _no_progress(store, job_id):
    """{implementation attempt id: (immediate, why)} for no-progress rounds."""
    marks = {}
    for one in _records(store, KIND_ROUND, job_id):
        if one.get("repeats"):
            marks[one["attempt_id"]] = (False, f"attempt {one['attempt_id']}'s review repeated the previous "
                                                f"round's findings ({one['findings_digest']})")
    for one in _records(store, KIND_UNCHANGED, job_id):
        marks[one["attempt_id"]] = (True, f"attempt {one['attempt_id']} returned the rejected candidate unchanged "
                                          f"(head {one['head']})")
    return marks


def streak(store, stage, since_episode):
    """`(count, immediate, why)`: the trailing no-progress attempts of this
    stage among its ended episodes numbered `since_episode` and later."""
    from . import documents, episodes
    failed = tuple(documents.REPLACEABLE_ENDINGS) + tuple(documents.EXCLUSION_ENDINGS)
    marks = _no_progress(store, stage["job_id"])
    count, immediate, why = 0, False, []
    for one in episodes.episodes_of(store, stage["stage_id"]):
        if one["episode"] < since_episode or one["ended_state"] is None:
            continue
        if one["attempt_id"] in marks:
            now, said = marks[one["attempt_id"]]
            count, immediate, why = count + 1, immediate or now, why + [said]
        elif one["ended_state"] in failed:
            count, why = count + 1, why + [f"attempt {one['attempt_id']} ended without a candidate ({one['ended_state']})"]
        else:
            count, immediate, why = 0, False, []
    return count, immediate, why


def _nearest(want, known):
    if want in known:
        return want
    higher = [tier for tier in known if tier > want]
    return min(higher) if higher else max(tier for tier in known if tier < want)


def implementation_plan(store, stage, eligible, pool):
    """The tier a fresh design/implementation attempt of this Run uses.

    None when the Run is untiered (it reserved a worker before 05C) or no
    eligible worker has a known tier. Otherwise: `tier` (the Run's tier after
    this attempt), `chosen` (the tier this attempt uses), `allowed` (worker ids
    of that tier), `escalated` (this attempt escalates) and `pending` (the
    Run records the reservation journals). A read.
    """
    job_id = stage["job_id"]
    known = sorted({tier for tier in (worker_tier(pool.get(w["worker_id"])) for w in eligible) if tier is not None})
    if not known:
        return None
    records = run_records(store, job_id)
    pending = []
    if records:
        last = records[-1]
        tier, since = last["tier"], (last["since_episode"] if last.get("stage_id") == stage["stage_id"] else 1)
    else:
        if any(row["assignment_id"] != stage.get("attempt_id") for row in _run_allocations(store, job_id, PRODUCER_KINDS + REVIEW_KINDS)):
            return None
        start = start_of(store, stage.get("work_id"), job_id)
        tier, since = start["tier"], stage.get("episode") or 1
        pending.append(dict(start))
    retier = False
    if (stage["kind"] == "implementation" and owner_tier(store, stage.get("work_id")) is None
            and not any(one["reason"] == "design" for one in records + pending)):
        designed = design_tier(store, job_id)
        if designed is not None:
            retier = bool(records) and designed[0] != tier
            tier = designed[0]
            pending.append({"tier": tier, "reason": "design", "detail": designed[1]})
    chosen = _nearest(tier, known)
    count, immediate, why = streak(store, stage, since)
    escalated = False
    if (immediate or count >= NO_PROGRESS_ROUNDS) and any(one > chosen for one in known):
        chosen = min(one for one in known if one > chosen)
        tier, escalated = chosen, True
        pending.append({"tier": tier, "reason": "escalation",
                        "detail": ("an unchanged candidate" if immediate else
                                   f"{count} consecutive no-progress rounds") + ": " + "; ".join(why)})
    reason = pending[-1]["reason"] if pending else (records[-1]["reason"] if records else "start")
    return {"tier": tier, "chosen": chosen, "known": known, "escalated": escalated, "retier": escalated or retier,
            "reason": reason,
            "allowed": {w["worker_id"] for w in eligible if worker_tier(pool.get(w["worker_id"])) == chosen},
            "pending": pending}


def review_floor(store, stage):
    """The tier a fresh review of a tiered Run must meet: the reviewed
    attempt's. None when the Run is untiered or that attempt has no tier."""
    if stage["kind"] not in REVIEW_KINDS or not tiered(store, stage["job_id"]):
        return None
    rows = _run_allocations(store, stage["job_id"], PRODUCER_KINDS)
    return _allocation_tier(store, rows[-1]) if rows else None


def narrow(store, stage, eligible):
    """`(eligible, tiering)`: the candidates SCH-3c leaves and what decided it.

    Implementation: a first assignment or an escalation narrows to the chosen
    tier (`rebind` on escalation); a bound worker otherwise keeps the role
    (stickiness), whatever its tier. Review: candidates of at least the floor;
    a bound reviewer below it is re-picked (`rebind`). `tiering` is None when
    tiers do not apply to this stage.
    """
    from .scheduler import role_assignment
    pool = _pool(store)
    binding = role_assignment(store, stage["job_id"], stage["kind"])
    held = lambda rows: binding is not None and any(
        all(w[key] == binding[key] for key in ("worker_id", "participant", "canonical_principal")) for w in rows)
    if stage["kind"] in PRODUCER_KINDS:
        plan = implementation_plan(store, stage, eligible, pool)
        if plan is None:
            return eligible, None
        if binding is not None and not plan["retier"]:
            return eligible, dict(plan, sticky=True, rebind=False)
        return [w for w in eligible if w["worker_id"] in plan["allowed"]], dict(plan, sticky=False, rebind=binding is not None)
    floor = review_floor(store, stage)
    if floor is None:
        return eligible, None
    narrowed = [w for w in eligible if (worker_tier(pool.get(w["worker_id"])) or 0) >= floor]
    return narrowed, {"floor": floor, "rebind": held(eligible) and not held(narrowed),
                      "present": sorted({t for t in (worker_tier(pool.get(w["worker_id"])) for w in eligible) if t is not None})}


def empty_cause(stage, tiering, lane, profiles):
    """05B's DECISION cause and advice when no reviewer meets the floor."""
    floor = tiering["floor"]
    present = ", ".join(str(one) for one in tiering.get("present") or []) or "none known"
    return (f"the reviewed attempt ran at cost tier {floor} and no {lane} worker carrying its frozen profile "
            f"({profiles}) is of tier {floor} or higher (tiers present: {present})",
            f"add a {lane} worker whose --model is of tier {floor} or higher in the model catalog, or cancel")


def journal(store, connection, stage, selected, tiering, *, rebound=False):
    """Inside the reservation: the Run records this attempt applies, then the
    attempt's own tier and why."""
    if tiering is None:
        return
    job_id = stage["job_id"]
    if stage["kind"] in PRODUCER_KINDS:
        sequence = len(run_records(store, job_id))
        for entry in tiering["pending"]:
            sequence += 1
            result = {"schema": SCHEMA, "kind": KIND_RUN, "job_id": job_id, "work_id": stage.get("work_id"),
                      "sequence": sequence, "tier": entry["tier"], "reason": entry["reason"], "detail": entry["detail"],
                      "stage_id": stage["stage_id"], "since_episode": stage["episode"],
                      "attempt_id": stage["attempt_id"], "recorded_at": store._now()}
            store.journal_within(connection, f"{KIND_RUN}:{job_id}:{sequence}", KIND_RUN,
                                 job_signature(KIND_RUN, {"job_id": job_id, "sequence": sequence, "tier": entry["tier"],
                                                          "reason": entry["reason"], "attempt_id": stage["attempt_id"]}),
                                 result)
        reason = "sticky" if tiering.get("sticky") else tiering["reason"]
        extra = {"run_tier": tiering["tier"]}
    else:
        reason = "re-picked" if rebound else "review-floor"
        extra = {"floor": tiering["floor"]}
    tier = worker_tier(_pool(store).get(selected["worker_id"]))
    result = {"schema": SCHEMA, "kind": KIND_ATTEMPT, "job_id": job_id, "stage_id": stage["stage_id"],
              "stage_kind": stage["kind"], "attempt_id": stage["attempt_id"], "worker_id": selected["worker_id"],
              "tier": tier, "reason": reason, "rebound": bool(rebound), **extra, "recorded_at": store._now()}
    store.journal_within(connection, f"{KIND_ATTEMPT}:{stage['attempt_id']}", KIND_ATTEMPT,
                         job_signature(KIND_ATTEMPT, {"attempt_id": stage["attempt_id"], "worker_id": selected["worker_id"],
                                                      "tier": tier, "reason": reason}),
                         result)


def attempt_record(store, assignment_id):
    """The attempt's tier record, or None (untiered or before 05C)."""
    record = store.operation_record(f"{KIND_ATTEMPT}:{assignment_id}")
    if record is None or record["state"] != "committed" or record["result"] is None:
        return None
    return json.loads(record["result"]) if isinstance(record["result"], str) else record["result"]


# -- rounds --------------------------------------------------------------------

def _live_implementation(store, job_id):
    from . import episodes
    stage = episodes._stored_pair(store, job_id)["implementation"]
    return stage, episodes.live_of(store, stage["stage_id"])


def note_verdict(store, custody, *, job_id, verdict_id):
    """Record one changes-requested round of a tiered Run, and whether its
    findings repeat the previous round's. Idempotent; None when untiered."""
    if not tiered(store, job_id):
        return None
    from ..worker_manager import review_cycles
    from .correction_hold import _findings
    verdict = review_cycles.verdict_of(custody, verdict_id)
    if verdict["disposition"] != "changes-requested":
        return None
    identity = f"{KIND_ROUND}:{job_id}:{verdict_id}"
    held = store.operation_record(identity)
    if held is not None and held["state"] == "committed":
        return json.loads(held["result"]) if isinstance(held["result"], str) else held["result"]
    _, live = _live_implementation(store, job_id)
    if live is None:
        return None
    findings = _findings(verdict)
    # An empty (or absent) findings output says nothing that can repeat: its
    # round never counts as no progress (05C-2 review 1).
    sized = [one for one in verdict["review_result"]["artifacts"] if one["output_name"] == "findings"]
    digest = findings["content_digest"] if findings and sized and sized[0].get("bytes") else None
    earlier = _records(store, KIND_ROUND, job_id)
    previous = earlier[-1]["findings_digest"] if earlier else None
    repeats = digest is not None and digest == previous
    return _journal(store, identity, KIND_ROUND, {"job_id": job_id, "verdict_id": verdict_id, "attempt_id": live["attempt_id"]},
                    {"schema": SCHEMA, "kind": KIND_ROUND, "job_id": job_id, "verdict_id": verdict_id,
                     "attempt_id": live["attempt_id"], "findings_digest": digest, "repeats": repeats,
                     "recorded_at": store._now()})


def top_of(store, stage):
    """The highest known tier the Run's next implementation attempt can
    actually reach: over the same eligible set `implementation_plan` chooses
    among (every hard rule applied, before the tier), so "below the top"
    means a higher tier is reachable (05C-2 review 1). None when none is."""
    from .scheduler import hard_eligible
    pool = _pool(store)
    try:
        eligible = hard_eligible(store, stage)
    except ContractRefusal:
        return None
    known = [tier for tier in (worker_tier(pool.get(w["worker_id"])) for w in eligible) if tier is not None]
    return max(known) if known else None


def escalate_unchanged(store, *, job_id, candidate):
    """An unchanged candidate below the Run's top tier: recorded, and the
    caller skips Job 054's hold (the candidate gets one review; the next
    attempt escalates). Returns the record, or None when the hold applies --
    the Run is untiered, or its attempt already runs at the top tier."""
    if not tiered(store, job_id):
        return None
    stage, live = _live_implementation(store, job_id)
    if live is None:
        return None
    tier = None
    for row in _run_allocations(store, job_id, ("implementation",)):
        if row["assignment_id"] == live["attempt_id"]:
            tier = _allocation_tier(store, row)
    from .episodes import attempting
    top = top_of(store, attempting(stage, live))
    if tier is None or top is None or tier >= top:
        return None
    return _journal(store, f"{KIND_UNCHANGED}:{job_id}:{live['attempt_id']}", KIND_UNCHANGED,
                    {"job_id": job_id, "attempt_id": live["attempt_id"]},
                    {"schema": SCHEMA, "kind": KIND_UNCHANGED, "job_id": job_id, "attempt_id": live["attempt_id"],
                     "tier": tier, "top": top, "head": candidate.get("head"), "tree": candidate.get("tree"),
                     "checkpoint_id": candidate.get("checkpoint_id"), "recorded_at": store._now()})


# -- reading it back -------------------------------------------------------------

def summary(store, job_id, work_id=None):
    """The Run's tier for status (start, current, escalated, history), or None."""
    records = run_records(store, job_id)
    if not records:
        return None
    return {"start": records[0]["tier"], "start_reason": records[0]["reason"], "current": records[-1]["tier"],
            "escalated": records[-1]["tier"] > records[0]["tier"],
            "history": [{key: one[key] for key in ("sequence", "tier", "reason", "detail", "attempt_id")} for one in records]}


def attempt_text(record):
    """One attempt's tier as the detail views say it."""
    if not record:
        return None
    why = {"start": "the Run's starting tier", "owner": "the owner's --tier", "design": "the approved design's tier",
           "escalation": "escalated", "sticky": "the bound worker's tier", "review-floor": "at least the reviewed attempt's tier",
           "re-picked": "re-picked: the bound reviewer was below the reviewed attempt's tier"}.get(record.get("reason"), record.get("reason"))
    return f"Cost tier {record.get('tier')} ({why})"


def message_unknown_tier(worker_id, model):
    return (f"worker {name_value(worker_id)} runs model {name_value(model)}, which has no cost tier in the model catalog, "
            f"so the tier choice never picks it")
