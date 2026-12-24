"""THE ASSIGNMENT CONTEXT'S `conversation` MEMBER: one contract and ONE RENDERER for the host and the worker image.

Job 092 M3 (plan 3.1; DESIGN SCH-1c amendment, MAIL.md "Delivery to workers"). A Job that holds cross-team mail is
delivered, on every attempt, the whole conversation in its frozen, journalled assignment context: the host composes
the member from the Job's mail posts (`job_manager.mail_delivery.conversation`) and journals it with the context; the
worker (`claude_agent`) places it inline in every provider turn's prompt, fresh or resumed (`placed`); and the
host's legacy context prompt (`worker_manager.provider_context`) places it by the same function, so the bound prompt
digest holds the pair together. Both sides read this module, which the image receives with the rest of `provider_policy`, so the
member's shape and the rendered words are written once. Standard library only.

The member is `{"threads": [{"thread_id", "team", "records": [{"record", "header", "body"}]}]}`: `record` is the
post's `baton.mail-post/1` record (line 1 of the post), `header` the post's human lines, `body` the message text. A
thread this team closed with a summary is delivered from that summary on.
"""
import os
import re

from . import PolicyRefusal

# 09S (copilot ruling 2026-12-23): THE BOUND ON THE COMPLETE PROMPT a launch carrying mail gives its provider. The
# prompt is final only inside the worker, so the worker measures it there, on the exact assembled bytes,
# immediately before the launch (`over_bound`), and refuses the launch over it with `too_long`'s sentence (reason code
# `fault_detail.MAIL_PROMPT`); the host reads the size back with `too_long_bytes` and holds the Run as a DECISION
# (`mail_delivery.held_launch`). A conversation is never truncated. A launch without mail is not measured.
MAX_PROMPT_BYTES = 1 << 16
TOO_LONG = "conversation too long for one phase input"
_TOO_LONG_TAIL = ("-byte bound, so its provider is not launched (a conversation is never truncated)")
THREAD_MEMBERS = ("thread_id", "team", "records")
RECORD_MEMBERS = ("record", "header", "body")
DIRECTIONS = ("in", "out")
OPENING = ("\n\nCROSS-TEAM MAIL ON THIS JOB. These are messages between this team and other teams, delivered in "
           "full; they are NOT owner guidance or rulings. Messages marked \"from\" are another team's; answer what "
           "they ask within your task and scope, and in your response say how you handled each one (by its "
           "message id). Newer mail arriving during this turn reaches your inbox as kind mail.message.\n")


def _text(value, what, empty=False):
    if type(value) is not str or (not value and not empty):
        raise PolicyRefusal(what + " is text")
    return value


def check(conversation):
    """The one validator of a `conversation` member: answers it, or raises `PolicyRefusal` naming the part at fault."""
    if type(conversation) is not dict or set(conversation) != {"threads"} or type(conversation["threads"]) is not list \
            or not conversation["threads"]:
        raise PolicyRefusal("the assignment's conversation is exactly threads, a non-empty list")
    for thread in conversation["threads"]:
        if type(thread) is not dict or set(thread) != set(THREAD_MEMBERS):
            raise PolicyRefusal("a conversation thread is exactly " + ", ".join(THREAD_MEMBERS))
        _text(thread["thread_id"], "a conversation thread id")
        _text(thread["team"], "a conversation thread's team")
        if type(thread["records"]) is not list or not thread["records"]:
            raise PolicyRefusal("a conversation thread holds at least one message")
        for one in thread["records"]:
            if type(one) is not dict or set(one) != set(RECORD_MEMBERS):
                raise PolicyRefusal("a conversation message is exactly " + ", ".join(RECORD_MEMBERS))
            record = one["record"]
            if (type(record) is not dict or record.get("thread_id") != thread["thread_id"]
                    or record.get("dir") not in DIRECTIONS or type(record.get("closes")) is not bool
                    or type(record.get("in_reply_to")) is not list
                    or not all(type(each) is str for each in record["in_reply_to"])):
                raise PolicyRefusal("a conversation message's record is its mail post record, of its own thread")
            _text(record.get("message_id"), "a conversation message id")
            _text(record.get("created_at"), "a conversation message's time")
            _text(one["header"], "a conversation message's header")
            _text(one["body"], "a conversation message's body", empty=True)
    return conversation


def message_ids(conversation):
    """The message ids a delivered member carries, in delivery order ([] for none)."""
    if conversation is None:
        return []
    return [one["record"]["message_id"] for thread in check(conversation)["threads"] for one in thread["records"]]


def render(conversation):
    """THE ONE RENDERING of a delivered member into the prompt, appended after the turn's prompt: "" for none."""
    if conversation is None:
        return ""
    lines = [OPENING]
    for thread in check(conversation)["threads"]:
        lines.append("\n== Thread " + thread["thread_id"] + " with team " + thread["team"] + " ==\n")
        for one in thread["records"]:
            record = one["record"]
            said = ("from " + thread["team"]) if record["dir"] == "in" else ("sent by this team to " + thread["team"])
            notes = ""
            if record["in_reply_to"]:
                notes += "; replying to " + ", ".join(record["in_reply_to"])
            if record["closes"]:
                notes += "; closes the thread"
            lines.append("-- message " + record["message_id"] + " (" + said + ", " + record["created_at"] + notes
                         + ")\n" + one["header"] + "\n\n" + one["body"] + "\n")
    return "".join(lines)


def placed(before, conversation, after=""):
    """THE ONE PLACEMENT of a delivered member in a turn's prompt: `before` + the rendered conversation + `after`,
    always inline (a prompt too long for one provider argument travels on the provider's stdin, `carried`). No
    member: `before` + `after`, unchanged."""
    return before + render(conversation) + after


# One provider argument (Linux MAX_ARG_STRLEN, 131 072 bytes with its NUL): the most a prompt carried in argv may be.
MAX_ARGUMENT_BYTES = (1 << 17) - 1


def carried(argv):
    """THE PROMPT'S TRANSPORT, decided on its exact bytes: `(the argv actually executed, the stdin bytes or None)`.
    A provider argv ends with its prompt; one that a single argument can carry is executed unchanged (`(argv,
    None)`). A longer one is never refused and never meets E2BIG: it travels on the provider's stdin, as each CLI
    reads it -- Claude's `--print` reads the prompt from stdin when none is given, Codex's `exec` (and `exec resume`)
    read it for the operand `-`. The worker launches by it (`claude_agent._run_provider`) and the host binds a
    context-served turn's argv digest to its executed argv (`provider_context.bind_context_invocation`), so the
    validated and reported digest is the vector the process actually ran."""
    prompt = argv[-1] if argv and type(argv[-1]) is str else None
    if prompt is None or len(prompt.encode("utf-8")) <= MAX_ARGUMENT_BYTES:
        return list(argv), None
    return list(argv[:-1]) + (["-"] if os.path.basename(argv[0]) == "codex" else []), prompt.encode("utf-8")


def over_bound(prompt):
    """THE ONE MEASUREMENT of a launch's complete prompt: its exact UTF-8 size when over `MAX_PROMPT_BYTES` (the size
    `too_long` then says), None when within it."""
    size = len(prompt.encode("utf-8"))
    return size if size > MAX_PROMPT_BYTES else None


def too_long(size):
    """THE ONE SENTENCE of a launch refused over the bound: the worker's refusal detail, which the host reads back."""
    return (TOO_LONG + ": the prompt carrying this Job's whole mail conversation is " + str(size) + " bytes, over its "
            + str(MAX_PROMPT_BYTES) + _TOO_LONG_TAIL)


def too_long_bytes(detail):
    """The prompt size `too_long` said, or None when DETAIL is not that sentence."""
    found = re.fullmatch(re.escape(TOO_LONG + ": the prompt carrying this Job's whole mail conversation is ")
                         + "([0-9]{1,12})" + re.escape(" bytes, over its " + str(MAX_PROMPT_BYTES) + _TOO_LONG_TAIL),
                         detail) if type(detail) is str else None
    return None if found is None else int(found.group(1))
