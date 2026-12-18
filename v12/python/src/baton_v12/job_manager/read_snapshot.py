"""Set-based loading of Job-owned status records, before any external reads."""
from copy import copy
import json
import sqlite3

from ..contracts import ContractRefusal
from ..records import Records

# Only records used by the status owners. The active pool is instance metadata;
# historical generations are needed to prove allocations against their profile.
TABLES = ('meta', 'operations', 'submissions', 'jobs', 'job_execution_limits',
          'stages', 'episodes', 'receipts', 'deferrals', 'fresh_attempts',
          'template_jobs', 'pool_generations', 'pool_workers', 'stage_allocations',
          'manual_jobs', 'manual_phases', 'design_continuations', 'role_assignments', 'creation_requests', 'integration_capacity_roots', 'integration_capacity_members',
          'assignment_history')


def load(store, job_ids=None):
    if isinstance(store._connection, Records):
        return store
    tables = {}
    errors = {}
    with store.read_snapshot():
        connection = store._connection
        if job_ids is None:
            for table in TABLES:
                tables[table] = _table(connection, table, errors)
        else:
            # The related closure includes dependency states, MANUAL phases
            # and recovery ancestry. It never includes unrelated Jobs.
            from .run_replacement import BIND
            rendered = set(job_ids)
            selected = {row[0] for row in connection.execute(
                "WITH RECURSIVE related(job_id) AS ("
                "SELECT value FROM json_each(?) "
                "UNION SELECT phase.execution_job_id FROM manual_phases phase JOIN related ON phase.job_id = related.job_id "
                "UNION SELECT phase.job_id FROM manual_phases phase JOIN related ON phase.execution_job_id = related.job_id "
                "UNION SELECT json_extract(dependency.value, '$.job_id') FROM stages stage JOIN related ON stage.job_id = related.job_id, json_each(stage.depends_on) dependency "
                "UNION SELECT fresh.prior_job_id FROM fresh_attempts fresh JOIN related ON fresh.job_id = related.job_id "
                "UNION SELECT json_extract(op.result, '$.prior_job_id') FROM operations op JOIN related ON json_extract(op.result, '$.job_id') = related.job_id WHERE op.state = 'committed' AND json_extract(op.result, '$.prior_job_id') IS NOT NULL "
                "UNION SELECT json_extract(op.result, '$.predecessor') FROM operations op JOIN related ON json_extract(op.result, '$.job_id') = related.job_id WHERE op.state = 'committed' AND op.kind = ?"
                ") SELECT job_id FROM related", (json.dumps(sorted(rendered)), BIND))}
            wanted = json.dumps(sorted(selected))
            for table in ('jobs', 'manual_jobs', 'manual_phases', 'stages', 'job_execution_limits', 'template_jobs', 'design_continuations', 'role_assignments', 'assignment_history'):
                tables[table] = [dict(row) for row in connection.execute(
                    'SELECT rowid AS rowid, * FROM ' + table + ' WHERE job_id IN (SELECT value FROM json_each(?)) ORDER BY rowid', (wanted,))]
            tables['fresh_attempts'] = [dict(row) for row in connection.execute('SELECT rowid AS rowid, * FROM fresh_attempts WHERE job_id IN (SELECT value FROM json_each(?)) OR prior_job_id IN (SELECT value FROM json_each(?)) ORDER BY rowid', (wanted, wanted))]
            stages = json.dumps([row['stage_id'] for row in tables['stages']])
            for table in ('episodes', 'receipts', 'deferrals', 'stage_allocations', 'integration_capacity_roots'):
                tables[table] = _table(connection, table, errors, ' WHERE stage_id IN (SELECT value FROM json_each(?))', (stages,))
            roots = json.dumps([row['orchestration_id'] for row in tables['integration_capacity_roots']])
            tables['integration_capacity_members'] = [dict(row) for row in connection.execute('SELECT rowid AS rowid, * FROM integration_capacity_members WHERE orchestration_id IN (SELECT value FROM json_each(?)) ORDER BY rowid', (roots,))]
            tables['creation_requests'] = []
            submissions = {row['submission_id'] for row in tables['jobs']}
            tables['submissions'] = [dict(row) for row in connection.execute(
                'SELECT rowid AS rowid, * FROM submissions WHERE submission_id IN (SELECT value FROM json_each(?)) ORDER BY rowid', (json.dumps(sorted(submissions)),))]
            identities = selected | submissions | {row['stage_id'] for row in tables['stages']}
            identities.update(row['attempt_id'] for row in tables['episodes'])
            identities.update(row['offer_id'] for row in tables['episodes'])
            # Journals bind their subject in the signed operands or result.
            # Filtering at the store boundary also retains refused operations.
            keys = json.dumps(sorted(identities))
            # 02Y: worker locks are instance-wide admission facts, read whole. 05U: so are account
            # pauses with their frozen identities, and what decides who could take a stage now:
            # worker closures, the admission drain and the execution stop.
            tables['operations'] = [dict(row) for row in connection.execute(
                "SELECT rowid AS rowid, * FROM operations WHERE kind IN ('worker.lock-control', 'account.pause-control', 'account.pause-identities', 'worker.assignment-control', 'instance.admission-control', 'instance.execution-control') OR EXISTS (SELECT 1 FROM json_tree(signature) WHERE atom IN (SELECT value FROM json_each(?))) OR EXISTS (SELECT 1 FROM json_tree(result) WHERE atom IN (SELECT value FROM json_each(?))) ORDER BY rowid", (keys, keys))]
            for table in ('meta', 'pool_generations', 'pool_workers'):
                tables[table] = [dict(row) for row in connection.execute('SELECT rowid AS rowid, * FROM ' + table + ' ORDER BY rowid')]
        # Capacity is instance-wide even when the requested Job view is scoped.
        tables["capacity_allocations"] = [dict(row) for row in connection.execute(
            "SELECT worker_id, canonical_principal, allocation_state FROM stage_allocations WHERE allocation_state IN ('reserved', 'recovery-required')")]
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
    result._status_selected_jobs = None if job_ids is None else rendered
    return result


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
