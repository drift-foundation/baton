"""`mail setup|send|receive|list|show|settle` (Job 092 slices M1, M2 and M3, owner approval 2026-12-23; v12/docs/MAIL.md).

`setup` gives this instance's team a mailbox (`<config root>/mail/mailboxes/<team>/` unless named), writes the
instance's one mail configuration (`<instance>/config/mail.json`) and the team's registry entry
(`<config root>/mail/registry/<team>.json`); the manager rewrites that entry when it starts serving
(`serving_registration`), so an idle team stays findable. `send` composes one `baton.mail/1` message, persists it in
this team's `outgoing/`, records it as an `out` post in the thread `mail-<thread>` on its conversation Job (`--job J`,
or a new parked Job titled with the subject and labelled `mail` and `later`), publishes it into the receiving team's
`new/` once and moves its own copy to `sent/`. A rerun under the same request id publishes the same bytes. `list`
names the registered teams and this team's sent messages; `show` prints one of them.

`settle` (M3) records the owner's statement that a received message a Run did not handle needs no worker, so it
no longer holds that Run before INTEGRATE (`job_manager/mail_delivery.py`).

`receive` (M2) records every message waiting in this team's `new/` on its conversation Job, as the serving manager
does between two sweeps (`tools/mail_intake.py`). Nothing here reads another team's mailbox beyond checking that its
`new/` is a private directory.
"""
import argparse
import hashlib
import os
import sys

from baton_v12 import exits
from tools import command_errors

PROG = "baton-v12-stack mail"
VERBS = {
    "setup": "Give this instance's team a mailbox and register it, so other teams can send it mail.",
    "send": "Send one message to another team, recorded on its conversation Job.",
    "receive": "Record the messages waiting for this team on their conversation Jobs (the serving manager does it too).",
    "list": "List the registered teams and the messages this team sent.",
    "show": "Print one message this team sent, with whether its publication is confirmed; or, with --job J, the Job's whole "
            "mail conversation.",
    "settle": "Settle a received message a Run did not handle, with your statement, so it no longer holds the Run.",
}
VERB = "mail send"
# One request id, one complete request (05Q): the canonical argument set of `mail send` and how a refusal names each.
FLAGS = dict(to="--to", subject="--subject", body_sha256="--body-file/--body", reply_to="--reply-to", thread="--thread",
             job="--job", regarding="--regarding", closes="--closes")
# The recording act's own request (one Authority transaction: capture, thread, post), derived from the send's id.
RECORD_VERB = "mail record"
RECORD_FLAGS = dict(message_id="the message", job="--job", thread="the thread")
SETTLE_VERB = "mail settle"
SETTLE_FLAGS = dict(message="MSG", job="--job", reason="--reason")


def parser():
    held = command_errors.ArgumentParser(
        prog=PROG, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Cross-team mail: teams on this host exchange messages (baton.mail/1); each message is a post on "
                    "the Job it is about. Set up once with `mail setup --instance I`. Put the verb first, then --help.")
    verbs = held.add_subparsers(dest="verb", required=True, metavar="VERB")
    for verb, purpose in VERBS.items():
        one = verbs.add_parser(verb, help=purpose, description=purpose)
        one.add_argument("--instance", metavar="I", help="the instance's instance.json (default: this command's own)")
        if verb == "setup":
            one.add_argument("--team", help="the team name, only for an instance installed without `--team`")
            one.add_argument("--mailbox", metavar="DIR", help="the mailbox (default <config root>/mail/mailboxes/TEAM)")
            one.add_argument("--registry", metavar="DIR", help="the registry every team of this host shares "
                                                               "(default <config root>/mail/registry)")
            one.add_argument("--project", help="the project new conversation Jobs belong to (UUID or name; omitted, "
                                               "the only registered one)")
        if verb == "send":
            one.add_argument("--to", required=True, metavar="TEAM", help="the receiving team, as registered")
            one.add_argument("--subject", required=True, help="one line, at most 200 characters")
            given = one.add_mutually_exclusive_group(required=True)
            given.add_argument("--body-file", metavar="F", help="the message text, a UTF-8 file of at most 14800 bytes")
            given.add_argument("--body", metavar="TEXT", help="the message text; `-` reads it from standard input")
            one.add_argument("--reply-to", action="append", default=[], metavar="MSG",
                             help="a message this one answers (repeatable, at most 16, one thread); needs --job")
            one.add_argument("--thread", metavar="T", help="continue thread T without answering a message; needs --job")
            one.add_argument("--job", metavar="J", help="the conversation Job: the message is posted in its mail-<thread> "
                                                        "thread and replies come back there. Omitted, a new parked Job "
                                                        "titled with the subject is captured (labels mail, later)")
            one.add_argument("--regarding", action="append", default=[], metavar="TEAM/JOB",
                             help="a Job (of any team) this message is about (repeatable, at most 8)")
            one.add_argument("--closes", action="store_true", help="this message closes the thread")
            command_errors.request_id(one, required=True)
        if verb == "show":
            one.add_argument("message", metavar="MSG", nargs="?", help="the id of a message this team sent")
            one.add_argument("--job", metavar="J", help="instead: the Job's whole mail conversation, thread by thread, with "
                                                        "what is for us, what waits for the other team and what is closed")
        if verb == "settle":
            one.add_argument("message", metavar="MSG", help="the received message's id")
            one.add_argument("--job", required=True, metavar="J", help="the conversation Job holding the message")
            one.add_argument("--reason", required=True, metavar="TEXT",
                             help="your statement: why no worker needs to handle it (recorded as a post)")
            command_errors.request_id(one, required=True)
    return held


def _team_name(value):
    from tools import instance_name
    return instance_name.project_name(value)


def _shown(selector):
    from tools import stack_command
    return stack_command.typed(selector)


def _refusal(message, *exit_list):
    return exits.attach(command_errors.CommandRefusal(message), list(exit_list))


def _setup_words(selector, **extra):
    from baton_v12 import mail
    return mail.setup_words(_shown(selector), **extra)


def _setup_exit(selector, text="set up mail for this instance", **extra):
    return _step("setup", _setup_words(selector, **extra), text)


def _taking(config):
    """The operands of the `mail setup` that (re)registers this instance for its configured team: the team and the
    project always, so an installation without a recorded team gets the `--team` it needs (review 09N r2 EDGE)."""
    return dict(team=config["team"], project=config["project"])


def _relayed(failure, *exit_list):
    """A MailRefusal said as a command refusal, carrying `exit_list`."""
    raise _refusal(str(failure), *exit_list) from None


# -- configuration and registry ---------------------------------------------------------------------------------


def config_root():
    from tools import provider_checks
    return str(provider_checks.config_root())


def config_place(destination):
    from baton_v12 import mail
    return mail.config_path(destination)


def configured(destination):
    """This instance's mail configuration (`baton.mail-config/1`), or None when mail is not set up."""
    from baton_v12 import mail
    return mail.configured(destination, _team_name)


def _owned(document, verb):
    """Refuse, before anything is read or written, an instance that does not own its team's mail now (review r1
    EDGE, r2 EDGE 1: retired, or awaiting its load); the exit runs `mail <verb>` on the instance the team name names."""
    from tools import instance
    notice = instance.team_notice(document)
    if notice is not None:
        raise _refusal("this instance does not own team " + str(document.get("team")) + "'s mail now (" + notice + "); use the "
                       "instance its team name names. Nothing was changed.",
                       _step(verb, ["mail", verb, "--instance", owning_instance(document)], "use the team's live instance"))


def _configured(selector, document):
    """This instance's mail configuration, refused when mail is not set up or when this instance does not own its
    team's mail now (review r1 EDGE: a retired instance, or one awaiting its load, never reads or writes the mailbox
    the live instance owns)."""
    from baton_v12 import mail
    destination = document["destination"]
    _owned(document, "list")
    try:
        held = configured(destination)
    except mail.MailRefusal as failure:
        _relayed(failure, _setup_exit(selector, "write the configuration again"))
    if held is None:
        raise _refusal("mail is not set up for this instance (" + config_place(destination) + " is absent); set it up "
                       "first. Nothing was changed.", _setup_exit(selector))
    try:
        notice = owner_notice(document, held)
    except mail.MailRefusal as failure:
        _relayed(failure, _setup_exit(selector, "register this team again"))
    if notice is not None:
        entry = registered(held, held["team"])
        there = [_step("there", ["mail", "list", "--instance", entry["instance"]], "use the instance the registry "
                       "names")] if entry is not None else []
        raise _refusal("this instance does not own team " + held["team"] + "'s mail now (" + notice + "). Nothing was "
                       "changed.", *there,
                       _setup_exit(selector, "register this instance for the team (its own explicit act)",
                                   **_taking(held)))
    return held


def owner_notice(document, config):
    """None when this instance owns its team's mail now; else why not. RULE 3 (copilot 2026-12-23): OWNERSHIP IS
    POSITIVE. Only the instance the team's registry entry names owns its mail, and only while its 08D team name does
    not name another installation (`instance.team_notice`). A missing entry is no ownership: only `mail setup` (its
    own explicit act) writes one."""
    from tools import instance
    notice = instance.team_notice(document)
    if notice is not None:
        return notice
    entry = registered(config, config["team"])
    if entry is None:
        return ("team " + config["team"] + " has no registry entry in " + config["registry"] + ", so no instance owns "
                "its mail")
    if entry["instance"] != owning_instance(document):
        return ("taken over: the registry entry of team " + config["team"] + " names the instance " + entry["instance"]
                + ", which ran `mail setup` for it")
    return None


def mailbox_state(destination):
    """092 M4: instance `destination`'s mailbox as the shared status read composes its `mail` member
    (`work_views.mail_member`): None when mail is not set up; `{team, waiting_intake, bad, unconfirmed}` while this
    instance owns its team's mail (`owner_notice`); else `{team?, unavailable}` saying why it was not read."""
    from baton_v12 import mail
    from tools import instance
    team = {}
    try:
        config = configured(destination)
        if config is None:
            return None
        team = {"team": config["team"]}
        notice = owner_notice(instance.read(instance.layout(destination)["instance"]), config)
        if notice is not None:
            return dict(team, unavailable="mailbox not read here: " + notice)
        return dict(team, waiting_intake=len(mail.entries(config["mailbox"], mail.NEW)),
                    bad=len(mail.entries(config["mailbox"], mail.BAD)),
                    unconfirmed=len(mail.entries(config["mailbox"], mail.OUTGOING)))
    except (mail.MailRefusal, instance.InstanceRefusal, OSError, ValueError) as failure:
        return dict(team, unavailable="mailbox unreadable: " + str(failure))


def owning_instance(document):
    """The instance.json the registry names for this instance: through its team name (08D) when it records one, so
    the entry stays right across a move; else its own."""
    from tools import instance, instance_name
    team = document.get("team")
    if team:
        folder, _ = instance_name.beside(document["destination"])
        return os.path.join(folder, team, instance_name.HOME, instance_name.FILENAME)
    return instance.layout(document["destination"])["instance"]


def registry_place(config, team):
    from baton_v12 import mail
    return mail.registry_path(config, team)


def registered(config, team):
    """The registry entry of `team`, or None."""
    from baton_v12 import mail
    return mail.registered(config, team, _team_name)


def teams(config):
    """Every registered team's entry, by team name; an unreadable entry is skipped."""
    from baton_v12 import mail
    try:
        names = sorted(one[:-5] for one in os.listdir(config["registry"]) if one.endswith(".json")
                       and not one.startswith("."))
    except OSError:
        return {}
    held = {}
    for name in names:
        try:
            one = registered(config, name) if _team_name(name) else None
        except mail.MailRefusal:
            one = None
        if one is not None:
            held[name] = one
    return held


def register(document, config, *, clock, take=False):
    """Write this team's registry entry (seen now). A different mailbox already registered for the team refuses. Only
    `mail setup` (`take`) may write over an entry another instance holds: a manager's registration or refresh never
    takes the team back (review 09N r1 C-c)."""
    from baton_v12 import mail
    from tools import instance
    notice = instance.team_notice(document) if take else owner_notice(document, config)
    if notice is not None:
        raise mail.MailRefusal("this instance does not own team " + str(document.get("team")) + "'s mail now (" + notice
                               + "), so it registers nothing")
    earlier = registered(config, config["team"])
    if earlier is not None and earlier["mailbox"] != config["mailbox"]:
        raise mail.MailRefusal("team " + config["team"] + " is registered with the mailbox " + earlier["mailbox"]
                               + " (by " + earlier["instance"] + "), not " + config["mailbox"] + "; one team has one "
                               "mailbox")
    entry = mail.registry_entry(team=config["team"], mailbox=config["mailbox"], instance=owning_instance(document),
                                seen_at=clock(), team_name=_team_name)
    mail.make_private(config["registry"])
    mail.write_document(registry_place(config, config["team"]), entry)
    return entry


def _clock():
    from baton_v12.authority.core import _utc_now
    return _utc_now


def serving_destination(config_path=None):
    """THE SERVING MANAGER'S INSTANCE: the destination of its deployment configuration (`config_path`, else the
    stack's configuration environment), or None. Registration and intake both ask it."""
    if config_path is None:
        from tools.stack import CONFIG_ENV
        config_path = os.environ.get(CONFIG_ENV)
    return os.path.dirname(os.path.abspath(config_path)) if config_path else None


def unread(entry):
    """The formats this build writes that a registered team does not read (empty: it reads them all)."""
    from baton_v12 import mail
    return [one for one in mail.READS if one not in entry["reads"]]


def serving_registration(config_path=None, *, clock=None, stream=None):
    """The manager's serve-start registration (r1 C-a): an instance with mail set up rewrites its registry entry when
    its manager starts serving, whether or not it has any Job or mail. Never stops serving: a failure is said once,
    with the setup command that repairs it."""
    from baton_v12 import mail
    from tools import instance
    destination = serving_destination(config_path)
    if destination is None:
        return None
    selector = instance.layout(destination)["instance"]
    config = None
    try:
        config = configured(destination)
        if config is None:
            return None
        return register(instance.read(selector), config, clock=clock or _clock())
    except (mail.MailRefusal, instance.InstanceRefusal, OSError) as failure:
        print("mail registration refused: " + str(failure) + "; repair it with "
              + command_errors.command_text(_setup_words(selector, **(_taking(config) if config else {}))),
              file=stream or sys.stderr, flush=True)
        return None


# -- setup ------------------------------------------------------------------------------------------------------


def cmd_setup(args, stream, clock):
    from baton_v12 import durable, mail
    from tools import instance, job_capture_command
    selector = args.instance or instance.own_selector()
    selector_path, owner, opened = job_capture_command._open(selector)
    document = instance.read(selector_path)
    _owned(document, "setup")
    recorded = document.get("team")
    if recorded and args.team and args.team != recorded:
        raise _refusal("this instance was installed for team " + recorded + ", so its mail is that team's; drop --team "
                       "(or name " + recorded + "). Nothing was changed.", _setup_exit(selector, "set up mail for team "
                                                                                     + recorded))
    team = recorded or args.team
    if not team:
        raise _refusal("this instance was installed without a team name; name the team its mail is for. Nothing was "
                       "changed.", _setup_exit(selector, "name the team", team="<team>"))
    if not _team_name(team):
        raise _refusal("invalid team name " + repr(team) + ": a team name follows the project-name rule. Nothing was "
                       "changed.", _setup_exit(selector, "name a valid team", team="<team>"))
    root = config_root()
    mailbox = os.path.realpath(args.mailbox or os.path.join(root, "mail", "mailboxes", team))
    registry = os.path.realpath(args.registry or os.path.join(root, "mail", "registry"))
    with opened as authority:
        project, _ = job_capture_command.select_project(authority, owner, args.project)
    try:
        earlier = configured(document["destination"])
    except mail.MailRefusal as failure:
        earlier = None
        print("replacing an unreadable mail configuration: " + str(failure), file=sys.stderr)
    if earlier is not None and (earlier["team"], earlier["mailbox"]) != (team, mailbox):
        raise _refusal("this instance's mail is set up for team " + earlier["team"] + " with the mailbox "
                       + earlier["mailbox"] + "; messages in it would be stranded by another. Keep it. Nothing was "
                       "changed.", _setup_exit(selector, "keep the configured mailbox", mailbox=earlier["mailbox"]))
    config = mail.config_document(team=team, registry=registry, mailbox=mailbox, project=project, team_name=_team_name)
    try:
        earlier_entry = registered(config, team)
    except mail.MailRefusal:
        earlier_entry = None
    if earlier_entry is not None and earlier_entry["mailbox"] != mailbox:
        raise _refusal("team " + team + " is registered with the mailbox " + earlier_entry["mailbox"] + " (by "
                       + earlier_entry["instance"] + "); one team has one mailbox. Use it. Nothing was changed.",
                       _setup_exit(selector, "use the registered mailbox", mailbox=earlier_entry["mailbox"]))
    try:
        mail.make_mailbox(mailbox)
        mail.make_private(registry)
        durable.make_directory(os.path.dirname(config_place(document["destination"])), 0o700)
        mail.write_document(config_place(document["destination"]), config)
        entry = register(document, config, clock=clock, take=True)
    except mail.MailRefusal as failure:
        _relayed(failure, _setup_exit(selector, "set up mail again once that is repaired"))
    print("mail is set up for team " + team + " (" + ("unchanged" if earlier == config else "configured") + ")",
          file=stream)
    print("  mailbox   " + mailbox, file=stream)
    print("  registry  " + registry_place(config, team) + " (instance " + entry["instance"] + ")", file=stream)
    print("  project   " + project, file=stream)
    print("Send a message: " + command_errors.shown(["mail", "send", "--instance", _shown(selector), "--to", "<team>",
                                                      "--subject", "<subject>", "--body-file", "<file>",
                                                      "--request-id", "<new-uuid>"]), file=stream)
    return 0


# -- send -------------------------------------------------------------------------------------------------------


def _again(args, selector, **changed):
    """The words of this `mail send` with `changed` operands (None drops one)."""
    given = dict(to=args.to, subject=args.subject, body_file=args.body_file, body=args.body, reply_to=args.reply_to,
                 thread=args.thread, job=args.job, regarding=args.regarding, closes=args.closes,
                 request_id=args.request_id)
    given.update(changed)
    from baton_v12 import mail
    return mail.send_words(_shown(selector), **given)


def _step(label, words, text):
    from baton_v12 import command_line
    return exits.exit(label, command_errors.installed_argv(words), text, command_line.fill_of(words) or None)


def _body(args, selector):
    from baton_v12 import mail
    if args.body_file is not None:
        try:
            with open(args.body_file, "rb") as reading:
                payload = reading.read(mail.MAX_BODY_BYTES + 1)
        except OSError as failure:
            raise _refusal("cannot read the body file " + args.body_file + " (" + (failure.strerror or type(failure).__name__)
                           + "). Nothing was sent.", _step("again", _again(args, selector, body_file="<file>"),
                                                           "send it with a readable body file")) from None
    elif args.body == "-":
        payload = sys.stdin.buffer.read(mail.MAX_BODY_BYTES + 1)
    else:
        payload = args.body.encode("utf-8", "surrogatepass")
    # THE BYTE LIMIT FIRST (review r1 C-e), by the one body limit (review r2 K): a longer body is refused with its split
    # advice before any decoding, so a valid long UTF-8 body read through a bounded buffer is never called undecodable.
    try:
        mail.check_body_size(len(payload), whole=args.body_file is None and args.body != "-")
    except mail.MailRefusal as failure:
        _relayed(failure, _split(args, selector))
    try:
        text = payload.decode("utf-8")
    except UnicodeError:
        raise _refusal("the body is not UTF-8 text. Nothing was sent.",
                       _step("again", _again(args, selector, body=None, body_file="<file>"), "send a UTF-8 body")) from None
    try:
        return mail.check_body(text)
    except mail.MailRefusal as failure:
        _relayed(failure, _split(args, selector))


def _split(args, selector):
    return _step("first", _again(args, selector, body=None, body_file="<first-part>", request_id="<new-uuid>"),
                 "send the first part; then each further part with --job and --thread naming the conversation")


def _regarding(values, args, selector):
    from baton_v12 import mail
    held = []
    for value in values:
        team, _, job = value.partition("/")
        held.append({"team": team, "job": job})
    try:
        return mail.check_regarding(held, _team_name)
    except mail.MailRefusal as failure:
        _relayed(failure, _step("again", _again(args, selector, regarding=["<team>/<job>"]),
                                "name each Job as TEAM/JOB, at most 8"))


def _target(config, team, args, selector):
    """The receiving team's registry entry, its mailbox proved a private maildir this build can write to."""
    from baton_v12 import mail
    try:
        entry = registered(config, team) if _team_name(team) else None
    except mail.MailRefusal as failure:
        _relayed(failure, _step("list", ["mail", "list", "--instance", _shown(selector)], "list the registered teams"))
    if entry is None:
        known = sorted(teams(config))
        raise _refusal("no team " + repr(team) + " is registered in " + config["registry"] + "; registered: "
                       + (", ".join(known) or "none") + ". The other team runs `mail setup` on its instance. Nothing "
                       "was sent.", *[_step("to", _again(args, selector, to=one), "send it to " + one) for one in known],
                       _step("list", ["mail", "list", "--instance", _shown(selector)], "list the registered teams"))
    missing = unread(entry)
    if missing:
        raise _refusal("team " + team + " reads " + ", ".join(entry["reads"]) + ", not " + ", ".join(missing)
                       + "; its instance needs a release that reads it (its owner reruns `mail setup` after the "
                       "upgrade). Nothing was sent.", _step("list", ["mail", "list", "--instance", _shown(selector)],
                                                            "list the registered teams"))
    try:
        mail.check_mailbox(entry["mailbox"], (mail.NEW,))
    except mail.MailRefusal as failure:
        _relayed(mail.MailRefusal("team " + team + "'s registered mailbox is not usable: " + str(failure) + ". Its "
                                  "owner reruns `mail setup` on that instance. Nothing was sent."),
                 _step("again", _again(args, selector), "send it again once that is repaired"))
    return entry


def _conversation(authority, work_id, args, selector, request_id):
    """(thread_id, in_reply_to) for a new message of this request on Job `work_id` (or a new Job: None)."""
    from baton_v12 import mail
    from baton_v12.authority.identity import derived
    if work_id is None:
        return derived(request_id, "thread"), []
    discussion = authority.work_discussion(work_id)
    held = mail.records(discussion)
    names = {one["thread"] for one in discussion["threads"]}
    if args.reply_to:
        where = {}
        for name, rows in held.items():
            for row in rows:
                where.setdefault(row["message_id"], (name, row["team"]))
        missing = [one for one in args.reply_to if one not in where]
        if missing:
            raise _refusal("Job " + args.job + " holds no message " + ", ".join(missing) + "; --reply-to names "
                           "messages of its mail threads. Nothing was sent.",
                           _step("show", ["job", "status", args.job, "--instance", _shown(selector)], "see the Job"))
        threads = {where[one] for one in args.reply_to}
        if len(threads) != 1:
            raise _refusal("the replied messages belong to " + str(len(threads)) + " threads; one message answers "
                           "messages of one thread. Nothing was sent.",
                           _step("again", _again(args, selector, reply_to=["<message>"]), "answer one thread's messages"))
        (name, team), = threads
        if team != args.to:
            raise _refusal("the replied messages are " + team + "'s, not " + args.to + "'s. Nothing was sent.",
                           _step("to", _again(args, selector, to=team), "answer " + team))
        thread = name[len(mail.THREAD_PREFIX):]
        if args.thread is not None and args.thread != thread:
            raise _refusal("the replied messages are in thread " + thread + ", not " + args.thread + ". Nothing was "
                           "sent.", _step("again", _again(args, selector, thread=None), "drop --thread"))
        return thread, list(args.reply_to)
    if args.thread is not None:
        name = mail.THREAD_PREFIX + args.thread
        if name not in names:
            raise _refusal("Job " + args.job + " holds no thread " + name + ". Nothing was sent.",
                           _step("again", _again(args, selector, thread=None), "start a new thread on the Job"))
        others = {row["team"] for row in held.get(name, [])} - {args.to}
        if others:
            raise _refusal("thread " + args.thread + " is with " + ", ".join(sorted(others)) + ", not " + args.to
                           + ". Nothing was sent.", _step("to", _again(args, selector, to=sorted(others)[0]),
                                                          "write to " + sorted(others)[0]))
        return args.thread, []
    # Plan 2.2: with neither --reply-to nor --thread the thread is new, on this Job too.
    return derived(request_id, "thread"), []


def _captured_by(job, request_id):
    """Whether Job id `job` is the one `mail send` request `request_id` captures (`job create`'s rule): the same
    number under any Authority's prefix, so it still names that capture after a move."""
    from baton_v12.authority.identity import derived
    from tools import job_capture_command
    return type(job) is str and job.endswith(job_capture_command.work_number(derived(request_id, "capture")))


def _kept_envelope(kept, args, selector, authority, request_id, work_id, regarding, body, state, mailbox, message_id):
    """RULE 1 (copilot 2026-12-23): an interrupted send's identity is the envelope it kept (outgoing/ or sent/),
    not its request binding, which a move does not carry. A retry with no binding must reproduce that envelope's
    Job, thread, replies, receiver, subject, body, regarding and closing, each RESOLVED as a fresh send resolves it
    (`--job` omitted is "the Job this request captures", the thread a default derives). Any difference is refused
    naming the original values, before anything is bound or captured. Returns the kept envelope."""
    from baton_v12 import mail
    from baton_v12.authority.identity import derived
    try:
        earlier = mail.parse_envelope(kept, _team_name)
    except mail.MailRefusal as failure:
        raise _refusal("the copy of message " + message_id + " in " + str(state) + "/ of " + mailbox
                       + " is unreadable (" + str(failure) + "); it was left as it is, and nothing was bound. "
                       + _fresh(), _fresh_step(args, selector)) from None
    original_job = None if _captured_by(earlier["from"]["job"], request_id) else earlier["from"]["job"]
    differs = []
    if original_job != work_id:
        differs.append("--job (the original " + ("captured a new Job" if original_job is None else "names Job "
                       + original_job) + "; this command " + ("captures a new Job" if work_id is None else "names Job "
                       + work_id) + ")")
    if original_job == work_id:
        try:
            thread_id, in_reply_to = _conversation(authority, work_id, args, selector, request_id)
        except command_errors.CommandRefusal as refusal:
            differs.append("its conversation (the original thread " + earlier["thread_id"] + " answering "
                           + repr(earlier["in_reply_to"]) + "; this command is refused: " + str(refusal) + ")")
        else:
            for flag, was, now in (("--thread", earlier["thread_id"], thread_id),
                                   ("--reply-to", earlier["in_reply_to"], in_reply_to)):
                if was != now:
                    differs.append(flag + " (the original " + repr(was) + ", this command " + repr(now) + ")")
    for flag, was, now in (("--to", earlier["to"]["team"], args.to), ("--subject", earlier["subject"], args.subject),
                           ("--regarding", earlier["regarding"], [dict(one) for one in regarding]),
                           ("--closes", bool(earlier.get("closes")), bool(args.closes))):
        if was != now:
            differs.append(flag + " (the original " + repr(was) + ", this command " + repr(now) + ")")
    if earlier["body"] != body:
        differs.append("the body (the original is " + str(len(earlier["body"].encode("utf-8"))) + " bytes, kept in "
                       + os.path.join(mailbox, str(state), mail.message_file(earlier["message_id"])) + ")")
    if differs:
        original = dict(to=earlier["to"]["team"], subject=earlier["subject"], job=original_job,
                        # A default thread is named by omitting --thread (09N r3 EDGE: it may not exist yet).
                        thread=None if original_job is None or earlier["thread_id"] == derived(request_id, "thread")
                        else earlier["thread_id"],
                        reply_to=list(earlier["in_reply_to"]), closes=bool(earlier.get("closes")),
                        regarding=[one["team"] + "/" + one["job"] for one in earlier["regarding"]])
        if earlier["body"] != body:
            original.update(body=None, body_file="<file-with-the-original-body>")
        raise _refusal("request " + request_id + " already composed message " + earlier["message_id"] + " (kept in "
                       + str(state) + "/ of " + mailbox + "), and this command differs from it: " + "; ".join(differs)
                       + ". Nothing was bound, captured or recorded. Repeat it with the original values, or " + _fresh(),
                       _step("original", _again(args, selector, **original), "repeat the original message"),
                       _fresh_step(args, selector))
    return earlier


def _fresh():
    from tools import owner_request
    return owner_request.FRESH + "."


def _fresh_step(args, selector):
    return _step("again", _again(args, selector, request_id="<new-uuid>"), "send it under a fresh id")


def _other_bytes(args, selector, message_id, state, mailbox):
    return _refusal("the copy of message " + message_id + " in " + str(state) + "/ of " + mailbox + " holds other bytes "
                    "than this request composes; it was left as it is. " + _fresh(), _fresh_step(args, selector))


def _closed(args, selector, said):
    return _refusal("Job " + args.job + " is closed, and a closed Job never takes mail; send it as a new conversation. "
                    + said, _step("new", _again(args, selector, job=None, thread=None, reply_to=[],
                                                request_id="<new-uuid>"), "start a new conversation Job"))


def cmd_send(args, stream, clock):
    from uuid import UUID
    from baton_v12 import command_line, mail
    from baton_v12.authority.identity import derived
    from baton_v12.authority import Refusal
    from tools import instance, job_capture_command, owner_request
    selector = args.instance or instance.own_selector()
    request_id = args.request_id
    try:
        UUID(request_id)
    except ValueError:
        raise _refusal(command_line.operand("--request-id", request_id) + " is not a UUID (" + command_errors.REQUEST_ID_HELP + ")",
                       _step("again", _again(args, selector, request_id="<new-uuid>"), "send it under a fresh id")) from None
    body = _body(args, selector)
    def thread(value):
        if value is not None and not mail.is_uuid(value):
            raise mail.MailRefusal(command_line.operand("--thread", value) + " is not a thread id (a lowercase UUIDv4)")
    # Each operand's refusal carries the command with THAT operand left to fill, never the refused command as is.
    for check, value, blank in ((mail.check_subject, args.subject, dict(subject="<subject>")),
                                (mail.check_replies, args.reply_to, dict(reply_to=["<message>"])),
                                (thread, args.thread, dict(thread="<thread>"))):
        try:
            check(value)
        except mail.MailRefusal as failure:
            _relayed(mail.MailRefusal(str(failure) + ". Nothing was sent."),
                     _step("again", _again(args, selector, **blank), "send it once the operand is fixed"))
    regarding = _regarding(args.regarding, args, selector)
    if (args.thread is not None or args.reply_to) and args.job is None:
        raise _refusal("--thread and --reply-to continue a conversation, so they name the Job holding it with --job. "
                       "Nothing was sent.", _step("job", _again(args, selector, job="<job>"), "name the conversation Job"))
    selector_path, owner, opened = job_capture_command._open(selector)
    document = instance.read(selector_path)
    config = _configured(selector, document)
    target = _target(config, args.to, args, selector)
    mailbox = config["mailbox"]
    try:
        mail.check_mailbox(mailbox, mail.DIRECTORIES)
    except mail.MailRefusal as failure:
        _relayed(failure, _setup_exit(selector, "repair this team's mailbox"))
    message_id = derived(request_id, "mail")
    with opened as authority:
        work_id = authority.resolve_work(args.job) if args.job is not None else None
        arguments = dict(to=args.to, subject=args.subject, body_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
                         reply_to=list(args.reply_to), thread=args.thread, job=work_id,
                         regarding=[one["team"] + "/" + one["job"] for one in regarding], closes=bool(args.closes))
        request = dict(request_id=request_id, verb=VERB, flags=FLAGS, arguments=arguments)
        binding = owner_request.matched(authority, owner, **request)
        sender_job = work_id or job_capture_command._work_of(authority, derived(request_id, "capture"))

        def composed(created_at, thread_id, in_reply_to):
            return mail.envelope(message_id=message_id, thread_id=thread_id, in_reply_to=in_reply_to,
                                 sender=config["team"], sender_job=sender_job, receiver=args.to, subject=args.subject,
                                 regarding=regarding, closes=args.closes, created_at=created_at, body=body,
                                 team_name=_team_name)
        name = None
        captured = work_id is None
        state, kept = mail.held(mailbox, message_id)
        earlier = None
        if binding is None and kept is not None:
            # RULE 1: A MOVE KEEPS THE MESSAGE, NOT THE BINDING. The kept envelope is this request's identity: every
            # operand is compared with it before anything is bound or captured, and its composed facts (time,
            # thread, replies, the capturing Job's id) are reused.
            earlier = _kept_envelope(kept, args, selector, authority, request_id, work_id, regarding, body, state,
                                     mailbox, message_id)
            if captured:
                sender_job = earlier["from"]["job"]
        if binding is None:
            # THE COMPLETE INTENT IS BOUND FIRST (review r1 #9): the request id is bound to every operand of this
            # command with what it composed (time, thread, replies) before any file or post, so a rerun with any
            # other operand is refused by the one request rule and never publishes an earlier answer.
            if work_id is not None and authority.project_work(work_id)["status"] == "closed":
                raise _closed(args, selector, "Nothing was sent.")
            if earlier is not None:
                if mail.canonical(composed(earlier["created_at"], earlier["thread_id"], earlier["in_reply_to"])) != kept:
                    raise _other_bytes(args, selector, message_id, state, mailbox)
                thread_id, in_reply_to, created_at = earlier["thread_id"], earlier["in_reply_to"], earlier["created_at"]
            else:
                thread_id, in_reply_to = _conversation(authority, work_id, args, selector, request_id)
                created_at = clock()
            # The sender Job id is bound too (09N r3 #9): after a move it is the kept envelope's, so every later exact
            # retry composes the same bytes rather than recomputing it from this Authority's prefix.
            attached = dict(created_at=created_at, thread_id=thread_id, in_reply_to=in_reply_to, sender_job=sender_job)
            if captured:
                # Review r2 EDGE 3: the project the new Job is captured in is bound with the intent, so a retry after
                # `mail setup --project` changed captures it where the first run chose, never in another project.
                attached["project"], attached["source"] = job_capture_command.select_project(authority, owner,
                                                                                              config["project"])
            binding, _, _ = owner_request.bound(authority, owner, **request, attached=attached)
        facts = binding.get("attached") or {}
        sender_job = facts.get("sender_job") or sender_job
        message = composed(facts["created_at"], facts["thread_id"], facts["in_reply_to"])
        payload = mail.canonical(message)
        name = mail.thread_name(message["thread_id"])
        if kept is not None and kept != payload:
            raise _other_bytes(args, selector, message_id, state, mailbox)
        # 1. PERSIST before the post and the publication: a rerun or the manager republishes exactly these bytes.
        if state != mail.SENT:
            try:
                mail.persist_outgoing(mailbox, message_id, payload)
            except (mail.MailRefusal, OSError) as failure:
                # Review r2 EDGE 2: the request id is bound by now. Review r3 EDGE (092 M2): what was recorded is read
                # from the records, so a retry of a message an earlier run recorded never says "nothing was recorded".
                found = mail.recorded(authority, message["thread_id"], message_id, "out")
                done = ("it is recorded on Job " + (authority.work_display_id(found[0]) or found[0]) + " (" + found[0]
                        + ", thread " + name + "), and its publication is not confirmed") if found else (
                        "nothing was recorded or published")
                _relayed(mail.MailRefusal(str(failure) + ". Request " + request_id + " is bound to this message; "
                                          + done + "; rerun this same command (the same request id) once that is "
                                          "repaired"),
                         _step("again", _again(args, selector), "send it again once that is repaired"))
        # 2. RECORD the `out` post on the conversation Job in ONE Authority transaction (capture, thread, post), in
        # which a named Job is proved still open (review r1 EDGE: an interrupted send never posts after its close).
        # A message already recorded (by an earlier run, or exported with its Job and loaded here) is found by its
        # record and never recorded twice (092 M2).
        found = mail.recorded(authority, message["thread_id"], message_id, "out")
        if found is not None and found[1] != mail.post_text(message, "out"):
            raise _refusal("message " + message_id + " is recorded on Job " + found[0] + " with other content than this "
                           "request composes. " + owner_request.FRESH + ".",
                           _step("again", _again(args, selector, request_id="<new-uuid>"), "send it under a fresh id"))

        def act():
            job = work_id
            if job is None:
                job = authority.capture_work(owner, project_uuid=facts["project"], source=facts["source"], display_name=args.subject,
                                             objective=mail.objective(message), labels=mail.LABELS,
                                             operation_id=derived(request_id, "capture"))["work_id"]
            elif authority.project_work(job)["status"] == "closed":
                raise Refusal("Job " + job + " is closed")
            if name not in {one["thread"] for one in authority.work_discussion(job)["threads"]}:
                authority.open_work_thread(owner, work=job, thread=name, operation_id=derived(request_id, "thread"))
            return authority.post_work_discussion(owner, work=job, thread=name, body=mail.post_text(message, "out"),
                                                  operation_id=derived(request_id, "post"))
        recorded_on = None
        try:
            if found is None:
                _, _, recorded_on = owner_request.bound(authority, owner, request_id=derived(request_id, "record"), verb=RECORD_VERB,
                                    flags=RECORD_FLAGS, arguments=dict(message_id=message_id, job=work_id, thread=name),
                                    act=act)
        except Refusal:
            if work_id is None or authority.project_work(work_id)["status"] != "closed":
                raise
            mail.discard_outgoing(mailbox, message_id)
            raise _closed(args, selector, "It closed before this message was recorded: nothing was recorded or "
                                          "published, and this team's copy was removed from outgoing/.") from None
        # Review 09N r1 EDGE: the Job actually holding the post (a capture on another Authority after a move has its
        # own id, whatever the kept envelope names).
        job = found[0] if found is not None else (recorded_on or {}).get("work_id") or sender_job
        shown_job = authority.work_display_id(job) or job
    again = _step("again", _again(args, selector), "rerun it: the same request id publishes the same bytes")
    # 3. PUBLISH ONCE into the receiver's new/, then move this team's copy to sent/.
    if state == mail.SENT:
        published = False
    else:
        try:
            published = mail.publish(target["mailbox"], message_id, payload)
            mail.settle_sent(mailbox, message_id)
        except (mail.MailRefusal, OSError) as failure:
            raise _refusal("message " + message_id + " is recorded on Job " + shown_job + " (" + job + ", thread " + name
                           + ") and kept in " + os.path.join(mailbox, mail.OUTGOING) + ": publication not confirmed ("
                           + str(failure) + "). Rerun this command; the same request id publishes the same bytes.",
                           again) from None
    print(("sent" if published else "already sent") + " message " + message_id + " to " + args.to + " in thread "
          + message["thread_id"] + ", recorded on " + ("new parked Job " if captured else "Job ") + shown_job + " ("
          + job + ")" + (" labelled mail, later" if captured else ""), file=stream)
    print("Replies come back to Job " + shown_job + " in its thread " + name + ".", file=stream)
    return 0


# -- receive ----------------------------------------------------------------------------------------------------


def cmd_receive(args, stream, clock):
    """`mail receive`: the serving manager's intake run by hand (with the stack stopped, or beside it: one mailbox lock
    serialises the two). Each message is said with where it was recorded; one left in new/ says why."""
    from tools import instance, mail_intake
    selector = args.instance or instance.own_selector()
    results = mail_intake.run(selector, clock=clock, outgoing_age=0)
    kept = 0
    for kind, message_id, state, said in results:
        kept += state in ("kept",)
        print(("message " if kind != "registry" else "team ") + message_id + "  " + state + "  " + said, file=stream)
    if not results:
        print("no message waits for team " + _configured(selector, instance.read(instance.selector_path(selector)))["team"],
              file=stream)
    if kept:
        raise _refusal(str(kept) + " item(s) were left where they are, each with its reason above; repair that and "
                       "receive again. Everything else was recorded.",
                       _step("again", ["mail", "receive", "--instance", _shown(selector)], "receive again"))
    return 0


# -- list and show ----------------------------------------------------------------------------------------------


def _messages(mailbox):
    from baton_v12 import mail
    held = []
    for directory in (mail.OUTGOING, mail.SENT):
        for message_id in mail.entries(mailbox, directory):
            held.append((directory, message_id))
    return held


def cmd_list(args, stream, clock):
    from baton_v12 import mail
    from tools import instance
    selector = args.instance or instance.own_selector()
    document = instance.read(instance.selector_path(selector))
    config = _configured(selector, document)
    print("team " + config["team"] + "  mailbox " + config["mailbox"], file=stream)
    print("Registered teams (" + config["registry"] + "):", file=stream)
    for name, entry in teams(config).items():
        print("  " + name + "  mailbox " + entry["mailbox"] + "  instance " + entry["instance"] + "  seen "
              + entry["seen_at"] + "  reads " + ",".join(entry["reads"]), file=stream)
    print("Messages sent:", file=stream)
    try:
        rows = _messages(config["mailbox"])
    except mail.MailRefusal as failure:
        _relayed(failure, _setup_exit(selector, "repair this team's mailbox"))
    for directory, message_id in rows:
        payload = mail.read_file(os.path.join(config["mailbox"], directory, mail.message_file(message_id)),
                                 mail.MAX_ENVELOPE_BYTES)
        try:
            one = mail.parse_envelope(payload or b"", _team_name)
            said = "to " + one["to"]["team"] + "  thread " + one["thread_id"] + "  " + one["subject"]
        except mail.MailRefusal as failure:
            said = "unreadable: " + str(failure)
        print("  " + message_id + "  " + mail.SENDER_STATE[directory] + "  " + said, file=stream)
    if not rows:
        print("  none", file=stream)
    return 0


def cmd_show(args, stream, clock):
    from baton_v12 import mail
    from tools import instance
    selector = args.instance or instance.own_selector()
    document = instance.read(instance.selector_path(selector))
    if (args.message is None) == (args.job is None):
        raise _refusal("show names one message (MSG) or one Job (--job J), not " + ("both" if args.job else "neither") + ".",
                       _step("list", ["mail", "list", "--instance", _shown(selector)], "list the messages sent"),
                       _step("job", ["mail", "show", "--instance", _shown(selector), "--job", "<job>"], "show a Job's conversation"))
    if args.job is not None:
        return _show_job(args, selector, stream)
    config = _configured(selector, document)
    if not mail.is_uuid(args.message):
        raise _refusal(repr(args.message) + " is not a message id (a lowercase UUIDv4); list them.",
                       _step("list", ["mail", "list", "--instance", _shown(selector)], "list the messages"))
    directory, payload = mail.held(config["mailbox"], args.message)
    if payload is None:
        raise _refusal("this team sent no message " + args.message + "; list them.",
                       _step("list", ["mail", "list", "--instance", _shown(selector)], "list the messages"))
    return command_errors.say({"message_id": args.message, "state": mail.SENDER_STATE[directory],
                               "file": os.path.join(config["mailbox"], directory, mail.message_file(args.message)),
                               "envelope": mail.parse_envelope(payload, _team_name)}, stream=stream, ensure_ascii=False)


def _show_job(args, selector, stream):
    """092 M4: `mail show --job J`: the Job's whole mail conversation (`mail.threads` over its discussion, the
    Authority's own read-only reader), each message whole with its record. A read: nothing is changed."""
    from baton_v12 import mail
    from baton_v12.authority import Refusal
    from tools import instance, job_command
    opened, _ = job_command._opened(["--instance", instance.selector_path(selector)])
    with opened as authority:
        try:
            work_id = authority.resolve_work(args.job)
        except Refusal as failure:
            raise _refusal(str(failure) + ".", _step("job", ["mail", "show", "--instance", _shown(selector), "--job", "<job>"],
                                                     "name the conversation Job")) from None
        held = mail.threads(authority.work_discussion(work_id), owed=mail.owes(authority.project_work(work_id)))
        shown = authority.work_display_id(work_id) or work_id
    return command_errors.say({"job": shown, "work_id": work_id, "threads": held}, stream=stream, ensure_ascii=False)


# -- settle (092 M3) ------------------------------------------------------------------------------------------


def _settle_words(args, selector, **changed):
    from baton_v12.job_manager import mail_delivery
    given = dict(message=args.message, job=args.job, reason=args.reason, request_id=args.request_id)
    given.update(changed)
    return mail_delivery.settle_words(given["message"], given["job"], _shown(selector), reason=given["reason"],
                                      request=given["request_id"])


def cmd_settle(args, stream, clock):
    """`mail settle MSG --job J --reason TEXT` (plan 3.3): the owner's statement that a received message needs no
    worker, recorded as a post in the message's own `mail-<thread>` thread (`mail.settle_text`) and as that one
    message's settlement in the Job store for every Run of the Job (`mail_delivery.settle`), where the hold before
    INTEGRATE reads it (`mail_delivery.unhandled`). Nothing else is published or settled. One request id,
    one complete request; a rerun replays."""
    from uuid import UUID
    from baton_v12 import command_line, mail
    from baton_v12.authority import Refusal
    from baton_v12.authority.identity import derived
    from baton_v12.job_manager import JobStore, mail_delivery
    from baton_v12.records import read_rows
    from tools import instance, job_capture_command, owner_request
    from tools.job_manager import _utc_clock
    selector = args.instance or instance.own_selector()
    try:
        UUID(args.request_id)
    except ValueError:
        raise _refusal(command_line.operand("--request-id", args.request_id) + " is not a UUID ("
                       + command_errors.REQUEST_ID_HELP + ")",
                       _step("again", _settle_words(args, selector, request_id="<new-uuid>"), "settle it under a fresh id")) from None
    if not mail.is_uuid(args.message):
        raise _refusal(repr(args.message) + " is not a message id (a lowercase UUIDv4). Nothing was settled.",
                       _step("show", ["job", "status", args.job, "--instance", _shown(selector)], "see the Job's mail"))
    selector_path, owner, opened = job_capture_command._open(selector)
    document = instance.read(selector_path)
    with opened as authority:
        try:
            work_id = authority.resolve_work(args.job)
        except Refusal as failure:
            raise _refusal(str(failure) + ". Nothing was settled.",
                           _step("again", _settle_words(args, selector, job="<job>"), "name the conversation Job")) from None
        rows = mail.records(authority.work_discussion(work_id))
        thread = next((name for name, held in rows.items() for row in held
                       if row["message_id"] == args.message and row["dir"] == "in"), None)
        if thread is None:
            raise _refusal("Job " + args.job + " holds no received message " + args.message + "; settle names a message "
                           "another team sent to it. Nothing was settled.",
                           _step("show", ["job", "status", args.job, "--instance", _shown(selector)], "see the Job"))
        try:
            text = mail.settle_text(thread[len(mail.THREAD_PREFIX):], args.message, args.reason)
        except mail.MailRefusal as failure:
            _relayed(mail.MailRefusal(str(failure) + ". Nothing was settled."),
                     _step("again", _settle_words(args, selector, reason="<reason>"), "settle it with a shorter reason"))
        request = dict(request_id=args.request_id, verb=SETTLE_VERB, flags=SETTLE_FLAGS,
                       arguments=dict(message=args.message, job=work_id, reason=args.reason))
        if owner_request.matched(authority, owner, **request) is None:
            owner_request.bound(authority, owner, **request, act=lambda: authority.post_work_discussion(
                owner, work=work_id, thread=thread, body=text, operation_id=derived(args.request_id, "settle")))
        # THIS MESSAGE ALONE, settled for every Run of the Job (idempotent by Run and message).
        with JobStore.open(document["job_store"], authority_uuid=document["authority_uuid"], incarnation="mail-settle",
                           clock=_utc_clock()) as store:
            runs = [row["job_id"] for row in read_rows(store._connection, "stages", columns=("job_id",),
                                                       equal=(("work_id", work_id),), distinct=True).fetchall()]
            for run in runs:
                mail_delivery.settle(store, run, args.message, args.reason)
        shown = authority.work_display_id(work_id) or work_id
    print("settled message " + args.message + " on Job " + shown + " (" + work_id + "), recorded in its thread " + thread
          + "; it no longer holds " + (("Run " + ", ".join(runs)) if runs else "any Run") + ".", file=stream)
    return 0


def main(argv=None, *, stream=None, clock=None):
    stream = stream or sys.stdout
    args = parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    return {"setup": cmd_setup, "send": cmd_send, "receive": cmd_receive, "list": cmd_list, "show": cmd_show,
            "settle": cmd_settle}[args.verb](
        args, stream, clock or _clock())


if __name__ == "__main__":
    sys.exit(command_errors.run(main, sys.argv[1:]))
