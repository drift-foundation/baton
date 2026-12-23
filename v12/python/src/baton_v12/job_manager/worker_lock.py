"""Job 02Y (owner 2026-12-16): lock a worker, or every worker of one account, out of new admissions.

A lock is an operator act for an exhausted subscription or a provider outage.
Nothing here locks automatically. The lock lives in the instance's ONE Job
store journal (kind `worker.lock-control`), so it covers every team and
project the instance serves, survives restart, and replays by request id.

An account lock is recorded as an account lock: every worker whose frozen pool
identity delivers that account is locked, including one added later (an
account may be locked before its first worker exists), and unlocking the
account leaves a worker's own lock in place. A lock stops new admissions only:
live allocations finish, and the receipt names the existing `run
settle-attempt` / `run reassign-worker` commands that move one off. A lock is
not a pool generation: unlocking recomposes and recertifies nothing.

EVERY COMMAND THIS MODULE PRINTS IS PASTEABLE (02Y review round 1): the
installed executable, the instance's real selector, a request id derived from
the act it performs (so the same printed line replays rather than repeats),
real operands, shell-quoted. Where the store cannot name its instance, or no
supported command exists, the text says so instead of printing a template.

The broker and its token refresh are outside this module on purpose: it
imports no credential, broker or account code and touches no file.
"""

import json
import os
import shlex
import uuid

from ..command_line import COMMAND  # noqa: F401 -- 07Z: the one name, read as worker_lock.COMMAND
from ..contracts import ContractRefusal
from ..contracts.errors import refuse as _refuse
from ..records import read_rows
from ..worker_manager import boundaries
from .store import job_signature

KIND = "worker.lock-control"
SCHEMA = "baton.v12.worker-lock/1"
# The namespace of every request id a printed recovery command carries.
_REQUESTS = uuid.UUID("5d0f3c2e-02f9-4c51-9e0e-7a1d02e9b02e")
NO_SELECTOR = "no command is printed: this Job store is not inside an installed instance, so none can name it"


# -- printed commands -------------------------------------------------------


def executable():
    """The installed command a reader pastes: the bundle itself when frozen (07Z: `baton_v12.command_line`)."""
    from baton_v12 import command_line
    return command_line.executable()


def selector_of(store):
    """The instance.json of the instance this Job store belongs to, or None.

    An installed instance keeps its stores in `<destination>/db/` and its
    selector at `<destination>/instance.json` (`tools.instance.layout`)."""
    place = getattr(store, "database", None)
    if not place:
        return None
    stores = os.path.dirname(os.path.abspath(os.fspath(place)))
    candidate = os.path.join(os.path.dirname(stores), "instance.json")
    return candidate if os.path.basename(stores) == "db" and os.path.isfile(candidate) else None


def request_id(*key):
    """A request id derived from the act a printed command performs: fresh for
    each distinct act, the same for a re-print, so pasting twice replays."""
    return str(uuid.uuid5(_REQUESTS, "\x1f".join(str(one) for one in key)))


def line(selector, words, *key):
    """One complete shell command, or None when the instance is unknown."""
    if selector is None:
        return None
    return shlex.join([executable(), *words, "--instance", selector, "--request-id", request_id(*words, *key)])


def leave(selector, *, job, run, reason, request, tier=None):
    """THE OTHER EXIT OF A HELD OR STALLED RUN, shared by every printer
    (`tools.account_identities.cancel_exit`, the cost tier's nomination):
    `{"cancel", "replace"}`, the two complete installed commands that cancel
    Run `run` (`job cancel J --run R`, never "the current Run") and re-run
    Job `job` (`job replace-run J --expect-run R`, at `tier` when given), or
    None when no instance selector names this store."""
    if selector is None or job is None:
        return None
    from . import job_words
    command = lambda words: shlex.join([executable(), *[str(word) for word in words]])
    return dict(cancel=command(["job", "cancel", job, "--run", run, "--instance", selector, "--reason", reason]),
                replace=command(job_words.replace_run(job, run, selector, request=request, reason=reason, tier=tier)))


def _target_words(record):
    return [record["target"]] if record["scope"] == "worker" else ["--account", record["target"]]


def unlock_line(record, selector):
    """The `pool unlock` that releases exactly this lock record."""
    return line(selector, ["pool", "unlock", *_target_words(record)], record["operation_id"])


def _shown(command, words=None):
    """A printed command in backticks, or ONLY the explanation when there is none."""
    return "`" + command + "`" if command else "(" + NO_SELECTOR + ")"


# -- the journal --------------------------------------------------------------


def _records(store):
    return [json.loads(row[0]) for row in read_rows(store._connection, "operations", columns=("result",),
                                                    equal=(("kind", KIND), ("state", "committed")), order=("rowid",))]


def state(store):
    """The open locks, {"workers": {worker_id: record}, "accounts": {account: record}}, and the history."""
    history = _records(store)
    opened = {"worker": {}, "account": {}}
    for record in history:
        held = opened[record["scope"]]
        if record["action"] == "lock":
            held[record["target"]] = record
        else:
            held.pop(record["target"], None)
    return dict(workers=opened["worker"], accounts=opened["account"], history=history)


def accounts_of(worker):
    """The accounts a pool worker delivers, from its frozen identity (05C); () when unknown."""
    identity = (worker or {}).get("identity") if type(worker) is dict else None
    account = identity.get("account") if type(identity) is dict else None
    if type(account) is not str or not account:
        return ()
    return tuple(sorted(one for one in account.split(",") if one))


def _pool_workers(store):
    from .scheduler import active_pool_document
    return [one for one in active_pool_document(store).get("workers", []) if type(one) is dict]


def _known_workers(store):
    return sorted({row[0] for row in read_rows(store._connection, "pool_workers", columns=("worker_id",), distinct=True)})


def applying(store, locks=None):
    """{worker_id: [lock records that hold it]} over the active pool, worker lock first."""
    locks = locks or state(store)
    if not locks["workers"] and not locks["accounts"]:
        return {}
    held = {}
    for worker in _pool_workers(store):
        worker_id = worker["worker_id"]
        found = ([locks["workers"][worker_id]] if worker_id in locks["workers"] else []) + [
            locks["accounts"][account] for account in accounts_of(worker) if account in locks["accounts"]]
        if found:
            held[worker_id] = found
    for worker_id, record in locks["workers"].items():
        held.setdefault(worker_id, [record])
    return held


def locked(store, worker_id, locks=None):
    return applying(store, locks).get(worker_id, [])


def open_to_first(store, worker_ids):
    """084L4: THE ONE READ of which of WORKER_IDS may take a first assignment now -- unlocked (`applying`) and open
    (`admission_drain.allows_first_assignment`)."""
    from .admission_drain import allows_first_assignment
    held = applying(store)
    return {one for one in worker_ids if one not in held and allows_first_assignment(store, one)}


def describe(record):
    """'account A locked: reason (by P at T)' or 'locked: reason (by P at T)'."""
    actor = record.get("actor") or {}
    said = f"{record['reason']} (by {actor.get('participant', 'unknown')} at {record['at']})"
    return ("account " + record["target"] + " locked: " if record["scope"] == "account" else "locked: ") + said


def published(records, selector):
    """A worker's status-document view of the locks that hold it."""
    return [dict(scope=one["scope"], target=one["target"], reason=one["reason"], at=one["at"],
                 actor=(one.get("actor") or {}).get("participant"), operation_id=one["operation_id"],
                 unlock=unlock_line(one, selector))
            for one in records]


# -- recovery: what makes one worker admissible again ---------------------------


def recovery_steps(store, worker_id, selector, *, locks=None, closure=None):
    """Every command, required TOGETHER, that makes this worker take new
    admissions: each lock holding it (its own and each account's) and its
    closure. Returns (commands, why none): commands is None without a
    selector; why is "retired" for a worker with no way back."""
    from . import admission_drain
    closure = closure or admission_drain.worker_state(store, worker_id)
    if closure["retired"]:
        return [], "retired"
    if selector is None:
        return None, NO_SELECTOR
    commands = [unlock_line(record, selector) for record in locked(store, worker_id, locks)]
    if closure["closed"]:
        commands.append(line(selector, ["pool", "reopen-worker", worker_id], (closure.get("current") or {}).get("operation_id")))
    return commands, None


def reassign_target(store, stage, away_from, *, locks=None, excluded=None):
    """One eligible, open, unlocked worker the role could move to, or None."""
    from . import admission_drain, scheduler
    from . import cost_tier
    try:
        # 05Q (review r3): every hard rule, then the workers the next
        # reservation would KEEP by cost tier (the current binding set
        # aside): never an untiered, unknown or reserved-tier alternate that
        # the reservation would drop again.
        eligible = scheduler._eligible_workers(store, stage, excluded, before_tier=True)
        kept = cost_tier.fresh_choice(store, stage, eligible)
    except ContractRefusal:
        return None
    holding = applying(store, locks)
    for worker in sorted(eligible, key=lambda one: one["worker_id"]):
        if worker["worker_id"] in away_from or worker["worker_id"] in holding:
            continue
        if kept is not None and worker["worker_id"] not in kept:
            continue
        if admission_drain.allows_first_assignment(store, worker["worker_id"]):
            return worker["worker_id"]
    return None


def binding_revision(store, job_id, role):
    """The current binding's revision: the newest assignment_history row for
    this Job role (every bind, reassignment included, appends one). A
    reassignment command's request id is keyed to it, so A -> B after B -> A
    is a new act with a new id."""
    # Through the records API: status reads a detached snapshot (02Y R3).
    return max((row[0] for row in read_rows(store._connection, "assignment_history", columns=("sequence",),
                                            equal=(("job_id", job_id), ("role", role)))), default=0)


def reassign_line(store, stage, worker_id, selector, *, locks=None, excluded=None):
    """(the concrete `run reassign-worker` off `worker_id`, None) or (None, why no move exists)."""
    from . import scheduler
    role = scheduler.binding_role(store, stage["job_id"], stage["kind"])
    target = reassign_target(store, stage, {worker_id}, locks=locks, excluded=excluded)
    if target is None:
        return None, f"no open, unlocked worker can take this {role} role, so it cannot be reassigned"
    if selector is None:
        return None, NO_SELECTOR
    words = ["run", "reassign-worker", stage["job_id"], "--role", role, "--worker", target, "--expected-worker", worker_id]
    return line(selector, words, "binding-revision", binding_revision(store, stage["job_id"], role)), None


def live_on(store, worker_ids):
    """The live allocations on these workers: what a lock leaves to finish."""
    from . import scheduler, submission
    stages = {stage["stage_id"]: stage for stage in submission.stage_rows(store)}
    found = []
    for allocation in scheduler.allocation_rows(store):
        if allocation["worker_id"] in worker_ids and allocation["allocation_state"] != "released":
            stage = stages.get(allocation["stage_id"], {})
            found.append(dict(worker_id=allocation["worker_id"], run=stage.get("job_id"), phase=stage.get("kind"),
                              stage_id=allocation["stage_id"], attempt=allocation["assignment_id"],
                              state=allocation["allocation_state"], stage=stage))
    return found


def _move_off(store, item, selector, locks):
    """Two separate commands with their own request ids, in order, or why no move exists."""
    from . import scheduler
    stage = dict(item["stage"], attempt_id=item["attempt"])
    settle_words = ["run", "settle-attempt", item["run"], "--phase", item["phase"], "--attempt", item["attempt"]]
    settle = line(selector, settle_words, "settle")
    if selector is None:
        return dict(settle=None, reassign=None, next=f"left to finish on {item['worker_id']}; {NO_SELECTOR}")
    if scheduler.answer_allocation(store, item["attempt"]):
        # An addressed answer does not own the reviewer binding (review R2).
        reassign, impossible = None, "it answers a request addressed to this worker, so its role cannot be reassigned"
    else:
        reassign, impossible = reassign_line(store, stage, item["worker_id"], selector, locks=locks,
                                             excluded=scheduler.recorded_exclusions(store, stage))
    if reassign is None:
        return dict(settle=None, reassign=None,
                    next=f"left to finish on {item['worker_id']}; {impossible}: it finishes there, or waits for an unlock")
    return dict(settle=settle, reassign=reassign,
                next=f"left to finish; to move it off once its attempt has ended, run `{settle}`, then `{reassign}`")


# -- lock and unlock -----------------------------------------------------------


def _usage(action, scope, target, selector, reason=None):
    words = ["pool", action, *([target] if scope == "worker" else ["--account", target])]
    if action == "lock":
        words += ["--reason", reason or "subscription exhausted"]
    return _shown(line(selector, words, "usage"), words)


def _change(store, owner, *, operation_id, action, worker_id, account, reason, selector):
    from .admission_drain import _owner
    actor = _owner(store, owner)
    if (worker_id is None) == (account is None):
        _refuse("name exactly one worker W or one --account ACCOUNT; the forms are in `"
                + shlex.join([executable(), "pool", action, "--help"]) + "`")
    scope, target = ("worker", worker_id) if worker_id is not None else ("account", account)
    boundaries.identity(target, "a " + scope + " to " + action)
    if action == "lock":
        if type(reason) is not str or not reason.strip():
            _refuse("a lock records why; give the reason as free text: " + _usage(action, scope, target, selector))
        boundaries.text(reason, "a lock reason")
    elif reason is not None:
        _refuse("an unlock takes no --reason: " + _usage(action, scope, target, selector))
    operands = dict(action=action, scope=scope, target=target, actor=actor, reason=reason)

    def perform(connection):
        check = "`" + shlex.join([executable(), "pool", "check", "--instance", selector]) + "`" if selector else "pool check"
        if scope == "worker" and target not in _known_workers(store):
            # Never another worker as the fix: name what exists and where to look.
            _refuse(f"no worker {target} is configured in this instance's pool (workers: "
                    f"{', '.join(_known_workers(store)) or 'none'}); see {check}")
        locks = state(store)
        current = locks[scope + "s"].get(target)
        if action == "lock" and current is not None:
            _refuse(f"{scope} {target} is already {describe(current)}; to change the reason unlock it first: "
                    + _shown(unlock_line(current, selector), ["pool", "unlock", *_target_words(current)]))
        if action == "unlock" and current is None:
            through = [one for one in locked(store, target, locks) if one["scope"] == "account"] if scope == "worker" else []
            if through:
                _refuse(f"worker {target} has no lock of its own; it is held by "
                        + " and ".join(f"account {one['target']}: " + _shown(unlock_line(one, selector), ["pool", "unlock", *_target_words(one)])
                                       for one in through))
            _refuse(f"{scope} {target} is not locked, so there is nothing to unlock")
        record = dict(schema=SCHEMA, operation_id=operation_id, at=store._now(), **operands)
        after = dict(locks, **{scope + "s": dict(locks[scope + "s"])})
        if action == "lock":
            after[scope + "s"][target] = record
        else:
            after[scope + "s"].pop(target)
        affected = ([target] if scope == "worker" else
                    sorted(w["worker_id"] for w in _pool_workers(store) if target in accounts_of(w)))
        still = applying(store, after)
        record.update(workers=affected)
        if action == "unlock":
            # Unlocking one record may leave a worker held by another lock or
            # by closure: name every remaining step for each.
            record.update(still_locked=sorted(w for w in affected if still.get(w)),
                          still_held={w: steps for w in affected
                                      for steps in [recovery_steps(store, w, selector, locks=after)[0]] if steps})
        else:
            record.update(live_stages=[dict({k: v for k, v in item.items() if k != "stage"}, **_move_off(store, item, selector, after))
                                       for item in live_on(store, set(affected))])
            if scope == "account" and not affected:
                record.update(note=f"no worker delivers account {target} yet; any worker added on it is locked from the start")
            record.update(undo=_shown(unlock_line(record, selector), ["pool", "unlock", *_target_words(record)]))
        return record

    return store.transact(operation_id, KIND, job_signature(KIND, operands), perform)


def lock(store, owner, *, operation_id, worker_id=None, account=None, reason, selector=None):
    return _change(store, owner, operation_id=operation_id, action="lock", worker_id=worker_id, account=account,
                   reason=reason, selector=selector if selector is not None else selector_of(store))


def unlock(store, owner, *, operation_id, worker_id=None, account=None, selector=None):
    return _change(store, owner, operation_id=operation_id, action="unlock", worker_id=worker_id, account=account,
                   reason=None, selector=selector if selector is not None else selector_of(store))
