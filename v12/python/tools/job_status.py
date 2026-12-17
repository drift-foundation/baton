"""Instance configuration adapter for the shared durable status API."""
import datetime
import json
import os
import time
from pathlib import Path

from baton_v12.job_manager import read_status
from tools import stage_execution, job_observation


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def read(settings, *, clock=None):
    """Read the current configuration and stores; never a cached export.

    `clock` supplies the read's instant; the Job store converter compares its
    read of a converted store with the settled read taken at that instant.
    048: ONE INSTANT PER READ, as `tools/job_manager.py status` pins it
    (047c): every stamp in the document (`observed_at`, the Works read's
    `observed_at`, admission and control evaluations) is that one instant,
    however long the read takes.
    """
    instant = (clock or _utc_now)()
    document = json.loads(Path(settings['BATON_V12_STAGE_EXECUTION_CONFIG']).read_text())
    return job_observation.project_jobs(read_status(settings['BATON_V12_JOB_STORE'],
        authority_uuid=settings['BATON_V12_AUTHORITY_UUID'], incarnation='v12-status-reader',
        clock=lambda: instant,
        authority_store=document["authority_store"], instance_id=str(Path(document["state_root"]).parent) if "state_root" in document else None,
        control_store=settings['BATON_V12_CONTROL_STORE'],
        observation_factory=lambda jobs, control: stage_execution.observation_from(document, jobs, control)),
        installed=installed_for(document), managed_integration=document.get("integration_preparation") is True)


def installed_for(document):
    """05L round 9 (A6): the renderer of an owner command status prints, complete for THIS instance.

    The helper every installed remedy is printed with (`command_errors.installed_line`,
    as `pool check` prints its `pool refresh`), given the selector of the
    instance this deployment document belongs to: the instance root is the one
    `read` already derives from `state_root`, and its selector is where
    `instance.layout` puts it. None for a deployment that names no state root:
    no instance is known, and status then prints no command instead of a blank.
    """
    if "state_root" not in document:
        return None
    import shlex
    from tools import command_errors, instance
    selector = instance.layout(Path(document["state_root"]).parent)["instance"]
    return lambda words: command_errors.installed_line(command_errors.selecting(words, shlex.quote(selector)))



def source(settings, *, published=None, publisher=None, max_snapshot_bytes=None):
    """The bounded viewers accept serialized documents from any read source.

    `published` names the instance's published status document (the
    publisher's `status.json`, its archive beside it) and `publisher` answers
    whether its publisher may be running (04B: judged from the publisher's
    PROCESS RECORD, not from the document's age). While it may be, every read
    is that file, exactly as `--status` replays it -- a document that has
    aged is shown STALE, honestly, rather than replaced by a second reader
    competing for the same stores. Only when no publisher is running does a
    read fall back to the in-process durable read (10-20 s and a core per
    interval), and that reading carries an `origin` the views show, so the
    owner knows why it is slow.
    """
    from baton_v12.job_manager import job_archive
    from tools import job_viewer
    limit = job_viewer.MAX_SNAPSHOT_BYTES if max_snapshot_bytes is None else max_snapshot_bytes

    class Read(bytes):
        pass

    def from_file():
        with open(published, "rb") as handle:
            taken = Read(handle.read(limit + 1))
            taken.published_at = os.fstat(handle.fileno()).st_mtime
        taken.archive = lambda marker: job_archive.read_archive(published, marker)
        return taken

    def snapshot():
        if published is not None and publisher is not None and publisher():
            return from_file()
        # 046: the view's bound applies to the live document; archived Jobs and
        # their Runs travel beside it and are merged back by the reader.
        live, archived = job_archive.split(read(settings))
        taken = Read(job_archive.compact(live))
        taken.archive = lambda marker: archived
        taken.origin = "in-process read (slow): no publisher is running"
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
