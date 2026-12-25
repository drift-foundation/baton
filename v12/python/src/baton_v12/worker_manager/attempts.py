"""THE RUNTIME ATTEMPT: its axes, its observations, and its activation.

W4 cut D (PLAN item 4be), first slice. Ported from the frozen Node
`attempts.mjs` by obligation.

The offer slice ended with a recorded claim. This is what may happen next, and
the ordering is the content:

  1. an accepted offer's attempt is RECORDED, under an operation identity that
     signs every durable operand;
  2. `activate_assignment` binds the attempt to THIS attempt's own committed
     claim, through the participant-bound session, and fixes all four parts of
     the assignment before anything writable runs;
  3. observations move along PER-AXIS transitions, decided and written in one
     transaction against the expected current state, and journalled by source
     identity so an exact duplicate replays while a conflicting one refuses.

WHAT IS NOT HERE, and is the next slice's: runtime start, reconciliation and
cancellation ordering -- which introduce the injected runtime adapter and agent
boundaries -- and then output freeze, intake and cleanup. The frozen host slices
itself the same way and for the same reason: what a conforming adapter must BE
is a later item's to pin, and until then positive absence cannot be proven.

THE VOCABULARY AND THE TRANSITIONS ARE DIFFERENT THINGS. The schema's CHECK
constraints say what an axis may SAY; the map below says what may FOLLOW what.
Treating the vocabulary's order as a transition order is how
`worker_disposition=completed` once advanced to `unable` -- a different terminal
ANSWER, not a later stage of the same one.
"""

from ..records import read_rows

import json
from types import MappingProxyType

from . import answered_recovery
from ..contracts import (ContractRefusal, check_no_durable_secret,
                         digest)
from ..exits import attach
from ..contracts.errors import (MESSAGE_LIMIT, name_value,
                                type_name_of)
from . import (boundaries, documents, lanes, oci, schema, sessions,
               workspaces)
from .store import manager_signature

# `_fixed_assignment` is PRIVATE until something outside this module needs it.
# It projects an attempt row this build has already adopted, and an exported
# projector over an unowned dict would be a boundary nobody owns.
# The three DERIVED identities are private for the same reason
# `_fixed_assignment` is: each projects an attempt row this build has already
# adopted, and an exported projector over an unowned dict is a boundary nobody
# owns. They become public when something outside this module needs to name the
# act -- which is what a restart will need, and is the next slice's to arrange.
__all__ = ["TRANSITIONS", "AXES", "CONTEXT_COLUMNS",
           "start_failure_operation_id", "record_attempt",
           "observe", "activate_assignment", "label_context",
           "attempt_activity_of", "observe_activity",
           "pin_boundary_identity", "boundary_identity_of",
           "recorded_input_of",
           "request_runtime_start",
           "reconcile_runtime", "request_cancellation", "confirm_owner_absence",
           "finalize_quiescent_assignment", "assignment_of",
           "unstarted_cancellation_of", "execution_inert", "execution_blockers"]


def _frozen(moves):
    return MappingProxyType({axis: MappingProxyType(
        {state: tuple(after) for state, after in states.items()})
        for axis, states in moves.items()})


# WHAT MAY FOLLOW WHAT, per axis. Frozen all the way down, for the reason the
# contracts layer's error pairing is: privacy is not an isolation boundary
# inside one process, and a transition map a caller could widen is not a map.
TRANSITIONS = _frozen({
    # `uncertain` is where the two runtime axes are deliberately asymmetric: it
    # may return to a positive observation, and it may NEVER become
    # `destroyed` through this table. Owner ruling 2026-12-12 (Work 02U):
    # only the owner's explicit, digest-bound confirmation of a by-id absence
    # (`confirm_owner_absence`) moves an uncertain runtime to `destroyed`. Destruction is a fact about the world, and inferring it from
    # a failure to look would report a cleaned-up runtime that is still
    # executing somebody's code.
    "consent_runtime": {
        "not-started": ["running", "uncertain", "destroyed"],
        "running": ["quiescent", "uncertain", "destroyed"],
        "quiescent": ["uncertain", "destroyed"],
        "uncertain": ["running", "quiescent"],
        "destroyed": [],
    },
    "execution_runtime": {
        # A COLD START CAN DISCOVER ANY OF THESE. At restart the local axis is
        # `not-started` while a runtime may already exist, so reconciliation
        # must be able to record what it finds -- including positive
        # destruction -- without inventing an intermediate state nobody
        # observed.
        #
        # CANCELLATION IS REACHABLE FROM EVERY NONTERMINAL STATE. One ambiguous
        # inspection must not disable the safety response to stronger later
        # evidence: mismatch and multiplicity can be discovered from any state
        # in which the manager is still looking.
        # W26294 ADDS `quiescent` TO BOTH, and it is a discovery rather than
        # a new act. Reconciliation now ASKS the engine about the exact
        # runtime instead of reading `running` off a listing, so a container
        # that finished between the start and the reconciliation is something
        # this manager can now see -- and since W26291 delivered the launch
        # document that is the ORDINARY case, because the reference worker
        # starts, finds no frames on a closed stdin and exits cleanly.
        #
        # Without it the axis would refuse the truthful answer and the manager
        # would have to record `running` for a container it had just been told
        # is not, which is the defect this Work exists to remove.
        "not-started": ["start-requested", "running", "quiescent",
                        "cancel-requested", "uncertain", "destroyed"],
        "start-requested": ["running", "quiescent", "cancel-requested",
                            "uncertain", "destroyed"],
        "running": ["cancel-requested", "stopping", "quiescent", "uncertain",
                    "destroyed"],
        "cancel-requested": ["stopping", "quiescent", "uncertain", "destroyed"],
        "stopping": ["quiescent", "uncertain", "destroyed"],
        "quiescent": ["cancel-requested", "uncertain", "destroyed"],
        "uncertain": ["running", "cancel-requested", "stopping", "quiescent"],
        "destroyed": [],
    },
    "output": {
        "open": ["freeze-requested", "invalid", "discarded"],
        "freeze-requested": ["frozen", "invalid"],
        "frozen": ["sealed", "invalid", "discarded"],
        "invalid": ["discarded"],
        "sealed": ["discarded"],
        "discarded": [],
    },
    # EVERY disposition below is a terminal ALTERNATIVE. One answer is chosen,
    # and the others never follow it.
    "worker_disposition": {
        "none": ["completed", "unable", "plan-rejected", "cancelled"],
        "completed": [], "unable": [], "plan-rejected": [], "cancelled": [],
    },
    "proposal": {
        "none": ["publish-requested"],
        "publish-requested": ["published"],
        "published": ["superseded"],
        "superseded": [],
    },
    "verification": {
        "none": ["passed", "failed", "unable"],
        "passed": [], "failed": [], "unable": [],
    },
    "technical_review": {
        "none": ["accepted", "changes-requested", "rejected"],
        "accepted": [], "changes-requested": [], "rejected": [],
    },
    "approval": {"none": ["approved", "denied"], "approved": [], "denied": []},
    "integration": {"none": ["integrated", "failed"], "integrated": [],
                    "failed": []},
    "cleanup": {
        "pending": ["blocked-on-intake", "complete", "retained", "failed"],
        "blocked-on-intake": ["complete", "retained", "failed"],
        "complete": [], "retained": [], "failed": [],
    },
})

AXES = tuple(TRANSITIONS)

# The four parts of an assignment, as this table stores them.
ASSIGNMENT_COLUMNS = ("authority_uuid", "work_id", "assignment_participant",
                      "assignment_generation")

# W16823: THE AUTHORIZATION CONTEXT, as this table stores it and as the claimed
# offer row spells it. Two names for one fact is how the two drift, so the pair
# is written down once and both sides are read through it.
CONTEXT_COLUMNS = tuple((mine, theirs)
                        for theirs, mine, _ in schema.CLAIM_CONTEXT)


def _attempts(store, where=None, operands=(), *, equal=(), order=()):
    """THE ONE CROSSING out of the attempts table, and every row owned.

    The same rule the offers table follows, for the same reason: a read site is
    a chance to forget, and there is one.
    """
    # The reclaiming CLI retains its live query interface; status selects
    # detached records without SQL through this same adoption owner.
    records = (read_rows(store._connection, 'attempts', equal=equal, order=order)
               if where is None else store._connection.execute("SELECT * FROM attempts " + where, operands))
    return [boundaries.row(record, "a persisted attempt",
                           schema.ATTEMPT_COLUMNS)
            for record in records.fetchall()]


def _attempt_row(store, attempt_id):
    """The attempt, or ABSENCE -- and the two are different answers.

    A well-formed id naming nothing is an absence; an id that is not an id is a
    REFUSAL. Conflating them tells a caller "no such attempt" about a question
    that was never asked.
    """
    boundaries.identity(attempt_id, "a runtime attempt id")
    found = _attempts(store, equal=(('runtime_attempt_id', attempt_id),))
    return found[0] if found else None


ENDED_RUNTIMES = ("quiescent", "destroyed")


def runtime_axes_of(store, attempt_id):
    """047b: ONE attempt row's runtime axes, and nothing derived.

    `{"runtime_id", "execution_runtime", "cleanup"}`, or `None` for an absent
    attempt. The serving inbox tick asks only whether a live process can read
    an inbox; `attempt_runtime_of` also composes the model-attribution
    diagnostic, which re-read every attempt's journal and logs on every tick.
    """
    found = _attempt_row(store, attempt_id)
    if found is None:
        return None
    return {key: found[key] for key in ("runtime_id", "execution_runtime", "cleanup")}


def inbox_readable_attempts(store):
    """047b: the attempt ids whose started runtime a process may still read.

    A runtime is started (`runtime_id` set) and not ENDED (`quiescent` or
    `destroyed`); `uncertain` stays readable. One read of the attempts table,
    so the serving inbox tick visits only these attempts, not all history.
    """
    marks = ", ".join("?" for _ in ENDED_RUNTIMES)
    return {row["runtime_attempt_id"] for row in _attempts(
        store, f"WHERE runtime_id IS NOT NULL AND execution_runtime NOT IN ({marks})", ENDED_RUNTIMES)}


def _log_room_identity(store, attempt_id):
    """047b review: the identity of every log-room file the ended memos read.

    `(dev, ino, size, mtime_ns, ctime_ns)` of the room, of each entry in it (stream logs
    and their `<stream>.status.json` declarations, `attempt_log_format`) and of
    each entry in its `native` corner, all read no-follow. `None` when the
    room cannot be named or listed: the caller then derives fresh. The room is
    named by the persisted provider selection (a store row, memoized here on
    the store watermark alone).
    """
    import os
    from ..records import watermark_memo
    from . import attempt_logs, model_attribution

    def rooted(one):
        selected = model_attribution.selection_of(one, attempt_id)
        root = selected.get("logs_root") if isinstance(selected, dict) else None
        return attempt_logs.AttemptLogs(root=root, attempt_id=attempt_id).log_root if isinstance(root, str) else None
    try:
        room = watermark_memo(store, ("attempts.log_room", attempt_id), rooted, copy=False)
    except (ContractRefusal, ValueError, TypeError):
        return None
    if room is None:
        return ("no-room",)

    def stamp(held):
        return (held.st_dev, held.st_ino, held.st_size, held.st_mtime_ns, held.st_ctime_ns)
    try:
        found = [("", stamp(os.lstat(room)))]
        with os.scandir(room) as listing:
            for entry in listing:
                found.append((entry.name, stamp(entry.stat(follow_symlinks=False))))
                if entry.name == "native" and entry.is_dir(follow_symlinks=False):
                    with os.scandir(entry.path) as native:
                        found.extend(("native/" + one.name, stamp(one.stat(follow_symlinks=False))) for one in native)
    except FileNotFoundError:
        return ("absent",)
    except OSError:
        return None
    return tuple(sorted(found))


def _ended_memo(store, attempt_id, key, compute):
    """047b: an ENDED runtime's derivation, once per store change AND file move.

    A LIVE (or absent) runtime is always derived fresh.

    THE RULE (047b review, second round): every file the memoized derivation
    reads, directly or transitively, contributes `(dev, ino, size, mtime_ns, ctime_ns)`
    to the key, read BEFORE the derivation; a row naming a digest is not a
    substitute, and a file that cannot be stat'ed means "derive fresh". The
    integrity checks therefore run again whenever the bytes they verify could
    differ -- `ctime` is moved by every write and by `utime` and cannot be set
    back, so an in-place same-size rewrite with its mtime restored still moves
    the key -- and a refusal is raised, never kept (`records.watermark_memo`).

    EVERY FILE READ under `model_attribution._provider_failure` and
    `failure_cause._attempt_failure_cause_of`, and how it is keyed:

    * the attempt's LOG ROOM (`attempt_logs._room`, opened no-follow): every
      stream log `<stream>.log` (`_measured` lstat, `complete_record` read of
      `provider.stdout.log`), every `<stream>.status.json` declaration
      (`attempt_log_format.read_declaration`, via `capture_state` and
      `locators` from `failure_cause.raw_logs_of`), and the `native` corner's
      listing (`attempt_logs._native`) -- keyed by `_log_room_identity`: the
      room itself, each entry and each `native/` entry.
    * the sealed CUSTODY files `result.json` and `review.json`
      (`failure_cause._bound_bytes`, via `_retained_declaration` for the
      worker declaration and `review_report_of`) -- keyed by
      `failure_cause._custody_identity`, which stats exactly the paths
      `_retained_binding` would open.
    * `_provider_failure` -> `_declared_timeout` -> `attempt_failure_cause_of`
      reads the same files, so both memos carry both identities.

    Everything else either reads is a control-store row (provider selection
    and assessment, cessation intent/outcome, token journal, start and
    preparation failure, removal terminal, frozen output, artifacts,
    retained manifest), covered by the store watermark.
    """
    from ..records import Records, watermark_memo
    from .failure_cause import _custody_identity
    connection = getattr(store, "_connection", None)
    if isinstance(connection, Records) and connection.warm is None:
        # 047c: a DETACHED snapshot never memoizes a file-keyed answer
        # (`watermark_memo`, `also`), so its file identities would be stat'ed
        # and thrown away: 26% of the publisher's status read. Derive.
        # 04B: unless a WARM reader proved its version (`Records.warm`): then
        # the answer is kept across reads, keyed exactly as on a live store.
        return compute(store)
    axes = runtime_axes_of(store, attempt_id)
    if axes is None or axes["execution_runtime"] not in ENDED_RUNTIMES:
        return compute(store)
    logs = _log_room_identity(store, attempt_id)
    custody = _custody_identity(store, attempt_id) if logs is not None else None
    if logs is None or custody is None:
        return compute(store)
    return watermark_memo(store, (key, attempt_id), compute, also=(logs, custody))


def attempt_runtime_of(store, attempt_id):
    """W55758: the durable runtime facts a RECOVERY may branch on.

    A READ AND NOTHING ELSE, and it exists because a public recovery command
    has to choose between two endings that are not interchangeable. An attempt
    whose runtime ATTACHED is ended by `abandon_attempt`, which refuses one
    that never did; an attempt interrupted after credential materialization
    and before attachment has no attempt ending to reach at all, and inventing
    a terminal one for it would be a second ending beside the ruled one.

    WITHOUT THIS the deployment could only learn which it was by CALLING the
    abandonment and reading the sentence in its refusal. A branch that turns
    on the wording of a message is a branch that changes when the message is
    improved, and this question is the manager's own durable state rather than
    an accident of prose.

    ABSENCE IS AN ANSWER. A well-formed id naming no attempt answers `None`,
    exactly as `_attempt_row` does, and a malformed one is a refusal.
    """
    found = _attempt_row(store, attempt_id)
    if found is None:
        return None
    from . import model_attribution
    selected = model_attribution.selection_of(store, attempt_id)
    account = model_attribution.assessment_of(store, attempt_id) if selected is not None else None
    return {"attempt_id": found["runtime_attempt_id"],
            **({"model_attribution": model_attribution.diagnostic_of(store, attempt_id)} if selected is not None else {}),
            **({"model_attribution_hold": account["cause"]} if account is not None and account["outcome"] == "held" else {}),
            # Work 02P: the owner's acceptance choice and a provider's own
            # failure are separate facts beside the frozen hold.
            **({"model_attribution_acceptance": "available"} if account is not None and account["outcome"] == "held"
               and model_attribution.acceptable_hold(store, attempt_id) is not None else
               {"model_attribution_acceptance": "owner-accepted-unconfirmed"} if account is not None
               and account["outcome"] == model_attribution.ACCEPTED_OUTCOME else {}),
            **({"provider_failure": failure["kind"]} if selected is not None and account is not None and account["outcome"] == "held"
               and (failure := model_attribution.provider_failure(store, attempt_id)) is not None else {}),
            # 05C (SCH-3b): whether the provider reported the model it ran.
            # 08A (D50): with no frozen assessment, the pending text for this attempt's own record.
            **({"model_identity": model_attribution.reported_identity(account, found)} if selected is not None else {}),
            "runtime_id": found["runtime_id"],
            "execution_runtime": found["execution_runtime"],
            "cleanup": found["cleanup"],
            # W55758, approver ruling APPROVE-EXTEND (M60437): THE FIXED
            # ASSIGNMENT TRAVELS WITH THE RUNTIME AXES, in ONE atomic read.
            #
            # A public recovery command is editable-grants-driven, and nothing
            # was holding those grants against what the manager fixed: a
            # grants file naming another generation ended the attempt anyway
            # and then wrote its own generation into the recovery record as
            # though it were the identity the ending used. The hold needs the
            # complete four-part identity, and it needs it from the SAME read
            # the branch turns on -- two reads are two moments, and a caller
            # comparing one against the other would be comparing an attempt
            # with itself at two times.
            #
            # `None` when activation never fixed one, which is its own
            # refusal at the caller: an attempt with no fixed assignment is
            # not one a grants file can be held against.
            "assignment": _fixed_assignment(found)}





# 03T: the runtime values a viewer reads as a worker being busy.
RUNNING_RUNTIMES = ("running", "cancel-requested", "stopping")
# 03T: how many of an attempt's newest observation rows the status read walks.
ENTRY_WINDOW = 64


def execution_entry_instants(store, attempt_id):
    """03T: recorded entry instants of the execution axis, for the STATUS
    read's live allocations only (never the tick or worker paths), BOUNDED.

    No column records when an axis entered its value (`attempts.observed_at`
    is the last change of ANY axis), so this reads the observation rows every
    accepted observation writes, whose digest is `digest({"attempt_id",
    "axis", "value"})`. Per attempt it reads only the newest `window` rows
    through the `observations_manager_order` index (runtime_attempt_id,
    manager_seq), `window` being ENTRY_WINDOW, so cost stays flat however long
    the history grows. Walking
    them newest first, `execution_runtime_since` is the earliest row of the
    trailing run recording the current value and `running_since` the earliest
    of the trailing run inside RUNNING_RUNTIMES (only while current is one of
    them), and 0AN `exited_since` the earliest of the trailing run inside
    ENDED_RUNTIMES (the agent's exit as first observed, kept across its
    runtime's destruction; only while current is one of them). A run still open at the window's edge, or one no row records,
    answers None -- unknown, never a guess.
    """
    boundaries.identity(attempt_id, "a runtime attempt id")
    window = ENTRY_WINDOW
    found = store._connection.execute(
        "SELECT execution_runtime FROM attempts WHERE runtime_attempt_id = ?", (attempt_id,)).fetchone()
    if found is None:
        return None
    current = found["execution_runtime"]
    values = {digest({"attempt_id": attempt_id, "axis": "execution_runtime", "value": value}): value
              for value in TRANSITIONS["execution_runtime"]}
    rows = store._connection.execute(
        "SELECT observation_digest, observed_at FROM observations WHERE runtime_attempt_id = ? "
        "ORDER BY manager_seq DESC LIMIT ?", (attempt_id, window)).fetchall()
    since = running = exited = None
    same = in_running = in_ended = True
    closed = False
    for row in rows:
        value = values.get(row["observation_digest"])
        if value is None:
            continue
        same = same and value == current
        in_running = in_running and value in RUNNING_RUNTIMES
        if same:
            since = row["observed_at"]
        in_ended = in_ended and value in ENDED_RUNTIMES
        if in_running:
            running = row["observed_at"]
        if in_ended:
            exited = row["observed_at"]
        if not same and not in_running and not in_ended:
            closed = True
            break
    if not closed and len(rows) == window:
        # The window ended inside a run: its first row may be older.
        since = None if same else since
        running = None if in_running else running
        exited = None if in_ended else exited
    return {"execution_runtime_since": since,
            "running_since": running if current in RUNNING_RUNTIMES else None,
            "exited_since": exited if current in ENDED_RUNTIMES else None}


UNSTARTED_SETTLE_KIND = "attempt.unstarted-settle"


def _unstarted_settle_operation_id(attempt):
    """Work 030: the ONE settlement identity for a fenced never-started attempt."""
    return UNSTARTED_SETTLE_KIND + ":" + digest({
        "attempt_id": attempt["runtime_attempt_id"],
        "assignment": _fixed_assignment(attempt)})[len("sha256:"):]


def _never_started_settled(store, row):
    """Work 030: positive never-started absence that survived its own fence.

    The pre-attach fence moves `not-started` to `cancel-requested` inside the
    transaction that commits its declaration, so a start can no longer commit;
    `settle_fenced_unstarted` later moves it to the terminal `destroyed` with
    cleanup `complete` and journals its record. Either way no runtime is
    attached and no `runtime.start` was ever committed, which is the same
    positive absence a recorded failed preparation proves. Any other value,
    an attached runtime or a committed start refuses.
    """
    if row["runtime_id"] is not None or store.operation_record(_start_operation_id(row)) is not None:
        return False
    if row["execution_runtime"] == "cancel-requested":
        declaration = store.operation_record("attempt.abandon:" + digest({
            "attempt_id": row["runtime_attempt_id"], "assignment": _fixed_assignment(row)})[len("sha256:"):])
        if declaration is None or declaration["state"] != "committed" or declaration["kind"] != "attempt.abandon":
            return False
        try:
            return json.loads(declaration["result"]).get("runtime_id", "attached") is None
        except (TypeError, ValueError, AttributeError):
            return False
    if row["execution_runtime"] == "destroyed" and row["cleanup"] == "complete":
        settled = store.operation_record(_unstarted_settle_operation_id(row))
        return settled is not None and settled["state"] == "committed" and settled["kind"] == UNSTARTED_SETTLE_KIND
    return False


def ended_before_start(store, attempt_id):
    """I141: `provider_home_cessation_of(...)['ended_before_start']` alone, for
    callers that need only that proof. It reads owner records only (no SQL of
    its own), so it is safe inside a detached status snapshot, where the
    observation time `provider_home_cessation_of` also answers is not readable."""
    row = _attempt_row(store, attempt_id)
    return row is not None and _ended_before_start(store, row)


def _ended_before_start(store, row):
    # A durable failed preparation plus no start intent is positive absence.
    # The start gate checks this same immutable ending inside its transaction,
    # so a delayed caller cannot start this holder after its home is released.
    failure = attempt_preparation_failure_of(store, row["runtime_attempt_id"])
    return ((row["execution_runtime"] == "not-started" and row["runtime_id"] is None
             and store.operation_record(_start_operation_id(row)) is None
             and failure is not None and failure["execution_runtime"] == "not-started"
             and failure["runtime_id"] is None) or _never_started_settled(store, row))


def provider_home_cessation_of(store, attempt_id):
    """Exact runtime observation time, not a later cleanup/update timestamp.

    Kept inside the runtime owner so home reuse never infers cessation from
    a scheduler release, an ended attempt or a provider exit.
    """
    row = _attempt_row(store, attempt_id)
    if row is None:
        return None
    if _ended_before_start(store, row):
        return {"attempt_id": attempt_id, "runtime": "not-started",
                "ended_before_start": True, "cleanup": row["cleanup"],
                "observed_at": None, "last_activity_at": row["activity_at"] or row["created_at"]}
    observed = digest({"attempt_id": attempt_id, "axis": "execution_runtime", "value": "destroyed"})
    observation = store._connection.execute(
        "SELECT MAX(observed_at) AS observed_at FROM observations "
        "WHERE runtime_attempt_id = ? AND observation_digest = ?",
        (attempt_id, observed)).fetchone()
    return {"attempt_id": attempt_id, "runtime": row["execution_runtime"],
            "cleanup": row["cleanup"], "observed_at": observation["observed_at"],
            "last_activity_at": row["activity_at"] or row["created_at"]}


def execution_inert(store, attempt_id):
    """Work 037: positive evidence that this attempt is not executing and cannot
    begin to while no manager serves the instance.

    Two shapes qualify. A never-started attempt, by the same owner predicate
    that releases its provider home (`provider_home_cessation_of`'s
    `ended_before_start`: a recorded failed preparation, or Work 030's fenced
    declaration or settlement, each with no runtime and no committed start).
    Or a started attempt whose one fixed `runtime.start` is committed and whose
    attached runtime was observed `quiescent` or `destroyed`: neither axis
    value has a transition back to `running` except through a new engine
    observation (`uncertain`), which only a serving manager makes, and the
    committed start is the attempt's only start, so its own reservation cannot
    launch another runtime. `start-requested`, `running`, `stopping`,
    `uncertain` and a cancellation of an attached runtime are not inert.
    """
    row = _attempt_row(store, attempt_id)
    if row is None:
        return False
    if _ended_before_start(store, row):
        return True
    start = store.operation_record(_start_operation_id(row))
    return (row["runtime_id"] is not None
            and row["execution_runtime"] in ("quiescent", "destroyed")
            and start is not None and start["state"] == "committed")


def execution_blockers(store, participant=None):
    """Work 03E: every attempt that is NOT proven inert (`execution_inert`).

    Scoped to `participant` when given -- its own attempts plus any attempt
    not yet bound to a participant, which could be anybody's -- and to the
    whole store otherwise. The caller must exclude a serving manager (hold
    the manager instance lock) for the answer to mean "nothing executes".
    Answers [{attempt_id, execution_runtime}]; empty is the positive proof.
    """
    if participant is not None:
        boundaries.text(participant, "a participant whose attempts are asked")
    rows = store._connection.execute(
        "SELECT runtime_attempt_id AS attempt_id, execution_runtime FROM attempts "
        "WHERE ? IS NULL OR assignment_participant = ? OR assignment_participant IS NULL "
        "ORDER BY runtime_attempt_id", (participant, participant)).fetchall()
    return [{"attempt_id": row["attempt_id"], "execution_runtime": row["execution_runtime"]}
            for row in rows if not execution_inert(store, row["attempt_id"])]


def runtime_recovery_inventory(store):
    """Read every attempt's exact runtime and resource-owner cessation evidence.

    Includes attempts not yet linked to Job episodes. Absence of a workspace
    token is explicit uncertainty, never a synthetic non-launch proof. The
    caller must exclude concurrent writers before using this inventory.

    One derivation per detached snapshot (Work 020): admission safety asks it
    once per worker.
    """
    from ..records import snapshot_memo
    return snapshot_memo(store, "runtime_recovery_inventory", _runtime_recovery_inventory)


def _runtime_recovery_inventory(store):
    from . import tokens
    result = []
    for row in _attempts(store, order=("runtime_attempt_id",)):
        token = None
        identity = row['runtime_attempt_id']
        if row['workspace_device'] is not None and row['workspace_inode'] is not None:
            domain = tokens.domain_of('workspace', tokens.workspace_identity(row))
            generation = tokens.generation_of(store, domain, execution=identity, operation=_start_operation_id(row))
            if generation is not None:
                token = tokens.token_of(store, domain, generation)
        result.append({'attempt_id': identity, 'runtime': attempt_runtime_of(store, identity), 'token': token})
    return result


def _committed_record(store, attempt_id, operation_id, what, members):
    """One of this manager's OWN journalled records, read back and owned.

    W76207 re-review [P1]: the two ending readers below had this written out
    twice, so the boundary that owns an adopted record existed at two sites
    with two labels for one rule. A rule that exists twice is a rule that holds
    in one of the two places, and this distribution has been shown that more
    than once -- so the identity derivation and the per-record comparisons stay
    with each reader, and the part that is the SAME becomes one owner.

    THE DISCIPLINE IS `intake`'s, applied here for the same reason it applies
    there. An identity is not a warrant: a row this manager committed as
    something else, under an id that happens to collide, must not be readable
    as an ending -- it would end somebody's stage on the strength of an
    unrelated act. So the kind agrees, the answer is decoded through the
    journal's own `replay` rather than off the stored bytes, and the document
    is owned before a caller sees a member of it.

    ABSENCE IS THE ORDINARY ANSWER, and a REFUSED row is absence too: these
    identities are journalled only on the committed path, so a refusal under
    one is a collision rather than evidence, and reading it as an ending would
    invent one out of a conflict.

    THE LABEL CARRIES A LITERAL. A shared owner whose label is entirely the
    caller's noun is one the boundary inventory cannot attribute and a probe
    cannot assert; `_optional` above is under the same rule for the same
    reason.
    """
    held = store.operation_record(operation_id)
    if held is None or held["state"] != "committed":
        return None
    kind = f"runtime.{what}"
    if held.get("kind") != kind:
        raise ContractRefusal(
            "integrity", "schema",
            f"attempt {name_value(attempt_id)} names operation "
            f"{name_value(operation_id)}, which this manager committed as "
            f"{name_value(held.get('kind'))} rather than a "
            f"{what} record")
    _, committed = store.replay(operation_id, held["signature"], kind=kind)
    if committed is None:
        raise ContractRefusal(
            "integrity", "schema",
            f"attempt {name_value(attempt_id)} names operation "
            f"{name_value(operation_id)}, which this manager committed with "
            f"no recorded answer for a {what} record")
    # THE LABEL IS A LITERAL, and the varying half is carried by the refusals
    # around it rather than inside it. A label composed out of the caller's
    # noun is one the boundary inventory extracts with a hole in it and a probe
    # can never match; the kind this record had to be is already named, exactly,
    # by the mismatch refusal above.
    return boundaries.document(committed, "a committed ending record",
                               required=members)


def attempt_start_failure_of(store, attempt_id):
    """W76207: this manager's OWN record that an attempt's start FAILED.

    THE CONSUMER COULD NOT SEE THIS, and that is the whole reason it exists.
    `request_runtime_start` journals its intent and only THEN calls the
    adapter, so an adapter fault cannot be that operation's refusal -- it is
    its own journalled act, under the identity `start_failure_operation_id`
    derives. A projection built on `attempt_runtime_of` alone therefore reads
    a stage as RUNNING whenever failed-start reconciliation attached a runtime
    id, because an attached identity was the only fact it could ask for.

    A READ OF THE OWNER'S OWN RECORD, and deliberately not a second runtime
    state. The identity is derived from the attempt row exactly as the
    recorder derives it, and the answer is the journal's committed document.
    Nothing here decides what a failed start MEANS for anybody's stage; it
    makes a fact this manager already recorded askable by a public name
    instead of only by opening a table.

    ABSENCE IS THE ORDINARY ANSWER, twice over: a well-formed id naming no
    attempt, and an attempt whose start has not failed, are both `None` -- the
    same shape the other two projections answer with.

    A REFUSED ROW IS NOT A START FAILURE. `_record_and_raise_start_failure`
    journals this identity only on the committed path, so a refusal under it
    is a collision rather than evidence, and reading one as a failure would
    invent an ending out of a conflict.
    """
    found = _attempt_row(store, attempt_id)
    if found is None:
        return None
    # THE KIND, THE JOURNAL'S OWN DECODE AND THE DOCUMENT OWNERSHIP ARE THE
    # SHARED OWNER'S -- `intake`'s discipline, written once for both endings.
    record = _committed_record(store, attempt_id,
                              start_failure_operation_id(found),
                              "start-failed", documents.RUNTIME_START_FAILED)
    if record is None:
        return None
    # ...AND THE FACTS IT NAMES ARE THIS ATTEMPT'S OWN. The three compared here
    # are exactly what the identity is DERIVED from, so comparing them re-proves
    # the digest's contents instead of trusting that a matching id could only
    # have come from matching facts.
    for member, mine in (("attempt_id", attempt_id),
                         ("expect", _fixed_assignment(found)),
                         ("start_operation_id", _start_operation_id(found))):
        if record[member] != mine:
            raise ContractRefusal(
                "integrity", "schema",
                f"the failed-start record for attempt "
                f"{name_value(attempt_id)} names {member} "
                f"{name_value(record[member])} and this attempt now carries "
                f"{name_value(mine)}; a record describing another act cannot "
                f"say what happened to this one")
    # `runtime_id` AND `execution_runtime` ARE DELIBERATELY NOT COMPARED, and
    # this reader has a sharper reason than `intake`'s. They capture the axes
    # at the instant the failure settled, and reconciliation may legitimately
    # attach a runtime afterwards -- which is the EXACT case this projection
    # exists for. Requiring them to agree would refuse the one situation it was
    # added to report.
    #
    # 05L-D round 3 (C-a): A FAILURE SUPERSEDED BY ATTACHMENT IS NOT THIS START'S
    # ANSWER ANY MORE. See `_supersede_start_failure`; the failed-start record
    # itself is kept as it was written.
    if _start_failure_superseded(store, found):
        return None
    return record


# 05L-D round 3 (C-a). An integration start can be journalled as failed while
# nothing was established: the adapter faulted and Docker then did not answer
# for the start's container name (`integration_retirement.
# _record_unsettled_start_failure`). When a later reconciliation finds the
# start's own container under that name and attaches it, the start did happen,
# and that earlier failure no longer describes it. The reconciler journals
# "start failure superseded by attachment" under the failure's own identity;
# `attempt_start_failure_of`, the one reader every consumer asks, then answers
# no failure, so the stage leaves `exceptional` and a complete later result is
# concluded like any other.
#
# Round 4: THE ORIGINAL RECORD SAYS WHETHER IT IS SUPERSEDED. A failure record
# carries the runtime the attempt named when it was journalled; one that names
# none, on an attempt whose container is attached now, was journalled before
# the attachment. The reconciler reads exactly that on every tick, so a manager
# that stopped after the attachment committed and before the supersession was
# journalled repairs it on restart.
START_FAILURE_SUPERSEDED = "runtime.start-failed.superseded"


def _superseded_operation_id(attempt):
    return start_failure_operation_id(attempt) + ":superseded-by-attachment"


def _start_failure_superseded(store, attempt):
    held = store.operation_record(_superseded_operation_id(attempt))
    return held is not None and held.get("kind") == START_FAILURE_SUPERSEDED and held.get("state") == "committed"


def _supersede_start_failure(store, attempt_id, runtime_id):
    """Journal that this attempt's recorded start failure is superseded by the attachment of `runtime_id`. Replays."""
    attempt = _require_attempt(store, attempt_id)
    record = {"attempt_id": attempt_id, "start_operation_id": _start_operation_id(attempt),
              "start_failure_operation_id": start_failure_operation_id(attempt),
              "runtime_id": runtime_id, "superseded_by": "attachment"}
    return store.transact(_superseded_operation_id(attempt), START_FAILURE_SUPERSEDED,
                          manager_signature(START_FAILURE_SUPERSEDED, record), lambda _connection: record)


def attempt_preparation_failure_of(store, attempt_id):
    """W76207: this manager's OWN record that a post-claim PREPARATION failed.

    A SIBLING OF `attempt_start_failure_of`, and separate for the reason the
    two records are separate. That one is the account of a START ACT that
    failed, and `intake` reads it as the authority to remove a container this
    manager started. This one is the DEPLOYMENT'S ending: its post-claim
    composition could not carry the attempt further. Re-review
    2026-09-03T19:24:19Z [P1]: it says nothing about whether a start act
    occurred or what exists on the engine -- a continuation refused after an
    earlier process started a runtime is recorded here too -- and it authorizes
    nothing. Two facts, two kinds, two readers.

    Held to exactly the discipline its sibling is: the kind agrees, the answer
    is decoded through the journal's own `replay`, and the facts the identity
    is derived from are re-proved against this attempt rather than trusted
    because an id matched.

    `runtime_id` AND `execution_runtime` ARE NOT COMPARED, for the sibling's
    reason once more: they capture the axes at the instant the preparation
    refused, and a later reconciliation may legitimately move either.
    """
    found = _attempt_row(store, attempt_id)
    if found is None:
        return None
    record = _committed_record(store, attempt_id,
                              _preparation_failure_operation_id(found),
                              "preparation-failed",
                              documents.RUNTIME_PREPARATION_FAILED)
    if record is None:
        return None
    for member, mine in (("attempt_id", attempt_id),
                         ("expect", _fixed_assignment(found))):
        if record[member] != mine:
            raise ContractRefusal(
                "integrity", "schema",
                f"the preparation-failure record for attempt "
                f"{name_value(attempt_id)} names {member} "
                f"{name_value(record[member])} and this attempt now carries "
                f"{name_value(mine)}; a record describing another act cannot "
                f"say what happened to this one")
    return record


def attempt_activity_of(store, attempt_id):
    """W61599: the DEFAULT LIVENESS PROJECTION, and nothing about content.

    Two numbers answer the question an operator actually asks of a running
    worker -- "is this thing moving?" -- without opening its container, naming
    a provider-private path or reading one byte the child produced: how much
    of its native session stream this manager has OBSERVED, and when the
    manager last received some of it.

    APPROVER RULING M61707 BOUNDS WHAT THIS IS. It is an observation and not
    proof of useful progress: repeated noise grows the count, a long quiet
    model call leaves it unchanged, and a provider may expose no measurable
    stream at all. It never renews a claim, clears a gate, extends a deadline
    or authorizes recovery, so nothing in this manager branches on it.

    ABSENCE IS TWO DIFFERENT ANSWERS, and they are not interchangeable. A
    well-formed id naming no attempt is `None` -- there is nothing to be live.
    A recorded attempt nobody has observed yet answers a projection whose
    members are `None`: it exists and has shown nothing, which is exactly what
    an operator watching a start needs to be told rather than a zero that
    would read as "observed, and empty".
    """
    found = _attempt_row(store, attempt_id)
    if found is None:
        return None
    return {"attempt_id": found["runtime_attempt_id"],
            "bytes_observed": found["activity_bytes"],
            "observed_at": found["activity_at"]}


def observe_activity(store, *, attempt_id, bytes_observed):
    """One liveness observation: MONOTONIC, manager-stamped, content-free.

    The operand is a CUMULATIVE TOTAL rather than a delta, and that is what
    makes a lost, duplicated or reordered report harmless: two observers
    reporting the same stream cannot double-count it, and a report that
    arrives late is simply behind. A delta would make this counter the sum of
    everything that happened to reach it.

    MONOTONIC IS DECIDED INSIDE THE WRITE, against the exact value the update
    compares, for the reason `observe` decides its transition there: a
    host-language check around an unconditional write is two moments, and the
    second one overwrites whatever landed in between.

    A REPEAT OF THE SAME TOTAL IS NOT ACTIVITY. It is accepted -- an observer
    that polls a quiet stream is behaving correctly -- and it deliberately
    does NOT move the instant, because the instant is the age of the latest
    OBSERVED ACTIVITY and advancing it would make a wedged worker look freshly
    alive. That is the exact misreading this projection exists to prevent, so
    the no-op is the whole point rather than an optimization.

    A DECREASE REFUSES. A total that went backwards is not this stream, and
    quietly accepting it would let a stale or confused observer make a
    progressing worker look stalled.

    THE INSTANT IS THE MANAGER'S. `store._now()` is the same clock the journal
    stamps rows from; a provider timestamp would be the observed child's own
    account of its liveness, which is the thing being questioned.
    """
    _require_attempt(store, attempt_id)
    if type(bytes_observed) is not int or bytes_observed < 0:
        raise ContractRefusal(
            "integrity", "schema",
            f"an observed activity total is a whole number of bytes this "
            f"manager has seen, which cannot be negative; this is "
            f"{name_value(bytes_observed)}")
    # A SAVEPOINT for the same reason `observe` takes one: the conditional
    # write and the read that explains its outcome are one answer at one
    # moment, and a caller must never be told "you went backwards" about a
    # value some other writer moved between the two statements.
    mark = f"activity_{abs(hash(attempt_id)) % 10 ** 12}"
    connection = store._connection
    connection.execute(f"SAVEPOINT {mark}")
    try:
        connection.execute(
            "UPDATE attempts SET activity_bytes = ?, activity_at = ? "
            "WHERE runtime_attempt_id = ? "
            "AND (activity_bytes IS NULL OR activity_bytes < ?)",
            (bytes_observed, store._now(), attempt_id, bytes_observed))
        held = _require_attempt(store, attempt_id)["activity_bytes"]
        if held is not None and held > bytes_observed:
            raise ContractRefusal(
                "runtime-observation", "state-regression",
                f"this manager has already observed {held} byte(s) of "
                f"{name_value(attempt_id)}'s session stream and this reports "
                f"{bytes_observed}; an observed total never goes backwards")
    except BaseException:
        try:
            connection.execute(f"ROLLBACK TO {mark}")
        except Exception:
            pass
        try:
            connection.execute(f"RELEASE {mark}")
        except Exception:
            pass
        raise
    connection.execute(f"RELEASE {mark}")
    return attempt_activity_of(store, attempt_id)


def pin_boundary_identity(store, *, attempt_id, source, workspace):
    """Record the OBJECTS this attempt's two boundary roots were.

    W71917. The devices and inodes this manager itself observed when it
    nominated the source and allocated the workspace. Within one incarnation
    the composed boundary holds them in memory and the adoption gate compares
    against them; this is what makes the same comparison possible after a
    RESTART, when the boundary is recomposed from configuration and there
    would otherwise be nothing to compare against. A directory unlinked and
    recreated at the same path resolves to the same characters and a different
    inode, and a manager that forgot the first one would start a runtime over
    material nobody nominated.

    BOTH ROOTS, IN ONE ACT, and W71917's third review is why. This recorded
    only the source, so a real directory put at the WORKSPACE's pathname was
    adopted with nothing to compare it against -- and that is the writable
    half, the one an assignment's answer is collected out of. The boundary
    proves the two together because the properties that matter are relations
    between them; recording them apart would allow a row that had proved one.

    NOT A CONTENT IDENTITY, and the finding pins the distinction. This is a
    fact about which OBJECT a path named, already looked at by the nomination
    that admitted it; it costs no walk, no read, no hash and no enumeration,
    and what is inside the tree remains something this manager never measures.

    WRITE-ONCE, AND AN EXACT REPEAT IS NOT A WRITE. The identity of an
    attempt's roots is fixed when that attempt's boundary is composed -- every
    later incarnation composes over the SAME attempt roots, so it re-observes
    the same objects or it is looking at a replacement, and a replacement must
    refuse rather than overwrite the evidence that would have caught it.

    AND WRITE-ONCE IS DECIDED UNDER THE WRITE LOCK, which W71917's fourth
    review found it was not. `ControlStore` opens SQLite with
    `isolation_level=None`, so a read followed by an unconditional `UPDATE` is
    TWO autocommit transactions with a window between them: the reviewer drove
    two real store connections through the absence read before either wrote,
    and both were told they had pinned while the second silently replaced the
    first. That is the exact concurrency this evidence exists for -- two
    incarnations composing on opposite sides of a directory replacement -- so
    the mechanism was false precisely where it mattered.

    The lock decides now, exactly as it does for a journalled act and for
    `manifests.retain_manifest`: `BEGIN IMMEDIATE` before the read, the
    replay/collision decision inside it, and the `UPDATE` carrying its own
    all-four-columns-still-NULL predicate. The predicate is not redundant with
    the lock. It is what makes the write REFUSE rather than clobber if the row
    were ever reached by a path that did not hold this transaction, and a
    `rowcount` other than one is that fault arriving as a refusal instead of
    as a silent overwrite.
    """
    _require_attempt(store, attempt_id)
    taken = {}
    for name, pair in (("source", source), ("workspace", workspace)):
        try:
            device, inode = pair
        except (TypeError, ValueError):
            raise ContractRefusal(
                "integrity", "schema",
                f"a {name} object identity is the `(device, inode)` pair this "
                f"manager read from the filesystem; this is "
                f"{name_value(pair)}") from None
        for value, what in ((device, f"a {name} device number"),
                            (inode, f"a {name} inode number")):
            if type(value) is not int or type(value) is bool or value < 0:
                raise ContractRefusal(
                    "integrity", "schema",
                    f"{what} is a whole number this manager read from the "
                    f"filesystem; this is {name_value(value)}")
        taken[name] = (device, inode)
    minted = (taken["source"], taken["workspace"])
    connection = store._connection
    connection.execute("BEGIN IMMEDIATE")
    try:
        held = boundary_identity_of(store, attempt_id)
        if held is None:
            written = connection.execute(
                "UPDATE attempts SET source_device = ?, source_inode = ?, "
                "workspace_device = ?, workspace_inode = ? "
                "WHERE runtime_attempt_id = ? "
                "AND source_device IS NULL AND source_inode IS NULL "
                "AND workspace_device IS NULL AND workspace_inode IS NULL",
                (minted[0][0], minted[0][1], minted[1][0], minted[1][1],
                 attempt_id)).rowcount
            if written != 1:
                raise ContractRefusal(
                    "integrity", "conflict",
                    f"attempt {name_value(attempt_id)} read no pinned "
                    f"boundary identity and then matched no unpinned row to "
                    f"write; the row was pinned by a writer this transaction "
                    f"does not see, and a pin that cannot prove it was the "
                    f"first refuses rather than replacing durable custody "
                    f"evidence")
    except BaseException:
        _rollback(connection)
        raise
    if held is not None:
        # NOTHING WAS WRITTEN, so this ends the transaction rather than
        # committing one. The decision was still made inside it, which is the
        # point: a collision observed outside the lock is a collision another
        # writer can resolve differently a microsecond later.
        _rollback(connection)
        if held == minted:
            return held
        raise ContractRefusal(
            "refused", "operation-collision",
            f"attempt {name_value(attempt_id)} already pinned its boundary as "
            f"source device {held[0][0]} inode {held[0][1]} and workspace "
            f"device {held[1][0]} inode {held[1][1]}, and this reports source "
            f"device {minted[0][0]} inode {minted[0][1]} and workspace device "
            f"{minted[1][0]} inode {minted[1][1]}; a root that became another "
            f"object is refused rather than re-pinned, because re-pinning it "
            f"would erase the evidence that catches the replacement")
    connection.execute("COMMIT")
    return minted


def _rollback(connection):
    """End the transaction, and never turn a refusal into a fault.

    `manifests.retain_manifest`'s handler, at its second site. A rollback that
    raises would replace the refusal the caller needs to see with an error
    about the transaction that was being unwound to deliver it.
    """
    try:
        connection.execute("ROLLBACK")
    except Exception:
        pass


def recorded_input_of(store, attempt_id):
    """What input identity this attempt WAS RECORDED AGAINST, or `None`.

    W363066. A recovery caller holds an attempt and roots and no stage, so it
    cannot ask a Job which input it serves -- but the manager already wrote
    the answer down: `record_attempt` fixes `input_digest` at the start, and
    `authorize_input_root` holds a composed root to exactly that value. This
    is the same column, read alone, so a caller can tell the two cases apart
    BEFORE it decides whether a root has to be proved:

      an attempt recorded against the manager's installed input needs no root
      read at all, and refusing one whose root has already been removed would
      be a new failure in a path that owes an ending; and
      an attempt recorded against ANOTHER input must not be described by the
      installed one, so for that attempt the root is the only honest source
      and `authorize_input_root` is how it is read.

    ABSENCE AND NONE ARE DIFFERENT ANSWERS and both are answers here. No such
    attempt is `None` because the recovery callers above it already treat an
    unknown attempt as nothing to reconcile rather than a refusal; an attempt
    that exists and recorded no digest is `None` because it was never claimed
    against an input and so was never delivered one. Neither is a licence to
    skip a comparison: `authorize_input_root` still refuses a root for an
    attempt with no recorded digest, and this function starts nothing.
    """
    found = _attempt_row(store, attempt_id)
    return None if found is None else found["input_digest"]


def boundary_identity_of(store, attempt_id):
    """The pinned source and workspace `(device, inode)` pairs, or `None`.

    ABSENCE IS AN ANSWER and it is the ordinary one before a boundary has been
    composed. It is NOT a licence to skip the comparison afterwards: the
    caller that composes the boundary pins immediately, so a later incarnation
    reading `None` for an attempt that already has roots is a store that lost
    something rather than an attempt that never had it.
    """
    found = _require_attempt(store, attempt_id)
    if found["source_device"] is None or found["source_inode"] is None:
        return None
    return ((found["source_device"], found["source_inode"]),
            (found["workspace_device"], found["workspace_inode"]))


def _require_attempt(store, attempt_id):
    attempt = _attempt_row(store, attempt_id)
    if attempt is None:
        raise ContractRefusal("refused", "precondition",
                              f"no runtime attempt {name_value(attempt_id)}")
    return attempt


def assignment_of(store, attempt_id):
    """The durable assignment and authorization identity fixed to an attempt."""
    attempt = _require_attempt(store, attempt_id)
    if attempt["assignment_generation"] is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} has not activated an assignment")
    return {"runtime_attempt_id": attempt["runtime_attempt_id"],
            "authority_uuid": attempt["authority_uuid"],
            "work_id": attempt["work_id"],
            "participant": attempt["assignment_participant"],
            "generation": attempt["assignment_generation"],
            "principal": attempt["assignment_principal"],
            "effective_scope": attempt["assignment_scope"]}


def _fixed_assignment(attempt):
    """The four-part identity activation fixed, or None.

    Never three quarters of one: the schema's CHECK keeps the four columns
    together, and this reads them together so no caller can compare a subset.
    """
    if attempt["assignment_generation"] is None:
        return None
    return documents.assignment(
        work_ref=documents.work_ref(
            authority_uuid=attempt["authority_uuid"],
            work_id=attempt["work_id"]),
        participant=attempt["assignment_participant"],
        generation=attempt["assignment_generation"])


def record_attempt(store, *, attempt_id, adapter_name, adapter_digest,
                   profile_digest, input_digest=None, policy_digest=None,
                   image_digest=None, toolchain_digest=None):
    """Record the attempt an accepted offer named.

    EVERY DURABLE OPERAND RIDES THE SIGNATURE. The frozen host signed three of
    eight, so a changed adapter name or input digest replayed instead of
    colliding -- an operation identity that ignores operands is not an identity.
    """
    boundaries.identity(attempt_id, "a runtime attempt id")
    boundaries.text(adapter_name, "an adapter name")
    boundaries.text(adapter_digest, "an adapter digest")
    boundaries.text(profile_digest, "an attempt's profile digest")
    # THE OPTIONAL DIGESTS ARE OPERANDS TOO. An optional operand is exactly the
    # kind a sweep by imagination misses, and each of these reaches a TEXT
    # column and the signature.
    _optional(input_digest, "an attempt's input digest")
    _optional(policy_digest, "an attempt's policy digest")
    _optional(image_digest, "an image digest")
    _optional(toolchain_digest, "a toolchain digest")
    operands = {"attempt_id": attempt_id, "adapter_name": adapter_name,
                "adapter_digest": adapter_digest,
                "profile_digest": profile_digest, "input_digest": input_digest,
                "policy_digest": policy_digest, "image_digest": image_digest,
                "toolchain_digest": toolchain_digest}
    signature = manager_signature("attempt.record", operands)

    def act(connection):
        connection.execute(
            "INSERT INTO attempts (runtime_attempt_id, adapter_name, "
            "adapter_digest, profile_digest, input_digest, policy_digest, "
            "image_digest, toolchain_digest, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (attempt_id, adapter_name, adapter_digest, profile_digest,
             input_digest, policy_digest, image_digest, toolchain_digest,
             store._now()))
        return documents.attempt_recorded(attempt_id=attempt_id,
                                          adapter_name=adapter_name,
                                          profile_digest=profile_digest)

    return store.transact(f"attempt.record:{attempt_id}", "attempt.record",
                          signature, act)


def _optional(value, what):
    """An operand that may be absent -- and is owned when it is not.

    Absence and a value are different answers, so the rule is applied to the
    value rather than to whether the caller mentioned it.
    """
    # A LITERAL IN THE LABEL, even here. A shared owner whose label is entirely
    # the caller's noun is one the inventory cannot attribute and a probe cannot
    # assert -- the machinery caught this the moment the helper was written, for
    # the second time in this campaign.
    if value is not None:
        boundaries.text(value, f"{what}, when it is given,")
    return value


def _claim_of(store, attempt_id):
    """THIS attempt's own committed claim, or None.

    Review [P1] in the frozen host: activation accepted any free-standing
    attempt beside any currently live assignment. A live assignment somewhere in
    the authority is not evidence that this attempt's accepted offer claimed it
    -- and without that link a foreign session could activate somebody else's
    attempt onto its own Work.

    EXACTLY ONE, and the count is asked for rather than assumed. The unique
    index makes two impossible going forward; this fails closed against a store
    written before it, because "which of these two is this attempt's claim" has
    no answer a manager may guess at.
    """
    from .offers import claimed_offers_for
    found = claimed_offers_for(store, attempt_id)
    if len(found) > 1:
        raise ContractRefusal(
            "integrity", "schema",
            f"attempt {name_value(attempt_id)} has {len(found)} claimed "
            f"offers; one attempt belongs to one offer, and choosing between "
            f"them by row order would be inventing an answer")
    return found[0] if found else None


def activate_assignment(store, port, *, attempt_id, expect):
    """Step 1: bind the attempt to its OWN claim, through its own session.

    Three separate things must agree before anything writable runs: the
    session's binding, this attempt's committed claim, and the authority's live
    assignment. ANY TWO AGREEING IS NOT ENOUGH -- that is exactly how a foreign
    session or a replayed activation gets in.
    """
    attempt = _require_attempt(store, attempt_id)
    expected = boundaries.document(expect, "the expected assignment",
                                   required=documents.ASSIGNMENT)
    boundaries.document(expected["work_ref"],
                        "the expected assignment's Work reference",
                        required=documents.WORK_REF)
    boundaries.text(expected["work_ref"]["authority_uuid"],
                    "the expected assignment's authority")
    boundaries.identity(expected["work_ref"]["work_id"],
                        "the expected assignment's Work")
    boundaries.text(expected["participant"],
                    "the expected assignment's participant")
    boundaries.generation(expected["generation"],
                          "the expected assignment's generation")
    if expected["participant"] != port.participant:
        raise ContractRefusal(
            "refused", "precondition",
            f"this session acts for {name_value(port.participant)} and the "
            f"activation names {name_value(expected['participant'])}; an "
            f"assignment is activated by the identity that holds it")
    claim = _claim_of(store, attempt_id)
    if claim is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} has no committed claim; a live "
            f"assignment elsewhere in the authority is not evidence that this "
            f"attempt's offer claimed it")
    claimed = documents.assignment(
        work_ref=documents.work_ref(authority_uuid=claim["authority_uuid"],
                                    work_id=claim["work_id"]),
        participant=claim["participant"],
        generation=claim["claim_generation"])
    if claimed != expected:
        raise ContractRefusal(
            "stale-assignment", "generation",
            f"attempt {name_value(attempt_id)} claimed "
            f"{_differing(claimed, expected)}")
    # W16823: THE CONTEXT COMES FROM THE CLAIMED OFFER, AND FROM NOWHERE ELSE.
    #
    # There is no operand for it on this function and there is deliberately not
    # going to be one. `expect` is the four-part fence and stays exactly that;
    # the principal, scope, role, grant and policy generation are what the
    # AUTHORITY answered when this offer's claim committed, read back off the
    # row this manager wrote from that answer. A caller -- or a worker reaching
    # a caller -- has no way to choose or widen any of them, because the
    # nearest thing to a hole is the offer row, and the port is the only writer
    # of these columns.
    context = {stored: claim[held] for stored, held in CONTEXT_COLUMNS}
    if any(value is None for value in context.values()):
        raise ContractRefusal(
            "integrity", "schema",
            f"attempt {name_value(attempt_id)} was claimed by an offer that "
            f"retains no authorization context; the claim's principal and "
            f"effective scope are what this activation fixes beside the fence, "
            f"and an attempt that cannot say which principal it runs for is "
            f"the conflation this manager was corrected for")
    signature = manager_signature("assignment.activate",
                                  {"attempt_id": attempt_id,
                                   "expect": expected,
                                   # AND THE CONTEXT, because it changes the
                                   # AUTHORIZATION MEANING of the act.
                                   # Without it, activating the same attempt
                                   # against the same fence under a different
                                   # principal would REPLAY the first
                                   # activation -- one act, two authorizations,
                                   # and the row keeping whichever arrived
                                   # first.
                                   "context": context})
    # THE JOURNAL ANSWERS FIRST, before anything is synthesized from current
    # state.
    #
    # Review [P1]: the already-fixed branch below returned an answer built from
    # the row, so the FIRST call committed `already_fixed=False` and a later
    # exact retry answered `already_fixed=True` -- while a contender that had
    # read before the commit replayed the journalled False. One act, two
    # answers, chosen by when the retry arrived. The manager's journal exists so
    # an exact retry reproduces the recorded bytes, and a branch that steps
    # around it is not a replay however reasonable its answer looks.
    #
    # A DIFFERENT `expect` still collides here rather than replaying, because
    # the signature carries it -- and it is reached only after the claim
    # comparison above, so a foreign activation is refused as a precondition
    # rather than as a collision.
    already = _fixed_assignment(attempt)
    # FIXED ONCE, and compared on ALL FOUR parts. Comparing Work and generation
    # alone let a later activation replay under another participant or
    # authority.
    #
    # DECIDED BEFORE THE JOURNAL IS ASKED, because this is a precondition about
    # the ATTEMPT rather than about this operation's identity: an activation
    # naming another assignment is refused with what actually differs, not with
    # an operation collision that says only that the operands changed.
    if already is not None and already != expected:
        raise ContractRefusal(
            "stale-assignment", "generation",
            f"attempt {name_value(attempt_id)} is fixed to a different "
            f"assignment: {_differing(already, expected)}")
    found, recorded = store.replay(f"assignment.activate:{attempt_id}",
                                   signature, kind="assignment.activate")
    if found:
        return recorded
    if already is not None:
        # NO JOURNAL ROW AND A FIXED ROW: this build did not write it, or it
        # was written under another identity. The assignment is reported as it
        # STANDS, which is the honest answer when there is no recorded act to
        # reproduce.
        return documents.assignment_activated(
            attempt_id=attempt_id, assignment=already, already_fixed=True)
    live = port.assignment_of(expected["work_ref"]["work_id"],
                              expected["work_ref"]["authority_uuid"])
    if live is None:
        raise ContractRefusal(
            "stale-assignment", "ended",
            f"{name_value(expected['work_ref']['work_id'])} holds no live "
            f"assignment; nothing writable may run against an assignment that "
            f"has ended")
    if live != expected:
        raise ContractRefusal(
            "stale-assignment", "generation",
            f"the live assignment carries {_differing(live, expected)}")
    def act(connection):
        changed = connection.execute(
            "UPDATE attempts SET work_id = ?, authority_uuid = ?, "
            "assignment_generation = ?, assignment_participant = ?, "
            # THE SAME UPDATE, because the table's CHECK is all-ten-or-none:
            # a fence fixed without its context could not be written at all.
            # Composed from `CONTEXT_COLUMNS`, which is `schema.CLAIM_CONTEXT`
            # read from this table's side -- so the offer's columns and this
            # table's cannot drift into two lists that agree until they do not.
            + ", ".join(f"{column} = ?" for column, _ in CONTEXT_COLUMNS)
            + " WHERE runtime_attempt_id = ? "
              "AND assignment_generation IS NULL",
            (expected["work_ref"]["work_id"],
             expected["work_ref"]["authority_uuid"], expected["generation"],
             expected["participant"])
            + tuple(context[column] for column, _ in CONTEXT_COLUMNS)
            + (attempt_id,)).rowcount
        if changed != 1:
            raise ContractRefusal(
                "refused", "precondition",
                f"attempt {name_value(attempt_id)} was activated by another "
                f"act")
        return documents.assignment_activated(
            attempt_id=attempt_id, assignment=expected, already_fixed=False)

    return store.transact(f"assignment.activate:{attempt_id}",
                          "assignment.activate", signature, act)


def _differing(found, expected):
    """Which PART of two assignments disagrees.

    "a dict and a dict" is a true sentence about two identities and tells a
    reader nothing. §4 says an identity is four parts, so a mismatch is reported
    as the parts that differ -- and my own first case for this was what found
    the useless message.
    """
    parts = []
    for member in ("authority_uuid", "work_id"):
        if found["work_ref"][member] != expected["work_ref"][member]:
            parts.append(f"{member} {name_value(found['work_ref'][member])} "
                         f"where this activation names "
                         f"{name_value(expected['work_ref'][member])}")
    for member in ("participant", "generation"):
        if found[member] != expected[member]:
            parts.append(f"{member} {name_value(found[member])} where this "
                         f"activation names {name_value(expected[member])}")
    return "; ".join(parts) if parts else "matches on every part"


def observe(store, *, attempt_id, axis, value, source=None):
    """One observation, DECIDED AND WRITTEN atomically.

    Review [P1] in the frozen host: this read the current value, checked it in
    the host language, and wrote unconditionally outside any transaction -- so a
    stale observer could overwrite a newer value between the two. The transition
    is decided INSIDE the write, against the exact value the update compares.

    It is also journalled by SOURCE IDENTITY. An exact duplicate -- same
    incarnation, same source sequence, same observed digest -- replays; a
    conflicting one refuses, which is what makes "the same observation again"
    answerable at all.
    """
    # THE TYPE IS ESTABLISHED BEFORE THE MEMBERSHIP QUESTION, in the same
    # expression. Review [P1]: `x in mapping` on a list RAISES rather than
    # answering, so an exact-POD list escaped both of these closed sets as a raw
    # `TypeError` while the inventory declared them owned. This is the same
    # defect the sealed refusal's pairing was corrected for one round ago, and
    # the same remedy: a check that assumes the type it is checking is not
    # owning the field.
    if type(axis) is not str or axis not in TRANSITIONS:
        raise ContractRefusal(
            "integrity", "schema",
            f"{name_value(axis)} is not one of the frozen runtime-attempt "
            f"axes")
    moves = TRANSITIONS[axis]
    if type(value) is not str or value not in moves:
        raise ContractRefusal(
            "integrity", "schema",
            f"{name_value(value)} is not a value of {axis}; the axes are "
            f"frozen by the runtime-attempt manifest")
    incarnation, source_seq = _source_identity(store, source)
    # A SAVEPOINT rather than a transaction, because `observe` is also called
    # from inside a journalled action -- a later slice records
    # `start-requested` within the runtime-start operation's own transaction,
    # and a nested BEGIN would refuse. A savepoint is the same all-or-nothing
    # boundary at either depth, and the name is DERIVED rather than
    # interpolated from caller text, because a savepoint name cannot be bound
    # as a parameter.
    mark = f"observe_{abs(hash((attempt_id, axis))) % 10 ** 12}"
    connection = store._connection
    connection.execute(f"SAVEPOINT {mark}")
    try:
        answer = _decide(store, attempt_id, axis, value, moves, incarnation,
                         source_seq, source)
    except BaseException as failure:
        try:
            connection.execute(f"ROLLBACK TO {mark}")
        except Exception:
            pass
        try:
            connection.execute(f"RELEASE {mark}")
        except Exception:
            pass
        if _is_contention(failure):
            # A LOCKED DATABASE is a fact about the file, and at THIS boundary
            # it means exactly one thing: another writer is deciding this
            # attempt, so this observation did not land and the value it would
            # have overwritten is somebody else's newer one. The conditional
            # UPDATE's row count says the same thing when it gets to run; when
            # it cannot run at all, the caller is entitled to the same answer
            # rather than to SQLite's vocabulary.
            raise ContractRefusal(
                "runtime-observation", "state-regression",
                f"{axis} is being decided by another writer; this observation "
                f"did not land ({name_value(str(failure))})") from None
        raise
    connection.execute(f"RELEASE {mark}")
    return answer


def _is_contention(failure):
    """Whether a storage failure is CONTENTION and nothing else.

    ONLY SQLite's own result code decides. The frozen host matched a substring
    of the free-form message, and a trigger raising `busy provider invariant`
    was consequently handed a database lock's meaning and retry policy -- the
    message is APPLICATION-CONTROLLED prose. A constraint, a trigger's abort, a
    disk or schema fault keeps its own identity, because giving one a portable
    meaning it does not have hands a caller the wrong retry policy with full
    confidence.

    The low byte is the primary code and the high bits are the extended reason,
    so a trigger abort's 1811 is compared as SQLITE_CONSTRAINT rather than as
    itself.
    """
    code = getattr(failure, "sqlite_errorcode", None)
    if type(code) is not int:
        return False
    return code & 0xFF in (_SQLITE_BUSY, _SQLITE_LOCKED)


_SQLITE_BUSY = 5
_SQLITE_LOCKED = 6


def _source_identity(store, source):
    """WHO reported this, under WHICH sequence.

    A manager-internal observation mints a fresh sequence at every call: there
    is no identity for anyone else to reuse, so there is nothing to replay and
    nothing to conflict with.
    """
    if source is None:
        return (store.incarnation, None)
    taken = boundaries.document(source, "an observation source",
                                required=("incarnation", "seq"))
    boundaries.text(taken["incarnation"], "an observation source's incarnation")
    if type(taken["seq"]) is not int or taken["seq"] < 0:
        raise ContractRefusal(
            "integrity", "schema",
            f"an observation source's sequence counts from zero; this is "
            f"{name_value(taken['seq'])}")
    return (taken["incarnation"], taken["seq"])


def _next_source_seq(store, attempt_id, incarnation):
    # NOTHING TO OWN, and saying so beats owning it. `COALESCE(MAX(x), 0) + 1`
    # over a STRICT INTEGER column is a whole number by construction: the column
    # cannot hold anything else, and the empty case is the COALESCE. I wrote a
    # `boundaries.count_of` here first and could not drive it -- the fourth
    # unreachable boundary this campaign has made me delete rather than leave
    # standing as decoration.
    return store._connection.execute(
        "SELECT COALESCE(MAX(source_seq), 0) + 1 AS next FROM observations "
        "WHERE runtime_attempt_id = ? AND incarnation = ?",
        (attempt_id, incarnation)).fetchone()["next"]


def _decide(store, attempt_id, axis, value, moves, incarnation, source_seq,
            source):
    attempt = _require_attempt(store, attempt_id)
    # THE DIGEST IS COMPUTED AFTER THE ATTEMPT IS OWNED. Canonicalization
    # refuses an unstorable id with its own diagnostic, so composing it first
    # answered "this is not a digestible document" to a caller whose actual
    # mistake was naming an attempt that cannot exist.
    observed = digest({"attempt_id": attempt_id, "axis": axis, "value": value})
    # THE DURABLE IDENTITY IS RESOLVED FIRST, before today's axis is consulted
    # at all.
    #
    # Review [P1] in the frozen host: the current-value shortcut and the
    # transition check ran ahead of it, so an EXACT old observation was refused
    # once the axis had advanced, while a DIFFERENT observation reusing the same
    # source identity slipped through whenever its axis already held the
    # requested value. Both invert the pinned rule: what a source identity
    # already said is a fact about THAT IDENTITY, and today's axis has no
    # bearing on it.
    if source_seq is None:
        source_seq = _next_source_seq(store, attempt_id, incarnation)
    prior = store._connection.execute(
        "SELECT observation_digest FROM observations WHERE "
        "runtime_attempt_id = ? AND incarnation = ? AND source_seq = ?",
        (attempt_id, incarnation, source_seq)).fetchone()
    if prior is not None:
        if boundaries.text(prior["observation_digest"],
                           "a recorded observation digest") != observed:
            raise ContractRefusal(
                "runtime-observation", "state-regression",
                f"incarnation {name_value(incarnation)} already reported a "
                f"different observation at source sequence {source_seq}")
        # An exact replay returns the recorded answer and changes nothing --
        # never a regression of whatever came after it.
        return documents.observation(attempt_id=attempt_id, axis=axis,
                                     value=value, changed=False, replayed=True)
    current = attempt[axis]
    # AN ACCEPTED OBSERVATION CONSUMES ITS SOURCE IDENTITY, whether or not it
    # moved an axis. An inert sourced observation that wrote no row left its
    # identity reusable, and a DIFFERENT observation could then commit under it
    # -- which makes the identity's meaning depend on where the axis already
    # was, and the whole point of the identity is that it does not.
    if current == value and source is None:
        return documents.observation(attempt_id=attempt_id, axis=axis,
                                     value=value, changed=False)
    if current != value:
        if value not in moves[current]:
            raise ContractRefusal(
                "runtime-observation", "state-regression",
                f"{axis} is {name_value(current)}; {name_value(value)} does "
                f"not follow it")
        changed = store._connection.execute(
            f"UPDATE attempts SET {axis} = ?, "
            f"observation_seq = observation_seq + 1, observed_at = ? "
            f"WHERE runtime_attempt_id = ? AND {axis} = ?",
            (value, store._now(), attempt_id, current)).rowcount
        if changed != 1:
            raise ContractRefusal(
                "runtime-observation", "state-regression",
                f"{axis} moved while this observation was being decided")
    # The same STRICT INTEGER guarantee, for the same reason.
    manager_seq = store._connection.execute(
        "SELECT COALESCE(MAX(manager_seq), 0) + 1 AS next FROM "
        "observations WHERE runtime_attempt_id = ?",
        (attempt_id,)).fetchone()["next"]
    store._connection.execute(
        "INSERT INTO observations (runtime_attempt_id, incarnation, "
        "source_seq, runtime_id, observation_digest, manager_seq, observed_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (attempt_id, incarnation, source_seq, attempt["runtime_id"], observed,
         manager_seq, store._now()))
    return documents.observation(attempt_id=attempt_id, axis=axis, value=value,
                                 changed=current != value,
                                 manager_seq=manager_seq)


# -- step 2: the runtime -----------------------------------------------------


def _runtime_labels(attempt):
    """The labels every runtime this manager starts must carry.

    ALL FOUR PARTS OF THE ASSIGNMENT. The frozen host omitted the participant,
    so two participants' runtimes on one Work and generation were
    indistinguishable by label -- and the whole reconciliation below decides by
    comparing labels.

    AND THE PRINCIPAL AND EFFECTIVE SCOPE THE CLAIM WAS AUTHORIZED FOR.
    W16793's finding: the participant is an operational ENDPOINT and this
    manager was treating it as every identity below the authority, so two
    endpoint addresses the authority maps to one principal produced two
    unrelated label sets -- and anything reading runtimes back saw two
    independent identities where the authority holds one. The principal is
    here because nothing else in the label set can express that, and the
    endpoint stays because the fence is what it is for.

    AND THE POLICY THE DELIVERY IS MADE UNDER. W6632 review [P1]: the resolved
    identity is image, profile, policy and adapter, and reconciliation has to
    be able to prove all four of a runtime it adopts. The engine reports the
    image itself; the policy digest exists nowhere but here.

    A CONSEQUENCE WORTH NAMING: `policy_digest` is nullable on the attempt row,
    so an attempt recorded without one can no longer start a runtime. That is
    the right answer rather than an accident -- a delivery whose policy this
    manager cannot name exactly is one no later reconciliation can describe --
    but it is a lifecycle rule this Job reached rather than one it owns, and it
    is refused HERE with a message that says so instead of surfacing as a
    digest complaint about `None` from two layers down.
    """
    if attempt["policy_digest"] is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt['runtime_attempt_id'])} records no "
            f"policy digest; a runtime is labelled with the policy its "
            f"delivery is made under, and reconciliation after a restart has "
            f"no other way to learn what this worker was started to obey")
    return documents.runtime_labels(
        runtime_attempt_id=attempt["runtime_attempt_id"],
        authority_uuid=attempt["authority_uuid"],
        work_id=attempt["work_id"],
        participant=attempt["assignment_participant"],
        generation=attempt["assignment_generation"],
        # W16823: BESIDE the fence, never instead of it. These come off the
        # same activation that fixed the four parts, so a runtime cannot carry
        # a principal from one claim and a generation from another.
        principal=attempt["assignment_principal"],
        effective_scope=attempt["assignment_scope"],
        profile_digest=attempt["profile_digest"],
        policy_digest=attempt["policy_digest"],
        adapter_digest=attempt["adapter_digest"])


def label_context(store, attempt_id):
    """The two label members an adapter cannot derive from the fence.

    W16823. PUBLIC because the isolation boundary is where it is needed: an
    adapter selects an attempt's runtimes by their whole label set, the set now
    names the principal and the effective scope, and an adapter holds no
    control store to read them from -- by design, because a runtime adapter
    that could read this manager's rows would be exactly the capability the
    topology exists to withhold.

    READ FROM THE ACTIVATED ROW and refused when the attempt is not activated.
    Composing a selector out of nulls would list every runtime that also has
    none, which is the failure a manager cannot see: an empty answer reads as
    "nothing is running".
    """
    attempt = _require_attempt(store, attempt_id)
    if attempt["assignment_principal"] is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} is not activated, so it has no "
            f"principal or effective scope; a runtime selector composed out of "
            f"absent labels selects whatever else is missing them")
    return {"principal": attempt["assignment_principal"],
            "effective_scope": attempt["assignment_scope"]}


def _start_returned_identity(operation_id):
    """The submitter's OWN fact: this start call has come back.

    W266336 stage 2 [P1], review 2026-09-25T18-36-24Z. Every other fact an ending
    consults about a start -- the attached identity, the axis, the adapter's
    listing, an absence observation -- can be produced by a DIFFERENT manager. So
    none of them says the submitting call cannot still act, and a second manager
    that cancels, reconciles and ends an attempt while the first is still inside
    `adapter.start` released the lane on exactly that confusion.

    This identity is derived from the start operation and written ONLY by
    `request_runtime_start`, after its adapter call returns -- on the success,
    refusal and fault paths alike. That function refuses any caller whose
    execution axis is not `not-started`, so no second manager can be inside it:
    the record is the submitter's alone.

    WHAT IT DOES NOT SAY, because review 2026-09-25T18-48-10Z is right to insist
    on it: a local return is NOT proof that a real engine finished anything. This
    marker means only that the manager's own submitting call is no longer in
    flight, which is exactly the fact the release gate was missing. Runtime
    accounting and absence remain separate conditions, and the gate requires them
    too.
    """
    return operation_id + ":returned"


def _record_start_returned(store, attempt_id, operation_id):
    """Commit that the submitting call has returned from the external start.

    One short pure transaction, reusing the declared `runtime.start-requested`
    shape -- whose members are exactly this attempt and this operation -- so no
    new document kind is introduced for a fact this small. Written on the success,
    refusal and fault paths alike, because in all three the call has come back.
    """
    operands = {"attempt_id": attempt_id, "operation_id": operation_id}
    return store.transact(
        _start_returned_identity(operation_id), "runtime.start-requested",
        manager_signature("runtime.start-requested", operands),
        lambda _connection: documents.runtime_start_requested(**operands))


def start_submission_returned(store, attempt):
    """Has this attempt's start submission come back to its submitter?

    Answers True when no start was ever requested, because an attempt that never
    submitted has nothing outstanding. Otherwise it is the submitter's own record
    or nothing.
    """
    if attempt["execution_runtime"] == "not-started":
        return True
    operation_id = _start_operation_id(attempt)
    operands = {"attempt_id": attempt["runtime_attempt_id"],
                "operation_id": operation_id}
    found, _record = store.replay(
        _start_returned_identity(operation_id),
        manager_signature("runtime.start-requested", operands),
        kind="runtime.start-requested")
    return found


def _start_operation_id(attempt):
    """The ONE fixed start operation for an attempt.

    DERIVED, so a restart and the adapter can both name the act this manager
    performed without having watched it.
    """
    return "runtime.start:" + digest({
        "attempt_id": attempt["runtime_attempt_id"],
        "assignment": _fixed_assignment(attempt),
        "profile_digest": attempt["profile_digest"],
    })[len("sha256:"):]


def start_failure_operation_id(attempt):
    """The ONE identity a failed start is journalled under.

    PUBLIC because W32648's cleanup crossing is authorized by that record and
    has to name the identity it was written under. Recomputing the derivation
    at the reader would be two spellings of one identity, and the first time
    they disagreed only one would be the row that exists.

    STABLE FOR THE ONE START ACT -- the attempt, its fixed assignment and the
    start operation this followed, and nothing that can change.

    RE-REVIEW [P0]: the first cut hashed the attached runtime and the typed
    failure into the id as well, and that inverted the guarantee it claimed.
    `store.transact` can compare a changed signature only after the caller
    selects the SAME id, so folding the changeable facts into the id meant a
    different runtime or a different failure chose a different row and never
    reached the collision guard at all.  Worse, the case I wrote asserted the
    two rows -- durable evidence of the opposite contract.

    The changeable facts live in the SIGNATURE instead, where a difference is
    what the journal is built to refuse.  So an exact repetition replays, and
    any changed fact arrives at this same id with another signature and fails
    closed with the first record intact.
    """
    return "runtime.start-failed:" + digest({
        "attempt_id": attempt["runtime_attempt_id"],
        "assignment": _fixed_assignment(attempt),
        "start_operation_id": _start_operation_id(attempt),
    })[len("sha256:"):]


def _plan_agrees(adapter, attempt_id, inputs):
    """An adapter's DECLARED mount plan, held to the root this manager proved.

    A plan is read only where one is declared. `mounts` is an attribute of the
    OCI adapter's assignment-scoped construction rather than a method of the
    seam, so an adapter that has none is not a mount planner and there is
    nothing here to compare -- and requiring the attribute would make every
    narrow adapter declare a plan it does not have. That is why the adapter's
    own refusal is the boundary and this one is the earlier moment: this saves
    a journalled operation, and cannot be the thing that makes the manager
    safe.
    """
    plan = getattr(adapter, "mounts", None)
    if plan is None:
        return
    # THE ADAPTER'S OWN SPELLING RULES, CALLED rather than reimplemented.
    #
    # W19784 third review [P1]: this normalized the target and resolved the
    # source before comparing them, so `/else/../input` arrived here already
    # collapsed to `/input` and `<inputs>/../inputs` already collapsed to the
    # proved source. Both were accepted, the start was journalled, the adapter
    # was invoked -- and only then did the adapter refuse them, correctly,
    # leaving this manager an operation to settle for a plan that could never
    # have been mounted.
    #
    # A guard written as a paraphrase of another guard agrees with it until it
    # doesn't, and the difference shows up exactly where it costs most. These
    # are `oci.canonical_target` and `oci.canonical_source` themselves, so the
    # earlier moment and the boundary cannot drift apart.
    landing = []
    for mount in plan:
        one = boundaries.document(mount, "a declared runtime mount",
                                  required=("source", "target", "writable"))
        if oci.canonical_target(one["target"],
                                "a declared mount target") == oci.INPUT_TARGET:
            landing.append(one)
    if inputs is None:
        if landing:
            raise ContractRefusal(
                "policy", "denied",
                f"the adapter for attempt {name_value(attempt_id)} mounts "
                f"{name_value(oci.INPUT_TARGET)} and no input root was "
                f"authorized; a worker reads its assignment from that path")
        return
    proved = oci.canonical_source(inputs, "an authorized input root")
    if len(landing) != 1 \
            or oci.canonical_source(landing[0]["source"],
                                    "a declared mount source") != proved \
            or landing[0]["writable"] is not False:
        raise ContractRefusal(
            "policy", "denied",
            f"the adapter for attempt {name_value(attempt_id)} does not mount "
            f"the authorized input root {name_value(proved)} read-only at "
            f"{name_value(oci.INPUT_TARGET)}; the root that was proved is the "
            f"root that is mounted")


def authorize_input_root(store, *, attempt_id, inputs):
    """Prove the composed `/input/` root belongs to THIS attempt, before the
    runtime that will mount it is started.

    W19784 review [P0], 2026-08-27. `workspaces.compose_input_root` writes the
    root and now holds the pair to a manager-owned assignment and attempt --
    but nothing in the LAUNCH path proved that the root a runtime is about to
    mount is the one that was composed for it. A root composed correctly for
    attempt 1 and then started under attempt 2's labels would have been caught
    only at the freeze, after the agent had run.

    This reads the two documents back OFF DISK rather than trusting a value
    passed down from the composition, because what the runtime mounts is the
    disk. Three manager-owned facts decide it, and each is a different way to
    be wrong:

      the ASSIGNMENT this attempt activated -- all four parts, never a subset;
      the RUNTIME ATTEMPT, so one attempt's root cannot be started under
      another's labels; and
      the INPUT DIGEST the attempt was recorded with, which is the manager's
      own record of what this attempt was offered and claimed against.

    A root this manager cannot read is a refusal rather than a start: the
    alternative is exposing a directory whose contents nothing has established.
    """
    attempt = _require_attempt(store, attempt_id)
    expected = _fixed_assignment(attempt)
    if expected is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} is not activated; there is no "
            f"live assignment to hold an input root against")
    given, delivered = workspaces.read_input_root(inputs)
    if delivered["assignment_ref"] != expected:
        raise ContractRefusal(
            "stale-assignment", "generation",
            f"the input root at {name_value(inputs)} names "
            f"{name_value(delivered['assignment_ref'])} and attempt "
            f"{name_value(attempt_id)} activated {name_value(expected)}")
    if delivered["runtime_attempt_id"] != attempt["runtime_attempt_id"]:
        raise ContractRefusal(
            "runtime-observation", "identity-mismatch",
            f"the input root at {name_value(inputs)} was composed for runtime "
            f"attempt {name_value(delivered['runtime_attempt_id'])} and this "
            f"start is {name_value(attempt['runtime_attempt_id'])}")
    # THE ATTEMPT'S OWN RECORD OF WHAT IT WAS CLAIMED AGAINST. Nullable on the
    # row, and an attempt that records none cannot have this proved -- which is
    # refused here rather than skipped, because "no recorded input" and "the
    # recorded input agrees" are not the same answer.
    if attempt["input_digest"] is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} records no input digest; a "
            f"root this manager cannot tie to what the attempt was claimed "
            f"against is one it will not expose")
    if given["manifest_digest"] != attempt["input_digest"]:
        raise ContractRefusal(
            "integrity", "digest",
            f"the input root at {name_value(inputs)} carries an input "
            f"manifest this attempt was not claimed against")
    return given, delivered


def _no_preparation_ending(store, attempt_id):
    from .integration_retirement import _refusal, _remediation_exits, intent_id, remediation
    if store.operation_record(intent_id(attempt_id)) is not None:
        raise _refusal("refused", "already-terminal", "integration attempt retirement forbids another start" + remediation(attempt_id), _remediation_exits(attempt_id))
    if attempt_preparation_failure_of(store, attempt_id) is not None:
        raise ContractRefusal("refused", "already-terminal", "attempt preparation already ended; runtime start is forbidden")


def request_runtime_start(store, adapter, *, attempt_id, inputs=None,
                          deadline_policy=None, govern=None, settle=None, serialize=None):
    """Commit a signed start operation, THEN call the adapter with it.

    Review [P1] in the frozen host: an axis label is not an effectively-once
    act. A journalled operation is what a restart replays and what the adapter
    can be asked about; a state column records only that somebody once intended
    to start. The adapter receives the operation identity so both sides settle
    the same act rather than two acts that happen to be adjacent.

    05L-D (owner ruling 2026-12-17): `settle` IS THE CALLER'S OWN SETTLEMENT OF
    THE START, and only an integration launch passes one. Its container is
    asked about by its journalled NAME (`tools/integration_worker`), so this
    function then journals the start, calls the adapter, records that the call
    returned and hands the adapter's failure (or None) to `settle`. Nothing is
    listed by labels and no axis is written here for such a start. Every other
    caller passes none and is unchanged.
    """
    boundaries.capability(getattr(adapter, "start", None),
                          "the runtime adapter's start")
    from . import mount_reservations
    policy = mount_reservations.policy(store)
    if policy is not None and (getattr(adapter, "writer_trust", None) != policy["path"] or getattr(adapter, "control_store", None) is not store):
        raise ContractRefusal("refused", "precondition", "runtime launch must use the instance writer-trust owner")
    # W275774: THE GOVERNED START. `govern` is the resource-token authority this
    # deployment wants this start serialized against; passing none leaves the
    # historical ungoverned start exactly as it was, because an assignment no
    # token governs has nothing to reserve and nothing to bind.
    if govern is not None:
        boundaries.capability(getattr(govern, "reserve", None),
                              "a resource-token reservation")
    if settle is not None:
        # 05L-D round 2 (item 10): called only after the start is journalled, so typed here, before anything is.
        boundaries.capability(settle, "an integration start's settlement")
    attempt = _require_attempt(store, attempt_id)
    if attempt["assignment_generation"] is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} is not activated; the "
            f"assignment manifest is fixed before the first writable adapter "
            f"call")
    _no_preparation_ending(store, attempt_id)
    # W32577: validate an existing immutable selection before the mutable-axis
    # refusal, including retries that omit an earlier selected deadline.
    from . import deadlines
    deadlines._selection(store, attempt, deadline_policy)
    if attempt["execution_runtime"] != "not-started":
        raise ContractRefusal(
            "refused", "already-terminal",
            f"attempt {name_value(attempt_id)} execution is "
            f"{name_value(attempt['execution_runtime'])}")
    # W32649: AND NO PREDECESSOR HOLDS THIS WORK'S LANE.
    #
    # ASKED HERE, BEFORE ANYTHING DURABLE HAPPENS. Authorizing an input root is
    # a journalled act, and a successor that cannot start must not perform one
    # -- "refuse a successor before reaching the engine" is the boundary, and
    # the honest reading of it is before writing anything at all.
    #
    # THIS READ IS NOT THE DECISION, which is why it is not the only check. It
    # proves only its own instant; a predecessor could settle, or another
    # successor could take the lane, between here and the transaction. The
    # authoritative answer is the `INSERT` inside `act` below, where the lane's
    # primary key decides the race with no window. This one exists so the
    # ordinary case refuses early and cheaply, and the two disagreeing is not
    # possible in a direction that matters: the transaction can only be
    # stricter.
    reference = lanes.lane_reference(attempt)
    lanes._no_predecessor_holds(store._connection, reference, attempt_id)
    # AND THE ADAPTER'S OWN PLAN AGREES, BEFORE ANYTHING IS JOURNALLED.
    #
    # W19784 second review [P0]. Carrying the authenticated source across the
    # seam makes the adapter refuse a plan that does not name it -- but that
    # refusal arrives INSIDE the adapter, after this manager has already
    # committed a start operation it now has to settle. An adapter that
    # declares its mount plan is one this manager can hold to the root it just
    # proved, and refusing here means no operation was journalled and there is
    # nothing to reconcile.
    #
    # BOTH, rather than either. This check cannot be the only one: an adapter
    # reached by any other path, or one whose plan is not declarable, still has
    # to fail closed on its own. And the adapter's check cannot be the only one
    # either, for the journalling reason above. They answer at two different
    # moments and neither subsumes the other.
    _plan_agrees(adapter, attempt_id, inputs)

    # THE ROOT IS AUTHORIZED BEFORE THE OPERATION IS JOURNALLED.
    #
    # W19784 review [P0]: nothing in the launch path proved that the root a
    # runtime is about to mount is the one composed for this attempt.
    #
    # THE REQUIREMENT IS DERIVED, NOT OPTIONAL, and the distinction is the
    # whole design. `inputs=None` is not "skip the check": it is only
    # reachable when the attempt records NO input digest, which means this
    # manager has nothing an input root could be bound to and therefore no
    # root to expose. Every real delivery is offered and claimed against an
    # input manifest, so every real delivery records that digest -- and from
    # that moment a start without an authorized root is refused.
    #
    # An optional operand would have been the hole: a caller that could pass
    # nothing would start a runtime over a directory nothing established. A
    # derived one cannot be omitted by the callers that matter.
    if attempt["input_digest"] is not None or inputs is not None:
        if inputs is None:
            raise ContractRefusal(
                "refused", "precondition",
                f"attempt {name_value(attempt_id)} was claimed against an "
                f"input manifest and no input root was named; a runtime is "
                f"not started over a directory this manager has not held "
                f"against its own assignment")
        authorize_input_root(store, attempt_id=attempt_id, inputs=inputs)
    deadlines._pin_start(store, attempt, deadline_policy)
    labels = _runtime_labels(attempt)
    operation_id = _start_operation_id(attempt)
    signature = manager_signature("runtime.start",
                                  {"attempt_id": attempt_id, "labels": labels,
                                   "operation_id": operation_id})

    # W266329 stage 1 [P1], review 2026-09-25T14-12-41Z: WHICH CALLER RESERVED.
    #
    # The preliminary `not-started` read above proves only its own instant, just
    # as the lane read does -- but unlike the lane, the mutable axis had no
    # authoritative counterpart inside `act`. A caller suspended after that read
    # while another manager reserved and started the same attempt resumed here,
    # REPLAYED this identity, and went on to call the adapter: a second external
    # crossing after the reservation was already committed.
    #
    # `transact` runs this callback ONLY when it commits the act; a replay
    # answers from the journal without entering it. So the callback itself is
    # where a caller learns it is the owner, decided inside the write lock with
    # no window, and the flag costs nothing.
    reserved = []

    def act(connection):
        reserved.append(True)
        _no_preparation_ending(store, attempt_id)
        deadlines._start_allowed(store, _require_attempt(store, attempt_id), deadline_policy)
        # W32649: THE LANE IS TAKEN IN THE SAME WRITE THAT MAKES THE START
        # ELIGIBLE, and before the adapter is called at all.
        #
        # "Before the first writable runtime start, atomically with the manager
        # fact that makes the start eligible" is the boundary, and this
        # transaction IS that fact: it is what a restart reads to decide a
        # start was requested. Taking the lane anywhere else would leave a
        # window in which the journal says a start is under way and the lane
        # says nobody is executing, and a successor arriving in that window is
        # the overlap the lane exists to prevent.
        #
        # THE PREDECESSOR CHECK RIDES WITH IT, inside `occupy_lane`, so a
        # successor is refused HERE -- before the engine, before any delivery
        # -- rather than after something has been created.
        lanes._occupy_lane(connection, store._now(), attempt_id=attempt_id,
                          reference=reference,
                          reason=f"execution requested under "
                                 f"{operation_id}")
        observe(store, attempt_id=attempt_id, axis="execution_runtime",
                value="start-requested")
        return documents.runtime_start_requested(attempt_id=attempt_id,
                                                 operation_id=operation_id)

    # Job 05K (review r3 F4): `serialize` is a context this attempt's
    # `start-requested` transition commits INSIDE. The composition passes the
    # per-Job provider HOME's own lock, under which a session transcript is
    # carried into that HOME only while this axis still reads `not-started`:
    # a carry in flight therefore finishes before the transition commits, and
    # one that begins afterwards reads `start-requested` and places nothing.
    if serialize is not None:
        boundaries.capability(serialize, "a start serialization context")
        with serialize():
            store.transact(operation_id, "runtime.start", signature, act)
    else:
        store.transact(operation_id, "runtime.start", signature, act)
    if not reserved:
        # A REPLAYING OR LOSING CALLER DOES NOT LAUNCH. Somebody else's act is
        # what this identity answers, so there is nothing here to start -- and
        # asking the adapter to start again would be the duplicate this whole
        # ordering exists to prevent. RECONCILE INSTEAD, which is what the
        # resumed caller does: decide what exists by identity and full labels
        # rather than assume this call's own intent was carried out.
        return reconcile_runtime(store, adapter, attempt_id=attempt_id) if settle is None else settle(None)
    if settle is not None and govern is None:
        # 05L-D: THE CALLER SETTLES. The call's return is recorded whatever it
        # answered, exactly as below, and the answer is the settlement's.
        failed = None
        try:
            adapter.start({"labels": labels, "operation_id": operation_id, "input_root": inputs})
        except Exception as failure:                           # noqa: BLE001
            failed = failure
        _record_start_returned(store, attempt_id, operation_id)
        return settle(failed)
    # AND ONLY THEN THE ADAPTER. A crash between the two boundaries is
    # answerable because the journal row exists; a crash before it leaves
    # nothing to answer for.
    # THE AUTHENTICATED SOURCE CROSSES THE SEAM. W19784 second review [P0]:
    # this manager proved one directory and then called an adapter whose mount
    # plan is independent of it, so the authorization and the mount were two
    # operations. The adapter requires this exact source, read-only, at the
    # worker's fixed `/input` -- and refuses a `/input` bind at all when there
    # is none to require.
    # W26291: NO LAUNCH OPERAND HERE, and the absence is the design.
    #
    # W6636's composition found the adapter delivered nothing the reference
    # worker needed, so an adapter-started worker could not run at all. The
    # first correction added an `environment` operand to THIS function and
    # carried four `BATON_WORKER_*` values through it; the dossier superseded
    # that before acceptance, and the replacement is not the same value in a
    # different wrapper.
    #
    # The launch document is a materialized, §13-walked, frozen file and the
    # thing that travels is the CAPABILITY to mount it. That is not data, so it
    # does not belong in a start request -- `boundaries.document` takes exact
    # built-in documents and refuses anything carrying behaviour, and reducing
    # a delivery to something that fits would make it a path, which is the
    # caller-selected locator the fixed target exists to remove. It is held on
    # the adapter at construction, exactly as the credential delivery is and
    # for the same reason: an attempt-scoped, manager-owned, non-assignment
    # mount whose two acts are exposing it at a fixed path and tearing it down.
    # W275774 TOK-1/TOK-4: RESERVE BEFORE LAUNCH, THEN BIND BEFORE EFFECTS.
    #
    # The reservation happens HERE, after the start operation is journalled and
    # before the adapter is called, so the launch the token names IS the journalled
    # start rather than a second act adjacent to it. The binding and the activation
    # admission travel INTO the adapter, which withholds the engine's `start` until
    # both have answered -- see `oci.OciAdapter.start`.
    #
    # ONE EXTERNAL CROSSING, which is the property review 15:28:31Z asked the caller
    # to demonstrate. A retry of this same operation replays its own reservation and
    # its own admission instead of allocating a second generation, so a repeated call
    # reconciles onto the crossing already attempted rather than making another.
    reservation = None
    if govern is not None:
        # W275774 review 15:39:57Z [P1]: A REFUSED RESERVATION IS A NON-SUBMISSION,
        # AND IT MUST BE ACCOUNTED FOR LIKE EVERY OTHER PRE-ENGINE FAILURE.
        #
        # The probe found this exactly: the reservation sits AFTER the start and lane
        # commit, so a conflicting reservation left the attempt recorded as
        # start-requested with the adapter never called and nothing to reconcile --
        # a start nobody submitted and nobody accounted for.
        #
        # So it takes the SAME settlement boundary the adapter's own refusal takes:
        # the start operation is recorded as returned and the failure is settled
        # through `_start_failed`. NOTHING CROSSED, which is the one thing that
        # makes this safe to report as a failed start rather than an unknown one --
        # no container was created, because the engine was never reached.
        #
        # AND `submitted=False` SAYS SO DURABLY. Review 2026-09-26T19-13-42Z
        # found the gap this leaves otherwise: the settlement asked the adapter,
        # got an empty listing, and recorded `uncertain` -- the value reserved
        # for a state this manager cannot establish -- for an attempt whose
        # start provably never crossed. Ordinary contention then produced an
        # attempt no ending could act on. The flag narrows only the branch that
        # had nothing left to ask; every discovery the adapter can answer is
        # unchanged, including finding another manager's runtime for these
        # labels.
        try:
            reservation = govern.reserve(store, attempt, operation=operation_id)
        except ContractRefusal as refusal:
            _record_start_returned(store, attempt_id, operation_id)
            raise _start_failed(store, adapter, attempt_id, refusal,
                                submitted=False,
                                operation=operation_id) from None
    try:
        started = _started(adapter.start({"labels": labels,
                                          "operation_id": operation_id,
                                          "input_root": inputs},
                                         **({} if reservation is None
                                            else {"bind": reservation.bind})))
    except ContractRefusal as refusal:
        _record_start_returned(store, attempt_id, operation_id)
        raise _start_failed(store, adapter, attempt_id, refusal) from None
    except Exception as fault:                             # noqa: BLE001
        # RE-REVIEW [P0]: A FAULT IS A FAILED START TOO, and it takes THE SAME
        # SETTLEMENT BOUNDARY as a refusal.
        #
        # The first correction called `_settle_unknown_start` directly here,
        # which never asks the adapter anything -- so a driver that created a
        # runtime and then raised left that runtime unnamed and outside the
        # ordinary destroy crossing, even though `list` and `observe` would
        # have found and identified it immediately. A fault says LESS about
        # the start result than a typed refusal; it does not make exact
        # reconciliation less necessary, it makes it more.
        #
        # THE FAULT ITSELF IS RE-RAISED UNCHANGED. This manager has no account
        # of what it was, and wrapping it would replace the thing that went
        # wrong with this manager's guess about it.
        #
        # AND THE SUBMISSION HAS RETURNED HERE TOO, which review
        # 2026-09-25T18-48-10Z caught me claiming without doing. The marker was
        # written on the success and refusal paths only, so a FAULT left no
        # record that the submitting call had come back -- and the release gate,
        # correctly refusing without it, then blocked the cleanup forever even
        # after the exact runtime was known. Recorded BEFORE the settlement, so
        # the marker survives a settlement that raises in its turn.
        _record_start_returned(store, attempt_id, operation_id)
        # RECORDED THROUGH THE SAME BOUNDARY, with the fault preserved as a
        # fault rather than dressed as a refusal it never was.
        _settled_and_recorded(store, adapter, attempt_id,
                              _fault_failure(fault))
        raise
    # W275774: THE ACTIVATION IS SETTLED ONLY ON A CONCLUSIVE OUTCOME.
    #
    # Reached only when the adapter ANSWERED, which means the engine activated the
    # container the token was bound to; that is conclusive and is recorded as such.
    # Review 15:14:13Z is why there is no `started=False` on the failure paths above:
    # a refusal or a fault can follow a REAL activation, so those outcomes are
    # UNKNOWN and are left unsettled, which keeps the resource held rather than
    # freeing it on a guess.
    if reservation is not None and started["runtime_id"]:
        reservation.settle(started["runtime_id"])
    _record_start_returned(store, attempt_id, operation_id)
    return reconcile_runtime(store, adapter, attempt_id=attempt_id,
                             minted=started["runtime_id"],
                             minted_labels=started["labels"])


def _preparation_failure_operation_id(attempt):
    """The ONE identity a failed preparation is journalled under.

    PRIVATE, unlike `start_failure_operation_id`. That one is public because
    W32648's cleanup crossing is AUTHORIZED by the record it names and has to
    say which identity it was written under; this record authorizes nothing,
    so nothing outside this module needs to compose its name.

    STABLE FOR THE ONE ATTEMPT -- the attempt and its fixed assignment, and
    nothing that can change. The changeable facts ride the SIGNATURE, which is
    W32648's correction applied here rather than rediscovered: folding them
    into the id would mean a different failure selected a different row and
    never reached the collision guard at all.
    """
    return "runtime.preparation-failed:" + digest({
        "attempt_id": attempt["runtime_attempt_id"],
        "assignment": _fixed_assignment(attempt),
    })[len("sha256:"):]


def refuse_runtime_preparation(store, *, attempt_id, refusal, adapter=None):
    """Record that a post-claim preparation could not be completed.

    W76207. A deployment composes an assignment's workspace, input root,
    manifests, credential delivery and launch delivery AFTER the claim commits
    and BEFORE any adapter exists, and continues that composition on every
    later tick until a runtime is observable. Nothing could record a refusal
    from that work: `request_runtime_start` reaches the durable failed-start
    record through the adapter, so it authorizes the input root first, and the
    boundaries that fail are the ones that would have produced that root. The
    stage stayed claimed with no canonical failure and the control plane asked
    again on every tick, forever.

    WHAT THIS RECORD MEANS, stated exactly once and here. Re-review
    2026-09-03T19:24:19Z [P1] found an earlier version of this text claiming
    the record proves no start act ever happened -- which the post-start
    continuation path then contradicted by writing it after a preceding
    process had started a runtime. It is the DEPLOYMENT'S ending: this
    composition could not carry this attempt any further. It is not an account
    of whether a start act occurred, not an account of what exists on the
    engine, and NOT cleanup authority. What a reader may conclude from it is
    that no further launch will be attempted; `execution_runtime` and
    `runtime_id` say what the axes held when it was written, and
    `runtime.start-failed` remains the only account of a start act and the only
    authority `intake` removes a container on.

    ASK, THEN COMMIT ONCE, when a caller supplies an adapter. The engine is
    asked before anything is written and its answer is committed WITH this
    record, in one transaction. Re-review 2026-09-03T21:24:16Z [P1] supersedes
    the earlier "reconcile, then record" rule and the second-chance argument
    that justified it: BOTH orderings of two separate durable acts lose this
    ending across a process death, because either act on its own moves the
    stage out of `claimed` and the control plane calls this deployment for
    claimed stages alone. `_record_preparation_failure` owns the whole of that
    reasoning. What survives unchanged is WHY the identification comes first at
    all -- the record NAMES the runtime, so an ending written without it would
    durably say `None` about a runtime that exists.

    THE IDENTIFICATION NEVER TAKES THE ENDING WITH IT. Asking runs while a
    failure is already on its way out, so a refusal or fault from the engine is
    appended to the account rather than raised, and the attachment it implies
    is contained within the act: an ending nobody could write because the
    engine was unreachable is the retry loop this record exists to stop.

    WHAT IS STILL NOT DONE. No start operation is journalled, no lane is
    occupied, and nothing is destroyed.

    THE ORIGINAL REFUSAL IS RAISED, with its closed pair AND its durability
    unchanged and only its message grown -- bounded, because a maximum-width
    refusal plus settlement prose is a message no refusal may carry.
    """
    boundaries.identity(attempt_id, "a runtime attempt id")
    if type(refusal) is not ContractRefusal:
        raise ContractRefusal(
            "integrity", "schema",
            f"a refused preparation carries this manager's own closed "
            f"refusal; this is {type_name_of(refusal)}")
    attempt = _require_attempt(store, attempt_id)
    if attempt["assignment_generation"] is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} is not activated; a failed "
            f"preparation is recorded against the assignment activation "
            f"fixed, and an attempt with none has nothing to have prepared")
    # THE ONE ENDING THIS DEFERS TO. Re-review [P1] replaced an axis guard with
    # this: which axis value an attempt holds is not what says whether it has
    # an account already, and the reconciliation this operation now performs
    # moves that axis itself. A start act that failed has its OWN record, and
    # it is the one an operator and `intake` both read -- so a preparation
    # ending written over it would be a second account of one act.
    #
    # THIS READ IS NOT THE DECISION, and re-review 2026-09-03T22:00:26Z [P1]
    # is why it says so now. The engine is asked between here and the ending's
    # transaction, and a start failure committed in that interval passed this
    # check and was then followed by a preparation record -- both accounts
    # committed, which is exactly what this guard exists to prevent. The
    # authoritative answer is asked again INSIDE that transaction, where there
    # is no interval; this one exists so the ordinary case refuses early, with
    # the closed pair a caller already reads, before anything is asked of the
    # engine at all. The two can only disagree in the direction that is
    # stricter later, which is the shape `request_runtime_start` uses for the
    # lane.
    if attempt_start_failure_of(store, attempt_id) is not None:
        raise ContractRefusal(
            "refused", "already-terminal",
            f"attempt {name_value(attempt_id)} holds this manager's own "
            f"failed-start record; that account of the act it followed stands, "
            f"and a preparation ending is not written over it")
    plan, asked = _identification(store, adapter, attempt_id)
    ended = ContractRefusal(
        refusal.category, refusal.code,
        _grown(refusal.message,
               asked + _record_preparation_failure(store, attempt_id,
                                                   _refusal_failure(refusal),
                                                   plan)),
        durable=refusal.durable)
    # 05R round 5 (item 9, G3a): AND ITS REMEDY IS NOT LOST EITHER. A refusal
    # that carries structured exits (`[{label, command, text}]`: a
    # temp-space delivery's `none`, a pool setting's `fix` argv) is recorded
    # with them (`_refusal_failure`) and re-raised with them, so the report of
    # this ending carries the remedy as the structure its boundary raised.
    # THEY ARE READ BACK FROM THE RECORD THAT STANDS, which is what makes a
    # replay say what the first pass said: a caller asked again over this
    # ending reads the same member (`failure.exits` of
    # `attempt_preparation_failure_of`). Only where no record holds any -- it
    # could not be written, or it predates this member -- are they the
    # refusal's own.
    exits = _standing_exits(store, attempt_id) or _carried_exits(refusal)
    if exits:
        attach(ended, exits)
    raise ended


def _carried_exits(refusal):
    """05R round 5: a refusal's structured exits as a record can hold them,
    or None.

    CARRIED, NOT INTERPRETED. The exits are the remedy the raising boundary
    built (`[{label, command, text}]`, `command` the argv), and this manager restates them
    whole: it reads no member of one and decides nothing from one, so it
    keeps only what makes a value recordable at all -- a non-empty list of
    documents, plain JSON, bounded, and sayable under §13 for the reason
    `_sayable` holds a message to it. Anything else is not recorded as a
    remedy, and the sentence in the refusal's message is then its whole
    surviving account. What is answered is a copy."""
    exits = getattr(refusal, "exits", None)
    if type(exits) is not list or not exits or any(type(one) is not dict for one in exits):
        return None
    try:
        said = json.dumps(exits, sort_keys=True, allow_nan=False)
        check_no_durable_secret(said, what="a refused preparation's remedy")
    except (TypeError, ValueError, ContractRefusal):
        return None
    return json.loads(said) if len(said) <= _MAX_EXITS else None


# A complete command is one bounded line (`temp_space._MAX_COMMAND`) carried
# as its words and as its shell line, beside a sentence.
_MAX_EXITS = 32768


def _standing_exits(store, attempt_id):
    """05R round 5: the exits this attempt's standing preparation ending
    holds, or None (no record, an unreadable one, or one with none)."""
    try:
        record = attempt_preparation_failure_of(store, attempt_id)
    except ContractRefusal:
        return None
    exits = None if record is None else record["failure"].get("exits")
    return [dict(one) for one in exits] if type(exits) is list and exits else None


def _identification(store, adapter, attempt_id):
    """Ask the engine which runtime is this attempt's -- and nothing durable.

    Answers the plan the ending will COMMIT WITH ITSELF, plus a string the
    caller appends. The attachment is not made here, and re-review
    2026-09-03T21:24:16Z [P1] is exactly why: see `_record_preparation_failure`
    for what an attachment made on its own could lose.

    NEVER RAISES: this runs while a failure is already on its way out, and an
    identification that threw would replace the ending with the attempt to make
    one. A plan nobody could compose is simply no plan, and the ending is
    written without one.
    """
    if adapter is None:
        return None, ""
    try:
        plan = _identify(store, adapter, attempt_id)
    except ContractRefusal as second:
        return None, (f"; and the exact runtime could not be identified "
                      f"afterwards: {second.message}")
    except Exception as failure:                           # noqa: BLE001
        return None, (f"; and identifying the exact runtime afterwards raised "
                      f"{type(failure).__name__}")
    return plan, _named(_identified_as(plan))


def _identified_as(plan):
    """WHICH RUNTIME, when the engine named one, and what it decided when not.

    The first cut reported the decision word for every plan, so the ordinary
    answer -- the one an operator is reading this message to get -- said
    `attached` and never which container that was.
    """
    if plan["decision"] == "attached":
        return plan["runtime_id"]
    return plan["decision"]


def _named(identified):
    """The account of what was identified, held to §13 BEFORE it is raised.

    Naming the runtime rather than the decision word puts an ADAPTER-SUPPLIED
    value into a refusal message, and `ContractRefusal` refuses to be
    constructed around a value the secret registry holds live. An account that
    could not be said would replace this manager's ending with an assertion at
    the raising site, which is `_sayable`'s finding one level out.

    THE FACT SURVIVES AND ONLY THE NAME IS DROPPED, and the replacement says
    why -- an operator reading it knows the identification happened and knows
    where the name went.
    """
    account = f"; the runtime was identified as {name_value(identified)}"
    try:
        check_no_durable_secret(account, what="an identified runtime")
    except ContractRefusal:
        return ("; the runtime was identified, and §13 keeps the engine's "
                "name for it off this account because the secret registry "
                "holds that value live")
    return account


def _grown(message, account):
    """One refusal's message plus what this manager did about it, BOUNDED.

    Review [P2]: the first cut concatenated and raised. `ContractRefusal` owns
    a closed `MESSAGE_LIMIT`, so a valid refusal already at that width became
    an `AssertionError` at this raising site the moment anything was appended
    -- the settlement turning a reportable failure into a crash.

    THE ACCOUNT IS WHAT SURVIVES, and the original message is what is cut. The
    caller already has the refusal it raised; what it does not have, and what
    an operator reading the journal needs, is which record this manager wrote.
    """
    room = MESSAGE_LIMIT - len(account)
    if room <= 0:
        return account[:MESSAGE_LIMIT]
    if len(message) <= room:
        return message + account
    return message[:max(room - 1, 0)] + "\u2026" + account


def _sayable(failure):
    """The typed failure, held to §13 BEFORE it is signed or stored.

    W76207 review 2026-09-03T18:49:20Z [P1]. `ContractRefusal` refuses to be
    CONSTRUCTED around a live bearer, so a refusal handed here was safe when it
    was raised -- and a bearer registered between that moment and this one
    makes the same text unsayable. The §13 walk then raised out of
    `manager_signature`, before any row existed, and the caller was left with
    an ordinary refusal, no durable ending, and a control plane asking again on
    every tick. The secret never reached a durable surface and the ACCEPTED
    ENDING was lost, which is its own defect.

    THE DIAGNOSTIC IS PRESERVED AS FAR AS IT CAN BE. The kind, the closed pair
    and the fault class all survive; only the message -- the one member that
    can quote an operand -- is replaced, and it is replaced with a sentence
    saying exactly why. `check_no_durable_secret` is the shipped rule rather
    than a second copy of it.
    """
    message = failure.get("message")
    if message is None:
        return failure
    try:
        check_no_durable_secret(message, what="a failed preparation's account")
    except ContractRefusal:
        return dict(failure,
                    message="this preparation's own diagnostic quoted a value "
                            "the secret registry holds live, so §13 keeps it "
                            "off this record; the refusal's category and code "
                            "are its whole surviving account")
    return failure


def _record_preparation_failure(store, attempt_id, failure, plan=None):
    """The durable record AND the identification it names, in ONE act.

    Never raises, for the reason `_record_start_failure` never does: it runs
    while another failure is on its way out, and a recorder that threw would
    replace the thing that went wrong with the attempt to write it down.

    ONE COMMIT, AND RE-REVIEW 2026-09-03T21:24:16Z [P1] IS WHY. Two orderings
    of two independent durable acts were tried and both lose the ending across
    a process death, because each has an intermediate state that removes the
    obligation to finish:

      RECORD THEN NAME made the stage `exceptional`, and the control plane
      calls this deployment for `claimed` stages alone -- so nothing ever came
      back and the runtime stayed unnamed.
      NAME THEN RECORD attaches a runtime, which projects the stage `running`
      -- so nothing came back for that either, and the ending itself was the
      thing permanently lost, with a stage reported as an ordinary running
      success that no launch would ever follow.

    There is no third order, because the state that removes the obligation is
    reached by whichever act goes first. So the two acts are one: the engine is
    asked BEFORE the transaction opens, and the attachment its answer implies
    is applied INSIDE the transaction that writes this record. A death anywhere
    in between leaves the whole act undone and the stage still `claimed`, which
    is the level-triggered state the next tick drives through this same path.

    THE PLAN IS AN OPERAND OF THE ACT, by identity rather than by prose. The
    engine's own account of WHY rides the record and never the signature, so
    this operation's §13 exposure is what it always was -- the attempt, its
    fixed assignment and the failure -- while a plan naming a different runtime
    is still a different act that collides rather than replays.

    AND THE ATTACHMENT STILL NEVER TAKES THE ENDING WITH IT. It is contained
    within the act by its own savepoint, so a refusal from it is appended to
    the account and the record is written over the axes as they really stand.
    A fault is not contained: a process that is dying is not one that should
    commit half of this.
    """
    attempt = _require_attempt(store, attempt_id)
    expect = _fixed_assignment(attempt)
    sayable = _sayable(failure)
    operation_id = _preparation_failure_operation_id(attempt)
    try:
        signature = manager_signature("runtime.preparation-failed",
                                      {"attempt_id": attempt_id,
                                       "expect": expect, "failure": sayable,
                                       "identified": _plan_identity(plan)})
    except ContractRefusal as unsayable:
        # SIGNING IS A §13 WALK, and it was outside the guard. Review
        # 2026-09-03T18:49:20Z [P1]: `_sayable` owns the message this manager
        # was handed, but every operand is walked again here -- so anything
        # that becomes unsayable between composing and signing would raise out
        # of a recorder that promises never to. It cannot leave the caller with
        # no ending. `_plan_identity` keeps the one adapter-supplied operand
        # out of that walk rather than relying on this to catch it.
        return (f"; and the preparation failure could not be signed: "
                f"{unsayable.code}")
    # WHAT THE ATTACHMENT HAD TO SAY, carried out of the act it happens in.
    # A replay runs no action at all, and has nothing to say for the same
    # reason: the attachment already happened, and its account went out with
    # the refusal that first raised it.
    attaching = []

    def act(connection):
        # THE SIBLING, ASKED AGAIN WHERE THERE IS NO INTERVAL. Re-review
        # 2026-09-03T22:00:26Z [P1]: the door check upstream is stale by the
        # time this opens, because the engine was asked in between. If the
        # start act's own record won that race it is the sole ending and the
        # sole cleanup authority, so neither this record NOR the attachment it
        # would commit may land -- and refusing here is what unwinds both,
        # since they are one act.
        if attempt_start_failure_of(store, attempt_id) is not None:
            raise ContractRefusal(
                "refused", "already-terminal",
                f"attempt {name_value(attempt_id)} took this manager's own "
                f"failed-start record while the engine was being asked; that "
                f"account of the act it followed stands, and a preparation "
                f"ending is not written over it")
        attaching.append(_identified_within(store, connection, attempt_id,
                                            plan))
        # THE AXES AS THEY NOW STAND, read after the attachment inside the
        # same transaction. Composing them beforehand would mean predicting
        # what this act is about to do and then durably asserting the
        # prediction -- and the one case where the prediction is wrong is the
        # contained one, which is the case a reader most needs the truth about.
        now = _require_attempt(store, attempt_id)
        return documents.runtime_preparation_failed(
            attempt_id=attempt_id, expect=expect,
            runtime_id=now["runtime_id"],
            execution_runtime=now["execution_runtime"], failure=sayable)

    try:
        store.transact(operation_id, "runtime.preparation-failed", signature,
                       act)
    except ContractRefusal as refused:
        if refused.code == "already-terminal":
            # THE RACE, LOST AND SAID SO. Nothing of this act committed: no
            # attachment, no row. It is CONTAINED rather than raised for the
            # reason every other failure here is -- the caller is entitled to
            # the refusal it actually raised, and the control plane reads the
            # start act's record and reports that stage exceptional through
            # it. Replacing the engine's reason with this manager's note about
            # a race it lost is the account swap an earlier review already
            # found on the sequential path.
            return "".join(attaching) + (
                f"; and no preparation ending was written, because "
                f"{refused.message}")
        # A COLLISION IS AN ANSWER. This attempt already holds a preparation
        # record and the facts arriving now differ from it, so the journal
        # refuses -- and the FIRST account, written when the manager knew
        # most, is the one that stands.
        return "".join(attaching) + (
            f"; and this attempt already holds a different preparation "
            f"record, which stands: {refused.message}")
    except Exception as failed:                            # noqa: BLE001
        return "".join(attaching) + (
            f"; and the preparation failure could not be recorded: "
            f"{type(failed).__name__}")
    return "".join(attaching) + (f"; the failed preparation is journalled as "
                                 f"{name_value(operation_id)}")


def _plan_identity(plan):
    """The part of an identification that is an OPERAND of the ending.

    WHICH RUNTIME THE ENGINE NAMED, and nothing the engine said about it. Two
    endings that attach different runtimes are two different acts and must
    collide; two that attach the same one, described in the adapter's own
    changeable prose, are the same act and must replay.

    AS A DIGEST, because the operand is ADAPTER-SUPPLIED. `manager_signature`
    is a §13 walk, and a runtime id the secret registry holds live would make
    this ending unsignable -- leaving the caller with no durable ending and the
    control plane asking again on every tick, which is the retry loop this
    record exists to stop. A digest distinguishes the two acts exactly as the
    value would and quotes nothing.
    """
    if plan is None:
        return None
    return digest({"decision": plan["decision"],
                   "runtime_id": plan.get("runtime_id")})


def _identified_within(store, connection, attempt_id, plan):
    """Commit what the engine named, inside an ending's own transaction.

    SHARED BY BOTH ENDINGS. Re-review 2026-09-03T22:00:26Z [P1] found the
    failed-start record still committing its reconciliation as a separate act,
    which loses it exactly as the preparation ending used to be lost. One rule
    written once is what keeps the next correction from having to be made
    twice.

    CONTAINED BY A SAVEPOINT, for the reason the recorder around it contains
    its own refusals: an ending nobody could write because the attachment
    refused is the retry loop this record exists to stop. What is rolled back
    is the attachment alone; the ending is then written over the axes the
    rollback left standing, which is what they really hold.

    A `BaseException` IS NOT CONTAINED and passes straight out, so the owner
    rolls the whole act back. It is a process being torn down rather than a
    boundary answering, and half of this act is exactly what must never survive
    one. An ordinary fault is contained like a refusal: it is still the
    attachment failing, and it is still not a reason to lose the ending.
    """
    if plan is None:
        return ""
    mark = f"identified_{abs(hash(attempt_id)) % 10 ** 12}"

    def undone():
        for statement in (f"ROLLBACK TO {mark}", f"RELEASE {mark}"):
            try:
                connection.execute(statement)
            except Exception:                              # noqa: BLE001
                pass

    connection.execute(f"SAVEPOINT {mark}")
    try:
        settled = _reconciled(store, attempt_id, plan, within=connection)
    except ContractRefusal as second:
        undone()
        return (f"; and the identified runtime could not be attached: "
                f"{second.message}")
    except Exception as failure:                           # noqa: BLE001
        undone()
        return (f"; and attaching the identified runtime raised "
                f"{type(failure).__name__}")
    connection.execute(f"RELEASE {mark}")
    # WHAT WAS COMMITTED, which is a different fact from what was ASKED. The
    # caller has already reported the engine's answer; this reports what this
    # manager durably did with it, and the two differ exactly when the
    # attachment was contained or the answer was a cancellation.
    axis = _require_attempt(store, attempt_id)["execution_runtime"]
    return (f"; the identification is committed as "
            f"{name_value(settled['decision'])} and this attempt's execution "
            f"runtime is now {name_value(axis)}")


def _refusal_failure(refusal):
    """A refused start, as the record's typed failure.

    05R round 5 (item 9, G3a): WITH ITS REMEDY, when the refusal carries one
    as structured exits. The record is what a later reader -- a replayed
    launch, a status -- has of this ending, and a remedy kept only on the
    exception was gone with the process that raised it. A refusal with no
    exits records exactly the four members it always did."""
    failure = {"kind": "refusal", "category": refusal.category,
               "code": refusal.code, "message": refusal.message}
    exits = _carried_exits(refusal)
    if exits:
        failure["exits"] = exits
    return failure


def _fault_failure(fault):
    """A FAULTED start, as the record's typed failure.

    NO REFUSAL PAIR IS MANUFACTURED FOR IT.  The closed pairing has no
    `refused/start-failed`, and this module's own history says why: a wrapper
    that retyped every failed start as one was measured against the boundary
    inventory and broke three probes, because a malformed start ANSWER is
    `integrity/schema` and relabelling it made the manager's account disagree
    with the boundary that found it.  A fault has no pair at all, so the record
    says which KIND of failure it holds and preserves the exception's own class
    and text -- which is what "preserve the original typed adapter/transport
    fault" asks for, rather than a category this manager chose for it.
    """
    return {"kind": "fault", "fault": type(fault).__name__,
            "message": str(fault)}


def _record_and_raise_start_failure(store, attempt_id, failure, plan=None):
    """The recording itself, with its refusals RAISED.

    Named apart from the reporting wrapper below so a case can drive the rule
    and see what it answers.  Production never calls this directly: a recorder
    that raised into a failure already on its way out would substitute its own
    problem for the one that actually happened.

    THE SETTLEMENT COMMITS WITH THE RECORD, and re-review 2026-09-03T22:00:26Z
    [P1] is why. This used to follow a `reconcile_runtime` that had already
    committed on its own, and an attached runtime projects the Job stage
    `running` -- which the control plane never calls the deployment about
    again. A death between the two acts therefore made this record permanently
    unreachable, the same defect `_record_preparation_failure` was corrected
    for and for the identical reason. The engine is asked before the
    transaction opens, and what its answer implies is applied inside it.

    THE UNCERTAIN ENDING RIDES THE SAME ACT. A settlement nothing could
    establish still has to leave `uncertain` durably, and leaving it as a
    third separate write would reopen the window on the one path where this
    manager knows least.

    THE OPERANDS, NOT THE OUTCOME, ARE WHAT IS SIGNED. The changeable facts
    still ride the signature exactly as `start_failure_operation_id` requires
    -- the typed failure, and which runtime the engine named -- but the axes
    are read after the settlement rather than predicted before it, because the
    settlement is now part of this act. The engine's name for the runtime is
    folded in as a digest for `_plan_identity`'s stated reason.
    """
    attempt = _require_attempt(store, attempt_id)
    expect = _fixed_assignment(attempt)
    start_operation_id = _start_operation_id(attempt)
    operation_id = start_failure_operation_id(attempt)
    signature = manager_signature("runtime.start-failed",
                                  {"attempt_id": attempt_id, "expect": expect,
                                   "start_operation_id": start_operation_id,
                                   "failure": failure,
                                   "identified": _plan_identity(plan)})
    settling = []

    def act(connection):
        settling.append(_identified_within(store, connection, attempt_id, plan)
                        + _settle_unknown_start(store, attempt_id))
        now = _require_attempt(store, attempt_id)
        return documents.runtime_start_failed(
            attempt_id=attempt_id, expect=expect,
            start_operation_id=start_operation_id,
            runtime_id=now["runtime_id"],
            execution_runtime=now["execution_runtime"], failure=failure)

    store.transact(operation_id, "runtime.start-failed", signature, act)
    return operation_id, "".join(settling)


def _record_start_failure(store, attempt_id, failure, plan=None):
    """The durable manager-owned record of a failed start.

    W32648, approver ruling M33800.  The start operation ALREADY COMMITTED --
    `request_runtime_start` journals its intent and only then calls the adapter
    -- so the failure cannot be carried as that operation's refusal.  It is its
    own journalled act, which is what makes it durable, replayable and
    collidable.

    THE JOURNAL IS THE RECORD, and no new table is.  `store.transact` stores
    the sealed document as the operation's result, so an operator reads the
    typed fault back through `operation_result` and a restarted manager finds
    the same row.

    THE IDENTITY IS THE ONE START ACT -- the attempt, its fixed assignment and
    the start operation this followed.  The runtime reconciliation attached,
    the settled axis and the typed failure ride the SIGNATURE, which is where
    a difference is refused.  Review [P0] corrected this: folding the
    changeable facts into the id meant a changed runtime or failure selected
    another row and never reached the collision guard at all.  An exact retry
    reproduces this result; any changed fact arrives at this same id with
    another signature and fails closed with the first record intact.

    NEVER RAISES.  It runs while another failure is on its way out, and a
    recorder that threw would replace the thing that went wrong with the
    attempt to write it down.
    """
    try:
        operation_id, settled = _record_and_raise_start_failure(
            store, attempt_id, failure, plan)
    except ContractRefusal as collided:
        # A COLLISION IS AN ANSWER, not a failure to record.  This start act
        # already has a record and the facts arriving now differ from it, so
        # the journal refuses -- and the FIRST account, written when the
        # manager knew most, is the one that stands.
        return (f"; and this start act already holds a different failure "
                f"record, which stands: {collided.message}")
    except Exception as failed:                            # noqa: BLE001
        return (f"; and the start failure could not be recorded: "
                f"{type(failed).__name__}")
    return settled + (f"; the start failure is journalled as "
                      f"{name_value(operation_id)}")


def _settle_unknown_start(store, attempt_id):
    """Leave an ENDING when the exact state could not be established.

    RE-REVIEW [P0]: `_start_failed` caught a failed reconciliation only to
    extend the exception message, so an adapter whose listing was unavailable
    left the attempt at `start-requested` with no identity -- the exact
    stranded state this settlement was written to remove, reached through the
    one path where the manager knows least. An ending recorded only when the
    settlement itself goes well is not an invariant.

    `uncertain` IS THE HONEST ENDING and the axis reaches it from
    `start-requested`. Nothing was established, so nothing positive may be
    written: it is not `destroyed`, because destruction is a fact about the
    world, and it is not `not-started`, because the adapter was called.

    ONLY FROM `start-requested`. A reconciliation that recorded something
    truer before it failed is not overwritten -- this closes a hole, and
    replacing an observation with `uncertain` would open a different one.

    WITHIN THE RECORD'S OWN ACT. Re-review 2026-09-03T22:00:26Z [P1]: this ran
    as its own write beside the reconciliation and the record, and any durable
    act that lands alone can be the one a process death keeps. `uncertain` is
    an ending the projection reads, so leaving it without the record is the
    same lost-ending shape one path further out.

    Answers a string so the caller can append what it did to the refusal an
    operator reads, and never raises: this runs while another failure is
    already being reported, and a settlement that threw would replace the
    thing that went wrong with the attempt to describe it. Its own write takes
    a savepoint, so a contained failure here leaves the record's transaction
    intact.
    """
    try:
        row = _require_attempt(store, attempt_id)
        if row["execution_runtime"] != "start-requested":
            return ""
        observe(store, attempt_id=attempt_id, axis="execution_runtime",
                value="uncertain")
    except Exception as failure:                           # noqa: BLE001
        return (f"; and this attempt could not be settled either: "
                f"{type(failure).__name__}")
    return "; this attempt's execution runtime is recorded uncertain"


def _start_failed(store, adapter, attempt_id, refusal, *, submitted=True,
                  operation=None):
    """W6636 [P0]: a refused start is SETTLED before its refusal is raised.

    The operation is journalled above and `execution_runtime` says
    `start-requested`; then the adapter refuses and, until now, that refusal
    propagated untouched. The attempt was left claimed, activated, and stranded
    at `start-requested` with no runtime identity -- and `authorize_cleanup`
    refuses exactly that shape ("no runtime is attached; there is no identity
    to destroy and no absence to prove"), so nothing could clean it up either.
    A successful atomic claim could therefore end in an attempt no operation in
    this manager could move.

    WHAT THE ADAPTER ALREADY DID IS NOT WHAT THIS MANAGER KNOWS.
    `OciAdapter._refused_start` asks which runtimes carry these labels and
    settles both delivery roots on the answer -- but it says so in refusal
    PROSE, and prose is not a durable manager fact. So the manager asks the
    same question through the operation that owns the answer.

    RECONCILIATION IS THE OWNER, and it is called rather than reimplemented.
    W26294 settled what an exact observation means; if a runtime carries this
    attempt's labels it is attached, which is what makes it nameable by the
    ordinary destroy crossing, and if the manager cannot establish what exists
    the axis records `uncertain`. Both preserve the invariant that matters
    most: NO REPLACEMENT IS STARTED on either path. W76207 re-review
    2026-09-03T22:00:26Z [P1]: the engine is ASKED here and the attachment its
    answer implies is committed by the record's own transaction, so the
    settlement and the record cannot be separated by a process death.

    THE ORIGINAL REFUSAL IS NOT LOST, AND NEITHER IS ITS CLOSED PAIR. The
    category and the code come through unchanged and only the message grows,
    because settling is not a different thing going wrong -- it is what this
    manager did about the thing that went wrong. A wrapper that retyped every
    refusal as `refused/start-failed` was measured against the boundary
    inventory and broke three probes: a malformed start ANSWER is
    `integrity/schema` at `_started`, and relabelling it would have made the
    manager's account of the failure disagree with the boundary that found it.

    THE DURABLE RECORD IS THE TYPED ENDING. What a caller acts on is the
    attempt row -- an attached identity the destroy crossing can name, or
    `uncertain` -- rather than a code carried on an exception, and that record
    survives the process this refusal is raised in.
    """
    said = ContractRefusal(refusal.category, refusal.code,
                           refusal.message
                           + _settled_and_recorded(
                               store, adapter, attempt_id,
                               _refusal_failure(refusal),
                               submitted=submitted, operation=operation))
    # C-f (05S review r1): and what the refusal says of its own remedy, as a
    # fact beside its words, is the same refusal's still.
    for name in ("temp_space_fix", "temp_space_new_run"):
        if hasattr(refusal, name):
            setattr(said, name, getattr(refusal, name))
    # 05R round 4 (G3a): AND NEITHER IS ITS REMEDY. A refusal that carries
    # structured exits (`[{label, command, text}]`) keeps them through
    # this settlement, so what reaches the manager's report is the same
    # remedy the boundary raised, never only the sentence.
    if getattr(refusal, "exits", None):
        attach(said, refusal.exits)
    return said


def _settled_and_recorded(store, adapter, attempt_id, failure, *,
                          submitted=True, operation=None):
    """ASK, then commit the settlement and the record as ONE act.

    ONE BOUNDARY FOR BOTH KINDS OF FAILURE. A refusal and a fault differ in
    what they say about WHY the start did not complete and not at all in what
    the manager has to do about it: ask the adapter which runtime carries this
    attempt's labels, attach the one it finds -- which is what makes it
    nameable by the ordinary destroy crossing -- and record `uncertain` when
    nothing can be established. Splitting them was how the fault path lost the
    reconciliation.

    THE ORDER USED TO BE THE CONTENT, and re-review 2026-09-03T22:00:26Z [P1]
    supersedes that. Reconciling first does name the runtime the record then
    carries, which is real and is preserved -- but as a SEPARATE durable act it
    also projected the Job stage `running` before the record existed, and the
    control plane calls the deployment for `claimed` stages alone. A death in
    between made this ending permanently unreachable. The settlement and the
    record are one transaction now; only the ASKING happens before it, and
    nothing asks the engine while the write lock is held.

    Answers a string the caller appends to whatever it is reporting, and never
    raises: this runs while another failure is already on its way out, and a
    settlement that threw would replace it.
    """
    plan, asked = _identification(store, adapter, attempt_id)
    if not submitted:
        plan = _proved_non_launch(plan, store=store, attempt_id=attempt_id,
                                  operation=operation)
    return asked + _record_start_failure(store, attempt_id, failure, plan)


def _proved_non_launch(plan, *, store=None, attempt_id=None, operation=None):
    """A start that never reached the engine, once the engine has been ASKED.

    W275774 review 2026-09-26T19-13-42Z. The only caller that can know this is the
    governed start whose RESERVATION was refused: the reservation sits between the
    journalled start and `adapter.start`, so a refusal there means no start request
    crossed under this operation. That fact used to be flattened into `uncertain`
    -- the value reserved for a state this manager cannot establish -- which left
    ordinary token contention as an attempt no ending would act on and a Work whose
    runtime lane nothing would ever release.

    IT NARROWS AN ANSWER AND NEVER REPLACES ONE:

      * a plan that ATTACHED a runtime is untouched -- the adapter found a
        container carrying these labels, and a non-submission by THIS call says
        nothing about who started that one;
      * a CANCELLING plan is untouched for the same reason;
      * NO PLAN AT ALL is untouched, because it means the adapter could not be
        asked, and a failure to look is not a proof of absence.

    AND THE DECISION WORD IS NOT THE EVIDENCE, which review 2026-09-26T19-53-28Z
    found me treating as though it were. `_identify` has TWO uncertain outputs: an
    empty listing with no identity to ask about, and an empty listing with a KNOWN
    identity whose `observe` could not say what it is. The first cut converted both,
    so an exact container the engine could not describe was reported as positive
    absence -- the very substitution this Work exists to remove, made by the
    function meant to remove it. The reviewer's probe drives it directly.

    So the narrowing now requires the TYPED evidence `_identify` writes --
    `known_identity` is `None` only on the no-identity branch -- and an absent
    member narrows nothing, because a plan from any other path has not said what
    this needs to know. Nothing reads the diagnostic prose.

    AND THE ROW IS REVALIDATED HERE, on the freshest read available before the
    record commits: this attempt must still name NO runtime, must still stand at the
    `start-requested` this call committed, and must still derive the very start
    operation that refusal followed. A prior or pending writer that attached
    anything in the meantime is exactly what the review asks be excluded, and an
    attachment is visible in the row whether this call's adapter saw it or not.
    `_reconciled` takes the same three reads again inside the write, because this
    one proves only its own instant.

    THE PLAN IS THE FIRST OPERAND AND THE EVIDENCE OPERANDS ARE OPTIONAL, so a
    caller that supplies no row to revalidate against NARROWS NOTHING. That is the
    fail-closed direction, and it keeps the reviewer's probe calling this exactly as
    it does: a plan alone cannot establish a non-launch.
    """
    if plan is None or plan["decision"] != "uncertain":
        return plan
    if "known_identity" not in plan or plan["known_identity"] is not None:
        return plan
    if store is None or attempt_id is None or operation is None:
        return plan
    if not _nothing_was_launched(store, attempt_id, operation):
        return plan
    return {"decision": "not-submitted", "runtimes": None,
            "operation": operation,
            "why": "no start request crossed the adapter under this operation, "
                   "and the adapter then reported no runtime carrying these "
                   "labels; this attempt has no runtime and none was created"}


def _nothing_was_launched(store, attempt_id, operation):
    """Whether this attempt's row still says nobody launched anything.

    THE THREE READS, and each one excludes a different writer. No `runtime_id`: no
    prior or concurrent attachment named a container for this attempt. Still
    `start-requested`: nothing else has settled this axis, so the state being
    narrowed is this call's own act. And the same start operation: the record about
    to be written is the one THIS refusal followed rather than another act wearing
    its name.

    NEVER RAISES A ROW IT CANNOT READ INTO THE CALLER'S FAILURE. This runs while
    another failure is already on its way out; a row that cannot be read is simply
    not evidence of non-launch, and the caller keeps its uncertain plan.

    AND THE OPERATION IS REQUIRED RATHER THAN A WILDCARD. Review 2026-09-26T20-07-17Z:
    this accepted `operation=None` as "skip that check" while the commit-time caller
    reads it off the plan with `.get`, so internal evidence that had lost the operand
    would have passed a check this function's own docstring claims to make. No
    full-path exploit was reproduced and the classifier always passes one; a check
    that can be bypassed by an absent value is still not the check it says it is.
    """
    if operation is None:
        return False
    try:
        row = _require_attempt(store, attempt_id)
    except Exception:                                      # noqa: BLE001
        return False
    return (row["runtime_id"] is None
            and row["execution_runtime"] == "start-requested"
            and _start_operation_id(row) == operation)


def _started(answer):
    """What the adapter said it started, owned as far as this manager reads it.

    Absence is an answer here: an adapter that returns nothing has not told us
    it started anything, and that is different from telling us it started
    something unnamed. Both members are read -- the id to compare against the
    listing, the labels to catch a runtime this call mislabelled -- so both are
    owned when they are present.
    """
    if answer is None:
        return {"runtime_id": None, "labels": None}
    # W275774, MEASURED 2026-09-26 claim 279553: THE DELIVERY ENDINGS BELONG TO THIS
    # CONTRACT, because the adapter already answers them and this refused them.
    #
    # `oci.OciAdapter.start`'s no-identity answer is
    # `{"runtime_id": None, "labels": None, **self._undelivered(labels)}` -- W26291's
    # rule that an engine which named nothing still owes a named ending for the
    # credential and the launch document. This contract named neither member, so that
    # answer was refused `integrity/schema` and a clean "the engine said nothing" became
    # an unparseable one: the attempt went `uncertain` and its stage `exceptional`.
    #
    # HOW IT SURFACED, stated because the attribution matters: the two-act launch composes
    # `create` before `start`, and a fixture engine written for the single-act `run`
    # answers no identity for `create` -- so this path, which was previously reached only
    # by a genuinely silent engine, became the ordinary one in those deployments. The
    # members are ACCEPTED AND NOT READ here; what becomes of a delivery is the failure
    # settlement's business, and `_refused_start` on the adapter's side already owns it.
    taken = boundaries.document(answer, "the adapter's start answer",
                                required=(),
                                optional=("runtime_id", "labels",
                                          "credentials", "launch"))
    runtime_id = taken.get("runtime_id")
    labels = taken.get("labels")
    if runtime_id is not None:
        boundaries.identity(runtime_id, "a started runtime id")
    if labels is not None:
        boundaries.document(labels, "a started runtime's labels",
                            required=documents.RUNTIME_LABELS)
    return {"runtime_id": runtime_id, "labels": labels}


def reconcile_runtime(store, adapter, *, attempt_id, minted=None,
                      minted_labels=None):
    """Decide what exists, by IDENTITY and by the FULL labels.

    ZERO WAITS. "The adapter reports nothing" and "nothing exists" are different
    facts, and starting a second runtime for one assignment is the failure this
    whole ordering exists to prevent.

    POSITIVE ABSENCE NEEDS CERTIFIED ADAPTER EVIDENCE, which is a later item's
    to define -- so until then THE RETRY PATH IS CLOSED and says so. A proof a
    caller can write is not a proof, which is why this takes no `absence_proven`
    operand.

    MISMATCH OR MULTIPLICITY CANCELS, including a runtime THIS CALL started
    whose labels are wrong: that is not an absence, it is a mismatch this call
    caused.
    """
    plan = _identify(store, adapter, attempt_id, minted, minted_labels)
    return _reconciled(store, attempt_id, plan)


def _identify(store, adapter, attempt_id, minted=None, minted_labels=None):
    """WHAT THE ENGINE SAYS EXISTS, answered as a runtime lifecycle plan.

    Codex image observations also enter their separate immutable evidence
    journal after engine I/O; they do not alter this lifecycle plan or its gates.

    W76207 re-review 2026-09-03T21:24:16Z [P1] SPLIT THIS OUT, and the split is
    between ASKING and RECORDING rather than between two decisions. Every rule
    about what the answers mean is still here and is still asked exactly once;
    what is not here is a durable runtime-axis effect. A caller that must commit this
    answer TOGETHER WITH something else of its own can therefore ask first and
    commit once -- which is what the failed-preparation ending does, because a
    stage whose runtime is attached is no longer the control plane's to drive.

    AND NOTHING IS ASKED FROM INSIDE A TRANSACTION, which is the other half of
    why the halves are separable. The engine is a remote process and an owner
    holds the store's write lock for the whole of its act; an adapter call made
    under that lock would hold every other writer out for as long as the engine
    takes to answer, and a hung engine would become a hung manager.
    """
    boundaries.capability(getattr(adapter, "list", None),
                          "the runtime adapter's list")
    # W26294: BOTH CAPABILITIES AT THE PUBLIC BOUNDARY, beside each other and
    # before anything is asked of either -- the same shape
    # `request_runtime_start` uses for `start`. `list` answers WHICH
    # containers carry these labels and `observe` answers what one of them
    # IS; an adapter with one and not the other is a narrow adapter this seam
    # cannot use, and finding that out halfway through a reconciliation would
    # be finding it out after the listing already happened.
    boundaries.capability(getattr(adapter, "observe", None),
                          "the runtime adapter's observe")
    # THE CALLER'S ACCOUNT OF WHAT IT STARTED is a receiver input like any
    # other. It is COMPARED against what the adapter lists, and a comparison
    # against a value nobody owns decides nothing.
    if minted is not None:
        boundaries.identity(minted, "a minted runtime id")
    if minted_labels is not None:
        boundaries.document(minted_labels, "a minted runtime's labels",
                            required=documents.RUNTIME_LABELS)
    attempt = _require_attempt(store, attempt_id)
    labels = _runtime_labels(attempt)
    listed = _listed(adapter.list({"labels": labels}))
    if minted is not None:
        own = [runtime for runtime in listed
               if runtime["runtime_id"] == minted]
        own_labels = minted_labels if minted_labels is not None else (
            own[0]["labels"] if own else None)
        if own_labels is not None and own_labels != labels:
            return _cancelling(f"the runtime this call started "
                               f"({name_value(minted)}) carries labels for a "
                               f"different assignment")
    found = [runtime for runtime in listed if runtime["labels"] == labels]
    if len(found) > 1:
        return _cancelling(f"{len(found)} runtimes carry this assignment's "
                           f"labels; starting another would compound it",
                           runtimes=[runtime["runtime_id"]
                                     for runtime in found])
    if len(found) == 1:
        runtime = found[0]
        if minted is not None and runtime["runtime_id"] != minted:
            return _cancelling(f"this call started {name_value(minted)} and "
                               f"the adapter holds "
                               f"{name_value(runtime['runtime_id'])} for "
                               f"these labels")
        # W26294: THE EXACT RUNTIME IS OBSERVED BEFORE ANYTHING IS RECORDED.
        # Membership in `ps --all` proves this container carries this
        # assignment's labels and says nothing about whether it is alive.
        state, value, why = _observed(adapter, runtime["runtime_id"], store=store, attempt_id=attempt_id)
        return _attaching(runtime["runtime_id"], value, why)
    # W26294 review [P0]: AN EXACT IDENTITY IS STILL A QUESTION THIS SEAM CAN
    # ASK, and until now it did not.
    #
    # `_observed` ran only inside the one-candidate branch, so the ORDINARY
    # post-removal shape -- the container gone, `ps --all` therefore empty,
    # and the attempt still holding the exact immutable runtime id -- returned
    # `uncertain` without asking the adapter about the identity it already
    # had. Positive absence was unreachable in normal operation, which is the
    # opposite of what this Work's acceptance says it delivers.
    #
    # TWO SOURCES OF AN EXACT IDENTITY, and the durable one wins. A recorded
    # attachment is what this attempt IS bound to; `minted` is what this call
    # started and has not attached yet. Either is a runtime the adapter can be
    # asked about by name.
    known = attempt["runtime_id"] if attempt["runtime_id"] is not None \
        else minted
    if known is not None:
        state, value, why = _observed(adapter, known, store=store, attempt_id=attempt_id)
        if state == "uncertain":
            # ASKED AND STILL UNKNOWN. The identity is not erased -- an
            # attachment already made stands, and a lost `minted` stays the
            # caller's to reconcile again.
            #
            # W275774 review 2026-09-26T19-53-28Z: AND THIS UNCERTAINTY NAMES A
            # RUNTIME, which is what makes it a different fact from the one
            # below. `known_identity` says so as a TYPED member rather than
            # leaving a consumer to read the prose: this is an exact container
            # the engine could not describe, and nothing may turn it into
            # absence.
            return {"decision": "uncertain", "runtimes": None,
                    "known_identity": known,
                    "why": f"the adapter lists no runtime for these labels "
                           f"and cannot say what {name_value(known)} is: "
                           f"{why}"}
        # PROVED, BY NAME. `absent` here is the answer the acceptance asks for
        # and the listing alone can never give: this exact runtime is gone.
        # The attachment is what fixes WHICH runtime this attempt had, and it
        # is true whatever state that runtime is now in -- `observed` carries
        # the state, which is the whole of W26294's correction to this
        # document's meaning.
        return _attaching(known, value, why)
    # NO EXACT IDENTITY AT ALL, which is the one reconciliation that still
    # cannot ask the question: nothing was started by this call and nothing is
    # recorded, so there is no runtime to name.
    #
    # W275774: AND A CALLER THAT NEVER REACHED THE ENGINE NARROWS THIS ANSWER
    # rather than this branch guessing for it -- see `_proved_non_launch` below,
    # which is applied to the plan this returns. `known_identity` is `None`
    # HERE AND ONLY HERE, and it is the typed evidence that narrowing requires:
    # review 2026-09-26T19-53-28Z found the first cut converting on the decision
    # word alone, which also caught the branch above -- an exact runtime the
    # engine could not describe, reported as positive absence.
    return {"decision": "uncertain", "runtimes": None,
            "known_identity": None,
            "why": "the adapter reports no runtime and this attempt names "
                   "none; a second start would risk two runtimes for one "
                   "assignment"}


def _cancelling(why, runtimes=None):
    """A mismatch or a multiplicity, as the plan that answers it."""
    return {"decision": "cancel", "why": why, "runtimes": runtimes}


def _attaching(runtime_id, value, why):
    """One exact runtime and what it was just observed to be."""
    return {"decision": "attached", "runtime_id": runtime_id,
            "observed": value, "why": why, "runtimes": None}


def _reconciled(store, attempt_id, plan, *, within=None):
    """The plan's DURABLE effect, and the document that answers it.

    ONE OWNER for what an identification MEANS, whichever caller asked for it
    and whether it commits alone or inside somebody else's act. `within` is
    an already-open owner transaction; see `_attach` for what it changes and
    what it deliberately does not.
    """
    if plan["decision"] == "cancel":
        return _cancel(store, attempt_id, plan["why"], plan["runtimes"])
    if plan["decision"] == "uncertain":
        observe(store, attempt_id=attempt_id, axis="execution_runtime",
                value="uncertain")
        return documents.runtime_uncertain(attempt_id=attempt_id,
                                           decision="uncertain",
                                           why=plan["why"])
    # W275774: A PROVED NON-SUBMISSION IS RECORDED AS THE ABSENCE IT IS.
    #
    # `destroyed` is the axis's positive-absence value -- `OBSERVED_RUNTIME`
    # maps the engine's `absent` onto it -- and it is reachable from both
    # `not-started` and `start-requested`. `_settle_unknown_start` states the
    # rule this obeys rather than bends: nothing positive may be written when
    # nothing was established. Here something was, twice over -- no request
    # crossed and the engine named no runtime for these labels -- so the honest
    # record is absence and not confusion.
    #
    # TERMINAL, AND THAT IS NOT A NEW COST. The axis leaves `destroyed` nowhere,
    # and `request_runtime_start` already refuses every axis but `not-started`,
    # so this attempt could not have started again from `uncertain` either. The
    # review asks for no same-attempt automatic retry; what this buys is an
    # attempt whose state an ending can act on instead of one an operator must
    # reconcile by hand.
    if plan["decision"] == "not-submitted":
        # AND THE SAME THREE READS AGAIN, INSIDE THE WRITE. Review
        # 2026-09-26T19-53-28Z asks that only a proven non-submission with no prior
        # or pending writer become absence, and the narrowing that produced this
        # plan proved its own instant outside any lock. This runs within the
        # record's own transaction -- `_identified_within` opens a savepoint in it
        # -- so an attachment that landed in between is seen here, and what is
        # written then is the honest `uncertain` rather than the absence this plan
        # asked for. Nothing is lost by the downgrade: `uncertain` is where this
        # settlement went before the narrowing existed at all.
        if not _nothing_was_launched(store, attempt_id, plan.get("operation")):
            observe(store, attempt_id=attempt_id, axis="execution_runtime",
                    value="uncertain")
            return documents.runtime_uncertain(
                attempt_id=attempt_id, decision="uncertain",
                why="no start request crossed the adapter under this operation, "
                    "and this attempt named a runtime or moved its execution "
                    "axis before the ending committed; an absence is not "
                    "recorded over another writer's act")
        observe(store, attempt_id=attempt_id, axis="execution_runtime",
                value="destroyed")
        return documents.runtime_not_submitted(attempt_id=attempt_id,
                                               decision="not-submitted",
                                               why=plan["why"])
    return _settled(store, _require_attempt(store, attempt_id),
                    plan["runtime_id"], plan["observed"], plan["why"],
                    within=within)


def _settled(store, attempt, runtime_id, value, why, *, within=None):
    """Attach the exact identity and RECORD the state just observed.

    ONE OWNER FOR BOTH WAYS AN EXACT RUNTIME IS FOUND. The listing names one
    candidate, or the listing is empty and the attempt names one; the identity
    arrives differently and everything after it is the same act. The re-review
    correction added the second caller, and writing this out twice would have
    been two copies of one rule -- which the mutation harness noticed as an
    anchor matching twice, before a reader would have.

    RECORDED ON EVERY PASS, outside the effectively-once attachment. See
    `_attach` for why this cannot live inside it.

    THE ANSWER CARRIES THE STATE JUST OBSERVED, not the one the attachment was
    first settled with. `_attach` is effectively-once, so a replay reproduces
    the FIRST document -- whose `observed` is as old as the attachment.
    Returning it unchanged would answer this reconciliation with a previous
    one's reading, which is a smaller version of the defect this Work removes.

    THE REASON RIDES ONLY WHEN THE OBSERVATION WAS INCONCLUSIVE. A conclusive
    one's prose is the adapter's ordinary description and adds nothing; an
    inconclusive one is the only case where the recorded state does not say
    what happened.

    RE-REVIEW [P1]: THE ANSWER IS REBUILT, NEVER MERGED. This returned
    `{**attached, "observed": value}`, which refreshes ONE member of a document
    the effectively-once attachment replayed from the first pass -- so `why`
    stayed whatever that first pass carried. Both directions were wrong and in
    opposite ways: a first `running` then a failed observation answered
    `observed=uncertain` with NO reason, and a first failed observation then a
    `running` one answered `observed=running` while still carrying the original
    failure's prose. A partial refresh is worse than none, because the members
    that moved and the members that did not are indistinguishable to a reader.

    So the outward document is COMPOSED from the two things that are true now:
    the STABLE attachment identity, which is what `_attach` exists to fix and
    is the one member a replay is authoritative about, and THIS pass's
    observation. Nothing is carried across from the replayed document.
    """
    attempt_id = attempt["runtime_attempt_id"]
    # ONE OWNER FOR "INCONCLUSIVE", read from the value that is actually
    # recorded and returned. The adapter's own state word and this value agree
    # on it by construction (`OBSERVED_RUNTIME` maps `uncertain` to itself and
    # nothing else to it), and deciding it from `observed` is what makes the
    # document consistent with ITSELF rather than with a variable a reader has
    # to go and check -- which is also why the state word is not an operand
    # here at all.
    inconclusive = value == "uncertain"
    # W266336 stage 2 [P1], review 2026-09-25T18-19-46Z: A CANCELLED ATTEMPT CAN
    # STILL LEARN ITS RUNTIME'S NAME.
    #
    # A submitter in flight when its generation was fenced creates a runtime
    # AFTER the cancellation. Recording `running` over `cancel-requested` is
    # correctly refused -- execution eligibility must never revive -- but the
    # identity rode inside that same refusal, so `runtime_id` stayed null and
    # every ending then refused for want of a runtime to name. The exact late
    # runtime had no supported settlement at all.
    #
    # `stopping` IS a legal successor of `cancel-requested`, and from `stopping`
    # only `quiescent`, `uncertain` and `destroyed` follow, so nothing here
    # re-admits execution. The identity is attached, the ending can name and
    # remove that exact runtime, and the axis still says the attempt was
    # cancelled.
    #
    # AND IT CLAIMS ONLY THE CANCELLATION INTENT, which review
    # 2026-09-25T18-36-24Z had to correct me on. I wrote that this manager had
    # already ORDERED quiescence -- but on this very schedule the cancellation
    # answers `quiescence.ordered=False` and issues no stop command, because there
    # was no runtime to order anything about yet. INTENT, ORDER and DISCHARGE are
    # three different facts. This state records that the attempt was cancelled and
    # that an exact runtime was later found; it is NEVER on its own evidence that
    # the runtime was stopped, and the release gate below does not accept it as
    # such.
    #
    # DECIDED HERE BECAUSE THIS IS THE ONE OWNER of what an identification
    # means: the value is used for the attachment, for the on-every-pass record
    # below and for the answer, and mapping it in only one of the three would
    # leave the other two disagreeing -- which is exactly what my first attempt
    # at this correction did, inside `_attach`, until the second record refused.
    standing = _require_attempt(store, attempt_id)["execution_runtime"]
    if standing == "uncertain" and value == "destroyed":
        # OWNER RULING 2026-12-12 (Work 02U): AN UNCERTAIN RUNTIME IS NEVER
        # DISCHARGED BY RECONCILIATION. An engine that answers "no such
        # container" may be a reset engine or the wrong engine context; the
        # record stays UNCERTAIN until the owner checks the host and confirms
        # through `settlement-remove` (`confirm_owner_absence`).
        why = (f"the engine reports runtime {runtime_id!r} absent by id; the record "
               f"stays uncertain until the owner checks the host and confirms the "
               f"absence (with the instance stopped -- baton-v12-stack instance stop -- run "
               f"`run settlement-preview R`, then `run settlement-remove R`)")
        value, inconclusive = "uncertain", True
    if value not in TRANSITIONS["execution_runtime"][standing] \
            and standing == "cancel-requested" and value == "running":
        why = (f"observed {value} for an attempt already cancelled; the exact "
               f"identity is recorded and the cancellation stands. This is not "
               f"evidence that the runtime was stopped")
        value, inconclusive = "stopping", True
    attached = _attach(store, attempt, runtime_id, value,
                       why if inconclusive else None, within=within)
    # A CANCELLATION IS A DIFFERENT DOCUMENT and passes straight through. It
    # answers a mismatch rather than an attachment, and there is no observation
    # of this attempt's runtime to state in it.
    if attached["decision"] != "attached":
        return attached
    observe(store, attempt_id=attempt_id, axis="execution_runtime",
            value=value)
    return documents.runtime_attached(
        **{"attempt_id": attempt_id, "decision": "attached",
           # FROM THE ATTACHMENT, not from this call's argument. They are equal
           # on every path that reaches here, and saying so from the attachment
           # is what makes "the identity is fixed by the first pass" a property
           # of the code rather than of the caller.
           "runtime_id": attached["runtime_id"], "observed": value},
        **({"why": why} if inconclusive else {}))


def _listed(answer):
    """What the adapter says exists, each entry owned before it is compared."""
    if answer is None:
        return []
    if type(answer) is not list:
        raise ContractRefusal(
            "integrity", "schema",
            f"the adapter's listing is a list of runtimes; this is "
            f"{name_value(answer)}")
    found = []
    for runtime in answer:
        taken = boundaries.document(runtime, "a listed runtime",
                                    required=("runtime_id", "labels"))
        boundaries.identity(taken["runtime_id"], "a listed runtime's id")
        boundaries.document(taken["labels"], "a listed runtime's labels",
                            required=documents.RUNTIME_LABELS)
        found.append(taken)
    return found


# THE STATES IN WHICH A STOP IS ALREADY IN FLIGHT.
#
# `stopping` is deliberately not re-announced: moving the axis backwards to
# repeat an intent the runtime is already carrying out changes nothing about
# where the runtime is. `destroyed` is not here either -- it is terminal, and an
# adapter still listing runtimes for a destroyed attempt is a contradiction
# rather than a cancellation this manager can carry out.
CANCELLATION_IN_FLIGHT = ("cancel-requested", "stopping")


def _cancel(store, attempt_id, why, runtimes=None):
    attempt = _require_attempt(store, attempt_id)
    if attempt["execution_runtime"] not in CANCELLATION_IN_FLIGHT:
        observe(store, attempt_id=attempt_id, axis="execution_runtime",
                value="cancel-requested")
    if runtimes is None:
        return documents.runtime_cancel(attempt_id=attempt_id,
                                        decision="cancel", why=why)
    return documents.runtime_cancel(attempt_id=attempt_id, decision="cancel",
                                    why=why, runtimes=runtimes)


def _ambiguous_stopped_id(operation_id):
    return operation_id + ":ambiguous-stopped"


def _record_ambiguous_stopped(store, attempt_id):
    """06L round 5: Docker showed EVERY exact label match of this attempt's
    ID-less cancelled start stopped or gone, after each was ordered stopped
    through the engine (`single_worker._resolved_start`). The only proof of
    cessation such an attempt has; reuses the `runtime.start-requested`
    shape like `_record_start_returned`."""
    start = _start_operation_id(_require_attempt(store, attempt_id))
    operands = {"attempt_id": attempt_id, "operation_id": start}
    return store.transact(
        _ambiguous_stopped_id(start), "runtime.start-requested",
        manager_signature("runtime.start-requested", operands),
        lambda _connection: documents.runtime_start_requested(**operands))


def _unconfirmed_cancel(store, attempt_id):
    """06L round 5 (owner): an ID-less `cancel-requested` is NEVER proof of
    cessation by itself. True for such an attempt whose start was journalled
    (so Docker may have started something) and whose every label match has
    not been shown stopped or gone (`_record_ambiguous_stopped`): a runtime
    may still run. A cancellation before any start submitted nothing."""
    row = _require_attempt(store, attempt_id)
    if row["runtime_id"] is not None or row["execution_runtime"] != "cancel-requested":
        return False
    start = _start_operation_id(row)
    return store.operation_record(start) is not None and store.operation_record(_ambiguous_stopped_id(start)) is None


# W26294: what `adapter.observe` may answer about one exact runtime, and the
# axis value each answer means. Closed on purpose: an engine state this build
# does not recognise is not a state it will record, and `uncertain` is the
# honest reading of confusion rather than a default that happens to be safe.
#
# `absent` becomes `destroyed` because it is POSITIVE evidence about one exact
# identity -- the adapter answers it only when the engine says that container
# does not exist -- and the transition map's own note says a reconciliation
# must be able to record what it finds "including positive destruction".
# Inferring it from a failure to LOOK is the thing that stays forbidden, and
# that is `uncertain`, which the map still refuses to let become `destroyed`.
OBSERVED_RUNTIME = {"running": "running", "quiescent": "quiescent",
                    "absent": "destroyed", "uncertain": "uncertain"}


def _observed(adapter, runtime_id, *, store=None, attempt_id=None):
    """The exact runtime's state, asked of the ADAPTER rather than inferred.

    W6636's composition found reconciliation reading `running` off membership
    in `docker ps --all` -- a listing that includes exited containers -- so an
    execution attempt recorded a running worker for one that had already
    finished. `list` answers WHICH containers carry an assignment's labels;
    only `observe` answers what one of them IS.

    FAIL CLOSED ON EVERYTHING ELSE. A failed observation, an answer this build
    does not recognise, or an answer that is not a document are all reasons to
    say `uncertain` and none is a reason to say running: a manager that
    treated confusion as liveness would hold an assignment open for a worker
    that finished, and one that treated it as absence would release an
    assignment whose worker is still executing.
    """
    # EVERY FAILURE IS `uncertain`, and until the re-review this docstring
    # promised that while the code raised instead. A propagated exception left
    # the durable axis at whatever it said before -- including `running` -- so
    # an observation that FAILED was indistinguishable from one that answered
    # liveness. That is the same defect this Work exists to remove, one level
    # up: a state assumed rather than observed.
    #
    # THE ADAPTER'S OWN FAILURE IS ITS ANSWER. A refusal, a transport error, a
    # provider that raised -- none of them says what the runtime is, and all of
    # them are reasons to say so.
    try:
        answer = adapter.observe(runtime_id)
    except ContractRefusal as refusal:
        return "uncertain", "uncertain", _inconclusive(refusal.message)
    except Exception as failure:                           # noqa: BLE001
        return "uncertain", "uncertain", _inconclusive(
            f"{type(failure).__name__}")
    # OWNED MEMBER BY MEMBER, and only the two this manager reads.
    #
    # NOT `boundaries.document` over the whole answer, and the reason is a
    # boundary question rather than a convenience. That owner refuses any
    # member it was not told about, so it would have to be told about
    # `mounts` -- which this manager never consumes, and which the adapter
    # answers as its own structure. Owning a member in order to ignore it is
    # claiming a contract over something this seam has no opinion about, and
    # the POD walk then refuses the adapter's own shape for a reason that has
    # nothing to do with reconciliation.
    if type(answer) is not dict:
        return "uncertain", "uncertain", _inconclusive(
            f"a runtime observation is a document; this is "
            f"{name_value(answer)}")
    for member in ("state", "why"):
        if member not in answer:
            return "uncertain", "uncertain", _inconclusive(
                f"a runtime observation needs {name_value(member)}")
    try:
        why = boundaries.text(answer["why"], "a runtime observation's reason")
        state = boundaries.text(answer["state"],
                                "a runtime observation's state")
    except ContractRefusal as refusal:
        return "uncertain", "uncertain", _inconclusive(refusal.message)
    if state not in OBSERVED_RUNTIME:
        return "uncertain", "uncertain", _inconclusive(
            f"{name_value(state)} is not a runtime observation; the four this "
            f"build reads are {', '.join(sorted(OBSERVED_RUNTIME))}")
    if store is not None and state in ("running", "quiescent"):
        from . import image_receipts
        image_receipts.retain(store, attempt_id, runtime_id, answer.get("image_observation"))
    return state, OBSERVED_RUNTIME[state], why


# How far an inconclusive observation's own words travel. The adapter's
# message is read to SAY WHY and then bounded: it can carry a URL, a daemon
# path or an engine's own diagnostic, and a reason is a short explanation
# rather than a log.
MAX_INCONCLUSIVE = 400


def _inconclusive(why):
    return f"the exact runtime could not be observed: {str(why)[:MAX_INCONCLUSIVE]}"


def _attach(store, attempt, runtime_id, value="running", why=None, *,
            within=None):
    """The FIRST positive attachment fixes the runtime identity.

    Review [P1] in the frozen host: this overwrote `runtime_id`
    unconditionally, so a later inspection silently replaced the fixed runtime.
    The compare-and-swap admits null or the identical id; a different one is a
    mismatch, and a mismatch CANCELS rather than rewriting what is recorded.
    """
    attempt_id = attempt["runtime_attempt_id"]
    # NO EARLY MISMATCH CHECK. I wrote one -- read the row, compare, cancel --
    # and a mutation deleting it measured zero: the compare-and-swap below
    # refuses exactly the same case and the lost path answers with the same
    # cancellation, from a FRESHER read. A duplicate of the write's own
    # condition is the sixth such this campaign has made me remove, and this one
    # was also the staler of the two.
    #
    # ONE OPERATION PER RUNTIME, not one per attempt. Review [P1]: keyed on the
    # attempt alone, a stale manager that lost the race reached the journal
    # under the SAME operation id with a DIFFERENT signature -- so it surfaced
    # an operation collision instead of the pinned mismatch cancellation.
    # Attaching runtime A and attaching runtime B are two acts.
    def act(connection):
        changed = connection.execute(
            "UPDATE attempts SET runtime_id = ? WHERE runtime_attempt_id = ? "
            "AND (runtime_id IS NULL OR runtime_id = ?)",
            (runtime_id, attempt_id, runtime_id)).rowcount
        if changed != 1:
            raise ContractRefusal(
                "refused", "precondition",
                f"attempt {name_value(attempt_id)} is attached to another "
                f"runtime")
        # THE OBSERVATION IS PART OF THE ATTACHMENT, not a step after it.
        #
        # Review [P1]: the axis move ran AFTER the transaction committed, so a
        # fault between them left a committed attachment whose exact retry
        # REPLAYED the recorded answer without running the action -- answering
        # `attached` forever while the durable axis still said
        # `start-requested`. Effectively-once means the retry reproduces the
        # first act's whole effect, and an effect outside the transaction is
        # not part of the act.
        #
        # The observation's savepoint exists for exactly this nested use: it is
        # the same all-or-nothing boundary at either depth, where a second
        # BEGIN would refuse.
        # W26294: THE OBSERVED VALUE, not a constant. This recorded `running`
        # unconditionally, which is the whole defect: the identity was proved
        # by the listing and the STATE was assumed from it.
        observe(store, attempt_id=attempt_id, axis="execution_runtime",
                value=value)
        # `why` ONLY WHEN THERE IS SOMETHING TO EXPLAIN. A conclusive
        # observation's reason is the adapter's ordinary prose and adds
        # nothing; an INCONCLUSIVE one is the only case where the recorded
        # state does not say what happened.
        return documents.runtime_attached(
            **{"attempt_id": attempt_id, "decision": "attached",
               "runtime_id": runtime_id, "observed": value},
            **({"why": why} if why is not None else {}))

    try:
        # WITHIN AN OWNER'S OPEN ACT, the attachment is not a second
        # operation. W76207 re-review 2026-09-03T21:24:16Z [P1]: the failed
        # preparation ending and the identification it names must both land or
        # neither, because attaching a runtime moves the stage out of the one
        # state the control plane calls that deployment for. `store.transact`
        # opens a transaction, so it cannot be the inner one; the CAS below
        # and its observation are the whole effect either way, and the OUTER
        # operation is what journals them and what a retry replays.
        if within is None:
            answer = store.transact(
                f"attempt.attach:{attempt_id}:{runtime_id}", "attempt.attach",
                manager_signature("attempt.attach",
                                  {"attempt_id": attempt_id,
                                   "runtime_id": runtime_id}), act)
        else:
            answer = act(within)
    except ContractRefusal as refusal:
        # ONLY THE COMPARE-AND-SWAP'S OWN REFUSAL IS A LOST RACE. A broad catch
        # here swallowed an operation COLLISION and answered it as a
        # cancellation -- so the identity keying below could have been wrong and
        # nothing would have said so. §4.2's collision is the caller's to see.
        if refusal.code != "precondition":
            raise
        # LOST. The fixed identity is re-read and PRESERVED -- whoever attached
        # first decided it -- and the runtime this call saw becomes a mismatch
        # to cancel rather than a second write.
        now = _require_attempt(store, attempt_id)
        if now["runtime_id"] == runtime_id:
            # W26294 review [P2]: `observed` IS SUPPLIED HERE TOO. The
            # contract requires it and this branch omitted it, so a lost race
            # against a winner that attached the SAME runtime would have
            # assembled a document its own contract refuses. The value is this
            # call's own fresh reading, which is what the caller returns for
            # the ordinary path as well.
            return documents.runtime_attached(
                **{"attempt_id": attempt_id, "decision": "attached",
                   "runtime_id": runtime_id, "observed": value},
                **({"why": why} if why is not None else {}))
        return _cancel(store, attempt_id,
                       f"attempt {name_value(attempt_id)} is attached to "
                       f"{name_value(now['runtime_id'])} and this inspection "
                       f"found {name_value(runtime_id)}")
    return answer


# -- step 3: cancellation, in the ONE order that is safe ----------------------


def _cancel_operation_id(attempt):
    """The ONE fixed cancellation operation for an attempt's exact generation.

    Derived from the attempt and its assignment, so a manager that restarts
    mid-cancellation names the act it already performed instead of starting a
    second one.
    """
    return "attempt.cancel:" + digest({
        "attempt_id": attempt["runtime_attempt_id"],
        "assignment": _fixed_assignment(attempt),
    })[len("sha256:"):]


def _authority_cancel_operation_id(attempt):
    """The AUTHORITY's identity for the same cancellation.

    Derived from the same operands and DELIBERATELY DIFFERENT from the
    manager's. §4.2: success at one boundary does not imply success at the
    other, and reconciliation queries both exact records -- one shared string
    would invite reading either journal's row as evidence of the other's.
    """
    return "authority." + _cancel_operation_id(attempt)


def request_cancellation(store, port, agent, adapter, *, attempt_id,
                         reason=None):
    """Fence at the authority FIRST, and only afterwards order the quiescence.

    Until the generation is fenced the assignment is still live, so a runtime
    stopped first would be a worker torn out from under an assignment the
    authority still believes is executing. FENCE, THEN STOP.

    The manager's own intent is journalled BEFORE the authority is asked, for
    the same reason runtime start journals before the adapter call: a crash
    between the two boundaries must be answerable, and a state column records
    only that somebody once intended to cancel.

    WHAT THIS DOES NOT DO: it does not satisfy the quiescence gate the authority
    installs. That gate takes positive absence naming the exact runtime, which
    is the same certified-adapter evidence the retry path is closed for.
    Agent-side quiescence is not that evidence and never becomes it.
    """
    # THE PARAMETER ORDER IS THE ACT ORDER: fence, then the agent, then the
    # runtime. Two adjacent injected objects are easy to swap, so the shapes are
    # checked -- a swap refuses here instead of quietly cancelling the wrong
    # boundary first.
    boundaries.capability(getattr(agent, "cancel", None), "the agent's cancel")
    boundaries.capability(getattr(adapter, "stop", None),
                          "the runtime adapter's stop")
    attempt = _require_attempt(store, attempt_id)
    expected = _fixed_assignment(attempt)
    if expected is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} has no fixed assignment; "
            f"cancellation fences an exact generation and there is none to "
            f"fence")
    # The session is the BINDING. A session for somebody else could otherwise
    # end this participant's assignment through this manager, which is the
    # authorization the activation slice already refuses.
    if expected["participant"] != port.participant:
        raise ContractRefusal(
            "refused", "capability",
            f"this session acts for {name_value(port.participant)} and attempt "
            f"{name_value(attempt_id)} is assigned to "
            f"{name_value(expected['participant'])}")
    _optional(reason, "a cancellation reason")
    # NO LIVENESS PRE-CHECK. Whether this assignment is still the live one is
    # the AUTHORITY's decision, made inside its own transaction against its own
    # state; asking first and acting on the answer would be a read-then-write
    # race wearing a guard's clothes.
    manager_operation_id = _cancel_operation_id(attempt)
    authority_operation_id = _authority_cancel_operation_id(attempt)
    signature = manager_signature(
        "attempt.cancel", {"attempt_id": attempt_id, "expect": expected,
                           "authority_operation_id": authority_operation_id,
                           "reason": reason})
    intent = store.transact(
        manager_operation_id, "attempt.cancel", signature,
        lambda connection: documents.cancel_intent(
            attempt_id=attempt_id, assignment=expected,
            authority_operation_id=authority_operation_id, reason=reason))
    fenced = port.cancel(expected, authority_operation_id, reason,
                         expected["work_ref"]["work_id"],
                         expected["work_ref"]["authority_uuid"])
    # ONLY NOW. Everything below this line runs after the generation is fenced
    # and the assignment is ended.
    # W6627: the SESSION's own announcement, on the axis, before the agent is
    # asked -- the same place the runtime axis's `cancel-requested` is recorded
    # and in the same order. Nothing below moves.
    session_quiescence = sessions._request_session_quiescence(
        store._connection, attempt_id)
    return documents.attempt_cancelled(
        intent=intent, fenced=fenced,
        session_quiescence=session_quiescence,
        quiescence=_order_quiescence(store, agent, adapter, attempt_id,
                                     expected, manager_operation_id))


def _owned_fences(value, work_id):
    """EVERY fenced generation this projection carries, owned before any use.

    W161230 slice1, review 2026-09-13T15:47:57Z [P1/P2]. The first form picked
    whichever entry happened to compare equal and validated only that one -- so
    `True` passed as generation 1, an entry missing its reason passed, two
    entries for one generation passed, and the diagnostic SORTED raw values,
    which raised a bare `TypeError` instead of the refusal this reader promises.
    A list whose other members are malformed is not a list this reader may
    select from, and a diagnostic that has to operate on values must own them
    first.

    THE ENTRY'S OWN SHAPE, from the authority's projection: a positive integer
    generation which is NOT a bool -- `bool` is an `int` in Python and
    `True == 1`, which is exactly the confusion an identity must not permit --
    a cause, and a reason that may be absent but not of some other type.

    AND THE RELATION BETWEEN ENTRIES: a generation is fenced once. Two entries
    naming one generation are a contradiction in the evidence rather than a
    duplicate to ignore.
    """
    if type(value) is not list:
        raise ContractRefusal(
            "refused", "precondition",
            f"the projection of {name_value(work_id)} carries no fenced "
            f"generations to read; this reader proves a fence rather than "
            f"assuming one")
    owned, seen = [], set()
    for entry in value:
        # THE CLOSED DOCUMENT BOUNDARY, not a hand-rolled member check.
        # Review 2026-09-13T16:00:12Z [P2]: the first form checked the members
        # it knew and then REBUILT a three-member dictionary, which silently
        # discarded anything else -- so an entry carrying an unknown member was
        # accepted and its declared closed shape was not closed at all. This
        # owns exactly generation, cause and reason and refuses anything more.
        taken = boundaries.document(
            entry, f"a fenced generation of {name_value(work_id)}",
            required=("generation", "cause", "reason"))
        generation = taken.get("generation")
        if type(generation) is not int or type(generation) is bool \
                or generation < 1:
            raise ContractRefusal(
                "integrity", "schema",
                f"a fenced generation of {name_value(work_id)} is "
                f"{name_value(generation)}; a generation is a positive whole "
                f"number")
        if generation in seen:
            raise ContractRefusal(
                "integrity", "schema",
                f"the projection of {name_value(work_id)} names generation "
                f"{name_value(generation)} fenced more than once; a "
                f"generation is fenced once")
        seen.add(generation)
        boundaries.text(taken["cause"],
                        f"the cause fencing generation {generation}")
        # THE REASON IS OPTIONAL IN VALUE AND REQUIRED IN PRESENCE -- the
        # closed boundary above already refuses its absence, and this is what
        # its value may be.
        if taken["reason"] is not None:
            boundaries.text(taken["reason"],
                            f"the reason fencing generation {generation}")
        owned.append(taken)
    return owned


def unstarted_cancellation_of(store, port, attempt_id):
    """Prove an attempt was FENCED BEFORE IT EVER STARTED, or refuse.

    W161230 slice1, under the design accepted at DESIGN-REVIEW-161426. This is
    a READER: it performs no act, orders nothing, and changes no axis. What it
    answers is the one question an owner settling integration capacity has to
    ask about a member that was cancelled without ever running -- and the only
    honest answers are this proof or a refusal.

    WHY IT IS NOT `finalize_quiescent_assignment`. That ending requires an
    attached runtime and a terminal worker disposition, because it is about a
    runtime that existed. Here none ever did, and inventing one -- or reading
    "no runtime is attached" as "no runtime exists" -- is exactly the
    fabricated quiescence this Work forbids.

    THE SIX FACTS, and every one of them is required:

    1. the attempt's own FIXED assignment, held by this session's participant;
    2. this attempt's own committed cancellation intent, at the derived
       identity, `committed` rather than merely present;
    3. the execution axis carrying `cancel-requested`. THIS, and not the
       intent, is the fact that matters: `request_cancellation` journals its
       intent and fences the Authority BEFORE `_order_quiescence` writes the
       axis, so an interrupted cancellation leaves an attempt that a later
       start would still be allowed to take. The axis is what
       `request_runtime_start` refuses against, and `cancel-requested` has no
       transition back to `not-started` or `start-requested`;
    4. no attached runtime;
    5. no COMMITTED `runtime.start` for this exact assignment. The axis alone
       is not enough: `ControlStore.transact` replays a committed operation and
       returns its recorded answer WITHOUT running the action, so a start that
       committed before the cancellation could still reach its adapter. Whether
       the adapter was actually called is a question the journal cannot answer,
       so a committed start refuses this proof either way;
    6. and the Authority no longer holding that exact assignment live.

    Anything unknown, mismatched or refused is a refusal, and a refusal means
    the capacity stays held. That is the conservative direction on purpose.
    """
    # THE STORE'S FACTS IN ONE SNAPSHOT, so the axis, the runtime and the two
    # journal rows cannot be read from four different instants. The Authority
    # is asked AFTERWARDS rather than inside it: this boundary is a read
    # transaction on the local store, and holding it open across a remote call
    # would be a lock waiting on somebody else's network.
    with store.snapshot():
        attempt = _require_attempt(store, attempt_id)
        assignment = _fixed_assignment(attempt)
        if assignment is None:
            raise ContractRefusal(
                "refused", "precondition",
                f"attempt {name_value(attempt_id)} has no fixed assignment; "
                f"there is no generation that could have been fenced")
        if assignment["participant"] != port.participant:
            raise ContractRefusal(
                "refused", "capability",
                f"this session acts for {name_value(port.participant)} and "
                f"attempt {name_value(attempt_id)} is assigned to "
                f"{name_value(assignment['participant'])}")
        cancel_operation_id = _cancel_operation_id(attempt)
        authority_operation_id = _authority_cancel_operation_id(attempt)
        intent = store.operation_record(cancel_operation_id)
        if intent is None or intent["state"] != "committed" \
                or intent["kind"] != "attempt.cancel":
            raise ContractRefusal(
                "refused", "precondition",
                f"attempt {name_value(attempt_id)} has no committed "
                f"cancellation at {name_value(cancel_operation_id)}; an "
                f"intent nobody committed is not a cancellation")
        # AND IT IS THIS ATTEMPT'S CANCELLATION, not merely a committed row
        # with a familiar kind at a key this attempt derives. Review
        # 2026-09-13T15:38:01Z [P1]: the first form checked the key, the state
        # and the kind and related NONE of the record to the attempt, the fixed
        # assignment or the Authority identity -- so a well-formed row naming a
        # foreign attempt and a foreign generation proved this one.
        #
        # THE RECORD IS COMPARED AGAINST WHAT THIS ATTEMPT WOULD HAVE WRITTEN.
        # The retained result is the cancellation intent document, and its
        # three identity members are derivable here; the reason is not, so it
        # is taken FROM the record and then used to recompute the canonical
        # signature. A record that agrees on every member but was signed over
        # different operands is not this act either.
        # THE JOURNAL HANDS BACK THE TEXT IT STORED, byte-stable, because a
        # replay reproduces those exact bytes rather than a re-encoding. So the
        # document is decoded here and compared as a VALUE; comparing bytes
        # would be comparing the writer's separators.
        try:
            recorded = json.loads(intent["result"])
        except (TypeError, ValueError):
            recorded = None
        if type(recorded) is not dict:
            raise ContractRefusal(
                "refused", "precondition",
                f"the cancellation recorded at {name_value(cancel_operation_id)} "
                f"retained no intent document; there is nothing to relate to "
                f"attempt {name_value(attempt_id)}")
        expected_intent = documents.cancel_intent(
            attempt_id=attempt_id, assignment=assignment,
            authority_operation_id=authority_operation_id,
            reason=recorded.get("reason"))
        if recorded != expected_intent:
            # WHICH MEMBER, and not "a dict and a dict" -- `_differing` reports
            # the parts of an ASSIGNMENT and this is an intent document, so the
            # disagreement is named here in the same spirit.
            parts = "; ".join(
                f"{member} {name_value(recorded.get(member))} where this "
                f"attempt names {name_value(expected_intent[member])}"
                for member in sorted(expected_intent)
                if recorded.get(member) != expected_intent[member])
            raise ContractRefusal(
                "refused", "precondition",
                f"the cancellation recorded at {name_value(cancel_operation_id)} "
                f"names {parts}; a committed intent is evidence about the "
                f"attempt and generation it actually names")
        expected_signature = manager_signature(
            "attempt.cancel",
            {"attempt_id": attempt_id, "expect": assignment,
             "authority_operation_id": authority_operation_id,
             "reason": recorded.get("reason")})
        if intent["signature"] != expected_signature:
            raise ContractRefusal(
                "refused", "precondition",
                f"the cancellation recorded at {name_value(cancel_operation_id)} "
                f"carries a signature this attempt's own operands do not "
                f"produce; its record was written over something else")
        observed = attempt["execution_runtime"]
        if observed != "cancel-requested":
            raise ContractRefusal(
                "refused", "precondition",
                f"attempt {name_value(attempt_id)} execution is "
                f"{name_value(observed)}; the cancellation observation is "
                f"what a later start is refused against, and this attempt "
                f"does not carry it")
        if attempt["runtime_id"] is not None:
            raise ContractRefusal(
                "refused", "precondition",
                f"attempt {name_value(attempt_id)} has runtime "
                f"{name_value(attempt['runtime_id'])} attached; a runtime that "
                f"exists is ended through its own explicit finalization with "
                f"actual exclusion evidence")
        start_operation_id = _start_operation_id(attempt)
        started = store.operation_record(start_operation_id)
        if started is not None and started["state"] == "committed":
            raise ContractRefusal(
                "refused", "precondition",
                f"attempt {name_value(attempt_id)} committed a runtime start "
                f"at {name_value(start_operation_id)}; a committed start "
                f"replays without re-running its action, so this attempt is "
                f"reconciled through its runtime owners rather than proved "
                f"never to have started")
    # AND THE AUTHORITY'S OWN ANSWER, POSITIVELY. The fence is its act, not
    # this manager's, so the manager's journal is not evidence of it.
    #
    # Review 2026-09-13T15:38:01Z [P1]: the first form asked only whether this
    # assignment was STILL live and accepted ABSENCE as proof of a fence. A
    # Work that never held one, a projection that could not answer and a
    # generation somebody else ended are all absence, and none of them is this
    # cancellation. Absence is not evidence.
    #
    # THE POSITIVE READ IS THE WORK'S OWN PROJECTION. `project_work` already
    # carries `fenced_generations`, each entry naming the generation, the cause
    # and the reason, and it is an existing port wrapper -- so the accepted
    # fact is established without a new Authority boundary. (`operation_record`
    # and `operation_result` exist on the session and are NOT wrapped by the
    # port; reaching past the port for them would be exactly the private-session
    # bypass this reader must not perform, and the missing wrapper is reported
    # rather than taken.)
    work_id = assignment["work_ref"]["work_id"]
    projection = port.project_work(work_id)
    if projection is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"the authority projects no Work {name_value(work_id)}; there is "
            f"no fence to read")
    # THE PROJECTION IS BOUND TO THE WORK THIS ASSIGNMENT NAMES, and to its
    # Authority. Review 2026-09-13T15:47:57Z [P1]: the first form compared the
    # authority and not the Work, and `project_work` treats `work_id` as an
    # UNREAD optional member -- so a projection naming another Work, or naming
    # none at all, established this one's fence. GENERATIONS ARE LOCAL TO A
    # WORK: another Work in the same Authority may have generation 1 fenced
    # while this one has no fence whatever.
    if projection["authority_uuid"] != assignment["work_ref"]["authority_uuid"]:
        raise ContractRefusal(
            "integrity", "schema",
            f"the projection of {name_value(work_id)} names authority "
            f"{name_value(projection['authority_uuid'])} and this assignment "
            f"names {name_value(assignment['work_ref']['authority_uuid'])}")
    projected = projection.get("work_id")
    boundaries.identity(projected, "the projection's Work")
    if projected != work_id:
        raise ContractRefusal(
            "integrity", "schema",
            f"the authority projected Work {name_value(projected)} and this "
            f"assignment names {name_value(work_id)}; a fence is a fact about "
            f"one Work's own generations")
    generation = assignment["generation"]
    fenced = _owned_fences(projection.get("fenced_generations"), work_id)
    named = [one for one in fenced if one["generation"] == generation]
    if not named:
        raise ContractRefusal(
            "refused", "precondition",
            f"the authority has not fenced generation "
            f"{name_value(generation)} of {name_value(work_id)}; the "
            f"generations it names fenced are "
            f"{name_value(sorted(one['generation'] for one in fenced))}")
    # AND IT IS NOT STILL THE LIVE ONE. A fence that ended this generation and
    # a live assignment carrying it are contradictory answers from one owner;
    # the conservative reading of a contradiction is a refusal.
    live = port.assignment_of(work_id,
                              assignment["work_ref"]["authority_uuid"])
    if live is not None and live == assignment:
        raise ContractRefusal(
            "integrity", "schema",
            f"the authority reports generation {name_value(generation)} of "
            f"{name_value(work_id)} both fenced and live")
    return documents.fenced_before_start(
        state=documents.FENCED_BEFORE_START, attempt_id=attempt_id,
        assignment=assignment, cancel_operation_id=cancel_operation_id,
        authority_operation_id=authority_operation_id,
        execution_runtime=observed)


def _order_quiescence(store, agent, adapter, attempt_id, assignment,
                      operation_id):
    """Order the AGENT cancelled and then the runtime stopped -- and never claim
    either of them happened.

    Review [P1] in the frozen host: it discarded the adapter's answer and
    reported `stopped: true` whenever the call RETURNED. Reaching a boundary is
    not evidence of its effect, so the manager reports what it KNOWS -- that it
    ordered the acts -- and passes each settlement through uninterpreted.
    Positive quiescence arrives as an OBSERVATION or not at all.

    The axis is announced only where the transition map declares
    `cancel-requested` from where the runtime actually is. The stop ORDER is
    still re-issued in flight, under the same operation identity: an order that
    may have been lost must be repeatable, and the identity is what keeps the
    repeat one act rather than two.
    """
    attempt = _require_attempt(store, attempt_id)
    # Cancellation has already fenced this exact assignment at the Authority.
    # A governed launch binds its container before the attempt attaches it; that
    # interval still has a known writer. Resolve it from the token owner's
    # execution/start-operation binding, never from caller-supplied identity.
    # W333486: THE GOVERNED GENERATION IS NAMED IN THIS SCOPE because the
    # cessation records below are keyed on it -- cancellation is a SECOND
    # terminating component and carries its own operation identity and its own
    # typed outcome, so a composed cause does not answer `unknown` for an
    # attempt that cancellation actually ended.
    from . import failure_cause
    domain = None
    generation = None
    runtime_id = attempt["runtime_id"]
    if attempt["workspace_device"] is not None and attempt["workspace_inode"] is not None:
        from . import tokens
        domain = tokens.domain_of("workspace", tokens.workspace_identity(attempt))
        generation = tokens.generation_of(store, domain, execution=attempt_id, operation=_start_operation_id(attempt))
        if generation is not None:
            token = tokens.token_of(store, domain, generation)
            bound = token["container"]
            if runtime_id is not None and bound is not None and bound != runtime_id:
                # W341357 R2: THE RECORDER'S ANSWER IS CARRIED ON THE
                # REFUSAL. The return was dropped, so a journal that could
                # not write this manager's own typed fact raised exactly the
                # ordinary refusal and nothing said the fact was lost. The
                # pair and the message leave unchanged; nothing is ordered
                # either way, which is what this refusal protects.
                reported = failure_cause.record_cessation_outcome(
                    store, attempt_id, component="cancellation",
                    generation=generation, runtime_id=bound,
                    correlation_id=operation_id, effects=(),
                    outcome="identity-mismatch",
                    category="runtime-observation", code="identity-mismatch")
                raise failure_cause.carry_degradation(
                    ContractRefusal("runtime-observation", "identity-mismatch",
                                    "the attempt and its token name different runtimes; cancellation cannot choose another execution"),
                    reported)
            if runtime_id is None and not token["returned"]:
                runtime_id = bound
    current = attempt["execution_runtime"]
    if "cancel-requested" in TRANSITIONS["execution_runtime"][current]:
        observe(store, attempt_id=attempt_id, axis="execution_runtime",
                value="cancel-requested")
    if runtime_id is None:
        # W333486: FENCED BUT NOT ORDERED, as the typed fact it is. The
        # Authority fence is held and no identity resolved, so nothing was
        # ordered and nothing ceased -- and an unresolved launch is not proof
        # of cessation.
        # W341357 R2: carried onto the document. `diagnostic_degradation`
        # is declared OPTIONAL on `quiescence.not-ordered` for exactly the
        # reason it already was on `quiescence.ordered`, so an ordinary
        # answer is byte-for-byte what it was and `ordered: false` still
        # means the fence is held and nothing was ordered.
        reported = failure_cause.record_cessation_outcome(
            store, attempt_id, component="cancellation",
            generation=generation, runtime_id=None,
            correlation_id=operation_id, effects=(),
            outcome="fenced-not-ordered")
        return failure_cause.carry_degradation(
            documents.quiescence_not_ordered(
                ordered=False,
                why=f"attempt {name_value(attempt_id)} has no attached or token-bound runtime identity; "
                    f"the assignment is fenced but an unresolved launch is not proof of cessation"),
            reported)
    if current == "destroyed":
        return documents.quiescence_not_ordered(
            ordered=False,
            why=f"attempt {name_value(attempt_id)} observed "
                f"{name_value(attempt['runtime_id'])} destroyed; there is "
                f"nothing left to cancel or stop")
    # THE AGENT FIRST, then the runtime. An agent told to stop after its runtime
    # is already going away never hears the order, and the whole point of asking
    # it is the cooperative shutdown a kill does not give. Both receive the
    # MANAGER's operation identity, so each side settles the same act.
    #
    # A FAILED COOPERATIVE REQUEST DOES NOT VETO THE STOP. Review [P1]: a
    # throwing agent left the function before the stop was reached, and the
    # authority had ALREADY fenced and ended the assignment -- so an unreachable
    # provider left a fenced runtime running indefinitely. Persistent agent
    # unreachability is a REASON to stop the runtime, not a reason to leave it
    # alone.
    #
    # PRESENCE IS ITS OWN FACT: a sentinel list rather than `None`, because
    # `None` is a value a boundary can legitimately raise and a value that also
    # means absence cannot carry presence.
    agent_failure = []
    agent_settlement = None
    # W333486: THE INTENT IS DURABLE BEFORE EITHER BOUNDARY IS CROSSED, under
    # the runtime resolved from the token and the manager's own operation
    # identity -- the same one both sides are handed, so each settles the same
    # act and a later reader joins them.
    # review340349 item 3: AND IT RAISES WHEN NOTHING COULD BE MADE DURABLE,
    # so neither boundary is crossed without a record of this manager having
    # ordered it. Refusing here leaves the assignment FENCED and its runtime
    # not ordered stopped, which is the typed `fenced-not-ordered` state this
    # path already answers elsewhere rather than an invented one -- and it
    # weakens no fence and no cleanup, because it happens before both.
    reported = failure_cause.ensure_cessation_intent(
        store, attempt_id, component="cancellation", generation=generation,
        domain=domain, launched=True, runtime_id=runtime_id,
        correlation_id=operation_id)
    issued = []
    try:
        agent_settlement = agent.cancel({
            "attempt_id": attempt_id, "assignment": assignment,
            "runtime_id": runtime_id, "operation_id": operation_id})
    except BaseException as failure:
        agent_failure.append(failure)
    else:
        issued.append("agent-cancel")
    try:
        runtime_settlement = adapter.stop({
            "runtime_id": runtime_id, "operation_id": operation_id})
    except BaseException as failure:
        # W333486: A KNOWN TYPED ENGINE FAILURE IS NOT AN UNKNOWN. The typed
        # pair is recorded where there is one and the category is the generic
        # `engine-unavailable` where the boundary raised something untyped;
        # the cessation stays explicitly unknown either way, and no message
        # reaches the record.
        # W341357 R2: AND THE RECORDING ANSWER IS CARRIED ON WHATEVER
        # LEAVES. The intent is durable, both boundaries were reached, and
        # this KNOWN typed engine failure is the thing the record exists for
        # -- so a journal that could not take it is reported rather than
        # stepped over. `reported` already holds the intent's own sentence.
        reported += failure_cause.record_cessation_outcome(
            store, attempt_id, component="cancellation",
            generation=generation, runtime_id=runtime_id,
            correlation_id=operation_id, effects=issued,
            outcome=("stop-failed" if isinstance(failure, ContractRefusal)
                     else "engine-unavailable"),
            category=getattr(failure, "category", None),
            code=getattr(failure, "code", None))
        # Both boundaries failed. Neither is allowed to hide the other, and
        # choosing between them would be this boundary deciding which failure
        # the caller is entitled to see.
        #
        # NEITHER HIDES THE LOSS EITHER, and the group is where it belongs
        # when there are two: the degradation is about the act, not about one
        # of the two boundaries that refused it.
        if agent_failure:
            raise failure_cause.carry_degradation(
                ExceptionGroup(
                    f"neither the agent nor the runtime accepted cancellation "
                    f"for attempt {attempt_id}",
                    [agent_failure[0], failure]),
                reported) from None
        raise failure_cause.carry_degradation(failure, reported)
    issued.append("stop")
    if agent_failure:
        # THE STOP CROSSED AND THE AGENT DID NOT. Recorded before the agent's
        # failure is re-raised, because what this manager ordered is a fact
        # independent of which boundary went wrong.
        # W341357 R2: carried on the agent's own failure as it is re-raised.
        # What this manager ordered is a fact independent of which boundary
        # went wrong, and so is whether that fact reached disk.
        reported += failure_cause.record_cessation_outcome(
            store, attempt_id, component="cancellation",
            generation=generation, runtime_id=runtime_id,
            correlation_id=operation_id, effects=issued, outcome="ordered")
        raise failure_cause.carry_degradation(agent_failure[0], reported)
    # W333486: ORDERED IS ORDERED AND NOTHING MORE. Both boundaries accepted
    # the act; neither answer is evidence that the runtime ceased, so the
    # outcome is `ordered` and its cessation is explicitly unknown. Positive
    # quiescence arrives as an OBSERVATION or not at all.
    reported += failure_cause.record_cessation_outcome(
        store, attempt_id, component="cancellation", generation=generation,
        runtime_id=runtime_id, correlation_id=operation_id, effects=issued,
        outcome="ordered")
    # review340349 item 3: BOTH BOUNDARIES CROSSED AND THE ACCOUNT MAY NOT
    # HAVE REACHED DISK. Reported beside the settlements rather than stepped
    # over, and only when something failed, so an ordinary cancellation's
    # document is exactly what it was.
    #
    # W341357 R2: through the contract's own owner, which is now the one
    # place this member is written and the one place it is bounded. The two
    # near-identical constructions this replaced were one document built
    # twice, and the member list of the answer depended on which branch ran.
    #
    # ORDERED, not done. Each settlement is passed through as the boundary gave
    # it, un-summarized: the manager has no basis for turning either into a fact
    # about the world, and normalizing "returned nothing" into "returned null"
    # is a smaller version of the same mistake.
    return failure_cause.carry_degradation(
        documents.quiescence_ordered(
            ordered=True, runtime_id=runtime_id,
            agent_settlement=agent_settlement,
            runtime_settlement=runtime_settlement),
        reported)


# -- step 4: finalizing an assignment that is ALREADY QUIESCENT ---------------
#
# W61984. THE INTERVAL NOTHING OWNED. A worker answers one of the four terminal
# dispositions, the exact execution runtime is positively observed `quiescent`,
# and the assignment is still LIVE at the authority -- so it holds the
# participant's global claim slot, and `intake.authorize_cleanup` correctly
# refuses to end a runtime whose assignment the authority still believes is
# executing. W52821 run5b sat in exactly that state.
#
# WHY `request_cancellation` IS NOT THAT OPERATION, and why it is unchanged.
# Its order -- fence, ask the agent, stop the runtime -- is right for a
# cancellation that INITIATES quiescence, and `test_attempts` pins it. Reused
# after the worker conversation has ended it would add two fallible external
# acts restating a fact this manager already holds durably, and either of them
# can fault AFTER the authority has fenced.
#
# WHAT THIS DOES, AND EXACTLY THIS. It journals one operator decision, derives
# the fixed assignment, the runtime identity and the recorded disposition from
# this manager's own row, and calls the SAME exact authority fence. It makes no
# agent call and no runtime call -- it takes neither capability, so it cannot
# -- and it decides nothing about output, intake, retention, verification,
# review, approval, integration or cleanup. Freeing the claim slot is not
# accepting the proposal, and the Work stays behind
# `runtime-quiescence:<generation>` until POSITIVE absence, which quiescence
# never is.

# How far an operator's own sentence travels onto a durable surface. Prose in a
# journalled signature is durable, and an unbounded operand is an unbounded
# durable write.
MAX_FINALIZATION_REASON = 2000


def _finalize_operation_id(attempt):
    """The ONE finalization identity for an attempt's exact generation.

    Derived from the attempt and its assignment -- and deliberately not from
    the reason, the runtime or the disposition. Those ride the SIGNATURE, so a
    second decision naming a different reason COLLIDES against this identity
    instead of committing a second finalization of one attempt.
    """
    return "attempt.finalize-quiescent:" + digest({
        "attempt_id": attempt["runtime_attempt_id"],
        "assignment": _fixed_assignment(attempt),
    })[len("sha256:"):]


def finalization_record_of(store, attempt_id):
    """09V: the committed finalization decision of this attempt's exact generation (`finalize_quiescent_assignment`),
    or `None`. A read."""
    record = store.operation_record(_finalize_operation_id(_require_attempt(store, attempt_id)))
    return None if record is None or record["state"] != "committed" else record


def _authority_finalize_operation_id(attempt):
    """The AUTHORITY's own effectively-once identity for this fence.

    DISTINCT FROM ALL THREE of the decision above, `attempt.cancel:*` and
    `authority.abandon-fence:*`. §4.2: success at one boundary does not imply
    success at the other, and a finalization must not be able to replay a
    cancellation's or an abandonment's authority act -- four identities because
    they are four acts.
    """
    return "authority.finalize-quiescent:" + digest({
        "attempt_id": attempt["runtime_attempt_id"],
        "assignment": _fixed_assignment(attempt),
    })[len("sha256:"):]


def finalize_quiescent_assignment(store, port, *, attempt_id, reason,
                                  govern=None, cessation=None):
    """End the exact live assignment of an already-quiescent attempt.

    CALLING THIS IS THE OPERATOR'S DECISION. There is no deadline, no timer and
    no clock: a terminal worker disposition is not by itself a decision to end
    the assignment, and the specification keeps an `unable` result waiting for
    an explicit pass, release or close. Nothing in this manager calls this on a
    worker's behalf.

    EVERY OPERAND BUT THE ATTEMPT AND THE REASON IS DERIVED. The four-part
    assignment, the exact runtime identity and the recorded terminal
    disposition come off this manager's own row, so a caller cannot name an
    assignment, a generation or a runtime the manager did not fix.

    THE ORDER, and each step is the next one's precondition:

      1. own the two operands and the participant binding, and refuse an
         attempt with no fixed assignment or no attached runtime -- before any
         durable write and long before the authority is asked;
      2. commit or replay the decision, with the two MUTABLE facts -- a
         terminal disposition and a positively quiescent exact runtime --
         decided INSIDE that write, because "check then commit" is two acts;
      3. read the committed record back as the authorization and fence the
         exact generation with ITS values, so a resumed call reissues the same
         authority act rather than a freshly recomposed one.

    AND NOTHING FOLLOWS. `request_cancellation` continues past its fence to the
    agent and the runtime; this returns. The retained output stays frozen and
    in custody, pending an explicit retention decision, and the runtime stays
    where it is for the existing exact cleanup to prove absent.
    """
    if govern is not None:
        boundaries.capability(getattr(govern, "release", None), "the resource governor's release")
        # W384870 B5 (review 2026-11-18T02-51-35Z): THE EVIDENCE IS OWNED WITH
        # THE OTHER OPERANDS, before any durable write and before the authority
        # is asked -- step 1 of the order above. This shape fault used to be
        # noticed only at the release, after the decision was committed and the
        # generation fenced, so a governed call without its observer's evidence
        # ended the assignment and then refused, leaving the resource held.
        if cessation is None:
            raise ContractRefusal(
                "refused", "precondition",
                f"finalizing attempt {name_value(attempt_id)} under resource "
                f"governance requires the cessation observed for its runtime; this "
                f"manager does not invent a termination or the absence of writers")
    boundaries.identity(attempt_id, "a runtime attempt id")
    reason = boundaries.text(reason, "a finalization reason")
    # A BLANK SENTENCE IS A DECISION NOBODY MADE, on the rule `abandon_attempt`
    # states: calling this operation IS the operator's declaration, so the
    # account of it is not optional the way a cancellation's is.
    if not reason.strip():
        raise ContractRefusal(
            "integrity", "schema",
            "a finalization carries the operator's own reason; calling this "
            "operation IS the decision, so a blank one is a decision nobody "
            "made")
    if len(reason) > MAX_FINALIZATION_REASON:
        raise ContractRefusal(
            "integrity", "limit",
            f"a finalization reason is at most {MAX_FINALIZATION_REASON} "
            f"characters and this one is {len(reason)}; the sentence is "
            f"journalled, and an unbounded operand is an unbounded durable "
            f"write")
    attempt = _require_attempt(store, attempt_id)
    expected = _fixed_assignment(attempt)
    if expected is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} has no fixed assignment; "
            f"finalization ends an exact generation and there is none to end")
    # The session is the BINDING, exactly as it is for a cancellation. A
    # session for somebody else could otherwise end this participant's
    # assignment through this manager.
    if expected["participant"] != port.participant:
        raise ContractRefusal(
            "refused", "capability",
            f"this session acts for {name_value(port.participant)} and "
            f"attempt {name_value(attempt_id)} is assigned to "
            f"{name_value(expected['participant'])}")
    # THE RECORD NAMES THE RUNTIME WHOSE QUIESCENCE WAS ACTED ON, so an attempt
    # that never attached one has nothing for it to name. Such an attempt is
    # also one no runtime ever executed for, which is a different situation and
    # not this operation's.
    if attempt["runtime_id"] is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} has no attached runtime; this "
            f"operation finalizes an assignment whose exact runtime was "
            f"observed quiescent, and there is none to name")
    authority_operation_id = _authority_finalize_operation_id(attempt)
    record = _finalization_record(store, attempt, attempt_id, expected, reason,
                                  authority_operation_id)
    # FENCED WITH THE ADOPTED RECORD'S OWN VALUES, on the rule the abandonment
    # follows: a resumed call must reissue the SAME authority operation with
    # the SAME reason, and reading them off the committed decision is what
    # makes that true across a restart.
    #
    # NO LIVENESS PRE-CHECK. Whether this assignment is still the live one is
    # the AUTHORITY's decision, made inside its own transaction against its own
    # state; asking first and acting on the answer would be a read-then-write
    # race wearing a guard's clothes.
    fenced = port.cancel(dict(expected),
                         record["authority_operation_id"], record["reason"],
                         expected["work_ref"]["work_id"],
                         expected["work_ref"]["authority_uuid"])
    # W275774 review 15:55:27Z [P1]: THE RESOURCE IS RETURNED ONLY ONCE THE ENDING
    # HAS ACTUALLY HAPPENED, and this position is the correction.
    #
    # The previous cut released before the eligibility decision, and an independent
    # probe walked straight through it: a quiescent attempt with no terminal
    # disposition had its token released and THEN the finalization refused -- a
    # resource freed for an assignment that never ended. Eligibility here is not a
    # local precheck I can hoist; it is the AUTHORITY's decision, made in
    # `port.cancel` above. So the return goes after it.
    #
    # My earlier reasoning for the other order was that a return failing after the
    # ending would leave a resource held with nothing left to finalize. That is a
    # real risk and it is the SMALLER one, and it is bounded: the return is
    # idempotent and bound to its own execution and operation, so a later
    # finalization of the same attempt returns the same generation rather than
    # nothing or somebody else's.
    #
    # THE EVIDENCE IS THE CALLER'S, NOT THIS FUNCTION'S. The same review caught the
    # previous cut synthesizing `stopped=True` from a state column and defaulting
    # `helpers` to empty, which asserts that no writer survived rather than
    # observing it. A governed finalization must be handed the cessation its own
    # observer produced.
    if govern is not None:
        # the evidence was required at the top; here it is handed over
        govern.release(store, attempt, operation=_start_operation_id(attempt),
                       cessation=cessation)
    return documents.attempt_finalized(intent=dict(record),
                                       fenced=dict(fenced))


def _finalization_record(store, attempt, attempt_id, expect, reason,
                         authority_operation_id):
    """Commit or replay the decision, then adopt it as the authorization.

    COMMITTED BEFORE THE AUTHORITY IS ASKED, which is what makes the fence
    resumable: a crash between the two boundaries leaves a record that already
    names the one authority act to reissue, rather than an intent somebody
    remembers having formed.
    """
    operation_id = _finalize_operation_id(attempt)
    signature = manager_signature(
        "attempt.finalize-quiescent",
        {"attempt_id": attempt_id, "expect": expect,
         "runtime_id": attempt["runtime_id"],
         "worker_disposition": attempt["worker_disposition"],
         "authority_operation_id": authority_operation_id,
         "reason": reason})
    document = documents.finalize_intent(
        attempt_id=attempt_id, assignment=dict(expect),
        runtime_id=attempt["runtime_id"], decision="finalized",
        worker_disposition=attempt["worker_disposition"],
        authority_operation_id=authority_operation_id, reason=reason)
    # ONE CALL, NOT A PEEK AND A CALL. `transact` replays inside its own lock
    # and does not run the action when it does, so the fresh eligibility below
    # is decided exactly once -- on the call that actually commits -- and a
    # resumed call is not re-judged against axes that moved because this
    # decision already ran.
    committed = store.transact(
        operation_id, "attempt.finalize-quiescent", signature,
        lambda connection: _quiescent(store, attempt_id, document))
    held = adopt_finalization_record(committed)
    # EVERY MEMBER, not the ones that name the world. The RECORD is the
    # authorization, so a record written about another attempt, another
    # generation, another runtime, another disposition, another authority act
    # or another sentence does not authorize this fence.
    for member, mine in (("attempt_id", attempt_id),
                         ("assignment", expect),
                         ("runtime_id", attempt["runtime_id"]),
                         ("decision", "finalized"),
                         ("worker_disposition", attempt["worker_disposition"]),
                         ("authority_operation_id", authority_operation_id),
                         ("reason", reason)):
        if held[member] != mine:
            raise ContractRefusal(
                "integrity", "schema",
                f"the recorded finalization names {member} "
                f"{name_value(held[member])} and this ending is for "
                f"{name_value(mine)}; the record and the act it authorizes "
                f"must describe one attempt, one runtime and one decision")
    return held


def adopt_finalization_record(record):
    """THE ONE PLACE a committed finalization decision crosses back IN.

    PLAN 4bz names the store a RECEIVING trust domain, and this is the entry.
    On the call that commits, `transact` hands back this build's own document;
    on a replay after a retry, a crash or a restart it hands back whatever
    bytes SQLite kept under that operation identity. The caller cannot tell the
    two apart, so BOTH are proved here -- once, as the value enters -- against
    the closed `attempt.finalize-intent` contract. Nothing revalidates it
    afterwards: the member comparison above is a rule over an already-owned
    document rather than a second crossing.

    NAMED AND PUBLIC BECAUSE IT IS A CROSSING. A private helper's operands are
    internal values of whatever called it; this one's operand is the durable
    store's answer, and hiding a receiving entry behind a naming convention is
    how one ends up with no owner and no probe.

    Handed back as this call's own mapping, so the authorization the fence is
    issued from is a value this operation holds rather than an alias of what
    the journal returned.
    """
    held = boundaries.document(record, "a committed finalization record",
                               required=documents.FINALIZE_INTENT)
    return dict(held)


def _quiescent(store, attempt_id, document):
    """The two MUTABLE facts, read inside the write that records the decision.

    INSIDE THE TRANSACTION, because "check then commit" is two acts and an
    axis can move between them. Both refusals are ordinary and undurable, so
    the whole transaction goes back: nothing is journalled, the authority is
    never asked, and no output, custody, retention or cleanup axis is touched.
    """
    attempt = _require_attempt(store, attempt_id)
    # EVERY RECORDED TERMINAL ANSWER, and `none` is the only one refused.
    # Approver ruling 2026-09-01 item 3: a `completed` worker whose independent
    # verification failed reaches the same lifecycle state as an `unable` one,
    # and finalization is about the ASSIGNMENT rather than about which terminal
    # answer the worker gave. A worker that has not answered at all has an
    # ending of its own and is not this operation's.
    if attempt["worker_disposition"] not in schema.DISPOSITIONS:
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} worker disposition is "
            f"{name_value(attempt['worker_disposition'])}; finalization ends "
            f"the assignment of a worker that has ALREADY answered, and this "
            f"one has not")
    # `quiescent` AND NOTHING ELSE. `running` and `start-requested` say a
    # worker may still be executing; `uncertain` says this manager could not
    # see; `destroyed` and `stopping` are other endings' business. Only a
    # positive observation of the exact runtime says the thing this operation
    # is named for, and it is deliberately not upgraded to absence -- a
    # quiescent runtime still exists and satisfies no authority gate.
    retired = attempt["execution_runtime"] == "destroyed" and answered_recovery.retiring_unable(store, attempt_id)
    if attempt["execution_runtime"] != "quiescent" and not retired and not answered_recovery.permits_destroyed(store, attempt_id, attempt["execution_runtime"]):
        raise ContractRefusal(
            "refused", "precondition",
            f"attempt {name_value(attempt_id)} execution runtime is "
            f"{name_value(attempt['execution_runtime'])}; this operation "
            f"finalizes an ALREADY-QUIESCENT assignment and makes no runtime "
            f"call, so only a positively quiescent exact runtime reaches it")
    # AND IT IS STILL THE CONTAINER THE DECISION NAMES.
    if attempt["runtime_id"] != document["runtime_id"]:
        raise ContractRefusal(
            "integrity", "schema",
            f"this finalization names runtime_id "
            f"{name_value(document['runtime_id'])} and attempt "
            f"{name_value(attempt_id)} is now attached to "
            f"{name_value(attempt['runtime_id'])}; the record and the state "
            f"it was decided on must describe one runtime")
    return document


OWNER_ABSENCE_CONFIRMATION = "baton.v12.owner-absence-confirmation/1"


def confirm_owner_absence(store, adapter, *, attempt_id, confirmation):
    """OWNER RULING 2026-12-12 (Work 02U, REC-2): THE ONLY WAY AN UNCERTAIN
    RUNTIME BECOMES `destroyed`.

    `confirmation` is the owner's explicit typed act, bound to the exact
    runtime id and to the settlement preview digest the owner approved. The
    adapter is asked again, BY THAT ID, and only its positive absence answer
    is recorded -- as an observation, never inferred. Anything else refuses
    and records nothing. A runtime already recorded `destroyed` for this id
    answers unchanged, so a resumed confirmation is safe.
    """
    boundaries.capability(getattr(adapter, "observe", None),
                          "the runtime adapter's observe")
    taken = boundaries.document(confirmation, "an owner absence confirmation",
                                required=("schema", "runtime_id", "preview_digest"))
    if taken["schema"] != OWNER_ABSENCE_CONFIRMATION:
        raise ContractRefusal("integrity", "schema",
                              "an owner absence confirmation names its own schema")
    boundaries.identity(taken["runtime_id"], "a confirmed runtime id")
    boundaries.text(taken["preview_digest"], "a confirmed preview digest")
    attempt = _require_attempt(store, attempt_id)
    if attempt["runtime_id"] != taken["runtime_id"]:
        raise ContractRefusal(
            "refused", "precondition",
            f"the owner confirmed runtime {name_value(taken['runtime_id'])} absent; "
            f"attempt {name_value(attempt_id)} names {name_value(attempt['runtime_id'])}")
    if attempt["execution_runtime"] == "destroyed":
        return documents.observation(attempt_id=attempt_id, axis="execution_runtime",
                                     value="destroyed", changed=False)
    if attempt["execution_runtime"] != "uncertain":
        raise ContractRefusal(
            "refused", "precondition",
            f"an owner absence confirmation is for an uncertain runtime; attempt "
            f"{name_value(attempt_id)} is recorded {name_value(attempt['execution_runtime'])}")
    state, _, why = _observed(adapter, taken["runtime_id"])
    if state != "absent":
        raise ContractRefusal(
            "runtime-observation", "quiescence-unknown",
            f"Runtime state is UNCERTAIN: the owner confirmed runtime "
            f"{name_value(taken['runtime_id'])} absent and the engine now answers "
            f"{state} ({why}); nothing was recorded")
    moves = dict(TRANSITIONS["execution_runtime"])
    moves["uncertain"] = tuple(moves["uncertain"]) + ("destroyed",)
    connection = store._connection
    connection.execute("SAVEPOINT owner_absence")
    try:
        incarnation, source_seq = _source_identity(store, None)
        answer = _decide(store, attempt_id, "execution_runtime", "destroyed",
                         moves, incarnation, source_seq, None)
    except BaseException:
        connection.execute("ROLLBACK TO owner_absence")
        connection.execute("RELEASE owner_absence")
        raise
    connection.execute("RELEASE owner_absence")
    return answer
