"""S1 selection reads against real disposable Authority stores; no dispatch."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from baton_v12.authority import Authority, Refusal
from baton_v12.authority.catalog import _Owner


def setup_authority(path):
    authority_uuid = uuid4().hex
    owner = _Owner(authority_uuid, 'baton.slaw', 'principal:slaw', 1000, ('/source',))
    authority = Authority.create(str(path), authority_uuid=authority_uuid)
    authority.add_route_handler('impl', 'baton.claude')
    team, project = str(uuid4()), str(uuid4())
    authority.register_team(owner, team, 'Team', operation_id='team')
    authority.register_project(owner, project, 'Project', team, '/source', operation_id='project')
    capture = authority.capture_work(owner, project_uuid=project, source='/source', display_name='One item',
                                     objective='Keep acceptance unchanged', operation_id=str(uuid4()))
    return authority, owner, capture


def reserve(authority, owner, capture, job_id=None):
    operands = dict(capture=capture, source='/source', job_id=job_id or str(uuid4()), request_digest='sha256:' + 'a' * 64,
                    route='impl', producers=['baton.claude'], instance_id='/instance')
    return authority.reserve_work_job(owner, **operands), operands


class RunSelection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name, 'authority.db')
        self.authority, self.owner, self.capture = setup_authority(self.path)
        self.addCleanup(self.authority.dispose)

    def test_parked_has_no_run_and_session_read_is_read_only(self):
        work = self.capture['work_id']
        expected = dict(work_id=work, revision=0, selected_job_id=None, acting_job_id=None,
                        satisfying_job_id=None, done_receipt=None, first_selection=None, history=[])
        self.assertEqual(self.authority.job_runs(work), expected)
        self.assertEqual(self.authority.session('baton.claude').job_runs(work), expected)
        with self.assertRaises(Refusal):
            self.authority.job_runs('0000000a-W999')

    def test_reserved_selected_is_separate_from_acting_and_first_replays(self):
        receipt, operands = reserve(self.authority, self.owner, self.capture)
        work, job = receipt['work_id'], receipt['job_id']
        before = self.authority.operation_record(receipt['operation_id'])
        selected = self.authority.job_runs(work)
        self.assertEqual(selected['selected_job_id'], job)
        self.assertIsNone(selected['acting_job_id'])
        self.assertEqual(selected['first_selection'], receipt)
        self.assertEqual(selected['history'][0]['receipt'], receipt)
        self.authority.activate_work_job(self.owner, receipt)
        self.assertEqual(self.authority.job_runs(work)['acting_job_id'], job)
        self.assertEqual(self.authority.reserve_work_job(self.owner, **operands), receipt)
        self.assertEqual(self.authority.operation_record(receipt['operation_id']), before)
        with self.assertRaises(Refusal):
            self.authority.reserve_work_job(self.owner, **dict(operands, job_id=str(uuid4())))
        with self.assertRaises(Refusal):
            self.authority.reserve_work_job(self.owner, **dict(operands, request_digest='changed'))
        self.authority.dispose()
        with Authority.open_readonly(str(self.path)) as reopened:
            self.assertEqual(reopened.job_runs(work)['first_selection'], receipt)
            self.assertEqual(reopened.work_selection(work)['selection'], receipt)

    def test_02I_activation_records_the_entry_the_conversion_derives(self):
        """01L S8: a live store and a converted one keep one history. Activation
        marks the first entry `activated`, which is what `original_entry` (the
        conversion's and the history-less read's derivation) makes of the same receipts."""
        from baton_v12.authority import run_selection
        receipt, _ = reserve(self.authority, self.owner, self.capture)
        work = receipt['work_id']
        self.assertEqual(self.authority.job_runs(work)['history'][0]['disposition'], 'reserved')
        activation = self.authority.activate_work_job(self.owner, receipt)
        live = self.authority.job_runs(work)['history']
        self.assertEqual([row['disposition'] for row in live], ['activated'])
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            derived = run_selection.original_entry(db, work)
            stored = dict(db.execute('SELECT * FROM work_run_history WHERE work_id=?', (work,)).fetchone())
        self.assertEqual(stored, derived)
        self.assertEqual(self.authority.activate_work_job(self.owner, receipt), activation)
        self.assertEqual(self.authority.job_runs(work)['history'], live)

    def test_original_start_replays_after_later_selection_without_reinterpretation(self):
        receipt, operands = reserve(self.authority, self.owner, self.capture)
        self.authority.activate_work_job(self.owner, receipt)
        # Synthetic later-slice fixture: S1 exposes no replacement mutation.
        successor = str(uuid4())
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO work_run_history SELECT work_id,2,?,job_id,?,operands_digest,receipt_store,receipt,? FROM work_run_history',
                       (successor, 'replacement-fixture', 'pending'))
            db.execute('UPDATE work_run_state SET revision=2,selected_job_id=?', (successor,))
        self.assertEqual(self.authority.reserve_work_job(self.owner, **operands), receipt)
        current = self.authority.job_runs(receipt['work_id'])
        self.assertEqual(current['selected_job_id'], successor)
        self.assertEqual(current['acting_job_id'], receipt['job_id'])
        self.assertEqual(current['first_selection'], receipt)
        self.assertEqual([r['revision'] for r in current['history']], [1, 2])
