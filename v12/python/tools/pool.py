"""Admit ONE worker into an installed instance's pool. W202663.

WHAT THIS IS FOR. `tools.bootstrap` composes a deployment once, from one input
document, and every worker it configures is named there. An instance that is
already installed therefore has no way to GROW: re-running the bootstrap
against a new input is how a deployment is repeated, not how a pool is
extended, and a pool that can only be extended by hand-editing the emitted
`deployment.json` is one that will be extended by hand-editing it. This verb is
the small provable alternative -- one worker, admitted into the configuration an
instance already has, held to exactly the rules that worker would have been
held to had it been named at install.

WHAT IT DOES NOT DO, and none of these is an oversight:

  it prepares no Job, binds no Work and submits nothing;
  it creates and touches no Work, grant, route handler, capability or policy.
    The Authority is opened to RESOLVE A PRINCIPAL and for nothing else, and
    only when this root already has one -- see `principal_of`, which is a read;
  it removes and modifies no worker that is already configured. The entry it
    appends is the only difference between the file it read and the file it
    wrote, `pool_generation` aside -- see THE ONE OTHER MEMBER below;
  it activates no pool and opens no Job store for writing. The generation it
    prints is the one the SCHEDULER will mint at the next activation, read from
    the Job store through its non-writing opener rather than decided here.

THE RULES ARE BOOTSTRAP'S, CALLED RATHER THAN COPIED. A second, more permissive
idea of what a valid worker is would be worth less than nothing: it would admit
into a live instance documents the install path refuses, and the operator would
discover that at the next activation. So the worker's own shape is held to
`bootstrap._WORKER`, its identity to `bootstrap._safe_name`, its principal to
`bootstrap.principals_for`, and the whole amended configuration to
`bootstrap.validated` -- which is the accepted `stage_execution` validator, the
same call `bootstrap.prepare` makes. That is where the manifest comparison the
operator most needs lives: a worker whose `image_digest` is not its own input
manifest's `worker_image_digest` is refused by `single_worker._held`, by name,
before anything is written.

NOTHING DURABLE UNTIL EVERY CHECK HAS PASSED, which is `tools.bootstrap`'s own
order and for its own reason: a refusal that has already changed durable state
is not a refusal. The configuration is read, the worker is held, the amended
document is proved, the pool it composes is owned and the generation is read --
and only then is one file replaced, atomically, by bootstrap's own publisher.

THE ONE OTHER MEMBER. `pool_generation` moves to the value this prints, and it
is not a second edit: `stage_execution._pool_generation` refuses a deployment
whose configured generation is not the one activating its pool would answer, so
the generation is a DERIVED FACT ABOUT THE WORKERS rather than an independent
selection. Admitting a worker into a pool that has already been activated and
leaving the old number behind would write a configuration the manager refuses
to serve -- an instance broken by the command that was meant to grow it. On an
instance whose pool has never been activated the minted generation is 1, which
is what such a configuration already names, and the member does not move at all.

WHAT IT CANNOT DO FOR YOU, said here rather than discovered at the first claim.
A worker's participant is authorized for its stage's route by a route handler
on the Authority, and `bootstrap._compose` adds one for every worker it
configures. Adding one is a durable Authority act that bumps the policy
generation, so this verb does not: a worker admitted under a participant the
Authority does not already handle for its role's route is configured and will
have its claims refused. Admit under a participant this deployment already
serves, or add the handler yourself before the next activation. For the same
reason this derives no repository clone and no workspace storage under the
destination the way an installation does -- `nominated_source` and
`workspace_storage` are named by the document you supply, and are proved to be
real and outside the checkout by the accepted validator.
"""
from tools import command_errors
import argparse
import shlex
import json
import os
from pathlib import Path
import sys

from tools import bootstrap
from tools import next_run_bindings
from tools import single_worker
from tools import stage_execution

VERB = "add-worker"

# ONE REFUSAL TYPE, AND IT IS THE OWNER'S. Most of what this verb refuses is
# refused inside `tools.bootstrap` -- the manifest comparison, the profile
# shape, the principal resolution -- because those rules are called rather than
# copied. A second exception class here would make every caller of this module
# catch two exceptions for one answer, and would invite the next reader to
# suppose the two mean different things.
PoolRefusal = bootstrap.BootstrapRefusal

# WHERE THIS INSTANCE'S JOB STORE IS, derived from the Authority store the
# configuration already names rather than from a second operand nothing would
# keep equal to it. Both layouts this build writes -- `bootstrap.layout` for a
# state root and `instance.layout` for an installed destination -- put the four
# stores in ONE directory, so the Job store is the Authority store's sibling.
# The basename is taken from the layout rather than spelled again here.
JOB_STORE_NAME = os.path.basename(bootstrap.layout(os.sep)["job_store"])

# What a reader of a Job store calls itself. It is a READ-ONLY handle: it
# initializes nothing, migrates nothing and requests no journal mode, so this
# name reaches no row -- `JobStore.open_readonly` still requires one, for the
# reason every store does.
INCARNATION = "pool-add-worker"


# -- the two documents --------------------------------------------------------


def _read(place, limit, what):
    """One bounded JSON document, or one refusal naming the path."""
    try:
        raw = Path(place).read_bytes()
    except FileNotFoundError:
        raise PoolRefusal("there is nothing at " + str(place)
                          + ", and this verb reads " + what + " there. "
                          "Nothing was changed.")
    except OSError as failure:
        raise PoolRefusal(str(place) + " could not be read as " + what
                          + " (" + type(failure).__name__ + ": "
                          + str(failure) + "). Nothing was changed.")
    if len(raw) > limit:
        raise PoolRefusal(str(place) + " is wider than " + str(limit)
                          + " bytes, which is not " + what
                          + ". Nothing was changed.")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as failure:
        raise PoolRefusal(str(place) + " is not one UTF-8 JSON document ("
                          + type(failure).__name__ + ": " + str(failure)
                          + "). Nothing was changed.")
    if type(document) is not dict:
        raise PoolRefusal(str(place) + " holds " + type(document).__name__
                          + " and " + what + " is one JSON object. Nothing "
                          "was changed.")
    return document


def read_configuration(place):
    """The `deployment.json` this instance is already serving under."""
    return _read(place, stage_execution.MAX_CONFIG_BYTES,
                 "an instance's deployment configuration")


def read_worker(place):
    """The one worker document to admit, in the shape an input names one."""
    return _read(place, single_worker.MAX_CONFIG_BYTES,
                 "a worker document")


# -- what a worker document has to be -----------------------------------------


def held_worker(worker):
    """The worker's own wrapper, held to `tools.bootstrap`'s member set.

    ITS TUPLE, NOT A COPY OF IT. `bootstrap._WORKER` is what an input document
    names a worker with; a verb that admitted a differently-shaped one would be
    admitting something the install path could not have configured. The nested
    `deployment` is NOT examined here -- it is the single-worker launch
    document, and its own validator owns it, reached through `admit` below.
    """
    if type(worker) is not dict:
        raise PoolRefusal("a worker is one document, not "
                          + type(worker).__name__)
    found = sorted(name for name in worker if name not in bootstrap._WORKER)
    if found:
        raise PoolRefusal(
            "this worker cannot be admitted: nothing reads "
            + ", ".join(found) + ". A worker names exactly "
            + ", ".join(bootstrap._WORKER) + ", and a selection this verb "
            "cannot carry is refused rather than accepted and dropped.")
    absent = sorted(name for name in bootstrap._WORKER
                    if worker.get(name) in (None, "", {}))
    if absent:
        raise PoolRefusal(
            "this worker cannot be admitted: the following are not named and "
            "cannot be derived -- " + ", ".join(absent) + ".")
    # THE IDENTITY IS A NAME, held to bootstrap's own rule for one. An id an
    # installation could not have made a directory from is not one this verb
    # admits into the same pool.
    bootstrap._safe_name(worker["worker_id"])
    # W385695 (review 2026-11-23T18-55-03Z R1): `WORKER_ROLES`, which is the
    # three a Job is made of plus the optional deterministic publication
    # worker. This verb is how an installed pool grows, and a role the
    # accepted validator configures is a role this must be able to admit.
    if worker["role"] not in bootstrap.WORKER_ROLES:
        raise PoolRefusal(
            "this deployment serves " + ", ".join(bootstrap.WORKER_ROLES)
            + " and this worker names the role " + repr(worker["role"]) + ".")
    return worker


def admitted(held, worker, principal):
    """The configured entry, with the five members a deployment fills in.

    EXACTLY THE FIVE `bootstrap.configuration` FILLS IN -- participant,
    principal, authority_store, authority_uuid and launch_role -- so a document
    written for an install and a document admitted here are the same document.

    THE INSTANCE'S OWN CONFIGURATION IS WHERE THE STORE AND THE IDENTITY COME
    FROM, rather than a layout re-derived from a root this verb was not given.
    `bootstrap.configuration` derives them from `state_root` because it is
    COMPOSING the instance; this one is amending an instance that has already
    said where its Authority is, and re-deriving would be a second answer to a
    question the file in hand already answers.
    """
    return {"worker_id": worker["worker_id"], "role": worker["role"],
            "deployment": dict(worker["deployment"],
                               participant=worker["participant"],
                               principal=principal,
                               authority_store=held["authority_store"],
                               authority_uuid=held["authority_uuid"],
                               launch_role=worker["role"])}


def installed_worker(entry):
    """`admitted`'s inverse: a configured entry as the install document names a worker (07Y; pool_policy), so a
    repeat carries a worker `compose-worker --admit` put only into the deployment."""
    from copy import deepcopy
    return {"worker_id": entry["worker_id"], "role": entry["role"], "participant": entry["deployment"]["participant"],
            "deployment": deepcopy(entry["deployment"])}


# -- the generation the scheduler will mint -----------------------------------


def job_store_of(held):
    """This instance's Job store, beside the Authority store it names."""
    return os.path.join(os.path.dirname(held["authority_store"]),
                        JOB_STORE_NAME)


def minted_generation(held, proved, *, store=None):
    """Which generation `activate_pool` WOULD answer, read and not decided.

    THE SCHEDULER'S RULE, ASKED RATHER THAN RESTATED, and it is the one
    `stage_execution._pool_generation` already applies at activation: an absent
    pool means the next activation mints generation 1, the ACTIVE generation's
    digest matching this document means the next activation is a revalidation
    of it, and anything else is the next generation. Admitting a worker changes
    the pool document, so an instance with an active pool moves on by one --
    but that is the rule's answer here rather than an assumption about it, and
    a caller re-running this verb after a failed write gets the truth.

    THE POOL IS `stage_execution`'S OWN. `_pool` is the immutable document this
    configuration IS, and `own_pool` is the scheduler's own reading of one --
    including the rules `held_configuration` does not make, such as one
    participant per pool. Composing a second idea of either here is how the
    printed number and the activated one would come to disagree.

    NOTHING IS OPENED FOR WRITING. A Job store that does not exist is an
    instance whose scheduler has never run, and this answers 1 for it rather
    than creating the store to find out.
    """
    from baton_v12.job_manager import scheduler

    pool = scheduler.own_pool(stage_execution._pool(proved, None))
    if store is not None:
        return _would(pool, scheduler.active_generation(store))
    place = job_store_of(held)
    if not os.path.isfile(place):
        return _would(pool, None)
    from baton_v12.job_manager import JobStore

    opened = JobStore.open_readonly(
        place, authority_uuid=held["authority_uuid"],
        # THE INSTANT SOURCE THIS BUILD ALREADY COMPOSES. A second spelling of
        # "now" beside the one `stage_execution` hands every store it opens is
        # a second thing to keep in step with the journal's format.
        incarnation=INCARNATION, clock=stage_execution._now)
    try:
        return _would(pool, scheduler.active_generation(opened))
    finally:
        opened.close()


def stale_generation(place):
    """05C review R1: why start would refuse this configuration's pool
    generation, or None. A read: what `stage_execution._pool_generation`
    compares, asked of this build (its model catalog and the instance's
    overlay included)."""
    held = read_configuration(place)
    if not held.get("workers"):
        return None
    minted = minted_generation(held, stage_execution.held_configuration(held))
    if minted == held.get("pool_generation"):
        return None
    return ("the configuration names pool generation " + str(held.get("pool_generation")) + " and this build's "
            "pool for it is generation " + str(minted) + " (the runtime or the model catalog changed), so start "
            "would refuse")


def configured_scale(destination, *, store=None):
    """05Q (review r4, decision (a)): the tier scale of the instance's
    CONFIGURED pool -- the one the next start activates -- or None when the
    instance configures no worker. `generation` is what activating it would
    answer, `configured` the generation the configuration names, `refreshed`
    whether they agree (`stale_generation`'s question: it has been
    re-derived for this build and model catalog), `catalog` what that pool
    freezes. Owner ruling R2 (review r5): this generation, not the tier
    list, is the identity of the tier scale -- moving one model between two
    placed tiers changes the pool document and so the generation.

    VALIDATED BEFORE ANY ACTIVATION, and nothing is written: the pool
    document is built and owned exactly as start builds it
    (`held_configuration`, `_pool`, `own_pool`, so a worker's level and
    vendor and the frozen catalog are checked), and the generation is the
    scheduler's own answer (`minted_generation`). An owner `--tier` named
    while the stack is stopped is accepted against this scale
    (`cost_tier.owner_scale`); a configuration that does not validate
    refuses there, naming its own fault."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import scheduler
    from baton_v12.job_manager.model_catalog import CatalogRefusal
    from tools import instance

    place = instance.layout(destination)["deployment"]
    if not os.path.isfile(place):
        return None
    try:
        held = read_configuration(place)
        if not held.get("workers"):
            return None
        proved = stage_execution.held_configuration(held)
        pool = scheduler.own_pool(stage_execution._pool(proved, None))
        minted = minted_generation(held, proved, store=store)
    except ContractRefusal as refusal:
        raise ContractRefusal("refused", "precondition", "the configured pool (" + place + ") does not validate, so no "
                              "tier scale can be read from it: " + refusal.message) from refusal
    except (CatalogRefusal, PoolRefusal) as refusal:
        raise ContractRefusal("refused", "precondition", "the configured pool (" + place + ") does not validate, so no "
                              "tier scale can be read from it: " + str(refusal)) from refusal
    if type(pool.get("catalog")) is not dict:
        return None
    return {"generation": minted, "configured": held.get("pool_generation"),
            "refreshed": minted == held.get("pool_generation"), "catalog": pool["catalog"]}


def rederive(destination, *, stream):
    """05C review R1: re-derive the configured pool generation with THIS
    build, as `worker_image_upgrade` does for an image upgrade (04X).

    A worker's identity and cost tier are frozen in its pool generation from
    the model catalog, so a new runtime or an edited catalog overlay changes
    the pool document; the configuration (deployment.json and the
    install-inputs.json it was installed from) is rewritten to name the
    generation the next activation will mint, and nothing else. Idempotent;
    nothing to do without configured workers or a Job store. The caller holds
    the configuration publication guard.
    """
    from tools import instance

    places = instance.layout(destination)
    place = places["deployment"]
    if not os.path.isfile(place) or not os.path.isfile(places["job_store"]):
        return None
    held = read_configuration(place)
    if not held.get("workers"):
        return None
    minted = minted_generation(held, stage_execution.held_configuration(held))
    if minted == held.get("pool_generation"):
        return None
    before = held.get("pool_generation")
    bootstrap._publish(Path(place), dict(held, pool_generation=minted))
    inputs = places["install_inputs"]
    if os.path.isfile(inputs):
        document = read_configuration(inputs)
        if "pool_generation" in document and document["pool_generation"] != minted:
            instance.publish(inputs, dict(document, pool_generation=minted))
    print("pool      generation %s -> %d: re-derived for this runtime and model catalog; the next start "
          "activates it" % (before, minted), file=stream)
    return minted


def refresh(selector, *, stream):
    """`pool refresh --instance I`: `rederive` under the publication guard."""
    from tools import instance
    from tools.fresh_attempt_ports import BindingRefusal, DeploymentBinding

    document = instance.read(instance.selector_path(selector))
    destination = document["destination"]
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager.model_catalog import CatalogRefusal
    try:
        with DeploymentBinding(Path(destination))._publishing():
            minted = rederive(destination, stream=stream)
    except (BindingRefusal, CatalogRefusal) as refusal:
        raise PoolRefusal(str(refusal) + "; nothing was changed") from refusal
    except ContractRefusal as refusal:
        raise PoolRefusal(refusal.message + "; nothing was changed") from refusal
    if minted is None:
        print("unchanged the configured pool generation is the one this runtime and model catalog activate",
              file=stream)
    return 0


def _would(pool, active):
    """The scheduler's own three-way answer, over one owned pool document."""
    from baton_v12.contracts import digest

    if active is None:
        return 1
    if active["digest"] == digest(pool):
        return active["generation"]
    return active["generation"] + 1


# -- the admission ------------------------------------------------------------


def admit(place, worker, *, stream=sys.stdout, opener=None, store=None):
    from tools.fresh_attempt_ports import BindingRefusal, DeploymentBinding
    try:
        with DeploymentBinding(Path(place).parent)._publishing():
            return _admit(place, worker, stream=stream, opener=opener, store=store)
    except BindingRefusal as refusal:
        raise PoolRefusal(str(refusal)) from refusal


def _admit(place, worker, *, stream, opener, store):
    """Prove everything, then replace one file. In that order.

    The return is what was proved and what was written, so a caller that is not
    a command line does not have to read the file back to learn either.
    """
    held = read_configuration(place)
    worker = held_worker(worker)

    for name in ("schema", "authority_store", "authority_uuid", "workers"):
        if name not in held:
            raise PoolRefusal(
                str(place) + " is not an instance's deployment configuration: "
                "it names no " + name + ". Nothing was changed.")
    # THE ONE-JOB VARIANT SERVES EXACTLY ONE WORKER PER ROLE, so every worker
    # this verb could admit to one is a worker `_held_workers` refuses. Saying
    # so here names the variant and the way out; letting the accepted validator
    # say it would name only the duplicated role, and would send an operator
    # looking for a worker they did not configure.
    if held["schema"] == stage_execution.CONFIG_SCHEMA:
        raise PoolRefusal(
            "this instance is configured as " + stage_execution.CONFIG_SCHEMA
            + ", which serves exactly one worker per role, so there is no "
            "worker this verb could admit to it. Nothing here rewrites a "
            "deployment's schema -- a " + stage_execution.MULTI_CONFIG_SCHEMA
            + " document says its Job bindings out loud, and moving between "
              "the two is a decision about what this deployment BINDS rather "
              "than about its capacity. Nothing was changed.")
    if type(held["workers"]) is not list:
        raise PoolRefusal(
            str(place) + " names its workers as "
            + type(held["workers"]).__name__ + " rather than a list. Nothing "
            "was changed.")

    # THE POOL TELLS ITS WORKERS APART BY THEIR IDENTITY, so one already
    # configured is refused rather than appended beside its namesake. This is
    # `_held_workers`' own rule, made here so the refusal names the instance
    # the identity is already in rather than an amended document the operator
    # never wrote.
    configured = [one.get("worker_id") for one in held["workers"]
                  if type(one) is dict]
    if worker["worker_id"] in configured:
        raise PoolRefusal(
            "worker " + repr(worker["worker_id"]) + " is already configured "
            "in " + str(place) + "; the pool tells its workers apart by that "
            "identity and cannot hold it twice. Nothing here replaces a "
            "configured worker -- admit the new capacity under its own "
            "identity, or edit the instance's deployment if you mean to "
            "change what that one is. Nothing was changed.")

    # THE PRINCIPAL IS THE AUTHORITY'S ANSWER, not the document's. Whatever the
    # supplied deployment carries is discarded: `principal_of` is a read that
    # writes nothing, and it is the same resolution `bootstrap.principals_for`
    # performs for every worker an installation configures.
    places = {"authority_store": held["authority_store"]}
    if not Path(places["authority_store"]).exists():
        raise PoolRefusal(
            "this configuration names the Authority at "
            + str(places["authority_store"]) + " and there is nothing there, "
            "so a participant's principal cannot be resolved. A worker is "
            "admitted into an instance that has already been installed. "
            "Nothing was changed.")
    principals = bootstrap.principals_for(
        places,
        {"workers": [worker], "authority_uuid": held["authority_uuid"],
         "receipt_participants": held.get("receipt_participants") or {},
         "integration_profile": held.get("integration_profile") or {}},
        opener=opener)

    entry = admitted(held, worker, principals[worker["participant"]])
    candidate = dict(held, workers=list(held["workers"]) + [entry])
    # THE ACCEPTED VALIDATOR, WHOLE, over the amended document -- which is
    # where the manifest comparison, the profile shape, the launch-role
    # agreement, the outside-the-checkout paths and the review independence
    # are all held. `bootstrap.validated` is called rather than
    # `held_configuration` directly so the refusal an operator reads is the
    # one the install path would have given them.
    proved = bootstrap.validated(candidate)

    minted = minted_generation(held, proved, store=store)
    written = dict(candidate, pool_generation=minted)
    if minted != candidate.get("pool_generation"):
        # PROVED AS IT WILL BE WRITTEN. The generation moved after the document
        # above was held, and a validator that was shown a different document
        # from the one that is published proves nothing about the published one.
        bootstrap.validated(written)

    # -- and only now ---------------------------------------------------
    bootstrap._publish(Path(place), written)

    print("worker    %-14s %s" % (entry["worker_id"], entry["role"]),
          file=stream)
    print("principal %-14s %s" % (entry["deployment"]["participant"],
                                  entry["deployment"]["principal"]),
          file=stream)
    print("pool      generation %d will be minted at the next activation"
          % minted, file=stream)
    print("configuration " + str(place), file=stream)
    print("no Job was prepared, nothing was submitted, no Work was created or "
          "touched, and no configured worker was removed or changed",
          file=stream)
    return {"configuration": written, "worker": entry,
            "pool_generation": minted, "held": proved,
            "principal": entry["deployment"]["principal"]}


# -- W321608: composing a worker document for THIS instance -------------------
#
# WHAT THIS IS FOR. A worker's `deployment` is the `/4` single-worker launch
# document, and it carries an `input_manifest` digest-sealed over the Authority
# and Work it serves, a `human_contract` naming the installed task bytes, and
# the paths the instance derives. Every installation to date composed one with
# a dossier script that copied a reviewed deployment and resealed it by hand,
# which OBS-0a names as a product gap: provisioning belongs to installation
# tooling, not to per-deployment scripts.
#
# WHERE THE FACTS COME FROM, and this is the whole design. The runtime profile,
# the execution policy and the adapter identity are THIS BUILD'S documents --
# `next_run_bindings.deployment_identities`, the same ones the standard
# next-run packet composes -- and the input manifest is the INSTALLED template
# (`contracts.frozen.input_manifest_template`, the published conformance
# vector's document shipped beside the schema assets) bound here through
# `next_run_bindings.input_manifest`; nothing is read from a dossier. What an
# operator names is ordinary configuration: the image, the CLI build, the
# network, the credential registry and slot mapping, the workspace group, the
# task document, and the worker's identity and role. Nothing is inherited from
# another instance's protocol documents.

VERB_COMPOSE = "compose-worker"
_SHA256 = "sha256:"
# The marker is a handful of members; the manager's own layout document
# ceiling bounds the read, so an operand wider than any marker is refused as
# not one before it is parsed.
_MAX_MARKER_BYTES = 64 * 1024
# Which route an answered candidate's assignment passes to, per role: the
# implementation's result goes to review; the review's verdict goes on to
# integration. `tests/tools/test_bootstrap.ValidFixture` and the standard
# next-run packet agree on these two values.
REVIEW_ROUTES = {"design": "rview", "research": "owner", "implementation": "rview", "review": "integration",
                 "integration": "owner",
                 # A PUBLISHED RECOVERY IS REVIEWED NEXT, exactly as an
                 # implementation's candidate is: the publication stands
                 # where the failed producer's publication would have.
                 bootstrap.PUBLICATION_ROLE: "rview"}
# W385695 / REC-9: WHAT A DETERMINISTIC PUBLICATION WORKER IS COMPOSED AS.
# Its image runs `v12/worker/publication_entry.py` (the recipe is
# `v12/worker/Dockerfile.publication`), it reaches no network and it invokes
# no provider -- so its runtime profile and adapter are its own documents and
# not the provider worker's with members blanked. The EXECUTION POLICY is not
# its own: a recovery Job carries the failed Job's policy digest and every
# stage of a Job is held to it, so the publisher declares the policy this
# build composes for the instance's other workers.
PUBLICATION_PROFILE_NAME = "deterministic-publication"
PUBLICATION_ADAPTER_NAME = "docker-publication-worker"
PUBLICATION_ENTRYPOINT = ["python3", "/opt/baton/publication_entry.py"]
PUBLICATION_NETWORK = "none"
# The publisher's own installed task: what `/input/task.json` says when no
# recovery is in hand. A recovery's stage is delivered the ORIGINAL Job's
# task in its place (`stage_execution._served_deployment`).
PUBLICATION_TASK_SCHEMA = "baton.v12.output-publication-task/1"


def _credential_profile(mappings):
    """`slot=provider:reference` operands, as the deployment's mapping."""
    profile = {}
    for one in mappings or ():
        if type(one) is not str or "=" not in one or ":" not in one.split("=", 1)[1]:
            raise PoolRefusal("a credential mapping is spelled "
                              "slot=provider:reference; this is " + repr(one)
                              + ". Nothing was changed.")
        slot, rest = one.split("=", 1)
        provider, reference = rest.split(":", 1)
        if not slot or not provider or not reference:
            raise PoolRefusal("a credential mapping names a slot, a provider "
                              "and a reference; this is " + repr(one)
                              + ". Nothing was changed.")
        if slot in profile:
            raise PoolRefusal("credential slot " + repr(slot) + " is mapped "
                              "twice. Nothing was changed.")
        profile[slot] = {"provider": provider, "reference": reference}
    if not profile:
        raise PoolRefusal("a worker names at least one credential slot "
                          "mapping (slot=provider:reference). Nothing was "
                          "changed.")
    return profile


def _task_artifact(place):
    """The installed task bytes this worker is sealed over, read once."""
    try:
        raw = Path(place).read_bytes()
    except (FileNotFoundError, OSError) as failure:
        raise PoolRefusal("the task document " + str(place) + " could not be "
                          "read (" + type(failure).__name__ + "); a worker is "
                          "sealed over task bytes that exist. Nothing was "
                          "changed.")
    if len(raw) > single_worker.MAX_TASK_BYTES:
        raise PoolRefusal("the task document " + str(place) + " is wider "
                          "than " + str(single_worker.MAX_TASK_BYTES)
                          + " bytes, which the worker refuses. Nothing was "
                          "changed.")
    try:
        held = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PoolRefusal("the task document " + str(place) + " is not one "
                          "UTF-8 JSON document. Nothing was changed.")
    if type(held) is not dict or type(held.get("task_id")) is not str \
            or not held["task_id"]:
        raise PoolRefusal("the task document " + str(place) + " names no "
                          "task_id; the worker's human-contract artifact is "
                          "named after it. Nothing was changed.")
    return raw, held["task_id"]


# THE TEMPLATE every worker composed before 07U was composed for (`composed_for`). It is NO DEFAULT (owner ruling
# 2026-12-19): every composition names its template (`composed` refuses one naming none); the role declaration
# the role-instructions identity is bound to is read from the SELECTED template.
TEMPLATE_VERSION = "baton.v12.job-template.implementation-review/1"
# 080: THE TEMPLATE a deterministic publication worker is composed for -- the recovery template its lane serves
# (`publication_recovery.RECOVERY_TEMPLATE`), named like every other worker's.
from baton_v12.job_manager.publication_recovery import RECOVERY_TEMPLATE as PUBLICATION_TEMPLATE  # noqa: E402


def _template_selection(version):
    """The selected template, THIS BUILD'S OWN, or a refusal naming what
    this build holds. `templates.template_of` is the owner of that answer and
    its refusal is carried in its own words."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import templates

    if type(version) is not str or not version:
        raise PoolRefusal("a template is one exact version; this is "
                          + repr(version) + ". Nothing was changed.")
    try:
        return templates.template_of(version)
    except ContractRefusal as refusal:
        raise PoolRefusal("the template " + repr(version) + " cannot be "
                          "composed for: " + str(refusal) + ". Nothing was "
                          "changed.")


def _declared_outputs(version, template):
    """What the composed manifest DECLARES, derived from the selected template.

    THE BASELINE SHAPE IS THE PROVEN LEGACY ONE. A template bound to the
    baseline development role contract (`/1`, `/2`) keeps the one-output
    declaration every installed instance carries today -- `proposal`,
    required -- byte for byte: it is the deployment shape the native-labels
    runs proved, and nothing here reinterprets it. `None` says so, and the
    manifest composer then writes exactly what it always wrote.

    A HANDOFF-CAPABLE TEMPLATE DECLARES ITS CONTRACT'S OWN DESCRIPTORS. The
    adapter learns which outputs it may write from this declaration
    (`/input/input.json`), the Job manager holds a `/3` Job's lanes to the
    selected contract before any creation effect, and the deployment checks
    it again at dispatch -- all against `role_contract.contract_for(version)
    ["outputs"]`, exactly: names, types, paths, optionality, constraints and
    order (review 2026-11-20T23-15-20Z C2). So the descriptors are COPIED from
    the contract that owns them, never derived from a name table or cloned
    from the generic specimen, and the declaration and the contract it serves
    cannot drift apart.
    """
    from baton_v12.job_manager import role_contract

    if not role_contract.is_handoff_capable(version):
        return None
    contract = role_contract.contract_for(version)
    if contract is None or contract["template"] != template["version"]:
        raise PoolRefusal("the template " + repr(version) + " binds no result "
                          "contract this build can declare for. Nothing was "
                          "changed.")
    return [dict(one) for one in contract["outputs"]]


def _record_binding(record_path, checkout, root_id="baton-repository"):
    """The Work's durable record: a repository-relative dossier path the
    operator SELECTS, with the digests of its FINDING and PLAN read from the
    checkout. This is the one provenance member a build cannot derive: which
    record this instance's Jobs are bound to is the owner's decision."""
    from tools import build_stamp

    if type(record_path) is not str or not record_path \
            or record_path.startswith("/") or ".." in record_path.split("/"):
        raise PoolRefusal("the record is one repository-relative dossier path; "
                          "this is " + repr(record_path) + ". Nothing was "
                          "changed.")
    root = checkout or build_stamp.checkout()
    if not root:
        raise PoolRefusal("no checkout was named and this command runs outside "
                          "one, so the record's FINDING and PLAN digests cannot "
                          "be read; name --checkout. Nothing was changed.")
    # 04S (owner 2026-12-15): a release instance binds its own record, root
    # `baton-instance`, read from the instance destination named as `checkout`.
    binding = {"root": root_id, "path": record_path}
    for name, member in (("FINDING.md", "finding_digest"),
                         ("PLAN.md", "plan_digest")):
        place = Path(root, record_path, name)
        try:
            raw = place.read_bytes()
        except (FileNotFoundError, OSError) as failure:
            raise PoolRefusal("the record " + record_path + " has no readable "
                              + name + " under " + str(root) + " ("
                              + type(failure).__name__ + "); a record binding "
                              "names a dossier that exists. Nothing was "
                              "changed.")
        import hashlib
        binding[member] = "sha256:" + hashlib.sha256(raw).hexdigest()
    return binding


def _no_specimen(manifest):
    """No member of the composed manifest may still be the template's
    specimen value: a composition that left one would present a conformance
    fixture as this run's provenance."""
    from baton_v12.contracts import frozen
    from tools import next_run_bindings

    template = frozen.input_manifest_template()
    left = [name for name in next_run_bindings.BOUND_MEMBERS
            if manifest.get(name) == template.get(name)]
    if left:
        raise PoolRefusal("the composed manifest still carries the template's "
                          "specimen value for " + ", ".join(left)
                          + "; a conformance fixture is not this instance's "
                          "provenance. Nothing was changed.")


def _layout_selection(marker, legacy):
    """Which verifier topology the worker's deployment declares, SAID OUT LOUD.

    W321608 native-labels-4 (T321608 M385233): the first launch of a worker
    image carrying W325695's verifier-layout marker ran under the `/4`
    deployment this verb used to write unconditionally. No layout document was
    delivered, so the adapter took its "new image, missing selection" case and
    refused before the provider -- reported through the worker's anonymous
    `agent` fault, after the Work had been admitted and claimed. The silent
    legacy default is that fault, so there is no default: the operator names
    the marker the selected image was built with, or selects legacy explicitly.

    WHAT AN IMAGE DECLARES IS NOT DISCOVERED HERE. `source_boundary.
    compose_verifier_layout` says why: the marker is an operand, read from the
    image's own build record by the party that owns image identity, and
    inferring it would make the refusal a guess. The recipe copies
    `worker/verifier-layout-marker.json` to `/opt/baton`; that document, from
    the checkout the image was built from, is what `--verifier-layout` names.
    This verb holds it to the existing contract -- the closed marker shape and
    THIS build's own composed topology -- so a marker from another topology
    refuses here, where nothing has been configured, rather than at the
    manager's preflight or inside a container.
    """
    from baton_v12.worker_manager import source_boundary

    if legacy and marker is not None:
        raise PoolRefusal("a worker selects ONE verifier topology: name the "
                          "marker its image declares, or select legacy "
                          "explicitly, not both. Nothing was changed.")
    if marker is None:
        if legacy:
            return None
        raise PoolRefusal(
            "this worker selects no verifier topology. Name --verifier-layout "
            "MARKER (the worker/verifier-layout-marker.json the selected "
            "image's recipe copied to /opt/baton, from the checkout it was "
            "built from) for an image that declares the trusted verifier "
            "layout, or --legacy-verifier-layout for an image built before "
            "the marker existed. A marker image started under a legacy "
            "deployment refuses inside the worker, before the provider, as "
            "an anonymous agent fault after the Work was admitted and "
            "claimed; this choice exists so that pairing is decided here "
            "instead. Nothing was changed.")
    if type(marker) is not dict:
        raise PoolRefusal("a verifier-layout selection is the marker "
                          "document the image declares; this is "
                          + type(marker).__name__ + ". Nothing was changed.")
    members = source_boundary.MARKER_MEMBERS
    missing = sorted(name for name in members if name not in marker)
    extra = sorted(name for name in marker if name not in members)
    if missing or extra:
        raise PoolRefusal(
            "a verifier-layout marker is exactly " + ", ".join(members)
            + ("; missing " + ", ".join(missing) if missing else "")
            + ("; unexpected " + ", ".join(extra) if extra else "")
            + ". Nothing was changed.")
    if marker["schema"] != source_boundary.MARKER_SCHEMA:
        raise PoolRefusal("a verifier-layout marker says it is "
                          + repr(marker["schema"]) + " and this build reads "
                          + repr(source_boundary.MARKER_SCHEMA)
                          + ". Nothing was changed.")
    expected = source_boundary.image_layout_marker()
    if marker["layout_digest"] != expected["layout_digest"]:
        raise PoolRefusal(
            "the selected image declares verifier topology "
            + repr(marker["layout_digest"]) + " and this build composes "
            + repr(expected["layout_digest"]) + "; the image's fixed root "
            "scaffolding and this manager's mounts were selected from "
            "different topologies, so the pair refuses here, before an "
            "instance is configured, rather than at the manager's preflight "
            "or inside the worker. Nothing was changed.")
    for name in ("roots", "filesystem", "options", "mode"):
        if marker[name] != expected[name]:
            raise PoolRefusal(
                "the selected image's verifier-layout marker names " + name
                + " " + repr(marker[name]) + ", which is not the topology "
                "its layout_digest names (" + repr(expected[name]) + "); a "
                "marker that disagrees with itself is not one to configure "
                "an instance from. Nothing was changed.")
    return {name: marker[name] for name in members}


def composed(held, *, worker_id, role, participant, image_reference,
             image_digest, cli_build, network, credential_sources,
             credentials, workspace_group, task_document, record_path,
             checkout=None, work_id=None, runtime_uid=None, now=None,
             verifier_layout=None, legacy_layout=False,
             template_version=None, provider_selection=None, resource_bounds=None,
             inherit_policy_selection=True, record_root="baton-repository"):
    """One worker document for the instance `held` describes. READS ONLY.

    `template_version` SELECTS THE TEMPLATE THE WORKER IS COMPOSED FOR
    (W385331, M385374): its role declaration binds `role_instructions_digest`
    and, for a handoff-capable template, the declared outputs. It is REQUIRED
    (07U, owner ruling 2026-12-19: no default anywhere): omitted, the
    composition refuses naming `--template` (080: a publication worker's too,
    the recovery template its lane serves, `PUBLICATION_TEMPLATE`); a version
    this build does not carry refuses before anything is composed.

    Every member the instance binds is derived from the instance; every
    deployment fact is this build's own (`next_run_bindings`); what the
    operator named is ordinary configuration. The manifest is resealed by
    §12's rule and proved by the accepted structure check before anything is
    returned. The derived paths are the ones `bootstrap` derives for a worker
    named at install, so one document serves both the repeated bootstrap that
    clones its source and `add-worker` once that source exists.
    """
    from baton_v12.contracts.manifest import check_manifest_structure
    from baton_v12.job_manager import execution_limits
    from tools import instance, next_run_bindings

    for name in ("authority_store", "authority_uuid", "state_root",
                 "retention_policy_digest", "retention_disposition"):
        if not held.get(name):
            raise PoolRefusal("this is not an instance's deployment "
                              "configuration: it names no " + name
                              + ". Nothing was changed.")
    bootstrap._safe_name(worker_id)
    if role not in REVIEW_ROUTES or role not in bootstrap.WORKER_ROLES:
        raise PoolRefusal("this deployment serves "
                          + ", ".join(bootstrap.WORKER_ROLES)
                          + " and this worker names the role " + repr(role)
                          + ". Nothing was changed.")
    from baton_v12.job_manager import worker_resources
    from baton_v12.contracts import ContractRefusal
    try:
        resource_bounds = worker_resources.caps(worker_resources.DEFAULT if resource_bounds is None else resource_bounds)
    except ContractRefusal as failure:
        raise PoolRefusal(str(failure)) from failure
    if role == bootstrap.PUBLICATION_ROLE:
        if provider_selection is not None:
            raise PoolRefusal("a publication worker has no provider selection")
        # 080 (review r3 G1): named like every other worker's -- the recovery template its lane serves, and no other.
        if named_template(template_version) != PUBLICATION_TEMPLATE:
            from baton_v12.job_manager import templates
            raise PoolRefusal("a publication worker is composed for " + templates.short_name(PUBLICATION_TEMPLATE)
                              + ", the recovery template its lane serves, not " + repr(template_version)
                              + "; name that template. Nothing was changed.")
        # W385695 (review 2026-11-23T18-55-03Z R1): THE DETERMINISTIC
        # PUBLICATION WORKER IS COMPOSED BY ITS OWN RULE, below. It selects
        # no provider, so the operands that name one are refused rather than
        # accepted and dropped.
        return _composed_publication(
            held, worker_id=worker_id, participant=participant,
            image_reference=image_reference, image_digest=image_digest,
            cli_build=cli_build, network=network,
            credential_sources=credential_sources, credentials=credentials,
            workspace_group=workspace_group, task_document=task_document,
            record_path=record_path, checkout=checkout, work_id=work_id,
            runtime_uid=runtime_uid, now=now, resource_bounds=resource_bounds,
            verifier_layout=verifier_layout, legacy_layout=legacy_layout, record_root=record_root)
    for name, value in (("participant", participant),
                        ("image_reference", image_reference),
                        ("cli_build", cli_build), ("network", network)):
        if type(value) is not str or not value:
            raise PoolRefusal("a worker names one " + name + ". Nothing was "
                              "changed.")
    if type(image_digest) is not str or not image_digest.startswith(_SHA256) \
            or len(image_digest) != len(_SHA256) + 64:
        raise PoolRefusal("an image digest is sha256: followed by 64 hex "
                          "characters; this is " + repr(image_digest)
                          + ". Nothing was changed.")
    if type(workspace_group) is not int or workspace_group <= 0:
        raise PoolRefusal("the workspace group is one positive group id; this "
                          "is " + repr(workspace_group) + ". Nothing was "
                          "changed.")
    for name, place in (("credential registry", credential_sources),
                        ("task document", task_document)):
        if type(place) is not str or not os.path.isabs(place):
            raise PoolRefusal("the " + name + " is named by an absolute path; "
                              "this is " + repr(place) + ". Nothing was "
                              "changed.")
    layout = _layout_selection(verifier_layout, legacy_layout)
    from baton_v12.job_manager import research, role_contract
    # 06D: the one check first, so a role guard never hides its complete template; 07U: one refusal names
    # every missing flag, the template's too, so the command it carries runs once filled.
    try:
        next_run_bindings.provider_choice(role, provider_selection, PoolRefusal)
    except PoolRefusal as refusal:
        if template_version is None and getattr(refusal, "missing", None):
            refusal.missing = [*refusal.missing, "template"]
        raise
    template_version = named_template(template_version)
    if role == "design" and (provider_selection is None or template_version != role_contract.DESIGN_TEMPLATE_2):
        raise PoolRefusal("a designer requires an explicit provider selection and design-code/2 template")
    if role == "research":
        if template_version != research.TEMPLATE:
            raise PoolRefusal("a research worker requires the report-only research template")
        if not provider_selection or provider_selection.get("provider") != "claude":
            raise PoolRefusal("a research worker requires an explicit Claude model selection")
        template_version = research.TEMPLATE
        declared = research.outputs()
    else:
        template = _template_selection(template_version)
        declared = _declared_outputs(template_version, template)
    destination = Path(held["state_root"]).parent
    places = instance.layout(destination)
    if places["authority_store"] != held["authority_store"]:
        raise PoolRefusal(
            "this configuration's state_root " + str(held["state_root"])
            + " does not sit in the destination whose Authority store is "
            + str(held["authority_store"]) + ", so the instance's paths "
            "cannot be derived. Nothing was changed.")
    profile = _credential_profile(credentials)
    work = _composed_work(held, work_id)
    raw, task_id = _task_artifact(task_document)
    record = _record_binding(record_path, checkout, record_root)
    limits = execution_limits.resolved(None)["boundaries"]
    try:
        identities = next_run_bindings.deployment_identities(
            image_reference=image_reference, image_digest=image_digest,
            cli_build=cli_build, provider_network=network,
            runtime_uid=runtime_uid,
            turn_seconds=limits["provider_turn"]["seconds"],
            verification_seconds=limits["ordinary_verification"]["seconds"],
            implementer_invocations=1, contextual=False,
            provider_selection=provider_selection, role=role, research=role == "research", design=role == "design")
        identities["runtime_profile"]["resource_bounds"] = resource_bounds
        if provider_selection is not None:
            from baton_v12 import provider_policy
            provider_policy.validate_execution(identities["adapter"], role)
            provider_policy.validate_credential_slots(identities["adapter"], sorted(profile), profile)
            # A design profile, and a Codex review profile, are SEPARATELY
            # SELECTED runtime profiles, never an implicit alternative to an
            # admitted implementation profile. That used to live in a fixed
            # name; it is now content (the note), so the content name differs.
            if role == "design":
                identities["runtime_profile"]["note"] = provider_selection["provider"] + " design runtime profile, selected separately from implementation"
            if provider_selection["provider"] == "codex" and role == "review":
                identities["runtime_profile"]["note"] = "codex review runtime profile, selected separately from implementation"
        # W02W: NAMED BY CONTENT, after every member is final -- the bounds
        # above change it -- for every provider and role alike. A fixed name
        # (`claude-fresh-implementation`, `codex-fresh-review`, `-fresh-design`)
        # composed twice with different contents collides with the first
        # certification under that name and the manager refuses to start.
        identities["runtime_profile"] = next_run_bindings.content_named(
            identities["runtime_profile"], identities["runtime_profile"].get("provider") or "claude")
        from baton_v12.contracts import digest
        identities["profile_digest"] = digest(identities["runtime_profile"])
        from datetime import datetime, timezone

        bounds = next_run_bindings.deployment_bounds(
            identities=identities, provider_network=network,
            image_reference=image_reference, image_digest=image_digest,
            cli_build=cli_build, credential_profile=profile,
            template_version=template_version, role=role)
        bound = dict(bounds,
                     retention_policy_digest=held["retention_policy_digest"],
                     record_binding=record,
                     manifest_id="input-manifest-" + worker_id,
                     created_at=(now or datetime.now(timezone.utc).strftime(
                         "%Y-%m-%dT%H:%M:%S.000Z")))
        manifest = next_run_bindings.input_manifest(
            None, authority_uuid=held["authority_uuid"], work_id=work,
            policy_digest=identities["policy_digest"],
            profile_digest=identities["profile_digest"],
            image_digest=image_digest, task_bytes=raw, artifact_id=task_id,
            contextual=False, bound=bound, declared=declared)
        manifest = check_manifest_structure(manifest, "inputManifest",
                                            what="the composed input manifest")
        _no_specimen(manifest)
    except (next_run_bindings.BindingRefusal, Exception) as failure:  # noqa: BLE001
        if hasattr(failure, "missing"):  # 06D: the one model-and-level check, said as it is
            refusal = PoolRefusal(str(failure))
            refusal.missing = failure.missing
            raise refusal from None
        raise PoolRefusal("the worker could not be composed from this build's "
                          "documents: " + str(failure) + ". Nothing was "
                          "changed.")
    deployment = {
        "schema": (single_worker.CONFIG_SCHEMA if layout is None
                   else single_worker.LAYOUT_CONFIG_SCHEMA),
        "resource_bounds": identities["runtime_profile"]["resource_bounds"],
        "profile_name": identities["runtime_profile"]["name"],
        "profile_digest": identities["profile_digest"],
        "policy_digest": identities["policy_digest"],
        "adapter_name": identities["adapter"]["adapter_name"],
        "adapter_digest": identities["adapter_digest"],
        "engine": "docker", "image_digest": image_digest, "network": network,
        # ONE WORKSPACE ROOT PER INSTANCE: the creation derivation guards the
        # instance as one root and refuses workers naming two, so every worker
        # of an instance shares `state/workspaces`, as the accepted
        # deployments and the standard next-run packet do.
        "workspace_storage": os.path.join(places["state"], "workspaces"),
        "workspace_group": workspace_group,
        "launch_home": os.path.join(places["state"], "launch"),
        "credential_home": os.path.join(places["state"], "credentials"),
        "credential_sources": credential_sources,
        "credential_slots": sorted(profile),
        "credential_profile": profile,
        "nominated_source": os.path.join(places["repository"],
                                         "source-" + worker_id),
        "workspace_capacity": {
            "max_bytes":
                identities["runtime_profile"]["workspace_min_bytes"]},
        "input_manifest": manifest,
        "task_document": str(task_document),
        "launch_contract": "v12-assignment-1",
        "review_route": REVIEW_ROUTES[role],
        "retention_policy_digest": held["retention_policy_digest"],
        "retention_disposition": held["retention_disposition"]}
    if layout is not None:
        # THE `/6` DOCUMENT IS `/4` PLUS THE TWO MEMBERS `single_worker._held`
        # reads for that generation: the selection itself, and a context
        # member that is null because this composer selects no provider
        # context. Nothing else moves, so a legacy and a selecting worker of
        # one instance differ in exactly what they declare.
        deployment["provider_context"] = None
        deployment["verifier_layout"] = layout
    if provider_selection is not None:
        from baton_v12 import provider_policy
        selected = provider_policy.selection(provider_selection)
        deployment.update(
            schema=single_worker.PROVIDER_CONFIG_SCHEMA,
            launch_home=os.path.join(places["state"], "launch", worker_id),
            provider_context=None, verifier_layout=layout,
            provider_home_root=os.path.join(places["state"], "job-work"),
            provider_contract={"selection": selected,
                               "adapter": identities["adapter"],
                               "runtime_profile": identities["runtime_profile"]})
    if inherit_policy_selection:
        deployment = _inherited_policy(held, worker_id, deployment)
    worker = held_worker({"worker_id": worker_id, "role": role,
                          "participant": participant,
                          "deployment": deployment})
    return {"worker": worker, "work_id": work,
            "template": template_version,
            "declared": [one["name"] for one in manifest["outputs"]],
            "manifest_digest": manifest["manifest_digest"],
            "human_contract": manifest["human_contract"],
            "layout": ({"selection": "legacy", "layout_digest": None}
                       if layout is None else
                       {"selection": "trusted",
                        "layout_digest": layout["layout_digest"]}),
            "identities": {"profile_digest": identities["profile_digest"],
                           "policy_digest": worker["deployment"]["policy_digest"],
                           "adapter_digest": identities["adapter_digest"]}}


def _inherited_policy(held, worker_id, deployment):
    """Work 03E: a RECOMPOSED worker keeps its execution-policy selection.

    `pool transition-policy` authorized this worker's `execution_policy_
    selection` and its configured policy; recomposing it (say, to move its
    credential account) is not a policy decision, so both carry over: the
    selection is copied and the composed document is resealed onto the
    worker's existing policy digest by the policy owner's own rule
    (`pool_policy.for_policy`). A worker this configuration does not name, or
    names without a selection, is composed exactly as before.
    """
    from copy import deepcopy
    from baton_v12.contracts import ContractRefusal
    from tools import pool_policy

    existing = [one for one in held.get("workers") or () if type(one) is dict and one.get("worker_id") == worker_id]
    before = existing[0].get("deployment") if existing else None
    if type(before) is not dict or pool_policy.MEMBER not in before:
        return deployment
    carried = dict(deployment, **{pool_policy.MEMBER: deepcopy(before[pool_policy.MEMBER])})
    try:
        pool_policy.selection(carried)
        return pool_policy.for_policy(carried, before["policy_digest"])
    except (ContractRefusal, KeyError) as refusal:
        raise PoolRefusal("worker " + repr(worker_id) + "'s execution-policy selection cannot be carried over ("
                          + str(refusal) + "); recompose with --no-inherit-policy-selection to drop it "
                          "explicitly. Nothing was changed.")


def _composed_publication(held, *, worker_id, participant, image_reference,
                          image_digest, cli_build, network,
                          credential_sources, credentials, workspace_group,
                          task_document, record_path, checkout, work_id,
                          runtime_uid, now, verifier_layout, legacy_layout, resource_bounds,
                          record_root="baton-repository"):
    """One DETERMINISTIC PUBLICATION worker document for this instance.

    W385695 / REC-9 (review 2026-11-23T18-55-03Z R1). The contract's own
    description is what is composed: "a dedicated deterministic publication
    worker/participant and profile, no provider configuration, credential
    mount or implementation instruction", installed once and reused.

    WHAT IS THIS BUILD'S AND WHAT IS THE OPERATOR'S. The declared outputs are
    the two a recovery publishes under -- W385694's exact selected proposal
    revision, from the descriptor owner, and the owner-selected provenance
    descriptor -- read from `publication_recovery` and never assembled here.
    The execution policy is the one this build composes for every worker of
    an instance, because a recovery Job carries the failed Job's policy and
    its stages are held to it. The runtime profile and the adapter are the
    publisher's own documents: no network, no CLI, no model, and the entry
    `v12/worker/Dockerfile.publication` bakes in. What the operator names is
    the image, the workspace group, the record, the identity and the task
    document the idle worker is sealed over.

    WHAT IS REFUSED RATHER THAN IGNORED: a credential mapping or registry, a
    provider CLI build, a provider network and a verifier-layout selection.
    Each is a statement about a provider this worker does not have, and
    accepting one silently would leave an operator believing it took effect.

    THE WORK IT NAMES IS ONLY WHERE IT IS INSTALLED. A recovery is served
    under its own Work and the original Job's task, derived per recovery by
    `stage_execution._served_deployment`; the Work here is the one the idle
    composition proves exists.
    """
    from baton_v12.contracts import digest
    from baton_v12.contracts.manifest import check_manifest_structure
    from baton_v12.job_manager import execution_limits, publication_recovery
    from baton_v12.worker_manager import source_boundary
    from tools import instance, next_run_bindings

    said = [name for name, value in (
        ("--credential", credentials), ("--credential-sources",
                                        credential_sources),
        ("--cli-build", cli_build),
        ("--verifier-layout", verifier_layout),
        ("--legacy-verifier-layout", legacy_layout or None))
        if value not in (None, "", [], ())]
    if said:
        raise PoolRefusal(
            "a deterministic publication worker invokes no provider and is "
            "delivered no credential, so " + ", ".join(said) + " "
            + ("names" if len(said) == 1 else "name") + " nothing it has. "
            "Drop " + ("it" if len(said) == 1 else "them") + ". Nothing was "
            "changed.")
    if network not in (None, "", PUBLICATION_NETWORK):
        raise PoolRefusal(
            "a deterministic publication worker reaches no network; this "
            "names " + repr(network) + ". Omit --network or name "
            + repr(PUBLICATION_NETWORK) + ". Nothing was changed.")
    for name, value in (("participant", participant),
                        ("image_reference", image_reference)):
        if type(value) is not str or not value:
            raise PoolRefusal("a worker names one " + name + ". Nothing was "
                              "changed.")
    if type(image_digest) is not str or not image_digest.startswith(_SHA256) \
            or len(image_digest) != len(_SHA256) + 64:
        raise PoolRefusal("an image digest is sha256: followed by 64 hex "
                          "characters; this is " + repr(image_digest)
                          + ". Nothing was changed.")
    if type(workspace_group) is not int or workspace_group <= 0:
        raise PoolRefusal("the workspace group is one positive group id; this "
                          "is " + repr(workspace_group) + ". Nothing was "
                          "changed.")
    if type(task_document) is not str or not os.path.isabs(task_document):
        raise PoolRefusal("the task document is named by an absolute path; "
                          "this is " + repr(task_document) + ". Nothing was "
                          "changed.")
    destination = Path(held["state_root"]).parent
    places = instance.layout(destination)
    if places["authority_store"] != held["authority_store"]:
        raise PoolRefusal(
            "this configuration's state_root " + str(held["state_root"])
            + " does not sit in the destination whose Authority store is "
            + str(held["authority_store"]) + ", so the instance's paths "
            "cannot be derived. Nothing was changed.")
    work = _composed_work(held, work_id)
    raw, task_id = _task_artifact(task_document)
    record = _record_binding(record_path, checkout, record_root)
    limits = execution_limits.resolved(None)["boundaries"]
    uid = os.getuid() if runtime_uid is None else runtime_uid
    declaration = publication_recovery.corrective_declaration()
    declared = [dict(declaration["output"]),
                dict(publication_recovery.PROVENANCE_OUTPUT)]
    runtime_profile = {
        "schema": "baton.publication-runtime-profile/1",
        "name": PUBLICATION_PROFILE_NAME,
        "resource_bounds": resource_bounds,
        "engine": "docker", "network": PUBLICATION_NETWORK,
        "image_reference": image_reference, "image_digest": image_digest,
        "runtime_uid": uid,
        "scratch": {"tmp_bytes": 64 * 1024 * 1024,
                    "shm_bytes": 16 * 1024 * 1024},
        "workspace_min_bytes": max(
            source_boundary.MIN_WORKSPACE_BYTES + 1,
            declaration["output"]["constraints"]["max_bytes"]
            + publication_recovery.PROVENANCE_OUTPUT["constraints"]
            ["max_bytes"] + source_boundary.MIN_WORKSPACE_BYTES),
        "provider": None,
        "note": "one deterministic adoption of an approved retained output; "
                "W385695"}
    # W02W: named by content, like every composed profile.
    runtime_profile = next_run_bindings.content_named(runtime_profile, "publication")
    adapter = {
        "schema": "baton.publication-adapter/1",
        "adapter_name": PUBLICATION_ADAPTER_NAME,
        "engine": "docker", "network": PUBLICATION_NETWORK,
        "entrypoint": list(PUBLICATION_ENTRYPOINT),
        "provider": None}
    try:
        # THE INSTANCE'S EXECUTION POLICY, composed by the owner that composes
        # it for every other worker. Only the policy is taken from this
        # answer; the provider operands it also takes are the publisher's
        # absent ones and reach nothing that is kept.
        policy_digest = next_run_bindings.deployment_identities(
            image_reference=image_reference, image_digest=image_digest,
            cli_build=None, provider_network=PUBLICATION_NETWORK,
            runtime_uid=uid,
            turn_seconds=limits["provider_turn"]["seconds"],
            verification_seconds=limits["ordinary_verification"]["seconds"],
            implementer_invocations=1, contextual=False)["policy_digest"]
        from datetime import datetime, timezone

        consumption = source_boundary.source_consumption("generic")
        bound = {
            "credential_policy_digest": digest(
                {"schema": "baton.worker-credential-policy/1", "profile": {}}),
            "tool_policy_digest": digest(
                {"schema": "baton.worker-tool-policy/1", "provider": None,
                 "entrypoint": list(PUBLICATION_ENTRYPOINT)}),
            "network_policy_digest": digest(
                {"schema": "baton.worker-network-policy/1",
                 "engine": "docker", "network": PUBLICATION_NETWORK}),
            "resource_policy_digest": digest(
                {"schema": "baton.worker-resource-policy/1",
                 "resource_bounds": dict(runtime_profile["resource_bounds"]),
                 "scratch": dict(runtime_profile["scratch"]),
                 "workspace_min_bytes":
                     runtime_profile["workspace_min_bytes"]}),
            "mount_policy_digest": digest(
                {"schema": "baton.worker-mount-policy/1",
                 "source_destination": single_worker.SOURCE_DESTINATION,
                 "consumption": consumption}),
            "toolchain_digest": digest(
                {"schema": "baton.worker-toolchain/1",
                 "image_reference": image_reference,
                 "image_digest": image_digest, "cli_build": None}),
            "role_instructions_digest": digest(
                {"schema": "baton.worker-role-instructions/1",
                 "role": bootstrap.PUBLICATION_ROLE,
                 "declaration": declaration["digest"],
                 "provenance": dict(publication_recovery.PROVENANCE_OUTPUT)}),
            "retention_policy_digest": held["retention_policy_digest"],
            "record_binding": record,
            "manifest_id": "input-manifest-" + worker_id,
            "created_at": (now or datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%S.000Z"))}
        manifest = next_run_bindings.input_manifest(
            None, authority_uuid=held["authority_uuid"], work_id=work,
            policy_digest=policy_digest,
            profile_digest=digest(runtime_profile),
            image_digest=image_digest, task_bytes=raw, artifact_id=task_id,
            contextual=False, bound=bound, declared=declared)
        # THE STAGED ORIGINAL IS AN ORDINARY TREE AND NOT A LINE. The shared
        # composer declares the provider workers' version-controlled source;
        # this worker's one source is the read-only staged root, consumed as
        # bytes, so the declaration says so and the manifest is resealed.
        manifest = dict(manifest)
        manifest["sources"] = [dict(manifest["sources"][0],
                                    consumption=consumption)]
        manifest.pop("manifest_digest", None)
        manifest["manifest_digest"] = digest(manifest)
        manifest = check_manifest_structure(
            manifest, "inputManifest",
            what="the composed publication input manifest")
        _no_specimen(manifest)
    except (next_run_bindings.BindingRefusal, Exception) as failure:  # noqa: BLE001
        raise PoolRefusal("the publication worker could not be composed from "
                          "this build's documents: " + str(failure)
                          + ". Nothing was changed.")
    deployment = {
        "schema": single_worker.CONFIG_SCHEMA,
        "profile_name": runtime_profile["name"],
        "resource_bounds": resource_bounds,
        "profile_digest": digest(runtime_profile),
        "policy_digest": policy_digest,
        "adapter_name": PUBLICATION_ADAPTER_NAME,
        "adapter_digest": digest(adapter),
        "engine": "docker", "image_digest": image_digest,
        "network": PUBLICATION_NETWORK,
        "workspace_storage": os.path.join(places["state"], "workspaces"),
        "workspace_group": workspace_group,
        "launch_home": os.path.join(places["state"], "launch"),
        "credential_home": os.path.join(places["state"], "credentials"),
        # NO REGISTRY, NO SLOT, NO PROFILE: `single_worker._held` REQUIRES
        # exactly this of the publication role and composes no delivery.
        "credential_sources": None,
        "credential_slots": [],
        "credential_profile": {},
        # THE INSTANCE'S PRIVATE STAGING ROOT, which is where each approved
        # original is staged and what the engine binds read-only. Derived
        # from the destination, like every other path here, and prepared
        # with the worker's other roots by the installation.
        "nominated_source": bootstrap.publication_staging(destination),
        "workspace_capacity": {
            "max_bytes": runtime_profile["workspace_min_bytes"]},
        "input_manifest": manifest,
        "task_document": str(task_document),
        "launch_contract": "v12-assignment-1",
        "review_route": REVIEW_ROUTES[bootstrap.PUBLICATION_ROLE],
        "retention_policy_digest": held["retention_policy_digest"],
        "retention_disposition": held["retention_disposition"]}
    worker = held_worker({"worker_id": worker_id,
                          "role": bootstrap.PUBLICATION_ROLE,
                          "participant": participant,
                          "deployment": deployment})
    return {"worker": worker, "work_id": work, "template": PUBLICATION_TEMPLATE,
            "declared": [one["name"] for one in manifest["outputs"]],
            "manifest_digest": manifest["manifest_digest"],
            "human_contract": manifest["human_contract"],
            "layout": {"selection": "legacy", "layout_digest": None},
            "identities": {"profile_digest": digest(runtime_profile),
                           "policy_digest": policy_digest,
                           "adapter_digest": digest(adapter)},
            "documents": {"runtime_profile": runtime_profile,
                          "adapter": adapter}}


def _written_fresh(target, body):
    """ONE NEW FILE, created exclusively at the filesystem operation.

    Review 2026-11-19T02-52-40Z: an existence check followed by a write
    followed a dangling symlink and wrote elsewhere. `O_CREAT|O_EXCL|
    O_NOFOLLOW` makes the kernel the judge: any existing entry -- a file, a
    directory, a symlink whether or not it resolves, or one that appeared
    between this call and a concurrent one -- is refused, and nothing that
    was there is touched.
    """
    target = Path(target)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(str(target),
                             os.O_WRONLY | os.O_CREAT | os.O_EXCL
                             | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        raise PoolRefusal(str(target) + " already exists (as a file, a "
                          "directory or a symbolic link, resolving or not); "
                          "this verb writes a fresh worker document and never "
                          "replaces or follows one. Nothing was changed.")
    except OSError as failure:
        raise PoolRefusal(str(target) + " could not be created ("
                          + type(failure).__name__ + "). Nothing was changed.")
    with os.fdopen(descriptor, "w", encoding="utf-8") as writing:
        writing.write(body)
    return str(target)


def _composed_work(held, work_id):
    """THE Work a composed worker's manifest names, for either worker type: `--job`, else the deployment's
    `job_work_id`, else this Authority's first Work -- and 096: whichever it is, held to the schedule's rule. It
    carries this Authority's prefix, or this Authority's own `job load` recorded it (`capture.relate_own_work`);
    the Authority is opened, read-only, only for a foreign prefix. A never-recorded one is refused with the words
    the composed manifest's own check used, before anything is written."""
    from baton_v12.authority import Authority, Refusal, capture
    work = work_id or held.get("job_work_id") or (held["authority_uuid"][:8] + "-W1")

    def loaded(one):
        with Authority.open_readonly(held["authority_store"], expected_authority_uuid=held["authority_uuid"]) as authority:
            return authority.work_loaded_by(one)
    try:
        return capture.relate_own_work(held["authority_uuid"], work, capture.reference_label("the composed input manifest"),
                                       loaded)
    except Refusal as refusal:
        raise PoolRefusal(str(refusal) + ". Nothing was changed.") from None


def compose(place, *, into, stream=sys.stdout, admit_into_pool=False,
            **selection):
    """Compose, write ONE new file, and only then -- if asked -- admit."""
    held = read_configuration(place)
    answer = composed(held, **selection)
    body = json.dumps(answer["worker"], indent=1, sort_keys=True) + "\n"
    written = _written_fresh(into, body)
    worker = answer["worker"]
    print("worker    %-14s %s" % (worker["worker_id"], worker["role"]),
          file=stream)
    print("work      %s" % answer["work_id"], file=stream)
    print("image     %s" % worker["deployment"]["image_digest"], file=stream)
    if worker["role"] == bootstrap.PUBLICATION_ROLE:
        print("layout    none: a deterministic publication worker runs no "
              "verifier", file=stream)
    else:
        print("layout    %s" % (
            "trusted " + answer["layout"]["layout_digest"]
            if answer["layout"]["selection"] == "trusted"
            else "legacy (explicitly selected: the image declares no "
                 "verifier-layout marker)"), file=stream)
    print("profile   %s %s" % (worker["deployment"]["profile_name"],
                               worker["deployment"]["profile_digest"]),
          file=stream)
    print("template  %s declaring %s" % (
        answer["template"],
        ", ".join(answer["declared"])), file=stream)
    print("task      %s (%s)" % (worker["deployment"]["task_document"],
                                 answer["human_contract"]["artifact_id"]),
          file=stream)
    print("manifest  %s" % answer["manifest_digest"], file=stream)
    print("written   %s" % written, file=stream)
    print("no Job was prepared, nothing was submitted, no Work was created or "
          "touched, and the instance's configuration was not changed",
          file=stream)
    if admit_into_pool:
        answer["admitted"] = admit(place, worker, stream=stream)
    return dict(answer, written=written)


def template(words, added=()):
    """06D: THE ONE builder of every command template this Job prints: the
    owner's own command (or one `generated` from this command line) in the
    owner's flag spelling, with the `added` words inserted before any `--`.
    Returns `(argv, fill)`, `fill` naming each `<placeholder>` to replace."""
    from tools import cli_renames
    words = cli_renames.flag_user([str(one) for one in words])
    at = words.index("--") if "--" in words else len(words)
    words[at:at] = added
    return command_errors.installed_argv(words), list(dict.fromkeys(one for one in words if one[:1] + one[-1:] == "<>"))


def generated(verb, recorded):
    """06D: `pool VERB` built from this command line: every flag it requires
    and every flag naming a recorded value, in parser order; a recorded None
    is a `<placeholder>`, a list repeats its flag, a switch is True or absent."""
    choices = next(one for one in command_line()._actions if isinstance(one, argparse._SubParsersAction)).choices
    words = ["pool", verb]
    for action in choices[verb]._actions:
        if action.dest == "help" or not (action.required or action.dest in recorded):
            continue
        flag = action.option_strings[0] if action.option_strings else None
        value = recorded.get(action.dest)
        if action.nargs == 0:
            words += [flag] if value else []
            continue
        for one in value if type(value) is list else [value]:
            words += ([flag] if flag else []) + ["<" + (flag or action.dest)[2 if flag else 0:].replace("_", "-") + ">"
                                                 if one in (None, "") else str(one)]
    return words


def recorded_composition(worker):
    """07U: the `composed` operands a worker's own document records -- every selection it was composed with, its
    template aside -- so `pool add-worker W --template T` recomposes it in place for T with nothing else changed.
    080 (review r3 G2): its record is READ AGAIN, like a fresh add's, never its old digests copied: an instance's own
    record from the instance (`checkout` None here; `pool_apply._rebuilt` names the destination), a repository record
    from the checkout the rebuild names (`--checkout`)."""
    held = worker.get("deployment") or {}
    contract = held.get("provider_contract") or {}
    bounds, manifest = held.get("resource_bounds") or {}, held.get("input_manifest") or {}
    record = manifest.get("record_binding") or {}
    return dict(worker_id=worker.get("worker_id"), role=worker.get("role"), participant=worker.get("participant"),
                image_reference=(contract.get("runtime_profile") or {}).get("image_reference"),
                image_digest=held.get("image_digest"), cli_build=(contract.get("selection") or {}).get("cli_build"),
                network=held.get("network"), credential_sources=held.get("credential_sources"),
                credentials=[slot + ("=" + str(one.get("provider")) + ":" + str(one.get("reference")) if type(one) is dict else "")
                             for slot, one in sorted((held.get("credential_profile") or {}).items())],
                workspace_group=held.get("workspace_group"), task_document=held.get("task_document"),
                record_path=record.get("path"), record_root=record.get("root") or "baton-repository", checkout=None,
                work_id=(manifest.get("work_ref") or {}).get("work_id"),
                runtime_uid=(contract.get("runtime_profile") or {}).get("runtime_uid"),
                verifier_layout=held.get("verifier_layout") or None, legacy_layout=not held.get("verifier_layout"),
                provider_selection=contract.get("selection"),
                resource_bounds={key: bounds[key] for key in ("cpu_millis", "memory_bytes") if key in bounds} or None)


def repository_bound(worker):
    """080: whether a worker's record is a repository's (read from a checkout its rebuild names), not the instance's."""
    return recorded_composition(worker)["record_root"] == "baton-repository"


def recompose_template(worker, deployment, selector=None):
    """06D: THE ONE repair of a worker whose selection a check refuses (09Y: one naming no provider; its own model,
    level and identity are history the tier map supersedes): `pool compose-worker` generated from the flags it
    requires and the operands the worker's document records; then the worker is replaced (remove-worker,
    add-worker --worker), generated the same way."""
    from baton_v12.job_manager import templates
    held = recorded_composition(worker)
    chosen = held["provider_selection"] or {}
    short = templates.short_name(composed_for(worker))
    recorded = {"deployment": deployment, "worker_id": held["worker_id"], "role": held["role"],
                "participant": held["participant"], "image_reference": None, "image_digest": held["image_digest"],
                **{key: chosen.get(key) for key in ("cli_build", "provider")},
                **({"service_tier": chosen["service_tier"]} if "service_tier" in chosen else {}),
                "network": held["network"], "credential_sources": held["credential_sources"],
                "credential": held["credentials"] or [None], **(held["resource_bounds"] or {}),
                "workspace_group": held["workspace_group"], "task_document": held["task_document"],
                "record": held["record_path"], "checkout": None, "work_id": held["work_id"], "template": short,
                **({"verifier_layout": None} if held["verifier_layout"] else {"legacy_verifier_layout": True})}
    command, fill = template(generated(VERB_COMPOSE, recorded))
    remove = generated("remove-worker", {"worker_id": worker.get("worker_id"), "instance": selector,
                                         "request_id": "<remove-request-id>"})
    add = add_worker_words(None, selector, template=short, worker_id=worker.get("worker_id"),
                           request_id="<add-request-id>", document="<into>")
    replace = [shlex.join(template(words)[0]) for words in (remove, add)]
    return {"label": "recompose", "command": command, "fill": fill,
            "text": "compose it again, then replace it: `" + "` and `".join(replace) + "`"}


def add_worker_words(role, selector="<instance.json>", template="<template>", **named):
    """THE ONE `pool add-worker` command adding a new worker (`templates.add_worker_words`), with a fresh request
    id unless `named` names one; `named` also names the worker id and a precomposed document."""
    from baton_v12 import command_line
    from baton_v12.job_manager import templates
    return templates.add_worker_words(role, selector, template=template,
                                      **dict({"request_id": command_line.fresh_request_id()}, **named))


def named_template(name):
    """07U (owner ruling 2026-12-19): THE ONE check that a worker composition names its job template -- there is no
    default. The exact version `--template` names (`templates.version_named`), or the refusal naming the flag,
    which `main` completes into the same command plus `--template <template>`."""
    from baton_v12.job_manager import templates
    if name is None:
        refusal = PoolRefusal("a worker names the job template it is composed for with --template, e.g. "
                              "implementation-review/4 (this build carries " + ", ".join(
                                  templates.short_name(one) for one in sorted(templates.TEMPLATES))
                              + "; a publication worker " + templates.short_name(PUBLICATION_TEMPLATE)
                              + "); there is no default. Nothing was changed.")
        refusal.missing = ["template"]
        raise refusal
    return templates.version_named(name, also=(PUBLICATION_TEMPLATE,))


def composed_for(worker):
    """07U: THE ONE legacy-template fallback. The job template a configured worker was composed for
    (`_template_of`); a worker whose document binds none of this build's templates -- every earlier release's
    `pool add-worker` worker -- was composed for `TEMPLATE_VERSION`."""
    return _template_of(worker) or TEMPLATE_VERSION


def rebuild_exit(worker, selector, version):
    """07U: THE ONE rebuild command, as an exit carried as data: `pool add-worker W --template T` on a configured
    worker W recomposes it in place for T (`pool_apply._rebuilt`); 080: a worker bound to a repository record also
    names the checkout its record is read from again (`--checkout <checkout>`, the word to fill)."""
    from baton_v12.job_manager import templates
    from baton_v12.worker_manager.integration_retirement import _exit
    short = templates.short_name(version)
    from baton_v12 import command_line
    command, fill = template(["pool", VERB, worker["worker_id"], "--instance", str(selector), "--request-id",
                              command_line.fresh_request_id(), "--template", short,
                              *(["--checkout", "<checkout>"] if repository_bound(worker) else [])])
    return _exit("Rebuild " + worker["worker_id"], command, "rebuild " + worker["worker_id"] + " in place for " + short,
                 fill)


def _template_of(worker):
    """The job template a worker was composed for: the one whose role
    declaration its manifest's role-instructions digest binds, else None."""
    from baton_v12.contracts import digest
    from baton_v12.job_manager import research, templates
    if worker.get("role") == bootstrap.PUBLICATION_ROLE:
        return PUBLICATION_TEMPLATE  # 080: its own rule composes it for the recovery template alone
    bound = ((worker.get("deployment") or {}).get("input_manifest") or {}).get("role_instructions_digest")
    for version in [*templates.TEMPLATES, research.TEMPLATE]:
        held = research.template() if version == research.TEMPLATE else templates.template_of(version)
        declared = [one for one in held["roles"] if one["kind"] == worker.get("role")]
        if len(declared) == 1 and digest({"schema": "baton.worker-role-instructions/1", "template": version,
                                          "role": next_run_bindings._plain(declared[0])}) == bound:
            return version
    return None


def catalog_faults(document):
    """05Q (review r2): every configured worker's selection against the
    instance's model catalog, as activation checks it and whatever a Job's
    diversity policy: an entry giving its model or its model@level another
    vendor than the release's (06D: a level is never checked here). Read-only. `document` is the
    install-inputs document, whose `state_root` IS the instance destination
    (review r3: used directly, never its parent)."""
    from baton_v12.job_manager import model_catalog
    destination = document.get("state_root")
    try:
        catalog = model_catalog.for_instance(destination)
    except model_catalog.CatalogRefusal as refusal:
        return [str(refusal)]
    faults = []
    for worker in bootstrap.workers_of(document):
        if not (type(worker) is dict and (worker.get("deployment") or {}).get("provider_contract")):
            continue
        try:
            stage_execution.worker_identity(worker, catalog, destination)
        except model_catalog.CatalogRefusal as refusal:
            faults.append("worker " + repr(worker.get("worker_id")) + ": " + str(refusal))
    return faults


def worker_line(worker, identity=""):
    """THE `pool check` line of one configured worker (`--inputs` and `--instance` alike): its id, role, participant
    and (099) its own caps -- the ceiling a Job's phase on it runs within, which `pool set-resources` changes --
    then `identity` (the installed check's catalog identity)."""
    from baton_v12.job_manager import worker_resources
    return "worker    %-24s %-14s %s  caps %s%s" % (worker["worker_id"], worker.get("role"), worker.get("participant"),
                                                worker_resources.text(worker_resources.of_worker(worker)), identity)


def check(place, *, stream=sys.stdout):
    """W02W: `bootstrap`'s pool-change preflight, alone and read-only."""
    try:
        document = bootstrap.held(bootstrap.without_installer_members(
            _read(place, stage_execution.MAX_CONFIG_BYTES, "the install-inputs document")))
        bootstrap.credential_preflight(document)
        faults = bootstrap.pool_change_faults(document) + catalog_faults(document)
    except bootstrap.BootstrapRefusal as refusal:
        raise PoolRefusal(str(refusal))
    if faults:
        raise PoolRefusal("this pool change would be refused: " + "; ".join(faults) + ". Nothing was changed.")
    for worker in bootstrap.workers_of(document):
        print(worker_line(worker), file=stream)
    print("pool check: %d workers; no certification collision and no pinned worker removed or recomposed; nothing was changed"
          % len(bootstrap.workers_of(document)), file=stream)
    return 0


# 09Y (DESIGN SCH-3c, owner rulings 2026-12-20/21, Job 084 item 1): the flags that named a worker's own model, level
# or reported identity, per verb. The tier map names each assignment's, so they are no longer options: `main` reads
# them from the words before parsing (`removed_in`) and refuses them by one structured refusal (`removed_choice`),
# never argparse's usage error and whatever word follows them.
REMOVED_CHOICES = {"add-worker": ("--model", "--reported-identity", "--reasoning-level"),
                   "compose-worker": ("--requested-model", "--reported-identity", "--reasoning-level")}


def removed_in(words):
    """`(verb, removed flags WORDS names, in the order typed)`: WORDS is the `pool` command's own, its verb first."""
    verb = words[0] if words else None
    named = [word.split("=", 1)[0] for word in words]
    return verb, sorted((flag for flag in REMOVED_CHOICES.get(verb, ()) if flag in named), key=named.index)


def _verb_options(verb):
    """The option strings `pool VERB` takes (its parser's own), so a removed flag's retry never drops one."""
    import argparse
    for action in command_line()._actions:
        if isinstance(action, argparse._SubParsersAction) and verb in action.choices:
            return set(action.choices[verb]._option_string_actions)
    return set()


def _parses(words):
    """Whether WORDS is a `pool` command line this parser takes (nothing printed)."""
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            command_line().parse_args(words)
    except (SystemExit, command_errors.CommandRefusal):
        return False
    return True


def removed_choice(verb, words, removed):
    """09Y: THE ONE REFUSAL of a removed model/level/identity flag (`removed_in`), raised before anything is parsed:
    the tier map chooses each assignment's model, so the exits are the same command without them, then
    `pool_apply.tier_map_steps`. The retry drops every removed flag with its value. A `flag=VALUE` word goes whole; a
    bare FLAG takes the word after it as its value unless that word is another removed flag, one of the verb's own
    options (`--memory=16G` stays: owner ruling 2026-12-24, no other flag is ever dropped) or the command without it
    is not one this parser takes (`--model W ...`: W is the worker id) -- the first such reading, values taken first
    (owner ruling 2026-12-24: a removed flag's value never stays in the printed retry)."""
    import itertools
    from tools import cli_renames, pool_apply
    flags = set(removed)
    bare = [index for index, word in enumerate(words) if word in flags]
    joined = {index for index, word in enumerate(words) if word.split("=", 1)[0] in flags and "=" in word}
    options = _verb_options(verb)
    takeable = [index for index in bare if index + 1 < len(words) and index + 1 not in set(bare) | joined
                and words[index + 1].split("=", 1)[0] not in flags | options]

    def without(taken):
        dropped = set(bare) | joined | {index + 1 for index in taken}
        return [word for index, word in enumerate(words) if index not in dropped]

    readings = [without(chosen) for count in range(len(takeable), -1, -1)
                for chosen in itertools.combinations(takeable, count)]
    kept = next((one for one in readings if _parses(one)), readings[0])
    place = cli_renames._take(kept, "--instance")[0] or "<instance>"
    return pool_apply._refusal(
        "`pool " + verb + "` takes no " + ", no ".join(removed) + ": a worker is a provider account in an image, and "
        "the instance's tier map chooses the model@level (and the identity its provider reports) each assignment "
        "runs. Read the model menu with `pool models`, map a tier with `pool set-tier`, and run the command without "
        + ("it" if len(removed) == 1 else "them") + " (the commands below).",
        ("again", ["pool", *kept], "the same command without " + " and ".join(removed)),
        *pool_apply.tier_map_steps(place))


class _Renamed(argparse.Action):
    """04S: the deployment.json-only admit is gone from `add-worker`; say the new spelling."""

    def __call__(self, parser, namespace, values, option_string=None):
        parser.error("`pool add-worker --deployment D --worker DOC` now adds through the instance: `pool add-worker "
                     "W --instance I --request-id ID --worker DOC` (W is DOC's worker_id), or compose and admit "
                     "into deployment.json alone with `pool compose-worker ... --admit`")


def resources_arguments(parser, whose):
    """099: THE `--cpus N --memory SIZE` pair of `pool add-worker` and `pool set-resources`, parsed by the one caps
    parser (`worker_resources.parsed`) where the command runs."""
    from baton_v12.job_manager import worker_resources
    default = worker_resources.text(worker_resources.DEFAULT)
    parser.add_argument("--cpus", default=None, metavar="N",
                        help=whose + "CPU cap, a decimal count such as 8 or 1.5 (default " + default.split(", ")[0]
                             + " for a new worker)")
    parser.add_argument("--memory", default=None, metavar="SIZE",
                        help=whose + "memory cap (RAM, not RAM plus swap), e.g. 16G or 512M (binary units; default "
                             + default.split(", ")[1] + " for a new worker)")


def command_line():
    """The `pool` command line. 06D: its flags also generate the one
    recomposition template (`recompose_template`)."""
    import argparse
    from tools import cli_help, cli_renames
    from baton_v12.job_manager import templates
    parser = command_errors.ArgumentParser(
        prog="baton-v12-stack pool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        # 01L S6a: worker lifecycle moved here from `manager`; the rename
        # table serves these verbs and owns their purposes.
        epilog="Worker lifecycle (put the verb first, then --help):\n" + cli_help.listing(
            {verb: row.purpose for verb, row in sorted(cli_renames.nouns().get("pool", {}).items())}),
        description="Compose a worker document for an installed instance, "
                    "or admit one into its pool.")
    verbs = parser.add_subparsers(dest="verb", required=True)
    # 04S S4 (owner 2026-12-15): `add-worker` grows an INSTALLED pool through its install document and the
    # bootstrap repeat (tools/pool_apply.py); the former deployment.json-only admit is `compose-worker --admit`.
    adding = verbs.add_parser(
        VERB, help="compose one worker with this release's defaults (or take --worker DOC), add it to the "
                   "instance's install-inputs.json and apply it with the bootstrap repeat; a stopped instance only",
        usage="%(prog)s W --instance I --request-id ID [--role implementation|review --account ACCOUNT] "
              "[--images DIR] [--network N] [--workspace-group G] [--verification CMD] [--worker DOC] ...")
    adding.add_argument("worker_id", metavar="W", help="the new worker's id, e.g. claude-acme-impl")
    adding.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    command_errors.request_id(adding, required=True)
    adding.add_argument("--deployment", action=_Renamed, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    adding.add_argument("--role", default=None, help="implementation or review (other roles: compose-worker, "
                                                     "then --worker DOC)")
    adding.add_argument("--account", default=None, metavar="ACCOUNT",
                        help="the registered provider account this worker delivers (`account add`)")
    adding.add_argument("--images", default=None, metavar="DIR",
                        help="the `pool install-images --state` directory whose worker-images.json names this "
                             "machine's images; remembered for later workers")
    adding.add_argument("--network", default=None, metavar="N",
                        help="the worker network; required for the first worker, remembered afterwards")
    adding.add_argument("--workspace-group", default=None, metavar="G",
                        help="the workspace group name or id; required for the first worker, remembered afterwards")
    adding.add_argument("--verification", default=None, metavar="CMD",
                        help="the instance's default verification command, as ONE string split like a shell line "
                             "(e.g. 'sh tests/verify.sh'; `job create --verification` instead takes one word per flag); "
                             "the first worker writes the instance's task document from it")
    adding.add_argument("--participant", default=None, help="default: worker.W")
    adding.add_argument("--image-reference", default=None, help="override the image record (with --image-digest, "
                                                                "--cli-build and a verifier layout)")
    adding.add_argument("--image-digest", default=None)
    adding.add_argument("--cli-build", default=None)
    layout = adding.add_mutually_exclusive_group()
    layout.add_argument("--verifier-layout", metavar="MARKER", default=None)
    layout.add_argument("--legacy-verifier-layout", action="store_true")
    adding.add_argument("--record", default=None, metavar="PATH",
                        help="development instances: a repository dossier path instead of the instance's own record")
    adding.add_argument("--checkout", default=None, help="the checkout --record is read from (a rebuild: the one a "
                                                         "worker bound to a repository record reads it from again)")
    adding.add_argument("--worker", default=None, metavar="DOC",
                        help="add this precomposed worker document (from compose-worker) instead of composing one")
    adding.add_argument("--template", default=None, metavar="T",
                        help="required (07U): the job template the worker is composed for, e.g. implementation-review/4; "
                             "naming a configured worker W with only --template rebuilds it in place for T from its own "
                             "recorded selections (network, image, layout, participant, account and record kept, the "
                             "record read again: a repository record from --checkout)")
    resources_arguments(adding, "the worker's ")
    removing = verbs.add_parser(
        "remove-worker", help="drop one worker from the instance's install-inputs.json and apply it with the "
                              "bootstrap repeat; refused while a live Run pins it; a stopped instance only",
        usage="%(prog)s W --instance I --request-id ID")
    removing.add_argument("worker_id", metavar="W")
    removing.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    command_errors.request_id(removing, required=True)
    checking = verbs.add_parser(
        "check", help="read-only preflight of a pool change: refuses runtime profile names already certified "
                      "under another digest and removed workers still pinned by a Job (W02W); with --instance, "
                      "also whether the installed pool is ready to schedule; safe while the stack is serving",
        usage="%(prog)s (--instance I | --inputs PATH)")
    checked = checking.add_mutually_exclusive_group(required=True)
    checked.add_argument("--inputs", help="the install-inputs document `bootstrap --inputs` would consume")
    checked.add_argument("--instance", metavar="I", help="the instance's instance.json: its installed pool")
    refreshing = verbs.add_parser(
        "refresh", help="re-derive the configured pool generation after a runtime upgrade or a model catalog "
                        "overlay edit (<instance>/config/model-catalog.json), so start activates it (05C)",
        usage="%(prog)s --instance I")
    refreshing.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    # 05J: the pool's worker temp-space size (disk-backed, executable TMPDIR).
    from baton_v12.worker_manager import temp_space
    sizing = verbs.add_parser(
        "set-temp-space",
        help="set the size of the disk-backed, executable TMPDIR every worker attempt gets (default "
             + str(temp_space.DEFAULT_BYTES) + " bytes = 20 GiB); it is reserved with each attempt's scheduler "
             "allocation, which waits while free space less live attempts' reservations is short; usage is "
             "polled (not a kernel quota) and an "
             "attempt that exceeds it is stopped and fails naming this command; "
             "takes effect at the next attempt, safe while the stack is serving",
        usage="%(prog)s --instance I --bytes N")
    sizing.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    sizing.add_argument("--bytes", required=True, type=int, metavar="N",
                        help="the temp space in bytes, from " + str(temp_space.MIN_BYTES) + " up")
    # 07Y: the instance's default verification (its installed task document).
    verifying = verbs.add_parser(
        "set-verification",
        help="print the instance's default verification command, or change it to CMD (one string split like a "
             "shell line); Jobs created afterwards use it, Jobs created earlier keep theirs; a change is applied "
             "with the bootstrap repeat, so a stopped instance only",
        usage="%(prog)s --instance I [CMD]")
    verifying.add_argument("verification", nargs="?", default=None, metavar="CMD",
                           help="the new default, e.g. 'sh tests/verify.sh'; omit it to print the current one")
    verifying.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    # 07V: the instance's implementation candidate cap (`pool_apply.CANDIDATE_CAP`).
    capping = verbs.add_parser(
        "set-candidate-cap",
        help="print the instance's implementation candidate (proposal) cap, or set it to SIZE bytes: every Job "
             "first scheduled afterwards (a parked Job when it is scheduled) declares it where it is larger than its "
             "template's own (1048576 for implementation-review/3, 104857600 for /4) and keeps it, for its "
             "replacement Runs too; workers are unchanged and serve every Job; a stopped instance only",
        usage="%(prog)s --instance I [SIZE]")
    capping.add_argument("size", nargs="?", default=None, type=int, metavar="SIZE",
                         help="the new cap in bytes, e.g. 209715200 (200 MiB); omit it to print the current one")
    capping.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    # 0A9: the instance's default provider-turn ceiling (`pool_apply.PROVIDER_TURN`).
    turning = verbs.add_parser(
        "set-provider-turn",
        help="print the instance's default provider-turn ceiling, or set it to SECONDS: every Run created afterwards "
             "without --provider-turn-seconds (or a control profile) takes it and records it; Runs created earlier "
             "keep theirs; each delivered credential must outlive it; safe while the stack is serving",
        usage="%(prog)s --instance I [SECONDS]")
    turning.add_argument("seconds", nargs="?", default=None, type=int, metavar="SECONDS",
                         help="the new default in seconds, e.g. 14400; omit it to print the current one")
    turning.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    # 084 (O6, O11): the instance's tier map (`pool_apply.tier_map_of`), one entry per command.
    tiering = verbs.add_parser(
        "set-tier",
        help="set, replace or remove one entry of the instance's tier map: for PROVIDER, the MODEL@LEVEL tier TIER "
             "runs and the identity the provider reports for it; any model@level is passed through as stated; "
             "with --instance alone print the map; a stopped instance only",
        usage="%(prog)s [PROVIDER TIER [MODEL@LEVEL] [--reported-identity ID] [--remove]] --instance I")
    tiering.add_argument("provider", nargs="?", default=None, metavar="PROVIDER", help="a provider id, e.g. claude")
    tiering.add_argument("tier", nargs="?", default=None, metavar="TIER",
                         help="a non-negative tier, e.g. 1")
    tiering.add_argument("pair", nargs="?", default=None, metavar="MODEL@LEVEL",
                         help="the model and reasoning level the tier runs, e.g. claude-opus-5-6@medium")
    tiering.add_argument("--reported-identity", default=None, metavar="ID",
                         help="the model name the provider reports for MODEL (normally MODEL itself)")
    tiering.add_argument("--remove", action="store_true", help="remove the entry PROVIDER TIER")
    tiering.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    # 099: one worker's CPU and memory caps (`pool_apply.set_resources`).
    resizing = verbs.add_parser(
        "set-resources",
        help="change one configured worker's CPU and memory caps (its ceiling: what a Job's phase may run with); "
             "recomposes it in place with every other selection kept and mints a new pool generation; attempts "
             "already admitted keep their caps; a stopped instance only",
        usage="%(prog)s W [--cpus N] [--memory SIZE] --instance I [--checkout C]")
    resizing.add_argument("worker_id", metavar="W", help="a configured worker's id")
    resources_arguments(resizing, "the new ")
    resizing.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    resizing.add_argument("--checkout", default=None, help="a worker bound to a repository record: the checkout its "
                                                           "record is read from again")
    # 097: the release's listed model choices (`pool_apply.show_models`), read-only.
    listing = verbs.add_parser(
        "models",
        help="list Baton's recommended model@level choices by provider, each with the pool set-tier that maps it "
             "(its tier a placeholder) and the tiers the instance's tier map already runs it at; a recommendation only: "
             "any model@level may be mapped, listed or not; read-only",
        usage="%(prog)s --instance I [--json]")
    listing.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
    listing.add_argument("--json", action="store_true", help="print one JSON document instead of text")
    from tools import worker_image_upgrade, pool_policy, worker_image_install
    pool_policy.arguments(verbs)
    worker_image_upgrade.arguments(verbs)
    # 04T: the worker images of the release this runtime came from.
    worker_image_install.arguments(verbs)
    composing = verbs.add_parser(
        VERB_COMPOSE,
        help="compose one worker document for an installed instance from "
             "this build's own runtime profile, policy, adapter and manifest "
             "vector plus ordinary operator configuration; writes one fresh "
             "file and changes nothing")
    composing.add_argument("--deployment", required=True,
                           help="the instance's deployment.json")
    composing.add_argument("--worker-id", required=True)
    composing.add_argument("--role", required=True,
                           choices=bootstrap.WORKER_ROLES)
    composing.add_argument("--participant", required=True)
    composing.add_argument("--image-reference", required=True,
                           help="the worker image as named to the engine, "
                                "e.g. baton-v12-worker:f34e1576")
    composing.add_argument("--image-digest", required=True,
                           help="its immutable digest, sha256:…")
    # THE FOUR PROVIDER OPERANDS ARE REQUIRED OF EVERY ROLE THAT HAS A
    # PROVIDER, and that rule is `composed`'s rather than the parser's: the
    # deterministic publication role has none and REFUSES them, so the parser
    # cannot demand them of every invocation. An ordinary role that omits one
    # is refused by name below, before anything is read or written.
    composing.add_argument("--cli-build", default=None,
                           help="the provider CLI build the image carries, "
                                "as the recipe pins it (every role but "
                                "publication)")
    composing.add_argument("--provider", default=None,
                           help="explicitly opt in to provider policy /2")
    composing.add_argument("--service-tier", default=None,
                           help="optional provider service tier, only where "
                                "the selected provider and CLI build realize "
                                "it; omitted means none is requested")
    composing.add_argument("--network", default=None,
                           help="the approved OCI network name (every role "
                                "but publication, which reaches none)")
    composing.add_argument("--credential-sources", default=None,
                           help="absolute path of the private credential "
                                "registry (every role but publication)")
    composing.add_argument("--credential", action="append", default=None,
                           metavar="SLOT=PROVIDER:REFERENCE",
                           help="one credential slot mapping, repeatable "
                                "(every role but publication)")
    composing.add_argument("--cpu-millis", type=int, default=2000, help="profile CPU ceiling in millicpus")
    composing.add_argument("--memory-bytes", type=int, default=4 * 1024**3, help="profile RAM ceiling in bytes; not RAM plus swap")
    composing.add_argument("--workspace-group", required=True, type=int,
                           help="the provisioned workspace group id")
    composing.add_argument("--task-document", required=True,
                           help="absolute path of the installed task document "
                                "this worker is sealed over")
    composing.add_argument("--record", required=True, metavar="PATH",
                           help="the repository-relative dossier path this "
                                "instance's Runs are bound to (the Job's "
                                "durable record); its FINDING.md and PLAN.md "
                                "are digested from the checkout")
    composing.add_argument("--checkout", default=None,
                           help="the repository checkout the record is read "
                                "from; omitted, the one this command runs "
                                "from, and refused when there is none")
    composing.add_argument("--work-id", default=None,
                           help="the Job this worker serves; omitted, the "
                                "instance's own Job")
    composing.add_argument("--template", default=None,
                           metavar="T",
                           help="required (07U): the job template this "
                                "worker is composed for, e.g. "
                                "implementation-review/4 or its exact version "
                                "(a publication worker: "
                                + templates.short_name(PUBLICATION_TEMPLATE) + ", the recovery "
                                "template its lane serves); its role declaration "
                                "binds the role-instructions identity and, "
                                "for a handoff-capable template, the "
                                "declared outputs (W385331). There is no "
                                "default; a version this build does not "
                                "carry is refused")
    composing.add_argument("--no-inherit-policy-selection", action="store_true",
                           help="do not carry over the execution-policy selection and policy of the worker "
                                "this deployment already configures under --worker-id")
    composing.add_argument("--into", required=True,
                           help="the fresh file to write the worker document "
                                "to; an existing entry is refused")
    topology = composing.add_mutually_exclusive_group()
    topology.add_argument("--verifier-layout", metavar="MARKER", default=None,
                          help="the worker/verifier-layout-marker.json the "
                               "selected image's recipe copied to /opt/baton, "
                               "from the checkout the image was built from; "
                               "the deployment then selects the trusted "
                               "verifier layout (W325695). One of this and "
                               "--legacy-verifier-layout is required: an "
                               "image that declares a marker refuses before "
                               "the provider when no selection is delivered")
    topology.add_argument("--legacy-verifier-layout", action="store_true",
                          help="the selected image was built before the "
                               "marker existed and declares no verifier "
                               "topology; the deployment stays explicitly "
                               "legacy")
    composing.add_argument("--admit", action="store_true",
                           help="also admit it into the instance's pool "
                                "(needs the nominated source to exist)")
    return parser


def main(argv=None, *, stream=None, runner=None):
    # Resolved per call, so a caller's redirected stdout (the installed
    # dispatcher's receipt capture, 035) sees what a verb prints.
    stream = sys.stdout if stream is None else stream
    from baton_v12.worker_manager import temp_space
    from tools import worker_image_upgrade, pool_policy, worker_image_install
    words = sys.argv[1:] if argv is None else list(argv)
    verb, removed = removed_in(words)
    taken = None if removed else command_line().parse_args(argv)
    try:
        if removed:
            raise removed_choice(verb, words, removed)
        if taken.verb == "policy-identity":
            print(worker_image_upgrade.file_identity(read_configuration(taken.deployment)), file=stream)
            return 0
        if taken.verb == "refresh":
            return refresh(taken.instance, stream=stream)
        if taken.verb == "check":
            from tools import pool_apply
            if taken.instance:
                return pool_apply.check_instance(taken.instance, stream=stream)
            return check(taken.inputs, stream=stream)
        if taken.verb in (VERB, "remove-worker"):
            from tools import pool_apply
            # 07U: an unset --template is no operand, so a request receipt written before the option existed still
            # replays; 099: nor unset --cpus / --memory; 09Y: nor the removed model flags (refused above).
            selection = {name: value for name, value in sorted(vars(taken).items())
                         if name not in ("request_id", "instance")
                         and not (name in ("template", "cpus", "memory") and value is None)}
            if taken.verb == VERB:
                perform = lambda said: pool_apply.add_worker(taken.instance, taken.worker_id, taken, stream=said,
                                                             runner=runner)
            else:
                perform = lambda said: pool_apply.remove_worker(taken.instance, taken.worker_id, stream=said,
                                                                runner=runner)
            return pool_apply.requested(taken.instance, taken.request_id, selection, perform, stream)
        if taken.verb == "set-temp-space":
            from tools import pool_apply
            from baton_v12.worker_manager import temp_space
            installed = pool_apply.Instance(taken.instance)
            from baton_v12.contracts import ContractRefusal
            from tools import instance as instance_layout
            import shlex
            places = instance_layout.layout(str(installed.destination))
            command = shlex.join([places["command"], "pool", "set-temp-space",
                                  "--instance", places["instance"], "--bytes"])
            try:
                place = temp_space.write_setting(str(installed.destination), taken.bytes, command)
            except ContractRefusal as refused:
                raise PoolRefusal(str(refused) + ". Nothing was changed.") from refused
            print("temp-space " + str(taken.bytes) + " bytes for every worker attempt from the next one ("
                  + place + ")", file=stream)
            return 0
        if taken.verb == "set-verification":
            from tools import pool_apply
            if taken.verification is None:
                return pool_apply.show_verification(taken.instance, stream=stream)
            return pool_apply.set_verification(taken.instance, taken.verification, stream=stream, runner=runner)
        if taken.verb == "set-candidate-cap":
            from tools import pool_apply
            if taken.size is None:
                return pool_apply.show_candidate_cap(taken.instance, stream=stream)
            return pool_apply.set_candidate_cap(taken.instance, taken.size, stream=stream)
        if taken.verb == "set-provider-turn":
            from tools import pool_apply
            if taken.seconds is None:
                return pool_apply.show_provider_turn(taken.instance, stream=stream)
            return pool_apply.set_provider_turn(taken.instance, taken.seconds, stream=stream)
        if taken.verb == "set-tier":
            from tools import pool_apply
            if (taken.provider, taken.tier, taken.pair, taken.reported_identity, taken.remove) == (None,) * 4 + (False,):
                return pool_apply.show_tier_map(taken.instance, stream=stream)
            return pool_apply.set_tier(taken.instance, taken.provider, taken.tier, taken.pair, taken.reported_identity,
                                       remove=taken.remove, stream=stream)
        if taken.verb == "models":
            from tools import pool_apply
            return pool_apply.show_models(taken.instance, as_json=taken.json, stream=stream)
        if taken.verb == "set-resources":
            from tools import pool_apply
            return pool_apply.set_resources(taken.instance, taken.worker_id, taken.cpus, taken.memory,
                                            taken.checkout, stream=stream, runner=runner)
        if taken.verb == "transition-policy":
            return pool_policy.run(taken, stream)
        if taken.verb == "upgrade-image":
            return worker_image_upgrade.run(taken, stream)
        if taken.verb == worker_image_install.VERB:
            return worker_image_install.run_command(taken, stream)
        if taken.verb == VERB_COMPOSE \
                and taken.role != bootstrap.PUBLICATION_ROLE:
            absent = [flag for flag, value in (
                ("--cli-build", taken.cli_build), ("--network", taken.network),
                ("--credential-sources", taken.credential_sources),
                ("--credential", taken.credential)) if not value]
            if absent:
                raise PoolRefusal(
                    "a " + taken.role + " worker names "
                    + ", ".join(absent) + "; only the deterministic "
                    "publication role has no provider to name them for. "
                    "Nothing was changed.")
        if taken.verb == VERB_COMPOSE:
            compose(taken.deployment, into=taken.into, stream=stream,
                    admit_into_pool=taken.admit, worker_id=taken.worker_id,
                    role=taken.role, participant=taken.participant,
                    image_reference=taken.image_reference,
                    image_digest=taken.image_digest,
                    provider_selection=(dict({"provider": taken.provider, "cli_build": taken.cli_build},
                        **({} if taken.service_tier is None else {"service_tier": taken.service_tier}))
                        if any(value is not None for value in (taken.provider, taken.service_tier)) else None),
                    resource_bounds={"cpu_millis": taken.cpu_millis, "memory_bytes": taken.memory_bytes},
                    cli_build=taken.cli_build, network=taken.network,
                    credential_sources=taken.credential_sources,
                    credentials=taken.credential,
                    workspace_group=taken.workspace_group,
                    task_document=taken.task_document,
                    record_path=taken.record, checkout=taken.checkout,
                    work_id=taken.work_id, template_version=taken.template,
                    verifier_layout=(
                        None if taken.verifier_layout is None else
                        _read(taken.verifier_layout, _MAX_MARKER_BYTES,
                              "the selected image's verifier-layout marker")),
                    legacy_layout=taken.legacy_verifier_layout,
                    **({"inherit_policy_selection": False} if taken.no_inherit_policy_selection
                       and taken.role != bootstrap.PUBLICATION_ROLE else {}))
            return 0
        raise AssertionError(taken.verb)
    except (PoolRefusal, command_errors.CommandRefusal) as refusal:
        missing = getattr(refusal, "missing", None)
        if missing and not getattr(refusal, "exits", None):
            # 06D: this same command, in the owner's own spelling, naming what it lacks.
            adding = taken.verb == VERB
            flag = {"provider": ("--account", "<account>") if adding else ("--provider", "<provider>"),
                    "template": ("--template", "<template>")}
            command, fill = template(["pool", *(sys.argv[1:] if argv is None else argv)],
                                     [word for one in missing for word in flag[one]])
            refusal.exits = [{"label": "complete", "command": command, "fill": fill,
                              "text": "the same command naming " + " and ".join(flag[one][0] for one in missing)}]
        command_errors.diagnostic("refused: " + str(refusal), file=stream)
        # 06D: the commands a refusal carries as data, each whole on its own line.
        for line in command_errors.exit_lines(refusal):
            print(line, file=sys.stderr if command_errors.active() else stream)
        return 2


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main())
