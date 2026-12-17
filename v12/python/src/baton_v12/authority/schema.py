"""The v12 Python authority's durable schema.

This is a SELF-CONTAINED store.  It is not the v11 authority, it is not the
Node v12 authority, it is not the Worker Manager control store, and it is not a
migration of any of them.  Nothing here opens `work.sqlite3` or imports
`src/baton_work/`.

What the AUTHORITY owns is fixed by §3 and the table list is the whole
argument: Work state, the per-Work contract selector, the generation counter,
the live assignment, fenced generations, the one typed gate, assignment-ending
and contract events, gate evidence, proposal and workflow receipts, and the
operation journal.  Offers, runtime attempts, quarantined output and runtime
observations are the Worker Manager control store's and are deliberately
absent -- an authority that also stored them would be answering questions it is
not authoritative for.

THE STORE KIND IS WHY THIS SCHEMA IS NOT ENOUGH ON ITS OWN.  The frozen Node
authority also calls its first schema version `1`, and both are SQLite files
holding a table called `meta`.  A version number alone therefore cannot tell
"my store, version 1" from "somebody else's store, version 1", and the failure
mode is not an error -- it is silent adoption.  So every store this module
creates records WHOSE it is before it records how old it is, and the open path
checks the kind first.
"""

__all__ = ["STORE_KIND", "SCHEMA_VERSION", "IN_PLACE_FROM", "SCHEMA", "SCHEMA_10", "SCHEMA_11", "META_STORE_KIND",
           "META_SCHEMA_VERSION", "META_AUTHORITY_UUID"]

# The marker that makes this store recognizably ours.  It names the host, the
# product and the role, because "v12" alone would still be ambiguous between
# the Node authority, this one and the manager's control store.
STORE_KIND = "baton.v12.python.authority"

# W16821 raised this from 1 to 2.  Schema 2 SEPARATES the principal from the
# endpoint address, gives Work an authority-owned effective scope, keys claim
# capacity by principal, and records the authorization decision beside the acts
# it authorized.  A schema-1 store holds none of those facts and nothing in it
# could supply them: approver ruling M33752 makes this a CLEAN INITIALIZATION
# BOUNDARY for disposable proof stores rather than a migration, and
# `store._check_compatibility` refuses the older file read-only and tells the
# operator to initialize a fresh one.
# W29400 raised this from 2 to 3 for the Work-label model: the live set, its
# append-only mutation evidence, and the inverse index the exact filters read.
# Approver ruling M33752 makes each version a CLEAN INITIALIZATION BOUNDARY for
# these disposable proof stores, so this is a version bump and not a migration
# -- which is the schema disposition W29400's own record says must be derived
# at implementation time rather than decided by its decomposition.
# W16823 raised this from 3 to 4, and NO TABLE CHANGED -- which is the whole
# reason the bump has to be argued rather than derived from a diff.  `claim`
# now answers a CLOSED RESULT: the unchanged four-part assignment, the exact
# immutable claim event, and the decision the claim was authorized under.  The
# operation journal retains a committed result whole and replays it byte for
# byte, so a schema-3 journal can hold the OLD BARE ASSIGNMENT and this build
# would hand it to a manager reading it as the new closed document -- a missing
# `decision` discovered at a member lookup rather than at the open.  Versioning
# the RESULT CONTRACT is exactly what the version is for; approver ruling
# M35002 allocates 4 as the cumulative shape after W29400's 3, and no later
# Work may lower or independently reuse it.
#
# W29400, approver ruling M35127: FIVE is the cumulative clean-initialization
# boundary after W16823's 4, and it is allocated ONCE -- here, with the
# creation pipeline it is the boundary for. A Work-label store written under 4
# has no attributable creation act and no `work-create` decision to join a
# create-time label event to, so a build that required them could not adopt
# one; the version is what says so instead of a member lookup discovering it.
#
# The disposition is clean initialization rather than migration, on M33752's
# still-current rule for this disposable proof store: 5 is not reused, not
# lowered, and not reached by upgrading a 4.
#
# W321688 raises this from 5 to 6 for the CANONICAL DOSSIER BINDING: one record
# address per Work, one Work per address, and the evidence a record cites with
# the digests that make a later resolution able to refuse honestly. A schema-5
# store holds none of those facts and nothing in it could supply them -- there is
# no column, label or convention a build could read a canonical locator out of,
# which is exactly the gap the pilot assessment recorded. So the disposition is
# again CLEAN INITIALIZATION on M33752's standing rule for these disposable proof
# stores, and `store._check_compatibility` refuses a 5 read-only and tells the
# operator to initialize a fresh one rather than guessing a locator for it.
#
# ONE THING THE IMPLEMENTER DOES NOT GET TO DECIDE, said here rather than left
# for a reader to notice: every previous bump cites an APPROVER RULING that
# allocated the number -- M33752 for 2, M35002 for 4, M35127 for 5. This claim
# allocates 6 because the binding cannot be stored without it, and the ruling for
# it is OWED rather than cited. The W321688 handoff names it as an open owner
# decision; treat a missing ruling as a reason to withhold acceptance of this
# number, not as permission to renumber it later.
#
# AND THE RETENTION CONSEQUENCE IS NOT HIDDEN. Any retained v12 authority at 5
# becomes unreadable by this build. That is the documented boundary and not a
# silent loss -- the refusal names the file, changes no byte of it, and the
# bounded recovery procedure in this Work's dossier is what an operator holding
# one is meant to follow.
#
# W385331 raises this from 6 to 7 for the DURABLE ATTRIBUTED WORK MESSAGE and
# its transition receipt: the clarification/finding request a native implementer
# yields, the reviewer answer or escalation that replies to it, and the
# separately recorded ownership effect each of those earns.
#
# WHY A RELATION AND NOT THE OPERATION JOURNAL, which is where `job_manager.
# job_control` and `job_manager.ending` put their own records and say so in as
# many words. That journal is the right home for a record selected BY ITS OWN
# DETERMINISTIC IDENTITY, which is what those two always have. A message is
# read the other way round -- "every message of this Work, in order", "the
# reply to this request", "is there a pending escalation" -- and this
# authority's `operation` table carries no kind column, so answering those
# would mean matching operation-id PREFIXES. `work_label_event`'s own [P0]
# correction is explicit that recovering a kind by probing until something
# matches "is not prefix guessing, and it is still guessing", and the same
# judgement applies to recovering a message set that way. The replay machinery
# is still the journal's: every write below goes through `_replay` exactly like
# every other transition, so a table here adds a read model and no second
# idempotency mechanism.
#
# THE NUMBER IS WITHIN ACCEPTED SCOPE AND NO SEPARATE RULING IS OWED.
# Independent review 2026-11-20T19-39-15Z (W385331): DESIGN's joined startup
# ruling targets fresh supported schemas with no migration or backward
# compatibility, and the accepted planning report M385342 classified this
# slice the same way -- so 6 -> 7 is an ordinary fresh-schema step under that
# authority. The retention consequence applies unchanged: a retained store at
# 6 becomes unreadable by this build, is refused read-only, and is not
# migrated; an instance is reinstalled rather than reopened.
SCHEMA_VERSION = 12
# Older versions this build upgrades IN PLACE (additive tables only) through
# `Store.upgrade_in_place`, and reads read-only until then. Every other
# version is refused as before.
IN_PLACE_FROM = (10, 11)

META_STORE_KIND = "store_kind"
META_SCHEMA_VERSION = "schema_version"
META_AUTHORITY_UUID = "authority_uuid"

SCHEMA = """
CREATE TABLE IF NOT EXISTS admission_permits (
    job_id TEXT PRIMARY KEY,
    instance_id TEXT NOT NULL,
    receipt TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;

-- Deployment policy.  These are configured facts shared by every Work: which
-- contracts a certified runtime profile can execute, which contract
-- transitions are permitted at all, and the pinned isolation and retention
-- clauses §10.8/§10.9 refer to.
CREATE TABLE IF NOT EXISTS certified_contract (
    contract     TEXT PRIMARY KEY,
    profile      TEXT NOT NULL,
    certified_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS contract_transition (
    from_contract TEXT NOT NULL,
    to_contract   TEXT NOT NULL,
    PRIMARY KEY (from_contract, to_contract)
) STRICT;

CREATE TABLE IF NOT EXISTS policy (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;

-- The configuration generation every authorization decision is taken under
-- (§5 of the correction boundary).  ONE ROW, enforced by the primary key
-- check: a table that could hold two generations would have no answer to
-- "which one is current".
--
-- Kept OUT of `policy`, which `set_policy` lets a deployment write freely: a
-- generation a caller could set is a generation a caller could rewind, and an
-- act's recorded provenance would then name a configuration that never
-- existed.
CREATE TABLE IF NOT EXISTS policy_generation (
    one        INTEGER PRIMARY KEY CHECK (one = 1),
    generation INTEGER NOT NULL CHECK (generation >= 1),
    bumped_at  TEXT NOT NULL
) STRICT;

-- W16821.  THE CANONICAL GLOBAL IDENTITY an act is attributed to, separate
-- from the endpoint address it was performed through.
--
-- Two tables rather than a column on `route_handler`, because the mapping is
-- MANY endpoints to ONE principal and that is the whole point: two spellings
-- of one person received two claim slots, and one spelling could not say which
-- scope and which grant authorized an act.
CREATE TABLE IF NOT EXISTS principal (
    principal_id  TEXT PRIMARY KEY,
    registered_at TEXT NOT NULL
) STRICT;

-- The deployment mapping.  The AUTHORITY owns it: a caller names an endpoint
-- and never a principal, so no operand anywhere can choose or widen the
-- identity an act is attributed to.
CREATE TABLE IF NOT EXISTS endpoint (
    participant  TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL,
    bound_at     TEXT NOT NULL,
    FOREIGN KEY (principal_id) REFERENCES principal (principal_id)
) STRICT;

-- One row per Work.  phase is the closed scheduler axis and is NULL exactly
-- when the Work is terminal; gate is the ONE typed gate v11 already displays,
-- never a second axis (§10.7).
CREATE TABLE IF NOT EXISTS work (
    work_id            TEXT PRIMARY KEY,
    route              TEXT NOT NULL,
    status             TEXT NOT NULL,
    phase              TEXT,
    outcome            TEXT,
    rationale          TEXT,
    handler            TEXT,
    contract           TEXT NOT NULL,
    generation_counter INTEGER NOT NULL DEFAULT 0,
    live_generation    INTEGER,
    gate               TEXT,
    -- W16821 item 2.  The effective scope this Work's authorizations are
    -- decided in.  NOT NULL and supplied at creation through the trusted
    -- bootstrap: the correction boundary forbids deriving it from route,
    -- repository or participant spelling, and a nullable column would be a
    -- standing invitation to derive it later "just for the rows that are
    -- missing it".
    scope              TEXT NOT NULL,
    created_at         TEXT NOT NULL
) STRICT;

-- W29400: THE LIVE LABEL SET.  One row per Work per canonical label, so the
-- set is the table rather than a parsed column, and `(work_id, label)` is the
-- uniqueness the contract calls set semantics.
--
-- NO ORDER COLUMN.  A set has no order; the projection sorts, which is what
-- makes two Works with the same labels project identically however they were
-- supplied.
CREATE TABLE IF NOT EXISTS work_label (
    work_id  TEXT NOT NULL,
    label    TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (work_id, label),
    FOREIGN KEY (work_id) REFERENCES work (work_id)
) STRICT;

-- THE INVERSE, because the filters ask "which Work carries this label" and the
-- primary key only answers the other direction.  An exact-membership predicate
-- over a missing index is a scan that gets slower as the deployment grows,
-- and this feature exists to be filtered by.
CREATE INDEX IF NOT EXISTS work_label_by_label
    ON work_label (label, work_id);

-- APPEND-ONLY MUTATION EVIDENCE.  Every EFFECTIVE addition and removal, in
-- order.  A convergent no-op writes nothing here: the contract says adding a
-- present label returns `changed:false` and fabricates no event, because an
-- event that records nothing having happened makes the history unable to say
-- what did.
--
-- The AUTHORIZATION EVIDENCE is not repeated in these columns.  W16821 owns
-- one decision shape in `authorization_decision`, keyed by the act, and this
-- journal names its act rather than carrying a second provisional spelling of
-- endpoint, principal, scope, grant and policy generation -- which is what the
-- parent record asks for in terms.
-- W29400 review [P0]: THE ACT KIND IS PERSISTED BESIDE THE ACT ID.
--
-- The first cut stored only `act_id` and recovered the kind by querying each
-- decision table in turn until one matched.  That is not prefix guessing, and
-- it is still guessing: the answer depended on which tables happened to hold a
-- row, so a kind that had no decision row was indistinguishable from an event
-- nobody could attribute.  M34988 requires the closed kind explicitly, and
-- with it the join is exact rather than a fallback chain.
CREATE TABLE IF NOT EXISTS work_label_event (
    seq      INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id  TEXT NOT NULL,
    label    TEXT NOT NULL,
    action   TEXT NOT NULL CHECK (action IN ('added', 'removed')),
    act      TEXT NOT NULL
             CHECK (act IN ('work-create', 'work-label', 'work-unlabel')),
    act_id   TEXT NOT NULL,
    at       TEXT NOT NULL
) STRICT;

-- W29400 review [P0]: ONE IMMUTABLE CREATION ACT PER WORK.
--
-- The first cut had no such relation at all.  It manufactured an
-- `AuthorizationDecision` carrying a synthetic bootstrap principal and a
-- `direct` grant, and filed it under `work-create` -- which says a capability
-- authorized the creation, and none did.  Bootstrap provenance is a DIFFERENT
-- arm of the approved cross-product, not a decision wearing invented operands.
--
-- And a Work created without labels wrote nothing at all naming both itself
-- and its creation operation, so starting from the Work the authority could
-- not recover the act that made it.  That is the relation this table is.
--
-- IMMUTABLE BY ITS OWN KEY.  One row per Work, so a second creation act for
-- one Work cannot be recorded rather than being refused after the fact; and
-- the operation identity is unique, so one act cannot be claimed by two Works.
CREATE TABLE IF NOT EXISTS work_creation (
    work_id      TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL UNIQUE,
    kind         TEXT NOT NULL CHECK (kind IN ('trusted-bootstrap',
                                               'authorized')),
    scope        TEXT NOT NULL,
    at           TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS route_handler (
    route       TEXT NOT NULL,
    participant TEXT NOT NULL,
    PRIMARY KEY (route, participant)
) STRICT;

-- Configured capabilities.  §7 names a distinct actor for the receipt
-- transitions -- verifier, rview, approv, trusted integrator -- and an
-- authorized actor holding the close capability.  Without this, one consumer
-- could publish a candidate, self-verify it, self-review it, self-approve it,
-- integrate it into the canonical target and close the Work, because the
-- receipts stored dispositions and no actor at all.
--
-- A deployment MAY grant one participant several of these: §10.12 says the four
-- receipts stay distinct even when configuration permits one participant to
-- hold more than one role.  What it may not do is leave the question unasked,
-- which is what an actorless receipt does.
--
-- W16821: THE GRANTEE IS THE PRINCIPAL, not an endpoint address.  A grant held
-- by a spelling is a grant a second spelling of the same person does not have,
-- and the deployment could not say so.
--
-- `provenance` admits the whole vocabulary the M6 resolver will need --
-- `direct`, `inherited`, `masked` -- because a durable column that could not
-- hold an inherited grant would have to be migrated to gain one.  What this
-- cut may WRITE is only `direct`, and that restriction lives in the code where
-- a case can remove it and see the suite fail; a CHECK naming one value would
-- have made "the shape admits inheritance" false.
CREATE TABLE IF NOT EXISTS capability (
    principal_id TEXT NOT NULL,
    capability   TEXT NOT NULL,
    scope        TEXT NOT NULL,
    provenance   TEXT NOT NULL CHECK (provenance IN
                   ('direct', 'inherited', 'masked')),
    granted_at   TEXT NOT NULL,
    PRIMARY KEY (principal_id, capability, scope),
    FOREIGN KEY (principal_id) REFERENCES principal (principal_id)
) STRICT;

-- Fenced generations are retained forever with their cause: §10.1 says the
-- counter is never decremented or reused, and the fence is how a late act by an
-- ended generation is refused rather than ignored.
CREATE TABLE IF NOT EXISTS fenced_generation (
    work_id    TEXT NOT NULL,
    generation INTEGER NOT NULL,
    cause      TEXT NOT NULL,
    reason     TEXT,
    fenced_at  TEXT NOT NULL,
    PRIMARY KEY (work_id, generation),
    FOREIGN KEY (work_id) REFERENCES work (work_id)
) STRICT;

-- Deployment-wide capacity (§10.2).  Making this per Work is the bug the table
-- shape forbids -- and W16821 corrects WHOSE capacity it is.
--
-- THE PRINCIPAL IS THE KEY.  One principal holds at most one live claim across
-- the whole deployment, across every endpoint address it acts through.  Keyed
-- by participant, two spellings of one person received two slots, which is a
-- capacity limit that the person it limits can opt out of by being addressed
-- differently.
--
-- The endpoint is kept BESIDE it, not dropped: the Handler, the fence and the
-- assignment identity are all still endpoint-addressed, and a slot that could
-- not say which address took it could not release the right one.
CREATE TABLE IF NOT EXISTS claim_slot (
    principal_id TEXT PRIMARY KEY,
    participant  TEXT NOT NULL,
    work_id      TEXT NOT NULL,
    generation   INTEGER,
    taken_at     TEXT NOT NULL,
    FOREIGN KEY (principal_id) REFERENCES principal (principal_id)
) STRICT;

-- The operation journal.  An identity is durably in exactly one of four states;
-- UNSUBMITTED is the absence of a row (§4).
CREATE TABLE IF NOT EXISTS operation (
    operation_id TEXT PRIMARY KEY,
    signature    TEXT NOT NULL,
    state        TEXT NOT NULL CHECK (state IN ('committed', 'refused', 'retired')),
    result       TEXT,
    detail       TEXT,
    recorded_at  TEXT NOT NULL
) STRICT;

-- W16821 item 5: THE AUTHORIZATION DECISION, IN ONE TABLE.
--
-- The first cut of this correction put four nullable columns on
-- `assignment_event` and three more on `receipt`, and review found what that
-- shape costs: `close` writes neither row, so an authorized close persisted no
-- decision at all, and every act that gained a door would have needed its own
-- copy of the same four columns.  One table, one shape, one writer.
--
-- IMMUTABLE BY ITS PRIMARY KEY.  A decision is what the authority answered at
-- the instant it authorized one act; a second write for the same act would be
-- a second answer to a question that was already decided.
--
-- `act` and `act_id` name the exact act rather than the Work: a claim is keyed
-- by the assignment event it authorized, a close by its Work, each receipt by
-- its own identity, and a durably journalled refused integration attempt by
-- its own row.  Keying a claim by Work would collide the moment a released
-- Work was claimed again.
--
-- ASSIGNMENT-DERIVED ACTS ARE NOT LISTED HERE and that is deliberate: an
-- activity, a contract event and a proposal are carried out UNDER an
-- assignment that was already authorized, so the decision they were performed
-- under is the claim's.  They join to it through the full exact assignment
-- identity rather than copying it, because two copies of one fact are two
-- things that can disagree.
CREATE TABLE IF NOT EXISTS authorization_decision (
    act               TEXT NOT NULL,
    act_id            TEXT NOT NULL,
    endpoint          TEXT NOT NULL,
    principal_id      TEXT NOT NULL,
    effective_scope   TEXT NOT NULL,
    role              TEXT NOT NULL,
    grant_provenance  TEXT NOT NULL CHECK (grant_provenance IN
                        ('direct', 'inherited', 'masked')),
    policy_generation INTEGER NOT NULL,
    decided_at        TEXT NOT NULL,
    PRIMARY KEY (act, act_id),
    FOREIGN KEY (principal_id) REFERENCES principal (principal_id)
) STRICT;

CREATE TABLE IF NOT EXISTS assignment_event (
    seq               INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id           TEXT NOT NULL,
    participant       TEXT NOT NULL,
    generation        INTEGER,
    cause             TEXT NOT NULL,
    fenced            INTEGER NOT NULL,
    reason            TEXT,
    gate              TEXT,
    phase             TEXT,
    at                TEXT NOT NULL
);

-- `claim_seq` IS THE EXACT CLAIM THIS ACT WAS CARRIED OUT UNDER.
--
-- W16821 re-review [P0]: the projection joined back to a claim by
-- `(work_id, participant, generation)` and took the newest match.  That tuple
-- distinguishes v12 claims because they mint generations -- and a v11
-- assignment has NO generation, so releasing and reclaiming through the same
-- endpoint produced two distinct claim acts with identical join fields.  The
-- second claim then became the apparent authorization of the FIRST act's
-- history, without that act or its decision row being touched.
--
-- A nullable tuple, an instant and a newest-row ordering are not an identity.
-- The assignment event's own `seq` is, and it is captured at the moment of the
-- act rather than searched for afterwards.
CREATE TABLE IF NOT EXISTS contract_event (
    seq           INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id       TEXT NOT NULL,
    from_contract TEXT NOT NULL,
    to_contract   TEXT NOT NULL,
    participant   TEXT NOT NULL,
    generation    INTEGER,
    claim_seq     INTEGER NOT NULL,
    rationale     TEXT NOT NULL,
    at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gate_evidence (
    seq      INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id  TEXT NOT NULL,
    gate     TEXT NOT NULL,
    evidence TEXT NOT NULL,
    at       TEXT NOT NULL
);

-- Canonical activity carried out under an exact assignment.  Unique on the
-- assignment plus the caller's key, so a retry is the same row.
CREATE TABLE IF NOT EXISTS activity (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id     TEXT NOT NULL,
    participant TEXT NOT NULL,
    generation  INTEGER,
    claim_seq   INTEGER NOT NULL,
    action_key  TEXT NOT NULL,
    at          TEXT NOT NULL
);

-- IFNULL, not a plain UNIQUE: SQLite treats NULLs as distinct in a unique
-- index, so a v11 assignment (which mints no generation) would insert the same
-- activity twice and the idempotency key would silently stop working.
CREATE UNIQUE INDEX IF NOT EXISTS activity_key
    ON activity (work_id, participant, IFNULL(generation, -1), action_key);

-- The immutable candidate.
--
-- §10.11 requires the receipt to bind the exact assignment AND the input,
-- policy, output, candidate-tree and target digests; §4 adds the frozen result
-- identity and its content digest.  One undifferentiated digest column bound
-- none of that, so a proposal could not say what it was built FROM.  Every
-- digest is required and every one rides the publish operation signature,
-- because later bytes are a new proposal rather than an edit to this one.
CREATE TABLE IF NOT EXISTS proposal (
    proposal_id      TEXT PRIMARY KEY,
    work_id          TEXT NOT NULL,
    participant      TEXT NOT NULL,
    generation       INTEGER,
    claim_seq        INTEGER NOT NULL,
    result_id        TEXT NOT NULL,
    result_digest    TEXT NOT NULL,
    candidate_digest TEXT NOT NULL,
    input_digest     TEXT NOT NULL,
    policy_digest    TEXT NOT NULL,
    target           TEXT NOT NULL,
    published_at     TEXT NOT NULL
) STRICT;

-- The four separately attributable IMMUTABLE receipts (§10.12).
--
-- Rows rather than columns on the proposal, because each carries its own
-- identity, its own actor, and the candidate digest and target revision it was
-- written against.  A receipt that was only a disposition string could not say
-- who attributed it or what they saw.
--
-- kind is UNIQUE per proposal: that is the immutability rule, enforced by the
-- index rather than by a check somebody can forget.
CREATE TABLE IF NOT EXISTS receipt (
    receipt_id        TEXT PRIMARY KEY,
    kind              TEXT NOT NULL CHECK (kind IN
                        ('verification', 'review', 'approval', 'integration')),
    proposal_id       TEXT NOT NULL,
    actor             TEXT NOT NULL,
    disposition       TEXT NOT NULL,
    candidate_digest  TEXT NOT NULL,
    target            TEXT NOT NULL,
    policy_generation INTEGER,
    -- W16821: `actor` stays and is the ENDPOINT that wrote this receipt --
    -- §10.12's separate attributability is about addresses a deployment
    -- configures.  Which principal that address resolved to, in which scope
    -- and by which grant is the DECISION, and it lives in
    -- `authorization_decision` keyed by this receipt's own identity rather
    -- than in three more columns here.
    recorded_at       TEXT NOT NULL,
    FOREIGN KEY (proposal_id) REFERENCES proposal (proposal_id)
) STRICT;

CREATE UNIQUE INDEX IF NOT EXISTS receipt_one_per_kind
    ON receipt (proposal_id, kind);

-- A refused integration is journalled ONCE beside the proposal and never
-- rewrites a committed receipt (§7).
-- W16821 review [P0]: a refused integration attempt is a DURABLE, separately
-- attributable act -- it journals an authorized actor and its operation
-- identity commits -- so it carries the decision that authorized it like any
-- other.  `attempt_id` is what the decision is keyed by; the autoincrement
-- `seq` is an ordering and is not an identity a second table can name
-- stably.
CREATE TABLE IF NOT EXISTS integration_attempt (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id  TEXT NOT NULL UNIQUE,
    proposal_id TEXT NOT NULL,
    actor       TEXT NOT NULL,
    reason      TEXT NOT NULL,
    target      TEXT NOT NULL,
    at          TEXT NOT NULL
);

-- W321688: THE CANONICAL DOSSIER BINDING, one per Work, and one Work per
-- locator.
--
-- WHY IT IS A RELATION AND NOT A LABEL. The pilot assessment is explicit that
-- labels are not a dossier binding: the label model is a mutable SET with
-- add/remove evidence, so a record's canonical address would be something an
-- ordinary labelling act could change or duplicate. A dossier address is
-- neither mutable nor multiple.
--
-- BOTH DIRECTIONS ARE UNIQUE, and each uniqueness answers a different question.
-- `work_id` as the primary key is "this Work has ONE canonical record", so a
-- rebinding is refused by the store rather than by a check somebody could
-- forget. `locator` UNIQUE is "this record belongs to ONE Work", which is the
-- collision the flat set has to refuse now that names no longer nest under a
-- parent to disambiguate them.
--
-- `operation_id` UNIQUE is the same rule `work_creation` carries: one act
-- cannot be claimed by two bindings, so an exact retry replays and a reused
-- identity with different operands is refused by the journal above it.
--
-- NO ROUTE, PHASE, PARENT OR CAMPAIGN COLUMN, deliberately. W39435's direction
-- is that relationships live in authority state and never in the record's
-- address; a column here naming one would be the beginning of deriving the
-- address from it again.
CREATE TABLE IF NOT EXISTS work_dossier (
    work_id      TEXT PRIMARY KEY,
    locator      TEXT NOT NULL UNIQUE,
    operation_id TEXT NOT NULL UNIQUE,
    bound_at     TEXT NOT NULL,
    FOREIGN KEY (work_id) REFERENCES work (work_id)
) STRICT;

-- THE EVIDENCE A DOSSIER CITES, by relative reference and digest.
--
-- THE DIGEST IS NOT OPTIONAL, and that is what makes a later resolution able to
-- refuse honestly. A reference alone can only establish that some file has that
-- name; the acceptance asks for a refusal when cited evidence is ABSENT or has
-- CHANGED, and only a recorded digest can tell those apart from a successful
-- read.
--
-- APPEND-ONLY BY ITS KEY, per (work_id, reference). Recording the same
-- reference with the same digest replays through the operation journal;
-- recording the same reference with a DIFFERENT digest is a refusal, because an
-- authority that silently accepted the second one would have let a record's
-- evidence be rewritten without saying so.
--
-- THIS AUTHORITY NEVER OPENS THESE FILES. It stores what a record cites; a
-- resolver outside the store joins them to a materialization root and compares
-- digests, which keeps filesystem I/O out of every authority transaction.
CREATE TABLE IF NOT EXISTS work_dossier_evidence (
    work_id     TEXT NOT NULL,
    reference   TEXT NOT NULL,
    digest      TEXT NOT NULL,
    act_id      TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (work_id, reference),
    FOREIGN KEY (work_id) REFERENCES work_dossier (work_id)
) STRICT;

-- W385331: THE DURABLE ATTRIBUTED WORK MESSAGE.
--
-- One row per message: the clarification or within-scope finding request a
-- native implementer yields, the reviewer response that replies to it, and the
-- single escalation a reviewer that cannot resolve one records for the
-- configured decision recipient.
--
-- EVERY ATTRIBUTION COLUMN IS THE AUTHORITY'S, NOT THE MESSAGE'S. `author` is
-- the endpoint of the assignment the message was carried out under and
-- `claim_seq` names the exact claim event that authorized it -- the same pair
-- `activity` and `proposal` carry, and for the same reason: a
-- worker-supplied author identity cannot substitute for assignment
-- attribution, so there is nowhere in this table for a worker to put one.
-- WHICH principal that endpoint resolved to, in which scope and by which
-- grant is the DECISION, and it lives in `authorization_decision` keyed by
-- this message's own identity rather than in four more columns here.
--
-- `handoff_digest` IS THE BODY'S IDENTITY and `body` is the retained document.
-- Both, because the digest is what a reply BINDS to and the document is what a
-- human or an agent READS BACK; a store holding only the digest could prove a
-- reply was about this request and could not say what the request was.
--
-- `task_digest` AND `checkpoint_ref`/`continuation_digest` ARE WHAT MAKE A
-- CONTINUATION THE SAME TASK. A clarification preserves the admitted task and
-- specification digest, and the exact retained checkpoint; a response that
-- named another one would be answering a different question.
--
-- `destination` IS THE PERMITTED RECIPIENT this message was authenticated
-- against. Recorded rather than re-derived, because the configured routing can
-- move and a committed message is a fact about the configuration it was
-- admitted under.
--
-- NO READ CURSOR, NO SEEN FLAG AND NO ACKNOWLEDGEMENT COLUMN, deliberately: a
-- read receipt is not a prerequisite for progress, and a column for one is how
-- it becomes one.
CREATE TABLE IF NOT EXISTS work_message (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id          TEXT NOT NULL UNIQUE,
    work_id             TEXT NOT NULL,
    job_id              TEXT NOT NULL,
    author              TEXT NOT NULL,
    generation          INTEGER,
    claim_seq           INTEGER NOT NULL,
    kind                TEXT NOT NULL CHECK (kind IN
                          ('clarification-request', 'finding-request',
                           'response', 'escalation')),
    body                TEXT NOT NULL,
    handoff_digest      TEXT NOT NULL,
    reply_to            TEXT,
    checkpoint_ref      TEXT,
    continuation_digest TEXT,
    task_digest         TEXT NOT NULL,
    destination         TEXT NOT NULL,
    operation_id        TEXT NOT NULL UNIQUE,
    recorded_at         TEXT NOT NULL,
    FOREIGN KEY (work_id) REFERENCES work (work_id),
    FOREIGN KEY (reply_to) REFERENCES work_message (message_id)
) STRICT;

-- THE INVERSE READS, because the questions this table exists to answer are
-- "every message of this Work, in order" and "what replied to this request".
CREATE INDEX IF NOT EXISTS work_message_by_work
    ON work_message (work_id, seq);

-- ONE REPLY PER REQUEST, enforced by the index rather than by a check somebody
-- can forget. A second answer to one question is two answers, which is exactly
-- the ambiguity the escalation arm exists for -- and a partial unique index is
-- what lets the requests themselves carry NULL here.
CREATE UNIQUE INDEX IF NOT EXISTS work_message_one_reply
    ON work_message (reply_to) WHERE reply_to IS NOT NULL;

-- W385331: THE SEPARATE TRANSITION RECEIPT FOR A MESSAGE'S OWNERSHIP EFFECT.
--
-- A message is text and text never transfers ownership. What a message can
-- EARN is one bounded effect: a resolved continuation of the same admitted
-- task, or a hold for the configured decision recipient. That effect is
-- recorded HERE, separately, so a reader can never mistake the existence of a
-- message for the effect it earned -- which is the same separation §10.12
-- draws between a disposition and a receipt.
--
-- IMMUTABLE BY ITS OWN KEY. One effect per message, so a second effect for one
-- message cannot be recorded rather than being refused after the fact; and the
-- operation identity is unique, so one act cannot be claimed by two messages.
CREATE TABLE IF NOT EXISTS work_message_transition (
    message_id   TEXT PRIMARY KEY,
    work_id      TEXT NOT NULL,
    effect       TEXT NOT NULL CHECK (effect IN ('continuation', 'held')),
    detail       TEXT NOT NULL,
    operation_id TEXT NOT NULL UNIQUE,
    recorded_at  TEXT NOT NULL,
    FOREIGN KEY (message_id) REFERENCES work_message (message_id),
    FOREIGN KEY (work_id) REFERENCES work (work_id)
) STRICT;
"""

# Additive catalog extension of schema 7. Existing Work/operation contracts are
# unchanged. Writable open installs empty tables; old read-only stores remain
# readable and report an empty catalog. No backfill or live migration is implied.
SCHEMA += """
CREATE TABLE IF NOT EXISTS catalog_team (
    team_uuid TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    registration_operation TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS catalog_project (
    project_uuid TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    team_uuid TEXT NOT NULL REFERENCES catalog_team(team_uuid),
    source TEXT NOT NULL,
    registration_operation TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS catalog_event (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    project_uuid TEXT NOT NULL REFERENCES catalog_project(project_uuid),
    operation_id TEXT NOT NULL UNIQUE,
    receipt TEXT NOT NULL
);
"""

# Immutable ordinary-creation association; no legacy backfill.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_project (
    work_id TEXT PRIMARY KEY REFERENCES work(work_id),
    job_id TEXT NOT NULL UNIQUE,
    project_uuid TEXT NOT NULL REFERENCES catalog_project(project_uuid),
    receipt TEXT NOT NULL
);
"""

# Captures have no Job binding. Do not reinterpret historical work_project rows.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_capture (
    work_id TEXT PRIMARY KEY REFERENCES work(work_id),
    project_uuid TEXT NOT NULL REFERENCES catalog_project(project_uuid),
    operation_id TEXT NOT NULL UNIQUE,
    receipt TEXT NOT NULL
);
"""

# One permanent first-start winner per captured Work.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_job_selection (
    work_id TEXT PRIMARY KEY REFERENCES work_capture(work_id),
    job_id TEXT NOT NULL UNIQUE,
    receipt TEXT NOT NULL,
    activation TEXT
);
"""

# Ordering edges retain removals; existing capture and selection receipts stay intact.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_prerequisite (
    edge_id TEXT PRIMARY KEY,
    dependent TEXT NOT NULL REFERENCES work_capture(work_id),
    prerequisite TEXT NOT NULL REFERENCES work_capture(work_id),
    receipt TEXT NOT NULL,
    removal TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS work_prerequisite_active ON work_prerequisite(dependent, prerequisite) WHERE removal IS NULL;
"""

# Issued compact references and historical aliases remain immutable. Current
# index references live in work_short_id below; writable open backfills them.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_display (
    work_id TEXT PRIMARY KEY REFERENCES work(work_id),
    display_id TEXT NOT NULL UNIQUE,
    at TEXT NOT NULL
);
"""

# Operator annotations carried BY a Work from capture: named discussion
# threads with ordered posts, and key=value tags. All of it is archive
# metadata like `work_label`: no row here nominates, schedules, reopens or
# re-authorizes anything, and nomination neither copies nor reattaches it --
# the Work ID is the key and nomination keeps the Work row.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_thread (
    work_id TEXT NOT NULL REFERENCES work(work_id),
    thread TEXT NOT NULL,
    opened_by TEXT NOT NULL,
    operation_id TEXT NOT NULL UNIQUE,
    opened_at TEXT NOT NULL,
    PRIMARY KEY (work_id, thread)
);
CREATE TABLE IF NOT EXISTS work_discussion (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id TEXT NOT NULL,
    thread TEXT NOT NULL,
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    operation_id TEXT NOT NULL UNIQUE,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (work_id, thread) REFERENCES work_thread (work_id, thread)
);
CREATE INDEX IF NOT EXISTS work_discussion_by_thread ON work_discussion (work_id, thread, seq);
CREATE TABLE IF NOT EXISTS work_tag (
    work_id TEXT NOT NULL REFERENCES work(work_id),
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (work_id, key)
);
"""

# Stable three-character index reference; work_display retains issued aliases.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_short_id (
    work_id TEXT PRIMARY KEY REFERENCES work(work_id),
    display_id TEXT NOT NULL UNIQUE CHECK(length(display_id) = 3)
);
"""

# Job/Run history references original receipts; it never changes their wire nouns.
RUN_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS work_run_history (
    work_id TEXT NOT NULL REFERENCES work(work_id),
    revision INTEGER NOT NULL CHECK(revision > 0),
    job_id TEXT NOT NULL UNIQUE,
    predecessor TEXT,
    operation_id TEXT NOT NULL,
    operands_digest TEXT NOT NULL,
    receipt_store TEXT NOT NULL CHECK(receipt_store IN ('authority', 'job')),
    receipt TEXT NOT NULL,
    disposition TEXT NOT NULL,
    PRIMARY KEY(work_id, revision),
    UNIQUE(work_id, job_id)
);
CREATE TABLE IF NOT EXISTS work_run_state (
    work_id TEXT PRIMARY KEY REFERENCES work(work_id),
    revision INTEGER NOT NULL CHECK(revision > 0),
    selected_job_id TEXT NOT NULL,
    acting_job_id TEXT,
    satisfying_job_id TEXT,
    done_receipt TEXT,
    FOREIGN KEY(work_id, selected_job_id) REFERENCES work_run_history(work_id, job_id),
    FOREIGN KEY(work_id, acting_job_id) REFERENCES work_run_history(work_id, job_id),
    FOREIGN KEY(work_id, satisfying_job_id) REFERENCES work_run_history(work_id, job_id),
    CHECK((satisfying_job_id IS NULL) = (done_receipt IS NULL))
);
"""
SCHEMA += RUN_HISTORY_SCHEMA

# Schema 10 exactly, for the 9 -> 10 converter (tools/authority_conversion.py),
# whose source and target shapes predate schema 11.
SCHEMA_10 = SCHEMA

# SCHEMA 11 (Job 015, owner ruling 2026-12-15): append-only title/objective
# revisions after capture (revision 1 is the capture receipt itself); rows are
# never updated or deleted. The bump is what refuses a rollback: a runtime
# older than 015 would read only the capture and nominate revision-1 text, so
# it must not open this store. 10 -> 11 adds this one table and nothing else,
# so `instance upgrade-runtime` (and `just deploy`, which runs it) migrates it
# in place under the write lock: `IN_PLACE_FROM`, `Store.upgrade_in_place`.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_objective_revision (
    work_id TEXT NOT NULL REFERENCES work_capture(work_id),
    revision INTEGER NOT NULL CHECK(revision > 1),
    operation_id TEXT NOT NULL UNIQUE,
    receipt TEXT NOT NULL,
    PRIMARY KEY (work_id, revision)
);
"""

# Schema 11 exactly, for tests that stand up an older store in place.
SCHEMA_11 = SCHEMA

# SCHEMA 12 (Job 05N, owner rulings 2026-12-16): a Job's progress status,
# append-only so every status is kept; the latest row is the current one.
# `attested_by` is the authenticated owner who vouched for a status recorded
# as another participant (`job progress --as`), NULL when the owner is the
# author. 11 -> 12 adds this table and its index and nothing else; like
# 10 -> 11 it happens only through `instance upgrade-runtime` (`IN_PLACE_FROM`,
# `Store.upgrade_in_place`), never as a side effect of an open, and the bump
# refuses a rollback to a runtime that does not know the table.
SCHEMA += """
CREATE TABLE IF NOT EXISTS work_progress (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id TEXT NOT NULL REFERENCES work(work_id),
    author TEXT NOT NULL,
    attested_by TEXT,
    body TEXT NOT NULL,
    operation_id TEXT NOT NULL UNIQUE,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS work_progress_by_work ON work_progress (work_id, seq);
"""
