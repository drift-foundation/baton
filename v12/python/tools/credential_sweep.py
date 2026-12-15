"""Job 04C: destroy credential slots whose attempt has ENDED, by the store.

An ending that skipped the credential teardown (an owner settlement of an
already destroyed runtime, a cancelled review retired by settlement, a
container removed outside the manager, a manager stopped mid-ending) left the
attempt's volatile slot under `<credential_home>/credentials/<attempt>/` and its
lifecycle record `<credential_home>/credential-state/<attempt>.json` saying
`live` for good. This sweep is the convergent ending for all of them.

THE DECISION IS THE CONTROL STORE'S, never a file's age or a record's word. An
attempt's credential material is removed only when its durable runtime row says
the execution can no longer hold the mount:

  execution_runtime `destroyed`                      the runtime is positively gone
  execution_runtime `not-started`, cleanup settled   no runtime ever received it

Everything else is KEPT and reported with why: a running, stopping, quiescent
or uncertain runtime may still hold the mount (an `uncertain` one leaves only
through the owner's explicit absence confirmation), and an attempt the store
does not know is not evidence about anything.

The removal is `CredentialHome.tear_down_orphan`: unlink and prove absence,
root before record. No bearer byte is ever opened or reported; the answer
names paths only. Idempotent: a second sweep finds nothing to remove.

Run by the serving manager at startup and after each between-sweeps round of
owner requests, and by the owner as `instance credential-sweep --instance
<instance.json>`.
"""
import json
import os
import sys

from baton_v12.contracts import ContractRefusal
from baton_v12.worker_manager import attempts, boundaries, credentials
from tools import command_errors

COMMANDS = ("credential-sweep",)
SCHEMA = "baton.v12.credential-sweep/1"
SETTLED_CLEANUP = ("complete", "retained")


def ended(control, attempt_id):
    """(True, None) when the store shows the attempt can no longer hold its slot, else (False, why)."""
    runtime = attempts.attempt_runtime_of(control, attempt_id)
    if runtime is None:
        return False, "the control store has no attempt by this id; nothing proves it ended"
    state, cleanup = runtime["execution_runtime"], runtime["cleanup"]
    if state == "destroyed":
        return True, None
    if state == "not-started" and cleanup in SETTLED_CLEANUP:
        return True, None
    return False, f"runtime {state}, cleanup {cleanup}; a runtime that may still hold the mount keeps its slot"


def held_attempts(home):
    """Attempt ids with a volatile root or a lifecycle record under one home. Names only, nothing read."""
    found = set()
    holding = os.path.join(home.place, "credentials")
    states = os.path.join(home.place, "credential-state")
    if os.path.isdir(holding):
        found.update(os.listdir(holding))
    if os.path.isdir(states):
        found.update(name[:-len(".json")] for name in os.listdir(states) if name.endswith(".json"))
    return sorted(found)


def sweep(control, homes):
    """Remove every ended attempt's slot and record under `homes`; report paths only."""
    removed, kept, failed = [], [], []
    seen = set()
    for place in homes:
        home = place if type(place) is credentials.CredentialHome else credentials.CredentialHome(place)
        if home.place in seen:
            continue
        seen.add(home.place)
        for name in held_attempts(home):
            try:
                attempt = boundaries.identity(name, "a credential attempt id")
            except ContractRefusal:
                kept.append({"path": os.path.join(home.place, "credentials", name), "why": "not an attempt id"})
                continue
            root, record = home.volatile_root(attempt), home.state_path(attempt)
            present = [one for one in (root, record) if os.path.lexists(one)]
            finished, why = ended(control, attempt)
            if not finished:
                kept.extend({"path": one, "attempt_id": attempt, "why": why} for one in present)
                continue
            try:
                home.tear_down_orphan(attempt)
            except ContractRefusal as refusal:
                failed.extend({"path": one, "attempt_id": attempt, "why": refusal.code} for one in present
                              if os.path.lexists(one))
            removed.extend(one for one in present if not os.path.lexists(one))
    return {"schema": SCHEMA, "removed": removed, "kept": kept, "failed": failed}


def configured_homes(configuration):
    """Every credential home a deployment document names (one per instance in practice)."""
    homes = []
    if type(configuration) is dict:
        if type(configuration.get("credential_home")) is str:
            homes.append(configuration["credential_home"])
        judges = configuration.get("result_judgment_workers")
        judging = [one for group in judges.values() if type(group) is dict for one in group.values()] \
            if type(judges) is dict else []
        for worker in [*(configuration.get("workers") or ()), *judging]:
            deployment = worker.get("deployment") if type(worker) is dict else None
            if type(deployment) is dict and type(deployment.get("credential_home")) is str:
                homes.append(deployment["credential_home"])
    return sorted(set(homes))


def serving_sweep(control, configuration, stream=None):
    """The manager's own pass: never stops serving, always says what it did."""
    homes = configured_homes(configuration)
    if not homes:
        return None
    try:
        report = sweep(control, homes)
    except (ContractRefusal, OSError) as failure:
        print(f"credential sweep refused: {type(failure).__name__}; run `instance credential-sweep "
              f"--instance <instance.json>` to retry and see what is held", file=stream or sys.stderr, flush=True)
        return None
    for path in report["removed"]:
        print(f"credential sweep removed {path}", file=stream or sys.stderr, flush=True)
    for one in report["failed"]:
        print(f"credential sweep could not prove {one['path']} gone ({one['why']}); remove it by hand "
              f"after checking no container mounts it, then run `instance credential-sweep`",
              file=stream or sys.stderr, flush=True)
    return report


def main(argv, *, clock=None, stream=None, prog=None, command=None):
    parser = command_errors.ArgumentParser(
        prog=prog or "baton-v12-stack instance credential-sweep",
        description="Remove credential slots and lifecycle records of attempts the control store shows ended; "
                    "keeps every slot whose runtime may still hold it. Prints removed, kept and failed paths.")
    if command is None:
        parser.add_argument("command", choices=COMMANDS)
    else:
        parser.set_defaults(command=command)
    parser.add_argument("--instance", required=True, help="installed instance.json selector")
    args = parser.parse_args(argv)
    from datetime import datetime, timezone
    from tools import instance
    from baton_v12.worker_manager import ControlStore
    clock = clock or (lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"))
    try:
        selector = instance.read(args.instance)
        with open(selector["deployment"], "rb") as reading:
            configuration = json.loads(reading.read())
        with ControlStore.open_readonly(selector["control_store"], incarnation="credential-sweep", clock=clock) as control:
            report = sweep(control, configured_homes(configuration))
    except (ContractRefusal, instance.InstanceRefusal, OSError, ValueError, KeyError) as failure:
        message = getattr(failure, "message", None) or type(failure).__name__
        if command_errors.active():
            command_errors.diagnostic(f"refused: credential sweep could not read the instance ({message}); "
                                      f"check `--instance` names the installed instance.json")
            return 1
        print(json.dumps({"schema": SCHEMA, "state": "refused", "reason": message}), file=stream or sys.stdout)
        return 1
    print(json.dumps(report, sort_keys=True, indent=2), file=stream or sys.stdout)
    return 2 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
