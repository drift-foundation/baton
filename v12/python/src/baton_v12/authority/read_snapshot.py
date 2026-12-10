"""Detached Authority facts for the read-only Job/Work catalog."""
from copy import copy
from ..records import Records

TABLES = ('work', 'work_label', 'fenced_generation', 'work_creation',
          'authorization_decision', 'work_display', 'work_short_id',
          'work_capture', 'work_job_selection', 'work_prerequisite',
          'catalog_team', 'catalog_project', 'admission_permits', 'proposal', 'receipt', 'operation', 'assignment_event')


def load(authority):
    store = authority._core._store
    if isinstance(store._db, Records):
        return authority
    def read():
        tables = {'sqlite_master': [dict(row) for row in store._db.execute('SELECT rowid AS rowid, * FROM sqlite_master ORDER BY rowid')]}
        present = {row['name'] for row in tables['sqlite_master'] if row['type'] == 'table'}
        for table in TABLES:
            tables[table] = [dict(row) for row in store._db.execute('SELECT rowid AS rowid, * FROM ' + table + ' ORDER BY rowid')] if table in present else []
        return tables
    tables = store.read_snapshot(read)
    result = copy(authority)
    result._core = copy(authority._core)
    result._core._store = copy(store)
    result._core._store._db = Records(tables)
    return result
