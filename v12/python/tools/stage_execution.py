"""The standalone stage deployment: one Job, three roles, one composition.

W103083, `work/records/2026/09/finding-v12-standalone-multi-job-pipeline/
findings/finding-standalone-stage-composition/findings/
finding-shared-stage-assembly/`.

WHAT WAS MISSING, AND IT WAS NOT A COMPONENT. Every operation this module
composes is accepted and independently reviewed: `single_worker` owns the OCI,
credential, source/workspace, exchange and ending composition for ONE worker;
`PooledManagerOperations` owns selecting a participant per allocation and
proving independence; `job_manager.review_driver` owns an implementation ending
and a review round; `integration.driver` owns publication and serialized
integration; `integration.retain_proposal` owns the proposal manifest those two
meet over. What did not exist is anything that CONFIGURES them together. This
is that, and it is deliberately nothing else.

WHY IT IS NOT A SECOND `single_worker`. That module is closed around one
implementation Work and hard-codes a v11 review pass. Copying it for reviewers
and integrators would put three deployment opinions over one security boundary
-- three places to keep a credential rule, a mount posture and an Authority
comparison true. So its worker-launch half is PARAMETERIZED and called three
times here, and the two halves it was split into are the seam: the half that
configures a control store and certifies a profile is called separately from
the half that needs an Authority, so this module decides where each one falls
relative to its own checks.

WHAT THIS MODULE REFUSES BEFORE ANY DURABLE ACT, because a configuration that
could not be true is worth catching while nothing has been written:

  the implementation and review stages naming different Work;
  a participant or principal shared where independence forbids it;
  a configured participant that resolves to another principal;
  a receipt actor that holds no grant for the receipt it is configured to
    write, in the target Work's OWN effective scope;
  a pool generation the next activation would not answer;
  and mutable deployment state placed inside the checkout.

AND IT CARRIES NO BEARER. Credential material reaches a worker through the
already-accepted provider registry; this document names a registry path and
slots, and a configuration carrying bytes is refused as one.
"""

import json
import os
import sys
import re
import stat
import subprocess
from types import SimpleNamespace

from baton_v12.records import read_rows
from baton_v12.worker_manager import source_boundary
from baton_v12 import checkpoint_profiles, host_git
from baton_v12.authority import MAX_SAFE_INTEGER, Authority, Refusal
from baton_v12.contracts import ContractRefusal, MESSAGE_LIMIT, digest, job_input_identity
from baton_v12.contracts.manifest import names_job_input
from baton_v12.integration import (IntegrationStore, admit_accepted,
                                   continue_accepted, entries_of, lease_of, integration_profile,
                                   publication_for_attempt, publish_candidate,
                                   reconciliation, retain_proposal, runtime)
# W133129: FROM THEIR OWN MODULES, because `integration/__init__.py` is an
# accepted predecessor path this Work does not own. The reconciled tick reaches
# the driver's own entry point and the standalone profile directly rather than
# widening somebody else's export list.
from baton_v12.integration import git_profile
from baton_v12.integration import admission, driver
from baton_v12.integration.driver import admit_authorized_result
from baton_v12.integration.git_profile import GitIntegrationProfile
from baton_v12.job_manager import (admission_drain, cancellation, ending, execution_limits,
                                   failure_analysis,
                                   native_handoffs, review_driver,
                                   scheduler, stage_roles)
from baton_v12.job_manager.delegation import INTEGRATION_OBSERVATION_SCHEMA
from baton_v12.job_manager.scheduler import allocation_of
from baton_v12.job_manager.submission import job_of
from baton_v12.source_profiles.checkout import clone_vector
from tools import account_identities, bootstrap
from baton_v12.job_manager.scheduler import PooledManagerOperations
from baton_v12.worker_manager.attempts import inbox_readable_attempts, runtime_axes_of
from baton_v12.worker_manager import (assignment_of,
                                      attempt_runtime_of, claimed_offers_for,
                                      configured_workspace_group,
                                      discharge_quiescence_gate,
                                      gate_discharge_of, load_manifest,
                                      review_cycles, tokens)

from . import single_worker

__all__ = ["CONFIG_ENV", "CONFIG_SCHEMA", "CONFIG_SCHEMAS",
           "MULTI_CONFIG_SCHEMA", "ROLES", "StageExecution",
           "ANALYSIS_INPUT_DOCUMENT", "ANALYSIS_LAUNCH_ROLE",
           "AnalysisExecution", "RecoveryAnalysis",
           "factory", "observation_from", "observing_factory",
           "operations_from"]

CONFIG_ENV = "BATON_V12_STAGE_EXECUTION_CONFIG"

# `/1`, and the version is in the name for `single_worker`'s reason: a closed
# document from another generation is refused by an equality test rather than
# read as a compatible subset of this one.
CONFIG_SCHEMA = "baton.v12.stage-execution-deployment/1"
# W119403: THE MULTI-WORKER VARIANT, and it is a SECOND SCHEMA rather than a
# flag on the first.
#
# The one-Job document is closed and stays closed: it serves exactly one worker
# per role and refuses a second, and nothing here loosens that. A deployment
# that wants several producers says so by naming a different document, which is
# the difference between a configuration this build can serve two Jobs from and
# one that was written for a single Job and happens to parse.
#
# WHAT IT CHANGES IS THE POOL AND NOTHING ELSE. Per-Job source, task, line,
# checkpoint and target binding belong to the next cut, so the consumers that
# genuinely need one producer today refuse under this variant with a sentence
# that says so rather than quietly choosing the first worker.
MULTI_CONFIG_SCHEMA = "baton.v12.stage-execution-deployment/2"
# How a per-producer publisher session is named when there is more than one.
PUBLISHER_PREFIX = "publisher:"
CONFIG_SCHEMAS = (CONFIG_SCHEMA, MULTI_CONFIG_SCHEMA)
MAX_CONFIG_BYTES = 4 * 1024 * 1024

# THE THREE ROLES ONE JOB NEEDS, and they are a closed set rather than free
# text. Each one selects which accepted driver a worker is composed under, and
# a fourth word would be a stage nobody has a driver for.
ROLES = ("implementation", "review", "integration")
# W385695 / REC-9: AND ONE MORE A DEPLOYMENT MAY CONFIGURE, kept OUT of
# `ROLES` on purpose. `ROLES` is what one ordinary Job needs and what every
# consumer of that name -- the analysis and judgment preflights, the
# every-role-served rule -- means by it. The deterministic publication worker
# is not one of a Job's three: it is installed once, serves only publication
# recovery stages in its own lane, and is optional. A deployment that did not
# install one serves exactly what it always served, and a recovery admitted
# against it is HELD by the admission boundary naming this owner.
PUBLICATION_ROLE = "publication"
WORKER_ROLES = ROLES + (PUBLICATION_ROLE, "research", "design")

# WHICH ROLES MAY NOT SHARE A PARTICIPANT OR A PRINCIPAL. Independence is the
# whole reason a review exists, and `attach_review` already refuses a reviewer
# that is the checkpoint's own writer -- but it refuses at the attachment,
# which is after this deployment started containers. Naming the rule here means
# a configuration that could never produce an independent review is refused
# before anything is opened.
INDEPENDENT = (("implementation", "review"), ("design", "review"), ("design", "implementation"))

# W133129: THE THREE FACTS A RECONCILED IMPORT NEEDS AND A DIRECT ONE DOES
# NOT. They are OPTIONAL because a deployment that never reconciles never needs
# them, and because every accepted document in this tree predates them -- the
# direct path and the no-drift checks read exactly what they always did.
#
# WHY THEY LIVE HERE. `IntegrationRuntimePort` already resolves a canonical
# target directory and a workspace storage root, but it holds them privately
# and `tools/integration_worker.py` is outside this Work's scope; reading
# another module's private attributes is not a composition. Where the target
# lives is deployment wiring, and this branch has no container for that wiring
# to reach through, so the deployment says it here in its own document.
#
# `integration_observer` is a PARTICIPANT and not a capability: W133117 refuses
# a result whose causal observations were produced by one of its three judges
# or by the integrator, so the owner that RUNS the harness is configured
# separately from the three that judge what it produced.
# W103068: THE INTEGRATOR'S OWN TWO HOMES AND ITS LAUNCH SESSION, named here
# for the reason `INTEGRATION_HOME` already is: where the integration role's
# durable material lives under this deployment's `state_root` is this assembly's
# wiring, and deriving them beside the delivery home keeps one deployment's
# integration state in one place instead of asking the operator for three paths
# that may not agree. `IntegrationRuntimePort` requires a bundle home and a
# launch home as CONFIGURATION, so a composition that could not name them could
# not construct the port at all.
INTEGRATION_BUNDLE_HOME = "integration-bundles"
INTEGRATION_LAUNCH_HOME = "integration-launch"
# AND THE SESSION LABEL the launch contract is recorded under. It is one word
# about this assembly's own integration launches, not a per-Job or per-attempt
# fact, so it is named rather than configured.
INTEGRATION_LAUNCH_SESSION = "integration-session"

# THE ROUTE A MANAGED PREPARATION'S CHILD WORK IS CREATED ON.
PREPARATION_ROUTE = "integration-preparation"

_OPTIONAL_MEMBERS = ("stage_image_upgrades", "job_bindings", "integration_target",
                     "integration_workspace", "integration_observer",
                     "integration_target_reference",
                     "integration_instructions",
                     "integration_preparation",
                     "result_judgment_workers",
                     "analysis_worker", "recovery_verification",
                     "correction_policy", "correction_rounds",
                     "private_verifier")

# W385623 / DESIGN REC-8: THE DECLARED RETAINED-FAILURE ANALYSIS WORKER, and
# it is OPTIONAL for `result_judgment_workers`' reason -- every accepted
# document in this tree predates it, and a deployment that declares no analyst
# analyses nothing rather than analysing with somebody else's worker.
#
# WHY IT IS NOT A FOURTH ENTRY IN `ROLES`. `ROLES` names the three stages a Job
# HAS; the pool gives one worker per role and `scheduler.own_pool` counts
# capacity over them. A retained failure's analyst serves no Job stage and
# takes no stage allocation -- the failure it is about has already ENDED -- so
# adding it to `ROLES` would make every accepted deployment refuse for want of
# a fourth worker and would put this execution in the pool that serializes
# stage capacity. The accepted precedent is `result_judgment_workers`, and this
# follows it exactly.
#
# WHY IT IS ONE WORKER AND NOT A MAPPING BY JOB. A judgment is about one Job's
# derived candidate, so it is configured per Job. An analysis is about a
# TERMINAL ENDING, and the declared analysis responsibility is one
# deployment-wide role with one participant and one principal -- the contract's
# section 2 -- so a per-Job analyst would be a second answer to "who analyses".
#
# WHAT IT DOES NOT CARRY, and each absence is a ruling: no adapter name, no
# image, no model and no provider, because REC-8 forbids binding the role to
# one; and no profile and no permitted-output set, because M385612 approved
# exactly `stage1-analysis/1` and those are read out of the definition
# `failure_analysis` holds and digested at import. An operator transcribing
# `a4be8b48...` into a configuration file is the one transcription that
# silently drifts.
_ANALYSIS_MEMBERS = ("worker_id", "principal", "capability_digest",
                     "owner_destination", "deployment")
# THE LAUNCH CONTRACT IT REUSES, for `JUDGMENT_LAUNCH_ROLE`'s reason: an
# analysis IS a review -- of retained evidence rather than of a candidate --
# so this execution is configured under the accepted `review` launch role
# rather than under a new protocol word nothing else reads. The ROLE the
# declaration carries is still the dedicated `analysis` one; what is shared is
# how a container is launched, not who is responsible.
ANALYSIS_LAUNCH_ROLE = "review"
# AND THE NAME THE FIXED ANALYSIS INPUT IS DELIVERED UNDER. Not
# `judgment.json`: an analysis image reading that path for a verification
# failure would be reading a path that lies about what is in it. See
# `single_worker.WORKLOAD_DOCUMENT`.
ANALYSIS_INPUT_DOCUMENT = "analysis-input.json"

# WHETHER A `changes-requested` VERDICT OPENS THE NEXT ROUND IN THIS JOB STORE.
#
# W239533, owner selection 247421, and it is deliberately the smallest thing
# that can express the question. A REVIEW-ONLY deployment exists to collect one
# independent verdict about a checkpoint somebody else produced; the correction
# that a `changes-requested` verdict calls for is the NEXT Job's work, and
# `routed` had no way to say so -- it opened the round unconditionally, so such
# a deployment could not end that verdict without a round appearing in a store
# it had no business advancing.
#
# ABSENT MEANS `open`, WHICH IS TODAY'S BEHAVIOUR EXACTLY. Every existing
# deployment document carries no such member, so nothing that runs now changes.
# `decline` is the new thing, and what it declines is the ROUND, never the
# verdict: a reviewer remains free to answer any of the three dispositions and
# nothing here reads or prefers one.
#
# IT FAILS CLOSED BEFORE THE ACT rather than reporting after it. Review
# 2026-09-23T11:56:42Z R4: "returning held does not undo that store effect".
CORRECTION_POLICIES = ("open", "decline")
DECLINE_CORRECTION = "decline"

# W103068, DESIGN-2026-09-11T02-27-46Z: THE EXECUTION CONFIGURATION OF THE THREE
# OWNERS THAT JUDGE A DERIVED RESULT, and it is deliberately SEPARATE from the
# three-stage pool.
#
# WHY IT IS NOT A FOURTH ROLE. `ROLES` names the three stages a Job HAS, the pool
# gives one worker per role and `scheduler.own_pool` counts capacity over them; a
# judge of a merged candidate is none of those -- it serves no Job stage and takes
# no stage allocation. Adding it to `ROLES` would have made every accepted
# deployment refuse for want of a fourth worker and would have put these actors
# in the pool that serializes integration capacity.
#
# WHY EACH ENTRY IS A COMPLETE DEPLOYMENT. The alternative was to borrow the
# review worker's image, credentials, storage and Work -- which would make the
# judgment attributable to THAT participant, and independence is the whole reason
# a judgment exists. `receipt_participants` already names WHO must judge; this
# names what each of them EXECUTES with, and the two are matched here so a
# deployment cannot configure an execution for somebody who is not a judge.
#
# KEYED BY BOUND JOB, because a derived result belongs to one Job's line and
# target. A Job with no entry has no consumer: its derived branch stays pending
# honestly rather than inventing one.
# Spelled here rather than aliased: `_RECEIPT_MEMBERS` is defined below this
# point, and one tuple read before it exists is a module that cannot import.
# `_held_judgments` compares the two sets so they cannot drift apart.
_JUDGMENT_KINDS = ("verification", "review", "approval")
# 05S round 6: the recorded cause of an integration attempt whose derived
# result's judgment failed, and so what its FAILED Run says.
JUDGMENT_FAILED = "failure reason unknown (judgment failed: %s)"
_JUDGMENT_MEMBERS = ("worker_id", "deployment")
# AND THE LAUNCH CONTRACT THEY REUSE. A judgment IS a review -- of a different
# subject -- so these executions are configured under the accepted `review`
# launch role rather than a new protocol word nothing else reads.
JUDGMENT_LAUNCH_ROLE = "review"
_MEMBERS = ("schema", "authority_store", "authority_uuid", "integration_store",
            "state_root", "pool_generation", "workers", "checkpoint_profile",
            "canonical_target_id", "integration_profile", "job_work_id",
            "review_work_id", "retention_policy_digest",
            "retention_disposition", "line_declared_base",
            "receipt_participants", "policy_generation")
# WHAT A DOCUMENT SAYS ABOUT THE ONE JOB IT BINDS GLOBALLY, named apart from
# the rest because an INSTANCE that binds no Job has none of them.
#
# OWNER-FRESH-INSTALL-20260916.md: "installation starts with zero Jobs", and
# a Work, a declared base and a canonical target are facts about a Job rather
# than about a deployment -- which is why a fresh install cannot invent them
# and must not carry placeholders in their place. A `/2` document whose
# `job_bindings` is the EMPTY list is that instance: it configures the pool,
# the profiles, the stores and the receipt participants, and binds nothing.
# Every other document carries all four exactly as it did.
_JOB_MEMBERS = ("job_work_id", "review_work_id", "line_declared_base",
                "canonical_target_id")
_INSTANCE_MEMBERS = tuple(one for one in _MEMBERS if one not in _JOB_MEMBERS)


def unconfigured_work(job_store, control_store):
    """Durable state this deployment configures NOBODY to serve. READ ONLY.

    W183883, review 2026-09-16T22-58-33Z [P1]. An instance with no execution
    capacity attaches no worker, so `PooledManagerOperations.recover` loops
    over nothing and a real accepted offer in the control store was invisible:
    the manager reported an ordinary idle tick while the control store's own
    recovery called that offer recoverable. An empty report about work that
    exists is worse than a refusal, because it reads as "there is nothing
    here".

    EVERY READ, AND NOTHING ELSE. Nothing here expires, abandons, repairs,
    authorizes or executes anything: foreign state is left exactly as it is and
    NAMED, which is the only honest thing an instance that cannot serve it can
    do with it.

    WHAT COUNTS. A Job row, an active pool generation, a live stage allocation
    and a live control offer each describe work or capacity that needs a worker
    this deployment does not configure -- including, as the review required,
    control work with no matching Job row, which is why the offers are asked
    about separately rather than derived from the Jobs.
    """
    from baton_v12.job_manager import scheduler, submission
    from baton_v12.worker_manager import outstanding_offers

    found = []
    jobs = submission.job_rows(job_store)
    if jobs:
        found.append(f"{len(jobs)} Job(s) in the Job store "
                     f"({', '.join(sorted(one['job_id'] for one in jobs))})")
    active = scheduler.active_generation(job_store)
    if active is not None:
        found.append(f"an active pool generation {active['generation']}, which "
                     f"names workers this deployment does not configure")
    live = [one for one in scheduler.allocation_rows(job_store)
            if one["allocation_state"] in ("reserved", "recovery-required")]
    if live:
        found.append(f"{len(live)} live stage allocation(s) "
                     f"({', '.join(sorted(one['worker_id'] for one in live))})")
    offers = outstanding_offers(control_store)
    if offers:
        found.append(f"{len(offers)} live control offer(s) "
                     f"({', '.join(sorted(one['offer_id'] for one in offers))})")
    return found


def _refuse_unconfigured(found, when):
    _refuse(f"this deployment configures no execution capacity and this "
            f"instance holds work it could not serve, so it refuses {when} "
            f"rather than reporting an idle stack: {'; '.join(found)}. Nothing "
            f"was expired, abandoned, repaired or executed -- configure the "
            f"workers this work needs, or point this instance at its own "
            f"stores.", category="refused", code="precondition")


def _serves_nothing(given):
    """Has this deployment no configured execution capacity at all?

    OWNER-FRESH-INSTALL-20260916.md: an installation initializes an instance
    and binds no Job, so it configures no worker either -- a worker is
    configured with the Job it serves. This is the one predicate the
    composition branches on, so "empty" means the same thing everywhere.
    """
    return not given["workers"] and not given["job_bindings"]


def _binds_nothing(document):
    """Is this the instance-only form -- a /2 document binding no Job?

    THE EMPTY LIST IS SAID, NOT INFERRED FROM ABSENCE. A `/2` document that
    omits `job_bindings` has always been refused for omitting them, and that
    refusal is the right answer to a deployment that meant to name some; an
    instance that binds nothing says so.
    """
    return (type(document) is dict
            and document.get("schema") == MULTI_CONFIG_SCHEMA
            and document.get("job_bindings") == [])
_WORKER_MEMBERS = ("worker_id", "role", "deployment")
# W119405: WHAT ONE JOB BINDS, and it is closed.
#
# The one-Job document says these things once, globally. A deployment serving
# several Jobs says them per Job, because a source, a declared base, a Work, a
# line and an integration target are facts ABOUT A JOB rather than about a
# deployment -- which is exactly why the one-Job composition could not carry a
# second one.
#
# `source_worker_id` NAMES A CONFIGURED WORKER RATHER THAN A SOURCE DOCUMENT.
# The nomination that worker carries is already held by `single_worker`'s own
# validator, so binding by identity reuses that proof instead of keeping a
# second copy of those rules here -- and an identity is not a list position,
# which is the thing this cut may not use as a binding.
_BINDING_MEMBERS = ("job_id", "job_work_id", "review_work_id",
                    "line_declared_base", "canonical_target_id",
                    "source_worker_id")
# THE THREE PARTICIPANTS WHOSE RECEIPTS AN ACCEPTED INTEGRATION NEEDS. They are
# configured because they are DEPLOYMENT identities rather than stage ones: a
# verification, a review and an approval receipt are written by whoever this
# deployment is authorized to write them as, and none of them is a worker.
#
# THE OTHER TWO ARE DERIVED AND DELIBERATELY NOT CONFIGURED. The integrator is
# the integration profile's own `integrator_participant`, which `admit_accepted`
# compares against the session it is handed -- so configuring it twice would be
# two places for one fact. And the PUBLISHER is the implementation worker's
# participant, because `Authority.publish` takes the producer's live assignment
# as its compare-and-swap operand and a session refuses to act on an assignment
# naming somebody else. A deployment that named a publisher would be naming one
# that can only be right by accident.
_RECEIPT_MEMBERS = ("verification", "review", "approval")
_PROFILE_MEMBERS = ("profile_kind", "profile_version",
                    "integrator_participant", "instructions_digest")
_DIGEST = re.compile(r"\Asha256:[0-9a-f]{64}\Z")

# The receipt sessions an accepted integration needs, and the one act each is
# for. Named here because `integration.driver` reaches every one of them AFTER
# a proposal is published, and a deployment missing one would discover it with
# somebody's candidate already on the Authority.
RECEIPT_SESSIONS = ("verification", "review", "approval", "integrator")

# AND THE ONE THAT IS NOT A RECEIPT. Publication happens while the producer
# assignment is still live, before the checkpoint fences it, so the session
# that performs it is reached EARLIER than any of the four above -- and a
# deployment missing it would discover that with a frozen result it can never
# publish. Its three capabilities are named because `retain_proposal` reads the
# canonical target and `publish_candidate` performs the act and reads back what
# the Authority recorded.
PUBLISHER_CAPABILITIES = ("publish", "proposal", "canonical_target")

# WHICH SESSION METHODS EACH ACTOR IS REACHED THROUGH. A SHAPE, not an
# authorization: `session.py` installs the whole transition table on the class,
# so every minted session answers every one of these names. Kept because an
# object that is not a session at all should be refused as that.
_SESSION_METHODS = {"verification": ("verify",), "review": ("review",),
                    "approval": ("approve",),
                    "integrator": ("integrate", "receipt"),
                    "publisher": PUBLISHER_CAPABILITIES}

# AND THE GRANT EACH RECEIPT ACTUALLY REQUIRES, in the Work's own scope.
# REVIEW 2026-09-07T14-12-42Z [P1]: this deployment proved neither, so a
# receipt participant holding no grant composed successfully and refused at
# `_write_receipt` -- after publication, which is the one place a deployment
# cannot recover from. The four words are the Authority's own capability
# vocabulary and are compared through its own reader.
#
# `publisher` IS ABSENT ON PURPOSE: publication is authorized by the producer's
# live assignment, not by a grant. See `_sessions`.
RECEIPT_CAPABILITIES = {"verification": "verify", "review": "review",
                        "approval": "approve", "integrator": "integrate"}

# What a credential must never be: bytes in a configuration document. The
# member names are the ones the contracts layer already refuses on a durable
# surface, mirrored here so a deployment document is refused at read time.
SECRET_MEMBERS = ("bearer", "token", "password", "authorization",
                  "access_token", "claim_token", "secret")

# WHERE THIS DEPLOYMENT KEEPS THE INTEGRATION DELIVERY, under the configured
# state root and therefore already proved outside the checkout. Named rather
# than configured because it is this composition's own layout: an operator who
# could point it somewhere else would be choosing a second mutable root for
# the one rule `_outside` already keeps.
INTEGRATION_HOME = "integration"

# The pool's separation class. `provider-diverse` is the honest word for three
# separately configured deployments with their own images, credentials and
# participants, and it is the strongest of the three the scheduler names.
SEPARATION_CLASS = "provider-diverse"

# How long the production Git runner waits for one bounded command. A profile
# command that never returns is a serving loop that never ticks again.
GIT_SECONDS = 300


def _resume_exits(leave):
    """Job 05K round 11: the two exits of a resume hold (cancel this Run,
    then re-run its Job) AS DATA, in the one shape every refusal's exits have
    (05L-D): `{label, command: <argv> | None, text}`. `leave` is
    `account_identities.cancel_exit`'s answer; each complete command line it
    quoted splits back into exactly the words it was built from, and a hold
    that can print no command carries None and says why in `text`."""
    import shlex
    from baton_v12.job_manager import account_pause
    from baton_v12.worker_manager.integration_retirement import _exit
    return [_exit(one["label"], None if one["command"] is None else shlex.split(one["command"]), one["text"])
            for one in account_pause.exits_of((), leave)[1:]]


def _refuse(message, *, category="integrity", code="schema"):
    raise ContractRefusal(category, code, message)


def _document(value, what, members, optional=()):
    """Exactly these members, and the few a variant may add.

    W119405: `optional` is how the multi-Job variant carries `job_bindings`
    without the one-Job document growing a member. Absence is still absence and
    an unknown member is still refused; what an optional name buys is a
    document that can be REFUSED FOR ITS OWN REASON -- a `/1` deployment
    carrying bindings is told that it binds one Job through its own members,
    rather than being told it has an unknown field.
    """
    if type(value) is not dict:
        _refuse(f"{what} is one object")
    held = sorted(one for one in value if one not in optional)
    if held != sorted(members):
        _refuse(f"{what} carries exactly {', '.join(sorted(members))}")
    return value


def _text(value, what):
    if type(value) is not str or not value:
        _refuse(f"{what} is non-empty text")
    return value


def _path(value, what):
    _text(value, what)
    if not os.path.isabs(value) or os.path.normpath(value) != value:
        _refuse(f"{what} is one canonical absolute path")
    return value


def _digest(value, what):
    _text(value, what)
    if not _DIGEST.match(value):
        _refuse(f"{what} is a sha256 digest")
    return value


def _no_secret(value, where):
    """A deployment document carrying credential bytes is refused as one.

    WALKED RATHER THAN SPOT-CHECKED, because the member that matters is
    whichever one somebody added last. This is the same rule the contracts
    layer applies to a durable surface, applied to the document that CONFIGURES
    the surface -- a bearer never has to reach a manifest to have leaked.
    """
    if isinstance(value, dict):
        for name, below in value.items():
            if str(name).lower() in SECRET_MEMBERS:
                _refuse(f"the deployment configuration carries {name!r} at "
                        f"{where or 'its root'}; credential material reaches "
                        f"a worker through the provider registry and never "
                        f"through this document", category="policy",
                        code="denied")
            _no_secret(below, f"{where}.{name}" if where else str(name))
    elif isinstance(value, list):
        for index, below in enumerate(value):
            _no_secret(below, f"{where}[{index}]")
    return value


def _outside(place, checkout, what):
    """Mutable deployment state never lives inside the checkout.

    A run that wrote its stores, workspaces or launch material into the working
    tree would make an ordinary status or diff report the manager's own runtime
    as somebody's change -- and a cleanup that removed it would be removing
    repository content. The rule is stated once and applied to every mutable
    root this deployment names.
    """
    resolved = os.path.realpath(place)
    if resolved == checkout or resolved.startswith(checkout.rstrip("/") + "/"):
        _refuse(f"{what} at {place!r} is inside the checkout at {checkout!r}; "
                f"mutable deployment state belongs outside the working tree",
                category="policy", code="denied")
    return place


def _checkout():
    """This distribution's own working tree -- or, FROZEN, the bundle itself.

    W183883, OWNER-PYINSTALLER-20260916.md. In a one-folder bundle there is no
    working tree: `__file__` sits inside the bundle's own directory, so walking
    three parents up answered the INSTANCE DESTINATION and refused that
    destination's own `db/` for being "inside the checkout". The rule this
    serves is that mutable deployment state must never be written into the
    CODE'S OWN TREE -- and frozen, that tree is the bundle. So the bundle is
    what is answered, which keeps the rule exactly as strong: a store inside
    `distro/` is still refused, and the destination beside it is not.
    """
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        # THE WHOLE DISTRO, not just `_MEIPASS`. W183883 review [K4]: for a
        # one-folder build `_MEIPASS` is `<distro>/_internal`, so answering it
        # protected the libraries and left `<distro>/` itself open -- a store
        # written beside the executable passed. The folder that holds the code
        # is the folder the code must not be asked to write into, and the
        # instance's own mutable siblings are OUTSIDE it.
        return os.path.dirname(os.path.realpath(sys._MEIPASS))
    return os.path.realpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "..", ".."))


def held_configuration(document, *, checkout=None):
    """One closed deployment document, proved before anything is opened.

    EVERY REFUSAL HERE IS ONE A LATER OPERATION WOULD ALSO MAKE, and that is
    the point rather than a redundancy: the later ones happen after an
    Authority is open, a workspace group is configured and a container may be
    running, and their message describes the wrong moment.
    """
    # THE SECRET SWEEP RUNS FIRST, which is the contracts layer's own rule
    # applied here: a document carrying a bearer is refused AS THAT rather
    # than as whatever structural fault is also in it, because the two answers
    # send a caller to different places -- one to a schema, one to a leak.
    _no_secret(document, "")
    # OWNED AS A COPY, because this reading REPLACES members with the owned
    # forms of them -- each worker's deployment becomes the document
    # `single_worker._held` derived rather than the one that was written. A
    # validator that rewrote its caller's operand would leave that caller
    # holding something it never wrote, and the observation surface below
    # reads the original for exactly that reason.
    binds_nothing = _binds_nothing(document)
    given = dict(_document(document, "a stage-execution configuration",
                           _INSTANCE_MEMBERS if binds_nothing else _MEMBERS,
                           optional=_OPTIONAL_MEMBERS))
    if given["schema"] not in CONFIG_SCHEMAS:
        _refuse(f"this deployment reads {' or '.join(CONFIG_SCHEMAS)} and this "
                f"document is {given['schema']!r}")
    # W161230 A.4: THE MANAGED PREPARATION SELECTION, PROVED HERE.
    #
    # Review claim169721 [P1]: I validated it in `_integration_operations`,
    # which runs long after this document was accepted -- so seven malformed
    # values were admitted by preflight and refused only once workers and
    # resources were being composed. `held_configuration`'s own docstring says
    # why that is the wrong moment: the later refusal happens with an Authority
    # open and a workspace group configured, and it describes a different
    # failure than the one the operator actually made.
    _prepares(given)
    _text(given["authority_uuid"], "the configured Authority")
    if not binds_nothing:
        _text(given["job_work_id"], "the implementation Work")
        _text(given["review_work_id"], "the review Work")
        _text(given["canonical_target_id"], "the canonical target")
        _text(given["line_declared_base"], "the line's declared base revision")
    _text(given["checkpoint_profile"], "the checkpoint profile name")
    _text(given["retention_disposition"], "the retention disposition")
    # OWNED WHERE EVERY OTHER MEMBER IS OWNED. An unreadable value here would
    # otherwise be discovered by `routed`, which runs after a verdict has been
    # recorded -- the wrong moment to learn that a deployment cannot say what
    # it meant.
    if "correction_policy" in given:
        if given["correction_policy"] not in CORRECTION_POLICIES:
            _refuse(f"a correction policy is one of "
                    f"{', '.join(CORRECTION_POLICIES)}; this is "
                    f"{given['correction_policy']!r}")
    # Job 054: THE CORRECTION-ROUND ALLOWANCE, owned here for the same
    # reason: a value `routed` could not read would surface only after a
    # verdict had been recorded.
    if "correction_rounds" in given:
        from baton_v12.job_manager import job_control
        job_control.configured_rounds(
            given["correction_rounds"],
            "the deployment's correction_rounds")
    _digest(given["retention_policy_digest"], "the retention policy digest")
    _document(given["receipt_participants"], "the receipt participants",
              _RECEIPT_MEMBERS)
    for name in _RECEIPT_MEMBERS:
        _text(given["receipt_participants"][name],
              f"the {name} receipt participant")
    for name in ("pool_generation", "policy_generation"):
        if type(given[name]) is not int or type(given[name]) is bool \
                or given[name] < 1:
            _refuse(f"a {name.replace('_', ' ')} counts from one")
        # AND IT IS BOUNDED ABOVE BY THE AUTHORITY'S OWN INTEROPERABLE RANGE.
        # REVIEW 2026-09-07T14-44-03Z [P2]: this checked only that the value
        # counted from one, so `policy_generation=9007199254740992` composed
        # successfully -- creating the integration store, configuring the
        # workspace group and activating a pool -- and the approval Session
        # refused the same operand later, with a frozen candidate already
        # published and nothing to do about it. The bound is the Authority's
        # published constant rather than a number spelled here, because a
        # second copy of a range is a second thing to keep equal.
        #
        # BOTH MEMBERS, because they are one rule read once: each is an
        # integer this deployment carries into a document somebody else
        # validates, and leaving one of the pair unbounded would be an
        # exemption with no reason behind it. This is the existing range, not
        # a new policy: no equality with `Authority.policy_generation()` is
        # required or implied, and the same review resolved that question
        # explicitly.
        if given[name] > MAX_SAFE_INTEGER:
            _refuse(f"a {name.replace('_', ' ')} is bounded by the "
                    f"interoperable integer range and {given[name]} is above "
                    f"{MAX_SAFE_INTEGER}", category="integrity", code="limit")

    here = os.path.realpath(checkout or _checkout())
    for name in ("authority_store", "integration_store", "state_root"):
        _path(given[name], f"the configured {name}")
    for name in ("integration_store", "state_root"):
        _outside(given[name], here, f"the configured {name}")

    # THE ONE WORK COMPARISON THIS DEPLOYMENT OWNS. A review stage pointed at
    # another Work would attach a reviewer to a checkpoint from a line this Job
    # never wrote, and the lifecycle would be perfectly happy about it: both
    # sides are valid, they are simply not the same Work.
    if not binds_nothing and given["job_work_id"] != given["review_work_id"]:
        _refuse(f"the implementation stage names Work "
                f"{given['job_work_id']!r} and the review stage names "
                f"{given['review_work_id']!r}; one Job's review is over its "
                f"own implementation", category="refused",
                code="precondition")

    _document(given["integration_profile"], "the integration profile",
              _PROFILE_MEMBERS)
    given["workers"] = _held_workers(
        given["workers"], here, given["authority_uuid"],
        many=given["schema"] == MULTI_CONFIG_SCHEMA,
        empty_ok=binds_nothing)
    given["job_bindings"] = _held_bindings(given)
    given["result_judgment_workers"] = _held_judgments(given, here)
    given["analysis_worker"] = _held_analysis(given, here)
    from baton_v12.worker_manager import provider_home
    deployments = [one["deployment"] for one in given["workers"]]
    deployments += [one["deployment"] for group in (given["result_judgment_workers"] or {}).values() for one in group.values()]
    if given["analysis_worker"] is not None:
        deployments.append(given["analysis_worker"]["deployment"])
    excluded = [here]
    for one in deployments:
        excluded.extend(one[key] for key in ("workspace_storage", "nominated_source", "launch_home", "credential_home"))
        if one.get("provider_context") is not None:
            excluded.append(one["provider_context"]["storage"])
    for one in deployments:
        if one.get("provider_contract") is not None:
            try:
                provider_home.check_placement(one["provider_home_root"], excluded)
            except ValueError as failure:
                _refuse(str(failure), category="refused", code="precondition")
    if given.get("private_verifier") is not None:
        from tools.private_verifier_storage import configured_factory
        given["private_verifier"] = configured_factory(given["private_verifier"])
    if given.get("recovery_verification") is not None:
        from tools.recovery_execution import configured_verification
        given["recovery_verification"] = configured_verification(given["recovery_verification"])
    return given


def _held_analysis(given, checkout):
    """The declared retained-failure analysis worker, held before use.

    W385623 / REC-8. WHAT THIS PROVES, and each one is a fault a later moment
    would describe from the wrong place -- the whole reason
    `held_configuration` exists:

      the member carries exactly its five facts;
      the worker identity collides with no stage worker and no judgment;
      the deployment is a complete one, held by `single_worker`'s own
        validator rather than by a second copy of its rules here;
      it names THIS Authority;
      it launches the accepted `review` launch contract;
      its participant is NOT one of this deployment's stage participants,
        because an analyst that is also this Job's coder or reviewer would
        make the analysis of a failure attributable to whoever caused it;
      it retains its report, because an owner item names evidence that must
        still be there when the owner reads it;
      it uses the manager's one configured workspace storage; and
      every path it names lies outside the checkout, exactly as a stage
        worker's must.

    AND THE DECLARATION IS PRODUCED HERE, through the product's own producer,
    so a document this function returns has already been proved to be a
    `baton.v12.recovery-analysis-worker/1` that the Job manager will accept.
    A configuration that could not produce one is refused while nothing is
    open rather than at the first retained failure, which may be days later.

    ABSENT IS AN ANSWER. A deployment that declares no analyst exposes no
    recovery seam, the Job manager's pass is never reached, and every accepted
    document in this tree keeps meaning exactly what it meant.
    """
    configured = given.get("analysis_worker")
    if configured is None:
        return None
    one = _document(configured, "the declared analysis worker",
                    _ANALYSIS_MEMBERS)
    worker_id = _text(one["worker_id"], "the analysis worker's id")
    identities = {held["worker_id"] for held in given["workers"]}
    for judges in (given.get("result_judgment_workers") or {}).values():
        identities.update(held["worker_id"] for held in judges.values())
    if worker_id in identities:
        _refuse(f"the declared analysis worker names {worker_id!r}, which "
                f"this deployment already configures; an analysis execution "
                f"is its own identity and not a stage worker's or a judge's",
                category="refused", code="precondition")
    deployment = single_worker._held(one["deployment"],
                                     roles=(ANALYSIS_LAUNCH_ROLE,))
    if deployment["authority_uuid"] != given["authority_uuid"]:
        _refuse(f"the declared analysis worker names Authority "
                f"{deployment['authority_uuid']!r} and this deployment is "
                f"configured for {given['authority_uuid']!r}",
                category="refused", code="capability")
    if deployment["launch_role"] != ANALYSIS_LAUNCH_ROLE:
        _refuse(f"the declared analysis worker launches the "
                f"{deployment['launch_role']!r} role; an analysis reuses the "
                f"accepted {ANALYSIS_LAUNCH_ROLE!r} launch contract",
                category="refused", code="precondition")
    # THE ANALYST IS NOBODY WHO SERVES THIS JOB'S STAGES. `INDEPENDENT`
    # already forbids the implementation and review stages sharing a
    # participant; this is the same rule for the actor that explains why one
    # of them failed, and it fails closed before anything is opened.
    stages = {held["deployment"]["participant"] for held in given["workers"]}
    if deployment["participant"] in stages:
        _refuse(f"the declared analysis worker executes as "
                f"{deployment['participant']!r}, which serves a stage of this "
                f"deployment; an analysis of a retained failure is not "
                f"attributed to the participant that produced it",
                category="policy", code="denied")
    if deployment["retention_disposition"] != "retain":
        _refuse("an analysis report must be retained for the owner item that "
                "names it", category="refused", code="precondition")
    if given["workers"] and deployment["workspace_storage"] != \
            given["workers"][0]["deployment"]["workspace_storage"]:
        _refuse("the analysis worker uses the manager's one configured "
                "workspace storage", category="refused", code="precondition")
    for name in ("workspace_storage", "launch_home", "credential_home"):
        _outside(deployment[name], checkout,
                 f"the declared analysis worker's {name}")
    held = {"worker_id": worker_id,
            "principal": _text(one["principal"],
                               "the analysis worker's principal"),
            "capability_digest": _digest(
                one["capability_digest"],
                "the analysis worker's capability digest"),
            "owner_destination": _text(
                one["owner_destination"],
                "the analysis owner item's destination"),
            "deployment": deployment}
    # PRODUCED AND VALIDATED WHILE NOTHING IS OPEN. The product owns what a
    # declaration is; this names the four facts that are the deployment's.
    held["declaration"] = failure_analysis.declared_analysis_worker(
        {"worker_id": worker_id,
         "participant": deployment["participant"],
         "principal": held["principal"],
         "capability_digest": held["capability_digest"]},
        what="the declared analysis worker")
    return held


def _held_judgments(given, checkout):
    """Every configured derived-result judgment execution, held before use.

    W103068. WHAT THIS PROVES, and each one is a fault a later moment would
    describe from the wrong place: the member is a mapping keyed by a Job this
    deployment actually binds; each Job names EXACTLY the three judgment kinds,
    because two of three judgments is not an authorization; each value carries a
    worker id and a complete deployment, held by `single_worker`'s own validator
    rather than by a second copy of its rules here; each deployment launches the
    accepted review role; each participant IS the `receipt_participants` member
    of its own kind, so an execution cannot be configured for somebody who is not
    that judgment's owner; no judgment identity collides with a stage worker or
    with another judgment; and every judgment path lies outside the checkout,
    exactly as a stage worker's must.

    ABSENT IS AN ANSWER. A deployment that never reconciles needs no consumer,
    and every accepted document in this tree predates this member.
    """
    configured = given.get("result_judgment_workers")
    if configured is None:
        return None
    if type(configured) is not dict or not configured:
        _refuse("result_judgment_workers is a non-empty mapping from a bound "
                "Job id to that Job's three configured judgment executions")
    bound = {one["job_id"] for one in given["job_bindings"]}
    unknown = sorted(one for one in configured if one not in bound)
    if unknown:
        _refuse(f"result_judgment_workers names Jobs {unknown} that this "
                f"deployment binds nothing for; a derived result belongs to one "
                f"Job's line and target", category="refused",
                code="precondition")
    identities = {one["worker_id"] for one in given["workers"]}
    judges = dict(given["receipt_participants"])
    if sorted(_JUDGMENT_KINDS) != sorted(_RECEIPT_MEMBERS):
        _refuse(f"this build reads judgment kinds {_JUDGMENT_KINDS} and receipt "
                f"participants {_RECEIPT_MEMBERS}; an execution configured for "
                f"a kind nobody records is one nothing can adopt")
    held = {}
    for job_id in sorted(configured, key=lambda one: str(one)):
        entry = _document(configured[job_id],
                          f"Job {job_id!r}'s judgment executions",
                          _JUDGMENT_KINDS)
        held[job_id] = {}
        for kind in _JUDGMENT_KINDS:
            what = f"Job {job_id!r}'s {kind} judgment execution"
            one = _document(entry[kind], what, _JUDGMENT_MEMBERS)
            worker_id = _text(one["worker_id"], f"{what}'s worker id")
            if worker_id in identities:
                _refuse(f"{what} names worker {worker_id!r}, which this "
                        f"deployment already configures; a judgment execution "
                        f"is its own identity and not a stage worker's",
                        category="refused", code="precondition")
            identities.add(worker_id)
            deployment = single_worker._held(one["deployment"],
                                             roles=(JUDGMENT_LAUNCH_ROLE,))
            if deployment["authority_uuid"] != given["authority_uuid"]:
                _refuse(f"{what} names Authority "
                        f"{deployment['authority_uuid']!r} and this deployment "
                        f"is configured for {given['authority_uuid']!r}",
                        category="refused", code="capability")
            if deployment["launch_role"] != JUDGMENT_LAUNCH_ROLE:
                _refuse(f"{what} launches the "
                        f"{deployment['launch_role']!r} role; a judgment reuses "
                        f"the accepted {JUDGMENT_LAUNCH_ROLE!r} launch contract",
                        category="refused", code="precondition")
            # THE EXECUTION AND THE JUDGE ARE ONE FACT. `receipt_participants`
            # already says who records this kind of judgment; an execution
            # configured for anybody else would produce a report this
            # deployment could never turn into that owner's receipt.
            if deployment["participant"] != judges[kind]:
                _refuse(f"{what} executes as {deployment['participant']!r} and "
                        f"this deployment's {kind} judgment belongs to "
                        f"{judges[kind]!r}", category="policy", code="denied")
            if deployment["workspace_storage"] != given["workers"][0]["deployment"]["workspace_storage"]:
                _refuse("judgment workers use the manager's one configured workspace storage",
                        category="refused", code="precondition")
            if deployment["retention_disposition"] != "retain":
                _refuse("judgment reports must be retained for receipt adoption",
                        category="refused", code="precondition")
            for name in ("workspace_storage", "launch_home",
                         "credential_home"):
                _outside(deployment[name], checkout, f"{what}'s {name}")
            held[job_id][kind] = {"worker_id": worker_id,
                                  "deployment": deployment}
    return held


def _settleable(worker_id, workers):
    """W02X: an unconfigured source worker is history; one in another role is a fault."""
    return all(one["worker_id"] != worker_id for one in workers)


def live_unproduced(given, job_store, control_store=None):
    """W02X: `(job_id, worker_id)` of every LIVE Job whose source worker is not configured.

    Terminal is the Job store owner's answer (`admission_drain.job_terminal`),
    never inferred from the configuration. A terminal Job's binding keeps
    naming its removed worker; a live one would have nothing to run on.
    """
    producers = {one["worker_id"] for one in _producers(given)}
    return [(one["job_id"], one["source_worker_id"]) for one in given["job_bindings"]
            if one["job_id"] is not None and one["source_worker_id"] not in producers
            and not admission_drain.job_terminal(job_store, one["job_id"], admission_drain.observer(control_store))]


def _producers(given, roles=("implementation",)):
    """084L, 084L3 (owner Round 12: a configured role restricts nothing): THE WORKERS A JOB'S SOURCE MAY NAME. Under
    the multi-Job document every worker that takes template stages (`bootstrap.lanes_of`: any role but an
    operation's, or none); the one-Job document's configured ROLES are its binding itself (`_held_bindings`)."""
    if given.get("schema") == MULTI_CONFIG_SCHEMA:
        return bootstrap.by_lane(given["workers"]).get("implementation", [])
    return [one for one in given["workers"] if one["role"] in roles]


def _held_bindings(given):
    """Every Job's own binding, or the one the one-Job document already is.

    W119405. THE ONE-JOB DOCUMENT IS NOT ASKED FOR A NEW MEMBER. It already
    names a Work, a review Work, a declared base and a canonical target, and
    its single implementation worker already carries the source -- so its
    binding is DERIVED from what it says rather than duplicated beside it, and
    every existing assertion about those members stands untouched. Carrying
    `job_bindings` in a `/1` document is refused, because two places for one
    fact is how they drift.

    THE MULTI-JOB DOCUMENT SAYS THEM PER JOB, and each entry is held here
    before anything durable is set up: one entry per Job, `source_worker_id`
    naming a configured implementation worker, and the implementation and
    review Works equal -- the accepted review-cycle provider keys one line by
    one `(authority, work)` pair and `attach_review` binds the reviewer to the
    writer's own Work, so a review Work that differed could never attach.
    """
    producers = {one["worker_id"] for one in _producers(given)}
    if given["schema"] != MULTI_CONFIG_SCHEMA:
        if "job_bindings" in given:
            _refuse(f"a {CONFIG_SCHEMA} deployment binds one Job through its "
                    f"own members and names no job_bindings; two places for "
                    f"one fact is how they drift")
        return [{"job_id": None, "job_work_id": given["job_work_id"],
                 "review_work_id": given["review_work_id"],
                 "line_declared_base": given["line_declared_base"],
                 "canonical_target_id": given["canonical_target_id"],
                 "source_worker_id": sorted(producers)[0]}]
    bindings = given.get("job_bindings")
    # AN INSTANCE BINDS NOTHING, AND SAYS SO. OWNER-FRESH-INSTALL-20260916.md:
    # a fresh installation has zero Jobs and starts a real idle scheduler over
    # empty stores. `_document` has already refused such a document if it also
    # carried a global Work, base or target, so the two forms cannot be mixed.
    if bindings == []:
        return []
    if type(bindings) is not list or not bindings:
        _refuse(f"a {MULTI_CONFIG_SCHEMA} deployment names its job_bindings as "
                f"a list -- the empty one when it binds no Job at all, and "
                f"otherwise one entry per Job; a Job this deployment cannot "
                f"bind is one it cannot serve")
    held, seen = [], set()
    for one in bindings:
        binding = _document(one, "a configured Job binding", _BINDING_MEMBERS, optional=("work_selection", "project_source", "project_pool"))
        job_id = _text(binding["job_id"], "a bound Job identity")
        if job_id in seen:
            _refuse(f"two bindings are configured for Job {job_id!r}; a Job "
                    f"binds one source, base, Work and target")
        _text(binding["job_work_id"], f"Job {job_id}'s implementation Work")
        _text(binding["review_work_id"], f"Job {job_id}'s review Work")
        _text(binding["line_declared_base"], f"Job {job_id}'s declared base")
        _text(binding["canonical_target_id"], f"Job {job_id}'s target")
        _text(binding["source_worker_id"], f"Job {job_id}'s source worker")
        # W02X: A TERMINAL JOB KEEPS ITS HISTORY AFTER ITS WORKER IS REMOVED.
        # This validator holds no Job store, so it cannot tell a terminal Job
        # from a live one; `live_unproduced` refuses the live ones by name
        # where the store is held (`operations_from`, the bootstrap preflight).
        if binding["source_worker_id"] not in producers and not _settleable(binding["source_worker_id"], given["workers"]):
            _refuse(f"Job {job_id!r} binds its source to worker "
                    f"{binding['source_worker_id']!r}, which this deployment "
                    f"configures in another role",
                    category="refused", code="precondition")
        if binding["job_work_id"] != binding["review_work_id"]:
            _refuse(f"Job {job_id!r} implements {binding['job_work_id']!r} and "
                    f"reviews {binding['review_work_id']!r}; one development "
                    f"line carries one Work, so those stages could never be "
                    f"attached", category="refused", code="precondition")
        if "project_pool" in binding and (binding["project_pool"] is not True or "project_source" not in binding):
            _refuse("project pool selection requires a frozen project source")
        if "project_source" in binding:
            source = _document(binding["project_source"], "a Job project source", ("project_uuid", "source", "revision"))
            from baton_v12.job_manager.creation import ordinary_uuid
            ordinary_uuid(source["project_uuid"], what="project UUID")
            if source["revision"] != binding["line_declared_base"]:
                _refuse("project source revision differs from Job starting revision")
            source_boundary.nominate_source(source["source"])
        if "work_selection" in binding:
            _nominated_binding(binding, given.get("authority_uuid"))
        seen.add(job_id)
        held.append(binding)
    return held


def _held_workers(workers, checkout, authority_uuid, *, many=False,
                  empty_ok=False):
    """The pool, and every rule that decides whether it could serve.

    W119403 ADDS ONE ADMISSION AND NOTHING ELSE. `many` is the multi-worker
    variant, and the only rule it relaxes is "one worker per role". Every other
    rule below applies to every worker exactly as it did: the Authority
    comparison first, `single_worker`'s own launch validation, the launch-role
    agreement, the outside-the-checkout paths, every role served, and the
    participant/principal independence an honest review depends on.

    AND IT ADDS ONE RULE `/1` GOT FOR FREE. With one worker per role, worker
    identities were unique because roles were; with several, two workers could
    be configured under one identity and the pool would then have two entries
    the scheduler cannot tell apart. So identity uniqueness is stated here.
    """
    if type(workers) is not list:
        _refuse("a stage-execution configuration names its workers as a list")
    profiles = [worker["deployment"].get("writer_trust") for worker in workers if isinstance(worker, dict) and isinstance(worker.get("deployment"), dict)]
    if any(profile is not None and not isinstance(profile, str) for profile in profiles):
        _refuse("writer-trust manifest must be an absolute path")
    if any(profiles) and (not all(profiles) or len(set(profiles)) != 1):
        _refuse("writer-trust profile must cover every configured worker through one pinned manifest")
    if any(profiles):
        instances = [worker["deployment"].get("writer_instance") for worker in workers]
        if any(not isinstance(instance, str) or not instance for instance in instances) or len(set(instances)) != 1:
            _refuse("writer-trust workers must bind one explicit instance identity")
    if not workers:
        # NO CAPACITY, AND ONLY FOR THE INSTANCE THAT BINDS NOTHING.
        # A deployment that binds a Job and configures nobody to serve it is
        # still refused below, by the every-role-served rule it has always
        # had; `empty_ok` is the instance-only document, which binds no Job.
        if not empty_ok:
            _refuse("a stage-execution configuration names its workers as a "
                    "non-empty list; a deployment that binds a Job and "
                    "configures nobody to serve it could never serve it")
        return []
    held = []
    seen_roles, participants, principals = {}, {}, {}
    identities = set()
    for one in workers:
        worker = _document(one, "a configured worker", _WORKER_MEMBERS)
        _text(worker["worker_id"], "a worker id")
        # 084L (DESIGN SCH-1c): A STAGE WORKER NAMES NO ROLE (`role: null`, `bootstrap.serves`): a provider account
        # in an image, serving every template stage in the lane its stage's kind selects.
        role = None if worker["role"] is None else _text(worker["role"], "a worker role")
        if role is not None and role not in WORKER_ROLES:
            _refuse(f"{role!r} is not a stage role; this deployment composes "
                    f"{', '.join(ROLES)}")
        # THE ROLE RULE FIRST, so the one-Job variant's refusal is the exact
        # sentence it has always been rather than one about identities.
        if role in seen_roles and not many and role != "research":
            _refuse(f"two workers are configured for the {role} stage; each "
                    f"stage is served by exactly one")
        if one["worker_id"] in identities:
            _refuse(f"two workers are configured under the identity "
                    f"{one['worker_id']!r}; the pool tells its workers apart "
                    f"by that identity and cannot hold it twice")
        # THE AUTHORITY COMPARISON COMES FIRST, before the launch validator,
        # so a worker configured for another Authority is refused as THAT.
        # `_held` would also refuse it, through whichever of its own rules the
        # mismatch happens to break first -- and a message about a bootstrap
        # manifest sends a reader to the wrong document.
        named = worker["deployment"]
        if type(named) is dict \
                and named.get("authority_uuid") != authority_uuid:
            _refuse(f"the {role or 'stage'} worker names Authority "
                    f"{named.get('authority_uuid')!r} and this deployment is "
                    f"configured for {authority_uuid!r}", category="refused",
                    code="capability")
        # THE LAUNCH HALF IS `single_worker`'S OWN DOCUMENT, held by its own
        # validator. A second copy of those rules here is a second place for
        # them to drift from the composition that actually uses them.
        deployment = single_worker._held(named, roles=WORKER_ROLES)
        # THE WORKER'S OWN ROLE AND THE STAGE IT IS CONFIGURED FOR ARE ONE
        # FACT. `_SingleWorker` holds every stage it is offered to its
        # configured `launch_role`, so a worker composed under this
        # deployment's `review` role while its own document says
        # `implementation` would refuse every review stage it was ever
        # allocated -- at the offer, one tick at a time, forever.
        if deployment["launch_role"] != role:
            _refuse(f"the {role or 'stage'} worker's own deployment launches the "
                    f"{deployment['launch_role']!r} role; a stage is served "
                    f"by a worker configured for it", category="refused",
                    code="precondition")
        for name in ("workspace_storage", "launch_home", "credential_home"):
            _outside(deployment[name], checkout,
                     f"the {role or 'stage'} worker's {name}")
        identities.add(worker["worker_id"])
        seen_roles.setdefault(role, []).append(worker["worker_id"])
        participants.setdefault(deployment["participant"], []).append(role)
        principals.setdefault(deployment["principal"], []).append(role)
        held.append({"worker_id": worker["worker_id"], "role": role,
                     "deployment": deployment})
    # THE INTEGRATION ROLE IS OPTIONAL, owner 2026-09-20T14:57:48Z
    # (W202663, the PR model): a deployment may compose producer and
    # reviewer only -- integration is a human act or an explicitly
    # submitted ordinary Job, never an obligatory worker. Implementation
    # and review remain required: a Job that cannot be produced or
    # independently reviewed serves nothing.
    # OWNER 2026-12-15 (Job 04S): AND NO ROLE IS REQUIRED. A pool may configure
    # implementers only. Implementation choice (04S), pending owner
    # confirmation: creation refuses a Job that owes a stage no worker serves
    # (`creation_ports.DeploymentDerivation`, and `bootstrap.held` for an
    # install document's own Jobs), naming the role.
    # W385695 (review 2026-11-23T18-55-03Z R1): ONE DEDICATED PUBLICATION
    # WORKER. It is the reusable capacity every approved recovery is derived
    # for -- `publication_input_identity` and the admission both name "the"
    # installed publication worker -- so two would be two answers to a
    # question asked in the singular; and the contract's words for it are "a
    # dedicated deterministic publication worker/participant ... its own
    # principal", because a recovery's reviewer is held independent of both
    # the original producer and the publisher. Held here, in the validator
    # both the install path and `pool add-worker` call.
    publishers = seen_roles.get(PUBLICATION_ROLE, [])
    if len(publishers) > 1:
        _refuse(f"this deployment configures {len(publishers)} publication "
                f"workers ({', '.join(publishers)}) and serves recoveries "
                f"through exactly one installed, reusable publisher")
    for value, roles in list(participants.items()) + list(principals.items()):
        if PUBLICATION_ROLE in roles and len(roles) > 1:
            _refuse(f"{value!r} is configured for the publication worker and "
                    f"also for {', '.join(sorted(set(roles) - {PUBLICATION_ROLE}))}; "
                    f"the deterministic publisher is a dedicated participant "
                    f"with its own principal", category="policy",
                    code="denied")
    _independent(participants, "participant")
    _independent(principals, "principal")
    return held


def _independent(holder, what):
    """No identity may serve two roles independence forbids sharing."""
    for value, roles in holder.items():
        for left, right in INDEPENDENT:
            if left in roles and right in roles:
                _refuse(f"{value!r} is configured as the {what} of both the "
                        f"{left} and {right} stages; an independent review is "
                        f"not one the implementer performs", category="policy",
                        code="denied")


def _sessions(sessions, authority, scope):
    """Every receipt session, proved to be AUTHORIZED before publication.

    `integration.driver` reaches all four AFTER a proposal is on the Authority.
    A deployment that discovered a missing one there would have published
    somebody's candidate and then been unable to accept it.

    REVIEW 2026-09-07T14-12-42Z [P1]: THIS ASKED THE WRONG QUESTION. It checked
    that each session object had a callable method of the right name -- and
    every minted session has every one of them, because `session.py` installs
    the whole table on the class. So a deployment naming a receipt participant
    that holds no grant at all passed this gate, and `_write_receipt` refused
    it later with a frozen candidate already published and unacceptable.
    Presence of a method is the object's SHAPE; whether that actor may write
    the receipt is the Authority's DECISION, and only the Authority has it.

    So both are asked, and they are separate sentences. The shape check stays
    because a fixture or a future mint that answered a different object should
    be refused as that rather than through an attribute error three steps on;
    it is deliberately no longer worded as a capability. The authorization is
    `holds_capability` in the SCOPE THE RECEIPT WILL BE WRITTEN IN, which is
    the target Work's own -- see `_work_scope`.

    THE PUBLISHER IS DELIBERATELY NOT AUTHORIZED HERE, and that is not an
    omission. `Authority.publish` takes the producer's LIVE ASSIGNMENT as its
    compare-and-swap operand rather than a capability grant, so there is no
    grant to prove and inventing one to check would be asserting a rule the
    authority does not keep. Its identity is still proved: it is derived from
    the implementation worker, and `_minted` refuses a malformed one.
    """
    if type(sessions) is not dict:
        _refuse("the accepted-integration sessions are one object")
    # W119403: EVERY PUBLISHER, AND THERE IS AT LEAST ONE. With one producer
    # that is the single `publisher` session this deployment has always minted;
    # with several it is one per producer participant, because
    # `Authority.publish` takes the PRODUCER's live assignment and a session
    # refuses to act on an assignment naming somebody else. Each is held to
    # exactly the publisher's own verb table.
    publishers = tuple(sorted(one for one in sessions
                              if one == "publisher"
                              or one.startswith(PUBLISHER_PREFIX)))
    if not publishers:
        _refuse("this deployment has no publisher session; publication and "
                "the receipts that accept it are reached with somebody's "
                "candidate already frozen", category="refused",
                code="capability")
    for name in RECEIPT_SESSIONS + publishers:
        session = sessions.get(name)
        if session is None:
            _refuse(f"this deployment has no {name} session; publication and "
                    f"the receipts that accept it are reached with somebody's "
                    f"candidate already frozen", category="refused",
                    code="capability")
        for verb in _SESSION_METHODS["publisher" if name in publishers
                                     else name]:
            if not callable(getattr(session, verb, None)):
                _refuse(f"the {name} session has no {verb} method; this is "
                        f"not the runtime face this deployment mints",
                        category="refused", code="capability")
        who = getattr(session, "participant", None)
        if who is None:
            _refuse(f"the {name} session names no participant",
                    category="refused", code="capability")
        capability = RECEIPT_CAPABILITIES.get(name)
        if capability is not None \
                and not authority.holds_capability(who, capability,
                                                   scope=scope):
            _refuse(f"{who!r} writes this deployment's {name} receipt and "
                    f"holds no {capability} capability in {scope}; a receipt "
                    f"is written by the configured actor and the actor is "
                    f"authorized here rather than with somebody's candidate "
                    f"already published", category="policy", code="denied")
    return sessions


def _minted(authority, given, scope):
    """The five actor sessions, minted from the ONE Authority this deployment
    opened and validated before a single stage is served.

    REVIEW 2026-09-07T13-29-13Z [P1]: the public factory called the composer
    with no sessions at all, so `_sessions` was skipped, no `Publication` was
    created, and the serving object had no path to the receipts an accepted
    integration needs. Nothing was missing except a way to GET them -- so this
    is that, and it is a mint rather than a new operand because a deployment
    document carrying session material would be carrying capability bytes,
    which the secret sweep exists to refuse.

    THREE ARE CONFIGURED AND TWO ARE DERIVED, and `_RECEIPT_MEMBERS` records
    why each is which.

    REVIEW 2026-09-07T14-12-42Z [P1]: the mint's own refusal escaped this
    boundary raw. `_mint_session` checks participant grammar and raises the
    Authority's `Refusal`, so a deployment naming `not-an-address` received an
    exception from a package it never asked about -- and the serving loop,
    which handles this module's `ContractRefusal`, did not recognise it as a
    configuration fault at all.
    """
    if _serves_nothing(given):
        # NOTHING TO MINT FOR. A session is an actor's authority to write a
        # receipt in a bound Work's own scope, and this deployment binds none.
        # Minting deployment-scoped ones instead would be granting capability
        # nobody configured -- see `_bound_scope`, which answers None here.
        return None
    participants = dict(given["receipt_participants"])
    participants["integrator"] = \
        given["integration_profile"]["integrator_participant"]
    # W119403: ONE PUBLISHER SESSION PER DISTINCT PRODUCER PARTICIPANT.
    # `Authority.publish` takes the PRODUCER's live assignment as its
    # compare-and-swap operand and a session refuses to act on an assignment
    # naming somebody else -- so a pool with several producers needs several
    # publisher sessions, one for each. Under the one-Job variant this is
    # exactly the single session it has always been.
    producers = sorted({one["deployment"]["participant"]
                        for one in _producers(given, ("implementation", "design"))})
    if len(producers) == 1:
        # UNCHANGED UNDER THE ONE-JOB VARIANT, down to the key: `publisher` is
        # the name every existing consumer and control knows this session by.
        participants["publisher"] = producers[0]
    else:
        for who in producers:
            participants[PUBLISHER_PREFIX + who] = who
    minted = {}
    for name, who in sorted(participants.items()):
        minted[name] = _authority_read(
            f"this deployment's {name} actor {who!r} is not one this "
            f"Authority mints a session for",
            lambda who=who: authority.session(who))
    return _sessions(minted, authority, scope)


def _authority_read(what, read):
    """One Authority read, answered in THIS boundary's vocabulary.

    REVIEW 2026-09-07T14-12-42Z [P1]: a raw `Refusal` escaped the configuration
    boundary. Every other fault a composition can have is a `ContractRefusal`
    carrying a category and a code, which is what the serving loop and this
    module's own callers branch on; one that arrives as another package's
    exception type is a configuration fault nobody can classify.

    The original message is kept, because the Authority's own words are the
    exact reason and this layer has nothing better to say about it.
    """
    try:
        return read()
    except Refusal as refusal:
        _refuse(f"{what}: {refusal}", category="refused", code="capability")


def _work_scope(authority, work_id):
    """The effective scope this Job's receipts will actually be authorized in.

    NOT THE DEPLOYMENT'S, and the difference is the whole point.
    `_write_receipt` derives the scope from the Work the proposal belongs to
    precisely so a grant cannot widen on the way to a receipt -- so a
    configuration proved against `scope:deployment` would accept an actor whose
    grant does not reach this Work, and refuse an actor granted exactly here.
    Read from the Work this deployment is configured for, once, before
    anything durable happens.
    """
    projected = _authority_read(
        f"the configured Work {work_id!r} is not one this Authority holds",
        lambda: authority.project_work(work_id))
    if projected is None:
        _refuse(f"the configured Work {work_id!r} is absent from this "
                f"Authority; a deployment's receipts are authorized in that "
                f"Work's own effective scope and there is none to read",
                category="refused", code="precondition")
    return projected["scope"]

def _bound_scope(authority, given):
    """The one effective scope EVERY bound Work is actually authorized in.

    W119405 review 2026-09-09T18:35Z [P1]: the scope was derived solely from
    the global `job_work_id`, so a second Job's receipts would have been
    written by sessions minted for the FIRST Job's Work. `_write_receipt`
    derives the receipt's scope from the proposal's own Work, so that
    disagreement surfaces with somebody's candidate already frozen.

    EACH BOUND WORK IS AUDITED, and a difference is REFUSED rather than
    widened. Minting one session set per Work is the honest answer to bound
    Works whose grants genuinely differ, and it is a larger cut than this one:
    inventing a grant that reaches both would be the one thing this must never
    do, so the disagreement is named here instead.
    """
    held = {}
    if not given["job_bindings"]:
        # NO BOUND WORK, SO NO SCOPE -- and no receipt session is minted for
        # one. Review 2026-09-16T22-36-58Z: "no bound Work/no capacity means no
        # stage-execution sessions or per-Work grants; do not invent
        # deployment-scoped receipt capability." A scope invented here would be
        # exactly that invention.
        return None
    for binding in given["job_bindings"]:
        work_id = binding["job_work_id"]
        if work_id not in held:
            held[work_id] = _work_scope(authority, work_id)
    if len(set(held.values())) != 1:
        _refuse(f"the bound Works {sorted(held)} are authorized in different "
                f"effective scopes {sorted(set(held.values()))}; receipts are "
                f"authorized in their own Work's scope, and one session set "
                f"cannot act for both without granting more than either Work "
                f"holds", category="policy", code="denied")
    return next(iter(held.values()))


class Publication:
    """W103874's producer and W103077's publication, in the order that works.

    THE SEAM `review_driver.end_implementation` CALLS, and it is two accepted
    operations rather than one act this module invents. `retain_proposal`
    composes the manifest from the frozen result and the worker's own claim and
    answers its retained digest; `publish_candidate` takes that digest as a
    SELECTOR and re-reads every publication member out of the retained document
    before calling the Authority. Neither is re-implemented here and no member
    of either is supplied from this deployment's configuration -- if it were,
    the deployment would be asserting something the frozen result is supposed
    to prove.

    IT RUNS WHILE THE PRODUCER IS STILL LIVE. That ordering belongs to the
    ending, which calls this before it fences the writer; this object only has
    to not get in the way of it.
    """

    def __init__(self, control, publisher):
        self.control = control
        self.publisher = publisher
        self.published = []

    def publish(self, *, attempt_id, result_id, manifest_digest, artifacts,
                proposal, candidate):
        retained = retain_proposal(self.control, self.publisher,
                                   attempt_id=attempt_id, candidate=candidate)
        answer = publish_candidate(self.control, self.publisher,
                                   attempt_id=attempt_id,
                                   proposal_manifest_digest=retained)
        self.published.append({"attempt_id": attempt_id,
                               "result_id": result_id,
                               "manifest_digest": manifest_digest,
                               "artifacts": list(artifacts),
                               "proposal_manifest_digest": retained})
        return answer

    def published_of(self, *, attempt_id):
        """THE REPLAY HALF `review_driver.PUBLICATION_HISTORY` NAMES.

        W119114, consuming W120763's record and W121793's reader. A resumed
        implementation ending may not publish again -- `publish_candidate`
        needs the live producer assignment its own checkpoint already fenced --
        so it reads what publication COMMITTED instead.

        `publication_for_attempt` and nothing else. It takes no publisher, so
        this cannot reach the Authority; it needs no remembered selector, so a
        process that published nothing answers exactly what the publishing one
        would; and `self.published` above is deliberately not consulted, because
        an in-memory list says nothing about a process that has since died.
        """
        return publication_for_attempt(self.control, attempt_id=attempt_id)


# -- the three stage compositions --------------------------------------------


def _no_verdict(control, attempt_id):
    """The reviewer's own decision, and this build has no channel for it.

    REPORTED RATHER THAN INVENTED, which is the rule this leaf has already
    applied once: the missing retained proposal manifest became W103874 rather
    than a document this deployment composed. This is the same shape one layer
    over. `end_review` takes the manager's `disposition` -- what the review
    ATTEMPT ended as -- and the reviewer's `verdict` about the checkpoint as
    two separate facts, and it is right to: a crashed reviewer must not become
    a rejection. But nothing carries the second one out of the container.

    WHAT WAS LOOKED AT AND DOES NOT ANSWER IT. The exchange terminal's ten
    members are the manager's own vocabulary (`ending`, `disposition`,
    `fault_code`, `manifest_digest`) and none is the reviewer's. The frozen
    review result WOULD carry it -- a namespaced worker claim in
    `result_metadata` is exactly how the proposal claim travels -- but the
    freeze that retains it happens INSIDE `end_review`, three steps after the
    verdict operand is needed, and a deployment that froze first to read it
    would be performing the driver's own ordered step out of order.

    So a deployment either supplies the verdict from outside or refuses, and
    refusing is what this does. The composed lifecycle proof supplies one
    explicitly, which is a fixture standing in for the missing capability and
    is named as one rather than being read as evidence that a reviewer decided
    anything.
    """
    _refuse(f"attempt {attempt_id!r} is a completed review and nothing in "
            f"this build carries the reviewer's verdict out of its container: "
            f"the exchange terminal has no member for it and the frozen review "
            f"result that could is retained inside the ending that needs it. "
            f"A deployment supplies one explicitly or this stage stops here",
            category="refused", code="capability")


def _global(deployment, name, what):
    """A document's own global answer, or a refusal when it binds no Job.

    The `job_id is None` paths below are for stages that carry no Job and for
    legacy doubles without binding readers: both fall back to what the document
    says globally. An INSTANCE-ONLY deployment says none of it, because it binds
    no Job -- so this is a refusal naming that, rather than a KeyError from the
    middle of a serving tick.
    """
    held = deployment.given.get(name)
    if not held:
        _refuse(f"this deployment binds no Job, so it has no {what}; a Work, a "
                f"declared base and a canonical target are configured when a "
                f"Job is, and an instance that binds none serves none",
                category="refused", code="precondition")
    return held


def _bound_id(deployment, stage, job=None):
    """This stage's Job id, or None when the answer is the global one.

    Legacy integration doubles without binding readers and stages carrying no
    Job keep their global answer. Serving and read-only observation both carry
    the binding readers and select the actual Job.
    """
    if not hasattr(deployment, "binding_for"):
        return None
    return (job or {}).get("job_id") or stage.get("job_id")


def _bound(deployment, stage):
    """This stage's integrator, bound Work and bound target.

    Legacy deployment doubles without per-Job readers retain their global
    operands. Both production serving and observation use the binding readers.
    """
    job_id = _bound_id(deployment, stage)
    if job_id is None:
        return (next(one["deployment"] for one in deployment.given["workers"]
                     if one["role"] == "integration"),
                _global(deployment, "job_work_id", "implementation Work"),
                _global(deployment, "canonical_target_id", "canonical target"))
    return (deployment.worker_for(stage)["deployment"],
            deployment.works_for(job_id)[0],
            deployment.target_for(job_id))


def _resume_released(jobs, stage):
    """Job 05K (review r4 F1): the allowance reserved for a resume that was KEPT is released at its attempt's
    ending, exactly once, whatever the stage (owner ruling 2026-12-24); `None` for an attempt that reserved
    nothing. A resume that failed never reaches this: `resume_abandoned` consumes it."""
    from baton_v12.job_manager import job_control
    return job_control.reconcile_resume(jobs, stage["attempt_id"], job_control.RESUME_RELEASED)


class StageSessions:
    """Job 05K: THE ONE provider-session resume decision, for a stage composition and for a worker with none (a
    MANUAL operation, keyed by its frozen stage key: owner ruling 2026-12-24, no special case)."""

    def __init__(self, deployment, *, role):
        self.deployment = deployment
        self.role = role

    def resume_document_for(self, stage, delivery, *, home_root=None, excluded=()):
        """Job 05K: the best-effort resume decision an attempt is delivered
        beside its task (`provider-resume.json`), journalled under the attempt
        first; `None` for an attempt with no provider delivery. Owner ruling
        2026-12-24: EVERY stage is sticky, a review exactly like a producer --
        eligibility is the stage's own earlier attempt on the same worker
        (`session_continuity.decide`), never its kind or lane. The source is the
        immediately preceding episode of THIS stage (a correction, a review's
        next round, a retry or owner continue), so a replacement Run starts
        fresh; `home_root` is where its transcript is proved."""
        from baton_v12.job_manager import episodes
        from baton_v12.worker_manager import session_continuity
        if delivery is None:
            return None
        earlier = [one["attempt_id"] for one in episodes.episodes_of(self.deployment.jobs, stage["stage_id"])
                   if one["episode"] < stage["episode"]]
        # Review r3 F1: a Run whose stage and Job allowances were frozen
        # before the resume allowance existed keeps them exactly, and so is
        # never offered a resume its allowance could not also replace.
        # Design K: nor is an attempt whose line could not be put back at a
        # reviewed checkpoint if the resume failed (a first writer).
        from baton_v12.job_manager import job_control
        jobs, control, attempt_id = self.deployment.jobs, self.deployment.control, stage["attempt_id"]
        frozen = None if job_control.resume_permitted(jobs, stage["job_id"]) else "allowance frozen before 05K"
        if frozen is None and session_continuity.decision_of(control, attempt_id) is None:
            frozen = session_continuity.unrestorable(control, attempt_id, self.deployment.generation_of(attempt_id))
        if frozen is None and session_continuity.decision_of(control, attempt_id) is None:
            # 084T (review r1 C-d): a model change within the stage starts a fresh context.
            from baton_v12.job_manager import cost_tier
            frozen = cost_tier.model_change(jobs, attempt_id, earlier)
        if frozen is None and session_continuity.decision_of(control, attempt_id) is None:
            # Round 9 (review r8 item 4): THE WRITER IS NAMED BEFORE IT DECIDES.
            # This runs inside the attempt's host preparation window, in the
            # manager process that holds it. A resume decided here and then
            # interrupted by that manager's death is ended after the restart
            # only behind proof that this process is gone
            # (`resume_interrupted`), so an attempt whose preparing process
            # cannot be named is never offered a resume.
            from baton_v12.worker_manager import workspaces
            process = manager_process()
            standing = workspaces.standing_preparation(control, attempt_id)
            if process is None or not standing:
                frozen = "the preparing manager process could not be recorded"
            for ordinal, _found in standing if process is not None else ():
                session_continuity.record_preparer(control, attempt_id, ordinal, process)
        # Review r4 F1: the Run's allowance for the one fresh successor is
        # RESERVED before a resume is decided, so the walls already cover the
        # successor this attempt may need; it is reconciled once at the ending.
        return session_continuity.document_bytes(session_continuity.decide(
            control, delivery=delivery, phase=self.role, names=earlier,
            home_root=home_root, excluded=excluded, frozen=frozen,
            reserve=lambda: job_control.reserve_resume(jobs, stage["job_id"], stage["stage_id"], attempt_id)))


class StageComposition:
    """One role's MOUNT and ENDING, over the accepted stage drivers.

    W103083 review [P1]: three `single_worker` operations wrapped in
    `PooledManagerOperations` is not a composition of the stage drivers -- the
    real `launch` and `conclude` forward to the bootstrap worker's own
    callbacks, which refuse every kind but `implementation` and end an
    implementation through the v11 pass. Driver-facing attributes hanging off
    the serving object are reached by nothing.

    THIS IS WHAT THE SERVING PATH ACTUALLY REACHES. `single_worker` calls
    `mount` where it used to compose its own roots and boundary, and `end`
    where it used to run its own ordered ending; everything between the two --
    the offer, the claim, the attempt, the activation, the input root, the
    manifest, the launch document, the credential delivery, the pre-start
    re-proof, the start and the command -- is the accepted composition,
    unchanged and called once.

    AND IT DECIDES NOTHING. `prepare_implementation`, `prepare_review`,
    `end_implementation`, `end_review` and `open_correction` are the accepted
    driver's; the line is the accepted provider's; the publication is the two
    accepted integration operations. What this adds is which of them a role
    reaches and where its operands come from.
    """

    def __init__(self, deployment, *, role, worker_id, given=None):
        self.deployment = deployment
        self.role = role
        self.worker_id = worker_id
        # 084B3: THE WORKER'S OWN CONFIGURATION, whose provider selection is what an assignment runs until the tier
        # map is read per assignment (084T); `None` for a composition with no worker document.
        self.given = given
        # WHAT THE MOUNT ANSWERED, FOR THE ENDING IN THE SAME CALL. It is a
        # cache of a REPLAY and never a memory the composition depends on:
        # `_SingleWorker.ending` calls `mount` before it reaches `end`, so a
        # restarted manager repopulates this from the durable grant on the
        # tick that ends the attempt.
        self._prepared = {}

    # -- before a runtime starts ---------------------------------------------

    def mount(self, worker, stage, roots, preparing=None):
        """The two roots this role's container is started over.

        THE ACCEPTED BOUNDARY COMPOSES BOTH, and neither is this module's
        idea of a path. An implementation attempt mounts the persistent line
        writable, which is `writer_boundary` behind the grant `grant_writer`
        made; a review attempt mounts the frozen checkpoint read-only beside
        its own writable output, which is `review_boundary` behind the
        attachment. `roots` is the ordinary allocated pair both of them adopt.
        """
        del roots
        attempt_id = stage["attempt_id"]
        held = (self._prepared.get(attempt_id)
                or self._prepare(stage, preparing=preparing))
        if held["boundary"] is None:
            # W122060: AND THAT IS A REFUSAL RATHER THAN A NULL HANDED ON.
            # A recovered ending whose writer is already revoked has no mount
            # -- a boundary is what a container is STARTED over, and there is
            # no container. The caller subscripts what this returns, so
            # answering `None` turned a knowable condition into a `TypeError`
            # inside somebody else's root composition.
            _refuse(f"attempt {attempt_id!r}'s {self.role} record is "
                    f"historical and mounts nothing; an ending after the "
                    f"custody it earned is resumed from committed evidence "
                    f"rather than started over a boundary",
                    category="refused", code="precondition")
        return held["boundary"]

    def reviewer_verification_for(self, stage):
        """W385695 (review 2026-11-24T00-28-00Z C2): the reviewer's OWN required
        verification for a publication recovery, or `None`.

        `argv` is the command the owner's decision bound -- the admitted
        task's own verification, read from the committed decision and not
        from a worker -- and `command_seconds` is the owner-selected
        per-command bound. Only a publication recovery carries one: a retained
        verification recovery exists because the task's verifier was wrong,
        and its corrected command already ran in the manager's own stage.
        """
        from baton_v12.job_manager import publication_execution, publication_recovery
        if self.role != "review":
            return None
        handoff = publication_execution.handoff_of(self.deployment.jobs, stage["job_id"])
        if handoff is None:
            return None
        decision = publication_recovery.decision_of(self.deployment.jobs, handoff["decision_id"])
        return {"argv": list(decision["expected"]["producer_argv"]),
                "command_seconds": publication_recovery.SELECTED_REVIEW_COMMAND_SECONDS}

    def review_response_files_for(self, stage):
        if self.role != "review":
            return {}
        from baton_v12.worker_manager import review_response
        prepared = self._retained(stage)
        attachment = review_cycles.review_of(self.deployment.control, prepared["attachment_id"])
        from baton_v12.job_manager import owner_phase_start
        # Read admitted selections, never pending intents or thread notes. The
        # adoption remains bound to this checkpoint through later review retries.
        adoption = next((one['adoption'] for one in owner_phase_start.selections(self.deployment.jobs, stage['job_id'])
                         if one.get('adoption', {}).get('checkpoint_id') == attachment['checkpoint_id']), None)
        return review_response.files_for(self.deployment.control, attachment["checkpoint_id"], adoption=adoption)

    def correction_document_for(self, stage):
        """Job 053: the review findings a FRESH correction attempt is told.

        `None` for every role but a producer's (implementation, design: 084L3,
        a design worker serving implementation) and for every attempt in no
        correction round. The composing worker asks only when it serves no
        provider context: a restored attempt is told the same findings
        through its bound feedback file, and is never composed this as well.
        The document is journalled under the attempt before it is delivered,
        so the attempt is told one thing and a restart replays it.
        """
        if self.role not in ("implementation", "design"):
            return None
        from baton_v12.worker_manager import provider_context
        return provider_context.correction_delivery_for(
            self.deployment.control, self.deployment.jobs,
            job_id=stage["job_id"], attempt_id=stage["attempt_id"],
            episode=stage["episode"])

    def resume_document_for(self, stage, delivery, *, home_root=None, excluded=()):
        """Job 05K: this stage's resume decision (`StageSessions`)."""
        return StageSessions(self.deployment, role=self.role).resume_document_for(
            stage, delivery, home_root=home_root, excluded=excluded)

    def resume_interrupted(self, worker, stage):
        """Round 9 (review r8 item 4; owner ruling 2026-12-16, split): END
        the attempt whose resume was decided by a manager that died before it
        started, so the next attempt runs fresh. `None` for every other
        attempt, which this leaves exactly as it was. Round 10 (B2): when
        the attempt IS such a resume but its writer is not proved ended, the
        answer is the hold and its exits (`resume_unproved`), and nothing is
        ended.

        WHAT IS LEFT BY THAT DEATH: a journalled resume decision, a host
        preparation window with neither a completion nor a release, a
        partly composed input root, and no runtime -- none was ever asked
        for. Nothing can continue that window (its writer is gone and an
        input root is never completed by another process), so until Job 05T
        the attempt is ended and its one fresh successor opened.

        THE PROOF, all of it positive and none of it a deadline:

          * the attempt NEVER STARTED: no runtime is attached and no
            `runtime.start` was ever journalled, the same absence the
            never-started settlement below proves again in its own
            transaction. No container can exist, so the engine has nothing
            to be asked;
          * every standing window's WRITER IS ENDED: its recorded manager
            process (`session_continuity.record_preparer`, named before it
            decided) is not this process and the kernel does not show it
            running (`manager_cessation`), and THIS process holds the
            instance guard that manager held for its whole life
            (`workspaces.held_manager_instance`), which the kernel gives to
            one live manager only.

        THE ENDING is existing owners' acts, each replayed from its record:
        the manager's abandonment record ("resume discarded: interrupted by
        restart"), the pre-attach fence and the never-started settlement
        (the assignment ended at the Authority, the line writer revoked as
        never-started so the line is back at the checkpoint it held, the
        gate discharged), the dead writer's window closed, the episode ended
        `resume-discarded` and the Run's reservation consumed. A cut
        anywhere re-enters here from the abandonment record.

        Answers the ending; the caller reports it and starts nothing. Any
        stage's (owner ruling 2026-12-24); a review's never-started settlement
        has no line to return."""
        from baton_v12.job_manager import episodes, job_control
        from baton_v12.worker_manager import session_continuity, workspaces
        deployment = self.deployment
        control, attempt_id = deployment.control, stage["attempt_id"]
        decision = session_continuity.decision_of(control, attempt_id)
        if decision is None or decision["mode"] != "resume":
            return None
        runtime = attempt_runtime_of(control, attempt_id)
        held = session_continuity.abandoned_of(control, attempt_id)
        if held is None:
            standing = workspaces.standing_preparation(control, attempt_id)
            if (runtime is None or runtime["runtime_id"] is not None or runtime["execution_runtime"] != "not-started"
                    or not standing or workspaces.preparation_completed(control, attempt_id) is not None
                    or worker._preparations.get(attempt_id) is not None):
                return None
            if (workspaces.held_manager_instance(worker.given["workspace_storage"]) is None
                    or [ordinal for ordinal, _found in standing if manager_cessation(session_continuity.preparer_of(control, attempt_id, ordinal)) not in ("ended",)]):
                return self.resume_unproved(stage)
            held = session_continuity.abandon_interrupted(control, attempt_id)
        elif held["reason"] != session_continuity.INTERRUPTED or runtime is None or runtime["runtime_id"] is not None:
            return None
        if runtime["execution_runtime"] == "not-started":
            worker.fence_unstarted_attempt(stage, reason=held["declaration"])
        settled = worker.settle_unstarted_attempt(stage)
        workspaces.release_ceased_preparation(
            control, worker.given["workspace_storage"], attempt_id,
            f"{held['declaration']}: the manager process that was preparing attempt {attempt_id} is proved "
            f"ended and the attempt never started")
        ended = episodes.discard_resumed(deployment.jobs, control, stage_id=stage["stage_id"], attempt_id=attempt_id)
        job_control.reconcile_resume(deployment.jobs, attempt_id, job_control.RESUME_CONSUMED)
        return {"attempt_id": attempt_id, "outcome": review_driver.RESUME_DISCARDED,
                "resume_discarded": held["reason"], "never_started": True,
                "lines": settled["lines"], "episode": ended["episode"]}

    def resume_unproved(self, stage):
        """Round 10 (review r9 B2, owner decision A): THE HOLD OF A DECIDED
        RESUME WHOSE PREPARING MANAGER IS NOT PROVED ENDED, with its exits.

        The kernel proof is kept exactly: a writer recorded in another PID
        namespace, a window with no recorded writer, a writer the kernel
        still shows, or a manager without the instance guard proves nothing,
        so nothing is ended here and the standing window is not taken over
        (its owner refuses the start, `workspaces.admit_preparation`). What
        this adds is that the hold is never a dead end: the two complete
        installed commands that cancel THIS Run (`job cancel J --run R`) and
        re-run its Job (`job replace-run J --expect-run R`), journalled once
        as structured exits (`session_continuity.hold_unproved`) so status
        and the TUI print each on its own line, and said by the refusal.

        Answers `{"attempt_id", "held": True, "said"}`; the caller goes on to
        the start, whose refusal `said` is appended to."""
        from baton_v12.job_manager import account_pause, worker_lock
        from baton_v12.worker_manager import session_continuity
        from tools import account_identities
        deployment, attempt_id = self.deployment, stage["attempt_id"]
        leave = account_identities.cancel_exit(
            deployment.jobs, worker_lock.selector_of(deployment.jobs), job_id=stage["job_id"], attempt_id=attempt_id,
            worker_id=None, reason="the manager that was preparing this resume is not proved ended")
        session_continuity.hold_unproved(deployment.control, attempt_id, _resume_exits(leave))
        return {"attempt_id": attempt_id, "held": True, "said": (
            "; this attempt's resume was decided by a manager process that is not proved ended, so the attempt is "
            "held: it is neither started nor ended and its window is not taken over. To leave the hold, "
            + account_pause.leave_said(leave))}

    def naming_unjudged(self, stage, ending):
        """`ending()`; its refusal at a proved resume's attribution judgement
        (marked `unjudged` by its owner) is raised as `resume_unjudged`'s."""
        try:
            return ending()
        except ContractRefusal as refused:
            if getattr(refused, "unjudged", None) is not True:
                raise
            raise self.resume_unjudged(stage, refused) from refused

    def resume_unjudged(self, stage, refused):
        """Round 11 (review r10 item 9): the refusal of an ending that
        stopped at a proved resume's ATTRIBUTION JUDGEMENT, with its exits.

        The judgement could not be made, committed or verified, so the
        ending stops there and is asked again on every tick. WHERE it
        stopped is the refusal's own account (round 12, review r11): the
        step before the observation refuses with nothing observed, the
        frozen assessment refuses after the observation and the freeze, and
        the words added here are true of both. A failure that passes (the journal could not be written) ends
        there. One that does not (a judgement record that is not this
        manager's own act) would otherwise hold the Run with nothing to run,
        so the refusal carries the two complete Run-pinned commands every
        resume hold has, as data (`exits`, journalled once for status by
        `session_continuity.hold_unjudged`) and in its own words."""
        from baton_v12.job_manager import account_pause, worker_lock
        from baton_v12.worker_manager import session_continuity
        deployment, attempt_id = self.deployment, stage["attempt_id"]
        leave = account_identities.cancel_exit(
            deployment.jobs, worker_lock.selector_of(deployment.jobs), job_id=stage["job_id"], attempt_id=attempt_id,
            worker_id=None, reason="the model attribution of a resumed turn could not be judged")
        exits = _resume_exits(leave)
        session_continuity.hold_unjudged(deployment.control, attempt_id, exits)
        said = ("; this resumed attempt's ending stops at its model attribution judgement and nothing of its result is "
                "accepted without the committed, verified judgement; the manager asks again on every tick. To stop "
                "instead, " + account_pause.leave_said(leave))
        room = max(MESSAGE_LIMIT - len(said), 0)
        message = refused.message if len(refused.message) <= room else refused.message[:max(room - 1, 0)] + "\u2026"
        refusal = ContractRefusal(refused.category, refused.code, message + said, durable=refused.durable)
        refusal.exits = exits
        return refusal

    def resume_abandoned(self, worker, stage, assignment):
        """Job 05K (design K): finish the attempt whose failed resume this
        manager abandoned, or `None` for every other attempt.

        THE WHOLE OF A FAILED RESUME'S ENDING, and every step is an existing
        owner's operation that replays:

          1. THE DECLARATION. The manager's abandonment record
             (`session_continuity.abandon`, journalled by the implementation
             ending before anything of the answer was recorded) is declared
             through the abandoned ending's own owner, `abandon_attempt`: the
             generation is fenced, the exact runtime removed and proved
             absent, its roots retained unread, and the quiescence gate the
             fence installed discharged. Nothing is frozen, collected or
             published.
          2. THE RESTORE. `review_cycles.restore_abandoned_correction` proves
             that committed abandonment and discharge, revokes the writer,
             resets the checkout to the checkpoint the correction was based
             on (validated before any write, proved clean afterwards) and
             returns the line `correction-ready`.
          3. THE EPISODE. `episodes.discard_resumed` ends this attempt's
             episode `resume-discarded` -- only behind the completed restore
             -- and the ordinary sweep opens exactly ONE fresh successor of
             the same round over the restored line. The Run's reserved
             allowance is consumed by it.

        A cut anywhere re-enters here from the records: `conclude` asks this
        first, before it looks for a terminal or a result, and a completed
        restore is never repeated. A step that cannot finish yet refuses,
        the registered ending stays owed and the next tick asks again; the
        episode is not ended and no successor is opened over a line that is
        not proved restored.

        A REVIEW (owner ruling 2026-12-24: it resumes like any stage) writes no
        line, so step 2 is not owed: its read-only mount of the frozen
        checkpoint is unchanged, and its one fresh successor reviews the same
        checkpoint (`session_continuity.reads_only`).
        """
        from baton_v12.job_manager import episodes, job_control
        from baton_v12.worker_manager import session_continuity
        deployment = self.deployment
        control, attempt_id = deployment.control, stage["attempt_id"]
        held = session_continuity.abandoned_of(control, attempt_id)
        if held is None:
            return None
        generation = assignment["generation"]
        reads_only = session_continuity.reads_only(control, attempt_id, generation)
        restored = None if reads_only else review_cycles.abandoned_correction_of(control, attempt_id=attempt_id, generation=generation)
        if reads_only or restored is None:
            try:
                worker.abandon_attempt(attempt_id=attempt_id, reason=held["declaration"], stage=stage)
                if reads_only:
                    review_cycles.end_discarded_review(control, attempt_id=attempt_id)
                else:
                    restored = self._line_restored(attempt_id, generation)
            except (ContractRefusal, checkpoint_profiles.ProfileRefusal, OSError) as refused:
                # A profile's own refusal (the reset or its validation failed)
                # is a condition of this recovery like the manager's are: the
                # same sentence, the same retry, the same exit. Batch D (06O x
                # 05K): so is a file-system fault of 06O's capture of the
                # discarded turn inside `abandon_attempt` (an unreadable
                # leftover), which is retried until it can be read. A review's
                # ending (no line to restore) is held the same way.
                contract = isinstance(refused, ContractRefusal)
                from baton_v12.job_manager import account_pause, worker_lock
                leave = account_identities.cancel_exit(
                    deployment.jobs, worker_lock.selector_of(deployment.jobs), job_id=stage["job_id"], attempt_id=attempt_id,
                    worker_id=None, reason="the discarded resume of a review could not be ended" if reads_only
                    else "the line of a discarded resume could not be restored")
                # The exits travel STRUCTURED (status and the TUI print each
                # command verbatim); the sentence below only repeats them.
                # rc.11 batch D review (CORNER-LATER): it hands the SAME exits
                # to the refusal, so a command too long to repeat is named
                # rather than printed and the sentence stays within
                # MESSAGE_LIMIT for any workspace path or instance selector
                # (05R round 8, `contracts.errors._sentence`); the exits
                # themselves are never shortened.
                exits = _resume_exits(leave)
                session_continuity.hold_restore(control, attempt_id, exits)
                pending = (f"review attempt {attempt_id!r} is not yet ended" if reads_only else
                           f"attempt {attempt_id!r} is not yet ended and its line is not yet restored")
                raise ContractRefusal(
                    refused.category if contract else "refused", refused.code if contract else "precondition",
                    f"{held['declaration']}: {pending}, so no fresh attempt is started ({_held_cause(refused)}). "
                    f"Nothing to run: the manager retries this on every tick. To stop instead, "
                    + (account_pause.leave_said(leave) if reads_only or leave.get("cancel") else self.correction_exit_for(stage)),
                    durable=contract and refused.durable, exits=exits) from None
        ended = episodes.discard_resumed(deployment.jobs, control, stage_id=stage["stage_id"], attempt_id=attempt_id)
        job_control.reconcile_resume(deployment.jobs, attempt_id, job_control.RESUME_CONSUMED)
        answer = {"attempt_id": attempt_id, "outcome": review_driver.RESUME_DISCARDED,
                  "resume_discarded": held["reason"], "episode": ended["episode"]}
        if restored is not None:
            answer.update(restored=restored["operation_id"], checkpoint_id=restored["checkpoint_id"])
        return answer

    def _line_restored(self, attempt_id, generation):
        """The abandoned correction's completed restore, performed by its
        existing owner and by nothing else.

        `restore_abandoned_correction` holds a restoration whose execution
        was claimed and never completed -- a manager that died inside it, or
        a reset that failed half way -- until that execution is POSITIVELY
        settled. `settle_restoration_execution` is that owner's own
        settlement (the kernel's answer that no executor lives, every
        recorded launch ended, the retained checkpoint still the one the
        recovery is about); behind it the restore is asked ONCE more and
        takes the next execution through its ordinary admission. A
        settlement that refuses leaves the restore's own refusal standing.
        """
        deployment = self.deployment
        operands = dict(attempt_id=attempt_id, generation=generation, profile=deployment.profile,
                        launcher=restoration_launcher, cessation=restoration_cessation())
        try:
            return review_cycles.restore_abandoned_correction(
                deployment.control, retention_policy_digest=deployment.retention_policy_digest, **operands)
        except ContractRefusal as held:
            try:
                review_cycles.settle_restoration_execution(deployment.control, **operands)
            except ContractRefusal:
                raise held from None
        return review_cycles.restore_abandoned_correction(
            deployment.control, retention_policy_digest=deployment.retention_policy_digest, **operands)

    def correction_exit_for(self, stage):
        """Job 05H: the exit every correction-delivery refusal names, filled
        in for this stage's Job and Run: `job cancel <J> --reason <reason>`,
        then `job replace-run <J> --expect-run <R>` with a UUIDv4-shaped
        request id derived from the refused attempt, so the printed command
        replays rather than repeats. `<reason>` is the one free-text placeholder."""
        import uuid
        run = stage["job_id"]
        work = stage.get("work_id")
        if not work:
            from baton_v12.job_manager import submission
            work = next((one["work_id"] for one in submission.stages_of(self.deployment.jobs, run)
                         if one.get("work_id")), None)
        display = None
        lookup = getattr(self.deployment.authority, "work_display_id", None)
        if work and lookup is not None:
            try:
                display = lookup(work)
            except (ContractRefusal, Refusal):
                display = None
        job = display or work
        if not job:
            from baton_v12.worker_manager import provider_context
            return provider_context.CORRECTION_EXIT
        request = uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL, "baton:05H:replace-run:" + stage["attempt_id"]).bytes, version=4)
        return ("fix: `baton-v12-stack job cancel " + job + " --reason <reason>`, then `baton-v12-stack job replace-run "
                + job + " --expect-run " + run + " --request-id " + str(request) + " --reason <reason>`")

    def _with_correction_exit(self, stage, compose):
        """`compose()`, with a provider-context refusal's generic exit
        replaced by this stage's filled-in one."""
        from baton_v12.worker_manager import provider_context
        try:
            return compose()
        except ContractRefusal as refused:
            if provider_context.CORRECTION_EXIT not in refused.message:
                raise
            raise ContractRefusal(refused.category, refused.code, refused.message.replace(
                provider_context.CORRECTION_EXIT, self.correction_exit_for(stage)), durable=refused.durable) from None

    def correction_attachment_files_for(self, stage):
        """Job 05H: the review attachments an implementation attempt in a
        correction round is given beside its task, with their digest-bound
        index document; `{}` for every other role and attempt.

        Asked of EVERY producer attempt (084L3: a design worker's too), fresh
        or restored: both are told the same findings, and both read the same
        files."""
        if self.role not in ("implementation", "design"):
            return {}
        from baton_v12.worker_manager import provider_context
        return self._with_correction_exit(stage, lambda: provider_context.correction_attachment_files_for(
            self.deployment.control, self.deployment.jobs,
            job_id=stage["job_id"], attempt_id=stage["attempt_id"],
            episode=stage["episode"]))

    def proved_correction_attachment_files_for(self, stage):
        """Job 05H: the attachment files an EXISTING input root of this
        attempt must hold, or `None` when Baton's journal positively says
        its correction was composed before 05H.

        From 05H on the attachments are journalled before the findings and
        before a restore's binding, so `None` is answered ONLY when no
        attachments delivery is journalled while the findings delivery
        (`correction-feedback.delivered`) or the restored invocation's
        binding is. Every other case answers the governing verdict's files:
        an index that should be there and is not refuses, never passes."""
        if self.role != "implementation":
            return {}
        from baton_v12.worker_manager import provider_context
        control, attempt = self.deployment.control, stage["attempt_id"]
        if provider_context.correction_attachments_of(control, attempt) is None \
                and (provider_context.correction_delivery_of(control, attempt) is not None
                     or provider_context.context_invocation_of(control, attempt) is not None):
            return None
        return self.correction_attachment_files_for(stage)

    def managed_verification_document_for(self, stage):
        if self.role != "review":
            return None
        from baton_v12.worker_manager import private_verifier
        prepared = self._retained(stage)
        attachment = review_cycles.review_of(self.deployment.control, prepared["attachment_id"])
        document = private_verifier.review_input(self.deployment.control, attachment["checkpoint_id"])
        return None if document is None else (json.dumps(document, sort_keys=True) + "\n").encode("utf-8")

    def recovery_document_for(self, stage):
        from baton_v12.job_manager import retained_verification
        if self.role != "review":
            return None
        handoff = retained_verification.handoff_of(self.deployment.jobs, stage["job_id"])
        required = None
        if handoff is None:
            # W385695: THE PUBLICATION RECOVERY'S HAND-OFF IS THE SAME KIND OF
            # INPUT. A Job is one recovery or the other, never both, so the
            # second read is asked only where the first found nothing.
            from baton_v12.job_manager import publication_execution
            handoff = publication_execution.handoff_of(self.deployment.jobs, stage["job_id"])
            required = self.reviewer_verification_for(stage)
        if handoff is None:
            return None
        document = {"schema": "baton.recovery-review-input/1",
                    "handoff": handoff, "handoff_digest": digest(handoff)}
        if required is not None:
            # THE REQUIREMENT TRAVELS WITH THE INPUT, so the confined adapter
            # runs and bounds the command itself rather than being trusted to.
            document["reviewer_verification"] = {
                "required": True, "command_seconds": required["command_seconds"]}
        return (json.dumps(document, sort_keys=True) + "\n").encode("utf-8")

    def handoff_document_for(self, stage, *, outputs):
        """W385331: the native handoff context THIS attempt is delivered.

        THE SINGLE WORKER PUBLISHES IT AND THIS COMPOSES IT, through the one
        composer `native_handoffs.delivered_context` -- every member read from
        the Job store, the Authority and the custody owner by their public
        readers. 084B3: it is the attempt's ASSIGNMENT CONTEXT and carries the
        `stage` member on every attempt of a template stage, handoff-capable
        or not (`native_handoffs.assignment_context`); `None` only for an
        attempt that runs no template stage and has nothing to deliver.
        OUTPUTS are the output descriptors of the manifest the attempt is
        served -- the Run's frozen output declaration its `produces` reads.

        DETERMINISTIC PER ATTEMPT, which is what lets the preparation replay:
        the records it reads -- the creation record, the yield, the committed
        continuation, the committed messages -- are all committed before the
        attempt is prepared and none of them moves afterwards.
        """
        deployment = self.deployment
        jobs = getattr(deployment, "jobs", None)
        job_id = stage.get("job_id") if type(stage) is dict else None
        if jobs is None or job_id is None:
            return None
        if self.role in ("implementation", "design", "review"):
            from baton_v12.job_manager import worker_inbox
            worker_inbox.inherit_reviews(jobs, deployment.control, job_id)
            worker_inbox.phase_start(jobs, deployment.authority, job_id, stage["attempt_id"])
        # 084B3: A REPLAY READS THE JOURNALLED BYTES. What this attempt was told is journalled under it below, and
        # every later recomposition of the same delivery -- the restart's proof, the preparation record -- answers
        # exactly that document rather than composing a second one.
        control = getattr(deployment, "control", None)
        # JOURNALLED UNDER THE ATTEMPT (review 2026-11-20T19-39-15Z R3) by the one delivery journal
        # (`native_handoffs.journalled_context`, the MANUAL research operation's too): what this attempt was told is
        # the host's durable fact about it, and the answer commit binds the reviewer's reply to THIS record.
        return native_handoffs.journalled_context(control, stage.get("attempt_id"), lambda: self._assignment_document(
            stage, jobs=jobs, control=control, job_id=job_id, outputs=outputs))

    def _assignment_document(self, stage, *, jobs, control, job_id, outputs):
        """The assignment context `handoff_document_for` journals and publishes (composed only when none is
        journalled), or None."""
        deployment = self.deployment
        # 084B3: THE ASSIGNMENT CONTEXT, ON EVERY ATTEMPT OF A TEMPLATE STAGE: the native handoff context (for a
        # handoff-capable Job) carrying the attempt's `stage` member -- the stage, the outputs it writes, the
        # selection it runs and whether its checkpoint delivers. The task and the Job input identity are unchanged.
        # 084T: THE SELECTION THIS ASSIGNMENT RUNS, from the tier map its reservation read
        # (`cost_tier.assigned_selection`); the worker's own composed selection only when none was applied.
        selection = assignment_selection(jobs, stage.get("attempt_id"), self.given)
        document = native_handoffs.assignment_context(
            jobs, control, deployment.authority, role=self.role,
            job_id=job_id, stage_id=stage["stage_id"], stage_key=stage.get("kind"),
            episode=stage["episode"], outputs=outputs, selection=selection)
        from baton_v12.job_manager import design_approval
        approval = design_approval.continuation(jobs, job_id)
        if approval is not None and approval['opened'] is not None:
            if document is None:
                document = {"schema": native_handoffs.CONTEXT_SCHEMA, "role": self.role, "job_id": job_id}
            document['design_approval'] = approval['receipt']
        if self.role in ("implementation", "design", "review"):
            # 092 M3 (plan 3.1): THE JOB'S WHOLE MAIL CONVERSATION, on every attempt, in this frozen journalled
            # context -- independent of the inbox page, so an owner Start or a crowded inbox cannot displace it. The
            # worker places it inline in its prompt (`provider_policy.conversation.placed`); a long prompt travels on
            # stdin. 09S: THE BOUND IS THE WORKER'S, on the complete prompt it assembles (`conversation.over_bound`), and
            # the host holds the Run when the worker refuses (`mail_refusal`). The host's one pre-check refuses only
            # what the worker would: a conversation whose rendering alone is over the bound (`hold_unlaunchable`).
            from baton_v12.job_manager import mail_delivery
            member = mail_delivery.conversation(jobs, deployment.authority, job_id)
            if member is not None:
                if document is None:
                    document = {"schema": native_handoffs.CONTEXT_SCHEMA, "role": self.role, "job_id": job_id}
                document["conversation"] = member
                mail_delivery.hold_unlaunchable(jobs, member, job_id=job_id, stage_id=stage["stage_id"],
                                                attempt_id=stage["attempt_id"])
        return document

    def mail_refusal(self, stage, observed):
        """09S (copilot ruling 2026-12-23): THE WORKER REFUSED THIS LAUNCH OVER THE MAIL BOUND, so the Run is held.

        The worker measures the complete prompt it assembles and, over `conversation.MAX_PROMPT_BYTES`, faults its
        work operation before any provider starts with the structured refusal: reason code
        `fault_detail.MAIL_PROMPT` and `conversation.too_long`'s sentence. OBSERVED is this attempt's exchange
        observation; when it carries that refusal on an attempt whose journalled context delivered a conversation,
        the launch hold is journalled (`mail_delivery.held_launch`, replayed on every later look) and the status
        projection shows the existing DECISION with its exits. Anything else answers None and records nothing."""
        from baton_v12 import fault_detail
        from baton_v12.job_manager import mail_delivery
        from baton_v12.provider_policy import conversation
        detail = (observed or {}).get("fault_detail")
        if (self.role not in ("implementation", "design", "review") or (observed or {}).get("state") != "faulted"
                or type(detail) is not dict or detail.get("reason_code") != fault_detail.MAIL_PROMPT
                or not fault_detail.valid_detail(detail, stage["attempt_id"])):
            return None
        delivered = native_handoffs.delivered_of(self.deployment.control, stage["attempt_id"])
        member = None if delivered is None else delivered.get("conversation")
        if member is None:
            return None
        return mail_delivery.held_launch(self.deployment.jobs, member, conversation.too_long_bytes(detail["detail"]),
                                         job_id=stage["job_id"], stage_id=stage["stage_id"],
                                         attempt_id=stage["attempt_id"])

    def prepare_context(self, worker, stage):
        from baton_v12.worker_manager import provider_context, context_delivery
        if self.role not in ("implementation", "design"):
            _refuse("provider context is implementation only")
        selected = worker.given["provider_context"]
        single_worker._context_preflight(worker.given, self.deployment.control)
        prepared = self._prepared.get(stage["attempt_id"]) or self._prepare(stage)
        provider_context.admit_context_use(self.deployment.control, self.deployment.jobs, worker.port, attempt_id=stage["attempt_id"], writer_id=prepared["writer_id"], profile_digest=selected["profile_digest"])
        storage = context_delivery.configured_context_storage(self.deployment.control)
        context_delivery.materialize_context_use(self.deployment.control, storage, attempt_id=stage["attempt_id"])
        # W363066: THE BYTES THIS STAGE'S JOB IS ACTUALLY DELIVERED, asked of
        # the worker's own per-stage composition rather than read off the
        # shared installed configuration. `_for_job` answers the installed
        # pair for a Job with no own task, so a legacy delivery is unchanged.
        held_task = worker._given_for(stage)["task_bytes"]
        return self._with_correction_exit(stage, lambda: provider_context.bind_context_invocation(self.deployment.control, self.deployment.jobs, worker.port, attempt_id=stage["attempt_id"], writer_id=prepared["writer_id"], profile_digest=selected["profile_digest"], task_bytes=held_task))

    def revalidate_context(self, worker, stage):
        from baton_v12.worker_manager import provider_context
        return provider_context.revalidate_context_start(self.deployment.control, self.deployment.jobs, worker.port, attempt_id=stage["attempt_id"])

    def _prepare(self, stage, preparing=None):
        """Grant this role's boundary, or recover the one already granted.

        W119114 FINDING, 2026-09-08: `mount` called this UNCONDITIONALLY, and
        `_SingleWorker.ending` calls `mount` before it reaches `end` -- so a
        second `conclude` for the same attempt re-ran `grant_writer`, which
        refuses once the checkpoint has frozen and the line has left `writing`:

            operation 'review-line.grant-writer:writer-...' is already recorded
            with a different kind or signature

        That is reachable whenever any step after the freeze defers, because
        the manager keeps the stage `answering` until its cleanup axis is
        terminal and asks `conclude` again every tick. `end_implementation`'s
        own contract says a process death between any two steps re-enters and
        finishes, and this was the one place that could not.

        THE RECOVERY READS THE RECORD BACK RATHER THAN RE-GRANTING ONE, which
        is what the FINDING said the right fix would do.

        W122060, correcting the first attempt at it. That branch asked whether
        the RUNTIME was destroyed and then read the LINE'S CURRENT CHECKPOINT
        to find the writer, and both were wrong. The runtime test excluded the
        window this exists for -- a freeze that has happened with the cleanup
        still deferred, where the grant can no longer replay and the runtime is
        still there -- and the line pointer is moved by every later round, so
        the recovery reached a new preparation exactly when the history it was
        looking for had been overtaken. W124331's accepted
        `writer_for_attempt`/`review_for_attempt` answer from the ATTEMPT and
        its generation, which do not move, and prove the row against the
        committed act that wrote it.
        """
        # W119405: THE STAGE RATHER THAN A BARE ATTEMPT, because the line a
        # preparation grants on belongs to the STAGE'S JOB. Reaching one global
        # line from an attempt alone is exactly why a second submitted Job
        # could only ever share the first one's checkout.
        attempt_id = stage["attempt_id"]
        deployment = self.deployment
        control = deployment.control
        generation = deployment.generation_of(attempt_id)
        recovered = self._recovered(attempt_id, generation,
                                    preparing=preparing)
        if recovered is not None:
            self._prepared[attempt_id] = recovered
            return recovered
        # W385695 R1: A PUBLICATION RECOVERY'S REVIEW HAS NO LINE OF ITS OWN.
        # Its candidate is on the ORIGINAL producer's line, so that line is
        # asked of the line owner through the committed hand-off BEFORE any
        # line is created or materialized for this Job -- a recovery whose
        # original writer this store cannot find refuses here, typed, rather
        # than materializing a second checkout nobody wrote into.
        line = self._published_checkpoint_line(stage) if self.role == "review" else None
        published = line is not None
        if line is None:
            line = deployment.line_for(stage["job_id"])
        if self.role == "review" and not published:
            from baton_v12.job_manager import retained_verification
            handoff = retained_verification.handoff_of(deployment.jobs, stage["job_id"])
            if handoff is not None:
                checkpoint = review_cycles.freeze_recovered_checkpoint(
                    control, attempt_id=handoff["producer"]["attempt_id"],
                    generation=handoff["producer"]["generation"],
                    profile=deployment.profile, candidate={key: handoff["candidate"][key] for key in ("base", "head")})
                if any(checkpoint["evidence"][key] != handoff["candidate"][key] for key in ("base", "head")):
                    _refuse("review checkpoint differs from the recovery handoff", category="integrity", code="digest")
                line = review_cycles.line_of(control, checkpoint["line_id"])
                if line["current_checkpoint_id"] != checkpoint["checkpoint_id"]:
                    _refuse("the recovery checkpoint is no longer current", category="integrity", code="digest")
        if self.role in ("implementation", "design"):
            # THE BASED CHECKPOINT IS THE LINE'S CURRENT ONE, WHATEVER IT IS,
            # and that is what makes a correction round the SAME line. On the
            # first round the line is `idle` and holds none, and the provider
            # refuses a first writer that names one; on every later round it
            # holds the rejected checkpoint, and the provider refuses a
            # correction writer that names any other. The deployment therefore
            # states the line's own fact rather than deciding which round this
            # is -- and states it identically on the launch tick and the
            # ending tick, which is what makes the grant replay.
            # W285465: THE FRESH IMPLEMENTATION CARRIES IT TOO, which is the hop the
            # consumer's fresh positive reaches. Forwarded, never interpreted here.
            from baton_v12.worker_manager import implementation_recovery
            try:
                prepared = review_driver.prepare_implementation(
                    control, line_id=line["line_id"], attempt_id=attempt_id,
                    generation=generation, worker_id=self.worker_id,
                    profile=deployment.profile,
                    based_checkpoint_id=line["current_checkpoint_id"],
                    preparing=preparing, **self._writer_flags(stage, line))
            except implementation_recovery.RecoveryRefusal as error:
                # The installed layout is owned by this composition; custody
                # must not guess a selector from its store's filesystem path.
                from tools import instance
                selector = instance.layout(os.path.dirname(deployment.given['state_root']))['instance']
                raise error.at_instance(selector) from error
        else:
            # W285465: THE REVIEW STAGE FORWARDS THE CAPABILITY TOO. The implementation
            # branch above has done so since the chain was threaded; this branch did not,
            # so a review preparation composing its mount while holding its own host
            # preparation window would be refused by that window.
            prepared = review_driver.prepare_review(
                control, checkpoint_id=line["current_checkpoint_id"],
                attempt_id=attempt_id, generation=generation,
                reviewer_worker_id=self.worker_id, profile=deployment.profile,
                preparing=preparing)
        held = dict(prepared, generation=generation)
        self._prepared[attempt_id] = held
        return held

    def _writer_flags(self, stage, line):
        """084D1 (DESIGN "Execution"): the producer facts this writer's grant states (`review_cycles.grant_writer`),
        read from the Job's frozen records and never a key. `advancing`: it is the NEXT PRODUCER after an earlier one's
        checkpoint -- an earlier producer comes before it and its line holds a checkpoint no correction is based on (a
        `correction-ready` line is a correction round, or a design its owner continued, and is admitted as before;
        whether the checkpoint may be followed is the grant's own rule). `intermediate`: it is not the delivering
        producer, so its accepted checkpoint is never integration-eligible. A row naming no Job states neither."""
        if not stage.get("job_id"):
            return {}
        from baton_v12.job_manager import scheduler, stage_roles
        jobs = self.deployment.jobs
        record = scheduler.stage_record(jobs, stage)
        if not stage_roles.is_producer(record):
            return {}
        following = line["current_checkpoint_id"] is not None and line["state"] != review_cycles._CORRECTION_READY
        return {"advancing": following and record["key"] in scheduler.stage_keys(jobs, stage["job_id"], stage_roles.is_producer)[1:],
                "intermediate": not scheduler.delivers(jobs, stage)}

    def _published_checkpoint_line(self, stage):
        """W385695 R1: the line holding a PUBLICATION recovery's candidate,
        frozen for review, or `None` for a Job that is no such recovery.

        The recovery Job has no implementation stage and so no line of its
        own: the candidate is on the ORIGINAL producer's line, whose writer
        faulted at publication and was never released. The line owner freezes
        that exact approved candidate under its recovery fence
        (`freeze_unreleased_recovered_checkpoint`), on its own proof of the
        runtime's absence; this composition supplies only the committed
        hand-off's identities and decides nothing.
        """
        from baton_v12.job_manager import publication_execution
        from baton_v12.worker_manager import attempts
        deployment = self.deployment
        handoff = publication_execution.handoff_of(deployment.jobs, stage["job_id"])
        if handoff is None:
            return None
        control = deployment.control
        failed = handoff["failed_attempt_id"]
        candidate = {key: handoff["candidate"][key] for key in ("base", "head")}
        checkpoint = review_cycles.freeze_unreleased_recovered_checkpoint(
            control, attempt_id=failed,
            generation=attempts.assignment_of(control, failed)["generation"],
            profile=deployment.profile, candidate=candidate,
            retention_policy_digest=deployment.retention_policy_digest)
        if any(checkpoint["evidence"][key] != candidate[key] for key in ("base", "head")):
            _refuse("review checkpoint differs from the publication handoff", category="integrity", code="digest")
        line = review_cycles.line_of(control, checkpoint["line_id"])
        if line["current_checkpoint_id"] != checkpoint["checkpoint_id"]:
            _refuse("the recovered publication checkpoint is no longer current", category="integrity", code="digest")
        return line

    def _recovered(self, attempt_id, generation, preparing=None,
                   boundary=True):
        """This attempt's already-granted record, or absence before there is
        one.

        ABSENCE IS THE ORDINARY ANSWER ONCE, on the launch tick that has no
        record yet. Every tick after it recovers, so the mutable operands the
        first preparation is composed from -- the line's current checkpoint --
        are read exactly once for one attempt, and a second `conclude` cannot
        derive different ones.

        THE BOUNDARY IS COMPOSED ONLY WHILE THE RECORD IS LIVE. `state` is the
        row's own, and the accepted composers refuse anything else in as many
        words: "only the active writer generation mounts the line writable".
        A revoked writer or an ended attachment is history, and history is
        mounted by nobody -- so this answers the selectors with no boundary and
        `mount` refuses rather than passing a null along.
        """
        control = self.deployment.control
        if self.role in ("implementation", "design"):
            writer = review_cycles.writer_for_attempt(
                control, attempt_id=attempt_id, generation=generation)
            if writer is None:
                return None
            composed = None
            if boundary and writer["state"] == "active":
                # W285465 review 2026-09-28T04-52-30Z: THIS IS NOT OBSERVATION-ONLY. I
                # called every stage `writer_boundary` an observation; `_recovered` is
                # reached through `mount` and `_prepare`, so the acting preparation's own
                # capability travels here too. It is validated at the adoption entry, which
                # owns that rule, and an absent one refuses exactly as before.
                composed = review_cycles.writer_boundary(
                    control, writer_id=writer["writer_id"],
                    generation=generation, preparing=preparing)
            return {"writer_id": writer["writer_id"],
                    "line_id": writer["line_id"], "generation": generation,
                    "based_checkpoint_id": writer["based_checkpoint_id"],
                    "boundary": composed}
        attachment = review_cycles.review_for_attempt(
            control, attempt_id=attempt_id, generation=generation)
        if attachment is None:
            return None
        composed = None
        if boundary and attachment["state"] == "active":
            # W285465 review 2026-09-28T08-35-38Z: THE RECOVERED REVIEW LINE FORWARDS IT
            # TOO. `_prepare` passes the capability into this recovery and the writer branch
            # above uses it; this branch DROPPED it, so every tick after the first that
            # recomposes an active review mount while the preparation window stands was
            # refused by that window. Validated at the adoption entry, which owns the rule.
            composed = review_cycles.review_boundary(
                control, attachment_id=attachment["attachment_id"],
                profile=self.deployment.profile, preparing=preparing)
        return {"attachment_id": attachment["attachment_id"],
                "checkpoint_id": attachment["checkpoint_id"],
                "generation": generation, "boundary": composed}

    # -- the obligation this ending is under ---------------------------------

    def registered(self, stage, assignment, context):
        """Commit the obligation to finish this ending, BEFORE it can start.

        W119733's provider, consumed. The intent is what makes the rest of
        this ending discoverable after a crash: cleanup is not the last act of
        a composed stage -- the gate discharge and the routing come after it --
        so between the cleanup committing and the settlement there is a window
        in which every live projection says the attempt is over and the ending
        is not.

        BEFORE THE FIRST STEP THAT CAN REACH CLEANUP, which is why this is
        called from the ending's own entry rather than from anywhere later. It
        certifies nothing: the disposition and the terminal digest are the
        WORKER's claims and the retention operands are this deployment's
        configured facts, kept only so the same ending can be re-entered from
        them. Every one of them is proved again by its own owner.
        """
        deployment = self.deployment
        terminal = context["terminal"] or {}
        return ending.register_ending(
            deployment.jobs, stage, assignment=assignment,
            disposition=context["disposition"],
            terminal_manifest_digest=terminal.get("manifest_digest"),
            retention_disposition=deployment.retention_disposition,
            retention_policy_digest=deployment.retention_policy_digest)

    def cancelled_unable(self, stage, disposition):
        from baton_v12.job_manager import cancellation
        return cancellation.held_unable_selected(self.deployment.jobs, self.deployment.control, stage, self.role, disposition)

    def historical(self, stage, assignment):
        """The recorded obligation of an attempt whose runtime is already gone.

        W122060. THE ENTRY POINT THE ORDINARY ENDING CANNOT BE. Everything
        `_SingleWorker.ending` does before it reaches this composition is about
        a live attempt: it adopts the exchange delivery, reads the terminal the
        container wrote, mounts the roots that container was started over and
        materializes its credential. After the cleanup none of those is
        evidence any more -- the delivery may be collected, the runtime is
        destroyed and the writer that made the mount is revoked -- and the
        acts still owed are the discharge and the routing, which need none of
        them.

        SO THE OPERANDS COME FROM THE REGISTERED OBLIGATION rather than from a
        live exchange, and they are the same operands the first pass used: it
        is one ending re-entered, not a second one composed out of whatever
        can still be read. `None` means there is nothing historical here, and
        the ordinary path answers.

        IT ADOPTS NOTHING. An attempt with no registered intent is not
        migrated, defaulted or assumed; it takes the ordinary path and refuses
        there if its runtime is gone, because an obligation this store never
        recorded is not one this deployment may invent on its behalf.
        """
        attempt_id = stage["attempt_id"]
        intent = ending.intent_of(self.deployment.jobs, stage["stage_id"],
                                  stage["episode"])
        if intent is None:
            return None
        state = attempt_runtime_of(self.deployment.control, attempt_id)
        if (state or {}).get("execution_runtime") != "destroyed" and not self.cancelled_unable(stage, intent["disposition"]):
            return None
        if self.role in ("implementation", "design") and (state or {}).get("execution_runtime") == "destroyed":
            # 06R (FILE-6): Docker says the runtime is gone, so the turn's files
            # become Baton's commit now; the owner's retained head names it.
            capture_stopped_turn(self.deployment.control, self.deployment.profile, attempt_id,
                                               message="Files of an answered turn whose runtime was lost")
        # THE WORKER'S OWN ENVELOPE, AS RECORDED. `_correlated` compares this
        # against the manifest the manager validated over the bytes it read,
        # so a recorded digest that does not describe the frozen result
        # refuses there -- persisting the claim never promoted it to evidence.
        terminal = {"ending": "answered",
                    "disposition": intent["disposition"],
                    "manifest_digest": intent["terminal_manifest_digest"]}
        return {"attempt_id": attempt_id,
                "disposition": intent["disposition"], "terminal": terminal,
                "assignment": assignment, "intent": intent}

    # -- the ending ----------------------------------------------------------

    # -- the ending ----------------------------------------------------------

    def _retained(self, stage, preparing=None):
        """This attempt's already-granted identity, WITH NO BOUNDARY composed.

        W236087, owner 2026-09-30T09:50:56Z. THE ENDING DOES NOT WRITE IN THE
        ROOTS AND MUST NOT ASK TO. A live run measured what it cost: a review
        provider timed out, its output was frozen `unable`, intake SEALED it,
        and the cleanup axis ended `pending` -- so the worker's material stood
        preserved and offered for inspection, exactly as DESIGN ART-7 intends.
        The manager then asked `conclude` again every tick; `end` below found
        its `_prepared` cache empty and called `_prepare`, which recovers the
        record and COMPOSES A BOUNDARY -- and a boundary is admitted through
        `workspaces.admit_preparation`, which refuses precisely this state:

            attempt ...'s output is 'sealed' and its cleanup ended 'pending',
            so the worker's own material stands preserved and offered for
            inspection. A preparation is a WRITER inside these roots and the
            material is evidence while it is offered, so the offer is ENDED --
            the output axis reaching 'discarded' -- rather than written beside

        That refusal is RIGHT, and the caller was wrong. `end` uses
        `writer_id`, `generation` and `attachment_id` and NOTHING ELSE from the
        record -- it never reads `boundary` -- so the identity it needs is one
        journal read of rows that do not move. `mount` still composes a
        boundary, because a container IS started over one; an ending is not.

        THE RECOVERED RECORD IS NOT CACHED. It carries no boundary, and `mount`
        refuses a record without one in as many words -- so caching it here
        would make a later mount fail for a reason that has nothing to do with
        the mount.
        """
        attempt_id = stage["attempt_id"]
        held = self._prepared.get(attempt_id)
        if held is not None:
            return held
        generation = self.deployment.generation_of(attempt_id)
        recovered = self._recovered(attempt_id, generation, boundary=False)
        if recovered is not None:
            return recovered
        # NO RECORD AT ALL is not this correction's case: the launch that
        # started this attempt granted one, and an ending that finds none is a
        # different fault. `_prepare` is the honest path for it and refuses
        # whatever it refuses.
        return self._prepare(stage, preparing=preparing)

    def end(self, worker, stage, job, context):
        """This role's accepted ending, in the ORDER its obligation requires.

        W122060. THE WHOLE OF THIS FUNCTION IS THE ORDER, and every step in it
        is somebody else's accepted act:

          1. REGISTER the obligation, before the driver can reach cleanup;
          2. run the accepted ending -- ordinary or resumed, the driver
             decides which from the runtime's own axis;
          3. DISCHARGE the quiescence gate the ending's own fence installed,
             through the port of the participant that held the assignment;
          4. route what the answer earned; and only then
          5. SETTLE the obligation, naming the records of all four.

        FIVE IS LAST BECAUSE THREE AND FOUR ARE NOT THE DRIVER'S. Cleanup is
        the ending's last act and not the composed stage's, so a settlement
        written when the driver returned would close an obligation with the
        gate still holding the Work and the correction never opened -- and the
        retry that is the only thing left to perform them would be gone with
        it. Every step replays, so a death between any two re-enters here.

        A HELD REVIEW SETTLES NOTHING. An unresolved reviewer claim is not an
        ending that finished; the obligation stays owed, the operator has the
        frozen evidence named in the answer, and no correction is opened on a
        verdict nobody gave.
        """
        deployment = self.deployment
        attempt_id = context["attempt_id"]
        assignment = context["assignment"]
        self.registered(stage, assignment, context)
        # THE RETAINED IDENTITY, NOT A NEW PREPARATION. See `_retained`: a
        # cache miss here used to admit a preparation, which a sealed output
        # with a pending cleanup refuses -- so a failed review could never
        # reach its own durable ending and the manager asked forever.
        prepared = self._retained(stage)
        # W385331: WHETHER THIS JOB'S ADMITTED TEMPLATE HAS A HANDOFF BRANCH
        # AT ALL, read from the Job store's own creation record. A Job
        # resolved against `/1` or `/2`, or submitted by hand, answers `False`
        # and takes every path it always took -- which is the whole of what
        # preserves the admitted versions.
        job_id = stage.get("job_id")
        capable = job_id is not None and native_handoffs.handoff_capable(
            deployment.jobs, job_id)
        account = self.cancelled_unable(stage, context["disposition"])
        if account is not None:
            allocation = scheduler.allocation_of(deployment.jobs, attempt_id)
            if (not allocation or allocation["allocation_state"] not in ("reserved", "released")
                    or allocation["stage_id"] != stage["stage_id"] or allocation["episode"] != stage["episode"]):
                _refuse("cancelled unable implementation requires its original reserved allocation")
            retired = review_driver.retire_held_unable(deployment.control, worker.port, context["adapter"],
                attempt_id=attempt_id, terminal=context["terminal"], writer_id=prepared["writer_id"],
                generation=prepared["generation"], profile=deployment.profile, assessment=account,
                retention_disposition=deployment.retention_disposition, retention_policy_digest=deployment.retention_policy_digest)
            discharge = self._discharged(worker, retired)
            if self._fenced_gate(retired) and discharge is None:
                _refuse("cancelled unable implementation still owes its quiescence gate discharge")
            ending.settle_ending(deployment.jobs, stage, assignment=assignment, evidence=self._evidence(retired, None, discharge))
            return retired
        # Job 086 (D44): an ending the owner's cancel retired before it froze
        # anything is answered held, and is then no longer owed.
        if self.role in ("implementation", "design") and cancellation.selected_stage_attempt(deployment.jobs, stage):
            retired = review_driver.cancelled_before_freeze(deployment.control, attempt_id=attempt_id, writer_id=prepared["writer_id"])
            if retired is not None:
                return retired
        if self.role in ("implementation", "design"):
          # 06O: the turn's Baton commit is attributed from Baton's records.
          with checkpoint_profiles.attributed(turn_attribution(worker.given, assignment, stage, self.deployment.control)):
            # Job 05K round 11: an ending stopped at a proved resume's
            # attribution judgement names the owner's exits (`resume_unjudged`).
            answered = self.naming_unjudged(stage, lambda: review_driver.end_implementation(
                deployment.control, worker.port, context["adapter"],
                deployment.publication_for(assignment["participant"]),
                # THE SEAM IS THE PRODUCER'S OWN SESSION, exactly as the
                # publication seam above is: a request is carried out under
                # the requesting assignment, so the only session that could
                # act for it is this participant's.
                handoff=(deployment.handoff_for(assignment["participant"],
                                                job_id) if capable else None),
                handoff_capable=capable,
                attempt_id=attempt_id,
                disposition=context["disposition"],
                terminal=context["terminal"],
                writer_id=prepared["writer_id"],
                generation=prepared["generation"],
                profile=deployment.profile,
                retention_disposition=deployment.retention_disposition,
                retention_policy_digest=deployment.retention_policy_digest,
                # W275774: THE ENDING RETURNS WHAT THIS DEPLOYMENT'S START
                # RESERVED. Every worker here starts through the governed start,
                # so an ungoverned ending would hold the workspace for the life of
                # the store -- and the correction round that comes back to the same
                # line would be refused by its own predecessor's generation.
                govern=tokens.workspace_governance(),
                # THE PROPOSAL OPERAND IS THE DRIVER'S, NOT A DOCUMENT THIS
                # DEPLOYMENT COMPOSES. `retain_proposal` reads the worker's own
                # opaque claim out of the frozen result and every other member
                # from its manager/Authority owner, so anything supplied here
                # would be the deployment asserting what the result proves.
                proposal=None,
                verifier=getattr(deployment, "private_verifier", None)))
            if answered.get("outcome") == review_driver.RESUME_DISCARDED:
                # Job 05K (design K): the ending stopped at a failed resume,
                # with its abandonment record journalled and nothing else
                # recorded. Everything that follows is `resume_abandoned`'s.
                return self.resume_abandoned(worker, stage, assignment)
        elif capable and (
                native_handoffs.was_asked(deployment.control, attempt_id)
                or native_handoffs.declares_response(
                    deployment.control, attempt_id, context["terminal"])):
            # W385331: THE RESPONSE BRANCH, AND THE DISPATCH IS A FACT THIS
            # DEPLOYMENT ALREADY HOLDS rather than a configuration switch.
            #
            # A reviewer attached to a frozen checkpoint can be ANSWERING A
            # QUESTION or JUDGING A CANDIDATE. Which one THIS attempt was
            # launched to do is the document this deployment delivered it:
            # an attempt delivered a pending request was asked a question,
            # and its ending is the response ending -- a reviewer that was
            # asked a question and judged instead declared no response, and
            # that ending holds on it rather than reading a verdict nobody
            # asked for. An attempt delivered nothing is an ordinary final
            # technical review and takes the branch below, unless its own
            # completion envelope declares a response, which the response
            # ending then proves or refuses out of the frozen result.
            #
            # DECIDED BEFORE THE FREEZE, deliberately: the ending is what
            # freezes the result, so the dispatch cannot wait for one.
            # Owner ruling 2026-12-24: a review resumes like any stage, so its ending, too, stops at a proved
            # resume's attribution judgement with the owner's exits (`resume_unjudged`).
            answered = self.naming_unjudged(stage, lambda: review_driver.end_response_from_result(
                deployment.control, worker.port, context["adapter"],
                attachment_id=prepared["attachment_id"],
                disposition=context["disposition"],
                terminal=context["terminal"],
                profile=deployment.profile,
                retention_disposition=deployment.retention_disposition,
                retention_policy_digest=deployment.retention_policy_digest,
                # THE ANSWERING SESSION IS THE REVIEWER'S OWN, and what
                # authorizes it is the configured `answer-handoff` capability
                # in the requested Work's own effective scope -- which the
                # Authority decides, not this composition.
                handoff=deployment.handoff_for(assignment["participant"],
                                               job_id),
                govern=tokens.workspace_governance()))
        else:
            # THE VERDICT IS THE REVIEWER'S AND IS READ OUT OF ITS OWN FROZEN
            # RESULT. W110772's accepted channel, and the reason this replaced
            # `deployment.verdict`: that seam took a verdict as an operand, so
            # the only deployment that could supply one was a deployment
            # deciding the review. `_no_verdict` refused honestly and made the
            # composed review stage unreachable; supplying one would have been
            # worse.
            # 06R: an accepted verdict's Reviewed-by note names this reviewer
            # from Baton's records (FILE-7).
            # 092 M3 (plan 3.3): THE VERDICT BOUNDARY, DECIDED ONCE, THE MOMENT THE VERDICT HAS COMMITTED and before
            # the ending's cleanup (`on_verdict`): the Job's mail recorded before the acceptance is what this Run must
            # have handled; mail recorded after it goes to the Job's next Run. A replayed ending keeps the first
            # boundary (`mail_delivery.at_verdict`).
            from baton_v12.job_manager import mail_delivery
            boundary = (None if job_id is None else
                        lambda: mail_delivery.at_verdict(deployment.jobs, deployment.authority, job_id, attempt_id))
            with checkpoint_profiles.attributed(turn_attribution(worker.given, assignment, stage, self.deployment.control)):
                answered = self.naming_unjudged(stage, lambda: review_driver.end_review_from_result(
                    deployment.control, worker.port, context["adapter"],
                    attachment_id=prepared["attachment_id"],
                    disposition=context["disposition"],
                    terminal=context["terminal"],
                    profile=deployment.profile,
                    retention_disposition=deployment.retention_disposition,
                    retention_policy_digest=deployment.retention_policy_digest,
                    recovery_digest=(None if self.recovery_document_for(stage) is None else
                                     json.loads(self.recovery_document_for(stage))["handoff_digest"]),
                    reviewer_verification=self.reviewer_verification_for(stage),
                    # W275774: and the reviewer's own governed workspace, for the same
                    # reason the producer's is returned above.
                    govern=tokens.workspace_governance(), on_verdict=boundary,
                    # 09V: an explicit uncertainty is delivered to its owner inside the ending, which then
                    # fences, cleans up and settles it exactly as it does a verdict (`_finished`).
                    on_uncertain=lambda held: self._uncertainty_delivered(stage, assignment, prepared)))
        if answered.get("outcome") == review_driver.RESUME_DISCARDED:
            # Owner ruling 2026-12-24: a review's failed resume stopped its ending before anything of its answer was
            # recorded, exactly as an implementation's does; `resume_abandoned` ends it and owes one fresh successor.
            return self.resume_abandoned(worker, stage, assignment)
        from baton_v12.worker_manager import provider_context, context_delivery
        binding = provider_context.context_invocation_of(deployment.control, attempt_id)
        if self.role in ("implementation", "design") and (worker.given.get("provider_context") is not None or binding is not None):
            if answered.get("outcome") == "held" or answered.get("cleaned_up") is False:
                return answered
            if binding is None:
                return dict(answered, outcome="held", reason="provider-context-binding-missing")
            if context["disposition"] != "completed" or answered.get("managed_failure") is not None:
                # THE CONTEXT USE IS HELD AND THE STAGE ENDING IS NOT.
                # W239528. A generation whose provider turn did not complete
                # cannot be accounted for, so it is never finalized -- that
                # part is right and is unchanged. What was wrong is that this
                # returned `outcome: held`, which is the REVIEW vocabulary for
                # "nobody may be scheduled on this", and `_finished` reads it
                # as "the ending did not finish" and returns before
                # `settle_ending`. So the registered obligation stayed owed,
                # `_ending_owed` stayed true, and the stage projected
                # `answering` forever even though its runtime had been
                # positively cleaned up.
                #
                # THE OBSERVED COST, with the sibling defect in
                # `review_driver`: the owner ran the accepted W239528 command
                # with an expired OAuth token, the provider failed in 31 ms,
                # the adapter answered `unable` -- and the deployment reported
                # nothing for the full 900-second bound.
                #
                # The hold travels as its own member. An operator reading this
                # answer learns both facts separately, which is what they are.
                provider_context.hold_context_use(deployment.control, attempt_id=attempt_id, reason="invocation-unknown", evidence_refs=[])
                return self._finished(
                    worker, stage, assignment,
                    dict(answered, context_use="held",
                         context_hold="provider-context-unknown"))
            def checkpoint_reader(original, writer_id):
                writer = review_cycles.writer_for_attempt(deployment.control, attempt_id=original, generation=deployment.generation_of(original))
                if writer is None or writer["writer_id"] != writer_id or answered.get("checkpoint_id") is None:
                    _refuse("historical context checkpoint is missing")
                return answered["checkpoint_id"]
            try:
                provider_context.finalize_context_use(deployment.control, deployment.jobs, worker.port, attempt_id=attempt_id, storage=context_delivery.configured_context_storage(deployment.control), receipt_reader=lambda original, artifact: context_delivery.read_context_receipt(deployment.control, attempt_id=original, artifact_id=artifact), checkpoint_reader=checkpoint_reader)
            except ContractRefusal:
                return dict(answered, outcome="held", reason="provider-context-unproved")
        return self._finished(worker, stage, assignment, answered)

    def _source_receipts(self, worker, stage, answered):
        """Issue this Job's own three source receipts, once, at its accepted
        review's ending.

        EVERY SELECTOR IS THE ANSWER'S OR THE ACCEPTED CHECKPOINT'S. The line,
        checkpoint and verdict the real review driver recorded are compared
        with the line's own accepted integration checkpoint, so this can never
        select another Job or a newer unrelated publication. The proposal is
        `published_proposal`'s historical committed publication, which neither
        republishes nor requires the original base to still be canonical.
        """
        deployment = self.deployment
        # 084B2d: a REVIEW stage by its frozen record (`scheduler.stage_record`), never its key's spelling.
        if answered.get("outcome") != "accepted" \
                or not stage_roles.is_review(scheduler.stage_record(getattr(deployment, "jobs", None), stage)):
            return answered
        if not deployment.reconciles() and not _prepares(deployment.given):
            # A deployment that never reconciles keeps its accepted behaviour
            # exactly: the direct path issues these at admission as it always
            # has, and nothing here runs.
            return answered
        if answered.get("checkpoint_id") is not None \
                and review_cycles.intermediate_checkpoint(deployment.control, answered["checkpoint_id"]):
            # 084D1 (review r2, C-a): AN INTERMEDIATE CHECKPOINT IS NEVER DELIVERED, so its accepted review owes no
            # source receipts and holds no integration checkpoint to compare; the delivery review's check is unchanged.
            return answered
        job_id = _bound_id(deployment, stage, None)
        line = (deployment.line() if job_id is None
                else deployment.line_for(job_id))
        accepted = review_cycles.integration_checkpoint(deployment.control,
                                                        line["line_id"])
        if accepted is None:
            # REFUSED RATHER THAN SKIPPED. Review 2026-09-10T20:30:00Z: an
            # accepted review whose line holds no accepted integration
            # checkpoint is a state this composition cannot account for, and
            # returning quietly would let the ending settle with the receipts
            # it owes still unwritten.
            _refuse(f"line {line['line_id']!r} ended an accepted review and "
                    f"holds no accepted integration checkpoint",
                    category="refused", code="precondition")
        for member, key in (("line_id", "line_id"),
                            ("checkpoint_id", "checkpoint_id"),
                            ("verdict_id", "verdict_id")):
            said = answered.get(key)
            if said is None:
                _refuse(f"the accepted review answered no {key}; this "
                        f"composition selects a Job's receipts by the "
                        f"identities its own review recorded",
                        category="refused", code="precondition")
            if said != accepted[member]:
                _refuse(f"the accepted review answered {key} {said!r} and this "
                        f"line's accepted integration checkpoint names "
                        f"{accepted[member]!r}",
                        category="refused", code="precondition")

        proposal_id = deployment.published_proposal(accepted)
        # A HISTORICAL RETRY VALIDATES; IT DOES NOT ISSUE AGAIN. Review
        # 2026-09-10T20:30:00Z: this always issued, so an ending re-entered
        # after the policy generation advanced -- which is exactly what the
        # recovery path does -- refused on a pin that was correct when the
        # receipts were actually written. Complete originals are proved
        # against their configured owners and answered as they stand.
        held = {kind: _authority_read(
            f"the source {kind} receipt",
            lambda kind=kind: deployment.authority.receipt(proposal_id, kind))
            for kind in ("verification", "review", "approval")}
        if all(one is not None for one in held.values()):
            configured = deployment.given["receipt_participants"]
            for kind, one in held.items():
                if one["actor"] != configured[kind]:
                    _refuse(f"this line's source {kind} receipt was written by "
                            f"{one['actor']!r} and this deployment configures "
                            f"{configured[kind]!r}",
                            category="refused", code="precondition")
            approval = held["approval"]["policy_generation"]
            if approval != deployment.given["policy_generation"]:
                _refuse(f"this line's source approval binds policy generation "
                        f"{approval!r} and this deployment is configured for "
                        f"{deployment.given['policy_generation']!r}",
                        category="refused", code="precondition")
            # AND THE SUBMISSION IS STILL ELIGIBLE, WITH ITS REQUIRED TESTS
            # ACTUALLY PASSED. Review 2026-09-10T20:36:08Z: returning after the
            # actors and the pin proved only that three receipts exist and who
            # wrote them. `source_submission` re-reads the accepted checkpoint,
            # the writer's assignment and frozen output, the committed proposal
            # and the owning Job; `_ordinary_tests_passed` judges the configured
            # required tests. Neither issues anything, so a historical retry
            # still writes nothing.
            admission.source_submission(
                deployment.control, deployment.jobs, deployment.authority,
                line_id=line["line_id"], proposal_id=proposal_id)
            driver._ordinary_tests_passed(
                driver.ordinary_test_evidence(
                    deployment.control, deployment.authority,
                    line_id=line["line_id"], proposal_id=proposal_id),
                Integration(deployment).required_tests(job_id))
            return answered
        # PARTIAL OR ABSENT, so issuance is attempted -- but ONLY while the
        # configured pin is still current. Otherwise this ending holds rather
        # than writing an approval under a generation nobody configured.
        current = _authority_read(
            "the approval policy generation",
            deployment.authority.policy_generation)
        if current != deployment.given["policy_generation"]:
            _refuse(f"this line's source receipts are incomplete and the "
                    f"Authority has moved to policy generation {current!r} "
                    f"from the configured {deployment.given['policy_generation']!r}; "
                    f"a submission's own receipts are not written under a "
                    f"policy this deployment was never configured for",
                    category="policy", code="denied")
        driver._accepted_receipts(
            deployment.control, deployment.authority,
            deployment.sessions["verification"], deployment.sessions["review"],
            deployment.sessions["approval"],
            line_id=line["line_id"],
            proposal_id=proposal_id,
            policy_generation=deployment.given["policy_generation"],
            required_tests=Integration(deployment).required_tests(job_id),
            issue=True)
        return answered

    def _uncertainty_delivered(self, stage, assignment, prepared):
        """09V: a review's explicit uncertainty delivered to its owner (`review_uncertainty.deliver`), asked from
        inside the review ending (`review_driver._ended_review`'s `on_uncertain`): `{"owner_item": item}`, or the hold
        that delivers nothing, which the ending returns as it is."""
        from baton_v12.job_manager import review_uncertainty
        deployment = self.deployment
        routing = deployment.authority.native_routing()
        # 02K: THE ITEM IS ADDRESSED TO THE DECISION RECIPIENT, NOT TO THE
        # ROUTING REVIEWER. 02J's rule is that a message runs as, and goes
        # to, the participant it is addressed to; an uncertainty item is
        # addressed to `decision_recipient` and `review_uncertainty.deliver`
        # uses no reviewer session at all. Requiring the final reviewer to
        # be `routing["reviewer"]` held every uncertainty from a pooled
        # reviewer that was not the one configured to answer questions.
        # What still holds, and says so: no routing configured, or a
        # recipient who is the reviewer itself (not an independent owner).
        if routing is None:
            return dict(owner_item=None,
                        held_refusal={"category": "policy", "code": "routing"},
                        held_reason="review uncertainty requires configured native decision routing; none is configured")
        if routing["decision_recipient"] == assignment["participant"]:
            return dict(owner_item=None,
                        held_refusal={"category": "policy", "code": "routing"},
                        held_reason=f"review uncertainty is delivered to the configured decision recipient {routing['decision_recipient']!r}, which is this reviewer itself; an owner decision needs a distinct recipient")
        item = review_uncertainty.deliver(deployment.jobs, deployment.control,
            stage=stage, attachment_id=prepared["attachment_id"],
            destination=routing["decision_recipient"],
            recovery_digest=(None if self.recovery_document_for(stage) is None else json.loads(self.recovery_document_for(stage))["handoff_digest"]))
        return {"owner_item": item}

    def _finished(self, worker, stage, assignment, answered):
        """Everything after the driver, in the order the fence requires.

        W122060, consuming W125189. THE ROUTE MOVES BEFORE THE GATE CLEARS,
        and the ordering is the whole of the correction: discharging first
        returns the Work to `queued` on the route the FINISHED role is served
        on, so the participant that just ended can reclaim it before the next
        role is offered anything -- the reclaim race the routing record
        measured. `route_fenced` changes only the route and leaves the phase,
        the gate and the generation exactly as the fence left them, so the
        handoff is committed while nothing can yet write.

        This explicitly replaces owner119712's discharge-before-route ordering
        for the composed fenced handoff.

        A CORRECTION IS OPENED ONLY AFTER ITS HANDOFF IS COMMITTED, for the
        same reason, and a held outcome selects no route at all: nobody is
        scheduled on a verdict nobody gave.
        """
        if answered.get("outcome") == "held" \
                or answered.get("cleaned_up") is False:
            return answered
        from baton_v12.worker_manager import model_attribution
        answered = model_attribution.bind_ending(self.deployment.control, stage["attempt_id"], answered)
        # W133129: THE SUBMISSION'S OWN THREE RECEIPTS ARE ISSUED WHERE ITS
        # REVIEW IS ACCEPTED, and reviewer138861's guidance is why the hook is
        # here rather than at the integration stage.
        #
        # `driver._accepted_receipts` compares the deployment's configured
        # policy pin against the Authority's CURRENT generation before it
        # issues anything -- correctly, because the pin is what this
        # deployment was configured to approve under. But the FIRST Job's
        # integration calls `set_policy("canonical_target")`, which bumps that
        # generation, so a second Job whose receipts were still unwritten
        # could never issue them: it arrived one generation stale through no
        # fault of its own. Substituting the current generation would defeat
        # the check, and relaxing it is Authority scope.
        #
        # A SUBMISSION'S RECEIPTS BELONG TO ITS OWN ACCEPTED REVIEW, not to
        # whatever the target's policy has done since. Issued here, each Job
        # gets its own three while the pin it was configured with is still
        # current -- no all-Jobs barrier, no other Job's work performed, and
        # nothing issued for a held or correction outcome. A failure stops
        # before the route moves, the gate clears or the ending settles, so
        # the registered ending obligation is retained and the historical
        # recovery path re-enters exactly as it always did.
        self._source_receipts(worker, stage, answered)
        # THE HANDOFF'S OWN RECEIPT IS THE AUTHORITY'S, at an identity this
        # deployment derives deterministically, so the settlement does not
        # carry a copy of it -- `ending.EVIDENCE_OPTIONAL` is a closed set this
        # Work does not own, and a member it does not name is not one to
        # invent here.
        self._handed_off(worker, stage, assignment, answered)
        # W385331: AND THE JOB-STORE EPISODE IS RECONCILED BEFORE THE GATE
        # CLEARS, which is the mandated order's last clause -- "reconcile the
        # corresponding Job-store episode before permitting admission".
        #
        # BETWEEN THE ROUTE AND THE DISCHARGE, deliberately. The route moves
        # while the gate still holds the Work (W125189's ordering, unchanged),
        # and the gate is what makes the Work admissible again -- so a yield
        # whose Job-store record landed AFTER the discharge would leave a
        # window in which the implementation stage still projected `completed`
        # from its frozen output and its dependent's dependency was satisfied.
        # Committed here, the projection answers `awaiting-answer` from the
        # first instant anything can be admitted at all.
        #
        # A CRASH BETWEEN THE TWO LEAVES THE WORK HELD AND REPLAYABLE: the
        # record is journalled under a deterministic identity, the gate is
        # still holding, and the ending obligation is still owed.
        self._recorded_yield(stage, answered)
        self._recorded_answer(stage, answered)
        # Job 054: AN UNCHANGED RESUBMISSION HOLDS before the gate clears,
        # for the yield's reason above: committed here, no projection ever
        # queues a review on the candidate that was just rejected.
        resubmission = getattr(self.deployment, "held_resubmission", None)
        held = resubmission(stage, answered) if resubmission else None
        if held is not None:
            answered = dict(answered, correction_held=held)
        discharge = self._discharged(worker, answered)
        routed = self.deployment.routed(stage, answered)
        if self._fenced_gate(answered) and discharge is None:
            # REVIEW [2]: AN ACKNOWLEDGEMENT IS NOT A SUBSTITUTE FOR THE
            # RECEIPT. The Job settlement is this manager's local record that
            # the ending finished; closing it while the act that cleared the
            # gate has no owned receipt would end the only retry that can
            # still obtain one.
            _refuse(f"attempt {answered['attempt_id']!r} fenced a runtime "
                    f"gate and this manager holds no committed discharge "
                    f"receipt for it; an ending is acknowledged after its "
                    f"gate is discharged, not instead of it",
                    category="refused", code="precondition")
        _resume_released(self.deployment.jobs, stage)
        ending.settle_ending(self.deployment.jobs, stage,
                             assignment=assignment,
                             evidence=self._evidence(answered, routed,
                                                     discharge))
        return routed

    def _recorded_yield(self, stage, answered):
        """Journal that this episode stopped at a question, or do nothing.

        EVERY OPERAND IS A COMMITTED RECORD'S. The kind and the handoff digest
        come from the classification the ending made out of the frozen result;
        the message, its destination and the continuation digest come from the
        Authority message the ending committed; the checkpoint is the one the
        ending froze. Nothing here is this composition's own account of any of
        them.
        """
        if answered.get("outcome") != native_handoffs.YIELD_OUTCOME:
            return None
        requested = answered.get("requested")
        if requested is None:
            _refuse(f"attempt {answered['attempt_id']!r} yielded and this "
                    f"manager holds no committed request message for it; a "
                    f"yield is recorded against a durable question",
                    category="refused", code="precondition")
        # THE RETAINED CONTINUATION, RESOLVED OUT OF ACCEPTED CUSTODY
        # (review 2026-11-20T19-39-15Z R1) and proved against the digest the
        # committed request names, before the yield is recorded: a yield
        # whose continuation cannot be delivered is not recorded as one.
        continuation = native_handoffs.continuation_custody(
            self.deployment.control, answered["attempt_id"],
            answered["handoff"])
        return native_handoffs.record_yield(
            self.deployment.jobs,
            stage_id=stage["stage_id"], episode=stage["episode"],
            attempt_id=answered["attempt_id"],
            kind=answered["handoff"]["kind"],
            message_id=requested["message_id"],
            handoff_digest=answered["handoff"]["handoff_digest"],
            checkpoint_id=answered["checkpoint_id"],
            continuation_digest=requested["continuation_digest"],
            task_digest=requested["task_digest"],
            destination=requested["destination"],
            continuation=continuation)

    def _recorded_answer(self, stage, answered):
        """Journal that this REVIEW episode ended in a reply, or do nothing.

        EVERY OPERAND IS A COMMITTED RECORD'S: the reply and the request it
        answers come from the Authority message the ending committed, the
        disposition from the classification out of the frozen result, the
        checkpoint from the response record. Committed BEFORE the route moves
        and before any continuation opens, so the review stage never projects
        `completed` on a question -- not even for the one tick in between.
        """
        if answered.get("outcome") not in (native_handoffs.ANSWERED_OUTCOME,
                                           native_handoffs.ESCALATED_OUTCOME):
            return None
        reply = answered.get("reply") or {}
        message = reply.get("message") or {}
        request = reply.get("request") or {}
        return native_handoffs.record_answer(
            self.deployment.jobs,
            stage_id=stage["stage_id"], episode=stage["episode"],
            attempt_id=answered["attempt_id"],
            message_id=message["message_id"],
            request_id=request["message_id"],
            disposition=answered["response"]["disposition"],
            checkpoint_id=answered["checkpoint_id"])

    def _handed_off(self, worker, stage, assignment, answered):
        """Move the Work to the route its next role is served on.

        THE OPERANDS ARE ALL COMMITTED RECORDS, and none of them is a guess
        about who acts next:

          * the original assignment, as this ending was given it;
          * the cancellation THIS ending's own checkpoint fenced under, read
            off that checkpoint's fence rather than re-derived;
          * `from_route`, the route this attempt's own committed claim was
            authorized on -- `claimed_offers_for` answers exactly one; and
          * `to_route`, this worker's existing configured `review_route` for the stage's lane
            (`single_worker.lane_given`, 084L3).

        NO ROUTE MAP AND NO ROLE GUESS. The routing record is explicit that the
        existing per-worker operand is the source, so a deployment that named a
        second one would be keeping two accounts of one configured fact.
        """
        attempt_id = answered["attempt_id"]
        fence = self._fence_operation(answered)
        if fence is None:
            return None
        target = self._next_route(worker, answered, stage)
        return worker.handoff(
            expect=assignment, attempt_id=attempt_id,
            fence_operation_id=fence,
            from_route=self._claim_route(attempt_id),
            to_route=target)

    def _claim_route(self, attempt_id):
        """The one route this attempt's own committed claim was authorized on.

        `claimed_offers_for` is attempt-keyed and answers the offers this
        manager recorded as claimed. Exactly one, because a fenced handoff
        moves the Work OFF the route its claim named, and two claims would
        leave which one ambiguous.
        """
        claimed = claimed_offers_for(self.deployment.control, attempt_id)
        if len(claimed) != 1:
            _refuse(f"attempt {attempt_id!r} carries {len(claimed)} committed "
                    f"claimed offers and a fenced handoff moves the Work off "
                    f"the one route its own claim was authorized on",
                    category="refused", code="precondition")
        return claimed[0]["work_route"]

    def _next_route(self, worker, answered, stage):
        """Where this answer sends the Work, and a correction is not forward.

        REVIEW 2026-09-09T05:33Z [1]. This used the ending worker's own
        outgoing route for every answer, so a changes-requested review sent the
        Work to INTEGRATION and the correction round's implementation claim
        then refused against it. The approved contract is explicit: a
        correction's target is the reviewed checkpoint PRODUCER's own committed
        claim route, and the reviewed checkpoint is what names that producer --
        the checkpoint names its writer and the writer names its attempt.

        SO THE TARGET IS DERIVED FROM THE CORRELATED RECORD rather than from a
        role-to-route mapping this deployment would otherwise have to keep. The
        forward direction stays the worker's own configured `review_route`,
        which is the operand this deployment already had.
        """
        # W385331: AND A RESPONSE SENDS THE WORK BACK THE SAME WAY, for the
        # same reason and derived from the same correlated record. A reviewer
        # that answered a question -- or escalated it -- is not a stage whose
        # successor is the next role: what the Work is waiting for is the
        # producer's own continuation, so the target is the reviewed
        # checkpoint PRODUCER's committed claim route.
        #
        # AN ESCALATION TAKES THE SAME ROUTE AND IS STILL HELD. Nothing is
        # scheduled on it: the implementation stage's own state is
        # `awaiting-answer`, which owes no admission and no claim, so moving
        # the route makes nothing eligible and leaves the Work where a later
        # authorized continuation would find it.
        #
        # 084D1 (review r1, C-a): AN ACCEPTED REVIEW THAT IS NOT THE DELIVERY ONE IS NOT FORWARD EITHER. The checkpoint it
        # accepted is intermediate (its writer's grant says so) and never integration-eligible, so the Work goes back to
        # that producer's claim route for the next producer to follow it, exactly as an accepted design awaiting its
        # owner's approval does. The delivery review's accepted answer is the one forward move.
        if answered.get("outcome") == "managed-verification-failed":
            return self._claim_route(answered["attempt_id"])
        control = self.deployment.control
        if answered.get("outcome") == "accepted":
            from baton_v12.job_manager import design_approval
            jobs = self.deployment.jobs
            if self.role != "review" or not (review_cycles.intermediate_checkpoint(control, answered["checkpoint_id"]) or (
                    design_approval.selected(jobs, stage["job_id"]) and design_approval.continuation(jobs, stage["job_id"]) is None)):
                return worker._given_for(stage)["review_route"]
        elif answered.get("outcome") not in (
                "correction", native_handoffs.ANSWERED_OUTCOME,
                native_handoffs.ESCALATED_OUTCOME, review_driver.UNCERTAIN_OUTCOME):
            return worker._given_for(stage)["review_route"]
        checkpoint = review_cycles.checkpoint_of(control, answered["checkpoint_id"])
        writer = review_cycles.writer_of(control, checkpoint["writer_id"])
        return self._claim_route(writer["runtime_attempt_id"])

    @staticmethod
    def _fence_operation(answered):
        """The committed cancellation THIS ending recorded, whichever it was.

        READ OFF THE RECORD rather than re-derived from the attempt: the fence
        is the act that installed the gate this handoff must not disturb, and
        each ending keeps its own. An implementation ending fences at the
        checkpoint freeze and the checkpoint carries it; a review ending
        fences when its verdict is recorded and the verdict carries it. Both
        are the same document, so one reader answers both, and an answer
        carrying neither is one no handoff can be about.
        """
        # W365075 ADDED THE SECOND PAIR. An implementation ending that
        # produced no candidate releases its writer instead of freezing a
        # checkpoint, and that release performs the SAME assignment fence --
        # so an ending that took it carries its fence under `released` and is
        # otherwise an answer carrying none.
        # W385331 ADDED THE FOURTH PAIR. A review ending that recorded a
        # RESPONSE rather than a verdict performs the same assignment fence --
        # the reviewer's runtime is quiesced and its assignment finalized --
        # and carries it under `response_record`. An answer that carried
        # neither is one no handoff can be about.
        for record, member in (("checkpoint", "fence"),
                               ("released", "fence"),
                               ("verdict_record", "review_fence"),
                               ("response_record", "response_fence"),
                               ("uncertainty_record", "fence")):
            fence = (answered.get(record) or {}).get(member) or {}
            intent = fence.get("intent") or {}
            held = intent.get("authority_operation_id")
            if held is not None:
                return held
        return None

    def _discharged(self, worker, answered):
        """W119548's act, when the fence THIS ending committed installed a gate.

        THE MANAGER HOLDS THE EVIDENCE AND HELD NO WAY TO CARRY IT. The
        checkpoint freeze and the verdict's cancellation each end an
        assignment, and the Authority installs `runtime-quiescence:<generation>`
        in the same transaction -- deliberately, because ending an assignment
        is not evidence that the container is gone. Only a positive
        observation of the exact runtime is, and `authorize_cleanup` makes
        exactly that observation. The accepted act carries it across.

        WHETHER ONE IS OWED IS THE AUTHORITY'S FACT, and it is asked rather
        than assumed: a deployment whose Work is not gated at all must not
        fabricate a quiescence obligation, and this composition cannot tell
        from its own records which of those it is in. A committed discharge
        replays before the question is asked, so a lost local answer does not
        depend on a gate that has since been cleared.

        THE ACT ITSELF SELECTS NOTHING ELSE. Its two operands are the attempt
        and the retention policy identity; the authority, the Work, the
        participant, the generation, the gate token, the runtime identity and
        the absence evidence are all derived inside it from durable records
        this manager owns.
        """
        control = self.deployment.control
        attempt_id = answered["attempt_id"]
        held = gate_discharge_of(control, attempt_id)
        if held is not None:
            return held
        if not self._fenced_gate(answered):
            return None
        return discharge_quiescence_gate(
            control, worker.port, attempt_id=attempt_id,
            retention_policy_digest=self.deployment.retention_policy_digest)

    @staticmethod
    def _fenced_gate(answered):
        """The gate THIS ending's own fence installed, if it installed one.

        REVIEW 2026-09-09T05:33Z [2]. Owedness used to be decided from TODAY'S
        Work projection, and that is exactly wrong for the case it has to
        answer: when the remote discharge committed and its local receipt was
        lost, the gate is already gone -- so the projection says nothing is
        owed and the ending settles carrying no reference to the act that
        cleared it. The obligation is a fact about what this ending FENCED,
        which is committed and cannot disappear, and the accepted provider's
        step two replays the Authority's own answer for exactly this shape.
        """
        # W365075 ADDED THE SECOND PAIR. An implementation ending that
        # produced no candidate releases its writer instead of freezing a
        # checkpoint, and that release performs the SAME assignment fence --
        # so an ending that took it carries its fence under `released` and is
        # otherwise an answer carrying none.
        # W385331 ADDED THE FOURTH PAIR, for `_fence_operation`'s reason.
        for record, member in (("checkpoint", "fence"),
                               ("released", "fence"),
                               ("verdict_record", "review_fence"),
                               ("response_record", "response_fence"),
                               ("uncertainty_record", "fence")):
            fence = (answered.get(record) or {}).get(member) or {}
            gate = (fence.get("fenced") or {}).get("gate")
            if gate:
                return gate
        return None

    @staticmethod
    def _evidence(answered, routed, discharge):
        """The correlated owner references a settlement records.

        NOT A SUMMARY AND NOT A CLAIM. Each member is an identity an operator
        can go and look up in the record of the owner that produced it, which
        is the whole reason the settlement carries any: the three required
        ones name the frozen result, the manifest this manager validated and
        the intake receipt, and each optional one is OMITTED when there was
        nothing of that kind to name rather than present and empty.
        """
        evidence = {"result_id": answered["result_id"],
                    "manifest_digest": answered["manifest_digest"],
                    "receipt_digest": answered["receipt_digest"]}
        if answered.get("checkpoint_id") is not None:
            evidence["checkpoint_id"] = answered["checkpoint_id"]
        if answered.get("verdict_id") is not None:
            evidence["verdict_id"] = answered["verdict_id"]
        if answered.get("outcome") is not None:
            evidence["outcome"] = answered["outcome"]
        if discharge is not None:
            evidence["gate_discharge"] = discharge["gate"]
        opened = (routed or {}).get("correction")
        if opened is not None:
            # THE ATTEMPT THE ROUTING ACT OPENED, because that is the durable
            # thing an operator follows from here: a correction's whole effect
            # is the next round it starts.
            evidence["routed"] = opened["implementation"]["attempt_id"]
        return evidence


class StageWorkerComposition:
    """084L (DESIGN SCH-1c): THE COMPOSITION OF A STAGE WORKER, one that takes template stages -- configured with no
    role, or (084L3, owner Round 12: a configured role restricts nothing) with any role but an operation's.

    It serves every template stage, each assignment in the lane its stage's kind selects -- under the role
    `single_worker` composes its launch under (`_given_for`, `single_worker.lane_given`: `bootstrap.lane_role`). So it
    holds one `StageComposition` per internal lane (`bootstrap.lanes_of`), and every call naming a stage reaches the one
    of that stage's lane; nothing is decided here. What names no stage is the worker's own: its deployment, its id, its
    configured ROLE and its configuration.
    """

    def __init__(self, deployment, *, worker_id, given=None, role=None):
        from tools import bootstrap
        self.deployment, self.worker_id, self.given, self.role = deployment, worker_id, given, role
        self._lanes = {lane: StageComposition(deployment, role=bootstrap.lane_role(role, lane), worker_id=worker_id,
                                              given=given) for lane in bootstrap.lanes_of(None)}
        # ONE MOUNT CACHE for the worker, keyed by attempt (each attempt is one lane's): what any reader of the
        # worker's composition reads or clears is what every lane holds.
        self._prepared = {}
        for one in self._lanes.values():
            one._prepared = self._prepared

    def for_stage(self, stage):
        """The lane composition STAGE's assignment runs under: its Job's frozen record's lane; a stage row naming no
        Job is read by its key (`scheduler.stage_record`), one naming no key (an operand keyed by attempt) in the worker's
        own role's lane."""
        if dict(stage).get("kind"):
            return self._lanes[scheduler.stage_lane(self.deployment.jobs, stage)]
        return self._lanes[stage_roles.lane(stage_roles.key_stage(self.role))]

    def __getattr__(self, name):
        import inspect
        if name.startswith("__") or name in ("_lanes", "deployment"):
            raise AttributeError(name)
        found = getattr(StageComposition, name)
        if not callable(found) or "stage" not in inspect.signature(found).parameters:
            raise AttributeError(f"a stage worker's composition answers {name!r} per stage only")

        def routed(*arguments, **operands):
            stage = inspect.signature(found).bind(None, *arguments, **operands).arguments["stage"]
            return getattr(self.for_stage(stage), name)(*arguments, **operands)
        return routed


# THE RUNTIME STATE THAT SAYS NO START WAS EVER REQUESTED. A delivery can
# exist with no runtime behind it -- the namespaces are materialized before the
# container -- and that attempt is admission's to re-enter, not a continuation's
# to refresh.
_UNSTARTED = "not-started"


# -- W133129: the reconciled import's own configured owners -----------------


def _kind_argv(kind, repository, *argv):
    """07C: one host_git Command on `repository` of the named KIND
    ("worktree": Baton's line; "owner": the owner's target), refused when the
    repository is not that kind."""
    from baton_v12 import host_git
    try:
        return getattr(host_git, kind)(repository, *argv)
    except host_git.Refused as refused:
        _refuse(str(refused), category="refused", code="precondition")


def _snapshot_argv(repository, *argv):
    """07C: the judgment snapshot is a worktree repository Baton cloned."""
    return _kind_argv("worktree", repository, *argv)


def _materialize(runner, repository, revision, into, kind="owner"):
    """One revision's content on disk, so a configured test can actually run.

    `git archive` and nothing else: no checkout, no index, no working tree in
    the repository being read. The same primitive W133117's own causal witness
    uses, composed here because the argv a deployment configures runs against
    FILES rather than against an object name.
    """
    import os as _os
    import tarfile

    archive = _os.path.join(into, "content.tar")
    answered = runner(_kind_argv(kind, repository, "archive", "--format=tar",
                                 "-o", archive, revision))
    if answered["returncode"] != 0:
        _refuse(f"the configured Git runner could not archive {revision!r}: "
                f"{answered['stderr'].strip()[:240]}",
                category="refused", code="precondition")
    with tarfile.open(archive) as held:
        held.extractall(into, filter="data")
    _os.remove(archive)
    return into


# W156162. WHAT THE HOST FAILURE PATH DOES, AND THE ONE THING IT STILL DOES
# NOT. This explanation is rewritten as a whole because its first form said the
# contract was missing, proposed a `status: null` variant and called the two
# owners out of scope -- and every one of those statements has been overtaken.
# Adding a paragraph under them left a live explanation that contradicted
# itself, which review 2026-09-13T12:12:03Z named.
#
# THE CONTRACT EXISTS AND BOTH OWNERS CARRY IT. Owner ruling M157653 approved
# the tagged closed answer: `reconciliation` admits a
# `baton.v12.host-verification-failure/1` observation naming the phase, the
# closed reason -- `timeout` or `start-failed` -- the bound actually applied,
# the command, the pinned harness and the content it ran against, validates it
# against the configured owner's own expectations, settles the result BLOCKED
# and never authorizes it; `execution` adopts the post-import form of the same
# answer and holds the TARGET through the queue. No exit status is invented
# anywhere, and neither owner needs one to record what happened.
#
# SO THE OUTCOME IS DURABLE, and that is what makes a reopen quiet: a reopened
# deployment reads the blocked result or the held target and runs nothing. The
# in-process retention below is an ADDITIONAL cache. What it is for is the
# measured twelve-runs-in-four-ticks repeat WITHIN one composition, where the
# owners are rebuilt every tick and no durable record has been written yet.
#
# WHAT IS STILL MISSING is narrower than durability, and it is two halves of
# one gap. No owner records the ATTEMPT ITSELF, so a process that dies between
# the command's failure and its owner's record leaves nothing to read and the
# next composition tries once more -- crash-before-record, not an exactly-once
# guarantee. And a host failure leaves no owner-validated TERMINAL account for
# the stage: the reconciled branch answers `held` with no runtime, the
# scheduler settles capacity from episode endings and completions rather than
# from anything here, so the stage stays exceptional and the capacity it holds
# is never settled. Both are written down for disposition rather than worked
# around; neither is changed by this Work.
HOST_OBSERVATION_CONTRACT = (
    "an owner-recorded account of a host verification ATTEMPT that ended "
    "before reaching its owner, and the terminal settlement of the stage and "
    "capacity such a failure leaves behind")


def _host_retention(deployment):
    """The deployment's own memory of host observations that could not be made.

    NOT WHAT MAKES THE OUTCOME DURABLE -- the owners do that, and the comment
    above says how. This is composed lazily on the deployment because the
    owners are built fresh every tick, and what it prevents is the repeat
    inside one composition, before and between the owner records.
    """
    held = getattr(deployment, "_host_observation_failures", None)
    if held is None:
        held = {}
        setattr(deployment, "_host_observation_failures", held)
    return held


def _host_scratch(deployment):
    """The paths a failed host observation could NOT dispose of.

    W156162, step 5 of the accepted host-failure proposal, and review
    2026-09-13T11:08:02Z is what says the earlier form did not discharge it.
    `_no_status` attempts the removal and, when the tree is still there, names
    it in the retained diagnostic -- so it was REPORTED and still owned by
    nobody. A deployment released its workers, its integration store and its
    Authority and walked past the bytes.

    THE REGISTRY IS THE DEPLOYMENT'S, for the same reason the retention is:
    these owners are composed fresh every tick, so a per-instance list would
    forget the moment the tick ended. What is held is the path AND the
    diagnosis that named it, because the release below has to be able to say
    what the surviving tree was.
    """
    held = getattr(deployment, "_host_surviving_scratch", None)
    if held is None:
        held = {}
        setattr(deployment, "_host_surviving_scratch", held)
    return held


def _dispose_surviving(surviving):
    """Try again to remove what a failed observation left, and report it.

    RETURNS THE PATHS THAT ARE STILL THERE. Removing a path that has since
    gone is not an error; a path that survives this attempt too is named to
    the caller rather than dropped, which is the whole point of the registry.
    A path is forgotten only once it is actually gone, so nothing accumulates
    and nothing is silently abandoned.
    """
    import shutil

    left = []
    for where in sorted(surviving):
        shutil.rmtree(where, ignore_errors=True)
        if os.path.exists(where):
            left.append(where)
        else:
            surviving.pop(where, None)
    return left


def _host_seconds(deployment, stage):
    """This stage's Job's host-verification ceiling, or the boundary default.

    W156162. Asked of the JOB OWNER, which is what resolves a Job's admitted
    settings under the generation it was admitted under; this assembly holds no
    table of its own. A stage with no Job -- the one-binding deployments whose
    stages carry a name nothing bound -- gets the boundary's own default, which
    is the number this line already ran under.
    """
    from baton_v12.job_manager import submission as job_submission

    job_id = stage.get("job_id") if type(stage) is dict else None
    if job_id is None or getattr(deployment, "jobs", None) is None:
        return execution_limits.boundary_default("host_verification")
    return job_submission.boundary_seconds(deployment.jobs, job_id,
                                           "host_verification")


class _ConfiguredExecution:
    # 07C: the host_git kind of the repository this execution reads (the
    # owner's target here; Baton's line for the causal observer).
    _KIND = "owner"
    """What both reconciled owners do: run THE DEPLOYMENT'S OWN required test.

    Neither owner invents a command. `Integration.required_tests` derives the
    argv from the configured implementation task and its bound input manifest --
    W103083's derivation, which the direct path already admits behind -- and
    these run exactly that against content materialized from a real repository.
    """

    def __init__(self, participant, argv, runner, root, *, seconds=None,
                 retention=None, scope=None, surviving=None):
        self.participant = participant
        self._argv = list(argv)
        self._runner = runner
        self._root = root
        # W156162: THE JOB'S `host_verification` CEILING, and the reason it is
        # not `GIT_SECONDS`. These owners do two different things with a clock:
        # `_materialize` asks GIT for content, which is this deployment's own
        # tooling over its own repository, and then CANDIDATE CODE RUNS. Only
        # the second is a Job's to bound, and binding them to one number would
        # mean a Job that shortened its own tests had also shortened this
        # deployment's archive. The default is the boundary's own, which is the
        # same 300 this line has always used.
        self._seconds = (execution_limits.boundary_default("host_verification")
                         if seconds is None else seconds)
        # WHERE A FAILED OBSERVATION IS REMEMBERED. These owners are composed
        # fresh on every tick, so the retention belongs to the DEPLOYMENT and is
        # handed in; a per-instance memo would forget between ticks, which is
        # precisely the repeat this exists to stop.
        self._retention = {} if retention is None else retention
        # AND WHERE A TREE THAT COULD NOT BE REMOVED IS HANDED ON. Same
        # ownership as the retention and for the same reason: see
        # `_host_scratch`. A composition given none keeps its own, which is a
        # standalone owner whose caller holds it.
        self._surviving = {} if surviving is None else surviving
        # AND WHOSE WORK THIS IS. A retention shared by a deployment must not
        # let one result's failure speak for another's, so the owning scope --
        # the Job, the result and the phase this owner was composed for -- is
        # part of every key. `None` is a composition with no owning scope, and
        # it keys under that rather than under somebody else's.
        self._scope = scope
        # THE HARNESS THIS OWNER LAST READ, pinned at the content boundary. See
        # `expectations`: `None` until a run has read one.
        self._pinned = None

    def _failure_key(self, revision, adding):
        """WHAT MAKES ONE RETAINED FAILURE THE SAME WORK AS ANOTHER.

        Review 2026-09-13T04:31:29Z [P1]: the first key was
        `(argv, revision, seconds)`, and the causal owner runs the SAME command
        at the SAME revision with a DIFFERENT harness -- that is what `adding`
        is for, and `harness_added` is the observation member that exists to
        keep it honest. So a memo from one harness refused another harness's
        run without ever attempting it.
        
        EVERY VARYING OPERAND IS IN THE KEY NOW: the owning scope this observer
        was composed for -- its Job, its result and which phase it is -- the
        command, the revision, the bound, and a digest of the harness content
        that would be added. Two runs that differ in any of those are different
        work and neither speaks for the other.
        """
        import hashlib

        harness = "" if adding is None else hashlib.sha256(
            adding.encode("utf-8")).hexdigest()
        return (self._scope, tuple(self._argv), revision, self._seconds,
                harness)

    def _retain(self, revision, adding, message):
        """Record why this command cannot be observed, and refuse with it."""
        self._retention[self._failure_key(revision, adding)] = message
        _refuse(message, category="refused", code="precondition")

    def _no_status(self, where, body, added, revision, adding, *, reason,
                   detail):
        """The closed failure answer, and the scratch that is DISPOSED OF.

        W156162, owner ruling M157653 steps 1 and 5. The answer is the owner's
        own closed shape, so every diagnostic this run can honestly supply is
        IN it: the phase, the reason, the bound actually applied, the command,
        the pinned harness and its digest, and the content it ran against.

        THE TEMPORARY TREE GOES WITH IT. Once the diagnostic is in the answer
        nothing needs those bytes, and leaving them meant a failed run owned a
        path with no lifecycle -- which repeated polls did not add to, and
        which nothing ever removed. The successful branch's tree is untouched:
        its caller still reads `where`.
        """
        import hashlib
        import shutil

        self._retention[self._failure_key(revision, adding)] = detail
        # AND A DISPOSAL THAT FAILS SAYS SO. Review 2026-09-13T09:34:47Z:
        # `ignore_errors=True` alone would report a clean disposal for a tree
        # that is still there, which is the same class of silence this Work
        # keeps refusing. What remains is named in the retained diagnostic; it
        # is not raised, because the FAILURE is the fact being reported and
        # losing it to a cleanup problem would be worse.
        shutil.rmtree(where, ignore_errors=True)
        if os.path.exists(where):
            detail = (f"{detail}. Its temporary materialization at {where!r} "
                      f"could not be disposed of and remains")
            self._retention[self._failure_key(revision, adding)] = detail
            # AND IT IS HANDED TO THE RUNTIME THAT OWNS IT. Naming a surviving
            # tree in a diagnostic tells an operator it is there and leaves
            # nobody responsible for it; the deployment releases it with its
            # other handles. The diagnosis is unchanged either way -- it is
            # what this answer reports, and a later cleanup does not edit it.
            self._surviving[where] = detail
        return reconciliation.failed_observation(
            phase=self._phase(), reason=reason, detail=detail,
            seconds=self._seconds, command=list(self._argv),
            # THE HARNESS THIS OWNER PINNED. The base class does not name one --
            # its two subclasses do -- and a composition without one says so
            # rather than inventing an identity it was never given.
            test_identity=getattr(self, "_identity", None) or "unidentified",
            test_digest="sha256:" + hashlib.sha256(
                body.encode("utf-8")).hexdigest(),
            environment="configured-required-test",
            execution=self.participant, input_commit=revision,
            input_tree=revision, completed={}, not_run=[])

    @property
    def expectations(self):
        """WHAT THIS OWNER WAS CONFIGURED WITH, published for its owner to ask.

        W156162, review 2026-09-13T09:48:11Z [P1]. A failure answer cannot
        vouch for its own command, task or bound -- a probe changed only the
        seconds and both host custodies took it. These are the deployment's own
        operands, held on this object before anything ran, and the integration
        owner compares the answer against them rather than against itself.

        AND THE HARNESS DIGEST IS HERE TOO, pinned per RESULT AND PHASE rather
        than per configuration. `_run` reads the harness at the content
        boundary before it starts anything and holds that digest; publishing it
        is what lets the integration owner compare the answer's digest against
        a value the answer did not supply. It is never a stale global: it is
        whatever this owner last read, which is the phase the failure is about.
        """
        held = {"command": list(self._argv),
                "test_identity": getattr(self, "_identity", None)
                or "unidentified",
                "seconds": self._seconds}
        pinned = getattr(self, "_pinned", None)
        if pinned is not None:
            held["test_digest"] = pinned
        return held

    def _phase(self):
        """Which host boundary this owner is; its subclasses say."""
        return (self._scope or (None, None, None))[2]

    def _run(self, repository, revision, *, adding=None, kind=None):
        import hashlib
        import os as _os
        import subprocess
        import tempfile

        # THE RETAINED FAILURE IS CHECKED FIRST, BEFORE ANYTHING IS
        # MATERIALIZED. Review 2026-09-13T04:31:29Z [P2]: the first form
        # checked after `mkdtemp` and `_materialize`, so three memo hits made
        # three scratch trees for one child that never ran. A run this
        # composition already knows it cannot observe costs nothing now.
        held_failure = self._retention.get(self._failure_key(revision, adding))
        if held_failure is not None:
            _refuse(held_failure, category="refused", code="precondition")
        where = tempfile.mkdtemp(dir=self._root)
        _materialize(self._runner, repository, revision, where, kind or self._KIND)
        named = self._argv[-1]
        added = False
        if adding is not None and not _os.path.exists(_os.path.join(where,
                                                                    named)):
            # THE HARNESS THE BASE NEVER CARRIED. W133117 section 4's rule:
            # pin ONE harness and run that same harness against all three
            # content states, rather than pretending a test absent from the
            # base ever ran there. `harness_added` is what keeps the base
            # observation honest about it.
            with open(_os.path.join(where, named), "w") as handle:
                handle.write(adding)
            added = True
        try:
            with open(_os.path.join(where, named)) as handle:
                body = handle.read()
            # W156162, review 2026-09-13T09:56:51Z [P1]: THE HARNESS IS PINNED
            # HERE, at the content-read boundary and BEFORE the subprocess.
            #
            # I had argued this owner could not publish a digest because it
            # does not know one until it reads the content. That is true of a
            # CONFIGURATION-time digest and it does not waive the per-result
            # binding: the harness for THIS phase is in hand at exactly this
            # line, and holding it here is what lets the integration owner
            # compare the answer against something the answer did not supply.
            # A probe that changed only `test_digest` was otherwise retained
            # durably.
            self._pinned = "sha256:" + hashlib.sha256(
                body.encode("utf-8")).hexdigest()
        except OSError:
            _refuse(f"the configured required test {named!r} is not in the "
                    f"content at {revision!r}",
                    category="refused", code="precondition")
        # W156162: A COMMAND THAT OUTLASTS ITS CEILING, and this is the second
        # form of the handling. Review 2026-09-13T04:18:41Z [P1]: the first one
        # answered `status: None`, and `reconciliation._observation` REQUIRES an
        # actual integer exit status -- it refuses the document before retaining
        # anything -- so every ordinary tick re-ran the timed-out command and
        # the public cause was a schema diagnostic instead of the timeout. The
        # measured shape was three host commands per tick, twelve over four,
        # forever.
        #
        # SO NOTHING IS FABRICATED AND NOTHING IS REPEATED. A child that
        # supplied no exit status does not get one invented for it; the refusal
        # carries the bound and the actual reason, and it is RETAINED so a later
        # tick re-refuses from the record rather than running the command again.
        #
        # AND THE DURABLE PART IS THE OWNER'S, not this cache's. The failure
        # this branch answers with is settled by the result owner -- blocked --
        # or held on the target by the queue, and that is what a reopened
        # deployment reads. This retention only stops the repeat inside one
        # composition. What no owner has is a record of an ATTEMPT that ended
        # before reaching it, or a terminal account for the stage such a
        # failure leaves behind; both are `HOST_OBSERVATION_CONTRACT`, written
        # down for disposition.
        try:
            answered = subprocess.run(self._argv, cwd=where,
                                      capture_output=True, text=True,
                                      timeout=self._seconds)
        except subprocess.TimeoutExpired:
            return self._no_status(
                where, body, added, revision, adding, reason="timeout",
                detail=f"the configured required test {named!r} did not "
                       f"finish within this Job's {self._seconds}s "
                       f"host_verification ceiling at {revision!r}; no exit "
                       f"status was observed and none is invented")
        except OSError as failed:
            return self._no_status(
                where, body, added, revision, adding, reason="start-failed",
                detail=f"the configured required test {named!r} could not be "
                       f"started at {revision!r} ({type(failed).__name__}); no "
                       f"exit status was observed and none is invented")
        tail = answered.stderr.strip().splitlines()[-1:]
        # W133129, measured at step55: the causal owner refused every tick with
        # "the base causal observation names the command that produced it"
        # because this handed it the JOINED text. `reconciliation._observation`
        # requires a non-empty LIST of command words and
        # `execution._owned_post_import` requires TEXT -- two accepted contracts
        # that type this member differently. Both are answered here and each
        # owner below is given the shape its own contract names; nothing
        # reformats a contract to suit the other.
        return {"command": " ".join(self._argv), "argv": list(self._argv),
                "test_digest": "sha256:" + hashlib.sha256(
                    body.encode("utf-8")).hexdigest(),
                "status": answered.returncode,
                "output": answered.stdout.strip() or (tail[0] if tail else ""),
                "harness_added": added, "body": body, "where": where}


class _CausalObserver(_ConfiguredExecution):
    _KIND = "worktree"
    """The configured owner that RUNS the harness against all three states.

    IT IS ASKED AND IT ANSWERS, and what it answers is what actually happened:
    the required test really runs against the target snapshot the result was
    prepared onto, against the producer's own untouched candidate, and against
    the combined content -- three real exit statuses. This assembly does not
    decide what they mean; `record_causal_observations` retains them either
    way, and a failing combination settles `blocked` and can never be
    authorized.
    """

    def __init__(self, participant, argv, runner, root, *, workspace,
                 line_root, base, candidate, identity, seconds=None,
                 retention=None, scope=None, surviving=None):
        super().__init__(participant, argv, runner, root, seconds=seconds,
                         retention=retention, scope=scope,
                         surviving=surviving)
        self._workspace = workspace
        # BOTH SOURCE OBSERVATIONS COME OUT OF THE PRODUCER'S OWN LINE, and
        # review 2026-09-10T15:07:43Z is why that is stated rather than
        # assumed. The base this harness must run against is the SUBMISSION's
        # immutable declared base -- `reconciliation._causal` compares it to
        # `source_base` and refuses anything else -- not the advanced snapshot
        # the result was reconciled ONTO. The line holds both objects: it was
        # created at that base and its checkpoint is the candidate. Reading
        # the base from the dedicated target would name A's revision and
        # refuse for every drifted result there has ever been.
        self._line_root = line_root
        self._base = base
        self._candidate = candidate
        self._identity = identity
        self.asked = []

    def _tree(self, repository, revision, kind=None):
        """The tree this revision names, asked of Git rather than assumed."""
        answered = self._runner(_kind_argv(kind or self._KIND, repository, "rev-parse",
                                           revision + "^{tree}"))
        if answered["returncode"] != 0:
            _refuse(f"the configured Git runner could not read the tree of "
                    f"{revision!r}", category="refused", code="precondition")
        return answered["stdout"].strip()

    def _observation(self, repository, revision, *, adding=None, kind=None):
        answered = self._run(repository, revision, adding=adding, kind=kind)
        # THE FAILURE ANSWER TRAVELS AS ITSELF. It carries no exit status, so
        # there is no observation to compose from it and nothing here invents
        # one; `observe` completes its prefix and remainder.
        #
        # ITS TREE IS READ HERE, AND THAT IS A CORRECTION. Review
        # 2026-09-13T09:34:47Z [P1]: `_run` knows only the revision, so the
        # first form recorded `input_tree` as the COMMIT -- which is not the
        # tree, and for the combined phase is not `prepared.tree` either. The
        # owner that can ask Git is this one, so it asks before the answer
        # leaves.
        if reconciliation.is_failed_observation(answered):
            return dict(answered,
                        input_tree=self._tree(repository, revision, kind))
        tree = self._runner(_kind_argv(kind or self._KIND, repository, "rev-parse",
                                       revision + "^{tree}"))
        if tree["returncode"] != 0:
            _refuse(f"the configured Git runner could not read the tree of "
                    f"{revision!r}", category="refused", code="precondition")
        return answered["body"], {
            # THE CAUSAL OWNER'S OWN SHAPE: the command WORDS, not the line.
            "command": answered["argv"],
            "test_identity": self._identity,
            "input_commit": revision,
            "input_tree": tree["stdout"].strip(),
            "test_digest": answered["test_digest"],
            "environment": "configured-required-test",
            "status": answered["status"], "output": answered["output"],
            "execution": self.participant,
            "harness_added": answered["harness_added"]}

    def observe(self, basis):
        """THE COMBINED STATE IS OBSERVED FIRST, and that ordering is the
        harness rule rather than a convenience. The base predates the test the
        producer brought with its fix, so the ONE harness pinned and run
        against all three states is the combined content's own -- read here and
        carried into the base run, which then says `harness_added` about
        itself."""
        self.asked.append(dict(basis))
        # W156162, owner ruling M157653 step 2: THE COMPLETED PREFIX IS CARRIED
        # AND THE REMAINDER IS NOT INVENTED. The three phases run in this
        # order, so a failure in one has exactly the phases before it as its
        # completed prefix and exactly the phases after it as not run. Each is
        # collected as it finishes rather than reconstructed afterwards.
        completed, order = {}, list(reconciliation.CAUSAL_PHASES)
        harness = None
        for phase in order:
            if phase == "combined":
                # 07C: the integration workspace is the deployment's
                # configured place (it may be bare): the owner kind.
                answered = self._observation(self._workspace,
                                             basis["candidate"], kind="owner")
            elif phase == "base":
                answered = self._observation(self._line_root, self._base,
                                             adding=harness)
            else:
                answered = self._observation(self._line_root, self._candidate)
            if reconciliation.is_failed_observation(answered):
                where = order.index(phase)
                return {"result_id": basis["result_id"],
                        "content_digest": basis["content_digest"],
                        "candidate": basis["candidate"],
                        "tree": basis["tree"], "target": basis["target"],
                        "execution": self.participant,
                        "observations": dict(
                            answered, phase=phase, completed=dict(completed),
                            not_run=list(order[where + 1:]))}
            body, one = answered
            if phase == "combined":
                harness = body
            completed[phase] = one
        base, isolated = completed["base"], completed["isolated"]
        combined = completed["combined"]
        return {"result_id": basis["result_id"],
                "content_digest": basis["content_digest"],
                "candidate": basis["candidate"], "tree": basis["tree"],
                "target": basis["target"], "execution": self.participant,
                "observations": {"base": base, "isolated": isolated,
                                 "combined": combined}}


class _ImportedVerifier(_ConfiguredExecution):
    """The configured post-import owner W133120's importer requires.

    IT RUNS THE DEPLOYMENT'S OWN REQUIRED TEST AGAINST THE IMPORTED COMMIT,
    read out of the dedicated target repository itself, and answers the closed
    document `execution.POST_IMPORT_MEMBERS` names. Q holds the ordering: this
    runs before the reference CAS and a non-zero status holds the target.
    """

    def __init__(self, participant, argv, runner, root, *, identity,
                 seconds=None, retention=None, scope=None, surviving=None):
        super().__init__(participant, argv, runner, root, seconds=seconds,
                         retention=retention, scope=scope,
                         surviving=surviving)
        self._identity = identity
        self.asked = []

    def verify_imported(self, basis):
        self.asked.append(dict(basis))
        answered = self._run(basis["target_root"], basis["input_commit"])
        # W156162, step 3: ONE COMMAND, SO NO PREFIX AND NO REMAINDER. The
        # bindings are the imported content's, which is what this owner ran
        # against.
        if reconciliation.is_failed_observation(answered):
            return dict(answered, input_commit=basis["input_commit"],
                        input_tree=basis["input_tree"])
        return {"command": answered["command"],
                "test_identity": self._identity,
                "input_commit": basis["input_commit"],
                "input_tree": basis["input_tree"],
                "test_digest": answered["test_digest"],
                "environment": "configured-required-test",
                "status": answered["status"], "output": answered["output"],
                "execution": self.participant}


class Integration:
    """The accepted serialized integration, driven from the Job's own stage.

    EVERY OPERAND IS RE-READ FROM DURABLE STATE, which is what makes this
    re-enterable rather than a handoff from the tick that accepted the review.
    The line answers which checkpoint was accepted; the checkpoint names its
    writer; the writer names the attempt whose proposal was published; and
    `retain_proposal` replays that attempt's retained manifest, out of which
    the published proposal's own identity is read. Nothing is carried in a
    variable across a tick, and nothing is carried across a restart.

    THE DRIVER OWNS THE INTEGRATION OUTCOME. `admit_accepted` writes the accepted
    receipts, admits the candidate, leases it and drives or adopts one
    serialized integration; an interrupted one comes back `held` and stays
    held, which is the operator's to look at. This deployment then proves the
    committed receipt, released lease and worker exclusion before passing the
    integrator's own fixed assignment to its configured outgoing route.
    """

    def __init__(self, deployment, ports=None):
        self.deployment = deployment
        # W130224: ONE PORT PER BOUND JOB, keyed by the Job's own id. See
        # `_integration_ports`. A BARE PORT IS STILL THE ONE-JOB SPELLING and
        # is the shape every accepted caller of this constructor hands it:
        # `/1` binds one Job and answers for every Job it is asked about, so
        # one port under that binding's own absent key is exactly what it has
        # always been.
        self.ports = ports if type(ports) is dict else {None: ports}

    @property
    def port(self):
        """The one-Job spelling, kept for the accepted one-binding callers."""
        held = sorted(self.ports)
        if len(held) != 1:
            _refuse(f"this deployment binds {len(held)} Jobs and an "
                    f"integration runtime port is composed over ONE accepted "
                    f"line, proposal and canonical target; the port belongs "
                    f"to a Job and its Job is named",
                    category="refused", code="precondition")
        return self.ports[held[0]]

    def port_for(self, stage, job=None):
        """The runtime port this stage's own Job's integration is started by.

        W130224. `IntegrationRuntimePort` is constructed over one accepted
        `line_id`, one `proposal_id` and one `canonical_target_id`, and all
        three are facts about a Job. A deployment that ran a second Job's
        integration through the first Job's port would materialize the first
        Job's line against the first Job's target under this Job's assignment
        -- a cross-wire reached with a candidate already published, and one
        the port itself cannot detect because it was told about it.
        """
        # THE ONE-JOB DOCUMENT ANSWERS FOR EVERY JOB IT IS ASKED ABOUT, which
        # is exactly what `StageDeployment.binding_for` does with the binding
        # this key comes from: `/1` names one Work, one base and one target
        # and was written for the one Job that submits against them, so the
        # Job id on its stages is a name this deployment never bound and never
        # needed to. A port keyed under a REAL Job id is selected by that id.
        if len(self.ports) == 1 and None in self.ports:
            return self.ports[None]
        job_id = _bound_id(self.deployment, stage, job)
        if job_id not in self.ports:
            _refuse(f"stage {stage.get('stage_id')!r} names Job {job_id!r} and "
                    f"this deployment composes integration runtime ports for "
                    f"{sorted(one for one in self.ports)}; a port is bound to "
                    f"one Job's accepted line, proposal and target",
                    category="refused", code="precondition")
        return self.ports[job_id]

    def _constructed(self, stage, job, *, line_id, proposal_id,
                     canonical_target_id):
        """This Job's own constructed port, built once and kept.

        THE MEMO IS PER JOB AND IT IS THE CAPACITY RULE, not a cache for speed.
        `IntegrationRuntimePort` resolves a bundle home, a launch home and a
        credential home, and one Job's integration is one capacity; a second
        port for the same Job would be a second set of those homes for one
        serialized integration. A port already SUPPLIED for a Job is never
        replaced -- an operator's injected capability stays the one in use.
        """
        job_id = _bound_id(self.deployment, stage, job)
        held = self.ports.get(job_id)
        if held is not None:
            return held
        built = self.deployment.integration_port_for(
            job_id, line_id=line_id, proposal_id=proposal_id,
            canonical_target_id=canonical_target_id)
        self.ports[job_id] = built
        return built

    def required_tests(self, job_id=None):
        """The required-test selection, DERIVED from configured material.

        Owner ruling M115946, on this Work's obligation 115920: derive it from
        the configured implementation task and its bound input manifest, never
        from what the worker REPORTED. `driver._owned_requirements` already
        names this derivation as W103083's; the deployment document stays
        closed and gains no member for it, exactly as the integrator and
        publisher participants are derived rather than configured.

        THE PRODUCER'S OWN CONFIGURATION IS THE SOURCE, read through
        `single_worker`'s own validator rather than re-implemented here: it
        holds the task bytes once, no-follow and bounded, and a second reader
        with its own opinion about that file is the duplicate deployment
        opinion this assembly boundary exists to prevent.
        """
        import hashlib
        import json as _json

        # W119405 review [P1]: THE PRODUCING WORKER OF THIS JOB, and not the
        # integration worker allocated for the current stage. The Job's own
        # binding names its producer by identity, so a deployment serving
        # several selects the right task instead of refusing for having more
        # than one. Without a stage -- which is how the accepted integration
        # cases reach this through a deployment double -- the old rule stands
        # exactly as it was.
        deployment = self.deployment
        if job_id is not None:
            bound = deployment.binding_for(job_id)["source_worker_id"]
            named = [one for one in deployment.given["workers"]
                     if one["worker_id"] == bound]
        else:
            named = _producers(deployment.given)
        if len(named) != 1:
            _refuse(f"this deployment names {len(named)} implementation "
                    f"workers; the required-test selection is derived from "
                    f"exactly one producer's configured task",
                    category="refused", code="precondition")
        # THE HELD FORM, CONSUMED AS IT STANDS. Review 2026-09-08T04:06:54Z
        # [P1]: this re-validated the producer document through
        # `single_worker._held`, which the factory had ALREADY applied -- and
        # that validator correctly rejects its own derived members, so every
        # real integration tick stopped here. The bytes were read once at
        # configuration, no-follow and bounded; reopening the path would also
        # let a task file replaced after configuration substitute new expected
        # bytes, which is exactly what the held form prevents.
        held = named[0]["deployment"]
        payload = held.get("task_bytes")
        manifest = held.get("input_manifest")
        if type(payload) is not bytes or type(manifest) is not dict:
            _refuse("the configured producer carries no held task bytes and "
                    "input manifest; the required-test selection is derived "
                    "from the deployment the factory validated",
                    category="refused", code="precondition")
        task = _json.loads(payload)
        argv = task.get("verification")
        if type(argv) is not list or not argv:
            _refuse("the configured implementation task names no verification "
                    "command; an integration is admitted behind an ordinary "
                    "test run and never ahead of one",
                    category="refused", code="precondition")
        # W202663: BOTH IDENTITIES, BECAUSE TWO CALLERS WANT DIFFERENT ONES.
        # `input_manifest_digest` stays the PRODUCER's own runtime manifest
        # digest, which is what the harness identity below is composed from and
        # what every attribution of this producer already names. The Job-scoped
        # projection is added beside it for `_correspondent`, which asks a
        # different question -- whether this Job and this producer are about one
        # input -- and must not be answered with a digest that now legitimately
        # differs per worker.
        # 02O: a Job recorded under the pre-02O projection of THIS producer
        # manifest is named by its recorded identity, so the requirement
        # itself says which identity this producer answers for this Job.
        identity = single_worker.recorded_job_input(
            manifest, _recorded_input(self.deployment, job_id),
            "the configured producer's input")
        return {"task_id": task["task_id"],
                "task_digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
                "argv": list(argv),
                "input_manifest_digest": manifest["manifest_digest"],
                "job_input_identity": identity}

    def _correspondent(self, job, requirement):
        """The Job, the producer and the input this requirement names AGREE.

        M115946 requires the correspondence check, and it is here rather than
        inside the derivation because the derivation is about configured
        material and this is about the Job the tick arrived for -- including a
        correction attempt, which carries the same producer input.
        """
        if type(job) is not dict:
            return
        held = job.get("input_digest")
        # W202663: THE JOB-SCOPED PROJECTION, because a Job names one input
        # identity and its workers now legitimately carry different runtime
        # manifests. Comparing the producer's WHOLE manifest digest here made
        # the Job's input identity a statement about one worker's image, which
        # is the coupling the owner ruling of 2026-09-18T22:01:51Z corrects.
        # The question this asks is unchanged -- is this Job about the input
        # this configured producer ran -- and it is now asked of the part of
        # the manifest that answers it.
        wanted = requirement["job_input_identity"]
        if held is not None and held != wanted:
            _refuse(f"this Job names input {held!r} and the configured "
                    f"producer's Job input identity is {wanted!r}; a required "
                    f"test selection describes the producer this Job ran",
                    category="refused", code="precondition")

    def _published(self, stage):
        """This attempt's delivery and the assignment it carries, or None.

        THE PUBLIC READERS AND NOTHING ELSE, at the configured delivery home,
        this stage's exact attempt and the deployment's workspace group. An
        absent or unpublished delivery answers `None` rather than inventing an
        assignment -- there is nothing to continue, and admission owns what
        happens next.
        """
        delivery = runtime.adopt_delivery(
            self.deployment.integration_root,
            attempt_id=stage["attempt_id"],
            workspace_group=self.deployment.workspace_group)
        if delivery is None:
            return None, None
        return delivery, runtime.published_assignment(delivery)

    def run(self, stage, job):
        if not _prepares(self.deployment.given):
            _, assignment = self._published(stage)
            lease = None if assignment is None or assignment.get("lease_id") is None else lease_of(self.deployment.integration, assignment["lease_id"])
            if lease is not None and lease["state"] == "released" and lease["ending"]["outcome"] == "integrated":
                self.finish(stage)
                return {"outcome": "integrated"}
            if lease is not None and lease["state"] == "released" and lease["ending"]["outcome"] == "refused":
                self._retire_direct(stage)
                return {"outcome": "refused"}
        answered = self._run(stage, job)
        if not _prepares(self.deployment.given):
            if answered.get("outcome") == "integrated":
                self.finish(stage)
            elif answered.get("outcome") == "refused":
                self._retire_direct(stage)
        return answered

    def _direct_retirement_port(self, stage, granted=None):
        """`granted` (05R round 7c) is the coordinator's own lease, for an attempt whose delivery cannot be adopted."""
        assignment = granted or self._published(stage)[1]
        if assignment is None:
            return None
        port = self.port_for(stage)
        if port is None:
            job_id = _bound_id(self.deployment, stage)
            line = self.deployment.line() if job_id is None else self.deployment.line_for(job_id)
            entries = entries_of(self.deployment.integration, assignment["canonical_target_id"])
            entry = next(one for one in entries if one["entry_id"] == assignment["entry_id"])
            port = self._constructed(stage, None, line_id=line["line_id"],
                proposal_id=entry["proposal_id"], canonical_target_id=assignment["canonical_target_id"])
        return port

    def _grant(self, stage):
        """05R round 8: THE GRANT OF AN ACT THAT READS NO DELIVERY (the start's
        reconciler, 05J's measurement and stop, a cancellation's fence, the
        owner's ending), and ONE RULE for it. It is the assignment the
        attempt's delivery publishes. A delivery that cannot be adopted, that
        cannot be read, or that publishes no assignment is one case: the
        grant is then the coordinator's own lease of this attempt. 06M: ANY
        fault of that read (a refusal, an I/O error, a RecursionError over
        deeply nested data, a defect) is that case; the fallback never
        depends on the reader's exception class. Answers (the grant or None,
        why the delivery gave none or None)."""
        from baton_v12.integration.queue import lease_for
        try:
            published, cause = self._published(stage)[1], "its delivery publishes no assignment"
        except Exception as unread:
            published, cause = None, getattr(unread, "message", None) or f"{type(unread).__name__}: {unread}"
        if published is not None:
            return published, None
        job_id = _bound_id(self.deployment, stage)
        target = _global(self.deployment, "canonical_target_id", "canonical target") if job_id is None else self.deployment.target_for(job_id)
        return lease_for(self.deployment.integration, target, stage["attempt_id"]), cause

    def _reconciling_port(self, stage):
        """The port of such an act, over `_grant`; None for an attempt the coordinator granted nothing."""
        granted = self._grant(stage)[0]
        return None if granted is None else self._direct_retirement_port(stage, granted)

    def _retire_direct(self, stage):
        port = self._direct_retirement_port(stage)
        if port is not None:
            return port.retire(stage["attempt_id"], retention_policy_digest=self.deployment.retention_policy_digest, job_id=stage.get("job_id"))

    def _installed(self):
        """The renderer of an owner command, complete for this deployment's own instance."""
        from tools import job_status
        return job_status.installed_for(self.deployment.given)

    def reconcile_start(self, stage):
        """05L-D: the serving reconciliation of this integration stage's start, by Docker's answer.

        Answers what the manager's refresh records: None when nothing was
        asked (a managed preparation, no published grant, no journalled start,
        an attempt already ended, or a submitter still alive), else the
        attempt's execution axis. The reconciler itself is the port's
        (`IntegrationRuntimePort.reconcile_start`).
        """
        if _prepares(self.deployment.given):
            return None
        port = self._reconciling_port(stage)
        if port is None:
            return None
        # Round 3: the reconciler's own answer, whole (`execution_runtime` is what the
        # manager's refresh records; `outcome` and `removal` say what was done).
        return port.reconcile_start(stage["attempt_id"], installed=self._installed(), job_id=stage.get("job_id"))

    def fence_cancellation(self, stage, reason):
        """Round 2 (C-b): the Authority fence of this integration attempt's cancellation, taken before it is journalled locally."""
        if _prepares(self.deployment.given):
            return None
        port = self._reconciling_port(stage)
        return None if port is None else port.fence_cancellation(stage["attempt_id"], reason)

    def resolve_start(self, stage):
        """`attempt resolve-start`: the same reconciler, run now (the owner's word counts only for a legacy start)."""
        from baton_v12.worker_manager.integration_retirement import remediation
        if _prepares(self.deployment.given):
            # Round 4 (C-d): A MANAGED INTEGRATION HAS NO DIRECT INTEGRATION START. It is
            # told what works for what its phase attempt records
            # (`owner_settlement._managed_recovery`), as data, by the installed renderer.
            from baton_v12.job_manager import owner_settlement
            from baton_v12.worker_manager.integration_retirement import _refusal
            said, exits = owner_settlement._managed_recovery(stage, self.deployment.control, self._installed())
            raise _refusal("refused", "precondition", "a managed integration has no direct integration start to settle: " + said, exits)
        port = self._reconciling_port(stage)
        if port is None:
            from baton_v12.worker_manager.integration_retirement import _refusal, _remediation_exits
            raise _refusal("refused", "precondition", "this integration attempt has no published grant, so it submitted no start to settle"
                           + remediation(stage["attempt_id"]), _remediation_exits(stage["attempt_id"]))
        return port.resolve_start(stage["attempt_id"], installed=self._installed(), job_id=stage.get("job_id"))

    def end_direct(self, stage):
        """Owner-selected ending, reconstructed from the exact retained grant."""
        if _prepares(self.deployment.given):
            return None
        granted, cause = self._grant(stage)
        if granted is None:
            return None
        port = self._direct_retirement_port(stage, granted)
        if cause is not None:
            return self._end_unadopted(stage, port, cause)
        row = attempt_runtime_of(self.deployment.control, stage["attempt_id"])
        if row["cleanup"] not in ("retained", "complete") and row["execution_runtime"] != "not-started":
            # 05L-D: Docker is asked first, by the start's journalled name, so the
            # ending decides on what exists now (a reconciled start may end here).
            port.refresh(stage["attempt_id"], installed=self._installed(), job_id=stage["job_id"])
            current = attempt_runtime_of(self.deployment.control, stage["attempt_id"])
            if current["runtime_id"] is not None and current["execution_runtime"] not in ("quiescent", "destroyed"):
                from baton_v12.worker_manager.integration_retirement import _exit, _refusal, stop_step
                raise _refusal("refused", "precondition", "integration cessation is unproved" + stop_step(current["runtime_id"], port.engine), [
                    _exit("inspect", [port.engine, "inspect", current["runtime_id"]], "inspect the exact runtime"),
                    _exit("stop", [port.engine, "stop", current["runtime_id"]], "stop the exact runtime")])
        return port.end_stopped(stage["attempt_id"], retention_policy_digest=self.deployment.retention_policy_digest, job_id=stage["job_id"])

    def _end_unadopted(self, stage, port, cause):
        """05R round 7c: THE OWNER'S ENDING OF AN ATTEMPT WHOSE DELIVERY GAVE NO GRANT
        (`_grant`: it cannot be adopted or read, or publishes none; `port` is over the lease).

        No dead end, and Docker decides: the start's reconciler asks Docker
        for this attempt's container by its journalled name (05L-D, the one
        mechanism). Stopped or gone, no writer remains and the attempt is
        ended (`end_stopped`, which says what that ending is). Running, or
        Docker not answering, the refusal carries the inspection by that
        name, the removal of the exact recorded id, and this same ending to
        repeat.
        """
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import attempts, oci
        from baton_v12.worker_manager.integration_retirement import BATON, _exit, _exits_of, _refusal
        attempt = stage["attempt_id"]
        row = attempts._require_attempt(self.deployment.control, attempt)

        def unconfirmed(said, held=()):
            # Round 8: read AFTER the reconciliation, so the first refusal already names the id it attached.
            row = attempts._require_attempt(self.deployment.control, attempt)
            name = oci._runtime_name(attempts._start_operation_id(row))
            raise _refusal("refused", "precondition", f"Docker did not confirm that this attempt's container is stopped or gone ({said[:600]}), "
                           "so the attempt is not ended. Once Docker shows it stopped or gone, repeat the same ending", [
                *(held or [_exit("inspect", [port.engine, "inspect", name], "ask Docker about this attempt's container, by its journalled name")]),
                *([] if row["runtime_id"] is None else [_exit("remove", [port.engine, "rm", "--force", row["runtime_id"]], "remove this attempt's exact container")]),
                *temp_space_ledger.integration_exits(self.deployment.jobs, attempt)])

        if row["cleanup"] not in ("retained", "complete"):
            try:
                port.reconcile_start(attempt, installed=self._installed(), job_id=stage["job_id"])
            except Exception as unasked:    # 06M: whatever the fault, the refusal names the Docker commands and this ending
                unconfirmed(getattr(unasked, "message", None) or f"{type(unasked).__name__}: {unasked}",
                            [one for one in _exits_of(unasked) if (one.get("command") or [None])[0] != BATON])
            if attempt_runtime_of(self.deployment.control, attempt)["execution_runtime"] not in ("not-started", "quiescent", "destroyed"):
                unconfirmed("it is still running")
        return port.end_stopped(attempt, retention_policy_digest=self.deployment.retention_policy_digest, job_id=stage["job_id"], unadopted=cause)

    def managed(self, stage, job):
        from . import integration_worker, integration_placement

        deployment = self.deployment
        result_id = "integration:" + stage["attempt_id"]
        preparation = reconciliation.retained_managed_preparation(deployment.integration, result_id)
        operations = deployment._integration_operations
        if isinstance(operations, _PerJobIntegration):
            operations = operations._serving(stage)
        if attempt_runtime_of(deployment.control, stage["attempt_id"]) is None:
            integration_worker.prepare_managed_parent(operations, stage, job)
        repository = os.path.join(deployment.given["state_root"], "managed-results", digest(result_id)[7:], "objects")
        integration_placement.managed_storage(deployment, job["job_id"], repository, deployment._place("integration_target")["path"])
        integration_placement.materialize_prepared_objects(deployment.control, preparation, repository=repository,
                                                          profile=deployment.reconciliation_profile, reader=deployment.integration_object_runner)
        result = reconciliation.managed_result_of(deployment.integration, result_id)
        if result["state"] == "awaiting-evidence":
            result = reconciliation.publish_managed_result(deployment.integration, deployment.control, deployment.jobs,
                                                           deployment.sessions["integrator"], managed_result_id=result_id, attempt_id=stage["attempt_id"])
        if result["state"] == "published":
            try:
                deployment.judge_managed_result(result_id, repository)
            except ContractRefusal:
                # 06L (owner 2026-12-17: no exceptions): A MANAGED RESULT WHOSE
                # JUDGING IS GIVEN UP IS HELD, exactly as a direct one is, from
                # the same read its observation and status make.
                given_up = judgment_given_up(deployment.given, deployment.control, result_id, deployment.jobs)
                if given_up is None:
                    raise
                return {"outcome": "held", "entry": None, "assignment": None,
                        "observed": {"reason": JUDGMENT_FAILED % given_up}}
            result = reconciliation.record_managed_evidence(deployment.integration, deployment.authority,
                                                            deployment.sessions["verification"], deployment.sessions["review"], deployment.sessions["approval"],
                                                            managed_result_id=result_id)
        return self.apply_managed(stage, job, result, repository, operations)

    def apply_managed(self, stage, job, result, repository, operations):
        from baton_v12.integration import managed_execution, execution, queue
        from baton_v12.job_manager.integration_capacity import integration_capacity_of, admit_integration_execution
        from . import integration_bundle, integration_worker, integration_placement

        deployment, attempt = self.deployment, stage["attempt_id"]
        result_id = result["managed_result_id"]
        if result["state"] == "imported":
            self.finish_managed(stage, operations)
            return {"outcome": "integrated"}
        if result["state"] != "authorized":
            _refuse("the managed apply awaits independent acceptance")
        capacity = integration_capacity_of(deployment.jobs, result_id)
        planned = next(one for one in capacity["members"] if one["phase"] == "apply")
        fixed = attempt_runtime_of(deployment.control, attempt)["assignment"]
        preparation = reconciliation.retained_managed_preparation(deployment.integration, result_id)
        before = result["phases"]["prepare"]["task"]
        task = managed_execution.managed_task(
            phase="apply", orchestration_id=result_id, canonical_target_id=result["canonical_target_id"],
            execution_attempt_id=attempt, assignment=fixed, task_digest=planned["task_digest"], input_digest=planned["input_digest"],
            harness_digest=before["harness_digest"], execution_limits=before["execution_limits"], commands=["post-import"],
            parent={"execution_attempt_id": before["execution_attempt_id"], "collected_digest": preparation["collected"]["manifest_digest"]})
        manifest = operations._worker.given["input_manifest"]
        outputs = [one for one in manifest["outputs"] if one["type"] == "directory-result"]
        if not outputs:
            _refuse("managed apply requires a declared directory-result for its measured report")
        published = integration_bundle.compose_managed_apply_input(
            os.path.join(deployment.given["state_root"], "managed-results", digest(result_id)[7:], "apply-input"),
            manager=deployment.control, result=result, task=task, output_name=outputs[0]["name"])
        runtimes = self.__dict__.setdefault("managed_runtimes", {})
        if attempt not in runtimes:
            runtimes[attempt] = integration_worker.ManagedApplyRuntime(deployment, operations, published["request"], published["source"])
        active = runtimes[attempt]
        authorization = integration_placement.ManagedAuthorization(deployment, result_id, published["request"])
        entry_id, lease_id = "managed-entry:" + attempt, "managed-lease:" + attempt
        target_id = result["canonical_target_id"]
        profile = deployment.reconciliation_profile
        target = deployment._place("integration_target")["path"]
        # 06O rule A: proved again here, before this step's first Git on the
        # target (`profile.revision`), as the prepare step proved it.
        integration_placement.managed_storage(deployment, job["job_id"], repository, target)
        reference = deployment.given["integration_target_reference"]
        granted = queue.lease_of(deployment.integration, lease_id)
        if granted is None:
            eligibility = execution.managed_result_eligibility(deployment.integration, deployment.control, deployment.jobs,
                                                              deployment.authority, authorization, managed_result_id=result_id)
            if profile.revision(target, reference) != result["target_revision"]:
                _refuse("the dedicated target changed before managed apply admission")
            queue.enqueue(deployment.integration, canonical_target_id=target_id, entry_id=entry_id, eligibility=eligibility)
            answer = queue.grant_lease(deployment.integration, canonical_target_id=target_id, entry_id=entry_id, lease_id=lease_id,
                                       integrator_participant=fixed["participant"], attempt_id=attempt)
            if answer is None:
                return {"outcome": "pending"}
            granted = answer["lease"]
        grant = {name: granted[name] for name in ("canonical_target_id", "entry_id", "lease_id", "fence")}
        publication = reconciliation.publication_of(deployment.integration, result_id, "apply")
        if publication is not None and publication["state"] == "settled" and deployment.authority.receipt(result["derived_proposal_id"], "integration") is not None:
            historical = reconciliation.managed_publication_view(deployment.integration, result_id)
            reconciliation._integrated_entry(deployment.integration, historical, entry_id)
            reconciliation._integration_receipt(deployment.authority, historical)
            queue.release_lease(deployment.integration, **grant, ending={"outcome": "integrated"})
            reconciliation.record_managed_imported(deployment.integration, deployment.authority, managed_result_id=result_id, entry_id=entry_id)
            self.finish_managed(stage, operations)
            return {"outcome": "integrated"}
        if planned["state"] == "planned":
            # W285465 per tuner 295684: THE APPLY ADMISSION CARRIES ITS CONFIGURED MANIFEST TOO,
            # and it is the ORDINARY worker's -- the phase this admission is about -- rather than
            # the preparation's. The admission derives the Job identity from it and verifies the
            # exact runtime digest against the attempt record, the same rule both phases keep.
            admit_integration_execution(deployment.jobs, deployment.control, orchestration_id=result_id, phase="apply",
                                        execution_attempt_id=attempt, assignment=fixed, coordinator=deployment.integration,
                                        authorization=authorization, grant=grant,
                                        input_manifest=deployment.integration_served(
                                            stage["job_id"])["input_manifest"])
        if attempt_runtime_of(deployment.control, attempt)["runtime_id"] is None:
            queue.live_grant(deployment.integration, **grant)
            authorization.authorized({"managed_result_id": result_id, "canonical_target_id": target_id,
                                      "content_digest": preparation["collected"]["manifest_digest"]})
            if profile.revision(target, reference) != result["target_revision"]:
                _refuse("the dedicated target changed before the managed apply start")
        try:
            answered = active.poll(stage, job)
        except ContractRefusal as refused:
            # 05R: an apply the manager stopped over its temp space answers
            # nothing, so every poll of it is refused; the refusal names the
            # owner's exit, as its own member (`settle_failed_apply`).
            if not self.stopped_apply(stage):
                raise
            raise integration_worker.with_exits(
                refused, deployment.jobs, attempt, "This is a managed apply: its lease and its capacity are kept until it is "
                "settled as failed, which proves its runtime gone and nothing published.") from refused
        if answered is None:
            return {"outcome": "pending"}
        if not answered["succeeded"]:
            from baton_v12.job_manager.integration_capacity import settle_failed_integration
            if publication is not None:
                _refuse("the failed apply has a target publication requiring manual inspection")
            queue.refuse_entry(deployment.integration, **grant, settlement={"reason": "managed apply failed", "detail": answered["report"]})
            settle_failed_integration(deployment.jobs, deployment.control, orchestration_id=result_id, phase="apply", coordinator=deployment.integration)
            return {"outcome": "failed"}
        exclusion = integration_placement.ManagedExclusion(active)
        target_owner = integration_placement.LocalGitTargetOwner(
            coordinator=deployment.integration, manager=deployment.control, profile=profile, execution_owner=exclusion,
            authorization=authorization, repository=target, reference=reference, managed_result_id=result_id)
        placement = integration_placement.LocalTargetPlacement(
            coordinator=deployment.integration, manager=deployment.control, profile=profile, execution_owner=exclusion,
            authorization=authorization, repository=target, reference=reference, target_owner=target_owner,
            materializer=integration_placement.ManagedMaterializer(deployment, published["request"], repository, target))
        integration_placement.publish_collected_integration(
            placement, **grant, admitted_old_revision=result["target_revision"], managed_result_id=result_id,
            settlement={"imported_paths": [], "verification": answered["report"]})
        deployment.sessions["integrator"].integrate({"proposal_id": result["derived_proposal_id"],
            "integration_id": "managed-integration:" + attempt, "operation_id": "managed-integrate:" + attempt})
        queue.release_lease(deployment.integration, **grant, ending={"outcome": "integrated"})
        reconciliation.record_managed_imported(deployment.integration, deployment.authority, managed_result_id=result_id, entry_id=entry_id)
        self.finish_managed(stage, operations)
        return {"outcome": "integrated"}

    def finish_managed(self, stage, operations):
        from baton_v12.job_manager.integration_capacity import begin_integration_ending

        worker, attempt = operations._worker, stage["attempt_id"]
        fixed = attempt_runtime_of(self.deployment.control, attempt)["assignment"]
        worker.session.route_fenced({"expect": fixed, "operation_id": "managed-integration-handoff:" + attempt,
                                     "fence_operation_id": "managed-apply-fence:" + attempt,
                                     "from_route": worker._claim(stage)["work_route"], "to_route": worker.given["review_route"]})
        discharge_quiescence_gate(self.deployment.control, worker.port, attempt_id=attempt,
                                  retention_policy_digest=worker.given["retention_policy_digest"])
        begin_integration_ending(self.deployment.jobs, orchestration_id="integration:" + attempt, reason="managed integration settled")

    def enforce_temp_space(self, stage):
        """05R: THE SERVING READ'S MEASUREMENT AND STOP OF A DIRECT INTEGRATION
        ATTEMPT, by 05J's own function over the port's stores (the one
        `IntegrationRuntimePort.refresh` runs first too). Answers None, or the
        refusal the measurement or the stop raised, for the read to raise once
        its reconciliation was still made.

        Round 8: IT READS NO DELIVERY (`_grant`), so an attempt whose delivery
        cannot be read is measured and, failed, stopped like any other. What
        fails such an attempt, and what answers anything else this raises (a
        store error, an I/O error), is the sweep's one per-attempt boundary
        (`projection.unserved`), not a catch here."""
        try:
            port = self._reconciling_port(stage)
            if port is not None:
                port.temp_space_enforced(stage["attempt_id"])
        except ContractRefusal as refused:
            return refused
        return None

    def fence_failed(self, stage):
        """05R: HOLD THE GRANT OF A DIRECT INTEGRATOR THE MANAGER STOPPED OVER
        ITS TEMP SPACE, on the serving read that stopped it. Answers None, or
        one sentence saying why the hold could not be made this time (it is
        asked again on every read, and `end_stopped` makes it before it ends
        anything). Never raises: it must not replace the read's own answer.

        ONE JOB-STORE READ for an attempt that did not fail; a failed one is
        answered by its port, reconstructed from the retained grant."""
        from baton_v12.job_manager import temp_space_ledger
        try:
            if _prepares(self.deployment.given) or not stage.get("attempt_id") \
                    or temp_space_ledger.failure_of(self.deployment.jobs, stage["attempt_id"]) is None:
                return None
            port = self._direct_retirement_port(stage)
            return None if port is None else port.temp_space_fenced(stage)
        except Exception as unfinished:  # 06M: whatever the fault, the read's own answer stands
            return getattr(unfinished, "message", None) or str(unfinished) or type(unfinished).__name__

    def stopped_apply(self, stage):
        """05R: whether this stage's attempt is a MANAGED APPLY THE MANAGER
        FAILED ON ITS TEMP SPACE (the Job store's own terminal row): the one
        managed attempt the owner's ending command settles
        (`settle_failed_apply`)."""
        from baton_v12.job_manager import temp_space_ledger
        if not _prepares(self.deployment.given) or not stage.get("attempt_id"):
            return False
        try:
            return temp_space_ledger.failure_of(self.deployment.jobs, stage["attempt_id"]) is not None
        except ContractRefusal:
            return False  # an id no reservation was ever made under

    def settle_failed_apply(self, stage):
        """05R: THE FAILURE SETTLEMENT OF A MANAGED APPLY THE MANAGER STOPPED
        OVER ITS TEMP SPACE, as one step of the owner's ordinary stopped-Run
        settlement (`run settle-attempt`, the command status prints for it).
        Answers the settled failed account, or None when this stage has
        nothing of the kind (a direct integration, or no temp-space failure).

        WHY IT EXISTS (review r1, finding 3). Such an apply answered nothing:
        it has no collected report, so `apply_managed`'s own failure branch
        never ran, its `managed-lease` stayed live on the target and its
        capacity root stayed open -- and the owner's settlement, having
        retired the stopped runtime, was then refused the release for ever
        (`integration_capacity.releasable`).

        WHAT IT PROVES BEFORE IT RELEASES ANYTHING, each from an owner's own
        record: CESSATION (the control store records this exact runtime
        destroyed; the caller's settlement has just retired it) and the
        manager's final measurement (`_stopped_over_temp_space`); NO PUBLICATION (the
        coordinator holds no apply publication for this result -- its intent
        is journalled before any target effect, so its absence behind a
        destroyed runtime is the proof the target was not touched; one that
        exists is refused for inspection and the lease stays held).

        THEN, IN ORDER, AND EVERY STEP REPLAYS: the entry is refused under
        its own live grant (the lease ends `entry-refused`, the target stays
        open for the next entry), the apply member is ended `failed` behind
        the destroyed runtime, and the failed account is retained and the
        root's capacity released (`settle_failed_integration`). A pass cut
        anywhere resumes from the records when the same command is run again."""
        deployment, attempt = self.deployment, stage["attempt_id"]
        if not self.stopped_apply(stage):
            return None
        from baton_v12.integration import queue
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.job_manager.integration_capacity import (
            integration_capacity_of, end_integration_execution, settle_failed_integration)

        failure = temp_space_ledger.failure_of(deployment.jobs, attempt)
        result_id, entry_id, lease_id = "integration:" + attempt, "managed-entry:" + attempt, "managed-lease:" + attempt
        member = next((one for one in integration_capacity_of(deployment.jobs, result_id)["members"] if one["phase"] == "apply"), None)
        if member is None or member["state"] == "planned" or member["execution_attempt_id"] != attempt:
            return None
        runtime = attempt_runtime_of(deployment.control, attempt)
        # Round 3 (G3): "run this settlement again" IS A COMMAND, so it is
        # printed whole (the owner's ending, naming this instance), or the
        # refusal says that no supported command exists for this store.
        #
        # Round 4 (G3a): AND IT IS CARRIED AS THE REFUSAL'S `exits`, as argv,
        # beside the sentence -- as is the statement that no supported
        # command settles the two cases below it. `temp_space_ledger.refused`
        # raises every one of them, so none is prose alone.
        ending = temp_space_ledger.integration_exits(deployment.jobs, attempt)
        again = temp_space_ledger.integration_exit_said(ending)
        if runtime is None or runtime["execution_runtime"] != "destroyed":
            raise temp_space_ledger.refused(
                "refused", "precondition",
                f"managed apply {attempt} failed on its temp space and its runtime is recorded "
                f"{None if runtime is None else runtime['execution_runtime']}, not destroyed; its lease and its "
                f"capacity are kept until the owner's ending has retired it. {again}", ending)
        verdict = temp_space_ledger.verdict_of(deployment.jobs, attempt)
        if verdict is None:
            raise temp_space_ledger.refused(
                "refused", "precondition",
                f"managed apply {attempt} failed on its temp space and its final measurement is not recorded "
                f"yet; its lease and its capacity are kept. {again}", ending)
        if reconciliation.publication_of(deployment.integration, result_id, "apply") is not None:
            none = "No supported command settles this: inspect the target and the retained publication"
            raise temp_space_ledger.refused(
                "refused", "precondition",
                f"managed apply {attempt} failed on its temp space and has a target publication, so its lease "
                f"is kept and the target stays fenced until it is inspected. " + none, temp_space_ledger.no_command_exits(none))
        granted = queue.lease_of(deployment.integration, lease_id)
        if granted is None:
            none = "No supported command settles this"
            raise temp_space_ledger.refused(
                "refused", "precondition",
                f"managed apply {attempt} has no lease record, so there is nothing to prove its target entry "
                f"by. " + none, temp_space_ledger.no_command_exits(none + ": the apply has no lease record to prove its target entry by"))
        if granted["state"] != "released":
            queue.refuse_entry(deployment.integration, settlement={
                "reason": "managed apply failed",
                "detail": {"temp_space": {"classification": failure["classification"], "source": failure["source"],
                                          "verdict": verdict}, "runtime_id": runtime["runtime_id"]}},
                **{name: granted[name] for name in ("canonical_target_id", "entry_id", "lease_id", "fence")})
        if member["state"] != "ended":
            end_integration_execution(deployment.jobs, deployment.control, execution_attempt_id=attempt,
                                      outcome="failed", exclusion="runtime-destroyed")
        return settle_failed_integration(deployment.jobs, deployment.control, orchestration_id=result_id, phase="apply",
                                         coordinator=deployment.integration)

    def _run(self, stage, job):
        deployment = self.deployment
        if _prepares(deployment.given):
            return self.managed(stage, job)
        port = self.port_for(stage, job)
        # W133129: THE PORT REFUSAL IS DEFERRED UNTIL THE BRANCH IS KNOWN.
        # It used to fire here, before anything had asked WHICH integration
        # this is -- and the reconciled branch composes no model at all, so a
        # deployment with no runtime port refused the one path that does not
        # need one. The direct path still refuses exactly as it always did,
        # a few lines below, once the branch decision has chosen it.
        # W103068: AND AN ABSENT ONE IS NOT A REFUSAL ANY MORE. The direct
        # branch below CONSTRUCTS the port it needs once its operands are
        # resolved, so absence here means "not supplied by an operator" rather
        # than "this deployment cannot integrate". The dead refusal this
        # deferral left behind is removed with the capability gap it described.
        _direct_port = port
        control = deployment.control
        # W119405 review [P1]: THIS JOB'S LINE. `line()` is the one-Job
        # spelling and refuses a deployment binding several, so an integration
        # stage that asked it could never run for a second Job.
        job_id = _bound_id(deployment, stage, job)
        line = (deployment.line() if job_id is None
                else deployment.line_for(job_id))
        accepted = review_cycles.integration_checkpoint(control,
                                                        line["line_id"])
        if accepted is None:
            _refuse(f"development line {line['line_id']!r} holds no accepted "
                    f"integration checkpoint; an integration stage runs "
                    f"behind an accepted verdict and never ahead of one",
                    category="refused", code="precondition")
        operands = {
            "canonical_target_id": (_global(deployment, "canonical_target_id",
                                            "canonical target")
                                    if job_id is None
                                    else deployment.target_for(job_id)),
            "line_id": line["line_id"],
            "proposal_id": deployment.published_proposal(accepted),
            "policy_generation": deployment.given["policy_generation"],
            "profile": deployment.integration_profile,
            "attempt_id": stage["attempt_id"],
            "launch_root": deployment.integration_root,
            "workspace_group": deployment.workspace_group,
            "required_tests": self.required_tests(job_id)}
        self._correspondent(job, operands["required_tests"])

        # W133129: WHICH BRANCH THIS JOB'S CANDIDATE BELONGS TO, decided from
        # the Authority's own answer rather than from a refusal.
        #
        # A proposal is offered against the revision it was built from, and an
        # Authority holds ONE canonical target revision. So a candidate whose
        # published proposal names the revision that is still canonical is the
        # DIRECT import this deployment has always driven, and one whose
        # proposal names a revision the target has moved past is exactly the
        # case W131409 filed: the submission is as accepted as it ever was and
        # cannot be offered as it stands. That second candidate is reconciled
        # -- composed with the snapshot the earlier Job left, observed,
        # published as its own candidate and independently judged -- and never
        # admitted by relaxing the freshness rule the direct path keeps.
        published = _authority_read(
            "the producer's proposal",
            lambda: deployment.authority.proposal(operands["proposal_id"]))
        canonical = _authority_read(
            "the canonical target",
            lambda: deployment.authority.canonical_target())
        if published["target"] != canonical:
            if not deployment.reconciles():
                _refuse(
                    f"proposal {operands['proposal_id']!r} was built on "
                    f"{published['target']!r} and the canonical target is now "
                    f"{canonical!r}; this candidate is reconciled onto the "
                    f"snapshot that moved past it, and this deployment "
                    f"configures no integration target, workspace or observer "
                    f"to reconcile it with",
                    category="refused", code="capability")
            return self.reconciled(
                stage, job, operands,
                review_cycles.line_of(control, line["line_id"]))

        # W133129, owner return137905: THE EXPLICIT OPERANDS THE COORDINATOR
        # FINALIZES THE DEDICATED TARGET WITH. This assembly resolves the
        # configuration and the accepted source and hands them over; the target
        # write itself belongs to `execution` under the live grant, and no
        # private runtime-port field is read to get any of it.
        if _direct_port is None:
            # W103068 review 2026-09-11T01-22-35Z [P1]: THIS IS WHERE THE
            # PRODUCTION PORT IS CONSTRUCTED, and this branch used to refuse
            # `capability` here instead. The refusal was accurate about the
            # accepted composition of the time and it was also the whole reason
            # the public `factory` could not perform an ordinary direct
            # integration: it supplied no port, so every direct candidate
            # stopped one call before preparation.
            #
            # AND IT IS CONSTRUCTED HERE RATHER THAN ANYWHERE EARLIER because
            # here is the first place all three of its dynamic operands exist
            # and are read from their own owners: `line` came from the Job's own
            # binding through `line_for`, `accepted` is that line's integration
            # checkpoint, `operands["proposal_id"]` is the proposal the
            # producer actually published for it, and the target is the Job's
            # own. Two of the three do not exist until a review is accepted,
            # which is why no configuration document could carry them and why
            # the component fixture had to recompose the deployment after the
            # fact. Nothing is recomposed here and no serving object is rebuilt.
            #
            # ONE PORT PER JOB, MEMOIZED, so a stage re-entered on a later tick
            # is started through the same capacity rather than a second one.
            port = self._constructed(
                stage, job, line_id=line["line_id"],
                proposal_id=operands["proposal_id"],
                canonical_target_id=operands["canonical_target_id"])
        finalize = None
        if deployment.reconciles():
            finalize = {
                "profile": deployment.reconciliation_profile,
                "runner": _git_run,
                "target_root": deployment._place(
                    "integration_target")["path"],
                "reference": deployment.given[
                    "integration_target_reference"],
                "source": review_cycles.line_git(review_cycles.line_of(
                    control, line["line_id"])["line_path"])
                or review_cycles.line_of(
                    control, line["line_id"])["source_path"]}
        operands["finalize"] = finalize
        sessions = (deployment.sessions["verification"],
                    deployment.sessions["review"],
                    deployment.sessions["approval"],
                    deployment.sessions["integrator"])

        delivery, assignment = self._published(stage)
        if assignment is None:
            # THE FIRST TICK FOR THIS ATTEMPT. Preparation records and
            # activates the manager attempt and mints its private credential,
            # and it must precede admission: `integrate_next` proves the
            # runtime `not-started` BEFORE it asks the port to run, so an
            # attempt prepared afterwards is prepared one call too late.
            port.prepare(stage, job)
            return admit_accepted(
                deployment.integration, control, deployment.jobs,
                deployment.authority, *sessions, port, **operands)

        # A LATER TICK OVER A DELIVERY THIS DEPLOYMENT ALREADY PUBLISHED.
        # Owner ruling M115946: refresh FIRST, then continue only when the
        # port's own marker confirms this live execution started exactly this
        # assignment. Reading a persisted assignment grants no permission --
        # a fresh serving incarnation has no marker and falls through to
        # admission, which owns the restart hold it has always owned.
        seen = port.observed(stage["attempt_id"], assignment)
        if seen["execution_runtime"] == _UNSTARTED:
            # A PUBLISHED DELIVERY WITH NO RUNTIME BEHIND IT IS STILL A FIRST
            # START, so it is prepared exactly like one. W103083 review
            # 2026-09-08T12:41:47Z [P1]: an interrupted first admission leaves
            # the namespaces and the published assignment durable while the
            # attempt's runtime stays `not-started`, and this branch went
            # straight to admission -- which proves the runtime `not-started`
            # and then asks the port to run with no execution-local credential
            # delivery to run it with. Preparation is the manager's own
            # effectively-once act and reuses the capability this execution
            # already prepared, so re-entering costs nothing and mints
            # nothing twice. No refresh is reached: reconciling an attempt no
            # start was ever requested for is the write that branch refuses.
            port.prepare(stage, job)
        else:
            # AND A STARTED OR UNCERTAIN RUNTIME IS NOT PREPARED HERE. Its
            # credential custody belongs to the runtime that holds it, and the
            # hold `admit_accepted` has always owned is what answers a marker
            # this execution does not have. Job 09C: its refusal's commands are complete for this instance, as the
            # serving refresh's are -- a refused conclude publishes them too (09A).
            port.refresh(stage["attempt_id"], installed=self._installed(), job_id=stage.get("job_id"))
            # 05R: THE TEMP-SPACE RECORD IS ASKED BEFORE ANY SETTLEMENT OR
            # REPLAY OF ONE. Both operations below can settle this attempt's
            # result (the receipt, the target finalization, the lease
            # release), and neither may do so for an integrator the manager
            # recorded failed, whose usage is unresolved, or whose writer has
            # ceased without a durable final measurement that says `within`
            # (taken here, unpaced, when the store has none). The refusal
            # leaves the grant LIVE, or held: the target stays fenced.
            port.temp_space_gate(stage, "settling or publishing its integration result")
            if port.may_continue(assignment, delivery):
                return continue_accepted(
                    deployment.integration, control, deployment.jobs,
                    deployment.authority, *sessions, **operands)
        return admit_accepted(
            deployment.integration, control, deployment.jobs,
            deployment.authority, *sessions, port, **operands)

    # -- W133129: the reconciled branch ------------------------------------

    def reconciled(self, stage, job, operands, line_row):
        """Take one Job whose target moved past its line all the way through.

        THE BRANCH EXISTS BECAUSE THE DIRECT PATH CORRECTLY REFUSES. An
        Authority holds ONE canonical target revision and a proposal is offered
        against the revision it was built from; the first Job's integration
        advances that revision, and the second Job's line was declared at the
        one it moved past. W133117 answers by composing the second submission
        with the snapshot the first left -- a NEW immutable candidate with its
        own content, causal observations, derived proposal and independent
        receipts -- and W133120 imports THAT.

        IT IS RE-ENTRANT, LIKE EVERY OTHER STAGE HERE. Each act is idempotent
        under its own operation identity, so a tick that dies anywhere resumes
        by asking the same questions again.

        AND IT WAITS FOR REAL RECEIPTS. Publication creates the candidate the
        three configured participants record their ordinary Authority receipts
        on; this assembly writes none of them and mints no accepting decision
        from the fact that a merge and a test succeeded. Until those receipts
        exist the result stays `published`, this stage stays PENDING, and no
        byte of the target moves.
        """
        deployment = self.deployment
        profile = deployment.reconciliation_profile
        workspace = deployment._place("integration_workspace")
        target_source = deployment._place("integration_target")
        reference = deployment.given.get("integration_target_reference")
        if reference is None:
            _refuse("this deployment configures no integration target "
                    "reference; a reconciled result is imported at exactly "
                    "one explicitly configured reference",
                    category="refused", code="capability")
        # THE ACCEPTED JOB'S OWN INPUT AND POLICY, read from the producer's
        # proposal rather than re-derived: `admission` already refuses unless
        # that proposal and the owning Job agree on both members, so this is
        # the Job's answer through the reader that proved it.
        original = _authority_read(
            "the producer's proposal",
            lambda: deployment.authority.proposal(operands["proposal_id"]))
        accepted_head = review_cycles.integration_checkpoint(
            deployment.control, line_row["line_id"])["evidence"]["head"]
        work_id = _bound(deployment, stage)[1]
        assignment = _authority_read(
            "the live integration assignment",
            lambda: deployment.authority.assignment_of(work_id))
        if assignment is None:
            _refuse(f"Work {work_id!r} has no live assignment; a result is "
                    f"composed under an assignment this role actually holds",
                    category="refused", code="precondition")
        # AND ITS ISOLATION IS PROVED BEFORE THE FIRST OBJECT IS WRITTEN.
        # Review 2026-09-10T15:18:28Z: the fetch below is this branch's FIRST
        # write, and `_place` only stats a path -- W133117's own isolation
        # proof runs inside `prepare_result`, which is one write too late. A
        # workspace that is really the dedicated target or the producer's line
        # would take candidate objects before anything refused, and without
        # holding any lease over the target.
        #
        # The profile's own public `storage` reader answers which REPOSITORY a
        # path is, through its resolved Git common directory, so an alias, a
        # symlink or a linked worktree answers the identity it shares rather
        # than the path it was named by. P's later check is unchanged and still
        # runs; this one exists so nothing is written before it.
        # 06O: the producer's line is BATON'S line repository, never the
        # worker's mounted checkout -- host Git opens only what Baton wrote.
        line_place = review_cycles.line_git(line_row["line_path"]) or line_row["source_path"]
        # 06O rule A: PHYSICAL isolation first, from the file system alone, so
        # no Git -- not even the storage reader below -- opens a workspace that
        # is, contains or sits inside the target, the producer's checkout or
        # Baton's line repository, under any name.
        shared = host_git.shared_storage(workspace["path"], (
            ("the dedicated target", target_source["path"]),
            ("the producer's checkout", line_row["line_path"]),
            ("the producer's development line", line_place),
            ("the producer's protected source", line_row["source_path"])))
        if shared is not None:
            _refuse(f"the configured integration workspace "
                    f"{workspace['path']!r} is the same repository as, or "
                    f"shares storage with, {shared[0]} ({shared[1]!r}); a "
                    f"reconciled result is composed in storage the integration "
                    f"role owns, and nothing is fetched into shared storage. "
                    f"Fix: point integration_workspace at a directory of its "
                    f"own in the deployment configuration and restart",
                    category="refused", code="capability")
        # The same proof for the TARGET, the other configured path host Git
        # opens here (`profile.storage(target)` below): it may not be, contain
        # or sit inside the producer's checkout or Baton's line repository.
        # (The owner's protected source may be the target itself.)
        shared = host_git.shared_storage(target_source["path"], (
            ("the producer's checkout", line_row["line_path"]),
            ("the producer's development line", review_cycles.line_git(line_row["line_path"]))))
        if shared is not None:
            _refuse(f"the configured integration target "
                    f"{target_source['path']!r} is the same repository as, or "
                    f"shares storage with, {shared[0]} ({shared[1]!r}); host "
                    f"Git never opens a producer's storage. Fix: point "
                    f"integration_target at the owner's own target repository "
                    f"in the deployment configuration and restart",
                    category="refused", code="capability")
        mine = profile.storage(workspace["path"])
        # TWO ARE REQUIRED AND ONE IS OPTIONAL, and review 2026-09-10T15:26:50Z
        # is why that distinction is written out. A blanket `except: continue`
        # turned a FAILED identity read on the dedicated target or the
        # producer's line into permission to fetch anyway -- the same "writes
        # without proof" this guard exists to stop, reached through the error
        # path instead of the success path. Those two must resolve or nothing
        # is written. The protected source is genuinely optional: `line_of`
        # may answer a path this host cannot reach, and it is already covered
        # by the line's own identity, so an unresolvable one is skipped
        # deliberately rather than silently.
        for what, place, required in (
                ("the dedicated target", target_source["path"], True),
                ("the producer's development line", line_place, True),
                ("the producer's protected source", line_row["source_path"],
                 False)):
            if place is None:
                if required:
                    _refuse(f"{what} names no storage this deployment can "
                            f"identify; a reconciled result is not composed "
                            f"until its workspace is proved separate from it",
                            category="refused", code="capability")
                continue
            try:
                theirs = profile.storage(place)
            except Exception as failure:
                if required:
                    _refuse(f"{what} ({place!r}) does not resolve to a "
                            f"repository this profile can identify "
                            f"({type(failure).__name__}); isolation is proved "
                            f"before anything is fetched, not assumed",
                            category="refused", code="capability")
                continue
            if (theirs["device"], theirs["inode"]) == (mine["device"],
                                                       mine["inode"]):
                _refuse(f"the configured integration workspace "
                        f"{workspace['path']!r} is the same repository as "
                        f"{what} ({place!r}); a reconciled result is composed "
                        f"in storage the integration role owns, and nothing "
                        f"is fetched into shared storage",
                        category="refused", code="capability")

        # THE SUBMISSION'S RECEIPTS ARE READ HERE, NEVER ISSUED. Reviewer
        # 138861: `driver._accepted_receipts` checks the deployment pin against
        # the Authority's CURRENT generation before it issues anything, so
        # issuing at reconciliation time -- after the first Job's integration
        # bumped that generation -- can only ever refuse.
        # `StageComposition._source_receipts` issues each Job's own three where
        # its accepted review ends, while its configured pin is still current,
        # and this branch PROVES them historically before it fetches anything.
        #
        # AND IT PROVES THEM BEFORE THE FETCH RATHER THAN AFTER. Review
        # 2026-09-10T20:30:00Z: `prepare_result` re-proves the source, but that
        # is one write too late for the delivery below, so
        # `admission.source_submission` is asked HERE -- the accepted
        # checkpoint, the writer's assignment and frozen output, the committed
        # proposal with its three actual receipts and the owning Job -- and the
        # deployment's own required-test evidence is proved with it. Neither is
        # a new approval: the derived result's authorization stays under
        # current policy, in `record_result_evidence`.
        admission.source_submission(
            deployment.control, deployment.jobs, deployment.authority,
            line_id=operands["line_id"], proposal_id=operands["proposal_id"])
        # AND THE ORDINARY TEST EVIDENCE IS PROVED, NOT MERELY READ. Review
        # 2026-09-10T20:36:08Z: this called `ordinary_test_evidence` and threw
        # the answer away, so a submission whose configured required tests did
        # not actually pass would have reconciled anyway. `_ordinary_tests_
        # passed` is the owner of that judgement and the same one the direct
        # path admits behind.
        driver._ordinary_tests_passed(
            driver.ordinary_test_evidence(
                deployment.control, deployment.authority,
                line_id=operands["line_id"],
                proposal_id=operands["proposal_id"]),
            operands["required_tests"])

        # THE CANDIDATE MUST BE IN THIS ROLE'S OWN STORAGE BEFORE IT IS
        # COMPOSED. `prepare_result` is handed the workspace as its own
        # candidate source -- W133117 composes only out of storage the
        # integration role owns -- so the producer's accepted head is fetched
        # in first, by object name, from the line that holds it. `fetch` writes
        # objects and moves no reference the producer keeps.
        fetched = _git_run(tuple(git_profile.import_vector(
            workspace["path"], line_place, accepted_head)))
        if fetched["returncode"] != 0:
            _refuse(f"the accepted candidate could not be brought into the "
                    f"integration workspace: "
                    f"{fetched['stderr'].strip()[:240]}",
                    category="refused", code="precondition")
        held = reconciliation.prepare_result(
            deployment.integration, profile, deployment.control,
            deployment.jobs, deployment.authority,
            line_id=operands["line_id"],
            proposal_id=operands["proposal_id"],
            workspace=workspace, target_source=target_source,
            target_reference=reference,
            integration_attempt_id=stage["attempt_id"],
            integration_assignment=assignment,
            canonical_target_id=operands["canonical_target_id"])
        if held["state"] == "held":
            return {"outcome": "held", "entry": None, "assignment": None,
                    "observed": {"reason": held["reason"]}}

        if held["causal_observations"] is None:
            observer = _CausalObserver(
                deployment.observer_participant(),
                operands["required_tests"]["argv"], _git_run,
                deployment.integration_root,
                workspace=workspace["path"],
                line_root=line_place,
                base=held["source_base"],
                candidate=held["source_candidate"],
                identity=operands["required_tests"]["task_id"],
                seconds=_host_seconds(deployment, stage),
                retention=_host_retention(deployment),
                surviving=_host_scratch(deployment),
                scope=(stage.get("job_id"), held["result_id"], "causal"))
            held = reconciliation.record_causal_observations(
                deployment.integration, observer,
                result_id=held["result_id"])
        if held["state"] == "blocked":
            # THE COMBINED RESULT FAILED ITS OWN CAUSAL OBSERVATION. It is
            # retained, it blocks, and it is never verified away.
            return {"outcome": "held", "entry": None, "assignment": None,
                    "observed": {"reason": held["reason"]}}

        if held["state"] == "awaiting-evidence":
            held = reconciliation.publish_result(
                deployment.integration, deployment.sessions["integrator"],
                result_id=held["result_id"],
                input_digest=original["input_digest"],
                policy_digest=original["policy_digest"])

        if held["state"] == "published":
            # PENDING REAL RECEIPTS. The candidate exists and its three
            # configured owners have not judged it yet; nothing here judges it
            # for them.
            try:
                deployment.judge_result(held["result_id"])
                held = reconciliation.record_result_evidence(
                    deployment.integration, deployment.authority,
                    deployment.sessions["verification"],
                    deployment.sessions["review"],
                    deployment.sessions["approval"],
                    result_id=held["result_id"])
            except ContractRefusal as pending:
                # 05S round 7 (owner 2026-12-17): A RESULT WHOSE JUDGING IS
                # GIVEN UP IS HELD, and this integration with it: the answer a
                # result that cannot go on already gets, so the stage reads
                # exceptional and its Run FAILED with this cause and the exits
                # every FAILED Run has. THE DECISION IS NOT MADE HERE and is
                # not read from the refusal: it is `judgment_given_up`, the
                # same read the stage's own observation and status make.
                given_up = judgment_given_up(deployment.given, deployment.control, held["result_id"], deployment.jobs)
                if given_up is not None:
                    return {"outcome": "held", "entry": None, "assignment": None,
                            "observed": {"reason": JUDGMENT_FAILED % given_up}}
                return {"outcome": "pending", "entry": None,
                        "assignment": None,
                        "observed": {"result_id": held["result_id"],
                                     "derived_proposal_id":
                                         held["derived_proposal_id"],
                                     "awaiting": str(pending)}}

        verifier = _ImportedVerifier(
            deployment.observer_participant(),
            operands["required_tests"]["argv"], _git_run,
            deployment.integration_root,
            identity=operands["required_tests"]["task_id"],
            seconds=_host_seconds(deployment, stage),
            retention=_host_retention(deployment),
            surviving=_host_scratch(deployment),
            scope=(stage.get("job_id"), held["result_id"], "post-import"))
        return admit_authorized_result(
            deployment.integration, profile, _git_run, deployment.control,
            deployment.jobs, deployment.authority,
            deployment.sessions["integrator"], verifier,
            result_id=held["result_id"], attempt_id=stage["attempt_id"])

    def account(self, stage):
        """Cross-bind public owners without starting, refreshing or settling.

        The coordinator's producer generation is proposal provenance. Only the
        manager's fixed assignment identifies the integrator this stage ends.
        This reader uses existing handles; opening a separate status process
        remains the independently allocated read-only opener work.
        """
        # 084B2d: the integration OPERATION (`scheduler.integration_operation`), not a team's producer keyed so.
        if not scheduler.integration_operation(getattr(self.deployment, "jobs", None), stage):
            return None
        deployment = self.deployment
        row = attempt_runtime_of(deployment.control, stage["attempt_id"])
        if _prepares(deployment.given):
            return None if row is None else self.managed_account(stage, row)
        # W133129 review 2026-09-10T21:10:42Z [P1]: WHICH BRANCH THIS IS, ASKED
        # BEFORE ANY RUNTIME-ONLY PREREQUISITE. The reconciled branch composes
        # no model, so `port.prepare` is never called for it and the manager
        # attempt is never activated -- `attempt_runtime_of` therefore answers
        # `None`, and this reader returned `None` right here, before it could
        # ever select the result. The measured consequence was the generic
        # "terminal integration handoff requires owned committed integration
        # and lease release" with the import already durable.
        #
        # THE SELECTOR IS AN IMMUTABLE OPERAND AND NOT A GUESS. W133117 records
        # `integration_attempt_id` on the result and nothing rewrites it, so
        # this stage's attempt names its own result and no other attempt's.
        from baton_v12.records import read_rows
        reconciled = read_rows(deployment.integration._connection, 'integration_results', columns=('result_id',), equal=(('integration_attempt_id', stage['attempt_id']),)).fetchone()
        if reconciled is not None:
            return self._reconciled_account(stage, row,
                                            reconciled["result_id"])
        if row is None or row["assignment"] is None:
            return None
        fixed = row["assignment"]
        claims = claimed_offers_for(deployment.control, stage["attempt_id"])
        if len(claims) != 1 or claims[0]["offer_id"] != stage["offer_id"]:
            _refuse("integration observation has no exact claimed offer", category="refused", code="operation-collision")
        # W119405 review [P1]: THE ALLOCATED INTEGRATOR AND THIS JOB'S WORK.
        # Selecting the first integration-role worker answered with this
        # composition's configuration order, and comparing the global Work
        # would have refused the second Job's own fixed assignment as another
        # one. Both are read from committed records; the observation's handle
        # and context contract is untouched.
        worker, work_id, target_id = _bound(deployment, stage)
        if fixed["participant"] != worker["participant"] or fixed["work_ref"] != {
                "authority_uuid": deployment.given["authority_uuid"], "work_id": work_id}:
            _refuse("integration observation names another fixed assignment", category="refused", code="operation-collision")
        document = {"schema": INTEGRATION_OBSERVATION_SCHEMA,
                    **{name: stage[name] for name in ("stage_id", "episode", "attempt_id", "offer_id")},
                    "assignment": fixed, "state": "unstarted", "completion": None}
        operation_id = "integration-pass:" + stage["attempt_id"]
        account = {"document": document, "runtime": row, "operation_id": operation_id,
                   "to_route": worker["review_route"], "committed": False}
        delivery, assignment = self._published(stage)
        if assignment is None:
            # NOTHING HAS BEEN PUBLISHED FOR THIS ATTEMPT YET, and that is the
            # DIRECT branch's own first-tick answer. A reconciled import also
            # has no delivery, which is why the two are told apart above by the
            # coordinator's own custody record rather than by this absence.
            #
            # 05R round 8: AND A MISSING ASSIGNMENT IS AN UNREADABLE ONE once a
            # runtime of the attempt may be running. It is refused here as an
            # unadoptable delivery is, so the sweep's one per-attempt boundary
            # fails the attempt the same way (`projection.unserved`).
            if row["execution_runtime"] not in single_worker.TempSpaceEnforcement._TEMP_NO_WRITER:
                _refuse("its delivery publishes no assignment", category="refused", code="precondition")
            return account
        profile = deployment.integration_profile
        expected = {"canonical_target_id": target_id,
                    "attempt_id": stage["attempt_id"], "integrator_participant": fixed["participant"],
                    **{name: profile[name] for name in ("profile_kind", "profile_version", "instructions_digest")}}
        if any(assignment[name] != value for name, value in expected.items()):
            _refuse("integration delivery disagrees with the configured fixed attempt", category="refused", code="operation-collision")
        with deployment.integration.snapshot():
            lease = lease_of(deployment.integration, assignment["lease_id"])
            entries = [one for one in entries_of(deployment.integration, assignment["canonical_target_id"])
                       if one["entry_id"] == assignment["entry_id"]]
        if lease is None or len(entries) != 1 or any(lease[name] != assignment[name] for name in
                ("lease_id", "entry_id", "canonical_target_id", "attempt_id", "fence", "integrator_participant")):
            _refuse("integration delivery has no matching owned lease and entry", category="refused", code="operation-collision")
        entry = entries[0]
        if entry["authority_uuid"] != fixed["work_ref"]["authority_uuid"] or entry["work_id"] != fixed["work_ref"]["work_id"]:
            _refuse("integration entry belongs to another Work", category="refused", code="operation-collision")
        seen = runtime.observed_delivery(delivery, assignment)
        document["state"] = ("unstarted" if row["execution_runtime"] == _UNSTARTED else
                             "answered" if seen["state"] == "answered" else
                             "held" if seen["state"] == "held" else "pending")
        if entry["state"] in ("held", "refused") or lease["state"] == "abandoned":
            document["state"] = "held"
            return account
        if entry["state"] != "integrated":
            return account
        document["state"] = "answered"
        authority = deployment.authority
        proposal = _authority_read("integration proposal", lambda: authority.proposal(entry["proposal_id"]))
        receipt = _authority_read("integration receipt", lambda: authority.receipt(entry["proposal_id"], "integration"))
        producer = proposal["assignment_ref"]
        if producer["work_ref"] != fixed["work_ref"] or producer["generation"] != entry["assignment_generation"] or any(
                proposal[name] != entry[name] for name in ("proposal_id", "candidate_digest", "result_id", "result_digest")) or proposal["target"] != entry["expected_target_revision"]:
            _refuse("committed integration proposal disagrees with entry provenance", category="refused", code="operation-collision")
        expected_receipt = {"kind": "integration", "proposal_id": proposal["proposal_id"],
                            "actor": fixed["participant"], "disposition": "integrated",
                            "candidate_digest": proposal["candidate_digest"], "target": proposal["target"]}
        if receipt is None or any(receipt[name] != value for name, value in expected_receipt.items()):
            _refuse("integrated entry lacks its exact Authority receipt", category="refused", code="operation-collision")
        # W130224: THIS JOB'S OWN REQUIRED TEST. `required_tests()` with no Job
        # selects "the one implementation worker" and refuses a deployment
        # configuring several, so this one call site would have failed the
        # terminal completion check of EITHER Job under a `/2` document. The
        # binding's `source_worker_id` is the same selector the two operand
        # lines above already use.
        verification = entry["settlement"]["verification"]
        if verification["status"] != 0 or verification["argv"] != self.required_tests(
                _bound_id(deployment, stage))["argv"]:
            _refuse("integration settlement does not prove the configured required test")
        if lease["state"] != "released":
            return account
        if lease["ending"]["outcome"] != "integrated" or row["runtime_id"] is None:
            _refuse("integration completion lacks its released runtime grant")
        # The committed coordinator settlement required this exact attempt's
        # exclusion. It remains historical evidence after a later observation;
        # before a NEW pass, finish also requires current proved exclusion.
        account["committed"] = True
        passed = _authority_read("integration handoff", lambda: authority.operation_result(operation_id))
        if passed is None:
            return account
        expected_pass = {"assignment": fixed, "route": account["to_route"], "cause": "pass",
                         "fenced": False, "phase": "queued", "gate": None}
        if any(passed.get(name) != value for name, value in expected_pass.items()):
            _refuse("integration handoff does not end the exact fixed assignment on its outgoing route", category="refused", code="operation-collision")
        document["state"] = "completed"
        # W133129: A DIRECT IMPORT'S SOURCE AND DERIVED PROPOSAL ARE ONE
        # PROPOSAL, and it carries no reconciliation result. Saying both
        # explicitly is what lets a consumer read either completion without
        # guessing which branch produced it.
        document["completion"] = {"proposal_id": proposal["proposal_id"],
                                  "source_proposal_id": proposal["proposal_id"],
                                  "result_id": None,
                                  "integration_receipt_id": receipt["receipt_id"],
                                  "entry_id": entry["entry_id"], "lease_id": lease["lease_id"], "fence": lease["fence"],
                                  "handoff_operation_id": operation_id, "to_route": account["to_route"],
                                  "runtime_id": row["runtime_id"], "execution_runtime": row["execution_runtime"]}
        return account

    def _reconciled_account(self, stage, row, result_id):
        """The read-only completion account of a reconciled import.

        NOTHING IS FABRICATED TO SATISFY THE DIRECT PATH'S READER, which is
        review 2026-09-10T14:56:15Z's rule and 2026-09-10T15:07:43Z's
        restatement. There is no model delivery, so none is invented; there is
        no runtime, so `runtime_id` stays absent rather than borrowed; and the
        derived proposal belongs to the INTEGRATOR, so the producer-generation
        comparison the direct path makes is not asked here -- it would be a
        different claim about a different proposal.

        WHAT IS PROVED INSTEAD IS WHAT REALLY EXISTS: this stage's own result
        read back through `result_of`, its terminal `imported` state, the
        coordinator entry it was imported through, that entry's integrated
        settlement carrying the post-import execution, the Authority's own
        integration receipt on the derived proposal, and the released lease
        whose fence excluded every other writer. A present `result_id` is not
        completion authority by itself and this never treats it as one.

        AND NO RUNTIME MEMBER IS BORROWED TO GET HERE, which is review
        2026-09-10T21:10:42Z [P1]'s rule. This account is composed from the
        coordinator's result, the Job's own stage/attempt/offer, the Authority
        and the configured deployment -- never from a manager runtime row,
        because this branch activates none. `row` is passed in exactly as the
        manager holds it, INCLUDING absent, and the absence of a competing
        runtime is proved below as its own positive fact rather than skipped.
        """
        deployment = self.deployment
        held = reconciliation.result_of(deployment.integration, result_id)
        # THE JOB'S OWN STAGE, ATTEMPT AND OFFER, cross-bound exactly as the
        # direct branch binds them.
        claims = claimed_offers_for(deployment.control, stage["attempt_id"])
        if len(claims) != 1 or claims[0]["offer_id"] != stage["offer_id"]:
            _refuse("integration observation has no exact claimed offer",
                    category="refused", code="operation-collision")
        worker, work_id, target_id = _bound(deployment, stage)
        # THE FIXED ASSIGNMENT IS THE RESULT'S OWN IMMUTABLE OPERAND. W133117
        # stores the assignment this result was composed under and
        # `_live_assignment` proved it live at that moment; it is read back here
        # and cross-bound to the configured integrator and the bound Work --
        # the same two comparisons the direct branch makes against the runtime
        # row's copy. Nothing invents an assignment the manager never fixed.
        fixed = held["integration_assignment"]
        if fixed["participant"] != worker["participant"] or fixed["work_ref"] \
                != {"authority_uuid": deployment.given["authority_uuid"],
                    "work_id": work_id}:
            _refuse("the reconciled result was composed under another fixed "
                    "assignment", category="refused",
                    code="operation-collision")
        operation_id = "integration-pass:" + stage["attempt_id"]
        document = {"schema": INTEGRATION_OBSERVATION_SCHEMA,
                    **{name: stage[name] for name in
                       ("stage_id", "episode", "attempt_id", "offer_id")},
                    "assignment": fixed, "state": "unstarted",
                    "completion": None}
        account = {"document": document, "runtime": row,
                   "operation_id": operation_id,
                   "to_route": worker["review_route"], "committed": False,
                   "model_free": True}
        if held["state"] in ("held", "blocked"):
            document["state"] = "held"
            return account
        if held["state"] == "published":
            # 05S round 7: a published result whose judging is given up is
            # held, and says why. The one read the tick makes too.
            given_up = judgment_given_up(deployment.given, deployment.control, result_id, deployment.jobs)
            if given_up is not None:
                document["state"], document["judgment_failed"] = "held", JUDGMENT_FAILED % given_up
                return account
        if held["state"] != "imported":
            # prepared, awaiting-evidence, published or authorized: real work
            # is in flight and no completion is claimable.
            return account
        if held["canonical_target_id"] != target_id:
            _refuse("the reconciled result belongs to another canonical target",
                    category="refused", code="operation-collision")
        document["state"] = "answered"
        authority = deployment.authority
        with deployment.integration.snapshot():
            entries = [one for one in
                       entries_of(deployment.integration, target_id)
                       if one["entry_id"] == held["entry_id"]]
            leases = [one for one in
                      read_rows(deployment.integration._connection, 'leases', columns=('lease_id',), equal=(('entry_id', held['entry_id']),)).fetchall()]
        if len(entries) != 1 or len(leases) != 1:
            _refuse("the reconciled result names no exact entry and lease",
                    category="refused", code="operation-collision")
        entry = entries[0]
        lease = lease_of(deployment.integration, leases[0]["lease_id"])
        if entry["state"] != "integrated" or lease is None:
            _refuse("the reconciled result is imported through an entry the "
                    "coordinator did not integrate",
                    category="refused", code="operation-collision")
        if entry["work_id"] != fixed["work_ref"]["work_id"] \
                or entry["authority_uuid"] != fixed["work_ref"]["authority_uuid"]:
            _refuse("integration entry belongs to another Work",
                    category="refused", code="operation-collision")
        receipt = _authority_read(
            "integration receipt",
            lambda: authority.receipt(held["derived_proposal_id"],
                                      "integration"))
        expected_receipt = {"kind": "integration",
                            "proposal_id": held["derived_proposal_id"],
                            "actor": fixed["participant"],
                            "disposition": "integrated",
                            "candidate_digest": held["prepared"]["head"],
                            "target": held["target_revision"]}
        if receipt is None or any(receipt[name] != value
                                  for name, value in expected_receipt.items()):
            _refuse("imported result lacks its exact Authority receipt",
                    category="refused", code="operation-collision")
        executed = entry["settlement"]["verification"].get("post_import_tests")
        if executed is None or executed["status"] != 0 \
                or executed["command"] != " ".join(self.required_tests(
                    _bound_id(deployment, stage))["argv"]):
            _refuse("reconciled settlement does not prove the configured "
                    "required test")
        if lease["state"] != "released":
            return account
        if lease["ending"]["outcome"] != "integrated":
            _refuse("reconciled completion lacks its released grant")
        # AND NO RUNTIME EVER RAN UNDER THIS ATTEMPT'S IDENTITY, which is a
        # fact to PROVE rather than a gap to excuse: the exclusion that
        # protected this import is the coordinator's released fence above, and
        # the manager must agree that nothing else ran. TWO SHAPES SATISFY THAT
        # and both are honest. Either the manager holds no attempt at all --
        # this branch never calls `port.prepare`, so nothing activated one,
        # which is the ordinary case -- or it holds one that was activated and
        # never started. What is refused is a row that names a runtime.
        if row is not None and (row["execution_runtime"] != _UNSTARTED
                                or row["runtime_id"] is not None):
            _refuse("a reconciled import composes no runtime and this "
                    "attempt's manager row names one",
                    category="refused", code="operation-collision")
        account["committed"] = True
        passed = _authority_read("integration handoff",
                                 lambda: authority.operation_result(operation_id))
        if passed is None:
            return account
        expected_pass = {"assignment": fixed, "route": account["to_route"],
                         "cause": "pass", "fenced": False, "phase": "queued",
                         "gate": None}
        if any(passed.get(name) != value
               for name, value in expected_pass.items()):
            _refuse("integration handoff does not end the exact fixed "
                    "assignment on its outgoing route",
                    category="refused", code="operation-collision")
        document["state"] = "completed"
        document["completion"] = {
            "proposal_id": held["derived_proposal_id"],
            "source_proposal_id": held["source_proposal_id"],
            "result_id": held["result_id"],
            "integration_receipt_id": receipt["receipt_id"],
            "entry_id": entry["entry_id"], "lease_id": lease["lease_id"],
            "fence": lease["fence"], "handoff_operation_id": operation_id,
            "to_route": account["to_route"], "runtime_id": None,
            "execution_runtime": "absent"}
        return account

    def observe(self, stage):
        account = self.account(stage)
        if account is None:
            return None
        document = dict(account["document"])
        row = account.get("runtime")
        if document["state"] == "completed" and not account.get("model_free") and row is not None and (
                row["execution_runtime"] != "destroyed" or row["cleanup"] not in ("complete", "retained")):
            document["state"], document["completion"] = "answered", None
        from baton_v12.integration.queue import target_of
        _, _, target_id = _bound(self.deployment, stage)
        target = target_of(self.deployment.integration, target_id)
        block = (target or {}).get("blocked_account")
        if target and target["state"] == "blocked" and block and block["attempt_id"] == stage["attempt_id"]:
            document["target_hold"] = dict(canonical_target_id=target_id, state="blocked", **block)
        return document

    def managed_account(self, stage, row):
        from baton_v12.job_manager.integration_capacity import integration_capacity_of

        deployment, attempt = self.deployment, stage["attempt_id"]
        result_id = "integration:" + attempt
        held = reconciliation.managed_publication_view(deployment.integration, result_id)
        worker, work_id, target_id = _bound(deployment, stage)
        fixed = row["assignment"]
        claims = claimed_offers_for(deployment.control, attempt)
        if fixed is None or len(claims) != 1 or claims[0]["offer_id"] != stage["offer_id"] or fixed["participant"] != worker["participant"] or fixed["work_ref"] != {"authority_uuid": deployment.given["authority_uuid"], "work_id": work_id} or held["canonical_target_id"] != target_id:
            _refuse("the managed integration observation has no exact parent claim and target")
        document = {"schema": INTEGRATION_OBSERVATION_SCHEMA, **{name: stage[name] for name in ("stage_id", "episode", "attempt_id", "offer_id")},
                    "assignment": fixed, "state": "unstarted" if row["runtime_id"] is None else "pending", "completion": None}
        account = {"document": document, "runtime": row, "committed": False}
        from baton_v12.integration.queue import entries_of
        entry = next((one for one in entries_of(deployment.integration, target_id) if one["entry_id"] == "managed-entry:" + attempt), None)
        if entry is not None and entry["state"] == "held":
            document["state"] = "held"
            return account
        if held["state"] == "published":
            # 06L: a managed result whose judging is given up is held, and says why.
            given_up = judgment_given_up(deployment.given, deployment.control, result_id, deployment.jobs)
            if given_up is not None:
                document["state"], document["judgment_failed"] = "held", JUDGMENT_FAILED % given_up
                return account
        operations = deployment._integration_operations
        if isinstance(operations, _PerJobIntegration):
            operations = operations._serving(stage)
        exchanged = operations._worker.observed_exchange(stage)
        if exchanged is not None and exchanged.get("terminal") is not None:
            document["state"] = "answered" if exchanged["terminal"]["ending"] == "answered" else "held"
        if held["state"] != "imported":
            return account
        reconciliation.managed_import_account(deployment.integration, deployment.authority, managed_result_id=result_id, entry_id=held["entry_id"])
        publication = reconciliation.publication_of(deployment.integration, result_id, "apply")
        capacity = integration_capacity_of(deployment.jobs, result_id)
        if row["execution_runtime"] != "destroyed" or row["cleanup"] not in ("complete", "retained") or any(one["state"] != "ended" or one["outcome"] != "succeeded" for one in capacity["members"]):
            _refuse("the managed completion has not settled both actual executions")
        document["state"] = "answered"
        if capacity["root"]["lifecycle"] == "open":
            return account
        operation_id = "managed-integration-handoff:" + attempt
        passed = deployment.authority.operation_result(operation_id)
        discharged = gate_discharge_of(deployment.control, attempt)
        if passed is None or discharged is None:
            return account
        if passed != {"assignment": fixed, "fence_operation_id": "managed-apply-fence:" + attempt,
                      "from_route": claims[0]["work_route"], "to_route": worker["review_route"],
                      "phase": "block", "gate": "runtime-quiescence:" + str(fixed["generation"])}:
            _refuse("the managed parent handoff differs from its fixed assignment and route")
        receipt = reconciliation._integration_receipt(deployment.authority, held)
        document["state"] = "completed"
        document["completion"] = {"proposal_id": held["derived_proposal_id"], "source_proposal_id": held["source_proposal_id"],
                                  "result_id": result_id, "managed_result_id": result_id, "integration_receipt_id": receipt["receipt_id"],
                                  "entry_id": held["entry_id"], "lease_id": publication["lease_id"], "fence": publication["fence"],
                                  "handoff_operation_id": operation_id, "to_route": worker["review_route"],
                                  "runtime_id": row["runtime_id"], "execution_runtime": "destroyed"}
        account["committed"] = True
        return account

    def finish(self, stage):
        account = self.account(stage)
        if account is None or not account["committed"]:
            _refuse("terminal integration handoff requires owned committed integration and lease release", category="refused", code="precondition")
        if account["document"]["state"] == "completed":
            if not account.get("model_free"):
                self._retire_direct(stage)
            return self.account(stage)["document"]
        # W133129 review 2026-09-10T21:10:42Z [P1]: THE SECOND HALF OF THE SAME
        # MISMATCH. `QUIESCENT_STATES` is exactly `quiescent`/`destroyed` -- the
        # two words a container that RAN and stopped earns -- while the
        # model-free account proves the opposite fact, that no runtime ever ran.
        # So even a `not-started` row could not pass here, and a branch with no
        # row at all certainly could not. The direct branch's requirement is
        # unchanged; the reconciled one is not skipped but answered by its own
        # proof, which `_reconciled_account` has already established: the
        # coordinator's released grant on the exact fence, and the absence of
        # any runtime under this attempt's identity.
        if not account.get("model_free") and \
                account["runtime"]["execution_runtime"] \
                not in runtime.QUIESCENT_STATES:
            _refuse("terminal integration handoff requires proved worker exclusion", category="refused", code="precondition")
        _authority_read("integration terminal pass", lambda: self.deployment.sessions["integrator"].pass_work({
            "expect": account["document"]["assignment"], "operation_id": account["operation_id"],
            "to_route": account["to_route"], "comment": "Accepted integration completed after worker exclusion."}))
        observed = self.account(stage)["document"]
        if observed["state"] != "completed":
            _refuse("terminal integration pass has no committed readback", category="refused", code="precondition")
        if not account.get("model_free"):
            self._retire_direct(stage)
        return self.account(stage)["document"]


def _held_producer_sessions(deployment):
    """A LOOKUP over the producer sessions this deployment ALREADY holds.

    W385695 / REC-9. `_minted` mints one raw participant-bound session per
    configured implementation worker -- the same sessions the per-producer
    `Publication` seams are composed over -- and keeps them on
    `deployment.sessions` under `publisher` (one producer) or
    `publisher:<participant>` (several). This answers the one a prior
    assignment's ending needs, by the participant the Authority reports as
    the live handler, and `None` for anybody else.

    IT MINTS NOTHING. A participant this deployment does not serve as a
    producer has no session here, and inventing one would be the arbitrary
    session factory REC-9's contract rules out.
    """
    def held(participant):
        sessions = deployment.sessions or {}
        for name, session in sessions.items():
            if name != "publisher" \
                    and not name.startswith(PUBLISHER_PREFIX):
                continue
            if getattr(session, "participant", None) == participant:
                return session
        return None

    return held


def _sole_producer(given):
    """The one implementation participant, where there is exactly one."""
    producers = sorted({one["deployment"]["participant"]
                        for one in _producers(given, ("implementation", "design"))})
    return producers[0]


class _PerJobPublication:
    """The publication seam a multi-producer pool cannot choose for a caller.

    W119403. `Publication` publishes ONE producer's candidate under that
    producer's own session. With several producers configured, which one
    publishes is a per-Job fact, and this cut owns the pool rather than the
    binding -- so the seam refuses with a sentence naming the cut that answers
    it instead of quietly picking the first.
    """

    def _refuse_selection(self, *arguments, **operands):
        _refuse("this deployment configures several implementation workers "
                "and publication is one producer's act; selecting among them "
                "is the per-Job binding cut's, not this pool's",
                category="refused", code="precondition")

    publish = _refuse_selection
    published_of = _refuse_selection


class Unattributed(str):
    """05S round 4 (T2): why a never-started judgment's reservation stays
    held when retained dispatches could not be identified: the reservation's
    OWN cause (this text: no identified dispatch composes it), carrying
    `unattributed`, EVERY such dispatch as {"place", "cause"}. None of them is
    said to be this attempt's -- that is what could not be read -- and none
    is dropped: the recovery journals the list beside the cause
    (`temp_space_ledger.unstarted_refused`) and status prints all of it."""

    def __new__(cls, why, unattributed):
        held = super().__new__(cls, why)
        held.unattributed = [dict(one) for one in unattributed]
        return held


class StageDeployment:
    """Everything the three compositions above share, resolved once.

    IT HOLDS OPERANDS AND NOT DECISIONS. Which line, which profile, which
    retention policy, which Authority sessions -- each is one configured or
    durably derived fact, and every act performed with them belongs to an
    accepted operation.
    """

    def __init__(self, given, *, control, jobs, authority, integration,
                 profile, sessions, verdict=None, engine_run=None,
                 credential_provider=None, clock=None, private_verifier=None):
        self.given = given
        self.private_verifier = private_verifier
        # W103068: THE TWO CAPABILITIES AN INTEGRATION RUNTIME PORT IS
        # CONSTRUCTED WITH, retained because the port cannot be constructed
        # until a review has been accepted and this composition is the only
        # thing that will still be holding them then. They are the SAME objects
        # this composition was handed; nothing is defaulted or rebuilt.
        self._engine_run = engine_run
        self._credential_provider = credential_provider
        # AND THE COMPOSED INTEGRATION CAPACITY, attached after the workers are
        # built because the operations object does not exist yet here.
        self._integration_operations = None
        self.judges = {}
        self.judgment_clock = clock
        self.judgment_providers = {}
        self.control = control
        self.jobs = jobs
        self.authority = authority
        self.integration = integration
        self.profile = profile
        self.sessions = sessions
        # W119403: ONE PUBLICATION SEAM PER PRODUCER. `Authority.publish`
        # takes the producer's live assignment, so the seam belongs to the
        # participant whose worker produced the candidate. With one producer
        # this is the single seam it has always been; with several, choosing
        # among them is the per-Job binding cut's and this refuses instead.
        self.publications = {
            who[len(PUBLISHER_PREFIX):] if who.startswith(PUBLISHER_PREFIX)
            else _sole_producer(given): Publication(control, session)
            for who, session in (sessions or {}).items()
            if who == "publisher" or who.startswith(PUBLISHER_PREFIX)}
        self.publication = (list(self.publications.values())[0]
                            if len(self.publications) == 1
                            else _PerJobPublication())
        self.integration_profile = integration_from(given)
        self.verdict = verdict or _no_verdict
        self.retention_disposition = given["retention_disposition"]
        self.retention_policy_digest = given["retention_policy_digest"]
        # ABSENT IS `open`, so a deployment that says nothing means what every
        # deployment has always meant.
        self.correction_policy = given.get("correction_policy", "open")
        # Job 054: THE CONFIGURED CORRECTION-ROUND ALLOWANCE of every Run this
        # deployment serves that was admitted under no control profile.
        # ABSENT IS `job_control.DEFAULT_CORRECTION_ROUNDS`.
        self.correction_rounds = given.get("correction_rounds")
        self.integration_root = os.path.join(given["state_root"],
                                             INTEGRATION_HOME)
        # THE NOMINAL GROUP, NOT ITS INTEGER. W103083 review
        # 2026-09-08T04:06:54Z [P1]: this held `.gid`, and the public delivery
        # readers and admission both require the `WorkspaceGroup` the manager
        # answers -- an integer is the identifier of a group, not the proof
        # that this manager configured it. No consumer in this five-path scope
        # needs the integer; one that did would take `.gid` at its own call.
        # NO CAPACITY, NO WORKSPACE GROUP -- and none is inferred.
        # W183883, OWNER-FRESH-INSTALL-20260916.md: the group is provisioned by
        # `worker_preflight`, which an instance configuring no worker never
        # runs, and it is needed only to allocate an EXECUTION workspace. An
        # instance that serves no stage allocates none. Asking for one here
        # would make a fresh installation refuse to start over a grant nothing
        # was going to use; inferring one is what `configured_workspace_group`
        # itself refuses to do, and this does not do it either.
        self.workspace_group = (None if _serves_nothing(given)
                                else configured_workspace_group(control))
        # W119403: ROLE TO WORKERS, NOT ROLE TO WORKER. The seam the next cut
        # selects an eligible worker on; `sole_worker` is what the consumers
        # that genuinely need one producer today ask instead.
        self._roles = {}
        for one in given["workers"]:
            self._roles.setdefault(one["role"], []).append(one)
        # THE PRODUCER PARTICIPANT TO ITS OWN PUBLISHER SESSION. With one
        # producer that is the single `publisher` session this deployment has
        # always minted, under its own participant's name.
        self.publishers = {who[len(PUBLISHER_PREFIX):]: session
                           for who, session in (sessions or {}).items()
                           if who.startswith(PUBLISHER_PREFIX)}
        producers = sorted({one["deployment"]["participant"]
                            for one in _producers(given, ("implementation", "design"))})
        if len(producers) == 1 and "publisher" in (sessions or {}):
            self.publishers[producers[0]] = sessions["publisher"]

    def binding_for(self, job_id):
        """This Job's own binding, or a refusal naming the Job.

        W119405. An unknown Job is refused HERE, before anything durable is
        prepared for it -- a deployment that materialized a line for a Job it
        cannot bind would have created a checkout nobody can account for.

        THE ONE-JOB DOCUMENT BINDS EVERY JOB IT IS ASKED ABOUT, which is what
        it has always done: it names one Work, one base and one target, and it
        was written for the one Job that submits against them.
        """
        held = self.given["job_bindings"]
        if len(held) == 1 and held[0]["job_id"] is None:
            return held[0]
        for one in held:
            if one["job_id"] == job_id:
                return one
        from baton_v12.job_manager import creation, run_replacement
        for reserved in run_replacement.reservations(self.jobs._connection):
            if reserved['job_id'] != job_id:
                continue
            if run_replacement.receipt(self.jobs, reserved['operation_id'], run_replacement.BIND) is None:
                _refuse('replacement has no elected binding')
            project = creation.project_binding_of(self.jobs, job_id)
            if project is None:
                _refuse('replacement admission is incomplete')
            prior = self.binding_for(reserved['predecessor'])
            # 02X: a terminal predecessor may name a REMOVED producer. Only a
            # project-pool replacement re-anchors (SCH-3a selects freely); a
            # pinned producer is never substituted silently.
            producers = sorted(one["worker_id"] for one in _producers(self.given))
            if prior["source_worker_id"] not in producers:
                if not creation.project_pool_of(self.jobs, job_id):
                    _refuse(f"replacement Run for Job {job_id}: its predecessor's pinned producer "
                            f"{prior['source_worker_id']!r} is no longer configured", category="refused", code="precondition")
                if not producers:
                    _refuse("replacement has no configured implementation worker", category="refused", code="precondition")
                prior = dict(prior, source_worker_id=producers[0])
            return dict(prior, job_id=job_id, work_selection=project,
                        project_source=reserved['source'], project_pool=creation.project_pool_of(self.jobs, job_id),
                        line_declared_base=reserved['source']['revision'])
        _refuse(f"this deployment binds no Job {job_id!r}; a source, a base, a "
                f"Work and a target are facts about a Job, and one it cannot "
                f"bind is one it cannot serve", category="refused",
                code="precondition")

    def works_for(self, job_id):
        """The implementation and review Work this Job is bound to."""
        binding = self.binding_for(job_id)
        return binding["job_work_id"], binding["review_work_id"]

    def target_for(self, job_id):
        """The canonical target this Job's integration acts on."""
        return self.binding_for(job_id)["canonical_target_id"]

    def source_for(self, job_id):
        """The nominated source this Job's line is materialized from.

        New admissions retain a project source independent of worker capacity.
        Legacy Jobs keep the worker-derived source they originally selected.
        """
        from baton_v12.job_manager import creation
        binding = self.binding_for(job_id)
        source = creation.project_source_of(self.jobs, job_id)
        if creation.project_pool_of(self.jobs, job_id) != binding.get("project_pool", False):
            _refuse("workspace execution selection differs from retained Job admission")
        if source != binding.get("project_source"):
            _refuse("workspace project source differs from retained Job admission")
        if source is not None:
            return source_boundary.nominate_source(source["source"])
        for one in self.given["workers"]:
            if one["worker_id"] == binding["source_worker_id"]:
                return one["deployment"]["source_nomination"]
        _refuse(f"Job {job_id!r} binds its source to worker "
                f"{binding['source_worker_id']!r}, which this deployment does "
                f"not configure", category="refused", code="precondition")

    def line_for(self, job_id):
        """THIS JOB'S persistent line, created or recovered.

        W119405. `line()` reached one global source, base and Work, so a second
        submitted Job could only ever share the first one's checkout. Here the
        source, the base and the Work are the JOB'S OWN, and `create_line`'s
        identity is derived from `(authority, work)` -- so distinct Works give
        distinct lines, and every tick and every incarnation reaches the same
        one for the same Job with no manual choice anywhere.
        """
        binding = self.binding_for(job_id)
        from baton_v12.job_manager import creation, run_replacement
        scope = creation.run_scope_of(self.jobs, job_id)
        retained = None
        source = self.source_for(job_id)
        base = binding["line_declared_base"]
        if scope is not None:
            reserved = next(one for one in run_replacement.reservations(self.jobs._connection) if one['job_id'] == job_id)
            retained = reserved['retained']
            if retained is not None:
                from baton_v12.job_manager import job_control, episodes, submission
                ancestors = job_control.run_lineage_in(self.jobs._connection, job_id)[1:]
                # 084B2d: the lineage's PRODUCERS by their frozen records, never their keys' spelling.
                producers = {episode['attempt_id'] for prior in ancestors for stage in submission.stages_of(self.jobs, prior)
                             if stage_roles.is_producer(scheduler.stage_record(self.jobs, dict(stage, job_id=prior)))
                             for episode in episodes.episodes_of(self.jobs, stage['stage_id'])}
                if retained['producing_attempt'] not in producers:
                    _refuse('retained input producer is outside the replacement lineage')
                from baton_v12.worker_manager import attempts
                original = attempts.assignment_of(self.control, retained['producing_attempt'])
                writer = review_cycles.writer_for_attempt(self.control, attempt_id=retained['producing_attempt'], generation=original['generation'])
                if writer is None or writer['state'] != 'revoked':
                    _refuse('retained replacement input requires its exact released producer')
                prior_line = review_cycles.line_of(self.control, writer['line_id'])
                if prior_line['work_id'] != binding['job_work_id'] or prior_line['authority_uuid'] != self.given['authority_uuid']:
                    _refuse('retained replacement input belongs to another Job')
                if prior_line['declared_base'] != reserved['original_review_base']:
                    _refuse('retained input changed its original review base')
                review_cycles._validate_line_object(prior_line)
                if not checkpoint_profiles.baton_made(prior_line['line_path']):
                    # 06O item 1: a kept checkpoint on a line made before Baton
                    # captured each turn is never carried. The fix is a fresh
                    # replacement, which `job replace-run` now makes for such a
                    # Run: it starts from the Job's original base.
                    _refuse(f"the kept checkpoint of Run {job_id} is on a line made before Baton captured each "
                            f"turn, so it is never carried forward; cancel the Run with `job cancel "
                            f"{binding['job_work_id']} --run {job_id} --instance <instance.json> --reason <reason>`, "
                            f"then run `job replace-run {binding['job_work_id']} --instance <instance.json> "
                            f"--expect-run {job_id} --request-id <new-uuid> --reason <reason>`, which starts the "
                            f"new Run fresh from the Job's original base", category="refused", code="precondition")
                # 03I: the retained input is the predecessor line's frozen
                # checkpoint, not its mutable HEAD. A released producer may
                # leave unverified commits past that checkpoint (an `unable`
                # ending); they stay on the predecessor line, and the new line
                # materializes the exact checkpoint commit. What must hold is
                # that the checkpoint replace-run recorded is still current and
                # its reference still names the same head and tree.
                current = prior_line['current_checkpoint_id']
                checkpoint = None if current is None else review_cycles.checkpoint_of(self.control, current)
                evidence = None if checkpoint is None else checkpoint['evidence']
                if checkpoint is None or checkpoint['state'] != 'frozen' or evidence is None \
                        or (evidence['head'], evidence['tree']) != (retained['head'], retained['tree']):
                    _refuse(f"retained replacement input is no longer the predecessor line's current frozen checkpoint, "
                            f"so a retry of Run {job_id} cannot help; cancel it with `job cancel {binding['job_work_id']} "
                            f"--run {job_id} --instance <instance.json> --reason <reason>`, then run `job replace-run "
                            f"{binding['job_work_id']} --instance <instance.json> --expect-run {job_id} --request-id <new-uuid> "
                            f"--reason <reason>`, which carries the line's current checkpoint forward",
                            category="refused", code="precondition")
                try:
                    self.profile.validate(prior_line['line_path'], evidence)
                except checkpoint_profiles.ProfileRefusal as refused:
                    phase = next(one['key'] for one in stage_roles.job_stages(self.jobs, job_id) if stage_roles.is_producer(one))
                    _refuse(f"retained replacement input checkpoint no longer verifies ({refused}); once its reference "
                            f"is restored, retry with `run start-phase {job_id} --instance <instance.json> "
                            f"--phase {phase} --request-id <new-uuid> --body <answer>`")
                source = source_boundary.nominate_source(review_cycles.line_git(prior_line['line_path']))
                base = reserved['original_review_base']
        created = review_cycles.create_line(
            self.control, source=source, declared_base=base,
            profile=self.profile, authority_uuid=self.given["authority_uuid"],
            work_id=binding["job_work_id"], run_id=scope, retained_input=retained)
        return review_cycles.line_of(self.control, created["line_id"])

    def worker_for(self, stage):
        """The worker the SCHEDULER allocated to this stage's attempt.

        W119405, and the FINDING says it in as many words: actual allocation
        evidence selects a worker and list order is never a binding. The
        allocation is the manager's own durable record of which worker holds
        this attempt, so a composition that picked the first configured worker
        of a role would be answering with its own configuration order instead.
        """
        held = allocation_of(self.jobs, stage["attempt_id"])
        if held is None:
            _refuse(f"stage {stage.get('stage_id')!r} has no recorded worker "
                    f"allocation; which worker serves an attempt is the "
                    f"scheduler's record and not this composition's order",
                    category="refused", code="precondition")
        for one in self.given["workers"]:
            if one["worker_id"] == held["worker_id"]:
                return one
        _refuse(f"stage {stage.get('stage_id')!r} is allocated to worker "
                f"{held['worker_id']!r}, which this deployment does not "
                f"configure", category="refused", code="precondition")

    def publication_for(self, participant):
        """The publication seam belonging to THIS producer.

        W119405 review 2026-09-09T18:35Z [P1]: the ending passed
        `self.publication`, which under several producers is the seam that
        refuses -- so a second Job could not reach its ending at all. The
        producer is the ending attempt's own assignment participant, and
        `Authority.publish` takes that producer's live assignment, so this is
        the one session that could act for it.
        """
        held = self.publications.get(participant)
        if held is None:
            _refuse(f"this deployment composes no publication seam for "
                    f"{participant!r}, which is the participant this ending's "
                    f"attempt was assigned to", category="refused",
                    code="capability")
        return held

    def handoff_for(self, participant, job_id):
        """The W385331 native handoff seam belonging to THIS participant.

        TWO DIRECTIONS, TWO SESSIONS, AND THE SESSION IS THE AUTHORIZATION.
        A request is carried out under the requesting assignment, so the only
        session that could commit one is the producer's -- which this
        deployment already minted as that producer's publisher. A reply is
        authorized by the configured `answer-handoff` capability in the
        requested Work's own effective scope, and the answering reviewer is
        not a publisher, so its session is minted here from the ONE Authority
        this deployment opened.

        MINTING IS NOT GRANTING. `Authority.session` binds a handle to one
        participant and confers nothing: whether that participant may answer
        is `_require_capability`'s decision in the Work's own scope, taken
        inside the transition. A deployment that minted a session for an
        ungranted reviewer still cannot answer anything.
        """
        session = self.publishers.get(participant)
        if session is None:
            session = _authority_read(
                f"this deployment's handoff participant {participant!r} is "
                f"not one this Authority mints a session for",
                lambda: self.authority.session(participant))
        return native_handoffs.HandoffPort(self.control, session,
                                           job_id=job_id)

    def workers_for(self, role):
        """Every worker this deployment configured for a role, in order.

        THE SEAM, and it never reduces a role to a singleton. A caller that
        needs to choose among them chooses; a caller that cannot yet says so
        through `sole_worker`.
        """
        return list(self._roles.get(role, ()))

    def sole_worker(self, role):
        """The one worker for a role, or a refusal naming what is missing.

        WHAT THIS REFUSAL IS FOR. Under the multi-worker variant a source, a
        task, a line or a target is a PER-JOB fact, and choosing the first
        configured producer would be this cut inventing the binding the next
        one owns. So the question is refused where it is asked, with a sentence
        that says which cut answers it.
        """
        held = self.workers_for(role)
        if len(held) != 1:
            _refuse(f"this deployment configures {len(held)} {role} workers "
                    f"and this question is about one; selecting among several "
                    f"is the per-Job binding cut's, not this pool's",
                    category="refused", code="precondition")
        return held[0]

    def generation_of(self, attempt_id):
        """This attempt's assignment generation, from its own owner."""
        return assignment_of(self.control, attempt_id)["generation"]

    def line(self):
        """THE ONE PERSISTENT LINE for this deployment's Authority and Work.

        `create_line` is create-or-recover by an identity derived from exactly
        that pair, so every tick and every incarnation reaches the same line
        and no second checkout is ever made. Read back through `line_of`
        because what the callers need is the line's state NOW rather than what
        it was when it was created.
        """
        held = self.given["job_bindings"]
        if len(held) != 1:
            _refuse(f"this deployment binds {len(held)} Jobs and this question "
                    f"is about one line; a line belongs to a Job, so its Job "
                    f"is named", category="refused", code="precondition")
        return self.line_for(held[0]["job_id"])

    # -- W133129: the reconciled import's own configured operands ----------

    def _place(self, name):
        """One configured directory, as the closed place W133117 nominates.

        THE DEVICE AND INODE ARE READ HERE AND PROVED THERE. `reconciliation`
        stats what it is handed and refuses replaced or misidentified storage;
        what this composes is the nomination, from a path the deployment
        configured rather than one derived from an opaque identity.
        """
        import os as _os

        configured = self.given.get(name)
        if configured is None:
            _refuse(f"this deployment configures no {name!r}; a reconciled "
                    f"integration composes a result in the integration role's "
                    f"own storage and imports it into the dedicated target, "
                    f"and both are deployment wiring",
                    category="refused", code="capability")
        _text(configured, f"the configured {name}")
        try:
            held = _os.stat(configured)
        except OSError as failure:
            _refuse(f"the configured {name} {configured!r} cannot be stat-ed "
                    f"({type(failure).__name__})",
                    category="refused", code="capability")
        return {"path": configured, "device": held.st_dev,
                "inode": held.st_ino}

    @property
    def integration_object_runner(self):
        """The read-only Git object runner `integration_bundle` requires.

        THAT MODULE NAMES THE CONTRACT AND SAYS WHOSE IT IS: `runner(argv, *,
        directory) -> {"returncode", "stdout", "stderr"}` over BYTES, with the
        descriptor valid for the call only, and "what this module cannot do is
        audit an injected runner: the contract above is what a deployment
        supplies". This assembly is that deployment, so it supplies one -- the
        same production shape it already owns for the checkpoint profile, in the
        second closed shape the bundle reader requires.

        THE DIRECTORY IS A DESCRIPTOR AND NOT A PATH, which is the whole reason
        the contract is separate: the caller has already opened the repository
        and hands this the open handle, so nothing here re-resolves a path that
        could have been replaced between the open and the read. It is passed
        through to the child rather than retained.
        """

        def runner(argv, *, directory):
            # 07C: host_git spawns it, pinned to the descriptor's own `.git`
            # directory (a worktree repository); anything else is refused.
            from baton_v12 import host_git
            try:
                answer = host_git.run_at(argv, directory, capture_output=True, timeout=GIT_SECONDS)
            except host_git.Refused as refused:
                return {"returncode": 128, "stdout": b"", "stderr": str(refused).encode()}
            return {"returncode": answer.returncode,
                    "stdout": answer.stdout, "stderr": answer.stderr}

        return runner

    def integration_instructions(self):
        """The integrator's configured instruction bytes, read and PROVED.

        W103068: `IntegrationRuntimePort` seals these into the bundle it
        composes, and until now no accepted configuration said where they are.
        The integration profile has always pinned their DIGEST -- that is what
        `integration_bundle` and the coordinator's own profile compare against
        -- so this member names the file and the pin is what makes reading it
        safe: bytes that do not digest to the configured pin are refused before
        any container is started, rather than producing a bundle that could
        never match the profile it was sealed under.

        IT IS NOT THE WORKER'S TASK DOCUMENT. The integration worker's task
        document is the JOB's task -- the same document its producer and
        reviewer are configured with -- and its digest is the input manifest's
        business. The integrator's instructions are a different artifact about a
        different act, so they are configured separately instead of being
        recovered from a member that means something else.
        """
        configured = self.given.get("integration_instructions")
        if configured is None:
            _refuse("this deployment configures no integration_instructions; "
                    "the integrator's instruction bytes are sealed into the "
                    "bundle it runs and where they live is deployment wiring",
                    category="refused", code="capability")
        _text(configured, "the configured integration instructions")
        _path(configured, "the configured integration instructions")
        try:
            with open(configured, "rb") as reading:
                held = reading.read(MAX_CONFIG_BYTES + 1)
        except OSError as failure:
            _refuse(f"the configured integration instructions {configured!r} "
                    f"cannot be read ({type(failure).__name__})",
                    category="refused", code="capability")
        if len(held) > MAX_CONFIG_BYTES:
            _refuse(f"the integrator's instructions are at most "
                    f"{MAX_CONFIG_BYTES} bytes", code="limit")
        if not held:
            _refuse("the integrator's instruction bytes are a non-empty byte "
                    "string this deployment configured",
                    category="refused", code="capability")
        return held

    def integration_home(self, name):
        """One of this deployment's integration homes, made once."""
        import os as _os

        place = _os.path.join(self.given["state_root"], name)
        _os.makedirs(place, exist_ok=True)
        return place

    def integration_operations_for(self, job_id):
        """The composed integration worker's operations for one Job.

        ONE CAPACITY, ONE OPERAND SET PER JOB. `_integration_operations`
        answers a single object under one binding and a `_PerJobIntegration`
        under several; both are the same worker, and what differs is the held
        operands. This selects among them exactly as the provider does, so the
        port a Job's integration is started by is composed over that Job's own
        configured Work, input, profile and policy.
        """
        held = self._integration_operations
        if held is None:
            _refuse("this deployment has composed no integration worker "
                    "operations; an integration runtime port is constructed "
                    "over the capacity that serves the stage",
                    category="refused", code="precondition")
        selected = getattr(held, "held", None)
        if type(selected) is dict:
            if job_id not in selected:
                _refuse(f"this deployment composes integration operands for "
                        f"{sorted(selected)} and this stage names Job "
                        f"{job_id!r}", category="refused", code="precondition")
            return selected[job_id]
        return held

    def activate_targets(self):
        """Adopt every canonical target this deployment configures.

        W103068: THE SECOND OPERATOR STEP THE PRODUCTION COMPOSITION DID NOT
        PERFORM. `enqueue` refuses an entry whose target "is not activated; an
        entry belongs to a configured target", and nothing in the public factory
        ever activated one -- the accepted component fixture called
        `activate_target` by hand before every integration. A deployment that
        configures a target and cannot adopt it is a deployment whose ordinary
        integration refuses `policy/denied` on its first entry.

        IT IS THE DOCUMENT'S OWN KEY AND A DERIVED DESCRIPTION. `activate_target`
        makes an exact repeat one act -- the operation identity carries the
        document's digest -- so this composes the same document from the same
        configuration on every restart and replays instead of colliding. The key
        is the configured `canonical_target_id` and is never derived from a
        line, a proposal or a revision, which is that function's own rule.

        THE DESCRIPTION IS NOT CAPACITY, AND W202663 D4 IS WHAT THAT COST.
        This composed `at pool generation {n}` into the description, and
        `activate_target` compares the WHOLE document digest for an existing
        key -- so adding a worker to a configured deployment advanced the pool
        generation, re-described a live target, and the start refused
        "target ... is already activated under another configuration; a live
        target's identity is not re-described". Two correct rules that could
        not both be satisfied: a changed pool is a new generation, and a live
        target is not re-described. Owner ruling 2026-09-19T02:44:19Z
        authorizes decoupling the stable identity from the mutable capacity.

        A NEW TARGET GETS A DESCRIPTION THAT CANNOT MOVE. It names the
        deployment whose configuration adopted it and nothing that changes when
        capacity does.

        AN EXISTING TARGET IS ADOPTED AS IT STANDS, and that is the half a
        naive fix gets wrong: simply dropping the generation and presenting the
        new document for an old key re-describes it just as surely, and refuses
        for the same reason. Review208415 called that out before it was
        written. So the stored document is read back through the public reader
        and presented unchanged, which takes `activate_target`'s exact-replay
        path -- a legacy generation-bearing descriptor keeps working, its
        identity, fence, queue and history are untouched, and nothing rewrites
        a durable row.

        THE REFUSAL INVARIANT IS NOT WEAKENED. `activate_target` still refuses
        a genuinely different document for a live key; what changed is that
        this caller no longer manufactures a difference out of capacity. A
        target this deployment does not configure is still never adopted, and
        the key is still the configured `canonical_target_id`, never derived
        from a line, a proposal or a revision.
        """
        from baton_v12.integration import (TARGET_SCHEMA, activate_target,
                                           target_of)

        for target_id in sorted({one["canonical_target_id"] for one in
                                 self.given["job_bindings"]}):
            held = target_of(self.integration, target_id)
            if held is not None:
                # ITS OWN STORED DOCUMENT, replayed. Not a reconstruction of
                # what this deployment would compose today.
                activate_target(self.integration, dict(held["document"]))
                continue
            activate_target(self.integration, {
                "schema": TARGET_SCHEMA, "canonical_target_id": target_id,
                "description": f"configured by stage-execution deployment "
                               f"{self.given['authority_uuid']}"})

    def judgment_executions(self, job_id):
        """This Job's three configured derived-result judgment executions.

        W103068. ABSENCE IS AN ANSWER AND IT IS NOT A POSITIVE ONE: a Job whose
        derived branch has no configured consumer has no way to obtain
        independent judgments of the merged candidate, so this says so and the
        caller leaves the result PUBLISHED. It never invents an execution, and
        it never lets a successful merge stand in for a judgment.
        """
        configured = self.given.get("result_judgment_workers")
        if configured is None or job_id not in configured:
            return None
        return configured[job_id]

    def judge_managed_result(self, result_id, repository):
        return self.judge_result(result_id, _managed_repository=repository)

    def judge_result(self, result_id, *, _managed_repository=None):
        """Dispatch and adopt real judgments before current-policy receipts."""
        subject = self.judgment_subject(result_id, managed=_managed_repository is not None)
        configured = self.judgment_executions(subject["job_id"])
        if configured is None:
            return None
        subject["policy_generation"] = self.authority.policy_generation()
        home = os.path.join(self.given["state_root"], "result-judgments", digest(result_id)[7:])
        os.makedirs(home, exist_ok=True)
        document = json.dumps(subject, sort_keys=True, separators=(",", ":")).encode()
        dispatch = os.path.join(home, "subject.json")
        # The first dispatch pins policy. Drift cannot silently start a new
        # set of judges or reuse their reports under a newer generation.
        try:
            descriptor = os.open(dispatch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o444)
        except FileExistsError:
            descriptor = os.open(dispatch, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    _refuse("the retained judgment dispatch is not a regular file")
                changed = os.read(descriptor, len(document) + 1) != document
            finally:
                os.close(descriptor)
            if changed:
                # 06L (owner 2026-12-17): A CHANGED DISPATCH STARTS NO JUDGE AND
                # ADOPTS NO REPORT, BUT IT DOES NOT LEAVE A STARTED JUDGE BEHIND.
                # Every judge the retained dispatch started is driven by its own
                # execution first (a stopped one settled, never commanded again),
                # so one that stopped without a valid success is given up through
                # the one funnel (`judgment_given_up` reads the retained dispatch).
                self._drive_started_judges(result_id, configured, dispatch, os.path.join(home, "source"))
                _refuse("the derived judgment dispatch changed, including its policy generation",
                        category="refused", code="precondition")
        else:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(document)
                stream.flush()
                os.fsync(stream.fileno())
        source = os.path.join(home, "source")
        origin = (_managed_repository if _managed_repository is not None
                  else reconciliation.result_of(self.integration, result_id)["workspace"]["path"])
        pending = os.path.join(home, "source-preparing")

        def owned(repository):
            # Check ownership before fetch/checkout, including on every replay.
            # Gitfiles and shared metadata are not private snapshots.
            metadata = os.path.join(repository, ".git")
            if (not os.path.isdir(repository) or os.path.islink(repository)
                    or not os.path.isdir(metadata) or os.path.islink(metadata)
                    or os.path.lexists(os.path.join(metadata, "commondir"))
                    or os.path.lexists(os.path.join(metadata, "objects", "info", "alternates"))):
                _refuse("the judgment snapshot must be its own directory and repository")
            observed = _git_run(_snapshot_argv(repository, "remote", "get-url", "--all", "origin"))
            if observed["returncode"] != 0 or observed["stdout"].splitlines() != [origin]:
                _refuse("the judgment snapshot belongs to another or ambiguous source")
            clean = _git_run(_snapshot_argv(repository, "status", "--porcelain", "--untracked-files=all"))
            if clean["returncode"] != 0 or clean["stdout"]:
                _refuse("the retained judgment snapshot is not clean")

        preparing = not os.path.lexists(source)
        if not preparing:
            owned(source)
            if os.path.lexists(pending):
                _refuse("the judgment snapshot has ambiguous preparation state")
            # Recover the old path's clone with an unborn HEAD, but never
            # reinterpret an arbitrary HEAD query failure as an empty clone.
            head = _git_run(_snapshot_argv(source, "rev-parse", "--verify", "HEAD"))
            if head["returncode"] != 0:
                symbolic = _git_run(_snapshot_argv(source, "symbolic-ref", "-q", "HEAD"))
                refs = _git_run(_snapshot_argv(source, "show-ref", "--verify", "--quiet", symbolic["stdout"].strip()))
                index = _git_run(_snapshot_argv(source, "ls-files", "--stage"))
                if (symbolic["returncode"] != 0 or not symbolic["stdout"].strip().startswith("refs/heads/")
                        or refs["returncode"] != 1 or index["returncode"] != 0 or index["stdout"]):
                    _refuse("the judgment snapshot HEAD is unresolved and ambiguous")
                preparing = True
                pending = source
        if preparing:
            if not os.path.lexists(pending):
                cloned = _git_run(tuple(clone_vector(origin, pending)))
                if cloned["returncode"] != 0:
                    _refuse("the derived judgment snapshot could not be cloned",
                            category="refused", code="precondition")
            owned(pending)
            imported = _git_run(tuple(git_profile.import_vector(pending, origin, subject["candidate"])))
            if imported["returncode"] != 0:
                _refuse("the derived judgment snapshot could not import its candidate",
                        category="refused", code="precondition")
            try:
                self.profile.materialize(origin, pending, subject["candidate"])
            except checkpoint_profiles.ProfileRefusal as failure:
                _refuse(f"the derived judgment snapshot could not be materialized: {failure}",
                        category="refused", code="precondition")
        repository = pending if preparing else source
        for expression, expected in (("HEAD", subject["candidate"]), ("HEAD^{tree}", subject["tree"])):
            observed = _git_run(_snapshot_argv(repository, "rev-parse", "--verify", expression))
            if observed["returncode"] != 0 or observed["stdout"].strip() != expected:
                _refuse("the retained judgment snapshot is not the derived candidate")
        owned(repository)
        # Publish only the checked snapshot. An interrupted preparation stays
        # distinct from the immutable checkout subsequently consumed by judges.
        if preparing and pending != source:
            os.rename(pending, source)
        answers = {}
        def unsettled(execution):
            return _still_running(attempt_runtime_of(self.control, execution.intent["attempt_id"]), self.control, execution.intent["attempt_id"])

        for kind, one in configured.items():
            execution = self._judge(result_id, kind, one, subject, source)
            try:
                answers[kind] = execution.poll()
            except ContractRefusal:
                if single_worker.judgment_failure(self.control, one["deployment"], execution.subject, execution.intent["attempt_id"], self.jobs) is None:
                    raise                                   # a wait: this judge is asked again
                # 05S round 7: ONE GIVEN-UP JUDGMENT GIVES THE RESULT'S JUDGING
                # UP. No further judge is started. One that already has a
                # runtime is polled to its own settled ending first, so no
                # runtime is left behind with nobody to end it; whoever asked
                # reads `judgment_given_up`, which waits for that too.
                for other, served in configured.items():
                    another = self._judge(result_id, other, served, subject, source)
                    if other != kind and unsettled(another):
                        try:
                            another.poll()
                        except ContractRefusal:
                            pass
                raise
        if any(answer is None for answer in answers.values()):
            _refuse("the derived candidate awaits its configured judges' frozen reports",
                    category="refused", code="precondition")
        if any(answer["verdict"] != "accepted" for answer in answers.values()):
            _refuse("a derived candidate judgment did not accept the result",
                    category="refused", code="precondition")
        if self.authority.policy_generation() != subject["policy_generation"]:
            _refuse("policy changed while the derived candidate was judged",
                    category="refused", code="precondition")
        for kind, answer in answers.items():
            evidence_id = "judgment-" + digest(answer)[7:]
            operands = {"proposal_id": subject["derived_proposal_id"],
                        "operation_id": evidence_id}
            if kind == "verification":
                self.sessions[kind].verify(dict(operands, verification_id=evidence_id, observation="passed"))
            elif kind == "review":
                self.sessions[kind].review(dict(operands, review_id=evidence_id, disposition="accepted"))
            else:
                self.sessions[kind].approve(dict(operands, approval_id=evidence_id, disposition="approved",
                                                 policy_generation=subject["policy_generation"]))
        return answers

    def _drive_started_judges(self, result_id, configured, dispatch, source):
        """06L: poll every judge of the RETAINED dispatch that has a runtime,
        each to its own ending; a refusal is that judge's own (the funnel
        reads its records). A judge that never started is not started."""
        retained = self._dispatched_subject(dispatch)
        if retained is None or retained.get("result_id") != result_id:
            return
        for kind, one in configured.items():
            execution = self._judge(result_id, kind, one, retained, source)
            state = attempt_runtime_of(self.control, execution.intent["attempt_id"])
            if _still_running(state, self.control, execution.intent["attempt_id"]):
                try:
                    execution.poll()
                except ContractRefusal:
                    pass

    def _judge(self, result_id, kind, one, subject, source):
        """ONE configured judge's execution over one dispatched subject,
        composed once per (result, kind) and held for this process.

        05S: ONE COMPOSITION, TWO CALLERS. `judge_result` polls it; the
        temp-space recovery of a never-started judgment (`fenced_judgments`)
        composes THE SAME execution from the retained dispatch after a
        restart, so the attempt identity it derives is the one the first
        dispatch reserved under -- an identity derived from the subject, the
        worker and its configuration, never read from a row."""
        key = (result_id, kind)
        if key not in self.judges:
            self.judges[key] = single_worker.JudgmentExecution(
                one["deployment"], self.control, self.authority,
                self.judgment_providers[one["worker_id"]], worker_id=one["worker_id"],
                subject=dict(subject, kind=kind), source=source, engine_run=self._engine_run, clock=self.judgment_clock,
                # W156162: THE SAME NARROW READER the pooled workers and the
                # integration port are composed with. A derived judgment
                # runs a real container over a real candidate, and it was
                # the one execution in this deployment that received no Job
                # context at all.
                execution_context=single_worker.job_execution_reader(self.jobs),
                # 05U: a judge takes no pool reservation, so its fresh admission and its delivery are gated here.
                admission_gate=account_identities.gate(self.jobs, one["deployment"], worker_id=one["worker_id"],
                                                       role="derived-result judgment"))
        return self.judges[key]

    def judgment_given_up(self, result_id):
        return judgment_given_up(self.given, self.control, result_id, self.jobs)

    # 05S: a retained dispatch document is read whole or not at all.
    _MAX_DISPATCH_BYTES = 16 * 1024 ** 2

    def fenced_judgments(self, wanted):
        """05S (review r5 finding 3): THE JUDGMENT EXECUTIONS AMONG `wanted`
        (attempt ids) THAT NOBODY WILL START AGAIN, recomposed from this
        deployment's own retained dispatches. Answers two maps: {attempt id:
        (execution, reason)} for those it can end, and {attempt id: why} for
        those IT CANNOT RECOMPOSE, so a reservation it must leave held is
        reported with its cause instead of skipped.

        WHY A RECOMPOSITION. A derived judgment has no stage row and no
        scheduler allocation; the only thing that ever drove it is
        `judge_result`, re-entered while its Job's integration stage is
        live. Ending it needs the judge's OWN composition (its participant's
        session, its claimed offer, its configuration): no pool worker can
        describe an attempt it was not claimed against. After a restart that
        composition exists nowhere -- so it is rebuilt here from what the
        first dispatch left on disk (`result-judgments/<result>/subject.json`,
        pinned before any judge was composed) and the configuration, exactly
        as `judge_result` builds it (`_judge`).

        WHO IS OVER, POSITIVELY. Only a dispatch whose judged Job is FENCED
        (cancelled, or past its deadline): the manager drives nothing of a
        fenced Job again, so no poll will start this judge. A Job that is
        still live keeps its judges -- a never-started one of those is about
        to be started by its own poll, and is in neither map. Neither age
        nor a missing runtime decides anything.

        WHAT CANNOT BE RECOMPOSED. The identity covers the judge's worker,
        participant, profile, policy and input, so a judge reconfigured since
        (an upgrade does it) no longer composes the attempt that reserved."""
        from baton_v12.job_manager import cancellation
        wanted = {one for one in wanted if one.startswith("judgment-")}
        found, kept, known = {}, {}, set()
        root = os.path.join(self.given["state_root"], "result-judgments")
        # A dispatch that could not be read, or whose identity could not be
        # derived, names no attempt -- and delays no other (S1). Round 4 (T2):
        # EVERY ONE IS KEPT, its path and its own cause ({"place", "cause"}),
        # AND NONE IS ATTRIBUTED: which attempt it was dispatched for is
        # exactly what could not be read. Each reservation no readable dispatch
        # composes is held with the whole list beside its own cause
        # (`Unattributed`), never with one of them as its own.
        # The directory itself unreadable is the caller's, for every one of them.
        unread = []
        try:
            names = sorted(os.listdir(root)) if wanted else ()
        except FileNotFoundError:
            names = ()
        for name in names:
            home = os.path.join(root, name)
            place = os.path.join(home, "subject.json")
            try:
                subject = self._dispatched_subject(place)
                if subject is None:
                    continue
                if digest(subject["result_id"])[7:] != name:
                    _refuse("it records another result than its directory names", category="integrity", code="schema")
                executions = dict(self.judgment_executions(subject["job_id"]) or {})
            except Exception as failure:                   # noqa: BLE001 -- kept as the cause below
                unread.append({"place": place, "cause": single_worker.failure_cause(failure)})
                continue
            job_id, source = subject["job_id"], os.path.join(home, "source")
            for kind, one in executions.items():
                # 05S round 3 (S1): THE IDENTITY IS DERIVED INSIDE THIS
                # DISPATCH'S OWN ISOLATION. It digests the whole retained
                # subject, so a document `digest` refuses (a floating-point
                # policy generation does it) names no attempt at all: that is
                # this dispatch's cause, kept like one that could not be
                # read, and every other dispatch is still answered on this pass.
                try:
                    attempt_id = "judgment-" + single_worker.judgment_identity(one["deployment"], dict(subject, kind=kind), one["worker_id"])
                except Exception as failure:               # noqa: BLE001 -- kept as the cause below
                    unread.append({"place": place, "cause": f"the attempt identity of its {kind} judgment could not be derived: "
                                                            f"{single_worker.failure_cause(failure)}"})
                    continue
                if attempt_id not in wanted:
                    continue
                known.add(attempt_id)
                try:
                    fence = cancellation.fence_of(self.jobs, job_id)
                    if fence is None:
                        continue
                    if os.path.islink(source) or not os.path.isdir(source):
                        kept[attempt_id] = f"its retained judgment snapshot {source} is gone, so its {kind} judge cannot be recomposed"
                        continue
                    execution = self._judge(subject["result_id"], kind, one, subject, source)
                    if execution.intent["attempt_id"] != attempt_id:
                        _refuse("the judge this process holds for that result is another attempt's", category="refused", code="precondition")
                    ended = "was cancelled" if fence.get("trigger", "operator") == "operator" else "expired"
                    found[attempt_id] = (execution, (
                        f"Job {job_id} {ended} at {fence['requested_at']}, so its derived-result "
                        f"{kind} judgment, which never started, will not be started"))
                except Exception as failure:               # noqa: BLE001 -- this attempt's own cause
                    kept[attempt_id] = f"its {kind} judge could not be recomposed: " + single_worker.failure_cause(failure)
        for attempt_id in wanted - known:
            kept[attempt_id] = (Unattributed(
                f"no retained judgment dispatch that could be identified composes this attempt, and {len(unread)} could not be "
                f"identified, so whether one of them is its own is unknown; each is listed with its own cause and is attributed "
                f"to no attempt", unread) if unread else
                                "no retained judgment dispatch composes this attempt under the current configuration: the judge's "
                                "worker, participant, profile, policy or input changed since it reserved, or its dispatch is gone; it can "
                                "be ended only under the configuration it was dispatched with")
        return found, kept

    def _dispatched_subject(self, place):
        """One retained judgment dispatch (`judge_result` wrote it, 0444,
        before composing any judge): the subject document, or None when there
        is none. One that cannot be read, or is not that document, refuses:
        it is an attempt's own binding, so its loss is reported, not skipped."""
        def unusable(what):
            _refuse(f"it is not a retained judgment dispatch ({what})", category="integrity", code="schema")
        try:
            descriptor = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except (FileNotFoundError, NotADirectoryError):
            return None
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                unusable("not a regular file")
            raw = b""
            while len(raw) <= self._MAX_DISPATCH_BYTES:
                more = os.read(descriptor, 1024 ** 2)
                if not more:
                    break
                raw += more
        finally:
            os.close(descriptor)
        if len(raw) > self._MAX_DISPATCH_BYTES:
            unusable("too large")
        try:
            held = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            held = None
        if type(held) is not dict or type(held.get("job_id")) is not str or type(held.get("result_id")) is not str:
            unusable("no subject document")
        return held

    def judgment_subject(self, result_id, *, managed=False):
        """The exact immutable subject a judgment is dispatched about.

        EVERY MEMBER IS READ FROM THE COORDINATOR'S OWN CUSTODY RECORD, through
        the public reader that re-derives that record's identity and re-proves
        every act it passed through. Nothing here is composed from a caller
        value, and nothing names the producer's ORIGINAL candidate: the subject
        of this judgment is the DERIVED one -- its own proposal, its own content
        and head, and the target revision it was reconciled onto.

        THE CAUSAL EVIDENCE TRAVELS WITH IT, retained and unmodified, because a
        judge must be able to read what the harness actually observed rather
        than be told it passed. It is evidence for a judgment and never a
        substitute for one: `record_result_evidence` still requires three real
        receipts, and W133117 keeps a failing combined observation `blocked`.
        """
        held = (reconciliation.managed_publication_view(self.integration, result_id) if managed
                else reconciliation.result_of(self.integration, result_id))
        if held["state"] != "published":
            _refuse(f"result {result_id!r} is {held['state']!r}; a judgment is "
                    f"dispatched about a published derived candidate",
                    category="refused", code="precondition")
        return {"result_id": held["result_id"],
                "job_id": held["job_id"],
                "canonical_target_id": held["canonical_target_id"],
                "derived_proposal_id": held["derived_proposal_id"],
                "derived_result_id": held["derived_result_id"],
                "derived_result_digest": held["derived_result_digest"],
                "content_digest": held["content_digest"],
                "candidate": held["prepared"]["head"],
                "tree": held["prepared"]["tree"],
                "target_revision": held["target_revision"],
                "source_proposal_id": held["source_proposal_id"],
                "source_base": held["source_base"],
                "source_candidate": held["source_candidate"],
                "causal_observations": held["causal_observations"],
                "observed_by": held["observed_by"]}

    def integration_served(self, job_id):
        """The held document this deployment's integrator serves a Job under.

        THIS MODULE'S OWN ANSWER, not another module's private state.
        `_served_deployment` is the same derivation `_integration_operations`
        composed the capacity with and `_job_workers` reads for compatibility,
        so the operands a constructed port is given are the ones the provider
        itself holds the stage to -- one derivation, asked again, rather than a
        second opinion about the same Job.
        """
        named = [one for one in self.given["workers"]
                 if one["role"] == "integration"]
        if len(named) != 1:
            _refuse(f"this deployment names {len(named)} integration workers; "
                    f"one deployment names one integrator",
                    category="refused", code="precondition")
        binding = self.binding_for(job_id)
        reader = single_worker.job_task_reader(self.jobs)
        return _served_deployment(
            self.given, named[0], binding, reader(job_id=job_id),
            cap=reader.candidate_cap(job_id))

    def integration_port_for(self, job_id, *, line_id, proposal_id,
                             canonical_target_id):
        """CONSTRUCT this Job's real integration runtime port, here, now.

        W103068 review 2026-09-11T01-22-35Z [P1]. `factory` composed a
        deployment that supplied no port at all, `_integration_ports` mapped
        every bound Job to `None`, and the direct branch therefore refused
        `capability` before it ever reached preparation or admission -- so the
        advertised production entry point could not perform an ordinary
        integration. The concrete port class existed and every constructor call
        was in a test.

        WHY IT IS CONSTRUCTED HERE RATHER THAN AT CONFIGURATION. Two of its
        three dynamic operands do not exist when a deployment is composed: the
        accepted line's integration checkpoint and the proposal its producer
        published come into being when a review is ACCEPTED, which is after
        serving started. The component fixture answered that by recomposing the
        whole deployment with ports after the fact; a production provider cannot
        restart itself, so the fixed half is resolved at composition and the
        dynamic half is read from its own public owners at the moment the stage
        that needs it runs.

        EVERY OPERAND IS ALREADY CONFIGURED OR DURABLY DERIVED, and none is
        invented. The identity digests, adapter, engine, network, launch
        contract, credential resolution, workspace storage, capacity and
        retained input manifest are the integration worker's OWN held document;
        the toolchain digest is that manifest's own member, exactly as
        `single_worker` records it for every other role; the instruction bytes
        are the integrator's own configured task document, whose digest the
        integration profile already pins; the target directory, the delivery
        home and the two sibling homes are this deployment's wiring; and the
        engine and credential capabilities are the ones this composition was
        handed. Nothing reads another module's private attributes.
        """
        from baton_v12.contracts import digest_of_bytes

        from . import integration_worker

        from baton_v12.worker_manager import credentials

        operations = self.integration_operations_for(job_id)
        given = self.integration_served(job_id)
        instructions = self.integration_instructions()
        # AND THE PROFILE'S PINNED DIGEST IS WHAT PROVES THEY ARE THE RIGHT
        # BYTES. `integration_bundle` seals the instructions into the bundle and
        # the coordinator's profile carries their digest, so a deployment whose
        # configured instructions and integration profile disagree is one whose
        # bundle could never match the profile it was sealed under -- and
        # finding that out at the engine is finding it out too late.
        pinned = self.integration_profile["instructions_digest"]
        if digest_of_bytes(instructions) != pinned:
            _refuse(f"the configured integration instructions digest to "
                    f"{digest_of_bytes(instructions)!r} and this deployment's "
                    f"integration profile pins "
                    f"{pinned!r}", category="refused", code="capability")
        if self._engine_run is None:
            _refuse("this deployment was composed with no engine run "
                    "capability; an integration runtime port starts a real "
                    "container through one", category="refused",
                    code="capability")
        if self._credential_provider is None:
            _refuse("this deployment was composed with no credential "
                    "provider; the integrator's bearer is materialized through "
                    "one", category="refused", code="capability")
        manifest = given["input_manifest"]
        return integration_worker.IntegrationRuntimePort(
            coordinator=self.integration, manager=self.control, jobs=self.jobs,
            # THE ASSIGNMENT PORT IS `ManagerOperations.port` -- the public
            # restricted port this deployment's own composition was handed, and
            # the one that actually holds this attempt's claim. A port composed
            # here would be a second Authority view of the same participant.
            authority=self.authority, assignment_port=operations.port,
            profile=self.integration_profile, checkpoint_profile=self.profile,
            object_runner=self.integration_object_runner,
            line_id=line_id, proposal_id=proposal_id,
            canonical_target_id=canonical_target_id,
            canonical_target=self._place("integration_target")["path"],
            # AND THE DELIVERY HOME IS PROVISIONED LIKE ITS TWO SIBLINGS. The
            # port requires a directory that already exists, and where this
            # deployment's integration material lives is its own wiring -- the
            # accepted fixture made this one by hand, which is exactly the
            # operator step a production composition may not depend on.
            delivery_home=self.integration_home(INTEGRATION_HOME),
            instructions=instructions,
            identity={one: given[one] for one in
                      ("image_digest", "profile_digest", "policy_digest",
                       "adapter_digest")},
            adapter_name=given["adapter_name"],
            toolchain_digest=manifest["toolchain_digest"],
            input_manifest=manifest, engine=given["engine"],
            engine_run=self._engine_run,
            workspace_storage=given["workspace_storage"],
            workspace_group=self.workspace_group,
            # THE CAPACITY IS ALREADY THE HELD OBJECT. `single_worker._held`
            # replaces the configured integer with the capacity its own owner
            # composed, so wrapping it again would be this module composing a
            # second one over a number it did not configure.
            capacity=given["workspace_capacity"],
            bundle_home=self.integration_home(INTEGRATION_BUNDLE_HOME),
            launch_home=self.integration_home(INTEGRATION_LAUNCH_HOME),
            launch_session=INTEGRATION_LAUNCH_SESSION,
            launch_contract=given["launch_contract"],
            network=given["network"],
            credential_resolution=given["credential_resolution"],
            # THE CREDENTIAL HOME IS COMPOSED OVER THE CONFIGURED ROOT, which is
            # what that class is: "assignment-scoped, fixed, and proved when the
            # thing that holds it is built". The worker's own view is private to
            # `single_worker` and reading it from here would be this module
            # reaching into another's state; the ROOT is configuration, so the
            # view over it is composed rather than borrowed.
            credential_home=credentials.CredentialHome(
                given["credential_home"]),
            credential_provider=self._credential_provider,
            retention_policy_digest=self.retention_policy_digest,
            # W156162: THE SAME NARROW READER THE POOLED WORKERS ARE COMPOSED
            # WITH, over the Job store this deployment already holds. It answers
            # one Job's execution context and carries no way back to the store,
            # which is why an integration port -- a composition that opens
            # containers over somebody else's writable target -- may hold it.
            execution_context=single_worker.job_execution_reader(self.jobs))

    @property
    def reconciliation_profile(self):
        """The standalone Git profile W133117 composes results with.

        The SAME production runner this module already owns for the checkpoint
        profile, in the closed command-result shape both require.
        """
        return GitIntegrationProfile(_git_run)

    def reconciles(self):
        """Whether this deployment is wired to reconcile at all."""
        return all(self.given.get(name) is not None for name in
                   ("integration_target", "integration_workspace",
                    "integration_observer"))

    def observer_participant(self):
        configured = self.given.get("integration_observer")
        if configured is None:
            _refuse("this deployment configures no integration observer; the "
                    "owner that RUNS a reconciled result's causal harness is "
                    "not one of the three that judge what it produced",
                    category="refused", code="capability")
        return _text(configured, "the configured integration observer")

    def published_proposal(self, accepted):
        """The Authority proposal identity of an accepted checkpoint.

        DERIVED FROM THE CHECKPOINT'S OWN WRITER, so an integration reached
        after a restart names the same proposal the ending published. The
        checkpoint names its writer, the writer names its attempt, and the
        attempt's COMMITTED publication carries the proposal identity the
        Authority recorded.

        W133129: IT IS A HISTORICAL LOOKUP AND NOT A RE-COMPOSITION, and the
        two-Job traversal is what made the difference matter. `retain_proposal`
        composes the proposal manifest AGAIN, and composing one asks whether a
        proposal may be offered against the Authority's canonical target NOW --
        so once the first Job integrated and moved that target, this reader
        refused for the second Job with "a proposal is offered against the
        revision it was built from". The second Job's proposal was published
        long before, against the revision it really was built from, and asking
        for its identity is not asking to publish it again.
        `driver.publication_for_attempt` answers from the attempt alone, out of
        the journal, opening no write transaction and comparing against no
        later target -- which is the reader W121793 wrote for exactly this
        cold-selector case.

        A CHECKPOINT WHOSE ATTEMPT NEVER PUBLISHED still refuses, and says so
        as itself rather than as a stale-target complaint.
        """
        writer = review_cycles.writer_of(
            self.control,
            review_cycles.checkpoint_of(
                self.control, accepted["checkpoint_id"])["writer_id"])
        attempt_id = writer["runtime_attempt_id"]
        published = publication_for_attempt(self.control, attempt_id=attempt_id)
        if published is None:
            _refuse(f"attempt {attempt_id!r}, which wrote the accepted "
                    f"checkpoint, carries no committed publication; an "
                    f"integration names the proposal its producer actually "
                    f"published",
                    category="refused", code="precondition")
        return published["proposal_id"]

    def routed(self, stage, answered):
        """What a recorded review verdict earns, and nothing it does not.

        ONE ACT AND TWO CONDITIONS. `correction` opens the next round in the
        Job store through the driver's own act, which cross-binds the verdict
        against the journal that recorded it rather than believing this
        answer. `accepted` earns nothing here: the Job's integration stage
        becomes eligible because its review stage ended, which is the control
        plane's derivation and not a transition this composition performs.
        And `held` is preserved exactly as it arrived -- the whole point of the
        outcome is that nobody schedules anything on it.

        THE SECOND CONDITION IS THE DEPLOYMENT'S OWN POLICY. W239533, owner
        selection 247421. A review-only deployment configures
        `correction_policy: "decline"` and the round is NOT opened: the act is
        never reached, and the answer records that it was declined and why.
        Absent or `"open"` is every other deployment, unchanged.

        WHAT IS DECLINED IS THE ROUND, NEVER THE VERDICT. `answered` arrives
        here already recorded; this cannot and does not change what the
        reviewer said, and a declining deployment is as free to receive
        `changes-requested` as any other.
        """
        outcome = answered.get("outcome")
        if outcome == native_handoffs.ANSWERED_OUTCOME:
            return self._continued(stage, answered)
        if outcome == native_handoffs.ESCALATED_OUTCOME:
            return self._escalated(stage, answered)
        if outcome != "correction":
            return answered
        # `routed` IS the deployment's own method, so the policy is its
        # own attribute. Reaching through a `self.deployment` that does not
        # exist here answered AttributeError for 38 product cases.
        # W383217 / LIM-5: THE JOB'S OWN ADMITTED CONTROL IS ASKED FIRST. A
        # Job admitted under a profile whose correction allowance is spent,
        # or whose fence or deadline has closed it, is declined here in the
        # same shape the deployment policy declines -- and the transactional
        # owner (`advance_correction`) refuses it again under its own lock,
        # so a caller that skips this surface gains nothing.
        from baton_v12.job_manager import correction_hold, job_control
        held = (job_control.control_of(self.jobs, stage["job_id"])
                if stage.get("job_id") else None)
        configured = getattr(self, "correction_rounds", None)
        if held is not None:
            closed = job_control.closed_of(self.jobs, stage["job_id"])
            if closed is not None:
                return dict(answered, correction=None, correction_declined={
                    "policy": "job-control", "job_id": stage["job_id"],
                    "profile": held["profile"],
                    "allowance": held["resolved"]["correction_rounds"],
                    "used": job_control.rounds_used_in(self.jobs._connection,
                                                       stage["job_id"]),
                    "why": job_control.closed_message(
                        closed, "a correction round")})
        policy = getattr(self, "correction_policy", "open")
        if policy == DECLINE_CORRECTION:
            return dict(answered, correction=None, correction_declined={
                "policy": policy, "job_id": stage.get("job_id"),
                "why": "this deployment is configured review-only, so the "
                       "correction round a changes-requested verdict calls "
                       "for belongs to a separately selected Job and is not "
                       "opened here"})
        # Job 054: EVERY RUN'S ALLOWANCE -- the admitted profile's, this
        # deployment's `correction_rounds`, or the default. Spent, the Run
        # HOLDS for the owner with a durable record naming the rounds, the
        # repeated finding and the owner's commands; nothing is re-dispatched.
        # The hold and the round exclude each other under the Job store's
        # lock, so a verdict has exactly one outcome.
        # 05C (SCH-3c): the round is recorded -- whether its findings repeat
        # the previous round's, a no-progress round shown to the owner --
        # before its outcome.
        from baton_v12.job_manager import cost_tier
        cost_tier.note_verdict(self.jobs, self.control, job_id=stage["job_id"],
                               verdict_id=answered["verdict_id"])
        holding = correction_hold.hold_exhausted(
            self.jobs, self.control, job_id=stage["job_id"],
            answered=answered, configured=configured)
        if holding is not None:
            return dict(answered, correction=None, correction_held=holding,
                        correction_declined={
                            "policy": ("job-control" if held is not None
                                       else "correction-allowance"),
                            "job_id": stage["job_id"],
                            **({"profile": held["profile"]}
                               if held is not None else {}),
                            "allowance": holding["allowance"],
                            "used": holding["used"],
                            "why": correction_hold.message(holding)})
        opened = review_driver.open_correction(
            self.jobs, self.control, job_id=stage["job_id"], answered=answered,
            configured=configured)
        return dict(answered, correction=opened)

    def held_resubmission(self, stage, answered):
        """Job 054: hold an implementation ending that resubmitted the
        candidate a changes-requested verdict just rejected, or do nothing.

        Asked BEFORE the gate is discharged (`_finished`), so the review stage
        is never admissible on that candidate: the hold closes it in the same
        projection that would otherwise have queued it.
        """
        if not stage.get("job_id") or answered.get("outcome") is not None \
                or answered.get("checkpoint_id") is None \
                or not stage_roles.is_producer(scheduler.stage_record(self.jobs, stage)):
            return None
        from baton_v12.job_manager import correction_hold
        return correction_hold.hold_identical(
            self.jobs, self.control, job_id=stage["job_id"],
            checkpoint_id=answered["checkpoint_id"],
            configured=getattr(self, "correction_rounds", None))

    def _continued(self, stage, answered):
        """W385331: what a RESOLVED ANSWER earns, and nothing it does not.

        ONE ACT, THROUGH ITS OWN TRANSACTIONAL OWNER.
        `native_handoffs.advance_continuation` reads the yield record this
        store committed, proves the reply through the Authority that
        authorized it, asks the Job's own admitted continuation allowance and
        its fence and deadlines under this store's lock, and opens the
        successor episodes. This method chooses nothing and proves nothing: a
        caller that skipped it would gain exactly nothing, because every guard
        is inside that act.

        AND THE ANSWER IS NEVER CHANGED BY THE ROUNDS IT DOES OR DOES NOT
        EARN. An exhausted allowance, a fence or a passed deadline is reported
        as a DECLINED continuation beside the reply that stands recorded --
        which is the shape the correction decline above already uses, and it is
        the honest one: the reviewer answered, and whether this Job may act on
        the answer is a separate policy fact.
        """
        from baton_v12.job_manager import job_control

        # A RETRY IS NOT A SECOND CONTINUATION (review 2026-11-20T19-39-15Z
        # R2). The allowance below is asked about the round this would OPEN;
        # an ending that re-enters after its continuation committed -- a
        # crash between the commit and the settlement, a deferred conclude --
        # is owed the receipt it already earned, and asking the allowance
        # first would decline it for the very continuation it spent. So the
        # committed continuation for THIS reply's request is read first,
        # through the act's own owner, and answers the retry.
        request = ((answered.get("reply") or {}).get("request") or {})
        if stage.get("job_id") and request.get("message_id"):
            recorded = native_handoffs.continuation_for_request(
                self.jobs, job_id=stage["job_id"],
                request_id=request["message_id"])
            if recorded is not None:
                return dict(answered, continuation=recorded)
        held = (job_control.control_of(self.jobs, stage["job_id"])
                if stage.get("job_id") else None)
        if held is not None:
            closed = job_control.closed_of(self.jobs, stage["job_id"])
            used = job_control.continuations_used_in(self.jobs._connection,
                                                     stage["job_id"])
            allowance = job_control.CONTINUATIONS[held["profile"]]
            if closed is not None or used >= allowance:
                return dict(answered, continuation=None,
                            continuation_declined={
                                "policy": "job-control",
                                "job_id": stage["job_id"],
                                "profile": held["profile"],
                                "allowance": allowance, "used": used,
                                "why": (job_control.closed_message(
                                            closed, "a continuation")
                                        if closed is not None else
                                        f"control profile {held['profile']} "
                                        f"permits {allowance} resolved "
                                        f"continuation(s) and {used} were "
                                        f"used; the answer stands recorded "
                                        f"and the execution stays held")})
        opened = native_handoffs.advance_continuation(
            self.jobs, self.control, self.authority,
            job_id=stage["job_id"])
        return dict(answered, continuation=opened)

    def _escalated(self, stage, answered):
        """W385331: what an ESCALATION earns, which is a recorded HOLD.

        ONE DURABLE PENDING ESCALATION PER REQUEST AND NO RECURSION. The record
        is keyed by the yielding episode, so a re-entry rereads it rather than
        raising a fresh escalation every tick -- and there is no
        acknowledgement to wait for, because a hold is a fact rather than a
        conversation.

        NOTHING IS SCHEDULED AND NOTHING IS ROUTED BACK TO THE REVIEWER. The
        implementation stage stays `awaiting-answer`, which owes no admission
        and no claim; the escalation is addressed to the configured decision
        recipient, which the Authority resolved when it committed the reply.
        """
        from baton_v12.job_manager import episodes

        reply = (answered.get("reply") or {})
        message = reply.get("message") or {}
        request = reply.get("request") or {}
        stages = episodes._stored_pair(self.jobs, stage["job_id"])
        implementation = stages["implementation"]
        live = episodes.live_of(self.jobs, implementation["stage_id"])
        if live is None:
            return dict(answered, escalation=None)
        recorded = native_handoffs.record_hold(
            self.jobs, stage_id=implementation["stage_id"],
            episode=live["episode"], message_id=message["message_id"],
            request_id=request["message_id"],
            destination=message["destination"],
            checkpoint_id=answered["checkpoint_id"],
            question=request["body"]["body"])
        return dict(answered, escalation=recorded)


class StageExecution:
    """What the serving loop is handed, and what it gives back.

    IT OWNS ITS HANDLES AND NOTHING ELSE. The Authority, the integration store
    and the three workers' operations were opened here, so `release` closes
    them here -- once, in reverse order, and with a failure in one release
    never stopping the rest. `tools.job_manager` calls `close`, which is this.

    AND IT WRAPS THE POOLED SURFACE RATHER THAN BEING IT. Review [P1]:
    `__getattr__` delegation over `PooledManagerOperations` made every serving
    method the bootstrap worker's own, which is how a serving object came to
    carry driver-facing attributes nothing reached. The two driver methods and
    integration observation are spelled here; the rest still delegate, because the
    scheduler owns them and a member re-spelled would be a second answer to a
    question that already has one.
    """

    canonical = True

    def __init__(self, pooled, *, authority, integration, workers, given,
                 sessions=None, deployment=None, integrator=None):
        self.pooled = pooled
        # W61599: THE DEPLOYMENT'S ONE ACTIVITY INGESTION HELPER, or `None`
        # when this store already admitted one. BOUND IN `__init__` rather
        # than assigned later, because `__getattr__` delegates every unbound
        # name to the pooled surface and a partially constructed deployment
        # must be able to answer this one as its own.
        self.activity = None
        # W385623: THE CONFIGURED RETAINED-FAILURE ANALYSIS SEAM, or `None`.
        # BOUND IN `__init__` for `activity`'s reason: `__getattr__` delegates
        # every unbound name to the pooled surface, and `manager._analyse`
        # discovers this one with `getattr(operations, ..., None)` -- so a
        # deployment that declares no analyst must answer `None` here rather
        # than raise out of a delegation.
        self.recovery_analysis = None
        self.recovery_verification = None
        # W385695 / REC-9: the publication seam, bound here for the same
        # reason -- `manager._publish` discovers it with `getattr`.
        self.recovery_publication = None
        # 02T: the serving observation cache, bound in `__init__` for
        # `activity`'s reason -- `observation_of` and the sweep discover it
        # with `getattr`, and an unbound name would delegate to the pooled
        # surface. `operations_from` installs one over the live control store.
        self.observation_cache = None
        self.authority = authority
        self.integration = integration
        self.workers = workers
        self.configuration = given
        self.sessions = sessions
        self.deployment = deployment
        self.integrator = integrator
        self.publication = None if deployment is None else deployment.publication
        self.integration_profile = (None if deployment is None
                                    else deployment.integration_profile)
        # THE TWO STORES A NO-CAPACITY DEPLOYMENT RE-ASKS ON EVERY RESUME.
        # [P1]: the constructor comparison in `PooledManagerOperations` is one
        # answer at one moment, and work that ARRIVES afterwards was ignored by
        # every later tick. `recover` runs on every resume, so that is where an
        # ongoing guard belongs.
        self.no_capacity_stores = None

    def for_snapshot(self, snapshot):
        from copy import copy
        from baton_v12.authority.read_snapshot import load as load_authority
        from baton_v12.integration.read_snapshot import load as load_integration
        result = copy(self)
        # 02T: a detached read derives from `Records`, whose rows the live
        # control store's watermark says nothing about; the copy reads fresh.
        result.observation_cache = None
        result.pooled = self.pooled.for_snapshot(snapshot)
        integration_stages = [one['stage'] for one in snapshot['owned'].values()
                              if one['stage']['kind'] == 'integration' and one['episode'] is not None]
        if self.integrator is not None and integration_stages:
            result.integrator = copy(self.integrator)
            deployment = copy(self.integrator.deployment)
            deployment.jobs = snapshot['store']
            from baton_v12.worker_manager.read_snapshot import load as load_control
            deployment.control = load_control(deployment.control, deployment.jobs, all_records=getattr(deployment.jobs, '_status_all_jobs', True))
            deployment.authority = load_authority(deployment.authority)
            targets = {deployment.target_for(stage['job_id']) for stage in integration_stages}
            deployment.integration = load_integration(deployment.integration, targets)
            result.integrator.deployment = deployment
        return result

    def temp_space_tick(self):
        """05J's per-tick sweep of every pooled worker (the scheduler's), and
        then 05S's recovery of the reservations no pooled worker can end."""
        pooled = self.__dict__.get("pooled")
        if pooled is None:
            return None                     # a partially constructed deployment serves nothing yet
        answered = pooled.temp_space_tick()
        self.recover_unstarted_temp_space()
        return answered

    def recover_unstarted_temp_space(self, *, paced=True):
        """05S (review r5 finding 3): THE REACHABLE RECOVERY OF A NEVER-STARTED
        JUDGMENT'S OR ANALYSIS'S TEMP-SPACE RESERVATION.

        05J built the exit (`single_worker.release_unstarted_temp_space`:
        fence at the Authority, settle with the positive never-started
        proof, release) and reached it only from stale settlement -- which
        selects an attempt by its scheduler allocation, and a derived
        judgment and a failure analysis have none. So their reservation,
        made before the runtime and orphaned by a manager that died before
        the start, was held for ever once nobody polled them again.

        THIS IS THE ENTRY POINT THAT REACHES THEM: `manager.sweep` asks
        `temp_space_tick` on every tick, the first tick of a restarted
        manager included (`manager.reconcile` sweeps), and this pass reads
        the Job store's own ledger for reservations with NO allocation and
        NO release -- and for endings this recovery began and has not
        carried (`unstarted_owed`) -- whose attempt the control store records
        with no runtime (`not-started`; or `cancel-requested` / `destroyed`,
        the states a crash inside the exit leaves). For each it asks the two
        owners that can recompose such an attempt's OWN composition and
        positively know its driver is over -- `StageDeployment.fenced_judgments` (the judged
        Job is fenced) and `RecoveryAnalysis.delivered_analyses` (the
        failure's owner item is delivered) -- and runs the exit through that
        composition. Everything else is left alone: an attempt whose driver
        may still start it keeps its reservation.

        A FAILURE IS ONE ATTEMPT'S, IS JOURNALLED WITH ITS CAUSE, AND NEVER
        FAILS THE TICK (05S review r1: C-a, C-c, C-d). Whatever goes wrong --
        the Authority's own `Refusal`, a store, a directory this manager may
        not list, a dispatch that is gone or binds another attempt, a judge
        reconfigured since -- ends neither the pass nor another attempt's
        recovery: the composition journals it
        (`temp_space_ledger.unstarted_refused`), and so does this pass for an
        attempt it could not bring that far. Status lists the held
        reservation with that cause and the statement that no command
        exists, and the next pass tries again.

        WHAT ONE ATTEMPT'S ISOLATION COVERS (05S round 3, S1): every step
        that touches one retained dispatch or one attempt -- reading and
        parsing its document, deriving the identity it reserved under,
        reading its runtime record, recomposing it, fencing, settling,
        releasing and reading the outcome back. So a malformed dispatch
        beside a healthy one costs the healthy one nothing, not a pass: it
        is ended on this pass, and the malformed one is journalled against
        the reservation no readable dispatch composes. WHAT IT CANNOT COVER,
        because nothing then tells one attempt from another: the directory of
        retained dispatches itself unlistable, which is every held
        judgment's recorded cause and no analysis's; and a Job store that
        cannot be read, which leaves nothing to name an attempt by or to
        journal in and answers one `refused` act without an attempt.

        Paced like every other temp-space pass
        (`TEMP_SPACE_MEASURE_SECONDS`); the first pass of a process always
        runs. Answers one document per attempt it acted on: {attempt_id,
        outcome, why}. The outcome is `released` when the ledger records the
        reservation CLOSED (what admission counts and status shows; S3),
        `held` when the ending was carried and the hold is still counted,
        `refused` otherwise."""
        import time
        from baton_v12.job_manager import temp_space_ledger
        last = self.__dict__.get("_temp_unstarted_at")
        if paced and last is not None and time.monotonic() - last < single_worker.TEMP_SPACE_MEASURE_SECONDS:
            return []
        self._temp_unstarted_at = time.monotonic()
        deployment, analysis = self.deployment, self.recovery_analysis
        control = getattr(deployment, "control", None) or getattr(analysis, "control", None)
        cause = single_worker.failure_cause
        found, kept, wanted, started, stopped_acts = {}, {}, set(), set(), []
        try:
            jobs = self.pooled.store
            # Unreleased with no allocation; AND every ending this recovery
            # began and has not carried, whatever became of its reservation
            # (05J's settlement releases a settled attempt's bytes itself).
            asked = {attempt_id for attempt_id, _held, allocation in temp_space_ledger.unreleased(jobs) if allocation is None}
            asked |= set(temp_space_ledger.unstarted_owed(jobs))
            # 06L round 3: and every stopped runtime whose cleanup a pass could
            # not settle yet -- retried on every pass, whatever became of its
            # reservation (released at the stop).
            owed = temp_space_ledger.cleanup_owed(jobs)
            asked |= set(owed)
            listed = temp_space_ledger.unstarted(jobs)
        except Exception as failure:                       # noqa: BLE001 -- no attempt can be named, and nothing journalled
            return [{"attempt_id": None, "outcome": "refused", "why": "the temp-space ledger could not be read: " + cause(failure)}]
        for attempt_id in sorted(one for one in asked if one.startswith(("judgment-", "analysis-"))):
            if control is None:
                kept[attempt_id] = "this deployment configures no judgment or analysis worker, so none can say whether it started or end it"
                continue
            try:
                state = attempt_runtime_of(control, attempt_id)
                unstarted = state is not None and state["runtime_id"] is None \
                    and state["execution_runtime"] in ("not-started", "cancel-requested", "destroyed") \
                    and not _unconfirmed_cancel(control, attempt_id, state)
            except Exception as failure:                   # noqa: BLE001 -- this attempt's own cause
                kept[attempt_id] = "the control store could not say whether it ever started: " + cause(failure)
                continue
            if state is None:
                kept[attempt_id] = "the control store holds no record of it, so whether it ever started is unknown"
            elif unstarted:
                wanted.add(attempt_id)
            elif _still_running(state, control, attempt_id) or (state["runtime_id"] is not None and state["cleanup"] not in single_worker.ENDED_CLEANUP):
                started.add(attempt_id)
            elif attempt_id in owed:
                # Its cleanup settled since (its own poll, an owner command): the report is cleared.
                try:
                    temp_space_ledger.cleanup_refused(jobs, attempt_id, None)
                except Exception:                          # noqa: BLE001 -- still listed; the next pass clears it
                    pass
        # 06L (owner 2026-12-17): A STARTED ONE WHOSE DRIVER IS OVER (its Job
        # fenced, its failure delivered) is asked of Docker here, since nobody
        # polls it any more: once Docker shows it stopped or gone the record
        # says so -- which is what releases its reservation (the sweep) and
        # what the one funnel reads -- and its cleanup is driven by the
        # existing settlement of a stopped runtime. A runtime still running
        # is left as it is, and nothing is ever commanded.
        for prefix, owner in (("judgment-", deployment and deployment.fenced_judgments),
                              ("analysis-", analysis and analysis.delivered_analyses)):
            asked = {one for one in started if one.startswith(prefix)}
            try:
                over = owner(asked)[0] if asked and owner is not None else {}
            except Exception:                              # noqa: BLE001 -- asked again on the next pass
                over = {}
            for attempt_id, (execution, _reason) in sorted(over.items()):
                try:
                    execution.operations.refresh_runtime(execution.intent)
                    state = attempt_runtime_of(control, attempt_id)
                    if state["execution_runtime"] in ("quiescent", "destroyed") and state["runtime_id"] is not None \
                            and state["cleanup"] not in single_worker.ENDED_CLEANUP:
                        execution.operations.settle_ended_attempt(stage=execution.intent, retire_stopped=True)
                except Exception as failure:               # noqa: BLE001 -- its cleanup is reported, never waited for
                    why = "its cleanup is not settled yet: " + cause(failure)
                    stopped_acts.append({"attempt_id": attempt_id, "outcome": "refused", "why": why})
                    # 06L round 3: THE REPORT IS KEPT, and it is what the next pass retries.
                    try:
                        temp_space_ledger.cleanup_refused(jobs, attempt_id, why)
                    except Exception:                      # noqa: BLE001 -- the store cannot take it now; the next pass asks again
                        pass
                    continue
                if attempt_id in owed:
                    try:
                        temp_space_ledger.cleanup_refused(jobs, attempt_id, None)
                    except Exception:                      # noqa: BLE001 -- still listed; the next pass clears it
                        pass
        for prefix, owner in (("judgment-", deployment and deployment.fenced_judgments),
                              ("analysis-", analysis and analysis.delivered_analyses)):
            asked = {one for one in wanted if one.startswith(prefix)}
            if asked and owner is None:
                kept.update(dict.fromkeys(asked, f"this deployment configures no {prefix[:-1]} worker that could end it"))
            elif asked:
                try:
                    over, unable = owner(asked)
                except Exception as failure:               # noqa: BLE001 -- every one of them, and not the other kind
                    over, unable = {}, dict.fromkeys(asked, f"the retained {prefix[:-1]} records could not be read, so whether "
                                                            f"it may be ended is unknown: {cause(failure)}")
                found.update(over)
                kept.update(unable)

        def journalled(attempt_id, why):
            try:
                temp_space_ledger.unstarted_refused(jobs, attempt_id, why and str(why), getattr(why, "unattributed", None))
            except Exception:                              # noqa: BLE001 -- the store cannot take it now; the next pass asks again
                pass

        # An obstacle that is gone (its configuration is back, its own
        # driver started it) is no longer listed.
        for one in listed:
            if one["reason"] is None and one["attempt_id"] not in kept and one["attempt_id"] not in found:
                journalled(one["attempt_id"], None)
        acts = []
        for attempt_id in sorted(found):
            execution, reason = found[attempt_id]
            try:
                recover, intent = execution.operations.recover_unstarted_temp_space, execution.intent
            except Exception as failure:                   # noqa: BLE001 -- this attempt's own cause
                kept[attempt_id] = "its own composition could not be opened: " + cause(failure)
                continue
            try:
                recover(intent, reason=reason)
                # 05S round 3 (S3): THE LEDGER'S ANSWER, which is admission's
                # and status's too. The release row alone is not it: a release
                # that left bytes behind (`reclaimed` False) whose remainder
                # has since been observed gone IS closed, and an ending carried
                # on this pass says so -- `held` only while the hold is counted.
                closed = temp_space_ledger.closed(jobs, attempt_id)
            except ContractRefusal as refusal:             # journalled where it was met, whatever it was
                acts.append({"attempt_id": attempt_id, "outcome": "refused", "why": refusal.message})
                continue
            except Exception as failure:                   # noqa: BLE001 -- this attempt's own cause, journalled below
                kept[attempt_id] = "its recovery failed outside its own refusal: " + cause(failure)
                continue
            acts.append({"attempt_id": attempt_id, "why": None, "outcome": "released" if closed else "held"})
        for attempt_id, why in kept.items():
            journalled(attempt_id, why)
            acts.append({"attempt_id": attempt_id, "outcome": "refused", "why": why})
        return sorted(acts + stopped_acts, key=lambda one: one["attempt_id"])

    def __getattr__(self, name):
        # THE POOLED SURFACE IS STILL THE SURFACE for everything a stage does
        # not change: `recover`, `attach`, `drain`, `binding_intent`, `admit`,
        # `claim`, `dispatch`, `refresh_runtime`,
        # `canonical_operation` and `receipt_of` are the scheduler's.
        #
        # A PARTIALLY CONSTRUCTED DEPLOYMENT HAS NO POOL, and this must say so
        # as an attribute error rather than recursing: `__getattr__` is reached
        # for `pooled` itself while `__init__` has not yet bound it, and
        # `getattr(composed, "close", None)` in the serving loop must not be
        # answered by a lookup on `None`.
        pooled = self.__dict__.get("pooled")
        if pooled is None:
            raise AttributeError(name)
        return getattr(pooled, name)

    def _nothing_unserved(self, when):
        """Ask, before anything this tick could act on. READ ONLY.

        [P1]: `PooledManagerOperations.recover` loops over the attached
        workers, so with none attached it answered an empty report no matter
        what the stores held.
        """
        if self.no_capacity_stores is None:
            return
        job_store, control_store = self.no_capacity_stores
        found = unconfigured_work(job_store, control_store)
        if found:
            _refuse_unconfigured(found, when)

    def recover(self, *, now):
        """The pooled recovery -- or a refusal, when this serves nothing.

        `reconcile` calls this ONCE, at the start of a run. That is a resume,
        and it is worth asking at, but it is not the ongoing guard -- see
        `drain`.
        """
        self._nothing_unserved("on resume")
        return self.pooled.recover(now=now)

    def dispatch(self, stage, job):
        # The first provider turn can start as soon as the command appears.
        # Publish its frozen phase context before that command, even when
        # preparation, launch and dispatch happen in one serving tick.
        self._inbox_tick()
        if self.deployment is not None and stage.get('job_id') and not self._integration(stage):
            # 084D1: THE APPROVAL FENCE HOLDS EVERY STAGE'S DISPATCH, not only a gated producer's: whatever stage
            # follows an approval (a producer, a review) runs only the assignment the owner approved.
            from baton_v12.job_manager import design_approval
            design_approval.authorize_launch(self.deployment.jobs, stage, selection=self._running(stage))
        self._verification_preflight(stage, job)
        return self.pooled.dispatch(stage, job)

    def _verification_preflight(self, stage, job):
        """The managed verifier's preflight, for the Job's DELIVERING producer only (084D1, `scheduler.delivers`):
        an intermediate producer's checkpoint takes no verification gate, so its ending carries no gate evidence and
        `private_verifier.require_candidate` accepts it as it stands. Decided by the Job's frozen records, never the
        stage's key."""
        import time
        from baton_v12.job_manager import scheduler
        if self.deployment is None or not scheduler.delivers(self.deployment.jobs, stage):
            return
        from baton_v12.job_manager import verification_profiles, design_approval
        from baton_v12.worker_manager import private_verifier
        profile = verification_profiles.for_job(self.deployment.jobs, stage['job_id'])
        if profile is None:
            return  # Historical unselected Jobs keep their frozen contract.
        service = self.deployment.private_verifier
        if service is None:
            private_verifier.refuse('Verifier setup error: profile-unavailable; configure the selected verifier service', 'precondition')
        started = time.monotonic()
        wanted = service.custody.prepare_base(stage, job, profile)
        replayed = service._read(wanted, 'request') is not None
        ready = service.preflight(wanted)
        # The current admission owner rechecks source, phase, cancellation and
        # deadlines outside transactions immediately before provider dispatch.
        current = service.custody.prepare_base(stage, job, profile)
        if current != wanted or ready['request_digest'] != digest(current):
            private_verifier.refuse('preflight readiness is stale', 'digest')
        design_approval.authorize_launch(self.deployment.jobs, stage, selection=self._running(stage))
        service.authorize_coding(current, ready)
        if service._read(wanted, 'startup-observation') is None:
            service._write(wanted, 'startup-observation', {'schema': 'baton.verifier-startup/1',
            'duration_millis': max(0, int((time.monotonic() - started) * 1000)),
            'replayed': replayed, 'whole_startup_observed': not replayed,
            'request_digest': digest(wanted)})

    def drain(self, handlers, *, quiescent=()):
        """The transport drain -- and the EVERY-TICK boundary.

        REVIEW 2026-09-16T23-16-06Z [P1], and my own claim was the wrong one.
        I said `manager.reconcile` runs each tick; it does not.
        `manager.serve` calls `reconcile` ONCE and then `sweep` for every tick
        after it, so a guard that lived only in `recover` was asked once at
        startup and never again -- and an offer or a pool arriving during a
        run was met by an ordinary empty sweep.

        `sweep`'s FIRST act is `_observe`, and `_observe`'s call into these
        operations is this one. So this is the boundary every ordinary tick
        reaches, before anything that tick could observe, adopt, delegate,
        launch or converse. Asking here costs one read of two stores per tick
        and answers the question the empty report could not.

        NOT `recover` ON EVERY TICK. Recovery EXPIRES and ABANDONS, and doing
        that each tick to find out whether there is anything here would be
        settling durable state to observe it -- which is the thing this whole
        correction exists to avoid.
        """
        self._nothing_unserved("on this serving tick")
        self._inbox_tick()
        result = self.pooled.drain(handlers, quiescent=quiescent)
        if self.deployment is not None:
            from baton_v12.job_manager import main_thread
            main_thread.reconcile(self.deployment.jobs, self.deployment.control, self.authority)
            from baton_v12.job_manager import design_approval
            design_approval.reconcile(self.deployment.jobs, self.deployment.control)
        return result

    def resume_replacements(self):
        return scheduler.resume_replacements(self.pooled.store, self.authority, self.deployment.control,
                                             integration_account=self.integrator.account if self.integrator else None)

    def _inbox_tick(self):
        if self.deployment is None:
            return
        from baton_v12.job_manager import episodes, worker_inbox
        from baton_v12.worker_manager import exchange
        jobs = self.deployment.jobs
        # 047b: ONLY ATTEMPTS WITH POSSIBLE INBOX WORK. One control read names
        # the started, not-ended runtimes; only stages whose live episode is
        # one of them are visited, so an idle tick does not grow with history.
        readable = inbox_readable_attempts(self.deployment.control)
        if not readable:
            return
        ordered = sorted(readable)
        held = {one["stage_id"] for one in jobs._connection.execute(
            "SELECT stage_id FROM episodes WHERE ended_state IS NULL AND attempt_id IN (%s)" % ", ".join("?" for _ in ordered), ordered)}
        for row in jobs._connection.execute("SELECT stage_id, job_id, kind FROM stages").fetchall():
            if row["stage_id"] not in held:
                continue
            # 084T: every TEMPLATE stage, whatever its key (Drift's `research` producer too), never an operation.
            record = scheduler.stage_record(jobs, row)
            if not (stage_roles.is_producer(record) or stage_roles.is_review(record)):
                continue
            live = episodes.live_of(jobs, row["stage_id"])
            if live is None:
                continue
            stage = dict(row, **{key: live[key] for key in ("attempt_id", "episode", "offer_id")})
            allocation = allocation_of(jobs, stage["attempt_id"])
            if allocation is None:
                continue
            operations = next((one["operations"] for one in self.workers if one["worker_id"] == allocation["worker_id"]), None)
            worker = getattr(operations, "_worker", None)
            if worker is None:
                continue
            # 047b: only the runtime AXES decide whether a process can read an
            # inbox; the composed attribution diagnostic is not needed here.
            runtime_state = runtime_axes_of(self.deployment.control, stage["attempt_id"])
            if runtime_state is None or runtime_state["runtime_id"] is None:
                continue
            # 02T: AN ENDED RUNTIME READS NO INBOX. Delivery writes into the
            # attempt's exchange for a live worker process to fetch; a
            # quiescent or destroyed runtime has nobody to fetch it, and
            # re-adopting every finished attempt's launch (manifest digests
            # included) made the idle tick's cost proportional to history
            # rather than to activity. An `uncertain` runtime keeps receiving:
            # a container this manager cannot see may still be reading.
            if runtime_state["execution_runtime"] in ("quiescent", "destroyed"):
                continue
            try:
                launched = worker._adopted(stage)
            except ContractRefusal:
                # An unreadable launch must not stop unrelated inboxes or the
                # serving sweep. Do not deliver through it: ordinary per-stage
                # observation/admission retains the typed refusal. In particular
                # a corrupt origin task must not prevent its retry's admission
                # from reporting the integrity fault.
                continue
            if launched is not None and launched.exchange is not None:
                worker_inbox.exchange_tick(jobs, self.authority, row["job_id"], launched.exchange)

    # -- stopping what is still executing ------------------------------------

    def cancel_attempt(self, *, attempt_id, reason):
        """Route a stop to the worker that STARTED this attempt. W236087.

        Review 2026-09-22T07:03:13Z R2a: a bounded owner supervisor reaching
        its deadline with a provider turn in flight had no way to stop it.
        `single_worker` now carries the act -- `attempts.request_cancellation`,
        which fences the exact participant and generation at the Authority
        before ordering quiescence -- and this is how an orchestrator reaches
        the one composition entitled to perform it.

        THE OWNER IS THE RECORDED ALLOCATION, not a guessed role. An attempt
        belongs to the worker the scheduler reserved for it; picking the first
        worker of a matching role would cancel through a composition that never
        launched this container, and a correction round is exactly the case
        where two attempts of one role exist. An attempt with no recorded
        allocation refuses by name rather than being cancelled through whoever
        happened to be first.

        AND THE ANSWER IS NOT ABSENCE. `request_cancellation` reports what it
        ORDERED; positive exclusion is the ending path's, and every caller here
        keeps reading `intake.cleanup_of` for it.
        """
        return self._cancel_attempt(attempt_id, reason, reconcile=True)

    def _cancel_attempt(self, attempt_id, reason, *, reconcile, into=None):
        """`cancel_attempt`; `reconcile=False` commits an integration's cancellation and leaves the reconciling to its caller.

        `into`, when given, receives the reconciliation's own answer (`reconciled`)."""
        recorded = allocation_of(self.pooled.store, attempt_id)
        if recorded is None:
            _refuse(f"attempt {attempt_id!r} has no recorded allocation, so "
                    f"this deployment cannot say which worker started it; a "
                    f"cancellation is ordered by the composition that holds "
                    f"that attempt's port and adapter",
                    category="refused", code="precondition")
        owners = {one["worker_id"]: one["operations"] for one in self.workers}
        operations = owners.get(recorded["worker_id"])
        if operations is None:
            _refuse(f"attempt {attempt_id!r} is allocated to worker "
                    f"{recorded['worker_id']!r}, which this deployment does "
                    f"not compose", category="refused", code="precondition")
        cancel = getattr(operations, "cancel_attempt", None)
        if cancel is None:
            _refuse(f"worker {recorded['worker_id']!r} composes no "
                    f"cancellation capability", category="refused",
                    code="capability")
        stage = self._integration_stage(recorded)
        if stage is None or self.deployment is None or _prepares(self.deployment.given):
            return cancel(attempt_id=attempt_id, reason=reason)
        # 05L-D: CANCEL = FENCE, JOURNAL, REMOVE (FOUND BY NAME, REMOVED BY ID), THEN RECONCILE.
        #
        # Round 2 (C-b): THE AUTHORITY FENCE IS TAKEN BEFORE THE CANCELLATION IS
        # JOURNALLED HERE. The journalled cancellation is what lets the reconciler
        # remove this start's container with force, so a manager that stops
        # between the two must leave the fence and no journalled cancellation:
        # a restart then removes nothing under an assignment that is still live.
        # The shared owner below journals the cancellation and replays this fence.
        self.integrator.fence_cancellation(stage, reason)
        try:
            answer = cancel(attempt_id=attempt_id, reason=reason)
        except Exception as failed:                           # noqa: BLE001
            # THE STOP ORDER IS NOT WHAT REMOVES AN INTEGRATION. Once the
            # cancellation is committed, a stop that failed (the container is
            # already gone, say) does not keep the reconciler from removing it
            # and ending the attempt; the stop's own failure still leaves.
            if reconcile and self._cancellation_committed(stage):
                try:
                    self.integrator.reconcile_start(stage)
                except ContractRefusal as unsettled:
                    # Round 3 (K): A REFUSAL IS NEVER A NOTE ON ANOTHER FAILURE. The
                    # reconciler refused before it removed or wrote anything (a
                    # retained log whose identity differs, say), and that refusal
                    # is what this cancellation answers; the stop's own failure
                    # travels as its cause.
                    raise unsettled from failed
            raise
        # The cancellation is committed above (fence first); the reconciler now
        # finds this start's container by its journalled name, removes it by its id and records
        # what Docker then answers, in this same sweep.
        if reconcile:
            reconciled = self.integrator.reconcile_start(stage)
            if into is not None:
                into["reconciled"] = reconciled
        return answer

    def clean_up_cancelled(self, stage, job=None, *, reason, release_held=False):
        """06A: a cancelled or deadline-ended attempt's cleanup, FROM DOCKER'S ANSWER,
        through the worker that holds its allocation (`single_worker.clean_up_cancelled`;
        a managed integration's preparation and apply through
        `integration_worker.PreparationAdmission`). A direct integration is asked
        the same way: it runs last in the tick, after 05L-D's reconciler had its
        turn, so it finds what that left. None for an attempt with no recorded
        allocation."""
        recorded = allocation_of(self.pooled.store, stage["attempt_id"])
        if recorded is None:
            return None
        operations = {one["worker_id"]: one["operations"] for one in self.workers}.get(recorded["worker_id"])
        clean = getattr(operations, "clean_up_cancelled", None)
        if clean is None:
            _refuse(f"worker {recorded['worker_id']!r} composes no cancelled-attempt cleanup capability",
                    category="refused", code="capability")
        # `release_held`: only the owner's `attempt end-integration` asks it, of a managed apply.
        return clean(stage, job, reason=reason, release_held=release_held)

    def _cancellation_committed(self, stage):
        """Whether this attempt's own cancellation is journalled (fenced first, then committed)."""
        from baton_v12.worker_manager import attempts, intake
        row = attempts._require_attempt(self.deployment.control, stage["attempt_id"])
        return row["assignment_generation"] is not None and intake._committed_cancellation(
            self.deployment.control, row, stage["attempt_id"], attempts._fixed_assignment(row)) is not None

    def _cancellation_owed(self, stage):
        """Round 2 (item 5): the reason of this Job's cancellation while this integration attempt's own is not committed.

        None when the Job is not cancelled, when the attempt journalled no
        start (its fence is the unstarted owner's), when it has ended, or when
        its cancellation is already committed. The reason is the one the Job's
        stop orders carry, journalled once by the cancellation owner.
        """
        from baton_v12.job_manager import cancellation
        from baton_v12.worker_manager import attempts
        control, job_id = self.deployment.control, stage.get("job_id")
        row = attempts._attempt_row(control, stage["attempt_id"])
        if (job_id is None or row is None or row["assignment_generation"] is None or row["cleanup"] in ("complete", "retained")
                or control.operation_record(attempts._start_operation_id(row)) is None or self._cancellation_committed(stage)):
            return None
        fence = cancellation.fence_of(self.pooled.store, job_id)
        return None if fence is None else cancellation.order_reason(self.pooled.store, job_id, fence)

    def _cancel_before_reconciling(self, stage, *, reconcile=True, into=None):
        """Round 2 (item 5): COMMIT A PENDING CANCELLATION BEFORE ANY RECONCILIATION THAT CAN RECORD `destroyed`.

        The cancellation pass skips an attempt whose runtime is already
        `destroyed`. So were a reconciliation to find a cancelled Job's
        attached container absent first, it would record `destroyed` and
        nobody would end the attempt: cleanup and capacity would stay held.
        A pending cancellation is therefore committed here (the Authority
        fence, then the local cancellation) and the same call reconciles in
        cancel mode, which ends the attempt: cleanup committed, capacity
        released. Answers whether it did. `reconcile=False` commits only: the
        caller reconciles itself, to answer what that reconciliation did.
        """
        reason = self._cancellation_owed(stage)
        if reason is None:
            return False
        self._cancel_attempt(stage["attempt_id"], reason, reconcile=reconcile, into=into)
        return True

    def resolve_start(self, stage):
        """`attempt resolve-start` for one integration stage: the reconciler, now, reporting only what it did.

        A pending cancellation of the Job is committed first, exactly as on
        the tick, and THIS call then reconciles, so its answer is what this
        call did (`removed`, `outcome`). `cancellation` in the answer is
        `committed`, `pending` (the Job is cancelled and this attempt's
        cancellation is not committed) or `none`.
        """
        from baton_v12.job_manager import cancellation
        stopped = None
        if not _prepares(self.deployment.given):
            try:
                self._cancel_before_reconciling(stage, reconcile=False)
            except Exception as failed:                       # noqa: BLE001
                # THE STOP ORDER IS NOT WHAT REMOVES AN INTEGRATION. A stop that
                # failed after the cancellation was committed leaves the
                # removal to the reconciler below, whose answer (or refusal)
                # is this command's; an uncommitted cancellation leaves as it is.
                if not self._cancellation_committed(stage):
                    raise
                stopped = failed
        try:
            resolved = self.integrator.resolve_start(stage)
        except ContractRefusal as unsettled:
            # Round 4 (K): THE SAME RULE AS THE SWEEP'S. When this command's own
            # stop order failed and the reconciler then refuses, the refusal is
            # what the command answers and the stop's failure travels as its
            # cause; with no failed stop the refusal leaves exactly as raised.
            if stopped is None:
                raise
            raise unsettled from stopped
        if resolved["cancellation"] != "committed" and stage.get("job_id") is not None \
                and cancellation.fence_of(self.pooled.store, stage["job_id"]) is not None:
            resolved = dict(resolved, cancellation="pending")
        return resolved

    def _integration_stage(self, allocation):
        """The live integration stage this allocation's attempt belongs to, or None."""
        if self.integrator is None:
            return None
        from baton_v12.job_manager import episodes, submission
        for stage in submission.stage_rows(self.pooled.store):
            if stage["stage_id"] == allocation["stage_id"] and scheduler.integration_operation(self.pooled.store, stage):
                live = episodes.live_of(self.pooled.store, stage["stage_id"])
                if live is not None and live["attempt_id"] == allocation["assignment_id"]:
                    return episodes.attempting(stage, live)
        return None

    def refresh_runtime(self, stage):
        """The serving loop's one runtime read, per stage kind.

        05L-D (owner ruling 2026-12-17): AN INTEGRATION STAGE IS ASKED ABOUT BY
        ITS START'S JOURNALLED CONTAINER NAME, through the one reconciler; the
        label listing every other kind uses is never reached for it. Every
        other stage is refreshed exactly as before.

        05R, on that same read (the two were merged in 05R round 6; neither
        replaces the other): A DIRECT INTEGRATION ATTEMPT IS MEASURED AND, OVER
        ITS TEMP SPACE, STOPPED FIRST (`Integration.enforce_temp_space`, 05J's
        rule for the serving read: the measurement stands alone, so a refusal
        of the reconciliation cannot prevent it and a refusal of its own is
        raised only after the reconciliation was still made), and the hold a
        failed, confirmed-stopped integrator's grant owes is made afterwards
        whatever the read answered (`Integration.fence_failed`: the integrator
        had the target writable, and a failed stage is `exceptional` and is
        not driven again, so nothing later would do it). The read's own
        answer or refusal is unchanged.
        """
        try:
            if self.integrator is not None and self.deployment is not None and self._integration(stage) \
                    and not _prepares(self.deployment.given):
                enforcement = self.integrator.enforce_temp_space(stage)
                try:
                    into = {}
                    if self._cancel_before_reconciling(stage, into=into):
                        # Round 2 (item 5): the cancellation was committed and reconciled by that same call.
                        answer = into.get("reconciled") or {"execution_runtime": attempt_runtime_of(self.deployment.control, stage["attempt_id"])["execution_runtime"]}
                    else:
                        answer = self.integrator.reconcile_start(stage)
                except ContractRefusal as refused:
                    self._name_this_instance(refused)
                    raise
                if enforcement is not None:
                    raise enforcement
                return answer
            return self.pooled.refresh_runtime(stage)
        finally:
            if self.integrator is not None and self._integration(stage):
                self.integrator.fence_failed(stage)

    def _name_this_instance(self, refused):
        """Round 4: EVERY BATON COMMAND A TICK'S REFUSAL CARRIES NAMES THIS INSTANCE.

        The serving manager journals a refresh refusal's commands for status.
        An owner below the reconciler (the ending's log retention, say) builds
        its command with the bare command name and no instance, for the CLI to
        complete; on the tick no CLI does. So it is completed here, as data,
        by the deployment's own renderer. The refusal is the same object: its
        prose, its cause and its engine commands are untouched.
        """
        import shlex
        from baton_v12.worker_manager.integration_retirement import BATON
        from tools import job_status
        installed, held = job_status.installed_for(self.deployment.given), getattr(refused, "exits", None)
        if installed is None or type(held) is not list:
            return
        for one in held:
            argv = one.get("command") if type(one) is dict else None
            if type(argv) is list and argv and argv[0] == BATON and "--instance" not in argv:
                one["command"] = shlex.split(installed([shlex.quote(word) for word in argv[1:]]))

    def fence_unstarted_attempt(self, stage, *, reason):
        """W383215: fence a claimed, never-started attempt through its owner.

        Routed exactly as `cancel_attempt` is -- by the recorded allocation
        to the worker that would have launched it -- because the claimed
        offer, the port and the attempt record are that composition's.
        """
        attempt_id = stage["attempt_id"]
        recorded = allocation_of(self.pooled.store, attempt_id)
        if recorded is None:
            _refuse(f"attempt {attempt_id!r} has no recorded allocation, so "
                    f"this deployment cannot say which worker holds its "
                    f"claim", category="refused", code="precondition")
        owners = {one["worker_id"]: one["operations"] for one in self.workers}
        operations = owners.get(recorded["worker_id"])
        if operations is None:
            _refuse(f"attempt {attempt_id!r} is allocated to worker "
                    f"{recorded['worker_id']!r}, which this deployment does "
                    f"not compose", category="refused", code="precondition")
        fence = getattr(operations, "fence_unstarted_attempt", None)
        if fence is None:
            _refuse(f"worker {recorded['worker_id']!r} composes no "
                    f"pre-attach fence capability", category="refused",
                    code="capability")
        return fence(stage, reason=reason)

    def retire_ceased_writer(self, stage):
        """Work 03U: routed by the recorded allocation, like the settlements."""
        attempt_id = stage["attempt_id"]
        recorded = allocation_of(self.pooled.store, attempt_id)
        if recorded is None:
            _refuse(f"attempt {attempt_id!r} has no recorded allocation, so "
                    f"this deployment cannot say which worker holds its "
                    f"claim", category="refused", code="precondition")
        operations = {one["worker_id"]: one["operations"] for one in self.workers}.get(recorded["worker_id"])
        retire = getattr(operations, "retire_ceased_writer", None)
        if retire is None:
            _refuse(f"worker {recorded['worker_id']!r} composes no ceased-writer "
                    f"retirement capability", category="refused", code="capability")
        return retire(stage)

    def settle_prelaunch_custody(self, stage, *, reason):
        """Work 03Q: settle a never-started attempt's custody through the
        worker that holds its claim, routed by the recorded allocation."""
        attempt_id = stage["attempt_id"]
        recorded = allocation_of(self.pooled.store, attempt_id)
        if recorded is None:
            _refuse(f"attempt {attempt_id!r} has no recorded allocation, so "
                    f"this deployment cannot say which worker holds its "
                    f"claim", category="refused", code="precondition")
        operations = {one["worker_id"]: one["operations"] for one in self.workers}.get(recorded["worker_id"])
        settle = getattr(operations, "settle_prelaunch_custody", None)
        if settle is None:
            _refuse(f"worker {recorded['worker_id']!r} composes no pre-launch "
                    f"custody settlement capability", category="refused", code="capability")
        return settle(stage, reason=reason)

    def settle_unstarted_attempt(self, stage):
        """Work 030: settle a fenced never-started attempt through its owner,
        routed by the recorded allocation exactly as the fence was."""
        attempt_id = stage["attempt_id"]
        recorded = allocation_of(self.pooled.store, attempt_id)
        if recorded is None:
            _refuse(f"attempt {attempt_id!r} has no recorded allocation, so "
                    f"this deployment cannot say which worker holds its "
                    f"claim", category="refused", code="precondition")
        operations = {one["worker_id"]: one["operations"] for one in self.workers}.get(recorded["worker_id"])
        settle = getattr(operations, "settle_unstarted_attempt", None)
        if settle is None:
            _refuse(f"worker {recorded['worker_id']!r} composes no unstarted "
                    f"settlement capability", category="refused", code="capability")
        return settle(stage)

    def _declared_kind(self, stage_id):
        """The submitted stage's own kind, from the durable stages relation.

        The allocation row records the LANE and not the kind, so an exact
        kind comparison has to read the stage the allocation names. Absence
        answers None, which no caller's operand equals.
        """
        row = self.pooled.store._connection.execute(
            "SELECT kind FROM stages WHERE stage_id = ?", (stage_id,)).fetchone()
        return None if row is None else row["kind"]

    def release_settled_assignment(self, worker_id, assignment, operation):
        worker = next((item for item in self.configuration["workers"] if item["worker_id"] == worker_id), None)
        if worker is None or worker["deployment"]["participant"] != assignment["participant"]:
            _refuse("settled attempt participant differs from its allocated worker", category="refused", code="precondition")
        work = assignment["work_ref"]["work_id"]
        if self.authority.assignment_of(work) == assignment:
            operands = {"expect": assignment, "operation_id": operation}
            _authority_read("settled assignment release", lambda: self.authority.session(assignment["participant"]).end(operands))
        events = _authority_read("settled assignment ending evidence", lambda: self.authority.assignment_events(work))
        endings = [event for event in events if scheduler.assignment_ending(assignment, event)]
        if not endings:
            _refuse("settled assignment has no attributable exact-generation ending", category="refused", code="precondition")
        return endings[-1]

    def recover_failed_input(self, *, stage, **arguments):
        recorded = allocation_of(self.pooled.store, stage['attempt_id'])
        if recorded is None or recorded['allocation_state'] != 'released' or any(stage[key] != recorded[key] for key in ('stage_id', 'episode')):
            _refuse('failed input requires its original released allocation', category='refused', code='precondition')
        worker = next((one['operations'] for one in self.workers if one['worker_id'] == recorded['worker_id']), None)
        if worker is None:
            _refuse('failed input worker is no longer configured', category='refused', code='precondition')
        return worker.recover_failed_input(stage=stage, **arguments)

    def settle_ended_attempt(self, *, stage, retire_stopped=False):
        recorded = allocation_of(self.pooled.store, stage["attempt_id"])
        # 00K (owner ruling 2026-12-07): THE KIND IS COMPARED AGAINST THE
        # STAGE'S OWN DECLARED KIND AND ITS LANE AGAINST THE RECORDED LANE.
        # This compared `stage["kind"]` to `recorded["lane"]` directly, which
        # is false for every kind whose lane is not its own name -- a design
        # attempt runs in the implementation lane and a design-review attempt
        # in the review lane -- so a destroyed design runtime left its worker
        # reserved forever. The scheduler's lane table is the one routing
        # answer, and the durable stages row keeps the kind check exact.
        # 084B2d (r1 3): the lane read from the stage's FROZEN record (`scheduler.stage_lane`), never its key's spelling.
        declared = None if recorded is None else self._declared_kind(recorded["stage_id"])
        if (recorded is None or any(stage[key] != recorded[key] for key in ("stage_id", "episode"))
                or stage["kind"] != declared
                or scheduler.stage_lane(self.pooled.store, stage) != recorded["lane"]):
            _refuse("Start settlement differs from the exact allocation", category="refused", code="precondition")
        if recorded["allocation_state"] == "recovery-required":
            _refuse("Start cannot release a recovery-required provider allocation", category="refused", code="precondition")
        worker = next((one["operations"] for one in self.workers if one["worker_id"] == recorded["worker_id"]), None)
        if worker is None:
            _refuse("Start settlement worker is not configured", category="refused", code="precondition")
        settle = getattr(worker, "settle_ended_attempt", None)
        if settle is None:
            _refuse("settlement worker has no retained-ending capability", category="refused", code="capability")
        return settle(stage=stage, retire_stopped=retire_stopped)

    def abandon_attempt(self, *, attempt_id, reason, stage, seconds=None,
                        reclaim=None):
        """Route the FOURTH ending to the worker that STARTED this attempt.

        W247941. A faulted receiptless attempt has none of the three ordinary
        authorizations, so `intake.abandon_attempt` is the only ending it can
        reach -- and an orchestrator cannot perform it, because the adapter it
        needs carries the deliveries that worker's start created. This routes
        it exactly as `cancel_attempt` routes a stop.

        BY THE RECORDED ALLOCATION AND NEVER BY ROLE. An attempt belongs to the
        worker the scheduler reserved for it; picking the first worker of a
        matching role would abandon through a composition that never launched
        this container. Every one of the three ways that can be wrong is a
        refusal here rather than a removal somewhere else.
        """
        recorded = allocation_of(self.pooled.store, attempt_id)
        if recorded is None:
            _refuse(f"attempt {attempt_id!r} has no recorded allocation, so "
                    f"this deployment cannot say which worker started it; an "
                    f"abandonment is declared through the composition that "
                    f"holds that attempt's port and adapter",
                    category="refused", code="precondition")
        owners = {one["worker_id"]: one["operations"] for one in self.workers}
        operations = owners.get(recorded["worker_id"])
        if operations is None:
            _refuse(f"attempt {attempt_id!r} is allocated to worker "
                    f"{recorded['worker_id']!r}, which this deployment does "
                    f"not compose", category="refused", code="precondition")
        abandon = getattr(operations, "abandon_attempt", None)
        if abandon is None:
            _refuse(f"worker {recorded['worker_id']!r} composes no "
                    f"abandonment capability", category="refused",
                    code="capability")
        # THE STAGE IS BOUND TO THE RECORDED ALLOCATION'S OWN ATTEMPT, here as
        # well as in the worker: routing by allocation and then handing over
        # somebody else's stage would defeat the binding the worker performs.
        if type(stage) is not dict:
            _refuse(f"an abandonment takes the attempt's own stage document; "
                    f"this is a {type(stage).__name__}",
                    category="integrity", code="schema")
        if stage.get("attempt_id") != attempt_id:
            _refuse(f"an abandonment names the stage of attempt "
                    f"{attempt_id!r}; this one names "
                    f"{stage.get('attempt_id')!r}",
                    category="refused", code="precondition")
        # AND THE REST OF THE STAGE IDENTITY, against the RECORDED allocation.
        #
        # Review 2026-09-24T09:35:15Z: "Stage IS caller-supplied." Measured
        # under claim 255665: with only the attempt bound, an altered
        # `stage_id`, `episode` or `kind` was ACCEPTED here.
        #
        # WHAT THAT IS AND IS NOT, corrected under claim 255929 after
        # measuring it rather than reasoning about it. I wrote that `kind`
        # "decides MOUNTS", so a review kind over an implementation attempt
        # would recover the frozen checkpoint. IT DOES NOT.
        # `StageComposition._prepare` branches on its OWN `self.role`, and
        # `_recovered` reads the attempt's durable grant by attempt id; the
        # caller's `job_id` reaches `line_for` only on a first preparation,
        # which an attempt with a started runtime no longer has.
        # `test_routed_abandonment` pins that invariant directly.
        #
        # SO THIS IS OPERAND HYGIENE AND IT IS WORTH HAVING AS THAT: a
        # context that disagrees with the record is refused before any worker
        # is reached, which is where a wrong operand should stop. It is not
        # what keeps the tree correct, and this comment should not claim to be.
        #
        # THE ALLOCATION IS THE DURABLE ANSWER and this composition already
        # read it to route: `stage_id`, `episode` and the lane are its own
        # columns, so nothing here is derived from the operand it is checking.
        # 00K (owner ruling 2026-12-07): the kind is held to the allocated
        # stage's DECLARED kind rather than to the lane -- `recorded["lane"]`
        # equals the kind only for implementation and review, and comparing
        # them refused every design and design-review removal by shape.
        for member, recorded_value in (("stage_id", recorded["stage_id"]),
                                       ("episode", recorded["episode"]),
                                       ("kind", self._declared_kind(recorded["stage_id"]))):
            if member in stage and stage[member] != recorded_value:
                _refuse(f"an abandonment carries the attempt's own stage; "
                        f"this one names {member} {stage[member]!r} and the "
                        f"recorded allocation for {attempt_id!r} names "
                        f"{recorded_value!r}. The stage decides which roots "
                        f"this ending recovers, so a changed one is a "
                        f"different tree rather than a different label",
                        category="refused", code="precondition")
        return abandon(attempt_id=attempt_id, reason=reason, stage=stage,
                       seconds=seconds, reclaim=reclaim)

    # -- the owned observation and the two stage driver operations -----------

    def prepare_research(self, execution_job_id, descriptor):
        from baton_v12.job_manager import research

        if self.deployment is None:
            raise research.refusal("research needs a configured deployment")
        workers = [worker for worker in self.deployment.given["workers"] if worker["role"] == "research"
                   and research.compatible(worker["deployment"], descriptor)]
        if not workers:
            raise research.refusal("no research worker matches the pinned phase input, profile and policy")
        from tools.research_authorization import ensure_phase_work
        ensure_phase_work(self.authority, execution_job_id, descriptor, workers)
        if not _research_workers(self.deployment, execution_job_id, descriptor):
            raise research.refusal("the research Work is outside the configured worker's authorized scope")
        return research.prepare_submission(execution_job_id, descriptor)

    def research_freeze(self, attempt_id):
        from baton_v12.job_manager import research

        return research.frozen_evidence(self.deployment.control, attempt_id)

    def research_result(self, attempt_id):
        from baton_v12.job_manager import research

        return research.retained_result(self.deployment.control, attempt_id)

    def admit(self, stage, job=None):
        """Admit a stage, revalidating an allocation that already exists.

        W130216. `_allocation` consults the independence callback only when it
        CREATES a reservation, so on reconstruction -- a restart, a correction
        round, any tick after the first -- an allocation recorded earlier is
        used with nothing re-deriving whether that worker still serves this
        Job. The callback cannot answer for a reservation it was never asked
        about, so the recorded identity is checked HERE, where this assembly
        already owns the admission, and the scheduler keeps its own operation.

        A COMPATIBLE RECORD IS NOT RE-RESERVED. This adds no allocation and
        removes none; it refuses to admit against an allocation that disagrees
        with the Job, which is exactly the wrong-setup this boundary exists to
        precede.
        """
        deployment = self.deployment
        if deployment is not None and hasattr(deployment, "binding_for") \
                and stage.get("job_id") is not None:
            recorded = allocation_of(self.pooled.store, stage["attempt_id"])
            if recorded is not None:
                _binding, compatible = _job_workers(deployment, stage, job)
                if recorded["worker_id"] not in {one["worker_id"]
                                                 for one in compatible}:
                    _refuse(
                        f"stage {stage.get('stage_id')!r} already holds an "
                        f"allocation to worker {recorded['worker_id']!r}, "
                        f"which cannot serve Job {stage['job_id']!r}; a "
                        f"reservation made before this deployment bound the "
                        f"Job is not admitted merely because it exists",
                        category="refused", code="precondition")
        return (self.pooled.admit(stage) if job is None
                else self.pooled.admit(stage, job))

    def observe(self, stage):
        return dict(self.pooled.observe(stage), integration=self.integrator.observe(stage))

    def _running(self, stage):
        """084E1: what this attempt runs (`assignment_selection` of its allocated worker's deployment), asked only
        when its launch is an approved continuation's."""
        return lambda: assignment_selection(self.deployment.jobs, stage["attempt_id"],
                                            self.deployment.worker_for(stage)["deployment"])

    def _integration(self, stage):
        """084D1 (review r1, C-c): whether STAGE is the integration OPERATION (`scheduler.integration_operation`), not a
        team's producer keyed `integration`. Without a deployment there are no frozen records, and the key answers."""
        from baton_v12.job_manager import scheduler
        return scheduler.integration_operation(getattr(self.deployment, "jobs", None), stage)

    def launch(self, stage, job):
        """Drive one claimed stage into its own accepted composition."""
        if self._integration(stage):
            return self.integrator.run(stage, job)
        from baton_v12.job_manager import design_approval
        if self.deployment is not None:
            design_approval.authorize_launch(self.deployment.jobs, stage, selection=self._running(stage))
        return self.pooled.launch(stage, job)

    def conclude(self, stage, job):
        """End one answered stage through the driver its kind belongs to.

        The implementation and review kinds reach `end_implementation` and
        `end_review` through the worker's own ending seam, so the whole
        composition below the ending -- the terminal correlation, the
        disposition vocabulary, the runtime identity and the adapter -- is the
        accepted one. The integration kind has no exchange to answer with, so
        its progress is the same re-enterable admission the launch performed.
        """
        if self._integration(stage):
            return self.integrator.run(stage, job)
        # 084B2d: a producer's or a review's cancelled attempt by its frozen record, never its key's spelling.
        record = (scheduler.stage_record(self.deployment.jobs, stage)
                  if self.deployment is not None and stage.get("job_id") else None)
        if record is not None and stage_roles.is_producer(record):
            from baton_v12.job_manager import cancellation
            from baton_v12.worker_manager import intake, model_attribution
            jobs, control = self.deployment.jobs, self.deployment.control
            fence = cancellation.fence_of(jobs, stage["job_id"])
            registered = ending.ending_of(jobs, stage["stage_id"], stage["episode"])
            intent = (registered or {}).get("intent")
            if (intent and registered["settlement"] is None and intent["disposition"] == "unable"
                    and cancellation.selected_attempt(fence, stage["stage_id"], stage["episode"], stage["attempt_id"])
                    and model_attribution.held(model_attribution.assessment_of(control, stage["attempt_id"])) is not None
                    and intake.owner_start_cleanup_of(control, attempt_id=stage["attempt_id"]) is not None):
                # Older/interrupted owner settlements may have retained custody
                # without ending the Authority assignment or releasing capacity.
                # Reuse those owners before re-entering the failed line ending.
                custody = self.settle_ended_attempt(stage=stage, retire_stopped=True)
                runtime = attempt_runtime_of(control, stage["attempt_id"])
                token = tokens.token_of(control, custody["token"]["domain"], custody["token"]["generation"])
                if (runtime["execution_runtime"] != "destroyed" or runtime["cleanup"] != "retained"
                        or not token["returned"] or token["execution"] != stage["attempt_id"]
                        or token["container"] != runtime["runtime_id"] or runtime["assignment"] != intent["assignment"]):
                    _refuse("cancelled unable retirement requires its exact settled custody and returned token")
                allocation = allocation_of(jobs, stage["attempt_id"])
                released = self.release_settled_assignment(allocation["worker_id"], runtime["assignment"], "cancel-held-unable:" + stage["attempt_id"])
                scheduler.confirm_settlement(jobs, stage["attempt_id"], runtime["assignment"], released)
                scheduler.release_settled(jobs, stage["attempt_id"], "cleanup-retained")
        if record is not None and stage_roles.is_review(record):
            from baton_v12.job_manager import cancellation
            jobs, control = self.deployment.jobs, self.deployment.control
            fence = cancellation.fence_of(jobs, stage["job_id"])
            if cancellation.selected_attempt(fence, stage["stage_id"], stage["episode"], stage["attempt_id"]):
                registered = ending.ending_of(jobs, stage["stage_id"], stage["episode"])
                runtime = attempt_runtime_of(control, stage["attempt_id"])
                allocation = allocation_of(jobs, stage["attempt_id"])
                if cancellation.cancelled_ended_review(fence, registered, runtime, allocation):
                    return self._retire_ended_review(stage, registered["intent"], runtime, allocation)
        return self.pooled.conclude(stage, job)

    def _retire_ended_review(self, stage, intent, runtime, allocation):
        from baton_v12.worker_manager import intake
        jobs, control = self.deployment.jobs, self.deployment.control
        attempt = stage["attempt_id"]
        if (allocation["allocation_state"] != "reserved"
                or allocation["stage_id"] != stage["stage_id"] or allocation["episode"] != stage["episode"]
                or allocation["participant"] != intent["assignment"]["participant"]
                or intent["attempt_id"] != attempt or runtime["assignment"] != intent["assignment"]):
            _refuse("cancelled review must retain its exact assignment and reservation", category="refused", code="precondition")
        evidence = review_driver.cancelled_review_evidence(control, intent)
        if intake.owner_start_cleanup_of(control, attempt_id=attempt) is None:
            self.settle_ended_attempt(stage=stage)
        review_cycles.end_retained_review(control, attempt_id=attempt)
        _resume_released(jobs, stage)
        return ending.settle_ending(jobs, stage, assignment=intent["assignment"], evidence=evidence)

    # -- handles -------------------------------------------------------------

    def close(self):
        """The name `tools.job_manager` releases a factory's object by."""
        return self.release()

    def release(self):
        failures = []
        for what, close in self._closers():
            try:
                close()
            except BaseException as failure:            # noqa: BLE001
                failures.append(f"{what}: {type(failure).__name__}")
        if failures:
            _refuse("this deployment did not release cleanly: "
                    + "; ".join(failures), category="unavailable",
                    code="transport")

    def _closers(self):
        # W61599: INGESTION STOPS FIRST. It is the one handle here that writes
        # to the control store from a thread of its own, and everything below
        # is a release; a helper still reading a delivery whose worker has been
        # torn down is a diagnostic outliving the thing it observes. An
        # over-bound stop leaves the helper's own store handle open and its
        # admission held, and `release` reports that through the same collected
        # refusal as any other failed closer -- an operator is told rather than
        # the fact being swallowed.
        if self.activity is not None:
            yield ("the activity ingestion helper",
                   lambda: single_worker.activity_release(self.activity))
        for active in getattr(self.integrator, "managed_runtimes", {}).values():
            yield "the managed apply worker", active.close
        # WHAT A FAILED OBSERVATION LEFT BEHIND, FIRST. It is this
        # deployment's own scratch under its own integration root, and it is
        # released before the handles because a store or Authority failure
        # must not be what decides whether the bytes are cleaned up. A path
        # that survives THIS attempt too is reported through the same failure
        # list as any other handle -- an operator is told, rather than the
        # tree being quietly abandoned a second time. See `_host_scratch`.
        # IT IS READ OFF THE DEPLOYMENT, which is where the owners that made
        # it registered it; this object is what opened that deployment and so
        # is what releases what it left.
        surviving = getattr(self.deployment, "_host_surviving_scratch", None)
        if surviving:
            def dispose():
                left = _dispose_surviving(surviving)
                if left:
                    _refuse("it could not be disposed of",
                            category="unavailable", code="transport")

            # THE PATHS ARE IN THE LABEL, because `release` reports a failed
            # closer by its NAME and the type of its error. A surviving tree
            # an operator cannot locate is the silence this Work refuses.
            yield ("the retained host scratch at "
                   + ", ".join(repr(one) for one in sorted(surviving))), \
                dispose
        # W384870 B5 (review 2026-11-18T02-32-07Z): a worker's operations are
        # `single_worker._Operations`, which closes through `close` and has no
        # `release`, so the `hasattr(operations, "release")` this used to test
        # was false for every worker and a construction that failed after the
        # implementation worker was composed unwound the coordinator and the
        # Authority and left that worker's handles open. Whichever of the two
        # the operations expose is the closer; `_Operations.close` is
        # idempotent (it hands its disposer over once), so a worker the serving
        # loop already closed is not closed twice.
        for one in reversed(self.workers):
            operations = one.get("operations")
            closer = None if operations is None else (
                getattr(operations, "release", None) or getattr(operations, "close", None))
            if closer is not None:
                yield f"the {one['role']} worker", closer
        if self.integration is not None:
            yield "the integration store", self.integration.close
        if self.authority is not None:
            yield "the Authority", self.authority.dispose


def _incarnation(control_store):
    """This process's incarnation, named by the store the operator opened."""
    held = getattr(control_store, "incarnation", None)
    if type(held) is not str or not held:
        _refuse("this deployment takes its coordinator incarnation from the "
                "control store the operator opened, and that store names "
                "none", category="refused", code="capability")
    return held


def _now():
    """The one instant source this module builds, when a caller supplies none."""
    from datetime import datetime, timezone

    moment = datetime.now(timezone.utc)
    return (moment.strftime("%Y-%m-%dT%H:%M:%S.")
            + f"{moment.microsecond // 1000:03d}Z")


def _profile_of(given, checkpoint_profile):
    """The checkpoint profile this deployment's line is kept under.

    ONE NAME, ONE PROFILE, and the configured name is compared against the
    object's own rather than trusted: every custody operation compares them,
    and a deployment that composed a profile whose name disagreed with its
    configuration would discover it at the first freeze.
    """
    profile = checkpoint_profile
    if profile is None:
        if given["checkpoint_profile"] != checkpoint_profiles.GIT_PROFILE:
            _refuse(f"this deployment composes the "
                    f"{checkpoint_profiles.GIT_PROFILE!r} checkpoint profile "
                    f"and the configuration names "
                    f"{given['checkpoint_profile']!r}", category="refused",
                    code="capability")
        # THE SUPPLEMENT IS THE DEPLOYMENT'S OWN DEDICATED TARGET, when one is
        # configured. W202663 owner212383: the approved finalization advances
        # that repository with the canonical policy, and a next Job's declared
        # base may exist only there -- the profile fetches exactly that commit
        # on a detach refusal and touches nothing otherwise. No other locator
        # is accepted here, which is the custody rule pinned with the operand.
        profile = checkpoint_profiles.GitCheckpointProfile(
            _git_run, supplement=given.get("integration_target"),
            # 06O: every configured worker's declared output paths are its
            # protocol output in a line workspace and never candidate files.
            reserved=sorted({one["path"] for worker in given["workers"]
                             for one in (worker["deployment"].get("input_manifest") or {}).get("outputs", ())}))
    if getattr(profile, "name", None) != given["checkpoint_profile"]:
        _refuse(f"the composed checkpoint profile is named "
                f"{getattr(profile, 'name', None)!r} and this deployment is "
                f"configured for {given['checkpoint_profile']!r}",
                category="refused", code="capability")
    return profile


def _git_run(argv, *, input=None):
    """The production Git runner, in the closed shape the profile requires."""
    import subprocess

    from baton_v12 import host_git
    if isinstance(argv, host_git.Command):
        # 07C: a routed command runs only through host_git, as itself.
        answer = host_git.run(argv, input=input, capture_output=True, check=False, timeout=GIT_SECONDS)
    else:
        answer = subprocess.run(list(argv), input=input, capture_output=True, check=False,
                                timeout=GIT_SECONDS, env=host_git.environment_for(argv))
    return {"returncode": answer.returncode,
            "stdout": answer.stdout.decode("utf-8", "replace"),
            "stderr": answer.stderr.decode("utf-8", "replace")}


def _issuing_domain():
    """The LOCAL DOMAIN a recorded process number is only meaningful inside.

    W257624, review 2026-09-26T05:34:27Z [P1]. A launch record carried a group, its leader
    and that leader's start ticks, and nothing about WHERE those numbers were minted. The
    observer then turned an unqualified `killpg` ESRCH into `ended` -- but ESRCH in one PID
    view is not absence in the view that issued the number, and after a reboot the start
    ticks describe a different machine-lifetime entirely. So absence was being read as
    cessation on evidence that could not support it.

    TWO FACTS, BOTH READ LOCALLY AND BOTH CHEAP. The PID namespace this process sees --
    identified by the inode of `/proc/self/ns/pid`, which is what the kernel itself uses to
    tell namespaces apart -- and the boot identity, which changes on every restart and
    therefore scopes the start ticks. A record minted in another namespace or before a
    reboot cannot match, and a comparison that cannot be made is UNKNOWN.

    ANSWERS None WHEN IT CANNOT BE READ, and every caller treats that as unknown rather
    than as a pass. This is not multi-host support: it does not identify the host and makes
    no claim beyond "the same local domain, still running".

    A DENIED BOOT READ IS MEDIATED (028/03Q). Where `/proc` reads are denied (a stricter
    confinement than the round-3 verification boundary, which grants them, or a hidepid
    mount) while `stat` on the namespace stays answerable, a DENIED boot read falls back to the delivered narrow accounting reader -- and only a reader
    whose own namespace identity matches this process's is believed, because a domain
    stitched from two different PID views would be exactly the unscoped record this
    function exists to prevent. Anything less than a coherent mediated answer stays None.
    """
    import os

    try:
        namespace = os.stat("/proc/self/ns/pid")
    except OSError:
        return None
    local = f"{namespace.st_dev}:{namespace.st_ino}"
    try:
        with open("/proc/sys/kernel/random/boot_id") as reading:
            boot = reading.read().strip()
    except PermissionError:
        from tools import process_accounting
        answer = process_accounting.mediated("domain")
        if not answer or answer.get("pid_namespace") != local:
            return None
        boot = answer.get("boot")
        if type(boot) is not str:
            return None
    except OSError:
        return None
    if not boot:
        return None
    return {"pid_namespace": local, "boot": boot}


def manager_process():
    """Job 05K round 9: THIS manager process as its kernel identifies it, or
    None when that cannot be read: the process number, its own start instant
    and the local domain (`_issuing_domain`) the two are meaningful in. The
    same members a restoration launch records for its child, for the same
    reason: a number alone is recycled, and outside its domain means nothing."""
    import os

    domain = _issuing_domain()
    if domain is None:
        return None
    try:
        started = _process_started(os.getpid())
    except (OSError, ValueError, IndexError):
        return None
    return {"pid": os.getpid(), "started": started, **domain}


def manager_cessation(record):
    """Job 05K round 9: whether a recorded manager process (`manager_process`)
    has ENDED, asked of the kernel that owns it: `ended`, `running` or
    `unknown`. It signals nothing.

      * `running`: it is this very process, or a process with that number and
        that start instant lives in this domain.
      * `ended`: in this PID namespace and boot no process has that number, or
        the one that has it started at another instant (a recycled number); or
        the record is of this PID namespace under an EARLIER BOOT, whose
        processes no longer exist.
      * `unknown`: the record is not a process identity, this domain cannot be
        read, the record was minted in another PID namespace (this kernel view
        cannot be asked about it), or the read failed. Never treated as ended
        by this answer alone."""
    import os

    if type(record) is not dict:
        return "unknown"
    pid, started = record.get("pid"), record.get("started")
    if type(pid) is not int or type(started) is not int:
        return "unknown"
    here = _issuing_domain()
    if here is None or record.get("pid_namespace") != here["pid_namespace"]:
        return "unknown"
    if record.get("boot") != here["boot"]:
        return "ended" if type(record.get("boot")) is str and record["boot"] else "unknown"
    try:
        now = _process_started(pid)
    except (ProcessLookupError, FileNotFoundError):
        return "ended"
    except (OSError, ValueError, IndexError):
        return "unknown"
    return "running" if now == started else "ended"


# Job 05K round 9: the gate a restoration child is held at (`restoration_launcher`).
# `read` takes exactly one line from standard input and nothing past it, so whatever
# the command is given after the release is still there for it; anything but the
# release -- end-of-input above all, which is what a dead launcher leaves -- exits
# without executing the command. `exec` keeps the process, its session and its group.
_GATE_RELEASE = b"baton-launch-released\n"
_GATE = ["/bin/sh", "-c",
         'IFS= read -r released || exit 125; '
         '[ "$released" = baton-launch-released ] || exit 125; exec "$@"',
         "baton-gated-launch"]


# Batch D (06O x 05K): the bound on the cause a held restoration quotes. A
# file-system error names its path, which a worker chose and may nest without
# limit; the refusal around it must stay under `MESSAGE_LIMIT` with its exits.
_HELD_CAUSE_LIMIT = 600


def _held_cause(refused):
    """The cause of a held restoration as its refusal quotes it, bounded:
    an over-long text keeps its start and its end (for a path: the error and
    the last components) and says it was shortened."""
    text = refused.message if isinstance(refused, ContractRefusal) else (
        f"{type(refused).__name__}: {refused}" if isinstance(refused, OSError) else str(refused))
    if len(text) <= _HELD_CAUSE_LIMIT:
        return text
    keep = (_HELD_CAUSE_LIMIT - 40) // 2
    return text[:keep] + f" [... {len(text) - 2 * keep} characters ...] " + text[-keep:]


def restoration_launcher(record):
    """A Git runner whose external work is ACCOUNTED FOR BEFORE IT EXISTS.

    W257624, review 2026-09-26T03:37:41Z. `subprocess.run` reports nothing until it
    returns, so a manager killed during the call leaves an orphaned Git child that no
    later caller knows to look for. A group discovered on return cannot cover a death
    during the call; the record has to precede the child.

    THE ORDER IS THE WHOLE POINT, and each step is what the one after it needs:

      1. `record("intent", None)` commits, BEFORE any child exists, that an external
         child MAY exist for this execution. From here a later caller can never conclude
         "nothing was started" from the absence of a group.
      2. The child starts in its OWN session -- `start_new_session=True` -- so its work
         is in a group of its own rather than in this manager's.
      3. `record("group", {...})` commits the group and its LEADER'S OWN START TIME
         immediately after the fork and BEFORE the wait. The start time is what makes
         process-id reuse detectable: a recycled number carries a different one, so a
         later probe can tell "this group is gone" from "something else has that number
         now".
      4. Only then is the child waited for.

    AN INTENT WITH NO GROUP IS THE REMAINING WINDOW -- a death between the fork and step
    three -- and its consumer HOLDS on it rather than releasing. That is why step one
    exists: the window produces an unknown that fails closed instead of silence that
    reads as safety.

    AN INTENT WITH NO GROUP NO LONGER HOLDS FOR EVER (Job 05K round 9, review r8 C-f),
    because THE COMMAND DOES NOT EXIST UNTIL ITS GROUP IS RECORDED. The child is started
    HELD AT A GATE (`_GATE`): a POSIX shell that reads one release line from its own
    standard input and only then replaces itself with the command -- the same process,
    so the recorded group, leader and start instant are the command's own. The release
    is written after step three committed, and by nobody else: the pipe's only writer is
    this manager, so if it dies first the held shell reads end-of-input and exits having
    executed nothing. The intent says so (`review_cycles.GATED_LAUNCH`), and a settlement
    that holds the line's restoration exclusion -- the kernel's answer that this manager
    is gone -- reads such an intent as a command that never started. Without that
    exclusion it holds as before.

    WHAT IT CANNOT ACCOUNT FOR, stated in the contract rather than discovered: a child
    that calls `setsid` leaves the recorded session. Git does not, and a launcher that
    supplies work which does has broken this contract rather than found a gap in it.

    WHAT THIS DOES AND DOES NOT SIGNAL, corrected twice and now stated once. An earlier
    version said "nothing here signals a process", which was false; the version after it
    said the group was "signalled and verified absent", which was also false and
    contradicted `_reap_group`'s own disclaimer -- review 2026-09-26T05:47:16Z asked for the
    remaining prose. The truth is: on the ORDINARY path nothing is signalled, this records
    and waits. On the FAILED-RECORD path the group this launcher itself created is signalled
    BEST-EFFORT, because work that cannot be accounted for must not be left running, and
    NOTHING about its absence is certified -- the original failure propagates with the
    intent standing, so the execution is UNKNOWN and its consumer HOLDS. Nothing signals a
    process this launcher did not create, and nothing signals anything on the probe or
    settlement path.
    """
    import os
    import subprocess

    def launched(argv, *, input=None):
        # THE DOMAIN IS READ BEFORE ANYTHING IS STARTED, and a launch that cannot say
        # where its numbers will be minted is NOT PERFORMED. Review 2026-09-26T05:34:27Z
        # [P1]: a record without that scope can never be read as ended, so starting a child
        # under one would guarantee a permanent hold -- an unaccountable launch refused
        # before the fork is the same rule this whole boundary follows.
        domain = _issuing_domain()
        if domain is None:
            raise RuntimeError(
                "a restoration launch cannot be accounted for: this deployment cannot "
                "read its own PID namespace and boot identity, so a recorded process "
                "number could never be compared against the domain that issued it")
        record("intent", {"gate": review_cycles.GATED_LAUNCH})
        # Batch D (06O rule A): a restoration's Git runs with Baton's fixed Git
        # environment, as `_git_run` does -- no system, global or HOME config.
        from baton_v12 import host_git
        if isinstance(argv, host_git.Command):
            # 07C: a routed command is spawned by host_git, under the gate.
            child = host_git.spawn(argv, prefix=_GATE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True)
        else:
            child = subprocess.Popen(_GATE + list(argv), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     start_new_session=True, env=host_git.environment_for(argv))
        try:
            record("group", {"group": os.getpgid(child.pid),
                             "leader": child.pid,
                             "started": _process_started(child.pid),
                             "pid_namespace": domain["pid_namespace"],
                             "boot": domain["boot"]})
        except BaseException:
            # THE WHOLE GROUP IS ACCOUNTED FOR, NOT JUST THE LEADER.
            #
            # W257624, review 2026-09-26T03:46:49Z [P2]. This killed the direct leader
            # only, and a finite same-group DESCENDANT could close stdio and keep writing
            # after the launcher had already refused -- so a leader-only reap did not
            # prove the effects had ended. The child was started in its own session, so
            # the group is exactly the work this launcher created and signalling it is
            # reaping its own, never somebody else's.
            #
            # AND ABSENCE IS NEVER ASSERTED HERE, which review 2026-09-26T05:41:32Z asked
            # me to say without contradicting the disclaimer three lines down. An earlier
            # version of this comment said absence was "VERIFIED rather than assumed"; it
            # is not, because `_reap_group` certifies nothing. What actually happens is
            # that the original failure is never replaced by a cheerful one: it propagates
            # with the intent still standing, so the execution is UNKNOWN and its consumer
            # HOLDS. A launcher that could not account for its work never reports that it
            # did -- and it does not claim to have proved the work gone either.
            # BEST-EFFORT, AND THE RAISE IS WHAT CARRIES THE MEANING. `_reap_group`
            # certifies nothing -- see its docstring -- so the original failure
            # propagates with the intent standing and the execution stays held.
            _reap_group(child)
            raise
        # THE RELEASE, and its position is the whole of the gate: after the group
        # record committed and never before. The command's own input follows it.
        out, err = child.communicate(input=_GATE_RELEASE + (input or b""), timeout=GIT_SECONDS)
        return {"returncode": child.returncode,
                "stdout": out.decode("utf-8", "replace"),
                "stderr": err.decode("utf-8", "replace")}

    return launched


def _reap_group(child):
    """BEST-EFFORT CLEANUP of the group this launcher itself created. NOT a certificate.

    THE GROUP AND NOT THE LEADER, because a descendant sharing the group outlives a
    leader-only kill and can still write. `killpg` reaches the session this launcher
    started with `start_new_session=True` and reaches nothing else.

    AND THIS RETURNS NOTHING AN ACCOUNT MAY REST ON, which review 2026-09-26T03:56:38Z
    is right to insist on and which my previous docstring got wrong. An unknown group, an
    arbitrary `OSError`, an exhausted poll and a true absence all return the SAME WAY --
    so the return value distinguishes none of them and is not evidence. Its ONLY caller
    re-raises the original failure afterwards, so the execution stays unknown and held
    whatever happened here; promoting this to positive evidence is exactly the mistake
    the earlier text invited.

    WHAT A REAL ABSENCE ACCOUNT NEEDS is the separate cessation probe: the recorded group
    AND its leader's start time, so a recycled process id is distinguishable from the
    original. That probe answers; this only tries to leave less behind.
    """
    import os
    import signal
    import time

    try:
        group = os.getpgid(child.pid)
    except OSError:
        group = None
    if group is not None and group != os.getpgrp():
        try:
            os.killpg(group, signal.SIGKILL)
        except OSError:
            pass
    # THE PIPES ARE CLOSED WITH THE CHILD, not left to a collector. Measured: a bare
    # `wait` leaves `Popen`'s inherited readers open and the suite surfaced
    # `ResourceWarning: unclosed file`, which under `-W error::ResourceWarning` is a
    # defect in this launcher rather than noise. `communicate` drains and closes them.
    try:
        child.communicate(timeout=GIT_SECONDS)
    except Exception:
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None and not stream.closed:
                try:
                    stream.close()
                except Exception:
                    pass
    for _ in range(100):
        if group is None or group == os.getpgrp():
            return
        try:
            os.killpg(group, 0)
        except OSError:
            return
        time.sleep(0.02)


def restoration_cessation():
    """Answer, positively, whether a recorded restoration group has ENDED.

    W257624. The account a settlement needs, and the one thing `_reap_group` deliberately
    does not provide. Given a launch record -- the group, its leader and that leader's own
    start instant -- this answers one of exactly three things, and the caller holds on two
    of them:

      * `ended`: no member of that group remains, OR a group with that number exists whose
        LEADER'S START INSTANT DIFFERS. The second is the same fact stated the other way:
        process ids are recycled, so a live number with a different start instant means the
        original is gone and something else has the number now.
      * `running`: the group exists and its leader's start instant matches. The original
        work is still there.
      * `unknown`: the record is incomplete, or the kernel could not be asked. NEVER
        treated as ended.

    IT SIGNALS NOTHING. This is a liveness question asked with signal 0 and a `/proc`
    read; stopping anything is a different act that nothing here performs.

    AND IT IS THE DEPLOYMENT'S SEAM, not a manager's inference: a manager cannot ask a
    kernel about a process it never started, so this is supplied to the settlement the way
    every other boundary in that path is supplied.
    """
    import os
    import signal

    def observed(record):
        if type(record) is not dict:
            return "unknown"
        group = record.get("group")
        leader = record.get("leader")
        started = record.get("started")
        if not isinstance(group, int) or not isinstance(leader, int) \
                or not isinstance(started, int) or isinstance(group, bool) \
                or isinstance(leader, bool) or isinstance(started, bool):
            return "unknown"
        # THE DOMAIN THAT ISSUED THESE NUMBERS, COMPARED BEFORE THEY ARE PROBED.
        #
        # Review 2026-09-26T05:34:27Z [P1]. `killpg` answering ESRCH means "no such group
        # IN THIS PID VIEW", which is not absence in the view that minted the number: a
        # live original can be invisible from another namespace. And the start ticks are
        # measured from a boot, so across a restart they describe a different
        # machine-lifetime. Unless the record says where it was minted AND that matches
        # here, no kernel answer about these numbers means anything -- so a missing,
        # malformed, legacy or MISMATCHED scope is UNKNOWN, never ended.
        here = _issuing_domain()
        if here is None:
            return "unknown"
        if record.get("pid_namespace") != here["pid_namespace"] \
                or record.get("boot") != here["boot"]:
            return "unknown"
        if group == os.getpgrp():
            # A record naming THIS manager's own group is not a restoration child's
            # group; nothing can be concluded from probing ourselves.
            return "unknown"
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            return "ended"
        except PermissionError:
            # Something holds the number and this manager may not signal it. That is not
            # absence, and it is not this manager's work either -- so it is unknown.
            return "unknown"
        except OSError:
            return "unknown"
        try:
            if _process_started(leader) != started:
                # The number is live but it is not the same process: the original ended
                # and its id was reused.
                return "ended"
        except (OSError, ValueError, IndexError):
            # The leader is gone while some other member of the group remains, so the
            # work is not accounted for as ended.
            return "running"
        return "running"

    return observed


def _process_started(pid):
    """This process's own start instant, as the kernel records it.

    The twenty-second field of `/proc/<pid>/stat`, in clock ticks since boot. Read
    rather than derived because the whole point is to distinguish one process from a
    later one that reused its number, and only the kernel knows which is which. The
    comm field can contain spaces and parentheses, so the scan starts after the LAST
    closing parenthesis.

    A DENIED READ IS MEDIATED, NEVER GUESSED (028/03Q). Where `/proc` is denied (a
    stricter confinement than the round-3 verification boundary), denial falls back to the delivered narrow accounting
    reader, which answers from the same kernel record. A mediated positive absence
    raises `ProcessLookupError` exactly as the direct read would; an unanswerable
    query re-raises the original denial so callers keep their fail-closed readings.
    """
    import errno

    try:
        with open(f"/proc/{pid}/stat", "rb") as reading:
            raw = reading.read()
    except PermissionError:
        from tools import process_accounting
        answer = process_accounting.mediated(f"started {int(pid)}")
        if answer and answer.get("absent") is True:
            raise ProcessLookupError(errno.ESRCH, f"no process {pid} in the issuing domain") from None
        if answer and type(answer.get("started")) is int:
            return answer["started"]
        raise
    fields = raw[raw.rindex(b")") + 2:].split()
    return int(fields[19])


def _export_run(argv, *, directory):
    """The runner the PREPARATION INPUT PRODUCER requires, which is not
    `_git_run`.

    TWO CONTRACTS, MEASURED APART. The checkpoint profile's runner takes no
    working directory and answers DECODED streams; `compose_preparation_input`
    runs a bounded read-only export in a directory it chose and needs EXACT
    BYTES, because candidate content is not text and a decoded stream has
    already lost it. I passed the profile's runner and the real traversal
    raised `TypeError: _git_run() got an unexpected keyword argument
    'directory'` at the first managed admission -- a mismatch no reading of
    either signature had caught.
    """
    import subprocess

    from baton_v12 import host_git
    if isinstance(argv, host_git.Command):
        # 07C: a routed command carries its own directory and pins.
        answer = host_git.run(argv, capture_output=True, check=False, timeout=GIT_SECONDS)
    else:
        answer = subprocess.run(list(argv), cwd=directory, capture_output=True,
                                check=False, timeout=GIT_SECONDS, env=host_git.environment_for(argv))
    return {"returncode": answer.returncode, "stdout": answer.stdout,
            "stderr": answer.stderr}


def _producer_of(given, binding):
    """The configured worker this Job binds its source and its input to."""
    for one in given["workers"]:
        if one["worker_id"] == binding["source_worker_id"]:
            return one
    _refuse(f"Job {binding['job_id']!r} binds its source to worker "
            f"{binding['source_worker_id']!r}, which this deployment does not "
            f"configure", category="refused", code="precondition")


def _with_job_task(held, binding, job_task, cap=None, outputs=None):
    """One held deployment, serving this Job's own task if it has one.

    `job_task` is the answer `single_worker.job_task_reader` gives for this
    binding's Job: the composed document's text, or `None`. It is passed in
    rather than read here because this function is called from both the
    selector's compatibility derivation and the serving composition, and a
    Job-store read inside it would make every one of those a Job-store
    reader -- the separation `job_execution_reader` keeps.

    THE SUBSTITUTION IS THE SAME TWO MEMBERS IN BOTH DIRECTIONS, composed by
    `tools.job_task` so the bytes the artifact names and the bytes the worker
    reads are one computation.

    AND IT DOES NOT ASK THE BINDING WHETHER THERE IS A JOB.

    W363066 review at handoff E363900 asked for the pool's own serving loop,
    and driving it found this: the first version returned the installed
    document whenever `binding["job_id"]` was `None`, and in a `/1` document
    -- the ordinary one-Job deployment, and the one the dogfood instance runs
    -- the binding's `job_id` IS `None` BY CONSTRUCTION. `binding_for`'s own
    words: "THE ONE-JOB DOCUMENT BINDS EVERY JOB IT IS ASKED ABOUT". So a
    created Job carrying its own task was compared by `_disagreements`
    against the INSTALLED input identity, every configured worker was
    excluded as disagreeing about "the submitted input", and the stage could
    not be offered at all -- measured, with the scheduler's own refusal, in
    `TheCreatedJobRunsThroughThePoolServingLoop`.

    WHICH JOB'S TASK THIS IS WAS NEVER THE BINDING'S FACT. The caller reads
    it with `job_task_reader(...)(job_id=stage["job_id"])` -- the stage's own
    Job -- and `_job_workers` has already refused a stage whose Job this
    deployment does not bind. The binding answers where a Job's line, base
    and target come from; it does not answer whether the Job exists.
    """
    from tools import job_task as composer
    if job_task is None:
        # 084B2d: a Job delivered the installed task is still served the Run's own outputs.
        return composer.serving_outputs(held, outputs)

    # 07V: `cap` is this Job's own candidate cap (`job_task_reader(...).
    # candidate_cap`), None for its template's own. 084B2d: `outputs` the
    # Run's own frozen outputs (`stage_roles.declared_outputs`), None for none.
    manifest = composer.manifest_for(held["input_manifest"], job_task, cap, outputs)
    return dict(held, input_manifest=manifest,
                task_bytes=composer.delivered_bytes(job_task))


def _manifest_for_work(manifest, work_id):
    """`job_task.manifest_on_work`, under the name this module's callers use."""
    from tools import job_task

    return job_task.manifest_on_work(manifest, work_id)


def _nominated_binding(binding, authority_uuid):
    receipt = binding.get("work_selection")
    if receipt is None:
        return False
    if (type(receipt) is not dict or receipt.get("schema") != "baton.v12.project-work-job-binding/1"
            or receipt.get("authority_uuid") != authority_uuid or receipt.get("job_id") != binding.get("job_id")
            or receipt.get("work_id") != binding.get("job_work_id") or receipt.get("selection_epoch") != 1):
        _refuse("nominated deployment binding disagrees with Authority selection")
    return True


def _created_works(given):
    """The Works generated for the Jobs this deployment binds. W386365.

    An ordinary Job is created under a Work named from this Authority and
    the Job identity, so which bound Works are such Works is derivable from
    the document alone -- no store is read. A document that names no
    Authority binds none.
    """
    authority_uuid = given.get("authority_uuid")
    if authority_uuid is None:
        return frozenset()
    from baton_v12.job_manager import creation

    return frozenset(
        one["job_work_id"] for one in given.get("job_bindings") or []
        if one.get("job_id") is not None and (one["job_work_id"]
        == creation.generated_work_id(authority_uuid, one["job_id"]) or _nominated_binding(one, authority_uuid)))


def _on_created_work(given, held, binding):
    """One held deployment, naming the Work a Job was CREATED under.

    W386365. An ordinary Job has its own Work, generated from this Authority
    and the Job identity, and no installed manifest names it. So a worker
    serves such a Job under its installed declarations bound to that Work --
    the rule the publication role already keeps for a recovery.

    ONLY FOR A WORK THAT IS PROVABLY A BOUND JOB'S GENERATED ONE. That is the
    stage's own Job, or -- for a publication recovery, which runs on the
    ORIGINAL Job's Work -- the Job it recovers. A binding that names any
    other Work is compared exactly as before, so a worker installed against
    another Job's Work is still excluded from this one.
    """
    if binding.get("job_id") is None:
        return held
    # THE BINDING IN HAND IS ASKED TOO, and not only the bound ones: a
    # creation asks which workers could serve a Job whose binding is the one
    # it is about to publish.
    if binding["job_work_id"] not in _created_works(
            dict(given, job_bindings=list(given.get("job_bindings") or [])
                 + [binding])):
        return held
    return dict(held, input_manifest=_manifest_for_work(
        held["input_manifest"], binding["job_work_id"]))


def _works_served(given, worker):
    """The Works one worker's installed document must find in this Authority.

    W386365. Its installed Work, whenever any bound Job is served under an
    installed Work -- which is every deployment there was before ordinary
    Jobs had their own. When every bound Job runs under its own created
    Work, those are the Works this worker serves and the installed one is a
    name no Job uses, so it is not demanded.
    """
    created = _created_works(given)
    bound = {one["job_work_id"] for one in given["job_bindings"]}
    if not created or bound != set(created):
        return None
    return sorted(created)


def publication_input_identity(given, binding, job_task=None):
    """The Job-scoped identity ONE recovery is submitted under, from
    documents alone.

    THE ADMISSION'S QUESTION, answered by the rule that serves the stage. The
    installed publication worker is found by its role -- the one place a
    deployment says which worker that is -- and the document it would serve
    THIS binding under is `_served_deployment`'s, so what a recovery Job is
    submitted under is by construction what the selector and the delivery
    will hold it to. `None` when this deployment installs no such worker.
    """
    for one in given.get("workers") or []:
        if one.get("role") == PUBLICATION_ROLE:
            served = _served_deployment(given, one, binding, job_task)
            return job_input_identity(
                served["input_manifest"],
                what="the installed publication worker's input for this "
                     "recovery")
    return None


def _served_deployment(given, worker, binding, job_task=None, policy_digest=None, cap=None, outputs=None):
    """The held deployment this worker actually serves THIS Job's stage under.

    W130216 review [P1]. THE INTEGRATION ROLE IS THE ONE THAT CANNOT BE
    CONFIGURED PER JOB, and that is a fact about the deployment rather than a
    gap in a fixture: one deployment names one `integrator_participant`, the
    integration profile, the delivery and all four receipt sessions belong to
    that actor, and `scheduler.own_pool` gives one participant one pool worker.
    So a second Job's integration stage can get neither a second configured
    worker nor a second actor.

    WHAT IS PER JOB IS THE OPERAND SET AND NOT THE CAPACITY. A Job's
    integration stage carries that Job's Work and that Job's submitted input,
    and both are already named by the producer the binding names -- the same
    `source_worker_id` `Integration.required_tests` derives its selection from,
    and the same manifest `_correspondent` compares the Job's own input digest
    against. So the integrator's manifest for a Job IS its producer's, derived
    here, read by `_job_workers` for compatibility and composed by
    `_integration_operations` into that Job's own operations -- one document,
    so admission and the provider cannot disagree about it.

    AND NOTHING ELSE IS DERIVED. The participant, the principal, the profile
    and the policy digest stay the one configured deployment fact: substituting
    a policy or a profile for a Job would be this assembly quietly choosing a
    security operand, which is the invisible choice `ManagerOperations.admit`
    names in as many words. A Job whose policy or profile the configured
    integrator does not carry is still refused before anything is reserved,
    naming which operand disagreed.

    THE ONE-JOB DOCUMENT DERIVES NOTHING. It says its Work, its base and its
    target once, globally, and its integration worker's own deployment is that
    fact rather than a second copy of it.
    """
    held = worker["deployment"]
    if policy_digest is not None and "execution_policy_selection" in held:
        from tools import pool_policy
        held = pool_policy.for_policy(held, policy_digest)
    if "project_source" in binding:
        source = binding["project_source"]["source"]
        held = dict(held, nominated_source=source, source_nomination=source_boundary.nominate_source(source))
    # W363066: THIS JOB'S OWN TASK, FOR EVERY ROLE THAT RUNS IT.
    #
    # The finding this closes is that a created Job executed the task the
    # DEPLOYMENT installed: `single_worker._task_bytes` reads the configured
    # document once at preflight, and this function -- the one place a worker's
    # held deployment becomes the document it serves a particular Job under --
    # substituted nothing for the implementation and review roles. So a Job
    # that has its own task gets it here, and gets the manifest that names it
    # in the same substitution, which is this function's own existing rule:
    # THE MANIFEST AND THE TASK IT NAMES MOVE TOGETHER.
    #
    # A JOB WITH NO OWN TASK IS UNCHANGED. `job_task` answers `None` for a Job
    # submitted by hand, created before the relation existed, or created
    # against a deployment that composes none -- and its delivery is the
    # installed one exactly as before.
    # 07V: this Job's candidate cap, as the worker's role is served it. 084B2d: and THE RUN'S OWN OUTPUTS (OUTPUTS,
    # its frozen declaration), by the same rule: the stage supplies what is written, whatever the worker declares.
    from tools import job_task as composer
    held = _on_created_work(given, _with_job_task(
        held, binding, job_task, composer.served_cap(worker["role"], cap),
        composer.served_cap(worker["role"], outputs)), binding)
    if worker["role"] == PUBLICATION_ROLE and binding["job_id"] is not None:
        # W385695 / REC-9 (review 2026-11-23T18-55-03Z R3): THE PUBLICATION
        # ROLE IS THE OTHER ONE THAT IS NOT CONFIGURED PER JOB. It is
        # installed once and serves every approved recovery, so the Work its
        # installed manifest names is the Work it was installed against and
        # not the Work of the recovery in hand.
        #
        # WHAT IS PER RECOVERY IS THE WORK AND THE TASK, AND NOTHING ELSE. The
        # Work is the binding's -- the original Job's, which a recovery
        # reuses -- and the task is the original Job's own, substituted above
        # by the rule every role shares. The declared outputs, the policy,
        # the profile, the image and the source declaration stay the
        # installed publication worker's: they are the selected publication
        # declarations, and a recovery that could move one would be choosing
        # its own output ceiling.
        #
        # ONE DERIVATION, THREE READERS. The admission asks the deployment
        # for this document's Job-scoped identity and submits the recovery
        # under it; `servable_workers` compares it; `_publication_operations`
        # composes the delivery from it. `_disagreements` is unchanged and
        # still refuses a wrong Work -- it is simply shown the document this
        # recovery is really served under.
        return dict(held, input_manifest=_manifest_for_work(
            held["input_manifest"], binding["job_work_id"]))
    if worker["role"] != "integration" or binding["job_id"] is None:
        return held
    # W130224: THE MANIFEST AND THE TASK IT NAMES MOVE TOGETHER. `_held`
    # proves the configured task document's bytes against the manifest's own
    # human contract, so a derived document carrying this Job's manifest
    # beside another Job's task bytes would be one that validator would never
    # have accepted -- inert for a role that mounts nothing, and exactly the
    # kind of half-derived document a later reader is entitled to trust.
    producer = _producer_of(given, binding)["deployment"]
    return _on_created_work(given, dict(
        held, input_manifest=producer["input_manifest"],
        task_document=producer["task_document"],
        task_bytes=producer["task_bytes"]), binding)


def _disagreements(given, stage, job, binding, worker_request=None, record=None):
    """Every operand of this deployment that disagrees with this Job and stage.

    THESE ARE `single_worker._matches`'S OWN OPERANDS, in its own order, read
    from the held deployment the stage is actually SERVED under rather than
    restated. That provider still holds every one of them after allocation and
    is not weakened; assembly's part is to stop handing it a worker that must
    then refuse. 084B2d: a worker's declared outputs are no operand -- the stage
    supplies them when it is served (`job_task.with_outputs`), so W385331 C1's
    declared-contract operand is retired.
    """
    from baton_v12.job_manager import profile_choices
    if "eligible_profiles" in stage and profile_choices.matches(stage, given["profile_name"], given["profile_digest"]):
        stage = profile_choices.selected(stage, given)
    manifest = given["input_manifest"]
    # 084L (owner Round 12): a configured role restricts nothing, so a TEMPLATE stage's (RECORD, its frozen record)
    # kind is not compared here -- THE ONE ELIGIBILITY (`scheduler.eligible`) admitted its worker; an operation's is,
    # against its record's own lane (`stage_roles.lane`, 084B2d: never a key's spelling).
    record = record if record is not None else stage_roles.key_stage(stage.get("kind"))
    template = stage_roles.is_producer(record) or stage_roles.is_review(record)
    named = {"the stage kind": (given["launch_role"], stage_roles.lane(record)),
             "the Work": (manifest["work_ref"]["work_id"],
                          binding["job_work_id"]),
             "the workload profile": (given["profile_name"],
                                      stage.get("profile_name")),
             "the workload profile digest": (given["profile_digest"],
                                             stage.get("profile_digest")),
             # W202663: THE JOB-SCOPED PROJECTION. This is the rule that
             # decides WHICH configured workers may serve a Job's stage, so
             # comparing a worker's whole manifest digest here is what actually
             # excluded every heterogeneous pool: a review or integration
             # worker on its own image disagreed about "the submitted input"
             # and was filtered out before anything could refuse it out loud.
             # Everything else in this table still compares whole.
             "the submitted input": (job["input_digest"] if names_job_input(
                 manifest, job["input_digest"], what="a configured worker's input")
                                     else job_input_identity(
                 manifest, what="a configured worker's input"),
                                     job["input_digest"]),
             "the submitted policy": (given["policy_digest"],
                                      job["policy_digest"])}
    if template:
        del named["the stage kind"]
    if worker_request is not None:
        # 02O: THIS WORKER'S OWN BOUNDS must hold the Job's admitted request
        # for this phase; another worker's larger bounds never apply to it.
        from baton_v12.job_manager import worker_resources
        own = given.get("resource_bounds", worker_resources.DEFAULT)
        try:
            worker_resources.resolve(worker_request, own)
        except ContractRefusal:
            named["the worker resource bounds"] = (own, worker_request)
    return {what: pair for what, pair in named.items() if pair[0] != pair[1]}


def _research_workers(deployment, execution_job_id, descriptor):
    """Re-prove the pinned capability and its actual Work route before reserve."""
    from baton_v12.job_manager import research
    from tools import research_authorization

    authority = deployment.authority
    generated = descriptor.get("work_origin") == "generated"
    if generated:
        work = research_authorization.verify_generated_phase_work(authority, execution_job_id, descriptor)
    else:
        work = authority.project_work(descriptor["work_id"])
    if not work or work["status"] != "open":
        raise research.refusal("research requires an open authorized Work")
    compatible = []
    for worker in deployment.given["workers"]:
        given = worker["deployment"]
        if worker["role"] != "research" or not research.compatible(given, descriptor):
            continue
        if not authority.handles_route(work["route"], given["participant"]):
            continue
        if not generated:
            installed = authority.project_work(given["input_manifest"]["work_ref"]["work_id"])
            if not installed or installed["scope"] != work["scope"]:
                continue
        compatible.append(worker)
    return compatible


def _job_workers(deployment, stage, job=None):
    """The configured workers this Job's stage could actually be served by.

    W130216. The predecessor derived compatibility ONLY for the implementation
    kind: review and integration got an empty exclusion list after a single
    Work comparison, so a review worker configured for Work A was reserved for
    a Job on Work B and `single_worker` refused it only afterwards -- leaving a
    RESERVED allocation holding capacity for a stage that can never be served.
    EVERY ROLE IS DERIVED HERE, by the one rule, and a Job with no compatible
    worker for its stage is refused before anything is reserved for it.
    """
    from baton_v12.job_manager import cost_tier, creation
    # 084T: the MANUAL research operation is the key `research` with no template stage behind it; Drift's Research
    # producer is an ordinary template stage (`stage_roles.is_research_operation`).
    record = scheduler.stage_record(deployment.jobs, stage)
    if stage_roles.is_research_operation(stage.get("kind"), record):
        from baton_v12.job_manager import manual, research

        row = manual.phase_for_execution(deployment.jobs, stage["job_id"])
        if not row or not row["selected_at"] or row["settled_at"]:
            raise research.refusal("research allocation has no outstanding selected assignment")
        compatible = _research_workers(deployment, stage["job_id"], row["document"])
        if not compatible:
            raise research.refusal("the selected research assignment has no compatible worker")
        return None, compatible
    binding = deployment.binding_for(stage["job_id"])
    if (creation.project_source_of(deployment.jobs, stage["job_id"]) != binding.get("project_source")
            or creation.project_pool_of(deployment.jobs, stage["job_id"]) != binding.get("project_pool", False)):
        _refuse("deployment project source or execution selection differs from retained Job admission")
    assigned = scheduler.role_assignment(deployment.jobs, stage["job_id"], stage["kind"])
    if job is None:
        job = job_of(deployment.jobs, stage["job_id"])
    if stage_roles.is_operation(stage.get("kind"), PUBLICATION_ROLE, record):
        # W385695: THE TYPED PUBLICATION EDGE. A recovery Job's row carries
        # the identity its REVIEW stage is served under; its publication stage
        # is held to its own, the reservation's recorded publication input.
        # `_disagreements` is unchanged and compares exactly as it always
        # does -- it is handed the identity that is this stage's.
        from baton_v12.job_manager import publication_recovery

        job = publication_recovery.stage_job(deployment.jobs, stage, job)
    # THE JOB'S OWN HELD IDENTITY, not the deployment's global one.
    if stage.get("work_id") not in (None, binding["job_work_id"]):
        _refuse(f"stage {stage.get('stage_id')!r} names Work "
                f"{stage.get('work_id')!r} and Job {stage['job_id']!r} is "
                f"bound to {binding['job_work_id']!r}; a Job's Work is a fact "
                f"about the Job and not about whichever worker is free",
                category="refused", code="precondition")
    # W363066: AND THIS JOB'S OWN TASK, from the Job owner the live
    # deployment already holds. The document a worker would serve this Job
    # under names this Job's task, so the compatibility derived here is the
    # compatibility of the real delivery rather than of the installed one.
    # 03K: a replacement successor's stage reads its predecessor's upgrade.
    from baton_v12.job_manager.run_replacement import inherited_stage_upgrades
    given = inherited_stage_upgrades(deployment.jobs._connection, deployment.given) if getattr(deployment, "jobs", None) is not None else deployment.given
    reader = single_worker.job_task_reader(deployment.jobs)
    return binding, servable_workers(
        given, binding, stage, job, reader(job_id=stage["job_id"]),
        execution_worker=assigned["worker_id"] if assigned and binding.get("project_source") else None,
        worker_request=_worker_request(deployment.jobs, stage),
        # 07V: the candidate cap this Job was created with.
        cap=reader.candidate_cap(stage["job_id"]), outputs=reader.outputs(stage["job_id"]), record=record,
        records=stage_roles.job_stages(deployment.jobs, stage["job_id"]),
        bound=scheduler.run_bindings(deployment.jobs, stage["job_id"]) if binding.get("project_source") else None,
        # 084L (owner round 4): the Run's tier map, default tier, produced providers and addressed answer.
        context=cost_tier.eligibility_context(deployment.jobs, stage))


def _recorded_input(deployment, job_id):
    """The Job's recorded input identity, or `None` when this deployment's
    Job store holds no such Job (a derivation asked without one)."""
    jobs = getattr(deployment, "jobs", None)
    if job_id is None or jobs is None:
        return None
    try:
        return job_of(jobs, job_id)["input_digest"]
    except ContractRefusal as refused:
        if refused.code != "precondition":
            raise
        return None


def _worker_request(jobs, stage):
    """The Job's admitted worker-resource request for this phase, or `None`
    for a Job admitted before per-phase resources were recorded (02O)."""
    from baton_v12.job_manager.submission import execution_limits_of
    requested = execution_limits_of(jobs, stage["job_id"])["requested"] or {}
    # 084B2d: keyed by the stage key; a request written per role answers by the frozen record's role
    # (`templates._stages`' rule), never a role guessed from the key's spelling.
    role = scheduler.stage_record(jobs, stage)["role"]
    return (requested.get("worker_resources") or {}).get(stage.get("kind"),
            (requested.get("worker_resources") or {}).get(role))


def servable_workers(given, binding, stage, job, job_task=None, execution_worker=None,
                     worker_request=None, cap=None, record=None, records=(), bound=None, context=None, outputs=None):
    """The same rule, from DOCUMENTS alone. W358969.

    SPLIT OUT RATHER THAN COPIED, and the split is the point. A caller that
    needs to know whether a Job's stage could be served -- the manager's fresh
    attempt admission is the first -- had no supported way to ask: the rule
    lived behind a `Deployment` object, which needs a control store and an
    authority this question has nothing to do with. The alternative that was
    actually tried was a second implementation of the comparison in a helper
    script, which is how a configuration that validated cleanly and could
    serve nothing got as far as an owner.

    NOTHING ABOUT THE ANSWER CHANGES. `_job_workers` is this function plus the
    two facts only a live deployment holds -- which binding a Job has, and the
    Job row itself -- so there is one rule and one refusal, and a caller
    holding the documents gets exactly what the scheduler would get.

    084B2d: EVERY WORKER IS SERVED THE RUN'S OWN OUTPUTS (`job_task.with_outputs`): OUTPUTS, else the declaration of
    the Run's frozen RECORDS, else of the records the submitted JOB's stages carry (creation's check)
    (`stage_roles.declared_outputs`) -- never judged by what its own manifest declares.
    """
    # 084T (owner ruling 2026-12-21, no phase is special): a TEMPLATE stage is served by the workers eligible for it
    # (084L: `scheduler.eligible`), whatever its key -- RECORD, its frozen record (read from the Job store), else the one a submitted stage carries
    # (`stage`, creation's check), else its key's built-in record; an operation (`scheduler.OPERATION_LANES`) by the
    # workers configured for it.
    record = record or stage.get("stage") or stage_roles.key_stage(stage.get("kind"))
    # 084L (review r1 C-a, r2 7), 084L3: THE WORKERS THE RUN IS HELD TO join its other pins (BOUND,
    # `scheduler.run_bindings`): the stage's settled execution worker holds the stage's own slot, else a pinned
    # source holds every producer slot -- so a producer is never its own reviewer.
    pin = execution_worker if execution_worker is not None else (
        None if binding.get("project_pool", False) else binding["source_worker_id"])
    from baton_v12.job_manager import cost_tier
    # 084L3: a caller holding no frozen RECORDS still asks of a Run: the records its submitted JOB's stages carry, else
    # (a raw submission) the stages the record depends on read by their keys (`stage_roles.key_stage`) -- 084B2d:
    # never a built-in producer substituted by name.
    run = list(records) or list(stage_roles.carried((job or {}).get("stages") or [], "a submitted Job's stages") or ()) \
        or [stage_roles.key_stage(one) for one in record["depends_on"]] + [record]
    if outputs is None:
        outputs = stage_roles.declared_outputs(run)
    pins = dict(bound or {})
    if execution_worker is not None:
        pins.setdefault(cost_tier.slot(record), execution_worker)
    for each in run if pin is not None and execution_worker is None else ():
        if stage_roles.is_producer(each):
            pins.setdefault(cost_tier.slot(each), pin)
    template = stage_roles.is_producer(record) or stage_roles.is_review(record)
    if template:
        # 084L (owner Round 12): THE ONE ELIGIBILITY (`scheduler.eligible`), from the WHOLE Run (RECORDS, its frozen
        # records): a worker takes the stage if every stage can still be served once it does.
        lane, reasons = scheduler.eligible_among(given["workers"], run, record, bound=pins, context=context)
    else:
        lane = [one for one in given["workers"] if one["role"] == stage.get("kind")]
    change = given.get("stage_image_upgrades", {}).get(stage.get("stage_id"))
    if change and "worker_ids" in change and change["kind"] == stage.get("kind"):
        lane = [one for one in lane if scheduler.upgrade_allows(change, one["worker_id"],
                one["deployment"]["profile_name"], one["deployment"]["profile_digest"])]
        stage = scheduler.effective_stage(stage, _pool(given, None))
    elif change and change["kind"] == stage.get("kind"):
        lane = [one for one in lane if one["worker_id"] == change["worker_id"]]
        if lane and (stage.get("profile_name"), stage.get("profile_digest")) == (change["original_name"], change["original_digest"]):
            target = lane[0]["deployment"]
            stage = dict(stage, profile_name=target["profile_name"], profile_digest=target["profile_digest"])
    # THE DOCUMENT EACH ONE WOULD ACTUALLY SERVE THIS JOB UNDER, which is its
    # configured deployment for every role but integration, and that role's
    # per-Job operand set for integration. `_integration_operations` composes
    # the provider from the same derivation, so a worker admitted here is one
    # whose own validator holds the operands this compared.
    served = {one["worker_id"]: _served_deployment(given, one, binding,
                                                   job_task, job["policy_digest"], cap, outputs)
              for one in lane}
    compatible = [one for one in lane
                  if not _disagreements(served[one["worker_id"]], stage, job,
                                        binding, worker_request, record)]
    # New project-pool Jobs separate input from first execution selection.
    # Explicit pins and ambiguous historical bindings keep their restriction.
    # A settled owner reassignment is authoritative for subsequent execution.
    # AND THE INTEGRATION KIND IS SCOPED TO THE CONFIGURED ACTOR. One
    # deployment names one `integrator_participant`, and the integration
    # profile, the four receipt sessions and the delivery all belong to that
    # actor -- so an integration worker under any other participant could be
    # reserved and then have no session able to act for it. This constrains
    # eligibility to the actor already configured; it grants no second
    # integrator and no new profile or driver capability.
    if stage_roles.is_operation(stage.get("kind"), "integration", record):
        actor = given["integration_profile"]["integrator_participant"]
        compatible = [one for one in compatible
                      if one["deployment"]["participant"] == actor]
    if not compatible and template and reasons and pin is not None or not lane and template and reasons:
        # 084L (084X review r1, review r1 C-a, r2 EDGE): EVERY WORKER THE ONE ELIGIBILITY REFUSED, each with its reason
        # -- a binding conflict said as one, never a list of workers whose operands all agree -- and the fix that
        # runs: a settled binding is reassigned; a source pin (no slot assignment yet) has none to reassign, so its
        # Run is cancelled and created anew.
        detail = "; ".join([f"{name}: {why}" for name, why in sorted(reasons.items())] + [
            f"{one['worker_id']}: disagrees on " + ", ".join(sorted(_disagreements(
                served[one["worker_id"]], stage, job, binding, worker_request, record)))
            for one in lane])
        _refuse_fixed(f"no worker can serve the {stage.get('kind')!r} stage of Job {stage['job_id']!r} under the "
                      f"Run's bindings ({detail}).", None if execution_worker is None
                      else scheduler._reassign_fix(stage.get("kind"), pin))
    if not compatible:
        disagreeing = {one["worker_id"]:
                       sorted(_disagreements(served[one["worker_id"]], stage,
                                             job, binding, worker_request, record))
                       for one in lane}
        _refuse_fixed(f"no worker this deployment configures for the "
                      f"{stage.get('kind')!r} stage can serve Job "
                      f"{stage['job_id']!r}: {disagreeing or 'none is configured'}. "
                      f"Assembly supplies coherent operands rather than reserving a "
                      f"worker that must then refuse them, which would hold that "
                      f"worker's capacity for a stage nobody can serve.")
    return compatible


def _refuse_fixed(message, reassign=None):
    """084B2e (r2 K): a Run no worker can serve, refused with its fix as structured exits (`exits.refusal`, each
    argv built by `pool.template`) and named in the prose by `command_errors.named`: REASSIGN, the one command that
    moves a settled binding; else the Run is cancelled, THEN the work created anew (`scheduler.CORRECTED_RUN_FIXES`,
    two steps in order, never alternatives)."""
    import shlex
    from baton_v12 import exits
    from tools import command_errors, pool
    steps = ([("reassign the stage to an eligible worker", reassign)] if reassign is not None else
             list(zip(("cancel this Run", "then create the work again"), scheduler.CORRECTED_RUN_FIXES)))
    built = [(label, *pool.template(shlex.split(fix))) for label, fix in steps]
    raise exits.refusal("refused", "precondition", f"{message} Fix: " + ", then ".join(
        command_errors.named(argv, fill) for _, argv, fill in built), [exits.exit(label, argv, label, fill)
                                                                       for label, argv, fill in built])


def _job_eligibility(composed):
    """Job-compatible worker exclusions, derived BEFORE the reserve.

    The seam is the one already there: `PooledManagerOperations(...,
    independence=)` is called by `_allocation` with the stage BEFORE `reserve`,
    and `reserve` accepts excluded worker ids. So this is where a Job this
    deployment binds nothing for, and a role-compatible but JOB-incompatible
    worker, both stop being reservable -- ahead of any allocation, offer or
    setup, which is the accepted before-wrong-setup boundary.

    THE EXCLUSIONS COMBINE WITH the scheduler's own review independence,
    affinity and principal capacity rules rather than replacing them, and
    selection stays with its current owner.
    """
    def eligibility(stage):
        deployment = composed.deployment
        _binding, compatible = _job_workers(deployment, stage)
        # Research already validates its selected phase and Work in
        # _research_workers; it has no ordinary Job nomination binding.
        captured = None if _binding is None else composed.authority.work_capture(_binding["job_work_id"])
        if captured is not None:
            from baton_v12.job_manager import creation, same_job_recovery
            selected = composed.authority.work_selection(_binding["job_work_id"])
            continuation = same_job_recovery.review_nomination(composed.pooled.store, stage["job_id"])
            admitted_work = creation.job_work_of(composed.pooled.store, stage["job_id"])
            if continuation is not None and selected is not None and continuation == selected["selection"]:
                admitted_work = continuation["work_id"]
            replacement = creation.run_scope_of(composed.pooled.store, stage['job_id'])
            if replacement is not None:
                runs = composed.authority.job_runs(_binding['job_work_id'])
                if runs['selected_job_id'] != stage['job_id'] or runs['acting_job_id'] != stage['job_id']:
                    _refuse('replacement is not the selected acting Run', category='refused', code='precondition')
            elif (selected is None or selected["activation"] is None
                    or admitted_work != _binding["job_work_id"]
                    or ("work_selection" in _binding and selected["selection"] != _binding["work_selection"])):
                _refuse("nominated Work admission incomplete or unrelated Job", category="refused", code="precondition")
        keeping = {one["worker_id"] for one in compatible}
        return {"worker_ids": sorted(
            one["worker_id"] for one in deployment.given["workers"]
            if one["worker_id"] not in keeping)}

    return eligibility


class _PerJobIntegration:
    """ONE integration capacity identity, one held operand set per bound Job.

    W130216 review [P1]. The pool holds a single integration worker and this
    changes none of that: one worker id, one participant, one canonical
    principal, one reservation at a time, so two Jobs' integration stages
    serialize over the same capacity exactly as `scheduler.reserve` decides.
    What this selects among is the OPERANDS -- `single_worker` holds a stage
    to its deployment's own Work, input, profile and policy, and those are
    facts about the Job rather than about the actor -- so a stage reaches the
    operations composed for ITS Job and the provider's own validator is left
    holding every one of its six checks.

    THE SHARED HALF IS ASKED OF ONE OF THEM RATHER THAN OF ALL. The canonical
    operation identity, the journal read, the restart settlement, the offer
    republication and the transport pump are answers about one control store
    and one participant, and every entry here is that same pair. Asking each
    would run the manager's restart rules once per Job and pump a queue
    nothing ever published into, which is why `attach` and `drain` in
    particular must name the same entry.
    """

    canonical = True

    def __init__(self, held, stage_of=None):
        self.held = dict(held)
        self.shared = self.held[sorted(self.held)[0]]
        self.port = self.shared.port
        # 05R round 3 (G1): how an act that names only an ATTEMPT finds the
        # stage, and so the Job, it belongs to (`_allocated_stage` over the
        # Job store this deployment was composed with).
        self._stage_of = stage_of

    @property
    def control(self):
        return self.shared.control

    def for_snapshot(self, snapshot, *, control=None):
        return type(self)({key: held.for_snapshot(snapshot, control=control) for key, held in self.held.items()},
                          stage_of=self._stage_of)

    @property
    def _worker(self):
        """The launch composition these per-Job operations share.

        Every entry is the same participant, principal, profile, launch role
        and control store; only the Job's own input manifest differs. A reader
        asking an operations object what it composes wants that shared answer,
        and one of them IS it rather than a sixth thing beside them.
        """
        return self.shared._worker

    def _serving(self, stage):
        job_id = stage.get("job_id")
        held = self.held.get(job_id)
        if held is None:
            _refuse(f"stage {stage.get('stage_id')!r} names Job {job_id!r} and "
                    f"this deployment composes integration operands for "
                    f"{sorted(self.held)}; an integration stage is served "
                    f"under its own Job's Work and submitted input, so one "
                    f"this deployment binds nothing for is refused rather "
                    f"than served under another Job's manifest",
                    category="refused", code="precondition")
        return held

    # -- the answers that are about this deployment, not about a stage -------

    def canonical_operation(self, act, offer_id):
        return self.shared.canonical_operation(act, offer_id)

    def receipt_of(self, operation_id):
        return self.shared.receipt_of(operation_id)

    def binding_intent(self, stage, job):
        return self.shared.binding_intent(stage, job)

    def recover(self, *, now):
        return self.shared.recover(now=now)

    def attach(self, offer_ids):
        return self.shared.attach(offer_ids)

    def drain(self, handlers, *, quiescent=()):
        return self.shared.drain(handlers, quiescent=quiescent)

    # -- and the ones that are about one Job's stage -------------------------

    def admit(self, stage, job):
        return self._serving(stage).admit(stage, job)

    def claim(self, stage):
        return self._serving(stage).claim(stage)

    def settle_offer(self, stage, *, now):
        return self._serving(stage).settle_offer(stage, now=now)

    def launch(self, stage, job):
        return self._serving(stage).launch(stage, job)

    def dispatch(self, stage, job):
        return self._serving(stage).dispatch(stage, job)

    def conclude(self, stage, job):
        return self._serving(stage).conclude(stage, job)

    def observe(self, stage):
        return self._serving(stage).observe(stage)

    def refresh_runtime(self, stage):
        return self._serving(stage).refresh_runtime(stage)

    # -- 05R round 3 (G1): EVERY OTHER CAPABILITY OF THE ONE-JOB OBJECT ------
    #
    # THE RULE. Whatever the one-Job integration operations answer
    # (`single_worker._Operations`, behind `PreparationAdmission`), this
    # answers too, and `FORWARDED` below says which way for every public
    # name. The stage execution discovers a worker's endings, settlements
    # and temp-space hooks by name (`getattr(operations, ..., None)`), so a
    # name missing here read as "this worker has no such capability": the
    # owner's ending of a second Job's integration was refused for a
    # capability the worker has, and the scheduler reserved no temp space
    # with the allocation because it found no policy to reserve under.
    # `test_stage_execution.TheMultiJobIntegrationForwardsEveryCapability`
    # holds this list against the one-Job class, name for name.

    def _owning(self, stage=None, attempt_id=None):
        """The held operations of the Job a stage, or a bare attempt, belongs
        to. An attempt is resolved through its recorded allocation; one this
        deployment cannot place is refused rather than served under whichever
        Job's operands happen to be first."""
        if stage is not None and stage.get("job_id") is not None:
            return self._serving(stage)
        attempt_id = attempt_id if attempt_id is not None else (stage or {}).get("attempt_id")
        found = None if self._stage_of is None or attempt_id is None else self._stage_of(attempt_id)
        if found is None:
            from baton_v12.job_manager import temp_space_ledger
            none = "No supported command changes this: the act is one for an attempt of a Job this deployment binds"
            raise temp_space_ledger.refused(
                "refused", "precondition",
                f"attempt {attempt_id!r} has no recorded allocation naming a stage of a Job this deployment "
                f"binds ({sorted(self.held)}), so its integration operands cannot be selected; an attempt is "
                f"never served under another Job's Work and input. " + none, temp_space_ledger.no_command_exits(none))
        return self._serving(found)

    # the answers about this deployment's one worker, store and storage

    @property
    def events(self):
        return self.shared.events

    @property
    def recovery_analysis(self):
        return self.shared.recovery_analysis

    @property
    def recovery_verification(self):
        return self.shared.recovery_verification

    @property
    def recovery_publication(self):
        return self.shared.recovery_publication

    def review_rounds(self, store, job_id, stages, *, gathered=None):
        return self.shared.review_rounds(store, job_id, stages, gathered=gathered)

    def superseded_attempts(self, store, job_id, stages):
        return self.shared.superseded_attempts(store, job_id, stages)

    @property
    def temp_space(self):
        """05J's policy the scheduler reserves this worker's temp space under,
        in the allocation's own transaction. ONE WORKER, ONE WORKSPACE
        STORAGE, ONE JOB STORE: every held entry answers the same policy, so
        it is asked of one of them (the rule of the shared half above)."""
        return self.shared.temp_space

    def temp_space_sweep(self):
        """05J's reclaim before each reservation. It walks the Job store's
        unreleased reservations by attempt id over this worker's one
        storage, so one entry's sweep is every bound Job's."""
        return self.shared.temp_space_sweep()

    def temp_space_tick(self):
        return self.shared.temp_space_tick()

    # and the ones about one Job's stage or attempt

    def verifier_diagnostics(self, stage):
        return self._owning(stage).verifier_diagnostics(stage)

    def attempt_cause_history(self, stage):
        return self._owning(stage).attempt_cause_history(stage)

    def provider_sessions(self, stage):
        # Batch rc.11: 05K's per-stage reader, forwarded by the stage's Job like its siblings.
        return self._owning(stage).provider_sessions(stage)

    def release_unstarted_temp_space(self, stage, *, reason):
        return self._owning(stage).release_unstarted_temp_space(stage, reason=reason)

    def recover_unstarted_temp_space(self, stage, *, reason):
        # Batch rc.11: 05S's recovery act, forwarded by the stage's Job like `release_unstarted_temp_space`.
        return self._owning(stage).recover_unstarted_temp_space(stage, reason=reason)

    def temp_space_failure_refused(self, stage):
        return self._owning(stage).temp_space_failure_refused(stage)

    def settle_ended_attempt(self, *, stage, retire_stopped=False):
        return self._owning(stage).settle_ended_attempt(stage=stage, retire_stopped=retire_stopped)

    def recover_failed_input(self, *, stage, **arguments):
        return self._owning(stage).recover_failed_input(stage=stage, **arguments)

    # -- 05L-D round 3 (item 5): THE CANCELLATION PATH. With one bound Job the
    # deployment holds the operations object itself, which has all of these;
    # with several it holds this, which had none, so a cancellation refused
    # "composes no cancellation capability" before any fence and the attempt
    # kept its capacity. The stage-scoped ones are served under the stage's
    # own Job, like `claim`. A stop names an attempt and no stage: the control
    # store, the participant and the Authority port are every entry's alike,
    # and (05R, merged in its round 6) the entry asked is the attempt's own
    # Job's, found by its recorded allocation, so an attempt this deployment
    # cannot place is refused with its structured exit instead of being
    # stopped under another Job's operands.

    def cancel_attempt(self, *, attempt_id, reason):
        return self._owning(attempt_id=attempt_id).cancel_attempt(attempt_id=attempt_id, reason=reason)

    def fence_unstarted_attempt(self, stage, *, reason):
        return self._owning(stage).fence_unstarted_attempt(stage, reason=reason)

    def retire_ceased_writer(self, stage):
        return self._owning(stage).retire_ceased_writer(stage)

    def settle_prelaunch_custody(self, stage, *, reason):
        return self._owning(stage).settle_prelaunch_custody(stage, reason=reason)

    def settle_unstarted_attempt(self, stage):
        return self._owning(stage).settle_unstarted_attempt(stage)

    def clean_up_cancelled(self, stage, job=None, *, reason, release_held=False):
        # 06A: served under the stage's own Job, like `claim`.
        return self._owning(stage).clean_up_cancelled(stage, job, reason=reason, release_held=release_held)

    def abandon_attempt(self, *, attempt_id, reason, stage, seconds=None, reclaim=None):
        return self._owning(stage, attempt_id).abandon_attempt(
            attempt_id=attempt_id, reason=reason, stage=stage, seconds=seconds, reclaim=reclaim)

    def close(self):
        for _job_id, one in sorted(self.held.items()):
            one.close()

    # Every public name of the one-Job operations, and how it is answered
    # here: `shared` (one worker, one control store, one storage), `stage`
    # (through `_serving`, by the stage's Job) or `attempt` (the same, for an
    # act that names only an attempt). `close` and `for_snapshot` act on
    # every entry.
    FORWARDED = {
        "canonical": "shared", "control": "shared", "port": "shared", "events": "shared",
        "recovery_analysis": "shared", "recovery_verification": "shared", "recovery_publication": "shared",
        "canonical_operation": "shared", "receipt_of": "shared", "binding_intent": "shared", "recover": "shared",
        "attach": "shared", "drain": "shared", "review_rounds": "shared", "superseded_attempts": "shared",
        "temp_space": "shared", "temp_space_sweep": "shared", "temp_space_tick": "shared",
        "admit": "stage", "claim": "stage", "settle_offer": "stage", "launch": "stage", "dispatch": "stage",
        "conclude": "stage", "observe": "stage", "refresh_runtime": "stage", "verifier_diagnostics": "stage",
        "attempt_cause_history": "stage", "provider_sessions": "stage", "release_unstarted_temp_space": "stage",
        "recover_unstarted_temp_space": "stage",
        "temp_space_failure_refused": "stage", "settle_ended_attempt": "stage", "recover_failed_input": "stage",
        "fence_unstarted_attempt": "stage", "retire_ceased_writer": "stage", "settle_prelaunch_custody": "stage",
        "settle_unstarted_attempt": "stage", "abandon_attempt": "stage", "cancel_attempt": "attempt",
        "clean_up_cancelled": "stage",
        "close": "every", "for_snapshot": "every"}


def _allocated_stage(job_store, attempt_id):
    """The submitted stage an attempt's recorded allocation names, with its
    Job, or None: the scheduler's own answer to "whose attempt is this"."""
    from baton_v12.job_manager import submission

    recorded = allocation_of(job_store, attempt_id)
    if recorded is None:
        return None
    row = submission.stage_row(job_store, recorded["stage_id"])
    return None if row is None else dict(row, attempt_id=attempt_id, episode=recorded["episode"])


def _integration_ports(given, supplied):
    """The integration runtime port each bound Job's stage is started by.

    W130224. `integration_worker.IntegrationRuntimePort` is composed over ONE
    accepted development line, ONE published proposal and ONE canonical
    target, and every one of those is a fact about a JOB rather than about a
    deployment -- which is exactly why the one-Job composition could not carry
    a second one. So the injected capability is per Job here, in the one shape
    that keeps the operator supplying what it already supplies: one port,
    composed exactly as it is today, named by the Job it belongs to.

    A SINGLE BARE PORT IS STILL THE ONE-BINDING SPELLING and nothing about it
    changes. Under several bindings it is REFUSED rather than reused, because
    reusing it is the global fallback this campaign exists to remove: the
    second Job's integration would materialize the FIRST Job's line against
    the first Job's target under this Job's assignment, and the port cannot
    detect a cross-wire it was told about.

    THIS COMPOSES NO PORT AND GRANTS NO NEW CAPABILITY. It selects among
    objects the operator resolved, exactly as `_integration_operations`
    selects among held operand sets over one configured worker.
    """
    bound = [binding["job_id"] for binding in given["job_bindings"]]
    if supplied is None:
        return {job_id: None for job_id in bound}
    if type(supplied) is dict:
        unknown = sorted(one for one in supplied if one not in bound)
        if unknown:
            _refuse(f"integration runtime ports were supplied for Jobs "
                    f"{unknown} that this deployment binds nothing for; a "
                    f"port is bound to one Job's accepted line, proposal and "
                    f"target", category="refused", code="precondition")
        return {job_id: supplied.get(job_id) for job_id in bound}
    if len(bound) != 1:
        _refuse(f"this deployment binds {len(bound)} Jobs and one integration "
                f"runtime port was supplied for all of them; a port is "
                f"composed over one accepted line, one published proposal and "
                f"one canonical target, so a deployment serving several is "
                f"handed one per Job keyed by its Job id rather than running "
                f"a second Job's integration against the first Job's line",
                category="refused", code="precondition")
    return {bound[0]: supplied}


class PreparationResolver:
    """W161230 A.4: one Job's managed preparation operands, from THIS
    deployment's own readers.

    THE COMPOSER IS WHERE THE OWNERS LIVE. `integration_worker` composes the
    request and enforces its rules; what it cannot do is know which line this
    Job is on, which proposal its producer published, what the Authority's
    canonical target is now, or what the Job configured -- those are the
    deployment's readers, and a wrapper that reached for them would be a second
    resolver disagreeing with `Integration._run` about the same facts.

    IT IS RECOVERY-FIRST, which is review claim169347's correction made
    structural. The committed intent arrives as an operand: when there is one,
    this resolves NOTHING -- no canonical target, no publication -- and hands
    back the operands built from the child Work the intent already decided, so
    `ManagedPreparation` can recover the published request. Only a first sweep
    reads the Authority's current target and publishes, because only a first
    sweep is deciding anything.
    """

    __slots__ = ("_deployment", "_worker", "_required", "_clock")

    def __init__(self, deployment, *, worker, required_tests):
        self._deployment = deployment
        # THE INTEGRATION WORKER'S OWN CONFIGURED IDENTITIES. Review
        # claim169477: I had used the producer's input-manifest digest as the
        # worker profile, which is a different owner's answer to a different
        # question. The participant, the profile and the policy this child runs
        # under are the ones this deployment configured its integration worker
        # with, and they are read from that document.
        self._worker = worker
        # AND `required_tests` IS `Integration`'s, NOT the deployment's. I
        # called `deployment.required_tests` and it does not exist; the
        # integrator owns that derivation, so it is injected rather than
        # reached for.
        self._required = required_tests
        self._clock = getattr(deployment, "judgment_clock", None) or _now

    def orchestration(self, stage, job):
        """WHICH ORCHESTRATION, answered from the stage alone.

        Cheap on purpose: `ManagedPreparation` reads the committed intent
        before anything is resolved, so this may not resolve anything either.
        One integration stage attempt is one orchestration.
        """
        del job
        return "integration:" + stage["attempt_id"]

    def published_root(self, orchestration_id):
        """Where this orchestration's input is published, and its HOME.

        `compose_preparation_input` requires the destination NOT to exist -- a
        bundle is published once and never appended to -- but its parent must,
        and nothing else creates it. Measured on the real traversal: the first
        managed admission raised `FileNotFoundError` writing into an absent
        `integration-bundles`, so the home is established here and the
        destination is left for the producer to create.
        """
        home = os.path.join(self._deployment.integration_root,
                            INTEGRATION_BUNDLE_HOME)
        os.makedirs(home, exist_ok=True)
        return os.path.join(home, orchestration_id.replace(":", "-"))

    def identity(self, required):
        """What the child's runtime attempt is RECORDED under.

        `_SingleWorker.start` records an attempt from its own configured
        deployment -- adapter, image, profile, policy, input manifest and its
        toolchain -- and this is that same document for the child, read from
        the integration worker's own configuration. Nothing is derived: a
        composition that invented an adapter, an image or a toolchain would be
        recording an attempt about a runtime nobody configured.
        """
        held = self._worker
        manifest = held["input_manifest"]
        del required
        return {"adapter_name": held["adapter_name"],
                "adapter_digest": held["adapter_digest"],
                "profile_digest": held["profile_digest"],
                "input_digest": manifest["manifest_digest"],
                "policy_digest": held["policy_digest"],
                "image_digest": held["image_digest"],
                "toolchain_digest": manifest["toolchain_digest"]}

    def contract(self):
        """The assignment contract this deployment's child Work is created
        under, bound rather than defaulted.

        Review claim169999 measured what defaulting costs: operands omitted it,
        `create_work` took `contract=None`, and the Authority committed a claim
        WITH NO GENERATION. The manager's port owns a CLOSED claim result --
        assignment, the authority's immutable claim event, its authorization
        decision -- and a v11 assignment tuple mints no such event, so the
        operand exists precisely so a composition says which contract it means.

        IT IS THIS DEPLOYMENT'S CONFIGURED ONE and not a constant of mine:
        `baton_v12.authority.identity.V12` is the contract this build's own
        manager fences against, read from that owner rather than spelled here.
        """
        from baton_v12.authority.identity import V12

        return V12

    def apply_task_digest(self):
        """THE STABLE MATERIAL THE APPLY IS ASKED TO EXECUTE, measured.

        Review claim169546 answered the ownership question I returned: the
        digest names STABLE TASK MATERIAL, not the later self-containing
        envelope, so the absent collected digest never made it impossible --
        `managed_task` takes the two separately and capacity binds the
        collected content at admission, not at planning.

        THE MATERIAL IS THIS DEPLOYMENT'S OWN CONFIGURED INTEGRATION WORKLOAD
        DOCUMENT, held as exact immutable bytes. `single_worker._task_bytes`
        reads it once during static configuration -- before the Authority is
        opened, before an offer exists -- and the constructed deployment
        carries the BYTES rather than the path, so what a later apply is asked
        to obey cannot change underneath this measurement.

        AND IT IS THIS WORKER'S OWN, not the producer's. `_served_deployment`
        swaps the producer's manifest and task into the per-Job view so the
        integration role knows which implementation it is integrating; that is
        the material being integrated, not the instructions the apply executes.
        Hashing it here would name the wrong document with a plausible digest.

        ABSENCE REFUSES rather than defaulting: a phase label, a constant, the
        required-test digest or an invented future content digest are none of
        them the material the apply must later obey.
        """
        from baton_v12.contracts import digest_of_bytes

        held = self._worker.get("task_bytes")
        if not isinstance(held, bytes) or not held:
            _refuse("this deployment's integration worker holds no configured "
                    "task bytes; the apply phase is planned under the digest "
                    "of the material it will be asked to execute, and there "
                    "is none to measure",
                    category="refused", code="capability")
        return digest_of_bytes(held)

    def required(self, stage, job_id):
        """The required-test selection, from the INTEGRATOR's derivation."""
        del stage
        return self._required(job_id)

    def harness_digest(self, accepted, line):
        from baton_v12.contracts import digest_of_bytes

        place = review_cycles.line_git(line["line_path"]) or line["source_path"]
        answer = _export_run(_kind_argv("worktree", place, "show", accepted["evidence"]["head"] + ":harness.py"),
                             directory=place)
        if answer["returncode"] != 0:
            _refuse("the accepted candidate has no preparation harness.py", category="refused", code="precondition")
        return digest_of_bytes(answer["stdout"])

    def request(self, orchestration_id, accepted, line, job_id, required,
                stage, job):
        """The request as it goes IN to publication -- with no input digest.

        That member is `compose_preparation_input`'s answer, not an operand:
        supplying one would assert a measurement this composition did not take.
        """
        from baton_v12.integration import managed_execution
        from . import integration_worker

        deployment = self._deployment
        return {
            "schema": managed_execution.REQUEST_SCHEMA,
            "orchestration_id": orchestration_id,
            "canonical_target_id": (
                _global(deployment, "canonical_target_id",
                        "canonical target") if job_id is None
                else deployment.target_for(job_id)),
            "job_id": job_id, "line_id": line["line_id"],
            "source_proposal_id": deployment.published_proposal(accepted),
            "source": {"base": accepted["evidence"]["base"],
                       "candidate": accepted["evidence"]["head"],
                       # PINNED HERE AND NEVER AGAIN. A first sweep reads the
                       # Authority's canonical target once; every later sweep
                       # recovers this document instead of asking again.
                       "target_revision": _authority_read(
                           "the canonical target",
                           lambda: deployment.authority.canonical_target())},
            "authority": {
                "path_set_digest": accepted["evidence"]["path_set_digest"],
                "test_scope_digest": required["task_digest"]},
            "harness_digest": self.harness_digest(accepted, line),
            # THE INTEGRATION WORKER'S OWN CONFIGURED PROFILE, not the
            # producer's input-manifest digest -- a different owner's answer
            # to a different question, which is what review claim169477
            # refused.
            "profile_digest": self._worker["profile_digest"],
            "execution_limits": self.limits(stage, job, job_id),
            "commands": list(integration_worker.CAUSAL_COMMANDS)}

    def limits(self, stage, job, job_id):
        """The Job's own admitted configuration, travelling with the work.

        EVERY OPERAND THE READER REQUIRES, and review claim169477 measured the
        alternative: I called it positionally and it takes four keyword-only
        operands, so it raised `TypeError` at the first real call. The attempt
        and the two runtime digests are the stage's and the Job's own, read
        here rather than defaulted.
        """
        from baton_v12.job_manager import execution_limits

        if job_id is None:
            return execution_limits.resolved({}, 1)
        reader = single_worker.job_execution_reader(self._deployment.jobs)
        context = reader(job_id=job_id, attempt_id=stage["attempt_id"],
                         runtime_input_digest=job["input_digest"],
                         runtime_policy_digest=job["policy_digest"])
        if context is None:
            return execution_limits.resolved({}, 1)
        return context.get("execution_limits") or execution_limits.resolved(
            {}, 1)

    def __call__(self, stage, job, intent):
        """THE BRANCH IS FIRST, and review claim169477 caught me claiming it
        was when it was not: `line`, the accepted checkpoint and the
        required-test selection all ran BEFORE the intent test, so "resolves
        nothing" was false of my own code. A resumed sweep now reads nothing
        but its own committed decision.
        """
        from . import integration_bundle, integration_worker

        orchestration_id = self.orchestration(stage, job)
        place = self.published_root(orchestration_id)
        if intent is not None:
            # RECOVERED, NOT RESOLVED. The plan the intent committed carries
            # this child's participant and digests, so nothing here asks the
            # line, the checkpoint, the Authority or the Job again.
            return self.resumed(intent, place)
        deployment = self._deployment
        job_id = _bound_id(deployment, stage, job)
        line = (deployment.line() if job_id is None
                else deployment.line_for(job_id))
        accepted = review_cycles.integration_checkpoint(deployment.control,
                                                        line["line_id"])
        if accepted is None:
            _refuse(f"development line {line['line_id']!r} holds no accepted "
                    f"integration checkpoint; a managed preparation runs "
                    f"behind an accepted verdict and never ahead of one",
                    category="refused", code="precondition")
        required = self.required(stage, job_id)
        # PUBLICATION BEFORE INTENT IS A RECOVERY CUT, NOT A COLLISION.
        #
        # Review claim169913 measured it: a sweep that published the immutable
        # input and then failed before committing the intent leaves a bundle
        # with no decision behind it, and the next sweep's
        # `compose_preparation_input` refuses -- correctly, since a bundle is
        # published once and never appended to. Deleting or rewriting it to get
        # past that would destroy the one durable record of what was asked. So
        # an existing publication is RECOVERED and reused.
        # AN ABSENT DESTINATION IS "NOTHING PUBLISHED", and it is asked for
        # separately because the reader deliberately does NOT say so: an absent
        # directory refuses at its reachability boundary, which is the right
        # answer when a committed intent expected a publication and the wrong
        # one on a first sweep that has published nothing yet. Measured: the
        # first managed admission refused "not reachable" on every tick.
        held = (integration_bundle.published_preparation_request(place)
                if os.path.isdir(place) else None)
        if held is None:
            published = integration_bundle.compose_preparation_input(
                place, request=self.request(orchestration_id, accepted, line,
                                            job_id, required, stage, job),
                runner=_export_run,
                repository=review_cycles.line_git(line["line_path"]) or line["source_path"])
        else:
            published = {"request": held,
                         "input_digest": held["input_digest"]}
        return integration_worker.preparation_operands(
            orchestration_id=orchestration_id,
            execution_work_id=integration_worker.preparation_child_work(
                deployment.jobs.authority_uuid, orchestration_id),
            execution_route=PREPARATION_ROUTE,
            participant=self._worker["participant"], accepted=accepted,
            proposal_id=deployment.published_proposal(accepted),
            canonical_target_id=published["request"]["canonical_target_id"],
            job_id=job_id, line_id=line["line_id"],
            target_revision=published["request"]["source"]["target_revision"],
            test_scope_digest=required["task_digest"],
            harness_digest=published["request"]["harness_digest"],
            profile_digest=self._worker["profile_digest"],
            policy_digest=self._worker["policy_digest"],
            profile_name=self._worker["profile_name"],
            apply_task_digest=self.apply_task_digest(),
            limits=self.limits(stage, job, job_id), published=published,
            published_root=place,
            accept=None,
            identity=self.identity(required), contract=self.contract())

    def resumed(self, intent, place):
        """The operands a RESUMED sweep admits with, from the intent alone.

        Its committed plan already names this child's participant and digests,
        so they are read back rather than re-derived; the request, its digest
        and its input digest are left for `ManagedPreparation._recovered` to
        take from the durable publication.
        """
        from . import integration_worker

        planned = [one for one in intent["plan"]
                   if one["phase"] == integration_worker.PREPARATION_PHASE]
        if len(planned) != 1:
            _refuse(f"the committed intent for "
                    f"{intent['orchestration_id']!r} names "
                    f"{len(planned)} preparation phases; a resumed sweep "
                    f"recovers one decision",
                    category="integrity", code="schema")
        [held] = planned
        applying = [one for one in intent["plan"] if one["phase"] == "apply"]
        return {"orchestration_id": intent["orchestration_id"],
                "execution_work_id": intent["execution_work_id"],
                "execution_route": intent["execution_route"],
                "participant": held["participant"],
                "execution_attempt_id": held["execution_attempt_id"],
                "execution_offer_id": held["execution_offer_id"],
                "apply_task_digest": (applying[0]["task_digest"] if applying
                                      else self.apply_task_digest()),
                "profile_digest": held["profile_digest"],
                "policy_digest": self._worker["policy_digest"],
                "profile_name": self._worker["profile_name"],
                "published_root": place,
                "accept": None,
                "identity": self.identity(None),
                # AND ON RECOVERY TOO. A resumed sweep whose creation replays
                # must replay under the SAME contract; a differing one is an
                # operation collision, which is the protection working rather
                # than a nuisance.
                "contract": self.contract(),
                "request": None, "task_digest": None, "input_digest": None}


class PreparationRuntime:
    """Compose one ordinary child runtime; consume only its retained result."""

    def __init__(self, deployment, worker, authority, provider, engine_run, clock, admission_gate=None):
        self.deployment = deployment
        # 05U round 3 (U1): the child is its own physical attempt on this
        # worker, so its fresh admission and its delivery pass the pause gate
        # even inside the parent's reservation.
        self.admission_gate = admission_gate
        self.worker = worker
        self.authority = authority
        self.provider = provider
        self.engine_run = engine_run
        self.clock = clock
        self.operations = {}

    def configure(self, held):
        import copy
        from baton_v12.contracts import digest, digest_of_bytes
        from baton_v12.worker_manager import source_boundary

        manifest = copy.deepcopy(self.worker["input_manifest"])
        manifest["work_ref"]["work_id"] = held["execution_work_id"]
        body = json.dumps(held["request"], sort_keys=True).encode()
        manifest["human_contract"] = dict(
            manifest["human_contract"], artifact_id=held["execution_work_id"],
            locator="artifact://contracts/" + held["execution_work_id"],
            bytes=len(body), content_digest=digest_of_bytes(body))
        output = manifest["outputs"][0]
        manifest["outputs"] = [dict(output, name=name, path=name, type="directory-result", required=True)
                               for name in ("preparation-report", "prepared-candidate", "prepared-objects")]
        manifest["sources"][0]["consumption"] = source_boundary.source_consumption("generic")
        manifest.pop("manifest_digest")
        manifest["manifest_digest"] = digest(manifest)
        given = dict(self.worker, input_manifest=manifest, task_bytes=body,
                     source_nomination=source_boundary.nominate_source(held["published_root"]))
        # W285465 review 2026-09-28T11-36-45Z: THE JOB'S IDENTITY AND THE RUNTIME MANIFEST'S ARE
        # DIFFERENT FACTS, and conflating them is the production mismatch the reviewer traced.
        #
        # `input_digest` below is the EXACT RUNTIME MANIFEST digest: the publication and the
        # recovery branch above both mean that one, and the attempt identity is bound to it. What
        # a JOB names is W202663's Job-scoped PROJECTION -- one value across workers that select
        # different images -- and `single_worker._matches` requires precisely that. Passing the
        # whole digest as the Job input made every admit refuse with "this Job names the whole
        # runtime manifest digest", which is that rule working on the wrong operand.
        #
        # So the projection is derived HERE, from this worker's own manifest, and carried beside
        # the runtime identity rather than replacing it. Nothing is rewritten: the retained
        # submission, the publication and the attempt identity keep the values they had.
        return dict(held, input_digest=manifest["manifest_digest"],
                    job_input_digest=single_worker.offered_job_input(
                        self.deployment.control, held["execution_offer_id"],
                        manifest, "this preparation worker's configured input"),
                    # W285465 per tuner 295684 and review 2026-09-28T13-51-13Z: THE APPLY PHASE
                    # IS JOB-FACING TOO. This named the ordinary worker manifest's whole digest,
                    # which the apply plan member then carried -- the same conflation the
                    # preparation phase had. The apply member names that manifest's Job-scoped
                    # projection, and the runtime digest stays beside it for the record.
                    # 02O: the Job's RECORDED identity when it names this
                    # manifest (a Job created before the projection changed).
                    apply_input_digest=single_worker.recorded_job_input(
                        self.deployment.integration_served(
                            held["request"]["job_id"])["input_manifest"],
                        job_of(self.deployment.jobs, held["request"]["job_id"])["input_digest"],
                        "this Job's ordinary worker input"),
                    apply_runtime_input_digest=self.deployment.integration_served(held["request"]["job_id"])["input_manifest"]["manifest_digest"],
                    retention_policy_digest=given["retention_policy_digest"],
                    identity=dict(held["identity"], input_digest=manifest["manifest_digest"]),
                    runtime_configuration=given)

    def close(self):
        for operations in self.operations.values():
            operations.close()
        self.operations.clear()

    def parent_ready(self, held, stage, job):
        from baton_v12.integration.reconciliation import retained_managed_preparation, managed_result_of
        from baton_v12.job_manager.integration_capacity import integration_capacity_of

        result_id = held["orchestration_id"]
        preparation = retained_managed_preparation(self.deployment.integration, result_id)
        capacity = integration_capacity_of(self.deployment.jobs, result_id)
        members = {one["phase"]: one for one in capacity["members"]}
        if members["prepare"]["state"] != "ended" or members["prepare"]["outcome"] != "succeeded" or members["apply"]["execution_attempt_id"] != stage["attempt_id"]:
            _refuse("the parent cannot continue before its actual preparation ends")
        if self.authority.assignment_of(preparation["assignment"]["work_ref"]["work_id"]) is not None:
            _refuse("the preparation still holds its child assignment")
        result = managed_result_of(self.deployment.integration, result_id)
        if result["state"] == "blocked":
            from baton_v12.job_manager.integration_capacity import settle_failed_integration
            settle_failed_integration(self.deployment.jobs, self.deployment.control, orchestration_id=result_id, phase="prepare", coordinator=self.deployment.integration)
            _refuse("the preparation failed causal verification; the parent settled exceptionally", category="refused", code="precondition")
        return True

    def _operations(self, held):
        attempt = held["execution_attempt_id"]
        operations = self.operations.get(attempt)
        if operations is None:
            operations = single_worker.worker_operations(
                held["runtime_configuration"], self.deployment.control,
                self.authority, self.provider, engine_run=self.engine_run,
                clock=self.clock, dispose=lambda: None,
                execution_context=single_worker.job_execution_reader(self.deployment.jobs))
            self.operations[attempt] = operations
        return operations

    def _stage(self, held):
        attempt = held["execution_attempt_id"]
        return {"stage_id": attempt, "attempt_id": attempt,
                "offer_id": held["execution_offer_id"],
                "kind": held["runtime_configuration"]["launch_role"],
                "work_id": held["execution_work_id"],
                "profile_name": held["profile_name"],
                "profile_digest": held["profile_digest"],
                "job_id": held["request"]["job_id"]}

    def _inputs(self, held):
        """The operands a JOB is admitted against: the Job-scoped projection, not the manifest.

        W285465 review 2026-09-28T11-36-45Z. `held["input_digest"]` is the exact runtime
        manifest's digest, which the publication and the attempt identity are bound to; a Job
        names that manifest's projection. FAIL-CLOSED on absence: a `held` without the
        projection has not been through `configure`, and admitting it against the runtime digest
        is the mismatch this corrects rather than a fallback worth having.
        """
        return {"input_digest": held["job_input_digest"],
                "policy_digest": held["policy_digest"]}

    def gate(self, held, parent):
        """05U round 3 (U1, U2): the child attempt's pause gate; a WAIT refusal defers the parent's admit."""
        if self.admission_gate is not None:
            self.admission_gate(held["execution_attempt_id"], job_id=held["request"]["job_id"], stage_id=parent["stage_id"])

    def admit(self, held):
        return self._operations(held).admit(self._stage(held), self._inputs(held))

    def adapter(self, held):
        """The CHILD WORKER'S OWN adapter, carrying THIS attempt's deliveries.

        I COMPOSED THIS AS AN OBSERVING ADAPTER AND THAT WAS WRONG. Review
        claim172346 measured the cost: `_adapter(roots, None, None, None)` made
        `OciAdapter._torn_down` and `_launch_ended` take their not-delivered
        branches, so `authorize_failed_start_cleanup` settled and the member
        was ended while the credential root and the launch root both remained
        on disk. My comment said deliveries exist for a start and an ending
        performs none; that omitted RECOVERY and TEARDOWN of the deliveries the
        start had already created. `cleanup=retained` is about result custody
        and authorizes retaining neither of these.

        SO IT IS COMPOSED THE WAY `_SingleWorker.ending` COMPOSES IT, through
        the same owners and nothing new: the roots the launch mounted,
        `_credential` for the delivery -- or the `OrphanTeardown` capability
        when the start committed before its engine call and the materializing
        process is gone -- and `_adopted` for the launch delivery, which ADOPTS
        durable state and never authors a replacement under a container that
        may already hold the mount.
        """
        worker = self._operations(held)._worker
        stage = self._stage(held)
        attempt = held["execution_attempt_id"]
        state = attempt_runtime_of(self.deployment.control, attempt)
        roots = worker._mounted(stage, attempt, checkpoint=False)[0]
        delivery, orphan = worker._credential(attempt, state, roots)
        return worker._adapter(roots, delivery, orphan, worker._adopted(stage))

    def ended_over_temp_space(self, held):
        """05R: END A PREPARATION THE MANAGER FAILED ON ITS TEMP SPACE; answers
        whether it did (False: this preparation has no such failure).

        WHY IT IS AUTOMATIC, when a stopped apply waits for the owner: a
        preparation builds a private candidate. It holds no target lease and
        mounts no target, so nothing needs reconciling, and this is the same
        automatic ending the phase already has for a known failed start.
        Without it every poll is refused by the temp-space gate, the parent
        defers for ever and its reservation is never returned.

        THE ORDINARY OWNERS, IN THE STOPPED-ATTEMPT ORDER, EACH REPLAYABLE:
        the exact container is stopped (05J's stop, asked again while the
        engine has not confirmed it) and measured for the last time; the
        stopped runtime is retired with its credential and launch deliveries
        (`settle_ended_attempt`); and the child's own Authority assignment is
        ended. The caller ends the membership and settles the parent."""
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import assignment_of
        from . import integration_worker

        attempt = held["execution_attempt_id"]
        try:
            if temp_space_ledger.failure_of(self.deployment.jobs, attempt) is None:
                return False
        except ContractRefusal:
            return False  # an id no reservation was ever made under
        operations = self._operations(held)
        worker, stage = operations._worker, self._stage(held)
        state = attempt_runtime_of(self.deployment.control, attempt)
        if state is None or state["runtime_id"] is None:
            return False  # nothing ran: its start failure or its first start is answered by their own owners
        if state["cleanup"] not in ("retained", "complete"):
            report = worker._temp_space_stopped(attempt)
            if not report["confirmed"] or not worker._temp_space_final(attempt):
                from baton_v12.job_manager import temp_space_ledger
                raise temp_space_ledger.refused(
                    "refused", "precondition",
                    f"managed preparation {attempt} failed on its temp space and "
                    + ("its final measurement is not recorded yet" if report["confirmed"] else
                       "the engine has not confirmed its container stopped")
                    + ("" if not report["why"] else f" ({report['why']})")
                    + "; its membership and its parent's reservation are kept. No command is needed: the next "
                      "sweep asks again", temp_space_ledger.automatic_exits("no command is needed: the next sweep asks again"))
            operations.settle_ended_attempt(stage=stage, retire_stopped=True)
        fixed = integration_worker._admissible(assignment_of(self.deployment.control, attempt))
        if self.authority.assignment_of(fixed["work_ref"]["work_id"]) == fixed:
            worker.session.end({"expect": fixed, "operation_id": "preparation.end-over-temp-space:" + attempt})
        worker._temp_space_settled(attempt)
        return True

    def ended_by_cancellation(self, held, reason):
        """06A (owner rules; review r1): THIS PREPARATION'S WORKER, CLEANED UP FROM
        DOCKER'S ANSWER, and the exclusion that ends its membership.

        The preparation runs under its own attempt, and its cleanup is the one
        owner every cancelled attempt has (`single_worker.clean_up_cancelled`):
        Docker is asked which containers carry its labels, what is listed is
        stopped and removed by its id, and only Docker listing none releases
        its custody -- whether or not its start ever named a runtime, so a
        start whose reply was lost is never a permanent hold. An attempt that
        never asked Docker for anything is fenced and settled by the
        pre-attach owners. Anything Docker has not answered yet raises a
        nondurable refusal: pending, asked again on the next tick. Answers
        `runtime-destroyed`, or `fenced-before-start` when no runtime was ever
        named."""
        from baton_v12.worker_manager import assignment_of
        from . import integration_worker

        attempt = held["execution_attempt_id"]
        operations = self._operations(held)
        worker, stage = operations._worker, self._stage(held)
        control = self.deployment.control
        state = attempt_runtime_of(control, attempt)
        if state is None or state["execution_runtime"] == "not-started":
            if state is None:
                worker.fence_unstarted_attempt(stage, reason=reason)
            if attempt_runtime_of(control, attempt)["cleanup"] not in ("retained", "complete"):
                worker.settle_prelaunch_custody(stage, reason=reason)
        else:
            answer = worker.clean_up_cancelled(stage, reason=reason)
            if answer["state"] != "released":
                raise ContractRefusal(
                    "refused", "precondition",
                    f"cancelled managed preparation {attempt}: {answer.get('why')}; its capacity stays held and the "
                    f"serving manager asks Docker again on its next tick")
        fixed = integration_worker._admissible(assignment_of(control, attempt))
        if self.authority.assignment_of(fixed["work_ref"]["work_id"]) == fixed:
            worker.session.end({"expect": fixed, "operation_id": "preparation.end-cancelled:" + attempt})
        return "fenced-before-start" if attempt_runtime_of(control, attempt)["runtime_id"] is None else "runtime-destroyed"

    def published_apply(self, orchestration_id):
        """06A (R3): whether this managed apply's publication is a COMPLETED effect:
        the configured target reference actually stands at the revision the
        publication imports. A journalled intent, a membership state or any
        other record is not; a cancellation never undoes a completed one."""
        publication = reconciliation.publication_of(self.deployment.integration, orchestration_id, "apply")
        if publication is None or publication["imported_revision"] == publication["admitted_old_revision"]:
            return False
        target = self.deployment._place("integration_target")["path"]
        reference = self.deployment.given["integration_target_reference"]
        return self.deployment.reconciliation_profile.revision(target, reference) == publication["imported_revision"]

    def _apply_hold(self, stage, orchestration_id):
        """06A: this managed apply's target entry and lease, as the coordinator holds them NOW."""
        from baton_v12.integration import queue

        attempt = stage["attempt_id"]
        lease = queue.lease_of(self.deployment.integration, "managed-lease:" + attempt)
        target_id = None if lease is None else lease["canonical_target_id"]
        if target_id is None:
            try:
                target_id = reconciliation.managed_result_of(self.deployment.integration, orchestration_id)["canonical_target_id"]
            except ContractRefusal:
                return None, None       # no managed result yet: nothing was enqueued for its apply
        entry = None if target_id is None else next(
            (one for one in queue.entries_of(self.deployment.integration, target_id) if one["entry_id"] == "managed-entry:" + attempt), None)
        return entry, lease

    def release_apply_hold(self, stage, orchestration_id, reason, *, published=False, release_held=False):
        """06A (H1): what a cancelled managed apply still holds at its target, released in
        the state the coordinator has it: a queued entry refused, a leased one refused under
        its own live grant (the target stays where it was). Answers what is left:
        `published` (the target carries its publication: never undone, its own recovery
        settles the entry and lease), `held` (an entry held for inspection over a blocked
        target, left for the owner's `attempt end-integration`, which abandons its lease
        under `release_held`), or the entry's state after."""
        from baton_v12.integration import queue

        entry, lease = self._apply_hold(stage, orchestration_id)
        if entry is None:
            return None
        live = lease is not None and lease["state"] == "live"
        if published:
            return "published" if live or entry["state"] in ("queued", "leased") else entry["state"]
        settlement = {"reason": "managed apply cancelled", "detail": {"cancellation": reason}}
        if entry["state"] == "queued":
            queue.refuse_entry(self.deployment.integration, settlement=settlement, canonical_target_id=entry["canonical_target_id"],
                               entry_id=entry["entry_id"], lease_id=None, fence=None)
        elif entry["state"] == "leased" and live:
            queue.refuse_entry(self.deployment.integration, settlement=settlement,
                               **{name: lease[name] for name in ("canonical_target_id", "entry_id", "lease_id", "fence")})
        elif entry["state"] == "held":
            if not live:
                return "abandoned"      # its lease already ended; the target keeps its block
            if not release_held:
                return "held"
            queue.abandon_lease(self.deployment.integration, lease_id=lease["lease_id"], fence=lease["fence"], recovery={
                "attempt_id": lease["attempt_id"],
                "evidence": "attempt end-integration for cancelled Run (" + reason + "): Docker lists no container "
                            "under this attempt's labels and the target reference does not carry its publication"})
            return "abandoned"
        entry, _lease = self._apply_hold(stage, orchestration_id)
        return entry["state"]

    def poll(self, held, parent, job, execution):
        from baton_v12.integration import managed_execution, reconciliation
        from baton_v12.job_manager.integration_capacity import end_integration_execution
        from baton_v12.worker_manager import assignment_of
        from . import integration_worker

        attempt = held["execution_attempt_id"]
        operations = self._operations(held)
        stage, inputs = self._stage(held), self._inputs(held)
        view = operations.observe(stage)
        state = view["runtime"]
        if state is None or state["cleanup"] not in ("complete", "retained"):
            ended = view["start_failure"] if view["start_failure"] is not None else view["preparation_failure"]
            if ended is not None:
                # 05R round 7 (F6): with the remedy the child's record holds, on every admission that meets it.
                raise single_worker.recorded_remedy(ContractRefusal("refused", "precondition", "the managed preparation failed preparation or start"), ended)
            if state is None or state["runtime_id"] is None:
                self.gate(held, parent)  # 05U round 3 (U2): delivered only under the admitted identity
                execution.start(held["orchestration_id"], attempt,
                                lambda: operations.launch(stage, inputs))
            operations.dispatch(stage, inputs)
            operations.refresh_runtime(stage)
            terminal = (operations.observe(stage)["exchange"] or {}).get("terminal")
            if terminal is None:
                return None
            if terminal["ending"] != "answered":
                _refuse("the managed preparation did not answer its command", category="refused", code="precondition")
            operations.conclude(stage, inputs)
        end_integration_execution(self.deployment.jobs, self.deployment.control,
                                  execution_attempt_id=attempt, outcome="succeeded",
                                  exclusion="runtime-destroyed")
        request = held["request"]
        task = managed_execution.managed_task(
            phase="prepare", orchestration_id=held["orchestration_id"],
            canonical_target_id=request["canonical_target_id"],
            execution_attempt_id=attempt,
            assignment=integration_worker._admissible(assignment_of(self.deployment.control, attempt)),
            task_digest=held["task_digest"], input_digest=request["input_digest"],
            harness_digest=request["harness_digest"], execution_limits=request["execution_limits"],
            commands=request["commands"])
        body = self.report(attempt)
        return reconciliation.adopt_prepared_candidate(
            self.deployment.integration, self.deployment.jobs, self.deployment.control,
            orchestration_id=held["orchestration_id"], request=request, task=task,
            report_body=body, authority=self.authority)

    def report(self, attempt):
        from urllib.parse import unquote, urlsplit
        from baton_v12.worker_manager import frozen_output_of
        from baton_v12.worker_manager.intake import intake_receipt_of
        from baton_v12.worker_manager.manifests import load_manifest
        from baton_v12.contracts import digest_of_bytes

        control = self.deployment.control
        frozen = frozen_output_of(control, attempt)
        receipt = intake_receipt_of(control, attempt)
        if frozen is None or receipt is None or receipt["custody"] != "accepted":
            _refuse("a preparation report needs frozen output in accepted custody")
        manifest = load_manifest(control, frozen["manifest_digest"], "resultManifest")
        output = next(one for one in manifest["outputs"] if one["name"] == "preparation-report")
        artifact = next(one for one in receipt["artifacts"] if one["artifact_id"] == output["artifact"]["artifact_id"])
        locator = urlsplit(artifact["custody_locator"])
        if locator.scheme != "file" or locator.netloc or locator.query or locator.fragment:
            _refuse("the preparation consumer requires local accepted report custody")
        entries = [one for one in output["content_manifest"]["entries"] if one["path"] == "report.json"]
        if len(entries) != 1 or entries[0]["bytes"] > single_worker.MAX_CONFIG_BYTES:
            _refuse("the retained preparation needs one bounded report.json")
        fd = os.open(os.path.join(unquote(locator.path), "report.json"), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                _refuse("the retained preparation report is not a regular file")
            body = os.read(fd, entries[0]["bytes"] + 1)
        finally:
            os.close(fd)
        if len(body) != entries[0]["bytes"] or digest_of_bytes(body) != entries[0]["content_digest"]:
            _refuse("the preparation report differs from frozen custody")
        return body


# W161230 A.4: THE CLOSED SELECTION VOCABULARY, and it is closed rather than
# truthy. Review claim169661 measured the alternative: `given.get(...)` accepted
# the STRING "false" as a selection, so a deployment spelling its refusal would
# have been opted in by the spelling. A configuration value is a decision and a
# decision this build cannot place is refused rather than guessed.
PREPARATION_SELECTIONS = (True, False)


def _prepares(given):
    """Whether this deployment selects managed integration preparation."""
    held = given.get("integration_preparation", False)
    if held not in PREPARATION_SELECTIONS or not isinstance(held, bool):
        _refuse(f"a managed preparation selection is one of "
                f"{PREPARATION_SELECTIONS}; this deployment configures "
                f"{held!r}, which this build cannot place",
                category="integrity", code="schema")
    return held


def _integration_operations(given, worker, provider, control_store, authority,
                            *, engine_run, clock, checkpoint, job_store,
                            integrator=None, deployment=None):
    """The integration worker's operations, one held operand set per Job.

    ONE BINDING COMPOSES EXACTLY WHAT IT ALWAYS DID. The one-Job document
    derives nothing and gets the single operations object it has always had,
    so every accepted case reaches the same composition byte for byte; a `/2`
    document binding one Job likewise gets one, because there is nothing to
    select among.

    A PARTIAL COMPOSITION RELEASES WHAT IT ALREADY BUILT, for
    `operations_from`'s own reason: a composer that leaked the first Job's
    operations while refusing the second would leave handles nobody holds a
    reference to.
    """
    composed = []
    tasks = single_worker.job_task_reader(job_store)
    try:
        for binding in given["job_bindings"]:
            composed.append((binding["job_id"], single_worker.worker_operations(
                _served_deployment(
                    given, worker, binding, tasks(job_id=binding["job_id"]),
                    cap=tasks.candidate_cap(binding["job_id"]), outputs=tasks.outputs(binding["job_id"])),
                control_store,
                authority, provider, engine_run=engine_run, clock=clock,
                checkpoint=checkpoint, dispose=lambda: None,
                # W156162: EVERY JOB-BOUND FACTORY GETS THE READER. Review
                # 2026-09-13T02:10:47Z: a default of `None` is a composition
                # with no Job behind it, and reading that as "this Job
                # configured nothing" would be a silent legacy fallback for a
                # Job that configured a ceiling.
                execution_context=single_worker.job_execution_reader(
                    job_store))))
    except BaseException:
        for _job_id, one in composed:
            one.close()
        raise
    # W161230 A.4: AND THE SELECTED RESERVED-BEFORE-PARENT-OFFER WRAPPER.
    #
    # `PooledManagerOperations.admit` reserves the allocation and only then
    # calls the selected worker's `admit`, so wrapping the worker here is the
    # one place where the reservation exists and the parent offer does not.
    # Review claim168871 corrected my earlier proposal to do this at
    # `Integration.reconciled`: `manager._launch` drives only stages already
    # `claimed`, so by then the parent holds this principal's one Authority
    # slot and the child preparation could never be claimed beside it.
    #
    # IT IS TRANSPARENT UNTIL A DEPLOYMENT SELECTS PREPARATION. No managed
    # preparation is composed yet, so every existing deployment gets the
    # operations it always had, method for method -- the wrapper forwards.
    # That is what makes wiring the seam now safe rather than a migration.
    from . import integration_worker

    # W161230 A.4: THE MANAGED PREPARATION, when this deployment can supply
    # every owner it needs. `integrator` answers the required tests and
    # `deployment` holds the stores, the integration root and the readers;
    # without either there is nothing to resolve from, and the wrapper stays
    # transparent rather than half-composed.
    # AND IT IS SELECTED, NOT MERELY AVAILABLE. Measured: constructing it
    # whenever the owners existed made EVERY integration stage defer its
    # parent, breaking forty-four direct and legacy cases in one run. The
    # transparency I claimed for the wrapper is only true if nothing engages
    # until a deployment ASKS for managed preparation, so the selection is an
    # explicit configured member and its absence is the ordinary path.
    #
    # AND THE WHOLE OF THE REST RELEASES WHAT IT BUILT. Review claim169661: the
    # first form wrapped and returned OUTSIDE the guard above, so a refusal
    # while constructing the port left every ordinary operations object that
    # had already been composed with nobody holding a reference to close it.
    # `operations_from`'s rule applies to the whole composition, not to its
    # first half.
    try:
        preparation = None
        if _prepares(given):
            if integrator is None or deployment is None:
                _refuse("this deployment selects managed integration "
                        "preparation and supplies no integrator or serving "
                        "deployment to resolve it from; a selected path that "
                        "silently became the ordinary one would run the "
                        "unmanaged branch under a managed configuration",
                        category="refused", code="capability")
            resolver = PreparationResolver(
                deployment, worker=worker["deployment"],
                required_tests=integrator.required_tests)
            preparation = integration_worker.ManagedPreparation(
                jobs=deployment.jobs, control=control_store,
                authority=authority,
                port=integration_worker.authority_port(
                    authority, worker["deployment"]["participant"]),
                # THE DEPLOYMENT'S OWN BEARER MINT, not a second one.
                mint_bearer=single_worker._bearer,
                orchestration=resolver.orchestration, operands=resolver,
                runtime=PreparationRuntime(deployment, worker["deployment"],
                                           authority, provider, engine_run, clock,
                                           admission_gate=account_identities.gate(
                                               deployment.jobs, worker["deployment"], worker_id=worker["worker_id"],
                                               role="integration preparation", pooled=True)))
        held = [(job_id,
                 integration_worker.PreparationAdmission(one, preparation))
                for job_id, one in composed]
    except BaseException:
        for _job_id, one in composed:
            one.close()
        raise
    if len(held) == 1:
        return held[0][1]
    return _PerJobIntegration(dict(held), stage_of=lambda attempt_id: _allocated_stage(job_store, attempt_id))



def provider_separation(workers):
    selections = [one["deployment"].get("provider_contract", {}).get("selection")
                  for one in workers if one["role"] in ("implementation", "review", None)]
    if not selections or any(one is None for one in selections):
        return SEPARATION_CLASS  # Legacy, with its recorded identity unchanged.
    if len({one["provider"] for one in selections}) > 1:
        return "provider-diverse"
    if len({one.get("requested_model") for one in selections}) > 1:  # 09Y: a model-free worker names none
        return "same-provider/different-model"
    return "same-provider/same-model-fresh-context"


def assignment_selection(jobs, attempt_id, given):
    """084T: THE SELECTION one assignment runs -- the tier map's its reservation read (`cost_tier.assigned_selection`),
    else the worker's own composed selection (GIVEN, its deployment) -- what its context delivers and (084E1) what an
    approved continuation's launch is checked against."""
    from baton_v12.job_manager import cost_tier
    return (cost_tier.assigned_selection(jobs, attempt_id)
            or ((given or {}).get("provider_contract") or {}).get("selection"))


def worker_accounts(deployment):
    """THE ONE READING of the accounts a worker delivers: its credential-source references, sorted (`worker_identity`;
    09Y: `pool check`'s worker line)."""
    return sorted({str(slot.get("reference")) for slot in ((deployment or {}).get("credential_profile") or {}).values()
                   if type(slot) is dict and slot.get("reference")})


def worker_identity(worker, catalog=None, destination=None):
    """05C (SCH-3b): vendor, family and model from the catalog for the worker's
    selected model; account is its credential-source reference(s)."""
    from baton_v12.job_manager import model_catalog
    deployment = worker["deployment"]
    selection = deployment["provider_contract"]["selection"]
    return model_catalog.identity(selection.get("provider"), selection.get("requested_model"),
                                  ",".join(worker_accounts(deployment)) or None, worker["worker_id"], catalog,
                                  level=selection.get("reasoning_level"))


def capture_stopped_turn(store, profile, attempt_id, *, message):
    """06R (DESIGN FILE-3/FILE-4): an attempt whose runtime Docker answered
    gone, by an ending other than the ordinary one, has its development turn's
    files committed by Baton -- as the ordinary ending does for its own, with
    the same vendor-model Author and Model-* trailers
    (`model_attribution.recorded_turn_attribution`).
    No line writer, a non-line path or a turn that changed nothing commits
    nothing; a replay captures again and commits nothing."""
    from baton_v12.worker_manager import review_cycles
    capture = getattr(profile, "capture", None)
    attempt = review_cycles._attempt(store, attempt_id)
    writer = review_cycles.writer_for_attempt(store, attempt_id=attempt_id, generation=attempt["assignment_generation"])
    if capture is None or writer is None:
        return None
    line = review_cycles.line_of(store, writer["line_id"])
    repository = review_cycles.line_git(line["line_path"])
    if repository == line["line_path"] or not os.path.isdir(repository):
        # Not a Baton-made line, or one whose materialization never finished.
        return None
    from baton_v12.worker_manager import model_attribution
    with checkpoint_profiles.attributed(model_attribution.recorded_turn_attribution(store, attempt_id)):
        return capture(line["line_path"], message=message, turn=attempt_id)


def turn_attribution(given, assignment, stage, control=None):
    """06O: who a captured turn is by, from Baton's records and nothing else
    (`model_attribution.turn_attribution`): the selection this assignment ran
    (084B3: the worker's configured provider selection with what the
    attempt's journalled assignment context names, `attribution.assigned_selection`),
    the Work this Run serves and the Run."""
    from baton_v12.job_manager import native_handoffs
    from baton_v12.provider_policy import attribution
    from baton_v12.worker_manager import model_attribution
    attempt_id = (stage or {}).get("attempt_id")
    assigned = (native_handoffs.delivered_selection(control, attempt_id)
                if control is not None and attempt_id is not None else None)
    return model_attribution.turn_attribution(
        attribution.assigned_selection(((given or {}).get("provider_contract") or {}).get("selection"), assigned),
        job=((assignment or {}).get("work_ref") or {}).get("work_id"), run=(stage or {}).get("job_id"))


def worker_reasoning_level(worker, catalog=None):
    """05Q, 06D: the level a worker names, frozen with its generation;
    None when it names none (level unknown, never a catalog default)."""
    level = ((worker["deployment"].get("provider_contract") or {}).get("selection") or {}).get("reasoning_level")
    return {"level": level, "basis": "configured"} if level else None


def _pool(given, resolved):
    """The immutable pool document this configuration IS.

    ACTIVATED RATHER THAN ASSUMED, and review [P1] is a symptom of not doing
    it: `PooledManagerOperations` refuses unless the operations it is handed
    are exactly the store's own configured `(generation, worker id)` pairs, so
    a composition that never activated a pool could only ever attach to one an
    operator had activated by hand -- which is the ordinary operator
    transition this assembly exists to remove.

    THE LANE IS DERIVED FROM THE ROLE by the scheduler's own rule, quoted
    rather than restated: a review kind is the review lane and everything else
    is the implementation lane, and a worker is eligible for exactly the one
    kind this deployment configured it for.
    """
    from baton_v12.job_manager import model_catalog
    from tools import pool_apply
    # 05C review R2: the release catalog plus this instance's overlay; a
    # catalog fault is a refusal naming the file to correct (round 2).
    try:
        return _pool_with(given, resolved, model_catalog.for_instance(model_catalog.destination_of(given)))
    except model_catalog.CatalogRefusal as refusal:
        raise ContractRefusal("refused", "precondition", str(refusal) + " (instance catalog overlay: "
                              + model_catalog.overlay_path(model_catalog.destination_of(given) or "<instance>")
                              + ")") from None
    except pool_apply.PoolRefusal as refusal:
        # 084T: the instance's pool settings (its tier map) are unreadable; the refusal names the file.
        raise ContractRefusal("refused", "precondition", str(refusal)) from None


def _tier_map(given):
    """084T: the tier map of the instance this configuration belongs to (`pool_apply.tier_map_of`), or None for a
    configuration that names no instance."""
    from baton_v12.job_manager import model_catalog
    from tools import pool_apply
    destination = model_catalog.destination_of(given)
    return pool_apply.tier_map_of(destination) if destination else None


def _pool_with(given, resolved, catalog):
    from baton_v12.job_manager import model_catalog
    workers = []
    for one in given["workers"]:
        deployment = one["deployment"]
        workers.append({**({"provider": deployment["provider_contract"]["selection"]["provider"]} if deployment.get("provider_contract") else {}),
                        # 05C (SCH-3b): the worker's identity, resolved from
                        # the model catalog at activation and frozen in this
                        # generation; nothing persisted earlier is rewritten.
                        **({"identity": worker_identity(one, catalog, model_catalog.destination_of(given))}
                           if deployment.get("provider_contract") else {}),
                        # 05Q: and its reasoning level with its basis.
                        **({"reasoning_level": level} if (level := worker_reasoning_level(one, catalog)) else {}),
                        "worker_id": one["worker_id"],
                        # W385695: AND A PUBLICATION WORKER IS IN THE
                        # PUBLICATION LANE, explicitly. It fell through to
                        # `implementation` here, which is the one mapping
                        # REC-9's contract forbids by name.
                        # 084L (DESIGN SCH-1c storage): A STAGE WORKER (no role) NAMES NO LANE and no eligible
                        # kinds: it serves every template stage (`scheduler.worker_serves`), each allocation in its
                        # stage's lane. A worker with a role keeps its lane (its routes and composition; its kinds
                        # restrict nothing, owner Round 12).
                        "lane": None if one["role"] is None else scheduler.lane_of(one["role"]),
                        "participant": deployment["participant"],
                        "profile_name": deployment["profile_name"],
                        "profile_digest": deployment["profile_digest"],
                        "eligible_kinds": (None if one["role"] is None else ["review", "design-review"]
                                           if one["role"] == "review" else [one["role"]])})
    del resolved
    return {"schema": scheduler.POOL_SCHEMA, "variant": CONFIG_SCHEMA,
            "separation_class": provider_separation(given["workers"]), "workers": workers,
            # 05Q: the catalog's tier scale, start tier and the instance's
            # paths, frozen with the generation: a reservation reads no file.
            # 084T: AND THE INSTANCE'S TIER MAP (`pool set-tier`), so each
            # assignment's model@level is read from this generation, and a map
            # change mints the next one. A worker carries no tier.
            "catalog": model_catalog.frozen(catalog, model_catalog.destination_of(given), _tier_map(given)),
            **({"stage_image_upgrades": given["stage_image_upgrades"]} if given.get("stage_image_upgrades") else {})}


def operations_from(document, job_store, control_store, *, engine_run=None,
                    credential_provider=None, clock=None, checkpoint=None,
                    checkout=None, checkpoint_profile=None,
                    review_verdict=None, integration_port=None, permission_policy=None,
                    lifetime_policy=None):
    """Compose the whole stage deployment, or change nothing at all.

    THE ORDER IS THE CONTRACT, AND REVIEW 2026-09-07T14-12-42Z [P1] IS WHY IT
    IS NOW THIS ONE. It used to run `worker_preflight` before the Authority
    opened, on the reading that preflight is cheap and read-only. It is not:
    it configures the control store's workspace group and storage, certifies a
    runtime profile and constructs a credential home. So a deployment whose
    RECEIPT PARTICIPANT was malformed -- a fault this module can see in the
    document it was handed -- refused only after having configured a control
    store that had never been configured before, and a configuration naming
    the wrong pool generation refused only after ACTIVATING a pool, having
    changed the very thing it then said it would not serve.

    A refusal that has already changed durable state is not a refusal. So
    every check whose answer this module can know without writing anything
    happens first, in one uninterrupted run:

      the document, closed and swept, and every path outside the checkout;
      the Job store's Authority binding, for `single_worker`'s reason -- a
        store's episode identities are derived in its own Authority's
        namespace;
      the checkpoint profile's name against the composed profile's own;
      each configured participant's principal, resolved from the Authority;
      the five sessions, minted and AUTHORIZED in the target Work's scope;
      and the pool generation activation would answer, compared before it is
        asked to answer it.

    ONLY THEN does anything change: the three preflights, the integration
    store, the workers' operations and the pool activation. Opening the
    Authority is deliberately on the early side of that line -- it is a handle
    over a store that must already exist, it writes nothing, and it is the
    only way to ask the identity and capability questions above at all.

    CONSTRUCTION FAILURE RELEASES WHAT IT ALREADY OPENED. A composer that
    leaked an Authority on the fourth of five steps would leave a lock nobody
    holds a reference to, so every partial state is unwound through the same
    `release` the serving loop uses.

    AND IT REPAIRS NOTHING. A refusal here leaves whatever another actor
    already put in these stores exactly as it found it; this module unwinds
    only the handles it opened itself.
    """
    given = held_configuration(document, checkout=checkout)
    if os.path.exists(os.path.join(os.path.dirname(given["state_root"]), "pool-policy-transition.json")):
        _refuse("retry the pending pool transition-policy before dispatch", category="policy", code="denied")
    held = getattr(job_store, "authority_uuid", None)
    if held != given["authority_uuid"]:
        _refuse(f"this Job store is bound to Authority {held!r} and this "
                f"configuration names {given['authority_uuid']!r}",
                category="refused", code="operation-collision")
    for job_id, worker_id in live_unproduced(given, job_store, control_store):
        _refuse(f"Job {job_id!r} binds its source to worker {worker_id!r}, "
                f"which this deployment does not configure as an "
                f"implementation worker, and the Job is not terminal",
                category="refused", code="precondition")
    _context_roots(given, control_store)
    profile = _profile_of(given, checkpoint_profile)
    # W130224 review 2026-09-09T21-58-10Z: THE PORT BINDING IS PROVED HERE,
    # WITH EVERYTHING ELSE THIS MODULE CAN ANSWER WITHOUT WRITING. It used to
    # be resolved beside the composition, which is after `worker_preflight`
    # configured the control store and after the integration store was opened
    # -- so a deployment handed one bare port for two Jobs, or a mapping naming
    # a Job it binds nothing for, refused with durable state already changed.
    # A refusal that has already changed durable state is not a refusal; this
    # function's own opening paragraph says so, and the shape of an injected
    # capability is exactly the kind of fault it can know for free.
    ports = _integration_ports(given, integration_port)

    composed = StageExecution(None, authority=None, integration=None,
                              workers=[], given=given)
    # 02T: the serving loop's observation cache, keyed by this control store's
    # own change watermark. A quiescent attempt's bound observation is reused
    # until the store changes; a live attempt is re-read on every derivation.
    from baton_v12.job_manager import projection_cache
    composed.observation_cache = projection_cache.ObservationCache(
        control_store)
    try:
        composed.authority = Authority.open(
            given["authority_store"],
            expected_authority_uuid=given["authority_uuid"])
        # -- everything below this line still writes nothing ----------------
        resolved = _resolved(composed.authority, given)
        # THE SESSIONS ARE MINTED AND AUTHORIZED BEFORE ANY STORE THEY ACT
        # OVER IS TOUCHED, because a deployment missing a grant discovers it
        # with somebody's candidate already frozen and unacceptable.
        scope = _bound_scope(composed.authority, given)
        # IDLE IS "NO BOUND WORK", whether this deployment configures no
        # capacity at all or configures workers awaiting their first Job
        # (review 2026-11-19T05-33-40Z). A reusable instance is installed
        # with no Job and then configured with workers; nothing is bound, so
        # there is no Work scope, no receipt session to mint or authorize,
        # and -- because a worker's own manifest names the Work it will serve
        # and that Work is created when its first Job binds -- no worker
        # composition to build yet. Minting deployment-scoped sessions would
        # be inventing the grant `_bound_scope` refuses to invent; demanding
        # them in `None` refused the correctly configured idle instance at its
        # first start. The moment a Job is bound the binding is read here, the
        # Work exists, and the receipts are minted and authorized in its own
        # scope before anything is dispatched or published, exactly as before.
        research_capacity = any(worker["role"] == "research" for worker in given["workers"])
        idle = scope is None and not research_capacity
        composed.sessions = None if scope is None else _minted(composed.authority,
                                                      given, scope)
        # NO CAPACITY MEANS NO POOL TO PREDICT OR ACTIVATE. A pool document
        # is a list of workers, and `scheduler.own_pool` refuses an empty one
        # for the good reason that a pool nobody serves from is not a pool.
        # An instance that configures no capacity does not have one at all --
        # so nothing is activated, and `PooledManagerOperations` attaches to
        # exactly what the STORE still requires, which for a fresh instance is
        # nothing and for a store holding live work is a refusal.
        empty = _serves_nothing(given)
        if idle:
            # AT ADMISSION, and before the first durable act below. An instance
            # that cannot serve what is already here must say so rather than
            # start and report nothing -- whether it has no capacity or has
            # capacity it binds no Job for.
            found = unconfigured_work(job_store, control_store)
            if found and empty:
                _refuse_unconfigured(found, "at startup")
            if found:
                _refuse(f"this deployment configures workers but binds no Job, "
                        f"and this instance holds work nobody is bound to "
                        f"serve, so it refuses at startup rather than "
                        f"reporting an idle pool: {'; '.join(found)}. Nothing "
                        f"was expired, abandoned, repaired or executed -- "
                        f"bind the Jobs this work belongs to.",
                        category="refused", code="precondition")
        pool = None if idle else _pool_generation(job_store, given, resolved)
        # -- and everything below this line does ----------------------------
        #
        # `worker_preflight` is the half of a worker deployment the engine,
        # image, network and workspace group can refuse, and it CONFIGURES the
        # control store to do it.
        # 05U round 4 (U2'): each worker's provider is PROVEN PER DELIVERY: it validates an attempt's journalled
        # account selection, and binds the materialization to it, every time a credential is delivered.
        providers = [account_identities.delivery(single_worker.worker_preflight(
            one["deployment"], control_store,
            credential_provider=credential_provider, engine_run=engine_run),
            job_store, one["deployment"], worker_id=one["worker_id"], role="pool worker", pooled=True)
            for one in given["workers"]]
        # THE INCARNATION AND THE CLOCK ARE THE ONES DRIVING THIS RUN, taken
        # from the control store rather than invented. A coordinator opened
        # under a name no other store in this process shares would make its
        # recovery evidence uncorrelatable with the manager's own, and a
        # deployment that built a second clock would have two instant sources
        # a fixture could pin one of.
        # W61599: THE STAGED DEPLOYMENT'S HELPER, admitted through the SAME
        # module-level primitive the bootstrap factory uses. Neither factory
        # has a copy of the rule, which is what makes the exclusion hold when
        # two distinct compositions are built over one control store: the
        # second finds the slot occupied, starts no helper and ingests nothing.
        # It is admitted before the workers because they are handed its
        # enqueue, and `composed.release()` below unwinds it on any failure
        # after this line.
        composed.activity = single_worker.activity_ingestion(control_store,
                                                             clock=clock)
        composed.integration = IntegrationStore.open(
            given["integration_store"],
            incarnation=_incarnation(control_store),
            clock=clock or getattr(control_store, "_now", None) or _now)
        # W103068 review 2026-09-11T02-06-10Z [P1]: THE EFFECTIVE CAPABILITIES,
        # NOT THE RAW KEYWORDS. `factory` calls this with neither, so passing
        # the keywords straight through handed the deployment `None` twice and
        # the constructed port refused for want of an engine -- on the exact
        # entry point that must work by default. The engine runner is resolved
        # through `single_worker`'s own public boundary, so an injected override
        # and the ordinary default converge on one value; the credential
        # provider is the INTEGRATION WORKER'S OWN already-resolved provider,
        # which `worker_preflight` answered above and which is the same object
        # that worker serves its stages with. Neither reaches into private
        # state and neither builds a differently configured source.
        integrator_provider = None
        for one, provider in zip(given["workers"], providers):
            if one["role"] == "integration":
                integrator_provider = provider
        deployment = StageDeployment(
            given, control=control_store, jobs=job_store,
            authority=composed.authority, integration=composed.integration,
            profile=profile, sessions=composed.sessions,
            verdict=review_verdict,
            engine_run=single_worker.effective_engine_run(engine_run),
            credential_provider=integrator_provider, clock=clock)
        verifier_ports = {}
        if given.get("private_verifier") is not None:
            from tools.private_verifier_storage import deployment_ports
            verifier_ports = deployment_ports(given["private_verifier"], deployment=deployment)
            deployment.private_verifier = verifier_ports["service"]
        composed.deployment = deployment
        for judges in (given.get("result_judgment_workers") or {}).values():
            for one in judges.values():
                deployment.judgment_providers[one["worker_id"]] = account_identities.delivery(single_worker.worker_preflight(
                    one["deployment"], control_store,
                    credential_provider=credential_provider, engine_run=engine_run),
                    job_store, one["deployment"], worker_id=one["worker_id"], role="derived-result judgment", pooled=False)
        # W103068: AND THE CONFIGURED TARGETS ARE ADOPTED. This is the first
        # act after the coordinator is open, and it is here rather than in the
        # integration branch because a target is deployment configuration: a
        # composition that only adopted a target when some Job reached
        # integration would leave the operator's own `status` unable to name
        # what this deployment was configured to write to.
        deployment.activate_targets()
        composed.publication = deployment.publication
        composed.integration_profile = deployment.integration_profile
        composed.integrator = Integration(deployment, ports)
        # NO WORKER COMPOSITION WHILE NOTHING IS BOUND: each ordinary worker's
        # preflight ran above (engine, image, network, workspace group, control
        # store), and its composition -- which proves the Work its manifest
        # names -- is built once a Job binds that Work.
        for one, provider in zip(given["workers"], [] if idle else providers):
            if one["role"] == "integration":
                # W130216: THE INTEGRATION ROLE IS COMPOSED PER BOUND JOB.
                # One worker, one actor and one capacity; the Work and the
                # submitted input it holds a stage to are the Job's own. See
                # `_served_deployment`, which `_job_workers` reads for the
                # same answer so admission and this provider cannot disagree.
                operations = _integration_operations(
                    given, one, provider, control_store, composed.authority,
                    engine_run=engine_run, clock=clock, checkpoint=checkpoint,
                    job_store=job_store,
                    # W161230 A.4: THE RESOLVER IS COMPOSED HERE BECAUSE HERE
                    # IS WHERE ITS OWNERS EXIST. `composed.integrator` owns
                    # `required_tests`, and `one["deployment"]` is the
                    # INTEGRATION worker's own configuration -- its actual
                    # apply workload bytes, kept separate from the producer's
                    # per-Job material that `_served_deployment` swaps in.
                    integrator=composed.integrator, deployment=deployment)
                # W103068: AND THE DEPLOYMENT LEARNS ITS INTEGRATION CAPACITY.
                # An integration runtime port is composed over this worker's own
                # held operands, and it cannot be composed until an accepted
                # review exists -- so what the composition keeps is the capacity
                # itself rather than a port built too early.
                deployment._integration_operations = operations
            elif one["role"] == PUBLICATION_ROLE:
                # W385695 / REC-9: THE DETERMINISTIC PUBLICATION WORKER, on
                # the ordinary worker lifecycle with its own stage owner.
                #
                # THE SAME `worker_operations` EVERY OTHER ROLE GETS, composed
                # by `publication_worker.publication_operations` with
                # `PublicationStage` as the mount and the ending. No provider
                # is composed in: the preflight refused a publication worker
                # that declares a credential slot, so `provider` is never
                # asked.
                #
                # AND THE ENDING PORT IS THIS DEPLOYMENT'S OWN SESSIONS. A
                # recovery reuses the failed Job's open Work, whose assignment
                # the failed producer may still hold; the only session that
                # can end it is that producer participant's, and this
                # composition already minted it for its implementation
                # workers. The port is handed a LOOKUP over exactly those
                # held sessions -- it mints nothing, and answers `None` for a
                # participant this deployment does not serve, which the port
                # turns into the typed capability refusal.
                from tools import publication_worker
                from tools.fresh_attempt_ports import (HostExclusion,
                                                       instance_identity)
                from tools.publication_ports import HostOutput, PriorAssignment

                identity = instance_identity(
                    os.path.dirname(given["state_root"]))
                # ONE HELD OPERAND SET PER BOUND RECOVERY (review
                # 2026-11-23T18-55-03Z R3). The installed worker names the
                # Work it was installed against; a recovery runs on the
                # original Job's Work under the original Job's task, so the
                # document each is served under is derived here by
                # `_served_deployment` -- the same call `servable_workers`
                # makes and the same identity the admission submitted under.
                # ONLY RECOVERIES ARE DERIVED FOR: an ordinary Job has no
                # publication stage, and which bound Jobs are recoveries is
                # the recovery owner's committed lineage, not a guess from a
                # name.
                from baton_v12.job_manager import publication_recovery

                tasks = single_worker.job_task_reader(job_store)
                recoveries = {
                    binding["job_id"]: _served_deployment(
                        given, one, binding,
                        tasks(job_id=binding["job_id"]))
                    for binding in given["job_bindings"]
                    if binding["job_id"] is not None
                    and publication_recovery.prior_job_of(
                        job_store, binding["job_id"]) is not None}
                operations, publishing = \
                    publication_worker.publication_operations(
                        one["deployment"], jobs=job_store,
                        control=control_store, authority=composed.authority,
                        provider=provider, served=recoveries,
                        host=HostOutput(control_store, identity),
                        exclusion=HostExclusion(control_store,
                                                identity=identity),
                        identity=identity, engine_run=engine_run,
                        clock=clock, lifetime_policy=lifetime_policy,
                        dispose=lambda: None,
                        works=_works_served(given, one),
                        ending=PriorAssignment(
                            composed.authority, identity,
                            sessions=_held_producer_sessions(deployment)))
                composed.recovery_publication = publishing.seam
            else:
                # W363066: AND THE PER-JOB TASK READER, for both ordinary
                # roles. The worker's configuration stays the installed one --
                # shared, immutable, one handle per worker -- and the task a
                # particular stage is served is composed per stage from this
                # reader. That is what delivers the requested task without
                # making the implementation and review workers per-Job
                # capacities, which they are not.
                operations = single_worker.worker_operations(
                    one["deployment"], control_store, composed.authority,
                    provider, engine_run=engine_run, clock=clock,
                    checkpoint=checkpoint, permission_policy=permission_policy,
                    lifetime_policy=lifetime_policy,
                    job_task=single_worker.job_task_reader(job_store), worker_id=one["worker_id"],
                    works=_works_served(given, one),
                    sessions=StageSessions(deployment, role=one["role"]) if one["role"] == "research" else None,
                    stage=(None if one["role"] == "research" else
                           StageWorkerComposition(deployment, worker_id=one["worker_id"], given=one["deployment"],
                                                  role=one["role"])
                           if scheduler.template_role(one["role"]) else StageComposition(deployment, role=one["role"],
                                           worker_id=one["worker_id"], given=one["deployment"])),
                    # W156162: the same reader every Job-bound factory gets.
                    execution_context=single_worker.job_execution_reader(
                        job_store),
                    # W61599: ONE HELPER PER DEPLOYMENT, SHARED BY ITS WORKERS.
                    # Ownership is at the deployment rather than at the worker
                    # -- `worker_operations` is per pooled worker and could not
                    # own a per-deployment handle -- so what each worker gets is
                    # the enqueue and never the helper.
                    activity=None if composed.activity is None
                    else composed.activity.enqueue,
                    # ONE AUTHORITY, RELEASED ONCE. A worker that disposed the
                    # shared handle would take the other two down with it.
                    dispose=lambda: None)
            composed.workers.append(dict(one, operations=operations))
        generation = (None if idle else
                      scheduler.activate_pool(job_store, pool,
                                              resolved, admission_drain.observer(control_store))["generation"])
        if not idle and generation != given["pool_generation"]:
            # THE ACCEPTED OPERATION'S OWN ANSWER, KEPT. `_pool_generation`
            # above predicts this from the same durable state and refuses
            # before the activation; this compares what actually happened, so
            # a prediction that ever drifts from the scheduler's rule is
            # caught here rather than trusted.
            _refuse(f"this store's active pool generation is {generation} and "
                    f"the configuration names {given['pool_generation']}; a "
                    f"deployment resuming against a pool that has moved on "
                    f"refuses rather than serving under a generation nobody "
                    f"configured", category="refused",
                    code="operation-collision")
        if idle:
            composed.no_capacity_stores = (job_store, control_store)
        # W385623 / REC-8: THE DECLARED ANALYSIS SEAM, composed last and only
        # when one is configured. Its provider runs the SAME preflight every
        # other worker in this deployment runs -- engine, image, network,
        # workspace group, control store -- through the accepted parameterized
        # half rather than a second opinion about any of them.
        #
        # ABSENT MEANS ABSENT: `composed.recovery_analysis` stays `None`, the
        # Job manager's pass is never reached, and no retained failure is
        # observed because no analyst was declared to observe it.
        analyst = given.get("analysis_worker")
        if analyst is not None:
            composed.recovery_analysis = RecoveryAnalysis(
                analyst, control=control_store, authority=composed.authority,
                provider=account_identities.delivery(single_worker.worker_preflight(
                    analyst["deployment"], control_store,
                    credential_provider=credential_provider,
                    engine_run=engine_run),
                    job_store, analyst["deployment"], role="recovery analysis", pooled=False,
                    worker_id=str(analyst.get("worker_id") or analyst["declaration"]["worker_id"])),
                jobs=job_store, engine_run=engine_run, clock=clock)
        if given.get("recovery_verification") is not None:
            from tools.recovery_execution import verification_seam
            composed.recovery_verification = verification_seam(
                dict(given["recovery_verification"],
                     instance=os.path.dirname(given["state_root"]),
                     control_handle=control_store,
                     private_verifier=verifier_ports.get("service"),
                     managed_request_for=verifier_ports.get("retained_request_for"),
                     clock=clock or getattr(control_store, "_now", None) or _now))
        # 05U: freeze every configured execution's canonical broker accounts for the pause filter
        # (round 3: the analyst and the judges beside the pool too).
        account_identities.freeze(job_store, given, source="deployment")
        composed.pooled = PooledManagerOperations(
            job_store,
            {} if idle else _attached_workers(job_store, generation,
                                              composed.workers),
            # NOTHING ATTACHED, NOTHING RESOLVED FOR IT: the scheduler holds
            # the principal map to exactly the attached pairs' participants,
            # which for an idle pool is nobody. The configured workers' own
            # principals were still proved above by `_resolved`.
            resolved_principals={} if idle else resolved,
            independence=_job_eligibility(composed), authority=composed.authority)
        return composed
    except BaseException:
        composed.release()
        raise


def _attached_workers(job_store, generation, workers):
    """The scheduler's own required (generation, worker id) pairs, attached.

    W202663 D9, measured installed (claim219702): attachment requires the
    ACTIVE generation's pairs AND live prior generations' pairs --
    `scheduler._required_workers` counts `reserved` and `recovery-required`
    allocations -- but this composer attached only the active generation, so
    a deployment holding a HELD episode from a retired generation refused at
    start and the pool could never advance over exactly the episodes
    report-and-hold exists to retain.

    WHO ANSWERS FOR A LIVE PRIOR PAIR IS THE SAME WORKER, in this composed
    membership -- D7/review209188: observe and refresh adopt each worker's
    OWN launch home, role and manifest context, so workers are not
    interchangeable and only the same-named worker's operations can read its
    history. A live prior pair whose worker this deployment no longer
    composes refuses by name BEFORE any stage operation, which is the same
    fail-closed answer the scheduler gives an unprovable attachment.
    """
    from baton_v12.contracts.errors import name_value
    from baton_v12.job_manager import scheduler

    by_name = {one["worker_id"]: one["operations"] for one in workers}
    attached = {(generation, one["worker_id"]): one["operations"]
                for one in workers}
    for row in scheduler._required_workers(job_store):
        key = (row["generation"], row["worker_id"])
        if key in attached:
            continue
        operations = by_name.get(row["worker_id"])
        if operations is None:
            _refuse(f"generation {row['generation']}'s worker "
                    f"{name_value(row['worker_id'])} still holds a live "
                    f"allocation and this deployment no longer composes a "
                    f"worker of that name; attachment refuses rather than "
                    f"serving its history with another worker's context",
                    category="refused", code="operation-collision")
        attached[key] = operations
    return attached


def _pool_generation(job_store, given, resolved):
    """Which generation `activate_pool` WOULD answer, decided before it acts.

    REVIEW 2026-09-07T14-12-42Z [P1]: the configured generation was compared
    against the activation's answer, so a store with a fresh Job database and
    a configuration naming generation 4 refused for the mismatch -- with the
    pool it claimed not to serve now activated at generation 1. The refusal
    had already changed the thing it refused over.

    The scheduler's rule is read from the store rather than restated: an
    absent pool means the next activation mints generation 1, the ACTIVE
    generation's digest matching this document means the activation is a
    revalidation of it, and any other document -- including a deliberate
    return to a historical one -- is the next generation. `own_pool` runs
    here too, so a malformed pool is refused while nothing has been written.

    ANSWERS THE OWNED DOCUMENT, so the activation below and this comparison
    are over the same bytes rather than over two constructions of them.
    """
    pool = scheduler.own_pool(_pool(given, resolved))
    active = scheduler.active_generation(job_store)
    if active is None:
        would = 1
    elif active["digest"] == digest(pool):
        would = active["generation"]
    else:
        would = active["generation"] + 1
    if would != given["pool_generation"]:
        _refuse(f"activating this deployment's pool would answer generation "
                f"{would} and the configuration names "
                f"{given['pool_generation']}; a deployment resuming against a "
                f"pool that has moved on refuses before it activates one "
                f"rather than after. If this pool changed because the runtime "
                f"or the model catalog changed (05C), re-derive the configured "
                f"generation and start again: `baton-v12-stack pool refresh "
                f"--instance <instance.json>`", category="refused",
                code="operation-collision")
    return pool


def _resolved(authority, given):
    """Every configured participant's principal, resolved from the Authority.

    NOT FROM THE DOCUMENT. A deployment that answered this from its own
    configuration would be proving the pool against the thing it is trying to
    check, and `PooledManagerOperations` takes this precisely so an endpoint
    that has come to mean another principal refuses at attachment rather than
    at the first operation that happens to compare.

    REVIEW 2026-09-07T14-12-42Z [P1]: this ran after the three preflights had
    configured a control store, because it read the constructed operations
    rather than the held configuration. It takes the document instead, so the
    identity questions are answered while nothing has been written -- and it
    compares each worker's CONFIGURED principal here, which is the same
    refusal `worker_operations` makes later, at the moment the message is
    still about a configuration rather than about a launch.
    """
    resolved = {}
    for one in given["workers"]:
        deployment = one["deployment"]
        who = deployment["participant"]
        principal = _authority_read(
            f"the {one['role']} worker's participant {who!r} is not one this "
            f"Authority resolves",
            lambda who=who: authority.principal_of(who))
        if principal != deployment["principal"]:
            _refuse(f"the {one['role']} worker's participant {who!r} resolves "
                    f"to {principal!r} and its deployment is configured for "
                    f"{deployment['principal']!r}", category="refused",
                    code="capability")
        resolved[who] = principal
    # W103068 review 2026-09-11T02-41-03Z: AND EVERY CONFIGURED JUDGMENT
    # EXECUTION, for the same reason and at the same moment. This iterated the
    # stage workers only, so a judgment execution configured for a participant
    # this Authority resolves to another principal -- or for a Work it does not
    # hold -- would have been discovered by `worker_operations` at dispatch,
    # with a control store already configured and a container about to start.
    # Every question answerable from the document and the Authority alone is
    # answered here, while nothing has been written.
    for job_id, kinds in (given.get("result_judgment_workers") or {}).items():
        for kind, one in sorted(kinds.items()):
            deployment = one["deployment"]
            who = deployment["participant"]
            what = f"Job {job_id!r}'s {kind} judgment execution"
            principal = _authority_read(
                f"{what}'s participant {who!r} is not one this Authority "
                f"resolves",
                lambda who=who: authority.principal_of(who))
            if principal != deployment["principal"]:
                _refuse(f"{what}'s participant {who!r} resolves to "
                        f"{principal!r} and its deployment is configured for "
                        f"{deployment['principal']!r}", category="refused",
                        code="capability")
            # AND THE WORK IT EXECUTES UNDER IS THIS AUTHORITY'S OWN. A
            # judgment acquires its authorized assignment through that Work, so
            # a manifest naming a Work this Authority does not project could
            # never obtain one -- and `worker_operations` makes exactly this
            # refusal later, when the message is about a launch instead of a
            # configuration.
            work_id = deployment["input_manifest"]["work_ref"]["work_id"]
            projected = _authority_read(
                f"{what}'s configured Work {work_id!r} is not one this "
                f"Authority projects",
                lambda work_id=work_id: authority.project_work(work_id))
            if projected is None \
                    or projected["authority_uuid"] != given["authority_uuid"]:
                _refuse(f"{what} names Work {work_id!r}, which is absent from "
                        f"this Authority", category="refused",
                        code="precondition")
            # AND THE ANSWER STAYS THE POOL'S. `scheduler.activate_pool` takes
            # this map and requires its keys to be EXACTLY the configured pool
            # participants, so a judgment participant added here would refuse
            # every activation -- which is the right rule, because a judge is
            # not a pool worker and holds no stage capacity. What this loop
            # contributes is the PROOF, made while nothing has been written,
            # not a member of the pool's identity map.
    return resolved


def integration_from(given):
    """The runtime profile an accepted integration is driven under."""
    profile = given["integration_profile"]
    return integration_profile(
        profile_kind=profile["profile_kind"],
        profile_version=profile["profile_version"],
        integrator_participant=profile["integrator_participant"],
        instructions_digest=profile["instructions_digest"])


def _read(place):
    """The configuration document, bounded and read once."""
    _path(place, "the stage-execution configuration path")
    with open(place, "rb") as reading:
        raw = reading.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        _refuse(f"a stage-execution configuration is at most "
                f"{MAX_CONFIG_BYTES} bytes", code="limit")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _refuse("the stage-execution configuration is not a readable document")


def _configuration():
    place = os.environ.get(CONFIG_ENV)
    if not place:
        _refuse(f"this deployment reads its configuration from {CONFIG_ENV} "
                f"and it is unset", category="refused", code="capability")
    return _read(place)


def native_lifetime_policy(deployment):
    """THE NATIVE TASK-TOKEN LIFETIME, from each attempt's OWN Job.

    W325959. The native stop owner is the serving loop's reclaim pass --
    `tokens.Governance.overdue` answers only for an expired token and
    `tools/job_manager._reclaiming` acts on it -- so natively the token
    lifetime IS the execution bound. This resolves it from the Job's admitted
    configuration through its owner, `execution_limits.task_token_seconds`,
    and answers `None` when there is no Job context to resolve from, which
    leaves the acquisition default exactly where it was.

    NOT AN ENVELOPE. An envelope would record a `stop_at` that no native party
    enforces -- nothing native reads it -- so this uses the bounded `seconds`
    the acquisition already supports and the reclaim pass already enforces.
    """
    from baton_v12.job_manager import execution_limits

    def select(control, stage, context):
        del control
        if not isinstance(stage, dict) or not isinstance(context, dict):
            return None
        if context.get("attempt_id") != stage.get("attempt_id"):
            return None
        limits = context.get("execution_limits")
        if not isinstance(limits, dict):
            return None
        # THROUGH THE OWNER, NEVER RE-DERIVED. A resolution this build cannot
        # reproduce is refused rather than guessed at, the same rule
        # `managed_execution._resolved_limits` follows one layer down.
        requested = execution_limits.owned_execution_limits(
            limits.get("requested"))
        generation = execution_limits.owned_generation(
            limits.get("compatibility_generation"))
        rebuilt = execution_limits.resolved(requested, generation)
        if limits != rebuilt:
            raise ContractRefusal(
                "refused", "precondition",
                "a task token lifetime is composed from the admitted Job "
                "resolution, and this document is not the one its owner "
                "produces")
        return execution_limits.task_token_seconds(rebuilt)

    del deployment
    return select


class AnalysisExecution:
    """One declared analysis worker, using the ordinary worker lifecycle.

    W385623 / REC-8. THE SAME SHAPE AS `single_worker.JudgmentExecution`, and
    deliberately so: an analysis is a non-stage execution that reads a fixed
    subject and writes a report, which is what that class already composes.
    What differs is only what it is about -- a retained verification failure
    rather than a derived candidate -- so nothing here is a second launch
    protocol, a second credential posture or a second mount rule.

    THE IDENTITY IS THE JOB MANAGER'S AND NOT THIS CLASS'S. `attempt_id` is
    derived from the failure key by `failure_analysis.analysis_attempt_id` and
    was committed in a dispatch intent BEFORE this object existed, so a
    restarted process composes the same execution rather than minting a second
    one. Everything else in the intent is derived from it or read off the
    configured deployment.

    `poll` IS RE-ENTERED ON EVERY TICK and performs whatever the lifecycle
    still owes: admission, claim, start, command, ending. It adopts its own
    receipts, so a tick that already admitted does not admit again.
    """

    def __init__(self, given, control, authority, provider, *,
                 attempt_id, job_id, document, engine_run=None, clock=None,
                 execution_context=None):
        self.control = control
        self.given = given
        self.attempt_id = attempt_id
        self.document = document
        self.intent = {
            "stage_id": attempt_id, "attempt_id": attempt_id,
            # DERIVED FROM THE ATTEMPT IDENTITY, which is derived from the
            # failure key: one failure has one offer, and a re-entry after a
            # restart asks about the offer it already issued.
            "offer_id": "analysis-offer-" + attempt_id.partition("-")[2],
            "kind": ANALYSIS_LAUNCH_ROLE,
            "work_id": given["input_manifest"]["work_ref"]["work_id"],
            "profile_name": given["profile_name"],
            "profile_digest": given["profile_digest"],
            # THE JOB THIS ANALYSIS'S SUBJECT NAMES, for `JudgmentExecution`'s
            # reason: a non-stage execution has no stage row to read one from,
            # and the owning Job is the one whose retained ending is being
            # analysed. It rides on the intent because the intent is what the
            # launch is composed from.
            "job_id": job_id}
        # W202663's rule, unchanged: what `_matches` reads as a Job is the
        # Job-scoped input identity, and what the LAUNCH states as the runtime
        # half is composed separately from the configured manifest digest.
        self.input = {"input_digest": single_worker.offered_job_input(
                          control, self.intent["offer_id"],
                          given["input_manifest"],
                          "this analysis execution's configured input"),
                      "policy_digest": given["policy_digest"]}
        self.operations = single_worker.worker_operations(
            given, control, authority, provider, engine_run=engine_run,
            dispose=lambda: None, judgment_document=document,
            # AND UNDER ITS OWN NAME. See `ANALYSIS_INPUT_DOCUMENT`.
            workload_document_name=ANALYSIS_INPUT_DOCUMENT,
            clock=clock, execution_context=execution_context)

    def poll(self):
        """Advance this analysis's own lifecycle by whatever it still owes.

        Answers `None` while the turn is in flight. The Job manager's recovery
        pass reads the FROZEN RESULT out of the control store rather than a
        value returned here, which is the whole reason this answers nothing
        useful: what an analysis concluded is its own frozen declaration, and
        a report handed back through this call would be this composition's
        account of somebody else's output.
        """
        operations, intent = self.operations, self.intent
        for act in ("admit", "claim"):
            if operations.receipt_of(
                    operations.canonical_operation(
                        act, intent["offer_id"])) is None:
                if act == "admit":
                    operations.admit(intent, self.input)
                else:
                    operations.claim(intent)
        view = operations.observe(intent)
        state = view["runtime"]
        if state is not None and state["cleanup"] in single_worker.ENDED_CLEANUP:
            # 05J round 8: an analysis the manager ended on its temp space
            # says so here, as its dispatch did before it was settled.
            operations.temp_space_failure_refused(intent)
            return None
        # 06L (owner 2026-12-17): THE SAME ENDING AS A JUDGMENT'S. An answered
        # analysis is concluded (an `unable` or `cancelled` one freezes what
        # it wrote); every other ending is settled once Docker shows its
        # runtime stopped or gone, and the recovery pass's one funnel
        # (`failure_analysis.given_up`) reads the settled records.
        def launch():
            if state is None or state["runtime_id"] is None:
                if getattr(self, "admission_gate", None) is not None:
                    # 05U round 3 (U2): nothing is delivered under an identity other than the admitted one.
                    self.admission_gate()
                operations.launch(intent, self.input)
        single_worker.unphased_ending(operations, intent, self.input, "the declared analysis worker", launch=launch)
        return None


class RecoveryAnalysis:
    """The configured seam `manager._analyse` reaches, and nothing more.

    W385623. IT CARRIES CONFIGURATION AND ONE CAPABILITY. The control store
    the evidence lives in, the produced
    `baton.v12.recovery-analysis-worker/1` declaration, the owner item's
    destination and the launch. `failure_analysis.check_analysis_seam` owns
    what those must be and proves them before the pass spends anything.

    IT DECIDES NOTHING. Whether a failure is observed, whether an analysis is
    dispatched, what its deadline is and which owner item is delivered are all
    the Job manager's, derived from durable state. This object answers "order
    this attempt's turn over this document" and holds one execution per
    attempt identity so a re-entry drives the same lifecycle.
    """

    def __init__(self, given, *, control, authority, provider, jobs,
                 engine_run=None, clock=None):
        self.given = given
        self.control = control
        self.declaration = given["declaration"]
        self.destination = given["owner_destination"]
        self._authority = authority
        self._provider = provider
        self._jobs = jobs
        self._engine_run = engine_run
        self._clock = clock
        self._executions = {}
        # 05U: the analysis worker takes no pool reservation; the Job manager
        # asks this before it commits a fresh dispatch intent, and the
        # execution asks it again before it delivers (round 3, U2). THE
        # DECLARED WORKER ID is the actual worker, not its participant.
        self.admission_gate = account_identities.gate(
            jobs, given["deployment"], role="recovery analysis",
            worker_id=str(given.get("worker_id") or given["declaration"]["worker_id"]))

    def launch(self, *, attempt_id, document, intent):
        """Order or re-enter THIS attempt's analysis turn.

        ONE EXECUTION PER ATTEMPT IDENTITY, held for the life of this process
        and rebuilt from the same operands after a restart. The document is
        the Job manager's own fixed input, serialized canonically so a
        re-entry delivers byte-for-byte what the first order did --
        `single_worker` PROVES the delivered workload against its own copy on
        every restart, and a differently ordered dump would refuse there.
        """
        held = self._executions.get(attempt_id)
        if held is None:
            held = self._executions[attempt_id] = AnalysisExecution(
                self.given["deployment"], self.control, self._authority,
                self._provider,
                attempt_id=attempt_id, job_id=intent["job_id"],
                document=json.dumps(document, sort_keys=True,
                                    separators=(",", ":")).encode(),
                engine_run=self._engine_run, clock=self._clock,
                execution_context=single_worker.job_execution_reader(
                    self._jobs))
            # 05U round 3 (U2): the delivery is bound to the admitted identity.
            held.admission_gate = lambda: self.admission_gate(
                attempt_id, job_id=intent["job_id"], stage_id=intent["stage_id"], failure_key=intent.get("failure_key"))
        return held.poll()


    def delivered_analyses(self, wanted):
        """05S (review r5 finding 3): THE ANALYSIS EXECUTIONS AMONG `wanted`
        (attempt ids) THAT NOBODY WILL START AGAIN, as {attempt id:
        (execution, reason)}, and {attempt id: why} for those whose records
        or composition refused, or whose failure is over while nothing BINDS
        the attempt to it (no dispatch, one naming another attempt, or no
        failure at all): those are reported and never fenced, because only
        the committed dispatch says whose attempt this is.

        BOUND BY THE JOB MANAGER'S OWN RECORDS, never by the id's spelling
        alone: the failure key the id derives from holds a committed
        dispatch naming exactly this attempt. AND POSITIVELY OVER: the
        failure's owner item is DELIVERED (the Job was cancelled, the
        analysis expired or ended), after which `advance_recovery` never
        re-enters this attempt's execution -- so no poll will start it. An
        analysis still in flight is not answered and keeps its reservation.

        THE EXECUTION IS THE ATTEMPT'S OWN COMPOSITION: the one this process
        launched, when it holds it, else one composed from the same
        configured deployment and the intent's Job TO END THE ATTEMPT ONLY.
        That one carries no workload document and is neither polled nor
        kept: fencing and settling a never-started attempt read none, and
        the fence is what makes a later start impossible."""
        from baton_v12.job_manager import failure_analysis
        found, kept = {}, {}
        for attempt_id in sorted(wanted):
            if not attempt_id.startswith("analysis-"):
                continue
            key = "sha256:" + attempt_id[len("analysis-"):]
            try:
                disposition = failure_analysis.recovery_disposition(self._jobs, key)
                if disposition not in (None, "delivered"):
                    continue
                dispatched = failure_analysis.dispatch_of(self._jobs, key)
                bound = None if dispatched is None else dispatched["analysis_attempt_id"]
                if disposition is None or bound != attempt_id:
                    kept[attempt_id] = (
                        f"the Job store holds no failure {key} for it to analyse" if disposition is None else
                        f"failure {key} was delivered to the owner, but "
                        + ("the Job store holds no analysis dispatch that binds this attempt to it" if bound is None else
                           f"its analysis dispatch binds another attempt, {bound}")) + "; it is not fenced on a guess"
                    continue
                item = failure_analysis.owner_item_of(self._jobs, key)
                execution = self._executions.get(attempt_id) or AnalysisExecution(
                    self.given["deployment"], self.control, self._authority, self._provider,
                    attempt_id=attempt_id, job_id=dispatched["job_id"], document=b"",
                    engine_run=self._engine_run, clock=self._clock,
                    execution_context=single_worker.job_execution_reader(self._jobs))
                found[attempt_id] = (execution, (
                    f"the recovery analysis of failure {key} was delivered to the owner as "
                    f"{item['outcome']} and this analysis attempt, which never started, will not be started"))
            except Exception as failure:                   # noqa: BLE001 -- this attempt's own cause
                kept[attempt_id] = "its analysis worker could not be recomposed: " + single_worker.failure_cause(failure)
        return found, kept


def factory(job_store, control_store):
    """The `module:attribute` entry point `tools.job_manager` already loads.

    W325959: it now supplies the NATIVE LIFETIME POLICY. Without it the
    prepared acquisition took `tokens.LIFETIME_SECONDS` -- 900 -- while the
    Job allowed a 3600-second provider turn, which is the recorded pilot
    failure. No permission envelope is supplied: see `native_lifetime_policy`.
    """
    configuration = _configuration()
    return operations_from(configuration, job_store, control_store,
                           lifetime_policy=native_lifetime_policy(
                               configuration))


# -- the observation-only surface --------------------------------------------


class StageObservation:
    """`status --observe`'s reader for a POOLED deployment.

    REVIEW [P2]: this module supplied no observation factory at all, so an
    operator asking `status --observe` for a stage deployment had to name the
    SERVING one -- which opens an Authority, mints five sessions, configures a
    control store, certifies profiles, activates a pool and carries every act
    a read must not hold. The separation the Job manager already keeps between
    its two loaders was available and unused.

    WHAT IT ADDS TO `single_worker`'S OWN READER IS THE ALLOCATION LOOKUP, and
    that is the only thing a pool changes about observing. Each worker's
    durable exchange is reconstructed by the accepted `_Observation`; which
    worker holds a given attempt is the scheduler's own recorded answer. A
    stage with no allocation is answered by no worker rather than by whichever
    one sorts first -- the same rule `PooledManagerOperations._reader` keeps,
    for the same reason: reporting one worker's silence as another's state is
    a false observation rather than a missing one.

    Integration reads open only the accepted read-only Authority/coordinator
    handles and release both within that read. No session, pool activation,
    workspace allocation or runtime refresh is constructed. SQLite-managed
    sidecars follow the owner-approved opener contract.
    """

    canonical = True

    # Reuse only the configuration/allocation readers, without constructing a
    # serving deployment. Integration.account needs the same per-Job operands.
    binding_for = StageDeployment.binding_for
    works_for = StageDeployment.works_for
    target_for = StageDeployment.target_for
    worker_for = StageDeployment.worker_for

    def __init__(self, given, workers, job_store, control_store):
        self.given = given
        self.control = control_store
        self.jobs = job_store
        self.readers = {}
        # THE RAW WORKER DOCUMENTS, NOT THE HELD ONES. `held_configuration`
        # answers each worker's deployment as `single_worker._held` OWNED it,
        # with the derived members that reading adds; the accepted observation
        # reader performs its own reading and refuses a document carrying
        # them. Holding the configuration is still what proves this
        # observation is over a deployment that could serve, so both happen.
        raw = {one["worker_id"]: one["deployment"] for one in workers}
        for one in given["workers"]:
            self.readers[one["worker_id"]] = single_worker._Observation(
                raw[one["worker_id"]], control_store, job_store=job_store,
                roles=WORKER_ROLES, worker_id=one["worker_id"])

    @property
    def temp_space(self):
        """05J: the installed worker temp-space policy, for read-only status.

        The one workspace storage every worker of this deployment shares, and
        the setting and its complete command resolved at each use from the
        installed instance the Job store belongs to. No reservation is made
        or read through it; the ledger's rows come with the status snapshot."""
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        if not self.given["workers"]:
            return None
        jobs = self.jobs
        return temp_space.Policy(self.given["workers"][0]["deployment"]["workspace_storage"],
                                 lambda: temp_space_ledger.installed_setting(jobs))

    def for_snapshot(self, jobs, control):
        from copy import copy
        result = copy(self)
        result.jobs, result.control = jobs, control
        result.readers = {key: reader.for_snapshot(jobs, control) for key, reader in self.readers.items()}
        stages = jobs._connection.tables['stages']
        if any(stage['kind'] == 'integration' for stage in stages):
            from baton_v12.authority.read_snapshot import load as load_authority
            from baton_v12.integration.read_snapshot import load as load_integration
            with _authority_read('read-only integration Authority', lambda: Authority.open_readonly(self.given['authority_store'], expected_authority_uuid=self.given['authority_uuid'])) as authority:
                result.authority = load_authority(authority)
            targets = {self.target_for(stage['job_id']) for stage in stages if stage['kind'] == 'integration'}
            with IntegrationStore.open_readonly(self.given['integration_store'], incarnation=_incarnation(control), clock=_now) as coordinator:
                result.integration = load_integration(coordinator, targets)
        return result

    def observe_exchange(self, stage):
        """The durable exchange of whichever worker holds this stage.

        NEVER RAISES, for the reason the accepted reader does not: the
        projection reads this for every stage on every pass, and one stage
        nobody can answer for must not stop a status run from reporting
        anything at all.
        """
        try:
            allocation = scheduler.allocation_of(self.jobs,
                                                 stage["attempt_id"])
        except ContractRefusal:
            return None
        if allocation is None:
            return None
        reader = self.readers.get(allocation["worker_id"])
        if reader is None:
            return None
        return reader.observe_exchange(stage)

    def observe_integration(self, stage):
        """Use the same owned completion account as serving, through ro handles.

        A generic stage needs neither owner opened. Integration.account selects
        reconciled completion before checking direct-runtime prerequisites.
        Handles are local to the read, including all refusal paths, so the
        observation object carries no serving capability or disposal obligation.
        """
        if not scheduler.integration_operation(self.jobs, stage):
            return None
        from contextlib import nullcontext
        authority = getattr(self, 'authority', None)
        coordinator = getattr(self, 'integration', None)
        with (nullcontext(authority) if authority is not None else _authority_read('read-only integration Authority', lambda: Authority.open_readonly(self.given['authority_store'], expected_authority_uuid=self.given['authority_uuid']))) as authority:
            with (nullcontext(coordinator) if coordinator is not None else IntegrationStore.open_readonly(self.given['integration_store'], incarnation=_incarnation(self.control), clock=_now)) as coordinator:
                context = SimpleNamespace(given=self.given, control=self.control, jobs=self.jobs,
                    authority=authority, integration=coordinator,
                    binding_for=self.binding_for, works_for=self.works_for,
                    target_for=self.target_for, worker_for=self.worker_for,
                    integration_profile=integration_from(self.given),
                    integration_root=os.path.join(self.given['state_root'], INTEGRATION_HOME),
                    workspace_group=configured_workspace_group(self.control))
                return Integration(context).observe(stage)


def _unconfirmed_cancel(control, attempt_id, state):
    """06L round 5: `attempts._unconfirmed_cancel` -- an ID-less
    `cancel-requested` with a submitted start and no recorded Docker
    confirmation that every label match is stopped or gone. Asked of the
    store only for that shape."""
    if state is None or state["runtime_id"] is not None or state["execution_runtime"] != "cancel-requested":
        return False
    from baton_v12.worker_manager import attempts
    return attempts._unconfirmed_cancel(control, attempt_id)


def _still_running(state, control, attempt_id):
    """06L: whether a judge's runtime may still be running -- it has one, and
    Docker has not been seen to stop or remove it; or (round 3) its start
    was submitted and no container is identified yet (`start-requested` or
    `uncertain` with no id: Docker may have started it); or (round 5) it is
    an ID-less `cancel-requested` without Docker's recorded confirmation
    that every label match is stopped or gone -- never proof by itself.
    Only its own poll resolves these, from Docker. Its cleanup axis is not
    asked: a stopped judge with a pending or failed cleanup holds nothing up."""
    if state is None or state["execution_runtime"] in ("quiescent", "destroyed"):
        return False
    return (state["runtime_id"] is not None or state["execution_runtime"] in ("start-requested", "uncertain")
            or _unconfirmed_cancel(control, attempt_id, state))


def judgment_given_up(given, control, result_id, jobs=None):
    """05S round 7 (owner 2026-12-17): WHY THIS RESULT'S JUDGING IS GIVEN UP,
    or None while it is not. READ ONLY, and from records alone, so the
    integration's tick, the stage's own observation and a status reader answer
    alike: the result's retained dispatch names its judges' attempts (as
    `fenced_judgments` derives them), and ONE FUNNEL says whether one of them
    ended in anything but a valid success once its runtime had ceased
    (`single_worker.judgment_failure`: refused, nothing frozen, frozen but
    not completed, no valid report). Nothing is given up while another judge
    of the result still has a runtime Docker has not shown stopped: that one
    is polled to its ending first (`judge_result`), so no runtime is left with
    nobody to end it (06L: its cleanup is not waited for). A dispatch or a
    record that cannot be read gives nothing up."""
    try:
        # The reader keeps no state of its own: the class is all it reads.
        subject = StageDeployment._dispatched_subject(StageDeployment, os.path.join(given["state_root"], "result-judgments", digest(result_id)[7:], "subject.json"))
        if subject is None or subject.get("result_id") != result_id:
            return None
        judges = {kind: (one, "judgment-" + single_worker.judgment_identity(one["deployment"], dict(subject, kind=kind), one["worker_id"]))
                  for kind, one in ((given.get("result_judgment_workers") or {}).get(subject["job_id"]) or {}).items()}
        causes = {kind: single_worker.judgment_failure(control, one["deployment"], dict(subject, kind=kind), attempt_id, jobs)
                  for kind, (one, attempt_id) in judges.items()}
    except Exception:                                      # noqa: BLE001 -- what cannot be read decides nothing
        return None
    failed = sorted(kind for kind, cause in causes.items() if cause is not None)
    if not failed:
        return None
    for kind, (_one, attempt_id) in judges.items():
        state = attempt_runtime_of(control, attempt_id)
        if causes[kind] is None and _still_running(state, control, attempt_id):
            return None
    return f"the {failed[0]} judge: {causes[failed[0]]}"


def observation_from(document, job_store, control_store, *, checkout=None):
    """Build the observation-only surface from one already-read document."""
    return StageObservation(held_configuration(document, checkout=checkout),
                            document["workers"], job_store, control_store)


def observing_factory(job_store, control_store):
    """The `status --observe` entry point, named the way `factory` is."""
    return observation_from(_configuration(), job_store, control_store)


def _context_roots(given, control):
    configs = [one["deployment"] for one in given["workers"]]
    for config in configs:
        single_worker._context_preflight(config, control)
        selected = config.get("provider_context")
        if selected is None:
            continue
        storage = selected["storage"]
        def walk(value, key=None):
            if key == "provider_context":
                return
            if type(value) is dict:
                for name, child in value.items():
                    yield from walk(child, name)
            elif type(value) is list:
                for child in value:
                    yield from walk(child)
            elif type(value) is str and value.startswith("/"):
                yield value
        for other in walk(given):
            if os.path.commonpath([storage, other]) in (storage, other):
                _refuse("context storage overlaps another role or configured root")
