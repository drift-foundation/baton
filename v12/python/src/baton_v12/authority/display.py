"""The compact operator-facing Work ID: assigned with the Work, never renamed.

A full canonical Work identity is `<8 hex>-W<positive decimal>`, and the
decimal a capture mints is a 128-bit integer -- correct as a namespace and
unusable as a thing an operator types, says or compares. The compact ID is
`W` plus the shortest unassigned prefix of that decimal, decided once inside
the transaction that creates the Work and stored in `work_display`.

TWO RULES CARRY THE WHOLE DESIGN. First, assignment extends the NEW Work's
spelling on a collision and never touches a stored row, so an ID an operator
has written down stays correct for the life of the deployment. Second,
resolution is EXACT MATCH against stored IDs, never prefix search, so a
compact ID has one meaning however many Works arrive later. The authority's
own operations keep taking the full canonical identity; a compact reference
is translated at the operator boundary through `resolve`, and the short
spelling is display and selection syntax, never namespace validation.

Works written by an earlier producer have no row here. They keep their full
identity everywhere, read back `None`, and are deliberately not backfilled:
minting IDs for historical rows at open time would date durable evidence by
whichever process happened to open the store first.
"""
import re

from .errors import Refusal, name_of
from .identity import check_work_id

__all__ = ["MIN_DIGITS", "assign", "display_of", "resolve"]

# Four digits keeps the common spelling short while making a first-try
# collision a 1-in-10000 event between two uniform captures; the extension
# below absorbs the exceptions without renaming anything.
MIN_DIGITS = 4

_COMPACT = re.compile(r"\AW[1-9][0-9]*(-[1-9][0-9]*)?\Z")
_FULL = re.compile(r"\A[0-9a-f]{8}-W[1-9][0-9]*\Z")


def _table(core):
    return core._store.get(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='work_display'") is not None


def assign(core, work_id, at):
    """Mint and store this Work's compact ID, inside the creating transaction.

    The candidates are the prefixes of the Work's own decimal from
    `MIN_DIGITS` up to the whole of it, so the compact ID is always a prefix
    of the identity it abbreviates. When even the full decimal is taken --
    an earlier Work's compact ID can spell this Work's entire decimal -- a
    counted suffix disambiguates rather than failing the capture, and the
    earlier Work keeps its ID either way.
    """
    check_work_id(work_id)
    if not _table(core):
        # A store whose schema predates the relation: behave as the producer
        # that wrote it would have, and assign nothing rather than invent a
        # table the schema in force does not declare.
        return None
    decimal = work_id.split("-W", 1)[1]
    taken = {row["display_id"] for row in core._store.all(
        "SELECT display_id FROM work_display")}
    candidates = ("W" + decimal[:length]
                  for length in range(min(MIN_DIGITS, len(decimal)), len(decimal) + 1))
    chosen = next((one for one in candidates if one not in taken), None)
    if chosen is None:
        count = 2
        while "W%s-%d" % (decimal, count) in taken:
            count += 1
        chosen = "W%s-%d" % (decimal, count)
    core._store.run("INSERT INTO work_display (work_id, display_id, at) VALUES (?, ?, ?)",
                    work_id, chosen, at)
    return chosen


def display_of(core, work_id):
    """This Work's compact ID, or None for a Work an earlier producer wrote."""
    check_work_id(work_id)
    if not _table(core):
        return None
    row = core._store.get("SELECT display_id FROM work_display WHERE work_id=?", work_id)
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
    if type(reference) is not str or _COMPACT.match(reference) is None:
        raise Refusal(
            f"a Work reference is {name_of(reference)}; it is either the full "
            f"canonical <8 hex>-W<positive> identity or an assigned compact "
            f"Work ID such as W1846")
    if _table(core):
        row = core._store.get("SELECT work_id FROM work_display WHERE display_id=?",
                              reference)
        if row is not None:
            return row["work_id"]
    raise Refusal(
        f"no Work carries the compact Work ID {name_of(reference)}; compact "
        f"IDs resolve by exact match against assignments this authority has "
        f"made, and a Work from an earlier store keeps only its full identity")
