"""Cross-team mail (Job 092, owner approval 2026-12-23; v12/docs/MAIL.md): THE ONE OWNER OF THE FORMAT. Host only.

Teams on one host exchange messages as files. A sender publishes one envelope (`baton.mail/1`, canonical JSON) into
the receiving team's mailbox `new/` once (`durable.create`: an existing name is never replaced), after persisting the
same bytes in its own `outgoing/`; it then moves its copy to `sent/`. Each message, sent or received, is also one Work
discussion post in the thread `mail-<thread_id>` on its conversation Job: line 1 of the post is the record
(`baton.mail-post/1`), then a short human header, then the body.

This module owns every shape: the envelope, the post record and its classification, the mailbox's directories, the
registry entry (`baton.mail-registry/1`) and the instance configuration (`baton.mail-config/1`); and the mailbox file
acts, each through `durable` and the one owned-path check (`provider_policy.home.private_directory`). It imports no
`tools` module: a team name is checked by the predicate the caller passes (`instance_name.project_name`).
"""
import json
import os
import re
import stat
from uuid import UUID

from . import durable

SCHEMA = "baton.mail/1"
POST_SCHEMA = "baton.mail-post/1"
SETTLE_SCHEMA = "baton.mail-settle/1"
REGISTRY_SCHEMA = "baton.mail-registry/1"
CONFIG_SCHEMA = "baton.mail-config/1"
READS = (SCHEMA,)

# A post is one Work discussion post (`authority.discussion.MAX_BODY_BYTES`, 16 384 bytes encoded): a record line of
# at most 1 024 bytes, a newline, a header of at most 512 bytes, a blank line, then the body.
MAX_BODY_BYTES = 14800
MAX_RECORD_BYTES = 1024
MAX_HEADER_BYTES = 512
MAX_REPLIES = 16
MAX_REGARDING = 8
MAX_SUBJECT_CHARS = 200
# The subject is the header's one free text; this many bytes keep the header inside its bound whatever the teams.
MAX_SUBJECT_BYTES = 360
# The one advice for a body over the cap (the receiver cannot read the sender's repository, so citing a file in it is
# no substitute).
SPLIT = ("send it as several messages in the same thread (the first one starts the thread; each later one names it "
         "with --job and --thread), each at most " + str(MAX_BODY_BYTES) + " bytes")
# A Job reference another team names (its display or canonical id), never resolved here.
JOB = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
# Any envelope file larger than this is no envelope: a bounded read.
MAX_ENVELOPE_BYTES = 6 * MAX_BODY_BYTES + 16384
MAX_DOCUMENT_BYTES = 65536

THREAD_PREFIX = "mail-"
# 092 M2: thread names only `mail` commands open (`mail-` conversations, `mailr-` the later transition receipts), so
# owner guidance in `job thread open|post` can never be read as mail.
RESERVED_PREFIXES = (THREAD_PREFIX, "mailr-")
LABELS = ("later", "mail")
NEW, DONE, BAD, OUTGOING, SENT, RECEIPTS = "new", "done", "bad", "outgoing", "sent", "receipts"
DIRECTORIES = (NEW, DONE, BAD, OUTGOING, SENT, RECEIPTS)
# What status calls a message in each of the sender's directories (r2 EDGE: never "unpublished").
SENDER_STATE = {OUTGOING: "publication not confirmed", SENT: "sent"}

MEMBERS = {"schema", "message_id", "thread_id", "in_reply_to", "from", "to", "subject", "regarding", "created_at",
           "body"}
OPTIONAL = {"closes"}
RECORD_MEMBERS = ("schema", "message_id", "thread_id", "dir", "team", "in_reply_to", "closes", "created_at")
DIRECTIONS = ("in", "out")


class MailRefusal(ValueError):
    """A mail document, operand or mailbox that cannot be used; the message says why and what fixes it."""


def _pairs(pairs):
    held = {}
    for key, value in pairs:
        if key in held:
            raise MailRefusal("the member " + repr(key) + " appears twice")
        held[key] = value
    return held


def canonical(document):
    """THE byte form of every mail document: the contracts' one canonical JSON (`contracts.canonical_bytes`)."""
    from .contracts.canonical import canonical_bytes
    return canonical_bytes(document)


def loads(payload, what):
    """One JSON object from `payload` (bytes), a duplicate member refused."""
    try:
        document = json.loads(payload.decode("utf-8"), object_pairs_hook=_pairs)
    except MailRefusal as refusal:
        raise MailRefusal(what + " is not one mail document: " + str(refusal)) from None
    except (UnicodeError, ValueError) as failure:
        raise MailRefusal(what + " is not valid UTF-8 JSON (" + str(failure) + ")") from None
    except RecursionError:
        # Review 09N r1 EDGE: a deeply nested document is no envelope, and never stops a scan.
        raise MailRefusal(what + " nests deeper than any mail document") from None
    if type(document) is not dict:
        raise MailRefusal(what + " is not a JSON object")
    return document


def is_uuid(value):
    """A canonical lowercase UUIDv4."""
    try:
        return type(value) is str and str(UUID(value)) == value and UUID(value).version == 4
    except ValueError:
        return False


def _uuid(value, what):
    if not is_uuid(value):
        raise MailRefusal(what + " is " + repr(value) + "; it is a lowercase UUIDv4")
    return value


def _team(value, what, team_name):
    if type(value) is not str or not team_name(value):
        raise MailRefusal(what + " is " + repr(value) + "; a team name follows the project-name rule (lowercase "
                          "letters, digits, '.', '_' and '-', at most 63 characters)")
    return value


def _job(value, what):
    if type(value) is not str or JOB.match(value) is None:
        raise MailRefusal(what + " is " + repr(value) + "; a Job reference is 1-64 letters, digits, '.', '_' or '-'")
    return value


def check_subject(value):
    if (type(value) is not str or not value.strip() or len(value) > MAX_SUBJECT_CHARS or "\n" in value or "\r" in value
            or not _text(value)):
        raise MailRefusal("the subject is 1-" + str(MAX_SUBJECT_CHARS) + " characters of text on one line")
    if len(value.encode("utf-8")) > MAX_SUBJECT_BYTES:
        raise MailRefusal("the subject is " + str(len(value.encode("utf-8"))) + " bytes of UTF-8; it is at most "
                          + str(MAX_SUBJECT_BYTES) + ": shorten it")
    return value


def _text(value):
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\x00" not in value


def check_body(value):
    """The body: nonblank text of at most MAX_BODY_BYTES of UTF-8. An over-cap body is refused with the fix: send it
    as several messages in the same thread (the receiver cannot read the sender's repository, so citing a file in it
    is no substitute)."""
    if type(value) is not str or not _text(value) or not value.strip():
        raise MailRefusal("the body is nonblank UTF-8 text")
    check_body_size(len(value.encode("utf-8")))
    return value


def check_body_size(size, whole=True):
    """THE ONE BODY BYTE LIMIT (review r2 K): `size` bytes of UTF-8 over MAX_BODY_BYTES are refused with the split
    advice. `whole` is False when `size` counts only a bounded read of a longer body, which is then "over" the cap."""
    if size > MAX_BODY_BYTES:
        raise MailRefusal("the body is " + (str(size) if whole else "over " + str(MAX_BODY_BYTES)) + " bytes of UTF-8 "
                          "and a message carries at most " + str(MAX_BODY_BYTES) + ": " + SPLIT + ". Nothing was sent")


def check_replies(values):
    values = list(values)
    if len(values) > MAX_REPLIES:
        raise MailRefusal("a message answers at most " + str(MAX_REPLIES) + " messages (in_reply_to); this one names "
                          + str(len(values)) + ": answer the rest in another message of the same thread")
    for value in values:
        _uuid(value, "a replied message id")
    if len(set(values)) != len(values):
        raise MailRefusal("in_reply_to names one message more than once")
    return values


def check_regarding(values, team_name):
    values = list(values)
    if len(values) > MAX_REGARDING:
        raise MailRefusal("a message is regarding at most " + str(MAX_REGARDING) + " Jobs; this one names " + str(len(values)))
    seen = set()
    for value in values:
        if type(value) is not dict or set(value) != {"team", "job"}:
            raise MailRefusal("each regarding entry is {team, job}")
        key = (_team(value["team"], "a regarding team", team_name), _job(value["job"], "a regarding Job"))
        if key in seen:
            raise MailRefusal("regarding names " + key[0] + "/" + key[1] + " more than once")
        seen.add(key)
    return values


def check_envelope(document, team_name):
    """`document` (already parsed) as a `baton.mail/1` envelope: the closed member set, every member's rule."""
    if type(document) is not dict:
        raise MailRefusal("an envelope is a JSON object")
    missing, extra = MEMBERS - set(document), set(document) - MEMBERS - OPTIONAL
    if missing or extra:
        raise MailRefusal("an envelope has exactly the members " + ", ".join(sorted(MEMBERS)) + " and optionally "
                          "closes; " + ("missing " + ", ".join(sorted(missing)) if missing else "")
                          + ("; " if missing and extra else "") + ("unknown " + ", ".join(sorted(extra)) if extra else ""))
    if document["schema"] != SCHEMA:
        raise MailRefusal("this build reads " + SCHEMA + ", not " + repr(document["schema"]))
    _uuid(document["message_id"], "message_id")
    _uuid(document["thread_id"], "thread_id")
    if type(document["in_reply_to"]) is not list:
        raise MailRefusal("in_reply_to is a list of message ids")
    check_replies(document["in_reply_to"])
    sender, receiver = document["from"], document["to"]
    if type(sender) is not dict or set(sender) != {"team", "job"}:
        raise MailRefusal("from is {team, job}")
    _team(sender["team"], "from.team", team_name)
    if sender["job"] is not None:
        _job(sender["job"], "from.job")
    if type(receiver) is not dict or set(receiver) != {"team"}:
        raise MailRefusal("to is {team}")
    _team(receiver["team"], "to.team", team_name)
    check_subject(document["subject"])
    if type(document["regarding"]) is not list:
        raise MailRefusal("regarding is a list of {team, job}")
    check_regarding(document["regarding"], team_name)
    if "closes" in document and document["closes"] is not True:
        raise MailRefusal("closes, when present, is true")
    from .authority.errors import Refusal
    from .authority.identity import check_timestamp
    try:
        check_timestamp(document["created_at"], what="created_at")
    except Refusal as refusal:
        raise MailRefusal(str(refusal)) from None
    check_body(document["body"])
    return document


def envelope(*, message_id, thread_id, in_reply_to, sender, sender_job, receiver, subject, regarding, closes,
             created_at, body, team_name):
    """One checked envelope document."""
    document = {"schema": SCHEMA, "message_id": message_id, "thread_id": thread_id, "in_reply_to": list(in_reply_to),
                "from": {"team": sender, "job": sender_job}, "to": {"team": receiver}, "subject": subject,
                "regarding": [dict(one) for one in regarding], "created_at": created_at, "body": body,
                **({"closes": True} if closes else {})}
    return check_envelope(document, team_name)


def parse_envelope(payload, team_name, what="the envelope"):
    """An envelope file's bytes, checked: bounded, UTF-8 JSON, no duplicate member, every rule."""
    if len(payload) > MAX_ENVELOPE_BYTES:
        raise MailRefusal(what + " is larger than any envelope (" + str(len(payload)) + " bytes)")
    try:
        return check_envelope(loads(payload, what), team_name)
    except MailRefusal as refusal:
        said = str(refusal)
        raise MailRefusal(said if said.startswith(what) else what + ": " + said) from None


def thread_name(thread_id):
    """The Work thread a mail thread is held in: `mail-<thread_id>`, 41 characters, a valid thread name."""
    return THREAD_PREFIX + _uuid(thread_id, "thread_id")


def record(document, direction, team):
    """The post record of `document` as `direction` ("in" or "out") with `team` (the other side)."""
    if direction not in DIRECTIONS:
        raise MailRefusal("a post record's dir is in or out")
    held = {"schema": POST_SCHEMA, "message_id": document["message_id"], "thread_id": document["thread_id"],
            "dir": direction, "team": team, "in_reply_to": list(document["in_reply_to"]),
            "closes": bool(document.get("closes")), "created_at": document["created_at"]}
    line = canonical(held)
    if len(line) > MAX_RECORD_BYTES:
        raise MailRefusal("the post record is " + str(len(line)) + " bytes; it is at most " + str(MAX_RECORD_BYTES))
    return held


def header(document):
    """The human lines after the record: the subject, then who wrote to whom."""
    text = "Subject: " + document["subject"] + "\nFrom " + document["from"]["team"] + " to " + document["to"]["team"]
    if len(text.encode("utf-8")) > MAX_HEADER_BYTES:
        raise MailRefusal("the header is over " + str(MAX_HEADER_BYTES) + " bytes: shorten the subject")
    return text


def post_text(document, direction):
    """The Work discussion post of one message: record line, header, blank line, body."""
    team = document["to"]["team"] if direction == "out" else document["from"]["team"]
    return canonical(record(document, direction, team)).decode("utf-8") + "\n" + header(document) + "\n\n" + document["body"]


def objective(document):
    """A conversation Job's objective: the rendered first message (header and body)."""
    return header(document) + "\n\n" + document["body"]


def post_record(thread, body):
    """THE CLASSIFICATION (r2 EDGE): a post is mail only when it is in a `mail-*` thread AND its line 1 is a valid
    `baton.mail-post/1` record of that thread; then its record, else None. Anything else is ordinary discussion."""
    if type(thread) is not str or not thread.startswith(THREAD_PREFIX) or type(body) is not str:
        return None
    line = body.split("\n", 1)[0].encode("utf-8")
    if len(line) > MAX_RECORD_BYTES:
        return None
    try:
        held = loads(line, "a post record")
    except MailRefusal:
        return None
    if (tuple(sorted(held)) != tuple(sorted(RECORD_MEMBERS)) or held["schema"] != POST_SCHEMA
            or not is_uuid(held["message_id"]) or not is_uuid(held["thread_id"]) or thread != THREAD_PREFIX + held["thread_id"]
            or held["dir"] not in DIRECTIONS or type(held["team"]) is not str or type(held["in_reply_to"]) is not list
            or not all(is_uuid(one) for one in held["in_reply_to"]) or len(held["in_reply_to"]) > MAX_REPLIES
            or type(held["closes"]) is not bool or type(held["created_at"]) is not str):
        return None
    from .contracts import ContractRefusal
    try:
        if canonical(held) != line:
            return None
    except ContractRefusal:
        return None
    return held


def post_parts(thread, body):
    """092 M3: (record, header, text) of a mail post (`post_text`'s three parts), or None for a post that is no mail."""
    held = post_record(thread, body)
    if held is None:
        return None
    rest = body.split("\n", 1)[1] if "\n" in body else ""
    header, _, text = rest.partition("\n\n")
    return held, header, text


def send_words(instance, *, to=None, subject=None, body_file=None, body=None, thread=None, job=None, reply_to=(),
               regarding=(), closes=False, request_id):
    """THE ONE argv words of `mail send` after the installed executable, `--instance` included (`mail send`'s own
    rerun steps and the launch hold's close-with-a-summary exit)."""
    words = ["mail", "send", "--instance", instance]
    for flag, value in (("--to", to), ("--subject", subject), ("--body-file", body_file), ("--body", body),
                        ("--thread", thread), ("--job", job)):
        if value is not None:
            words += [flag, value]
    for flag, values in (("--reply-to", reply_to), ("--regarding", regarding)):
        for value in values or ():
            words += [flag, value]
    return words + (["--closes"] if closes else []) + ["--request-id", request_id]


def setup_words(instance, **extra):
    """THE ONE argv words of `mail setup` after the installed executable (`mail`'s own setup exits and the launch
    hold's, when this instance's mail is not set up)."""
    words = ["mail", "setup", "--instance", instance]
    for flag, value in extra.items():
        words += ["--" + flag, value]
    return words


def settle_text(thread_id, message_id, reason):
    """092 M3: the owner's statement that message `message_id` needs no worker delivery (`mail settle`): line 1 a
    `baton.mail-settle/1` record, then the reason. Posted in the message's own `mail-<thread>` thread; it is no mail
    post (`post_record` reads None), so it never counts as a message."""
    _uuid(thread_id, "thread_id")
    _uuid(message_id, "message_id")
    if type(reason) is not str or not reason.strip() or "\x00" in reason:
        raise MailRefusal("a settle reason is nonblank text")
    text = canonical({"schema": SETTLE_SCHEMA, "thread_id": thread_id, "message_id": message_id}).decode("utf-8") \
        + "\nOwner settled message " + message_id + ": " + reason
    if len(text.encode("utf-8")) > MAX_BODY_BYTES:
        raise MailRefusal("a settle reason is at most about " + str(MAX_BODY_BYTES - 256) + " bytes")
    return text


def reserved(thread):
    """True for a thread name only `mail` commands open (`RESERVED_PREFIXES`), judged on its CANONICAL spelling
    (review 09N r1 C-e: the Authority lowercases `Mail-...` to `mail-...`). A name the Authority would refuse anyway
    is not reserved here."""
    from .authority.errors import Refusal
    from .authority.labels import canonical_label
    try:
        return canonical_label(thread, what="a Work thread name").startswith(RESERVED_PREFIXES)
    except Refusal:
        return False


def owes(work):
    """092 M4: whether a Job (its projected Work record) owes its mail, `turn`'s `owed`: every Job but a closed one,
    whose thread continues on a new Job holding a copy of its history."""
    return not (isinstance(work, dict) and work.get("status") == "closed")


def turn(rows, owed=True):
    """THE TURN STATE of one thread (plan 2.3), derived on read from its records in publication order:
    `for_us` the incoming messages no later outgoing record answers, `waiting` the outgoing ones no incoming record
    answers, `closed` when the last record closes the thread, `reopened_by` the message after the last closing one.
    092 M4, THE ONE OUTSTANDING POLICY: on a Job that does not owe its mail (`owed` False: a closed Job, whose thread
    continues on a new Job holding a copy of its history) nothing is for us or waiting; every view reads it here."""
    if not owed:
        return dict(turn(rows), for_us=[], waiting=[])
    side = {row["message_id"]: row["dir"] for row in rows}
    answered = {one for row in rows for one in row["in_reply_to"] if side.get(one, row["dir"]) != row["dir"]}
    shut = [number for number, row in enumerate(rows) if row["closes"]]
    return dict(for_us=[row["message_id"] for row in rows if row["dir"] == "in" and row["message_id"] not in answered],
                waiting=[row["message_id"] for row in rows if row["dir"] == "out" and row["message_id"] not in answered],
                closed=bool(rows) and rows[-1]["closes"],
                reopened_by=rows[shut[-1] + 1]["message_id"] if shut and shut[-1] + 1 < len(rows) else None)


def recorded(authority, thread_id, message_id, direction):
    """(the Work's canonical id, the post's body) of the `direction` post of `message_id` in a `mail-<thread_id>`
    thread, else None. Keyed by the thread and the record alone, never by a request binding, so it answers the same
    after a move (export and load keep threads and posts): THE ONE "was this message already recorded" read of send
    and intake."""
    name = thread_name(thread_id)
    for work in authority.work_of_thread(name):
        for post in authority.work_discussion(work, name)["posts"]:
            row = post_record(name, post["body"])
            if row is not None and row["message_id"] == message_id and row["dir"] == direction:
                return work, post["body"]
    return None


def records(discussion):
    """{thread name: [record, ...]} of every mail post in one Work's discussion (`Authority.work_discussion`), in
    publication order."""
    held = {}
    for post in discussion["posts"]:
        one = post_record(post["thread"], post["body"])
        if one is not None:
            held.setdefault(post["thread"], []).append(one)
    return held


def counts(discussion, owed=True):
    """092 M4 (owner 2026-12-23): THE COUNT of one Work's conversation, over its discussion (`records`; a post's
    line 1 is enough): `total` every mail post of its `mail-*` threads, in and out; `new` the incoming messages no
    later outgoing one answers ("for us", `turn`) and `waiting` the outgoing ones no incoming one answers, as message
    ids in publication order. The Jobs list's MAIL column, the TUI's Messages tab and `status` all read this; `owed`
    as `turn` says (False for a closed Job)."""
    threads = records(discussion if isinstance(discussion, dict) else {"posts": []}).values()
    turns = [turn(rows, owed) for rows in threads]
    return dict(total=sum(len(rows) for rows in threads), new=[one for held in turns for one in held["for_us"]],
                waiting=[one for held in turns for one in held["waiting"]])


def summary(discussion, owed=True):
    """092 M4: a Work's published mail member `{total, new, waiting}` (numbers, `counts`), or None without mail."""
    held = counts(discussion, owed)
    return dict(total=held["total"], new=len(held["new"]), waiting=len(held["waiting"])) if held["total"] else None


def threads(discussion, parts_of=None, owed=True):
    """092 M4: THE CONVERSATION of one Work's discussion, thread by thread in first-post order: `{thread_id, team,
    closed, reopened_by, for_us, waiting, messages: [{record, header, body}]}` (`turn`, `post_parts`). `mail show
    --job` prints it and the TUI's Messages tab tags each message from it. `parts_of(post)` reads one post's parts
    (default `post_parts`; a caller that already split its posts passes its own); `owed` as `turn` says."""
    held = {}
    for post in (discussion or {}).get("posts") or () if isinstance(discussion, dict) else ():
        parts = parts_of(post) if parts_of is not None else post_parts(post.get("thread"), post.get("body"))
        if parts is not None:
            held.setdefault(post["thread"], []).append(parts)
    result = []
    for name, rows in held.items():
        state = turn([one[0] for one in rows], owed)
        result.append(dict(thread_id=name[len(THREAD_PREFIX):], team=rows[-1][0]["team"], closed=state["closed"],
                           reopened_by=state["reopened_by"], for_us=state["for_us"], waiting=state["waiting"],
                           messages=[dict(record=record, header=header, body=body) for record, header, body in rows]))
    return result


# -- the registry and the instance configuration ------------------------------------------------------------------


CONFIG = os.path.join("config", "mail.json")


def config_path(destination):
    """Where instance `destination` keeps its one mail configuration (`<instance>/config/mail.json`)."""
    return os.path.join(str(destination), CONFIG)


def configured(destination, team_name):
    """Instance `destination`'s mail configuration (`baton.mail-config/1`), or None when mail is not set up."""
    payload = read_file(config_path(destination))
    if payload is None:
        return None
    return check_config(loads(payload, config_path(destination)), team_name)


def registry_path(config, team):
    return os.path.join(config["registry"], team + ".json")


def registered(config, team, team_name):
    """The registry entry of `team` in `config`'s registry, or None."""
    place = registry_path(config, team)
    payload = read_file(place)
    if payload is None:
        return None
    held = check_registry(loads(payload, place), team_name)
    if held["team"] != team:
        raise MailRefusal(place + " registers team " + held["team"] + ", not " + team)
    return held


def peers(destination, names, team_name):
    """092 M3 (rule D, the launch hold's close exits): what `mail send --to TEAM` would find now -- None when instance
    `destination`'s mail is not set up (or none is known), else {team: whether it is registered} for each name."""
    try:
        config = configured(destination, team_name) if destination else None
    except MailRefusal:
        config = None
    if config is None:
        return None
    found = {}
    for team in names:
        try:
            found[team] = bool(team_name(team)) and registered(config, team, team_name) is not None
        except (MailRefusal, OSError):
            found[team] = False
    return found


def registry_entry(*, team, mailbox, instance, seen_at, team_name):
    """One team's registry entry: where its mailbox is, what it reads and which instance owns it."""
    return check_registry({"schema": REGISTRY_SCHEMA, "team": team, "mailbox": mailbox, "reads": list(READS),
                           "instance": instance, "seen_at": seen_at}, team_name)


def check_registry(document, team_name):
    if type(document) is not dict or set(document) != {"schema", "team", "mailbox", "reads", "instance", "seen_at"}:
        raise MailRefusal("a registry entry has exactly schema, team, mailbox, reads, instance and seen_at")
    if document["schema"] != REGISTRY_SCHEMA:
        raise MailRefusal("this build reads registry entries " + REGISTRY_SCHEMA + ", not " + repr(document["schema"]))
    _team(document["team"], "the registered team", team_name)
    for key in ("mailbox", "instance"):
        if type(document[key]) is not str or not os.path.isabs(document[key]):
            raise MailRefusal("the registered " + key + " is an absolute path")
    if type(document["reads"]) is not list or not all(type(one) is str for one in document["reads"]):
        raise MailRefusal("the registered reads is a list of format names")
    if type(document["seen_at"]) is not str:
        raise MailRefusal("the registered seen_at is a time")
    return document


def config_document(*, team, registry, mailbox, project, team_name):
    return check_config({"schema": CONFIG_SCHEMA, "team": team, "registry": registry, "mailbox": mailbox,
                         "project": project}, team_name)


def check_config(document, team_name):
    if type(document) is not dict or set(document) != {"schema", "team", "registry", "mailbox", "project"}:
        raise MailRefusal("the mail configuration has exactly schema, team, registry, mailbox and project")
    if document["schema"] != CONFIG_SCHEMA:
        raise MailRefusal("this build reads mail configuration " + CONFIG_SCHEMA + ", not " + repr(document["schema"]))
    _team(document["team"], "the configured team", team_name)
    for key in ("registry", "mailbox"):
        if type(document[key]) is not str or not os.path.isabs(document[key]):
            raise MailRefusal("the configured " + key + " is an absolute path")
    if type(document["project"]) is not str or not document["project"]:
        raise MailRefusal("the configured project is a project UUID")
    return document


def read_file(path, limit=MAX_DOCUMENT_BYTES):
    """The bytes of the regular file at `path`, opened without following a link, at most `limit`; None when absent."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as failure:
        raise MailRefusal("cannot read " + str(path) + " (" + (failure.strerror or type(failure).__name__) + ")") from None
    with os.fdopen(handle, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise MailRefusal(str(path) + " is not a regular file")
        payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise MailRefusal(str(path) + " is larger than " + str(limit) + " bytes")
    return payload


def write_document(path, document):
    """Replace the private document at `path` (registry entry, configuration) durably and atomically."""
    durable.replace(path, canonical(document) + b"\n", mode=0o600, exact_mode=0o600)
    return path


# -- the mailbox -----------------------------------------------------------------------------------------------------


def private(path, what):
    """A held read descriptor of directory `path`, proved private (`provider_policy.home.private_directory`)."""
    from .provider_policy import PolicyRefusal
    from .provider_policy.home import private_directory
    try:
        return private_directory(path)
    except FileNotFoundError:
        raise MailRefusal(what + " " + path + " does not exist") from None
    except (PolicyRefusal, OSError) as failure:
        raise MailRefusal(what + " " + path + " is not a private directory of this user (absolute, reached through "
                          "no link, owned by this user, mode 0700): " + str(failure)) from None


def make_private(path):
    """Make directory `path` and every missing parent, each mode 0700 and durable; an existing one is left as is."""
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    if parent != path and not os.path.isdir(parent):
        make_private(parent)
    durable.make_directory(path, 0o700)
    return path


def make_mailbox(mailbox):
    """A mailbox and its directories, made where absent, then every one proved private."""
    make_private(mailbox)
    for name in DIRECTORIES:
        durable.make_directory(os.path.join(mailbox, name), 0o700)
    check_mailbox(mailbox, DIRECTORIES)
    return mailbox


def check_mailbox(mailbox, names=(NEW,)):
    """That `mailbox` and its directories `names` are private directories (a maildir), or a refusal."""
    for path, what in [(mailbox, "the mailbox")] + [(os.path.join(mailbox, name), "the mailbox directory")
                                                      for name in names]:
        os.close(private(path, what))
    return mailbox


class Locked(Exception):
    """Another process holds the mailbox lock (`locked(..., wait=False)`)."""


def locked(mailbox, *, wait=True):
    """The mailbox's one intake lock (`<mailbox>/.lock`, an exclusive `flock`), as a held descriptor to close: the
    serving manager and `mail receive` never read `new/` at once, and (09T) a review acceptance holds it while it
    samples and commits its mail cutoff (`job_manager.mail_delivery.at_verdict`), so no message is recorded in
    between. With `wait` False a held lock raises Locked."""
    import fcntl
    fd = os.open(os.path.join(mailbox, ".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        os.close(fd)
        raise Locked(mailbox) from None
    except BaseException:
        os.close(fd)
        raise
    return fd


def message_file(message_id):
    return _uuid(message_id, "message_id") + ".json"


def held(mailbox, message_id):
    """(the sender directory, the bytes) of this team's own copy of a message: outgoing/ before sent/; (None, None)."""
    for name in (SENT, OUTGOING):
        payload = read_file(os.path.join(mailbox, name, message_file(message_id)), MAX_ENVELOPE_BYTES)
        if payload is not None:
            return name, payload
    return None, None


def persist_outgoing(mailbox, message_id, payload):
    """Write the sender's copy into `outgoing/` once, BEFORE anything else; an existing copy must be these bytes."""
    fd = private(os.path.join(mailbox, OUTGOING), "the mailbox directory")
    try:
        try:
            durable.create(message_file(message_id), payload, mode=0o600, directory=fd, exact_mode=0o600)
        except FileExistsError:
            pass
    finally:
        os.close(fd)
    if read_file(os.path.join(mailbox, OUTGOING, message_file(message_id)), MAX_ENVELOPE_BYTES) != payload:
        raise MailRefusal("the copy of message " + message_id + " in outgoing/ holds other bytes; nothing was published")
    return OUTGOING


def discard_outgoing(mailbox, message_id):
    """Remove this team's copy from outgoing/ when its message was never recorded, so nothing publishes it."""
    fd = private(os.path.join(mailbox, OUTGOING), "the mailbox directory")
    try:
        try:
            os.unlink(message_file(message_id), dir_fd=fd)
        except FileNotFoundError:
            return False
        durable.sync_directory(fd)
        return True
    finally:
        os.close(fd)


def publish(mailbox, message_id, payload):
    """Publish `payload` into the receiving `mailbox`'s new/ ONCE. True when published now; False when the name was
    already there (an earlier run published it)."""
    fd = private(os.path.join(mailbox, NEW), "the receiving mailbox directory")
    try:
        durable.create(message_file(message_id), payload, mode=0o600, directory=fd, exact_mode=0o600)
        return True
    except FileExistsError:
        return False
    finally:
        os.close(fd)


def _move(mailbox, source, target, message_id):
    """THE ONE MAILBOX MOVE: `<source>/<id>.json` to `<target>/`, both directories proved private. False when the
    source holds no such file (already moved)."""
    held = private(os.path.join(mailbox, source), "the mailbox directory")
    try:
        into = private(os.path.join(mailbox, target), "the mailbox directory")
        try:
            name = message_file(message_id)
            try:
                durable.move(name, name, source_directory=held, target_directory=into)
            except FileNotFoundError:
                return False
            return True
        finally:
            os.close(into)
    finally:
        os.close(held)


def settle(mailbox, message_id, target, reason=None):
    """092 M2, the receiver: move `new/<id>.json` to `target` (done/ or bad/) once; a bad one first gets its
    `<id>.reason`. Already moved is the same answer."""
    if target == BAD and reason is not None:
        fd = private(os.path.join(mailbox, BAD), "the mailbox directory")
        try:
            try:
                durable.create(_uuid(message_id, "message_id") + ".reason", (reason.rstrip("\n") + "\n").encode("utf-8"),
                               mode=0o600, directory=fd, exact_mode=0o600)
            except FileExistsError:
                pass
        finally:
            os.close(fd)
    _move(mailbox, NEW, target, message_id)
    return target


def settle_sent(mailbox, message_id):
    """Move the sender's copy from outgoing/ to sent/ (publication confirmed); already moved is the same answer."""
    if not _move(mailbox, OUTGOING, SENT, message_id) and held(mailbox, message_id)[0] != SENT:
        raise MailRefusal("message " + message_id + " is in neither outgoing/ nor sent/")
    return SENT


def entries(mailbox, name):
    """The message ids in one mailbox directory, sorted, staging names and other entries skipped."""
    fd = private(os.path.join(mailbox, name), "the mailbox directory")
    try:
        names = os.listdir(fd)
    finally:
        os.close(fd)
    return sorted(one[:-5] for one in names if not durable.is_staging(one) and one.endswith(".json") and is_uuid(one[:-5]))
