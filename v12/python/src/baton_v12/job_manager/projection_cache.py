"""Change-keyed reuse of the projection's expensive derivations.

02T (owner ruling 2026-12-12). THE OBSERVED STATE IS STATIC AND REGENERATED
ONLY ON NEW EVENTS. A serving manager re-derived the whole projection seven
to eight times per tick -- a full read of every Job-owned table plus one
canonical observation per stage -- when nothing had been committed since the
last tick. On a field instance of ~50 Jobs that cost ~80% of one CPU while
idle. Everything a derivation reads is durable rows of the two stores (plus,
for a LIVE attempt only, the worker's exchange files), so an unchanged store
answers the same derivation and the derivation can be kept instead of redone.

THE WATERMARK IS THE STORE'S OWN CHANGE COUNTER PAIR. SQLite's
`PRAGMA data_version` moves when ANOTHER connection commits to the database,
and `Connection.total_changes` counts every row this connection itself
changed; together they move on every committed event, whichever connection
wrote it. Nothing here invents a second account of store state: a cache entry
is keyed by that pair and any committed event -- a submission, a receipt, a
deferral, an episode ending, an owner act from another process -- makes every
dependent entry unreachable on the next read.

WHAT IS DELIBERATELY NEVER CACHED:

  A LIVE ATTEMPT'S OBSERVATION. A running worker writes exchange events as
  FILES, which move no store watermark, so an observation whose runtime axis
  could still be advanced by a live process (`running`, `start-requested`,
  `uncertain`, ...) is re-acquired on every derivation. The closed quiet set
  below names the axis values no live process can advance without a manager
  act -- and every manager act is journalled, which moves the watermark.

  AN INTEGRATION OBSERVATION. The integration driver reads its own durable
  records at a seam this module does not own; an integration stage is rare
  and stays on the uncached path.

  A MANUAL-CONTROL SNAPSHOT. Manual phases carry their own budgets whose
  expiry is a function of the clock, so a store holding manual Jobs is
  re-derived on every read rather than modelled here.

A CACHE KEYED ON THE STORE WATERMARK HOLDS NO CLOCK-DERIVED VALUE (owner
ruling 2026-12-14). The retained snapshot carries only store-event-determined
members. The per-Job control evaluation (deadlines reached, elapsed time,
trusted-clock timing and rollback evaluation) is clock-derived, so it is
never retained: `evaluated_controls` computes it on EVERY read, hit or miss,
against the snapshot's own detached rows -- `job_control.evaluate` is a pure
read and runs on a `Records` connection -- with the TRUSTED-CLOCK WATERMARK
READ LIVE from the served store each time, one `meta` row, never from the
detached copy (owner ruling 2026-12-14; the discounted sweep advance below
is exactly why the detached row can be behind) -- and it travels only on the
returned per-read copy. A deadline reached between two ticks of an otherwise
unchanged store is therefore reached on the next read, and no `valid-until`
bookkeeping has to predict it. A store holding manual Jobs is never retained
at all: manual budgets are clock-evaluated inside their own snapshot rows.

THE WATERMARK WRITE THE SWEEP ITSELF MAKES IS DISCOUNTED, NOT HIDDEN.
`job_control.observe` advances the persisted trusted-clock watermark on every
tick whose instant moved; that write changes no RETAINED fact (the retained
snapshot holds no clock-derived member, and every control evaluation reads
the watermark live, so the advance is seen by the very next read without
invalidating anything), and counting it would re-derive the whole projection
once per tick forever. The sweep reports the exact row delta through
`note_benign_changes`, and only that accounted delta is subtracted -- any
other write, including a watermark advance from another process, still
invalidates.

SHARED DOCUMENTS. A cache hit answers the SAME snapshot and observation
objects the previous derivation held. Every consumer in this tree already
treats them as read-only or copies before annotating (`dict(entry, ...)`);
the one formerly in-place annotation (`deferral` staleness marking) now
annotates a per-derivation copy in `stage_states`, so no consumer writes into
a retained row. A consumer that wants a private copy takes one.
"""

import sqlite3

__all__ = ["ObservationCache", "cached_snapshot", "evaluated_controls", "journal_memo",
           "note_benign_changes", "retain_snapshot", "store_watermark"]

# The runtime-axis values no live worker process can advance without a manager
# act. `running`, `start-requested`, `cancel-requested` and `uncertain` are
# deliberately absent: a container that may be up can write exchange files,
# and files move no store watermark. A value OUTSIDE this closed set is never
# cached, so an unknown axis word fails toward re-reading. `ended` is the
# deterministic fixtures' terminal word for a frozen attempt.
QUIET_RUNTIME = ("quiescent", "destroyed", "absent", "not-started", "ended")

_BENIGN = "_projection_benign_changes"
_SNAPSHOT = "_projection_snapshot_cache"


def connection_watermark(connection):
    """`(data_version, total_changes)` of one live connection, or `None`.

    `None` is the honest answer for anything that is not an open SQLite
    connection -- a detached `Records` snapshot, a closed handle -- and every
    caller treats `None` as "do not cache".
    """
    execute = getattr(connection, "execute", None)
    if execute is None:
        return None
    try:
        row = execute("PRAGMA data_version").fetchone()
    except (sqlite3.Error, RuntimeError):
        # `Records.execute` raises RuntimeError by contract; a closed or
        # contended handle answers its own error. Neither is a cache key.
        return None
    if row is None:
        return None
    return (row[0], connection.total_changes)


def store_watermark(store):
    """One store's change watermark, with the sweep's accounted benign delta
    subtracted so the trusted-clock advance alone does not invalidate."""
    held = connection_watermark(getattr(store, "_connection", None))
    if held is None:
        return None
    return (held[0], held[1] - getattr(store, _BENIGN, 0))


def note_benign_changes(store, delta):
    """Account rows the caller proved carry no projectable fact (02T: the
    trusted-clock watermark upsert). Only the exact reported delta is
    discounted; every unreported write still invalidates."""
    if delta:
        setattr(store, _BENIGN, getattr(store, _BENIGN, 0) + delta)


_JOURNAL = "_journal_memo"


def journal_memo(store, key, compute, *, copy=True):
    """047: one whole-journal derivation per store CHANGE, not per call.

    Keyed exactly like the retained snapshot (02T): the live connection's
    `(data_version, total_changes)` less the accounted benign clock delta,
    read BEFORE the derivation, so a commit landing meanwhile can only
    over-invalidate. Any write by this connection or a commit by another
    moves the key and the next call derives fresh: an unchanged store
    re-decodes nothing and a changed one is never answered stale. A detached
    `Records` snapshot cannot change, so its answer is kept on the snapshot.
    A store without a readable watermark is never memoized. A refusal is
    never kept. Callers receive a deep copy unless `copy=False`, where they
    promise to copy what they hand on.
    """
    import copy as copying
    from ..records import Records
    connection = getattr(store, "_connection", None)
    if isinstance(connection, Records):
        held = connection.indexes.get(("journal", key))
        if held is None:
            held = connection.indexes[("journal", key)] = compute(store)
        return copying.deepcopy(held) if copy else held
    # 047 review: INSIDE A TRANSACTION THE WATERMARK IS NOT A FACT. Its
    # `total_changes` counts this connection's uncommitted writes, so an
    # answer cached here could hold rows a rollback removes while the mark
    # never moves again. Compute, and neither read nor fill the memo.
    if getattr(connection, "in_transaction", False):
        return compute(store)
    mark = store_watermark(store)
    if mark is None or not hasattr(store, "__dict__"):
        return compute(store)
    memo = store.__dict__.setdefault(_JOURNAL, {})
    held = memo.get(key)
    if held is None or held[0] != mark:
        held = memo[key] = (mark, compute(store))
    return copying.deepcopy(held[1]) if copy else held[1]


def cached_snapshot(store, stages, job_ids):
    """The retained materialized snapshot for an UNCHANGED store, or `None`.

    Only the whole-store derivation is cached: a caller passing its own row
    set or Job selection reads fresh. The retained entry carries no
    clock-derived member; on a hit the per-Job control evaluations are
    computed against the snapshot's own detached rows at the store's current
    instant and returned on a per-read copy, so time-triggered facts (reached
    deadlines, trusted timing, rollback evaluation) are never served stale.
    """
    if stages is not None or job_ids is not None:
        return None
    held = getattr(store, _SNAPSHOT, None)
    if held is None:
        return None
    mark = store_watermark(store)
    if mark is None or mark != held["mark"]:
        return None
    snapshot = held["snapshot"]
    # THE CONTROL-STORE LOAD IS PER REFRESH, NOT PER SNAPSHOT. The read-only
    # status surfaces memoize their detached control read on the jobs
    # snapshot (`worker_manager.read_snapshot.load`), relying on a fresh jobs
    # snapshot per refresh; a reused one must shed that memo or a control
    # store that changed while the Job store did not would be served stale.
    snapshot["store"].__dict__.pop("_status_controls", None)
    return dict(snapshot,
                controls=evaluated_controls(snapshot, store._now(), store),
                work_dependency_gates=dependency_gates(snapshot))


def dependency_gates(snapshot):
    """Each Job's Work-dependency gate, derived ONCE per read, never retained.

    The gate reads only the latest observation (an indexed lookup), so its
    cost is independent of history; deriving it on every read, hit or miss,
    keeps one read's cost the same whether the snapshot was retained or not,
    and gives every stage of a Job and the Job row the same one value.
    """
    from . import work_dependencies
    detached = snapshot["store"]
    return {job["job_id"]: work_dependencies.gate(detached, job["job_id"])
            for job in snapshot["jobs"]}


def evaluated_controls(snapshot, now, live):
    """Each controlled Job's evaluation at THIS instant, never retained.

    Clock-derived by definition (deadlines reached, elapsed time, the
    trusted-clock state including rollback evaluation), so both the fresh
    derivation and every cache hit call this and carry the result only on
    the returned copy of the snapshot (owner ruling 2026-12-14).

    THE TRUSTED-CLOCK WATERMARK IS READ LIVE from `live`, the store the
    caller serves, on EVERY read -- one `meta` row -- never from the
    snapshot's detached copy (owner ruling 2026-12-14). The sweep's own
    watermark advance is deliberately discounted from the event watermark
    (`note_benign_changes`), so the detached copy's row can sit behind the
    live store's while the snapshot stays valid; rollback evaluation against
    the retained row would then trust a clock the store has already seen
    passed. A caller that HAS no live handle passes the detached store
    itself, whose row is the freshest that reader can see.
    """
    from . import job_control
    detached = snapshot["store"]
    watermark = job_control.watermark_in(live._connection)
    return {job["job_id"]: job_control.evaluate(detached._connection,
                                                job["job_id"], now,
                                                watermark=watermark)
            for job in snapshot["jobs"]}


def snapshot_mark(store, stages, job_ids):
    """The watermark one whole-store derivation beginning NOW is keyed by.

    READ BEFORE THE DERIVATION, deliberately. A commit landing while the
    derivation runs moves the live watermark past this mark, so the retained
    entry misses on its first later use and is rebuilt -- over-invalidation,
    never a stale serve. Reading the mark after the derivation would key a
    pre-commit snapshot by a post-commit mark, which is the stale serve.
    """
    if stages is not None or job_ids is not None:
        return None
    return store_watermark(store)


def retain_snapshot(store, mark, snapshot):
    """Keep one whole-store snapshot beside its pre-derivation mark.

    `snapshot` must carry no clock-derived member: the caller composes
    `controls` on its returned copy through `evaluated_controls`, never here.
    """
    if mark is not None and not snapshot.get("manual_jobs"):
        setattr(store, _SNAPSHOT, {"mark": mark, "snapshot": snapshot})
    return snapshot


def quiescent(observed):
    """Whether this bound observation can only change through a store write."""
    if type(observed) is not dict:
        return False
    if observed.get("integration") is not None:
        return False
    runtime = observed.get("runtime")
    if runtime is None:
        return observed.get("exchange") is None
    return runtime.get("execution_runtime") in QUIET_RUNTIME


class ObservationCache:
    """Per-attempt canonical observations, keyed by the control store's
    watermark.

    CARRIED BY THE SERVING COMPOSITION and discovered by name
    (`operations.observation_cache`), so a surface that composes none -- the
    read-only status objects, every fake in the tests -- keeps its exact
    previous behaviour. The cache holds no store handle a caller did not
    already hold and performs no read of its own beyond the watermark pragma.
    """

    def __init__(self, control):
        self._control = control
        self._mark = None
        self._observed = {}
        self._attached = None

    def _current(self):
        mark = connection_watermark(getattr(self._control, "_connection",
                                            None))
        if mark is None:
            return None
        if mark != self._mark:
            self._mark = mark
            self._observed = {}
        return mark

    def observed(self, stage, acquire):
        """One stage's bound observation, reused only while quiescent and
        only until the control store changes."""
        mark = self._current()
        if mark is None:
            return acquire()
        key = (stage.get("stage_id"), stage.get("episode"),
               stage.get("attempt_id"), stage.get("offer_id"))
        held = self._observed.get(key)
        if held is not None:
            return held
        observed = acquire()
        if quiescent(observed):
            self._observed[key] = observed
        return observed

    # -- the attach bookkeeping ----------------------------------------------

    def pending_attach(self):
        """`False` when the last attach already covered the current store,
        else the mark an attach beginning now should record (or `None`).

        An attach republishes the canonical state of every named live offer
        FROM THE CONTROL STORE, and the following drain applies what comes
        back. Once one attach-and-drain has completed at a watermark, a second
        at the SAME watermark republishes the same assertions to the same
        idempotent handler; it is owed again only when the store has changed.
        A surface whose watermark cannot be read attaches every time, which is
        the prior behaviour.
        """
        mark = self._current()
        if mark is not None and mark == self._attached:
            return False
        return mark

    def attach_performed(self, mark):
        """Record that an attach-and-drain completed, keyed by the mark read
        BEFORE the attach: a store that changed while the drain ran compares
        unequal on the next tick and is attached again."""
        if mark is not None:
            self._attached = mark
