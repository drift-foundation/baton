"""Durable owner-selected Work ordering, independent of nomination."""

from ..records import read_documents as read_rows
import json
from dataclasses import dataclass

from .catalog import _owner, _uuid, select_project
from .capture import work_capture
from .nomination import work_selection, _eligible
from .identity import check_work_id, signature_of
from .errors import Refusal


@dataclass(frozen=True)
class WaitingRemoval:
    """Trusted manager capability, minted only after reserving its durable intent."""
    selection: dict
    request_id: str
    edge_id: str



def graph(core, work_id):
    check_work_id(work_id)
    def read():
        core._work(work_id)
        present = read_rows(core._store._db, 'sqlite_master', columns=('name',), equal=(('type', 'table'), ('name', 'work_prerequisite'),)).fetchone()
        rows = read_rows(core._store._db, 'work_prerequisite', columns=('receipt', 'removal'), equal=(('dependent', work_id),), order=('rowid',)).fetchall() if present else []
        edges = [dict(json.loads(row['receipt']), removal=json.loads(row['removal']) if row['removal'] else None) for row in rows]
        return dict(authority_uuid=core.authority_uuid, work_id=work_id,
                    revision=sum(1 + bool(row['removal']) for row in rows), edges=edges)
    return core._store.read_snapshot(read)


def add(core, owner, *, work_id, requires, operation_id):
    actor = _owner(core, owner)
    _uuid(operation_id)
    check_work_id(work_id)
    check_work_id(requires)
    at = core._now()
    def act():
        left, right = work_capture(core, work_id), work_capture(core, requires)
        if not left or not right or left['project_uuid'] != right['project_uuid'] or left['team_uuid'] != right['team_uuid']:
            raise Refusal('prerequisites require captured Works in the same Authority, project and team')
        select_project(core, owner, left['project_uuid'], left['source'])
        select_project(core, owner, right['project_uuid'], right['source'])
        if work_selection(core, work_id):
            raise Refusal('cannot add a prerequisite after nomination')
        _eligible(core, work_id, 'parked')
        edges = core._store.all('SELECT dependent, prerequisite, receipt FROM work_prerequisite WHERE removal IS NULL')
        existing = next((json.loads(e['receipt']) for e in edges if e['dependent'] == work_id and e['prerequisite'] == requires), None)
        if existing:
            return existing
        paths = [(requires, [work_id, requires])]
        visited = set()
        while paths:
            node, path = paths.pop()
            if node == work_id:
                raise Refusal('prerequisite cycle: ' + ' -> '.join(path))
            if node not in visited:
                visited.add(node)
                paths.extend((e['prerequisite'], path + [e['prerequisite']]) for e in edges if e['dependent'] == node)
        receipt = dict(schema='baton.v12.work-prerequisite/1', edge_id=operation_id,
                       authority_uuid=core.authority_uuid, project_uuid=left['project_uuid'],
                       work_id=work_id, requires=requires, operation_id=operation_id, actor=actor, at=at,
                       revision=graph(core, work_id)['revision'] + 1)
        core._store.run('INSERT INTO work_prerequisite VALUES (?, ?, ?, ?, NULL)', operation_id, work_id, requires, json.dumps(receipt, sort_keys=True))
        return receipt
    return core._store.replay(operation_id, signature_of('prerequisite.add', dict(work_id=work_id, requires=requires, actor=actor)), act, at=at)


def edge(core, edge_id):
    _uuid(edge_id)
    row = core._store.get('SELECT receipt, removal FROM work_prerequisite WHERE edge_id=?', edge_id)
    if row is None:
        raise Refusal('unknown prerequisite edge')
    return dict(json.loads(row['receipt']), removal=json.loads(row['removal']) if row['removal'] else None)


def remove(core, owner, *, edge_id, operation_id, selection=None):
    """Trusted manager supplies the exact selection only after fencing allocation."""
    actor = _owner(core, owner)
    _uuid(operation_id)
    _uuid(edge_id)
    at = core._now()
    def act():
        held = edge(core, edge_id)
        if held['removal']:
            return held['removal']
        selected = work_selection(core, held['work_id'])
        if selected:
            if type(selection) is not WaitingRemoval or selection.selection != selected['selection'] or selection.request_id != operation_id or selection.edge_id != edge_id:
                raise Refusal('nominated removal requires the manager allocation fence')
        else:
            _eligible(core, held['work_id'], 'parked')
        receipt = dict(schema='baton.v12.work-prerequisite-removal/1', edge_id=edge_id,
                       work_id=held['work_id'], requires=held['requires'], authority_uuid=core.authority_uuid,
                       operation_id=operation_id, actor=actor, at=at, revision=graph(core, held['work_id'])['revision'] + 1)
        core._store.run('UPDATE work_prerequisite SET removal=? WHERE edge_id=?', json.dumps(receipt, sort_keys=True), edge_id)
        return receipt
    return core._store.replay(operation_id, signature_of('prerequisite.remove', dict(edge_id=edge_id, actor=actor)), act, at=at)


def dependents(core, work_id):
    check_work_id(work_id)
    def read():
        core._work(work_id)
        present = core._store.get("SELECT name FROM sqlite_master WHERE type='table' AND name='work_prerequisite'")
        rows = core._store.all('SELECT edge_id FROM work_prerequisite WHERE prerequisite=? ORDER BY rowid', work_id) if present else []
        return dict(authority_uuid=core.authority_uuid, work_id=work_id, edges=[edge(core, row['edge_id']) for row in rows])
    return core._store.read_snapshot(read)
