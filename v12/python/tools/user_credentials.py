"""W52821 — THE USER-SCOPED CREDENTIAL SOURCE, and nothing else.

WHAT THIS REPLACES, and why the thing it replaces was a bypass. The supported
ordinary command took `--credential-file PATH` and returned that one file's
bytes for EVERY provider and EVERY reference the trusted profile resolved. So
the two operands `CredentialHome.materialize` asks a provider with -- the
provider identity and its opaque reference -- were discarded at the seam
(`del provider, reference`), and an attempt authorized for two slots delivered
one file twice. The profile decided what a credential IS and the command then
ignored the decision, which makes the profile's opacity a claim rather than a
property.

WHAT THIS IS INSTEAD. A CLOSED REGISTRY the user owns, privately, naming which
of their own files backs which exact (provider, reference) pair:

    {"schema": "baton.user-credential-sources/1",
     "sources": [{"provider": "...", "reference": "...", "path": "/abs/..."}]}

A registry with brokered sources may also name its `"broker_root": "/abs/..."`
(Job 049); see docs/BROKER-ACCOUNTS.md.

    python3 tools/dogfood_operator.py --grants G.json --evidence O.json \
        --credential-sources /home/<user>/.baton/credential-sources.json

FOUR PROPERTIES, and each is a rule below rather than a convention:

  EXACT SELECTION. The provider and the reference are matched TOGETHER and
  EXACTLY. There is no fallback of any shape -- not "the only entry", not a
  provider-only match, not a default source -- because every fallback is this
  module deciding a credential the profile did not name. And they are held to
  THE MANAGER'S OWN SHAPE and nothing narrower -- exact non-empty encodable
  text, the same thing `credentials.resolved_delivery` proves about the two
  values it reads out of the trusted profile. A grammar invented at this end
  would refuse a pair that end legitimately granted.
  AMBIGUITY REFUSES. Two entries for one (provider, reference) is a registry
  that does not say which file backs the pair, and picking either would be
  choosing a credential nobody chose. The whole registry is refused, whether
  or not the duplicated pair is the one being selected.
  PRIVATE, PROVED AT THE DESCRIPTOR. The registry and the selected source are
  each opened WITHOUT following a final symlink, proved to be an ordinary file
  owned by the effective uid carrying no group or other permission, and then
  read THROUGH THAT PROVED DESCRIPTOR. A name resolved a second time is a name
  something else can have replaced.
  NOTHING LEAVES BUT THE BEARER. `resolve` answers the credential text and
  nothing else. No content and no host source path reaches a grants file, an
  evidence record, a lifecycle record or any worker-visible document -- and
  because a refusal is prose that can be carried, RESOLVER REFUSALS NEVER
  NAME A PATH, A PROVIDER OR A REFERENCE. The explicit operator preflight
  names paths so permissions can be repaired, never credential contents. What a refusal names is ONE
  FIXED LABEL for the selection, the two values' encoded-byte WIDTHS, and the
  rule that failed; `_selection` below argues why a bounded prefix of an
  opaque value is not a safer quotation than the whole of it.

STANDARD LIBRARY ONLY, and it is deliberate rather than incidental. This is the
one piece a user reads before trusting the command with a path to their own
credential, so it stays small enough to read and imports nothing from the
manager. THE ONE THING IT DOES NOT SPELL is the bearer bound: `max_bearer` is a
required operand, so the manager's own `credentials.MAX_BEARER` governs the
read and there is no second copy of it here to drift.

IT READS NOTHING AT CONSTRUCTION. The approved lazy window -- no source read
and no attempt slot before activation -- is preserved by holding only the
operand's shape in `__init__`; the registry and the source are opened when the
delivery is materialized and never before.

AND IT HOLDS NOTHING BETWEEN CALLS. No cache, no lock, no module-level state:
two resolvers running concurrently over two registries are two independent
readers of two files, which is what lets one deployment supervise more than one
attempt without either of them learning about the other.
"""

import argparse
import json
import os
import hashlib
import stat
import time
import urllib.parse

# Imported as `tools.user_credentials` by the suite and the stack, and as a
# top-level `user_credentials` when a sibling tool runs as a script (see
# dogfood_operator): the broker must resolve either way.
try:
    from . import credential_broker
except ImportError:                                        # run as a script
    import credential_broker

__all__ = ["ENDING_MODES", "MAX_PATH", "MAX_REGISTRY_BYTES",
           "MAX_SOURCES", "OPERAND", "SCHEMA", "SourceRefusal",
           "Hold", "UserCredentialSources", "add_operand", "broker_target", "examine", "held_registry",
           "named_operand", "refused_in_ending", "preflight"]

# THE REGISTRY'S OWN CONTRACT, held by equality at both ends like every other
# closed document this deployment reads. A registry from another generation is
# refused on the way in rather than interpreted as this one.
SCHEMA = "baton.user-credential-sources/1"

# THE OPERAND, spelled once. The command's parser, the launcher's own reader
# and every refusal below take the name from here, so there is no second
# spelling for `--help` and the code to disagree about.
OPERAND = "--credential-sources"

# THE MODES THAT MUST NOT CARRY ONE. An abandonment ends an attempt whose
# material is proved gone, a handoff retry finishes one whose delivery is
# ADOPTED, and W61984's already-quiescent finalization touches the authority
# and nothing else -- it opens no engine, no home and no source at all. None of
# the three reads a registry, and an operand that asks one of them to is a
# contradiction rather than a spare word.
ENDING_MODES = ("--abandon", "--retry-handoff", "--finalize-quiescent")

# HOW MANY SOURCES ONE REGISTRY MAY NAME. The same bound the manager puts on
# one assignment's slots, for the same reason: a registry is read once per
# resolved slot and an unbounded list is an unbounded read.
MAX_SOURCES = 16

# HOW WIDE THE REGISTRY DOCUMENT ITSELF MAY BE, bounded AT THE READ rather than
# after it. Reading a file of unknown size into memory and then measuring it is
# a ceiling that admits the thing it exists to refuse.
MAX_REGISTRY_BYTES = 64 * 1024

# A SOURCE PATH'S WIDTH, and this one is the reader's own rather than the
# manager's, because it bounds a name THIS module passes to `os.open`.
MAX_PATH = 4096

_REGISTRY_MEMBERS = ("schema", "sources")
_SOURCE_MEMBERS = ("path", "provider", "reference")
# Job 03B: a brokered source names the account's own OAuth refresh endpoint.
_BROKER_MEMBERS = ("token_endpoint", "client_id")
WORKER_OAUTH_FORMAT = "claude-worker-oauth"
# Job 049: the provider file of a brokered source, by broker format.
BROKER_SOURCE_FILES = {credential_broker.CLAUDE_FORMAT: ".credentials.json", credential_broker.CODEX_FORMAT: "auth.json"}
# A dedicated or brokered source must outlive the delivering Run's own provider-turn ceiling, never less than this
# floor (`delivery_validity_seconds`, Job 0A9). Only a floor: never a substitute for a ceiling nobody gave.
MIN_WORKER_VALIDITY_SECONDS = 7200


class RunCeiling:
    """Job 0A9 (owner rule, round 4): THE provider-turn ceiling a credential delivery must outlive, handed to every
    delivery path as one required parameter. `of_run(jobs, run)` is Run `run`'s, read through its Job owner's one
    reader (`submission.boundary_seconds`, which refuses a Run its store does not hold) when a delivery first needs it;
    `fixed(seconds)` a stated value (a manual refresh's)."""

    def __init__(self, read, said):
        self._read, self.said, self._seconds = read, said, None

    @classmethod
    def of_run(cls, jobs, run):
        from baton_v12.job_manager import submission
        return cls(lambda: submission.boundary_seconds(jobs, run, "provider_turn"), "Run " + str(run))

    @classmethod
    def fixed(cls, seconds):
        return cls(lambda: seconds, "the stated ceiling")

    def seconds(self):
        if self._seconds is None:
            self._seconds = self._read()
        return self._seconds


def delivery_validity_seconds(ceiling):
    """Job 0A9: THE ONE VALUE every broker caller passes as `min_validity_seconds`: max(floor, the Run's ceiling); the
    broker's `required_seconds` adds its margin. A delivery with no ceiling (`ceiling` None) is refused before
    anything is read or delivered: there is no default."""
    if ceiling is None:
        raise SourceRefusal("this delivery names no Run provider-turn ceiling, and a brokered or dedicated credential "
                            "is delivered only for a Run whose ceiling it must outlive; nothing was delivered")
    return max(MIN_WORKER_VALIDITY_SECONDS, ceiling.seconds())


def required_validity_seconds(ceiling):
    """Job 0A9 (round 5): THE ONE FORMULA every check and every message uses -- the validity a delivered token needs
    for `ceiling`: max(MIN_WORKER_VALIDITY_SECONDS, ceiling) + the broker's margin (`credential_broker.required_seconds`)."""
    return credential_broker.required_seconds(delivery_validity_seconds(ceiling))


def longest_turn(lifetime):
    """Job 0A9 (round 5): the longest provider-turn ceiling a token living `lifetime` seconds outlives by
    `required_validity_seconds`; None when no ceiling fits (it lives less than the floor plus the margin)."""
    turn = lifetime - credential_broker.MIN_REFRESH_MARGIN_SECONDS
    return turn if turn >= 1 and required_validity_seconds(RunCeiling.fixed(turn)) <= lifetime else None


def for_run(provider, ceiling):
    """`provider` bound to `ceiling` for one delivery (`UserCredentialSources.for_run`); an injected capability that
    reads no registry (a deterministic fixture) is used as it is."""
    bound = getattr(provider, "for_run", None)
    return provider if bound is None else bound(ceiling)


# NO GROUP AND NO OTHER PERMISSION. `credentials.VOLATILE_FILE` is 0640 because
# the manager's slot is delivered to a runtime that already holds the
# configured workspace group. A USER'S OWN SOURCE is delivered to nobody: it is
# read by this command running as that user, so any bit outside the owner's is
# a grant the user did not have to make.
_PRIVATE = 0o077


class SourceRefusal(Exception):
    """A user credential source this reader will not use.

    Deliberately its own type rather than the operator's or the manager's.
    `OperatorRefusal` is a deployment saying it was asked for something it does
    not do and `ContractRefusal` is the manager judging its own contracts; this
    is a reader saying the user's own registry or source does not meet the
    private-file rules it is read under. The command translates it at its own
    boundary rather than this module reaching for a type it cannot import.
    """


class TooShortForTurn(SourceRefusal):
    """Job 0A9: a delivery whose freshly refreshed token cannot outlive the Run's provider-turn ceiling plus the broker
    margin (`credential_broker.TooShort`). Says the ceiling (`turn`, None when no Run ceiling was given), the token's
    `lifetime` and the `needed` seconds; nothing was delivered. Its exits are the delivering attempt's to attach (it
    knows the Run: `account_identities._Bound`), since a Run keeps its ceiling and only a new Run can take another."""

    def __init__(self, named, refusal, ceiling):
        self.turn, self.lifetime, self.needed = ceiling.seconds(), refusal.lifetime, refusal.needed
        # The longest ceiling this token outlives by the one formula; None when no ceiling fits.
        self.longest_turn = longest_turn(self.lifetime)
        ceiling = (f"this Run's provider-turn ceiling is {self.turn} seconds" if self.turn is not None
                   else "no Run ceiling was given")
        super().__init__(
            f"the brokered credential for {named} cannot outlive the provider turn: {ceiling}, so the delivery needs a "
            f"token valid for {self.needed} seconds (with the broker's margin), but the provider's freshly refreshed "
            f"token lives {self.lifetime} seconds; nothing was delivered and nothing was launched")


class LoginInUse(SourceRefusal):
    """Owner ruling 2026-12-24: the broker login is leased to another live holder and this delivery would refresh it
    (`credential_broker.LoginInUse`): a wait, never an ending."""

    def __init__(self, message, *, account, holders, root=None):
        super().__init__(message)
        self.account, self.holders, self.root = account, holders, root


class SelectionChanged(SourceRefusal):
    """Job 05U (rounds 4 to 6): the registry no longer resolves a selection to
    what the attempt was admitted with. Nothing was read.

    `actual` says what it resolves to now, for the caller's durable
    diagnostic: `{"format", "account", "source", "token_endpoint",
    "client_id"}` of a brokered entry (with
    `directory`, the `dev:inode` of the account directory the broker opened
    or `absent`, when it is the directory itself that differs; or, round 4,
    `{"format", "account", "unexaminable"}` with the cause when the source
    cannot be examined or parsed at all), `{"format",
    "path"}` of a plain one (with `file`, the `dev:inode` this reader opened
    or `absent`, when it is the file itself that differs), None when the
    registry is missing or unreadable or names no source. The message itself
    stays opaque."""

    def __init__(self, message, *, actual=None):
        super().__init__(message)
        self.actual = actual


def _refuse(message):
    raise SourceRefusal(message)


# WHAT A REFUSAL SAYS ABOUT A SELECTION, and it is a LABEL rather than either
# value.
#
# Review 2026-09-01T13-57-01Z [P1]. Every refusal about a selection here
# interpolated `{provider!r}` and `{reference!r}`, and that was survivable only
# while this reader was inventing a 64-character grammar for a provider and a
# 512-character one for a reference. Holding both to THE MANAGER'S OWN SHAPE --
# exact non-empty encodable text, with no width of its own -- is the correction
# that removed those ceilings, and it removed with them the accident that had
# been bounding this prose: a deployment whose profile legitimately maps a slot
# to a 60 KiB opaque reference would have put 60 KiB of it into a refusal that
# an operator's terminal, a report, and anything that ever carried either, then
# holds.
#
# AND A PREFIX IS NOT A SAFER COPY. A reference is opaque precisely because
# neither end reads a meaning out of it, so neither end can say which of its
# bytes are the harmless ones -- and the FIRST bytes of an opaque value are
# exactly the ones a naming scheme makes identifying. A bounded quotation of a
# value nobody may interpret is still a quotation.
#
# SO THE LABEL IS FIXED AND ONLY A WIDTH VARIES. Two encoded byte counts, which
# are integers THIS reader measured rather than text the profile chose, so a
# refusal is the same length whatever the pair is. Nothing is lost that the
# deployment does not already hold: the two values are in the trusted profile
# it wrote and in the registry the user wrote, and the widths are what tell an
# operator which of those two columns disagree.
_SELECTION = "a provider identity and opaque reference"


def _selection(provider, reference):
    """The one fixed label, plus the two widths and nothing else.

    Both operands are `_held_text`-proved at every site that calls this, so
    `encode` answers a length here rather than raising. BYTES rather than
    characters because `MAX_REGISTRY_BYTES` is the bound stated over the same
    document, and two numbers an operator compares should be in one unit.
    """
    return (f"{_SELECTION} of {len(provider.encode('utf-8'))} and "
            f"{len(reference.encode('utf-8'))} encoded bytes")


# -- the operand ---------------------------------------------------------------


def add_operand(parser):
    """Declare `--credential-sources` on the ONE public parser.

    Review 2026-08-30T14:36:46Z [P1], applied to the operand that replaced the
    one it was written about: a private pre-parser that stripped an operand
    before the public parser saw it left `--help` listing two operands while
    the launcher refused without a third. So the declaration lives here, one
    function, and everything that reads the operand -- the command and the
    launcher below -- reads it through this same declaration.
    """
    parser.add_argument(
        OPERAND, dest="credential_sources", metavar="PATH",
        help=f"path to this user's own private {SCHEMA} registry, which names "
             f"which of their files backs each exact provider and reference "
             f"the trusted profile resolves. Never a grants member and never "
             f"an environment variable: both are durable surfaces. Read once, "
             f"when the delivery is materialized, and never written back")
    return parser


class _Quiet(argparse.ArgumentParser):
    """A parser whose refusal RAISES rather than printing and exiting.

    `named_operand` is not the command's parser and must not answer like one:
    a malformed operand is reported by the public parser, in the public
    parser's own words, with the public parser's usage line.
    """

    def error(self, message):
        raise SourceRefusal(message)


def named_operand(argv):
    """The operand's value, read from argv THROUGH THE SAME DECLARATION.

    The launcher constructs the resolver before the command parses its own
    operands, because the resolver is one of the capabilities the command is
    given. That is not the stripped pre-parser the review forbade: the operand
    is still declared on the public parser by `add_operand`, so `--help` names
    it and the command still holds it -- this reads the same declaration a
    second time rather than hiding it.

    IT NEVER SPEAKS FOR THE PUBLIC PARSER. Anything it cannot read answers
    `None`, and the public parser then reports the operand in its own words.
    """
    parser = _Quiet(add_help=False, allow_abbrev=False)
    add_operand(parser)
    try:
        known, _rest = parser.parse_known_args(list(argv))
    except SourceRefusal:
        return None
    return known.credential_sources


def refused_in_ending(value, *, mode):
    """An ending mode carrying this operand is a CONTRADICTION, not a spare word.

    Every ending mode runs without a registry by construction: an abandonment
    proves material gone without ever opening it, a handoff retry ADOPTS the
    delivery the ordinary attempt already materialized, and a quiescent
    finalization performs no engine, home or source act of any kind. An operand
    naming a source is therefore asking a mode that opens nothing to open
    something, and ignoring it would let an operator believe a credential was
    delivered by a command that delivers none.
    """
    if mode not in ENDING_MODES:
        _refuse(f"a credential source operand is held for exactly "
                f"{', '.join(ENDING_MODES)}; this asks about {mode!r}")
    if value is not None:
        _refuse(f"{mode} reads no credential source registry and opens no "
                f"source: it ends or finishes an attempt whose credential is "
                f"adopted or already proved gone. {OPERAND} names material "
                f"this mode must not open, so it is refused rather than "
                f"ignored")
    return None


# -- the registry document ------------------------------------------------------


def _held_text(value, what):
    """THE MANAGER'S OWN SHAPE, and deliberately not one character more.

    Review 2026-09-01T13-04-03Z [P1]. This reader used to hold a provider
    identity to a 64-character alphanumeric-dot-dash-underscore grammar with an
    alphanumeric first character, and an opaque reference to 512 characters
    with no control characters in it. NOTHING SAYS EITHER OF THOSE. What the
    manager proves about the same two values, one file over in
    `credentials.resolved_delivery`, is `boundaries.identity` and
    `boundaries.text` -- exact non-empty encodable text -- and this end
    inventing a NARROWER grammar is this module deciding what a credential may
    be named, which is the exact property the profile's opacity exists to give.
    A deployment whose profile legitimately maps `vault/team` to a reference
    wider than 512 characters would have had its registry refused here for a
    rule nobody wrote.

    SO THE HOLD IS THE SHAPE AND NOTHING ELSE: exactly `str`, not empty, and
    encodable. Encodability is not a length or a character class -- it is the
    one thing "text" has to mean at both ends of a value read out of a UTF-8
    document and MEASURED into a refusal by `_selection`, and a lone surrogate
    is text neither end can write down or count the bytes of.

    AND THE WIDTH IS STILL BOUNDED, by the document rather than by a second
    rule: `MAX_REGISTRY_BYTES` is enforced AT THE READ, so no provider and no
    reference this function ever sees is wider than the registry it came out
    of. A bound stated twice is a bound that holds in one of the two places.
    """
    if type(value) is not str:
        _refuse(f"{what} is text; this is a {type(value).__name__}")
    if not value:
        _refuse(f"{what} is not empty")
    # THE ANSWER IS A FLAG AND THE REFUSAL IS RAISED OUTSIDE THE HANDLER, on
    # purpose. `UnicodeEncodeError` puts THE WHOLE OFFENDING VALUE in its own
    # text, and this same function holds a source path -- so a refusal raised
    # inside the handler would chain a `__context__` naming one, which is the
    # single thing no resolver refusal may carry.
    try:
        value.encode("utf-8")
        encodable = True
    except UnicodeEncodeError:
        encodable = False
    if not encodable:
        _refuse(f"{what} is text this reader can encode; a value neither end "
                f"of one reference can write down is not one it will match on")
    return value


def _document(value, what, members):
    if type(value) is not dict:
        _refuse(f"{what} is one JSON object; this is a "
                f"{type(value).__name__}")
    missing = sorted(one for one in members if one not in value)
    extra = sorted(one for one in value if one not in members)
    if missing or extra:
        _refuse(f"{what} is exactly {', '.join(members)}"
                + (f"; missing {', '.join(missing)}" if missing else "")
                + (f"; unexpected {', '.join(extra)}" if extra else ""))
    return value


def _held_path(value, what):
    """A source path, held to a shape -- and NEVER echoed into a refusal.

    Absolute because a relative one means whatever directory the command
    happened to be started from, and `..` refused because a canonical path is
    what this reader opens. Both are shape rules and neither is custody: the
    custody proof is `_proved_read`, at the descriptor, where it cannot be
    raced by a name resolved twice.

    THE WIDTH AND THE CONTROL CHARACTERS ARE THIS RULE'S OWN, and they stay
    here rather than in `_held_text` because they are true of a NAME THIS
    MODULE OPENS rather than of a value the manager also holds. `os.open`
    rejects an embedded NUL with a `ValueError` that is not a `SourceRefusal`,
    and a path is a value no resolver refusal may echo -- so a name
    this reader cannot state is refused before it is opened.
    """
    _held_text(value, what)
    if len(value) > MAX_PATH:
        _refuse(f"{what} is wider than the {MAX_PATH} characters this reader "
                f"holds")
    for one in value:
        if ord(one) < 0x20 or ord(one) == 0x7F:
            _refuse(f"{what} carries a control character; a name this reader "
                    f"cannot state is not one it will open")
    if not value.startswith("/"):
        _refuse(f"{what} is an absolute path; a relative one names whatever "
                f"directory this command was started from")
    if ".." in value.split("/"):
        _refuse(f"{what} traverses with `..`; a canonical path is what this "
                f"reader opens")
    return value


def held_registry(document):
    """The closed `baton.user-credential-sources/1` registry, proved as a whole.

    A PURE FUNCTION OVER A DOCUMENT, so the same hold is applied wherever a
    registry is believed and there is no chance of two answers. What it returns
    is a tuple of built-in triples rather than the caller's own objects: the
    selection below matches on values this function proved, never on members it
    reaches back into a caller's document for.
    """
    _document(document, "a user credential source registry",
              (*_REGISTRY_MEMBERS, "broker_root") if type(document) is dict and "broker_root" in document
              else _REGISTRY_MEMBERS)
    # Job 049: THE INSTANCE NAMES ITS BROKER ROOT. Optional for registries
    # written before it; when named, every brokered source must be exactly
    # <broker_root>/<claude-*|codex-*>/<provider file>, and either way one
    # registry's brokered sources share ONE root, so an instance can never
    # hold a second copy of an account in another root.
    broker_root = None
    if type(document) is dict and "broker_root" in document:
        broker_root = _held_path(document["broker_root"], "a registry broker root").rstrip("/") or "/"
    if document["schema"] != SCHEMA:
        _refuse(f"a user credential source registry says it is "
                f"{document['schema']!r} and this reader reads {SCHEMA!r}")
    sources = document["sources"]
    if type(sources) is not list:
        _refuse(f"a user credential source registry's sources are a list; "
                f"this is a {type(sources).__name__}")
    if not sources:
        # A REGISTRY NAMING NOTHING IS NOT A REGISTRY. Every selection over it
        # would refuse for the wrong reason -- "unknown" rather than "you
        # granted none" -- and an operator would read the answer as a mismatch
        # between their profile and their file.
        _refuse("a user credential source registry names at least one source; "
                "a registry naming none grants nothing and would refuse every "
                "selection as unknown")
    if len(sources) > MAX_SOURCES:
        _refuse(f"a user credential source registry names at most "
                f"{MAX_SOURCES} sources; this one names {len(sources)}")
    held = []
    seen = []
    roots = set()
    for entry in sources:
        brokered = type(entry) is dict and entry.get("format") in credential_broker.BROKER_FORMATS
        members = (*_SOURCE_MEMBERS, "format", *_BROKER_MEMBERS) if brokered else (*_SOURCE_MEMBERS, "format") if type(entry) is dict and "format" in entry else _SOURCE_MEMBERS
        _document(entry, "a user credential source", members)
        if "format" in entry and entry["format"] != WORKER_OAUTH_FORMAT and not brokered:
            _refuse("unsupported credential source format")
        # Job 06F round 5 (class A): a brokered source's token endpoint and client id are VALUES, examined where
        # they are used, by `examine` alone (a bad one holds that source with its cause); the registry only
        # requires the two members.
        # BOTH HELD THE SAME WAY THE MANAGER HOLDS THEM, and neither
        # interpreted. `credentials.resolved_delivery` proves the provider and
        # the reference of one slot's mapping as exact non-empty encodable
        # text, and the two ends of one pair must be held the same way or the
        # agreement holds at one of them: a registry refused here for a
        # grammar the profile never had is a credential this deployment
        # granted and this reader would not deliver.
        provider = _held_text(entry["provider"],
                              "a credential provider identity")
        reference = _held_text(entry["reference"],
                               "a credential provider reference")
        path = _held_path(entry["path"], "a credential source path")
        key = (provider, reference)
        if key in seen:
            _refuse(f"a user credential source registry names "
                    f"{_selection(provider, reference)} twice; a pair with "
                    f"two sources does not say which file backs it, and "
                    f"picking either would be choosing a credential nobody "
                    f"chose")
        seen.append(key)
        held.append({"provider": provider, "reference": reference,
                     "path": path})
        if "format" in entry:
            held[-1]["format"] = entry["format"]
        if brokered:
            held[-1].update(token_endpoint=entry["token_endpoint"], client_id=entry["client_id"])
            account = os.path.dirname(path)
            if broker_root is not None:
                expected = (BROKER_SOURCE_FILES[entry["format"]], entry["format"].split("-", 1)[0] + "-")
                if (os.path.dirname(account) != broker_root or os.path.basename(path) != expected[0]
                        or not os.path.basename(account).startswith(expected[1])):
                    _refuse(f"a brokered credential source for {_selection(provider, reference)} lies outside "
                            f"the registry's broker_root; each source is <broker_root>/{expected[1]}<name>/"
                            f"{expected[0]}, so the instance holds no second copy of an account in another root")
                held[-1]["broker_root"] = broker_root
            roots.add(credential_broker.root_of_source(path) or account)
    if len(roots) > 1:
        _refuse("a user credential source registry's brokered sources lie in more than one broker root; one "
                "instance uses one root: name it as broker_root and move every brokered source under it")
    return tuple(held)


UNEXAMINABLE = "unexaminable"


class Hold:
    """Job 06F round 5 (class A): WHAT `examine` COULD NOT EXAMINE OR PARSE, and why (`cause`, prose that names the
    value only by its label or a digest). It is NO IDENTITY: it equals nothing, itself included, and is never
    journalled. Every point that meets one holds the attempt with this cause. As a binding target it is
    `("unexaminable", cause)` (`target`)."""

    __slots__ = ("cause",)
    __hash__ = None

    def __init__(self, cause):
        self.cause = cause

    def __eq__(self, other):
        return False

    def __ne__(self, other):
        return True

    def __repr__(self):
        return f"Hold({self.cause!r})"

    def target(self):
        return (UNEXAMINABLE, self.cause)


def _digest(value):
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _said(shown, value):
    """A bounded recorded form: at most 64 characters of `shown`, with a digest of the WHOLE value, which is what
    tells two apart (Job 06F rounds 2 and 3: an endpoint's user, query and fragment are never in `shown`)."""
    return f"{shown if len(shown) <= 64 else shown[:64] + '...'} (sha256 {_digest(value)})"


def examine(kind, value, what):
    """Job 06F round 5 (class A): THE ONE EXAMINATION of every source and value an attempt is bound to.

    It answers a COMPARABLE IDENTITY, or a `Hold` naming `what` and why it
    could not be examined or parsed. Nothing else examines, and no caller
    catches an examination failure of its own: the gate, the second
    decision, the read, the broker's descriptors and `proved` all ask here.

    - `directory`: a path, opened as the broker opens it (`O_DIRECTORY`,
      links followed) and asked at that descriptor: `dev:inode`.
    - `file`: a plain source path, asked with `lstat` (the reader opens it
      `O_NOFOLLOW`, so the inode it would open is the path's own).
    - `descriptor`: a descriptor a reader opened, or the `OSError` its open
      raised: `dev:inode` by `fstat`.
    - `endpoint`: an https URL with a host (and a port number when it names
      a port): its recorded form, scheme, host and path only, with a digest.
    - `client`: non-empty text: its recorded form, bounded, with a digest.
    - `registry`: a credential source registry path: its held entries.

    For the first three and `registry`, only `FileNotFoundError` and
    `NotADirectoryError` are `absent`; every other failure is a `Hold`."""
    try:
        if kind == "endpoint":
            try:  # whatever cannot be parsed (`https://[broken`, a port that is no number) is no URL: one cause
                parts = urllib.parse.urlsplit(value) if type(value) is str and value.startswith("https://") else None
                port = parts and parts.hostname and parts.port
            except ValueError:
                parts = None
            if parts is None or not parts.hostname:
                return Hold(f"{what} is not an https URL with a host (sha256 {_digest(value) if type(value) is str else type(value).__name__})")
            return _said(f"{parts.scheme}://{parts.hostname}{':' + str(port) if port else ''}{parts.path}", value)
        if kind == "client":
            if type(value) is not str or not value:
                return Hold(f"{what} is not text")
            value.encode("utf-8")
            return _said(value, value)
        if kind == "registry":
            found = examine("file", value, what)
            return found if isinstance(found, Hold) or found == "absent" else _registry(
                _proved_read(value, limit=MAX_REGISTRY_BYTES, what=what))
        if kind == "directory":
            handle = os.open(value, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            try:
                found = os.fstat(handle)
            finally:
                os.close(handle)
        elif kind == "file":
            found = os.lstat(value)
        elif kind == "descriptor":
            if isinstance(value, OSError):
                raise value
            found = os.fstat(value)
        else:
            raise AssertionError("examine: unknown kind " + repr(kind))
        return f"{found.st_dev}:{found.st_ino}"
    except (FileNotFoundError, NotADirectoryError):
        return "absent"
    except SourceRefusal as refusal:
        return Hold(f"{what} could not be read ({refusal})")
    except (OSError, ValueError, TypeError, UnicodeError, KeyError) as failure:
        return Hold(f"{what} could not be examined ({type(failure).__name__})")


def broker_target(path, token_endpoint, client_id):
    """Job 06F: THE EXACT SOURCE A BROKERED ENTRY NAMES, `("broker", account, source, identity, endpoint, client)`.

    `source` is `<broker root, links resolved>/<account>/<login file>`, so two
    roots stay two sources even when their account links meet (round 3,
    C-c); without a root it is the account directory, links resolved.
    `identity` is `"<root>/<account>"`, each directory's `dev:inode` as the
    broker will open it (`absent` only when there is none), the root `-`
    when there is none. Not the file's: the broker and `account login`
    replace it by rename at every refresh. `endpoint` and `client` say where
    its refresh token is sent and as whom (round 2), as recorded.

    Every part is `examine`d (round 5, class A); the first that could not be
    is the answer, as `("unexaminable", cause)` (`Hold.target`)."""
    account, name = os.path.basename(os.path.dirname(path)), os.path.basename(path)
    root = credential_broker.root_of_source(path)
    if root is None:
        directory = os.path.realpath(os.path.dirname(path))
        source, identity = os.path.join(directory, name), ["-", examine("directory", directory, f"directory {directory} of broker account {account}")]
    else:
        root = os.path.realpath(root)
        source, identity = os.path.join(root, account, name), [
            examine("directory", root, f"broker root {root} of account {account}"),
            examine("directory", os.path.join(root, account), f"directory {os.path.join(root, account)} of broker account {account}")]
    values = [*identity, examine("endpoint", token_endpoint, f"the token endpoint of broker account {account}"),
              examine("client", client_id, f"the client id of broker account {account}")]
    held = next((one for one in values if isinstance(one, Hold)), None)
    return held.target() if held is not None else ("broker", account, source, "/".join(identity), values[-2], values[-1])


# -- the private read -----------------------------------------------------------


def _whole(handle, count):
    """Up to `count` bytes from one descriptor. `os.read` may answer fewer."""
    chunks = []
    read = 0
    while read < count:
        step = os.read(handle, count - read)
        if not step:
            break
        chunks.append(step)
        read += len(step)
    return b"".join(chunks)


def _proved_read(place, *, limit, what, proof_only=False, proved=None):
    """One private file, PROVED AT THE DESCRIPTOR and read through it.

    `O_NOFOLLOW` so a symbolic link standing where the file should be is
    refused as itself rather than resolved into whatever it points at -- the
    same rule the manager applies with `lstat` to its own volatile slots, in
    the form that leaves no window between the proof and the read.

    THEN `fstat` ON THAT DESCRIPTOR, and the read from the same one. Proving a
    path and then opening it again is a check-then-open race: what the second
    resolution finds is not necessarily what the first one proved.

    THREE FACTS, and each is a way somebody else could be governing the bytes:
    an ordinary file (a fifo would block this command and a directory is not a
    credential), owned by the effective uid, and carrying no group or other
    permission. A source another identity owns is one they may replace; a
    source another identity may read is one this reader should not treat as
    the user's own private material.

    `O_NONBLOCK` FOR ONE REASON ONLY: it is ignored for the ordinary file this
    is going to accept, and it is what keeps the REFUSAL of a named pipe from
    being a hang. Opening a fifo for reading blocks until somebody writes, so
    without it a registry naming one would stop this command inside the open
    rather than at the type check below.

    Resolver callers supply path-free labels. Operator preflight supplies an
    explicit path label, and proof_only checks sources without reading secrets.
    A resolver refusal is prose, and prose travels: into an
    operator's terminal, into a report, and -- if anything ever carried it --
    into a durable record. What failed is nameable without a host path.

    AND EVERY DESCRIPTOR FAILURE IS ONE OF THIS READER'S OWN OUTCOMES. Review
    2026-09-01T13-04-03Z [P1]: the open was translated and the two acts AFTER
    it were not, so an `fstat` that failed on the proved descriptor, and an
    `os.read` that failed part way through the registry or the source, left a
    bare `OSError` escaping a door that answers `SourceRefusal`. The command
    translates a `SourceRefusal` at its own boundary and lets nothing else
    through, so what an operator saw for an I/O error on their own file was a
    traceback rather than a refusal -- and an `OSError`'s own text carries
    `strerror` AND THE FILENAME, which a resolver refusal must never name. Both are bounded here, into the same path-free prose,
    and NEITHER SUBSUMES THE FOUR RULES AROUND IT: the open refusal, and the
    type, owner and mode refusals below, are raised as themselves and are not
    `OSError`s, so they pass through these translations untouched.

    Job 05U (round 6): `proved`, when given, is asked with THE DESCRIPTOR
    THIS READ USES (Job 06F: or the `OSError` its open raised), which it
    examines (`examine`), before any byte is read, and may refuse: it is how
    a caller holds the file read to one it validated earlier.
    """
    try:
        handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                         | os.O_NONBLOCK)
    except OSError as failure:
        if proved is not None:
            proved(failure)
        raise SourceRefusal(
            f"{what} could not be opened as an ordinary private file "
            f"({type(failure).__name__}); a final symbolic link, an absent "
            f"file and an unreadable one are all refused here") from None
    try:
        if proved is not None:
            # Job 06F round 5: the descriptor itself is examined there (`examine`), before anything else.
            proved(handle)
        try:
            found = os.fstat(handle)
        except OSError as failure:
            raise SourceRefusal(
                f"{what} could not be interrogated at the descriptor this "
                f"reader opened ({type(failure).__name__}); a file this "
                f"reader cannot ask about is not one it proves private") from None
        if not stat.S_ISREG(found.st_mode):
            _refuse(f"{what} is not an ordinary file; a credential is read "
                    f"from a file this user wrote, never from a device, a "
                    f"directory or a pipe something else is feeding")
        if found.st_uid != os.geteuid():
            _refuse(f"{what} is owned by uid {found.st_uid} and this command "
                    f"runs as {os.geteuid()}; a source this user does not own "
                    f"is one somebody else may replace between two reads")
        mode = stat.S_IMODE(found.st_mode)
        if mode & _PRIVATE:
            _refuse(f"{what} is mode {oct(mode)}; a user-scoped credential "
                    f"source carries no group and no other permission, "
                    f"because it is read by this user and delivered to nobody")
        if proof_only:
            return None
        # ONE MORE THAN THE BOUND, so a file that is too wide is DETECTED
        # rather than silently truncated into a different value.
        try:
            raw = _whole(handle, limit + 1)
        except OSError as failure:
            # AND A PARTIAL READ IS NOT A VALUE. `_whole` may already hold some
            # bytes when the descriptor fails; they are dropped with the
            # failure rather than answered, for the same reason a file wider
            # than the bound is refused whole -- a prefix of a credential is a
            # value nobody can use and everybody would believe.
            raise SourceRefusal(
                f"{what} could not be read through the descriptor this "
                f"reader proved ({type(failure).__name__}); a file this "
                f"reader cannot hold whole is not one it will deliver a part of") from None
    finally:
        os.close(handle)
    if len(raw) > limit:
        _refuse(f"{what} is wider than the {limit} bytes this reader holds; a "
                f"value this command cannot hold whole is not one it will "
                f"deliver a prefix of")
    return raw


def _registry(raw):
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_members)
    except (UnicodeDecodeError, ValueError, RecursionError) as broken:
        raise SourceRefusal(
            f"the credential source registry is one JSON document and "
            f"this one is not ({type(broken).__name__})") from None
    return held_registry(document)


def preflight(places):
    """Read-only operator proof of each registry and EVERY source it names.

    The launch reader remains the sole owner of descriptor/type/uid/mode
    policy. Source contents are neither read nor returned by this preflight.
    Paths are explicit operator diagnostics, not worker-visible resolver errors.
    """
    for place in dict.fromkeys(places):
        _held_path(place, "a credential source registry path")
        raw = _proved_read(place, limit=MAX_REGISTRY_BYTES,
                           what=f"credential source registry {place!r}")
        for source in _registry(raw):
            _proved_read(source["path"], limit=0, proof_only=True,
                         what=f"credential source {source['path']!r}")


# -- the resolver ----------------------------------------------------------------


class UserCredentialSources:
    """ONE ordinary command's resolver, over ONE user's own registry.

    CONSTRUCTED PER COMMAND and holding nothing but two operands. It is not a
    singleton, it takes no lock and it caches nothing: the registry is read
    when a slot is resolved, so a resolver built for an attempt that never
    reaches activation has opened nothing at all, and two of these running
    concurrently share no state to disagree about.

    RE-READ PER SLOT, deliberately. A memo across calls would be a cache whose
    contents nothing re-proves, and the registry is bounded precisely so that
    reading it once per resolved slot is an ordinary act. Every read carries
    its own private-file proof, which is the property a cached document would
    quietly drop.

    IT IS CALLABLE because `CredentialHome.materialize` asks its injected
    provider `provider(identity, reference)`. Being the callable itself rather
    than something a lambda closes over is what keeps the two operands from
    being discarded at the seam, which is the whole of the defect this module
    replaces.
    """

    __slots__ = ("place", "max_bearer", "refresher")

    def __init__(self, place, *, max_bearer, refresher=None):
        # THE MANAGER'S OWN BOUND, AS AN OPERAND. There is no default: a second
        # spelling of `credentials.MAX_BEARER` here would be a second bound
        # with nothing comparing the two, and the one that governs the bytes
        # must be the one the manager will hold the value to.
        if type(max_bearer) is not int or type(max_bearer) is bool \
                or max_bearer < 1:
            _refuse(f"a credential source reader is given the manager's own "
                    f"bearer bound as a positive whole number; this is "
                    f"{type(max_bearer).__name__} {max_bearer!r}")
        # `None` IS AN ORDINARY STATE AND NOT A CONSTRUCTION FAULT. A command
        # invoked with no operand still builds its resolver -- the refusal
        # belongs where the credential is asked for, so an attempt that never
        # reaches activation never learns that it would have had none.
        if place is not None:
            _held_path(place, "a credential source registry path")
        self.place = place
        self.max_bearer = max_bearer
        # Job 03B: the ONE refresh capability of brokered sources. Injected by
        # tests (a fake rotating provider); the production grant otherwise.
        self.refresher = credential_broker.HttpRefresher() if refresher is None else refresher

    def __call__(self, provider, reference):
        return self.resolve(provider, reference, ceiling=None)

    def resolve_file(self, provider, reference):
        """Explicit subscription-file selection; token behavior is unchanged."""
        return self.resolve(provider, reference, ceiling=None, subscription_file=True)

    def for_run(self, ceiling):
        """Job 0A9: this reader, delivering for a Run whose provider-turn ceiling is `ceiling` (`RunCeiling`)."""
        reader = self

        class ForRun:
            def __call__(self, provider, reference):
                return reader.resolve(provider, reference, ceiling=ceiling)

            def resolve_file(self, provider, reference):
                return reader.resolve(provider, reference, ceiling=ceiling, subscription_file=True)
        return ForRun()

    def resolve(self, provider, reference, *, ceiling, subscription_file=False, canonical=None):
        """The bearer for EXACTLY this provider and this reference.

        THE TWO OPERANDS ARE THE SELECTION. They arrive from
        `credentials.resolved_delivery`, which read them out of the trusted
        profile, and they are matched together and exactly against the user's
        own registry. Nothing here falls back: an unknown pair is refused, and
        so is a registry that names one pair twice.

        AND THE MATCH IS THE ONLY PLACE EITHER VALUE IS USED WHOLE. Every
        refusal below names them through `_selection`, which is a fixed label
        and two widths -- selection stays exact while the prose stays opaque.
        """
        provider = _held_text(provider, "a credential provider identity")
        reference = _held_text(reference, "a credential provider reference")
        named = _selection(provider, reference)
        if self.place is None:
            _refuse(f"this attempt delivers a credential for {named} and no "
                    f"{OPERAND} was named; a user's own credential source is "
                    f"granted explicitly or not at all")
        # Job 05U (round 6): `canonical`, when given, is the attempt's journalled BINDING: each
        # `(provider, reference)` pair to the exact target the gate validated for it -- `broker_target`,
        # `("plain", realpath, "dev:inode")` or `("unresolved",)`. This read is held to it pair by pair, and
        # every difference is the selection CHANGED (`SelectionChanged`, which the caller holds and journals),
        # never an ending: nothing is delivered. Only a pair bound as unresolved that is STILL missing is what
        # it always was, this reader's ordinary refusal.
        target = None if canonical is None else canonical.get((provider, reference))
        unresolved = target == ("unresolved",)
        entries = None
        if canonical is not None:
            # Job 06F round 5 (class A): the registry is examined like every source (`examine`). One that cannot
            # be read is held with its cause, whatever the pair was bound to; a missing one is a change of a
            # bound pair and, for a pair bound as unresolved, still the ordinary refusal below.
            found = examine("registry", self.place, "the credential source registry")
            if isinstance(found, Hold):
                raise SelectionChanged(f"{found.cause}; nothing is delivered for {named} until it can be read",
                                       actual=dict(unexaminable=found.cause))
            if found == "absent" and not unresolved:
                raise SelectionChanged(f"the credential source registry is absent; this attempt was admitted with a source for "
                                       f"{named} and nothing is delivered until the registry names it again", actual=None)
            entries = None if found == "absent" else found
        if entries is None:
            entries = _registry(_proved_read(self.place, limit=MAX_REGISTRY_BYTES, what="the credential source registry"))
        chosen = [one for one in entries
                  if one["provider"] == provider
                  and one["reference"] == reference]
        if not chosen:
            unknown = (f"the credential source registry names no source for "
                       f"{named}; an unknown selection is refused and there is "
                       f"no fallback -- not the only entry, not a provider-only "
                       f"match and not a default source, because every one of "
                       f"those is this reader choosing a credential the trusted "
                       f"profile did not name")
            if canonical is not None and not unresolved:
                # The attempt holds a journalled selection that resolved this pair (or never named it), so a
                # pair the registry no longer names is that selection CHANGED: nothing is delivered and the
                # caller holds. Keyed by the exact pair: another provider's unresolved reference of the same
                # name exempts nothing.
                raise SelectionChanged(unknown, actual=None)
            _refuse(unknown)
        # EXACTLY ONE, because `held_registry` refuses a duplicated pair.
        proved = None
        if canonical is not None:
            # THE ENTRY CHOSEN HERE IS THE ONE WHOSE BYTES WOULD BE DELIVERED, so holding it to its bound target
            # in this same read leaves no later alias and no second snapshot to disagree with what is delivered.
            brokered = chosen[0].get("format") in credential_broker.BROKER_FORMATS
            source = broker_target(chosen[0]["path"], chosen[0].get("token_endpoint"), chosen[0].get("client_id")) if brokered else None
            now = "a broker account" if brokered else "a plain source"
            if brokered and source[0] != "broker":
                # Class A: a source `examine` could not examine is held with its cause, whatever was admitted.
                raise SelectionChanged(f"the broker account {named} resolves to cannot be examined now; nothing is delivered from it",
                                       actual=dict(format=chosen[0]["format"], account=os.path.basename(os.path.dirname(chosen[0]["path"])),
                                                   unexaminable=source[1]))
            actual = (dict(format=chosen[0]["format"], account=source[1], source=source[2], token_endpoint=source[4],
                           client_id=source[5]) if brokered else
                      dict(format=chosen[0].get("format") or "plain", path=chosen[0]["path"]))
            if target is None:
                raise SelectionChanged(f"the credential source registry resolves {named} to {now}, and the selection this "
                                       f"attempt was admitted with binds no such pair; nothing is delivered from it", actual=actual)
            if unresolved:
                raise SelectionChanged(f"the credential source registry now resolves {named} to {now}, and it resolved to "
                                       f"no source when this attempt was admitted; nothing is delivered from it", actual=actual)
            was = "broker account" if target[0] == "broker" else "plain source"
            # (The account directory's own identity, target[3], is proven at the descriptor the broker opens.)
            if (target[:3] != source[:3] or target[4:] != source[4:] if brokered else
                    target[0] != "plain" or os.path.realpath(chosen[0]["path"]) != target[1]):
                other = ("the" if brokered and target[:3] == source[:3] else
                         "another source of the" if brokered and target[:2] == source[:2] else f"{now} other than the")
                again = " under another token endpoint or client id" if other == "the" else ""
                raise SelectionChanged(f"the credential source registry now resolves {named} to {other} "
                                       f"{was} this attempt was admitted with{again}; nothing is delivered from it", actual=actual)
            kind, what, admitted = ("directory", "broker account directory", target[3]) if brokered else ("file", "plain source", target[2])

            proved = descriptor_proof(admitted, kind=kind, what=what, named=named, actual=actual)
        if chosen[0].get("format") in credential_broker.BROKER_FORMATS:
            # Job 03B: the broker is the account's only refresher; the worker
            # receives an access-only file and never the refresh token.
            # Job 03J: Claude's mounted-readonly consumer materializes its slot
            # through the plain (non-file) resolver and mounts that slot as the
            # credentials file, exactly as for WORKER_OAUTH_FORMAT below; so a
            # Claude broker source answers there with the same access-only
            # document as text. Codex consumes only the subscription file.
            claude_text = not subscription_file and chosen[0]["format"] == credential_broker.CLAUDE_FORMAT
            if not subscription_file and not claude_text:
                _refuse(f"a brokered credential for {named} is delivered only as a subscription-login file; "
                        f"select a worker whose provider contract delivers a subscription file "
                        f"(Codex seeded home) or a Claude mounted-readonly worker")
            try:
                from baton_v12.worker_manager.credentials import DELIVERING_INTO
                delivered = credential_broker.access_only(
                    chosen[0]["path"], format=chosen[0]["format"], min_validity_seconds=delivery_validity_seconds(ceiling),
                    refresher=self.refresher, token_endpoint=chosen[0]["token_endpoint"], client_id=chosen[0]["client_id"],
                    root=chosen[0].get("broker_root"), proved=proved, holder=DELIVERING_INTO.get())
                return delivered.decode("utf-8") if claude_text else delivered
            except credential_broker.LoginInUse as refusal:
                # Owner ruling 2026-12-24: a wait, never an ending; the caller holds the attempt and names each holder.
                raise LoginInUse(f"the brokered credential for {named} waits: {refusal}", account=refusal.account,
                                 holders=refusal.holders, root=credential_broker.root_of_source(chosen[0]["path"])) from None
            except credential_broker.TooShort as refusal:
                raise TooShortForTurn(named, refusal, ceiling) from None
            except credential_broker.BrokerRefusal as refusal:
                raise SourceRefusal(f"the brokered credential for {named} is unavailable: {refusal}") from None
            except OSError as failure:
                raise SourceRefusal(f"the brokered credential for {named} is unavailable ({type(failure).__name__})") from None
        from baton_v12.provider_policy.home import MAX_SUBSCRIPTION_BYTES
        raw = _proved_read(chosen[0]["path"], limit=MAX_SUBSCRIPTION_BYTES if subscription_file else self.max_bearer,
                           what=f"the credential source for {named}", proved=proved)
        if chosen[0].get("format") == WORKER_OAUTH_FORMAT:
            return _worker_oauth(raw, subscription_file=subscription_file, ceiling=ceiling)
        if subscription_file:
            if not raw:
                _refuse("subscription-login file is incomplete")
            return raw
        try:
            # STRIPPED OF THE SURROUNDING WHITESPACE AN EDITOR ADDS, which is
            # what the operand this replaces did and is not part of a secret.
            bearer = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            raise SourceRefusal(
                f"the credential source for {named} is not text; a "
                f"materialized credential is text and the manager holds it "
                f"to that") from None
        if not bearer:
            _refuse(f"the credential source for {named} is empty; an empty "
                    f"file is not a credential, and delivering one would fail "
                    f"three layers away from its cause")
        return bearer


def descriptor_proof(admitted, *, kind, what, named, actual=None):
    """THE PROOF of the descriptors a read actually opened (`proved(*found)`), against the `admitted` identity
    (`broker_target`'s directory identity, or a plain file's `dev:inode`): the file, not only its path. Job 06F: of a
    brokered source, the root and account directories the broker opened (the root `-` when there is none), through
    which it does everything else. Each is examined by `examine` alone (round 5, class A): one that could not be is
    held with that cause, never compared. Shared by the delivery and the gate's read-only broker read (owner,
    2026-12-24: one proof for both)."""
    actual = actual or {}

    def proved(*found):
        held = ["-" if one is None else examine("descriptor", one, f"the {what} {named} resolves to") for one in found]
        hold = next((one for one in held if isinstance(one, Hold)), None)
        if hold is not None:
            raise SelectionChanged(f"{hold.cause}; nothing is delivered from it", actual=dict(actual, unexaminable=hold.cause))
        held = "/".join(held)
        if held != admitted:
            raise SelectionChanged(
                f"the {what} {named} resolves to is " + ("absent now" if held.endswith("absent") else f"another {kind} now")
                + f", not the {kind} this attempt was admitted with" + (" (which was absent)" if admitted.endswith("absent") else "")
                + "; nothing is delivered from it", actual=dict(actual, **{kind: held}))
    return proved


def _worker_oauth(raw, *, subscription_file, ceiling):
    """Validate a dedicated, non-refreshable Claude login; deliver it unchanged.

    This is the native Claude credential-file shape, prepared by the operator,
    not an interactive login copied from a host session. No refresh is attempted.
    Refusals deliberately contain neither source text nor decoder diagnostics.
    """
    try:
        text = raw.decode("utf-8")
        document = json.loads(text, object_pairs_hook=_unique_members)
    except (UnicodeError, ValueError, RecursionError):
        raise SourceRefusal("dedicated Claude credential is not unambiguous UTF-8 JSON") from None
    if type(document) is not dict or set(document) != {"claudeAiOauth"}:
        _refuse("dedicated Claude credential requires only claudeAiOauth")
    oauth = document["claudeAiOauth"]
    if type(oauth) is not dict or set(oauth) != {"accessToken", "expiresAt", "scopes"}:
        _refuse("dedicated Claude credential requires accessToken, expiresAt and scopes, with no refresh token")
    token = oauth["accessToken"]
    if (type(token) is not str or not token.startswith("sk-ant-oat01-")
            or len(token) <= len("sk-ant-oat01-") or not token.isascii()
            or any(not (one.isalnum() or one in "-_") for one in token)):
        _refuse("dedicated Claude credential requires a setup-token OAuth access token")
    expiry = oauth["expiresAt"]
    needed = delivery_validity_seconds(ceiling)
    if type(expiry) is not int or expiry <= (time.time() + needed) * 1000:
        _refuse(f"dedicated Claude credential must remain valid for more than {needed} seconds; provision a new dedicated token")
    if oauth["scopes"] != ["user:inference"]:
        _refuse("dedicated Claude credential requires only the user:inference scope")
    return raw if subscription_file else text


def _unique_members(pairs):
    """Reject ambiguous source selection and material without echoing members."""
    document = {}
    for key, value in pairs:
        if key in document:
            raise ValueError("duplicate credential member")
        document[key] = value
    return document
