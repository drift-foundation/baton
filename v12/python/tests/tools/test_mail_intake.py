"""092 M2: receiving mail -- intake, routing, one-transaction recording and the reserved thread names.

The fixture of `test_mail_send` (one really installed instance, its real Authority and owner authentication, HOME and
XDG_CONFIG_HOME under the case's root). Another team's messages are envelopes composed by the one format owner
(`mail.envelope`) and published into this team's `new/` exactly as its `mail send` would. A move is the real
`job export` and `job load` into a second fixture instance under the case's root. No live mail between real
instances, no provider, engine or Docker.
"""
import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

from baton_v12 import mail
from baton_v12.authority import Authority
from baton_v12.authority.identity import derived
from tools import instance, job_capture_command, mail_command, mail_intake, project_catalog, stack_command
from tests.tools import test_mail_send


class IntakeCase(test_mail_send.MailCase):
    def setUp(self):
        super().setUp()
        self.set_up()
        self.box = self.other_team()
        self.owner = project_catalog._authenticate(instance.read(self.selector), self.selector)

    def arrive(self, subject="Export format", body="Which version reads the export?", *, thread=None, replies=(),
               regarding=(), closes=False, team="other", to="ours", at="2026-12-23T11:00:00.000Z", box=None,
               message_id=None):
        """One message from `team`, published into this team's new/ as its `mail send` publishes it."""
        document = mail.envelope(message_id=message_id or str(uuid4()), thread_id=thread or str(uuid4()), in_reply_to=list(replies),
                                 sender=team, sender_job="W77", receiver=to, subject=subject,
                                 regarding=[dict(team=one[0], job=one[1]) for one in regarding], closes=closes,
                                 created_at=at, body=body, team_name=mail_command._team_name)
        self.assertTrue(mail.publish(box or self.mine(), document["message_id"], mail.canonical(document)))
        return document

    def receive(self, selector=None):
        out = io.StringIO()
        code = mail_command.main(["receive", "--instance", selector or self.selector], stream=out,
                                 clock=lambda: "2026-12-23T12:00:00.000Z")
        self.assertEqual(code, 0)
        return out.getvalue()

    def mail_jobs(self, store=None):
        with Authority.open_readonly(store or self.owned["authority_store"]) as authority:
            return sorted(authority.works_with_labels(all_of=("mail",)))

    def posts(self, work, thread_id, store=None):
        with Authority.open_readonly(store or self.owned["authority_store"]) as authority:
            return authority.work_discussion(work, mail.thread_name(thread_id))["posts"]

    def rows(self, work, thread_id, store=None):
        return [mail.post_record(mail.thread_name(thread_id), one["body"]) for one in self.posts(work, thread_id, store)]

    def local_job(self, title="Export v3"):
        with Authority.open(self.owned["authority_store"]) as authority:
            project, source = job_capture_command.select_project(authority, self.owner, self.creation_project)
            work = authority.capture_work(self.owner, project_uuid=project, source=source, display_name=title,
                                          objective="Ship it", operation_id=str(uuid4()))["work_id"]
            return work, authority.work_display_id(work)

    def close(self, work):
        with Authority.open(self.owned["authority_store"]) as authority:
            authority._core.close(work, operation_id=str(uuid4()), outcome="cancelled", rationale="owner: done",
                                  actor=self.owner.participant)

    def where(self, document):
        """The Job holding the `in` record of `document`, and how many such records exist anywhere."""
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            name = mail.thread_name(document["thread_id"])
            held = [work for work in authority.work_of_thread(name)
                    for post in authority.work_discussion(work, name)["posts"]
                    if (mail.post_record(name, post["body"]) or {}).get("message_id") == document["message_id"]]
        return held

    def settled(self, document, directory="done"):
        self.assertEqual(mail.entries(self.mine(), "new"), [])
        self.assertIn(document["message_id"], mail.entries(self.mine(), directory))


class Routing(IntakeCase):
    def test_a_first_message_captures_a_parked_mail_later_job_titled_with_its_subject(self):
        document = self.arrive()
        said = self.receive()
        (work,) = self.mail_jobs()
        held, capture, row = self.discussion(work)
        self.assertEqual((capture["display_name"], capture["labels"], row["phase"]),
                         ("Export format", ["later", "mail"], "parked"))
        self.assertEqual(capture["objective"], mail.objective(document))
        self.assertEqual([one["thread"] for one in held["threads"]], [mail.thread_name(document["thread_id"])])
        (record,) = self.rows(work, document["thread_id"])
        self.assertEqual((record["dir"], record["team"], record["message_id"]), ("in", "other", document["message_id"]))
        self.assertIn("recorded  from other on new parked Job", said)
        self.settled(document)
        self.assertIn("no message waits for team ours", self.receive())
        self.assertEqual(self.mail_jobs(), [work])

    def test_a_later_message_and_a_reply_to_our_send_go_to_the_job_holding_the_thread(self):
        first = self.arrive()
        self.receive()
        (work,) = self.mail_jobs()
        later = self.arrive(body="And the schema?", thread=first["thread_id"])
        self.assertIn("which holds the thread", self.receive())
        self.assertEqual([one["message_id"] for one in self.rows(work, first["thread_id"])],
                         [first["message_id"], later["message_id"]])
        # Our own send captures its Job; the other team's answer in that thread comes back to it (`--job` attach).
        request, _ = self.send("--body", "A question of ours")
        ours = mail.parse_envelope(self.file(self.box, "new", derived(request, "mail") + ".json"), mail_command._team_name)
        answer = self.arrive(body="Our answer", thread=ours["thread_id"], replies=[ours["message_id"]])
        self.receive()
        self.assertEqual([(one["dir"], one["message_id"]) for one in self.rows(ours["from"]["job"], ours["thread_id"])],
                         [("out", ours["message_id"]), ("in", answer["message_id"])])
        self.assertEqual(len(self.mail_jobs()), 2)

    def test_regarding_attaches_to_the_one_open_local_job(self):
        work, shown = self.local_job()
        document = self.arrive(regarding=[("ours", shown), ("other", "W9")])
        self.assertIn("which it is regarding", self.receive())
        self.assertEqual(self.where(document), [work])
        self.assertEqual(self.mail_jobs(), [], "attached: no new Job")
        # Two local Jobs named: nobody guesses; a new parked Job.
        second, shown_second = self.local_job("Another")
        both = self.arrive(regarding=[("ours", shown), ("ours", shown_second)])
        self.receive()
        self.assertEqual(self.where(both), self.mail_jobs())
        # Closed Jobs are not counted (review 09N r1 #2, #7): regarding only a closed Job captures a new Job whose
        # objective is the rendered first message; one open and one closed Job attach to the open one.
        self.close(second)
        late = self.arrive(regarding=[("ours", shown_second)])
        self.assertIn("on new parked Job", self.receive())
        (fresh,) = self.where(late)
        self.assertNotEqual(fresh, second)
        self.assertEqual(self.discussion(fresh)[1]["objective"], mail.objective(late))
        mixed = self.arrive(regarding=[("ours", shown_second), ("ours", shown)])
        self.assertIn("which it is regarding", self.receive())
        self.assertEqual(self.where(mixed), [work])

    def test_a_closed_holder_continues_on_a_new_job_with_the_whole_history_copied(self):
        first = self.arrive(at="2026-12-23T09:00:00.000Z")
        self.receive()
        (work,) = self.mail_jobs()
        self.send("--body", "Version 3", "--job", work, "--reply-to", first["message_id"])
        before = self.posts(work, first["thread_id"])
        self.close(work)
        later = self.arrive(body="Thanks; one more thing", thread=first["thread_id"])
        said = self.receive()
        self.assertIn("continuing closed Job", said)
        self.assertIn("(2 earlier messages copied)", said)
        (continued,) = self.where(later)
        self.assertNotEqual(continued, work)
        held, capture, row = self.discussion(continued)
        self.assertEqual((capture["display_name"], capture["labels"], row["status"]), ("Export format", ["later", "mail"],
                                                                                      "open"))
        self.assertIn("closed Job " + self.discussion(work)[0]["display_id"], capture["objective"])
        copied = self.posts(continued, first["thread_id"])
        self.assertEqual([(one["body"], one["author"], one["recorded_at"]) for one in copied[:2]],
                         [(one["body"], one["author"], one["recorded_at"]) for one in before])
        self.assertEqual(mail.post_record(copied[2]["thread"], copied[2]["body"])["message_id"], later["message_id"])
        self.assertEqual(self.posts(work, first["thread_id"]), before, "the closed Job takes nothing")
        # The thread now has one open holder: the next message goes there, nothing is copied again.
        again = self.arrive(body="Last", thread=first["thread_id"])
        self.assertIn("which holds the thread", self.receive())
        self.assertEqual(self.where(again), [continued])
        self.assertEqual(len(self.posts(continued, first["thread_id"])), 4)

    def test_a_closing_message_then_a_later_one_reopens_the_thread(self):
        first = self.arrive()
        shut = self.arrive(body="Done here", thread=first["thread_id"], closes=True)
        self.receive()
        (work,) = self.mail_jobs()
        self.assertTrue(mail.turn(self.rows(work, first["thread_id"]))["closed"])
        reopened = self.arrive(body="Sorry, one more", thread=first["thread_id"])
        self.receive()
        self.assertEqual(self.where(reopened), [work], "an open holder takes it after `closes`")
        state = mail.turn(self.rows(work, first["thread_id"]))
        self.assertEqual((state["closed"], state["reopened_by"]), (False, reopened["message_id"]))
        self.assertIn(shut["message_id"], state["for_us"])

    def test_five_questions_and_one_reply_covering_four(self):
        first = self.arrive(subject="Five questions", body="Q1")
        # Published in one moment, in another order than their ids: recorded in the order they were written.
        questions = [first] + [self.arrive(subject="Five questions", body="Q" + str(number), thread=first["thread_id"],
                                           at="2026-12-23T11:00:0" + str(number) + ".000Z") for number in range(2, 6)]
        self.receive()
        (work,) = self.mail_jobs()
        ids = [one["message_id"] for one in questions]
        self.assertEqual(mail.turn(self.rows(work, first["thread_id"]))["for_us"], ids)
        request, _ = self.send("--body", "Answers to 1-4", "--job", work, *[word for one in ids[:4]
                                                                          for word in ("--reply-to", one)])
        reply = mail.parse_envelope(self.file(self.box, "new", derived(request, "mail") + ".json"), mail_command._team_name)
        self.assertEqual((reply["thread_id"], reply["in_reply_to"]), (first["thread_id"], ids[:4]))
        state = mail.turn(self.rows(work, first["thread_id"]))
        self.assertEqual((state["for_us"], state["waiting"], state["closed"]), ([ids[4]], [reply["message_id"]], False))
        self.assertEqual(self.mail_jobs(), [work])


class Recording(IntakeCase):
    FAULTS = (("Authority.capture_work", "new"), ("Authority.open_work_thread", "new"),
              ("Authority.post_work_discussion", "new"), ("Authority.post_work_discussion", "continued"),
              ("mail.settle", "new"), ("Authority.work_of_thread", "new"))

    def test_an_injected_fault_at_every_step_gives_one_job_and_one_post(self):
        for target, route in self.FAULTS:
            with self.subTest(target=target, route=route):
                if route == "continued":
                    held = self.arrive(subject="Held " + target)
                    self.receive()
                    (holder,) = self.where(held)
                    self.close(holder)
                    document = self.arrive(subject="Held " + target, thread=held["thread_id"])
                else:
                    document = self.arrive(subject="Fault at " + target)
                owner, name = target.split(".")
                place = Authority if owner == "Authority" else mail
                real = getattr(place, name)
                calls = []

                def failing(*args, **kwargs):
                    calls.append(1)
                    if name == "settle" and args[2] != mail.DONE:
                        return real(*args, **kwargs)
                    if (route == "continued" and name == "post_work_discussion"
                            and not kwargs.get("recorded")):
                        return real(*args, **kwargs)  # fail on a copied post only
                    raise OSError(5, "injected at " + target)
                jobs = len(self.mail_jobs())
                with mock.patch.object(place, name, failing):
                    with self.assertRaises(OSError):
                        self.receive()
                self.assertTrue(calls)
                committed = name == "settle"
                self.assertEqual(len(self.where(document)), 1 if committed else 0)
                self.assertIn(document["message_id"], mail.entries(self.mine(), "new"))
                said = self.receive()
                self.assertIn("already recorded" if committed else "recorded  from other", said)
                (work,) = self.where(document)
                self.assertEqual(len(self.mail_jobs()), jobs + 1)
                self.assertEqual(self.discussion(work)[1]["display_name"], document["subject"])
                self.settled(document)

    def test_an_interruption_across_export_and_load_gives_one_job_and_one_post(self):
        # Recorded in its transaction, stopped before its file moved to done/.
        recorded = self.arrive(subject="Recorded before the move", message_id="00000000-0000-4000-8000-000000000001")
        real_settle = mail.settle

        def stop(mailbox, message_id, target, reason=None):
            if message_id == recorded["message_id"]:
                raise OSError(5, "stopped after the transaction")
            return real_settle(mailbox, message_id, target, reason)
        with mock.patch.object(mail, "settle", stop), self.assertRaises(OSError):
            self.receive()
        # Stopped before its transaction (it is read first): nothing of it is recorded.
        unrecorded = self.arrive(subject="Not recorded before the move", message_id="00000000-0000-4000-8000-000000000000",
                                 at="2026-12-23T10:00:00.000Z")
        with mock.patch.object(mail_intake, "record", side_effect=OSError(5, "stopped before the transaction")), \
                self.assertRaises(OSError):
            self.receive()
        (work,) = self.where(recorded)
        self.assertEqual(self.where(unrecorded), [])
        # An interrupted send too: recorded, its publication not confirmed.
        request = str(uuid4())
        with mock.patch.object(mail, "publish", side_effect=OSError(28, "No space left on device")):
            self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Before the move",
                         "--request-id", request)
        kept = self.file(self.mine(), "outgoing", derived(request, "mail") + ".json")
        # And a send on the recorded message's Job and thread, stopped before its recording.
        early = str(uuid4())
        with self.stopped_before_recording(), self.assertRaises(OSError):
            self.send("--body", "On the Job", "--job", work, "--thread", recorded["thread_id"], request=early)
        # THE MOVE: export, a fresh instance of the same release, load; mail is set up there for the same team.
        exported = os.path.join(self.root, "moved.json")
        self.stack("job", "export", "--instance", self.selector, "--output", exported)
        document = json.loads(Path(exported).read_text())
        for job in document["jobs"]:
            job["template"] = job["template"] or "implementation-review/4"
        Path(exported).write_text(json.dumps(document, ensure_ascii=False))
        self.state = os.path.join(self.root, "moved-deployment", "instance")
        self.persisted_identity(self.config["authority_uuid"])
        self.installed(jobs=[], line_declared_base="a" * 40, canonical_target_id="target-1")
        moved = instance.layout(self.state)["instance"]
        self.stack("job", "load", "--instance", moved, "--input", exported, "--project", self.creation_project,
                   "--request-id", str(uuid4()))
        out = io.StringIO()
        self.assertEqual(mail_command.main(["setup", "--instance", moved, "--team", "ours", "--project",
                                            self.creation_project], stream=out, clock=lambda: "x"), 0)
        # Review r2 EDGE 4 (M1): the interrupted send, rerun on the new instance (no binding there), publishes the
        # kept bytes and records nothing twice.
        out = io.StringIO()
        self.assertEqual(mail_command.main(["send", "--instance", moved, "--to", "other", "--subject", "Export format",
                                            "--body", "Before the move", "--request-id", request], stream=out,
                                           clock=lambda: "2026-12-24T10:00:00.000Z"), 0)
        self.assertEqual(self.file(self.box, "new", derived(request, "mail") + ".json"), kept)
        sent = mail.parse_envelope(kept, mail_command._team_name)
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            name = mail.thread_name(sent["thread_id"])
            self.assertEqual(authority.work_of_thread(name), [sent["from"]["job"]])
            self.assertEqual(len(authority.work_discussion(sent["from"]["job"], name)["posts"]), 1)
        self.assertTrue(out.getvalue().startswith("sent message " + derived(request, "mail")), out.getvalue())
        # Review 09N r1 #9 and EDGE: retried after the move WITHOUT --job and --thread, the kept copy is not this
        # command's: refused before anything is bound, so no second holder of the thread; the exact retry replays.
        def send_moved(*argv):
            out = io.StringIO()
            code = mail_command.main(["send", "--instance", moved, "--to", "other", "--subject", "Export format",
                                      "--body", "On the Job", *argv, "--request-id", early], stream=out,
                                     clock=lambda: "2026-12-24T11:00:00.000Z")
            return code, out.getvalue()
        with self.assertRaises(Exception) as raised:
            send_moved()
        self.assertIn("differs from it: --job (the original names Job " + work, str(raised.exception))
        self.assertIn("Nothing was bound, captured or recorded", str(raised.exception))
        code, out = send_moved("--job", work, "--thread", recorded["thread_id"])
        self.assertEqual(code, 0)
        self.assertIn("recorded on Job", out)
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            name = mail.thread_name(recorded["thread_id"])
            self.assertEqual(authority.work_of_thread(name), [work])
            self.assertEqual([mail.post_record(name, one["body"])["dir"] for one in
                              authority.work_discussion(work, name)["posts"]], ["in", "out"])
        said = self.receive(moved)
        store = self.owned["authority_store"]
        self.assertIn(recorded["message_id"] + "  already  already recorded on Job", said)
        self.assertIn(unrecorded["message_id"] + "  recorded  from other on new parked Job", said)
        with Authority.open_readonly(store) as authority:
            for one in (recorded, unrecorded):
                name = mail.thread_name(one["thread_id"])
                holders = authority.work_of_thread(name)
                self.assertEqual(len(holders), 1, one["subject"])
                self.assertEqual([mail.post_record(name, post["body"])["message_id"] for post in authority.work_discussion(
                    holders[0], name)["posts"] if mail.post_record(name, post["body"])["dir"] == "in"], [one["message_id"]])
            self.assertEqual(authority.work_of_thread(mail.thread_name(recorded["thread_id"])), [work])
        self.assertEqual(sorted(mail.entries(self.mine(), "done")),
                         sorted([recorded["message_id"], unrecorded["message_id"]]))

    def stack(self, *argv, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(list(argv))
        self.assertEqual(code, expected, (out.getvalue(), err.getvalue()))
        return out.getvalue(), err.getvalue()

    def test_a_bad_message_goes_to_bad_with_its_reason_and_records_nothing(self):
        wrong = self.arrive(to="other")
        renamed = mail.envelope(**dict(message_id=str(uuid4()), thread_id=str(uuid4()), in_reply_to=[], sender="other",
                                       sender_job=None, receiver="ours", subject="S", regarding=[], closes=False,
                                       created_at="2026-12-23T11:00:00.000Z", body="b",
                                       team_name=mail_command._team_name))
        named = str(uuid4())
        mail.publish(self.mine(), named, mail.canonical(renamed))
        garbage = str(uuid4())
        mail.publish(self.mine(), garbage, b"{not json")
        nested = str(uuid4())
        mail.publish(self.mine(), nested, b"[" * 20001)
        said = self.receive()
        self.assertEqual(said.count("  bad  "), 4, said)
        self.assertIn("nests deeper than any mail document", Path(self.mine(), "bad", nested + ".reason").read_text())
        reasons = {one: Path(self.mine(), "bad", one + ".reason").read_text()
                   for one in (wrong["message_id"], named, garbage)}
        self.assertIn("addressed to team other, not this team (ours)", reasons[wrong["message_id"]])
        self.assertIn("a message file is named by its own id", reasons[named])
        self.assertIn("not valid UTF-8 JSON", reasons[garbage])
        self.assertEqual(mail.entries(self.mine(), "new"), [])
        self.assertEqual(self.mail_jobs(), [])
        # A second copy of a received id: `Identities.test_rule_2_...`.


class Identities(IntakeCase):
    """The copilot's three rules (2026-12-23), one table each, every field changed after a simulated move: the
    request binding lost (`owner_request.matched` answers None, as a new Authority does) while the mailbox, the
    kept envelopes and the records stay."""

    def moved(self):
        from tools import owner_request
        return mock.patch.object(owner_request, "matched", lambda *args, **kwargs: None)

    def test_rule_1_a_retried_send_reproduces_its_kept_envelope_or_is_refused_before_binding(self):
        from tools import owner_request
        question = self.arrive()
        self.receive()
        (work,) = self.mail_jobs()
        other, _ = self.local_job("Another")
        request = str(uuid4())
        original = ["--to", "other", "--subject", "Export format", "--body", "Version 3", "--job", work, "--reply-to",
                    question["message_id"], "--regarding", "other/W9"]
        with self.stopped_before_recording(), self.assertRaises(OSError):
            self.run_mail("send", *original, "--request-id", request)
        thread = question["thread_id"]
        same = dict(enumerate(original))

        def changed(**members):
            words = ["--to", members.get("to", "other"), "--subject", members.get("subject", "Export format"),
                     "--body", members.get("body", "Version 3")]
            if members.get("job", work) is not None:
                words += ["--job", members.get("job", work)]
            for flag in ("thread", "reply_to"):
                if members.get(flag) is not None:
                    words += ["--" + flag.replace("_", "-"), members[flag]]
            if "reply_to" not in members and "thread" not in members and members.get("job", work) == work:
                words += ["--reply-to", question["message_id"]]
            words += ["--regarding", members.get("regarding", "other/W9")]
            return words + (["--closes"] if members.get("closes") else [])
        self.assertEqual(changed(), [same[number] for number in range(len(original))])
        table = (("job omitted", dict(job=None), "--job (the original names Job " + work + "; this command captures"),
                 ("another job", dict(job=other), "--job (the original names Job " + work + "; this command names Job "
                  + other),
                 ("default thread", dict(reply_to=None), "--thread (the original '" + thread + "'"),
                 ("reply-to dropped", dict(thread=thread, reply_to=None), "--reply-to (the original ['"
                  + question["message_id"] + "'], this command []"),
                 ("regarding", dict(regarding="other/W1"), "--regarding (the original"),
                 ("subject", dict(subject="Another subject"), "--subject (the original 'Export format'"),
                 ("body", dict(body="Version 4"), "the body (the original is 9 bytes"),
                 ("receiver", dict(to="ours"), "--to (the original 'other'"),
                 ("closes", dict(closes=True), "--closes (the original False"))
        for label, members, expected in table:
            with self.subTest(field=label):
                with self.moved(), mock.patch.object(owner_request, "bound",
                                                     side_effect=AssertionError("bound before comparing")):
                    refusal = self.refused("send", *changed(**members), "--request-id", request)
                self.assertIn("already composed message " + derived(request, "mail"), str(refusal))
                self.assertIn(expected, str(refusal))
                self.assertIn("Nothing was bound, captured or recorded", str(refusal))
                self.assertEqual(refusal.exits[0]["command"][refusal.exits[0]["command"].index("--job") + 1], work)
        self.assertEqual(self.mail_jobs(), [work], "nothing captured")
        # The exact retry replays the kept envelope: one post on the Job, published once.
        with self.moved():
            self.run_mail("send", *original, "--request-id", request)
        self.assertEqual(self.file(self.box, "new", derived(request, "mail") + ".json"),
                         self.file(self.mine(), "sent", derived(request, "mail") + ".json"))
        self.assertEqual([one["dir"] for one in self.rows(work, thread)], ["in", "out"])
        # Review 09N r2 #9: `--job J` with its default thread, retried after the move without `--job`.
        default = str(uuid4())
        with self.stopped_before_recording(), self.assertRaises(OSError):
            self.send("--body", "A new topic", "--job", work, request=default)
        with self.moved():
            refusal = self.refused("send", "--to", "other", "--subject", "Export format", "--body", "A new topic",
                                   "--request-id", default)
        self.assertIn("--job (the original names Job " + work + "; this command captures a new Job)", str(refusal))
        self.assertEqual(self.mail_jobs(), [work])
        # Review 09N r3 EDGE: the original command it prints names the default thread by omitting --thread (that
        # thread does not exist yet), and that command reaches binding and sends.
        original = refusal.exits[0]["command"]
        self.assertNotIn("--thread", original)
        with self.moved():
            self.assertEqual(mail_command.main(original[original.index("send"):], stream=io.StringIO(),
                                               clock=lambda: "2026-12-24T10:00:00.000Z"), 0)
        self.assertEqual(len(self.rows(work, derived(default, "thread"))), 1)

    def test_rule_1_an_exact_retry_after_a_move_is_idempotent_any_number_of_times(self):
        """Review 09N r3 #9: after a move to another Authority prefix the first exact retry binds the kept
        envelope's sender Job id, so the second and third compose the same bytes instead of recomputing it."""
        from tools import owner_request
        request = str(uuid4())
        with self.stopped_before_recording(), self.assertRaises(OSError):
            self.send("--body", "Captured before the move", request=request)
        kept = self.file(self.mine(), "outgoing", derived(request, "mail") + ".json")
        moved_prefix = lambda authority, operation: "ffffffff" + job_capture_command.work_number(operation)
        lost = [True]
        matched = owner_request.matched

        def once_lost(*args, **kwargs):
            if lost[0]:
                lost[0] = False
                return None
            return matched(*args, **kwargs)
        with mock.patch.object(job_capture_command, "_work_of", moved_prefix), \
                mock.patch.object(owner_request, "matched", once_lost):
            for number in range(3):
                with self.subTest(retry=number + 1):
                    _, said = self.send("--body", "Captured before the move", request=request,
                                        at="2026-12-24T1" + str(number) + ":00:00.000Z")
                    self.assertIn(("sent" if number == 0 else "already sent") + " message " + derived(request, "mail"),
                                  said)
        self.assertEqual(self.file(self.box, "new", derived(request, "mail") + ".json"), kept)
        sent = mail.parse_envelope(kept, mail_command._team_name)
        self.assertEqual(len(self.rows(sent["from"]["job"], sent["thread_id"])), 1)

    def test_rule_2_a_message_id_names_one_message_whatever_its_thread(self):
        first = self.arrive(regarding=[("ours", "W5")], replies=[str(uuid4())])
        self.receive()
        (work,) = self.mail_jobs()
        kept = self.file(self.mine(), "done", first["message_id"] + ".json")
        table = (("thread", dict(thread_id=str(uuid4()))), ("regarding", dict(regarding=[])),
                 ("from", dict({"from": dict(team="other", job="W78")})), ("body", dict(body="Other text")),
                 ("subject", dict(subject="Other subject")), ("in_reply_to", dict(in_reply_to=[])))
        for member, change in table:
            with self.subTest(member=member):
                copy = dict(first, **change)
                mail.publish(self.mine(), first["message_id"], mail.canonical(copy))
                with mock.patch.object(Authority, "owner_request", side_effect=AssertionError("binding asked")):
                    said = self.receive()
                self.assertIn("  bad  message " + first["message_id"] + " was already received", said)
                self.assertIn("it differs in " + member, said)
                self.assertEqual(self.file(self.mine(), "done", first["message_id"] + ".json"), kept)
                self.assertEqual(self.mail_jobs(), [work])
                self.assertEqual(len(self.where(first)), 1)
        # The same message again is only "already".
        mail.publish(self.mine(), first["message_id"], kept)
        self.assertIn("already received (done/ holds the same message)", self.receive())
        # Recorded, stopped before done/: a changed copy is found by the post and kept out.
        second = self.arrive(body="Second", at="2026-12-23T12:00:00.000Z")
        with mock.patch.object(mail, "settle", side_effect=OSError(5, "stopped")), self.assertRaises(OSError):
            self.receive()
        os.unlink(os.path.join(self.mine(), "new", second["message_id"] + ".json"))
        mail.publish(self.mine(), second["message_id"], mail.canonical(dict(second, body="Changed")))
        self.assertIn("the first copy is kept: its post on Job", self.receive())
        self.assertEqual(len(self.where(second)), 1)

    def test_rule_3_ownership_is_positive(self):
        document = self.arrive()
        config = mail_command.configured(self.state)
        place = mail_command.registry_place(config, "ours")
        os.unlink(place)
        deployment = instance.layout(self.state)["deployment"]
        with mock.patch.object(mail, "entries", side_effect=AssertionError("the mailbox was read")):
            self.assertFalse(mail_intake.pending(deployment))
        for argv in (("receive",), ("send", "--to", "other", "--subject", "S", "--body", "b", "--request-id",
                                    str(uuid4()))):
            with self.subTest(verb=argv[0]):
                refusal = self.refused(*argv)
                self.assertIn("team ours has no registry entry", str(refusal))
                self.assertEqual(refusal.exits[-1]["command"][-6:], ["--instance", self.selector, "--team", "ours",
                                                                     "--project", self.creation_project])
        said = io.StringIO()
        self.assertIsNone(mail_command.serving_registration(deployment, clock=lambda: "t", stream=said))
        self.assertIn("--team ours", said.getvalue())
        self.assertFalse(os.path.exists(place), "a manager never writes a missing entry")
        self.assertEqual(mail.entries(self.mine(), "new"), [document["message_id"]])
        self.set_up()
        self.receive()
        self.settled(document)

    def test_the_mixed_case_reserved_name_advice_names_the_conversation(self):
        work, shown = self.local_job()
        thread = str(uuid4())
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(["job", "thread", "post", shown, "--thread", "Mail-" + thread.upper(), "--body",
                                      "x", "--instance", self.selector, "--request-id", str(uuid4())])
        self.assertEqual(code, 2)
        self.assertIn("--thread " + thread, err.getvalue())


class Manager(IntakeCase):
    def deployment(self):
        return instance.layout(self.state)["deployment"]

    def test_the_manager_records_waiting_mail_and_settles_an_interrupted_send(self):
        deployment = self.deployment()
        self.assertFalse(mail_intake.pending(deployment))
        document = self.arrive()
        self.assertTrue(mail_intake.pending(deployment))
        said = io.StringIO()
        results = mail_intake.serving_intake(deployment, clock=lambda: "2026-12-23T12:00:00.000Z", stream=said)
        self.assertEqual([(kind, state) for kind, _, state, _ in results], [("in", "recorded")])
        self.assertEqual(said.getvalue(), "")
        self.settled(document)
        self.assertFalse(mail_intake.pending(deployment))
        # A send stopped before its publication: "publication not confirmed" until the manager publishes it, once
        # the copy is older than a running send's.
        request = str(uuid4())
        with mock.patch.object(mail, "publish", side_effect=OSError(28, "No space left on device")):
            self.refused("send", "--to", "other", "--subject", "Export format", "--body", "Late", "--request-id", request)
        message_id = derived(request, "mail")
        self.assertFalse(mail_intake.pending(deployment), "a running send's copy is its own")
        import time
        later = time.time() + mail_intake.SETTLE_AFTER_SECONDS + 1
        self.assertTrue(mail_intake.pending(deployment, now=later))
        with mock.patch.object(mail_intake.time, "time", lambda: later):
            results = mail_intake.serving_intake(deployment, clock=lambda: "2026-12-23T12:00:00.000Z", stream=said)
        self.assertEqual([(kind, one, state) for kind, one, state, _ in results], [("out", message_id, "published")])
        self.assertEqual(mail.entries(self.mine(), "sent"), [message_id])
        self.assertIsNotNone(self.file(self.box, "new", message_id + ".json"))
        # A copy never recorded (its send stopped before recording) is left to its own rerun.
        unrecorded = str(uuid4())
        with self.stopped_before_recording(), self.assertRaises(OSError):
            self.send("--body", "Unrecorded", request=unrecorded)
        with mock.patch.object(mail_intake.time, "time", lambda: later):
            self.assertEqual(mail_intake.serving_intake(deployment, clock=lambda: "t", stream=said), [])
        self.assertEqual(mail.entries(self.mine(), "outgoing"), [derived(unrecorded, "mail")])
        # The hourly refresh rewrites the registry entry, seen now.
        stale = time.time() + mail_intake.REFRESH_SECONDS + 1
        with mock.patch.object(mail_intake.time, "time", lambda: stale):
            self.assertTrue(mail_intake.pending(deployment, now=stale))
            results = mail_intake.serving_intake(deployment, clock=lambda: "2026-12-24T12:00:00.000Z", stream=said)
        self.assertIn(("registry", "ours", "refreshed"), [(kind, one, state) for kind, one, state, _ in results])
        self.assertEqual(json.loads(Path(self.config_root, "mail", "registry", "ours.json").read_bytes())["seen_at"],
                         "2026-12-24T12:00:00.000Z")

    def test_the_command_and_the_manager_never_read_new_at_once(self):
        document = self.arrive()
        held = mail.locked(self.mine())
        try:
            self.assertIsNone(mail_intake.serving_intake(self.deployment(), clock=lambda: "t"),
                              "the manager skips this round")
            self.assertEqual(mail.entries(self.mine(), "new"), [document["message_id"]])
            with self.assertRaises(mail.Locked):
                mail_intake.run(self.selector, clock=lambda: "t", wait=False)
        finally:
            os.close(held)
        self.receive()
        self.settled(document)

    def test_an_instance_that_does_not_own_its_team_never_scans(self):
        document = self.arrive()
        with mock.patch.object(instance, "team_notice", lambda document: "retired: the team name ours names X"):
            # Review 09N r1 C-a: ownership is checked before the mailbox is read.
            with mock.patch.object(mail, "entries", side_effect=AssertionError("the mailbox was read")):
                self.assertFalse(mail_intake.pending(self.deployment()))
            refusal = self.refused("receive")
            self.assertIn("does not own team", str(refusal))
            self.assertEqual(refusal.exits[0]["command"][-3:], ["receive", "--instance", mail_command.owning_instance(
                instance.read(self.selector))])
        self.assertEqual(mail.entries(self.mine(), "new"), [document["message_id"]])

    def test_a_refused_capture_keeps_the_message_and_names_the_fix(self):
        first = self.arrive()
        self.receive()
        (work,) = self.mail_jobs()
        config = mail_command.configured(self.state)
        mail.write_document(mail_command.config_place(self.state), dict(config, project="no-such-project"))
        document = self.arrive(subject="A new thread", at="2026-12-23T12:00:00.000Z")
        later = self.arrive(body="For the existing Job", thread=first["thread_id"], at="2026-12-23T12:01:00.000Z")
        refusal = self.refused("receive")
        self.assertIn("item(s) were left where they are", str(refusal))
        self.assertEqual(refusal.exits[0]["command"][-3:], ["receive", "--instance", self.selector])
        self.assertEqual(mail.entries(self.mine(), "new"), [document["message_id"]])
        # Review 09N r1 EDGE: a message for an existing Job needs no project and is recorded all the same.
        self.assertEqual(self.where(later), [work])
        self.assertEqual(self.mail_jobs(), [work])

    def test_a_team_taken_over_by_another_instance_is_never_read_here(self):
        """Review 09N r1 C-c: an instance set up with `mail setup --team` whose registry entry another installation
        took over neither reads the mailbox nor takes the entry back; only its own explicit `mail setup` does."""
        document = self.arrive()
        config = mail_command.configured(self.state)
        place = mail_command.registry_place(config, "ours")
        other = "/elsewhere/ours/instance.json"
        mail.write_document(place, dict(json.loads(Path(place).read_bytes()), instance=other))
        with mock.patch.object(mail, "entries", side_effect=AssertionError("the mailbox was read")):
            self.assertFalse(mail_intake.pending(self.deployment()))
        refusal = self.refused("receive")
        self.assertIn("taken over: the registry entry of team ours names the instance " + other, str(refusal))
        self.assertEqual(refusal.exits[0]["command"][-3:], ["list", "--instance", other])
        said = io.StringIO()
        self.assertIsNone(mail_command.serving_registration(self.deployment(), clock=lambda: "t", stream=said))
        self.assertIn("taken over", said.getvalue())
        self.assertEqual(json.loads(Path(place).read_bytes())["instance"], other)
        self.assertEqual(mail.entries(self.mine(), "new"), [document["message_id"]])
        self.set_up()
        self.receive()
        self.settled(document)

    def test_the_serving_loop_asks_and_runs_the_intake(self):
        """The wait loop's end-of-interval check names `mail_intake.pending`, and the answers run the intake."""
        import inspect
        from tools import job_manager
        source = inspect.getsource(job_manager._serve)
        self.assertIn("or mail_intake.pending():", source)
        self.assertLess(source.index("_answer_requests(taken, store, control"), source.index("mail_intake.serving_intake("))
        self.assertLess(source.index("mail_intake.serving_intake("), source.index("if ownership is None:"))


class ReservedThreads(IntakeCase):
    def test_job_thread_open_and_post_refuse_the_mail_names(self):
        work, shown = self.local_job()
        thread = "mail-" + str(uuid4())
        said = {}
        for verb, argv in (("open", ("job", "thread", "open", shown, "--thread", thread)),
                           ("post", ("job", "thread", "post", shown, "--thread", thread, "--body", "guidance")),
                           ("receipts", ("job", "thread", "open", shown, "--thread", "mailr-" + str(uuid4()))),
                           # Review 09N r1 C-e: judged on the canonical (lowercased) name.
                           ("upper", ("job", "thread", "open", shown, "--thread", "Mail-" + str(uuid4()))),
                           ("upper-receipts", ("job", "thread", "open", shown, "--thread", "MAILR-x"))):
            with self.subTest(verb=verb):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = stack_command.cli([*argv, "--instance", self.selector, "--request-id", str(uuid4())])
                self.assertEqual(code, 2, err.getvalue())
                said[verb] = err.getvalue()
                self.assertIn("is reserved for cross-team mail", said[verb])
                self.assertIn("mail send --instance " + self.selector + " --job " + shown, said[verb])
        self.assertIn("--thread " + thread[len("mail-"):], said["post"], "a post names the conversation it meant")
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertEqual(authority.work_discussion(work)["threads"], [])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(["job", "thread", "open", shown, "--thread", "mailing-list",
                                      "--instance", self.selector, "--request-id", str(uuid4())])
        self.assertEqual(code, 0, err.getvalue())


if __name__ == "__main__":
    unittest.main()
