"""S1 offline compatibility fixtures. Recovery journal fixtures are simulations,
not claims of live provider, execution or owner-approval coverage.
"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4

from baton_v12.authority import Authority, Refusal
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, job_signature
from tests.authority import test_run_selection as setup
from tests.job_manager import fixtures
from tools import authority_conversion as conversion, job_store_conversion as preservation


class HistoryConversion(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source, self.target, self.jobs = (self.root / name for name in ('authority.db', 'converted.db', 'jobs.db'))
        self.authority, self.owner, self.capture = setup.setup_authority(self.source)
        self.receipt, self.operands = setup.reserve(self.authority, self.owner, self.capture)
        self.authority.activate_work_job(self.owner, self.receipt)
        self.uuid = self.authority.authority_uuid
        self.work, self.job = self.receipt['work_id'], self.receipt['job_id']
        self.parked = self.authority.capture_work(self.owner, project_uuid=self.capture['project_uuid'], source='/source',
            display_name='No Run', objective='Not scheduled', operation_id=str(uuid4()))
        self.authority.dispose()
        with closing(sqlite3.connect(self.source)) as db:
            db.execute('DROP TABLE work_run_state')
            db.execute('DROP TABLE work_run_history')
            db.execute('DROP TABLE work_objective_revision')  # Job 015: schema 11 only
            db.execute('DROP TABLE work_progress')  # Job 05N: schema 12 only
            db.execute("UPDATE meta SET value='9' WHERE key='schema_version'")
            db.commit()
        with JobStore.open(str(self.jobs), authority_uuid=self.uuid, incarnation='fixture', clock=lambda: fixtures.NOW) as jobs:
            fixtures.admitted_submit(jobs, fixtures.submission(jobs=[fixtures.job(self.job, stages=[fixtures.stage(work_id=self.work)])]))
            self.journal(jobs, 'template_job.project-bind', 'binding-first', self.receipt)
        self.addCleanup(self.authority.dispose)

    @staticmethod
    def journal(jobs, kind, operation, value):
        return jobs.transact(operation, kind, job_signature(kind, value), lambda connection: value)

    def recovery(self, prior=None, *, ceased=True, pending=False, work=None):
        prior, job = prior or self.job, str(uuid4())
        work = work or self.work
        with JobStore.open(str(self.jobs), authority_uuid=self.uuid, incarnation='fixture', clock=lambda: fixtures.NOW) as jobs:
            fixtures.admitted_submit(jobs, fixtures.submission(submission_id='submission-' + job,
                jobs=[fixtures.job(job, stages=[fixtures.stage(work_id=work)])]))
            value = dict(job_id=job, prior_job_id=prior, work_id=work, submission_id='submission-' + job,
                         exclusion={'attempt-fixture': dict(ceased=ceased)}, state='admitted')
            self.journal(jobs, 'publication.admission-intent', 'intent-' + job, value)
            if not pending:
                self.journal(jobs, 'publication.admitted', 'admitted-' + job, value)
        return job

    def prepare(self):
        with closing(sqlite3.connect(self.jobs)) as db:
            db.execute('DROP TABLE run_lineage')
            db.execute("UPDATE meta SET value='18' WHERE key='schema_version'")
            db.commit()
        self.original = self.source.read_bytes()
        self.original_jobs = self.jobs.read_bytes()

    def convert(self):
        return conversion.convert_copy(self.source, self.target, job_store=str(self.jobs))

    def test_admission_conversion_chain_preserves_bound_history_and_receipts(self):
        from tools import admission_conversion
        self.prepare()
        with closing(sqlite3.connect(self.source)) as db:
            db.execute('DROP TABLE admission_permits')
            db.execute("UPDATE meta SET value='7' WHERE key='schema_version'")
            db.commit()
        original = self.source.read_bytes()
        intermediate = self.root / 'authority-9.db'
        result = admission_conversion.convert(self.source, intermediate, kind='authority')
        self.assertEqual((result['from_version'], result['to_version']), (7, 9))
        self.assertEqual(self.source.read_bytes(), original)
        before = intermediate.read_bytes()
        conversion.convert_copy(intermediate, self.target, job_store=str(self.jobs))
        self.assertEqual(intermediate.read_bytes(), before)
        self.assertEqual(self.jobs.read_bytes(), self.original_jobs)
        with closing(preservation._readonly(self.source)) as old, closing(preservation._readonly(self.target)) as new:
            old_rows, _ = preservation._contents(old)
            new_rows, _ = preservation._contents(new)
            self.assertEqual(old_rows, {key: value for key, value in new_rows.items()
                                      if key not in ('admission_permits', 'work_run_history', 'work_run_state')})
        # Job 015: the converted schema-10 store then takes upgrade-runtime's in-place step.
        Authority.upgrade_store_in_place(str(self.target), expected_authority_uuid=self.uuid)
        with Authority.open(str(self.target)) as authority:
            self.assertEqual(authority.reserve_work_job(self.owner, **self.operands), self.receipt)
            runs = authority.job_runs(self.work)
            self.assertEqual(runs['first_selection'], self.receipt)
            self.assertEqual(runs['selected_job_id'], self.job)
            self.assertEqual(runs['acting_job_id'], self.job)
            self.assertEqual(authority.job_runs(self.parked['work_id'])['history'], [])

    def test_parked_one_run_identity_receipt_signature_and_replay_survive(self):
        self.prepare()
        self.convert()
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.jobs.read_bytes(), self.original_jobs)
        with closing(preservation._readonly(self.source)) as old, closing(preservation._readonly(self.target)) as new:
            old_rows, _ = preservation._contents(old)
            new_rows, _ = preservation._contents(new)
            self.assertEqual(old_rows, {k:v for k,v in new_rows.items() if k not in ('work_run_history','work_run_state')})
            self.assertEqual(list(old.execute('SELECT work_id FROM work')), list(new.execute('SELECT work_id FROM work')))
        # Job 015: the converted schema-10 store then takes upgrade-runtime's in-place step.
        Authority.upgrade_store_in_place(str(self.target), expected_authority_uuid=self.uuid)
        with Authority.open(str(self.target)) as authority:
            self.assertEqual(authority.reserve_work_job(self.owner, **self.operands), self.receipt)
            history = authority.job_runs(self.work)
            self.assertEqual(history['selected_job_id'], self.job)
            self.assertEqual(history['acting_job_id'], self.job)
            self.assertEqual(history['first_selection'], self.receipt)
            self.assertEqual(authority.job_runs(self.parked['work_id'])['history'], [])

    def test_linked_recovery_order_and_original_first_are_preserved(self):
        second = self.recovery()
        third = self.recovery(second)
        self.prepare()
        self.convert()
        with Authority.open_readonly(str(self.target)) as authority:
            history = authority.job_runs(self.work)
            self.assertEqual([r['job_id'] for r in history['history']], [self.job, second, third])
            self.assertEqual(history['selected_job_id'], third)
            self.assertEqual(history['acting_job_id'], third)
            self.assertEqual(history['first_selection'], self.receipt)
            self.assertIsNone(history['satisfying_job_id'])

    def test_ambiguous_order_refuses_without_touching_sources(self):
        self.recovery()
        self.recovery()
        self.prepare()
        with self.assertRaisesRegex((Refusal, ContractRefusal), 'ambiguous'):
            self.convert()
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.jobs.read_bytes(), self.original_jobs)

    def test_unknown_acting_evidence_refuses(self):
        self.recovery(ceased=False)
        self.prepare()
        with self.assertRaisesRegex(ContractRefusal, 'acting ownership'):
            self.convert()
        self.assertFalse(self.target.exists())

    def test_pending_recovery_holds_conversion(self):
        self.recovery(pending=True)
        self.prepare()
        with self.assertRaisesRegex(ContractRefusal, 'pending recovery'):
            self.convert()
        self.assertFalse(self.target.exists())

    def test_old_store_open_refuses_without_migration(self):
        self.prepare()
        with self.assertRaises(Refusal):
            Authority.open(str(self.source))
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_satisfying_run_is_separate_and_receipt_is_exact(self):
        second = self.recovery()
        value = dict(job_id=second, work_id=self.work, outcome='success', reason='owner completion fixture')
        with JobStore.open(str(self.jobs), authority_uuid=self.uuid, incarnation='fixture', clock=lambda: fixtures.NOW) as jobs:
            self.journal(jobs, 'owner.mark-done', 'done', value)
        self.prepare()
        self.convert()
        with Authority.open_readonly(str(self.target)) as authority:
            history = authority.job_runs(self.work)
            self.assertEqual(history['satisfying_job_id'], second)
            self.assertEqual(history['done_receipt'], value)

    def test_completed_predecessor_cannot_be_reinterpreted_as_successor_done(self):
        self.recovery()
        with JobStore.open(str(self.jobs), authority_uuid=self.uuid, incarnation='fixture', clock=lambda: fixtures.NOW) as jobs:
            self.journal(jobs, 'owner.mark-done', 'done', dict(job_id=self.job, outcome='success'))
        self.prepare()
        with self.assertRaisesRegex(Refusal, 'completed predecessor'):
            self.convert()
