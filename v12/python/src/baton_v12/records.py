"""Owner record selection over a live connection or an operation-local snapshot.

The small relational surface keeps owner validation identical in both cases.
Snapshots contain rows, never a database connection or an executable query.
Only the materializer executes SQL; selecting a field from retained rows is a
Python lookup. Writes cannot use this surface.
"""
import fnmatch
import json


class Row(dict):
    """The keyed and positional read interface of sqlite3.Row."""
    def __getitem__(self, key):
        return tuple(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


class Rows:
    def __init__(self, rows):
        self._rows = iter(rows)

    def __iter__(self):
        return self._rows

    def fetchone(self):
        return next(self._rows, None)

    def fetchall(self):
        return list(self._rows)

    def close(self):
        self._rows = iter(())


class Records:
    """Detached rows. Any accidental SQL or write in derivation fails closed."""
    in_transaction = False

    def __init__(self, tables, *, errors=None):
        self.tables = tables
        self.errors = errors or {}
        self.indexes = {}

    def execute(self, *args, **kwargs):
        raise RuntimeError('SQL is forbidden during snapshot derivation')

    def candidates(self, table, equal):
        if table in self.errors:
            raise self.errors[table]
        rows = self.tables[table]
        if not equal:
            return rows
        keys = tuple(key for key, value in equal)
        identity = (table, keys)
        if identity not in self.indexes:
            index = {}
            for row in rows:
                index.setdefault(tuple(_value(row, key) for key in keys), []).append(row)
            self.indexes[identity] = index
        return self.indexes[identity].get(tuple(value for key, value in equal), ())


def _value(row, key):
    column, *path = key.split('.')
    value = row[column]
    if path:
        value = json.loads(value) if value is not None else None
        for member in path:
            value = value.get(member) if isinstance(value, dict) else None
    return value


def _identifier(value):
    if value == '1':
        return '1'
    if not value or not all(word.isidentifier() for word in value.split('.')):
        raise ValueError('invalid record column')
    words = value.split('.')
    if len(words) == 1:
        return '"' + value + '"'
    return 'json_extract("' + words[0] + '\", ' + "'$." + '.'.join(words[1:]) + "')"


def read_rows(connection, table, *, columns=None, equal=(), null=(), nonnull=(), within=(), glob=(), order=(), limit=None, distinct=False):
    """Select owner rows; live callers retain transaction-time revalidation."""
    if not isinstance(connection, Records):
        parameters = []
        clauses = []
        for column, value in equal:
            clauses.append(_identifier(column) + ' = ?')
            parameters.append(value)
        clauses.extend(_identifier(column) + ' IS NULL' for column in null)
        clauses.extend(_identifier(column) + ' IS NOT NULL' for column in nonnull)
        for column, values in within:
            clauses.append(_identifier(column) + ' IN (' + ','.join('?' for _ in values) + ')')
            parameters.extend(values)
        for column, pattern in glob:
            clauses.append(_identifier(column) + ' GLOB ?')
            parameters.append(pattern)
        sql = 'SELECT ' + ('DISTINCT ' if distinct else '') + (', '.join(_identifier(c) for c in columns) if columns else '*') + ' FROM ' + _identifier(table)
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        if order:
            sql += ' ORDER BY ' + ', '.join(_identifier(c.lstrip('-')) + (' DESC' if c.startswith('-') else '') for c in order)
        if limit is not None:
            sql += ' LIMIT ?'
            parameters.append(limit)
        return connection.execute(sql, parameters)
    if any(value is None for column, value in equal):
        return Rows(())
    rows = [row for row in connection.candidates(table, equal)
            if all(_value(row, c) is None for c in null)
            and all(_value(row, c) is not None for c in nonnull)
            and all(_value(row, c) is not None and _value(row, c) in values for c, values in within)
            and all(_value(row, c) is not None and fnmatch.fnmatchcase(_value(row, c), pattern) for c, pattern in glob)]
    for column in reversed(order):
        key = column.lstrip('-')
        rows.sort(key=lambda row: (_value(row, key) is not None, _value(row, key)), reverse=column.startswith('-'))
    result = []
    seen = set()
    for row in rows:
        value = Row((c, 1 if c == '1' else row[c]) for c in columns) if columns else Row((c, v) for c, v in row.items() if c != 'rowid')
        if distinct:
            identity = tuple(value.values())
            if identity in seen:
                continue
            seen.add(identity)
        result.append(value)
    return Rows(result if limit is None else result[:limit])


def read_documents(connection, table, **selection):
    """Authority readers historically expose fresh dictionaries, not SQL rows."""
    return Rows(dict(row) for row in read_rows(connection, table, **selection))


def snapshot_memo(store, key, compute):
    """One derivation per detached snapshot, or a fresh one on a live store.

    Work 020 (2026-12-11). A status read asks some whole-store questions once
    per stage or worker; a detached `Records` snapshot cannot change, so the
    first complete answer is kept on it and every caller receives a copy. A
    refusal is never kept: it raises again on every call. A live store is
    never memoized.
    """
    import copy
    connection = getattr(store, "_connection", None)
    if not isinstance(connection, Records):
        return compute(store)
    held = connection.indexes.get(("memo", key))
    if held is None:
        held = compute(store)
        connection.indexes[("memo", key)] = held
    return copy.deepcopy(held)
