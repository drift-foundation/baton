"""W71875 — recording a submission: atomic, idempotent, and refusing conflict.

THE WHOLE SUBMISSION IS ONE ACT. Two Jobs and three stages either all exist
afterwards or none does, because a half-recorded pipeline is one nobody
described and nothing can reconcile.

IDEMPOTENCE AND CONFLICT ARE ONE MECHANISM SEEN FROM TWO SIDES: the same
intent replays, and the same identity carrying a different intent refuses.
"""

import json
import re
import sqlite3
import unittest

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (episodes_of, job_rows, jobs_of, live_of,
                                   stage_rows, stages_of, submission_of,
                                   submission_rows, submit)
from baton_v12.job_manager.episodes import identities

from tests.job_manager.fixtures import admitted_submit as submit

if __package__:
    from .fixtures import (NOW, UUID, WORK_A, WORK_B, JobManagerCase, job,
                           submission)
else:
    from fixtures import (NOW, UUID, WORK_A, WORK_B, JobManagerCase, job,
                          submission)


class Recording(JobManagerCase):

    def test_one_submission_records_two_jobs_and_their_stages(self):
        store = self.store()
        recorded = submit(store, submission())
        self.assertEqual(recorded["submission_id"], "sub-1")
        self.assertEqual(recorded["jobs"], ["job-a", "job-b"])
        self.assertEqual(recorded["stages"],
                         ["job-a/implementation", "job-a/review",
                          "job-b/implementation"])
        self.assertEqual(recorded["recorded_at"], NOW)
        self.assertEqual([row["job_id"] for row in job_rows(store)],
                         ["job-a", "job-b"])
        self.assertEqual([row["stage_id"] for row in stage_rows(store)],
                         ["job-a/implementation", "job-a/review",
                          "job-b/implementation"])

    def test_the_stage_row_carries_the_submitted_intent_and_nothing_else(self):
        store = self.store()
        submit(store, submission())
        first = stages_of(store, "job-a")[0]
        self.assertEqual(first["kind"], "implementation")
        self.assertEqual(first["work_id"], WORK_A)
        self.assertEqual(first["profile_name"], "reference")
        self.assertEqual(json.loads(first["depends_on"]), [])
        # AND THE STAGE ROW CARRIES NO OFFER OR ATTEMPT. W73629 moved those
        # onto the episode, because a stage outlives the offer that was trying
        # to admit it and a copy on the stage would be a second account of
        # whichever episode is current.
        self.assertNotIn("offer_id", dict(first))
        self.assertNotIn("attempt_id", dict(first))

    def test_the_submission_opens_the_stages_first_episode(self):
        """One act: a stage with no episode is one nothing could admit.

        New identities are derived in the bounded worker-contract grammar;
        migration separately preserves identities an old store already wrote.
        """
        store = self.store()
        submit(store, submission())
        held = episodes_of(store, "job-a/implementation")
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]["episode"], 1)
        self.assertEqual((held[0]["offer_id"], held[0]["attempt_id"]),
                         identities(UUID, "job-a/implementation", 1))
        self.assertIsNone(held[0]["ended_state"])
        self.assertEqual(live_of(store, "job-a/implementation")["episode"], 1)

    def test_new_episode_identities_fit_the_worker_contract(self):
        grammar = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
        first = identities(UUID, "job-a/implementation", 1)
        second = identities(UUID, "job-a/implementation", 2)
        self.assertNotEqual(first, second)
        for identity in first + second:
            self.assertLessEqual(len(identity), 160)
            self.assertIsNotNone(grammar.fullmatch(identity))

    def test_the_review_stage_records_its_gate(self):
        store = self.store()
        submit(store, submission())
        review = stages_of(store, "job-a")[1]
        self.assertEqual(json.loads(review["depends_on"]),
                         [{"job_id": "job-a", "kind": "implementation"}])
        self.assertEqual(review["work_id"], WORK_B)

    def test_the_job_row_carries_the_immutable_input_identity(self):
        store = self.store()
        submit(store, submission())
        first = jobs_of(store, "sub-1")[0]
        self.assertEqual(first["input_digest"], "sha256:" + "1" * 64)
        self.assertEqual(first["policy_digest"], "sha256:" + "2" * 64)
        self.assertEqual(json.loads(first["test_scope"]),
                         ["v12/python/tests/job_manager"])
        self.assertEqual(first["terminal_policy"], "report-and-hold")

    def test_the_submitted_document_is_stored_normalized(self):
        store = self.store()
        submit(store, submission())
        row = submission_of(store, "sub-1")
        self.assertEqual(json.loads(row["document"])["schema"],
                         "baton.v12.job-submission/1")
        self.assertEqual(row["incarnation"], "jobs-1")

    def test_submission_rows_reads_every_submission(self):
        store = self.store()
        submit(store, submission("sub-1"))
        submit(store, submission("sub-2", jobs=[job("job-c")]))
        self.assertEqual([row["submission_id"]
                          for row in submission_rows(store)],
                         ["sub-1", "sub-2"])


class Idempotence(JobManagerCase):

    def test_resubmitting_the_same_intent_replays_the_first_outcome(self):
        store = self.store()
        first = submit(store, submission())
        self.instants.append("2026-09-02T00:01:00.000Z")
        second = submit(store, submission())
        self.assertEqual(first, second)
        self.assertEqual(second["recorded_at"], NOW)
        self.assertEqual(len(job_rows(store)), 2)

    def test_a_differently_spelled_document_is_the_same_submission(self):
        store = self.store()
        first = submit(store, submission())
        other = submission()
        other = {"jobs": other["jobs"], "schema": other["schema"],
                 "submission_id": other["submission_id"]}
        self.assertEqual(submit(store, other), first)

    def test_reusing_a_submission_id_for_another_intent_collides(self):
        store = self.store()
        submit(store, submission())
        changed = submission()
        changed["jobs"][0]["input_digest"] = "sha256:" + "9" * 64
        with self.assertRaises(ContractRefusal) as caught:
            submit(store, changed)
        self.assertEqual(caught.exception.code, "operation-collision")
        # AND NOTHING MOVED. A conflicting resubmission must not rewrite the
        # durable rows the running pipeline is derived from.
        self.assertEqual(jobs_of(store, "sub-1")[0]["input_digest"],
                         "sha256:" + "1" * 64)

    def test_a_job_identity_already_recorded_refuses_durably(self):
        store = self.store()
        submit(store, submission())
        with self.assertRaises(ContractRefusal) as caught:
            submit(store, submission("sub-2", jobs=[job("job-a")]))
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("refused", "precondition"))
        self.assertTrue(caught.exception.durable)
        # Sealed, so the resubmission is told the SAME thing every time rather
        # than something new once the store has moved on.
        with self.assertRaises(ContractRefusal) as again:
            submit(store, submission("sub-2", jobs=[job("job-a")]))
        self.assertEqual(again.exception.message, caught.exception.message)

    def test_a_refused_submission_records_none_of_its_jobs(self):
        store = self.store()
        submit(store, submission("sub-1", jobs=[job("job-a")]))
        with self.assertRaises(ContractRefusal):
            submit(store, submission("sub-2", jobs=[job("job-b"),
                                                    job("job-a")]))
        # The whole submission is one act: `job-b` came first in the document
        # and must not survive the refusal of the Job after it.
        self.assertEqual([row["job_id"] for row in job_rows(store)],
                         ["job-a"])
        self.assertEqual([row["submission_id"]
                          for row in submission_rows(store)], ["sub-1"])

    def test_an_invalid_submission_is_refused_before_the_store_is_touched(self):
        store = self.store()
        with self.assertRaises(ContractRefusal):
            submit(store, submission(jobs=[job(terminal_policy="auto")]))
        self.assertEqual(submission_rows(store), [])
        self.assertIsNone(store.operation_record("submission.record:sub-1"))


class TeamStageKeys(JobManagerCase):
    """084S (review r6 C-b): a submission keyed by a team template's own stage keys is recorded under them, and the
    Job's stages read back through the frozen records it carried (`stage_roles.job_stages`), not the closed list."""

    def test_a_team_keyed_submission_is_recorded_and_read_through_its_records(self):
        from baton_v12.job_manager import stage_roles
        from tests.job_manager.test_documents import team_stages
        store = self.store()
        recorded = submit(store, submission(jobs=[job("job-a", stages=team_stages())]))
        self.assertEqual(recorded["stages"], ["job-a/draft", "job-a/check"])
        self.assertEqual([(row["kind"], json.loads(row["depends_on"])) for row in stage_rows(store)],
                         [("draft", []), ("check", [{"job_id": "job-a", "kind": "draft"}])])
        stages = stage_roles.job_stages(store, "job-a")
        self.assertEqual([(one["key"], one["role"], one["kind"]) for one in stages],
                         [("draft", "writer", "produce"), ("check", "editor", "review")])
        self.assertEqual(stage_roles.pair(stages, stages[1])["key"], "draft")
        self.assertEqual(stage_roles.delivery_review(stages)["key"], "check")
        # The same intent replays.
        self.assertEqual(submit(store, submission(jobs=[job("job-a", stages=team_stages())]))["recorded_at"], NOW)


class Persistence(JobManagerCase):

    def test_a_second_incarnation_reads_the_same_submission(self):
        first = self.store()
        submit(first, submission())
        first.close()
        second = self.store(incarnation="jobs-2")
        self.assertEqual([row["stage_id"] for row in stage_rows(second)],
                         ["job-a/implementation", "job-a/review",
                          "job-b/implementation"])
        # AND RESUBMITTING FROM THE NEW INCARNATION STILL REPLAYS. The
        # identity is the submitted intent, not the process that recorded it.
        self.assertEqual(submit(second, submission())["recorded_at"], NOW)

    def test_a_stage_row_whose_persisted_json_no_longer_decodes_refuses(self):
        store = self.store()
        submit(store, submission())
        store._connection.execute(
            "UPDATE stages SET depends_on = 'not json' "
            "WHERE stage_id = 'job-a/review'")
        with self.assertRaises(ContractRefusal):
            stage_rows(store)

    def test_the_stage_table_refuses_two_stages_of_one_kind(self):
        # The submission boundary refuses it first; this proves the TABLE does
        # too, so a second writer cannot reach past the document rule.
        store = self.store()
        submit(store, submission())
        with self.assertRaises(sqlite3.IntegrityError):
            store._connection.execute(
                "INSERT INTO stages (stage_id, job_id, ordinal, kind, "
                "work_id, profile_name, profile_digest, depends_on) "
                "VALUES ('other', 'job-a', 9, 'implementation', "
                "'w', 'p', 'd', '[]')")

class IdentitiesAreNamespacedByAuthority(JobManagerCase):
    """W83781 — the measured collision, and what stops it.

    Two independent authorities ran a stage with the same local name and
    derived the same offer and attempt. Those identities reach an OCI engine,
    where they select a container; the adapter refused to adopt the stranger's
    container because its immutable `authority_uuid` label disagreed, which is
    the fail-closed behaviour that must survive this correction untouched. What
    changes is the namespace the identity is derived in.
    """

    OTHER = "1" * 31 + "b"

    def test_the_same_authority_replays_byte_for_byte(self):
        for episode in (1, 2, 7):
            with self.subTest(episode=episode):
                self.assertEqual(
                    identities(UUID, "job-a/implementation", episode),
                    identities(UUID, "job-a/implementation", episode))

    def test_two_authorities_never_derive_one_identity(self):
        """The reproduction, as a case: same stage, same episode, two
        authorities."""
        mine = identities(UUID, "job-a/implementation", 1)
        theirs = identities(self.OTHER, "job-a/implementation", 1)
        self.assertNotEqual(mine, theirs)
        self.assertNotEqual(mine[0], theirs[0])
        self.assertNotEqual(mine[1], theirs[1])

    def test_the_offer_and_attempt_still_share_one_digest(self):
        offer_id, attempt_id = identities(UUID, "job-a/implementation", 1)
        self.assertEqual(offer_id[len("offer-"):],
                         attempt_id[len("attempt-"):])
        self.assertTrue(offer_id.startswith("offer-"))
        self.assertTrue(attempt_id.startswith("attempt-"))

    def test_the_namespace_is_not_a_deployment_local_surrogate(self):
        """Nothing about the process, the path or the clock may enter it.

        A database path collides across hosts, an incarnation changes every
        restart so a retry would stop replaying, and a clock or a random value
        is not a namespace at all. Only an explicit stable Authority identity
        satisfies both halves.
        """
        first = self.store(incarnation="jobs-1")
        submit(first, submission(jobs=[job("job-a")]))
        held = stages_of(first, "job-a")[0]
        first.close()
        again = self.store(incarnation="jobs-99")
        self.assertEqual(
            identities(UUID, "job-a/implementation", 1)[0],
            episodes_of(again, "job-a/implementation")[0]["offer_id"],
            "changing only the incarnation changes no identity")
        del held

    def test_a_malformed_authority_refuses_the_derivation(self):
        for spoiled in (None, "", UUID.upper(), UUID[:-1], 7):
            with self.subTest(authority_uuid=spoiled):
                with self.assertRaises(ContractRefusal):
                    identities(spoiled, "job-a/implementation", 1)

if __name__ == "__main__":  # pragma: no cover
    unittest.main()
