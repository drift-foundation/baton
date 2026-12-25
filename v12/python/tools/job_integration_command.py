"""`manager record-integration` / `manager decline-integration`: the owner's final integration disposition
for an ordinary Job. W385263; W386746.

    manager record-integration --instance <instance.json> --job <job_id>
        --candidate <accepted head commit> --commit <target commit> --repository <target repository>
    manager decline-integration --instance <instance.json> --job <job_id>
        --candidate <accepted head commit> --reason <the owner's reason>

Add --reference refs/heads/<branch> to verify the exact reviewed delta against
an advanced target, using the accepted checkpoint's retained source repository.
The branch must list --commit. This read-only proof rejects unprovable preimage drift,
extra edits, lost intervening content and ambiguous histories. Omitting
--reference preserves the existing exact-tree operation.

W386746 (owner ruling 2026-11-28): decline-integration records that the Job's
accepted candidate will NOT be integrated. It is final for the Job, bound to the
Job, that candidate and the reason; an identical retry prints the original
receipt (also after a restart), and a different decision -- another reason,
another candidate, or record-integration -- is refused naming the disposition
that exists. The two share one operation identity, so if they race exactly one
succeeds.

Owner decision M386422 (2026-11-26). It works with every service stopped: it opens
the Job store to append one journalled receipt and reads the control store and
the target repository read-only. It starts nothing, changes no stage, attempt,
line, custody or verdict, and prints the receipt as one JSON line. An identical
retry prints the same receipt; a different commit or candidate for a Job that
already has one is refused, as is a candidate that is not the Job's accepted,
retained and importable candidate, or a commit whose tree is not that candidate's.

0A8 (Drift 00K, 2026-12-24): a successful record-integration then closes the Job
satisfying on that recorded integration and archives it -- the one `job finish J`
closure, in the same command. stdout stays the receipt alone (byte-identical on
replay); the closure is said on stderr, and a replay answers the closed Job.
When the closure cannot be composed (a Run still not terminal, or any refusal)
the integration stays recorded and stderr names `job finish J` as the exact
next step, after the refusal's own exits.
"""
from tools import command_errors
from baton_v12.exits import attach, exit as _exit
import argparse
import json
import shlex
import sys

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, job_integration
from baton_v12.job_manager.reading import _ReadOnly
from baton_v12.worker_manager import ControlStore
from tools import instance

COMMANDS = ("record-integration", "decline-integration")


def _missing_candidate(refusal, args):
    """07H: the kept candidate is gone, so its integration cannot be proved; the owner marks the Run
    completed with a message (a commit or anything else) instead."""
    from tools import cli_renames
    job = cli_renames._job_of_run(["--instance", args.instance], args.job) or "<job>"
    complete = ["job", "complete-run", job, "--run", args.job, "--instance", args.instance, "--message",
                "Integrated as " + str(args.commit)]
    said = command_errors.CommandRefusal(refusal.message + "; the candidate's bytes are no longer kept, so its integration cannot "
                                         "be proved. Mark the Run completed with your message instead: `"
                                         + shlex.join(command_errors.installed_argv(complete)) + "`; nothing was recorded")
    attach(said, [_exit("Complete", command_errors.installed_argv(complete), "mark Run " + args.job + " COMPLETED with your message")])
    return said


def main(argv, *, clock=None, stream=None, job=None):
    from tools.job_manager import _utc_clock
    from tools.manual_job import _owner_actor

    parser = command_errors.ArgumentParser(prog="manager record-integration", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--instance", required=True, help="the installed instance.json selector")
    parser.add_argument("--job", required=True, help="the ordinary Job's identity")
    parser.add_argument("--candidate", required=True, help="the accepted candidate's head commit, in full")
    parser.add_argument("--commit", help="record-integration: the existing target commit the candidate was integrated as")
    parser.add_argument("--repository", help="record-integration: absolute path of the target repository holding that commit")
    parser.add_argument("--reference", help="record-integration: selected full branch ref for retained delta proof")
    parser.add_argument("--reason", help="decline-integration: the owner's reason, kept exactly")
    args = parser.parse_args(argv)
    if args.command == "record-integration" and (args.commit is None or args.repository is None or args.reason is not None):
        parser.error("record-integration takes --commit and --repository, and no --reason")
    if args.command == "decline-integration" and (args.reason is None or args.commit is not None or args.repository is not None or args.reference is not None):
        parser.error("decline-integration takes --reason, and no --commit or --repository")
    selector = instance.read(args.instance)
    instance.verify(selector)
    actor = _owner_actor(selector, args.instance)
    target = job_integration.target_commit(args.repository, args.commit) if args.command == "record-integration" else None
    if args.reference is not None:
        target = {"repository": args.repository, "reference": args.reference, "revision": target["commit"]}
    clock = clock or _utc_clock()
    with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"],
                       incarnation="owner-integration", clock=clock) as store, \
            ControlStore.open_readonly(selector["control_store"], incarnation="owner-integration", clock=clock) as control:
        if args.command == "record-integration":
            from baton_v12.integration.ordinary_proof import GitProofAdapter
            try:
                answer = job_integration.record(store, args.job, candidate=args.candidate, target=target, actor=actor,
                                                operations=_ReadOnly(control), control=control,
                                                adapter=GitProofAdapter(control, repository=args.repository))
            except ContractRefusal as refusal:
                if getattr(refusal, "candidate_missing", False):
                    raise _missing_candidate(refusal, args) from None
                raise
        else:
            answer = job_integration.decline(store, args.job, candidate=args.candidate, reason=args.reason, actor=actor,
                                             operations=_ReadOnly(control), control=control)
    print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
    if args.command == "record-integration":
        # 0A8 (Drift 00K): the recorded integration closes the Job and archives it -- THE `job finish` closure, once the
        # stores above are closed. The receipt above stays the byte-identical replay; the closure is said on stderr, and
        # when it cannot be composed the record stands and `job finish J` is the next step.
        from tools import job_finish
        done = job_finish.after_integration(args.instance, args.job, answer.get("operation_id"), clock, job=job)
        if "reason" in done:
            command_errors.diagnostic("recorded; Job " + str(done["job"] or "<J>") + (" is closed but not archived: " if done["closed"]
                                      else " is not closed yet: ") + done["reason"], file=sys.stderr)
        else:
            command_errors.diagnostic(job_finish._human(done), file=sys.stderr)
        command_errors.print_exits(attach(command_errors.CommandRefusal(""), done["exits"]))
    return 0
