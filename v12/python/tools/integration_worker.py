"""W110774: the deployment's production integration runtime port.

`work/records/2026/09/finding-v12-standalone-multi-job-pipeline/findings/
finding-standalone-stage-composition/findings/finding-integration-runtime-port/`
and its approved `HANDOFF-CONTRACT-2026-09-08.md`.

WHAT WAS MISSING, IN ONE SENTENCE. `execution.integrate_next` types a
deployment's runtime port and calls `port.run(delivery, assignment)`; the only
implementations in this tree were focused-test fixtures, so
`stage_execution.Integration.run` refused every integration stage for want of
one. This is that port, and it is a COMPOSER: every act it performs belongs to
an accepted operation of the Worker Manager, the integration coordinator, the
OCI boundary or the evidence-bundle producer, and what this module adds is the
order they go in and the configuration they are given.

WHAT IT IS NOT. It decides nothing about an integration's outcome. It writes no
result, records no Authority receipt, releases no lease, repairs no target byte
and reads no candidate. It cannot: the result is written by the container's own
workload over the delivery's namespaces, and everything after that belongs to
`settle_observed`, `continue_accepted` and the coordinator. A port that could
declare success from a process status would be the success-reporting stub this
record's finding forbids by name.

THE THREE VERBS, AND WHY THEY ARE THREE. `prepare` records and activates the
manager attempt through its own public owners, BEFORE admission asks for a
runtime -- `integrate_next` requires an attempt whose runtime is `not-started`,
and preparing it inside `run` would be too late by one call. `run` is the
accepted port seam and the only one that starts anything. `refresh` observes an
existing runtime through `reconcile_start` and starts nothing, mints no
credential and infers no quiescence. `observed` is read-only status and is not
a fourth act: it performs none of the three.

THE LIVE MARKER IS BOOKKEEPING AND NEVER AUTHORITY. `run` remembers the exact
assignment and delivery root it started, so an assembly can tell a NORMAL later
tick of this same execution -- which may continue -- from a reconstructed
serving incarnation, which may not. It lives in memory, so a restart loses it
by construction; an uncertain runtime drops it; and nothing anywhere reads it
in place of the coordinator's own live grant or the manager's own runtime axis.
"""

import os
import json

from baton_v12.contracts import ContractRefusal
from baton_v12.contracts.errors import name_value, refuse_schema as _refuse
from baton_v12.exits import attach, exit as _exit, refusal as _refusal
from baton_v12.integration import oci_delivery, runtime
from baton_v12.worker_manager import boundaries, launch as launch_module
from baton_v12.worker_manager import source_boundary
from baton_v12.worker_manager.attempts import (activate_assignment,
                                               record_attempt,
                                               request_runtime_start)
from baton_v12.worker_manager.offers import claimed_offers_for
from baton_v12.worker_manager.manifests import check_manifest_structure
from baton_v12.worker_manager.workspaces import (assignment_workspace,
                                                 compose_input_root)
from baton_v12.worker_manager.oci import ENGINES, OciAdapter
from tools import user_credentials

from . import integration_bundle

__all__ = ["INTEGRATION_STAGE_KIND", "IntegrationRuntimePort", "LAUNCH_ROLE",
           "PreparationExecution", "PreparationAdmission",
           "ManagedPreparation", "ChildAcceptance",
           "CAUSAL_COMMANDS",
           "preparation_identities", "preparation_operands",
           "preparation_child_work",
           "authority_port", "manager_session"]


# THE ROLE THIS DEPLOYMENT LAUNCHES ITS INTEGRATOR UNDER, and the stage kind
# the scheduler names it by. They are deliberately DIFFERENT words and both are
# fixed here rather than configured: the workload refuses a container launched
# under any role but `integrator` -- it is the one role that integrates a
# canonical target -- while the scheduler's stage kind is `integration`. A
# deployment that could spell either differently is one whose container and
# whose scheduler disagree about what is running.
LAUNCH_ROLE = "integrator"
INTEGRATION_STAGE_KIND = "integration"

# THE SLOT THE SELECTED WORKLOAD ASKS FOR, and it is the image's request rather
# than this module's choice: `claude_agent.CREDENTIAL_SLOT` is `claude`, linked
# from the provider's own credential path to `/run/baton/credentials/claude`.
# The port cannot import that module -- it is the container's, not the
# manager's -- so the name is stated here and a resolution that does not carry
# it is refused before anything is composed. Review 2026-09-08T02:29:59Z [P1]:
# an unavailable credential reached a real engine start, because this operand
# defaulted to `None` and was passed through untouched.
REQUIRED_CREDENTIAL_SLOT = "claude"

# THE ONE RUNTIME STATE THAT MEANS NO START WAS EVER REQUESTED, spelled here
# rather than imported from `execution`, whose own constant is about which
# state a PORT may be asked in.
UNSTARTED = "not-started"

# WHAT `record_attempt` NEEDS BEYOND THE CERTIFIED IDENTITY.
IDENTITY_MEMBERS = ("image_digest", "profile_digest", "policy_digest",
                    "adapter_digest")


def _denied(message):
    raise ContractRefusal("policy", "denied", message)


def _directory(place, what):
    """One absolute path this deployment already provisioned."""
    held = boundaries.text(place, what)
    if not os.path.isabs(held) or os.path.normpath(held) != held:
        _refuse(f"{what} is not one exact absolute path", code="path")
    if not os.path.isdir(held) or os.path.islink(held):
        _refuse(f"{what} is not a directory this deployment provisioned",
                category="refused", code="precondition")
    return held


def _ending_refuse(message, attempt_id, *, step=None, exits=None, category="integrity", code="schema"):
    from baton_v12.worker_manager.integration_retirement import _remediation_exits, remediation
    raise _refusal(category, code, message + (remediation(attempt_id) if step is None else step),
                   _remediation_exits(attempt_id) if step is None else exits or [])


def _refuse_with(message, exits):
    """05L-D round 3: a reconciler refusal. Its commands are DATA (`exits`); its prose names none."""
    raise _refusal("refused", "precondition", message, exits)


# 05L-D, OWNER RULING 2026-12-17: DOCKER IS THE SOURCE OF TRUTH.
#
# Whether an integration container exists is what the configured engine answers
# when asked by the container's journalled NAME. Baton keeps no second belief
# about it. The name is derived from the start operation and journalled, with
# the manager incarnation submitting the start, before any create is sent. Once
# that submission is over, ONE reconciler (`IntegrationRuntimePort.reconcile_start`)
# asks `docker inspect NAME` and acts on the answer:
#
#   absent           nothing started: recorded, and the attempt is ended
#   ours, created    removed by its id, then as absent
#   ours, running    attached (and continued: a complete later result is accepted)
#   ours, exited     attached as stopped; the ordinary ending follows
#   foreign labels   an owner item; never touched
#
# THE SUBMITTER IS THE MANAGER, and the instance lock admits one live manager
# per instance. So a start journalled by any other incarnation is a start whose
# submitter is gone; only this incarnation, while it is inside the submission,
# is not reconciled yet (it records its own return). A cancellation is fenced
# at the Authority, then journalled, then removes the container (`rm --force`)
# and reconciles. Nothing here records `uncertain`, asks which daemon answers,
# or creates a placeholder.
#
# Round 3, THE ID RULE: A NAME FINDS A CONTAINER; ITS ID IS WHAT IS ACTED ON.
# The one ownership check (`_named_container`) is asked by the journalled name
# and answers the container's id. Every later operation on that container (its
# log, its removal, the inspection after the removal) names that id and never
# the name again, so a container that takes the name afterwards is not the one
# acted on. A removal reports `removed` only when this command removed the
# container; Docker's "no such container" for the id is reported as `absent`.

# The starts this process is inside a submission of (`_run`), by operation id.
_SUBMITTING = set()


def _submitter():
    """This manager incarnation as a launch record names its submitter: pid, start instant, boot and pid namespace."""
    from tools import stack, stage_execution
    return dict(stage_execution._issuing_domain() or {}, pid=os.getpid(), started=stack._proc(os.getpid())[1])


def submitter_state(record, start):
    """`unknown` or `gone`: is the incarnation that submitted this start still submitting it?

    Round 2 (owner ruling): the instance lock already guarantees one live
    manager per instance, and the reconciler runs only under that lock. So a
    launch record whose submitter is not THIS incarnation (another pid, start
    instant, boot or pid namespace, or no submitter at all) is GONE: no other
    process is asked about. `unknown` is this incarnation while it is still
    inside the submission (`_SUBMITTING`), whose own call records the return;
    the same incarnation after its submission ended is gone as well.
    """
    submitter = record.get("submitter") if type(record) is dict else None
    return "unknown" if start in _SUBMITTING and submitter == _submitter() else "gone"


def _own_labels(labels, expected):
    """Whether a container's `baton.v12.*` labels are exactly this attempt's (an image may add others)."""
    from baton_v12.worker_manager import oci
    held = {key: value for key, value in labels.items() if key.startswith(oci.LABEL_PREFIX)}
    return held == dict(oci._label_pairs(expected))


def with_exits(refused, jobs, attempt_id, kept):
    """05R: THE SAME REFUSAL, NAMING ITS EXIT. `kept` says what stays held
    until then; the exit is one sentence of its own -- the complete command,
    naming the instance `jobs` belongs to, or the plain statement that no
    supported command exists (`temp_space_ledger.integration_exits`) -- and
    travels beside the message as `exits`, so no reader takes it out of the
    prose."""
    from baton_v12.job_manager import temp_space_ledger
    exits = temp_space_ledger.integration_exits(jobs, attempt_id)
    # Round 8: THE ENDING IS ADDED TO WHAT THE REFUSAL ALREADY CARRIES (the gate's `fix`), never put in its place.
    return ContractRefusal(refused.category, refused.code, refused.message.rstrip(". ") + ". " + kept + " "
                           + temp_space_ledger.integration_exit_said(exits), exits=[*(getattr(refused, "exits", None) or ()), *exits])


def _denied_over(control, attempt_id, said):
    """05R round 8: THE ONE DENIAL OVER AN EXECUTION WHOSE START OR PREPARATION
    THE WORKER MANAGER RECORDED AS FAILED. Whichever admission meets the
    record -- the first, a replay, one after a restart, with or without a
    runtime identity on it -- the denial carries the remedy the record holds
    (`single_worker.recorded_remedy`: its `none` or `fix` exit), so the same
    exits are said every time. 06M: `said` is the denial's sentence, or a
    refusal some owner raised over the record (a failed-start cleanup that
    cannot proceed), which is raised as it is, with the record's exits."""
    from baton_v12.worker_manager import attempt_preparation_failure_of, attempt_start_failure_of
    from . import single_worker
    started = attempt_start_failure_of(control, attempt_id)
    raise single_worker.recorded_remedy(said if isinstance(said, ContractRefusal) else ContractRefusal("policy", "denied", said),
                                        started if started is not None else attempt_preparation_failure_of(control, attempt_id))


def rerun_said(jobs, run_id, attempt_id, why):
    """05R round 3 (G3): HOW THE OWNER RUNS A JOB AGAIN after one of its
    integration attempts ended for good, as one sentence: the complete
    installed command (`job replace-run`, naming the Job, the instance, the
    ended Run and a request id derived from the attempt, so a paste replays),
    or plainly why no command can be printed. Round 4 (G3a): the sentence is
    SAID FROM the structured exit (`temp_space_ledger.rerun_exits`), which is
    what a refusal carries; nothing reads the command back out of this."""
    from baton_v12.job_manager import temp_space_ledger
    return temp_space_ledger.rerun_exit_said(temp_space_ledger.rerun_exits(jobs, run_id, attempt_id, why))


def preparation_ended(jobs, orchestration_id, run_id, attempt_id):
    """05R round 4 (G3b): THE ONE REFUSAL OF A PREPARATION THAT ENDED ON ITS
    TEMP SPACE, whichever pass raises it: the settlement that ended it, and
    every later pass that finds its failure already on record (a settlement
    interrupted after the account was written). The Job's re-run is carried
    as `exits` (argv) and said in the message, derived from the records
    alone, so the first pass and a replay emit the same exit."""
    from baton_v12.job_manager import temp_space_ledger
    exits = temp_space_ledger.rerun_exits(jobs, run_id, attempt_id)
    return temp_space_ledger.refused(
        "policy", "denied",
        f"the managed preparation for {name_value(orchestration_id)} ended on a terminal temp-space (capacity) "
        f"failure; that execution is ended and the parent has settled exceptionally. "
        + temp_space_ledger.rerun_exit_said(exits), exits)


class IntegrationRuntimePort:
    """The one runtime port `integrate_next` and `admit_accepted` accept.

    EVERY OPERAND IS RESOLVED BY THE DEPLOYMENT AND NONE IS INFERRED. There is
    no ambient identity here, no host path derived from the assignment's opaque
    target id, and no engine, image or group chosen from a profile word: a
    caller that has not resolved something cannot construct this, which is the
    difference between a composition and a lookup.
    """

    def __init__(self, *, coordinator, manager, jobs, authority,
                 assignment_port, profile, checkpoint_profile, object_runner,
                 line_id, proposal_id, canonical_target_id, canonical_target,
                 delivery_home, instructions,
                 identity, adapter_name, toolchain_digest, input_manifest,
                 engine, engine_run, workspace_storage, workspace_group,
                 capacity,
                 bundle_home, launch_home, launch_session, launch_contract,
                 network, credential_resolution, credential_home,
                 credential_provider, retention_policy_digest, execution_context=None):
        for owner, name in ((coordinator, "the integration coordinator store"),
                            (manager, "the Worker Manager store"),
                            (jobs, "the Job store")):
            boundaries.capability(getattr(owner, "_connection", None), name)
        for verb in ("proposal", "policy_generation"):
            boundaries.capability(getattr(authority, verb, None),
                                  f"the Authority's {verb}")
        # THE ASSIGNMENT PORT'S OWN SURFACE, named as `activate_assignment`
        # uses it: the participant it acts for and the live assignment it
        # reads. A port that cannot answer both cannot bind an attempt to its
        # own claim, which is the whole of what preparation is for.
        boundaries.capability(getattr(assignment_port, "assignment_of", None),
                              "the assignment port's assignment_of")
        boundaries.text(getattr(assignment_port, "participant", None),
                        "the assignment port's participant")
        for method in ("freeze", "validate"):
            boundaries.capability(getattr(checkpoint_profile, method, None),
                                  f"the checkpoint profile's {method}")
        boundaries.capability(object_runner, "the read-only object runner") \
            if not hasattr(object_runner, "read") else None
        # THE PROFILE IS THE COORDINATOR'S OWN, taken through its owner so a
        # deployment cannot hand this a mapping that merely looks like one.
        self._profile = runtime.integration_profile(**{
            member: profile[member] for member in
            ("profile_kind", "profile_version", "integrator_participant",
             "instructions_digest")})
        boundaries.identity(line_id, "an accepted development line id")
        boundaries.identity(proposal_id, "an Authority proposal id")
        if type(instructions) is not bytes or not instructions:
            _refuse("the integrator's instruction bytes are a non-empty "
                    "byte string this deployment configured")
        if type(identity) is not dict \
                or sorted(identity) != sorted(IDENTITY_MEMBERS):
            _refuse(f"a runtime identity carries exactly {IDENTITY_MEMBERS}")
        for member in IDENTITY_MEMBERS:
            boundaries.text(identity[member], f"the runtime {member}")
        if engine not in ENGINES:
            _denied(f"engine {name_value(engine)} is not one this manager "
                    f"drives ({', '.join(sorted(ENGINES))})")
        boundaries.capability(engine_run, "the engine's run capability")
        # THE CONFIGURED WORKSPACE STORAGE, not a pair of paths. The two
        # assignment roots are ALLOCATED per attempt by their own owner, and
        # they carry the provenance `compose_source_boundary` requires: a
        # deployment that named two directories itself would be handing this
        # module roots nothing had proved were one assignment's.
        self._storage = _directory(workspace_storage,
                                   "the configured workspace storage")
        # THE CONFIGURED TARGET IS AN IDENTITY AND A DIRECTORY, BOTH GIVEN.
        # Review 2026-09-08T02:07:47Z [P1]: this held only the directory and
        # took the identity to bind it under from the assignment, so a valid
        # grant over target B rebound this deployment's directory for target A
        # and every lower check agreed -- because they compare against the
        # target this port had just constructed out of the assignment itself.
        # A boundary cannot detect a cross-wire it was told about.
        self._target_id = boundaries.identity(canonical_target_id,
                                              "the configured canonical "
                                              "target id")
        self._target_place = _directory(canonical_target,
                                        "the canonical target")
        # AND THE DELIVERY HOME IS CONFIGURATION TOO, so observation after a
        # restart does not depend on this process having started anything.
        self._delivery_home = _directory(delivery_home,
                                         "the integration delivery home")
        self._bundle_home = _directory(bundle_home, "the bundle home")
        self._launch_home = _directory(launch_home, "the launch home")
        self.coordinator, self.manager = coordinator, manager
        self.jobs, self.authority = jobs, authority
        self.assignment_port = assignment_port
        self.checkpoint_profile = checkpoint_profile
        self.object_runner = object_runner
        self.line_id, self.proposal_id = line_id, proposal_id
        self.instructions = instructions
        self.identity = dict(identity)
        self.adapter_name = boundaries.text(adapter_name, "the adapter name")
        # THE RETAINED INPUT MANIFEST this deployment claimed the attempt
        # against. The integrator reads its own assignment from the fixed
        # namespace, but the ordinary input root is still what the bundle's
        # read-only bind LANDS in -- `source_mountpoint` is a directory inside
        # it -- so the root is composed rather than skipped.
        if type(input_manifest) is not dict:
            _refuse("the retained input manifest is this deployment's own "
                    "published document")
        for member in ("manifest_digest", "assignment_contract",
                       "policy_digest", "runtime_profile_digest"):
            boundaries.text(input_manifest.get(member),
                            f"the input manifest's {member}")
        self._input_manifest = input_manifest
        self.toolchain_digest = boundaries.text(toolchain_digest,
                                                "the toolchain digest")
        self.engine, self.engine_run = engine, engine_run
        self.workspace_group = workspace_group
        self.capacity = capacity
        self.launch_session = boundaries.text(launch_session,
                                              "the launch session")
        self.launch_contract = boundaries.text(launch_contract,
                                               "the launch contract")
        # THE ENGINE NETWORK IS A DEPLOYMENT DECISION and the adapter requires
        # one; a port that defaulted it would be choosing an integrator's
        # network reachability on the deployment's behalf.
        self.network = boundaries.text(network, "the engine network")
        # THE CREDENTIAL CONFIGURATION IS REQUIRED, NOT OPTIONAL. The selected
        # entry runs a provider that reads a bearer from its slot, so a
        # deployment that has not resolved one has not configured this port --
        # and finding that out at the engine is finding it out too late.
        for one in ("materialize",):
            boundaries.capability(getattr(credential_home, one, None),
                                  f"the credential home's {one}")
        boundaries.capability(credential_provider,
                              "the configured credential provider")
        if type(credential_resolution) not in (tuple, list) \
                or not credential_resolution:
            _refuse("the credential resolution is this deployment's own "
                    "resolved delivery for the slots it authorizes")
        held = [one.get("slot") if type(one) is dict else None
                for one in credential_resolution]
        if REQUIRED_CREDENTIAL_SLOT not in held:
            _denied(f"the selected integrator reads its bearer from slot "
                    f"{name_value(REQUIRED_CREDENTIAL_SLOT)} and this "
                    f"deployment's credential resolution carries "
                    f"{name_value(sorted(one for one in held if one))}")
        self.credential_resolution = tuple(credential_resolution)
        self.credential_home = credential_home
        self.credential_provider = credential_provider
        self.retention_policy_digest = boundaries.text(retention_policy_digest, "the integration retention policy")
        # THE LIVE MARKER, and it is deliberately in-memory only.
        self._live = {}
        # AND THE PREPARED CREDENTIAL DELIVERIES, one per attempt this
        # execution prepared. In memory for the same reason: a delivery a
        # later incarnation did not mint is an orphan its own preparation
        # discards, not a capability it inherits.
        self._credentials = {}
        # W156162: THE NARROW READER THIS PORT COMPOSES ITS LAUNCH THROUGH, and
        # the Job binding each prepared attempt carries. The reader is the same
        # one-question closure the single-worker factory injects -- it answers a
        # Job's execution context and nothing else -- and it is OPTIONAL because
        # a deployment with no Job owner composes exactly the `/1` document it
        # always did. What it may not do is be configured and then quietly
        # produce a `/1`: an integrator whose Job configured a ceiling and whose
        # container was told nothing would run under a default nobody chose.
        if execution_context is not None:
            boundaries.capability(execution_context,
                                  "the Job execution context reader")
        self._execution_context = execution_context
        self._jobs_bound = {}

    # -- preparation, before admission asks for anything --------------------

    def prepare(self, stage, job):
        """Record and activate this integration stage's manager attempt.

        WHY IT CANNOT LIVE INSIDE `run`. `integrate_next` proves the attempt's
        runtime is `not-started` BEFORE it materializes a delivery or calls the
        port, and `prior_runtime_witness` refuses an attempt that was never
        recorded -- so an attempt prepared inside `run` would be prepared one
        call after the proof that needs it. `StageExecution.launch` sends
        integration straight to `Integration.run`, bypassing the ordinary
        worker path where this happens, which is why the assembly calls this
        explicitly and why it is the port that owns it: these are the same
        configured digests the runtime is started with.

        IT STARTS NOTHING. `record_attempt` and `activate_assignment` are the
        manager's own public owners; no runtime, credential, delivery or
        coordinator act is reached from here, and a replay of an identical
        preparation is the owners' own effectively-once answer.
        """
        attempt_id = boundaries.identity(stage.get("attempt_id"),
                                         "the integration stage's attempt id")
        if stage.get("kind") != INTEGRATION_STAGE_KIND:
            _refuse(f"stage {name_value(stage.get('stage_id'))} is "
                    f"{name_value(stage.get('kind'))} and this port prepares "
                    f"only {name_value(INTEGRATION_STAGE_KIND)} stages",
                    category="refused", code="precondition")
        # THE JOB IS COMPARED, NOT TRUSTED. A stage handed here with another
        # Job's identity would prepare this deployment's attempt against
        # somebody else's work.
        if job is not None and job.get("job_id") is not None \
                and stage.get("job_id") is not None \
                and job["job_id"] != stage["job_id"]:
            _refuse(f"stage {name_value(stage.get('stage_id'))} belongs to Job "
                    f"{name_value(stage.get('job_id'))} and was prepared with "
                    f"{name_value(job.get('job_id'))}",
                    category="refused", code="precondition")
        found = claimed_offers_for(self.manager, attempt_id)
        if len(found) != 1:
            _refuse(f"attempt {name_value(attempt_id)} has {len(found)} "
                    f"claimed offers; exactly one is what an activation binds",
                    category="refused", code="precondition")
        row = found[0]
        # NO ORDINARY INPUT MANIFEST, and that is the contract rather than an
        # omission. An ordinary worker reads its assignment from a composed
        # `/input` root carrying `input.json`; this integrator reads its
        # assignment from the fixed assignment namespace and its evidence from
        # the typed bundle bound at `/input/source`, and it never opens an
        # ordinary protocol document. Recording an input digest here would
        # oblige every start to expose a root nothing in this image reads --
        # `request_runtime_start` derives that requirement from the attempt
        # itself, which is exactly why it is decided here and once.
        record_attempt(self.manager, attempt_id=attempt_id,
                       adapter_name=self.adapter_name,
                       adapter_digest=self.identity["adapter_digest"],
                       profile_digest=self.identity["profile_digest"],
                       input_digest=self._input_manifest["manifest_digest"],
                       policy_digest=self.identity["policy_digest"],
                       image_digest=self.identity["image_digest"],
                       toolchain_digest=self.toolchain_digest)
        expect = {"work_ref": {"authority_uuid": row["authority_uuid"],
                               "work_id": row["work_id"]},
                  "participant": row["participant"],
                  "generation": row["claim_generation"]}
        activate_assignment(self.manager, self.assignment_port,
                            attempt_id=attempt_id, expect=expect)
        # THE INPUT ROOT IS COMPOSED AFTER THE CLAIM COMMITS, which is the
        # order §7.0 fixes: `input.json` is the pre-claim evidence and
        # `assignment.json` carries the live identity the claim just bound.
        # The bundle's own bind lands on `source_mountpoint` inside it.
        # W270664 F2: THE GOVERNING JOURNAL IS NAMED AT THE CALL. Allocation is now
        # excluded against a live cleanup, removal or custody hold over these roots, and
        # `self.manager` is the store that has authority over `self._storage` -- said here
        # rather than inferred from whichever store minted the group.
        roots = assignment_workspace(self.workspace_group, self._storage,
                                     attempt_id, control=self.manager)
        # THE MOUNTPOINT FIRST, THEN THE IMMUTABLE COMPOSITION, which is the
        # order a deployment must use: `compose_input_root` seals the root,
        # and a frozen input root cannot grow the directory the bundle's bind
        # has to land on afterwards.
        source_boundary.source_mountpoint(roots["inputs"])
        if not os.path.exists(os.path.join(roots["inputs"], "input.json")):
            compose_input_root(
                roots["inputs"], self._input_manifest,
                self._assignment_manifest(row, attempt_id),
                assignment=dict(expect), runtime_attempt_id=attempt_id)
        # AND THE CREDENTIAL IS MINTED HERE, BEFORE ADMISSION TAKES A LEASE.
        # Review 2026-09-08T02:53:32Z [P1]: materializing it inside `run` put
        # the one FALLIBLE EXTERNAL dependency in this whole composition --
        # somebody else's secret source -- after the coordinator had already
        # granted a lease and published a delivery. A provider that refused
        # there left the entry leased with the runtime `not-started`.
        #
        # WHAT THIS ORDERING DOES AND DOES NOT ESTABLISH, precisely. It means a
        # failed preparation creates NO PREDECESSOR at all: no lease, no
        # delivery, no requested start. It does NOT mean a `not-started`
        # attempt satisfies some already-leased predecessor's quiescence gate
        # -- that gate is about a runtime that WAS started, and nothing here
        # answers it.
        # AND THE JOB THIS ATTEMPT SERVES, retained beside the credential and
        # for the same reason: `run` is handed a delivery and an assignment,
        # neither of which names a Job, and the stage that does is here. Only
        # the IDENTITY is kept -- the configuration itself is re-resolved
        # through the Job's own owner at the launch, so a document is never
        # composed from a remembered answer. Job 0A9: the credential is
        # delivered for the Job's own provider-turn ceiling (`RunCeiling`, read
        # through its Job owner when a delivery needs it); with no Job, none,
        # and a brokered or dedicated delivery refuses.
        if stage.get("job_id") is not None:
            self._jobs_bound[attempt_id] = stage["job_id"]
        ceiling = None if stage.get("job_id") is None else user_credentials.RunCeiling.of_run(self.jobs, stage["job_id"])
        try:
            self._credentials[attempt_id] = self._materialized(attempt_id, ceiling)
        except user_credentials.TooShortForTurn as short:
            # The Run's ceiling outlives any token the provider issues: its exits, as data (`too_short_refusal`).
            from tools import account_identities
            raise account_identities.too_short_refusal(self.jobs, stage.get("job_id"), short) from None
        return {"attempt_id": attempt_id, "assignment": expect,
                "inputs": roots["inputs"]}

    def _materialized(self, attempt_id, ceiling):
        """This attempt's private credential delivery, through its owner.

        THE ELIGIBILITY IS PROVED, NOT ASSUMED. Review 2026-09-08T02:29:59Z
        [P1]: this discarded whatever credential record or root it found and
        minted a new bearer, on the strength of a COMMENT saying the attempt
        was not started -- and nothing checked. `record_attempt` and
        `activate_assignment` replay their own acts and establish no runtime
        precondition, so repeating `prepare` against a RUNNING attempt asked
        the provider again and destroyed the custody its live runtime holds.
        `discard_orphan` requires its caller to prove the root stale, and a
        process's lack of an in-memory delivery is not that proof.

        So there are exactly three answers, and the manager's own axis decides
        which:

          an identical in-process replay REUSES the exact capability it
          already prepared, whatever the runtime is doing -- reminting for a
          delivery this execution still holds is neither a replay nor safe;

          an attempt whose runtime this execution did not prepare and whose
          axis is anything but `not-started` is REFUSED, with nothing
          discarded: its credential custody belongs to that runtime;

          and only a `not-started` attempt with no delivery here may discard a
          previous incarnation's orphan -- which the axis is what proves stale
          -- and mint a new one.
        """
        from baton_v12.worker_manager.integration_retirement import intent_id
        if self.manager.operation_record(intent_id(attempt_id)) is not None:
            _ending_refuse("an ended integration attempt cannot mint credentials", attempt_id, category="refused", code="already-terminal")
        held = self._credentials.get(attempt_id)
        if held is not None:
            return held
        observed = runtime.prior_runtime_witness(
            self.manager, attempt_id)["execution_runtime"]
        if observed != UNSTARTED:
            _refuse(f"attempt {name_value(attempt_id)}'s runtime is "
                    f"{name_value(observed)} and this execution prepared no "
                    f"credential for it; preparation mints a bearer only for "
                    f"an attempt whose runtime has not started, and the "
                    f"custody of a runtime this process did not start is not "
                    f"this process's to discard",
                    category="refused", code="precondition")
        # Job 05U (round 4, U2'): THIS IS A DELIVERY TO AN UNSTARTED RUNTIME, so it is proven like every other.
        # A provider composed with `for_attempt` (`account_identities.Delivery`) validates the attempt's
        # journalled account selection against the mapping as it resolves now and answers a provider bound to
        # it, or raises the ordinary `account_pause.Held`: nothing is discarded, minted, leased or started.
        bound = getattr(self.credential_provider, "for_attempt", None)
        credential_provider = (user_credentials.for_run(self.credential_provider, ceiling) if bound is None
                               else bound(attempt_id, ceiling=ceiling))
        if self.credential_home.read_state(attempt_id) is not None \
                or os.path.lexists(
                    self.credential_home.volatile_root(attempt_id)):
            # PROVED STALE BY THE AXIS ABOVE: `not-started` says no runtime
            # ever received this delivery, so it belongs to an incarnation
            # that is gone.
            self.credential_home.discard_orphan(attempt_id)
        return self.credential_home.materialize(
            self.credential_resolution, attempt_id=attempt_id,
            workspace_group=self.workspace_group,
            credential_provider=credential_provider)

    # -- 05R: the attempt's temp space, enforced with 05J's own functions -----

    def _temp_enforcement(self):
        """05R: 05J'S MANAGER-SIDE ENFORCEMENT OVER THIS PORT'S STORES.

        `single_worker.TempSpaceEnforcement` carries the very functions the
        ordinary worker composition runs (reservation, delivery, journalled
        read and strike count, stop, final measurement, gate, guarded
        settlement); this port supplies its control store, its workspace
        storage, the Job-store capability, an adapter that can stop, and what
        a failed, stopped integrator's grant becomes (`_temp_space_held`).
        Every fact is a Job-store row, so this view and the serving read's
        (`single_worker.refresh_runtime`, which asks about every live stage
        attempt, this one included) agree by construction and neither repeats
        the other's journalled act."""
        from . import single_worker
        held = self.__dict__.get("_temp_enforced")
        if held is None:
            held = self._temp_enforced = single_worker.TempSpaceEnforcement(
                self.manager, self._storage,
                lambda: single_worker.job_execution_reader(self.jobs).temp_space(self._storage),
                self._stop_adapter, self._temp_space_held)
        return held

    def _stop_adapter(self, attempt_id):
        """05R: AN ADAPTER THAT CAN STOP ONE EXACT RUNTIME ID, composed from
        nothing that can refuse (05J's rule for `_temp_stop_adapter`): the
        engine and this deployment's own derivation of the attempt's roots.
        Round 7 (K): it identifies nothing; the id it is handed is the one
        05L-D's reconciler attached."""
        home = os.path.join(self._storage, attempt_id)
        return OciAdapter(
            self.engine, self.engine_run, identity=dict(self.identity),
            assignment_roots={"inputs": os.path.join(home, "inputs"),
                              "workspace": os.path.join(home, "workspace")},
            posture="execution", workspace_group=self.workspace_group,
            network=self.network)

    def _temp_space(self, attempt_id):
        """05R: reserve and deliver this integration attempt's temp space;
        answers the scratch the runtime binds.

        05J's own acts, in 05J's order: the gate first (an attempt the
        manager recorded failed, or whose usage is unresolved, starts no
        runtime: it orders the exact container stopped and then refuses);
        then the scratch its assignment home provisioned is adopted, never
        created (`_attempt_scratch`: a link or a non-directory refuses); then
        the Job-store reservation (the scheduler's, or this start's own act
        after the sweep) is delivered (`temp_space.deliver`: the worker's
        read-only document and the verifier's directory). There is no start
        without it (`oci.MISSING_SCRATCH`)."""
        enforced = self._temp_enforcement()
        self.temp_space_gate({"attempt_id": attempt_id}, "starting or restarting its runtime", measure=True)
        try:
            place = enforced._attempt_scratch(attempt_id)
        except ContractRefusal as refused:
            # Round 4 (G3c): A SCRATCH THAT CANNOT BE ADOPTED IS A DELIVERY
            # THAT CANNOT BE MADE, and says so as every refusal of the
            # delivery itself does (`temp_space.deliver` states the same
            # remedy on its own): no supported command repairs it, in the
            # sentence and as the structured exit.
            from baton_v12.job_manager import temp_space_ledger
            from baton_v12.worker_manager import temp_space
            raise temp_space_ledger.refused(refused.category, refused.code, refused.message.rstrip(". ") + ". " + temp_space.NO_DELIVERY_COMMAND,
                                            temp_space_ledger.no_command_exits(temp_space.NO_DELIVERY_COMMAND)) from refused
        try:
            enforced._temp_space(attempt_id, place)
        except ContractRefusal as refused:
            # rc.11 batch (owner option C): an integration attempt states 05R's remedy for a
            # missing or invalid verifier directory, not a phase attempt's new Run.
            from baton_v12.worker_manager import temp_space
            said = temp_space._for_integration(refused)
            if said is refused:
                raise
            raise said from refused
        return place

    def temp_space_gate(self, stage, what, *, measure=False):
        """05R: NOTHING IS STARTED, SETTLED OR PUBLISHED FOR AN INTEGRATION
        ATTEMPT THAT FAILED ITS TEMP SPACE, OR WHOSE USAGE IS UNRESOLVED.

        05J's gate (`_temp_space_gate`), asked on the Job store's own record
        before a start, before the coordinator's settlement of a result (the
        receipt, the target finalization and the lease release), and before
        retirement. A STOPPED INTEGRATOR IS HELD TO ITS FINAL MEASUREMENT:
        once its writer has positively ceased the gate takes that
        measurement itself, unpaced, if the store has none, and lets nothing
        through until the store holds a `within`. `measure=False` spares a
        LIVE runtime a second walk here: the serving read measures it (paced)
        and `refresh` has just asked.

        THE REFUSAL NAMES THE OWNER'S EXIT, AS ITS OWN MEMBER. A terminal
        failure is ended by the owner with the one existing command
        (`attempt end-integration`), carried on the refusal as `exits`
        (`[{label, command, text}]`, `command` the argv) so no reader extracts it from the
        sentence; the sentence states it too."""
        from baton_v12.job_manager import temp_space_ledger
        attempt_id = stage["attempt_id"]
        enforced = self._temp_enforcement()
        try:
            enforced._temp_space_gate(attempt_id, what, measure=measure, stage=stage)
        except ContractRefusal as refused:
            if enforced._temp_owner().failure(attempt_id) is None:
                raise
            raise with_exits(refused, self.jobs, attempt_id, "This is a direct integration: its target stays fenced "
                             "until its effects are reconciled.") from refused
        # UNRESOLVED BLOCKS AT ONCE, with no further read here: a strike the
        # serving read has just journalled holds every settlement and
        # publication until a measurement succeeds or the bounded run of
        # strikes ends the attempt (`UNMEASURED_LIMIT`).
        owner = enforced._temp_owner()
        polls = owner.strikes(attempt_id) if owner.reservation(attempt_id) is not None else 0
        if polls and owner.verdict(attempt_id) is None:
            raise temp_space_ledger.refused(
                "refused", "precondition",
                f"attempt {attempt_id}'s temporary space could not be measured ({polls} of "
                f"{temp_space_ledger.UNMEASURED_LIMIT} consecutive measurements before it fails closed), so "
                f"{what} is held until the manager can measure it. No command is needed: the manager "
                f"measures again on its next read",
                temp_space_ledger.automatic_exits("no command is needed: the manager measures again on its next read"))

    def _temp_space_held(self, stage):
        """05R: WHAT A FAILED, CONFIRMED-STOPPED INTEGRATOR'S GRANT BECOMES:
        the accepted interrupted hold, and never a release.

        The integrator had WRITABLE access to the target and was stopped by
        the manager, so the target may hold base bytes, candidate bytes or a
        mixture. `recovery.hold_interrupted` is the existing owner of exactly
        that: it blocks the target under the live grant, keeps the lease, and
        retains the delivery where the runtime left it. THE FENCE STAYS until
        an operator reconciles the target; `end_stopped` then abandons the
        held grant and the target REMAINS blocked. Replay-safe: an entry
        already held, refused or integrated is left as it is. Answers None,
        or one sentence saying why it could not finish this time."""
        from baton_v12.integration import recovery
        from baton_v12.integration.queue import entries_of
        attempt_id = stage["attempt_id"]
        try:
            delivery = runtime.adopt_delivery(self._delivery_home, attempt_id=attempt_id,
                                              workspace_group=self.workspace_group)
            assignment = runtime.published_assignment(delivery) if delivery is not None else None
            if assignment is None:
                return None             # no grant was published: nothing was exposed to hold
            entry = next((one for one in entries_of(self.coordinator, self._target_id)
                          if one["entry_id"] == assignment["entry_id"]), None)
            if entry is None or entry["state"] != "leased":
                return None             # already held, or settled before this failure
            recovery.hold_interrupted(self.coordinator, self.manager, delivery, assignment)
        except Exception as unfinished:     # 06M: whatever the fault, it is said, never raised
            return getattr(unfinished, "message", None) or str(unfinished) or type(unfinished).__name__
        return None

    def temp_space_enforced(self, attempt_id):
        """05R: the manager's measurement and stop decision for this attempt
        (05J's `_temp_space_enforced` over this port's stores), as the serving
        read asks it before it reconciles anything."""
        self._temp_enforcement()._temp_space_enforced(attempt_id)

    def temp_space_fenced(self, stage):
        """05R: the hold a FAILED, CONFIRMED-STOPPED integrator's grant owes
        (`_temp_space_held`), asked on the serving read; nothing while the
        attempt has no terminal failure or its writer is not positively
        gone. Answers None, or why the hold could not be made this time."""
        enforced = self._temp_enforcement()
        owner = enforced._temp_owner()
        if owner is None or owner.failure(stage["attempt_id"]) is None \
                or enforced._temp_space_ceased(stage["attempt_id"]) is None:
            return None
        return self._temp_space_held(stage)

    def _temp_space_last_word(self, attempt_id, what):
        """05R: THE TERMINAL-RECORD CHECK BEFORE AN ENDING. An integrator
        whose runtime ran and has ceased owes its FINAL measurement before
        anything of it is settled, retired or released: taken here, unpaced,
        when the store has none (05J's `_temp_space_final`). Without the
        durable last word the ending is refused and every byte of evidence
        stays where it is (05J's settlement removes nothing on less).
        Answers the durable verdict (`within`, `over`, `unmeasurable`), or
        None for an attempt that was delivered nothing or never ran."""
        enforced = self._temp_enforcement()
        owner = enforced._temp_owner()
        if owner.reservation(attempt_id) is None:
            return None
        owner.failure(attempt_id)       # a decision kept for the store is written first
        if enforced._temp_space_ceased(attempt_id) is None:
            return owner.verdict(attempt_id)
        if not enforced._temp_space_final(attempt_id):
            from baton_v12.job_manager import temp_space_ledger
            exits = temp_space_ledger.integration_exits(self.jobs, attempt_id)
            repeat = (f"No other command is needed: repeat the same ending, as the installed owner run exactly: "
                      f"{temp_space_ledger.line_of(exits[0])}" if exits[0]["command"] else temp_space_ledger.NO_INTEGRATION_EXIT)
            refusal = ContractRefusal(
                "refused", "precondition",
                f"attempt {attempt_id}'s final temp-space measurement could not be taken or recorded, so "
                f"{what} is held and its temporary space is kept as it is. If the Job store's disk is full, free "
                f"space on it first. {repeat}")
            attach(refusal, exits)
            raise refusal
        return owner.verdict(attempt_id)

    def _granted(self, attempt_id, unadopted=None):
        """This attempt's grant as its ending reads it: the assignment its
        delivery publishes. 05R round 7c: for a delivery that cannot be adopted
        (`unadopted`, the cause) it is the same assignment composed from the
        coordinator's own lease and this port's profile, as the driver
        composes it for a grant it finds retained."""
        if unadopted is not None:
            from baton_v12.integration.driver import _existing_assignment
            from baton_v12.integration.queue import lease_for
            lease = lease_for(self.coordinator, self._target_id, attempt_id)
            return None if lease is None else _existing_assignment(self._profile, lease)
        delivery = runtime.adopt_delivery(self._delivery_home, attempt_id=attempt_id, workspace_group=self.workspace_group)
        return runtime.published_assignment(delivery) if delivery is not None else None

    def retire(self, attempt_id, *, retention_policy_digest, job_id=None, unadopted=None):
        """Converge only an already ended direct grant; holds retain custody."""
        from baton_v12.integration.queue import entries_of, lease_of
        from baton_v12.worker_manager import integration_retirement
        from tools import credential_sweep

        assignment = self._granted(attempt_id, unadopted)
        if assignment is None:
            _ending_refuse("integration retirement requires its published grant", attempt_id, category="refused", code="precondition")
        lease = lease_of(self.coordinator, assignment["lease_id"])
        entries = [one for one in entries_of(self.coordinator, self._target_id)
                   if one["entry_id"] == assignment["entry_id"]]
        if lease is None or len(entries) != 1 or any(lease[key] != assignment[key] for key in
                ("attempt_id", "canonical_target_id", "entry_id", "fence", "integrator_participant")):
            _ending_refuse("integration retirement has no exact grant", attempt_id, category="refused", code="precondition")
        entry = entries[0]
        if lease["state"] == "abandoned" and entry["state"] == "held":
            reason = "operator-abandoned"
        elif lease["state"] == "released" and entry["state"] == "refused":
            reason = "refused"
        elif lease["state"] == "released" and entry["state"] == "integrated":
            passed = self.authority.operation_result("integration-pass:" + attempt_id)
            from baton_v12.worker_manager.attempts import attempt_runtime_of
            fixed = attempt_runtime_of(self.manager, attempt_id)["assignment"]
            if passed is None or passed.get("assignment") != fixed or passed.get("cause") != "pass" or passed.get("fenced") is not False or passed.get("gate") is not None:
                _ending_refuse("integration retirement awaits committed handoff", attempt_id, category="refused", code="precondition")
            reason = "integrated"
        else:
            _ending_refuse("a live or held integration grant is not an ending", attempt_id, category="refused", code="precondition")
        from baton_v12.worker_manager.attempts import attempt_runtime_of
        row = attempt_runtime_of(self.manager, attempt_id)
        if job_id is not None:
            self._jobs_bound[attempt_id] = job_id
        # 05R: THE TERMINAL RECORD IS ASKED BEFORE THE RETIREMENT, a replay
        # included. A stopped integrator with no durable final measurement is
        # measured here (unpaced); one that cannot be measured or recorded is
        # not retired and keeps every byte.
        self._temp_space_last_word(attempt_id, "its retirement")
        adapter = None if row["runtime_id"] is None or row["cleanup"] in ("complete", "retained") else self._retirement_adapter(attempt_id, unadopted)
        answer = integration_retirement.retire(self.manager, self.assignment_port, adapter, attempt_id=attempt_id,
            reason=reason, retention_policy_digest=retention_policy_digest)
        # 05R: and 05J's guarded settlement after it (idempotent): nothing is
        # removed before the attempt has settled and its last word is durable.
        self._temp_enforcement()._temp_space_settled(attempt_id)
        if credential_sweep.ended(self.manager, attempt_id)[0]:
            self.credential_home.tear_down_orphan(attempt_id)
            self._credentials.pop(attempt_id, None)
            self.forget(attempt_id)
        return answer

    def abandon_held_lease(self, attempt_id, *, retention_policy_digest, job_id=None, unadopted=None):
        """Explicit operator ending; the coordinator leaf still releases only the grant.

        05R round 7d: a held grant whose delivery cannot be adopted
        (`unadopted`) is ended the same way, with no delivery: the hold's own
        account is the coordinator's, and the answer names no delivery locator."""
        from baton_v12.integration import recovery
        from baton_v12.worker_manager.integration_retirement import require_capabilities
        require_capabilities(self.assignment_port, attempt_id)
        delivery = None if unadopted is not None else runtime.adopt_delivery(self._delivery_home, attempt_id=attempt_id,
                                          workspace_group=self.workspace_group)
        assignment = runtime.published_assignment(delivery) if unadopted is None else self._granted(attempt_id, unadopted)
        recovery.abandon_held_lease(self.coordinator, self.manager, delivery, assignment)
        self.retire(attempt_id, retention_policy_digest=retention_policy_digest, job_id=job_id, unadopted=unadopted)
        return recovery.held_status(self.coordinator, self.manager, delivery, assignment)

    def _retirement_adapter(self, attempt_id, unadopted=None):
        # Observation adopts the exact persisted mount boundary even after a
        # restart. Teardown is store-decided after retirement, not a new mint.
        # 05R round 7c: a delivery that cannot be adopted has no boundary to
        # adopt; its runtime is retired by its exact id (`_stop_adapter`).
        from baton_v12.worker_manager.credentials import OrphanTeardown
        adapter = self._observing_adapter(attempt_id) if unadopted is None else self._stop_adapter(attempt_id)
        adapter.credential_orphan = OrphanTeardown(attempt_id, homes=[self.credential_home])
        adapter.launch_delivery = launch_module.adopt(self._launch_home, attempt_id=attempt_id,
            session=self.launch_session, contract=self.launch_contract, role=LAUNCH_ROLE,
            job_execution=self._job_execution(attempt_id))
        adapter.retain_integration_log = lambda runtime_id, policy: self._retain_runtime_log(attempt_id, runtime_id, policy)
        return adapter

    def _retain_runtime_log(self, attempt_id, runtime_id, policy):
        """Private retained engine log, committed before any removal."""
        import tempfile
        from baton_v12.contracts import digest
        from baton_v12.worker_manager.oci import logs_vector
        place = os.path.join(self._bundle_home, "runtime-log-" + digest(runtime_id)[7:] + ".json")
        identity = dict(attempt_id=attempt_id, runtime_id=runtime_id, retention_policy_digest=policy)
        if os.path.lexists(place):
            descriptor = os.open(place, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            if any(saved.get(key) != value for key, value in identity.items()):
                # Round 4: THIS REFUSAL'S EXITS LEAD OUT OF IT. Repeating the ending
                # alone meets the same kept log, so the first exit is what clears
                # it: the differing log is kept under another name (never
                # deleted, never overwritten). The second repeats this ending; a
                # caller on another path names its own repeat (`_keep_log`).
                from baton_v12.worker_manager.integration_retirement import BATON
                raise _refusal("integrity", "schema",
                               "retained integration runtime log identity differs: a log already kept for this runtime names "
                               "another attempt, runtime or retention policy than this ending's, so it is not overwritten and "
                               "nothing is removed. No supported command decides between the two; once the kept log is set "
                               "aside under another name, this ending proceeds",
                               [_exit("set-aside", ["mv", "--backup=numbered", "--", place, place + ".set-aside"],
                                      "keep the differing retained log under another name; nothing is deleted"),
                                _exit("end", [BATON, "attempt", "end-integration", "--attempt", attempt_id],
                                      "then end this integration attempt as the installed owner")])
            return
        answer = self.engine_run(logs_vector(self.engine, runtime_id=runtime_id), seconds=30)
        if answer["status"] != 0:
            # 05L: A RUNTIME ALREADY GONE HAS NO LOG TO CAPTURE, and that is recorded
            # rather than blocking the ending forever. Accepted only from the
            # engine's own absence sentence for this exact identity; anything
            # else keeps the container and refuses.
            from baton_v12.worker_manager.oci import inspect_vector, _absent_prose
            probe = self.engine_run(inspect_vector(self.engine, runtime_id=runtime_id), seconds=30)
            if probe["status"] == 0 or not _absent_prose(self.engine, probe["stderr"], runtime_id):
                _ending_refuse("integration runtime log retention failed; container retained", attempt_id, category="refused", code="precondition")
            body = json.dumps(dict(identity, stdout=None, stderr=None, log_unavailable=(
                "the engine reported runtime " + runtime_id + " absent before its log was captured: "
                + probe["stderr"][:400]))).encode("utf-8")
        else:
            body = json.dumps(dict(identity, stdout=answer["stdout"], stderr=answer["stderr"])).encode("utf-8")
        descriptor, temporary = tempfile.mkstemp(prefix=".runtime-log-", dir=self._bundle_home)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, place)
            directory = os.open(self._bundle_home, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _assignment_manifest(self, row, attempt_id):
        """The attempt's own assignment manifest, minted from its claim.

        Composed exactly as the ordinary single-worker deployment composes
        one -- the claim's own facts, this deployment's retained input
        manifest, and nothing a caller supplies.
        """
        from baton_v12.contracts import digest

        given = self._input_manifest
        claim = {"assignment": {"work_ref": {
                     "authority_uuid": row["authority_uuid"],
                     "work_id": row["work_id"]},
                     "participant": row["participant"],
                     "generation": row["claim_generation"]},
                 "claim_event": row["claim_event_seq"],
                 "decision": {"endpoint": row["participant"],
                              "principal": row["claim_principal"],
                              "effective_scope": row["claim_scope"],
                              "role": row["claim_role"],
                              "grant": row["claim_grant"],
                              "policy_generation":
                                  row["claim_policy_generation"]}}
        document = {
            "version": {"major": 1, "minor": 0},
            "manifest_id": "assignment-" + digest(attempt_id)[7:31],
            "created_at": row["accepted_at"], "extensions": {},
            "schema": "baton.worker-manifest/assignment",
            "assignment_ref": dict(claim["assignment"]),
            "assignment_contract": given["assignment_contract"],
            "offer_id": row["offer_id"], "runtime_attempt_id": attempt_id,
            "input_manifest_digest": given["manifest_digest"],
            "policy_digest": given["policy_digest"],
            "runtime_profile_digest": given["runtime_profile_digest"],
            "claim_receipt_digest": digest(claim),
            "claim_event_seq": row["claim_event_seq"],
            "activated_at": row["decided_at"]}
        document["manifest_digest"] = digest(document)
        return check_manifest_structure(
            document, "assignmentManifest",
            what="the integrator's assignment manifest")

    # -- the accepted port seam --------------------------------------------

    def end_stopped(self, attempt_id, *, retention_policy_digest, job_id=None, unadopted=None):
        """Explicit cancellation of a never-started or positively stopped grant.

        Held targets keep their coordinator evidence through the dedicated
        abandonment leaf. Unknown or active runtimes are never ended here.

        05R round 7c (owner rulings: no dead ends; Docker is the source of
        truth): A DELIVERY THAT CANNOT BE ADOPTED (`unadopted`, the cause) DOES
        NOT KEEP ITS ATTEMPT FROM ENDING. The hold reads the delivery, so it
        cannot be made; the caller has had Docker confirm this attempt's
        container stopped or gone, so no writer remains and that stop stands
        in for the fence. The grant is read from the coordinator's own lease,
        the entry is refused and its lease released, the attempt is retired by
        its exact runtime id, and the delivery stays where it is, recorded in
        the entry's settlement as unaccounted with its cause. Round 7d: a
        target ALREADY HELD when its delivery broke is ended the same way
        (`abandon_held_lease`): its lease is abandoned and the answer records
        the delivery as unaccounted with its cause.
        """
        from baton_v12.integration.queue import entries_of, refuse_entry
        from baton_v12.worker_manager import attempts
        from baton_v12.worker_manager.integration_retirement import require_capabilities
        require_capabilities(self.assignment_port, attempt_id)
        row = attempts._require_attempt(self.manager, attempt_id)
        from baton_v12.worker_manager.integration_retirement import stop_step, _resolve_step, _step_exits, _nothing_started
        step = stop_step(row["runtime_id"], self.engine) + _resolve_step(attempt_id)
        step_exits = _step_exits(attempt_id, row["runtime_id"], self.engine)
        if row["execution_runtime"] not in ("not-started", "quiescent", "destroyed") and not (row["execution_runtime"] == "cancel-requested" and row["runtime_id"] is None):
            _ending_refuse("integration ending requires positive cessation", attempt_id, step=step, exits=step_exits, category="refused", code="precondition")
        if (row["runtime_id"] is None and self.manager.operation_record(attempts._start_operation_id(row)) is not None
                and not _nothing_started(self.manager, attempt_id)):
            _ending_refuse("integration start is not settled yet", attempt_id, step=step, exits=step_exits, category="refused", code="precondition")
        assignment = self._granted(attempt_id, unadopted)
        if assignment is None:
            _ending_refuse("integration ending requires a published grant", attempt_id, category="refused", code="precondition")
        # 05R: AN INTEGRATOR THAT FAILED ITS TEMP SPACE IS HELD, NEVER
        # RELEASED AS UNTOUCHED. The final measurement is required first
        # (taken here when the store has none); a verdict that is not
        # `within` puts the live grant under the accepted interrupted hold,
        # so the branch below abandons a HELD lease and the target stays
        # blocked until its effects are reconciled.
        if (self._temp_space_last_word(attempt_id, "its ending") in ("over", "unmeasurable")
                or self._temp_enforcement()._temp_owner().failure(attempt_id) is not None) and unadopted is None:
            unheld = self._temp_space_held({"attempt_id": attempt_id})
            if unheld is not None:
                from baton_v12.job_manager import temp_space_ledger
                exits = temp_space_ledger.integration_exits(self.jobs, attempt_id)
                refusal = ContractRefusal(
                    "refused", "precondition",
                    f"the failed integration's target could not be held ({unheld}), so its grant is not ended. "
                    + (f"Repeat the same ending once that is corrected, as the installed owner run exactly: "
                       f"{temp_space_ledger.line_of(exits[0])}" if exits[0]["command"] else temp_space_ledger.NO_INTEGRATION_EXIT))
                attach(refusal, exits)
                raise refusal
        entry = next(one for one in entries_of(self.coordinator, self._target_id) if one["entry_id"] == assignment["entry_id"])
        unaccounted = {} if unadopted is None else {"delivery": "unaccounted", "cause": unadopted}
        if entry["state"] == "held":
            return dict(self.abandon_held_lease(attempt_id, retention_policy_digest=retention_policy_digest, job_id=job_id, unadopted=unadopted), **unaccounted)
        if entry["state"] not in ("refused", "integrated"):
            refuse_entry(self.coordinator, canonical_target_id=self._target_id,
                entry_id=assignment["entry_id"], lease_id=assignment["lease_id"], fence=assignment["fence"],
                settlement={"reason": "attempt-ended", "detail": {"attempt_id": attempt_id, **unaccounted}})
        return dict(self.retire(attempt_id, retention_policy_digest=retention_policy_digest, job_id=job_id, unadopted=unadopted), **unaccounted)

    def run(self, delivery, assignment):
        try:
            return self._run(delivery, assignment)
        except Exception as refused:
            # A published delivery that never submitted a start can safely end.
            # An uncertain engine submission retains everything for recovery.
            from baton_v12.worker_manager import attempts
            row = attempts.attempt_runtime_of(self.manager, assignment.get("attempt_id"))
            published = runtime.published_assignment(delivery) if delivery is not None else None
            if published == assignment and row is not None and row["execution_runtime"] == "not-started" and row["runtime_id"] is None:
                fixed = attempts._require_attempt(self.manager, assignment["attempt_id"])
                if self.manager.operation_record(attempts._start_operation_id(fixed)) is None:
                    try:
                        self.end_stopped(assignment["attempt_id"], retention_policy_digest=self.retention_policy_digest)
                    except Exception as unfinished:
                        # THE START'S OWN REFUSAL IS THE ANSWER. An ending that
                        # cannot finish now is idempotent and stays for restart
                        # and the credential sweep; it never masks the cause.
                        refused.add_note("integration ending deferred: " + str(unfinished))
            raise

    def _run(self, delivery, assignment):
        """Start the assigned integrator over its accepted delivery.

        THE ORDER IS THE CONTRACT, and every step is an accepted owner's:

          1. the assignment's own participant and instructions are compared
             with the configured profile, before anything is composed;
          2. the launch document is authored and materialized -- one document,
             composed once from the same three operands the bundle carries, so
             the container and the evidence cannot disagree about what it is;
          3. `compose_bundle` publishes the immutable evidence bundle from the
             accepted checkpoint, receipts and retained objects, and answers
             the manager's own NOMINATION of the directory to bind;
          4. `compose_mount_boundary` mints the fenced three-mount plan, which
             re-adopts the delivery, compares the published and freshly
             composed assignments and proves the target's posture;
          5. the source boundary binds the bundle read-only at `/input/source`;
          6. `request_runtime_start` journals the signed start and then asks
             the adapter, whose own final proof re-reads the grant, the
             published assignment and every bound directory.

        IT RETURNS WHEN THE MODEL HAS BEEN ASKED, which is what the port
        contract says and what `integrate_next` expects: the answer is on disk
        later, and `settle_observed` and `continue_accepted` are what read it.
        """
        attempt_id = boundaries.identity(assignment.get("attempt_id"),
                                         "the assignment's attempt id")
        if assignment.get("integrator_participant") \
                != self._profile["integrator_participant"]:
            _denied(f"this assignment is for integrator "
                    f"{name_value(assignment.get('integrator_participant'))} "
                    f"and this port is configured for "
                    f"{name_value(self._profile['integrator_participant'])}")
        if assignment.get("instructions_digest") \
                != self._profile["instructions_digest"]:
            _denied(f"this assignment names instructions "
                    f"{name_value(assignment.get('instructions_digest'))} and "
                    f"this port carries "
                    f"{name_value(self._profile['instructions_digest'])}")
        if assignment.get("canonical_target_id") != self._target_id:
            # THE LEASE IS OVER ONE TARGET AND THIS PORT SERVES ONE TARGET.
            # A grant for another identity is refused HERE, before a bundle,
            # a mount plan or a launch document exists -- the directory this
            # deployment would expose is not the one that grant authorizes.
            _denied(f"this assignment integrates target "
                    f"{name_value(assignment.get('canonical_target_id'))} and "
                    f"this port is configured for "
                    f"{name_value(self._target_id)}; a lease over one target "
                    f"never authorizes exposure of another's directory")
        if assignment.get("target_access") != "writable":
            _denied(f"an integration runtime is started only over a writable "
                    f"target access; this assignment carries "
                    f"{name_value(assignment.get('target_access'))}")

        runtime.prepare_response_room(delivery, self.workspace_group)
        execution = self._job_execution(attempt_id)
        launched = launch_module.materialize(
            self._launch_home, attempt_id=attempt_id,
            session=self.launch_session, contract=self.launch_contract,
            role=LAUNCH_ROLE, job_execution=execution)
        document = launch_module.launch_document(
            session=self.launch_session, contract=self.launch_contract,
            role=LAUNCH_ROLE, job_execution=execution)
        published = integration_bundle.compose_bundle(
            os.path.join(self._bundle_home, attempt_id),
            manager=self.manager, jobs=self.jobs, authority=self.authority,
            checkpoint_profile=self.checkpoint_profile,
            integration_profile=self._profile, assignment=assignment,
            launch=document, instructions=self.instructions,
            line_id=self.line_id, proposal_id=self.proposal_id,
            runner=self.object_runner)
        # W156162 [P1], review 2026-09-13T03:27:43Z. THE CARRIER'S JOB IS THE
        # ACCEPTED PROPOSAL'S OWNER, OR THIS START DOES NOT HAPPEN. `prepare`
        # takes the Job identity from the stage its CALLER handed it; the bundle
        # resolves the owning Job from the account admission actually accepted,
        # through the Job store's own rows. Those are two different questions
        # and nothing compared them, so a launch could state one Job's ceilings
        # over another Job's proposal, evidence and test scope -- with the
        # launch digest sealed into the bundle, which proves byte identity and
        # says nothing about ownership.
        #
        # COMPARED HERE, BEFORE ANY RUNTIME EXISTS. The bundle is published and
        # the mount plan, the source boundary and the start are all still ahead.
        if execution is not None:
            owner = published.get("job_id")
            if not owner:
                _refuse("this bundle names no accepted owning Job and this "
                        "deployment resolves a Job's configured ceilings; "
                        "there is nothing here to compare a carrier against",
                        category="refused", code="precondition")
            if owner != execution["job_id"]:
                _refuse(f"this attempt's launch carries Job "
                        f"{name_value(execution['job_id'])} and the accepted "
                        f"proposal this bundle was composed from belongs to "
                        f"{name_value(owner)}; a launch sealed into a bundle "
                        f"proves the bytes travelled together, not that its "
                        f"Job owns the work",
                        category="refused", code="precondition")
        target = self._configured_target()
        boundary = oci_delivery.compose_mount_boundary(
            self.coordinator, self.manager, profile=self._profile,
            delivery=delivery, assignment=assignment, target=target,
            workspace_group=self.workspace_group)
        roots = assignment_workspace(self.workspace_group, self._storage,
                                     attempt_id, control=self.manager)
        # THE ATTEMPT-PRIVATE CREDENTIAL DELIVERY THIS EXECUTION PREPARED.
        # It is not minted here: by the time a port is asked to run, a lease is
        # held and a delivery is published, and that is not where a deployment
        # may discover that its secret source is unavailable.
        credential = self._credentials.get(attempt_id)
        if credential is None:
            _refuse(f"attempt {name_value(attempt_id)} has no credential "
                    f"delivery from this execution's own preparation; the "
                    f"bearer is minted before admission takes a lease and a "
                    f"start is never the place to find out it cannot be",
                    category="refused", code="precondition")
        source = source_boundary.compose_source_boundary(
            published["source"], roots, self.capacity)
        # 05R: THE INTEGRATOR'S DISK TMPDIR IS RESERVED AND DELIVERED BEFORE
        # ITS RUNTIME EXISTS, exactly as a build, verify or review worker's is.
        scratch = self._temp_space(attempt_id)
        # 05L-D: THE CONTAINER NAME AND THE SUBMITTING PROCESS ARE JOURNALLED
        # BEFORE THE START IS, so a later reader can ask Docker for the
        # container by that name once this process is gone.
        start = self._journal_launch(attempt_id)
        adapter = OciAdapter(
            self.engine, self.engine_run,
            identity=dict(self.identity),
            assignment_roots=roots, posture="execution",
            scratch_delivery=scratch,
            # THE AUTHORIZED INPUT ROOT READ-ONLY AT `/input`, which is what
            # the bundle's own bind under `/input/source` lands inside, and
            # the one writable workspace at `/output`.
            mounts=[{"source": roots["inputs"], "target": "/input",
                     "writable": False},
                    {"source": roots["workspace"], "target": "/output",
                     "writable": True}],
            source_delivery=source, launch_delivery=launched,
            credential_delivery=credential, credential_home=self.credential_home,
            workspace_group=self.workspace_group, network=self.network,
            integration_delivery=boundary,
            # rc.11 batch (owner option C): an integration start states 05R's verifier remedy.
            integration_start=True)
        self._live.pop(attempt_id, None)

        def settle(failure):
            """The submission has returned (or an earlier call journalled it): the reconciler settles it."""
            _SUBMITTING.discard(start)
            try:
                settled = self.reconcile_start(attempt_id, failure=failure)
            except ContractRefusal as unsettled:
                if failure is None:
                    raise
                # C-e: BOTH CAUSES ARE THIS START'S TYPED FAILURE, journalled before the
                # start's own failure leaves, so the serving sweep contains it as a
                # recorded failed start instead of being ended by it. The start stays
                # unsettled (never `uncertain`): the next tick asks Docker again.
                from baton_v12.worker_manager import integration_retirement
                integration_retirement._record_unsettled_start_failure(self.manager, attempt_id, failure, unsettled)
                failure.add_note("the integration start is not settled yet: " + unsettled.message)
                raise failure from None
            if failure is not None:
                raise failure
            return settled
        # While this call is inside the submission, no reconciler settles the start under it.
        _SUBMITTING.add(start)
        try:
            answer = request_runtime_start(self.manager, adapter,
                                           attempt_id=attempt_id,
                                           inputs=roots["inputs"], settle=settle)
        finally:
            _SUBMITTING.discard(start)
        # THE MARKER IS TAKEN HERE AND NOWHERE ELSE, and only for a start the
        # MANAGER'S OWN AXIS says happened. Review 2026-09-08T02:07:47Z [P1]:
        # a marker minted on the strength of returning from this call would
        # claim continuation permission for a start whose runtime nobody
        # established -- which is the one state that must never be continued
        # normally. The witness is public and durable; the answer document is
        # this call's own account of one act.
        if self._accountable(attempt_id):
            self._live[attempt_id] = {
                "assignment": dict(assignment),
                "delivery_root": os.path.dirname(delivery.root),
                "bundle_digest": published["bundle_digest"]}
        # 05R round 3 (G2): THE FINAL MEASUREMENT IS TAKEN ON THE START ITSELF
        # WHEN THE START LEFT THE RUNTIME STOPPED. Both start paths
        # (`execution.integrate_next` and `driver.admit_accepted`) read the
        # result and settle it straight after this returns, and an integrator
        # that is already quiescent would be settled with nothing measured:
        # the serving read measures a LIVE runtime, and the gate before a
        # continuation is asked only on a later tick. So the gate is asked
        # here, behind the marker: a live runtime costs it no walk
        # (`measure=False`); a ceased one is measured now, unpaced, and
        # nothing returns to the caller's settlement unless the Job store
        # holds a `within`. An overage, an unmeasurable tree or a store that
        # cannot take the row refuses out of the start, with the grant live
        # (or held) and the target fenced; `execution._measured` is the same
        # check at the settlement itself, from the record alone.
        self.temp_space_gate({"attempt_id": attempt_id}, "settling or publishing its integration result")
        return answer

    def _job_execution(self, attempt_id):
        """This attempt's Job execution context, or `None` for no Job owner.

        W156162, and the half the reader-level proof did not reach. The
        container reads its ceilings out of the launch document, and until this
        composed one the direct integration path authored a `/1` -- so an
        integration verification could only ever run under the image default no
        matter what its Job configured.

        RE-RESOLVED, NOT REMEMBERED. `prepare` retains the Job IDENTITY; the
        settings and the generation they are read under come from the Job's own
        owner at this call, which is what keeps one account of a Job's
        configuration rather than a second one aging in this process.

        A CONFIGURED READER AND AN UNBOUND ATTEMPT IS A REFUSAL. This port is
        composed with the reader exactly when the deployment has a Job owner,
        and an attempt that reached a start without the preparation that binds
        it has skipped the call `run` already requires for its credential;
        answering `None` here would hand it the defaults under the name of a
        Job that configured something else.
        """
        if self._execution_context is None:
            return None
        job_id = self._jobs_bound.get(attempt_id)
        if job_id is None:
            _refuse(f"attempt {name_value(attempt_id)} names no Job from this "
                    f"execution's own preparation and this port resolves a "
                    f"Job's configured ceilings; a launch composed now would "
                    f"state defaults this deployment never chose",
                    category="refused", code="precondition")
        return self._execution_context(
            job_id=job_id, attempt_id=attempt_id,
            runtime_input_digest=self._input_manifest["manifest_digest"],
            runtime_policy_digest=self.identity["policy_digest"])

    def _accountable(self, attempt_id):
        """Whether the manager can account for this attempt's runtime.

        `uncertain` is the state the manager's own table refuses to let become
        `destroyed` because nobody looked successfully, and `not-started` says
        no runtime exists at all; neither is a start this execution may go on
        to continue normally.
        """
        observed = runtime.prior_runtime_witness(self.manager, attempt_id)
        return observed["execution_runtime"] not in ("uncertain",
                                                     "not-started")

    # -- 05L-D: Docker is the source of truth (owner ruling 2026-12-17) ----------

    def _journal_launch(self, attempt_id):
        """Journal this start's container name and its submitting process, before the start itself.

        The name is derived from the start operation's identity, which is the
        name the adapter creates under, so a duplicate create fails at the
        engine. Written only while the start is not yet journalled: a retry by
        a later process appends a newer record, and once the start is
        journalled the last record is the start's. Answers the start operation.
        """
        from baton_v12.worker_manager import attempts, oci
        from baton_v12.worker_manager.integration_retirement import LAUNCH_NAME, _sequence
        from baton_v12.worker_manager.store import manager_signature
        row = attempts._require_attempt(self.manager, attempt_id)
        start = attempts._start_operation_id(row)
        if row["assignment_generation"] is not None and self.manager.operation_record(start) is None:
            number, last = _sequence(self.manager, start + ":launch-name:", LAUNCH_NAME)
            record = dict(attempt_id=attempt_id, operation_id=start, name=oci._runtime_name(start), engine=self.engine, submitter=_submitter())
            if last != record:
                self.manager.transact(start + ":launch-name:" + str(number + 1), LAUNCH_NAME,
                                      manager_signature(LAUNCH_NAME, record), lambda _connection: record)
        return start

    def _named_container(self, reference, row, after):
        """THE ONE OWNERSHIP CHECK: what Docker holds under `reference`, answered ONLY when it is this attempt's.

        None when Docker answers that no such container exists. `reference` is
        the start's journalled name when a container is looked for, and the id
        this same check answered when that container is asked about again
        (round 3, the id rule); an attached id is asked first only for a start
        launched before names were journalled. A container is this attempt's
        when it carries the name derived from this attempt's start operation,
        its `baton.v12.*` labels are exactly the ones this attempt's start is
        launched with, and its id is the one the attempt recorded, when it
        recorded one. ANYTHING ELSE IS A FOREIGN HOLDER and is refused here as
        the owner item: never attached, never removed, nothing recorded. Every
        inspection the reconciler makes goes through this function, the one
        after a removal included, so no caller can attach what it did not check.

        The engine not answering, or answering something unreadable, refuses
        and decides nothing. `after` is (prose, exits): what follows such a
        refusal. Every command is carried as data, the inspection included.
        """
        import subprocess
        from baton_v12.worker_manager import attempts, oci
        name = oci._runtime_name(attempts._start_operation_id(row))
        inspect = [_exit("inspect", [self.engine, "inspect", reference], "ask the engine about this integration start's container"), *after[1]]
        try:
            answer = self.engine_run(oci.inspect_vector(self.engine, runtime_id=reference), seconds=30)
        except (OSError, subprocess.TimeoutExpired) as unasked:
            _refuse_with(f"the engine could not be asked about this integration start's container "
                         f"({type(unasked).__name__}), so nothing is recorded about this integration start" + after[0], inspect)
        if answer["status"] != 0:
            if oci._absent_prose(self.engine, answer["stderr"], reference):
                return None
            _refuse_with("the engine did not answer for this integration start's container, so nothing is recorded about "
                         "this integration start" + after[0] + f" (the engine said: {' '.join(answer['stderr'].split())[:200]})", inspect)
        try:
            document = json.loads(answer["stdout"])
        except ValueError:
            document = None
        if type(document) is list and len(document) == 1:
            document = document[0]
        config = document.get("Config") if type(document) is dict else None
        state = document.get("State") if type(document) is dict else None
        labels = config.get("Labels") if type(config) is dict else None
        labels = {} if labels is None and type(config) is dict else labels
        if (type(state) is not dict or type(state.get("Running")) is not bool or type(state.get("Status")) is not str
                or type(document.get("Id")) is not str or not document["Id"] or type(labels) is not dict
                or type(document.get("Name")) is not str
                or any(type(key) is not str or type(value) is not str for key, value in labels.items())):
            _refuse_with("the engine's answer about this integration start's container is not a readable container "
                         "document, so nothing is recorded about this integration start" + after[0], inspect)
        if (document["Name"] != "/" + name or not _own_labels(labels, attempts._runtime_labels(row))
                or row["runtime_id"] not in (None, document["Id"])):
            _refuse_with("a container that is not this attempt's (its baton.v12 labels or its id differ) holds this "
                         "integration start's name, so Baton does not touch it and records nothing. Inspect it; when it "
                         "is not needed, remove it; the serving manager's next tick then settles the start", [
                             _exit("inspect", [self.engine, "inspect", reference], "inspect the container that holds this integration start's name"),
                             _exit("remove", [self.engine, "rm", reference], "remove that container when it is not needed (add --force while it runs)")])
        return {"id": document["Id"], "running": state["Running"], "status": state["Status"]}

    def _remove(self, container, *, force, after):
        """`rm` of ONE INSPECTED CONTAINER, BY ITS ID (round 3, the id rule).

        Answers what this command did: `removed` only when this command removed
        the container; `absent` when Docker answers that no such container
        exists for that id (it is gone, by whatever cause, and this command did
        not remove it); None when Docker removed nothing and still holds it.
        """
        import subprocess
        from baton_v12.worker_manager import oci
        argv = [self.engine, "rm", *(["--force"] if force else []), "--volumes", container]
        try:
            answer = self.engine_run(argv, seconds=60)
        except (OSError, subprocess.TimeoutExpired) as unasked:
            _refuse_with(f"the engine could not be asked to remove this integration start's container "
                         f"({type(unasked).__name__})" + after[0],
                         [_exit("remove", [self.engine, "rm", *(["--force"] if force else []), container], "remove this integration start's container"), *after[1]])
        if oci._absent_prose(self.engine, answer["stderr"], container):
            return "absent"
        return "removed" if answer["status"] == 0 else None

    def fence_cancellation(self, attempt_id, reason):
        """THE AUTHORITY FENCE OF AN INTEGRATION CANCELLATION, taken before the cancellation is journalled here.

        Round 2 (C-b). A committed local cancellation is what lets the
        reconciler remove this start's container with force. So the fence comes
        first: were the manager to stop between the two, a restart finds no
        local cancellation and removes nothing, and repeats this same fence
        (one operation identity, replayed by the Authority). The reconciler
        repeats it once more before a forced removal, so a cancellation
        journalled by an older manager is fenced before anything is removed.
        Answers None for an attempt with no journalled start: that one is
        fenced by its ordinary owner and has no container to remove.
        """
        from baton_v12.worker_manager import attempts
        row = attempts._require_attempt(self.manager, boundaries.identity(attempt_id, "an integrator attempt id"))
        expected = attempts._fixed_assignment(row)
        if expected is None or self.manager.operation_record(attempts._start_operation_id(row)) is None:
            return None
        return self.assignment_port.cancel(dict(expected), attempts._authority_cancel_operation_id(row), reason,
                                           expected["work_ref"]["work_id"], expected["work_ref"]["authority_uuid"])

    def reconcile_start(self, attempt_id, *, owner=False, failure=None, installed=None, job_id=None):
        """05L-D: THE ONE RECONCILER OF AN INTEGRATION START.

        Run by the serving manager's tick (so at restart and on every status
        refresh), by a cancellation, by this port's own `refresh`, by the
        submitting call when its start returns, and by `attempt resolve-start`
        (`owner=True`). It decides from two things only: the journal, and what
        Docker answers when asked for the start's journalled container name.

          not journalled                      nothing to reconcile (None)
          already ended                       the Authority gate its ending still
                                              owes is discharged; else nothing (None)
          this incarnation still submitting   not reconciled yet (None)
          absent                              nothing started; ended and released
          ours and created                    removed by its id, then as absent
          ours and running                    attached running
          ours and exited                     attached stopped (ordinary ending)
          foreign holder of our name          refused: an owner item, never touched
          cancellation committed              fenced, removed by its id with force,
                                              then as absent: destroyed, ended

        An attached runtime that Docker reports absent is `destroyed`. The
        engine not answering refuses with the exact command and records
        nothing; `uncertain` is never written. Every step is decided again
        from the journal and Docker on the next call, so a restart at any
        point repeats no effect.

        TWO STARTS ARE NOT SETTLED WITHOUT THE OWNER, AND NO OTHER: one whose
        name a foreign container holds (the owner removes it), and one
        journalled before container names were (no launch record, no runtime
        id), which `attempt resolve-start` settles by the name every launch
        derives from the start operation. `owner` changes nothing else: the
        same reconciler runs. `failure` is the submitting call's own failed
        start, recorded as the start's failure once the start is settled.

        Round 3. THE ID RULE: the name finds the container, and everything
        done to it afterwards names the id that check answered. The answer's
        `removal` says what happened to a container this call set out to
        remove: `removed` (this call removed it), `absent` (Docker answered
        that it no longer exists: another actor removed it) or None (nothing
        was to be removed); `removed` is True only for the first. COMMANDS ARE
        DATA: every refusal here carries its commands as `exits`, and its
        prose names none.
        """
        from baton_v12.worker_manager import attempts, intake, oci
        from baton_v12.worker_manager import integration_retirement as retirement
        held = boundaries.identity(attempt_id, "an integrator attempt id")
        row = attempts._require_attempt(self.manager, held)
        if row["assignment_generation"] is None:
            return None
        if row["cleanup"] in ("complete", "retained"):
            # ITEM 9: THE ENDING IS COMMITTED AND ITS AUTHORITY GATE MAY STILL BE
            # OWED (a stop between the two). Every tick discharges it, once.
            retirement.discharge_owed(self.manager, self.assignment_port, held)
            # Round 4: AN ENDED ATTEMPT IS AN ANSWER, NOT "NOTHING ASKED". The serving
            # manager clears a stage's refresh reason and its commands only on an
            # actual answer. An owner command that ended the attempt between two
            # ticks left the earlier refusal outstanding for good when this
            # answered nothing; the journal's own account of the ended attempt
            # is the answer, and Docker is asked nothing.
            return self._nothing_to_settle(held, row)
        start = attempts._start_operation_id(row)
        if self.manager.operation_record(start) is None:
            return None
        if job_id is not None:
            self._jobs_bound[held] = job_id
        name = oci._runtime_name(start)
        # THE COMMAND THAT RUNS THIS RECONCILER NOW, as an argv built with the installed renderer.
        from baton_v12.job_manager import owner_settlement
        again = _exit("settle", owner_settlement._argv(installed, ["attempt", "resolve-start", "--attempt", held]),
                      "settle this integration start now, from Docker's answer")
        tick = ("; the serving manager's next tick asks again", [again])

        def refuse(message, exits):
            _refuse_with(message, exits)
        def attach(found):
            attached = attempts._reconciled(self.manager, held, attempts._attaching(
                found["id"], "running" if found["running"] else "quiescent", None))
            if attached.get("decision") != "attached":
                refuse("this integration start's container could not be attached" + tick[0] + f" (the manager said: {attached.get('why')})",
                       [_exit("inspect", [self.engine, "inspect", found["id"]], "inspect this integration start's container"), again])
        outcome, removal = "settled", None
        if row["execution_runtime"] != "destroyed":
            returned = attempts.start_submission_returned(self.manager, row)
            record = retirement.launch_record_of(self.manager, start)
            if record is None and row["runtime_id"] is None and not owner:
                refuse("this integration start was journalled before Baton journalled container names and names no "
                       "runtime, so the serving manager does not settle it. Once no manager from before the upgrade is "
                       "running, check the engine for its container, then settle the start",
                       [_exit("inspect", [self.engine, "inspect", name], "check whether the engine holds this start's container"), again])
            if record is None and row["runtime_id"] is None:
                self._legacy_start(held, row, start)
            if not returned and record is not None and submitter_state(record, start) == "unknown":
                # THIS INCARNATION IS STILL INSIDE THE SUBMISSION, which records its own return.
                if owner:
                    refuse(f"the process that submitted this integration start (pid {os.getpid()}) is still running "
                           f"and records the start's return itself; nothing is settled under it. Once it has "
                           f"returned or stopped, repeat this command", [again])
                return None
            # THE JOURNALLED NAME FINDS THE CONTAINER. An attached id is asked
            # instead only for a start launched before names were journalled.
            reference = name if record is not None or row["runtime_id"] is None else row["runtime_id"]
            found = self._named_container(reference, row, tick)
            cancelled = intake._committed_cancellation(self.manager, row, held, attempts._fixed_assignment(row))
            if found is not None and (cancelled is not None or (found["status"] == "created" and not found["running"])):
                # THE ID RULE: from here on this container is named by the id the
                # ownership check answered, and by nothing else.
                ours = found["id"]
                if cancelled is not None:
                    # CANCEL = FENCED, THEN `rm --force` OF THAT ID, THEN RECONCILE. The
                    # fence is repeated here (replayed when already taken), so no
                    # container is removed under an assignment the Authority still
                    # calls live; and its log is kept first. A REFUSAL OF EITHER
                    # LEAVES HERE AS THAT REFUSAL: nothing is removed or written.
                    self.fence_cancellation(held, cancelled["reason"])
                    self._keep_log(held, ours, tick)
                    if row["runtime_id"] is None and (found["running"] or found["status"] != "created"):
                        # A CONTAINER THAT RAN IS THIS ATTEMPT'S RUNTIME: it is attached
                        # before it is removed, so its absence is recorded `destroyed`
                        # under its id and never as "nothing started".
                        attach(found)
                        row = attempts._require_attempt(self.manager, held)
                # A container created and never started is removed WITHOUT force:
                # were it started meanwhile, the removal fails and it is attached.
                removal = self._remove(ours, force=cancelled is not None, after=tick)
                found = self._named_container(ours, row, tick)
                if found is not None and (cancelled is not None or found["status"] == "created"):
                    refuse(f"this integration start's container is still {found['status']} after its removal was sent" + tick[0],
                           [_exit("remove", [self.engine, "rm", "--force", ours], "remove this integration start's container"), again])
                # GONE, AND SAID AS WHAT THIS CALL DID: `removed` only when this
                # command removed it; else Docker's absence for the id.
                removal = None if found is not None else removal or "absent"
            if found is None and row["runtime_id"] is None:
                retirement._record_nothing_started(
                    self.manager, held, f"Docker reports no container named {name}; this start started nothing")
                outcome = "not-started"
            elif found is None:
                retirement._record_absent(self.manager, held, row["runtime_id"])
                outcome = "destroyed"
            else:
                # Round 3 (C-a): A FIRST ATTACHMENT SUPERSEDES AN EARLIER START FAILURE.
                # A failure journalled before any runtime was established (the
                # adapter faulted and Docker then did not answer) does not
                # describe a start whose own container Docker now shows: it is
                # journalled as superseded, and the stage leaves `exceptional`.
                # Never for the submitting call's own failure (`failure`).
                #
                # Round 4 (C-a): DECIDED FROM THE ORIGINAL FAILURE RECORD, ON EVERY
                # TICK. The record carries the runtime the attempt named when the
                # failure was journalled. One that names none was journalled before
                # anything was attached, so the attachment supersedes it, whether
                # this call attached the container or an earlier one did and the
                # manager stopped before the supersession was journalled. A failure
                # journalled with the runtime already attached names it and stands.
                attach(found)
                outcome = "attached"
                earlier = None if failure is not None else attempts.attempt_start_failure_of(self.manager, held)
                if earlier is not None and earlier["runtime_id"] is None:
                    attempts._supersede_start_failure(self.manager, held, found["id"])
            if not returned:
                attempts._record_start_returned(self.manager, held, start)
        # WHAT A SETTLED START STILL OWES, each step decided again from the journal.
        row = attempts._require_attempt(self.manager, held)
        cancelled = intake._committed_cancellation(self.manager, row, held, attempts._fixed_assignment(row)) is not None
        nothing = row["execution_runtime"] == "destroyed" and row["runtime_id"] is None
        if row["execution_runtime"] == "destroyed" and not attempts.start_submission_returned(self.manager, row):
            # Round 3 (item 9): THE RETURN IS REPAIRED FROM THE JOURNAL, WITH OR
            # WITHOUT A RUNTIME ID. `destroyed` is recorded only by this
            # reconciler, after the submission was over and Docker answered. A
            # manager that stopped between that record and the start's recorded
            # return left a settled start that no retirement would accept; the
            # return is recorded here, so the ending below proceeds.
            attempts._record_start_returned(self.manager, held, start)
        if ((nothing and not cancelled) or (failure is not None and row["execution_runtime"] != "start-requested")) \
                and attempts.attempt_start_failure_of(self.manager, held) is None:
            # THE TYPED CAUSE STATUS SHOWS: the submitting call's own failure, or that its submitter was lost.
            attempts._record_start_failure(self.manager, held, (
                attempts._refusal_failure(failure) if isinstance(failure, ContractRefusal)
                else attempts._fault_failure(failure) if failure is not None
                else {"kind": "refusal", "category": "refused", "code": "precondition",
                      "message": f"the integration start started nothing: the process that submitted it ended before "
                                 f"it recorded the start's return, and Docker reports no container named {name}"}))
        if row["execution_runtime"] == "destroyed" and (nothing or cancelled):
            # NOTHING IS LEFT TO DECIDE: the attempt is ended here, which retains
            # its evidence and gives back its lane and capacity.
            self._end_reconciled(held)
            row = attempts._require_attempt(self.manager, held)
        return {"attempt_id": held, "start_operation_id": start, "name": name, "outcome": outcome,
                "removed": removal == "removed", "removal": removal,
                "cancellation": "committed" if cancelled else "none",
                "runtime_id": row["runtime_id"], "execution_runtime": row["execution_runtime"], "cleanup": row["cleanup"]}

    def _legacy_start(self, held, row, start):
        """The owner-settled start journalled before names were: its `runtime.start` must read back as this attempt's."""
        from baton_v12.worker_manager import attempts, oci
        from baton_v12.worker_manager.store import manager_signature
        operands = {"attempt_id": held, "labels": attempts._runtime_labels(row), "operation_id": start}
        try:
            found, document = self.manager.replay(start, manager_signature("runtime.start", operands), kind="runtime.start")
        except ContractRefusal:
            found, document = False, None
        if not found or type(document) is not dict or document.get("operation_id") != start or document.get("attempt_id") != held:
            [label] = [key + "=" + value for key, value in oci._label_pairs(operands["labels"])
                       if key == oci.LABEL_PREFIX + "runtime_attempt_id"]
            _refuse_with(f"attempt {held}'s journalled start cannot be read back as this attempt's, so its container name "
                         f"is not known and no supported command settles this start; look for its container yourself",
                         [_exit("find", [self.engine, "ps", "--all", "--no-trunc", "--filter", "label=" + label],
                                "list the containers that carry this attempt's label")])

    def _keep_log(self, attempt_id, runtime_id, after):
        """Keep a container's log before a cancellation removes it.

        Round 2 (K): NEVER SWALLOWED. A refusal (a retained log whose identity
        differs, a log the engine will not give for a container it still holds)
        leaves the reconciler as that refusal, before anything is removed or
        written; an engine that could not be asked for the log refuses too.
        """
        import subprocess
        from baton_v12.worker_manager.integration_retirement import BATON
        try:
            self._retain_runtime_log(attempt_id, runtime_id, self.retention_policy_digest)
        except ContractRefusal as refused:
            # Round 4: STILL THAT REFUSAL (K), AND ITS REPEAT IS THIS PATH'S OWN. The
            # retention owner names the integration's ending as the command to
            # repeat; here the reconciler was asked, so its Baton command is
            # replaced by the reconciler's (`after`), complete for this instance.
            held = getattr(refused, "exits", None)
            if type(held) is list:
                attach(refused, [one for one in held if (one.get("command") or [None])[0] != BATON] + list(after[1]))
            raise
        except (OSError, subprocess.TimeoutExpired) as unasked:
            _refuse_with(f"this cancelled integration's container log could not be kept ({type(unasked).__name__}), so its "
                         f"container is not removed and nothing is recorded" + after[0], after[1])

    def _end_reconciled(self, attempt_id):
        """End an attempt the reconciler settled with nothing left on any engine.

        The same ending `run` already performs for a delivery that never
        submitted a start. A HELD target is not ended here: its evidence is
        kept through the owner's own `attempt end-integration`.
        """
        from baton_v12.integration.queue import entries_of
        try:
            assignment = self._granted(attempt_id)
        except Exception:
            # 05R round 7c; 06M: a delivery that cannot be adopted or read, whatever the fault, is ended by the
            # owner's own `attempt end-integration`, over the coordinator's lease.
            return None
        if assignment is None:
            return None
        entry = next((one for one in entries_of(self.coordinator, self._target_id) if one["entry_id"] == assignment["entry_id"]), None)
        if entry is None or entry["state"] == "held":
            return None
        return self.end_stopped(attempt_id, retention_policy_digest=self.retention_policy_digest, job_id=self._jobs_bound.get(attempt_id))

    def resolve_start(self, attempt_id, *, installed=None, job_id=None):
        """`attempt resolve-start`: the same reconciler, run now. It answers only what this call did."""
        from baton_v12.worker_manager import attempts, intake, oci
        settled = self.reconcile_start(attempt_id, owner=True, installed=installed, job_id=job_id)
        if settled is not None:
            return settled
        return self._nothing_to_settle(attempt_id, attempts._require_attempt(self.manager, attempt_id))

    def _nothing_to_settle(self, attempt_id, row):
        """The reconciler's answer for an attempt it has nothing to do for: what the journal records, and no effect."""
        from baton_v12.worker_manager import attempts, intake, oci
        start = attempts._start_operation_id(row)
        cancelled = row["assignment_generation"] is not None and intake._committed_cancellation(
            self.manager, row, attempt_id, attempts._fixed_assignment(row)) is not None
        return {"attempt_id": attempt_id, "start_operation_id": start, "name": oci._runtime_name(start), "outcome": "nothing-to-settle",
                "removed": False, "removal": None, "cancellation": "committed" if cancelled else "none",
                "runtime_id": row["runtime_id"], "execution_runtime": row["execution_runtime"], "cleanup": row["cleanup"]}

    # -- observation, which starts nothing ---------------------------------

    def refresh(self, attempt_id, *, installed=None, job_id=None):
        """Ask Docker what this attempt's runtime is, through the one reconciler.

        NO START, NO CREDENTIAL, NO GUESSED QUIESCENCE. 05L-D: an integration's
        runtime is asked about by its journalled name and by nothing else
        (`reconcile_start`), so this is that call; what it adds is this
        execution's own continuation marker: dropped whenever the observation
        did not complete or left the runtime unaccountable, and DERIVED FROM
        THE RECONCILED ATTACHMENT when this execution holds none
        (`_adopt_continuation`).
        """
        held = boundaries.identity(attempt_id, "an integrator attempt id")
        # 05R: THE MANAGER'S MEASUREMENT AND STOP COME FIRST AND STAND ALONE
        # (05J's rule for the serving read, and 05J's function). They run
        # before this read adopts a delivery, nominates the target or asks
        # the engine to reconcile, so a refusal from any of those cannot keep
        # an integrator from being measured and stopped; a refusal of THEIRS
        # is raised only after the observation below was still made.
        enforcement = None
        try:
            self.temp_space_enforced(held)
        except Exception as failed:         # 06M: whatever its class, raised only after the observation below
            enforcement = failed
        try:
            # A NEVER-STARTED ATTEMPT IS NOT RECONCILED, and this check is
            # INSIDE the boundary (review 2026-09-08T02:29:59Z [P1]): a witness
            # read that raised must not leave the marker standing.
            if runtime.prior_runtime_witness(
                    self.manager, held)["execution_runtime"] == UNSTARTED:
                _refuse(f"attempt {name_value(held)} has no requested runtime "
                        f"to reconcile; its accepted axis already says "
                        f"{name_value(UNSTARTED)}",
                        category="refused", code="precondition")
            answer = self.reconcile_start(held, installed=installed, job_id=job_id)
            accountable = self._accountable(held)
            if accountable and held not in self._live:
                self._adopt_continuation(held)
        except Exception:
            # A RECONCILIATION THAT DID NOT COMPLETE ESTABLISHED NOTHING, so
            # this execution's permission to continue normally goes with it.
            self._live.pop(held, None)
            raise
        if not accountable:
            self._live.pop(held, None)
        if enforcement is not None:
            raise enforcement
        return answer

    def _adopt_continuation(self, attempt_id):
        """Round 2 (C-a): A RECONCILED ATTACHMENT IS A CONTINUATION.

        A restarted manager holds no marker for a start an earlier incarnation
        submitted, and used to hand even a complete later result to the
        interrupted hold. Docker now says whose container it is: once the
        reconciler has found the start's container under its journalled name
        with this attempt's labels and attached it, this execution continues
        it as the one that started it would. The marker is derived from
        durable facts and nothing else: the start's launch record and its
        recorded return, the attached runtime, and the delivery's own
        published assignment. It is taken while the container RUNS, or once a
        stopped one has left a result to read; a container that stopped and
        left none keeps the interrupted hold it always had, and so does a
        start journalled before names were, or a cancelled one.
        """
        from baton_v12.worker_manager import attempts, intake
        from baton_v12.worker_manager.integration_retirement import launch_record_of
        row = attempts._require_attempt(self.manager, attempt_id)
        if (row["runtime_id"] is None or row["execution_runtime"] not in ("running", "quiescent")
                or launch_record_of(self.manager, attempts._start_operation_id(row)) is None
                or not attempts.start_submission_returned(self.manager, row)
                or intake._committed_cancellation(self.manager, row, attempt_id, attempts._fixed_assignment(row)) is not None):
            return
        delivery = runtime.adopt_delivery(self._delivery_home, attempt_id=attempt_id, workspace_group=self.workspace_group)
        assignment = runtime.published_assignment(delivery) if delivery is not None else None
        if assignment is None:
            return
        if row["execution_runtime"] != "running" and runtime.observed_delivery(delivery, assignment)["state"] != "answered":
            return
        self._live[attempt_id] = {"assignment": dict(assignment), "delivery_root": os.path.dirname(delivery.root)}

    def observed(self, attempt_id, assignment):
        """Read-only status: what the delivery says and what the runtime is.

        IT PERFORMS NONE OF THE THREE ACTS. No activation, no reconciliation
        write, no settlement, and no ordinary-worker exchange terminal is
        fabricated for a workload that publishes its own typed result.
        """
        held = boundaries.identity(attempt_id, "an integrator attempt id")
        delivery = runtime.adopt_delivery(
            self._delivery_home, attempt_id=held,
            workspace_group=self.workspace_group)
        witness = runtime.prior_runtime_witness(self.manager, held)
        seen = (None if delivery is None
                else runtime.observed_delivery(delivery, assignment))
        return {"attempt_id": held, "execution_runtime":
                witness["execution_runtime"],
                "delivery": None if delivery is None else {
                    "assignment_root": delivery.assignment_root,
                    "result_root": delivery.result_root},
                "observed": seen,
                "continuable": self.may_continue(assignment, delivery)}

    def may_continue(self, assignment, delivery=None):
        """Whether THIS execution started exactly this assignment's runtime.

        LOCAL BOOKKEEPING, AND THE WHOLE OF IT. It is true only for an
        assignment this process started, compared whole, over the same
        delivery root; it is false after a restart because the marker is in
        memory; and it is false once `refresh` has seen an uncertain runtime.
        A true answer authorizes a caller to select the NORMAL continuation
        operation, which then re-proves the grant, the assignment and the
        runtime for itself -- so this is never a substitute for any of them.
        """
        held = self._live.get(assignment.get("attempt_id"))
        if held is None or held["assignment"] != dict(assignment):
            return False
        if delivery is not None \
                and os.path.dirname(delivery.root) != held["delivery_root"]:
            return False
        return True

    def forget(self, attempt_id):
        """Drop this execution's marker without touching durable state."""
        self._live.pop(attempt_id, None)

    # -- composition helpers ------------------------------------------------

    def _configured_target(self):
        """This port's ONE target, from configuration and nothing else.

        The identity is the configured one and the directory is the configured
        one; what is read afresh each time is the directory's own identity, so
        a place re-pointed since construction refuses at the boundary instead
        of being bound because it was proved once.
        """
        return oci_delivery.integration_target(
            self._target_id,
            source_boundary.nominate_source(self._target_place))

    def _observing_adapter(self, attempt_id):
        """One adapter over the ADOPTED plan, for observation only.

        Review 2026-09-08T02:07:47Z [P1]: this resolved the delivery root and
        the target identity out of the live MARKER, so a port that had
        correctly lost its marker -- a restart, or an uncertain runtime -- also
        lost the ability to look at the runtime it most needed to look at.
        Observation is configured, continuation is earned, and they are not the
        same permission.
        """
        delivery = runtime.adopt_delivery(
            self._delivery_home, attempt_id=attempt_id,
            workspace_group=self.workspace_group)
        if delivery is None:
            _refuse(f"attempt {name_value(attempt_id)} has no integration "
                    f"delivery to observe", category="refused",
                    code="precondition")
        recovered = oci_delivery.adopt_mount_boundary(
            self.manager, delivery=delivery, target=self._configured_target(),
            workspace_group=self.workspace_group)
        return OciAdapter(
            self.engine, self.engine_run, identity=dict(self.identity),
            assignment_roots=assignment_workspace(
                self.workspace_group, self._storage, attempt_id,
                control=self.manager),
            posture="execution",
            workspace_group=self.workspace_group, network=self.network,
            integration_delivery=recovered)


# ---------------------------------------------------------------------------
# W161230 slice2, CHECKPOINT A.3: the preparation's own child Work.
#
# THIS IS ORDINARY WORKER COORDINATION AND NOTHING NEW. Every step below is an
# existing owned operation -- `record_preparation_intent`, `Authority.create_work`,
# `issue_offer`, `submit_claim`, `assignment_of`, `admit_integration_execution`.
# What this class contributes is the ORDER, and the refusals that hold it.

from baton_v12.job_manager.integration_capacity import (       # noqa: E402
    admit_integration_execution, integration_capacity_of,
    preparation_intent_of, record_preparation_intent)
from baton_v12.worker_manager.attempts import (                 # noqa: E402
    activate_assignment, assignment_of)
from baton_v12.worker_manager.offers import (                  # noqa: E402
    claimed_offers_for, issue_offer, submit_claim)

PREPARATION_PHASE = "prepare"


def _admissible(assignment):
    """The Worker Manager\'s fixed assignment, in the shape ADMISSION reads.

    REVIEW claim168292 corrected my diagnosis, and the correction matters:
    activation SUCCEEDS. What refused was capacity admission, because
    `assignment_of` answers a FLAT row -- `authority_uuid`, `work_id`,
    `participant`, `generation` -- while `admit_integration_execution` reads a
    nested `work_ref`. Two owned readers describing one assignment in two
    shapes is an ordinary impedance mismatch, not a missing capability, and
    `CapacityCase.claim_of` already maps it exactly this way.

    IT IS A LOSSLESS RENAME AND NOTHING ELSE. Every value comes from the
    manager\'s own answer; nothing here defaults, derives or fills in a member
    the manager did not fix. That is the whole reason this is safe to do in
    the composition: it is not deciding anything.
    """
    return {"work_ref": {"authority_uuid": assignment["authority_uuid"],
                         "work_id": assignment["work_id"]},
            "participant": assignment["participant"],
            "generation": assignment["generation"]}


# W161230 A.4: THE CAUSAL SEQUENCE A PREPARATION IS ASKED FOR, in its order.
# Stated here rather than imported from `stage_execution._CausalObserver`: that
# owner RUNS the sequence on the coordinator host and this composition exists to
# move it to the worker, so importing its order would tie the request to the
# module the managed branch must not reach. The two are held equal by the
# worker's own conformance cases rather than by this comment.
CAUSAL_COMMANDS = ("combined", "base", "isolated")


def preparation_identities(orchestration_id):
    """The child's attempt, Work and offer identities, DERIVED from the one
    orchestration rather than minted.

    A RESTART MUST REACH THE SAME THREE. `record_preparation_intent` already
    derives the Work operation id so an interrupted creation resumes; identities
    minted fresh on a second sweep would make that protection pointless by
    naming a different child each time. So they are a pure function of the
    orchestration, and two sweeps of one orchestration ask for one child.
    """
    boundaries.identity(orchestration_id, "an orchestration id")
    from baton_v12.contracts import digest

    identity = "prepare-" + digest(orchestration_id)[7:]
    return {"execution_attempt_id": identity,
            "execution_offer_id": identity + "-offer"}


def _accepted_paths(accepted):
    """The accepted checkpoint's path set, read WHERE ITS OWNER KEEPS IT.

    `review_cycles.integration_checkpoint` nests it under `evidence`, beside
    the base and the head this request already reads from there. Reading it at
    the top level -- as the first form did -- is a field that owner never
    answers with.
    """
    held = boundaries.document(accepted, "an accepted integration checkpoint")
    evidence = held.get("evidence")
    if type(evidence) is not dict or "path_set_digest" not in evidence:
        _refuse(f"this accepted checkpoint carries no evidence path set; a "
                f"preparation runs the paths an accepted verdict authorized "
                f"and there is none to name",
                category="integrity", code="schema")
    return evidence["path_set_digest"]


def preparation_child_work(authority_uuid, orchestration_id):
    """The child Work identity a FIRST sweep composes.

    DERIVED SO A CRASH BEFORE THE INTENT COMMITS STILL REACHES ONE NAME. Once
    the intent exists it is authoritative and this is not consulted again --
    `_preserved` refuses operands naming any other child -- but the window
    before that commit is real, and a minted identity would make two sweeps in
    it ask for two children.

    IT CARRIES THE AUTHORITY'S OWN PREFIX because a Work id that does not is
    refused by the manifest rules a frozen result is held to.
    """
    from baton_v12.contracts import digest

    boundaries.text(authority_uuid, "an authority uuid")
    boundaries.identity(orchestration_id, "an orchestration id")
    # THE AUTHORITY'S OWN GRAMMAR, not a readable one of mine. Measured on the
    # real traversal: `create_work` refused
    # `0000000a-integration-attempt-…` because "a Work id is the full
    # canonical <8 hex>-W<positive> identity and a local selector is not one".
    # So the orchestration is carried as a DERIVED POSITIVE NUMBER rather than
    # spelled into the id -- still a pure function of the orchestration, so a
    # resumed sweep reaches the same child, and still inside the grammar its
    # owner enforces.
    held = int(digest(orchestration_id)[len("sha256:"):][:12], 16)
    return boundaries.identity(
        f"{authority_uuid[:8]}-W{held + 1}", "a preparation child Work id")


def preparation_operands(*, orchestration_id, execution_work_id,
                         execution_route, participant, accepted, proposal_id,
                         canonical_target_id, job_id, line_id,
                         target_revision, test_scope_digest, harness_digest,
                         profile_digest, policy_digest, profile_name,
                         apply_task_digest, limits, published, published_root,
                         accept, identity, contract=None):
    """One managed preparation's operands, composed from OWNER ANSWERS.

    EVERY OPERAND HERE IS SOMEBODY ELSE'S ANSWER. `accepted` is the development
    line's own integration checkpoint, so the base and the candidate are the
    evidence that checkpoint carries rather than revisions this composition
    chose; `proposal_id` is what the producer actually published; the target
    revision is the Authority's canonical one at the moment the intent is
    committed, PINNED here because a preparation is about an immutable snapshot
    and a target that moves later does not retarget a run that started;
    `limits` is the Job's own resolved configuration; and `published` is the
    measurement `compose_preparation_input` took over the bundle it wrote --
    the one operand a caller must not supply, because supplying it would assert
    a measurement it did not take.

    THE TWO AUTHORITY DIGESTS COME FROM TWO DIFFERENT OWNERS, and review
    claim169146 is why that is written out. The first form read
    `accepted["path_set_digest"]` and `accepted["test_scope_digest"]` off the
    checkpoint, and my fixture invented both at the top level -- so the
    mismatch was invisible. The REAL `review_cycles.integration_checkpoint`
    answers `line_id`, `checkpoint_id`, `verdict_id`, `checkpoint_digest` and
    `evidence`: the path set is NESTED IN THE EVIDENCE, and there is no test
    scope on a checkpoint at all. So the path set is read where its owner keeps
    it, and the test scope is a SEPARATE OPERAND resolved from the selected
    configuration -- the required-test selection's own task digest. Inventing a
    checkpoint field, or widening that owner's generic answer to suit this
    composition, would have been the wrong repair in either direction.

    THE TASK DIGEST IS THE REQUEST'S OWN NAME. A membership's `task_digest` is
    what a later adoption compares the task against, and deriving it from the
    request means the plan and the request cannot disagree about what was asked
    for. The apply's is the caller's, because the apply is a different act this
    preparation does not describe.
    """
    from baton_v12.integration import managed_execution

    request = managed_execution.preparation_request(
        orchestration_id=orchestration_id,
        canonical_target_id=canonical_target_id, job_id=job_id,
        line_id=line_id, source_proposal_id=proposal_id,
        source={"base": accepted["evidence"]["base"],
                "candidate": accepted["evidence"]["head"],
                "target_revision": target_revision},
        authority={"path_set_digest": _accepted_paths(accepted),
                   "test_scope_digest": test_scope_digest},
        harness_digest=harness_digest, profile_digest=profile_digest,
        input_digest=published["input_digest"],
        execution_limits=limits, commands=list(CAUSAL_COMMANDS))
    if published["request"] != request:
        _refuse(f"the published input names a request this composition does "
                f"not produce; the bundle a worker reads and the request its "
                f"intent commits are one document",
                category="integrity", code="schema")
    held = preparation_identities(orchestration_id)
    return {"orchestration_id": orchestration_id,
            "execution_work_id": execution_work_id,
            "execution_route": execution_route,
            "participant": participant,
            "task_digest": managed_execution.request_digest(request),
            "apply_task_digest": apply_task_digest,
            "input_digest": published["input_digest"],
            "profile_digest": profile_digest,
            "policy_digest": policy_digest,
            "profile_name": profile_name,
            "contract": contract,
            # THE DURABLE ROOT THIS REQUEST WAS PUBLISHED TO, carried so a
            # later sweep can RECOVER it rather than compose a second one.
            # Review claim169347: the first form answered no root at all, so
            # `_recovered` had nothing to read and passed the recomposed
            # request straight through to a digest comparison it could only
            # fail once the target moved.
            "published_root": boundaries.text(published_root,
                                              "a published input root"),
            # THE WORKER'S OWN ACCEPTANCE, carried rather than performed here.
            "accept": accept,
            # AND THE IDENTITY ITS RUNTIME ATTEMPT IS RECORDED UNDER, which is
            # the configured child worker's and nothing this composition made.
            "identity": dict(identity),
            "request": request, **held}


class ChildAcceptance:
    """The WORKER's acceptance of the preparation offer, reusing the ordinary
    one.

    REVIEW claim169913 NAMED THE SHAPE AND IT IS `_SingleWorker`'s. That worker
    binds the one admissible intent before a bearer can be minted -- offer,
    attempt, Work and participant -- and `delivered` fences the ISSUED offer
    against exactly those four before calling the public `accept_offer` with
    the issued bearer and its own manifest's Work reference. This is that, for
    the child: an unconditional callback would accept whatever arrived, which
    is the fabricated half-handshake `PreparationExecution` refuses to produce
    itself.

    ACCEPTANCE IS A PARTICIPANT CAPABILITY BOUNDARY, NOT A PLACE. It does not
    have to originate inside the later workload process -- `JudgmentExecution`
    already drives a separate execution through these same operations -- and
    what makes it the worker's act is that it is fenced to the worker's own
    expected identities and carries the bearer only that worker was issued.

    IT IS NOT THE PARENT'S RECEIPT. Nothing here settles, reads or reuses the
    parent's offer; the child's acceptance is about the child's own four.
    """

    __slots__ = ("_control", "_port", "_expected", "_work_ref", "_now")

    def __init__(self, *, control, port, expected, work_ref, now):
        self._control = control
        self._port = port
        self._expected = dict(expected)
        self._work_ref = dict(work_ref)
        self._now = now

    def __call__(self, issued):
        from baton_v12.worker_manager import accept_offer

        held = boundaries.document(issued, "the issued preparation offer")
        for member, value in self._expected.items():
            if held.get(member) != value:
                _denied(f"the issued offer's {member} is "
                        f"{name_value(held.get(member))} and this preparation "
                        f"was admitted for {name_value(value)}; an acceptance "
                        f"is fenced to the offer its own admission bound")
        bearer = held.get("bearer")
        if not bearer:
            _denied("the issued preparation offer carries no bearer; an "
                    "acceptance delivers the credential that offer minted and "
                    "there is none to deliver")
        return accept_offer(
            self._control, self._port, offer_id=held["offer_id"],
            decision="accept", bearer=bearer, now=self._now(),
            runtime_attempt_id=held["runtime_attempt_id"],
            work_ref=dict(self._work_ref))


class PreparationAdmission:
    """W161230 A.4: the RESERVED-BEFORE-PARENT-OFFER interception.

    THE PLACEMENT IS THE CONTRACT, and review claim168871 corrected mine. I had
    proposed doing this in `stage_execution.Integration.reconciled`, which is
    too late on the ordinary Job path: `manager._launch` drives only stages
    whose state is already `claimed`, so by the time `reconciled` runs the
    parent has taken this actor's one Authority claim slot -- and a principal
    holds ONE live claim, so the child preparation could never be claimed
    beside it. `scheduler.PooledManagerOperations.admit` calls
    `_allocation(stage, create=True)` and only THEN the selected worker's
    `admit`, so wrapping that worker is the one place where the reservation
    exists and the parent offer does not.

    IT IS TRANSPARENT WHEN NOTHING SELECTS IT. A deployment that configures no
    managed preparation gets the operations it always had, method for method.
    That is deliberate rather than defensive: this wrapper sits on the path
    every integration stage takes, and a composition that changed behaviour for
    deployments that did not ask for it would be a migration nobody selected.

    THE PARENT IS DEFERRED, NEVER SETTLED. When preparation is selected and
    admitted, this raises a NONDURABLE `ContractRefusal` and issues no parent
    offer. `manager._delegate` reads exactly that -- an ordinary refusal with no
    canonical receipt -- as `deferred`, leaves the act owed and asks again on a
    later sweep. What this must never do is return normally without that
    receipt: `_delegate` treats a successful return with no journalled offer as
    an integrity fault, and it is right to.
    """

    __slots__ = ("_operations", "_preparation")

    def __init__(self, operations, preparation=None):
        self._operations = operations
        self._preparation = preparation

    def admit(self, stage, job):
        if self._preparation is None:
            return self._operations.admit(stage, job)
        return self._preparation.admit(self._operations, stage, job)

    def clean_up_cancelled(self, stage, job=None, *, reason, release_held=False):
        """06A: a cancelled attempt's cleanup; for a managed integration, its
        preparation and apply workers and then its lease and capacity
        (`ManagedPreparation.clean_up`)."""
        if self._preparation is None or stage.get("kind") != "integration":
            return self._operations.clean_up_cancelled(stage, job, reason=reason)
        return self._preparation.clean_up(self._operations, stage, job, reason, release_held=release_held)

    def close(self):
        if self._preparation is not None:
            self._preparation.close()
        close = getattr(self._operations, "close", None)
        if close is not None:
            return close()
        return None

    def __getattr__(self, name):
        # EVERY OTHER ACT IS THE ORDINARY ONE. `claim`, `launch`, `dispatch`,
        # `conclude`, `observe` and `refresh_runtime` belong to the composed
        # worker and this adds nothing to them; forwarding by attribute rather
        # than by a written-out list is what keeps a member added there from
        # silently disappearing here.
        return getattr(self._operations, name)


def prepare_managed_parent(operations, stage, job):
    """Activate the existing parent offer before publication, starting nothing."""
    worker = operations._worker
    worker._matches(stage, job)
    row = worker._claim(stage)
    given = worker.given
    record_attempt(worker.control, attempt_id=stage["attempt_id"],
                   adapter_name=given["adapter_name"], adapter_digest=given["adapter_digest"],
                   profile_digest=given["profile_digest"], input_digest=given["input_manifest"]["manifest_digest"],
                   policy_digest=given["policy_digest"], image_digest=given["image_digest"],
                   toolchain_digest=given["input_manifest"]["toolchain_digest"])
    expect = {"work_ref": {"authority_uuid": row["authority_uuid"], "work_id": row["work_id"]},
              "participant": row["participant"], "generation": row["claim_generation"]}
    activate_assignment(worker.control, worker.port, attempt_id=stage["attempt_id"], expect=expect)
    return expect


class ManagedApplyRuntime:
    """The parent's ordinary runtime with a private managed source and ending."""

    def __init__(self, deployment, parent_operations, request, source):
        from . import single_worker

        self.deployment = deployment
        self.request = request
        worker = parent_operations._worker
        given = dict(deployment.integration_served(request["job_id"]), source_nomination=source)
        self.operations = single_worker.worker_operations(
            given, deployment.control, deployment.authority, worker.credential_provider,
            engine_run=worker.engine, clock=worker.clock, stage=self, dispose=lambda: None,
            execution_context=single_worker.job_execution_reader(deployment.jobs))

    def close(self):
        self.operations.close()

    def mount(self, worker, stage, roots, preparing=None):
        """The apply runtime's boundary over the roots the caller allocated.

        W285465, and the operand is TAKEN AND NOT USED, which is a statement rather than an
        oversight: `single_worker` forwards the acting preparation window to every stage owner
        because the line/checkpoint owner needs it to re-prepare under its own capability. This
        owner prepares nothing -- it composes the source boundary over the pair it was handed,
        which was already allocated under that very window -- so it neither adopts nor mints,
        and a forwarded capability it ignored is exactly the right amount of authority for it
        to hold. Before this signature took the operand the forward was a `TypeError` on every
        managed apply, which is how the whole family read as broken.
        """
        del preparing
        return {"roots": roots, "boundary": source_boundary.compose_source_boundary(
            worker.given["source_nomination"], roots, worker.given["workspace_capacity"])}

    def historical(self, stage, assignment):
        from baton_v12.worker_manager import attempt_runtime_of
        state = attempt_runtime_of(self.deployment.control, stage["attempt_id"])
        if state is not None and state["cleanup"] in ("complete", "retained"):
            return {"attempt_id": stage["attempt_id"], "assignment": assignment}
        return None

    def end(self, worker, stage, job, context):
        from baton_v12.worker_manager import (observe, reconcile_runtime, request_freeze, request_intake,
                                              decide_retention, authorize_cleanup, load_manifest, attempt_runtime_of)
        from baton_v12.job_manager.integration_capacity import begin_integration_ending, end_integration_execution
        from baton_v12.integration import managed_execution, reconciliation
        from . import integration_bundle

        attempt = stage["attempt_id"]
        control = self.deployment.control
        state = attempt_runtime_of(control, attempt)
        if state["cleanup"] not in ("complete", "retained"):
            adapter = context["adapter"]
            stopped = adapter.stop({"runtime_id": state["runtime_id"], "operation_id": "managed-apply-quiesce:" + attempt})
            if stopped.get("state") != "quiescent":
                _denied("the managed apply runtime has not positively stopped writing")
            reconcile_runtime(control, adapter, attempt_id=attempt)
            observe(control, attempt_id=attempt, axis="worker_disposition", value=context["disposition"])
            frozen = request_freeze(control, worker.port, adapter, attempt_id=attempt, disposition=context["disposition"])
            sealed = load_manifest(control, frozen["manifest_digest"], "resultManifest")
            if sealed["completion_manifest_digest"] != context["terminal"]["manifest_digest"]:
                _denied("the managed apply terminal and sealed completion disagree")
            receipt = request_intake(control, worker.port, adapter, attempt_id=attempt)
            decide_retention(control, worker.port, adapter, attempt_id=attempt,
                             artifact_ids=[one["artifact_id"] for one in receipt["artifacts"]],
                             disposition=worker.given["retention_disposition"], retention_policy_digest=worker.given["retention_policy_digest"])
            # The root stays open (and therefore unreleasable) until the
            # target, result and parent route have a final owned account.
            worker.session.cancel({"expect": context["assignment"], "operation_id": "managed-apply-fence:" + attempt,
                                   "reason": "managed apply collected; final settlement owed"})
            authorize_cleanup(control, worker.port, adapter, attempt_id=attempt, retention_policy_digest=worker.given["retention_policy_digest"])
        report, collected = integration_bundle.retained_apply_report(control, self.request)
        task = self.request["task"]
        if report["status"] is None:
            _denied(f"managed apply {attempt} retained a report without a command status; manual inspection is required and its root remains held")
        account = managed_execution.collected_report(task, kind="measured",
                                                     completed=[{"name": "post-import", "status": report["status"]}],
                                                     not_run=[], status=report["status"], tag=report["tag"])
        result = managed_execution.managed_result(task, account, collected=collected)
        reconciliation.attach_managed_phase(self.deployment.integration, managed_result_id=self.request["managed_result_id"], task=task, result=result)
        succeeded = report["status"] == 0 and report["unchanged"]
        end_integration_execution(self.deployment.jobs, control, execution_attempt_id=attempt,
                                  outcome="succeeded" if succeeded else "failed", exclusion="runtime-destroyed")
        return {"report": report, "collected": collected, "succeeded": succeeded}

    def poll(self, stage, job):
        operations = self.operations
        view = operations.observe(stage)
        state = view["runtime"]
        if state is not None and state["cleanup"] in ("complete", "retained"):
            return operations.conclude(stage, job)
        if view["start_failure"] is not None or view["preparation_failure"] is not None:
            _denied_over(self.deployment.control, stage["attempt_id"], f"managed apply {stage['attempt_id']} requires its recorded failure ending; no replacement start is permitted")
        if state is None or state["runtime_id"] is None:
            operations.launch(stage, job)
        operations.dispatch(stage, job)
        operations.refresh_runtime(stage)
        terminal = (operations.observe(stage)["exchange"] or {}).get("terminal")
        if terminal is None:
            return None
        if terminal["ending"] != "answered":
            _denied("the managed apply did not answer its ordinary command")
        return operations.conclude(stage, job)


class ManagedPreparation:
    """The act the wrapper performs when a deployment selects preparation.

    ADMISSION FIRST, IN THE ORDER THE ACCEPTED DESIGN FIXES: the reservation
    is read from its own owner, the capacity root and its two-phase plan are
    registered against that allocation, and `PreparationExecution` commits the
    intent, creates the child Work, issues and claims its offer, activates the
    assignment and admits the capacity -- all before anything starts and before
    the parent offer exists.

    THE APPLY MEMBER NAMES THE PARENT'S OWN IDENTITIES and invents none. The
    episode owner mints `offer_id` when it opens the episode, well before the
    Worker Manager issues that offer, so naming it here is reading a committed
    fact rather than predicting one. An apply planned under any other identity
    would be capacity nobody could match to the stage that spends it.

    AN ALREADY-CLAIMED PARENT REFUSES MANAGED CONVERSION. A stage whose parent
    already holds the claim has already taken this principal's one slot; the
    honest answer is that it stays on its recorded legacy path, not that this
    releases and reclaims it to make room.
    """

    __slots__ = ("_jobs", "_control", "_authority", "_port", "_mint",
                 "_orchestration", "_operands", "_runtime", "started", "adopted")

    def __init__(self, *, jobs, control, authority, port, mint_bearer,
                 orchestration, operands, runtime=None):
        self._jobs = jobs
        self._control = control
        self._authority = authority
        self._port = port
        self._mint = mint_bearer
        # WHICH ORCHESTRATION THIS STAGE IS, answered cheaply and WITHOUT
        # resolving anything. Review claim169347: the committed intent has to
        # be consulted BEFORE the resolver runs, and the resolver was what
        # answered the orchestration id -- so the branch could not happen
        # until after the very work it exists to skip.
        self._orchestration = orchestration
        # THE PER-STAGE OPERANDS ARE RESOLVED BY THE COMPOSER, not here. What
        # a preparation is ABOUT -- the accepted snapshot, the harness, the
        # Job's limits -- is the coordinator's to resolve from its own owners,
        # and a wrapper that reached for them would be a second resolver.
        self._operands = operands
        self.started = []
        self.adopted = {}
        self._runtime = runtime

    def close(self):
        if self._runtime is not None:
            self._runtime.close()

    def admit(self, operations, stage, job):
        from baton_v12.job_manager.integration_capacity import (
            preparation_intent_of, register_integration_capacity,
            recover_preparation_reservation, failed_integration_of,
            settle_failed_integration)
        from baton_v12.job_manager.scheduler import allocation_of

        allocation = allocation_of(self._jobs, stage["attempt_id"])
        if allocation is None:
            _denied("this stage holds no scheduler allocation; a managed "
                    "preparation runs inside the reservation its parent "
                    "already owns, and there is none to run inside")
        failed = failed_integration_of(self._jobs, allocation["stage_id"], allocation["episode"])
        if failed is not None:
            settle_failed_integration(self._jobs, self._control, orchestration_id=failed["orchestration_id"], phase=failed["phase"])
            # Round 4 (G3b): A REPLAY SAYS WHAT THE FIRST PASS SAID. A
            # settlement cut after the failed account was written resumes
            # HERE, not at the branch below that ended the preparation, so
            # a preparation that ended on its temp space raises the same
            # refusal with the same re-run exit from this branch too.
            from baton_v12.job_manager import temp_space_ledger
            if failed["phase"] == "prepare" and temp_space_ledger.failure_of(self._jobs, failed["execution_attempt_id"]) is not None:
                raise preparation_ended(self._jobs, failed["orchestration_id"], stage["job_id"], failed["execution_attempt_id"])
            _denied_over(self._control, failed["execution_attempt_id"], "this managed integration has settled its recorded failure")
        if stage.get("state") == "claimed":
            _denied("this stage is already claimed, so its parent holds this "
                    "principal's one live Authority claim; a managed "
                    "preparation cannot be claimed beside it and this stage "
                    "stays on its recorded legacy path")
        # THE INTENT DECIDES WHICH WAY THIS GOES, and it is read FIRST so a
        # resumed sweep RECOVERS instead of resolving a fresh target it would
        # then be refused for.
        intent = preparation_intent_of(self._jobs,
                                       self._orchestration(stage, job))
        held = self._preserved(intent, self._operands(stage, job, intent))
        if self._runtime is not None:
            held = self._runtime.configure(held)
        # A KNOWN FAILED START IS ENDED BEFORE ANYTHING ELSE. It has to be
        # here: `prepare`'s intent replay refuses the `recovery-required`
        # allocation this failure produced, so a sweep that fell through would
        # defer forever with a live worker still running.
        if intent is not None and self._runtime is not None \
                and self._failed_start(intent, held):
            settle_failed_integration(self._jobs, self._control, orchestration_id=intent["orchestration_id"], phase="prepare")
            # 05R round 7 (F6): with the remedy the child's record holds, on every admission that meets it.
            _denied_over(self._control, held["execution_attempt_id"],
                    f"the managed preparation for "
                    f"{name_value(intent['orchestration_id'])} failed its "
                    f"start after creating a runtime; that execution is ended "
                    f"and the parent has settled exceptionally")
        # 05R: AND SO IS A PREPARATION THE MANAGER STOPPED OVER ITS TEMP SPACE,
        # for the same reason: every later poll of it is refused by the
        # temp-space gate, so a sweep that fell through would defer forever.
        if intent is not None and self._runtime is not None \
                and self._over_temp_space(intent, held):
            settle_failed_integration(self._jobs, self._control, orchestration_id=intent["orchestration_id"], phase="prepare")
            raise preparation_ended(self._jobs, intent["orchestration_id"], stage["job_id"], held["execution_attempt_id"])
        plan = self.planned(stage, held)
        if intent is None and allocation["allocation_state"] == "recovery-required":
            recover_preparation_reservation(
                self._jobs, self._control, self._authority,
                orchestration_id=held["orchestration_id"])
        register_integration_capacity(
            self._jobs, orchestration_id=held["orchestration_id"],
            root_assignment_id=allocation["assignment_id"],
            authority_uuid=self._jobs.authority_uuid, plan=plan)
        execution = PreparationExecution(
            jobs=self._jobs, manager=self._control, control=self._control,
            authority=self._authority, port=self._port,
            mint_bearer=self._mint)
        answered = execution.prepare(
            orchestration_id=held["orchestration_id"],
            root_assignment_id=allocation["assignment_id"],
            request=held["request"], plan=plan,
            execution_work_id=held["execution_work_id"],
            execution_route=held["execution_route"],
            policy_digest=held["policy_digest"],
            profile_name=held["profile_name"],
            accept=held["accept"], identity=held["identity"],
            # W285465 review 2026-09-28T12-37-18Z: THE CONFIGURED MANIFEST TRAVELS to the
            # admission, which derives the Job identity from it and verifies the exact runtime
            # digest against the attempt record.
            input_manifest=held["runtime_configuration"]["input_manifest"],
            contract=held.get("contract"),
            admit=(None if self._runtime is None else
                   lambda: self._runtime.admit(held)),
            gate=(None if getattr(self._runtime, "gate", None) is None else
                  lambda: self._runtime.gate(held, stage)))
        self.started.append(answered)
        if self._runtime is not None:
            result = self._runtime.poll(held, stage, job, execution)
            if result is not None:
                self.adopted[held["orchestration_id"]] = result
                if self._runtime.parent_ready(held, stage, job):
                    return operations.admit(stage, job)
        # AND THE PARENT IS DEFERRED WITH NO RECEIPT. Nondurable on purpose:
        # nothing about the parent was journalled, so `_delegate` records this
        # as `deferred`, the admit stays owed, and a later sweep asks again
        # once the preparation has ended.
        raise ContractRefusal(
            "refused", "precondition",
            f"stage {name_value(stage['stage_id'])} is preparing under "
            f"orchestration {name_value(held['orchestration_id'])}; the parent "
            f"offer is not issued while the same actor holds this "
            f"reservation's preparation, and this admit stays owed")

    def clean_up(self, operations, stage, job, reason, *, release_held=False):
        """06A (H1): A CANCELLED RUN'S MANAGED INTEGRATION, CLEANED UP IN ORDER.

        Its preparation worker (`PreparationRuntime.ended_by_cancellation`) and
        its apply worker (the stage's own attempt, `clean_up_cancelled`) are
        found by their Docker labels, stopped and removed by id, and their
        custody returned. Then its target entry: queued or leased, refused
        under its own grant (the target unchanged; a planned membership's lease
        with it). Then each live membership ended, admission closed and the
        reservation released: `released`. Two things are NOT done here and stay
        a nondurable refusal (`pending`; status names the command):
          * an apply whose target already carries its publication is never
            undone; the integration's own recovery settles its entry and lease;
          * an apply held for inspection (recovery could not prove its effect,
            so the target is blocked) keeps everything until the owner's
            `attempt end-integration` (`release_held`): its lease is abandoned,
            the target keeps its block and evidence, and the rest is released."""
        from baton_v12.job_manager.integration_capacity import (
            LIVE_MEMBER_STATES, begin_integration_ending, end_integration_execution,
            integration_capacity_of, preparation_intent_of, root_of_allocation)
        from baton_v12.job_manager.scheduler import allocation_of, release
        from baton_v12.worker_manager import attempt_runtime_of

        allocation = allocation_of(self._jobs, stage["attempt_id"])
        root = None if allocation is None or self._runtime is None else root_of_allocation(self._jobs, allocation["assignment_id"])
        if root is None:
            return operations.clean_up_cancelled(stage, job, reason=reason)   # no managed capacity: its own attempt only
        orchestration = root["orchestration_id"]
        members = {one["phase"]: one for one in integration_capacity_of(self._jobs, orchestration)["members"]}
        preparation = members.get(PREPARATION_PHASE)
        if preparation is not None and preparation["state"] != "planned":
            intent = preparation_intent_of(self._jobs, orchestration)
            held = self._runtime.configure(self._preserved(intent, self._operands(stage, job, intent)))
            exclusion = self._runtime.ended_by_cancellation(held, reason)
            if preparation["state"] in LIVE_MEMBER_STATES:
                end_integration_execution(self._jobs, self._control, execution_attempt_id=preparation["execution_attempt_id"],
                                          outcome="failed", exclusion=exclusion, port=self._port)
        # Its runtime-quiescence gate stays for the integration's own recovery when the target carries the publication
        # (asked once the runtime is gone); an apply that never published is settled here, its gate with it.
        own = operations.clean_up_cancelled(stage, job, reason=reason,
                                            keep_gate=lambda: self._runtime.published_apply(orchestration))
        if own is not None and own["state"] != "released":
            raise ContractRefusal("refused", "precondition",
                                  f"cancelled managed apply {stage['attempt_id']}: {own.get('why')}; its capacity stays "
                                  f"held and the serving manager asks Docker again on its next tick")
        apply = members.get("apply")
        state = attempt_runtime_of(self._control, stage["attempt_id"])
        exclusion = "fenced-before-start" if state is None or state["runtime_id"] is None else "runtime-destroyed"
        published = self._runtime.published_apply(orchestration)
        held = self._runtime.release_apply_hold(stage, orchestration, reason, published=published, release_held=release_held)
        if held == "published":
            raise ContractRefusal("refused", "precondition",
                                  f"cancelled managed apply {stage['attempt_id']}: its target already carries its publication, "
                                  f"which is never undone; the integration's own recovery settles its entry and lease")
        if held == "held":
            raise ContractRefusal("refused", "precondition",
                                  f"cancelled managed apply {stage['attempt_id']}: held for inspection (its recovery could not "
                                  f"prove whether it applied, so its target is blocked); `attempt end-integration --attempt "
                                  f"{stage['attempt_id']}` releases its lease and capacity and keeps the target's block")
        if apply is not None and apply["state"] in LIVE_MEMBER_STATES:
            end_integration_execution(
                self._jobs, self._control, execution_attempt_id=apply["execution_attempt_id"],
                outcome="succeeded" if published and exclusion == "runtime-destroyed" else "failed",
                exclusion=exclusion, port=self._port)
        if integration_capacity_of(self._jobs, orchestration)["root"]["lifecycle"] == "open":
            begin_integration_ending(self._jobs, orchestration_id=orchestration, reason="job cancelled: " + reason)
        if allocation_of(self._jobs, allocation["assignment_id"])["allocation_state"] != "released":
            release(self._jobs, allocation["assignment_id"], "job-cancelled")
        return {"state": "released", "acted": True, "orchestration_id": orchestration, "attempt_id": stage["attempt_id"]}

    def _failed_start(self, intent, held):
        """END A START THAT FAILED AFTER CREATING A RUNTIME, before anything
        else this sweep would do.

        Review claim172256 measured what my previous reading got wrong. A
        RuntimeError out of the adapter is NOT an unknown start: this manager
        already asked and identified the runtime --
        `attempts.request_runtime_start` catches the engine exception, calls
        `_settled_and_recorded`, and that atomically attaches the exact runtime
        beside a durable `runtime.start-failed` record. So there is a KNOWN
        live worker, cleanup pending, and calling it "uncertain" left it
        running while the parent deferred forever.

        WHY IT RUNS HERE rather than in `poll`: a later sweep re-enters
        `PreparationExecution.prepare`, whose intent replay reaches capacity's
        parent facts and refuses the `recovery-required` allocation outside the
        narrow pre-intent exception -- so `poll` is never reached again. The
        ending therefore has to be composed before the ordinary admission and
        before any re-deciding of intent.

        THE ORDER IS THE GENERIC OWNERS' OWN, not a new one:
          1. FENCE AT THE AUTHORITY. `authorize_failed_start_cleanup` refuses
             while the assignment is still live, and says why -- a runtime
             stopped first would be torn out from under an assignment the
             authority still believes is executing. `cancel` is that fence.
          2. THEN the failed-start cleanup, authorized by this manager's own
             `runtime.start-failed` record rather than by output nobody froze.
          3. THEN end the capacity membership, so the accounting closes on the
             ending that actually happened.

        NOTHING IS FABRICATED AND NOTHING IS RELEASED. No terminal, result or
        intake is invented, no second Work, claim or runtime is created, the
        root allocation stays held and apply stays planned. This is an ending
        for the execution that failed, not a success and not a reset.
        """
        from baton_v12.job_manager.integration_capacity import (
            end_integration_execution, integration_capacity_of)
        from baton_v12.worker_manager import attempt_start_failure_of

        attempt = held["execution_attempt_id"]
        failure = attempt_start_failure_of(self._control, attempt)
        if failure is None:
            return False
        capacity = integration_capacity_of(self._jobs, intent["orchestration_id"])
        member = next(one for one in capacity["members"]
                      if one["execution_attempt_id"] == attempt)
        if member["state"] == "ended":
            return True
        # 06M: EVERY REFUSAL OVER THE RECORDED FAILED START, the denials of `_ending_failed_start` and any its
        # fence or cleanup raises (an attached runtime whose state is unknown), is said with the record's exits.
        try:
            self._ending_failed_start(held, attempt, failure)
        except ContractRefusal as refused:
            _denied_over(self._control, attempt, refused)
        end_integration_execution(
            self._jobs, self._control, execution_attempt_id=attempt,
            outcome="failed", exclusion="runtime-destroyed")
        return True

    def _ending_failed_start(self, held, attempt, failure):
        """`_failed_start`'s fence and cleanup of the recorded failed start (its steps 1 and 2)."""
        from baton_v12.worker_manager import assignment_of, attempt_runtime_of
        from baton_v12.worker_manager.intake import authorize_failed_start_cleanup
        if failure["runtime_id"] is None:
            current = attempt_runtime_of(self._control, attempt)
            runtime_id = current["runtime_id"]
            _denied_over(self._control, attempt,
                f"managed preparation for Job {json.dumps(held['request']['job_id'])}, "
                f"Work {json.dumps(held['execution_work_id'])}, attempt "
                f"{json.dumps(attempt)}, start {json.dumps(failure['start_operation_id'])}: "
                f"the failed start initially identified no runtime; a worker may "
                f"still exist. Current runtime identity is "
                f"{'unknown' if runtime_id is None else json.dumps(runtime_id)} "
                f"({current['execution_runtime']}); automatic cleanup is unresolved. "
                f"Human inspection and cleanup are required. Preparation and root "
                f"remain held, apply remains planned; no automatic restart or "
                f"capacity release is authorized by this report.")
        assignment = _admissible(assignment_of(self._control, attempt))
        self._port.cancel(
            expect=assignment,
            operation_id=f"preparation.fence-failed-start:{attempt}",
            reason="the managed preparation's start failed after creating a "
                   "runtime; the assignment is fenced before anything is "
                   "destroyed",
            work_id=assignment["work_ref"]["work_id"],
            authority_uuid=assignment["work_ref"]["authority_uuid"])
        cleanup = authorize_failed_start_cleanup(
            self._control, self._port, self._runtime.adapter(held),
            attempt_id=attempt,
            retention_policy_digest=held["retention_policy_digest"])
        if attempt_runtime_of(self._control, attempt)["cleanup"] not in ("retained", "complete"):
            _denied_over(self._control, attempt, f"managed preparation attempt {json.dumps(attempt)} has "
                    f"unfinished failed-start cleanup: {cleanup.get('why', 'cleanup is pending')}; "
                    f"its membership and root remain held")

    def _over_temp_space(self, intent, held):
        """05R: END THE MEMBERSHIP OF A PREPARATION THE MANAGER FAILED ON ITS
        TEMP SPACE, once its runtime is retired and its child assignment is
        ended (`PreparationRuntime.ended_over_temp_space`). Replay-safe: a
        membership already ended is not ended again, and a sweep cut between
        any two steps resumes here from the records."""
        from baton_v12.job_manager.integration_capacity import (
            end_integration_execution, integration_capacity_of)
        ending = getattr(self._runtime, "ended_over_temp_space", None)
        if ending is None or not ending(held):
            return False
        attempt = held["execution_attempt_id"]
        capacity = integration_capacity_of(self._jobs, intent["orchestration_id"])
        member = next(one for one in capacity["members"]
                      if one["execution_attempt_id"] == attempt)
        if member["state"] != "ended":
            end_integration_execution(
                self._jobs, self._control, execution_attempt_id=attempt,
                outcome="failed", exclusion="runtime-destroyed")
        return True

    def _preserved(self, intent, held):
        """WHAT A LATER SWEEP MAY NOT QUIETLY CHANGE.

        Review claim169146 named this and it is the sharp edge of resuming at
        all: `preparation_identities` derives the attempt and the offer from
        the orchestration, but the CHILD WORK and the PINNED TARGET are not
        derived -- the Work is composed and the target is the Authority's
        canonical revision AT THE MOMENT THE INTENT WAS COMMITTED. A second
        sweep that re-resolved the canonical target after another Job
        integrated would compose a DIFFERENT request under the same
        orchestration: `Authority.create_work` would replay under the intent's
        operation id while the request it was decided for had silently moved,
        and the preparation would be running for a snapshot nobody decided on.

        SO THE COMMITTED INTENT IS AUTHORITATIVE ONCE IT EXISTS. Its
        `execution_work_id` is the child Work this orchestration already
        decided, and its `request_digest` is the request it decided. Operands
        that agree are used; operands that DISAGREE are refused rather than
        reconciled, because there is no honest way to pick between two answers
        about one committed decision, and picking the newer one is exactly the
        silent retarget this refuses.

        AND THE REQUEST IS RECOVERED RATHER THAN RECOMPOSED, which is review
        claim169283's correction of my first form. The intent persists the
        child Work and the request's DIGEST -- not the document and not the
        target it pinned -- so comparing a freshly composed request against
        that digest refuses a moved target forever and never resumes: the
        refusal is right and the orchestration is stuck behind it. The durable
        record of what was asked is the PUBLISHED INPUT this orchestration
        already wrote, so a sweep with a committed intent reads that request
        back, holds it to the intent's digest, and carries it forward --
        including the task digest derived from it, which is the request's own
        name and must not be left describing the recomposed one.

        A COMMITTED INTENT WITH NO PUBLISHED INPUT IS A MISSING DURABLE
        RECORD, not permission to compose a new one. It refuses.

        AN ABSENT INTENT IS THE FIRST SWEEP and carries no constraint: nothing
        has been decided yet, so there is nothing for these operands to
        contradict.
        """
        from baton_v12.integration import managed_execution

        if intent is None:
            return held
        held = self._recovered(intent, held)
        if intent["execution_work_id"] != held["execution_work_id"]:
            _denied(f"this orchestration already decided child Work "
                    f"{name_value(intent['execution_work_id'])} and these "
                    f"operands name "
                    f"{name_value(held['execution_work_id'])}; a resumed "
                    f"sweep runs the child its own intent committed, and a "
                    f"second one is the duplicate that intent exists to "
                    f"prevent")
        asked = managed_execution.request_digest(held["request"])
        if intent["request_digest"] != asked:
            _denied(f"this orchestration committed request "
                    f"{name_value(intent['request_digest'])} and these "
                    f"operands compose {name_value(asked)}; a preparation is "
                    f"about the snapshot its intent decided, so a sweep that "
                    f"resolved a moved target is refused rather than quietly "
                    f"preparing something else")
        return held

    def _recovered(self, intent, held):
        """The request this orchestration ALREADY PUBLISHED, read back.

        `published_root` is the destination `compose_preparation_input` wrote,
        and it is an operand rather than a derivation because the composer
        chooses where its bundles live. Without one there is nothing to
        recover from and the supplied request stands or falls on the digest
        comparison below -- which is the honest answer for a caller that kept
        no durable record.
        """
        from baton_v12.integration import managed_execution

        place = held.get("published_root")
        if place is None:
            _denied(f"orchestration {name_value(held['orchestration_id'])} "
                    f"committed an intent and these operands name no "
                    f"published input root; there is nothing to recover the "
                    f"decided request from, and comparing a recomposed one "
                    f"against the committed digest can only refuse")
        recovered = self._published(place)
        if recovered is None:
            _denied(f"orchestration {name_value(held['orchestration_id'])} "
                    f"committed an intent and this deployment holds no "
                    f"published preparation input for it; the request it "
                    f"decided is not recoverable, and composing a new one "
                    f"would be deciding it again")
        asked = managed_execution.request_digest(recovered)
        if intent["request_digest"] != asked:
            _denied(f"the published preparation input composes "
                    f"{name_value(asked)} and this orchestration's intent "
                    f"decided {name_value(intent['request_digest'])}; the "
                    f"durable record and the decision must name one request")
        return {**held, "request": recovered,
                "task_digest": asked,
                "input_digest": recovered["input_digest"]}

    def _published(self, place):
        from . import integration_bundle

        return integration_bundle.published_preparation_request(place)

    def planned(self, stage, held):
        """The two-phase plan, with the apply naming the PARENT'S OWN row."""
        return [{"phase": PREPARATION_PHASE,
                 "execution_attempt_id": held["execution_attempt_id"],
                 "execution_work_id": held["execution_work_id"],
                 "execution_offer_id": held["execution_offer_id"],
                 "participant": held["participant"],
                 "task_digest": held["task_digest"],
                 # W285465 review 2026-09-28T12-01-33Z: THE PLAN IS JOB-FACING. The admission
                 # compares this member against the OFFER the Job claimed, and a Job names its
                 # manifest's Job-scoped projection -- so the plan names the projection too. The
                 # exact runtime manifest digest is a different fact and is not touched here; it
                 # stays on the held request, the publication and the attempt identity.
                 # AND A JOB DICT ALREADY NAMES THE JOB VALUE. Review 2026-09-28T13-33-16Z:
                 # `planned` is reached both with the configured `held` -- which carries the
                 # projection explicitly beside the runtime digest -- and with a bare Job whose
                 # `input_digest` IS the Job-facing value. Requiring the explicit member broke
                 # the second shape with a KeyError instead of comparing anything, so each
                 # caller's own Job-facing value is taken.
                 "input_digest": held.get("job_input_digest",
                                          held["input_digest"]),
                 "profile_digest": held["profile_digest"]},
                {"phase": "apply",
                 "execution_attempt_id": stage["attempt_id"],
                 "execution_work_id": stage["work_id"],
                 "execution_offer_id": stage["offer_id"],
                 "participant": held["participant"],
                 "task_digest": held["apply_task_digest"],
                 "input_digest": held.get("apply_input_digest", held["input_digest"]),
                 "profile_digest": held["profile_digest"]}]


def manager_session(minted):
    """THE DEPLOYMENT'S OWN narrow view of an already-minted session.

    REUSED, NOT RESTATED. `single_worker._ManagerClaimSession` is what this
    deployment hands the Worker Manager's port in production -- see
    `single_worker._compose_one` -- and it is the reason a real Authority
    session can back that port at all: it forwards the session's actual
    lifecycle acts, REFUSES inquiry publication explicitly rather than
    answering a successful-looking no-op, and translates a concrete Authority
    claim refusal into the manager's closed vocabulary.

    I REPORTED THE ABSENCE OF THAT ONE MEMBER AS A MISSING OWNER API. It is
    not: a bare `authority.Session` carries no `publish_answer` and a port over
    it does refuse, but the deployment already decided what this capability is
    -- a typed refusal -- and composing a second adapter here would be a second
    account of that decision. The first time the two disagreed, only one would
    be right and nothing would say which.

    THE UNDERSCORE IS `single_worker`'S OWN MARK and reaching for it is
    deliberate rather than careless: it says that adapter belongs to this
    deployment, and this composition IS the same deployment rather than a
    stranger reaching in. Nothing is minted here -- the caller's session is the
    one capability and this view is narrower than it, not wider.
    """
    from . import single_worker

    return single_worker._ManagerClaimSession(minted)


def authority_port(authority, participant):
    """The Worker Manager's capability over a REAL participant-bound session.

    One minted session, the deployment's adapter over it, and the AUTHORITY'S
    OWN claim signature. The signature is consumed rather than recomputed for
    the reason the port takes it by injection: a manager that derived claim
    identity itself would be a second authority on the one question -- are
    these two claims the same claim -- and the first disagreement would have no
    tiebreak.

    THE PARTICIPANT IS A BINDING AND NOT AN OPERAND ANYWHERE DOWNSTREAM. The
    session takes its claimant from this minting and refuses a supplied one, so
    every act the port performs is attributed to this identity and no caller
    can address another.
    """
    from baton_v12.authority import claim_signature
    from baton_v12.worker_manager import AuthorityPort

    return AuthorityPort(manager_session(authority.session(participant)),
                         claim_signature)


class PreparationExecution:
    """One managed preparation's real child Work, offer, claim and admission.

    THE ORDER IS THE WHOLE CONTRACT, and each step exists because doing it
    later would be unsound:

      1. THE INTENT IS COMMITTED FIRST, before the Work it needs exists. It
         carries the `work_operation_id` that `Authority.create_work` is then
         called with, so an interrupted creation is RESUMED rather than
         repeated -- which is the difference between one child Work and two.

      2. THE CHILD WORK IS REAL. It is created at the Authority under that
         operation id; nothing here fabricates a Work id, a claim receipt or an
         assignment.

      3. THE OFFER AND THE CLAIM ARE THE ORDINARY ONES. `issue_offer` and
         `submit_claim` are the same operations every other attempt uses.

      4. THE ASSIGNMENT IS READ FROM THE WORKER MANAGER, never accepted from a
         caller. `assignment_of` answers what activation actually fixed; a
         well-formed dictionary is not evidence that a claim happened.

      5. CAPACITY IS ADMITTED BEFORE ANYTHING IS STARTED. `admit_integration_execution`
         is the gate a runtime start is behind: committed first, so a crash
         between the two leaves capacity held and a member to reconcile --
         never a runtime nobody accounted for.

    THE PARENT OFFER IS NOT TOUCHED. The same actor holds the parent while it
    prepares, so this issues no ending, no release and no second allocation for
    it: the preparation runs under the ONE reserved root the intent named. A
    composition that settled the parent here would hand the root back while its
    own preparation was still running on it.
    """

    def __init__(self, *, jobs, manager, control, authority, port,
                 mint_bearer):
        self._jobs = jobs
        self._manager = manager
        self._control = control
        self._authority = authority
        self._port = port
        self._mint = mint_bearer
        self.started = []

    def prepare(self, *, orchestration_id, root_assignment_id, request, plan,
                execution_work_id, execution_route, policy_digest,
                profile_name, accept, identity, input_manifest=None,
                contract=None, admit=None, gate=None):
        """Decide, create, offer, claim, admit -- and answer what was fixed.

        05U round 3 (U1): `gate`, when the composer supplies one, is asked
        FIRST for a child that is still only planned, before its intent, its
        Work or its offer exist: the child is its own physical attempt, so a
        paused account admits none even inside the parent's reservation. A
        child already admitted or ended is never asked here and finishes.

        THE ATTEMPT AND THE OFFER COME FROM THE REGISTERED PLAN, not from
        operands beside it. Admission compares the membership against that
        plan, so a composition that minted its own offer id -- as the first
        form of this did, deriving `"offer-" + work_operation_id` -- would
        issue one offer and be admitted against another.
        """
        planned = self.planned(plan)
        runtime_attempt_id = planned["execution_attempt_id"]
        if gate is not None and any(
                one["execution_attempt_id"] == runtime_attempt_id and one["state"] == "planned"
                for one in integration_capacity_of(self._jobs, orchestration_id)["members"]):
            gate()
        intent = self.decide(
            orchestration_id=orchestration_id,
            root_assignment_id=root_assignment_id, request=request, plan=plan,
            execution_work_id=execution_work_id,
            execution_route=execution_route)
        self.create(intent, contract=contract)
        offer_id = planned["execution_offer_id"]
        # Read the committed claim before issuing or accepting again. An offer's
        # bearer is delivered once; a later sweep consumes its owner's receipt.
        settled = self._manager.operation_record("offer.settle:" + offer_id)
        if settled is not None:
            claimed = json.loads(settled["result"])
            if claimed["state"] != "claimed":
                _denied("the preparation offer ended without a claim")
        else:
            from baton_v12.worker_manager.events import publish_offer_states

            class States:
                def __init__(self):
                    self.answers = []

                def publish(self, answer):
                    self.answers.append(answer)

            states = States()
            publish_offer_states(self._manager, states, [offer_id])
            state = states.answers[0]["state"] if states.answers else None
            if state != "accepted":
                if state is not None:
                    _denied("the preparation offer has no recoverable acceptance; "
                            "its owner's recovery must settle the outstanding offer")
                if admit is not None:
                    # The configured child owns the expected-offer window and
                    # bearer delivery. Its ordinary admission issues/accepts.
                    admit()
                else:
                    issued = self.offer(intent, planned, policy_digest=policy_digest,
                                        profile_name=profile_name,
                                        runtime_attempt_id=runtime_attempt_id)
                    if accept is None:
                        _denied("an offer is claimed after the worker accepts it")
                    accept(issued)
            claimed = submit_claim(self._manager, self._port, offer_id=offer_id)
        # ACTIVATION IS WHAT FIXES THE ASSIGNMENT, and it is expected against
        # THE CLAIM'S OWN ANSWER rather than a document written here: a
        # composition that supplied its own `expect` would be activating
        # whatever it hoped the authority had said. `assignment_of` refuses an
        # attempt that only claimed, which is the right order -- a membership
        # is admitted against a FIXED assignment.
        # THE RUNTIME ATTEMPT, RECORDED BEFORE IT IS ACTIVATED.
        #
        # SLICE2-SCOPE-165724.md lines 66-73 already answered the ordering I
        # returned as an open question, and I should have re-read the pinned
        # selection instead of asking: "PreparationExecution may call the SAME
        # public record_attempt/activate_assignment operations with the exact
        # same operands after its claim, admit its capacity membership, then
        # call ordinary operations.launch. The launch's repeats replay those
        # owner acts." So this is `_SingleWorker.start`'s own sequence --
        # record, then activate against the claim's own answer -- and the
        # later ordinary launch replays both rather than repeating them.
        #
        # THE OPERANDS ARE THE CHILD WORKER'S OWN, supplied by the composer
        # that holds its configured identity. Nothing here derives an adapter,
        # an image or a toolchain: a composition that invented any of them
        # would be recording an attempt about a runtime nobody configured.
        # The ordinary child manifest is the offer/attempt/capacity identity.
        # The published source tree has its own digest in the request; it is
        # checked by the workload and adoption, not substituted for a manifest.
        # W285465 review 2026-09-28T12-21-08Z: THE RUNTIME RECORD KEEPS ITS OWN OPERANDS.
        #
        # This overwrote the runtime identity's `input_digest` with the PLANNED one, which was
        # harmless while the two were the same value and became the defect the moment the plan
        # started naming the Job-scoped projection: the attempt record's operands changed, its
        # signature changed with them, and the replay refused with "already recorded with a
        # different kind or signature".
        #
        # The record is about the RUNTIME, so it carries the runtime identity the composer holds
        # -- the exact manifest digest -- unchanged. The Job-facing projection belongs to the
        # plan, the offer and the admission's correspondence check, not here. Nothing about the
        # earlier full-runtime record moves, and the replay keeps working because the operands
        # are identical to what it committed.
        record_attempt(self._manager, attempt_id=runtime_attempt_id,
                       **dict(identity))
        activate_assignment(self._manager, self._port,
                            attempt_id=runtime_attempt_id,
                            expect=claimed["assignment"])
        assignment = assignment_of(self._manager, runtime_attempt_id)
        capacity = integration_capacity_of(self._jobs, orchestration_id)
        member = next(one for one in capacity["members"]
                      if one["execution_attempt_id"] == runtime_attempt_id)
        admitted = (capacity if member["state"] == "ended" else
                    self.admit(intent, runtime_attempt_id=runtime_attempt_id,
                               assignment=_admissible(assignment),
                               input_manifest=input_manifest))
        return {"intent": intent, "offer_id": offer_id, "claim": claimed,
                "assignment": assignment, "admitted": admitted,
                "execution_attempt_id": runtime_attempt_id}

    def decide(self, **operands):
        """Step 1. Committed before the Work exists, and REPLAYABLE."""
        return record_preparation_intent(
            self._jobs, authority_uuid=self._jobs.authority_uuid, **operands)

    def create(self, intent, *, contract=None):
        """Step 2. Under the intent's own operation id, so a resumed run does
        not mint a second child Work for one decision."""
        return self._authority.create_work(
            intent["execution_work_id"], intent["execution_route"],
            operation_id=intent["work_operation_id"], contract=contract)

    def planned(self, plan):
        """The PREPARATION member of the registered plan, or a refusal.

        A plan with no preparation phase is a plan for something else, and
        picking the first member would quietly prepare under the apply's
        identities."""
        for one in plan:
            if one.get("phase") == PREPARATION_PHASE:
                return one
        _denied("this plan registers no " + PREPARATION_PHASE + " phase, so "
                "there is no preparation for this composition to run")

    def offer(self, intent, planned, *, policy_digest, profile_name,
              runtime_attempt_id):
        """Step 3. The ordinary offer, on the child Work, under the offer id
        the plan registered."""
        offer_id = planned["execution_offer_id"]
        return issue_offer(self._manager, self._port, offer_id=offer_id,
                           work_id=intent["execution_work_id"],
                           runtime_attempt_id=runtime_attempt_id,
                           input_digest=planned["input_digest"],
                           policy_digest=policy_digest,
                           profile_digest=planned["profile_digest"],
                           profile_name=profile_name,
                           mint_bearer=self._mint)

    def admit(self, intent, *, runtime_attempt_id, assignment,
              input_manifest=None):
        """Step 5. THE GATE. Nothing may start before this commits."""
        # W285465 review 2026-09-28T12-37-18Z: THE CONFIGURED MANIFEST CROSSES HERE. The
        # admission derives the Job identity from it and verifies the exact runtime digest
        # against the attempt record, which is what makes the correspondence provable rather
        # than two caller digests asserting it about each other.
        return admit_integration_execution(
            self._jobs, self._control,
            orchestration_id=intent["orchestration_id"],
            phase=PREPARATION_PHASE,
            execution_attempt_id=runtime_attempt_id, assignment=assignment,
            input_manifest=input_manifest)

    def start(self, orchestration_id, runtime_attempt_id, launch):
        """The ordinary launch, BEHIND the admission that authorises it.

        A start is not permitted on the strength of an intent: an intent
        decides, and capacity admits. So this re-reads the committed decision
        and refuses a launch for an orchestration that has not been admitted,
        rather than trusting the caller to have called `admit` first.
        """
        if preparation_intent_of(self._jobs, orchestration_id) is None:
            _denied("this orchestration decided no preparation, so there is "
                    "nothing a runtime would be starting")
        if not self._admitted(orchestration_id, runtime_attempt_id):
            _denied("this preparation has not been admitted; capacity is the "
                    "gate a runtime start is behind, and starting first would "
                    "leave a runtime nobody accounted for")
        self.started.append(runtime_attempt_id)
        return launch()

    def _admitted(self, orchestration_id, runtime_attempt_id):
        """Read through the capacity owner's OWN public reader, so this is
        what the store says rather than what this object remembers."""
        held_capacity = integration_capacity_of(self._jobs, orchestration_id)
        for held in held_capacity["members"]:
            if held.get("execution_attempt_id") != runtime_attempt_id \
                    or held.get("phase") != PREPARATION_PHASE:
                continue
            # A PLANNED MEMBER IS NOT AN ADMITTED ONE, and the first form of
            # this check accepted either. Registration PLANS the phases an
            # orchestration intends; admission is the separate act that takes
            # the capacity. Treating a plan as permission to start is exactly
            # the runtime-nobody-accounted-for this gate exists to prevent,
            # and a focused case caught it here rather than in a deployment.
            return held.get("state") == "admitted"
        return False

    def claimed_offer(self, runtime_attempt_id):
        """The offer the claim actually settled, from the Worker Manager's own
        reader -- not the one this composition thinks it issued."""
        return claimed_offers_for(self._manager, runtime_attempt_id)
