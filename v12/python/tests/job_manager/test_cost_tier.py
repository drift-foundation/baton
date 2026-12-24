"""05C-2, 084T (DESIGN SCH-3c): a Job's default tier, each stage's tier, no automatic escalation and no review floor.

Over the REAL custody provider and Job store (`test_correction_hold.HoldCase`:
a real control store, line, writers, checkpoints and verdicts) with a real pool
activation that freezes a TIER MAP and real reservations; only the checkpoint
profile, the fence port and the Authority are deterministic fakes. No live
provider. The binding-set feasibility function itself is `tests.tools.test_binding_sets`'s.
"""

import os
import unittest
import unittest.mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (activate_pool, attempting, correction_hold, cost_tier, live_of,
                                   model_catalog, reserve, scheduler)
from baton_v12.job_manager.scheduler import POOL_SCHEMA
from baton_v12.job_manager import Unobserved, status  # 07F: `job status`'s waits and tiers come from the read's document

from tests.job_manager import test_correction_hold as holds
from tests.job_manager import test_review_driver as driver

SONNET = {"model": "claude-sonnet-5-5", "level": "medium", "reported_identity": "claude-sonnet-5-5"}
OPUS = {"model": "claude-opus-5-5", "level": "high", "reported_identity": "claude-opus-5-5"}
ASTRA = {"model": "gpt-6.3-astra", "level": "high", "reported_identity": "gpt-6.3-astra"}
ASTRA_MAX = {"model": "gpt-6.3-astra", "level": "max", "reported_identity": "gpt-6.3-astra"}
# The owner's tier map (`pool set-tier`): each provider serves tiers 1 and 2.
MAP = {"claude": {"1": SONNET, "2": OPUS}, "codex": {"1": ASTRA, "2": ASTRA_MAX}}


def worker(worker_id, lane, provider):
    """A pool worker: a provider account in an image. It carries no tier."""
    return {"worker_id": worker_id, "lane": lane, "provider": provider, "participant": "baton." + worker_id,
            "profile_name": "reference", "profile_digest": driver.PROFILE, "eligible_kinds": [lane]}


class TierCase(holds.HoldCase):

    INSTANCE = "/inst/instance.json"
    OVERLAY = "/inst/config/model-catalog.json"

    def frozen(self, tier_map=MAP, start_tier=1, version=2):
        """What a generation activated now freezes (`model_catalog.frozen`): the catalog's version and start tier,
        the instance's paths and its tier map with the tiers it serves."""
        catalog = model_catalog.load()
        catalog = dict(catalog, start_tier=start_tier, release=dict(catalog.get("release", {}), version=version))
        return model_catalog.frozen(catalog, self.INSTANCE.rpartition("/")[0], tier_map)

    def pool(self, *workers, tier_map=MAP, start_tier=1, legacy=False, version=2):
        """`legacy`: a generation activated before 05Q froze no catalog at all."""
        activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                  "workers": list(workers),
                                  **({} if legacy else {"catalog": self.frozen(tier_map, start_tier, version)})},
                      {one["participant"]: "principal:" + one["worker_id"] for one in workers})

    def reserved(self, kind):
        """Reserve the live episode of one stage, then release it as completed."""
        stage = self.live_stage(kind)
        allocation = reserve(self.jobs, stage)
        scheduler.release(self.jobs, stage["attempt_id"], "completed")
        return allocation, cost_tier.attempt_record(self.jobs, stage["attempt_id"])

    def live_stage(self, kind):
        """The stage as the sweep plans it: its live attempt, and a review's predecessor attempt."""
        held = self.stages()[kind]
        stage = attempting(held, live_of(self.jobs, held["stage_id"]))
        if kind == "review":
            stage[scheduler.PREDECESSOR_ATTEMPTS] = {
                "job-a/implementation": live_of(self.jobs, "job-a/implementation")["attempt_id"]}
        return stage

    def review_on(self, number, checkpoint):
        """An independent verdict on an existing checkpoint (an unchanged candidate)."""
        from baton_v12.job_manager import review_driver
        from baton_v12.worker_manager import record_verdict
        review_attempt = self.attempt(f"review-attempt-{number}", number, driver.REVIEWER, f"review-principal-{number}")
        attached = review_driver.prepare_review(
            self.control, checkpoint_id=checkpoint["checkpoint_id"], attempt_id=review_attempt, generation=number,
            reviewer_worker_id=f"review-worker-{number}", profile=self.profile)
        self.completed(review_attempt, review=True)
        verdict = record_verdict(self.control, attachment_id=attached["attachment_id"],
                                 disposition="changes-requested", profile=self.profile, port=self.port(driver.REVIEWER))
        return {"checkpoint_id": checkpoint["checkpoint_id"], "verdict_id": verdict["verdict_id"]}

    def runnable(self, commands):
        """06K: each command is complete (no placeholder), what the installed
        parser takes as written, and valid shell (`bash -n`)."""
        import shlex
        import subprocess
        from tests.tools import test_cli_help as cli
        self.assertTrue(commands)
        for command in commands:
            words = shlex.split(command)
            self.assertEqual(words[0], "baton-v12-stack", command)
            self.assertFalse([word for word in words if "<" in word], command)
            self.assertEqual(cli.invocation_problems(words[1:], cli.installed_leaves()), [], command)
            checked = subprocess.run(["bash", "-n", "-c", command], capture_output=True, text=True, timeout=30)
            self.assertEqual((checked.returncode, checked.stderr), (0, ""), command)

    def installed(self):
        """The Job store as an installed instance's: printed commands name this selector."""
        from baton_v12.job_manager import worker_lock
        return unittest.mock.patch.object(worker_lock, "selector_of", lambda store: self.INSTANCE)

    def shown_decision(self, job_id="job-a"):
        """R144 (owner rule 2026-12-21): what the owner SEES of a held decision -- the status document's phase
        facts (`job status`, the TUI) and the decision actions -- as the printed command lines, in order."""
        from tools import job_observation
        document = status(self.jobs, Unobserved(), observed_at=holds.NOW)
        job = next(one for one in document["jobs"] if one["job_id"] == job_id)
        view = job_observation.job_view(document, job)
        facts = [fact for phase in view["phases"] for fact in phase["facts"]]
        actions = job_observation.decision_actions(job, view["phases"])
        return facts, [one["command"] for one in actions if one.get("verbatim")]

    def rejected(self, round_):
        """The changes-requested verdict's round: noted (no-progress count), then corrected."""
        cost_tier.note_verdict(self.jobs, self.control, job_id="job-a", verdict_id=round_["verdict_id"])
        return self.correct(round_)

    def lane(self, lane):
        return [dict(one, canonical_principal="principal:" + one["worker_id"])
                for one in scheduler.pool_workers(self.jobs) if one["lane"] == lane]


class TheJobTier(TierCase):
    """084T: a Job's default tier is the owner's --tier, else the instance's start tier; each attempt journals the
    tier map's selection for its worker's provider at that tier. No design-proposed tier, no review floor."""

    def test_a_fresh_run_runs_the_instance_start_tier_on_the_map_entry_of_each_workers_provider(self):
        self.pool(worker("impl-claude", "implementation", "claude"), worker("review-codex", "review", "codex"))
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"], record["model"]),
                         ("impl-claude", 1, "start", "claude-sonnet-5-5@medium"))
        self.assertEqual(record["selection"], {"provider": "claude", "tier": 1, "requested_model": "claude-sonnet-5-5",
                                               "reasoning_level": "medium", "reported_identity": "claude-sonnet-5-5"})
        allocation, record = self.reserved("review")
        self.assertEqual((allocation["worker_id"], record["tier"], record["model"]),
                         ("review-codex", 1, "gpt-6.3-astra@high"))
        self.assertEqual([(one["tier"], one["reason"]) for one in cost_tier.run_records(self.jobs, "job-a")],
                         [(1, "start")])
        self.assertEqual(cost_tier.attempt_text(record), "Cost tier 1 (the instance's start tier)")

    def test_an_instance_start_tier_is_every_unnamed_stages_tier_and_the_owner_tier_wins(self):
        self.pool(worker("impl-claude", "implementation", "claude"), worker("review-codex", "review", "codex"),
                  start_tier=2)
        self.assertEqual(cost_tier.start_of(self.jobs, driver.WORK_A)["tier"], 2)
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=1, request_id="r-1", origin="job create")
        allocation, record = self.reserved("implementation")
        # Down from the start tier, as the owner asked: no floor and no nearest tier.
        self.assertEqual((record["tier"], record["reason"], record["model"]), (1, "owner", "claude-sonnet-5-5@medium"))
        allocation, record = self.reserved("review")
        self.assertEqual((record["tier"], record["reason"]), (1, "owner"))

    def research(self, kind="research", attempt="research-attempt-1"):
        """Journal the reservation of one MANUAL operation attempt of Run job-a on the pool's first worker (the
        reservation's own call, `cost_tier.journal` with no binding-set tiering), in one store transaction."""
        stage = {"job_id": "job-a", "kind": kind, "stage_id": "job-a/" + kind, "episode": 1, "attempt_id": attempt,
                 "work_id": driver.WORK_A}
        selected = scheduler.pool_workers(self.jobs)[0]
        from baton_v12.job_manager.store import job_signature
        self.jobs.transact("test-09y-" + attempt, "test.09y", job_signature("test.09y", {"attempt": attempt}),
                           lambda connection: (
            cost_tier.journal(self.jobs, connection, stage, selected, None), {})[1])
        return cost_tier.attempt_record(self.jobs, attempt)

    def test_the_manual_research_operation_runs_the_map_entry_at_the_jobs_tier(self):
        """09Y (owner ruling 2026-12-24): the research operation is no template stage, yet it runs the tier map's
        entry for its worker's provider at the Job's tier (the owner's, else the start tier), delivered as the
        assignment context's `operation` member; other operations run no tier selection."""
        from baton_v12.job_manager import native_handoffs
        self.pool(worker("impl-claude", "implementation", "claude"), start_tier=2)
        record = self.research()
        self.assertEqual((record["tier"], record["reason"], record["model"]), (2, "start", "claude-opus-5-5@high"))
        selection = cost_tier.assigned_selection(self.jobs, "research-attempt-1")
        self.assertEqual(native_handoffs.assignment_operation(self.jobs, job_id="job-a", stage_key="research",
                                                              selection=selection),
                         {"tier": 2, "provider": "claude", "model": "claude-opus-5-5", "level": "high",
                          "reported_identity": "claude-opus-5-5"})
        # THE PUBLISHED CONTEXT, by the template stage's own composer (`assignment_context`): the operation member.
        composed = native_handoffs.assignment_context(self.jobs, None, None, role="research", job_id="job-a",
                                                      stage_id="job-a/research", stage_key="research", episode=1,
                                                      outputs=[], selection=selection)
        self.assertEqual(composed, {"schema": native_handoffs.CONTEXT_SCHEMA, "role": "research", "job_id": "job-a",
                                    "operation": {"tier": 2, "provider": "claude", "model": "claude-opus-5-5",
                                                  "level": "high", "reported_identity": "claude-opus-5-5"}})
        # The worker's own composed selection (no tier map applied) delivers no operation member.
        self.assertIsNone(native_handoffs.assignment_operation(self.jobs, job_id="job-a", stage_key="research",
                                                               selection={"provider": "claude", "cli_build": "1"}))
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=1, request_id="r-1", origin="job create")
        record = self.research(attempt="research-attempt-2")
        self.assertEqual((record["tier"], record["reason"], record["model"]), (1, "owner", "claude-sonnet-5-5@medium"))
        self.assertIsNone(self.research("publication", "publication-attempt-1"))
        self.assertIsNone(native_handoffs.assignment_operation(
            self.jobs, job_id="job-a", stage_key="publication",
            selection=cost_tier.assigned_selection(self.jobs, "research-attempt-1")))

    def test_a_research_operation_with_no_map_entry_is_refused_naming_set_tier(self):
        self.pool(worker("impl-claude", "implementation", "claude"), tier_map={"codex": {"1": ASTRA}})
        with self.installed(), self.assertRaises(ContractRefusal) as raised:
            self.research()
        self.assertIn("the research phase of Run job-a runs on worker impl-claude (provider claude), and no tier map "
                      "entry serves the Job's tier 1 for it", raised.exception.message)
        self.assertIn("pool set-tier", raised.exception.message)
        self.assertIsNone(cost_tier.attempt_record(self.jobs, "research-attempt-1"))
        # Owner ruling 2026-12-24: ONE STRUCTURED REFUSAL naming that provider's own setter at the Job's tier.
        self.assertEqual(self.setters(raised.exception), [
            ["pool", "set-tier", "claude", "1", "<model>@<level>", "--reported-identity", "<identity>", "--instance",
             self.INSTANCE]])

    def setters(self, refusal):
        from baton_v12 import exits
        return [one["command"][1:] for one in exits.carried(refusal) if one["label"] == "set-tier"]

    def test_a_design_proposed_tier_is_never_read(self):
        """O12 (owner 2026-12-21): only the Job's default and each stage's own tier."""
        from baton_v12.job_manager import design_approval
        self.assertFalse(hasattr(cost_tier, "design_tier"))
        with unittest.mock.patch.object(design_approval, "continuation", return_value={
                "receipt": {"assignment": {"tier": 2, "tier_reason": "touches the scheduler"},
                            "tier_catalog_version": model_catalog.version()}}):
            self.pool(worker("impl-claude", "implementation", "claude"), worker("review-codex", "review", "codex"))
            self.assertEqual(cost_tier.start_of(self.jobs, driver.WORK_A, "job-a")["reason"], "start")

    def test_a_tier_no_provider_maps_holds_naming_the_set_tier_command(self):
        self.pool(worker("impl-claude", "implementation", "claude"), worker("review-codex", "review", "codex"),
                  tier_map={"claude": {"1": SONNET}, "codex": {"1": ASTRA}}, start_tier=3)
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, self.live_stage("implementation"))
        impossible = caught.exception.impossible
        self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "cost-tier"))
        self.assertIn("runs at tier 3, and no tier map entry serves it for claude", impossible["cause"])
        self.assertEqual(impossible["fixes"][0], scheduler.SET_TIER_FIX)
        # R144 (review r2 #9): the advice is prose; the instance's commands travel as the decision's exits, and the
        # status lines print each argv whole.
        self.assertEqual(impossible["advice"], cost_tier.UNTIERED_SET_ADVICE)
        # Owner ruling 2026-12-24: the set-tier exits are each lacking provider's own setter at the stage's tier.
        self.assertEqual(impossible["exits"], cost_tier.untiered_exits({"instance": self.INSTANCE},
                                                                       needs=[("claude", 3), ("codex", 3)]))
        self.assertEqual([one["command"][1:5] for one in impossible["exits"] if one["label"] == "set-tier"],
                         [["pool", "set-tier", "claude", "3"], ["pool", "set-tier", "codex", "3"]])
        # R144 (review r3 item 9): the owner SEES every command -- stop, each set-tier, start -- each verbatim, as a
        # decision action and as a status fact, never 0.
        import shlex
        with self.installed():
            facts, actions = self.shown_decision()
        lines = [shlex.join(one["command"]) for one in impossible["exits"] if one["command"]]
        self.assertEqual([" ".join(line.split(" ")[1:3]) for line in lines],
                         ["instance stop", "pool set-tier", "pool set-tier", "instance start"])
        self.assertEqual(actions, lines)
        for line in lines:
            self.assertTrue(any(fact.endswith(line) for fact in facts), line)
        self.assertEqual(scheduler.allocation_rows(self.jobs, "job-a/implementation"), [])

    def test_a_historical_escalation_or_design_record_is_never_authority(self):
        self.assertEqual(cost_tier.authorized([{"reason": "start"}, {"reason": "escalation"}, {"reason": "design"},
                                               {"reason": "owner"}]),
                         [{"reason": "start"}, {"reason": "owner"}])

    def test_a_reassignment_target_must_keep_a_feasible_binding_set(self):
        """05Q review r3, 084T: a target the next reservation would re-pick -- here, under required provider
        diversity, a reviewer of the producer's provider, which cannot run the delivery review -- is refused before
        binding, naming the ones it keeps. Owner Round 13: without required diversity it is kept (preferred)."""
        self.pool(worker("impl-claude", "implementation", "claude"), worker("review-codex", "review", "codex"),
                  worker("review-claude", "review", "claude"))
        self.reserved("implementation")
        stage = self.live_stage("review")
        self.assertEqual(cost_tier.fresh_choice(self.jobs, stage, self.lane("review")), {"review-codex", "review-claude"})
        actor = dict(participant="owner", principal="owner-principal", uid=0, authority_uuid=driver.UUID)
        with unittest.mock.patch.object(scheduler, "run_diversity", lambda store, job_id: "required"):
            self.assertEqual(cost_tier.fresh_choice(self.jobs, stage, self.lane("review")), {"review-codex"})
            with self.assertRaises(ContractRefusal) as caught:
                scheduler.reassign(self.jobs, operation_id="move", job_id="job-a", role="review",
                                   worker_id="review-claude", expected_worker_id="review-codex", actor=actor)
        self.assertIn("is in no binding set that can run every stage", caught.exception.message)
        self.assertIn("choose one of: review-codex", caught.exception.message)

    def test_a_generation_without_a_tier_map_applies_no_selection(self):
        self.pool(worker("impl-claude", "implementation", "claude"), worker("review-codex", "review", "codex"),
                  tier_map=None)
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record), ("impl-claude", None))
        self.assertIsNone(cost_tier.summary(self.jobs, "job-a"))


class NoAutomaticEscalation(TierCase):
    """Owner ruling 2026-12-17: tiers above the start are the owner's
    nomination only. No-progress rounds are counted and shown with the
    owner's commands; nothing moves the tier."""

    def setUp(self):
        super().setUp()
        self.pool(worker("impl-1", "implementation", "claude"), worker("review-2", "review", "codex"))

    def test_two_no_progress_rounds_keep_the_tier_and_status_names_the_nomination_commands(self):
        from tools import job_observation
        allocation, _ = self.reserved("implementation")
        self.assertEqual(allocation["worker_id"], "impl-1")
        self.assertEqual(self.reserved("review")[0]["worker_id"], "review-2")
        based = None
        for number in (1, 2, 3):
            one = self.round(number, "changes-requested", based=based)
            self.rejected(one)
            based = one["checkpoint_id"]
            allocation, record = self.reserved("implementation")
            self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-1", 1, "start"))
            self.reserved("review")
        self.assertEqual([one["reason"] for one in cost_tier.run_records(self.jobs, "job-a")], ["start"])
        with self.installed():
            summary = cost_tier.summary(self.jobs, "job-a", driver.WORK_A)
            document = self.projected()
            from tools import work_show
            shown = work_show._tiers(status(self.jobs, Unobserved(), observed_at=self.jobs._now(), job_ids=["job-a"]), ["job-a"])  # 07F: the read's document
        self.assertEqual((summary["start"], summary["current"], summary["no_progress_rounds"], summary["nominated_tier"]),
                         (1, 1, 2, 2))
        # The owner's exits are structured, each command complete: cancel THIS Run, then re-run the Job at tier 2.
        self.assertEqual([one["label"] for one in summary["nominate"]], ["cancel", "re-run"])
        cancel, replace = [one["command"] for one in summary["nominate"]]
        self.assertEqual(cancel, f"baton-v12-stack job cancel {driver.WORK_A} --run job-a --instance {self.INSTANCE} "
                                 f"--reason '2 no-progress round(s) at cost tier 1; the owner nominates tier 2'")
        self.assertIn(f"job replace-run {driver.WORK_A} --instance {self.INSTANCE} --expect-run job-a --request-id ", replace)
        self.assertTrue(replace.endswith(" --tier 2"), replace)
        self.runnable([cancel, replace])
        # `job status J` shows them for the Job's current Run.
        self.assertEqual(shown, [dict(run="job-a", current=1, no_progress_rounds=2, nominated_tier=2,
                                      nominate=summary["nominate"])])
        # The TUI: the count in the summary, each command a verbatim fact of the detail that is never cut.
        from tools import job_tui
        said = job_observation.tier_summary({"cost_tier": summary})
        self.assertIn("2 no-progress round(s), tier 2 only by the owner's nomination", said)
        # 083: the TIER cell is the Job's tier number only; 084T's tier-map model@level is the phase worker's.
        self.assertEqual(job_observation.tier_cell({"cost_tier": summary}), "1")
        job = next(one for one in document["jobs"] if one["job_id"] == "job-a")
        phases = job_observation.job_view(document, job)["phases"]
        facts = phases[0]["facts"]
        # 084T: the implementation phase's worker names the model@level its tier map selection ran.
        self.assertIn("claude claude-sonnet-5-5@medium", [one.get("served_by") for one in phases])
        self.assertIn(job_observation.COMMAND_FACT + cancel, facts)
        self.assertIn(job_observation.COMMAND_FACT + replace, facts)
        view = job_observation.job_view(document, job)
        for columns in (200, 80):
            block = job_tui._phase_block(view["phases"][0], True, columns)
            for command in (cancel, replace):
                expected = job_tui.command_lines(job_observation.COMMAND_FACT.rstrip(), command, columns, indent=6)
                self.assertTrue(any(block[at:at + len(expected)] == expected for at in range(len(block))), (columns, block))
        # THE OWNER'S --tier MOVES IT: the replacement Run starts at the nominated tier.
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=2, request_id="r-2", origin="job replace-run")
        self.assertEqual(cost_tier.start_of(self.jobs, driver.WORK_A, "job-b"),
                         {"tier": 2, "reason": "owner", "detail": "owner --tier (job replace-run)"})

    def test_the_repeated_verdict_the_allowance_holds_on_is_counted(self):
        """06K review r1: the Run held on its allowance at a repeated verdict
        never ends that attempt; its no-progress round still counts."""
        self.reserved("implementation")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        cost_tier.note_verdict(self.jobs, self.control, job_id="job-a", verdict_id=first["verdict_id"])
        self.correct(first, configured=1)
        self.reserved("implementation")
        self.reserved("review")
        second = self.round(2, "changes-requested", based=first["checkpoint_id"])
        cost_tier.note_verdict(self.jobs, self.control, job_id="job-a", verdict_id=second["verdict_id"])
        held = correction_hold.hold_exhausted(self.jobs, self.control, job_id="job-a", answered=self.answered(second),
                                              configured=1)
        self.assertEqual((held["used"], held["allowance"]), (1, 1))
        summary = cost_tier.summary(self.jobs, "job-a", driver.WORK_A)
        self.assertEqual((summary["no_progress_rounds"], summary["nominated_tier"]), (1, 2))

    def test_an_unchanged_candidate_below_the_top_takes_the_054_hold_and_keeps_the_tier(self):
        self.reserved("implementation")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        held = correction_hold.hold_identical(self.jobs, self.control, job_id="job-a",
                                              checkpoint_id=again["checkpoint_id"])
        self.assertEqual(held["reason"], correction_hold.IDENTICAL)
        self.assertEqual(cost_tier.summary(self.jobs, "job-a")["current"], 1)
        self.assertFalse(hasattr(cost_tier, "escalate_unchanged"))

    def test_rounds_with_empty_findings_never_count_as_repeats(self):
        """05C-2 review 1: an empty findings output cannot repeat."""
        completed = self.completed

        def emptied(attempt_id, review=False):
            completed(attempt_id, review=review)
            if review:
                self.control._connection.execute(
                    "UPDATE output_artifacts SET bytes = 0 WHERE runtime_attempt_id = ? AND output_name = 'findings'",
                    (attempt_id,))
        self.completed = emptied
        self.reserved("implementation")
        self.reserved("review")
        based = None
        for number in (1, 2, 3):
            one = self.round(number, "changes-requested", based=based)
            self.rejected(one)
            based = one["checkpoint_id"]
            self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-1")
            self.reserved("review")
        records = cost_tier._records(self.jobs, cost_tier.KIND_ROUND, "job-a")
        self.assertEqual([(one["findings_digest"], one["repeats"]) for one in records], [(None, False)] * 3)
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual(summary["no_progress_rounds"], 0)
        self.assertNotIn("nominate", summary)


class TiersOfAnotherCatalogVersion(TierCase):
    """05Q (owner 2026-12-16): a tier is recorded with the scale it was named on; 084T: the tier map, frozen in the
    pool generation, is part of that scale's identity (owner ruling R2: the configured generation)."""

    def test_a_tier_is_validated_and_recorded_against_one_scale_and_a_stale_generation_refuses(self):
        """Review r3: `owner_scale` is read before the command mutates the
        Job; a generation that froze another scale refuses with its fix."""
        import json, tempfile
        workers = [worker("impl-1", "implementation", "claude"), worker("review-1", "review", "codex")]
        with tempfile.TemporaryDirectory() as root:
            self.pool(*workers, legacy=True)
            with self.assertRaises(ContractRefusal) as caught:
                cost_tier.owner_scale(self.jobs, root)
            said = caught.exception.message
            self.assertIn("--tier cannot be recorded yet: the active pool generation was activated under a build before "
                          "model catalog versions (rc.9's catalog v1)", said)
            self.assertIn("`baton-v12-stack pool refresh --instance " + os.path.join(root, "instance.json") + "`", said)
            # Review r4 (a): the one command, then the rerun; no running stack is demanded.
            self.assertIn("the stack need not be running", said)
            self.assertNotIn("restart the stack, then", said)
            self.assertEqual(cost_tier._work_records(self.jobs, cost_tier.KIND_JOB, driver.WORK_A), [])
            release = model_catalog.frozen(model_catalog.load(), root, MAP)
            activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                      "workers": workers, "catalog": release},
                          {"baton.impl-1": "principal:impl-1", "baton.review-1": "principal:review-1"})
            # 084T: the tiers are the ones the frozen tier map serves.
            scale = cost_tier.owner_scale(self.jobs, root)
            self.assertEqual((scale["version"], scale["tiers"]), (2, [1, 2]))
            with self.assertRaises(ContractRefusal) as caught:
                cost_tier.check_tier(3, tiers=scale["tiers"])
            self.assertIn("--tier 3 is a tier no provider's tier map entry serves (the tier map serves 1, 2)",
                          caught.exception.message)
            # R144 (review r1 #9): the remedy travels as an exit, its argv the one `pool set-tier` spelling.
            from baton_v12 import command_line, exits
            (held_exit,) = exits.exits_of(caught.exception)
            from tools import command_errors
            self.assertIn(command_line.text(held_exit["command"][1:]),
                          command_errors.exit_lines(command_errors.relayed(caught.exception, "refused"))[-1])
            self.assertEqual(held_exit["command"], command_line.argv(model_catalog.set_tier_argv(tier=3)))
            self.assertEqual(held_exit["fill"], ["<provider>", "<model>@<level>", "<identity>", "<instance>"])
            held = cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=2, request_id="r", origin="job create",
                                               scale=scale)
            self.assertEqual((held["tier"], held["catalog_version"]), (2, 2))
            # The overlay moved the start tier and the pool was not refreshed: refused, naming both scales.
            os.makedirs(os.path.join(root, "config"))
            with open(model_catalog.overlay_path(root), "w") as overlay:
                json.dump({"schema": model_catalog.SCHEMA, "models": [], "start_tier": 2}, overlay)
            with self.assertRaises(ContractRefusal) as caught:
                cost_tier.owner_scale(self.jobs, root)
            self.assertIn("activated under model catalog v2 (start tier 1), and this instance's model catalog and tier "
                          "map are now v2 (start tier 2)", caught.exception.message)

    def test_a_tier_named_for_a_refreshed_pool_is_accepted_and_its_dispatch_waits_for_the_activation(self):
        """05Q review r4, decision (a) (DESIGN JR-2): a stale ACTIVE
        generation is no acceptance gate. Once the configured pool was
        refreshed (here the validated answer `tools.pool.configured_scale`
        gives, SIMULATED as a callable; the real one is exercised in
        tests.tools.test_pool_apply), the tier is accepted against that
        scale and recorded with the generation it waits for; until that
        generation is active no worker is reserved, and then it applies."""
        import tempfile
        workers = [worker("impl-1", "implementation", "claude"), worker("review-1", "review", "codex")]
        with tempfile.TemporaryDirectory() as root:
            self.pool(*workers, legacy=True)
            active = scheduler.active_generation(self.jobs)["generation"]
            release = model_catalog.frozen(model_catalog.load(), root, MAP)
            # A configured pool that is not ahead of the active one, or of another scale, is no basis.
            ahead = {"generation": active + 1, "configured": active + 1, "refreshed": True, "catalog": release}
            for pending in (None, dict(ahead, generation=active, configured=active),
                            dict(ahead, configured=active, refreshed=False),
                            dict(ahead, catalog=dict(release, start_tier=2))):
                with self.subTest(pending=pending), self.assertRaises(ContractRefusal):
                    cost_tier.owner_scale(self.jobs, root, configured=lambda: pending)
            scale = cost_tier.owner_scale(self.jobs, root, configured=lambda: ahead)
            self.assertEqual((scale["version"], scale["tiers"], scale["awaits_generation"]), (2, [1, 2], active + 1))
            held = cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=2, request_id="r-1",
                                               origin="job replace-run", scale=scale)
            self.assertEqual((held["tier"], held["catalog_version"], held["awaits_generation"]), (2, 2, active + 1))
            waiting = cost_tier.awaited(self.jobs, driver.WORK_A)
            self.assertEqual((waiting["tier"], waiting["awaits_generation"], waiting["active_generation"]),
                             (2, active + 1, active))
            # Activated with the tier map: DISPATCH IS DEFERRED while the owner's tier waits for its generation.
            activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "staged", "separation_class": "provider-diverse",
                                      "workers": workers, "catalog": dict(release, start_tier=1)},
                          {"baton.impl-1": "principal:impl-1", "baton.review-1": "principal:review-1"})
            self.assertEqual(scheduler.active_generation(self.jobs)["generation"], active + 1)
            cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=2, request_id="r-2",
                                        origin="job replace-run", scale=dict(scale, awaits_generation=active + 2))
            with self.assertRaises(ContractRefusal) as caught:
                reserve(self.jobs, self.live_stage("implementation"))
            impossible = caught.exception.impossible
            self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "cost-tier"))
            self.assertIn(f"the owner's --tier 2 (job replace-run) was recorded for pool generation {active + 2}",
                          impossible["cause"])
            self.assertIn(f"this store's active pool generation is {active + 1}", impossible["cause"])
            # 07Z (07R review r5): the installed lifecycle commands, never a `just` line a release cannot run; R144:
            # carried as the decision's exits.
            self.assertIn("restart the stack (the commands below)", impossible["advice"])
            self.assertEqual([one["command"][1:3] for one in impossible["exits"]],
                             [["instance", "stop"], ["instance", "start"], ["pool", "refresh"]])
            self.assertNotIn("just ", impossible["advice"])
            self.assertEqual(impossible["fixes"], [scheduler.CANCEL_FIX])
            # R144 (review r3 item 9): the owner SEES the three commands the advice points at, each verbatim, as a
            # decision action and as a status fact (r3 reproduced 0).
            import shlex
            from tools import job_observation
            with self.installed():
                facts, actions = self.shown_decision()
            lines = [shlex.join(one["command"]) for one in impossible["exits"]]
            self.assertEqual(len(lines), 3)
            self.assertEqual(actions, lines)
            for line in lines:
                self.assertIn(job_observation.COMMAND_FACT + line, facts)
            self.assertEqual(cost_tier.run_records(self.jobs, "job-a"), [])
            self.assertEqual(scheduler.allocation_rows(self.jobs, "job-a/implementation"), [])
            # The next start activates the refreshed pool: the tier applies as named.
            activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                      "workers": workers, "catalog": release},
                          {"baton.impl-1": "principal:impl-1", "baton.review-1": "principal:review-1"})
            self.assertEqual(scheduler.active_generation(self.jobs)["generation"], active + 2)
            self.assertIsNone(cost_tier.awaited(self.jobs, driver.WORK_A))
            allocation, record = self.reserved("implementation")
            self.assertEqual((allocation["worker_id"], record["tier"], record["reason"], record["model"]),
                             ("impl-1", 2, "owner", "claude-opus-5-5@high"))

    def test_changing_a_tier_map_entry_is_another_scale_though_the_tiers_are_the_same(self):
        """Owner ruling R2 (05Q review r5, blocker A), 084T: the scale's identity is the CONFIGURED POOL
        GENERATION, never the tier list. Claude's tier 1 entry moves from Sonnet to Opus and version, start tier and
        tiers stay exactly as the active generation froze them; a `--tier 1` named then still takes the refresh
        validation and the dispatch hold, and the activated map's entry is what runs. (The configured pool's answer
        is SIMULATED as a callable here; the real read is exercised in tests.tools.test_pool_apply.)"""
        import tempfile
        workers = [worker("impl-1", "implementation", "claude"), worker("review-1", "review", "codex")]
        resolved = {"baton.impl-1": "principal:impl-1", "baton.review-1": "principal:review-1"}
        moved = dict(MAP, claude={"1": OPUS, "2": OPUS})
        with tempfile.TemporaryDirectory() as root:
            pooled = lambda held: {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                   "workers": workers, "catalog": model_catalog.frozen(model_catalog.load(), root, held)}
            activate_pool(self.jobs, pooled(MAP), resolved)
            active = scheduler.active_generation(self.jobs)["generation"]
            release = pooled(MAP)["catalog"]
            answer = {"generation": active, "configured": active, "refreshed": True, "catalog": release}
            # In step: the configured pool IS the active generation.
            self.assertNotIn("awaits_generation", cost_tier.owner_scale(self.jobs, root, configured=lambda: answer))
            # The tier map moved; the pool was not refreshed yet: refused with the one command.
            stale = dict(answer, generation=active + 1, refreshed=False)
            with self.assertRaises(ContractRefusal) as caught:
                cost_tier.owner_scale(self.jobs, root, configured=lambda: stale)
            self.assertIn(f"it names pool generation {active} and this runtime, model catalog and tier map mint "
                          f"generation {active + 1}", caught.exception.message)
            self.assertIn("`baton-v12-stack pool refresh --instance " + os.path.join(root, "instance.json") + "`",
                          caught.exception.message)
            # Refreshed: accepted for the configured generation, although every scale fact is unchanged.
            ahead = dict(answer, generation=active + 1, configured=active + 1, catalog=pooled(moved)["catalog"])
            scale = cost_tier.owner_scale(self.jobs, root, configured=lambda: ahead)
            self.assertEqual(([scale[key] for key in ("version", "start_tier", "tiers")], scale["awaits_generation"]),
                             ([release[key] for key in ("version", "start_tier", "tiers")], active + 1))
            cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=1, request_id="r-1", origin="job create",
                                        scale=scale)
            # THE DISPATCH HOLD: nothing is reserved on the generation whose map still names Sonnet.
            with self.assertRaises(ContractRefusal) as caught:
                reserve(self.jobs, self.live_stage("implementation"))
            impossible = caught.exception.impossible
            self.assertEqual((impossible["state"], impossible["filter"], impossible["fixes"]),
                             ("DECISION", "cost-tier", [scheduler.CANCEL_FIX]))
            self.assertIn(f"was recorded for pool generation {active + 1}", impossible["cause"])
            self.assertEqual(scheduler.allocation_rows(self.jobs, "job-a/implementation"), [])
            # Through the activation: the moved entry is what tier 1 runs.
            activate_pool(self.jobs, pooled(moved), resolved)
            self.assertEqual(scheduler.active_generation(self.jobs)["generation"], active + 1)
            allocation, record = self.reserved("implementation")
            self.assertEqual((record["tier"], record["reason"], record["model"]), (1, "owner", "claude-opus-5-5@high"))

    def test_a_bound_requests_tier_and_kind_are_journalled_in_one_act_and_found_by_their_request_id(self):
        """Owner ruling 2026-12-16 (05Q review r6): what a request id asks is
        bound by the Authority; the tier and kind records here are DERIVED
        from that binding -- written in one act with the scale facts it
        proved, replayed by a retry with nothing current consulted -- and
        the records of one request id are found whatever Job they name."""
        self.pool(worker("impl-1", "implementation", "claude"), worker("review-1", "review", "codex"))
        self.assertEqual(cost_tier.requested(self.jobs, "r-1"), {"tier": None, "fit": None})
        self.assertEqual(cost_tier.requested(None, "r-1"), {"tier": None, "fit": None})
        held = dict(work_id=driver.WORK_A, request_id="r-1", origin="job create", tier=2, fit="docs", catalog_version=2,
                    awaits_generation=7)
        tier, fit = cost_tier.record_asked(self.jobs, held)
        self.assertEqual((tier["tier"], tier["catalog_version"], tier["awaits_generation"], tier["origin"], fit["fit"]),
                         (2, 2, 7, "job create", "docs"))
        self.assertEqual(cost_tier.record_asked(self.jobs, held), (tier, fit))
        self.assertEqual(cost_tier.requested(self.jobs, "r-1"), {"tier": tier, "fit": fit})
        self.assertEqual(cost_tier.fit_of(self.jobs, driver.WORK_A), "docs")
        # One of the two alone, and neither.
        only = cost_tier.record_asked(self.jobs, dict(held, request_id="r-2", tier=None, awaits_generation=None))
        self.assertEqual((only[0], only[1]["fit"]), (None, "docs"))
        self.assertEqual(cost_tier.requested(self.jobs, "r-2")["tier"], None)
        self.assertEqual(cost_tier.record_asked(self.jobs, dict(held, request_id="r-3", tier=None, fit=None)), (None, None))
        # A build before bindings journalled a tier alone, for whatever Job.
        cost_tier.record_owner_tier(self.jobs, work_id="another-work", tier=1, request_id="r-old", origin="job revise")
        found = cost_tier.requested(self.jobs, "r-old")
        self.assertEqual((found["tier"]["work_id"], found["tier"]["origin"], found["fit"]), ("another-work", "job revise", None))

    def test_a_completed_tier_request_replays_its_record_whatever_the_catalog_says_now(self):
        """05Q review r4 (owner blocker 2): the request's own record comes
        first. A replay keeps the ORIGINAL tier and scale and consults
        nothing current; another tier under the same id refuses."""
        self.pool(worker("impl-1", "implementation", "claude"), worker("review-1", "review", "codex"))
        scale = {"version": 2, "start_tier": 1, "tiers": [1, 2, 3, 5]}
        first = cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=5, request_id="r-1",
                                            origin="job create", scale=scale)
        self.assertIsNone(cost_tier.replayed_owner_tier(self.jobs, work_id=driver.WORK_A, tier=5, request_id="r-2",
                                                        origin="job create"))
        # Today's scale no longer places tier 5: the replay does not look.
        self.assertEqual(cost_tier.replayed_owner_tier(self.jobs, work_id=driver.WORK_A, tier=5, request_id="r-1",
                                                       origin="job create"), first)
        self.assertEqual(cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=5, request_id="r-1",
                                                     origin="job create", scale={"version": 2, "start_tier": 1,
                                                                                 "tiers": [1, 2, 3]}), first)
        with self.assertRaises(ContractRefusal) as caught:
            cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=2, request_id="r-1", origin="job create")
        self.assertIn("request id r-1 already recorded --tier 5 for this Job with job create", caught.exception.message)
        self.assertIn('use a fresh --request-id (e.g. "$(uuidgen)")', caught.exception.message)
        self.assertEqual(len(cost_tier._work_records(self.jobs, cost_tier.KIND_JOB, driver.WORK_A)), 1)

    def test_a_v1_round_is_never_counted_on_v2(self):
        """05Q review r2: no-progress marks are of one tier scale; an
        unchanged candidate takes Job 054's hold on either."""
        workers = [worker("impl-1", "implementation", "claude"), worker("review-1", "review", "codex")]
        self.pool(*workers, version=1)
        self.reserved("implementation")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        held = correction_hold.hold_identical(self.jobs, self.control, job_id="job-a",
                                              checkpoint_id=again["checkpoint_id"])
        self.assertEqual(held["reason"], correction_hold.IDENTICAL)
        self.assertEqual([one["catalog_version"] for one in cost_tier._records(self.jobs, cost_tier.KIND_ROUND, "job-a")], [1])
        repeated = dict(cost_tier._records(self.jobs, cost_tier.KIND_ROUND, "job-a")[0], repeats=True, findings_digest="d")
        with unittest.mock.patch.object(cost_tier, "_records", lambda store, kind, job_id: [repeated]):
            self.assertEqual(len(cost_tier._no_progress(self.jobs, "job-a")), 1)
            self.pool(*workers, version=2)
            self.assertEqual(cost_tier._no_progress(self.jobs, "job-a"), {})

    def test_current_tiers_are_named_and_older_ones_marked(self):
        from tools import job_observation
        self.assertEqual(job_observation.attempt_tier_text(
            {"tier": 2, "reason": "owner", "catalog_version": 2, "model": "claude-opus-5-5@high",
             "level_basis": "configured"}),
            "cost tier 2 strong (the owner's --tier) on claude-opus-5-5@high (configured level, requested; not confirmed by "
            "the provider)")
        self.assertEqual(job_observation.attempt_tier_text({"tier": 4, "reason": "start"}),
                         "cost tier 4 (catalog v1) (the Run's starting tier)")
        self.assertEqual(job_observation.tier_cell({"cost_tier": {"start": 1, "current": 0, "catalog_version": 2}}), "0")


class TheDesignProposedTier(unittest.TestCase):

    def test_an_approval_binds_the_next_stages_tier_and_records_no_proposed_one(self):
        """O12, 084E1: the approval document is computed from frozen facts -- the next stage's own tier, else the
        Job's default tier (`start_of`), the worker its slot binds and what that worker runs at the tier: the tier
        map's entry for its provider, else (review r1 4) its own composed selection -- and takes no owner- or
        design-proposed tier."""
        import inspect
        from baton_v12.job_manager import design_approval
        self.assertEqual(list(inspect.signature(design_approval.proposal).parameters), ["store", "custody", "job_id", "worker_of"])
        self.assertNotIn("tier_reason", design_approval.ASSIGNMENT)
        target = {"key": "implementation", "role": "implementation", "kind": "produce", "depends_on": ()}
        pool = {"w1": {"worker_id": "w1", "provider": "claude"},
                "w2": {"worker_id": "w2", "provider": "codex", "identity": {"vendor": "openai", "family": None,
                                                                           "model": "gpt-x@high", "account": None, "worker": "w2"}}}
        bound = {"worker": "w1"}
        with unittest.mock.patch.object(design_approval, "_target", return_value=dict(target, tier=3)), \
                unittest.mock.patch.object(design_approval, "_stage_row", return_value={"work_id": "job-a"}), \
                unittest.mock.patch.object(design_approval, "_slot_worker", lambda store, job_id, held: bound["worker"]), \
                unittest.mock.patch.object(design_approval.stage_roles, "origin_job", return_value="job-a"), \
                unittest.mock.patch.object(design_approval.creation, "resolution_of", return_value={"scope": {"work": ["v12"], "tests": []}}), \
                unittest.mock.patch.object(design_approval.creation, "job_verification_of", return_value=["sh", "tests/verify.sh"]), \
                unittest.mock.patch.object(cost_tier, "start_of", return_value={"tier": 1, "reason": "start"}), \
                unittest.mock.patch.object(cost_tier, "_pool", return_value=pool), \
                unittest.mock.patch.object(cost_tier, "tier_map", return_value={"claude": {"3": SONNET}}):
            shown = design_approval.assignment(None, "job-a")
            self.assertEqual((shown["tier"], shown["worker"], shown["provider"], shown["model"]),
                             (3, "w1", "claude", SONNET["model"] + "@" + SONNET["level"]))
            self.assertEqual(set(shown), set(design_approval.ASSIGNMENT))
            bound["worker"] = "w2"
            shown = design_approval.assignment(None, "job-a")
            self.assertEqual((shown["worker"], shown["provider"], shown["model"]), ("w2", "codex", "gpt-x@high"))
            with unittest.mock.patch.object(design_approval, "_target", return_value=target):
                self.assertEqual(design_approval.assignment(None, "job-a")["tier"], 1)
            # Review r2 4: without a tier map, the worker's own composed selection as its deployment configures it --
            # the model exactly, `[1m]` suffix kept -- never the pool's normalized identity.
            from tools import worker_image_upgrade
            lookup = lambda held: lambda worker_id: worker_image_upgrade.worker_in({"workers": held}, worker_id)
            configured = [{"worker_id": "w2", "deployment": {"provider_contract": {"selection": {
                "provider": "claude", "requested_model": "claude-fable-5[1m]", "reasoning_level": "medium"}}}}]
            with unittest.mock.patch.object(cost_tier, "tier_map", return_value=None):
                shown = design_approval.assignment(None, "job-a", worker_of=lookup(configured))
                self.assertEqual((shown["provider"], shown["model"]), ("claude", "claude-fable-5[1m]@medium"))
                plain = [dict(configured[0], deployment={"provider_contract": {"selection": dict(
                    configured[0]["deployment"]["provider_contract"]["selection"], requested_model="claude-fable-5")}})]
                self.assertNotEqual(design_approval.assignment(None, "job-a", worker_of=lookup(plain))["model"], shown["model"])


if __name__ == "__main__":
    unittest.main()


class UntieredExits(unittest.TestCase):
    """R144 (review r1 #9): the untiered remedies as data, from the one step table the prose reads too."""

    def test_an_instance_path_gives_runnable_commands_and_none_gives_none(self):
        from baton_v12 import command_line
        held = cost_tier.untiered_exits({"instance": "/inst/instance.json"})
        self.assertEqual([one["label"] for one in held], ["set-tier", "add-worker", "stop", "start"])
        self.assertEqual(held[0]["command"], command_line.argv(["pool", "set-tier", "--instance", "/inst/instance.json"]))
        self.assertIsNone(held[1]["command"])
        self.assertEqual(held[3]["command"], command_line.argv(["instance", "start", "--instance", "/inst/instance.json"]))
        import shlex
        for line in (shlex.join(one["command"]) for one in held if one["command"]):
            self.assertIn(line, cost_tier.untiered_fix({"instance": "/inst/instance.json"}))
        self.assertEqual([one["command"] for one in cost_tier.untiered_exits({})], [None] * 4)
