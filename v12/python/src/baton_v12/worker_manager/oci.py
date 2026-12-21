"""THE CONSTRAINED OCI ADAPTER CORE: closed argv, typed observations.

W6632 (`work/records/2026/08/finding-v12-oci-adapter-core`), the second bounded
child of W5. Docker is the supported engine; Podman support was removed on
2026-10-30 by owner decision (W384870, T384870 M384888).

THE ONE SENTENCE THIS MODULE IS BUILT AROUND: **the engine reports facts; it
never decides assignment authority, settlement or retry.** Everything below
follows from taking that literally.

  * NO SHELL, EVER. Every invocation is a closed argument VECTOR handed to a
    process capability. There is no string to quote, so there is nothing for an
    image name, a label value or a mount path to escape out of -- the class of
    defect this module cannot have rather than the class it guards against.
  * ABSENCE IS PROVED, NOT INFERRED. An empty listing, a stop acknowledgement
    and engine prose are three different things and none of them is death. A
    runtime is `absent` only when the engine is asked about that exact identity
    and answers that it does not exist; anything else is `uncertain`, which is
    the answer the manager can act on safely.
  * EXACT IDENTITY. A listing that matches several runtimes for one assignment
    is ambiguous and fails closed. A stale identity -- one whose labels are not
    this assignment's -- is refused rather than filtered away, because it is not
    absent, it is WRONG, and dropping it leaves a mislabelled runtime running.
  * THE RESTRICTIONS ARE UNCONDITIONAL, WITH ONE NAMED EXCEPTION. Every
    capability dropped, privilege escalation denied, no nested runtime or
    engine socket, a fixed non-root user, and read-only root with the workspace
    as the one writable mount. Those are not options a caller may relax: a
    policy that a caller can turn off is a default.

    THE EXCEPTION IS `--network`, and it is stated here rather than discovered
    at the vector. W38956 found that an unconditional `none` made this
    campaign's own first provider-backed task impossible rather than isolated:
    no runtime this adapter starts could reach a provider at all. The value is
    now one explicit deployment operand whose only default is `none`, so an
    adapter that names nothing composes exactly what it composed before and a
    grant is something somebody asked for. The flag itself is still always
    present; what a deployment may choose is its value.

    `--interactive` IS NOT AN EXCEPTION TO THIS and is not a restriction at
    all: it is absent by default and is what holds the worker's stdin open so
    `exec_vector` can speak the worker-entry channel to it.
  * LABELS CARRY NO SECRET. Reconciliation needs to find a runtime again after
    a restart, so the labels are exactly the frozen `runtime.labels` document --
    identities and digests, which are already public facts about an assignment.
    A bearer, a token or a credential in a label would be readable by anything
    that can list containers.

WHAT IS DELIBERATELY NOT HERE, because the assignment says so: source
materialization, provider code, output acceptance, credential delivery and
manager lifecycle orchestration. This module is called BY `attempts.py` through
the `start`/`list`/`stop` seam that already exists; it does not call back.

THE ENGINE IS INJECTED. `EnginePort` types the one thing this core does to the
world -- run a closed argv and hand back exit status, stdout and stderr -- so
the vectors and the parsing are provable without this package deciding how a
process is spawned. The isolated smoke test that drives a real engine is named
in the record as its own cut, for the same reason the acceptance names it
separately: it is a mutable test of somebody else's daemon.
"""

import json
import os
import re

from ..contracts import ContractRefusal, check_no_durable_secret
from ..contracts.pod import own
from ..contracts.errors import name_value, refuse_schema as _refuse
from ..exits import attach, exit
from . import (attempt_logs, boundaries, credentials, documents, exchange,
               launch, sealing, source_boundary, workspaces)

__all__ = ["ENGINES", "EnginePort", "LABEL_PREFIX", "LABEL_CONTEXT",
           "MAX_DIAGNOSTIC",
           "POSTURES", "ROOT_NAMES", "MOUNTABLE", "RESOLVED_IDENTITY",
           "RESTRICTIONS", "SCRATCH_TARGET", "VERIFIER_TEMP_TARGET", "VERIFIER_TARGETS", "MISSING_SCRATCH", "OciAdapter", "destroy_vector",
           "inspect_vector",
           "list_vector", "run_vector", "stop_vector"]

# The one engine this core speaks, and nothing else. A name outside this set is
# refused rather than passed to a process: "docker" is the engine whose argv
# this module was written against, and an engine that merely accepts the same
# flags is not the same evidence. W384870 (owner, 2026-10-30): "podman" was
# removed from this set with the rest of the Podman-specific surface; Docker is
# the product and the acceptance target.
ENGINES = ("docker",)

# The frozen `digest` pattern, applied to an image reference.
_IMAGE = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
# The frozen `digest` pattern, for every label that carries one.
_DIGEST = _IMAGE

# Every label this adapter writes carries this prefix, so a runtime this manager
# owns is distinguishable from every other container on the host WITHOUT reading
# its contents.
LABEL_PREFIX = "baton.v12."

# W16823: THE TRUSTED CONTEXT AN ADAPTER REQUEST CARRIES, and it is exactly the
# two label members the manager cannot derive from the assignment fence.
#
# WHY IT ARRIVES AS AN OPERAND rather than being looked up: this adapter holds
# no control store and no authority session, and giving it either so it could
# fetch a principal would be handing the isolation layer a capability the whole
# topology exists to keep out of it. The manager reads its own activated
# attempt row and passes what it read.
#
# THE WORKER SUPPLIES NONE OF IT. These requests are composed by the manager
# from durable columns the port is the only writer of; nothing a container
# says reaches this document.
LABEL_CONTEXT = ("principal", "effective_scope")

# How much engine prose ever reaches a refusal. Engine stderr is unbounded
# caller-controlled text and a refusal is the thing most likely to be logged --
# the same rule W1593 established for every other diagnostic in this manager.
MAX_DIAGNOSTIC = 240

# W38956: THE CLOSED NETWORK POSTURE, and the only value that is a default.
#
# `none` is what an execution container gets unless a deployment names another
# posture in the one operand below. It is spelled once, here, because it is
# both the table's entry and the operand's default and two spellings of one
# decision is how those stop agreeing.
NETWORK_NONE = "none"

# What an engine accepts as a network NAME, and nothing wider. Docker and
# Podman both take `[a-zA-Z0-9][a-zA-Z0-9_.-]*` for a user-defined network and
# reserve `none`, `host` and `bridge` besides. The grammar is what keeps this
# operand a network name rather than an opening for arbitrary engine
# vocabulary: a value carrying a space, a flag or a path is refused before the
# vector is composed, so a caller cannot smuggle a second argument through it.
_NETWORK = re.compile(r"\A[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\Z")

# HOW MANY WORDS AN EXEC PROGRAM MAY BE. The program is a fact about the IMAGE
# and is composed by whoever resolved the image, so the ceiling is here rather
# than a matter of taste: an unbounded operand is an unbounded argv.
MAX_PROGRAM_WORDS = 16

# THERE IS DELIBERATELY NO DEFAULT SESSION BOUND HERE. Review [P2] found an
# `EXEC_SECONDS = 3600` constant nothing read, and removing it is the decision
# rather than wiring it up. How long a provider turn may take is the OPERATOR
# checkpoint's policy, not this adapter's; `worker_entry.converse` therefore
# requires the bound as an operand and refuses anything that is not whole
# positive seconds. A default here would be this module quietly owning a
# policy it cannot see the inputs to, and an unread constant is a claim that
# it does.

# §policy: the restrictions, as ONE table rather than as flags spread through a
# builder. Written out so a reader can see the whole posture at once and a
# reviewer can diff it. EVERY ENTRY IS APPLIED, and exactly one of them --
# `--network` -- carries a value a deployment may substitute; see below.
#
# EVERY ENTRY IS APPLIED UNCONDITIONALLY EXCEPT ONE, and the exception is named
# here rather than discovered in `run_vector`. W38956: `--network` carries the
# DEFAULT posture and a deployment may substitute another by naming it. The
# table keeps the entry -- so this is still the one place the whole posture is
# readable, and a caller that names nothing still gets `none` -- and
# `run_vector` replaces exactly that one value and never appends a second
# `--network`.
#
# WHY IT HAD TO BECOME AN OPERAND. A worker backed by a REAL provider must
# reach it, and until this existed no runtime this manager started ever could:
# W17110 proved a real Claude CLI in Docker through the spike's own lifecycle,
# never through this adapter. An unconditional `none` therefore made this
# campaign's own first useful task impossible rather than isolated, and a run
# that reported success without egress would have been reporting something
# else. The grant is explicit, defaulted closed, bounded to an engine network
# NAME, and recorded in the attempt's evidence beside the image and the
# credential; this adapter gains no other network vocabulary.
RESTRICTIONS = (
    # No capability at all, and no way to acquire one back.
    ("--cap-drop", "ALL"),
    ("--security-opt", "no-new-privileges"),
    # A worker is not a runtime host. Without this, a compromised worker starts
    # its own containers with whatever posture it likes.
    ("--security-opt", "label=disable"),
    # A fixed non-root user. Root inside a user namespace is still root against
    # anything the namespace does not cover.
    #
    # W33936: the UID is fixed here and the GID is composed in `run_vector`
    # for an execution container, because a group is the only least-privilege
    # way to let uid 65532 write a root this manager owns. The manager cannot
    # `chown` without privilege it does not have, and the alternatives are
    # worse: world-writable widens the root to every local account, and a
    # matching uid would give the worker the manager's own identity. This
    # entry stays because a consent container -- which mounts nothing and has
    # nothing to write -- keeps exactly this pair.
    ("--user", "65532:65532"),
    # The root filesystem is evidence, not scratch: the workspace mount is the
    # one writable place, and it is named per assignment.
    ("--read-only", None),
    # Job 063: DOCKER'S OWN INIT IS PID 1 in every container. PID 1 ignores a
    # signal it installs no handler for, and the reference worker installs
    # none, so `docker stop` waited out its timeout and killed (137). Under
    # `--init` the engine's init forwards SIGTERM to the entrypoint: one with
    # no handler ends at once by the default action (143), one with a handler
    # (the provider entries) runs it, and init reaps orphans either way.
    ("--init", None),
    # THE ONE SUBSTITUTABLE ENTRY. `none` is the value a caller that names
    # nothing gets, and it is a DEFAULT rather than a constant -- see the note
    # above the table and `_network` below.
    ("--network", NETWORK_NONE),
    ("--pids-limit", "512"),
    ("--memory", "4294967296"),
    ("--cpus", "2"),
    # `/tmp` and `/dev/shm` exist because ordinary tools need them, and both are
    # small, private and non-executable.
    #
    # W71917: THE BOUND IS COMPOSED FROM ITS ONE OWNER rather than spelled
    # again here. `source_boundary` states these sizes because it also states
    # the declared workspace capacity's floor against them -- the rule that
    # the ruled non-scratch uses cannot have fitted in scratch is only
    # checkable if both numbers come from one place. The composed strings are byte-identical to
    # the ones this table carried literally; what changed is that a future
    # change to either bound can no longer move one and leave the other.
) + tuple(
    ("--tmpfs", f"{target}:rw,noexec,nosuid,nodev,size={one >> 20}m")
    for target, one in source_boundary.SCRATCH_MOUNTS
) + (
    # W202663 (owner 2026-09-21T05:54:40Z): THE LEGACY ROOM SPELLING IS A
    # DISPOSABLE DECOY. The authoritative attempt-log room moved to
    # `attempt_log_format.TARGET`; accepted images and retained candidates
    # still carry the old constant, and Job2 measured what that reach costs
    # -- nested old-byte writers declared failures into the real sidecars.
    # Mounting a small private tmpfs at the old spelling means an old-byte
    # writer lands in memory that dies with the container, touching no
    # evidence. NOT part of `SCRATCH_MOUNTS`: that table feeds the declared
    # workspace-capacity floor, and this decoy is nobody's capacity.
    ("--tmpfs", f"{attempt_logs.LEGACY_LOG_TARGET}"
                f":rw,noexec,nosuid,nodev,size=16m"),
)

# THE POSTURE'S OWN ROOTS. Ruled 2026-08-25, and it replaces a denylist.
#
# A denylist answers "is this one of the bad ones" when the rule is "is this
# one of OURS" -- so a repository path that happened not to match a listed
# prefix was mountable, and every new spelling needed a new entry. Proof
# against the assignment's own roots inverts that: a source is admitted only
# because this manager created the root it lives under.
#
# ROOTS ALONE CANNOT CHOOSE THE TOPOLOGY, which is why the posture is a
# separate required input. Consent mounts NOTHING -- it has no assignment, no
# workspace and no output, and a consent container that could see the inputs
# would be the promotion the two-container topology exists to prevent.
# Execution may see `inputs` read-only and `workspace` read/write, and those
# two are the whole set -- see `ROOT_NAMES` below.
POSTURES = ("consent", "execution")
# W15232 review [P1]: TWO GENERIC ROOTS. This core closed over an
# acquisition-specific third root that no posture was ever allowed to mount, so
# `_roots` refused an otherwise complete generic root set -- the adapter still
# understood an acquisition format after the operations that consumed that root
# were gone. A stager or driver needing private capacity allocates its own
# under an explicit owner.
ROOT_NAMES = ("inputs", "workspace")
MOUNTABLE = {"consent": (), "execution": ("inputs", "workspace")}
WRITABLE = {"execution": ("workspace",)}

# THE WORKER'S FIXED INPUT PATH, as a constant of the contract (§7.0). The same
# string the worker reads its two documents from, and the same one the recipe
# gives it -- a path a mount plan could vary is a path a runtime can be pointed
# at wrongly.
INPUT_TARGET = "/input"

# W202663 (owner 2026-09-21T05:53:07Z): WHERE AN ATTEMPT'S DISK-BACKED SCRATCH
# LANDS, when the deployment delivers one. A constant for the same reason as
# `INPUT_TARGET`; see `_scratch_mount` for what it is and is not.
SCRATCH_TARGET = "/scratch"
# 05J: THE VERIFIER'S DISK TMPDIR, a second bind of the attempt's
# `temp_space.VERIFIER_DIRECTORY` at a fixed target directly under the image's
# read-only, root-owned `/`. A mount point cannot be renamed or replaced by an
# unprivileged process (EBUSY), so the verifier's TMPDIR pathname stays the
# object proved before the provider ran, whatever the provider does to
# `/scratch`. Composed only when the manager delivered that directory.
VERIFIER_TEMP_TARGET = "/scratch-verifier"
# 07X: the verifier's HOME, XDG_CACHE_HOME and PYTHONPYCACHEPREFIX are bound
# the same way, one target per `temp_space.VERIFIER_DIRECTORIES` entry.
VERIFIER_TARGETS = (VERIFIER_TEMP_TARGET, "/scratch-verifier-home",
                    "/scratch-verifier-cache", "/scratch-verifier-pycache")
# 05R: WHAT AN EXECUTION START WITH NO SCRATCH DELIVERY IS TOLD. No operator
# command supplies the bind: the composition that built the adapter omitted
# it, so the sentence says that plainly and names what delivers it.
MISSING_SCRATCH = (
    "an execution runtime is started without its attempt-scratch delivery, so "
    f"it would have neither the disk TMPDIR bind at {SCRATCH_TARGET} nor the "
    f"verifier's at {VERIFIER_TEMP_TARGET}; this start is refused for every "
    "role rather than composed without them. No supported command fixes "
    "this: the composition that starts this runtime must reserve the "
    "attempt's temp space and pass the scratch that `temp_space.deliver` "
    "prepared as the adapter's `scratch_delivery`")


# THE ONE RESOLVED IDENTITY a delivery is made under. Review: the adapter
# held `image_digest` and `start` accepted labels independently, so what was
# STARTED and what the runtime was LABELLED with were two accounts nothing
# compared. Reconciliation after a restart finds a runtime by those labels and
# then reasons about it as though they described the image that is running.
#
# One record, owned at construction, is what makes the two accounts one: the
# image reaches the argv from it, the profile, policy and adapter digests
# reach the labels from it, and a request whose labels disagree is refused
# rather than started.
#
# FOUR DIGESTS, and the record has said four since it was confirmed. Review
# [P1]: the first version of this tuple carried three and actively refused
# `policy_digest`, which narrowed a confirmed contract without a supersession
# anybody had agreed to -- and a resolved identity missing the policy is one
# that cannot answer what a running worker was started to obey.
RESOLVED_IDENTITY = ("image_digest", "profile_digest", "policy_digest",
                     "adapter_digest")

# The members of the resolved identity a runtime's LABELS carry, so a restart
# can compare them. The image is deliberately not among them: the engine
# reports what it is running, and its own record beats a label this manager
# wrote about itself.
_LABELLED_IDENTITY = ("profile_digest", "policy_digest", "adapter_digest")

# THE CANDIDATE SELECTOR: which runtimes are THIS ATTEMPT'S, whatever they were
# delivered under. Everything in the frozen label set that is not part of the
# resolved identity -- the attempt, the four parts of the assignment.
#
# Review [P0]: the listing used to filter on all eight labels, and a real
# engine applies every filter BEFORE it returns a row. So a runtime from this
# exact attempt running under an OLD policy was omitted from stdout, never
# reached the identity comparison below, and `start` read the empty candidate
# set as "nothing exists" and created a second runtime for one attempt --
# which is the state the acceptance says no later reconciliation can undo.
#
# DISCOVERY HAS TO BE BROADER THAN COMPARISON. The engine answers which
# runtimes belong to this attempt; this adapter decides, in process, whether
# each one is this delivery's. A stale one is then REFUSED rather than
# filtered away, which is what the module docstring has claimed all along:
# it is not absent, it is wrong, and dropping it leaves a mislabelled runtime
# running.
#
# AND THE SELECTOR IS THE MINIMAL OWNERSHIP KEY, which took two corrections to
# get to. The first moved the three resolved digests out of the filters and
# stopped there -- leaving the attempt, the four parts of the assignment and
# the generation as exact filters -- so review [P0] found the same defect
# still standing in the same boundary: a runtime carrying THIS attempt id
# under generation 0 while the request says 1 is hidden by the engine, `start`
# reads absence, and it creates the duplicate.
#
# The general rule is the one that was missing. ANY assignment fact used as a
# filter hides a runtime that contradicts it, and a contradictory runtime is
# exactly what this adapter exists to refuse. So the ONE label that selects is
# the one that answers "is this runtime this attempt's" and can never
# disagree without meaning a different attempt entirely.
_CANDIDATE_LABELS = ("runtime_attempt_id",)

# What the engines call the image of a listed runtime. Docker's `ps` answers
# `Image`, and because this adapter starts a runtime BY DIGEST that field is
# the `sha256:` reference rather than a tag. Podman answers both, and its
# `ImageID` is the unambiguous one, so it is asked for first.
_LISTED_IMAGE = ("ImageID", "ImageId", "Image")


def _image_identity(value, what):
    """One image named as a digest, however the engine spells the prefix.

    An engine that cannot name a runtime's image by digest has not proved
    which image is running, and a tag is not an identity: it is a pointer that
    was true when somebody last pushed. Refused rather than compared loosely,
    because the comparison this feeds decides whether a restarted manager
    adopts a worker.
    """
    # A LITERAL LABEL at the owner, for the reason `_canonical` gives: the
    # inventory attributes an owned entry by the label written at the site, so
    # a computed one is a boundary it cannot place. `what` still names which
    # image disagreed in the refusal below.
    text = boundaries.text(value, "a runtime image")
    bare = text[len("sha256:"):] if text.startswith("sha256:") else text
    if not re.fullmatch(r"[0-9a-f]{64}", bare):
        _refuse(f"{what} is {name_value(text)}, which is not an image digest; "
                f"an engine that cannot name the image by digest has not "
                f"said which image is running", code="digest")
    return bare


def _identity(identity):
    """The resolved identity, exactly and by digest."""
    taken = boundaries.document(identity, "a resolved runtime identity",
                                required=RESOLVED_IDENTITY)
    for name in RESOLVED_IDENTITY:
        value = boundaries.text(taken[name], "a resolved identity digest")
        if not _DIGEST.match(value):
            _refuse(f"the resolved {name} is {name_value(value)}, which is "
                    f"not a sha256 digest; a delivery is made under an "
                    f"identity this manager can name exactly", code="digest")
    return taken


# W6636: the three retention dispositions, and which of them KEEP the bytes.
# `retain` is policy keeping them and `quarantine` is doubt keeping them; the
# third discards. Spelled here rather than imported from `intake`, because this
# core answers facts about an engine and its own custody and does not depend on
# the manager that calls it.
#
# THE CLOSED SET IS THE POINT. Re-review [P1]: this branched on membership of
# the keeping pair and let EVERYTHING ELSE fall through to the discard, so a
# typo or a value from a later vocabulary removed the material and reported
# success. An adapter boundary that owns a destructive command may not make
# unknown mean delete.
_KEEPS_MATERIAL = ("retain", "quarantine")
_RETENTION_DISPOSITIONS = ("discard-after-intake",) + _KEEPS_MATERIAL


def _denied(message):
    raise ContractRefusal("policy", "denied", message)


# W247941, owner selection 256143: THE TWO BOUNDS THIS ADAPTER DID NOT STATE.
# Every other engine call in this package either carries a caller's `seconds`
# or is a vector with its own (`stop_vector`'s 30). A force-removal and an
# inspection had neither, so an allowance had nothing to clamp against here.
#
# THEY ARE CEILINGS FOR A BOUNDED CALLER AND NOTHING ELSE. Both calls were
# previously unbounded -- `seconds=None`, which the port passes to the injected
# capability as "no deadline" -- and an UNBOUNDED call still passes `None`,
# byte for byte as before. Measured under claim 256145: applying these to
# every call made an unbounded observation carry 120 where it had carried
# nothing, which is a changed existing caller and was corrected on the spot.
# The numbers are deliberately generous: a removal is a daemon round trip and
# an inspection is a read, and neither is the place to discover a tight bound.
REMOVE_SECONDS = 300
OBSERVE_SECONDS = 120
# AND THE LISTING, on the same rule: previously unbounded, so `None` still
# passes `None`, and a bounded caller may only ask for less. Review
# 2026-09-24T11:02:29Z [R1] asked for the vectors an allowance did not reach
# to be closed; the label listing inside credential recovery is one of them.
LIST_SECONDS = 120


class EnginePort:
    """The ONE thing this core does to the world: run a closed argv.

    Typed at construction for the reason every capability in this package is:
    discovering that an injected operation is missing halfway through a start
    is discovering it after something has already happened.
    """

    def __init__(self, run):
        self._run = boundaries.capability(run, "the engine's run operation")

    def __call__(self, argv, *, seconds=None):
        """Answer `(status, stdout, stderr)` for one closed vector.

        `seconds` IS A DEADLINE THE CAPABILITY MUST HONOUR BY TERMINATING.
        W43974 review (2026-08-30T05:28:16Z) [P0]: a caller that merely stops
        waiting has not stopped the engine operation, and an abandoned call is
        free to mutate the engine after the caller has reported and acted on
        its absence. So a caller that needs a bound passes it through to the
        capability, whose contract is that it has terminated AND REAPED its
        child before it answers -- which is exactly `subprocess.run(argv,
        timeout=seconds)`.

        OPTIONAL, AND FORWARDED ONLY WHEN GIVEN. Every caller that does not
        pass one calls the capability exactly as before, so an injected
        operation that takes only an argv keeps working; a caller that DOES
        pass one is stating that its capability accepts the operand, and
        `custody.custody_act` proves that of its own before it runs anything.

        §13 OVER EVERY ARGV THAT REACHES AN ENGINE, and this is the one place
        that can say that. Review [P1]: `run_vector` swept the vector it
        composed, and nothing swept the others — so `start`'s duplicate probe
        and the refusal path's own listing reached the engine unswept. The
        candidate selector puts `runtime_attempt_id` into a `--filter`
        argument, and a provider answer is explicitly untrusted, so a bearer
        equal to that identity was handed to the daemon by the very call that
        was supposed to run before anything happened.

        MOVED HERE RATHER THAN COPIED. Adding the sweep to `list_vector`
        beside `run_vector`'s would have been four more copies of one rule and
        a fifth waiting for the next vector somebody adds. Every process on the
        host can read another's command line, so the property is about
        INVOCATION rather than composition — and invocation is exactly what
        this port is.
        """
        check_no_durable_secret(list(argv), what="an engine vector")
        if seconds is None:
            answer = self._run(argv)
        else:
            # VALIDATED BEFORE IT IS FORWARDED. W43974 review
            # (2026-08-30T05:44:32Z) [P1]: every non-`None` value reached the
            # injected capability, so zero, a negative, a bool, a float and
            # text all became whatever coercion the injector happened to
            # perform -- on a seam whose whole purpose is that a caller can
            # depend on the bound. The rule is `stop_vector`'s, because two
            # spellings of "a positive whole number of seconds" in one module
            # is two contracts.
            if type(seconds) is not int or type(seconds) is bool \
                    or not 0 < seconds:
                _refuse(f"an engine deadline is a positive whole number of "
                        f"seconds; this is {name_value(seconds)}")
            answer = self._run(argv, seconds=seconds)
        taken = boundaries.document(answer, "the engine's answer",
                                    required=("status", "stdout", "stderr"))
        # EACH MEMBER READ BY NAME, and W43977 [P0] is why the loop went.
        #
        # `for stream in ("stdout", "stderr")` reads through a LOOP VARIABLE,
        # so the boundary inventory cannot see which members this manager
        # consumes -- a member the universe cannot name is a crossing nobody
        # can be asked to own or witness. The two reads are the same rule and
        # the same owner; only the spelling changed, so the inventory can
        # discover them.
        _status(taken["status"])
        _stream(taken["stdout"], "the engine's stdout")
        _stream(taken["stderr"], "the engine's stderr")
        return taken


# What an engine accepts as a container name. Docker and Podman both take
# `[a-zA-Z0-9][a-zA-Z0-9_.-]*`, and the manager's real operation identity --
# `runtime.start:<digest>` -- carries a colon, which is not in it.
_NAME_SAFE = re.compile(r"[^a-zA-Z0-9_.-]")


def _runtime_name(operation_id):
    """An engine-valid name DERIVED from the manager's operation identity.

    Review [P1]: this interpolated the identity directly, producing
    `baton-runtime.start:<digest>` -- a name no engine accepts, so every start
    would have failed at the daemon. The fix is a DERIVATION and never a
    rewrite of the identity itself: the manager's `runtime.start:<digest>` is
    what the journal, the retry and the reconciliation all name, and weakening
    it to suit a container runtime would let the engine's alphabet decide what
    an operation is.

    The substitution is total rather than a strip, so two identities that
    differ only in characters an engine forbids cannot collapse to one name --
    and the digest that follows the prefix is what makes it unique anyway.
    """
    return "baton-" + _NAME_SAFE.sub("-", operation_id)


def _status(value):
    """The engine's exit status: a whole number and never a bool.

    Named rather than inline for the reason `_stream` beside it is: a rule
    written into the middle of a caller is a rule the inventory cannot name,
    and this one decides whether an engine's act succeeded.
    """
    # NOT `boundaries.injected`, and the attempt is worth recording: that kind
    # proves an injected answer is DURABLE TEXT, so using it here refused
    # every integer status the engine has ever returned. An owner that makes
    # the rule wrong is not an owner. `run.status` therefore has no layer
    # owner the inventory can see, which is a real gap and is reported rather
    # than papered over with a table entry.
    if type(value) is not int or type(value) is bool:
        _refuse(f"the engine's exit status is a number; this is "
                f"{name_value(value)}")
    return value


def _stream(value, what):
    """Engine output: text that MAY BE EMPTY, and must be storable.

    Not `boundaries.text`, deliberately. That rule is for a durable operand and
    refuses the empty string, which is exactly what a quiet engine writes --
    "nothing on stderr" is the ordinary case and would otherwise be a fault.
    What still has to hold is that the text can be stored and put in a message,
    because a refusal quoting it is a durable value like any other.
    """
    # AND NOT `boundaries.injected` EITHER, for the reason this docstring
    # already gives: that kind refuses the empty string, which is exactly what
    # a quiet engine writes. Naming it here made "nothing on stderr" a fault.
    if type(value) is not str:
        _refuse(f"{what} is text; this is {name_value(value)}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        _refuse(f"{what} carries text that is not encodable; an engine answer "
                f"this build cannot store is not one it can report")
    return value


# -- the closed vectors -------------------------------------------------------


def _engine(engine):
    boundaries.text(engine, "an engine name")
    if engine not in ENGINES:
        _refuse(f"{name_value(engine)} is not an engine this adapter speaks; "
                f"it speaks {', '.join(ENGINES)}")
    return engine


def _network(network):
    """The engine network this runtime joins, as a NAME and nothing else.

    W38956. `none` is the default and is returned unchanged; anything else is
    a posture a deployment named DELIBERATELY, so it is held to the engines'
    own network grammar before it can reach an argv.

    THE REFUSAL IS THE POINT OF THE OPERAND. A value carrying a space, a
    leading dash or a path is not a network an engine would accept anyway --
    what refusing it buys is that this operand can never become a way to append
    a second argument to a vector this module composes closed.

    NOTHING HERE DECIDES WHETHER EGRESS IS APPROPRIATE. That is the
    deployment's decision and it is recorded where deployments are recorded;
    this refuses the values that are not a network at all.
    """
    boundaries.text(network, "an engine network")
    if not _NETWORK.match(network):
        _refuse(f"{name_value(network)} is not an engine network name; this "
                f"operand names a network and is not a way to add an argument "
                f"to a closed vector", code="schema")
    return network


def _labels(labels):
    """The frozen `runtime.labels` document, and NOTHING ELSE.

    Exactly the contract's member set: a label this adapter invented would be
    one reconciliation could not rely on after a restart, and a label a caller
    supplied would be a place to put something that should not be readable by
    anything that can list containers.
    """
    taken = boundaries.document(labels, "a runtime's labels",
                                required=documents.RUNTIME_LABELS)
    # EVERY MEMBER BY ITS OWN SEMANTIC RULE, on the way out as well as on the
    # way back. Review [P1]: a digest label reading `profile-latest` and a
    # generation of `-1` were both written to a runtime and later reconciled
    # against. The adapter RECONCILES on these values, so a text-shaped
    # substitute is not the exact profile, adapter or assignment generation --
    # and the same rule that reads them back is the one that writes them.
    for name in documents.RUNTIME_LABELS:
        value = _label_value(name, taken[name])
        if type(value) is str and ("\n" in value or "\r" in value):
            _refuse(f"the {name} label carries a line break, which no engine "
                    f"can report back unambiguously")
    return taken


def _label_pairs(labels):
    """`--label` arguments, in the CONTRACT'S OWN member order.

    Deterministic order matters: a golden argv vector that depended on dict
    iteration would be a vector that passed for the wrong reason.
    """
    return [(f"{LABEL_PREFIX}{name}", str(labels[name]))
            for name in documents.RUNTIME_LABELS]


def canonical_target(place, what):
    """One CONTAINER path, canonical as text and never resolved here.

    THE SPELLING IS CHECKED BEFORE `normpath` CAN ERASE IT. `/else/../input`
    normalizes to `/input`, so a rule that normalized first would accept a plan
    that names a path this manager never fixed and call it the fixed one --
    W19784 third review [P1], which found exactly that in the manager's
    pre-journal check while the adapter refused it correctly one layer later.

    AND IT IS NEVER RESOLVED. A target names a path inside a container that
    does not exist yet; resolving it against THIS host's filesystem would be
    asking the wrong machine. That is the whole difference from
    `canonical_source` below, and it is why they are two functions rather than
    one with a flag.
    """
    text = boundaries.text(place, "a container path")
    if ".." in text.split("/") or ":" in text:
        _refuse(f"{what} is not canonical; `..` and the engine's own `:` "
                f"separator are both refused, because a caller writing either "
                f"is asking this adapter to compute a path rather than name "
                f"one", code="path")
    target = os.path.normpath(text)
    if not target.startswith("/"):
        _refuse(f"{what} is {name_value(target)}, which is not an absolute "
                f"path", code="path")
    return target


def canonical_source(place, what):
    """One host path, as the KERNEL would resolve it.

    Review [P1]: containment was decided with `os.path.normpath`, which is a
    string operation. A symlink planted under the writable workspace and
    pointing anywhere at all therefore passed the lexical test, and the closed
    argv handed the engine the symlink spelling -- which the engine then
    resolved against foreign host state. Lexical containment is not mount
    authority, because the party that resolves the path is not this one.

    `realpath` on a path that does not exist yet returns it unchanged, so a
    root the manager has not created yet is still nameable; what it removes is
    the case where something DOES exist and is not what its spelling says.

    The `..` check runs on the SPELLING, before resolution collapses it: a
    caller writing `..` is asking this adapter to compute a path rather than
    name one, and refusing that is cheaper than proving where it landed.
    """
    # A LITERAL LABEL at the owner. The inventory attributes an owned entry by
    # the label written at the site, so a computed one is a boundary it cannot
    # place -- the same correction `certified_agent_session_profile` was made
    # for. `what` still names the caller's own noun in the refusals below,
    # where it says WHICH path disagreed rather than what the rule is called.
    text = boundaries.text(place, "a host path")
    if not text.startswith("/"):
        _refuse(f"{what} is {name_value(text)}, which is not an absolute "
                f"path; the engine would resolve it somewhere this manager "
                f"did not choose", code="path")
    if ".." in text.split("/"):
        _refuse(f"{what} traverses with `..`; a canonical path is what this "
                f"adapter mounts", code="path")
    if ":" in text:
        _refuse(f"{what} carries a colon, which is the engine's own "
                f"separator", code="path")
    return os.path.realpath(text)


def _roots(assignment_roots, posture):
    """The assignment's own roots, and the posture that decides which apply."""
    boundaries.text(posture, "a worker posture")
    if posture not in POSTURES:
        _refuse(f"{name_value(posture)} is not a worker posture; it is one of "
                f"{', '.join(POSTURES)}")
    # THE MANAGER'S OWN PROOF SURVIVES TO THE USE, when there is one.
    #
    # W39358 review [P1]: every caller flattened `AllocatedRoots` to a plain
    # `dict` because the document check below refuses anything carrying
    # behaviour -- and the flattening threw away exactly the fact worth
    # keeping. `AllocatedRoots` is minted ONLY by `assignment_workspace` and
    # `adopted_assignment_workspace`, both of which prove each root is a real
    # directory of this attempt's own, not a link, resolving to its own path
    # under the configured store. A caller cannot construct one and cannot
    # retarget one.
    #
    # So a nominal answer is ADOPTED rather than re-derived: canonicalizing it
    # again would resolve the pathname a second time, which is the
    # check-then-open interval this correction exists to close. A plain
    # mapping is still accepted and still proved here, because callers outside
    # the allocation path legitimately have one.
    if type(assignment_roots) is workspaces.AllocatedRoots:
        # RETURNED AS ITSELF, not copied. Review 2026-08-30T19:10:03Z: my first
        # cut preserved the VALUES and dropped the type, so the adapter held a
        # plain mapping and `run_vector` re-entered here with it -- and
        # re-entry took the canonicalizing branch, which is the very
        # re-resolution this was meant to remove. Provenance that survives one
        # call and not the next is not provenance.
        real = assignment_roots
    else:
        taken = boundaries.document(assignment_roots,
                                    "the assignment's roots",
                                    required=ROOT_NAMES)
        real = {name: canonical_source(taken[name], f"the {name} root")
                for name in ROOT_NAMES}
    # NO ROOT CONTAINS ANOTHER. Review: with `workspace` beneath `inputs`, a
    # source inside both has no unique posture authority -- `_mounts` would
    # classify it by whichever root matched first, and whether it may be
    # WRITTEN would depend on that order. Ambiguity about writability is not a
    # thing this adapter may resolve by iteration order.
    for name, place in real.items():
        for other, elsewhere in real.items():
            if other != name and _within(place, elsewhere):
                _refuse(f"the {name} root {name_value(place)} lies inside the "
                        f"{other} root {name_value(elsewhere)}; a source "
                        f"inside two roots has no unique posture authority",
                        code="path")
    return real, posture


def _within(child, parent):
    """Strictly inside, or the root itself -- and never merely sharing a
    prefix, because `/srv/work-2` starts with `/srv/work` and is not in it."""
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def _mounts(mounts, roots, posture):
    """Canonical, absolute, non-overlapping mount sources.

    A mount is how the manager's own material reaches a worker, so this is the
    boundary where "the workspace" and "the authority's database" are told
    apart. Relative sources, forbidden system paths and duplicate targets all
    refuse.
    """
    taken = []
    seen = set()
    permitted = MOUNTABLE[posture]
    if mounts and not permitted:
        _denied(f"a {posture} container mounts nothing; it has no assignment, "
                f"no workspace and no output, and one that could see the "
                f"inputs would be the promotion the two-container topology "
                f"exists to prevent")
    for mount in mounts:
        one = boundaries.document(mount, "a runtime mount",
                                  required=("source", "target", "writable"))
        source = canonical_source(one["source"], "a mount source")
        # ONE RULE, AT ONE OWNER. The spelling is checked before `normpath`
        # can erase it: `normpath` ran first here once, so the `..` test could
        # never see traversal that normalization had already consumed -- and a
        # workspace requested at `/workspace/../etc` was accepted and emitted
        # as `target=/etc`, moving the assignment's WRITABLE bind over the
        # image filesystem.
        #
        # W19784 third review [P1] found the same erasure in the manager's own
        # pre-journal check, written as a second copy of this rule. It is now
        # `canonical_target` and there is one of it.
        target = canonical_target(one["target"], "a mount target")
        # PROVED TO BE OURS, rather than proved not to be one of theirs.
        under = [name for name in permitted if _within(source, roots[name])]
        if not under:
            _denied(f"a mount names {name_value(source)}, which is not this "
                    f"assignment's material; a {posture} container may mount "
                    f"only {', '.join(permitted)} or a descendant of one")
        if type(one["writable"]) is not bool:
            _refuse(f"a mount says it is writable {name_value(one['writable'])}"
                    f"; that is a yes or a no")
        if one["writable"] and under[0] not in WRITABLE.get(posture, ()):
            _denied(f"a mount asks to write {name_value(source)}; a "
                    f"{posture} container writes only under its workspace, "
                    f"and delivered inputs are evidence rather than scratch")
        if target in seen:
            _refuse(f"two mounts land on {name_value(target)}; the second "
                    f"would hide the first")
        # NEITHER SIDE MAY CONTAIN THE OTHER. Equal targets hide; NESTED ones
        # alias -- the inner mount shadows part of the outer, and which of the
        # two a path inside the container reaches depends on the engine's own
        # ordering rather than on anything this manager decided. Nested
        # SOURCES are the same question on the host: one mount would expose a
        # subtree of another under a second name and a possibly different
        # writability.
        for before_source, before_target, _writable in taken:
            if _within(source, before_source) or _within(before_source, source):
                _refuse(f"mount sources {name_value(before_source)} and "
                        f"{name_value(source)} contain one another; one mount "
                        f"would expose a subtree of the other under a second "
                        f"name", code="path")
            if _within(target, before_target) or _within(before_target, target):
                _refuse(f"mount targets {name_value(before_target)} and "
                        f"{name_value(target)} contain one another; the inner "
                        f"one would shadow part of the outer", code="path")
        seen.add(target)
        taken.append((source, target, one["writable"]))
    return taken


def _credential_mounts(pairs):
    """W6634: the delivered credential files, as read-only binds.

    A SEPARATE OWNER FROM `_mounts`, and the separation is the whole point.
    `_mounts` admits a source only because this manager created the assignment
    ROOT it lives under -- that is the posture contract, and W15232 has just
    finished removing a third root from it. A credential is not assignment
    material and must not become a third mountable root: it is delivered at a
    FIXED path of this contract's choosing, from a volatile root
    `credentials.py` owns outright.

    So the rules here are that contract's, not the posture's: every target is
    an entry of `CREDENTIAL_ROOT`, every source is inside the volatile root
    that produced it, and readonly is not a parameter.
    """
    taken = []
    seen = set()
    if len(pairs) > credentials.MAX_SLOTS:
        _denied(f"a delivery mounts at most {credentials.MAX_SLOTS} "
                f"credential slots; this one names {len(pairs)}")
    for pair in pairs:
        if type(pair) not in (list, tuple) or len(pair) != 2:
            _refuse(f"a credential mount is a source and a target; this is "
                    f"{name_value(pair)}")
        source = canonical_source(pair[0], "a credential mount source")
        target = boundaries.text(pair[1], "a credential mount target")
        head, _, slot = target.rpartition("/")
        if head != credentials.CREDENTIAL_ROOT:
            _denied(f"a credential mount lands on {name_value(target)}; the "
                    f"worker sees credentials only as entries of "
                    f"{credentials.CREDENTIAL_ROOT}, which is a constant of "
                    f"this contract rather than an operand")
        # THE SLOT'S OWN GRAMMAR, applied to the container side too, and
        # applied by the module that OWNS it rather than restated here. A
        # target whose last segment could name something else is a target this
        # adapter would be computing rather than naming.
        credentials.slot_name(slot)
        if os.path.basename(source) != slot:
            _denied(f"a credential mount exposes {name_value(source)} as "
                    f"{name_value(target)}; a slot is delivered under its own "
                    f"name, and a file renamed on the way in is one nobody "
                    f"can trace back to what was authorized")
        if target in seen:
            _refuse(f"two credential mounts land on {name_value(target)}; the "
                    f"second would hide the first")
        seen.add(target)
        taken.append((source, target))
    return tuple(taken)


# W26291: THE REFERENCE WORKER'S LAUNCH DOCUMENT, and it is a MOUNT rather
# than an environment.
#
# W6636's composition found that this adapter delivered nothing the reference
# worker needed, so every execution container it started from the reference
# image exited at once with no frame -- two closed components that could not
# meet. The first correction delivered four `BATON_WORKER_*` values as `--env`
# arguments and the dossier SUPERSEDED it before acceptance: one versioned
# document at a fixed read-only path, with no environment fallback and no
# compatibility path.
#
# NOT IN THE FROZEN `runtimeStartBody`, which has `additionalProperties: false`
# and no launch member. This is a manager/adapter seam rather than protocol
# state, which is what the finding says it is -- so the delivery is typed at
# `launch.py` and this boundary composes exactly one mount out of it.
#
# THE TARGET IS THIS CONTRACT'S CONSTANT and never an operand. `launch.py` owns
# it, the worker reads it, and the pair this adapter is handed is a source and
# that constant -- there is no caller-selected locator to point a container at
# something else.


def _selected_scratch(identity):
    """The tmpfs operands a runtime holding a layout selection gets.

    W325695 review 2026-10-28T17-58-14Z [2]: "Mount creation does not carry
    the root identity or mode it promises." It did not. The worker's
    `_proved_root` refuses a root whose mode is not 0700 or whose owner is not
    the selection's uid AND gid -- and the composed operands carried only
    `rw,noexec,nosuid,nodev,size`, so every one of those checks was being
    asked of a root nothing had been told to create that way. Setting the
    process `--user` is not a declaration of filesystem-root ownership, and
    the image's root-owned 0755 MOUNTPOINT is not the mounted root: a fresh
    tmpfs gets its own root inode with its own mode and owner.

    SO THE FACTS THE WORKER CHECKS ARE THE FACTS THE ENGINE IS ASKED FOR,
    `uid`, `gid` and `mode` on each of the four roots, from the SAME minted
    identity this vector composes into `--user` and the same
    `source_boundary.VERIFIER_MODE` the document names. The check is not
    weakened anywhere; the creation is completed.

    `/tmp` AND `/dev/shm` KEEP THEIR OWN SPELLING, with no identity options:
    they are the ordinary shared scratch every runtime has always had, their
    legacy mode is what tools expect of `/tmp`, and narrowing them here would
    be a change nobody selected riding along with this one.
    """
    composed = []
    private = {target for _name, target, _size
               in source_boundary.VERIFIER_ROOTS}
    for target, size in source_boundary.SELECTED_SCRATCH_MOUNTS:
        held = f"{target}:rw,noexec,nosuid,nodev,size={size >> 20}m"
        if target in private:
            held += (f",uid={identity.uid},gid={identity.gid}"
                     f",mode={source_boundary.VERIFIER_MODE:04o}")
        composed.append(held)
    return tuple(composed)


def _launch_mount(pair):
    """The one read-only bind a launch delivery authorizes.

    THE SAME SHAPE `_credential_mounts` HAS, and for the same reason. What
    crosses to the ADAPTER is a typed capability -- a path operand would be the
    caller-selected locator the fixed target exists to remove, and a mapping
    would be the environment channel this Work replaced wearing a different
    name. What crosses to THIS function, which composes argv and nothing else,
    is the pair that capability answered with, owned here exactly as a
    credential delivery's pairs are.
    """
    if type(pair) not in (list, tuple) or len(pair) != 2:
        _refuse(f"a launch mount is a source and a target; this is "
                f"{name_value(pair)}")
    source = canonical_source(pair[0], "a launch document source")
    target = boundaries.text(pair[1], "a launch document target")
    if target != launch.LAUNCH_TARGET:
        _denied(f"a launch delivery lands on {name_value(target)}; the worker "
                f"reads its launch document at "
                f"{name_value(launch.LAUNCH_TARGET)}, which is a constant of "
                f"this contract rather than an operand")
    # A REGULAR FILE, PROVED HERE. A directory bound over the worker's fixed
    # document path is a path the worker cannot read a document out of, and a
    # link is a source this manager would be resolving on the worker's behalf.
    # `canonical_source` already resolved it, so this is the object that will
    # actually be mounted.
    if not os.path.isfile(source):
        _refuse(f"a launch delivery names {name_value(source)}, which is not "
                f"a regular file; the worker's launch document is one "
                f"document at one path", code="path")
    return source, target


def _layout_mount(delivered):
    """The one read-only bind a verifier-layout delivery authorizes.

    A TYPED DELIVERY AND NEVER A PAIR, which is where this deliberately
    differs from `_launch_mount`: the launch document's pair comes off a
    `LaunchDelivery` the adapter already holds, and this one is composed from
    the delivery itself because `run_vector` has a PROOF to make about the
    document -- that its uid/gid is the identity being composed into `--user`
    -- and a pair of paths carries no document to prove anything about.
    """
    if type(delivered) is not source_boundary.LayoutDelivery:
        _refuse(f"a verifier-layout delivery is one this manager "
                f"materialized; this is {name_value(delivered)}")
    pair = delivered.mount()
    source = canonical_source(pair[0], "a verifier-layout document source")
    target = boundaries.text(pair[1], "a verifier-layout document target")
    if target != source_boundary.LAYOUT_TARGET:
        _denied(f"a verifier-layout delivery lands on {name_value(target)}; "
                f"the worker reads its trusted layout selection at "
                f"{name_value(source_boundary.LAYOUT_TARGET)}, which is a "
                f"constant of this contract rather than an operand")
    if not os.path.isfile(source):
        _refuse(f"a verifier-layout delivery names {name_value(source)}, "
                f"which is not a regular file; the trusted layout selection "
                f"is one document at one path -- a directory bound over it is "
                f"a path no document can be read from, and a link is a source "
                f"this manager would be resolving on the worker's behalf",
                code="path")
    return source, target


def _exchange_mounts(exchange_delivered):
    """The TWO binds an exchange delivery authorizes, and nothing else.

    W81857. THE TARGETS ARE THIS CONTRACT'S CONSTANTS and never operands, for
    the same reason the launch document's is: a target a caller could vary is a
    container pointed at something else. What crosses to this function is the
    triple set the typed capability answered with, owned here exactly as a
    credential delivery's pairs are.

    THE DIRECTION IS PART OF THE TARGET, and that is the whole safety property.
    The command namespace is read-only because a worker that could rewrite its
    own command could change what it was asked to do between reading it and
    publishing a receipt for it; the event namespace is writable because a
    worker that cannot write cannot answer. A delivery asking for either the
    other way round is refused rather than composed.
    """
    if exchange_delivered is None:
        return ()
    if type(exchange_delivered) not in (list, tuple):
        _refuse(f"an exchange delivery is a sequence of binds; this is "
                f"{name_value(exchange_delivered)}")
    wanted = ((exchange.COMMAND_TARGET, False), (exchange.EVENT_TARGET, True))
    if len(exchange_delivered) != len(wanted):
        _denied(f"an exchange delivery is exactly "
                f"{name_value(exchange.COMMAND_TARGET)} read-only and "
                f"{name_value(exchange.EVENT_TARGET)} writable; this names "
                f"{len(exchange_delivered)} binds")
    composed = []
    for one, (target, writable) in zip(exchange_delivered, wanted):
        if type(one) not in (list, tuple) or len(one) != 3:
            _refuse(f"an exchange bind is a source, a target and a direction; "
                    f"this is {name_value(one)}")
        source = canonical_source(one[0], "an exchange delivery source")
        if boundaries.text(one[1], "an exchange delivery target") != target:
            _denied(f"an exchange delivery lands on {name_value(one[1])}; the "
                    f"worker reads its command at "
                    f"{name_value(exchange.COMMAND_TARGET)} and answers under "
                    f"{name_value(exchange.EVENT_TARGET)}, which are "
                    f"constants of this contract rather than operands")
        if one[2] is not writable:
            _denied(f"an exchange delivery asks for {name_value(target)} "
                    f"writable={name_value(one[2])}; the command namespace is "
                    f"read-only and the event namespace is writable, and "
                    f"neither direction is a parameter a caller may relax")
        # A DIRECTORY, PROVED HERE. A regular file bound over either fixed
        # target is a namespace neither end can enumerate, and a link is a
        # source this manager would be resolving on the worker's behalf.
        # `canonical_source` already resolved it, so this is the object that
        # will actually be mounted.
        if not os.path.isdir(source):
            _refuse(f"an exchange delivery names {name_value(source)}, which "
                    f"is not a directory; each half of the exchange is one "
                    f"namespace at one path", code="path")
        composed.append((source, target, writable))
    return tuple(composed)


def _log_mounts(logs_delivered):
    """THE ONE bind an attempt-log delivery authorizes, and nothing else.

    W198667. The owner selected durable raw output for these private
    development deployments, and a stream that is discarded cannot be captured
    later -- so the room has to be mounted when the container is created, like
    every other namespace a worker writes.

    A SEPARATE OWNER FROM `_exchange_mounts`, and the separation is the point
    of the whole delivery: the exchange carries PROTOCOL documents this manager
    reads as receipts, states and terminals, and this carries RAW OUTPUT that
    nothing in this manager ever reads to decide anything. One target for each,
    both constants of their own contract rather than operands.

    WRITABLE, NECESSARILY. A worker that cannot write its log cannot leave the
    evidence this exists for; that is the same reason the event namespace is
    writable and the command namespace is not.
    """
    if logs_delivered is None:
        return ()
    if type(logs_delivered) not in (list, tuple) or len(logs_delivered) != 1:
        _denied(f"an attempt-log delivery is exactly one writable bind at "
                f"{name_value(attempt_logs.LOG_TARGET)}; this names "
                f"{name_value(logs_delivered)}")
    one = logs_delivered[0]
    if type(one) not in (list, tuple) or len(one) != 3:
        _refuse(f"an attempt-log bind is a source, a target and a direction; "
                f"this is {name_value(one)}")
    source = canonical_source(one[0], "an attempt-log delivery source")
    if boundaries.text(one[1], "an attempt-log delivery target") \
            != attempt_logs.LOG_TARGET:
        _denied(f"an attempt-log delivery lands on {name_value(one[1])}; the "
                f"worker writes its raw output under "
                f"{name_value(attempt_logs.LOG_TARGET)}, which is a constant "
                f"of this contract rather than an operand")
    if one[2] is not True:
        _denied(f"an attempt-log delivery asks for "
                f"{name_value(attempt_logs.LOG_TARGET)} "
                f"writable={name_value(one[2])}; a worker that cannot write "
                f"its log cannot leave the evidence this delivery exists for")
    if not os.path.isdir(source):
        _refuse(f"an attempt-log delivery names {name_value(source)}, which "
                f"is not a directory; the room is one namespace at one path",
                code="path")
    return ((source, attempt_logs.LOG_TARGET, True),)


# 05R: THE REMEDY EVERY REFUSAL OF A DELIVERED SCRATCH STATES. Nothing an
# operator can run supplies or repairs the bind: the directory and the
# verifier's directory in it are made by the manager's own delivery, so the
# sentence says that no command exists and names what produces the delivery.
def _no_command(refusal, remedy):
    """05R round 4 (G3a): the same refusal, carrying its remedy as a
    structured exit too (`[{label, command, text}]`): no supported
    command exists, so `command` is None and `text` is the
    sentence it states."""
    return attach(refusal, [exit("none", None, remedy)])


_SCRATCH_REMEDY = (
    "No supported command fixes this: the composition that starts this "
    "runtime must pass, as the adapter's `scratch_delivery`, the attempt "
    "scratch that `temp_space.deliver` prepared (the provisioned directory "
    "holding the verifier's temp directory)")


def _scratch_mount(scratch_delivered):
    """THE ONE writable disk-backed scratch bind, per attempt, or nothing.

    W202663, owner 2026-09-21T05:53:07Z ("I approve spare mount"). The
    verifier runs REAL deployment-setup tests inside the container, and
    those tests refuse a fixture root that is inside the checkout or on a
    memory filesystem -- and Job2 measured that this container offers no
    compliant place at all: the rootfs is read-only, `/tmp` and `/dev/shm`
    are tmpfs, and the one writable disk mount IS the checkout for the
    line profile. This delivery is the correction: one directory the
    MANAGER allocated in the attempt's own assignment home (real storage,
    outside every checkout), seen by exactly this attempt at the constant
    target below. One backing disk serves every attempt's isolated
    directory, which is the owner's own wording.

    A CONSTANT TARGET, like the launch, exchange and log families: a path a
    plan could vary is a path a runtime can be pointed at wrongly. The
    owner named `/scratch` as a suggested spelling; this adopts it as the
    contract constant.

    NOT `SCRATCH_MOUNTS`' tmpfs scratch: that is bounded PRIVATE memory
    that dies with the container. This is disk-backed per-attempt capacity
    that lives in the assignment home and follows the assignment's own
    retention/cleanup disposition -- which is why it is a delivery a caller
    composes, never a default.
    """
    if scratch_delivered is None:
        return ()
    try:
        source = canonical_source(scratch_delivered,
                                  "an attempt-scratch delivery source")
    except ContractRefusal as refused:
        # 05R round 3 (G3): THE SHARED PATH OWNER SAYS WHAT IS WRONG AND NO
        # MORE (a relative path, a `..`, a colon, a non-text value). This
        # delivery's own remedy is stated on every one of them, as on the
        # two refusals below: no command fixes a wrong delivery.
        raise _no_command(ContractRefusal(refused.category, refused.code,
                                          refused.message + ". " + _SCRATCH_REMEDY), _SCRATCH_REMEDY) from refused
    if not os.path.isdir(source):
        raise _no_command(ContractRefusal("integrity", "path", f"an attempt-scratch delivery names {name_value(source)}, "
                f"which is not a directory; the scratch is one namespace at "
                f"one path. " + _SCRATCH_REMEDY), _SCRATCH_REMEDY)
    # 05J: AND THE VERIFIER'S DISK TMPDIR, always, from the directory the
    # temp-space delivery made. Absent is a refusal, never an omission: a
    # worker started without it would have no disk TMPDIR for verification.
    #
    # 05S (review r5 finding 7): INVALID (something that is not a directory
    # holds the name) and MISSING each say which they are, and both name the
    # one exit there is (`temp_space.VERIFIER_EXIT`).
    # 07X: every `VERIFIER_DIRECTORIES` entry, each at its own target.
    from .temp_space import VERIFIER_DIRECTORIES, _verifier_refusal
    mounts = [(source, SCRATCH_TARGET, True)]
    for directory, target in zip(VERIFIER_DIRECTORIES, VERIFIER_TARGETS, strict=True):
        verifier = os.path.join(source, directory)
        if os.path.lexists(verifier) and (os.path.islink(verifier) or not os.path.isdir(verifier)):
            raise _verifier_refusal(f"an attempt-scratch delivery {name_value(source)} holds something that is not a directory at its "
                                   f"verifier temp directory {directory}, so this start is refused rather than composed "
                                   f"without the verifier's disk TMPDIR")
        if not os.path.isdir(verifier):
            raise _verifier_refusal(f"an attempt-scratch delivery {name_value(source)} carries no verifier temp directory "
                                   f"{directory}; the temp-space delivery makes it before any runtime starts, so this "
                                   f"start is refused rather than composed without it")
        mounts.append((verifier, target, True))
    return tuple(mounts)


def _source_mount(source_delivered, assigned, roots):
    """W71917: THE NOMINATED SOURCE, read-only, ON TOP OF the input root.

    A SEPARATE OWNER FROM `_mounts`, and the separation is the same one
    `_credential_mounts` was given. `_mounts` admits a source only because this
    manager CREATED the root it lives under; a nominated source is by
    definition material this manager did not create and did not read, so it can
    never satisfy that rule and must not be made to. What authorizes it instead
    is the typed capability: `source_boundary.compose_source_boundary` proved
    the directory, proved it is outside this manager's own roots in both
    directions, and established the mountpoint this lands on.

    NESTING IS REQUIRED HERE AND REFUSED EVERYWHERE ELSE, which is worth
    saying out loud because it inverts the rule the other three families are
    under. A credential, launch or exchange target nested inside an assignment
    mount is an accident -- two deliveries and nobody deciding which the worker
    reads. This one is the DESIGN: the mountpoint is an empty directory this
    manager created inside the input root precisely so the bind lands there, and
    the input root is read-only, so the deeper mount is the only thing at that
    path a worker can see and neither bind is writable.

    So the proof is the inverse: the target must be strictly inside a
    NON-WRITABLE assignment mount. A nominated source landing inside the
    writable workspace would be a read-only tree the worker could reach around
    by writing its parent, and one landing under no assignment mount at all
    would be a bind onto the image filesystem.

    AND THE BOUNDARY MUST BE THIS ASSIGNMENT'S, which the target rules alone
    cannot decide. W71917's second review [P1]: a boundary genuinely composed
    against attempt A was accepted by a start vector carrying attempt B's
    genuinely allocated roots, and because B's workspace was the directory
    nominated for A, the same host directory reached the container writable at
    `/output` and read-only at `/input/source`. Every rule above passed --
    the target is the constant, it is inside a read-only assignment mount,
    the capability is typed and this manager minted it -- because none of them
    asks WHOSE assignment it was proved over. A capability is provenance about
    one attempt, so the roots it was proved against are compared here against
    the roots this start is composing, and the read-only claim stops being
    conditional on two callers agreeing.
    """
    if source_delivered is None:
        return ()
    if type(source_delivered) is not source_boundary.SourceBoundary:
        _denied(f"a nominated source delivery is the boundary this manager "
                f"composed; this is {name_value(source_delivered)}")
    workspace = os.path.realpath(roots["workspace"])
    if source_delivered.workspace != workspace:
        _denied(f"the nominated source boundary was proved over the workspace "
                f"{name_value(source_delivered.workspace)} and this start "
                f"composes {name_value(workspace)}; a boundary belongs to the "
                f"one assignment it was proved for, and another attempt's "
                f"roots would bind a source nobody proved against them")
    mountpoint = os.path.join(os.path.realpath(roots["inputs"]),
                              source_boundary.SOURCE_NAME)
    if source_delivered.mountpoint != mountpoint:
        _denied(f"the nominated source boundary lands on "
                f"{name_value(source_delivered.mountpoint)} and this start's "
                f"input root establishes {name_value(mountpoint)}; the "
                f"mountpoint is a directory this manager created inside one "
                f"assignment's input root and is not another assignment's to "
                f"bind over")
    triples = source_boundary.boundary_mounts(source_delivered)
    composed = []
    for one in triples:
        if one[2] is not False:
            # UNREACHABLE FROM `boundary_mounts`, WHICH IS WHY IT IS HERE.
            # This family composes exactly the read-only half; the writable
            # workspace reaches the argv through `mounts`, where the posture
            # rules already decide writability. A capability answering
            # otherwise is a capability that changed underneath us.
            continue
        source = canonical_source(one[0], "a nominated source")
        target = canonical_target(one[1], "a nominated source target")
        if target != source_boundary.SOURCE_TARGET:
            _denied(f"a nominated source lands on {name_value(target)}; the "
                    f"worker reads its Work at "
                    f"{name_value(source_boundary.SOURCE_TARGET)}, which is a "
                    f"constant of this contract rather than an operand")
        if not os.path.isdir(source):
            _refuse(f"a nominated source names {name_value(source)}, which is "
                    f"not a directory; the Work a worker is given is one tree "
                    f"at one path", code="path")
        # EQUAL FIRST, CONTAINING SECOND, and the order matters because
        # `_within` here answers True for both. An assignment mount already AT
        # this target would be hidden by a second bind on the same path -- the
        # duplicate-target rule the other families are under -- while one
        # merely CONTAINING it is the arrangement this family exists to
        # compose. Folding them together would read a collision as the design.
        for _source, taken, _writable in assigned:
            if taken == target:
                _denied(f"a nominated source lands on {name_value(target)}, "
                        f"which this assignment already mounts at exactly "
                        f"that path; the second bind would hide the first and "
                        f"neither this manager nor the engine says which the "
                        f"worker reads")
        over = [taken for _source, taken, writable in assigned
                if not writable and taken != target and _within(target, taken)]
        if not over:
            _denied(f"a nominated source lands on {name_value(target)}, which "
                    f"is inside no read-only mount of this assignment; the "
                    f"mountpoint is a directory this manager established "
                    f"inside the input root, and a bind anywhere else would "
                    f"land on the image filesystem or under something the "
                    f"worker may write")
        composed.append((source, target, False))
    return tuple(composed)


def _integration_mounts(integration_delivered, posture=None, others=()):
    """W110934: THE FENCED INTEGRATION FAMILY, three fixed binds and no fourth.

    A SEPARATE OWNER FROM `_mounts`, for `_source_mount`'s reason one step
    further out. `_mounts` admits a bind only because this manager created the
    root it lives under, and confines every one to `inputs` and `workspace`
    with only the second writable. An integration needs a namespace the runtime
    writes at a fixed path outside both, and a canonical target this manager
    did NOT create -- so it can never satisfy that rule and must not be made
    to. The measured baseline is three `policy/denied` refusals, one per
    namespace.

    THE IMPORT IS INSIDE THE FUNCTION AND THAT IS NOT STYLE. `integration`
    imports `worker_manager.attempts` and `workspaces`, so a module-scope
    import here is a cycle rather than merely an eager graph -- confirmed by
    reading both packages' import lists, not assumed. Resolving at the use
    point is what keeps a partially initialized `worker_manager` importable in
    either order.

    WHAT AUTHORIZES IT IS THE TYPED CAPABILITY and nothing else: the boundary
    proved the live grant, the published assignment, the retained binding and
    every directory's device and inode. There is no path from a mapping, a
    triple or a caller-authored writable flag to a bind here.
    """
    if integration_delivered is None:
        return ()
    from ..integration import oci_delivery

    if type(integration_delivered) is not oci_delivery.IntegrationMountBoundary:
        _denied(f"an integration delivery is the mount boundary this manager "
                f"composed; this is {name_value(integration_delivered)}")
    # EXECUTION POSTURE, LIKE EVERY OTHER MOUNT FAMILY. Review
    # 2026-09-07T16-04-48Z [P1]: this family was appended independently of the
    # posture restrictions, so a CONSENT runtime -- which mounts nothing, holds
    # no supplementary group and exists to be asked a question -- was started
    # with a writable result namespace and a writable canonical target. A
    # consent container with write access to the canonical target is the
    # opposite of what that posture means.
    if posture != "execution":
        _denied(f"an integration delivery is composed for an execution "
                f"runtime and this start is {name_value(posture)}; a consent "
                f"runtime mounts nothing, and a writable target behind one "
                f"would be a grant with no execution to justify it")
    composed = []
    for source, target, writable in oci_delivery.boundary_mounts(
            integration_delivered):
        composed.append((canonical_source(source, "an integration mount"),
                         canonical_target(target, "an integration mount "
                                                  "target"),
                         writable))
    # THE THREE CONTAINER PATHS ARE READ FROM THEIR OWNERS AND COMPARED, not
    # trusted from what the boundary answered. The boundary is this manager's
    # own capability, so the check is cheap; what it buys is that a future
    # change to either module's constants cannot silently move a mount.
    fixed = (oci_delivery.runtime.ASSIGNMENT_TARGET,
             oci_delivery.runtime.RESULT_TARGET, oci_delivery.TARGET_TARGET)
    if tuple(one[1] for one in composed) != fixed:
        _denied(f"an integration delivery composes "
                f"{', '.join(name_value(one[1]) for one in composed)}; the "
                f"three container paths are constants of this contract rather "
                f"than operands")
    # AND NO HOST DIRECTORY IS BOUND TWICE UNDER TWO NAMES. Review [P1]: the
    # container targets are fixed and distinct, which establishes nothing about
    # the HOST -- a start bound one directory writable at `/output` and
    # writable at `/target`, with the ordinary workspace rules applying to one
    # of those names and none of them applying to the other. The comparison is
    # over host paths, in both containment directions, against every family
    # already in this vector.
    oci_delivery._no_overlap(
        [{"host_source": one[0], "container_target": one[1]}
         for one in composed], others)
    return tuple(composed)


# W275774 TOK-4: THE TWO WAYS TO COMPOSE ONE RUNTIME.
#
# `run --detach` creates the container AND runs it in a single engine act, so
# the identity a resource token must be bound to DOES NOT EXIST until the
# process is already running with its mounts present. Review 14:41:35Z put it
# exactly: binding after the reply cannot retroactively prevent pre-binding
# effects, and a worker that politely waits for input is worker cooperation
# rather than host exclusion.
#
# `create` composes the SAME vector -- same mounts, same restrictions, same
# labels, same user -- and leaves it inert. Nothing in it can touch the
# resource, because no process exists to touch it. That is what makes a
# pre-effect binding expressible at all: the host itself, not the worker,
# withholds the effect until a second act asks for it.
ACTIVATE_IMMEDIATELY = "immediate"
ACTIVATE_DEFERRED = "deferred"
ACTIVATIONS = {ACTIVATE_IMMEDIATELY: ("run", "--detach"),
               ACTIVATE_DEFERRED: ("create",)}


def activation_vector(engine, *, runtime_id):
    """The second act: run what `ACTIVATE_DEFERRED` composed and left inert.

    Deliberately tiny and deliberately separate. Everything that decides what
    this container IS was decided and journalled before it existed; this only
    asks the engine to run the thing already bound by name.
    """
    engine = _engine(engine)
    boundaries.identity(runtime_id, "a created runtime id")
    return [engine, "start", runtime_id]


def _provider_home_boundary(delivery):
    try:
        return delivery.boundary()
    except (ValueError, OSError) as failure:
        _denied("provider home boundary is unproved: " + type(failure).__name__)


def run_vector(engine, *, image_digest, labels, assignment_roots, posture,
               mounts=(), credentials_delivered=(), launch_delivered=None,
               layout_delivered=None,
               exchange_delivered=None, source_delivered=None,
               logs_delivered=None, scratch_delivered=None,
               integration_delivered=None, context_delivered=None, provider_home_delivered=None, provider_selection=None,
               name, workspace_group=None, network=NETWORK_NONE,
               interactive=False, activation=ACTIVATE_IMMEDIATELY, resource_caps=None):
    """The closed argv that STARTS one runtime, restrictions and all.

    The image is named BY DIGEST. A tag is a name somebody can move, and a
    runtime started from a moved tag is a runtime nobody can say the contents
    of afterwards -- which makes every digest the assignment records a
    description of something else.
    """
    engine = _engine(engine)
    boundaries.text(image_digest, "an image digest")
    # LOWER-CASE HEX, and the length alone was not enough: an upper-case
    # digest is the same 71 characters and a different string, so two spellings
    # of one image would be two images to every comparison downstream.
    if not _IMAGE.match(image_digest):
        _refuse(f"{name_value(image_digest)} is not a sha256 image digest; a "
                f"runtime is started from an image this manager can name "
                f"exactly", code="digest")
    boundaries.identity(name, "a runtime name")
    # THE ONE LINE THE ACTIVATION CHOICE CHANGES, and it changes nothing else
    # on purpose: a deferred vector that differed from the immediate one in any
    # other respect would mean the container a token was bound to is not the
    # container that later runs.
    boundaries.text(activation, "a runtime activation")
    if activation not in ACTIVATIONS:
        _denied(f"{name_value(activation)} is not a runtime activation; a "
                f"runtime activation is one of "
                f"{', '.join(sorted(ACTIVATIONS))}")
    argv = [engine, *ACTIVATIONS[activation], "--name", name]
    # W38956: THE CHANNEL, HELD OPEN, and OFF unless a caller asks for it.
    #
    # Without `--interactive` a detached container's stdin is `/dev/null`: the
    # worker reads EOF at once, exits 0 and the container ends. That is the
    # right posture for a runtime nobody is going to speak to, and it is what
    # every accepted case in this campaign asserts -- so it stays the default.
    #
    # With it, PID 1 blocks on a stdin the daemon holds, the runtime stays up,
    # and `exec_vector` below opens the worker-entry conversation against it.
    # A start that composes this and is then never spoken to HANGS rather than
    # exiting, which is a real difference and is why it is never composed on
    # a caller's behalf.
    if interactive is True:
        argv.append("--interactive")
    elif interactive is not False:
        _refuse(f"an interactive channel is asked for or it is not; this is "
                f"{name_value(interactive)}")
    # THE CONFIGURED WORKSPACE GROUP, AS A SUPPLEMENTARY GROUP.
    #
    # W33936, approver ruling M34916.  The container's fixed 65532 is not this
    # manager's uid, so an engine-writable workspace bind was denied by
    # ordinary permissions and the worker could not write the outputs it is
    # required to declare.
    #
    # `--group-add`, AND THE PRIMARY IDENTITY IS UNTOUCHED.  My rejected cut
    # composed `--user 65532:<gid>`, which changes the pinned runtime identity
    # W6632 fixes and W6633's image asserts alongside it -- and it inherited
    # whatever group the workspace happened to carry, measured to be a user's
    # LOGIN group.  Measured against a real daemon, the supplementary form
    # leaves `uid_gid` at exactly `[65532, 65532]` and adds the group beside
    # it, which is the whole difference between the two.
    #
    # AN OPERAND RATHER THAN A `stat` HERE, and an earlier cut got that wrong
    # by reading the directory inside this function: every one of W6632's
    # vector cases broke, because a vector is provable without a filesystem.
    # The group is deployment CONFIGURATION and is validated by
    # `workspaces.check_workspace_group`, which refuses gid 0, a gid this
    # manager does not hold, and anything that is not a group id -- and which
    # has no default at all, because a group inherited from a service
    # directory is not a workspace grant.
    #
    # EXECUTION ONLY.  A consent container mounts nothing, so a group there
    # would be a grant with no object, and the ruling says so in terms.
    #
    # AN UNCONFIGURED EXECUTION REFUSES HERE, and my last cut had this exactly
    # backwards.
    #
    # I argued that composing no group left an unconfigured deployment
    # "unchanged", and that refusing would be this manager failing closed on
    # somebody else's provisioning step.  Review [P0] is right and the argument
    # was wrong: unchanged IS the defect.  A start with no group deterministically
    # produces the container this Work exists to correct -- one that cannot
    # write the workspace it was given -- and calling that a legacy posture
    # makes the correction opt-in.  There is no execution this manager may
    # start without knowing which group the worker holds, so there is no
    # default and no fallback; a deployment that has not provisioned the group
    # is told so before the engine is invoked rather than by a worker failing
    # halfway through its work.
    #
    # CONSENT IS NOT THE SAME QUESTION and is unaffected: it mounts nothing, so
    # a group there would be a grant with no object, and it is refused for that
    # reason rather than permitted for lack of one.
    # THE ONE SUBSTITUTION, at the table rather than after it. Composing the
    # restrictions and then appending a second `--network` would leave two in
    # one vector and let the engine decide which won; replacing the value in
    # place means there is exactly one network in the argv whatever was asked
    # for, and a reader can still see the whole posture in `RESTRICTIONS`.
    network = _network(network)
    # AND THE SECOND SUBSTITUTION, for the same reason and at the same place.
    #
    # W194457, FINDING 2026-09-17: the owner selected a trusted execution
    # identity SHARED by the manager and the worker. The pinned `65532:65532`
    # was written when the two were deliberately different -- which is what
    # made a worker-created `0600` file one this manager could not open, and
    # what made the manager normalize permissions over a whole tree so the
    # worker could write into one it owned. Neither is true under a shared
    # identity, and the earlier rejection of a composed `--user` was made for
    # the split identity this ruling supersedes for THIS path.
    #
    # THE UID IS NOT AN OPERAND. `workspaces.identity_for` derives it from
    # `os.geteuid()` behind the deployment's own minted group, so there is
    # nothing here a caller could have chosen -- which is the property the
    # pinned pair was protecting and is the one kept.
    #
    # A CONSENT RUNTIME KEEPS THE PINNED PAIR. It mounts nothing and writes
    # nothing this manager reads back, so it needs no share in anything and
    # gets none; its identity is unchanged by this Work.
    held, posture = _roots(assignment_roots, posture)
    identity = None
    if posture == "execution" and type(workspace_group) is workspaces.WorkspaceGroup:
        identity = workspaces.identity_for(workspace_group)
    # W325695: THE SELECTED SCRATCH TABLE, OR EXACTLY TODAY'S.
    #
    # Review [3]: the first cut put the four verifier roots and a reduced
    # `/tmp` into `source_boundary.SCRATCH_MOUNTS`, which this table composes
    # for EVERY run -- so an unselected runtime got the new topology with
    # nothing selecting it. The redistribution is now a property of the
    # SELECTION: a runtime with no layout delivery is composed from the legacy
    # table and is argv-identical to today, and one with a delivery gets the
    # selected table whose `/tmp` gives up exactly what the roots take.
    if layout_delivered is not None:
        # THE AGREEMENTS COME FIRST, BEFORE ANY OPERAND IS COMPOSED FROM THE
        # SELECTION, because the scratch table below is composed from the
        # minted identity and a vector that reached that line without one
        # would be building mounts for a runtime it could not describe.
        #
        # EXECUTION ONLY. A consent runtime mounts nothing and runs no
        # verifier, so a layout selection there is a grant with no object --
        # and it has no execution identity for the document to name.
        if posture != "execution":
            _denied(f"a verifier-layout selection is delivered to an "
                    f"execution runtime and this start is "
                    f"{name_value(posture)}; a consent runtime mounts nothing "
                    f"and runs no verifier")
        if identity is None:
            _denied("a verifier-layout selection names this runtime's "
                    "trusted execution identity and this start composes "
                    "none; the deployment's minted workspace group is what "
                    "that identity is derived from")
    selected = (_selected_scratch(identity) if layout_delivered is not None
                else ())
    legacy_scratch = tuple(
        f"{target}:rw,noexec,nosuid,nodev,size={size >> 20}m"
        for target, size in source_boundary.SCRATCH_MOUNTS)
    from ..job_manager import worker_resources
    effective_caps = worker_resources.caps(worker_resources.DEFAULT if resource_caps is None else resource_caps)
    emitted = 0
    for flag, value in RESTRICTIONS:
        if flag == "--tmpfs" and value in legacy_scratch and selected:
            # ONE OPERAND REPLACED IN PLACE, for the reason the `--network`
            # substitution below gives: appending a second `--tmpfs` for the
            # same target would leave two in one vector and let the engine
            # decide which won.
            if emitted < len(selected):
                argv.append(flag)
                argv.append(selected[emitted])
                emitted += 1
                continue
        argv.append(flag)
        if flag == "--memory":
            value = str(effective_caps["memory_bytes"])
        if flag == "--cpus":
            whole, fraction = divmod(effective_caps["cpu_millis"], 1000)
            value = f"{whole}.{fraction:03d}".rstrip("0").rstrip(".")
        if flag == "--network":
            value = network
        if flag == "--user" and identity is not None:
            # THE CHEAP DECLARED CHECK, and it is here because here is where
            # the two spellings could disagree. W194457, owner decision
            # 2026-09-17: the arrangement itself is TRUSTED configuration and
            # is not measured; what is checked is that the argv this manager is
            # about to hand the engine declares the same pair the workspace was
            # created under. No engine round trip, no filesystem, no claim that
            # the mapping was verified -- see
            # `workspaces.SUPPORTED_IDENTITY_MAPPING`.
            value = workspaces.declared_identity_mapping(
                identity, f"{identity.uid}:{identity.gid}")
        if value is not None:
            argv.append(value)
    # AND THE REST OF THE SELECTED TABLE, which is the four private roots.
    # They are appended rather than substituted because the legacy table has
    # no operand for them -- that is what makes them new -- and they are
    # emitted here, inside the restrictions, so a reader meets the whole
    # memory-filesystem posture in one place.
    for one in selected[emitted:]:
        argv += ["--tmpfs", one]
    roots, posture = held, posture
    if posture == "execution":
        if workspace_group is None:
            _denied("an execution runtime is given the deployment's configured "
                    "workspace group and this start names none; without it the "
                    "worker holds no share in its own workspace and cannot "
                    "write the outputs this assignment requires it to declare")
        # THE SAME CAPABILITY AT THE VECTOR, because a vector is composed
        # from operands and this one decides an authorization. Validating an
        # integer here would be validating whatever the caller chose.
        if type(workspace_group) is not workspaces.WorkspaceGroup:
            _denied(f"an execution runtime is given the deployment's "
                    f"configured workspace group, read from this manager's "
                    f"own record; this start names "
                    f"{name_value(workspace_group)}")
        argv += ["--group-add",
                 str(workspaces.check_workspace_group(workspace_group.gid))]
    elif workspace_group is not None:
        _denied("a consent runtime mounts nothing and is given no "
                "supplementary group; a grant with no object is still a grant")
    for key, value in _label_pairs(_labels(labels)):
        argv += ["--label", f"{key}={value}"]
    assigned = _mounts(mounts, roots, posture)
    for source, target, writable in assigned:
        argv += ["--mount",
                 f"type=bind,source={source},target={target},"
                 f"readonly={'false' if writable else 'true'}"]
    # W6634: THE CREDENTIALS, ALWAYS READ-ONLY and always under the fixed
    # root. Composed after the assignment mounts, and refused outright if one
    # of them would contain a delivery -- an assignment mount over
    # `/run/baton/credentials` would decide what the worker reads there, which
    # is the one thing the fixed root exists to take away from it.
    for source, target in _credential_mounts(credentials_delivered):
        for _source, taken, _writable in assigned:
            if taken == target or _within(target, taken):
                _denied(f"a credential mount lands on {name_value(target)}, "
                        f"which this assignment already mounts; the worker "
                        f"would read one of the two and neither this manager "
                        f"nor the engine says which")
        argv += ["--mount",
                 f"type=bind,source={source},target={target},readonly=true"]
    # W26291: THE LAUNCH DOCUMENT, ALWAYS READ-ONLY and always at the fixed
    # target. Composed LAST of the three mount families and refused outright
    # if either of the others would contain it -- an assignment or credential
    # mount over the worker's launch path would decide what the worker reads
    # there, which is the one thing a fixed target exists to take away from
    # everybody else. Read-only is not a parameter: a worker that could
    # rewrite its own launch document could change what it is between reading
    # that document and being asked about it.
    if launch_delivered is not None:
        source, target = _launch_mount(launch_delivered)
        for _source, taken, _writable in assigned:
            if taken == target or _within(target, taken):
                _denied(f"a launch document lands on {name_value(target)}, "
                        f"which this assignment already mounts; the worker "
                        f"would read one of the two and neither this manager "
                        f"nor the engine says which")
        argv += ["--mount",
                 f"type=bind,source={source},target={target},readonly=true"]
    # W325695: THE TRUSTED VERIFIER-LAYOUT SELECTION, ALWAYS READ-ONLY at the
    # fixed target `source_boundary.LAYOUT_TARGET`. The same shape and the
    # same reason as the launch document above: the worker PROVES its verifier
    # roots against this document, so a worker that could rewrite it could
    # name its own roots and the proof would be about whatever it chose. The
    # review asked for the document's "delivery, type, ownership and
    # immutability" to be protected; read-only is the immutability, the
    # regular-file proof is the type, and containment is the delivery.
    #
    # CONTAINMENT IS SYMMETRIC WITH THE LAUNCH DOCUMENT'S, and that symmetry
    # is the point rather than a convenience. The families composed BEFORE
    # this one are checked here; the families composed AFTER it carry this
    # target in their own lists, exactly as they carry the launch document's.
    # A first cut composed the mount here and added it to nobody's list, so
    # an exchange, log, scratch, source, integration or context target could
    # land over the one document the verifier roots are proved against -- a
    # fixed target that only some families respect is not a fixed target.
    if layout_delivered is not None:
        source, target = _layout_mount(layout_delivered)
        selection = layout_delivered.document
        # THE IDENTITY THE DOCUMENT NAMES IS THE IDENTITY THIS ARGV COMPOSES.
        # `identity` is `workspaces.identity_for(workspace_group)` -- the
        # pair written into `--user` a few lines above -- so this is not a
        # second opinion about who the runtime is: it is the one opinion,
        # compared against the document the worker will prove its root
        # OWNERSHIP against. A document naming anybody else describes roots
        # the container cannot own, and the worker would refuse mid-run on
        # ownership rather than here with nothing started.
        # AND THE IDENTITY THE DOCUMENT NAMES IS THE ONE THIS ARGV COMPOSES,
        # which is now also the one the four root operands above were created
        # with -- so the fact the worker proves and the fact the engine was
        # asked for are the same fact, taken from one capability.
        if (selection["uid"], selection["gid"]) != (identity.uid, identity.gid):
            _denied(f"a verifier-layout selection names execution identity "
                    f"{selection['uid']}:{selection['gid']} and this runtime is started "
                    f"as {identity.uid}:{identity.gid}; the verifier proves "
                    f"its roots are owned by the identity the document names, "
                    f"so a document naming another one describes roots this "
                    f"container cannot own")
        if selection["image_digest"] != image_digest:
            _denied(f"a verifier-layout selection is bound to image "
                    f"{name_value(selection['image_digest'])} and this runtime is "
                    f"started from {name_value(image_digest)}; the image's own "
                    f"marker is what the worker proves the selection against, "
                    f"so a selection composed for another image is one no "
                    f"marker in this one will agree with")
        for _source, taken, _writable in assigned:
            if taken == target or _within(target, taken):
                _denied(f"a verifier-layout selection lands on "
                        f"{name_value(target)}, which this assignment already "
                        f"mounts; the worker would prove its verifier roots "
                        f"against one of the two and neither this manager nor "
                        f"the engine says which")
        if launch_delivered is not None:
            taken = _launch_mount(launch_delivered)[1]
            if taken == target or _within(target, taken):
                _denied(f"a verifier-layout selection lands on "
                        f"{name_value(target)}, which this launch delivery "
                        f"already mounts")
        argv += ["--mount",
                 f"type=bind,source={source},target={target},readonly=true"]
    # W81857: THE FILE EXCHANGE, composed after every other family and refused
    # outright if any of them would contain either target. The command
    # namespace is what the manager's authority over this container's work
    # rests on; an assignment, credential or launch mount over it would decide
    # what the worker reads there, which is the one thing a fixed target exists
    # to take away from everybody else.
    for source, target, writable in _exchange_mounts(exchange_delivered):
        for taken in ([one[1] for one in assigned]
                      + [one[1] for one in
                         _credential_mounts(credentials_delivered)]
                      + ([_launch_mount(launch_delivered)[1]]
                         if launch_delivered is not None else [])
                      + ([_layout_mount(layout_delivered)[1]]
                         if layout_delivered is not None else [])):
            if taken == target or _within(target, taken):
                _denied(f"an exchange namespace lands on "
                        f"{name_value(target)}, which this start already "
                        f"mounts; the worker would read one of the two and "
                        f"neither this manager nor the engine says which")
        argv += ["--mount",
                 f"type=bind,source={source},target={target},"
                 f"readonly={'false' if writable else 'true'}"]
    # W198667: THE ATTEMPT'S LOG ROOM, composed after the exchange and refused
    # if any earlier family would contain it. Raw output is neither a result
    # nor a protocol document, and a log landing inside either would be read as
    # the wrong kind of thing by whatever owns that surface.
    for source, target, writable in _log_mounts(logs_delivered):
        for taken in ([one[1] for one in assigned]
                      + [one[1] for one in
                         _credential_mounts(credentials_delivered)]
                      + ([_launch_mount(launch_delivered)[1]]
                         if launch_delivered is not None else [])
                      + ([_layout_mount(layout_delivered)[1]]
                         if layout_delivered is not None else [])
                      + [one[1] for one in
                         _exchange_mounts(exchange_delivered)]):
            if taken == target or _within(target, taken) \
                    or _within(taken, target):
                _denied(f"an attempt-log room lands on {name_value(target)}, "
                        f"which this start already mounts as "
                        f"{name_value(taken)}; raw output and the surface it "
                        f"landed in would each be read as the other")
        argv += ["--mount",
                 f"type=bind,source={source},target={target},"
                 f"readonly={'false' if writable else 'true'}"]
    # W202663: THE ATTEMPT'S DISK-BACKED SCRATCH, composed after the log room
    # and held to the same containment rule in both directions -- scratch is
    # private working capacity, and landing inside any evidence or protocol
    # surface would let a verifier's fixture bytes be read as somebody's
    # record. EXECUTION ONLY: a consent runtime mounts nothing, and a scratch
    # there would be a grant with no object.
    if scratch_delivered is not None and posture != "execution":
        _denied("an attempt-scratch delivery is composed for an execution "
                "runtime and this start is "
                + name_value(posture) + "; a consent runtime mounts nothing")
    # 05R: AND AN EXECUTION START WITHOUT IT IS REFUSED, for every role. The
    # scratch bind carries the attempt's disk TMPDIR and `_scratch_mount` adds
    # the verifier's bind from the same delivery or refuses, so a vector that
    # reaches the engine always holds both. There is no start that composes
    # neither and lets its children fall back to the tmpfs `/tmp`.
    if posture == "execution" and scratch_delivered is None:
        raise _no_command(ContractRefusal("integrity", "path", MISSING_SCRATCH), MISSING_SCRATCH[MISSING_SCRATCH.index("No supported command"):])
    for source, target, writable in _scratch_mount(scratch_delivered):
        for taken in ([one[1] for one in assigned]
                      + [one[1] for one in
                         _credential_mounts(credentials_delivered)]
                      + ([_launch_mount(launch_delivered)[1]]
                         if launch_delivered is not None else [])
                      + ([_layout_mount(layout_delivered)[1]]
                         if layout_delivered is not None else [])
                      + [one[1] for one in
                         _exchange_mounts(exchange_delivered)]
                      + [one[1] for one in _log_mounts(logs_delivered)]):
            if taken == target or _within(target, taken) \
                    or _within(taken, target):
                _denied(f"an attempt-scratch delivery lands on "
                        f"{name_value(target)}, which this start already "
                        f"mounts as {name_value(taken)}; scratch and the "
                        f"surface it landed in would each be read as the "
                        f"other")
        argv += ["--mount",
                 f"type=bind,source={source},target={target},"
                 f"readonly={'false' if writable else 'true'}"]
    # W71917: THE NOMINATED SOURCE, composed LAST of every family so the mount
    # it lands inside is already in the argv, and always read-only. It is the
    # one bind whose source this manager did not create, which is exactly why
    # it is the one bind that is never writable and never a caller's path: what
    # crosses is the typed boundary capability, and `_source_mount` derives
    # both halves from it.
    for source, target, writable in _source_mount(source_delivered, assigned,
                                                  roots):
        for taken in ([one[1] for one in
                       _credential_mounts(credentials_delivered)]
                      + ([_launch_mount(launch_delivered)[1]]
                         if launch_delivered is not None else [])
                      + ([_layout_mount(layout_delivered)[1]]
                         if layout_delivered is not None else [])
                      + [one[1] for one in
                         _exchange_mounts(exchange_delivered)]):
            if taken == target or _within(target, taken) \
                    or _within(taken, target):
                _denied(f"a nominated source lands on "
                        f"{name_value(target)}, which this start already "
                        f"mounts as {name_value(taken)}; the worker would "
                        f"read one of the two and neither this manager nor "
                        f"the engine says which")
        argv += ["--mount",
                 f"type=bind,source={source},target={target},"
                 f"readonly={'false' if writable else 'true'}"]
    # W110934: THE FENCED INTEGRATION FAMILY, composed after every other one so
    # every target already in the argv can be compared against it, and checked
    # in BOTH DIRECTIONS. The other families ask only whether something already
    # mounted would contain them; this one also asks whether IT would contain
    # something already mounted, because `/target` is a short path near the
    # root and a canonical target that swallowed `/input` or the credential
    # root would decide what the runtime reads there.
    integration_composed = _integration_mounts(
        integration_delivered, posture,
        # THE ASSIGNMENT ROOTS THEMSELVES, whether or not a mount names them.
        # Review [P1]: `assigned` is empty when no `mounts` operand is
        # supplied, so a target aliasing the workspace was compared against
        # nothing. The roots are this assignment's host directories however
        # the vector happens to mount them.
        [(canonical_source(place, "an assignment root"), name)
         for name, place in sorted(roots.items())]
        + [(canonical_source(one[0], "a mount source"), one[1])
             for one in (tuple(assigned)
                       + tuple((source, target, False) for source, target
                               in _credential_mounts(credentials_delivered))
                       + ((_launch_mount(launch_delivered) + (False,),)
                          if launch_delivered is not None else ())
                       + ((_layout_mount(layout_delivered) + (False,),)
                          if layout_delivered is not None else ())
                       + tuple(_exchange_mounts(exchange_delivered))
                       + tuple(_source_mount(source_delivered, assigned,
                                             roots)))])
    for source, target, writable in integration_composed:
        for taken in ([one[1] for one in assigned]
                      + [one[1] for one in
                         _credential_mounts(credentials_delivered)]
                      + ([_launch_mount(launch_delivered)[1]]
                         if launch_delivered is not None else [])
                      + ([_layout_mount(layout_delivered)[1]]
                         if layout_delivered is not None else [])
                      + [one[1] for one in
                         _exchange_mounts(exchange_delivered)]
                      + [one[1] for one in
                         _source_mount(source_delivered, assigned, roots)]):
            if taken == target or _within(target, taken) \
                    or _within(taken, target):
                _denied(f"an integration namespace lands on "
                        f"{name_value(target)}, which this start already "
                        f"mounts as {name_value(taken)}; the runtime would "
                        f"read one of the two and neither this manager nor "
                        f"the engine says which")
        argv += ["--mount",
                 f"type=bind,source={source},target={target},"
                 f"readonly={'false' if writable else 'true'}"]
    if context_delivered is not None:
        others = list(assigned) + [(source, target, False) for source, target in _credential_mounts(credentials_delivered)]
        others += ([_launch_mount(launch_delivered) + (False,)] if launch_delivered else [])
        others += ([_layout_mount(layout_delivered) + (False,)] if layout_delivered else [])
        others += list(_exchange_mounts(exchange_delivered)) + list(_source_mount(source_delivered, assigned, roots)) + list(integration_composed)
        others += [(source, None, False) for unused, source in roots.items()]
        for source, target, writable in _context_mounts(context_delivered, posture, others):
            argv += ["--mount", f"type=bind,source={source},target={target},readonly=false"]
    if provider_home_delivered is not None:
        from .provider_home import HomeMount
        if type(provider_home_delivered) is not HomeMount or posture != "execution" or context_delivered is not None:
            _denied("provider home requires its typed fresh execution mount")
        others = list(assigned) + [(source, target, False) for source, target in _credential_mounts(credentials_delivered)]
        others += ([_launch_mount(launch_delivered) + (False,)] if launch_delivered else [])
        others += ([_layout_mount(layout_delivered) + (False,)] if layout_delivered else [])
        others += list(_exchange_mounts(exchange_delivered)) + list(_source_mount(source_delivered, assigned, roots)) + list(integration_composed)
        others += list(_log_mounts(logs_delivered)) + list(_scratch_mount(scratch_delivered))
        others += [(source, None, False) for unused, source in roots.items()]
        source, target, writable = _provider_home_boundary(provider_home_delivered)
        source = canonical_source(source, "provider home root")
        for other_source, other_target, unused in others:
            if (_within(source, other_source) or _within(other_source, source)
                    or (other_target is not None and (_within(target, other_target) or _within(other_target, target)))):
                _denied("provider home overlaps another mount family")
        argv += ["--mount", f"type=bind,source={source},target={target},readonly=false"]
        selection = provider_selection
        if selection is None or selection["home_identity"] != provider_home_delivered.identity or selection["attempt_id"] != provider_home_delivered.attempt_id:
            _denied("provider home requires its bound launch selection")
        rule = selection["contract"]["adapter"]
        from .. import provider_policy
        try:
            provider_policy.validate_adapter(rule, selection["contract"]["selection"],
                adapter_digest=selection["adapter_digest"], tool_policy_digest=selection["tool_policy_digest"])
        except ValueError:
            _denied("provider credential delivery requires a compatible manager/image contract")
        if rule["credential"]["mode"] == "mounted-readonly":
            from ..provider_policy.home import mountpoint
            slots = dict((destination, origin) for origin, destination in _credential_mounts(credentials_delivered))
            credential_source = slots.get("/run/baton/credentials/claude")
            if credential_source is None:
                _denied("Claude consumer mount has no delivered source")
            try:
                consumer = mountpoint(source, rule["credential"]["path"], "/run/baton/credentials/claude")
            except (ValueError, OSError):
                _denied("Claude credential consumer mountpoint is unprepared")
            # Mount the state directory too: it cannot be renamed to bypass
            # the protected credential leaf, while adjacent state stays writable.
            argv += ["--mount", f"type=bind,source={os.path.dirname(consumer)},target={target}/.claude,readonly=false"]
            argv += ["--mount", f"type=bind,source={credential_source},target={target}/.claude/.credentials.json,readonly=true"]
    # THE IMAGE, LAST and by digest. Every flag precedes it, so nothing a
    # caller supplies can be read as an argument to the engine itself.
    if launch_delivered is not None and workspace_group is not None:
        from .. import worker_response
        launch_file, _ = _launch_mount(launch_delivered)
        launch_root = os.path.dirname(launch_file)
        attempt = labels["runtime_attempt_id"]
        if os.path.basename(launch_root) != attempt:
            _denied("the response mount requires this attempt's launch delivery")
        room = os.path.join(os.path.dirname(launch_root), "responses", attempt)
        if integration_delivered is not None:
            room = os.path.join(integration_delivered.delivery.root, "response")
        if os.path.realpath(room) != room or not os.path.isdir(room):
            _denied("the private response room is missing or indirect")
        for option in argv:
            if option.startswith("type=bind,"):
                fields = dict(field.split("=", 1) for field in option.split(",") if "=" in field)
                target = fields.get("target") or fields.get("destination")
                if target and (target == worker_response.ROOT or _within(target, worker_response.ROOT) or _within(worker_response.ROOT, target)):
                    _denied("another mount overlaps the private response room")
        argv += ["--mount", f"type=bind,source={room},target={worker_response.ROOT},readonly=false"]
    argv.append(image_digest)
    # NO §13 SWEEP HERE ANY MORE, and its absence is the correction rather
    # than an omission. Review [P1]: this function swept the argv IT composed
    # and no other, so `start`'s duplicate probe reached the engine first and
    # unswept. One rule with one owner is `EnginePort.__call__`, which is what
    # every vector — this one, the listing, the inspect, the stop, the
    # destroy, and whatever is added next — actually passes through.
    return argv


def exec_vector(engine, *, runtime_id, program):
    """The closed argv that opens ONE worker-entry conversation in a runtime
    this manager already started.

    W38956. THIS IS THE TRANSPORT AND IT IS NOT A SECOND START. `runtime_id` is
    the identity the engine answered when `run_vector`'s container was created
    and the manager journalled; nothing here creates, names, labels, mounts or
    restricts anything, because everything an exec session can see was decided
    when the runtime was started. An exec against the wrong runtime is an exec
    against another container's mounts, so the id is the whole authorization.

    `--interactive` AND NO `--tty`. Interactive is what makes the worker's
    stdin a real stream this manager can write frames to AND close: measured
    against a live daemon, `docker attach` on a detached interactive container
    never closes the worker's stdin, so a conversation driven that way could
    only ever be ended by killing the container --
    `evidence/w38956-transport-probe.txt` in W38956's record. No tty, because a
    tty MERGES stdout and stderr onto one stream: the worker's answers are
    stdout and its diagnostics are stderr, and a channel that could not tell
    them apart would let a diagnostic be read as a frame.

    THE PROGRAM IS AN OPERAND AND IS NOT COMPOSED HERE. `docker exec` does not
    apply the image's entrypoint, so the worker's program has to be named --
    and the manager does not own that name. It is a fact about the IMAGE, so
    the caller that resolved the image supplies it, exactly as it supplies the
    image digest.
    """
    engine = _engine(engine)
    boundaries.identity(runtime_id, "a runtime id")
    # THE SHAPE IS CHECKED BEFORE PYTHON GETS TO INVENT ONE. Review [P1]:
    # this began `list(program)`, and `list("python3")` is seven one-character
    # words -- so the commonest possible mistake composed
    # `docker exec ... p y t h o n 3`, a successfully closed engine vector
    # rather than a refusal. Iteration is not a contract: a string is iterable
    # and a program is a sequence of WORDS, and only one of those two facts is
    # about this operand.
    #
    # An explicitly supported sequence shape, therefore, and nothing that
    # merely happens to iterate. `str` and `bytes` are named in the refusal
    # because they are the ones a caller actually reaches for.
    if type(program) not in (list, tuple):
        _refuse(f"an exec program is a list or tuple of words; this is "
                f"{name_value(program)}. A string iterates one CHARACTER at a "
                f"time, so accepting one would compose a vector of "
                f"single-letter arguments rather than a program")
    named = list(program)
    if not named:
        _refuse("an exec session names the program that speaks the "
                "worker-entry channel; `docker exec` applies no entrypoint")
    if len(named) > MAX_PROGRAM_WORDS:
        _refuse(f"an exec program is at most {MAX_PROGRAM_WORDS} words; this "
                f"is {len(named)}")
    for one in named:
        boundaries.text(one, "an exec program word")
    return [engine, "exec", "--interactive", runtime_id] + named


def list_vector(engine, *, labels):
    """Ask the engine which runtimes belong to THIS ATTEMPT.

    The candidate selector, not the identity comparison -- see
    `_CANDIDATE_LABELS`. The whole label set is still OWNED here, so a
    malformed or invented label refuses before the engine is asked anything;
    what narrows is only which of those proved values become filters.
    """
    engine = _engine(engine)
    taken = _labels(labels)
    argv = [engine, "ps", "--all", "--no-trunc", "--format", "{{json .}}"]
    for key, value in _label_pairs(taken):
        if key[len(LABEL_PREFIX):] in _CANDIDATE_LABELS:
            argv += ["--filter", f"label={key}={value}"]
    return argv


def inspect_vector(engine, *, runtime_id):
    engine = _engine(engine)
    boundaries.identity(runtime_id, "a runtime id")
    return [engine, "inspect", "--type", "container", "--format", "{{json .}}",
            runtime_id]


def stop_vector(engine, *, runtime_id, seconds=30):
    engine = _engine(engine)
    boundaries.identity(runtime_id, "a runtime id")
    if type(seconds) is not int or type(seconds) is bool or not 0 < seconds:
        _refuse(f"a stop timeout is a positive whole number of seconds; this "
                f"is {name_value(seconds)}")
    return [engine, "stop", "--time", str(seconds), runtime_id]


def destroy_vector(engine, *, runtime_id):
    engine = _engine(engine)
    boundaries.identity(runtime_id, "a runtime id")
    return [engine, "rm", "--force", "--volumes", runtime_id]


def wait_vector(engine, *, runtime_id):
    """Ask the engine WHEN this exact container ended, and block until it has.

    W285463. The deferred activation is the reason this exists: `run` answers
    when a foreground act is over, but `create` + `start` leaves a container
    running and the manager holding only its identity. A maintenance
    preparation is a bounded act whose ending the host must observe before it
    can prove anything about the writer, and polling an inspection would be
    this manager inventing a clock.

    IT IS NOT AN ABSENCE PROOF AND IS NOT USED AS ONE. What it establishes is
    that the process this identity names is no longer running; that the
    container and its mount hold are GONE is `_absent_prose`'s question, asked
    afterwards by the reclamation path.
    """
    engine = _engine(engine)
    boundaries.identity(runtime_id, "a runtime id")
    return [engine, "wait", runtime_id]


def logs_vector(engine, *, runtime_id):
    """Ask the engine what THIS EXACT container printed.

    W285463, and the trust argument is the one `custody` already makes about a
    foreground run's stdout rather than a new one: the document is accountable
    because only the manager's own program can print it, and the engine is the
    party that attributes output to the container it created. A deferred
    activation has no stdout the manager holds, so this is where the same
    document is read -- correlated by the submission the program echoes, which
    for a maintenance act is its token's own owner.

    ONE IDENTITY, NO FOLLOW AND NO SELECTOR. There is nothing here to widen
    into "read what any container said", which is what a label-filtered or
    tailing form would be.
    """
    engine = _engine(engine)
    boundaries.identity(runtime_id, "a runtime id")
    return [engine, "logs", runtime_id]


# -- reading what the engine said ---------------------------------------------


# THE ENGINES' OWN COMPLETE ABSENCE SENTENCES, each one CAPTURING the identity
# the sentence is about.
#
# Review [P0]: the previous version asked two separate questions -- does an
# absence phrase appear anywhere in stderr, and does the requested identity
# appear anywhere in stderr -- and answered "absent" when both were true. Two
# fragments of one diagnostic are not an association, so
#
#     Error: No such container: runtime-2; request was for runtime-1
#
# reported `runtime-1` dead. That is the exact branch that releases an
# assignment whose worker may still be running, which is the one mistake this
# whole module is arranged to avoid.
#
# So the sentence itself must name the runtime. Each pattern below is one
# engine's own complete form with the identity as a capture, and absence is
# reported only when a captured identity IS the one asked about.
#
# PER ENGINE, not pooled: a docker adapter reading podman's phrasing would be
# accepting evidence from a daemon it is not talking to.
_ABSENT_IDENTITY = r"(?P<runtime>[A-Za-z0-9][A-Za-z0-9_./-]*)"
_ABSENT_FORMS = {
    # `Error response from daemon: No such container: <id>`, and the same
    # sentence with `object` for `inspect --type container` on some versions.
    "docker": (re.compile(rf"no such container:\s*{_ABSENT_IDENTITY}", re.I),
               re.compile(rf"no such object:\s*{_ABSENT_IDENTITY}", re.I)),
}

# Trailing punctuation an engine may put after the identity inside a longer
# diagnostic. Stripped from the CAPTURE rather than admitted into the pattern,
# because none of these characters is legal in a container name or an id.
_ABSENT_TRAILING = ".,;:\"'"


def _absent_prose(engine, stderr, runtime_id):
    """True only when THIS engine's own absence sentence names THIS identity.

    A sentence naming another runtime is evidence about that runtime and
    nothing at all about this one.
    """
    prose = stderr or ""
    for form in _ABSENT_FORMS[engine]:
        for found in form.finditer(prose):
            if found.group("runtime").rstrip(_ABSENT_TRAILING) == runtime_id:
                return True
    return False


def _named_runtime(document):
    """The one identity an inspection document names, or `None`.

    Docker and Podman spell it three ways between them and this adapter reads
    the engines it speaks; a document naming none is not evidence about any
    runtime, which is a different answer from naming the wrong one.
    """
    for member in ("Id", "ID", "ContainerID"):
        if type(document) is dict and member in document:
            named = document[member]
            return named if type(named) is str and named else None
    return None


def _observed_runtime(document):
    """One runtime the engine named, with ITS OWN state and the reason.

    W55758 review (2026-09-01T10:56:54Z) [P1]. `observe` kept candidate
    IDENTITIES and nothing else, so a recovery reporting what it left alone
    had to write `unidentified` for a runtime whose own inspection said
    `Running: true`, and copied the target's diagnostic as that candidate's
    explanation. Both members are in the document that was read; they are
    decided here rather than reconstructed by a caller from the runtime it
    expected.

    A MISSING STATE IS `uncertain` AND NOT A REFUSAL. This reads documents the
    engine volunteered ABOUT OTHER RUNTIMES while answering one exact
    question, so an incomplete one is an incomplete answer about a runtime
    nobody asked about -- while the exact target's own state record is still
    owned by `_one_of` at the one site that requires it.
    """
    named = _named_runtime(document)
    if named is None:
        return None
    state = document.get("State")
    if type(state) is not dict:
        return {"runtime_id": named, "state": "uncertain",
                "why": "the engine's inspection carries no state record"}
    return {"runtime_id": named, **_running_state(state.get("Running"))}


def _running_state(running):
    """The engine's `Running` member, in this manager's own vocabulary.

    ONE DECISION, made once. The exact target's own branch and the candidate
    reader above both need it, and two spellings of "what does `Running` mean"
    is the shape this report has already been corrected for twice.

    NEVER TRUSTED, ONLY COMPARED: the two exact singletons decide, and
    anything else -- absent, text, a number, `None` -- is `uncertain`, because
    a manager that treated confusion as death would release an assignment
    whose worker is still running.
    """
    if running is True:
        return {"state": "running", "why": "the engine reports it running"}
    if running is False:
        return {"state": "quiescent",
                "why": "the engine reports it not running"}
    return {"state": "uncertain",
            "why": f"the engine reports Running as {name_value(running)}, "
                   f"which is neither"}


def _observed_runtimes(documents):
    """Every runtime a listing answer named, each with its own observation."""
    found = [_observed_runtime(one) for one in documents
             if type(one) is dict]
    return [one for one in found if one is not None]


def _observed_mounts(document):
    """What the engine says this runtime's binds ACTUALLY are, or None.

    W6634 fourth review [P1]. Restart adoption compared a lifecycle record
    against locally derived paths and its own files, which proves that a
    document this manager wrote agrees with itself. It says nothing about the
    live container, and the container is the thing that holds the mount.

    `None` MEANS UNKNOWN and an empty tuple means "the engine reported no
    binds". Collapsing the two would let an engine that answered a shape this
    adapter cannot read stand in for one that answered "there is nothing
    mounted", and the second is grounds for adoption while the first is
    grounds for failing closed.

    NOTHING HERE REFUSES. This is one half of an observation whose other half
    is already an honest `uncertain`; a rule that raised would turn an engine's
    unfamiliar output into a fault escaping a method whose whole contract is
    that it answers rather than throws.
    """
    reported = None
    for member in ("Mounts", "mounts"):
        if type(document) is dict and member in document:
            reported = document[member]
            break
    if type(reported) is not list:
        return None
    found = []
    for entry in reported:
        if type(entry) is not dict:
            return None
        source = entry.get("Source", entry.get("source"))
        target = entry.get("Destination", entry.get("Destination".lower()))
        writable = entry.get("RW", entry.get("rw"))
        if type(source) is not str or type(target) is not str \
                or type(writable) is not bool:
            return None
        found.append({"source": source, "target": target,
                      "writable": writable})
    return tuple(found)


def _mounts_disagree(observed, record):
    """Why the live binds are not the recorded delivery, or None if they are.

    FOUR THINGS ARE CHECKED AND THEY ARE FOUR DIFFERENT MISTAKES:

      the engine could not be read       -> nothing is proved, so nothing is
                                            adopted;
      a recorded slot is not mounted     -> the container is not running the
                                            delivery this record describes;
      it is mounted from somewhere else  -> something replaced the source under
                                            the same container path;
      it is mounted WRITABLE             -> a credential the worker can rewrite
                                            is one this manager cannot say the
                                            contents of.

    And one more that is easy to forget: an EXTRA bind under the fixed root.
    The root's entries are the closed slot names, so a container carrying a
    sixth entry under it is carrying something nobody authorized -- and a
    comparison that only looked for what it expected would never see it.
    """
    if observed is None:
        return ("the engine did not report this runtime's binds, so nothing "
                "about its mounts is proved")
    root = record["credential_root"]
    for slot in record["slots"]:
        # ONE AND ONLY ONE. Fifth review [P1]: the observations were collapsed
        # into a dict keyed by target, so two binds on one path became one and
        # the second was never compared. Which of the two a path inside the
        # container reaches is the ENGINE's decision, not this manager's, so a
        # duplicate is a runtime nobody can say the contents of.
        live = [one for one in observed if one["target"] == slot["target"]]
        if len(live) != 1:
            return (f"the live runtime carries {len(live)} binds at "
                    f"{name_value(slot['target'])}; exact agreement is one")
        expected = os.path.join(root, slot["slot"])
        if live[0]["source"] != expected:
            return (f"the live bind at {name_value(slot['target'])} comes "
                    f"from {name_value(live[0]['source'])} and the record says "
                    f"{name_value(expected)}")
        if live[0]["writable"]:
            return (f"the live bind at {name_value(slot['target'])} is "
                    f"writable; a credential the worker can rewrite is one "
                    f"this manager cannot say the contents of")
    # AT OR BELOW THE FIXED ROOT, and `at` is the half that was missing.
    #
    # The previous version looked only for unexpected DESCENDANTS, so a bind
    # directly on `/run/baton/credentials` passed: every per-slot bind
    # underneath it agreed with the record, and the root bind shadowed all of
    # them. The worker would then read whatever that root contained while this
    # manager reported an exact agreement.
    recorded = {one["target"] for one in record["slots"]}
    fixed = credentials.CREDENTIAL_ROOT
    for one in observed:
        target = one["target"]
        if target in recorded:
            continue
        if target == fixed or target.startswith(fixed + "/"):
            return (f"the live runtime carries {name_value(target)} at or "
                    f"below {fixed}, which this assignment did not "
                    f"authorize")
    return None


def _decoded(payload, what):
    """One JSON document from engine stdout, owned as text before it is parsed.

    Engine output is a caller input: a build that printed a warning first, a
    daemon that answered nothing, and a version that emitted a different shape
    are all ordinary, and none of them may become a fault escaping this layer.
    """
    # A literal label at the owner; `what` names which document the prose is
    # about, which is a message concern rather than the rule's identity.
    boundaries.text(payload, "an engine document")
    try:
        return json.loads(payload)
    except ValueError:
        _refuse(f"{what} is not the JSON document this adapter asked for: "
                f"{name_value(payload[:MAX_DIAGNOSTIC])}")


def _one_of(document, names, what):
    """The first member present, across the two engines' spellings.

    Docker and Podman answer the same facts under different keys, and the
    adapter is runtime-NEUTRAL: one vocabulary for the manager, two spellings
    read here, and an answer carrying neither refuses rather than defaulting.
    """
    for name in names:
        if type(document) is dict and name in document:
            return document[name]
    _refuse(f"{what} carries none of {', '.join(names)}; this adapter reads "
            f"the engines it speaks and guesses at nothing")


class OciAdapter:
    """The `start`/`list`/`stop` seam `attempts.py` already calls.

    Everything it answers is a FACT ABOUT THE ENGINE and nothing it answers is
    a decision: the manager reconciles, and this reports.
    """

    def __init__(self, engine, run, *, identity, assignment_roots,
                 posture, mounts=(), outputs=(), input_manifest_digest=None,
                 credential_delivery=None, credential_home=None,
                 credential_orphan=None, launch_delivery=None,
                 layout_delivery=None,
                 source_delivery=None, integration_delivery=None, context_delivery=None, provider_home_delivery=None,
                 scratch_delivery=None, context_execution=None,
                 workspace_group=None, network=NETWORK_NONE,
                 interactive=False, resource_bounds=None, writer_trust=None, writer_instance=None, control_store=None, attempt_id=None,
                 integration_start=False):
        from ..job_manager import worker_resources
        if launch_delivery is not None \
                and type(launch_delivery) is not launch.LaunchDelivery:
            _refuse(f"a launch delivery is one this manager materialized; "
                    f"this is {name_value(launch_delivery)}")
        payload = launch.payload_of(launch_delivery.document) if launch_delivery else {}
        execution = payload.get("job_execution", {})
        # The sealed Job generation is authoritative; recovery never uses a
        # newly installed default to reinterpret a historical launch.
        phase = execution.get("stage_kind", payload.get("role", "implementation"))
        self.resource_caps = worker_resources.for_execution(execution.get("execution_limits"), phase, execution.get("resource_bounds"))
        self.resource_bounds = resource_bounds if resource_bounds is not None else execution.get("resource_bounds")
        self.writer_trust = writer_trust
        self.writer_instance = writer_instance
        self.control_store = control_store
        self.reserved_attempt = attempt_id
        self.engine = _engine(engine)
        self.run = run if isinstance(run, EnginePort) else EnginePort(run)
        if writer_trust is not None:
            from .writer_trust import checked
            from ..contracts import digest
            selected_config = checked(writer_trust, control_store)
            self.writer_trust_digest = digest(selected_config)
            selected_endpoint = selected_config["endpoints"][0]["socket"]
            original_run = self.run
            def endpoint_run(argv, **kwargs):
                # Context inspection observes the effective client selection.
                if argv[1] not in ("--host", "context"):
                    argv = [argv[0], "--host", "unix://" + selected_endpoint, *argv[1:]]
                return original_run(argv, **kwargs)
            self.run = endpoint_run
        # ONE RESOLVED IDENTITY, owned at construction and never re-supplied
        # per request. It is what the argv names and what the labels must
        # agree with, so the started image and the reconciliation labels are
        # one account rather than two.
        self.identity = _identity(identity)
        self.image_digest = self.identity["image_digest"]
        # Owned at CONSTRUCTION, so an adapter that cannot say what its
        # assignment owns never reaches a delivery -- and the RESOLVED roots
        # are kept, so what was proved is what is later mounted.
        self.assignment_roots, self.posture = _roots(assignment_roots, posture)
        self.mounts = tuple(mounts)
        # W110934: THE NOMINAL INTEGRATION BOUNDARY, owned at construction like
        # every other delivery and DEFAULT ABSENT, so an ordinary worker
        # adapter composes exactly what it composed before. Its type is proved
        # at the use point rather than here, because `integration` imports this
        # package and a module-scope import of its submodule is a cycle.
        self.integration_delivery = integration_delivery
        if integration_delivery is not None and self.posture != "execution":
            _denied(f"an integration mount boundary is composed for an "
                    f"execution runtime and this adapter is "
                    f"{name_value(self.posture)}; a consent runtime mounts "
                    f"nothing at all")
        # W202663: THE PER-ATTEMPT DISK-BACKED SCRATCH, owned at construction
        # like every other delivery and DEFAULT ABSENT, so an adapter that
        # composes exactly what it composed before still can. Validated at the
        # vector (`_scratch_mount`), where every path operand is.
        self.scratch_delivery = scratch_delivery
        # rc.11 batch (owner option C, 2026-12-17): WHOSE remedy a verifier directory lost after the
        # start was journalled states. An integration attempt or its preparation child is ended by
        # the owner (05R: no supported command repairs the delivery); a phase attempt keeps 05S's.
        if type(integration_start) is not bool:
            _denied(f"an integration start is one or it is not; this is {name_value(integration_start)}")
        self.integration_start = integration_start
        if scratch_delivery is not None and self.posture != "execution":
            _denied(f"an attempt-scratch delivery is composed for an "
                    f"execution runtime and this adapter is "
                    f"{name_value(self.posture)}; a consent runtime mounts "
                    f"nothing at all")
        # W6634: THE DECLARED OUTPUTS, OWNED AT CONSTRUCTION like everything
        # else that is assignment-scoped and fixed. What may be collected is
        # decided by the assignment, and taking it per call would make that a
        # per-call argument. Defaulted empty so the runtime half of this
        # adapter -- start, list, stop, destroy, observe -- is constructible
        # without them, exactly as it was before sealing existed.
        self.declared_outputs = (sealing.declared_outputs(outputs)
                                 if outputs else {})
        self.input_manifest_digest = input_manifest_digest
        # NO `completion_manifest_digest` OPERAND, deliberately. Sixth review
        # [P1]: this adapter took one and copied it into the receipt, which is
        # a CLAIM that a validation happened rather than evidence of one.
        # `sealing`'s own envelope reader opens the worker's document, owns it,
        # holds it against the declarations and recomputes its digest, so the
        # value the receipt binds is a measurement this manager made.
        # W6634: THE MATERIALIZED CREDENTIAL DELIVERY, and the manager made it.
        #
        # THIS ADAPTER DOES NOT RESOLVE CREDENTIALS, which is the approved
        # boundary read literally: the assignment names slots, the TRUSTED
        # PROFILE maps them, and "the manager resolves that mapping and
        # materializes one assignment-private file per slot". An adapter that
        # called the provider itself would put a credential decision inside the
        # component whose whole contract is that it decides nothing.
        #
        # What crosses here is a delivery that already exists, and what this
        # adapter owns is the two acts at the ends of its life: exposing it at
        # the fixed root when a runtime starts, and tearing it down when one is
        # proved gone.
        if credential_delivery is not None \
                and type(credential_delivery) is not credentials.Delivery:
            _refuse(f"a credential delivery is one this manager materialized; "
                    f"this is {name_value(credential_delivery)}")
        self.credential_delivery = credential_delivery
        # W55758: THE CREDENTIAL HOME, OWNED AT CONSTRUCTION when the
        # deployment has one, and this is the one-owner correction.
        #
        # THE DEFECT. `_credential_home()` derived a home from this adapter's
        # assignment workspace while the deployment materialized under the
        # operator-GRANTED home. Two `CredentialHome` objects each assumed the
        # volatile root and the lifecycle record were siblings below
        # themselves, and for a real attempt they were not: the root sat below
        # the granted home and the record below the assignment-derived one. So
        # adoption refused, the restart builder constructed no delivery, and
        # the ending misreported a delivered credential.
        #
        # A CAPABILITY, NOT A PATH, for the same reason the delivery is one:
        # the granted home is already validated where the grants are read, and
        # re-deriving it here would be a second owner for one deployment fact.
        # Absent, this adapter derives its own exactly as before -- every
        # caller that never had the split is untouched.
        if credential_home is not None \
                and type(credential_home) is not credentials.CredentialHome:
            _refuse(f"a credential home is this manager's own; this is "
                    f"{name_value(credential_home)}")
        self.credential_home = credential_home
        # W55758: THE ORPHAN ENDING, for a delivery this process did not make.
        #
        # A recovery holds no `Delivery` -- the object died with the process
        # that materialized it -- and the ending answered `not-delivered`,
        # positively claiming no credential was ever delivered. This is the
        # typed alternative: what the deployment durably knows, handed over
        # like the delivery it replaces.
        #
        # NEVER BOTH. An attempt has ONE credential ending, and an adapter
        # holding a live delivery beside an orphan teardown for the same
        # attempt would have two acts racing one root.
        if credential_orphan is not None \
                and type(credential_orphan) is not credentials.OrphanTeardown:
            _refuse(f"an orphan credential teardown is this manager's own; "
                    f"this is {name_value(credential_orphan)}")
        if credential_orphan is not None and credential_delivery is not None:
            _refuse("an attempt has one credential ending: the delivery this "
                    "manager materialized or the orphan teardown that stands "
                    "in for one it cannot hold, never both")
        self.credential_orphan = credential_orphan
        # W26291: THE LAUNCH DOCUMENT, OWNED AT CONSTRUCTION for exactly the
        # reasons the credential delivery is, and NOT as a member of the start
        # REQUEST.
        #
        # The start request is a document boundary -- `boundaries.document`
        # takes exact built-in data and refuses anything carrying behaviour --
        # and that rule is right rather than in the way. A capability is not
        # data, and a delivery reduced to something that fits in a JSON
        # document would be a PATH: a caller-selected locator, which is the one
        # thing the fixed target exists to remove.
        #
        # So what crosses is a delivery that already exists, authored,
        # bounded, §13-walked and frozen by `launch.materialize`, and what this
        # adapter owns is composing exactly one read-only bind out of it.
        self.removed_launch_root = None
        self.launch_delivery = launch_delivery
        # W325695: THE TRUSTED VERIFIER-LAYOUT SELECTION, owned at
        # construction on the same rule as every delivery above, and BOUND TO
        # THIS ADAPTER'S RESOLVED IDENTITY here rather than anywhere else.
        #
        # Review 2026-10-28T03-25-24Z: "Bind selected topology and effective
        # UID/GID through the actual owner composition, not self-assertion in
        # an arbitrary document." This is the owner composition. One adapter
        # holds ONE resolved identity, owned at construction and never
        # re-supplied per request, and it is what the argv names and what the
        # labels must agree with. So a layout document carrying a different
        # image, profile, policy or adapter digest is a selection composed for
        # a runtime other than the one this adapter starts -- refused before
        # anything is started, not carried as a claim the worker is asked to
        # believe about itself. The uid/gid half is `run_vector`'s, because
        # the identity it compares against is the one it composes into
        # `--user`.
        if layout_delivery is not None:
            if type(layout_delivery) is not source_boundary.LayoutDelivery:
                _refuse(f"a verifier-layout delivery is one this manager "
                        f"materialized; this is "
                        f"{name_value(layout_delivery)}")
            for name in RESOLVED_IDENTITY:
                if layout_delivery.document[name] != self.identity[name]:
                    _denied(f"this verifier-layout delivery is bound to "
                            f"{name} {name_value(layout_delivery.document[name])} "
                            f"and this adapter's resolved identity is "
                            f"{name_value(self.identity[name])}; one delivery "
                            f"carries one identity, and a selection composed "
                            f"under another one describes a runtime this "
                            f"adapter does not start")
        self.layout_delivery = layout_delivery
        self.provider_home_delivery = provider_home_delivery
        selected = launch.payload_of(launch_delivery.document).get("provider_selection") if launch_delivery else None
        self.claude_consumer_mount = selected is not None and selected["contract"]["adapter"]["credential"]["mode"] == "mounted-readonly"
        self.codex_image_receipt = selected is not None and selected["contract"]["selection"]["provider"] == "codex"
        if (provider_home_delivery is None) != (selected is None):
            _denied("provider selection and home mount must both be present")
        if selected is not None:
            from .provider_home import HomeMount
            if (type(provider_home_delivery) is not HomeMount or posture != "execution"
                    or context_delivery is not None or provider_home_delivery.identity != selected["home_identity"]
                    or provider_home_delivery.attempt_id != selected["attempt_id"]
                    or selected["adapter_digest"] != self.identity["adapter_digest"]
                    or selected["profile_digest"] != self.identity["profile_digest"]):
                _denied("provider home and launch identity disagree")
            _provider_home_boundary(provider_home_delivery)
        self.context_delivery = context_delivery
        # W177936: the launch boundary's grant, absent by default -- see
        # `_context_execution`. Owned at construction like every delivery.
        self.context_execution = context_execution
        # W376586: THROUGH `launch.payload_of`, because `/5` carries the
        # container document one level down and this member is the container's.
        # Asking the wrapper for it answered absent and refused a valid
        # context delivery as a missing mount.
        context_document = (
            launch.payload_of(launch_delivery.document)
            .get("provider_context") if launch_delivery is not None else None)
        self.context_document = context_document
        if (context_delivery is None) != (context_document is None):
            _denied("context launch and mount must both be present")
        if context_delivery is not None:
            from . import context_delivery as custody, provider_context
            if type(context_delivery) is not custody.ContextMount or posture != "execution" or integration_delivery is not None:
                _denied("context mount requires its implementation use capability")
            expected = provider_context.context_invocation_of(context_delivery.control, context_delivery.delivery.attempt_id)
            if expected is None or context_document != expected:
                _denied("context mount and launch name different invocation bindings")
            context_delivery.boundary()
        # W71917: THE COMPOSED SOURCE BOUNDARY, owned at construction for the
        # reason every other delivery here is: it is assignment-scoped and
        # fixed, and a per-call operand would make "which tree is this
        # assignment's Work" an argument.
        #
        # A CAPABILITY AND NEVER A PATH, on the rule the launch and credential
        # deliveries are already under. A path would be a caller-selected
        # locator, and the whole content of this boundary is that the directory
        # was proved -- unaliased, outside this manager's own storage, and
        # pinned by inode -- before anything could be pointed at it.
        #
        # `None` IS THE ORDINARY CONSENT AND PRE-W71917 SHAPE. A consent
        # container mounts nothing, and an execution adapter composed without
        # one starts exactly the argv it started before this Work existed --
        # which is what keeps this an addition rather than a migration.
        if source_delivery is not None \
                and type(source_delivery) is not source_boundary.SourceBoundary:
            _refuse(f"a source delivery is one this manager composed and "
                    f"proved; this is {name_value(source_delivery)}")
        if source_delivery is not None and posture != "execution":
            _denied(f"a {posture} container mounts nothing and is given no "
                    f"nominated source; a Work tree delivered to a container "
                    f"with no assignment is a grant with no object")
        self.source_delivery = source_delivery
        # W33936: DEPLOYMENT CONFIGURATION, held like the resolved identity
        # and the assignment roots -- assignment-scoped, fixed, and proved
        # when the adapter is built rather than at every call.  `None` is a
        # consent adapter, which is given none.
        #
        # REVIEW [P1]: A `WorkspaceGroup`, NEVER AN INTEGER. An integer is a
        # value any caller can compose, so typing it here validated shape and
        # membership and nothing else -- and membership is exactly what an
        # unrelated authority-bearing service group the manager belongs to
        # also has. This capability can only be obtained from
        # `workspaces.configured_workspace_group`, which reads the
        # deployment's own record, so holding one for group B means the
        # deployment configured B. The same rule the credential and launch
        # deliveries are already under, for the same reason: what crosses is a
        # thing the manager made rather than data describing one.
        if workspace_group is not None \
                and type(workspace_group) is not workspaces.WorkspaceGroup:
            _refuse(f"a workspace group is the deployment's configured one, "
                    f"read from this manager's own record; this is "
                    f"{name_value(workspace_group)}")
        self.workspace_group = workspace_group
        # W38956: THE NETWORK POSTURE AND THE CHANNEL, both assignment-scoped
        # construction and both defaulted to what this adapter did before they
        # existed. An adapter that names neither composes exactly the argv it
        # composed yesterday, which is what keeps every accepted case's meaning
        # unchanged -- a grant nobody asked for is the one thing a default must
        # never be.
        #
        # PROVED AT CONSTRUCTION rather than at the vector, for the reason
        # every other operand here is: an adapter that cannot say what it is
        # allowed to reach should not survive being built.
        self.network = _network(network)
        # `type(...) is not bool`, NOT `not in (True, False)`. Review [P2]:
        # membership compares by EQUALITY, and `0 == False` and `1 == True` in
        # Python -- so integers were accepted here and then met `run_vector`'s
        # exact `is True` / `is not False` test, which is a refusal composed
        # one layer later than the operand that caused it. Two checks of one
        # operand disagreeing about what it is, is how an adapter constructs
        # successfully and then cannot start.
        if type(interactive) is not bool:
            _refuse(f"an interactive channel is asked for or it is not; this "
                    f"is {name_value(interactive)}")
        self.interactive = interactive
        # W76207 re-review 2026-09-03T22:20:58Z [P1]: WHAT THIS ADAPTER
        # DECIDED ABOUT THE TWO MOUNTS, kept so a caller can read it.
        #
        # `_undelivered` already asks the engine which runtimes carry this
        # attempt's labels and settles or refuses to settle each delivery on
        # the answer -- and it said so only in the refusal PROSE its caller
        # composes. A deployment holding the same two roots therefore had no
        # way to know an owner had already decided, and unwound them itself:
        # a start that created a container and then failed left that container
        # running over a credential root and a launch document this manager
        # had just removed. Prose is not an API, so the answer is kept beside
        # the deliveries it is about.
        #
        # `None` MEANS NOBODY DECIDED, which is the case a caller must handle
        # itself: every exit that never reached the settlement -- an
        # unmountable root, a delivery belonging to another attempt, a refusal
        # raised before `start` was called at all -- leaves this untouched.
        self.settlement = None

    def _mounts_the_authorized_root(self, authorized):
        """The one input bind this delivery may carry, and it is the proved one.

        REQUIRED, not merely compared. `_mounts` already proves containment and
        writability, and none of that says WHICH of an assignment's two roots a
        bind names or where it lands -- the sibling workspace is contained and
        readable too, and `/inputs` is a target this manager never fixes.

        Three things have to be true and they are three different failures:

          exactly ONE bind lands at the worker's fixed `/input`, because two
          would leave the engine deciding which the worker reads;
          its SOURCE is the directory the manager authorized, canonically, so
          a second allowed root cannot stand in for the proved one; and
          it is READ-ONLY, because the input is the evidence the result is
          measured against and a runtime that could edit it could edit what it
          is judged by.

        AND ABSENCE IS DECIDED TOO. With no authorized root there is nothing a
        `/input` bind could be, so one is refused rather than passed through --
        an execution container exposing an unproved directory at the path the
        worker trusts is the whole defect, and "the manager did not say" is not
        a reason to allow it.
        """
        landing = []
        for mount in self.mounts:
            one = boundaries.document(mount, "a runtime mount",
                                      required=("source", "target", "writable"))
            if canonical_target(one["target"], "a mount target") \
                    == INPUT_TARGET:
                landing.append(one)
        if authorized is None:
            if landing:
                _denied(f"this delivery mounts {name_value(INPUT_TARGET)} and "
                        f"no input root was authorized for it; a worker reads "
                        f"its assignment from that path and this manager has "
                        f"proved nothing about what is there")
            return
        proved = canonical_source(authorized, "an authorized input root")
        if len(landing) != 1:
            _denied(f"this delivery lands {len(landing)} mounts on "
                    f"{name_value(INPUT_TARGET)} and an authorized input root "
                    f"is mounted exactly once; the engine would decide which "
                    f"one the worker reads")
        one = landing[0]
        source = canonical_source(one["source"], "a mount source")
        if source != proved:
            _denied(f"this delivery mounts {name_value(source)} at "
                    f"{name_value(INPUT_TARGET)} and the authorized input root "
                    f"is {name_value(proved)}; the root that was proved is the "
                    f"root that is mounted")
        if one["writable"] is not False:
            _denied(f"this delivery mounts the authorized input root writable; "
                    f"the input is the evidence the result is measured against")

    # -- the seam ------------------------------------------------------------

    def _context_execution(self):
        """Real context execution demands the admission gate's own grant.

        W177936 QUALIFICATION-CONTRACT-232133: the vocabulary gate lives at
        the admission and HERE, nowhere else. A deterministic profile can
        never mint the grant (`prove_context_execution` refuses it by
        name), so composed fixtures keep substituting this boundary
        explicitly -- exactly as before. A candidate admission that
        consumed its one-run grant, or a certified production profile,
        arrives with an `ExecutionGrant` whose identity must match the
        delivered context document; anything else refuses.
        """
        from . import provider_context
        grant = self.context_execution
        if not isinstance(grant, provider_context.ExecutionGrant):
            _denied("actual OCI context execution awaits qualified runtime "
                    "custody")
        held = self.context_document or {}
        if grant.context_id != held.get("context_id") \
                or grant.use_id != held.get("use_id"):
            _denied("the execution grant does not name this delivered "
                    "context")

    def start(self, request, *, bind=None):
        """Start one runtime and answer WHAT WAS STARTED, not that it worked.

        A duplicate start fails closed: the engine is asked what already
        carries these labels BEFORE anything is created, because two runtimes
        for one assignment is the state no later reconciliation can undo.

        W275774 TOK-4: `bind` MAKES THE LAUNCH TWO ACTS. Given a binding, this
        composes the deferred vector, creates an inert container, hands its
        identity to `bind` -- which is where the resource token records the
        exact container it now governs -- and only then asks the engine to run
        it. A `bind` that refuses means nothing ran, and the created container
        is settled by name like every other post-create exit here.

        `bind` RETURNS A PERMISSION, which is asked again immediately before the
        activation and must answer `True`. Review 14:54:16Z measured why: a
        starter suspended between the two acts activated a container whose token
        had expired in the meantime, because a successful binding was being read
        as a standing permission rather than as a fact about one past instant.

        Without `bind` the historical single act is unchanged, because an
        assignment governed by no resource token has nothing to bind to.
        """
        # Changed pool ceilings cannot prevent inspection/stop of an old
        # runtime. They constrain only a new launch, before engine effects.
        from ..job_manager import worker_resources
        worker_resources.resolve(self.resource_caps, self.resource_bounds)
        if bind is not None:
            boundaries.capability(bind, "an activation binding")
        # W194457, owner decision 2026-09-17 (OWNER-TRUSTED-IDENTITY): THERE IS
        # NO RUNTIME PROBE HERE AND THERE IS NOTHING TO ACTIVATE.
        #
        # An earlier cut of this Work started a throwaway container to MEASURE
        # what the host sees for a file the runtime creates, and made an
        # execution launch refuse until that measurement had been taken. The
        # owner selected a deliberately configured, trusted arrangement
        # instead: the deployment documents the supported host/container
        # mapping, this manager trusts it, and what is checked here is
        # CONFIGURATION rather than an experiment.
        #
        # The check is `run_vector`'s own -- it composes `--user` from the
        # deployment's minted identity and proves the composed argv declares
        # exactly that pair -- so it costs no engine round trip, and it is
        # below rather than here because argv composition is where a declared
        # setting can actually disagree with itself.
        #
        # WHEN THE ARRANGEMENT IS WRONG, THE FILESYSTEM SAYS SO. An engine that
        # remaps ids leaves entries this manager cannot open, and every one of
        # those refusals names the operation, the path and the errno -- see
        # `workspaces._prove_line_consumable` and `workspaces._access_failure`.
        # Nothing here claims the mapping was verified.
        if self.context_delivery is not None:
            # A's custody policy is manager-UID only. No production context
            # profile/normalization is qualified yet; deterministic tests
            # substitute the engine execution boundary explicitly.
            self._context_execution()
        taken = boundaries.document(
            request, "a start request", required=("labels", "operation_id"),
            optional=("input_root",))
        labels = _labels(taken["labels"])
        boundaries.identity(taken["operation_id"], "an operation identity")
        # W19784 second review [P0]: THE ROOT THAT WAS AUTHORIZED IS THE ROOT
        # THAT IS MOUNTED, and until this existed those were two operations.
        #
        # The manager proved one directory named the live assignment, this
        # attempt and the claimed input digest -- and then called an adapter
        # whose mount plan is owned at CONSTRUCTION and independent of it. The
        # plan could omit the input root, name the sibling workspace, or land
        # an allowed source somewhere other than `/input`. Every one of those
        # starts a worker over material nothing authorized, and the proof said
        # nothing about it because it was about a different value.
        #
        # So the authenticated source crosses the seam and is required here,
        # BEFORE the vector is composed and therefore before the engine can
        # have created anything.
        self._mounts_the_authorized_root(taken.get("input_root"))
        # W26291 re-review [P1]: A START WITHOUT A LAUNCH DOCUMENT IS REFUSED
        # HERE, and until this existed the canonical seam could create exactly
        # the unrunnable reference worker this Work exists to fix.
        #
        # The operand is optional at CONSTRUCTION because the runtime half of
        # this adapter -- list, observe, stop, destroy, seal, collect -- is
        # constructible without one, exactly as `outputs` is. It is not
        # optional at START: a container launched with nothing at
        # `/run/baton/launch.json` cannot correlate a single thing it says, and
        # "the worker refuses it later" is a container that died rather than a
        # delivery this manager declined.
        #
        # THE LABELS MUST BE THIS ADAPTER'S OWN IDENTITY. A runtime labelled
        # with a profile or adapter digest other than the one it is started
        # under is a runtime reconciliation would describe wrongly for the
        # rest of its life -- and the manager would be reading that
        # description rather than the image.
        # THE DELIVERY'S OWN ATTEMPT, before anything else and WITHOUT
        # settling it. Fifth review [P1]: nothing compared the mounted root's
        # attempt with the runtime's label, so an attempt-2-labelled container
        # could mount attempt-1's credential root -- and reconciliation and
        # restart would then look for that delivery under an identity it was
        # never recorded against.
        #
        # THIS EXIT DOES NOT TEAR ANYTHING DOWN, and that is the point. The
        # settlement asks the engine which runtimes carry THESE labels, and
        # these are the wrong attempt's: an empty answer about attempt-2 says
        # nothing about whether attempt-1's runtime holds the mount. A refusal
        # that acted on it would be inferring absence from the wrong question.
        # W26291: THE SAME RULE FOR THE LAUNCH DOCUMENT. One delivery belongs
        # to one attempt, and a container labelled for attempt 2 that mounts
        # attempt 1's launch document would be answering under attempt 1's
        # session -- every frame on the worker-entry channel binds to it, so
        # the mismatch would surface as a worker refusing its own manager.
        if self.launch_delivery is not None \
                and self.launch_delivery.attempt_id \
                != labels["runtime_attempt_id"]:
            _denied(f"this start labels the runtime for attempt "
                    f"{name_value(labels['runtime_attempt_id'])} and carries "
                    f"the launch document of attempt "
                    f"{name_value(self.launch_delivery.attempt_id)}; one "
                    f"delivery belongs to one attempt")
        # W110934: ONE INTEGRATION DELIVERY BELONGS TO ONE ATTEMPT, checked
        # here beside the other two and for the same reason -- and BEFORE the
        # settlement, because `_refused_start` asks the engine which runtimes
        # carry THESE labels, and an empty answer about attempt 2 says nothing
        # about whether attempt 1's runtime holds the target. Acting on it
        # would be inferring absence from the wrong question, and this is the
        # one delivery where that inference would report another attempt's
        # canonical target as torn down.
        if self.integration_delivery is not None \
                and getattr(self.integration_delivery, "attempt_id", None) \
                != labels["runtime_attempt_id"]:
            _denied(f"this start labels the runtime for attempt "
                    f"{name_value(labels['runtime_attempt_id'])} and carries "
                    f"the integration mounts of attempt "
                    f"{name_value(getattr(self.integration_delivery, 'attempt_id', None))}; "
                    f"one delivery belongs to one attempt, and nothing here "
                    f"can prove anything about the other attempt's runtimes")
        if self.credential_delivery is not None \
                and self.credential_delivery.attempt_id \
                != labels["runtime_attempt_id"]:
            _denied(f"this start labels the runtime for attempt "
                    f"{name_value(labels['runtime_attempt_id'])} and mounts "
                    f"the credential root of attempt "
                    f"{name_value(self.credential_delivery.attempt_id)}; one "
                    f"delivery belongs to one attempt, and the credential "
                    f"lifecycle is untouched because nothing here can prove "
                    f"anything about the other attempt's runtimes")
        # W26291 second re-review [P1]: A MISSING LAUNCH DOCUMENT REFUSES
        # THROUGH THE SETTLEMENT, not past it.
        #
        # This check used to sit above, calling `_denied` directly, with a
        # comment saying "nothing has been created yet, so there is nothing to
        # settle". That is true only when no OTHER provider has materialized
        # anything -- and a canonical adapter may already hold a credential
        # delivery whose root and live registration exist before `start` is
        # called at all. The refusal therefore stranded a bearer on a path
        # with no runtime id for the ordinary destroy crossing to name, which
        # is exactly the W26284 invariant this manager was corrected for once.
        #
        # AND IT SITS AFTER BOTH ATTEMPT CHECKS, deliberately. `_refused_start`
        # settles by asking which runtimes carry THESE labels, so a delivery
        # belonging to a different attempt must refuse ABOVE this line: an
        # empty answer about attempt 2 says nothing about attempt 1's runtime,
        # and acting on it would be inferring absence from the wrong question.
        if self.launch_delivery is None:
            self._refused_start(
                labels,
                f"this start carries no launch document; the worker reads "
                f"what it is from {name_value(launch.LAUNCH_TARGET)}, and a "
                f"container started without one cannot correlate anything it "
                f"says")
        for name in _LABELLED_IDENTITY:
            if labels[name] != self.identity[name]:
                self._refused_start(
                    labels,
                    f"this start labels the runtime "
                    f"{name_value(labels[name])} for {name} and the "
                    f"resolved identity is "
                    f"{name_value(self.identity[name])}; one delivery "
                    f"carries one identity, and a label that disagrees "
                    f"with what is started is what reconciliation would "
                    f"believe afterwards")
        # 05L-D round 2 (C-f): AN INTEGRATION LAUNCH ASKS NO LABEL LISTING FIRST.
        # Its container is created under the name derived from its start
        # operation, so Docker's own `run --name` conflict is the duplicate
        # check, and what holds that name is decided by the reconciler's one
        # ownership check. A second, label-listed belief here would duplicate
        # Docker. Every other launch keeps its listing.
        existing = self.list({"labels": labels}) if self.integration_delivery is None else ()
        if existing:
            self._refused_start(
                labels,
                f"{len(existing)} runtime(s) already carry these assignment "
                f"labels; starting another would compound it")
        # EVERYTHING FROM HERE TO THE ENGINE IS A REFUSING EXIT TOO.
        #
        # Fifth review [P1]: `_refused_start` covered the checks above and the
        # engine's own answer, and a `ContractRefusal` raised while COMPOSING
        # the vector went straight past it -- a mount collision, a malformed
        # operation id, an unmountable delivery. Those are the exits where the
        # duplicate probe has already proved the candidate set empty, so they
        # are the ones where settling is both safe and most obviously owed.
        try:
            # W33936 review [P0]: THE ROOT IS PROVED IMMEDIATELY BEFORE THE
            # ENGINE, and argv is not the proof.
            #
            # `--group-add` grants the container a share in a group. It says
            # nothing about the directory the engine is about to bind, and a
            # root whose group was changed after allocation -- by a restart
            # under a different configuration, by an operator, by a
            # redeployment -- produces a container holding a group its
            # workspace does not carry. That fails at the WORKER, mid-work,
            # with an assignment already live; here it is an ordinary refusal
            # with nothing started.
            #
            # EXECUTION ONLY, because consent mounts nothing and holds no
            # group: there is no root for it to be about.
            if self.posture == "execution":
                if self.workspace_group is None:
                    _denied(
                        "an execution runtime is given the deployment's "
                        "configured workspace group and this adapter holds "
                        "none; without it the worker holds no share in its own "
                        "workspace and cannot write the outputs this "
                        "assignment requires it to declare")
                workspaces._prove_execution_workspace(
                    self.assignment_roots, self.workspace_group.gid, labels)
            delivered = (self.credential_delivery.mounts()
                         if self.credential_delivery is not None else ())
            argv = run_vector(
                self.engine, image_digest=self.image_digest, labels=labels,
                assignment_roots=self.assignment_roots, posture=self.posture,
                mounts=self.mounts, credentials_delivered=delivered,
                resource_caps=self.resource_caps,
                launch_delivered=(self.launch_delivery.mount()
                                  if self.launch_delivery is not None
                                  else None),
                # W325695: AND THE TRUSTED LAYOUT SELECTION, passed WHOLE
                # rather than as its mount pair. `run_vector` has a proof to
                # make about the document -- that the identity it names is the
                # one being composed into `--user` -- and a pair of paths
                # carries nothing to prove that against.
                layout_delivered=self.layout_delivery,
                exchange_delivered=(
                    self.launch_delivery.exchange.mounts()
                    if self.launch_delivery is not None
                    and self.launch_delivery.exchange is not None
                    else None),
                # W198667: AND THE LOG ROOM, from the same delivery and for the
                # same reason. A stream discarded at start cannot be captured
                # later, so the room is bound when the container is created or
                # never. `None` is the honest answer for a launch that made no
                # room -- `_log_mounts` composes nothing from it.
                logs_delivered=(
                    self.launch_delivery.logs.mounts()
                    if self.launch_delivery is not None
                    and getattr(self.launch_delivery, "logs", None) is not None
                    else None),
                # W202663: and the per-attempt disk-backed scratch, absent
                # unless the deployment allocated one -- `_scratch_mount`
                # composes nothing from `None`.
                scratch_delivered=self.scratch_delivery,
                source_delivered=self.source_delivery,
                integration_delivered=self.integration_delivery,
                context_delivered=self.context_delivery,
                provider_home_delivered=self.provider_home_delivery,
                provider_selection=launch.payload_of(self.launch_delivery.document).get("provider_selection") if self.launch_delivery else None,
                name=_runtime_name(taken["operation_id"]),
                workspace_group=self.workspace_group,
                network=self.network, interactive=self.interactive,
                # W275774: DEFERRED EXACTLY WHEN SOMETHING WILL BIND. The
                # choice is the caller's presence of a binding rather than a
                # separate flag, so "governed by a token" and "created before
                # it runs" cannot fall out of step.
                activation=(ACTIVATE_DEFERRED if bind is not None
                            else ACTIVATE_IMMEDIATELY))
            if self.launch_delivery is not None and self.launch_delivery.exchange is not None:
                # run_vector validated these same read-only container targets.
                exchange.publish_fault_slots(self.launch_delivery.exchange,
                                             [os.path.basename(target) for _, target in delivered])
            # W110934: THE LAST PROOF BEFORE THE ENGINE, and it is deliberately
            # AFTER the duplicate probe, the workspace proof and the vector.
            #
            # Everything above can spend time: the engine is asked what already
            # carries these labels, the roots are re-proved, the argv is
            # composed. A grant that was live when the boundary was composed
            # may have been blocked in that window, and a directory may have
            # been replaced. So the live grant, the published assignment, the
            # retained binding and every bound inode are re-asked HERE, with
            # nothing between this and `self.run` but the call itself.
            #
            # IT IS A CUTPOINT AND NOT REVOCATION. A grant blocked after the
            # bind does not unmount it and no fence stops a running writer;
            # what this establishes is that nothing was bound without a grant
            # live at the last moment this manager could ask. The refusal takes
            # `_refused_start` like every other pre-engine exit, so a
            # materialized credential is settled rather than stranded.
            self._prove_integration_boundary(labels)
            if self.writer_trust is not None:
                from . import mount_reservations, writer_trust
                config = writer_trust.checked(self.writer_trust, self.control_store, self.writer_trust_digest)
                mounts = mount_reservations.vector_mounts(argv)
                if self.control_store is None or self.reserved_attempt != labels["runtime_attempt_id"]:
                    writer_trust.unknown()
                mount_reservations.reserve(self.control_store, self.reserved_attempt, mounts, phase="launch")
                proof = writer_trust.Proof(self, config)
                proof.observe([mount["source"] for mount in mounts if mount["writable"]])
                sockets = [region for endpoint in config["endpoints"] for region in writer_trust.prospective_regions(endpoint["socket"])]
                if any(writer_trust.overlaps(writer_trust.prospective_regions(mount["source"]), sockets) for mount in mounts):
                    writer_trust.unknown()
                # Every command uses the same pinned endpoint as the proof.
                argv[1:1] = ["--host", "unix://" + config["endpoints"][0]["socket"]]
        except ContractRefusal as refusal:
            # 05S: the refusal itself (its verifier classification); 05R round 4
            # (G3a): and the remedy it carries as `exits` keeps through this exit.
            self._refused_start(labels, refusal.message, refusal)
        # FROM HERE THE ENGINE MAY ALREADY HAVE CREATED SOMETHING.
        #
        # Sixth review [P1]: the guard above stopped at the vector, so the run
        # itself, the reading of its answer and the ownership of the returned
        # identity all escaped without a lifecycle decision -- and those are
        # precisely the exits where a container may exist. The caller got a
        # refusal with no `torn-down` or `unresolved` in it, and nothing asked
        # the engine whether anything was holding the mount.
        try:
            answer = self.run(argv)
            if answer["status"] != 0:
                _denied(f"the engine refused to start this runtime: "
                        f"{name_value(answer['stderr'][:MAX_DIAGNOSTIC])}")
            runtime_id = answer["stdout"].strip()
            if runtime_id:
                boundaries.identity(runtime_id, "a started runtime id")
        except ContractRefusal as refusal:
            self._refused_start(labels, refusal.message)
        # W275774 TOK-4: THE BINDING HAPPENS HERE, BETWEEN THE TWO ACTS.
        #
        # What exists at this point is a container with every mount declared
        # and NO PROCESS. The resource cannot be touched yet -- not because the
        # worker is well behaved, but because the host has not been asked to run
        # anything. So this is the only moment at which a binding is both
        # possible (the identity exists) and still ahead of every effect.
        #
        # A REFUSAL HERE IS A POST-CREATE EXIT, which is why it takes
        # `_refused_start` rather than returning: the inert container exists and
        # must be settled by name, exactly like the mount-disagreement exit
        # below. Nothing ran, and nothing is left for a later adoption to find
        # without a record.
        if bind is not None and runtime_id:
            try:
                permit = bind(runtime_id)
            except ContractRefusal as refusal:
                self._refused_start(
                    labels,
                    f"the created runtime {name_value(runtime_id)} could not "
                    f"be bound before activation, so it was not started: "
                    f"{refusal.message}")
            # W275774 review 14:54:16Z [P1]: THE PERMISSION IS ASKED AGAIN HERE,
            # AND A SUCCESSFUL BINDING IS NOT ITSELF A PERMISSION.
            #
            # The defect this closes was measured by an independent probe: bind
            # while the token was valid, suspend the starter until after expiry,
            # and this activated anyway -- because "bind returned" was being read
            # as "may run", which is a past-tense fact about a different instant.
            # A starter can be descheduled for any length of time between those
            # two engine calls, so the only answer worth acting on is the one
            # taken at the last moment this manager controls.
            #
            # THE ANSWER IS NOT THIS ADAPTER'S TO COMPUTE. It holds no token and
            # knows no lifecycle; what it holds is a capability the binding
            # returned, which re-reads the durable record and answers for that
            # instant. Anything other than a positive True -- including a
            # binding that returned no permission at all -- is a refusal, so a
            # caller cannot obtain an activation by omission.
            # W275774 review 15:00:16Z [P1]: A BOOLEAN IS NOT A PERMISSION.
            #
            # The previous cut accepted `permit() is True`, and an independent
            # probe walked straight through it: the permission was read while the
            # token was live, the resource was then settled and handed to
            # generation 2, and the stale `True` still admitted an activation of
            # generation 1's container. A verdict a caller computed earlier cannot
            # be told apart from a verdict that has since become false.
            #
            # SO WHAT IS REQUIRED IS THE ADMISSION RECORD ITSELF, naming the exact
            # container about to run. The resource owner mints it durably at the
            # moment it admits the activation, and while it is unresolved the
            # resource cannot be handed to a replacement -- so an admission that
            # exists and names this runtime is a fact about NOW rather than a
            # summary of an earlier read. A bare `True`, or a document about some
            # other container, is refused and nothing is activated.
            try:
                boundaries.capability(permit, "an activation permission")
                admitted = boundaries.document(
                    permit(), "an activation admission",
                    required=("domain", "generation", "container"),
                    optional=("owner",))
                if admitted["container"] != runtime_id:
                    _denied(f"the activation admission names container "
                            f"{name_value(admitted['container'])} and the created "
                            f"runtime is {name_value(runtime_id)}; an admission "
                            f"for another container admits nothing here")
            except ContractRefusal as refusal:
                self._refused_start(labels, refusal.message)
            # AND NOW, AND ONLY NOW, IT MAY RUN.
            #
            # A WINDOW REMAINS BETWEEN THIS ANSWER AND THE ENGINE, and no check
            # inside one process can close it. What makes it safe is the other
            # half of the contract, which lives in the token rather than here:
            # an expired generation whose launch was journalled is NOT returned
            # merely by expiring, so the resource is not handed to a replacement
            # until cessation is conclusively settled. A late activation can
            # therefore only ever be the generation that already holds the
            # resource -- never a second holder beside a replacement.
            try:
                activated = self.run(activation_vector(
                    self.engine, runtime_id=runtime_id))
                if activated["status"] != 0:
                    _denied(f"the engine refused to activate the bound "
                            f"runtime {name_value(runtime_id)}: "
                            f"{name_value(activated['stderr'][:MAX_DIAGNOSTIC])}")
            except ContractRefusal as refusal:
                self._refused_start(labels, refusal.message)
        if not runtime_id:
            # THE ENGINE SAID NOTHING. That is not "started something unnamed";
            # it is an answer this adapter cannot turn into an identity, and
            # inventing one would make every later comparison meaningless.
            #
            # AND IT IS A FAILURE ENDING FOR THE CREDENTIAL TOO. There is no
            # runtime id to write a lifecycle record against, so nothing later
            # could ever adopt or tear this delivery down by name -- the whole
            # reason the record is written after the engine answers.
            # W26291 re-review [P1]: AND FOR THE LAUNCH DOCUMENT TOO, for the
            # same reason and on the same evidence -- two manager-owned mounts,
            # two named endings, one absence question.
            return {"runtime_id": None, "labels": None,
                    **self._undelivered(labels)}
        # THE LIFECYCLE RECORD, WRITTEN ONLY ONCE THERE IS A RUNTIME TO NAME.
        # It exists so a restarted manager can prove the attempt, container,
        # mount and root agree before it adopts anything; a record written
        # before the engine answered would name a container that may not have
        # started, which is the one thing adoption must not believe.
        #
        # AND ITS FAILURE IS A POST-CREATE EXIT LIKE THE OTHERS. A container is
        # running by now, so a record this manager cannot publish leaves a
        # delivery nothing can later adopt or name -- which is exactly the
        # state the settlement exists to report rather than to leak.
        if self.credential_delivery is not None:
            try:
                self._credential_home().written_state(
                    self.credential_delivery.attempt_id,
                    self.credential_delivery.record(runtime_id=runtime_id))
            except ContractRefusal as refusal:
                self._refused_start(labels, refusal.message)
        # W110934 review [P1]: THE MOUNTS ARE OBSERVED, NOT ASSUMED FROM THE
        # ARGV. A returned identity says the engine created something; it says
        # nothing about what that something holds, and until this existed a
        # start answered success while ordinary observation reported a running
        # runtime with no integration binds at all.
        #
        # THE TWO OUTCOMES ARE DIFFERENT AND STAY DIFFERENT. A container the
        # engine positively describes with the WRONG binds is a start this
        # manager will not report as successful, so it takes the same
        # post-create settlement every other exit here takes. An observation
        # this adapter could not READ proves nothing either way: the runtime id
        # is answered with the uncertainty beside it rather than suppressed,
        # because a caller that cannot name the container cannot stop it, and
        # inventing a teardown from an unreadable answer is the automatic
        # recovery this boundary does not have.
        if self.integration_delivery is not None:
            observed = self.integration_mounts_agree(runtime_id)
            if not observed["agrees"] and observed["mounts"] is not None:
                self._refused_start(
                    labels,
                    f"the started runtime does not carry this integration's "
                    f"mounts: {observed['why']}")
        # THE ANSWER KEEPS ITS CLOSED CONTRACT. Review 2026-09-07T16-34-08Z
        # [P1]: this carried the observation back as an extra member, and
        # `attempts._started` -- the real consumer, one call after
        # `request_runtime_start` -- admits `runtime_id` and `labels` and
        # nothing else, so every integration start refused at the parser after
        # the container existed. An UNREADABLE observation therefore travels
        # the way every other runtime uncertainty travels in this manager: as
        # `observe`'s own state, which `attempts._observed` already consumes.
        # See `observe` below.
        return {"runtime_id": runtime_id, "labels": labels}

    # -- W110934: the fenced integration boundary ----------------------------

    def _prove_integration_boundary(self, labels):
        """The final grant, assignment and filesystem proof before the engine.

        DELEGATED TO THE OWNER, WHICH IS THE POINT. This adapter holds no
        coordinator handle and composes no assignment; what it holds is a
        capability the integration boundary minted, and that object re-asks the
        coordinator with the exact stores it was composed against. A boolean
        answered by a caller, or a proof this adapter performed from operands
        it was handed, would be this manager certifying its own grant.
        """
        if self.integration_delivery is None:
            return None
        from ..integration import oci_delivery

        # THE LABELLED PARTICIPANT CROSSES, because the boundary comparing
        # its own stored assignment against a fresh composition through its own
        # profile is the document agreeing with itself. Review [P1]: one engine
        # runtime was started labelled `baton.foreign` under a grant held by
        # somebody else, and every check passed because none of them asked who
        # this start was for.
        return oci_delivery.revalidate_boundary(
            self.integration_delivery, participant=labels["participant"],
            workspace_group=self.workspace_group)

    def integration_mounts_agree(self, runtime_id):
        """Whether a live runtime's binds ARE this attempt's integration plan.

        A RETURNED IDENTITY IS NOT PROOF OF MOUNTS, which is the rule the
        credential family already keeps: what the engine created is a question
        for the engine, and adoption after a restart has to ask it rather than
        compare a document this manager wrote against itself.

        `uncertain` IS AN ANSWER AND IT IS HELD. An engine whose shape this
        adapter cannot read proves nothing, so it is reported as unproved
        rather than rounded to agreement -- and an integration whose mounts are
        unproved is one an operator looks at, never one this manager resumes.
        """
        if self.integration_delivery is None:
            _denied("this adapter carries no integration mount boundary, so "
                    "there is nothing to compare a runtime's binds against")
        from ..integration import oci_delivery

        observed = self.observe(runtime_id)
        why = oci_delivery.observed_disagreement(self.integration_delivery,
                                                 observed["mounts"])
        return {"runtime_id": runtime_id, "state": observed["state"],
                "agrees": why is None, "why": why,
                "mounts": observed["mounts"]}

    def recover_credentials(self, request, *, seconds=None):
        """W6634: restart recovery, against the LIVE runtime or not at all.

        Fourth review [P1], twice over. Adoption compared a self-authored
        record with locally derived paths and its own files -- document
        consistency rather than the approved boundary -- and nothing in
        production called it, `read_state` or `discard_orphans` at all. A
        recovery path that exists only in a test is a recovery path this
        manager does not have.

        THE APPROVED BOUNDARY, in the order it is written: recovery is admitted
        only when the ATTEMPT, the CONTAINER, the MOUNTS and the ROOT all
        agree. Three of those four are facts about a live container, so three
        of them come from the engine and are compared here; the record supplies
        what was intended and the engine supplies what is.

        AND THE DISAGREEMENT PATH IS THE POINT. It fails closed, accepts no
        output, stops the worker and performs bounded orphan cleanup -- and
        the cleanup is conditional on the stop being PROVED, because removing a
        mount source out from under a container this manager cannot say is gone
        is the one act worse than leaving it.
        """
        taken = boundaries.document(request, "a credential recovery request",
                                    required=("attempt_id", "assignment",
                                              "context"))
        attempt = boundaries.identity(taken["attempt_id"],
                                      "a credential attempt id")
        # THE ASSIGNMENT IS OWNED AT THIS DOOR rather than inside the helper
        # that composes the labels. A private helper's parameters are internal
        # values of the operation that called it -- owning them there would be
        # a second owner for one crossing, and the boundary inventory reports
        # the helper's rules as owning nothing.
        expect = boundaries.document(taken["assignment"],
                                     "a recovery assignment",
                                     required=("work_ref", "participant",
                                               "generation"))
        work = boundaries.document(expect["work_ref"], "a recovery work ref",
                                   required=("authority_uuid", "work_id"))
        # W16823: THE TRUSTED CONTEXT, owned at this door beside the
        # assignment and for the same reason -- it is now part of the label set
        # this recovery SELECTS on, so a recovery carrying the wrong principal
        # would list nothing and conclude a delivery was never made.
        context = boundaries.document(taken["context"],
                                      "a recovery authorization context",
                                      required=LABEL_CONTEXT)
        home = self._credential_home()
        record = home.read_state(attempt)
        labels = self._attempt_labels(attempt, expect, work, context)
        if record is None:
            # NOTHING TO ADOPT IS NOT NOTHING TO DO. A root with no record is
            # an attempt that was materialized and never launched, or one whose
            # record this manager already removed; either way no live delivery
            # owns it, so it is exactly what bounded orphan cleanup is for.
            # ONLY THIS ATTEMPT'S ROOT. A `CredentialHome` is
            # assignment-scoped and can hold sibling attempts, and "attempt-1
            # has no record" is not evidence about attempt-2.
            return {"lifecycle_state": "absent",
                    "orphans": home.discard_orphan(attempt)}
        existing = self.list({"labels": labels}, seconds=seconds)
        if len(existing) != 1:
            # AMBIGUOUS, so nothing here is exactly identified and nothing is
            # acted on. M60437 / W32385.
            return self._recovery_failed(
                home, attempt, existing,
                f"{len(existing)} runtime(s) carry this attempt's labels; "
                f"recovery adopts one exactly identified container and "
                f"refuses every other count")
        runtime_id = existing[0]["runtime_id"]
        if record["runtime_id"] != runtime_id:
            # MISMATCHED, likewise: the engine's live runtime is not the one
            # this manager's own record names.
            return self._recovery_failed(
                home, attempt, existing,
                f"the live runtime is {name_value(runtime_id)} and the "
                f"lifecycle record names {name_value(record['runtime_id'])}")
        observed = self.observe(runtime_id, seconds=seconds)
        disagreement = _mounts_disagree(observed["mounts"], record)
        if disagreement is not None:
            # EXACTLY IDENTIFIED. The labels and the record agree on WHICH
            # runtime this is; what disagrees is what it has mounted. This is
            # the one candidate the ruling permits stopping.
            return self._recovery_failed(home, attempt, existing,
                                         disagreement, exact=runtime_id)
        # EVERY IDENTITY AGREED, so the record may now be believed about the
        # one thing the engine cannot answer: which bearer belongs to which
        # slot. `adopt` re-registers from this manager's own files.
        # W52800: RECOVERY PROVES THE RULED SLOT, so it needs the same grant
        # the start composed `--group-add` from. This adapter already holds it
        # -- it is the one it validated at construction -- so the two halves of
        # the grant are one capability rather than two lookups.
        return {"lifecycle_state": "adopted", "runtime_id": runtime_id,
                "delivery": home.adopt(record, attempt_id=attempt,
                                       runtime_id=runtime_id,
                                       workspace_group=self.workspace_group,
                                       file_slots=["codex"] if self.codex_image_receipt else ())}

    def _recovery_failed(self, home, attempt, existing, why, *, exact=None):
        """Fail closed: no output, stop only what is exactly identified,
        bounded orphan cleanup.

        THE ORDER MATTERS AND THE CLEANUP IS CONDITIONAL. A stop this adapter
        cannot prove leaves a container that may still be reading the mount, so
        the attempt's own root stays LIVE for the cleanup pass and the refusal
        says the credential lifecycle is unresolved. Reporting a clean ending
        there would be exactly the cleanup uncertainty the ruling forbids.

        AND `exact` IS WHAT MAY BE STOPPED AT ALL. W55758 review
        (2026-09-01T10:56:54Z) [P1]: this stopped EVERY candidate it had
        listed, including the ambiguous and mismatched ones. W32385's
        signed-off restart contract and M60437 both say identity mismatch,
        multiplicity and observation uncertainty fail closed WITHOUT removing
        unrelated candidates -- so only the caller that proved one identity
        exactly names it here, and every other runtime is left where it is and
        reported. W6634's stop-every-candidate wording is a terminal
        non-satisfying spike's provisional text, not the live rule.

        WHAT IS LEFT BEHIND TRAVELS WITH THE REFUSAL. Automatic reconciliation
        of an unknown runtime is out of scope for initial v12, which makes the
        REPORT the deliverable: each surviving candidate is observed once more
        after the stop and carried as its own exact locator, state and reason.
        """
        stopped = []
        for entry in existing:
            if entry["runtime_id"] != exact:
                continue
            answer = self.stop({"runtime_id": entry["runtime_id"],
                                "operation_id": f"runtime.stop:{attempt}"})
            stopped.append(answer["state"] == "absent")
        # ZERO CANDIDATES IS POSITIVE ABSENCE, not an unproved stop.
        #
        # Seventh review [P1]: `bool(stopped) and all(stopped)` is False for an
        # empty list, so a stale record whose exact engine query returned
        # nothing reported UNRESOLVED and kept both the root and the record --
        # and every later recovery repeated it. That is the same
        # non-convergence the last round corrected one layer up, arriving
        # through an empty-sequence idiom instead.
        #
        # A SUCCESSFUL query that names no runtime is the engine answering
        # about this exact attempt: there is nothing to stop, so nothing can be
        # holding the mount, and targeted cleanup may settle it. `list` refuses
        # rather than returning empty when it could not ask, so an empty answer
        # here is an answer.
        #
        # AND AN EMPTY `stopped` NO LONGER MEANS ABSENCE ON ITS OWN, because
        # this method now declines to stop candidates it may not touch. The
        # zero-candidate answer is still positive absence; a candidate left
        # standing is not.
        gone = all(stopped) if stopped else not existing
        orphans = (home.discard_orphan(attempt) if gone
                   else {"discarded": [], "remaining": 1, "bounded": False})
        left = [seen for seen in (self._left_behind(entry["runtime_id"])
                                  for entry in existing)
                if seen["state"] != "absent"]
        refusal = ContractRefusal(
            "refused", "precondition",
            f"this attempt cannot be recovered: {why}. No output is accepted, "
            f"{len(stopped)} exactly identified runtime(s) were stopped and "
            f"{len(left)} were left untouched and reported, and the "
            f"credential lifecycle is "
            f"{'settled by cleanup' if gone else 'UNRESOLVED'} after "
            f"discarding {len(orphans['discarded'])} orphaned root(s)")
        # THE EVIDENCE RIDES THE REFUSAL, because the refusal is the only
        # thing this operation returns to a caller that has to write the
        # recovery record. Both members are absent-safe on purpose: a caller
        # reading them off any other refusal gets nothing rather than a guess.
        refusal.runtime_zombies = tuple(left)
        refusal.stopped_runtime = exact if stopped else None
        raise refusal

    def _left_behind(self, runtime_id):
        """One runtime this refusal is leaving on the host, as the engine
        sees it AFTER the stop that was or was not issued.

        AN UNREADABLE ANSWER IS `uncertain` RATHER THAN A SECOND REFUSAL. This
        runs inside the composition of a refusal that already has its reason,
        and letting an engine's malformed answer about a bystander replace it
        would lose the account of what this recovery actually did.
        """
        try:
            seen = self.observe(runtime_id)
        except ContractRefusal as unreadable:
            return {"runtime_id": runtime_id, "state": "uncertain",
                    "why": f"the engine's answer about this runtime could "
                           f"not be read: "
                           f"{unreadable.message[:MAX_DIAGNOSTIC]}"}
        return {"runtime_id": runtime_id, "state": seen["state"],
                "why": seen["why"]}

    def _attempt_labels(self, attempt_id, expect, work, context):
        """The frozen label set that selects THIS attempt's runtimes.

        The same composition `_quiesced` performs: the request carries the
        attempt, the four parts of the assignment and W16823's trusted
        authorization context, and this adapter has owned the three resolved
        digests since construction. Every operand arrives already proved -- see
        the caller.
        """
        return documents.runtime_labels(
            runtime_attempt_id=attempt_id,
            authority_uuid=work["authority_uuid"],
            work_id=work["work_id"],
            participant=expect["participant"],
            generation=expect["generation"],
            principal=context["principal"],
            effective_scope=context["effective_scope"],
            profile_digest=self.identity["profile_digest"],
            policy_digest=self.identity["policy_digest"],
            adapter_digest=self.identity["adapter_digest"])

    def _refused_start(self, labels, why, refusal=None):
        """Refuse a start AND settle the credential it was going to deliver.

        EVERY refusing exit from `start` comes through here, because the
        materialization happened before this adapter was built: a start that
        raises without settling leaves a volatile root and a live registration
        that the single `destroy` path can never reach, since there is no
        runtime id to name them by. The fourth review found one such exit; the
        duplicate-start and disagreeing-label exits are the same shape and are
        corrected with it rather than after the next review.
        """
        # W55758 review [P1]: this exit has no destroy command and therefore
        # no `runtime_attempt_id` to bind an orphan teardown against. A start
        # this adapter never completed is not a path an unbound credential
        # ending may ride on, so it is refused rather than performed -- and it
        # is unreachable in practice, because a recovery adapter starts
        # nothing.
        self._bound_orphan(None, "a refused-start")
        settled = self._undelivered(labels)
        said = (f"the credential delivery is "
                f"{settled['credentials']['lifecycle_state']} and the launch "
                f"document is {settled['launch']['lifecycle_state']}")
        if getattr(refusal, "temp_space_new_run", False) is True and self.integration_start:
            # rc.11 batch (owner option C): AN INTEGRATION START states 05R's remedy for
            # it, as 05R's own composer refusal did: the sentence ends in what delivers
            # the scratch (`_SCRATCH_REMEDY`, `temp_space.deliver`) and carries the `none`
            # exit, then the credential settlement below, as every refused start does.
            refusal = _no_command(ContractRefusal(refusal.category, refusal.code, (getattr(refusal, "temp_space_plain", None)
                                                  or refusal.temp_space_cause) + ". " + _SCRATCH_REMEDY), _SCRATCH_REMEDY)
            why = refusal.message
        elif getattr(refusal, "temp_space_new_run", False) is True:
            # C-f (05S review r1): the verifier directory was lost after the
            # start was journalled. Its classification stays, and it no longer
            # names a re-run that would be refused.
            from .temp_space import _verifier_started
            raise _verifier_started(refusal, said)
        denied = ContractRefusal("policy", "denied", f"{why}; {said}")
        # 05R round 4 (G3a): a refusal that carries its remedy as `exits`
        # (the scratch delivery's) keeps it through this exit.
        exits = getattr(refusal, "exits", None)
        if exits:
            attach(denied, exits)
        raise denied

    def _undelivered(self, labels):
        """W6634: the credential ending for a start that produced no runtime.

        THE ANSWER IS KEPT ON THIS ADAPTER as well as returned, because the
        caller that composes the refusal is not the only one that needs it:
        see `settlement` for the deployment this was invisible to.

        Fourth review [P1]: a start the engine declined raised immediately, so
        the volatile root and the live registration stayed while no runtime id
        and no lifecycle record existed. The single `destroy` path this Work
        claims cannot reach a delivery it cannot name, so that bearer was
        stranded for the life of the process.

        THE ORDER IS STILL THE APPROVED ONE, which is why this cannot simply
        tear down: the registry is released only after nothing can be reading
        the mount. A declined start is strong evidence that nothing does, and
        it is not proof -- an engine can create a container and then fail, and
        it can fail while answering nothing about what it created. So this
        ASKS: if no runtime carries this attempt's labels, no runtime can hold
        the mount and the delivery settles; anything else is `unresolved`.

        UNRESOLVED IS AN ANSWER, NOT A FAILURE TO ANSWER. The caller's refusal
        carries it, so a start that failed and left a live credential is
        distinguishable from one that failed cleanly -- which is exactly what
        "cleanup uncertainty is not settlement" requires.
        """
        self.settlement = self._settling(labels)
        return self.settlement

    def _settling(self, labels):
        """The settlement itself. Split from the recording above so that every
        one of its exits is kept without repeating the assignment at each."""
        # ONE LISTING, TWO ENDINGS. W26291 re-review [P1]: the launch root had
        # no ending at all, so a refused start left it behind -- and it is not
        # the credential's dependent, because a delivery with no credential
        # still has a launch document. The absence question is asked once and
        # both mounts are settled on the answer.
        undelivered = {"lifecycle_state": "not-delivered"}
        # W55758: an orphan teardown is a credential ending exactly as a
        # delivery is, so it counts here too -- a start that never completed
        # for an attempt whose material this deployment can name still has
        # something to settle.
        held = (self.credential_delivery is not None
                or self.credential_orphan is not None)
        if not held and self.launch_delivery is None:
            return {"credentials": undelivered, "launch": undelivered}
        why = None
        try:
            existing = self.list({"labels": labels})
        except ContractRefusal as refusal:
            why = refusal.message
        else:
            if existing:
                why = (f"{len(existing)} runtime(s) carry this attempt's "
                       f"labels after a start this adapter did not complete, "
                       f"and any of them may hold the mount")
        launched = self._launch_ended(why is None, why)
        if why is not None:
            return {"credentials": ({"lifecycle_state": "unresolved",
                                     "why": why} if held else undelivered),
                    "launch": launched}
        if not held:
            return {"credentials": undelivered, "launch": launched}
        if self.credential_delivery is None:
            return {"credentials": self.credential_orphan.tear_down(),
                    "launch": launched}
        return {"credentials": self._credential_home()
                                   .tear_down(self.credential_delivery),
                "launch": launched}

    def _launch_ended(self, proved_absent, why):
        """W26291 re-review [P1]: the launch root's ONE ending.

        `launch.discard` existed and nothing production ever called it, so a
        refused start and a runtime proved absent both left an attempt-private
        root and a world-readable document behind for good -- unbounded manager
        storage, and an implementation claim that was simply false.

        DISCARDED ONLY ON THE EVIDENCE THAT NOTHING CAN HOLD THE MOUNT, which
        is why this is called from the two places that establish it rather than
        from `destroy` or `_refused_start` directly. A document removed under a
        container that may still be reading it is an ending reported before it
        happened -- the same rule the credential root is held to, on the mount
        beside it.

        Answers a state rather than nothing, so a caller can tell a launch
        document that ended from one that was never delivered.
        """
        if self.launch_delivery is None:
            # NOT `absent`, which is what the RUNTIME state beside this says.
            # One word meaning two things in one document is how a reader
            # concludes a launch document was removed because a container was.
            if self.removed_launch_root is not None:
                if proved_absent:
                    try:
                        os.lstat(self.removed_launch_root)
                    except FileNotFoundError:
                        return {"lifecycle_state": "torn-down"}
                return {"lifecycle_state": "unresolved", "why": "previously removed launch root or runtime is present"}
            return {"lifecycle_state": "not-delivered"}
        if not proved_absent:
            return {"lifecycle_state": "unresolved", "why": why}
        if launch.discard(self.launch_delivery.root):
            return {"lifecycle_state": "torn-down"}
        return {"lifecycle_state": "unresolved",
                "why": f"the launch root "
                       f"{name_value(self.launch_delivery.root)} is still "
                       f"present after removal"}

    def list(self, request, *, seconds=None):
        """Every runtime carrying EXACTLY these labels, each one typed."""
        from . import custody as _custody

        taken = boundaries.document(request, "a list request",
                                    required=("labels",))
        labels = _labels(taken["labels"])
        answer = self.run(list_vector(self.engine, labels=labels),
                          seconds=None if seconds is None
                          else _custody.allowed(seconds, LIST_SECONDS))
        if answer["status"] != 0:
            _denied(f"the engine could not list runtimes: "
                    f"{name_value(answer['stderr'][:MAX_DIAGNOSTIC])}")
        found = []
        for line in answer["stdout"].splitlines():
            if not line.strip():
                continue
            entry = _decoded(line, "an engine listing entry")
            if type(entry) is not dict:
                _refuse(f"an engine listing entry is one record; this is "
                        f"{name_value(entry)}")
            runtime_id = _one_of(entry, ("ID", "Id", "ContainerID"),
                                 "an engine listing entry")
            boundaries.identity(runtime_id, "a listed runtime id")
            labels_of = self._labels_of(entry)
            # THE RUNNING IMAGE, AND IT IS THE ENGINE'S OWN FACT.
            #
            # Review [P1]: the image account was one-way. It chose the start
            # argv and was never asked about again, so a restarted adapter
            # resolved to image B adopted a runtime the engine says is running
            # image A the moment its profile and adapter labels still matched
            # -- and everything downstream then reasoned about B while A was
            # running.
            #
            # Read from the LISTING rather than from a label, because a label
            # is what this manager wrote about a delivery and the engine's
            # record is what is actually running. The two are only the same
            # while nobody has lied or replaced anything, which is precisely
            # the case reconciliation exists for.
            image = _image_identity(
                _one_of(entry, _LISTED_IMAGE, "an engine listing entry"),
                "a listed runtime's image")
            resolved = _image_identity(self.identity["image_digest"],
                                       "the resolved image")
            if image != resolved and not (self.codex_image_receipt and self._image_resolution("sha256:" + image) is not None):
                _denied(f"runtime {name_value(runtime_id)} carries this "
                        f"assignment's labels and the engine reports it "
                        f"running a different image than the one this "
                        f"delivery resolved; one delivery carries one "
                        f"identity, and labels alone cannot make a stale "
                        f"image this adapter's runtime")
            # THE COMPLETE RETURNED RECORD, against the record that was
            # ASKED FOR.
            #
            # Review [P0]: engine-side selection is not proof that a returned
            # row has the values requested. A compatible engine may ignore a
            # filter, engine state may be stale or hand-edited, and -- now
            # that only the attempt id selects -- every other member arrives
            # unchecked unless this says otherwise. A candidate that carries
            # this attempt id and contradicts the request is WRONG, not
            # absent, and refusing it here is what stops `start` reading an
            # empty set and creating a duplicate.
            for name in documents.RUNTIME_LABELS:
                if labels_of[name] != labels[name]:
                    _denied(f"runtime {name_value(runtime_id)} carries this "
                            f"attempt's id and is labelled "
                            f"{name_value(labels_of[name])} for {name} where "
                            f"this delivery asked for "
                            f"{name_value(labels[name])}; one delivery "
                            f"carries one identity")
            # AND THE LABELLED HALF OF THE RESOLVED IDENTITY, which is a
            # different question: the loop above asks whether this runtime is
            # the one the CALLER named, and this asks whether it is the one
            # THIS ADAPTER resolved. `list` is reachable without `start`, so
            # neither implies the other.
            for name in _LABELLED_IDENTITY:
                if labels_of[name] != self.identity[name]:
                    _denied(f"runtime {name_value(runtime_id)} is labelled "
                            f"{name_value(labels_of[name])} for {name} and "
                            f"this delivery resolved "
                            f"{name_value(self.identity[name])}; one delivery "
                            f"carries one identity")
            found.append({"runtime_id": runtime_id, "labels": labels_of})
        return found

    def stop(self, request):
        """Order a stop, then PROVE what became of the runtime.

        A stop acknowledgement is the engine saying it accepted an order. What
        the manager needs is what is true afterwards, so this inspects the exact
        identity and answers `quiescent`, `running`, `absent` or `uncertain` --
        and `uncertain` is the honest answer whenever the engine's account does
        not settle the question.

        THE CANCELLATION'S STOP, and only that. `attempts._order_quiescence` is
        its one crossing owner: a cancellation fences the assignment at the
        authority first and stops the runtime after, and this is the second half
        of that ordering. The expiry sweep's stop is `stop_expired` below.
        """
        return self._stopped(request, "a stop request")

    def stop_expired(self, request):
        """The RECEIPT-FREE EXPIRY STOP, as its own capability.

        W275774 review 2026-09-26T20-07-17Z. `intake.reclaim_expired_resource`
        crossed `stop` too, so one capability had two crossing owners -- which
        the boundary inventory refuses, and rightly: the two acts differ in what
        authorizes them. A cancellation's stop follows an authority fence over a
        live assignment. A reclaim's stop follows nothing but an OVERDUE TOKEN
        GENERATION: there is no fence, no intake receipt and no destroy receipt,
        because a sweep is not an assignment ending and must not drag the
        authority into one.

        THE SEMANTICS ARE THE SAME BY CONSTRUCTION, which is why this is a name
        and a core rather than a second implementation. Same exact identity,
        same operation identity riding with it, same engine vector and timeout,
        same prove-afterwards answer -- two orders that agree until one is
        edited is the failure this avoids.
        """
        return self._stopped(request, "an expiry stop request")

    def _stopped(self, request, what):
        """The one ordered-then-proved stop both capabilities are."""
        taken = boundaries.document(request, what,
                                    required=("runtime_id", "operation_id"))
        runtime_id = boundaries.identity(taken["runtime_id"], "a runtime id")
        boundaries.identity(taken["operation_id"], "an operation identity")
        ordered = self.run(stop_vector(self.engine, runtime_id=runtime_id))
        observed = self.observe(runtime_id)
        return {"runtime_id": runtime_id,
                "ordered": ordered["status"] == 0,
                "state": observed["state"],
                "why": observed["why"]}

    def destroy(self, command):
        """Remove one runtime and PROVE it is gone.

        W6629 review [P1]: this took a bare runtime id, so the manager's whole
        `runtimeDestroyBody` -- the assignment, the attempt, the intake receipt
        digest and the retention policy digest that AUTHORIZE the destruction
        -- stopped at the boundary. The body crosses now.

        NOTHING IN IT IS INTERPRETED HERE. This core answers facts about an
        engine and decides nothing: the identity is what it acts on, and the
        rest is the manager's authorization travelling with its command rather
        than being reconstructed on this side.
        """
        # W6636: THE OPERATION RIDES BESIDE THE BODY, and this contract has to
        # say so. `intake.authorize_cleanup` delivers
        # `{**destroy_command(...), "operation": ...}` -- which this very
        # docstring describes -- while the member list named only the body, and
        # `boundaries.document` refuses an unrecognised member rather than
        # ignoring it. So the composed lifecycle refused at the destroy
        # crossing, one step past the retention seam that was missing
        # altogether. Surfaced by composing the arc; invisible to either side's
        # own suite, because each was right about its own half.
        return self._destroy_command(command, require_absence=False)

    def finish_removed_runtime(self, command):
        """Finish delivery teardown only after observing the already removed exact runtime."""
        return self._destroy_command(command, require_absence=True)

    def _destroy_command(self, command, *, require_absence):
        taken = boundaries.document(command, "a destroy command",
                                    required=documents.DESTROY_COMMAND,
                                    optional=("operation",))
        return self._removed(taken["runtime_id"], "a destroyed",
                             attempt_id=taken["runtime_attempt_id"], require_absence=require_absence)

    def retire_stopped(self, command):
        """Owner-selected retirement; never use removal to stop an active runtime."""
        held = boundaries.document(command, "an owner settlement retirement",
            required=("attempt_id", "runtime_id", "assignment", "operation"))
        observed = self.observe(held["runtime_id"])
        if observed["state"] not in ("quiescent", "absent"):
            raise ContractRefusal("refused", "precondition", "settlement exact runtime termination is unproved")
        return self._removed(held["runtime_id"], "an owner-settled",
            attempt_id=held["attempt_id"], require_absence=observed["state"] == "absent")

    def destroy_failed_start(self, command):
        """W34998: remove the runtime a FAILED START created, and prove it.

        A start that reached the engine, created a container and then failed
        leaves an exact runtime and NO INTAKE RECEIPT -- nothing was frozen,
        collected or admitted, so there is no receipt to authorize a removal
        with. `destroy` requires one, correctly, so this ending had no way
        through it at all: that is the gap approver ruling M34998/M34999
        creates this method to close.

        A SIBLING, AND DELIBERATELY NOT A UNION. `destroy` does not learn to
        accept this body and this does not fall back to `destroy`. A receiver
        that took either would let a caller authorize a removal with whichever
        digest it happened to be holding -- and the two digests mean opposite
        things: a receipt says material was taken into custody under a policy,
        a failure record says a start did not happen. Keeping the member sets
        closed is what makes a cross-called body a refusal rather than a
        silently accepted authorization.

        THE SAME CORE, ONE STEP LATER. What follows the body -- force-remove
        the exact identity, observe it, settle the credential and launch
        deliveries on positive absence and only on that -- is `_removed`,
        shared with `destroy` rather than written twice. Two implementations of
        an ordered teardown are two orders that agree until they do not.

        AND NOTHING HERE TOUCHES THE RESULT DIRECTORY. The unique directory a
        failed start left behind was created untrusted and stays in place
        untrusted: this method does not read, copy, validate, freeze, collect,
        admit, quarantine or delete it. W32648 owns what becomes of it.
        """
        taken = boundaries.document(
            command, "a failed-start destroy command",
            required=documents.FAILED_START_DESTROY_COMMAND,
            optional=("operation",))
        return self._removed(taken["runtime_id"], "a failed-start",
                             attempt_id=taken["runtime_attempt_id"])

    def destroy_refused_session(self, command):
        """W32576: remove the runtime a REFUSED HANDSHAKE leaves running.

        THE THIRD SIBLING, and a sibling for the reason the second one is. A
        session that answered a wire version this manager never certified has
        no intake receipt -- nothing was frozen, collected or admitted -- and
        it is not a failed start either: the container is RUNNING, and running
        an agent this manager cannot speak to. Neither existing body describes
        that, and a receiver that accepted whichever body arrived would let a
        caller spend one ending's authorization on another's.

        THE SAME CORE, AND THE SAME ORDER. `_removed` force-removes the exact
        identity, observes it, and settles the credential and launch
        deliveries on positive absence and only on that. Running is not a
        different teardown; it is the same teardown, and `docker rm --force`
        is what makes it one.

        AND NOTHING HERE TOUCHES THE RESULT DIRECTORY. Whatever the worker
        wrote before the handshake refused was written by a worker this
        manager never negotiated with, so it began untrusted and stays
        untrusted and in place. W32576 owns what becomes of it.
        """
        taken = boundaries.document(
            command, "a refused-session destroy command",
            required=documents.REFUSED_SESSION_DESTROY_COMMAND,
            optional=("operation",))
        return self._removed(taken["runtime_id"], "a refused-session",
                             attempt_id=taken["runtime_attempt_id"])

    # -- W43975: the typed directory-custody seam ---------------------------

    @property
    def custodian_image_digest(self):
        """The identity of the helper THIS adapter would run a custody act as.

        Exposed as a read rather than left to a caller to fish out of
        `identity`, because it is a SIGNATURE input for the per-root receipt:
        a changed custodian must collide rather than replay an answer about a
        different helper.
        """
        return self.identity["image_digest"]

    def remove_stopped_writer(self, runtime_id):
        """Drop the stopped runtime's restartable mounts without tearing down retained delivery."""
        from .answered_recovery import refuse
        before = self.observe(runtime_id)
        if before["state"] == "absent":
            return
        if before["state"] != "quiescent":
            refuse("unable attempt runtime is not positively stopped")
        # Non-forced removal refuses an intervening restart. Ordinary governed
        # cleanup still owns the delivery teardown and reservation return.
        self.run([self.engine, "rm", "--volumes", runtime_id], seconds=30)
        if self.observe(runtime_id)["state"] != "absent":
            refuse("unable attempt runtime removal has not established absence")

    def prove_no_writable_mount(self, root):
        """Also inspect foreign and stopped containers which could write this line.

        W386542: the proof is about every container the engine holds, running or
        exited, because an exited container can be restarted. Each writable mount
        is judged by where it writes now or would write after a restart:
          - a bind, by its source; a missing source by the place a restart would
            recreate it (`answered_recovery.prospective_regions`);
          - a local volume, by its engine-managed data directory, or by the host
            path its bind options name; tmpfs-backed volumes write no host path;
          - any other volume driver, option set or mount type that cannot be
            located holds recovery.
        Overlap with the implementation line, and any uncertainty, refuses. Each
        refusal names the container, the mount type and the underlying cause.
        """
        from .answered_recovery import refuse, mount_regions, prospective_regions, overlaps
        if self.writer_trust is not None:
            from . import writer_trust, mount_reservations
            roots = [root]
            if self.control_store is not None and self.reserved_attempt is not None:
                roots += mount_reservations.roots(self.control_store, self.reserved_attempt)
            if self.reserved_attempt is not None and not mount_reservations.roots(self.control_store, self.reserved_attempt):
                writer_trust.unknown()
            return writer_trust.Proof(self, writer_trust.checked(self.writer_trust, self.control_store, self.writer_trust_digest)).observe(sorted(set(roots)))
        protected = mount_regions(root)
        listed = self.run([self.engine, "ps", "--all", "--no-trunc", "--format", "{{.ID}}"], seconds=30)
        if listed["status"] != 0:
            refuse("container inventory unavailable for writer exclusion (" + _first_line(listed.get("stderr")) + ")")
        for runtime in listed["stdout"].splitlines():
            if not re.fullmatch("[0-9a-f]{64}", runtime):
                refuse("container inventory returned an unknown identity")
            raw = self.run([self.engine, "inspect", "--type", "container", "--format", "{{json .Mounts}}", runtime], seconds=30)
            try:
                mounts = json.loads(raw["stdout"])
            except ValueError:
                mounts = None
            if raw["status"] != 0 or not isinstance(mounts, list):
                refuse(f"container {runtime}: mount observation is incomplete (" + _first_line(raw.get("stderr")) + ")")
            for mount in mounts:
                if not isinstance(mount, dict) or type(mount.get("RW")) is not bool:
                    refuse(f"container {runtime}: unknown container mount access")
                kind = mount.get("Type")
                if not mount["RW"] or kind == "tmpfs":
                    continue
                source = mount.get("Source")
                where = f"container {runtime} {kind if isinstance(kind, str) else 'untyped'} mount {source!r}"
                try:
                    if kind == "bind":
                        exposed = prospective_regions(source)
                    elif kind == "volume":
                        exposed = self._volume_regions(mount)
                    else:
                        if not isinstance(source, str) or not os.path.isabs(source):
                            refuse("unknown writable container mount source")
                        exposed = mount_regions(source)
                except ContractRefusal as refusal:
                    refuse(f"{where}: writer exclusion is uncertain: {refusal.message}")
                if overlaps(exposed, protected):
                    refuse(f"{where}: a container retains a writable mount overlapping the implementation line")

    def _volume_regions(self, mount):
        """Where one writable named volume writes on the host, or a refusal."""
        from .answered_recovery import refuse, lexical_regions
        name = mount.get("Name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
            refuse("volume mount has no usable volume name")
        answer = self.run([self.engine, "volume", "inspect", "--format", "{{json .}}", name], seconds=30)
        try:
            volume = json.loads(answer["stdout"])
        except ValueError:
            volume = None
        if answer["status"] != 0 or not isinstance(volume, dict):
            refuse(f"volume {name!r} inspection failed (" + _first_line(answer.get("stderr")) + ")")
        driver, options, point = volume.get("Driver"), volume.get("Options") or {}, volume.get("Mountpoint")
        if driver != "local":
            refuse(f"volume {name!r} uses driver {driver!r}, whose host backing cannot be located")
        if not isinstance(options, dict):
            refuse(f"volume {name!r} options are unreadable")
        if options:
            return self._local_option_regions(name, options)
        root = self._engine_root()
        expected = os.path.join(root, "volumes", name, "_data")
        if not isinstance(point, str) or os.path.normpath(point) != expected:
            refuse(f"volume {name!r} mountpoint {point!r} is not {expected!r} under the engine root")
        if mount.get("Source") not in (None, point):
            refuse(f"volume {name!r} mount source differs from its mountpoint")
        # M386591 walked this path physically and held recovery wherever the
        # engine root was untraversable (root:710 /srv/docker-data, finding D45).
        # Owner ruling 2026-12-20, "we trust Docker": a plain local volume at its
        # engine-managed <root>/volumes/<name>/_data is where Docker says it is,
        # so its region is taken lexically. Binds, option volumes, other drivers
        # and a mismatched mountpoint keep their proof above.
        return lexical_regions(expected)

    def _local_option_regions(self, name, options):
        """Classify a local volume's driver options as exactly one backing, or hold.

        M386600: the inspected options are excluded as tmpfs only when every one
        agrees -- `type` is tmpfs, `device` is absent or the conventional `tmpfs`,
        and each `o` flag is a memory-only mount option. A bind is judged at its
        device only when `type` is none (or absent) and `o` names bind. A key,
        flag or value outside those readings, or evidence for both, holds and
        names the volume and the reason.
        """
        from .answered_recovery import refuse, prospective_regions
        unknown = sorted(key for key in options if key not in ("type", "o", "device"))
        if unknown:
            refuse(f"volume {name!r} local options carry unsupported keys {unknown}")
        kind, flags, device = options.get("type"), options.get("o", ""), options.get("device")
        if not all(isinstance(value, str) for value in (kind if kind is not None else "", flags, device if device is not None else "")):
            refuse(f"volume {name!r} local options are not strings")
        flags = [flag for flag in flags.split(",") if flag]
        names = [flag.split("=", 1)[0] for flag in flags]
        binding = [flag for flag in names if flag in ("bind", "rbind")]
        if kind == "tmpfs":
            if binding:
                refuse(f"volume {name!r} local options contradict: type tmpfs with {'/'.join(binding)} of device {device!r}")
            if device not in (None, "tmpfs"):
                refuse(f"volume {name!r} local options contradict: type tmpfs with device {device!r}")
            odd = [flag for flag in flags if not (flag in _TMPFS_FLAGS or ("=" in flag and flag.split("=", 1)[0] in _TMPFS_VALUED))]
            if odd:
                refuse(f"volume {name!r} tmpfs options {odd} are not established as memory-only")
            return []
        if kind in (None, "none") and binding:
            if not isinstance(device, str) or not os.path.isabs(device):
                refuse(f"volume {name!r} bind options name no absolute device ({device!r})")
            return prospective_regions(device)
        refuse(f"volume {name!r} local options (type {kind!r}, o {','.join(flags)!r}) name neither a host bind nor tmpfs")

    def _engine_root(self):
        from .answered_recovery import refuse
        held = getattr(self, "_engine_root_held", None)
        if held is not None:
            return held
        answer = self.run([self.engine, "info", "--format", "{{json .DockerRootDir}}"], seconds=30)
        try:
            root = json.loads(answer["stdout"])
        except ValueError:
            root = None
        if answer["status"] != 0 or not isinstance(root, str) or not os.path.isabs(root):
            refuse("the container engine root is unavailable (" + _first_line(answer.get("stderr")) + ")")
        self._engine_root_held = os.path.normpath(root)
        return self._engine_root_held

    def prove_line_consumable(self, store, *, assignment_id, generation):
        """W105982: prove THIS adapter's roots are the line durable state names,
        and that this manager can actually read it, before anything reads it.

        THE ORDER OF THE THREE QUESTIONS IS THE POINT. First the store answers
        WHICH line -- from the attempt's own active writer, its generation, the
        line's assignment binding and its recorded object pin, and never from a
        path a caller offered or a root map this adapter has been holding since
        launch. Then the roots this adapter would actually read are compared
        against that answer, so a cross-wired or replaced mapping refuses
        instead of sealing somebody else's tree. Only then is the filesystem
        asked, and it is asked by opening rather than by inspecting modes.

        AND THE LIFECYCLE IS ASKED AGAIN AFTERWARDS. A traversal takes real
        time, and the fact it was authorized by is durable state that another
        act can move; re-resolving after the walk is what turns "this was true
        when we started" into "this is true now". Both answers must be the same
        subject.

        NOTHING IS REPAIRED AND NOTHING IS RECORDED. This is a gate, not a
        custody act: it writes no receipt, changes no mode, and its refusal
        leaves the line exactly as the worker left it, which is the evidence an
        operator needs.
        """
        from . import review_cycles as _lifecycle

        subject = _lifecycle.consumption_subject(
            store, attempt_id=assignment_id, generation=generation)
        workspace = self.assignment_roots["workspace"]
        if os.path.realpath(workspace) != subject["line_path"]:
            raise ContractRefusal(
                "runtime-observation", "identity-mismatch",
                f"this attempt's runtime was composed over "
                f"{name_value(workspace)} and its live writer holds "
                f"{name_value(subject['line_path'])}; a held root map is not "
                f"authority for which line a result is sealed from")
        custody = self._custody(assignment_id)
        if custody != subject["custody_path"]:
            raise ContractRefusal(
                "runtime-observation", "identity-mismatch",
                f"this adapter would retain custody at {name_value(custody)} "
                f"and the resolved line's sibling is "
                f"{name_value(subject['custody_path'])}")
        # OUTSIDE THE WRITABLE MOUNT, which is the property `_custody` exists
        # for and the one a resolved subject must not quietly lose: retained
        # bytes the worker can still reach are not retained.
        if custody == subject["line_path"] \
                or custody.startswith(subject["line_path"].rstrip("/") + "/"):
            raise ContractRefusal(
                "policy", "denied",
                f"the retained-result locator {name_value(custody)} is inside "
                f"the writer's own mount")
        walked = workspaces._prove_line_consumable(subject["line_path"],
                                                   subject["pinned"])
        current = _lifecycle.consumption_subject(
            store, attempt_id=assignment_id, generation=generation)
        if current != subject:
            raise ContractRefusal(
                "stale-assignment", "generation",
                "the development line's lifecycle state changed while this "
                "manager was proving it readable")
        return dict(subject, observed=walked)

    def normalize_directory(self, store, *, assignment_id, which,
                            seconds=None, reclaim=None):
        """Normalize ONE of this attempt's roots, composed entirely in here.

        W43975 review 2026-08-30T11:32:34Z: `intake.py` must not reach through
        a nominally generic adapter to its `engine`, `run` and `image_digest`
        fields to compose a custody act. Those are this object's, so the act
        is composed here and what crosses the seam is a typed call and a
        `CustodyAnswer`.

        THE STORE CROSSES AND IS NOT HELD. `custody_act` performs its own
        durable lookup in the same act that mounts, which is the property
        eleven review rounds bought; this adapter holds no store and no path.
        """
        from . import custody as _custody

        # W247941: THE ALLOWANCE LANDS ON THE PORT, NOT ON A NEW OPERAND.
        # `custody_act`'s parameter list is an accepted signature guard -- "no
        # operand of the composition can carry a path" pins it exactly -- and
        # the bound does not need to be an operand to be enforced. The act and
        # its reclamations all go through the engine port, so a port that
        # clamps what it is asked to wait for clamps every vector the act
        # issues. The vector, the identity and the reclamation are untouched.
        #
        # AND THE RECLAMATION DOES NOT SPEND THE WORK BUDGET. Review
        # 2026-09-24T13:29:10Z [R2]: with one allowance for everything, a work
        # budget exhausted by the act left the reclamation nothing -- so the
        # margin reserved FOR reclamation could not be spent ON it, which is
        # the opposite of a reserve. `seconds` is the work allowance and
        # `reclaim` is the total; the ACT is the `run` vector and every other
        # vector `custody_act` issues is reconciliation or reclamation, which
        # is a distinction the verb makes rather than a guess.
        #
        # EACH VECTOR KEEPS ITS OWN MAXIMUM and an allowance can only lower
        # it, which is what makes ONE decreasing budget cover a sequence of
        # acts rather than restarting at each.
        return _custody.custody_act(
            self.engine, self._custody_runner(seconds, reclaim),
            image_digest=self.custodian_image_digest,
            store=store, assignment_id=assignment_id,
            operation="normalize", which=which)

    def _custody_runner(self, seconds, reclaim):
        # IMPORTED HERE like every other custody-touching method in this class, which is
        # this module's own convention for the pairing with `custody`.
        """This adapter's runner for a custody act, bounded by the caller's allowance.

        W285465 review 2026-09-28T06-52-46Z: THE ONE PLACE THIS ADAPTER'S `run` CROSSES
        INTO A CUSTODY READ OR ACT. Both `normalize_directory` and `surviving_helpers` need
        the same wrapper, and writing it twice gave `self.run` two owners -- measured, the
        boundary inventory went from 26 pending entries to 49 failures with "a capability
        with two crossings has two owners". So the wrapper lives here and both callers take
        it from one place.
        """
        from . import custody as _custody

        if seconds is None:
            return self.run

        def bounded(argv, *, seconds=None, _run=self.run, _work=seconds,
                    _total=reclaim if reclaim is not None else seconds):
            most = (_custody.CUSTODY_ACT_SECONDS if seconds is None
                    else seconds)
            acting = len(argv) > 1 and argv[1] == "run"
            return _run(argv, seconds=_custody.allowed(
                _work if acting else _total, most))

        return bounded

    def surviving_helpers(self, store, *, assignment_id, seconds=None,
                          reclaim=None):
        """WHICH custody writers of this attempt still answer -- starting nothing.

        W285465 under OWNER-NO-AUTOMATIC-NORMALIZATION-20260928 and review
        2026-09-28T06-52-46Z, which calls the missing surface a routine composition
        correction. The ordinary ending establishes its roots' quiescence with THIS
        observation now, so the execution adapter has to be able to answer it: a deployment
        whose live adapter could not left the real ending deferring with "the runtime
        adapter's writer-listing act ... is a capability this manager calls; this is none".

        A READ AND NOT AN ACT. `custody.surviving_helpers` walks the journal's recorded
        episodes -- an uncleared one SURVIVES whatever the engine says -- and asks the
        engine about each derived name. No container is created, started or removed, which
        is what makes it usable on a path where no helper may run.
        """
        from . import custody as _custody

        return _custody.surviving_helpers(
            self.engine, self._custody_runner(seconds, reclaim), store,
            assignment_id, image_digest=self.custodian_image_digest)

    def destroy_abandoned(self, command, *, seconds=None):
        """W44716: remove the runtime an ABANDONED attempt leaves running.

        THE FOURTH SIBLING, on the rule that made the second and third.
        Approver ruling 2026-08-30. A runtime that started and whose worker
        then never answered has no intake receipt, no failed-start record and
        no refusal record -- the start succeeded, the handshake was never
        refused, and nothing was frozen or collected. What authorizes this is
        an OPERATOR'S declaration that the attempt is abandoned, and its own
        closed body says so rather than borrowing one of the other three.

        THE SAME CORE, AND THE SAME ORDER. `_removed` force-removes the exact
        identity, observes it, and settles the credential and launch
        deliveries on positive absence and only on that. The container is
        RUNNING here, as it is for a refused session, and `docker rm --force`
        is what makes running and stopped one teardown rather than two.

        AND NOTHING HERE TOUCHES THE RESULT DIRECTORY. Whatever the worker
        wrote before it stopped answering was written by a worker this manager
        never heard from, so it began untrusted and stays untrusted and in
        place -- the same rule M33800 set for the siblings.
        """
        taken = boundaries.document(
            command, "an abandoned-attempt destroy command",
            required=documents.ABANDONED_DESTROY_COMMAND,
            optional=("operation",))
        return self._removed(taken["runtime_id"], "an abandoned-attempt",
                             attempt_id=taken["runtime_attempt_id"],
                             seconds=seconds)

    def destroy_deadline(self, command):
        """Remove the exact runtime under a manager-owned deadline authorization."""
        taken = boundaries.document(command, "a deadline destroy command",
            required=documents.CONTRACTS["deadline.destroy"][0], optional=("operation",))
        return self._removed(taken["runtime_id"], "a deadline",
                             attempt_id=taken["runtime_attempt_id"])

    def _removed(self, named, what, *, attempt_id=None, seconds=None, require_absence=False):
        """Force-remove one exact identity and answer what became of it.

        NOTHING IN THE COMMAND IS INTERPRETED HERE. This core answers facts
        about an engine and decides nothing: the identity is what it acts on,
        and the rest of either body is the manager's authorization travelling
        with its command rather than being reconstructed on this side.

        A LITERAL IN THE LABEL, even though the noun is the caller's. A shared
        owner that served two crossings with `what` alone would carry a label
        the boundary inventory cannot attribute and a probe cannot assert --
        which the inventory said in as many words the moment this helper was
        factored. The caller names WHICH command it is; the literal says what
        the value is.
        """
        runtime_id = boundaries.identity(named, f"{what} runtime id")
        # W55758 review (2026-09-01T04:57:06Z) [P1]: THE CREDENTIAL TARGET IS
        # BOUND TO THIS REMOVAL'S OWN ATTEMPT, and it is bound BEFORE the
        # engine is called.
        #
        # An `OrphanTeardown` carries its own attempt id and this adapter
        # checked only its nominal type, so a recovery built over one
        # assignment's roots with another attempt's teardown removed that
        # OTHER attempt's real credential material on positive absence.
        # Nothing in the path compared the two. Every destroy command already
        # names `runtime_attempt_id`; this is where that name becomes
        # load-bearing.
        #
        # BEFORE THE REMOVAL, because a refusal after the engine has acted is
        # not a refusal -- the mismatched attempt's container would already be
        # gone, and the wrong credential would be next.
        self._bound_orphan(attempt_id, what)
        # W247941: THE ALLOWANCE, CLAMPED. `None` is today's unbounded call;
        # a bounded caller may only ask for less than `REMOVE_SECONDS`.
        from . import custody as _custody

        if not require_absence:
            self.run(destroy_vector(self.engine, runtime_id=runtime_id),
                     seconds=None if seconds is None else _custody.allowed(seconds, REMOVE_SECONDS))
        observed = self.observe(runtime_id, seconds=seconds)
        if require_absence and observed["state"] != "absent":
            raise ContractRefusal("refused", "precondition", "cancelled implementation runtime absence is unproved")
        return {"runtime_id": runtime_id, "state": observed["state"],
                "why": observed["why"],
                "credentials": self._torn_down(observed),
                # W26291 re-review [P1]: TWO MOUNTS, TWO ENDINGS, ONE PROOF.
                # The launch document is a separate manager-owned root and had
                # none at all, so a destroyed runtime left it behind for good.
                # It is settled on the SAME absence evidence and reported
                # beside the credential ending rather than folded into it: a
                # delivery with no credential still has a launch document.
                "launch": self._launch_ended(observed["state"] == "absent",
                                             observed["why"])}

    def _bound_orphan(self, attempt_id, what):
        """W55758: the orphan teardown acts for THIS attempt or not at all.

        A `Delivery` needs no such check -- `start` already refuses one whose
        attempt disagrees with the runtime it is delivering to -- but an
        orphan teardown is constructed from durable facts by a recovery, so
        the only thing tying it to a removal is this comparison. Without it
        the type was the whole check, and a type is not an identity.

        AN UNNAMED ATTEMPT REFUSES TOO. A removal that cannot say which
        attempt it is for is not one an exact credential ending may ride on,
        and every destroy command this adapter reads names one.
        """
        if self.credential_orphan is None:
            return
        if attempt_id is None:
            raise ContractRefusal(
                "refused", "precondition",
                f"{what} removal names no attempt and this adapter holds an "
                f"orphan credential teardown for "
                f"{name_value(self.credential_orphan.attempt_id)}; an ending "
                f"that cannot say whose material it is removing is not one "
                f"this manager performs")
        named = boundaries.identity(attempt_id, f"{what} runtime attempt id")
        if named != self.credential_orphan.attempt_id:
            raise ContractRefusal(
                "refused", "precondition",
                f"{what} removal is for attempt {name_value(named)} and this "
                f"adapter's orphan credential teardown is for "
                f"{name_value(self.credential_orphan.attempt_id)}; one "
                f"attempt's ending never removes another's material")

    def _torn_down(self, observed):
        """W6634: the credential ending, ordered AFTER container removal.

        THE ORDER IS THE APPROVED ONE, and each step is a precondition of the
        next rather than a preference: the registry is held through quiescence,
        immutable staging and the leak checks; then the container is removed;
        then the credential root; and the in-memory bearer is discarded only
        once all of that is proved.

        SO A RUNTIME THAT IS NOT PROVED GONE STOPS THIS. A container this
        manager cannot say is absent may still be reading the mount, and
        removing the file under it would be reporting an ending that has not
        happened. `unresolved` is what this answers then -- never a state a
        caller can read as settlement, because `destroy`'s own `state` is
        already `uncertain` beside it.

        ONE ACT ON EVERY ENDING. Success, failure and cancellation all arrive
        here, because `destroy` is what runs on all three; there is no second
        teardown path that a cancellation could take instead and that could
        drift from this one.
        """
        if self.credential_delivery is None:
            # W55758: AND `not-delivered` IS A CLAIM, so it is only made when
            # nothing durable contradicts it.
            #
            # A recovery process is exactly the shape in which the in-memory
            # delivery is gone, and this answered `not-delivered` there --
            # positively recording that no credential was ever delivered for
            # an attempt whose bearer had been on the host for hours. The word
            # is deliberately not `absent` so a reader cannot conclude a
            # credential was torn down because a container was; unqualified it
            # made the opposite mistake, and no reader could tell that record
            # from a genuine no-credential attempt.
            #
            # An orphan teardown is the deployment saying, from durable facts,
            # that this attempt HAD one. With it the ending is a real ending;
            # without it, nothing was ever delivered and the old word is true.
            if self.credential_orphan is None:
                # NOT `absent`, which is what the RUNTIME state beside this
                # says. One word meaning two things in one document is how a
                # reader concludes a credential was torn down because a
                # container was.
                return {"lifecycle_state": "not-delivered"}
            if observed["state"] != "absent":
                return {"lifecycle_state": "unresolved",
                        "why": observed["why"]}
            return self.credential_orphan.tear_down()
        if observed["state"] != "absent":
            return {"lifecycle_state": "unresolved",
                    "why": observed["why"]}
        return self._credential_home().tear_down(self.credential_delivery)

    def seal(self, request):
        """W6634: the sealed result `output.request_freeze` asks for.

        Thin on purpose. The measurement, the quiescence gate and the frozen
        result's shape live in `sealing.py`, which is this Work's file; this
        method is the seam the manager already types as a capability.
        """
        self._quiesced(request)
        return sealing.sealed_result(
            request, roots=self.assignment_roots,
            declared=self.declared_outputs, identity=self.identity,
            response_room=(os.path.join(os.path.dirname(self.launch_delivery.root), "responses", request["attempt_id"])
                           if self.launch_delivery is not None else None),
            custody=self._custody(request["attempt_id"]),
            input_manifest_digest=self.input_manifest_digest)

    def _custody(self, attempt_id):
        """Where this manager keeps the bytes it has taken custody of.

        A SIBLING of the assignment's roots and deliberately NOT one of them:
        `ROOT_NAMES` is the contract for what a container may MOUNT, and
        custody is precisely the material the worker must not be able to reach
        after it is frozen. Adding it there would hand the worker its own
        evidence back.
        """
        return os.path.join(self._home(), "custody", attempt_id)

    def _credential_home(self):
        """W6634: the credential home this adapter's assignment sits under.

        Built per call rather than held, because it is derived entirely from
        the roots this adapter already owns -- and a second copy of a value
        that is already owned is a second thing to keep true.

        W55758: UNLESS THE DEPLOYMENT OWNS ONE, in which case that is the
        home. Materialization, lifecycle publication, restart adoption and
        teardown then have one owner instead of two that agree only when the
        deployment happens to grant the path this derives.
        """
        if self.credential_home is not None:
            return self.credential_home
        return credentials.CredentialHome(self._home())

    def _home(self):
        """The manager-owned place this assignment's roots are siblings under.

        Custody and the volatile credential root are both under it and NEITHER
        is a mountable root: `ROOT_NAMES` is what a container may see as its
        own material, and these two are precisely the material it must not
        reach -- its own evidence after the freeze, and a bearer it is handed
        at one fixed path instead.
        """
        return os.path.dirname(self.assignment_roots["workspace"].rstrip("/"))

    def _quiesced(self, request):
        """Nothing this attempt started is still running, asked of the ENGINE.

        HERE RATHER THAN IN `sealing.py`, and the boundary inventory is what
        decided it: `list` and `observe` are injected capabilities with exactly
        one crossing each, and a second module calling them would give one
        capability two owners. Inside this adapter they are its own methods.

        The ten frozen label members split exactly -- the request carries the
        attempt, the four parts of the assignment and W16823's trusted
        principal and effective scope, this adapter has owned the three
        resolved digests since construction -- so the selector composes without
        the manager passing a runtime id it deliberately does not pass. Nothing is remembered between calls, so a manager restarted
        between start and freeze gates exactly as well as one that was never
        restarted.
        """
        expect = request["assignment"]
        context = boundaries.document(request["context"],
                                      "a seal authorization context",
                                      required=LABEL_CONTEXT)
        labels = documents.runtime_labels(
            runtime_attempt_id=request["attempt_id"],
            authority_uuid=expect["work_ref"]["authority_uuid"],
            work_id=expect["work_ref"]["work_id"],
            participant=expect["participant"],
            generation=expect["generation"],
            principal=context["principal"],
            effective_scope=context["effective_scope"],
            profile_digest=self.identity["profile_digest"],
            policy_digest=self.identity["policy_digest"],
            adapter_digest=self.identity["adapter_digest"])
        for entry in self.list({"labels": labels}):
            observed = self.observe(entry["runtime_id"])
            if observed["state"] not in sealing.QUIET_STATES:
                raise ContractRefusal(
                    "runtime-observation", "quiescence-unknown",
                    f"runtime {name_value(entry['runtime_id'])} for attempt "
                    f"{name_value(request['attempt_id'])} is "
                    f"{name_value(observed['state'])}; a result is sealed over "
                    f"a tree nobody is still writing to, and this one may be")

    def collect(self, operands):
        """W6634: the collection `intake.request_intake` asks for."""
        return sealing.collected_result(
            operands, custody=self._custody(operands["attempt_id"]),
            declared=self.declared_outputs)

    def retain(self, command):
        """W6636: the retention decision, delivered to the side holding the
        material.

        THE SEAM EXISTED ON THE MANAGER'S SIDE AND NOWHERE ELSE. `intake.
        decide_retention` types `adapter.retain` as a capability and delivers
        `outputRetainBody` to it, and this adapter simply had no such method --
        so a composed one-container lifecycle refused at retention and could
        never reach the destroy crossing at all. Surfaced by composing the arc,
        which is the only place a missing seam between two accepted components
        is visible.

        AND IT ENACTS THE DISPOSITION. The first version validated the command
        and returned `{"delivered": True}` for every disposition, which I
        recorded as an unspecified retention semantics. Review [P0]: it is not
        unspecified, and the manager's OWN settlement rule says so --
        `complete` means nothing was kept. An arc that discarded and then
        reported `complete` over surviving bytes was a false clean ending, not
        a policy question. W6629 already decided the boundary: `output.retain`
        is delivered to the side holding the material BECAUSE retention decides
        what happens to that material.

        THE PATH IS DERIVED, NEVER TAKEN. An artifact identity is
        `attempt:name` and the tree is this adapter's own custody place for
        that name -- so a caller cannot name a path, cannot reach another
        attempt's material, and cannot discard something this assignment never
        declared. Each of those is refused rather than resolved.

        ABSENCE IS ESTABLISHED, not ordered. `discard_tree` removes the tree
        and this asks the filesystem afterwards, for the same reason every
        other ending here does: a removal that returned is not evidence that
        anything is gone.

        AND IT IS IDEMPOTENT. An exact retry discards an already-absent tree,
        which is the state it asked for rather than a failure -- the manager
        delivers this before its own journal, so a crash between the two makes
        the next authorization repeat it.
        """
        taken = boundaries.document(
            command, "a retain command",
            required=("assignment_ref", "runtime_attempt_id", "artifact_ids",
                      "disposition", "retention_policy_digest"),
            optional=("operation",))
        attempt_id = boundaries.identity(taken["runtime_attempt_id"],
                                         "a runtime attempt id")
        disposition = boundaries.text(taken["disposition"],
                                      "a retention disposition")
        # BEFORE ANY FILESYSTEM MUTATION, and before the names are even
        # resolved. An unknown word is not a discard.
        if disposition not in _RETENTION_DISPOSITIONS:
            _denied(f"{name_value(disposition)} is not a retention "
                    f"disposition; the three this build enacts are "
                    f"{', '.join(sorted(_RETENTION_DISPOSITIONS))}")
        names = self._custodied(taken["artifact_ids"], attempt_id)
        home = self._custody(attempt_id)
        if disposition in _KEEPS_MATERIAL:
            # KEPT MEANS STILL THERE, AND THAT IS OBSERVED. Re-review [P0]:
            # this returned without looking, so custody that vanished between
            # intake and retention was journalled as kept -- and cleanup then
            # derived `retained`, whose whole meaning is that the material is
            # still there. That is the keep-side twin of the false `complete`
            # the previous review found, and it fails the same way: an ending
            # reported over bytes nobody saw.
            #
            # REFUSED BEFORE THE MANAGER JOURNALS, which is what makes it
            # actionable: `decide_retention` delivers this command and only
            # then records the decision, so a refusal here means no decision
            # was written about material that is not there.
            for name in names:
                place = os.path.join(home, name)
                if not os.path.isdir(place):
                    _denied(f"artifact "
                            f"{name_value(f'{attempt_id}:{name}')} is to be "
                            f"kept and its custody tree is not there; "
                            f"{name_value(disposition)} is an ending about "
                            f"material that still exists")
            return {"delivered": True, "discarded": []}
        discarded = []
        for name in names:
            place = os.path.join(home, name)
            workspaces.discard_tree(place)
            if os.path.exists(place):
                _denied(f"the custody tree for artifact "
                        f"{name_value(f'{attempt_id}:{name}')} is still "
                        f"present after removal; a discard that cannot be "
                        f"proved is not a discard")
            discarded.append(name)
        return {"delivered": True, "discarded": sorted(discarded)}

    def _custodied(self, artifact_ids, attempt_id):
        """The declared output names these artifact identities name.

        ONE SHAPE, AND IT IS `attempt:name`. `sealing.collected_result` mints
        every identity that way, so anything else is not an identity this
        adapter ever issued -- and resolving it anyway is how a caller-selected
        path gets in.
        """
        taken = own(artifact_ids, what="the retained artifact ids")
        if type(taken) is not list:
            _denied(f"a retention names a list of artifact ids; this is "
                    f"{name_value(artifact_ids)}")
        names = []
        for one in taken:
            identity = boundaries.text(one, "a retained artifact id")
            attempt, _, name = identity.partition(":")
            if not name or attempt != attempt_id:
                _denied(f"artifact {name_value(identity)} is not this "
                        f"attempt's; a retention acts on the material this "
                        f"adapter took custody of and nothing else")
            if name not in self.declared_outputs:
                _denied(f"artifact {name_value(identity)} names output "
                        f"{name_value(name)}, which this assignment does not "
                        f"declare")
            names.append(name)
        return names

    def observe(self, runtime_id, *, seconds=None):
        """POSITIVE ABSENCE, or an honest `uncertain`.

        An empty listing is not death: it is one question answered about a
        filter. This asks the engine about THIS EXACT IDENTITY, and only an
        engine that says the identity does not exist produces `absent`.
        Anything else -- a non-zero status this adapter does not recognise,
        prose it cannot parse, a document missing the members it needs -- is
        `uncertain`, because a manager that treated confusion as death would
        release an assignment whose worker is still running.
        """
        from . import custody as _custody

        runtime_id = boundaries.identity(runtime_id, "a runtime id")
        answer = self.run(inspect_vector(self.engine, runtime_id=runtime_id),
                          seconds=None if seconds is None
                          else _custody.allowed(seconds, OBSERVE_SECONDS))

        def unknown(state, why, candidates=()):
            # `mounts` IS `None` on every branch that read no document: the
            # honest value for "this adapter did not see what this runtime
            # has". `_mounts_disagree` refuses an unknown reading outright, so
            # nothing downstream has to interpret it.
            #
            # MEASURED AS AN EQUIVALENCE, and said so rather than claimed
            # otherwise: answering `()` here produces the identical refusal
            # today, because a lifecycle record names at least one slot and an
            # empty bind list therefore fails the "no bind at ..." rule anyway.
            # `None` is still the right value -- it is the true one -- but no
            # case can currently tell the two apart, and a comment claiming a
            # distinction nothing can drive is the vacuity this campaign keeps
            # correcting.
            # W55758 review (2026-09-01T10:35:20Z) [P1]: THE IDENTITIES THIS
            # ANSWER SAW, kept rather than reduced to prose.
            #
            # A recovery owes an operator the exact locator of every runtime
            # it left alone, and this method was discarding precisely those:
            # a mismatched inspection became a sentence naming the id, and an
            # ambiguous one became a count. A report reconstructed from the
            # EXPECTED target then named the wrong runtime and called it
            # untouched. Empty on every branch that saw none, which is the
            # true value rather than an absent member to interpret.
            #
            # W55758 review (2026-09-01T10:56:54Z) [P1]: AND EACH ONE'S OWN
            # STATE. Carrying bare identities left the caller nothing to say
            # about a candidate but `unidentified`, and it copied the
            # TARGET's diagnostic as that candidate's reason -- for a runtime
            # whose inspection said `Running: true`. The locator, the
            # observed state and the reason are one closed record per
            # runtime, decided here where the document was actually read.
            return {"state": state, "why": why, "mounts": None,
                    "candidates": tuple(candidates)}

        if answer["status"] != 0:
            # POSITIVE ABSENCE IS ABOUT THIS IDENTITY, and the engine has to
            # say so. Review [P1]: matching "no such" or "not found" anywhere
            # in stderr made any unrelated prose carrying those words --
            # a missing network, an absent volume, a daemon reporting a
            # missing socket -- read as this runtime being dead, which is the
            # one mistake that releases an assignment whose worker is running.
            # The contract is now engine-specific and names the runtime.
            #
            # Review [P0], the second correction of this one branch: naming
            # the runtime SOMEWHERE in stderr was still not association. The
            # engine's own absence sentence has to be the thing that names it.
            if _absent_prose(self.engine, answer["stderr"], runtime_id):
                return unknown("absent",
                               "the engine answered that this exact identity "
                               "does not exist")
            return unknown("uncertain",
                           f"the engine refused to inspect this runtime: "
                           f"{answer['stderr'][:MAX_DIAGNOSTIC]}")
        document = _decoded(answer["stdout"], "an engine inspection")
        if type(document) is list:
            if len(document) != 1:
                return unknown(
                    "uncertain",
                    f"the engine answered about {len(document)} "
                    f"runtimes for one exact identity",
                    candidates=_observed_runtimes(document))
            document = document[0]
        if type(document) is not dict:
            return unknown("uncertain",
                           "the engine's inspection is not one record")
        # AND A SUCCESSFUL INSPECTION MUST BE ABOUT THE RUNTIME WE ASKED
        # ABOUT. Review [P1]: this read `State` from whatever document came
        # back, so an engine answering about another container -- or about
        # nothing identifiable -- was reported as this one's state.
        named = _named_runtime(document)
        if named is None:
            return unknown("uncertain",
                           "the engine's inspection names no runtime, so it "
                           "is not evidence about this one")
        if named != runtime_id:
            return unknown("uncertain",
                           f"the engine answered about "
                           f"{name_value(named)} and this asked about "
                           f"{name_value(runtime_id)}",
                           candidates=_observed_runtimes([document]))
        state = _one_of(document, ("State",), "an engine inspection")
        if type(state) is not dict:
            return unknown("uncertain",
                           "the engine's inspection carries no state record")
        # THE MOUNTS THE ENGINE SAYS THIS RUNTIME ACTUALLY HAS. Read from the
        # SAME inspection that decided the state, so the two facts are one
        # observation of one runtime rather than two questions asked at two
        # moments -- which is what recovery needs them to be.
        mounts = _observed_mounts(document)
        # THE `Running` READ STAYS AT THIS CROSSING, which is where the
        # boundary inventory owns it and where its witness case drives it. The
        # VOCABULARY is shared with the candidate reader rather than spelled
        # twice, and the target is carried as a candidate record of its own so
        # a caller composing a report never has to reconstruct one.
        found = _running_state(state.get("Running"))
        # W110934 review 2026-09-07T16-34-08Z [P1]: AN INTEGRATION RUNTIME
        # WHOSE BINDS ARE NOT THIS PLAN'S IS NOT SIMPLY `running`.
        #
        # `attempts._observed` consumes `state` and `why` and deliberately
        # ignores `mounts`, and it is right to: mounts are not a runtime axis.
        # So a container inspected running with NO integration binds at all was
        # reconciled as an ordinary healthy runtime, and the comparator that
        # could have said otherwise was optional and uncalled. Carrying the
        # answer as an extra member does not help either -- the start answer's
        # own consumer refuses unknown members.
        #
        # THE CARRIER IS THEREFORE THE STATE ITSELF, which is the one thing
        # every consumer of this method already reads. Missing, foreign or
        # unreadable integration binds make the observation `uncertain` with
        # the reason attached, which is exactly the manager's existing
        # vocabulary for "this is not evidence I can act on" -- and `uncertain`
        # never stands for absence, so nothing is released and no assignment is
        # advanced on it.
        #
        # POSITIVE IDENTITY EVIDENCE IS PRESERVED. The runtime id, the
        # candidate record and the observed mounts all still travel, so an
        # operator can still name and stop this exact container -- and stopping
        # it depends on no fresh grant, which is the property this must not
        # take away.
        if self.integration_delivery is not None \
                and found["state"] != "absent":
            from ..integration import oci_delivery

            why = oci_delivery.observed_disagreement(self.integration_delivery,
                                                     mounts)
            if why is not None:
                return {"state": "uncertain",
                        "why": f"this runtime's integration mounts are not "
                               f"this attempt's: {why}",
                        "mounts": mounts,
                        "candidates": ({"runtime_id": runtime_id,
                                        **found},)}
        if found["state"] != "absent" and (self.context_delivery is not None or (self.launch_delivery is not None and any(_within(one["target"], "/run/baton/context") or _within("/run/baton/context", one["target"]) for one in (mounts or ())))):
            try:
                if self.context_delivery is None:
                    raise ValueError("unexpected context mount")
                expected = self.context_delivery.boundary()
                selected = [one for one in (mounts or ()) if _within(one["target"], "/run/baton/context") or _within("/run/baton/context", one["target"])]
                if mounts is None or selected != [{"source": expected[0], "target": expected[1], "writable": True}]:
                    raise ValueError("context mount mismatch")
            except (ContractRefusal, ValueError):
                return {"state": "uncertain", "why": "context mount is not proved", "mounts": mounts, "candidates": ({"runtime_id": runtime_id, **found},)}
        if found["state"] != "absent" and self.provider_home_delivery is not None:
            try:
                expected = self.provider_home_delivery.boundary()
                selected = [one for one in (mounts or ()) if _within(one["target"], expected[1]) or _within(expected[1], one["target"])]
                required = [{"source": expected[0], "target": expected[1], "writable": True}]
                if self.claude_consumer_mount:
                    slots = [one for one in (mounts or ()) if one["target"] == "/run/baton/credentials/claude" and not one["writable"]]
                    if len(slots) != 1:
                        raise ValueError("Claude delivered source mount mismatch")
                    required += [{"source": expected[0] + "/.claude", "target": expected[1] + "/.claude", "writable": True},
                                 {"source": slots[0]["source"], "target": expected[1] + "/.claude/.credentials.json", "writable": False}]
                if mounts is None or sorted(selected, key=lambda one: one["target"]) != sorted(required, key=lambda one: one["target"]):
                    raise ValueError("provider home mount mismatch")
            except (ValueError, OSError):
                return {"state": "uncertain", "why": "provider home mount is not proved", "mounts": mounts, "candidates": ({"runtime_id": runtime_id, **found},)}
        answer = {"state": found["state"], "why": found["why"],
                  "mounts": mounts,
                  "candidates": ({"runtime_id": runtime_id, **found},)}
        if self.codex_image_receipt:
            answer["image_observation"] = self._image_observation(document, runtime_id)
        return answer

    def _image_resolution(self, image):
        """Resolve a selected registry digest through engine evidence only."""
        from . import image_receipts
        if not image_receipts.sha(image):
            return None
        try:
            result = self.run([self.engine, "inspect", "--type", "image", "--format", "{{json .}}", self.image_digest],
                              seconds=OBSERVE_SECONDS)
            if result["status"] != 0:
                return None
            document = json.loads(result["stdout"])
            if type(document) is list and len(document) == 1:
                document = document[0]
            if type(document) is not dict or "sha256:" + _image_identity(document.get("Id"), "an inspected image id") != image:
                return None
            digests = document.get("RepoDigests")
            if type(digests) is not list or not any(type(one) is str and one.rsplit("@", 1)[-1] == self.image_digest for one in digests):
                return None
            return {"image_id": image, "registry_digest": self.image_digest}
        except (ContractRefusal, ValueError, TypeError, OSError):
            return None

    def _image_observation(self, document, runtime_id):
        from . import image_receipts
        try:
            image = "sha256:" + _image_identity(document.get("Image"), "an inspected runtime image")
            answer = {"engine": self.engine, "runtime_id": document.get("Id"), "image_id": image,
                      "started_at": document["State"].get("StartedAt"),
                      "labels": self._labels_of({"Labels": document["Config"]["Labels"]}),
                      "resolution": None if image == self.image_digest else self._image_resolution(image)}
            return answer if answer["runtime_id"] == runtime_id and image_receipts.valid(answer) else None
        except (ContractRefusal, KeyError, ValueError, TypeError):
            return None

    def _labels_of(self, entry):
        """The labels the engine reports, back in the manager's vocabulary.

        Docker answers a record and Podman has answered a comma-joined string;
        both are read, and a label set that is not exactly this contract's
        member set refuses rather than being padded out -- a runtime whose
        labels this adapter had to guess at is one reconciliation cannot use.
        """
        reported = _one_of(entry, ("Labels", "labels"),
                           "an engine listing entry")
        if type(reported) is str:
            pairs = {}
            for piece in reported.split(","):
                if not piece:
                    continue
                key, sep, value = piece.partition("=")
                if not sep:
                    _refuse(f"an engine label list carries "
                            f"{name_value(piece[:MAX_DIAGNOSTIC])}, which is "
                            f"not `key=value`")
                pairs[key] = value
            reported = pairs
        if type(reported) is not dict:
            _refuse(f"an engine listing entry reports labels as "
                    f"{name_value(reported)}")
        # NO UNKNOWN `baton.v12.*` LABEL. Review [P1]: an extra
        # manager-owned label was silently ignored, so anything that could
        # write one -- including a worker that reached the engine -- could
        # attach `baton.v12.bearer` to a runtime this manager then reconciled
        # on without ever seeing it. The namespace is this manager's, so a
        # member of it that this build does not name is a refusal.
        ours = sorted(key for key in reported
                      if key.startswith(LABEL_PREFIX))
        expected = [f"{LABEL_PREFIX}{name}"
                    for name in documents.RUNTIME_LABELS]
        if ours != sorted(expected):
            _refuse(f"a listed runtime's {LABEL_PREFIX}* labels are "
                    f"{', '.join(ours) or 'absent'}; this adapter reconciles "
                    f"on the whole label set and no other member of its own "
                    f"namespace")
        return {name: _label_value(name, reported[f"{LABEL_PREFIX}{name}"])
                for name in documents.RUNTIME_LABELS}


def _label_value(name, value):
    """Each label back in the type its RULE gives it, not as engine text.

    Review [P1]: every label came back as whatever the engine printed, so a
    digest label reading `profile-latest` and a generation of `-1` were both
    accepted and compared. A label is reconciliation evidence; a member whose
    semantic rule it fails is not this assignment's label however it is
    spelled.
    """
    if name == "generation":
        return _whole(value)
    if type(value) is not str:
        _refuse(f"the {name} label is {name_value(value)}; a label is text")
    if name.endswith("_digest"):
        if not _DIGEST.match(value or ""):
            _refuse(f"the {name} label is {name_value(value)}, which is not a "
                    f"sha256 digest; a runtime this manager cannot bind to an "
                    f"exact image, profile or adapter is not reconcilable")
        return value
    return boundaries.text(value, "a runtime label")


def _whole(value):
    """A generation comes back from an engine as TEXT and is a number.

    The manager compares the label set it minted against the set the engine
    reports, so `1` and `"1"` are the same fact spelled two ways -- and a
    comparison that called them different would report every reconciliation as
    a mismatch.
    """
    if type(value) is int and type(value) is not bool:
        # A GENERATION IS COUNTED UP FROM ONE. `-1` is an int and is not a
        # generation; the type alone was never the rule.
        if value < 1:
            _refuse(f"a generation label is counted up from one; this is "
                    f"{name_value(value)}")
        return value
    boundaries.text(value, "a generation label")
    # `isdigit` is the whole rule: it refuses a sign, so `-1` never reaches
    # `int` and a generation is a counter that was only ever incremented.
    if not value.isdigit():
        _refuse(f"a generation label is a whole number that was counted up "
                f"from one; this is {name_value(value)}")
    return int(value)


def _context_mounts(delivered, posture, others):
    from .context_delivery import ContextMount
    if type(delivered) is not ContextMount or posture != "execution":
        _denied("only a typed implementation context use may be mounted")
    source, target, writable = delivered.boundary()
    source = canonical_source(source, "context use root")
    for other_source, other_target, unused in others:
        if _within(source, other_source) or _within(other_source, source) or (other_target is not None and (_within(target, other_target) or _within(other_target, target))):
            _denied("context use overlaps another mount family")
    return [(source, target, writable)]


# M386600: memory-only options a tmpfs volume may carry. Anything else -- above
# all bind/rbind -- leaves its backing open to more than one reading.
_TMPFS_FLAGS = frozenset(("ro", "rw", "noexec", "exec", "nosuid", "suid", "nodev", "dev", "noatime", "atime",
                          "relatime", "norelatime", "strictatime", "nodiratime", "diratime"))
_TMPFS_VALUED = frozenset(("size", "nr_blocks", "nr_inodes", "mode", "uid", "gid", "huge", "mpol"))


def _first_line(text):
    """One bounded line of engine diagnostics for a refusal; never a whole stream."""
    if not isinstance(text, str) or not text.strip():
        return "no diagnostic"
    return text.strip().splitlines()[0][:240]
