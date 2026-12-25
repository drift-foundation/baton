"""The owners an ordinary template creation composes. W361912.

TWO OBJECTS, AND NEITHER HOLDS A RULE. `creation.create` decides; these reach
the right owner and report what it says. That split is `fresh_attempt_ports`'
and it is the same sentence from DESIGN REC-7 that produced it: "script-side
prechecks cannot substitute for manager enforcement". An adapter that decided
whether a derived profile was good enough would be the pilot's helper again
under a new name.

`DeploymentDerivation` answers the four facts an operator must not be asked
for. `NewJobBinding` is `fresh_attempt_ports.DeploymentBinding` plus the one
verb it could not have: binding a Job that has no predecessor to be derived
from. The Work authorization, the instance guard and the host exclusion are
`fresh_attempt_ports`' own classes, reused as they are -- a second copy of
`WorkAuthorization` would be a second account of the Authority.
"""

import json
from pathlib import Path

from baton_v12 import exits
from baton_v12.contracts import ContractRefusal
from baton_v12.contracts.errors import name_value
from baton_v12.contracts.manifest import job_input_identity

from tools.fresh_attempt_ports import (BindingRefusal, DeploymentBinding,
                                       InstanceOwnership, WorkAuthorization,
                                       instance_identity)

__all__ = ["BindingRefusal", "DeploymentDerivation", "InstanceOwnership",
           "NewJobBinding", "WorkAuthorization", "instance_identity"]


class ImplementationWorkerRequired(BindingRefusal):
    code = "implementation-worker-required"


def served_templates(held):
    """07U, 084B2b (review r1 K): THE ONE ANSWER to which built-in templates the pool of HELD (a held deployment
    configuration, `stage_execution.held_configuration`) runs: every one whose stages a binding set runs
    (`infeasible`, at the start tier). 084B2d (owner: any worker serves any stage): a worker's declared outputs or
    role decide nothing -- the stage supplies its outputs when it is served (`job_task.with_outputs`). The pool may
    hold no stage worker: then it runs none."""
    from baton_v12.job_manager import scheduler, stage_roles, templates
    pool = pool_of(held)
    workers = scheduler.stage_workers(held["workers"])
    return sorted(version for version in templates.TEMPLATES
                  if workers and infeasible(pool, stage_roles.template_stages(version)) is None)


def installed_file(version, destination):
    """084B2c: the checked file (`templates.installed_templates`) of the team template VERSION names, installed at
    DESTINATION (`template add`); None for a built-in, without a destination, or for a name not installed there
    (`templates.run_template` then refuses it in `template_of`'s words)."""
    from baton_v12.job_manager import templates
    if version in templates.TEMPLATES or destination is None:
        return None
    return templates.installed_templates(destination).get(templates.short_name(version))


# -- 084B2b (proposal 2.6/2.7): checked up front, never mid-Run ---------------------------------------------------
#
# A worker serves any stage (owner Round 12). Whether a pool can run a template is ONE question, asked through 084T's one feasibility function (`cost_tier.infeasible` over
# `cost_tier.binding_sets`) with every stage record and the pool's tier map -- None when unset, the transitional policy
# `cost_tier` alone holds -- over the pool document the instance's configuration freezes (`stage_execution._pool`), by
# `template check --instance`, `template add`, creation and `job replace-run`.

_EXITS = 8


def pool_of(held):
    """The pool document a held deployment configuration (`stage_execution.held_configuration`) freezes: its workers
    as `binding_sets` reads them (principals included) and its catalog (start tier, tier map)."""
    from baton_v12.job_manager import scheduler
    from tools import stage_execution
    try:
        pool = stage_execution._pool(held, None)
    except ContractRefusal as refusal:
        raise BindingRefusal(str(refusal)) from None
    # Review r1 2/3: AND EACH WORKER'S PRINCIPAL as its deployment names it (`scheduler.worker_shape`), which
    # independence compares: two workers of one principal never review each other. The pool document leaves it to
    # the Authority's resolution at activation.
    principals = {one["worker_id"]: scheduler.worker_shape(one)["canonical_principal"] for one in held["workers"]}
    return dict(pool, workers=[dict(one, canonical_principal=principals.get(one["worker_id"]))
                               for one in pool.get("workers") or [] if type(one) is dict])


def instance_pool(destination):
    """`pool_of` the instance at DESTINATION as configured now; refused (BindingRefusal) when it has no deployment
    configuration yet."""
    return pool_of(DeploymentDerivation(destination).held())


def template_records(version, destination=None):
    """THE STAGE RECORDS an up-front check reads for VERSION: a built-in's (`stage_roles.template_stages`), else -- an
    installed team template (`template add`) of the instance at DESTINATION -- its installed file's
    (`stage_roles.file_stages`); a name that is neither is refused in `templates.template_of`'s words."""
    from baton_v12.job_manager import stage_roles
    held = installed_file(version, destination)
    return stage_roles.template_stages(version) if held is None else stage_roles.file_stages(held)


def _default(pool, tier):
    catalog = pool.get("catalog") or {}
    return ({"tier": catalog.get("start_tier"), "reason": "start"} if tier is None
            else {"tier": tier, "reason": "owner"})


def _workers(pool):
    return [one for one in pool.get("workers") or [] if type(one) is dict]


def _tier_map(pool):
    """The pool's tier map, or None when it froze none (`cost_tier`'s transitional policy reads None)."""
    from baton_v12.job_manager import model_catalog
    return (pool.get("catalog") or {}).get(model_catalog.TIER_MAP) or None


def request_choices(selection):
    """084B2b (review r2 K): THE ONE READING of a creation selection's worker choices -- `(pin, eligible_profiles,
    diversity)`: its `implementation_worker`, its `eligible_profiles` (stage kind -> installed profile names) and its
    `provider_diversity` -- each refused when malformed. The derivation and the up-front check both read it."""
    choices = selection.get("eligible_profiles", {})
    diversity = selection.get("provider_diversity")
    if type(choices) is not dict or set(choices) - {"design", "implementation", "review"}:
        raise BindingRefusal("eligible_profiles must map implementation/review to installed profile names")
    if diversity not in (None, "preferred", "required"):
        raise BindingRefusal("provider_diversity must be preferred or required")
    return selection.get("implementation_worker"), choices, diversity


def pin_of(producer, records):
    """The `binding_sets` FIXED of a creation pin (--implementation-worker): the slot of the Run's first producer
    among its frozen RECORDS (084B2c review r2 1: its provider binding included), which its producers share
    (`scheduler.run_slots`); empty without one."""
    from baton_v12.job_manager import cost_tier, stage_roles
    first = next((one for one in records if stage_roles.is_producer(one)), None)
    return {cost_tier.slot(first): producer} if producer is not None and first is not None else {}


def chosen_workers(found, names, shared, kind):
    """THE ONE READING of stage KIND's requested profile NAMES (review r2 K/5): the workers of FOUND (those eligible
    for the stage) carrying them, refused unless NAMES is a nonempty unique list each on one of them -- naming the
    profiles that are not, the stage and the fix (review r3 EDGE). SHARED names the stage keys of the binding the
    stage shares (one producer binding: each names the same workers)."""
    if type(names) is not list or not names or any(type(name) is not str for name in names) or len(set(names)) != len(names):
        raise BindingRefusal("eligible profile names must be a nonempty unique list")
    kept = [one for one in found if one["deployment"]["profile_name"] in names]
    missing = sorted(set(names) - {one["deployment"]["profile_name"] for one in kept})
    if missing:
        eligible = sorted({one["deployment"]["profile_name"] for one in found})
        raise BindingRefusal(
            "requested profile is not installed for this role: --" + kind + "-profile " + ", ".join(missing)
            + " is on no worker eligible for the " + kind + " stage (eligible there: " + (", ".join(eligible) or "none")
            + ")" + (f", or the profiles named for {', '.join(shared)} differ: they share the Run's one producer "
                     f"binding, so each names the same workers" if len(shared) > 1 else "")
            + ". Fix: change or drop --" + kind + "-profile; nothing was created or scheduled")
    return kept


def selection_slots(lanes, records):
    """`(candidates, slots)`: each stage's selected workers of LANES (`{stage key: [worker]}`) as `binding_sets`'
    CANDIDATES by slot (stages sharing a slot hold the workers they all name), and each stage's slot, read through the
    Run's stage RECORDS (`stage_roles.stage_of`, review r1 1; one lane per stage, never collapsed by role label)."""
    from baton_v12.job_manager import cost_tier, stage_roles
    candidates, slots = {}, {}
    for kind, found in lanes.items():
        key = slots[kind] = cost_tier.slot(stage_roles.stage_of(records, kind))
        ids = {one["worker_id"] for one in found}
        candidates[key] = ids if key not in candidates else candidates[key] & ids
    return candidates, slots


def infeasible(pool, records, *, tier=None, diverse=False, candidates=None, fixed=None):
    """Why POOL (`instance_pool`) cannot run every template stage of RECORDS (frozen stage records), naming each stage,
    its tier and the providers that lack it; None when a binding set exists. Every record and the map go straight to
    084T's one feasibility function (`cost_tier.infeasible`); stages without a `tier` run at TIER (the owner's
    `--tier`), else the instance's start tier; DIVERSE is the Run's required provider diversity; CANDIDATES and FIXED
    its selection (`DeploymentDerivation._selected_slots`)."""
    from baton_v12.job_manager import cost_tier
    return cost_tier.infeasible(records, _workers(pool), _tier_map(pool), _default(pool, tier), candidates=candidates,
                                fixed=fixed, diverse=diverse)


def infeasible_exits(pool, records, selector, *, tier=None):
    """The fixes for `infeasible`'s cause, as data: `pool set-tier` for each stage's tier on each provider that serves
    it and lacks an entry; `pool add-worker` for a stage naming a provider no worker runs; and otherwise (the cause is
    independence or the delivery review's provider) `pool add-worker` for another worker."""
    from baton_v12.job_manager import cost_tier, model_catalog, stage_roles
    from tools import pool as pools
    held_map = _tier_map(pool)
    default = _default(pool, tier)
    workers = _workers(pool)
    found = {}

    def one_exit(label, words, text):
        argv, fill = pools.template(words)
        found.setdefault(tuple(argv), exits.exit(label, argv, text, fill))

    for one in cost_tier._template_stages(records):
        lane, provider = cost_tier._slot_parts(cost_tier.slot(one))
        at = cost_tier.stage_tier(one, default)[0]
        serving = sorted({w["provider"] for w in workers if cost_tier._serves(w, provider) and w.get("provider")})
        if provider is not None and provider not in serving:
            one_exit("Worker " + provider, pools.add_worker_words(lane, selector),
                     "add a " + provider + " worker for stage " + one["key"])
        # The one reader of the entries a stage lacks (`cost_tier.unmapped_needs`), the reservation's too.
        for each, at in cost_tier.unmapped_needs([one], workers, held_map, default) if held_map is not None else ():
            one_exit("Tier " + each + " " + str(at), model_catalog.set_tier_argv(each, at, selector=selector),
                     "map tier " + str(at) + " of " + each + " to a model@level (stack stopped)")
    if not found:
        one_exit("Worker", pools.add_worker_words(stage_roles.KIND_LANES[stage_roles.REVIEW], selector),
                 "add a worker independent of every producer (of another provider when diversity is required)")
    return list(found.values())[:_EXITS]


def refuse_infeasible(pool, records, what, selector, *, tier=None, diverse=False, candidates=None, fixed=None,
                      effect="nothing was created or scheduled"):
    """Refuse (BindingRefusal, its fixes as data) when POOL cannot run every stage of RECORDS (`infeasible`); WHAT
    names the template."""
    cause = infeasible(pool, records, tier=tier, diverse=diverse, candidates=candidates, fixed=fixed)
    if cause is None:
        return
    refusal = BindingRefusal(
        "this instance's pool cannot run " + what + ": " + cause + ". Map the missing tiers with `pool set-tier` or "
        "add a worker with `pool add-worker` (the commands below), then run the same command again; " + effect)
    raise exits.attach(refusal, infeasible_exits(pool, records, selector, tier=tier))


def refuse_infeasible_run(jobs, job_id, work_id, root, selector, *, tier=None, effect):
    """084B2b (review r1 8): a successor Run of Job JOB_ID's template (its frozen stage records,
    `stage_roles.job_stages`) is checked against the pool of the instance at ROOT (its destination) before it is
    recorded, at TIER (the owner's `--tier` for it), else the Work's recorded owner tier, else the start tier, under
    the provider diversity the Job's Runs were created with (`scheduler.run_diversity`, review r1 8)."""
    from baton_v12.job_manager import cost_tier, scheduler, stage_roles
    if tier is None:
        owner = cost_tier.owner_tier(jobs, work_id)
        tier = owner["tier"] if owner else None
    stages = stage_roles.job_stages(jobs, job_id)
    pool = instance_pool(root)
    refuse_infeasible(pool, stages, "this Job's template", selector, tier=tier,
                      diverse=scheduler.run_diversity(jobs, job_id) == "required",
                      candidates=inherited_candidates(jobs, job_id, pool, stages), effect=effect)


def inherited_candidates(jobs, job_id, pool, stages):
    """084B2c (084B2b r3 EDGE): `binding_sets`' CANDIDATES a successor of Job JOB_ID inherits -- each template stage's
    slot restricted to the workers of POOL (`instance_pool`) whose profile, name and digest, its resolution's stage
    admits (`profile_choices.matches`: its eligible profiles, else its one profile), which the successor is resolved
    with (`replace_run._successor_resolution`); kinds sharing a slot hold the workers they all name. None for a Job
    with no retained resolution."""
    from baton_v12.job_manager import cost_tier, creation, profile_choices, stage_roles
    origin = stage_roles.origin_job(jobs, job_id)
    resolution = None if origin is None else creation.resolution_of(jobs, origin)
    if resolution is None:
        return None
    records = {one["key"]: one for one in cost_tier._template_stages(stages)}
    candidates = {}
    for one in resolution["stages"]:
        if one["kind"] not in records:
            continue
        ids = {w["worker_id"] for w in _workers(pool) if profile_choices.matches(one, w.get("profile_name"), w.get("profile_digest"))}
        key = cost_tier.slot(records[one["kind"]])
        candidates[key] = ids if key not in candidates else candidates[key] & ids
    return candidates


def preflight(request, place):
    """084B2b (reviews r1-r3 5): a scheduling request no store holds as pending or created is checked against the
    instance's pool BEFORE ITS FIRST EFFECT -- before its operands are retained and before its Job identity is reserved
    or a refused attempt is requeued -- through the derivation's own check (`DeploymentDerivation.preflight`), at the
    captured Work's owner tier when one is recorded. A request the Job store holds pending or created (retried after a
    pool change) answers from its receipt instead, so it is never told nothing was created. The store is read through
    the one read-only opener (`instance.read_stores`)."""
    from baton_v12.job_manager import creation
    from tools import instance
    root = place["instance"]
    tier = None
    with instance.read_stores(instance.read(instance.layout(root)["instance"]), incarnation="creation-preflight") as (
            _, jobs):
        if jobs is not None:
            if answered(jobs, request):
                return
            tier = creation.request_owner_tier(jobs, request)
    DeploymentDerivation(root).preflight(request, tier=tier)


def answered(jobs, request):
    """Whether the Job store JOBS answers REQUEST from a receipt (its request pending or created, or the creation
    recorded), so no pool check applies; a refused request is asked again before it is requeued (review r3 5)."""
    from baton_v12.job_manager import creation, creation_requests
    job_id = request["task"].get("job_id")
    if job_id is None:
        return False
    held = creation_requests.status(jobs, job_id)
    return (held is not None and held["state"] != "refused") or creation.recorded_creation(jobs, request)[0]


class DeploymentDerivation:
    """The four Job facts this deployment holds about its installed workers.

    WHY THIS EXISTS AT ALL, in the words of the rule it serves.
    `stage_execution._disagreements` decides which configured worker may serve
    a stage by comparing, per stage, the serving worker's `launch_role`
    against the stage kind, its manifest Work against the binding's Work, its
    `profile_name` and `profile_digest` against the stage's,
    `job_input_identity(manifest)` against the Job's `input_digest`, and its
    `policy_digest` against the Job's. Four of those are operands a
    submission carries, and all four are facts about the workers somebody
    installed. So they are derived here and never typed.

    THE DOCUMENT IS READ THROUGH ITS OWNER.
    `stage_execution.held_configuration` proves a deployment document and
    REPLACES each worker's
    deployment with the owned form `single_worker` actually derives -- so
    reading the raw file and picking members out of it would derive from
    something no serving component ever sees. This asks the owner and then
    reads its answer.

    AND A DISAGREEMENT IS A REFUSAL, NOT A CHOICE. If two workers of one role
    carry different profiles, or the implementation and review lanes disagree
    about the Job input or the policy, this refuses naming both values. A port
    that picked one would be choosing a security operand for a Job, which is
    the invisible choice `ManagerOperations.admit` names in as many words.
    """

    def __init__(self, root, *, identity=None, kinds=("implementation",
                                                      "review")):
        self._root = Path(root)
        self._identity = identity
        # WHICH LANES THIS CREATION NEEDS, supplied rather than assumed. The
        # template says which stages a Job owes; a port that derived every
        # configured role would refuse a deployment whose integration worker
        # disagreed about a Job that has no integration stage.
        self._kinds = tuple(kinds)

    def instance(self):
        return self._identity

    def configuration(self):
        from tools import bootstrap

        place = Path(bootstrap.layout(self._root)["configuration"])
        if not place.exists():
            raise BindingRefusal(
                f"{place} does not exist; this instance has emitted no "
                f"deployment configuration, so there is nothing to derive a "
                f"Job's input, policy, Work or profiles from")
        return json.loads(place.read_text())

    def _destination(self):
        return self._root if self._root.is_dir() else None

    def template_file(self, version):
        """084B2c: the installed team template file VERSION names on this instance (`installed_file`), the definition
        a Run of it is resolved from (`templates.run_template`); None for a built-in."""
        return installed_file(version, self._destination())

    def held(self):
        from tools import stage_execution

        return stage_execution.held_configuration(self.configuration())

    def derived(self, selection=None):
        """The derivation `creation.create` holds to a closed shape.

        W363066: AND WITH A SELECTION IT ANSWERS FOR THAT JOB'S OWN TASK.
        Without one it answers the installed facts, which is what a caller
        that only wants to know what this pool is configured for asks for.
        With one, `job_task.per_job_delivery` composes this Job's task bytes
        and the manifest that names them, and the `input_digest` answered is
        that manifest's Job-scoped identity -- so the Job the creation records
        and the document its workers will serve agree by construction rather
        than by a later comparison.
        """
        held = self.held()
        producer = None
        choices = {}
        diversity = None
        verification_project = None
        if isinstance(selection, dict):
            selection = dict(selection)
            verification_project = selection.pop("verification_project", None)
            producer, choices, diversity = request_choices(selection)
            for member in ("implementation_worker", "eligible_profiles", "provider_diversity"):
                selection.pop(member, None)
        from baton_v12.job_manager import cost_tier, scheduler, stage_roles
        records = [stage_roles.key_stage(kind) for kind in self._kinds]
        version = selection.get("template_version") if isinstance(selection, dict) else None
        if version:
            # 084B2b (no template is special; review r1 C-b): the selected template's own stage records, keyed by
            # stage key (design-code/2's design-review stays its own stage), its template stages by their owner
            # (`cost_tier._template_stages`) -- never a named template; 084B2c: a team template's installed file's.
            records = cost_tier._template_stages(template_records(version, self._destination()))
        # 084L (owner Round 12, 2026-12-22: "workers can fulfil any role"): EACH STAGE'S WORKERS BY THE ONE
        # ELIGIBILITY (`scheduler.eligible` via `scheduler.eligible_among`), decided from the whole Run -- a worker
        # takes a stage if every stage can still be served once it does; a configured role restricts nothing
        # (`scheduler.stage_workers`). design-code/2's design and implementation share one producer binding
        # (`scheduler.run_slots`), which a creation pin (--implementation-worker) holds.
        bound = pin_of(producer, records)
        lanes = self._lanes(held, records, producer, choices, diversity, version)
        # 084B2d (owner: any worker serves any stage): THE STAGE SUPPLIES ITS OUTPUTS. A Run freezing its own output
        # limits (`stage_roles.declared_outputs`, a team template's) serves every worker under them, whatever the
        # worker's manifest declares (`job_task.serving_outputs`) -- so no worker is refused for its declared outputs,
        # and every lane agrees on the one Job input identity below.
        from tools import job_task
        outputs = stage_roles.declared_outputs(records, version)
        lanes = {kind: [dict(one, deployment=job_task.serving_outputs(one["deployment"], outputs)) for one in found]
                 for kind, found in lanes.items()}
        # Provider diversity is a review's (each review stage's own lane, by its frozen kind).
        reviews = {one["key"] for one in records if stage_roles.is_review(one)}
        peers = scheduler.run_slots(records)

        def chosen(kind):
            # A profile flag names its stage's binding (`chosen_workers` applies it to every stage sharing the slot),
            # so each of those stages freezes the flag's eligible profiles.
            return kind in choices or any(each["key"] in choices
                                          for each in peers.get(cost_tier.slot(stage_roles.stage_of(records, kind)), []))
        # 05Q (review r2): EVERY selected worker is checked against the model
        # catalog as activation checks it -- the vendor of its model and
        # model@level entries (06D: never its level) -- whatever the Job's
        # diversity policy, and before any effect.
        for found in lanes.values():
            for one in found:
                self._vendor(one)
        if isinstance(selection, dict):
            lanes = self._admissible_review(records, lanes, bound, diversity)
        if isinstance(selection, dict):
            from baton_v12.job_manager import creation
            from tools import pool_policy
            # Bootstrap Work is provenance, not a constraint on an ordinary
            # Job's generated Work. Compare shared inputs on the actual Work;
            # retain every worker's runtime identity and configured policy grant.
            work_id = selection.get("nominated_work") or creation.generated_work_id(held["authority_uuid"], selection.get("job_id"))
            for kind, found in lanes.items():
                projected = []
                for one in found:
                    deployment = pool_policy.admission(one["deployment"])
                    manifest = job_task.manifest_on_work(deployment["input_manifest"], work_id)
                    projected.append(dict(one, deployment=dict(deployment, input_manifest=manifest)))
                lanes[kind] = projected
        from baton_v12.job_manager import templates
        answer = {"work_id": self._agreed(lanes, self._work_of, "the Work"),
                  # 084B2d (r1 5): one lane, and so one profile, per stage KEY -- stated, never inferred.
                  "keyed": templates.PER_STAGE,
                  "input_digest": self._agreed(lanes, self._input_of,
                                               "the submitted input"),
                  "policy_digest": self._agreed(lanes, self._policy_of,
                                                "the submitted policy"),
                  "profiles": {kind: self._profile_choices(kind, found, chosen(kind), diversity if kind in reviews else None)
                               for kind, found in lanes.items()},
                  # 02O: each eligible worker's OWN bounds, so creation can
                  # refuse a request that fits only a split maximum.
                  "worker_bounds": {
                      kind: [self._own_bounds(one) for one in found]
                      for kind, found in lanes.items()}}
        verifier_configuration = (held.get("private_verifier") or {}).get("configuration", {})
        configured = verifier_configuration.get("profiles_by_project", {}).get(verification_project, verifier_configuration.get("profiles"))
        if configured is not None:
            answer["verification_profiles"] = configured
        if selection is None:
            return answer
        # W386365: EVERY ORDINARY JOB HAS ITS OWN WORK. The installed
        # manifests name the Work the pool was installed against; a Job
        # created here runs under a Work derived from this Authority and the
        # Job identity, so two independent Jobs never share a claim. Without a
        # selection the answer above is still the installed fact.
        from baton_v12.job_manager import creation

        if type(selection) is not dict:
            job_task.instructions_for(selection)
        selection = dict(selection)
        nominated_work = selection.pop("nominated_work", None)
        # THE COMPOSER OWNS THE SELECTION FIRST, so a selection missing a
        # member is refused in its words before a Job id is read out of it.
        job_task.instructions_for(
            dict(selection, work_id=answer["work_id"])
            if type(selection) is dict else selection)
        work_id = nominated_work or creation.generated_work_id(
            self.configuration().get("authority_uuid"), selection["job_id"])
        producing = next(one["key"] for one in records if stage_roles.is_producer(one) or one["kind"] is None)
        return dict(answer, work_id=work_id,
                    **self._for_task(lanes, selection, work_id, lanes[producing], outputs))

    def _lanes(self, held, records, producer, choices, diversity, version):
        """084B2b (review r3 K/5, owner round 4): THE ONE SELECTION CALCULATION -- each stage kind's workers of HELD by
        the one eligibility over the Run's stage RECORDS (`scheduler.eligible_among`), the binding design and
        implementation share (`scheduler.run_slots`), the creation pin PRODUCER (`pin_of`) and the requested profile
        CHOICES (`chosen_workers`) -- `{stage key: [worker]}`, ONE LANE PER STAGE of RECORDS in stage order (084B2c
        review r3 1: never per role label), or the refusal naming what fails. The derivation and the up-front check
        (`_selected_slots`) both run it."""
        from baton_v12.job_manager import cost_tier, scheduler, stage_roles
        kinds = tuple(one["key"] for one in records)
        slots = scheduler.run_slots(records)
        bound = pin_of(producer, records)
        lanes = {}
        serving = scheduler.stage_workers(held["workers"])
        if not serving:
            self._no_stage_worker(kinds[0], version)
        for kind in kinds:
            record = stage_roles.stage_of(records, kind)
            shared = [each["key"] for each in slots.get(cost_tier.slot(record), [record])]
            # Required diversity is judged by `_admissible_review` once profiles are chosen (it names that refusal's fixes).
            found, reasons = scheduler.eligible_among(held["workers"], records, record, bound=bound)
            if not found and producer is not None and cost_tier.slot(record) in bound:
                raise BindingRefusal(f"no configured implementation worker named {producer!r} can take the {kind} "
                                     f"stage: {reasons.get(producer, 'it is not a configured worker that takes template stages')}")
            if not found and stage_roles.is_review(record):
                # The review's own refusals, each with its fix (`_admissible_review`): independence, diversity.
                self._admissible_review(records, {one: serving for one in kinds}, bound, diversity)
            if not found:
                # None may take it (084X review r1): each worker's reason, and the fix that runs -- an independent
                # worker (`add_reviewer_words`, as `_admissible_review`'s), which a Run held by independence, a named
                # provider or a tier needs (084L3: no dead end).
                from tools import command_errors
                raise BindingRefusal(
                    f"no configured worker can take the {kind} stage of this Run (its binding: {', '.join(shared)}): "
                    + "; ".join(f"{name} -- {why}" for name, why in sorted(reasons.items()))
                    + ". Fix: add an independent worker with `" + command_errors.command_text(self.add_reviewer_words())
                    + "`; nothing was created or scheduled")
            for each in shared:
                if each in choices:
                    found = chosen_workers(found, choices[each], shared, each)
            lanes[kind] = found
        # 084B2c (084B2b r4 EDGE): a profile flag for a stage this template does not have still names installed
        # profiles -- a missing one is refused naming it, the stage and the fix, never silently ignored.
        keys = {one["key"] for one in records}
        for kind in sorted(set(choices) - keys):
            installed = {one["deployment"]["profile_name"] for one in serving}
            missing = [name for name in choices[kind] if name not in installed] if type(choices[kind]) is list else []
            if missing:
                raise BindingRefusal(
                    "requested profile is not installed: --" + kind + "-profile " + ", ".join(missing) + " is on no "
                    "configured worker (installed: " + (", ".join(sorted(installed)) or "none") + "), and this "
                    "template has no " + kind + " stage. Fix: drop --" + kind + "-profile; nothing was created or "
                    "scheduled")
        return lanes

    def _selected_slots(self, held, records, request):
        """Review r1-r3 5: a creation REQUEST's own selection as `binding_sets` reads it -- `(candidates, fixed)` --
        computed by the derivation's own calculation (`_lanes`) over the template's stage RECORDS, so a selection the
        derivation would refuse is refused before any effect, and a pool runs a template up front only with the
        workers this Run may actually bind. `(None, None)` for a request naming no pin and no profile."""
        from baton_v12.job_manager import cost_tier
        producer, choices, diversity = request_choices(request)
        if producer is None and not choices:
            return None, None
        records = cost_tier._template_stages(records)
        lanes = self._lanes(held, records, producer, choices, diversity, request.get("template"))
        return selection_slots(lanes, records)[0], pin_of(producer, records) or None

    @staticmethod
    def _no_stage_worker(kind, version):
        """No role is required of a pool (owner 2026-12-15, 04S), so a Run owing a stage no worker serves is refused
        before any effect, rather than admitted as a Run that waits. Owner ruling (015 cutover): this is the
        SCHEDULING check -- `job schedule` and `job create --schedule` bind here; a parked `job create` records no Run
        and needs no worker or role."""
        from tools import command_errors, pool
        raise BindingRefusal(
            f"this instance configures no worker that takes template stages, and a Job "
            f"with a {kind} stage that no worker can serve would "
            f"never run. Add one with `" + command_errors.command_text(pool.add_worker_words(
                kind, template=version or "<template>"))
            + "` before scheduling a Run that owes that stage; nothing was created or scheduled (a parked "
            "`job create` without --schedule needs no worker)")

    def preflight(self, request, *, tier=None):
        """084B2b: THE UP-FRONT CHECK of a creation REQUEST, before any effect: the pool runs every stage of the
        template it names (`refuse_infeasible`, at TIER, under its required diversity) -- a built-in or a team template
        installed here (084B2c: a Run of either is created and dispatched from its own records) -- with the request's
        own selection. Refused with the fixes as data."""
        from baton_v12.job_manager import templates
        from tools import instance
        version = templates.version_named(templates.requested_version(request))
        selector = instance.layout(str(self._root))["instance"]
        from baton_v12.job_manager import scheduler
        held = self.held()
        records = template_records(version, self._destination())
        if not scheduler.stage_workers(held["workers"]):
            self._no_stage_worker(scheduler.PRODUCER_LANE, templates.short_name(version))
        pool = pool_of(held)
        diverse = request.get("provider_diversity") == "required"
        # Review r1 5: a pin only another tier serves is refused naming that tier first, even where the whole pool
        # does not run the template at this one.
        self._selection_runs(held, pool, records, request, templates.short_name(version), selector, tier=tier,
                             diverse=diverse, pool_runs=infeasible(pool, records, tier=tier, diverse=diverse) is None)
        refuse_infeasible(pool, records, templates.short_name(version), selector, tier=tier, diverse=diverse)
        templates.run_template(version, self.template_file(version))

    def _selection_runs(self, held, pool, records, request, what, selector, *, tier, diverse, pool_runs=True):
        """Review r1/r2 5: a pool that runs WHAT is refused for this REQUEST when its own selection -- its pin and
        eligible profiles (`_selected_slots`, refusing what the derivation refuses) -- leaves no binding set, naming
        that cause and both fixes: change or drop the flags it names (only those it gave: review r2 EDGE), or add a
        worker (as data). Where the pool itself does not run WHAT (POOL_RUNS false) only a pin another tier serves is
        refused here; the pool's own refusal (`refuse_infeasible`) answers the rest."""
        candidates, fixed = self._selected_slots(held, records, request)
        cause = None if candidates is None and fixed is None else infeasible(
            pool, records, tier=tier, diverse=diverse, candidates=candidates, fixed=fixed)
        if cause is None:
            return
        flags = (["--implementation-worker"] if fixed else []) + ["--" + kind + "-profile" for kind in sorted(
            request.get("eligible_profiles") or {})]
        # 084B2c (09G item 2; review r2 5): a pinned selection that runs only at another tier than the Run's start (or
        # --tier) is refused naming each tier that runs it WHOLE -- every tier the map serves (`model_catalog.map_tiers`,
        # a stage's tier being a floor), judged by the one feasibility check -- never admitted to DECISION.
        from baton_v12.job_manager import model_catalog
        tiers = [] if not fixed else [one for one in model_catalog.map_tiers(_tier_map(pool))
                                      if one != _default(pool, tier)["tier"] and infeasible(
                                          pool, records, tier=one, diverse=diverse, candidates=candidates, fixed=fixed) is None]
        if not pool_runs and not tiers:
            return
        refusal = BindingRefusal(
            "this request's own selection (" + ", ".join(flags) + ") cannot run " + what + ": "
            + cause + ". Fix: change or drop " + " or ".join(flags)
            + (", or set a tier that runs this selection (" + ", ".join(str(one) for one in tiers) + ") with --tier on a "
               "parked `job create` (without --schedule) or on `job revise` of the parked Job, then schedule it" if tiers else "")
            + (", or use --provider-diversity preferred" if diverse else "") + ", or add a worker with `pool "
            "add-worker` (the command below), then run the same command again; nothing was created or scheduled")
        raise exits.attach(refusal, infeasible_exits(pool, records, selector, tier=tier))

    def _for_task(self, lanes, selection, work_id, producing, outputs=None):
        """This Job's own task, and the input identity that names it.

        THE INSTALLED TASK IS THE BASE AND EVERY LANE MUST AGREE ABOUT IT,
        for the reason the other four facts must: a Job carries one task, and
        a port that picked one lane's would be choosing which document the
        reviewer reads. `_agreed` is reused rather than restated.

        AND THE ANSWER CARRIES THE BYTES. `creation` stores them so the
        serving composition can deliver exactly these, which is what makes
        the delivery immutable: the path they were read from is never reopened
        and a later configuration change cannot move what a recorded Job runs.
        """
        from tools import job_task

        installed_task = self._agreed(lanes, self._task_of,
                                      "the installed task document")
        # THE PRODUCER'S MANIFEST IS THE BASE (W321608, review 2026-11-19T06-
        # 06-42Z). The lanes already agreed on the Job input identity above
        # (`_input_of`, the projection `contracts.manifest` defines), and the
        # members that projection leaves out -- this worker's image, toolchain,
        # runtime profile, credential profile, role instructions, manifest id
        # and clock -- are PER WORKER by that same ruling, so a review lane on
        # its own identity legitimately disagrees with the producer about
        # them. Requiring the whole document to agree refused every honestly
        # composed pool; each stage is still served from its own worker's
        # held deployment (`_served_deployment`), and the Job records its
        # producer's, which is the one `_correspondent` compares against.
        # Job input identity and task bytes already agree across the lanes.
        # Runtime/profile fields legitimately differ; each executor uses its own.
        installed_manifest = json.loads(self._manifest_of(sorted(producing, key=lambda one: one["worker_id"])[0]))
        # THE WORK IS THIS PORT'S OWN ANSWER and is added here rather than
        # asked of the caller. A creation that had to learn the Work before it
        # could compose a selection would have to call this port twice --
        # once for the deployment's facts and once for the task -- and two
        # readings of one configuration are two chances to compose a Job from
        # halves of different ones.
        # 07V: AND THIS INSTANCE'S CANDIDATE CAP, read now, where it is larger than the template's own: the Job
        # declares it from here on, and its replacement Runs inherit it with this manifest.
        from baton_v12.job_manager import role_contract
        from tools import pool_apply
        setting = pool_apply.candidate_cap_of(self._root)
        cap = role_contract.job_candidate_cap(setting, selection.get("template_version"))
        # 084B2c: a Run freezing its own outputs (084B2d: OUTPUTS, served to every worker) keeps its own candidate
        # cap, never the legacy one, unless the setting is larger.
        if outputs is not None and cap is not None and cap <= role_contract.candidate_cap(outputs):
            cap = None
        held = job_task.per_job_delivery(
            installed_task, installed_manifest,
            dict(selection, work_id=work_id), cap)
        # THE SAME TWO STEPS IN THE SAME ORDER AS THE SERVING SIDE
        # (`single_worker.given_for_job`, `stage_execution._served_deployment`):
        # this Job's task, then this
        # Job's Work. What the Job records and what its workers are served
        # under are one derivation.
        manifest = job_task.manifest_on_work(held["input_manifest"], work_id)
        return {"task_document": held["task_document"],
                "input_manifest": manifest,
                "input_digest": job_input_identity(
                    manifest, what="a created Job's own input")}

    # -- the four derivations, each from the owned worker document ----------

    @staticmethod
    def _work_of(worker):
        return worker["deployment"]["input_manifest"]["work_ref"]["work_id"]

    @staticmethod
    def _input_of(worker):
        # THE JOB-SCOPED PROJECTION, which is the same function
        # `_disagreements` compares with. W202663 added it precisely so a
        # review worker on its own image and an implementation worker on
        # another can share ONE Job input identity; a whole-manifest digest
        # here would make every heterogeneous pool underivable.
        return job_input_identity(
            worker["deployment"]["input_manifest"],
            what="a configured worker's input")

    @staticmethod
    def _policy_of(worker):
        return worker["deployment"]["policy_digest"]

    @staticmethod
    def _task_of(worker):
        # THE HELD BYTES, which `single_worker._held` already proved against
        # this manifest's own human contract. Reading the configured PATH here
        # would be a second read of a document the owner deliberately reads
        # once, and would reopen a name that may have moved since.
        return worker["deployment"]["task_bytes"]

    @staticmethod
    def _manifest_of(worker):
        # AS CANONICAL TEXT, because `_agreed` compares with `!=` over a dict
        # key and a manifest is a document. The caller decodes the one it
        # agreed on.
        return json.dumps(worker["deployment"]["input_manifest"],
                          sort_keys=True, ensure_ascii=False)

    def _agreed(self, lanes, reading, what):
        """One value every lane's workers agree on, or a named refusal."""
        seen = {}
        for kind, found in lanes.items():
            for worker in found:
                seen.setdefault(reading(worker), []).append(
                    f"{kind}/{worker['worker_id']}")
        if len(seen) != 1:
            raise BindingRefusal(
                f"this instance's configured workers disagree about {what}: "
                + "; ".join(f"{value!r} from {', '.join(sorted(who))}"
                            for value, who in sorted(
                                seen.items(), key=lambda one: str(one[0])))
                + f". A Job carries one {what} and this port will not choose "
                f"one of them for it")
        return next(iter(seen))

    @staticmethod
    def add_reviewer_words():
        """05B: the one fix command both refusals below quote (tests parse it)."""
        from tools import pool
        return pool.add_worker_words("review")

    def _vendor(self, worker):
        """`_provider_of`, its refusal naming the worker (05Q)."""
        try:
            return self._provider_of(worker)
        except BindingRefusal as refusal:
            raise BindingRefusal(f"{worker['role'] or 'stage'} worker {worker['worker_id']!r}: {refusal}; nothing was created") from None

    def _provider_of(self, worker):
        """05C (SCH-3b): the worker's VENDOR, the level required diversity
        compares. Vendor is not overridable (05C review round 2): it is the
        release catalog's for the worker, exactly what activation froze in
        the pool generation, so creation and the scheduler never disagree.
        An instance overlay entry relabelling the vendor is refused here too."""
        from baton_v12.job_manager import model_catalog
        destination = self._root if self._root.is_dir() else self._root.parent
        selection = (worker["deployment"].get("provider_contract") or {}).get("selection") or {}
        try:
            catalog = model_catalog.for_instance(str(destination))
            model_catalog.resolve(selection.get("provider"), selection.get("requested_model"), catalog)
            # 05Q: the entry tiering the worker's model@level pair is
            # vendor-checked too, as activation checks it.
            model_catalog.resolve_pair(selection.get("provider"), selection.get("requested_model"),
                                       selection.get("reasoning_level"), catalog)
        except model_catalog.CatalogRefusal as refusal:
            raise BindingRefusal(str(refusal)) from None
        return model_catalog.release_vendor(selection.get("provider"), selection.get("requested_model"), catalog)

    def _admissible_review(self, records, lanes, bound, diversity):
        """05B (owner 2026-12-16): refuse, before any effect, a selection whose
        review the scheduler could never admit -- and (084L3, review r3 item
        2) answer the LANES that dispatch can actually pair.

        Judged by THE ONE FEASIBILITY FUNCTION (`cost_tier.binding_sets`) over
        the Run's stage RECORDS and creation pin BOUND (`{slot: worker_id}`,
        as `derived` computed them: review r3 item K), each stage held to its
        selected workers (LANES, the profile choices applied), shaped as the
        scheduler shapes them (`scheduler.worker_shape`, its vendor the
        catalog's). A Run is refused only when NO producer/review pairing is
        independent (worker, participant, principal), or under required
        diversity none also runs another vendor. Otherwise each lane is
        narrowed to the workers some feasible set holds for its slot, so the
        frozen eligible profiles never let reservation pick the sole eligible
        reviewer as producer, with or without a tier map."""
        from baton_v12.job_manager import cost_tier, scheduler, stage_roles
        from tools import command_errors
        # 084B2c (review r2 1): which lanes review and which produce is their frozen records' kind, never a lane's
        # spelling; and each worker is shaped as dispatch shapes it (`scheduler.worker_shape`: the provider its
        # selection runs, which a stage's provider binding names) -- its catalog vendor only words the refusal.
        kinds = {kind: stage_roles.stage_of(records, kind) for kind in lanes}
        reviewers = [one for kind, found in lanes.items() if stage_roles.is_review(kinds[kind]) for one in found]
        if not reviewers:
            return lanes
        producer = next(iter(bound.values()), None)
        candidates, slots = selection_slots(lanes, records)
        shaped = {one["worker_id"]: scheduler.worker_shape(one) for found in lanes.values() for one in found}
        vendors = {one["worker_id"]: self._provider_of(one) for found in lanes.values() for one in found}

        def feasible(diverse):
            return cost_tier.binding_sets(records, list(shaped.values()), None, {"tier": None, "reason": "creation"},
                                          candidates=candidates, fixed=bound or None, diverse=diverse)
        profiles = ", ".join(sorted({one["deployment"]["profile_name"] for one in reviewers}))
        producing = [one for kind, found in lanes.items() if stage_roles.is_producer(kinds[kind]) for one in found]
        producers = [one for one in producing if producer is None or one["worker_id"] == producer]
        sets = feasible(diversity == "required")
        if sets:
            held = {key: {one[key]["worker_id"] for one in sets} for key in candidates}
            return {kind: [one for one in found if one["worker_id"] in held[slots[kind]]] for kind, found in lanes.items()}
        if not feasible(False):
            one = producers[0] if producers else reviewers[0]
            raise BindingRefusal(
                f"no eligible review worker (profiles {profiles}) is independent of {one['role'] or 'stage'} worker "
                f"{one['worker_id']!r} or of any other eligible producer, so this Job's review could never be admitted. "
                f"Fix: change or drop --review-profile, or add an independent reviewer with `"
                + command_errors.command_text(self.add_reviewer_words()) + "`; nothing was created")
        one = next((one for one in producers
                    if not any(scheduler.independent(shaped[r["worker_id"]], shaped[one["worker_id"]], "required") for r in reviewers)),
                   producers[0])
        provider = vendors[one["worker_id"]]
        runs = ", ".join(sorted({str(vendors[r["worker_id"]]) for r in reviewers
                                 if scheduler.independent(shaped[r["worker_id"]], shaped[one["worker_id"]])}))
        pinned = ("" if producer is not None or len(producing) < 2 else
                  ", pin an implementation worker whose vendor differs with --implementation-worker")
        raise BindingRefusal(
            f"--provider-diversity required cannot be met: {one['role'] or 'stage'} worker {one['worker_id']!r} runs "
            f"{'vendor ' + provider if provider is not None else 'an unrecorded vendor'} and every eligible review "
            f"profile ({profiles}) runs vendor {runs}, so this Job's review could never be admitted. Fix: change or "
            f"drop --review-profile to include a reviewer of another vendor, add a reviewer of another "
            f"vendor with `" + command_errors.command_text(self.add_reviewer_words())
            + "`" + pinned + ", or use --provider-diversity preferred; nothing was created")

    def _profile_choices(self, kind, found, chosen, diversity):
        profiles = sorted({(one["deployment"]["profile_name"], one["deployment"]["profile_digest"]) for one in found})
        if len({name for name, value in profiles}) != len(profiles):
            # A name with conflicting bytes is ambiguous, not another choice.
            self._profile(kind, found)
        if not chosen and len(profiles) == 1:
            answer = self._profile(kind, found)
        else:
            entries = [dict(profile_name=name, profile_digest=value) for name, value in profiles]
            answer = dict(entries[0], eligible_profiles=entries)
        if diversity is not None:
            answer["provider_diversity"] = diversity
        from baton_v12.job_manager import worker_resources
        # 02O: THE LANE'S CEILING IS THE MOST ANY ELIGIBLE WORKER ADMITS, not
        # the least. It bounds what a Job may REQUEST; it is never applied to
        # a worker. Each worker still runs under its OWN `resource_bounds`
        # (`single_worker` resolves the Job's request against them at admit
        # and launch), and `stage_execution.servable_workers` selects only
        # workers whose own bounds hold the Job's request.
        bounds = [worker_resources.of_worker(one) for one in found]
        answer["resource_bounds"] = {key: max(bound[key] for bound in bounds) for key in worker_resources.MEMBERS}
        return answer

    @staticmethod
    def _own_bounds(worker):
        from baton_v12.job_manager import worker_resources
        return worker_resources.of_worker(worker)

    def _profile(self, kind, found):
        named = {(one["deployment"]["profile_name"],
                  one["deployment"]["profile_digest"]): one["worker_id"]
                 for one in found}
        if len(named) != 1:
            raise BindingRefusal(
                f"this instance's {kind!r} workers carry "
                f"{len(named)} different runtime profiles "
                + "; ".join(f"{profile!r} on {worker!r}"
                            for profile, worker in sorted(
                                named.items(),
                                key=lambda one: str(one[0])))
                + f". A stage requests one profile and this port will not "
                f"choose which")
        (profile_name, profile_digest), _worker = next(iter(named.items()))
        return {"profile_name": profile_name,
                "profile_digest": profile_digest}


class NewJobBinding(DeploymentBinding):
    """`DeploymentBinding`, plus binding a Job with no predecessor.

    THE INHERITED HALF IS REUSED RATHER THAN RESTATED: `binding_of`,
    `serving`, `_publishing`, `_publish_install`, `_configuration` and
    `_install` are that class's and are unchanged, so a creation and a fresh
    attempt publish through one writer lock, one atomic install write and one
    `bootstrap.prepare`.

    WHAT IS NEW IS THAT THERE IS NOTHING TO BE `like`. `DeploymentBinding.bind`
    derives the source worker, the declared base and the canonical target from
    the Job being replaced, and an ordinary creation has no such Job -- so
    those three are derived from THIS INSTANCE instead: the installed
    implementation worker is the producer, and the base and target are the
    deployment's own, read from whichever place this instance's install
    document keeps them.

    IT STILL DERIVES AND NEVER INVENTS. A deployment that names no declared
    base or no canonical target is refused naming what is missing, because a
    Job bound to a base nobody declared is one `bootstrap.prepare` would
    refuse later with a sentence about a document rather than about the
    instance.
    """

    def create_binding(self, job_id, *, work_id, template_version, implementation_worker=None, work_selection=None, project_source=None, project_pool=False):
        with self._publishing():
            return self._create(job_id, work_id=work_id,
                                template_version=template_version, implementation_worker=implementation_worker, work_selection=work_selection, project_source=project_source, project_pool=project_pool)

    def _create(self, job_id, *, work_id, template_version, implementation_worker=None, work_selection=None, project_source=None, project_pool=False):
        import sys

        from tools import bootstrap

        # RE-READ INSIDE THE LOCK, because the caller that just released it
        # may have published exactly this.
        existing = self.binding_of(job_id)
        if existing is not None:
            if existing.get("project_pool", False) != project_pool:
                raise BindingRefusal("Job execution selection differs from retained binding")
            if existing.get("project_source") != project_source:
                raise BindingRefusal("Job project source differs from retained binding")
            if implementation_worker is not None and existing["source_worker_id"] != implementation_worker:
                raise BindingRefusal(f"Job {job_id!r} is already bound to another implementation worker")
            return existing
        document = self._install()
        # Pool admission publishes capacity independently of install inputs.
        # Preserve its current workers and generation when adding a Job.
        configured = self._configuration()
        document = dict(document, pool_generation=configured["pool_generation"], workers=[
            dict(worker_id=one["worker_id"], role=one["role"], participant=one["deployment"]["participant"], deployment=one["deployment"])
            for one in configured["workers"]])
        jobs = [dict(one) for one in self._install_jobs(document)]
        named = {one.get("job_id") for one in jobs}
        bound = {one.get("job_id") for one in
                 (self._configuration().get("job_bindings") or [])}
        missing = sorted(one for one in bound - named if one is not None)
        if missing:
            raise BindingRefusal(
                f"this instance binds "
                f"{', '.join(repr(one) for one in missing)} and its install "
                f"document does not name "
                f"{'them' if len(missing) > 1 else 'it'}; preparing from that "
                f"document would drop a configured Job, so nothing was "
                f"changed. Reconcile install-inputs.json with "
                f"deployment.json before a Job is created here")
        if any(one.get("job_id") == job_id for one in jobs):
            # ALREADY IN THE INPUT DOCUMENT AND NOT IN THE CONFIGURATION: an
            # interrupted publication, finished by preparing the document it
            # already describes rather than by appending a second entry.
            fresh = [one for one in jobs if one.get("job_id") == job_id][0]
            if fresh.get("project_pool", False) != project_pool:
                raise BindingRefusal("installed Job execution selection differs from retained admission")
            if implementation_worker is not None and fresh.get("source_worker_id") != implementation_worker:
                raise BindingRefusal(f"installed Job {job_id!r} names another implementation worker")
            if fresh.get("project_source") != project_source:
                raise BindingRefusal("installed Job project source differs from retained admission")
            if fresh.get("work_selection") != work_selection:
                raise BindingRefusal("installed nomination differs from its durable selection")
            if fresh.get("work_id") != work_id:
                raise BindingRefusal(
                    f"this instance's install document already names Job "
                    f"{job_id!r} on Work {fresh.get('work_id')!r} and this "
                    f"creation runs under {work_id!r}; nothing was changed")
            document = dict(document, jobs=jobs)
        else:
            document = dict(document,
                            jobs=jobs + [self._entry(document, jobs, job_id,
                                                     work_id, implementation_worker)])
        if project_pool:
            document = dict(document, jobs=[dict(one, project_pool=True) if one["job_id"] == job_id else one for one in document["jobs"]])
        if project_source is not None:
            document = dict(document, jobs=[dict(one, project_source=project_source,
                line_declared_base=project_source["revision"]) if one["job_id"] == job_id else one for one in document["jobs"]])
        if work_selection is not None:
            document = dict(document, jobs=[dict(one, work_selection=work_selection) if one["job_id"] == job_id else one for one in document["jobs"]])
        # THE INPUT FILE FIRST, which is the inherited recovery story: an
        # input naming a Job the configuration does not yet bind is the
        # harmless direction, and `prepare` is what makes it real.
        # 02X: BUT NEVER AN INPUT `prepare` WOULD REFUSE. A refused entry
        # published here would wedge every later `pool check` and repeat
        # `bootstrap`, so the document's own rules are proved first.
        bootstrap.held(bootstrap.without_installer_members(document))
        self._publish_install(document)
        bootstrap.prepare(document,
                          stream=self._stream if self._stream is not None
                          else sys.stdout)
        return self.binding_of(job_id)

    def source_binding(self, project_uuid, source):
        """Freeze project input independently of the selected execution worker."""
        document = self._install()
        revision = document.get("line_declared_base")
        if not revision:
            bases = {one["line_declared_base"] for one in self._install_jobs(document)}
            if len(bases) != 1:
                # 04S: the refusal names its fix -- the instance's one starting revision, set once.
                from tools import command_errors
                place = self._root / "install-inputs.json"
                raise BindingRefusal(
                    "select an explicit installed starting revision for the new Job: " + str(place) + " names "
                    + (str(len(bases)) + " different Job bases" if bases else "no line_declared_base")
                    + ". Add \"line_declared_base\" and \"canonical_target_id\", both the project commit new Jobs "
                    "start from (`git -C <project> rev-parse HEAD`), to a copy of it and apply that to the stopped "
                    "instance with `" + command_errors.command_text(["instance", "bootstrap", "--inputs",
                                                                       "<that copy>"]) + "`")
            revision = next(iter(bases))
        return dict(project_uuid=project_uuid, source=source, revision=revision)

    def _entry(self, document, jobs, job_id, work_id, implementation_worker=None):
        """One `bootstrap._JOB` entry, every member DERIVED from the instance.

        `_JOB` is `("job_id", "work_id", "line_declared_base",
        "canonical_target_id", "source_worker_id")` and the first two are the
        operation's. The other three are this deployment's facts and are read
        from it: from an existing Job entry when there is one, and from the
        document's own one-Job members when this is the first.
        """
        held = {"job_id": job_id, "work_id": work_id}
        for member, where in (("line_declared_base", "line_declared_base"),
                              ("canonical_target_id", "canonical_target_id")):
            found = self._carried(document, jobs, member)
            if found in (None, ""):
                raise BindingRefusal(
                    f"this instance's install document names no {where!r}, "
                    f"so a created Job has no declared base or canonical "
                    f"target to be bound to. Nothing was changed")
            held[member] = found
        producer = implementation_worker or self._producer(document, jobs)
        held["source_worker_id"] = producer
        return held

    @staticmethod
    def _carried(document, jobs, member):
        """One deployment fact, from a Job entry or from the document.

        THE EXISTING JOBS COME FIRST, because a document that both names a
        global base and binds Jobs is a one-Job install that has grown, and
        what the bound Jobs agree on is what this instance is really running.
        """
        for one in jobs:
            if one.get(member) not in (None, ""):
                return one.get(member)
        return document.get(member)

    @staticmethod
    def _producer(document, jobs):
        """Configuration anchor; execution selection is separately recorded.

        Historical Jobs still use this identity as their execution restriction.
        For new project-pool Jobs it only locates installed task/test settings.
        """
        from baton_v12.job_manager import scheduler
        from tools import bootstrap

        # 084L3 (owner Round 12): every worker that takes template stages may produce, whatever its role.
        found = scheduler.stage_workers(bootstrap.workers_of(document))
        if not found:
            raise BindingRefusal("no configured worker takes template stages")
        # 02X: a terminal Job may name a REMOVED producer; history is never
        # inherited as a new Job's anchor unless that worker is still configured.
        configured = {one["worker_id"] for one in found}
        for one in jobs:
            if one.get("source_worker_id") in configured:
                return one["source_worker_id"]
        # Source/configuration anchor only. New unpinned project Jobs select
        # execution capacity separately; old bindings retain their semantics.
        return min(one["worker_id"] for one in found)


def agreeing(named, supplied, what, identity):
    """A caller's store operand held to the instance that owns it.

    `fresh_attempt_ports._agreeing` with a creation's sentence. Exported
    because the command composes the same four stores and the check that a
    name is not merely compared with itself is the one W359719 R14 was
    corrected for.
    """
    import os

    if os.path.realpath(str(supplied)) != identity[named]:
        raise ContractRefusal(
            "refused", "precondition",
            f"the {what} this command was given is {str(supplied)!r} and "
            f"instance {identity['root']!r} owns {identity[named]!r}; an "
            f"ordinary Job is created in the instance whose workers will "
            f"serve it, and a store that belongs to another deployment "
            f"answers for another deployment")
    return identity[named]


def check_text(value, what):
    """One non-empty string operand, named."""
    if type(value) is not str or value == "":
        raise ContractRefusal("integrity", "schema",
                              f"{what} is text; this is {name_value(value)}")
    return value


def default_request_path(named, place, environ=None):
    """Where an operand file is retained when no `--request-file` is named.

    Job 049: namespaced per instance (a digest of the instance path), so two
    instances run by one user never share the directory. A file retained under
    the old, shared directory is still found there, so a retry after an upgrade
    names the same request.
    """
    import hashlib
    import os

    environ = os.environ if environ is None else environ
    base = Path(environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")) / "baton-v12/creation-requests"
    legacy = base / (named + ".json")
    instance = place.get("instance") if isinstance(place, dict) else None
    if not isinstance(instance, str) or legacy.exists():
        return legacy
    return base / ("instance-" + hashlib.sha256(instance.encode("utf-8")).hexdigest()[:16]) / (named + ".json")


class ChangedRequest(ContractRefusal):
    """085: `retain_request`'s exact-replay decision said NO -- the kept request file holds other operands, so this
    is a changed request, not a retry. A caller that knows a better exit (`tools.start_work`, D46) catches it."""


def retained_request(path):
    """THE ONE reader of a retained request file: `{"request", "place"}` as `retain_request` published it (fsynced)."""
    import os
    with Path(path).open(encoding="utf-8") as stream:
        held = json.load(stream)
        os.fsync(stream.fileno())
    return held


def retain_request(request, *, path=None, place=None):
    """Persist client operands before dispatch; an existing file is immutable.

    A complete fsynced file is published with link(2), so concurrent clients
    cannot observe a partial document or overwrite another client's UUID.
    """
    import os
    import tempfile
    import uuid
    from baton_v12.job_manager import creation

    request = json.loads(json.dumps(request))
    explicit = request["task"].get("job_id")
    named = explicit
    if path is None:
        named = explicit or str(uuid.uuid4())
        creation.ordinary_uuid(named)
        path = default_request_path(named, place)
    path = Path(path).absolute()

    def sync_directory(directory):
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def existing():
        held = retained_request(path)
        sync_directory(path.parent)
        candidate = json.loads(json.dumps(request))
        candidate["task"].setdefault("job_id", held["request"]["task"]["job_id"])
        creation.intent_of(candidate)
        if held != {"request": candidate, "place": place}:
            raise ChangedRequest("refused", "precondition",
                                 "retained creation operands differ; use the original operands or a new UUID and request file")
        return candidate, path

    if path.exists():
        held, retained = existing()
        if place is not None:
            # 084B2b (review r2 5): RETAINED OPERANDS NO STORE ANSWERS are asked too, before the Job identity is
            # reserved or a refused attempt is requeued.
            preflight(held, place)
        return held, retained
    if place is not None:
        # 084B2b (review r1 5): A FRESH REQUEST'S FIRST EFFECT IS THIS FILE, so the pool is asked first.
        preflight(request, place)
    if "job_id" not in request["task"]:
        request["task"]["job_id"] = named or str(uuid.uuid4())
    creation.intent_of(request)
    missing = []
    directory = path.parent
    while not directory.exists():
        missing.append(directory)
        directory = directory.parent
    for directory in reversed(missing):
        directory.mkdir(exist_ok=True)
        sync_directory(directory.parent)
    descriptor, temporary = tempfile.mkstemp(prefix=".creation-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump({"request": request, "place": place}, stream, sort_keys=True, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            # The winner's UUID replaces only an omitted caller UUID.
            if explicit is None:
                request["task"].pop("job_id", None)
            return existing()
        sync_directory(path.parent)
    finally:
        os.unlink(temporary)
    return request, path


class ProjectAdmission:
    """Host-only catalog selection, shared by direct and serving creation.

    Requests contain identity, never an actor or a grant. The installed owner's
    OS custody gate authenticates the command and is checked again by the serving
    host before new effects. Worker sessions expose neither this port nor writes
    to the host request journal.
    """
    def __init__(self, root, authorization, configuration, request):
        from tools import instance, project_catalog
        from baton_v12.authority import Refusal
        self.authorization = authorization
        self.authority = authorization._authority
        self.instance_id = instance_identity(root)["root"]
        try:
            path = instance.layout(root)["instance"]
            selector = instance.read(path)
            instance.verify(selector)
            self.owner = project_catalog._authenticate(selector, path)
            project = self.authority.catalog_project(request["project_uuid"])
            self.source = project["source"]
            self.project_uuid = request["project_uuid"]
        except Refusal as exc:
            raise ContractRefusal("refused", "precondition", str(exc)) from exc

    def validate(self, project_uuid):
        from baton_v12.authority import Refusal
        try:
            self.authority.select_job_project(self.owner, project_uuid, self.source)
        except Refusal as exc:
            raise ContractRefusal("refused", "precondition", str(exc)) from exc

    def nomination_source(self, commit):
        """Validate caller intent in the registered source before reservation."""
        import os
        import subprocess
        from baton_v12.source_profiles.checkout import check_declared_base, ProfileRefusal
        try:
            check_declared_base(commit)
        except ProfileRefusal as exc:
            raise ContractRefusal("refused", "precondition", "nomination requires an exact Git commit: " + str(exc)) from exc
        # Repository/environment overrides and replacement objects cannot change
        # which registered source and object this read authenticates.
        from baton_v12 import host_git
        environment = host_git.environment(GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
        try:
            root = subprocess.run(["git", "-C", self.source, "rev-parse", "--show-prefix"],
                                  env=environment, capture_output=True, text=True, timeout=30)
            if root.returncode != 0 or root.stdout.strip():
                raise ContractRefusal("refused", "precondition", "registered project source is not a Git repository root")
            result = subprocess.run(["git", "-C", self.source, "cat-file", "--batch-check=%(objectname) %(objecttype)"],
                                    input=commit + "\n", env=environment, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ContractRefusal("refused", "precondition", "cannot verify nomination commit in registered project source") from exc
        if result.returncode != 0 or result.stdout.strip() != commit + " commit":
            raise ContractRefusal("refused", "precondition", "nomination commit is unavailable or is not a commit in registered project source")
        return dict(project_uuid=self.project_uuid, source=self.source, revision=commit)

    def ready_source(self, store, binding, work_id):
        """0AK (owner 2026-12-25): `job schedule J --source-base ready` -- the project's CURRENT declared base, taken
        once Work WORK_ID's prerequisites are met: the readiness read every gate uses (`work_dependencies.evaluate`),
        the declared base `instance repository update` declares (`source_binding`) and the commit check every
        nomination passes (`nomination_source`). Anything short of that is a `creation.SourceBaseHeld` naming its fix."""
        from baton_v12.job_manager import work_dependencies
        from baton_v12.job_manager.creation import SourceBaseHeld
        from tools import command_errors, instance
        selector = str(instance.layout(self.instance_id)["instance"])
        shown = self.authority.work_display_id(work_id) or work_id
        ready = work_dependencies.evaluate(store, self.authority, work_id)
        if not ready["ready"]:
            raise SourceBaseHeld(
                "Job " + shown + " waits on its prerequisites (" + ready["reason"] + "); its first Run takes the "
                "project's declared base when they are met", [exits.exit(
                    "See its prerequisites", command_errors.installed_argv(["job", "prerequisites", shown, "--instance", selector]),
                    "lists each prerequisite and whether it is met")])
        update = ["instance", "repository", "update", "--instance", selector]
        try:
            revision = binding.source_binding(self.project_uuid, self.source)["revision"]
        except BindingRefusal as exc:
            raise SourceBaseHeld(
                "Job " + shown + "'s prerequisites are met but this instance declares no base to take (" + str(exc) + ")",
                [exits.exit("Declare a base", command_errors.installed_argv(update),
                            "fetches the project's HEAD and makes it the declared base the Run takes")]) from exc
        try:
            return self.nomination_source(revision)
        except ContractRefusal as exc:
            # Review r1 (EDGE): never the same commit again -- the recorded source lacks it, so `--commit` with it
            # refuses; declare one the source holds (its HEAD, or a named commit) instead.
            named = update[:3] + ["--commit", "<commit>"] + update[3:]
            raise SourceBaseHeld(
                "Job " + shown + "'s prerequisites are met but the declared base " + revision + " cannot be taken ("
                + str(exc) + "); declare a base the project source holds",
                [exits.exit("Declare its HEAD", command_errors.installed_argv(update),
                            "fetches the project's HEAD and makes it the declared base the Run takes"),
                 exits.exit("Declare a commit", command_errors.installed_argv(named),
                            "fetches that commit and makes it the declared base", ["<commit>"])]) from exc

    def validate_capture(self, capture):
        if capture.get("authority_uuid") != self.authority.authority_uuid:
            raise ContractRefusal("refused", "precondition", "start-work requires a Job captured in this instance's Authority")
        current = self.authority.work_capture(capture["work_id"])
        if current != capture:
            from baton_v12.authority.objective_revision import stale_nomination
            raise ContractRefusal("refused", "precondition", stale_nomination(capture, current))
        self.validate(capture["project_uuid"])

    def activate(self, selection):
        from baton_v12.authority import Refusal
        try:
            receipt = self.authority.activate_work_job(self.owner, selection)
            work = self.authority.project_work(selection["work_id"])
            if work["status"] != "open" or work["phase"] != "queued" or work["handler"] is not None or work["gate"] is not None:
                raise Refusal("nominated Work changed before submission; admission held")
            return receipt
        except Refusal as exc:
            raise ContractRefusal("refused", "precondition", str(exc)) from exc

    def bind(self, operands):
        from baton_v12.authority import Refusal
        from baton_v12.job_manager import creation
        from tools.fresh_attempt_ports import ASSIGNMENT_CONTRACT
        try:
            auth = self.authorization
            if auth._producers and not any(self.authority.handles_route(auth._route, p) for p in auth._producers):
                raise Refusal(f"route {auth._route!r} resolves to none of this deployment's configured implementation workers ({', '.join(auth._producers)})")
            if "capture" in operands:
                return self.authority.reserve_work_job(self.owner, capture=operands["capture"],
                    instance_id=self.instance_id,
                    source=self.source, job_id=operands["job_id"], request_digest=operands["request_digest"],
                    route=auth._route, producers=auth._producers)
            return self.authority.create_project_work(
                self.owner, instance_id=self.instance_id, project_uuid=operands["project_uuid"], source=self.source,
                job_id=operands["job_id"], work_id=operands["work_id"],
                request_digest=operands["request_digest"], route=auth._route,
                contract=ASSIGNMENT_CONTRACT, labels=operands.get("labels") or (),
                operation_id=creation.work_operation_id(operands["job_id"], operands["work_id"]))
        except Refusal as exc:
            raise ContractRefusal("refused", "precondition", str(exc)) from exc
