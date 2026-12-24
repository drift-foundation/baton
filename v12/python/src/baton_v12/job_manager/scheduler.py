"""Durable pooled worker selection for Job stage episodes.

W71877.  A logical worker is scheduler capacity, not a process or provider
session.  This module records the immutable pool generation and reserves that
capacity before the Worker Manager is asked to issue an offer.  Runtime,
offer, claim, output and cleanup state remain owned by the Worker Manager.
"""

from ..records import read_rows

import json

from ..contracts import ContractRefusal, canonical_text, digest
from ..contracts.errors import name_value
from ..worker_manager import boundaries
from .store import job_signature
from . import cancellation, documents, job_control, model_catalog, profile_choices, stage_roles, submission

__all__ = ["ALLOCATION_STATES", "INTEGRATION_COMPLETED", "LANES", "POOL_SCHEMA",
           "ORDINARY_POOL_SCHEMA", "POOL_SCHEMAS", "ORDINARY_LANES",
           "PUBLICATION_LANE", "OPERATION_LANES", "lane_of",
           "SEPARATION_CLASSES", "PooledManagerOperations", "activate_pool",
           "active_generation", "allocation_of", "allocation_refusal_of", "allocation_rows",
           "own_pool", "pool_workers", "reconcile_allocations", "release",
           "require_recovery", "reserve"]

# W385695 / DESIGN REC-9 moved this to /2, and the version is in the name for
# the reason every other revision in this build carries one: /2 declares a
# DEDICATED DETERMINISTIC PUBLICATION WORKER in a lane of its own, and an
# older binary that read it as /1 would see a worker whose lane it does not
# know and -- worse -- would be asked to serve a publication stage from the
# implementation lane. Refusing an unrecognised pool generation is the refusal
# such a build already has.
#
# /1 IS STILL OWNED, AND THAT IS THE POINT. A deployment that configures the
# two ordinary lanes configures exactly what it always did; `own_pool` reads
# both generations and only /2 may name the publication lane.
ORDINARY_POOL_SCHEMA = "baton.v12.worker-pool/1"
POOL_SCHEMA = "baton.v12.worker-pool/2"
POOL_SCHEMAS = (ORDINARY_POOL_SCHEMA, POOL_SCHEMA)
PUBLICATION_LANE = "publication"
# EVERY LANE THIS SCHEDULER ALLOCATES IN. `ORDINARY_LANES` is the pair a /1
# pool may name, and the publication lane is reserved capacity with its own
# principal that the ordinary implementation lane cannot serve.
#
# 084C1: THESE ARE THE WORKER POOL'S LANE WORDS (a worker keeps its lane until 084B1b), not a stage vocabulary: a
# template stage runs in the producer lane or the review lane by its frozen kind (`pool_lane`), whatever its key or
# role. (A Job's binding is held under its stage's frozen role, `stage_roles.lane`: `binding_role`.)
PRODUCER_LANE, REVIEW_LANE = ORDINARY_LANES = ("implementation", "review")
LANES = (PRODUCER_LANE, PUBLICATION_LANE, REVIEW_LANE)
# WHICH LANE SERVES WHICH OPERATION, AS A TABLE AND NEVER AS A FALLTHROUGH.
# This used to be `"review" if kind == "review" else "implementation"`, which
# is exactly the defect REC-9's contract names twice: a publication stage
# submitted into that expression is OFFERED TO IMPLEMENTATION WORKERS. A
# missing entry is now a refusal rather than a default, so a kind added to the
# vocabulary without a lane is a loud failure at the one place that routes it
# instead of a silent misroute. 084C1: the table holds only the operations that
# are no template stage; a template stage's lane is the lookup's.
OPERATION_LANES = {PUBLICATION_LANE: PUBLICATION_LANE, "research": REVIEW_LANE, "integration": PRODUCER_LANE}
SEPARATION_CLASSES = ("provider-diverse", "same-provider/different-model",
                      "same-provider/same-model-fresh-context")
ALLOCATION_STATES = ("reserved", "recovery-required", "released")
POOL_MEMBERS = ("schema", "variant", "separation_class", "workers")
WORKER_MEMBERS = ("worker_id", "lane", "participant", "profile_name",
                  "profile_digest", "eligible_kinds")
SELECTION_OUTCOMES = ("initial", "preferred", "fallback")
LIVE_STATES = ("reserved", "recovery-required")
# Job 05K: `resume-discarded` is written only after the attempt was ended as
# an abandoned correction -- its runtime proved gone, its cleanup retained --
# and its line restored (`episodes.discard_resumed`), so its capacity returns
# here.
RELEASE_ENDINGS = frozenset({"abandoned-after-restart", "declined", "expired",
                             "claim-refused", "settlement-expired", "resume-discarded"})


def _refuse(message, *, durable=False):
    raise ContractRefusal("integrity", "schema", message, durable=durable)


def _unique(values, what):
    if len(set(values)) != len(values):
        _refuse(f"a worker pool names one {what} per worker; duplicate "
                f"{what} values are not distinct capacity")


def own_pool(document):
    """Own one closed pool document; principals arrive from deployment."""
    taken = boundaries.document(document, "a worker pool",
                                required=POOL_MEMBERS, optional=("stage_image_upgrades", "catalog"))
    if taken["schema"] not in POOL_SCHEMAS:
        _refuse(f"a worker pool is one of "
                f"{', '.join(name_value(one) for one in POOL_SCHEMAS)}; this "
                f"is {name_value(taken['schema'])}")
    generation = taken["schema"]
    # WHICH LANES THIS GENERATION MAY NAME. A /1 document is exactly what it
    # always was; the publication lane is /2's own addition and a /1 pool
    # naming it is refused as the generation mismatch it is rather than
    # quietly admitted because this build happens to know the word.
    admitted_lanes = (LANES if generation == POOL_SCHEMA else ORDINARY_LANES)
    admitted_kinds = (documents.STAGE_KINDS if generation == POOL_SCHEMA
                      else documents.ORDINARY_STAGE_KINDS)
    variant = boundaries.text(taken["variant"], "a pool variant")
    separation = taken["separation_class"]
    if separation not in SEPARATION_CLASSES:
        _refuse(f"a pool separation class is one of "
                f"{', '.join(SEPARATION_CLASSES)}; this is "
                f"{name_value(separation)}")
    workers = taken["workers"]
    if type(workers) is not list or not workers:
        _refuse("a worker pool carries a non-empty workers list")
    owned = []
    for entry in workers:
        worker = boundaries.document(entry, "a configured worker",
                                     required=WORKER_MEMBERS, optional=("provider", "identity", "cost_tier", "reasoning_level"))
        worker_id = boundaries.identity(worker["worker_id"], "a worker id")
        lane = worker["lane"]
        kinds = worker["eligible_kinds"]
        if (lane is None) != (kinds is None):
            _refuse(f"worker {name_value(worker_id)} names a lane and eligible stage kinds together, or (a stage "
                    f"worker, which serves every template stage) neither")
        if lane is None and generation != POOL_SCHEMA:
            _refuse(f"worker {name_value(worker_id)} names no lane, and {name_value(generation)} configures a lane for "
                    f"every worker; a stage worker is {POOL_SCHEMA}'s")
        if lane is not None and lane not in admitted_lanes:
            _refuse(f"worker {name_value(worker_id)} names lane "
                    f"{name_value(lane)} and {name_value(generation)} "
                    f"configures {', '.join(admitted_lanes)}"
                    + (f"; the {PUBLICATION_LANE} lane is "
                       f"{POOL_SCHEMA}'s own and an older pool generation "
                       f"does not reserve its capacity"
                       if lane in LANES else ""))
        participant = boundaries.text(worker["participant"],
                                      "a worker participant")
        profile_name = boundaries.text(worker["profile_name"],
                                       "a worker profile name")
        profile_digest = boundaries.text(worker["profile_digest"],
                                         "a worker profile digest")
        if lane is not None and (type(kinds) is not list or not kinds):
            _refuse(f"worker {name_value(worker_id)} needs at least one "
                    f"eligible stage kind")
        allowed = []
        for kind in kinds or ():
            if kind not in admitted_kinds:
                _refuse(f"worker {name_value(worker_id)} names unknown stage "
                        f"kind {name_value(kind)}; {name_value(generation)} "
                        f"serves {', '.join(admitted_kinds)}")
            expected_lane = lane_of(kind)
            if lane != expected_lane:
                _refuse(f"worker {name_value(worker_id)} is in {lane} lane but "
                        f"names {kind} eligibility; lanes are immutable")
            if kind in allowed:
                _refuse(f"worker {name_value(worker_id)} repeats eligible kind "
                        f"{name_value(kind)}")
            allowed.append(kind)
        owned.append({**({"provider": boundaries.text(worker["provider"], "worker provider")} if "provider" in worker else {}),
                      **({"identity": _identity(worker["identity"], worker_id)} if "identity" in worker else {}),
                      **({"cost_tier": _cost_tier(worker["cost_tier"], worker_id)} if "cost_tier" in worker else {}),
                      **({"reasoning_level": _reasoning_level(worker["reasoning_level"], worker_id)}
                         if "reasoning_level" in worker else {}),
                      "worker_id": worker_id, "lane": lane,
                      "participant": participant,
                      "profile_name": profile_name,
                      "profile_digest": profile_digest,
                      "eligible_kinds": None if lane is None else sorted(allowed)})
    _unique([one["worker_id"] for one in owned], "worker id")
    _unique([one["participant"] for one in owned], "participant")
    # THE DOCUMENT KEEPS ITS OWN GENERATION, for `documents.owned_submission`'s
    # reason: the normalized text is the durable identity an activation is
    # compared against, so rewriting a /1 deployment's pool as /2 would give
    # one configuration two identities and make an already-journalled
    # activation unreplayable the day this build shipped.
    updates = {}
    if "stage_image_upgrades" in taken:
        entries = taken["stage_image_upgrades"]
        if type(entries) is not dict:
            _refuse("stage image upgrades must name stages")
        by_worker = {one["worker_id"]: one for one in owned}
        for stage_id, entry in entries.items():
            boundaries.identity(stage_id, "upgraded stage")
            record = boundaries.document(entry, "stage image upgrade",
                                         required=("kind", "original_name", "original_digest"),
                                         optional=("worker_id", "worker_ids", "eligible_profiles"))
            if ("worker_id" in record) == ("worker_ids" in record):
                _refuse("stage image upgrade requires one worker selector")
            if "eligible_profiles" in record and "worker_ids" not in record:
                _refuse("explicit stage image profile choices require a worker set")
            ids = record.get("worker_ids", [record.get("worker_id")])
            if type(ids) is not list or not ids:
                _refuse("stage image upgrade requires configured workers")
            ids = [boundaries.identity(value, "upgraded worker") for value in ids]
            _unique(ids, "upgraded worker")
            staged = stage_roles.key_stage(record["kind"]) if type(record["kind"]) is str else None
            if staged is None or not (stage_roles.is_producer(staged) or stage_roles.is_review(staged)) or any(
                    key not in by_worker or not worker_serves(by_worker[key], staged) for key in ids):
                _refuse("stage image upgrade does not name a worker for this role")
            updates[stage_id] = {key: boundaries.text(record[key], key) for key in ("kind", "original_name", "original_digest")}
            updates[stage_id].update(profile_choices.own(record))
            updates[stage_id].update({"worker_ids": sorted(ids)} if "worker_ids" in record else {"worker_id": ids[0]})
    return {**({"stage_image_upgrades": updates} if updates else {}),
            **({"catalog": _frozen_catalog(taken["catalog"])} if "catalog" in taken else {}),
            "schema": generation, "variant": variant,
            "separation_class": separation,
            "workers": sorted(owned, key=lambda one: one["worker_id"])}


def _identity(value, worker_id):
    """05C (SCH-3b): a worker's frozen identity; unknown members are null."""
    from .model_catalog import ORDER
    held = boundaries.document(value, "a worker identity", required=ORDER)
    if held["worker"] != worker_id:
        _refuse(f"worker {name_value(worker_id)} carries the identity of worker {name_value(held['worker'])}")
    return {key: (None if held[key] is None else boundaries.text(held[key], "worker identity " + key)) for key in ORDER}


def _cost_tier(value, worker_id):
    """05C (SCH-3c): a worker's frozen cost tier, from the model catalog.
    05Q: tiers are non-negative ordered integers (0 is the reserved tier, used only when asked)."""
    if type(value) is not int or value < 0:
        _refuse(f"worker {name_value(worker_id)} carries cost tier {name_value(value)}; a cost tier is an integer from 0")
    return value


def _reasoning_level(value, worker_id):
    """05Q: a worker's frozen level and whether it was configured or is the
    provider's default."""
    held = boundaries.document(value, "a worker reasoning level", required=("level", "basis"))
    if held["basis"] not in ("configured", "provider-default"):
        _refuse(f"worker {name_value(worker_id)}'s reasoning level basis is configured or provider-default")
    return {"level": boundaries.text(held["level"], "a reasoning level"), "basis": held["basis"]}


def _frozen_catalog(value):
    """05Q, 084T: what a generation froze of its model catalog and its instance's tier map (`model_catalog.frozen`):
    an integer version and start tier, the instance's paths and, from 084T, the tier map (`owned_tier_map`) with the
    tiers it serves. The start tier need not be a served tier (owner 2026-12-21: readiness asks only whether the
    installed templates can run)."""
    from . import model_catalog
    held = boundaries.document(value, "a pool's frozen catalog", required=("version", "start_tier", "tiers", "instance", "overlay"),
                               optional=(model_catalog.TIER_MAP,))
    try:
        tier_map = (model_catalog.owned_tier_map(held[model_catalog.TIER_MAP], "a pool's frozen tier map")
                    if model_catalog.TIER_MAP in held else None)
    except model_catalog.CatalogRefusal as refusal:
        _refuse(str(refusal))
    if (type(held["version"]) is not int or type(held["start_tier"]) is not int or held["start_tier"] < 0
            or type(held["tiers"]) is not list or any(type(one) is not int or one < 0 for one in held["tiers"])
            or any(held[key] is not None and type(held[key]) is not str for key in ("instance", "overlay"))
            or (tier_map is not None and sorted(set(held["tiers"])) != model_catalog.map_tiers(tier_map))):
        # Review r4: no selector placeholder. The document's own instance
        # path when it names one, else the line says what completes it.
        named = held.get("instance") if type(held.get("instance")) is str and held.get("instance") else None
        _refuse("a pool's frozen catalog names an integer version, a start tier from 0, the tiers its tier map serves, "
                "and the instance and overlay paths; refresh the pool from the instance's model catalog and tier map "
                "with " + model_catalog.refresh_line(selector=named))
    return dict(held, tiers=sorted(set(held["tiers"])), **({model_catalog.TIER_MAP: tier_map} if tier_map else {}))


def _principals(principals, workers):
    if type(principals) is not dict:
        _refuse("pool activation needs deployment-resolved principals keyed "
                "by configured participant")
    wanted = {one["participant"] for one in workers}
    if set(principals) != wanted:
        _refuse("pool activation's resolved-principal keys must exactly match "
                "the configured participants")
    return {participant: boundaries.text(principals[participant],
                                          "a canonical principal")
            for participant in sorted(wanted)}


def active_generation(store):
    row = read_rows(store._connection, 'pool_generations', order=('-generation',), limit=1).fetchone()
    return dict(row) if row is not None else None


def active_pool_document(store):
    active = active_generation(store)
    return _inherited(store, json.loads(active["document"])) if active else {}


def _inherited(store, pool):
    """03K: replacement successors read their predecessor's stage image upgrades."""
    from .run_replacement import inherited_stage_upgrades
    return inherited_stage_upgrades(store._connection, pool)


def serves_templates(worker):
    """084L3 (owner Round 12, 2026-12-22: "workers can fulfil any role"): THE ONE RULE for whether WORKER (a
    `pool_workers` row, a pool document's entry, a `worker_shape` or a `cost_tier.binding_sets` worker) takes template
    stages at all: every worker but one configured for operations only (publication, integration, a MANUAL report:
    `OPERATION_LANES`). A configured role restricts nothing else -- not the lane, not the kinds it was composed for."""
    worker = dict(worker)
    if worker.get("lane") is None:
        return True
    kinds = worker.get("eligible_kinds")
    kinds = json.loads(kinds) if isinstance(kinds, str) else kinds
    return worker["lane"] in ORDINARY_LANES and (kinds is None or any(kind not in OPERATION_LANES for kind in kinds))


def home_lane(worker, lane):
    """084L3: whether WORKER (as `serves_templates` reads it) was composed for LANE, or for none (a stage worker) --
    a PREFERENCE among eligible workers (`reserve`, `cost_tier.binding_sets`), never a restriction (owner Round 12)."""
    return worker.get("lane") in (None, lane)


def worker_serves(worker, record):
    """084L (DESIGN SCH-1c storage; owner Round 12): THE ONE RULE for whether a pool WORKER (a `pool_workers` row or a
    pool document's entry) serves the stage whose frozen record is RECORD (`stage_record`): every template stage when
    it takes template stages at all (`serves_templates`), each allocation in the lane its stage's kind selects; an
    operation is served by the lane-bearing workers configured for it."""
    if stage_roles.is_producer(record) or stage_roles.is_review(record):
        return serves_templates(worker)
    kinds = worker["eligible_kinds"]
    kinds = json.loads(kinds) if isinstance(kinds, str) else kinds or []
    return worker["lane"] is not None and worker["lane"] == pool_lane(record) and record["key"] in kinds


def independent(reviewer, producer, diversity=None):
    """05B/05C: THE ONE INDEPENDENCE RULE (`cost_tier._feasible`, creation's review check): whether REVIEWER may review
    what PRODUCER produced -- another worker, participant and principal (each where both name one), and under
    DIVERSITY `required` a recorded vendor (`provider`) other than the producer's."""
    if any(reviewer.get(fact) is not None and reviewer.get(fact) == producer.get(fact)
           for fact in ("worker_id", "participant", "canonical_principal")):
        return False
    return diversity != "required" or (reviewer.get("provider") is not None and producer.get("provider") is not None
                                       and reviewer["provider"] != producer["provider"])


def eligible(worker, job, stage):
    """084L (owner Round 12, 2026-12-22: "workers can fulfil any role, sticky context matters only"): THE ONE WORKER
    ELIGIBILITY -- `(True, None)` or `(False, reason)` -- for discovery, creation and execution alike, on THE ONE
    FEASIBILITY FUNCTION (`cost_tier.binding_sets`). Pure: it reads only its arguments.

    WORKER: `{worker_id, participant, canonical_principal, provider}` (`worker_shape`: `provider` the provider it
    runs). JOB: `{stages, workers, bound, diversity, tier_map, default, produced,
    addressed}` -- the Run's frozen stage records, the pool's workers (shaped as WORKER), its pins `{slot: worker_id}`
    (`cost_tier.slot`: its slot assignments, a pinned source or a creation pin), its provider diversity, the tier map
    its generation froze (None: no tier applies), its default tier, the providers that already produced in it, and
    the participant a pending answer review is addressed to.

    A CONFIGURED ROLE RESTRICTS NOTHING; what decides is the whole Run: no other worker holds STAGE's slot (an
    explicit pin or an existing binding), and some binding set holding WORKER there runs every stage of the Run
    (`binding_sets`: named providers, tiers, review independence -- a reviewer never reviews its own production -- and
    the delivery review's provider: preferred off the producers', required off them under required diversity, owner
    Round 13). AN ADDRESSED ANSWER (02J) is not a binding: the
    technical reviewer keeps the review binding, and the addressed worker is judged by the answer rules
    (`cost_tier.answer_cause`) and its independence from the Run's producers. An operation is not a template stage."""
    from . import cost_tier
    if not (stage_roles.is_producer(stage) or stage_roles.is_review(stage)):
        return False, f"{stage['key']!r} is an operation, not a template stage"
    own = cost_tier.slot(stage)
    bound = dict(job.get("bound") or {})
    workers = {one["worker_id"]: one for one in job["workers"]}
    workers.setdefault(worker["worker_id"], worker)
    records = job["stages"] if any(one["key"] == stage["key"] for one in job["stages"]) else [*job["stages"], stage]
    default = job.get("default") or {"tier": None, "reason": None}
    if job.get("addressed") is not None and job["addressed"] == worker["participant"] and stage_roles.is_review(stage):
        producers = [workers[bound[cost_tier.slot(one)]] for one in records if stage_roles.is_producer(one)
                     and bound.get(cost_tier.slot(one)) in workers]
        if not all(independent(worker, one, job.get("diversity")) for one in producers):
            return False, "it answers for a Run it produced in (a reviewer never reviews its own production)"
        why = cost_tier.answer_cause(stage, worker.get("provider"), job.get("tier_map"), default)
        return (True, None) if why is None else (False, why)
    if bound.get(own) not in (None, worker["worker_id"]):
        return False, f"the Run's {own} binding holds worker {bound[own]!r}"
    bound[own] = worker["worker_id"]
    if cost_tier.binding_sets(records, list(workers.values()), job.get("tier_map"), default, fixed=bound,
                              produced=job.get("produced", ()), diverse=job.get("diversity") == "required"):
        return True, None
    return False, (f"once it takes {stage['key']!r}, no binding set runs every stage of the Run: "
                   + ((cost_tier.infeasible(records, list(workers.values()), job.get("tier_map"), default,
                                            diverse=job.get("diversity") == "required")
                       if job.get("tier_map") is not None else None)
                      or "its other stages have no eligible worker independent of it, of their named provider"))


def worker_shape(one):
    """084L: a configured worker (a deployment's or an install document's entry, `{worker_id, role, deployment, ...}`)
    as `eligible` reads it: its id, no lane (084L3, owner Round 12: a configured role restricts nothing; its routes
    and composition serve every lane, `bootstrap.lanes_of`), participant, principal and the provider its composed
    selection runs (review r4 item 10: the actual provider, never assumed)."""
    deployment = one.get("deployment") or {}
    selection = (deployment.get("provider_contract") or {}).get("selection") or {}
    return {"worker_id": one["worker_id"], "lane": None,
            "participant": deployment.get("participant", one.get("participant")),
            "canonical_principal": deployment.get("principal", one.get("principal")),
            "provider": one.get("provider") or selection.get("provider")}


def template_role(role):
    """084L3 (owner Round 12): THE ONE RULE for whether a worker configured with ROLE takes template stages -- every
    role, or none, but an operation's (publication, integration, a MANUAL report: `OPERATION_LANES`); a configured
    role restricts nothing else."""
    return role not in OPERATION_LANES


def stage_workers(workers):
    """084L3: the configured WORKERS that take template stages (`template_role`)."""
    return [one for one in workers if type(one) is dict and template_role(one.get("role"))]


def eligible_among(workers, records, record, *, bound=None, diversity=None, context=None):
    """084L: THE ONE ELIGIBILITY (`eligible`) over configured WORKERS (a deployment's or an install
    document's entries) for the stage whose frozen record is RECORD of a Run whose records are RECORDS, under its pins
    BOUND (`{slot: worker_id}`), DIVERSITY (else the CONTEXT's) and the Run's CONTEXT (`cost_tier.eligibility_context`:
    tier map, default tier, providers produced, diversity, addressed answer; none for a check made before the Run
    exists): the eligible workers, and the reason of each other one `{worker_id: reason}` -- a worker configured for an
    operation (`stage_workers`) takes no template stage. A worker's provider is the one its composed selection runs
    (`worker_shape`)."""
    shaped = {one["worker_id"]: worker_shape(one) for one in stage_workers(workers)}
    job = dict(context or {}, stages=list(records), workers=list(shaped.values()), bound=dict(bound or {}),
               diversity=diversity or (context or {}).get("diversity"))
    found, reasons = [], {}
    for one in stage_workers(workers):
        ok, why = eligible(shaped[one["worker_id"]], job, record)
        if ok:
            found.append(one)
        else:
            reasons[one["worker_id"]] = why
    return found, reasons


def run_slots(records):
    """084L: THE ONE GROUPING of a Run's template stages (RECORDS, frozen records) by the binding each runs under,
    `{slot: [records]}` (`cost_tier.slot`, `binding_role`): design-code/2's design and implementation share one."""
    from .cost_tier import slot
    held = {}
    for each in records:
        if stage_roles.is_producer(each) or stage_roles.is_review(each):
            held.setdefault(slot(each), []).append(each)
    return held


def run_bindings(store, job_id):
    """084L: the Run's pins as `eligible` reads them -- `{slot: worker_id}` of every slot assignment its Job holds."""
    held = {}
    for name in run_slots(stage_roles.job_stages(store, job_id)):
        found = slot_assignment(store, job_id, name)
        if found is not None:
            held[name] = found["worker_id"]
    return held


def run_diversity(store, job_id):
    """084L3 (owner Round 13): the Run's provider diversity as `eligible` and `cost_tier.binding_sets` read it --
    `required` when any of its stages was created with `--provider-diversity required`, else None (preferred)."""
    from .submission import stages_of
    return "required" if any(dict(row).get("provider_diversity") == "required" for row in stages_of(store, job_id)) else None


def lane_workers(connection, generation, record):
    """084L: the pool rows of GENERATION that serve the stage whose frozen record is RECORD (`worker_serves`), by
    worker id."""
    return [dict(row) for row in read_rows(connection, "pool_workers", equal=(("generation", generation),),
                                           order=("worker_id",)) if worker_serves(row, record)]


def upgrade_allows(change, worker_id, name, digest):
    """Keep declared profile alternatives when one of the original workers changes image."""
    return ("worker_ids" not in change or worker_id in change["worker_ids"] or
            ("eligible_profiles" in change and profile_choices.matches(change, name, digest)))


def effective_stage(stage, pool, allocation=None):
    """An explicitly upgraded stage keeps the profile of every already reserved attempt."""
    change = pool.get("stage_image_upgrades", {}).get(stage["stage_id"])
    if change and "worker_ids" in change and change["kind"] == stage["kind"]:
        if allocation is not None:
            return dict(stage, profile_name=allocation["worker_profile_name"], profile_digest=allocation["worker_profile_digest"])
        members = {(w["profile_name"], w["profile_digest"]) for w in pool["workers"] if w["worker_id"] in change["worker_ids"]}
        members.update((p["profile_name"], p["profile_digest"]) for p in change.get("eligible_profiles", []))
        profiles = [dict(profile_name=name, profile_digest=digest) for name, digest in sorted(members)]
        return dict(stage, **profiles[0], eligible_profiles=profiles)
    if allocation is not None and "eligible_profiles" in stage:
        return profile_choices.selected(stage, dict(profile_name=allocation["worker_profile_name"], profile_digest=allocation["worker_profile_digest"]))
    if not change or (stage["kind"], stage["profile_name"], stage["profile_digest"]) != (
            change["kind"], change["original_name"], change["original_digest"]):
        return stage
    if allocation is not None:
        return dict(stage, profile_name=allocation["worker_profile_name"],
                    profile_digest=allocation["worker_profile_digest"])
    worker = next(one for one in pool["workers"] if one["worker_id"] == change["worker_id"])
    return dict(stage, profile_name=worker["profile_name"], profile_digest=worker["profile_digest"])


def pool_workers(store, generation=None):
    if generation is None:
        active = active_generation(store)
        if active is None:
            return []
        generation = active["generation"]
    return [dict(row) for row in read_rows(store._connection, 'pool_workers', equal=(('generation', generation),), order=('worker_id',))]


def _required_workers(store):
    active = active_generation(store)
    if active is None:
        return []
    rows = {(row["generation"], row["worker_id"]): row
            for row in pool_workers(store, active["generation"])}
    for allocation in store._connection.execute(
            "SELECT DISTINCT generation, worker_id FROM stage_allocations "
            "WHERE allocation_state IN ('reserved', 'recovery-required')"):
        key = (allocation["generation"], allocation["worker_id"])
        if key not in rows:
            row = store._connection.execute(
                "SELECT * FROM pool_workers WHERE generation = ? "
                "AND worker_id = ?", key).fetchone()
            if row is None:
                _refuse(f"live allocation names missing pool worker "
                        f"{name_value(key[1])} in generation {key[0]}")
            rows[key] = dict(row)
    return [rows[key] for key in sorted(rows)]


def activate_pool(store, document, resolved_principals, operations=None):
    """Activate or reattach one immutable generation.

    Repeating the ACTIVE document revalidates every Authority-resolved
    principal and returns the same generation.  A different document creates
    the next generation; live allocations remain bound to their old rows.

    RETURNING DELIBERATELY TO A HISTORICAL VARIANT CREATES A NEW GENERATION,
    and W71877's review [P2] is why.  The digest identifies the immutable
    CONFIGURATION; it is not the identity of the act of activating it.  While
    it was also the operation identity, activating the primary document again
    after a fallback answered generation 1 and left generation 2 active --
    which reads as "the primary is back" while every new reservation still
    goes to the fallback.

    The two questions are separated here.  The operation identity counts how
    many generations already carry this digest, minus the live one when the
    live one IS this document.  An exact retry of the activation that is
    currently active therefore replays, and a deliberate return to a
    configuration that is not active is a new act with a new identity and a
    new generation.
    """
    pool = own_pool(document)
    principals = _principals(resolved_principals, pool["workers"])
    pool_digest = digest(pool)
    active = active_generation(store)
    live_is_this = active is not None and active["digest"] == pool_digest
    carried = store._connection.execute(
        "SELECT COUNT(*) FROM pool_generations WHERE digest = ?",
        (pool_digest,)).fetchone()[0]
    operation_id = ("pool.activate:" + pool_digest[7:] + ":"
                    + str(carried - (1 if live_is_this else 0)))
    signature = job_signature(
        "pool.activate", {"pool": pool, "resolved_principals": principals})
    if live_is_this:
        rows = list(store._connection.execute(
            "SELECT participant, canonical_principal FROM pool_workers "
            "WHERE generation = ? ORDER BY participant",
            (active["generation"],)))
        held = {row["participant"]: row["canonical_principal"] for row in rows}
        if held != principals:
            _refuse("the persisted pool generation resolves a participant to "
                    "another canonical principal; attachment refuses rather "
                    "than rewriting capacity identity")

    # 07H: which Runs are terminal (they pin no worker) is read before the
    # transaction (`run_states` reads stage state, observed through `operations`),
    # and only when a binding would otherwise strand; a terminal Run stays terminal.
    from .admission_drain import bound_runs, terminal_runs, validate_pool
    try:
        validate_pool(store, pool, principals, frozenset())
        settled = frozenset()
    except ContractRefusal:
        settled = terminal_runs(store, bound_runs(store), operations)

    def perform(connection):
        # RE-READ UNDER THE LOCK, because the selection above is a pre-lock
        # observation: another manager may have activated something between
        # that read and this transaction, and the ACTIVE generation is what
        # decides whether this call is a revalidation or a new act.
        validate_pool(store, pool, principals, settled)
        found = connection.execute(
            "SELECT * FROM pool_generations ORDER BY generation DESC LIMIT 1"
        ).fetchone()
        if found is not None and found["digest"] == pool_digest:
            generation = found["generation"]
            rows = list(connection.execute(
                "SELECT participant, canonical_principal FROM pool_workers "
                "WHERE generation = ? ORDER BY participant", (generation,)))
            held = {row["participant"]: row["canonical_principal"]
                    for row in rows}
            if held != principals:
                _refuse("the persisted pool generation resolves a participant "
                        "to another canonical principal; attachment refuses "
                        "rather than rewriting capacity identity")
            return _generation_document(found)
        generation = connection.execute(
            "SELECT COALESCE(MAX(generation), 0) + 1 FROM pool_generations"
        ).fetchone()[0]
        activated_at = store._now()
        connection.execute(
            "INSERT INTO pool_generations (generation, variant, "
            "separation_class, document, digest, activated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (generation, pool["variant"], pool["separation_class"],
             canonical_text(pool), pool_digest, activated_at))
        for worker in pool["workers"]:
            connection.execute(
                "INSERT INTO pool_workers (generation, worker_id, lane, "
                "participant, canonical_principal, profile_name, "
                "profile_digest, eligible_kinds) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (generation, worker["worker_id"], worker["lane"],
                 worker["participant"], principals[worker["participant"]],
                 worker["profile_name"], worker["profile_digest"],
                 None if worker["eligible_kinds"] is None else canonical_text(worker["eligible_kinds"])))
        return {"generation": generation, "variant": pool["variant"],
                "separation_class": pool["separation_class"],
                "digest": pool_digest, "activated_at": activated_at}

    return store.transact(operation_id, "pool.activate", signature, perform)


def _generation_document(row):
    return {member: row[member] for member in
            ("generation", "variant", "separation_class", "digest",
             "activated_at")}


def _snapshot_allocations(store, equal=()):
    from ..records import Records
    connection = store._connection
    if not isinstance(connection, Records):
        return None
    if 'status_allocations' not in connection.tables:
        generations = {row['generation']: row for row in read_rows(connection, 'pool_generations')}
        workers = {(row['generation'], row['worker_id']): row for row in read_rows(connection, 'pool_workers')}
        connection.tables['status_allocations'] = [dict(row, variant=generations[row['generation']]['variant'],
            separation_class=generations[row['generation']]['separation_class'], generation_digest=generations[row['generation']]['digest'],
            worker_profile_name=workers[row['generation'], row['worker_id']]['profile_name'],
            worker_profile_digest=workers[row['generation'], row['worker_id']]['profile_digest'])
            for row in read_rows(connection, 'stage_allocations')
            if row['generation'] in generations and (row['generation'], row['worker_id']) in workers]
    return [dict(row) for row in read_rows(connection, 'status_allocations', equal=equal, order=('reserved_at', 'assignment_id'))]


def allocation_rows(store, stage_id=None):
    rows = _snapshot_allocations(store, () if stage_id is None else (('stage_id', stage_id),))
    if rows is not None:
        return rows
    sql = ("SELECT allocation.*, generation.variant, "
           "generation.separation_class, generation.digest AS generation_digest, "
           "worker.profile_name AS worker_profile_name, "
           "worker.profile_digest AS worker_profile_digest "
           "FROM stage_allocations allocation "
           "JOIN pool_generations generation USING (generation) "
           "JOIN pool_workers worker ON worker.generation = allocation.generation "
           "AND worker.worker_id = allocation.worker_id")
    operands = ()
    if stage_id is not None:
        sql += " WHERE allocation.stage_id = ?"
        operands = (stage_id,)
    sql += " ORDER BY allocation.reserved_at, allocation.assignment_id"
    return [dict(row) for row in store._connection.execute(sql, operands)]


def allocation_of(store, assignment_id):
    rows = _snapshot_allocations(store, (('assignment_id', assignment_id),))
    if rows is not None:
        return rows[0] if rows else None
    row = store._connection.execute(
        "SELECT allocation.*, generation.variant, "
        "generation.separation_class, generation.digest AS generation_digest, "
        "worker.profile_name AS worker_profile_name, "
        "worker.profile_digest AS worker_profile_digest "
        "FROM stage_allocations allocation "
        "JOIN pool_generations generation USING (generation) "
        "JOIN pool_workers worker ON worker.generation = allocation.generation "
        "AND worker.worker_id = allocation.worker_id "
        "WHERE allocation.assignment_id = ?",
        (assignment_id,)).fetchone()
    return dict(row) if row is not None else None


def allocation_refusal_of(store, assignment_id):
    row = read_rows(store._connection, 'operations', columns=('state', 'refusal'), equal=(('operation_id', 'allocation.reserve:' + assignment_id),)).fetchone()
    return (None if row is None or row["state"] != "refused"
            else json.loads(row["refusal"]))


def lane_of(kind):
    """THE LANE THAT SERVES ONE STAGE KIND, from the table and nowhere else.

    A KIND WITH NO ENTRY IS A REFUSAL. The old expression answered
    `implementation` for everything that was not a review, so the day a
    publication stage became submittable it would have been routed to the
    workers that run implementations -- which is "never map publication to
    implementation by default", and it would have happened without one line
    of this module changing. A table refuses instead, here, where the routing
    decision is made.
    """
    lane = pool_lane(stage_roles.key_stage(kind))
    if lane is None:
        raise ContractRefusal(
            "integrity", "schema",
            f"this scheduler allocates {', '.join(LANES)} capacity and holds "
            f"no lane for a {name_value(kind)} stage; a stage kind with no "
            f"lane is not routed to whichever lane happens to be the default")
    return lane


class _ConnectionStore:
    """084C1: what the frozen stage lookup reads of a store -- its connection, nothing else -- for the readers here
    that are handed a connection (a reservation's transaction; `manual_direction`'s exclusions)."""
    __slots__ = ("_connection",)

    def __init__(self, connection):
        self._connection = connection


def stage_record(store, stage, stages=None):
    """084C1: THE FROZEN RECORD of one stage row (its `job_id` and its key, `kind`): the Job's own record
    (`stage_roles.job_stages`, or STAGES when the caller already read them); an operation that is no template stage
    (publication, integration, research) is its key's own record, neither producer nor review; so is a stage row
    naming no Job (084L3: an operand read by its key alone)."""
    held = (stage_roles.job_stages(store, stage["job_id"]) if dict(stage).get("job_id") else ()) if stages is None else stages
    return stage_roles.stage_of(held, stage["kind"]) or stage_roles.key_stage(stage["kind"])


def delivers(store, stage):
    """084D1: THE ONE READING of whether a stage row is its Job's DELIVERING producer (`stage_roles.delivering`), by
    the Job's frozen records and never its key: the producer the delivery review consumes, whose candidate takes the
    managed verification gate. Every other producer's checkpoint is intermediate. A row naming no Job delivers
    nothing."""
    if not dict(stage).get("job_id"):
        return False
    records = stage_roles.job_stages(store, stage["job_id"])
    return stage_record(store, stage, records) is stage_roles.delivering(records)


def binding_role(store, job_id, key):
    """084C1, 084T: the role a Job's binding of the stage keyed KEY is held under (`role_assignments.role`): that
    stage's SLOT (`cost_tier.slot`) -- its frozen lane, or for a stage naming `provider` the lane at that provider. A
    lane or slot word given for a key reads as itself."""
    from .cost_tier import slot
    return slot(stage_record(store, {"job_id": job_id, "kind": key}))


def pool_lane(record):
    """084C1: the pool lane that serves one frozen stage record: by its kind for a template stage, the operation
    table's entry for an operation (None when it has none)."""
    if stage_roles.is_producer(record):
        return PRODUCER_LANE
    if stage_roles.is_review(record):
        return REVIEW_LANE
    return OPERATION_LANES.get(record["key"])


def stage_lane(store, stage):
    """084C1: the pool lane that serves one stage row, read from its Job's frozen record (`lane_of` refuses a kind
    with none)."""
    return pool_lane(stage_record(store, stage)) or lane_of(stage["kind"])


def stage_keys(store, job_id, *questions):
    """084C1: the keys of a Job's stages, from its frozen records, that any of QUESTIONS (lookup predicates such as
    `stage_roles.is_producer`) answers true for, in order."""
    return tuple(one["key"] for one in stage_roles.job_stages(store, job_id) if any(ask(one) for ask in questions))


def lane_keys(store, job_id, role):
    """084C1: the keys of a Job's stages whose binding is held under ROLE (a binding slot, `binding_role`)."""
    from .cost_tier import slot
    return stage_keys(store, job_id, lambda one: slot(one) == role)


def integration_operation(store, stage):
    """084D1 (review r1, C-c): whether a stage row is the INTEGRATION OPERATION (`stage_roles.is_operation`) -- its key
    with no template stage behind it, read from its Job's frozen record, so a team's producer keyed `integration` is
    an ordinary producer. The record is read only for that key; a row naming a Job STORE does not hold (or no store)
    is read by its key alone, so the binding's own refusal names that Job."""
    if stage.get("kind") != "integration":
        return False
    if store is None or (dict(stage).get("job_id") and not stage_roles.holds(store, stage["job_id"])):
        return True
    return stage_roles.is_operation("integration", "integration", stage_record(store, stage))


def _is_publication(record):
    """084C1 (review r1, 9): the recovery's publication OPERATION -- no template stage, whatever a template keys."""
    return record["key"] == PUBLICATION_LANE and pool_lane(record) == PUBLICATION_LANE


def _exclusions(connection, stage, excluded):
    excluded = excluded or {}
    worker_ids = set(excluded.get("worker_ids", ()))
    participants = set(excluded.get("participants", ()))
    principals = set(excluded.get("principals", ()))
    reader = _ConnectionStore(connection)
    stages = stage_roles.job_stages(reader, stage["job_id"])
    record = stage_record(reader, stage, stages)
    if stage_roles.is_producer(record):
        from .cost_tier import slot
        reviewing = sorted({slot(one) for one in stages if stage_roles.is_review(one)})
        for row in read_rows(connection, "role_assignments", equal=(("job_id", stage["job_id"]),),
                             within=(("role", reviewing),)):
            worker_ids.add(row['worker_id'])
            participants.add(row['participant'])
            principals.add(row['canonical_principal'])
    if stage_roles.is_review(record):
        # W385695 / DESIGN REC-9: EVERY PRODUCER OF THE CANDIDATE THIS REVIEW
        # IS ABOUT, and for a publication recovery that is TWO Jobs' worth.
        #
        # The reviewer must be independent of the original implementation
        # principal AND of the publication principal -- REC-9's own
        # requirement, and the contract's sentence that "a new Job must not
        # erase the original producer exclusion". The original implementation
        # ran under the FAILED Job, which is not this stage's Job at all, so
        # an exclusion scoped to `stage["job_id"]` alone would hand a recovery
        # review to the very worker whose output it is judging.
        producing = job_control.run_lineage_in(connection, stage["job_id"])
        prior = _prior_producer_job(connection, stage["job_id"])
        if prior is not None:
            producing.append(prior)
        producers = {row["stage_id"] for job in producing for row in read_rows(connection, "stages",
            equal=(("job_id", job),), within=(("kind", stage_keys(reader, job, stage_roles.is_producer, _is_publication)),))}
        for row in read_rows(connection, "stage_allocations", within=(("stage_id", producers),)):
            worker_ids.add(row["worker_id"])
            participants.add(row["participant"])
            principals.add(row["canonical_principal"])
    return worker_ids, participants, principals


def _prior_producer_job(connection, job_id):
    """The FAILED Job whose output a recovery Job publishes, or None.

    READ FROM THE DURABLE ADMISSION RECORD and never from a name pattern: the
    recovery Job's identity is derived from an owner decision id, and deriving
    the prior Job back out of a string would be this module inventing a
    lineage the admission already wrote down. An ordinary Job has no such
    record and answers None, which is the ordinary case.
    """
    from .publication_recovery import prior_job_in

    return prior_job_in(connection, job_id)


PREDECESSOR_ATTEMPTS = "predecessor_attempts"


def _still_planned(connection, store, stage, assignment_id):
    """The view that found this stage eligible still names the current attempts.

    Called inside the reservation transaction, after replay. The target stage
    and every declared predecessor must still be answered by the exact
    attempts the sweep planned from. A pair writer replaces the dependent
    attempt, but a predecessor in another Job reopens without touching it.
    The observations are preconditions and never enter the signature.
    """
    from .episodes import live_of

    def refuse(message):
        raise ContractRefusal("refused", "precondition", message)

    current = live_of(store, stage["stage_id"])
    if current is None or current["attempt_id"] != assignment_id:
        refuse(f"worker reservation names a superseded attempt of stage "
               f"{name_value(stage['stage_id'])}")
    row = connection.execute("SELECT depends_on FROM stages WHERE stage_id = ?",
                             (stage["stage_id"],)).fetchone()
    declared = sorted({documents.stage_id(gate["job_id"], gate["kind"])
                       for gate in json.loads(row["depends_on"])})
    if not declared:
        return
    planned = stage.get(PREDECESSOR_ATTEMPTS)
    if type(planned) is not dict or sorted(planned) != declared:
        refuse(f"stage {name_value(stage['stage_id'])} has no exact "
               f"predecessor attempts from the view that found it eligible")
    for stage_id in declared:
        live = live_of(store, stage_id)
        if planned[stage_id] is None or live is None \
                or live["attempt_id"] != planned[stage_id]:
            refuse(f"predecessor {name_value(stage_id)} of stage "
                   f"{name_value(stage['stage_id'])} changed after the "
                   f"view that found it eligible")


def hard_eligible(store, stage):
    """05C review 2: the workers the cost-tier plan chooses among -- every
    hard rule (profile, independence, nominated provider, required
    diversity) applied, the tier not yet. A read; never refuses on empty."""
    return _eligible_workers(store, stage, before_tier=True)


def _eligible_workers(store, stage, excluded=None, *, before_tier=False, slot_only=False, settled=None):
    """Shared reservation/status eligibility; this read never reserves a worker. SLOT_ONLY (084T): only the facts of
    the stage itself -- lane, profile, image upgrade and independence -- that a binding set's other slots are held to
    before their stage runs (`cost_tier.narrow`); nothing an attempt or its authors decide."""
    connection = store._connection
    assignment_id = stage.get("attempt_id")
    active = active_generation(store)
    if active is None:
        raise ContractRefusal("refused", "precondition",
                              "no worker pool generation is active")
    generation = active["generation"]
    pool = _inherited(store, json.loads(active["document"]))
    change = pool.get("stage_image_upgrades", {}).get(stage["stage_id"], {})
    required = effective_stage(stage, pool) if "worker_ids" in change else stage
    lane = stage_lane(store, stage)
    # 084L (owner Round 12): A CONFIGURED ROLE RESTRICTS NOTHING -- a template stage takes any worker of its lane, a
    # stage worker (no lane) any, whatever kinds it was composed for or whether a tier map is frozen
    # (`worker_serves`); an operation keeps the workers configured for it.
    record = stage_record(store, stage)
    workers = [row for row in lane_workers(connection, generation, record)
        if upgrade_allows(change, row["worker_id"], row["profile_name"], row["profile_digest"])
        and profile_choices.matches(required, row["profile_name"], row["profile_digest"])]
    excluded_workers, excluded_participants, excluded_principals = \
        _exclusions(connection, stage, excluded)
    eligible = [worker for worker in workers
                if worker["worker_id"] not in excluded_workers
                and worker["participant"] not in excluded_participants
                and worker["canonical_principal"] not in excluded_principals]
    # 05B: EACH FILTER'S SURVIVORS, in the order they run, so an empty set
    # can say which frozen fact emptied it (`admission_impossible`).
    survivors = [("profile", list(workers)), ("independence", list(eligible))]
    if slot_only:
        return eligible
    from . import owner_phase_start, manual_direction
    chosen = owner_phase_start.for_attempt(store, stage['job_id'], assignment_id)
    if chosen and chosen.get('provider') is not None:
        nominated = {w['worker_id'] for w in manual_direction.provider_workers(store, stage, chosen['provider'])}
        eligible = [w for w in eligible if w['worker_id'] in nominated]
        survivors.append(("nominated-provider", list(eligible)))
    ranks, hard_excluded = provider_ranking(store, stage, workers)
    eligible = [worker for worker in eligible if worker["worker_id"] not in hard_excluded]
    survivors.append(("provider-diversity", list(eligible)))
    if before_tier:
        return eligible
    # 02J (D-ah): AN ANSWER REVIEW RUNS AS THE PARTICIPANT THE REQUEST WAS
    # ADDRESSED TO. Any other reviewer would be delivered the question, spend
    # its turn and then be refused at `native_handoffs.commit_answer`, which
    # holds the ending with nothing concluded and nothing posted.
    from .native_handoffs import pending_answer_destination
    destination = pending_answer_destination(store, stage)
    if destination is not None:
        eligible = [worker for worker in eligible if worker["participant"] == destination]
        # 084T (review r2 C-b): and only what the Run may run there -- its tier map entry, its named provider.
        from . import cost_tier
        eligible, answer_cause, needs = cost_tier.answer_candidates(store, stage, eligible)
        if answer_cause is not None:
            # Owner ruling 2026-12-24: the same structured refusal as a template stage's -- the stack's stop, each
            # lacking entry's own `pool set-tier`, then the start, as exits (`cost_tier.untiered_exits`).
            held_exits = cost_tier.untiered_exits(cost_tier.facts(store), needs=needs) if needs else None
            refusal = ContractRefusal("refused", "precondition", f"stage {name_value(stage['stage_id'])} answers a "
                                      f"request addressed to {name_value(destination)}, and {answer_cause}")
            refusal.impossible = _decision("cost-tier", stage["stage_id"],
                                           f"it answers a request addressed to {destination}, and {answer_cause}",
                                           [SET_TIER_FIX, CANCEL_FIX], cost_tier.UNTIERED_SET_ADVICE if needs else None,
                                           held_exits)
            if held_exits:
                from .. import exits as carried_exits
                carried_exits.attach(refusal, held_exits)
            raise refusal
        if not eligible:
            # SAY WHICH FACT REMOVED IT, in the order the filters ran above.
            addressed = lambda rows: [w for w in rows if w["participant"] == destination]
            pooled = addressed(lane_workers(connection, generation, record))
            if not pooled:
                why = (f"no {lane} worker in the active pool serves that "
                       f"participant; configure the native handoff routing "
                       f"reviewer as a {lane} worker")
            elif not addressed(workers):
                why = (f"its {lane} worker is not eligible for this stage's "
                       f"kind, image upgrade or profile "
                       f"{name_value(stage['profile_name'])}")
            elif not [w for w in addressed(workers)
                      if w["worker_id"] not in excluded_workers
                      and w["participant"] not in excluded_participants
                      and w["canonical_principal"] not in excluded_principals]:
                why = ("it is excluded by the independence rules for this "
                       "Job's producers or by an explicit exclusion")
            elif chosen and chosen.get("provider") is not None and not [
                    w for w in addressed(workers) if w["worker_id"] in nominated]:
                why = (f"the owner's start nominated provider "
                       f"{name_value(chosen['provider'])}, which that "
                       f"participant's worker does not run")
            else:
                why = ("it is excluded by the required provider-diversity "
                       "ranking")
            refusal = ContractRefusal(
                "refused", "precondition",
                f"stage {name_value(stage['stage_id'])} answers a request "
                f"addressed to {name_value(destination)}, and {why}")
            # 05B: no busy capacity decided this either; it is a decision.
            refusal.impossible = _decision("answer-destination", stage["stage_id"],
                                           f"it answers a request addressed to {destination}, and {why}", [CANCEL_FIX])
            raise refusal
    # 05C, 084T (SCH-3c): THE BINDING SET AND THE TIER, after the hard rules and the SCH-3b floor and never instead
    # of them (`cost_tier.narrow`). An answer review is addressed, not chosen.
    tiering = None
    if destination is None and eligible:
        from . import cost_tier
        eligible, tiering = cost_tier.narrow(store, stage, eligible, settled=settled)
        survivors.append(("cost-tier", list(eligible)))
    if not eligible:
        # 05B (owner 2026-12-16): AN EMPTY CANDIDATE SET IS NEVER A WAIT. No
        # filter above reads busy capacity, so nothing can free up: only an
        # owner act (a pool change, a cancellation) changes the answer.
        impossible = _emptied(store, stage, lane, generation, survivors, chosen, tiering)
        if role_assignment(store, stage["job_id"], stage["kind"]) or stage.get("provider_diversity") == "required" or hard_excluded or tiering:
            refusal = ContractRefusal("refused", "precondition", impossible["message"])
        else:
            refusal = ContractRefusal(
                "policy", "profile-uncertified",
                f"stage {name_value(stage['stage_id'])} has no eligible "
                f"{lane} worker for profile "
                f"{name_value(stage['profile_name'])}/"
                f"{name_value(stage['profile_digest'])} after hard "
                f"independence exclusions", durable=True)
        refusal.impossible = impossible
        if impossible.get("exits"):
            # 09L (review r2): THE RAISED REFUSAL CARRIES THE DECISION'S EXITS, attached once here, so every layer that
            # reports it (`manager._reason`, `exits.carried`) prints the same commands.
            from .. import exits as carried_exits
            carried_exits.attach(refusal, impossible["exits"])
        raise refusal
    return generation, lane, eligible, ranks, tiering


# 05B: the owner's exits for each class of impossible admission. Each fix is
# ONE installed command (tests parse every one against the installed parsers);
# prose goes in `advice`. Surfaces substitute <job>, <run> and keep the other
# placeholders. A frozen selection is corrected only by a new Run with a new
# selection; on this build that is a cancelled Run and a new Job
# (`CORRECTED_RUN_FIXES`), so a later `replace-run` selection option changes
# that one tuple.
CANCEL_FIX = "job cancel <job> --reason <reason>"
CREATE_FIX = ("job create "
              "--project <project> --task <task> --statement <statement> --acceptance <criterion> "
              "--job-scope <path> --review-profile <profile-of-another-provider> --template <template> --schedule")
CORRECTED_RUN_FIXES = (CANCEL_FIX, CREATE_FIX)
CORRECTED_RUN_ADVICE = ("cancel this Run, then create the work again with a review profile of another provider, "
                        "or with --provider-diversity preferred in place of --review-profile; job replace-run "
                        "reuses this Run's frozen selection and would wait the same way")


# 084T: the tier map entry a stage no binding set can run needs (`pool set-tier`, then a fresh pool generation).
SET_TIER_FIX = model_catalog.set_tier_text()
WITHDRAW_START_FIX = ("run withdraw-start <run> --instance <instance> --start-operation <start-request-id> "
                      "--reason <reason> --request-id <new-uuid>")


def _reopen_fix(worker_id):
    return f"pool reopen-worker {worker_id} --instance <instance> --request-id <new-uuid>"


def _reassign_fix(kind, worker_id):
    return (f"run reassign-worker <run> --instance <instance> --role {kind} --worker <eligible-worker> "
            f"--expected-worker {worker_id} --request-id <new-uuid>")


def temp_space_wait(store, stage, policy):
    """05J: why a ready stage with a free worker still waits for, or can never
    get, its disk temp space; None when it fits. Display-only: the scheduler
    decides under its reservation transaction.

    WHAT IT PROJECTS IS THE REAL THING: the installed policy (storage, bytes
    and the complete command, resolved now), and the ACTUAL live reservations
    -- the ledger's rows, which a status snapshot carries instance-wide
    (`temp_space_ledger.snapshot`) -- each with what this manager measured it
    using. Blockers are named by attempt id. A remedy is one complete command
    generated from the manager's policy (`remedies` / `fixes`, carried apart
    from every sentence so it is shown verbatim on its own line) or the
    explicit statement that none exists (`no_fix`); no placeholder.

    WAITING, NOT DECISION, WHENEVER ENDINGS WILL FREE IT: the bytes the live
    and the ended-but-unreclaimed attempts occupy come back when they end
    and are reclaimed, so a shortage they cover (or one that cannot be told
    because a root is unmeasurable) is a wait. Only a storage that could not
    hold the setting even then needs the owner."""
    from ..worker_manager import temp_space as sizing
    from . import temp_space_ledger
    if policy is None:
        return None
    projected = {"storage": policy.storage}
    try:
        size, command = policy.setting()
        projected.update(bytes=size, command=command)
        live = temp_space_ledger.live(store._connection, exclude=stage["attempt_id"])
        waiting = temp_space_ledger.ended(store._connection)
        found = sizing.assessment(policy.storage, size, command, live, waiting)
        projected.update({name: found[name] for name in ("free", "reserved", "room", "reclaimable")})
        projected["reservations"] = found["holders"]
        # Round 7b: a settled attempt's scratch is emptied. Bytes an emptying
        # could NOT remove are not reclaimed and are not said to be: they are
        # still on the disk (the free reading above already counts them), and
        # the ledger keeps each remainder open, emptied again every sweep.
        # Round 8: EVERY remainder of the Job store is named -- whichever
        # attempt left it -- with the directory it is in (absolute, as the
        # manager derives it) and the reason it is still there NOW.
        kept = sorted(temp_space_ledger.remaining(store), key=lambda one: one["attempt_id"])
        projected["retained"] = [{"attempt_id": one["attempt_id"], "bytes": one["retained"], "why": one["why"],
                                  "scratch": one["scratch"]} for one in kept]
        if found["fits"]:
            return None
        if kept:
            def said(one):
                return (f"{one['attempt_id']} keeps "
                        + ("an amount the manager could not measure" if one["retained"] is None
                           else f"{one['retained']} bytes")
                        + (f" in {one['scratch']}" if one["scratch"] else " in its scratch")
                        + (f" ({one['why']})" if one["why"] else ""))
            found["cause"] += ("; settled attempts still keep temp space the manager could not remove yet (their "
                               "reservations stay held and counted, and it empties those scratches again on "
                               "every tick): " + "; ".join(said(one) for one in kept[:8])
                               + (f"; and {len(kept) - 8} more" if len(kept) > 8 else ""))
        blockers = sorted({one["attempt_id"] for one in found["holders"]} | set(waiting))
        if blockers and found["recoverable"]:
            # It fits once the named attempts end and are reclaimed.
            return dict(state="WAITING", workers=[], blockers=blockers, temp_space=projected,
                        remedies=[] if found["fix"] is None else [found["fix"]],
                        no_fix=found["no_fix"],
                        reason=found["cause"] + "; it is admitted when attempts "
                        + ", ".join(blockers[:8]) + (f" and {len(blockers) - 8} more" if len(blockers) > 8 else "")
                        + " end and their temp space is reclaimed"
                        + ("; a smaller setting would admit it now" if found["fix"] else ""))
        cause, fixes, absent = found["cause"], ([] if found["fix"] is None else [found["fix"]]), found["no_fix"]
    except ContractRefusal as refusal:
        # The setting or the storage itself is unusable. Its fix, when one
        # exists, is the refusal's own structured command.
        fix = getattr(refusal, "temp_space_fix", None)
        cause, fixes, absent = refusal.message, ([] if fix is None else [fix]), "no supported command fixes this"
    advice = (f"free disk space on {policy.storage}, or cancel this Job"
              + ("" if fixes else f"; no command is printed: {absent}"))
    decision = _decision("temp-space", stage["stage_id"], cause, fixes, advice)
    decision["alternatives"] = True
    decision["temp_space"] = projected
    decision["no_fix"] = None if fixes else absent
    decision["message"] = (f"stage {name_value(stage['stage_id'])} cannot be admitted: {cause}. Owner decision "
                           f"needed ({advice})" + (": run this:\n  1. " + fixes[0] if fixes else ""))
    return decision


def fix_spellings():
    """Every fix command form this module can name (tests parse each one)."""
    return [CANCEL_FIX, *CORRECTED_RUN_FIXES, WITHDRAW_START_FIX, SET_TIER_FIX, _reopen_fix("<worker-id>"),
            _reassign_fix(REVIEW_LANE, "<bound-worker>"), _add_worker_fix(REVIEW_LANE), _add_worker_fix(PRODUCER_LANE)]


def _add_worker_fix(lane):
    """080 (review r3 K): the one add-worker command (`templates.add_worker_words`), its level included."""
    from . import templates
    return " ".join(templates.add_worker_words(lane, "<instance>"))


def _decision(filter_name, stage_id, cause, fixes, advice=None, exits=None):
    """R144: EXITS, when given, are the decision's instance-resolved commands as data (`baton_v12.exits`), beside the
    05B fix templates; readers print each argv verbatim (`job_observation.impossible_commands`)."""
    from .. import command_line
    fixes = list(fixes)
    # 09L: a decision whose only commands are its exits names those (`command_line.named`, templates labelled).
    shown = fixes or [command_line.named(one["command"], one.get("fill")) if one["command"] else one["text"]
                      for one in exits or []]
    message = (f"stage {name_value(stage_id)} can never be admitted as frozen: {cause}. Owner decision needed"
               + (f" ({advice})" if advice else "") + ": " + " | ".join(shown))
    return dict(state="DECISION", filter=filter_name, stage_id=stage_id, cause=cause, fixes=fixes,
                **({"advice": advice} if advice else {}), **({"exits": exits} if exits else {}), message=message)


def _profiles_of(stage):
    return sorted({p["profile_name"] for p in stage.get("eligible_profiles", [stage])})


def _emptied(store, stage, lane, generation, survivors, chosen, tiering=None):
    """05B: which frozen filter emptied this stage's candidate set, as text and fixes."""
    kind, stage_id = stage["kind"], stage["stage_id"]
    profiles = ", ".join(_profiles_of(stage))
    at = next((index for index, (name, rows) in enumerate(survivors) if not rows), None)
    emptied = survivors[at][0] if at is not None else "provider-diversity"
    before = survivors[at - 1][1] if at else survivors[-1][1]
    held_exits = None
    if emptied == "profile":
        pooled = lane_workers(store._connection, generation, stage_record(store, stage))
        cause = (f"no {lane} worker in the active pool carries its frozen profile ({profiles})" if pooled
                 else f"the active pool has no {lane} worker that serves {kind}")
        fixes, advice = [_add_worker_fix(lane), CANCEL_FIX], f"add a {lane} worker carrying profile {profiles}, or cancel"
    elif emptied == "independence":
        cause = (f"every {lane} worker carrying its frozen profile ({profiles}) produced this Run's work or shares a "
                 f"producer's participant or principal, and review must be independent")
        fixes, advice = [_add_worker_fix(lane), CANCEL_FIX], f"add an independent {lane} worker carrying profile {profiles}, or cancel"
    elif emptied == "nominated-provider":
        cause = (f"the owner's Start nominated provider {chosen.get('provider')}, which no eligible {lane} worker runs")
        fixes, advice = [WITHDRAW_START_FIX, CANCEL_FIX], None
    elif emptied == "cost-tier" and (tiering or {}).get("locked"):
        # 084L4 (review r1 EDGE): only locked or closed workers of another slot could complete the Run: their unlock.
        from . import worker_lock
        return _locked_decision(store, stage, lane, sorted({w for group in tiering["locked"] for w in group}),
                                worker_lock.applying(store), groups=tiering["locked"])
    elif emptied == "cost-tier":
        # 084T (SCH-3c): no binding set of the pool and its frozen tier map runs every stage. Not a wait: no busy
        # worker would ever make one; a tier map entry or a worker in a fresh pool generation does.
        from . import cost_tier
        cause, advice = cost_tier.empty_cause(stage, tiering, lane, profiles)
        held_exits = cost_tier.empty_exits(tiering)
        # 05Q (review r4): a Run waiting for its refreshed pool's activation
        # is not helped by another worker.
        fixes = ([CANCEL_FIX] if (tiering or {}).get("awaits") else [_add_worker_fix(lane), CANCEL_FIX]
                 if (tiering or {}).get("unbound") else [SET_TIER_FIX, _add_worker_fix(lane), CANCEL_FIX])
        if (tiering or {}).get("never") is not None:
            # 09L (Drift 00D): no tier map entry and no added worker can admit it (`cost_tier.frozen_never`): neither
            # is offered; its exits, as argv data, are the draft candidate, this Run's cancellation and a successor Run
            # at each tier a fresh binding runs whole (`cost_tier.never_exits`). No 05B template beside them.
            fixes, held_exits = [], cost_tier.never_exits(store, stage, tiering["never"])
    else:
        # 05C (SCH-3b): required diversity is a floor at the VENDOR level.
        pool = {w["worker_id"]: w for w in active_pool_document(store).get("workers", [])}
        frozen = sorted({str(identity_of(pool.get(row["worker_id"]))["vendor"]) for row in before})
        records = stage_roles.job_stages(store, stage["job_id"])
        if stage_record(store, stage, records) is stage_roles.delivering(records):
            cause = (f"provider diversity is required and every eligible implementation worker runs the sticky reviewer's "
                     f"vendor ({', '.join(frozen)})")
        else:
            producer = [author["vendor"] for author in _producer_identities(store, stage)]
            if not producer or None in producer:
                cause = (f"provider diversity is required and the implementer's vendor is not recorded, so no {lane} "
                         f"worker carrying its frozen profile ({profiles}) can be proven to run another vendor")
            else:
                cause = (f"provider diversity is required, the implementer runs vendor {', '.join(sorted(set(producer)))}, and every "
                         f"{lane} worker carrying its frozen profile ({profiles}) runs vendor {', '.join(frozen)}")
        fixes, advice = CORRECTED_RUN_FIXES, CORRECTED_RUN_ADVICE
    return _decision(emptied, stage_id, cause, fixes, advice, held_exits)


def admission_impossible(store, stage, excluded=None):
    """05B (owner 2026-12-16): why a ready stage can NEVER be admitted, or None.

    QUEUED means waiting for a resource that exists and can free up. This
    answers the other case: the candidate set is empty after the frozen
    profile, independence, nomination or provider-diversity filters, or the
    only workers left can never take this assignment (the bound worker left
    the pool, or every candidate is retired or closed). Busy capacity and a
    busy bound worker are waits and answer None. A read: it reserves nothing
    and the scheduler still decides under its own lock.
    """
    from . import admission_drain, worker_lock
    # 02Y review R1: THE ELIGIBLE SET RESERVATION USES, deployment exclusions
    # included (recorded by the serving manager before it reserves).
    if excluded is None:
        excluded = recorded_exclusions(store, stage)
    try:
        generation, lane, eligible, _, tiering = _eligible_workers(store, stage, excluded)
    except ContractRefusal as refusal:
        # 09L (review r2): the decision's exits are the raised refusal's own (`exits.carried`), never rebuilt.
        from .. import exits as carried_exits
        impossible, held = getattr(refusal, "impossible", None), carried_exits.carried(refusal)
        return dict(impossible, exits=held) if impossible is not None and held else impossible
    from .native_handoffs import pending_answer_destination
    locks = worker_lock.applying(store)
    kind, stage_id = stage["kind"], stage["stage_id"]
    if pending_answer_destination(store, stage) is not None:
        # An addressed answer goes to its addressed worker(s), whatever the
        # reviewer binding; closure does not apply to it, a lock does.
        if not eligible or any(w["worker_id"] not in locks for w in eligible):
            return None
        return _locked_decision(store, stage, lane, [w["worker_id"] for w in eligible], locks, answering=True)
    # 05C: a binding SCH-3c re-picks (a re-tiering, a reviewer below the
    # floor) is a first assignment among the narrowed candidates.
    binding = None if (tiering or {}).get("rebind") else role_assignment(store, stage["job_id"], kind)
    if binding:
        if any(all(w[key] == binding[key] for key in ("worker_id", "participant", "canonical_principal")) for w in eligible):
            if binding["worker_id"] not in locks:
                return None
            # 02Y: a locked bound worker takes no new admission; the owner
            # makes it admissible or moves the role off it.
            return _locked_decision(store, stage, lane, [binding["worker_id"]], locks, bound=binding["worker_id"],
                                    excluded=excluded)
        state = admission_drain.worker_state(store, binding["worker_id"])
        why = ("was retired" if state["retired"] else "is no longer an eligible worker in the active pool")
        cause = f"this Run's {kind} role is bound to worker {binding['worker_id']}, which {why}"
        fixes = [_reassign_fix(kind, binding["worker_id"]), CANCEL_FIX]
        filter_name, advice = "bound-worker", None
    else:
        states = {w["worker_id"]: admission_drain.worker_state(store, w["worker_id"]) for w in eligible}
        if any(not one["closed"] and not one["retired"] and worker not in locks for worker, one in states.items()):
            return None
        if any(worker in locks and not one["retired"] for worker, one in states.items()):
            # 02Y: every worker that could take this stage is locked or
            # closed (others retired): a DECISION naming every way back.
            return _locked_decision(store, stage, lane, sorted(states), locks)
        retired = sorted(w for w, one in states.items() if one["retired"])
        closed = sorted(w for w, one in states.items() if not one["retired"])
        cause = (f"every eligible {lane} worker is closed to new assignments"
                 + (f" (retired: {', '.join(retired)})" if retired else "")
                 + (f" (closed: {', '.join(closed)})" if closed else ""))
        fixes = ([_reopen_fix(closed[0])] if closed else []) + [
            _add_worker_fix(lane), CANCEL_FIX]
        filter_name = "closed-workers" if closed else "retired-workers"
        advice = (("reopen it, " if closed else "") + f"add a {lane} worker carrying profile "
                  + ", ".join(_profiles_of(stage)) + ", or cancel")
    return _decision(filter_name, stage_id, cause, fixes, advice)


def _locked_decision(store, stage, lane, worker_ids, locks, *, bound=None, answering=False, excluded=None, groups=None):
    """02Y: the DECISION when only locked (or closed) workers could take a stage.

    Each fix is ONE ALTERNATIVE: a single complete shell command making one
    worker admissible (its steps -- every lock holding it, and its closure
    when closure matters -- joined with `&&`, required together), or the
    reassignment. The message lists the alternatives on separate numbered
    lines and says to run exactly one; nothing joins two alternatives into
    one pasteable line. A bound role and an addressed answer are served
    through closure, so for them unlocking alone is the way back. GROUPS (084L4): the workers that must be made
    admissible TOGETHER for each alternative (a binding set's locked or closed workers), else one worker each."""
    from . import admission_drain, worker_lock
    selector = worker_lock.selector_of(store)
    open_ = {"closed": False, "retired": False}
    fixes, said, steps = [], [], {}
    for worker_id in sorted(worker_ids):
        state = admission_drain.worker_state(store, worker_id)
        closure = dict(open_, retired=state["retired"]) if (answering or bound) else state
        held = locks.get(worker_id, [])
        words = ([worker_lock.describe(one) for one in held] + (["closed"] if state["closed"] else [])
                 + (["retired"] if state["retired"] else []))
        said.append(f"{worker_id} " + "; ".join(words))
        steps[worker_id], _ = worker_lock.recovery_steps(store, worker_id, selector, locks=None, closure=closure)
    for group in groups or [[one] for one in sorted(worker_ids)]:
        # A group prints only when every worker has steps: none without a selector (None), none for a retired one ([]).
        if group and all(steps[one] for one in group):
            fixes.append(" && ".join(dict.fromkeys(command for one in group for command in steps[one])))
    notes = [] if selector is not None else [worker_lock.NO_SELECTOR]
    if bound:
        cause = f"this Run's {stage['kind']} role is bound to worker {said[0]}"
        reassign, impossible = worker_lock.reassign_line(store, stage, bound, selector, excluded=excluded)
        if reassign is not None:
            fixes.append(reassign)
        elif impossible != worker_lock.NO_SELECTOR:
            notes.append(impossible)
        advice = "unlock the bound worker" + (", or move the role to an unlocked worker" if reassign else "")
        filter_name = "locked-worker"
    elif groups:
        cause = ("every binding set that can run this Run holds a locked or closed worker (" + "; ".join(said) + ")")
        advice = ("make one set's workers admissible again (each alternative below is one set, its steps required "
                  "together); any one set is enough")
        filter_name = "locked-workers"
    else:
        cause = f"every eligible {lane} worker is locked or closed (" + "; ".join(said) + ")"
        advice = ("make one worker admissible again; any one is enough. A new " + lane + " worker is another way, but "
                  "`pool add-worker` needs its model and account, so no command is printed for it")
        filter_name = "locked-workers"
    if notes:
        advice += "; " + "; ".join(notes)
    decision = _decision(filter_name, stage["stage_id"], cause, fixes, advice)
    decision["alternatives"] = True
    decision["message"] = (f"stage {name_value(stage['stage_id'])} can never be admitted as frozen: {cause}. Owner decision "
                           f"needed ({advice})" + (": run exactly ONE of these:" + "".join(
                               f"\n  {index}. {fix}" for index, fix in enumerate(fixes, 1)) if fixes else ""))
    return decision


EXCLUSIONS_KIND = "stage.admission-exclusions"


def _normal_exclusions(excluded):
    if excluded is None:
        return None
    return {key: sorted(str(one) for one in excluded.get(key, ())) for key in ("worker_ids", "participants", "principals")
            if excluded.get(key)}


def current_exclusions(store, stage_id):
    """(version, set) of this stage's ONE current exclusion record; (0, None) when none was ever recorded.
    A cleared set is a version whose set is None."""
    version, found = 0, None
    for row in read_rows(store._connection, "operations", columns=("result",),
                         equal=(("kind", EXCLUSIONS_KIND), ("state", "committed")), order=("rowid",)):
        held = json.loads(row[0])
        if held.get("stage_id") == stage_id and held["version"] > version:
            version, found = held["version"], held["excluded"]
    return version, found


def record_exclusions(store, stage, excluded):
    """02Y review R1/R2: journal the deployment exclusions the serving manager
    applies before it reserves, as ONE current versioned set per stage, so
    status classifies a stage with the SAME eligible set, as a standalone act
    (the serving manager publishes inside `reserve` instead); returns the
    current version. An unchanged set writes nothing; a
    change (including a reversal A -> B -> A, or None clearing it) is the next
    version; a competing writer makes this re-read and retry."""
    held = _normal_exclusions(excluded)
    stage_id = stage["stage_id"]
    for attempt in range(3):
        version, current = current_exclusions(store, stage_id)
        if current == held:
            return version
        operands = dict(stage_id=stage_id, version=version + 1, excluded=held)

        def perform(connection, version=version):
            if current_exclusions(store, stage_id)[0] != version:
                raise ContractRefusal("refused", "precondition", "the stage's exclusion set changed concurrently")
            return operands
        try:
            store.transact("admission-exclusions:" + stage_id + ":" + str(version + 1), EXCLUSIONS_KIND,
                           job_signature(EXCLUSIONS_KIND, operands), perform)
            return version + 1
        except ContractRefusal as refusal:
            if refusal.code not in ("operation-collision", "precondition") or attempt == 2:
                raise
    raise AssertionError("unreachable")


def _publish_within(store, connection, stage, excluded, refusal=None):
    """02Y R3/R4: publish this stage's exclusion set INSIDE the reservation's
    own writer transaction -- with the admission, or with the refusal it was
    decided under (`transact(on_refusal=)`) -- so the set status reads and the
    decision commit together, in decision order: a concurrent publisher waits
    on the write lock, no pass is starved by churn, and an older refusal can
    never overwrite a newer decision's set."""
    held = _normal_exclusions(excluded)
    version, current = current_exclusions(store, stage["stage_id"])
    if current == held:
        return version
    operands = dict(stage_id=stage["stage_id"], version=version + 1, excluded=held)
    if refusal is not None:
        operands["refused"] = dict(code=refusal.code, message=refusal.message)
    store.journal_within(connection, "admission-exclusions:" + stage["stage_id"] + ":" + str(version + 1), EXCLUSIONS_KIND,
                         job_signature(EXCLUSIONS_KIND, operands), operands)
    return version + 1


def recorded_exclusions(store, stage):
    """The current journalled exclusions for this stage, or None."""
    return current_exclusions(store, stage["stage_id"])[1]


def reserve(store, stage, *, excluded=None, publish_exclusions=False, temp_space=None):
    """Reserve one eligible worker before the offer side effect.

    05J: AND ITS DISK TEMP SPACE, IN THE SAME ACT. `temp_space` answers the
    selected worker's `temp_space.Policy` (or None) from (generation, worker
    id); the reservation row commits with the allocation row and lives
    exactly as long (`temp_space_ledger`). A shortage refuses as a wait,
    naming the blocking attempts and the remedy: the allocation and the
    reservation are rolled back together, and (02Y) the exclusion set that
    refusal was decided under still commits with it."""
    assignment_id = boundaries.identity(stage["attempt_id"],
                                        "a stage assignment id")
    existing = allocation_of(store, assignment_id)
    if existing is not None:
        if existing["allocation_state"] == "released":
            _refuse(f"stage assignment {name_value(assignment_id)} already "
                    "has a released allocation and cannot be reserved again",
                    durable=True)
        return existing
    operation_id = "allocation.reserve:" + assignment_id
    # 05U: the selector a WAIT refusal prints, resolved before the transaction (DB-1).
    from . import account_pause
    pause_selector = account_pause.selector_before(store)
    # Owner ruling 2026-12-24: the terminal Runs a first binding's load leaves out, read before the transaction.
    settled = load_settled(store, stage)
    signature = job_signature(
        "allocation.reserve", {"assignment_id": assignment_id,
                               "stage_id": stage["stage_id"],
                               "episode": stage["episode"]})

    def perform(connection):
        from .same_job_recovery import require_dispatch
        from .admission_drain import require_execution, require_first_dispatch
        require_execution(store)
        require_run_dispatch(store, stage["job_id"])
        # The 00W drain gate: an open admission-drain epoch holds the first
        # reservation of a Job that has never reserved a worker, inside this
        # committing transaction, so a stale pre-drain read cannot dispatch.
        require_first_dispatch(store, stage["job_id"])
        require_dispatch(store, stage["job_id"])
        _still_planned(connection, store, stage, assignment_id)
        from . import manual_takeover
        manual_takeover.require_start(store, stage)
        from .creation import require_nomination_admission
        require_nomination_admission(connection, stage["job_id"])
        from .work_dependencies import require_ready
        require_ready(store, stage["job_id"])
        # W383215: THE WRITE-SIDE ADMISSION FENCE. The reservation is the
        # reserve-before-offer write, so a cancelled Job refused here issues
        # no offer whatever a projection taken a moment earlier owed.
        # W383217: AND THE CONTROL GUARD, under the same lock -- a reached
        # deadline or uncertain timing admits no reservation either.
        job_control.refuse_closed(connection, stage["job_id"],
                                  f"reserving a worker for stage "
                                  f"{name_value(stage['stage_id'])}",
                                  now=store._now(),
                                  stage_id=stage["stage_id"])
        # Job 054: AND NO RESERVATION FOR A RUN HELD FOR THE OWNER.
        from . import correction_hold
        correction_hold.require_unheld(store, stage["job_id"],
                                       f"reserving a worker for stage "
                                       f"{name_value(stage['stage_id'])}")
        generation, lane, eligible, ranks, tiering = _eligible_workers(store, stage, excluded, settled=settled)
        # 02Y: A LOCKED WORKER TAKES NO NEW ADMISSION, bound or not; its
        # live allocations are left alone.
        from . import worker_lock
        locks = worker_lock.applying(store)
        held = {worker["worker_id"] for worker in eligible if worker["worker_id"] in locks}
        if held:
            from .native_handoffs import pending_answer_destination as addressed
            # An addressed answer ignores the reviewer binding (review R1).
            answering_now = addressed(store, stage) is not None
            binding_now = (None if answering_now or (tiering or {}).get("rebind")
                           else role_assignment(store, stage["job_id"], stage["kind"]))
            if binding_now and binding_now["worker_id"] in held:
                raise ContractRefusal("refused", "precondition", _locked_decision(
                    store, stage, lane, [binding_now["worker_id"]], locks, bound=binding_now["worker_id"],
                    excluded=excluded)["message"])
            everyone = [worker["worker_id"] for worker in eligible]
            eligible = [worker for worker in eligible if worker["worker_id"] not in held]
            if not answering_now and not binding_now:
                # A bound role and an addressed answer are not first assignments: closure does not stop them.
                from .admission_drain import allows_first_assignment
                usable = [worker for worker in eligible if allows_first_assignment(store, worker["worker_id"])]
            else:
                usable = eligible
            if not usable:
                # The SAME recovery builder as the DECISION, mixed locked and closed pools included.
                raise ContractRefusal("refused", "precondition", _locked_decision(
                    store, stage, lane, everyone, locks, answering=answering_now)["message"])
        # 05U: A PAUSED ACCOUNT ADMITS NOTHING NEW on its workers; live
        # allocations finish. Only paused candidates left is a WAIT refusal.
        eligible = account_pause.admissible(store, stage, eligible, rebind=bool((tiering or {}).get("rebind")),
                                            selector=pause_selector)
        live = list(connection.execute(
            "SELECT worker_id, canonical_principal FROM stage_allocations "
            "WHERE allocation_state IN ('reserved', 'recovery-required')"))
        occupied_workers = {row["worker_id"] for row in live}
        occupied_principals = {row["canonical_principal"] for row in live}
        available = [worker for worker in eligible
                     if worker["worker_id"] not in occupied_workers
                     and worker["canonical_principal"] not in occupied_principals]
        if not available:
            raise ContractRefusal(
                "refused", "precondition",
                f"stage {name_value(stage['stage_id'])} has eligible {lane} "
                f"workers but every effective worker/principal capacity is "
                f"reserved or recovery-required")
        from .native_handoffs import pending_answer_destination
        answering = pending_answer_destination(store, stage) is not None
        # An answer review is not the Job's technical reviewer: it neither
        # follows nor moves the review role binding (`_eligible_workers`
        # already selected the addressed participant).
        binding = None if answering else role_assignment(store, stage["job_id"], stage["kind"])
        # 05C (SCH-3c, clarification 7): A RE-TIERING REBINDS implementation
        # to a worker of the new tier, and a bound reviewer below the reviewed
        # attempt's tier is re-picked; both are recorded with the attempt.
        rebound = bool(binding) and bool((tiering or {}).get("rebind"))
        if rebound:
            binding = None
        preferred = binding["worker_id"] if binding else None
        if answering:
            pass
        elif binding:
            available = [worker for worker in available if all(worker[key] == binding[key]
                         for key in ("worker_id", "participant", "canonical_principal"))]
            if not available:
                raise ContractRefusal("refused", "precondition", "bound worker unavailable; wait or explicitly reassign this Job role")
        else:
            from .admission_drain import allows_first_assignment
            available = [worker for worker in available if allows_first_assignment(store, worker["worker_id"])]
            if not available:
                raise ContractRefusal("refused", "precondition", "all eligible workers are closed to new assignments")
            last = {row["worker_id"]: row["last_assigned"] for row in connection.execute(
                "SELECT worker_id, MAX(assigned_at) AS last_assigned FROM assignment_history GROUP BY worker_id")}
            # Historical stores have no assignment_history rows. Their first
            # allocation per Job role remains an assignment, never "unused".
            for row in connection.execute(
                    "SELECT a.worker_id, MAX(a.reserved_at) AS last_assigned FROM stage_allocations a "
                    "WHERE a.rowid IN (SELECT MIN(a0.rowid) FROM stage_allocations a0 JOIN stages s USING(stage_id) GROUP BY s.job_id, s.kind) GROUP BY a.worker_id"):
                last[row["worker_id"]] = max(last.get(row["worker_id"], ""), row["last_assigned"])
            # 084T: under a tier map the binding sets already ranked the slot's candidates (SCH-3b among the
            # feasible sets); that order is kept. Then THE ONE ORDER (`preference`, 084L2) that
            # `cost_tier.binding_sets` ranks by too: identity distance, then a worker composed for the stage's lane.
            # Owner ruling 2026-12-24: then the worker busy with fewer other Runs (`worker_load`), then SCH-3a's least
            # recently assigned, then worker id.
            mapped = list((tiering or {}).get("sets") or ())
            load = ({} if settled is None else
                    worker_load(store, [worker["worker_id"] for worker in available], settled, besides=stage["job_id"]))
            available.sort(key=lambda worker: (mapped.index(worker["worker_id"]) if worker["worker_id"] in mapped else 0,
                           *preference(ranks.get(worker["worker_id"], 0), int(not home_lane(worker, lane))),
                           load.get(worker["worker_id"], 0), last.get(worker["worker_id"], ""), worker["worker_id"]))
        selected = available[0]
        policy = (temp_space(generation, selected["worker_id"])
                  if temp_space is not None else None)
        if policy is not None:
            from . import temp_space_ledger
            temp_space_ledger.admit(store, connection, assignment_id, policy)
        outcome = "preferred" if binding else "initial"
        reserved_at = store._now()
        connection.execute(
            "INSERT INTO stage_allocations (assignment_id, stage_id, episode, "
            "generation, worker_id, lane, participant, canonical_principal, "
            "preferred_worker_id, selection_outcome, allocation_state, "
            "reserved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved', ?)",
            (assignment_id, stage["stage_id"], stage["episode"], generation,
             selected["worker_id"], lane, selected["participant"],
             selected["canonical_principal"], preferred, outcome, reserved_at))
        if binding is None and not answering:
            bind_role(connection, stage, selected, reserved_at)
        from . import cost_tier
        if answering:
            cost_tier.journal_answer(store, connection, stage, selected)
        else:
            cost_tier.journal(store, connection, stage, selected, tiering, rebound=rebound)
        if answering:
            # 02J: JOURNALLED AS AN ANSWER ALLOCATION, so nothing that reads
            # a Job's first review allocation as its reviewer binding
            # (`role_assignment`'s upgrade fallback) mistakes it for one.
            return dict(allocation_of(store, assignment_id),
                        answer_destination=selected["participant"])
        return allocation_of(store, assignment_id)

    def admitted(connection):
        allocation = perform(connection)
        # 02Y R3/R4: the set status reads commits WITH this admission decision.
        _publish_within(store, connection, stage, excluded)
        return allocation

    def refused(connection, refusal):
        # ... or with this refusal, before the writer lock is released.
        _publish_within(store, connection, stage, excluded, refusal)

    if not publish_exclusions:
        return store.transact(operation_id, "allocation.reserve", signature, perform)
    return store.transact(operation_id, "allocation.reserve", signature, admitted, on_refusal=refused)


def _move(store, assignment_id, state, reason, *, refuse_recovery=False):
    """One settlement act, always through the journal.

    W71877 review [P2]: this returned early whenever the allocation was
    already in the requested state or already released, BEFORE it built the
    operation signature -- so releasing twice with two different reasons
    answered the first row instead of refusing the changed operand, even
    though `reason` is part of the signature by construction.  A settled
    allocation is exactly where a replay has to be told from a second,
    different act; short-circuiting in front of the journal removed the only
    place that could tell them apart.

    Absence is still absence: there is nothing to move and nothing to record
    when no allocation exists.  Everything else goes to `JobStore.transact`,
    which replays an exact repeat and refuses a changed one.
    """
    allocation = allocation_of(store, assignment_id)
    if allocation is None:
        return None
    operation_id = f"allocation.{state}:{assignment_id}"
    signature = job_signature(
        f"allocation.{state}", {"assignment_id": assignment_id,
                                "reason": reason})

    def perform(connection):
        current = connection.execute(
            "SELECT allocation_state FROM stage_allocations "
            "WHERE assignment_id = ?", (assignment_id,)).fetchone()
        if current is None:
            return allocation_of(store, assignment_id)
        if current["allocation_state"] == "released":
            if state == "released":
                # The same terminal state this act asks for. Reaching here
                # means the journal did not hold this operation, so another
                # act released it: answer the settled row rather than
                # recording a second release of one allocation.
                return allocation_of(store, assignment_id)
            _refuse(f"allocation {name_value(assignment_id)} is released; a "
                    f"released allocation is not quarantined again, and its "
                    f"capacity is already back in circulation")
        if refuse_recovery and current["allocation_state"] == "recovery-required":
            _refuse("settlement cannot discharge a recovery-required allocation")
        if current["allocation_state"] == state:
            return allocation_of(store, assignment_id)
        now = store._now()
        if state == "released":
            if settlement_pending(store, assignment_id):
                _refuse("ended-attempt settlement still owes exact authority ending")
            # W161230 slice1: A REGISTERED ROOT IS NOT RELEASED UNDER ITS OWN
            # EXECUTIONS, checked INSIDE this transaction rather than in a
            # preflight somebody could race.
            #
            # THE RELEASED TRANSITION ONLY. `require_recovery` comes through
            # here too, and a root that could not be quarantined because a
            # member is still open would be worse than the defect: uncertainty
            # is exactly when capacity must stay held AND visible.
            #
            # EVERY BRANCH IS COVERED because they all funnel here -- the
            # episode ending, the cleanup shortcuts, the validated integration
            # completion and the pre-runtime failure. A validated completion of
            # the parent stage says nothing about a preparation execution still
            # admitted under its reservation. An allocation nobody registered
            # keeps its existing behaviour.
            from . import integration_capacity
            withheld = integration_capacity.releasable(connection,
                                                       assignment_id)
            if withheld is not None:
                _refuse(withheld)
            integration_capacity.mark_root_ended(connection, assignment_id)
            connection.execute(
                "UPDATE stage_allocations SET allocation_state = 'released', "
                "released_at = ?, release_reason = ? WHERE assignment_id = ?",
                (now, reason, assignment_id))
        else:
            connection.execute(
                "UPDATE stage_allocations SET allocation_state = "
                "'recovery-required', recovery_required_at = ? "
                "WHERE assignment_id = ?", (now, assignment_id))
        return allocation_of(store, assignment_id)

    return store.transact(operation_id, f"allocation.{state}", signature,
                          perform)


def hold_settlement(store, attempt):
    kind = "allocation.settlement-hold"
    operands = dict(attempt=attempt)
    return store.transact(kind + ":" + attempt, kind, job_signature(kind, operands), lambda _: operands)


def assignment_ending(assignment, ending):
    """Positive public assignment-event evidence, from any legitimate owner.

    The composing authority reader supplies provenance; an absent field is
    never inferred to mean an ended claim. Preserve the complete event on replay.
    """
    from ..authority.identity import normalize_assignment
    from ..authority.errors import Refusal
    try:
        normalized = normalize_assignment(assignment)
        if normalized is None or type(normalized['generation']) is not int:
            return False
        boundaries.instant(ending.get('at') if isinstance(ending, dict) else None, 'assignment ending')
    except (Refusal, ContractRefusal):
        return False
    causes = {"release", "recovered", "pass", "owner-start", "cancelled",
              "plan-rejected", "gate-arrival", "contract-advanced",
              "close:satisfied-elsewhere", "close:satisfying", "close:non-satisfying", "close:rejected", "close:cancelled"}
    return (isinstance(assignment, dict) and isinstance(ending, dict)
            and set(ending) == {"seq", "decision", "assignment_ref", "cause", "fenced", "reason", "gate", "phase", "at"}
            and ending["assignment_ref"] == assignment
            and type(ending["seq"]) is int and ending["seq"] > 0
            and isinstance(ending["cause"], str) and ending["cause"] in causes
            and type(ending["fenced"]) is bool
            and ending["phase"] in ("queued", "block", "parked", None)
            and isinstance(ending["at"], str) and bool(ending["at"].strip())
            and (ending["phase"] == "block") == (isinstance(ending["gate"], str) and bool(ending["gate"]))
            and (ending["phase"] == "block" or ending["gate"] is None))


def confirm_settlement(store, attempt, assignment, ending):
    if not assignment_ending(assignment, ending):
        _refuse("capacity release requires an attributable exact assignment ending")
    kind = "allocation.settlement-ending"
    operands = dict(attempt=attempt, assignment=assignment, ending=ending)
    return store.transact(kind + ":" + attempt, kind, job_signature(kind, operands), lambda _: operands)


def settlement_pending(store, attempt):
    return (store.operation_record("allocation.settlement-hold:" + attempt) is not None
            and store.operation_record("allocation.settlement-ending:" + attempt) is None)


def release(store, assignment_id, reason):
    return _move(store, assignment_id, "released",
                 boundaries.text(reason, "an allocation release reason"))


def release_settled(store, assignment_id, reason):
    """Release exact settled capacity without racing a provider recovery hold."""
    return _move(store, assignment_id, "released",
                 boundaries.text(reason, "an allocation release reason"), refuse_recovery=True)


def require_recovery(store, assignment_id):
    return _move(store, assignment_id, "recovery-required", None)


# W131187: THE RELEASE REASON A COMPLETED INTEGRATION RETURNS ITS CAPACITY
# UNDER, and it is its own word rather than one of the cleanup ones. What this
# settles is LOGICAL worker and principal capacity; it claims nothing about the
# container, the credential or the workspace, whose cleanup axis is still
# whatever it is. A reader that found `cleanup-complete` here would be told the
# resources were destroyed, and they were not.
INTEGRATION_COMPLETED = "integration-completed"


def _completed_integration(allocation, entry):
    """THIS allocation's own validated completed integration, or absence.

    W131187. `reconcile_allocations` returns capacity on an episode that ended
    in one of the release endings, or on a runtime whose cleanup axis is
    terminal. An integration attempt reaches NEITHER: an integrator's runtime
    produces no frozen worker result, so no intake receipt, so no
    `authorize_cleanup`, so its cleanup stays `pending` forever -- and the one
    configured integration worker was therefore held by the first Job that used
    it for the whole life of the deployment.

    THE EVIDENCE IS THE PROJECTION'S OWN AND NOTHING IS READ HERE. The
    integration and Authority stores are not this module's to open;
    `delegation.observation_of` has already bound this document to the stage,
    the episode, the attempt, the claimed offer and the runtime's own fixed
    assignment, and the consumer proved its references through accepted public
    readers. This adds the one binding that layer cannot make: that the
    completed account belongs to the allocation being settled.

    WHICH IS FOUR COMPARISONS AND NOT A SHAPE CHECK:

      the stage and its KIND, because only an integration stage may carry one;
      the EPISODE and the ATTEMPT, so a new episode's completion never releases
        an older allocation that happens to share its stage id;
      the PARTICIPANT this capacity was reserved under; and
      the RUNTIME IDENTITY the completion account reports it excluded, against
        the runtime this attempt actually holds.

    THE POOL GENERATION IS DELIBERATELY NOT COMPARED against the assignment's.
    They are two different numbers -- one is this store's worker pool
    generation and the other is the Authority's assignment generation -- and
    comparing them would refuse every ordinary completion for looking wrong.
    """
    stage = entry.get("stage") or {}
    if stage.get("kind") != "integration":
        return None
    # THE VALIDATED PROJECTED STATE, not the document alone. Projection puts
    # durable refusal, preparation and start failure ahead of a completed
    # integration, so a stage this pass sees as `completed` is one none of
    # those preceded.
    if entry.get("state") != "completed":
        return None
    document = (entry.get("observed") or {}).get("integration")
    if document is None or document.get("state") != "completed":
        return None
    completion = document.get("completion")
    if completion is None:
        return None
    if (document["stage_id"], document["episode"], document["attempt_id"]) != (
            allocation["stage_id"], allocation["episode"],
            allocation["assignment_id"]):
        return None
    if document["assignment"]["participant"] != allocation["participant"]:
        return None
    runtime = (entry.get("observed") or {}).get("runtime") or {}
    if runtime.get("runtime_id") != completion["runtime_id"]:
        return None
    return completion


def _nothing_submitted(observed, runtime):
    """05L round 8, rule L1: POSITIVE NON-SUBMISSION, WITHOUT A RUNTIME ID.

    The only facts a failed launch releases capacity on as
    `launch-failed-before-runtime`. A failure RECORD is not one of them: a
    start failure is also written after the engine created something, and a
    reconciliation can attach a live container to a failed start a moment
    later. So the runtime owner's own axes decide, and they must say that
    nothing was ever sent:

      no runtime id            an attempt that names a container, running or
                               stopped, is released only by its committed
                               retirement (`cleanup-complete`/`-retained`);
      `not-started`            no start operation was ever journalled;
      `destroyed`              with no id, the owner's positive absence: a
                               proved non-submission, or the integration
                               reconciler's "nothing started" on Docker's
                               answer for the start's journalled name;
      `cancel-requested`       only for an attempt fenced before any start: no
                               start failure exists and its preparation ending
                               was written at `not-started`, after which no
                               start is ever admitted.

    Everything else (a start requested or cancelled and not settled, an
    uncertain runtime, any attached runtime) keeps its capacity.
    """
    if runtime.get("runtime_id") is not None:
        return False
    axis = runtime.get("execution_runtime")
    if axis in ("not-started", "destroyed"):
        return True
    preparation = observed.get("preparation_failure")
    return (axis == "cancel-requested" and observed.get("start_failure") is None
            and type(preparation) is dict and preparation.get("execution_runtime") == "not-started"
            and preparation.get("runtime_id") is None)


def reconcile_allocations(store, held=None):
    """Settle scheduler capacity only from canonical episode/runtime facts."""
    from .integration_capacity import release_blocker

    moved = []
    held = held or {}
    for allocation in allocation_rows(store):
        if allocation["allocation_state"] not in LIVE_STATES:
            continue
        if settlement_pending(store, allocation["assignment_id"]):
            continue
        episode = store._connection.execute(
            "SELECT ended_state FROM episodes WHERE stage_id = ? AND episode = ?",
            (allocation["stage_id"], allocation["episode"])).fetchone()
        if episode is not None and episode["ended_state"] in RELEASE_ENDINGS:
            if release_blocker(store, allocation["assignment_id"]) is None:
                moved.append(release(store, allocation["assignment_id"],
                                    episode["ended_state"]))
                continue
        entry = held.get(allocation["stage_id"])
        if entry is None or entry.get("attempt") is None:
            continue
        observed = entry["observed"]
        runtime = observed.get("runtime") or {}
        cleanup = runtime.get("cleanup")
        pending = release_blocker(store, allocation["assignment_id"]) is not None
        if cancellation.cancelled_ended_review(entry.get("cancellation"), entry.get("ending"), runtime, allocation):
            # Custody commits before the review attachment is retired. A restart
            # between those commits must still leave release to that owner.
            continue
        if cancellation.pending_unable_retirement(entry, observed):
            continue  # The stopped runtime can precede the original token return.
        if cleanup in ("complete", "retained") and not pending:
            moved.append(release(store, allocation["assignment_id"],
                                f"cleanup-{cleanup}"))
        elif _completed_integration(allocation, entry) is not None and not pending:
            # W131187: AND IT IS DECIDED BEFORE THE QUARANTINE BELOW, because
            # a validated completion is HISTORICAL COMMITTED EVIDENCE. The
            # accepted observation contract is explicit that a later
            # runtime-axis uncertainty does not revoke a completion that was
            # already proved, and this act ends an assignment that is already
            # over: quarantining its capacity afterwards would hold a worker
            # against an attempt nothing can still be running.
            #
            # ORDINARY WORKER COMPLETION IS NOT THIS. `completed` is not added
            # to `RELEASE_ENDINGS` and no other kind reaches here: an
            # implementation or review attempt still owes its intake and its
            # cleanup, and that debt is exactly what the branch above settles.
            moved.append(release(store, allocation["assignment_id"],
                                INTEGRATION_COMPLETED))
        elif cleanup == "failed" or runtime.get("execution_runtime") == "uncertain":
            moved.append(require_recovery(store, allocation["assignment_id"]))
        elif allocation["allocation_state"] == "recovery-required":
            # 05L round 7, rule L1: a recovery-required allocation was quarantined
            # on an uncertain runtime. It leaves through its committed cleanup
            # above or its owner's settlement, never on a failure record.
            continue
        elif not pending and (observed.get("start_failure") is not None or \
                observed.get("preparation_failure") is not None) and _nothing_submitted(observed, runtime):
            moved.append(release(store, allocation["assignment_id"],
                                "launch-failed-before-runtime"))
    return moved


class PooledManagerOperations:
    """The existing manager surface, selecting one participant per allocation."""

    canonical = True

    def __init__(self, store, workers, *, resolved_principals,
                 independence=None, authority=None):
        """Attach to every worker this store still needs, and prove each one.

        `resolved_principals` IS REQUIRED AND COVERS LIVE PRIOR GENERATIONS,
        which is W71877's review [P1].  `activate_pool` revalidates the ONE
        generation whose document it is handed, and `_required_workers` then
        adds workers from older generations that still hold live allocations.
        Nothing revalidated those.  A claimed allocation from an old
        generation could therefore be launched, dispatched, concluded or
        observed after its endpoint had come to mean another principal, and
        the claim-answer comparison cannot help: that claim was taken before
        the restart.

        So attachment is where every required worker is proved, active or
        not, against the principal the deployment resolves NOW -- and it
        refuses before any stage operation rather than at the first one that
        happens to compare.
        """
        self.store = store
        self.dependency_authority = authority
        if type(workers) is not dict:
            _refuse("pooled operations need worker operations keyed by "
                    "(generation, worker id)")
        # AN EMPTY MAPPING IS AN ANSWER, AND THE STORE STILL DECIDES.
        # W183883, OWNER-FRESH-INSTALL-20260916.md: an installation starts with
        # zero Jobs and no configured execution capacity, and it must serve for
        # real rather than report a fabricated success. Nothing is relaxed to
        # allow that: `_required_workers` below answers `[]` only when this
        # store has no active generation AND no live allocation, and the
        # comparison against it is what makes an empty attachment fail closed
        # the moment either exists.
        self.workers = dict(workers)
        self._independence = independence
        rows = _required_workers(store)
        configured = {(row["generation"], row["worker_id"]) for row in rows}
        if set(self.workers) != configured:
            _refuse("pooled operations must provide exactly the active "
                    "generation and live prior generations' configured "
                    "(generation, worker id) pairs")
        resolved = _principals(
            resolved_principals,
            [{"participant": row["participant"]} for row in rows])
        for row in rows:
            key = (row["generation"], row["worker_id"])
            operation = self.workers[key]
            participant = getattr(getattr(operation, "port", None),
                                  "participant", None)
            if participant != row["participant"]:
                _refuse(f"worker {name_value(row['worker_id'])} is configured "
                        f"for {name_value(row['participant'])} but its "
                        f"participant-bound operations act for "
                        f"{name_value(participant)}")
            if resolved[row["participant"]] != row["canonical_principal"]:
                _refuse(f"worker {name_value(row['worker_id'])} in generation "
                        f"{row['generation']} was reserved under canonical "
                        f"principal {name_value(row['canonical_principal'])} "
                        f"and {name_value(row['participant'])} now resolves to "
                        f"{name_value(resolved[row['participant']])}; "
                        f"attachment refuses before any stage operation "
                        f"rather than acting for another principal")

    def for_snapshot(self, snapshot):
        from copy import copy
        result = copy(self)
        result.store = snapshot['store']
        # A pool shares one control owner. Reuse its detached records across
        # worker capabilities instead of loading once per worker.
        controls = {}
        result.workers = {}
        for key, worker in self.workers.items():
            prepare = getattr(worker, 'for_snapshot', None)
            control = getattr(worker, 'control', None)
            if control is not None:
                from ..worker_manager.read_snapshot import load
                if id(control) not in controls:
                    controls[id(control)] = load(control, snapshot['store'], all_records=getattr(snapshot['store'], '_status_all_jobs', True))
            result.workers[key] = prepare(snapshot, control=controls.get(id(control))) if prepare else worker
        return result

    def superseded_attempts(self, store, job_id, stages):
        """Job 055: why each superseded implementation attempt ended, read
        through an attached worker's control store (one per pool)."""
        hook = getattr(self._any(), "superseded_attempts", None) if self.workers else None
        if hook is not None:
            return hook(store, job_id, stages)
        from .run_progress import superseded_attempts
        return superseded_attempts(store, None, job_id, stages)

    def _any(self):
        """Any attached worker, for an answer that is not stage-specific.

        `canonical_operation` derives an operation IDENTITY from an act and an
        offer id, and `receipt_of` asks every attached store.  Neither routes
        work, so neither needs an allocation -- which is exactly the thing
        `_worker` below must not do.
        """
        if not self.workers:
            _refuse("this deployment attached no worker, so there is no "
                    "operation to answer with; an instance with no configured "
                    "execution capacity serves no stage")
        return self.workers[sorted(self.workers)[0]]

    def _offer_exists(self, stage):
        """Whether the canonical offer for this stage was already issued.

        The same question `binding_intent` already asks, at the same owner:
        the admit receipt is recorded by the Worker Manager when the offer
        commits, so its presence is canonical evidence rather than an
        inference from how a refusal was shaped.
        """
        return self.receipt_of(
            self.canonical_operation("admit", stage["offer_id"])) is not None

    def _allocation(self, stage, *, create=False):
        allocation = allocation_of(self.store, stage["attempt_id"])
        if allocation is None and create:
            excluded = (None if self._independence is None else
                        self._independence(stage))
            # Admitted or refused, the set commits with the decision (02Y R4).
            # 05J: reclaim what confirmed-ended attempts left before deciding.
            self._temp_space_swept()
            allocation = reserve(self.store, stage, excluded=excluded, publish_exclusions=True,
                                 temp_space=self._temp_space_for)
        return allocation

    def _temp_space_swept(self):
        """05J: every worker composition reclaims the temp space of its
        confirmed-stopped and never-started attempts. Idempotent; a failure
        to sweep never blocks a reservation (the ledger still decides)."""
        workers = getattr(self, "workers", None) or {}
        for key in sorted(workers):
            sweep = getattr(workers[key], "temp_space_sweep", None)
            if sweep is not None:
                try:
                    sweep()
                except (ContractRefusal, OSError):
                    pass

    def temp_space_tick(self):
        """05J round 7b: the sweep on every tick of the serving loop
        (`manager.sweep`), paced by each worker composition: a settled
        attempt's scratch is emptied, and an emptying that failed is
        retried, without waiting for a later reservation."""
        workers = getattr(self, "workers", None) or {}
        for key in sorted(workers):
            tick = getattr(workers[key], "temp_space_tick", None)
            if tick is not None:
                tick()

    def _temp_space_for(self, generation, worker_id):
        """05J: the selected worker's temp-space policy, or None."""
        held = (getattr(self, "workers", None) or {}).get((generation, worker_id))
        return getattr(held, "temp_space", None) if held is not None else None

    @property
    def temp_space(self):
        """05J: the deployment's temp-space policy, for status; or None."""
        workers = getattr(self, "workers", None) or {}
        for key in sorted(workers):
            found = getattr(workers[key], "temp_space", None)
            if found is not None:
                return found
        return None

    def _reader(self, stage):
        """The worker that can ANSWER ABOUT this stage, or a refusal.

        `observe` and `refresh_runtime` are read-only and one tick asks them
        about every live stage -- including a stage that has not been admitted
        yet, which is how the manager learns that it owes an `admit` at all.
        A stage with no offer has no runtime for any worker to hold, so every
        attached store answers the same not-started document and choosing one
        decides nothing.

        THE MOMENT AN OFFER EXISTS WITHOUT AN ALLOCATION THAT STOPS BEING
        TRUE, and that is exactly the migrated in-flight stage W71877's
        review [P1] names: real work is running somewhere and answering about
        it from an arbitrary store would report another worker's silence as
        this stage's state. That refuses here, with the same words the acting
        operations use.

        A SETTLED ALLOCATION FROM A RETIRED GENERATION READS LIKE HISTORY,
        NOT LIKE A ROUTE. W202663 D7, measured on an installed instance whose
        pool had advanced: attachment deliberately requires only the active
        generation and live prior generations (`_required_workers` counts
        `reserved` and `recovery-required`), so a `released` allocation from
        generation 1 has no attached key once generation 2 is active -- and
        the unconditional lookup here raised a raw KeyError that unwound the
        whole serve loop on the first tick after restart.

        WHO ANSWERS FOR HISTORY IS THE SAME WORKER, IN ITS NEWEST ATTACHED
        GENERATION, when the pool still names it. Review209188 [R1]: observe
        and refresh are not interchangeable across workers -- the exchange
        and runtime callbacks adopt each worker's OWN launch home, role and
        manifest context -- so an arbitrary fallback could misread history
        that the same-named worker's context still reads exactly. Only when
        the worker was removed from every attached generation does this fall
        back to `_any()`, whose store-backed answer covers the runtime axis
        and nothing worker-scoped. Neither path launches, dispatches or
        concludes anything: `observe` reads, and `refresh_runtime` asks the
        engine and RECORDS what it observed -- non-launching, though not a
        pure read.

        A LIVE allocation whose key is absent is different -- attachment
        proves those pairs exist before any stage operation, so reaching one
        here is a broken invariant (or a post-attachment state move) and
        refuses by name rather than crashing.
        """
        allocation = allocation_of(self.store, stage["attempt_id"])
        if allocation is not None:
            held = self.workers.get((allocation["generation"],
                                     allocation["worker_id"]))
            if held is not None:
                return held
            if allocation["allocation_state"] in ("reserved",
                                                  "recovery-required"):
                _refuse(f"stage {name_value(stage['stage_id'])} holds a live "
                        f"allocation on worker "
                        f"{name_value(allocation['worker_id'])} in generation "
                        f"{allocation['generation']}, which this attachment "
                        f"does not hold; attachment proves exactly the active "
                        f"and live prior generations' workers, so this "
                        f"deployment cannot answer for that stage")
            same = [key for key in self.workers
                    if key[1] == allocation["worker_id"]]
            if same:
                return self.workers[max(same)]
            return self._any()
        if self._offer_exists(stage):
            _refuse(self._unallocated(stage))
        return self._any()

    def _unallocated(self, stage):
        return (f"stage {name_value(stage['stage_id'])} has no scheduler "
                f"allocation, so no pooled worker owns it. A stage admitted "
                f"before the scheduler relations existed is recovered or "
                f"stopped through the participant-bound operations that hold "
                f"its offer; this boundary will not choose an endpoint for it")

    def _worker(self, stage):
        """The one worker this stage is reserved on, or a refusal.

        W71877 review [P1]: this fell back to whichever worker sorted first
        when no allocation existed, and `launch`, `dispatch`, `conclude`,
        `observe` and `refresh_runtime` all used it.  That erased
        reserve-before-offer and the participant/generation binding at the
        one seam where they decide which endpoint acts -- and the reviewer's
        reproduction launched an unallocated attempt through that worker.

        IT IS NOT AN ACADEMIC CALLER ERROR.  The 3 -> 4 migration deliberately
        creates EMPTY scheduler relations, so a store carrying an already
        admitted or claimed schema-3 stage arrives here with no allocation at
        all.  The refusal names that case and what to do with it, because a
        migrated in-flight stage has to be stopped or recovered through the
        Worker Manager operations that own its offer -- never run through
        whichever worker this dictionary happens to sort first.
        """
        allocation = allocation_of(self.store, stage["attempt_id"])
        if allocation is None:
            _refuse(self._unallocated(stage))
        worker = self.workers.get((allocation["generation"], allocation["worker_id"]))
        if worker is None:
            _refuse(f"stage {name_value(stage['stage_id'])} names worker "
                    f"{name_value(allocation['worker_id'])} in generation "
                    f"{allocation['generation']}, which this attachment does not hold")
        return worker

    def canonical_operation(self, act, offer_id):
        return self._any().canonical_operation(act, offer_id)

    def receipt_of(self, operation_id):
        answers = [worker.receipt_of(operation_id)
                   for worker in self.workers.values()]
        answers = [answer for answer in answers if answer is not None]
        if not answers:
            return None
        first = answers[0]
        if any(answer != first for answer in answers[1:]):
            _refuse(f"worker control stores disagree about operation "
                    f"{name_value(operation_id)}")
        return first

    def recover(self, *, now):
        reports = [worker.recover(now=now)
                   for _, worker in sorted(self.workers.items())]
        abandoned = sorted({offer_id for report in reports
                            for offer_id in report["abandoned"]})
        recoverable = {}
        for report in reports:
            for offer in report["recoverable"]:
                recoverable[offer["offer_id"]] = offer
        return {"abandoned": abandoned,
                "recoverable": [recoverable[offer_id]
                                for offer_id in sorted(recoverable)]}

    def attach(self, offer_ids):
        attached = []
        for worker in self.workers.values():
            attached.extend(worker.attach(offer_ids))
        return attached

    def drain(self, handlers, *, quiescent=()):
        return sum(worker.drain(handlers, quiescent=quiescent)
                   for worker in self.workers.values())

    def binding_intent(self, stage, job):
        from . import publication_recovery
        from .delegation import stage_intent
        # W385695: A RECOVERY'S PUBLICATION STAGE IS OFFERED UNDER ITS OWN
        # INPUT IDENTITY (`publication_recovery.stage_job`), so that is the
        # intent its canonical offer is held to. Every other stage is held to
        # its Job's, exactly as before.
        intent = stage_intent(
            stage, publication_recovery.stage_job(self.store, stage, job))
        allocation = self._allocation(stage)
        if allocation is None:
            operation_id = self.canonical_operation("admit", stage["offer_id"])
            if self.receipt_of(operation_id) is not None:
                raise ContractRefusal(
                    "refused", "operation-collision",
                    f"stage {name_value(stage['stage_id'])} has a canonical "
                    "offer but no scheduler allocation; adopting it would "
                    "erase the reserve-before-offer and participant binding",
                    durable=True)
            return intent
        intent = stage_intent(effective_stage(stage, active_pool_document(self.store), allocation), publication_recovery.stage_job(self.store, stage, job))
        intent["participant"] = allocation["participant"]
        return intent

    def admit(self, stage, job):
        from . import work_dependencies
        if self.dependency_authority is not None:
            work_dependencies.refresh(self.store, self.dependency_authority)
        work_dependencies.require_ready(self.store, stage["job_id"])
        # W385625: A RECOVERY STAGE IS ADMITTED ONLY THROUGH ITS OWN OPEN
        # GATE. The gate exists for every Job admitted under the retained-
        # recovery profile, and what decides is whether it is OPEN -- the
        # committed candidate handoff, which re-measured the materialized
        # candidate against the bound digest and bound the reused passed
        # verification. Refusing on the gate's EXISTENCE would have made the
        # handoff unreachable once it was built; refusing on anything weaker
        # than the handoff would release a review with no proved delivery of
        # the candidate it is about. The reason travels with the refusal so an
        # operator is told which of the two it is.
        from .retained_recovery import execution_gate
        gate = execution_gate(self.store, stage["job_id"])
        if gate is not None and not gate["open"]:
            raise ContractRefusal(
                "refused", "precondition",
                f"retained recovery requires a validated candidate execution "
                f"handoff; stage {name_value(stage['stage_id'])} is held at "
                f"{name_value(gate['reason'])}")
        allocation = self._allocation(stage, create=True)
        worker = self._worker(stage)
        try:
            return worker.admit(effective_stage(stage, active_pool_document(self.store), allocation), job)
        except ContractRefusal as refusal:
            if refusal.durable and not self._offer_exists(stage):
                # DURABLE IS NOT "NO OFFER EXISTS", which is W71877's review
                # [P1].  Durability says the refusal is a recorded outcome;
                # `ManagerOperations.admit` commits `issue_offer` BEFORE it
                # invokes the injected bearer delivery, so a durable delivery
                # refusal can arrive with the canonical offer already there.
                # Releasing then lets unrelated work reserve the same logical
                # worker and principal while that offer may still be accepted.
                #
                # The settlement table permits release only on evidence that
                # no assignment exists.  The canonical admit receipt is that
                # evidence read at its owner: absent, no offer was issued and
                # the reservation is safe to return; present, this is the
                # uncertain case below.
                release(self.store, stage["attempt_id"],
                        "offer-durably-refused-before-any-offer")
            elif refusal.durable:
                require_recovery(self.store, stage["attempt_id"])
            raise
        except BaseException:
            # A fault after reserve but before a canonical offer is uncertain,
            # not absence.  Keep it out of circulation until positive recovery
            # evidence decides whether another stage may use this capacity.
            require_recovery(self.store, stage["attempt_id"])
            raise

    def claim(self, stage):
        # W383215: RE-READ THE FENCE BEFORE THE CLAIM IS TAKEN. A claim is the
        # Authority's act and cannot run under this store's lock, so the
        # fence is read here, immediately before it; an admission that still
        # wins the race is found by the next tick's cancellation pass.
        job_control.refuse_closed(self.store._connection, stage["job_id"],
                                  f"claiming stage "
                                  f"{name_value(stage['stage_id'])}",
                                  now=self.store._now(),
                                  stage_id=stage["stage_id"])
        allocation = self._allocation(stage)
        if allocation is None:
            _refuse(f"stage {name_value(stage['stage_id'])} has an offer but "
                    "no scheduler allocation")
        answer = self.workers[(allocation["generation"],
                               allocation["worker_id"])].claim(stage)
        return self._claim_answer(stage, allocation, answer)

    def _claim_answer(self, stage, allocation, answer):
        if (answer or {}).get("state") in RELEASE_ENDINGS:
            return answer
        principal = ((answer or {}).get("decision") or {}).get("principal")
        if principal != allocation["canonical_principal"]:
            require_recovery(self.store, stage["attempt_id"])
            raise ContractRefusal(
                "runtime-observation", "identity-mismatch",
                f"stage {name_value(stage['stage_id'])} reserved principal "
                f"{name_value(allocation['canonical_principal'])} but the "
                f"claim returned {name_value(principal)}; the allocation "
                f"requires explicit recovery", durable=True)
        return answer

    def settle_offer(self, stage, *, now):
        # Released capacity is settled history, even when its episode remains
        # visible. Never act through a successor worker to reconcile that past.
        allocation = self._allocation(stage)
        if allocation is not None and allocation["allocation_state"] == "released":
            return None
        worker = self._worker(stage)
        settle = getattr(worker, "settle_offer", None)
        if settle is not None:
            answer = settle(stage, now=now)
            if (answer or {}).get("state") == "claimed":
                return self._claim_answer(stage, self._allocation(stage), answer)
            return answer

    def launch(self, stage, job):
        from . import admission_drain
        with admission_drain.effect(self.store, stage, "launch"):
            return self._worker(stage).launch(stage, job)

    def dispatch(self, stage, job):
        from . import admission_drain
        with admission_drain.effect(self.store, stage, "dispatch"):
            return self._worker(stage).dispatch(stage, job)

    def _conclusion_worker(self, stage):
        """Resolve owed endings without granting a successor live execution.

        Released capacity can still owe conclusion (notably held-unable
        retirement after owner settlement). Its old pool attachment is no
        longer required. Only that admitted, released history may use the
        same worker in a newer attachment, with participant and principal
        unchanged. Live allocations still require their exact generation.
        """
        allocation = self._allocation(stage)
        if allocation is None or allocation["allocation_state"] != "released":
            return self._worker(stage)
        key = (allocation["generation"], allocation["worker_id"])
        if key in self.workers:
            return self.workers[key]
        if not self._offer_exists(stage):
            _refuse(f"stage {name_value(stage['stage_id'])} has no admitted offer "
                    "for conclusion across pool generations")
        same = [row for row in pool_workers(self.store)
                if row["worker_id"] == allocation["worker_id"]]
        if not same:
            _refuse(f"stage {name_value(stage['stage_id'])} recorded worker "
                    f"{name_value(allocation['worker_id'])} is absent from the "
                    "current pool; conclusion cannot use another worker")
        current = same[0]
        if any(current[field] != allocation[field]
               for field in ("participant", "canonical_principal")):
            _refuse(f"stage {name_value(stage['stage_id'])} recorded worker "
                    f"{name_value(allocation['worker_id'])} changed participant "
                    "or canonical principal; conclusion requires its original identity")
        worker = self.workers.get((current["generation"], current["worker_id"]))
        if worker is None:
            _refuse(f"conclusion worker {name_value(current['worker_id'])} in "
                    f"generation {current['generation']} is not attached")
        return worker

    def conclude(self, stage, job):
        return self._conclusion_worker(stage).conclude(stage, job)

    def observe(self, stage):
        return self._reader(stage).observe(stage)

    def refresh_runtime(self, stage):
        return self._reader(stage).refresh_runtime(stage)

    def close(self):
        closed = set()
        for worker in self.workers.values():
            if id(worker) in closed:
                continue
            closed.add(id(worker))
            close = getattr(worker, "close", None)
            if close is not None:
                close()


def role_assignment(store, job_id, role):
    """The Job's binding of ROLE (a lane, or a stage key read as its frozen slot), or None."""
    return slot_assignment(store, job_id, binding_role(store, job_id, role))


def slot_assignment(store, job_id, role):
    """084T: the Job's binding held under the RESOLVED slot ROLE, read literally (never through `binding_role` again,
    so the default `review` slot is never read as a stage keyed `review` naming its own provider), or None."""
    row = read_rows(store._connection, "role_assignments", equal=(("job_id", job_id), ("role", role))).fetchone()
    if row is not None:
        return dict(row)
    # Preserve existing executions on upgrade rather than electing a successor.
    keys = list(lane_keys(store, job_id, role)) or [role]
    stages = {row["stage_id"] for row in read_rows(store._connection, "stages", equal=(("job_id", job_id),),
                                                   within=(("kind", keys),))}
    for row in read_rows(store._connection, "stage_allocations", columns=("assignment_id", "worker_id", "participant", "canonical_principal"), within=(("stage_id", stages),), order=("rowid",)):
        if answer_allocation(store, row["assignment_id"]):
            continue
        row = dict(row)
        row.pop("assignment_id")
        return dict(row, job_id=job_id, role=role)
    return None


def worker_load(store, worker_ids, settled, *, besides=None):
    """Owner ruling 2026-12-24: THE ONE LOAD MEASURE a first binding is spread by. For each of WORKER_IDS, the number
    of Runs other than BESIDES it is busy with: the Runs that are not terminal holding an unreleased allocation of it
    (`admission_drain.live_allocations`) or binding it to a slot (`admission_drain.outstanding_bindings`), SETTLED
    being the terminal Runs (`load_settled`, read before the caller's transaction). A preference among otherwise-equal
    choices only (`cost_tier.binding_sets`, `reserve`): it never makes a worker ineligible and never moves a
    binding."""
    from .admission_drain import live_allocations, outstanding_bindings
    busy = {one: set() for one in worker_ids}
    for row in outstanding_bindings(store, settled=settled):
        busy.get(row["worker_id"], set()).add(row["job_id"])
    live = live_allocations(store, settled=settled)
    if live:
        runs = {stage["stage_id"]: stage["job_id"] for stage in submission.stage_rows(store)}
        for row in live:
            busy.get(row["worker_id"], set()).add(runs.get(row["stage_id"], row["stage_id"]))
    return {one: len(held - {besides}) for one, held in busy.items()}


def load_settled(store, stage):
    """Owner ruling 2026-12-24: the terminal Runs `worker_load` leaves out, read BEFORE a reservation's transaction
    (`admission_drain.terminal_runs` is asked outside one) -- or None when the reservation of STAGE binds nothing
    afresh (`cost_tier.binds_afresh`), so no load is read."""
    from . import cost_tier
    from .admission_drain import bound_runs, terminal_runs
    if not cost_tier.binds_afresh(store, stage):
        return None
    held = {row["stage_id"] for row in allocation_rows(store) if row["allocation_state"] != "released"}
    jobs = set(bound_runs(store)) | {one["job_id"] for one in submission.stage_rows(store) if one["stage_id"] in held}
    return terminal_runs(store, sorted(jobs))


def answer_allocation(store, assignment_id):
    """Whether this allocation was reserved to ANSWER a native handoff request
    (02J) rather than to perform the Job's review role."""
    record = store.operation_record("allocation.reserve:" + assignment_id)
    if record is None or record["state"] != "committed" or record["result"] is None:
        return False
    result = json.loads(record["result"])
    return type(result) is dict and result.get("answer_destination") is not None


def bind_role(connection, stage, worker, now):
    bind_slot(connection, stage["job_id"], binding_role(_ConnectionStore(connection), stage["job_id"], stage["kind"]),
              worker, now)


def bind_slot(connection, job_id, role, worker, now):
    """Bind the Job's slot ROLE (`binding_role`) to WORKER, with its history row; 084T binds a whole set at once."""
    connection.execute("INSERT INTO role_assignments (job_id, role, worker_id, participant, canonical_principal) VALUES (?, ?, ?, ?, ?) ON CONFLICT(job_id, role) DO UPDATE SET worker_id=excluded.worker_id, participant=excluded.participant, canonical_principal=excluded.canonical_principal",
                       (job_id, role, worker["worker_id"], worker["participant"], worker["canonical_principal"]))
    connection.execute("INSERT INTO assignment_history (job_id, role, worker_id, assigned_at) VALUES (?, ?, ?, ?)",
                       (job_id, role, worker["worker_id"], now))


def reassign(store, *, operation_id, job_id, role, worker_id, expected_worker_id, actor, excluded=None, expected_generation=None):
    """Trusted owner-command leaf. Caller authenticates installed owner before replay."""
    operands = dict(job_id=job_id, role=role, worker_id=worker_id, expected_worker_id=expected_worker_id, actor=actor)
    for key, value in operands.items():
        if key != "actor":
            boundaries.text(value, key)
    boundaries.document(actor, "authenticated owner", required=("participant", "principal", "uid", "authority_uuid"))
    def perform(connection):
        from .submission import stages_of
        from .admission_drain import allows_first_assignment
        if not allows_first_assignment(store, worker_id):
            _refuse("reassignment target is closed or retired")
        from . import worker_lock
        held = worker_lock.locked(store, worker_id)
        if held:
            steps, why = worker_lock.recovery_steps(store, worker_id, worker_lock.selector_of(store))
            raise ContractRefusal("refused", "precondition",
                                  f"reassignment target {worker_id} is " + "; ".join(worker_lock.describe(one) for one in held)
                                  + "; choose an unlocked worker, or make it admissible first"
                                  + (": `" + " && ".join(steps) + "`" if steps else f" ({why})"))
        if expected_generation is not None and active_generation(store)["generation"] != expected_generation:
            raise ContractRefusal("refused", "precondition", "pool changed during reassignment; revalidate target eligibility")
        # 084C1: THE ROLE'S STAGES are the Job's stages bound under its lane (`binding_role`, `lane_keys`). An operand
        # naming one stage key (`--role design-review`, as `_reassign_fix` prints it) selects that stage; an operand
        # naming the lane selects, of two, the one the Job's current pair holds (`episodes._stored_pair`:
        # design-code/2's design review until its approval opens the continuation, then the delivery review).
        lane = binding_role(store, job_id, role)
        keys = lane_keys(store, job_id, lane)
        stages = [s for s in stages_of(store, job_id) if s["kind"] in keys]
        if lane != role:
            stages = [s for s in stages if s["kind"] == role]
        if len(stages) > 1:
            from .episodes import _stored_pair
            current = {one["stage_id"] for one in _stored_pair(store, job_id).values()}
            stages = [s for s in stages if s["stage_id"] in current]
        if len(stages) != 1:
            _refuse("reassignment requires one declared Job role")
        stage = stages[0]
        pool = active_pool_document(store)
        stage = effective_stage(stage, pool)
        change = pool.get("stage_image_upgrades", {}).get(stage["stage_id"], {})
        # 084T (review r2 7): LANE is already the resolved slot; read it literally.
        binding = slot_assignment(store, job_id, lane)
        if binding is None or binding["worker_id"] != expected_worker_id:
            _refuse("reassignment does not match the current bound worker")
        live = connection.execute("SELECT 1 FROM stage_allocations a JOIN stages s USING (stage_id) WHERE s.job_id=? AND s.kind IN (%s) AND a.allocation_state!='released'" % ", ".join("?" * len(keys)), (job_id, *keys)).fetchone()
        if live:
            _refuse("reassignment requires safe settlement of the old offer or execution")
        # 084L (owner Round 12): any worker of the stage's lane runs it (`worker_serves`, as `_eligible_workers`).
        workers = [w for w in pool_workers(store) if w["worker_id"] == worker_id
                   and worker_serves(w, stage_record(store, stage))
                   and upgrade_allows(change, worker_id, w["profile_name"], w["profile_digest"])
                   and profile_choices.matches(stage, w["profile_name"], w["profile_digest"])]
        ids, participants, principals = _exclusions(connection, stage, excluded)
        _, hard_excluded = provider_ranking(store, stage, workers)
        ids.update(hard_excluded)
        if len(workers) != 1 or workers[0]["worker_id"] in ids or workers[0]["participant"] in participants or workers[0]["canonical_principal"] in principals:
            _refuse("reassignment target violates eligibility or hard independence")
        # 05Q (review r3), 084T: AND THE BINDING SET, as the next reservation will apply it. A target in no feasible
        # binding set with the Run's other bindings (its provider has no tier map entry for a stage's tier of this
        # slot, or it would put the delivery review on a producer's provider) is refused here, before binding.
        from . import cost_tier
        kept = cost_tier.fresh_choice(store, stage, _eligible_workers(store, stage, excluded, before_tier=True))
        if kept is not None and worker_id not in kept:
            pool_facts = cost_tier.facts(store)
            from .. import exits
            # 084L4 (review r2 EDGE): the causes as they apply (without a tier map, only independence), and only the
            # workers open to the move now; qualifying ones that are locked or closed are named as such.
            from . import worker_lock
            usable = sorted(worker_lock.open_to_first(store, kept))
            held = sorted(set(kept) - set(usable))
            causes = ((["its provider's tier map lacks a tier of this slot's stages"] if cost_tier.tier_map(store) is not None else [])
                      + ["it shares a worker, participant or principal with the producer or reviewer it must stay "
                         "independent of", "the delivery review would share a producer's provider"])
            raise exits.refusal("integrity", "schema", (
                f"reassignment target {worker_id} is in no binding set that can run every stage of this Run with "
                f"its other bound workers (" + ", or ".join(causes) + "), so the next reservation would re-pick the "
                f"role; " + ((f"choose one of: {', '.join(usable)}" if usable else "no qualifying worker is open to it now")
                             + (f" (locked or closed, unlock or reopen first: {', '.join(held)})" if held else "") if kept else
                             "no worker of this role qualifies: " + cost_tier.no_choice_fix(store, stage, pool_facts))),
                [] if kept else cost_tier.no_choice_exits(store, stage, pool_facts))
        if any(binding[key] != workers[0][key] for key in ("worker_id", "participant", "canonical_principal")):
            bind_role(connection, stage, workers[0], store._now())
        return dict(operands, operation_id=operation_id)
    return store.transact("role.reassign:" + operation_id, "role.reassign", job_signature("role.reassign", operands), perform)


def provider_ranking(store, stage, workers):
    """`(ranks, hard_excluded)` for one stage's candidate workers.

    05C (SCH-3b): a fresh review is ranked by the reviewer's identity distance
    from the reviewed candidate's author(s): the index of the first attribute
    (vendor, family, model, account, worker) that differs, smaller first. A
    worker or author whose model the catalog does not know counts as the same
    as any author (the lowest rank). `--provider-diversity required` is a floor
    at the vendor level: a reviewer whose vendor is not known to differ from
    every author's is excluded (an unknown vendor is never proven to differ).
    The delivering producer's floor (a bound delivery
    reviewer under required diversity) compares vendors the same way.
    """
    from .submission import stages_of
    records = stage_roles.job_stages(store, stage["job_id"])
    record = stage_record(store, stage, records)
    if record is stage_roles.delivering(records):
        final = stage_roles.delivery_review(records)
        review_stages = [s for s in stages_of(store, stage["job_id"]) if final is not None and s["kind"] == final["key"]]
        bound = role_assignment(store, stage["job_id"], final["key"]) if final is not None else None
        if bound and any(s.get("provider_diversity") == "required" for s in review_stages):
            pool = {w["worker_id"]: w for w in active_pool_document(store)["workers"]}
            reviewer = identity_of(pool.get(bound["worker_id"]))
            return {}, {w["worker_id"] for w in workers if not vendor_floor_met(identity_of(pool.get(w["worker_id"])), [reviewer])}
        return {}, set()
    if not stage_roles.is_review(record):
        return {}, set()
    authors = _producer_identities(store, stage)
    pool = {w["worker_id"]: w for w in active_pool_document(store).get("workers", [])}
    ranks, floor = {}, set()
    for w in workers:
        mine = identity_of(pool.get(w["worker_id"]))
        ranks[w["worker_id"]] = review_rank(mine, authors)
        if not vendor_floor_met(mine, authors):
            floor.add(w["worker_id"])
    return ranks, (floor if stage.get("provider_diversity") == "required" else set())


def identity_of(worker):
    """05C: a pool worker's identity. A worker from a generation activated
    before 05C carries none: its vendor is its provider's (so a frozen Run's
    required diversity keeps its meaning), family and model are unknown."""
    from .model_catalog import ORDER, LEGACY_PROVIDER_VENDORS
    if type(worker) is not dict:
        return {key: None for key in ORDER}
    held = worker.get("identity")
    if type(held) is dict:
        return {key: held.get(key) for key in ORDER}
    # 05Q (review r2): the vendor rc.9 gave the provider, a constant: this
    # runs inside a reservation, which reads no catalog file.
    return {"vendor": LEGACY_PROVIDER_VENDORS.get(worker.get("provider")), "family": None, "model": None,
            "account": None, "worker": worker.get("worker_id")}


LOWEST_RANK = 5  # len(model_catalog.ORDER): nothing known to differ


def identity_rank(reviewer, author):
    """The index of the first identity attribute in which `reviewer` differs
    from `author`, else LOWEST_RANK. A known vendor difference ranks first even
    when a model is unknown (a vendor is the provider's, never guessed); past
    the vendor, an unknown model (no catalog family) counts as the same as any author."""
    from .model_catalog import ORDER
    if vendor_differs(reviewer, author):
        return 0
    if reviewer.get("family") is None or author.get("family") is None:
        return LOWEST_RANK
    for index, key in enumerate(ORDER):
        if reviewer.get(key) is not None and author.get(key) is not None and reviewer[key] != author[key]:
            return index
    return LOWEST_RANK


def review_rank(reviewer, authors):
    """SCH-3b: THE ONE RANK of a reviewer identity against the producer identities it reviews (AUTHORS), smaller
    first: the farthest `identity_rank` from every author, LOWEST_RANK with none. `provider_ranking` (a fresh review)
    and `cost_tier.binding_sets` (a binding set's review distance) both read it."""
    return max((identity_rank(reviewer, author) for author in authors), default=LOWEST_RANK)


def preference(distance, off_lane):
    """084L2: THE ONE ORDER among eligible workers after hard rules and kept bindings, for `reserve`'s fresh choice and
    `cost_tier.binding_sets`' sets alike: SCH-3b's identity DISTANCE (`review_rank`; another vendor first, owner Round
    13), then the number of workers OFF_LANE -- composed for another lane than their slot's (`home_lane`), a
    preference only (owner Round 12). Smaller first."""
    return (distance, off_lane)


def vendor_floor_met(reviewer, authors):
    """SCH-3b: whether a reviewer identity meets `--provider-diversity required`'s vendor floor against AUTHORS: a
    vendor known to differ from every author's (never met with no author)."""
    return bool(authors) and all(vendor_differs(reviewer, author) for author in authors)


def vendor_differs(one, other):
    return one.get("vendor") is not None and other.get("vendor") is not None and one["vendor"] != other["vendor"]


def _producer_identities(store, stage):
    """The identities of the latest design/implementation producer(s) a review
    is ranked against, from the pool generation each was allocated in."""
    authors = []
    jobs = [stage["job_id"]]
    prior = _prior_producer_job(store._connection, stage["job_id"])
    if prior:
        jobs.append(prior)
    for job in jobs:
        stages = {row["stage_id"] for row in read_rows(store._connection, "stages",
            equal=(("job_id", job),), within=(("kind", stage_keys(store, job, stage_roles.is_producer)),))}
        for row in read_rows(store._connection, "stage_allocations", within=(("stage_id", stages),), order=("-rowid",), limit=1):
            generation = read_rows(store._connection, "pool_generations", equal=(("generation", row["generation"]),)).fetchone()
            worker = next(w for w in json.loads(generation["document"])["workers"] if w["worker_id"] == row["worker_id"])
            authors.append(identity_of(worker))
    return authors


def worker_identity_of(store, allocation):
    """05C: the configured identity of the worker an allocation reserved, as
    its own pool generation froze it; None without an allocation. 083: with
    the worker's provider when its generation names one, so a phase's detail
    says which provider served it."""
    if not allocation or allocation.get("generation") is None or allocation.get("worker_id") is None:
        return None
    workers = _generation_workers(store, allocation["generation"], allocation.get("generation_digest"))
    worker = workers.get(allocation["worker_id"]) if workers is not None else None
    if worker is None:
        return None
    held = dict(identity_of(worker), **({"provider": worker["provider"]} if worker.get("provider") else {}))
    # 084T (review r1): A MAPPED ASSIGNMENT RAN THE TIER MAP'S MODEL (and provider), not the one the worker was
    # composed with.
    from .cost_tier import assigned_selection
    selected = assigned_selection(store, allocation.get("assignment_id")) if allocation.get("assignment_id") else None
    if selected is None:
        return held
    from . import model_catalog
    try:
        mapped = model_catalog.identity(selected["provider"], selected["requested_model"], held["account"],
                                        held["worker"], level=selected["reasoning_level"])
    except model_catalog.CatalogRefusal:
        mapped = {"family": None, "model": selected["requested_model"] + "@" + selected["reasoning_level"]}
    return dict(held, family=mapped["family"], model=mapped["model"], provider=selected["provider"])


_GENERATION_WORKERS = {}


def _generation_workers(store, generation, digest=None):
    """A pool generation's workers by id. A generation document never
    changes, so its decoded workers are memoized by its content digest."""
    if digest is not None and digest in _GENERATION_WORKERS:
        return _GENERATION_WORKERS[digest]
    row = read_rows(store._connection, "pool_generations", equal=(("generation", generation),)).fetchone()
    if row is None:
        return None
    workers = {w["worker_id"]: w for w in json.loads(row["document"]).get("workers", [])}
    if row["digest"] is not None:
        if len(_GENERATION_WORKERS) > 256:
            _GENERATION_WORKERS.clear()
        _GENERATION_WORKERS[row["digest"]] = workers
    return workers


def capacity_wait(store, stage, excluded=None):
    """Display-only observation of ready work, using reservation eligibility.

    Missing eligibility, admission fences and recovery-required capacity are
    not ordinary capacity waits. The scheduler still owns queued/admit and
    revalidates every fact under its reservation transaction.
    """
    from ..records import Records
    from . import admission_drain
    # 05U: only paused candidates is WAITING naming the account and its
    # resume, over reservation's own eligibility (also for an underway Run
    # during a drain).
    from . import account_pause
    paused = account_pause.observed(store, stage, excluded)
    if paused is not None:
        return paused
    if admission_drain.execution_state(store)["open"] or admission_drain.drain_state(store)["open"]:
        return None
    if excluded is None:
        excluded = recorded_exclusions(store, stage)
    try:
        _, _, eligible, _, _ = _eligible_workers(store, stage, excluded)
    except ContractRefusal:
        return None
    from .native_handoffs import pending_answer_destination
    from .worker_lock import applying
    locks = applying(store)
    eligible = [worker for worker in eligible if worker["worker_id"] not in locks]
    binding = (None if pending_answer_destination(store, stage) is not None
               else role_assignment(store, stage["job_id"], stage["kind"]))
    if binding:
        eligible = [worker for worker in eligible if all(worker[key] == binding[key]
                    for key in ("worker_id", "participant", "canonical_principal"))]
    else:
        eligible = [worker for worker in eligible if admission_drain.allows_first_assignment(store, worker["worker_id"])]
    eligible = account_pause.unpaused(store, eligible)
    if not eligible:
        return None
    connection = store._connection
    live = (connection.tables["capacity_allocations"] if isinstance(connection, Records)
            else read_rows(connection, "stage_allocations", within=(("allocation_state", ("reserved", "recovery-required")),)))
    live = list(live)
    occupied = lambda worker, row: worker["worker_id"] == row["worker_id"] or worker["canonical_principal"] == row["canonical_principal"]
    if any(not any(occupied(worker, row) for row in live) for worker in eligible):
        return None
    if any(row["allocation_state"] == "recovery-required" and occupied(worker, row) for row in live for worker in eligible):
        return None
    # 095: and the bound worker this wait is held for, when the Run's binding decided the candidates (one decision,
    # read by the status projection to name what that worker runs).
    return dict(state="WAITING", reason="Waiting for worker capacity", workers=[worker["worker_id"] for worker in eligible],
                **({"bound": binding["worker_id"]} if binding else {}))


REPLACEMENT_BARRIER = 'run-replacement.barrier'
REPLACEMENT_ACTIVE = 'run-replacement.active'


def require_run_dispatch(store, job_id):
    from . import run_replacement
    run_replacement.require_unfenced(store._connection, job_id)
    for reserved in run_replacement.reservations(store._connection):
        if reserved['job_id'] == job_id:
            if any(run_replacement.final_disposition_in(store._connection, prior) is not None for prior in job_control.run_lineage_in(store._connection, job_id)[1:]):
                _refuse('predecessor final disposition prevents successor launch')
            row = store.operation_record(REPLACEMENT_ACTIVE + ':' + reserved['operation_id'])
            if row is None or row['state'] != 'committed':
                _refuse('replacement awaits its exact acting-Run transfer')


def replacement_lineage(store, prior):
    """The Runs a replacement of `prior` answers for: its lineage and every
    publication recovery of one of them. One reading, for the barrier and for
    `run_replacement.acceptance`."""
    from . import publication_recovery
    jobs = set(job_control.run_lineage_in(store._connection, prior))
    jobs.update(job['job_id'] for job in submission.job_rows(store) if publication_recovery.prior_job_in(store._connection, job['job_id']) in jobs)
    return jobs


def integration_holds(store, stage, integration_account=None):
    """THE INTEGRATION RULE OF A REPLACEMENT, for one stage: [(kind, attempt)],
    one for each attempt of an integration `stage` that holds or held a
    scheduler allocation and whose disposition does not let a successor
    launch. With no `integration_account` to read a disposition from, every
    such attempt holds ('integration disposition unavailable'): that is what
    the `job replace-run` command meets, since it is handed none.

    ONE RULE, TWO READERS (05S round 4, T1): `replacement_barrier` holds on
    these, and `run_replacement.acceptance` -- what decides whether the cancel
    and re-run pair is printed at all -- refuses on the same ones."""
    from . import episodes
    found = []
    if stage['kind'] != 'integration':
        return found
    for episode in episodes.episodes_of(store, stage['stage_id']):
        if allocation_of(store, episode['attempt_id']) is None:
            continue
        if integration_account is None:
            found.append(('integration disposition unavailable', episode['attempt_id']))
            continue
        account = integration_account(episodes.attempting(stage, episode))
        if account is not None:
            found.append(('committed integration prevents successor launch' if account['committed'] else 'integration requires reconciliation', episode['attempt_id']))
    return found


def replacement_barrier(store, authority, control, binding, *, integration_account=None):
    """Read exact outstanding owners; absence or a stop request is not cessation."""
    from . import admission_drain, run_replacement, publication_recovery, publication_execution
    from ..worker_manager import owner_phase_start as custody
    work_id, prior = binding['work_id'], binding['predecessor']
    jobs = replacement_lineage(store, prior)
    holds = []
    def hold(kind, identity):
        holds.append(dict(kind=kind, identity=identity))
    for intent in admission_drain.pending_effects(store):
        # Work 03P: a launch that failed before its runtime started is over;
        # the serving tick ends its intent, and this read does not wait on it.
        # 09G: so is an admit a complete cancellation retired or fenced unstarted.
        if intent['job_id'] in jobs and not admission_drain.failed_before_runtime(store, intent, control):
            hold('dispatch intent requires reconciliation', intent['operation_id'])
    for job_id in sorted(jobs):
        if run_replacement.final_disposition_in(store._connection, job_id) is not None:
            hold('final disposition prevents successor launch', job_id)
        for stage in submission.stages_of(store, job_id):
            for kind, attempt in integration_holds(store, stage, integration_account):
                hold(kind, attempt)
            for allocation in allocation_rows(store, stage['stage_id']):
                if allocation['allocation_state'] != 'released' or settlement_pending(store, allocation['assignment_id']):
                    hold('allocation requires settlement', allocation['assignment_id'])
        if publication_recovery.prior_job_in(store._connection, job_id) is not None:
            settled = publication_execution.settlement_of(store, job_id)
            never_launched = publication_execution.launch_of(store, job_id) is None and publication_execution.owner_item_of(store, job_id) is not None
            if settled is None and not never_launched:
                hold('publication requires settlement', job_id)
    from ..worker_manager import attempts, offers
    runtimes = attempts.runtime_recovery_inventory(control)
    for record in runtimes:
        fixed = record['runtime']['assignment']
        if fixed['work_ref'] != dict(authority_uuid=store.authority_uuid, work_id=work_id):
            continue
        if not (admission_drain._settled_runtime(record) or custody._ceased(control, record)):
            hold('runtime custody requires positive cessation and returned resources', record['attempt_id'])
    for offer in admission_drain._unsettled_offers(control, runtimes):
        if offer['work_id'] == work_id and offer['authority_uuid'] == store.authority_uuid:
            hold('offer requires settlement', offer['offer_id'])
    for line in read_rows(control._connection, 'review_lines', columns=('line_id',), equal=(('authority_uuid', store.authority_uuid), ('work_id', work_id))):
        for table, key in (('line_writers', 'writer_id'), ('review_attachments', 'attachment_id')):
            for active in read_rows(control._connection, table, columns=(key, 'runtime_attempt_id'), equal=(('line_id', line['line_id']), ('state', 'active'))):
                hold('custody resource requires release', active[0])
                holds[-1]['attempt_id'] = active[1]  # 03U: the attempt that holds it, for the refusal
    work = authority.project_work(work_id)
    if work['status'] != 'open' or work['phase'] != 'queued' or work['gate'] is not None or authority.assignment_of(work_id) is not None:
        hold('Authority assignment or closed Job', work_id)
    runs = authority.job_runs(work_id)
    if runs['selected_job_id'] != binding['job_id'] or runs['satisfying_job_id'] is not None:
        hold('selection moved or Job satisfied', work_id)
    return dict(binding=binding, holds=holds)


def resume_replacements(store, authority, control, *, integration_account=None):
    """Resume the journaled composition; never invent a successor or stop act."""
    from . import run_replacement, creation
    from ..authority import run_selection, Refusal
    answers = []
    # 03F: heal a withdrawal interrupted between its Run-store and Authority halves.
    for reserved in run_replacement.reservations(store._connection):
        if (run_replacement.withdrawn_in(store._connection, reserved['operation_id']) is not None
                and store.operation_record(run_replacement.WITHDRAWN_COMPLETE + ':' + reserved['operation_id']) is None
                and not run_replacement.refused_this_incarnation(store, reserved['operation_id'], run_replacement.HEAL_REFUSED)):
            try:
                run_replacement.complete_withdrawal(store, authority, run_replacement.withdrawn_in(store._connection, reserved['operation_id']), reserved)
            except (ContractRefusal, Refusal) as refusal:
                # Recorded like a refused admission (once per incarnation) and
                # shown on the 'withdrawing' status with the rerun command.
                run_replacement.record_refusal(store, reserved, refusal, run_replacement.HEAL_REFUSED)
    for row in store._connection.execute("SELECT result FROM operations WHERE kind=? AND state='committed' ORDER BY rowid", (run_replacement.BIND,)).fetchall():
        binding = json.loads(row[0])
        operation = binding['operation_id']
        if store.operation_record(REPLACEMENT_ACTIVE + ':' + operation) is not None:
            continue
        # 03F: a withdrawn replacement is never resumed, and one this serving
        # incarnation already refused is not retried in a hot loop: it is
        # retried once per manager start (e.g. after deploying a fix).
        if run_replacement.withdrawn_in(store._connection, operation) is not None:
            continue
        if run_replacement.refused_this_incarnation(store, operation):
            continue
        try:
            answer = _resume_one(store, authority, control, binding, integration_account=integration_account)
        except (ContractRefusal, Refusal) as refusal:
            # 03F CONTAINMENT: one binding's refusal is recorded durably and
            # visibly against its Run and Job; the other bindings and the rest
            # of the serving tick proceed.
            run_replacement.record_refusal(store, binding, refusal)
            answers.append(dict(binding=binding, holds=[], refused=getattr(refusal, 'message', str(refusal))))
            continue
        if answer is not None:
            answers.append(answer)
    # 03F2: an admitted replacement supersedes its predecessor (contained per
    # item); this also heals replacements admitted before the disposition existed.
    run_replacement.supersede_admitted(store, control)
    return answers


def _resume_one(store, authority, control, binding, *, integration_account=None):
    from . import run_replacement, creation
    from ..authority import run_selection, Refusal
    operation = binding['operation_id']
    barrier = replacement_barrier(store, authority, control, binding, integration_account=integration_account)
    if barrier['holds']:
        return barrier
    # Inputs are recorded before acting authority transfers. Admission
    # allocates no worker and its stages remain fenced until ACTIVE.
    creation.admit_replacement(store, binding)
    def ready(connection):
        # Local effects cannot be newly admitted after the reservation;
        # reread finality at this last local cut before crossing owners.
        if run_replacement.final_disposition_in(connection, binding['predecessor']) is not None:
            _refuse('predecessor final disposition prevents acting transfer')
        return barrier
    durable = store.transact(REPLACEMENT_BARRIER + ':' + operation, REPLACEMENT_BARRIER,
        job_signature(REPLACEMENT_BARRIER, binding), ready)
    try:
        transferred = run_selection.transfer_acting(authority._core, binding=binding, barrier=durable)
    except Refusal:
        # Closure can win at the other store. Retain the admitted but
        # unlaunched selection; never infer transfer from a lost reply.
        return barrier
    store.transact(REPLACEMENT_ACTIVE + ':' + operation, REPLACEMENT_ACTIVE,
        job_signature(REPLACEMENT_ACTIVE, binding), lambda connection: transferred)
    return barrier
