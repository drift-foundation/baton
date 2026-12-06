"""Durable physical mount exclusion, independent of the engine process lifetime."""
import json
import os
import uuid

from ..contracts import digest
from .answered_recovery import prospective_regions, overlaps, refuse
from .store import manager_signature

KIND = 'mount.reservation'


def vector_mounts(argv):
    """Read the actual closed OCI vector, including intentional nested binds."""
    result = []
    for index, value in enumerate(argv):
        if value != '--mount':
            continue
        fields = dict(field.split('=', 1) for field in argv[index + 1].split(','))
        if fields.get('type') != 'bind' or fields.get('readonly') not in ('true', 'false'):
            refuse('mount reservation requires typed bind access')
        result.append(dict(source=fields['source'], target=fields['target'], writable=fields['readonly'] == 'false'))
    if any(value.startswith('DOCKER_HOST=') for value in argv):
        refuse('worker engine endpoint overrides are forbidden')
    return result


def domains(mounts):
    # Do not coalesce nested mounts or treat a file bind as its parent.
    return [dict(regions=[list(region) for region in prospective_regions(mount['source'])], writable=mount['writable']) for mount in mounts]


def records(store):
    return [json.loads(row['result']) for row in store._connection.execute(
        "SELECT result FROM operations WHERE kind=? AND state='committed' ORDER BY rowid", (KIND,))]


def release(store, attempt, allocation):
    """Caller supplies the scheduler's irreversible exact allocation release."""
    if allocation is None or allocation['assignment_id'] != attempt or allocation['allocation_state'] != 'released':
        refuse('mount reservation release requires the exact released allocation')
    operands = dict(attempt=attempt, allocation=allocation)
    kind = KIND + '.release'
    return store.transact(kind + ':' + attempt, kind, manager_signature(kind, operands), lambda _: operands)


def reserve(store, attempt, mounts, *, phase):
    held = dict(attempt=attempt, phase=phase, domains=domains(mounts), mounts=mounts)
    operation = KIND + ':' + attempt + ':' + phase
    signature = manager_signature(KIND, held)
    def commit(connection):
        if store.operation_record(KIND + '.release:' + attempt):
            refuse('released mount reservation cannot be reused')
        for other in records(store):
            if other['attempt'] == attempt or store.operation_record(KIND + '.release:' + other['attempt']):
                continue
            if any((a['writable'] or b['writable']) and overlaps(a['regions'], b['regions']) for a in held['domains'] for b in other['domains']):
                refuse('mount reservation overlaps another held attempt')
        return held
    # The immutable operation replay is evidence, not renewed permission.
    # A separate conditional transaction checks active ownership on every call.
    result = store.transact(operation, KIND, signature, commit)
    store.transact(KIND + '.check:' + uuid.uuid4().hex, KIND + '.check', manager_signature(KIND + ".check", held), commit)
    return result


def roots(store, attempt):
    return sorted({mount['source'] for row in records(store) if row['attempt'] == attempt for mount in row['mounts'] if mount['writable']})


def enable(store, configuration):
    kind = 'mount.policy'
    store.transact(kind, kind, manager_signature(kind, configuration), lambda _: configuration)


def policy(store):
    record = store.operation_record('mount.policy')
    return None if record is None else json.loads(record['result'])
