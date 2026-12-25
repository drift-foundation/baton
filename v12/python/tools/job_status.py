"""Instance configuration adapter for the shared durable status API."""
import contextlib
import datetime
import json
import os
import time
from pathlib import Path

from baton_v12.job_manager import read_status
from tools import stage_execution, job_observation


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def read(settings, *, clock=None, job_ids=None, warm=None, observe=None, incarnation='v12-status-reader', authority_store=None):
    """THE status read (07F, owner ruling R1): every surface reads through here -- `status` and
    `status --json`, the publisher behind the TUI and the viewer (`job_manager status`), `job status J`
    and the report `job cancel` prints. Nothing else calls `read_status` or composes the stores and the
    exchange observer itself (`tests.manager.test_source_boundary` scans for it).

    `settings` names the Job store, the Authority UUID and the control store (absent: the read says
    `canonical: false`, never an empty pipeline), and the deployment configuration when there is one: its
    Authority store, instance and the deployment's exchange observer (`stage_execution.observation_from`).
    `observe` replaces that observer with a named observation-only factory (`job_manager status
    --observe`); `authority_store` names the catalog of a read with no deployment configuration.
    `job_ids` scopes the read to those Runs: the same loaders and inputs, filtered by Run identity
    (`baton_v12.run_scope`). `warm` keeps the publisher's version-proven memos between reads.

    Read the current configuration and stores; never a cached export.
    `clock` supplies the read's instant; the Job store converter compares its
    read of a converted store with the settled read taken at that instant.
    048: ONE INSTANT PER READ, as `tools/job_manager.py status` pins it
    (047c): every stamp in the document (`observed_at`, the Works read's
    `observed_at`, admission and control evaluations) is that one instant,
    however long the read takes.
    """
    instant = (clock or _utc_now)()
    configured = settings.get('BATON_V12_STAGE_EXECUTION_CONFIG')
    document = json.loads(Path(configured).read_text()) if configured else {}
    control = settings.get('BATON_V12_CONTROL_STORE')
    factory = observe
    if factory is None and configured and control:
        factory = lambda jobs, held: stage_execution.observation_from(document, jobs, held)  # noqa: E731
    instance_id = instance_of(document)
    # 092 M4: the instance's mailbox, beside which the shared read composes the one `mail` member.
    from tools import mail_command
    mailbox = (lambda: mail_command.mailbox_state(instance_id)) if instance_id is not None else None
    return job_observation.project_jobs(read_status(settings['BATON_V12_JOB_STORE'],
        authority_uuid=settings['BATON_V12_AUTHORITY_UUID'], incarnation=incarnation,
        clock=lambda: instant,
        authority_store=document.get("authority_store", authority_store), instance_id=instance_id,
        control_store=control, observation_factory=factory, job_ids=job_ids, warm=warm, mailbox=mailbox),
        installed=installed_for(document), managed_integration=document.get("integration_preparation") is True)


def instance_of(document):
    """THE instance a deployment configuration (`BATON_V12_STAGE_EXECUTION_CONFIG`) belongs to: its state root's
    parent, or None without one. The status read takes the instance's mailbox from it (`mail_command.mailbox_state`),
    and the publisher's freshness mark (`stack.mail_mark`) reads the same mailbox through it."""
    return str(Path(document["state_root"]).parent) if "state_root" in document else None


def run_words(document, runs):
    """07F: `{run: (word, reason)}` of these Runs in a `read` document -- the one derivation
    (`job_observation.job_view`), for a command that prints a Run's word beside its own report."""
    found = {}
    for job in document.get("jobs", ()):
        if job.get("job_id") in runs:
            seen = job_observation.job_view(document, job)
            # 08W: a correction HOLD's reason carries its three exits with their exact commands, as status prints them.
            exits = "".join("; " + label + ": " + command for label, command in job_observation.correction_hold_exits(job))
            found[job["job_id"]] = (seen["headline"], seen["headline_reason"] + exits)
    return found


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
        live, archived = job_archive.split(job_archive.published(read(settings)))
        taken = Read(job_archive.compact(live))
        taken.archive = lambda marker: archived
        taken.origin = "in-process read (slow): no publisher is running"
        return taken
    snapshot.read_thread = lambda job_id: read_thread(settings, job_id)
    snapshot.read_objective = lambda work_id: read_objective(settings, work_id)
    snapshot.read_rounds = lambda job_id: read_rounds(settings, job_id)
    snapshot.read_discussion = lambda work_id, job_id=None: read_discussion(settings, work_id, job_id)
    return snapshot


@contextlib.contextmanager
def _selected_stores(settings, incarnation):
    """`(Job store, Authority)` of a deployment's `settings`, both freshly opened read-only in the calling
    reader thread: THE opener of the selected-Job reads (`read_thread`, `read_objective`)."""
    from baton_v12.authority import Authority
    from baton_v12.job_manager import JobStore
    document = json.loads(Path(settings['BATON_V12_STAGE_EXECUTION_CONFIG']).read_text())
    with JobStore.open_readonly(settings['BATON_V12_JOB_STORE'], authority_uuid=settings['BATON_V12_AUTHORITY_UUID'],
                                incarnation=incarnation, clock=_utc_now) as jobs:
        with Authority.open_readonly(document['authority_store'], expected_authority_uuid=settings['BATON_V12_AUTHORITY_UUID']) as authority:
            yield jobs, authority


def read_objective(settings, work_id):
    """08B: one Job's title and FULL current objective and its revision, for the TUI Details of the selected
    Job (the published status document carries its first lines, `work_views.summarized`)."""
    from baton_v12.job_manager import work_views
    with _selected_stores(settings, 'v12-objective-reader') as (jobs, authority):
        text = work_views.job_text(authority, jobs, work_id)
    if not isinstance(text['objective'], str):
        raise ValueError('Job ' + str(work_id) + ' has no recorded objective')
    return dict(work_id=work_id, title=text['title'], objective=text['objective'], objective_revision=text['objective_revision'])


def read_thread(settings, job_id):
    """Selected-Job conversation only; no bodies in the status document.

    Open fresh validated read-only connections in the calling reader thread.
    The canonical API performs no delivery acknowledgement or continuation.
    """
    from baton_v12.job_manager import main_thread
    with _selected_stores(settings, 'v12-thread-reader') as (jobs, authority):
        return main_thread.read(jobs, authority, job_id)


def read_discussion(settings, work_id, job_id=None):
    """09R: one Job's Work threads and posts (`Authority.work_discussion`: owner and worker posts and mail), for
    the TUI Details Messages tab of the selected Job; never in the status document. With its current Run
    `job_id`, also the main-thread entries that Run inherits (`worker_inbox.inherited`). Read-only, in the calling
    reader thread."""
    from baton_v12.job_manager import worker_inbox
    with _selected_stores(settings, 'v12-discussion-reader') as (jobs, authority):
        discussion = authority.work_discussion(work_id)
        if job_id is not None:
            discussion["inherited"] = worker_inbox.inherited(jobs, authority, job_id)
        return discussion


def read_rounds(settings, job_id):
    """094: one Run's recorded exchange (`run_progress.exchange`: each attempt's report, verdicts and
    findings), for the TUI Details of the selected Run and `job rounds`; never in the status document.
    Fresh read-only connections in the calling reader thread."""
    from baton_v12.job_manager import JobStore, run_progress
    from baton_v12.worker_manager import ControlStore
    with JobStore.open_readonly(settings['BATON_V12_JOB_STORE'], authority_uuid=settings['BATON_V12_AUTHORITY_UUID'],
                                incarnation='v12-rounds-reader', clock=_utc_now) as jobs, \
            ControlStore.open_readonly(settings['BATON_V12_CONTROL_STORE'], incarnation='v12-rounds-reader', clock=_utc_now) as control:
        return run_progress.exchange(jobs, control, job_id)
