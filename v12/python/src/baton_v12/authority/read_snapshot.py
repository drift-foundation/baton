"""Detached Authority facts for the read-only Job/Work catalog."""
from ..records import Records

TABLES = ('work', 'work_label', 'fenced_generation', 'work_creation',
          'authorization_decision', 'work_display', 'work_short_id',
          'work_capture', 'work_objective_revision', 'work_job_selection', 'work_prerequisite',
          'work_run_history', 'work_run_state', 'work_project',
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
    detached = type(store)(Records(tables), store._path, store.authority_uuid, readonly=True)
    return type(authority)(detached, clock=authority._core._clock, new_uuid=authority._core._new_uuid)
