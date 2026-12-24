"""05C-2, 084T (DESIGN SCH-3c): a Job's tier, each stage's tier and provider, and the Run's binding set.

THE TIER MAP (084T; owner rulings 2026-12-21). Per provider, each tier maps to one `model@level` and the identity the
provider reports for it (`pool set-tier`); it is frozen in the pool generation (`facts`, `model_catalog.frozen`) and
read from there, never from the setting. A worker is a provider account in an image: it carries no tier, and the
model catalog places none (`model_catalog`).

THE TIER OF AN ASSIGNMENT. A Job's DEFAULT TIER is the owner's `--tier` (`job.cost-tier`), else the instance's start
tier frozen in the generation. A stage's own `tier` overrides it, up or down, and the stage runs EXACTLY that tier:
no review floor, no nearest-lower fallback, no design-proposed tier, no automatic escalation (owner ruling
2026-12-17: a higher tier is the owner's nomination). The assignment's selection -- provider, tier, `model@level`
and the reported identity -- is the map's entry for its worker's provider at that tier (`model_catalog.
tier_selection`), journalled with the attempt (`attempt.cost-tier`) and delivered in its assignment context; a tier
change never needs another worker.

THE BINDING SET. A stage naming `provider` runs on a worker of that provider; one naming none on the Run's default
worker for its kind. A Run binds one worker per kind and provider it uses (`slot`), and its first dispatch binds the
whole set at once, chosen only among the sets that can run EVERY stage (`binding_sets`, the one feasibility function
the up-front checks call too): each stage's tier has a map entry for its worker's provider; no review's worker is a
producer's worker; the delivery review's provider differs from every producer's. SCH-3b ranks among them. A bound
worker is re-picked only when it is no longer eligible (removed, held, paused, reassigned), and the re-pick keeps
these rules with the other bindings fixed. With no set, the Run holds DECISION naming the stage, its tier and the
providers that lack it, and the fix (`pool set-tier`, `pool add-worker`).

A GENERATION THAT FROZE NO TIER MAP (activated before 084T, or an instance whose map is empty) applies none of this:
each worker runs its own composed selection, as before 084T, until 084B1b makes the map mandatory.

Every decision is a record in the Job store's operations journal, so no table and no schema version changes:

  * `job.cost-tier` -- the OWNER's default tier for a Job (`job create --tier`, `job revise --tier`, `job
    replace-run --tier`), keyed by the Job (Work). The latest one wins.
  * `job.fit` -- a Job's reserved task kind (`--fit`). Inert: nothing reads it but the Job detail.
  * `run.cost-tier` -- one Run's default tier (owner or the instance's start tier), journalled by its first
    tiered reservation. An `escalation` or `design` record written by an earlier build is history, never authority.
  * `run.binding-set` -- the set the Run's first dispatch bound, and each later re-pick.
  * `attempt.cost-tier` -- each attempt's tier, why, and the selection it runs.
  * `run.review-round` -- one per changes-requested verdict of a tiered Run: the reviewed producer attempt and
    whether its findings repeat the previous round's (same findings content digest). Shown, never acted on.
"""

import itertools
import json
import re

from ..contracts import ContractRefusal
from ..contracts.errors import name_value
from ..records import read_rows
from .store import job_signature
from . import stage_roles

KIND_JOB = "job.cost-tier"
KIND_FIT = "job.fit"
KIND_RUN = "run.cost-tier"
KIND_ATTEMPT = "attempt.cost-tier"
KIND_ROUND = "run.review-round"
KIND_SET = "run.binding-set"
# 05Q: an attempt an earlier build journalled as one tier selection was not applied to. No longer written (084T: the
# catalog tiers nothing); read so an older Run's history still says it.
KIND_COMPAT = "attempt.untiered"
UNTIERED_TEXT = "untiered: tier selection not applied"
SCHEMA = "baton.v12.cost-tier/1"
DEFAULT_TIER = 1  # the start tier of a generation that froze none (05Q: see `facts`)
# 084C1: NOTHING HERE READS THESE. Which stage produces, reviews or delivers is the frozen stage lookup's answer for
# the Job (`_is`, `scheduler.stage_keys`); the two built-in key lists stay only as `test_stage_lookup`'s comparison
# (084B2a's file) until that test stops naming them.
PRODUCER_KINDS = ("design", "implementation")
REVIEW_KINDS = ("design-review", "review")
REASONS = ("start", "owner", "stage")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def _is(store, stage, question):
    """084C1: QUESTION (a `stage_roles` predicate) asked of STAGE's frozen record."""
    from .scheduler import stage_record
    return question(stage_record(store, stage))


def _keys(store, job_id, *questions):
    from .scheduler import stage_keys
    return stage_keys(store, job_id, *questions)


def _delivering_key(store, job_id):
    """084C1: the key of the Job's delivering producer (`stage_roles.delivering`), or None."""
    found = stage_roles.delivering(stage_roles.job_stages(store, job_id))
    return None if found is None else found["key"]


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _catalog():
    from . import model_catalog
    return model_catalog


def check_tier(tier, what="--tier", tiers=None, instance=None):
    """An owner tier: a non-negative integer (05Q). 084T: when the tier map in force serves tiers (`tiers`), one of
    them -- a Job whose default tier no provider serves could run only the stages naming their own; with no map yet,
    any (the up-front checks and `pool check` judge it against the map). The refusal carries the `pool set-tier` that
    maps the tier as an exit, on INSTANCE (the scale's `instance`) when known."""
    if type(tier) is not int or tier < 0:
        _refuse(f"{what} {tier!r} is not a cost tier; name a non-negative integer, e.g. {what} 1")
    tiers = sorted(tiers or [])
    if tiers and tier not in tiers:
        from .. import command_line, exits
        words = _catalog().set_tier_argv(tier=tier, selector=instance or "<instance>")
        raise exits.refusal("refused", "precondition", (
            f"{what} {tier} is a tier no provider's tier map entry serves (the tier map serves "
            f"{', '.join(str(one) for one in tiers)}); name one of them, or map tier {tier} first (the command "
            f"below)"),
            [exits.exit("set-tier", command_line.argv(words), f"map tier {tier} for a provider",
                        command_line.fill_of(words))])
    return tier


def facts(store):
    """05Q, 084T: what the active pool generation froze of its model catalog and tier map
    (`model_catalog.frozen`): the tier scale's version, the start tier, the tiers its map serves, the instance's paths
    and the tier map itself (absent when it froze none). A generation activated before 05Q froze none of it: its
    tiers are the rc.9 scale (version 1), start 1."""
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
    return _catalog().frozen(_catalog().load())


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


def journal_once(store, identity, kind, operands, result):
    """Journal one committed record in its own act, or replay it (shared: `tools.job_export` records a loaded
    Job's template through it)."""
    signature = job_signature(kind, operands)
    found, recorded = store.replay(identity, signature, kind=kind)
    if found:
        return recorded
    return store.transact(identity, kind, signature, lambda connection: result)


# -- the Job's owner tier and fit ---------------------------------------------

# 084T: the tiers come from the tier map, which only a pool generation freezes; a scale is the catalog's version and
# start tier, and (owner ruling R2) the configured pool generation is its identity.
_SCALE = ("version", "start_tier")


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
    pending = configured() if configured is not None else None
    if not active:
        # Nothing was ever activated: no Run can be dispatched before the
        # first start, which activates the configured pool (or refuses it);
        # 084T: its tiers are the configured pool's tier map's.
        return pending["catalog"] if pending is not None else want
    held = scheduler.active_pool_document(store).get("catalog")
    same = type(held) is dict and all(held.get(key) == want[key] for key in _SCALE)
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
                 f"and this runtime, model catalog and tier map mint generation {pending['generation']}: a tier map "
                 f"entry, a worker or the runtime changed since)")
    elif pending["generation"] == active["generation"] and same:
        return held
    elif pending["generation"] > active["generation"] and all(pending["catalog"].get(key) == want[key] for key in _SCALE):
        return dict(pending["catalog"], awaits_generation=pending["generation"], active_generation=active["generation"])
    else:
        stale = "the configured pool does not carry it"
    was = (f"model catalog v{held.get('version')} (start tier {held.get('start_tier')})" if type(held) is dict else
           f"a build before model catalog versions (rc.9's catalog v{model_catalog.LEGACY_VERSION})")
    selector = os.path.join(str(destination), model_catalog.INSTANCE_FILE)
    _refuse(f"--tier cannot be recorded yet: the active pool generation was activated under {was}, and this instance's "
            f"model catalog and tier map are now v{want['version']} (start tier {want['start_tier']}); {stale} (active "
            f"generation "
            f"{active['generation']}), so there is no scale to record the tier under. Run {model_catalog.instance_line(['pool', 'refresh'], selector)}, then {rerun}; the "
            f"stack need not be running, and the tier applies from the next start, which activates the refreshed pool")


def owner_receipt(store, work_id, request_id):
    """05Q (review r4): the owner-tier record this REQUEST already
    committed for this Job, or None. Read before any check of the current
    catalog, so a completed request replays whatever the overlay says now."""
    return committed_result(store, f"{KIND_JOB}:{work_id}:{request_id}")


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


def committed_result(store, identity):
    """The committed result document of journal record IDENTITY, or None (no store, absent, uncommitted)."""
    record = store.operation_record(identity) if store is not None else None
    if record is None or record["state"] != "committed" or record["result"] is None:
        return None
    return json.loads(record["result"]) if isinstance(record["result"], str) else record["result"]


def fit_receipt(store, work_id, request_id):
    return committed_result(store, f"{KIND_FIT}:{work_id}:{request_id}")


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
        fit = journal_once(store, fit_identity, KIND_FIT, fit_operands, fit_result)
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
    check_tier(tier, tiers=scale["tiers"], instance=scale.get("instance"))
    return journal_once(store, f"{KIND_JOB}:{work_id}:{request_id}", KIND_JOB,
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
    return journal_once(store, f"{KIND_FIT}:{work_id}:{request_id}", KIND_FIT,
                    {"work_id": work_id, "fit": fit, "origin": origin},
                    {"schema": SCHEMA, "kind": KIND_FIT, "job_id": None, "work_id": work_id, "fit": fit,
                     "origin": origin, "request_id": request_id, "recorded_at": store._now()})


def fit_of(store, work_id):
    held = _work_records(store, KIND_FIT, work_id) if work_id else []
    return held[-1]["fit"] if held else None


def instance_start(store):
    """05Q (owner 2026-12-16): the tier a Job runs at when it names none: the start tier frozen in the active pool
    generation (the catalog's, or the instance overlay's own). No catalog file is read inside a reservation."""
    held = facts(store)
    return held["start_tier"], "the instance's start tier (model catalog v" + str(held["version"]) + ")"


def start_of(store, work_id, job_id=None):
    """084T: the Job's DEFAULT TIER: the owner's, else -- for a Run that recorded one (`run.cost-tier`, journalled by
    its first reservation) -- the start tier it recorded, so a later generation's start tier never moves a running
    Run's stages (review r1 C-c); else the instance's start tier (no design-proposed tier, O12)."""
    owner = owner_tier(store, work_id)
    if owner is not None:
        return {"tier": owner["tier"], "reason": "owner", "detail": "owner --tier (" + owner["origin"] + ")"}
    recorded = authorized(run_records(store, job_id)) if job_id is not None else []
    if recorded:
        return {"tier": recorded[-1]["tier"], "reason": recorded[-1]["reason"], "detail": recorded[-1]["detail"]}
    tier, why = instance_start(store)
    return {"tier": tier, "reason": "start", "detail": why}


# -- reading the pool -----------------------------------------------------------

def _pool(store):
    from . import scheduler
    return {one["worker_id"]: one for one in scheduler.active_pool_document(store).get("workers", [])}


def tier_map(store):
    """084T: the tier map the active pool generation froze, or None when it froze none (no selection applies)."""
    held = facts(store).get(_catalog().TIER_MAP) if store is not None else None
    return held if held else None


def _run_allocations(store, job_id, kinds):
    stages = {row["stage_id"]: row["kind"] for row in read_rows(store._connection, "stages", equal=(("job_id", job_id),))
              if row["kind"] in kinds}
    if not stages:
        return []
    return [dict(row) for row in read_rows(store._connection, "stage_allocations", within=(("stage_id", set(stages)),),
                                           order=("rowid",))]


# -- the Run's tier ------------------------------------------------------------

def run_records(store, job_id):
    return _records(store, KIND_RUN, job_id)


def authorized(records):
    """06K review r3 (owner ruling 2026-12-17), 084T: the Run tier records that AUTHORIZE its default tier -- the
    owner's --tier or the instance start tier. An automatic `escalation` record or a `design` one written by an
    earlier build is history, never authority."""
    return [one for one in records if one.get("reason") not in ("escalation", "design")]


def tiered(store, job_id):
    return bool(run_records(store, job_id))


def compat_records(store, job_id):
    """05Q (review r3): the attempts of this Run an earlier build journalled as untiered (history only)."""
    return _records(store, KIND_COMPAT, job_id)


def _compat_record(store, assignment_id):
    record = store.operation_record(f"{KIND_COMPAT}:{assignment_id}")
    if record is None or record["state"] != "committed" or record["result"] is None:
        return None
    return json.loads(record["result"]) if isinstance(record["result"], str) else record["result"]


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


# -- 084T: slots, binding sets and the selection --------------------------------

def slot(record):
    """THE BINDING ONE STAGE RUNS UNDER: its lane (from its kind), or -- a stage naming `provider` -- the lane at that
    provider (`implementation@claude`). The Run binds one worker per slot (`scheduler.binding_role`)."""
    lane = stage_roles.lane(record)
    return lane + "@" + record["provider"] if record.get("provider") else lane


def stage_tier(record, default):
    """`(tier, reason)` a stage runs at: its own `tier`, else the Job's DEFAULT (`start_of`'s `{tier, reason}`)."""
    if type(record.get("tier")) is int:
        return record["tier"], "stage"
    return default["tier"], default["reason"]


def _template_stages(stages):
    return [one for one in stages if stage_roles.is_producer(one) or stage_roles.is_review(one)]


def _serves(worker, provider):
    """A worker serves a slot when it takes template stages at all (`scheduler.serves_templates`: 084L3, owner Round
    12 -- a configured role restricts nothing) and, for a slot naming a provider, runs that provider."""
    from .scheduler import serves_templates
    return serves_templates(worker) and (provider is None or worker.get("provider") == provider)


def _slot_parts(key):
    lane, _, provider = key.partition("@")
    return lane, provider or None


def binding_sets(stages, workers, held_map, default, *, candidates=None, fixed=None, prefer=None, order=None,
                 produced=(), diverse=None, load=None):
    """THE ONE FEASIBILITY FUNCTION (proposal 2.6, 2.7): every binding set that can run EVERY template stage of
    STAGES (frozen records), best first, as `{slot: worker}`; empty when none exists.

    WORKERS are dicts naming `worker_id`, `provider`, and optionally `lane`, `eligible_kinds`, `participant`,
    `canonical_principal` and `identity` (a pool's workers; a worker configured for operations only takes no slot).
    HELD_MAP is the tier map; DEFAULT the Job's default tier (`start_of`'s, or `{"tier": T, "reason": ...}` for an
    up-front check). A set is feasible when: each stage's tier (`stage_tier`) has a map entry for its slot worker's
    provider; within one kind, slots of one provider share one worker; no review's worker is a producer's worker
    (worker, participant or principal); and, when DIVERSE (the Run's required diversity, owner Round 13), the delivery
    review's provider differs from every producer's. CANDIDATES restricts a slot to the given worker ids (the
    hard-eligible ones of the stage being reserved), FIXED pins a slot to one worker id (the Run's other bindings).
    Sets rank by: PREFER, the slots a set keeps as bound (more first); a delivery review on another provider than the
    producers' (owner Round 13: preferred); then THE ONE ORDER `reserve` uses too (`scheduler.preference`, 084L2):
    SCH-3b's identity distance of each review from the producers, then workers composed for their slots' lanes
    (`scheduler.home_lane`: a preference, never a restriction); then (owner ruling 2026-12-24) LOAD, the other Runs
    each worker is busy with (`scheduler.worker_load`), summed over the slots a set binds afresh (fewer first), so a
    first binding spreads over otherwise-equal workers while a kept binding is never moved; ORDER, ranking a worker id
    (smaller first). PRODUCED names the providers that already produced in this Run (a producer since
    reassigned away included): the delivery review is compared with those too.

    084L (owner round 4): ALSO `scheduler.eligible`'s. HELD_MAP None (a generation that froze no map) checks no
    tier."""
    from .scheduler import home_lane, identity_of, preference, review_rank
    records = _template_stages(stages)
    keys = []
    for one in records:
        if slot(one) not in keys:
            keys.append(slot(one))
    options = []
    for key in keys:
        allowed = _allowed(workers, key, candidates, fixed)
        if not allowed:
            return []
        options.append(allowed)
    final = stage_roles.delivery_review(records)
    tiers = {one["key"]: stage_tier(one, default)[0] for one in records}
    found = []
    for chosen in itertools.product(*options):
        held = dict(zip(keys, chosen))
        if not _feasible(records, held, held_map, tiers, final if diverse else None, produced):
            continue
        producers = [held[slot(one)] for one in records if stage_roles.is_producer(one)]
        same = final is not None and _same_vendor(held[slot(final)], producers, produced)
        distance = sum(review_rank(identity_of(held[slot(one)]), [identity_of(author) for author in producers])
                       for one in records if stage_roles.is_review(one))
        kept = sum(1 for key, worker in held.items() if (prefer or {}).get(key) == worker["worker_id"])
        off_lane = sum(1 for key, worker in held.items() if not home_lane(worker, _slot_parts(key)[0]))
        busy = sum((load or {}).get(worker["worker_id"], 0) for key, worker in held.items()
                   if (prefer or {}).get(key) != worker["worker_id"])
        rank = (-kept, same, *preference(distance, off_lane), busy,
                tuple((order or (lambda worker_id: worker_id))(held[key]["worker_id"]) for key in keys))
        found.append((rank, held))
    found.sort(key=lambda one: one[0])
    return [held for _, held in found]


def _allowed(workers, key, candidates=None, fixed=None):
    """THE WORKERS a binding set may hold in slot KEY: those serving it (`_serves`), among CANDIDATES' ids for it when
    given (the Run's frozen profiles, `narrow`) and the one FIXED names when pinned."""
    _, provider = _slot_parts(key)
    return [w for w in workers if _serves(w, provider)
            and (candidates is None or key not in candidates or w["worker_id"] in candidates[key])
            and ((fixed or {}).get(key) is None or w["worker_id"] == fixed[key])]


def _feasible(records, held, held_map, tiers, final, produced=()):
    from . import model_catalog
    from .scheduler import independent
    for one in records:
        if held_map is not None and model_catalog.serving_tier(held_map, held[slot(one)].get("provider"),
                                                               tiers[one["key"]]) is None:
            return False
    by_kind = {}
    for key, worker in held.items():
        lane, _ = _slot_parts(key)
        known = by_kind.setdefault((lane, worker.get("provider")), worker["worker_id"])
        if known != worker["worker_id"]:
            return False
    producers = [held[slot(one)] for one in records if stage_roles.is_producer(one)]
    for one in records:
        if not stage_roles.is_review(one):
            continue
        reviewer = held[slot(one)]
        if not all(independent(reviewer, author) for author in producers):
            return False
    return final is None or not _same_vendor(held[slot(final)], producers, produced)


def _same_vendor(reviewer, producers, produced):
    """Whether the delivery review's REVIEWER is not proven off every producer's provider (PRODUCERS, and PRODUCED,
    the providers that already produced in the Run): no recorded provider, or one of theirs."""
    provider = reviewer.get("provider")
    return provider is None or provider in {author.get("provider") for author in producers} | set(produced)


def infeasible(stages, workers, held_map, default, *, candidates=None, fixed=None, diverse=False):
    """Why no binding set exists, naming each stage, its tier and the providers that lack it (the DECISION's and the
    up-front refusals' cause), or None when one does. Same arguments as `binding_sets`."""
    if binding_sets(stages, workers, held_map, default, candidates=candidates, fixed=fixed, diverse=diverse):
        return None
    records = _template_stages(stages)
    lacking = lacking_stages(records, workers, held_map, default)
    if lacking:
        return "; ".join(lacking)
    final = stage_roles.delivery_review(records)
    return ("no binding set runs every stage: "
            + (f"the delivery review {final['key']} must run on a provider other than every producer's (required "
               f"provider diversity), and no such pair of workers" + (" has a tier map entry for each stage's tier"
                                                                      if held_map is not None else " exists")
               if final is not None and diverse else
               "a review's worker must not be a producer's"))


# A tier map entry SIMULATED to judge what mapping would admit (`frozen_never`, `sufficient_needs`); never journalled.
_SIMULATED_ENTRY = {"model": "-", "level": "-", "reported_identity": "-"}


def frozen_never(stages, workers, held_map, default, *, candidates=None, fixed=None, produced=(), diverse=False):
    """09L (Drift 00D): whether NO POOL CHANGE can ever admit this Run as frozen -- no tier map entry and no added
    worker. Same arguments as `binding_sets`. A worker the Run may take in a slot restricted by CANDIDATES carries one
    of its frozen profiles, so it runs the provider of one of the pool workers carrying them; SIMULATED: every tier
    each stage needs mapped for every provider, and a fresh worker (its own participant and principal) of each such
    provider in every slot not FIXED -- a slot with no candidates restriction of every provider. When even that has
    no binding set, `pool set-tier` and `pool add-worker` cannot help; a slot whose frozen profiles no pool worker
    with a provider carries is not judged here (adding a worker carrying them may). Pure."""
    from .scheduler import run_slots
    records = _template_stages(stages)
    keys = list(run_slots(records))
    every = sorted({w["provider"] for w in workers if w.get("provider")} | set(held_map or {}))
    fresh, held = [], {key: set(ids) for key, ids in (candidates or {}).items()}
    for key in keys:
        if (fixed or {}).get(key) is not None:
            continue
        restricted = key in held
        # The providers of the workers carrying its frozen profiles, whichever provider the slot names: a frozen
        # profile of another provider than a named one can never serve it.
        providers = sorted({w["provider"] for w in workers if w["worker_id"] in held[key] and w.get("provider")}
                           if restricted else every)
        if not providers:
            return False
        for provider in providers:
            name = f"09L-fresh:{key}:{provider}"
            fresh.append({"worker_id": name, "provider": provider, "participant": name, "canonical_principal": name})
            if restricted:
                held[key].add(name)
    tiers = {stage_tier(one, default)[0] for one in records}
    entry = _SIMULATED_ENTRY
    mapped = {provider: dict({str(tier): entry for tier in tiers if type(tier) is int}, **((held_map or {}).get(provider) or {}))
              for provider in set(every) | {w["provider"] for w in fresh}}
    if held_map is not None and any(type(tier) is not int for tier in tiers):
        return False
    return not binding_sets(stages, list(workers) + fresh, None if held_map is None else mapped, default,
                            candidates=held, fixed=fixed, produced=produced, diverse=diverse)


def _profiles_carried(store, job_id, workers):
    """09L (review r1 EDGE): whether every profile the Run's template stages froze is carried by a worker of the
    active pool (`profile_choices.matches`). A frozen profile no present worker carries may run a provider none of
    them runs, so `frozen_never` cannot judge it: a worker carrying it may yet be added."""
    from . import profile_choices
    from .submission import stages_of
    keys = {one["key"] for one in _template_stages(stage_roles.job_stages(store, job_id))}
    return all(any(profile_choices.matches({"eligible_profiles": [held]}, w["profile_name"], w["profile_digest"])
                   for w in workers)
               for row in stages_of(store, job_id) if row["kind"] in keys
               for held in row.get("eligible_profiles", [row]))


def never_exits(store, stage, held):
    """09L (Drift 00D): the exits of a Run no pool change can admit as frozen (`frozen_never`), as argv data
    (`baton_v12.exits`) built by the one Job command builders (`job_words`) on this store's instance
    (`worker_lock.selector_of`): the latest unaccepted candidate written read-only for owner review and a host fix
    (when a producer ran), cancelling exactly this Run, and -- for each tier in HELD's `replace` -- a successor Run
    at that tier. One exit saying why when no instance names this store."""
    from .. import exits
    from . import job_words, worker_lock
    selector, job, run = worker_lock.selector_of(store), stage.get("work_id"), stage["job_id"]
    if selector is None or job is None:
        return [exits.exit("none", None, ("export the draft candidate, or " if held["candidate"] else "")
                           + "cancel this Run (" + worker_lock.NO_SELECTOR + ")")]
    one = job_words.word_exit
    found = []
    if held["candidate"]:
        found.append(one("draft", job_words.candidate(job, selector, diff="<file>", draft=True),
                         "write the latest unaccepted candidate read-only for owner review and a host fix (it answers "
                         "with the wait instead while the producer has frozen no candidate)"))
    found.append(one("cancel", job_words.cancel_run(job, run, selector, reason="<text>"), "cancel this Run"))
    for tier in held["replace"]:
        found.append(one("replace", job_words.replace_run(job, run, selector, request="<new-uuid>", reason="<text>",
                                                          tier=str(tier)),
                         f"then, once the Run has ended, replace it at tier {tier}: a new Run binds its workers afresh"))
    return found


def replace_tiers(stages, workers, held_map, *, candidates=None, diverse=False):
    """09L: the tiers a SUCCESSOR Run (`job replace-run`, its frozen profiles inherited, no binding and nothing
    produced yet) runs whole on this pool and tier map; [] when none."""
    from . import model_catalog
    return [tier for tier in model_catalog.map_tiers(held_map)
            if binding_sets(stages, workers, held_map, {"tier": tier, "reason": "owner"}, candidates=candidates,
                            diverse=diverse)]


def lacking_stages(records, workers, held_map, default, candidates=None, fixed=None):
    """Each template stage of RECORDS whose slot no worker can run: a named provider no worker runs, or a tier no
    tier map entry serves for the providers of its workers -- 09L (Drift 00D): with CANDIDATES and FIXED (`narrow`:
    the Run's frozen profiles and bindings), only the workers the Run may hold there. A list of reasons."""
    from . import model_catalog
    lacking = []
    for one in _template_stages(records):
        lane, provider = _slot_parts(slot(one))
        tier = stage_tier(one, default)[0]
        held = _allowed(workers, slot(one), candidates, fixed)
        providers = sorted({w.get("provider") for w in held if w.get("provider")})
        whose = f"{lane} worker this Run may bind ({', '.join(sorted(w['worker_id'] for w in held))})" if (
            candidates or fixed) and held else f"{lane} worker"
        if provider is not None and provider not in providers:
            lacking.append(f"stage {one['key']} ({one['name']}) names provider {provider}, and the pool has no "
                           f"{lane} worker of it" + (" this Run may bind" if candidates or fixed else ""))
        elif held_map is not None and not any(model_catalog.serving_tier(held_map, one_provider, tier) is not None
                                              for one_provider in providers):
            lacking.append(f"stage {one['key']} ({one['name']}) runs at tier {tier}, and "
                           + (f"no tier map entry serves it for {', '.join(providers)}, the provider of every {whose}"
                              if providers and (candidates or fixed) else
                              f"no tier map entry serves it for {', '.join(providers)}" if providers
                              else f"the pool has no {whose} with a provider"))
    return lacking


def unmapped_needs(records, workers, held_map, default, candidates=None, fixed=None):
    """Owner ruling 2026-12-24: THE TIER MAP ENTRIES `(provider, tier)` the template stages of RECORDS lack -- for each
    stage, in order, each provider (sorted) of the workers its slot may hold (`_allowed`) that no entry of HELD_MAP
    serves at the stage's tier; HELD_MAP None (no map): every one. Once each. What a reservation refusal's
    `pool set-tier` exits name (`untiered_exits`) and the up-front checks' too (`tools.creation_ports`). Pure."""
    from . import model_catalog
    needs = {}
    for one in _template_stages(records):
        tier = stage_tier(one, default)[0]
        providers = sorted({w["provider"] for w in _allowed(workers, slot(one), candidates, fixed) if w.get("provider")})
        for provider in providers:
            if type(tier) is int and model_catalog.serving_tier(held_map, provider, tier) is None:
                needs.setdefault((provider, tier), None)
    return list(needs)


def binds_afresh(store, stage):
    """Owner ruling 2026-12-24: whether reserving STAGE may bind a slot afresh -- its own role, or any slot of its
    Run's template stages, not bound yet (`scheduler.role_assignment`, `_bindings`): only then is load read."""
    from .scheduler import role_assignment
    from .scheduler import run_slots
    keys = list(run_slots(stage_roles.job_stages(store, stage["job_id"])))
    return (role_assignment(store, stage["job_id"], stage["kind"]) is None
            or any(one is None for one in _bindings(store, stage["job_id"], keys).values()))


def sufficient_needs(stages, workers, held_map, default, needs, **kept):
    """Owner ruling 2026-12-24 (review r2): THE SMALLEST MAPPING among NEEDS (`unmapped_needs`, in its order) that lets
    a binding set run every stage of STAGES (`binding_sets` with KEPT: the Run's candidates, fixed bindings, produced
    providers and diversity): one entry when one suffices (the first that does), else the shortest prefix of NEEDS
    that does; [] when even all of them would not (no tier map entry can help). Simulated (`_SIMULATED_ENTRY`); pure."""
    def runs(chosen):
        mapped = {provider: dict(tiers) for provider, tiers in (held_map or {}).items()}
        for provider, tier in chosen:
            mapped.setdefault(provider, {})[str(tier)] = _SIMULATED_ENTRY
        return bool(binding_sets(stages, workers, mapped, default, **kept))
    for one in needs:
        if runs([one]):
            return [one]
    return next((list(needs[:count]) for count in range(2, len(needs) + 1) if runs(needs[:count])), [])


def _workers(store):
    """The active generation's workers as `binding_sets` reads them: its pool rows with the provider and identity
    their pool document froze."""
    from . import scheduler
    documented = _pool(store)
    return [dict(row, provider=(documented.get(row["worker_id"]) or {}).get("provider"),
                 identity=(documented.get(row["worker_id"]) or {}).get("identity"))
            for row in scheduler.pool_workers(store)]


def _bindings(store, job_id, keys):
    """The Run's binding of each resolved slot, read literally (`scheduler.slot_assignment`)."""
    from .scheduler import slot_assignment
    return {key: slot_assignment(store, job_id, key) for key in keys}


def _slot_candidates(store, job_id, key, *, first=True):
    """The worker ids a binding set may bind to the Run's slot KEY: hard-eligible for EVERY stage of the slot
    (`scheduler._eligible_workers(slot_only=True)`: lane, profile, image upgrade, independence) -- the slot being
    reserved included (review r2 8: one worker serves all of a slot's stages) -- and, for a slot not yet bound
    (FIRST), unlocked and open to a first assignment: what each stage's own reservation would demand of the worker the
    binding keeps (review r1 8). None when the Run has no stage row of the slot. Job 09C: each row is read AS ITS
    RESERVATION READS IT, through the active pool's image upgrade (`scheduler.effective_stage`): an upgrade
    `worker image-upgrade` records names the stage's original profile, so the raw row would hold every upgraded
    worker off its own slot."""
    from .scheduler import _eligible_workers, active_pool_document, effective_stage, lane_keys
    from .submission import stages_of
    from . import worker_lock
    keys = set(lane_keys(store, job_id, key))
    held = None
    pool = active_pool_document(store)
    for row in stages_of(store, job_id):
        if row["kind"] in keys:
            ids = {w["worker_id"] for w in _eligible_workers(store, effective_stage(dict(row), pool), slot_only=True)}
            held = ids if held is None else held & ids
    if held is None or not first:
        return held
    return worker_lock.open_to_first(store, held)


def _produced(store, job_id):
    """The providers this Run's producers already ran, so a delivery review stays off them after a producer is
    reassigned away (review r1 9): each producer allocation's journalled selection, else -- an attempt reserved
    without one, e.g. before the map was activated (review r2 9) -- the provider its own pool generation froze for
    its worker."""
    from .scheduler import _generation_workers
    keys = _keys(store, job_id, stage_roles.is_producer)
    found = set()
    for row in _run_allocations(store, job_id, keys):
        held = (attempt_record(store, row["assignment_id"]) or {}).get("selection")
        if type(held) is dict:
            found.add(held["provider"])
            continue
        worker = (_generation_workers(store, row["generation"]) or {}).get(row["worker_id"]) or {}
        if worker.get("provider"):
            found.add(worker["provider"])
    return found


def unmapped_request(store, stage):
    """Reviews r1/r2 10: WHAT ONLY A TIER MAP CAN APPLY that this Run asks for -- a template stage naming its own tier
    or provider, or the owner's `--tier` -- when the active generation froze no map, as the refusal's cause; None
    when it asks for nothing (each worker runs its own composed selection until 084B1b makes the map mandatory)."""
    named = [one for one in _template_stages(stage_roles.job_stages(store, stage["job_id"]))
             if type(one.get("tier")) is int or one.get("provider")]
    asked = [f"stage {one['key']} ({one['name']}) names " + " and ".join(
        ([f"tier {one['tier']}"] if type(one.get("tier")) is int else [])
        + ([f"provider {one['provider']}"] if one.get("provider") else [])) for one in named]
    owner = owner_tier(store, stage.get("work_id"))
    if owner is not None:
        asked.append(f"the owner's tier {owner['tier']} (named with {owner['origin']} --tier)")
    return "; ".join(asked) + ", and the active pool generation froze no tier map" if asked else None


def narrow(store, stage, eligible, *, fresh=False, order=None, settled=None):
    """`(eligible, tiering)`: the candidates of this stage's slot that a feasible binding set holds, best first, and
    what decided it. `tiering` is None when no selection applies: an operation (no template stage);
    a generation that froze no tier map (084L4) still selects, as `{"map": False, ...}`. `fresh` (review r3): the candidates a NEW choice may take, the slot's current
    binding set aside -- what a reassignment's target must be among. ORDER ranks equal sets by worker id."""
    from .scheduler import run_diversity, stage_record
    held_map = tier_map(store)
    record = stage_record(store, stage)
    if not (stage_roles.is_producer(record) or stage_roles.is_review(record)):
        return eligible, None
    catalog = facts(store)
    waiting = awaited(store, stage.get("work_id"))
    if waiting is not None:
        # Review r4 (a): DISPATCH IS DEFERRED until the refreshed pool the owner's tier was recorded for is active --
        # with or without a tier map (review r2 10).
        return [], {"map": held_map is not None, "awaits": waiting, "catalog": catalog, "rebind": False}
    default = start_of(store, stage.get("work_id"), stage["job_id"])
    if held_map is None and (cause := unmapped_request(store, stage)) is not None:
        return [], {"map": False, "infeasible": cause, "tier": stage_tier(record, default)[0],
                    "reason": stage_tier(record, default)[1], "slot": slot(record), "catalog": catalog,
                    "default": default, "rebind": False,
                    "needs": unmapped_needs(stage_roles.job_stages(store, stage["job_id"]), _workers(store), None,
                                            default)}
    # 084L4 (review r4 item 2): WORKER-LEVEL FEASIBILITY HOLDS WITH OR WITHOUT A TIER MAP -- a generation that froze
    # none checks no tier (`binding_sets`), but this slot still takes only a worker some binding set of the Run holds,
    # so an alias of the sole reviewer (its principal, a producer's profile) is never reserved to produce.
    stages = stage_roles.job_stages(store, stage["job_id"])
    mine = slot(record)
    from .scheduler import run_slots
    keys = list(run_slots(stages))
    bound = _bindings(store, stage["job_id"], keys)
    workers = _workers(store)
    known = {w["worker_id"] for w in workers}
    # A BOUND WORKER STAYS while it is in the pool; this slot's binding is kept when it is still eligible here.
    fixed = {key: one["worker_id"] for key, one in bound.items()
             if one is not None and key != mine and one["worker_id"] in known}
    candidates = {mine: {w["worker_id"] for w in eligible}}
    every = _slot_candidates(store, stage["job_id"], mine, first=False)
    if every is not None:
        candidates[mine] &= every
    for key in keys:
        if key != mine and key not in fixed and (held := _slot_candidates(store, stage["job_id"], key)) is not None:
            candidates[key] = held
    produced = _produced(store, stage["job_id"])
    diverse = run_diversity(store, stage["job_id"]) == "required"
    # Owner ruling 2026-12-24: a slot bound afresh goes to the worker busy with fewer other Runs among otherwise-equal
    # sets (`scheduler.worker_load`), read only for the reservation that binds it (SETTLED, `scheduler.load_settled`,
    # read before its transaction); every other reader asks which workers qualify, never in which order.
    from .scheduler import worker_load
    load = None if settled is None or fresh else worker_load(store, known, settled, besides=stage["job_id"])

    def sets_under(held):
        return binding_sets(stages, workers, held_map, default, candidates=held, fixed=fixed, produced=produced,
                            prefer={} if fresh else {key: one["worker_id"] for key, one in bound.items() if one},
                            order=order, diverse=diverse, load=load)
    sets = sets_under(candidates)
    tier, reason = stage_tier(record, default)
    if not sets:
        # 084L4 (review r1 EDGE): a Run that only LOCKED or CLOSED workers of its other slots could complete is the
        # locked-worker decision (`scheduler._locked_decision`: their unlock commands), not a binding failure.
        # Review r2 EDGE: EACH ALTERNATIVE IS ONE SET's blocked workers together -- this slot's own locked or closed
        # one included -- so unlocking one alternative admits the Run.
        loose = dict(candidates, **{key: held for key in keys if key != mine and key not in fixed and (
            held := _slot_candidates(store, stage["job_id"], key, first=False)) is not None})
        from . import worker_lock
        usable = worker_lock.open_to_first(store, candidates[mine])
        groups = []
        for one in sets_under(loose):
            group = sorted({worker["worker_id"] for key, worker in one.items() if key != mine
                            and worker["worker_id"] not in candidates.get(key, set())}
                           | ({one[mine]["worker_id"]} - usable))
            if group and group not in groups:
                groups.append(group)
        if groups:
            return [], {"map": held_map is not None, "locked": groups, "tier": tier, "reason": reason, "slot": mine,
                        "catalog": catalog, "default": default, "rebind": False}
        # 09L (Drift 00D): a pool that could run the Run but for its frozen profiles names the stage those profiles'
        # workers cannot run; and when NO POOL CHANGE can admit it (`frozen_never`), the decision says so and names
        # only what can: the draft candidate, cancellation, a successor Run (`scheduler._emptied`).
        # Review r1: the Run's own (frozen, bound) workers first, so the pool-wide diagnosis never masks them.
        cause = "; ".join(lacking_stages(stages, workers, held_map, default, candidates, fixed)) or infeasible(
            stages, workers, held_map, default, diverse=diverse) or (not fixed and infeasible(
                stages, workers, held_map, default, candidates=candidates, diverse=diverse)) or (
            f"no binding set runs every stage with the Run's bound workers ("
            + ", ".join(f"{key}: {worker_id}" for key, worker_id in sorted(fixed.items())) + ") and eligible "
            f"workers for its other slots" + (f", its delivery review off the providers that already produced "
                                              f"({', '.join(sorted(produced))})" if produced and diverse else ""))
        # Review r2 EDGE: judged over LOOSE, which keeps the Run's locked and closed workers -- reopened, they count.
        never = (held_map is not None and _profiles_carried(store, stage["job_id"], workers)
                 and frozen_never(stages, workers, held_map, default, candidates=loose, fixed=fixed,
                                  produced=produced, diverse=diverse))
        # Owner ruling 2026-12-24 (review r2): the ONE smallest mapping that admits the Run with its own workers and
        # bindings, which the refusal's `pool set-tier` exits name (`sufficient_needs`).
        needs = sufficient_needs(stages, workers, held_map, default,
                                 unmapped_needs(stages, workers, held_map, default, candidates, fixed),
                                 candidates=candidates, fixed=fixed, produced=produced,
                                 diverse=diverse) if held_map is not None else []
        return [], {"map": held_map is not None, "unbound": held_map is None, "infeasible": cause, "tier": tier,
                    "reason": reason, "slot": mine, "catalog": catalog, "default": default, "rebind": False,
                    "needs": needs,
                    **({"never": {"candidate": bool(produced) or stage_roles.is_review(record),
                                  "replace": replace_tiers(stages, workers, held_map, candidates=dict(candidates, **{
                                      key: held for key in fixed if (held := _slot_candidates(
                                          store, stage["job_id"], key, first=False)) is not None}), diverse=diverse)}}
                       if never else {})}
    chosen = list(dict.fromkeys(one[mine]["worker_id"] for one in sets))
    by_worker = {}
    for one in sets:
        by_worker.setdefault(one[mine]["worker_id"], {key: worker["worker_id"] for key, worker in one.items()})
    mine_bound = None if fresh else bound.get(mine)
    rebind = mine_bound is not None and mine_bound["worker_id"] not in chosen
    narrowed = sorted((w for w in eligible if w["worker_id"] in by_worker), key=lambda w: chosen.index(w["worker_id"]))
    if held_map is None:
        # 084L4 (review r2 K): a template stage's selection applies without a map too -- no tier, no binding set
        # journalled (`journal`), no rebind, the reservation's own rotation kept -- so `fresh_choice` reads it here.
        return narrowed, {"map": False, "slot": mine, "rebind": False}
    return narrowed, {"map": True, "slot": mine, "tier": tier, "reason": reason, "default": default,
                      "sets": by_worker, "bound": {key: one["worker_id"] for key, one in bound.items() if one},
                      "catalog": catalog, "rebind": rebind, "sticky": mine_bound is not None and not rebind}


def eligibility_context(store, stage):
    """084L (owner round 4): what `scheduler.eligible` reads of a Run from its Job store beside its records and pins:
    the tier map its generation froze, its default tier, the providers already produced, its provider diversity
    (`scheduler.run_diversity`), and the participant a pending answer review of STAGE is addressed to (02J)."""
    from .native_handoffs import pending_answer_destination
    from .scheduler import run_diversity
    return {"tier_map": tier_map(store), "default": start_of(store, stage.get("work_id"), stage["job_id"]),
            "produced": _produced(store, stage["job_id"]), "diversity": run_diversity(store, stage["job_id"]),
            "addressed": pending_answer_destination(store, stage)}


def fresh_choice(store, stage, eligible):
    """05Q (review r3), 084T: the worker ids, among this stage's hard-eligible workers, that the next reservation
    would keep if the slot were bound to them -- each in a feasible binding set with the Run's other bindings: what
    recovery may recommend and a reassignment may bind. None: an operation, which no binding set selects (any may)."""
    narrowed, tiering = narrow(store, stage, eligible, fresh=True)
    return None if tiering is None else {w["worker_id"] for w in narrowed}


def _tiered(store, stage):
    """084L4 (review r2 EDGE): whether a tier map's remedies apply to STAGE's Run -- a generation that froze one, or a
    Run asking what only a tier map applies (`unmapped_request`); otherwise only an independent worker helps."""
    return tier_map(store) is not None or unmapped_request(store, stage) is not None


def no_choice_fix(store, stage, scale):
    """What ends "no worker of this slot qualifies" for a reassignment: the restart a Run waiting for its refreshed
    pool needs (review r4 (a)), else the tier map and pool commands."""
    waiting = awaited(store, stage.get("work_id"))
    if waiting is not None:
        return (f"the owner's --tier {waiting['tier']} waits for pool generation {waiting['awaits_generation']}; "
                f"{restart(scale.get('instance'))} so its next start activates it, then reassign")
    return untiered_fix(scale, mapped=_tiered(store, stage))


def restart(selector):
    """07Z: restarting the stack of the instance `selector` names, as its installed commands (never a `just` line)."""
    stop, start = (_catalog().instance_line(words, selector, lacking=_LACKING) for _label, words, _text in _RESTART)
    return "restart the stack (" + stop + ", then " + start + ")"


def untiered_fix(scale, mapped=True, needs=()):
    """084T: what makes a stage runnable that no binding set can run: a tier map entry (the read-only `pool set-tier`
    prints the map and the command that sets one, runnable as printed) or a worker, then a fresh pool generation.
    Not MAPPED (084L4: the generation froze no tier map, so only independence decides): an independent worker.
    NEEDS (owner ruling 2026-12-24): the stack stopped, each lacking entry's own setter, then the start -- each
    exit of `untiered_exits`, named in order. The same remedies as data: `untiered_exits`."""
    selector = scale.get("instance")
    if not mapped:
        return f"add an independent worker (pool add-worker); then {restart(selector)}"
    if needs:
        from .. import command_line
        return "; ".join(one["text"] + (" (" + command_line.named(one["command"], one.get("fill")) + ")"
                                        if one["command"] else "") for one in untiered_exits(scale, needs=needs))
    return (f"map the tier for a provider ({_catalog().instance_line(_SET_TIER_WORDS, selector, lacking=_LACKING)} "
            f"prints the tier map and the command that sets an entry), or add a worker of a provider that maps it "
            f"(pool add-worker); then {restart(selector)}")


_SET_TIER_WORDS = ["pool", "set-tier"]
_LACKING = "this pool generation froze no instance path"
_RESTART = (("stop", ["instance", "stop"], "stop the stack"),
            ("start", ["instance", "start"], "start it again: its next start activates a fresh pool generation"))


def _instance_exit(label, words, text, selector):
    """One exit running WORDS on the instance SELECTOR names (`exits.exit`), or saying why no command can be given."""
    from .. import command_line, exits
    if not selector:
        return exits.exit(label, None, text + " (no complete command can be printed: " + _LACKING + ")")
    return exits.exit(label, command_line.argv([*words, "--instance", selector]), text)


def restart_exits(selector):
    """R144 (review r1 #9): `restart`'s two installed commands as exits."""
    return [_instance_exit(label, words, text, selector) for label, words, text in _RESTART]


def untiered_exits(scale, mapped=True, needs=()):
    """R144 (review r1 #9): `untiered_fix`'s remedies as exits (`baton_v12.exits`): the read-only `pool set-tier` that
    prints the tier map and the command setting an entry, or a worker (no command: its model, level, account and id
    are the owner's choice), then the restart. Not MAPPED: the independent worker and the restart. NEEDS (owner ruling
    2026-12-24: `sufficient_needs`, the smallest mapping that admits the refused assignment): in place of the read-only
    print, the stack's stop first (`pool set-tier` changes the map only with the stack stopped), then each entry's own
    setter `pool set-tier PROVIDER TIER <model>@<level> --reported-identity <identity>` (`set_tier_exits`), the model,
    level and identity left for the owner to fill, or a worker, then the start."""
    from .. import exits
    selector = scale.get("instance")
    if not mapped:
        return [exits.exit("add-worker", None, "add an independent worker (pool add-worker)"), *restart_exits(selector)]
    worker = exits.exit("add-worker", None, "or add a worker of a provider that maps the tier (pool add-worker)")
    if needs:
        stop, start = restart_exits(selector)
        return [stop, *set_tier_exits(selector, needs), worker, start]
    return [_instance_exit("set-tier", _SET_TIER_WORDS, "print the tier map and the command that sets an entry for "
                                                        "the tier", selector), worker, *restart_exits(selector)]


def set_tier_exits(selector, needs):
    """Owner ruling 2026-12-24: one template exit per `(provider, tier)` of NEEDS -- the one `pool set-tier` spelling
    (`model_catalog.set_tier_argv`) on the instance SELECTOR names, as the one template exit (`job_words.word_exit`):
    its `<model>@<level>` and `<identity>` (and the instance when none is known) left to fill. It changes the map only
    with the stack stopped (`pool set-tier` refuses otherwise)."""
    from .job_words import word_exit
    return [word_exit("set-tier", _catalog().set_tier_argv(provider=provider, tier=tier, selector=selector or "<instance>"),
                      f"with the stack stopped, map tier {tier} for provider {provider}: the model@level it runs and "
                      f"the identity the provider reports for that model") for provider, tier in needs]


def no_choice_exits(store, stage, scale):
    """`no_choice_fix`'s commands as exits: the restart a Run waiting for its refreshed pool needs, else
    `untiered_exits`."""
    if awaited(store, stage.get("work_id")) is not None:
        return restart_exits(scale.get("instance"))
    return untiered_exits(scale, mapped=_tiered(store, stage))


def empty_exits(tiering):
    """R144 (review r2 #9): the commands `empty_cause`'s advice names, as exits a DECISION carries (`_decision`):
    the restart (and the refresh first, should start refuse) a Run waiting for its refreshed pool needs, else
    `untiered_exits`."""
    frozen = tiering.get("catalog") or {}
    if tiering.get("awaits") is not None:
        return [*restart_exits(frozen.get("instance")),
                _instance_exit("refresh", ["pool", "refresh"], "if start refuses a configuration that has moved on, "
                                                               "re-derive the pool first", frozen.get("instance"))]
    return untiered_exits(frozen, mapped=not tiering.get("unbound"), needs=tiering.get("needs") or ())


def empty_cause(stage, tiering, lane, profiles):
    """05B's DECISION cause and advice when no binding set can run the Run (084T), or a Run waits for the pool
    generation its owner tier was recorded for. Prose only: its commands are `empty_exits`."""
    if tiering.get("awaits") is not None:
        held = tiering["awaits"]
        return (f"the owner's --tier {held['tier']} ({held['origin']}) was recorded for pool generation "
                f"{held['awaits_generation']}, the refreshed pool of model catalog v{version_of(held)}, and this store's "
                f"active pool generation is {held['active_generation']}; no worker is reserved on the stale pool, so the "
                f"tier is neither applied on the old scale nor dropped",
                f"restart the stack (the commands below): its next start activates pool generation "
                f"{held['awaits_generation']} and this Run is admitted at tier {held['tier']} (if start refuses a "
                f"configuration that has moved on, refresh the pool first); or cancel")
    if tiering.get("unbound"):
        return (f"no binding set of the active pool can run every stage of this Run ({tiering['infeasible']})",
                UNBOUND_ADVICE)
    if tiering.get("never") is not None:
        held = tiering["never"]
        return (f"no binding set of the active pool can run every stage of this Run with the workers its frozen "
                f"profiles allow ({tiering['infeasible']}), and no pool change can give one: a worker carrying a frozen "
                f"profile runs that profile's provider, so no tier map entry and no added worker admits this Run",
                ("export the candidate as a draft for owner review and a host fix, or " if held["candidate"] else "")
                + "cancel this Run" + (f", then replace it at tier {', '.join(str(one) for one in held['replace'])}: "
                                       f"a new Run binds its workers afresh" if held["replace"] else
                                       "; job replace-run keeps these frozen profiles and would hold the same way"))
    if not tiering.get("map"):
        return (f"this Run's template names what only a tier map applies ({tiering['infeasible']})", UNTIERED_ADVICE)
    return (f"no binding set of the active pool and its tier map can run every stage of this Run ({tiering['infeasible']})",
            UNTIERED_SET_ADVICE if tiering.get("needs") else UNTIERED_ADVICE)


# 084L4: `empty_cause`'s advice when, without a tier map, no worker pairing is independent: another worker.
UNBOUND_ADVICE = ("add an independent worker (pool add-worker); then restart the stack (the commands below); or cancel")


# R144 (review r2 #9): `empty_cause`'s untiered advice, prose only: its commands travel as the DECISION's exits.
UNTIERED_ADVICE = ("map the tier for a provider (the read-only pool set-tier prints the tier map and the command that "
                   "sets an entry), or add a worker of a provider that maps it (pool add-worker); then restart the "
                   "stack (the commands below); or cancel")
# Owner ruling 2026-12-24: the advice when the DECISION's exits name the smallest sufficient mapping's own setters
# (`untiered_exits` with needs): `pool set-tier` changes the map only with the stack stopped.
UNTIERED_SET_ADVICE = ("stop the stack, then map the tier the commands below name (pool set-tier, naming the model@level "
                       "and the identity the provider reports), or add a worker of a provider that maps it (pool "
                       "add-worker); then start the stack (the commands below); or cancel")


def journal(store, connection, stage, selected, tiering, *, rebound=False):
    """Inside the reservation: the Run's default tier on its first tiered reservation, the binding set the first
    dispatch binds whole (the other slots it leaves unbound), and the attempt's tier and selection."""
    if tiering is None:
        # 09Y (owner ruling 2026-12-24): THE MANUAL RESEARCH OPERATION is no template stage, so no binding set
        # chooses it, but it runs the tier map's entry for its worker's provider at the Job's tier like any stage
        # naming no tier of its own (`journal_mapped`). Every other operation runs no tier selection.
        from .scheduler import stage_record
        if stage_roles.is_research_operation(stage.get("kind"), stage_record(store, stage)):
            journal_mapped(store, connection, stage, selected, lambda provider, tier: (
                f"the research phase of Run {stage['job_id']} runs on worker {selected['worker_id']} (provider "
                f"{provider}), and no tier map entry serves the Job's tier {tier} for it"))
        return
    if not tiering.get("map"):
        return
    from . import model_catalog
    from .scheduler import bind_slot
    job_id = stage["job_id"]
    version = facts(store)["version"]
    now = store._now()
    if not [one for one in authorized(run_records(store, job_id)) if version_of(one) == version]:
        sequence = len(run_records(store, job_id)) + 1
        default = tiering["default"]
        result = {"schema": SCHEMA, "kind": KIND_RUN, "job_id": job_id, "work_id": stage.get("work_id"),
                  "sequence": sequence, "tier": default["tier"], "reason": default["reason"], "detail": default["detail"],
                  "stage_id": stage["stage_id"], "since_episode": stage["episode"], "attempt_id": stage["attempt_id"],
                  "catalog_version": version, "recorded_at": now}
        store.journal_within(connection, f"{KIND_RUN}:{job_id}:{sequence}", KIND_RUN,
                             job_signature(KIND_RUN, {"job_id": job_id, "sequence": sequence, "tier": default["tier"],
                                                      "reason": default["reason"], "attempt_id": stage["attempt_id"]}),
                             result)
    chosen = tiering["sets"][selected["worker_id"]]
    rows = {row["worker_id"]: row for row in _workers(store)}
    added = {key: worker_id for key, worker_id in chosen.items()
             if key != tiering["slot"] and tiering["bound"].get(key) != worker_id}
    for key, worker_id in sorted(added.items()):
        bind_slot(connection, job_id, key, rows[worker_id], now)
    if added or not tiering["bound"] or rebound:
        result = {"schema": SCHEMA, "kind": KIND_SET, "job_id": job_id, "attempt_id": stage["attempt_id"],
                  "set": dict(sorted(chosen.items())), "catalog_version": version, "recorded_at": now}
        store.journal_within(connection, f"{KIND_SET}:{stage['attempt_id']}", KIND_SET,
                             job_signature(KIND_SET, {"attempt_id": stage["attempt_id"], "set": result["set"]}), result)
    selection = model_catalog.tier_selection(tier_map(store), rows[selected["worker_id"]].get("provider"), tiering["tier"])
    _journal_attempt(store, connection, stage, selected["worker_id"], selection, tiering["slot"],
                     "re-picked" if rebound else tiering["reason"], tiering["default"]["tier"], rebound=rebound)


def _journal_attempt(store, connection, stage, worker_id, selection, held_slot, reason, run_tier, *, rebound=False):
    """THE ATTEMPT'S TIER AND SELECTION (`attempt.cost-tier`), what its assignment context delivers."""
    result = {"schema": SCHEMA, "kind": KIND_ATTEMPT, "job_id": stage["job_id"], "stage_id": stage["stage_id"],
              "stage_kind": stage["kind"], "attempt_id": stage["attempt_id"], "worker_id": worker_id,
              "tier": selection["tier"], "reason": reason, "rebound": bool(rebound), "slot": held_slot,
              "run_tier": run_tier, "catalog_version": facts(store)["version"],
              "model": selection["requested_model"] + "@" + selection["reasoning_level"], "selection": selection,
              "recorded_at": store._now()}
    store.journal_within(connection, f"{KIND_ATTEMPT}:{stage['attempt_id']}", KIND_ATTEMPT,
                         job_signature(KIND_ATTEMPT, {"attempt_id": stage["attempt_id"], "worker_id": worker_id,
                                                      "tier": selection["tier"], "reason": reason}),
                         result)


def answer_candidates(store, stage, eligible):
    """Review r2 C-b: `(eligible, cause, needs)` for an ADDRESSED ANSWER REVIEW, which is not chosen by a binding set
    but still runs only what the Run may run: without a tier map, nothing when the Run asks for what only a map applies
    (`unmapped_request`); with one, the addressed workers of the stage's named provider (if any) whose provider has a
    map entry at the stage's tier (`answer_cause`). CAUSE says why none remains (the scheduler's DECISION, before any
    reservation); NEEDS (owner ruling 2026-12-24) the one smallest mapping that admits it -- the first addressed
    provider's entry at that tier -- which the DECISION's `pool set-tier` exits name (`untiered_exits`)."""
    from . import model_catalog
    from .scheduler import stage_record
    held_map = tier_map(store)
    record = stage_record(store, stage)
    default = start_of(store, stage.get("work_id"), stage["job_id"])
    tier = stage_tier(record, default)[0]
    providers = {row["worker_id"]: row.get("provider") for row in _workers(store)}
    named = sorted({str(providers.get(w["worker_id"])) for w in eligible})
    lacking = [(provider, tier) for provider in sorted({providers.get(w["worker_id"]) for w in eligible} - {None})
               if type(tier) is int and model_catalog.serving_tier(held_map, provider, tier) is None][:1]
    if held_map is None:
        cause = unmapped_request(store, stage)
        return (eligible, None, []) if cause is None else ([], cause, lacking)
    kept = [w for w in eligible if answer_cause(record, providers.get(w["worker_id"]), held_map, default) is None]
    if kept or not eligible:
        return kept, None, []
    if record.get("provider") and record["provider"] not in named:
        return [], f"its addressed worker runs {', '.join(named)}, and stage {record['key']} names provider {record['provider']}", []
    return [], f"its addressed worker runs {', '.join(named)}, and no tier map entry serves tier {tier} for it", lacking


def answer_cause(record, provider, held_map, default):
    """084L (review r4 item 7): THE ANSWER RULE for one worker running PROVIDER, addressed to answer the review whose
    frozen record is RECORD -- None when it may (`answer_candidates`, `scheduler.eligible`), else why not: the stage's
    named provider and an entry for the provider at the stage's tier (DEFAULT, the Job's default tier) in the tier
    map HELD_MAP; nothing without a map (`answer_candidates` refuses what only a map applies). Pure."""
    from . import model_catalog
    if held_map is None:
        return None
    if record.get("provider") and provider != record["provider"]:
        return f"stage {record['key']} names provider {record['provider']}, and its addressed worker runs {provider}"
    tier = stage_tier(record, default)[0]
    if model_catalog.serving_tier(held_map, provider, tier) is None:
        return f"its addressed worker runs {provider}, and no tier map entry serves tier {tier} for it"
    return None


def journal_answer(store, connection, stage, selected):
    """Review r1 C-b: AN ADDRESSED ANSWER REVIEW is not chosen and binds nothing, but runs the map's selection for
    its worker's provider at its stage's tier like any assignment (`journal_mapped`)."""
    journal_mapped(store, connection, stage, selected, lambda provider, tier: (
        f"stage {stage['stage_id']} answers a request addressed to {selected['participant']}, whose worker "
        f"{selected['worker_id']} runs provider {provider}, and no tier map entry serves tier {tier} for it"))


def journal_mapped(store, connection, stage, selected, cause):
    """THE ONE JOURNAL of an assignment no binding set chooses (an addressed answer review; 09Y, the MANUAL research
    operation): the map's selection for SELECTED's provider at the stage's tier (`stage_tier`: its own, else the
    Job's, `start_of`); refused (rolling the reservation back) when the map has no such entry, CAUSE(provider, tier)
    saying why, with the `pool set-tier` exits naming that provider and tier (owner ruling 2026-12-24). Nothing
    without a tier map."""
    held_map = tier_map(store)
    if held_map is None:
        return
    from . import model_catalog
    from .scheduler import stage_record
    record = stage_record(store, stage)
    default = start_of(store, stage.get("work_id"), stage["job_id"])
    tier, reason = stage_tier(record, default)
    provider = {row["worker_id"]: row for row in _workers(store)}[selected["worker_id"]].get("provider")
    selection = model_catalog.tier_selection(held_map, provider, tier)
    if selection is None:
        frozen = facts(store)
        needs = [(provider, tier)] if provider and type(tier) is int else []
        from .. import exits
        raise exits.refusal("refused", "precondition", f"{cause(provider, tier)}; {untiered_fix(frozen, needs=needs)}",
                            untiered_exits(frozen, needs=needs))
    _journal_attempt(store, connection, stage, selected["worker_id"], selection, slot(record), reason, default["tier"])


def model_change(store, attempt_id, earlier):
    """Review r1 C-d (proposal 2.6): why this attempt may not resume the stage's earlier context -- its provider,
    model or level differs from the latest earlier attempt's (a selection against the worker's own composed one
    counts as a change) -- or None."""
    if not earlier:
        return None
    pick = lambda one: None if one is None else (one["provider"], one["requested_model"], one["reasoning_level"])
    now, before = pick(assigned_selection(store, attempt_id)), pick(assigned_selection(store, earlier[-1]))
    if now == before:
        return None
    said = lambda one: "the worker's own selection" if one is None else f"{one[0]} {one[1]}@{one[2]}"
    return f"the assignment's model changed ({said(before)} -> {said(now)}), so its context starts fresh"


def assigned_selection(store, assignment_id):
    """084T: the selection the attempt runs -- provider, tier, `requested_model`, `reasoning_level` and
    `reported_identity`, from the frozen tier map at its reservation -- or None when no selection was applied (the
    worker runs its own composed selection)."""
    held = attempt_record(store, assignment_id) if store is not None else None
    return dict(held["selection"]) if type((held or {}).get("selection")) is dict else None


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
    stage = episodes._stored_pair(store, job_id)[stage_roles.PAIR_SLOTS[0]]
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
    return journal_once(store, identity, KIND_ROUND, {"job_id": job_id, "verdict_id": verdict_id, "attempt_id": live["attempt_id"]},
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
    rows = _run_allocations(store, job_id, (_delivering_key(store, job_id),))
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


def _nomination(store, job_id, work_id, last):
    """Owner ruling 2026-12-17: the Run's trailing no-progress rounds and,
    when there are any and the catalog places a higher tier, the owner's
    exits that nominate it. Nothing here moves the tier. Tiers are compared
    on one scale: a Run whose tier was recorded under another catalog
    version restarts at the start tier, so that is what is compared."""
    stage = next((dict(row) for row in read_rows(store._connection, "stages", equal=(("job_id", job_id),
                                                                                  ("kind", _delivering_key(store, job_id))))), None)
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
    why = {"start": "the instance's start tier", "owner": "the owner's --tier", "stage": "the stage's own tier",
           "re-picked": "re-picked: the bound worker could no longer run it"}.get(record.get("reason"), record.get("reason"))
    return f"Cost tier {record.get('tier')} ({why})"
