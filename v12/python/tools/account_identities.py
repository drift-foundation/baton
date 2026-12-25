"""Job 05U round 2: the canonical broker account(s) each configured worker delivers.

A worker names its credentials by slot: `credential_profile` maps each slot to
a `(provider, reference)` selection, and `credential_sources` names the
registry (`baton.user-credential-sources/1`) that resolves the selection to a
source path. The REFERENCE is an opaque label: `account add` writes it equal
to the broker account, but a hand-written or older registry may alias it, and
a worker composed without a provider contract carries no pool identity at all.

The canonical identity of a brokered source is the broker account directory
its path lives in (`<root>/<claude-*|codex-*>/<file>`), exactly what
`account list` shows and `account pause` names. This module resolves it, and
the caller freezes the answer in the instance's Job store journal
(`account_pause.record_identities`), so the scheduler never reads a file.

It reads the registry document only (paths and public identities, the same
bytes `account check` reads), never a credential source, and it NEVER RAISES
for a mapping it cannot resolve: that is an `unresolved` entry carrying why
and its remedy, which holds the worker out while an account is paused.

Round 3 (rule U4): THE REMEDY IS PROVEN OR IT IS NOT A COMMAND. `fix` is
`account add REFERENCE` only when that command would write exactly the missing
`(provider, reference)` into the registry this worker reads; in every other
case (`account add` would answer "already registered", or writes another
registry, another provider or nothing) `fix` is None and `advice` says plainly
that no supported command resolves it and what to do instead. Round 3 (rule
U2): the gate resolves the mapping at EVERY admission and delivery, not once.

Round 4 (rule U2'): EVERY DELIVERY MATERIALIZES THE JOURNALLED SELECTION.
`delivery` wraps a worker's credential provider; before an attempt's
credential is materialized it asks the gate with the mapping as the registry
resolves it THEN, and the resolver it hands back refuses any brokered source
outside the journalled accounts, so the bytes delivered are the account that
was validated. Round 4 (rule U4'): A REPAIR COMMAND IS FRESH FOR EACH
RECURRENCE (`fresh_line`): its request id is the first one of that act with no
kept receipt, so a mapping that goes missing again is never "repaired" by
replaying the receipt of the last repair.

Round 5 (A1, A3, A4): THE READ IS BOUND PER REFERENCE AND JOURNALS ITS OWN
HOLD. `_Bound` hands the reader the journalled selection as the broker
accounts and the references held as no broker account, so a reference
switched between a brokered and a plain source, moved to another account or
removed after the gate is refused in the read itself; and it journals that
hold where it happens (expected, actual, remedy, proof) before raising it.

Round 6 (owner rule, 2026-12-16): EACH (PROVIDER, REFERENCE) PAIR IS BOUND TO
ITS EXACT VALIDATED TARGET, which replaces round 5's per-reference sets. The
gate builds the binding from its own just-validated registry read
(`of_deployment(pairs=)`): `("broker", account)`, `("plain", realpath,
"dev:inode")` (the file's identity only; its bytes are never read here) or
`("unresolved",)`. (Job 06F: a broker pair is `user_credentials.broker_target`,
the exact source and not only the account's name.) `account_pause.admit_unpooled` journals it as the `bound`
member of the attempt's selection document and holds every later pass to it;
`_Bound` hands it to the registry reader, which holds the entry it is about
to read, and the very descriptor it opened, to that pair's target.

Round 7 (owner rulings, 2026-12-17): NO CREDENTIAL HOLD IS A DEAD END.
`cancel_exit` is the exit that always exists, the two complete installed
commands that cancel the held Run and re-run its Job; the gate and `_Bound`
state it beside the restore exit, in the hold, its record and the status.
"""
import hashlib
import json
import os
import shlex
from pathlib import Path

from tools import command_errors
from baton_v12 import exits as exit_data


def _registry(place, cache):
    """({(provider, reference): entry}, problem or None) of one registry file."""
    if place in cache:
        return cache[place]
    from tools import user_credentials

    found, problem = {}, None
    if type(place) is not str or not place:
        problem = "the worker names no credential registry"
    else:
        # Job 06F round 5 (class A): read by the one examination. A registry that does not exist yet is an EMPTY
        # one, not a damaged one (round 3, U4): `account add` creates it, so the remedy of a missing reference can
        # still be proven. One that cannot be read is a `Hold` of every pair it would resolve (`of_deployment`).
        held = user_credentials.examine("registry", place, "the registry " + place)
        if held == "absent":
            cache[(place, "absent")] = True
        elif isinstance(held, user_credentials.Hold):
            problem = held.cause
            cache[(place, "hold")] = held
        else:
            found = {(entry.get("provider"), entry.get("reference")): entry for entry in held}
    cache[place] = (found, problem)
    return cache[place]


def fresh_line(selector, words, *key, cache=None):
    """One complete repair command whose request id NO KEPT RECEIPT NAMES, or
    None when the instance is unknown.

    `worker_lock.line` derives a request id from the act, so re-printing a
    command replays it. A repair that recurs (the same reference goes missing
    again) is a NEW act: the id derived the first time now names a kept
    receipt, and running it would print "replayed; nothing was changed". So
    the id is the first of the act's derived sequence with no receipt under
    this instance's `account`/`pool` request directory: stable while the
    repair is owed, fresh once it has been spent."""
    from baton_v12.job_manager import worker_lock
    from tools import account_command, pool_apply

    if selector is None:
        return None
    cache = {} if cache is None else cache
    if "destination" not in cache:
        try:
            from tools import instance
            cache["destination"] = str(instance.read(selector)["destination"])
        except Exception:                                    # noqa: BLE001
            cache["destination"] = None
    held = cache["destination"] and os.path.join(cache["destination"], "config",
                                                 pool_apply.RECEIPTS if words[0] == "pool" else account_command.RECEIPTS)
    turn = 0
    while True:
        request = worker_lock.request_id(*words, *key, *((turn,) if turn else ()))
        if not held or not os.path.lexists(os.path.join(held, hashlib.sha256(request.encode()).hexdigest() + ".json")):
            return shlex.join([worker_lock.executable(), *words, "--instance", selector, "--request-id", request])
        turn += 1


def _remedy(provider, reference, *, worker_id, selector, place, entries, problem, pooled, cache):
    """(fix, advice) of one unresolved mapping: the command PROVEN to resolve it, else (None, what to do).

    `account add NAME` writes one `operator-file` entry whose reference is NAME
    into the ONE registry this instance's pool workers name, and it answers
    "already registered; nothing changed" when NAME's broker directory is
    registered under any reference. So it is offered only when the missing
    selection is `operator-file:NAME`, NAME is a broker account name whose
    directory is not registered yet, and that one registry is this worker's."""
    from baton_v12.job_manager import worker_lock
    from tools import account_command, broker_custody, credential_broker

    if selector is not None and "target" not in cache:
        # The ONE registry `account add` writes for this instance, as `account_command.Context` decides it: the
        # registry its pool workers name, the default path when they name none, nothing when they name several
        # (every `account` verb then refuses).
        try:
            from tools import instance
            named = broker_custody.instance_registries(selector)
            cache["target"] = (named[0] if len(named) == 1 else None if named else
                               os.path.join(str(instance.read(selector)["destination"]), "config", account_command.REGISTRY))
        except Exception:                                    # noqa: BLE001
            cache["target"] = None
    removal = fresh_line(selector, ["pool", "remove-worker", worker_id], "unresolved-mapping", worker_id, cache=cache) if pooled else None
    instead = ("remove the worker with `" + removal + "` (it says how to stop the stack first) and add it again on a "
               "registered account" if removal else
               "take worker " + worker_id + " out of the pool with `pool remove-worker` and add it again on a registered account"
               if pooled else
               "worker " + worker_id + " is not a pool worker, so correct its credential mapping in this instance's "
               "deployment configuration and restart the stack")
    if problem is not None:
        return None, ("no `account` command resolves this (" + problem + "): restore the registry, or " + instead)
    registered = {os.path.basename(os.path.dirname(entry["path"])): entry.get("reference") for entry in entries.values()
                  if entry.get("format") in credential_broker.BROKER_FORMATS and type(entry.get("path")) is str}
    named = type(reference) is str and account_command.NAME.fullmatch(reference) is not None
    if named and reference in registered:
        return None, ("broker account " + reference + " is registered here under reference " + str(registered[reference])
                      + ", so `account add " + reference + "` answers already registered and changes nothing; no supported "
                      "command adds a second reference: " + instead + " (reference " + str(registered[reference]) + ")")
    if not named or provider != "operator-file":
        return None, ("`account add` registers only `operator-file` sources named claude-<label> or codex-<label>, and this "
                      "worker selects " + str(provider) + ":" + str(reference) + "; no supported command registers that: "
                      + instead)
    if selector is None or cache.get("target") != place:
        return None, ("`account add` writes the one registry this instance's pool workers name, which is not the registry "
                      "this worker reads (" + str(place) + "); no supported command registers " + reference + " there: "
                      + instead)
    # U4' (round 4): fresh for each recurrence, never the id of a repair already spent.
    return fresh_line(selector, ["account", "add", reference], "unresolved-mapping", worker_id, cache=cache), None


def _held_root(selector, cache):
    """The broker root this instance's registry holds `account add` to, "" when it names none yet, None when unknown."""
    from tools import account_command

    if "root" not in cache:
        try:
            cache["root"] = account_command.Context(selector)._held_root() or ""
        except Exception:                                    # noqa: BLE001
            cache["root"] = None
    return cache["root"]


def _restoring(pair, was, one, *, selector, worker_id):
    """The `account add` proven to give an unresolved `pair` its admitted broker target back, or None.

    Job 06F: the command registers the account of ONE broker root, the one the registry names, or with no registry
    whatever root the operator's shell selects. So it is offered only when the source it registers is the admitted
    one, and it names the admitted root itself (`--broker-root`) when the registry names none."""
    from baton_v12.job_manager import account_pause
    from tools import account_command, user_credentials

    if not one.get("fix") or was[0] != "broker" or was[1] != pair[1]:
        return None
    if len(was) == 2:
        return one["fix"]  # journalled by an earlier build: the account's name is all there is to restore
    if one.get("root") is None:
        return None
    root = one["root"] or os.path.dirname(os.path.dirname(was[2]))
    added = account_command._entry(Path(root), was[1])
    if not account_pause.same_target(was, user_credentials.broker_target(added["path"], added["token_endpoint"], added["client_id"])):
        return None
    return one["fix"] if one["root"] else fresh_line(selector, ["account", "add", was[1], "--broker-root", root],
                                                     "unresolved-mapping", worker_id)


def _plain_target(path):
    """("plain", realpath, "dev:inode") of a plain source file: WHICH FILE it is, never a byte of it.

    Examined by `user_credentials.examine` (`file`: `lstat`, because the reader opens with `O_NOFOLLOW`). A file
    that is not there is bound as `absent`, which no opened file equals; one that cannot be examined is the
    `Hold`'s target, which equals nothing and is never journalled (Job 06F class A)."""
    from tools import user_credentials

    held = user_credentials.examine("file", path, f"plain source {path}")
    if isinstance(held, user_credentials.Hold):
        return held.target()
    return ("plain", os.path.realpath(path) if type(path) is str else str(path), held)


def of_deployment(deployment, *, worker_id, selector=None, cache=None, pooled=True, pairs=None):
    """{"accounts": [canonical broker accounts], "unresolved": [{reference, why, fix, advice}]} of one worker deployment.

    Each unresolved entry carries `fix` (a command proven to resolve it) or,
    when no supported command does, `fix` None and `advice` saying what to do.
    `pooled` says whether the worker is a pool worker (`pool remove-worker`
    applies) or a judge or analyst configured beside the pool.

    Round 6: `pairs`, when given, is filled from THIS SAME READ with every
    `(provider, reference)` pair the worker selects: its exact `target`
    (`user_credentials.broker_target`, `("plain", realpath, "dev:inode")` or
    `("unresolved",)`) and, for an unresolved pair, its own `fix` and
    `advice` and the broker `root` that `fix` would use (`_held_root`)."""
    from tools import credential_broker, user_credentials

    cache = {} if cache is None else cache
    profile = deployment.get("credential_profile") if type(deployment) is dict else None
    selections = sorted({(slot.get("provider"), slot.get("reference")) for slot in (profile or {}).values()
                         if type(slot) is dict and slot.get("reference")}, key=str)
    accounts, unresolved, logins = set(), [], set()
    if not selections:
        return dict(accounts=[], unresolved=[])
    place = deployment.get("credential_sources")
    entries, problem = _registry(place, cache)
    for provider, reference in selections:
        entry = entries.get((provider, reference))
        if cache.get((place, "hold")) is not None:
            # Class A: the registry could not be read, so no pair of it can be examined: each holds with that cause.
            why = problem
            fix, advice = _remedy(provider, reference, worker_id=worker_id, selector=selector, place=place, entries=entries,
                                  problem=problem, pooled=pooled, cache=cache)
            unresolved.append(dict(reference=str(reference), why=why, fix=fix, advice=advice))
            target = dict(target=cache[(place, "hold")].target())
        elif problem is not None or entry is None:
            why = problem or ("the registry " + str(place) + (" does not exist yet, so it" if cache.get((place, "absent")) else "")
                              + " has no source " + str(provider) + ":" + str(reference))
            fix, advice = _remedy(provider, reference, worker_id=worker_id, selector=selector, place=place, entries=entries,
                                  problem=problem, pooled=pooled, cache=cache)
            unresolved.append(dict(reference=str(reference), why=why, fix=fix, advice=advice))
            target = dict(target=("unresolved",), fix=fix, advice=advice,
                          root=_held_root(selector, cache) if fix is not None and pairs is not None else None)
        elif entry.get("format") in credential_broker.BROKER_FORMATS:
            accounts.add(os.path.basename(os.path.dirname(entry["path"])))
            target = dict(target=user_credentials.broker_target(entry["path"], entry.get("token_endpoint"), entry.get("client_id")),
                          path=entry["path"], format=entry["format"], token_endpoint=entry.get("token_endpoint"),
                          client_id=entry.get("client_id"), broker_root=entry.get("broker_root"))
            if target["target"][0] == "broker":
                logins.add(tuple(target["target"][1:]))
        else:
            # A plain (unbrokered) source is no broker account: nothing to pause.
            target = dict(target=_plain_target(entry["path"])) if pairs is not None else None
        if pairs is not None:
            pairs[(provider, reference)] = target
    # Owner ruling 2026-12-24: each broker login's full source identity (its account name first), when there is one.
    return dict(accounts=sorted(accounts), unresolved=unresolved, **({"logins": sorted(logins)} if logins else {}))


def in_use(pairs, *, ceiling, selector=None, key=(), holder=None):
    """Owner ruling 2026-12-24: the broker's answer for the first broker login of `pairs` (`of_deployment`'s) that a
    delivery into `holder` (the asking attempt's credential root, whose own lease never blocks it) could not take
    now -- a refresh is due and another holder's lease is live -- as `{said, holders, fix}`
    (`fix` the `account add` of another login, `account_command.next_login`), or None when every login is free.
    Job 0A9: asked for the delivering Run's `ceiling` (`user_credentials.RunCeiling`), exactly as its delivery is."""
    from tools import account_command, credential_broker, user_credentials
    for pair, one in sorted(pairs.items(), key=str):
        if one.get("format") not in credential_broker.BROKER_FORMATS or tuple(one["target"])[:1] != ("broker",):
            continue
        # The delivery's own directory proof (`descriptor_proof`) against the identity this same read resolved.
        proved = user_credentials.descriptor_proof(one["target"][3], kind="directory", what="broker account directory",
                                                   named=f"{pair[0]}:{pair[1]}")
        holders = credential_broker.in_use(one["path"], format=one["format"], token_endpoint=one["token_endpoint"],
                                           client_id=one["client_id"], root=one["broker_root"], holder=holder, proved=proved,
                                           min_validity_seconds=user_credentials.delivery_validity_seconds(ceiling))
        if holders:
            account = one["target"][1]
            name = account_command.next_login(account, credential_broker.root_of_source(one["path"]))
            return dict(said=str(credential_broker.LoginInUse(account, holders)), holders=holders,
                        fix=fresh_line(selector, ["account", "add", name], *key) if name else None)
    return None


def of_workers(workers, *, selector=None, pooled=True, cache=None):
    """{worker_id: mapping} for deployment worker entries (`{"worker_id", "deployment"}`)."""
    cache, found = {} if cache is None else cache, {}
    for one in workers or ():
        if type(one) is dict and type(one.get("worker_id")) is str and type(one.get("deployment")) is dict:
            found[one["worker_id"]] = of_deployment(one["deployment"], worker_id=one["worker_id"], selector=selector,
                                                    cache=cache, pooled=pooled)
    return found


def beside_the_pool(document):
    """The configured executions that take no pool reservation: the declared
    analysis worker and every derived-result judge (`{"worker_id", "deployment"}` each)."""
    found = []
    if type(document) is dict:
        if type(document.get("analysis_worker")) is dict:
            found.append(document["analysis_worker"])
        for judges in (document.get("result_judgment_workers") or {}).values() if type(document.get("result_judgment_workers")) is dict else ():
            found.extend(one for one in (judges.values() if type(judges) is dict else ()) if type(one) is dict)
    return found


def of_configuration(document, *, selector=None):
    """{worker_id: mapping} of EVERY execution a deployment configures: its pool
    workers and the analyst and judges beside the pool (round 3: a pause covers
    each of them, so each is resolved and frozen)."""
    cache = {}
    found = of_workers(beside_the_pool(document), selector=selector, pooled=False, cache=cache)
    found.update(of_workers(document.get("workers") if type(document) is dict else None, selector=selector, cache=cache))
    return found


def of_instance(selector):
    """{worker_id: mapping} of an installed instance's configured deployment, read through its selector."""
    from tools import instance

    held = instance.read(selector)
    try:
        with open(held["deployment"], "rb") as stream:
            document = json.loads(stream.read())
    except (OSError, ValueError) as failure:
        raise command_errors.CommandRefusal(
            "this instance's deployment " + str(held["deployment"]) + " could not be read (" + str(failure) + "), so "
            "the accounts its workers deliver are unknown; no `account` command repairs a deployment: restore it, "
            "then rerun")
    return of_configuration(document, selector=os.path.abspath(selector))


def _repair(deployment, held, *, worker_id, selector=None, pairs=None):
    """`repair(expected)` for the gate: (fix, advice) restoring a delivery whose mapping no longer is the admitted one.

    A command is offered only when it is PROVEN to restore the admitted
    identity: every admitted account the worker no longer delivers is a
    reference that went missing and `account add` would register again, and
    nothing else about the mapping changed. Otherwise there is none and the
    advice says what to restore.

    Round 6: when the selection carries its binding (`expected["bound"]`) and
    `pairs` is the mapping as it resolves now, a change the accounts as a
    whole do not show is answered PAIR BY PAIR: the command is offered when
    every changed pair is a broker account whose own reference went missing
    and whose own `account add` is proven to register exactly that pair
    again; and when the worker still delivers the same accounts as a whole,
    the advice names each pair that changed, what it was admitted as and
    what it resolves to now."""
    from baton_v12.job_manager import account_pause

    def repair(expected):
        missing = sorted(set(expected["accounts"]) - set(held["accounts"]))
        fixes = {one["reference"]: one["fix"] for one in held["unresolved"] if one.get("fix")}
        restores = (missing and not set(held["accounts"]) - set(expected["accounts"]) and not expected["unresolved"]
                    and expected["worker_id"] == worker_id and sorted(one["reference"] for one in held["unresolved"]) == missing
                    and all(reference in fixes for reference in missing))
        repair.steps = []  # round 8 (P2): every restoring command, in order, for the structured exits
        changed = account_pause.bound_changes(expected.get("bound"), None if pairs is None else {pair: one["target"] for pair, one in pairs.items()})
        if restores and expected.get("bound") is None:
            repair.steps = [fixes[one] for one in missing]
            return fixes[missing[0]], (None if len(missing) == 1 else "then " + "; then ".join("`" + fixes[one] + "`" for one in missing[1:]))
        proven = [_restoring(pair, was, (pairs or {}).get(pair) or {}, selector=selector, worker_id=worker_id)
                  for pair, was, now in changed if now == ("unresolved",)]
        if changed and len(proven) == len(changed) and all(proven) and expected["worker_id"] == worker_id:
            repair.steps = list(proven)
            return proven[0], (None if len(proven) == 1 else "then " + "; then ".join("`" + one + "`" for one in proven[1:]))
        if changed and sorted(expected["accounts"]) == sorted(held["accounts"]) and sorted(expected["unresolved"]) == sorted(
                {one["reference"] for one in held["unresolved"]}):
            # The worker delivers the same accounts as a whole, so only the pairs themselves say what changed.
            return None, ("no supported command restores it: " + account_pause.changes_said(changed) + ": put each back as it was "
                          "admitted (worker " + expected["worker_id"] + "'s registry is " + str(deployment.get("credential_sources"))
                          + ") and this attempt continues")
        was = (" and ".join((["broker account " + ", ".join(expected["accounts"])] if expected["accounts"] else [])
                            + (["unresolved reference " + ", ".join(expected["unresolved"])] if expected["unresolved"] else []))
               or "no broker account")
        # Job 06F: a reference that names nothing any more does not say which source it named: the admitted one is said.
        lost = [str(target[2]) for _, target, now in changed if now == ("unresolved",) and target[0] == "broker" and len(target) > 2]
        was += " (admitted source " + ", ".join(lost) + ")" if lost else ""
        return None, ("no supported command points a credential reference at another broker account: make worker "
                      + expected["worker_id"] + " deliver " + was + " again (its registry is " + str(deployment.get("credential_sources"))
                      + ") and this attempt continues")

    return repair


def cancel_exit(jobs, selector, *, job_id, attempt_id, worker_id, reason=None, act="05U:replace-run", job=None):
    """Round 7 (R2; owner: cancel is the acceptable worst case, no dead ends). THE OTHER EXIT of every credential
    hold: `{"cancel", "replace"}`, the two complete installed commands that cancel the held Run and re-run its
    Job, or `{"note"}` saying plainly why none can be printed. Round 8 (P3): the cancel names the held Run
    itself (`job cancel J --run R`), never "the Job's current Run", which a re-run changes.

    The Job is the Run's own, as the Job store records it; the replacement names the held Run (`--expect-run`)
    under a request id derived from the held attempt, so the printed command replays instead of repeating.
    05S: another refusal whose one exit is a new Run gives its own `reason` and `act` (the request id's origin);
    round 5: and `job`, the Job its own stage names, when the store could not be read for it (nothing is read then)."""
    import uuid
    from baton_v12.job_manager import account_pause, worker_lock

    if selector is None:
        return dict(note=worker_lock.NO_SELECTOR)
    job = job if job is not None else account_pause.job_of_run(jobs, job_id)
    if job is None:
        return dict(note="no command is printed: this attempt names no Run of a Job in this store")
    # Job 05K: another hold of an attempt that can only be left by cancelling states its own reason.
    reason = reason or "credential mapping of worker " + str(worker_id) + " changed after admission"
    request = uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL, "baton:" + act + ":" + attempt_id).bytes, version=4)
    # Round 8 (P3): THE CANCEL NAMES THE RUN IT WAS PRINTED FOR (`--run R`), so pasting it again after the Job was
    # re-run cannot cancel the successor Run. 06K: one builder, shared with the cost tier's nomination.
    return worker_lock.leave(selector, job=job, run=job_id, reason=reason, request=request)


def gate(jobs, deployment, *, worker_id, role, pooled=False, bind_role=True):
    """The admission gate of a physical attempt, asked before its fresh admission and before EVERY delivery.

    `worker_id` is the ACTUAL worker the attempt runs on. Each time the
    returned callable resolves, outside any transaction (DB-1), the instance
    selector and the worker's canonical accounts AS THE REGISTRY RESOLVES THEM
    NOW, then performs the one journalled act `account_pause.admit_unpooled`.
    That act raises the WAIT refusal of a pause, refuses a delivery whose
    role, worker or accounts differ from the attempt's journalled selection
    (journalling the diagnostic and its remedy), and answers the selection."""
    from baton_v12.job_manager import account_pause, worker_lock
    from tools import user_credentials

    def admit(attempt_id, *, job_id=None, stage_id=None, failure_key=None, seen=None, holder=None, ceiling=None):
        selector, pairs = worker_lock.selector_of(jobs), {}
        held = of_deployment(deployment, worker_id=worker_id, selector=selector, pooled=pooled, pairs=pairs)
        # Round 6: the binding of THIS read, pair by pair. The gate journals it with a selection it decides
        # now, and holds this pass to the one an earlier pass journalled.
        bound = {pair: one["target"] for pair, one in pairs.items()}
        # Job 0A9: asked for the Run's own provider-turn ceiling, the delivery's (`ceiling`) when it delivers, else
        # the Run's as its Job owner reads it -- the Run named by the caller, else the attempt's journalled
        # selection, else its pool reservation.
        if ceiling is None:
            run = job_id or (account_pause.admission_of(jobs, attempt_id) or account_pause._reserved(jobs, attempt_id)
                             or {}).get("job_id")
            ceiling = user_credentials.RunCeiling.of_run(jobs, run)
        busy = in_use(pairs, ceiling=ceiling, selector=selector, key=("login-in-use", attempt_id), holder=holder)
        decided = account_pause.admit_unpooled(jobs, attempt_id=attempt_id, role=role, worker_id=worker_id,
                                               accounts=held["accounts"], unresolved=held["unresolved"], selector=selector,
                                               job_id=job_id, stage_id=stage_id, failure_key=failure_key, bind_role=bind_role,
                                               repair=_repair(deployment, held, worker_id=worker_id, selector=selector, pairs=pairs), bound=bound,
                                               leave=lambda run: cancel_exit(jobs, selector, job_id=run, attempt_id=attempt_id,
                                                                             worker_id=worker_id), in_use=busy)
        if seen is not None:
            seen["bound"] = bound
        return decided

    return admit


def too_short_exits(jobs, run, short):
    """Job 0A9 (review r2, D): THE RECOVERY of Run `run`, whose provider-turn ceiling no token the provider issues
    outlives (`user_credentials.TooShortForTurn`). A Run keeps its ceiling (a replacement inherits it) and `job schedule`
    starts only a Job with no Run, so: cancel exactly this Run, create the Job that supersedes it, schedule that Job
    with a ceiling the token outlives, then finish this one naming it (`job_words.successor_exits`, D46). When no
    ceiling fits (`user_credentials.longest_turn`: the token lives less than the floor plus the margin) only the cancel and `account refresh` (which
    refreshes every registered login due for the ceiling a new Run takes) remain."""
    from baton_v12.job_manager import account_pause, job_words, templates, worker_lock
    from tools import user_credentials
    selector = worker_lock.selector_of(jobs)
    job = None if selector is None else account_pause.job_of_run(jobs, run)
    if job is None:
        return [exit_data.exit("cancel", None, "cancel this Run (" + (worker_lock.NO_SELECTOR if selector is None else
                                "this store names no Job for it") + ")")]
    cancel = job_words.word_exit("cancel", job_words.cancel_run(job, run, selector, reason="its provider-turn ceiling "
                                 "outlives every token the provider issues"), "cancel this Run with this command")
    if short.longest_turn is None:
        shortest = user_credentials.required_validity_seconds(user_credentials.RunCeiling.fixed(0))
        return [cancel, job_words.word_exit("refresh", ["account", "refresh", "--instance", selector, "--request-id",
                                                        "<new-uuid>"],
                                            "no provider-turn ceiling fits: the provider's freshly refreshed token lives "
                                            + str(short.lifetime) + " seconds, less than the " + str(shortest) +
                                            " seconds even the shortest ceiling needs (max(floor, ceiling) + margin); "
                                            "refresh the instance's logins, then check that the provider issues longer "
                                            "tokens")]
    supersede, finish = job_words.successor_exits(job, selector)
    schedule = job_words.word_exit("schedule", [*templates.schedule_words("<new-job>", selector),
                                                "--provider-turn-seconds", str(short.longest_turn)],
                                   "then schedule the new Job with a provider-turn ceiling its token outlives (at most "
                                   + str(short.longest_turn) + " seconds); a replacement Run of this Job would keep "
                                   "this ceiling")
    return [cancel, supersede, schedule, finish]


def too_short_refusal(jobs, run, short):
    """The refusal of a delivery to Run `run` that no token outlives: what `short` says, and `too_short_exits`."""
    return exit_data.refusal("refused", "precondition", str(short), too_short_exits(jobs, run, short))


class _Bound:
    """A credential provider that materializes ONLY the journalled selection of one attempt.

    Round 5: it holds the Job store, the attempt and its journalled selection.
    A3: a reference the registry no longer names is a change of that
    selection, a hold and never an ending. A4: the hold is journalled HERE,
    before it is raised, with the expected and the actual identity, the
    remedy and the proof that nothing was delivered; the gate's own clearance
    ends it when a later pass succeeds.

    Round 6 (A1, A3): the registry reader is handed the selection's BINDING
    (`canonical`): each `(provider, reference)` pair to the exact target the
    gate validated for it. It is the journalled `bound` member of the
    selection; a selection journalled without one (decided before round 6) is
    held, as in round 5, to what the gate's own read of this pass resolved
    (`bound`). Job 06F: so is a broker pair journalled by an earlier build
    with the account's name only, and one whose account directory did not
    exist at admission: the journalled target is held at the gate as it was
    journalled, and the read to the exact source of this pass.

    Round 8 (P1): a journalled binding of NO pair (`[]`) is a binding: the
    read is held to it as the map `{}`, so every pair is one it never bound
    and nothing is delivered. Only a selection with no `bound` member at all
    falls back to this pass's read. P2: the hold journals its exits
    structured (`exits`), each command its own member."""

    def __init__(self, inner, *, store, attempt_id, selection, bound, deployment, worker_id, role, pooled, ceiling):
        from baton_v12.job_manager import account_pause
        # Job 0A9: the Run's provider-turn ceiling every read of this delivery must outlive (`RunCeiling`).
        self._ceiling = ceiling

        self._inner, self._store, self._attempt_id, self._selection = inner, store, attempt_id, selection
        self._deployment, self._worker_id, self._role, self._pooled = deployment, worker_id, role, pooled
        self._restorable = True
        journalled = account_pause.bound_of(selection)
        self._canonical = dict(bound) if journalled is None else {
            pair: bound[pair] if pair in bound and account_pause.same_target(target, bound[pair]) else target
            for pair, target in journalled.items()}

    def materializing_into_receipt(self):
        """Round 3 (owner KISS): the launch path says so when it materializes inside a provider home's credential
        initialization, whose receipt a hold leaves behind: restoring cannot continue the attempt, so a hold from
        here on offers no restore exit (`account_pause.UNRESTORABLE`)."""
        self._restorable = False

    def _held(self, changed, pair):
        """The journalled hold of a selection that changed at materialization (A4)."""
        from baton_v12.job_manager import account_pause, worker_lock

        selection = self._selection
        expected = dict(role=selection["role"], worker_id=selection["worker_id"], accounts=sorted(selection["accounts"]),
                        unresolved=sorted(selection.get("unresolved") or ()), at=selection["at"])
        said = "; this hold is journalled and clears by itself when the mapping is restored"
        restore = (f"restore worker {expected['worker_id']}'s credential mapping to "
                   f"{account_pause._delivering(expected['accounts'], expected['unresolved'])} and this attempt continues")
        exits, leave, unexaminable = restore, None, []
        try:
            # Round 7 (R2): BOTH EXITS, in the hold itself: restore what was admitted, or cancel and re-run.
            selector, pairs = worker_lock.selector_of(self._store), {}
            leave = cancel_exit(self._store, selector, job_id=selection.get("job_id"), attempt_id=self._attempt_id,
                                worker_id=self._worker_id)
            exits = restore + "; or " + account_pause.leave_said(leave)
            now = of_deployment(self._deployment, worker_id=self._worker_id, selector=selector, pooled=self._pooled, pairs=pairs)
            # Job 06F (class A): each cause `examine` gave, this read's own first, travels with the hold unchanged.
            met = (changed.actual or {}).get("unexaminable") if isinstance(changed.actual, dict) else None
            unexaminable = list(dict.fromkeys(([f"reference {pair[0]}:{pair[1]}: {met}"] if met else [])
                                              + account_pause.unexamined_of({one: target["target"] for one, target in pairs.items()})))
            repair = _repair(self._deployment, now, worker_id=self._worker_id, selector=selector, pairs=pairs)
            fix, advice = repair(dict(expected, bound=selection.get("bound")))
            advice = advice or ("no supported command re-admits it under another identity: " + restore)
            restorable = self._restorable and not account_pause.unrestorable(self._store, self._attempt_id)
            if not restorable:
                fix, advice, repair.steps = None, account_pause.UNRESTORABLE, []
                said = "; this hold is journalled"
            exits = (f"`{fix}` restores it" if fix else advice) + "; or " + account_pause.leave_said(leave)
            account_pause._journal_wait(self._store, dict(
                attempt_id=self._attempt_id, job_id=selection.get("job_id"), stage_id=selection.get("stage_id"),
                failure_key=selection.get("failure_key"), **({"pooled": True} if selection.get("pooled") else {}),
                role=self._role, worker_id=self._worker_id, accounts=sorted(now["accounts"]),
                unresolved=[dict(one) for one in now["unresolved"]], cause="identity", expected=expected, actual=changed.actual,
                fix=fix, advice=advice, delivered=False, proof="refused at materialization, before any byte was delivered",
                exits=account_pause.exits_of(repair.steps, leave, restorable=restorable), **({} if restorable else {"restorable": False}),
                **({"unexamined": unexaminable} if unexaminable else {})))
        except Exception as failure:                         # noqa: BLE001
            # The hold itself is safe (nothing is delivered and the next pass asks again); only its diagnostic is missing.
            said = ("; this hold could NOT be journalled (" + (str(getattr(failure, "message", None) or failure) or type(failure).__name__)
                    + "), so status does not show it: nothing is delivered and the next pass asks again")
        # Job 06F: the cause leads what is said (class A); `Held` bounds the message as composed (class B).
        return account_pause.Held("refused", "precondition", str(changed) + said + ": "
                                  + ("cannot be examined: " + "; ".join(unexaminable) + "; " if unexaminable else "") + exits)

    def _in_use(self, busy):
        """The journalled hold of a read the broker refused because its login is in use (`account_pause.hold_in_use`)."""
        from baton_v12.job_manager import account_pause, worker_lock
        from tools import account_command, credential_broker

        selection = self._selection
        name = account_command.next_login(busy.account, busy.root)
        fix = fresh_line(worker_lock.selector_of(self._store), ["account", "add", name], "login-in-use", self._attempt_id) if name else None
        try:
            account_pause.hold_in_use(self._store, dict(
                attempt_id=self._attempt_id, job_id=selection.get("job_id"), stage_id=selection.get("stage_id"),
                failure_key=selection.get("failure_key"), **({"pooled": True} if selection.get("pooled") else {}),
                role=self._role, worker_id=self._worker_id, accounts=sorted(selection["accounts"]), unresolved=[]),
                dict(said=str(credential_broker.LoginInUse(busy.account, busy.holders)), holders=busy.holders, fix=fix))
        except account_pause.LoginInUse as held:
            return held

    def _resolve(self, provider, reference, **given):
        from tools import user_credentials

        if isinstance(self._inner, user_credentials.UserCredentialSources):
            # The registry reader itself holds the source it is about to read to the journalled selection.
            try:
                return self._inner.resolve(provider, reference, ceiling=self._ceiling, canonical=self._canonical, **given)
            except user_credentials.LoginInUse as busy:
                # Owner ruling 2026-12-24: the broker refused to refresh a login another live holder uses: a wait.
                raise self._in_use(busy) from None
            except user_credentials.TooShortForTurn as short:
                # Job 0A9: the Run's ceiling outlives any token the provider issues; its exits, as data.
                raise too_short_refusal(self._store, self._selection.get("job_id"), short) from None
            except user_credentials.SelectionChanged as changed:
                # The selection changed between the gate and this read. An ordinary hold, never an ending. (A pair
                # the selection ITSELF binds as unresolved, and that still resolves to nothing, did not change: the
                # reader answers it with its ordinary refusal, by the exact pair, and it never arrives here.)
                raise self._held(changed, (provider, reference)) from None
        # An injected capability (a deterministic fixture) reads no registry: there is no alias to re-resolve.
        return (self._inner.resolve_file if given else self._inner)(provider, reference)

    def __call__(self, provider, reference):
        return self._resolve(provider, reference)

    def __getattr__(self, name):
        if name == "resolve_file" and hasattr(self._inner, "resolve_file"):
            return lambda provider, reference: self._resolve(provider, reference, subscription_file=True)
        raise AttributeError(name)


class Delivery:
    """ONE WORKER'S CREDENTIAL PROVIDER, PROVEN PER DELIVERY (round 4, U2').

    It is the provider the worker was composed with, plus `for_attempt`: the
    launch path asks it before it prepares a delivery and again where the
    credential is materialized. Each ask runs the gate with the mapping as it
    resolves then and answers a provider bound to the journalled selection,
    pair by pair (round 6).
    Asked only for an attempt whose runtime the control store does not hold
    yet; a started runtime is delivered nothing again."""

    def __init__(self, inner, jobs, deployment, *, worker_id, role, pooled):
        self._inner, self._jobs = inner, jobs
        self._given = dict(deployment=deployment, worker_id=worker_id, role=role, pooled=pooled)
        self._gate = gate(jobs, deployment, worker_id=worker_id, role=role, pooled=pooled, bind_role=False)

    def __call__(self, provider, reference):
        return self._inner(provider, reference)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._inner, name)

    def for_attempt(self, attempt_id, holder=None, *, ceiling):
        """`holder`: the credential root this attempt delivers into (owner, 2026-12-24: its own surviving lease
        never blocks its retry). `ceiling` (Job 0A9, required): the Run's provider-turn ceiling
        (`user_credentials.RunCeiling`) the gate's in-use read and every read of the delivery must outlive."""
        seen = {}
        selection = self._gate(attempt_id, seen=seen, holder=holder, ceiling=ceiling)
        return _Bound(self._inner, store=self._jobs, attempt_id=attempt_id, selection=selection, bound=seen["bound"],
                      ceiling=ceiling, **self._given)


def delivery(provider, jobs, deployment, *, worker_id, role, pooled):
    """`provider` proven per delivery, or unchanged when the worker delivers no credential (None)."""
    return provider if provider is None else Delivery(provider, jobs, deployment, worker_id=worker_id, role=role, pooled=pooled)


def freeze(jobs, configuration, *, source):
    """Freeze every configured execution's canonical accounts in the Job store journal (unchanged: no write)."""
    from baton_v12.job_manager import account_pause, worker_lock

    return account_pause.record_identities(jobs, of_configuration(configuration, selector=worker_lock.selector_of(jobs)),
                                           source=source)
