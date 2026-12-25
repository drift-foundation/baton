"""092 M1: `mail setup|send|list|show` and the manager's serve-start registration.

One really installed fixture instance (`test_connected_creation`), its real Authority and owner authentication. The
receiving team is a registry entry and a mailbox under this case's own root: no second instance, no live mail between
instances, no provider, engine or Docker. HOME and XDG_CONFIG_HOME are this case's own temporary directories, so the
default registry and mailboxes are too.
"""
import contextlib
import gc
import io
import json
import os
import stat
import sys
import types
import unittest
import warnings
from pathlib import Path
from unittest import mock
from uuid import uuid4

from baton_v12 import mail
from baton_v12.authority import Authority
from baton_v12.authority.identity import derived
from tools import instance, mail_command, stack_command
from tests.tools import test_connected_creation


def run_mail(selector, *argv, at="2026-12-23T10:00:00.000Z"):
    """One `mail` command on the instance SELECTOR, as the installed dispatcher runs it, at AT (an instant or a clock);
    its output. A non-zero exit fails the case."""
    out = io.StringIO()
    code = mail_command.main([argv[0], "--instance", selector, *argv[1:]], stream=out,
                             clock=at if callable(at) else (lambda: at))
    if code != 0:
        raise AssertionError("mail " + " ".join(argv) + " exited " + str(code) + "\n" + out.getvalue())
    return out.getvalue()


def clock(*instants):
    held = list(instants)
    return lambda: held.pop(0) if len(held) > 1 else held[0]


class MailCase(test_connected_creation.ConnectedCreationCase):
    def setUp(self):
        super().setUp()
        self.home = os.path.realpath(os.path.join(self.root, "home"))
        os.makedirs(os.path.join(self.home, "xdg"), mode=0o700)
        environ = mock.patch.dict(os.environ, {"HOME": self.home, "XDG_CONFIG_HOME": os.path.join(self.home, "xdg")})
        environ.start()
        self.addCleanup(environ.stop)
        self.installed(jobs=[], line_declared_base="a" * 40, canonical_target_id="target-1")
        self.selector = instance.layout(self.state)["instance"]
        self.config_root = os.path.join(self.home, "xdg", "baton")

    def run_mail(self, *argv, at="2026-12-23T10:00:00.000Z"):
        return run_mail(self.selector, *argv, at=at)

    def refused(self, *argv, at="2026-12-23T10:00:00.000Z"):
        with self.assertRaises(Exception) as raised:
            self.run_mail(*argv, at=at)
        return raised.exception

    def set_up(self, team="ours"):
        return self.run_mail("setup", "--team", team, "--project", self.creation_project)

    def other_team(self, team="other"):
        """A registered receiving team: its private mailbox and its registry entry, as its own `mail setup` writes."""
        box = mail.make_mailbox(os.path.join(self.config_root, "mail", "mailboxes", team))
        mail.make_private(os.path.join(self.config_root, "mail", "registry"))
        mail.write_document(os.path.join(self.config_root, "mail", "registry", team + ".json"),
                            mail.registry_entry(team=team, mailbox=box, instance="/elsewhere/" + team + "/instance.json",
                                                seen_at="2026-12-23T09:00:00.000Z", team_name=mail_command._team_name))
        return box

    @staticmethod
    def stopped_before_recording():
        """The send stops after binding its intent and persisting outgoing/, before its recording transaction."""
        from tools import owner_request
        bound = owner_request.bound

        def stopped(*args, **kwargs):
            if kwargs.get("act") is not None:
                raise OSError("stopped")
            return bound(*args, **kwargs)
        return mock.patch.object(owner_request, "bound", stopped)

    def mine(self):
        return os.path.join(self.config_root, "mail", "mailboxes", "ours")

    def send(self, *argv, request=None, at="2026-12-23T10:00:00.000Z"):
        request = request or str(uuid4())
        return request, self.run_mail("send", "--to", "other", "--subject", "Export format", *argv,
                                      "--request-id", request, at=at)

    def discussion(self, work):
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            return authority.work_discussion(work), authority.work_capture(work), authority.project_work(work)

    @staticmethod
    def file(*parts):
        return mail.read_file(os.path.join(*parts), mail.MAX_ENVELOPE_BYTES)


class Setup(MailCase):
    def test_setup_writes_the_configuration_the_registry_entry_and_a_private_mailbox(self):
        said = self.set_up()
        self.assertIn("mail is set up for team ours (configured)", said)
        config = json.loads(Path(self.state, "config", "mail.json").read_bytes())
        self.assertEqual(config, {"schema": "baton.mail-config/1", "team": "ours", "project": self.creation_project,
                                  "mailbox": self.mine(), "registry": os.path.join(self.config_root, "mail", "registry")})
        self.assertEqual(stat.S_IMODE(os.stat(Path(self.state, "config", "mail.json")).st_mode), 0o600)
        for name in ("",) + mail.DIRECTORIES:
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.mine(), name)).st_mode), 0o700, name)
        entry = json.loads(Path(config["registry"], "ours.json").read_bytes())
        self.assertEqual(entry, {"schema": "baton.mail-registry/1", "team": "ours", "mailbox": self.mine(),
                                 "reads": ["baton.mail/1"], "instance": self.selector,
                                 "seen_at": "2026-12-23T10:00:00.000Z"})
        self.assertIn("mail is set up for team ours (unchanged)", self.set_up())

    def test_setup_names_the_team_once_and_keeps_one_mailbox_per_team(self):
        refusal = self.refused("setup", "--project", self.creation_project)
        self.assertIn("installed without a team name", str(refusal))
        self.assertIn("--team", refusal.exits[0]["command"])
        self.assertEqual(refusal.exits[0]["fill"], ["<team>"])
        self.assertFalse(Path(self.state, "config", "mail.json").exists())
        elsewhere = self.other_team("ours")
        refusal = self.refused("setup", "--team", "ours", "--project", self.creation_project, "--mailbox",
                               os.path.join(self.root, "another-box"))
        self.assertIn("team ours is registered with the mailbox " + elsewhere, str(refusal))
        self.assertEqual(refusal.exits[0]["command"][-2:], ["--mailbox", elsewhere])
        self.assertFalse(Path(self.state, "config", "mail.json").exists())
        self.assertIn("(configured)", self.run_mail("setup", "--team", "ours", "--project", self.creation_project,
                                                    "--mailbox", elsewhere))

    def test_an_instance_that_does_not_own_its_team_sets_up_nothing(self):
        """Review r2 EDGE 1: a retired instance (or one awaiting its load) is refused before any directory or file."""
        with mock.patch.object(instance, "team_notice", lambda document: "retired: the team name ours names X"):
            refusal = self.refused("setup", "--team", "ours", "--project", self.creation_project)
        self.assertIn("does not own team", str(refusal))
        self.assertEqual(refusal.exits[0]["command"][-3:], ["setup", "--instance", mail_command.owning_instance(
            instance.read(self.selector))])
        self.assertFalse(Path(self.state, "config", "mail.json").exists())
        self.assertFalse(os.path.exists(os.path.join(self.config_root, "mail")))

    def test_the_registry_names_the_team_link_of_an_instance_installed_with_a_team(self):
        self.assertEqual(mail_command.owning_instance({"destination": "/i/projects/baton-1/instance", "team": "baton"}),
                         "/i/projects/baton/instance/instance.json")
        self.assertEqual(mail_command.owning_instance({"destination": "/i/projects/baton-1/instance"}),
                         "/i/projects/baton-1/instance/instance.json")

    def test_mail_is_dispatched_by_the_installed_command(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(stack_command.cli(["mail", "--help"]), 0)
        for verb in mail_command.VERBS:
            self.assertIn(verb, out.getvalue())
        out, err = io.StringIO(), io.StringIO()
        # A refused `mail send`/`mail setup` leaks the Authority it opened (`mail_command.py` cmd_send, cmd_setup:
        # reported in 0AA r2). Its ResourceWarning, or an earlier case's collected meanwhile, is captured apart, so
        # stderr is the refusal alone and starts with it.
        gc.collect()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = stack_command.cli(["mail", "send", "--instance", self.selector, "--to", "other", "--subject",
                                          "S", "--body", "b", "--request-id", str(uuid4())])
                gc.collect()
        self.assertEqual([one.category for one in caught if one.category is not ResourceWarning], [])
        self.assertEqual(code, 2, err.getvalue())
        self.assertTrue(err.getvalue().startswith("refused: mail is not set up for this instance"), err.getvalue())
        self.assertIn("mail setup --instance " + self.selector, err.getvalue())


class Send(MailCase):
    def setUp(self):
        super().setUp()
        self.set_up()
        self.box = self.other_team()

    def test_a_send_without_a_job_captures_a_parked_mail_later_job_and_publishes_once(self):
        request, said = self.send("--body", "Which version reads the export?")
        message_id = derived(request, "mail")
        published = self.file(self.box, "new", message_id + ".json")
        self.assertEqual(published, self.file(self.mine(), "sent", message_id + ".json"), "the same bytes")
        self.assertEqual(mail.entries(self.mine(), "outgoing"), [])
        envelope = mail.parse_envelope(published, mail_command._team_name)
        work = envelope["from"]["job"]
        self.assertEqual((envelope["from"]["team"], envelope["to"], envelope["thread_id"], envelope["in_reply_to"]),
                         ("ours", {"team": "other"}, derived(request, "thread"), []))
        held, capture, row = self.discussion(work)
        self.assertEqual((capture["display_name"], capture["labels"], row["phase"]), ("Export format", ["later", "mail"],
                                                                                     "parked"))
        self.assertEqual(capture["objective"], "Subject: Export format\nFrom ours to other\n\nWhich version reads the export?")
        name = "mail-" + envelope["thread_id"]
        self.assertEqual([one["thread"] for one in held["threads"]], [name])
        self.assertEqual(len(held["posts"]), 1)
        record = mail.post_record(name, held["posts"][0]["body"])
        self.assertEqual((record["dir"], record["team"], record["message_id"]), ("out", "other", message_id))
        self.assertIn("sent message " + message_id + " to other", said)
        self.assertIn("new parked Job", said)
        # THE SAME REQUEST AGAIN replays: nothing is captured, posted or published twice.
        _, again = self.send("--body", "Which version reads the export?", request=request)
        self.assertIn("already sent message " + message_id, again)
        self.assertEqual(len(self.discussion(work)[0]["posts"]), 1)
        self.assertEqual(os.listdir(os.path.join(self.box, "new")), [message_id + ".json"])

    def test_a_send_with_its_job_continues_that_jobs_thread_and_answers_its_messages(self):
        first, _ = self.send("--body", "Question one")
        work = mail.parse_envelope(self.file(self.box, "new", derived(first, "mail") + ".json"),
                                   mail_command._team_name)["from"]["job"]
        second, said = self.send("--body", "Question two", "--job", work, "--reply-to", derived(first, "mail"))
        envelope = mail.parse_envelope(self.file(self.box, "new", derived(second, "mail") + ".json"),
                                       mail_command._team_name)
        self.assertEqual((envelope["thread_id"], envelope["in_reply_to"], envelope["from"]["job"]),
                         (derived(first, "thread"), [derived(first, "mail")], work))
        self.assertIn("recorded on Job", said)
        held = self.discussion(work)[0]
        self.assertEqual(len(held["threads"]), 1)
        self.assertEqual([mail.post_record(one["thread"], one["body"])["message_id"] for one in held["posts"]],
                         [derived(first, "mail"), derived(second, "mail")])
        unknown = str(uuid4())
        refusal = self.refused("send", "--to", "other", "--subject", "S", "--body", "b", "--job", work, "--reply-to",
                               unknown, "--request-id", str(uuid4()))
        self.assertIn("holds no message " + unknown, str(refusal))
        refusal = self.refused("send", "--to", "other", "--subject", "S", "--body", "b", "--thread", str(uuid4()),
                               "--request-id", str(uuid4()))
        self.assertIn("name the Job holding it with --job", str(refusal))
        self.assertEqual(refusal.exits[0]["fill"], ["<job>"])
        # Plan 2.2 (review r1 EDGE): with neither --reply-to nor --thread the message starts a new thread on the Job.
        third, _ = self.send("--body", "A new topic", "--job", work)
        self.assertEqual(sorted(one["thread"] for one in self.discussion(work)[0]["threads"]),
                         sorted(["mail-" + derived(first, "thread"), "mail-" + derived(third, "thread")]))

    def test_an_interrupted_send_republishes_identical_bytes(self):
        # (a) Stopped after persisting, before recording: the rerun, an hour later, sends the persisted message.
        request = str(uuid4())
        message_id = derived(request, "mail")
        with self.stopped_before_recording():
            with self.assertRaises(OSError):
                self.send("--body", "Persisted first", request=request, at="2026-12-23T10:00:00.000Z")
        kept = self.file(self.mine(), "outgoing", message_id + ".json")
        self.assertIsNotNone(kept)
        self.assertEqual(os.listdir(os.path.join(self.box, "new")), [])
        # Review r2 EDGE 3: the rerun captures in the project bound with the intent; it selects none again.
        from tools import job_capture_command
        with mock.patch.object(job_capture_command, "select_project", side_effect=AssertionError("reselected")):
            self.send("--body", "Persisted first", request=request, at="2026-12-23T11:00:00.000Z")
        self.assertEqual(self.file(self.box, "new", message_id + ".json"), kept)
        self.assertEqual(mail.parse_envelope(kept, mail_command._team_name)["created_at"], "2026-12-23T10:00:00.000Z")
        work = mail.parse_envelope(kept, mail_command._team_name)["from"]["job"]
        self.assertEqual(len(self.discussion(work)[0]["posts"]), 1)
        # (b) Stopped after recording, before publication: "publication not confirmed", and the rerun publishes the
        # recorded bytes.
        request = str(uuid4())
        message_id = derived(request, "mail")
        with mock.patch.object(mail, "publish", side_effect=OSError(28, "No space left on device")):
            refusal = self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Recorded first",
                                   "--job", work, "--request-id", request, at="2026-12-23T12:00:00.000Z")
        self.assertIn("publication not confirmed", str(refusal))
        self.assertIn("is recorded on Job", str(refusal))
        self.assertEqual(refusal.exits[0]["command"][-1], request)
        kept = self.file(self.mine(), "outgoing", message_id + ".json")
        # Review r3 EDGE (092 M2): a retry failing to persist says what is recorded, read from the Job's posts.
        with mock.patch.object(mail, "persist_outgoing", side_effect=OSError(5, "Input/output error")):
            refusal = self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Recorded first",
                                   "--job", work, "--request-id", request, at="2026-12-23T12:30:00.000Z")
        self.assertIn("is bound to this message; it is recorded on Job", str(refusal))
        self.assertIn("its publication is not confirmed", str(refusal))
        listed = self.run_mail("list")
        self.assertIn(message_id + "  publication not confirmed  to other", listed)
        shown = json.loads(self.run_mail("show", message_id))
        self.assertEqual((shown["state"], shown["envelope"]["body"]), ("publication not confirmed", "Recorded first"))
        self.send("--body", "Recorded first", "--job", work, request=request, at="2026-12-23T13:00:00.000Z")
        self.assertEqual(self.file(self.box, "new", message_id + ".json"), kept)
        self.assertEqual(len(self.discussion(work)[0]["posts"]), 2)
        self.assertIn(message_id + "  sent  to other", self.run_mail("list"))

    def test_a_retry_is_the_complete_original_request(self):
        """Review r1 #9: an interrupted answer retried without its --reply-to is refused by the request rule; it never
        publishes the earlier answer under changed arguments."""
        first, _ = self.send("--body", "Question")
        work = mail.parse_envelope(self.file(self.box, "new", derived(first, "mail") + ".json"),
                                   mail_command._team_name)["from"]["job"]
        request = str(uuid4())
        with mock.patch.object(mail, "persist_outgoing", side_effect=OSError(5, "Input/output error")):
            refusal = self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Answer", "--job",
                                   work, "--reply-to", derived(first, "mail"), "--request-id", request)
        # Review r2 EDGE 2: the request is bound by now, and the refusal says so.
        self.assertIn("Request " + request + " is bound to this message; nothing was recorded or published",
                      str(refusal))
        refusal = self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Answer", "--job", work,
                               "--request-id", request)
        self.assertIn("with other arguments: --reply-to", str(refusal))
        self.assertEqual(os.listdir(os.path.join(self.box, "new")), [derived(first, "mail") + ".json"])
        self.send("--body", "Answer", "--job", work, "--reply-to", derived(first, "mail"), request=request)
        self.assertEqual(mail.parse_envelope(self.file(self.box, "new", derived(request, "mail") + ".json"),
                                             mail_command._team_name)["in_reply_to"], [derived(first, "mail")])

    def test_a_job_closed_before_the_post_takes_nothing(self):
        """Review r1 EDGE: the recording transaction proves the named Job still open."""
        first, _ = self.send("--body", "Question")
        work = mail.parse_envelope(self.file(self.box, "new", derived(first, "mail") + ".json"),
                                   mail_command._team_name)["from"]["job"]
        request = str(uuid4())
        with self.stopped_before_recording():
            self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Late", "--job", work,
                         "--request-id", request)
        self.assertEqual(mail.entries(self.mine(), "outgoing"), [derived(request, "mail")])
        row = Authority.project_work
        with mock.patch.object(Authority, "project_work", lambda self, w: dict(row(self, w), status="closed")):
            refusal = self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Late", "--job",
                                   work, "--request-id", request)
        self.assertIn("closed before this message was recorded", str(refusal))
        self.assertEqual(refusal.exits[0]["fill"], ["<new-uuid>"])
        self.assertEqual(mail.entries(self.mine(), "outgoing"), [])
        self.assertEqual(len(self.discussion(work)[0]["posts"]), 1)
        self.assertEqual(os.listdir(os.path.join(self.box, "new")), [derived(first, "mail") + ".json"])

    def test_an_instance_that_does_not_own_its_team_uses_no_mail(self):
        """Review r1 EDGE: a retired instance (or one awaiting its load) neither reads nor writes the team's mail."""
        with mock.patch.object(instance, "team_notice", lambda document: "retired: the team name ours names X"):
            for argv in (("list",), ("send", "--to", "other", "--subject", "S", "--body", "b", "--request-id",
                                     str(uuid4()))):
                with self.subTest(argv=argv[0]):
                    refusal = self.refused(*argv)
                    self.assertIn("does not own team", str(refusal))
                    self.assertEqual(refusal.exits[0]["command"][-1], mail_command.owning_instance(
                        instance.read(self.selector)))
        self.assertEqual(mail.entries(self.mine(), "outgoing"), [])

    def test_an_already_published_message_moves_to_sent(self):
        request = str(uuid4())
        message_id = derived(request, "mail")
        with mock.patch.object(mail, "settle_sent", side_effect=OSError(5, "Input/output error")):
            self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Once", "--request-id", request)
        published = os.path.join(self.box, "new", message_id + ".json")
        before = os.stat(published)
        self.assertEqual(mail.entries(self.mine(), "outgoing"), [message_id])
        _, said = self.send("--body", "Once", request=request)
        self.assertIn("already sent message " + message_id, said)
        self.assertEqual(os.stat(published).st_ino, before.st_ino, "the receiver's file is never replaced")
        self.assertEqual((mail.entries(self.mine(), "outgoing"), mail.entries(self.mine(), "sent")), ([], [message_id]))

    def test_one_request_id_names_one_message(self):
        request, _ = self.send("--body", "First")
        refusal = self.refused("send", "--to", "other", "--subject", "Another subject", "--body", "First",
                               "--request-id", request)
        self.assertIn("is already bound to `mail send` with other arguments: --subject", str(refusal))
        refusal = self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Other text",
                               "--request-id", request)
        self.assertIn("--body-file/--body", str(refusal))
        self.assertEqual(len(os.listdir(os.path.join(self.box, "new"))), 1)

    def test_refusals_before_anything_is_written_name_their_fix(self):
        refusal = self.refused("send", "--to", "nobody", "--subject", "S", "--body", "b", "--request-id", str(uuid4()))
        self.assertIn("no team 'nobody' is registered", str(refusal))
        self.assertIn("registered: other, ours", str(refusal))
        self.assertEqual([one["command"][one["command"].index("--to") + 1] for one in refusal.exits[:2]],
                         ["other", "ours"])
        refusal = self.refused("send", "--to", "other", "--subject", "S", "--body", "x" * 14801,
                               "--request-id", str(uuid4()))
        self.assertIn("the body is 14801 bytes of UTF-8 and a message carries at most 14800: send it as several "
                      "messages in the same thread", str(refusal), "the one body limit of mail.check_body (review r2 K)")
        self.assertEqual(refusal.exits[0]["fill"], ["<first-part>", "<new-uuid>"])
        # Review r1 C-e: the byte limit is checked before decoding, so a long valid body read from standard input
        # (cut by the bounded read mid-character) gets the split advice, never an encoding refusal.
        with mock.patch.object(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(("€" * 20000).encode()))):
            refusal = self.refused("send", "--to", "other", "--subject", "S", "--body", "-", "--request-id",
                                   str(uuid4()))
        self.assertIn("the body is over 14800 bytes of UTF-8 and a message carries at most 14800: send it as several "
                      "messages in the same thread", str(refusal))
        self.assertEqual(refusal.exits[0]["fill"], ["<first-part>", "<new-uuid>"])
        # Review r1 EDGE: an operand refusal leaves that operand to fill, never "run as shown".
        refusal = self.refused("send", "--to", "other", "--subject", "S", "--body", "b", "--job", "J",
                               *[word for one in range(17) for word in ("--reply-to", str(uuid4()))],
                               "--request-id", str(uuid4()))
        self.assertIn("at most 16 messages", str(refusal))
        self.assertEqual(refusal.exits[0]["fill"], ["<message>"])
        os.chmod(os.path.join(self.box, "new"), 0o777)
        self.addCleanup(os.chmod, os.path.join(self.box, "new"), 0o700)
        refusal = self.refused("send", "--to", "other", "--subject", "S", "--body", "b", "--request-id", str(uuid4()))
        self.assertIn("other's registered mailbox is not usable", str(refusal))
        self.assertEqual((mail.entries(self.mine(), "outgoing"), mail.entries(self.mine(), "sent")), ([], []))
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertEqual([one for one in authority.works_with_labels(all_of=("mail",))], [])


class ServingRegistration(MailCase):
    def test_an_idle_team_is_registered_when_its_manager_starts_serving(self):
        deployment = instance.layout(self.state)["deployment"]
        self.assertIsNone(mail_command.serving_registration(deployment, clock=lambda: "2026-12-23T08:00:00.000Z"),
                          "no mail set up: nothing is written")
        self.assertFalse(os.path.exists(os.path.join(self.config_root, "mail")))
        self.set_up()
        entry = os.path.join(self.config_root, "mail", "registry", "ours.json")
        # No Job, no message: an idle team is registered all the same, seen now (RULE 3: its entry names it).
        written = mail_command.serving_registration(deployment, clock=lambda: "2026-12-24T08:00:00.000Z")
        self.assertEqual(json.loads(Path(entry).read_bytes()), written)
        self.assertEqual((written["seen_at"], written["mailbox"]), ("2026-12-24T08:00:00.000Z", self.mine()))
        with mock.patch.dict(os.environ, {"BATON_V12_STAGE_EXECUTION_CONFIG": deployment}):
            self.assertEqual(mail_command.serving_registration(clock=lambda: "2026-12-25T08:00:00.000Z")["seen_at"],
                             "2026-12-25T08:00:00.000Z")
        os.unlink(entry)
        mail.write_document(entry, dict(written, mailbox="/another/box"))
        said = io.StringIO()
        self.assertIsNone(mail_command.serving_registration(deployment, clock=lambda: "x", stream=said))
        self.assertIn("mail registration refused: team ours is registered with the mailbox /another/box", said.getvalue())
        self.assertIn("mail setup --instance " + self.selector + " --team ours --project " + self.creation_project,
                      said.getvalue())

    def test_the_serving_manager_registers_before_it_serves(self):
        from tools import credential_sweep, job_manager
        calls = []

        @contextlib.contextmanager
        def held(*args, **kwargs):
            yield object()
        taken = types.SimpleNamespace(control="control", incarnation="i-1", operations="x:y", once=True)
        with mock.patch.object(job_manager, "_stack_sampler"), mock.patch.object(job_manager, "_job_store", held), \
                mock.patch.object(job_manager.ControlStore, "open", held), \
                mock.patch.object(job_manager, "_operations_from", lambda *a: types.SimpleNamespace(configuration={})), \
                mock.patch.object(credential_sweep, "serving_sweep"), mock.patch("signal.signal"), \
                mock.patch.object(job_manager, "reconcile", lambda *a, **k: calls.append("reconcile") or {}), \
                mock.patch.object(job_manager, "_emit", lambda *a: 0), \
                mock.patch.object(mail_command, "serving_registration", lambda: calls.append("registered")), \
                contextlib.redirect_stderr(io.StringIO()):
            job_manager._serve(taken, lambda: "2026-12-23T10:00:00.000Z", io.StringIO())
        self.assertEqual(calls, ["registered", "reconcile"])


if __name__ == "__main__":
    unittest.main()
