"""Instance-addressed Job cancellation request and status; no serving composition.

W383215 / DESIGN LIM-5. `cancel-job` journals the request and the admission
fence in the installed instance's Job store and reports what the stores say
about its targets; `cancel-status` is the same report, read-only. Neither
composes a deployment, opens an Authority, mints a session, takes the serving
manager's instance guard or touches a container: the serving sweep carries the
request out through the existing owners on its own ticks, and a manager that is
not running is reported as targets that are still pending, never as ceased.

WHY NO MANAGER GUARD. The guard says "one manager acts on this instance", and a
request that took it could not be made while the manager serves -- which is
exactly when an operator needs it. The Job store's own journal serialises the
request: the same Job and reason replay one committed record, another reason
collides, and the serving ticks interleave with it by the database's lock.
"""
from tools import command_errors
import argparse
import hashlib
from contextlib import ExitStack
import json
from pathlib import Path
import sys

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (JobStore, cancellation,
                                   submission)
from baton_v12.worker_manager import ControlStore, boundaries
from tools import instance

# W383217 moved this to /2: the answer carries `control`, the Job's admitted
# finite control and derived deadlines, and the cancellation report names its
# trigger (an operator request or a deadline expiry).
SCHEMA = "baton.v12.installed-cancellation/2"
COMMANDS = ("cancel-job", "cancel-status")


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _document(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as fault:
        _refuse("deployment document is unreadable: " + type(fault).__name__)


def _binding(selector, configuration):
    """The same installed binding the settlement commands recognise."""
    return {"instance": selector["destination"],
            "authority_uuid": selector["authority_uuid"],
            "runtime_digest": selector["runtime"]["digest"],
            "deployment_digest": "sha256:" + hashlib.sha256(json.dumps(
                configuration, sort_keys=True, separators=(",", ":"),
                ensure_ascii=True, allow_nan=False).encode("utf-8")).hexdigest(),
            "job_store": selector["job_store"],
            "control_store": selector["control_store"]}


def execute(command, selector_path, *, job_id, reason=None, clock=None):
    """Compose the public owners over the stores the installed selector names."""
    from tools.job_manager import _utc_clock
    clock = clock or _utc_clock()
    if command not in COMMANDS:
        _refuse("unknown installed cancellation command")
    boundaries.identity(job_id, "a Job id")
    selector = instance.read(selector_path)
    instance.verify(selector)
    configuration = _document(selector["deployment"])
    places = instance.layout(selector["destination"])
    if configuration.get("authority_uuid") != selector["authority_uuid"] \
            or Path(configuration.get("authority_store", "")).resolve() \
            != Path(places["authority_store"]).resolve():
        _refuse("cancellation deployment and instance Authority do not agree")
    binding = _binding(selector, configuration)
    with ExitStack() as opened:
        # RECOGNITION FIRST, READ-ONLY. An existing store at this build's
        # version holding this Job is what a writable open may follow.
        reader = opened.enter_context(JobStore.open_readonly(
            selector["job_store"], authority_uuid=selector["authority_uuid"],
            incarnation="cancellation-reader", clock=clock))
        if submission.job_of(reader, job_id) is None:
            _refuse("cancellation Job does not exist in this instance")
        jobs = reader
        request = None
        if command == "cancel-job":
            if reason is None or not str(reason).strip():
                _refuse("cancel-job carries the operator's own --reason")
            jobs = opened.enter_context(JobStore.open(
                selector["job_store"],
                authority_uuid=selector["authority_uuid"],
                incarnation="cancellation", clock=clock))
            request = cancellation.request(jobs, job_id=job_id, reason=reason)
        if request is None:
            request = cancellation.fence_of(jobs, job_id)
    # 07F round 5 (R1): ONE SNAPSHOT. The request is journalled and these stores released; the cancellation
    # and control reports and the Run's word all come from THE status read scoped to this Run
    # (`job_status.read`), so `job cancel` can never print `within-bound` beside a `shutdown complete` reason.
    answer = {"schema": SCHEMA, "command": command, "binding": binding, "job_id": job_id, "request": request}
    answer.update(_read(selector, job_id, clock))
    with ExitStack() as opened:
        jobs = opened.enter_context(JobStore.open_readonly(
            selector["job_store"], authority_uuid=selector["authority_uuid"],
            incarnation="cancellation-reader", clock=clock))
        control = opened.enter_context(ControlStore.open_readonly(
            selector["control_store"], incarnation="cancellation-reader",
            clock=clock))
        exits = _owner_exits(jobs, control, answer["cancellation"], configuration, selector_path)
    if exits:
        answer["waiting"] = exits
    return answer


def _read(selector, job_id, clock):
    """`cancellation`, `control` and `run` (word, reason) of this Run, from one `job_status.read`."""
    from tools import job_status
    try:
        document = job_status.read(instance.settings(selector), clock=clock, job_ids=[job_id])
        job = next(one for one in document["jobs"] if one["job_id"] == job_id)
        word, reason = job_status.run_words(document, [job_id])[job_id]
    except Exception as failure:                              # noqa: BLE001 -- the request above stands either way
        why = "this Run's status could not be read: " + str(getattr(failure, "message", failure))
        return {"cancellation": None, "control": None, "run": {"word": "UNKNOWN", "reason": why}}
    return {"cancellation": job.get("cancellation"), "control": job.get("control"), "run": {"word": word, "reason": reason}}


def _owner_exits(jobs, control, report, configuration, selector_path):
    """05L-D: what an unsettled direct integration target waits for.

    The serving manager settles a cancelled integration itself: it finds the
    start's container by its journalled name, removes it by its id, records
    what Docker then answers, and ends the attempt. So an entry here is either that pending
    work, with the command that asks now and prints what it did, or the one ending that
    stays the owner's: a stopped runtime whose target evidence is kept until
    `attempt end-integration`. Each entry names the exact attempt and a
    complete command; nothing is performed.
    """
    import shlex
    from baton_v12.worker_manager import attempts
    if report is None or configuration.get("integration_preparation") is True:
        return []
    kinds = {row["stage_id"]: row["kind"] for row in submission.stage_rows(jobs)}
    exits = []
    for target in report["targets"]:
        attempt_id = target["attempt_id"]
        if attempt_id is None or kinds.get(target["stage_id"]) != "integration":
            continue
        try:
            row = attempts._require_attempt(control, attempt_id)
        except ContractRefusal:
            continue
        if row["execution_runtime"] == "not-started" or row["cleanup"] in ("complete", "retained"):
            continue

        def command(verb):
            return command_errors.installed_line(["attempt", verb, "--attempt", shlex.quote(attempt_id),
                                                  "--instance", shlex.quote(selector_path)])
        if row["execution_runtime"] in ("quiescent", "destroyed"):
            exits.append({"stage_id": target["stage_id"], "attempt_id": attempt_id, "state": "ending-pending",
                          "waiting_for": "the integration runtime has stopped; the serving manager ends a cancelled "
                                         "integration on its next tick unless its target is held, and the command "
                                         "ends it now and keeps a held target's evidence",
                          "command": command("end-integration")})
        else:
            exits.append({"stage_id": target["stage_id"], "attempt_id": attempt_id, "state": "start-settlement-pending",
                          "waiting_for": "the serving manager fences this cancelled integration, finds its container by "
                                         "its journalled name, removes it by its id and records what Docker then answers, on "
                                         "its next tick; the command asks now and prints only what it did (`removed` "
                                         "and `cancellation`: the container removed and the cancellation committed, "
                                         "or the container attached with the cancellation still pending)",
                          "command": command("resolve-start")})
    return exits


def main(argv, *, clock=None, stream=None):
    parser = command_errors.ArgumentParser(prog="manager cancellation")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--instance", default=None,
                        help="installed instance.json selector (default: this command's own instance)")
    parser.add_argument("--job", required=True, help="the Job to cancel")
    parser.add_argument("--reason", default=None,
                        help="the operator's own reason; required by "
                             "cancel-job and refused by cancel-status")
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance if args.instance is not None else instance.own_selector())
    if args.command == "cancel-job" and args.reason is None:
        parser.error("cancel-job needs --reason")
    if args.command == "cancel-status" and args.reason is not None:
        parser.error("cancel-status takes no --reason")
    answer = execute(args.command, args.instance, job_id=args.job,
                     reason=args.reason, clock=clock)
    print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
    return 0
