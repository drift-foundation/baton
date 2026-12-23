"""S1 offline compatibility fixtures. Recovery journal fixtures are simulations,
not claims of live provider, execution or owner-approval coverage.

09I (2026-12-23): RETIRED WITH SCHEMA 19, as 09E retired `test_job_store_conversion`'s. The Authority convert
reads the Run store at the schema-18 shape this build's Run-store converter derives (`job_store_conversion._shapes`),
and Job 084L (DESIGN SCH-1c, owner 2026-12-21) moved this build's Job store to schema 20 with no converter from 19:
the upgrade is `job export` / `job load` (DEP-3a). So on this build the convert refuses at that format check before
any effect. The cases that converted a store, or refused past that check (ambiguous order, unknown acting evidence,
a pending recovery, a completed predecessor), pinned the in-place 9 -> 10 / 18 -> 19 behaviour and are removed.
What remains is what this build still runs: the old store's open refusal and the convert's refusal before any effect.
"""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4

from baton_v12.authority import Authority, Refusal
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

    def prepare(self):
        with closing(sqlite3.connect(self.jobs)) as db:
            db.execute('DROP TABLE run_lineage')
            db.execute("UPDATE meta SET value='18' WHERE key='schema_version'")
            db.commit()
        self.original = self.source.read_bytes()
        self.original_jobs = self.jobs.read_bytes()

    def test_convert_refuses_at_the_run_store_format_check_and_changes_nothing(self):
        """09I: this build carries no Run-store format the convert needs (084L, DEP-3a); it refuses with the move."""
        self.prepare()
        with self.assertRaises(preservation.ConversionRefusal) as raised:
            conversion.convert_copy(self.source, self.target, job_store=str(self.jobs))
        self.assertIn("wrong converter for this build", str(raised.exception))
        self.assertIn("by export, fresh install and load", str(raised.exception))
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.jobs.read_bytes(), self.original_jobs)
        self.assertFalse(self.target.exists())

    def test_old_store_open_refuses_without_migration(self):
        self.prepare()
        with self.assertRaises(Refusal):
            Authority.open(str(self.source))
        self.assertEqual(self.source.read_bytes(), self.original)
