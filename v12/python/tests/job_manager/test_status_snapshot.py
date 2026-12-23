"""Operation-local status snapshots: real stores, deterministic provider boundary."""
import contextlib
import io
import json
from unittest import TestCase, mock
from uuid import UUID as Uuid

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import projection, read_snapshot, job_archive, job_signature, worker_inbox
from baton_v12.job_manager import episodes, submission as submitted
from baton_v12.job_manager.reading import _ReadOnly
from baton_v12.records import Records, read_rows
from tests.job_manager import fixtures
from tools import job_viewer, stack


class Snapshot(fixtures.JobManagerCase):
    def setUp(self):
        super().setUp()
        self.jobs = self.store()
        self.manager = self.control()
        self.reads = _ReadOnly(self.manager)

    def populate(self, count, attempts=1):
        for number in range(count):
            identity = str(Uuid(int=number + 1))
            fixtures.admitted_submit(self.jobs, fixtures.submission('submission-' + identity, [fixtures.job(identity, stages=[fixtures.stage(work_id='0000000a-W' + str(number + 1))])]))
            stage = identity + '/implementation'
            for _ in range(attempts - 1):
                ended = episodes.end_episode(self.jobs, episodes.live_of(self.jobs, stage), 'abandoned-after-restart', 1)
                episodes.open_next(self.jobs, stage, ended)
        return str(Uuid(int=1))

    def admit_current(self, identity):
        acts = self.operations(control=self.manager)
        stage = self.attempting(self.jobs, identity + '/implementation')
        self.session.open_work(stage['work_id'])
        acts.admit(stage, submitted.job_of(self.jobs, identity))

    def counted(self, body):
        counts = [0, 0]
        def trace(index, sql):
            if sql.lstrip().upper().startswith(('SELECT', 'WITH')):
                counts[index] += 1
        self.jobs._connection.set_trace_callback(lambda sql: trace(0, sql))
        self.manager._connection.set_trace_callback(lambda sql: trace(1, sql))
        try:
            result = body()
        finally:
            self.jobs._connection.set_trace_callback(None)
            self.manager._connection.set_trace_callback(None)
        return result, tuple(counts)

    def status(self, **kwargs):
        return projection.status(self.jobs, self.reads, observed_at=fixtures.NOW, **kwargs)

    def reference(self):
        # Same owner validators and projection, reading live rows as before.
        # This explicitly disables only the new batched-loading boundaries.
        # 09I: and retains nothing. Its derivation's snapshot store IS the live
        # store, so a retained one (02T) served the next status read from live
        # rows and that read's count measured the reference path, not the
        # batched one (the 105 budget below measured exactly that).
        from baton_v12.job_manager import projection_cache
        with mock.patch.object(read_snapshot, 'load', side_effect=lambda store, job_ids=None: store), mock.patch.object(_ReadOnly, 'for_snapshot', lambda self, snapshot: self), \
                mock.patch.object(projection_cache, 'retain_snapshot', lambda store, mark, snapshot: None):
            return self.status()

    def test_output_and_cli_tui_equivalence_with_history_and_owner_records(self):
        identity = self.populate(3, 4)
        for kind, result in [('owner.take-manual-control', dict(job_id=identity, in_flight=[], sequence=1)),
                             ('owner.close-job', dict(job_id=identity, recorded_at=fixtures.NOW, recorded_by=dict(participant='owner'), comment='retained')),
                             (job_archive.LEGACY_KIND, dict(job_id=identity, archived=True))]:
            self.jobs.transact(kind, kind, job_signature(kind, result), lambda connection, result=result: result)
        expected = self.reference()
        actual, counts = self.counted(self.status)
        self.assertEqual(actual, expected)
        for document in (expected, actual):
            output = io.StringIO()
            stack._print_job_outcomes(dict(state='fresh', canonical=True, document=document), output)
            view = job_viewer.read_snapshot(document, received_at=0)
            rendered = (output.getvalue(), job_viewer.render_list(view, now=0, wall_now=0), job_viewer.render_detail(view, identity, now=0, wall_now=0))
            if document is expected:
                baseline = rendered
            else:
                self.assertEqual(rendered, baseline)
        # int-r47 merge: a constant budget. Measured: base lineage 91, +05U 94, +05J 98, all combined 101
        # (each feature adds a fixed read; growth is guarded by the next test).
        # 09I: those counts were of the reference path the retained reference
        # snapshot served (79 + 23 at 12.14.4, 100 + 23 with 14.5's per-Job
        # frozen-stage reads). The batched read itself is 40 + 23 = 63 at both;
        # the budget is unchanged.
        self.assertLess(sum(counts), 105)

    def test_select_counts_do_not_grow_with_jobs_or_attempts(self):
        self.admit_current(self.populate(1, 1))
        _, small = self.counted(self.status)
        for number in range(1, 8):
            identity = str(Uuid(int=number + 1))
            fixtures.admitted_submit(self.jobs, fixtures.submission('more-' + identity, [fixtures.job(identity, stages=[fixtures.stage(work_id='0000000a-W' + str(number + 1))])]))
            for _ in range(5):
                stage = identity + '/implementation'
                ended = episodes.end_episode(self.jobs, episodes.live_of(self.jobs, stage), 'abandoned-after-restart', 1)
                episodes.open_next(self.jobs, stage, ended)
            self.admit_current(identity)
        result, medium = self.counted(self.status)
        self.assertEqual(len(result['jobs']), 8)
        for number in range(8, 20):
            identity = str(Uuid(int=number + 1))
            fixtures.admitted_submit(self.jobs, fixtures.submission('more-' + identity, [fixtures.job(identity, stages=[fixtures.stage(work_id='0000000a-W' + str(number + 1))])]))
            for _ in range(11):
                stage = identity + '/implementation'
                ended = episodes.end_episode(self.jobs, episodes.live_of(self.jobs, stage), 'abandoned-after-restart', 1)
                episodes.open_next(self.jobs, stage, ended)
            self.admit_current(identity)
        _, large = self.counted(self.status)
        self.assertEqual(small, medium)
        self.assertEqual(small, large)
        self.assertLess(sum(large), 100)

    def test_selected_job_load_excludes_unrelated_rows_and_preserves_output(self):
        identity = self.populate(7, 3)
        for number in range(1, 8):
            self.admit_current(str(Uuid(int=number)))
        all_jobs = self.status()
        snapshot = read_snapshot.load(self.jobs, [identity])
        self.assertEqual([row['job_id'] for row in snapshot._connection.tables['jobs']], [identity])
        self.assertTrue(all(row['job_id'] == identity for row in snapshot._connection.tables['stages']))
        selected, count = self.counted(lambda: self.status(job_ids=[identity]))
        self.assertEqual(selected['jobs'], [row for row in all_jobs['jobs'] if row['job_id'] == identity])
        self.assertLess(sum(count), 100)
        from baton_v12.worker_manager.read_snapshot import load as load_control
        control = load_control(self.manager, snapshot)
        offers = control._connection.tables['offers']
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0]['runtime_attempt_id'], episodes.live_of(self.jobs, identity + '/implementation')['attempt_id'])

    def test_selected_job_keeps_dependency_states_without_unrelated_jobs(self):
        first, second, other = [str(Uuid(int=n)) for n in (1, 2, 3)]
        fixtures.admitted_submit(self.jobs, fixtures.submission('dependent', [
            fixtures.job(first), fixtures.job(second, stages=[fixtures.stage(work_id=fixtures.WORK_B,
                depends_on=[dict(job_id=first, kind='implementation')])]), fixtures.job(other)]))
        expected = self.status()
        selected = self.status(job_ids=[second])
        self.assertEqual(selected['jobs'], [row for row in expected['jobs'] if row['job_id'] == second])
        frozen = read_snapshot.load(self.jobs, [second])
        self.assertEqual({row['job_id'] for row in frozen._connection.tables['jobs']}, {first, second})

    def test_derivation_cannot_execute_sql_and_snapshot_is_operation_local(self):
        identity = self.populate(1)
        frozen = read_snapshot.load(self.jobs)
        before = projection.status(frozen, self.reads, observed_at=fixtures.NOW)
        stage = identity + '/implementation'
        ended = episodes.end_episode(self.jobs, episodes.live_of(self.jobs, stage), 'abandoned-after-restart', 1)
        episodes.open_next(self.jobs, stage, ended)
        self.assertEqual(projection.status(frozen, self.reads, observed_at=fixtures.NOW), before)
        self.assertEqual(self.status()['jobs'][0]['stages'][0]['episode'], 2)
        with self.assertRaisesRegex(RuntimeError, 'SQL is forbidden'):
            frozen._connection.execute('SELECT * FROM jobs')

    def test_control_snapshot_sees_concurrent_admission_on_next_refresh(self):
        self.populate(1)
        acts = self.operations(control=self.manager)
        fired = []
        original = self.reads.for_snapshot
        def prepare(snapshot):
            result = original(snapshot)
            if not fired:
                fired.append(True)
                stage = next(iter(snapshot['owned'].values()))
                acts.admit(stage['attempt'], stage['job'])
                from baton_v12.worker_manager import accept_offer
                accept_offer(self.manager, acts.port, offer_id=stage['attempt']['offer_id'], decision='accept', bearer=self.delivered[-1]['bearer'], now=fixtures.NOW, runtime_attempt_id=stage['attempt']['attempt_id'], work_ref=dict(authority_uuid=fixtures.UUID, work_id=stage['stage']['work_id']))
                acts.claim(stage['attempt'])
            return result
        with mock.patch.object(self.reads, 'for_snapshot', side_effect=prepare):
            before = self.status()
        after = self.status()
        self.assertEqual(before['jobs'][0]['stages'][0]['state'], 'queued')
        self.assertEqual(after['jobs'][0]['stages'][0]['state'], 'claimed')
        self.assertEqual(self.status(job_ids=[str(Uuid(int=1))]), after)

    def test_composed_readers_share_one_control_snapshot_across_handles(self):
        from baton_v12.worker_manager import ControlStore
        from baton_v12.worker_manager.read_snapshot import load
        self.populate(1)
        jobs = read_snapshot.load(self.jobs)
        first = load(self.manager, jobs, all_records=True)
        self.admit_current(str(Uuid(int=1)))
        with ControlStore.open_readonly(self.manager.database, incarnation=self.manager.incarnation, clock=self.clock) as other:
            queries = []
            other._connection.set_trace_callback(queries.append)
            second = load(other, jobs, all_records=True)
            self.assertIs(first._connection, second._connection)
            self.assertEqual(queries, [])
            self.assertEqual(second._connection.tables['offers'], [])
            refreshed = load(other, read_snapshot.load(self.jobs), all_records=True)
            self.assertEqual(len(refreshed._connection.tables['offers']), 1)

    def test_live_offer_provenance_checks_are_preserved(self):
        self.populate(1)
        acts = self.operations(control=self.manager)
        stage = self.attempting(self.jobs, str(Uuid(int=1)) + '/implementation')
        acts.admit(stage, submitted.job_of(self.jobs, stage['job_id']))
        self.assertEqual(self.status(), self.reference())
        # A valid signed operation for a different input is still refused by
        # the canonical binding proof; the snapshot does not bless its bytes.
        record = self.manager.operation_record('offer.issue:' + stage['offer_id'])
        signature = json.loads(record['signature'])
        signature['operands']['input_digest'] = 'sha256:' + 'f' * 64
        from baton_v12.worker_manager import manager_signature
        self.manager._connection.execute('UPDATE operations SET signature=? WHERE operation_id=?',
            (manager_signature(record['kind'], signature['operands']), record['operation_id']))
        with self.assertRaises(ContractRefusal):
            self.status()

    def raced_change(self, race, archived=False, prepare=None):
        """03H: the Job-level archive journal re-derives the Job's Run set inside its write."""
        identity = self.populate(2)
        if prepare is not None:
            prepare(identity)
        work = dict(work_id='0000000a-W1', status='closed', outcome='cancelled')
        original = projection.status
        def raced(*args, **kwargs):
            document = original(*args, **kwargs)
            race(identity)
            return document
        actor = dict(authority_uuid=fixtures.UUID, principal='owner', participant='owner')
        import re
        # 082: each command is a labelled template here (no instance is known below the CLI).
        label = 'Template, not runnable as shown; first replace <instance.json>: '
        rerun = ("check it with " + label + "`baton-v12-stack status --instance '<instance.json>'`, then rerun " + label + "`baton-v12-stack job "
                 + ('archive' if archived else 'restore') + " 0W1 --instance '<instance.json>'` with a new operation")
        with mock.patch.object(projection, 'status', side_effect=raced), self.assertRaisesRegex(ContractRefusal, 'changed while it was being archived.*' + re.escape(rerun)):
            job_archive.change(self.jobs, work, display='0W1', archived=archived, operation_id='race', actor=actor, operations=self.reads)
        self.assertIsNone(self.jobs.operation_record('race'))

    def test_archive_refuses_when_a_run_phase_changes_before_commit(self):
        def phase(identity):
            stage = identity + '/implementation'
            ended = episodes.end_episode(self.jobs, episodes.live_of(self.jobs, stage), 'abandoned-after-restart', 1)
            episodes.open_next(self.jobs, stage, ended)
        self.raced_change(phase)

    def replacement(self, identity, admit):
        from baton_v12.job_manager import run_replacement
        def journal(kind, operation, result):
            self.jobs.transact(operation, kind, job_signature(kind, result), lambda connection: result)
        if not admit:
            journal(run_replacement.RESERVE, 'reserve-1', dict(operation_id='reserve-1', work_id='0000000a-W1', job_id=str(Uuid(int=99)), predecessor=identity))
        else:
            journal(run_replacement.ADMITTED, run_replacement.ADMITTED + ':reserve-1', dict(operation_id='reserve-1', job_id=str(Uuid(int=99))))

    def test_archive_refuses_when_a_replacement_is_reserved_before_commit(self):
        self.raced_change(lambda identity: self.replacement(identity, admit=False))

    def test_archive_refuses_when_a_replacement_is_admitted_before_commit(self):
        self.raced_change(lambda identity: self.replacement(identity, admit=True), prepare=lambda identity: self.replacement(identity, admit=False))

    def test_capacity_documents_are_plain_json_on_live_and_snapshot_reads(self):
        from baton_v12.contracts.pod import own
        from baton_v12.job_manager import integration_capacity
        from tests.job_manager.test_managed_integration_capacity import CapacityCase
        fixture = CapacityCase()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        jobs, stage, allocation, registered = fixture.registered()
        expected = integration_capacity.integration_capacity_of(jobs, fixture.ORCHESTRATION)
        for source in (jobs, read_snapshot.load(jobs, [stage['job_id']])):
            document = integration_capacity.integration_capacity_of(source, fixture.ORCHESTRATION)
            self.assertEqual(document, expected)
            self.assertEqual(own(document), document)
            self.assertIs(type(document['root']), dict)
            self.assertTrue(all(type(member) is dict for member in document['members']))
            self.assertEqual(integration_capacity.root_of_allocation(source, allocation['assignment_id']), expected['root'])
        self.assertEqual(own(registered), registered)

    def test_manual_execution_gate_matches_the_live_join_across_transitions(self):
        from tests.job_manager.test_job_control import ManualSelectionAndBudget, at
        case = ManualSelectionAndBudget()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.add('routing')
        execution = case.manual.execution_job_id('research', 'routing')
        for transition in (lambda: None, lambda: case.start('routing'), lambda: case.settle('routing')):
            transition()
            frozen = read_snapshot.load(case.jobs, [execution])
            for identity in (execution, 'absent'):
                self.assertEqual(case.manual.execution_gate(frozen._connection, identity, at(12)),
                                 case.manual.execution_gate(case.jobs._connection, identity, at(12)))

    def test_unreadable_deferrals_keep_the_live_evidence_error_and_execution_state(self):
        identity = self.populate(1)
        self.jobs._connection.execute('DROP TABLE deferrals')
        expected = self.reference()
        self.assertEqual(self.status(), expected)
        self.assertEqual(self.status(job_ids=[identity]), expected)
        stage = identity + '/implementation'
        reason = projection.deferral_of(read_snapshot.load(self.jobs, [identity]), stage)
        self.assertEqual(reason, projection.deferral_of(self.jobs, stage))
        self.assertEqual(reason[0]['code'], 'unreadable')

    def test_record_selectors_match_sql_order_null_and_json_semantics(self):
        self.populate(1)
        snapshot = read_snapshot.load(self.jobs)
        selections = [('jobs', dict(order=('submission_id', 'ordinal'))),
                      ('episodes', dict(null=('ended_state',), order=('-episode',))),
                      ('operations', dict(equal=(('state', 'committed'),), columns=('result',), order=('-rowid',))),
                      ('operations', dict(equal=(('result.job_id', str(Uuid(int=1))),), columns=('kind',), order=('rowid',)))]
        for table, kwargs in selections:
            with self.subTest(table=table, kwargs=kwargs):
                self.assertEqual([dict(row) for row in read_rows(snapshot._connection, table, **kwargs)],
                                 [dict(row) for row in read_rows(self.jobs._connection, table, **kwargs)])

    def test_authority_snapshot_counts_equivalence_and_next_refresh(self):
        from pathlib import Path
        from baton_v12.authority import Authority, V12
        from baton_v12.authority.read_snapshot import load
        authority = Authority.create(str(Path(self.root, 'authority.sqlite3')), authority_uuid=fixtures.UUID, clock=self.clock)
        self.addCleanup(authority.__exit__, None, None, None)
        counts = []
        for size in (1, 7, 21):
            for number in range(len(authority.works_with_labels()) + 1, size + 1):
                authority.create_work('0000000a-W' + str(number), 'impl', contract=V12, operation_id='create-' + str(number), labels=['snapshot'])
            calls = []
            authority._core._store._db.set_trace_callback(lambda sql: calls.append(sql) if sql.startswith('SELECT') else None)
            try:
                frozen = load(authority)
                document = frozen.work_snapshot()
            finally:
                authority._core._store._db.set_trace_callback(None)
            counts.append(len(calls))
            self.assertEqual(len(document['works']), size)
            expected = [dict(authority.project_work(work), capture=authority.work_capture(work), nomination=authority.work_selection(work), prerequisites=authority.prerequisites(work), run_selection={key: authority.job_runs(work)[key] for key in ('selected_job_id', 'acting_job_id')}, progress=(authority.work_progress(work)['progress'] or [None])[-1]) for work in authority.works_with_labels()]  # 05N
            self.assertEqual(document['works'], expected)
        self.assertEqual(counts, [counts[0]] * 3)
        authority.create_work('0000000a-W22', 'impl', contract=V12, operation_id='late')
        self.assertEqual(len(frozen.work_snapshot()['works']), 21)
        self.assertEqual(len(authority.work_snapshot()['works']), 22)


    # Work 020: whole-store derivations run once per detached snapshot.

    def test_pending_endings_is_derived_once_per_snapshot_and_once_per_live_store_change(self):
        from baton_v12.job_manager import ending
        for number in range(4):
            identity = str(Uuid(int=number + 1))
            fixtures.admitted_submit(self.jobs, fixtures.submission('memo-' + identity, [fixtures.job(identity, stages=[fixtures.stage(work_id='0000000a-W' + str(number + 1))])]))
        derive = ending._pending_endings
        with mock.patch.object(ending, '_pending_endings', side_effect=derive) as counted:
            self.status()
            self.assertEqual(counted.call_count, 1)
            # 047 supersedes "never on a live store": the live store derives
            # once per CHANGE of its watermark, and again after any write.
            ending.pending_endings(self.jobs)
            ending.pending_endings(self.jobs)
            self.assertEqual(counted.call_count, 2)
            fixtures.admitted_submit(self.jobs, fixtures.submission('memo-late', [fixtures.job(str(Uuid(int=99)), stages=[fixtures.stage(work_id='0000000a-W99')])]))
            ending.pending_endings(self.jobs)
            self.assertEqual(counted.call_count, 3)
        self.assertEqual(self.status(), self.reference())

    def test_a_memoized_answer_is_a_copy_and_a_refusal_is_not_kept(self):
        from baton_v12.records import snapshot_memo
        snapshot = read_snapshot.load(self.jobs)
        calls = []
        def compute(store):
            calls.append(1)
            return [{'k': 1}]
        first = snapshot_memo(snapshot, 'probe', compute)
        first[0]['k'] = 2
        self.assertEqual(snapshot_memo(snapshot, 'probe', compute), [{'k': 1}])
        self.assertEqual(len(calls), 1)
        def refuse(store):
            calls.append(1)
            raise ContractRefusal('refused', 'precondition', 'refused')
        for _ in range(2):
            with self.assertRaises(ContractRefusal):
                snapshot_memo(snapshot, 'refusing', refuse)
        self.assertEqual(len(calls), 3)
        snapshot_memo(self.jobs, 'probe', compute)
        snapshot_memo(self.jobs, 'probe', compute)
        self.assertEqual(len(calls), 5)


class LoneSurrogate(fixtures.JobManagerCase):
    def test_lone_surrogates_are_found_and_astral_characters_are_not(self):
        from baton_v12.contracts import canonical
        for text, expected in (('', False), ('plain', False), ('a\U0001F600b', False), ('a\ud800b', True), ('\udfff', True), ('x' * 10000 + '\udc00', True)):
            self.assertEqual(canonical._has_lone_surrogate(text), expected, repr(text[-3:]))


class SharedJobProjection(TestCase):
    """S4 uses real stores and the canonical S2/S3 owners; no live engine."""

    def setUp(self):
        from tests.job_manager.test_run_replacement import Replacement
        self.case = Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        with contextlib.redirect_stdout(io.StringIO()):
            self.case.setUp()

    def read(self, *, control=True):
        from baton_v12.job_manager.reading import read_status
        places = self.case.fixture.owned
        return read_status(places['job_store'], authority_uuid=self.case.store.authority_uuid,
                           incarnation='s4-status', clock=self.case.store._now,
                           authority_store=places['authority_store'],
                           control_store=places['control_store'] if control else None)

    def row(self, document):
        return next(row for row in document['job_rows'] if row['work_id'] == self.case.work)

    def test_replacement_keeps_one_row_and_exact_acting_run_without_read_effects(self):
        from baton_v12.job_manager import admission_drain, run_replacement, scheduler
        from baton_v12.worker_manager import ControlStore
        from baton_v12.authority.read_snapshot import load as load_authority
        from baton_v12.worker_manager.read_snapshot import load as load_control
        stage = submitted.stages_of(self.case.store, self.case.prior)[0]
        stage = episodes.attempting(stage, episodes.live_of(self.case.store, stage['stage_id']))
        intent = admission_drain.begin_effect(self.case.store, stage, 'launch')
        binding = self.case.accept(self.case.operands())
        before = list(self.case.store._connection.iterdump())
        with ControlStore.open_readonly(self.case.fixture.owned['control_store'], incarnation='s4-test', clock=self.case.store._now) as control:
            live = scheduler.replacement_barrier(self.case.store, self.case.authority, control, binding)
            detached = read_snapshot.load(self.case.store)
            recorded = scheduler.replacement_barrier(detached, load_authority(self.case.authority), load_control(control, detached, all_records=True), binding)
        self.assertEqual(live, recorded)
        document = self.read()
        row = self.row(document)
        self.assertEqual(len([one for one in document['job_rows'] if one['work_id'] == self.case.work]), 1)
        self.assertEqual(row['selected_run_id'], binding['job_id'])
        self.assertEqual(row['acting_run_id'], self.case.prior)
        self.assertEqual(row['acting_run']['job_id'], self.case.prior)
        self.assertEqual(row['job_word'], 'ACTIVE')
        self.assertEqual(len(row['runs']), 2)
        self.assertIn(dict(kind='dispatch intent requires reconciliation', identity=intent['operation_id']), row['replacement_barrier']['holds'])
        self.assertEqual(row['replacement_barrier']['holds'], live['holds'])
        self.assertFalse(row['archived'])
        self.assertEqual(list(self.case.store._connection.iterdump()), before)
        self.assertIsNone(run_replacement.receipt(self.case.store, binding['operation_id'], scheduler.REPLACEMENT_ACTIVE))

    def test_absent_control_does_not_claim_empty_replacement_barrier(self):
        self.case.accept(self.case.operands())
        row = self.row(self.read(control=False))
        self.assertEqual(row['replacement_barrier']['state'], 'unavailable')
        self.assertNotIn('holds', row['replacement_barrier'])
        self.assertEqual(row['acting_run_id'], self.case.prior)

    def test_one_run_and_parked_job_are_distinct_rows(self):
        document = self.read()
        row = self.row(document)
        self.assertEqual(row['selected_run_id'], self.case.prior)
        self.assertEqual(len(row['runs']), 1)
        parked = [one for one in document['job_rows'] if not one['runs']]
        self.assertTrue(parked)
        self.assertTrue(all(one['job_word'] == 'PARKED' for one in parked))
        self.assertEqual(document['unbound_runs'], [])

    def test_bound_successor_done_projects_real_receipt_and_satisfying_run(self):
        from uuid import uuid4
        from baton_v12.job_manager import scheduler, successful_done
        from baton_v12.worker_manager import ControlStore
        binding = self.case.accept(self.case.operands(retained=None))
        with ControlStore.open(self.case.fixture.owned['control_store'], incarnation='s4-done', clock=self.case.store._now) as control:
            scheduler.resume_replacements(self.case.store, self.case.authority, control)
            actor = {key: getattr(self.case.owner, key) for key in ('authority_uuid', 'participant', 'principal', 'uid')}
            receipt = successful_done.mark(self.case.store, self.case.authority, control, binding['job_id'],
                operation_id=str(uuid4()), reason='Owner confirms delivery', actor=actor)
        row = self.row(self.read())
        self.assertEqual(row['job_word'], 'DONE')
        self.assertEqual(row['satisfying_run_id'], binding['job_id'])
        self.assertEqual(row['run_history']['done_receipt'], receipt)
        self.assertEqual(len(row['runs']), 2)
        self.assertFalse(row['archived'])

    def test_declared_closures_do_not_invent_done(self):
        from baton_v12.job_manager import work_views
        work = self.row(self.read())
        work = dict(work, status='closed')
        for outcome, expected in [('satisfied-elsewhere', 'SATISFIED'), ('cancelled', 'CANCELLED'),
                                  ('rejected', 'REJECTED'), ('non-satisfying', 'UNSATISFIED'), ('satisfying', None), (None, None)]:
            with self.subTest(outcome=outcome):
                document = dict(works=[dict(work, outcome=outcome)], jobs=[])
                row = work_views.job_projection(document, None, None)['job_rows'][0]
                self.assertEqual(row['job_word'], expected)
        history = dict(work['run_history'], satisfying_job_id=self.case.prior, done_receipt={'receipt': 'explicit test evidence'})
        document = dict(works=[dict(work, outcome='satisfying', run_history=history)], jobs=[])
        self.assertEqual(work_views.job_projection(document, None, None)['job_rows'][0]['job_word'], 'DONE')

    def test_03W_an_open_work_whose_current_run_was_cancelled_is_parked(self):
        import re
        from baton_v12.job_manager import job_archive, work_views
        from baton_v12.contracts import ContractRefusal
        work = dict(self.row(self.read()), status='open', outcome=None)
        acting = work['run_history']['acting_job_id'] or work['run_history']['selected_job_id']
        cancelled = dict(job_id=acting, stages=[dict(stage_id='s', state='cancelled')], cancellation=dict(shutdown='complete'))
        def word(work_, run):
            return work_views.job_projection(dict(works=[work_], jobs=[run]), None, None)['job_rows'][0]['job_word']
        self.assertEqual(word(work, cancelled), 'PARKED')
        self.assertEqual(word(dict(work, status='closed', outcome='cancelled'), cancelled), 'CANCELLED')
        running = dict(job_id=acting, stages=[dict(stage_id='s', state='running')])
        self.assertEqual(word(work, running), 'ACTIVE')
        with self.assertRaises(ContractRefusal) as refused:
            job_archive.check(work, '03Q', [cancelled], work['run_history'])
        self.assertIn('PARKED', str(refused.exception))
        self.assertIn('(Job open; its Run ' + acting + ' was cancelled)', str(refused.exception))
        # 082: every named command is rendered by the one renderer -- quoted blanks, a fresh request id.
        self.assertRegex(str(refused.exception), re.escape("`baton-v12-stack job replace-run 03Q --instance '<instance.json>' --expect-run " + acting
                                                           + ' --request-id ') + '[0-9a-f-]{36}' + re.escape(" --reason '<reason>'`"))
        self.assertRegex(str(refused.exception), re.escape("`baton-v12-stack job close 03Q --instance '<instance.json>' --participant '<owner-participant>' --request-id ")
                         + '[0-9a-f-]{36}' + re.escape(" --outcome cancelled --rationale '<rationale>'`, then rerun Template, not runnable as shown; first replace "
                                                         "<instance.json>: `baton-v12-stack job archive 03Q --instance '<instance.json>'`"))


class RecoveryEvidenceReads(TestCase):
    """Initialization metadata is observed without touching the mounted home."""

    def setUp(self):
        from tests.manager import test_provider_home
        self.case = test_provider_home.FailedInitializationRecovery('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def evidence(self, path='codex/auth.json'):
        from baton_v12.worker_manager import provider_home
        return provider_home.recovery_evidence_of(self.case.mount.root, self.case.mount.identity, path)

    def test_metadata_reader_is_lockless_and_does_not_enter_home(self):
        from baton_v12.worker_manager import provider_home
        before = (self.case.state / 'credential.json').read_bytes()
        original = provider_home._directory
        visited = []
        def directory(path, **kw):
            self.assertEqual(str(path), str(self.case.state))
            self.assertFalse(kw.get('create'))
            visited.append(str(path))
            return original(path, **kw)
        with mock.patch.object(provider_home, '_directory', directory), \
             mock.patch.object(provider_home.fcntl, 'flock', side_effect=AssertionError('read must not lock')), \
             mock.patch.object(provider_home, '_home_snapshot', side_effect=AssertionError('read must not walk home')), \
             mock.patch.object(provider_home, '_write', side_effect=AssertionError('read must not write')):
            evidence = self.evidence()
        self.assertEqual(evidence, dict(availability='available', state='initializing',
            receipt_id=self.case.original['receipt_id'], path='codex/auth.json'))
        self.assertEqual(visited, [str(self.case.state)])
        self.assertEqual((self.case.state / 'credential.json').read_bytes(), before)

    def test_missing_malformed_private_and_mismatched_records_are_unavailable(self):
        from baton_v12.worker_manager import provider_home
        path = self.case.state / 'credential.json'
        self.assertEqual(self.evidence('other/auth.json')['availability'], 'unavailable')
        original = path.read_bytes()
        for payload in (b'null', b'{}', b'[]', b'{broken'):
            path.write_bytes(payload)
            value = self.evidence()
            self.assertEqual(value['availability'], 'unavailable')
            self.assertNotIn('receipt_id', value)
        path.write_bytes(original)
        path.chmod(0o644)
        self.assertEqual(self.evidence()['availability'], 'unavailable')
        path.unlink()
        self.assertEqual(self.evidence()['availability'], 'unavailable')
        self.assertEqual(provider_home.recovery_evidence_of(None, {}, None)['availability'], 'unavailable')

    def test_detached_selection_composes_only_bounded_metadata(self):
        from baton_v12.job_manager.reading import _recovery_evidence
        from baton_v12.worker_manager.read_snapshot import load
        from types import SimpleNamespace
        control = load(self.case.control, SimpleNamespace(), all_records=True)
        document = dict(jobs=[dict(stages=[dict(attempt_id=self.case.kw['attempt_id'])])])
        self.assertEqual(_recovery_evidence(document, control)[self.case.kw['attempt_id']], self.evidence())
        self.assertEqual(_recovery_evidence(document, None)[self.case.kw['attempt_id']]['availability'], 'unavailable')

    def test_displayed_credential_command_withdraws_fenced_initialization(self):
        import shlex
        from tools import job_observation, stack_command
        self.case.fence()
        attempt = self.case.kw['attempt_id']
        stage = dict(stage_id='synthetic-job/implementation', kind='implementation', attempt_id=attempt,
                     state='exceptional', runtime={}, allocation={})
        actions = job_observation.recovery_actions(dict(credential_recovery={attempt: self.evidence()}),
            dict(job_id='synthetic-job', stages=[stage]), [])
        [action] = actions
        self.assertNotIn('fresh-attempt', action['command'])
        operands = {'<control-store>': self.case.case.path, '<owner-decision-id>': self.case.args['decision_id']}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(stack_command.main([str(operands.get(word, word)) for word in shlex.split(action['command'])]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result['receipt_id'], self.case.args['receipt_id'])
        self.assertFalse(result['automatic_retry'])
        self.assertEqual(self.evidence()['state'], 'withdrawn')

    def test_withdrawn_metadata_keeps_exact_receipt_and_decision(self):
        from tools import credential_recovery
        self.case.fence()
        result = credential_recovery.withdraw(self.case.control, attempt_id=self.case.kw['attempt_id'], **self.case.args)
        self.assertFalse(result['automatic_retry'])
        value = self.evidence()
        self.assertEqual(value['state'], 'withdrawn')
        self.assertEqual(value['receipt_id'], self.case.args['receipt_id'])
        self.assertEqual(value['decision_id'], self.case.args['decision_id'])


class DetachedReviewUncertainty(fixtures.JobManagerCase):
    def test_live_and_detached_items_keep_commit_order_and_original_bytes(self):
        from baton_v12.job_manager import review_uncertainty
        store = self.store()
        for name in ('z-first', 'a-second'):
            record = dict(job_id='example', state='held-for-owner', evidence=dict(attempt_id=name))
            store.transact(name, review_uncertainty.KIND, job_signature(review_uncertainty.KIND, record), lambda connection, record=record: record)
        before = list(store._connection.iterdump())
        self.assertEqual(review_uncertainty.items_of(read_snapshot.load(store)), review_uncertainty.items_of(store))
        self.assertEqual([row['evidence']['attempt_id'] for row in review_uncertainty.items_of(read_snapshot.load(store))], ['z-first', 'a-second'])
        self.assertEqual(before, list(store._connection.iterdump()))


class JobRowsReferenceTheirRuns(TestCase):
    """040: a Job row carries ITS OWN recovery facts and Run summaries that
    reference `jobs`; nothing instance-wide or whole-Run repeats per row.
    Live, 150 rows each repeating the instance tables and whole Runs made a
    96 MB status document, over the TUI's 16 MB view bound."""

    RUN_PADDING = 40_000      # bytes of Run detail, about the live average
    TUI_BOUND = 16 * 1024 * 1024

    def document(self, jobs, attempts):
        from types import SimpleNamespace
        from baton_v12.job_manager import work_views
        runs, works, outputs = [], [], []
        for n in range(jobs):
            run_id = 'run-%04d' % n
            stages = [dict(stage_id='%s/s%d' % (run_id, m), kind='implementation', state='completed',
                           attempt_id='att-%04d-%d' % (n, m), episode=1, detail='x' * (self.RUN_PADDING // attempts))
                      for m in range(attempts)]
            runs.append(dict(job_id=run_id, stages=stages, project_binding=dict(state='unassigned', project_id=None)))
            outputs.extend(dict(runtime_attempt_id=stage['attempt_id'], output='sealed') for stage in stages)
            entry = dict(job_id=run_id, disposition='selected', receipt={})
            works.append(dict(work_id='W%04d' % n, status='open', outcome=None, project_binding=dict(state='unassigned', project_id=None),
                              run_history=dict(selected_job_id=run_id, acting_job_id=run_id, satisfying_job_id=None,
                                               done_receipt=None, history=[entry])))
        document = dict(jobs=runs, works=works, observed_at='2026-12-14T00:00:00.000Z')
        store = SimpleNamespace(_connection=Records({'operations': []}))
        control = SimpleNamespace(_connection=Records({'attempts': outputs}))
        ending = lambda store, stage_id, episode: dict(intent=dict(attempt_id=stage_id, padding='e' * 1000))
        with mock.patch('baton_v12.job_manager.ending.ending_of', ending):
            projected = work_views.job_projection(document, store, None, control)
        return dict(document, **projected)

    @staticmethod
    def size(value):
        return len(json.dumps(value, default=str))

    def test_a_row_carries_only_its_own_recovery_facts_and_run_references(self):
        document = self.document(5, 3)
        for row, run in zip(document['job_rows'], document['jobs']):
            own = {stage['attempt_id'] for stage in run['stages']}
            self.assertEqual(set(row['recovery_endings']), own)
            self.assertEqual(set(row['recovery_outputs']), own)
            self.assertEqual(row['acting_run']['reference'], 'jobs')
            self.assertNotIn('detail', json.dumps(row['acting_run']) + json.dumps(row['runs']))
            from baton_v12.job_manager import work_views
            self.assertIs(work_views.run_document(document, row['acting_run']), run)
            from tools import job_observation
            self.assertIs(job_observation.referenced_run(document, row['acting_run']), run)
        # The shared view resolves the reference: completed stages read ALL PHASES COMPLETE (07F: the TUI's
        # word), not UNKNOWN.
        from tools import job_observation
        self.assertEqual({row['run_word'] for row in job_observation.project_jobs(document)['job_rows']}, {job_observation.ALL_PHASES_COMPLETE})

    def test_rows_grow_linearly_with_their_own_jobs_and_stay_under_the_tui_bound(self):
        small = self.size(self.document(20, 4)['job_rows'])
        large = self.size(self.document(40, 4)['job_rows'])
        self.assertLess(large, 2.2 * small)
        # Rows are a small fraction of the Runs they reference.
        live = self.document(150, 6)
        rows, runs = self.size(live['job_rows']), self.size(live['jobs'])
        self.assertLess(rows, runs / 4)
        # Live scale (150 Jobs, about 6 MB of Runs): the whole document is the
        # Runs once plus small rows, well under the TUI's bound.
        self.assertLess(self.size(live), 1.6 * runs)
        self.assertLess(self.size(live), 0.75 * self.TUI_BOUND)

    def live_scale(self, live, archived):
        """046: `live` open Jobs at the live median Run size (40 kB) with five
        700 kB outliers, as the live instance has, plus `archived` archived
        Jobs whose Runs, Works and Job rows carry their archive decision."""
        from baton_v12.job_manager import documents
        document = self.document(live + archived, 6)
        for run in document['jobs'][:5]:
            for stage in run['stages']:
                stage['detail'] = 'x' * 120_000
        archives = {}
        for n, (run, work) in enumerate(zip(document['jobs'], document['works'])):
            done = n >= live
            run['archived'] = work['archived'] = done
            if done:
                archives[work['work_id']] = run['archive_receipt'] = work['archive_receipt'] = dict(work_id=work['work_id'], archived=True)
        for row in document['job_rows']:
            row['archived'] = False         # the projection's Job rows do not carry the decision
        from baton_v12.job_manager import project_views
        from baton_v12.job_manager import work_views
        for one in document['jobs'] + document['works']:
            one['project_binding'] = dict(schema=project_views.SCHEMA, state='unassigned', project_id=None)
        for work in document['works']:
            work['authority_uuid'] = 'authority'
        return dict(document, schema=documents.STATUS_SCHEMA, incarnation='test', canonical=True, work_archives=archives,
                    work_read=dict(schema=work_views.SCHEMA, state='available', observed_at=document['observed_at']))

    def test_archived_jobs_are_published_beside_the_live_document_and_do_not_count_toward_the_tui_bound(self):
        document = self.live_scale(150, 300)
        whole = job_archive.compact(document)
        self.assertGreater(len(whole), self.TUI_BOUND)          # what one document would have been
        live, archived = job_archive.split(document)
        self.assertEqual(len(live['jobs']), 150)
        self.assertEqual((len(archived['jobs']), len(archived['works']), len(archived['job_rows'])), (300, 300, 300))
        self.assertFalse(any(job['archived'] for job in live['jobs']))
        # 150 live Jobs with realistic stage history stay well within the bound,
        # however many archived Jobs accumulate beside them.
        self.assertLess(len(job_archive.compact(live)), 0.75 * self.TUI_BOUND)
        more, _ = job_archive.split(self.live_scale(150, 600))
        self.assertLess(abs(len(job_archive.compact(more)) - len(job_archive.compact(live))), 64 * 1024)
        # Nothing is lost: merging gives the original document back, in order.
        self.assertEqual(job_archive.merge(json.loads(job_archive.compact(live)), json.loads(job_archive.compact(archived))), document)

    def test_the_published_pair_is_compact_and_every_file_reader_merges_it(self):
        import os
        import tempfile
        from pathlib import Path
        from tools import job_tui, worker_visibility
        document = self.live_scale(20, 30)
        with tempfile.TemporaryDirectory() as root:
            place = Path(root) / 'status.json'
            job_archive.publish(place, document)
            published = place.read_bytes()
            self.assertNotIn(b'\n ', published)
            self.assertNotIn(b'": ', published)
            beside = job_archive.archive_path(place)
            self.assertTrue(beside.exists())
            self.assertEqual(len(json.loads(published)['jobs']), 20)
            mark = beside.stat().st_mtime_ns
            job_archive.publish(place, document)       # an unchanged archive is not rewritten
            self.assertEqual(beside.stat().st_mtime_ns, mark)
            ids = [job['job_id'] for job in document['jobs']]
            for source in (job_tui.source_from(place), job_viewer._source_from(place)):
                held = job_viewer.read_snapshot(source(), received_at=0).document
                self.assertEqual([job['job_id'] for job in held['jobs']], ids)
                self.assertEqual(held, document)
            visible = job_archive.select(job_viewer.read_snapshot(job_tui.source_from(place)(), received_at=0).document, 'visible')
            self.assertEqual(len(visible['jobs']), 20)
            self.assertEqual(len(job_archive.select(held, 'archived')['jobs']), 30)
            self.assertEqual(stack.snapshot(root, now=0)['document'], document)
            raw = worker_visibility.read_status(place)
            self.assertEqual(len(worker_visibility._document(raw)['jobs']), 50)
            # A live document paired with another archive refuses rather than
            # showing an unknown subset; the next publication pairs them again.
            job_archive._archive_cache.clear()
            beside.write_bytes(job_archive.compact(dict(json.loads(beside.read_bytes()), jobs=[])))
            with self.assertRaises(job_viewer.ViewerRefusal):
                job_viewer.read_snapshot(job_tui.source_from(place)(), received_at=0)
            self.assertEqual(stack.snapshot(root, now=0)['state'], 'unreadable')
            # Nothing archived: the archive file goes, and the document is the whole one.
            restored = dict(document, jobs=[dict(job, archived=False) for job in document['jobs']],
                            works=[dict(work, archived=False) for work in document['works']], work_archives={})
            job_archive.publish(place, restored)
            self.assertFalse(beside.exists())
            self.assertEqual(json.loads(place.read_bytes()), restored)
            self.assertFalse(os.path.exists(str(place) + '.tmp'))
