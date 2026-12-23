"""Set-based loading of Job-owned status records, before any external reads."""
from copy import copy
import json
import sqlite3

from ..contracts import ContractRefusal
from ..records import Records
from .. import run_scope

# Only records used by the status owners. The active pool is instance metadata;
# historical generations are needed to prove allocations against their profile.
TABLES = ('meta', 'operations', 'submissions', 'jobs', 'job_execution_limits',
          'stages', 'episodes', 'receipts', 'deferrals', 'fresh_attempts',
          'template_jobs', 'pool_generations', 'pool_workers', 'stage_allocations',
          'manual_jobs', 'manual_phases', 'design_continuations', 'role_assignments', 'creation_requests', 'integration_capacity_roots', 'integration_capacity_members',
          'assignment_history')


def load(store, job_ids=None, holders=()):
    """The status read's Job-owned records; scoped to the Runs JOB_IDS when given. 095: HOLDERS are Runs loaded
    beside them and never rendered -- each the Run whose attempt holds the worker a rendered Run's ready phase waits
    for (`projection.unloaded_holders`), so a scoped read observes that attempt canonically."""
    if isinstance(store._connection, Records):
        return store
    tables = {}
    errors = {}
    with store.read_snapshot():
        connection = store._connection
        # 07F (R2): ONE LOADER. The scoped read (`job status J`) loads every table exactly as the whole read
        # does, filtered by Run identity (`run_scope`): what names another Run and none of these is left out,
        # what names no Run (worker locks, account pauses, admission and execution controls) comes along.
        scope = rendered = None
        if job_ids is not None:
            rendered = set(job_ids)
            scope = _scope(connection, rendered | set(holders))
        for table in TABLES:
            tables[table] = _table(connection, table, errors, *run_scope.where(connection, table, scope and scope[:2]))
        # Capacity is instance-wide even when the requested Job view is scoped.
        # 095: with the Run, phase and reservation instant of each, so a Job waiting for its bound worker names
        # what that worker runs, also in a read scoped to another Run.
        tables["capacity_allocations"] = [dict(row) for row in connection.execute(
            "SELECT allocation.assignment_id, allocation.worker_id, allocation.canonical_principal, allocation.allocation_state, allocation.stage_id, "
            "allocation.reserved_at, stage.job_id, stage.kind, stage.work_id FROM stage_allocations allocation "
            "LEFT JOIN stages stage ON stage.stage_id = allocation.stage_id "
            "WHERE allocation.allocation_state IN ('reserved', 'recovery-required')")]
        # 05J: and so are the worker temp-space reservations and failures: the
        # ledger's ACTUAL rows, read here from the real store.
        from . import temp_space_ledger
        try:
            tables.update(temp_space_ledger.snapshot(connection))
        except (ContractRefusal, sqlite3.DatabaseError) as failed:  # reported by the reader of the table
            errors[temp_space_ledger.SNAPSHOT_LIVE] = errors[temp_space_ledger.SNAPSHOT_FAILED] = failed
            errors[temp_space_ledger.SNAPSHOT_ENFORCED] = errors[temp_space_ledger.SNAPSHOT_UNSTARTED] = errors[temp_space_ledger.SNAPSHOT_VERIFIER] = failed
    result = copy(store)
    result._connection = Records(tables, errors=errors)
    # IDLE-LEAK: `copy` also copied the live store's retained projection
    # snapshot (02T), whose detached store held the one before it: every cache
    # miss chained another whole-store snapshot, an unbounded heap. A detached
    # copy carries no cache of the store it was read from.
    from .projection_cache import _JOURNAL, _SNAPSHOT
    result.__dict__.pop(_SNAPSHOT, None)
    result.__dict__.pop(_JOURNAL, None)  # 047: the live store's journal memo is not the snapshot's
    result._status_all_jobs = job_ids is None
    result._status_scope = scope
    result._status_selected_jobs = None if job_ids is None else rendered
    return result


def _scope(connection, rendered):
    """`(selected, others, other works)`: the identities of these Runs and of their related closure
    (dependency states, MANUAL phases, recovery ancestry, replacement lineage both ways), those of every other Run of this store, and the
    other Runs' Works (which the control store's records name)."""
    from .run_replacement import BIND, RESERVE
    selected = {row[0] for row in connection.execute(
        "WITH RECURSIVE related(job_id) AS ("
        "SELECT value FROM json_each(?) "
        "UNION SELECT phase.execution_job_id FROM manual_phases phase JOIN related ON phase.job_id = related.job_id "
        "UNION SELECT phase.job_id FROM manual_phases phase JOIN related ON phase.execution_job_id = related.job_id "
        "UNION SELECT json_extract(dependency.value, '$.job_id') FROM stages stage JOIN related ON stage.job_id = related.job_id, json_each(stage.depends_on) dependency "
        "UNION SELECT fresh.prior_job_id FROM fresh_attempts fresh JOIN related ON fresh.job_id = related.job_id "
        "UNION SELECT json_extract(op.result, '$.prior_job_id') FROM operations op JOIN related ON json_extract(op.result, '$.job_id') = related.job_id WHERE op.state = 'committed' AND json_extract(op.result, '$.prior_job_id') IS NOT NULL "
        "UNION SELECT json_extract(op.result, '$.predecessor') FROM operations op JOIN related ON json_extract(op.result, '$.job_id') = related.job_id WHERE op.state = 'committed' AND op.kind = ? "
        # J142: and a replaced Run's reserved successor, whose replacement records name the replaced Run only as
        # `predecessor` -- no ownership field (07Q) -- so the replaced Run's status still reads its replacement.
        "UNION SELECT json_extract(op.result, '$.job_id') FROM operations op JOIN related ON json_extract(op.result, '$.predecessor') = related.job_id WHERE op.state = 'committed' AND op.kind = ?"
        ") SELECT job_id FROM related", (json.dumps(sorted(rendered)), BIND, RESERVE))}
    wanted = json.dumps(sorted(selected))
    stages = "(SELECT stage_id FROM stages WHERE job_id IN (SELECT value FROM json_each(?)))"
    selected |= run_scope.identities(connection, (
        "SELECT stage_id FROM " + stages,
        "SELECT attempt_id FROM episodes WHERE stage_id IN " + stages, "SELECT offer_id FROM episodes WHERE stage_id IN " + stages), wanted)
    # A submission names every Job submitted with it, so it is no Run's identity.
    every = run_scope.identities(connection, ("SELECT job_id FROM jobs", "SELECT stage_id FROM stages",
                                              "SELECT attempt_id FROM episodes", "SELECT offer_id FROM episodes"))
    # The Works of the other Runs, for the control store's filter only (several Runs share a Work).
    works = run_scope.identities(connection, ("SELECT work_id FROM stages WHERE job_id NOT IN (SELECT value FROM json_each(?))",), wanted)
    return selected, every - selected, works


def _table(connection, table, errors, where='', operands=()):
    try:
        return [dict(row) for row in connection.execute(
            'SELECT rowid AS rowid, * FROM ' + table + where + ' ORDER BY rowid', operands)]
    except sqlite3.DatabaseError as failure:
        # Deferrals are an evidence surface, not execution state. Preserve
        # their read failure for the existing projection owner to report;
        # never turn missing evidence into an empty successful result.
        if table != 'deferrals':
            raise
        errors[table] = failure
        return []
