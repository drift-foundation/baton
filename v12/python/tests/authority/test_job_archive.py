"""S7 Authority serialization, with two real callers and disposable SQLite stores.

Resource-owner coverage is in test_terminal_job_archive. These tests exercise
trusted composition's exact Authority cut without inventing resource receipts.
"""
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from baton_v12.authority import Authority, Refusal, job_archive, run_selection
from tests.authority.test_run_selection import setup_authority, reserve


class JobArchive(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name, 'authority.db')
        self.authority, self.owner, self.capture = setup_authority(self.path)
        self.addCleanup(self.authority.dispose)
        self.work = self.capture['work_id']
        self.authority.grant_capability('baton.slaw', 'close', scope=self.authority.project_work(self.work)['scope'])

    def close(self, authority=None):
        return (authority or self.authority).session('baton.slaw').close(dict(work_id=self.work, operation_id='close', outcome='non-satisfying', rationale='Ended'))

    def expected(self, authority=None):
        a = authority or self.authority
        return dict(work=a.project_work(self.work), selection=a.job_runs(self.work), archive=a.job_archive(self.work))

    def record(self, operation='archive', archived=True, expected=None, authority=None, runs=()):
        a = authority or self.authority
        return job_archive.record(a._core, self.owner, work=self.work, archived=archived, operation_id=operation,
                                  expected=expected or self.expected(a), runs=runs)

    def test_authentication_boolean_and_foreign_job_refuse(self):
        for owner in ('baton.slaw', {}, replace(self.owner, authority_uuid=uuid4().hex)):
            with self.subTest(owner=owner), self.assertRaises(Refusal):
                job_archive.intent(self.authority._core, owner, self.work, True, 'archive')
        with self.assertRaises(Refusal):
            job_archive.intent(self.authority._core, self.owner, self.work, 1, 'archive')
        with self.assertRaises(Refusal):
            job_archive.intent(self.authority._core, self.owner, 'ffffffff-W999', True, 'archive')
        self.assertIsNone(self.authority.operation_record('archive'))

    def test_replay_restart_detached_reads_restore_and_original_receipts(self):
        from baton_v12.authority.read_snapshot import load
        closed = self.close()
        before = self.authority.project_work(self.work)
        archived = self.record()
        restored = self.record('restore', False)
        with Authority.open(str(self.path)) as other:
            self.assertEqual(archived, self.record(authority=other))
            self.assertEqual(restored, self.record('restore', False, authority=other))
            self.assertEqual(restored, load(other).job_archive(self.work))
            self.assertEqual(closed, other.operation_result('close'))
            self.assertEqual(before, other.project_work(self.work))
            with self.assertRaisesRegex(Refusal, 'different operands'):
                self.record('archive', False, authority=other)
        self.assertEqual(len(job_archive.history(self.authority._core, self.work)), 2)

    def race(self, first, second):
        barrier = threading.Barrier(2)
        def caller(action):
            with Authority.open(str(self.path)) as authority:
                expected = self.expected(authority)
                barrier.wait(timeout=10)
                try:
                    return ('won', action(authority, expected))
                except Refusal as failure:
                    return ('refused', str(failure))
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(caller, action) for action in (first, second)]
            return [future.result(timeout=20) for future in futures]

    def test_two_archive_callers_compare_the_same_revision_one_wins(self):
        self.close()
        results = self.race(lambda a, e: self.record('one', expected=e, authority=a),
                            lambda a, e: self.record('two', expected=e, authority=a))
        self.assertEqual(sorted(row[0] for row in results), ['refused', 'won'])
        self.assertEqual(len(job_archive.history(self.authority._core, self.work)), 1)

    def test_two_exact_callers_receive_one_original_receipt(self):
        self.close()
        results = self.race(lambda a, e: self.record(expected=e, authority=a),
                            lambda a, e: self.record(expected=e, authority=a))
        self.assertEqual([row[0] for row in results], ['won', 'won'])
        self.assertEqual(results[0][1], results[1][1])
        self.assertEqual(len(job_archive.history(self.authority._core, self.work)), 1)

    def test_close_races_archive_at_the_open_cut_only_close_wins(self):
        results = self.race(lambda a, e: self.close(a), lambda a, e: self.record(expected=e, authority=a))
        self.assertEqual([row[0] for row in results], ['won', 'refused'])
        self.assertIsNone(self.authority.job_archive(self.work))
        self.assertTrue(self.record('after-close')['archived'])

    def test_replacement_races_archive_only_replacement_wins(self):
        first, _ = reserve(self.authority, self.owner, self.capture)
        self.authority.activate_work_job(self.owner, first)
        from baton_v12.authority.catalog import _owner
        reservation = dict(authority_uuid=self.authority.authority_uuid, actor=_owner(self.authority._core, self.owner),
            operation_id='replacement', work_id=self.work, predecessor=first['job_id'], expect_revision=1,
            instance_id='/instance', job_id=str(uuid4()), source=dict(project_uuid=first['project_uuid'], source='/source'),
            resolution=dict(task=dict(statement='Keep acceptance unchanged')))
        results = self.race(lambda a, e: run_selection.replace(a._core, self.owner, reservation),
                            lambda a, e: self.record(expected=e, authority=a, runs=[first['job_id']]))
        self.assertEqual([row[0] for row in results], ['won', 'refused'])
        self.close()
        with self.assertRaisesRegex(Refusal, 'withdraw-replacement'):
            self.record('pending', runs=[first['job_id'], reservation['job_id']])

    def test_all_ended_multi_run_requires_complete_selection_evidence(self):
        first, _ = reserve(self.authority, self.owner, self.capture)
        self.authority.activate_work_job(self.owner, first)
        # Explicit history fixture: a recovered second Run, no pending election.
        # Ended evidence itself is checked by the composed manager tests.
        successor = str(uuid4())
        db = self.authority._core._store._db
        with _transaction(self.authority):
            db.execute('INSERT INTO work_run_history SELECT work_id,2,?,job_id,?,operands_digest,receipt_store,receipt,? FROM work_run_history', (successor, 'recovered', 'recovery-admitted'))
            db.execute('UPDATE work_run_state SET revision=2,selected_job_id=?,acting_job_id=?', (successor, successor))
        self.close()
        with self.assertRaisesRegex(Refusal, 'Run evidence is missing'):
            self.record(runs=[successor])
        receipt = self.record('complete', runs=[first['job_id'], successor])
        self.assertEqual(receipt['runs'], sorted([first['job_id'], successor]))


# Fixture transaction only, no product operation or runtime evidence fabricated.
@contextmanager
def _transaction(authority):
    connection = authority._core._store._db
    connection.execute('BEGIN IMMEDIATE')
    try:
        yield
        connection.execute('COMMIT')
    except BaseException:
        connection.execute('ROLLBACK')
        raise
