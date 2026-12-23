"""The Job store: one transaction boundary and one journal.

W71875. The mechanism is the Worker Manager control store's, applied to this
leaf's own database: `transact` is the atomic boundary and `replay` is what
makes a repeated request return the FIRST outcome instead of performing it
twice. Journalling outside the transaction that did the work would let a crash
leave a mutation with no operation record, and the next sweep would do it
again -- which for a scheduler means a second offer against Work that already
has one.

WHY THIS IS A SEPARATE CLASS RATHER THAN `ControlStore` OPENED TWICE. That
class validates the manager's store KIND and creates the manager's schema, and
both are correct: adopting a database because it is "a v12 store" is exactly
the ownership-not-presence failure the manager was corrected for. So this
store carries its own kind and its own schema and refuses the manager's
database as firmly as the manager refuses this one.

WHAT IS REUSED RATHER THAN COPIED. `seal_refusal` and `revive_refusal` are the
manager's public helpers for the closed refusal pair, and the outcome they
seal is this distribution's own `ContractRefusal` either way -- so a second
implementation here would be a second chance to get the durable/ordinary split
wrong. What is NOT reused is the manager's `manager_signature`: that is the
manager's fact about whether two requests are the same request, and this store
answers the same question about a scheduler's acts. One store's identity is
not another store's, however identical the serialization looks.
"""

from ..records import read_rows

import contextlib
import json
import os
import re
import sqlite3
from urllib.parse import quote

from ..contracts import (ContractRefusal, canonical_text,
                         check_no_durable_secret, own)
from ..contracts.errors import name_value, sample_of
from ..worker_manager import boundaries
from ..worker_manager.store import (reading_refusal, revive_refusal,
                                    seal_refusal)
from . import schema
from .schema import SCHEMA, SCHEMA_VERSION, STORE_KIND, check_authority

__all__ = ["JobStore", "job_signature"]

_BUSY_TIMEOUT_MS = 5000


def fold_wal(connection, *, wait_ms=1000):
    """Checkpoint and truncate a writable connection's WAL; never raises."""
    try:
        if connection.in_transaction:
            return None
        connection.execute(f"PRAGMA busy_timeout = {int(wait_ms)}")
        return tuple(connection.execute(
            "PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
    except sqlite3.Error:
        return None
_SQLITE_BUSY = 5
_SQLITE_LOCKED = 6
_META_STORE_KIND = "store_kind"
_META_SCHEMA_VERSION = "schema_version"
# 084L (DESIGN SCH-1c storage, DEP-3a, 06C option A): the Job store versions `job export` reads, READ-ONLY, through
# `instance.read_stores`: the format the previous release wrote and this one. No other opener reads 19.
EXPORT_READABLE = (SCHEMA_VERSION - 1, SCHEMA_VERSION)


def move_exits(export_argv, export_text, load_argv=None, load_fill=()):
    """084L2 (DEP-3a; owner rules: no dead ends, commands as data): THE ONE set of exits that moves a store's Jobs to
    this release -- EXPORT_ARGV exports them (EXPORT_TEXT says by which release), then a fresh install of this
    release (no single command: the INSTALL.md guide), then `job load` on the NEW instance with that instance's own
    command: LOAD_ARGV (`tools.job_export.load_argv`, its blanks LOAD_FILL) where the caller can build it, else the
    `job load` line `job export` prints. Every refusal that names the export/install/load upgrade carries these."""
    from .. import command_line, exits
    load_text = "then load the exported Jobs with the new instance's own command"
    return [exits.exit("export", export_argv, export_text, export_argv and command_line.fill_of(export_argv)),
            exits.exit("install", None, "then install this release fresh under a new project name with the same "
                       "--team (INSTALL.md, \"Move to a later release\")"),
            exits.exit("load", load_argv, load_text if load_argv else load_text + ": the `job load` line `job export` "
                       "prints when it finishes", list(load_fill) + command_line.fill_of(load_argv or []))]
# W83781: WHICH AUTHORITY THIS STORE BELONGS TO, persisted once and immutable.
#
# It is a BINDING and not a capability. The Authority, the Worker Manager
# control store and this one remain separate files with separate owners; what
# is recorded here is a stable public identity, and holding it grants no
# session, no store path and no mutation surface. `submit` and read-only
# `status` learn exactly this and nothing else, which is what lets them keep
# constructing no Authority at all.
_META_AUTHORITY_UUID = "authority_uuid"

_SIGNATURE_MEMBERS = ("kind", "operands")


def _is_contention(failure):
    """Whether SQLite says another connection owns the needed lock.

    The low byte is the primary result code; high bits carry an extended
    reason. Free-form exception prose does not choose storage policy, and a
    failure with no structured code keeps its original identity.
    """
    code = getattr(failure, "sqlite_errorcode", None)
    if type(code) is not int:
        return False
    return code & 0xff in (_SQLITE_BUSY, _SQLITE_LOCKED)


_PUNCTUATION = re.compile(r"([(),])")
# `--` to end of line. This schema's string literals are single-quoted and
# carry no `--`, so there is nothing for it to eat but a comment.
_COMMENT = re.compile(r"--[^\n]*")


def _definition(sql):
    """One SQL definition, compared by its content rather than its spelling.

    WHITESPACE AND IDENTIFIER QUOTING ONLY. A renamed table's stored header is
    `CREATE TABLE "stages"` where an install's is `CREATE TABLE stages`, and
    the two are the same table; everything else -- columns, CHECK expressions,
    partial-index predicates -- is content and must match.

    Punctuation is spaced out before the collapse, because `meta (key TEXT` and
    `meta ( key TEXT` are one table written by two hands -- an installed schema
    and a hand-written historical fixture -- and a comparison that called those
    different would refuse a store for its typography.

    Double quotes are SQLite's IDENTIFIER quoting; string literals in this
    schema use single quotes, which are left exactly as they are, so a CHECK's
    vocabulary is compared as itself.
    """
    # COMMENTS GO FIRST, and while the newlines are still there to end them.
    # SQLite stores the definition verbatim, so `SCHEMA`'s explanation of the
    # all-three-or-none ending CHECK is part of `episodes`' recorded text and
    # a hand-written copy of the same table may have no comment at all.
    bare = _COMMENT.sub("", sql or "")
    spaced = _PUNCTUATION.sub(r" \1 ", bare.replace('"', ""))
    return " ".join(spaced.split())


def _statements(script):
    """Split a DDL script into complete statements, using SQLite's own parser.

    Splitting on semicolons would be a second SQL parser in this file, and a
    worse one.
    """
    statements = []
    pending = ""
    for line in script.split("\n"):
        pending += line + "\n"
        if sqlite3.complete_statement(pending):
            statements.append(pending.strip())
            pending = ""
    if pending.strip():
        statements.append(pending.strip())
    return statements


def job_signature(kind, operands):
    """The stable text one scheduler act's operands are compared as.

    The kind is proved here as well as at the store, because a helper that can
    build an identity the store must refuse is a helper that invites the
    caller to discover the rule by hitting it.
    """
    boundaries.text(kind, "an operation kind")
    # §13 AT THE CONSTRUCTOR rather than at the eventual write: a signature is
    # protocol identity, and a caller that received one containing a live
    # bearer already holds the leak by the time a journal walk could refuse
    # the row.
    check_no_durable_secret({"kind": kind, "operands": operands},
                            what="a job operation signature")
    return canonical_text({"kind": kind, "operands": operands})


def _recorded(value):
    """The exact text to journal for a committed result.

    Sorted keys and no insignificant whitespace: the row is compared and
    replayed, so two spellings of one document would be two answers.
    """
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      allow_nan=False)


class JobStore:
    """One Job manager's handle on one Job store."""

    def __init__(self, connection, *, authority_uuid, incarnation, clock):
        self._connection = connection
        self.authority_uuid = authority_uuid
        self.incarnation = incarnation
        self._clock = clock
        # W359719 review R18: WHICH DATABASE THIS HANDLE WAS OPENED ON.
        #
        # The same fact `ControlStore` has carried since W270664 F2, for the
        # same kind of reason. A caller composing an operation across several
        # owners has to be able to say that THIS store is the one the
        # instance it named owns -- and sharing an Authority uuid does not
        # make two deployments one instance, which is how a probe admitted
        # one instance's Job through another instance's ports. Read from the
        # connection rather than from the operand, so it is the database that
        # is actually open.
        self.database = self._path_of(connection)

    @property
    def schema_version(self):
        """The generation THIS STORE records, read off its own meta row.

        W385695: a BUILD's generation (`schema.SCHEMA_VERSION`) and a STORE's
        are different facts, and a capability that needs the newer shape needs
        the second one. Both openers refuse every store that is not at exactly
        this build's version, so an opened handle answers that version; it is
        still read off the store rather than restated from the build.
        """
        row = self._connection.execute(
            "SELECT value FROM meta WHERE key = ?",
            (_META_SCHEMA_VERSION,)).fetchone()
        return None if row is None else int(row["value"])

    # -- opening -------------------------------------------------------------

    @classmethod
    def open(cls, path, *, authority_uuid, incarnation, clock):
        """Open a Job store this build owns, or refuse without changing it.

        Every failure closes the handle. A refused open that leaked one would
        hold a lock on a store this build has just said it must not touch.

        W83781: THE AUTHORITY UUID IS REQUIRED AND IS PROVED FIRST, before the
        path is opened at all. It is the namespace every new episode identity
        is derived from, so a store opened without one would derive identities
        that are unique only within itself -- which is the collision this Work
        exists to remove, arriving one layer earlier.

        THE RULE IS THE AUTHORITY PACKAGE'S OWN, imported rather than restated.
        `check_authority_uuid` is a PREDICATE and not a capability: it opens
        nothing, reads nothing and grants nothing, and a second looser spelling
        of "32 lowercase hex" living here is exactly the drift the finding
        forbids. What this leaf still does not have is any Authority session,
        store or mutation surface, which is the separation that matters.
        """
        check_authority(authority_uuid,
                        what="the Job store's Authority binding")
        if type(path) is not str or path == "":
            raise ContractRefusal(
                "integrity", "path",
                f"the Job store needs an explicit path; there is no ambient "
                f"default, and one pointing into the checkout is exactly what "
                f"the external state root exists to prevent. This is "
                f"{name_value(path)}")
        if type(incarnation) is not str or incarnation == "":
            raise ContractRefusal(
                "integrity", "schema",
                f"a Job manager instance names its incarnation; this is "
                f"{name_value(incarnation)}")
        boundaries.capability(clock, "the Job manager's instant source")
        connection = sqlite3.connect(path, isolation_level=None,
                                     timeout=_BUSY_TIMEOUT_MS / 1000)
        try:
            connection.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
            connection.row_factory = sqlite3.Row
            if cls._objects(connection):
                cls._adopt(connection, path, authority_uuid)
            else:
                cls._initialize(connection, authority_uuid)
            cls._request_wal(connection)
            store = cls(connection, authority_uuid=authority_uuid,
                        incarnation=incarnation, clock=clock)
            store._writable = True
            # Proved after the store exists and INSIDE this handler, so a
            # clock that cannot stamp a row is found at open rather than at
            # the first journalled act -- and the connection is still closed.
            store._now()
        except BaseException:
            try:
                connection.close()
            except BaseException:
                pass
            raise
        return store

    @staticmethod
    def _objects(connection):
        return [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")]

    @classmethod
    def _adopt(cls, connection, path, authority_uuid):
        """Decide a NON-EMPTY database: ours, or refused untouched.

        The mere NAME `meta` is not permission to read `key, value` out of it:
        a foreign database that happens to reuse a generic table name is still
        a foreign database, so the probe runs inside the taxonomy rather than
        in front of it.
        """
        # NO MIGRATION ON OPEN. `_recognized` refuses every version but this
        # build's own, so an older store is refused here unchanged and carried
        # forward only by the explicit, stopped-instance converter.
        cls._recognized(connection, path)
        cls._bound(connection, path, authority_uuid)
        connection.execute("PRAGMA foreign_keys = ON")

    @classmethod
    def _recognized(cls, connection, path, readable=()):
        """Is this non-empty database one of ours, and at which schema?

        THE NONMUTATING HALF OF `_adopt`, FACTORED OUT RATHER THAN COPIED.
        W197661 review201931 asked for a read-only opener that shares
        validation "where sound without changing writable open behavior", and
        this is the part that is sound to share: it opens nothing, writes
        nothing and migrates nothing. `_adopt` calls this and then binds.

        The mere NAME `meta` is not permission to read `key, value` out of it:
        a foreign database that happens to reuse a generic table name is still
        a foreign database, so the probe runs inside the taxonomy rather than
        in front of it.
        """
        if "meta" not in cls._objects(connection):
            raise ContractRefusal(
                "integrity", "schema",
                f"the database at {name_value(path)} holds objects and none is "
                f"this Job manager's metadata, so it is not a Job store this "
                f"build owns. Nothing was changed")
        try:
            recorded = {boundaries.text(row["key"], "a persisted meta key"):
                        boundaries.text(row["value"], "a persisted meta value")
                        for row in connection.execute(
                            "SELECT key, value FROM meta")}
        except sqlite3.Error as failure:
            raise ContractRefusal(
                "integrity", "schema",
                f"the database at {name_value(path)} carries a meta table this "
                f"Job manager cannot read "
                f"({name_value(type(failure).__name__)}), so it is not a Job "
                f"store this build owns. Nothing was changed") from None
        return cls._validate(recorded, path, readable)

    @classmethod
    def open_readonly(cls, path, *, authority_uuid, incarnation, clock, readable=(SCHEMA_VERSION,)):
        """Read an existing store this build already owns; change nothing.

        W197661. WHY THIS EXISTS. `open` above is the only opener this store
        had, and it CREATES an absent store, ADOPTS or MIGRATES an existing one
        and REQUESTS WAL. Those are right for a serving manager and wrong for a
        reader: a verifier composing `stage_execution.observation_from` needs a
        Job store, and going through `open` to get one meant a read-only
        surface reached through a write-capable adapter. `ControlStore`,
        `Authority` and `IntegrationStore` all already have this counterpart;
        the Job store did not.

        WHAT IT REFUSES RATHER THAN DOES, and each is one of `open`'s powers
        deliberately withheld:

          NO CREATION. `mode=ro` cannot create, and an absent or non-regular
          path is refused before SQLite is asked, so the error names the path
          rather than a driver's spelling of it.

          NO INITIALIZATION. An empty database is a refusal. `open` would have
          written this build's whole schema into it; a reader that did so would
          manufacture the thing it claims to be reading.

          NO MIGRATION AND NO OLDER FORMAT. The recorded schema must be exactly
          this build's, as for `open`. Reading an older store is the one-time
          converter's job, not the serving engine's (owner policy 2026-12-03).
          084L: except READABLE, which `job export`'s shared opener widens to
          `EXPORT_READABLE` so an instance the previous release installed is
          exported by this one; nothing is migrated either way.

          NO WAL REQUEST. `PRAGMA journal_mode = WAL` is a write to a store
          this caller only reads.

          NO WRITABLE FALLBACK. A read that fails is a refusal; it is never
          retried with write access.

        NOT `immutable=1`. That tells SQLite the file cannot change while it is
        open, which is a promise this caller cannot make about a store a
        serving manager may hold. `mode=ro` is the honest one.

        THE AUTHORITY IS STILL PROVED, for `open`'s own reason: a store belongs
        to one Authority for its whole life, and reading one under another
        Authority's name would report somebody else's pipeline as this one's.

        W316915: AND WHAT `mode=ro` DOES NOT WITHHOLD IS SQLITE'S OWN SIDECARS.
        A read-only connection to a database in WAL mode maps the wal-index and
        CREATES the `-shm` when it is absent, so this opener is read-only over
        the DATABASE and not over the directory holding it. The owner settled
        that boundary on 2026-10-18T01:24:52Z and `v12/docs/DESIGN.md` OBS-1 now
        carries it: SQLite's ordinary sidecar and locking behaviour is
        acceptable, a status is not required to read every permission and
        WAL/sidecar configuration, and no custom snapshot reader is wanted
        merely to avoid those effects. The requirement that remains is that a
        refusal REPORT ITSELF CLEARLY -- `reading_refusal`, below.
        """
        check_authority(authority_uuid,
                        what="the Job store's Authority binding")
        if type(path) is not str or path == "":
            raise ContractRefusal(
                "integrity", "path",
                f"a read-only Job store needs an explicit path; this is "
                f"{name_value(path)}")
        if type(incarnation) is not str or incarnation == "":
            raise ContractRefusal(
                "integrity", "schema",
                f"a Job manager instance names its incarnation; this is "
                f"{name_value(incarnation)}")
        boundaries.capability(clock, "the Job manager's instant source")
        if not os.path.isfile(path):
            raise ContractRefusal(
                "refused", "precondition",
                f"a read-only Job store requires an existing regular store; "
                f"{name_value(path)} is not one, and this opener does not "
                f"create what it was asked to read")
        connection = None
        try:
            uri = "file:" + quote(os.path.abspath(path), safe="/") + "?mode=ro"
            connection = sqlite3.connect(uri, uri=True, isolation_level=None,
                                         timeout=_BUSY_TIMEOUT_MS / 1000)
            connection.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
            connection.row_factory = sqlite3.Row
            if not cls._objects(connection):
                raise ContractRefusal(
                    "refused", "precondition",
                    f"the database at {name_value(path)} is empty; a read-only "
                    f"Job store refuses it rather than initializing one")
            cls._recognized(connection, path, tuple(str(one) for one in readable))
            cls._bound(connection, path, authority_uuid)
            connection.execute("PRAGMA foreign_keys = ON")
            store = cls(connection, authority_uuid=authority_uuid,
                        incarnation=incarnation, clock=clock)
            store._now()
            return store
        except BaseException as failure:
            # EVERY FAILURE CLOSES THE HANDLE, for `open`'s reason: a refused
            # open that leaked one would hold access to a store this build has
            # just said it must not touch.
            if connection is not None:
                try:
                    connection.close()
                except BaseException:
                    pass
            if isinstance(failure, sqlite3.Error):
                # W316915: THE MANAGER'S OWN PUBLIC DIAGNOSTIC, imported for
                # the reason `seal_refusal` is. This used to report the
                # exception CLASS and nothing else, which is how the discovery
                # evidence's "OperationalError" had to be diagnosed by hand.
                raise reading_refusal("the Job store", path, failure) from None
            raise

    @staticmethod
    def _schema_shape(connection):
        """One database's objects, each as its whole normalised definition.

        The type travels with it so a table replaced by a view of the same
        name is a difference rather than a coincidence.
        """
        return {row["name"]: (row["type"], _definition(row["sql"]))
                for row in connection.execute(
                    "SELECT name, type, sql FROM sqlite_master "
                    "WHERE name NOT LIKE 'sqlite_%'")}

    @staticmethod
    def _bound(connection, path, authority_uuid):
        """Prove the store's recorded Authority is the one this open names.

        W83781. A Job store belongs to ONE Authority for its whole life: its
        episode identities are derived in that Authority's namespace, and the
        containers those identities name carry it as an immutable label. So an
        open under a different UUID is not a store this caller may use -- it is
        somebody else's pipeline, and adopting it would derive future episodes
        in a namespace the existing rows were never in.

        THE REFUSAL CHANGES NOTHING. No opener writes before this check on an
        existing store, so a wrong UUID leaves the database exactly
        as it was found -- which is what makes "refused untouched" a fact a
        reader can rely on rather than a hope.
        """
        row = connection.execute("SELECT value FROM meta WHERE key = ?",
                                 (_META_AUTHORITY_UUID,)).fetchone()
        recorded = None if row is None else boundaries.text(
            row["value"], "a persisted Authority binding")
        # W83781 review [P1]: THE PERSISTED VALUE IS OWNED AS AN AUTHORITY
        # BEFORE IT IS COMPARED AS ONE. `boundaries.text` says it is storable
        # text; it does not say it is an Authority. Without this a corrupt
        # schema-3 row reads as a valid store belonging to somebody else --
        # `refused/precondition`, which sends an operator to look for the
        # other Authority -- when what it actually is, is this store's own
        # evidence being malformed.
        if recorded is not None:
            check_authority(
                recorded,
                what=f"the Authority binding recorded at {name_value(path)}")
        if recorded is None:
            raise ContractRefusal(
                "integrity", "schema",
                f"the Job store at {name_value(path)} records no Authority "
                f"binding; this build stamps one when it creates a "
                f"store, so a store without one is state this build cannot "
                f"account for. Nothing was changed")
        if recorded != authority_uuid:
            raise ContractRefusal(
                "refused", "precondition",
                f"the Job store at {name_value(path)} belongs to Authority "
                f"{name_value(recorded)} and this open names "
                f"{name_value(authority_uuid)}; a store's episode identities "
                f"are derived in its Authority's namespace, so opening it "
                f"under another one would derive future episodes in a "
                f"namespace its existing rows were never in. Nothing was "
                f"changed")

    @staticmethod
    def _path_of(connection):
        for row in connection.execute("PRAGMA database_list"):
            if row[1] == "main":
                return row[2]
        return ""

    @staticmethod
    def _request_wal(connection):
        """Ask an owned and Authority-bound store for WAL.

        WAL is a concurrency optimization rather than schema or identity.
        SQLite may answer BUSY or LOCKED immediately when another connection
        holds access needed to change journal mode; the valid store then opens
        in its retained mode, and every later open asks again. Other storage
        failures keep their exact exception identity.
        """
        try:
            connection.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error as failure:
            if not _is_contention(failure):
                raise

    @classmethod
    def _initialize(cls, connection, authority_uuid):
        """Create the schema, or ADOPT the store another opener just created.

        Emptiness observed before the write lock answers the common case; the
        re-read inside the lock is what decides. Several manager processes may
        legitimately start against one fresh path, and resuming into the same
        `CREATE TABLE` is what that race looks like without this.
        """
        connection.execute("BEGIN IMMEDIATE")
        try:
            if cls._objects(connection):
                connection.execute("ROLLBACK")
                cls._adopt(connection, cls._path_of(connection),
                           authority_uuid)
                return
            # NOT `executescript`: it issues a COMMIT before it runs, which
            # would end the transaction this DDL has to be atomic inside.
            for statement in _statements(SCHEMA):
                connection.execute(statement)
            connection.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                (_META_STORE_KIND, STORE_KIND))
            connection.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                (_META_SCHEMA_VERSION, str(SCHEMA_VERSION)))
            # W83781: THE BINDING IS WRITTEN IN THE SAME TRANSACTION as the
            # kind and the version. A store that existed for even one instant
            # without knowing its Authority is a store something could open
            # and derive an identity from first.
            connection.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                (_META_AUTHORITY_UUID, authority_uuid))
            connection.execute("COMMIT")
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except BaseException:
                pass
            raise
        connection.execute("PRAGMA foreign_keys = ON")

    @staticmethod
    def _validate(recorded, path, readable=()):
        """Prove the store is this product's, and answer the version it is at.

        READABLE (084L): the older versions a read-only caller may read as well (`open_readonly`'s `readable`).

        KIND BEFORE VERSION: version 1 is true of several stores beside this
        one, so telling a caller their store is the wrong VERSION when it is
        the wrong PRODUCT sends them to fix the wrong thing.
        """
        kind = recorded.get(_META_STORE_KIND)
        if kind != STORE_KIND:
            raise ContractRefusal(
                "integrity", "schema",
                f"the database at {name_value(path)} is {name_value(kind)}, "
                f"not a {STORE_KIND} store; this Job manager opens its own "
                f"stores and adopts nothing. Nothing was changed")
        version = recorded.get(_META_SCHEMA_VERSION)
        # EXACTLY THIS BUILD'S VERSION, and nothing is migrated on open (owner
        # policy 2026-12-03: upgrades move forward through an explicit
        # converter, and the serving engine supports the current format only).
        if version == str(SCHEMA_VERSION) or (version in readable and version.isdigit()):
            return int(version)
        if type(version) is str and version.isdigit() \
                and 0 < int(version) < SCHEMA_VERSION:
            # 084L (DESIGN SCH-1c storage, DEP-3a): NO CONVERTER FROM AN OLDER FORMAT. A store's Jobs move by export
            # and load; this release's `job export` reads schema EXPORT_READABLE read-only (`instance.read_stores`),
            # and an older store is first converted by the release that installed it.
            from .. import command_line, exits
            older = int(version) < EXPORT_READABLE[0]
            raise exits.refusal(
                "refused", "precondition",
                f"the Job store at {name_value(path)} is schema "
                f"{name_value(version)}, an older format; this build serves "
                f"schema {SCHEMA_VERSION} only, carries no converter from it "
                f"and migrates nothing when it opens a store. Its Jobs move by "
                f"export, fresh install and load"
                + (f"; first convert it to schema {EXPORT_READABLE[0]} with the release "
                   f"that installed it" if older else "")
                + ". Nothing was changed",
                move_exits(command_line.argv(["job", "export", "--instance", command_line.instance(),
                                              "--output", "<jobs.json>"]),
                           "export its Jobs with this release, which reads the store read-only"))
        # A LATER OR UNKNOWN VERSION is not guessed across either.
        raise ContractRefusal(
            "integrity", "schema",
            f"the Job store at {name_value(path)} is schema "
            f"{name_value(version)}; this build is {SCHEMA_VERSION}, carries "
            f"no migration from that version, and does not guess across "
            f"versions. Nothing was changed")

    def close(self):
        # 02L D-ai: A WRITER FOLDS ITS WAL BEFORE IT LEAVES. SQLite removes the
        # `-wal` only when the LAST connection to close is a writer; a status
        # or TUI reader still open at that moment (`mode=ro` cannot checkpoint)
        # leaves every frame behind, and an offline conversion then finds a
        # nonempty journal. Best effort: a busy reader or a failure here never
        # replaces the close, and nothing committed is lost either way.
        if getattr(self, "_writable", False):
            fold_wal(self._connection)
        self._connection.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        self.close()
        return False

    # -- the injected instant ------------------------------------------------

    def _now(self):
        """This manager's clock, proved rather than trusted.

        Exposed through the store so an act built on it stamps its rows from
        the SAME instant source the journal does.
        """
        return boundaries.instant(self._clock(),
                                  "the configured clock's answer")

    # -- the coherent read boundary ------------------------------------------

    def holds_transaction(self):
        """Whether a transaction of THIS handle's is already open.

        W319114 (correction). PUBLIC because a derivation that goes on to read
        ANOTHER store has to be able to ask before it does. `read_snapshot`
        preserves a caller's own boundary rather than nesting or ending it,
        which is right -- but it means "the boundary is released by the time
        this returns" is true of the owning caller only. A pass that observes
        the Worker Manager therefore cannot infer from its own structure that
        no transaction is held; it has to ASK THE STORE, and DB-6 says that
        question belongs to the owner's public API rather than to a reader
        reaching into `_connection`.

        A READ TRANSACTION COUNTS. `in_transaction` is true of `BEGIN
        DEFERRED` that has read a page, and DB-1 says read transactions are
        not an escape from the rule -- so this answers the question DB-1 asks,
        not the narrower "is a write pending".

        A CLOSED HANDLE IS A TYPED REFUSAL, which is DB-6's own words. The
        driver raises `sqlite3.ProgrammingError` for this, and a caller that
        asked this distribution a question is owed this distribution's answer;
        the handle is named by its incarnation because every other name for it
        would have to be read from the connection that is gone.
        """
        try:
            return self._connection.in_transaction
        except sqlite3.ProgrammingError:
            raise ContractRefusal(
                "refused", "precondition",
                f"the Job store handle {name_value(self.incarnation)} is "
                f"closed, so it can neither be read nor say whether a "
                f"transaction is open on it; open the store again before "
                f"reading it. Nothing was read and nothing was "
                f"changed") from None

    @contextlib.contextmanager
    def read_snapshot(self):
        """One coherent read of THIS STORE's own rows, and nothing else.

        W319114. WHY A READ BOUNDARY EXISTS AT ALL when nothing here writes.
        A derivation that needs several of this store's tables used to read
        each one in its own autocommit statement, so a concurrent `submit` or
        `advance_correction` could commit BETWEEN two of them -- and the
        composed answer then described a store state that never existed. The
        measured case is a status whose stage set was read before a submission
        and whose Job set was read after it, which raised `KeyError` on the new
        stage; the same seam mixes an episode read before an advancement with
        the receipts of the one that replaced it.

        SQLite gives a read transaction a consistent view of the database for
        its whole life, so the fix is to take ONE such view rather than to
        compare timestamps or retry. `BEGIN DEFERRED` acquires nothing by
        itself, so the snapshot is taken here with one read of the schema
        page: contention then surfaces at this single point with a sentence an
        operator can act on, instead of inside whichever table happened to be
        read first.

        IT IS RELEASED BY `finally`, AND THAT IS THE POINT. DB-1 forbids
        external I/O under a transaction and DB-4 forbids calling another
        store while retaining this one's, so the only thing permitted inside
        is this database's own reads and bounded in-memory validation. Every
        caller is structured as "materialize under the boundary, release it,
        THEN observe" -- including when the observation fails, because the
        boundary is already gone by the time it is attempted.

        A CALLER ALREADY HOLDING THIS STORE'S BOUNDARY KEEPS IT. SQLite has no
        nested transactions, so beginning one here would fail and ending one
        would commit or discard somebody else's decision. Their boundary is
        already coherent, which is all this asks for.

        AND THAT IS WHY IT IS NOT ON ITS OWN AN ANSWER TO DB-1. What this
        yields under a caller's boundary is a coherent read of this database,
        and nothing more: the boundary is still open when the body returns, so
        a derivation that goes on to OBSERVE another store would observe under
        it. `projection.status` and `projection.stage_states` therefore ask
        `holds_transaction` and refuse BEFORE the first observation rather
        than relying on this contextmanager to have released anything.

        NOT A WRITE, AND USABLE ON A READ-ONLY HANDLE. The body only SELECTs
        and the boundary is ended with `ROLLBACK`, so `open_readonly`'s
        `mode=ro` connection runs it exactly as a serving manager's does.
        """
        # THE CLOSED-HANDLE CASE COMES THROUGH THE SAME QUESTION. Asking the
        # driver directly raised a raw `sqlite3.ProgrammingError` here, ahead
        # of everything below, so a caller got the driver's vocabulary for a
        # condition DB-6 names a typed refusal. `holds_transaction` is the one
        # place that answers it.
        from ..records import Records
        if isinstance(self._connection, Records) or self.holds_transaction():
            yield self
            return
        connection = self._connection
        try:
            connection.execute("BEGIN DEFERRED")
            # The statement that actually TAKES the snapshot. See above.
            connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
        except sqlite3.Error as failure:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            if _is_contention(failure):
                # THE CLOSED PAIR, and `unavailable` is the honest category: a
                # held lock is a transient fact about the file, nothing was
                # read and nothing was changed, so asking again later is safe.
                # `transport` is §9's code for a carrier that could not be
                # reached, which is what a database this process cannot get a
                # read view of is.
                raise ContractRefusal(
                    "unavailable", "transport",
                    f"the Job store at "
                    f"{name_value(self._path_of(connection))} could not be "
                    f"read coherently within "
                    f"{_BUSY_TIMEOUT_MS} ms because another connection holds "
                    f"the lock a single read view needs; nothing was changed "
                    f"and reading again later is safe") from None
            raise ContractRefusal(
                "integrity", "schema",
                f"the Job store at {name_value(self._path_of(connection))} "
                f"would not open a read view "
                f"({name_value(type(failure).__name__)}); a derivation reads "
                f"every table it composes at one moment and will not compose "
                f"one from several") from None
        try:
            yield self
        finally:
            # A READ BOUNDARY IS DISCARDED RATHER THAN COMMITTED. There is
            # nothing to keep, and `ROLLBACK` is what a `mode=ro` connection
            # can always do.
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass

    # -- the atomic boundary -------------------------------------------------

    def transact(self, operation_id, kind, signature, action, *, on_refusal=None):
        """One atomic scheduler act, journalled by its operation identity.

        `on_refusal(connection, refusal)` (02Y), when given, runs for a
        non-durable refusal AFTER the act's writes are rolled back but BEFORE
        the writer lock is released, and its writes commit: an observation of
        the refusal in decision order. If it fails, nothing is committed and
        the ORIGINAL refusal is raised.

        The collision check is made inside the transaction, because two
        managers can reach it concurrently and a read-then-write check outside
        would let both through.
        """
        boundaries.identity(operation_id, "an operation identity")
        boundaries.capability(action, "the journalled action")
        self._agreeing(kind, signature)
        found, value = self.replay(operation_id, signature, kind=kind)
        if found:
            return value
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            # RE-READ INSIDE THE LOCK. The peek above answers the sequential
            # case without taking a write lock; this is the one that decides.
            found, value = self.replay(operation_id, signature, kind=kind)
            if found:
                connection.execute("ROLLBACK")
                return value
            connection.execute("SAVEPOINT act")
            try:
                result = action(connection)
            except ContractRefusal as refusal:
                if refusal.durable:
                    # A durable refusal is itself a committed outcome, so its
                    # record must survive and the retry must REPLAY it rather
                    # than re-decide it.
                    sealed = seal_refusal(refusal)
                    connection.execute("RELEASE act")
                    self._record(operation_id, kind, signature, "refused",
                                 None, sealed)
                    connection.execute("COMMIT")
                    raise
                connection.execute("ROLLBACK TO act")
                if on_refusal is not None:
                    try:
                        on_refusal(connection, refusal)
                        connection.execute("RELEASE act")
                        connection.execute("COMMIT")
                    except BaseException:
                        # SQLite may already have rolled the whole transaction
                        # back on its own (then the savepoint is gone): undo
                        # whatever remains, and the ORIGINAL refusal stands.
                        if connection.in_transaction:
                            try:
                                connection.execute("ROLLBACK")
                            except BaseException:
                                pass
                        raise refusal from None
                    raise
                connection.execute("ROLLBACK")
                raise
            except BaseException:
                # Anything that is not a refusal is a FAULT: an operation
                # whose failure we cannot describe is not one we may record an
                # outcome for.
                connection.execute("ROLLBACK TO act")
                connection.execute("ROLLBACK")
                raise
            connection.execute("RELEASE act")
            committed = own(result, what="an operation result")
            self._record(operation_id, kind, signature, "committed",
                         _recorded(committed), None)
            connection.execute("COMMIT")
            # The COMMITTED answer, not the action's object: an exact retry
            # replays these same bytes, so the first caller and every later
            # one are told the same thing.
            return committed
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except BaseException:
                pass
            raise

    @classmethod
    def _agreeing(cls, kind, signature):
        """The signature must be one THIS BUILD COULD HAVE PRODUCED.

        The journal stores the kind and `job_signature` puts the kind inside
        the signature: two caller-controlled accounts of one fact, so they are
        compared. And agreeing is not the same as BEING one -- an indented
        spelling or an extra member is a durable identity this build cannot
        produce, which would let equivalent acts acquire different identities
        and let data outside the operand set enter replay identity.
        """
        boundaries.text(kind, "an operation kind")
        boundaries.text(signature, "an operation signature")
        try:
            parsed = json.loads(signature)
        except ValueError:
            raise ContractRefusal(
                "integrity", "schema",
                "an operation signature is the canonical text this Job "
                "manager builds from a kind and its operands") from None
        document = own(parsed, what="an operation signature")
        if type(document) is not dict \
                or tuple(sorted(document)) != _SIGNATURE_MEMBERS:
            raise ContractRefusal(
                "integrity", "schema",
                f"an operation signature carries exactly "
                f"{', '.join(_SIGNATURE_MEMBERS)}; this carries "
                f"{sample_of(sorted(document)) if type(document) is dict else name_value(parsed)}")
        if document["kind"] != kind:
            raise ContractRefusal(
                "refused", "operation-collision",
                f"the operation is submitted as {name_value(kind)} and its "
                f"signature names {name_value(document['kind'])}; one "
                f"operation has one kind, and a row recording two accounts of "
                f"it could be replayed as either")
        if signature != job_signature(document["kind"], document["operands"]):
            raise ContractRefusal(
                "integrity", "schema",
                "an operation signature is the exact canonical text this Job "
                "manager produces; a different spelling of the same document "
                "is a different durable identity")

    def replay(self, operation_id, signature, *, kind=None):
        """`(found, value)` for one operation identity.

        PRESENCE IS ITS OWN FACT: `None` also means "the committed result was
        JSON null", and effectively-once cannot be built on a value that also
        means absence.
        """
        boundaries.identity(operation_id, "an operation identity")
        row = self._operation_row(operation_id)
        if row is None:
            return (False, None)
        if row["signature"] != signature or (kind is not None
                                             and row["kind"] != kind):
            raise ContractRefusal(
                "refused", "operation-collision",
                f"operation {name_value(operation_id)} is already recorded "
                f"with a different kind or signature; reusing an id with "
                f"different operands changes nothing")
        if row["state"] == "refused":
            # The FIRST answer, reproduced. Rebuilding it as
            # `refused.precondition` would give the retry a different portable
            # meaning and a different retry policy.
            #
            # THE PUBLIC HELPER, and the second adoption it performs is
            # deliberate rather than overlooked. The manager splits this path
            # because ITS replay can carry a refusal that legitimately quotes
            # a since-forgotten bearer, and re-walking those bytes would make
            # an exact durable replay fail on the retry. No act journalled by
            # THIS store holds a secret live -- the bearer is minted, handed
            # to the deployment's delivery capability and dropped inside one
            # delegated call -- so the second walk here has nothing it could
            # wrongly refuse, and one shared implementation beats a private
            # copy that only differs in what it is allowed to see.
            raise revive_refusal(row["refusal"])
        if row["result"] is None:
            return (True, None)
        return (True, json.loads(row["result"]))

    def _record(self, operation_id, kind, signature, state, result, refusal):
        # §13: the journal is a durable surface and it is the one every
        # mutating act passes through. The WHOLE row, because the identity and
        # the kind are written by this build and the operands are not.
        check_no_durable_secret(
            {"operation_id": operation_id, "kind": kind,
             "signature": signature, "state": state, "result": result,
             "refusal": refusal},
            what="a journalled job operation")
        self._connection.execute(
            "INSERT INTO operations (operation_id, kind, signature, state, "
            "result, refusal, settled_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (operation_id, kind, signature, state, result, refusal,
             self._now()))

    def journal_within(self, connection, operation_id, kind, signature,
                       result):
        """Journal ONE committed record inside a caller's open transaction.

        W383217. A Job's control is admitted by the SAME act that admits the
        Job, so it is written on the submission's own connection rather than
        through a second `transact` that could commit without it -- or after
        it. The row is the ordinary journal row; `operation_record` and the
        kind readers answer it exactly as they answer a `transact`'s.
        """
        boundaries.identity(operation_id, "an operation identity")
        self._agreeing(kind, signature)
        if not self.holds_transaction():
            raise ContractRefusal(
                "integrity", "schema",
                f"a record journalled within an act needs the act's open "
                f"transaction; {name_value(operation_id)} was asked outside "
                f"one")
        committed = own(result, what="an operation result")
        row = {"operation_id": operation_id, "kind": kind,
               "signature": signature, "state": "committed",
               "result": _recorded(committed), "refusal": None}
        check_no_durable_secret(row, what="a journalled job operation")
        connection.execute(
            "INSERT INTO operations (operation_id, kind, signature, state, "
            "result, refusal, settled_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (operation_id, kind, signature, "committed", row["result"], None,
             self._now()))
        return committed

    def run_lineage(self):
        """Read retained conversion references and current original receipts."""
        from .reading import legacy_run_lineage, replacement_run_lineage
        with self.read_snapshot():
            current = {row['job_id']: row for row in replacement_run_lineage(self._connection, legacy_run_lineage(self._connection))}
            for held in self._connection.execute('SELECT * FROM run_lineage'):
                if current.get(held['job_id']) != dict(held):
                    raise ContractRefusal('integrity', 'schema', 'retained Run lineage differs from its original receipts')
            return [dict(row, association='bound' if row['work_id'] else 'unbound') for row in current.values()]

    def operation_record(self, operation_id):
        """The journal row as a FRESH document, or absence."""
        boundaries.identity(operation_id, "an operation identity")
        return self._operation_row(operation_id)

    def _operation_row(self, operation_id):
        """THE ONE CROSSING out of the journal table."""
        record = read_rows(self._connection, 'operations', equal=(('operation_id', operation_id),)).fetchone()
        if record is None:
            return None
        return boundaries.row(record, "a persisted job operation",
                              schema.OPERATION_COLUMNS)
