"""Installed owner interface for nominating one captured Work."""
from tools import command_errors
import argparse
from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from tools import instance


def _refuse_a_job_with_runs(runs, display, selector, rest, *, work, captured):
    """085 (owner 2026-12-20, D46): `job schedule` starts only a Job with no Run -- never one `job create --schedule`
    made, which has no capture. A request for a Job that already has a Run (its Run cancelled or failed: closure due)
    is refused with the supported paths as exits on this instance: rerun the CURRENT Run's text, or create a Job that
    supersedes it. Only a genuine replay of this Job's own schedule passes on to the owning parser, whose exact replay
    returns the original receipt: a captured Job, and the effective (last, as argparse keeps) `--run-id`, or the Run
    the kept request file retained for this Job, is one of its Runs. Whether such a kept file is replayed EXACTLY is
    the request's own decision (`creation_ports.retain_request`); a changed one is refused as D46 in `main`."""
    from tools import creation_ports, job_command
    import os
    if not runs["history"] and runs["selected_job_id"] is None:
        return
    known = ({one.get("job_id") for one in runs["history"]} | {runs["selected_job_id"]}) - {None}
    if captured:
        _, run_id = job_command._last(rest, "--job-id")
        _, request_file = job_command._last(rest, "--request-file")
        if run_id in known:
            return
        if request_file is not None and os.path.isfile(request_file):
            request = creation_ports.retained_request(request_file).get("request") or {}
            if (request.get("capture") or {}).get("work_id") == work and request.get("task", {}).get("job_id") in known:
                return
    raise _successor(runs, display, selector)


def _successor(runs, display, selector):
    """The D46 refusal for a Job that already has a Run, its exits naming the CURRENT Run."""
    from baton_v12.job_manager import job_words
    current = runs["selected_job_id"]
    return job_words.successor_refusal("Job " + display + " already has Run " + str(current) + ", and `job schedule` starts "
                                      "only a Job with no Run", display, selector, current)


def main(argv, *, clock=None, stream=None):
    if any(word in ("--help", "-h") for word in argv):
        from tools import job_manager
        return job_manager.main(["--store", "unused", "--incarnation", "help", "--authority-uuid", "0" * 32,
                                 "start-work", "--help"], clock=clock, stream=stream)
    parser = command_errors.ArgumentParser(prog="manager start-work", add_help=False)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--work", required=True)
    args, rest = parser.parse_known_args(argv)
    selector = instance.read(args.instance)
    instance.verify(selector)
    places = instance.layout(selector["destination"])
    with Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority:
        # The compact operator-facing Work ID is accepted here and resolved
        # once; the retained request and every downstream receipt carry the
        # full canonical identity, so exact replay is unchanged by spelling.
        work = authority.resolve_work(args.work)
        capture = authority.work_capture(work)
        runs = authority.job_runs(work)
        display = authority.work_display_id(work) or work
    _refuse_a_job_with_runs(runs, display, args.instance, rest, work=work, captured=capture is not None)
    if capture is None:
        raise ContractRefusal("refused", "precondition", "`job schedule` requires a captured, project-bound, parked Job")
    # The ordinary parser owns all executable operands. The objective is the
    # capture's CURRENT revision (Job 015); nomination binds it.
    if any(word == "--statement" or word.startswith("--statement=") for word in rest):
        raise ContractRefusal("refused", "precondition", "`job schedule` uses the captured objective; no statement override")
    from baton_v12.job_manager import templates
    if len(capture["objective"]) > templates.MAX_STATEMENT:
        # 08B review r2 (C-c): a Job loaded with a longer objective from before 08B schedules once revised.
        # A143 r1 C-d: the `job revise` it names is also a structured exit, so a cut diagnostic still carries it.
        from baton_v12 import command_line, exits
        from baton_v12.authority import objective_revision
        revise = objective_revision.words("revise", job=display, instance=args.instance)
        raise exits.refusal("refused", "precondition", "Job " + display + "'s objective is " + str(len(capture["objective"]))
                            + " characters and a scheduled Job's is at most " + str(templates.MAX_STATEMENT)
                            + "; shorten it with " + command_line.inline(revise) + ", then schedule it",
                            [exits.exit("revise", command_line.argv(revise), "shorten the objective, then schedule the Job again",
                                        command_line.fill_of(revise))])
    from tools import creation_ports, job_manager
    try:
        return job_manager.main(["--store", selector["job_store"], "--incarnation", "start-work-client",
            "--authority-uuid", selector["authority_uuid"], "start-work", "--instance", selector["destination"],
            "--authority", places["authority_store"], "--control", selector["control_store"],
            "--work", work, "--statement", capture["objective"], *rest], clock=clock, stream=stream)
    except creation_ports.ChangedRequest as changed:
        # 085 review r3: the kept request file of a Job that has a Run, with other operands (a fresh Run id, another
        # source commit): not a retry, so the D46 exits rather than the generic changed-operands refusal.
        if not runs["history"] and runs["selected_job_id"] is None:
            raise
        raise _successor(runs, display, args.instance) from changed

