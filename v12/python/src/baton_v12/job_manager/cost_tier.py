"""05C-2 (DESIGN SCH-3c): cost tiers and a Run's tier.

A worker's cost tier comes from the model catalog and is frozen in its pool
generation (`cost_tier`); a model the catalog does not know has no tier and is
never picked by tier. Every decision here is a record in the Job store's
operations journal, so no table and no schema version changes:

  * `job.cost-tier` -- the OWNER's starting tier for a Job (`job create
    --tier`, `job revise --tier`, `job replace-run --tier`), keyed by the Job
    (Work). The latest one wins over a design proposal's.
  * `job.fit` -- a Job's reserved task kind (`--fit`). Inert: nothing reads it
    but the Job detail.
  * `run.cost-tier` -- one Run's tier: its start (owner, design or the
    instance's start tier, 05Q) and a design approval's proposal, journalled by the
    implementation reservation that applies it. A Run with none is UNTIERED:
    it reserved a worker before 05C, and it keeps that frozen meaning.
  * `attempt.cost-tier` -- each attempt's tier and why it was chosen,
    journalled with its allocation.
  * `run.review-round` -- one per changes-requested verdict of a tiered Run:
    the reviewed implementation attempt and whether its findings repeat the
    previous round's (same findings content digest).

THE RULES (SCH-3c). A fresh implementation attempt uses workers of the Run's
tier, else -- only when the Job asked for its tier (05Q) -- the nearest lower,
NEVER A HIGHER ONE: with none, the Run holds DECISION naming `pool add-worker`
and the owner's nomination. A Run whose
Job names no tier starts at the instance's start tier, the catalog's everyday
tier unless its overlay sets another. NOTHING MOVES A RUN'S TIER
AUTOMATICALLY (owner ruling 2026-12-17): tiers above the start are the
owner's nomination (`job revise --tier` while parked, `job replace-run
--tier`). A round makes no progress when its findings repeat the previous
round's or its attempt ended without a candidate; the trailing count is shown
in status with the owner's nomination commands, and Job 054's allowance and
hold apply unchanged. A fresh review uses a reviewer of at least the reviewed
attempt's tier, and a bound reviewer below it is re-picked (recorded), one at
or above stays bound.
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
# 05Q (review r3): one attempt of a phase none of whose eligible workers ran a
# model the catalog knows: TIER SELECTION WAS NOT APPLIED to it. Journalled
# per attempt, so such a Run is told apart from a legacy one (reserved before
# 05C: no record at all) and every later phase decides again.
KIND_COMPAT = "attempt.untiered"
UNTIERED_TEXT = "untiered: tier selection not applied"
SCHEMA = "baton.v12.cost-tier/1"
DEFAULT_TIER = 1  # the start tier of a generation that froze none (05Q: see `facts`)
PRODUCER_KINDS = ("design", "implementation")
REVIEW_KINDS = ("design-review", "review")
REASONS = ("start", "owner", "design")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _catalog():
    from . import model_catalog
    return model_catalog


def check_tier(tier, what="--tier", tiers=None):
    """An owner tier: an integer from 0 (05Q: tiers are non-negative ordered
    integers) to the highest tier the catalog places a pair at; `tiers` are
    the instance's placed tiers (its overlay included), else the release's."""
    tiers = sorted(tiers) if tiers is not None else _catalog().placed_tiers()
    if not tiers:
        _refuse(f"{what} {tier!r} cannot be checked: the model catalog places no model at any tier")
    top = max(tiers)
    if type(tier) is not int or not 0 <= tier <= top:
        _refuse(f"{what} {tier!r} is not a cost tier; name a tier from 0 to {top} (the model catalog places pairs "
                f"at {', '.join(str(one) for one in tiers)}), e.g. {what} {tiers[0]}")
    return tier


def instance_tiers(destination):
    """05Q: the tiers an instance's catalog (its overlay included) places
    pairs at, for checking an owner `--tier`; the release's when the
    instance or its overlay cannot be read (the read refusal is pool check's)."""
    model_catalog = _catalog()
    try:
        return model_catalog.placed_tiers(model_catalog.for_instance(destination))
    except model_catalog.CatalogRefusal:
        return None


def facts(store):
    """05Q: what the active pool generation froze of its model catalog
    (`model_catalog.frozen`): the tier scale's version, the start tier, the
    placed tiers and the instance's paths. A generation activated before
    05Q froze none: its tiers are the rc.9 scale (version 1), start 1."""
    from . import scheduler
    held = scheduler.active_pool_document(store).get("catalog") if store is not None else None
    if type(held) is dict:
        return held
    return {"version": _catalog().LEGACY_VERSION, "start_tier": DEFAULT_TIER, "tiers": list(_catalog().LEGACY_TIERS),
            "instance": None, "overlay": None}


def recording_scale(store):
    """05Q (review r2): the tier scale an owner or design tier is checked
    against and recorded under: the active pool generation's frozen one (no
    catalog file is read); only a store with no pool at all yet reads the
    release catalog (never inside a reservation)."""
    from . import scheduler
    if store is not None and scheduler.active_generation(store):
        return facts(store)
    model_catalog = _catalog()
    return {"version": model_catalog.version(), "start_tier": model_catalog.start_tier(),
            "tiers": model_catalog.placed_tiers(), "instance": None, "overlay": None}


def current(store, record):
    """05Q (review r2): whether a tier record means anything now: it was
    recorded under the tier scale in force (`recording_scale`: the active
    generation's). An owner tier, a design tier, a review round or an
    of another catalog version is obsolete and
    ignored, never compared."""
    return record is not None and version_of(record) == recording_scale(store)["version"]


def frozen_catalog(store):
    """05Q: whether the active pool generation froze its catalog facts."""
    from . import scheduler
    return type(scheduler.active_pool_document(store).get("catalog")) is dict


def version_of(record):
    """05Q: the tier scale a tier record was written under (rc.9's when it
    names none)."""
    held = record.get("catalog_version") if type(record) is dict else None
    return held if type(held) is int else _catalog().LEGACY_VERSION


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

_SCALE = ("version", "start_tier", "tiers")


def owner_scale(store, destination, *, rerun="rerun this command", configured=None):
    """05Q (review r3): THE ONE SCALE an owner `--tier` is validated against
    and recorded under, decided before the command mutates anything. It is
    the instance's catalog (release plus overlay); an active pool generation
    that froze exactly that scale is the ordinary case.

    Review r4, decision (a): A STALE ACTIVE GENERATION IS NOT AN ACCEPTANCE
    GATE (DESIGN JR-2: an owner request is accepted while the Scheduler is
    stopped). `configured` reads and VALIDATES the instance's configured
    pool, the one the next start activates (`tools.pool.configured_scale`):
    when `pool refresh` has already re-derived it for this catalog and it is
    AHEAD of the active generation (R2: whatever changed -- the tier list or
    one model's tier), the tier
    is accepted against that scale and recorded with `awaits_generation`,
    and every reservation of the Job's Runs is held (DECISION, restart the
    stack) until that generation is active -- dispatch is deferred, the
    tier is never applied on the stale scale and never dropped. Only a
    configuration not yet refreshed refuses, with the one command that
    refreshes it; no restart is needed before the rerun."""
    import os
    from . import scheduler
    model_catalog = _catalog()
    try:
        want = model_catalog.frozen(model_catalog.for_instance(destination), destination)
    except model_catalog.CatalogRefusal as refusal:
        _refuse(str(refusal))
    active = scheduler.active_generation(store) if store is not None else None
    if not active:
        # Nothing was ever activated: no Run can be dispatched before the
        # first start, which activates the configured pool (or refuses it).
        return want
    held = scheduler.active_pool_document(store).get("catalog")
    same = type(held) is dict and all(held.get(key) == want[key] for key in _SCALE)
    pending = configured() if configured is not None else None
    # Owner ruling R2 (2026-12-16, review r5): THE SCALE'S IDENTITY IS THE
    # CONFIGURED POOL GENERATION, never the tier list alone. Moving a model
    # between tiers that both stay placed (Sonnet 1 -> 3) leaves version,
    # start tier and tier list as they were and still changes what a tier
    # means, and it changes the pool document, so the configured generation
    # moves on. The active scale is therefore returned only when the
    # configured pool IS the active generation; a configured pool ahead of it
    # takes the refresh validation and the dispatch hold; one not yet
    # re-derived refuses with the refresh command.
    if pending is None:
        # No configured pool to ask (the instance configures no worker, or
        # the caller holds no instance): only the frozen facts can be compared.
        if same:
            return held
        stale = "the configured pool has not been re-derived for it"
    elif not pending["refreshed"]:
        stale = (f"the configured pool has not been re-derived for it (it names pool generation {pending['configured']} "
                 f"and this runtime and model catalog mint generation {pending['generation']}: a model's tier, a worker "
                 f"or the runtime changed since)")
    elif pending["generation"] == active["generation"] and same:
        return held
    elif pending["generation"] > active["generation"] and all(pending["catalog"].get(key) == want[key] for key in _SCALE):
        return dict(pending["catalog"], awaits_generation=pending["generation"], active_generation=active["generation"])
    else:
        stale = "the configured pool does not carry it"
    was = (f"model catalog v{held.get('version')} (tiers {', '.join(str(one) for one in held.get('tiers') or [])}; start "
           f"{held.get('start_tier')})" if type(held) is dict else
           f"a build before model catalog versions (rc.9's catalog v{model_catalog.LEGACY_VERSION})")
    selector = os.path.join(str(destination), model_catalog.INSTANCE_FILE)
    _refuse(f"--tier cannot be recorded yet: the active pool generation was activated under {was}, and this instance's "
            f"model catalog is now v{want['version']} (tiers {', '.join(str(one) for one in want['tiers'])}; start "
            f"{want['start_tier']}); {stale} (active generation "
            f"{active['generation']}), so there is no scale to record the tier under. Run {model_catalog.instance_line(['pool', 'refresh'], selector)}, then {rerun}; the "
            f"stack need not be running, and the tier applies from the next start, which activates the refreshed pool")


def owner_receipt(store, work_id, request_id):
    """05Q (review r4): the owner-tier record this REQUEST already
    committed for this Job, or None. Read before any check of the current
    catalog, so a completed request replays whatever the overlay says now."""
    record = store.operation_record(f"{KIND_JOB}:{work_id}:{request_id}") if store is not None else None
    if record is None or record["state"] != "committed" or record["result"] is None:
        return None
    return json.loads(record["result"]) if isinstance(record["result"], str) else record["result"]


def replayed_owner_tier(store, *, work_id, tier, request_id, origin):
    """The original record of a completed `--tier` request, or None for a
    request not yet recorded. THE ORIGINAL TIER IS KEPT: nothing of today's
    catalog is consulted, and the same request id with another tier (or
    from another command) refuses, changing nothing."""
    held = owner_receipt(store, work_id, request_id)
    if held is None:
        return None
    if held.get("tier") != tier or held.get("origin") != origin:
        _refuse(f"request id {request_id} already recorded --tier {held.get('tier')} for this Job with {held.get('origin')}"
                f"; the same id with different arguments refuses. Repeat it with --tier {held.get('tier')} to replay the "
                f"original result, or use a fresh --request-id (e.g. \"$(uuidgen)\") to name another tier")
    return held


# Owner ruling 2026-12-16 (review r6): ONE REQUEST ID, ONE COMPLETE REQUEST.
# What a request id asks -- the command and every argument, `--tier` and
# `--fit` present or absent -- is bound by the Authority
# (`Authority.bind_owner_request`, `tools/owner_request.py`) before anything
# is journalled here. These records are DERIVED from that binding: written
# after it in one act, and completed from it by an exact retry.


def _committed(store, identity):
    record = store.operation_record(identity) if store is not None else None
    if record is None or record["state"] != "committed" or record["result"] is None:
        return None
    return json.loads(record["result"]) if isinstance(record["result"], str) else record["result"]


def fit_receipt(store, work_id, request_id):
    return _committed(store, f"{KIND_FIT}:{work_id}:{request_id}")


def requested(store, request_id):
    """The owner tier and kind records journalled under ONE REQUEST ID, for
    whatever Job and by whatever command (`tier`, `fit`; None each). A build
    before request bindings journalled nothing else of a `--tier`/`--fit`
    request, so this is how such a request is recognised."""
    if store is None:
        return {"tier": None, "fit": None}
    return {name: next((one for one in _records(store, kind, None) if one.get("request_id") == request_id), None)
            for name, kind in (("tier", KIND_JOB), ("fit", KIND_FIT))}


def record_asked(store, held):
    """The tier and kind records of a bound request (`held`: work_id,
    request_id, origin, tier, fit and the scale facts proved when it was
    bound), IN ONE ACT (so a request never shows half of what it asked), or
    their replay. The tier was validated against its scale before the
    request was bound; nothing current is consulted here. Returns
    `(tier record, fit record)`."""
    work_id, request_id, origin = held["work_id"], held["request_id"], held["origin"]
    tier = owner_receipt(store, work_id, request_id) if held.get("tier") is not None else None
    fit = fit_receipt(store, work_id, request_id) if held.get("fit") is not None else None
    want_tier, want_fit = held.get("tier") is not None and tier is None, held.get("fit") is not None and fit is None
    fit_identity, fit_operands = f"{KIND_FIT}:{work_id}:{request_id}", {"work_id": work_id, "fit": held.get("fit"), "origin": origin}
    fit_result = {"schema": SCHEMA, "kind": KIND_FIT, "job_id": None, "work_id": work_id, "fit": held.get("fit"),
                  "origin": origin, "request_id": request_id, "recorded_at": store._now()}
    if want_tier:
        tier_result = {"schema": SCHEMA, "kind": KIND_JOB, "job_id": None, "work_id": work_id, "tier": held["tier"],
                       "origin": origin, "request_id": request_id, "catalog_version": held.get("catalog_version"),
                       **({"awaits_generation": held["awaits_generation"]} if held.get("awaits_generation") else {}),
                       "recorded_at": store._now()}

        def both(connection):
            if want_fit:
                store.journal_within(connection, fit_identity, KIND_FIT, job_signature(KIND_FIT, fit_operands), fit_result)
            return tier_result
        tier = store.transact(f"{KIND_JOB}:{work_id}:{request_id}", KIND_JOB,
                              job_signature(KIND_JOB, {"work_id": work_id, "tier": held["tier"], "origin": origin}), both)
        fit = fit_result if want_fit else fit
    elif want_fit:
        fit = _journal(store, fit_identity, KIND_FIT, fit_operands, fit_result)
    return tier, fit


def record_owner_tier(store, *, work_id, tier, request_id, origin, scale=None):
    """Journal the owner's starting tier for a Job; it applies to the Job's
    next Run (`job schedule`, `job replace-run`). `scale`: the one scale the
    command already validated against (`owner_scale`). Review r4: a request
    already recorded replays its original record before anything is checked
    against the current scale."""
    held = replayed_owner_tier(store, work_id=work_id, tier=tier, request_id=request_id, origin=origin)
    if held is not None:
        return held
    scale = scale or recording_scale(store)
    check_tier(tier, tiers=scale["tiers"])
    return _journal(store, f"{KIND_JOB}:{work_id}:{request_id}", KIND_JOB,
                    {"work_id": work_id, "tier": tier, "origin": origin},
                    {"schema": SCHEMA, "kind": KIND_JOB, "job_id": None, "work_id": work_id, "tier": tier,
                     "origin": origin, "request_id": request_id, "catalog_version": scale["version"],
                     # Review r4 (a): recorded for a refreshed pool the store
                     # has not activated yet; reservations wait for it.
                     **({"awaits_generation": scale["awaits_generation"]} if scale.get("awaits_generation") else {}),
                     "recorded_at": store._now()})


def awaited(store, work_id):
    """05Q (review r4, decision (a)): the Job's latest owner tier when it
    was recorded for a pool generation this store has NOT ACTIVATED yet,
    else None. While it waits no Run of the Job reserves a worker: the tier
    must not be applied on the stale scale, nor silently ignored."""
    from . import scheduler
    held = _work_records(store, KIND_JOB, work_id) if work_id else []
    if not held or type(held[-1].get("awaits_generation")) is not int:
        return None
    active = scheduler.active_generation(store)
    if active and active["generation"] >= held[-1]["awaits_generation"]:
        return None
    return dict(held[-1], active_generation=active["generation"] if active else None)


def owner_tier(store, work_id):
    """The Job's latest owner tier, or None. 05Q (review r2): one recorded
    under another catalog version is an obsolete override and is ignored."""
    if not work_id:
        return None
    version = recording_scale(store)["version"]
    # Every selection filters the Job's whole override history (review r3):
    # the latest record OF THE SCALE IN FORCE, whatever was recorded since.
    held = [one for one in _work_records(store, KIND_JOB, work_id) if version_of(one) == version]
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
    receipt = (state or {}).get("receipt") or {}
    assignment = receipt.get("assignment") or {}
    # 05Q (review r2): a design tier approved under another catalog version
    # is obsolete and ignored.
    if type(assignment.get("tier")) is int and current(store, {"catalog_version": receipt.get("tier_catalog_version")}):
        return assignment["tier"], assignment.get("tier_reason") or "design proposal"
    return None


def instance_start(store):
    """05Q (owner 2026-12-16): the tier a Run starts at when its Job names
    none: the start tier frozen in the active pool generation (the catalog's
    everyday tier, or the instance overlay's own). No catalog file is read
    inside a reservation."""
    held = facts(store)
    return held["start_tier"], "the instance's start tier (model catalog v" + str(held["version"]) + ")"


def start_of(store, work_id, job_id):
    """A new Run's starting tier: the owner's, else its design's, else the
    instance's start tier (05Q; formerly 1)."""
    owner = owner_tier(store, work_id)
    if owner is not None:
        return {"tier": owner["tier"], "reason": "owner", "detail": "owner --tier (" + owner["origin"] + ")"}
    designed = design_tier(store, job_id)
    if designed is not None:
        return {"tier": designed[0], "reason": "design", "detail": designed[1]}
    tier, why = instance_start(store)
    return {"tier": tier, "reason": "start", "detail": why}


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


def authorized(records):
    """06K review r3 (owner ruling 2026-12-17): the Run tier records that
    AUTHORIZE a tier -- its start (the owner's --tier, the approved design's,
    or the instance start tier) and a design tier. An automatic `escalation`
    record written by an earlier build is history, never authority: it is
    shown in the Run's history and never read as its tier."""
    return [one for one in records if one.get("reason") != "escalation"]


def tiered(store, job_id):
    return bool(run_records(store, job_id))


def compat_records(store, job_id):
    """05Q (review r3): the attempts of this Run tier selection was not
    applied to (no eligible worker of their phase ran a catalogued model)."""
    return _records(store, KIND_COMPAT, job_id)


def _catalogued(pool, eligible):
    return any(((pool.get(w["worker_id"]) or {}).get("identity") or {}).get("family") for w in eligible)


def _compat_record(store, assignment_id):
    record = store.operation_record(f"{KIND_COMPAT}:{assignment_id}")
    if record is None or record["state"] != "committed" or record["result"] is None:
        return None
    return json.loads(record["result"]) if isinstance(record["result"], str) else record["result"]


def _entering(store, stage):
    """05Q (review r4): whether this attempt ENTERS tiering: the previous
    attempt of its phase was one tier selection was not applied to
    (`attempt.untiered`). Its role was bound when nothing could be tiered,
    so that binding is no tier choice and must not stay sticky -- a worker
    the overlay has since placed below the Run's tier would otherwise keep
    the role."""
    rows = [row for row in _run_allocations(store, stage["job_id"], (stage["kind"],))
            if row["assignment_id"] != stage.get("attempt_id")]
    return bool(rows) and _compat_record(store, rows[-1]["assignment_id"]) is not None


def _compat(pool, eligible):
    return {"compat": True, "tier": None, "chosen": None, "known": [], "retier": False,
            "reason": "untiered", "allowed": {w["worker_id"] for w in eligible}, "pending": [],
            "unknown": sorted(w["worker_id"] for w in eligible)}


def _no_progress(store, job_id):
    """{implementation attempt id: why} for rounds whose findings repeated."""
    version = facts(store)["version"]
    return {one["attempt_id"]: f"attempt {one['attempt_id']}'s review repeated the previous round's findings "
                               f"({one['findings_digest']})"
            for one in _records(store, KIND_ROUND, job_id) if one.get("repeats") and version_of(one) == version}


def streak(store, stage, since_episode):
    """`(count, why)`: the trailing no-progress attempts of this stage among
    its ended episodes numbered `since_episode` and later. Shown, never acted
    on: only the owner moves a Run's tier."""
    from . import documents, episodes
    failed = tuple(documents.REPLACEABLE_ENDINGS) + tuple(documents.EXCLUSION_ENDINGS)
    marks = _no_progress(store, stage["job_id"])
    count, why = 0, []
    replacing = False
    for one in episodes.episodes_of(store, stage["stage_id"]):
        # Job 05K (DESIGN section 9; review r4 F1): a discarded resume is not
        # an attempt at the work, and the fresh successor that replaces it
        # in the same round is not a further one: the discard neither grows
        # nor resets the streak, and its successor never grows it (a
        # successor that produced a candidate is progress and resets it,
        # like any other attempt).
        successor, replacing = replacing, one["ended_state"] in documents.RESUME_ENDINGS
        # 06K: a live attempt whose review repeated counts too -- the Run is
        # held on its allowance at exactly that verdict, so it never ends.
        if one["episode"] < since_episode or (one["ended_state"] is None and one["attempt_id"] not in marks):
            continue
        if replacing or (successor and (one["attempt_id"] in marks or one["ended_state"] in failed)):
            continue
        if one["attempt_id"] in marks:
            count, why = count + 1, why + [marks[one["attempt_id"]]]
        elif one["ended_state"] in failed:
            count, why = count + 1, why + [f"attempt {one['attempt_id']} ended without a candidate ({one['ended_state']})"]
        else:
            count, why = 0, []
    return count, why


def _nearest(want, known, lower=True):
    """The tier present nearest `want`: itself, else (only when `lower`: the
    Job asked for its tier) the nearest lower; None when none qualifies (05Q:
    never below an unasked start tier). NEVER A HIGHER TIER (owner ruling
    2026-12-17): a tier above the Run's is the owner's nomination."""
    if want in known:
        return want
    below = [tier for tier in known if tier < want]
    return max(below) if lower and below else None


def implementation_plan(store, stage, eligible, pool):
    """The tier a fresh design/implementation attempt of this Run uses.

    None when the Run is untiered (it reserved a worker before 05C) or no
    eligible worker has a known tier. Otherwise: `tier` (the Run's tier after
    this attempt), `chosen` (the tier this attempt uses), `allowed` (worker ids
    of that tier) and `pending` (the Run records the reservation journals).
    A read.
    """
    job_id = stage["job_id"]
    known = sorted({tier for tier in (worker_tier(pool.get(w["worker_id"])) for w in eligible) if tier is not None})
    records = authorized(run_records(store, job_id))
    # A Run that reserved a worker before 05C keeps its frozen untiered meaning.
    # (One whose earlier attempts journalled `attempt.untiered` is not
    # legacy: each of its phases decides again -- review r3.)
    legacy = (not records and not compat_records(store, job_id)
              and any(row["assignment_id"] != stage.get("attempt_id")
                      for row in _run_allocations(store, job_id, PRODUCER_KINDS + REVIEW_KINDS)))
    if legacy or not eligible:
        return None
    waiting = awaited(store, stage.get("work_id"))
    if waiting is not None:
        # Review r4 (a): DISPATCH IS DEFERRED until the refreshed pool the
        # owner's tier was recorded for is the active one.
        return {"tier": waiting["tier"], "chosen": None, "known": known, "retier": True,
                "reason": "owner", "allowed": set(), "pending": [], "awaits": waiting}
    if not known:
        # A pool generation activated before 05Q froze no catalog (its
        # identities name no level): untiered, as it was.
        if not frozen_catalog(store):
            return None
        # A PHASE in which no eligible worker runs a model the catalog knows
        # has nothing to tier by (05C's meaning; `pool add-worker` refuses
        # such a model). Review r3: decided per eligible phase, journalled
        # for the attempt, and shown as "untiered: tier selection not
        # applied" with the overlay fix -- never silent.
        if not _catalogued(pool, eligible):
            return _compat(pool, eligible)
        # 05Q (review r1, r2): an untiered or unknown worker is never picked
        # for a fresh or tiered Run, so a pool with nothing else holds
        # DECISION naming each placement -- also when SOME of its workers
        # are unknown to the catalog (r2: one unknown identity no longer
        # lets the Run through untiered).
        held = [(w["worker_id"], (pool.get(w["worker_id"]) or {}).get("identity") or {}) for w in eligible]
        return {"tier": None, "chosen": None, "known": [], "retier": True, "reason": "start",
                "allowed": set(), "pending": [],
                "untiered": sorted({(one["model"], one.get("vendor"), one.get("family")) for _, one in held if one.get("family")}),
                "unknown": sorted(worker_id for worker_id, one in held if not one.get("family"))}
    pending, version = [], facts(store)["version"]
    if records and version_of(records[-1]) != version:
        # 05Q: the Run's tiers were recorded under another tier scale; they
        # mean nothing on this one, so it restarts at its start tier.
        start = start_of(store, stage.get("work_id"), job_id)
        start["detail"] += f"; model catalog v{version} replaced v{version_of(records[-1])}, so the Run restarts here"
        tier, since, records = start["tier"], stage.get("episode") or 1, []
        pending.append(start)
    elif records:
        # Review r3: only this scale's records speak for the Run (an owner
        # or design start of an earlier catalog version asked for nothing
        # on this one).
        records = [one for one in records if version_of(one) == version]
        last = records[-1]
        tier, since = last["tier"], (last["since_episode"] if last.get("stage_id") == stage["stage_id"] else 1)
    else:
        start = start_of(store, stage.get("work_id"), job_id)
        tier, since = start["tier"], stage.get("episode") or 1
        pending.append(dict(start))
    # Review r4: an attempt entering tiering after an untiered one of its
    # phase is a FRESH selection, whatever the role is bound to.
    retier = (bool(pending) and bool(run_records(store, job_id))) or _entering(store, stage)
    if (stage["kind"] == "implementation" and owner_tier(store, stage.get("work_id")) is None
            and not any(one["reason"] == "design" for one in records + pending)):
        designed = design_tier(store, job_id)
        if designed is not None:
            retier = retier or (bool(records) and designed[0] != tier)
            tier = designed[0]
            pending.append({"tier": tier, "reason": "design", "detail": designed[1]})
    # 05Q: a tier below the Run's is used only when the Job asked for its
    # tier (owner --tier or an approved design); an instance asks for lower
    # tiers by setting a lower start tier.
    asked = any(one["reason"] in ("owner", "design") for one in records + pending)
    # 05Q (owner 2026-12-16): TIER 0 IS RESERVED. A tier-0 worker is a
    # candidate only for a Run whose own tier is 0 (its Job, its design or
    # the instance's start tier asked for it), never as the nearest lower.
    usable = [one for one in known if one != 0 or tier == 0]
    chosen = _nearest(tier, usable, lower=asked)
    if chosen is None:
        return {"tier": tier, "chosen": None, "known": known, "retier": True,
                "reason": pending[-1]["reason"] if pending else records[-1]["reason"], "allowed": set(),
                "pending": pending, "start_floor": tier}
    reason = pending[-1]["reason"] if pending else (records[-1]["reason"] if records else "start")
    return {"tier": tier, "chosen": chosen, "known": known, "retier": retier,
            "reason": reason, "asked": asked,
            "allowed": {w["worker_id"] for w in eligible if worker_tier(pool.get(w["worker_id"])) == chosen},
            "pending": pending}


def review_floor(store, stage):
    """`(floor, why)`: the tier a fresh review of a tiered Run must meet, or
    None when the Run is untiered. The reviewed attempt's tier; 05Q (review
    r2): in a generation that froze its catalog, an attempt whose tier was
    recorded under ANOTHER catalog version (or that has none) is never
    compared -- the floor is then the instance's start tier, so an untiered,
    unknown or (unasked) tier-0 reviewer is not picked for it either."""
    if stage["kind"] not in REVIEW_KINDS or not tiered(store, stage["job_id"]):
        return None
    rows = _run_allocations(store, stage["job_id"], PRODUCER_KINDS)
    if not rows:
        return None
    held = attempt_record(store, rows[-1]["assignment_id"])
    scale = facts(store)
    if frozen_catalog(store) and held is not None and not current(store, held):
        return scale["start_tier"], {"recorded": version_of(held), "scale": scale["version"]}
    tier = _allocation_tier(store, rows[-1])
    if tier is None and frozen_catalog(store):
        return scale["start_tier"], {"recorded": None, "scale": scale["version"]}
    return (tier, None) if tier is not None else None


def narrow(store, stage, eligible, *, fresh=False):
    """`(eligible, tiering)`: the candidates SCH-3c leaves and what decided it.

    Implementation: a first assignment or a re-tiering narrows to the chosen
    tier (`rebind` when re-tiering); a bound worker otherwise keeps the role
    (stickiness), whatever its tier. Review: candidates of at least the floor;
    a bound reviewer below it is re-picked (`rebind`). `tiering` is None when
    tiers do not apply to this stage. `fresh` (review r3): the candidates a
    NEW choice may take, the role's current binding set aside -- what a
    reassignment's target must be among.
    """
    from .scheduler import role_assignment
    pool = _pool(store)
    binding = None if fresh else role_assignment(store, stage["job_id"], stage["kind"])
    held = lambda rows: binding is not None and any(
        all(w[key] == binding[key] for key in ("worker_id", "participant", "canonical_principal")) for w in rows)
    if stage["kind"] in PRODUCER_KINDS:
        plan = implementation_plan(store, stage, eligible, pool)
        if plan is None:
            return eligible, None
        plan["catalog"] = facts(store)
        if plan.get("compat"):
            return eligible, dict(plan, sticky=binding is not None, rebind=False)
        # 05Q (review r2): a bound worker stays (stickiness) only while it
        # could be picked at all: in a generation that froze its catalog, an
        # untiered worker, or a tier-0 one for a Run whose tier is not 0, is
        # re-picked like any other.
        bound = worker_tier(pool.get(binding["worker_id"])) if binding is not None else None
        pickable = not frozen_catalog(store) or (bound is not None and (bound != 0 or plan["tier"] == 0))
        # 06K review r2: and never above the Run's authorized tier (owner ruling
        # 2026-12-17: tiers above it only by nomination). A binding inherited from
        # a build that escalated or took a higher tier is dropped here, on every
        # reservation, and the role is re-picked at the authorized tier (or waits).
        pickable = pickable and (bound is None or plan["tier"] is None or bound <= plan["tier"])
        if binding is not None and not plan["retier"] and pickable:
            return eligible, dict(plan, sticky=True, rebind=False)
        return [w for w in eligible if w["worker_id"] in plan["allowed"]], dict(plan, sticky=False, rebind=binding is not None)
    floored = review_floor(store, stage)
    if floored is None:
        # Review r3: the review of a Run whose producer phase was untiered
        # (`attempt.untiered`) decides for ITS OWN eligible workers: with no
        # catalogued reviewer tier selection is not applied to it either
        # (journalled); with one, it is a fresh tier choice at the instance's
        # start tier, so an untiered Haiku, an unknown worker or an unasked
        # tier 0 is never picked on the strength of the producer's phase.
        if (stage["kind"] not in REVIEW_KINDS or not eligible or not frozen_catalog(store)
                or tiered(store, stage["job_id"]) or not compat_records(store, stage["job_id"])):
            return eligible, None
        if not _catalogued(pool, eligible):
            return eligible, dict(_compat(pool, eligible), catalog=facts(store), rebind=False)
        scale = facts(store)
        floored = scale["start_tier"], {"recorded": None, "scale": scale["version"]}
    floor, other_scale = floored
    # 05Q: tier 0 is a tier; an untiered reviewer meets no floor.
    narrowed = [w for w in eligible if (worker_tier(pool.get(w["worker_id"])) is not None
                                        and worker_tier(pool.get(w["worker_id"])) >= floor)]
    return narrowed, {"floor": floor, "rebind": held(eligible) and not held(narrowed), "catalog": facts(store),
                      **({"other_scale": other_scale} if other_scale else {}),
                      "present": sorted({t for t in (worker_tier(pool.get(w["worker_id"])) for w in eligible) if t is not None})}


def fresh_choice(store, stage, eligible):
    """05Q (review r3): the worker ids, among this stage's hard-eligible
    workers, that the NEXT RESERVATION WOULD KEEP if the role were bound to
    them: what recovery may recommend and a reassignment may bind. An
    untiered or unknown worker, the reserved tier 0 for a Run whose tier is
    not 0, a worker off the tier a re-tiering reservation will choose (r4)
    and a reviewer below the floor are re-picked by the reservation, so
    they are not offered. None: tiers do not apply (any may)."""
    if stage["kind"] in PRODUCER_KINDS:
        pool = _pool(store)
        plan = implementation_plan(store, stage, eligible, pool)
        if plan is None or not frozen_catalog(store):
            return None
        if plan.get("compat"):
            return set(plan["allowed"])
        if plan["chosen"] is None:
            return set()
        if plan["retier"]:
            # Review r4: the next reservation RE-TIERS (a restart on a new
            # scale, a design tier, entering tiering): it
            # narrows to `allowed` and rebinds whatever the role holds, so
            # only a worker of the tier it will choose is kept.
            return set(plan["allowed"])
        tiers = {w["worker_id"]: worker_tier(pool.get(w["worker_id"])) for w in eligible}
        return {worker_id for worker_id, tier in tiers.items()
                if tier is not None and (tier != 0 or plan["tier"] == 0) and tier <= plan["tier"]}
    narrowed, tiering = narrow(store, stage, eligible, fresh=True)
    return None if tiering is None else {w["worker_id"] for w in narrowed}


def no_choice_fix(store, stage, scale):
    """What ends "no worker of this role qualifies" for a reassignment: the
    restart a Run waiting for its refreshed pool needs (review r4 (a)),
    else the overlay commands."""
    waiting = awaited(store, stage.get("work_id"))
    if waiting is not None:
        return (f"the owner's --tier {waiting['tier']} waits for pool generation {waiting['awaits_generation']}; "
                f"{restart(scale.get('instance'))} so its next start activates it, then reassign")
    return untiered_fix(scale)


def restart(selector):
    """07Z: restarting the stack of the instance `selector` names, as its installed commands (never a `just` line)."""
    lacking = "this pool generation froze no instance path"
    return ("restart the stack (" + _catalog().instance_line(["instance", "stop"], selector, lacking=lacking) + ", then "
            + _catalog().instance_line(["instance", "start"], selector, lacking=lacking) + ")")


def untiered_fix(scale):
    """The overlay commands that end "tier selection not applied"."""
    model_catalog = _catalog()
    selector, lacking = scale.get("instance"), "this pool generation froze no instance path"
    overlay = model_catalog.overlay_place(overlay=scale.get("overlay"))
    return (f"run {model_catalog.instance_line(['pool', 'check'], selector, lacking=lacking)}, which prints the overlay "
            f"entry for each worker whose model the catalog does not know; add those entries to {overlay}; then run "
            f"{model_catalog.instance_line(['pool', 'refresh'], selector, lacking=lacking)} and restart the stack")


def empty_cause(stage, tiering, lane, profiles):
    """05B's DECISION cause and advice when no reviewer meets the floor, or
    (05Q, 06K) no implementation worker is at the Run's tier, or
    every eligible worker's model@level is untiered. Each fix is a runnable
    command for this instance (its frozen paths), or says none exists."""
    frozen = tiering.get("catalog") or {}
    lacking = "this pool generation froze no instance path"
    overlay = _catalog().overlay_place(overlay=frozen.get("overlay"))
    refresh = _catalog().instance_line(["pool", "refresh"], frozen.get("instance"), lacking=lacking)
    if tiering.get("awaits") is not None:
        held = tiering["awaits"]
        return (f"the owner's --tier {held['tier']} ({held['origin']}) was recorded for pool generation "
                f"{held['awaits_generation']}, the refreshed pool of model catalog v{version_of(held)}, and this store's "
                f"active pool generation is {held['active_generation']}; no worker is reserved on the stale pool, so the "
                f"tier is neither applied on the old scale nor dropped",
                f"{restart(frozen.get('instance'))}: its next start "
                f"activates pool generation {held['awaits_generation']} and this Run is admitted at tier {held['tier']} "
                f"(if start refuses a configuration that has moved on, run {refresh} first); or cancel")
    if tiering.get("untiered") is not None:
        import json
        # 06D: a worker naming no level (model@unknown) is placed by no entry;
        # it is composed again with its level, which pool check prints.
        unleveled = [one[0] for one in tiering["untiered"] if one[0].endswith("@unknown")]
        pairs = ", ".join(one[0] for one in tiering["untiered"])
        entries = ", ".join(json.dumps({"pattern": model, "vendor": vendor, "family": family,
                                        "tier": frozen.get("start_tier", DEFAULT_TIER), "fitted_for": []})
                            for model, vendor, family in tiering["untiered"] if model not in unleveled)
        check = _catalog().instance_line(["pool", "check"], frozen.get("instance"), lacking=lacking)
        unknown = tiering.get("unknown") or []
        cause = (f"no {lane} worker carrying its frozen profile ({profiles}) has a cost tier, and an untiered or unknown "
                 f"worker is never picked"
                 + (f": the model catalog places {pairs} at no tier" if pairs else "")
                 + (("; " if pairs else ": ") + "the catalog does not know the model of worker"
                    + ("s " if len(unknown) > 1 else " ") + ", ".join(unknown) if unknown else ""))
        fixes = []
        if unleveled:
            fixes.append(f"run {check}, which prints the command composing each of {', '.join(unleveled)} again with its "
                         f"--reasoning-level")
        if entries:
            fixes.append(f"place each pair at the tier you choose in {overlay} (create it if absent, with \"schema\": "
                         f"\"{_catalog().SCHEMA}\"): add {entries} to its \"models\", then run {refresh}")
        if unknown:
            fixes.append(f"run {check}, which prints the overlay entry that gives each unknown model its identity and "
                         f"tier, add those to {overlay}, then run {refresh}")
        return cause, "; or ".join(fixes) + "; or cancel"
    if "floor" not in tiering:
        start = tiering["start_floor"]
        known = tiering.get("known") or []
        present = ", ".join(str(one) for one in known) or "none known"
        higher = [one for one in known if one > start]
        nearest = max([one for one in known if one < start] or higher or [start])
        return (f"the Run's cost tier is {start} and no {lane} worker carrying its frozen profile ({profiles}) is of "
                f"tier {start} (tiers present: {present}); a higher tier is used only when the owner nominates it, a "
                f"lower one only when asked",
                f"add a {lane} worker whose --model and --reasoning-level the model catalog places at tier {start}"
                + (f"; or nominate tier {min(higher)}: cancel this Run, then re-run the Job at that tier" if higher else "")
                + f"; or set \"start_tier\": {nearest} in {overlay} and run {refresh}; or cancel")
    floor = tiering["floor"]
    present = ", ".join(str(one) for one in tiering.get("present") or []) or "none known"
    other = tiering.get("other_scale")
    said = (f"the reviewed attempt ran at cost tier {floor}" if not other else
            (f"the reviewed attempt's tier was recorded under model catalog v{other['recorded']}, which is not compared "
             f"with v{other['scale']} tiers" if other.get("recorded") is not None else "the reviewed attempt has no cost tier")
            + f", so its review starts at the instance's start tier {floor}")
    return (said + f" and no {lane} worker carrying its frozen profile "
            f"({profiles}) is of tier {floor} or higher (tiers present: {present}); an untiered worker is never picked",
            f"add a {lane} worker whose --model and --reasoning-level the model catalog places at tier {floor} or "
            f"higher, or cancel")


def journal(store, connection, stage, selected, tiering, *, rebound=False):
    """Inside the reservation: the Run records this attempt applies, then the
    attempt's own tier and why."""
    if tiering is None:
        return
    job_id = stage["job_id"]
    version = facts(store)["version"]
    if tiering.get("compat"):
        result = {"schema": SCHEMA, "kind": KIND_COMPAT, "job_id": job_id, "work_id": stage.get("work_id"),
                  "stage_id": stage["stage_id"], "stage_kind": stage["kind"], "attempt_id": stage["attempt_id"],
                  "worker_id": selected["worker_id"], "unknown": tiering["unknown"], "catalog_version": version,
                  "basis": "no eligible worker of this phase runs a model the catalog knows",
                  "recorded_at": store._now()}
        store.journal_within(connection, f"{KIND_COMPAT}:{stage['attempt_id']}", KIND_COMPAT,
                             job_signature(KIND_COMPAT, {"attempt_id": stage["attempt_id"],
                                                         "worker_id": selected["worker_id"]}), result)
        return
    if stage["kind"] in PRODUCER_KINDS:
        sequence = len(run_records(store, job_id))
        for entry in tiering["pending"]:
            sequence += 1
            result = {"schema": SCHEMA, "kind": KIND_RUN, "job_id": job_id, "work_id": stage.get("work_id"),
                      "sequence": sequence, "tier": entry["tier"], "reason": entry["reason"], "detail": entry["detail"],
                      "stage_id": stage["stage_id"], "since_episode": stage["episode"],
                      "attempt_id": stage["attempt_id"], "catalog_version": version, "recorded_at": store._now()}
            store.journal_within(connection, f"{KIND_RUN}:{job_id}:{sequence}", KIND_RUN,
                                 job_signature(KIND_RUN, {"job_id": job_id, "sequence": sequence, "tier": entry["tier"],
                                                          "reason": entry["reason"], "attempt_id": stage["attempt_id"]}),
                                 result)
        reason = "sticky" if tiering.get("sticky") else tiering["reason"]
        extra = {"run_tier": tiering["tier"]}
    else:
        reason = "re-picked" if rebound else "review-floor"
        extra = {"floor": tiering["floor"], **({"floor_basis": "start-tier"} if tiering.get("other_scale") else {})}
    worker = _pool(store).get(selected["worker_id"]) or {}
    tier = worker_tier(worker)
    # 05Q: the attempt's frozen model@level, whether the level was configured
    # or is the provider's default (requested, not confirmed by the provider),
    # and the tier scale its tier means something on.
    level = worker.get("reasoning_level") or {}
    result = {"schema": SCHEMA, "kind": KIND_ATTEMPT, "job_id": job_id, "stage_id": stage["stage_id"],
              "stage_kind": stage["kind"], "attempt_id": stage["attempt_id"], "worker_id": selected["worker_id"],
              "tier": tier, "reason": reason, "rebound": bool(rebound), **extra,
              "catalog_version": version, "model": (worker.get("identity") or {}).get("model"),
              "level_basis": level.get("basis"), "recorded_at": store._now()}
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


def attempt_view(store, assignment_id):
    """What one attempt's detail shows of its tier: its tier record, else
    (review r4) that tier selection was NOT APPLIED to it -- an untiered
    attempt is said per attempt, also in a Run whose other phases or
    attempts recorded tiers. None: before 05C, or a legacy Run's."""
    held = attempt_record(store, assignment_id)
    if held is not None:
        return held
    skipped = _compat_record(store, assignment_id)
    if skipped is None:
        return None
    return {"untiered": True, "basis": skipped["basis"], "catalog_version": skipped["catalog_version"]}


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
    # 05Q (review r2): a round of another catalog version is never the
    # round this one is compared with.
    version = facts(store)["version"]
    earlier = [one for one in _records(store, KIND_ROUND, job_id) if version_of(one) == version]
    previous = earlier[-1]["findings_digest"] if earlier else None
    repeats = digest is not None and digest == previous
    return _journal(store, identity, KIND_ROUND, {"job_id": job_id, "verdict_id": verdict_id, "attempt_id": live["attempt_id"]},
                    {"schema": SCHEMA, "kind": KIND_ROUND, "job_id": job_id, "verdict_id": verdict_id,
                     "attempt_id": live["attempt_id"], "findings_digest": digest, "repeats": repeats,
                     "catalog_version": version, "recorded_at": store._now()})


# -- reading it back -------------------------------------------------------------

def summary(store, job_id, work_id=None):
    """The Run's tier for status (start, current, no-progress rounds and the
    owner's nomination commands, history), or None.

    05Q: every tier is read with the catalog version (tier scale) it was
    recorded under: `catalog_version` is the current tier's, `scale` the
    active generation's, and a record without one is rc.9's (version 1).
    Start is of the current scale's records only. `model`
    and `level_basis` are the latest IMPLEMENTATION attempt's frozen
    model@level and whether its level was configured or the provider's
    default; neither is confirmed by the provider."""
    records = run_records(store, job_id)
    # Review r3: a Run tier selection was not applied to says so, with its
    # fix; a legacy Run (no record of either kind) stays silent. Review r4:
    # said ALSO when other phases or attempts of the Run recorded tiers.
    skipped = compat_records(store, job_id)
    untiered = ({"untiered": UNTIERED_TEXT, "reason": skipped[-1]["basis"],
                 "workers": sorted({one for held in skipped for one in held.get("unknown") or []}),
                 "phases": sorted({one["stage_kind"] for one in skipped}),
                 "untiered_attempts": [one["attempt_id"] for one in skipped],
                 "fix": untiered_fix(facts(store))} if skipped else {})
    if not records:
        return dict(untiered, catalog_version=skipped[-1]["catalog_version"]) if skipped else None
    history, records = records, authorized(records) or records
    version = version_of(records[-1])
    segment = []
    for one in reversed(records):
        if version_of(one) != version:
            break
        segment.insert(0, one)
    rows = _run_allocations(store, job_id, ("implementation",))
    held = attempt_record(store, rows[-1]["assignment_id"]) if rows else None
    model = (held or {}).get("model")
    if rows and not model:
        from . import scheduler
        model = (scheduler.worker_identity_of(store, rows[-1]) or {}).get("model")
    return {"start": segment[0]["tier"], "start_reason": segment[0]["reason"], "current": records[-1]["tier"],
            "catalog_version": version, "scale": facts(store)["version"], **untiered,
            **_nomination(store, job_id, work_id, records[-1]),
            **({"model": model} if model else {}),
            **({"level_basis": held["level_basis"]} if model and (held or {}).get("level_basis") else {}),
            "history": [dict({key: one[key] for key in ("sequence", "tier", "reason", "detail", "attempt_id")},
                             catalog_version=version_of(one)) for one in history]}


def nomination_exits(store, *, job_id, work_id, tier, why):
    """Owner ruling 2026-12-17: the owner's exits that run this Job at
    `tier`, structured (`{"label", "command", "text"}`): cancel this Run,
    then re-run the Job at that tier -- the two complete installed commands
    of the shared builder (`worker_lock.leave`), or one exit saying why no
    command can be printed."""
    import uuid
    from . import worker_lock
    request = uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL, f"baton:06K:nominate:{job_id}:{tier}").bytes, version=4)
    leave = worker_lock.leave(worker_lock.selector_of(store), job=work_id, run=job_id, reason=why, request=request, tier=tier)
    if leave is None:
        return [{"label": "nominate", "command": None,
                 "text": f"cancel this Run, then re-run the Job with --tier {tier} ({worker_lock.NO_SELECTOR})"}]
    return [{"label": "cancel", "command": leave["cancel"], "text": "cancel this Run with this command"},
            {"label": "re-run", "command": leave["replace"],
             "text": f"then, once the Run has ended, re-run the Job at cost tier {tier} with this command"}]


def missing_tier_exits(store, stage, tiering, lane):
    """06K review r2: the SEPARATE exits of a Run holding because no worker of
    its tier exists -- never one chained shell action. Either add a worker of
    that tier (no command is printed: which model, level, account and worker
    id is the owner's choice), or cancel this Run and re-run the Job at the
    nearest higher tier present (the owner's nomination; two complete
    commands, run in order), or -- no higher tier placed -- cancel it."""
    from . import worker_lock
    start = tiering["start_floor"]
    higher = [one for one in tiering.get("known") or () if one > start]
    add = {"label": "add-worker", "command": None,
           "text": f"add a {lane} worker whose --model and --reasoning-level the model catalog places at tier {start} "
                   f"(pool add-worker); the Run is then admitted at tier {start}. No command is printed: which model, "
                   f"level, account and worker id is the owner's choice"}
    if higher:
        return [add] + [dict(one, text="or " + one["text"] if one["label"] in ("cancel", "nominate") else one["text"])
                        for one in nomination_exits(store, job_id=stage["job_id"], work_id=stage.get("work_id"),
                                                    tier=min(higher), why=f"no {lane} worker at cost tier {start}; the "
                                                                          f"owner nominates tier {min(higher)}")]
    why = f"no {lane} worker at cost tier {start}"
    leave = worker_lock.leave(worker_lock.selector_of(store), job=stage.get("work_id"), run=stage["job_id"], reason=why,
                              request=worker_lock.request_id("06K", stage["job_id"]))
    return [add, {"label": "cancel", "command": leave["cancel"] if leave else None,
                  "text": "or cancel this Run" + (" with this command" if leave else f" ({worker_lock.NO_SELECTOR})")}]


def _nomination(store, job_id, work_id, last):
    """Owner ruling 2026-12-17: the Run's trailing no-progress rounds and,
    when there are any and the catalog places a higher tier, the owner's
    exits that nominate it. Nothing here moves the tier. Tiers are compared
    on one scale: a Run whose tier was recorded under another catalog
    version restarts at the start tier, so that is what is compared."""
    stage = next((dict(row) for row in read_rows(store._connection, "stages", equal=(("job_id", job_id),))
                  if row["kind"] == "implementation"), None)
    if stage is None:
        return {}
    since = last["since_episode"] if last.get("stage_id") == stage["stage_id"] else 1
    count, _ = streak(store, stage, since)
    scale = facts(store)
    base = last["tier"] if version_of(last) == scale["version"] else scale["start_tier"]
    higher = [one for one in scale["tiers"] if one > base]
    if not count or not higher:
        return {"no_progress_rounds": count}
    tier = min(higher)
    why = f"{count} no-progress round(s) at cost tier {base}; the owner nominates tier {tier}"
    return {"no_progress_rounds": count, "nominated_tier": tier,
            "nominate": nomination_exits(store, job_id=job_id, work_id=work_id, tier=tier, why=why)}


def attempt_text(record):
    """One attempt's tier as the detail views say it."""
    if not record:
        return None
    why = {"start": "the Run's starting tier", "owner": "the owner's --tier", "design": "the approved design's tier",
           "sticky": "the bound worker's tier", "review-floor": "at least the reviewed attempt's tier",
           "re-picked": "re-picked: the bound reviewer was below the reviewed attempt's tier"}.get(record.get("reason"), record.get("reason"))
    return f"Cost tier {record.get('tier')} ({why})"


def message_unknown_tier(worker_id, model):
    return (f"worker {name_value(worker_id)} runs model {name_value(model)}, which has no cost tier in the model catalog, "
            f"so the tier choice never picks it")
