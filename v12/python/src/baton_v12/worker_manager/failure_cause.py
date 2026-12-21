"""W333486 -- WHO ORDERED THIS RUNTIME STOPPED, under which operation, and what happened.

THE GAP THIS CLOSES, and it is a composition gap rather than a missing fact.
Every half already has an owner: `tokens.token_of` answers the token axis,
`tokens` journals `resource-token.revoked` and `resource-token.returned` with
the store's own `settled_at`, the attempt row carries `execution_runtime`,
`cleanup`, `observed_at`, `activity_bytes` and `activity_at`, and
`attempts.attempt_start_failure_of` / `attempt_preparation_failure_of` answer
the two pre-execution endings. What NO record carried and no reader composed
is the causal/operation/outcome triple: WHICH component ordered THIS exact
runtime stopped, under WHICH operation identity, with WHAT engine outcome, and
whether cessation was ESTABLISHED.

THREE RULES THIS MODULE IS BUILT ON, each of them a correction somebody paid
for:

1. THE RUNTIME IDENTITY COMES FROM THE TOKEN, NOT THE ATTEMPT ROW.
   `intake.reclaim_expired_resource` takes `runtime_id = overdue["container"]`
   and substitutes it into the attempt row before deriving its correlation id,
   because a governed launch BINDS a container before the attempt attaches it
   -- so `attempt["runtime_id"]` can be `None` while a real writer exists.
   `_token_bound` resolves it the same way and every reader here re-proves it.

2. INTENT IS NOT OUTCOME, AND OUTCOME IS NOT CESSATION. Three separate things.
   The intent is durable BEFORE the engine is asked, so a crash between an
   effect and any later record cannot lose the fact that this manager ordered
   this exact container stopped. The outcome is its own record. And within the
   outcome, a KNOWN TYPED STOP FAILURE is carried beside an EXPLICITLY UNKNOWN
   cessation, because reducing both to "no termination evidence" throws away
   the half the manager actually knows.

3. A REPLAYED RECLAIM MAY ISSUE NO EFFECT AT ALL, and the record must say so.
   `intake` guards the stop with `before not in ("absent", "quiescent")` and
   the removal with `before != "absent"` -- two DIFFERENT tests. Only an exact
   absence skips both; a quiescent container still exists, still holds its
   mounts, and is still removed. So `effects` names what this pass actually
   ordered rather than what the act is for.

W341357 ITEM 4 -- THE PUBLISHED PRODUCER SHAPE AND READ API, in one place
because the parent composes ordinary status and the shareable report over
exactly this and must not re-derive any of it:

  VERSION      `DIAGNOSTIC_SCHEMA` is the emitted `schema` member;
               `READ_SCHEMAS` is what this build's readers accept. An
               unsupported version is REFUSED (`refused/unsupported-version`)
               rather than read as though it agreed.
  DOCUMENTS    `ATTEMPT_CESSATION_INTENT` and `ATTEMPT_CESSATION_OUTCOME` in
               `documents` are the two durable member sets. Both are closed
               and neither has a member prose could ride.
  WRITERS      `ensure_cessation_intent` (RAISES -- durable or no effect),
               `record_cessation_outcome` (never raises, reports).
  RECORD READS `attempt_cessation_intent_of`, `attempt_cessation_outcome_of`
               (the chain tip, with `superseded`), `token_bound_runtime`.
  COMPOSITION  `attempt_failure_cause_of` -> the versioned document. EVERY
               leaf is a wrapper; `decode` is the ONE decoder.
  ANSWER       `answer_of` -> one of `ANSWERS`: `unknown`,
               `known-typed-outcome`, `intent-only`, `ceased`. FOUR, not
               three: `intent-only` is the crash case the durable intent
               exists for and is not `unknown`. `ANSWER_OF_OUTCOME` publishes
               the per-outcome mapping so no reader recomputes it.
  ABSENCES     `absent_of` -> which records this document positively says are
               not there, answerable beside a known cause as well.
  DECLARED     `declaration_of` -> W385424's SEPARATE axis: what the WORKER
               said its turn was and what this manager sealed of it. Not one
               of the four answers and never folded into `cause`, because a
               worker declaring itself unable is not a cessation anybody
               ordered. See the section above `attempt_failure_cause_of`.
  BOUNDS       `CAUSE_MEMBERS` allowlists the composed cause; `FIELD_BOUND`
               bounds every emitted string. No credential, environment value,
               private transcript, provider text or exception repr is emitted,
               and EVERY READ MUTATES NOTHING.

AND NOTHING HERE INFERS A CESSATION. `review-333812` fixes the semantics: an
exact correlated positive runtime observation can prove cessation; an intent
cannot, and neither can an uncorrelated absence. A historical attempt carrying
none of these records reaches `unknown` and the reader NAMES which records are
absent, because a cause is never manufactured retrospectively.
"""

import json
import os
import stat
from urllib.parse import unquote, urlsplit

from ..contracts import ContractRefusal, check_no_durable_secret, digest, digest_of_bytes
from ..contracts.errors import name_value
from . import attempts as _attempts
from . import boundaries, documents, manifests, output, schema, tokens
from .store import manager_signature

__all__ = ["COMPONENTS", "OUTCOMES", "CESSATION", "EFFECTS",
           "DIAGNOSTIC_SCHEMA", "OUTCOME_REVISIONS",
           "cessation_intent_operation_id", "cessation_outcome_operation_id",
           "ensure_cessation_intent",
           "record_and_raise_cessation_intent",
           "record_and_raise_cessation_outcome",
           "record_cessation_outcome",
           "attempt_cessation_intent_of", "attempt_cessation_outcome_of",
           "attempt_failure_cause_of", "token_bound_runtime",
           "DEGRADED", "recording_degraded",
           # W341357 R1/R2: THE OBSERVATION COORDINATE a redelivery names,
           # and the ONE NAME a recording degradation is carried under on
           # every acting result and every acting refusal.
           "THE_CURRENT_ACCOUNT",
           "DEGRADATION_MEMBER", "carry_degradation", "degradation_of",
           # W341357 item 4: THE PUBLISHED READ API. The parent composes
           # ordinary status and the shareable report over exactly these, so
           # they are exported rather than left for a reader to re-derive --
           # a second decoder would be a second answer to "is this member
           # known", which is the mistake the wrapper rule exists to stop.
           "READ_SCHEMAS", "ANSWERS", "ANSWER_OF_OUTCOME",
           "CAUSE_MEMBERS", "PREPARATION_CAUSE_MEMBERS", "FIELD_BOUND",
           "decode", "answer_of", "absent_of",
           # W385424: THE WORKER'S OWN DECLARED ENDING, which is a DIFFERENT
           # AXIS from the cessation the four answers are about. Exported for
           # the same reason the cessation read API is: ordinary status and
           # the operator report both read it, and a second decoder would be
           # a second answer to "what did the worker say".
           "WORKER_DECLARATION_MEMBERS", "DECLARED_ENDINGS",
           "DECLARED_FAILURE_REASONS", "DECLARED_BOUND_SOURCES",
           "RETAINED_RESULT_SCHEMAS", "RETAINED_RESULT_PATH",
           "declaration_of", "review_report_of"]

# W333486 review340349 item 2: THE ONE OWNED, VERSIONED DIAGNOSTIC SHAPE, and
# it is one shape on all THREE sides -- this producer, the ordinary versioned
# status document, and the shareable report. The rule is uniform and has no
# exceptions: EVERY LEAF FACT IN THE DIAGNOSTIC IS A WRAPPER, either
# `{"known": true, "value": ..., "source": ...}` or `{"known": false,
# "value": null, "why": ...}`. Nothing in it is a bare scalar.
#
# WHY A WRAPPER EVERYWHERE RATHER THAN SCALARS WITH PROVENANCE BESIDE THEM.
# Both were defensible and TWO DIFFERENT ANSWERS WAS NOT: the rejected
# candidate wrapped the execution and token facts and left the causal ones
# bare, so the report's scalar member list reported a recorded KNOWN value as
# UNKNOWN. One rule means the report decodes every member through one
# function, and the thing the wrapper is FOR survives: a known zero is not a
# missing count, and an unknown still names what is absent.
DIAGNOSTIC_SCHEMA = "baton.v12.attempt-failure-cause/1"

# How far a supersession chain is read before this manager refuses to walk
# further. Bounded because a reader must not become unbounded work; sixteen
# distinct typed observations of one component's one generation is already far
# past anything the acting paths can produce.
OUTCOME_REVISIONS = 16

# W341357 item 4: THE DOCUMENT VERSIONS THIS READER SUPPORTS, and an
# unsupported one is REFUSED rather than silently accepted. A newer producer
# must not satisfy an older reader by accident: the member set and the meaning
# of `cause` are part of the version, so reading an unrecognised shape through
# this decoder would report somebody else's facts under this contract's name.
READ_SCHEMAS = (DIAGNOSTIC_SCHEMA,)

# FOUR ANSWERS AND NOT THREE. The distinction that keeps being lost is the
# third one: an attempt whose cessation this manager ORDERED and whose outcome
# was never recorded is not the same as an attempt nobody ordered stopped.
# That is the crash case the durable intent exists for, and collapsing it into
# `unknown` throws away the one fact the intent was written to preserve.
ANSWERS = (
    # No component recorded ordering a cessation and no start or preparation
    # failure is recorded either. The answer NAMES which records are absent.
    "unknown",
    # An outcome record exists, it carries a TYPED outcome, and the cessation
    # it establishes is `unknown`. This is the read contract's "known typed
    # failure": the manager knows WHAT went wrong, or at least what it asked
    # for, and does NOT know whether the runtime ceased. `stop-failed` and
    # `ordered` both land here because that is the fact they share; a reader
    # that needs to tell them apart reads `cause["outcome"]`, which is exactly
    # where the typed vocabulary lives.
    "known-typed-outcome",
    # An intent is durable and NO outcome was ever recorded. The manager
    # ordered this exact container stopped; what happened is unrecorded.
    # Inferring a stop from this would be inferring an effect from an intent.
    "intent-only",
    # Cessation POSITIVELY established by an exact correlated observation --
    # `absent`, `quiescent`, or the two-fact `quiescent-or-absent`.
    "ceased",
)


# THE CLOSED MEMBER SET OF A COMPOSED CAUSE. Allowlisted, so a producer that
# grew a member a reader does not own is caught by a case rather than
# published. Every one of these is an identity, a typed token from a closed
# vocabulary, a count or a boolean.
CAUSE_MEMBERS = ("component", "operation_id", "outcome", "cessation",
                 "correlation_id", "runtime_id", "effects", "category",
                 "code", "superseded", "intent_recorded")
# Job 031: A PREPARATION CAUSE carries the cessation members (so every reader
# of a cause reads one shape) plus the refusal's own typed kind and bounded,
# secret-checked message.
PREPARATION_CAUSE_MEMBERS = CAUSE_MEMBERS + ("kind", "message")

# EVERY EMITTED STRING IS BOUNDED. Nothing here composes a value out of
# somebody else's text, so this is a backstop rather than a truncation point:
# a case walks the whole document and refuses anything longer, which is how a
# member that started carrying prose is found before it ships.
FIELD_BOUND = 512


def decode(member):
    """One wrapped leaf as `(known, value)`, and NOTHING ELSE IS A LEAF.

    The wrapper rule has no exceptions, so a bare scalar reaching here is a
    producer defect and is refused rather than guessed at. A reader that fell
    back to "treat it as the value" would report an unknown as a known, which
    is the exact mistake the rejected candidate's report made.

    A KNOWN ZERO IS A KNOWN ZERO. `decode` answers `(True, 0)` for an observed
    zero and `(False, None)` for an absence, and the caller branches on the
    first member rather than on the truthiness of the second.
    """
    if not isinstance(member, dict) or "known" not in member \
            or not isinstance(member["known"], bool):
        raise ContractRefusal(
            "integrity", "schema",
            f"a diagnostic member is {name_value(member)}; every leaf fact in "
            f"{DIAGNOSTIC_SCHEMA} is a wrapper carrying `known` and either a "
            f"`value` with its `source` or a `why`")
    if member["known"]:
        if not member.get("source"):
            raise ContractRefusal(
                "integrity", "schema",
                "a known diagnostic member names no source; a fact without "
                "its owner is a fact nobody can check")
        return True, member["value"]
    if not member.get("why"):
        raise ContractRefusal(
            "integrity", "schema",
            "an unknown diagnostic member names no reason; an unknown that "
            "does not say what is absent is not an answer")
    return False, member["value"]


def _supported(document):
    """The version gate, and an unsupported version is NOT silently accepted."""
    if not isinstance(document, dict):
        raise ContractRefusal(
            "integrity", "schema",
            f"a composed cause is {name_value(document)}; this reader decodes "
            f"a {DIAGNOSTIC_SCHEMA} document")
    found = document.get("schema")
    if found not in READ_SCHEMAS:
        raise ContractRefusal(
            "refused", "unsupported-version",
            f"this diagnostic document names schema {name_value(found)} and "
            f"this reader supports {', '.join(READ_SCHEMAS)}; a document whose "
            f"shape this build does not own is refused rather than read as "
            f"though it agreed")
    return document


def answer_of(document):
    """WHICH OF THE FOUR ANSWERS a composed cause is, and the version is proved first.

    W341357 item 4. `unknown`, `known-typed-outcome`, `intent-only` and
    `ceased` are four different facts, and the parent's ordinary status and
    report branch on exactly this. Deriving it here rather than in each reader
    means the four cannot become three in one of them.

    AN OLDER RECORD THAT HONESTLY LACKS DIAGNOSTICS READS `unknown`, and
    `absent_of` names which records are missing. That is a bounded answer
    about an absence, not a manufactured cause.
    """
    _supported(document)
    cause = document.get("cause")
    if cause is None:
        return "unknown"
    _known, outcome = decode(cause["outcome"])
    answer = ANSWER_OF_OUTCOME.get(outcome)
    if answer is None:
        raise ContractRefusal(
            "integrity", "schema",
            f"a composed cause names outcome {name_value(outcome)}, which "
            f"this build maps to no answer; the typed outcomes are "
            f"{', '.join(sorted(ANSWER_OF_OUTCOME))}")
    return answer


def absent_of(document):
    """The records this document positively says are NOT there.

    Always answerable, including beside a known cause: an unknown cause is not
    an unknown everything, and a cause that IS known can still sit beside a
    revocation nobody journalled.
    """
    _supported(document)
    return tuple(document.get("absent_records") or ())



# THE COMPONENTS THAT ORDER A CESSATION. Three, and cancellation is here for
# the reason `attempts._order_quiescence` exists at all: an Authority-fenced
# cancellation can stop a runtime, and a composed cause that only knew about
# expiry reclaim would report `unknown` for an attempt cancellation ended.
COMPONENTS = ("expiry-reclaim", "settlement", "cancellation")

# WHAT A PASS MAY ACTUALLY ORDER. Named rather than summarized -- see rule 3.
EFFECTS = ("revoke", "stop", "remove", "agent-cancel")

# THE TYPED OUTCOME VOCABULARY. Every member is a distinct fact and none of
# them is reducible to another.
OUTCOMES = {
    # Cessation POSITIVELY established by an exact correlated observation of
    # the runtime this record names. `absent` and `quiescent` are NOT the same
    # fact and do not share a member: a quiescent container still exists.
    "ceased-absent": "absent",
    "ceased-quiescent": "quiescent",
    # A KNOWN TYPED STOP OR ENGINE FAILURE -- refused, timed out, or could not
    # be asked. The manager knows what went wrong and does NOT know whether
    # the runtime ceased.
    "stop-failed": "unknown",
    "engine-unavailable": "unknown",
    "engine-timeout": "unknown",
    # The effect crossed and what exists now could not be established.
    "uncertain-observation": "unknown",
    # The token and the attempt name different runtimes -- what both the
    # reclaim and the cancellation path raise as `identity-mismatch`.
    "identity-mismatch": "unknown",
    # The act may or may not have crossed.
    "lost-reply": "unknown",
    # (c) The token-bound runtime ceased and the attempt's own attachment or
    # activation remains unresolved. TWO facts, carried without collapsing.
    "held-attachment-unresolved": "quiescent-or-absent",
    # (d) Cancellation holds the Authority fence and no identity resolved.
    "fenced-not-ordered": "unknown",
    # The entitlement was withdrawn and NO runtime identity resolved, so there
    # was nothing to order stopped. Distinct from `fenced-not-ordered`, which
    # is cancellation's fence; this one is expiry's, with no fence at all.
    # Unresolved is not absent: a launch may have crossed and its reply been
    # lost, so a container this manager cannot name may be running right now.
    "no-identity-resolved": "unknown",
    # The order crossed and the engine accepted it; nothing is yet observed.
    "ordered": "unknown",
}

# What a record may say about CESSATION, separately from its outcome.
CESSATION = ("absent", "quiescent", "quiescent-or-absent", "unknown")

# WHICH ANSWER EACH TYPED OUTCOME REACHES, published rather than recomputed by
# every reader. Derived from `OUTCOMES` so the two cannot drift: a cessation
# this manager established reads `ceased`, and everything else is a typed
# outcome whose cessation is unknown.
ANSWER_OF_OUTCOME = {
    outcome: ("known-typed-outcome" if cessation == "unknown" else "ceased")
    for outcome, cessation in OUTCOMES.items()
}
# AND THE SYNTHETIC ONE THE COMPOSITION ITSELF NAMES for an intent with no
# outcome. It is not in `OUTCOMES` because no acting path can record it: it is
# what the ABSENCE of an outcome record beside a present intent means.
ANSWER_OF_OUTCOME["ordered-without-outcome"] = "intent-only"
# Job 031: AND THE ONE A RECORDED PREPARATION FAILURE REACHES when no component
# recorded a cessation. The deployment refused to carry the attempt further and
# says so with a typed kind, category, code and message; it is no account of
# whether a runtime ever existed, so its cessation stays `unknown` and it reads
# as a known typed outcome, never as `ceased`.
ANSWER_OF_OUTCOME["preparation-failed"] = "known-typed-outcome"


def _component(component):
    if component not in COMPONENTS:
        raise ContractRefusal(
            "integrity", "schema",
            f"this build named cessation component {name_value(component)}; "
            f"the components that order a cessation are "
            f"{', '.join(COMPONENTS)}")
    return component


def _outcome(outcome):
    if outcome not in OUTCOMES:
        raise ContractRefusal(
            "integrity", "schema",
            f"this build named cessation outcome {name_value(outcome)}; "
            f"the typed outcomes are {', '.join(sorted(OUTCOMES))}")
    return outcome


def _effects(effects):
    named = tuple(effects)
    bad = [one for one in named if one not in EFFECTS]
    if bad:
        raise ContractRefusal(
            "integrity", "schema",
            f"this build named effects {', '.join(map(name_value, bad))}; "
            f"a cessation record names only {', '.join(EFFECTS)}")
    return list(named)


def token_bound_runtime(store, attempt):
    """The container THIS attempt's governed workspace token bound, or `None`.

    Resolved the way `intake.reclaim_expired_resource` and
    `attempts._order_quiescence` resolve it, and not from the attempt column:
    a governed launch binds a container BEFORE the attempt attaches it, so
    `attempt["runtime_id"]` can be `None` while a real writer exists. An
    identity derived from that column is wrong here, and an earlier revision
    of this Work proposed exactly that mistake and withdrew it.

    Answers `(runtime_id, domain, generation, token)`, every member `None`
    when this attempt has no governed workspace generation at all.
    """
    if attempt["workspace_device"] is None or attempt["workspace_inode"] is None:
        return None, None, None, None
    domain = tokens.domain_of("workspace", tokens.workspace_identity(attempt))
    generation = tokens.generation_of(
        store, domain, execution=attempt["runtime_attempt_id"],
        operation=_attempts._start_operation_id(attempt))
    if generation is None:
        return None, domain, None, None
    token = tokens.token_of(store, domain, generation)
    if token is None:
        return None, domain, generation, None
    return token["container"], domain, generation, token


def _identity(what, attempt, component, generation):
    """THE ONE IDENTITY a cessation record of this kind is journalled under.

    STABLE FOR THE ONE ACT -- the attempt, its fixed assignment, the start
    operation this followed, which component ordered it, and which generation.
    Nothing that can change.

    THE RUNTIME IS DELIBERATELY NOT IN THE IDENTITY, and
    `attempts.start_failure_operation_id` already paid for that lesson: the
    store can only compare a changed signature after the caller selects the
    SAME id, so folding a changeable fact into the id means a different value
    selects a different row and never reaches the collision guard at all. The
    token-bound runtime rides the SIGNATURE, where a difference is refused,
    and the readers below re-prove it against the token.
    """
    boundaries.identity(attempt["runtime_attempt_id"], "an attempt identity")
    return what + ":" + digest({
        "attempt_id": attempt["runtime_attempt_id"],
        "assignment": _attempts._fixed_assignment(attempt),
        "start_operation_id": _attempts._start_operation_id(attempt),
        "component": _component(component),
        "generation": generation,
    })[len("sha256:"):]


def cessation_intent_operation_id(attempt, component, generation):
    return _identity("attempt.cessation-intent", attempt, component, generation)


def cessation_outcome_operation_id(attempt, component, generation,
                                   revision=0):
    """The identity of ONE REVISION of this component's outcome for this generation.

    Revision 0 is the first account and its id is exactly what it was before
    the chain existed. A LATER, DIFFERENT observation does not rewrite it and
    does not collide with it: it is journalled at the next free revision with
    `supersedes` naming the one before, so both are kept and the tip is
    current. That is the correction review340349 item 3 asked for -- an
    uncertain first observation must not be an enduring substitute for a
    later positive one.
    """
    if not isinstance(revision, int) or isinstance(revision, bool) \
            or revision < 0 or revision >= OUTCOME_REVISIONS:
        raise ContractRefusal(
            "integrity", "schema",
            f"this build asked for cessation outcome revision "
            f"{name_value(revision)}; a revision is an integer in "
            f"0..{OUTCOME_REVISIONS - 1}")
    what = "attempt.cessation-outcome"
    base = _identity(what, attempt, component, generation)
    if revision == 0:
        return base
    return base + ":" + str(revision)


def record_and_raise_cessation_intent(store, attempt_id, *, component,
                                      generation, domain, launched,
                                      runtime_id, correlation_id):
    """The intent recording itself, with its refusals RAISED.

    Named apart from the reporting wrapper below so a case can drive the rule
    and see what it answers. Production never calls this directly: a recorder
    that raised into an acting path would substitute its own problem for the
    work it was describing.
    """
    attempt = _attempts._require_attempt(store, attempt_id)
    expect = _attempts._fixed_assignment(attempt)
    start_operation_id = _attempts._start_operation_id(attempt)
    operation_id = cessation_intent_operation_id(attempt, component, generation)
    document = documents.attempt_cessation_intent(
        attempt_id=attempt_id, expect=expect,
        start_operation_id=start_operation_id, component=_component(component),
        domain=domain, generation=generation, launched=bool(launched),
        runtime_id=runtime_id, correlation_id=correlation_id)
    signature = manager_signature("attempt.cessation-intent", dict(document))
    store.transact(operation_id, "attempt.cessation-intent", signature,
                   lambda connection: dict(document))
    return operation_id, document


def _same_account(held, document):
    """Whether a committed revision SAYS exactly what is arriving now.

    Compared on the FACTS and not on the chain coordinates: `revision` and
    `supersedes` are where a record sits, not what it says, so the comparison
    answers one question only -- do these two accounts state the same thing.

    THIS IS NOT THE SAME QUESTION AS "IS THIS A REPLAY", and W341357 R1 is
    exactly that conflation. Two observations of one runtime taken at two
    different instants may state the same thing, and the later one is the one
    a reader must be handed. `_same_observation` below asks the other
    question, and the recorder asks each of them where it is the right one.
    """
    mine = {name: value for name, value in document.items()
            if name not in ("revision", "supersedes")}
    theirs = {name: held.get(name) for name in mine}
    # `effects` crosses the journal as a list and arrives here as one; a
    # tuple-vs-list difference is not a different account.
    for name in ("effects",):
        if name in mine:
            mine[name] = list(mine[name] or ())
            theirs[name] = list(theirs[name] or ())
    return mine == theirs


def _same_observation(held, document):
    """Whether a committed revision IS the observation arriving now.

    W341357 R1, and this is the distinction the recovered recorder did not
    have. `_same_account` compares what two records SAY; this compares what
    they say AND the account each was taken after. `supersedes` is the one
    member of the record that carries WHEN rather than WHAT: it names the
    account that was current when this sample was taken.

    So the two cases the facts alone cannot separate are separated here:

    * A DOCUMENT CARRYING REVISION 0'S OWN COORDINATE IS REVISION 0 ARRIVING
      AGAIN -- a redelivery, however delayed, and it writes nothing and does
      not become current.
    * A DOCUMENT CARRYING THE CURRENT TIP'S ID IS A FRESH SAMPLE, even when
      it states what an older, already-superseded revision stated.

    AND A FRESH SAMPLE CAN NEVER BE MISTAKEN FOR A REDELIVERY. Revision `k`
    holds `supersedes` = revision `k-1`, so the coordinates along a chain are
    distinct and a fresh sample's coordinate -- the tip -- is held by no
    earlier revision at all.
    """
    return (_same_account(held, document)
            and held.get("supersedes") == document.get("supersedes"))


# "THE OBSERVER HAD ACCEPTED WHATEVER THIS MANAGER CURRENTLY HOLDS", which is
# what an acting path taking a sample right now means and is therefore the
# default. A caller REDELIVERING an older record passes that record's own
# `supersedes` instead, which is the only way to say "this is that
# observation again" rather than "this is a new one that agrees with it".
THE_CURRENT_ACCOUNT = object()


def record_and_raise_cessation_outcome(store, attempt_id, *, component,
                                       generation, runtime_id, correlation_id,
                                       effects, outcome, category=None,
                                       code=None,
                                       observed_after=THE_CURRENT_ACCOUNT):
    """The outcome recording itself, with its refusals RAISED.

    `cessation` is DERIVED from the typed outcome rather than supplied, so no
    caller can file a stop failure as a cessation. That mapping is `OUTCOMES`
    and it is the single place the two axes meet.

    NO MESSAGE, NO ENGINE TEXT, NO EXCEPTION REPR. Only the typed pair travels
    here. A refusal's prose can quote adapter stderr, and a durable record is
    the last place a live secret should be able to reach -- so the record
    carries what is typed and the acting path keeps the prose.

    AND A LATER, DIFFERENT OBSERVATION SUPERSEDES RATHER THAN COLLIDING.
    review340349 item 3: outcome identity is fixed by facts that cannot
    change, so an UNCERTAIN observation followed by a POSITIVE one used to
    collide under one id and the uncertain account was retained forever.

    W341357 R1, AND THIS IS THE CORRECTION. The rule that replaced the
    collision compared the arriving account against EVERY revision ON THE
    FACTS and returned the first match, so it answered "a replay" to two
    different things. Measured at `intake.settle_revoked_resource` under one
    held revoked generation, with no generation change and no token release:
    a `quiescent` observation took revision 0, a `running` one took revision
    1, and A THIRD, FRESH `quiescent` OBSERVATION MATCHED REVISION 0 AND WROTE
    NOTHING -- so the reader went on answering revision 1, `uncertain`, about
    a runtime this manager had just observed quiescent. Reversed, a stale
    POSITIVE stood as the current fact while the runtime was observed running.
    Nothing in the arriving document distinguished a new sample from a
    redelivery, and the facts alone cannot: two samples of one runtime taken
    at two instants may say exactly the same thing.

    SO THE OBSERVATION IS SEQUENCED, and `supersedes` is where that already
    lived -- it names the account that was current when the sample was taken.
    An acting path taking a sample now is taking it after whatever this
    manager currently holds, which is the default; a caller REDELIVERING an
    older record passes that record's own coordinate. The rule has four
    branches and each is a different fact:

    * THIS EXACT RECORD IS ARRIVING AGAIN -> the account already held is
      returned and nothing is written, INCLUDING a delayed redelivery of a
      revision something later superseded. Check this before value-only
      deduplication: after A-B-A, replaying the first A must return that
      original record, even though the current tip says the same thing.
    * THE CURRENT ACCOUNT ALREADY SAYS THIS -> nothing changed and nothing is
      written. This is what keeps a replaying reclaim from growing the chain
      and it is asked of THE TIP, because "what this manager believes now" is
      the tip and nothing else.
    * ANYTHING ELSE IS A NEW OBSERVATION and is appended at the next free
      revision carrying `supersedes` -- both are kept and the tip is current.
      A fresh sample that agrees with an older superseded revision lands here,
      which is the whole correction.
    * A CHAIN AT ITS BOUND REFUSES rather than silently dropping the newer
      evidence or walking forever.

    Nothing here rewrites a committed record, so the first account still
    stands as what the manager knew then; what changed is that it no longer
    stands as what the manager knows NOW.
    """
    attempt = _attempts._require_attempt(store, attempt_id)
    expect = _attempts._fixed_assignment(attempt)
    start_operation_id = _attempts._start_operation_id(attempt)
    # THE WHOLE CHAIN IS READ BEFORE ANYTHING IS DECIDED, because the two
    # questions below are asked of different parts of it: "does the current
    # account already say this" of the TIP, and "is this record arriving
    # again" of every revision. Walking once and deciding afterwards is also
    # what keeps the ownership and identity re-proof on EVERY revision --
    # `_committed` owns each row against the closed member set exactly as
    # before, and a chain is not a reason to trust a record less carefully.
    chain = []
    free = None
    for revision in range(OUTCOME_REVISIONS):
        operation_id = cessation_outcome_operation_id(
            attempt, component, generation, revision)
        held = _committed(store, attempt_id, operation_id,
                          "attempt.cessation-outcome",
                          documents.ATTEMPT_CESSATION_OUTCOME)
        if held is None:
            free = (revision, operation_id)
            break
        chain.append((operation_id, held))
    # WHAT THIS MANAGER CURRENTLY HOLDS, which is the tip and nothing else --
    # the same account `attempt_cessation_outcome_of` answers.
    current = chain[-1][0] if chain else None
    taken_after = (current if observed_after is THE_CURRENT_ACCOUNT
                   else _taken_after(observed_after))
    document = documents.attempt_cessation_outcome(
        attempt_id=attempt_id, expect=expect,
        start_operation_id=start_operation_id, component=_component(component),
        generation=generation, runtime_id=runtime_id,
        correlation_id=correlation_id, effects=_effects(effects),
        outcome=_outcome(outcome), cessation=OUTCOMES[outcome],
        category=category, code=code, revision=0, supersedes=taken_after)
    # 1. Exact replay preserves the original identity and document, including
    #    when the current tip has equal facts after a fresh A-B-A sequence.
    for operation_id, held in chain:
        if _same_observation(held, document):
            return operation_id, held
    # 2. A fresh sample agreeing with the current tip adds no new facts.
    #    Deduplicate it only after checking the explicit replay coordinate,
    #    so repeated observations stay bounded without misattributing replay.
    if chain and _same_account(chain[-1][1], document):
        return chain[-1]
    # 3. A NEW OBSERVATION, appended at the next free revision. It supersedes
    #    THE TIP rather than whatever coordinate it arrived claiming: the
    #    chain stays linear, so the reader's "the highest occupied revision is
    #    current" holds and the history reads in the order it was accepted.
    if free is None:
        raise ContractRefusal(
            "integrity", "operation-collision",
            f"attempt {name_value(attempt_id)} already holds "
            f"{OUTCOME_REVISIONS} distinct {name_value(component)} cessation "
            f"outcome records for generation {name_value(generation)}, and "
            f"this one says something different again; the chain is bounded "
            f"so a reader stays bounded, and the newer evidence is refused "
            f"rather than dropped")
    revision, operation_id = free
    placed = documents.attempt_cessation_outcome(
        **dict(document, revision=revision, supersedes=current))
    signature = manager_signature("attempt.cessation-outcome", dict(placed))
    store.transact(operation_id, "attempt.cessation-outcome", signature,
                   lambda connection: dict(placed))
    return operation_id, placed


def _taken_after(observed_after):
    """A CALLER-SUPPLIED observation coordinate, owned before it is recorded.

    An identity or nothing, bounded by the rule every other emitted string in
    this contract is bounded by. A redelivery names a record this manager
    wrote, so the only honest shapes are `None` and an operation id -- and a
    coordinate this build cannot bound is a defect at the redelivering site
    rather than a value to journal.
    """
    if observed_after is None:
        return None
    if not isinstance(observed_after, str) or not observed_after:
        raise ContractRefusal(
            "integrity", "schema",
            f"this build redelivered a cessation outcome taken after "
            f"{name_value(observed_after)}; an observation is taken after an "
            f"operation identity or after nothing at all")
    if len(observed_after) > FIELD_BOUND:
        raise ContractRefusal(
            "integrity", "schema",
            f"this build redelivered a cessation outcome whose supersedes "
            f"coordinate is {len(observed_after)} characters; every member of "
            f"this contract is bounded at {FIELD_BOUND}")
    return observed_after


# THE ONE PHRASE THAT MARKS A REPORTED RECORDING DEGRADATION, so a caller can
# tell a journalled record from one that was not written WITHOUT parsing prose
# it does not own. `_reported` is the only place that writes it and
# `recording_degraded` the only place that tests it; two spellings of this
# would be two answers to "did the record get written".
DEGRADED = "a cessation record could not be written"


def _reported(what, record, failed, *, facts_unowned=False):
    """What a never-raising recorder answers, in the shape `attempts` uses.

    A COLLISION IS STILL AN ANSWER about a record that EXISTS, and it is
    marked degraded because the facts arriving now are not the ones on disk.
    After review340349 item 3 the outcome recorder supersedes rather than
    colliding, so the only collision left here is a chain at its bound -- and
    that is newer evidence this manager refused to drop quietly.

    W341357 R2: AND A COLLISION IS NOT EVERY REFUSAL. This branched on the
    TYPE of the failure, so a store that raised `unavailable/transport` --
    a journal nobody could write -- was reported as "this act already holds a
    different record, which stands", which is a false statement about what is
    on disk. Measured on the reclaim's no-identity branch, whose degradation
    already reached the caller and already said the wrong thing. The code is
    what names a collision, so the code is what is asked.

    AND EVERY BRANCH CARRIES `DEGRADED`, including the one for facts refused
    before the journal was touched. That branch used to compose a sentence of
    its own, which `recording_degraded` does not test, so a malformed fact was
    the one recording failure no acting path could see.

    NO ENGINE TEXT RIDES OUT OF A JOURNAL FAILURE. The typed pair is named
    instead: a store refusal's prose can quote a transport, and the two
    branches that do carry a message carry this module's own -- the bounded
    chain refusal, and the vocabulary refusal naming an operand this build
    does not own.
    """
    if failed is None:
        return f"; the {what} is journalled as {name_value(record)}"
    if facts_unowned:
        return (f"; and {DEGRADED}: this {what} could not be recorded at all, "
                f"because it names facts this build does not own -- {failed}")
    if isinstance(failed, ContractRefusal) \
            and failed.code == "operation-collision":
        return (f"; and {DEGRADED}: this act already holds a different {what} "
                f"record, which stands: {failed.message}")
    if isinstance(failed, ContractRefusal):
        return (f"; and {DEGRADED}: the {what} was refused "
                f"{name_value(failed.category)}/{name_value(failed.code)}")
    return (f"; and {DEGRADED}: the {what} failed with "
            f"{type(failed).__name__}")


def recording_degraded(reported):
    """Whether a reported sentence says a record was NOT written.

    A RECORDING FAILURE MUST BE OBSERVABLE and not silently stepped over.
    The acting paths carry the sentence into the answer they were already
    going to give; this is how they decide there is something to carry.
    """
    return isinstance(reported, str) and DEGRADED in reported


# THE ONE NAME a recording degradation is carried under, wherever it is
# carried. `intake` and `attempts` already answered under exactly this member
# on the three paths that did it properly; W341357 R2 is the rest of them, and
# a second spelling would be a second question an operator has to know to ask.
DEGRADATION_MEMBER = "diagnostic_degradation"

# A BACKSTOP, not a truncation point. Every part of a reported sentence is
# already bounded where it is composed -- `name_value` bounds an identity and
# `ContractRefusal` bounds its own message at the one crossing -- so this is
# how a composition that grew a part nobody bounded is found rather than
# shipped. Generous enough that no honest sentence reaches it.
DEGRADATION_BOUND = 2048


def carry_degradation(carrier, reported):
    """Put a reported recording degradation where the CALLER will find it.

    W341357 R2, and this is the correction. `record_cessation_outcome` never
    raises and returns this sentence precisely so an acting path can carry it;
    most of the acting paths called it as a BARE STATEMENT and dropped the
    return, so a post-intent outcome-write failure returned the ordinary
    held/refusal result and nothing told an operator the known failure was not
    captured. Measured at all three components, including the cancellation
    exception branches.

    ONE OWNER FOR BOTH SHAPES A RESULT CAN HAVE. A path that returns a
    document carries the member; a path that RAISES carries it on the refusal
    that is leaving, under the same name and the same value. A second idiom
    would be a second answer to "did the record get written".

    THE REFUSAL IS NOT RESTATED AND NOT RECLASSIFIED. Its `category`, `code`
    and `message` are the engine's own account of what went wrong and they
    leave exactly as they arrived; this adds a member beside them and masks
    nothing. Nor does it decide anything: a recording outcome is not evidence
    about a runtime, so nothing here infers a cessation, releases a hold,
    moves a fence or authorizes a cleanup.

    AND IT NEVER RAISES. A channel for reporting a failure that can itself
    fail would substitute its own problem for the one it was describing --
    the same mistake the acting paths made by dropping the sentence. An
    exception whose attributes cannot be set keeps its own account and the
    degradation is lost rather than the refusal.
    """
    if not recording_degraded(reported):
        # ADDED ONLY WHEN SOMETHING FAILED, so every ordinary answer on every
        # one of these paths is byte-for-byte what it was.
        return carrier
    if len(reported) > DEGRADATION_BOUND:
        reported = reported[:DEGRADATION_BOUND] + "\u2026"
    if isinstance(carrier, dict):
        carrier[DEGRADATION_MEMBER] = reported
        return carrier
    try:
        setattr(carrier, DEGRADATION_MEMBER, reported)
    except Exception:                                      # noqa: BLE001
        pass
    return carrier


def degradation_of(carrier):
    """The recording degradation a result or a refusal carries, or `None`.

    The reading half of `carry_degradation`, so a caller asks one question of
    either shape rather than knowing which one it was handed.
    """
    if isinstance(carrier, dict):
        found = carrier.get(DEGRADATION_MEMBER)
    else:
        found = getattr(carrier, DEGRADATION_MEMBER, None)
    return found if isinstance(found, str) else None


def _differing(held, document):
    """Which facts a committed account and an arriving one disagree about.

    Named members and their values only. Every member of an
    `attempt.cessation-intent` is an identity, a generation, a domain or a
    boolean -- the closed set is asserted by a case -- so there is nothing
    here for prose, engine text or a secret to travel in, and the comparison
    is bounded by that set rather than by a scan.
    """
    mine = {name: value for name, value in document.items()
            if name not in ("revision", "supersedes")}
    return tuple(
        f"{name}: the committed intent names {name_value(held.get(name))} "
        f"and this effect carries {name_value(value)}"
        for name, value in sorted(mine.items())
        if held.get(name) != value)


def _authorizes(store, attempt_id, operation_id, document, collision):
    """Whether the intent ALREADY COMMITTED under this id describes THIS effect.

    W341357 item 1, and this is the correction. The recovered recorder read a
    `refused/operation-collision` out of the journal as proof that a durable
    intent existed and as PERMISSION TO ORDER THE EFFECT. Read against the
    committed store that is backwards:

    * `store.transact` calls `store.replay` and RETURNS THE RECORDED VALUE
      when the row exists with a matching signature, so AN EXACT REPLAY NEVER
      RAISES -- it leaves through the success path and never reaches here.
    * `replay` raises `operation-collision` ONLY when the row exists with a
      DIFFERENT signature or a different kind.
    * `_identity` deliberately keeps the runtime OUT of the operation id, so
      the token-bound runtime and the correlation ride the SIGNATURE.

    So a collision on this path means exactly one thing: AN INTENT FOR THIS
    ACT EXISTS AND IT DESCRIBES DIFFERENT OPERANDS. That is the one case in
    which the durable record provably does not describe the effect about to be
    ordered, and the recovered branch granted authorization in precisely it.

    THE MISMATCH IS RESOLVED ON THE FACTS, through `_same_account` -- the
    comparison this file already applies to the outcome chain and did not
    apply here. A second comparison idiom would be a second answer to "does
    this record say what is arriving now".

    Two answers and no silent third:

    * THE COMMITTED ACCOUNT SAYS EXACTLY THIS -> it authorizes the effect, and
      the caller proceeds against the record already held. A signature
      difference that is not an account difference is a canonicalisation
      disagreement rather than a different act, and refusing on it would lose
      a perfectly honest replay.
    * IT SAYS SOMETHING ELSE -> this REFUSES, naming the facts compared, and
      NO EFFECT IS ORDERED. The committed intent stands unrewritten; it simply
      does not authorize this one.
    """
    held = _committed(store, attempt_id, operation_id,
                      "attempt.cessation-intent",
                      documents.ATTEMPT_CESSATION_INTENT)
    if held is not None and _same_account(held, document):
        return True
    differ = _differing(held, document) if held is not None else ()
    raise ContractRefusal(
        "refused", "operation-collision",
        f"attempt {name_value(attempt_id)} already holds a durable "
        f"{name_value(document['component'])} cessation intent under "
        f"operation {name_value(operation_id)}, and it does not describe the "
        f"effect being ordered now"
        + (f" -- {'; '.join(differ)}" if differ else
           "; this manager committed that identity as something other than a "
           "cessation intent")
        + "; a committed intent naming other operands is not authorization "
          "for this one, so no effect is ordered and the first account "
          "stands") from collision


def ensure_cessation_intent(store, attempt_id, **facts):
    """THE INTENT IS DURABLE BEFORE THE EFFECT IS ORDERED, or no effect is ordered.

    review340349 item 3, and this is the correction. The rejected candidate's
    recorder was documented "NEVER RAISES", returned prose on failure, and
    every acting call site DISCARDED that prose -- two of them ordering an
    effect on the next line. So under a recording failure the effect happened
    with no durable intent, which is exactly the property the design promised
    and did not deliver. Promising durability and delivering best-effort is
    the defect; this answers it by refusing.

    THE RULE HAS EXACTLY THREE OUTCOMES and no silent fourth:

    * A DURABLE INTENT FOR THIS EFFECT EXISTS -> the caller proceeds, and the
      sentence answered here is appended to what it reports. An EXACT REPLAY
      reaches this through `store.replay`'s success path, which returns the
      recorded value rather than raising.
    * A DURABLE INTENT EXISTS AND DESCRIBES A DIFFERENT ACT -> this RAISES
      and the effect is not ordered. W341357 item 1: the recovered branch read
      that collision as authorization, which inverted it. See `_authorizes`.
    * NOTHING WAS MADE DURABLE -> this RAISES, and the effect is not ordered.
      The failure is observable because it propagates; it is not stepped over.

    REFUSING BEFORE THE EFFECT WEAKENS NO FENCING AND NO CLEANUP. On the
    cancellation path the Authority fence is already taken and a fenced
    assignment whose runtime was never ordered stopped is an outcome this
    manager ALREADY has a typed answer for; on the settlement path the
    release simply has not happened and the generation stays held. Both are
    states the existing readers describe, and neither invents one.
    """
    # THE VOCABULARY IS PROVED BEFORE THE JOURNAL IS TOUCHED, so a build
    # defect is reported as one rather than as a collision. Conflating them
    # would tell an operator a record already exists when none does.
    _component(facts.get("component"))
    try:
        operation_id, _document = record_and_raise_cessation_intent(
            store, attempt_id, **facts)
    except ContractRefusal as failed:
        if failed.code == "operation-collision":
            # THE FACTS ARE COMPARED, and the id and document are rebuilt the
            # one way the recorder builds them so the comparison is against
            # the same act rather than a restatement of it.
            attempt = _attempts._require_attempt(store, attempt_id)
            operation_id = cessation_intent_operation_id(
                attempt, facts["component"], facts["generation"])
            document = documents.attempt_cessation_intent(
                attempt_id=attempt_id,
                expect=_attempts._fixed_assignment(attempt),
                start_operation_id=_attempts._start_operation_id(attempt),
                component=facts["component"], domain=facts["domain"],
                generation=facts["generation"],
                launched=bool(facts["launched"]),
                runtime_id=facts["runtime_id"],
                correlation_id=facts["correlation_id"])
            _authorizes(store, attempt_id, operation_id, document, failed)
            return _reported("cessation intent", operation_id, None)
        raise
    return _reported("cessation intent", operation_id, None)


def record_cessation_outcome(store, attempt_id, **facts):
    """NEVER RAISES, for the reason above. See `record_cessation_intent`."""
    try:
        _component(facts.get("component"))
        _outcome(facts.get("outcome"))
        _effects(facts.get("effects") or ())
    except Exception as failed:                            # noqa: BLE001
        # W341357 R2: THROUGH THE ONE CLASSIFIER, like every other recording
        # failure on this path. This composed its own phrase, which
        # `recording_degraded` does not test, so the one recording failure
        # that happens BEFORE the journal is touched was the one no acting
        # path could see.
        return _reported("cessation outcome", None, failed,
                         facts_unowned=True)
    try:
        operation_id, _document = record_and_raise_cessation_outcome(
            store, attempt_id, **facts)
    except Exception as failed:                            # noqa: BLE001
        return _reported("cessation outcome", None, failed)
    return _reported("cessation outcome", operation_id, None)


def _read(store, attempt_id, component, what, members, builder):
    """One of this manager's own cessation records, read back and OWNED.

    Held to `attempts._committed_record`'s discipline, which it reuses rather
    than respells: the kind agrees, the answer is decoded through the
    journal's own `replay`, the document is owned against its closed member
    set, and a REFUSED row under this identity is a COLLISION rather than
    evidence -- reading one as a cessation would invent an account out of a
    conflict.

    AND EVERY FACT THE IDENTITY IS DERIVED FROM IS RE-PROVED, plus the
    token-bound runtime that rides the signature. Comparing them re-proves the
    digest's contents instead of trusting that a matching id could only have
    come from matching facts.
    """
    found = _attempts._attempt_row(store, attempt_id)
    if found is None:
        return None
    _component(component)
    bound, _domain, generation, _token = token_bound_runtime(store, found)
    operation_id = builder(found, component, generation)
    record = _committed(store, attempt_id, operation_id, what, members)
    if record is None:
        return None
    for member, mine in (("attempt_id", attempt_id),
                         ("expect", _attempts._fixed_assignment(found)),
                         ("start_operation_id",
                          _attempts._start_operation_id(found)),
                         ("component", component),
                         ("generation", generation)):
        if record[member] != mine:
            raise ContractRefusal(
                "integrity", "schema",
                f"the {what} record for attempt {name_value(attempt_id)} "
                f"names {member} {name_value(record[member])} and this "
                f"attempt now carries {name_value(mine)}; a record describing "
                f"another act cannot say what happened to this one")
    # THE TOKEN-BOUND RUNTIME IS RE-PROVED SEPARATELY, and only when the token
    # still answers one. A generation whose binding this manager can no longer
    # resolve is an absence of evidence rather than a disagreement, and
    # refusing on it would lose a record that is perfectly readable.
    if bound is not None and record["runtime_id"] is not None \
            and record["runtime_id"] != bound:
        raise ContractRefusal(
            "runtime-observation", "identity-mismatch",
            f"the {what} record for attempt {name_value(attempt_id)} names "
            f"runtime {name_value(record['runtime_id'])} and this attempt's "
            f"token now binds {name_value(bound)}; a record about another "
            f"execution cannot say what happened to this one")
    answer = dict(record)
    answer["operation_id"] = operation_id
    return answer


def _committed(store, attempt_id, operation_id, what, members):
    """`attempts._committed_record`'s rule for a kind outside `runtime.*`.

    The shared owner there composes its kind as `runtime.<what>`; these two
    records are `attempt.*`, so the kind is passed whole. Everything the rule
    IS -- the committed state, the kind agreement, the `replay` decode and the
    closed-member ownership -- is identical and is not respelled loosely.
    """
    held = store.operation_record(operation_id)
    if held is None or held["state"] != "committed":
        return None
    if held.get("kind") != what:
        raise ContractRefusal(
            "integrity", "schema",
            f"attempt {name_value(attempt_id)} names operation "
            f"{name_value(operation_id)}, which this manager committed as "
            f"{name_value(held.get('kind'))} rather than a {what} record")
    _found, committed = store.replay(operation_id, held["signature"], kind=what)
    if committed is None:
        raise ContractRefusal(
            "integrity", "schema",
            f"attempt {name_value(attempt_id)} names operation "
            f"{name_value(operation_id)}, which this manager committed with "
            f"no recorded answer for a {what} record")
    return boundaries.document(committed, "a committed cessation record",
                               required=members)


def attempt_cessation_intent_of(store, attempt_id, component):
    """This manager's OWN record that it was about to order a cessation.

    ABSENCE IS THE ORDINARY ANSWER, twice over: a well-formed id naming no
    attempt, and an attempt no component ever ordered stopped under this
    component, are both `None`. A malformed id is a refusal.

    AND AN INTENT IS NOT A STOP. It says this manager was about to ask; it
    says nothing at all about what the engine did, which is why the outcome
    is a separate record and a separate reader.
    """
    return _read(store, attempt_id, component, "attempt.cessation-intent",
                 documents.ATTEMPT_CESSATION_INTENT,
                 cessation_intent_operation_id)


def attempt_cessation_outcome_of(store, attempt_id, component):
    """This manager's OWN record of what the engine answered -- THE CURRENT ONE.

    Same discipline, same absences. `cessation` and `outcome` are read as the
    two separate facts they were written as.

    AND IT ANSWERS THE TIP OF THE SUPERSESSION CHAIN, with `superseded`
    carrying the accounts it replaced in the order they were written. So a
    reader SEES that an uncertain observation was later replaced by a positive
    one, and sees which of the two is current -- rather than being handed the
    uncertain one forever, which is what review340349 item 3 rejected. Every
    revision is held to the same ownership and identity re-proof as the tip:
    a chain is not a reason to trust a record less carefully.
    """
    current = None
    superseded = []
    for revision in range(OUTCOME_REVISIONS):
        found = _read(store, attempt_id, component,
                      "attempt.cessation-outcome",
                      documents.ATTEMPT_CESSATION_OUTCOME,
                      lambda row, which, generation, revision=revision:
                      cessation_outcome_operation_id(row, which, generation,
                                                     revision))
        if found is None:
            break
        if current is not None:
            superseded.append(current)
        current = found
    if current is None:
        return None
    current = dict(current)
    current["superseded"] = tuple(superseded)
    return current


def _unknown(why):
    """A member nobody established, with a BOUNDED reason.

    A MISSING COUNT IS NEVER A ZERO. An observed zero is `_known(0, ...)` and
    says the manager looked; this says nobody did, or that what was found
    could not be owned.
    """
    return {"known": False, "value": None, "why": why}


def _known(value, source, *, bound=FIELD_BOUND):
    """One established leaf, and THE BOUND IS APPLIED WHERE THE LEAF IS EMITTED.

    `FIELD_BOUND` is declared above as the backstop for "every emitted string
    is bounded", on the reasoning that nothing here composes a value out of
    somebody else's text. TWO MEMBERS DO: `runtime_id` and `correlation_id`
    arrive from the caller, and a 4096-character one rode into the composed
    document eight times over the bound -- the walking case could not catch it
    because it walks a document built from this manager's own short
    identities. So the backstop is applied here, at the one place a known leaf
    is built, rather than restated at each member. The raw-log observation
    explicitly selects a larger bound for its complete manager-owned command.

    AN UNBOUNDED IDENTITY IS NOT A KNOWN IDENTITY, so it becomes an UNKNOWN
    WITH A REASON in the vocabulary this file already has. That answer and not
    another one:

    * NOT a refusal -- `record_cessation_outcome` never raises and the
      recorders must stay that way; a long operand must not cost the durable
      record.
    * NOT a truncation -- a prefix of an identity is a DIFFERENT identity that
      reads as though it were established, which is the "unknown reported as
      known" mistake this file refuses everywhere else.
    * THE REASON CARRIES NO VALUE, only its length, so an over-long field is
      not the one door a secret rides out of.
    """
    if isinstance(value, str) and len(value) > bound:
        return _unknown(
            f"this attempt records a {len(value)}-character value for a "
            f"member bounded at {bound}; an identity that long is not "
            f"one this manager can own, and it is reported unknown rather "
            f"than shortened into a different identity")
    return {"known": True, "value": value, "source": source}
def _preparation_cause(attempt, record):
    """Job 031: a recorded preparation failure IS the attempt's cause when no
    component recorded ordering a cessation.

    Composed only from the owner's typed record (`attempt_preparation_failure_of`)
    and nothing derived. A cessation record, when one exists, stays the cause:
    it establishes facts about the runtime this record cannot, and the
    preparation facts remain on their own axes beside it. Cessation is a KNOWN
    `unknown`: the record says no further launch will be attempted, not what
    exists on the engine, and it orders no effect.
    """
    source = "attempts.attempt_preparation_failure_of"
    return {
        "component": _known("preparation", source),
        "operation_id": _known(_attempts._preparation_failure_operation_id(attempt), source),
        "outcome": _known("preparation-failed", source),
        "cessation": _known("unknown", "failure_cause"),
        "correlation_id": _unknown("a preparation failure orders no cessation, so no cessation correlation exists"),
        "runtime_id": (_known(record["runtime_id"], source) if record.get("runtime_id") is not None
                       else _unknown("this manager recorded no failed preparation naming a runtime for this attempt")),
        "effects": _known((), source),
        "category": _preparation_fact(record, "category"),
        "code": _preparation_fact(record, "code"),
        "superseded": _known(0, source),
        "intent_recorded": _known(False, "attempt.cessation-intent"),
        "kind": _preparation_fact(record, "kind"),
        "message": _preparation_fact(record, "message"),
    }


def _preparation_fact(record, member):
    # Read only the owner's typed failure, never the whole journal document.
    value = (record or {}).get("failure", {}).get(member)
    if not isinstance(value, str):
        return _unknown("no preparation failure " + member + " was recorded")
    try:
        check_no_durable_secret(value, what="a preparation diagnostic")
    except ContractRefusal:
        return _unknown("the preparation diagnostic is withheld by the secret boundary")
    return _known(value, "attempts.attempt_preparation_failure_of.failure." + member)


def _members_of(held, names, missing, zeroable=()):
    """A whole axis flattened into WRAPPED SCALARS, member by member.

    The owner's numbers are passed through exactly as the owner composed
    them -- this does no arithmetic and derives nothing -- and each one
    arrives with its own source. `zeroable` names the members for which a
    value of `0` or `False` is a REAL ANSWER rather than an absence: a token
    with `renewals=0` was renewed zero times, which is the pilot's exact
    shape, and reporting that as unknown would be the "missing count read as
    a zero" mistake run backwards.
    """
    if held is None:
        return {name: _unknown(missing) for name, _source in names}
    answer = {}
    for name, source in names:
        value = held.get(name)
        if value is None and name not in zeroable:
            answer[name] = _unknown(
                f"this attempt's governed generation records no {name}")
        else:
            answer[name] = _known(value, source)
    return answer


def _revocation(store, domain, generation):
    """The revocation as its OWN owner journalled it -- never inferred.

    `tokens` writes `resource-token.revoked:<domain>:<generation>` with the
    domain, generation, owner, bound container and the `expired_at` that was
    blown, and the store stamps its own `settled_at`. That is durable evidence
    and this reads it rather than deducing a revocation from a reclaim record.
    """
    if domain is None or generation is None:
        return None
    return tokens._document(store, tokens._revoked_id(domain, generation),
                            tokens.REVOKED_KIND)


def _returned(store, domain, generation):
    """The return, journalled on EITHER release path.

    `reclaim_expired_resource`'s own `govern.release` and
    `settle_revoked_resource`'s both journal `resource-token.returned`, which
    is what makes completion attributable regardless of which one ran -- and
    is why this module adds no third completion record of its own.
    """
    if domain is None or generation is None:
        return None
    return tokens._document(store, tokens._returned_id(domain, generation),
                            tokens.RETURNED_KIND)


# -- W385424: WHAT THE WORKER ITSELF DECLARED -------------------------------
#
# THE GAP THIS CLOSES, and it is the same KIND of gap as the one above: a
# composition gap rather than a missing fact. The pilot ending recorded in
# `work/records/2026/10/finding-v12-development-coordination-pilot/evidence/
# native-handoffs-1-recovery/` reached every operator surface as "stage ended
# exceptionally; cause unknown" while this manager held, sealed and measured a
# worker result that said in typed members what had happened: `unable`, a
# `provider-failed` ending, `timeout`, a 3600-second provider bound and a
# verification that was never attempted. An earlier ending whose cause was a
# FAILED VERIFICATION produced the identical sentence. Two different, host-known
# endings reported as one unknown is the defect.
#
# IT IS A SEPARATE AXIS AND IT IS NOT A CESSATION, which is why nothing below
# touches `cause`, `ANSWERS` or `answer_of`. The four answers say what THIS
# MANAGER recorded about ordering a runtime stopped; a worker declaring how its
# own turn ended says nothing about which component stopped the container, or
# whether anything did. Folding the two would manufacture exactly the
# retrospective cause rule 3 of this module exists to refuse -- and it would
# also displace the cancellation and revocation facts, which stay where they
# are and keep answering for themselves.
#
# AND IT IS NOT AN ACCEPTANCE, A REVIEW OR A PROOF OF ANYTHING THE WORKER DID.
# `disposition` is what the worker ANSWERED and this manager SEALED;
# `verification_attempted` and `verification_status` are what the worker's own
# command reported about itself. None of them is evidence that a container
# died, that a candidate is correct, that verification succeeded or that
# anybody reviewed it.
#
# WHERE THE FACTS COME FROM, and the two things that are deliberately NOT read:
#
#   THE SEALED DISPOSITION comes off this manager's own `outputs` row, which
#   `record_frozen_result` wrote only after proving the sealed result against
#   the attempt's fixed assignment, its pinned input and policy digests, its
#   recorded disposition axis and its own freeze operation and signature.
#   THE TYPED ENDING comes from the worker's `result.json` inside the frozen
#   candidate output -- read ONLY against the content manifest THIS MANAGER
#   MEASURED when it sealed the tree. The entry's byte count and content
#   digest are the binding: a missing, replaced, truncated or foreign file
#   fails to recompute and the members stay unknown. An unbound filesystem
#   read would be trusting whatever is at a path today.
#   NOT `baton.git-proposal/1.recap`, which is PROSE. It says
#   "provider-failed: the provider did not finish within 3600s" in this very
#   ending, and parsing it would make a sentence the authoritative typed
#   status -- the wider classifier this distribution has already declined to
#   become, one layer up.
#   NOT A PATH, A LOCATOR, A PROVIDER MESSAGE OR A `why` SENTENCE. Every
#   member emitted below is a closed word from a vocabulary this build owns, a
#   bounded identity this manager composed, an integer in a declared range or
#   a boolean. The custody locator is used to READ and is never emitted.
#
# NOTHING HERE RAISES AND NOTHING HERE IS AN ACT. Every failure to establish a
# member -- no frozen result, no retained manifest, a tree with no measured
# `result.json`, an artifact that is another attempt's, a digest that does not
# recompute, a generation this build does not read, a value outside a closed
# vocabulary -- is an UNKNOWN WITH A BOUNDED REASON, because a diagnostic that
# refused the whole document over unreadable evidence would lose the cessation
# axis beside it. Repeated reads answer identically and write nothing.
#
# THE FILESYSTEM READ HAPPENS HERE, OUTSIDE EVERY TRANSACTION. `attempt_
# failure_cause_of` holds no write lock and opens no read snapshot, and the
# Job manager acquires its observations only AFTER releasing its own view
# (`job_manager/projection.materialized`). DESIGN DB-1 and DB-4 are what that
# ordering is for, and this read is placed to keep them.

# THE CLOSED MEMBER SET OF THE DECLARATION AXIS, allowlisted exactly as
# `CAUSE_MEMBERS` is, so a member grown here is caught by a case rather than
# published.
WORKER_DECLARATION_MEMBERS = ("disposition", "result_id", "frozen_at",
                              "declared_ending", "failure_reason",
                              "seconds_bound", "seconds_bound_source", "provider_status",
                              "verification_attempted", "verification_status", "review_report", "failure_cause", "raw_logs")

# THE WORKER'S OWN TYPED ENDINGS. Mirrored by value rather than imported: the
# producing vocabulary lives in the worker image, which carries no `baton_v12`
# at all, so an import is not available in either direction and a case holds
# the two spellings together instead.
DECLARED_ENDINGS = ("candidate", "no-candidate", "provider-failed",
                    "verification-failed", "yielded")

# WHY A PROVIDER TURN DID NOT FINISH, mirrored for the same reason. `timeout`
# is the one this ending carried; `api-error`, `start-error` and
# `unclassified` are the rest of the adapter's closed set, and a word outside
# it is reported unknown rather than echoed.
DECLARED_FAILURE_REASONS = ("api-error", "start-error", "timeout",
                            "unclassified")

# WHO CHOSE THE BOUND the turn actually ran under. A bare number cannot say
# whether an operator picked it or whether it is simply what the boundary
# preserves, and an operator deciding whether a timeout is a configuration
# problem needs the difference.
DECLARED_BOUND_SOURCES = ("job-default", "job-selected", "unstated",
                          "worker-default")

# THE RESULT GENERATIONS THIS BUILD READS. An unrecognised one is reported
# unknown rather than decoded against a shape nobody promised -- the same rule
# `READ_SCHEMAS` applies to this module's own document.
RETAINED_RESULT_SCHEMAS = ("baton.dogfood-proposal/2",
                           "baton.dogfood-proposal/3", "baton.dogfood-proposal/4")

# WHERE THE TYPED RESULT SITS INSIDE THE FROZEN CANDIDATE TREE, and the most
# of it this manager will ever hold in memory. The bound is on the MEASURED
# entry: a tree whose `result.json` was measured larger than this is not read
# at all, rather than read in part.
RETAINED_RESULT_PATH = "result.json"
RETAINED_RESULT_BYTES = 1 << 16

# The ranges an integer member must be inside to be owned. A provider bound is
# seconds and a week is already far past anything a turn is given; an exit
# status is what a child supplied, which may be negative where a signal ended
# it.
SECONDS_BOUND_CEILING = 7 * 24 * 60 * 60
EXIT_STATUS_RANGE = (-256, 65535)

# The POSIX signal numbers Linux gives the same meaning on every architecture
# Baton's workers run on; any other number is named by its number.
_SIGNAL_NAMES = {1: "SIGHUP", 2: "SIGINT", 3: "SIGQUIT", 6: "SIGABRT", 9: "SIGKILL",
                 11: "SIGSEGV", 13: "SIGPIPE", 14: "SIGALRM", 15: "SIGTERM"}


def provider_exit_text(value):
    """Job 086 (D44): `provider exited 143 (SIGTERM)` for a provider process a
    signal ended (a shell's 128+N, or a child's -N), else None. The one place
    an exit status is read as a signal; pure, so every view shares it."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    number = value - 128 if 128 < value <= 128 + 64 else -value if -64 <= value < 0 else None
    if number is None:
        return None
    return f"provider exited {value} ({_SIGNAL_NAMES.get(number, f'signal {number}')})"


_NO_FROZEN_RESULT = ("this attempt froze no result, so this manager sealed no "
                     "worker declaration about how its turn ended")


def declaration_of(document):
    """THE WORKER-DECLARED AXIS of a composed cause, with the version proved first.

    Published beside `answer_of` and `absent_of` rather than left for each
    reader to find, and deliberately NOT part of `answer_of`: the four answers
    are about the cessation this manager ordered, and a worker's account of
    its own ending is a different question with a different owner. A reader
    that needs both asks both.

    Always answerable, including beside a known cause: a cancellation this
    manager ordered and a worker that had already declared itself unable are
    two facts, and neither replaces the other.
    """
    _supported(document)
    held = document.get("worker_declaration")
    return held if isinstance(held, dict) else None


def _custody_place(locator, name):
    """One LOCAL custody path for a measured entry, or `None`.

    The locator is this manager's OWN recorded one -- `sealing` composes it
    from the custody directory it staged into -- so this is a reader of a
    manager fact rather than of a caller operand. It is still proved rather
    than trusted: a scheme, host, query or fragment that is not what sealing
    writes means the artifact is somewhere this reader has no business
    following, and a non-canonical path is one somebody composed.

    THE RESULT IS USED TO OPEN AND IS NEVER EMITTED. No member of the
    composed declaration carries it.
    """
    if not isinstance(locator, str) or len(locator) > FIELD_BOUND:
        return None
    held = urlsplit(locator)
    if held.scheme != "file" or held.netloc or held.query or held.fragment:
        return None
    place = unquote(held.path)
    if not place.startswith("/") or "\x00" in place \
            or place != os.path.normpath(place):
        return None
    return os.path.join(place, name)


def _bound_bytes(place, size, expected):
    """A retained file read ONLY against the measurement that binds it.

    THE DIGEST IS THE BINDING AND THE SIZE IS CHECKED FIRST, on the OPENED
    descriptor rather than on the path, so nothing is swapped between the
    check and the read. `O_NOFOLLOW` refuses a symbolic link where a regular
    file was measured.

    `None` means "this is not the bytes this manager measured", for every
    reason there is: absent, unreadable, not a regular file, a different
    length, short, long, or recomputing to another digest. The caller turns
    that into an unknown with a bounded reason; it never turns it into a
    partial read.

    AND THE OPEN ITSELF NEVER WAITS. Review 2026-11-21T12-34-16Z [R1]: a
    blocking `open` of a FIFO left where the regular file was measured waits
    for a writer that never comes, and a diagnostic read that can hang the
    status projection is not bounded observation. `O_NONBLOCK` makes the open
    of a special file return at once; the type is then judged on the OPENED
    descriptor, where a regular file reads exactly as before (the flag has no
    effect on it) and anything else is refused without a peer.
    """
    if not isinstance(size, int) or isinstance(size, bool) \
            or not 0 < size <= RETAINED_RESULT_BYTES \
            or not isinstance(expected, str):
        return None
    try:
        handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                         | os.O_NONBLOCK)
    except (OSError, ValueError):
        return None
    try:
        found = os.fstat(handle)
        if not stat.S_ISREG(found.st_mode) or found.st_size != size:
            return None
        raw = bytearray()
        while len(raw) < size:
            part = os.read(handle, size - len(raw))
            if not part:
                break
            raw.extend(part)
    except OSError:
        return None
    finally:
        os.close(handle)
    raw = bytes(raw)
    if len(raw) != size or digest_of_bytes(raw) != expected:
        return None
    return raw


def retained_patch(store, attempt_id):
    """Job 086 (D44): the LOCAL custody path of the collected `change.patch` of
    this attempt's frozen candidate, or None -- bound exactly as its
    `result.json` is (`_retained_binding`), so a team keeps the measured file."""
    frozen = output.frozen_output_of(store, attempt_id)
    if frozen is None:
        return None
    binding, _why = _retained_binding(store, attempt_id, frozen, entry=RETAINED_PATCH_PATH)
    return None if binding is None else binding[0]


RETAINED_PATCH_PATH = "change.patch"


def _retained_binding(store, attempt_id, frozen, *, review=False, entry=None):
    """047b: WHICH custody file binds this attempt's retained declaration.

    `((place, measured bytes, measured digest), None)`, or `(None, why)`.
    Store rows and the retained manifest only: nothing here opens the file,
    so the measurement `_retained_declaration` makes stays on every read.
    `entry` names another measured file of the same candidate (Job 086).
    """
    # Review logs use the same custody and remeasurement proof as results.
    path = entry or ("review.json" if review else RETAINED_RESULT_PATH)
    output_type = "directory-result" if review else schema.OUTPUT_TYPES[0]
    try:
        manifest = manifests.load_manifest(store, frozen["manifest_digest"],
                                           "resultManifest")
    except ContractRefusal:
        return None, ("this attempt's retained result manifest did not "
                      "validate on the way out, so nothing in it is read as "
                      "evidence about this ending")
    if manifest is None:
        return None, ("this manager retains no result manifest for the "
                      "output this attempt froze")
    named = [one for one in manifest["outputs"]
             if one.get("type") == output_type
             and (not review or one.get("name") == "logs")
             and one.get("status") == "present"]
    if not review and len(named) > 1:
        named = [one for one in named if one.get("name") == "proposal"]
    if len(named) != 1:
        return None, ("this attempt's frozen result carries no single present "
                      "candidate output, so there is no typed worker result "
                      "bound to it")
    held = named[0]
    # READ DEFENSIVELY RATHER THAN BY THE SCHEMA ALONE. `record_frozen_result`
    # refuses a present output carrying no content manifest, so production
    # cannot reach the `None` branch -- but this reader runs over a retained
    # document and its job is to answer `unknown`, not to raise, whatever is
    # in the store.
    measured = held.get("content_manifest")
    measured = measured.get("entries") if isinstance(measured, dict) else None
    entries = [one for one in measured
               if isinstance(one, dict)
               and one.get("path") == path] \
        if isinstance(measured, list) else []
    artifact = held.get("artifact")
    if len(entries) != 1 or not isinstance(artifact, dict):
        return None, ("this manager measured no single " + path
                      + " in the frozen candidate tree, so there is nothing "
                      "a measurement binds")
    if artifact.get("artifact_id") != f"{attempt_id}:{held['name']}":
        return None, ("the frozen candidate artifact is not the one this "
                      "attempt's own seal composed, so it is not evidence "
                      "about this attempt")
    rows = [one for one in frozen["artifacts"]
            if one["output_name"] == held["name"]]
    if len(rows) != 1 \
            or rows[0]["artifact_id"] != artifact.get("artifact_id") \
            or rows[0]["content_digest"] != artifact.get("content_digest") \
            or rows[0]["locator"] != artifact.get("locator"):
        return None, ("this manager's recorded artifact and its retained "
                      "result manifest disagree about the frozen candidate, "
                      "so neither is read")
    place = _custody_place(rows[0]["locator"], path)
    if place is None:
        return None, ("this attempt's frozen candidate is not in local "
                      "custody this manager can open")
    return (place, entries[0].get("bytes"), entries[0].get("content_digest")), None


def _custody_identity(store, attempt_id):
    """047b: `(dev, ino, size, mtime_ns, ctime_ns)` of every sealed custody file the
    composed cause opens (`result.json`, `review.json`), or `None` (derive
    fresh). WHICH files is a store-only answer (`_retained_binding`), kept per
    store change; the files themselves are stat'ed no-follow on EVERY call,
    so a substituted file moves the key and is re-measured (`_bound_bytes`).
    """
    from ..records import watermark_memo

    def places(one):
        frozen = output.frozen_output_of(one, attempt_id)
        if frozen is None:
            return ()
        found = []
        for review in (False, True):
            binding, _why = _retained_binding(one, attempt_id, frozen, review=review)
            if binding is not None:
                found.append(binding[0])
        return tuple(found)
    try:
        held = watermark_memo(store, ("failure_cause.custody_places", attempt_id), places, copy=False)
    except (ContractRefusal, ValueError, TypeError, KeyError):
        return None
    stamps = []
    for place in held:
        try:
            found = os.stat(place, follow_symlinks=False)
        except FileNotFoundError:
            stamps.append((place, "absent"))
            continue
        except (OSError, ValueError):
            return None
        stamps.append((place, found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns))
    return tuple(stamps)


def _retained_declaration(store, attempt_id, frozen, *, review=False):
    """The worker's typed result document, or `(None, why)`.

    EVERY STEP IS A BINDING AND NOT A LOOKUP. The retained manifest is the one
    this attempt's frozen row names; the candidate output is the one the
    manifest declares at the owned output type; the entry is the one the
    manager MEASURED at `result.json`; the artifact is the one named for this
    exact attempt, and this manager's own indexed artifact row must agree with
    the manifest about its identity, its digest and where it is. Only then are
    the bytes opened, and only the measured digest decides whether they are
    the ones that were sealed.

    A FOREIGN ATTEMPT'S EVIDENCE CANNOT ARRIVE HERE. The artifact identity
    `sealing` composes is `<attempt-id>:<output-name>`, so a tree staged for
    another attempt fails the identity test before anything is opened, and a
    substituted file fails the digest after.
    """
    # 047b: the STORE half (which custody file, and the size and digest the
    # seal measured) is `_retained_binding`; the bytes are opened and
    # re-measured here, on every read.
    path = "review.json" if review else RETAINED_RESULT_PATH
    schemas = ("baton.review-log/1",) if review else RETAINED_RESULT_SCHEMAS
    binding, why = _retained_binding(store, attempt_id, frozen, review=review)
    if binding is None:
        return None, why
    place, size, expected = binding
    raw = _bound_bytes(place, size, expected)
    if raw is None:
        return None, ("the retained " + path + " is absent, "
                      "unreadable or does not recompute to the digest this "
                      "manager measured when it sealed the tree")
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_members)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, ("the retained " + path + " is not a "
                      "readable document")
    if not isinstance(document, dict) \
            or document.get("schema") not in schemas:
        return None, ("the retained result declares a generation this build "
                      "does not read; it is not decoded against a shape "
                      "nobody promised, and what it declared is omitted "
                      "rather than echoed")
    return document, None


def _closed_member(value, owned, source, why):
    """One member whose VALUE is owned, not merely whose name is.

    An unsupported value NAMES WHAT IS OWNED and never repeats what it saw:
    echoing the thing that should not have travelled is how it travels.
    """
    if value in owned and isinstance(value, str):
        return _known(value, source)
    return _unknown(why + "; the owned values are " + ", ".join(owned))


def _bounded_integer(value, low, high, source, why):
    if isinstance(value, int) and not isinstance(value, bool) \
            and low <= value <= high:
        return _known(value, source)
    return _unknown(why)


_ABSENT = object()   # a member that is not there, as distinct from `null`


def _declared_members(document):
    """The typed members of one retained result, each owned or unknown."""
    provider = document.get("provider")
    provider = provider if isinstance(provider, dict) else {}
    # ABSENT IS NOT NULL. Review 2026-11-21T12-34-16Z [R2]: the worker encodes
    # "no verification command ran" as an explicit `null`; a result that
    # carries NO verification member says nothing about it, and a sealed
    # digest authenticates the bytes, not their completeness.
    verification = document.get("verification", _ABSENT)
    answer = {
        "declared_ending": _closed_member(
            document.get("disposition"), DECLARED_ENDINGS,
            "retained result.disposition",
            "the retained result declares an ending this build does not own"),
        "failure_reason": _closed_member(
            provider.get("failure_reason"), DECLARED_FAILURE_REASONS,
            "retained result.provider.failure_reason",
            "the retained result names no provider failure reason this build "
            "owns"),
        "seconds_bound": _bounded_integer(
            provider.get("seconds_bound"), 1, SECONDS_BOUND_CEILING,
            "retained result.provider.seconds_bound",
            "the retained result states no provider-turn bound inside the "
            "range this manager owns"),
        "seconds_bound_source": _closed_member(
            provider.get("seconds_bound_source"), DECLARED_BOUND_SOURCES,
            "retained result.provider.seconds_bound_source",
            "the retained result says nobody this build owns chose the "
            "provider bound"),
        # Job 086 (D44): HOW THE PROVIDER PROCESS EXITED, so a turn a signal ended
        # (143 = SIGTERM) is named as that rather than shown beside its bound.
        "provider_status": _bounded_integer(
            provider.get("status"), EXIT_STATUS_RANGE[0], EXIT_STATUS_RANGE[1],
            "retained result.provider.status",
            "the retained result names no provider exit status this manager can own"),
    }
    if verification is _ABSENT:
        missing = ("the retained result carries no verification member, so "
                   "whether a command ran is unknown")
        answer["verification_attempted"] = _unknown(missing)
        answer["verification_status"] = _unknown(missing)
    elif verification is None:
        # NOT ATTEMPTED IS AN ANSWER. The worker publishes `null` here exactly
        # when no verification command ran, and that is a different fact from
        # a command that ran and said nothing -- which is why the status
        # beside it stays unknown rather than becoming a zero.
        answer["verification_attempted"] = _known(
            False, "retained result.verification")
        answer["verification_status"] = _unknown(
            "no verification was attempted, so no command supplied a status")
    elif isinstance(verification, dict):
        answer["verification_attempted"] = _known(
            True, "retained result.verification")
        answer["verification_status"] = _bounded_integer(
            verification.get("status"), EXIT_STATUS_RANGE[0],
            EXIT_STATUS_RANGE[1], "retained result.verification.status",
            "the retained result's verification names no exit status this "
            "manager can own")
    else:
        unreadable = ("the retained result's verification member is not a "
                      "document and is not absent, so whether a command ran "
                      "is unknown")
        answer["verification_attempted"] = _unknown(unreadable)
        answer["verification_status"] = _unknown(unreadable)
    from .. import worker_response
    cause = provider.get("cause")
    if isinstance(verification, dict) and verification.get("cause") is not None:
        cause = verification["cause"]
    line = worker_response.cause_line(cause)
    answer["failure_cause"] = (_known(line, "retained result cause") if line else
                               _unknown("the retained result carries no structured failure cause"))
    return answer


def _unique_members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate member")
        result[key] = value
    return result


def review_report_of(store, attempt_id):
    """Report observation from this attempt's sealed, re-measured log only."""
    from .review_reports import REPORT_STATES
    frozen = output.frozen_output_of(store, attempt_id)
    if frozen is None:
        return _unknown(_NO_FROZEN_RESULT)
    document, why = _retained_declaration(store, attempt_id, frozen, review=True)
    if document is None:
        return _unknown(why)
    provider = document.get("provider")
    if not isinstance(provider, dict):
        return _unknown("the retained review log has no provider account")
    state = document.get("report_state")
    if "report_state" not in document:
        if (frozen["disposition"] == "unable"
                and type(provider.get("status")) is int and provider["status"] == 0
                and "failure_reason" in provider and provider["failure_reason"] is None
                and "verdict" in document and document["verdict"] is None
                and type(document.get("report_bytes")) is int and document["report_bytes"] == 0
                and document.get("verdict_withheld") is None):
            return _known("unclassified", "sealed review log: historical no usable report")
        return _unknown("the historical review log does not establish an unusable report")
    if not isinstance(state, str) or state not in REPORT_STATES:
        return _unknown("the retained review log has no closed report observation")
    if state in ("missing", "empty", "malformed", "unclassified", "unable", "attachment-missing") and not (
            frozen["disposition"] == "unable"
            and type(provider.get("status")) is int and provider["status"] == 0
            and "failure_reason" in provider and provider["failure_reason"] is None
            and "verdict" in document and document["verdict"] is None
            and document.get("verdict_withheld") is None):
        return _unknown("the retained review log contradicts an unusable report hold")
    answer = _known(state, "sealed review log: report_state")
    detail = document.get("response_diagnostic")
    if state in ("unable", "missing", "attachment-missing", "malformed", "empty", "unclassified") and isinstance(detail, str):
        answer["diagnostic"] = "".join(ch if ch.isprintable() else " " for ch in detail[:FIELD_BOUND])
    return answer


def _worker_declaration(store, attempt_id):
    """WHAT THE WORKER DECLARED AND THIS MANAGER SEALED, member by member.

    The sealed half is read from this manager's own frozen-output row; the
    typed half is read from the retained result the same seal measured. An
    attempt that froze nothing, or whose retained evidence does not bind,
    answers every member unknown with a bounded reason -- which is an answer
    about an absence and never a cause.
    """
    frozen = output.frozen_output_of(store, attempt_id)
    if frozen is None:
        return {name: _unknown(_NO_FROZEN_RESULT)
                for name in WORKER_DECLARATION_MEMBERS}
    answer = {
        # THE DISPOSITION IS THE MANAGER'S RECORD OF THE WORKER'S ANSWER, and
        # `record_frozen_result` proved it equal to the attempt's own terminal
        # axis before this row existed. It is not a claim the caller supplied.
        "disposition": _known(frozen["disposition"], "outputs.disposition"),
        "result_id": _known(frozen["result_id"], "outputs.result_id"),
        "frozen_at": (_known(frozen["frozen_at"], "outputs.frozen_at")
                      if frozen["frozen_at"] is not None else
                      _unknown("this manager stamped no instant on the "
                               "freeze of this result")),
    }
    # The diagnostic includes a shell-quoted manager-owned absolute path.
    # Preserve the complete command; the ordinary identity-field bound is too small.
    answer["raw_logs"] = _known(raw_logs_of(store, attempt_id), "attempt log storage observation", bound=16384)
    answer["review_report"] = review_report_of(store, attempt_id)
    document, why = _retained_declaration(store, attempt_id, frozen)
    if document is None and answer["review_report"]["known"]:
        document, why = _retained_declaration(store, attempt_id, frozen, review=True)
        if document is not None and answer["review_report"]["value"] == "not-read":
            document = dict(document, disposition="provider-failed")
    if document is None:
        answer.update({name: _unknown(why) for name in
                       WORKER_DECLARATION_MEMBERS if name not in answer})
        return answer
    revisions = [document.get(key) for key in ("entry_head", "provider_head", "head")]
    if all(isinstance(value, str) and len(value) in (40, 64)
           and all(char in "0123456789abcdef" for char in value) for value in revisions):
        answer["git_range"] = dict(zip(("entry", "provider", "head"), revisions))
    answer.update(_declared_members(document))
    return answer


def retained_cause_of(store, attempt_id):
    """One line from the exact sealed result, for review input composition."""
    frozen = output.frozen_output_of(store, attempt_id)
    if frozen is None:
        return None
    document, _why = _retained_declaration(store, attempt_id, frozen)
    if document is None:
        return None
    known, value = decode(_declared_members(document)["failure_cause"])
    return value if known else None


def raw_logs_of(store, attempt_id):
    """Observe the persisted provider selection's log room, never recreate it."""
    from . import model_attribution, attempt_logs
    import shlex
    command = ""
    try:
        selected = model_attribution.selection_of(store, attempt_id)
        if not selected or not selected.get("logs_root"):
            return "raw logs availability unknown: no retained log delivery locator"
        command = "; inspect: " + shlex.join(["baton-v12-stack", "attempt", "logs", "--logs", selected["logs_root"], "--attempt", attempt_id, "locators"])
        found = attempt_logs.locators(attempt_logs.AttemptLogs(root=selected["logs_root"], attempt_id=attempt_id))
        unavailable = [one for one in found["streams"] if one["state"] in ("absent", "inaccessible", "failed", "corrupt")]
        native = found["native"]
        if native["state"] in ("absent", "inaccessible"):
            unavailable.append(dict(native, stream="native"))
        if unavailable:
            one = unavailable[0]
            # Sidecar reasons are worker data. Status reports only a closed
            # observation, never arbitrary raw-log prose (or a credential).
            reason = {"absent": "no retained stream file", "inaccessible": "storage could not be opened or inspected",
                      "failed": "capture did not complete", "corrupt": "capture metadata is invalid"}[one["state"]]
            if one["state"] == "inaccessible":
                errors = ("FileNotFoundError", "PermissionError", "NotADirectoryError", "OSError")
                error = next((name for name in errors if name in one.get("why", "")), None)
                if error:
                    reason += ": " + error
            available = [one for one in found["streams"] if one["state"] not in ("absent", "inaccessible", "failed", "corrupt")]
            summary = "raw logs partly readable" if available else "raw logs unavailable"
            if available:
                summary += ": " + ", ".join(one["stream"] + ": " + one["state"] for one in available)
            summary += "; " + one["stream"] + ": " + one["state"] + " (" + reason + ")"
            summary += "".join("; " + entry["stream"] + ": " + entry["state"] for entry in unavailable[1:])
            return summary + command
        return "raw logs readable in retained attempt storage (capture completeness remains per stream)" + command
    except (OSError, ValueError, KeyError, TypeError, ContractRefusal):
        return "raw logs unavailable: retained log delivery could not be read" + command


def log_files_of(store, attempt_id):
    """Publish manager-owned paths and closed states, never stream contents.

    This observation is independent of a worker declaration: running and
    successful attempts need the same locators as failed ones. File presence
    comes from the no-follow log owner, not from a constructed filename.
    """
    from . import model_attribution, attempt_logs
    import shlex
    source = "attempt log storage observation"
    try:
        selected = model_attribution.selection_of(store, attempt_id)
        root = selected.get("logs_root") if selected else None
        if not root or not os.path.isabs(root):
            return {"root": _unknown("no retained absolute log delivery locator"), "streams": []}
        delivery = attempt_logs.AttemptLogs(root=root, attempt_id=attempt_id)
        found = attempt_logs.locators(delivery)
        command = ["baton-v12-stack", "attempt", "logs", "--logs", root, "--attempt", attempt_id]
        streams = []
        for one in found["streams"]:
            present = one.get("file") == "present"
            streams.append({"stream": _known(one["stream"], source),
                            "state": _known(one["state"], source),
                            "path": (_known(one["place"], source, bound=16384) if present else _unknown(one["state"])),
                            "follow": (_known(shlex.join(command + ["follow", "--stream", one["stream"]]), source, bound=32768)
                                       if present else _unknown(one["state"]))})
        return {"root": _known(root, source, bound=16384), "streams": streams}
    except (OSError, ValueError, KeyError, TypeError, ContractRefusal):
        return {"root": _unknown("retained log delivery could not be inspected"), "streams": []}


def worker_fault_of(store, attempt_id):
    """Recorded worker failure, independent of a completion or cessation cause."""
    from . import intake, fault_detail
    terminal = intake.removal_terminal_of(store, attempt_id=attempt_id)
    detail = terminal.get("fault_detail") if type(terminal) is dict else None
    if (not fault_detail.valid_detail(detail, attempt_id) or terminal.get("ending") != "faulted"
            or any(detail[name] != terminal.get(name) for name in ("fault_code", "sequence_id", "command_digest"))):
        return None
    return detail


def attempt_failure_cause_of(store, attempt_id):
    """THE COMPOSED TYPED CAUSE, and an explicit `unknown` that names what is absent.

    Composed from facts their OWNERS already hold and nothing this derives
    itself. Every member is either KNOWN WITH ITS SOURCE or UNKNOWN WITH A
    BOUNDED REASON -- there is no third shape, and a missing count is never
    reported as a zero.

    A HISTORICAL ATTEMPT PREDATING THESE RECORDS REACHES `unknown`, and that
    is correct rather than a shortfall. The answer NAMES which records are
    absent. A cause is never manufactured retrospectively, never recovered by
    reading raw SQL, a secret's contents or a private transcript, and never
    assembled from an exception repr or a guessed timestamp -- and the
    revocation the token journal DOES hold is still reported beside the
    unknown, because an unknown cause is not an unknown everything.

    SNAPSHOT STATE IS EVIDENCE, NEVER A REPLACEMENT FOR CURRENT AUTHORITY.
    What is reported is what was recorded; nothing here lets a stale record
    outrank a current axis read, and nothing here decides a stage.

    047b: an ENDED runtime's composition is derived once per control-store
    change (`attempts._ended_memo`); a live one is composed fresh.
    """
    return _attempts._ended_memo(store, attempt_id, "failure_cause.attempt_failure_cause_of",
                                lambda one: _attempt_failure_cause_of(one, attempt_id))


def _attempt_failure_cause_of(store, attempt_id):
    found = _attempts._attempt_row(store, attempt_id)
    if found is None:
        return None
    bound, domain, generation, token = token_bound_runtime(store, found)
    absent = []
    cause = None
    for component in COMPONENTS:
        outcome = attempt_cessation_outcome_of(store, attempt_id, component)
        intent = attempt_cessation_intent_of(store, attempt_id, component)
        if outcome is None and intent is None:
            absent.append(f"attempt.cessation-*:{component}")
            continue
        composed = {"component": _known(component, "failure_cause"),
                    "operation_id": _known(
                        (outcome or intent)["operation_id"],
                        "failure_cause.cessation_" +
                        ("outcome" if outcome is not None else "intent") +
                        "_operation_id")}
        if outcome is None:
            # INTENT WITHOUT AN OUTCOME IS EXACTLY THE CRASH THE INTENT EXISTS
            # FOR, and it is reported as what it is. The manager ordered this
            # container stopped and no outcome was ever recorded; inferring a
            # stop from that would be inferring an effect from an intent.
            composed.update({
                "outcome": _known("ordered-without-outcome", "failure_cause"),
                "cessation": _known("unknown", "failure_cause"),
                "correlation_id": _known(intent["correlation_id"],
                                         "attempt.cessation-intent"),
                "runtime_id": (_known(intent["runtime_id"],
                                      "attempt.cessation-intent")
                               if intent["runtime_id"] is not None else
                               _unknown("this component resolved no runtime "
                                        "identity to order stopped")),
                "effects": _unknown("no outcome was recorded, so what this "
                                    "pass actually ordered is unknown"),
                "category": _unknown("no outcome was recorded"),
                "code": _unknown("no outcome was recorded"),
                "superseded": _known(0, "attempt.cessation-outcome")})
        else:
            composed.update({
                "outcome": _known(outcome["outcome"],
                                  "attempt.cessation-outcome"),
                "cessation": _known(outcome["cessation"],
                                    "attempt.cessation-outcome"),
                "correlation_id": _known(outcome["correlation_id"],
                                         "attempt.cessation-outcome"),
                "runtime_id": (_known(outcome["runtime_id"],
                                      "attempt.cessation-outcome")
                               if outcome["runtime_id"] is not None else
                               _unknown("this component resolved no runtime "
                                        "identity to order stopped")),
                # WHAT THIS PASS ACTUALLY ORDERED, and `()` is a KNOWN EMPTY
                # rather than an unknown: a replayed reclaim that observed an
                # exact absence ordered nothing, and the record says so.
                "effects": _known(tuple(outcome["effects"] or ()),
                                  "attempt.cessation-outcome"),
                "category": (_known(outcome["category"],
                                    "attempt.cessation-outcome")
                             if outcome["category"] is not None else
                             _unknown("this outcome carries no typed refusal "
                                      "category")),
                "code": (_known(outcome["code"], "attempt.cessation-outcome")
                         if outcome["code"] is not None else
                         _unknown("this outcome carries no typed refusal "
                                  "code")),
                # HOW MANY EARLIER ACCOUNTS THIS ONE REPLACED. A known zero
                # says the first account is still current; it is not a
                # missing count.
                "superseded": _known(len(outcome.get("superseded") or ()),
                                     "attempt.cessation-outcome")})
        # WHETHER AN INTENT WAS RECORDED AT ALL, beside the outcome and never
        # instead of it. An outcome with no intent is a record written by a
        # build that did not yet promise durability, which is a different
        # fact from a crash between the two.
        composed["intent_recorded"] = _known(intent is not None,
                                             "attempt.cessation-intent")
        # THE LAST COMPONENT TO ACT WINS ONLY WHEN IT ESTABLISHED SOMETHING.
        # Cancellation may fence and resolve nothing while expiry reclaim
        # already proved an absence, and a composition that preferred the
        # later record would lose the established fact.
        if cause is None or (cause["cessation"]["value"] == "unknown"
                             and composed["cessation"]["value"] != "unknown"):
            cause = composed
    revoked = _revocation(store, domain, generation)
    returned = _returned(store, domain, generation)
    if revoked is None:
        absent.append(f"{tokens.REVOKED_KIND}:{domain}:{generation}"
                      if domain is not None else tokens.REVOKED_KIND)
    start_failure = _attempts.attempt_start_failure_of(store, attempt_id)
    preparation = _attempts.attempt_preparation_failure_of(store, attempt_id)
    if start_failure is None:
        absent.append("runtime.start-failed")
    if preparation is None:
        absent.append("runtime.preparation-failed")
    if cause is None and preparation is not None:
        cause = _preparation_cause(found, preparation)
    unknown = None
    if cause is None and start_failure is None and preparation is None:
        # AND THE ABSENCE OF A START-FAILURE OR PREPARATION-FAILURE RECORD IS
        # EXPECTED for the components this composition is about -- it is not
        # proof of any proposed cause. The reason is bounded and names the
        # records rather than guessing why they are not there.
        unknown = {"why": "no component of this manager recorded ordering a "
                          "cessation for this attempt, and no start or "
                          "preparation failure is recorded either; which "
                          "component ended it, if any did, is unknown",
                   "absent": tuple(absent)}
    return {
        # THE OWNED, VERSIONED SHAPE. The same string travels into ordinary
        # status and is asserted by the report, so a newer producer does not
        # silently satisfy an older reader and an older document reads as
        # unknown rather than failing.
        "schema": DIAGNOSTIC_SCHEMA,
        "attempt_id": attempt_id,
        "cause": cause,
        "unknown": unknown,
        "absent_records": tuple(absent),
        # W385424: AND WHAT THE WORKER ITSELF DECLARED, BESIDE the cessation
        # axis and never instead of it. `cause` and `unknown` above are
        # unchanged by anything here: a worker that declared itself unable
        # did not order a runtime stopped, and this manager still does not
        # know which component did. ADDITIVE AND VERSION-COMPATIBLE: the
        # readers of this document are positive allowlists keyed by member
        # name, so an older one reports exactly what it did before and a
        # newer one gains an axis. Bumping the version instead would blind
        # every already-installed reader to EVERY axis -- a larger loss than
        # the gap this closes -- so the schema is deliberately unmoved and
        # the choice is written down rather than left to be inferred.
        "worker_declaration": _worker_declaration(store, attempt_id),
        "worker_fault": worker_fault_of(store, attempt_id),
        "log_files": log_files_of(store, attempt_id),
        # EVERY LEAF BELOW IS A WRAPPED SCALAR, which is what makes one shape
        # possible on all three sides. The owners' DOCUMENTS are deliberately
        # not forwarded: a status member that carried somebody else's whole
        # document would be this composition republishing a shape it does not
        # own, and the report would have to forward a nested object to show
        # it. What travels is the named facts, each with its source.
        "start_failure_recorded": _known(
            start_failure is not None, "attempts.attempt_start_failure_of"),
        "start_failure_runtime_id": (
            _known(start_failure.get("runtime_id"),
                   "attempts.attempt_start_failure_of")
            if start_failure is not None
            and start_failure.get("runtime_id") is not None else
            _unknown("this manager recorded no failed start naming a runtime "
                     "for this attempt")),
        "preparation_failure_recorded": _known(
            preparation is not None,
            "attempts.attempt_preparation_failure_of"),
        "preparation_failure_kind": _preparation_fact(preparation, "kind"),
        "preparation_failure_category": _preparation_fact(preparation, "category"),
        "preparation_failure_code": _preparation_fact(preparation, "code"),
        "preparation_failure_message": _preparation_fact(preparation, "message"),
        "preparation_failure_runtime_id": (
            _known(preparation.get("runtime_id"),
                   "attempts.attempt_preparation_failure_of")
            if preparation is not None
            and preparation.get("runtime_id") is not None else
            _unknown("this manager recorded no failed preparation naming a "
                     "runtime for this attempt")),
        # READ FROM THE TOKEN JOURNAL RATHER THAN INFERRED. A reclaim record
        # is not a revocation and must not be read as one. Reported beside an
        # unknown cause, because an unknown cause is not an unknown
        # everything.
        "revocation": _known(revoked is not None,
                             f"tokens:{tokens.REVOKED_KIND}")
        if revoked is not None else
        _unknown("no revocation is journalled for this attempt's governed "
                 "generation"),
        "revoked_expired_at": (
            _known(revoked.get("expired_at"), f"tokens:{tokens.REVOKED_KIND}")
            if revoked is not None else
            _unknown("no revocation is journalled for this attempt's "
                     "governed generation")),
        "revoked_container": (
            _known(revoked.get("container"), f"tokens:{tokens.REVOKED_KIND}")
            if revoked is not None and revoked.get("container") is not None
            else _unknown("no revocation naming a bound container is "
                          "journalled for this generation")),
        "revoked_owner": (
            _known(revoked.get("owner"), f"tokens:{tokens.REVOKED_KIND}")
            if revoked is not None and revoked.get("owner") is not None else
            _unknown("no revocation naming an owner is journalled for this "
                     "generation")),
        # COMPLETION ON EITHER RELEASE PATH, from the one record both write --
        # which is why a captured intent or outcome does not disappear because
        # completion happened on the other one.
        "completion": _known(returned is not None,
                             f"tokens:{tokens.RETURNED_KIND}")
        if returned is not None else
        _unknown("this generation's resource token has not been returned"),
        "domain": (_known(domain, "tokens.domain_of") if domain is not None
                   else _unknown("this attempt names no workspace object")),
        "generation": (_known(generation, "tokens.generation_of")
                       if generation is not None else
                       _unknown("no generation of this domain names this "
                                "execution")),
        # THE TOKEN AXIS, FACT BY FACT AND WITH NO ARITHMETIC. An expiry with
        # `renewals=0` against a Job that allowed a longer provider turn is
        # the pilot's exact shape, and it is legible here without the reader
        # computing anything: the count, the limit, the lifetime, both
        # deadlines and the judged instant are each passed through as their
        # owner composed them. A KNOWN ZERO renewals is not a missing count.
        "token": _members_of(token, (
            ("owner", "tokens.token_of"),
            ("container", "tokens.token_of"),
            ("expires_at", "tokens.token_of"),
            ("acquired_expires_at", "tokens.token_of"),
            ("renewed_at", "tokens.token_of"),
            ("renewals", "tokens.token_of"),
            ("renewals_remaining", "tokens.token_of"),
            ("expired", "tokens.token_of"),
            ("expiry_judged_at", "tokens.token_of"),
            ("returned", "tokens.token_of"),
            ("activating", "tokens.token_of"),
            ("launch", "tokens.token_of"),
        ), "this attempt has no governed workspace generation", zeroable=(
            "renewals", "renewals_remaining")),
        # AND THE CEILINGS THE TOKEN AXIS IS READ AGAINST, so `renewals=0`
        # against a limit of four is one read rather than two.
        "renewal_limit": _known(tokens.RENEWAL_LIMIT,
                                "tokens.RENEWAL_LIMIT"),
        "lifetime_seconds": _known(tokens.LIFETIME_SECONDS,
                                   "tokens.LIFETIME_SECONDS"),
        "execution": {
            "execution_runtime": _known(found["execution_runtime"], "attempts"),
            "cleanup": _known(found["cleanup"], "attempts"),
            "observed_at": (_known(found["observed_at"], "attempts")
                            if found["observed_at"] is not None else
                            _unknown("nobody has observed this attempt")),
            "runtime_id": (_known(found["runtime_id"], "attempts")
                           if found["runtime_id"] is not None else
                           _unknown("no runtime is attached to this attempt")),
            # THE TOKEN-BOUND CONTAINER IS REPORTED BESIDE THE ATTACHED ONE
            # and never instead of it. They differ exactly in the interval
            # this whole module exists to describe.
            "token_bound_runtime_id": (
                _known(bound, "tokens.token_of") if bound is not None else
                _unknown("this attempt's governed generation binds no "
                         "container")),
            # AN OBSERVED ZERO IS A KNOWN ZERO. `activity_bytes` is `None`
            # when nobody has observed the stream and `0` when somebody
            # observed it empty, and the two are not interchangeable.
            "activity_bytes": (_known(found["activity_bytes"], "attempts")
                               if found["activity_bytes"] is not None else
                               _unknown("no session stream has been observed")),
            "activity_at": (_known(found["activity_at"], "attempts")
                            if found["activity_at"] is not None else
                            _unknown("no session stream has been observed")),
        },
        # SAFE LOCATORS ONLY. Device and inode identify a workspace OBJECT and
        # are not a path and not a retained-output locator by themselves; the
        # supported read is the deployed `logs` subcommand over
        # `worker_manager.attempt_logs`, whose delivery root is an operand
        # only the operator can supply.
        "workspace_object": {
            "device": (_known(found["workspace_device"], "attempts")
                       if found["workspace_device"] is not None else
                       _unknown("no workspace object is recorded")),
            "inode": (_known(found["workspace_inode"], "attempts")
                      if found["workspace_inode"] is not None else
                      _unknown("no workspace object is recorded")),
            "is_a_locator": False,
            "why": "a device and inode identify a workspace object; they are "
                   "not a path and resolve no retained output on their own",
        },
    }
