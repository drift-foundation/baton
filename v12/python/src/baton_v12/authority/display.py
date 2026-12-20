"""Durable three-character Work references with exact legacy alias lookup.

The writable schema upgrade reserves all issued references before allocating
missing ones in canonical Work order. Read-only consumers never assign IDs.
Historical receipts and longer work_display aliases remain immutable.
"""

from ..records import read_documents as read_rows
import re
import itertools

from .errors import Refusal, name_of
from .identity import check_work_id

__all__ = ["assign", "display_of", "resolve"]

_COMPACT = re.compile(r"\AW[1-9][0-9]*(-[1-9][0-9]*)?\Z")
_FULL = re.compile(r"\A[0-9a-f]{8}-W[1-9][0-9]*\Z")


def _table(core):
    return read_rows(core._store._db, 'sqlite_master', columns=('name',), equal=(('type', 'table'), ('name', 'work_display'),)).fetchone() is not None


ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _short_table(core):
    return read_rows(core._store._db, 'sqlite_master', columns=('name',), equal=(('type', 'table'), ('name', 'work_short_id'),)).fetchone() is not None


def _available(taken):
    for chars in itertools.product(ALPHABET, repeat=3):
        candidate = "".join(chars)
        if candidate not in taken:
            yield candidate


def backfill(connection):
    """Add missing references atomically during the writable schema upgrade.

    Reserve existing three-character aliases first, including archived Works.
    Exhaustion refuses the whole transaction; never extend or recycle an ID.
    No synthetic event timestamp: these are identity mappings, not receipts.
    """
    if connection.execute("SELECT name FROM sqlite_master WHERE name='work_short_id'").fetchone() is None:
        return
    existing = dict(connection.execute("SELECT work_id, display_id FROM work_short_id"))
    aliases = dict(connection.execute("SELECT work_id, display_id FROM work_display"))
    taken = set(existing.values()) | set(aliases.values())
    candidates = _available(taken)
    for (work_id,) in connection.execute("SELECT work_id FROM work ORDER BY work_id").fetchall():
        if work_id in existing:
            continue
        alias = aliases.get(work_id)
        chosen = alias if alias is not None and len(alias) == 3 else next(candidates, None)
        if chosen is None:
            raise Refusal("three-character Job ID space exhausted; no IDs were reassigned")
        connection.execute("INSERT INTO work_short_id (work_id, display_id) VALUES (?, ?)", (work_id, chosen))


def assign(core, work_id, at, wanted=None):
    """Assign inside the Work creation transaction, reserving every old alias.
    `wanted` (06C `job load`): keep this exact three-character ID, refused when held."""
    check_work_id(work_id)
    if not _table(core):
        return None
    taken = {row["display_id"] for row in core._store.all("SELECT display_id FROM work_display")}
    if _short_table(core):
        taken.update(row["display_id"] for row in core._store.all("SELECT display_id FROM work_short_id"))
    if wanted is not None and (type(wanted) is not str or not re.fullmatch(r"[A-Z0-9]{3}", wanted)):
        raise Refusal(f"a kept Job ID is three characters 0-9/A-Z, not {name_of(wanted)}")
    if wanted is not None and wanted in taken:
        raise Refusal(f"Job ID {name_of(wanted)} is already held by another Job of this instance")
    chosen = wanted if wanted is not None else next(_available(taken), None)
    if chosen is None:
        raise Refusal("three-character Job ID space exhausted; no IDs were reassigned")
    core._store.run("INSERT INTO work_display (work_id, display_id, at) VALUES (?, ?, ?)", work_id, chosen, at)
    if _short_table(core):
        core._store.run("INSERT INTO work_short_id (work_id, display_id) VALUES (?, ?)", work_id, chosen)
    return chosen


def display_of(core, work_id):
    """This Work's compact ID, or None for a Work an earlier producer wrote."""
    check_work_id(work_id)
    if not _table(core):
        return None
    if _short_table(core):
        row = read_rows(core._store._db, 'work_short_id', columns=('display_id',), equal=(('work_id', work_id),)).fetchone()
        if row is not None:
            return row["display_id"]
    row = read_rows(core._store._db, 'work_display', columns=('display_id',), equal=(('work_id', work_id),)).fetchone()
    return None if row is None else row["display_id"]


def resolve(core, reference):
    """One Work reference -- compact or full -- as the full canonical identity.

    A full spelling passes through exactly as `check_work_id` accepts it
    today, so nothing an operator already uses changes meaning. A compact
    spelling is answered from stored assignments alone: an unknown one is a
    refusal naming both facts an operator needs, never a guess over prefixes.
    """
    if type(reference) is str and _FULL.match(reference):
        return reference
    if type(reference) is not str or not (_COMPACT.fullmatch(reference) or re.fullmatch(r"[A-Z0-9]{3}", reference)):
        raise Refusal(
            f"a Job reference is {name_of(reference)}; it is either the full "
            f"canonical <8 hex>-W<positive> identity or an assigned compact "
            f"Job ID such as W1846")
    if _short_table(core):
        row = core._store.get("SELECT work_id FROM work_short_id WHERE display_id=?", reference)
        if row is not None:
            return row["work_id"]
    if _table(core):
        row = core._store.get("SELECT work_id FROM work_display WHERE display_id=?",
                              reference)
        if row is not None:
            return row["work_id"]
    raise Refusal(
        f"no Job carries the compact Job ID {name_of(reference)}; compact "
        f"IDs resolve by exact match against assignments this authority has "
        f"made, and a Job from an earlier store keeps only its full identity")
