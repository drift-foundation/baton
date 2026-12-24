"""Job 05U (owner 2026-12-16): pause a broker account for ONE instance.

A pause conserves a subscription shared by several instances: while it is
open, this instance admits no new attempt on a worker that delivers the
account. Attempts already running finish normally, the workers stay in the
pool, and nothing is recomposed. `account resume` ends it.

The pause lives in the instance's ONE Job store journal (kind
`account.pause-control`), so it is durable across restarts, is read by the
scheduler inside its own reservation transaction (safe while the stack is
serving), replays by request id and records its actor and instant. Another
instance has another Job store and is untouched.

A pause is a WAIT, never a decision: the account exists and can free up. A
ready stage whose only candidates are paused shows WAITING with `account <A>
is paused` and the exact `account resume` command; when other candidates
exist the scheduler uses them under its unchanged rules.

Round 2 (review 2026-12-16T20-12-51Z):

- ACCOUNT is the canonical broker account. Each worker's accounts are resolved
  outside (`tools.account_identities`: deployment + registry) and FROZEN here
  (kind `account.pause-identities`), so an alias or a legacy worker cannot
  escape; a worker frozen with an unresolved mapping is held by every pause.
- An execution `scheduler.reserve` never sees (a recovery analysis, a
  derived-result judgment) passes `admit_unpooled`, one journalled act (kind
  `account.pause-admission`) ordered against the pause by the writer lock.
- `observed` is the WAITING read, over reservation's own eligibility.
- A reader is given A LIST OF CAUSES, each with its own fix (`causes`).
- No filesystem check runs inside a transaction (DESIGN DB-1): the instance
  selector is resolved by the caller before `transact` (`selector_before`).

Round 3 (review 2026-12-16T23-04-10Z; rules U1-U3):

- EVERY fresh physical attempt passes the gate, an integration preparation
  child included, even inside its parent's reservation (`admit_unpooled`).
- A REPLAY BINDS IDENTITY: the journalled admission names the role, the actual
  worker id and the canonical accounts, and a later delivery of that attempt
  under another identity is refused before anything is delivered.
- EVERY WAIT IS VISIBLE: a refused unpooled admission journals what it waits
  on (kind `account.pause-wait`, in the refusal's own transaction), and
  `held_attempts` turns the live ones into WAITING observations with the
  trusted cause and the exact resume; a wait on busy capacity names the paused
  accounts beside it (`observed`).

Round 4 (review 2026-12-16T23-54-04Z; rules U2' and U4'):

- ONE SELECTION, PROVEN PER DELIVERY. An attempt's canonical account
  selection is decided once and journalled (`admission_of`: the admission of
  an unpooled attempt, the reservation of a pooled one). EVERY delivery asks
  the gate again with the worker's mapping as the registry resolves it then,
  and the credential it materializes is bound to the journalled accounts. No
  launch intent skips this: only a runtime the control store already holds
  (positive delivery evidence) is not asked, because nothing is delivered to
  it again.
- DURABLE, SELF-CLEARING DIAGNOSTICS. Every gate refusal, a pause or a changed
  mapping, before or after dispatch, is journalled with proven non-delivery
  and shown as WAITING with the expected and the actual identity and the
  remedy (`held_attempts`); the next pass journals its clearance before it
  delivers (`undelivered` is the proof the recovery pass continues on).

The broker is outside this module on purpose: it imports no credential,
broker or registry code and touches no file.
"""

import hashlib
import json
import re

from ..contracts import ContractRefusal, digest
from ..contracts.errors import refuse as _refuse
from ..contracts.errors import MESSAGE_LIMIT, name_value
from ..records import read_rows
from ..worker_manager import boundaries
from . import worker_lock
from .store import job_signature

KIND = "account.pause-control"
SCHEMA = "baton.v12.account-pause/1"
IDENTITIES_KIND = "account.pause-identities"
ADMISSION_KIND = "account.pause-admission"
WAIT_KIND = "account.pause-wait"
CAPACITY = "Waiting for worker capacity"
# Every kind a read of the pause needs whole, whatever Job the read is scoped to.
KINDS = (KIND, IDENTITIES_KIND)


# -- the journal --------------------------------------------------------------


def _records(store, kind=KIND):
    return [json.loads(row[0]) for row in read_rows(store._connection, "operations", columns=("result",),
                                                    equal=(("kind", kind), ("state", "committed")), order=("rowid",))]


def state(store):
    """The open pauses {account: record}; a request that changed nothing opens and ends none."""
    paused = {}
    for record in _records(store):
        if not record.get("changed"):
            continue
        if record["action"] == "pause":
            paused[record["account"]] = record
        else:
            paused.pop(record["account"], None)
    return paused


def _pool_workers(store):
    from .scheduler import active_pool_document
    try:
        return [one for one in active_pool_document(store).get("workers", []) if type(one) is dict]
    except ContractRefusal:
        return []


# -- frozen canonical account identities (round 2) -----------------------------
#
# A worker's pool identity names its credential-source REFERENCE, which may be
# an alias of the broker account, and a worker composed without a provider
# contract has no pool identity at all. So the canonical broker accounts each
# worker delivers are resolved outside the store (deployment + registry, by
# `tools.account_identities`) and FROZEN here, in the journal, by the serving
# deployment when it composes and by a fresh `account pause`. The pool
# document is not touched, so no pool generation moves.


def identities(store):
    """{worker_id: {"accounts": [...], "unresolved": [...]}}: each worker's newest frozen mapping."""
    held = {}
    for record in _records(store, IDENTITIES_KIND):
        held.update(record["workers"])
    return held


def record_identities(store, mapping, *, source):
    """Freeze the mappings that differ from what is recorded; an unchanged mapping writes nothing.

    A worker with no credential mapping and no record is left to its pool
    identity (nothing to freeze). Returns the journalled record or None."""
    current = identities(store)
    # Owner ruling 2026-12-24: and each broker login's full source identity, when the resolver names it (`logins`).
    changed = {worker_id: dict(accounts=sorted(one["accounts"]), unresolved=list(one["unresolved"]),
                               **({"logins": sorted(list(login) for login in one["logins"])} if one.get("logins") else {}))
               for worker_id, one in sorted(mapping.items())}
    changed = {worker_id: one for worker_id, one in changed.items()
               if current.get(worker_id) != one and (worker_id in current or one["accounts"] or one["unresolved"])}
    if not changed:
        return None
    operands = dict(workers=changed, after=len(_records(store, IDENTITIES_KIND)))
    operation_id = "account-pause-identities:" + digest(operands)[7:]

    def perform(connection):
        return dict(schema=SCHEMA, operation_id=operation_id, at=store._now(), source=source, workers=changed)

    try:
        return store.transact(operation_id, IDENTITIES_KIND, job_signature(IDENTITIES_KIND, operands), perform)
    except ContractRefusal as refusal:
        if refusal.code != "operation-collision":
            raise
        return None  # a concurrent publisher froze another change first; the next publication reconciles


def _delivered(worker, mapping):
    """(canonical accounts, unresolved mappings) of one pool worker: its frozen
    mapping, else its pool identity's account references (05C)."""
    held = mapping.get(worker["worker_id"])
    if held is not None:
        return tuple(held["accounts"]), list(held["unresolved"])
    return worker_lock.accounts_of(worker), []


def workers_of(store, account):
    """The active pool's workers that deliver this account."""
    mapping = identities(store)
    return sorted(worker["worker_id"] for worker in _pool_workers(store) if account in _delivered(worker, mapping)[0])


def unresolved(store):
    """{worker_id: [unresolved mappings]} over the active pool."""
    mapping = identities(store)
    return {worker["worker_id"]: found for worker in _pool_workers(store) for found in [_delivered(worker, mapping)[1]] if found}


def applying(store, paused=None):
    """{worker_id: [pause records that hold it]} over the active pool.

    FAIL CLOSED: a worker whose credential mapping could not be resolved to a
    broker account is held by every open pause, because it may deliver any."""
    paused = state(store) if paused is None else paused
    if not paused:
        return {}
    mapping = identities(store)
    held = {}
    for worker in _pool_workers(store):
        accounts, unknown = _delivered(worker, mapping)
        found = ([paused[account] for account in sorted(paused)] if unknown
                 else [paused[account] for account in accounts if account in paused])
        if found:
            held[worker["worker_id"]] = found
    return held


# -- what a reader is told ------------------------------------------------------


def resume_line(record, selector):
    """The `account resume` that ends exactly this pause, or None when the instance is unknown."""
    return worker_lock.line(selector, ["account", "resume", record["account"]], record["operation_id"])


def describe(record):
    """'account A is paused (by P at T)', with the recorded reason when one was given."""
    actor = record.get("actor") or {}
    return (f"account {record['account']} is paused (by {actor.get('participant', 'unknown')} at {record['at']}"
            + (f": {record['reason']}" if record.get("reason") else "") + ")")


def published(records, selector):
    """The status-document view of pause records."""
    return [dict(account=one["account"], at=one["at"], actor=(one.get("actor") or {}).get("participant"),
                 reason=one.get("reason"), operation_id=one["operation_id"], resume=resume_line(one, selector))
            for one in records]


def report(store, selector=None):
    """Instance-wide view: {"accounts": [published + workers], "workers": {worker_id: [published]}}."""
    paused = state(store)
    selector = selector if selector is not None else worker_lock.selector_of(store)
    holding = applying(store, paused)
    accounts = [dict(one, workers=sorted(worker for worker, records in holding.items()
                                         if any(record["account"] == one["account"] for record in records)))
                for one in published([paused[account] for account in sorted(paused)], selector)]
    return dict(accounts=accounts, workers={worker: published(records, selector) for worker, records in holding.items()})


def _distinct(records):
    found = {record["account"]: record for record in records}
    return [found[account] for account in sorted(found)]


def causes(records, unknown, selector):
    """THE LIST OF CAUSES a reader is shown, each with its own remedy.

    One entry per paused account (`fix` is its exact `account resume`, or
    None when no installed instance can name it), then one per worker held
    only because its credential mapping is unresolved (`fix` as frozen by the
    resolver). Renderers show every cause and never join two fixes."""
    found = [dict(kind="account-paused", reason="account " + one["account"] + " is paused", detail=describe(record),
                  fix=one["resume"], pause=one)
             for record, one in zip(_distinct(records), published(_distinct(records), selector))]
    for worker_id, entries in sorted(unknown.items()):
        for entry in entries:
            found.append(dict(kind="account-unresolved", worker=worker_id,
                              reason=f"worker {worker_id} has an unresolved credential mapping",
                              detail=(f"worker {worker_id} maps credential reference {entry.get('reference')}, which is not "
                                      f"resolved to a broker account ({entry.get('why')}), so every paused account holds it"
                                      # U4: no proven command means saying so, with what to do instead.
                                      + ("" if entry.get("fix") else "; no supported command resolves it: "
                                         + (entry.get("advice") or "recompose the worker on a registered account"))),
                              fix=entry.get("fix")))
    return found


def _sentence(found):
    said = []
    for cause in found:
        if cause["kind"] == "account-paused":
            said.append(cause["detail"] + "; resume it with " + ("`" + cause["fix"] + "`" if cause["fix"] else
                        "`account resume " + cause["pause"]["account"] + "` (" + worker_lock.NO_SELECTOR + ")"))
        else:
            said.append(cause["detail"] + ("; fix: `" + cause["fix"] + "`" if cause["fix"] else ""))
    return "; ".join(said)


def waiting(worker_ids, holding, unknown, selector, *, busy=(), attempt=None):
    """The WAITING observation of work a pause holds: its causes, each with its own fix.

    `busy` (round 3) names the unpaused candidates that are all occupied: the
    wait is then for capacity AND names each paused account with its resume,
    because either frees it. `attempt` (round 3) marks the wait of one
    execution that takes no pool reservation (`{attempt_id, role, worker_id}`),
    which a reader shows whatever the phase's own state is."""
    found = causes([record for worker_id in worker_ids for record in holding.get(worker_id, ())],
                   {worker_id: unknown[worker_id] for worker_id in worker_ids if worker_id in unknown}, selector)
    paused = [cause for cause in found if cause["kind"] == "account-paused"]
    lead = f"{attempt['role']} on worker {attempt['worker_id']}: " if attempt else ""
    said = [dict(kind=cause["kind"], reason=cause["reason"], detail=lead + cause["detail"], fix=cause["fix"]) for cause in found]
    reason = "; ".join(cause["reason"] for cause in paused)
    if busy:
        said.insert(0, dict(kind="capacity", reason=CAPACITY, fix=None,
                            detail="every worker that could take it now and is not paused is busy (" + ", ".join(sorted(busy)) + ")"))
        reason = CAPACITY + "; " + reason
    return _bounded_wait(dict(state="WAITING", reason=reason, detail="; ".join(one["detail"] for one in said),
                workers=sorted({*worker_ids, *busy}), paused=[cause["pause"] for cause in paused], causes=said,
                fixes=[cause["fix"] for cause in found if cause["fix"]],
                **({"attempt": dict(attempt)} if attempt else {}),
                **({} if selector is not None else {"note": worker_lock.NO_SELECTOR})))


# -- the scheduler's one admission filter -------------------------------------


def selector_before(store):
    """The instance selector, resolved BEFORE a transaction opens (DESIGN DB-1:
    no filesystem check may run while the reservation transaction is held)."""
    return worker_lock.selector_of(store)


def _candidates(store, stage, eligible, rebind):
    """The workers that could take this stage NOW by reservation's own rules,
    or None when a lock decides first (02Y: a locked bound worker is a DECISION).

    Locked workers are never candidates. A tier rebind (05C) and an addressed
    answer ignore the role binding; a bound role and an addressed answer are
    not first assignments, so closure does not stop them."""
    from . import admission_drain, scheduler
    from .native_handoffs import pending_answer_destination
    locks = worker_lock.applying(store)
    answering = pending_answer_destination(store, stage) is not None
    binding = None if answering or rebind else scheduler.role_assignment(store, stage["job_id"], stage["kind"])
    if binding and binding["worker_id"] in locks:
        return None
    eligible = [worker for worker in eligible if worker["worker_id"] not in locks]
    if binding:
        return [worker for worker in eligible
                if all(worker[key] == binding[key] for key in ("worker_id", "participant", "canonical_principal"))]
    if answering:
        return eligible
    return [worker for worker in eligible if admission_drain.allows_first_assignment(store, worker["worker_id"])]


def admissible(store, stage, eligible, *, rebind=False, selector=None):
    """`eligible` without the workers of a paused account.

    Raises the WAIT refusal when a paused worker is the only one that could
    take this stage now (its bound worker, its addressed reviewer, or every
    worker open to a first assignment). Otherwise the caller's unchanged
    rules decide over the workers left, and may legitimately wait. Runs
    inside the reservation transaction: it reads this store only, and
    `selector` was resolved by `selector_before` outside it."""
    holding = applying(store)
    if not holding or not any(worker["worker_id"] in holding for worker in eligible):
        return eligible
    candidates = _candidates(store, stage, eligible, rebind)
    held = [worker["worker_id"] for worker in candidates or () if worker["worker_id"] in holding]
    if held and len(held) == len(candidates):
        unknown = unresolved(store)
        found = causes([record for worker_id in held for record in holding[worker_id]],
                       {worker_id: unknown[worker_id] for worker_id in held if worker_id in unknown}, selector)
        _refuse(f"stage {name_value(stage['stage_id'])} is waiting, not refused for good: every worker that could "
                "take it now delivers a paused account: " + _sentence(found))
    return [worker for worker in eligible if worker["worker_id"] not in holding]


def unpaused(store, workers):
    """`workers` without those a pause holds (the ordinary capacity read's candidates)."""
    holding = applying(store)
    return [worker for worker in workers if worker["worker_id"] not in holding] if holding else workers


def _underway(store, job_id):
    """`admission_drain.job_underway` through the records API (status reads a detached snapshot)."""
    stages = [row[0] for row in read_rows(store._connection, "stages", columns=("stage_id",), equal=(("job_id", job_id),))]
    return bool(stages) and next(iter(read_rows(store._connection, "stage_allocations", columns=("stage_id",),
                                                within=(("stage_id", tuple(stages)),))), None) is not None


def _all_busy(store, workers):
    """Every one of these workers is occupied by a live reservation (the ordinary capacity wait's own test)."""
    from ..records import Records
    connection = store._connection
    live = list(connection.tables["capacity_allocations"] if isinstance(connection, Records)
                else read_rows(connection, "stage_allocations", within=(("allocation_state", ("reserved", "recovery-required")),)))
    occupied = lambda worker, row: worker["worker_id"] == row["worker_id"] or worker["canonical_principal"] == row["canonical_principal"]
    return (all(any(occupied(worker, row) for row in live) for worker in workers)
            and not any(row["allocation_state"] == "recovery-required" and occupied(worker, row) for row in live for worker in workers))


def observed(store, stage, excluded=None):
    """The WAITING observation of a ready stage a pause holds, or None.

    Round 3: also when unpaused candidates exist and every one is busy. The
    wait is then for capacity and names each paused account with its resume.

    Display only, over THE ELIGIBILITY RESERVATION USES: the recorded
    deployment exclusions, a tier rebind, an addressed answer, locks, closure
    and the drain's own rule (a stopped instance admits nothing and a drain
    holds only a Job that never dispatched, so an underway Run still waits on
    its pause and says so)."""
    paused = state(store)
    if not paused:
        return None
    from . import admission_drain, scheduler
    if admission_drain.execution_state(store)["open"]:
        return None
    if admission_drain.drain_state(store)["open"] and not _underway(store, stage["job_id"]):
        return None
    if excluded is None:
        excluded = scheduler.recorded_exclusions(store, stage)
    try:
        _, _, eligible, _, tiering = scheduler._eligible_workers(store, stage, excluded)
    except ContractRefusal:
        return None
    candidates = _candidates(store, stage, eligible, bool((tiering or {}).get("rebind")))
    holding = applying(store, paused)
    held = [worker["worker_id"] for worker in candidates or () if worker["worker_id"] in holding]
    if not held:
        return None
    free = [worker for worker in candidates if worker["worker_id"] not in holding]
    if free and not _all_busy(store, free):
        return None  # an unpaused candidate can take it now (or its capacity needs recovery): no pause holds this stage
    return waiting(held, holding, unresolved(store), worker_lock.selector_of(store),
                   busy=[worker["worker_id"] for worker in free])


# -- the gate of every delivery --------------------------------------------------


# Job 06F round 5 (class B). ONE BOUND, `bounded`, applied to each FINAL output of a credential hold after it is
# composed, never to its pieces: the `Held` message (its constructor), the journalled `advice` (`_journal_wait`), the
# WAITING observation (`_bounded_wait`, at the return of `waiting`, `_changed` and `joined`) and the printed WAITING
# line (`job_observation.wait_facts`). A text within the bound is said as it is. Past it, a value (one word of
# prose) longer than VALUE_LIMIT characters is said as its head, its tail, its length and a digest of the whole, and
# prose still past the bound is cut with a mark. A COMMAND IS NEVER CUT: every command a hold states is a structured
# exit (`exits_of`) and travels whole there; one that prose also quotes is quoted in backticks, and a backticked
# command is kept whole, or, when the commands alone do not fit, replaced whole by UNPRINTED.
VALUE_LIMIT = 256
_CUT = " [...] "
_KEPT = 128  # what a cut keeps of the END of a stretch of prose: the words that lead in to what follows it
UNPRINTED = "(a command too long to print here; it is printed whole with this hold in the Job status)"
_COMMAND = re.compile(r"(`[^`\n]+`)")
_LONG = re.compile(r"\S{%d,}" % (VALUE_LIMIT + 1))


def _shortened(word):
    """One long value as its head, its tail, its length and a digest of the whole; the punctuation of the sentence
    around it stays where it was."""
    value = word.strip("([{'\"`,;:.)]}")
    lead = word.index(value) if value else 0
    return (f"{word[:lead]}{value[:64]}...{value[-32:]} ({len(value)} characters, sha256 "
            f"{hashlib.sha256(value.encode('utf-8', 'surrogatepass')).hexdigest()[:16]}){word[lead + len(value):]}")


def bounded(text, limit=MESSAGE_LIMIT):
    """THE ONE BOUND (class B): `text`, a final output, in at most `limit` characters, every backticked command
    in it whole or not at all. Total: no text makes it raise."""
    text = str(text)
    if len(text) <= limit:
        return text
    spans = [(at % 2 == 1, part) for at, part in enumerate(_COMMAND.split(text)) if part]  # (a command, its text)
    spans = [(kept, part if kept else _LONG.sub(lambda found: _shortened(found.group()), part)) for kept, part in spans]
    while sum(len(part) for _, part in spans) > limit:
        merged = []  # adjacent stretches of prose are one stretch
        for kept, part in spans:
            if merged and not kept and not merged[-1][0]:
                merged[-1] = (False, merged[-1][1] + part)
            else:
                merged.append((kept, part))
        spans = merged
        room = limit - sum(len(part) for kept, part in spans if kept)
        prose = [len(part) for kept, part in spans if not kept]
        if not prose or room < sum(min(size, len(_CUT)) for size in prose):
            # The commands alone do not fit: the longest is not printed here (never a part of it); a short one is
            # prose like any other.
            at = max((at for at, (kept, _) in enumerate(spans) if kept), key=lambda at: len(spans[at][1]))
            spans[at] = (False, UNPRINTED if len(spans[at][1]) > len(UNPRINTED) else spans[at][1])
            continue
        cap = next(cap for cap in sorted({*prose, *range(len(_CUT), max(prose) + 64, 64)}, reverse=True)
                   if sum(min(size, cap) for size in prose) <= room)

        def cut(part):
            tail = min(_KEPT, (cap - len(_CUT)) // 2)
            return part[:cap - len(_CUT) - tail] + _CUT + part[len(part) - tail:]

        spans = [(kept, part if kept or len(part) <= cap else cut(part)) for kept, part in spans]
    return "".join(part for _, part in spans)


WAITING_LINE = "WAITING: "  # how a reader prints each cause's detail (`job_observation.wait_facts`)


def _bounded_wait(wait):
    """A WAITING observation with every prose member bounded (class B): its reason and detail and each cause's,
    the cause's detail so that the line a reader prints, `WAITING: <detail>`, is itself within the bound (the
    shared observation model imports nothing, so the bound is applied here). Commands are `fix` and the members
    of `exits`, which are never prose and never cut."""
    line = MESSAGE_LIMIT - len(WAITING_LINE)
    return dict(wait, reason=bounded(wait.get("reason") or ""), detail=bounded(wait.get("detail") or ""),
                causes=[dict(one, reason=bounded(one.get("reason") or ""), detail=bounded(one.get("detail") or "", line))
                        for one in wait.get("causes") or ()])


class Held(ContractRefusal):
    """A delivery the gate holds: an ordinary WAIT with a durable diagnostic,
    never an ending. The launch path lets it travel out as itself, so the
    attempt is asked again and continues when its cause is gone.

    Job 06F (class B): THE MESSAGE IS BOUNDED HERE (`bounded`), once, as
    composed, for every hold."""

    def __init__(self, category, code, message, **given):
        super().__init__(category, code, bounded(message), **given)


def _hold(message):
    raise Held("refused", "precondition", message)


class LoginInUse(Held):
    """Owner ruling 2026-12-24: a hold because the broker login is leased to another live holder and a delivery would
    refresh it (`hold_in_use`); `holders` are the broker's leases."""

    def __init__(self, message, holders):
        super().__init__("refused", "precondition", message)
        self.holders = holders


def _delivering(accounts, unresolved):
    """'broker account(s) a, b' / 'an unresolved credential mapping (reference r)' / 'no broker account'."""
    said = (["broker account" + ("s " if len(accounts) > 1 else " ") + ", ".join(accounts)] if accounts else [])
    if unresolved:
        said.append("an unresolved credential mapping (reference" + ("s " if len(unresolved) > 1 else " ") + ", ".join(unresolved) + ")")
    return " and ".join(said) or "no broker account"


def _bound_document(bound):
    """The journalled form of a binding `{(provider, reference): target}`: `[[provider, reference, [target...]], ...]`,
    sorted, because a JSON document holds neither a tuple key nor a tuple.

    Round 8 (P1): A BINDING OF NO PAIR IS `[]`, NEVER None. None is kept for one thing only, a selection that
    journalled no binding at all (key `bound` absent: decided before round 6, or by a caller that supplied
    none), so "the read found no pair" can never be mistaken for "there is no binding to hold this read to"."""
    return sorted(([pair[0], pair[1], list(target)] for pair, target in (bound or {}).items()), key=lambda one: (str(one[0]), str(one[1])))


def bound_of(selection):
    """`{(provider, reference): target}` of a selection's journalled `bound` member (`{}` for a journalled binding
    of no pair), or None when the selection journalled none (key absent: decided before round 6)."""
    held = selection.get("bound") if type(selection) is dict else None
    return None if held is None else {(provider, reference): tuple(target) for provider, reference, target in held}


# Job 06F (class A): the first member of a target `user_credentials.examine` could not examine or parse
# (`user_credentials.Hold.target`; the same word, a test holds them equal).
UNEXAMINABLE = "unexaminable"


def unexamined(target):
    """The cause of a target that is NO IDENTITY (`("unexaminable", cause)`), or None when it is one. Such a target
    equals nothing, itself included, at the gate, the second decision and the read, and is never journalled."""
    target = tuple(target)
    return str(target[1]) if target[:1] == (UNEXAMINABLE,) else None


def same_target(was, now):
    """Whether a pair's target NOW is the one journalled at admission.

    Job 06F: a broker target is the exact source, `("broker", account,
    source, "dev:inode", token_endpoint, client_id)`
    (`user_credentials.broker_target`). Two journalled ones say less and are
    held to all they say, so nothing in flight stops: one of an earlier build
    names the account only, and one whose account directory did not exist
    yet (`absent`; `account login` creates it) holds everything but that
    directory's identity. Round 4 (class A): a target that could not be
    examined (`unexamined`) is the same as nothing, on either side."""
    was, now = tuple(was), tuple(now)
    if unexamined(was) is not None or unexamined(now) is not None:
        return False
    if was == now:
        return True
    if was[0] != "broker" or now[0] != "broker" or len(now) < len(was):
        return False

    def directories(was, now):  # each `absent` directory of the admitted identity is any directory there now
        was, now = str(was).split("/"), str(now).split("/")
        return len(was) == len(now) and all(one in ("absent", other) for one, other in zip(was, now))

    return all(directories(was[at], now[at]) if at == 3 else was[at] == now[at] for at in range(len(was)))


def unexamined_of(bound):
    """Each cause a binding `{(provider, reference): target}` holds, pair by pair: `["reference P:R: <cause>"]`."""
    return [f"reference {pair[0]}:{pair[1]}: {unexamined(target)}"
            for pair, target in sorted((bound or {}).items(), key=lambda one: (str(one[0][0]), str(one[0][1])))
            if unexamined(target) is not None]


# Round 3 (owner KISS, 2026-12-17): a hold after which restoring the mapping cannot continue the attempt offers no
# restore exit, only cancel and re-run. The one such hold is one met inside a provider home's first credential
# initialization, whose receipt the home keeps and then refuses to continue.
UNRESTORABLE = ("putting the mapping back does not continue this attempt: its provider home had begun its credential "
                "initialization and keeps that record")


def unrestorable(store, attempt_id):
    """Whether a hold of this attempt was journalled as one restoring cannot continue (`restorable: false`)."""
    return any(one.get("restorable") is False for one in _records(store, WAIT_KIND) if one.get("attempt_id") == attempt_id)


def _target_said(target, other=()):
    """`other` is the target it is told apart from: Job 06F, the same account name is told apart by its source."""
    if unexamined(target) is not None:
        return "a source that cannot be examined (" + unexamined(target) + ")"
    if target[0] == "broker":
        said = "broker account " + str(target[1]) + (
            f" ({target[2]}, directory {target[3]})" if len(target) > 2 and tuple(other[:2]) == tuple(target[:2]) else "")
        # Round 2: the same source is told apart by where its refresh token is sent and as whom.
        return said + (f" (token endpoint {target[4]}, client id {target[5]})"
                       if len(target) > 5 and tuple(other[:3]) == tuple(target[:3]) else "")
    if target[0] == "plain":
        return "plain source " + str(target[1]) + (" (absent)" if target[2] == "absent" else " (file " + str(target[2]) + ")")
    return "no source"


def bound_changes(was, now):
    """[((provider, reference), admitted target, target now)] of every pair whose target is not the one the
    selection journalled. `was` is the journalled `bound` member; empty only when the selection journalled
    none (None). `now` is the binding map of the mapping as it resolves now.

    Round 8 (P1): WHEN THE SELECTION HAS A BINDING, THE CURRENT ONE IS COMPARED AS A MAP, and a missing or
    empty one is `{}`: every journalled pair it does not name is a change (it resolves to nothing there), so
    a read that finds no pair can neither pass nor discard what was admitted."""
    if was is None:
        return []
    held, now, none = bound_of(dict(bound=was)), now or {}, ("unresolved",)
    return [(pair, held.get(pair, none), tuple(now.get(pair, none)))
            for pair in sorted({*held, *now}, key=lambda pair: (str(pair[0]), str(pair[1])))
            if pair not in now or not same_target(held.get(pair, none), now[pair])]


def changes_said(changed):
    return "; ".join(f"reference {pair[0]}:{pair[1]} was admitted as {_target_said(was, now)} and now resolves to {_target_said(now, was)}"
                     for pair, was, now in changed)


def job_of_run(store, job_id):
    """The Job (its Work identity) a Run belongs to, as this store records it, or None."""
    if job_id is None:
        return None
    return next((row[0] for row in read_rows(store._connection, "stages", columns=("work_id",), equal=(("job_id", job_id),),
                                             order=("ordinal",)) if row[0]), None)


def leave_said(leave):
    """Round 7 (R2): the OTHER exit of a credential hold, as a refusal's own prose says it: the two complete commands
    that cancel the held Run and re-run its Job, or plainly why none is printed. '' when the hold carries none."""
    if not leave:
        return ""
    if leave.get("cancel"):
        return ("cancel this Run with `" + leave["cancel"] + "` and, once it has ended, re-run the Job with `"
                + leave["replace"] + "`")
    return "cancel this Run and re-run its Job (" + str(leave.get("note")) + ")"


def exits_of(steps, leave, *, restorable=True):
    """Round 8 (P2): THE EXITS OF A CREDENTIAL HOLD, STRUCTURED: `[{"label", "command", "text"}, ...]`, journalled
    with the wait and published on its status cause. A command is its own member, never part of a sentence,
    so every reader prints it verbatim on its own line and a paste runs exactly it; `text` is prose only.

    `restore` (one entry per restoring command, in order; one entry with `command` None when no supported
    command restores the admitted mapping), then `cancel` and `re-run` (the two commands of `leave`, or None
    with the plain reason when none can be printed)."""
    steps = [one for one in (steps or ()) if one]
    exits = [] if not restorable else [dict(label="restore", command=one, text=("run this command and this attempt continues" if not at else
                                                       "then run this command"))
             for at, one in enumerate(steps)] or [dict(
                 label="restore", command=None,
                 text="no supported command restores it; put back what this attempt was admitted with and it continues")]
    leave = leave or {}
    why = None if leave.get("cancel") else str(leave.get("note") or "no command is printed for this hold")
    return exits + [dict(label="cancel", command=leave.get("cancel"),
                         text="or cancel this Run with this command" if why is None else "or cancel this Run (" + why + ")"),
                    dict(label="re-run", command=leave.get("replace") if why is None else None,
                         text=("then, once the Run has ended, re-run the Job with this command" if why is None else
                               "then re-run its Job (" + why + ")"))]


def _committed(store, operation_id):
    row = store._operation_row(operation_id)
    return json.loads(row["result"]) if row is not None and row["state"] == "committed" else None


def _frozen_as_of(store, worker_id, rowid=None):
    """(accounts, unresolved references) frozen for one worker by the identity records journalled up to
    `rowid` (all of them when None), or None when none names it."""
    held = None
    for at, result in read_rows(store._connection, "operations", columns=("rowid", "result"),
                                equal=(("kind", IDENTITIES_KIND), ("state", "committed")), order=("rowid",)):
        if rowid is not None and at > rowid:
            break
        one = json.loads(result)["workers"].get(worker_id)
        if one is not None:
            held = (sorted(one["accounts"]), sorted({str(entry.get("reference")) for entry in one["unresolved"]}))
    return held


def _reserved(store, attempt_id):
    """THE DECISION OF A POOLED ATTEMPT, derived from durable state with no
    extra write: its reservation bound the stage's role and the actual worker
    in its own allocation row, and the canonical accounts it was decided for
    are the mapping frozen for that worker when the reservation was
    journalled. None when the attempt holds no pool reservation."""
    reserved = next(iter(read_rows(store._connection, "operations", columns=("rowid",),
                                   equal=(("operation_id", "allocation.reserve:" + attempt_id), ("state", "committed")))), None)
    if reserved is None:
        return None
    from .scheduler import allocation_of
    allocation = allocation_of(store, attempt_id)
    if allocation is None:
        return None
    job = next(iter(read_rows(store._connection, "stages", columns=("job_id",), equal=(("stage_id", allocation["stage_id"]),))), None)
    frozen = _frozen_as_of(store, allocation["worker_id"], reserved[0])
    return dict(attempt_id=attempt_id, role=allocation["lane"] + " stage", worker_id=allocation["worker_id"],
                accounts=None if frozen is None else frozen[0], unresolved=None if frozen is None else frozen[1],
                at=allocation["reserved_at"], job_id=None if job is None else job[0], stage_id=allocation["stage_id"],
                pooled=True)


def admission_of(store, attempt_id):
    """THE ONE JOURNALLED ACCOUNT SELECTION of an attempt ({role, worker_id,
    accounts, unresolved, at, job_id, ...}), or None when none is decided.

    Decided once. The only second decision there can be replaces one that
    bound an UNRESOLVED mapping, which can deliver nothing, once the mapping
    resolves (`:resolved`). A pooled attempt's is its reservation's
    (`_reserved`), journalled only when nothing was frozen for its worker."""
    for suffix in (":resolved", ""):
        held = _committed(store, "account-pause-admission:" + attempt_id + suffix)
        if held is not None:
            return held
    held = _reserved(store, attempt_id)
    return held if held is not None and held["accounts"] is not None else None


# -- one broker login, one refresher's holders (owner ruling 2026-12-24) ------------------------------------------
#
# A refresh grant revokes the access token delivered before it, so the BROKER leases every delivered token to its
# holder in the login's own directory and refuses a refresh while another live lease exists
# (`tools.credential_broker.LoginInUse`): the leases live with the login, so every instance on the broker root, every
# judge and every preparation child is seen. This module only RECORDS AND SHOWS that wait: the gate asks the broker
# before a delivery and passes its answer here (`in_use`), and the read that the broker refuses journals it the same
# way (`hold_in_use`). The wait clears when the next pass is admitted. The fix is a login per worker (`account
# add`); usage limits belong to the subscription, not to the login.

LOGIN_ADVICE = ("add a login per worker: `account add` (then re-add this worker on it: `pool remove-worker`, "
                "`pool add-worker --account`); a refresh revokes the token a running worker holds, so a login waits "
                "for its holders before it is refreshed; usage limits belong to the subscription, not the login")


def _in_use(record, selector):
    """The WAITING observation of an attempt held because its broker login is in use (cause `login`)."""
    worker_id, said = record["worker_id"], record["said"]
    detail = f"{record['role']} on worker {worker_id}: waits: {said}; {LOGIN_ADVICE}"
    cause = dict(kind="login-in-use", reason=said, detail=detail, fix=record.get("fix"), holders=record.get("holders") or [])
    return _bounded_wait(dict(state="WAITING", reason=said, detail=detail, workers=[worker_id], paused=[], causes=[cause],
                fixes=[record["fix"]] if record.get("fix") else [],
                attempt=dict(attempt_id=record["attempt_id"], role=record["role"], worker_id=worker_id),
                **({} if selector is not None else {"note": worker_lock.NO_SELECTOR})))


def hold_in_use(store, context, in_use, connection=None):
    """Journal and raise the wait of an attempt whose broker login is in use. `context` is the attempt's
    {attempt_id, job_id, stage_id, failure_key, role, worker_id, accounts, unresolved, ...}; `in_use` the broker's
    answer {said, holders, fix}, `said` its one sentence ('login L is in use by ...')."""
    holders = [dict(attempt=one.get("attempt"), holder=one.get("holder")) for one in in_use.get("holders") or ()]
    _journal_wait(store, dict(context, cause="login", said=in_use["said"], holders=holders,
                              fix=in_use.get("fix"), delivered=False, proof="refused before its delivery"), connection)
    raise LoginInUse(f"{context['role']} execution {name_value(context['attempt_id'])} on worker {context['worker_id']} is "
                     f"waiting, not refused for good: {in_use['said']}; {LOGIN_ADVICE}", holders)


def shared_logins(mapping):
    """{login: [worker ids]} of every broker login two or more workers of `mapping` ({worker_id: {"logins"}}) deliver,
    a login being its full source identity (a list, its account name first). They wait for each other at a refresh."""
    held = {}
    for worker_id, one in sorted((mapping or {}).items()):
        for login in {tuple(login) for login in one.get("logins") or ()}:
            held.setdefault(login, []).append(worker_id)
    return {login: workers for login, workers in sorted(held.items()) if len(workers) > 1}


def login_report(store):
    """{worker_id: [{account, workers}]}: for each CURRENT pool worker that shares a broker login, the login's account
    and every current worker on it, by the logins frozen for each (`record_identities`)."""
    frozen = identities(store)
    mapping = {worker["worker_id"]: frozen.get(worker["worker_id"]) or {} for worker in _pool_workers(store)}
    found = {}
    for login, workers in shared_logins(mapping).items():
        for worker_id in workers:
            found.setdefault(worker_id, []).append(dict(account=login[0], workers=workers))
    return found


def _newest_wait(store, attempt_id):
    held = [one for one in _records(store, WAIT_KIND) if one["attempt_id"] == attempt_id]
    return held[-1] if held else None


def _said(store, waits):
    """Journal what an attempt is held by (kind `account.pause-wait`), once per
    change; in its own transaction, or inside a refusal's (`connection`)."""
    earlier = [one for one in _records(store, WAIT_KIND) if one["attempt_id"] == waits["attempt_id"]]
    if earlier and {key: value for key, value in earlier[-1].items() if key not in ("schema", "operation_id", "at")} == waits:
        return None  # already said, and nothing about it changed
    wait_id = "account-pause-wait:" + digest(dict(waits, after=len(earlier)))[7:]
    return wait_id, job_signature(WAIT_KIND, dict(waits, after=len(earlier))), dict(schema=SCHEMA, operation_id=wait_id, **waits)


def _journal_wait(store, waits, connection=None):
    if type(waits.get("advice")) is str:
        # Job 06F round 5. Class A: what could not be examined (`unexamined`, each its cause as `examine` said it)
        # leads the advice, unchanged, whichever pass met it. Class B: the advice, as composed, is bounded HERE;
        # its commands are `fix` and the members of `exits`, whole.
        said = "cannot be examined: " + "; ".join(waits["unexamined"]) + ". " if waits.get("unexamined") else ""
        waits = dict(waits, advice=bounded(said + waits["advice"]))
    found = _said(store, waits)
    if found is None:
        return
    wait_id, signature, record = found
    if connection is not None:
        store.journal_within(connection, wait_id, WAIT_KIND, signature, dict(record, at=store._now()))
        return
    try:
        store.transact(wait_id, WAIT_KIND, signature, lambda connection: dict(record, at=store._now()))
    except ContractRefusal as refusal:
        if refusal.code != "operation-collision":
            raise  # a concurrent asker said the same thing first


def undelivered(store, attempt_id):
    """PROVEN NON-DELIVERY: the newest thing this store holds about the
    attempt's delivery is a gate refusal. Every such record is journalled by
    the delivering process itself BEFORE it orders anything, and a later pass
    journals its clearance before it delivers, so while this is true nothing
    was delivered since the refusal."""
    held = _newest_wait(store, attempt_id)
    return held is not None and held.get("cause") != "cleared"


def admit_unpooled(store, *, attempt_id, role, worker_id, accounts, unresolved=(), selector=None, job_id=None,
                   stage_id=None, failure_key=None, bind_role=True, repair=None, bound=None, leave=None, in_use=None):
    """THE GATE of every physical attempt's admission and of EVERY DELIVERY:
    a recovery analysis, a derived-result judgment and an integration
    preparation child before their fresh admission, and every attempt (a
    pooled one included) each time a credential is about to be delivered.

    U2' (round 4), ONE SELECTION, PROVEN PER DELIVERY. The canonical account
    selection of an attempt is decided once and journalled (`admission_of`):
    under the writer lock this act reads the open pauses and either refuses
    (a WAIT naming each resume) or records the selection. So a pause and an
    admission are ordered: an admission recorded first is a running attempt,
    which the pause leaves to finish; a pause recorded first admits nothing.
    A pooled attempt was decided by its reservation and is not asked about
    pauses again. `accounts`/`unresolved` are the worker's mapping AS IT IS
    NOW, resolved by the caller outside (DB-1); a delivery whose role
    (`bind_role`), worker or accounts differ from the journalled selection is
    refused here, before anything is delivered, whatever is or is not paused.
    The returned record is the selection the delivery must materialize.

    U4' (round 4), DURABLE, SELF-CLEARING DIAGNOSTICS. Every refusal here is
    journalled as what the attempt is held by (kind `account.pause-wait`):
    a pause (derived on read against the pauses open now) or a changed
    mapping (`cause: identity`, with the expected and the actual identity and
    its remedy `repair`), each proving nothing was delivered. A later pass
    journals the clearance BEFORE it returns, so the diagnostic ends when its
    cause does and the attempt continues. `job_id`, `stage_id` and
    `failure_key` say whose wait it is; a later ask that does not know them
    inherits them from the selection.

    Round 6 (owner rule, 2026-12-16), EACH PAIR BOUND TO ITS EXACT TARGET.
    `bound` is the caller's binding of this same read: `{(provider,
    reference): ("broker", account, source, "dev:inode", token_endpoint,
    client_id) | ("plain",
    realpath, "dev:inode") | ("unresolved",)}` (compared by `same_target`). It is journalled as the `bound` member of the selection
    document this act decides. A pooled attempt's selection is its
    reservation's and had no document: it is journalled here, with the
    reservation's own role, worker, accounts and instant, by the first pass
    that validates it, because that is the pass whose read the binding is. A
    later pass whose binding differs from the journalled one in any pair is
    refused exactly like one whose accounts differ, naming each pair. A
    selection document journalled without `bound` is never rewritten.

    Round 7 (owner rulings, 2026-12-17). R1, THE MERGE RULE: the one second
    decision (`:resolved`) may only GIVE TARGETS TO PAIRS THE JOURNALLED
    BINDING HOLDS AS UNRESOLVED. It is made only when this pass's binding
    names exactly the journalled pairs and every pair journalled with a
    target still has that identical target; it then journals the journalled
    binding with only the formerly unresolved pairs replaced. Otherwise
    nothing is decided again and the pass is the ordinary hold below, with
    every changed pair stated, so a change to an already bound pair is never
    adopted together with a pair that newly resolves. R2, NO DEAD END: the
    hold states both exits, restoring the admitted target or `leave(job_id)`
    (the caller's two complete commands that cancel the Run and re-run the
    Job), in its message, its journalled record and the status.

    Round 8 (owner rulings, 2026-12-17, final). P1: a binding of no pair is
    journalled as `[]`; whenever the selection journalled a binding, this
    pass's is compared with it as a map (`bound` None or empty is `{}`), at
    the hold, at the merge rule and at the read, so an empty read is a
    change of every journalled pair and never discards an admitted target.
    P2: the exits are journalled structured (`exits`, `exits_of`): commands
    are their own members and never travel inside prose a reader escapes."""
    boundaries.identity(attempt_id, "an execution attempt identity")
    # Round 8 (P1): `now` is None only when the caller supplied no binding; a binding of no pair is `[]`.
    now, current = (None if bound is None else _bound_document(bound)), (bound or {})
    asked = dict(role=role, worker_id=worker_id, accounts=sorted(accounts),
                 unresolved=sorted({str(one.get("reference")) for one in unresolved}))
    decided, reserved = admission_of(store, attempt_id), _reserved(store, attempt_id)
    known = decided or reserved or {}
    job_id, stage_id = job_id or known.get("job_id"), stage_id or known.get("stage_id")
    failure_key = failure_key or known.get("failure_key")
    context = dict(attempt_id=attempt_id, job_id=job_id, stage_id=stage_id, failure_key=failure_key,
                   **({"pooled": True} if reserved is not None else {}))

    def decide(suffix, check, derived=None, now=now):
        operation_id = "account-pause-admission:" + attempt_id + suffix

        def perform(connection):
            if derived is not None:
                # The reservation's own selection, journalled with the binding this pass validated it under.
                return dict(schema=SCHEMA, operation_id=operation_id, at=derived["at"], **context, role=derived["role"],
                            worker_id=derived["worker_id"], accounts=sorted(derived["accounts"]),
                            unresolved=sorted(derived.get("unresolved") or ()), bound=now)
            paused = state(store) if check else {}
            held = ([paused[account] for account in sorted(paused)] if unresolved
                    else [paused[account] for account in sorted(accounts) if account in paused])
            if held:
                found = causes(held, {worker_id: list(unresolved)} if unresolved else {}, selector)
                _hold(f"{role} execution {name_value(attempt_id)} on worker {worker_id} is waiting, not refused for "
                      "good: it would start a new attempt on a paused account: " + _sentence(found))
            return dict(schema=SCHEMA, operation_id=operation_id, at=store._now(), **context, **asked,
                        **({} if now is None else {"bound": now}))

        def hold(connection, refusal):
            _journal_wait(store, dict(context, role=role, worker_id=worker_id, accounts=sorted(accounts),
                                      unresolved=[dict(one) for one in unresolved], delivered=False,
                                      proof="refused before its admission"), connection)

        return store.transact(operation_id, ADMISSION_KIND, job_signature(ADMISSION_KIND, dict(attempt_id=attempt_id + suffix)),
                              perform, on_refusal=hold if job_id is not None else None)

    unexaminable = unexamined_of(current)
    if unexaminable and (decided is None or decided.get("bound") is None):
        # Job 06F (class A; C-a, C-d): A SOURCE THAT CANNOT BE EXAMINED IS NO IDENTITY TO ADMIT WITH. No binding is
        # journalled yet, and this pass would journal or pass one that says nothing can be compared with it. So
        # the attempt is held RIGHT HERE with the cause and nothing is recorded as its selection; the exits are
        # cancel and re-run, and the first pass that can examine the source admits the attempt. (With a journalled
        # binding the pair is a changed one below, and the second decision never adopts it: `mergeable`.)
        exits = leave(job_id) if leave is not None else None
        advice = ("a source that cannot be examined is not one to admit an attempt with: nothing is recorded or delivered, "
                  "and the first pass that can examine it admits this attempt")
        _journal_wait(store, dict(context, role=role, worker_id=worker_id, accounts=sorted(accounts),
                                  unresolved=[dict(one) for one in unresolved], cause="identity", unexamined=unexaminable,
                                  admitted=False, expected=dict(asked), fix=None, advice=advice, delivered=False,
                                  proof="refused before its admission", exits=exits_of([], exits, restorable=False)))
        _hold(f"{role} execution {name_value(attempt_id)} on worker {worker_id} is waiting, not refused for good: it is not "
              f"admitted yet: cannot be examined: {'; '.join(unexaminable)}; {advice}" + ("; or " + leave_said(exits) if exits else ""))
    if decided is None and reserved is not None and not asked["accounts"] and not asked["unresolved"]:
        # Reserved on a worker nothing was frozen for, and it resolves to no broker account now: the
        # reservation's selection is "no broker account", derived here. (Round 8: it is journalled below with
        # the binding this pass validated, `[]` when the pass names no pair.)
        decided = dict(reserved, accounts=[], unresolved=[])
    elif decided is None:
        # A reservation decided already (no pause is asked again; one made before anything was frozen for its
        # worker binds the mapping of its first delivery). Anything else is a fresh attempt.
        decided = decide("", check=reserved is None)
    was = dict(role=decided["role"], worker_id=decided["worker_id"], accounts=sorted(decided["accounts"]),
               unresolved=sorted(decided.get("unresolved") or ()))
    # Round 6: and the same binding, pair by pair, when the selection journalled one. Round 8 (P1): WHENEVER it
    # journalled one (even `[]`), with this pass's binding as a map and a missing or empty one as `{}`.
    changed = lambda: bound_changes(decided.get("bound"), current)
    same = lambda: all(was[key] == asked[key] for key in was if bind_role or key != "role") and not changed()
    merged, mergeable = now, True
    if decided.get("bound") is not None:
        # Round 7 (R1), THE MERGE RULE: a second decision only gives targets to the pairs the journalled binding
        # holds as unresolved. This pass must name exactly the journalled pairs, and every pair journalled with
        # a target must still have that identical target; then the binding it would journal is the journalled
        # one with only the formerly unresolved pairs replaced. Otherwise nothing is decided again. Round 8
        # (P1): a pass with no binding or no pair is `{}` here too, so it never decides again without one.
        held = bound_of(decided)
        # Job 06F round 4 (class A): and no pair of this pass is one that cannot be examined, also not a formerly
        # unresolved one, which the second decision would otherwise journal as it is.
        mergeable = not unexaminable and set(held) == set(current) and all(
            same_target(target, current[pair]) for pair, target in held.items() if target != ("unresolved",))
        merged = _bound_document({pair: (current[pair] if target == ("unresolved",) else target) for pair, target in held.items()}) if mergeable else None
    if not same() and was["unresolved"] and not asked["unresolved"] and was["worker_id"] == worker_id and (
            not bind_role or was["role"] == role) and _committed(store, "account-pause-admission:" + attempt_id + ":resolved") is None and (
            mergeable):
        # The first selection bound a mapping that resolved to no account, which delivers nothing. Now that
        # it resolves, the canonical selection is decided, once, against the pauses open now.
        decided = decide(":resolved", check=True, now=merged)
        was = dict(role=decided["role"], worker_id=decided["worker_id"], accounts=sorted(decided["accounts"]),
                   unresolved=sorted(decided.get("unresolved") or ()))
    if not same():
        fix, advice = repair(dict(was, bound=decided.get("bound"))) if repair is not None else (None, None)
        pairs = changes_said(changed())
        restore = (f"restore worker {was['worker_id']}'s credential mapping to {_delivering(was['accounts'], was['unresolved'])} "
                   + (f"({pairs}) " if pairs else "") + "and this attempt continues")
        restorable = not unrestorable(store, attempt_id)
        if not restorable:
            fix, advice = None, UNRESTORABLE + (f" ({pairs})" if pairs else "")
            restore = advice
            repair = None
        # Round 7 (R2): the other exit, so no hold is a dead end: cancel the Run and re-run the Job. Round 8
        # (P2): journalled STRUCTURED (`exits`), each command its own member, never inside a sentence.
        exits = leave(job_id) if leave is not None else None
        steps = getattr(repair, "steps", None) or ([fix] if fix else [])
        steps = steps if restorable else []
        _journal_wait(store, dict(context, role=role, worker_id=worker_id, accounts=sorted(accounts),
                                  unresolved=[dict(one) for one in unresolved], cause="identity", expected=dict(was, at=decided["at"]),
                                  fix=fix, advice=advice or ("no supported command re-admits it under another identity: " + restore),
                                  delivered=False, proof="refused before the runtime start",
                                  exits=exits_of(steps, exits, restorable=restorable), **({} if restorable else {"restorable": False}),
                                  **({"unexamined": unexaminable} if unexaminable else {})))
        _hold(f"{role} execution {name_value(attempt_id)} is refused before delivery: it was admitted at {decided['at']} as "
              f"{was['role']} on worker {was['worker_id']} delivering {_delivering(was['accounts'], was['unresolved'])}, and "
              f"this delivery is {role} on worker {worker_id} delivering {_delivering(asked['accounts'], asked['unresolved'])}. "
              "An admitted attempt is bound to the identity it was admitted with and no supported command re-admits it "
              "under another: " + (f"`{fix}` restores it, or " if fix else "") + restore
              + ("; or " + leave_said(exits) if exits else ""))
    if now is not None and decided.get("operation_id") is None:
        # Round 6: a reservation's selection (derived, no document) is journalled with the binding of the read
        # that just validated it, so every later pass and the materializing read are held to these exact pairs.
        decided = decide("", check=False, derived=decided)
    if in_use:
        # Owner ruling 2026-12-24: the broker says this delivery would refresh a login another live holder uses
        # (`in_use`, asked by the caller outside any transaction): an ordinary wait, journalled, nothing delivered.
        hold_in_use(store, dict(context, role=role, worker_id=worker_id, accounts=sorted(accounts),
                                unresolved=[dict(one) for one in unresolved]), in_use)
    if undelivered(store, attempt_id):
        # The cause is gone: say so BEFORE anything is delivered (a diagnostic never outlives its cause).
        _journal_wait(store, dict(context, role=role, worker_id=worker_id, accounts=sorted(accounts),
                                  unresolved=[dict(one) for one in unresolved], cause="cleared"))
    return decided


def _abandoned(store, record):
    """A recorded wait nobody is owed any more. A recovery analysis is owed
    until its report or its owner item exists (REC-8: at its Job deadline it
    ends as an owner item, held or not); what the phase itself says
    (completed, cancelled, another attempt) is the status projection's to apply."""
    if record.get("failure_key"):
        from . import failure_analysis
        return failure_analysis.recovery_disposition(store, record["failure_key"]) not in ("analysis-intended", "analysis-dispatched")
    return False


def _changed(record, selector):
    """The WAITING observation of an attempt held by a changed mapping: the
    expected and the actual identity, proven non-delivery and the remedy."""
    expected, worker_id = record["expected"], record["worker_id"]
    actual = _delivering(record["accounts"], sorted({str(one.get("reference")) for one in record["unresolved"]}))
    reason = f"worker {worker_id}'s account mapping changed"
    # Round 8 (P2): `detail` IS PROSE ONLY. A reader escapes it, and an escaped command no longer pastes, so no
    # command travels inside it: the restoring command is `fix`, and every exit (restore, cancel, re-run) is
    # an entry of `exits` with its command as its own member, printed verbatim on its own line.
    exits = record.get("exits") if type(record.get("exits")) is list else None
    # Job 06F (class A): what could not be examined is said as the record says it, whatever else is said.
    unexaminable = "cannot be examined: " + "; ".join(record["unexamined"]) + "; " if record.get("unexamined") else ""
    if record.get("admitted") is False:
        # Held AT ADMISSION, so nothing was admitted to compare with: its advice leads with the cause.
        reason = f"worker {worker_id}'s credential source cannot be examined"
        detail = f"{record['role']} on worker {worker_id}: not admitted yet: {record['advice']}; nothing was delivered ({record.get('proof')})"
    else:
        detail = (f"{record['role']} on worker {worker_id}: admitted at {expected['at']} on worker {expected['worker_id']} delivering "
                  f"{_delivering(expected['accounts'], expected['unresolved'])}, and worker {worker_id} now delivers {actual}; nothing "
                  f"was delivered ({record.get('proof')}); "
                  + (unexaminable + "repair it with the restore command printed for this cause" if record.get("fix") else record["advice"]))
    detail += "; or cancel this Run and re-run the Job (never a dead end): each exit is printed for this cause" if exits else ""
    cause = dict(kind="account-changed", reason=reason, detail=detail, fix=record.get("fix"),
                 expected=dict(worker_id=expected["worker_id"], accounts=expected["accounts"], unresolved=expected["unresolved"]),
                 actual=dict(worker_id=worker_id, accounts=record["accounts"],
                             unresolved=sorted({str(one.get("reference")) for one in record["unresolved"]})),
                 **({"exits": [dict(one) for one in exits]} if exits else {}))
    return _bounded_wait(dict(state="WAITING", reason=reason, detail=detail, workers=[worker_id], paused=[], causes=[cause],
                fixes=[record["fix"]] if record.get("fix") else [],
                attempt=dict(attempt_id=record["attempt_id"], role=record["role"], worker_id=worker_id),
                **({} if selector is not None else {"note": worker_lock.NO_SELECTOR})))


def held_attempts(store, selector=None):
    """[{job_id, stage_id, attempt_id, role, worker_id, wait}]: every attempt
    the gate holds NOW, each with its WAITING observation.

    Derived on read and trusted: the newest recorded wait of an attempt,
    unless it is a clearance. A pause wait is judged against the pauses open
    now (so a resume ends it with no further write) and named with the pause
    journal's own actor, instant and resume command; a changed mapping is
    shown from its journalled expected and actual identity until the gate
    passes again. Never a refusal's prose."""
    newest = {}
    for record in _records(store, WAIT_KIND):
        newest[record["attempt_id"]] = record
    if not newest:
        return []
    paused, found = state(store), []
    for attempt_id, record in sorted(newest.items()):
        if record.get("cause") == "cleared" or record.get("job_id") is None or _abandoned(store, record):
            continue
        if selector is None:
            selector = worker_lock.selector_of(store)
        worker_id = record["worker_id"]
        if record.get("cause") == "identity":
            wait = _changed(record, selector)
        elif record.get("cause") == "login":
            # The broker's answer, shown until the next pass is admitted and journals the clearance.
            wait = _in_use(record, selector)
        else:
            holding = ([paused[account] for account in sorted(paused)] if record["unresolved"]
                       else [paused[account] for account in record["accounts"] if account in paused])
            decided = admission_of(store, attempt_id)
            if not holding or (decided is not None and sorted(decided["accounts"]) == sorted(record["accounts"]) and sorted(
                    decided.get("unresolved") or ()) == sorted({str(one.get("reference")) for one in record["unresolved"]})):
                continue
            wait = waiting([worker_id], {worker_id: holding}, {worker_id: record["unresolved"]} if record["unresolved"] else {},
                           selector, attempt=dict(attempt_id=attempt_id, role=record["role"], worker_id=worker_id))
        found.append(dict(job_id=record["job_id"], stage_id=record.get("stage_id"), attempt_id=attempt_id, role=record["role"],
                          worker_id=worker_id, pooled=bool(record.get("pooled")), wait=wait))
    return found


def joined(existing, wait):
    """One WAITING observation carrying both: what the phase already waits on and one more held attempt."""
    if type(existing) is not dict or existing.get("state") != "WAITING":
        return wait
    first = list(existing.get("causes") or [dict(kind="capacity", reason=existing.get("reason"), detail=existing.get("reason"), fix=None)])
    said = first + [cause for cause in wait["causes"] if cause not in first]
    unique = lambda values: [value for at, value in enumerate(values) if value not in values[:at]]
    return _bounded_wait(dict(existing, reason="; ".join(unique([existing.get("reason"), wait["reason"]])),
                detail="; ".join(unique([cause["detail"] for cause in said])), causes=said,
                fixes=unique(list(existing.get("fixes") or []) + wait["fixes"]),
                paused=unique(list(existing.get("paused") or []) + wait["paused"]),
                workers=sorted({*(existing.get("workers") or ()), *wait["workers"]}),
                attempt=existing.get("attempt") or wait["attempt"]))


def attach(stages, held):
    """Publish each held attempt's WAITING on its phase's status document
    (`capacity_wait`, marked by its `attempt` member).

    The phase is the one the wait names; a wait that names none (a judgment
    has no stage of its own) is shown on the Run's first phase that is not
    completed. A completed phase waits on nothing."""
    for one in held:
        stage = next((stage for stage in stages if stage["stage_id"] == one["stage_id"]), None)
        if stage is None and one["stage_id"] is None:
            stage = next((stage for stage in stages if stage["state"] != "completed"), None)
        if stage is not None and one.get("pooled") and stage.get("attempt_id") != one["attempt_id"]:
            continue  # the phase moved on to another attempt: the old attempt's wait is history
        if stage is not None and stage["state"] != "completed":
            stage["capacity_wait"] = joined(stage.get("capacity_wait"), one["wait"])


# -- pause and resume ------------------------------------------------------------


def _change(store, owner, *, operation_id, action, account, reason, selector):
    from .admission_drain import _owner
    actor = _owner(store, owner)
    boundaries.identity(account, "an account to " + action)
    if reason is not None:
        boundaries.text(reason, "a pause reason")
    operands = dict(action=action, account=account, actor=actor, reason=reason)

    def perform(connection):
        current = state(store).get(account)
        record = dict(schema=SCHEMA, operation_id=operation_id, at=store._now(), workers=workers_of(store, account),
                      **operands)
        if action == "pause":
            if current is not None:
                # Idempotent: an open pause stays as recorded, with its own actor and instant.
                return dict(record, changed=False, current=published([current], selector)[0])
            running = [{key: value for key, value in item.items() if key != "stage"}
                       for item in worker_lock.live_on(store, set(record["workers"]))]
            return dict(record, changed=True, running=running, resume=resume_line(record, selector))
        if current is None:
            return dict(record, changed=False)
        return dict(record, changed=True, ended=published([current], selector)[0])

    return store.transact(operation_id, KIND, job_signature(KIND, operands), perform)


def pause(store, owner, *, operation_id, account, reason=None, selector=None):
    return _change(store, owner, operation_id=operation_id, action="pause", account=account, reason=reason,
                   selector=selector if selector is not None else worker_lock.selector_of(store))


def resume(store, owner, *, operation_id, account, selector=None):
    return _change(store, owner, operation_id=operation_id, action="resume", account=account, reason=None,
                   selector=selector if selector is not None else worker_lock.selector_of(store))
