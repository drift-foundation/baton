"""Inspect and approve an independently reviewed design, without dispatch."""
from tools import command_errors
import argparse
import json
import sys
from pathlib import Path

from baton_v12.authority import Authority
from baton_v12.job_manager import JobStore, design_approval
from baton_v12.worker_manager import ControlStore
from tools import instance
from tools.manual_job import _owner_actor


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('design-proposal', 'approve-design'))
    parser.add_argument('--instance', required=True)
    parser.add_argument('--job', required=True)
    parser.add_argument('--document', required=True, help='assignment JSON for proposal; complete displayed proposal JSON for approval')
    args = parser.parse_args(argv)
    selector = instance.read(args.instance)
    instance.verify(selector)
    actor = _owner_actor(selector, args.instance)
    places = instance.layout(selector['destination'])
    document = json.loads(Path(args.document).read_bytes())
    with JobStore.open(selector['job_store'], authority_uuid=selector['authority_uuid'], incarnation='design-client', clock=clock or _utc_clock()) as jobs:
        with ControlStore.open_readonly(places['control_store'], incarnation='design-reader', clock=clock or _utc_clock()) as control:
            with Authority.open_readonly(places['authority_store'], expected_authority_uuid=selector['authority_uuid']) as authority:
                if args.action == 'design-proposal':
                    result = design_approval.proposal(jobs, control, args.job, document)
                else:
                    if document.get('job_id') != args.job:
                        design_approval.refuse('approval document names another Job')
                    result = design_approval.approve(jobs, control, authority, document, actor=actor)
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0
