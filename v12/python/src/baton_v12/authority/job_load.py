"""Load exported Jobs into this Authority in one owner transaction (Job 06C; DESIGN DEP-3a).

`tools/job_export.py` reads and checks the export file and decides which Jobs
are new; this act records every new Job with its canonical ID and display ID,
its capture (title and objective), labels, tags, threads and their messages in
publication order with their original authors and times, its prerequisite
edges and, for a closed Job, its outcome and rationale and (08Y) its archived
state at the source's archive time. An open Job loads parked. Every step is the existing Authority act it would be for a Job made
here (capture, tag, thread, post, prerequisite), each under an operation id
derived from this one, so nothing is half loaded and an exact retry replays.
"""
import hashlib
import json
from uuid import UUID

from . import capture, discussion, job_archive, prerequisites, satisfied_elsewhere, tags
from .catalog import _owner, _uuid
from .errors import Refusal
from .identity import check_text, check_timestamp, check_work_id, signature_of

SCHEMA = 'baton.v12.job-load/1'


def jobs_sha256(jobs):
    """THE digest of exported Job documents (06C review P): the load's request binding and its act sign this."""
    text = json.dumps(jobs, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def derived(operation_id, *parts):
    """A stable UUIDv4-shaped operation id for one step of one load."""
    digest = hashlib.sha256('\n'.join((operation_id,) + tuple(str(part) for part in parts)).encode()).digest()
    return str(UUID(bytes=digest[:16], version=4))


def stored_rationale(job):
    """The rationale a loaded closed Job stores: the owner's prose, with its typed
    satisfied-elsewhere citation composed back exactly as a close writes it."""
    if job['outcome'] == satisfied_elsewhere.OUTCOME:
        if job['evidence'] is None:
            raise Refusal('a loaded satisfied-elsewhere Job needs its delivering evidence')
        return satisfied_elsewhere.compose(job['rationale'], job['evidence']['kind'], job['evidence']['reference'],
                                           job['job_id'])
    if job['evidence'] is not None:
        raise Refusal('only a satisfied-elsewhere Job carries delivering evidence')
    return job['rationale']


def load(core, owner, *, project_uuid, source, jobs, operation_id):
    """Record `jobs` (export entries, already checked and all new) in one transaction."""
    actor = _owner(core, owner)
    _uuid(operation_id)
    for job in jobs:
        check_work_id(job['job_id'])
        if job['state'] == 'closed':
            check_text(job['outcome'], 'a loaded outcome')
            check_text(job['rationale'], 'a loaded rationale')
        if job.get('archived_at') is not None:
            if job['state'] != 'closed':
                raise Refusal('Job ' + job['job_id'] + ' is open, and an open Job never loads archived')
            check_timestamp(job['archived_at'], what='a loaded archive time')
    digest = jobs_sha256(jobs)
    at = core._now()

    def act():
        for job in jobs:
            work_id = job['job_id']
            if core.work_creation(work_id) is not None:
                raise Refusal('Job ' + (job.get('display_id') or work_id) + ' (' + work_id + ') was recorded while this '
                              'load was being checked; nothing was loaded. Rerun the same command: Jobs already present '
                              'with the same content are left unchanged')
            operands = capture.checked(core, owner, project_uuid=project_uuid, source=source, display_name=job['title'],
                                       objective=job['objective'], labels=job['labels'], carried=True)
            capture.record(core, owner, work_id=work_id, operation_id=derived(operation_id, work_id, 'capture'), at=at,
                           display_id=job.get('display_id'), load_request_id=operation_id, **operands)
            for tag in job['tags']:
                tags.tag(core, owner, work=work_id, key=tag['key'], value=tag['value'],
                         operation_id=derived(operation_id, work_id, 'tag', tag['key']))
            for thread in job['threads']:
                discussion.open_thread(core, owner, work=work_id, thread=thread['name'],
                                       operation_id=derived(operation_id, work_id, 'thread', thread['name']),
                                       recorded=(thread['opened_by'], thread['opened_at']))
            # One publication order across the Job's threads (review C-b).
            for number, message in enumerate(job['messages']):
                discussion.post(core, owner, work=work_id, thread=message['thread'], body=message['body'],
                                operation_id=derived(operation_id, work_id, 'post', number),
                                recorded=(message['author'], message['at']))
        # Edges after every Job exists (a prerequisite may be loaded later in the file), and closure last:
        # an edge is added to a parked Job.
        for job in jobs:
            for requires in job['prerequisites']:
                prerequisites.add(core, owner, work_id=job['job_id'], requires=requires,
                                  operation_id=derived(operation_id, job['job_id'], 'requires', requires))
        for job in jobs:
            if job['state'] == 'closed':
                core._closed(job['job_id'], job['outcome'], stored_rationale(job))
        # 08Y: archived after closure, through the archive owner; each receipt rides in this load's receipt, so the
        # Job store mirrors exactly it (a rerun of the same load replays and mirrors again).
        archives = {job['job_id']: job_archive.loaded(core, owner, work_id=job['job_id'], archived_at=job['archived_at'],
                                                      operation_id=derived(operation_id, job['job_id'], 'archive'))
                    for job in jobs if job.get('archived_at') is not None}
        return dict(schema=SCHEMA, authority_uuid=core.authority_uuid, project_uuid=project_uuid,
                    loaded=[dict(job_id=job['job_id'], display_id=job.get('display_id'),
                                 state='closed' if job['state'] == 'closed' else 'parked',
                                 **({'archive': archives[job['job_id']]} if job['job_id'] in archives else {})) for job in jobs],
                    jobs_sha256=digest, operation_id=operation_id, actor=actor, at=at)

    return core._store.replay(operation_id, signature_of('job-load', dict(project_uuid=project_uuid, source=source,
                                                                         jobs_sha256=digest, actor=actor)), act, at=at)
