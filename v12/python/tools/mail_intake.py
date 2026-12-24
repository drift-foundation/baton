"""092 M2: receiving cross-team mail (v12/docs/MAIL.md "Receiving"; DESIGN MAIL-5).

`run` reads this team's mailbox `new/` and records each message on its conversation Job in ONE Authority transaction
(`Authority.bind_owner_request` with the act: capture when needed, the copied history, the thread, the `in` post), then
moves the file to `done/`; an invalid one goes to `bad/` with its `<id>.reason`. The serving manager runs it between
two sweeps when `pending` says something waits; `mail receive` runs the same function with the stack stopped. One
`flock` on `<mailbox>/.lock` serialises the two.

THE ONE DESTINATION of a message (plan 2.1; owner rulings 2026-12-23). A thread has at most one open holder:
  * the open Job holding `mail-<thread>` takes it (also after a `closes` message: the thread reopens);
  * a thread held only by closed Jobs continues on a NEW parked Job titled with the subject, labelled `mail` and
    `later`, whose objective names the closed Job; every earlier mail post of the thread is copied onto it with its
    original author and time, so it holds the whole exchange. A closed Job never takes mail;
  * an unknown thread whose `regarding` names exactly one open local Job: that Job (closed Jobs are not counted);
  * otherwise a new parked Job titled with the subject (objective = the rendered first message), `mail` + `later`.

ONE JOB AND ONE POST across every interruption. Whether a message is recorded is read from the records themselves
(`mail.recorded`: the thread name and line 1 of each post, never a request binding), first: a message already
recorded (here, or exported with its Job and loaded here) only moves to `done/`. Otherwise the request id
`derived(message_id, "mail-receive")` binds the act, so a stop before the commit leaves nothing and a stop after it is
found by its record on the next run.

The manager also republishes this team's `outgoing/` copies whose `out` post is recorded (an interrupted `mail send`:
"publication not confirmed" settles within one interval) and rewrites the registry entry once it is an hour old.
"""
import hashlib
import os
import sys
import time

from tools import command_errors

VERB = "mail receive"
FLAGS = dict(message_id="the message", sha256="the message's bytes")
# An outgoing copy younger than this belongs to a `mail send` still running: the manager leaves it to that command.
SETTLE_AFTER_SECONDS = 60
# The registry entry is rewritten (seen now) once it is this old, so a long-serving team stays visibly alive.
REFRESH_SECONDS = 3600


def _team_name(value):
    from tools import mail_command
    return mail_command._team_name(value)


def _waiting(mailbox, name, now=None):
    """Whether `name`/ holds a message: any one in new/; in outgoing/ one older than SETTLE_AFTER_SECONDS."""
    from baton_v12 import mail
    held = mail.entries(mailbox, name)
    if name != mail.OUTGOING:
        return bool(held)
    now = time.time() if now is None else now
    for message_id in held:
        try:
            if now - os.lstat(os.path.join(mailbox, name, mail.message_file(message_id))).st_mtime >= SETTLE_AFTER_SECONDS:
                return True
        except FileNotFoundError:
            continue
    return False


def _stale(config, now=None):
    from tools import mail_command
    try:
        age = (time.time() if now is None else now) - os.stat(mail_command.registry_place(config, config["team"])).st_mtime
    except OSError:
        return True
    return age >= REFRESH_SECONDS


def pending(config_path=None, *, now=None):
    """THE MANAGER'S CHEAP QUESTION at the end of each wait interval (never in the 0.2 s poll): does this instance's
    mail need `run`? True when `new/` holds a message, `outgoing/` holds one a finished send left, or the registry
    entry is an hour old -- and only for the instance that owns its team's mail now (a retired instance, or one
    awaiting its load, never scans). Mail not set up, or anything unreadable, is False: `run` and `mail receive` say
    why."""
    from baton_v12 import mail
    from tools import instance, mail_command
    destination = mail_command.serving_destination(config_path)
    if destination is None:
        return False
    try:
        config = mail_command.configured(destination)
        if config is None:
            return False
        # OWNERSHIP FIRST (review 09N r1 C-a): an instance that does not own the team's mail never reads its mailbox.
        if mail_command.owner_notice(instance.read(instance.layout(destination)["instance"]), config) is not None:
            return False
        return (_waiting(config["mailbox"], mail.NEW, now) or _waiting(config["mailbox"], mail.OUTGOING, now)
                or _stale(config, now))
    except (mail.MailRefusal, instance.InstanceRefusal, OSError):
        return False


# -- one message ---------------------------------------------------------------------------------------------------


def _work_status(authority, work_id):
    from baton_v12.authority import Refusal
    try:
        return authority.project_work(work_id)["status"]
    except Refusal:
        return None


def _shown(authority, work_id):
    return (authority.work_display_id(work_id) or work_id) + " (" + work_id + ")" if work_id else ""


def _regarded(authority, document, team):
    """The distinct OPEN local Jobs `regarding` names (entries of this team that resolve to an open Job here), in
    canonical ids (review 09N r1 #7: a closed one is never a destination, so it never counts)."""
    from baton_v12.authority import Refusal
    held = []
    for one in document["regarding"]:
        if one["team"] != team:
            continue
        try:
            work_id = authority.resolve_work(one["job"])
        except Refusal:
            continue
        if _work_status(authority, work_id) == "open" and work_id not in held:
            held.append(work_id)
    return held


def _history(authority, holders, name):
    """Every earlier mail post of thread `name` across its (closed) holders, oldest holder first, each message once."""
    from baton_v12 import mail
    seen, held = set(), []
    for work_id in reversed(holders):
        for post in authority.work_discussion(work_id, name)["posts"]:
            row = mail.post_record(name, post["body"])
            if row is None or (row["message_id"], row["dir"]) in seen:
                continue
            seen.add((row["message_id"], row["dir"]))
            held.append(post)
    return held


def _continuation(document, closed, authority):
    from baton_v12 import mail
    return ("Continues the mail conversation of closed Job " + _shown(authority, closed) + ", thread "
            + mail.thread_name(document["thread_id"]) + "; a closed Job never takes mail. Its earlier messages are "
            "copied into that thread here.\n\n" + mail.objective(document))


def record(authority, owner, config, document, payload):
    """Record one checked incoming message on its conversation Job in ONE Authority transaction; the route taken.

    The destination is decided INSIDE the transaction, so a Job closed or a thread opened meanwhile is seen."""
    from baton_v12 import mail
    from baton_v12.authority.identity import derived
    from tools import owner_request
    message_id = document["message_id"]
    request_id = derived(message_id, "mail-receive")
    name = mail.thread_name(document["thread_id"])
    body = mail.post_text(document, "in")

    def capture(objective):
        # The project is chosen only when a Job is captured (review 09N r1 EDGE): a project that cannot take a new Job
        # never blocks a message for a Job that already exists.
        from tools import job_capture_command
        project, source = job_capture_command.select_project(authority, owner, config["project"])
        return authority.capture_work(owner, project_uuid=project, source=source, display_name=document["subject"],
                                      objective=objective, labels=mail.LABELS,
                                      operation_id=derived(request_id, "capture"))["work_id"]

    def act():
        holders = authority.work_of_thread(name)
        live = [one for one in holders if _work_status(authority, one) == "open"]
        continues = copied = None
        if live:
            route, work_id = "thread", live[0]
        elif holders:
            route, continues = "continued", holders[0]
            work_id = capture(_continuation(document, continues, authority))
            copied = _history(authority, holders, name)
        else:
            regarded = _regarded(authority, document, config["team"])
            if len(regarded) == 1:
                route, work_id = "regarding", regarded[0]
            else:
                route, work_id = "new", capture(mail.objective(document))
        if route != "thread":
            authority.open_work_thread(owner, work=work_id, thread=name, operation_id=derived(request_id, "thread"))
        for number, post in enumerate(copied or ()):
            authority.post_work_discussion(owner, work=work_id, thread=name, body=post["body"],
                                           operation_id=derived(request_id, "copy", number),
                                           recorded=[post["author"], post["recorded_at"]])
        authority.post_work_discussion(owner, work=work_id, thread=name, body=body,
                                       operation_id=derived(request_id, "post"))
        return dict(work_id=work_id, route=route, continues=continues, copied=len(copied or ()))

    _, created, value = owner_request.bound(
        authority, owner, request_id=request_id, verb=VERB, flags=FLAGS,
        arguments=dict(message_id=message_id, sha256=hashlib.sha256(payload).hexdigest()), act=act)
    if created:
        return value
    found = mail.recorded(authority, document["thread_id"], message_id, "in")
    return dict(work_id=found[0] if found else None, route="already", continues=None, copied=0)


def _conflict(mailbox, message_id, document, first, where):
    """A second copy of an already received message id that is not the same message: moved to bad/ with the members
    that differ (`first`, the first envelope, when known), the first record left as it is."""
    from baton_v12 import mail
    differs = ""
    if first is not None:
        try:
            earlier = mail.loads(first, "the first copy")
            differs = "; it differs in " + ", ".join(sorted(key for key in set(earlier) | set(document)
                                                            if earlier.get(key) != document.get(key)))
        except mail.MailRefusal:
            differs = ""
    said = ("message " + message_id + " was already received (the first copy is kept: " + where + ")" + differs
            + "; a message id names one message, so this copy was not recorded")
    mail.settle(mailbox, message_id, mail.BAD, said)
    return "bad", said, None


def receive(authority, owner, config, message_id):
    """One message of `new/`: (state, said, work_id). States: recorded, already, bad (moved to bad/), kept (left in
    new/ for the next run, with why)."""
    from baton_v12 import mail
    from baton_v12.authority import Refusal
    from baton_v12.contracts import ContractRefusal
    mailbox = config["mailbox"]
    try:
        payload = mail.read_file(os.path.join(mailbox, mail.NEW, mail.message_file(message_id)), mail.MAX_ENVELOPE_BYTES)
    except mail.MailRefusal as failure:
        mail.settle(mailbox, message_id, mail.BAD, str(failure))
        return "bad", str(failure), None
    if payload is None:
        return "gone", "already taken from new/", None
    try:
        document = mail.parse_envelope(payload, _team_name, what="message " + message_id)
        if document["message_id"] != message_id:
            raise mail.MailRefusal("message " + message_id + " carries the message_id " + document["message_id"]
                                   + "; a message file is named by its own id")
        if document["to"]["team"] != config["team"]:
            raise mail.MailRefusal("message " + message_id + " is addressed to team " + document["to"]["team"]
                                   + ", not this team (" + config["team"] + ")")
        body = mail.post_text(document, "in")
    except mail.MailRefusal as failure:
        mail.settle(mailbox, message_id, mail.BAD, str(failure))
        return "bad", str(failure), None
    # RULE 2 (copilot 2026-12-23): A RECEIVED MESSAGE'S IDENTITY IS ITS MESSAGE ID, whatever its thread. The first
    # copy recorded is kept (its done/ envelope and its post); a later copy under the same id is only "already" when
    # it is that same message, else a conflict reported in bad/, never a second Job or an overwrite.
    done = mail.read_file(os.path.join(mailbox, mail.DONE, mail.message_file(message_id)), mail.MAX_ENVELOPE_BYTES)
    if done is not None:
        if done == payload:
            mail.settle(mailbox, message_id, mail.DONE)
            return "already", "already received (done/ holds the same message)", None
        return _conflict(mailbox, message_id, document, done, "done/" + mail.message_file(message_id))
    found = mail.recorded(authority, document["thread_id"], message_id, "in")
    if found is not None:
        if found[1] != body:
            return _conflict(mailbox, message_id, document, None, "its post on Job " + _shown(authority, found[0]))
        mail.settle(mailbox, message_id, mail.DONE)
        return "already", "already recorded on Job " + _shown(authority, found[0]), found[0]
    try:
        held = record(authority, owner, config, document, payload)
    except ContractRefusal as refusal:
        # The request rule: this message id was bound to other bytes. Never recorded twice, never over the first.
        mail.settle(mailbox, message_id, mail.BAD, refusal.message)
        return "bad", refusal.message, None
    except Refusal as refusal:
        return "kept", str(refusal), None
    mail.settle(mailbox, message_id, mail.DONE)
    work = _shown(authority, held["work_id"])
    said = {"thread": "on Job " + work + ", which holds the thread",
            "regarding": "on Job " + work + ", which it is regarding (thread opened)",
            "new": "on new parked Job " + work + " titled with the subject, labelled mail, later",
            "continued": "on new parked Job " + work + " continuing closed Job " + _shown(authority, held["continues"] or "")
                         + " (" + str(held["copied"]) + " earlier messages copied)",
            "already": "already recorded on Job " + work}[held["route"]]
    return "recorded", "from " + document["from"]["team"] + " " + said, held["work_id"]


def republish(authority, config, message_id):
    """One outgoing/ copy a finished send left: published once its `out` post is recorded, then moved to sent/. A copy
    whose message was never recorded stays for its own `mail send` rerun. (state, said)."""
    from baton_v12 import mail
    from tools import mail_command
    mailbox = config["mailbox"]
    try:
        payload = mail.read_file(os.path.join(mailbox, mail.OUTGOING, mail.message_file(message_id)),
                                 mail.MAX_ENVELOPE_BYTES)
        if payload is None:
            return "gone", "already settled"
        document = mail.parse_envelope(payload, _team_name, what="this team's copy of message " + message_id)
        found = mail.recorded(authority, document["thread_id"], message_id, "out")
        if found is None or found[1] != mail.post_text(document, "out"):
            return "unrecorded", ("not recorded on any Job; its own `mail send` (the same request id) records and "
                                  "publishes it")
        target = mail_command.registered(config, document["to"]["team"])
        if target is None:
            return "kept", "team " + document["to"]["team"] + " is no longer registered: publication not confirmed"
        if mail_command.unread(target):
            return "kept", ("team " + document["to"]["team"] + " no longer reads " + ", ".join(mail_command.unread(target))
                            + ": publication not confirmed")
        published = mail.publish(target["mailbox"], message_id, payload)
        mail.settle_sent(mailbox, message_id)
    except (mail.MailRefusal, OSError) as failure:
        return "kept", "publication not confirmed (" + str(failure) + ")"
    return "published", ("published to " if published else "already published to ") + document["to"]["team"]


# -- the whole mailbox ---------------------------------------------------------------------------------------------


def arrival_order(mailbox):
    """The message ids in `new/` in the order their senders wrote them: by `created_at`, then by publication time,
    then by id (a thread's messages are recorded in that order). An unreadable file sorts first: it only goes to bad/."""
    from baton_v12 import mail
    keyed = []
    for message_id in mail.entries(mailbox, mail.NEW):
        path = os.path.join(mailbox, mail.NEW, mail.message_file(message_id))
        try:
            created = mail.loads(mail.read_file(path, mail.MAX_ENVELOPE_BYTES) or b"{}", path).get("created_at")
            published = os.lstat(path).st_mtime_ns
        except (mail.MailRefusal, OSError):
            created, published = None, 0
        keyed.append((created if type(created) is str else "", published, message_id))
    return [message_id for _, _, message_id in sorted(keyed)]


def run(selector, *, clock, wait=True, outgoing_age=SETTLE_AFTER_SECONDS):
    """Receive every message in `new/`, republish settled `outgoing/` copies and refresh a stale registry entry, under
    the mailbox lock. [(kind, message_id, state, said)]. Refuses (CommandRefusal with its exit) an instance that does
    not own its team's mail now, mail not set up, or an unusable mailbox; raises mail.Locked when `wait` is False and
    another process holds the lock."""
    from baton_v12 import mail
    from tools import instance, job_capture_command, mail_command
    document = instance.read(instance.selector_path(selector))
    mail_command._owned(document, "receive")
    config = mail_command._configured(selector, document)
    mailbox = config["mailbox"]
    try:
        mail.check_mailbox(mailbox, mail.DIRECTORIES)
    except mail.MailRefusal as failure:
        mail_command._relayed(failure, mail_command._setup_exit(selector, "repair this team's mailbox"))
    results = []
    lock = mail.locked(mailbox, wait=wait)
    try:
        _, owner, opened = job_capture_command._open(selector)
        with opened as authority:
            for message_id in arrival_order(mailbox):
                state, said, _ = receive(authority, owner, config, message_id)
                if state != "gone":
                    results.append(("in", message_id, state, said))
            now = time.time()
            for message_id in mail.entries(mailbox, mail.OUTGOING):
                try:
                    age = now - os.lstat(os.path.join(mailbox, mail.OUTGOING, mail.message_file(message_id))).st_mtime
                except FileNotFoundError:
                    continue
                if age < outgoing_age:
                    continue
                state, said = republish(authority, config, message_id)
                if state not in ("gone", "unrecorded") or outgoing_age == 0:
                    results.append(("out", message_id, state, said))
        if _stale(config):
            try:
                mail_command.register(document, config, clock=clock)
                results.append(("registry", config["team"], "refreshed", "registry entry rewritten, seen now"))
            except mail.MailRefusal as failure:
                results.append(("registry", config["team"], "kept", str(failure)))
    finally:
        os.close(lock)
    return results


def serving_intake(config_path=None, *, clock=None, stream=None):
    """The serving manager's intake, between two sweeps: `run` without waiting for a held lock. Never stops serving:
    each refusal or fault is said once on stderr with the command that repairs it."""
    from baton_v12 import mail
    from tools import instance, mail_command
    destination = mail_command.serving_destination(config_path)
    if destination is None:
        return None
    selector = instance.layout(destination)["instance"]
    stream = stream or sys.stderr
    try:
        results = run(selector, clock=clock or mail_command._clock(), wait=False)
    except mail.Locked:
        return None
    except Exception as failure:  # one line, then serving continues: mail never stops the manager
        print("mail intake refused: " + str(failure) + "; see " + command_errors.command_text(
            ["mail", "receive", "--instance", selector]), file=stream, flush=True)
        return None
    for kind, message_id, state, said in results:
        if state in ("kept", "bad"):
            print("mail " + kind + " " + message_id + " " + state + ": " + said + "; see " + command_errors.command_text(
                ["mail", "receive", "--instance", selector]), file=stream, flush=True)
    return results
