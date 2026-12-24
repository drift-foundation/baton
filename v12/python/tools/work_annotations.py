"""Operator threads, discussion and tags on one Work, by its compact Work ID.

These verbs exist so a captured Work can be discussed and organized BEFORE any
Job exists and under the same Work ID afterwards: the relations live on the
Work row in the Authority, so nomination neither copies nor reattaches them.
`--work` takes the compact operator-facing Work ID or the full canonical
identity; the authority resolves the spelling once and journals the canonical
one, so an exact retry converges whichever spelling the retry used.

WHAT THESE VERBS NEVER DO. No verb here nominates, schedules, claims, reopens
or re-authorizes anything -- the authority operations they reach are archive
metadata like labels, permitted whatever the Work's phase. The mutations are
installed-owner acts (the same authentication capture and prerequisites use);
the reads open the store read-only and take no write lock on a deployment
somebody is serving from.
"""
from tools import command_errors
import argparse
import json
import sys

__all__ = ["main"]

READS = ("discussion", "tags")

# The same journal-key bound `work_command` states for its derived act
# identities; a longer derivation is refused here, naming the bound.
MAX_OPERATION_ID = 160


def _derived(operation_id, suffix):
    from baton_v12.authority.errors import Refusal

    held = operation_id + ":" + suffix
    if len(held) > MAX_OPERATION_ID:
        raise Refusal(
            f"this command derives the operation identity {held!r} for its "
            f"{suffix} act, and a durable identity is at most "
            f"{MAX_OPERATION_ID} characters; supply a shorter --request-id")
    return held


def _progress_line(places, job, text, operation_id, author=None):
    """05N: the complete `job progress` line a refusal names as its fix. Every
    operand is shell-quoted, so the printed line pastes as one command whatever
    the instance path, text or author holds. A value that begins with "-"
    (text such as `--help`) is emitted joined to its option, `--text=VALUE`,
    as ONE quoted word: spelled apart, the installed parser reads it as an
    option (review round 3)."""
    words = ["job", "progress", job]
    for option, value in (("--instance", places["instance"]), ("--text", text), ("--request-id", operation_id),
                          ("--as", author)):
        if value is not None:
            words += command_errors.option(option, value)
    return command_errors.command_text(words)


def _progress_owner(selector, selector_path):
    """05N: the authenticated installed owner for a progress status.

    The shared owner gate (`manual_job._owner_actor`: this account, the
    canonical selector, owner-controlled install inputs and stores) and
    nothing of the worker configuration: the owner's own status and an exact
    retry must work while deployment.json is missing (review round 3). The
    capability names no source -- a status selects none -- and no worker set:
    the Authority binds the membership itself."""
    from baton_v12.authority.catalog import _Owner
    from tools.manual_job import _owner_actor
    return _Owner(**_owner_actor(selector, selector_path), sources=())


def _check_progress(taken, selector, places, owner):
    """05N: refuse before any act, naming EVERY fault and one complete retry.

    The faults come from the Authority's own validator (`progress_faults`),
    the one the setter applies; an exact retry of an accepted status has none.
    The retry fixes every fault at once -- a fresh request id, the owner as
    author, the text cut or replaced -- and keeps what was valid (a valid
    delegated --as stays). It is then validated by the SAME validator before
    it is printed; one that would still be refused is never offered, and the
    diagnostic says which fault cannot be fixed instead."""
    import uuid
    from baton_v12.authority import Authority
    from baton_v12.authority.errors import Refusal
    from baton_v12.authority.progress import MAX_CHARACTERS
    with Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority:
        work_id = authority.resolve_work(taken.work)
        job = authority.work_display_id(work_id) or work_id
        name = (authority.work_capture(work_id) or {}).get("display_name") or job

        def faults(text, author, request):
            return authority.progress_faults(owner, work=work_id, text=text, operation_id=request, author=author)

        text, author, request = taken.text, taken.author, taken.operation_id
        found = faults(text, author, request)
        if not found:
            return _progress_line(places, job, text, request, author)
        said = []
        if "request" in found:
            said.append(found["request"] + "; the retry carries a fresh request id")
        if "conflict" in found:
            said.append(found["conflict"] + "; a new status needs a new request id")
        if "author" in found:
            # No retry can keep this author: a worker never is one, and an
            # unreadable membership has no command here that restores it.
            said.append(found["author"] + "; no retry can keep --as " + repr(author) + " now, so the retry records the "
                        "status under the installed owner (it omits --as)")
            author = None
        if "text" in found:
            example = "Working on " + name[:200]
            if type(text) is str and len(text) > MAX_CHARACTERS:
                kept = text[:MAX_CHARACTERS]
                said.append(f"a progress status is at most {MAX_CHARACTERS} characters and this one has {len(text)}; "
                            f"Cut {len(text[MAX_CHARACTERS:])} character{'s' if len(text[MAX_CHARACTERS:]) != 1 else ''}"
                            + (f" (the retry keeps its first {MAX_CHARACTERS} characters)" if kept.strip() else
                               f"; its first {MAX_CHARACTERS} characters are blank, so Say what is happening now instead"))
                text = kept if kept.strip() else example
            elif type(text) is str and not text.strip():
                said.append("a progress status must be nonblank; Say what is happening now")
                text = example
            else:
                said.append(found["text"] + "; the retry says what is happening now instead")
                text = example
        if {"request", "conflict"} & set(found):
            request = str(uuid.uuid4())
        elif author != taken.author or text != taken.text:
            request = request if faults(text, author, request).get("conflict") is None else str(uuid.uuid4())
        left = faults(text, author, request)
        if left:
            raise Refusal("; ".join(said) + "; nothing was recorded, and no retry can be proposed because "
                          + "; ".join(left.values()))
        raise Refusal("; ".join(said) + "; nothing was recorded. Retry: `"
                      + _progress_line(places, job, text, request, author) + "`")


def main(argv=None, *, stream=None, prog=None, verb=None):
    """`verb` is set when the CLI rename table serves `admin upgrade-display-ids`
    (01L S6a); the `work` family no longer offers that verb."""
    from baton_v12.authority import Authority
    from baton_v12.authority.errors import Refusal
    from tools import instance, project_catalog

    admin = verb == "upgrade-display-ids"
    parser = command_errors.ArgumentParser(
        prog=(prog.rsplit(" ", 1)[0] if prog else "baton-v12-stack admin") if admin else "baton-v12-stack work",
        description=__doc__)
    verbs = parser.add_subparsers(dest="verb", required=True)
    argv = list(sys.argv[1:] if argv is None else argv)
    if admin:
        argv = [verb, *argv]

    def shared(one, *, acting):
        one.add_argument("--instance", required=True)
        one.add_argument("--work", required=True,
                         help="the compact Work ID (W1846) or the full canonical identity")
        if acting:
            command_errors.request_id(one, dest="operation_id", required=True)

    if admin:
        upgrade = verbs.add_parser("upgrade-display-ids", help="assign stable three-character references to the existing backlog")
        upgrade.add_argument("--instance", required=True)
    else:
        _work_verbs(verbs, shared)
    taken = parser.parse_args(argv)
    return _perform(taken, stream)


def _work_verbs(verbs, shared):
    opening = verbs.add_parser("open-thread", help="open one named discussion thread on one Work")
    shared(opening, acting=True)
    opening.add_argument("--thread", required=True)

    posting = verbs.add_parser("post", help="post to one open thread of one Work")
    shared(posting, acting=True)
    posting.add_argument("--thread", required=True)
    posting.add_argument("--body", required=True)

    # 05N: a Job's progress status (owner rulings 2026-12-16).
    stating = verbs.add_parser("progress", help="set the Job's progress status: one short 'what is happening now' "
                                                "sentence, at most 255 characters; every status is kept")
    shared(stating, acting=True)
    stating.add_argument("--text", required=True, help="the status, at most 255 characters; never truncated")
    stating.add_argument("--as", dest="author", default=None, metavar="PARTICIPANT",
                         help="the participant the status is from (team.member), when not the owner; the "
                              "authenticated owner account attests it and both are recorded")

    reading = verbs.add_parser("discussion", help="one Work's threads and posts, in order")
    shared(reading, acting=False)
    reading.add_argument("--thread", default=None)

    tagging = verbs.add_parser("tag-work", help="set key=value tags on one Work")
    shared(tagging, acting=True)
    tagging.add_argument("--tag", required=True, action="append", metavar="KEY=VALUE",
                         help="one key=value tag, repeatable; a bare key is a "
                              "label, which has its own verbs")

    untagging = verbs.add_parser("untag-work", help="remove tag keys from one Work")
    shared(untagging, acting=True)
    untagging.add_argument("--tag", required=True, action="append", metavar="KEY")

    asking = verbs.add_parser("tags", help="one Work's current tags")
    shared(asking, acting=False)


def _unreserved(taken):
    """092 M2: `mail-` and `mailr-` thread names belong to `mail` commands, so owner guidance posted here can never be
    read as another team's message. Refused before anything is opened, naming the `mail send` that writes there."""
    from baton_v12 import mail
    from baton_v12.authority.errors import Refusal
    if taken.verb not in ("open-thread", "post") or not mail.reserved(taken.thread):
        return
    words = ["mail", "send", "--instance", taken.instance, "--job", taken.work, "--to", "<team>", "--subject",
             "<subject>", "--body-file", "<file>"]
    # The conversation the name meant, by its canonical (lowercased) spelling, as the Authority would store it.
    named = taken.thread.lower()
    if taken.verb == "post" and named.startswith(mail.THREAD_PREFIX) and mail.is_uuid(named[len(mail.THREAD_PREFIX):]):
        words += ["--thread", named[len(mail.THREAD_PREFIX):]]
    raise Refusal("the thread name " + repr(taken.thread) + " is reserved for cross-team mail (names starting with "
                  + " or ".join(mail.RESERVED_PREFIXES) + "); write to another team with "
                  + command_errors.command_text(words + ["--request-id", "<new-uuid>"])
                  + ", or name another thread. Nothing was recorded")


def _perform(taken, stream):
    from baton_v12.authority import Authority
    from baton_v12.authority.errors import Refusal
    from baton_v12.authority.progress import Busy
    from tools import instance, project_catalog

    selector = instance.read(taken.instance)
    instance.verify(selector)
    places = instance.layout(selector["destination"])

    def say(value):
        print(json.dumps(value, indent=2, sort_keys=True), file=stream or sys.stdout)

    try:
        _unreserved(taken)
        if taken.verb in READS:
            with Authority.open_readonly(places["authority_store"],
                                         expected_authority_uuid=selector["authority_uuid"]) as authority:
                if taken.verb == "discussion":
                    say(authority.work_discussion(taken.work, taken.thread))
                else:
                    say(authority.work_tags(taken.work))
            return 0
        if taken.verb == "progress":
            # 05N: authenticated without the worker configuration, then
            # checked whole before the store is opened for writing.
            owner = _progress_owner(selector, taken.instance)
            same = _check_progress(taken, selector, places, owner)
        else:
            owner = project_catalog._authenticate(selector, taken.instance)
        with Authority.open(places["authority_store"],
                            expected_authority_uuid=selector["authority_uuid"]) as authority:
            if taken.verb == "upgrade-display-ids":
                say({"authority_uuid": selector["authority_uuid"], "works": [
                    {"work_id": work["work_id"], "display_id": work["display_id"]}
                    for work in authority.work_snapshot()["works"]]})
            elif taken.verb == "open-thread":
                say(authority.open_work_thread(owner, work=taken.work, thread=taken.thread,
                                               operation_id=taken.operation_id))
            elif taken.verb == "progress":
                try:
                    said = authority.set_work_progress(owner, work=taken.work, text=taken.text, author=taken.author,
                                                       operation_id=taken.operation_id)
                except Busy as busy:
                    raise Refusal(str(busy) + "; nothing was recorded. Retry when that command has finished: `"
                                  + same + "`") from None
                except Refusal as refusal:
                    # Something changed between the check and the act (the
                    # author became a worker, the id was taken): the check
                    # again names every fault and the complete retry.
                    _check_progress(taken, selector, places, owner)
                    raise Refusal(str(refusal) + "; nothing was recorded, and no retry is proposed because the "
                                  "same check finds no fault now") from None
                say(said)
            elif taken.verb == "post":
                say(authority.post_work_discussion(owner, work=taken.work, thread=taken.thread,
                                                   body=taken.body, operation_id=taken.operation_id))
            else:
                from baton_v12.authority import tags as tag_grammar
                # THE OPERANDS FIRST, like `label-work`: a malformed tag is a
                # fact about the request and must not reach the journal, and
                # each key's act identity is derived from the key rather than
                # its position so retries converge however the operator
                # ordered the operands.
                if taken.verb == "tag-work":
                    wanted = {}
                    for key, value in (tag_grammar.parse(one) for one in taken.tag):
                        if key in wanted:
                            raise Refusal(
                                f"two --tag operands normalize to the one key "
                                f"{key!r}; one request names each key once")
                        wanted[key] = value
                    acts = [(key, value, _derived(taken.operation_id, "tag-work:" + key))
                            for key, value in sorted(wanted.items())]
                else:
                    keys = sorted({tag_grammar.canonical_key(one) for one in taken.tag})
                    acts = [(key, None, _derived(taken.operation_id, "untag-work:" + key))
                            for key in keys]
                performed = []
                for key, value, operation_id in acts:
                    if taken.verb == "tag-work":
                        said = authority.tag_work(owner, work=taken.work, key=key,
                                                  value=value, operation_id=operation_id)
                    else:
                        said = authority.untag_work(owner, work=taken.work, key=key,
                                                    operation_id=operation_id)
                    performed.append(said)
                say({"authority_uuid": selector["authority_uuid"], "verb": taken.verb,
                     "work_id": performed[-1]["work_id"],
                     "display_id": performed[-1]["display_id"],
                     "operation_id": taken.operation_id, "acts": performed,
                     "tags": authority.work_tags(taken.work)["tags"]})
        return 0
    except Refusal as refusal:
        command_errors.diagnostic("refused: " + str(refusal), file=sys.stderr)
        return 2
    except OSError as failure:
        command_errors.diagnostic(f"refused: {type(failure).__name__}: {failure}", file=sys.stderr)
        return 2


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main())
