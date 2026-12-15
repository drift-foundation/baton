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
        observation_factory=lambda jobs, control: stage_execution.observation_from(document, jobs, control)))



def source(settings, *, published=None, wall=time.time, max_snapshot_bytes=None):
    """The bounded viewers accept serialized documents from any read source.

    048: `published` names the instance's published status document (the
    publisher's `status.json`, its archive beside it). Each read takes THAT
    document when it is fresh by the shared stale rule (observed and written
    within `job_observation.STALE_SECONDS`), exactly as `--status` replays
    it: a full in-process read takes 10-20 s and a core, every interval.
    Only when there is no fresh published document (no publisher running)
    does a read fall back to the in-process durable read, and that reading
    carries an `origin` the views show, so the owner knows why it is slow.
    """
    from baton_v12.job_manager import job_archive
    from tools import job_viewer
    limit = job_viewer.MAX_SNAPSHOT_BYTES if max_snapshot_bytes is None else max_snapshot_bytes

    class Read(bytes):
        pass

    def fresh_published():
        """The published bytes when fresh, else (None, why not)."""
        try:
            with open(published, "rb") as handle:
                raw = handle.read(limit + 1)
                written = os.fstat(handle.fileno()).st_mtime
        except OSError as exc:
            return None, "no published status (" + type(exc).__name__ + ")"
        if len(raw) > limit:
            return None, "the published status is larger than this view's bound"
        try:
            observed = json.loads(raw.decode("utf-8")).get("observed_at")
        except (ValueError, UnicodeDecodeError, AttributeError):
            return None, "the published status is not a document"
        now = wall()
        age = job_observation.observation_age(observed, now)
        if job_observation.stale_ages(age, now - written):
            return None, "the published status is stale (observed " + str(observed) + ")"
        taken = Read(raw)
        taken.published_at = written
        taken.archive = lambda marker: job_archive.read_archive(published, marker)
        return taken, None

    def snapshot():
        why = "no published status was named"
        if published is not None:
            taken, why = fresh_published()
            if taken is not None:
                return taken
        # 046: the view's bound applies to the live document; archived Jobs and
        # their Runs travel beside it and are merged back by the reader.
        live, archived = job_archive.split(read(settings))
        taken = Read(job_archive.compact(live))
        taken.archive = lambda marker: archived
        taken.origin = "in-process read (slow): " + why + "; is the publisher running?"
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
