"""Operator key=value tags carried BY a Work from capture.

A tag is one key with one current value -- `release=2026.12`, `area=tui` --
where a label is one opaque key with no value at all. The two grammars stay
separate on purpose: `labels.py` refuses `key=value` because a label is never
taken apart, and this module owns the only splitter. The KEY uses the label
alphabet so filters and shells treat it as one word; the VALUE is bounded
opaque text the authority never interprets.

LIKE A LABEL, tagging is archive metadata under owner authentication: it is
permitted whatever the Work's phase, survives nomination on the same Work row
without copying, and nominates, schedules, reopens and re-authorizes nothing.
Setting a present key replaces its value and the act journal retains who set
what when; `applied:false` on a convergent retry mirrors the label contract's
`changed:false`.
"""
from .catalog import _owner
from .display import display_of, resolve
from .errors import Refusal, name_of
from .identity import check_opaque_id, check_text, signature_of
from .labels import canonical_label

MAX_VALUE_LENGTH = 256
MAX_TAGS = 32


def canonical_key(value):
    return canonical_label(value, what="a Work tag key")


def _value(value):
    check_text(value, "a Work tag value")
    if not value.strip():
        raise Refusal("a Work tag value must be nonblank")
    if len(value) > MAX_VALUE_LENGTH:
        raise Refusal(f"a Work tag value is at most {MAX_VALUE_LENGTH} characters")
    return value


def parse(spelled):
    """One `key=value` operand, split exactly once at the first `=`."""
    check_text(spelled, "a Work tag")
    key, separator, value = spelled.partition("=")
    if not separator:
        raise Refusal(
            f"a Work tag is spelled key=value and {name_of(spelled)} has no "
            f"'='; a bare key is a label, which has its own verbs")
    return canonical_key(key), _value(value)


def tag(core, owner, *, work, key, value, operation_id):
    """Set one tag to one value, as a replayable owner act."""
    actor = _owner(core, owner)
    check_opaque_id(operation_id, "every mutating operation needs an operation id, and one")
    named, said = canonical_key(key), _value(value)
    work_id = resolve(core, work)
    at = core._now()

    def act():
        core._work(work_id)
        held = core._store.get("SELECT value FROM work_tag WHERE work_id=? AND key=?",
                               work_id, named)
        applied = held is None or held["value"] != said
        if held is None:
            count = core._store.get("SELECT COUNT(*) AS held FROM work_tag WHERE work_id=?",
                                    work_id)["held"]
            if count >= MAX_TAGS:
                raise Refusal(f"a Work holds at most {MAX_TAGS} tags")
            core._store.run("INSERT INTO work_tag (work_id, key, value, at) VALUES (?, ?, ?, ?)",
                            work_id, named, said, at)
        elif applied:
            core._store.run("UPDATE work_tag SET value=?, at=? WHERE work_id=? AND key=?",
                            said, at, work_id, named)
        return dict(schema="baton.v12.work-tag/1", authority_uuid=core.authority_uuid,
                    work_id=work_id, display_id=display_of(core, work_id), key=named,
                    value=said, applied=applied, actor=actor["participant"],
                    operation_id=operation_id, at=at)

    return core._store.replay(
        operation_id,
        signature_of("work-tag", dict(work_id=work_id, key=named, value=said)),
        act, at=at)


def untag(core, owner, *, work, key, operation_id):
    """Remove one tag key; removing an absent key converges like unlabel."""
    actor = _owner(core, owner)
    check_opaque_id(operation_id, "every mutating operation needs an operation id, and one")
    named = canonical_key(key)
    work_id = resolve(core, work)
    at = core._now()

    def act():
        core._work(work_id)
        held = core._store.get("SELECT value FROM work_tag WHERE work_id=? AND key=?",
                               work_id, named)
        if held is not None:
            core._store.run("DELETE FROM work_tag WHERE work_id=? AND key=?", work_id, named)
        return dict(schema="baton.v12.work-untag/1", authority_uuid=core.authority_uuid,
                    work_id=work_id, display_id=display_of(core, work_id), key=named,
                    applied=held is not None, actor=actor["participant"],
                    operation_id=operation_id, at=at)

    return core._store.replay(
        operation_id, signature_of("work-untag", dict(work_id=work_id, key=named)),
        act, at=at)


def tags_of(core, work):
    """The current tag set of one Work, sorted by key. READ-ONLY."""
    def read():
        work_id = resolve(core, work)
        core._work(work_id)
        held = core._store.get(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='work_tag'")
        rows = [] if held is None else core._store.all(
            "SELECT key, value, at FROM work_tag WHERE work_id=? ORDER BY key", work_id)
        return dict(authority_uuid=core.authority_uuid, work_id=work_id,
                    display_id=display_of(core, work_id),
                    tags=[dict(row) for row in rows])

    return core._store.read_snapshot(read)
