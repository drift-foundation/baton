"""The supported Work-label surface: label and unlabel one Work, read one
Work's live set and its journal, and list the Work a label filter selects.

W29401 CLI exposure, slice 1, over W29400's accepted authority label API.

WHAT WAS MISSING. `Authority.create_work(labels=...)`, `Session.label_work`,
`Session.unlabel_work`, `Authority.labels_of`, `Authority.work_label_events`
and `Authority.works_with_labels` have all been accepted behaviour since
W29400, and `stack_command.COMMANDS` exposed none of them. So every one of
them was reachable only by somebody willing to write Python against the
package -- which is the same gap `record` and `disposition` were registered to
close one Work-level verb at a time, and the reason W29401 was parked as "v12
has no CLI".

THIS IS A WRAPPER AND IT OWNS NO LABEL SEMANTICS. The grammar, the
cardinality, the convergent `changed:false`, the scope-resolved
`manage-work-labels` decision, the replay and the all-of/none-of predicate are
the authority's, reached through its own public faces. There is no normalizing
helper here, no second grammar, no cached set and no label the command can
write without a participant-bound session deciding it may.

WHY THE VERBS ARE SPELLED `label-work` AND `unlabel-work`. v11's `baton label`
and `baton unlabel` BIND A THREAD TO A WORK -- a relation between two records,
with an `--work` operand and a thread of its own. A v12 Work label is one
opaque value carried BY a Work. Reusing `label` here would have given one word
two meanings across the two hosts an operator runs side by side, so the Work
noun is in the verb and the dispatch is by COMMAND NAME and never by how an
operand is spelled: nothing in this file reads a label to decide which code
path it takes.

AND THE WORKER MANAGER'S `labels` ARE NOT THESE. Those are OCI runtime labels
-- execution identity a container is discovered and fenced by
(`worker_manager/documents.py`, `runtime.labels`) -- and the authority port
that consumes a Work projection names `labels` among the members it
deliberately does NOT read. Neither vocabulary is reachable from this command:
it imports neither module.

WHAT IT WILL NOT DO. It creates no Work -- `manager create --label` is where a
Work's create-time labels are stated, because that is the one act that makes
one. It reads no repository file, opens no Job or control store, and starts
nothing. The read verbs take the read-only authority handle, so asking a
serving deployment what it carries takes no write lock on it.
"""
from tools import command_errors
import argparse
import json
import sys
import uuid

__all__ = ["main"]

# The command operation identity's bound, and the one place this file states
# it. The frozen opaque grammar is 160 characters; a derived identity longer
# than that is refused HERE, naming the bound, rather than arriving at the
# journal as a malformed key.
MAX_OPERATION_ID = 160


def _say(value):
    """One answer, key-sorted and indented: the same input renders the same
    bytes twice, which is what makes this output comparable rather than merely
    readable."""
    print(json.dumps(value, indent=2, sort_keys=True))


def _refused(message):
    command_errors.diagnostic("refused: " + message, file=sys.stderr)
    return 2


def _authority(taken, *, writable):
    """Open the named authority; read-only unless this verb writes.

    `labels` and `list` only read, and a read verb that opened the store
    writably would take a write lock on a deployment somebody is serving
    from -- the rule `tools/dossier_command.py` and
    `tools/disposition_command.py` already follow, for the same reason.
    """
    from baton_v12.authority import Authority

    if writable:
        return Authority.open(taken.authority_store,
                              expected_authority_uuid=taken.authority_uuid)
    return Authority.open_readonly(
        taken.authority_store, expected_authority_uuid=taken.authority_uuid)


def _canonical(values):
    """The `--label` operands, as the authority's own canonical set.

    THE AUTHORITY'S HELPER AND NOT A SECOND GRAMMAR. `canonical_label_set`
    lowers, validates the opaque-key alphabet, refuses two operands that
    normalize to one key, and sorts -- so `--label Release-Foo` and `--label
    release-foo` are one key, `--label a=b` and `--label a,b` are refused as
    keys this grammar does not have, and the acts below run in one determined
    order whatever order the operator wrote them in.
    """
    from baton_v12.authority.labels import canonical_label_set

    return canonical_label_set(list(values), what="the --label operand set")


def _derived(operation_id, suffix):
    """One authority act's operation identity, DERIVED from the command's.

    `label-work --label a --label b` is TWO authority acts: the accepted
    transition adds one label, which is what makes each addition separately
    replayable and separately attributable. The operator holds one handle on
    the whole request and each act needs its own, so each is derived -- which
    means an exact retry derives exactly the same ones and the authority
    replays each committed act.

    DERIVED FROM THE LABEL, not from its position in the argument list, so the
    identity an act gets does not depend on the order the operator typed the
    operands in.
    """
    from baton_v12.authority.errors import Refusal

    held = operation_id + ":" + suffix
    if len(held) > MAX_OPERATION_ID:
        raise Refusal(
            f"this command derives the operation identity {held!r} for its "
            f"{suffix} act, and a durable identity is at most "
            f"{MAX_OPERATION_ID} characters; supply a shorter --request-id")
    return held


def _request(taken, verb, wanted):
    """The canonical request this invocation IS, as one comparable document.

    WHAT GOES IN IT: every operand that decides what is being asked -- the
    verb, the actor, the Work and the complete canonical label set. Not the
    store path, which is WHERE the authority is, and not the derived act
    identities, which are computed from the members already here.
    """
    return {"verb": verb, "participant": taken.participant,
            "work": taken.work, "labels": list(wanted)}


def _bind(authority, taken, request):
    """THE ONE ARBITER of whether this invocation is the same act as before.

    A mutation under one `--request-id` carries operands no single
    transition takes: a label SET, where each act's own signature is one
    label. So two different requests could otherwise share an identity and
    each act would replay or commit on its own -- `label-work --label a` and
    then `label-work --label a --label b` under one identity would quietly
    perform half a new request.

    So the complete canonical request is journalled under the command's own
    operation identity by `Authority.bind_request`, and the AUTHORITY decides:
    an exact retry replays the binding, and a request that differs in any
    member collides as "reused for different operands" BEFORE this command
    performs anything at all. This is `tools/disposition_command.py`'s
    mechanism, used here for the same reason it exists.
    """
    from baton_v12.authority.errors import Refusal

    try:
        return authority.bind_request(taken.work, request,
                                      operation_id=taken.operation_id)
    except Refusal as refusal:
        # AND THE ANSWER SHOWS WHAT THE IDENTITY ALREADY MEANS. A collision is
        # the one refusal an operator cannot diagnose from their own command
        # line: they have to see the request this identity already carries to
        # know whether to correct the call or to use a new identity.
        held = None
        try:
            held = authority.operation_result(taken.operation_id)
        except Refusal:
            pass
        _say({"work_id": taken.work, "verb": request["verb"],
              "operation_id": taken.operation_id, "replayed": False,
              "already_carries": held, "this_request": request,
              "performed": "nothing"})
        raise Refusal(
            f"this {request['verb']} request is not the one operation "
            f"{taken.operation_id!r} already carries: {refusal}. The answer "
            f"above shows both; a retry under one identity is the same "
            f"request or it is refused, and nothing was done") from None


# -- the verbs ---------------------------------------------------------------

def _mutate(taken, *, adding):
    """Add or remove the named labels on one Work, as attributable acts.

    THE ACTOR IS THE BINDING. The session is minted for `--participant` and
    the authority takes the decision's principal from that binding, so there
    is no `--actor` here and that absence is the point -- a caller that could
    name the actor would be choosing an identity the authority then treated as
    authorized.

    PERMITTED WHATEVER THE WORK'S PHASE, AND AFTER CLOSURE, because the
    accepted contract says so and gives the reason: a label change is archive
    metadata and reopens, reschedules and re-authorizes nothing. There is
    deliberately no status check here; adding one would be this command
    inventing a rule the authority settled the other way.
    """
    from baton_v12.authority.errors import Refusal

    verb = "label-work" if adding else "unlabel-work"
    # THE OPERANDS FIRST, before the store is opened at all: a malformed
    # label, two operands that are one key, or an `--request-id` too long to
    # derive from are all facts about the REQUEST, and a correctable mistake
    # must not reach the journal.
    wanted = _canonical(taken.label)
    acts = [(one, _derived(taken.operation_id, verb + ":" + one))
            for one in wanted]
    with _authority(taken, writable=True) as authority:
        # THE COMPACT WORK ID IS A SPELLING, resolved to the one canonical
        # identity BEFORE the request is bound: a retry that writes `W1846`
        # where the first call wrote the full identity is the same request,
        # and the journal carries one spelling.
        taken.work = authority.resolve_work(taken.work)
        bound = _bind(authority, taken, _request(taken, verb, wanted))
        session = authority.session(taken.participant)
        performed = []
        committed = None
        for label, operation_id in acts:
            try:
                said = (session.label_work if adding else session.unlabel_work)(
                    {"work_id": taken.work, "label": label,
                     "operation_id": operation_id})
            except Refusal as refusal:
                # 05O: A MISSING GRANT NAMES ITS FIX, never a dead end.
                fix = _grant_fix(authority, taken, verb, wanted)
                if fix is None:
                    raise
                raise Refusal(str(refusal) + "; " + fix) from None
            # THE AUTHORITY'S OWN ANSWER, minus its intermediate set. `said`
            # carries the labels AS OF THAT ACT, committed with the act and
            # replayed with it, and reporting a set observed between two acts
            # beside the one after all of them would be two answers to "what
            # does this Work carry" -- so the last act's set is the request's.
            performed.append({"label": said["label"], "action": said["action"],
                              "changed": said["changed"],
                              "operation_id": operation_id,
                              "decision": said["decision"]})
            committed = list(said["labels"])
        _say({"authority_uuid": authority.authority_uuid,
              "work_id": taken.work,
              "display_id": authority.work_display_id(taken.work),
              "verb": verb, "actor": taken.participant,
              "operation_id": taken.operation_id, "request": bound,
              "acts": performed,
              # WHICH LABELS ACTUALLY MOVED, as its own member. A convergent
              # no-op succeeds, and an operator reading this needs to see that
              # the Work is in the asked-for state WITHOUT being told a change
              # happened that did not.
              "changed": sorted(one["label"] for one in performed
                                if one["changed"]),
              # THE SET THIS REQUEST LEFT, AS ITS LAST ACT COMMITTED IT -- not
              # a fresh read. W385292 review: the first cut read the live set
              # here, so an exact replay after an intervening act printed the
              # original acts beside somebody else's labels, which is neither
              # the committed outcome nor the byte-identical replay promised.
              # The committed results replay as they were; what the Work
              # carries NOW is `work labels`'s answer, as itself.
              "labels": committed})
    return 0


def _inputs(selector):
    """05O review R3: `(owner, problem)` from the instance's install
    configuration: the configured owner participant or None, and None or the
    sentence saying why the configuration could not be read."""
    from pathlib import Path
    from tools import instance

    place = instance.layout(selector["destination"])["install_inputs"]
    try:
        document = json.loads(Path(place).read_bytes())
    except (OSError, ValueError) as failure:
        return None, ("the install configuration could not be read or is malformed: " + place + ": "
                      + type(failure).__name__ + ": " + str(failure))
    if not isinstance(document, dict):
        return None, ("the install configuration could not be read or is malformed: " + place
                      + ": it is not a JSON object")
    owner = document.get("owner_participant")
    if owner is not None:
        from baton_v12.authority.errors import Refusal
        from baton_v12.authority.identity import check_participant
        try:
            check_participant(owner, what="owner_participant")
        except Refusal as refusal:
            return None, ("the install configuration could not be read or is malformed: " + place + ": "
                          + str(refusal))
    return owner, None


def _owner_of(selector):
    """The instance's configured owner participant, or None."""
    return _inputs(selector)[0]


def _command(*words):
    """One complete, shell-quoted command line of this installed command."""
    return command_errors.command_text(words)


def _help_line():
    return _command("job", "labels", "--help")


RECONFIGURING = "STACK.md, section \"Reconfiguring an instance that is already installed\""


def _installed(taken):
    """05O: `(selector, findings)`: the installed instance whose Authority
    this is -- the selected one, else the instance.json the store's own
    location names (an instance keeps it at
    `<destination>/stores/authority.sqlite3`), else the CLI's own instance --
    and only when it records this store and this UUID. `findings` says what
    discovery established about each candidate when none qualified."""
    import os
    from pathlib import Path
    from tools import instance

    if taken.selector is not None:
        return taken.selector, []
    candidates = [("beside the store", str(Path(taken.authority_store).absolute().parent.parent / instance.FILENAME))]
    try:
        candidates.append(("this command's own instance", instance.own_selector()))
    except Exception:                                       # noqa: BLE001
        candidates.append(("this command's own instance", None))
    findings = []
    for where, candidate in candidates:
        if candidate is None:
            findings.append(where + ": none (not an installed command)")
            continue
        try:
            selector = instance.read(candidate)
            store = instance.layout(selector["destination"])["authority_store"]
        except Exception:                                   # noqa: BLE001
            findings.append(where + ": no readable instance at " + candidate)
            continue
        if selector.get("authority_uuid") == taken.authority_uuid \
                and os.path.realpath(store) == os.path.realpath(taken.authority_store):
            return dict(selector, path=candidate), []
        findings.append(where + ": " + candidate + " selects another Authority store or UUID")
    return None, findings


def _no_owner(selector, job):
    """05O review R2/R3: a missing owner is an owner decision, not a scripted
    fix; an unreadable configuration is said as itself."""
    import shlex
    from tools import instance

    places = instance.layout(selector["destination"])
    _, problem = _inputs(selector)
    said = (problem + "; no owner can be determined, and no supported command repairs the configuration from here"
            if problem else
            "no owner is configured for this instance (" + places["install_inputs"] + " names no "
            "owner_participant), and no supported command sets one from here")
    return (said + "; configuring an owner is an owner decision, see " + RECONFIGURING
            + ". Read this Job's labels meanwhile with `"
            + shlex.join([places["command"], "job", "labels", job, "--instance", selector["path"]]) + "`")


def _grant_fix(authority, taken, verb, wanted):
    """05O: the runnable fix for a participant without `manage-work-labels`
    in this Work's scope, or None when that is not why it was refused. Every
    command is complete and shell-quoted, with this instance's own values."""
    import shlex
    from tools import bootstrap, instance

    scope = authority.project_work(taken.work)["scope"]
    if authority.holds_capability(taken.participant, bootstrap.LABEL_GRANT, scope=scope):
        return None
    job = authority.work_display_id(taken.work) or taken.work
    selector, findings = _installed(taken)
    if selector is None:
        return ("neither checked selector identified the Authority store " + taken.authority_store + " with UUID "
                + taken.authority_uuid + " (" + "; ".join(findings) + "), so no owner is known for it. "
                "No standalone command grants " + bootstrap.LABEL_GRANT + ": an instance's owner gains it only from "
                "that instance's own bootstrap or runtime upgrade. Read this Job's labels with `"
                + _command("job", "labels", job, "--authority-store", taken.authority_store,
                           "--authority-uuid", taken.authority_uuid) + "`")
    return _owner_route(authority, selector, taken.work, verb, wanted, participant=taken.participant)


def _owner_route(authority, selector, work, verb, wanted, *, participant):
    """05O review R4: what the owner of `selector` can do for this Job, from
    the owner's own grant in THIS Job's scope: retry alone when it holds
    `manage-work-labels` there (and was not the one refused), the scoped
    upgrade then the retry when it does not, and the read-only diagnostic
    when no owner can be determined."""
    from tools import bootstrap, instance

    scope = authority.project_work(work)["scope"]
    job = authority.work_display_id(work) or work
    places = instance.layout(selector["destination"])

    noun = "label" if verb == "label-work" else "unlabel"
    # 08X: every command is rendered by the one prose renderer (`command_errors.named`), the repair by its one builder.
    retry = command_errors.named([places["command"], "job", noun, job, "--instance", selector["path"],
                                  *[word for one in wanted for word in ("--label", one)]])
    upgrade = ("grant the owner " + bootstrap.LABEL_GRANT + " with " + command_errors.named(bootstrap.owner_repair_argv(selector["path"]))
               + " (on an unchanged runtime it only adds the owner's missing grants; the stack may keep serving), then ")
    owner, _ = _inputs(selector)
    if owner is None:
        return _no_owner(selector, job)
    held = authority.holds_capability(owner, bootstrap.LABEL_GRANT, scope=scope)
    if participant is not None and participant == owner:
        held = False
    prefix = "" if participant is None or participant == owner else "this instance grants it to its owner " + owner + ": "
    return prefix + ("" if held else upgrade) + ("retry as the owner with " if prefix or held else "") + retry


def _labels(taken):
    """One Work's live set and the journal that produced it. READ-ONLY.

    BOTH, because either alone is half an answer: the set says what the Work
    carries and the events say who added or removed what, under which
    authorization, and when. A create-time addition is attributed to the
    creation act rather than to a `manage-work-labels` grant, which is why
    each event carries `decision` or `creation` and not both.
    """
    with _authority(taken, writable=False) as authority:
        work = authority.resolve_work(taken.work)
        _say({"authority_uuid": authority.authority_uuid,
              "work_id": work,
              "display_id": authority.work_display_id(work),
              "labels": authority.labels_of(work),
              "events": authority.work_label_events(work)})
    return 0


def _list(taken):
    """Every Work carrying ALL of one set and NONE of another. READ-ONLY.

    REPEATED `--label` INTERSECTS and repeated `--without-label` excludes, and
    the two compose. That is the accepted predicate's rule and deliberately
    not an implicit OR: a disjunction would get its own named operand rather
    than silently changing what a repeated filter has always meant. An empty
    filter is every Work, which is what this verb answered before any label
    existed and still answers.

    THE OPERANDS GO TO `works_with_labels` AS GIVEN, so the normalization, the
    duplicate refusal and the "cannot both carry and not carry" contradiction
    are decided once, by the authority, with its own sentences.

    AND NO LABEL SET IS JOINED ONTO THE ANSWER. The predicate decides both
    halves from ONE read view; reading each matched Work's labels afterwards
    would be a second instant reported as though it were part of the first.
    `work labels --work <id>` answers that question about one Work, as itself.
    """
    with _authority(taken, writable=False) as authority:
        matched = authority.works_with_labels(
            all_of=list(taken.label or ()),
            none_of=list(taken.without_label or ()))
        _say({"authority_uuid": authority.authority_uuid,
              "filter": {"all_of": list(taken.label or ()),
                         "none_of": list(taken.without_label or ())},
              "work": matched, "matched": len(matched),
              # The compact spelling beside each full identity, so the listing
              # is navigable with the ID operators actually use; None names a
              # Work an earlier producer wrote.
              "display": {one: authority.work_display_id(one)
                          for one in matched}})
    return 0


def _resolve(taken, *, acting):
    """05O: the Authority from --instance or the explicit pair; for a label
    act the participant defaults to the instance owner and the request id to
    a fresh one (said on stderr)."""
    from baton_v12.authority.errors import Refusal

    taken.selector = None
    if taken.instance is not None:
        from tools import instance
        path = instance.selector_path(taken.instance)
        if taken.authority_store is not None or taken.authority_uuid is not None:
            # 05O review R3: a complete read when either selection is usable.
            try:
                instance.read(path)
                usable = _command("job", "labels", taken.work, "--instance", path) if getattr(taken, "work", None) else None
            except Exception:                               # noqa: BLE001
                usable = None
            raise Refusal("this names the Authority twice, by --instance and by --authority-store/--authority-uuid; "
                          "give one" + (": for example `" + usable + "`" if usable else
                                        "; see `" + _help_line() + "`"))
        selector = instance.read(path)
        taken.selector = dict(selector, path=path)
        taken.authority_store = instance.layout(selector["destination"])["authority_store"]
        taken.authority_uuid = selector["authority_uuid"]
    if not acting:
        return
    if taken.participant is None and taken.selector is None:
        # 05O review R3: the store selects no acting participant; the instance
        # that records it, when one does, acts as its owner.
        found, findings = _installed(taken)
        if found is not None:
            with _authority(taken, writable=False) as authority:
                work = authority.resolve_work(taken.work)
                route = _owner_route(authority, found, work, taken.verb, _canonical(taken.label), participant=None)
            raise Refusal("--authority-store selects no acting participant: add --participant, or act as the "
                          "instance owner: " + route)
        raise Refusal("--authority-store selects no acting participant and neither checked selector identified "
                      "this store and UUID (" + "; ".join(findings) + "), so no owner can act by default: add "
                      "--participant naming a participant granted manage-work-labels. Read this Job's labels with `"
                      + _command("job", "labels", taken.work, "--authority-store", taken.authority_store,
                                 "--authority-uuid", taken.authority_uuid) + "`")
    if taken.selector is not None and taken.participant is None and _owner_of(taken.selector) is None:
        # 05O review R2: a defaulted owner that is not configured gets the
        # same no-owner diagnostic a named participant's refusal gets.
        raise Refusal(_no_owner(taken.selector, taken.work))
    if taken.selector is not None and taken.participant in (None, _owner_of(taken.selector)):
        # 05O review R1: ACTING AS THE OWNER, named or defaulted, is the
        # installed owner binding's act: the OS-owner check always applies.
        from tools.manual_job import _owner_actor
        taken.participant = _owner_actor(taken.selector, taken.selector["path"])["participant"]
    if taken.operation_id is None:
        taken.operation_id = str(uuid.uuid4())
        command_errors.diagnostic("request id " + taken.operation_id + " was generated; pass --request-id "
                                  + taken.operation_id + " to replay this exact request", file=sys.stderr)


VERBS = {"label-work": lambda taken: _mutate(taken, adding=True),
         "unlabel-work": lambda taken: _mutate(taken, adding=False),
         "labels": _labels,
         "list": _list}


DELEGATED_HELP = {
    "show": "Show one Work and its current Job selection.",
    "prerequisite": "Add or remove a prerequisite edge.",
    "prerequisites": "Read the prerequisites of a Work.",
    "dependents": "Read Works that depend on this Work.",
    "open-thread": "Open a named Work discussion thread.",
    "post": "Post to a Work discussion thread.",
    "discussion": "Read Work threads and posts in order.",
    "tag-work": "Set key=value tags on a Work.",
    "untag-work": "Remove tag keys from a Work.",
    "tags": "Read current Work tags.",
}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    from tools import cli_renames
    said = cli_renames.refusal(["work", *argv], moved_only=True)
    if said:
        raise command_errors.CommandRefusal(said)
    if argv and argv[0] in ("prerequisite", "prerequisites", "dependents"):
        from tools import prerequisite_command
        return prerequisite_command.main(argv)
    if argv and argv[0] == "show":
        from tools import work_show
        return work_show.main(argv[1:])
    if argv and argv[0] in ("open-thread", "post", "discussion",
                            "tag-work", "untag-work", "tags"):
        from tools import work_annotations
        return work_annotations.main(argv)
    from tools import cli_help, cli_renames
    import argparse
    parser = command_errors.ArgumentParser(
        prog="baton-v12-stack work",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Other Work commands:\n" + cli_help.listing({**DELEGATED_HELP, **cli_renames.moved_help("work")}),
        description="Inspect Works, discuss them, manage prerequisites, tags and labels. Labels are plain cross-cutting "
                    "values carried by a Work. A label is one opaque key, "
                    "never a name=value tag; these verbs are not v11's "
                    "thread label/unlabel and not the Worker Manager's OCI "
                    "runtime labels.")
    verbs = parser.add_subparsers(dest="verb", required=True)

    def store_operands(one):
        # 05O: --instance names the store and its UUID (and, for a label act,
        # the acting owner); the explicit pair still works.
        one.add_argument("--instance", default=None, metavar="INSTANCE_JSON",
                         help="the installed instance.json; `job label`/`job unlabel` default it to the command's own")
        one.add_argument("--authority-store", default=None)
        one.add_argument("--authority-uuid", default=None)

    def acting(one):
        """The operands every durable act takes.

        `--participant` AND NO `--actor`, as `disposition` takes them: the
        session is minted for this participant and the authority resolves the
        decision's principal from that binding, so there is nothing for a
        caller to name. `--request-id` makes the request replayable -- the
        same identity with the same operands replays, and with different
        operands it collides.
        """
        store_operands(one)
        one.add_argument("--participant", default=None,
                         help="the acting participant; with --instance it defaults to the instance owner")
        one.add_argument("--work", required=True)
        command_errors.request_id(one, dest="operation_id")
        one.add_argument(
            "--label", required=True, action="append", metavar="LABEL",
            help="one plain label value, repeatable. 1 to 64 characters, "
                 "starting with an ASCII letter or digit and continuing with "
                 "ASCII letters, digits, dots, underscores or hyphens; "
                 "normalized to lower case. A key=value tag, a comma-joined "
                 "list and any other OR-like spelling are refused, because a "
                 "label is one opaque key and nothing here takes one apart")

    # 05O: ONE JOB PER CALL, several labels per call (repeat --label).
    labelling = verbs.add_parser(
        "label-work", help="add labels to one Work")
    acting(labelling)
    unlabelling = verbs.add_parser(
        "unlabel-work", help="remove labels from one Work")
    acting(unlabelling)

    reading = verbs.add_parser(
        "labels", help="one Work's live labels and their mutation history")
    store_operands(reading)
    reading.add_argument("--work", required=True)

    listing = verbs.add_parser(
        "list", help="the Work a label filter selects")
    store_operands(listing)
    listing.add_argument("--label", action="append", default=None,
                         metavar="LABEL",
                         help="require this label; repeatable, and repeated "
                              "operands are ALL-OF, never OR")
    listing.add_argument("--without-label", action="append", default=None,
                         metavar="LABEL",
                         help="exclude this label; repeatable, and repeated "
                              "operands are NONE-OF")

    taken = parser.parse_args(argv)
    from baton_v12.authority.errors import Refusal
    from baton_v12.contracts import ContractRefusal
    from tools.instance import InstanceRefusal

    if taken.instance is None and (taken.authority_store is None or taken.authority_uuid is None):
        # 05O review R3: exactly what is missing, and a runnable help line.
        missing = ("--authority-uuid (given --authority-store " + taken.authority_store + ")"
                   if taken.authority_store is not None else
                   "--authority-store (given --authority-uuid " + taken.authority_uuid + ")"
                   if taken.authority_uuid is not None else
                   "--instance, or --authority-store with --authority-uuid")
        parser.error("the Authority is not selected: missing " + missing + "; see `" + _help_line() + "`")
    try:
        _resolve(taken, acting=taken.verb in ("label-work", "unlabel-work"))
        return VERBS[taken.verb](taken)
    except ContractRefusal as refusal:
        return _refused(refusal.message)
    except InstanceRefusal as refusal:
        return _refused(str(refusal))
    except Refusal as refusal:
        # THE AUTHORITY'S OWN SENTENCE, not a traceback. Every refusal this
        # command can reach is a contract answer an operator is meant to read.
        return _refused(str(refusal))
    except OSError as failure:
        return _refused(f"{type(failure).__name__}: {failure}")



if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main())
