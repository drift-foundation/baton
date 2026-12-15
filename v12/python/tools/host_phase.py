"""SCH-2h host phases: MANUAL Run work done on the host, outside every worker.

  open-host-run      open a MANUAL host Run for an existing Work (no stages,
                     no dispatch window); with --phase, also start that phase
  add-host-phase     declare a planned host phase on a MANUAL Run
  start-host-phase   start a host phase (declare it too with --statement);
                     dispatches no worker and reserves no allocation
  note-host-phase    append an attributed note or finding to an open phase
  finish-host-phase  finish an open phase: outcome, evidence locators, note

A host phase may be added to a host Run, to an ordinary Run under manual
control (`manager take-manual-control` first) and to an open MANUAL research
container. `--thread NAME` links the Run's Work thread (for example `host`)
through its latest post. Every act is one journalled Job Store operation:
an exact retry replays its receipt and a conflicting one refuses.
"""
from tools import command_errors
import json
import sys

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, host_phases
from tools import instance

COMMANDS = ("open-host-run", "add-host-phase", "start-host-phase", "note-host-phase", "finish-host-phase")


def _threads(authority, work_id, names, selector_path):
    """Link each named Work thread through its latest post; refuse a missing one with its fix."""
    if names and work_id is None:
        raise ContractRefusal("refused", "precondition", "a MANUAL research container spans no single Work; rerun manager start-host-phase without --thread")
    linked = []
    for name in names or ():
        seen = authority.work_discussion(work_id, name)
        if not seen["threads"]:
            raise ContractRefusal("refused", "precondition", "Work " + work_id + " has no thread " + name
                                  + "; open it first: baton-v12-stack work open-thread --instance " + str(selector_path)
                                  + " --work " + work_id + " --thread " + name + " --operation-id <uuid>")
        linked.append(dict(work_id=work_id, thread=seen["threads"][0]["thread"],
                           through=max((post["seq"] for post in seen["posts"]), default=0)))
    return linked


def main(argv, *, clock=None, stream=None):
    from baton_v12.authority import Authority
    from tools.job_manager import _utc_clock
    from tools.manual_job import _owner_actor

    parser = command_errors.ArgumentParser(prog="manager", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in COMMANDS:
        sub = commands.add_parser(command, description=__doc__)
        sub.add_argument("--instance", required=True, help="installed instance.json selector")
        if command == "open-host-run":
            sub.add_argument("--work", required=True, help="existing Work (compact or full identity)")
            sub.add_argument("--operation", required=True, help="retained operation identity; the Run UUID derives from it")
            sub.add_argument("--phase", help="also start this host phase (e.g. implementation)")
            sub.add_argument("--phase-statement", help="the started phase's statement (default: --statement)")
        else:
            sub.add_argument("--job", required=True, help="the MANUAL Run's UUID")
            sub.add_argument("--phase", required=True, help="host phase name, any word (implementation, review, research, ...)")
        if command in ("open-host-run", "add-host-phase", "start-host-phase"):
            sub.add_argument("--statement", required=command != "start-host-phase", help="what this Run or phase does")
            sub.add_argument("--thread", action="append", default=[], help="link this Work thread (repeatable), e.g. host")
        if command in ("start-host-phase", "add-host-phase"):
            sub.add_argument("--operation", help="client retry identity (accepted; replay is keyed by Run and phase)")
        if command == "note-host-phase":
            sub.add_argument("--body", required=True)
            sub.add_argument("--kind", choices=host_phases.NOTE_KINDS, default="note")
            sub.add_argument("--operation", required=True, help="retained identity of this note; exact retry replays")
        if command == "finish-host-phase":
            sub.add_argument("--outcome", required=True, choices=host_phases.OUTCOMES)
            sub.add_argument("--evidence", required=True, action="append", help="path, commit or digest (repeatable)")
            sub.add_argument("--note", required=True)
            sub.add_argument("--operation", help="client retry identity (accepted; replay is keyed by Run and phase)")
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance)
    selector = instance.read(args.instance)
    instance.verify(selector)
    actor = _owner_actor(selector, args.instance)
    places = instance.layout(selector["destination"])
    with Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority, \
            JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="host-phase",
                          clock=clock or _utc_clock()) as store:
        if args.command == "open-host-run":
            try:
                work_id = authority.resolve_work(args.work)
                authority.project_work(work_id)
            except Exception as error:
                raise ContractRefusal("refused", "precondition", "no such Work " + args.work + " (" + str(error)
                                      + "); list Works with `baton-v12-stack work list --instance " + str(args.instance) + "`") from error
            threads = _threads(authority, work_id, args.thread, args.instance)
            job_id = host_phases.run_id_for(args.operation)
            known = host_phases.host_run_of(store, job_id)
            if known is not None:
                # An exact retry links the threads exactly as first recorded.
                threads = known["threads"] if [one["thread"] for one in known["threads"]] == [one["thread"] for one in threads] else threads
            answer = host_phases.open_run(store, authority, work_id=work_id, display_id=authority.work_display_id(work_id),
                                          statement=args.statement, threads=threads, operation_id=args.operation, actor=actor)
            if args.phase:
                answer = dict(run=answer, phase=host_phases.start_phase(
                    store, authority, answer["job_id"], args.phase, actor=actor,
                    statement=args.phase_statement or args.statement, threads=threads))
        else:
            if args.command in ("add-host-phase", "start-host-phase"):
                threads = []
                if args.thread:
                    threads = _threads(authority, host_phases.work_of(store, args.job), args.thread, args.instance)
                    earlier = next((one for one in host_phases.records_of(store, args.job)
                                    if one.get("phase") == args.phase and "threads" in one), None)
                    if earlier is not None and [one["thread"] for one in earlier["threads"]] == args.thread:
                        threads = earlier["threads"]
            if args.command == "add-host-phase":
                answer = host_phases.add_phase(store, authority, args.job, args.phase, statement=args.statement,
                                               threads=threads, actor=actor)
            elif args.command == "start-host-phase":
                answer = host_phases.start_phase(store, authority, args.job, args.phase, actor=actor,
                                                 statement=args.statement, threads=threads)
            elif args.command == "note-host-phase":
                answer = host_phases.note(store, authority, args.job, args.phase, body=args.body, note_kind=args.kind,
                                          operation_id=args.operation, actor=actor)
            else:
                answer = host_phases.finish(store, authority, args.job, args.phase, outcome=args.outcome,
                                            evidence=args.evidence, note=args.note, actor=actor)
    print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
    return 0
