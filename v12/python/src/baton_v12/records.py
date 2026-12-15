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
    # 04B: a warm reader's memo for THIS store across reads (`WarmScope`), and
    # the committed store version these rows are proven to be
    # (`reading.WarmReads.bind`). None: memos live on this snapshot only.
    warm = None
    warm_mark = None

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


MEMO_ATTRIBUTE = "_journal_memo"
_BENIGN_ATTRIBUTE = "_projection_benign_changes"  # projection_cache.note_benign_changes


def watermark_memo(store, key, compute, *, copy=True, also=None):
    """047/047b: one derivation per store CHANGE, not per call.

    Keyed on the live connection's `(data_version, total_changes)` (less the
    benign clock delta `projection_cache` accounts), read BEFORE the
    derivation, so a commit landing meanwhile can only over-invalidate. Any
    write by this connection or a commit by another moves the key. A detached
    `Records` snapshot cannot change, so its answer is kept on the snapshot.
    INSIDE A TRANSACTION the mark counts uncommitted writes a rollback can
    remove, so nothing is read from or kept in the memo. A store without a
    readable watermark is never memoized; a refusal is never kept. Callers
    receive a deep copy unless `copy=False`, where they copy what they hand on.

    ONLY FOR DERIVATIONS OF THIS STORE'S ROWS (and files the rows pin by
    digest): anything read from a file that moves without a store write must
    not be keyed here UNLESS its identity is in `also`, a hashable value the
    caller read BEFORE calling (so a file moving mid-derivation can only
    over-invalidate). `also=None` from a caller means "no identity needed".
    A Records snapshot with `also` is not memoized: files move under it.
    """
    import copy as copying
    import sqlite3
    connection = getattr(store, "_connection", None)
    if isinstance(connection, Records):
        if connection.warm is not None:
            # 04B: rows PROVEN to be one committed store version are keyed on
            # that version (and the caller's file identities) across reads.
            return connection.warm.memo(key, (connection.warm_mark, also), compute, store, copy=copy)
        if also is not None:
            return compute(store)
        held = connection.indexes.get(("journal", key))
        if held is None:
            held = connection.indexes[("journal", key)] = compute(store)
        return copying.deepcopy(held) if copy else held
    if connection is None or getattr(connection, "in_transaction", False) or not hasattr(store, "__dict__"):
        return compute(store)
    try:
        version = connection.execute("PRAGMA data_version").fetchone()
        mark = (version[0], connection.total_changes - getattr(store, _BENIGN_ATTRIBUTE, 0), also)
    except (sqlite3.Error, RuntimeError, TypeError, AttributeError):
        return compute(store)
    memo = store.__dict__.setdefault(MEMO_ATTRIBUTE, {})
    held = memo.get(key)
    if held is None or held[0] != mark:
        held = memo[key] = (mark, compute(store))
    return copying.deepcopy(held[1]) if copy else held[1]


class WarmScope:
    """04B: one store's memo in a WARM status reader, kept across reads.

    An entry is `key -> (mark, value)`; the mark is the store version the
    detached rows were proven to be plus the caller's file identities, so
    the entry is used only for the same version and the same files. A
    refusal raises and is never kept. BOUNDED: `sweep` after each complete
    read drops every entry that read did not use, so the memo never holds
    more than one read's derivations (044: a long-lived reader must not grow).
    """

    def __init__(self):
        self.entries = {}
        self.used = set()
        self.derived = 0

    def memo(self, key, mark, compute, store, *, copy=True):
        import copy as copying
        self.used.add(key)
        held = self.entries.get(key)
        if held is None or held[0] != mark:
            self.derived += 1
            held = self.entries[key] = (mark, compute(store))
        return copying.deepcopy(held[1]) if copy else held[1]

    def sweep(self):
        self.entries = {key: held for key, held in self.entries.items() if key in self.used}
        self.used = set()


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
