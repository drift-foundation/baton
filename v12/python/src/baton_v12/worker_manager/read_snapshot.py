"""A detached control-store read for one status operation's selected attempts."""
import json
import os

from ..records import Records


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
    if all_records:
        from .schema import TABLES
        with store.snapshot():
            tables = {table: [dict(row) for row in store._connection.execute('SELECT rowid AS rowid, * FROM ' + table + ' ORDER BY rowid')] for table in TABLES}
        cache[key] = Records(tables)
        return _detached(store, cache[key])
    tables = {}
    attempts = {row['attempt_id'] for row in jobs._connection.tables['episodes']}
    works = {row['work_id'] for row in jobs._connection.tables['stages']}
    with store.snapshot():
        connection = store._connection
        def selected(table, column, values):
            tables[table] = [dict(row) for row in connection.execute(
                'SELECT rowid AS rowid, * FROM ' + table + ' WHERE ' + column + ' IN (SELECT value FROM json_each(?)) ORDER BY rowid', (json.dumps(sorted(values)),))]
        selected('review_lines', 'work_id', works)
        lines = {row['line_id'] for row in tables['review_lines']}
        for table in ('line_writers', 'line_checkpoints', 'review_attachments', 'checkpoint_verdicts', 'integration_eligibility'):
            selected(table, 'line_id', lines)
        attempts.update(row['runtime_attempt_id'] for table in ('line_writers', 'review_attachments') for row in tables[table])
        for table in ('offers', 'attempts', 'outputs', 'output_artifacts', 'intakes', 'intake_artifacts', 'retentions'):
            selected(table, 'runtime_attempt_id', attempts)
        identities = set(attempts) | lines | works
        identities.update(row['job_id'] for row in jobs._connection.tables['jobs'])
        identities.update(row['stage_id'] for row in jobs._connection.tables['stages'])
        for rows in tables.values():
            for row in rows:
                identities.update(value for key, value in row.items() if key.endswith('_id') and isinstance(value, str))
        keys = json.dumps(sorted(identities))
        tables['operations'] = [dict(row) for row in connection.execute(
            "SELECT rowid AS rowid, * FROM operations WHERE EXISTS (SELECT 1 FROM json_tree(signature) WHERE atom IN (SELECT value FROM json_each(?))) OR EXISTS (SELECT 1 FROM json_tree(result) WHERE atom IN (SELECT value FROM json_each(?))) ORDER BY rowid", (keys, keys))]
        # Retained diagnostic declarations are verified against their manifest
        # digest by the existing manifest owner after the DB boundary closes.
        digests = set()
        def collect(value):
            if isinstance(value, dict):
                for child in value.values():
                    collect(child)
            elif isinstance(value, list):
                for child in value:
                    collect(child)
            elif isinstance(value, str) and value.startswith('sha256:'):
                digests.add(value)
        for rows in tables.values():
            for row in rows:
                collect(row)
        for row in tables['operations']:
            collect(json.loads(row['signature']))
            if row['result'] is not None:
                collect(json.loads(row['result']))
        selected('manifests', 'digest', digests)
        tables['meta'] = [dict(row) for row in connection.execute('SELECT rowid AS rowid, * FROM meta ORDER BY rowid')]
    cache[key] = Records(tables)
    return _detached(store, cache[key])


def _detached(store, records):
    return type(store)(records, incarnation=store.incarnation, clock=store._clock,
                       readonly=True, database=store.database)
