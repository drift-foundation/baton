"""092 M1: the `baton.mail/1` format, the post record and its classification, and the mailbox file acts.

Pure, or files under the case's own temporary directory; no store, service, engine or provider.
"""
import json
import os
import stat
import tempfile
import unittest
from uuid import uuid4

from baton_v12 import mail
from baton_v12.authority import discussion
from tools import instance_name

TEAM = instance_name.project_name


def ids(count):
    return [str(uuid4()) for _ in range(count)]


def message(**changed):
    members = dict(message_id=str(uuid4()), thread_id=str(uuid4()), in_reply_to=[], sender="baton", sender_job=None,
                   receiver="other", subject="A question", regarding=[], closes=False,
                   created_at="2026-12-23T10:00:00.000Z", body="Can you check the export format?", team_name=TEAM)
    members.update(changed)
    return mail.envelope(**members)


class TheEnvelope(unittest.TestCase):
    def test_a_message_answers_at_most_sixteen_messages(self):
        sixteen = message(in_reply_to=ids(16))
        self.assertEqual(len(sixteen["in_reply_to"]), 16)
        self.assertEqual(mail.parse_envelope(mail.canonical(sixteen), TEAM), sixteen)
        with self.assertRaisesRegex(mail.MailRefusal, "at most 16 messages .*names 17: answer the rest in another "
                                                       "message of the same thread"):
            message(in_reply_to=ids(17))
        with self.assertRaisesRegex(mail.MailRefusal, "more than once"):
            message(in_reply_to=[ids(1)[0]] * 2)

    def test_the_body_cap_is_bytes_of_utf8_and_its_refusal_says_how_to_split(self):
        self.assertEqual(len(message(body="x" * mail.MAX_BODY_BYTES)["body"]), 14800)
        with self.assertRaises(mail.MailRefusal) as raised:
            message(body="x" * (mail.MAX_BODY_BYTES + 1))
        self.assertIn("14801 bytes of UTF-8 and a message carries at most 14800: send it as several messages in the "
                      "same thread", str(raised.exception))
        # Bytes, not characters: 4 934 three-byte characters are 14 802 bytes.
        with self.assertRaisesRegex(mail.MailRefusal, "14802 bytes"):
            message(body="€" * 4934)
        for blank in ("", "  \n"):
            with self.assertRaisesRegex(mail.MailRefusal, "nonblank"):
                message(body=blank)

    def test_the_largest_message_is_one_discussion_post(self):
        """A record line of at most 1 024 bytes, a header of at most 512 and a body of 14 800 fit the 16 384-byte post
        whatever the teams, replies and subject (DESIGN; plan 1.1)."""
        largest = message(sender="a" * 63, receiver="b" * 63, in_reply_to=ids(16), subject="é" * 180, closes=True,
                          body="y" * mail.MAX_BODY_BYTES, regarding=[{"team": "c" * 63, "job": "J" * 64}] * 1)
        for direction in ("in", "out"):
            post = mail.post_text(largest, direction)
            self.assertLessEqual(len(post.encode("utf-8")), discussion.MAX_BODY_BYTES)
            self.assertLessEqual(len(post.split("\n", 1)[0].encode("utf-8")), mail.MAX_RECORD_BYTES)
            self.assertLessEqual(len(mail.header(largest).encode("utf-8")), mail.MAX_HEADER_BYTES)
            discussion._body(post)
        with self.assertRaisesRegex(mail.MailRefusal, "at most 360: shorten it"):
            message(subject="é" * 181)

    def test_the_subject_is_one_line_of_at_most_200_characters(self):
        self.assertEqual(message(subject="s" * 200)["subject"], "s" * 200)
        for bad in ("s" * 201, "two\nlines", "", "   "):
            with self.subTest(bad=bad), self.assertRaisesRegex(mail.MailRefusal, "1-200 characters"):
                message(subject=bad)

    def test_the_member_set_is_closed_and_every_member_has_its_rule(self):
        good = message(regarding=[{"team": "other", "job": "0AB"}], sender_job="1234abcd-W7", closes=True)
        payload = mail.canonical(good)
        self.assertEqual(mail.parse_envelope(payload, TEAM), good)
        self.assertEqual(payload, mail.canonical(json.loads(payload)), "canonical bytes")
        cases = {
            "unknown": dict(good, extra=1),
            "missing": {key: value for key, value in good.items() if key != "subject"},
            "schema": dict(good, schema="baton.mail/2"),
            "message id": dict(good, message_id="not-a-uuid"),
            "uppercase id": dict(good, thread_id=good["thread_id"].upper()),
            "from": dict(good, **{"from": {"team": "baton"}}),
            "to team": dict(good, to={"team": "Not A Team"}),
            "closes": dict(good, closes=False),
            "regarding": dict(good, regarding=[{"team": "other", "job": "J"}] * 2),
            "nine regarding": dict(good, regarding=[{"team": "other", "job": "J" + str(n)} for n in range(9)]),
            "time": dict(good, created_at="2026-12-23 10:00"),
            "replies": dict(good, in_reply_to="one"),
        }
        for name, document in cases.items():
            with self.subTest(name), self.assertRaises(mail.MailRefusal):
                mail.check_envelope(document, TEAM)
        twice = payload[:-1] + b',"subject":"again"}'
        with self.assertRaisesRegex(mail.MailRefusal, "the member 'subject' appears twice"):
            mail.parse_envelope(twice, TEAM)
        for bad in (b"[]", b"\xff", b"{", b"x" * (mail.MAX_ENVELOPE_BYTES + 1)):
            with self.subTest(bad=bad[:8]), self.assertRaises(mail.MailRefusal):
                mail.parse_envelope(bad, TEAM)


class ThePostRecord(unittest.TestCase):
    def test_a_post_is_mail_only_in_a_mail_thread_with_a_valid_record(self):
        one = message(in_reply_to=ids(2), closes=True)
        thread = mail.thread_name(one["thread_id"])
        self.assertEqual(len(thread), 41)
        post = mail.post_text(one, "out")
        held = mail.post_record(thread, post)
        self.assertEqual(held, {"schema": "baton.mail-post/1", "message_id": one["message_id"],
                                "thread_id": one["thread_id"], "dir": "out", "team": "other",
                                "in_reply_to": one["in_reply_to"], "closes": True, "created_at": one["created_at"]})
        self.assertEqual(mail.post_record(thread, mail.post_text(one, "in"))["team"], "baton")
        self.assertTrue(post.split("\n", 1)[1].startswith("Subject: A question\nFrom baton to other\n\n"))
        # Owner guidance can never be read as mail, nor a record outside its own thread.
        self.assertIsNone(mail.post_record("design", post))
        self.assertIsNone(mail.post_record(mail.thread_name(str(uuid4())), post))
        self.assertIsNone(mail.post_record(thread, "Please answer them by Friday."))
        self.assertIsNone(mail.post_record(thread, post.replace('"dir":"out"', '"dir":"sideways"')))
        self.assertIsNone(mail.post_record(thread, " " + post))
        self.assertEqual(mail.records({"posts": [{"thread": thread, "body": post}, {"thread": thread, "body": "note"},
                                                 {"thread": "other", "body": post}]}), {thread: [held]})


class TheMailbox(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.root = os.path.realpath(held.name)

    def test_a_mailbox_is_private_directories_and_a_shared_or_linked_one_is_refused(self):
        box = mail.make_mailbox(os.path.join(self.root, "deep", "box"))
        for name in ("",) + mail.DIRECTORIES:
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(box, name)).st_mode), 0o700, name)
        os.chmod(os.path.join(box, "new"), 0o755)
        with self.assertRaisesRegex(mail.MailRefusal, "new is not a private directory of this user"):
            mail.check_mailbox(box)
        os.chmod(os.path.join(box, "new"), 0o700)
        os.symlink(box, os.path.join(self.root, "link"))
        with self.assertRaisesRegex(mail.MailRefusal, "is not a private directory"):
            mail.check_mailbox(os.path.join(self.root, "link"))
        with self.assertRaisesRegex(mail.MailRefusal, "does not exist"):
            mail.check_mailbox(os.path.join(self.root, "absent"))

    def test_publication_is_once_and_an_existing_name_is_never_replaced(self):
        sender, receiver = (mail.make_mailbox(os.path.join(self.root, name)) for name in ("sender", "receiver"))
        one = message()
        payload = mail.canonical(one)
        self.assertEqual(mail.persist_outgoing(sender, one["message_id"], payload), "outgoing")
        self.assertEqual(mail.held(sender, one["message_id"]), ("outgoing", payload))
        self.assertEqual(mail.entries(sender, "outgoing"), [one["message_id"]])
        self.assertTrue(mail.publish(receiver, one["message_id"], payload))
        published = os.path.join(receiver, "new", one["message_id"] + ".json")
        self.assertEqual(stat.S_IMODE(os.stat(published).st_mode), 0o600)
        before = os.stat(published)
        self.assertFalse(mail.publish(receiver, one["message_id"], b"other bytes"), "FileExistsError: already there")
        self.assertEqual((os.stat(published).st_ino, mail.read_file(published)), (before.st_ino, payload))
        self.assertEqual(mail.settle_sent(sender, one["message_id"]), "sent")
        self.assertEqual(mail.settle_sent(sender, one["message_id"]), "sent", "already moved is the same answer")
        self.assertEqual(mail.held(sender, one["message_id"]), ("sent", payload))
        self.assertEqual(mail.entries(sender, "outgoing"), [])
        self.assertEqual(os.listdir(os.path.join(receiver, "new")), [one["message_id"] + ".json"], "no staging left")
        two = message()
        self.assertEqual(mail.persist_outgoing(sender, two["message_id"], mail.canonical(two)), "outgoing")
        self.assertEqual(mail.persist_outgoing(sender, two["message_id"], mail.canonical(two)), "outgoing", "the same")
        with self.assertRaisesRegex(mail.MailRefusal, "holds other bytes; nothing was published"):
            mail.persist_outgoing(sender, two["message_id"], b"changed")
        self.assertEqual(mail.SENDER_STATE, {"outgoing": "publication not confirmed", "sent": "sent"})

    def test_the_registry_entry_and_the_configuration_are_closed_documents(self):
        entry = mail.registry_entry(team="baton", mailbox="/m/baton", instance="/i/baton/instance/instance.json",
                                    seen_at="2026-12-23T10:00:00.000Z", team_name=TEAM)
        self.assertEqual(entry["reads"], ["baton.mail/1"])
        place = mail.write_document(os.path.join(self.root, "baton.json"), entry)
        self.assertEqual(stat.S_IMODE(os.stat(place).st_mode), 0o600)
        self.assertEqual(mail.check_registry(mail.loads(mail.read_file(place), place), TEAM), entry)
        with self.assertRaises(mail.MailRefusal):
            mail.check_registry(dict(entry, extra=1), TEAM)
        with self.assertRaises(mail.MailRefusal):
            mail.check_config({"schema": mail.CONFIG_SCHEMA, "team": "baton", "registry": "relative", "mailbox": "/m",
                               "project": "p"}, TEAM)
        self.assertIsNone(mail.read_file(os.path.join(self.root, "absent.json")))


if __name__ == "__main__":
    unittest.main()
