"""Selected W170385 managed apply and settlement evidence.

Git mutations in these cases are confined to disposable fixture repositories.
The local receipt cases are component evidence, not complete managed execution.
"""
import os
import tempfile
import unittest
import json
from pathlib import Path

from baton_v12.integration.git_profile import GitIntegrationProfile, IntegrationProfileRefusal
from tools.stage_execution import _git_run
from tests.tools.test_managed_preparation import RealLine


def run_printed(case, held, argv):
    """06A: one printed Baton command EXACTLY as status printed it: the installed router serves it
    as written (every operand present), and these are exactly its operands, request id and instance
    included, given to the owner settlement over this case's composition (the installed verb's own)."""
    from baton_v12.job_manager import owner_settlement
    from tests.tools.test_cli_help import installed_leaves, invocation_problems
    case.assertEqual(argv[:3], ["baton-v12-stack", "run", "settle-attempt"], argv)
    from baton_v12.job_manager.worker_lock import selector_of
    problems = invocation_problems(list(argv[1:]), installed_leaves())
    if selector_of(held.job) is None:
        # THIS FIXTURE'S STORE IS NOT IN AN INSTALLED LAYOUT, so status names no instance (an
        # installed one prints `--instance <instance.json>`, test_job_cancellation_command).
        problems = [one for one in problems if one != "missing required --instance"]
    case.assertEqual(problems, [], argv)
    words = argv[1:]
    operands = {"job_id": words[2], "phase": words[words.index("--phase") + 1],
                "attempt_id": words[words.index("--attempt") + 1],
                "operation_id": words[words.index("--request-id") + 1]}
    return owner_settlement.settle(held.job, held.control, held.composed, operands, {"participant": "baton.slaw"},
                                   {"runtime_digest": "sha256:" + "0" * 64})


class AnOrdinaryManagedIntegration(unittest.TestCase):
    def test_failed_preparation_resumes_after_admission_is_closed(self):
        from tests.tools.test_managed_preparation import OneManagedPreparationCompletes
        from baton_v12.job_manager import scheduler
        from baton_v12.contracts import ContractRefusal
        from unittest import mock
        case = OneManagedPreparationCompletes("run")
        self.addCleanup(case.doCleanups)
        release = scheduler.release
        cuts = []
        def interrupted(store, assignment, reason):
            if reason == "managed-integration-failed" and not cuts:
                cuts.append(True)
                raise ContractRefusal("refused", "precondition", "selected failure after closing root admission")
            return release(store, assignment, reason)
        with mock.patch.object(scheduler, "release", interrupted):
            case.complete(uncertain=True)
        self.assertEqual(len(cuts), 1)

    def test_preparation_judgments_apply_and_target_settle(self):
        self.complete()

    def test_reopen_after_target_effect_before_coordinator_settlement(self):
        self.complete(cut="target-effect")

    def test_a_failed_apply_is_collected_and_settles_without_a_target_effect(self):
        self.complete(failed=True)

    def test_a_clean_checkout_of_another_revision_is_a_settled_failure(self):
        self.complete(failed=True, changed="head")

    def test_a_zero_exit_worktree_change_is_a_settled_failure(self):
        self.complete(failed=True, changed="untracked")

    def test_a_change_hidden_from_git_status_is_a_settled_failure(self):
        self.complete(failed=True, changed="hidden")

    def test_reopen_after_zero_exit_failure_before_root_release(self):
        self.complete(cut="failed-outcome", failed=True, changed="untracked")

    def test_reopen_after_retained_adoption(self):
        self.complete(cut="adoption")

    def test_reopen_after_derived_publication(self):
        self.complete(cut="publication")

    def test_unknown_target_effect_remains_a_visible_hold_after_reopen(self):
        self.complete(cut="unknown-effect")

    def test_original_job_limit_times_out_the_managed_apply(self):
        self.complete(failed=True, timed_out=True)

    def test_missing_independent_judgment_cannot_admit_apply(self):
        self.complete(denied="missing")

    def test_nonaccepting_independent_judgment_cannot_admit_apply(self):
        self.complete(denied="rejected")

    def test_changed_collection_mapping_cannot_admit_apply(self):
        self.complete(denied="mapping")

    def test_reopen_after_authority_receipt_before_final_handoff(self):
        self.complete(cut="authority-receipt")

    def test_reopen_after_failed_outcome_before_root_release(self):
        self.complete(cut="failed-outcome", failed=True)

    def test_a_grant_withdrawn_after_admission_prevents_start(self):
        self.complete(denied="grant")

    def test_target_drift_after_admission_prevents_start(self):
        self.complete(denied="target")

    def test_05r_the_manager_measures_and_stops_a_managed_apply_over_its_temp_space(self):
        """05R: the managed apply runs under the ordinary single-worker
        composition, so 05J's manager-side measure-and-stop covers its
        container: the failure is recorded in the Job store first, the exact
        container is then ordered stopped, and the target takes no effect."""
        self.complete(over=True)

    def test_05r_the_installed_command_ends_a_second_bound_jobs_stopped_apply_after_a_restart(self):
        """05R round 3 (G1; review r2 F3, C-c): TWO BOUND JOBS. The same
        stopped apply, in a deployment that binds a second, real Job (its
        own Work, source and producer) whose id sorts FIRST -- so the
        integrator's per-Job selection is in place and the driven Job is not
        the entry it answers shared questions from. The manager restarts;
        the installed owner then runs the exact argv status printed, through
        the real command. Round 2 refused this for "no retained-ending
        capability": the selection forwarded none of it."""
        self.complete(over=True, second=True)

    def test_06a_cancelling_during_the_managed_apply_removes_its_worker_and_releases_lease_and_capacity(self):
        """06A: `job cancel` during a managed apply. The apply's container,
        found by its attempt label, is stopped and removed by its id; with no
        publication its target entry is refused under its own grant (the
        target unchanged), its membership ended and the reservation released.
        Nothing is published or fabricated, and a later tick does nothing."""
        self.complete(cancelled=True)

    def test_06a_cancelling_one_of_two_bound_jobs_during_its_apply_cleans_up_only_that_job(self):
        """06A: two bound Jobs share the one integration worker; cancelling
        `job-a` during its apply cleans up `job-a`'s worker and capacity,
        through its own Job's operands, and leaves `job-0` uncancelled."""
        self.complete(cancelled=True, second=True)

    def test_06a_cancelling_an_apply_whose_target_carries_its_publication_leaves_it_to_its_own_recovery(self):
        """06A (H3, published): the REAL apply publishes and the coordinator's own
        recovery crashes once before settling it (INJECTED FAULT). The cancellation
        removes the worker and undoes nothing: while the publication is unsettled the
        Run needs attention (never cleaned up); the printed `run settle-attempt`, run
        as printed with no further tick, drives its own recovery (its own Authority
        receipt) and the cleanup then releases the capacity."""
        self.complete(cut="target-effect", cancelled="published")

    def test_06a_cancelling_over_a_held_entry_needs_attention_and_end_integration_finishes_it(self):
        """06A (H3, held for inspection): the REAL recovery of an unknown effect holds
        the entry and blocks the target. The cancellation removes the worker and keeps
        the hold: the Run needs attention and prints `attempt end-integration`, which,
        run as printed, abandons the lease and releases the capacity; the target keeps
        its block and evidence, and the Run reads cleaned up."""
        self.complete(cut="unknown-effect", cancelled="held")

    def test_06a_cancelling_between_lease_grant_and_apply_admission_releases_the_lease(self):
        """06A (F2, review r2 concern): the coordinator crashes after granting the
        apply's lease but before admitting its execution (INJECTED FAULT at the
        admission), leaving a REAL planned membership and a live lease. The Run is
        cancelled: no apply starts, its entry is refused under its own grant (the
        lease released), the planned membership cancelled, the capacity released,
        and the shutdown completes."""
        self.complete(cancelled="planned")

    def test_06a_cancelling_with_the_apply_entry_queued_and_no_lease_refuses_the_entry(self):
        """06A r5 (H4): the coordinator granted no lease yet, so the apply's entry is
        QUEUED with no lease (the real state). The cleanup refuses it; a crash before
        that leaves it in the final check (needs attention), and the printed command
        finishes it: entry refused, capacity released, nothing started or published."""
        self.complete(cancelled="queued")

    def cancelled_before_admission(self, world, held, deployment, prepared, starts, seen, queued=False):
        from baton_v12.integration import queue, reconciliation
        from baton_v12.job_manager import cancellation, scheduler, sweep, status as projected
        from baton_v12.job_manager.integration_capacity import integration_capacity_of
        from tests.job_manager import fixtures

        result_id = prepared["managed_result_id"]
        capacity = integration_capacity_of(held.job, result_id)
        apply = next(one for one in capacity["members"] if one["phase"] == "apply")
        attempt = apply["execution_attempt_id"]
        lease = queue.lease_of(deployment.integration, "managed-lease:" + attempt)
        if queued:
            return self.cancelled_while_queued(world, held, deployment, result_id, attempt, starts)
        self.assertEqual((apply["state"], lease["state"]), ("planned", "live"))   # THE REAL STATE
        cancellation.request(held.job, job_id="job-a", reason="the owner cancels")
        job = None
        for _ in range(6):
            sweep(held.job, held.composed, now=fixtures.NOW)
            job = next(one for one in projected(held.job, held.composed, observed_at=fixtures.NOW)["jobs"] if one["job_id"] == "job-a")
            if job["cancellation"]["shutdown"] == "complete":
                break
        self.assertEqual(job["cancellation"]["shutdown"], "complete", job["cancellation"])
        self.assertEqual(starts, [])
        lease = queue.lease_of(deployment.integration, "managed-lease:" + attempt)
        self.assertEqual((lease["state"], lease["ending"]), ("released", {"outcome": "entry-refused"}))
        capacity = integration_capacity_of(held.job, result_id)
        self.assertEqual(capacity["root"]["lifecycle"], "ended")
        self.assertNotIn(next(one for one in capacity["members"] if one["phase"] == "apply")["state"], ("planned", "admitted"))
        allocation = scheduler.allocation_of(held.job, attempt)
        self.assertTrue(allocation is None or allocation["allocation_state"] == "released", allocation)
        self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)
        self.assertEqual([one for one in seen if one[1] in ("create", "run") and "managed-apply" in " ".join(one)], [])

    def cancelled_while_queued(self, world, held, deployment, result_id, attempt, starts):
        """06A r5 (H4): the apply's entry QUEUED with no lease yet. The cleanup's step
        crashes once (INJECTED FAULT): the final check still sees the queued entry and
        needs attention; the printed command, run as printed, refuses it and finishes."""
        from unittest import mock
        from baton_v12.contracts import ContractRefusal
        from baton_v12.integration import queue, reconciliation
        from baton_v12.job_manager import cancellation, scheduler, sweep, status as projected
        from baton_v12.job_manager.integration_capacity import integration_capacity_of
        from tests.job_manager import fixtures
        from tools import stage_execution

        target_id = reconciliation.managed_result_of(deployment.integration, result_id)["canonical_target_id"]

        def entry():
            return next(one for one in queue.entries_of(deployment.integration, target_id) if one["entry_id"] == "managed-entry:" + attempt)
        self.assertIsNone(queue.lease_of(deployment.integration, "managed-lease:" + attempt))
        self.assertEqual(entry()["state"], "queued")     # THE REAL STATE: queued, no lease
        cancellation.request(held.job, job_id="job-a", reason="the owner cancels")
        real, crashed = stage_execution.PreparationRuntime.release_apply_hold, []

        def crashed_once(*args, **kwargs):
            if not crashed:
                crashed.append(True)
                raise ContractRefusal("refused", "precondition", "selected crash before the entry is refused")
            return real(*args, **kwargs)
        with mock.patch.object(stage_execution.PreparationRuntime, "release_apply_hold", crashed_once):
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(crashed, [True])
        # 06A r6: READ AS INSTALLED STATUS READS IT (`job status`, `status --json`, the TUI).
        from tests.tools.test_managed_preparation import installed_status
        from tools import job_observation
        job = installed_status(world, held)
        cleanup = job["cancellation"]["cleanup"]
        self.assertEqual(cleanup["state"], "needs-attention", job["cancellation"])
        self.assertNotEqual(job["cancellation"]["shutdown"], "complete")
        [item] = [one for one in cleanup["leftovers"] if one["attempt_id"] == attempt]
        self.assertIn("entry", item["holds"])
        shown = job_observation.job_view({}, job)
        self.assertEqual(shown["headline"], "CANCELLED -- cleanup needs attention")
        self.assertIn("entry", shown["headline_reason"])
        self.assertEqual(entry()["state"], "queued")
        [printed] = [one["command"] for one in item["exits"] if one["command"] and one["command"][0] != "docker"]
        run_printed(self, held, printed)
        done = installed_status(world, held)
        self.assertEqual((done["cancellation"]["shutdown"], done["cancellation"]["cleanup"]), ("complete", {"state": "done"}), done["cancellation"])
        self.assertEqual(entry()["state"], "refused")
        self.assertIsNone(queue.lease_of(deployment.integration, "managed-lease:" + attempt))
        self.assertEqual(integration_capacity_of(held.job, result_id)["root"]["lifecycle"], "ended")
        allocation = scheduler.allocation_of(held.job, attempt)
        self.assertTrue(allocation is None or allocation["allocation_state"] == "released", allocation)
        self.assertEqual(starts, [])
        self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)

    def cancelled_while_applying(self, world, held, deployment, starts, prepared, effects, seen, published=False):
        from baton_v12.integration import queue, reconciliation
        from baton_v12.job_manager import cancellation, scheduler, sweep, status as projected
        from baton_v12.job_manager.integration_capacity import integration_capacity_of
        from baton_v12.worker_manager.attempts import attempt_runtime_of
        from tests.job_manager import fixtures

        self.assertEqual(len(starts), 1, "the apply never started")
        attempt, result_id = starts[0], prepared["managed_result_id"]
        runtime_id = attempt_runtime_of(held.control, attempt)["runtime_id"]
        self.assertEqual(queue.lease_of(deployment.integration, "managed-lease:" + attempt)["state"], "live")
        target_at = deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main")
        if published == "published":
            self.assertEqual(reconciliation.publication_of(deployment.integration, result_id, "apply")["state"], "intended")
            self.assertNotEqual(target_at, world.base)   # THE TARGET CARRIES IT (real effect)
        elif published == "intended":
            self.assertEqual(reconciliation.publication_of(deployment.integration, result_id, "apply")["state"], "intended")
            self.assertEqual(target_at, world.base)      # ONLY AN INTENT
        cancellation.request(held.job, job_id="job-a", reason="the owner cancels")
        lost = []
        if published == "published":
            # INJECTED FAULT: the coordinator's own recovery crashes once before it settles
            # the entry, so the tick's cleanup meets the REAL state -- entry leased, lease
            # live, the target reference standing at the publication.
            from unittest import mock
            from baton_v12.contracts import ContractRefusal
            from tools import integration_placement
            settle = integration_placement.settle_integrated

            def crashed_once(*args, **kwargs):
                if not lost:
                    lost.append(True)
                    raise ContractRefusal("refused", "precondition", "selected crash before settling the publication")
                return settle(*args, **kwargs)
            patch = mock.patch.object(integration_placement, "settle_integrated", crashed_once)
            patch.start()
            self.addCleanup(patch.stop)
            sweep(held.job, held.composed, now=fixtures.NOW)
            self.assertEqual(lost, [True])
            waiting = next(one for one in projected(held.job, held.composed, observed_at=fixtures.NOW)["jobs"] if one["job_id"] == "job-a")
            self.assertEqual(waiting["cancellation"]["cleanup"]["state"], "needs-attention", waiting["cancellation"])
            self.assertEqual(queue.lease_of(deployment.integration, "managed-lease:" + attempt)["state"], "live")   # nothing undone
            # 06A r5 (H3): THE PRINTED COMMAND, RUN AS PRINTED, drives the publication's own
            # recovery (no further manager tick) and finishes the cleanup.
            exits = [one for item in waiting["cancellation"]["cleanup"]["leftovers"] for one in item["exits"]]
            printed = [one["command"] for one in exits if one["command"] and one["command"][0] != "docker"]
            self.assertEqual([argv[1:3] for argv in printed], [["run", "settle-attempt"]], exits)
            run_printed(self, held, printed[0])

        def status():
            return next(one for one in projected(held.job, held.composed, observed_at=fixtures.NOW)["jobs"] if one["job_id"] == "job-a")

        def cleaned(report):
            return [one["outcome"] for one in report.get("cancelled", [])
                    if one["effect"] == "clean-up" and one["stage_id"] == "job-a/integration"]
        outcomes = ["released"] if published == "published" else []
        while len(outcomes) < 6 and not (outcomes and outcomes[-1] == "released"):
            report = sweep(held.job, held.composed, now=fixtures.NOW)
            outcomes += cleaned(report) or [None]
        ended = attempt_runtime_of(held.control, attempt)
        self.assertEqual((ended["runtime_id"], ended["execution_runtime"]), (runtime_id, "destroyed"))
        self.assertIn(ended["cleanup"], ("retained", "complete"))
        self.assertLessEqual(len([one for one in seen if one[1] == "rm" and one[-1] == runtime_id]), 1)
        job = status()
        self.assertEqual(job["cancellation"]["shutdown"], "complete", (outcomes, job["cancellation"]))
        self.assertEqual(job["cancellation"]["cleanup"], {"state": "done"})
        members = {one["phase"]: one for one in integration_capacity_of(held.job, result_id)["members"]}
        self.assertEqual(members["apply"]["state"], "ended")
        self.assertEqual(integration_capacity_of(held.job, result_id)["root"]["lifecycle"], "ended")
        self.assertEqual(scheduler.allocation_of(held.job, attempt)["allocation_state"], "released")
        lease = queue.lease_of(deployment.integration, "managed-lease:" + attempt)
        entry = next(one for one in queue.entries_of(deployment.integration, lease["canonical_target_id"]) if one["entry_id"] == "managed-entry:" + attempt)
        if published == "published":
            # SETTLED BY ITS OWN RECOVERY, with its own Authority receipt; nothing undone.
            self.assertEqual(outcomes[-1], "released", outcomes)
            self.assertEqual((lease["state"], lease["ending"]["outcome"], entry["state"]), ("released", "integrated", "integrated"))
            result = reconciliation.managed_result_of(deployment.integration, result_id)
            self.assertIsNotNone(deployment.authority.receipt(result["derived_proposal_id"], "integration"))
            self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), target_at)
        else:
            self.assertEqual(outcomes[-1], "released", outcomes)
            self.assertEqual(members["apply"]["exclusion"], "runtime-destroyed")
            self.assertEqual((lease["state"], lease["ending"], entry["state"]), ("released", {"outcome": "entry-refused"}, "refused"))
            # NOTHING PUBLISHED: the target where it was.
            self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)
            if published is False:
                self.assertIsNone(reconciliation.publication_of(deployment.integration, result_id, "apply"))
                self.assertEqual(effects, [])
        # PUBLISHED OR NOT, the Work is not left held by this attempt's runtime-quiescence gate: its own recovery
        # carried it across (published), or the cancellation's settlement discharged it (nothing published).
        from baton_v12.worker_manager import attempts as runtime_attempts, intake
        fixed = runtime_attempts._fixed_assignment(runtime_attempts._require_attempt(held.control, attempt))
        self.assertFalse(intake._holds_quiescence_gate(deployment.authority.project_work(fixed["work_ref"]["work_id"]), fixed))
        before = len(seen)
        report = sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(cleaned(report), [])
        self.assertEqual([one for one in seen[before:] if one[1] in ("rm", "stop")], [])
        # Any other bound Job is untouched by this cancellation.
        for other in projected(held.job, held.composed, observed_at=fixtures.NOW)["jobs"]:
            if other["job_id"] != "job-a":
                self.assertIsNone(other["cancellation"])

    def cancelled_over_a_blocked_target(self, world, held, deployment, attempt, result, seen):
        from baton_v12.integration import queue
        from baton_v12.job_manager import cancellation, owner_settlement, scheduler, sweep, status as projected
        from baton_v12.job_manager.integration_capacity import integration_capacity_of
        from tests.job_manager import fixtures
        from tools import job_observation

        lease_id, result_id = "managed-lease:" + attempt, result["managed_result_id"]
        entry_of = lambda: next(one for one in queue.entries_of(deployment.integration, result["canonical_target_id"]) if one["entry_id"] == "managed-entry:" + attempt)
        self.assertEqual(entry_of()["state"], "held")   # THE REAL HELD STATE
        cancellation.request(held.job, job_id="job-a", reason="the owner cancels")
        for _ in range(3):
            sweep(held.job, held.composed, now=fixtures.NOW)

        def job():
            return next(one for one in projected(held.job, held.composed, observed_at=fixtures.NOW)["jobs"] if one["job_id"] == "job-a")
        # THE HOLD IS KEPT, and the Run needs attention with the owner's command.
        self.assertEqual(queue.lease_of(deployment.integration, lease_id)["state"], "live")
        status = job()["cancellation"]
        self.assertEqual(status["cleanup"]["state"], "needs-attention", status)
        exits = [one for item in status["cleanup"]["leftovers"] for one in item["exits"]]
        [end] = [one["command"] for one in exits if one["label"] == "end-integration"]
        self.assertEqual(end[:5], ["baton-v12-stack", "attempt", "end-integration", "--attempt", attempt])
        # Detail prints it verbatim (the human-inspection decision keeps the headline's precedence).
        import shlex
        self.assertIn(job_observation.COMMAND_FACT + shlex.join(end), job_observation.cleanup_facts(job()))
        # RUN AS PRINTED: `attempt end-integration` is the owner settlement with `ending`.
        operands = {"job_id": "job-a", "phase": "integration", "attempt_id": attempt,
                    "operation_id": "end-integration:" + attempt, "ending": "direct-integration"}
        owner_settlement.settle(held.job, held.control, held.composed, operands, {"participant": "baton.slaw"},
                                {"runtime_digest": "sha256:" + "0" * 64})
        self.assertEqual(queue.lease_of(deployment.integration, lease_id)["state"], "abandoned")
        self.assertEqual(entry_of()["state"], "held")
        self.assertEqual(queue.target_of(deployment.integration, result["canonical_target_id"])["state"], "blocked")
        self.assertEqual(integration_capacity_of(held.job, result_id)["root"]["lifecycle"], "ended")
        self.assertEqual(scheduler.allocation_of(held.job, attempt)["allocation_state"], "released")
        done = job()["cancellation"]
        self.assertEqual((done["shutdown"], done["cleanup"]), ("complete", {"state": "done"}), done)
        self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)

    def ended_by_the_installed_command(self, world, held, deployment, attempt, result, failure, restart, engine, acted):
        import io
        import shlex
        from contextlib import redirect_stdout
        from unittest import mock
        from baton_v12.integration import queue, reconciliation
        from baton_v12.job_manager import projection, scheduler, sweep, temp_space_ledger
        from baton_v12.job_manager.integration_capacity import integration_capacity_of, failed_integration_of
        from baton_v12.worker_manager.attempts import attempt_runtime_of
        from tests.job_manager import fixtures
        from tests.tools import test_stage_execution as stage_fixture
        from tools import instance, job_manager, job_observation, stack_command, stopped_settlement

        stage_execution = stage_fixture.stage_execution
        result_id, lease_id = result["managed_result_id"], "managed-lease:" + attempt
        # THE COMPOSITION UNDER TEST: two bound Jobs, and the driven one is
        # NOT the entry the selection asks its shared questions of.
        selection = deployment._integration_operations
        self.assertIsInstance(selection, stage_execution._PerJobIntegration)
        self.assertEqual(sorted(selection.held), ["job-0", "job-a"])
        self.assertIsNot(selection.shared, selection.held["job-a"])
        self.assertEqual(scheduler.allocation_of(held.job, attempt)["stage_id"], "job-a/integration")
        # THE MANAGER RESTARTS: a new composition over the same stores finds
        # the stopped apply as the records left it and starts nothing.
        deployment = restart()
        before = acted()
        for _ in range(2):
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(acted(), before)   # no second apply start, no second stop
        self.assertEqual(queue.lease_of(deployment.integration, lease_id)["state"], "live")
        self.assertEqual(integration_capacity_of(held.job, result_id)["root"]["lifecycle"], "open")
        self.assertNotEqual(scheduler.allocation_of(held.job, attempt)["allocation_state"], "released")
        # STATUS PRINTS THE COMPLETE COMMAND: the attempt and THIS instance.
        places = world.installed_places
        document = projection.status(held.job, held.composed, observed_at=fixtures.NOW)
        shown = next(one for job in document["jobs"] for one in job["stages"] if one["kind"] == "integration")
        [exit] = shown["temp_space_exits"]
        self.assertEqual(exit["command"], ["baton-v12-stack", "attempt", "end-integration", "--attempt", attempt, "--instance", places["instance"]])
        self.assertEqual(sorted(exit), ["command", "label", "text"])
        facts = job_observation._stage_line(shown, fixtures.NOW)["facts"]
        self.assertEqual(facts[facts.index("Exit (end): " + exit["text"]) + 1], "Run exactly as shown: " + shlex.join(exit["command"]))
        # Round 4 (G3a; review r3, C-a, `settle_failed_apply`): THE MANAGER'S
        # OWN REFUSALS CARRY THAT SAME ARGV, as `exits` -- the failure
        # settlement asked before the runtime is retired, and the refused
        # poll of the stopped apply -- so nothing reads it out of a sentence.
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import owner_settlement as owned
        from baton_v12.job_manager.submission import job_of
        row, _allocation = owned.select(held.job, {"job_id": "job-a", "phase": shown["stage_id"], "attempt_id": attempt})
        # Round 8 (review r6, C-f): THE WRAPPED GATE KEEPS ITS `fix` AND ADDS THE ENDING; the settlement's own refusal has only the ending.
        fix = temp_space_ledger.failure_of(held.job, attempt)["fix"]
        kept = [] if fix is None else [("fix", shlex.split(fix))]
        for ask, carried in ((lambda: held.composed.integrator.settle_failed_apply(row), []), (lambda: held.composed.conclude(row, job_of(held.job, "job-a")), kept)):
            with self.assertRaises(ContractRefusal) as refused:
                ask()
            self.assertEqual([(one["label"], one["command"]) for one in refused.exception.exits], [*carried, ("end", exit["command"])])
            self.assertEqual(refused.exception.exits[-1], exit)
            self.assertIn("To end it, as the installed owner run exactly: " + shlex.join(exit["command"]), refused.exception.message)
        self.capacity_refusals_carry(held, attempt, [exit])
        # THE INSTALLED OWNER RUNS IT, verbatim. (SIMULATED: the engine and
        # the credential provider the command's own composition is given,
        # as everywhere in this module; the stores, the Authority, the
        # coordinator, the owner authentication and the command are real.)
        instance.publish(places["deployment"], world.published_document)
        held.composed.close()
        composing = mock.patch.object(stopped_settlement, "_composed", side_effect=lambda config, jobs, control: stage_execution.operations_from(
            config, jobs, control, engine_run=engine, credential_provider=lambda *_: world.secret, clock=lambda: fixtures.NOW, checkout=world.checkout))

        def owner_runs():
            output = io.StringIO()
            with composing, redirect_stdout(output), mock.patch.object(job_manager, "_utc_clock", return_value=lambda: fixtures.NOW):
                self.assertEqual(stack_command.main(list(exit["command"][1:])), 0)
            return json.loads(output.getvalue())

        settled = owner_runs()
        # REPLAY-SAFE: the same printed command answers the same receipt.
        self.assertEqual(owner_runs(), settled)
        # ANOTHER RESTART reads what the command left, from the records.
        deployment = restart()
        # CESSATION, NO PUBLICATION, THE LEASE AND THE CAPACITY RELEASED.
        runtime = attempt_runtime_of(held.control, attempt)
        self.assertEqual((runtime["execution_runtime"], runtime["cleanup"]), ("destroyed", "retained"))
        self.assertEqual(temp_space_ledger.verdict_of(held.job, attempt), "over")
        coordinator = deployment.integration
        self.assertIsNone(reconciliation.publication_of(coordinator, result_id, "apply"))
        lease = queue.lease_of(coordinator, lease_id)
        self.assertEqual((lease["state"], lease["ending"]), ("released", {"outcome": "entry-refused"}))
        self.assertEqual(queue.target_of(coordinator, result["canonical_target_id"])["state"], "open")
        after = integration_capacity_of(held.job, result_id)
        member = next(one for one in after["members"] if one["phase"] == "apply")
        self.assertEqual((after["root"]["lifecycle"], member["state"], member["outcome"], member["exclusion"]), ("ended", "ended", "failed", "runtime-destroyed"))
        allocation = scheduler.allocation_of(held.job, attempt)
        self.assertEqual((allocation["allocation_state"], allocation["release_reason"]), ("released", "managed-integration-failed"))
        account = failed_integration_of(held.job, after["root"]["stage_id"], after["root"]["episode"])
        self.assertTrue(account["settled"])
        self.assertEqual(account["evidence"]["temp_space"], {"classification": "temp-space", "source": failure["source"], "verdict": "over"})
        self.assertEqual((settled["integration_failure"], settled["allocation"]), (account, allocation))
        self.assertEqual(_git_run(["git", "--git-dir=" + world.managed_target, "rev-parse", "refs/heads/main"])["stdout"].strip(), world.base)
        # The serving manager changes nothing more, and the exit is gone.
        before = acted()
        for _ in range(2):
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual((acted(), integration_capacity_of(held.job, result_id)), (before, after))
        self.assertEqual(world.states(held.job, held.composed)["integration"], "exceptional")
        document = projection.status(held.job, held.composed, observed_at=fixtures.NOW)
        shown = next(one for job in document["jobs"] for one in job["stages"] if one["kind"] == "integration")
        self.assertNotIn("temp_space_exits", shown)

    def capacity_refusals_carry(self, held, attempt, ending):
        """Round 4 (G3a): the capacity owner's own proof of a stopped
        execution (`_stopped_over_temp_space`) refuses with its remedy as
        `exits`: the owner's ending for an apply whose runtime is not yet
        retired (`ending`, as status shows it), and the structured statement
        that no command is needed where the manager's next pass does it."""
        from unittest import mock
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import integration_capacity, temp_space_ledger
        ask = lambda phase: integration_capacity._stopped_over_temp_space(held.job, held.control, {"execution_attempt_id": attempt, "phase": phase})
        with self.assertRaises(ContractRefusal) as unretired:
            ask("apply")
        self.assertIn("its runtime is not recorded destroyed", unretired.exception.message)
        self.assertEqual(unretired.exception.exits, ending)
        self.assertIn(temp_space_ledger.integration_exit_said(ending), unretired.exception.message)
        with self.assertRaises(ContractRefusal) as swept:
            ask("prepare")
        needed = "no command is needed: the manager's next sweep retires it and asks this settlement again"
        self.assertEqual(swept.exception.exits, [{"label": "automatic", "command": None, "text": needed}])
        self.assertTrue(swept.exception.message.endswith("N" + needed[1:]), swept.exception.message)
        with mock.patch.object(temp_space_ledger, "verdict_of", lambda *_: None), self.assertRaises(ContractRefusal) as unmeasured:
            ask("apply")
        needed = "no command is needed: the serving manager measures it on its next read"
        self.assertEqual(unmeasured.exception.exits, [{"label": "automatic", "command": None, "text": needed}])
        self.assertTrue(unmeasured.exception.message.endswith("N" + needed[1:]), unmeasured.exception.message)

    def settled_after_failure(self, world, held, deployment, attempt, result, failure):
        """05R r2 (review r1, finding 3): THE MANAGED APPLY'S EXIT. Before the
        owner's settlement the lease is live and the root open -- the state
        that had no way out. The one command status prints for the stopped
        attempt (`run settle-attempt`) then proves cessation and no
        publication, releases the lease and the capacity, and replays."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.integration import queue, reconciliation
        from baton_v12.job_manager import owner_settlement, scheduler, temp_space_ledger
        from baton_v12.job_manager.integration_capacity import integration_capacity_of, failed_integration_of
        from baton_v12.worker_manager.attempts import attempt_runtime_of
        from tests.job_manager import fixtures
        from tools import job_observation
        from baton_v12.job_manager import projection, sweep

        result_id, lease_id = result["managed_result_id"], "managed-lease:" + attempt
        self.assertEqual(queue.lease_of(deployment.integration, lease_id)["state"], "live")
        before = integration_capacity_of(held.job, result_id)
        self.assertEqual(before["root"]["lifecycle"], "open")
        self.assertEqual(next(one for one in before["members"] if one["phase"] == "apply")["state"], "admitted")
        self.assertNotEqual(scheduler.allocation_of(held.job, attempt)["allocation_state"], "released")
        # THE ACTIONABLE OWNER COMMAND, structured: on the manager's refusal,
        # in the status document and on the status line, one argv and the same.
        # Round 3 (G3): THIS world's stores are inside no installed instance,
        # so the exit prints NO command (one without the instance would
        # address whichever installation ran it) and says that none exists.
        # The complete command, printed and run, is the two-Job case
        # (`ended_by_the_installed_command`).
        exits = [{"label": "end", "command": None,
                  "text": "end this stopped integration attempt: a direct integration keeps a held target's block and "
                          "evidence, a managed apply releases its lease and its capacity once no publication is proved. "
                          + temp_space_ledger.NO_INTEGRATION_EXIT}]
        document = projection.status(held.job, held.composed, observed_at=fixtures.NOW)
        shown = next(one for job in document["jobs"] for one in job["stages"] if one["kind"] == "integration")
        self.assertEqual(shown["temp_space_exits"], exits)
        facts = job_observation._stage_line(shown, fixtures.NOW)["facts"]
        at = facts.index("Exit (end): " + exits[0]["text"])
        self.assertFalse(any(fact.startswith("Run exactly as shown: ") and "end-integration" in fact for fact in facts[at:]))
        from baton_v12.job_manager.submission import job_of
        row, _allocation = owner_settlement.select(held.job, {"job_id": "job-a", "phase": shown["stage_id"], "attempt_id": attempt})
        with self.assertRaises(ContractRefusal) as refused:
            held.composed.conclude(row, job_of(held.job, "job-a"))
        self.assertEqual(refused.exception.exits, exits)
        self.assertIn(temp_space_ledger.NO_INTEGRATION_EXIT, refused.exception.message)
        self.assertNotIn("run exactly", refused.exception.message)
        self.assertIn("its lease and its capacity are kept until it is settled as failed", refused.exception.message)
        # NEGATIVE: NOTHING IS RELEASED ON AN UNPROVED CESSATION OR BESIDE A
        # PUBLICATION. The runtime is stopped but not yet retired, so the
        # failure settlement on its own refuses and the lease stays live;
        # with a publication on record it refuses for inspection.
        self.assertIn(attempt_runtime_of(held.control, attempt)["execution_runtime"], ("quiescent", "running"))
        with self.assertRaises(ContractRefusal) as early:
            held.composed.integrator.settle_failed_apply(row)
        self.assertIn("not destroyed; its lease and its capacity are kept until the owner's ending has retired it. "
                      + temp_space_ledger.NO_INTEGRATION_EXIT, early.exception.message)
        self.assertNotIn("Run this exact settlement again", early.exception.message)
        # Round 4 (G3a): AND THAT REMEDY IS THE REFUSAL'S OWN MEMBER, the same
        # structure status shows -- here the statement that no command exists.
        self.assertEqual(early.exception.exits, exits)
        self.capacity_refusals_carry(held, attempt, exits)
        self.assertEqual(queue.lease_of(deployment.integration, lease_id)["state"], "live")
        self.assertEqual(integration_capacity_of(held.job, result_id), before)
        # THE OWNER RUNS EXACTLY THAT COMMAND: `attempt end-integration` is
        # this settlement with `ending` set and its request id derived.
        operands = {"job_id": "job-a", "phase": shown["stage_id"], "attempt_id": attempt, "operation_id": "end-integration:" + attempt,
                    "ending": "direct-integration"}
        actor, binding = {"participant": "baton.slaw"}, {"runtime_digest": "sha256:" + "0" * 64}
        from unittest import mock
        with mock.patch.object(reconciliation, "publication_of", lambda *_: {"state": "intended"}):
            with self.assertRaises(ContractRefusal) as published:
                owner_settlement.settle(held.job, held.control, held.composed, operands, actor, binding)
        self.assertIn("has a target publication, so its lease is kept and the target stays fenced", published.exception.message)
        # Round 4 (G3a): "no supported command" is carried as an exit too.
        self.assertEqual(published.exception.exits, [{"label": "none", "command": None,
                                                      "text": "No supported command settles this: inspect the target and the retained publication"}])
        self.assertEqual(queue.lease_of(deployment.integration, lease_id)["state"], "live")
        self.assertEqual(integration_capacity_of(held.job, result_id)["root"]["lifecycle"], "open")
        self.assertNotEqual(scheduler.allocation_of(held.job, attempt)["allocation_state"], "released")
        # CUT AFTER EACH COMMITTED STEP: the process dies right after the
        # entry was refused, then after the member was ended, then after the
        # capacity was released, each time before the receipt. Every run of
        # the same command resumes from the records, and no step acts twice.
        from baton_v12.job_manager import integration_capacity
        for owner, name, lease_state, member_state, root_state in (
                (queue, "refuse_entry", "released", "admitted", "open"),
                (integration_capacity, "end_integration_execution", "released", "ended", "open"),
                (integration_capacity, "settle_failed_integration", "released", "ended", "ended")):
            original = getattr(owner, name)

            def died(*given, **named):
                original(*given, **named)
                raise ContractRefusal("refused", "precondition", "selected process loss after " + name)

            with self.subTest(cut=name), mock.patch.object(owner, name, died):
                with self.assertRaises(ContractRefusal) as lost:
                    owner_settlement.settle(held.job, held.control, held.composed, operands, actor, binding)
                self.assertIn("selected process loss after " + name, lost.exception.message)
                cut = integration_capacity_of(held.job, result_id)
                self.assertEqual((queue.lease_of(deployment.integration, lease_id)["state"],
                                  next(one for one in cut["members"] if one["phase"] == "apply")["state"],
                                  cut["root"]["lifecycle"]), (lease_state, member_state, root_state))
        # The same command again, once nothing stands in its way, finishes.
        settled = owner_settlement.settle(held.job, held.control, held.composed, operands, actor, binding)
        # CESSATION: the exact runtime destroyed, its final measurement durable.
        runtime = attempt_runtime_of(held.control, attempt)
        self.assertEqual((runtime["execution_runtime"], runtime["cleanup"]), ("destroyed", "retained"))
        self.assertEqual(temp_space_ledger.verdict_of(held.job, attempt), "over")
        # NO PUBLICATION, and the target is exactly where it was.
        self.assertIsNone(reconciliation.publication_of(deployment.integration, result_id, "apply"))
        self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)
        # THE LEASE IS RELEASED as a refused entry and the target is open.
        lease = queue.lease_of(deployment.integration, lease_id)
        self.assertEqual((lease["state"], lease["ending"]), ("released", {"outcome": "entry-refused"}))
        entry = next(one for one in queue.entries_of(deployment.integration, result["canonical_target_id"]) if one["entry_id"] == "managed-entry:" + attempt)
        self.assertEqual(entry["state"], "refused")
        self.assertEqual(entry["settlement"]["detail"]["temp_space"], {"classification": "temp-space", "source": failure["source"], "verdict": "over"})
        self.assertEqual(queue.target_of(deployment.integration, result["canonical_target_id"])["state"], "open")
        # THE CAPACITY IS RELEASED behind an ended, failed member.
        after = integration_capacity_of(held.job, result_id)
        member = next(one for one in after["members"] if one["phase"] == "apply")
        self.assertEqual((after["root"]["lifecycle"], member["state"], member["outcome"], member["exclusion"]), ("ended", "ended", "failed", "runtime-destroyed"))
        allocation = scheduler.allocation_of(held.job, attempt)
        self.assertEqual((allocation["allocation_state"], allocation["release_reason"]), ("released", "managed-integration-failed"))
        account = failed_integration_of(held.job, after["root"]["stage_id"], after["root"]["episode"])
        self.assertTrue(account["settled"])
        self.assertEqual(account["evidence"], {"temp_space": {"classification": "temp-space", "source": failure["source"], "verdict": "over"},
                                               "runtime_id": runtime["runtime_id"], "execution_runtime": "destroyed"})
        self.assertEqual(settled["integration_failure"], account)
        self.assertEqual(settled["allocation"], allocation)
        # REPLAY-SAFE: the same command answers the same receipt, and each
        # step run again on its own changes nothing.
        self.assertEqual(owner_settlement.settle(held.job, held.control, held.composed, operands, actor, binding), settled)
        stage = {"attempt_id": attempt, "job_id": "job-a"}
        self.assertEqual(held.composed.integrator.settle_failed_apply(stage), account)
        self.assertEqual(integration_capacity_of(held.job, result_id), after)
        self.assertEqual(queue.lease_of(deployment.integration, lease_id), lease)
        for _ in range(2):
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(world.states(held.job, held.composed)["integration"], "exceptional")
        # Settled, the exit is no longer offered: nothing is left to end.
        document = projection.status(held.job, held.composed, observed_at=fixtures.NOW)
        shown = next(one for job in document["jobs"] for one in job["stages"] if one["kind"] == "integration")
        self.assertNotIn("temp_space_exits", shown)
        self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)

    def complete(self, cut=None, failed=False, timed_out=False, denied=None, changed=None, over=False, second=False,
                 cancelled=False):
        import subprocess
        import sys
        import time
        from types import MethodType
        from tests.tools import test_stage_execution as stage_fixture
        from tests.tools.test_managed_preparation import OneManagedPreparationCompletes, WORKER
        from tests.job_manager import fixtures
        from baton_v12.job_manager import sweep
        from baton_v12.job_manager.integration_capacity import integration_capacity_of
        from baton_v12.integration import reconciliation
        from baton_v12.worker_manager.attempts import attempt_runtime_of as attempts_of

        case = OneManagedPreparationCompletes("run")
        self.addCleanup(case.doCleanups)

        def configure(world):
            if hasattr(world, "_managed_configuration"):
                return world._managed_configuration
            methods = stage_fixture.TwoBoundJobsTraverseServingAndCorrection
            world.JUDGMENT_WORKS = methods.JUDGMENT_WORKS
            for name in ("judgment_work", "judgment_execution", "judgment_task_bytes", "judgment_task_document", "judgment_workers", "judgment_turn"):
                setattr(world, name, MethodType(getattr(methods, name), world))
            world.manifest_over = MethodType(stage_fixture.EachJobBindsItsOwnDeploymentAndLine.manifest_over, world)
            world.vcs_in = MethodType(methods.vcs_in, world)
            world.deployment_of = lambda value: getattr(value, "composed", value).deployment
            world.quiescing = lambda: stage_fixture._ConcurrentEngine()
            if timed_out:
                from baton_v12.job_manager import documents
                world.submission["schema"] = documents.SUBMISSION_SCHEMA
                world.submission["jobs"][0]["execution_limits"] = {"verification_command_seconds": 1}
            target = os.path.join(world.root, "managed-target.git")
            self.assertEqual(_git_run(["git", "clone", "--quiet", "--bare", world.source, target])["returncode"], 0)
            world._managed_configuration = {"result_judgment_workers": world.judgment_workers("job-a"), "integration_target": target,
                    "integration_target_reference": "refs/heads/main", "schema": "baton.v12.stage-execution-deployment/2",
                    "job_bindings": [{"job_id": "job-a", "job_work_id": world.work, "review_work_id": world.work,
                                      "line_declared_base": world.base, "canonical_target_id": "target-1", "source_worker_id": "implementation-worker"}]}
            if second:
                world.managed_target = target
                world._managed_configuration.update(second_job(world))
            return world._managed_configuration

        def second_job(world):
            """05R round 3: A SECOND, REAL BOUND JOB (its own Work in this
            Authority, its own source tree, task and producer), bound under
            an id that sorts before `job-a`; and the instance layout the
            installed owner command reads, made before any store is opened.
            The fixture is `EachJobBindsItsOwnDeploymentAndLine`'s own."""
            import copy
            import pathlib
            from tools import instance
            two = stage_fixture.EachJobBindsItsOwnDeploymentAndLine
            for name in ("SECOND_PRODUCER", "SECOND_REVIEWER"):
                setattr(world, name, getattr(two, name))
            for name in ("second_job_material", "vcs_at", "manifest_for", "task_for", "task_document_for", "bound_worker"):
                setattr(world, name, MethodType(getattr(two, name), world))
            world.second_job_material()
            places = world.installed_places = instance.layout(world.root)
            pathlib.Path(places["stores"]).mkdir(mode=0o700)
            os.rename(world.authority_path, places["authority_store"])
            world.authority_path = world.config["authority_store"] = places["authority_store"]
            world.job_path, world.control_path = places["job_store"], places["control_store"]
            pathlib.Path(places["distro"]).mkdir()
            pathlib.Path(places["command"]).write_text("simulated installed runtime")
            instance.publish(places["instance"], instance.emit(world.root, authority_uuid=world.config["authority_uuid"],
                identity={"fixture": True}, runtime=instance.manifest(places["distro"]), now=1))
            instance.publish(places["install_inputs"], {"owner_participant": "baton.approver"})
            composing = world.composed_document

            def published(**members):
                world.published_document = composing(**members)
                return world.published_document
            world.composed_document = published
            workers = composing(line_declared_base=world.base)["workers"]
            producer = copy.deepcopy(next(one for one in workers if one["role"] == "implementation"))
            producer["worker_id"] = "implementation-worker-0"
            world.bound_worker(producer, stage_fixture.SECOND_WORK)
            producer["deployment"]["participant"] = world.SECOND_PRODUCER
            producer["deployment"]["principal"] = world.principals[world.SECOND_PRODUCER]
            producer["deployment"]["nominated_source"] = world.second_source
            return {"workers": [producer] + workers,   # first: the fixture's by-role readers keep the last
                    "job_bindings": world._managed_configuration["job_bindings"] + [
                        {"job_id": "job-0", "job_work_id": stage_fixture.SECOND_WORK, "review_work_id": stage_fixture.SECOND_WORK,
                         "line_declared_base": world.second_base, "canonical_target_id": "target-1",
                         "source_worker_id": "implementation-worker-0"}]}

        def adopted(world, held, prepared):
            deployment = held.composed.deployment
            processes, logs, event_homes = [], [], []
            def cleanup():
                for process in processes:
                    if process.poll() is None:
                        process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                for log in logs:
                    log.close()
            self.addCleanup(cleanup)
            original_engine = world.engine
            world.quiescing = lambda: original_engine
            starts = []
            created = {}
            seen = []
            def engine(argv, **options):
                """The apply body, launched by EITHER launch shape.

                W285465 review 2026-09-28T16-55-25Z CONFIRMED the defect and located it here,
                and its probe named the numbers: this wrapper saw create4/start4, launched the
                preparation body once and THE APPLY BODY ZERO TIMES. The test it exonerates me
                of is not the one I checked -- I measured the preparation wrapper in
                `test_managed_preparation` and reported "no `--entrypoint`", which says nothing
                about a wrapper that returns unless the verb is `run`. That exoneration is
                withdrawn.

                A GOVERNED START IS TWO ACTS (W275774): `create` composes the container so a
                resource token can be bound to it, and `start` activates it. This wrapper only
                ever looked at `run`, so a governed apply composed its container, was activated,
                and no body ever ran inside it -- which is exactly the stall the last two claims
                chased through the scheduler. The dispatch below is one decision:

                  * `create` WITHOUT `--entrypoint` is INERT. It records the composed argv under
                    the identity the engine minted and launches nothing, because a created
                    container is not a running one.
                  * `start` of a recorded identity launches THAT argv, and `pop` makes it exactly
                    one launch per create -- a second activation of the same identity is not a
                    second body.
                  * `run` WITHOUT `--entrypoint` launches directly, unchanged, so the ungoverned
                    shape and every replay through it behave exactly as they did.
                  * `stop` and `rm` still reap the children before answering, so cleanup is
                    unchanged.

                THE MOUNTS COME FROM THE COMPOSED ARGV either way, which is what keeps the
                apply-body SELECTION honest: `managed-apply.json` under `/input/source` is on the
                `create` vector, never on the bare `start`, so the recorded argv is the only
                thing that can answer "is this the apply".
                """
                seen.append(list(argv))
                answer = original_engine(argv, **options)
                if argv[1] in ("stop", "rm"):
                    for process in processes:
                        process.wait(timeout=5)
                    return answer
                if argv[1] == "create" and "--entrypoint" not in argv:
                    created[(answer.get("stdout") or "").strip() or argv[-1]] = list(argv)
                    return answer
                if argv[1] == "start" and argv[-1] in created:
                    launching = created.pop(argv[-1])
                elif argv[1] == "run" and "--entrypoint" not in argv:
                    launching = list(argv)
                else:
                    return answer
                # FROM HERE THE COMPOSED VECTOR IS WHAT IS READ, not the activation.
                argv = launching
                mounts = {}
                for index, arg in enumerate(argv[:-1]):
                    if arg == "--mount":
                        parts = dict(part.split("=", 1) for part in argv[index + 1].split(",") if "=" in part)
                        mounts[parts["target"]] = parts["source"]
                if not os.path.isfile(os.path.join(mounts.get("/input/source", ""), "managed-apply.json")):
                    return answer
                capacity = integration_capacity_of(held.job, prepared["managed_result_id"])
                phases = {one["phase"]: one for one in capacity["members"]}
                self.assertEqual(phases["apply"]["state"], "admitted")
                self.assertEqual(phases["prepare"]["state"], "ended")
                self.assertNotIn(deployment.given["integration_target"], mounts.values())
                starts.append(phases["apply"]["execution_attempt_id"])
                event_homes.append(next(source for target, source in mounts.items() if target.endswith('/events')))
                if cancelled is True:
                    # LABELLED SIMULATION at the engine boundary (06A): an
                    # apply container that runs and never answers, so the
                    # Run is cancelled while it is applying.
                    return answer
                if over:
                    # LABELLED SIMULATION at the engine boundary: a runaway
                    # apply container that fills its delivered temp space and
                    # never answers. No body is launched; the bytes are real.
                    from baton_v12.worker_manager import temp_space
                    runaway = os.path.join(mounts["/scratch"], temp_space.TEMP_PREFIX + "runaway")
                    os.mkdir(runaway)
                    with open(os.path.join(runaway, "big"), "wb") as stream:
                        stream.write(os.urandom(1 << 20))
                    return answer
                code = r'''
import functools, json, sys
sys.path.insert(0, sys.argv[1])
from baton_v12 import worker_response
sys.modules["worker_response"] = worker_response
import baton_worker, integration_entry
import traceback
original_work = integration_entry.ManagedApplyAgent.work
def traced_work(self, *args):
    try:
        return original_work(self, *args)
    except BaseException:
        traceback.print_exc()
        raise
integration_entry.ManagedApplyAgent.work = traced_work
original_handle = baton_worker.handle
def traced_handle(*args):
    try:
        return original_handle(*args)
    except BaseException:
        traceback.print_exc()
        raise
baton_worker.handle = traced_handle
mounts = json.loads(sys.argv[2])
# 05R: bind the `/scratch` and verifier mounts the composed vector carries, as
# the container would, and ONLY those (`worker_temp.emulate_mounts`, LABELLED
# SIMULATED MOUNTS): a vector without them leaves the adapter refusing.
# The adapter imports `source_profiles` under the name the image gives it.
import os
sys.path.insert(0, os.path.join(sys.argv[1], "..", "python", "src", "baton_v12"))
import claude_agent  # first: the harness installs its default after this import
from tests.manager import worker_temp
worker_temp.emulate_mounts(mounts)
baton_worker.INPUT_ROOT = mounts['/input']
baton_worker.OUTPUT_ROOT = mounts['/output']
integration_entry.ManagedApplyAgent = functools.partial(integration_entry.ManagedApplyAgent,
    output_root=mounts['/output'])
launch = next(source for target, source in mounts.items() if target.endswith('launch.json'))
command = next(source for target, source in mounts.items() if target.endswith('/command'))
event = next(source for target, source in mounts.items() if target.endswith('/events'))
sys.exit(integration_entry.main(launch_place=launch, command_root=command, event_root=event, bundle_root=mounts['/input/source'], scratch=sys.argv[3]))
'''
                log = tempfile.TemporaryFile()
                logs.append(log)
                processes.append(subprocess.Popen([sys.executable, "-c", code, str(WORKER), json.dumps(mounts),
                                                    os.path.join(world.root, "apply-scratch")], stdout=log, stderr=log))
                return answer
            # All these are the same configured fake engine boundary. The
            # apply process itself executes the real ordinary entry/workload.
            operations = deployment._integration_operations
            parent = operations.operations if hasattr(operations, "operations") else operations
            if isinstance(parent, stage_fixture.stage_execution._PerJobIntegration):
                parent = parent.held["job-a"]   # the driven Job's own entry (two bound Jobs)
            from baton_v12.worker_manager.oci import EnginePort
            parent._worker.engine = EnginePort(engine)
            deployment._engine_run = engine
            cuts, reopened, effects = [], [], []
            from unittest import mock
            from baton_v12.contracts import ContractRefusal
            original_effect = GitIntegrationProfile.publish_with_receipt
            def interrupted_effect(profile, *args, **kwargs):
                effects.append(True)
                answer = None if cut == "unknown-effect" else original_effect(profile, *args, **kwargs)
                if cut in ("target-effect", "unknown-effect") and not cuts:
                    cuts.append({"receipt": answer, "root": integration_capacity_of(held.job, prepared["managed_result_id"])["root"]["lifecycle"],
                                 "publication": reconciliation.publication_of(deployment.integration, prepared["managed_result_id"], "apply")["state"]})
                    raise ContractRefusal("refused", "precondition", "selected interruption after the atomic target effect")
                return answer
            effect_patch = mock.patch.object(GitIntegrationProfile, "publish_with_receipt", interrupted_effect)
            effect_patch.start()
            self.addCleanup(effect_patch.stop)
            if cut == "authority-receipt":
                imported = reconciliation.record_managed_imported
                def lost_final(*args, **kwargs):
                    if not cuts:
                        cuts.append({"root": "open", "publication": "settled"})
                        raise ContractRefusal("refused", "precondition", "selected loss after Authority receipt")
                    return imported(*args, **kwargs)
                final_patch = mock.patch.object(reconciliation, "record_managed_imported", lost_final)
                final_patch.start()
                self.addCleanup(final_patch.stop)
            if cut == "failed-outcome":
                from baton_v12.job_manager import integration_capacity
                ending = integration_capacity.begin_integration_ending
                def lost_failure(*args, **kwargs):
                    if kwargs["reason"] == "managed integration failed" and not cuts:
                        cuts.append({"root": "open", "publication": None})
                        raise ContractRefusal("refused", "precondition", "selected loss after owned failure")
                    return ending(*args, **kwargs)
                failure_patch = mock.patch.object(integration_capacity, "begin_integration_ending", lost_failure)
                failure_patch.start()
                self.addCleanup(failure_patch.stop)
            forbidden = []
            from baton_v12 import host_git as fixed_git

            def host_git(argv, **kwargs):
                # 07C: a host_git Command; its words are read, never run here.
                words = (argv.argv if isinstance(argv, fixed_git.Command) else tuple(argv))
                if not words or not fixed_git.is_git(argv) or "merge" in words:
                    forbidden.append(list(words))
                    raise AssertionError("managed coordinator attempted a merge or harness")
                return _git_run(argv, **kwargs)
            host_patch = mock.patch.object(stage_fixture.stage_execution, "_git_run", host_git)
            host_patch.start()
            self.addCleanup(host_patch.stop)
            for argv in (["python3", "harness.py"], ["git", "merge", "candidate"]):
                with self.assertRaises(AssertionError):
                    stage_fixture.stage_execution._git_run(argv)
            forbidden.clear()
            if denied == "mapping":
                from tools.integration_placement import ManagedAuthorization
                authorize = ManagedAuthorization.authorized
                def changed_mapping(owner, operands):
                    return authorize(owner, dict(operands, content_digest="sha256:" + "9" * 64))
                mapping_patch = mock.patch.object(ManagedAuthorization, "authorized", changed_mapping)
                mapping_patch.start()
                self.addCleanup(mapping_patch.stop)
            admission_lost = []
            if cancelled == "planned":
                # INJECTED FAULT (06A F2): a crash after the lease grant, before the apply admission.
                from baton_v12.job_manager import integration_capacity
                admit = integration_capacity.admit_integration_execution

                def crashed_admission(*args, **kwargs):
                    if kwargs.get("phase") == "apply" and not admission_lost:
                        admission_lost.append(True)
                        raise ContractRefusal("refused", "precondition", "selected crash before the apply admission")
                    return admit(*args, **kwargs)
                lost_patch = mock.patch.object(integration_capacity, "admit_integration_execution", crashed_admission)
                lost_patch.start()
                self.addCleanup(lost_patch.stop)
            if cancelled == "queued":
                # 06A r5 (H4): THE COORDINATOR GRANTS NO LEASE (its own `None` answer: the target is
                # not free), so the apply's entry stands QUEUED with no lease -- the real state.
                from baton_v12.integration import queue as withheld_queue

                def no_grant(*args, **kwargs):
                    admission_lost.append(True)
                    return None
                grant_patch = mock.patch.object(withheld_queue, "grant_lease", no_grant)
                grant_patch.start()
                self.addCleanup(grant_patch.stop)
            if denied in ("grant", "target"):
                from baton_v12.job_manager import integration_capacity
                from baton_v12.integration import queue
                admission = integration_capacity.admit_integration_execution
                withdrawn = []
                def after_admission(*args, **kwargs):
                    answer = admission(*args, **kwargs)
                    if kwargs["phase"] == "apply" and not withdrawn:
                        if denied == "grant":
                            queue.block_target(deployment.integration, **kwargs["grant"], reason="selected grant withdrawal", detail={"why": "pre-start gate test"})
                        else:
                            from baton_v12.contracts import digest
                            source = os.path.join(deployment.given["state_root"], "managed-results", digest(prepared["managed_result_id"])[7:], "objects")
                            self.assertEqual(_git_run(["git", "--git-dir=" + deployment.given["integration_target"], "fetch", "--quiet", source, prepared["derived_candidate"]["revision"]])["returncode"], 0)
                            self.assertEqual(_git_run(["git", "--git-dir=" + deployment.given["integration_target"], "update-ref", "refs/heads/main", prepared["derived_candidate"]["revision"], world.base])["returncode"], 0)
                        withdrawn.append(True)
                    return answer
                admission_patch = mock.patch.object(integration_capacity, "admit_integration_execution", after_admission)
                admission_patch.start()
                self.addCleanup(admission_patch.stop)
            judged, reports = set(), []
            if over:
                from tools import single_worker
                from baton_v12.job_manager import temp_space_ledger
                stops = []
                real_reservation = single_worker._TempSpaceOwner.reservation

                def lowered(owner, attempt_id):
                    # The reservation the Job store holds, lowered for this
                    # case so one megabyte is over it.
                    found = real_reservation(owner, attempt_id)
                    return found if found is None or attempt_id not in starts else dict(found, bytes=4096)

                def watched(argv, **options):
                    if argv[1] == "stop" and starts:
                        stops.append((argv[-1], temp_space_ledger.failure_of(held.job, starts[0]) is not None))
                    return engine(argv, **options)

                for patch in (mock.patch.object(single_worker._TempSpaceOwner, "reservation", lowered),
                              mock.patch.object(single_worker, "TEMP_SPACE_MEASURE_SECONDS", 0)):
                    patch.start()
                    self.addCleanup(patch.stop)
                parent._worker.engine = EnginePort(watched)
                deployment._engine_run = watched
            def reopen():
                nonlocal deployment
                retired = held.composed
                old_authority = retired.deployment.authority
                retired.close()
                held.job.close()
                held.control.close()
                import sqlite3
                with self.assertRaises(sqlite3.ProgrammingError):
                    old_authority.project_work(world.work)
                held.job, held.control, held.composed = world.serving()
                world._composed = held.composed
                deployment = held.composed.deployment
                deployment._integration_operations._worker.engine = EnginePort(engine)
                deployment._engine_run = engine
                reopened.append(True)
            if cut == "adoption":
                reopen()
            for _ in range(10 if denied else 200):
                reports.append(sweep(held.job, held.composed, now=fixtures.NOW))
                if cuts and not reopened:
                    self.assertEqual(cuts[0]["root"], "open")
                    self.assertEqual(cuts[0]["publication"], {"authority-receipt": "settled", "failed-outcome": None}.get(cut, "intended"))
                    reopen()
                    if cancelled in ("published", "intended"):
                        # 06A (D1/F2): the Run is cancelled straight after the
                        # crash, before any tick resumes the apply.
                        break
                current = reconciliation.managed_result_of(deployment.integration, prepared["managed_result_id"])
                if cut == "publication" and current["state"] == "published" and not reopened:
                    reopen()
                for key, execution in deployment.judges.items():
                    if key not in judged:
                        if denied == "missing" and len(judged) == 2:
                            continue
                        world.judgment_turn(held, execution, verdict="changes-requested" if denied == "rejected" else "accepted")
                        judged.add(key)
                result = reconciliation.managed_result_of(deployment.integration, prepared["managed_result_id"])
                state = world.states(held.job, held.composed)["integration"]
                if over and starts and temp_space_ledger.failure_of(held.job, starts[0]) is not None and stops:
                    break
                if admission_lost:
                    reopen()
                    return self.cancelled_before_admission(world, held, deployment, prepared, starts, seen,
                                                           queued=cancelled == "queued")
                if cancelled is True and starts and (attempts_of(held.control, starts[0]) or {}).get("execution_runtime") == "running":
                    break
                if state == "exceptional" or (state == "completed" and integration_capacity_of(held.job, result["managed_result_id"])["root"]["lifecycle"] == "ended"):
                    break
                time.sleep(0.01)
            for log in logs:
                log.seek(0)
            if cancelled and cancelled != "held":
                return self.cancelled_while_applying(world, held, deployment, starts, prepared, effects, seen,
                                                     published=cancelled if cancelled in ("published", "intended") else False)
            if cut == "target-effect" and state == "completed":
                receipt = deployment.authority.receipt(result["derived_proposal_id"], "integration")
                reopen()
                for _ in range(2):
                    sweep(held.job, held.composed, now=fixtures.NOW)
                self.assertEqual(world.states(held.job, held.composed)["integration"], "completed")
                self.assertEqual(deployment.authority.receipt(result["derived_proposal_id"], "integration"), receipt)
            if over:
                from baton_v12.job_manager import projection
                from tools import job_observation
                failure = temp_space_ledger.failure_of(held.job, starts[0])
                self.assertEqual((failure["classification"], failure["source"]), ("temp-space", "manager-measured"))
                if second:
                    # An INSTALLED instance has the setting's own command, and it names that instance.
                    self.assertIn(" pool set-temp-space --instance " + world.installed_places["instance"] + " --bytes ", failure["fix"])
                else:
                    self.assertIsNone(failure["fix"])
                self.assertIn("the manager measured", failure["detail"])
                # Recorded FIRST, then the exact apply container ordered stopped.
                self.assertEqual(len(starts), 1)
                self.assertTrue(stops and all(recorded for _runtime, recorded in stops), stops)
                self.assertEqual(attempts_of(held.control, starts[0])["runtime_id"], stops[0][0])
                self.assertIn(attempts_of(held.control, starts[0])["execution_runtime"], ("quiescent", "destroyed"))
                # No target effect, and nothing further is asked of the attempt.
                self.assertEqual(effects, [])
                self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)
                before = len(stops)
                for _ in range(3):
                    sweep(held.job, held.composed, now=fixtures.NOW)
                self.assertEqual(len(starts), 1)
                self.assertEqual(len(stops), before)
                # THE INTEGRATION STATUS LINE SAYS SO, from the Job store alone.
                self.assertEqual(world.states(held.job, held.composed)["integration"], "exceptional")
                document = projection.status(held.job, held.composed, observed_at=fixtures.NOW)
                stage = next(one for job in document["jobs"] for one in job["stages"] if one["kind"] == "integration")
                self.assertEqual(stage["temp_space_failure"], failure)
                facts = job_observation._stage_line(stage, fixtures.NOW)["facts"]
                self.assertIn("Temp space: FAILED (capacity, manager-measured): " + failure["detail"], facts)
                if not second:
                    self.assertIn("Remedy for the next Run: none; no supported command changes this", facts)
                if second:
                    def restart():
                        nonlocal deployment
                        held.composed.close()
                        held.job.close()
                        held.control.close()
                        held.job, held.control, held.composed = world.serving()
                        world._composed = held.composed
                        deployment = held.composed.deployment
                        deployment._integration_operations.held["job-a"]._worker.engine = EnginePort(watched)
                        deployment._engine_run = watched
                        return deployment
                    self.ended_by_the_installed_command(world, held, deployment, starts[0], result, failure, restart, watched,
                                                        lambda: (list(starts), list(stops)))
                    return
                self.settled_after_failure(world, held, deployment, starts[0], result, failure)
                return
            diagnostics = {"reports": [one for one in reports if one.get("started") or one.get("spoken")][-4:],
                           "logs": [log.read().decode(errors="replace") for log in logs],
                           "events": [[(file.name, file.read_text()) for file in Path(home).glob("*.json")] for home in event_homes],
                           "apply": [(one.request, one.operations._worker.observed_exchange({"attempt_id": attempt})) for attempt, one in getattr(held.composed.integrator, "managed_runtimes", {}).items()]}
            from baton_v12.job_manager.projection import stage_states, gates_of
            self.assertEqual(forbidden, [])
            dependent = {"stage_id": "dependent/implementation", "depends_on": json.dumps([{"job_id": "job-a", "kind": "integration"}])}
            gate = gates_of(dependent, stage_states(held.job, held.composed))[0]
            self.assertEqual(gate["open"], not failed and not denied and cut != "unknown-effect")
            if denied:
                self.assertNotEqual(state, "completed", diagnostics)
                self.assertEqual(starts, [])
                self.assertEqual(effects, [])
                self.assertIsNone(reconciliation.publication_of(deployment.integration, result["managed_result_id"], "apply"))
                self.assertEqual(integration_capacity_of(held.job, result["managed_result_id"])["root"]["lifecycle"], "open")
                self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), prepared["derived_candidate"]["revision"] if denied == "target" else world.base)
                details = json.dumps(reports)
                self.assertIn({"missing": "frozen reports", "rejected": "did not accept", "mapping": "accepted frozen report", "grant": "grant", "target": "changed before the managed apply start"}[denied], details)
                return
            if cut == "unknown-effect":
                from baton_v12.integration import queue
                target = queue.target_of(deployment.integration, result["canonical_target_id"])
                self.assertEqual(state, "exceptional", diagnostics)
                self.assertEqual(target["state"], "blocked")
                self.assertIn("Human inspection", json.dumps(target))
                self.assertEqual(len(reopened), 1)
                self.assertEqual(len(effects), 1)
                self.assertEqual(len(starts), 1)
                self.assertEqual(queue.lease_of(deployment.integration, "managed-lease:" + starts[0])["state"], "live")
                self.assertEqual(integration_capacity_of(held.job, result["managed_result_id"])["root"]["lifecycle"], "open")
                self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)
                if cancelled == "held":
                    self.cancelled_over_a_blocked_target(world, held, deployment, starts[0], result, seen)
                return
            # 04I: managed preparation/apply use ordinary single-worker endings.
            # Prove both the recorded runtime and the actual credential custody.
            from baton_v12.worker_manager import attempts, credentials
            from tools import credential_sweep
            homes = [credentials.CredentialHome(place) for place in credential_sweep.configured_homes(deployment.given)]
            self.assertTrue(homes)
            for member in integration_capacity_of(held.job, result["managed_result_id"])["members"]:
                if member["state"] != "ended":
                    continue
                attempt = member["execution_attempt_id"]
                row = attempts.attempt_runtime_of(held.control, attempt)
                self.assertEqual(row["execution_runtime"], "destroyed")
                self.assertIn(row["cleanup"], ("complete", "retained"))
                for home in homes:
                    self.assertIsNone(home.read_state(attempt))
                    self.assertFalse(os.path.lexists(home.volatile_root(attempt)))
            self.assertEqual(credential_sweep.sweep(held.control, homes)["removed"], [])
            if failed:
                from baton_v12.job_manager.integration_capacity import failed_integration_of
                from baton_v12.integration import queue
                capacity = integration_capacity_of(held.job, prepared["managed_result_id"])
                root = capacity["root"]
                self.assertEqual(world.states(held.job, held.composed)["integration"], "exceptional", diagnostics)
                failure = failed_integration_of(held.job, root["stage_id"], root["episode"])
                self.assertIsNotNone(failure, diagnostics)
                self.assertTrue(failure["settled"])
                self.assertEqual(root["lifecycle"], "ended")
                self.assertEqual(len(reopened), 1 if cut else 0)
                self.assertEqual(effects, [])
                self.assertEqual(len(starts), 1)
                measured = result["phases"]["apply"]["result"]["report"]["status"]
                self.assertIn(measured, (143, 137)) if timed_out else self.assertEqual(measured, 0 if changed else 7)
                evidence = failure["evidence"]
                self.assertEqual(evidence["report"]["status"], measured)
                self.assertEqual(evidence["collected"], result["phases"]["apply"]["result"]["collected"])
                if changed:
                    self.assertFalse(evidence["report"]["unchanged"])
                    self.assertEqual(evidence["report"]["candidate"], result["prepared"]["head"])
                    # These two cases deliberately leave Git status clean.
                    if changed in ("head", "hidden"):
                        witness = json.loads((Path(world.root) / "apply-scratch" / "checkout-witness.json").read_text())
                        self.assertEqual(witness["status"], "")
                        self.assertNotEqual(witness["head"], result["prepared"]["head"]) if changed == "head" else self.assertEqual(witness["head"], result["prepared"]["head"])
                    from baton_v12.contracts import ContractRefusal
                    for field, forged in (("unchanged", True), ("status", 7), ("candidate", "0" * 40), ("request_digest", "sha256:" + "0" * 64)):
                        with self.assertRaises(ContractRefusal):
                            reconciliation.managed_apply_failure_evidence(deployment.integration, deployment.control, result["managed_result_id"], dict(evidence["report"], **{field: forged}))
                if timed_out:
                    self.assertEqual(result["phases"]["apply"]["task"]["execution_limits"]["boundaries"]["host_verification"]["seconds"], 1)
                self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), world.base)
                self.assertEqual(deployment.authority.canonical_target(), world.base)
                self.assertIsNone(deployment.authority.receipt(result["derived_proposal_id"], "integration"))
                self.assertEqual(queue.lease_of(deployment.integration, "managed-lease:" + starts[0])["state"], "released")
                for _ in range(2):
                    sweep(held.job, held.composed, now=fixtures.NOW)
                self.assertEqual(len(starts), 1)
                self.assertEqual(world.states(held.job, held.composed)["integration"], "exceptional")
                return
            self.assertEqual(world.states(held.job, held.composed)["integration"], "completed", diagnostics)
            self.assertEqual(result["state"], "imported")
            self.assertEqual(len(reopened), 0 if cut is None else (2 if cut == "target-effect" else 1))
            self.assertEqual(len(judged), 3)
            self.assertEqual(len(starts), 1)
            self.assertEqual(len(effects), 1)
            self.assertEqual(len(processes), 1)
            self.assertEqual(processes[0].wait(timeout=5), 0)
            self.assertEqual(deployment.reconciliation_profile.revision(deployment.given["integration_target"], "refs/heads/main"), result["prepared"]["head"])
            self.assertEqual(deployment.authority.canonical_target(), result["prepared"]["head"])
            actual = _git_run(["git", "--git-dir=" + deployment.given["integration_target"], "show", "refs/heads/main:harness.py"])
            self.assertEqual(actual["returncode"], 0)
            self.assertEqual(actual["stdout"], "print('the corrected harness')\n")
            self.assertEqual(integration_capacity_of(held.job, result["managed_result_id"])["root"]["lifecycle"], "ended")
            # -- and the identity negatives the corrected predicate must still keep ------
            #
            # W285465 review 2026-09-28T17-12-45Z. `retained_apply_report` compared the
            # result manifest's EXACT `input_manifest_digest` against the task's
            # `input_digest`, which this Work turned into the Job PROJECTION (W202663), so
            # every honest apply drifted. The correction derives the projection from the
            # exact manifest the result names, and THE TWO CASES BELOW are what stop that
            # from being a weakening: a wrong assignment and a wrong Job input each still
            # refuse, driven through the REAL request this run composed rather than a
            # hand-built one. TWO, NOT THREE -- review 2026-09-28T17-33-13Z caught this
            # comment claiming a missing-manifest case the loop never asserted. That
            # boundary is proved by the reviewer's own `review_missing_input_297784.py`
            # (2PASS), which faults the lookup at each reader and sees the precise
            # missing-manifest refusal; it is real evidence and is not reimplemented here
            # merely so an author's file contains it.
            from baton_v12.contracts import ContractRefusal as _Refusal, digest
            from tools import integration_bundle as _bundle
            # THE REQUEST COMES FROM THIS INSTANCE'S OWN RUNTIME, and a REOPENED integrator
            # has none: `managed_runtimes` lives in the object's `__dict__`, so a cut that
            # replaced the composition legitimately leaves it absent -- the diagnostics above
            # already read it with the same `getattr` for that reason. Measured, by
            # `test_reopen_after_target_effect_before_coordinator_settlement` erroring here.
            # THE SKIP IS BOUNDED BY AN ASSERTION so it can never quietly cover the ordinary
            # path: no cut means the runtime is there and the negatives run.
            live = getattr(held.composed.integrator, "managed_runtimes", {})
            if not live:
                self.assertIsNotNone(cut, "the ordinary path composed no apply runtime")
                print(json.dumps({"proof": "ordinary-managed-integration", "judgments": len(judged),
                                  "apply_starts": len(starts), "identity_negatives": "reopened",
                                  "result": result["managed_result_id"], "state": result["state"]},
                                 sort_keys=True))
                return
            composed = next(one.request for one in live.values())
            # THE POSITIVE FIRST, so the two refusals below are known to be about the
            # forgery rather than about a predicate that refuses everything. It answers
            # `(report, frozen facts)`, and the report is the worker's own measured one.
            proved, facts = _bundle.retained_apply_report(deployment.control, composed)
            self.assertEqual(proved["request_digest"], digest(composed))
            self.assertEqual(facts["result_id"], result["phases"]["apply"]["result"]["collected"]["result_id"])
            for member, forged, expected in (
                    ("assignment", dict(composed["task"]["assignment"],
                                        participant="somebody-else"),
                     "another fixed assignment"),
                    ("input_digest", "sha256:" + "0" * 64,
                     "another Job input")):
                with self.assertRaises(_Refusal) as caught:
                    _bundle.retained_apply_report(
                        deployment.control,
                        dict(composed, task=dict(composed["task"],
                                                 **{member: forged})))
                self.assertIn(expected, caught.exception.message)
            print(json.dumps({"proof": "ordinary-managed-integration", "judgments": len(judged), "apply_starts": len(starts),
                              "identity_negatives": 2,
                              "result": result["managed_result_id"], "state": result["state"]}, sort_keys=True))

        body = "import pathlib, sys\nsys.exit(7 if 'apply-scratch' in str(pathlib.Path.cwd()) else 0)\n" if failed else None
        if timed_out:
            body = "import pathlib, time\nif 'apply-scratch' in str(pathlib.Path.cwd()): time.sleep(30)\n"
        if changed:
            mutations = {
                "head": "subprocess.run(['git', 'checkout', '--quiet', '--detach', 'HEAD^'], check=True)",
                "untracked": "pathlib.Path('unexpected-file.txt').write_text('changed')",
                "hidden": "subprocess.run(['git', 'update-index', '--assume-unchanged', 'harness.py'], check=True); pathlib.Path('harness.py').write_text('changed after execution')",
            }
            body = "import json, pathlib, subprocess\nif 'apply-scratch' in str(pathlib.Path.cwd()):\n    " + mutations[changed] + "\n    (pathlib.Path.cwd().parent / 'checkout-witness.json').write_text(json.dumps({'head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(), 'status': subprocess.check_output(['git', 'status', '--porcelain'], text=True)}))\n"
        case.complete(configured=configure, completed=adopted, base_harness=body)


class ThePreparationHandoffRetainsItsGitObjects(unittest.TestCase):
    def test_parent_publishes_retained_candidate_and_waits_for_real_receipts(self):
        from tests.tools.test_managed_preparation import OneManagedPreparationCompletes
        from tests.job_manager import fixtures
        from baton_v12.job_manager import sweep
        from baton_v12.integration import reconciliation

        case = OneManagedPreparationCompletes("run")
        self.addCleanup(case.doCleanups)

        def configure(world):
            target = os.path.join(world.root, "publication-target.git")
            self.assertEqual(_git_run(["git", "clone", "--quiet", "--bare", world.source, target])["returncode"], 0)
            return {"integration_target": target, "integration_target_reference": "refs/heads/main"}

        def adopted(world, held, prepared):
            result_id = prepared["managed_result_id"]
            reports = []
            for _ in range(6):
                reports.append(sweep(held.job, held.composed, now=fixtures.NOW))
                result = reconciliation.managed_result_of(held.composed.deployment.integration, result_id)
                if result["state"] == "published":
                    break
            self.assertEqual(result["state"], "published", reports)
            self.assertEqual(reconciliation.retained_managed_preparation(held.composed.deployment.integration, result_id), prepared)
            authority = held.composed.deployment.authority
            proposal = authority.proposal(result["derived_proposal_id"])
            self.assertEqual(proposal["candidate_digest"], prepared["derived_candidate"]["revision"])
            self.assertEqual(proposal["assignment_ref"]["participant"], prepared["assignment"]["participant"])
            self.assertNotEqual(proposal["assignment_ref"], prepared["assignment"])
            for kind in ("verification", "review", "approval"):
                self.assertIsNone(authority.receipt(result["derived_proposal_id"], kind))
            print(json.dumps({"proof": "managed-publication-awaits-independent-receipts", "result": result_id,
                              "proposal": result["derived_proposal_id"], "state": result["state"]}, sort_keys=True))

        case.complete(completed=adopted, configured=configure)

    def test_ordinary_retained_custody_materializes_without_execution_roots(self):
        from tests.tools.test_managed_preparation import OneManagedPreparationCompletes
        from tools.integration_placement import materialize_prepared_objects

        case = OneManagedPreparationCompletes("run")
        self.addCleanup(case.doCleanups)

        def adopted(world, held, prepared):
            self.assertIsNotNone(prepared["objects"])
            repository = os.path.join(world.root, "retained-derived-objects")
            answer = materialize_prepared_objects(held.control, prepared, repository=repository,
                                                   profile=GitIntegrationProfile(_git_run), reader=held.composed.deployment.integration_object_runner)
            self.assertEqual(answer["head"], prepared["derived_candidate"]["revision"])
            self.assertEqual(answer["tree"], prepared["derived_candidate"]["tree"])
            self.assertEqual(materialize_prepared_objects(held.control, prepared, repository=repository,
                                                          profile=GitIntegrationProfile(_git_run), reader=held.composed.deployment.integration_object_runner), answer)

        case.complete(completed=adopted)

    def test_exact_objects_and_git_modes_survive_the_preparation_scratch(self):
        """Real producer/workload export; ordinary retained custody is separate."""
        from tests.tools.test_managed_preparation import OnePreparationRunsThroughTheOrdinaryWorker

        class ExecutableCandidate(OnePreparationRunsThroughTheOrdinaryWorker):
            def history(self, conflicting=False):
                revisions = super().history(conflicting)
                self.line.run(["checkout", "--quiet", "-b", "executable-candidate", revisions["candidate"]])
                self.line.write("tool.sh", "#!/bin/sh\nexit 0\n")
                os.chmod(os.path.join(self.line.place, "tool.sh"), 0o755)
                revisions["candidate"] = self.line.commit("candidate includes an executable")
                return revisions

        case = ExecutableCandidate("run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        answer = case.agent().work(case.launch(), case.declared())
        self.assertEqual(answer["disposition"], "completed")
        report = case.report()
        derived = report["derived_candidate"]
        objects = os.path.join(case.scratch, "objects")
        tree_entry = _git_run(["git", "-C", objects, "ls-tree", derived["revision"], "--", "tool.sh"])
        self.assertEqual(tree_entry["returncode"], 0)
        self.assertTrue(tree_entry["stdout"].startswith("100755 blob "))
        emitted = Path(case.output, "candidate", "tool.sh")
        self.assertEqual(emitted.read_bytes(), b"#!/bin/sh\nexit 0\n")
        self.assertEqual(emitted.stat().st_mode & 0o111, 0)
        self.assertTrue(Path(case.output, "objects", "objects.bundle").is_file())
        measured = next(one for one in report["states"]["combined"]["content"]["entries"] if one["path"] == "tool.sh")
        self.assertEqual(set(measured), {"path", "content_digest", "bytes"})
        portable = os.path.join(case.root.name, "input-objects-only")
        self.assertEqual(_git_run(["git", "init", "--quiet", "--bare", portable])["returncode"], 0)
        fetched = _git_run(["git", "-C", portable, "fetch", "--quiet", os.path.join(case.input, "source", "objects.bundle"), "refs/*:refs/input/*"])
        self.assertEqual(fetched["returncode"], 0)
        missing = _git_run(["git", "-C", portable, "cat-file", "-e", derived["revision"] + "^{commit}"])
        self.assertNotEqual(missing["returncode"], 0)
        retained = tempfile.TemporaryDirectory(prefix="v12-prepared-object-reader-")
        self.addCleanup(retained.cleanup)
        self.assertEqual(_git_run(["git", "init", "--quiet", "--bare", retained.name])["returncode"], 0)
        imported = _git_run(["git", "-C", retained.name, "fetch", "--quiet", str(Path(case.output, "objects", "objects.bundle")), "refs/baton/prepared/candidate:refs/retained/candidate"])
        self.assertEqual(imported["returncode"], 0)
        case.doCleanups()
        self.assertFalse(Path(case.scratch).exists())
        self.assertEqual(_git_run(["git", "-C", retained.name, "rev-parse", "refs/retained/candidate"])["stdout"].strip(), derived["revision"])
        self.assertEqual(_git_run(["git", "-C", retained.name, "rev-parse", "refs/retained/candidate^{tree}"])["stdout"].strip(), derived["tree"])
        mode = _git_run(["git", "-C", retained.name, "ls-tree", derived["revision"], "--", "tool.sh"])
        self.assertTrue(mode["stdout"].startswith("100755 blob "))
        print(json.dumps({"proof": "exact-preparation-object-export", "derived_revision": derived["revision"],
                          "derived_tree": derived["tree"], "git_mode": "100755", "scratch_gone": True}, sort_keys=True))


class TheTargetEffectAndReceiptAreOneTransaction(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(prefix="v12-managed-apply-")
        self.addCleanup(self.home.cleanup)
        self.line = RealLine(os.path.join(self.home.name, "target"))
        self.line.write("feature.py", "VALUE = 1\n")
        self.old = self.line.commit("base")
        self.line.write("feature.py", "VALUE = 2\n")
        self.new = self.line.commit("approved")
        self.reference = "refs/baton/targets/local"
        self.line.run(["update-ref", self.reference, self.old])
        self.profile = GitIntegrationProfile(_git_run)
        self.receipt = {"publication": "publication-a", "old": self.old, "new": self.new}
        self.checks = []

    def publish(self, **changed):
        operands = dict(reference=self.reference, imported=self.new, reviewed=self.old,
                        publication_id="publication-a", receipt=self.receipt,
                        before_commit=lambda: self.checks.append("grant"))
        operands.update(changed)
        return self.profile.publish_with_receipt(self.line.place, **operands)

    def test_target_and_exact_receipt_survive_a_new_owner(self):
        before = self.profile.publication_receipt(self.line.place, publication_id="publication-a")
        self.assertIsNone(before)
        receipt = self.publish()
        self.assertEqual(self.checks, ["grant"])
        self.assertEqual(self.line.run(["show", self.reference + ":feature.py"]), "VALUE = 2")
        reopened = GitIntegrationProfile(_git_run)
        self.assertEqual(reopened.publication_receipt(self.line.place, publication_id="publication-a"), receipt)
        self.assertEqual(receipt["document"], self.receipt)

    def test_stale_target_cas_creates_no_receipt(self):
        self.line.run(["update-ref", self.reference, self.new, self.old])
        with self.assertRaises(IntegrationProfileRefusal):
            self.publish()
        self.assertEqual(self.profile.revision(self.line.place, self.reference), self.new)
        self.assertIsNone(self.profile.publication_receipt(self.line.place, publication_id="publication-a"))


    def test_receipt_collision_does_not_advance_the_target(self):
        reference = self.profile.publication_reference("publication-a")
        self.line.run(["update-ref", reference, self.old])
        with self.assertRaises(IntegrationProfileRefusal):
            self.publish()
        self.assertEqual(self.profile.revision(self.line.place, self.reference), self.old)
        self.assertEqual(self.line.run(["rev-parse", reference]), self.old)

    def test_lost_transaction_reply_recovers_without_another_effect(self):
        calls = []

        def lost(argv, **options):
            answer = _git_run(argv, **options)
            if "update-ref" in argv and "--stdin" in argv:
                calls.append(tuple(argv))
                raise RuntimeError("reply lost after transaction")
            return answer

        self.profile = GitIntegrationProfile(lost)
        with self.assertRaisesRegex(RuntimeError, "reply lost"):
            self.publish()
        recovered = GitIntegrationProfile(_git_run).publication_receipt(self.line.place, publication_id="publication-a")
        self.assertEqual(recovered["document"], self.receipt)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.profile.revision(self.line.place, self.reference), self.new)

    def test_grant_is_checked_after_receipt_object_work_before_transaction(self):
        seen = []

        def run(argv, **options):
            seen.append(tuple(argv))
            return _git_run(argv, **options)

        def revoked():
            self.assertTrue(any("hash-object" in argv for argv in seen))
            self.assertFalse(any("update-ref" in argv for argv in seen))
            raise RuntimeError("grant revoked")

        self.profile = GitIntegrationProfile(run)
        with self.assertRaisesRegex(RuntimeError, "grant revoked"):
            self.publish(before_commit=revoked)
        self.assertEqual(self.profile.revision(self.line.place, self.reference), self.old)
        self.assertIsNone(self.profile.publication_receipt(self.line.place, publication_id="publication-a"))


class TheLocalReceiptOwnerComposesWithPlacement(unittest.TestCase):
    """Real target receipt; surrounding authorization/exclusion remain fixtures."""

    def setUp(self):
        from tests.tools.test_managed_integration import PlacementCase
        self.case = PlacementCase("run")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.custody()
        self.case.stopped()
        self.configure(_git_run)

    def configure(self, runner):
        from tools.integration_placement import LocalGitTargetOwner
        from tests.tools.test_managed_integration import ORCHESTRATION
        case = self.case
        case.profile = GitIntegrationProfile(runner)
        case.target_owner = LocalGitTargetOwner(
            coordinator=case.coordinator, manager=case.store, profile=case.profile,
            execution_owner=case.execution_owner, authorization=case.authorization,
            repository=case.repository, reference=case.reference, managed_result_id=ORCHESTRATION)

    def test_real_receipt_publication_and_historical_replay(self):
        first = self.case.publish()
        self.assertEqual(first["outcome"], "published")
        self.assertEqual(self.case.standing(), self.case.candidate)
        self.configure(_git_run)
        replayed = self.case.publish()
        self.assertEqual(replayed["outcome"], "replayed")
        self.assertEqual(replayed["imported_revision"], first["imported_revision"])

    def test_lost_reply_is_settled_from_the_real_receipt(self):
        calls = []

        def lost(argv, **options):
            answer = _git_run(argv, **options)
            if "update-ref" in argv and "--stdin" in argv:
                calls.append(tuple(argv))
                raise RuntimeError("target reply lost")
            return answer

        self.configure(lost)
        with self.assertRaisesRegex(RuntimeError, "target reply lost"):
            self.case.publish()
        self.configure(_git_run)
        self.assertEqual(self.case.publish()["outcome"], "resumed")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.case.standing(), self.case.candidate)


class ContextFreeIntegrationReceiptBoundary(unittest.TestCase):
    """Focused real handle/output checks; C1 separately runs the apply entry."""

    def attempt(self, *, seen_change=None, output="missing-optional", produce=False):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest import mock
        from tests.manager import input_roots
        from tests.manager.test_claude_context import declaration
        import baton_worker
        given, assignment = input_roots.documents(work_ref={"authority_uuid": "0000000a" + "0" * 24, "work_id": "0000000a-W1"}, participant="baton.integrator", generation=1, runtime_attempt_id="apply-boundary")
        seen = {"role": "integration", "schema": "baton.worker-launch/3"}
        seen.update(seen_change or {})
        calls = []
        def work(*unused):
            calls.append(True)
            if produce:
                (root / "provider-context-receipt").mkdir()
                (root / "provider-context-receipt/receipt.json").write_text("{}")
            return {"disposition": "completed", "recap": "unit boundary", "outputs": [{"name": "provider-context-receipt", "status": output, "result_metadata": {}}]}
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            with mock.patch.object(baton_worker, "INPUT_ROOT", home), mock.patch.object(baton_worker, "OUTPUT_ROOT", home), mock.patch.object(baton_worker, "input_manifest", return_value=(given, [declaration()])), mock.patch.object(baton_worker, "assignment_manifest", return_value=assignment):
                try:
                    answer = baton_worker.handle({"protocol": baton_worker.PROTOCOL, "session": "unit-session", "operation_id": "unit-apply", "operation": "work"}, {"operation_id": "unit-apply"}, seen, SimpleNamespace(work=work), set())
                except baton_worker.WorkerFault:
                    self.assertFalse((root / "output.json").exists())
                    if seen_change:
                        self.assertEqual(calls, [])
                    raise
                self.assertTrue((root / "output.json").is_file())
                self.assertEqual(answer["outputs"], [])
                self.assertFalse((root / "provider-context-receipt").exists())

    def test_exact_optional_absence_publishes_completion(self):
        self.attempt()

    def test_present_or_physically_produced_receipt_never_publishes(self):
        import baton_worker
        for status, produced in [("present", True), ("missing-optional", True), ("present", False)]:
            with self.subTest(status=status, produced=produced), self.assertRaises(baton_worker.WorkerFault):
                self.attempt(output=status, produce=produced)

    def test_delivered_context_and_context_schema_refuse_before_work(self):
        import baton_worker
        for changed in [{"provider_context": None}, {"provider_context": {}}, {"schema": baton_worker.CONTEXT_LAUNCH_SCHEMA}, {"role": "unsupported"}]:
            with self.subTest(changed=changed), self.assertRaises(baton_worker.WorkerFault):
                self.attempt(seen_change=changed)
