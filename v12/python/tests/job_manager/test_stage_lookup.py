"""084A2 (proposal 2.5): the frozen stage lookup answers every question for all six built-ins exactly as before.

The expectations are today's answers, taken from the code that gave them: the former `assignment_role` (quoted
below), `cost_tier`'s producer and review kinds, `templates.phase_names`, the template order, the delivery stages
`job_integration` selects, the design pairs `episodes._stored_pair` read through its former kind-name mapping, and
`design_approval.selected`. A resolution and its submission carry each stage's frozen record, a resolution saved
without any is still consumed, and an edited, incomplete or malformed one is refused. A Job reads the records its own
retained resolution froze, through its retry lineage. Schema 19 is unchanged. Real disposable stores; no engine or provider.
"""
import copy
import unittest

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import cost_tier, documents, episodes, schema, scheduler, stage_roles, templates
from tests.job_manager import fixtures
from tests.job_manager.fixtures import JobManagerCase, admitted_submit

BUILTINS = (templates.IMPLEMENTATION_REVIEW, templates.IMPLEMENTATION_REVIEW_2, templates.IMPLEMENTATION_REVIEW_3,
            templates.IMPLEMENTATION_REVIEW_4, templates.DESIGN_CODE, templates.DESIGN_CODE_2)


def former_lane(kind):
    """The former `stage_roles.assignment_role`, verbatim (still its answer: the role binding, not the lane)."""
    return "review" if kind == "design-review" else kind


# 084B2a (DESIGN SCH-1c): THE LANE COMES FROM THE KIND, never the role -- the scheduler's own table for every
# built-in stage key (`scheduler.lane_of`: design and implementation run in the implementation lane, design-review
# and review in the review lane).
KIND_LANE = {"produce": "implementation", "review": "review"}


# TODAY'S PAIRS, per version: review key -> the producer key it judges (`_stored_pair`'s former mapping).
FORMER_PAIRS = {templates.DESIGN_CODE_2: {"design-review": "design", "review": "implementation"}}
# TODAY'S OWNER APPROVAL (`design_approval.selected`): the stage it follows. design-code/1's design is reviewed in
# its one review stage (`_stored_pair(design=True)` mapped implementation/review).
FORMER_APPROVALS = {templates.DESIGN_CODE: "review", templates.DESIGN_CODE_2: "design-review"}


def legacy(resolution):
    """RESOLUTION as 12.14.2 composed it: no frozen record in the resolved or the submitted stages."""
    held = copy.deepcopy(resolution)
    for one in held["stages"] + held["submission"]["jobs"][0]["stages"]:
        del one["stage"]
    return held


class BuiltinAnswers(unittest.TestCase):

    def test_every_question_for_every_builtin(self):
        for version in BUILTINS:
            with self.subTest(version=templates.short_name(version)):
                stages = stage_roles.template_stages(version)
                keys = [one["role"] for one in templates.TEMPLATES[version]["roles"]]
                self.assertEqual([one["key"] for one in stages], keys)
                self.assertEqual({one["key"]: one["name"] for one in stages}, templates.phase_names(version))
                for one in stages:
                    self.assertEqual(stage_roles.lane(one), KIND_LANE[one["kind"]])
                    self.assertEqual(stage_roles.lane(one), scheduler.lane_of(one["key"]))
                    self.assertEqual(stage_roles.assignment_role(one["key"]), former_lane(one["key"]))
                    self.assertEqual(stage_roles.is_producer(one), one["key"] in cost_tier.PRODUCER_KINDS)
                    self.assertEqual(stage_roles.is_review(one), one["key"] in cost_tier.REVIEW_KINDS)
                    self.assertNotIn("workers", one)
                    if stage_roles.is_review(one):
                        self.assertEqual(stage_roles.pair(stages, one)["key"],
                                         FORMER_PAIRS.get(version, {}).get(one["key"], "implementation"))
                self.assertEqual(stage_roles.delivering(stages)["key"], "implementation")
                self.assertEqual(stage_roles.delivery_review(stages)["key"], "review")
                approved = [one["key"] for one in stages if stage_roles.approval_after(one) == "owner"]
                self.assertEqual(approved, [FORMER_APPROVALS[version]] if version in FORMER_APPROVALS else [])
                self.assertEqual([one["key"] for one in stages][1:],
                                 [stage_roles.next_stage(stages, one)["key"] for one in stages[:-1]])
                self.assertIsNone(stage_roles.next_stage(stages, stages[-1]))
                self.assertEqual((stage_roles.approval_review(stages) or {}).get("key"),
                                 "design-review" if version == templates.DESIGN_CODE_2 else None)

    def test_operations_are_not_template_stages(self):
        for key in ("publication", "integration", "research"):
            one = stage_roles.key_stage(key)
            self.assertEqual((stage_roles.lane(one), stage_roles.is_producer(one), stage_roles.is_review(one)),
                             (key, False, False))

    def test_a_lane_follows_the_kind_whatever_the_role(self):
        for role in ("implementation", "review", "research", "qa"):
            for kind, lane in KIND_LANE.items():
                one = {"key": "k", "name": "K", "role": role, "kind": kind, "depends_on": ()}
                self.assertEqual(stage_roles.lane(one), lane)

    def test_records_are_frozen_and_carry_only_known_facts(self):
        for stages in stage_roles.TEMPLATE_STAGES.values():
            for one in stages:
                self.assertLessEqual(set(one), set(stage_roles.STAGE_FACTS + stage_roles.OPTIONAL_FACTS))
                self.assertTrue(set(stage_roles.STAGE_FACTS) <= set(one))
                with self.assertRaises(TypeError):
                    one["role"] = "other"

    def test_unknown_version_refused(self):
        with self.assertRaises(ContractRefusal):
            stage_roles.template_stages("baton.v12.job-template.nobody/1")


class ResolvedRecords(unittest.TestCase):

    def test_each_resolved_stage_carries_its_frozen_record(self):
        for version in BUILTINS:
            with self.subTest(version=templates.short_name(version)):
                held = fixtures.template_resolution(version)
                self.assertEqual([one["stage"] for one in held["stages"]],
                                 [stage_roles.resolved(one) for one in stage_roles.template_stages(version)])
                # The submitted stages name the key, as the store's `kind` column holds it, and carry the same
                # records; their gates are the records' dependencies.
                submitted = held["submission"]["jobs"][0]["stages"]
                self.assertEqual([one["kind"] for one in submitted],
                                 [one["key"] for one in stage_roles.template_stages(version)])
                self.assertEqual([one["stage"] for one in submitted], [one["stage"] for one in held["stages"]])
                self.assertEqual([[gate["kind"] for gate in one["depends_on"]] for one in submitted],
                                 [one["stage"]["depends_on"] for one in submitted])
                self.assertEqual(templates.submission_for_admission(held), held["submission"])

    def test_a_resolution_saved_without_records_is_still_consumed(self):
        """A genuine pre-084A2 resolution -- records in neither the resolved nor the submitted stages, as 12.14.2
        composed it -- is consumed for every built-in, and its own submission is returned unchanged."""
        for version in BUILTINS:
            with self.subTest(version=templates.short_name(version)):
                saved = legacy(fixtures.template_resolution(version))
                self.assertEqual(templates.submission_for_admission(saved), saved["submission"])
                self.assertEqual(stage_roles.resolution_stages(templates.owned_resolution(saved)),
                                 stage_roles.template_stages(version))

    def test_records_in_one_copy_only_are_refused(self):
        for strip in ("resolved", "submitted"):
            with self.subTest(strip=strip):
                held = copy.deepcopy(fixtures.template_resolution(templates.DESIGN_CODE_2))
                for one in (held["stages"] if strip == "resolved" else held["submission"]["jobs"][0]["stages"]):
                    del one["stage"]
                with self.assertRaises(ContractRefusal) as caught:
                    templates.submission_for_admission(held)
                self.assertIn("one copy only", str(caught.exception))

    def test_an_edited_record_is_refused(self):
        held = copy.deepcopy(fixtures.template_resolution(templates.IMPLEMENTATION_REVIEW_4))
        held["stages"][0]["stage"]["role"] = "builder"
        with self.assertRaises(ContractRefusal) as caught:
            templates.submission_for_admission(held)
        self.assertIn("stages", str(caught.exception))

    def test_an_incomplete_set_of_records_is_refused(self):
        held = copy.deepcopy(fixtures.template_resolution(templates.DESIGN_CODE_2))
        del held["stages"][1]["stage"]
        with self.assertRaises(ContractRefusal) as caught:
            templates.owned_resolution(held)
        self.assertIn("carry some", str(caught.exception))

    def test_a_submitted_record_names_its_own_stage(self):
        held = copy.deepcopy(fixtures.template_resolution(templates.IMPLEMENTATION_REVIEW_4)["submission"])
        documents.owned_submission(held)
        held["jobs"][0]["stages"][1]["stage"]["key"] = "implementation"
        with self.assertRaises(ContractRefusal):
            documents.owned_submission(held)
        held["jobs"][0]["stages"][1]["stage"]["key"] = "review"
        held["jobs"][0]["stages"][1]["stage"]["approval"] = "anyone"
        with self.assertRaises(ContractRefusal):
            documents.owned_submission(held)

    def test_a_malformed_record_is_refused(self):
        # 084B2a: `workers` is no fact any more; a tier is a non-negative integer and a provider text.
        for fact, value in (("workers", "implementation-review/4"), ("tier", -1), ("tier", "2"), ("tier", True),
                            ("provider", 7), ("provider", "open ai"), ("provider", "Claude"), ("colour", "red")):
            with self.subTest(fact=fact, value=value):
                held = copy.deepcopy(fixtures.template_resolution(templates.IMPLEMENTATION_REVIEW_4))
                held["stages"][1]["stage"][fact] = value
                with self.assertRaises(ContractRefusal):
                    templates.owned_resolution(held)

    def test_a_record_carries_a_stated_tier_and_provider(self):
        record = {"key": "research", "name": "Research", "role": "research", "kind": "produce", "depends_on": [],
                  "tier": 2, "provider": "claude"}
        self.assertEqual(stage_roles.owned_record(record), record)
        self.assertEqual(stage_roles.owned_record(dict(record, tier=0))["tier"], 0)
        # AN EDITED TIER in a saved resolution is a resolution this build no longer produces.
        held = copy.deepcopy(fixtures.template_resolution(templates.IMPLEMENTATION_REVIEW_4))
        held["stages"][1]["stage"]["tier"] = 2
        held["submission"]["jobs"][0]["stages"][1]["stage"]["tier"] = 2
        templates.owned_resolution(held)
        with self.assertRaises(ContractRefusal):
            templates.submission_for_admission(held)

    def test_schema_20_and_stage_kinds(self):
        # 084L (owner Round 11): schema 20 records no lane for a stage worker; the stage kinds are unchanged.
        self.assertEqual(schema.SCHEMA_VERSION, 20)
        self.assertEqual(documents.ORDINARY_STAGE_KINDS, ("implementation", "review", "integration", "design",
                                                          "design-review"))


class StoredPairs(JobManagerCase):
    """`episodes._stored_pair` over real stores, through the lookup."""

    def setUp(self):
        super().setUp()
        self.jobs = self.store()
        self.addCleanup(self.jobs.close)

    def created(self, version, job_id):
        held = fixtures.template_resolution(version, job_id=job_id)
        admitted_submit(self.jobs, held["submission"])
        fixtures.template_row(self.jobs, job_id, version, held,
                              submission_id=held["submission"]["submission_id"])
        return held

    def ids(self, found):
        return {slot: (one["stage_id"], one["kind"]) for slot, one in found.items()}

    def test_each_builtin_pairs_as_before(self):
        for at, version in enumerate(BUILTINS):
            job_id = f"job-{at}"
            with self.subTest(version=templates.short_name(version)):
                self.created(version, job_id)
                producer, review = (("design", "design-review") if version == templates.DESIGN_CODE_2
                                    else ("implementation", "review"))
                expected = {"implementation": (documents.stage_id(job_id, producer), "implementation"),
                            "review": (documents.stage_id(job_id, review), "review")}
                self.assertEqual(self.ids(episodes._stored_pair(self.jobs, job_id)), expected)
                self.assertEqual(self.ids(episodes._stored_pair(self.jobs, job_id, design=True)), expected)

    def test_opened_continuation_pairs_the_code_stages(self):
        self.created(templates.DESIGN_CODE_2, "job-dc")
        self.jobs._connection.execute(
            "INSERT INTO design_continuations (job_id, epoch, receipt, chains, invalidations, opened, launched) "
            "VALUES ('job-dc', 0, '{}', '[]', '[]', '{}', NULL)")
        self.assertEqual(self.ids(episodes._stored_pair(self.jobs, "job-dc")),
                         {"implementation": (documents.stage_id("job-dc", "implementation"), "implementation"),
                          "review": (documents.stage_id("job-dc", "review"), "review")})
        self.assertEqual(self.ids(episodes._stored_pair(self.jobs, "job-dc", design=True))["review"][0],
                         documents.stage_id("job-dc", "design-review"))

    def test_a_retry_reads_its_origins_frozen_records(self):
        """design-code/1's retry keeps its approval and names: the records come from the retained
        resolution of its lineage's root, never from another template or the registry."""
        self.created(templates.DESIGN_CODE, "job-d1")
        retry = fixtures.job("job-d1-retry-2", stages=[
            fixtures.stage("implementation"),
            fixtures.stage("review", depends_on=[{"job_id": "job-d1-retry-2", "kind": "implementation"}])])
        admitted_submit(self.jobs, fixtures.submission("sub-retry", jobs=[retry]))
        fixtures.fresh_attempt_row(self.jobs, "job-d1-retry-2", "job-d1", submission_id="sub-retry")
        self.assertEqual(stage_roles.origin_job(self.jobs, "job-d1-retry-2"), "job-d1")
        stages = stage_roles.job_stages(self.jobs, "job-d1-retry-2")
        self.assertEqual(stages, stage_roles.template_stages(templates.DESIGN_CODE))
        self.assertEqual(stage_roles.approval_after(stages[1]), "owner")

    def test_a_reserved_job_not_yet_submitted_is_refused_not_faulted(self):
        held = fixtures.template_resolution(templates.DESIGN_CODE_2, job_id="job-r")
        fixtures.template_row(self.jobs, "job-r", templates.DESIGN_CODE_2, held)
        with self.assertRaises(ContractRefusal) as caught:
            episodes._stored_pair(self.jobs, "job-r", design=True)
        self.assertIn("has no implementation or review stage", str(caught.exception))

    def test_a_directly_submitted_resolution_reads_its_submitted_records(self):
        """design-code/1's resolved submission admitted with no creation row keeps its approval and names."""
        held = fixtures.template_resolution(templates.DESIGN_CODE, job_id="job-s")
        admitted_submit(self.jobs, held["submission"])
        self.assertIsNone(stage_roles.origin_job(self.jobs, "job-s"))
        self.assertEqual(stage_roles.job_stages(self.jobs, "job-s"), stage_roles.template_stages(templates.DESIGN_CODE))
        self.assertEqual(self.ids(episodes._stored_pair(self.jobs, "job-s"))["review"][0],
                         documents.stage_id("job-s", "review"))

    def test_a_submission_with_some_records_is_refused(self):
        held = copy.deepcopy(fixtures.template_resolution(templates.DESIGN_CODE_2)["submission"])
        del held["jobs"][0]["stages"][2]["stage"]
        with self.assertRaises(ContractRefusal) as caught:
            documents.owned_submission(held)
        self.assertIn("carry some", str(caught.exception))

    def test_raw_submissions_pair_by_their_keys(self):
        stage, job = fixtures.stage, fixtures.job
        admitted_submit(self.jobs, fixtures.submission(jobs=[
            job("job-a", stages=[stage("implementation"),
                                 stage("review", depends_on=[{"job_id": "job-a", "kind": "implementation"}])]),
            job("job-d", stages=[stage("design"),
                                 stage("design-review", depends_on=[{"job_id": "job-d", "kind": "design"}]),
                                 stage("implementation", depends_on=[{"job_id": "job-d", "kind": "design-review"}]),
                                 stage("review", depends_on=[{"job_id": "job-d", "kind": "implementation"}])]),
            job("job-b", stages=[stage("implementation")]),
            job("job-i", stages=[stage("implementation"),
                                 stage("review", depends_on=[{"job_id": "job-i", "kind": "implementation"}]),
                                 stage("integration", depends_on=[{"job_id": "job-i", "kind": "review"}])])]))
        # An operation after the review is no template stage: the review still pairs with its producer.
        self.assertEqual(self.ids(episodes._stored_pair(self.jobs, "job-i"))["review"][0],
                         documents.stage_id("job-i", "review"))
        self.assertEqual(self.ids(episodes._stored_pair(self.jobs, "job-a"))["implementation"][0],
                         documents.stage_id("job-a", "implementation"))
        self.assertEqual(self.ids(episodes._stored_pair(self.jobs, "job-d")),
                         {"implementation": (documents.stage_id("job-d", "design"), "implementation"),
                          "review": (documents.stage_id("job-d", "design-review"), "review")})
        with self.assertRaises(ContractRefusal) as caught:
            episodes._stored_pair(self.jobs, "job-b")
        self.assertIn("has no review stage", str(caught.exception))
        self.assertEqual([one["key"] for one in stage_roles.job_stages(self.jobs, "job-d")],
                         ["design", "design-review", "implementation", "review"])


if __name__ == "__main__":
    unittest.main()
