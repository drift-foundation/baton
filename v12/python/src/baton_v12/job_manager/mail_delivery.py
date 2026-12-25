"""Cross-team mail delivered to a Job's workers (Job 092 M3, plan sections 3.1-3.4; MAIL.md "Delivery to workers").

THREE GUARANTEES, each read from records that already exist, never from a worker's word alone:

* AT LAUNCH (`conversation`): every attempt of a Job that holds mail is delivered the whole conversation in its frozen,
  journalled assignment context (the `conversation` member, `provider_policy.conversation`), read from the Job's mail
  posts in the Authority. It is independent of the shared inbox page, so an owner Start, a crowded inbox or an
  inherited history cannot displace it. A thread this team closed with a summary is delivered from that summary on.
  A launch whose complete prompt carrying it is over its bound -- measured by the worker on the exact assembled
  prompt, immediately before its provider would start -- is HELD (`held_launch`), never truncated: the worker refuses
  the launch and the Run is a DECISION whose exits close the thread with a summary (where `mail send` would accept it) and cancel the
  Run (then replace or finish it). The worker places the conversation inline in its turn's prompt
  (`provider_policy.conversation.placed`); a prompt too long for one provider argument travels on stdin.
* DURING A TURN: a message posted while an attempt runs is an inbox entry of kind `mail.message`
  (`worker_inbox._work_posts`), and the harness's same-session catch-up resumes the turn with it inline.
* NO FALSE READY (`unhandled`): an incoming message recorded on the Job before the delivery verdict committed --
  at or below the Authority position the verdict records in its own transaction (`at_verdict`, `cutoff`, sampled
  under the intake lock) -- holds the Run before
  INTEGRATE until it is handled, and only BY NAME: delivered at a launch of the Run (`conversation.message_ids` of
  what an attempt was delivered), named handled by an attempt's retained catch-up attachment
  (`attachments/inbox-catchup.json`, through the inbox entry that carries it), or settled by the owner (`mail
  settle`, `settle`). Nothing else settles anything -- no closing message, later message or reply. Status and
  `job_integration.accepted_candidate` both ask this one function.
* EXITS (`exits_now`): each is offered only while its command would accept it -- `job replace-run` only where
  `run_replacement.acceptance` and the Run's ending admit it, asked of the Authority at the reading.
"""
import json
import os
import threading

from .. import mail
from ..contracts import ContractRefusal
from ..provider_policy import conversation as _conversation
from ..records import read_rows
from ..status_words import INTEGRATE
from . import main_thread
from .store import job_signature

HELD = "mail.conversation-held"
SETTLED = "mail.settled"
CATCHUP = "attachments/inbox-catchup.json"
TOO_LONG = _conversation.TOO_LONG
# 09T: the intake lock descriptors `at_verdict` holds for the verdict transaction of this thread (`release_intake`).
_HELD = threading.local()


def _works(store, job_id):
    return list(dict.fromkeys(row["work_id"] for row in main_thread._job(store, job_id)))


def conversation(store, authority, job_id):
    """The `conversation` member for Run `job_id`'s next attempt: every mail thread its Work holds, each message
    complete in publication order; a thread this team closed with a summary (`mail send --closes`, the launch hold's
    exit) from its last such summary on (delivery only: it settles none of the messages before it, rule B). A closing message from the other team
    shortens nothing. None when the Work holds no mail."""
    threads = {}
    for work_id in _works(store, job_id):
        for post in authority.work_discussion(work_id)["posts"]:
            parts = mail.post_parts(post["thread"], post["body"])
            if parts is None:
                continue
            record, header, text = parts
            thread = threads.setdefault(record["thread_id"], dict(thread_id=record["thread_id"], team=record["team"],
                                                                  records=[]))
            thread["records"].append(dict(record=record, header=header, body=text))
    for thread in threads.values():
        shut = [number for number, one in enumerate(thread["records"]) if _summary(one["record"])]
        if shut:
            thread["records"] = thread["records"][shut[-1]:]
    return _conversation.check({"threads": list(threads.values())}) if threads else None


def _summary(record):
    return record["closes"] and record["dir"] == "out"


def selector(store):
    """The instance selector the printed exits name: the one the active pool generation froze (`cost_tier.facts`),
    as every other status exit reads it; `<instance>` to fill when it froze none."""
    from . import cost_tier
    return cost_tier.facts(store).get("instance") or "<instance>"


def held_launch(store, member, size, *, job_id, stage_id, attempt_id):
    """THE LAUNCH HOLD (09S): journal that this attempt's worker refused its launch because the complete prompt
    carrying the conversation MEMBER (the one journalled with the attempt's context) was SIZE bytes, over its bound
    (`provider_policy.conversation.too_long`; SIZE None when its sentence could not be read back). The status
    projection reads the record (`held_of`) and shows the DECISION with its exits (`held_exits`). Replays."""
    threads = [dict(thread_id=one["thread_id"], team=one["team"]) for one in _conversation.check(member)["threads"]]
    operands = dict(job_id=job_id, stage_id=stage_id, attempt_id=attempt_id, bytes=size,
                    limit=_conversation.MAX_PROMPT_BYTES, threads=threads)
    identity = dict(job_id=job_id, attempt_id=attempt_id)
    return store.transact(HELD + ":" + attempt_id, HELD, job_signature(HELD, identity), lambda _connection: dict(operands))


def hold_unlaunchable(store, member, *, job_id, stage_id, attempt_id):
    """09S: A CONVERSATION THAT CAN NEVER BE LAUNCHED IS HELD AT PREPARATION. The complete prompt carries the rendered
    conversation verbatim, so when the rendering ALONE is over the prompt bound (`conversation.over_bound`) the worker
    would refuse every launch of it -- and one too large for the worker even to read would fault with no DECISION at
    all. This pre-check refuses only what the worker would refuse: the hold is journalled (`held_launch`, the prompt's
    own size unknown: it was never assembled) and the preparation refused with the hold's exits as data, before any
    runtime starts. Anything smaller is the worker's to measure."""
    alone = _conversation.over_bound(_conversation.render(member))
    if alone is None:
        return None
    record = held_launch(store, member, None, job_id=job_id, stage_id=stage_id, attempt_id=attempt_id)
    from .. import exits
    found = peers(store, record)
    raise exits.refusal("refused", "precondition", (
        TOO_LONG + ": this Job's whole mail conversation alone renders to " + str(alone) + " bytes, over the "
        + str(_conversation.MAX_PROMPT_BYTES) + "-byte bound of the prompt carrying it, so this attempt is not launched "
        "(a conversation is never truncated). Close the long thread with a summary (mail send --closes; a thread this "
        "team closed is delivered from its summary on), cancel this Run, then replace it or finish the Job."
        + unclosable(record, found)),
        held_exits(record, next(iter(_works(store, job_id)), "<job>"), selector(store), found))


def peers(store, record):
    """RULE D for the launch hold's close exits, asked NOW: what `mail send --to TEAM` would find for each held thread's
    team (`mail.peers`) on the instance the active pool generation froze (`cost_tier.facts`): None when its mail is
    not set up (or no instance is known), else {team: registered}. A registry entry is read, not re-validated: `mail
    send` validates what it sends."""
    return mail.peers(_destination(store), [one["team"] for one in record["threads"]], _team_name)


def unclosable(record, found):
    """The words naming why a held thread offers no close exit ("" when every one does); FOUND is `peers`."""
    if found is None:
        return " Mail is not set up for this instance: set it up (mail setup) to close a thread with a summary."
    teams = sorted({one["team"] for one in record["threads"] if found.get(one["team"]) is not True})
    return (" Team " + ", ".join(teams) + " is not registered for mail, so its thread cannot be closed from here: that "
            "team runs `mail setup` on its instance." if teams else "")


def held_exits(record, work, instance, found):
    """The launch hold's exits (`baton_v12.exits`, each an installed argv whose command accepts it while the hold
    stands): close each listed thread with a summary -- only where `mail send` would accept it now (FOUND, `peers`:
    this instance's mail set up and the thread's team registered), else `mail setup` when this instance's mail is not
    set up -- and cancel this Run (`job cancel J --run R`). The held attempt ended exceptional with its claim still to
    settle, so `job replace-run` and `job finish` refuse until the Run is cancelled; the cancelled Run's status then
    offers them as for any cancelled Run."""
    from .job_words import cancel_run, word_exit
    if found is None:
        opened = [setup_exit(instance)]
    else:
        opened = [word_exit("close", mail.send_words(instance, to=one["team"], job=work, thread=one["thread_id"],
                                                     closes=True, subject="<summary-subject>",
                                                     body_file="<summary-file>", request_id="<new-uuid>"),
                            "close thread " + one["thread_id"] + " with a summary; its next Run is delivered the summary")
                  for one in record["threads"] if found.get(one["team"]) is True]
    return opened + [word_exit("cancel", cancel_run(work, record["job_id"], instance, reason="<reason>"),
                               "cancel this Run, then replace it (its first attempt is delivered the conversation as "
                               "it then stands) or finish the Job")]


def setup_exit(instance):
    """`mail setup` as an exit: set up (or repair) this instance's team mail."""
    from .job_words import word_exit
    return word_exit("setup", mail.setup_words(instance, team="<team>", project="<project>"),
                     "set up mail for this instance's team (its recorded team, if it has one), so a thread can be "
                     "closed with a summary")


def held_of(store, job_id):
    """The launch-hold records of Run `job_id`, in journal order ([] for none)."""
    return main_thread._records(store, HELD, job_id)


def _attempts(store, job_id):
    found = []
    for stage in read_rows(store._connection, "stages", columns=("stage_id",), equal=(("job_id", job_id),)).fetchall():
        for row in read_rows(store._connection, "episodes", columns=("attempt_id",),
                             equal=(("stage_id", stage["stage_id"]),)).fetchall():
            if row["attempt_id"]:
                found.append(row["attempt_id"])
    return found


def _handled(control, attempt_id):
    """The inbox sequences attempt `attempt_id` marked handled in its sealed catch-up attachment, each with its
    disposition and a reason; empty when it retained none, or the custody or the document cannot be read (never
    trusted unread, never a partly valid document, never a nesting the reader cannot bound)."""
    from .. import worker_response
    from ..worker_manager import manifests, output, review_response
    try:
        frozen = output.frozen_output_of(control, attempt_id)
        if frozen is None:
            return set()
        result = manifests.load_manifest(control, frozen["manifest_digest"], "resultManifest")
        if result is None or not any(worker_response.SCHEMA in one.get("result_metadata", {}) for one in result["outputs"]):
            return set()
        claim, read = review_response._claimed_files(result, attempt_id)
        if CATCHUP not in claim:
            return set()
        report = json.loads(read(CATCHUP, 65536))
    except (ContractRefusal, ValueError, TypeError, KeyError, OSError, RecursionError):
        return set()
    entries = report.get("entries") if type(report) is dict else None
    if type(entries) is not list or not all(
            type(one) is dict and type(one.get("sequence")) is int and type(one.get("sequence")) is not bool
            and one.get("disposition") in ("applied", "not-applicable", "escalated")
            and type(one.get("reason")) is str and one["reason"].strip() for one in entries):
        return set()
    return {one["sequence"] for one in entries}


def at_verdict(store, authority, job_id, attempt_id):
    """THE MAIL CUTOFF (plan 3.3, 09T), SAMPLED UNDER THE INTAKE LOCK, RIGHT BEFORE THE ACCEPTANCE: review attempt
    `attempt_id`'s verdict (`review_driver.end_review_from_result(on_verdict=...)`, `review_cycles.record_verdict(
    cutoff=...)`) asks this just before its transaction opens and commits the answer in it. Incoming mail is recorded
    only by intake, under the mailbox's one intake lock (`mail.locked`); this takes the SAME lock (blocking) when this
    instance's mail is set up (`mailbox`), and `review_driver` releases it (`release_intake`) only once the verdict
    transaction has ended. While it is held no mail can be recorded, so the Authority position read now (the highest
    post position on the Run's Works, `discussion.seq`) is exact: a message recorded before the acceptance committed
    is at or below it and holds this Run until handled; one recorded after it is above it and goes to the Job's next
    Run. Every post held now is also published into the Run's inbox journal (`worker_inbox.read`), each with its
    Authority position. Without mail set up nothing can be received: no lock is taken and the Run owes no mail hold
    (`mailbox` False). Every later reader -- status, the READY guard, integration, a recovery re-entering the ending
    -- reads the recorded cutoff (`cutoff`), never samples again."""
    from .worker_inbox import read
    box = mailbox(store)
    if box is not None:
        _HELD.__dict__.setdefault("fds", []).append(mail.locked(box))
    read(store, authority, job_id)
    position = max((post["seq"] for work in _works(store, job_id) for post in authority.work_discussion(work)["posts"]),
                   default=0)
    return {"position": position, "mailbox": box is not None}


def release_intake():
    """Release the intake lock `at_verdict` took (nothing when it took none). `review_driver` calls it once the
    verdict transaction has ended, committed or not; a process that dies holding it releases it with its descriptor."""
    held = _HELD.__dict__.get("fds") or []
    while held:
        os.close(held.pop())


def _destination(store):
    """The instance directory the active pool generation froze (`cost_tier.facts`), or None when none is known."""
    from . import cost_tier
    place = cost_tier.facts(store).get("instance")
    return os.path.dirname(place) if type(place) is str and place else None


def _team_name(value):
    return type(value) is str


def mailbox(store):
    """This instance's mailbox, as intake reads it (`mail.configured`, then `mail.check_mailbox`), or None when mail is
    not set up (no configuration). Mail set up whose configuration or mailbox cannot be used now is REFUSED, never
    read as absent: intake may still work, so the acceptance waits for the repair (`setup_exit`)."""
    destination = _destination(store)
    try:
        config = mail.configured(destination, _team_name) if destination else None
        return None if config is None else mail.check_mailbox(config["mailbox"], mail.DIRECTORIES)
    except (mail.MailRefusal, OSError) as failure:
        from .. import exits
        raise exits.refusal("refused", "precondition", (
            "this instance's mail is set up but its configuration or mailbox cannot be used now (" + str(failure)
            + "), so the review acceptance cannot close its mail cutoff against intake and waits; repair it, and "
            "the next pass records the acceptance."), [setup_exit(selector(store))]) from None


def cutoff(store, control, job_id):
    """The mail cutoff Run `job_id`'s latest verdict recorded with itself (`at_verdict`: {position, mailbox}), or None
    when none recorded one (then every published message counts). An attempt whose verdict evidence cannot be proved
    contributes nothing; the others still bound the Run."""
    from ..worker_manager import review_cycles
    found = []
    for attempt in _attempts(store, job_id):
        try:
            found.extend(review_cycles.verdict_cutoffs_for_attempt(control, attempt))
        except ContractRefusal:
            continue
    return max(found, key=lambda one: one["position"]) if found else None


def settle(store, job_id, message_id, reason):
    """THE OWNER'S SETTLEMENT of one message for Run `job_id` (`mail settle`): journalled in the Job store, where
    `unhandled` reads it, naming that message alone. A replay is the same record."""
    identity = dict(job_id=job_id, message_id=message_id)
    store.transact(SETTLED + ":" + job_id + ":" + message_id, SETTLED, job_signature(SETTLED, identity),
                   lambda _connection: dict(identity, reason=reason))


def launch_delivered(control, attempt_id):
    """THE LAUNCH DELIVERY EVIDENCE of mail: the message ids the conversation delivered beside attempt
    `attempt_id`'s task carried (`conversation.message_ids`), in delivery order; [] when it was delivered none.
    An unreadable delivery record refuses (ContractRefusal or ValueError); `unhandled` and the TUI's tags (09R)
    read it alike."""
    from .native_handoffs import delivered_of
    document = delivered_of(control, attempt_id)
    return _conversation.message_ids(document.get("conversation")) if type(document) is dict else []


def mail_publications(store, job_id):
    """092 M4: THE MAIL OF RUN `job_id`'s INBOX JOURNAL: `[(sequence, record, position)]`, each message once (its first
    publication), in sequence order -- `record` its post record (`mail.post_record`), `position` its Authority
    position (None when the publication recorded none). `unhandled`, `published_to` and `handled_by` read it."""
    from .worker_inbox import PUBLICATION, MAIL
    rows, seen = [], set()
    for one in sorted(main_thread._records(store, PUBLICATION, job_id), key=lambda one: one["sequence"]):
        entry = one["entry"]
        origin = entry.get("origin") or {}
        if entry.get("kind") == MAIL and origin.get("kind") == "mail":
            row = mail.post_record(origin.get("thread"), entry.get("body"))
            if row is not None and row["message_id"] not in seen:
                seen.add(row["message_id"])
                rows.append((one["sequence"], row, one.get("position")))
    return rows


def published_to(store, job_id, attempt_id, publications):
    """092 M4: the mail message ids of `publications` (`mail_publications`) published into attempt `attempt_id`'s
    inbox exchange during its turn (`worker_inbox.published`'s delivery records), in sequence order. Its phase-start
    page is not its turn: that page is frozen before the launch (`worker_inbox.phase_start`) and a refused launch never
    read it; what the launch carried is `launch_delivered`."""
    from .worker_inbox import DELIVERY
    sent = {number for one in main_thread._records(store, DELIVERY, job_id) if one["attempt_id"] == attempt_id
            for number in one["sequences"]}
    start = store.operation_record("worker-inbox.start:" + attempt_id)
    if start is not None and start["state"] == "committed":
        sent -= {entry["sequence"] for entry in json.loads(start["result"])["page"]["entries"]}
    return [row["message_id"] for sequence, row, _ in publications if sequence in sent]


def handled_by(control, attempt_id, publications):
    """092 M4: the mail message ids of `publications` attempt `attempt_id` marked handled in its sealed catch-up
    attachment (`_handled`), in sequence order; [] when it retained none or it cannot be read."""
    if not publications:
        return []
    handled = _handled(control, attempt_id)
    return [row["message_id"] for sequence, row, _ in publications if sequence in handled]


def unhandled(store, control, job_id):
    """THE ONE RULE (plan 3.3): the incoming messages of Run `job_id` it never handled, as
    [{message_id, thread_id, team, sequence}] in arrival order ([] when none). The messages are those published to the
    Run's inbox journal at or below the Authority position its verdict recorded (`cutoff`; every one published when
    none is recorded; none at all when the Run was accepted with no mail set up). Each
    is settled only BY NAME: an attempt of the Run was delivered it at launch (`conversation.message_ids`), an
    attempt's retained catch-up attachment names the inbox entry that carries it, or the owner settled it (`settle`).
    Nothing else settles anything: no closing message, in either direction, no later message and no reply."""
    bound = cutoff(store, control, job_id)
    if bound is not None and not bound["mailbox"]:
        return []  # accepted with no mail set up: nothing could be received, so nothing holds it
    limit = None if bound is None else bound["position"]
    publications = mail_publications(store, job_id)
    rows = [(sequence, row) for sequence, row, _ in publications]
    positions = {row["message_id"]: position for _, row, position in publications}
    named = {one["message_id"] for one in main_thread._records(store, SETTLED, job_id)}
    # Compared by AUTHORITY position; a publication that recorded none is counted (held rather than missed).
    waiting = [(sequence, row) for sequence, row in rows if row["dir"] == "in" and row["message_id"] not in named
               and (limit is None or positions[row["message_id"]] is None or positions[row["message_id"]] <= limit)]
    if not waiting:
        return []
    attempts = _attempts(store, job_id)
    for attempt in attempts:
        try:
            named.update(launch_delivered(control, attempt))
        except (ContractRefusal, ValueError):
            continue  # an unreadable delivery delivered nothing this rule can count
    for attempt in attempts:
        named.update(handled_by(control, attempt, publications))
    return [dict(message_id=row["message_id"], thread_id=row["thread_id"], team=row["team"], sequence=sequence)
            for sequence, row in waiting if row["message_id"] not in named]


def unhandled_exits(work, messages, instance):
    """The hold's standing exits (`baton_v12.exits`): settle each message with the owner's statement. `exits_now`
    adds the replacement (its first attempt is delivered every message at launch) where its command would accept it."""
    from .job_words import word_exit
    return [word_exit("settle", settle_words(message, work, instance, reason="<reason>", request="<new-uuid>"),
                      "settle message " + message + " with your statement") for message in messages]


def replace_exit(job_id, work, instance):
    """`job replace-run W --expect-run R` as an exit: a new Run of the same text, whose first attempt is delivered
    the whole conversation at launch."""
    from .job_words import replace_run, word_exit
    return word_exit("replace", replace_run(work, job_id, instance, request="<new-uuid>", reason="<reason>"),
                     "replace the Run: its first attempt is delivered the mail at launch")


def replacement_exits(fenced, work, instance):
    """09T: the exits of an accepted Run held by its replacement in progress (`run_replacement.pending`, FENCED):
    `job withdraw-replacement` while the replacement is not admitted (the command refuses once it is), else `job
    status`, where the serving manager's next pass shows the Run superseded."""
    from .job_archive import STEPS
    from .job_words import word_exit
    from .. import command_line
    if fenced["admitted"]:
        return [word_exit("status", command_line.filled(STEPS["view"], job=work, instance=instance),
                          "replacement Run " + fenced["job_id"] + " is admitted; the serving manager records this Run "
                          "superseded on its next pass")]
    return [word_exit("withdraw", command_line.filled(STEPS["withdraw_replacement"], job=work, run=fenced["job_id"],
                                                      instance=instance, reason="<reason>"),
                      "withdraw replacement Run " + fenced["job_id"] + " to integrate this Run instead")]


def exits_now(document, store, control, authority):
    """RULE D (an exit is offered only while its command would accept it): an UNHANDLED hold -- its Run completed,
    held only by mail, which `job replace-run` admits (`tools.replace_run.live_reason`) -- gains the `job
    replace-run` exit only when the command's standing checks pass NOW (`run_replacement.acceptance`: the Run is the
    Authority's current selection, no integration of it was attempted, its source and resolution exist). A launch
    hold is never offered it (its Run is live until cancelled). Without an Authority nothing is added."""
    if authority is None:
        return document
    from . import run_replacement
    for job in document.get("jobs", ()):
        facts = job.get("mail") or {}
        work = next((stage.get("work_id") for stage in job.get("stages", ()) if stage.get("work_id")), None)
        if "unhandled" not in facts or "replacement" in facts or work is None:
            continue  # a replacement already in progress is not offered again
        try:
            accepted = run_replacement.acceptance(store, authority, work_id=work, run=job["job_id"])
        except (ContractRefusal, ValueError, KeyError):
            continue
        if not accepted["refusals"]:
            facts["exits"] = [replace_exit(job["job_id"], work, selector(store))] + list(facts.get("exits") or [])
    return document


def settle_words(message, work, instance, *, reason, request):
    """`mail settle MSG --job J --reason TEXT --request-id ID`: the owner settles one received message."""
    return ["mail", "settle", message, "--instance", instance, "--job", work, "--reason", reason, "--request-id", request]


def require_handled(store, control, job_id):
    """THE GUARD at the accepted candidate (`job_integration.accepted_candidate`): refuse a Run holding an unhandled
    message, naming its exits."""
    waiting = unhandled(store, control, job_id)
    if not waiting:
        return
    from .. import exits
    work = next(iter(_works(store, job_id)), "<job>")
    raise exits.refusal("refused", "precondition", (
        "Run " + job_id + " is held before " + INTEGRATE + ": message " + ", ".join(one["message_id"] for one in waiting)
        + " arrived during the Run and was not handled. Settle the message with your statement, or replace the Run "
        "(its first attempt is delivered the message at launch) when `job status` offers it."),
        unhandled_exits(work, [one["message_id"] for one in waiting], selector(store)))
