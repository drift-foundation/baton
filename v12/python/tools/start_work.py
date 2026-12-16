"""Installed owner interface for nominating one captured Work."""
from tools import command_errors
import argparse
from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from tools import instance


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
    if capture is None:
        raise ContractRefusal("refused", "precondition", "`job schedule` requires a captured, project-bound, parked Job")
    # The ordinary parser owns all executable operands. The objective is the
    # capture's CURRENT revision (Job 015); nomination binds it.
    if any(word == "--statement" or word.startswith("--statement=") for word in rest):
        raise ContractRefusal("refused", "precondition", "`job schedule` uses the captured objective; no statement override")
    from tools import job_manager
    return job_manager.main(["--store", selector["job_store"], "--incarnation", "start-work-client",
        "--authority-uuid", selector["authority_uuid"], "start-work", "--instance", selector["destination"],
        "--authority", places["authority_store"], "--control", selector["control_store"],
        "--work", work, "--statement", capture["objective"], *rest], clock=clock, stream=stream)
