"""Instance configuration adapter for the shared durable status API."""
import datetime
import json
from pathlib import Path

from baton_v12.job_manager import read_status
from tools import stage_execution, job_observation


def read(settings, *, clock=None):
    """Read the current configuration and stores; never a cached export.

    `clock` pins the read's instant; the Job store converter compares its read
    of a converted store with the settled read taken at that instant.
    """
    document = json.loads(Path(settings['BATON_V12_STAGE_EXECUTION_CONFIG']).read_text())
    return job_observation.project_jobs(read_status(settings['BATON_V12_JOB_STORE'],
        authority_uuid=settings['BATON_V12_AUTHORITY_UUID'], incarnation='v12-status-reader',
        clock=clock or (lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')),
        authority_store=document["authority_store"], instance_id=str(Path(document["state_root"]).parent) if "state_root" in document else None,
        control_store=settings['BATON_V12_CONTROL_STORE'],
        observation_factory=lambda jobs, control: stage_execution.observation_from(document, jobs, control)))



def source(settings):
    """The bounded viewers accept serialized documents from any read source."""
    from baton_v12.job_manager import job_archive

    class Read(bytes):
        pass

    def snapshot():
        # 046: the view's bound applies to the live document; archived Jobs and
        # their Runs travel beside it and are merged back by the reader.
        live, archived = job_archive.split(read(settings))
        taken = Read(job_archive.compact(live))
        taken.archive = lambda marker: archived
        return taken
    snapshot.read_thread = lambda job_id: read_thread(settings, job_id)
    return snapshot


def read_thread(settings, job_id):
    """Selected-Job conversation only; no bodies in the status document.

    Open fresh validated read-only connections in the calling reader thread.
    The canonical API performs no delivery acknowledgement or continuation.
    """
    from baton_v12.authority import Authority
    from baton_v12.job_manager import JobStore, main_thread
    document = json.loads(Path(settings['BATON_V12_STAGE_EXECUTION_CONFIG']).read_text())
    with JobStore.open_readonly(settings['BATON_V12_JOB_STORE'], authority_uuid=settings['BATON_V12_AUTHORITY_UUID'],
                                incarnation='v12-thread-reader', clock=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')) as jobs:
        with Authority.open_readonly(document['authority_store'], expected_authority_uuid=settings['BATON_V12_AUTHORITY_UUID']) as authority:
            return main_thread.read(jobs, authority, job_id)
