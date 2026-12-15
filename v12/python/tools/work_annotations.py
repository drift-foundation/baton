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
            f"{MAX_OPERATION_ID} characters; supply a shorter --operation-id")
    return held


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
            one.add_argument("--operation-id", required=True,
                             help="retained UUIDv4 operation identity; an exact "
                                  "retry replays, changed operands collide")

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


def _perform(taken, stream):
    from baton_v12.authority import Authority
    from baton_v12.authority.errors import Refusal
    from tools import instance, project_catalog

    selector = instance.read(taken.instance)
    instance.verify(selector)
    places = instance.layout(selector["destination"])

    def say(value):
        print(json.dumps(value, indent=2, sort_keys=True), file=stream or sys.stdout)

    try:
        if taken.verb in READS:
            with Authority.open_readonly(places["authority_store"],
                                         expected_authority_uuid=selector["authority_uuid"]) as authority:
                if taken.verb == "discussion":
                    say(authority.work_discussion(taken.work, taken.thread))
                else:
                    say(authority.work_tags(taken.work))
            return 0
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
