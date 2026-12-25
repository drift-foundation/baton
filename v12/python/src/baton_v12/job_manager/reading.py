"""Durable Job status reads, independent of a serving manager or publisher."""
from baton_v12.contracts import ContractRefusal
from baton_v12.contracts.errors import refuse_schema as refuse
from baton_v12.worker_manager import ControlStore
from .store import JobStore
from .delegation import ManagerOperations, Unobserved
from .projection import status
from . import review_verdicts


class WarmReads:
    """04B: what a WARM status reader keeps between reads of the same stores.

    PROOF OF VERSION. One long-lived read-only connection per store answers
    `PRAGMA data_version` (it moves only when another connection commits); a
    replaced file (another device or inode) is reopened and the generation
    bumps. The mark is read just before a read's detached snapshot is loaded
    and again just after: equal marks prove no commit landed in between, so
    the snapshot IS that committed version, and its memos (`records.WarmScope`)
    are keyed on it across reads. Unequal or unreadable marks bind nothing:
    that read derives everything fresh. A snapshot with a table read error,
    or of a scoped (`job_ids`) read, is never bound.

    WHAT IS KEPT is exactly what a long-lived serving store keeps (047b): the
    ended-runtime derivations keyed on the version AND every file identity
    they read, and whole-journal derivations of the store's own rows. Live
    runtimes are derived fresh on every read; refusals are never kept.
    """

    def __init__(self):
        self._held = {}
        self._generation = 0
        self.scopes = {}

    def mark(self, path):
        import os
        import sqlite3
        from urllib.parse import quote
        try:
            held = os.stat(path)
            identity = (held.st_dev, held.st_ino)
            found = self._held.get(path)
            if found is None or found[0] != identity:
                if found is not None:
                    found[1].close()
                    self.scopes.pop(path, None)
                connection = sqlite3.connect("file:" + quote(str(path)) + "?mode=ro", uri=True,
                                             isolation_level=None, check_same_thread=False)
                self._generation += 1
                found = self._held[path] = (identity, connection, self._generation)
            # `fetchall`: never leave a read transaction open on the held connection.
            return (found[0], found[2], found[1].execute("PRAGMA data_version").fetchall()[0][0])
        except (OSError, sqlite3.Error):
            self._drop(path)
            return None

    def _drop(self, path):
        found = self._held.pop(path, None)
        if found is not None:
            found[1].close()
        self.scopes.pop(path, None)

    def bind(self, store, path, before):
        """Mark `store`'s detached rows as the version `before` names, if proven."""
        from ..records import Records, WarmScope
        records = getattr(store, "_connection", None)
        if before is None or not isinstance(records, Records) or records.errors:
            return
        if self.mark(path) != before:
            return
        records.warm = self.scopes.setdefault(path, WarmScope())
        records.warm_mark = before

    def sweep(self):
        for scope in self.scopes.values():
            scope.sweep()

    def close(self):
        for path in list(self._held):
            self._drop(path)


def read_status(job_store, *, authority_uuid, incarnation, clock, control_store=None, observation_factory=None, authority_store=None, instance_id=None, job_ids=None, warm=None,
                mailbox=None):
    """Load each owner's records once, release its boundary, then derive views.

    04B: `warm` (`WarmReads`) keeps proven-version memos across reads.
    092 M4: `mailbox`, a callable answering this instance's mailbox (`tools/mail_command.mailbox_state`), or None.
    """
    document = _read(job_store, authority_uuid=authority_uuid, incarnation=incarnation, clock=clock, control_store=control_store,
                     observation_factory=observation_factory, authority_store=authority_store, instance_id=instance_id, job_ids=job_ids, warm=warm)
    if job_ids is None:
        # 092 M4: THE instance `mail` member, composed ONCE here over every Job before any filter; every surface
        # (status text and JSON, the TUI, a replayed snapshot) reads it and none computes mail counts itself. A read
        # scoped to some Runs (`job_ids`) is no instance status, so it carries none.
        from .work_views import mail_member
        if (member := mail_member(document, mailbox() if mailbox is not None else None)) is not None:
            document['mail'] = member
    if warm is not None:
        # Only after a COMPLETE read: what it did not use is dropped (bounded).
        warm.sweep()
    return document


def _read(job_store, *, authority_uuid, incarnation, clock, control_store, observation_factory, authority_store, instance_id, job_ids, warm):
    from contextlib import ExitStack
    from . import project_views, admission_drain
    from .read_snapshot import load as load_jobs
    from ..worker_manager.read_snapshot import load as load_control
    from ..authority.read_snapshot import load as load_authority
    from ..authority import Authority, Refusal
    if observation_factory is not None and control_store is None:
        raise ValueError('an observation factory requires a control store')
    with ExitStack() as stack:
        jobs = stack.enter_context(JobStore.open_readonly(job_store, authority_uuid=authority_uuid, incarnation=incarnation, clock=clock))
        live_jobs = jobs
        before = warm.mark(job_store) if warm is not None and job_ids is None else None
        jobs = load_jobs(jobs, job_ids)
        if before is not None:
            warm.bind(jobs, job_store, before)
        control = live_control = None
        if control_store is not None:
            control = stack.enter_context(ControlStore.open_readonly(control_store, incarnation=incarnation, clock=clock))
            live_control = control
            before = warm.mark(control_store) if warm is not None and job_ids is None else None
            control = load_control(control, jobs, all_records=job_ids is None)
            if before is not None:
                warm.bind(control, control_store, before)
        def reader(jobs, control):
            observed = observation_factory(jobs, control) if observation_factory is not None else None
            if observed is not None and getattr(observed, 'close', None) is not None:
                stack.callback(observed.close)
            return _Observing(control, observed) if observed is not None else _ReadOnly(control) if control is not None else Unobserved()
        instant = clock()

        def read(holders):
            # 095: the first read uses the stores loaded above; a retry loads the holding Runs beside the selected
            # ones (`projection.read_with_holders`), and the rest of this read uses those stores.
            nonlocal jobs, control
            if holders:
                jobs = load_jobs(live_jobs, job_ids, holders)
                control = load_control(live_control, jobs) if live_control is not None else None
            return status(jobs, reader(jobs, control), observed_at=instant), jobs
        from .projection import read_with_holders
        document = read_with_holders(read, job_ids)
        if authority_store is None:
            return document
        authority = None
        try:
            authority = stack.enter_context(Authority.open_readonly(authority_store, expected_authority_uuid=authority_uuid, clock=jobs._now))
            authority = load_authority(authority)
        except (OSError, Refusal, ContractRefusal):
            pass  # The catalog reports the unavailable owner's evidence.
        # 05S round 4 (T1): the cancel and re-run pair of a verifier-directory
        # refusal is printed only where `job replace-run` would accept the Run,
        # asked NOW, of the store itself and this read's Authority; never kept.
        from .projection import temp_space_exits_now
        document = temp_space_exits_now(document, live_jobs, authority)
        # 092 M3 (rule D): a mail hold's `job replace-run` exit only where that command would admit the Run now.
        from .mail_delivery import exits_now
        document = exits_now(document, live_jobs, control, authority)
        recovery = _recovery_evidence(document, control)
        document = project_views.catalog(document, authority_store, authority_uuid, jobs, control, authority, recovery)
        if instance_id is not None:
            try:
                if authority is None:
                    raise Refusal('Authority snapshot unavailable')
                # 03T: entry instants for the live allocations only, read
                # through a bounded indexed window (never the whole history).
                entries = None
                if live_control is not None:
                    from ..worker_manager.attempts import execution_entry_instants
                    live = sorted({row['assignment_id'] for row in jobs._connection.tables['stage_allocations']
                                   if row['allocation_state'] != 'released'})
                    with live_control.snapshot():
                        entries = {one: found for one in live
                                   if (found := execution_entry_instants(live_control, one)) is not None}
                document['admission_control'] = admission_drain.report(jobs, control, authority, instance_id, authority_store=authority_store, jobs=document['jobs'], entries=entries)
            except (OSError, Refusal, ContractRefusal) as exc:
                document['admission_control'] = dict(instance_id=instance_id, unavailable=str(exc))
        return document


def _recovery_evidence(document, control):
    """Compose bounded provider-home metadata from the detached selection."""
    from ..worker_manager import model_attribution, provider_home
    evidence = {}
    for run in document.get('jobs', []):
        for stage in run.get('stages', []):
            attempt = stage.get('attempt_id')
            if attempt is None:
                continue
            value = dict(availability='unavailable', reason='provider selection unavailable')
            try:
                selection = model_attribution.selection_of(control, attempt) if control is not None else None
                if selection is not None:
                    delivery = selection['delivery']
                    value = provider_home.recovery_evidence_of(selection['home_root'], delivery['home_identity'],
                                                              delivery['contract']['adapter']['credential']['path'])
            except (ContractRefusal, OSError, ValueError, TypeError, KeyError):
                pass
            evidence[attempt] = value
    return evidence


def _read_status(job_store, **kwargs):
    return read_status(job_store, **kwargs)


class _Observing:
    """`_ReadOnly` plus ONE durable-file read, and still no act.

    W85500. THE ONE THING IT ADDS is the exchange observation, which is a read
    of files a worker wrote and this manager's launch delivery named. It
    remains read-only in the sense that matters: it issues no offer, takes no
    claim, applies no canonical ending, and -- the one this Work had to be
    careful about -- performs NO RUNTIME REFRESH.

    WHY THE RUNTIME AXIS IS DELIBERATELY LEFT STALE HERE. Refreshing it means
    `reconcile_runtime`, which RECORDS what it saw; a status command that did
    that would be a read that mutates the control store. So the runtime axis
    in a status document is exactly as fresh as the serving loop that last
    advanced the store, and a store nobody is advancing reports what nobody
    advanced. That is the honest answer, and it is why this class inherits
    `refresh_runtime` answering `None` rather than being given a capability.
    """

    canonical = True

    def __init__(self, control, observed):
        self._control = control
        self._observed = observed
        self._operations = ManagerOperations(
            control, None, mint_bearer=_refuses, deliver_bearer=_refuses,
            observe_exchange=_exchange_read(observed),
            # W126558: AND THE OTHER READ, BY NAME AND ONLY IF IT IS THERE.
            # An observation factory composed before this member existed is
            # still a complete one -- an integration read it does not have is
            # a deployment with no integration to observe, which is exactly
            # what `None` says. Taken by name for `_exchange_read`'s reason:
            # passing the object would hand this composition whatever else it
            # happened to carry.
            observe_integration=_integration_read(observed))

    @property
    def temp_space(self):
        """05J: the INSTALLED worker temp-space policy (storage, and the
        setting and its complete command resolved at each use), so read-only
        status projects the real policy; None when this observation carries
        none. A read: it reserves and writes nothing."""
        try:
            return getattr(self._observed, 'temp_space', None)
        except ContractRefusal:
            return None

    @property
    def deployment(self):
        """06A: the two read-only stores a cancelled Run's leftovers are read
        from (`projection.facts_reader`, `projection.integration_reader`):
        this read's control store and the observation's coordinator snapshot,
        when it holds one. By name, for `_exchange_read`'s reason: nothing
        else of the observation is passed through."""
        return _deployment(self._control, getattr(self._observed, 'integration', None))

    @property
    def temp_space_unassessed(self):
        """05J: True when this reader holds no installed temp-space policy,
        so status says the temp-space assessment is unavailable to it rather
        than show a ready stage as an ordinary queue."""
        return self.temp_space is None

    def for_snapshot(self, snapshot):
        from copy import copy
        from ..worker_manager.read_snapshot import load
        result = copy(self)
        result._control = load(self._control, snapshot['store'], all_records=getattr(snapshot['store'], '_status_all_jobs', True))
        result._operations = copy(self._operations)
        result._operations.control = result._control
        prepare = getattr(self._observed, 'for_snapshot', None)
        if prepare is not None:
            result._observed = prepare(snapshot['store'], result._control)
            result._operations._observe_exchange = _exchange_read(result._observed)
            result._operations._observe_integration = _integration_read(result._observed)
        return result

    def canonical_operation(self, act, offer_id):
        return self._operations.canonical_operation(act, offer_id)

    def receipt_of(self, operation_id):
        return self._operations.receipt_of(operation_id)

    def observe(self, stage):
        return self._operations.observe(stage)

    def refresh_runtime(self, stage):
        """Never. See the class docstring: this one would WRITE."""
        return None

    def verifier_diagnostics(self, stage):
        from ..worker_manager.verifier_diagnostics import reports
        return reports(self._control, stage)

    def attempt_cause_history(self, stage):
        """W102482 (00A): each non-current attempt's retained cause records."""
        return self._operations.attempt_cause_history(stage)

    def provider_sessions(self, stage):
        """Job 05K: each attempt's resumed-or-fresh label."""
        from ..worker_manager.session_continuity import labels_of
        return labels_of(self._control, stage)

    def review_rounds(self, store, job_id, stages, *, gathered=None):
        from .run_progress import review_rounds
        return review_rounds(store, self._control, job_id, stages, gathered=gathered)

    def superseded_attempts(self, store, job_id, stages):
        """Job 055: why each superseded implementation attempt ended."""
        from .run_progress import superseded_attempts
        return superseded_attempts(store, self._control, job_id, stages)

    def review_verdict(self, *, attempt_id, generation):
        """W385263: the verdict bound to this review attempt and its candidate."""
        return review_verdicts.matching(self._control, attempt_id=attempt_id, generation=generation)

    def mail_unhandled(self, store, job_id):
        """092 M3: the cross-team messages this Run never handled (`mail_delivery.unhandled`)."""
        from .mail_delivery import unhandled
        return unhandled(store, self._control, job_id)


def _exchange_read(observed):
    """The one member an observation factory is allowed to contribute.

    Taken by NAME from the object rather than accepting the object itself as a
    capability: a factory that also carried a dispatch or an ending would hand
    those to `ManagerOperations` if the whole object were passed through, and
    the point of this composition is that it cannot.
    """
    read = getattr(observed, "observe_exchange", None)
    if read is None:
        raise SystemExit(
            "--observe names a factory whose object has no observe_exchange; "
            "an observation surface that cannot read the exchange is the "
            "default this operand exists to replace")
    return read


def _integration_read(observed):
    """The optional second member an observation factory may contribute.

    OPTIONAL WHERE THE EXCHANGE READ IS REQUIRED, and the difference is the
    whole compatibility rule: `--observe` exists to read the exchange, so a
    factory that cannot is the default this operand replaces; an integration
    read is a later capability, and a factory composed without one keeps its
    exact previous behaviour rather than becoming invalid.

    IT GAINS NOTHING ELSE. This surface still performs no refresh and no
    serving act; what it adds is one more read of what a deployment already
    knows.
    """
    return getattr(observed, "observe_integration", None)


def _deployment(control, integration):
    """06A/I141: the read-only stores a reader's `deployment` names, by name and nothing else."""
    from types import SimpleNamespace
    return SimpleNamespace(control=control, integration=integration)


class _ReadOnly:
    """The manager's public READS, with every act refused.

    `status` is a read-only surface and this is what makes that a mechanism
    rather than a promise: the object it is handed cannot issue an offer, take
    a claim, or apply a canonical ending, because it has no method that does.

    WHAT THAT COSTS, STATED RATHER THAN HIDDEN. A status run reports the
    pipeline as this store has RECORDED it, plus the canonical observation of
    each stage's current episode. An offer that ended after the last sweep is
    canonically over and not yet recorded here, so the stage still reads
    `offered` until a serving reconciler attaches and applies it. A serving
    deployment is therefore at most one tick behind; a store nobody is
    advancing is exactly as behind as "nobody looked", which is the honest
    answer for a read-only view of it.
    """

    canonical = True

    # 05S (review r5 finding 6): THIS BARE READER HOLDS NO INSTALLED TEMP-SPACE
    # POLICY AND SAYS SO. It was the one `_Observing` reader that answered
    # `temp_space_unassessed`; a status read with a control store and no
    # observation factory showed a ready stage as an ordinary queue it had
    # never assessed. Class constants: nothing here can ever resolve a policy.
    temp_space = None
    temp_space_unassessed = True

    def __init__(self, control):
        self._control = control
        # NO PORT, because none of the three members below reaches one: the
        # authority is spoken to by acts, and this object has none. Handing it
        # a real session would put a capability inside a read-only surface for
        # nothing to use.
        self._operations = ManagerOperations(
            control, None, mint_bearer=_refuses, deliver_bearer=_refuses)

    @property
    def deployment(self):
        """I141: this read's control store, as `_Observing.deployment` gives it, so a
        cancelled Run's leftovers (its workspace token included) are judged from the same
        facts on every reader (`projection.cleanup_readers`). No coordinator: it holds none."""
        return _deployment(self._control, None)

    def for_snapshot(self, snapshot):
        from copy import copy
        from ..worker_manager.read_snapshot import load
        result = copy(self)
        result._control = load(self._control, snapshot['store'], all_records=getattr(snapshot['store'], '_status_all_jobs', True))
        result._operations = copy(self._operations)
        result._operations.control = result._control
        return result

    def canonical_operation(self, act, offer_id):
        return self._operations.canonical_operation(act, offer_id)

    def receipt_of(self, operation_id):
        return self._operations.receipt_of(operation_id)

    def observe(self, stage):
        return self._operations.observe(stage)

    def verifier_diagnostics(self, stage):
        from ..worker_manager.verifier_diagnostics import reports
        return reports(self._control, stage)

    def attempt_cause_history(self, stage):
        """W102482 (00A): each non-current attempt's retained cause records."""
        return self._operations.attempt_cause_history(stage)

    def provider_sessions(self, stage):
        """Job 05K: each attempt's resumed-or-fresh label."""
        from ..worker_manager.session_continuity import labels_of
        return labels_of(self._control, stage)

    def review_rounds(self, store, job_id, stages, *, gathered=None):
        from .run_progress import review_rounds
        return review_rounds(store, self._control, job_id, stages, gathered=gathered)

    def superseded_attempts(self, store, job_id, stages):
        """Job 055: why each superseded implementation attempt ended."""
        from .run_progress import superseded_attempts
        return superseded_attempts(store, self._control, job_id, stages)

    def review_verdict(self, *, attempt_id, generation):
        """W385263: the verdict bound to this review attempt and its candidate."""
        return review_verdicts.matching(self._control, attempt_id=attempt_id, generation=generation)

    def mail_unhandled(self, store, job_id):
        """092 M3: the cross-team messages this Run never handled (`mail_delivery.unhandled`)."""
        from .mail_delivery import unhandled
        return unhandled(store, self._control, job_id)

    # NO `attach` AND NO `drain`, and review [P2, 2026-09-03] is why the
    # earlier draft's were removed rather than wired up. Attaching asks the
    # manager to republish canonical state; APPLYING what comes back ends an
    # episode, which is a durable act. A read-only surface performs none, so a
    # status run that attached would either write -- and stop being read-only
    # -- or drain assertions into a handler that ignored them, which is an
    # operator being told a fact was consumed when it was discarded. This
    # object has exactly the members `status` calls, and the serving
    # reconciler is the one consumer that attaches.


def _refuses(*ignored):
    raise ContractRefusal(
        "refused", "capability",
        "the status surface holds no authority capability; reading a status "
        "never mints, delivers or spends one")



def legacy_run_lineage(connection):
    """Read proved associations from original records, never stage/name guesses.

    Used by the offline converter and for Runs created since conversion. A
    missing binding is explicitly unbound. Incomplete recovery admissions hold
    conversion rather than being confused with completed recovery selections.
    """
    import json
    from . import creation, fresh_attempt, publication_recovery
    operations = [dict(row) for row in connection.execute("SELECT rowid,* FROM operations WHERE state='committed' ORDER BY rowid")]
    identities = {row[0] for row in connection.execute('SELECT job_id FROM jobs')} | {row[0] for row in connection.execute('SELECT job_id FROM manual_jobs')}
    rows = {job: dict(job_id=job, work_id=None, predecessor=None, receipt_operation=None, receipt=None) for job in sorted(identities)}
    for op in operations:
        if op['kind'] != creation.PROJECT_BIND_KIND:
            continue
        value = json.loads(op['result'])
        job = value['job_id']
        if job not in rows:
            refuse('incomplete project binding for Run ' + job)
        if rows[job]['work_id'] not in (None, value['work_id']):
            refuse('ambiguous Run association for ' + job)
        rows[job].update(work_id=value['work_id'], receipt_operation=op['operation_id'], receipt=op['result'])
    completed = {}
    for op in operations:
        if op['kind'] not in (fresh_attempt.ADMIT_KIND, publication_recovery.ADMITTED_KIND):
            continue
        value = json.loads(op['result'])
        job, prior = value['job_id'], value['prior_job_id']
        if job not in rows or prior not in rows or job in completed:
            refuse('ambiguous recovery identity or completion for ' + job)
        work = value.get('work_id') or value.get('work', {}).get('work_id')
        if not work or rows[job]['work_id'] not in (None, work):
            refuse('recovery Work association differs for ' + job)
        # The completion receipt is the owning admission's proof of its
        # barrier. Require its positive evidence as well as its kind.
        evidence = value.get('exclusion')
        if not isinstance(evidence, dict) or not evidence:
            refuse('recovery acting ownership has no exclusion evidence for ' + job)
        for proof in evidence.values():
            if not isinstance(proof, dict):
                refuse('malformed recovery exclusion for ' + job)
            if op['kind'] == publication_recovery.ADMITTED_KIND:
                if proof.get('ceased') is not True:
                    refuse('recovery acting ownership is ambiguous for ' + job)
            elif not ((proof.get('runtime') in fresh_attempt.CEASED_RUNTIME
                       and proof.get('cleanup') in fresh_attempt.SETTLED_CLEANUP
                       and proof.get('resource') in ('returned', 'never acquired: this attempt was never launched'))
                      or (proof.get('runtime') is None and str(proof.get('basis', '')).startswith('no attempt was ever recorded'))):
                refuse('recovery acting ownership is ambiguous for ' + job)
        rows[job].update(work_id=work, predecessor=prior, receipt_operation=op['operation_id'], receipt=op['result'])
        completed[job] = op['rowid']
    for op in operations:
        if op['kind'] in (fresh_attempt.INTENT_KIND, publication_recovery.INTENT_KIND):
            value = json.loads(op['result'])
            if value['job_id'] not in completed:
                refuse('pending recovery admission holds conversion: ' + op['operation_id'])
    for job, row in rows.items():
        works = {one[0] for one in connection.execute('SELECT DISTINCT work_id FROM stages WHERE job_id=?', (job,))}
        if row['work_id'] is not None and works and works != {row['work_id']}:
            refuse('Run binding differs from its admitted Work stages: ' + job)
    successors = {}
    for job, row in rows.items():
        prior = row['predecessor']
        if prior is None:
            continue
        if rows[prior]['work_id'] != row['work_id']:
            # A historical fresh attempt can explicitly target a different
            # Work. Preserve the lineage; never merge those item identities.
            continue
        if prior in successors:
            refuse('ambiguous recovery order after ' + prior)
        successors[prior] = job
        if prior in completed and completed[prior] >= completed[job]:
            refuse('recovery receipts contradict predecessor order')
    for job in rows:
        seen = set()
        current = job
        while current is not None:
            if current in seen:
                refuse('cyclic recovery order')
            seen.add(current)
            current = rows[current]['predecessor']
    return list(rows.values())


def read_run_history(job_store, *, authority_uuid, incarnation, clock, authority_store, work_id):
    """Owner read composition; no runtime calls and no cross-store transaction."""
    from ..authority import Authority
    with Authority.open_readonly(authority_store, expected_authority_uuid=authority_uuid) as authority:
        history = authority.job_runs(work_id)
    with JobStore.open_readonly(job_store, authority_uuid=authority_uuid, incarnation=incarnation, clock=clock) as jobs:
        lineage = {row['job_id']: row for row in jobs.run_lineage()}
    return dict(history, runs=[dict(selection=entry, lineage=lineage.get(entry['job_id'])) for entry in history['history']])


def replacement_run_lineage(connection, legacy):
    """Compose new inert reservations without reinterpreting legacy receipts."""
    import json
    from ..contracts import digest
    from . import run_replacement
    from .store import job_signature
    rows = {row['job_id']: row for row in legacy}
    reservations = {}
    for op in connection.execute("SELECT * FROM operations WHERE kind=? AND state='committed' ORDER BY rowid", (run_replacement.RESERVE,)):
        value = json.loads(op['result'])
        job = value['job_id']
        if job in rows or job in reservations or op['operation_id'] != run_replacement.RESERVE + ':' + value['operation_id']:
            refuse('replacement identity collides with existing Run')
        operands = {key: item for key, item in value.items() if key not in ('original_review_base', 'request_digest', 'at')}
        if op['signature'] != job_signature(run_replacement.RESERVE, operands) or value['request_digest'] != digest(operands):
            refuse('replacement reservation differs from its original operands')
        reservations[job] = value
        rows[job] = dict(job_id=job, work_id=None, predecessor=None, receipt_operation=op['operation_id'], receipt=op['result'])
    for op in connection.execute("SELECT * FROM operations WHERE kind=? AND state='committed' ORDER BY rowid", (run_replacement.BIND,)):
        value = json.loads(op['result'])
        job = value['job_id']
        reserved = reservations.get(job)
        if reserved is None:
            refuse('replacement binding has no reservation')
        selection = value['selection']
        if op['signature'] != job_signature(run_replacement.BIND, dict(reservation=reserved, selection=selection)):
            refuse('replacement binding differs from its original operands')
        if (value['reservation_digest'] != digest(reserved) or selection['reservation_digest'] != digest(reserved)
                or op['operation_id'] != run_replacement.BIND + ':' + reserved['operation_id']
                or selection['reservation_operation'] != reserved['operation_id']
                or selection['authority_uuid'] != reserved['authority_uuid']
                or selection['revision'] != reserved['expect_revision'] + 1
                or value['original_review_base'] != reserved['original_review_base'] or value['retained'] != reserved['retained']
                or any(value[key] != reserved[key] or selection[key] != reserved[key] for key in ('job_id', 'work_id', 'predecessor'))):
            refuse('replacement binding differs from its reserved contract')
        if run_replacement.withdrawn_in(connection, reserved['operation_id']) is not None:
            # 03F: an owner-withdrawn, never-admitted successor confers no
            # lineage; the predecessor may be replaced again.
            continue
        prior = rows.get(value['predecessor'])
        if prior is None or prior['work_id'] != value['work_id']:
            refuse('replacement predecessor belongs to another Job')
        if any(row['predecessor'] == value['predecessor'] and row['work_id'] == value['work_id'] for row in rows.values()):
            refuse('replacement predecessor already has a successor')
        rows[job] = dict(job_id=job, work_id=value['work_id'], predecessor=value['predecessor'],
                         receipt_operation=op['operation_id'], receipt=op['result'])
    return list(rows.values())
