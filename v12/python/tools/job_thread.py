"""Read main, post notes or rulings, or answer a request while services run or are stopped."""
from tools import command_errors
import argparse
import json
import sys

from baton_v12.authority import Authority
from baton_v12.job_manager import JobStore, main_thread
from tools import instance


def main(argv=None, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    from tools.manual_job import _owner_actor

    parser = command_errors.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Actions:\n  read  Read the main conversation (default).\n  note  Post an owner note.\n  ruling  Post a standing owner ruling.\n  withdraw  Withdraw a standing ruling.\n  answer  Answer a phase request.")
    parser.add_argument("action", nargs="?", default="read", choices=("read", "note", "ruling", "withdraw", "answer"))
    parser.add_argument("--instance", required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument("--thread", default="main", choices=("main",))
    parser.add_argument("--body")
    command_errors.request_id(parser, dest="operation", retired=("--operation", "--operation-id"))
    parser.add_argument("--request", help="answer: the phase request being answered (its id), not a retry identity")
    parser.add_argument("--phase")
    parser.add_argument("--checkpoint")
    parser.add_argument("--standing", action="store_true", help="designate a targeted answer as a standing ruling")
    parser.add_argument("--supersedes", action="append", default=[], metavar="MESSAGE_ID", help="replace an earlier same-Job ruling (repeatable)")
    args = parser.parse_args(argv)
    if args.standing and args.action != "answer":
        parser.error("--standing applies to a targeted answer")
    if args.supersedes and args.action not in ("ruling", "withdraw") and not args.standing:
        parser.error("--supersedes requires a ruling or standing answer")
    if args.action not in ("read", "withdraw") and not args.body:
        parser.error("note, ruling and answer require --body")
    if args.action in ("note", "ruling", "withdraw") and not args.operation:
        parser.error("note, ruling and withdraw require --request-id for safe retries")
    if args.action == "answer" and not all((args.request, args.phase, args.checkpoint)):
        parser.error("answer requires --request, --phase and --checkpoint")
    selector = instance.read(args.instance)
    instance.verify(selector)
    actor = None if args.action == "read" else _owner_actor(selector, args.instance)
    places = instance.layout(selector["destination"])
    opening = JobStore.open_readonly if args.action == "read" else JobStore.open
    with opening(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="main-client", clock=clock or _utc_clock()) as jobs:
        with Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority:
            if args.action == "note":
                main_thread.note(jobs, authority, args.job, args.body, actor=actor, operation_id=args.operation, thread=args.thread)
            elif args.action == "ruling":
                main_thread.ruling(jobs, authority, args.job, args.body, actor=actor, operation_id=args.operation,
                                   supersedes=args.supersedes, thread=args.thread)
            elif args.action == "withdraw":
                if len(args.supersedes) != 1:
                    parser.error("withdraw requires exactly one --supersedes message ID")
                main_thread.withdraw(jobs, authority, args.job, args.supersedes[0], actor=actor, operation_id=args.operation)
            elif args.action == "answer":
                main_thread.answer(jobs, authority, args.job, args.request, args.body, phase=args.phase, checkpoint_id=args.checkpoint, actor=actor, thread=args.thread, standing=args.standing, supersedes=args.supersedes)
            result = main_thread.read(jobs, authority, args.job, thread=args.thread)
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
