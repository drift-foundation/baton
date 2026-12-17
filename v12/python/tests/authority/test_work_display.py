"""The compact operator-facing Work ID, and the Work's own threads and tags.

WHAT IS REAL. Every case drives a real `Authority` over its own temporary
store: real capture, real catalog, real operation journal and real replay.
There is no fake authority and no second journal. No deployment, no engine,
no provider, no network, no model.

WHAT IS PROVED, in the task's own words: each Work gets a compact unique
operator-facing Work ID when it is created; a later collision allocates another
three-character reference and never renames an existing one; the compact spelling
is accepted wherever this authority takes a Work reference and resolves by
exact match, never by prefix guessing; threads, discussion and tags belong to
the Work from capture, work by the compact ID while the Work is parked, and
none of them nominates, schedules or changes phase; and a read-only legacy store stays unchanged until a writable upgrade.
"""

import json
import os
import tempfile
import unittest
import uuid
from unittest import mock

from baton_v12.authority import Authority, Refusal, V12
from baton_v12.authority import store as store_module
from baton_v12.authority.catalog import _Owner
from baton_v12.authority import display
from baton_v12.authority import tags as work_tags

AUTHORITY = "0123456789abcdef0123456789abcdef"
NOW = "2026-12-06T12:00:00.000Z"
TEAM = "11111111-2222-4333-8444-555555555555"
PROJECT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SOURCE = "source-1"
OWNER = _Owner(authority_uuid=AUTHORITY, participant="baton.slaw",
               principal="user:slaw", uid=1000, sources=(SOURCE,))


def operation_with_decimal_prefix(prefix, fill="5"):
    """A canonical UUIDv4 whose 128-bit integer starts with these digits.

    The version and variant bits a v4 forces move the value by less than
    2**80, and the middle-digit fill keeps that perturbation from carrying or
    borrowing into the leading decimal digits -- so the spelling the display
    derivation reads starts with exactly the chosen prefix.
    """
    digits = (prefix + fill * 38)[:38]
    made = uuid.UUID(int=int(digits), version=4)
    assert str(made.int).startswith(prefix), (prefix, made.int)
    return str(made)


class DisplayCase(unittest.TestCase):
    def setUp(self):
        self._root = tempfile.TemporaryDirectory(prefix="v12-work-display-")
        self.addCleanup(self._root.cleanup)
        self.store = os.path.join(self._root.name, "authority.sqlite3")
        self.authority = Authority.create(self.store, authority_uuid=AUTHORITY,
                                          clock=lambda: NOW)
        self.addCleanup(self.authority.dispose)
        self.authority.register_team(OWNER, TEAM, "Team", operation_id=str(uuid.uuid4()))
        self.authority.register_project(OWNER, PROJECT, "Project", TEAM, SOURCE,
                                        operation_id=str(uuid.uuid4()))

    def capture(self, name, operation_id=None, labels=("backlog",)):
        return self.authority.capture_work(
            OWNER, project_uuid=PROJECT, source=SOURCE, display_name=name,
            objective="Objective of " + name, labels=labels,
            operation_id=operation_id or str(uuid.uuid4()))


class TheCompactIdIsAssignedAtCapture(DisplayCase):
    def test_capture_assigns_and_the_receipt_projection_and_replay_agree(self):
        operation = operation_with_decimal_prefix("1846")
        receipt = self.capture("A", operation)
        self.assertEqual(receipt["display_id"], "000")
        projected = self.authority.project_work(receipt["work_id"])
        self.assertEqual(projected["display_id"], receipt["display_id"])
        self.assertEqual(self.authority.work_display_id(receipt["work_id"]),
                         receipt["display_id"])
        # Exact replay returns the identical receipt, compact ID included.
        replayed = self.capture("A", operation)
        self.assertEqual(json.dumps(replayed, sort_keys=True),
                         json.dumps(receipt, sort_keys=True))

    def test_every_creation_path_assigns_one_not_only_capture(self):
        made = self.authority.create_work("01234567-W905", "impl", contract=V12,
                                          operation_id="direct-create")
        self.assertEqual(made["display_id"], "000")
        self.assertEqual(self.authority.resolve_work("000"), "01234567-W905")

    def test_shared_decimal_prefixes_get_unique_fixed_width_references(self):
        first = self.capture("A", operation_with_decimal_prefix("1846"))
        self.assertEqual(first["display_id"], "000")
        second = self.capture("B", operation_with_decimal_prefix("18467"))
        self.assertEqual(second["display_id"], "001")
        third = self.capture("C", operation_with_decimal_prefix("184677"))
        self.assertEqual(third["display_id"], "002")
        # The earlier assignments are untouched by every later arrival.
        for receipt in (first, second):
            self.assertEqual(self.authority.work_display_id(receipt["work_id"]),
                             receipt["display_id"])
        self.assertEqual(self.authority.resolve_work("000"), first["work_id"])
        self.assertEqual(self.authority.resolve_work("001"), second["work_id"])

    def test_concurrent_clients_never_share_or_rename_a_compact_id(self):
        """Two handles on one store, interleaved like two racing captures."""
        with Authority.open(self.store) as other:
            mine = [self.capture("A", operation_with_decimal_prefix("1846", "1"))]
            theirs = other.capture_work(
                OWNER, project_uuid=PROJECT, source=SOURCE, display_name="B",
                objective="Objective of B", labels=("backlog",),
                operation_id=operation_with_decimal_prefix("1846", "2"))
            mine.append(self.capture("C", operation_with_decimal_prefix("1846", "3")))
            displays = [one["display_id"] for one in (*mine, theirs)]
            self.assertEqual(len(displays), len(set(displays)))
            for receipt in (*mine, theirs):
                self.assertEqual(self.authority.work_display_id(receipt["work_id"]),
                                 receipt["display_id"])

    def test_same_decimal_as_existing_prefix_does_not_rename(self):
        taken = self.capture("A", operation_with_decimal_prefix("1846"))
        self.assertEqual(taken["display_id"], "000")
        # A Work whose ENTIRE decimal is the taken spelling cannot extend a
        # prefix; the counted suffix keeps capture working and renames nothing.
        made = self.authority.create_work("01234567-W1846", "impl", contract=V12,
                                          operation_id="exhausted-decimal")
        self.assertEqual(made["display_id"], "001")
        self.assertEqual(self.authority.resolve_work("000"), taken["work_id"])
        self.assertEqual(self.authority.resolve_work("001"), "01234567-W1846")
        self.assertEqual(self.authority.resolve_work("01234567-W1846"),
                         "01234567-W1846")

    def test_exhaustion_rolls_back_capture_instead_of_extending_or_reusing(self):
        first = self.capture("Only reference")
        with mock.patch.object(display, "ALPHABET", "0"):
            with self.assertRaisesRegex(Refusal, "space exhausted"):
                self.capture("Cannot assign", operation_with_decimal_prefix("2046"))
        self.assertEqual(self.authority.work_display_id(first["work_id"]), "000")
        # The refused creation left no receipt or Work behind; normal retry works.
        retry = self.capture("Cannot assign", operation_with_decimal_prefix("2046"))
        self.assertEqual(retry["display_id"], "001")


class Resolution(DisplayCase):
    def test_full_compact_unknown_and_malformed_references(self):
        receipt = self.capture("A", operation_with_decimal_prefix("1846"))
        self.assertEqual(self.authority.resolve_work(receipt["work_id"]),
                         receipt["work_id"])
        self.assertEqual(self.authority.resolve_work("000"), receipt["work_id"])
        with self.assertRaisesRegex(Refusal, "no Job carries the compact"):
            self.authority.resolve_work("W9999999")
        # Exact match, never prefix search: a shorter spelling of an assigned
        # ID is an unknown reference, not an abbreviation of one.
        longer = self.capture("B", operation_with_decimal_prefix("2046"))
        self.assertEqual(longer["display_id"], "001")
        with self.assertRaises(Refusal):
            self.authority.resolve_work("00")
        for malformed in ("", "1846", "W", "W01", "w1846", "work-1846", None, 7):
            with self.assertRaises(Refusal):
                self.authority.resolve_work(malformed)


class DiscussionAndTagsBelongToTheWork(DisplayCase):
    def setUp(self):
        super().setUp()
        self.receipt = self.capture("A", operation_with_decimal_prefix("1846"))
        self.compact = self.receipt["display_id"]

    def work(self):
        return self.authority.project_work(self.receipt["work_id"])

    def test_threads_posts_and_tags_by_compact_id_with_no_scheduling_effect(self):
        before = self.work()
        self.assertEqual(before["phase"], "parked")
        opened = self.authority.open_work_thread(
            OWNER, work=self.compact, thread="Main", operation_id=str(uuid.uuid4()))
        self.assertEqual((opened["work_id"], opened["thread"]),
                         (self.receipt["work_id"], "main"))
        posts = [self.authority.post_work_discussion(
            OWNER, work=self.compact, thread="main", body=body,
            operation_id=str(uuid.uuid4())) for body in ("first", "second")]
        self.assertEqual([one["seq"] for one in posts], [1, 2])
        tagged = self.authority.tag_work(OWNER, work=self.compact, key="Release",
                                         value="2026.12", operation_id=str(uuid.uuid4()))
        self.assertEqual((tagged["key"], tagged["applied"]), ("release", True))
        held = self.authority.work_discussion(self.compact)
        self.assertEqual([one["thread"] for one in held["threads"]], ["main"])
        self.assertEqual([one["body"] for one in held["posts"]], ["first", "second"])
        self.assertEqual(self.authority.work_tags(self.compact)["tags"],
                         [{"key": "release", "value": "2026.12", "at": NOW}])
        # None of it scheduled, claimed, nominated or moved the Work.
        self.assertEqual(self.work(), dict(before, display_id=before["display_id"]))
        self.assertIsNone(self.authority.work_selection(self.receipt["work_id"]))

    def test_replay_converges_across_spellings_and_posts_need_an_open_thread(self):
        with self.assertRaisesRegex(Refusal, "open it first"):
            self.authority.post_work_discussion(OWNER, work=self.compact,
                                                thread="main", body="early",
                                                operation_id=str(uuid.uuid4()))
        operation = str(uuid.uuid4())
        self.authority.open_work_thread(OWNER, work=self.compact, thread="main",
                                        operation_id=operation)
        opened = self.authority.open_work_thread(
            OWNER, work=self.receipt["work_id"], thread="main", operation_id=operation)
        self.assertEqual(opened["work_id"], self.receipt["work_id"])
        with self.assertRaisesRegex(Refusal, "already carries the thread"):
            self.authority.open_work_thread(OWNER, work=self.compact, thread="main",
                                            operation_id=str(uuid.uuid4()))
        posted = str(uuid.uuid4())
        first = self.authority.post_work_discussion(
            OWNER, work=self.compact, thread="main", body="one",
            operation_id=posted)
        again = self.authority.post_work_discussion(
            OWNER, work=self.receipt["work_id"], thread="main", body="one",
            operation_id=posted)
        self.assertEqual(first, again)
        self.assertEqual(len(self.authority.work_discussion(self.compact)["posts"]), 1)

    def test_tag_grammar_overwrite_removal_and_bounds(self):
        with self.assertRaisesRegex(Refusal, "has no '='"):
            work_tags.parse("barekey")
        with self.assertRaises(Refusal):
            work_tags.parse("bad key=x")
        with self.assertRaises(Refusal):
            work_tags.parse("key=" + "v" * (work_tags.MAX_VALUE_LENGTH + 1))
        self.authority.tag_work(OWNER, work=self.compact, key="release",
                                value="2026.11", operation_id=str(uuid.uuid4()))
        moved = self.authority.tag_work(OWNER, work=self.compact, key="release",
                                        value="2026.12", operation_id=str(uuid.uuid4()))
        self.assertTrue(moved["applied"])
        same = self.authority.tag_work(OWNER, work=self.compact, key="release",
                                       value="2026.12", operation_id=str(uuid.uuid4()))
        self.assertFalse(same["applied"])
        removed = self.authority.untag_work(OWNER, work=self.compact, key="release",
                                            operation_id=str(uuid.uuid4()))
        self.assertTrue(removed["applied"])
        absent = self.authority.untag_work(OWNER, work=self.compact, key="release",
                                           operation_id=str(uuid.uuid4()))
        self.assertFalse(absent["applied"])
        self.assertEqual(self.authority.work_tags(self.compact)["tags"], [])

    def test_owner_authentication_is_required_for_every_mutation(self):
        for act in (
            lambda: self.authority.open_work_thread(
                "baton.slaw", work=self.compact, thread="main",
                operation_id=str(uuid.uuid4())),
            lambda: self.authority.tag_work(
                "baton.slaw", work=self.compact, key="a", value="b",
                operation_id=str(uuid.uuid4())),
            lambda: self.authority.untag_work(
                "baton.slaw", work=self.compact, key="a",
                operation_id=str(uuid.uuid4())),
            lambda: self.authority.post_work_discussion(
                "baton.slaw", work=self.compact, thread="main", body="x",
                operation_id=str(uuid.uuid4())),
        ):
            with self.assertRaisesRegex(Refusal, "authenticated installed owner"):
                act()

    def test_a_closed_work_keeps_its_discussion_tags_and_compact_id(self):
        self.authority.open_work_thread(OWNER, work=self.compact, thread="main",
                                        operation_id=str(uuid.uuid4()))
        self.authority.tag_work(OWNER, work=self.compact, key="area", value="tui",
                                operation_id=str(uuid.uuid4()))
        self.authority.grant_capability("baton.slaw", "close")
        self.authority.session("baton.slaw").close(
            {"work_id": self.receipt["work_id"], "operation_id": "close-1",
             "outcome": "satisfying", "rationale": "archived"})
        self.assertEqual(self.work()["status"], "closed")
        self.assertEqual(self.authority.resolve_work(self.compact),
                         self.receipt["work_id"])
        self.assertEqual(len(self.authority.work_tags(self.compact)["tags"]), 1)
        posted = self.authority.post_work_discussion(
            OWNER, work=self.compact, thread="main", body="post-closure note",
            operation_id=str(uuid.uuid4()))
        self.assertEqual(posted["seq"], 1)


class AnEarlierProducersStore(unittest.TestCase):
    """The additive tables are absent; nothing backfills and nothing breaks."""

    def setUp(self):
        self._root = tempfile.TemporaryDirectory(prefix="v12-work-display-old-")
        self.addCleanup(self._root.cleanup)
        self.store = os.path.join(self._root.name, "authority.sqlite3")
        old_schema = store_module.SCHEMA.split(
            "CREATE TABLE IF NOT EXISTS work_display")[0]
        with mock.patch.object(store_module, "SCHEMA", old_schema):
            with Authority.create(self.store, authority_uuid=AUTHORITY,
                                  clock=lambda: NOW) as authority:
                self.made = authority.create_work("01234567-W905", "impl",
                                                  contract=V12,
                                                  operation_id="legacy-create")

    def test_legacy_works_keep_their_full_identity_and_invent_no_compact_id(self):
        self.assertNotIn("display_id", {k: v for k, v in self.made.items()
                                        if v is not None})
        with Authority.open_readonly(self.store) as authority:
            projected = authority.project_work("01234567-W905")
            self.assertIsNone(projected["display_id"])
            self.assertIsNone(authority.work_display_id("01234567-W905"))
            self.assertEqual(authority.resolve_work("01234567-W905"),
                             "01234567-W905")
            with self.assertRaisesRegex(Refusal, "earlier store keeps only"):
                authority.resolve_work("000")
            held = authority.work_discussion("01234567-W905")
            self.assertEqual((held["threads"], held["posts"]), ([], []))
            self.assertEqual(authority.work_tags("01234567-W905")["tags"], [])

    def test_interrupted_upgrade_rolls_back_schema_and_mappings(self):
        with mock.patch.object(display, "_available", return_value=iter(())):
            with self.assertRaisesRegex(Refusal, "space exhausted"):
                Authority.open(self.store)
        with Authority.open_readonly(self.store) as authority:
            self.assertIsNone(authority.work_display_id("01234567-W905"))
            self.assertEqual(authority.project_work("01234567-W905")["work_id"], "01234567-W905")
        with Authority.open(self.store) as authority:
            self.assertEqual(authority.work_display_id("01234567-W905"), "000")

    def test_writable_upgrade_assigns_legacy_and_new_works(self):
        with Authority.open(self.store) as authority:
            self.assertEqual(authority.work_display_id("01234567-W905"), "000")
            fresh = authority.create_work("01234567-W906", "impl", contract=V12,
                                          operation_id="fresh-create")
            self.assertEqual(fresh["display_id"], "001")
            self.assertEqual(authority.work_display_id("01234567-W905"), "000")
            self.assertEqual(authority.resolve_work("000"), "01234567-W905")


class TheProgressAuthorsWorkerMembershipIsBoundByTheAuthority(unittest.TestCase):
    """Job 05N review r3: the setter takes no worker set. It finds the
    deployment configuration by its own store's place, accepts it only as
    this Authority's own, and refuses every delegated author otherwise."""

    def setUp(self):
        self._root = tempfile.TemporaryDirectory(prefix="v12-work-progress-")
        self.addCleanup(self._root.cleanup)
        os.mkdir(os.path.join(self._root.name, "db"))
        self.store = os.path.join(self._root.name, "db", "authority.sqlite3")
        self.deployment = os.path.join(self._root.name, "deployment.json")
        self.authority = Authority.create(self.store, authority_uuid=AUTHORITY, clock=lambda: NOW)
        self.addCleanup(self.authority.dispose)
        self.owner = _Owner(authority_uuid=AUTHORITY, participant="baton.slaw", principal="user:slaw",
                            uid=os.getuid(), sources=(SOURCE,))
        self.authority.register_team(self.owner, TEAM, "Team", operation_id=str(uuid.uuid4()))
        self.authority.register_project(self.owner, PROJECT, "Project", TEAM, SOURCE, operation_id=str(uuid.uuid4()))
        self.work = self.authority.capture_work(self.owner, project_uuid=PROJECT, source=SOURCE, display_name="A",
                                                objective="Objective", labels=(), operation_id=str(uuid.uuid4()))["work_id"]

    def configure(self, *participants, **changed):
        document = dict(authority_uuid=AUTHORITY, authority_store=self.store,
                        workers=[{"worker_id": one, "deployment": {"participant": one}} for one in participants])
        with open(self.deployment, "w") as handle:
            json.dump(dict(document, **changed), handle)

    def post(self, text, author=None, owner=None, **extra):
        return self.authority.set_work_progress(owner or self.owner, work=self.work, text=text, author=author,
                                                operation_id=str(uuid.uuid4()), **extra)

    def test_no_deployment_refuses_a_delegated_author_and_not_the_owner(self):
        self.assertEqual(self.post("Owner")["attested_by"], None)
        with self.assertRaisesRegex(Refusal, "membership could not be read .there is no deployment configuration"):
            self.post("Copilot", "baton.prompt")
        # Nothing was left beside the store for a publisher to find.
        self.assertEqual(sorted(os.listdir(self._root.name)), ["db"])

    def test_the_bound_deployment_decides_and_no_caller_can_say_otherwise(self):
        self.configure("baton.impl-a", "baton.poolrev")
        said = self.post("Copilot", "baton.prompt")
        self.assertEqual((said["author"], said["attested_by"]), ("baton.prompt", "baton.slaw"))
        for worker in ("baton.impl-a", "baton.poolrev"):
            with self.assertRaisesRegex(Refusal, "configured worker"):
                self.post("Worker", worker)
            with self.assertRaises(TypeError):
                self.post("Worker", worker, workers=frozenset())
        self.authority.add_route_handler("impl", "baton.routed")
        with self.assertRaisesRegex(Refusal, "handles a route"):
            self.post("Worker", "baton.routed")
        self.assertEqual([one["author"] for one in self.authority.work_progress(self.work)["progress"]], ["baton.prompt"])

    def test_a_document_that_is_not_this_authoritys_own_is_no_membership(self):
        other = os.path.join(self._root.name, "db", "other.sqlite3")
        open(other, "w").close()
        for what, changed in (("another uuid", dict(authority_uuid="f" * 32)), ("another store", dict(authority_store=other)),
                              ("no store named", dict(authority_store=None)), ("no worker list", dict(workers={})),
                              ("a worker with no participant", dict(workers=[{"deployment": {"participant": 7}}]))):
            with self.subTest(what):
                self.configure(**changed)
                with self.assertRaisesRegex(Refusal, "membership could not be read"):
                    self.post("Copilot", "baton.prompt")
        # Another account's file is not the authenticated owner's deployment.
        self.configure()
        stranger = _Owner(authority_uuid=AUTHORITY, participant="baton.slaw", principal="user:slaw",
                          uid=os.getuid() + 1, sources=(SOURCE,))
        with self.assertRaisesRegex(Refusal, "not a regular file owned by the authenticated owner account"):
            self.post("Copilot", "baton.prompt", owner=stranger)
        self.assertEqual(self.post("Copilot", "baton.prompt")["author"], "baton.prompt")


if __name__ == "__main__":
    unittest.main()
