import json
import os
from pathlib import Path
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, main_thread
from baton_v12.job_manager.store import job_signature
from tests.job_manager import test_native_handoffs as fixture

case = fixture.HandoffCase()
try:
    case.setUp()
    actor = dict(authority_uuid=case.AUTHORITY, participant=fixture.OWNER, principal=case.authority.principal_of(fixture.OWNER), uid=os.getuid())
    def ruling(key, text, *targets):
        return main_thread.ruling(case.jobs, case.authority, "job-a", text, actor=actor, operation_id=key, supersedes=targets)
    a = ruling("first", "A")["message_id"]
    op = "review-probe:job-a:0"
    kind = "review-probe"
    sig = job_signature(kind, {"bound": a})
    original = case.jobs.transact(op, kind, sig, lambda connection: {"bound": a, "serial": 1})
    b = ruling("next", "B", a)["message_id"]
    restored = ruling("restored", "A", b)["message_id"]
    case.jobs.close()
    case.jobs = JobStore.open(str(Path(case.root) / "handoff-jobs.sqlite3"), authority_uuid=case.AUTHORITY, incarnation="restart", clock=case.clock)
    case.addCleanup(case.jobs.close)
    def unexpected(connection):
        raise AssertionError("historical replay ran the action")
    assert case.jobs.transact(op, kind, sig, unexpected) == original
    try:
        case.jobs.transact(op, kind, job_signature(kind, {"bound": restored}), unexpected)
    except ContractRefusal as exc:
        assert exc.code == "operation-collision" and op in str(exc)
    else:
        raise AssertionError("conflicting reuse accepted")
    records = main_thread.read(case.jobs, case.authority, "job-a")["rulings"]
    assert [row["status"] for row in records] == ["superseded", "superseded", "active"]
    edges = [(row["message_id"], row["supersedes"]) for row in records]
    assert edges == [(a, []), (b, [a]), (restored, [b])]
    print(json.dumps({"journal_replay": original, "collision": "operation-collision", "replacement_edges": edges, "latest_approval_bound": [a], "direct_target_at_restore": [b]}))
finally:
    case.doCleanups()
