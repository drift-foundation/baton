"""Job 05U (owner 2026-12-16): `account pause` / `account resume` for one instance.

Real Job store, scheduler, status and installed-command owners. No provider,
engine or broker is involved: the installed case registers an account whose
broker root does not exist at all, and proves nothing outside the Job store
changes.
"""
import io
import json
import os
import shlex
from pathlib import Path
from unittest import mock

from baton_v12.authority.catalog import _Owner
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (account_pause, admission_drain, episodes, read_snapshot, scheduler, status,
                                   submission, worker_lock)
from baton_v12.job_manager import failure_analysis
from tests.job_manager import fixtures, test_scheduling as pools
from tests.job_manager import test_cost_tier as tiers, test_retained_failure_analysis as analysis


def identified(worker_id, lane, kinds, account):
    worker = pools.worker(worker_id, lane, "baton." + worker_id, kinds)
    worker["identity"] = {"vendor": "anthropic", "family": None, "model": None, "account": account, "worker": worker_id}
    return worker


def pool(*extra):
    return pools.pool(workers=[identified("impl-a", "implementation", ["implementation"], "claude-team"),
                               identified("impl-b", "implementation", ["implementation"], "claude-team"),
                               identified("impl-c", "implementation", ["implementation"], "codex-solo"),
                               identified("review-a", "review", ["review"], "codex-solo"), *extra])


def read_rows_of(store, kind):
    """The committed journal results of one kind, oldest first."""
    return account_pause._records(store, kind)


def configured(deployment, registry, references):
    """Rewrite an installed deployment so each worker names the registry and one credential reference."""
    document = json.loads(Path(deployment).read_bytes())
    for worker in document["workers"]:
        if worker["worker_id"] in references:
            worker["deployment"]["credential_sources"] = str(registry)
            worker["deployment"]["credential_profile"] = {
                "claude": {"provider": "operator-file", "reference": references[worker["worker_id"]]}}
    Path(deployment).write_text(json.dumps(document))


class _PauseCase(pools.PoolCase):
    def setUp(self):
        super().setUp()
        self.owner = _Owner(fixtures.UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        # The fixture store is not under an installed instance: name a real
        # selector path so printed commands are the installed ones.
        self.selector = os.path.join(self.root, "instance.json")
        self.naming = mock.patch.object(worker_lock, "selector_of", lambda store: self.selector)
        self.naming.start()
        self.addCleanup(mock.patch.stopall)
        self.activate(pool())

    def attempt(self, name, kind="implementation"):
        fixtures.admitted_submit(self.jobs, fixtures.submission(submission_id="submission-" + name,
            jobs=[fixtures.job(name, stages=[fixtures.stage(kind, "work:" + name)])]))
        stage = submission.stages_of(self.jobs, name)[0]
        return episodes.attempting(stage, episodes.live_of(self.jobs, stage["stage_id"]))

    def pause(self, operation, account, reason=None):
        return account_pause.pause(self.jobs, self.owner, operation_id=operation, account=account, reason=reason)

    def resume(self, operation, account):
        return account_pause.resume(self.jobs, self.owner, operation_id=operation, account=account)

    def resume_line(self, operation, account):
        words = ["account", "resume", account]
        return shlex.join(["baton-v12-stack", *words, "--instance", self.selector,
                           "--request-id", worker_lock.request_id(*words, operation)])

    def stage_of(self, job_id):
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW)
        return next(one for job in doc["jobs"] if job["job_id"] == job_id for one in job["stages"])


class Admission(_PauseCase):
    def test_a_paused_account_admits_nothing_new_and_scheduling_uses_the_other_workers(self):
        receipt = self.pause("pause-team", "claude-team", reason="conserve the shared subscription")
        self.assertEqual((receipt["changed"], receipt["workers"], receipt["running"]), (True, ["impl-a", "impl-b"], []))
        self.assertEqual((receipt["actor"]["participant"], receipt["at"]), ("fixture.owner", fixtures.NOW))
        self.assertEqual(receipt["resume"], self.resume_line("pause-team", "claude-team"))
        first, second = self.attempt("one"), self.attempt("two")
        # impl-a would be chosen first; the pause sends the work to the unpaused worker.
        self.assertEqual(scheduler.reserve(self.jobs, first)["worker_id"], "impl-c")
        # The other eligible worker is busy: reservation waits for capacity, and the WAITING names the paused
        # account beside it (round 3; `HeldAttempts` covers the causes and every surface).
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, second)
        self.assertIn("every effective worker/principal capacity is reserved", caught.exception.message)
        wait = scheduler.capacity_wait(self.jobs, second)
        self.assertEqual((wait["state"], wait["reason"], wait["workers"]),
                         ("WAITING", "Waiting for worker capacity; account claude-team is paused", ["impl-a", "impl-b", "impl-c"]))
        scheduler.release(self.jobs, first["attempt_id"], "completed")
        self.assertEqual(scheduler.reserve(self.jobs, second)["worker_id"], "impl-c")
        # Resume recomposes nothing and the paused workers take work again.
        generation = scheduler.active_generation(self.jobs)["generation"]
        ended = self.resume("resume-team", "claude-team")
        self.assertEqual((ended["changed"], ended["ended"]["operation_id"]), (True, "pause-team"))
        self.assertEqual(scheduler.active_generation(self.jobs)["generation"], generation)
        self.assertEqual(scheduler.reserve(self.jobs, self.attempt("three"))["worker_id"], "impl-a")

    def test_only_paused_workers_is_waiting_naming_the_account_and_the_exact_resume_command(self):
        from tests.tools import test_cli_help as cli
        self.pause("pause-team", "claude-team")
        self.pause("pause-solo", "codex-solo", reason="weekly limit")
        held = self.attempt("held")
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, held)
        self.assertFalse(caught.exception.durable)
        team, solo = self.resume_line("pause-team", "claude-team"), self.resume_line("pause-solo", "codex-solo")
        for said in ("is waiting", "account claude-team is paused (by fixture.owner at " + fixtures.NOW + ")",
                     "account codex-solo is paused (by fixture.owner at " + fixtures.NOW + ": weekly limit)",
                     "`" + team + "`", "`" + solo + "`"):
            self.assertIn(said, caught.exception.message)
        self.assertNotIn("run exactly ONE", caught.exception.message)
        wait = scheduler.capacity_wait(self.jobs, held)
        self.assertEqual((wait["state"], wait["reason"]), ("WAITING", "account claude-team is paused; account codex-solo is paused"))
        self.assertEqual((wait["workers"], wait["fixes"]), (["impl-a", "impl-b", "impl-c"], [team, solo]))
        self.assertEqual([(one["account"], one["actor"], one["at"], one["reason"]) for one in wait["paused"]],
                         [("claude-team", "fixture.owner", fixtures.NOW, None),
                          ("codex-solo", "fixture.owner", fixtures.NOW, "weekly limit")])
        # WAITING, never a DECISION and never a silent QUEUED: the account exists and can be resumed.
        self.assertIsNone(scheduler.admission_impossible(self.jobs, held))
        stage = self.stage_of("held")
        self.assertEqual(stage["capacity_wait"], wait)
        self.assertNotIn("admission_impossible", {key for key, value in stage.items() if value})
        # A Job-scoped status read (a detached snapshot) sees the instance-wide pause too.
        self.assertEqual(scheduler.capacity_wait(read_snapshot.load(self.jobs, ["held"]), held), wait)
        # The printed command is what the installed parser takes, as written.
        for command in wait["fixes"]:
            self.assertEqual(cli.invocation_problems(shlex.split(command)[1:], cli.installed_leaves()), [])
        self.resume("resume-solo", "codex-solo")
        self.assertIsNone(scheduler.capacity_wait(self.jobs, held))
        self.assertEqual(scheduler.reserve(self.jobs, held)["worker_id"], "impl-c")

    def test_attempts_already_running_finish_normally(self):
        live = self.attempt("live")
        self.assertEqual(scheduler.reserve(self.jobs, live)["worker_id"], "impl-a")
        receipt = self.pause("pause-team", "claude-team")
        running, = receipt["running"]
        self.assertEqual((running["run"], running["phase"], running["worker_id"], running["attempt"], running["state"]),
                         ("live", "implementation", "impl-a", live["attempt_id"], "reserved"))
        self.assertEqual(scheduler.allocation_of(self.jobs, live["attempt_id"])["allocation_state"], "reserved")
        # The existing reservation is answered as before; no second admission is needed for it.
        self.assertEqual(scheduler.reserve(self.jobs, live)["worker_id"], "impl-a")
        scheduler.release(self.jobs, live["attempt_id"], "completed")
        self.assertEqual(scheduler.allocation_of(self.jobs, live["attempt_id"])["allocation_state"], "released")
        self.assertEqual(scheduler.reserve(self.jobs, self.attempt("next"))["worker_id"], "impl-c")

    def test_a_role_bound_to_a_paused_worker_waits_and_resumes_on_it(self):
        self.activate(pool(identified("review-b", "review", ["review"], "claude-team")))
        review = self.attempt("bound", kind="review")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-a")
        scheduler.release(self.jobs, review["attempt_id"], "completed")
        self.pause("pause-solo", "codex-solo")
        wait = scheduler.capacity_wait(self.jobs, review)
        self.assertEqual((wait["reason"], wait["workers"], wait["fixes"]),
                         ("account codex-solo is paused", ["review-a"], [self.resume_line("pause-solo", "codex-solo")]))
        self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
        eligible = scheduler._eligible_workers(self.jobs, review, None)[2]
        with self.assertRaises(ContractRefusal) as caught:
            account_pause.admissible(self.jobs, review, eligible)
        self.assertIn("account codex-solo is paused", caught.exception.message)
        # An unbound stage of the same lane simply uses the unpaused reviewer.
        self.assertEqual(scheduler.reserve(self.jobs, self.attempt("free", kind="review"))["worker_id"], "review-b")
        self.resume("resume-solo", "codex-solo")
        self.assertEqual([one["worker_id"] for one in account_pause.admissible(self.jobs, review, eligible)],
                         [one["worker_id"] for one in eligible])
        self.assertIsNone(scheduler.capacity_wait(self.jobs, review))

    def test_an_addressed_answer_whose_worker_is_paused_waits(self):
        from baton_v12.job_manager import native_handoffs
        review = self.attempt("answer", kind="review")
        self.pause("pause-solo", "codex-solo")
        with mock.patch.object(native_handoffs, "pending_answer_destination", lambda store, stage: "baton.review-a"):
            self.assertEqual(scheduler.capacity_wait(self.jobs, review)["reason"], "account codex-solo is paused")
            self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
            with self.assertRaises(ContractRefusal) as caught:
                scheduler.reserve(self.jobs, review)
            self.assertIn(self.resume_line("pause-solo", "codex-solo"), caught.exception.message)
            self.resume("resume-solo", "codex-solo")
            self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-a")

    def test_a_pause_beside_a_lock_waits_and_a_lock_on_every_worker_is_still_the_decision(self):
        owner_lock = lambda operation, **target: worker_lock.lock(self.jobs, self.owner, operation_id=operation,
                                                                  reason="provider outage", **target)
        owner_lock("lock-c", worker_id="impl-c")
        self.pause("pause-team", "claude-team")
        held = self.attempt("mixed")
        # The unpaused worker is locked, the others are only paused: resuming is enough, so it WAITS.
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, held)
        self.assertIn("account claude-team is paused", caught.exception.message)
        self.assertNotIn("run exactly ONE", caught.exception.message)
        self.assertEqual(scheduler.capacity_wait(self.jobs, held)["workers"], ["impl-a", "impl-b"])
        self.assertIsNone(scheduler.admission_impossible(self.jobs, held))
        # A closed worker is no candidate for a first assignment, paused or not.
        admission_drain.close_worker(self.jobs, self.owner, operation_id="close-a", worker_id="impl-a", reason="maintenance")
        self.assertEqual(scheduler.capacity_wait(self.jobs, held)["workers"], ["impl-b"])
        # Locking the paused account too leaves nothing a resume alone would free: 02Y's DECISION stands.
        owner_lock("lock-team", account="claude-team")
        self.assertIsNone(scheduler.capacity_wait(self.jobs, held))
        self.assertEqual(scheduler.admission_impossible(self.jobs, held)["filter"], "locked-workers")
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, held)
        self.assertIn("run exactly ONE", caught.exception.message)

    def test_without_an_installed_instance_the_wait_says_no_command_can_be_printed(self):
        self.pause("pause-team", "claude-team")
        self.pause("pause-solo", "codex-solo")
        held = self.attempt("nowhere")
        with mock.patch.object(worker_lock, "selector_of", lambda store: None):
            wait = scheduler.capacity_wait(self.jobs, held)
            with self.assertRaises(ContractRefusal) as caught:
                scheduler.reserve(self.jobs, held)
        self.assertEqual((wait["state"], wait["fixes"], wait["note"]), ("WAITING", [], worker_lock.NO_SELECTOR))
        self.assertIn(worker_lock.NO_SELECTOR, caught.exception.message)
        self.assertNotIn("<", caught.exception.message)


class Durability(_PauseCase):
    def test_idempotent_by_request_id_and_by_state_with_actor_and_time(self):
        first = self.pause("pause-team", "claude-team", reason="conserve")
        self.instants.append("2026-09-02T00:00:09.000Z")
        self.assertEqual(self.pause("pause-team", "claude-team", reason="conserve"), first)
        with self.assertRaises(ContractRefusal) as caught:
            self.pause("pause-team", "claude-team", reason="other words")
        self.assertEqual(caught.exception.code, "operation-collision")
        with self.assertRaises(ContractRefusal) as caught:
            self.pause("pause-team", "codex-solo", reason="conserve")
        self.assertEqual(caught.exception.code, "operation-collision")
        # Pausing a paused account changes nothing and reports the open pause as recorded.
        again = self.pause("pause-team-2", "claude-team")
        self.assertEqual((again["changed"], again["current"]["operation_id"], again["current"]["at"], again["current"]["actor"]),
                         (False, "pause-team", fixtures.NOW, "fixture.owner"))
        self.assertEqual(account_pause.state(self.jobs)["claude-team"], first)
        ended = self.resume("resume-team", "claude-team")
        self.assertEqual(self.resume("resume-team", "claude-team"), ended)
        self.assertEqual((ended["changed"], ended["actor"]["participant"], ended["ended"]["at"]), (True, "fixture.owner", fixtures.NOW))
        self.assertEqual(self.resume("resume-team-2", "claude-team")["changed"], False)
        self.assertEqual(account_pause.state(self.jobs), {})
        self.assertEqual(account_pause.applying(self.jobs), {})

    def test_a_pause_survives_restart_and_covers_a_worker_added_later(self):
        self.pause("pause-team", "claude-team")
        early = self.pause("pause-later", "codex-later")
        self.assertEqual(early["workers"], [])
        self.jobs.close()
        self.jobs = self.store("jobs-2")
        self.assertEqual(sorted(account_pause.applying(self.jobs)), ["impl-a", "impl-b"])
        self.activate(pool(identified("impl-d", "implementation", ["implementation"], "codex-later")))
        self.assertEqual(sorted(account_pause.applying(self.jobs)), ["impl-a", "impl-b", "impl-d"])
        self.assertEqual(scheduler.reserve(self.jobs, self.attempt("after-restart"))["worker_id"], "impl-c")
        record = account_pause.state(self.jobs)["claude-team"]
        self.assertEqual((record["actor"]["participant"], record["at"], record["schema"]),
                         ("fixture.owner", fixtures.NOW, account_pause.SCHEMA))
        self.assertEqual(self.resume("resume-team", "claude-team")["changed"], True)
        self.assertEqual(sorted(account_pause.applying(self.jobs)), ["impl-d"])

    def test_another_instances_store_is_untouched(self):
        self.pause("pause-team", "claude-team")
        from baton_v12.job_manager import JobStore
        other = JobStore.open(os.path.join(self.root, "other-instance.sqlite3"), authority_uuid=fixtures.UUID,
                              incarnation="other-instance", clock=self.clock)
        self.addCleanup(other.close)
        document = pool()
        scheduler.activate_pool(other, document, pools.principals(document))
        self.assertEqual((account_pause.state(other), account_pause.applying(other)), ({}, {}))


class Visibility(_PauseCase):
    def test_drain_status_worker_header_and_worker_page_show_paused_with_actor_time_and_the_whole_resume(self):
        from tools import job_observation, job_tui
        self.pause("pause-team", "claude-team", reason="conserve the shared subscription")
        control = self.control()
        pauses = account_pause.report(self.jobs, self.selector)
        resume = self.resume_line("pause-team", "claude-team")
        self.assertEqual(pauses["accounts"], [dict(account="claude-team", at=fixtures.NOW, actor="fixture.owner",
                                                   reason="conserve the shared subscription", operation_id="pause-team",
                                                   resume=resume, workers=["impl-a", "impl-b"])])
        locks = worker_lock.state(self.jobs)
        held = dict(drain=dict(open=None), stop=dict(open=None), requests=[], creation_requests=[], recovery_requests=[],
                    safety=dict(safe_to_stop=True), switch=dict(ready_to_switch=False),
                    locks=dict(workers={}, accounts={}), paused_accounts=pauses["accounts"],
                    workers=[dict(admission_drain.worker_safety(self.jobs, control, worker, locks=locks, selector=self.selector),
                                  paused=pauses["workers"].get(worker, []))
                             for worker in ("impl-a", "impl-b", "impl-c", "review-a")])
        document = dict(admission_control=held, jobs=[], works=[])
        lines = admission_drain.summary(document)
        self.assertIn("impl-a: IDLE; PAUSED (account claude-team); outstanding bindings: 0", lines)
        self.assertIn("impl-c: IDLE; outstanding bindings: 0", lines)
        said = ("account claude-team: PAUSED conserve the shared subscription (by fixture.owner at " + fixtures.NOW
                + "); resume: " + resume)
        self.assertIn(said, lines)
        self.assertIn(" · PAUSED 2", job_observation.worker_header(document))
        self.assertIn(said, job_observation.admission_header(document, lines))
        page = job_tui._worker_lines(document, 60)
        self.assertTrue(any(line.startswith("impl-a") and line.endswith(" · PAUSED") for line in page), page)
        self.assertFalse(any(line.startswith("impl-c") and "PAUSED" in line for line in page))
        self.assertTrue(all(len(line) <= 60 for line in page), page)
        joined = " ".join(line.strip() for line in page)
        self.assertIn("PAUSED (account claude-team) conserve the shared subscription · by fixture.owner at", joined)
        # Split only between shell words with ` \` continuations: pasting the lines runs it exactly.
        start = page.index("        resume:")
        pasted = "\n".join(page[start + 1:start + 12])
        pasted = pasted[:pasted.index("\n      profile")]
        self.assertEqual(" ".join(part.strip() for part in pasted.split(" \\\n")), resume)


class ReservationEligibility(_PauseCase):
    """Round 2 (review item 3): WAITING is decided over the eligibility
    reservation itself uses, so the two never disagree."""

    def test_an_addressed_answer_waits_on_its_paused_worker_whatever_the_binding_or_closure(self):
        from baton_v12.job_manager import native_handoffs
        self.activate(pool(identified("review-b", "review", ["review"], "claude-team")))
        review = self.attempt("answer", kind="review")
        # The review role is bound to review-b; the pending answer is addressed to review-a.
        self.pause("pause-solo", "codex-solo")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-b")
        scheduler.release(self.jobs, review["attempt_id"], "completed")
        self.assertEqual(scheduler.role_assignment(self.jobs, "answer", "review")["worker_id"], "review-b")
        # And review-a is closed to FIRST assignments, which an addressed answer is not.
        admission_drain.close_worker(self.jobs, self.owner, operation_id="close-review-a", worker_id="review-a", reason="maintenance")
        again = dict(review, attempt_id="attempt-answer-2", offer_id="offer-answer-2")
        with mock.patch.object(native_handoffs, "pending_answer_destination", lambda store, stage: "baton.review-a"):
            wait = scheduler.capacity_wait(self.jobs, again)
            self.assertEqual((wait["state"], wait["reason"], wait["workers"], wait["fixes"]),
                             ("WAITING", "account codex-solo is paused", ["review-a"], [self.resume_line("pause-solo", "codex-solo")]))
            self.assertEqual(scheduler.capacity_wait(read_snapshot.load(self.jobs, ["answer"]), again), wait)
            self.assertIsNone(scheduler.admission_impossible(self.jobs, again))
            eligible = scheduler._eligible_workers(self.jobs, again, None)[2]
            with self.assertRaises(ContractRefusal) as caught:
                account_pause.admissible(self.jobs, again, eligible, selector=self.selector)
            self.assertIn("`" + self.resume_line("pause-solo", "codex-solo") + "`", caught.exception.message)
            self.resume("resume-solo", "codex-solo")
            self.assertIsNone(scheduler.capacity_wait(self.jobs, again))
            self.assertEqual([one["worker_id"] for one in account_pause.admissible(self.jobs, again, eligible)], ["review-a"])

    def test_an_underway_run_still_waits_on_its_pause_during_a_drain(self):
        under = self.attempt("under")
        self.assertEqual(scheduler.reserve(self.jobs, under)["worker_id"], "impl-a")
        scheduler.release(self.jobs, under["attempt_id"], "completed")
        fresh = self.attempt("fresh")
        admission_drain.drain_admissions(self.jobs, self.owner, operation_id="drain-1", instance_id="instance-1", reason="maintenance")
        self.pause("pause-team", "claude-team")
        # The drain holds only a Run that never dispatched; the underway Run's bound worker is paused, and it says so.
        wait = scheduler.capacity_wait(self.jobs, under)
        self.assertEqual((wait["state"], wait["reason"], wait["workers"], wait["fixes"]),
                         ("WAITING", "account claude-team is paused", ["impl-a"], [self.resume_line("pause-team", "claude-team")]))
        self.assertEqual(scheduler.capacity_wait(read_snapshot.load(self.jobs, ["under"]), under), wait)
        self.assertIsNone(scheduler.capacity_wait(self.jobs, fresh))
        # A stopped instance admits nothing at all: the stop, not the pause, is what the reader is told.
        admission_drain.prepare_stop(self.jobs, self.owner, operation_id="stop-1", instance_id="instance-1", reason="maintenance")
        self.assertIsNone(scheduler.capacity_wait(self.jobs, under))

    def test_a_job_scoped_read_sees_worker_closures_like_the_whole_store_read(self):
        """`job status J` and the TUI detail read a Job-scoped snapshot: a
        closure of a worker of ANOTHER Job's pool is instance-wide state."""
        admission_drain.close_worker(self.jobs, self.owner, operation_id="close-c", worker_id="impl-c", reason="maintenance")
        self.pause("pause-team", "claude-team")
        held = self.attempt("held")
        wait = scheduler.capacity_wait(self.jobs, held)
        self.assertEqual((wait["reason"], wait["workers"]), ("account claude-team is paused", ["impl-a", "impl-b"]))
        scoped = read_snapshot.load(self.jobs, ["held"])
        self.assertFalse(admission_drain.allows_first_assignment(scoped, "impl-c"))
        self.assertEqual(scheduler.capacity_wait(scoped, held), wait)
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW, job_ids=["held"])
        self.assertEqual(next(one for job in doc["jobs"] for one in job["stages"])["capacity_wait"], wait)

    def test_the_selector_is_resolved_before_the_reservation_transaction_opens(self):
        """DESIGN DB-1: no filesystem check while a database transaction is
        held. The instance selector a WAIT prints is a filesystem question."""
        self.naming.stop()
        seen = []

        def selector_of(store):
            seen.append(store._connection.in_transaction)
            return self.selector

        self.pause("pause-team", "claude-team")
        self.pause("pause-solo", "codex-solo")
        held = self.attempt("held")
        with mock.patch.object(worker_lock, "selector_of", selector_of):
            with self.assertRaises(ContractRefusal) as caught:
                scheduler.reserve(self.jobs, held)
        self.assertIn("`" + self.resume_line("pause-team", "claude-team") + "`", caught.exception.message)
        self.assertTrue(seen)
        self.assertEqual(set(seen), {False}, "the selector was resolved inside the reservation transaction")


class TierRebind(tiers.TierCase):
    """Round 2 (review item 3): a tier escalation re-picks the implementer
    (05C `rebind`), so the worker that could take the stage is the NEW tier's,
    not the bound one. WAITING and reservation both follow it."""

    def setUp(self):
        super().setUp()
        self.owner = _Owner(self.jobs.authority_uuid, "fixture.owner", "principal:owner", 0, (str(self.root),))
        self.selector = os.path.join(str(self.root), "instance.json")
        naming = mock.patch.object(worker_lock, "selector_of", lambda store: self.selector)
        naming.start()
        self.addCleanup(naming.stop)
        workers = [tiers.worker("impl-1", "implementation", 1), tiers.worker("impl-3", "implementation", 3),
                   tiers.worker("review-2", "review", 2), tiers.worker("review-4", "review", 4)]
        for one, account in zip(workers, ("claude-cheap", "claude-top", "codex-two", "codex-four")):
            one["identity"] = {"vendor": "anthropic", "family": None, "model": None, "account": account, "worker": one["worker_id"]}
        self.pool(*workers)

    def escalated(self):
        """Three rounds whose findings repeat: the next implementation attempt escalates to tier 3."""
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-1")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        self.reserved("review")
        second = self.round(2, "changes-requested", based=first["checkpoint_id"])
        self.rejected(second)
        self.reserved("implementation")
        self.reserved("review")
        self.rejected(self.round(3, "changes-requested", based=second["checkpoint_id"]))
        return self.live_stage("implementation")

    def test_an_escalated_run_waits_on_the_new_tiers_paused_account_not_on_its_bound_worker(self):
        stage = self.escalated()
        self.assertEqual(scheduler.role_assignment(self.jobs, "job-a", "implementation")["worker_id"], "impl-1")
        # The BOUND worker's account is paused: reservation re-picks tier 3 and nothing waits.
        account_pause.pause(self.jobs, self.owner, operation_id="pause-cheap", account="claude-cheap")
        self.assertIsNone(scheduler.capacity_wait(self.jobs, stage))
        account_pause.resume(self.jobs, self.owner, operation_id="resume-cheap", account="claude-cheap")
        # The NEW tier's account is paused: the Run waits on it, and reservation says the same.
        account_pause.pause(self.jobs, self.owner, operation_id="pause-top", account="claude-top")
        resume = shlex.join(["baton-v12-stack", "account", "resume", "claude-top", "--instance", self.selector, "--request-id",
                             worker_lock.request_id("account", "resume", "claude-top", "pause-top")])
        wait = scheduler.capacity_wait(self.jobs, stage)
        self.assertEqual((wait["state"], wait["reason"], wait["workers"], wait["fixes"]),
                         ("WAITING", "account claude-top is paused", ["impl-3"], [resume]))
        self.assertIsNone(scheduler.admission_impossible(self.jobs, stage))
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, stage)
        self.assertIn("account claude-top is paused", caught.exception.message)
        self.assertIn("`" + resume + "`", caught.exception.message)
        account_pause.resume(self.jobs, self.owner, operation_id="resume-top", account="claude-top")
        self.assertIsNone(scheduler.capacity_wait(self.jobs, stage))
        self.assertEqual(scheduler.reserve(self.jobs, stage)["worker_id"], "impl-3")


class CanonicalIdentities(_PauseCase):
    """Round 2 (review item 2): a credential ALIAS and a LEGACY worker (no
    provider contract, so no pool identity) cannot escape a pause: the
    canonical broker account of each worker is frozen in the journal."""

    def legacy_pool(self):
        alias = identified("impl-alias", "implementation", ["implementation"], "team-alias")
        legacy = pools.worker("impl-legacy", "implementation", "baton.impl-legacy", ["implementation"])
        self.assertNotIn("identity", legacy)
        self.activate(pool(alias, legacy))

    def test_frozen_identities_hold_an_alias_and_a_legacy_worker(self):
        self.legacy_pool()
        self.pause("pause-early", "claude-team")
        # Unfrozen, the alias and the legacy worker are invisible to the pause: the round-1 escape.
        self.assertEqual(sorted(account_pause.applying(self.jobs)), ["impl-a", "impl-b"])
        self.resume("resume-early", "claude-team")
        mapping = {"impl-alias": dict(accounts=["claude-team"], unresolved=[]),
                   "impl-legacy": dict(accounts=["claude-team"], unresolved=[]),
                   "impl-c": dict(accounts=["codex-solo"], unresolved=[])}
        frozen = account_pause.record_identities(self.jobs, mapping, source="deployment")
        self.assertEqual((frozen["source"], sorted(frozen["workers"]), frozen["at"]),
                         ("deployment", ["impl-alias", "impl-c", "impl-legacy"], fixtures.NOW))
        # Unchanged: nothing is written again.
        self.assertIsNone(account_pause.record_identities(self.jobs, mapping, source="deployment"))
        self.assertEqual(len(account_pause._records(self.jobs, account_pause.IDENTITIES_KIND)), 1)
        receipt = self.pause("pause-team", "claude-team")
        self.assertEqual(receipt["workers"], ["impl-a", "impl-alias", "impl-b", "impl-legacy"])
        self.assertEqual(sorted(account_pause.applying(self.jobs)), ["impl-a", "impl-alias", "impl-b", "impl-legacy"])
        self.assertEqual(scheduler.reserve(self.jobs, self.attempt("one"))["worker_id"], "impl-c")
        held = self.attempt("two")
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, held)
        self.assertIn("every effective worker/principal capacity is reserved", caught.exception.message)
        # Durable, and seen by a Job-scoped read too.
        self.jobs.close()
        self.jobs = self.store("jobs-2")
        self.assertEqual(sorted(account_pause.applying(read_snapshot.load(self.jobs, ["two"]))),
                         ["impl-a", "impl-alias", "impl-b", "impl-legacy"])
        # A worker recomposed onto another account is re-frozen; the newest mapping decides.
        account_pause.record_identities(self.jobs, dict(mapping, **{"impl-legacy": dict(accounts=["codex-solo"], unresolved=[])}),
                                        source="deployment")
        self.assertEqual(sorted(account_pause.applying(self.jobs)), ["impl-a", "impl-alias", "impl-b"])

    def test_an_unresolved_mapping_is_held_by_every_pause_and_is_its_own_cause_with_its_own_fix(self):
        from tests.tools import test_cli_help as cli
        fix = shlex.join(["baton-v12-stack", "account", "add", "claude-ghost", "--instance", self.selector, "--request-id",
                          worker_lock.request_id("account", "add", "claude-ghost", "unresolved-mapping", "impl-c")])
        account_pause.record_identities(self.jobs, {"impl-c": dict(accounts=[], unresolved=[dict(
            reference="claude-ghost", why="the registry has no source operator-file:claude-ghost", fix=fix)])}, source="deployment")
        # No pause is open: an unresolved mapping alone holds nothing.
        self.assertEqual(account_pause.applying(self.jobs), {})
        self.assertIsNone(scheduler.capacity_wait(self.jobs, self.attempt("free")))
        self.pause("pause-team", "claude-team")
        # FAIL CLOSED: impl-c may deliver the paused account under another name.
        self.assertEqual(sorted(account_pause.applying(self.jobs)), ["impl-a", "impl-b", "impl-c"])
        held = self.attempt("held")
        resume = self.resume_line("pause-team", "claude-team")
        wait = scheduler.capacity_wait(self.jobs, held)
        self.assertEqual((wait["state"], wait["reason"], wait["workers"]),
                         ("WAITING", "account claude-team is paused", ["impl-a", "impl-b", "impl-c"]))
        # A LIST OF CAUSES, each with its own fix; no fix is joined to another's.
        self.assertEqual([(one["kind"], one["reason"], one["fix"]) for one in wait["causes"]],
                         [("account-paused", "account claude-team is paused", resume),
                          ("account-unresolved", "worker impl-c has an unresolved credential mapping", fix)])
        self.assertIn("claude-ghost", wait["causes"][1]["detail"])
        self.assertEqual(wait["fixes"], [resume, fix])
        for command in wait["fixes"]:
            self.assertEqual(cli.invocation_problems(shlex.split(command)[1:], cli.installed_leaves()), [])
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, held)
        for said in ("`" + resume + "`", "`" + fix + "`", "worker impl-c maps credential reference claude-ghost"):
            self.assertIn(said, caught.exception.message)
        self.resume("resume-team", "claude-team")
        self.assertEqual(scheduler.reserve(self.jobs, held)["worker_id"], "impl-a")

    def test_the_resolver_names_the_broker_directory_and_never_raises_for_an_unresolved_mapping(self):
        from tests.tools import test_cli_help as cli
        from tools import account_command, account_identities
        root = Path(self.root, "fake-broker")  # never created: only the registry names it
        registry = Path(self.root, "config", account_command.REGISTRY)
        registry.parent.mkdir(mode=0o700, parents=True)
        account_command._publish_private(registry, {
            "schema": "baton.user-credential-sources/1", "broker_root": str(root),
            "sources": [dict(account_command._entry(root, "claude-team"), reference="team-alias"),
                        account_command._entry(root, "codex-solo")]})

        def worker(worker_id, *references, sources=str(registry)):
            return dict(worker_id=worker_id, deployment=dict(credential_sources=sources, credential_profile={
                "slot-" + str(at): dict(provider="operator-file", reference=reference) for at, reference in enumerate(references)}))

        damaged = Path(self.root, "damaged.json")
        damaged.write_text("not a registry")
        workers = [
            worker("aliased", "team-alias"), worker("both", "team-alias", "codex-solo"), worker("ghost", "claude-ghost"),
            worker("odd", "not an account name"), worker("unregistered", "codex-solo", sources=None),
            worker("damaged", "codex-solo", sources=str(damaged)), worker("publication")]
        # The instance's pool workers name this one registry (round 3: only then is `account add` a proven remedy).
        Path(self.root, "deployment.json").write_text(json.dumps(dict(workers=[workers[0]])))
        Path(self.selector).write_text(json.dumps(dict(deployment=str(Path(self.root, "deployment.json")))))
        found = account_identities.of_workers(workers, selector=self.selector)
        self.assertEqual(found["aliased"], dict(accounts=["claude-team"], unresolved=[]))
        self.assertEqual(found["both"], dict(accounts=["claude-team", "codex-solo"], unresolved=[]))
        self.assertEqual(found["publication"], dict(accounts=[], unresolved=[]))
        ghost, = found["ghost"]["unresolved"]
        self.assertEqual((found["ghost"]["accounts"], ghost["reference"]), ([], "claude-ghost"))
        self.assertIn("has no source operator-file:claude-ghost", ghost["why"])
        words = shlex.split(ghost["fix"])
        self.assertEqual(words[:6], ["baton-v12-stack", "account", "add", "claude-ghost", "--instance", self.selector])
        self.assertEqual(cli.invocation_problems(words[1:], cli.installed_leaves()), [])
        self.assertIsNone(ghost["advice"])
        # No supported command registers a reference that is not an account name: said plainly, never invented.
        self.assertEqual([(one["reference"], one["fix"]) for one in found["odd"]["unresolved"]], [("not an account name", None)])
        self.assertIn("no supported command registers that", found["odd"]["unresolved"][0]["advice"])
        self.assertIn("names no credential registry", found["unregistered"]["unresolved"][0]["why"])
        self.assertIn("could not be read", found["damaged"]["unresolved"][0]["why"])
        for one in ("odd", "unregistered", "damaged"):
            entry, = found[one]["unresolved"]
            self.assertIsNone(entry["fix"])
            # What to do instead is a command the installed parser takes.
            removal = shlex.split(entry["advice"][entry["advice"].index("remove the worker with `") + 24:].split("`")[0])
            self.assertEqual(removal[:6], ["baton-v12-stack", "pool", "remove-worker", one, "--instance", self.selector])
            self.assertEqual(cli.invocation_problems(removal[1:], cli.installed_leaves()), [])


class UnpooledAdmission(_PauseCase):
    """Round 2 (review item 1): the one journalled gate of an execution that
    takes no pool reservation."""

    def admit(self, attempt_id, **changed):
        operands = dict(attempt_id=attempt_id, role="derived-result judgment", worker_id="judge-a", accounts=["claude-team"],
                        selector=self.selector)
        return account_pause.admit_unpooled(self.jobs, **dict(operands, **changed))

    def admissions(self):
        return [one["attempt_id"] for one in account_pause._records(self.jobs, account_pause.ADMISSION_KIND)]

    def test_a_pause_admits_no_fresh_execution_and_leaves_an_admitted_one_alone(self):
        running = self.admit("attempt-running")
        self.assertEqual((running["attempt_id"], running["worker_id"], running["accounts"], running["at"]),
                         ("attempt-running", "judge-a", ["claude-team"], fixtures.NOW))
        self.pause("pause-team", "claude-team", reason="conserve")
        # Fresh: refused as a WAIT naming the pause and the exact resume; nothing is journalled.
        with self.assertRaises(ContractRefusal) as caught:
            self.admit("attempt-fresh")
        self.assertFalse(caught.exception.durable)
        for said in ("derived-result judgment execution", "on worker judge-a is waiting, not refused for good",
                     "account claude-team is paused (by fixture.owner at " + fixtures.NOW + ": conserve)",
                     "`" + self.resume_line("pause-team", "claude-team") + "`"):
            self.assertIn(said, caught.exception.message)
        self.assertEqual(self.admissions(), ["attempt-running"])
        # Already admitted before the pause: its admission replays, also after a restart.
        self.jobs.close()
        self.jobs = self.store("jobs-2")
        self.assertEqual(self.admit("attempt-running"), running)
        # Another account's execution is not this pause's business.
        self.assertEqual(self.admit("attempt-other", accounts=["codex-solo"])["accounts"], ["codex-solo"])
        # Unresolved: held by every pause, with the mapping's own fix.
        with self.assertRaises(ContractRefusal) as caught:
            self.admit("attempt-unknown", accounts=[], unresolved=[dict(reference="claude-ghost", why="no source", fix=None)])
        self.assertIn("account claude-team is paused", caught.exception.message)
        self.assertIn("no supported command resolves it", caught.exception.message)
        self.resume("resume-team", "claude-team")
        self.assertEqual(self.admit("attempt-fresh")["attempt_id"], "attempt-fresh")
        self.assertEqual(self.admissions(), ["attempt-running", "attempt-other", "attempt-fresh"])

    def test_the_gate_resolves_its_selector_outside_the_transaction(self):
        from tools import account_identities
        self.naming.stop()
        seen = []

        def selector_of(store):
            seen.append(store._connection.in_transaction)
            return self.selector

        self.pause("pause-team", "claude-team")
        resolved = lambda deployment, **given: dict(accounts=["claude-team"], unresolved=[])
        with mock.patch.object(worker_lock, "selector_of", selector_of), \
                mock.patch.object(account_identities, "of_deployment", resolved):
            gate = account_identities.gate(self.jobs, {}, worker_id="judge-a", role="recovery analysis")
            with self.assertRaises(ContractRefusal) as caught:
                gate("attempt-gated")
        self.assertIn("recovery analysis execution", caught.exception.message)
        self.assertIn("`" + self.resume_line("pause-team", "claude-team") + "`", caught.exception.message)
        self.assertEqual(seen, [False])


class ReplayBindsIdentity(_PauseCase):
    """Round 3 (rule U2): a replayed admission or delivery is bound to the
    role, the ACTUAL worker id and the canonical accounts the attempt was
    admitted with; a changed mapping is refused before anything is delivered."""

    def admit(self, attempt_id, **changed):
        operands = dict(attempt_id=attempt_id, role="derived-result judgment", worker_id="judge-a", accounts=["claude-team"],
                        selector=self.selector)
        return account_pause.admit_unpooled(self.jobs, **dict(operands, **changed))

    def test_a_replay_under_another_role_worker_or_account_mapping_is_refused_before_delivery(self):
        admitted = self.admit("attempt-1")
        self.assertEqual((admitted["role"], admitted["worker_id"], admitted["accounts"], admitted["unresolved"]),
                         ("derived-result judgment", "judge-a", ["claude-team"], []))
        # The same identity replays, also under a later pause and after a restart: an admitted attempt finishes.
        self.pause("pause-team", "claude-team")
        self.jobs.close()
        self.jobs = self.store("jobs-2")
        self.assertEqual(self.admit("attempt-1"), admitted)
        ghost = dict(reference="claude-ghost", why="no source", fix=None, advice="correct the deployment")
        for label, changed, now in (
                ("worker", dict(worker_id="judge-b"), "derived-result judgment on worker judge-b delivering broker account claude-team"),
                ("role", dict(role="recovery analysis"), "recovery analysis on worker judge-a delivering broker account claude-team"),
                ("account", dict(accounts=["codex-solo"]), "derived-result judgment on worker judge-a delivering broker account codex-solo"),
                ("accounts", dict(accounts=["codex-solo", "claude-team"]),
                 "derived-result judgment on worker judge-a delivering broker accounts claude-team, codex-solo"),
                ("none", dict(accounts=[]), "derived-result judgment on worker judge-a delivering no broker account"),
                ("unresolved", dict(accounts=[], unresolved=[ghost]),
                 "derived-result judgment on worker judge-a delivering an unresolved credential mapping (reference claude-ghost)")):
            with self.subTest(changed=label):
                with self.assertRaises(ContractRefusal) as caught:
                    self.admit("attempt-1", **changed)
                self.assertFalse(caught.exception.durable)
                self.assertIn("is refused before delivery: it was admitted at " + fixtures.NOW + " as derived-result judgment on "
                              "worker judge-a delivering broker account claude-team, and this delivery is " + now + ".",
                              caught.exception.message)
                # U4: no command re-admits it, said plainly, with what to do.
                self.assertIn("no supported command re-admits it under another: restore worker judge-a's credential mapping to "
                              "broker account claude-team and this attempt continues", caught.exception.message)
        # Nothing was rewritten, nothing new was admitted, and the admitted identity still replays.
        self.assertEqual(account_pause._records(self.jobs, account_pause.ADMISSION_KIND), [admitted])
        self.assertEqual(self.admit("attempt-1"), admitted)

    def test_the_gate_resolves_the_workers_accounts_at_every_admission_and_delivery(self):
        """The production gate (`account_identities.gate`) over a real registry
        document. The broker root is never created: only the registry names it."""
        from tools import account_command, account_identities
        root = Path(self.root, "fake-broker")
        registry = Path(self.root, "config", account_command.REGISTRY)
        registry.parent.mkdir(mode=0o700, parents=True)

        def alias_of(account):
            account_command._publish_private(registry, {
                "schema": "baton.user-credential-sources/1", "broker_root": str(root),
                "sources": [dict(account_command._entry(root, account), reference="judge-alias")]})

        alias_of("claude-team")
        deployment = dict(credential_sources=str(registry),
                          credential_profile={"claude": dict(provider="operator-file", reference="judge-alias")})
        gate = account_identities.gate(self.jobs, deployment, worker_id="judge-a", role="derived-result judgment")
        admitted = gate("attempt-1", job_id="held")
        self.assertEqual((admitted["role"], admitted["worker_id"], admitted["accounts"]),
                         ("derived-result judgment", "judge-a", ["claude-team"]))
        self.assertEqual(gate("attempt-1", job_id="held"), admitted)  # its delivery, under the admitted identity
        # After the admission the alias is pointed at another broker account. The worker id and the reference are
        # unchanged; the CANONICAL account is not, and the delivery is refused before it happens.
        alias_of("codex-solo")
        with self.assertRaises(ContractRefusal) as caught:
            gate("attempt-1", job_id="held")
        self.assertIn("is refused before delivery: it was admitted at " + fixtures.NOW + " as derived-result judgment on worker "
                      "judge-a delivering broker account claude-team, and this delivery is derived-result judgment on worker "
                      "judge-a delivering broker account codex-solo.", caught.exception.message)
        # A fresh attempt is judged on the mapping as it is NOW.
        self.pause("pause-solo", "codex-solo")
        with self.assertRaises(ContractRefusal) as caught:
            gate("attempt-2", job_id="held")
        self.assertIn("account codex-solo is paused", caught.exception.message)
        alias_of("claude-team")
        self.assertEqual(gate("attempt-2", job_id="held")["accounts"], ["claude-team"])
        self.assertEqual(gate("attempt-1", job_id="held"), admitted)


    def test_a_selection_that_bound_an_unresolved_mapping_is_decided_once_when_it_resolves(self):
        """Round 4 (rule U2'). An unresolved mapping resolves to no account
        and delivers nothing, so the selection journalled with one is the only
        one that may be decided again: once, against the pauses open then.
        After that the canonical selection is final."""
        ghost = dict(reference="claude-ghost", why="no source", fix=None, advice="correct the deployment")
        first = self.admit("attempt-1", accounts=[], unresolved=[ghost], job_id="held")
        self.assertEqual((first["accounts"], first["unresolved"]), ([], ["claude-ghost"]))
        self.pause("pause-team", "claude-team")
        # The reference now resolves, to a PAUSED account: a WAIT with its resume, not a mapping refusal.
        with self.assertRaises(account_pause.Held) as caught:
            self.admit("attempt-1", job_id="held")
        self.assertIn("is waiting, not refused for good", caught.exception.message)
        held, = account_pause.held_attempts(self.jobs)
        self.assertEqual([(one["kind"], one["fix"]) for one in held["wait"]["causes"]],
                         [("account-paused", self.resume_line("pause-team", "claude-team"))])
        self.assertEqual(account_pause.admission_of(self.jobs, "attempt-1"), first)
        self.resume("resume-team", "claude-team")
        decided = self.admit("attempt-1", job_id="held")
        self.assertEqual((decided["operation_id"], decided["accounts"], decided["unresolved"]),
                         ("account-pause-admission:attempt-1:resolved", ["claude-team"], []))
        self.assertEqual(account_pause.admission_of(self.jobs, "attempt-1"), decided)
        self.assertEqual(account_pause.held_attempts(self.jobs), [])
        # Decided: it replays under a later pause, and another account is a mapping refusal like any other.
        self.pause("pause-again", "claude-team")
        self.assertEqual(self.admit("attempt-1", job_id="held"), decided)
        with self.assertRaises(account_pause.Held) as caught:
            self.admit("attempt-1", accounts=["codex-solo"], job_id="held")
        self.assertIn("is refused before delivery: it was admitted at " + fixtures.NOW + " as derived-result judgment on worker "
                      "judge-a delivering broker account claude-team", caught.exception.message)
        self.assertEqual(len(account_pause._records(self.jobs, account_pause.ADMISSION_KIND)), 2)


class ProvenPerDelivery(_PauseCase):
    """Round 4 (rule U2'): one selection, proven per delivery. The canonical
    account selection is decided once and journalled; EVERY delivery asks the
    gate with the mapping as the registry resolves it then, and materializes
    only the journalled accounts. A launch intent proves nothing.

    Over a real registry document and the production resolver, gate and
    provider wrapper. The broker root is never created: only the registry
    names it, so no credential exists to be read."""

    def setUp(self):
        super().setUp()
        from tools import account_command
        self.broker = Path(self.root, "fake-broker")
        self.registry = Path(self.root, "config", account_command.REGISTRY)
        self.registry.parent.mkdir(mode=0o700, parents=True)
        self.deployment = dict(credential_sources=str(self.registry),
                               credential_profile={"claude": dict(provider="operator-file", reference="team-alias")})
        self.alias_of("claude-team")
        self.delivered = []

    def alias_of(self, account):
        """Point the worker's one credential reference at a broker account, by hand: no Baton act records it."""
        from tools import account_command
        account_command._publish_private(self.registry, {
            "schema": "baton.user-credential-sources/1", "broker_root": str(self.broker),
            "sources": [dict(account_command._entry(self.broker, account), reference="team-alias")]})

    def plain_of(self, content="plain-fixture-bearer"):
        """Point the same reference at a PLAIN (unbrokered) source file, by hand. A fixture value, not a credential."""
        from tools import account_command
        source = Path(self.root, "config", "plain-source")
        source.write_text(content)
        source.chmod(0o600)
        account_command._publish_private(self.registry, {
            "schema": "baton.user-credential-sources/1",
            "sources": [dict(path=str(source), provider="operator-file", reference="team-alias")]})
        return source

    def reader(self):
        from tools import user_credentials
        return user_credentials.UserCredentialSources(str(self.registry), max_bearer=4096, refresher=object())

    def composed(self, inner=None):
        """What a serving deployment does when it composes: freeze each worker's canonical accounts and make
        its credential provider proven per delivery."""
        from tools import account_identities
        account_identities.freeze(self.jobs, dict(workers=[dict(worker_id="impl-a", deployment=self.deployment)]), source="deployment")
        inner = inner or (lambda provider, reference: self.delivered.append((provider, reference)) or "bearer")
        return account_identities.delivery(inner, self.jobs, self.deployment, worker_id="impl-a", role="pool worker", pooled=True)

    def reserved(self, name="one"):
        stage = self.attempt(name)
        self.assertEqual(scheduler.reserve(self.jobs, stage)["worker_id"], "impl-a")
        return stage

    def shown(self, job_id="one", **scope):
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW, **scope)
        job = next(one for one in doc["jobs"] if one["job_id"] == job_id)
        return doc, job, job["stages"][0]

    def both_exits(self, exits, *said, attempt, cause=None, run="one", job="work:one"):
        """Round 7 (R2): a credential hold is never a dead end. Round 8 (P2, P3): `exits` is the journalled
        STRUCTURED list: the restore exit(s), then the two COMPLETE installed commands that cancel the held Run
        (naming that very Run, `--run`) and re-run its Job. Each command is its own member; no prose holds one.
        Both name this instance (quoted), and every refusal message in `said` states them. `cause`, the status
        cause of the hold, publishes the same list, and its `detail` is prose only."""
        from tests.tools import test_cli_help as cli
        self.assertEqual(type(exits), list)
        self.assertEqual(([one["label"] for one in exits][-2:], {one["label"] for one in exits[:-2]}), (["cancel", "re-run"], {"restore"}))
        for one in exits:
            self.assertEqual(sorted(one), ["command", "label", "text"])
            self.assertFalse([mark for mark in ("`", "baton-v12-stack", "--instance") if mark in one["text"]], one["text"])
        leave = dict(cancel=exits[-2]["command"], replace=exits[-1]["command"])
        cancel, replace = shlex.split(leave["cancel"]), shlex.split(leave["replace"])
        for words in (cancel, replace):
            self.assertEqual(cli.invocation_problems(words[1:], cli.installed_leaves()), [])
            self.assertEqual((words[0], words[words.index("--instance") + 1]), ("baton-v12-stack", self.selector))
            self.assertTrue(words[words.index("--reason") + 1].strip())
            self.assertFalse([word for word in words if "<" in word])  # complete: no placeholder left to fill in
        # P3: the cancel names the Run it was printed for, so pasting it later cannot reach a successor Run.
        self.assertEqual((cancel[1:6], replace[1:4]), (["job", "cancel", job, "--run", run], ["job", "replace-run", job]))
        self.assertEqual(replace[replace.index("--expect-run") + 1], run)
        self.assertEqual(len(replace[replace.index("--request-id") + 1]), 36)
        for one in said:
            self.assertIn("; or cancel this Run with `" + leave["cancel"] + "` and, once it has ended, re-run the Job with `"
                          + leave["replace"] + "`", one)
        if cause is not None:
            self.assertEqual(cause["exits"], exits)
            self.assertFalse([mark for mark in ("`", "baton-v12-stack", "--instance") if mark in cause["detail"]], cause["detail"])
            self.assertTrue(cause["detail"].endswith("; or cancel this Run and re-run the Job (never a dead end): each exit is "
                                                     "printed for this cause"), cause["detail"])

    def exit_facts(self, exits):
        """The facts a reader prints for `exits`: each exit's prose, then its command VERBATIM on its own line."""
        from tools import job_observation
        return [fact for one in exits for fact in (["Exit (" + one["label"] + "): " + one["text"]]
                                                   + ([job_observation.COMMAND_FACT + one["command"]] if one["command"] else []))]

    def test_an_alias_pointed_at_a_paused_account_after_the_reservation_delivers_nothing(self):
        """The reviewer's case. Reserved while the alias named claude-team;
        codex-solo is paused; the alias is then pointed at codex-solo. Both
        frozen snapshots still say claude-team. The delivery is refused where
        it would happen, the Run shows why with the expected and the actual
        identity, and restoring the alias clears it and delivers."""
        from tools import job_observation
        provider = self.composed()
        self.pause("pause-solo", "codex-solo", reason="weekly limit")
        stage = self.reserved()
        attempt = stage["attempt_id"]
        self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "bearer")
        self.assertEqual(self.delivered, [("operator-file", "team-alias")])
        # A pooled selection is its reservation's (role, worker, accounts, instant). Round 6: the first pass that
        # validates it journals it ONCE, with the binding of that read: each pair to its exact target.
        decided, = account_pause._records(self.jobs, account_pause.ADMISSION_KIND)
        self.assertEqual((decided["attempt_id"], decided["pooled"], decided["role"], decided["worker_id"], decided["accounts"],
                          decided["unresolved"], decided["at"], decided["bound"]),
                         (attempt, True, "implementation stage", "impl-a", ["claude-team"], [], fixtures.NOW,
                          [["operator-file", "team-alias", ["broker", "claude-team"]]]))
        self.assertEqual(account_pause._records(self.jobs, account_pause.WAIT_KIND), [])
        self.assertEqual(account_pause.admission_of(self.jobs, attempt), decided)
        self.alias_of("codex-solo")
        self.assertEqual(account_pause.identities(self.jobs)["impl-a"]["accounts"], ["claude-team"])
        self.assertNotIn("impl-a", account_pause.applying(self.jobs))  # no journal snapshot can see the alias move
        for _ in range(3):  # asked on every sweep; said once
            with self.assertRaises(account_pause.Held) as caught:
                provider.for_attempt(attempt)
        self.assertFalse(caught.exception.durable)
        self.assertIn("is refused before delivery: it was admitted at " + fixtures.NOW + " as implementation stage on worker impl-a "
                      "delivering broker account claude-team, and this delivery is pool worker on worker impl-a delivering broker "
                      "account codex-solo.", caught.exception.message)
        self.assertEqual(len(self.delivered), 1)
        # U4': THE DIAGNOSTIC IS DURABLE AND TRUSTED: expected and actual identity, proven non-delivery, the remedy.
        record, = account_pause._records(self.jobs, account_pause.WAIT_KIND)
        self.assertEqual((record["cause"], record["job_id"], record["stage_id"], record["worker_id"], record["accounts"],
                          record["delivered"], record["proof"], record["fix"]),
                         ("identity", "one", stage["stage_id"], "impl-a", ["codex-solo"], False, "refused before the runtime start", None))
        self.assertEqual(record["expected"], dict(role="implementation stage", worker_id="impl-a", accounts=["claude-team"],
                                                  unresolved=[], at=fixtures.NOW))
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        held, = account_pause.held_attempts(self.jobs)
        wait = held["wait"]
        reason = "worker impl-a's account mapping changed"
        cause, = wait["causes"]
        self.assertEqual((wait["state"], wait["reason"], wait["fixes"], wait["attempt"]["attempt_id"]), ("WAITING", reason, [], attempt))
        self.assertEqual((cause["kind"], cause["fix"], cause["expected"], cause["actual"]),
                         ("account-changed", None, dict(worker_id="impl-a", accounts=["claude-team"], unresolved=[]),
                          dict(worker_id="impl-a", accounts=["codex-solo"], unresolved=[])))
        self.both_exits(record.get("exits") or [], caught.exception.message, cause=cause, attempt=attempt)  # rounds 7 (R2), 8 (P2)
        self.assertEqual(cause["detail"], "pool worker on worker impl-a: admitted at " + fixtures.NOW + " on worker impl-a delivering "
                         "broker account claude-team, and worker impl-a now delivers broker account codex-solo; nothing was delivered "
                         "(refused before the runtime start); no supported command points a credential reference at another broker "
                         "account: make worker impl-a deliver broker account claude-team again (its registry is " + str(self.registry)
                         + ") and this attempt continues; or cancel this Run and re-run the Job (never a dead end): each exit is "
                         "printed for this cause")
        self.assertEqual([(one["label"], one["command"]) for one in record["exits"][:-2]], [("restore", None)])
        # Status and every reader show it on the Run's own phase, in a whole-store read and in a Job-scoped one.
        doc, job, phase = self.shown()
        self.assertEqual(phase["capacity_wait"], wait)
        self.assertEqual(self.shown(job_ids=["one"])[2]["capacity_wait"], wait)
        view = job_observation.job_view(doc, job)
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", reason))
        facts = view["phases"][0]["facts"]
        said = facts.index("WAITING: " + cause["detail"])
        # Round 8 (P2): every exit is printed after the cause: its prose, then its command verbatim on its own line.
        printed = self.exit_facts(record["exits"])
        self.assertEqual((len(printed), facts[said + 1:said + 1 + len(printed)]), (5, printed))
        self.assertEqual([job_observation.split_command_fact(one)[1] for one in printed if job_observation.is_command_fact(one)],
                         [record["exits"][-2]["command"], record["exits"][-1]["command"]])
        # RESTORED: the next ask clears the diagnostic BEFORE it delivers, and the attempt continues.
        self.alias_of("claude-team")
        self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "bearer")
        self.assertEqual(len(self.delivered), 2)
        self.assertEqual([one.get("cause") for one in account_pause._records(self.jobs, account_pause.WAIT_KIND)], ["identity", "cleared"])
        self.assertFalse(account_pause.undelivered(self.jobs, attempt))
        self.assertEqual(account_pause.held_attempts(self.jobs), [])
        self.assertIsNone(self.shown()[2].get("capacity_wait"))
        self.assertNotEqual(job_observation.job_view(*self.shown()[:2])["headline_reason"], reason)
        # It recurs: said again, as a new record, and cleared again.
        self.alias_of("codex-solo")
        with self.assertRaises(account_pause.Held):
            provider.for_attempt(attempt)
        self.assertEqual(len(account_pause.held_attempts(self.jobs)), 1)
        self.alias_of("claude-team")
        provider.for_attempt(attempt)
        self.assertEqual([one.get("cause") for one in account_pause._records(self.jobs, account_pause.WAIT_KIND)],
                         ["identity", "cleared", "identity", "cleared"])

    def test_the_registry_reader_holds_the_source_it_reads_to_the_journalled_accounts(self):
        """The same read validates and materializes. The production registry
        reader is handed the journalled selection and refuses a brokered
        source outside it, so an alias moved between the gate and the read
        delivers nothing either. Round 5 (A4): that last-moment refusal is
        JOURNALLED where it happens, with the expected and the actual identity,
        the remedy and the proof, it is WAITING in `job status`, and the next
        pass that succeeds clears it. Nothing here reads a credential: the
        fake broker root does not exist, and the read that would open it is
        shown to be reached only for the journalled account."""
        from tools import user_credentials, work_show
        provider = self.composed(self.reader())
        stage = self.reserved()
        attempt = stage["attempt_id"]
        bound = provider.for_attempt(attempt)
        self.assertEqual(account_pause._records(self.jobs, account_pause.WAIT_KIND), [])
        self.alias_of("codex-solo")  # moved after the gate answered
        for resolve in (bound, bound.resolve_file):
            with self.assertRaises(account_pause.Held) as caught:
                resolve("operator-file", "team-alias")
            self.assertFalse(caught.exception.durable)
            self.assertIn("to a broker account other than the broker account this attempt was admitted with; nothing is delivered "
                          "from it; this hold is journalled and clears by itself when the mapping is restored", caught.exception.message)
        self.assertNotIn("codex-solo", caught.exception.message)  # the reader's refusals stay opaque
        # A4: JOURNALLED AT THE REFUSAL, once however many reads asked: expected, actual, remedy, proof.
        record, = account_pause._records(self.jobs, account_pause.WAIT_KIND)
        remedy = ("no supported command points a credential reference at another broker account: make worker impl-a deliver "
                  "broker account claude-team again (its registry is " + str(self.registry) + ") and this attempt continues")
        self.assertEqual((record["cause"], record["attempt_id"], record["job_id"], record["stage_id"], record["role"], record["worker_id"],
                          record["delivered"], record["proof"], record["fix"], record["advice"]),
                         ("identity", attempt, "one", stage["stage_id"], "pool worker", "impl-a", False,
                          "refused at materialization, before any byte was delivered", None, remedy))
        self.assertEqual(record["expected"], dict(role="implementation stage", worker_id="impl-a", accounts=["claude-team"],
                                                  unresolved=[], at=fixtures.NOW))
        from tools import credential_broker
        self.assertEqual((sorted(record["actual"]), record["actual"]["account"], record["accounts"]),
                         (["account", "format"], "codex-solo", ["codex-solo"]))
        self.assertIn(record["actual"]["format"], credential_broker.BROKER_FORMATS)
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        # VISIBLE IN `job status`: WAITING on the Run, with that remedy.
        waiting, = work_show._waiting(self.jobs, "one")
        self.assertEqual((waiting["run"], waiting["state"], waiting["reason"], waiting["fixes"], waiting["attempt"]["attempt_id"]),
                         ("one", "WAITING", "worker impl-a's account mapping changed", [], attempt))
        cause, = waiting["causes"]
        self.assertEqual((cause["kind"], cause["expected"]["accounts"], cause["actual"]["accounts"]),
                         ("account-changed", ["claude-team"], ["codex-solo"]))
        # Round 7 (R2): THE MATERIALIZATION HOLD STATES BOTH EXITS, in the hold itself and in status: restore the
        # admitted target (no command does that here, said plainly), or cancel the Run and re-run the Job.
        self.both_exits(record.get("exits") or [], caught.exception.message, cause=cause, attempt=attempt)
        self.assertIn("; this hold is journalled and clears by itself when the mapping is restored: " + remedy + "; or cancel this Run "
                      "with `", caught.exception.message)
        self.assertTrue(cause["detail"].endswith("nothing was delivered (refused at materialization, before any byte was "
                                                 "delivered); " + remedy + "; or cancel this Run and re-run the Job (never a dead "
                                                 "end): each exit is printed for this cause"), cause["detail"])
        # The next ask is the gate's, which refuses too (its own proof) and delivers nothing.
        with self.assertRaises(account_pause.Held):
            provider.for_attempt(attempt)
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        # RESTORED: the next pass journals the clearance before it returns, and the attempt continues: the bound
        # read passes the hold and goes on to the source itself, which this fixture does not have.
        self.alias_of("claude-team")
        again = provider.for_attempt(attempt)
        self.assertEqual([one.get("cause") for one in account_pause._records(self.jobs, account_pause.WAIT_KIND)][-1], "cleared")
        self.assertEqual((account_pause.undelivered(self.jobs, attempt), work_show._waiting(self.jobs, "one")), (False, []))
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            again("operator-file", "team-alias")
        self.assertNotIsInstance(caught.exception, user_credentials.SelectionChanged)
        self.assertFalse(self.broker.exists())

    def test_a_hold_that_cannot_be_journalled_is_still_a_hold_and_says_so(self):
        """Round 5 (A4): the hold is what keeps the credential undelivered; its
        journal row is the diagnostic. A store that cannot take the row does
        not turn the hold into a delivery or an ending."""
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)
        self.alias_of("codex-solo")
        with mock.patch.object(account_pause, "_journal_wait", side_effect=ContractRefusal("refused", "precondition", "the store is read-only")), \
                self.assertRaises(account_pause.Held) as caught:
            bound("operator-file", "team-alias")
        self.assertIn("nothing is delivered from it; this hold could NOT be journalled (the store is read-only), so status does not "
                      "show it: nothing is delivered and the next pass asks again", caught.exception.message)
        self.assertEqual(account_pause._records(self.jobs, account_pause.WAIT_KIND), [])

    def test_each_reference_is_bound_to_its_admitted_selection_brokered_or_plain(self):
        """Round 5 (A1). Round 4 held a read to the journalled accounts only
        when the entry it chose was brokered, so an alias switched to a PLAIN
        source after the gate delivered unchecked bytes. The selection is now
        held per reference: broker A -> plain, plain -> broker B and
        broker A -> broker B are each a hold, journalled with what the
        reference resolves to now, and nothing is materialized. A reference
        admitted as plain and still plain is delivered as before."""
        from tools import user_credentials

        def held(bound, expected, actual):
            for resolve in (bound, bound.resolve_file):
                with self.assertRaises(account_pause.Held):
                    resolve("operator-file", "team-alias")
            record = account_pause._records(self.jobs, account_pause.WAIT_KIND)[-1]
            self.assertEqual((record["cause"], record["delivered"], record["proof"], record["expected"]["accounts"]),
                             ("identity", False, "refused at materialization, before any byte was delivered", expected))
            self.assertEqual({key: record["actual"][key] for key in actual}, actual)

        with self.subTest("broker A -> plain source"):
            provider = self.composed(self.reader())
            attempt = self.reserved("one")["attempt_id"]
            bound = provider.for_attempt(attempt)
            source = self.plain_of()  # switched after the gate answered
            held(bound, ["claude-team"], dict(format="plain", path=str(source)))
            self.assertTrue(account_pause.undelivered(self.jobs, attempt))
            self.alias_of("claude-team")
            provider.for_attempt(attempt)
            self.assertFalse(account_pause.undelivered(self.jobs, attempt))
        with self.subTest("broker A -> broker B"):
            bound = provider.for_attempt(attempt)
            self.alias_of("codex-solo")
            held(bound, ["claude-team"], dict(account="codex-solo"))
            self.alias_of("claude-team")
        self.assertFalse(self.broker.exists())  # no brokered source was ever opened

    def test_a_reference_admitted_as_plain_is_delivered_and_is_held_when_it_turns_brokered(self):
        """Round 5 (A1), the other direction: plain -> broker B. The selection
        holds the reference as no broker account, so a brokered entry under it
        is refused whichever account it is; and a reference admitted as plain
        and still plain is delivered exactly as without the proof."""
        self.plain_of()
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)
        self.assertEqual((bound("operator-file", "team-alias"), bound.resolve_file("operator-file", "team-alias")),
                         ("plain-fixture-bearer", b"plain-fixture-bearer"))
        self.assertEqual(account_pause._records(self.jobs, account_pause.WAIT_KIND), [])
        self.alias_of("codex-solo")  # switched after the gate answered
        for resolve in (bound, bound.resolve_file):
            with self.assertRaises(account_pause.Held) as caught:
                resolve("operator-file", "team-alias")
        self.assertIn("to a broker account other than the plain source this attempt was admitted with; nothing is delivered from it",
                      caught.exception.message)
        record, = account_pause._records(self.jobs, account_pause.WAIT_KIND)
        self.assertEqual((record["cause"], record["delivered"], record["proof"], record["expected"]["accounts"], record["actual"]["account"]),
                         ("identity", False, "refused at materialization, before any byte was delivered", [], "codex-solo"))
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        # Restored to the plain source: cleared by the next pass, and delivered again.
        self.plain_of()
        self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "plain-fixture-bearer")
        self.assertFalse(account_pause.undelivered(self.jobs, attempt))
        self.assertFalse(self.broker.exists())

    def test_a_removed_reference_is_a_hold_and_one_the_selection_holds_as_unresolved_is_the_readers_refusal(self):
        """Round 5 (A3), both sides of the rule.

        A reference that was ALREADY unresolved when the attempt was admitted,
        and still is, did not change: the gate passes it on every tick, so
        holding it at the read would journal a hold and a clearance on every
        tick for ever. It stays the reader's own refusal, exactly as without
        the proof, and nothing is journalled.

        A reference the selection holds as a broker account and that the
        registry no longer names HAS changed: round 4 let the same reader
        refusal end the attempt; it is a journalled hold."""
        from tools import account_command, user_credentials
        kept = Path(self.root, "config", "kept-source")
        kept.write_text("kept-fixture-bearer")
        kept.chmod(0o600)

        def removed():
            account_command._publish_private(self.registry, {
                "schema": "baton.user-credential-sources/1",
                "sources": [dict(path=str(kept), provider="operator-file", reference="another-alias")]})

        removed()
        provider = self.composed(self.reader())
        self.assertEqual([one["reference"] for one in account_pause.identities(self.jobs)["impl-a"]["unresolved"]], ["team-alias"])
        attempt = self.reserved()["attempt_id"]
        for _ in range(3):
            bound = provider.for_attempt(attempt)  # the gate passes: the mapping is what the selection holds
            with self.assertRaises(user_credentials.SourceRefusal) as caught:
                bound("operator-file", "team-alias")
            self.assertNotIsInstance(caught.exception, (user_credentials.SelectionChanged, account_pause.Held))
            self.assertIn("the credential source registry names no source for ", str(caught.exception))
        self.assertEqual(account_pause._records(self.jobs, account_pause.WAIT_KIND), [])
        self.assertFalse(account_pause.undelivered(self.jobs, attempt))
        # IT RESOLVES: the selection is decided once more (round 4) and now holds broker account claude-team.
        self.alias_of("claude-team")
        bound = provider.for_attempt(attempt)
        self.assertEqual(account_pause.admission_of(self.jobs, attempt)["accounts"], ["claude-team"])
        removed()  # and the reference is removed again, after the gate answered
        for resolve in (bound, bound.resolve_file):
            with self.assertRaises(account_pause.Held) as caught:
                resolve("operator-file", "team-alias")
        self.assertFalse(caught.exception.durable)
        record, = account_pause._records(self.jobs, account_pause.WAIT_KIND)
        self.assertEqual((record["cause"], record["actual"], record["delivered"], record["proof"], record["expected"]["accounts"],
                          [one["reference"] for one in record["unresolved"]]),
                         ("identity", None, False, "refused at materialization, before any byte was delivered", ["claude-team"],
                          ["team-alias"]))
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        self.alias_of("claude-team")
        provider.for_attempt(attempt)
        self.assertFalse(account_pause.undelivered(self.jobs, attempt))

    # -- Round 6 (owner rule, 2026-12-16): each (provider, reference) pair bound to its exact validated target --

    def selecting(self, **slots):
        """The worker selects these `slot=(provider, reference)` pairs (its trusted profile)."""
        self.deployment = dict(credential_sources=str(self.registry), credential_profile={
            slot: dict(provider=provider, reference=reference) for slot, (provider, reference) in slots.items()})

    def source(self, name, content):
        """A PLAIN fixture source file inside this test's root. A fixture value, never a credential."""
        place = Path(self.root, "config", name)
        place.write_text(content)
        place.chmod(0o600)
        return place

    def registering(self, *entries):
        """Write the registry by hand: `(provider, reference, broker account | plain source Path)` each."""
        from tools import account_command
        account_command._publish_private(self.registry, {
            "schema": "baton.user-credential-sources/1", "broker_root": str(self.broker),
            "sources": [dict(account_command._entry(self.broker, target), provider=provider, reference=reference)
                        if type(target) is str else dict(path=str(target), provider=provider, reference=reference)
                        for provider, reference, target in entries]})

    def waits(self):
        return account_pause._records(self.jobs, account_pause.WAIT_KIND)

    def held_at_the_read(self, bound, provider, reference, actual):
        """Both reads of the pair are held, journalled once as a hold at materialization with what it resolves to now."""
        before = len(self.waits())
        for resolve in (bound, bound.resolve_file):
            with self.assertRaises(account_pause.Held) as caught:
                resolve(provider, reference)
            self.assertFalse(caught.exception.durable)
        record = self.waits()[-1]
        self.assertEqual(len(self.waits()), before + 1)
        self.assertEqual((record["cause"], record["delivered"], record["proof"]),
                         ("identity", False, "refused at materialization, before any byte was delivered"))
        if actual is None:
            self.assertIsNone(record["actual"])
        else:
            self.assertEqual({key: record["actual"][key] for key in actual}, actual)
        return record, caught.exception

    def held_at_the_gate(self, provider, attempt, *said):
        """Every later pass is refused by the gate itself: said ONCE more (its own proof) and then not again."""
        before = len(self.waits())
        for _ in range(3):
            with self.assertRaises(account_pause.Held) as caught:
                provider.for_attempt(attempt)
        for one in said:
            self.assertIn(one, caught.exception.message)
        record = self.waits()[-1]
        self.assertEqual((len(self.waits()), record["cause"], record["proof"], record["delivered"]),
                         (before + 1, "identity", "refused before the runtime start", False))
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        return record

    def test_each_pair_is_bound_to_its_own_account_so_a_swap_between_two_references_is_held(self):
        """A1. R -> A and S -> B were admitted. Round 5 held a read to the SET
        of journalled accounts, so R redirected to B (or R and S swapped)
        passed. Each pair is now journalled with its own target and the read
        is held to it; the gate holds every later pass to the same pairs, so
        a swap the accounts as a whole do not show is one stable WAITING and
        never a hold and a clearance on every tick."""
        from tools import user_credentials
        self.selecting(r=("operator-file", "ref-r"), s=("operator-file", "ref-s"))
        self.registering(("operator-file", "ref-r", "claude-team"), ("operator-file", "ref-s", "codex-solo"))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)  # THE GATE
        with self.subTest("R redirected to B"):
            self.registering(("operator-file", "ref-r", "codex-solo"), ("operator-file", "ref-s", "codex-solo"))
            record, refusal = self.held_at_the_read(bound, "operator-file", "ref-r", dict(account="codex-solo"))
            self.assertIn("to a broker account other than the broker account this attempt was admitted with; nothing is delivered "
                          "from it", refusal.message)
            self.assertEqual(record["expected"]["accounts"], ["claude-team", "codex-solo"])
            self.registering(("operator-file", "ref-r", "claude-team"), ("operator-file", "ref-s", "codex-solo"))
            bound = provider.for_attempt(attempt)
            self.assertFalse(account_pause.undelivered(self.jobs, attempt))
        with self.subTest("R and S swapped: the worker still delivers the same two accounts"):
            self.registering(("operator-file", "ref-r", "codex-solo"), ("operator-file", "ref-s", "claude-team"))
            self.held_at_the_read(bound, "operator-file", "ref-r", dict(account="codex-solo"))
            record, _ = self.held_at_the_read(bound, "operator-file", "ref-s", dict(account="claude-team"))
            pairs = ("reference operator-file:ref-r was admitted as broker account claude-team and now resolves to broker account "
                     "codex-solo; reference operator-file:ref-s was admitted as broker account codex-solo and now resolves to broker "
                     "account claude-team")
            self.assertEqual((record["fix"], record["advice"]),
                             (None, "no supported command restores it: " + pairs + ": put each back as it was admitted (worker impl-a's "
                              "registry is " + str(self.registry) + ") and this attempt continues"))
            said = self.held_at_the_gate(provider, attempt, "(" + pairs + ")")
            self.assertEqual((said["fix"], said["advice"], said["accounts"]), (None, record["advice"], ["claude-team", "codex-solo"]))
            held, = account_pause.held_attempts(self.jobs)
            self.assertEqual((held["attempt_id"], held["wait"]["state"]), (attempt, "WAITING"))
            self.assertIn(pairs, held["wait"]["causes"][0]["detail"])
            # RESTORED: the same attempt passes the gate, the wait is cleared, and the read goes on to the source
            # itself (which this fixture does not have: no broker root exists to be read).
            self.registering(("operator-file", "ref-r", "claude-team"), ("operator-file", "ref-s", "codex-solo"))
            bound = provider.for_attempt(attempt)
            self.assertEqual((self.waits()[-1]["cause"], account_pause.held_attempts(self.jobs)), ("cleared", []))
            with self.assertRaises(user_credentials.SourceRefusal) as caught:
                bound("operator-file", "ref-r")
            self.assertNotIsInstance(caught.exception, (user_credentials.SelectionChanged, account_pause.Held))
        with self.subTest("a pair the selection never bound"):
            self.registering(("operator-file", "ref-r", "claude-team"), ("operator-file", "ref-s", "codex-solo"),
                        ("operator-file", "ref-unbound", "claude-team"))
            _, refusal = self.held_at_the_read(provider.for_attempt(attempt), "operator-file", "ref-unbound", dict(account="claude-team"))
            self.assertIn("the selection this attempt was admitted with binds no such pair; nothing is delivered from it", refusal.message)
        decided, = account_pause._records(self.jobs, account_pause.ADMISSION_KIND)  # decided once, with its binding
        self.assertEqual(decided["bound"],
                         [["operator-file", "ref-r", ["broker", "claude-team"]], ["operator-file", "ref-s", ["broker", "codex-solo"]]])
        self.assertFalse(self.broker.exists())  # no brokered source was ever opened

    def test_the_same_reference_name_under_another_provider_masks_nothing(self):
        """A1. Round 5 kept the references a selection holds as plain BY NAME,
        so a plain `other-file:shared` let `operator-file:shared` turn from
        its broker account into a plain file and be delivered unchecked. The
        binding is by the exact pair: the brokered pair turned plain is held
        and its replacement's bytes are never delivered, while the pair that
        was admitted as plain is delivered as before."""
        mask, planted = self.source("mask-source", "mask-fixture-bearer"), self.source("planted-source", "planted-fixture-bearer")
        self.selecting(p=("operator-file", "shared"), q=("other-file", "shared"), s=("operator-file", "ref-s"))
        admitted = [("operator-file", "shared", "claude-team"), ("other-file", "shared", mask), ("operator-file", "ref-s", "claude-team")]
        self.registering(*admitted)
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)  # THE GATE
        self.assertEqual(bound("other-file", "shared"), "mask-fixture-bearer")
        self.registering(("operator-file", "shared", planted), *admitted[1:])  # broker -> plain, after the gate answered
        record, refusal = self.held_at_the_read(bound, "operator-file", "shared", dict(format="plain", path=str(planted)))
        self.assertIn("to a plain source other than the broker account this attempt was admitted with; nothing is delivered from it",
                      refusal.message)
        # The reader's own refusal stays opaque; the hold around it names what to restore (round 7, R2).
        self.assertNotIn("planted", refusal.message.split("; this hold is journalled")[0])
        self.assertEqual(bound("other-file", "shared"), "mask-fixture-bearer")  # the pair admitted as plain still is
        # The worker still delivers broker account claude-team as a whole (through ref-s): only the pair shows it.
        said = self.held_at_the_gate(provider, attempt, "reference operator-file:shared was admitted as broker account claude-team "
                                     "and now resolves to plain source " + str(planted) + " (file ")
        self.assertEqual((said["accounts"], said["expected"]["accounts"], said["fix"]), (["claude-team"], ["claude-team"], None))
        self.registering(*admitted)
        self.assertEqual(provider.for_attempt(attempt)("other-file", "shared"), "mask-fixture-bearer")
        self.assertEqual((self.waits()[-1]["cause"], account_pause.undelivered(self.jobs, attempt)), ("cleared", False))
        self.assertFalse(self.broker.exists())

    def test_a_plain_source_is_bound_to_its_file_so_another_plain_file_is_held(self):
        """The folded security concern. Round 5 knew a plain source only as
        "plain", so one plain file swapped for another after the gate was
        delivered unchecked. A plain pair is bound to the realpath AND the
        device and inode of the file the gate saw, and the reader compares
        the descriptor it actually opened: another file at the same path, and
        another path, are each held and never delivered; the admitted file put
        back is delivered to the same attempt."""
        import os
        source = self.source("plain-source", "admitted-fixture-bearer")
        other = self.source("other-source", "replaced-fixture-bearer")
        self.selecting(claude=("operator-file", "team-alias"))
        self.registering(("operator-file", "team-alias", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)  # THE GATE
        found = os.lstat(source)
        admitted = ["plain", os.path.realpath(source), f"{found.st_dev}:{found.st_ino}"]
        self.assertEqual((bound("operator-file", "team-alias"), bound.resolve_file("operator-file", "team-alias")),
                         ("admitted-fixture-bearer", b"admitted-fixture-bearer"))
        aside = Path(self.root, "config", "aside")
        with self.subTest("the same path, another file"):
            os.rename(source, aside)
            self.source("plain-source", "replaced-fixture-bearer")  # a new inode where the admitted file was
            now = os.lstat(source)
            self.assertNotEqual((now.st_dev, now.st_ino), (found.st_dev, found.st_ino))
            record, refusal = self.held_at_the_read(bound, "operator-file", "team-alias",
                                                    dict(format="plain", path=str(source), file=f"{now.st_dev}:{now.st_ino}"))
            self.assertIn("is another file now, not the file this attempt was admitted with; nothing is delivered from it", refusal.message)
            self.assertEqual((record["expected"]["accounts"], record["accounts"], record["fix"]), ([], [], None))
            self.assertIn("reference operator-file:team-alias was admitted as plain source " + admitted[1] + " (file " + admitted[2]
                          + ") and now resolves to plain source " + admitted[1] + f" (file {now.st_dev}:{now.st_ino})", record["advice"])
            self.held_at_the_gate(provider, attempt, "was admitted as plain source " + admitted[1] + " (file " + admitted[2] + ")")
            os.replace(aside, source)  # THE ADMITTED FILE ITSELF, put back
            self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "admitted-fixture-bearer")
            self.assertEqual((self.waits()[-1]["cause"], account_pause.undelivered(self.jobs, attempt)), ("cleared", False))
        with self.subTest("another path"):
            bound = provider.for_attempt(attempt)
            self.registering(("operator-file", "team-alias", other))
            self.held_at_the_read(bound, "operator-file", "team-alias", dict(format="plain", path=str(other)))
            self.held_at_the_gate(provider, attempt, "and now resolves to plain source " + os.path.realpath(other) + " (file ")
            self.registering(("operator-file", "team-alias", source))
            self.assertEqual(provider.for_attempt(attempt).resolve_file("operator-file", "team-alias"), b"admitted-fixture-bearer")
        with self.subTest("the admitted file gone"):
            bound = provider.for_attempt(attempt)
            os.rename(source, aside)
            self.held_at_the_read(bound, "operator-file", "team-alias", dict(format="plain", path=str(source), file="absent"))
            os.replace(aside, source)
            self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "admitted-fixture-bearer")
        decided, = account_pause._records(self.jobs, account_pause.ADMISSION_KIND)  # decided once, with its binding
        self.assertEqual(decided["bound"], [["operator-file", "team-alias", admitted]])

    def test_an_unresolved_pair_exempts_only_itself_and_a_removed_pair_continues_when_it_is_restored(self):
        """A3. `other-file:shared` was unresolved when the attempt was
        admitted. Round 5 exempted the reference NAME, so removing the
        RESOLVED `operator-file:shared` after the gate was the reader's
        terminal refusal. The exemption is the exact pair: the removed pair
        is a journalled hold, one stable WAITING on every later pass, and the
        SAME attempt delivers when it is restored. The pair that was
        unresolved and still is stays the reader's ordinary refusal, and if
        it comes to resolve it is held until the selection is decided again."""
        from tools import user_credentials
        source, kept = self.source("plain-source", "admitted-fixture-bearer"), self.source("kept-source", "kept-fixture-bearer")
        self.selecting(p=("operator-file", "shared"), q=("other-file", "shared"))
        admitted = [("operator-file", "shared", source), ("operator-file", "kept", kept)]
        self.registering(*admitted)
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)  # THE GATE
        self.assertEqual(account_pause.admission_of(self.jobs, attempt)["unresolved"], ["shared"])
        self.registering(admitted[1])  # operator-file:shared REMOVED after the gate answered
        record, refusal = self.held_at_the_read(bound, "operator-file", "shared", None)
        self.assertIn("the credential source registry names no source for ", refusal.message)
        self.assertEqual(account_pause.admission_of(self.jobs, attempt)["bound"][1], ["other-file", "shared", ["unresolved"]])
        # The pair that was unresolved and still is: the reader's own refusal, and nothing more is journalled.
        count = len(self.waits())
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            bound("other-file", "shared")
        self.assertNotIsInstance(caught.exception, (user_credentials.SelectionChanged, account_pause.Held))
        self.assertEqual(len(self.waits()), count)
        # The accounts as a whole are what they were (none, and reference `shared` unresolved): the pair holds it.
        said = self.held_at_the_gate(provider, attempt, "reference operator-file:shared was admitted as plain source "
                                     + str(source) + " (file ", "and now resolves to no source")
        self.assertEqual((said["expected"]["unresolved"], [one["reference"] for one in said["unresolved"]]),
                         (["shared"], ["shared", "shared"]))
        self.assertEqual(account_pause.held_attempts(self.jobs)[0]["attempt_id"], attempt)
        # RESTORED: the same attempt is delivered.
        self.registering(*admitted)
        bound = provider.for_attempt(attempt)
        self.assertEqual((bound("operator-file", "shared"), self.waits()[-1]["cause"]), ("admitted-fixture-bearer", "cleared"))
        self.assertEqual((account_pause.undelivered(self.jobs, attempt), account_pause.held_attempts(self.jobs)), (False, []))
        # AND THE UNRESOLVED PAIR COMES TO RESOLVE after the gate answered: held, not delivered on an old decision.
        self.registering(*admitted, ("other-file", "shared", kept))
        self.held_at_the_read(bound, "other-file", "shared", dict(format="plain", path=str(kept)))
        again = provider.for_attempt(attempt)  # decided once more, against the pauses open now (round 4)
        self.assertEqual((again("other-file", "shared"), again("operator-file", "shared")), ("kept-fixture-bearer", "admitted-fixture-bearer"))
        self.assertEqual([one["operation_id"].rsplit(":", 1)[-1] for one in account_pause._records(self.jobs, account_pause.ADMISSION_KIND)],
                         [attempt, "resolved"])
        self.assertEqual(account_pause.admission_of(self.jobs, attempt)["unresolved"], [])

    def test_a_registry_deleted_or_unreadable_after_the_gate_is_a_hold_and_the_same_attempt_continues(self):
        """The folded dead end. `account remove` of the last entry deletes the
        registry file; round 5 let the reader's "could not be opened" refusal
        end the attempt for good although the registry was then restored. A
        registry that is missing, or no longer a registry, when the attempt
        holds a binding is that binding changed: a journalled hold, and the
        same attempt continues once the registry names the pair again."""
        source = self.source("plain-source", "admitted-fixture-bearer")
        self.selecting(claude=("operator-file", "team-alias"))
        self.registering(("operator-file", "team-alias", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        for name, damage in (("deleted", self.registry.unlink), ("not a registry", lambda: self.registry.write_text("{"))):
            with self.subTest(name):
                bound = provider.for_attempt(attempt)  # THE GATE
                damage()
                record, refusal = self.held_at_the_read(bound, "operator-file", "team-alias", None)
                self.assertIn("this attempt was admitted with a source for ", refusal.message)
                self.assertEqual([one["reference"] for one in record["unresolved"]], ["team-alias"])
                self.held_at_the_gate(provider, attempt)
                self.assertEqual(account_pause.held_attempts(self.jobs)[0]["attempt_id"], attempt)
                self.registering(("operator-file", "team-alias", source))  # RESTORED
                self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "admitted-fixture-bearer")
                self.assertEqual((self.waits()[-1]["cause"], account_pause.held_attempts(self.jobs)), ("cleared", []))
        self.assertEqual(len(account_pause._records(self.jobs, account_pause.ADMISSION_KIND)), 1)  # decided once

    # -- Round 7 (owner rulings, 2026-12-17) --

    def resolved_documents(self):
        return [one for one in account_pause._records(self.jobs, account_pause.ADMISSION_KIND) if one["operation_id"].endswith(":resolved")]

    def test_a_pair_that_resolves_never_carries_a_redirected_account_into_the_second_decision(self):
        """R1 (A1), both changes in ONE pass. `operator-file:shared` was
        admitted as broker account claude-team and `other-file:shared` as
        unresolved. Then, together, the first is redirected to codex-solo and
        the second gets a source. Round 6 decided the selection again from
        the whole current read and so ADOPTED codex-solo. The second decision
        may only give targets to pairs journalled as unresolved: the pass is
        held with both pair changes stated, nothing is decided again, the
        newly resolved pair is not adopted either, and nothing is delivered.
        Once the bound pair is what it was admitted as, the second decision
        is made and keeps it."""
        from tools import user_credentials
        kept = self.source("kept-source", "kept-fixture-bearer")
        self.selecting(p=("operator-file", "shared"), q=("other-file", "shared"))
        self.registering(("operator-file", "shared", "claude-team"))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)  # THE GATE
        journalled = [["operator-file", "shared", ["broker", "claude-team"]], ["other-file", "shared", ["unresolved"]]]
        self.registering(("operator-file", "shared", "codex-solo"), ("other-file", "shared", kept))  # BOTH, in one pass
        said = self.held_at_the_gate(
            provider, attempt, "reference operator-file:shared was admitted as broker account claude-team and now resolves to broker "
            "account codex-solo; reference other-file:shared was admitted as no source and now resolves to plain source " + str(kept))
        self.assertEqual((said["expected"]["accounts"], said["expected"]["unresolved"], said["accounts"]),
                         (["claude-team"], ["shared"], ["codex-solo"]))
        # NOTHING WAS DECIDED AGAIN, and neither pair is delivered: not the redirected one, not the newly resolved one.
        self.assertEqual((self.resolved_documents(), account_pause.admission_of(self.jobs, attempt)["bound"]), ([], journalled))
        for pair in (("operator-file", "shared"), ("other-file", "shared")):
            for resolve in (bound, bound.resolve_file):
                with self.assertRaises(account_pause.Held):
                    resolve(*pair)
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        self.both_exits(self.waits()[-1].get("exits"), attempt=attempt)
        # THE BOUND PAIR IS WHAT IT WAS ADMITTED AS AGAIN; the other still resolves: decided once more, keeping it.
        self.registering(("operator-file", "shared", "claude-team"), ("other-file", "shared", kept))
        again = provider.for_attempt(attempt)
        found = os.lstat(kept)
        decided, = self.resolved_documents()
        self.assertEqual((decided["accounts"], decided["unresolved"], decided["bound"]),
                         (["claude-team"], [], [journalled[0], ["other-file", "shared", ["plain", os.path.realpath(kept),
                                                                                         f"{found.st_dev}:{found.st_ino}"]]]))
        self.assertEqual((again("other-file", "shared"), self.waits()[-1]["cause"]), ("kept-fixture-bearer", "cleared"))
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            again("operator-file", "shared")  # past the hold, on to the source itself, which this fixture does not have
        self.assertNotIsInstance(caught.exception, (user_credentials.SelectionChanged, account_pause.Held))
        self.assertFalse(self.broker.exists())

    def test_a_pair_that_resolves_never_carries_a_replaced_plain_file_into_the_second_decision(self):
        """R1 (F1), both changes in ONE pass. `operator-file:shared` was
        admitted as one plain file and `other-file:shared` as unresolved.
        Then, together, the file is replaced by another at its own path (a
        new inode) and the second pair gets a source. Round 6 decided the
        selection again from the whole current read, bound the REPLACEMENT
        and delivered its bytes on the next pass. It is held; the admitted
        file put back, the second decision is made and delivers that file."""
        source, kept = self.source("plain-source", "admitted-fixture-bearer"), self.source("kept-source", "kept-fixture-bearer")
        self.selecting(p=("operator-file", "shared"), q=("other-file", "shared"))
        self.registering(("operator-file", "shared", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        provider.for_attempt(attempt)  # THE GATE
        journalled = account_pause.admission_of(self.jobs, attempt)["bound"]
        aside = Path(self.root, "config", "aside")
        os.rename(source, aside)
        self.source("plain-source", "replaced-fixture-bearer")  # a new inode where the admitted file was
        self.registering(("operator-file", "shared", source), ("other-file", "shared", kept))  # BOTH, in one pass
        self.held_at_the_gate(provider, attempt, "reference operator-file:shared was admitted as plain source " + str(source) + " (file "
                              + journalled[0][2][2] + ") and now resolves to plain source " + str(source) + " (file ",
                              "reference other-file:shared was admitted as no source and now resolves to plain source " + str(kept))
        self.assertEqual((self.resolved_documents(), account_pause.admission_of(self.jobs, attempt)["bound"]), ([], journalled))
        self.both_exits(self.waits()[-1].get("exits"), attempt=attempt)
        os.replace(aside, source)  # THE ADMITTED FILE ITSELF, put back; the other pair still resolves
        again = provider.for_attempt(attempt)
        decided, = self.resolved_documents()
        self.assertEqual((decided["bound"][0], decided["bound"][1][:2], decided["unresolved"]), (journalled[0], ["other-file", "shared"], []))
        self.assertEqual((again("operator-file", "shared"), again("other-file", "shared")), ("admitted-fixture-bearer", "kept-fixture-bearer"))

    def test_a_pair_that_resolves_alone_is_decided_once_more_against_the_open_pauses_and_delivered(self):
        """R1, the case the merge rule must leave working: ONLY the unresolved
        pair changes. It resolves to an account that is paused, so the second
        decision is a pause WAIT naming the resume and journals nothing; once
        resumed it is made, its binding is the journalled one with only that
        pair replaced, and the attempt is delivered."""
        source = self.source("plain-source", "admitted-fixture-bearer")
        self.selecting(p=("operator-file", "shared"), q=("other-file", "shared"))
        self.registering(("operator-file", "shared", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        provider.for_attempt(attempt)  # THE GATE
        journalled = account_pause.admission_of(self.jobs, attempt)["bound"]
        self.pause("pause-solo", "codex-solo")
        self.registering(("operator-file", "shared", source), ("other-file", "shared", "codex-solo"))  # ONLY the unresolved pair
        with self.assertRaises(account_pause.Held) as caught:
            provider.for_attempt(attempt)
        for said in ("is waiting, not refused for good", "account codex-solo is paused", "`" + self.resume_line("pause-solo", "codex-solo") + "`"):
            self.assertIn(said, caught.exception.message)
        self.assertEqual((self.resolved_documents(), account_pause.admission_of(self.jobs, attempt)["bound"]), ([], journalled))
        self.resume("resume-solo", "codex-solo")
        again = provider.for_attempt(attempt)
        decided, = self.resolved_documents()
        self.assertEqual((decided["accounts"], decided["unresolved"], decided["bound"]),
                         (["codex-solo"], [], [journalled[0], ["other-file", "shared", ["broker", "codex-solo"]]]))
        self.assertEqual(again("operator-file", "shared"), "admitted-fixture-bearer")
        self.assertFalse(account_pause.undelivered(self.jobs, attempt))

    def no_dead_end(self, provider, bound, attempt, restore):
        """R2. The hold of pair operator-file:team-alias, at the read and then at the gate: each states BOTH exits
        in its own message, journals them (`exits`), and status shows them; both commands parse as printed."""
        record, refusal = self.held_at_the_read(bound, "operator-file", "team-alias", dict(format="plain"))
        self.assertIn(restore, refusal.message)
        self.both_exits(record.get("exits"), refusal.message, cause=account_pause.held_attempts(self.jobs)[0]["wait"]["causes"][0],
                        attempt=attempt)
        with self.assertRaises(account_pause.Held) as caught:
            provider.for_attempt(attempt)
        said = self.waits()[-1]
        held, = account_pause.held_attempts(self.jobs)
        self.assertEqual((said["proof"], said["fix"], held["wait"]["state"], held["wait"]["fixes"]),
                         ("refused before the runtime start", None, "WAITING", []))
        # The gate states the same restore exit in its own words (what the mapping must be again, pair by pair).
        self.assertIn(restore, held["wait"]["causes"][0]["detail"])
        self.assertIn("restore worker impl-a's credential mapping to no broker account (" + restore.split("restores it: ")[1],
                      caught.exception.message)
        self.both_exits(said.get("exits"), caught.exception.message, cause=held["wait"]["causes"][0], attempt=attempt)
        self.assertEqual(said["exits"], record["exits"])  # the same commands however often it is said: pasting replays

    def test_a_rotated_plain_file_is_never_a_dead_end(self):
        """R2. The admitted plain file is ROTATED: replaced by a new file at
        its path, the original inode gone for good, so the admitted target
        cannot be restored. The hold says what was admitted and what is there
        now, says plainly that no command restores it, and prints the exit
        that always exists: cancel the Run and re-run the Job."""
        source = self.source("plain-source", "admitted-fixture-bearer")
        self.selecting(claude=("operator-file", "team-alias"))
        self.registering(("operator-file", "team-alias", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)  # THE GATE
        os.replace(self.source("rotated", "rotated-fixture-bearer"), source)  # the admitted inode no longer exists
        self.no_dead_end(provider, bound, attempt, "no supported command restores it: reference operator-file:team-alias was admitted as "
                         "plain source " + str(source) + " (file ")

    def test_a_plain_file_absent_at_validation_and_created_later_is_never_a_dead_end(self):
        """R2. The registry named a plain file that did not exist when the
        attempt was validated (bound as absent); it is created afterwards,
        which no binding of that attempt can accept. Both exits are stated."""
        source = Path(self.root, "config", "plain-source")
        self.selecting(claude=("operator-file", "team-alias"))
        self.registering(("operator-file", "team-alias", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)  # THE GATE: the file is not there
        self.assertEqual(account_pause.admission_of(self.jobs, attempt)["bound"],
                         [["operator-file", "team-alias", ["plain", os.path.realpath(source), "absent"]]])
        self.source("plain-source", "late-fixture-bearer")
        self.no_dead_end(provider, bound, attempt, "no supported command restores it: reference operator-file:team-alias was admitted as "
                         "plain source " + str(source) + " (absent) and now resolves to plain source " + str(source) + " (file ")

    def test_an_admitted_plain_file_that_vanished_is_never_a_dead_end(self):
        """R2. The admitted plain file is deleted after validation. Both exits are stated."""
        source = self.source("plain-source", "admitted-fixture-bearer")
        self.selecting(claude=("operator-file", "team-alias"))
        self.registering(("operator-file", "team-alias", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        bound = provider.for_attempt(attempt)  # THE GATE
        source.unlink()
        self.no_dead_end(provider, bound, attempt, "no supported command restores it: reference operator-file:team-alias was admitted as "
                         "plain source " + str(source) + " (file ")
        self.assertIn("and now resolves to plain source " + str(source) + " (absent)", self.waits()[-1]["advice"])

    # -- Round 8 (P1; A1, F1): a current binding of NO PAIR is a change of every journalled pair --

    def replayed(self, **slots):
        """A REPLAY: the same worker composed again over the same Job store (a restart), its profile selecting
        these pairs; none at all is a read that yields NO PAIR, whose binding is `{}`."""
        from tools import account_identities
        deployment = dict(credential_sources=str(self.registry), credential_profile={
            slot: dict(provider=provider, reference=reference) for slot, (provider, reference) in slots.items()})
        return account_identities.delivery(self.reader(), self.jobs, deployment, worker_id="impl-a", role="pool worker", pooled=True)

    def empty_passes(self, attempt, accounts=()):
        """The gate's own act asked with a binding of no pair (`{}`) and with none at all: each is held."""
        for binding in (dict(bound={}), {}):
            with self.assertRaises(account_pause.Held) as caught:
                account_pause.admit_unpooled(self.jobs, attempt_id=attempt, role="pool worker", worker_id="impl-a", accounts=list(accounts),
                                             job_id="one", bind_role=False, **binding)
            self.assertFalse(caught.exception.durable)
        return caught.exception

    def test_an_empty_current_binding_never_passes_and_never_discards_the_admitted_plain_file(self):
        """P1 (F1). The selection journals `operator-file:team-alias` -> one
        plain file (inode X). Round 7 turned a current binding of no pair
        into "no binding" (None), which skipped the pair comparison: a pass
        that read no pair went through the gate. Here the registry is
        emptied, a replay reads no pair at all, and then a REPLACEMENT file
        (inode Y) is registered at the same path. Every pass is held and
        nothing is delivered; the journalled binding is still inode X; the
        admitted file put back, the same attempt delivers it."""
        source = self.source("plain-source", "admitted-fixture-bearer")
        self.selecting(claude=("operator-file", "team-alias"))
        self.registering(("operator-file", "team-alias", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        first = provider.for_attempt(attempt)  # THE GATE: journals the pair with inode X
        admitted = os.stat(source)
        journalled = account_pause.admission_of(self.jobs, attempt)["bound"]
        self.assertEqual(journalled, [["operator-file", "team-alias", ["plain", str(source), str(admitted.st_dev) + ":" + str(admitted.st_ino)]]])
        aside = Path(self.root, "config", "aside")
        os.rename(source, aside)  # inode X, kept so that it can be put back
        self.registering()        # THE REGISTRY IS EMPTIED
        was = "reference operator-file:team-alias was admitted as plain source " + str(source) + " (file " + journalled[0][2][2] + ")"
        self.held_at_the_gate(provider, attempt, was + " and now resolves to no source")
        # A REPLAY THAT READS NO PAIR (current binding {}): held, by the pair it no longer names.
        with self.assertRaises(account_pause.Held) as caught:
            self.replayed().for_attempt(attempt)
        self.assertIn(was + " and now resolves to no source", caught.exception.message)
        self.assertIn(was + " and now resolves to no source", self.empty_passes(attempt).message)
        # THE REPLACEMENT: another file at the same path (inode Y), registered. Held at every pass, however asked.
        self.source("plain-source", "replacement-fixture-bearer")
        self.assertNotEqual(os.stat(source).st_ino, admitted.st_ino)
        self.registering(("operator-file", "team-alias", source))
        for asked in (provider, self.replayed(claude=("operator-file", "team-alias")), self.replayed()):
            for _ in range(2):
                with self.assertRaises(account_pause.Held):
                    asked.for_attempt(attempt)
        self.empty_passes(attempt)
        self.held_at_the_read(first, "operator-file", "team-alias", dict(format="plain"))  # and the admitted provider reads nothing of it
        # NOTHING WAS DELIVERED, and the admitted target was never given up: no second decision, the same binding.
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        self.assertEqual((self.resolved_documents(), account_pause.admission_of(self.jobs, attempt)["bound"]), ([], journalled))
        self.assertEqual(len([one for one in account_pause._records(self.jobs, account_pause.ADMISSION_KIND) if one["attempt_id"] == attempt]), 1)
        # INODE X PUT BACK: the same attempt delivers the admitted file, through the first provider and a replay.
        os.replace(aside, source)
        self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "admitted-fixture-bearer")
        self.assertEqual(self.replayed(claude=("operator-file", "team-alias")).for_attempt(attempt)("operator-file", "team-alias"),
                         "admitted-fixture-bearer")
        self.assertFalse(account_pause.undelivered(self.jobs, attempt))
        self.assertEqual(account_pause.admission_of(self.jobs, attempt)["bound"], journalled)

    def test_an_empty_read_never_decides_again_and_so_never_swaps_in_a_replacement_file(self):
        """P1 (F1), the discard itself. `operator-file:shared` was admitted
        as one plain file (inode X) and `other-file:shared` as unresolved.
        Round 7 let a pass that read NO pair decide the selection again
        (nothing was unresolved any more) and journalled that second decision
        WITHOUT a binding, so the next pass bound whatever was there: a
        replacement file at the same path was delivered. The empty pass is
        held and decides nothing; the replacement is held; the admitted file
        put back, the second decision is the merge rule's and delivers it."""
        source, kept = self.source("plain-source", "admitted-fixture-bearer"), self.source("kept-source", "kept-fixture-bearer")
        self.selecting(p=("operator-file", "shared"), q=("other-file", "shared"))
        self.registering(("operator-file", "shared", source))
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        provider.for_attempt(attempt)  # THE GATE
        journalled = account_pause.admission_of(self.jobs, attempt)["bound"]
        self.assertEqual([one[2][0] for one in journalled], ["plain", "unresolved"])
        aside = Path(self.root, "config", "aside")
        os.rename(source, aside)
        self.registering()  # THE REGISTRY IS EMPTIED, and a replay reads no pair at all
        with self.assertRaises(account_pause.Held):
            self.replayed().for_attempt(attempt)
        self.empty_passes(attempt)
        self.assertEqual((self.resolved_documents(), account_pause.admission_of(self.jobs, attempt)["bound"]), ([], journalled))
        # THE REPLACEMENT at the same path (inode Y), registered together with a source for the other pair.
        self.source("plain-source", "replacement-fixture-bearer")
        self.registering(("operator-file", "shared", source), ("other-file", "shared", kept))
        delivered = []
        for asked in (provider, self.replayed(p=("operator-file", "shared"), q=("other-file", "shared"))):
            try:
                delivered.append(asked.for_attempt(attempt)("operator-file", "shared"))
            except account_pause.Held:
                pass
        self.assertEqual(delivered, [])  # round 7 delivered the replacement file here
        self.assertEqual((self.resolved_documents(), account_pause.admission_of(self.jobs, attempt)["bound"]), ([], journalled))
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        # THE ADMITTED FILE PUT BACK: now only the unresolved pair differs, and the second decision is made.
        os.replace(aside, source)
        again = provider.for_attempt(attempt)
        decided, = self.resolved_documents()
        self.assertEqual((decided["bound"][0], decided["bound"][1][:2], decided["unresolved"]), (journalled[0], ["other-file", "shared"], []))
        self.assertEqual((again("operator-file", "shared"), again("other-file", "shared")), ("admitted-fixture-bearer", "kept-fixture-bearer"))

    def test_a_read_that_yields_no_pair_is_held_to_the_journalled_broker_account(self):
        """P1 (A1). The selection journals `operator-file:team-alias` ->
        broker account claude-team. A later pass whose read yields NO pair is
        a change of that pair, whatever accounts it claims as a whole: round
        7 passed it when the accounts were the same. And a selection that
        binds no pair is journalled as `[]`, never left without a binding,
        so a pair appearing later is a change too."""
        self.alias_of("claude-team")
        provider = self.composed(self.reader())
        attempt = self.reserved()["attempt_id"]
        provider.for_attempt(attempt)  # THE GATE
        journalled = account_pause.admission_of(self.jobs, attempt)["bound"]
        self.assertEqual(journalled, [["operator-file", "team-alias", ["broker", "claude-team"]]])
        said = "reference operator-file:team-alias was admitted as broker account claude-team and now resolves to no source"
        self.assertIn(said, self.empty_passes(attempt, accounts=["claude-team"]).message)  # the same accounts as a whole, and no pair
        with self.assertRaises(account_pause.Held) as caught:
            self.replayed().for_attempt(attempt)  # the worker composed again selecting nothing
        self.assertIn(said, caught.exception.message)
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        self.assertEqual(account_pause.admission_of(self.jobs, attempt)["bound"], journalled)
        # The mapping itself never changed: the same attempt continues, and its bound read passes the hold and goes
        # on to the source itself (which this fixture does not have: no broker root exists to be read).
        from tools import user_credentials
        again = provider.for_attempt(attempt)
        self.assertFalse(account_pause.undelivered(self.jobs, attempt))
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            again("operator-file", "team-alias")
        self.assertNotIsInstance(caught.exception, user_credentials.SelectionChanged)
        # A SELECTION OF NO PAIR IS JOURNALLED AS `[]`: bound, to nothing. Round 7 journalled no binding for it, so
        # a plain file selected later (no broker account: the same accounts as a whole) was bound and delivered.
        asked = dict(attempt_id="attempt-of-no-pair", role="pool worker", worker_id="impl-a", accounts=[], job_id="one", bind_role=False)
        selection = account_pause.admit_unpooled(self.jobs, bound={}, **asked)
        self.assertEqual((selection["bound"], account_pause.bound_of(selection)), ([], {}))
        self.assertEqual(account_pause.admit_unpooled(self.jobs, bound={}, **asked), selection)  # the same binding: it replays
        with self.assertRaises(account_pause.Held) as caught:
            account_pause.admit_unpooled(self.jobs, bound={("operator-file", "team-alias"): ("plain", "/fixture/plain-source", "1:2")}, **asked)
        self.assertIn("reference operator-file:team-alias was admitted as no source and now resolves to plain source "
                      "/fixture/plain-source (file 1:2)", caught.exception.message)
        self.assertEqual(account_pause.admission_of(self.jobs, "attempt-of-no-pair")["bound"], [])

    def test_a_restart_between_the_launch_intent_and_the_delivery_revalidates(self):
        """Round 3 skipped the check once a launch intent was journalled. An
        intent is not a delivery: the process may die right after it. After
        the restart the delivery is asked like any other, and only a runtime
        the control store already holds is not asked (`single_worker`)."""
        provider = self.composed()
        stage = self.reserved()
        attempt = stage["attempt_id"]
        admission_drain.begin_effect(self.jobs, stage, "launch")  # the intent is durable; nothing was delivered
        self.assertIsNotNone(self.jobs.operation_record(admission_drain.EFFECT_KIND + ":launch:" + attempt))
        self.jobs.close()
        self.jobs = self.store("jobs-2")
        self.alias_of("codex-solo")
        provider = self.composed()  # the restarted deployment freezes what the registry says now
        self.assertEqual(account_pause.identities(self.jobs)["impl-a"]["accounts"], ["codex-solo"])
        with self.assertRaises(account_pause.Held) as caught:
            provider.for_attempt(attempt)
        self.assertIn("delivering broker account claude-team, and this delivery is pool worker on worker impl-a delivering broker "
                      "account codex-solo.", caught.exception.message)
        self.assertEqual(self.delivered, [])
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        # The selection is the reservation's, whatever was frozen since.
        self.assertEqual(account_pause.admission_of(self.jobs, attempt)["accounts"], ["claude-team"])
        self.alias_of("claude-team")
        self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "bearer")
        self.assertEqual(self.delivered, [("operator-file", "team-alias")])

    def test_a_reservation_older_than_any_frozen_mapping_binds_its_first_delivery(self):
        """Nothing was frozen for the worker when it was reserved (a Run
        admitted before this build composed). Its selection is journalled at
        its first delivery, without asking about pauses again, and binds every
        later one."""
        from tools import account_identities
        stage = self.reserved()
        attempt = stage["attempt_id"]
        self.pause("pause-team", "claude-team")  # after the reservation: an admitted attempt finishes
        provider = account_identities.delivery(lambda provider, reference: "bearer", self.jobs, self.deployment,
                                               worker_id="impl-a", role="pool worker", pooled=True)
        self.assertEqual(provider.for_attempt(attempt)("operator-file", "team-alias"), "bearer")
        decided, = account_pause._records(self.jobs, account_pause.ADMISSION_KIND)
        self.assertEqual((decided["attempt_id"], decided["worker_id"], decided["accounts"], decided["pooled"], decided["job_id"],
                          decided["stage_id"]), (attempt, "impl-a", ["claude-team"], True, "one", stage["stage_id"]))
        self.alias_of("codex-solo")
        with self.assertRaises(account_pause.Held):
            provider.for_attempt(attempt)
        # An attempt nobody admitted and no reservation holds is a FRESH attempt (U1): it passes the pause gate here.
        self.alias_of("claude-team")
        with self.assertRaises(account_pause.Held) as caught:
            provider.for_attempt("attempt-nobody-gated")
        self.assertIn("it would start a new attempt on a paused account: account claude-team is paused", caught.exception.message)


class HeldAttempts(_PauseCase):
    """Round 3 (rule U3): every wait a pause causes is visible with its
    remedy. An attempt that takes no pool reservation shows WAITING on its
    Run from the pause journal itself (never from a refusal's prose), and a
    wait on busy capacity names the paused account beside it."""

    def gated(self, attempt_id, **given):
        operands = dict(attempt_id=attempt_id, role="derived-result judgment", worker_id="judge-a", accounts=["claude-team"],
                        selector=self.selector, job_id="held")
        return account_pause.admit_unpooled(self.jobs, **dict(operands, **given))

    def published(self, job_id="held", **scope):
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=fixtures.NOW, **scope)
        job = next(one for one in doc["jobs"] if one["job_id"] == job_id)
        return doc, job, job["stages"][0]

    def test_a_refused_unpooled_admission_is_waiting_on_its_run_until_the_resume_or_the_admission(self):
        from tools import job_observation
        # The Run's phase is admitted and running on an unpaused worker: nothing about it is a queued wait.
        self.pause("pause-solo-first", "claude-team")
        self.assertEqual(scheduler.reserve(self.jobs, self.attempt("held"))["worker_id"], "impl-c")
        self.resume("resume-first", "claude-team")
        self.assertEqual(account_pause.held_attempts(self.jobs), [])
        self.assertIsNone(self.published()[2].get("capacity_wait"))
        self.pause("pause-team", "claude-team", reason="weekly limit")
        for _ in range(3):  # asked on every sweep; said once
            with self.assertRaises(ContractRefusal):
                self.gated("judgment-1")
        self.assertEqual(len(account_pause._records(self.jobs, account_pause.WAIT_KIND)), 1)
        self.assertEqual(account_pause._records(self.jobs, account_pause.ADMISSION_KIND), [])
        said, = account_pause._records(self.jobs, account_pause.WAIT_KIND)  # U4': a pause refusal proves non-delivery too
        self.assertEqual((said["delivered"], said["proof"]), (False, "refused before its admission"))
        self.assertTrue(account_pause.undelivered(self.jobs, "judgment-1"))
        resume = self.resume_line("pause-team", "claude-team")
        held, = account_pause.held_attempts(self.jobs)
        self.assertEqual((held["job_id"], held["stage_id"], held["attempt_id"], held["role"], held["worker_id"]),
                         ("held", None, "judgment-1", "derived-result judgment", "judge-a"))
        wait = held["wait"]
        self.assertEqual((wait["state"], wait["reason"], wait["fixes"], wait["workers"]),
                         ("WAITING", "account claude-team is paused", [resume], ["judge-a"]))
        self.assertEqual(wait["attempt"], dict(attempt_id="judgment-1", role="derived-result judgment", worker_id="judge-a"))
        self.assertEqual(wait["causes"], [dict(
            kind="account-paused", reason="account claude-team is paused", fix=resume,
            detail="derived-result judgment on worker judge-a: account claude-team is paused (by fixture.owner at "
                   + fixtures.NOW + ": weekly limit)")])
        # THE STATUS DOCUMENT carries it on the Run's phase, in a whole-store read and in a Job-scoped one.
        doc, job, stage = self.published()
        self.assertIsNotNone(stage["allocation"])  # reserved: by itself this phase has no capacity wait at all
        self.assertEqual(stage["capacity_wait"], wait)
        self.assertEqual(self.published(job_ids=["held"])[2]["capacity_wait"], wait)
        # EVERY SURFACE says WAITING with the cause and the exact resume, whatever the phase's own word is.
        view = job_observation.job_view(doc, job)
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", "account claude-team is paused"))
        self.assertIn("account claude-team is paused", view["wait_reasons"])
        facts = view["phases"][0]["facts"]
        said = facts.index("WAITING: derived-result judgment on worker judge-a: account claude-team is paused (by fixture.owner at "
                           + fixtures.NOW + ": weekly limit)")
        self.assertEqual(facts[said + 1], job_observation.COMMAND_FACT + resume)
        self.assertEqual(job_observation.attempt_wait(stage)["role"], "derived-result judgment")
        # THE RESUME ENDS THE WAIT with no further write: it is judged against the pauses open now.
        self.resume("resume-team", "claude-team")
        rows = len(account_pause._records(self.jobs, account_pause.WAIT_KIND))
        self.assertEqual(account_pause.held_attempts(self.jobs), [])
        self.assertIsNone(self.published()[2].get("capacity_wait"))
        self.assertEqual(job_observation.job_view(*self.published()[:2])["headline"] == "WAITING", False)
        # Paused again before the next sweep: the same attempt waits again, on the NEW pause's own resume.
        self.pause("pause-again", "claude-team")
        again, = account_pause.held_attempts(self.jobs)
        self.assertEqual(again["wait"]["fixes"], [self.resume_line("pause-again", "claude-team")])
        self.assertEqual(len(account_pause._records(self.jobs, account_pause.WAIT_KIND)), rows)
        # Admitted once resumed: a running attempt is never a wait, also under a later pause.
        self.resume("resume-again", "claude-team")
        self.assertEqual(self.gated("judgment-1")["job_id"], "held")
        self.pause("pause-third", "claude-team")
        self.assertEqual(account_pause.held_attempts(self.jobs), [])
        self.assertIsNone(self.published()[2].get("capacity_wait"))
        # A worker whose mapping is unresolved is held by every pause: its own cause, and U4's plain "no command".
        ghost = dict(reference="claude-ghost", why="no source", fix=None, advice="correct the deployment and restart the stack")
        with self.assertRaises(ContractRefusal):
            self.gated("judgment-2", worker_id="judge-b", accounts=[], unresolved=[ghost])
        unknown, = account_pause.held_attempts(self.jobs)
        self.assertEqual([(one["kind"], one["fix"]) for one in unknown["wait"]["causes"]],
                         [("account-paused", self.resume_line("pause-third", "claude-team")), ("account-unresolved", None)])
        self.assertTrue(unknown["wait"]["causes"][1]["detail"].endswith(
            "so every paused account holds it; no supported command resolves it: correct the deployment and restart the stack"))

    def test_busy_capacity_beside_a_paused_account_names_both_causes_and_the_resume(self):
        """The review's follow-up: a mixed wait (some candidates paused, the
        rest busy) used to say only `Waiting for worker capacity`."""
        from tools import job_observation
        self.pause("pause-team", "claude-team")
        first, second = self.attempt("one"), self.attempt("two")
        self.assertEqual(scheduler.reserve(self.jobs, first)["worker_id"], "impl-c")
        resume = self.resume_line("pause-team", "claude-team")
        wait = scheduler.capacity_wait(self.jobs, second)
        self.assertEqual([(one["kind"], one["reason"], one["fix"]) for one in wait["causes"]],
                         [("capacity", "Waiting for worker capacity", None), ("account-paused", "account claude-team is paused", resume)])
        self.assertEqual(wait["causes"][0]["detail"], "every worker that could take it now and is not paused is busy (impl-c)")
        self.assertEqual((wait["state"], wait["reason"], wait["fixes"]),
                         ("WAITING", "Waiting for worker capacity; account claude-team is paused", [resume]))
        self.assertEqual([one["account"] for one in wait["paused"]], ["claude-team"])
        self.assertNotIn("attempt", wait)
        self.assertEqual(scheduler.capacity_wait(read_snapshot.load(self.jobs, ["two"]), second), wait)
        doc, job, stage = self.published("two")
        self.assertEqual(stage["capacity_wait"], wait)
        view = job_observation.job_view(doc, job)
        self.assertEqual((view["headline"], view["headline_reason"]),
                         ("WAITING", "Waiting for worker capacity; account claude-team is paused"))
        facts = view["phases"][0]["facts"]
        self.assertIn("WAITING: every worker that could take it now and is not paused is busy (impl-c)", facts)
        said = facts.index("WAITING: account claude-team is paused (by fixture.owner at " + fixtures.NOW + ")")
        self.assertEqual(facts[said + 1], job_observation.COMMAND_FACT + resume)
        # An unpaused candidate that is free takes it: nothing waits, and nothing names the pause.
        scheduler.release(self.jobs, first["attempt_id"], "completed")
        self.assertIsNone(scheduler.capacity_wait(self.jobs, second))
        self.assertEqual(scheduler.reserve(self.jobs, second)["worker_id"], "impl-c")
        # With nothing paused, busy capacity keeps its ordinary wording and names no cause.
        self.resume("resume-team", "claude-team")
        third, fourth, fifth = self.attempt("three"), self.attempt("four"), self.attempt("five")
        self.assertEqual([scheduler.reserve(self.jobs, one)["worker_id"] for one in (third, fourth)], ["impl-a", "impl-b"])
        busy = scheduler.capacity_wait(self.jobs, fifth)
        self.assertEqual((busy["reason"], busy.get("causes")), ("Waiting for worker capacity", None))


class RecoveryAnalysts(analysis.ProductionCase):
    """Round 2 (review item 1): a recovery analysis is dispatched outside the
    pool. Over the real failure-analysis pass (`manager.sweep`) with the
    replayed analyst at the provider boundary; the seam's gate is the
    production one's journalled act."""

    def setUp(self):
        super().setUp()
        self.owner = _Owner(self.jobs.authority_uuid, "fixture.owner", "principal:owner", 0, (str(self.root),))
        self.selector = os.path.join(str(self.root), "instance.json")
        self.acts.recovery_analysis.admission_gate = lambda attempt_id, **whose: account_pause.admit_unpooled(
            self.jobs, attempt_id=attempt_id, role="recovery analysis", worker_id="analysis-worker-1",
            accounts=["claude-team"], selector=self.selector, **whose)

    def dispatches(self):
        return self.journal(failure_analysis.DISPATCH_KIND)

    def test_a_paused_account_dispatches_no_new_analysis_and_resume_dispatches_it(self):
        account_pause.pause(self.jobs, self.owner, operation_id="pause-team", account="claude-team", selector=self.selector)
        self.settled()
        for _ in range(2):
            report = self.tick()
            refused = [one for one in report["analysed"] if one["act"] == "dispatch"]
            # The pass publishes a contained refusal as its typed pair only (its own rule); it is asked again next tick.
            self.assertEqual([(one["outcome"], one["detail"]) for one in refused],
                             [("refused", {"category": "refused", "code": "precondition"})])
        # Nothing was ordered and NO dispatch intent was committed: the analysis is still owed, not held.
        self.assertEqual((self.analyst.orders, self.dispatches()), ([], []))
        key = self.only_key()
        self.assertEqual(failure_analysis.recovery_disposition(self.jobs, key), "analysis-intended")
        self.assertEqual(account_pause._records(self.jobs, account_pause.ADMISSION_KIND), [])
        # The refusal itself is a WAIT naming the account and the exact resume command.
        with self.assertRaises(ContractRefusal) as caught:
            self.acts.recovery_analysis.admission_gate(failure_analysis.analysis_attempt_id(key))
        self.assertIn("recovery analysis execution", caught.exception.message)
        self.assertIn("account claude-team is paused (by fixture.owner at ", caught.exception.message)
        self.assertIn("account resume claude-team --instance " + self.selector + " --request-id "
                      + worker_lock.request_id("account", "resume", "claude-team", "pause-team"), caught.exception.message)
        account_pause.resume(self.jobs, self.owner, operation_id="resume-team", account="claude-team", selector=self.selector)
        self.tick()
        self.assertEqual(len(self.analyst.orders), 1)
        self.assertEqual(len(self.dispatches()), 1)
        admitted, = account_pause._records(self.jobs, account_pause.ADMISSION_KIND)
        self.assertEqual((admitted["attempt_id"], admitted["role"]), (self.analyst.orders[0]["attempt_id"], "recovery analysis"))

    def test_an_analysis_already_dispatched_finishes_under_a_later_pause(self):
        self.analyst.in_flight = 2
        self.settled()
        self.tick()
        self.assertEqual(len(self.analyst.orders), 1)
        account_pause.pause(self.jobs, self.owner, operation_id="pause-team", account="claude-team", selector=self.selector)
        key = self.only_key()
        for _ in range(4):
            self.tick()
        # Re-entered and delivered while paused; no second dispatch, no second admission.
        self.assertGreater(len(self.analyst.orders), 1)
        self.assertEqual({one["attempt_id"] for one in self.analyst.orders}, {self.analyst.orders[0]["attempt_id"]})
        self.assertEqual(len(self.dispatches()), 1)
        self.assertEqual(len(account_pause._records(self.jobs, account_pause.ADMISSION_KIND)), 1)
        self.assertEqual(failure_analysis.recovery_disposition(self.jobs, key), "delivered")

    def test_a_paused_analysis_is_waiting_on_its_run_with_the_exact_resume_and_still_expires_to_the_owner(self):
        """Round 3 (rule U3). The pass still publishes a refused dispatch as
        its typed pair; what the Run SHOWS is derived from the pause journal.
        REC-8 is untouched: queue time counts, and at the Job deadline the
        analysis ends as the owner's `analysis-expired` item, paused or not."""
        from baton_v12.job_manager import Unobserved
        from tools import job_observation
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(worker_lock, "selector_of", lambda store: self.selector).start()
        account_pause.pause(self.jobs, self.owner, operation_id="pause-team", account="claude-team", selector=self.selector,
                            reason="weekly limit")
        self.settled()
        for _ in range(3):
            self.assertIn(("dispatch", "refused", "refused"), self.analysed(self.tick()))
        key = self.only_key()
        self.assertEqual(len(account_pause._records(self.jobs, account_pause.WAIT_KIND)), 1)
        held, = account_pause.held_attempts(self.jobs)
        self.assertEqual((held["job_id"], held["stage_id"], held["role"], held["worker_id"], held["attempt_id"]),
                         ("job-a", "job-a/implementation", "recovery analysis", "analysis-worker-1",
                          failure_analysis.analysis_attempt_id(key)))
        resume = ("baton-v12-stack account resume claude-team --instance " + self.selector + " --request-id "
                  + worker_lock.request_id("account", "resume", "claude-team", "pause-team"))

        def shown(**scope):
            doc = status(self.jobs, Unobserved(), observed_at=self.jobs._now(), **scope)
            job = next(one for one in doc["jobs"] if one["job_id"] == "job-a")
            return doc, job, next(one for one in job["stages"] if one["stage_id"] == "job-a/implementation")

        doc, job, stage = shown()
        wait = stage["capacity_wait"]
        self.assertEqual((wait["state"], wait["reason"], wait["fixes"]), ("WAITING", "account claude-team is paused", [resume]))
        self.assertEqual(wait["attempt"], dict(attempt_id=held["attempt_id"], role="recovery analysis", worker_id="analysis-worker-1"))
        self.assertEqual(shown(job_ids=["job-a"])[2]["capacity_wait"], wait)
        view = job_observation.job_view(doc, job)
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", "account claude-team is paused"))
        facts = [fact for phase in view["phases"] for fact in phase["facts"]]
        said = facts.index("WAITING: recovery analysis on worker analysis-worker-1: account claude-team is paused (by "
                           "fixture.owner at " + wait["paused"][0]["at"] + ": weekly limit)")
        self.assertEqual(facts[said + 1], job_observation.COMMAND_FACT + resume)
        # REC-8: the paused analysis reaches its Job deadline and is delivered to the owner; nothing was ordered.
        self.assertEqual(self.analysed(self.tick(analysis.AFTER_DEADLINE)), [("deliver", "delivered", "analysis-expired")])
        item = failure_analysis.owner_item_of(self.jobs, key)
        self.assertEqual(item["outcome"], "analysis-expired")
        self.assertIn("before its analysis was dispatched", item["why"])
        self.assertEqual((self.analyst.orders, self.dispatches()), ([], []))
        # The wait is over because the analysis is no longer owed, though the account is still paused.
        self.assertEqual(sorted(account_pause.state(self.jobs)), ["claude-team"])
        self.assertEqual(account_pause.held_attempts(self.jobs), [])
        self.assertIsNone(shown()[2].get("capacity_wait"))


class RecoveryAnalysisDeliveryHeld(analysis.ProductionCase):
    """Round 4 (rules U2', U4'; review blocker 3). A recovery analysis whose
    DELIVERY the gate refuses after its dispatch intent is committed used to
    read `unknown` (no attempt in the control store) and hold until expiry.
    The refusal is proven non-delivery: the Run shows it, the pass re-enters
    the same execution, and it continues when the mapping is restored.

    Over the real failure-analysis pass. SIMULATED, in production's own
    order: `AnalysisExecution.poll` asks the gate after the dispatch intent
    and BEFORE it starts anything, so the seam here asks it before the
    replayed analyst is ordered; and the worker's mapping, which moves once
    right after the dispatch intent."""

    def setUp(self):
        super().setUp()
        self.owner = _Owner(self.jobs.authority_uuid, "fixture.owner", "principal:owner", 0, (str(self.root),))
        self.selector = os.path.join(str(self.root), "instance.json")
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(worker_lock, "selector_of", lambda store: self.selector).start()
        self.delivers, moving, order = ["claude-team"], [True], self.acts.recovery_analysis.launch

        def gate(attempt_id, **whose):
            return account_pause.admit_unpooled(self.jobs, attempt_id=attempt_id, role="recovery analysis", worker_id="analysis-worker-1",
                                                accounts=list(self.delivers), selector=self.selector, **whose)

        def launch(*, attempt_id, document, intent):
            if moving:
                moving.clear()
                self.delivers[:] = ["codex-solo"]
            gate(attempt_id, job_id=intent["job_id"], stage_id=intent["stage_id"], failure_key=intent["failure_key"])
            return order(attempt_id=attempt_id, document=document, intent=intent)

        self.acts.recovery_analysis.admission_gate = gate
        self.acts.recovery_analysis.launch = launch

    def held(self):
        self.settled()
        self.assertIn(("dispatch", "refused", "refused"), self.analysed(self.tick()))
        key = self.only_key()
        attempt = failure_analysis.analysis_attempt_id(key)
        # The dispatch intent is committed, nothing was ordered, and the control store holds no such attempt.
        self.assertEqual((len(self.journal(failure_analysis.DISPATCH_KIND)), self.analyst.orders), (1, []))
        self.assertEqual(failure_analysis.recovery_disposition(self.jobs, key), "analysis-dispatched")
        self.assertEqual(failure_analysis.reconciled_dispatch(self.jobs, self.control, key)["state"], "unknown")
        self.assertTrue(account_pause.undelivered(self.jobs, attempt))
        return key, attempt

    def test_a_delivery_refused_after_dispatch_is_shown_and_continues_when_the_mapping_is_restored(self):
        from baton_v12.job_manager import Unobserved
        from tools import job_observation
        key, attempt = self.held()
        for _ in range(3):
            # Re-entered on every tick and refused by the gate again: never `held` as an unknown launch.
            self.assertEqual(self.analysed(self.tick()), [("deliver", "refused", "refused")])
        self.assertEqual(self.analyst.orders, [])
        record, = account_pause._records(self.jobs, account_pause.WAIT_KIND)
        self.assertEqual((record["cause"], record["failure_key"], record["delivered"]), ("identity", key, False))
        held, = account_pause.held_attempts(self.jobs)
        self.assertEqual((held["job_id"], held["stage_id"], held["attempt_id"], held["role"]),
                         ("job-a", "job-a/implementation", attempt, "recovery analysis"))
        cause, = held["wait"]["causes"]
        self.assertEqual((cause["kind"], cause["expected"]["accounts"], cause["actual"]["accounts"]),
                         ("account-changed", ["claude-team"], ["codex-solo"]))
        self.assertIn("nothing was delivered (refused before the runtime start)", cause["detail"])
        doc = status(self.jobs, Unobserved(), observed_at=self.jobs._now())
        job = next(one for one in doc["jobs"] if one["job_id"] == "job-a")
        stage = next(one for one in job["stages"] if one["stage_id"] == "job-a/implementation")
        self.assertEqual(stage["capacity_wait"], held["wait"])
        view = job_observation.job_view(doc, job)
        self.assertEqual((view["headline"], view["headline_reason"]),
                         ("WAITING", "worker analysis-worker-1's account mapping changed"))
        # RESTORED: the same attempt is ordered, once, under the one dispatch intent, and its report is delivered.
        self.delivers[:] = ["claude-team"]
        self.tick()
        self.assertEqual([one["attempt_id"] for one in self.analyst.orders], [attempt])
        self.assertEqual([one.get("cause") for one in account_pause._records(self.jobs, account_pause.WAIT_KIND)], ["identity", "cleared"])
        self.assertEqual(account_pause.held_attempts(self.jobs), [])
        for _ in range(3):
            self.tick()
        self.assertEqual(failure_analysis.recovery_disposition(self.jobs, key), "delivered")
        self.assertEqual(failure_analysis.owner_item_of(self.jobs, key)["outcome"], "reported")
        self.assertEqual((len(self.journal(failure_analysis.DISPATCH_KIND)), {one["attempt_id"] for one in self.analyst.orders}),
                         (1, {attempt}))

    def test_a_delivery_held_until_the_job_deadline_expires_to_the_owner_not_as_an_unknown_launch(self):
        """REC-8 is preserved: the held analysis still ends at its Job
        deadline. It ends as `analysis-expired` saying nothing was delivered,
        because that is proven, not as `analysis-unknown-cessation`."""
        key, attempt = self.held()
        self.assertEqual(self.analysed(self.tick()), [("deliver", "refused", "refused")])
        self.assertEqual(self.analysed(self.tick(analysis.AFTER_DEADLINE)), [("deliver", "delivered", "analysis-expired")])
        item = failure_analysis.owner_item_of(self.jobs, key)
        self.assertEqual(item["outcome"], "analysis-expired")
        self.assertIn("delivery was held on its account selection; nothing was delivered", item["why"])
        self.assertEqual(self.analyst.orders, [])
        self.assertEqual(account_pause.held_attempts(self.jobs), [])
        # A dispatch with NO such proof still holds as unknown: a passing gate cleared it before the order.
        self.assertFalse(account_pause.undelivered(self.jobs, "analysis-never-refused"))


class InstalledCommand(_PauseCase):
    """The installed `account pause` / `account resume` against a really
    installed instance: owner authentication, the journal as receipt, refusals
    with real values, and nothing outside the Job store changes. The account's
    broker root DOES NOT EXIST, so no step can have read or written it."""

    def test_pause_and_resume_through_the_installed_command_touch_only_the_job_store(self):
        from baton_v12.job_manager import JobStore
        from tests.tools import test_cli_help as cli
        from tests.tools import test_connected_creation
        from tools import account_command, admission_control, broker_custody, credential_broker, instance, stack_command
        self.naming.stop()  # the installed store names its own instance
        fixture = test_connected_creation.ConnectedCreationCase("setUp")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.installed()
        jobs = JobStore.open(fixture.owned["job_store"], authority_uuid=fixture.owned["authority_uuid"],
                             incarnation="pause-fixture", clock=lambda: fixtures.NOW)
        document = pool()
        scheduler.activate_pool(jobs, document, pools.principals(document))
        jobs.close()
        selector = instance.layout(fixture.state)["instance"]
        store = os.path.realpath(fixture.owned["job_store"])
        # A FAKE broker root that is never created: the registry only names it.
        root = Path(self.root, "fake-broker")
        registry = Path(instance.layout(fixture.state)["destination"], "config", account_command.REGISTRY)
        registry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        account_command._publish_private(registry, {
            "schema": "baton.user-credential-sources/1", "broker_root": str(root),
            "sources": [account_command._entry(root, "claude-team"), account_command._entry(root, "codex-solo")]})
        # Round 2: a fresh pause resolves every configured worker's canonical account.
        configured(instance.read(selector)["deployment"], registry,
                   {"impl-a": "claude-team", "review-a": "codex-solo", "integ-a": "codex-solo"})

        def tree():
            seen = {}
            for top in {fixture.state, fixture.root}:
                for base, _, names in os.walk(top):
                    for name in names:
                        path = os.path.join(base, name)
                        if (not os.path.realpath(path).startswith(store) and os.path.isfile(path)
                                and not name.endswith(("-wal", "-shm"))):
                            seen[path] = Path(path).read_bytes()
            return seen

        def run(*argv):
            out, err = io.StringIO(), io.StringIO()
            import contextlib
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = stack_command.cli(["account", *argv])
            return code, out.getvalue() + err.getvalue()

        def forbidden(*args, **kwargs):
            raise AssertionError("a pause must never reach the broker root, its contract or the custody guard")

        before = tree()
        env = {"BATON_BROKER_ROOT": str(root), "BATON_INSTANCES_ROOT": str(Path(self.root, "no-instances"))}
        with mock.patch.dict(os.environ, env), mock.patch.object(credential_broker, "check_contract", forbidden), \
                mock.patch.object(broker_custody, "custody_faults", forbidden):
            # Refusals name a runnable command with the operator's own values.
            code, said = run("pause", "codex-absent", "--instance", selector, "--request-id", "p-0")
            self.assertEqual(code, 2, said)
            self.assertIn("codex-absent is not registered with this instance", said)
            self.assertIn("`baton-v12-stack account list --instance " + selector + "`", said)
            code, said = run("pause", "claude-team", "--instance", selector)
            self.assertEqual(code, 2, said)
            self.assertIn("--request-id", said)
            code, said = run("pause", "claude-team", "--instance", selector, "--reason", "conserve it", "--request-id", "p-1")
            self.assertEqual(code, 0, said)
            resume = shlex.join(["baton-v12-stack", "account", "resume", "claude-team", "--instance", selector, "--request-id",
                                 worker_lock.request_id("account", "resume", "claude-team", "p-1")])
            self.assertIn("[claude-team] paused for this instance at ", said)
            self.assertIn(" by baton.slaw (conserve it); workers: impl-a, impl-b", said)
            self.assertIn("0 running attempt(s) finish normally", said)
            self.assertIn("the broker root and other instances are untouched; resume with `" + resume + "`", said)
            self.assertEqual(cli.invocation_problems(shlex.split(resume)[1:], cli.installed_leaves()), [])
            # The same id and arguments: the original answer, nothing new recorded.
            code, again = run("pause", "claude-team", "--instance", selector, "--reason", "conserve it", "--request-id", "p-1")
            self.assertEqual(code, 0, again)
            self.assertEqual(again, said + "replayed request p-1; nothing was changed\n")
            # The same id with other arguments is a different act and names its own command.
            code, other = run("pause", "claude-team", "--instance", selector, "--reason", "other words", "--request-id", "p-1")
            self.assertEqual(code, 2)
            words = shlex.split(other[other.index("`") + 1:other.rindex("`")])
            self.assertEqual(words[:-1], ["baton-v12-stack", "account", "pause", "claude-team", "--instance", selector,
                                          "--reason", "other words", "--request-id"])
            self.assertNotEqual(words[-1], "p-1")
            # A second pause changes nothing and still names the way back.
            code, twice = run("pause", "claude-team", "--instance", selector, "--request-id", "p-2")
            self.assertEqual(code, 0, twice)
            self.assertIn("[claude-team] already PAUSED for this instance since ", twice)
            self.assertIn("nothing changed; resume with `" + resume + "`", twice)
        # Durable: a fresh process (a new store handle) reads the pause and the scheduler honours it.
        jobs = JobStore.open(fixture.owned["job_store"], authority_uuid=fixture.owned["authority_uuid"],
                             incarnation="pause-read", clock=lambda: fixtures.NOW)
        try:
            record = account_pause.state(jobs)["claude-team"]
            self.assertEqual((record["actor"]["participant"], record["reason"], record["operation_id"]),
                             ("baton.slaw", "conserve it", "p-1"))
            self.assertTrue(record["at"])
            self.assertEqual(sorted(account_pause.applying(jobs)), ["impl-a", "impl-b"])
            # The store knows its installed instance, so the scheduler prints the same command.
            self.assertEqual(account_pause.report(jobs)["accounts"][0]["resume"], resume)
        finally:
            jobs.close()
        # The installed status read (the document the TUI and `pool drain-status` share) publishes it.
        out = io.StringIO()
        self.assertEqual(admission_control.main(["--instance", selector], stream=out, command="drain-status"), 0, out.getvalue())
        seen = json.loads(out.getvalue())
        self.assertEqual([(one["account"], one["actor"], one["workers"], one["resume"]) for one in seen["paused_accounts"]],
                         [("claude-team", "baton.slaw", ["impl-a", "impl-b"], resume)])
        self.assertEqual({one["worker_id"]: [held["account"] for held in one["paused"]] for one in seen["workers"]},
                         {"impl-a": ["claude-team"], "impl-b": ["claude-team"], "impl-c": [], "review-a": []})
        with mock.patch.dict(os.environ, env), mock.patch.object(credential_broker, "check_contract", forbidden), \
                mock.patch.object(broker_custody, "custody_faults", forbidden):
            code, said = run(*shlex.split(resume)[2:])
            self.assertEqual(code, 0, said)
            self.assertIn("[claude-team] resumed for this instance at ", said)
            self.assertIn("workers: impl-a, impl-b take new attempts again", said)
            code, said = run("resume", "claude-team", "--instance", selector, "--request-id", "r-2")
            self.assertEqual(code, 0, said)
            self.assertIn("[claude-team] is not paused for this instance; nothing changed", said)
        after = tree()
        self.assertEqual(sorted(set(after) ^ set(before)), [])
        self.assertEqual(sorted(path for path in after if after[path] != before[path]), [])
        self.assertFalse(root.exists())


class InstalledRoundTwo(_PauseCase):
    """Round 2, through the installed `account` command on a really installed
    instance (owner authentication, real registry and deployment documents).
    The broker root is a path that DOES NOT EXIST and every broker owner is
    forbidden, so nothing here can have read or written an account."""

    def install(self, sources, references, workers):
        from baton_v12.job_manager import JobStore
        from tests.tools import test_connected_creation
        from tools import account_command, instance
        self.naming.stop()  # the installed store names its own instance
        fixture = test_connected_creation.ConnectedCreationCase("setUp")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.installed()
        jobs = JobStore.open(fixture.owned["job_store"], authority_uuid=fixture.owned["authority_uuid"],
                             incarnation="pause-fixture", clock=lambda: fixtures.NOW)
        document = pools.pool(workers=workers)
        scheduler.activate_pool(jobs, document, pools.principals(document))
        jobs.close()
        self.fixture, self.selector = fixture, instance.layout(fixture.state)["instance"]
        self.broker = Path(self.root, "fake-broker")
        self.registry = Path(instance.layout(fixture.state)["destination"], "config", account_command.REGISTRY)
        self.registry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        account_command._publish_private(self.registry, {
            "schema": "baton.user-credential-sources/1", "broker_root": str(self.broker),
            "sources": [dict(account_command._entry(self.broker, account), reference=reference)
                        for reference, account in sources.items()]})
        self.deployment = instance.read(self.selector)["deployment"]
        configured(self.deployment, self.registry, references)

    def run_account(self, *argv):
        import contextlib
        from tools import broker_custody, credential_broker, stack_command

        def forbidden(*args, **kwargs):
            raise AssertionError("this request must never reach the broker root, its contract or the custody guard")

        out, err = io.StringIO(), io.StringIO()
        env = {"BATON_BROKER_ROOT": str(self.broker), "BATON_INSTANCES_ROOT": str(Path(self.root, "no-instances"))}
        with mock.patch.dict(os.environ, env), mock.patch.object(credential_broker, "check_contract", forbidden), \
                mock.patch.object(broker_custody, "custody_faults", forbidden), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(["account", *argv, "--instance", self.selector])
        return code, out.getvalue() + err.getvalue()

    def reading(self):
        from baton_v12.job_manager import JobStore
        jobs = JobStore.open_readonly(self.fixture.owned["job_store"], authority_uuid=self.fixture.owned["authority_uuid"],
                                      incarnation="pause-read", clock=lambda: fixtures.NOW)
        self.addCleanup(jobs.close)
        return jobs

    def test_a_fresh_pause_freezes_alias_and_legacy_identities_and_refuses_an_unresolved_mapping(self):
        """Review item 2. impl-a is a LEGACY worker (no provider contract, so
        no pool identity) that names the account by an ALIAS; review-a names
        a reference the registry does not hold."""
        from tests.tools import test_cli_help as cli
        legacy = pools.worker("impl-a", "implementation", "baton.impl-a", ["implementation"])
        self.assertNotIn("identity", legacy)
        self.install({"team-alias": "claude-team", "codex-solo": "codex-solo"},
                     {"impl-a": "team-alias", "review-a": "claude-ghost", "integ-a": "codex-solo"},
                     [legacy, identified("impl-c", "implementation", ["implementation"], "codex-solo"),
                      identified("review-a", "review", ["review"], "codex-solo")])
        code, said = self.run_account("pause", "claude-team", "--request-id", "p-1")
        self.assertEqual(code, 2, said)
        self.assertIn("1 credential mapping does not resolve to a broker account, so a worker could deliver claude-team "
                      "and escape the pause: worker review-a maps credential reference 'claude-ghost' (the registry", said)
        self.assertIn("Nothing was changed.", said)
        fix = shlex.split(said[said.index("register it with `") + len("register it with `"):].split("`")[0])
        self.assertEqual(fix[:6], ["baton-v12-stack", "account", "add", "claude-ghost", "--instance", self.selector])
        self.assertEqual(cli.invocation_problems(fix[1:], cli.installed_leaves()), [])
        self.assertIn("Then rerun `baton-v12-stack account pause claude-team --instance " + self.selector + " --request-id p-1`", said)
        jobs = self.reading()
        self.assertEqual((account_pause.state(jobs), account_pause.identities(jobs)), ({}, {}))
        jobs.close()
        # The mapping is corrected; the same request now pauses, and holds the alias-named legacy worker.
        configured(self.deployment, self.registry, {"review-a": "codex-solo"})
        code, said = self.run_account("pause", "claude-team", "--request-id", "p-1")
        self.assertEqual(code, 0, said)
        self.assertIn("[claude-team] paused for this instance at ", said)
        self.assertIn("; workers: impl-a\n", said)
        jobs = self.reading()
        self.assertEqual(account_pause.identities(jobs), {"impl-a": dict(accounts=["claude-team"], unresolved=[]),
                                                          "review-a": dict(accounts=["codex-solo"], unresolved=[]),
                                                          "integ-a": dict(accounts=["codex-solo"], unresolved=[])})
        self.assertEqual(sorted(account_pause.applying(jobs)), ["impl-a"])
        self.assertEqual(account_pause._records(jobs, account_pause.IDENTITIES_KIND)[0]["source"], "account pause")

    def test_request_ids_are_one_namespace_and_registry_damage_blocks_neither_resume_nor_replay(self):
        """Review item 5."""
        from tools import account_command
        self.install({"claude-team": "claude-team", "codex-solo": "codex-solo"},
                     {"impl-a": "claude-team", "review-a": "codex-solo", "integ-a": "codex-solo"}, pool()["workers"])
        # An id a file-receipt verb already used (`account add` keeps its receipt in a file) is not a pause's to reuse.
        selection = dict(verb="add", instance=self.selector, accounts=["codex-solo"], broker_root=None)
        account_command.Receipts(account_command.Selected(self.selector), "f-1", selection).keep(0, ["[codex-solo] added"])
        for argv in (("pause", "claude-team"), ("resume", "claude-team")):
            code, said = self.run_account(*argv, "--request-id", "f-1")
            self.assertEqual(code, 2, said)
            self.assertIn("request 'f-1' already names `account add`; this " + argv[0] + " needs its own id: rerun as `", said)
            words = shlex.split(said[said.index("rerun as `") + len("rerun as `"):].split("`")[0])
            self.assertEqual(words[:-1], ["baton-v12-stack", "account", *argv, "--instance", self.selector, "--request-id"])
            self.assertNotEqual(words[-1], "f-1")
        jobs = self.reading()
        self.assertEqual(account_pause.state(jobs), {})
        self.assertIsNone(jobs.operation_record("f-1"))
        jobs.close()
        code, paused = self.run_account("pause", "claude-team", "--reason", "conserve it", "--request-id", "p-1")
        self.assertEqual(code, 0, paused)
        # And the other way: the journalled id is refused by a file-receipt verb before it reads the broker.
        code, said = self.run_account("remove", "claude-team", "--request-id", "p-1")
        self.assertEqual(code, 2, said)
        self.assertIn("request 'p-1' is already recorded in this instance's Job store journal (account.pause-control)", said)
        # REGISTRY DAMAGE: only a FRESH pause reads the registry.
        self.registry.write_bytes(b"{ not one JSON document")
        code, said = self.run_account("pause", "codex-solo", "--request-id", "p-2")
        self.assertEqual(code, 2, said)
        self.assertIn("is not one JSON document", said)
        code, again = self.run_account("pause", "claude-team", "--reason", "conserve it", "--request-id", "p-1")
        self.assertEqual((code, again), (0, paused + "replayed request p-1; nothing was changed\n"))
        code, said = self.run_account("resume", "claude-team", "--request-id", "r-1")
        self.assertEqual(code, 0, said)
        self.assertIn("[claude-team] resumed for this instance at ", said)
        code, again = self.run_account("resume", "claude-team", "--request-id", "r-1")
        self.assertEqual((code, again), (0, said + "replayed request r-1; nothing was changed\n"))
        jobs = self.reading()
        self.assertEqual(account_pause.state(jobs), {})

