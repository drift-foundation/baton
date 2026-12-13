"""Durable owner visibility decisions, independent of execution disposition."""

from ..records import read_rows
import json

from ..contracts import ContractRefusal
from ..worker_manager import boundaries
from . import creation, job_integration
from .store import job_signature

KIND = "job.archive-visibility"
MODES = ("visible", "archived", "all")


def states(store):
    """Journal order, not wall time, decides the latest visibility of each Job."""
    result = {}
    for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', KIND), ('state', 'committed'),), order=('rowid',)):
        receipt = json.loads(row[0])
        result[receipt["job_id"]] = receipt
    return result


def change(store, job_id, *, archived, operation_id, actor, operations):
    creation.ordinary_uuid(job_id)
    boundaries.identity(operation_id, "archive operation identity")
    if type(archived) is not bool or not isinstance(actor, dict) or actor.get("authority_uuid") != store.authority_uuid or not actor.get("principal") or not actor.get("participant"):
        raise ContractRefusal("refused", "precondition", "archive requires the authenticated owner binding")
    signature = job_signature(KIND, dict(job_id=job_id, archived=archived, actor=actor))
    found, receipt = store.replay(operation_id, signature, kind=KIND)
    if found:
        return receipt
    from . import projection
    identity = job_integration._phase_identity(store, job_id)
    document = projection.status(store, operations, observed_at=store._now(), job_ids=[job_id])
    job = next((job for job in document["jobs"] if job["job_id"] == job_id), None)
    if job is None:
        raise ContractRefusal("refused", "precondition", "unknown Job UUID: " + job_id)
    # `successful_done` is the committed successful owner.mark-done receipt,
    # the Job's authoritative completion fact; an owner-marked DONE Job is as
    # terminal as a closed, integrated, declined or retired one.
    terminal = (job.get("lifecycle") == "closed" or job.get("integration") is not None
                or job.get("integration_declined") is not None or job.get("successful_done") is not None
                or (job.get("cancellation") or {}).get("shutdown") == "complete" or job.get("superseded") is not None)

    def apply(connection):
        job_integration._recheck_current(store, job_id, identity)
        if archived and not terminal:
            raise ContractRefusal("refused", "precondition", "only a closed, owner-marked DONE, integrated or retired Job may be archived")
        return dict(job_id=job_id, archived=archived, operation_id=operation_id,
                    recorded_at=store._now(), recorded_by=actor)

    return store.transact(operation_id, KIND, signature, apply)


def select(document, mode="visible"):
    if mode not in MODES:
        raise ValueError("unknown archive filter: " + str(mode))
    return dict(document, archive_filter=mode, known_job_ids=document.get("known_job_ids", [job["job_id"] for job in document.get("jobs", [])]), jobs=[job for job in document.get("jobs", [])
        if mode == "all" or bool(job.get("archived", False)) == (mode == "archived")])


def arguments(parser):
    parser.add_argument("--archive", choices=MODES, default="visible",
                        help="Job visibility: visible (default), archived, or all; Works are unchanged")


def argv(mode):
    return [] if mode == "visible" else ["--archive", mode]
