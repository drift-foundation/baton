"""W71875 — the submission document, owned member by member.

The submission is the ONE thing an operator hands this control plane, so
everything a later stage would have to guess at is decided here: the schema
and its version, a closed member set, closed vocabularies, dependencies that
resolve inside the submission, and a graph with no cycle. A defect admitted
here becomes durable rows and a pipeline nobody can explain.
"""

import unittest

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (STAGE_KINDS, SUBMISSION_SCHEMA,
                                   documents,
                                   owned_submission, read_submission,
                                   stage_id, submission_signature)

# THE SAME FIXTURES, FROM EITHER DISCOVERY ROOT. The distribution's gate runs
# `unittest discover -s tests -t .` from `v12/python`, where this file is
# `tests.job_manager.test_documents`; this Work's focused vector roots
# discovery at THIS directory, where it is a top-level module with no package
# at all. `__package__` answers which exactly, and catching `ImportError`
# instead would also swallow a genuine failure inside the fixtures.
if __package__:
    from .fixtures import WORK_A, WORK_B, job, stage, submission
else:
    from fixtures import WORK_A, WORK_B, job, stage, submission


class SubmissionShape(unittest.TestCase):

    def refusal(self, document):
        with self.assertRaises(ContractRefusal) as caught:
            owned_submission(document)
        return caught.exception

    def test_the_default_submission_is_owned_whole(self):
        owned = owned_submission(submission())
        # W156162: THE DOCUMENT KEEPS ITS OWN VERSION. This fixture submits /1
        # and /1 is still read, so the normalized document is /1 -- comparing
        # it to `SUBMISSION_SCHEMA`, which now names /2, would assert that this
        # build rewrites a caller's version and give one intent two identities.
        self.assertEqual(owned["schema"], "baton.v12.job-submission/1")
        self.assertEqual([one["job_id"] for one in owned["jobs"]],
                         ["job-a", "job-b"])
        self.assertEqual([one["kind"] for one in owned["jobs"][0]["stages"]],
                         ["implementation", "review"])

    def test_an_unrecognised_schema_is_refused_rather_than_read_as_ours(self):
        document = submission()
        # W156162 made /2 a version this build DOES read, so the unrecognised
        # one this case is about moved on. The rule it asserts is unchanged:
        # a version outside the set is refused rather than read as ours.
        document["schema"] = "baton.v12.job-submission/9"
        refusal = self.refusal(document)
        self.assertEqual((refusal.category, refusal.code),
                         ("integrity", "schema"))

    def test_a_member_this_build_does_not_name_is_refused_not_ignored(self):
        document = submission()
        document["priority"] = "high"
        self.refusal(document)

    def test_a_missing_member_is_named(self):
        document = submission()
        del document["jobs"]
        self.assertIn("jobs", self.refusal(document).message)

    def test_an_empty_submission_carries_no_pipeline(self):
        self.refusal(submission(jobs=[]))

    def test_a_stage_kind_outside_the_vocabulary_is_refused(self):
        self.refusal(submission(jobs=[job(stages=[stage(kind="tuning")])]))

    def test_a_terminal_policy_outside_the_vocabulary_is_refused(self):
        self.refusal(submission(jobs=[job(terminal_policy="auto-accept")]))

    def test_the_bounded_test_scope_travels_with_the_job(self):
        owned = owned_submission(submission(jobs=[
            job(test_scope=["v12/python/tests/job_manager",
                            "v12/python/tests/manager/test_offers.py"])]))
        self.assertEqual(owned["jobs"][0]["test_scope"],
                         ["v12/python/tests/job_manager",
                          "v12/python/tests/manager/test_offers.py"])

    def test_a_job_with_no_test_scope_is_ordinary(self):
        owned = owned_submission(submission(jobs=[job(test_scope=[])]))
        self.assertEqual(owned["jobs"][0]["test_scope"], [])

    def test_a_test_scope_entry_is_a_repository_path_not_prose(self):
        """Review [P1]: each entry was owned as text alone.

        The scope IS the bounded test-change authority a later reviewer and
        integrator check a proposal's changed paths against, so an entry that
        climbs out of the repository, names an absolute location or spells one
        place two ways is an authority nobody can evaluate. Every spelling
        below was ACCEPTED UNCHANGED by the reviewed candidate.
        """
        for spoiled in ("../outside.py", "/absolute.py", "v12//dup.py",
                        "v12/./same.py", "v12/../escape.py", "",
                        "v12\\windows.py", "v12/tests\0.py", "./here.py",
                        "..", "v12/tests/"):
            with self.subTest(path=spoiled):
                refusal = self.refusal(
                    submission(jobs=[job(test_scope=[spoiled])]))
                self.assertEqual((refusal.category, refusal.code),
                                 ("integrity", "path"),
                                 "the existing public repository-path "
                                 "contract is what refuses this, so its own "
                                 "code is what an operator sees")

    def test_a_test_scope_entry_that_is_not_text_is_refused(self):
        for spoiled in (None, 1, True, ["v12/tests"], {"path": "v12/tests"}):
            with self.subTest(path=spoiled):
                self.refusal(submission(jobs=[job(test_scope=[spoiled])]))

    def test_one_scope_set_has_one_spelling_of_each_path(self):
        refusal = self.refusal(submission(jobs=[job(test_scope=[
            "v12/python/tests/job_manager",
            "v12/python/tests/job_manager"])]))
        self.assertIn("test-scope path", refusal.message)
        self.assertIn("job-a", refusal.message)

    def test_a_scope_that_is_not_a_list_is_refused(self):
        self.refusal(submission(jobs=[job(test_scope="v12/python/tests")]))

    def test_two_jobs_may_not_share_one_identity(self):
        self.refusal(submission(jobs=[job("job-a"), job("job-a")]))

    def test_one_job_may_not_carry_two_stages_of_one_kind(self):
        self.refusal(submission(jobs=[job(stages=[
            stage("implementation", WORK_A),
            stage("implementation", WORK_B)])]))

    def test_every_stage_kind_is_admitted(self):
        """EVERY KIND AN ORDINARY SUBMISSION MAY NAME, and that is three.

        W385695 added the fourth, `publication`, to the one closed vocabulary
        and admitted it ONLY through the `/4` recovery generation -- so this
        document, which is a `/1`, is still exactly the three it always was.
        The boundary that keeps the fourth out of it is asserted beside this
        rather than inside it, because an ordinary submission naming a
        publication stage is a refusal and not an admission.
        """
        owned = owned_submission(submission(jobs=[job(stages=[
            stage(kind) for kind in documents.ORDINARY_STAGE_KINDS])]))
        self.assertEqual([one["kind"] for one in owned["jobs"][0]["stages"]],
                         list(documents.ORDINARY_STAGE_KINDS))
        self.assertEqual(
            tuple(sorted(STAGE_KINDS)),
            tuple(sorted(documents.ORDINARY_STAGE_KINDS
                         + (documents.PUBLICATION_STAGE, "research"))))
        with self.assertRaises(ContractRefusal) as caught:
            owned_submission(submission(jobs=[job(stages=[
                stage(documents.PUBLICATION_STAGE)])]))
        self.assertIn(documents.SUBMISSION_RECOVERY_SCHEMA,
                      str(caught.exception))
        with self.assertRaisesRegex(ContractRefusal, "MANUAL"):
            owned_submission(submission(jobs=[job(stages=[stage("research")])]))
        research = submission(jobs=[job(stages=[stage("research")])])
        research["schema"] = documents.RESEARCH_SUBMISSION_SCHEMA
        self.assertEqual(owned_submission(research)["jobs"][0]["stages"][0]["kind"], "research")


def team_stages(draft="draft", check="check"):
    """084S: a team template's two stages, keyed by its own stage keys, each carrying the frozen record its template
    resolution wrote (`stage_roles.owned_record`'s shape)."""
    return [dict(stage(draft, WORK_A), stage={"key": draft, "name": "Draft", "role": "writer", "kind": "produce",
                                              "depends_on": []}),
            dict(stage(check, WORK_B, depends_on=[{"job_id": "job-a", "kind": draft}]),
                 stage={"key": check, "name": "Check", "role": "editor", "kind": "review", "depends_on": [draft]})]


class TeamStageKeys(unittest.TestCase):
    """084S (review r6 C-b): a submission takes its template's stage keys, not the closed list; `STAGE_KINDS` is only
    the keys a stage is read by without a frozen record (the built-in keys and the operations)."""

    def refusal(self, document):
        with self.assertRaises(ContractRefusal) as caught:
            owned_submission(document)
        return caught.exception.message

    def test_a_team_templates_stage_keys_are_submitted_with_their_records(self):
        owned = owned_submission(submission(jobs=[job("job-a", stages=team_stages())]))
        stages = owned["jobs"][0]["stages"]
        self.assertEqual([one["kind"] for one in stages], ["draft", "check"])
        self.assertEqual([one["stage"]["kind"] for one in stages], ["produce", "review"])
        self.assertEqual(stages[1]["depends_on"], [{"job_id": "job-a", "kind": "draft"}])
        self.assertEqual(stage_id("job-a", "draft"), "job-a/draft")

    def test_a_key_without_a_record_is_still_one_of_the_vocabulary(self):
        message = self.refusal(submission(jobs=[job(stages=[stage("draft")])]))
        self.assertIn("'draft'", message)
        self.assertIn("frozen record (`stage`)", message)
        for kind in STAGE_KINDS:
            self.assertIn(kind, message)

    def test_a_recorded_key_follows_the_one_stage_key_grammar(self):
        for spoiled in ("Draft", "two words", "-draft", "a" * 49, ""):
            with self.subTest(key=spoiled):
                stages = team_stages(draft=spoiled)
                self.assertIn("template stage key", self.refusal(submission(jobs=[job(stages=stages)])))

    def test_a_record_naming_another_key_is_refused(self):
        stages = team_stages()
        stages[0]["stage"] = dict(stages[0]["stage"], key="other")
        self.assertIn("Re-resolve the request", self.refusal(submission(jobs=[job(stages=stages)])))

    def test_a_dependency_on_a_team_key_must_resolve_in_the_submission(self):
        stages = team_stages()
        stages[1]["depends_on"] = [{"job_id": "job-a", "kind": "outline"}]
        stages[1]["stage"] = dict(stages[1]["stage"], depends_on=["outline"])
        self.assertIn("job-a/outline", self.refusal(submission(jobs=[job(stages=stages)])))

    def test_a_template_stage_keyed_like_an_operation_is_a_template_stage(self):
        # Review r1 #3: a recorded producer keyed `publication` is an ordinary template stage; only the unrecorded key
        # is the publication operation, refused outside the recovery generation.
        stages = team_stages(draft=documents.PUBLICATION_STAGE)
        owned = owned_submission(submission(jobs=[job(stages=stages)]))
        self.assertEqual([one["kind"] for one in owned["jobs"][0]["stages"]], ["publication", "check"])
        self.assertIn(documents.SUBMISSION_RECOVERY_SCHEMA,
                      self.refusal(submission(jobs=[job(stages=[stage(documents.PUBLICATION_STAGE)])])))

    def test_provider_diversity_follows_the_records_kind_not_the_key(self):
        # Review r1 #2: a review keyed `check` may require it; a producer keyed `review` may not.
        stages = team_stages()
        stages[1]["provider_diversity"] = "required"
        owned = owned_submission(submission(jobs=[job(stages=stages)]))
        self.assertEqual(owned["jobs"][0]["stages"][1]["kind"], "check")
        stages = team_stages(draft="review", check="check")
        stages[0]["provider_diversity"] = "required"
        self.assertIn("provider diversity is a review requirement", self.refusal(submission(jobs=[job(stages=stages)])))
        # An unrecorded stage is still read by its key.
        self.assertIn("provider diversity is a review requirement", self.refusal(submission(jobs=[job(stages=[
            dict(stage("implementation"), provider_diversity="required")])])))

    def test_a_job_carries_every_stage_a_template_file_admits_and_one_operation(self):
        from baton_v12.job_manager import templates
        self.assertGreaterEqual(documents.MAX_STAGES, templates.MAX_FILE_STAGES + 1)
        keys = [f"step-{n}" for n in range(templates.MAX_FILE_STAGES)]
        stages = [dict(stage(key, WORK_A, depends_on=[{"job_id": "job-a", "kind": keys[n - 1]}] if n else []),
                       stage={"key": key, "name": f"Step {n}", "role": "writer", "kind": "produce",
                              "depends_on": keys[n - 1:n]}) for n, key in enumerate(keys)]
        owned = owned_submission(submission(jobs=[job("job-a", stages=stages)]))
        self.assertEqual([one["kind"] for one in owned["jobs"][0]["stages"]], keys)


class Dependencies(unittest.TestCase):

    def refusal(self, document):
        with self.assertRaises(ContractRefusal) as caught:
            owned_submission(document)
        return caught.exception

    def test_a_dependency_on_a_stage_outside_the_submission_is_refused(self):
        refusal = self.refusal(submission(jobs=[job("job-a", stages=[
            stage("review", WORK_A,
                  depends_on=[{"job_id": "job-z",
                               "kind": "implementation"}])])]))
        self.assertIn("job-z/implementation", refusal.message)

    def test_a_stage_may_not_gate_on_itself(self):
        refusal = self.refusal(submission(jobs=[job("job-a", stages=[
            stage("implementation", WORK_A,
                  depends_on=[{"job_id": "job-a",
                               "kind": "implementation"}])])]))
        self.assertIn("itself", refusal.message)

    def test_a_cycle_is_refused_at_submission_rather_than_at_a_dead_sweep(self):
        # Nothing in a cycle is ever eligible, and submission is the one
        # moment an operator can be told WHICH stages are involved rather than
        # watching a manager report nothing to do forever.
        refusal = self.refusal(submission(jobs=[job("job-a", stages=[
            stage("implementation", WORK_A,
                  depends_on=[{"job_id": "job-a", "kind": "review"}]),
            stage("review", WORK_B,
                  depends_on=[{"job_id": "job-a",
                               "kind": "implementation"}])])]))
        self.assertIn("cycle", refusal.message)

    def test_a_cross_job_dependency_resolves(self):
        owned = owned_submission(submission(jobs=[
            job("job-a", stages=[stage("implementation", WORK_A)]),
            job("job-b", stages=[
                stage("implementation", WORK_B,
                      depends_on=[{"job_id": "job-a",
                                   "kind": "implementation"}])])]))
        self.assertEqual(owned["jobs"][1]["stages"][0]["depends_on"],
                         [{"job_id": "job-a", "kind": "implementation"}])

    def test_one_stage_may_not_name_a_dependency_twice(self):
        self.refusal(submission(jobs=[job("job-a", stages=[
            stage("implementation", WORK_A),
            stage("review", WORK_B, depends_on=[
                {"job_id": "job-a", "kind": "implementation"},
                {"job_id": "job-a", "kind": "implementation"}])])]))


class Identity(unittest.TestCase):

    def test_a_stage_is_named_by_its_job_and_its_kind(self):
        self.assertEqual(stage_id("job-a", "review"), "job-a/review")

    def test_two_spellings_of_one_intent_have_one_signature(self):
        # THE NORMALIZATION IS WHAT MAKES RESUBMISSION IDEMPOTENT. An operator
        # that re-orders members or reformats its JSON is resubmitting the
        # same intent, and a byte-keyed identity that disagreed would refuse
        # it as a conflict.
        first = submission()
        second = {"jobs": first["jobs"], "submission_id": "sub-1",
                  "schema": first["schema"]}
        self.assertEqual(submission_signature(owned_submission(first)),
                         submission_signature(owned_submission(second)))

    def test_a_changed_operand_is_a_different_signature(self):
        other = submission()
        other["jobs"][0]["input_digest"] = "sha256:" + "9" * 64
        self.assertNotEqual(
            submission_signature(owned_submission(submission())),
            submission_signature(owned_submission(other)))

    def test_submission_text_is_owned_where_it_is_decoded(self):
        import json

        owned = read_submission(json.dumps(submission()))
        self.assertEqual(owned["submission_id"], "sub-1")

    def test_text_that_does_not_decode_refuses_rather_than_faults(self):
        with self.assertRaises(ContractRefusal):
            read_submission("{not json")


class TheExclusionEndingIsItsOwnClosedVocabulary(unittest.TestCase):
    """W128698: the second way an episode becomes replaceable.

    IT IS NOT AN OFFER ENDING, and that is the whole reason it is a separate
    set. `EPISODE_ENDINGS` is the Worker Manager's offer vocabulary minus
    `claimed` -- `manager.py` asserts that equality -- and nothing about an
    operator's abandonment declaration happened to an OFFER: it was accepted,
    the claim was taken, a container ran. Putting the word there would break
    that assert at import and would file a claimed, executing round under a
    word for an offer nobody took.

    CONTRACT.md asked for it in `EPISODE_ENDINGS` as well; the deviation and
    its reason are pinned in this Work's FINDING.md. What the contract wants
    behaviourally -- one closed, distinct, replaceable ending -- is exactly
    what these cases assert.
    """

    def test_it_is_one_closed_member_distinct_from_every_other_set(self):
        from baton_v12.job_manager import documents

        self.assertEqual(documents.EXCLUSION_ENDINGS,
                         ("abandoned-after-exclusion",))
        self.assertNotIn("abandoned-after-exclusion", documents.EPISODE_ENDINGS)
        self.assertNotIn("abandoned-after-exclusion",
                         documents.CORRECTION_ENDINGS)

    def test_it_is_replaceable_and_distinct_from_the_restart_ending(self):
        """`abandoned-after-restart` is an offer whose bearer could not be
        accounted for; this one is a claimed worker an operator ended. Reusing
        the first word for the second would lose that ownership, which is what
        this Work's FINDING says the defect was."""
        from baton_v12.job_manager import documents

        self.assertIn("abandoned-after-exclusion",
                      documents.REPLACEABLE_ENDINGS)
        self.assertIn("abandoned-after-restart", documents.REPLACEABLE_ENDINGS)
        self.assertEqual(len(set(documents.REPLACEABLE_ENDINGS)),
                         len(documents.REPLACEABLE_ENDINGS))

    def test_every_replaceable_ending_belongs_to_one_of_the_two_vocabularies(
            self):
        """The rule `documents.py` asserts, stated where a reader looks for
        it: a replaceable ending is an offer ending or the exclusion ending,
        and never a word from neither."""
        from baton_v12.job_manager import documents

        self.assertLessEqual(
            frozenset(documents.REPLACEABLE_ENDINGS),
            frozenset(documents.EPISODE_ENDINGS)
            | frozenset(documents.EXCLUSION_ENDINGS)
            | frozenset(documents.RESUME_ENDINGS))  # Job 05K: a discarded resume is replaced too

    def test_the_manager_offer_vocabulary_is_unchanged_by_it(self):
        """The assert this deviation exists to keep: every episode ending is a
        terminal OFFER state, and the one that is not an execution ending is
        the successful one."""
        from baton_v12.job_manager import documents
        from baton_v12.worker_manager import events

        self.assertLess(frozenset(documents.EPISODE_ENDINGS),
                        frozenset(events.TERMINAL_OFFER_STATES))
        self.assertEqual(frozenset(events.TERMINAL_OFFER_STATES)
                         - frozenset(documents.EPISODE_ENDINGS), {"claimed"})

    def test_the_restart_answer_is_a_closed_document(self):
        from baton_v12.contracts import ContractRefusal as Refusal
        from baton_v12.job_manager import documents

        self.assertEqual(documents.ABANDONED_RESTART_SCHEMA,
                         "baton.v12.abandoned-episode-restart/1")
        with self.assertRaises(Refusal):
            documents.abandoned_restart(schema=documents.
                                        ABANDONED_RESTART_SCHEMA)
