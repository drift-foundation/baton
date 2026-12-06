"""K probe (c26): an owner-marked DONE MANUAL Job (manual_jobs row, not closed)
archives and restores, keeps its receipt, and an open MANUAL Job still refuses."""
from uuid import uuid4
from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.worker_manager import ControlStore
from baton_v12.job_manager import JobStore, manual, successful_done
from tools import instance
from tools.manual_job import _owner_actor
from tests.tools.test_terminal_job_archive import TerminalJobArchive, NOW


class ManualOwnerMarked(TerminalJobArchive):
    def test_manual_owner_marked_done_archives(self):
        done_job, open_job = str(uuid4()), str(uuid4())
        selector = self.selector
        actor = _owner_actor(instance.read(selector), selector)
        with JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="k", clock=lambda: NOW) as store:
            for job in (done_job, open_job):
                manual.create(store, job, dict(scope=["v12"], wall_seconds=100))
            with Authority.open(self.owned["authority_store"]) as authority, \
                    ControlStore.open(self.owned["control_store"], incarnation="k", clock=lambda: NOW) as control:
                done = successful_done.mark(store, authority, control, done_job, operation_id=str(uuid4()), reason="owner confirms", actor=actor)
        print("mark outcome:", done["outcome"], "work_id:", done["work_id"])
        row = next(j for j in self.read()["jobs"] if j["job_id"] == done_job)
        print("manual row: lifecycle", row["lifecycle"], "mode", row.get("mode"), "successful_done kind/outcome:", (row["successful_done"] or {}).get("outcome"))
        self.assertEqual(row["lifecycle"], "open")
        with self.assertRaises(ContractRefusal) as refused:
            self.command("archive-job", open_job, "open-manual")
        print("open MANUAL refusal:", refused.exception)
        receipt = self.command("archive-job", done_job, "archive-manual-done")
        self.assertTrue(receipt["archived"])
        self.assertEqual(receipt, self.command("archive-job", done_job, "archive-manual-done"))
        self.assertFalse(self.command("restore-job", done_job, "restore-manual-done")["archived"])
        with JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="k2", clock=lambda: NOW) as store:
            self.assertEqual(successful_done.owner_receipt(store._connection, done_job), done)
        print("MANUAL owner-marked: archived, replayed, restored; receipt unchanged")
