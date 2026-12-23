"""One-time deployment setup for the persistent v12 stack. W183883.

THE REMAINDER OF PLAN STEP 3. `just setup` prepares the interpreter; this
prepares the DEPLOYMENT: the Authority this stack serves under, the Works its
Jobs are bound to, the routes and capability grants those Works need, the
external state layout, and the `stage_execution` configuration document the
manager composes from.

WHAT IT DOES NOT DO, and none of these is an oversight:

  it selects no production values -- the image, adapter, profile, credential,
    workload and target are the operator's, named in one input document, and a
    missing one is REFUSED by name rather than filled in with a fixture;
  it submits no Job and executes nothing;
  it never touches v11, and never runs a provider or an engine.

EVERYTHING DERIVABLE IS DERIVED. A principal is `Authority.principal_of`, not a
second place to spell an identity. The layout is one `state_root`. The Works,
the route handlers and the four receipt grants come from the participants and
Jobs already named. What the operator supplies is what nothing can compute.

VALIDATED BEFORE ANYTHING DURABLE. Every missing or malformed input is named in
one refusal, before a directory is made or a store is opened -- the rule
`stage_execution.operations_from` already keeps for the same reason: a refusal
that has already changed durable state is not a refusal.

REPEATING IT IS SAFE. An Authority that already exists is reused, not recreated;
a Work already bound as this document binds it is left alone; a Work bound
DIFFERENTLY is refused rather than rewritten, because a Job's line and target
are not something a setup command may quietly move.
"""
from tools import command_errors
import argparse
import contextlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

SCHEMA = "baton.v12.stack-bootstrap/1"
# What this helper writes about what IT prepared, in one shape whichever
# stage-execution variant is emitted. See `record_of`.
RECORD_SCHEMA = "baton.v12.stack-bootstrap-record/1"

# The roles a stage deployment serves, and the two schemas it may be written as.
# Both are `stage_execution`'s; they are named here because this module WRITES
# that document and a second opinion about its shape would be a second contract.
ROLES = ("implementation", "review", "integration")
# W385695 / REC-9 (review 2026-11-23T18-55-03Z R1): THE DETERMINISTIC
# PUBLICATION WORKER IS A FOURTH, OPTIONAL CONFIGURED ROLE. `ROLES` stays the
# three a JOB is made of -- the every-role-served rule, the schema variant and
# the capacity report all mean those three by it -- and a worker may
# additionally be configured under this one. It is installed once and serves
# only approved publication recoveries: `stage_execution.WORKER_ROLES` is the
# consumer's spelling of the same widening, and a case holds the two equal.
PUBLICATION_ROLE = "publication"
WORKER_ROLES = ROLES + (PUBLICATION_ROLE, "research", "design")
# WHERE THAT WORKER'S READ-ONLY INPUT IS STAGED, under the instance's own
# root. `tools.publication_worker.DEFAULT_STAGING` is the owner of the name
# and a case holds this spelling equal to it; it is restated because this
# module is what an installation runs before anything else is importable.
PUBLICATION_STAGING = "publication-staging"
ONE_JOB_SCHEMA = "baton.v12.stage-execution-deployment/1"
MULTI_JOB_SCHEMA = "baton.v12.stage-execution-deployment/2"

# The three receipt participants an accepted integration needs. The integrator
# is DERIVED from the integration profile and the publisher from the producing
# worker's own participant, so neither is configured here -- naming them twice
# is how two places for one fact drift apart.
RECEIPTS = ("verification", "review", "approval")

# What the operator must name. Everything else this module derives.
#
# NEITHER AN IDENTITY NOR A JOB IS AMONG THEM.
# OWNER-FRESH-INSTALL-20260916.md: "Why are we asking for any job, this is a
# fresh install". An installation initializes an instance -- its runtime, its
# empty stores, its pool and its profiles -- and a Work, a declared base, a
# canonical target and a producer assignment are facts about a JOB, supplied
# and validated when one is created. The Authority identity is likewise not an
# operator selection: it is generated ONCE here and persisted at the
# destination, so separate installs have separate identities and no two
# documents can name one.
REQUIRED = ("schema", "state_root", "checkpoint_profile",
            "integration_profile", "retention_policy_digest",
            "retention_disposition", "pool_generation", "policy_generation",
            "receipt_participants")
_WORKER = ("worker_id", "role", "participant", "deployment")
# A Job binds ONE Work. `stage_execution._held_bindings` requires the
# implementation and review Work IDs to be EQUAL within a binding -- the
# review-cycle provider keys one line by one `(authority, work)` pair and
# `attach_review` binds the reviewer to the writer's own Work -- so this input
# names `work_id` once rather than inviting two that could differ.
_JOB = ("job_id", "work_id", "line_declared_base", "canonical_target_id",
        "source_worker_id")
_PROFILE = ("profile_kind", "profile_version", "integrator_participant",
            "instructions_digest")

# WHAT ELSE A DEPLOYMENT MAY SELECT, and it is the accepted optional set rather
# than a shorter one this module happened to copy. REVIEW 2026-09-16T10-58-20Z
# [F3]: `integration_preparation: true` was ACCEPTED here and then left out of
# the emitted configuration, so the serving deployment defaulted it to false and
# the operator's requested managed preparation was silently disabled. Every one
# of these is carried through, and `job_bindings` is absent on purpose because
# this module DERIVES it from the Jobs.
OPTIONAL = ("stage_image_upgrades", "integration_target", "integration_target_reference",
            "integration_workspace", "integration_observer",
            "integration_instructions", "integration_preparation",
            "result_judgment_workers", "recovery_verification",
            # Job 054: THE CORRECTION-ROUND ALLOWANCE of every Run admitted
            # under no control profile (an integer 0..100; absent is 5).
            # Validated by `stage_execution.held_configuration`.
            "correction_rounds",
            # W321608: THE INSTANCE'S OWN SOURCE SELECTION, named once. A
            # reusable instance is installed with no Job, and the first
            # ordinary `manager create` on it binds that Job to the base and
            # target the instance's repositories were cloned at -- which
            # `creation_ports.NewJobBinding._entry` reads from this document
            # when no bound Job carries them. Without these two members a
            # never-bound instance could not create its first Job at all.
            # Ordinary configuration (which revision), not protocol data.
            "line_declared_base", "canonical_target_id")
INSTANCE_SOURCE = ("line_declared_base", "canonical_target_id")

# WHAT AN INPUT MAY STILL NAME AND THE EMITTED CONFIGURATION NEVER CARRIES.
# `jobs` is accepted and validated in full when it is supplied -- every rule
# about distinct identities, configured producers and complete bindings stands
# -- and its absence is the ordinary fresh install. It is kept OUT of
# `OPTIONAL` because that tuple is what travels verbatim into the
# `stage_execution` document, whose closed schema names `job_bindings` instead.
# AND `workers` IS ONE OF THEM. A worker is configured WITH the Job it serves:
# its `deployment` carries a digest-sealed input manifest naming an Authority
# and a Work, so it cannot be written for an instance that does not exist yet
# and it is not an instance selection. An installation configures no capacity;
# a repeated bootstrap that supplies workers is held to every rule they ever
# had.
DEFERRED = ("jobs", "workers")

# NOTHING INSTALLER-ONLY TRAVELS IN THE INPUT DOCUMENT ANY MORE.
# OWNER-VERSION-STAMP-20260916.md: "the bootstrap source is the repository
# containing the development v12/justfile, not a source location to communicate
# in deployed JSON". The source is INFERRED from this distribution's own
# checkout and may be overridden by a command operand; a document that still
# names it is refused with that said, rather than quietly ignored.
INSTALLER_ONLY = ()
SUPERSEDED = {
    "authority_uuid":
        "an instance generates its own Authority identity once, when it is "
        "installed, and persists it at the destination; every later lifecycle "
        "operation reuses it and separate installations have separate "
        "identities. Remove the member -- an input document that named one "
        "would be a second place for a fact this instance already owns.",
    "repository_source":
        "the repositories are cloned from the checkout this bootstrap runs "
        "from -- the repository containing v12/justfile -- so a deployment "
        "document no longer names a source. Remove the member; use "
        "`--repository-source` if you mean a different checkout, or "
        "`--no-repositories` if you mean none.",
}

# The grant each receipt actor needs, in the bound Work's own scope. The
# vocabulary is the Authority's.
GRANTS = {"verification": "verify", "review": "review", "approval": "approve"}
INTEGRATOR_GRANT = "integrate"

# W321689: the SELECTED human owner, and the grants a disposition needs.
#
# WHAT WAS MISSING AND WHY IT MATTERED. `GRANTS` above configures the three
# actors a Job's own execution writes receipts as, and not one of them is a
# CLOSE grant -- `core.close` authorizes by the close capability and a
# deployment composed here granted it to nobody, so the owner-selected closure
# had no actor at all. The pilot assessment recorded that gap exactly:
# "Bootstrap GRANTS includes verify/review/approve/integrate, not close."
#
# ONE OPTIONAL PARTICIPANT. Supply it and the human disposition is configured
# in each bound Work's own scope; omit it and nothing changes, because an
# installation that binds no Job has no scope to grant anything in.
#
# AND IT IS NOT GRANTED `verify` OR `review`. Owner capability and human
# integration are distinct from technical review -- an owner who could also
# write the review receipt would be a deployment where one principal accepts
# its own candidate, which is the conflation §10.12's four separate receipts
# exist to prevent. The same address MAY be configured as the approval actor
# as well; what a deployment cannot do here is acquire the reviewer's grant by
# being named the owner.
#
# NOT IN `OPTIONAL`, deliberately. That tuple travels verbatim into the emitted
# `stage_execution` document, whose member set is closed and whose consumers
# serve EXECUTION. Who may approve, record an integration and close is a grant,
# and a grant is made here, in the bound Work's own scope.
DISPOSITION = ("owner_participant",)
# 05O (owner 2026-12-16): and `manage-work-labels` (W29400), because labels
# bundle features and target releases and the owner must be able to add and
# remove them after creation. Captured and project Jobs are created in the
# deployment scope and authorization matches a scope exactly, so the owner
# ALSO holds `LABEL_GRANT` there whether or not any Job is bound. 08X (owner
# 2026-12-21): and so does every other owner grant, since `job create` and
# `job load` make Jobs there too. EXISTING instances gain exactly the missing
# owner grants from `instance upgrade-runtime` (which `just deploy` runs),
# through `grant_owner` below.
LABEL_GRANT = "manage-work-labels"
OWNER_GRANTS = ("approve", "integrate", "close", "start-phase", LABEL_GRANT)

# W385331 (review 2026-11-20T19-39-15Z R4): THE NATIVE HANDOFF ROUTING, as a
# selection of THIS helper, which is the configuration and grant owner the
# accepted slice assigns it to.
#
# WHAT WAS MISSING. The Authority policy `native_handoff_routing` and the
# `answer-handoff` capability existed in the Authority and in every runtime
# consumer, and no supported configuration path installed either: the joined
# tests set them by direct Authority calls, and a deployment prepared by this
# helper could admit a handoff-capable Job whose first question nobody was
# permitted to receive.
#
# ONE OPTIONAL OBJECT WITH TWO ADDRESSES. `reviewer` is the configured review
# worker's own participant -- the only address an implementer's request may be
# addressed to, and the one granted `answer-handoff` in each bound Work's own
# scope, exactly as the receipt actors are granted theirs. `decision_recipient`
# is where an unresolved request escalates, the human owner, and it is refused
# here when it is the reviewer: the Authority refuses the same policy at read,
# and a deployment should learn that before it is composed. Nothing here grants
# `review`: answering a question is not writing a technical review receipt.
#
# NOT IN `OPTIONAL`, for `DISPOSITION`'s reason: that tuple travels verbatim
# into the emitted `stage_execution` document, whose member set is closed and
# whose consumers serve execution. Who may be asked and who decides is
# Authority policy and a grant, and both are made here.
ROUTING = ("native_handoff_routing",)
_ROUTING = ("reviewer", "decision_recipient")
ANSWER_GRANT = "answer-handoff"
ROUTING_SCHEMA = "baton.native-handoff-routing/1"

# The route each stage is served on. `review_route` on a worker names where its
# own ending hands the Work on to, which is why the last one is not a stage.
ROUTES = {"design": "impl", "research": "research", "implementation": "impl", "review": "rview", "integration": "integration",
          # A RECOVERY REUSES THE FAILED JOB'S OWN WORK, which sits where its
          # producer left it: on the implementation route. The publication
          # worker makes the FRESH claim there, so that is the route its
          # participant is registered on. Being a handler says who MAY claim;
          # which stage a worker is actually offered is the scheduler's lane,
          # and the publication lane is offered publication stages only.
          PUBLICATION_ROLE: "impl"}


class BootstrapRefusal(Exception):
    """An operator-facing refusal. Its text is the whole message."""


def jobs_of(document):
    """The Jobs this document names, which for a fresh installation is none."""
    return document.get("jobs") or []


def workers_of(document):
    """The pool this document configures, which for a fresh install is none."""
    return document.get("workers") or []


def lanes_of(role):
    """084B1c, 084L3 (owner Round 12, 2026-12-22: "workers can fulfil any role"): THE ONE RULE for the lanes a worker
    configured with ROLE serves: an operation role (publication, integration, a MANUAL report:
    `scheduler.OPERATION_LANES`) its own; any other role, or none (`role: null`, a provider account in an image),
    every template stage, i.e. both internal lanes (`stage_roles.KIND_LANES`), each assignment in the lane its stage's
    kind selects (`lane_role`) -- its own role first. A configured role restricts nothing else."""
    from baton_v12.job_manager.scheduler import template_role
    from baton_v12.job_manager.stage_roles import KIND_LANES
    if not template_role(role):
        return (role,)
    return tuple(dict.fromkeys(([] if role is None else [role]) + list(KIND_LANES.values())))


def lane_role(role, lane):
    """084L3: THE ROLE a worker configured with ROLE (not an operation role) launches an assignment in LANE under:
    its own when its role runs in that lane (a design worker's design and implementation), else the lane's."""
    from baton_v12.job_manager import stage_roles
    return role if role is not None and stage_roles.lane(stage_roles.key_stage(role)) == lane else lane


def serves(role, stage):
    """084B1c: THE ONE RULE for whether a worker configured with ROLE serves STAGE (a frozen stage record,
    `stage_roles`): every template stage (a producer or a review) unless ROLE is an operation role (`lanes_of`),
    which serves the stages of its own role; a template stage is never an operation's."""
    from baton_v12.job_manager import scheduler, stage_roles
    if not scheduler.template_role(role):
        return stage["role"] == role
    return stage_roles.is_producer(stage) or stage_roles.is_review(stage)


def by_lane(workers):
    """084B1c: the workers serving each lane (`lanes_of`), a role-less worker under each of its lanes."""
    held = {}
    for worker in workers:
        for lane in lanes_of(worker.get("role")):
            held.setdefault(lane, []).append(worker)
    return held


IDENTITY_SCHEMA = "baton.v12.instance-identity/1"
# HOW BIG AN IDENTITY RECORD MAY BE. It names a schema and 32 hexadecimal
# characters; anything approaching this is not one. The bound exists so a
# reader cannot be handed a file it will only partly see -- see `_identity_bytes`.
IDENTITY_LIMIT = 64 * 1024


def _identity_bytes(place):
    """This root's OWN identity record, read without following anything.

    Review 2026-09-16T22-27-59Z [F3]: this was `Path.read_bytes`, which follows
    a symlink -- so two separate destinations could each carry a LINK at this
    name pointing at one external file, and both would read the same identity,
    both report it as already persisted, and both believe they were installed
    independently. `O_NOFOLLOW` refuses the link itself and `fstat` refuses
    anything that is not a regular file, so what is read is a file this
    destination owns or nothing at all.

    THE FOREIGN BYTES ARE LEFT EXACTLY AS THEY ARE. A link somebody else put
    here is refused, not repaired: removing it would destroy state this command
    did not create, and following it would write through a name somebody else
    controls.
    """
    import stat

    try:
        # O_NONBLOCK, AND IT IS NOT A PERFORMANCE CHOICE. Review
        # 2026-09-16T22-36-58Z: a FIFO at this name made `os.open` BLOCK
        # waiting for a writer -- before `fstat` could say it was a FIFO. A
        # setup command that hangs forever on a named pipe somebody left in a
        # destination is worse than one that refuses it, and the refusal is the
        # right answer either way. Opening a FIFO read-only and non-blocking
        # succeeds at once with no writer, so the check below is reached.
        #
        # THE NO-FOLLOW PROOF IS UNCHANGED: O_NOFOLLOW still refuses the link
        # itself, and what is fstat'ed is this descriptor rather than the path.
        handle = os.open(str(place),
                         os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as failure:
        # ELOOP is the link case and is worth its own sentence, because "could
        # not be read" would send an operator looking for a permission problem.
        raise BootstrapRefusal(
            "the instance identity at " + str(place) + " is not a file this "
            "destination owns (" + type(failure).__name__ + ": "
            + str(failure) + "). A link or a dangling link at that name is "
            "refused rather than followed: an instance owns what is under its "
            "own destination, and two destinations pointing at one identity "
            "would be one Authority wearing two names. Nothing here removed "
            "it.")
    try:
        held = os.fstat(handle)
        if not stat.S_ISREG(held.st_mode):
            raise BootstrapRefusal(
                "the instance identity at " + str(place) + " is a "
                + _node_kind(held.st_mode) + " rather than a regular file, so "
                "what Authority this root is bound to is unknown. Nothing here "
                "replaced it.")
        # THE WHOLE FILE OR A REFUSAL, NEVER A PREFIX. Review
        # 2026-09-16T22-36-58Z: this was one `os.read(handle, 64 * 1024)`,
        # which silently discards everything after -- so a valid record padded
        # out past that bound and followed by rubbish PARSED, and the file that
        # is actually on disk does not. A reader that sees part of a document
        # is answering about a document nobody wrote.
        raw, chunk = b"", True
        while chunk:
            chunk = os.read(handle, 8192)
            raw += chunk
            if len(raw) > IDENTITY_LIMIT:
                raise BootstrapRefusal(
                    "the instance identity at " + str(place) + " is larger "
                    "than " + str(IDENTITY_LIMIT) + " bytes, which an identity "
                    "record is not; what Authority this root is bound to is "
                    "unknown and nothing here replaced it.")
        return raw
    finally:
        os.close(handle)


def _node_kind(mode):
    """What this descriptor actually is, said in the operator's words."""
    import stat

    # W376956: A REGULAR FILE AND A LINK ARE NOT SPECIAL FILES. Every refusal
    # that spells an occupant reads through here, and the two commonest
    # occupants of an owed name -- a plain file and a symlink -- both fell
    # through to "special file", which is a false description of each. Found
    # by the connected create-step retry refusal, whose occupant is a regular
    # file. NO ARTICLE, because two of the four callers already write "is a ".
    for asking, name in ((stat.S_ISDIR, "directory"),
                         (stat.S_ISREG, "regular file"),
                         (stat.S_ISLNK, "symbolic link"),
                         (stat.S_ISFIFO, "named "
                         "pipe"), (stat.S_ISSOCK, "socket"),
                         (stat.S_ISCHR, "character device"),
                         (stat.S_ISBLK, "block device")):
        if asking(mode):
            return name
    return "special file"


def _identity_held(place):
    """The identity this root already persisted, or None."""
    raw = _identity_bytes(place)
    if raw is None:
        return None
    try:
        held = json.loads(raw)
    except ValueError as failure:
        raise BootstrapRefusal(
            "the instance identity at " + str(place) + " could not be read ("
            + type(failure).__name__ + "), so what Authority this root is "
            "bound to is unknown. Nothing here rebinds state it cannot "
            "identify.")
    if type(held) is not dict or held.get("schema") != IDENTITY_SCHEMA:
        raise BootstrapRefusal(
            "the instance identity at " + str(place) + " is not a "
            + IDENTITY_SCHEMA + " document, so what Authority this root is "
            "bound to is unknown.")
    uuid = held.get("authority_uuid")
    if type(uuid) is not str or len(uuid) != 32 or any(
            one not in "0123456789abcdef" for one in uuid):
        raise BootstrapRefusal(
            "the instance identity at " + str(place) + " does not name 32 "
            "lowercase hexadecimal characters, so what Authority this root is "
            "bound to is unknown.")
    return uuid


def identity(places):
    """This instance's Authority identity: the one already here, or a new one.

    OWNER-FRESH-INSTALL-20260916.md: "Generate the instance authority identity
    once and persist it at the destination; subsequent lifecycle operations
    reuse it. Separate installs have separate IDs."

    GENERATED, NEVER NAMED. An input document that carried one would be a
    second place for a fact this instance owns, and two roots installed from
    the SAME document would be one Authority wearing two destinations. A fresh
    identity is minted here; a root that already persisted one keeps it, which
    is what makes a repeated bootstrap a repeat rather than a rebinding.
    """
    import uuid as identities

    held = _identity_held(places["identity"])
    if held is not None:
        return held, False
    return identities.uuid4().hex, True


def persist_identity(places, uuid):
    """Write this instance's identity EXCLUSIVELY, once.

    O_EXCL, so two bootstraps racing for one fresh root cannot both believe
    they minted it: the loser reads what the winner wrote and is then held to
    it by `conflicts` like any other repeat.
    """
    place = Path(places["identity"])
    owner_directory(place.parent)
    document = json.dumps({"schema": IDENTITY_SCHEMA,
                           "authority_uuid": uuid}, sort_keys=True) + "\n"
    try:
        handle = os.open(str(place), os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        # THE SAME SAFE READ. [F3]: `O_EXCL` protects the CREATE and says
        # nothing about what is already at the name -- a link here means the
        # exclusive create failed against somebody else's name, and reading
        # through it is exactly what must not happen.
        held = _identity_held(place)
        if held != uuid:
            raise BootstrapRefusal(
                "this root persisted the identity " + repr(held)
                + " while this bootstrap was composing " + repr(uuid)
                + "; nothing here rebinds an instance somebody else installed.")
        return held
    with os.fdopen(handle, "w") as writing:
        writing.write(document)
    return uuid


def _unknown(document):
    """Every member this input document names that nothing reads.

    [F3]: the member set was never closed, so a misspelled operand was ignored
    in silence. A selection this module cannot carry is REFUSED rather than
    accepted and dropped -- the two are indistinguishable to an operator until
    the deployment behaves differently from what they asked for.
    """
    allowed = (set(REQUIRED) | set(OPTIONAL) | set(INSTALLER_ONLY)
               | set(DEFERRED) | set(DISPOSITION) | set(ROUTING))
    found = [name + " -- " + SUPERSEDED[name] if name in SUPERSEDED else name
             for name in document if name not in allowed]
    for index, worker in enumerate(document.get("workers") or []):
        if type(worker) is dict:
            found += ["workers[%d].%s" % (index, name) for name in worker
                      if name not in _WORKER]
    for index, job in enumerate(document.get("jobs") or []):
        if type(job) is dict:
            found += ["jobs[%d].%s" % (index, name) for name in job
                      if name not in _JOB and name not in ("work_selection", "project_source", "project_pool")]
    supplied = document.get("receipt_participants")
    if type(supplied) is dict:
        found += ["receipt_participants." + name for name in supplied
                  if name not in RECEIPTS]
    profile = document.get("integration_profile")
    if type(profile) is dict:
        found += ["integration_profile." + name for name in profile
                  if name not in _PROFILE]
    routing = document.get(ROUTING[0])
    if type(routing) is dict:
        found += [ROUTING[0] + "." + name for name in routing
                  if name not in _ROUTING]
    return found


def _missing(document):
    """Every input this document does not supply, named at once."""
    absent = [name for name in REQUIRED if document.get(name) in (None, "", [], {})]
    if document.get("schema") not in (None, SCHEMA):
        absent.append("schema (this reads " + SCHEMA + " and this document is "
                      + repr(document.get("schema")) + ")")
    for index, worker in enumerate(document.get("workers") or []):
        if type(worker) is not dict:
            absent.append("workers[%d] (a document)" % index)
            continue
        # 084B1c: `role` is always named, and null names a worker with no role (`lanes_of`).
        absent += ["workers[%d].%s" % (index, name) for name in _WORKER
                   if worker.get(name) in (None, "", {}) and not (name == "role" and name in worker and worker[name] is None)]
        if "role" in worker and worker["role"] is not None and type(worker["role"]) is not str:
            absent.append("workers[%d].role (one role word, or null for a worker with no role)" % index)
    for index, job in enumerate(document.get("jobs") or []):
        if type(job) is not dict:
            absent.append("jobs[%d] (a document)" % index)
            continue
        absent += ["jobs[%d].%s" % (index, name) for name in _JOB
                   if job.get(name) in (None, "")]
    supplied = document.get("receipt_participants")
    if type(supplied) is dict:
        absent += ["receipt_participants." + name for name in RECEIPTS
                   if not supplied.get(name)]
    profile = document.get("integration_profile")
    if type(profile) is dict:
        absent += ["integration_profile." + name for name in _PROFILE
                   if profile.get(name) in (None, "")]
    return absent


def held(document):
    """The operator's selections, proved before anything durable happens.

    EVERY FAULT AT ONCE. An operator assembling this for the first time should
    see the whole list rather than discover it one run at a time, which is the
    same decision `stack.configured` already makes for its four operands.
    """
    if type(document) is not dict:
        raise BootstrapRefusal("the bootstrap input is one document, not "
                               + type(document).__name__)
    found = _unknown(document)
    if found:
        raise BootstrapRefusal(
            "this deployment cannot be prepared: nothing reads "
            + ", ".join(sorted(found)) + ". A selection this helper cannot "
            "carry is refused rather than accepted and dropped, because the "
            "two are indistinguishable to an operator until the deployment "
            "behaves differently from what they asked for. The supported "
            "optional selections are "
            + ", ".join(OPTIONAL + DISPOSITION + ROUTING) + ".")
    named = [name for name in INSTANCE_SOURCE
             if document.get(name) not in (None, "")]
    if named and len(named) != len(INSTANCE_SOURCE):
        raise BootstrapRefusal(
            "this deployment cannot be prepared: an instance names its "
            "source selection as both " + " and ".join(INSTANCE_SOURCE)
            + " or neither; this document names only " + ", ".join(named)
            + ". Nothing was changed.")
    for name in named:
        if type(document[name]) is not str:
            raise BootstrapRefusal(
                "this deployment cannot be prepared: " + name + " is one "
                "revision identifier, not " + type(document[name]).__name__
                + ". Nothing was changed.")
    absent = _missing(document)
    if absent:
        raise BootstrapRefusal(
            "this deployment cannot be prepared: the following are not named "
            "and cannot be derived -- " + ", ".join(sorted(absent))
            + ". These are production selections; nothing here invents one, and "
              "a fixture digest, proof task or disposable credential is not a "
              "production selection." + first_inputs(existing=True))

    faults = []
    if not os.path.isabs(document["state_root"]):
        faults.append("state_root must be absolute; runtime state resolves "
                      "against whatever directory a recipe ran from otherwise")
    by_role = by_lane(workers_of(document))
    # Superseded 2026-12-15: every required role used to be demanded whenever
    # any worker was configured ("a pool with a hole in it").
    # OWNER 2026-12-15 (Job 04S): NO ROLE IS REQUIRED OF A POOL. A pool may
    # configure only implementers (a model good at coding only) and leave
    # review to workers added later; `pool check --instance` reports the
    # missing role as readiness.
    # Owner ruling (015 cutover): a Run that owes a stage no worker serves is
    # refused when it is scheduled (`creation_ports`); a parked Job is not. The
    # Jobs THIS document carries are created here directly, outside that port,
    # so the same rule is held here: it constrains the Jobs, not the pool. A
    # terminal Job owes no stage.
    jobs = jobs_of(document)
    owing = list(range(len(jobs)))
    # 084L3 (owner Round 12): any worker that takes template stages serves either; a review needs one independent of
    # the producer, so a Job owes two such workers.
    from baton_v12.job_manager.scheduler import stage_workers
    serving = stage_workers(workers_of(document))
    unserved = ("implementation", "review")[min(len(serving), 2):]
    if owing and unserved:
        settled = terminal_jobs(document, [job["job_id"] for job in jobs])
        owing = [index for index in owing if jobs[index]["job_id"] not in settled]
    for role in unserved if owing else ():
        faults.append(
            "this instance configures no " + repr(role) + " worker" + (" independent of its producer" if serving else "")
            + ", and "
            + ", ".join("jobs[%d]" % index for index in owing) + " owe a "
            + role + " stage no worker can serve. Add one with `"
            + command_errors.command_text(_add_worker_words(role))
            + "` before installing Jobs that owe that stage, or install without them")
    for role in {one["role"] for one in workers_of(document)} - set(WORKER_ROLES) - {None}:
        faults.append("this deployment serves " + ", ".join(WORKER_ROLES)
                      + " and a worker names the role " + repr(role))
    # W385695: ONE DEDICATED PUBLICATION WORKER, UNDER ITS OWN PARTICIPANT.
    # The contract's words are "a dedicated deterministic publication
    # worker/participant ... its own principal": a recovery's reviewer is held
    # independent of BOTH the original producer and the publisher, which means
    # nothing if the publisher is one of them, and the reusable capacity is
    # installed once rather than once per recovery.
    publishers = by_role.get(PUBLICATION_ROLE, [])
    if len(publishers) > 1:
        faults.append("at most one publication worker is configured; these "
                      "are " + repr([one["worker_id"] for one in publishers]))
    for one in publishers:
        sharing = sorted(other["worker_id"] for other in workers_of(document)
                         if other is not one
                         and other["participant"] == one["participant"])
        if sharing:
            faults.append("the publication worker " + repr(one["worker_id"])
                          + " shares its participant with "
                          + ", ".join(sharing) + "; the deterministic "
                          "publisher is a dedicated participant")
    named = [one["worker_id"] for one in workers_of(document)]
    if len(set(named)) != len(named):
        faults.append("every worker_id is distinct; these are " + repr(named))

    # THE INDEPENDENCE RULE, held here rather than discovered after containers
    # have started. `stage_execution.INDEPENDENT` refuses a deployment whose
    # implementation and review could never produce an independent review.
    # 084B1c: a worker with no role serves both lanes by design; its independence is the Run's binding (no review's
    # worker is a producer's worker), so only configured roles are compared here.
    producers, reviewers = _role_participants(document)
    shared = producers & reviewers
    if shared:
        faults.append("implementation and review may share no participant, and "
                      + ", ".join(sorted(shared)) + " serves both")
    faults += _routing_faults(document, *_routing_participants(document))

    # EVERY JOB RULE, UNCHANGED, WHENEVER JOBS ARE SUPPLIED. The fresh install
    # names none; one that names some is held to exactly what it always was.
    producing = {one["worker_id"] for one in by_role.get("implementation", [])}
    bound = [job["job_id"] for job in jobs_of(document)]
    if len(set(bound)) != len(bound):
        faults.append("every job_id is distinct; these are " + repr(bound))
    # W02X: A TERMINAL JOB DOES NOT PIN ITS PRODUCER. Its history keeps the
    # worker id; only a live Job naming an unconfigured producer is a fault,
    # and "terminal" is the Job store owner's answer, read here read-only.
    unproduced = [job for job in jobs_of(document) if job["source_worker_id"] not in producing]
    settled = terminal_jobs(document, [job["job_id"] for job in unproduced]) if unproduced else ()
    for job in unproduced:
        if job["job_id"] not in settled:
            faults.append("job " + repr(job["job_id"]) + " names the producer "
                          + repr(job["source_worker_id"])
                          + ", which is not a configured implementation worker"
                            " and the Job is not terminal")

    # THE DISTINCT-BASE COUNT RULE NO LONGER LIVES HERE. W202663 owner212383
    # selects review212328's bounded amendment: this pure validator cannot
    # tell a RETAINED binding (whose base is history this root persisted)
    # from a NEW one, so counting distinct bases over the whole document
    # refused exactly the incremental preparation an advanced target
    # requires. The rule moved to `admissible_bases`, which runs in `prepare`
    # immediately after `conflicts` -- store-aware, still before ANY durable
    # effect, so both of this module's documented promises hold: nothing
    # durable happens until every check passes, and a fresh deployment still
    # refuses two bases before the first proposal. Each binding's base FORM
    # is still proved here, per job, above.
    if faults:
        raise BootstrapRefusal("this deployment cannot be prepared: "
                               + "; ".join(faults))
    return document


def terminal_jobs(document, job_ids, uuid=None):
    """W02X: which of `job_ids` this instance's Job store records as terminal, READ-ONLY.

    Answered by the store's owner (`admission_drain.job_terminal`). An instance
    with no Job store, or a state root that cannot name one, has recorded none.
    """
    root = document.get("state_root")
    if type(root) is not str or not os.path.isabs(root):
        return set()
    places = layout(root)
    if not os.path.isfile(places["job_store"]):
        return set()
    from baton_v12.job_manager import JobStore, admission_drain
    from tools import stage_execution
    if uuid is None:
        uuid = identity(places)[0]
    jobs = JobStore.open_readonly(places["job_store"], authority_uuid=uuid,
                                  incarnation="bootstrap-preflight", clock=stage_execution._now)
    control = _control_reader(places)
    try:
        return admission_drain.terminal_runs(jobs, list(job_ids), admission_drain.observer(control))
    finally:
        jobs.close()
        if control is not None:
            control.close()


def _control_reader(places):
    """07H: this instance's control store, read-only, so the Run predicates see a worker's
    observed ending (`admission_drain.observer`); None when it has none."""
    if not os.path.isfile(places["control_store"]):
        return None
    from baton_v12.worker_manager.store import ControlStore
    from tools import stage_execution
    return ControlStore.open_readonly(places["control_store"], incarnation="bootstrap-preflight", clock=stage_execution._now)


def record_workspace_group(places, workers, channel, identity, *, stream):
    """07R (P5): record `workers`' one workspace group in the instance's (`places`) control store, through its one
    owner (`configure_workspace_group`), so a never-started instance's durable read (`pool upgrade-image`, status)
    finds it. It used to be recorded only at the manager's first start.

    THE CALLER EXCLUDES A START: `install` calls it under its own lock before the selector exists (no start can
    name the instance yet), and every repeat of an installed instance through `record_after_repeat`, under
    `stack.admission`. A group already recorded (journalled) is left alone, usable by this shell or not; workers
    naming more than one group are left to the start, which refuses that. IT NEVER RAISES: the configuration is
    already published, and a failure here defers the recording to the first `instance start`, which
    `_group_deferred` names with the exact commands. Nothing is undone."""
    from baton_v12.worker_manager.store import ControlStore
    from baton_v12.worker_manager.workspaces import configure_workspace_group

    gid = _workspace_group_of(workers)
    if gid is None or not os.path.isfile(places["control_store"]):
        return None
    try:
        if _group_recorded(places):
            return None
        store = ControlStore.open(places["control_store"], incarnation="bootstrap-workspace-group",
                                  clock=lambda: _initialized_at(None))
        try:
            configure_workspace_group(store, gid)
        finally:
            store.close()
    except Exception as failure:                             # noqa: BLE001 -- deferred to the first start, said
        _group_deferred(places, gid, channel, identity, "%s: %s" % (type(failure).__name__, str(failure)[:300]),
                        stream=stream, fix="fix that (a group just joined needs a new login), then ", error=failure)
        return None
    print("workspace     group %s recorded for this instance's workers" % gid, file=stream)
    return gid


def _group_recorded(places):
    """07R: is a workspace group already recorded (journalled) in the instance's control store? A read only."""
    from baton_v12.worker_manager.workspaces import CONFIGURE_OPERATION
    with _control_reader(places) as control:
        return control.operation_record(CONFIGURE_OPERATION) is not None


def _workspace_group_of(workers):
    """The workers' one workspace group, or None (none named, or more than one: the start refuses that)."""
    groups = {(one.get("deployment") or {}).get("workspace_group") for one in workers if type(one) is dict} - {None}
    return next(iter(groups)) if len(groups) == 1 else None


def _group_deferred(places, gid, channel, identity, reason, *, stream, fix="", error=None):
    """07R (review r3): THE ONE REPORT of a workspace group not recorded now -- every path that could not record
    it says so, why, and the exact commands (`instance.lifecycle`) whose start records it. Never silent. R144: and
    the commands ERROR, the refusal that deferred it, carries (`command_errors.print_exits`)."""
    from tools import command_errors, instance
    line = lambda verb: "`" + instance.lifecycle(places, verb, channel, identity) + "`"  # noqa: E731
    print("workspace     group %s not recorded yet (%s); %srecord it by starting the instance once: %s, wait until "
          "%s says it is serving, then %s. `pool upgrade-image` needs it recorded"
          % (gid, reason, fix, line("start"), line("status"), line("stop")), file=stream)
    if error is not None:
        command_errors.print_exits(error, stream)


def record_after_repeat(state_root, workers, *, stream, holds_admission=False):
    """07R (P5, review r2/r3): THE ONE STEP every repeat of an installed instance ends with -- a direct `instance
    bootstrap --inputs` and `pool add-worker` / `remove-worker` alike: the workers' workspace group is recorded
    (`record_workspace_group`) under `stack.admission`, the lock `instance start` takes, and only while the stack
    is stopped.

    `holds_admission=True` IS A CLAIM THAT THE CALLER HOLDS `stack.admission` (the pool commands take it around
    their stopped check and the repeat); no caller makes it otherwise. Without it this step takes the lock itself.
    A lock it could not take, or a stack that is not stopped, is NOT success: `_group_deferred` reports it with
    the commands that record the group. A checkout deployment, which has no selector, records it at its first
    start."""
    import contextlib
    from tools import instance, runtime_upgrade, stack

    selector = instance.installed(state_root)
    gid = _workspace_group_of(workers)
    if selector is None or gid is None:
        return None
    places, channel, identity = instance.layout(state_root), instance.channel(selector), selector.get("identity")
    with contextlib.ExitStack() as held:
        try:
            if not holds_admission:
                held.enter_context(stack.admission(Path(selector["state"])))
            runtime_upgrade._stopped(Path(selector["state"]))
        except (stack.StackRefusal, runtime_upgrade.UpgradeRefusal) as refusal:
            try:                                 # review r4: a serving manager may have recorded it; say so only if not
                if os.path.isfile(places["control_store"]) and _group_recorded(places):
                    return None
            except Exception:                    # noqa: BLE001 -- unreadable now: the deferral below says what to run
                pass
            # 07Z (07R review r5): the reason WHOLE -- a cut could halve a command it names.
            _group_deferred(places, gid, channel, identity, str(refusal), stream=stream, error=refusal)
            return None
        return record_workspace_group(places, workers, channel, identity, stream=stream)


def _instructions_of(worker):
    """07U: the role-instructions identity a worker's manifest binds (which template it was composed for)."""
    return ((worker.get("deployment") or {}).get("input_manifest") or {}).get("role_instructions_digest")


def _add_worker_words(role):
    from tools import pool  # pool imports this module
    return pool.add_worker_words(role)


def _routing_faults(document, reviewers, producers):
    """Every fault in the native handoff routing selection, or none.

    FAIL-CLOSED ON THE ADDRESS. A reviewer this deployment serves no review
    worker for could never be delivered a question, so a request addressed to
    it would hold forever; that is refused here when workers are configured
    at all. An instance installed with no workers names the address it WILL
    serve, exactly as it names its receipt participants.
    """
    if ROUTING[0] not in document:
        return []
    routing = document[ROUTING[0]]
    what = ROUTING[0]
    if type(routing) is not dict:
        return [what + " is one object naming " + " and ".join(_ROUTING)
                + ", not " + type(routing).__name__]
    faults = []
    for name in _ROUTING:
        if type(routing.get(name)) is not str or not routing.get(name):
            faults.append(what + "." + name + " names one participant")
    if faults:
        return faults
    # THE AUTHORITY'S OWN GRAMMAR, APPLIED HERE AND NOT A SECOND LOOSER ONE
    # (review 2026-11-20T20-53-37Z R4a). `_compose` persists this selection
    # through the generic policy writer, which accepts any owned JSON; what
    # refuses a malformed address is the Authority's semantic READ, which every
    # handoff-capable preparation makes -- so an installation that accepted
    # `not-an-address` here reported success and could never prepare a turn.
    # The selection is held to exactly the validator that read will apply,
    # before any directory, store, policy or configuration effect.
    from baton_v12.authority.errors import Refusal
    from baton_v12.authority.messages import check_routing

    try:
        check_routing({"schema": ROUTING_SCHEMA,
                       "reviewer": routing["reviewer"],
                       "decision_recipient": routing["decision_recipient"]},
                      what=what)
    except Refusal as refused:
        # The grammar of both addresses AND the one-address-for-both-roles
        # rule are the validator's own, stated once there.
        return [str(refused)]
    if reviewers and routing["reviewer"] not in reviewers:
        faults.append(what + ".reviewer " + repr(routing["reviewer"])
                      + " is not a configured review worker's participant ("
                      + ", ".join(sorted(reviewers)) + "); a question is "
                      "addressed to the reviewer this deployment serves")
    if routing["reviewer"] in producers:
        faults.append(what + ".reviewer " + repr(routing["reviewer"])
                      + " is an implementation participant; an implementer's "
                      "question is not answered by an implementer")
    return faults


def _routing_preflight(document):
    """The routing selection's own faults, raised BEFORE any installer effect.

    ONLY THE SELECTION. `held` proves the whole document inside `prepare`, and
    the installer's admissions (the runtime, the repositories, the prerequisite
    roots) deliberately precede it so that their own refusals are reached and
    reported in their own words; a malformed routing address, though, would
    be persisted by `_compose` through the generic policy writer and refused
    only at the Authority's semantic read -- so it is held here first, with
    exactly the check `held` makes.
    """
    if type(document) is not dict or ROUTING[0] not in document:
        return
    faults = _routing_faults(document, *_routing_participants(document))
    if faults:
        raise BootstrapRefusal("this deployment cannot be prepared: "
                               + "; ".join(faults) + ". Nothing was changed.")


def _role_participants(document):
    """The participants of the workers configured for the producer lane and for the review lane, by role."""
    workers = [one for one in workers_of(document) if type(one) is dict]
    return tuple({one.get("participant") for one in workers if one.get("role") == role}
                 for role in ("implementation", "review"))


def _routing_participants(document):
    """084B1c: (reviewers, producers) for the routing rules. A worker with no role serves both lanes, so a question
    may be addressed to one -- unless a Job nominates it as its producer: the Authority refuses an implementer's
    question routed to that implementer (`authority.messages`), so a nominated producer counts as a producer."""
    producers, reviewers = _role_participants(document)
    workers = [one for one in workers_of(document) if type(one) is dict]
    # A project-pool Job pins no producer (`capacity`'s affinity is None), so only a pinned one counts.
    nominated = {job.get("source_worker_id") for job in jobs_of(document)
                 if type(job) is dict and not job.get("project_pool")}
    reviewers |= {one.get("participant") for one in workers if one.get("role") is None}
    producers |= {one.get("participant") for one in workers if one.get("worker_id") in nominated}
    return reviewers, producers


def routing_of(document):
    """The native handoff routing this document selects, as the Authority
    policy document, or `None`."""
    if ROUTING[0] not in document:
        return None
    held = document[ROUTING[0]]
    return {"schema": ROUTING_SCHEMA, "reviewer": held["reviewer"],
            "decision_recipient": held["decision_recipient"]}


# -- the external layout ------------------------------------------------------


def layout(root):
    """Where each durable thing lives under the one root the operator chose."""
    root = Path(root)
    # THE FOUR STORES LIVE UNDER `db/`, and the stage deployment's own mutable
    # root beside them rather than under `state/`. W183883: `tools.instance`
    # derives exactly these places from a destination, and two layouts that
    # disagreed about where a Job store is would be two deployments sharing a
    # name. `state/` is the STACK's process records, which is a different thing
    # from the stage deployment's workspace root and is kept a different path.
    return {"state_root": str(root),
            # WHERE THIS INSTANCE'S IDENTITY PERSISTS, in its own file.
            # OWNER-FRESH-INSTALL-20260916.md: it is generated once and reused
            # by every later operation. It is NOT kept only in the record,
            # because a record is custody evidence about BINDINGS and is read
            # beside the emitted configuration -- an instance that binds
            # nothing still has an identity, and the identity has to be
            # readable before either of those documents exists.
            "identity": str(root / "authority-identity.json"),
            "authority_store": str(root / "db" / "authority.sqlite3"),
            "job_store": str(root / "db" / "jobs.sqlite3"),
            "control_store": str(root / "db" / "control.sqlite3"),
            "integration_store": str(root / "db" / "integration.sqlite3"),
            "deployment_state": str(root / "deployment-state"),
            "record": str(root / "bootstrap.json"),
            # W361912: WHAT THIS INSTALL CONSUMED, kept for the additive
            # bindings that prepare from it. `fresh_attempt_ports` names this
            # exact file; naming it here too means one layout answers where
            # every document of an instance lives.
            "install_inputs": str(root / "install-inputs.json"),
            # AND THE NAME A PARTIAL WRITE WOULD OCCUPY. `custody` refuses a
            # link or a leftover here before anything is created, which is
            # what closes the link-traversal the reviewer's probe found.
            "install_inputs_temporary":
                str(root / "install-inputs.json.partial"),
            "configuration": str(root / "deployment.json")}


def variant(document):
    """Which accepted schema this deployment actually is.

    [F1]: this was chosen by Job COUNT alone, and `/1` permits only ONE worker
    per role. A single Job served by a two-producer pool therefore passed this
    helper and emitted a document the manager refuses. The shape of the POOL is
    half the answer.
    """
    by_role = {}
    for worker in workers_of(document):
        by_role.setdefault(worker["role"], []).append(worker["worker_id"])
    one_each = all(len(by_role.get(role, [])) == 1 for role in ROLES)
    # W385695: AND A DEPLOYMENT THAT INSTALLS A PUBLICATION WORKER SAYS ITS
    # BINDINGS OUT LOUD. That worker exists to serve recovery Jobs, each of
    # which is a SECOND Job bound beside the one it recovers -- and the
    # one-Job document derives its single binding and can name no other. So
    # such a deployment is the multi-Job document from the start, rather than
    # one that would have to change shape at its first recovery.
    if by_role.get(PUBLICATION_ROLE) or any("work_selection" in job or "project_source" in job for job in jobs_of(document)):
        one_each = False
    # 084B1c: AND A POOL WITH A ROLE-LESS WORKER NAMES EACH JOB'S PRODUCER: `/1` derives one producer per role and
    # would drop the explicit source-worker binding.
    if None in by_role:
        one_each = False
    # AN INSTANCE THAT BINDS NOTHING IS THE MULTI-JOB DOCUMENT WITH AN EMPTY
    # BINDING LIST. `/1` DERIVES its single binding from its own global Work,
    # base and target, so it cannot express "none" -- the shape that can is the
    # one that says its bindings out loud.
    return (ONE_JOB_SCHEMA if len(jobs_of(document)) == 1 and one_each
            else MULTI_JOB_SCHEMA)


def configuration(document, principals=None):
    """The `stage_execution` document this deployment composes from.

    ONE JOB OR SEVERAL, and the schema follows the deployment rather than a
    preference. A `/1` document DERIVES its single binding from members it
    already carries and is refused if it also names `job_bindings`; a `/2`
    document names each Job's own Work, base, target and producer. Both are
    `stage_execution`'s rules, and this writes whichever one the operator's
    Jobs actually are.
    """
    places = layout(document["state_root"])
    jobs = jobs_of(document)
    # THE DERIVED IDENTITIES AND PATHS GO IN HERE, not afterwards. [F1]: they
    # used to be grafted on after the Authority had been composed, so what was
    # validated -- when anything was -- was not what was written.
    workers = []
    for one in workers_of(document):
        deployment = dict(one["deployment"],
                          participant=one["participant"],
                          authority_store=places["authority_store"],
                          authority_uuid=document["authority_uuid"],
                          launch_role=one["role"])
        if principals is not None:
            deployment["principal"] = principals[one["participant"]]
        workers.append({"worker_id": one["worker_id"], "role": one["role"],
                        "deployment": deployment})
    chosen = variant(document)
    built = {
        "schema": chosen,
        "authority_store": places["authority_store"],
        "authority_uuid": document["authority_uuid"],
        "integration_store": places["integration_store"],
        "state_root": places["deployment_state"],
        "pool_generation": document["pool_generation"],
        "policy_generation": document["policy_generation"],
        "checkpoint_profile": document["checkpoint_profile"],
        "integration_profile": document["integration_profile"],
        "retention_policy_digest": document["retention_policy_digest"],
        "retention_disposition": document["retention_disposition"],
        "receipt_participants": dict(document["receipt_participants"]),
        "workers": workers}
    if jobs:
        # THE SAME WORK ON BOTH AXES. `_held_bindings` requires the
        # implementation and review Work IDs to be equal, so one input member
        # answers for both rather than two that could disagree.
        built["job_work_id"] = jobs[0]["work_id"]
        built["review_work_id"] = jobs[0]["work_id"]
        built["line_declared_base"] = jobs[0]["line_declared_base"]
        built["canonical_target_id"] = jobs[0]["canonical_target_id"]
    if chosen == MULTI_JOB_SCHEMA:
        # AND THE EMPTY LIST WHEN THERE ARE NONE, which is the instance-only
        # deployment `stage_execution` admits: no global Work, base or target,
        # because those are facts about a Job and this binds none.
        built["job_bindings"] = [
            {"job_id": job["job_id"], "job_work_id": job["work_id"],
             "review_work_id": job["work_id"],
             "line_declared_base": job["line_declared_base"],
             "canonical_target_id": job["canonical_target_id"],
             "source_worker_id": job["source_worker_id"],
             **({"project_pool": job["project_pool"]} if "project_pool" in job else {}),
             **({"project_source": job["project_source"]} if "project_source" in job else {}),
             **({"work_selection": job["work_selection"]} if "work_selection" in job else {})} for job in jobs]
    # W321608: THE INSTANCE'S SOURCE SELECTION STAYS IN THE INSTALL DOCUMENT.
    # The emitted `/2` configuration carries a base only inside its Job
    # bindings; a never-bound instance's base is read from `install-inputs
    # .json` by the creation port when the first Job is bound, so it is
    # accepted above and deliberately not written into the configuration.
    for name in (one for one in OPTIONAL if one not in INSTANCE_SOURCE):
        # PRESENT, not merely non-null. REVIEW 2026-09-16T11-14-19Z [G2]: this
        # read `is not None`, so an explicitly supplied `null` was dropped and
        # the consumer defaulted it -- turning an INVALID request into a
        # different VALID one, and hiding from the accepted validator what the
        # operator actually supplied. Omission stays omission; anything present
        # travels, and is refused downstream if it is not a legal value.
        if name in document:
            built[name] = document[name]
    return built


def capacity(document):
    """What this deployment can actually serve, said rather than implied.

    A PRODUCER COUNT IS NOT A CONCURRENCY CLAIM. Each Job is bound to ONE
    producer, one Work, one line and one canonical target; review and
    integration are served by the workers configured for those roles, and the
    accepted composition serializes against a shared target. So what this
    reports is what is CONFIGURED and how the Jobs are bound to it -- not a
    promise that arbitrary Jobs traverse review and integration at once.
    """
    by_role = by_lane(workers_of(document))
    jobs = jobs_of(document)
    return {"schema": variant(document),
            "workers_by_role": {role: sorted(one["worker_id"] for one in by_role.get(role, []))
                                for role in ROLES},
            "jobs": len(jobs),
            "job_affinity": {job["job_id"]: (None if job.get("project_pool") else job["source_worker_id"])
                             for job in jobs},
            "targets": sorted({job["canonical_target_id"] for job in jobs}),
            "note": ("this instance binds no Job and configures no execution "
                     "capacity; it serves a real idle scheduler and publisher "
                     "over empty stores, and a worker, a Work, a declared "
                     "base, a canonical target and a producer are supplied "
                     "together when a Job is created"
                     if not jobs and not workers_of(document) else
                     "this instance configures a pool and binds no Job; a "
                     "Work, a declared base and a canonical target are "
                     "supplied when a Job is created" if not jobs else
                     "each Job binds a project pool or pinned producer, one Work, one declared "
                     "base and one canonical target; Jobs sharing a canonical "
                     "target are serialized at integration by the accepted "
                     "composition, so this is configured capacity rather than "
                     "a concurrency guarantee")}


# -- the Authority ------------------------------------------------------------


def principals_for(places, document, *, opener=None):
    """Who each configured endpoint resolves to, CREATING NOTHING.

    [F1] requires the emitted configuration to be validated before anything
    durable happens, and a configuration carries principals -- so they have to
    be derivable without a store this run may end up refusing to build.

    They are. `Authority.principal_of` is a READ that writes nothing: it answers
    a binding when the deployment has made one, and the Authority's own default
    otherwise. So an Authority that already exists is ASKED, because an operator
    may have bound an endpoint; one that does not exist has no bindings to ask
    about, and `principal_for_endpoint` -- the Authority package's own function,
    not a second opinion about identity -- is the answer by construction.
    """
    from baton_v12.authority.principals import principal_for_endpoint

    wanted = sorted({one["participant"] for one in workers_of(document)}
                    | set(document["receipt_participants"].values())
                    | {document["integration_profile"]["integrator_participant"]})
    if not Path(places["authority_store"]).exists():
        return {who: principal_for_endpoint(who) for who in wanted}
    try:
        authority = _authority(places, document["authority_uuid"], opener=opener)
    except Exception as failure:                             # noqa: BLE001
        # An Authority already here under another uuid is an operator-facing
        # fact about this root, not a package exception to leak.
        raise BootstrapRefusal(
            "the Authority already at " + places["authority_store"]
            + " will not answer for this document: " + str(failure)
            + ". Nothing was changed.")
    try:
        return {who: authority.principal_of(who) for who in wanted}
    finally:
        dispose = getattr(authority, "dispose", None)
        if dispose is not None:
            dispose()


def _authority(places, uuid, *, opener=None):
    """Open this deployment's own Authority, creating it only if it is absent."""
    if opener is not None:
        return opener(places["authority_store"], uuid)
    from baton_v12.authority import Authority

    if Path(places["authority_store"]).exists():
        return Authority.open(places["authority_store"],
                              expected_authority_uuid=uuid)
    owner_directory(Path(places["authority_store"]).parent)
    return Authority.create(places["authority_store"], authority_uuid=uuid)


def _compose(authority, document, *, stream):
    """Identities, Works, routes and grants -- derived, and repeatable.

    A Work that already exists bound as this document binds it is left exactly
    as it is. One bound DIFFERENTLY is REFUSED: where a Job's line and target
    live is not something a setup command may quietly move.
    """
    created = []
    integrator = document["integration_profile"]["integrator_participant"]
    for worker in workers_of(document):
        for route in dict.fromkeys(ROUTES[lane] for lane in lanes_of(worker["role"])):
            authority.add_route_handler(route, worker["participant"])
            print("route %-14s -> %s" % (route, worker["participant"]), file=stream)
    # W385331: THE NATIVE HANDOFF ROUTING IS INSTANCE POLICY, set whether or
    # not a Job is bound -- it names addresses, not a Work -- and said out
    # loud, for the owner grant's reason. The reviewer's grant is per bound
    # Work below, exactly as the receipt grants are.
    routing = routing_of(document)
    if routing is not None:
        authority.set_policy("native_handoff_routing", routing)
        print("routing%-14s reviewer %s, decisions to %s"
              % ("", routing["reviewer"], routing["decision_recipient"]),
              file=stream)

    # NO JOB, NO WORK, NO GRANT. OWNER-FRESH-INSTALL-20260916.md: "Do not
    # create placeholder Work, Jobs or per-Work grants to satisfy the old
    # composition validator." A grant is made in a bound Work's OWN scope, so
    # an instance with no Work has no scope to grant anything in; the receipt
    # participants and the integrator are configured and granted when a Job
    # brings a Work with it.
    # 05O, 08X: THE OWNER DISPOSES OF JOBS THAT NO BINDING BROUGHT. `job
    # create`, capture and `job load` make Jobs in the deployment scope with no
    # binding, so the owner's grants there do not wait for one: without them a
    # fresh install could not close, finish or approve a Job it created.
    owner = document.get("owner_participant")
    if owner:
        from baton_v12.authority.principals import DEPLOYMENT_SCOPE
        grant_missing(authority, owner, OWNER_GRANTS, DEPLOYMENT_SCOPE)
        print("owner %-14s %s in %s" % ("", "/".join(OWNER_GRANTS), DEPLOYMENT_SCOPE), file=stream)
    if not jobs_of(document):
        print("job   none; no Work, " + ("" if owner else "grant ") + "or placeholder was created"
              + ("; the owner's grants above are the deployment scope's, not a Work's" if owner else ""),
              file=stream)
    for job in jobs_of(document):
        held_work = _work(authority, job["work_id"])
        if held_work is None:
            authority.create_work(job["work_id"], ROUTES["implementation"],
                                  operation_id="bootstrap-" + job["job_id"],
                                  contract="v12-assignment-1")
            created.append(job["work_id"])
            held_work = _work(authority, job["work_id"])
            print("work  %-14s created on %s"
                  % (job["work_id"], ROUTES["implementation"]), file=stream)
        else:
            print("work  %-14s already exists; left alone"
                  % job["work_id"], file=stream)
        scope = held_work["scope"]
        for name, capability in GRANTS.items():
            grant_missing(authority, document["receipt_participants"][name], (capability,), scope)
        grant_missing(authority, integrator, (INTEGRATOR_GRANT,), scope)
        print("grant %-14s %s in its own scope"
              % (job["work_id"], "/".join(sorted(GRANTS.values())
                                          + [INTEGRATOR_GRANT])), file=stream)
        # W321689: THE SELECTED OWNER, in the same Work's own scope and said
        # out loud. A human disposition that was configured silently would be
        # indistinguishable from one that was not configured at all -- which is
        # how the close grant came to be missing without anybody noticing.
        owner = document.get("owner_participant")
        if owner:
            grant_missing(authority, owner, OWNER_GRANTS, scope)
            print("owner %-14s %s in its own scope; no verify or review grant"
                  % (job["work_id"], "/".join(OWNER_GRANTS)), file=stream)
        # W385331: THE ACTUAL REVIEWER'S ANSWERING GRANT, in the same Work's
        # own scope. Not `review`: a reply is not a technical review receipt.
        if routing is not None:
            grant_missing(authority, routing["reviewer"], (ANSWER_GRANT,), scope)
            print("answer%-14s %s to %s in its own scope; no review grant"
                  % ("", ANSWER_GRANT, routing["reviewer"]), file=stream)
    _canonical_target(authority, document, stream=stream)
    return created


def _canonical_target(authority, document, *, stream):
    """THE REVISION THE FIRST PROPOSAL IS OFFERED AGAINST, established here.

    W197661, found by running the installed lifecycle to its first publication.
    `integration.driver.publish_candidate` compares the worker's declared base
    with `Authority.canonical_target()`, and nothing in a fresh deployment ever
    set it -- so it answered its own placeholder, `"base-1"`, and every first
    publication was refused with "the Authority's canonical target is a full
    lower-case object name ...; this is 'base-1'". The stage deferred
    `conclude` and asked again forever: a runtime that finished, a manager that
    looked well, and nothing that said why. That is the same shape as the
    incident this Work came from.

    `set_policy` ALREADY EXISTS for the other end of the line -- integration
    advances the target with it when a proposal is accepted. What was missing
    is the FIRST value, and a deployment that names `line_declared_base` per
    Job is a deployment that has already been told it.

    ONE VALUE, AND THE CONSTRAINT IS HELD IN PREFLIGHT. The policy is a single
    revision, so Jobs declaring DIFFERENT bases cannot all be expressed --
    which `held` refuses, before this module opens a writable Authority or
    composes one route, Work or grant. Review200179 [R2] found that refusal
    here instead, which left partial Authority state behind. By the time this
    runs the document has already been proved to name exactly one base.

    REPEATABLE, AND IT NEVER MOVES A TARGET THAT HAS ADVANCED. A deployment
    whose Authority already holds a real target keeps it: re-running setup
    after integration accepted a proposal must not rewind the line.
    """
    jobs = jobs_of(document)
    if not jobs:
        return
    declared = sorted({job["line_declared_base"] for job in jobs})
    # THE PLACEHOLDER BELONGS TO THE ACCESSOR THAT FALLS BACK TO IT, and is
    # read from `Core` rather than restated here: a second copy of the string
    # is how the two would drift. Taken from the CLASS rather than from the
    # instance, because a double standing in for an Authority answers
    # `canonical_target()` and need not carry its constants.
    from baton_v12.authority.core import UNESTABLISHED_TARGET

    held = authority.canonical_target()
    if held != UNESTABLISHED_TARGET:
        if len(declared) == 1 and declared[0] == held:
            print("target%-15s already established; left alone" % "", file=stream)
        else:
            print("target%-15s %s already established and NOT moved; this "
                  "setup declares %s" % ("", held, ", ".join(declared)),
                  file=stream)
        return
    if len(declared) != 1:
        # UNREACHABLE THROUGH `prepare`, and it is a refusal rather than an
        # assumption: this function is also importable, and a caller that
        # skipped the preflight must not silently establish one Job's base.
        raise BootstrapRefusal(
            "an Authority holds ONE canonical target and this deployment's "
            "Jobs declare %d different bases (%s); this is proved in preflight "
            "and reaching it here means the document was never held"
            % (len(declared), ", ".join(declared)))
    authority.set_policy("canonical_target", declared[0])
    print("target%-15s %s established from line_declared_base"
          % ("", declared[0]), file=stream)


def _work(authority, work_id):
    try:
        return authority.project_work(work_id)
    except Exception:                                        # noqa: BLE001
        return None


def grant_missing(authority, participant, capabilities, scope):
    """08X: THE ONE grant write of this composition: each of `capabilities`
    that `participant` does not already hold in `scope`, and nothing else, so
    a held grant is never rewritten and moves no policy generation. (A
    repeated bootstrap's route and routing-policy writes still advance it;
    the runtime repair, `grant_owner`, writes nothing else.) Answers the
    capabilities granted."""
    missing = [one for one in capabilities if not authority.holds_capability(participant, one, scope=scope)]
    for capability in missing:
        authority.grant_capability(participant, capability, scope=scope)
    return missing


def owner_repair_argv(selector_path):
    """08X: the argv that grants the installed instance at `selector_path`
    its configured owner's missing owner grants (`grant_owner`): the
    instance's own command's `instance upgrade-runtime` with its installed
    runtime, which on an unchanged runtime only adds those grants while the
    stack serves."""
    from tools import instance
    places = instance.layout(instance.read(selector_path)["destination"])
    return [places["command"], "instance", "upgrade-runtime", "--instance", str(selector_path), "--distro", places["distro"]]


def owner_refusal(authority, participant, capability, scope, selector_path, said, *, retry=None, tail="nothing was changed"):
    """08X: THE ONE refusal for a participant without an owner `capability`
    in `scope`, carrying its fixes as argv exits: the owner repair
    (`owner_repair_argv`) when the instance's configured owner lacks it too,
    then `retry(owner)` -- the same act as the owner -- when given. With no
    instance, or no configured owner, it says that no command grants it and
    that configuring an owner is an owner decision. Answers the refusal."""
    from baton_v12.exits import attach, exit as _exit
    from tools import command_errors, instance, work_command
    owner, problem = (None, "no installed instance records this Authority") if selector_path is None else \
        work_command._inputs(instance.read(selector_path))
    if owner is None:
        return command_errors.CommandRefusal(
            said + "; " + (problem or "this instance configures no owner_participant") + ", so no owner is known and no "
            "command grants " + capability + "; configuring an owner is an owner decision (" + work_command.RECONFIGURING
            + "); " + tail)
    exits = []
    if participant == owner or not authority.holds_capability(owner, capability, scope=scope):
        exits.append(_exit("Repair", owner_repair_argv(selector_path),
                           "grant the instance owner " + owner + " its missing owner grants (on an unchanged runtime only "
                           "those; the stack may keep serving)"))
    words = retry(owner) if retry is not None else None
    if words is not None:
        exits.append(_exit("Retry", command_errors.installed_argv(words), "the same act as the instance owner " + owner))
    fixes = "; then ".join(one["text"] + ": " + command_errors.named(one["command"]) for one in exits)
    return attach(command_errors.CommandRefusal(
        said + "; " + (fixes if exits else "retry as the instance owner " + owner)
        + ("; then rerun this command" if words is None and exits else "") + "; " + tail), exits)


def _owner_scopes(authority):
    """05O, 08X: where the owner needs `OWNER_GRANTS`: the deployment scope,
    which created, captured and loaded Jobs are made in, and the own scope of
    every existing Work (an explicitly scoped Job included), once each."""
    from baton_v12.authority.principals import DEPLOYMENT_SCOPE

    scopes = [DEPLOYMENT_SCOPE]
    for work_id in authority.works_with_labels(all_of=[], none_of=[]):
        work = _work(authority, work_id)
        if work is not None and work["scope"] not in scopes:
            scopes.append(work["scope"])
    return scopes


def grant_owner(places, authority_uuid, *, stream):
    """05O, 08X: grant an EXISTING instance's configured owner each of
    `OWNER_GRANTS` in every `_owner_scopes` scope where it is missing, and
    nothing else.

    The owner is the instance's own `install-inputs.json` `owner_participant`;
    nothing is inferred and no other participant gains a grant. Only a missing
    grant is written, so a rerun writes nothing and moves no policy
    generation. Owner ruling 2026-12-21 (Job 08X): "we don't ever want to
    revoke from the owner" -- the installed owner always holds every owner
    grant, and this restores any that is missing (superseding 05O).
    An instance with no store, no inputs or no configured owner is left alone
    and says so. Answers the (capability, scope) pairs granted.
    """
    from baton_v12.authority import Authority

    if not os.path.isfile(places["authority_store"]) or not os.path.isfile(places["install_inputs"]):
        return []
    document = json.loads(Path(places["install_inputs"]).read_bytes())
    owner = document.get("owner_participant") if isinstance(document, dict) else None
    if not isinstance(owner, str) or not owner:
        print("owner     none configured; no owner grant was added", file=stream)
        return []
    granted = []
    with Authority.open(places["authority_store"], expected_authority_uuid=authority_uuid) as authority:
        for scope in _owner_scopes(authority):
            granted += [(capability, scope) for capability in grant_missing(authority, owner, OWNER_GRANTS, scope)]
    for scope in dict.fromkeys(scope for _, scope in granted):
        print("owner     %s granted %s in %s"
              % (owner, "/".join(one for one, where in granted if where == scope), scope), file=stream)
    return granted


# -- the command --------------------------------------------------------------


def commands(places, configured):
    """The exact exports `just start` needs, ready to paste."""
    import shlex                                     # 061 N2: each value is one quoted shell word
    return "\n".join([
        "export BATON_V12_JOB_STORE=" + shlex.quote(places["job_store"]),
        "export BATON_V12_CONTROL_STORE=" + shlex.quote(places["control_store"]),
        "export BATON_V12_AUTHORITY_UUID=" + shlex.quote(configured["authority_uuid"]),
        "export BATON_V12_STAGE_EXECUTION_CONFIG=" + shlex.quote(places["configuration"])])


def record_of(document):
    """What this bootstrap prepared, keyed by Job and independent of schema.

    [F2]: comparison used to read the EMITTED configuration, where a `/1`
    document has no Job identifiers at all -- so a `/2` deployment repeated as
    `/1` compared `None` against the previous Job keys, matched nothing, dropped
    a Job and rebound the other one, and reported success. What is compared now
    is this module's OWN record, written in one shape whichever variant is
    emitted, so a one-to-many or many-to-one repeat is comparable at all.
    """
    return {"schema": RECORD_SCHEMA,
            "authority_uuid": document["authority_uuid"],
            "bindings": {job["job_id"]: {
                "work_id": job["work_id"],
                "line_declared_base": job["line_declared_base"],
                "canonical_target_id": job["canonical_target_id"],
                "source_worker_id": job["source_worker_id"],
                **({"project_pool": job["project_pool"]} if "project_pool" in job else {}),
                **({"project_source": job["project_source"]} if "project_source" in job else {})}
                for job in jobs_of(document)}}


def _previous(places):
    """This root's own record: absent, unreadable, or what it says.

    UNREADABLE IS NOT ABSENT. A corrupt record, or one this helper did not
    write, means the identity of whatever is already configured here is
    UNKNOWN -- not proven to be nothing -- and overwriting unknown state is
    exactly what a repeated setup must not do.
    """
    place = Path(places["record"])
    emitted = Path(places["configuration"])
    try:
        held = json.loads(place.read_bytes())
    except FileNotFoundError:
        if emitted.exists():
            return {"unreadable": True,
                    "detail": "there is a configuration at " + str(emitted)
                              + " but no record at " + str(place)
                              + ", so what it binds cannot be established"}
        return None
    except (ValueError, OSError) as failure:
        return {"unreadable": True,
                "detail": "the record at " + str(place) + " could not be read ("
                          + type(failure).__name__ + ")"}
    problem = _malformed_record(held, place)
    if problem is not None:
        return {"unreadable": True, "detail": problem}
    drifted = _drifted(places, held)
    if drifted is not None:
        return {"unreadable": True, "detail": drifted}
    return held


_BINDING = ("work_id", "line_declared_base", "canonical_target_id",
            "source_worker_id")


def _malformed_record(held, place):
    """Why this is not custody evidence, or None.

    [G1]: the schema label alone was checked, so a recognizable record whose
    binding was `{}` said nothing about that Job's prior Work, base, target or
    producer -- and `conflicts`, which compared only the members it FOUND,
    authorized every one of them to be replaced. A record that does not say
    what is bound is not evidence about what is bound.
    """
    if type(held) is not dict or held.get("schema") != RECORD_SCHEMA:
        return ("the record at " + str(place) + " is not a " + RECORD_SCHEMA
                + " document")
    uuid = held.get("authority_uuid")
    if type(uuid) is not str or len(uuid) != 32:
        return ("the record at " + str(place) + " names no readable Authority")
    bindings = held.get("bindings")
    # AN EMPTY MAPPING IS AN ANSWER NOW, AND [G1]'s FAULT IS NOT.
    # OWNER-FRESH-INSTALL-20260916.md: an installed instance binds zero Jobs,
    # so "this root holds no bindings" is a thing a record has to be able to
    # SAY. What [G1] found remains refused below: a record that names a Job and
    # then does not say that Job's Work, base, target or producer is not
    # evidence about it, and `conflicts` would authorize every one of them to
    # be replaced.
    if type(bindings) is not dict:
        return ("the record at " + str(place) + " names its bindings as "
                + type(bindings).__name__ + " rather than a mapping, so what "
                "this root holds cannot be established")
    for job_id, binding in bindings.items():
        if type(job_id) is not str or not job_id:
            return ("the record at " + str(place) + " names a Job that is not "
                    "an identifier")
        if type(binding) is not dict:
            return ("the record at " + str(place) + " binds job " + repr(job_id)
                    + " to " + type(binding).__name__ + " rather than a document")
        absent = [name for name in _BINDING if type(binding.get(name)) is not str
                  or not binding[name]]
        if absent:
            return ("the record at " + str(place) + " does not say job "
                    + repr(job_id) + "'s " + ", ".join(absent))
    return None


def _drifted(places, held):
    """Why the configuration beside this record does not match it, or None.

    [H1]: this used to read the emitted document through a hand-written partial
    projection of my own -- one that chose its representation from the
    truthiness of `job_bindings` rather than from the schema, and that dropped
    the review Work in both variants and the producer identity in `/1`. So a
    changed review Work, an unsupported schema and a changed sole producer all
    passed. A second, more permissive copy of the deployment contract is exactly
    what this must not become, and this was one.

    THE ACCEPTED VALIDATOR RESOLVES IT INSTEAD. `held_configuration` already
    reads `/1` and `/2` through `_held_bindings`, requires the implementation and
    review Works to match, and DERIVES `/1`'s `source_worker_id` from its sole
    producer -- so its normalized `job_bindings` is the one shape to compare,
    and a document it refuses is one whose meaning cannot be established at all.
    """
    from baton_v12.contracts import ContractRefusal
    from tools import stage_execution

    place = Path(places["configuration"])
    try:
        emitted = json.loads(place.read_bytes())
    except FileNotFoundError:
        return ("there is a record at " + str(places["record"]) + " but no "
                "configuration at " + str(place))
    except (ValueError, OSError) as failure:
        return ("the configuration at " + str(place) + " could not be read ("
                + type(failure).__name__ + "), so what it binds is unknown")
    if type(emitted) is not dict:
        return ("the configuration at " + str(place)
                + " is not one deployment document")
    try:
        normalized = stage_execution.held_configuration(emitted)
    except ContractRefusal as refusal:
        return ("the configuration at " + str(place) + " is not one the manager "
                "would accept (" + refusal.message + "), so what it binds is "
                "unknown")
    if normalized["authority_uuid"] != held["authority_uuid"]:
        return ("the configuration at " + str(place) + " names Authority "
                + repr(normalized["authority_uuid"]) + " and its record names "
                + repr(held["authority_uuid"]))

    bound = {one["job_id"]: one for one in normalized["job_bindings"]}
    recorded = held["bindings"]
    if None in bound:
        # A `/1` deployment binds one Job and names no identifier for it, so
        # its record must name exactly one too.
        if len(recorded) != 1:
            return ("the configuration at " + str(place) + " binds one Job and "
                    "its record names " + str(len(recorded)))
        pairs = [(list(recorded.values())[0], bound[None], None)]
    else:
        if set(bound) != set(recorded):
            return ("the configuration at " + str(place) + " binds "
                    + repr(sorted(bound)) + " and its record names "
                    + repr(sorted(recorded)))
        pairs = [(recorded[job_id], bound[job_id], job_id) for job_id in bound]
    for previous, binding, job_id in pairs:
        named = "" if job_id is None else "job " + repr(job_id) + "'s "
        # ONE AXIS, NOT TWO. A reversal probe showed that comparing
        # `review_work_id` as well proves nothing: `held_configuration` has
        # already refused any document whose two Works differ, so after
        # validation the second comparison is the first one again. A changed
        # review Work is caught -- by the validator, above -- rather than here.
        if binding["job_work_id"] != previous["work_id"]:
            return ("the configuration at " + str(place) + " binds "
                    + named + "job_work_id " + repr(binding["job_work_id"])
                    + " and its record says " + repr(previous["work_id"]))
        if binding.get("project_pool", False) != previous.get("project_pool", False):
            return "the configured execution selection differs from its retained binding"
        if binding.get("project_source") != previous.get("project_source"):
            return "the configured project source differs from its retained binding"
        for member in ("line_declared_base", "canonical_target_id",
                       "source_worker_id"):
            if binding[member] != previous[member]:
                return ("the configuration at " + str(place) + " binds "
                        + named + member + " " + repr(binding[member])
                        + " and its record says " + repr(previous[member]))
    return None


# WHAT AN INSTALLATION DERIVED AND A LATER REPEAT MUST NOT LOSE.
# Review 2026-09-16T23-16-06Z [P2]: the destination branch runs
# `workspace_bound`, `repositories_bound` and `storage_bound`; the one-operand
# branch does not. So the documented reconfiguration returned zero and quietly
# removed `integration_workspace` from the emitted configuration -- the
# selector, the runtime and the identity were all unchanged, and the
# deployment had stopped naming where integration works.
DERIVED_PATHS = ("integration_target", "integration_workspace")
_DERIVED_WORKER_PATHS = ("workspace_storage", "nominated_source")


def dropped_selections(places, configured):
    """Everything the emitted configuration here names and this one does not.

    A REPEAT PRESERVES. `conflicts` already refuses a CHANGED binding; this is
    the other half, and it is the half an installed instance actually needs:
    a member that simply stops being named is not thereby unselected, for
    exactly the reason a Job that stops being named is not unconfigured.
    """
    place = Path(places["configuration"])
    try:
        held = json.loads(place.read_bytes())
    except (FileNotFoundError, ValueError, OSError):
        return []
    if type(held) is not dict:
        return []
    found = [name for name in DERIVED_PATHS
             if held.get(name) and not configured.get(name)]
    previous = {one.get("worker_id"): one.get("deployment") or {}
                for one in held.get("workers") or [] if type(one) is dict}
    for one in configured.get("workers") or []:
        was = previous.get(one.get("worker_id"))
        if type(was) is not dict:
            continue
        deployment = one.get("deployment") or {}
        found += ["workers[" + str(one.get("worker_id")) + "]." + name
                  for name in _DERIVED_WORKER_PATHS
                  if was.get(name) and not deployment.get(name)]
    return sorted(found)


def conflicts(places, record):
    """What this root already holds that this document would change.

    A repeated bootstrap must PRESERVE state. Where a Job's Work, declared base
    or canonical target lives is not something a setup command may quietly
    move, and a Job that simply STOPS being named is not thereby unconfigured:
    its Work, its grants and whatever it has already produced are still there.
    """
    held = _previous(places)
    if held is None:
        return []
    if held.get("unreadable"):
        return [held["detail"] + ". Nothing here overwrites state it cannot "
                "identify."]
    found = []
    if held.get("authority_uuid") != record["authority_uuid"]:
        found.append("this root is already bound to Authority "
                     + repr(held.get("authority_uuid")) + " and this document "
                     "names " + repr(record["authority_uuid"]))
    for job_id, binding in held["bindings"].items():
        if job_id not in record["bindings"]:
            found.append("job %r is already prepared here and this document "
                         "does not name it; a Job that stops being named is "
                         "not thereby unconfigured" % job_id)
            continue
        # EVERY MEMBER, not only the ones this record happens to carry. [G1]:
        # iterating what was found meant an empty binding compared nothing and
        # authorized everything. `_malformed_record` has already refused a
        # record that does not carry all four.
        for member in (*_BINDING, "project_source", "project_pool"):
            if record["bindings"][job_id].get(member) != binding.get(member):
                found.append("job %r is already bound with %s %r and this "
                             "document names %r"
                             % (job_id, member, binding.get(member),
                                record["bindings"][job_id].get(member)))
    return found


# Jobs 04F/003: THE MODES AN INSTANCE'S OWN NAMES GET, named rather than
# inherited from the umask. A creation mode is umask-filtered, so an operator
# umask of 0002 made the destination and its stores 0775 and every owner
# command then refused the installation it had just made. Directories are
# 0755 and documents 0644 whatever the umask; only the prerequisite roots are
# private (PREREQUISITE_MODE).
OWNER_DIRECTORY_MODE = 0o755
OWNER_FILE_MODE = 0o644


def owner_writable(place):
    """The refusal text for a group- or other-writable owner path, or None."""
    import stat

    try:
        mode = stat.S_IMODE(os.lstat(place).st_mode)
    except FileNotFoundError:
        return None
    if not mode & 0o022:
        return None
    return (str(place) + " is writable by group or others (mode "
            + format(mode, "04o") + "); an installation's owner-controlled "
            "paths may be written only by their owner. Fix it with "
            "`chmod go-w " + str(place) + "` and retry.")


def owner_directory(place):
    """Create `place` and its missing ancestors at OWNER_DIRECTORY_MODE.

    `Path.mkdir(parents=True)` gives every directory it makes the umask's
    answer. Each directory THIS call creates is opened without following a
    link and given the explicit mode; one that already exists is left exactly
    as it is (custody and the owner gate refuse an unsafe one, naming the fix).
    """
    place = Path(place)
    missing = []
    probe = place
    while not os.path.lexists(probe) and probe != probe.parent:
        missing.append(probe)
        probe = probe.parent
    for one in reversed(missing):
        try:
            os.mkdir(one, OWNER_DIRECTORY_MODE)
        except FileExistsError:
            continue
        handle = os.open(one, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                         | os.O_CLOEXEC)
        try:
            os.fchmod(handle, OWNER_DIRECTORY_MODE)
        finally:
            os.close(handle)
    if not place.is_dir():
        raise NotADirectoryError(str(place) + " is not a directory")
    return place


def owner_file(place, like=None):
    """Give a file this attempt created the explicit OWNER_FILE_MODE -- or, with `like` (the file it is about
    to replace), that file's mode without group/other write, so a rewrite neither widens nor narrows what
    the owner chose (07S round 4: never the caller's umask, which `owner_writable` would then refuse)."""
    import stat

    mode = OWNER_FILE_MODE
    if like is not None:
        try:
            mode = stat.S_IMODE(os.lstat(like).st_mode) & ~0o022
        except FileNotFoundError:
            pass
    handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fchmod(handle, mode)
    finally:
        os.close(handle)


def _publish(place, document):
    """Atomically, so an interrupted write cannot turn a known configuration
    into partial JSON. At OWNER_FILE_MODE whatever the umask (Job 04F)."""
    temporary = Path(str(place) + ".tmp")
    temporary.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    owner_file(temporary)
    os.replace(temporary, place)


def validated(configured):
    """The emitted configuration, held to the rules the MANAGER will hold it to.

    [F1]: nothing here validated what it wrote. The nested worker `deployment`
    merely had to be nonempty, so a document missing twenty-two required worker
    members -- adapter, runtime profile, credential selection, workload,
    workspace, launch contract, review route -- was written out and an Authority
    composed for it, and the refusal arrived from `held_configuration` later,
    with durable state already made.

    THE ACCEPTED VALIDATOR IS CALLED, not reimplemented. A second, more
    permissive copy of the deployment contract is exactly what this must not
    become: the rules have one owner, and a helper that agreed with itself
    would prove nothing about what the manager accepts.
    """
    from baton_v12.contracts import ContractRefusal
    from tools import stage_execution

    try:
        stage_execution.held_configuration(configured)
    except ContractRefusal as refusal:
        raise BootstrapRefusal(
            "the deployment this document describes is not one the manager "
            "would accept, so nothing was prepared: " + refusal.message
            + ". Each worker's `deployment` member is the single-worker launch "
              "document v12/python/DEPLOYMENT.md specifies; this helper fills "
              "in only participant, principal, authority_store, authority_uuid "
              "and launch_role, and names the rest as yours to select.")
    return configured


def without_installer_members(document):
    """The document the MANAGER'S rules are applied to.

    [R1]: `repository_source` is the installer's operand. Carried into the
    emitted `stage_execution` document it is refused by that closed schema --
    so a perfectly valid input composed an Authority and then exited 2 on the
    validator. It is stripped here, once, rather than remembered at each use.
    """
    return {name: value for name, value in document.items()
            if name not in INSTALLER_ONLY}


def admissible_bases(places, document, *, opener=None):
    """Which declared bases this root may admit, decided BEFORE any effect.

    W202663 owner212383, review212328's bounded amendment. The distinct-base
    count rule lived in the pure `held` and could not tell RETAINED bindings
    from NEW ones, so a root whose target had legitimately ADVANCED (the
    approved direct-target finalization) could never admit a new Job: the
    preserved completed binding carries its historical base, the new binding
    carries the advanced one, and counting refused both together.

    THE SPLIT, on validated PERSISTED evidence and never an input assertion:

    - retained bindings are the ones this root's own persisted record names;
      `conflicts` has ALREADY refused their mutation or omission before this
      runs, so their historical bases are exactly what this root recorded;
    - a FRESH root (no persisted record, no retained binding) keeps the
      first-establishment rule byte for byte: exactly ONE distinct base
      across the whole document, refused otherwise before the first proposal;
    - an ESTABLISHED root admits NEW bindings only when they agree on ONE
      base and that base equals the Authority's CURRENT canonical target,
      read WITHOUT writing -- a stale new base, an unreadable store, or a
      root whose record exists while its target was never established all
      refuse by name.

    IT RUNS AFTER `conflicts` AND BEFORE ANYTHING DURABLE, so the module's
    no-effects-on-refusal promise is unchanged. It waives nothing: pool
    live-allocation checks, `dropped_selections` and every later validation
    stand exactly as they were.
    """
    jobs = jobs_of(document)
    if not jobs:
        return
    # THE CALLER'S LAYOUT MAY BE `tools.instance`'s (the install path hands
    # that one to `prepare_repositories`), which derives the same store and
    # record paths but not this module's `configuration` key -- and
    # `_previous` reads it. One root, one layout: recompute this module's own
    # from the document's state_root, which both callers have already set.
    places = layout(document["state_root"])
    held = _previous(places)
    retained = (set() if held is None or held.get("unreadable")
                else set(held.get("bindings") or {}))
    fresh = [job for job in jobs if job["job_id"] not in retained]
    if not retained:
        declared = sorted({job["line_declared_base"] for job in jobs})
        if len(declared) > 1:
            raise BootstrapRefusal(
                "this deployment cannot be prepared: an Authority holds ONE "
                "canonical target and this fresh deployment's Jobs declare "
                + str(len(declared)) + " different bases ("
                + ", ".join(declared) + "); the first publication compares a "
                "worker's declared base against that one value, so a "
                "deployment that cannot express its own bases is refused "
                "here rather than at the first proposal")
        return
    if not fresh:
        return
    # AN ESTABLISHED ROOT ADMITS NEW BINDINGS AT THEIR OWN DECLARED BASES.
    # Owner 2026-09-20T14:57:48Z (W202663, the generic-reference ruling): a
    # binding's declared base is OPAQUE reference metadata carried to the
    # agents that interpret it -- "take commit X, make changes, offer PR" --
    # and the coordinator neither compares it against the Authority's
    # canonical target nor forces every new binding to one value.
    # Independent Jobs run concurrently from explicit accepted bases, and
    # an accepted RESULT reaches a successor as an explicit input rather
    # than through a globally enforced Git base. The two equality rules
    # this branch used to apply (one base across new Jobs; that base equal
    # to the current canonical target) were the selected-core
    # interpretation that ruling explicitly supersedes. The FRESH-root
    # one-base rule above stays: a fresh deployment's first publication
    # still compares a worker's declared base against the one canonical
    # target the integration flow establishes, and the PR flow never
    # reaches that comparison. Retained-binding conflict checks stand
    # exactly as they were.
    for job in fresh:
        if (type(job["line_declared_base"]) is not str
                or not job["line_declared_base"]):
            raise BootstrapRefusal(
                "this deployment cannot be prepared: a new Job's "
                "line_declared_base is an explicit nonempty reference; the "
                "coordinator carries it to the Job's agents verbatim")


def pool_change_faults(document, uuid=None):
    """W02W: what this configuration would collide with or strand, READ-ONLY.

    Run while the stack may still be serving and before anything changes, so
    adding or removing a worker is refused here rather than by the manager at
    its next start. Two questions, each answered by its owning store's API
    through a read-only opener; an absent store has recorded nothing:

    1. CERTIFICATION COLLISIONS. The manager certifies each worker's runtime
       profile under `profile.certify:runtime:<name>` bound to one digest, and
       refuses to start when a configured name is already certified under a
       different digest. Also refused: two configured workers naming one
       profile name with two digests.
    2. REMOVED WORKERS STILL PINNED. A worker present in the current
       configuration and absent from this one must hold no outstanding Job
       role binding and no unreleased stage allocation.

    Answers a list of fault sentences, each naming the worker.
    """
    places = layout(document["state_root"])
    faults, named = [], {}
    for worker in workers_of(document):
        deployment = worker.get("deployment") or {}
        name, digest = deployment.get("profile_name"), deployment.get("profile_digest")
        if type(name) is not str or type(digest) is not str:
            continue
        first = named.setdefault(name, (worker["worker_id"], digest))
        if first[1] != digest:
            faults.append("worker " + repr(worker["worker_id"]) + " names runtime profile " + repr(name)
                          + " with digest " + digest + " but worker " + repr(first[0]) + " names it with "
                          + first[1] + "; recompose one of them with this build's `pool compose-worker`")
    if named and os.path.isfile(places["control_store"]):
        from baton_v12.worker_manager.offers import certified_profile
        from baton_v12.worker_manager.store import ControlStore
        from tools import stage_execution
        control = ControlStore.open_readonly(places["control_store"], incarnation="bootstrap-preflight",
                                             clock=stage_execution._now)
        try:
            for name, (worker_id, digest) in named.items():
                recorded = certified_profile(control, "runtime", name)
                if recorded is not None and recorded != digest:
                    faults.append("worker " + repr(worker_id) + " names runtime profile " + repr(name)
                                  + " with digest " + digest + ", but this instance already certified that name as "
                                  + recorded + "; the manager would refuse to start. Recompose the worker with "
                                  "this build's `pool compose-worker`, which names profiles by content")
        finally:
            control.close()
    try:
        previous = json.loads(Path(places["configuration"]).read_bytes())
    except FileNotFoundError:
        previous = {}
    removed = sorted({one["worker_id"] for one in workers_of(previous)}
                     - {one["worker_id"] for one in workers_of(document)})
    # W02X: AND A WORKER KEPT UNDER ANOTHER RUNTIME PROFILE. The manager's
    # `validate_pool` refuses a re-composition whose live stage still needs the
    # old profile, but only at its next start -- after the stack was stopped.
    profiles = {one["worker_id"]: _profile_of(one) for one in workers_of(previous)}
    recomposed = sorted(one["worker_id"] for one in workers_of(document)
                        if one["worker_id"] in profiles and _profile_of(one) != profiles[one["worker_id"]])
    # 07U: AND A WORKER REBUILT FOR ANOTHER TEMPLATE under the same runtime profile (`pool add-worker W
    # --template T`): its role instructions, so the manifest a bound Run was admitted against, change; it is held
    # exactly as a removed worker is.
    bound = {one["worker_id"]: _instructions_of(one) for one in workers_of(previous)}
    rebuilt = sorted(one["worker_id"] for one in workers_of(document)
                     if one["worker_id"] in bound and _instructions_of(one) != bound[one["worker_id"]])
    if (removed or recomposed or rebuilt) and os.path.isfile(places["job_store"]):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import JobStore, admission_drain
        from tools import stage_execution
        if uuid is None:
            uuid = identity(places)[0]
        jobs = JobStore.open_readonly(places["job_store"], authority_uuid=uuid,
                                      incarnation="bootstrap-preflight", clock=stage_execution._now)
        control = _control_reader(places)
        observed = admission_drain.observer(control)
        try:
            allocations = admission_drain.live_allocations(jobs, operations=observed)
            for worker_id in removed + rebuilt:
                pins = sorted({row["job_id"] + "/" + row["role"] for row in admission_drain.outstanding_bindings(jobs, worker_id, operations=observed)}
                              | {"stage " + row["stage_id"] for row in allocations if row["worker_id"] == worker_id})
                if pins:
                    faults.append("worker " + repr(worker_id) + " cannot be " + ("removed" if worker_id in removed
                                                                               else "rebuilt for another template")
                                  + ": it is pinned by " + ", ".join(pins) + "; wait for those Jobs to settle, or "
                                  "close it with `pool close-worker` until they do")
            if recomposed:
                pool = {"workers": [dict(worker_id=one["worker_id"], profile_name=_profile_of(one)[0], profile_digest=_profile_of(one)[1])
                                    for one in workers_of(document)],
                        **({"stage_image_upgrades": document["stage_image_upgrades"]} if document.get("stage_image_upgrades") else {})}
                try:
                    stranded = admission_drain.recomposed_pins(jobs, pool, observed)
                except ContractRefusal as refusal:
                    stranded, faults = [], faults + [str(refusal)]
                for worker_id in recomposed:
                    pins = sorted(blocker for one, blocker in stranded if one == worker_id)
                    if pins:
                        faults.append("worker " + repr(worker_id) + " cannot be recomposed under runtime profile "
                                      + repr(_profile_of(next(w for w in workers_of(document) if w["worker_id"] == worker_id))[0])
                                      + ": its live " + ", ".join(pins) + " still pins its old profile "
                                      + repr(profiles[worker_id][0]) + "; wait for that stage to settle, or select "
                                      "the change with `pool upgrade-image`")
        finally:
            jobs.close()
            if control is not None:
                control.close()
    return faults


def _profile_of(worker):
    deployment = worker.get("deployment") or {}
    return deployment.get("profile_name"), deployment.get("profile_digest")


def credential_preflight(document):
    """Prove user credential custody before installation or lifecycle effects."""
    from tools import user_credentials

    places = [worker["deployment"]["credential_sources"]
              for worker in workers_of(document)
              if worker.get("deployment", {}).get("credential_sources") is not None]
    try:
        user_credentials.preflight(places)
    except user_credentials.SourceRefusal as refusal:
        raise BootstrapRefusal(str(refusal)) from None


def pool_change_preflight(document, uuid=None):
    faults = pool_change_faults(document, uuid)
    if faults:
        raise BootstrapRefusal("this pool change is refused and nothing was changed: " + "; ".join(faults))


def prepare(document, *, stream=sys.stdout, opener=None, installing=False):
    """Prove everything, then compose. In that order, and the order is the point.

    NOTHING DURABLE HAPPENS UNTIL EVERY CHECK HAS PASSED: the input document,
    the derived identities, the emitted configuration under the manager's own
    rules, this root's existing record, and the checkout boundary. Principals
    are derivable without building anything -- `principal_of` is a read, and an
    Authority that does not exist yet has no bindings to ask about -- so the
    whole configuration can be proved before a directory is made.
    """
    document = held(without_installer_members(document))
    credential_preflight(document)
    places = layout(document["state_root"])

    tree = checkout()
    resolved = os.path.realpath(document["state_root"])
    if resolved == tree or resolved.startswith(tree.rstrip("/") + "/"):
        raise BootstrapRefusal(
            "the state root at " + document["state_root"] + " is inside the "
            "checkout at " + tree + "; mutable deployment state belongs "
            "outside the working tree, and `stage_execution` would refuse this "
            "deployment for the same reason after it had been created.")

    # THE IDENTITY IS THIS INSTANCE'S, AND IT IS RESOLVED BEFORE ANYTHING IS
    # COMPARED. A root that already has a record keeps the Authority that
    # record names; a fresh one is given a new identity here, which is what
    # makes two installations two instances rather than two names for one.
    uuid, generated = identity(places)
    document = dict(document, authority_uuid=uuid)
    print("authority %-14s %s" % (uuid[:8] + "...",
                                  "generated for this instance" if generated
                                  else "reused from this root's record"),
          file=stream)

    # THE EXISTING ROOT IS SETTLED FIRST, before this even READS an Authority.
    # [F2] asks for exactly that: uncertain existing state must be refused
    # before anything is opened, and opening a store whose uuid disagrees would
    # otherwise surface the Authority's own refusal instead of this one.
    record = record_of(document)
    found = conflicts(places, record)
    if found:
        raise BootstrapRefusal(
            "this root already holds a different deployment and nothing was "
            "changed: " + "; ".join(found) + ". A repeated bootstrap preserves "
            "what is there; if you mean a different deployment, give it its own "
            "state_root.")
    # THE DECLARED BASES, judged against what this root PERSISTED and what
    # its Authority established -- after `conflicts` proved the retained
    # bindings byte-exact, still before anything durable. W202663
    # owner212383; the rule that lived in `held` moved here so an
    # incremental preparation over an advanced target is expressible at all.
    admissible_bases(places, document, opener=opener)

    principals = principals_for(places, document, opener=opener)
    configured = validated(configuration(document, principals))
    # Work 03E: THE POOL GENERATION IS DERIVED, NOT HAND-EDITED. Once this
    # root's Job store exists, the generation is the scheduler's own answer
    # for this pool (`pool.minted_generation`, the rule start enforces): a
    # changed pool moves on by one from the ACTIVE generation, and an
    # unchanged one -- including a pool an image upgrade already advanced and
    # recorded -- keeps it, so nothing is bumped twice. A fresh root keeps
    # what the document names. So does one that configures no worker: start
    # activates no pool for it (`stage_execution`, "no capacity means no pool
    # to predict or activate"), and since install initializes the Job store
    # (Job 003) its presence alone no longer means a pool was ever activated.
    if os.path.isfile(places["job_store"]) and configured.get("workers"):
        from tools import pool
        minted = pool.minted_generation(configured, configured)
        if minted != document["pool_generation"]:
            # 07R (P3): said plainly that nothing is wrong and nothing is asked of the operator.
            print("pool      generation %d, derived from this instance's active pool (the document named %d and is "
                  "kept in step); this is expected and needs no action" % (minted, document["pool_generation"]),
                  file=stream)
            document = dict(document, pool_generation=minted)
            configured = validated(configuration(document, principals))

    # AND WHAT THIS ROOT IS ALREADY CONFIGURED WITH IS NOT SILENTLY LOST.
    # [P2]: the installation DERIVES the repository and storage paths under the
    # destination; a later one-operand repeat composes from the input alone and
    # dropped them, returning zero.
    lost = dropped_selections(places, configured)
    if lost:
        raise BootstrapRefusal(
            "this root is already configured with " + ", ".join(lost)
            + " and this document does not name " + ("it" if len(lost) == 1
                                                     else "them")
            + ". A repeated bootstrap preserves what is there, and a selection "
              "that stops being named is not thereby unselected -- an "
              "installation DERIVES these under its destination, and composing "
              "from the input alone would quietly unconfigure where "
              "integration works. Copy the current values out of "
            + places["configuration"] + " into your input document, or install "
              "a new destination if you mean a different deployment. Nothing "
              "was changed.")

    # W02W: NO CERTIFICATION COLLISION AND NO PINNED WORKER REMOVED.
    pool_change_preflight(document, uuid)

    # -- and only now -----------------------------------------------------
    owner_directory(places["state_root"])
    # THE IDENTITY IS PERSISTED BEFORE THE AUTHORITY IT NAMES IS CREATED, so a
    # store that exists is always one this root can still account for.
    uuid = persist_identity(places, uuid)
    owner_directory(places["deployment_state"])
    owner_directory(Path(places["authority_store"]).parent)
    authority = _authority(places, document["authority_uuid"], opener=opener)
    try:
        created = _compose(authority, document, stream=stream)
    finally:
        dispose = getattr(authority, "dispose", None)
        if dispose is not None:
            dispose()

    _publish(Path(places["record"]), record)
    _publish(Path(places["configuration"]), configured)

    print("configuration " + places["configuration"], file=stream)
    print("capacity      " + json.dumps(capacity(document), sort_keys=True),
          file=stream)
    print("no Job was submitted and nothing was executed", file=stream)
    if not installing:
        # THE OPERANDS ARE THE SOURCE-RUN FORM'S. An installed instance carries
        # all four in its own selector, so telling an operator who is
        # installing to export them and run `just start` from the checkout
        # would be advice for the deployment they did not ask for.
        # 061 (review r2, R3): the recipe by the checkout's absolute justfile, so the line runs from anywhere.
        # 07R: AN INSTALLED INSTANCE carries the four operands in its selector, so it is told its own start line
        # (`operating_instructions`, whose form the instance's channel decides); only a checkout deployment, which
        # has no selector, is told the exports.
        from tools import instance, instance_name
        selector = instance.installed(places["state_root"])
        if selector is not None:
            print("\nStart the instance:\n", file=stream)
            print(operating_instructions(instance.layout(places["state_root"]), instance.channel(selector),
                                         selector.get("identity"))[0], file=stream)
        else:
            print("\nNow export these and run `" + instance_name.command(["start"]) + "`:\n",
                  file=stream)
            print(commands(places, configured), file=stream)
    return {"places": places, "configuration": configured,
            "principals": principals, "created_works": created,
            "record": record, "capacity": capacity(document),
            "authority_uuid": uuid, "authority_generated": generated,
            "pool_generation": document["pool_generation"]}


# THE REPOSITORY git, named once. It is the host's -- this distribution
# bundles a Python runtime, not an operating system -- and every invocation
# below goes through `_ran` so a caller can watch, stub or refuse them.
REPOSITORY_COMMAND = "git"
# What the owner names to have repositories prepared at all. Absent, nothing is
# cloned and the deployment is installed without them: "missing choices do not
# prevent building and testing the generic owner-run command"
# (OWNER-STANDALONE-INTERFACE-20260916.md).
# The operand name an operator sees when a refusal has to name the way out.
SOURCE_OPERAND = "--repository-source / --no-repositories"


def _ran(runner, argv, what):
    """One repository-tool invocation, refused by name when it fails."""
    import subprocess

    runner = subprocess.run if runner is None else runner
    done = runner(list(argv), capture_output=True, text=True, timeout=1800)
    if done.returncode != 0:
        raise BootstrapRefusal(
            what + " failed (" + " ".join(argv) + "):\n"
            + (done.stderr or done.stdout or "").strip()[-600:])
    return (done.stdout or "").strip()


def _safe_name(worker_id):
    """One path component, and nothing that could leave the destination.

    [R2]: a `worker_id` of `x/../../../escape` planned a clone OUTSIDE the
    destination. A worker id is a name, not a path.
    """
    said = str(worker_id)
    if not said or said in (".", "..") or "/" in said or "\\" in said \
            or said.startswith("-") or "\0" in said:
        raise BootstrapRefusal(
            "worker_id " + repr(worker_id) + " is not a name this bootstrap "
            "can make a repository directory from; it must be one path "
            "component, and a repository is prepared under the destination or "
            "not at all")
    return said


def _clones_a_source(worker):
    """Does this worker's nominated source come from a repository clone?

    EVERY ROLE BUT THE PUBLICATION ONE. A publication worker reads no
    repository: its read-only input is the approved retained output, staged
    per recovery under `publication_staging`, so there is nothing to clone
    for it and a clone prepared under its name would be a repository nothing
    ever mounts.
    """
    return worker.get("role") != PUBLICATION_ROLE


def publication_staging(destination):
    """Where an instance's publication worker is delivered its staged input."""
    return os.path.join(str(destination), PUBLICATION_STAGING)


def repository_plan(document, places):
    """Which repositories this deployment needs, and where they go.

    THREE ROLES, THREE REPOSITORIES, all under the destination:
    `integration_target` is what a reconciled result is imported into, the
    workspace is integration's own preparation area, and each worker has its
    own nominated source. `reconciliation._prove_isolation` refuses if any two
    of them turn out to be ONE repository -- by resolved common directory and
    by resolved device and inode -- so each is a separate clone rather than a
    worktree or a hardlinked copy.
    """
    root = Path(places["repository"])
    planned = [("target", str(root / "target.git"), True),
               ("workspace", str(root / "workspace"), False)]
    for worker in document.get("workers") or []:
        if type(worker) is dict and worker.get("worker_id") \
                and _clones_a_source(worker):
            name = _safe_name(worker["worker_id"])
            planned.append(("source-" + name, str(root / ("source-" + name)),
                            False))
    inside = os.path.realpath(places["destination"])
    for name, place, _mirror in planned:
        held = os.path.realpath(place)
        if held != inside and not held.startswith(inside.rstrip("/") + "/"):
            raise BootstrapRefusal(
                "the " + name + " repository would be at " + place
                + ", which resolves to " + held + " -- outside the destination "
                "at " + inside + ". Everything this deployment owns lives under "
                "its own destination.")
    return planned


def repositories_agree(document, places):
    """What the configuration SELECTS must be what this prepares. [R4]

    The paths are fixed by the destination, and an input that names a
    different target, workspace or source is not quietly overridden and not
    quietly prepared elsewhere: it is REFUSED, before any effect, naming both
    sides. Owner isolation puts every one of them under the destination, so an
    external selection and `repository_source` cannot both be honoured.
    """
    planned = {name: place for name, place, _ in repository_plan(document, places)}
    disagreements = []
    named = document.get("integration_target")
    if isinstance(named, str) and named and named != planned["target"]:
        disagreements.append(("integration_target", named, planned["target"]))
    workspace = document.get("integration_workspace")
    if isinstance(workspace, str) and workspace not in (
            planned["workspace"], places["repository"]):
        disagreements.append(("integration_workspace", workspace,
                              planned["workspace"]))
    for worker in document.get("workers") or []:
        if type(worker) is not dict or type(worker.get("deployment")) is not dict:
            continue
        source = worker["deployment"].get("nominated_source")
        wanted = (planned["source-" + _safe_name(worker["worker_id"])]
                  if _clones_a_source(worker)
                  else publication_staging(places["destination"]))
        if isinstance(source, str) and source and source != wanted:
            disagreements.append(
                ("workers[" + str(worker["worker_id"]) + "].nominated_source",
                 source, wanted))
    for worker in document.get("workers") or []:
        if type(worker) is not dict or type(worker.get("deployment")) is not dict:
            continue
        named = worker["deployment"].get("workspace_storage")
        if not isinstance(named, str) or not named:
            continue
        held = os.path.realpath(named)
        inside = os.path.realpath(places["destination"])
        if held != inside and not held.startswith(inside.rstrip("/") + "/"):
            disagreements.append(
                ("workers[" + str(worker.get("worker_id"))
                 + "].workspace_storage", named,
                 os.path.join(places["destination"], "workers",
                              str(worker.get("worker_id")), "storage")))
    if disagreements:
        raise BootstrapRefusal(
            "this input asks for repositories to be prepared AND names "
            "different ones:\n"
            + "\n".join("  " + name + " is " + given + ", and this bootstrap "
                         "prepares " + wanted
                         for name, given, wanted in disagreements)
            + "\nNothing here silently overrides a selection or prepares a "
              "repository nobody will use. Install with --no-repositories to "
              "keep your own paths, or drop the paths to have them prepared.")
    return planned


def default_distro(named):
    """04S: the runtime an install copies. Named, that one; FROZEN, the running
    bundle itself (a release user holds no other); from source, none, so
    `admit` asks for `--distro` or a build."""
    from tools import stack_command

    if named:
        return str(named)
    return checkout() if stack_command.frozen() else None


def fixed_form():
    """(label, line): THIS COMMAND'S FIXED FORM, which a refusal prints with its words left to fill in.

    061 round 7 (owner 2026-12-17): a refusal says what is wrong and prints the form; no command is rebuilt from
    what was typed. Round 8: it is the installer's entry in THE ONE TABLE, `instance_name.FORMS`, which every
    refusal that names this command prints, and filled in it installs, from a bundle too."""
    from tools import instance_name

    return instance_name.form(instance_name.INSTALLER_COMMAND)


def first_inputs(existing=False):
    """06J: what a refusal about the inputs document prints instead of pointing at STACK.md, which a release does
    not ship: the command that writes a minimal document, then this command's fixed form. For a document that
    exists (round 2), the example goes to a separate file, so following the line never overwrites the operator's
    selections."""
    from tools import command_errors, instance_name

    label, line = fixed_form()
    example = command_errors.command_text(instance_name.INSTALLER_COMMAND.split() + ["--example-inputs"])
    if existing:
        return (" Write the example beside it: `" + example + " > <inputs.example.json>`, copy the missing selections "
                "from it into your document, then run " + label + ": `" + line + "`.")
    return (" Write a minimal one: `" + example + " > <inputs.json>`. Then run " + label + ": `" + line + "`.")


def shown(path, keep=200):
    """06J round 2: a path as a refusal shows it. A very long one is shortened in the middle, so the one-line
    diagnostic bound (`command_errors.MAX_DIAGNOSTIC`) never cuts off the commands that follow it."""
    return path if len(path) <= keep else path[:keep // 2] + "..." + path[-(keep // 2):]


def release_repository_source(named, no_repositories):
    """04S: where repositories are cloned from, or a refusal naming both fixes.

    Frozen, the default "checkout" is the bundle, which is no repository; a
    release user names the team's repository or installs without one."""
    from tools import stack_command

    if no_repositories:
        return None
    if not named and stack_command.frozen():
        raise BootstrapRefusal(
            "this is an installed bundle, not a repository checkout, so there is "
            "nothing to clone this instance's repositories from. Name the "
            "repository with `" + fixed_form()[1]
            + "`, or install without repositories with `--no-repositories`. "
            "Nothing was changed.")
    return repository_source(named)


def declared_base(document, source, *, runner=None, stream=sys.stdout):
    """OWNER 2026-12-15 (Job 04S): the instance's starting revision, derived.

    When the inputs omit `line_declared_base` or `canonical_target_id` and a
    repository source is named, each omitted member is the source's HEAD
    commit (or the other member, when only one is named), recorded in the
    kept install document and printed. An explicit value always wins."""
    members = ("line_declared_base", "canonical_target_id")
    named = {name: document.get(name) for name in members if document.get(name)}
    # A document whose Jobs name their own bases is not an instance-only install: nothing is derived for it.
    if source is None or len(named) == len(members) or jobs_of(document):
        return document
    if named:
        value, origin = next(iter(named.values())), "the named " + next(iter(named))
    else:
        value = _ran(runner, [REPOSITORY_COMMAND, "-C", str(source), "rev-parse", "--verify", "HEAD^{commit}"],
                     "reading the repository source's HEAD")
        if len(value) not in (40, 64) or any(one not in "0123456789abcdef" for one in value):
            # NOT A REFUSAL: an instance may be installed before its first commit. A Job's creation then
            # refuses, naming both members and the repeat that applies them.
            print("base          not derived: the repository source " + str(source) + " has no HEAD commit; "
                  "name \"line_declared_base\" and \"canonical_target_id\" in the inputs to choose one",
                  file=stream)
            return document
        origin = "HEAD of " + str(source)
    derived = {name: value for name in members if name not in named}
    print("base          " + value + " (" + ", ".join(sorted(derived)) + " from " + origin + ")", file=stream)
    return dict(document, **derived)


def repeat_source(named, no_repositories, places):
    """04S: what a one-operand repeat clones new worker sources FROM.

    A repeat clones them from the instance's own target, so a named source is
    only the instruction to do so. From an installed bundle, which is no
    checkout, the instance's existing target is that instruction; from source
    the rule is unchanged."""
    from tools import stack_command

    if no_repositories:
        return None
    if not named and stack_command.frozen():
        target = os.path.join(places["repository"], "target.git")
        return target if os.path.isdir(target) else None
    return repository_source(named)


def repository_source(named=None):
    """Where this bootstrap clones the deployment's repositories FROM.

    OWNER-VERSION-STAMP-20260916.md: the repository that contains this
    distribution's own `v12/justfile`, found from this file rather than from
    the caller's working directory, which is where somebody happened to be
    standing. An operand overrides it for a developer installing from another
    checkout.
    """
    from tools import build_stamp

    if named:
        return str(named)
    found = build_stamp.checkout()
    return str(found) if found else None


def prepare_repositories(document, places, *, runner=None, stream=sys.stdout,
                         wait=120.0, source=None):
    """Create this deployment's independent repositories, then PROVE them.

    OWNER-STANDALONE-INTERFACE-20260916.md: "Finish the agreed two-argument
    bootstrap: it creates the bundled distro, databases and independent
    repositories." The owner invokes this; nothing here runs on an implementer's
    behalf, and the checks afterwards are the ones
    OPERATOR-INDEPENDENT-REPOSITORY.md spells out, applied by the command that
    did the work rather than pasted by hand.

    PREPARED ONCE, like everything else under a destination. An existing path
    at any planned repository is refused and left exactly as it is.
    """
    if source not in (None, "", {}):
        # STRUCTURE BEFORE EFFECTS. [R2]: a source-only input made two clones
        # and only then hit "this input does not supply workers, jobs, ...".
        # The whole document is proved first -- by the same rules `prepare`
        # applies -- so a refusal here has changed nothing.
        held(without_installer_members(document))
        # AND THE DECLARED BASES, review212438 [R1]: when the distinct-base
        # count rule moved out of the pure `held` into `admissible_bases`,
        # THIS caller kept only `held` -- so on the install path, which runs
        # before `prepare`, a fresh multi-base input created the destination
        # and reached the clone runner before anything refused it. The same
        # store-aware rule runs here now, before the mkdir below: a fresh
        # destination has no persisted record, so this is the pure one-base
        # first-establishment refusal, with nothing changed.
        admissible_bases(places, document)
        repositories_agree(document, places)
        custody(places, places["destination"])
    if source in (None, "", {}):
        print("repositories  not prepared: no source checkout was found or "
              "named, so the deployment has no target, workspace or worker "
              "sources yet and will schedule without reconciling",
              file=stream)
        return None
    if type(source) is not str:
        raise BootstrapRefusal(
            "the repository source is " + repr(source) + "; it names the "
            "checkout every one of this deployment's own repositories is "
            "cloned from")

    planned = repository_plan(document, places)
    owner_directory(places["destination"])
    # SERIALIZED WITH EVERY OTHER PREPARATION OF THIS DESTINATION, and the
    # existence checks are inside that lock: two bootstraps preparing one
    # destination would otherwise each find the repositories absent.
    with serialized(places, wait):
        # AGAIN, HOLDING THE LOCK. [R2 remainder]: custody was asked before the
        # wait, so a foreign distro, selector or justfile that appeared while
        # this attempt queued for the lock was not seen -- and five clones went
        # ahead into a destination somebody else had taken. The answer that
        # matters is the one taken immediately before the effects.
        custody(places, places["destination"])
        repositories_agree(document, places)
        for name, place, _mirror in planned:
            if os.path.lexists(place):
                raise BootstrapRefusal(
                    "there is already something at " + place + ", which this "
                    "deployment's " + name + " repository would be. Nothing "
                    "here replaces one; prepare a new destination.")
        owner_directory(places["repository"])
        return _cloned(document, places, planned, source, runner, stream)


def _cloned(document, places, planned, source, runner, stream):
    """The clones themselves, with what was made reported when one fails.

    [R2]: a failure part-way through leaves what the earlier commands made.
    Removing it would be destroying repository data this command created but
    cannot re-derive; naming it is what lets an operator decide.
    """
    made = []
    target = planned[0][1]
    try:
        return _cloning(document, places, planned, source, runner, stream, made)
    except BootstrapRefusal as refusal:
        if made:
            raise BootstrapRefusal(
                str(refusal) + "\n\nWhat this attempt had already prepared is "
                "STILL THERE and was not removed: "
                + ", ".join(one["path"] for one in made)
                + ". Repository data this command cannot re-derive is not "
                "something it deletes on the way out; remove them yourself, or "
                "prepare a new destination, before retrying.")
        raise


def _cloning(document, places, planned, source, runner, stream, made):
    target = planned[0][1]
    for name, place, mirror in planned:
        # THE TARGET COMES FROM THE OWNER'S SOURCE; EVERY OTHER ROLE IS CLONED
        # FROM THE TARGET, so each has its own object store. `--no-local`
        # forces an object-by-object copy rather than hardlinks into another
        # repository, which is what keeps the identities distinct.
        argv = [REPOSITORY_COMMAND, "clone", "--no-local"]
        argv += ["--mirror", str(source)] if mirror else [target]
        argv += [place]
        _ran(runner, argv, "preparing this deployment's " + name + " repository")
        made.append({"role": name, "path": place})

    held = repositories_proved(document, places, planned, runner=runner)
    print("repositories  " + str(len(made)) + " prepared under "
          + places["repository"] + ": " + ", ".join(one["role"] for one in made),
          file=stream)
    return {"source": str(source), "prepared": made, "proved": held}


def prepare_worker_sources(document, places, *, runner=None,
                           stream=sys.stdout, wait=120.0, source=None):
    """Clone the nominated sources a REPEAT names and does not yet have, and
    PROVE every one it names -- present or just cloned -- before anything is
    published.

    W321608: the one-operand repeat is how an installed instance is
    reconfigured (STACK.md), and it is where a reusable instance's workers
    arrive -- composed by `pool compose-worker` after the identity exists. A
    repeat that only recomposed the configuration left each new worker's
    nominated source absent, so the next start refused it. Every missing
    worker source is cloned from the instance's OWN target, exactly as the
    install clones them (`_cloning`), under the same lock.

    EXISTING PATHS ARE NOT PROOF (review 2026-11-19T04-22-49Z). A clone that
    landed and a proof that then failed leaves a directory behind; a repeat
    that took the directory's existence for success would publish a
    deployment whose declared base nobody proved. So the agreement check and
    the read-only proofs -- each repository identifies itself, borrows no
    objects, is one repository, and the target holds the instance's declared
    base -- run on EVERY repeat over EVERY named source, whether or not this
    call cloned anything; a failed proof refuses the repeat again, and nothing
    that exists is deleted or replaced to make it pass. A repeat with every
    source present and proved clones nothing and is still a repeat that was
    verified. With `--no-repositories` nothing is cloned; what is absent is
    said out loud and the manager's own nomination check refuses the start.
    """
    planned = repository_plan(document, places)
    target = planned[0][1]
    sources = planned[2:]
    if not sources:
        return None
    missing = [one for one in sources if not os.path.lexists(one[1])]
    if source in (None, "", {}):
        if missing:
            print("repositories  not prepared: no source checkout was named, "
                  "and these worker sources are absent: "
                  + ", ".join(one[1] for one in missing), file=stream)
    elif type(source) is not str:
        raise BootstrapRefusal(
            "the repository source is " + repr(source) + "; it names the "
            "checkout every one of this deployment's own repositories is "
            "cloned from")
    if missing and source not in (None, "", {}) and not os.path.isdir(target):
        raise BootstrapRefusal(
            "this instance has no target repository at " + target + ", so a "
            "worker source cannot be cloned from it; the first installation "
            "prepares the target (install without --no-repositories).")
    present = [one for one in sources if one not in missing]
    if not present and (not missing or source in (None, "", {})):
        return None
    # NOT `custody`: that is the destination-install guard ("already a
    # runtime here"), and a repeat is by definition into an instance that
    # holds one. The repeat's own guard is the lock, the agreement check and
    # the proofs below.
    with serialized(places, wait):
        repositories_agree(document, places)
        made = []
        if source not in (None, "", {}):
            for name, place, _mirror in missing:
                if os.path.lexists(place):
                    raise BootstrapRefusal(
                        "there is already something at " + place + ", which "
                        "this deployment's " + name + " repository would be. "
                        "Nothing here replaces one.")
                _ran(runner, [REPOSITORY_COMMAND, "clone", "--no-local",
                              target, place],
                     "preparing this deployment's " + name + " repository")
                made.append({"role": name, "path": place})
        proved = [planned[0]] + present + ([one for one in missing]
                                          if made else [])
        held = repositories_proved(document, places, proved, runner=runner)
    print("repositories  " + str(len(made)) + " worker source(s) prepared "
          "from the instance's own target, " + str(len(proved) - 1)
          + " proved: " + ", ".join(one[0] for one in proved[1:]),
          file=stream)
    return {"source": None if source in (None, "", {}) else str(source),
            "prepared": made, "proved": held}


def repositories_proved(document, places, planned, *, runner=None):
    """Every read-only check the operator packet spells out, applied here.

    NOTHING IS WRITTEN BY ANY OF THIS. Each repository must identify itself,
    no two may be one repository or one directory, none may borrow objects, and
    the target must already hold every declared base and the configured import
    reference.
    """
    identities, places_seen = {}, {}
    for name, place, _mirror in planned:
        answered = _ran(runner,
                        [REPOSITORY_COMMAND, "-C", place, "rev-parse",
                         "--path-format=absolute", "--git-common-dir"],
                        "asking what " + name + " is")
        if not answered:
            raise BootstrapRefusal(
                "the " + name + " repository at " + place + " answered no "
                "common directory, so isolation cannot be proved and nothing "
                "will be run against it")
        common = os.path.realpath(answered)
        if not os.path.isdir(common):
            raise BootstrapRefusal(
                "the " + name + " repository's common directory " + answered
                + " is not a directory here")
        borrowed = os.path.join(common, "objects", "info", "alternates")
        if os.path.exists(borrowed) and os.path.getsize(borrowed):
            raise BootstrapRefusal(
                "the " + name + " repository borrows objects from elsewhere ("
                + borrowed + "); an independent repository is the whole point "
                "of preparing one here")
        held = os.stat(os.path.realpath(place))
        for other, seen in identities.items():
            if seen == common:
                raise BootstrapRefusal(
                    "the " + name + " and " + other + " repositories are ONE "
                    "repository (" + common + "); integration refuses a "
                    "workspace that is the target or a producer's own line")
        for other, seen in places_seen.items():
            if seen == (held.st_dev, held.st_ino):
                raise BootstrapRefusal(
                    "the " + name + " and " + other + " repositories are one "
                    "directory (" + place + ")")
        identities[name] = common
        places_seen[name] = (held.st_dev, held.st_ino)

    target = planned[0][1]
    bases = {job.get("line_declared_base") for job in document.get("jobs") or []
             if type(job) is dict}
    # W321608: AND THE INSTANCE'S OWN DECLARED BASE, named once for a reusable
    # instance that binds no Job yet; the target must hold it too.
    bases.add(document.get("line_declared_base"))
    for base in sorted(one for one in bases if isinstance(one, str) and one):
        _ran(runner, [REPOSITORY_COMMAND, "-C", target, "cat-file", "-e",
                      base + "^{commit}"],
             "proving the declared base " + base + " is a commit in the target")
    reference = document.get("integration_target_reference")
    if isinstance(reference, str) and reference:
        _ran(runner, [REPOSITORY_COMMAND, "-C", target, "rev-parse", "--verify",
                      "--quiet", reference],
             "proving the import reference " + reference + " exists in the target")
    return {"identities": identities,
            "declared_bases": sorted(one for one in bases if isinstance(one, str)),
            "reference": reference}


def storage_bound(document, places, preparing=True):
    """Each worker's mutable storage, under the destination it belongs to.

    [R4 remainder]: `workspace_storage` was neither derived nor checked, so a
    deployment whose repositories were prepared under its own destination
    still wrote its workers' storage somewhere else entirely -- and that
    somewhere could be shared with another deployment.

    DERIVED WHEN ABSENT, REFUSED WHEN IT LEAVES. Two workers of the SAME
    instance sharing a path inside it is the operator's business and is left
    alone; a path outside the destination is not. Nothing here touches
    `credential_sources`: the registry is the owner's and does not move.
    """
    if not preparing:
        return document
    inside = os.path.realpath(places["destination"])
    workers, outside = [], []
    for worker in document.get("workers") or []:
        if type(worker) is not dict or type(worker.get("deployment")) is not dict:
            workers.append(worker)
            continue
        deployment = dict(worker["deployment"])
        named = deployment.get("workspace_storage")
        if named in (None, ""):
            deployment["workspace_storage"] = os.path.join(
                places["destination"], "workers",
                _safe_name(worker["worker_id"]), "storage")
        elif isinstance(named, str):
            held = os.path.realpath(named)
            if held != inside and not held.startswith(inside.rstrip("/") + "/"):
                outside.append((str(worker.get("worker_id")), named, held))
        workers.append(dict(worker, deployment=deployment))
    if outside:
        raise BootstrapRefusal(
            "this input asks for repositories to be prepared under "
            + places["destination"] + " AND puts worker storage outside it:\n"
            + "\n".join("  " + who + " stores at " + named + " (" + held + ")"
                         for who, named, held in outside)
            + "\nA self-contained deployment keeps its mutable state under its "
              "own destination. Drop the member to have it derived, name one "
              "inside the destination, or install with --no-repositories.")
    return dict(document, workers=workers)


def repositories_bound(document, places, preparing=True):
    """Name the repositories this bootstrap is about to prepare.

    DERIVED ONLY WHEN IT IS PREPARING THEM, and only where the input has not
    already chosen. A deployment whose owner named an `integration_target`
    elsewhere keeps it: what is derived here is where THIS bootstrap puts the
    repositories it creates.
    """
    if not preparing:
        return document
    planned = {name: place for name, place, _ in repository_plan(document, places)}
    document = dict(document)
    document.setdefault("integration_target", planned["target"])
    if document.get("integration_workspace") == places["repository"]:
        # `workspace_bound` derives the repository ROOT when nothing is named;
        # with repositories under it, the workspace is one of them.
        document["integration_workspace"] = planned["workspace"]
    workers = []
    for worker in document.get("workers") or []:
        if type(worker) is dict and worker.get("worker_id") and type(
                worker.get("deployment")) is dict:
            deployment = dict(worker["deployment"])
            deployment.setdefault(
                "nominated_source",
                planned["source-" + str(worker["worker_id"])]
                if _clones_a_source(worker)
                else publication_staging(places["destination"]))
            worker = dict(worker, deployment=deployment)
        workers.append(worker)
    document["workers"] = workers
    return document


def workspace_bound(document, places):
    """The destination owns its integration workspace. W183883.

    Review 2026-09-16T14-06-35Z: `repo/` was created and then bound to nothing,
    so an installed deployment had a directory for a working area and a
    configuration that never mentioned it.

    DERIVED, NOT SELECTED, and only when ABSENT. A workspace is mutable
    deployment state, which is exactly what a destination is for. An explicit
    null still travels verbatim and is refused in the consumer's own words
    [G2], and `integration_target` -- the repository this deployment integrates
    INTO -- stays the owner's selection, because that one is not this
    deployment's state and outlives any instance.
    """
    if "integration_workspace" not in document:
        return dict(document, integration_workspace=places["repository"])
    named = document["integration_workspace"]
    if type(named) is str and named:
        held = os.path.realpath(named)
        inside = os.path.realpath(places["destination"])
        if held != inside and not held.startswith(inside.rstrip("/") + "/"):
            raise BootstrapRefusal(
                "the integration workspace at " + named + " resolves to "
                + held + ", outside the destination at " + inside + ". An "
                "installed instance keeps its own mutable state under its own "
                "destination; a workspace somewhere else is another "
                "deployment's.")
    return document


def checkout():
    """The tree this code lives in -- and FROZEN, the bundle itself.

    ONE RULE, ASKED OF ITS OWNER. `stage_execution._checkout` is the accepted
    owner of "mutable deployment state must never be written into the code's
    own tree", and it already answers the BUNDLE when frozen [K4]. This module
    had two inline copies of the unfrozen half, and the first real installed
    run found what that costs: frozen, walking three parents up from `__file__`
    answered the INSTANCE DESTINATION, so a repeated bootstrap into a prepared
    destination was refused for being "inside the checkout at <that same
    destination>" -- a true-sounding refusal naming the wrong thing, in place
    of the honest "there is already a runtime here".
    """
    from tools import stage_execution

    return stage_execution._checkout()


def admit(destination, distro):
    """Everything about a destination and a runtime that can be known first.

    [K3]. Called BEFORE `prepare` composes anything, and again from `install`
    so a direct caller cannot skip it. A refusal that has already created an
    Authority, written a configuration or replaced a selector is not a refusal,
    which is the rule this module already keeps for its own inputs.
    """
    from tools import instance

    if not os.path.isabs(destination):
        raise BootstrapRefusal(
            "the destination at " + destination + " must be absolute; an "
            "instance is addressed absolutely or it is addressed differently "
            "from wherever a command happened to run")
    places = instance.layout(destination)
    tree = checkout()
    resolved = os.path.realpath(destination)
    if resolved == tree or resolved.startswith(tree.rstrip("/") + "/"):
        raise BootstrapRefusal(
            "the destination at " + destination + " is inside the checkout at "
            + tree + ", and the whole point of an installed instance is "
            "that development in that checkout cannot change a running Job.")
    custody(places, destination)
    # 07Z (07R review r5): every missing runtime is refused by `_unusable_runtime`, whose fix knows a release.
    if not distro:
        raise _unusable_runtime("installing into " + destination + " needs a built runtime, named with --distro")
    if not Path(distro).is_dir():
        raise _unusable_runtime("there is no built runtime at " + str(distro))
    # AND THE RUNTIME IS DIGESTIBLE AND SUITABLE BEFORE ANYTHING IS COPIED.
    # [K3]: the identity was asked of the INSTALLED command, so a digestible
    # but unsuitable runtime got as far as a composed Authority, a created
    # destination and a copied distro before being refused -- leaving all of it
    # behind. It is asked of the SOURCE command instead, before any effect.
    try:
        runtime = instance.manifest(distro)
    except instance.InstanceRefusal as refusal:
        # 061 round 6b: SAID IN THIS COMMAND'S OWN VOICE. A runtime directory that is empty, or holds what cannot be
        # digested, raised through `main` as a traceback; it is a refusal, in one line, with the way on.
        raise _unusable_runtime(refusal) from None
    identity = _identity_of(Path(distro) / "baton-v12-stack", runtime, distro)
    return places, runtime, identity


def _unusable_runtime(refusal):
    """The refusal for a `--distro` directory that is no runtime, with the command that supplies one: from a
    checkout the build, and where it writes; from an installed bundle, which builds nothing, the bundle itself."""
    from tools import instance_name, stack_command

    if stack_command.frozen():
        fix = ("Leave --distro out to install the bundle this command runs from, or name the `distro` directory of "
               "another unpacked release.")
    else:
        justfile = instance_name.source_justfile()
        built = ", which writes " + os.path.join(os.path.dirname(justfile), "python", "build", "out", "distro") if justfile else ""
        fix = "Build one with `" + instance_name.command(["build"]) + "`" + built + ", and name that directory as the DISTRO."
    return BootstrapRefusal(str(refusal) + ". Nothing was installed or changed. " + fix)


def custody(places, destination):
    """Is this destination still one this attempt may install into?

    ASKED TWICE, AND THAT IS THE POINT. [K1/K3]: installing into a destination
    whose `state` was a link out of it SUCCEEDED and published a selector the
    very next read rejected. Admission then moved the check before any effect
    -- and review 2026-09-16T13-09-22Z showed the other half: an admission is a
    decision about a RUNTIME, and it cannot promise that the destination will
    still look the same when the copy finally happens. `install` asks again,
    holding the destination's lock, and only then has effects.

    What may legitimately be here is what this attempt's own `prepare` made:
    the stores, the logs, the state root, the configuration and the record. The
    runtime and the selector may not, which is what "prepared once" means.
    """
    # Job 04F: A DESTINATION SOMEBODY ELSE CAN WRITE IS NOT ONE THIS INSTALLS
    # INTO. Every owner command refuses such a root later; refusing it here,
    # before any effect, names the same fix.
    if os.path.isdir(destination):
        unsafe = owner_writable(destination)
        if unsafe:
            raise BootstrapRefusal("the destination " + unsafe)
    resolved_destination = os.path.realpath(destination)
    for name in ("distro", "instance", "lock", "stores", "repository", "logs",
                 "state", "deployment_state", "deployment", "record",
                 "identity", "justfile", "install_inputs",
                 "install_inputs_temporary"):
        owned = places[name]
        if not os.path.lexists(owned):
            continue
        # LEXISTS, NOT EXISTS. [K3]: `exists` follows the final link, so a
        # DANGLING `instance.json` link read as absent and was then overwritten
        # -- through the link, into wherever it pointed.
        if os.path.islink(owned):
            raise BootstrapRefusal(
                "the destination already carries a link at " + owned + " (to "
                + os.path.realpath(owned) + "); an instance owns what is under "
                "its own destination, and nothing here writes through a name "
                "somebody else controls.")
        inside = os.path.realpath(owned)
        if inside != resolved_destination and not inside.startswith(
                resolved_destination.rstrip("/") + "/"):
            raise BootstrapRefusal(
                "the destination derives " + name + " " + owned
                + ", which resolves to " + inside + " -- outside "
                + resolved_destination + ". An instance owns what is under its "
                "own destination.")
    if os.path.lexists(places["distro"]):
        # A DESTINATION IS PREPARED ONCE. Replacing a runtime under a stack
        # that may be serving is not something a setup command may do.
        raise BootstrapRefusal(
            "there is already a runtime at " + places["distro"] + "; nothing "
            "here upgrades a deployment in place. Stop that instance and "
            "prepare a new destination if you mean a different runtime.")
    if os.path.lexists(places["justfile"]):
        # [R3]: an existing deployed interface is state this command did not
        # create. Refusing it here means the refusal comes before any effect;
        # the exclusive create in `install` is what closes the interval after.
        raise BootstrapRefusal(
            "there is already a justfile at " + places["justfile"]
            + ". Nothing here replaces one; prepare a new destination.")
    if os.path.lexists(places["instance"]):
        # [K3]: an existing selector -- valid, partial or corrupt -- is state
        # this command did not create and may not overwrite while deciding
        # whether it can even install.
        raise BootstrapRefusal(
            "there is already an instance selector at " + places["instance"]
            + ". Nothing here replaces one; prepare a new destination.")
    # W361912 review 2026-10-26T23-51-22Z: AND THE INSTALLER INPUT DOCUMENT,
    # which the first version of that write did not ask about at all.
    #
    # The reviewer's probe proved all three consequences: a regular
    # `install-inputs.json` carrying foreign bytes was overwritten and the
    # install still published a selector; a LINK at the temporary name was
    # followed by the write and then promoted onto the real name by the
    # rename; and a failure after the write left the document behind. The
    # first two are refused here, before anything is created, for the same
    # reason the justfile and the selector are -- and the third is the unwind
    # in `install`.
    for name, what in (("install_inputs", "installer input document"),
                       ("install_inputs_temporary",
                        "partially written installer input document")):
        if os.path.lexists(places[name]):
            raise BootstrapRefusal(
                "there is already " + ("an " if what[0] in "aeiou" else "a ")
                + what + " at " + places[name]
                + ". Nothing here replaces one; prepare a new destination.")


@contextlib.contextmanager
def serialized(places, wait):
    """Hold this destination against another COOPERATING bootstrap.

    WHAT THIS IS AND IS NOT. Two bootstraps preparing the same destination
    would interleave a copy and a publication; holding one lock across both
    makes the second wait and then be refused by `custody` for what the first
    one left. It coordinates attempts that both take this lock. It is NOT a
    defence against arbitrary hostile mutation of the destination, and nothing
    here claims to be -- the exclusive publication is what makes the last step
    safe regardless.
    """
    import errno
    import fcntl

    deadline = time.monotonic() + wait
    # O_NOFOLLOW: `custody` refuses a link at this name, but the lock is OPENED
    # -- and opening through a link somebody else controls would write into
    # whatever it names.
    held = os.open(places["lock"],
                   os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        while True:
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as failure:
                if failure.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if time.monotonic() >= deadline:
                    raise BootstrapRefusal(
                        "another bootstrap is holding " + places["lock"]
                        + " and did not finish within " + str(wait)
                        + "s; a destination is prepared once, so nothing here "
                        "installed alongside it.")
                time.sleep(0.02)
        yield held
    finally:
        os.close(held)


def _resources_of(identity, runtime, distro):
    """Is the native validator the identity reports one of the files WE admitted?

    [K3]: `native_rpds` was accepted as any non-empty string, so a build that
    had imported the HOST's rpds answered perfectly well. The first correction
    then anchored it to the identity's OWN `resources`, which the identity also
    reports -- so `resources: "/"` made every path on the host qualify, and a
    prefix fallback admitted a file that was not in the manifest at all, or did
    not exist.

    It is anchored HERE to the distro this admission digested, and to the
    entries that manifest actually binds. Nothing the identity says about
    itself is allowed to widen what counts.
    """
    named = identity.get("native_rpds")
    if type(named) is not str or not named:
        return "did not say where its native validator came from"
    held = os.path.realpath(named)
    root = os.path.realpath(distro)
    for relative in runtime["entries"]:
        if os.path.realpath(os.path.join(root, relative)) == held:
            return None
    return ("reports its native validator at " + named + ", which is not one "
            "of the " + str(runtime["files"]) + " files this bundle binds -- "
            "it imported one from somewhere else")


DEPLOYED_JUSTFILE = """\
# The deployed v12 stack. Written by `just bootstrap`, and rewritten for the
# runtime being installed by every runtime upgrade and deploy; do not edit by
# hand.
#
# OWNER-STANDALONE-INTERFACE-20260916.md selects this interface: once a
# deployment is installed, its lifecycle needs NOTHING but the destination.
#
#     cd {destination} && just status
#     just --justfile {justfile} status      # from anywhere at all
#
# EVERY PATH IS RESOLVED FROM THIS FILE'S OWN DIRECTORY, never from the
# caller's working directory, which is what makes the second form mean the same
# deployment as the first. The instance selector beneath is unchanged: the
# command still verifies the runtime it is about to run and still refuses to
# drive an instance that is not its own.
# NOT A LOGIN SHELL. A deployed command must not depend on whoever's
# profile happens to be readable where it runs; the first live run of
# this interface printed a profile permission error before every recipe.
#
# EVERY OPERAND IS ONE QUOTED WORD (Job 061, review r3 N2): `quote()` hands
# bash the path of this directory and a recipe's argument as data, so nothing
# in a directory name or an argument is ever read as shell.
set shell := ["bash", "-euo", "pipefail", "-c"]
set quiet

HERE := justfile_directory()
COMMAND := HERE / "distro" / "baton-v12-stack"
INSTANCE := HERE / "instance.json"

default: status

# The scheduler and its snapshot publisher. Repeatable.
start:
	{{{{quote(COMMAND)}}}} {start} --instance {{{{quote(INSTANCE)}}}}

# Only the processes this deployment owns. Stores and evidence are retained.
stop:
	{{{{quote(COMMAND)}}}} {stop} --instance {{{{quote(INSTANCE)}}}}

# Process health, snapshot freshness, observed Jobs, the runtime boundary.
status:
	{{{{quote(COMMAND)}}}} status --instance {{{{quote(INSTANCE)}}}}

# The read-only monitor. INTERVAL is seconds between refreshes; Ctrl-C leaves
# it, and leaving it does not stop scheduling -- that is `just stop`.
monitor INTERVAL="5":
	{{{{quote(COMMAND)}}}} monitor --instance {{{{quote(INSTANCE)}}}} --interval {{{{quote(INTERVAL)}}}}

# What this deployment's repositories actually are. Read-only.
repository:
	{{{{quote(COMMAND)}}}} {repository} --instance {{{{quote(INSTANCE)}}}}

# What this build IS: frozen, platform, packaged assets, digests.
identity:
	{{{{quote(COMMAND)}}}} identity
"""


def _identity_of_handle(handle):
    """What this attempt created, by (device, inode) rather than by path.

    [R3 remainder]: ownership was a flag set AFTER the write finished, so a
    partial write left bytes nobody would remove and blocked the retry; and a
    file REPLACED between the create and the publication was deleted by the
    unwind, which then said nothing else had been touched. A path is not an
    identity; the file this attempt opened is.
    """
    held = os.fstat(handle)
    return (held.st_dev, held.st_ino)


class _Unwind:
    """One cleanup for a whole attempt: one stop, and complete accounting.

    W376956 reviews 2026-10-29T00-07-31Z and 00-12-48Z. Two faults, both in
    how the caller drove this rather than in what it decided:

      * a per-group `break` stopped the group it was in and the LATER groups
        still ran, so the stop halted nothing in particular; and
      * the remaining entries of the stopped group were never recorded, and
        the report counted retained objects without NAMING them -- so the
        residue an operator has to act on was not in the evidence.

    So the caller no longer iterates. It hands over the WHOLE plan, this object
    walks it, and everything it does not remove is named. There is no break for
    a caller to get wrong.
    """

    #: What is known about a retained path. A report that cannot tell these
    #: apart is a report that asserts provenance it does not have.
    OWN = "this attempt's own"
    FOREIGN = "not this attempt's"
    UNPROVEN = "unproven"
    ACCOUNTED = {
        OWN: "this attempt made and did not delete",
        FOREIGN: "left to whoever replaced it",
        UNPROVEN: "this attempt can neither claim nor disclaim",
    }

    def __init__(self):
        self.said = []
        # W376956 review 2026-10-29T00-25-45Z: `stopped` IS GONE WITH THE
        # REMOVALS. It was the flag for "a removal this attempt could not
        # prove was its own, so nothing further was deleted", and the report
        # printed that sentence -- which nothing can set any more, because
        # `run` attempts no removal at all. An unreachable line describing a
        # cleanup this code does not perform is the same stale claim this
        # review sent back, so it is deleted rather than left to read.
        #: `(path, kind)`, one per retained entry -- never a bare path, so no
        #: reader can summarize the list without saying which is which.
        self.retained = []

    def run(self, planned):
        """Walk the whole plan: remove, retain, or record as residue."""
        # EVERY EFFECT IS RETAINED. There is no removing branch here at all:
        # once the custody rule is universal a `retain=False` path would be an
        # escape with no caller, which is exactly what this Work removed
        # `whole=` for.
        for place, identity, what in planned:
            self._retain(place, identity, what)
        return self

    def _retain(self, place, identity, what):
        """PRE-DELETION FAIL-CLOSED RETENTION, which is what the owner
        selected. `unlinkat` and `rmdir` name an entry and never an inode, so
        the window between the last check and the destructive call cannot be
        closed -- and mode 0700 does not exclude a same-UID replacement, so a
        private directory is not a proof either. Preserving somebody else's
        bytes is the selected priority over a clean destination, so nothing is
        removed here and the residue is stated exactly."""
        if identity is None:
            return
        if isinstance(identity, _UncertainPrerequisite):
            self._residue(place, self.UNPROVEN,
                          "uncertain effect (" + identity.reason
                          + "); no deletion authority, and this attempt "
                          "cannot say whether anything is there")
            return
        try:
            held = os.lstat(place)
        except FileNotFoundError:
            return
        except OSError as failure:
            self._residue(place, self.UNPROVEN,
                          "this attempt could not tell whether it is still "
                          "the " + what + " it made ("
                          + type(failure).__name__ + ")")
            return
        if (held.st_dev, held.st_ino) != tuple(identity):
            self._residue(place, self.FOREIGN,
                          "it is no longer the " + what + " this attempt "
                          "made, so it belongs to whoever replaced it")
            return
        self._residue(place, self.OWN,
                      "this attempt made the " + what + " and is NOT "
                      "deleting it: a name-based removal cannot be bound to "
                      "this object, so the bytes stay")

    def _residue(self, place, kind, why):
        # W376956 review 2026-10-29T00-25-45Z: THE CLASSIFICATION TRAVELS WITH
        # THE PATH. The per-entry sentence was already differentiated, but the
        # aggregate heading read "n object(s) this attempt made" over a list
        # that could hold a foreign replacement and a creation whose effect is
        # not even known to exist. A report may not assert provenance or
        # existence it did not establish, so each entry carries which of the
        # three it is and the heading is composed from them.
        self.retained.append((place, kind))
        self.said.append("retained " + place + ": " + why)

    def report(self, stream):
        for line in [one for one in self.said if one]:
            print("cleanup       " + line, file=stream)
        if self.retained:
            # NAMED, not counted. The review: "report never lists retained
            # names" -- a count is not something an operator can act on.
            #
            # AND THE AGGREGATE CLAIMS ONLY WHAT WAS ESTABLISHED. It used to
            # say "object(s) this attempt made" over every entry, so a foreign
            # replacement and an unproven creation were both reported as this
            # attempt's own work -- a false statement in the one place an
            # operator reads to decide what to do with the residue. The
            # heading now counts the paths and breaks them down by what is
            # actually known about each, and each line carries its own kind.
            print("cleanup       RETAINED " + str(len(self.retained))
                  + " path(s), none of them deleted: "
                  + self._accounted() + ":", file=stream)
            for place, kind in self.retained:
                print("cleanup         " + place + "  [" + kind + "]",
                      file=stream)

    def _accounted(self):
        """The retained paths counted BY WHAT IS KNOWN ABOUT THEM, in a fixed
        order, with the kinds that did not occur left out rather than said as
        zero."""
        counted = {}
        for _place, kind in self.retained:
            counted[kind] = counted.get(kind, 0) + 1
        return ", ".join(str(counted[kind]) + " " + self.ACCOUNTED[kind]
                         for kind in (self.OWN, self.FOREIGN, self.UNPROVEN)
                         if kind in counted)


class _UnprovenRemoval(Exception):
    """A removal that cannot be attributed to this attempt's own object.

    W376956 review 2026-10-29T00-00-39Z. `_removed` used to RETURN a line
    saying "nothing further is deleted" while the install's unwind carried on
    through the rest of the ledger -- the sentence was not a guarantee and the
    review reproduced a second owned file being removed immediately after it.

    It is an exception so the stop is the caller's to handle rather than a
    string nobody reads: the unwind records what happened, stops removing, and
    reports the residue it is leaving behind.
    """


def _digest_of_file(place):
    """The content digest of one ordinary file, read no-follow and bounded by
    nothing but the file: it is a file this attempt wrote."""
    import hashlib

    held = hashlib.sha256()
    handle = os.open(place, os.O_RDONLY | os.O_CLOEXEC)
    try:
        while True:
            block = os.read(handle, 1 << 20)
            if not block:
                break
            held.update(block)
    finally:
        os.close(handle)
    return held.hexdigest()


def _remove_if_still_ours(place, identity, what):
    """Remove `place` only while it IS the thing this attempt made.

    Answers what happened, in one line, for the record: removed, already gone,
    left because it is no longer ours, or left because we could not tell.
    Nothing here raises: cleanup that fails is reported, not re-thrown over the
    refusal that caused it.
    """
    if identity is None:
        return None
    if isinstance(identity, _UncertainPrerequisite):
        return "left " + place + " alone: uncertain prerequisite effect (" + identity.reason + "); no deletion authority"
    try:
        held = os.lstat(place)
    except FileNotFoundError:
        return None
    except OSError as failure:
        return ("left " + place + " alone: this attempt could not tell whether "
                "it is still the " + what + " it made (" +
                type(failure).__name__ + ")")
    if (held.st_dev, held.st_ino) != identity:
        return ("left " + place + " alone: it is no longer the " + what
                + " this attempt made, so it belongs to whoever replaced it")
    # W376956: AND A MUTATION IS NOT AN ADDITION OR A REPLACEMENT, so identity
    # cannot see it. A copied file somebody has since edited is the same inode
    # this attempt created; removing it would delete their edit and report an
    # ordinary unwind. The digest is asked where one travels.
    carried = getattr(identity, "digest", None)
    if carried is not None:
        try:
            now = _digest_of_file('/proc/self/fd/'
                                  + str(identity.handle))
        except OSError as failure:
            return ("left " + place + " alone: this attempt made the " + what
                    + " and could not read it back to tell whether it still "
                    "holds what was written (" + type(failure).__name__ + ")")
        if now != carried:
            return ("left " + place + " alone: this attempt made the " + what
                    + " and its content has changed since, so what is there "
                    "now is somebody else's work")
    # W376956 review 2026-10-28T23-50-44Z, blocker 2: THE DESTRUCTIVE CALL IS
    # PARENT-RELATIVE AND IS PROVED AFTERWARDS.
    #
    # This checked `lstat` identity and then resolved the PATHNAME again for
    # `unlink`/`rmdir`. A seam that renamed the original aside and installed a
    # foreign object at the name between those two steps made the unwind
    # delete the replacement and report success while the original survived.
    # `unlinkat` cannot name an inode, so the window cannot be closed by
    # ordering alone -- what can be done is to narrow it to one parent-relative
    # operation and then ASK THE RETAINED HANDLE whether the object that went
    # was ours. A removed object's link count reaches zero; an `O_PATH` handle
    # still answers after the name is gone. If it did not go, this says so
    # instead of reporting an unwind.
    handle = getattr(identity, "handle", None)
    if handle is None:
        return ("left " + place + " alone: this attempt has no retained handle "
                "for the " + what + " it made, so it cannot prove at the "
                "removal that the object it would delete is still its own")
    at, leaf = os.path.split(place)
    try:
        parent = os.open(at, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                         | os.O_CLOEXEC)
    except OSError as failure:
        return ("left " + place + " alone: this attempt could not hold the "
                "directory containing the " + what + " it made ("
                + type(failure).__name__ + ")")
    try:
        # RE-ASKED RELATIVE TO THE HELD PARENT, so no absolute prefix is
        # resolved a second time between the check and the call.
        try:
            now = os.lstat(leaf, dir_fd=parent)
        except FileNotFoundError:
            return None
        if (now.st_dev, now.st_ino) != tuple(identity):
            return ("left " + place + " alone: it is no longer the " + what
                    + " this attempt made, so it belongs to whoever replaced "
                    "it")
        return _removed(place, leaf, parent, handle, identity, what)
    finally:
        os.close(parent)


def _removed(place, leaf, parent, handle, identity, what):
    """Remove one owned object parent-relative, then prove it was ours.

    Answers the same one-line record every other cleanup answer uses. Nothing
    here raises: a cleanup that fails is reported, not re-thrown over the
    refusal that caused it.
    """
    import stat as kinds

    try:
        if kinds.S_ISDIR(os.fstat(handle).st_mode):
            # W376246: `rmtree` TOOK FOREIGN CHILDREN WITH IT. A directory
            # this attempt created that somebody else has since written into
            # is still ours by identity, and removing it wholesale would
            # delete THEIR content -- the one thing an exact-owned unwind must
            # never do. So an EMPTY one is removed and a populated one is left
            # with the uncertainty reported, which is the honest answer: this
            # attempt made the directory and no longer knows whether it may
            # take what is inside.
            # W376956: AND THERE IS NO LONGER A `whole=` ESCAPE.
            #
            # It existed because the copied runtime was owned as ONE root
            # identity, so removing it wholesale was the only way to remove it
            # at all -- and wholesale meant `rmtree`, which took foreign
            # descendants with it. `copy_runtime` records every object it
            # creates, so the runtime is now unwound through this same guard
            # one object at a time and the escape has no caller. A subtree
            # nobody enumerated is not a subtree anybody may delete.
            # LISTED THROUGH THE PINNED OBJECT, not through the name: the
            # name could be something else by now, and the question is about
            # the directory this attempt made.
            held_names = os.listdir('/proc/self/fd/' + str(handle))
            if held_names:
                return ("left " + place + " alone: this attempt made the "
                        + what + " but it now holds " + str(len(held_names))
                        + " entr" + ("y" if len(held_names) == 1 else "ies")
                        + " this attempt did not create, and removing it "
                        "would take somebody else's content with it")
            os.rmdir(leaf, dir_fd=parent)
        else:
            os.unlink(leaf, dir_fd=parent)
    except OSError as failure:
        return ("could not remove " + place + ", which this attempt made ("
                + type(failure).__name__ + "): it is still there")
    # THE PROOF THE REVIEW ASKED FOR, at the destructive operation. The handle
    # outlives the name; a link count of zero says the object this attempt
    # created is the one that went.
    try:
        remaining = os.fstat(handle).st_nlink
    except OSError as failure:
        return ("removed " + place + " and cannot confirm it was the " + what
                + " this attempt made (" + type(failure).__name__
                + "): treat this as uncertain")
    if remaining:
        # W376956 review 2026-10-29T00-00-39Z: THE OLD TEXT SAID "nothing
        # further is deleted" AND NOTHING ENFORCED IT. The install's unwind
        # iterated the rest of the ledger and kept removing; a sentence is not
        # control flow. So the claim is gone and the answer is raised as a
        # STOP the caller must handle -- see `_UnprovenRemoval`.
        raise _UnprovenRemoval(
            "removed a name at " + place + " that was NOT the " + what
            + " this attempt made: it was replaced between the last check and "
            "the removal. This attempt's own object is still there, and no "
            "further removal is attempted.")
    return "unwound " + place


def operating_instructions(places, channel="dev", identity=None):
    """The commands a finished bootstrap prints. 061 N2: each operand is one quoted shell word, so a line pasted
    into a shell runs what it shows whatever the destination is called.

    07R (review r1): each line is `instance.lifecycle`'s, which alone decides its form by channel: a release
    instance's installed command, a dev instance's own justfile recipe."""
    from tools import instance
    return ["    " + instance.lifecycle(places, verb, channel, identity) for verb in ("start", "status")]


def deployed_justfile(places, identity=None):
    """The text of the destination's own justfile.

    01L S6e: IN THE SPELLING OF THE RUNTIME IT DRIVES. `identity` is that
    runtime's own `identity` document; None is this build. A rollback to a
    runtime older than the rename gets recipes that runtime still serves."""
    from tools import cli_renames

    if identity is None:
        identity = {"cli_spelling": cli_renames.SPELLING}
    verbs = {verb: " ".join(cli_renames.spoken_by(identity, [verb]))
             for verb in ("start", "stop", "repository")}
    def word(path):
        # 061 N2: one quoted shell word, so the comment's command can be pasted. A path a comment line cannot
        # hold (a line break or another control character) is not written into it at all.
        import shlex
        return shlex.quote(path) if path.isprintable() else "<its path>"
    return DEPLOYED_JUSTFILE.format(destination=word(places["destination"]), justfile=word(places["justfile"]), **verbs)


def rewrite_justfile(places, identity, stream=None):
    """Replace the destination's justfile with one for the runtime `identity`.

    Written beside it and renamed over it, so a reader sees the old recipes or
    the new ones, never a torn file. Mode 0644 like the bootstrap's. A text
    neither spelling generates is first copied to `justfile.replaced-<UTC>`.
    Returns True when the text changed."""
    from tools import cli_renames

    text = deployed_justfile(places, identity)
    place = places["justfile"]
    held = None
    try:
        with open(place, "rb") as reading:
            held = reading.read()
    except (FileNotFoundError, IsADirectoryError):
        pass
    if held == text.encode("utf-8") and not os.path.islink(place):
        return False
    from tools import instance
    selector = instance.installed(places["destination"])
    if held is None and not os.path.lexists(place) and selector is not None and not instance.has_justfile(instance.channel(selector)):
        # 07R: a release instance was installed without a justfile and an upgrade does not add one.
        return False
    # 01L S6d: A JUSTFILE THAT IS NEITHER GENERATED SPELLING IS KEPT. Its
    # bytes are copied beside it before the rewrite, so an owner's edit (or a
    # template older than this build knows) is never lost to the upgrade.
    generated = {deployed_justfile(places, {}).encode("utf-8"),
                 deployed_justfile(places, {"cli_spelling": cli_renames.SPELLING}).encode("utf-8")}
    if held is not None and held not in generated:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        kept, n = place + ".replaced-" + stamp, 1
        while os.path.lexists(kept):
            n += 1
            kept = place + ".replaced-" + stamp + "-" + str(n)
        with os.fdopen(os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644), "wb") as copying:
            copying.write(held)
            copying.flush()
            os.fsync(copying.fileno())
        if stream is not None:
            print("justfile   kept the replaced text, which neither spelling generates, at " + kept, file=stream)
    handle, draft = tempfile.mkstemp(prefix=".justfile-", dir=places["destination"])
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as writing:
            writing.write(text)
            writing.flush()
            os.fchmod(writing.fileno(), 0o644)
            os.fsync(writing.fileno())
        os.replace(draft, place)
    except BaseException:
        if os.path.lexists(draft):
            os.unlink(draft)
        raise
    if stream is not None:
        print("justfile   " + place + " rewritten for the installed runtime", file=stream)
    return True


PREREQUISITE_ROOTS = ("workspace_storage", "launch_home", "credential_home")
# W376246: THE MODE A PREPARED ROOT GETS, named rather than inherited from the
# umask. These hold a deployment's mutable worker state, and 0700 is the
# private arrangement every other owned name of an instance is under. A
# creation mode is umask-filtered. Only a proven creation handle may receive
# the final mode; no existing or uncertain object is repaired.
PREREQUISITE_MODE = 0o700


def prerequisite_places(document):
    """Every configured root an installed worker needs BEFORE it first runs.

    W375516. THE TRIPLE IS `stage_execution`'s, not a second spelling of it:
    that module already names `workspace_storage`, `launch_home` and
    `credential_home` together as the roots it holds inside the checkout, and
    a deployment is unusable without all three. `storage_bound` derives only
    the first and checks only the first, which is exactly the asymmetry a
    first start used to discover.

    ANSWERED AS AN ORDERED, DEDUPLICATED LIST so two workers legitimately
    sharing a root are prepared once and reported once. Nothing here reads the
    filesystem: this is what the input SAYS it needs.
    """
    held, seen = [], set()
    for worker in document.get("workers") or []:
        if type(worker) is not dict:
            continue
        deployment = worker.get("deployment")
        if type(deployment) is not dict:
            continue
        # W385695: AND A PUBLICATION WORKER'S STAGING ROOT. Every other
        # role's nominated source is a repository `prepare_worker_sources`
        # clones; this one's is a private, initially empty directory the
        # manager stages each approved original into, so it is prepared here
        # with the other roots a worker needs before it first runs -- through
        # the same pinned ancestry and at the same private mode -- rather
        # than left for the first recovery to find missing.
        names = PREREQUISITE_ROOTS + (
            ("nominated_source",)
            if worker.get("role") == PUBLICATION_ROLE else ())
        for name in names:
            named = deployment.get(name)
            if type(named) is not str or not named or named in seen:
                continue
            seen.add(named)
            held.append((str(worker.get("worker_id")), name, named))
    return held


def prerequisite_report(document):
    """Which configured prerequisites are missing or unusable, READ ONLY.

    APPLICATION-READ-ONLY, which is the whole contract: this creates nothing,
    initializes nothing, repairs nothing, chmods nothing and opens no store for
    writing. It answers the exact path that is wrong and why, so an operator
    reads one line instead of a first-start traceback.

    A LINK IS UNUSABLE RATHER THAN FOLLOWED. `lstat` is deliberate: a root
    reached through a link is a root whose real location this deployment did
    not choose, which is the same rule `custody` applies to every owned name.
    """
    import stat

    said = []
    for who, name, place in prerequisite_places(document):
        # W376246: THE SAME ANCESTOR RULE THE PREPARATION APPLIES. The
        # observation and the preparation disagreed -- a root under a linked
        # parent refused at prepare and was reported as fine here, so an
        # operator could be told a deployment was ready that an install would
        # refuse to make.
        parent = os.path.dirname(place.rstrip("/")) or "/"
        if os.path.realpath(parent) != parent:
            said.append((who, name, place,
                         "lies under " + parent + ", which resolves to "
                         + os.path.realpath(parent)))
            continue
        try:
            held = os.lstat(place)
        except FileNotFoundError:
            said.append((who, name, place, "does not exist"))
            continue
        except OSError as failure:
            said.append((who, name, place,
                         "cannot be read (" + type(failure).__name__ + ")"))
            continue
        if stat.S_ISLNK(held.st_mode):
            said.append((who, name, place, "is a symbolic link"))
        elif not stat.S_ISDIR(held.st_mode):
            said.append((who, name, place,
                         "is a " + _node_kind(held.st_mode)
                         + " and not a directory"))
        else:
            try:
                usable = _prerequisite_access(place)
            except (OSError, BootstrapRefusal, AttributeError) as failure:
                said.append((who, name, place, "cannot be bound without following a changed ancestor (" + type(failure).__name__ + ")"))
                continue
            if not usable:
                said.append((who, name, place, "is not readable, writable and traversable by this account"))
    return said


def _usable_root(who, name, place):
    """What is at an owed name, or a refusal. Answers True when it must be made.

    W375516 review 2026-10-28T18-34-43Z. Three corrections, all found by that
    review and all real:

      * AN INACCESSIBLE EXISTING ROOT IS REFUSED rather than accepted. A
        directory this account cannot read, write and traverse is one the
        worker cannot use, and reporting success over it moves the failure to
        the first start -- the whole defect this Work exists to close.
      * NO ANCESTOR MAY BE A LINK. `os.makedirs` creates missing parents and
        traverses existing ones, so a link anywhere above an owed name puts
        this deployment's mutable state somewhere it did not choose. The
        canonical form of the parent must BE the parent.
      * AND THE NAME ITSELF is still refused as a link or a non-directory.
    """
    import stat

    parent = os.path.dirname(place.rstrip("/")) or "/"
    if os.path.realpath(parent) != parent:
        raise BootstrapRefusal(
            "this deployment's " + name + " for worker " + who + " at "
            + place + " lies under " + parent + ", which resolves to "
            + os.path.realpath(parent) + ". Nothing here creates a "
            "prerequisite through a link: a root reached that way is one this "
            "deployment did not choose.")
    # EVERY EXISTING ANCESTOR IS A DIRECTORY, OR THIS REFUSES. W376246 review
    # 2026-10-28T18-59-24Z: the realpath comparison above catches a LINK
    # anywhere in the ancestry, but a plain FILE at an intermediate resolves
    # to itself -- so a file at `<home>/w-1` escaped the check a file at the
    # leaf gets, and the `mkdir` beneath it failed with a bare OS error
    # instead of this module's own refusal.
    at = parent
    while at and at != os.path.dirname(at):
        try:
            above = os.lstat(at)
        except FileNotFoundError:
            at = os.path.dirname(at)
            continue
        except OSError as failure:
            raise BootstrapRefusal(
                "this deployment's " + name + " for worker " + who
                + " lies under " + at + ", which cannot be read ("
                + type(failure).__name__ + "); an ancestor this install "
                "cannot inspect is not one it creates beneath.")
        if not stat.S_ISDIR(above.st_mode):
            raise BootstrapRefusal(
                "this deployment's " + name + " for worker " + who
                + " at " + place + " lies under " + at + ", which is "
                + "a " + _node_kind(above.st_mode) + " and not a directory. "
                "It was left exactly as it is; nothing here creates a "
                "prerequisite beneath another object's name.")
        break
    try:
        held = os.lstat(place)
    except FileNotFoundError:
        return True
    except OSError as failure:
        raise BootstrapRefusal(
            "this deployment's " + name + " for worker " + who + " at "
            + place + " cannot be read (" + type(failure).__name__
            + "); a prerequisite this install cannot inspect is not one it "
            "prepares.")
    if stat.S_ISLNK(held.st_mode) or not stat.S_ISDIR(held.st_mode):
        raise BootstrapRefusal(
            "this deployment's " + name + " for worker " + who
            + " is already a " + _node_kind(held.st_mode) + " at " + place
            + ". It was left exactly as it is; a prerequisite root is a "
            "directory this deployment owns, and nothing here follows a link "
            "or reuses another object's name.")
    if not os.access(place, os.R_OK | os.W_OK | os.X_OK):
        raise BootstrapRefusal(
            "this deployment's " + name + " for worker " + who + " at "
            + place + " is not readable, writable and traversable by this "
            "account. It was left exactly as it is -- nothing here chmods a "
            "root -- and a worker cannot use one it cannot enter.")
    return False


class _OwnedPrerequisite(tuple):
    """Tuple-compatible identity retaining the inode until its ledger dies.

    Closing the last handle immediately would allow unlink/recreate inode
    reuse to make a different object compare equal during later unwind.
    """
    def __new__(cls, identity, handle):
        result = super().__new__(cls, identity)
        result.handle = os.dup(handle)
        return result

    def __del__(self):
        handle = getattr(self, 'handle', None)
        if handle is not None:
            try:
                os.close(handle)
            except OSError:
                pass


class _OwnedCopy(tuple):
    """A copied FILE's identity, plus the content this attempt wrote.

    W376956. The parent FINDING requires an unwind to preserve foreign
    "additions, same-name replacements and mutations", and identity answers
    only the first two: a file somebody else EDITED is still the same inode
    this attempt created, so identity alone would delete their edit and report
    it as an ordinary unwind.

    So the digest of the bytes this attempt wrote travels with the identity --
    it is computed from the same buffers the copy streamed, not from a second
    read -- and removal asks for both. Different content is an object this
    attempt made and no longer recognises, which is honest uncertainty rather
    than a deletion.
    """
    def __new__(cls, identity, digest, handle):
        result = super().__new__(cls, identity)
        result.digest = digest
        # W376956 review 2026-10-28T23-50-44Z, blocker 2: THE HANDLE IS KEPT
        # FOR THE REMOVAL, not only for the identity. `unlinkat` cannot name an
        # inode, so the destructive call is parent-relative and the retained
        # handle is what proves afterwards that the object that went was this
        # one -- a removed object's link count reaches zero, and the handle can
        # still be asked.
        result.handle = os.dup(handle)
        return result

    def __del__(self):
        handle = getattr(self, 'handle', None)
        if handle is not None:
            try:
                os.close(handle)
            except OSError:
                pass


class _UncertainPrerequisite:
    """An attempted effect, explicitly NOT an identity or deletion capability."""
    def __init__(self, reason):
        self.reason = reason


class _CreationWatch:
    """Prove mkdir-to-open continuity, not just equality after a replacement.

    Linux emits ordered directory-entry events before the mutating syscall
    returns. Watch the held parent BEFORE mkdir; only one matching CREATE may
    precede the opened handle. Rename, unlink, metadata changes, watch loss or
    queue overflow refuse. A filesystem that supplies no event also refuses.
    The opened handle then pins the proved object through permission changes.
    """
    def __init__(self, parent):
        import ctypes
        self.fd = -1
        libc = ctypes.CDLL(None, use_errno=True)
        initialize = libc.inotify_init1
        initialize.argtypes, initialize.restype = [ctypes.c_int], ctypes.c_int
        watch = libc.inotify_add_watch
        watch.argtypes, watch.restype = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32], ctypes.c_int
        self.fd = initialize(os.O_CLOEXEC | os.O_NONBLOCK)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), 'cannot establish creation observation')
        # IN_ATTRIB, MOVED_FROM/TO, CREATE, DELETE, DELETE_SELF, MOVE_SELF,
        # ONLYDIR. UNMOUNT/OVERFLOW/IGNORED are always delivered.
        self.wd = watch(self.fd, os.fsencode('/proc/self/fd/' + str(parent)), 0x01000fc4)
        if self.wd < 0:
            failure = OSError(ctypes.get_errno(), 'cannot watch prerequisite parent')
            self.close()
            raise failure

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def prove(self, leaf, mask=0x40000100):
        """Exactly one matching CREATE for `leaf`, and nothing else.

        W376956: `mask` is an operand because a symlink's creation is
        `IN_CREATE` alone while a directory's is `IN_CREATE|IN_ISDIR`. The
        default is the directory mask the prerequisite roots established, so
        that caller is unchanged.
        """
        import struct
        try:
            raw = os.read(self.fd, 65536)
        except BlockingIOError:
            raw = b''
        events = []
        at = 0
        while at < len(raw):
            if len(raw) - at < 16:
                raise BootstrapRefusal('incomplete prerequisite creation observation')
            wd, mask, cookie, length = struct.unpack_from('iIII', raw, at)
            at += 16
            if at + length > len(raw):
                raise BootstrapRefusal('incomplete prerequisite creation observation')
            name = raw[at:at + length].split(b'\0', 1)[0]
            events.append((wd, mask, cookie, name))
            at += length
        if events != [(self.wd, mask, 0, os.fsencode(leaf))]:
            raise BootstrapRefusal('prerequisite creation identity is uncertain: missing or changed directory-entry history; no replacement is adopted')


def _prerequisite_handle(parent, leaf):
    # O_PATH can pin mode000 directories without changing the process umask.
    return os.open(leaf, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)


def _check_prerequisite_chain(handles):
    for place, handle in handles.items():
        if place == '/':
            continue
        parent, leaf = os.path.split(place)
        held = os.stat(leaf, dir_fd=handles[parent], follow_symlinks=False)
        if (held.st_dev, held.st_ino) != _identity_of_handle(handle):
            raise BootstrapRefusal('prerequisite ancestor or root changed at ' + place + '; nothing here follows what took its place')


def _prerequisite_access(place):
    """Read-only no-follow path binding, shared access rule for reporting."""
    handles = {}
    with contextlib.ExitStack() as opened:
        handle = _prerequisite_handle(None, '/')
        handles['/'] = handle
        opened.callback(os.close, handle)
        at = ''
        for leaf in place.split('/')[1:]:
            parent = at or '/'
            at += '/' + leaf
            before = os.stat(leaf, dir_fd=handles[parent], follow_symlinks=False)
            handle = _prerequisite_handle(handles[parent], leaf)
            opened.callback(os.close, handle)
            handles[at] = handle
            if _identity_of_handle(handle) != (before.st_dev, before.st_ino):
                raise BootstrapRefusal('prerequisite changed while reading: ' + at)
        _check_prerequisite_chain(handles)
        return os.access('/proc/self/fd/' + str(handles[place]), os.R_OK | os.W_OK | os.X_OK)


def prepare_prerequisites(document, places, *, made, stream=sys.stdout):
    """Prepare missing roots through pinned ancestry and observed creation.

    Proven effects retain (device, inode); uncertain attempted effects carry
    _UncertainPrerequisite, never deletion permission. Existing roots are only
    read. Missing entries that appear after planning refuse, even if usable.
    """
    import stat
    owed = []
    missing = set()
    for who, name, place in prerequisite_places(document):
        if not os.path.isabs(place) or os.path.normpath(place) != place:
            raise BootstrapRefusal('prerequisite root must be an absolute canonical path: ' + place)
        if _usable_root(who, name, place):
            owed.append((who, name, place))
            missing.update(_components(place))
            # Even if discovery raced, the root was absent when selected.
            missing.add(place)
    handles = {}
    with contextlib.ExitStack() as opened:
        def keep(place, handle):
            opened.callback(os.close, handle)
            handles[place] = handle
            return handle
        try:
            keep('/', _prerequisite_handle(None, '/'))
            # Bind all existing ancestors before any mutation. Never resolve a
            # later operation through a potentially replaced absolute prefix.
            planned = []
            for _who, _name, place in prerequisite_places(document):
                at = ''
                for leaf in place.split('/')[1:]:
                    at += '/' + leaf
                    if at not in planned:
                        planned.append(at)
                    if at in handles or at in missing:
                        continue
                    parent = os.path.dirname(at)
                    if parent not in handles:
                        missing.add(at)
                        continue
                    before = os.stat(leaf, dir_fd=handles[parent], follow_symlinks=False)
                    if not stat.S_ISDIR(before.st_mode):
                        raise BootstrapRefusal('prerequisite ancestor is not a directory: ' + at)
                    handle = keep(at, _prerequisite_handle(handles[parent], leaf))
                    if _identity_of_handle(handle) != (before.st_dev, before.st_ino):
                        raise BootstrapRefusal('prerequisite ancestor changed while opening: ' + at)
            for part in planned:
                if part in handles:
                    continue
                parent, leaf = os.path.split(part)
                _check_prerequisite_chain(handles)
                with contextlib.closing(_CreationWatch(handles[parent])) as watch:
                    # Record intent before the call: even an interrupted mkdir
                    # may have an effect, but an uncertain effect is not owned.
                    made[part] = _UncertainPrerequisite('creation attempted; identity not established')
                    try:
                        os.mkdir(leaf, PREREQUISITE_MODE, dir_fd=handles[parent])
                    except FileExistsError:
                        del made[part]
                        raise BootstrapRefusal('prerequisite component appeared at ' + part + '; nothing here follows a link or adopts an appearing object') from None
                    handle = keep(part, _prerequisite_handle(handles[parent], leaf))
                    identity = _identity_of_handle(handle)
                    watch.prove(leaf)
                    made[part] = _OwnedPrerequisite(identity, handle)
                    # /proc/self/fd identifies THIS pinned O_PATH object. It
                    # cannot redirect chmod to a later occupant of the name.
                    os.chmod('/proc/self/fd/' + str(handle), PREREQUISITE_MODE)
                    if stat.S_IMODE(os.fstat(handle).st_mode) != PREREQUISITE_MODE or not os.access('/proc/self/fd/' + str(handle), os.R_OK | os.W_OK | os.X_OK):
                        raise BootstrapRefusal('prepared prerequisite is not private and accessible: ' + part)
                _check_prerequisite_chain(handles)
            _check_prerequisite_chain(handles)
            for _who, _name, place in prerequisite_places(document):
                if not os.access('/proc/self/fd/' + str(handles[place]), os.R_OK | os.W_OK | os.X_OK):
                    raise BootstrapRefusal('prerequisite is not readable, writable and traversable: ' + place)
            for _who, name, place in owed:
                print('prerequisite  ' + name + ' ' + place, file=stream)
        except (OSError, AttributeError) as failure:
            raise BootstrapRefusal('prerequisite preparation failed (' + type(failure).__name__ + '); created or uncertain effects are recorded; access or identity failure is not evidence of replacement, and is not one it reports as ready') from failure
    return made


def _components(place):
    """Every ancestor of `place` that does not exist yet, outermost first.

    Answered from the path alone and in order, so the caller creates them one
    at a time and owns each one it actually made. A component that already
    exists is not in the answer: this attempt did not create it.
    """
    held, at = [], place.rstrip("/")
    while at and at != os.path.dirname(at) and not os.path.lexists(at):
        held.append(at)
        at = os.path.dirname(at)
    return list(reversed(held))


# The runtime copy's own ceiling on how deep a source tree it will walk. A
# bound is here because the source is an input: a pathological tree is refused
# rather than recursed into until the interpreter says so.
MAX_RUNTIME_DEPTH = 64


def _runtime_source(parent, leaf):
    """A READABLE no-follow directory handle on the source side.

    `_prerequisite_handle` is `O_PATH`, which pins an identity and can be a
    `dir_fd` -- and CANNOT be listed or read: `getdents` on an `O_PATH`
    descriptor answers `EBADF`, which is how this was found. The destination
    side keeps the `O_PATH` handles, because what it needs is exactly the
    identity pin; the source side is only walked and read, so it takes an
    ordinary read handle and no identity is retained for it -- nothing here
    ever removes a source object.
    """
    return os.open(leaf, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                   | os.O_CLOEXEC,
                   **({} if parent is None else {'dir_fd': parent}))


def _runtime_entry(parent, leaf, where, made, source, handles, keep, root):
    """Create ONE copied object under a held parent, recording it as it exists.

    W376956. `shutil.copytree` created every entry and this attempt learned
    about none of them: ONE identity was taken, of the ROOT, AFTER the copy
    finished. So a mid-copy failure owned nothing and removed nothing, and the
    unwind then had to be told `whole=True` -- which deleted foreign
    descendants with the subtree. The FINDING is exact: "whole=True/root
    identity or scanning an inventory after copy cannot alone establish
    ownership."

    THE LEDGER IS THE ACCEPTED ONE, in its own vocabulary and for its own
    reasons: intent recorded BEFORE the call because an interrupted syscall
    may still have had an effect; `_UncertainPrerequisite` for an effect whose
    identity was never established, which carries no deletion authority; and
    `_OwnedPrerequisite` only after the object is proved, retaining its handle
    so unlink/recreate inode reuse cannot make a later object compare equal.

    A DIRECTORY IS PROVED THE WAY W376955 PROVES ONE -- a watch on the held
    parent before `mkdir`, then exactly one CREATE|ISDIR before the handle is
    accepted. A FILE needs no watch: `O_CREAT|O_EXCL|O_NOFOLLOW` fails if the
    name exists at all, so the object the handle names is the one this call
    created, and the handle is taken from the creating call rather than from a
    second lookup.
    """
    import stat

    # THE ROOT'S SOURCE IS THE SOURCE TREE ITSELF, not an entry named after
    # the destination. `source` is the held source directory in both cases;
    # for the root there is no entry to look up inside it.
    held = (os.fstat(handles[source]) if root
            else os.lstat(leaf, dir_fd=handles[source]))
    # NO SEPARATE "IS THE ROOT A DIRECTORY" CHECK: `_runtime_source` opens the
    # source with `O_DIRECTORY`, so a source that is not one has already
    # refused before anything is created. A second check here would be an
    # unreachable branch claiming to be a guard.
    if stat.S_ISDIR(held.st_mode):
        # NO ANCESTOR-CHAIN RE-CHECK HERE, and the reason is that there is no
        # absolute prefix being re-resolved for one to protect: every create,
        # open, read and chmod in this copy is relative to a parent HANDLE
        # this attempt already holds, which is the stronger form of what the
        # chain check approximates for pathname-resolved operations. The
        # prerequisite roots need it because their ancestors are pre-existing
        # directories somebody else owns.
        with contextlib.closing(_CreationWatch(handles[parent])) as watch:
            made[where] = _UncertainPrerequisite(
                'runtime directory creation attempted; identity not '
                'established')
            try:
                os.mkdir(leaf, 0o700, dir_fd=handles[parent])
            except FileExistsError:
                del made[where]
                raise BootstrapRefusal(
                    'a runtime entry appeared at ' + where + '; nothing here '
                    'follows a link or adopts an appearing object') from None
            handle = keep(where, _prerequisite_handle(handles[parent], leaf))
            identity = _identity_of_handle(handle)
            watch.prove(leaf)
            made[where] = _OwnedPrerequisite(identity, handle)
            # THE PINNED OBJECT, not the name: a later occupant of the name
            # cannot receive this mode change. The source's own permission
            # bits are applied, which is what `copytree` preserved -- without
            # group/other write (Job 04F): a runtime unpacked under umask 0002
            # does not make the installed one writable by anyone but its owner.
            os.chmod('/proc/self/fd/' + str(handle), stat.S_IMODE(held.st_mode) & ~0o022)
        return 'directory'
    if stat.S_ISLNK(held.st_mode):
        # A SYMLINK IS COPIED AS A SYMLINK and is never followed.
        #
        # W376956 review 2026-10-28T23-50-44Z, blocker 1: this did `symlink`
        # then `lstat` and recorded whatever the name held by then. A seam that
        # replaced the new link with a FOREIGN one in between made the ledger
        # record the foreign object -- and the unwind then deleted it and
        # reported `unwound`. That is exactly the provenance error W376955
        # corrected for directories: post-create observation is not ownership.
        #
        # So the link is proved the way a directory is: a watch on the held
        # parent BEFORE the call, one `IN_CREATE` for this leaf and nothing
        # else, and the identity taken from an `O_PATH|O_NOFOLLOW` HANDLE on
        # the link itself rather than from a second lookup of the name.
        target = os.readlink(leaf, dir_fd=handles[source])
        with contextlib.closing(_CreationWatch(handles[parent])) as watch:
            made[where] = _UncertainPrerequisite(
                'runtime symlink creation attempted; identity not established')
            try:
                os.symlink(target, leaf, dir_fd=handles[parent])
            except FileExistsError:
                del made[where]
                raise BootstrapRefusal(
                    'a runtime entry appeared at ' + where + '; nothing here '
                    'follows a link or adopts an appearing object') from None
            handle = keep(where, os.open(
                leaf, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=handles[parent]))
            identity = _identity_of_handle(handle)
            watch.prove(leaf, mask=0x100)
            made[where] = _OwnedPrerequisite(identity, handle)
        return 'symlink'
    if not stat.S_ISREG(held.st_mode):
        raise BootstrapRefusal(
            'the runtime at ' + where + ' is neither a directory, a symlink '
            'nor an ordinary file; this install copies no device, socket or '
            'pipe into a destination')
    made[where] = _UncertainPrerequisite(
        'runtime file creation attempted; identity not established')
    try:
        opened = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | os.O_NOFOLLOW | os.O_CLOEXEC,
                         stat.S_IMODE(held.st_mode) & ~0o022, dir_fd=handles[parent])
    except FileExistsError:
        del made[where]
        raise BootstrapRefusal(
            'a runtime entry appeared at ' + where + '; nothing here follows '
            'a link or adopts an appearing object') from None
    try:
        import hashlib

        # OWNED FROM THE MOMENT IT EXISTS, which is the rule the justfile is
        # already under: a write that fails part-way still leaves a file this
        # attempt created, and leaving it would block this attempt's retry.
        # Until the copy finishes it is an IDENTITY ONLY -- there is no
        # complete content to recognise yet, so a partial file is removable by
        # identity and a finished one is held to its bytes as well.
        identity = _identity_of_handle(opened)
        made[where] = identity
        written = hashlib.sha256()
        reading = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                          dir_fd=handles[source])
        try:
            while True:
                block = os.read(reading, 1 << 20)
                if not block:
                    break
                written.update(block)
                at = 0
                while at < len(block):
                    at += os.write(opened, block[at:])
        finally:
            os.close(reading)
        os.fchmod(opened, stat.S_IMODE(held.st_mode) & ~0o022)
        # THE DIGEST IS THE BYTES THIS COPY STREAMED, not a second read of the
        # file -- a second read is a second document, and the point is to
        # recognise what was written.
        made[where] = _OwnedCopy(identity, written.hexdigest(), opened)
    finally:
        os.close(opened)
    return 'file'


def copy_runtime(distro, destination, *, made):
    """Copy one runtime, recording every object this attempt creates.

    ANSWERS THE COUNT. The ledger `made` is the caller's and is filled as the
    copy proceeds, so a failure part-way leaves exactly what happened in it --
    which is the whole correction: the previous bulk copy left a partial tree
    nothing owned.

    THE SOURCE IS WALKED THROUGH HELD HANDLES, parent-relative, no-follow, so
    a source entry replaced mid-walk cannot redirect a read through a prefix
    this attempt resolved earlier.
    """
    import stat

    counted = {'directory': 0, 'file': 0, 'symlink': 0}
    with contextlib.ExitStack() as opened:
        handles = {}

        def keep(place, handle):
            opened.callback(os.close, handle)
            handles[place] = handle
            return handle

        try:
            parent, leaf = os.path.split(destination)
            keep(parent, _prerequisite_handle(None, parent))
            keep('@' + str(distro), _runtime_source(None, str(distro)))
            pending = [(parent, leaf, destination, '@' + str(distro), 0, True)]
            while pending:
                at, name, where, source, depth, root = pending.pop()
                if depth > MAX_RUNTIME_DEPTH:
                    raise BootstrapRefusal(
                        'the runtime source is deeper than '
                        + str(MAX_RUNTIME_DEPTH) + ' levels at ' + where)
                kind = _runtime_entry(at, name, where, made, source,
                                      handles, keep, root)
                counted[kind] += 1
                # THE KIND DECIDES THE DESCENT, not whether a handle was kept:
                # a symlink keeps one too now, so the old `where not in
                # handles` guard tried to open a link as a directory.
                if kind != 'directory':
                    continue
                # THE SOURCE SIDE IS HELD TOO, parent-relative and no-follow,
                # so a source entry replaced mid-walk cannot redirect a later
                # read through a prefix this attempt already resolved.
                # `keep` ANSWERS THE HANDLE, so the KEY is what the walk
                # carries -- my first version passed the descriptor back as a
                # key and the next iteration looked it up as one.
                inside = source
                if not root:
                    inside = '@' + where
                    keep(inside, _runtime_source(handles[source], name))
                for entry in sorted(os.listdir(handles[inside]), reverse=True):
                    pending.append((where, entry, os.path.join(where, entry),
                                    inside, depth + 1, False))
        except (OSError, AttributeError) as failure:
            raise BootstrapRefusal(
                'the runtime copy failed (' + type(failure).__name__
                + '); created or uncertain effects are recorded') from failure
    return counted


def unwound_order(made):
    """The prepared places, INNERMOST FIRST, for removal.

    A parent cannot be removed before its child, and `_remove_if_still_ours`
    deliberately refuses to remove a POPULATED directory -- so unwinding the
    shallowest first would report every one of them as still holding entries
    this attempt did not create, which would be false and would leave the
    whole tree behind.
    """
    return sorted(made, key=lambda one: one.count(os.sep), reverse=True)


def _initialized_at(now=None):
    """This install's own instant, in the one spelling the stores use.

    W376956: `now` IS ACCEPTED AND CONVERTED. `install` took a `now` operand
    for `instance.emit`, which wants a POSIX number, and handed the same value
    to the control store's clock, which wants durable TEXT -- so every
    connected install case that pins time refused "the configured clock's
    answer is durable text; this is 1.0" and the whole connected install path
    was unreachable. Measured at the accepted base in an isolated snapshot:
    14 `test_instance` cases, identical before this claim.

    One operand, two spellings, converted where the difference is known rather
    than at either caller.
    """
    from datetime import datetime, timezone

    held = (datetime.now(timezone.utc) if now is None
            else datetime.fromtimestamp(now, timezone.utc))
    return held.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def initialize_control_store(places, *, incarnation, clock):
    """Open this instance's control store once, then CLOSE it.

    W375516. `worker_manager.store.ControlStore.open` already owns empty-store
    initialization and supported-store adoption, so this calls that public
    opener and adds no schema behaviour of its own -- W375444 owns the
    settlement store changes and nothing here touches them.

    THE INCARNATION AND THE CLOCK ARE EXPLICIT OPERANDS. An opener that
    defaulted them would be inventing the two facts every journalled row is
    attributed to, at the one moment nobody is watching.

    IT IS CLOSED, and that is not tidiness: an install that left a connection
    open would leave this process holding a store the first start has to open,
    and a prepared instance is one nothing is attached to.
    """
    from baton_v12.worker_manager.store import ControlStore

    created = not os.path.lexists(places["control_store"])
    try:
        store = ControlStore.open(places["control_store"],
                                  incarnation=incarnation, clock=clock)
    except Exception as failure:
        raise BootstrapRefusal(
            "this instance's control store at " + places["control_store"]
            + " could not be initialized (" + type(failure).__name__ + ": "
            + str(failure) + "); an installation that cannot initialize its "
            "own store is not a prepared one.")
    try:
        version = store.schema_version() if hasattr(store, "schema_version") \
            else None
    finally:
        store.close()
    # Job 04F: an explicit OWNER_FILE_MODE, as for the Job store -- only for a
    # file this call created and that is there, and never while an exception
    # is in flight (it is outside the `finally`, so it cannot replace one).
    if created and os.path.lexists(places["control_store"]):
        owner_file(places["control_store"])
    return version


def initialize_job_store(places, *, authority_uuid, incarnation, clock):
    """Create this instance's Job store through its owning opener, then CLOSE it.

    Job 003. Owner authentication (`tools.manual_job._owner_actor`) proves the
    custody of the Job store like every other owned name, and DESIGN OBS-0a
    (2026-10-28) has fresh installation initialize required stores through
    their owning APIs before reporting success. An install that left it to the
    first manager start refused `catalog register-team` -- the setup that has
    to happen BEFORE that start. `JobStore.open` owns empty-store
    initialization; nothing here adds schema of its own. A store that already
    exists is opened (adopted or refused by its owner) and left as it is.
    """
    from baton_v12.job_manager import JobStore

    created = not os.path.lexists(places["job_store"])
    try:
        store = JobStore.open(places["job_store"], authority_uuid=authority_uuid,
                              incarnation=incarnation, clock=clock)
    except Exception as failure:
        raise BootstrapRefusal(
            "this instance's Job store at " + places["job_store"]
            + " could not be initialized (" + type(failure).__name__ + ": "
            + str(failure) + "); an installation that cannot initialize its "
            "own store is not a prepared one.")
    store.close()
    if created:
        owner_file(places["job_store"])


def install(destination, distro, document, *, stream=sys.stdout, now=None,
            admitted=None, wait=120.0, channel="dev", team=None, team_predecessor=None):
    """Prepare an external destination and emit the one selector for it.

    W183883, OWNER-INSTANCE-DESTINATION-20260916.md. The deployment this
    already composes goes to `destination/`, beside a COPY of the one-folder
    runtime -- so the running stack reads nothing from the development checkout
    and work can continue there while Jobs run.

    NOTHING IS OVERWRITTEN AND NOTHING IS UPGRADED. A destination already
    holding a runtime is refused with what differs named; a destination already
    holding a different deployment is refused by the custody checks this module
    already keeps. Safe refusal is the whole answer the owner selected.
    """
    from tools import instance

    # THE ADMISSION IS CARRIED, NOT REPEATED. [K3]: `main` admitted, threw the
    # answer away, and `install` admitted again -- so a source distro CHANGED
    # while `prepare` was composing was re-admitted and installed, exit 0, with
    # a digest nobody had agreed to. One admission decides, and everything
    # after it is held to that decision.
    places, runtime_before, identity = (
        admit(destination, distro) if admitted is None else admitted)
    if os.path.realpath(places["destination"]) != os.path.realpath(destination):
        raise BootstrapRefusal(
            "this admission was made for " + places["destination"]
            + " and is being used to install into " + destination)
    # THE PINNED RUNTIME IS THE ONE THAT WAS AGREED TO, and this is asked
    # before the destination is so much as created -- a refusal here leaves
    # nothing behind at all.
    current = instance.manifest(distro)
    if current["digest"] != runtime_before["digest"]:
        raise BootstrapRefusal(
            "the runtime at " + str(distro) + " changed after it was admitted: "
            "it digested " + runtime_before["digest"][:16] + "... and now "
            "digests " + current["digest"][:16] + "... Nothing here installs a "
            "runtime it did not verify.")

    owner_directory(places["destination"])
    with serialized(places, wait):
        # THE DESTINATION IS ASKED ABOUT AGAIN, HOLDING THE LOCK. An admission
        # decides about the RUNTIME; it cannot promise the destination stayed
        # the way it was while `prepare` composed an Authority into it.
        custody(places, destination)
        for name in ("stores", "repository", "logs", "state"):
            owner_directory(places[name])
        # W375516: THE CONFIGURED PREREQUISITES, BEFORE SUCCESS.
        #
        # `install` created four directories of its own and published a
        # selector, and the configured workspace, launch and credential roots
        # a worker needs were nobody's: a prepared instance reported success
        # and the first start was the thing that discovered them. They are
        # prepared here, under this same lock, so the destination either has
        # everything it was configured to need or is not installed.
        #
        # THE DICTIONARY IS OWNED OUT HERE AND FILLED INSIDE THE `try`, which
        # is the review's correction: the previous cut prepared the roots and
        # copied the runtime BEFORE the block whose `except` unwinds, so a
        # failure in the copy, the store, the justfile or the selector left
        # every prepared root behind. Now everything this attempt makes is
        # created under the same protection and is removed by the same unwind.
        prerequisites = {}
        # W376956: THE COPIED RUNTIME IS A LEDGER, NOT ONE ROOT IDENTITY.
        #
        # This was `runtime_identity = None` plus `shutil.copytree`, with ONE
        # identity taken of the root AFTER the copy finished. A failure
        # part-way through left a partial tree that nothing owned and nothing
        # removed -- and the retry then refused for leftovers this attempt had
        # made. `copy_runtime` records each object as it creates it, so the
        # ledger states exactly what happened however far the copy got.
        copied = {}
        justfile_identity = None
        install_inputs_identity = None
        try:
            prepare_prerequisites(document, places, made=prerequisites,
                                  stream=stream)
            counted = copy_runtime(distro, places["distro"], made=copied)
            runtime = instance.manifest(places["distro"])
            if runtime["digest"] != runtime_before["digest"]:
                raise BootstrapRefusal(
                    "the runtime copied into " + places["distro"] + " does not "
                    "digest as the one admitted from " + str(distro)
                    + "; nothing here installs a runtime it did not verify.")
            selector = instance.emit(
                destination, authority_uuid=document["authority_uuid"],
                identity=identity, runtime=runtime, now=now, channel=channel, team=team,
                team_predecessor=team_predecessor)
            # NOT `publish`. A selector that appeared since `custody` looked
            # would be REPLACED by an atomic rewrite; `create` refuses the name
            # it cannot have, and leaves whatever is there exactly as it is.
            # THE DEPLOYED INTERFACE IS PART OF THE INSTALL, written before
            # the selector so a destination carrying a selector always carries
            # the justfile that drives it -- and EXCLUSIVELY. [R3]: a regular
            # file already at that name was overwritten and the selector
            # published over it, because custody only refused a LINK there.
            # 07R: A RELEASE INSTANCE GETS NO JUSTFILE. It is operated by its
            # installed command alone (`operating_instructions`), and the
            # release operator needs no `just`.
            try:
                handle = None if not instance.has_justfile(channel) else os.open(
                    places["justfile"], os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    | os.O_NOFOLLOW, 0o644)
            except FileExistsError:
                raise BootstrapRefusal(
                    "there is already a justfile at " + places["justfile"]
                    + ", which this install would be the deployed interface "
                    "at. It was left exactly as it is; a destination is "
                    "prepared once.")
            # OWNED FROM THE MOMENT IT EXISTS, not from the moment it is
            # finished: a write that fails part-way still leaves a file this
            # attempt created, and leaving it would block this attempt's own
            # retry.
            # W376956: THE HANDLE IS RETAINED, not just the identity. The
            # removal proves at the destructive call that the object it
            # deleted was this one, and it cannot do that from a bare tuple.
            # NO DIGEST for this one, deliberately: "owned from the moment it
            # exists, not from the moment it is finished" -- a partial write is
            # still this attempt's to unwind, and a content check would refuse
            # to remove it.
            if handle is not None:
                justfile_identity = _OwnedPrerequisite(
                    _identity_of_handle(handle), handle)
                with os.fdopen(handle, "w") as writing:
                    writing.write(deployed_justfile(places, identity))
            # W361912: THE INPUT DOCUMENT THIS INSTALL CONSUMED, kept the way
            # the justfile is kept.
            #
            # `fresh_attempt_ports._install` reads this file and its docstring
            # already said `bootstrap.install` writes it -- and nothing did,
            # so on a real install every additive binding (an ordinary
            # creation's and a fresh attempt's) refused with "there is nothing
            # here to add to". Found by driving the real `create` command
            # against a real install.
            #
            # IT IS THE DOCUMENT `prepare` CONSUMED, not the one this function
            # was handed: `main` adds the resolved `authority_uuid` for the
            # selector and that member is SUPERSEDED as an input, so keeping
            # the handed document made the first binding refuse "nothing reads
            # authority_uuid". A kept document that cannot be prepared is no
            # more use than an absent one.
            #
            # EXCLUSIVE, NO-FOLLOW AND IDENTITY-PINNED, and it uses no
            # temporary at all. Review 2026-10-26T23-51-22Z: the first version
            # wrote through `_publish`, whose `.tmp` path a LINK could own --
            # the write followed it and the rename then promoted the link onto
            # the real name. There is nothing to rename here: either this
            # attempt creates the name or it does not exist, and `custody`
            # has already refused a foreign one before any effect.
            try:
                opened = os.open(places["install_inputs"],
                                 os.O_WRONLY | os.O_CREAT | os.O_EXCL
                                 | os.O_NOFOLLOW, 0o644)
            except FileExistsError:
                raise BootstrapRefusal(
                    "there is already an installer input document at "
                    + places["install_inputs"] + ", which this install would "
                    "keep its own input at. It was left exactly as it is; a "
                    "destination is prepared once.")
            install_inputs_identity = _OwnedPrerequisite(
                _identity_of_handle(opened), opened)
            with os.fdopen(opened, "w") as writing:
                writing.write(json.dumps(
                    {name: value for name, value in document.items()
                     if name not in SUPERSEDED},
                    indent=2, sort_keys=True) + "\n")
            # W361912: THE INPUT DOCUMENT IS KEPT, beside the configuration.
            #
            # `fresh_attempt_ports._install` reads this file and its docstring
            # already said `bootstrap.install` writes it -- and nothing did.
            # So on a really installed instance every additive binding, which
            # is how an ordinary creation and a fresh attempt both bind their
            # Job, refused with "install-inputs.json does not exist; an
            # additive binding is prepared from this instance's own install
            # document and there is nothing here to add to". Found by driving
            # the real `create` command against a real install; no fixture
            # could see it, because the two suites that exercise the additive
            # path write this file themselves.
            #
            # IT IS THE DOCUMENT THIS INSTALL CONSUMED, unchanged. `prepare`
            # derives the configuration from it; an additive binding appends
            # one Job entry to it and prepares again, so what has to be here
            # is the input and not the derived configuration -- which is the
            # distinction `_publish_install` states in as many words.
            #
            # W375516: AND THE CONTROL STORE IS INITIALIZED, through the
            # public opener with an explicit incarnation and clock, and then
            # CLOSED -- before the selector exists, so a destination carrying
            # a selector carries a store that opened at least once.
            initialize_control_store(
                places, incarnation="bootstrap-" + document["authority_uuid"],
                clock=lambda: _initialized_at(now))
            # 07R (P5): the workers' workspace group, under this install's lock and before the selector exists,
            # so no start can come between.
            record_workspace_group(places, workers_of(document), channel, identity, stream=stream)
            # Job 003: AND THE JOB STORE, the same way, so owner commands
            # (catalog register-team, register-project) work before the
            # first start.
            initialize_job_store(
                places, authority_uuid=document["authority_uuid"],
                incarnation="bootstrap-" + document["authority_uuid"],
                clock=lambda: _initialized_at(now))
            try:
                instance.create(places["instance"], selector)
            except instance.InstanceRefusal as refusal:
                # SAID IN THIS COMMAND'S OWN VOICE, so `main` prints "refused:"
                # and exits 2 rather than raising through a setup command.
                raise BootstrapRefusal(str(refusal))
        except (BootstrapRefusal, OSError) as failure:
            # NOTHING IS UNWOUND: EVERY EFFECT IS RETAINED AND NAMED, which is
            # the behaviour this Work delivered and is stated here first
            # because the sentence that used to open this comment -- "only what
            # this attempt made is unwound, and ALL of it" -- described the
            # mechanism before the owner selected retention over removal.
            # `custody` proved the runtime, the selector and the justfile
            # absent moments ago under this same lock, so the copied distro and
            # the justfile written here are provably this attempt's; what
            # changed is that being provably ours is no longer authority to
            # delete, because the destructive call cannot be bound to the
            # object the proof was about.
            #
            # [R3 remainder]: the justfile was NOT unwound, so a transient
            # publication failure left it behind -- and the retry then refused
            # for that leftover, which this attempt had created. Nothing
            # foreign is touched either way: the selector, if one appeared, is
            # somebody else's and is left exactly as it is.
            # W376956: ONE PLAN, ONE STOP, AND RETENTION FOR THE COPIED
            # RUNTIME.
            #
            # The prepared roots and the two installer files keep the removal
            # behaviour W376955 had independently accepted. The copied runtime
            # is RETAINED rather than deleted -- the owner's selected answer,
            # because no name-based removal can be bound to an inode. Nothing
            # here iterates: `_Unwind.run` walks the whole plan so the residue
            # accounting cannot be lost at a caller's `break`.
            # W376956 review 2026-10-29T00-17-38Z: THE CUSTODY RULE IS
            # UNIVERSAL, not runtime-only. The justfile probe deletes a
            # foreign replacement by exactly the same final-name race, so
            # every effect this attempt made is RETAINED rather than removed.
            # A destructive call that cannot be bound to an inode is not made
            # at all, so this plan has no removing entries and `_Unwind` has
            # no removing branch.
            planned = [(place, prerequisites[place],
                        "prepared prerequisite root")
                       for place in unwound_order(prerequisites)]
            planned += [(places["install_inputs"], install_inputs_identity,
                         "installer input document"),
                        (places["justfile"], justfile_identity, "justfile")]
            planned += [(place, copied[place], "copied runtime object")
                        for place in unwound_order(copied)]
            unwind = _Unwind().run(planned)
            unwind.report(stream)
            raise

    print("instance      " + places["instance"], file=stream)
    print("install       " + places["install_inputs"], file=stream)
    print("runtime       %d files, digest %s"
          % (runtime["files"], runtime["digest"][:16] + "..."), file=stream)
    print("copied        %d directories, %d files, %d symlinks, each owned"
          % (counted["directory"], counted["file"], counted["symlink"]),
          file=stream)
    print("stores        " + places["stores"], file=stream)
    print("repository    " + places["repository"], file=stream)
    if justfile_identity is not None:
        print("justfile      " + places["justfile"], file=stream)
    print("\nThe deployment is operated from the destination, and needs "
          "nothing else:\n", file=stream)
    for line in operating_instructions(places, channel, identity):
        print(line, file=stream)
    return selector


# The frozen assets this distribution ships, by name. [K3]: `schema_assets` was
# accepted as any dict of positive integers, so an empty one -- or one carrying
# an arbitrary key -- passed. W321608 (packaging review 2026-11-19T05-02-14Z):
# the names are `contracts.frozen.ASSET_NAMES`, the ONE inventory the command
# reports and the packaging gate asserts; a literal copy here admitted a
# bundle that reported one asset fewer than it shipped and refused the one
# that was built correctly.


def expected_assets():
    from baton_v12.contracts import frozen
    return frozen.ASSET_NAMES


def admitted_identity(said, command):
    """The asset inventory a built command reports, held to the one this
    distribution ships: exactly those names, each a positive length. Missing,
    unexpected and malformed entries all refuse, by name."""
    expected = expected_assets()
    assets = said.get("schema_assets")
    if type(assets) is not dict or sorted(assets) != sorted(expected) \
            or not all(type(one) is int and one > 0 for one in assets.values()):
        raise BootstrapRefusal(
            "the command at " + str(command) + " did not bring exactly the "
            "frozen schema assets this distribution ships "
            + repr(sorted(expected)) + "; it reports " + repr(assets)
            + ". They are read at import time, so a bundle without them "
            "refuses every document it is given.")
    return assets


def _identity_of(command, runtime=None, distro=None):
    """What the built command says it is, asked of the command itself."""
    import subprocess

    try:
        done = subprocess.run([str(command), "identity"], capture_output=True,
                              text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as failure:
        raise BootstrapRefusal("the built command at " + str(command)
                               + " would not run: " + str(failure))
    if done.returncode != 0:
        raise BootstrapRefusal("the built command at " + str(command)
                               + " refused to say what it is:\n" + done.stderr)
    try:
        said = json.loads(done.stdout)
    except ValueError:
        raise BootstrapRefusal("the built command at " + str(command)
                               + " did not answer with one document")
    # [K3]: EXIT 0 IS NOT AN IDENTITY. A command that ran unfrozen, or whose
    # packaged schema assets or native validator did not travel, answers
    # perfectly well and would then fail inside a child a supervisor had
    # already started.
    if type(said) is not dict or said.get("frozen") is not True:
        raise BootstrapRefusal(
            "the command at " + str(command) + " is not a frozen build; an "
            "installed instance runs a bundle, not an interpreter reading a "
            "checkout.")
    admitted_identity(said, command)
    if runtime is not None:
        problem = _resources_of(said, runtime, distro)
        if problem is not None:
            raise BootstrapRefusal(
                "the command at " + str(command) + " " + problem
                + ". `rpds` has no pure-Python fallback, so a bundle that "
                "borrowed the host's is not self-contained.")
    return said


class _Once(argparse.Action):
    """An option that is given once: a second one is refused, never the one that silently wins. A flag, which
    takes no value (`nargs=0`), is given once too (round 8)."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(option_string + " is given twice; each option is taken once")
        if values == "":
            parser.error(option_string + " needs a value")
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


class _Parser(command_errors.ArgumentParser):
    """The installer's parser. EVERY REFUSAL OF WHAT WAS TYPED PRINTS THE COMMAND'S FIXED FORM (061 round 8), the
    parser's own included: an unknown or abbreviated option, a repeated one, a missing value."""

    def error(self, message):
        label, line = fixed_form()
        super().error(message + ". " + label[:1].upper() + label[1:] + ": `" + line + "`.")


def arguments():
    """The installer's own parser. 061 (owner 2026-12-17, round 6): AN OPTION IS TAKEN ONLY IN FULL AND ONLY ONCE,
    so `--dest` is no spelling of `--destination` and no later option replaces an earlier one. The recipe's reading
    of its EXTRA operand (`instance_name.INSTALLER`) is this table, held to it by tests/tools/test_deploy.py."""
    parser = _Parser(
        prog="bootstrap", allow_abbrev=False,
        description="Prepare the v12 stack's one-time deployment.")
    parser.add_argument("--inputs", default=None, action=_Once,
                        help="the " + SCHEMA + " document naming this "
                             "deployment's production selections")
    # 04S (owner 2026-12-15): the minimal valid document, printed rather than
    # left for a release user to reconstruct from STACK.md.
    parser.add_argument("--example-inputs", default=None, action=_Once, nargs=0,
                        help="print a minimal valid inputs document (an empty pool; "
                             "`pool add-worker` adds workers after installation) and exit")
    parser.add_argument("--project", default=None, action=_Once,
                        help="install an instance for this project, into <destination>/<project>/instance; the name is "
                             "one directory name (lowercase letters, digits, `.`, `_` and `-`), and the instance.json "
                             "emitted there selects every lifecycle command")
    parser.add_argument("--destination", default=None, action=_Once,
                        help="the FOLDER the project's directory is placed in: BATON_INSTANCES_ROOT, else "
                             "~/baton-instances, unless named here. It is never the instance directory itself")
    parser.add_argument("--team", default=None, action=_Once,
                        help="08D: the team's stable name, a link <destination>/<team> naming its live instance "
                             "(project-name rule). Made here when absent; when it names the team's earlier instance, "
                             "`job load` on this one moves it here once that one is stopped")
    parser.add_argument("--distro", default=None, action=_Once,
                        help="the built one-folder runtime to install; omitted "
                             "from an installed bundle, that bundle")
    parser.add_argument("--repository-source", default=None, action=_Once,
                        help="the project repository this deployment's repositories are "
                             "cloned from; required from a release distribution (a "
                             "development checkout defaults to itself)")
    parser.add_argument("--channel", choices=("dev", "release"), default=None, action=_Once,
                        help="the channel recorded in the emitted instance.json: `release` "
                             "for an installed release (deploys certified releases only, "
                             "writes no justfile and prints the installed commands), `dev` "
                             "(the default) for a development checkout")
    parser.add_argument("--no-repositories", default=None, action=_Once, nargs=0,
                        help="install without preparing any repository, which "
                             "leaves a deployment that schedules and never "
                             "reconciles")
    return parser


def team_before(destination, team):
    """`instance_name.predecessor`, said in this command's voice."""
    from tools import instance_name
    try:
        return instance_name.predecessor(destination, team)
    except instance_name.Refusal as refusal:
        raise BootstrapRefusal(refusal.why + instance_name.NOTHING)


def team_step(destination, team, stream):
    """08D (finding D51): after the installation, the team name. Absent, it is made here and names this instance; when
    it names the team's earlier instance it is left there, because that one still holds the team's Jobs, and `job
    load` on this instance moves it (`instance_name.name_instance`, the one move)."""
    import shlex
    from tools import instance_name
    folder, directory = instance_name.beside(destination)
    at = os.path.join(folder, team)
    try:
        held = instance_name.team_name(folder, team, directory)
        if held is None:
            instance_name.name_instance(destination, team)
            held = directory
    except (instance_name.Refusal, OSError) as failure:
        why = str(getattr(failure, "why", failure))
        if instance_name.names_instance(destination, team):
            # A143 r2: the link was made and only the folder's sync failed; making it again would fail on it.
            raise BootstrapRefusal("the instance at " + destination + " is installed, and its team name " + at + " names it, "
                                   "but that change may not be durable: " + why + ". Once that is fixed, make it durable "
                                   "with: " + shlex.join(["sync", "-f", "--", folder]))
        raise BootstrapRefusal("the instance at " + destination + " is installed, and its team name " + at + " was not "
                               "made: " + why + ". Once that is fixed, make it with: "
                               + shlex.join(["ln", "-s", "--", directory, at]))
    if held == directory:
        print("team name     " + at + " -> " + directory + " (the team's live instance)", file=stream)
    else:
        print("team name     " + at + " still names " + held + "; `job load` on this instance moves it here, once "
              + held + " is stopped", file=stream)


def placed(taken):
    """The instance directory this command installs into, or None to compose in place.

    061 (owner 2026-12-17, round 6): "destination must be a folder in which project name is used to place it".
    `--project` is what installs; `--destination` only names the folder, and the instance is always
    `<destination>/<project>/instance`. The one check is `instance_name.placement`, which the source recipe
    keeps too. Round 7 (owner 2026-12-17): its refusal says what is wrong, and what is printed with it is THIS
    COMMAND'S FIXED FORM, its words left to fill in; nothing that was typed is put back into a command."""
    from tools import instance_name

    if taken.project is None and taken.destination is None:
        if taken.team is not None:
            raise BootstrapRefusal("--team names the team's live instance, and is recorded when an instance is "
                                   "installed, so it goes with --project. Fixed form: `" + fixed_form()[1] + " --team <team>`.")
        return None
    try:
        destination = instance_name.placement(taken.project or "", taken.destination)
        if taken.team is not None:
            # 08D: the team name is checked before the first effect, as the placement is.
            folder, directory = instance_name.beside(destination)
            instance_name.team_name(folder, taken.team, directory)
        return destination
    except instance_name.Refusal as refusal:
        # An installed refusal is ONE line (`command_errors.diagnostic`), so each command stands between backticks.
        exits = refusal.printed() + [fixed_form()]
        raise BootstrapRefusal(refusal.why + "".join(" " + label[:1].upper() + label[1:] + ": `" + line + "`." for label, line in exits)) from None


def main(argv=None, *, stream=None, runner=None, holds_admission=False):
    # Resolved per call (as `pool.main` does), so the installed dispatcher's
    # and a caller's redirected stdout see what this prints.
    stream = sys.stdout if stream is None else stream
    parser = arguments()
    taken = parser.parse_args(argv)
    if taken.example_inputs:
        # 061 round 7: IT PRINTS A DOCUMENT AND INSTALLS NOTHING, so it is given alone. Beside an installation's
        # options it answered with success and no installation.
        if any(value is not None for name, value in vars(taken).items() if name != "example_inputs"):
            parser.error("--example-inputs prints an example inputs document and installs nothing; give it alone")
        from tools import pool_apply
        return pool_apply.example_inputs(stream)
    if not taken.inputs:
        parser.error("the following arguments are required: --inputs (print a minimal one with --example-inputs)")
    # 061 round 6 (owner 2026-12-17): EACH TYPED PATH IS RESOLVED ONCE, HERE, where the command was typed, to its
    # full path. Every later step is handed that path and none resolves it again, and nothing expands a `~`: an
    # unquoted one was the shell's, and a quoted one is a directory called `~`.
    # (`--destination` is resolved by the one check of where an installation goes, `placed`.)
    for typed in ("inputs", "distro", "repository_source"):
        if getattr(taken, typed):
            setattr(taken, typed, os.path.realpath(os.path.join(os.getcwd(), getattr(taken, typed))))
    taken.distro, taken.channel = default_distro(taken.distro), taken.channel or "dev"
    try:
        try:
            document = json.loads(Path(taken.inputs).read_bytes())
        except FileNotFoundError:
            raise BootstrapRefusal("there is no input document at " + shown(taken.inputs) + "." + first_inputs())
        except ValueError as failure:
            raise BootstrapRefusal(taken.inputs + " is not one JSON document: "
                                   + str(failure))
        credential_preflight(document)
        # 061 round 6: where this installs is settled once, here, and every later step is handed that directory.
        destination = placed(taken)
        # 08D review r2: the team's instance before this one, recorded with the team name, from which alone the load
        # moves it.
        team_predecessor = team_before(destination, taken.team) if destination and taken.team else None
        if destination:
            # THE DESTINATION'S OWN LAYOUT IS WHAT THE DEPLOYMENT IS COMPOSED
            # INTO, so the configuration this writes already names the stores
            # the instance will select.
            from tools import instance

            places = instance.layout(destination)
            document = dict(document, state_root=places["destination"])
            # THE ROUTING SELECTION IS PROVED BEFORE THE FIRST EFFECT (review
            # 2026-11-20T20-53-37Z R4a). `prepare` holds the whole document,
            # but by then the runtime has been admitted and repositories
            # cloned into the destination -- effects a malformed address must
            # not earn. The same pure check `held` applies, applied first.
            _routing_preflight(document)
            # PREPARED BY DEFAULT, because the owner's two-operand command
            # "creates the bundled distro, databases and independent
            # repositories" -- and the source is this checkout rather than a
            # member of the document. `--no-repositories` is the way to say
            # otherwise, and it is said in the output either way.
            source = release_repository_source(taken.repository_source, taken.no_repositories)
            preparing = source is not None
            document = declared_base(document, source, runner=runner, stream=stream)
            document = workspace_bound(document, places)
            document = repositories_bound(document, places, preparing)
            document = storage_bound(document, places, preparing)
            # [K3]: EVERY ADMISSION IS SETTLED BEFORE `prepare` HAS EFFECTS.
            # This used to compose the Authority and write the configuration
            # and only then discover there was no runtime to install -- so a
            # missing `--distro` left a half-prepared destination behind.
            admitted = admit(destination, taken.distro)
            # BEFORE `prepare`, because `nominate_source` proves each worker's
            # source directory with an lstat and an O_DIRECTORY|O_NOFOLLOW
            # open: a configuration naming repositories that do not exist yet
            # is refused there, before an Authority is composed.
            prepared_repositories = prepare_repositories(
                document, places, stream=stream, runner=runner, source=source)
        if not destination:
            # W321608: A REPEAT PROVISIONS WHAT IT NAMES. The workers a
            # reconfiguration adds need their nominated sources cloned from
            # the instance's own target before anything serves them.
            from tools import instance

            # PROVED BEFORE ANY ROOT IS MADE OR SOURCE CLONED, for the
            # destination form's reason (R4a).
            _routing_preflight(document)
            places = instance.layout(document["state_root"])
            # W02W: and before a root is made or a source cloned. A document
            # `held` refuses is refused by `prepare` in its own words.
            try:
                checked = held(without_installer_members(document))
            except BootstrapRefusal:
                checked = None
            if checked is not None:
                pool_change_preflight(checked)
            # AND THE ROOTS THOSE WORKERS START IN (review 2026-11-19T05-23-
            # 45Z). `prepare_prerequisites` ran only in the destination
            # install, which an instance-only installation reaches with no
            # worker and therefore no root to prepare; the repeat that added
            # the workers published a configuration whose `state/workspaces`,
            # `state/launch` and `state/credentials` did not exist, and the
            # first start refused. The SAME machinery runs here, before
            # anything is published: existing usable roots are only read,
            # missing ones are made through pinned ancestry, and an unsafe
            # one refuses with the attempt's effects reported and retained.
            prerequisites = {}
            try:
                prepare_prerequisites(document, places, made=prerequisites,
                                      stream=stream)
            except BootstrapRefusal:
                _Unwind().run([(place, prerequisites[place],
                                "prepared prerequisite root")
                               for place in unwound_order(prerequisites)]
                              ).report(stream)
                raise
            source = repeat_source(taken.repository_source, taken.no_repositories, places)
            prepare_worker_sources(document, places, stream=stream,
                                   runner=runner, source=source)
        prepared = prepare(document, stream=stream,
                           installing=bool(destination))
        if not destination:
            # READY, READ-ONLY: what the repeat just configured must be a
            # deployment whose every root a manager can see; a report with a
            # line in it is a refusal, not a warning.
            said = prerequisite_report(document)
            if said:
                raise BootstrapRefusal(
                    "the repeated configuration names roots a manager could "
                    "not start in:\n" + "\n".join(
                        "  " + name + " for " + who + " at " + place + " "
                        + why for who, name, place, why in said)
                    + "\nNothing here repairs a root it did not make.")
        if destination:
            # THE IDENTITY `prepare` RESOLVED, not one the input named: the
            # input names none, and the selector installed at the destination
            # has to select the Authority that was actually composed.
            install(destination, taken.distro,
                    dict(document, authority_uuid=prepared["authority_uuid"]),
                    stream=stream, admitted=admitted, channel=taken.channel, team=taken.team,
                    team_predecessor=team_predecessor)
            if taken.team is not None:
                team_step(destination, taken.team, stream)
        else:
            # W321608: THE REPEAT KEEPS THE DOCUMENT IT CONSUMED, as the
            # destination install does. `creation_ports` binds a Job from
            # `install-inputs.json` -- its workers, its declared base, its
            # Jobs -- and appends to it; a repeat that reconfigured the
            # deployment while that file still described the previous one
            # left the next ordinary creation reading a deployment that no
            # longer existed ("names 0 implementation workers"). Published
            # atomically, after everything was proved and composed.
            kept = Path(prepared["places"]["install_inputs"])
            document = dict(document, pool_generation=prepared["pool_generation"])
            _publish(kept, document)
            # Job 003: AN INSTANCE INSTALLED BEFORE INSTALLATION INITIALIZED
            # ITS JOB STORE gets it here, so the refusal owner authentication
            # gives for an absent store has this repeat as its fix. A store
            # that exists is not touched, and a root with no installed
            # selector (a checkout deployment) is left to its first start.
            if os.path.isfile(instance.layout(prepared["places"]["state_root"])["instance"]) \
                    and not os.path.lexists(prepared["places"]["job_store"]):
                initialize_job_store(
                    prepared["places"], authority_uuid=prepared["authority_uuid"],
                    incarnation="bootstrap-" + prepared["authority_uuid"],
                    clock=lambda: _initialized_at(None))
                print("job store     " + prepared["places"]["job_store"]
                      + " (initialized)", file=stream)
            print("install       " + str(kept) + " (kept in step with the "
                  "configuration)", file=stream)
            # 07R (P5): after the publication, so a deferred recording undoes nothing it names.
            record_after_repeat(prepared["places"]["state_root"], workers_of(document), stream=stream,
                                holds_admission=holds_admission)
        return 0
    except BootstrapRefusal as refusal:
        command_errors.diagnostic("refused: " + str(refusal), file=stream)
        return 2
    except OSError as failure:
        # AN EXPECTED INSTALLATION FAILURE, ANSWERED HERE. `install` raises the
        # OSError on purpose -- its callers, including the tests, need the real
        # exception -- but the PUBLIC command is an operator's, and a traceback
        # after a clean unwind tells them nothing they can act on. Only OSError:
        # a programming fault is not an operator's to read as a refusal.
        # A POINTER, NOT A GUARANTEE. Review 2026-09-16T19-25-41Z: this said
        # "anything this attempt made was unwound" unconditionally -- and a
        # cleanup whose unlink is refused prints "could not remove ...: it is
        # still there" and then that. The cleanup lines above say what is
        # there; this refusal says where to read them.
        #
        # W376956: AND IT NO LONGER OFFERS "WHAT WAS REMOVED". Nothing is
        # removed -- every effect is retained and named -- so a sentence
        # inviting an operator to read about removals describes a cleanup this
        # command does not perform.
        command_errors.diagnostic("refused: the installation could not finish ("
              + type(failure).__name__ + ": " + str(failure) + "). Nothing was "
              "deleted. See the cleanup messages above for every path this "
              "attempt left behind and what is known about each; anything this "
              "attempt did not make was left exactly as it is.", file=stream)
        return 2


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main())
