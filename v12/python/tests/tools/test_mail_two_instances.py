"""092 M6 (Job 0AA): cross-team mail between two instances, end to end (plan 6 M6; v12/docs/MAIL.md).

Each message here is composed and published by one instance's real `mail send` and recorded by the other's real
intake, so both instances' stores hold the exchange. HOME and XDG_CONFIG_HOME are the case's own directories, so the
shared registry and both mailboxes are too, as for two teams on one host.

REAL here:
  * `Exchange` and `Move`: two really installed fixture instances (`test_mail_send.MailCase`'s installer), each with
    its own Authority, Job and Control stores, its own `mail setup`, `mail send`, `mail receive` and `mail list`,
    and the real `job export` / `job load` into a third installation for the move;
  * `UrgentReplacement`: the sender is an installed instance as above. The receiver is the installed, serving
    instance of `test_parked_work_nomination.JoinedNomination`, with its own `mail setup` and `mail receive` and the
    installed `job cancel` and `job replace-run` commands;
  * `HeldAndMidTurn`: the sender is an installed instance as above. The receiver is the composed serving deployment
    of `test_native_handoffs.HandoffJobCase`, its real stores and the actual `claude_agent` workload. That
    deployment is no installed instance, so its intake is `mail_intake.receive` (the function `mail receive` runs
    for each message) over its own Authority, and its mailbox and registry entry are written as its `mail setup`
    writes them (`MailCase.other_team`).
SIMULATED: the providers are the fixtures' deterministic seams (scripted workers, or the composed deployment's
provider process seam). There is no live model, Docker or engine, and no live mail between real hosts.

DISPLAY (M4, Job 0AJ): at each step of `Exchange`, `Move` and `UrgentReplacement`, each installed instance's mail is
read as the owner sees it (`Display`): `status` and `status --json`, the publisher's `--serve-reads` document and the
TUI over that published file -- the instance `mail` member and each Job's `mail` member, the Jobs list MAIL column and
its blinking, the header, the `f` filter and the Messages tab. Every surface reads the one published member, so each
side's counts agree with what the other side sent. `HeldAndMidTurn`'s receiver is no installed instance and has no
status or publisher of its own; its delivery tags are pinned by `test_mail_running_job`.

Transition receipts (plan 5, M5) are deferred (owner ruling D4).
"""
import json
import os
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

from baton_v12 import mail
from baton_v12.authority import Authority
from baton_v12.authority.identity import derived
from baton_v12.job_manager import mail_delivery, native_handoffs, work_views
from baton_v12.provider_policy import conversation
from tools import instance, job_tui, mail_command, mail_intake
from tests.tools import test_job_tui, test_mail_intake, test_mail_running_job as running, test_mail_send, test_terminal_job_archive
from tests.tools import test_native_handoffs as composed_fixture

AT = "2026-12-24T10:00:00.000Z"


run_mail = test_mail_send.run_mail


class Team:
    """One team's instance: its name, selector, stores and mailbox."""

    def __init__(self, name, selector, owned, mailbox):
        self.name, self.selector, self.owned, self.mailbox = name, selector, owned, mailbox

    @property
    def store(self):
        return self.owned["authority_store"]

    def mail(self, *argv, at=AT):
        return run_mail(self.selector, *argv, at=at)

    def send(self, to, subject, body, *argv, request=None, at=AT):
        """`mail send` to team TO; (request id, message id, output)."""
        request = request or str(uuid4())
        said = self.mail("send", "--to", to, "--subject", subject, "--body", body, *argv, "--request-id", request, at=at)
        return request, derived(request, "mail"), said

    def receive(self):
        return self.mail("receive")

    def mail_jobs(self):
        return test_mail_intake.mail_jobs(self.store)

    def records(self, work, thread_id):
        """Line 1 of each mail post of THREAD_ID on WORK, in order."""
        return test_mail_intake.rows(self.store, work, thread_id)

    def file(self, directory, message_id):
        return test_mail_send.MailCase.file(self.mailbox, directory, mail.message_file(message_id))

    def holders(self, thread_id):
        with Authority.open_readonly(self.store) as authority:
            return authority.work_of_thread(mail.thread_name(thread_id))

    def envelope(self, directory, message_id):
        return mail.parse_envelope(self.file(directory, message_id), mail_command._team_name)


class Display:
    """092 M4 (Job 0AJ): what one instance shows of its mail, each surface read through the product from the one
    published instance and per-Job `mail` members: direct `status` and `status --json` (the installed
    `status --instance`, `test_terminal_job_archive.installed_command`), the publisher's warm reader (`--serve-reads`,
    `test_mail_intake.publisher_reads`) writing the published document, and the TUI over that published file with the
    instance's own discussion reader (`job_status.source`, as the stack builds it for the TUI): its Jobs list MAIL
    column, header, `f` filter and Messages tab, rendered by its own `Session.frame` with no terminal. The list, header,
    `f` and the Messages tab's count read the published snapshot (0AF; MAIL.md, "Published and live counts")."""

    def __init__(self, case, selector):
        self.case, self.selector = case, selector
        self.text = self.status()
        self.document = json.loads(self.status("--json"))
        settings = instance.settings(instance.read(selector))
        place = os.path.join(instance.layout(instance.read(selector)["destination"])["state"], "published-" + str(uuid4()) + ".json")
        self.published, self.session = test_mail_intake.published_session(case, settings, place)

    def status(self, *argv):
        """The installed `status --instance` of this instance, with ARGV: its output."""
        code, out, err = test_terminal_job_archive.installed_command("status", "--instance", self.selector, *argv)
        self.case.assertEqual(code, 0, err)
        return out

    @property
    def member(self):
        """The instance `mail` member, the same in `status --json` and the published document."""
        self.case.assertEqual(self.document.get("mail"), self.published.get("mail"))
        return self.published.get("mail")

    def line(self):
        """`status`'s one `mail` line without its label; None without one."""
        said = [one[len("mail       "):] for one in self.text.splitlines() if one.startswith("mail       ")]
        self.case.assertLessEqual(len(said), 1, self.text)
        return said[0] if said else None

    def mail_of(self, work):
        """Job WORK's `mail` member, the same in `status --json` and the published document."""
        held = [work_views.works_by_id(one).get(work, {}).get("mail") for one in (self.document, self.published)]
        self.case.assertEqual(held[0], held[1], work)
        return held[1]

    def frame(self):
        return self.session.frame(40, 200)

    def head(self):
        """The TUI page header's row 2, its words."""
        return " ".join(self.frame().lines[1].split())

    def names(self):
        return [one[1]["job_name"] for one in self.session.view.jobs]

    def rows(self):
        """{Job name: (its MAIL cell, whether it blinks)} of the TUI Jobs list as painted; {} without a list."""
        painted = self.frame()
        titles = [number for number, one in enumerate(painted.lines) if one.startswith("  ID ")]
        if not titles:
            return {}
        header = painted.lines[titles[0]]
        # The MAIL column's display column (`job_tui.cells`): a row with wide characters before it holds the cell at a
        # smaller character offset than the header does.
        column = job_tui.cells(header[:header.find("MAIL")]) if "MAIL" in header else None
        shown = {}
        for name in self.names():
            (row,) = [number for number, one in enumerate(painted.lines) if number > titles[0] and " " + name + " " in one]
            line = painted.lines[row]
            if column is None:
                shown[name] = ("", False)
                continue
            at = next(index for index in range(len(line) + 1) if job_tui.cells(line[:index]) >= column)
            cell = line[at:].split("  ")[0].strip()
            # The blink is the MAIL cell's own span, not merely its row: a pulse span is character offsets into its line
            # (the paint places it at their display column), so its text is the cell and it starts at the MAIL column.
            shown[name] = (cell, any(number == row and line[start:end] == cell and job_tui.cells(line[:start]) == column
                                     for number, start, end in painted.pulse))
        return shown

    def for_us(self):
        """The Job names the TUI's `f` lists (then `f` again)."""
        self.session.key("for-us")
        listed = self.names()
        self.session.key("for-us")
        return listed

    def messages(self, name):
        """Job NAME's Details on their Messages tab, read as the TUI reads them: the painted lines' words."""
        for _ in range(len(self.session.view.jobs) + 1):
            painted = self.frame()
            if painted.selected is not None and " " + name + " " in painted.lines[painted.selected]:
                break
            self.session.key("down")
        self.session.key("open")
        test_job_tui.read(self.session)
        self.session.key("tab-2")
        lines = [" ".join(one.split()) for one in self.frame().lines]
        self.session.key("back")
        return lines


def member(team, waiting_intake=0, unconfirmed=0, for_us=0, jobs=0, waiting=0):
    """An instance `mail` member as the shared status read composes it (no bad entries, no held Run)."""
    return dict(team=team, waiting_intake=waiting_intake, bad=0, unconfirmed=unconfirmed, for_us=for_us, jobs=jobs,
                waiting=waiting, held_unhandled=0)


class Instances(test_mail_send.MailCase):
    """Team alpha on the fixture's installed instance, team beta on a second installation under the case's root.
    Both instances have mail set up in the one shared registry."""

    stack = test_mail_intake.Recording.stack

    def setUp(self):
        super().setUp()
        self.alpha = self.team("alpha")
        self.beta = self.install("beta-deployment", "beta")

    def team(self, name):
        selector = instance.layout(self.state)["instance"]
        run_mail(selector, "setup", "--team", name, "--project", self.creation_project)
        return Team(name, selector, dict(self.owned), os.path.join(self.config_root, "mail", "mailboxes", name))

    def install(self, folder, name=None):
        """Another installation of this release under the case's root, its own stores (its mail set up for NAME)."""
        self.state = os.path.join(self.root, folder, "instance")
        self.persisted_identity(self.config["authority_uuid"])
        self.installed(jobs=[], line_declared_base="a" * 40, canonical_target_id="target-1")
        if name is None:
            return instance.layout(self.state)["instance"]
        held = self.team(name)
        self.assertNotEqual(held.store, self.alpha.store)
        return held

    def display(self, team):
        return Display(self, team.selector)

    def export_and_load(self, old, folder):
        """THE MOVE (INSTALL "Move to a later release"): export OLD, install fresh, load with --template, then the new
        instance's `mail setup` for the same team and mailbox. The new Team."""
        exported = os.path.join(self.root, folder + ".json")
        self.stack("job", "export", "--instance", old.selector, "--output", exported)
        selector = self.install(folder)
        self.stack("job", "load", "--instance", selector, "--input", exported, "--project", self.creation_project,
                   "--request-id", str(uuid4()), "--template", "implementation-review/4")
        run_mail(selector, "setup", "--team", old.name, "--project", self.creation_project)
        return Team(old.name, selector, dict(self.owned), old.mailbox), json.loads(Path(exported).read_text())


class Exchange(Instances):
    def test_five_questions_are_answered_by_one_reply_and_each_side_holds_the_whole_exchange(self):
        # ALPHA ASKS FIVE QUESTIONS: the first send captures its conversation Job, the others continue its thread.
        first, asked, _ = self.alpha.send("beta", "Five questions", "Q1: which format?")
        (ours,) = self.alpha.mail_jobs()
        thread = derived(first, "thread")
        questions = [asked] + [self.alpha.send("beta", "Five questions", "Q" + str(number) + "?", "--job", ours,
                                               "--thread", thread, at="2026-12-24T10:00:0" + str(number) + ".000Z")[1]
                               for number in range(2, 6)]
        self.assertEqual(sorted(mail.entries(self.beta.mailbox, mail.NEW)), sorted(questions))
        self.assertEqual(sorted(mail.entries(self.alpha.mailbox, mail.SENT)), sorted(questions))
        # M4 DISPLAY: alpha's Job waits on five answers; beta's mailbox holds five not yet received and no Job.
        seen = self.display(self.alpha)
        self.assertEqual((seen.member, seen.mail_of(ours)), (member("alpha", waiting=5), dict(total=5, new=0, waiting=5)))
        self.assertEqual(seen.line(), "team alpha; 0 for us in 0 Jobs; 5 waiting for other teams")
        self.assertIn("  Mail: 5 messages, 5 waiting for the other team\n", seen.text)
        self.assertEqual(seen.rows(), {"Five questions": ("5/0", False)})
        self.assertNotIn("for us", seen.head())
        seen = self.display(self.beta)
        self.assertEqual(seen.member, member("beta", waiting_intake=5))
        self.assertEqual(seen.line(), "team beta; 0 for us in 0 Jobs; 0 waiting for other teams; 5 waiting intake")
        self.assertIn("· 5 waiting intake |", seen.head())
        self.assertEqual(seen.rows(), {})
        # BETA RECEIVES: one new parked Job titled with the subject holds all five, in the order they were written.
        said = self.beta.receive()
        self.assertEqual(said.count("  recorded  from alpha"), 5, said)
        (theirs,) = self.beta.mail_jobs()
        with Authority.open_readonly(self.beta.store) as authority:
            capture, row = authority.work_capture(theirs), authority.project_work(theirs)
        self.assertEqual((capture["display_name"], capture["labels"], row["phase"]), ("Five questions", ["later", "mail"],
                                                                                     "parked"))
        self.assertEqual([one["message_id"] for one in self.beta.records(theirs, thread)], questions)
        self.assertEqual(mail.turn(self.beta.records(theirs, thread))["for_us"], questions)
        # M4 DISPLAY: five new for us on beta's one Job -- `status`, its `--for-us`, the TUI list (blinking), its
        # header, its `f` filter and the Job's Messages tab, each message tagged with its id, its thread and its turn.
        seen = self.display(self.beta)
        self.assertEqual((seen.member, seen.mail_of(theirs)), (member("beta", for_us=5, jobs=1), dict(total=5, new=5, waiting=0)))
        self.assertEqual(seen.line(), "team beta; 5 for us in 1 Job; 0 waiting for other teams")
        self.assertIn("  Mail: 5 messages, 5 new for us\n", seen.text)
        self.assertIn("Five questions", seen.status("--for-us"))
        self.assertEqual(seen.rows(), {"Five questions": ("5/5", True)})
        self.assertIn("· 5 for us |", seen.head())
        self.assertEqual(seen.for_us(), ["Five questions"])
        shown = seen.messages("Five questions")
        self.assertIn("[1 Phases][2 Messages 5/5]", shown)
        for one in questions:
            self.assertEqual(sum("mail from alpha · message " + one + " · thread " + thread + " · for us" in line
                                 for line in shown), 1, (one, shown))
        # ONE REPLY ANSWERS ALL FIVE, from beta's Job.
        _, reply, _ = self.beta.send("alpha", "Five questions", "Answers to all five", "--job", theirs,
                                     *[word for one in questions for word in ("--reply-to", one)],
                                     at="2026-12-24T11:00:00.000Z")
        # Alpha's Job still counts 5/0 until alpha receives the reply, which waits as alpha's intake.
        sender = self.display(self.alpha)
        self.assertEqual((sender.member, sender.rows()), (member("alpha", waiting_intake=1, waiting=5), {"Five questions": ("5/0", False)}))
        # PUBLISHED AND LIVE (MAIL.md "Published and live counts"; 0AF: the TUI reads only the snapshot): until the next
        # publication the list, header, `f` and the Messages tab all still read the published 5/5; the next publication
        # says the reply answered all (Messages T/N: the Job's MAIL total/new).
        self.assertEqual((seen.rows(), seen.for_us()), ({"Five questions": ("5/5", True)}, ["Five questions"]))
        self.assertIn("[1 Phases][2 Messages 5/5]", seen.messages("Five questions"))
        seen = self.display(self.beta)
        self.assertEqual((seen.rows(), seen.for_us()), ({"Five questions": ("6/0", False)}, []))
        self.assertIn("[1 Phases][2 Messages 6/0]", seen.messages("Five questions"))
        envelope = self.beta.envelope(mail.SENT, reply)
        self.assertEqual((envelope["thread_id"], envelope["in_reply_to"], envelope["from"]),
                         (thread, questions, {"team": "beta", "job": theirs}))
        self.assertIn("  recorded  from beta on Job ", self.alpha.receive())
        # BOTH SIDES HOLD THE WHOLE EXCHANGE, on one Job each, and agree on whose turn it is.
        self.assertEqual(self.alpha.holders(thread), [ours])
        self.assertEqual(self.beta.holders(thread), [theirs])
        ids = questions + [reply]
        for side, work, directions in ((self.alpha, ours, ["out"] * 5 + ["in"]), (self.beta, theirs, ["in"] * 5 + ["out"])):
            rows = side.records(work, thread)
            self.assertEqual([(one["message_id"], one["dir"]) for one in rows], list(zip(ids, directions)), side.name)
        alpha, beta = mail.turn(self.alpha.records(ours, thread)), mail.turn(self.beta.records(theirs, thread))
        self.assertEqual((alpha["for_us"], alpha["waiting"], alpha["closed"]), ([reply], [], False))
        self.assertEqual((beta["for_us"], beta["waiting"], beta["closed"]), ([], [reply], False))
        self.assertEqual(sorted(mail.entries(self.alpha.mailbox, mail.DONE)), [reply])
        self.assertEqual(sorted(mail.entries(self.beta.mailbox, mail.DONE)), sorted(questions))
        for side in (self.alpha, self.beta):
            self.assertEqual(mail.entries(side.mailbox, mail.NEW), [])
            self.assertEqual(mail.entries(side.mailbox, mail.OUTGOING), [])
        # M4 DISPLAY, BOTH SIDES AGREE: the reply is new for alpha (its cell blinks); beta's blinks no more and its
        # reply waits for alpha; each Messages tab says which questions were answered.
        seen = self.display(self.alpha)
        self.assertEqual((seen.member, seen.mail_of(ours)), (member("alpha", for_us=1, jobs=1), dict(total=6, new=1, waiting=0)))
        self.assertEqual(seen.line(), "team alpha; 1 for us in 1 Job; 0 waiting for other teams")
        self.assertIn("  Mail: 6 messages, 1 new for us\n", seen.text)
        self.assertEqual(seen.rows(), {"Five questions": ("6/1", True)})
        self.assertIn("· 1 for us |", seen.head())
        self.assertEqual(seen.for_us(), ["Five questions"])
        shown = seen.messages("Five questions")
        self.assertIn("[1 Phases][2 Messages 6/1]", shown)
        self.assertEqual(sum("mail to beta · message " in line and " · answered" in line for line in shown), 5, shown)
        self.assertEqual(sum("mail from beta · message " + reply + " · thread " + thread + " · for us" in line for line in shown), 1)
        seen = self.display(self.beta)
        self.assertEqual((seen.member, seen.mail_of(theirs)), (member("beta", waiting=1), dict(total=6, new=0, waiting=1)))
        self.assertEqual(seen.line(), "team beta; 0 for us in 0 Jobs; 1 waiting for other teams")
        self.assertIn("  Mail: 6 messages, 1 waiting for the other team\n", seen.text)
        self.assertEqual(seen.rows(), {"Five questions": ("6/0", False)})
        self.assertNotIn("for us", seen.head())
        self.assertEqual(seen.for_us(), [])
        self.assertIn("  No Jobs with new mail for us (status without --for-us lists every Job)\n", seen.status("--for-us"))
        shown = seen.messages("Five questions")
        self.assertIn("[1 Phases][2 Messages 6/0]", shown)
        self.assertEqual(sum("mail from alpha · message " in line and " · answered" in line for line in shown), 5, shown)
        self.assertEqual(sum("mail to alpha · message " + reply + " · thread " + thread + " · waiting for alpha" in line
                             for line in shown), 1)

    def test_an_idle_team_is_registered_when_its_manager_starts_serving_and_then_receives(self):
        place = os.path.join(self.config_root, "mail", "registry")
        entries = lambda: {name[:-5]: json.loads(Path(place, name).read_bytes()) for name in sorted(os.listdir(place))}
        before = entries()
        self.assertEqual(sorted(before), ["alpha", "beta"])
        self.assertEqual(self.beta.mail_jobs(), [])
        # BETA'S MANAGER STARTS SERVING with no Job and no mail: its entry is rewritten, seen now; alpha's is untouched.
        deployment = instance.layout(instance.read(self.beta.selector)["destination"])["deployment"]
        written = mail_command.serving_registration(deployment, clock=lambda: "2026-12-25T08:00:00.000Z")
        after = entries()
        self.assertEqual(after["beta"], written)
        self.assertEqual((written["seen_at"], written["instance"], written["mailbox"]),
                         ("2026-12-25T08:00:00.000Z", self.beta.selector, self.beta.mailbox))
        self.assertEqual(after["alpha"], before["alpha"])
        listed = self.alpha.mail("list")
        self.assertIn("  beta  mailbox " + self.beta.mailbox + "  instance " + self.beta.selector
                      + "  seen 2026-12-25T08:00:00.000Z", listed)
        # M4 DISPLAY of the idle team: its mail line, no count of any Job.
        seen = self.display(self.beta)
        self.assertEqual((seen.member, seen.line(), seen.rows()), (member("beta"), "team beta; 0 for us in 0 Jobs; 0 waiting for other teams", {}))
        # The idle team takes alpha's first message on a new parked Job.
        _, message_id, _ = self.alpha.send("beta", "Hello", "Are you there?")
        self.assertEqual(self.display(self.beta).member, member("beta", waiting_intake=1))
        self.assertIn(message_id + "  recorded  from alpha on new parked Job", self.beta.receive())
        (work,) = self.beta.mail_jobs()
        self.assertEqual([one["message_id"] for one in self.beta.records(work, self.alpha.envelope(mail.SENT, message_id)
                                                                         ["thread_id"])], [message_id])
        seen = self.display(self.beta)
        self.assertEqual((seen.member, seen.mail_of(work)), (member("beta", for_us=1, jobs=1), dict(total=1, new=1, waiting=0)))
        self.assertEqual((seen.line(), seen.rows()), ("team beta; 1 for us in 1 Job; 0 waiting for other teams", {"Hello": ("1/1", True)}))
        self.assertIn("[1 Phases][2 Messages 1/1]", seen.messages("Hello"))

    def test_an_interrupted_send_is_received_once_with_the_bytes_it_recorded(self):
        # (a) Stopped after recording, before publication: alpha says "publication not confirmed"; beta holds nothing.
        request = str(uuid4())
        message_id = derived(request, "mail")
        with mock.patch.object(mail, "publish", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(Exception):
                self.alpha.send("beta", "Interrupted", "Kept before publication", request=request)
        kept = self.alpha.file(mail.OUTGOING, message_id)
        self.assertIn(message_id + "  publication not confirmed  to beta", self.alpha.mail("list"))
        self.assertEqual(mail.entries(self.beta.mailbox, mail.NEW), [])
        # M4 DISPLAY: alpha's Job already holds the message, and its mailbox says the publication is not confirmed.
        (ours,) = self.alpha.mail_jobs()
        seen = self.display(self.alpha)
        self.assertEqual((seen.member, seen.mail_of(ours)), (member("alpha", unconfirmed=1, waiting=1), dict(total=1, new=0, waiting=1)))
        self.assertEqual(seen.line(), "team alpha; 0 for us in 0 Jobs; 1 waiting for other teams; 1 publication not confirmed")
        self.assertEqual(self.display(self.beta).member, member("beta"))
        self.assertIn("no message waits for team beta", self.beta.receive())
        # The rerun, an hour later, publishes the recorded bytes into beta's new/ and records nothing twice.
        self.alpha.send("beta", "Interrupted", "Kept before publication", request=request, at="2026-12-24T11:00:00.000Z")
        self.assertEqual(self.beta.file(mail.NEW, message_id), kept)
        self.assertEqual(self.alpha.mail_jobs(), [ours])
        self.assertEqual(self.display(self.alpha).member, member("alpha", waiting=1))
        self.assertEqual(self.display(self.beta).member, member("beta", waiting_intake=1))
        thread = mail.parse_envelope(kept, mail_command._team_name)["thread_id"]
        self.assertEqual([one["message_id"] for one in self.alpha.records(ours, thread)], [message_id])
        # (b) Stopped before recording: nothing anywhere but alpha's outgoing/ copy, and the manager's settlement
        # leaves it to the send's own rerun; the rerun records and publishes it once. Written half an hour after the
        # first, so beta records the two in that order whatever their file times.
        early = str(uuid4())
        with self.stopped_before_recording(), self.assertRaises(OSError):
            self.alpha.send("beta", "Interrupted", "Second, before recording", "--job", ours, "--thread", thread,
                            request=early, at="2026-12-24T10:30:00.000Z")
        self.assertEqual([state for kind, _, state, _ in mail_intake.run(self.alpha.selector, clock=lambda: AT,
                                                                         outgoing_age=0) if kind == "out"],
                         ["unrecorded"])
        self.alpha.send("beta", "Interrupted", "Second, before recording", "--job", ours, "--thread", thread,
                        request=early, at="2026-12-24T11:30:00.000Z")
        self.assertEqual(self.alpha.envelope(mail.SENT, derived(early, "mail"))["created_at"], "2026-12-24T10:30:00.000Z")
        # BETA RECEIVES BOTH ONCE, on one Job, and a second receive changes nothing.
        said = self.beta.receive()
        self.assertEqual(said.count("  recorded  from alpha"), 2, said)
        (theirs,) = self.beta.mail_jobs()
        both = [message_id, derived(early, "mail")]
        self.assertEqual([one["message_id"] for one in self.beta.records(theirs, thread)], both)
        self.assertIn("no message waits for team beta", self.beta.receive())
        self.assertEqual(sorted(mail.entries(self.beta.mailbox, mail.DONE)), sorted(both))
        self.assertEqual(sorted(mail.entries(self.alpha.mailbox, mail.SENT)), sorted(both))
        self.assertEqual(mail.entries(self.alpha.mailbox, mail.OUTGOING), [])
        # M4 DISPLAY: each message counted once on each side.
        seen = self.display(self.alpha)
        self.assertEqual((seen.member, seen.mail_of(ours), seen.rows()), (member("alpha", waiting=2), dict(total=2, new=0, waiting=2),
                                                                          {"Interrupted": ("2/0", False)}))
        self.assertIn("[1 Phases][2 Messages 2/0]", seen.messages("Interrupted"))
        seen = self.display(self.beta)
        self.assertEqual((seen.member, seen.mail_of(theirs), seen.rows()), (member("beta", for_us=2, jobs=1), dict(total=2, new=2, waiting=0),
                                                                            {"Interrupted": ("2/2", True)}))
        self.assertIn("[1 Phases][2 Messages 2/2]", seen.messages("Interrupted"))


class Move(Instances):
    def test_an_interrupted_receive_across_a_move_gives_one_job_and_one_post_and_the_reply_comes_back(self):
        # ALPHA SENDS THREE MESSAGES to beta, each on its own new conversation (three Jobs on alpha).
        sent = [self.alpha.send("beta", subject, body, at="2026-12-24T10:00:0" + str(number) + ".000Z")[1]
                for number, (subject, body) in enumerate((("Recorded", "Recorded before the move"),
                                                          ("Unrecorded", "Not recorded before the move"),
                                                          ("Waiting", "Still in new/ at the move")))]
        recorded, unrecorded, waiting = sent
        threads = {one: self.alpha.envelope(mail.SENT, one)["thread_id"] for one in sent}
        # BETA'S INTAKE IS INTERRUPTED: the first stops after its transaction (before its file moves to done/), the
        # second before its transaction; the third is never read before the move.
        real_settle, real_record = mail.settle, mail_intake.record

        def settle(mailbox, message_id, target, reason=None):
            if message_id == recorded:
                raise OSError(5, "stopped after the transaction")
            return real_settle(mailbox, message_id, target, reason)

        def record(authority, owner, config, document, payload):
            if document["message_id"] == unrecorded:
                raise OSError(5, "stopped before the transaction")
            return real_record(authority, owner, config, document, payload)
        with mock.patch.object(mail_intake, "arrival_order", side_effect=[[recorded], [unrecorded]]):
            with mock.patch.object(mail, "settle", settle), self.assertRaises(OSError):
                self.beta.receive()
            with mock.patch.object(mail_intake, "record", record), self.assertRaises(OSError):
                self.beta.receive()
        self.assertEqual(len(self.beta.mail_jobs()), 1)
        (before,) = self.beta.holders(threads[recorded])
        self.assertEqual(self.beta.holders(threads[unrecorded]), [])
        self.assertEqual(sorted(mail.entries(self.beta.mailbox, mail.NEW)), sorted(sent))
        # M4 DISPLAY: the one recorded message counts on its Job; all three are still waiting intake.
        seen = self.display(self.beta)
        self.assertEqual((seen.member, seen.mail_of(before)), (member("beta", waiting_intake=3, for_us=1, jobs=1), dict(total=1, new=1, waiting=0)))
        self.assertEqual(seen.rows(), {"Recorded": ("1/1", True)})
        # THE MOVE: export, fresh install, load (the parked conversation Job needs --template), `mail setup` there.
        moved, exported = self.export_and_load(self.beta, "beta-moved")
        (carried,) = [job for job in exported["jobs"] if job["job_id"] == before]
        self.assertEqual((carried["template"], carried["state"], carried["labels"]), (None, "open", ["later", "mail"]))
        self.assertEqual([mail.post_record(one["thread"], one["body"])["message_id"] for one in carried["messages"]],
                         [recorded])
        # The old instance no longer owns beta's mail: it reads nothing, naming the new one.
        with self.assertRaises(Exception) as refused:
            self.beta.receive()
        self.assertIn("taken over", str(refused.exception))
        self.assertEqual(sorted(mail.entries(self.beta.mailbox, mail.NEW)), sorted(sent))
        # M4 DISPLAY: the old instance reads no mailbox and shows no count, naming why; the new one counts its loaded
        # Job's mail and the three messages still waiting intake.
        seen = self.display(self.beta)
        self.assertEqual(set(seen.member), {"team", "unavailable"})
        self.assertTrue(seen.member["unavailable"].startswith("mailbox not read here: "), seen.member)
        self.assertEqual(seen.line(), "team beta; " + seen.member["unavailable"])
        self.assertIn("· mail unknown |", seen.head())
        # No instance-level count; its Job keeps its own, read from its records.
        self.assertEqual((seen.mail_of(before), seen.rows()), (dict(total=1, new=1, waiting=0), {"Recorded": ("1/1", True)}))
        self.assertIn("  Mail: 1 message, 1 new for us\n", seen.text)
        seen = self.display(moved)
        self.assertEqual((seen.member, seen.mail_of(before)), (member("beta", waiting_intake=3, for_us=1, jobs=1), dict(total=1, new=1, waiting=0)))
        self.assertEqual(seen.rows(), {"Recorded": ("1/1", True)})
        # THE NEW INSTANCE RECEIVES: the recorded one only moves to done/, the others are recorded once each.
        said = moved.receive()
        self.assertIn(recorded + "  already  already recorded on Job", said)
        self.assertIn(unrecorded + "  recorded  from alpha on new parked Job", said)
        self.assertIn(waiting + "  recorded  from alpha on new parked Job", said)
        self.assertEqual(len(moved.mail_jobs()), 3)
        for one in sent:
            (holder,) = moved.holders(threads[one])
            self.assertEqual([(row["message_id"], row["dir"]) for row in moved.records(holder, threads[one])],
                             [(one, "in")], one)
        self.assertEqual(moved.holders(threads[recorded]), [before])
        self.assertEqual(sorted(mail.entries(moved.mailbox, mail.DONE)), sorted(sent))
        self.assertIn("no message waits for team beta", moved.receive())
        seen = self.display(moved)
        self.assertEqual(seen.member, member("beta", for_us=3, jobs=3))
        self.assertEqual(seen.line(), "team beta; 3 for us in 3 Jobs; 0 waiting for other teams")
        self.assertEqual(seen.rows(), {name: ("1/1", True) for name in ("Recorded", "Unrecorded", "Waiting")})
        self.assertEqual(sorted(seen.for_us()), ["Recorded", "Unrecorded", "Waiting"])
        # THE REPLY FROM THE LOADED JOB reaches alpha's conversation Job, which holds the thread.
        _, reply, _ = moved.send("alpha", "Recorded", "Answered after our move", "--job", before, "--reply-to",
                                 recorded, at="2026-12-24T12:00:00.000Z")
        self.assertIn(reply + "  recorded  from beta on Job ", self.alpha.receive())
        (ours,) = self.alpha.holders(threads[recorded])
        self.assertEqual([(row["message_id"], row["dir"]) for row in self.alpha.records(ours, threads[recorded])],
                         [(recorded, "out"), (reply, "in")])
        self.assertEqual(self.alpha.envelope(mail.DONE, reply)["from"], {"team": "beta", "job": before})
        # M4 DISPLAY after the reply: answered on the moved instance, new on alpha's.
        seen = self.display(moved)
        self.assertEqual((seen.member, seen.mail_of(before)), (member("beta", for_us=2, jobs=2, waiting=1), dict(total=2, new=0, waiting=1)))
        self.assertEqual(seen.rows(), {"Recorded": ("2/0", False), "Unrecorded": ("1/1", True), "Waiting": ("1/1", True)})
        self.assertEqual(sorted(seen.for_us()), ["Unrecorded", "Waiting"])
        self.assertIn("[1 Phases][2 Messages 2/0]", seen.messages("Recorded"))
        seen = self.display(self.alpha)
        self.assertEqual((seen.member, seen.mail_of(ours)), (member("alpha", for_us=1, jobs=1, waiting=2), dict(total=2, new=1, waiting=0)))
        self.assertEqual(seen.line(), "team alpha; 1 for us in 1 Job; 2 waiting for other teams")
        self.assertEqual(seen.rows(), {"Recorded": ("2/1", True), "Unrecorded": ("1/0", False), "Waiting": ("1/0", False)})
        self.assertEqual(seen.for_us(), ["Recorded"])


# -- delivery to the receiving team's workers ------------------------------------------------------------------------


def sending_instance(case):
    """Team alpha on a really installed instance of its own, beside CASE's receiver: its own root and stores, and
    the HOME / XDG_CONFIG_HOME every later `mail` command of the case uses (one registry for both teams)."""
    held = test_mail_send.MailCase("runTest")
    held.setUp()
    case.addCleanup(held.doCleanups)
    return held, Instances.team(held, "alpha")


class HeldAndMidTurn(running.Posting, composed_fixture.HandoffJobCase):
    """The receiver is the composed serving deployment and its actual `claude_agent` workload; alpha's real send
    names its Job with `--regarding beta/J`, and the receiver's intake records it there (route "regarding")."""

    def setUp(self):
        super().setUp()
        self.sender, self.alpha = sending_instance(self)
        # Beta's mailbox and registry entry, as its `mail setup` writes them.
        self.box = test_mail_send.MailCase.other_team(self.sender, "beta")

    def arrive(self, authority, subject, body):
        """Alpha sends; beta's intake records it on this deployment's Authority. The message id."""
        _, message_id, _ = self.alpha.send("beta", subject, body, "--regarding", "beta/" + self.work)
        state, said, work = mail_intake.receive(authority, self.owner_of(authority),
                                                dict(team="beta", mailbox=self.box, project=None), message_id)
        self.assertEqual((state, work), ("recorded", self.work), said)
        self.assertIn("which it is regarding (thread opened)", said)
        self.assertEqual(mail.entries(self.box, mail.DONE)[-1:], [message_id])
        return message_id

    def test_a_held_phase_receives_the_message_at_its_next_launch(self):
        held = self.yielded()
        authority = self.authority()
        message_id = self.arrive(authority, "While you wait", "While you wait: the answer may change the schema.")
        self.answered(held)
        self.resumed(held)
        delivered = native_handoffs.delivered_of(held.control, held.resumed)
        self.assertEqual(conversation.message_ids(delivered["conversation"]), [message_id])
        self.assertIsNotNone(delivered.get("continuation"))
        self.assertNotIn("conversation", native_handoffs.delivered_of(held.control, held.attempt_id))
        # The resumed turn's prompt carries the message, as another team's, under the conversation's renderer.
        self.assertEqual(self.turn(held.control, "implementation", held.resumed, held.resumed_roots,
                                   edits={"harness.py": "print('the finished harness')\n"}), 0)
        self.assertIn("While you wait: the answer may change the schema.", self.prompts[-1])
        self.assertIn("NOT owner guidance", self.prompts[-1])
        self.assertIn(conversation.render(delivered["conversation"]), self.prompts[-1])

    def test_a_message_arriving_mid_turn_continues_the_same_session_with_it_inline(self):
        import claude_agent
        authority = self.authority()
        held = self.started()
        self.assertNotIn("conversation", native_handoffs.delivered_of(held.control, held.attempt_id))
        original, calls, arrived = self.provider, [], []

        def provider(*args, **kwargs):
            invoke = original(*args, **kwargs)

            def run(argv, **options):
                done = invoke(argv, **options)
                if argv[0] == claude_agent.PROVIDER_PROGRAM:
                    calls.append(list(argv))
                    # The provider's result record names its session, as a real one does (the seam writes none).
                    os.write(options["stdout"], json.dumps(dict(type="result", subtype="success", is_error=False,
                                                                session_id="session-mail")).encode())
                    if not arrived:
                        # THE MESSAGE ARRIVES WHILE THE TURN RUNS, after the provider wrote its response (so the turn
                        # did not account for it): alpha sends, beta records it, the manager's inbox tick publishes
                        # it into this attempt's exchange.
                        arrived.append(self.arrive(authority, "Mid-turn", "Mid-turn: also log the totals."))
                        held.composed._inbox_tick()
                return done
            return run
        with mock.patch.object(self, "provider", provider):
            self.assertEqual(self.turn(held.control, "implementation", held.attempt_id, held.roots,
                                       edits={"harness.py": "print('mail delivered')\n"}), 0)
        self.assertEqual(len(calls), 2, calls)
        self.assertNotIn("Mid-turn: also log the totals.", calls[0][-1])
        # The harness catch-up resumes THE SAME SESSION with the message inline.
        self.assertEqual(calls[1][calls[1].index("--resume") + 1], "session-mail")
        self.assertIn("Mid-turn: also log the totals.", calls[1][-1])
        self.assertIn(arrived[0], calls[1][-1])


class UrgentReplacement(running.Posting, unittest.TestCase):
    """Plan 3.4 "Urgent" over the installed, serving receiver: the owner cancels the running Run and replaces it, and
    the replacement's first attempt is delivered the message at launch."""

    installed = running.EveryOfferedExitRuns.installed
    run_exit = running.EveryOfferedExitRuns.run_exit
    status = running.EveryOfferedExitRuns.status

    def test_an_urgent_message_is_delivered_by_cancel_then_replace_run(self):
        from baton_v12.job_manager import job_words
        case, held = self.installed()
        # Alpha's instance is installed after the receiver, so both teams' `mail` commands share its HOME.
        _, alpha = sending_instance(self)
        run_mail(case.selector, "setup", "--team", "beta", "--project", case.creation_project)
        started = case.driven(held, case.job)
        self.assertNotIn("conversation", native_handoffs.delivered_of(held["control"], started["attempt_id"]))
        # THE URGENT MESSAGE, about the running Job, arrives on its Job through beta's own `mail receive`.
        _, urgent, _ = alpha.send("beta", "Stop: wrong API", "Urgent: the v1 API is withdrawn; use v2.",
                                  "--regarding", "beta/" + self.work)
        said = run_mail(case.selector, "receive")
        self.assertIn(urgent + "  recorded  from alpha on Job ", said)
        self.assertIn("which it is regarding (thread opened)", said)
        thread = alpha.envelope(mail.SENT, urgent)["thread_id"]
        with Authority.open_readonly(case.owned["authority_store"]) as authority:
            self.assertEqual(authority.work_of_thread(mail.thread_name(thread)), [self.work])
        # THE OWNER CANCELS THE RUNNING RUN, then replaces it.
        self.run_exit(dict(command=["baton"] + job_words.cancel_run(self.work, case.job, case.selector,
                                                                    reason="<reason>")))
        case.ticked(held, rounds=3)
        successor = json.loads(self.run_exit(mail_delivery.replace_exit(case.job, self.work, case.selector)))["run_id"]
        self.assertNotEqual(successor, case.job)
        new = case.driven(held, successor)
        delivered = native_handoffs.delivered_of(held["control"], new["attempt_id"])
        self.assertEqual(conversation.message_ids(delivered["conversation"]), [urgent])
        [threaded] = delivered["conversation"]["threads"]
        self.assertEqual(threaded["team"], "alpha")
        self.assertIn("Urgent: the v1 API is withdrawn; use v2.", conversation.render(delivered["conversation"]))
        # M4 DISPLAY over the serving receiver: the message is new for us on the Job of the replacement Run, whose
        # Messages tab says its first attempt got it at launch.
        seen = Display(self, case.selector)
        self.assertEqual(seen.member, member("beta", for_us=1, jobs=1))
        self.assertEqual(seen.line(), "team beta; 1 for us in 1 Job; 0 waiting for other teams")
        self.assertEqual((seen.mail_of(self.work), seen.rows()["B"]), (dict(total=1, new=1, waiting=0), ("1/1", True)))
        self.assertEqual(seen.for_us(), ["B"])
        shown = seen.messages("B")
        self.assertIn("[1 Phases][2 Messages 1/1]", shown)
        self.assertEqual(sum("mail from alpha · message " + urgent + " · thread " + thread + " · for us — delivered to 1" in line
                             for line in shown), 1, shown)
        # The cancelled Run owes no mail: its message was delivered by its replacement.
        run, actions = self.status(case.job)
        self.assertNotIn("mail", run)
        self.assertEqual([one for one in actions if one["phase"] == "mail"], [])


if __name__ == "__main__":
    unittest.main()
