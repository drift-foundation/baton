"""A detached control-store read for one status operation's selected attempts."""
import json
import os

from ..records import Records
from .. import run_scope


def load(store, jobs, *, all_records=False):
    if isinstance(store._connection, Records):
        return store
    # Several composed readers can hold distinct handles for the same store.
    # Share rows within this Job operation, retaining each handle's capability
    # metadata and never retaining a snapshot across refreshes.
    cache = getattr(jobs, '_status_controls', None)
    if cache is None:
        cache = jobs._status_controls = {}
    key = (os.path.realpath(store.database), all_records)
    if key in cache:
        return _detached(store, cache[key])
    # 07F (R2): ONE LOADER for the whole read and a scoped one (`job status J`): every table, filtered by
    # Run identity when scoped (`run_scope`). What names no Run -- the workspace group's configuration act,
    # provider-context profiles and deliveries, every deployment-wide record -- always comes along.
    from .schema import TABLES
    with store.snapshot():
        connection = store._connection
        scope = None if all_records else _scope(connection, jobs)
        tables = {table: [dict(row) for row in connection.execute(
            'SELECT rowid AS rowid, * FROM ' + table + clause + ' ORDER BY rowid', operands)]
            for table in TABLES for clause, operands in [run_scope.where(connection, table, scope)]}
    cache[key] = Records(tables)
    return _detached(store, cache[key])


def _scope(connection, jobs):
    """`(selected, others)` over this store. Selected: the scoped Job snapshot's Runs with their attempts,
    Works and review lines, and every identity those rows name. Others: only what the Job store proves is
    another Run's -- its Runs, stages, attempts and offers, its Works and their review lines. A record known
    by no Run (a preparation worker's attempt, a deployment act) names no other Run and comes along."""
    held = jobs._connection.tables
    chosen, foreign, works_of_others = getattr(jobs, '_status_scope', None) or (set(), set(), set())
    attempts = {row['attempt_id'] for row in held['episodes']}
    works = {row['work_id'] for row in held['stages']}
    selected = set(chosen) | attempts | works | {row['job_id'] for row in held['jobs']} | {row['stage_id'] for row in held['stages']}
    any_of = '(SELECT value FROM json_each(?))'
    lines = run_scope.identities(connection, ('SELECT line_id FROM review_lines WHERE work_id IN ' + any_of,), json.dumps(sorted(works)))
    attempts |= run_scope.identities(connection, ('SELECT runtime_attempt_id FROM line_writers WHERE line_id IN ' + any_of,
                                                  'SELECT runtime_attempt_id FROM review_attachments WHERE line_id IN ' + any_of), json.dumps(sorted(lines)))
    selected |= lines | attempts
    for table, column, values in (('review_lines', 'line_id', lines), ('line_writers', 'line_id', lines), ('line_checkpoints', 'line_id', lines),
                                  ('review_attachments', 'line_id', lines), ('checkpoint_verdicts', 'line_id', lines),
                                  ('offers', 'runtime_attempt_id', attempts), ('attempts', 'runtime_attempt_id', attempts)):
        for row in connection.execute('SELECT * FROM ' + table + ' WHERE ' + column + ' IN ' + any_of, (json.dumps(sorted(values)),)):
            selected.update(value for name, value in dict(row).items() if name.endswith('_id') and isinstance(value, str))
    others = set(foreign) | set(works_of_others)
    others |= run_scope.identities(connection, ('SELECT line_id FROM review_lines WHERE work_id IN ' + any_of,), json.dumps(sorted(others - selected)))
    return selected, others - selected


def _detached(store, records):
    return type(store)(records, incarnation=store.incarnation, clock=store._clock,
                       readonly=True, database=store.database)
