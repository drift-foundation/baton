"""Materialize selected target histories before deriving integration observations."""
from copy import copy
import json
from ..records import Records


def load(store, targets):
    if isinstance(store._connection, Records):
        return store
    keys = json.dumps(sorted(targets))
    with store.snapshot():
        tables = {}
        for table in ('targets', 'entries', 'leases', 'integration_results', 'managed_integration_results', 'managed_publications'):
            tables[table] = [dict(row) for row in store._connection.execute(
                'SELECT rowid AS rowid, * FROM ' + table + ' WHERE canonical_target_id IN (SELECT value FROM json_each(?)) ORDER BY rowid', (keys,))]
        parents = json.dumps([row['managed_result_id'] for row in tables['managed_integration_results']])
        tables['managed_integration_phases'] = [dict(row) for row in store._connection.execute(
            'SELECT rowid AS rowid, * FROM managed_integration_phases WHERE managed_result_id IN (SELECT value FROM json_each(?)) ORDER BY rowid', (parents,))]
        identities = set(targets)
        for rows in tables.values():
            for row in rows:
                identities.update(value for key, value in row.items() if key.endswith('_id') and isinstance(value, str))
        keys = json.dumps(sorted(identities))
        tables['operations'] = [dict(row) for row in store._connection.execute(
            'SELECT rowid AS rowid, * FROM operations WHERE EXISTS (SELECT 1 FROM json_tree(signature) WHERE atom IN (SELECT value FROM json_each(?))) OR EXISTS (SELECT 1 FROM json_tree(result) WHERE atom IN (SELECT value FROM json_each(?))) ORDER BY rowid', (keys, keys))]
    result = copy(store)
    result._connection = Records(tables)
    return result
