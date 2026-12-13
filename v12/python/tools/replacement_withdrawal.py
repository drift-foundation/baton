"""Owner withdraw-replacement: abandon a replacement Run that was never admitted (03F).

`manager replace-run` reserves and elects a successor Run; the serving manager
admits it. When admission is refused (recorded and shown on the predecessor's
status row), this verb is the supported way out: it journals the withdrawal in
the Run store, which admission checks under its own lock, then returns the
Authority's pending election to the predecessor. The predecessor is ended and
unfenced again, so it can be closed or replaced again. Refused once the
replacement is admitted; replaying the same withdrawal returns its receipt.
"""
from contextlib import ExitStack
import json
import sys

from baton_v12.authority import Authority, Refusal
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, run_replacement
from baton_v12.worker_manager import boundaries
from tools import command_errors, instance, project_catalog


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


COMMAND = "withdraw-replacement"
SCHEMA = "baton.v12.withdraw-replacement/1"


def withdraw(selector_path, *, job, run, reason, clock):
    """03F: withdraw an unadmitted replacement Run; its predecessor is ended and unfenced again."""
    selector = instance.read(selector_path)
    instance.verify(selector)
    places = instance.layout(selector["destination"])
    owner = project_catalog._authenticate(selector, selector_path)
    boundaries.text(reason, "withdrawal reason")
    if not reason.strip():
        _refuse("withdraw-replacement requires a nonblank --reason")
    with ExitStack() as opened:
        authority = opened.enter_context(Authority.open(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]))
        jobs = opened.enter_context(JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="owner-withdraw-replacement", clock=clock))
        work_id = authority.resolve_work(job)
        display = authority.work_display_id(work_id)
        receipt = run_replacement.withdraw(jobs, authority, owner, work_id=work_id, run=run, reason=reason)
        return dict(schema=SCHEMA, job=display, work_id=work_id, withdrawn_run=run, predecessor=receipt["predecessor"],
                    reason=receipt["reason"], withdrawn_at=receipt["at"], selected_run=authority.job_runs(work_id)["selected_job_id"],
                    next_action="Run " + receipt["predecessor"] + " is ended and unfenced: close it (manager close-job) or replace it again (manager replace-run)")


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(prog="manager withdraw-replacement",
                                           description="Withdraw a replacement Run that has not been admitted; its predecessor returns to its ended state.")
    parser.add_argument("--instance", required=True, help="installed instance.json selector")
    parser.add_argument("--job", required=True, help="the Job: its display id (e.g. 02M) or full Work id")
    parser.add_argument("--expect-run", required=True, help="the full UUID of the reserved replacement Run to withdraw")
    parser.add_argument("--reason", required=True, help="why the replacement is withdrawn; replaying the same withdrawal returns the original receipt")
    args = parser.parse_args(argv)
    try:
        result = withdraw(instance.selector_path(args.instance), job=args.job, run=args.expect_run,
                          reason=args.reason, clock=clock or _utc_clock())
    except Refusal as refusal:
        raise ContractRefusal("refused", "precondition", str(refusal)) from refusal
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0
