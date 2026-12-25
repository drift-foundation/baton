"""Wait-state fixtures: real stores/scheduler/publication, simulated provider boundary."""
import copy
import json
import subprocess
from pathlib import Path

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import projection, scheduler, status
from baton_v12.job_manager import manager, read_snapshot
from tests.job_manager import fixtures, test_scheduling as scheduling
from tests.tools import test_job_tui as tui, test_native_handoffs as native
from tools import job_observation, job_tui, job_viewer, stack


class _Terminal:
    """The curses attributes `paint` uses."""
    A_NORMAL, A_REVERSE, A_BLINK, A_BOLD, A_UNDERLINE = 0, 1, 2, 4, 8
    error = RuntimeError


class _Window:
    """A curses window capture: `addnstr` writes at most n code points and,
    like curses, may not put more than the window's cells on one row."""

    def __init__(self, rows, columns):
        self.columns = columns
        self.rows = [""] * rows

    def erase(self):
        self.rows = [""] * len(self.rows)

    def addnstr(self, row, column, text, n, attribute):
        written = text[:n]
        if job_tui.cells(written) > self.columns:
            raise AssertionError("more cells than the window row holds: " + written)
        self.rows[row] = written

    def addstr(self, row, column, text, attribute):
        pass

    def refresh(self):
        pass


class WaitStates(scheduling.PoolCase, tui.Case):
    def publish(self, doc):
        settings = {"BATON_V12_JOB_STORE": self.job_path,
                    "BATON_V12_CONTROL_STORE": self.control_path,
                    "BATON_V12_AUTHORITY_UUID": fixtures.UUID}
        def manager_status(argv, **kwargs):
            self.assertIn("status", argv)
            return subprocess.CompletedProcess(argv, 0, json.dumps(doc), "")
        self.assertTrue(stack.publish_once(self.root, settings, runner=manager_status))
        published = json.loads(stack.snapshot_path(self.root).read_bytes())
        self.assertEqual(published["jobs"], doc["jobs"])
        return published

    def surfaces(self, doc, job_id, headline, reason, detail):
        published = self.publish(doc)
        before = copy.deepcopy(published)
        session = tui.Case.session(self, published)
        self.addCleanup(session.close)
        tui.read(session)
        while session.state.job_id != job_id:
            session.key("down")
        # 0AF (owner 2026-12-24): the row says only its status words; the reason is the indented sub-row under it.
        index, under = tui.Case.selected_rows(self, session, 180)
        self.assertIn(headline, index)
        self.assertNotIn(reason, index)
        self.assertIn(reason, under)
        # The reason must also fit the ordinary index width.
        self.assertIn(reason, tui.Case.selected_rows(self, session, 100)[1])
        session.key("open")
        detail_text = self.text(session, rows=160, columns=220)
        for word in detail:
            self.assertIn(word, detail_text)
        snapshot = job_viewer.Snapshot(published, received_at=0)
        text = "\n".join(job_viewer.render_list(snapshot, now=0, wall_now=tui.EPOCH))
        listed = text.splitlines()
        # The Job's own row: its ID is a whole token of the row's first field (an ID like `B` is in every "JOB " prefix).
        at, = [index for index, line in enumerate(listed) if line.startswith("JOB ")
               and job_id in [token.strip("()") for token in line.split("|")[0].split()[1:]]]
        self.assertIn(headline, listed[at])
        # 0AF/0AO (model and view): the JOB line carries the status words; the reason is said under it, before "Run
        # age"; and through the next JOB row or the end, no line saying it is an identical repeat (indentation aside).
        age = next(index for index in range(at + 1, len(listed)) if listed[index].startswith("  Run age "))
        end = next((index for index in range(at + 1, len(listed)) if listed[index].startswith("JOB ")), len(listed))
        self.assertNotIn(reason, listed[at])
        self.assertTrue(any(reason in line for line in listed[at + 1:age]), listed[at:age])
        said = [line.strip() for line in listed[at + 1:end] if reason in line]
        self.assertEqual(len(said), len(set(said)), said)
        for word in detail:
            self.assertIn(word, text)
        self.assertEqual(published, before)
        return published

    def capacity_fixture(self):
        self.activate(scheduling.pool(workers=[scheduling.worker("one", "review", "baton.review", ["review"])]))
        first, second = self.attempts([
            fixtures.job("busy", stages=[fixtures.stage("review", "work:busy")]),
            fixtures.job("waiting", stages=[fixtures.stage("review", "work:waiting")])])
        scheduler.reserve(self.jobs, first)
        return first, second

    def test_capacity_wait_in_status_publisher_and_tui_then_release(self):
        first, second = self.capacity_fixture()
        # An actual failed reservation supplies the live deferral, not a text classifier.
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, second)
        manager._defer(self.jobs, dict(second, act="admit"), dict(category=caught.exception.category,
            code=caught.exception.code, message=caught.exception.message))
        before = self.jobs._connection.total_changes
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        stage = doc["jobs"][1]["stages"][0]
        self.assertEqual(stage["state"], "queued")
        self.assertEqual(stage["capacity_wait"]["state"], "WAITING")
        self.assertTrue(stage["deferral"][0]["outstanding"])
        self.surfaces(doc, "waiting", "WAITING", "admit:", ["WAITING", "Deferral: admit:", caught.exception.message])
        scoped = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW, job_ids=["waiting"])
        self.assertEqual(scoped["jobs"][0]["stages"][0]["capacity_wait"], stage["capacity_wait"])
        self.assertEqual(self.jobs._connection.total_changes, before)
        # Fixture settlement: changing the actual allocation, without clearing the
        # old deferral, proves diagnostic text cannot keep the WAITING state alive.
        self.jobs._connection.execute("UPDATE stage_allocations SET allocation_state='released', release_reason='fixture-settled', released_at=? WHERE assignment_id=?", (fixtures.NOW, first["attempt_id"]))
        fresh = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        job = next(job for job in fresh["jobs"] if job["job_id"] == "waiting")
        self.assertIsNone(job["stages"][0]["capacity_wait"])
        self.assertEqual(job_observation.job_view(fresh, job)["headline"], "QUEUED")

    def test_capacity_eligibility_and_recovery_are_not_guessed_from_prose(self):
        first, second = self.capacity_fixture()
        for source in (self.jobs, read_snapshot.load(self.jobs, ["waiting"])):
            self.assertEqual(scheduler.capacity_wait(source, second)["state"], "WAITING")
        self.jobs._connection.execute("UPDATE stage_allocations SET allocation_state='recovery-required', recovery_required_at=? WHERE assignment_id=?", (fixtures.NOW, first["attempt_id"],))
        self.assertIsNone(scheduler.capacity_wait(read_snapshot.load(self.jobs), second))
        self.assertIsNone(scheduler.capacity_wait(self.jobs, dict(second, profile_digest="sha256:" + "f" * 64)))
        doc = tui.document(tui.queued_job("plain"))
        doc["jobs"][0]["stages"][0]["deferral"] = [dict(outstanding=True, act="admit", message="every capacity is reserved", attempt_id="other", episode=0)]
        self.assertEqual(tui.seen(doc, "plain")["headline"], "QUEUED")

    def test_live_deferral_in_all_surfaces_and_settled_history_not_on_index(self):
        doc = tui.document(tui.running_job("live"))
        stage = doc["jobs"][0]["stages"][0]
        stage["deferral"] = [dict(outstanding=True, act="exchange", message="provider acknowledgement pending",
                                  attempt_id=stage["attempt_id"], episode=1),
                             dict(outstanding=False, act="admit", message="old capacity refusal", attempt_id="old", episode=0)]
        self.surfaces(doc, "live", "PROGRESS", "exchange: provider acknowledgement pending",
                      ["Deferral: exchange: provider acknowledgement pending"])
        view = tui.seen(doc, "live")
        self.assertNotIn("old capacity refusal", json.dumps(view))
        stage["deferral"][0]["outstanding"] = False
        self.assertEqual(job_observation.index_reason(tui.seen(doc, "live")), "")
        stage["deferral"] = [dict(outstanding=True, act="conclude", message="prior ending needs settlement", attempt_id="older", episode=0)]
        self.assertIn("older", "\n".join(tui.seen(doc, "live")["phases"][0]["facts"]))

    def test_answered_manual_request_names_owner_start_and_command(self):
        # Current implementation was admitted before takeover: its old gate is
        # open, but the next invocation is not authorized by that old admission.
        implementation = dict(stage=dict(job_id="00N"), state="awaiting-answer", manual_takeover={"operation_id": "take"},
                              handoff={"message_id": "finding-request"}, continuation=None)
        review = dict(stage=dict(job_id="00N"), state="answered", answer={"request_id": "finding-request", "disposition": "answer"})
        entries = {"implementation": implementation, "review": review}
        self.assertTrue(projection._owner_start_after_answer(implementation, entries))
        job = tui.queued_job("00N")
        job["control_mode"] = "MANUAL"
        job["stages"][0].update(state="awaiting-answer", owner_start_required=projection._owner_start_after_answer(implementation, entries))
        job["stages"].append(dict(stage_id="00N/review", kind="review", state="answered", gates=[], episodes=[]))
        command = "run start-phase 00N --instance <instance> --phase implementation"
        self.surfaces(tui.document(job), "00N", "DECISION", "Owner Start required", ["Owner Start required", command])
        for changed in (dict(review, answer=dict(request_id="another", disposition="answer")),
                        dict(review, answer=dict(request_id="finding-request", disposition="escalate"))):
            self.assertFalse(projection._owner_start_after_answer(implementation, dict(entries, review=changed)))
        for changed in (dict(implementation, manual_takeover=None), dict(implementation, owner_start_pending=[{}]),
                        dict(implementation, continuation={"message_id": "continued"})):
            self.assertFalse(projection._owner_start_after_answer(changed, dict(entries, implementation=changed)))
        job["stages"][0]["owner_start_pending"] = [{}]
        self.assertEqual(job_observation.decision_actions(job, tui.seen(tui.document(job), "00N")["phases"]), [])


class AnsweredManualJob(native.HandoffJobCase, tui.Case):
    publish = WaitStates.publish
    surfaces = WaitStates.surfaces

    def test_real_finding_answer_waits_for_owner_start_in_all_surfaces(self):
        import os
        from baton_v12 import native_handoff
        from baton_v12.job_manager import manual_takeover, sweep
        held = self.answered(self.yielded(native_handoff.FINDING_KIND))
        authority = self.authority()
        authority.grant_capability(native.OWNER, "start-phase", scope=authority.project_work(self.work)["scope"])
        manual_takeover.take(held.job, authority, "job-a", operation_id="manual-after-answer", actor=dict(
            authority_uuid=authority.authority_uuid, participant=native.OWNER,
            principal=authority.principal_of(native.OWNER), uid=os.getuid()))
        for _ in range(8):
            sweep(held.job, held.composed, now=fixtures.NOW)
        doc = status(held.job, held.composed, observed_at=tui.NOW)
        self.assertEqual(doc["jobs"][0]["control_mode"], "MANUAL")
        request, answer = self.messages()
        self.assertEqual(request["kind"], native_handoff.FINDING_KIND)
        self.assertEqual(answer["reply_to"], request["message_id"])
        command = "run start-phase job-a --instance <instance> --phase implementation"
        self.surfaces(doc, "job-a", "DECISION", "Owner Start required", ["Owner Start required", command])


class ImpossibleAdmission(scheduling.PoolCase, tui.Case):
    """05B (owner 2026-12-16): QUEUED means waiting for a resource that can
    become available. A ready phase the frozen filters leave no worker for is
    an owner DECISION naming the filter and the exits, in every surface."""
    publish = WaitStates.publish
    surfaces = WaitStates.surfaces

    def pool_of(self, reviewers):
        workers = [dict(scheduling.worker("impl-claude", "implementation", "baton.impl-claude", ["implementation"]),
                        provider="claude", profile_name="implementation-claude")]
        for worker_id, provider in reviewers:
            workers.append(dict(scheduling.worker(worker_id, "review", "baton." + worker_id, ["review"]),
                                provider=provider, profile_name="review-" + provider))
        return scheduling.pool(workers=workers)

    def shape(self, review_profiles=("review-claude",), reviewers=(("review-claude", "claude"), ("review-codex-1", "codex"),
                                                                   ("review-codex-2", "codex")), job_id="04D", extra=()):
        """The 04D shape: implementation done on Claude, review frozen to a Claude
        profile with required provider diversity, codex reviewers in the pool."""
        self.activate(self.pool_of(reviewers))
        review = fixtures.stage("review", "work:" + job_id, profile_name=review_profiles[0])
        review["eligible_profiles"] = [dict(profile_name=name, profile_digest=review["profile_digest"]) for name in review_profiles]
        review["provider_diversity"] = "required"
        jobs = [fixtures.job(job_id, stages=[fixtures.stage("implementation", "work:" + job_id, profile_name="implementation-claude"), review]),
                *extra]
        fixtures.admitted_submit(self.jobs, fixtures.submission(jobs=jobs))
        implementation = self.attempting(self.jobs, job_id + "/implementation")
        done = scheduler.reserve(self.jobs, implementation)
        self.assertEqual(done["worker_id"], "impl-claude")
        scheduler.release(self.jobs, implementation["attempt_id"], "completed")
        return self.attempting(self.jobs, job_id + "/review")

    def stage_of(self, doc, job_id, kind="review"):
        job = next(one for one in doc["jobs"] if one["job_id"] == job_id)
        return next(stage for stage in job["stages"] if stage["kind"] == kind)

    def test_stored_04d_shape_is_a_decision_with_cause_and_fix_in_every_surface(self):
        review = self.shape()
        # The deferral 04D carries from before this build, verbatim: the
        # classification is derived on read, not from this prose.
        manager._defer(self.jobs, dict(review, act="admit"), dict(category="refused", code="precondition",
                       message="bound worker or required independent provider unavailable"))
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        stage = self.stage_of(doc, "04D")
        self.assertEqual(stage["state"], "queued")
        self.assertIsNone(stage["capacity_wait"])
        impossible = stage["admission_impossible"]
        self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "provider-diversity"))
        self.assertIn("implementer runs vendor anthropic", impossible["cause"])
        self.assertIn("(review-claude) runs vendor anthropic", impossible["cause"])
        view = tui.seen(doc, "04D")
        self.assertEqual(view["headline"], "DECISION")
        self.assertIn("Cannot be admitted as frozen: provider diversity is required", view["headline_reason"])
        self.assertNotIn("QUEUED", json.dumps(view))
        phase = next(one for one in view["phases"] if one["kind"] == "review")
        self.assertEqual(phase["row_position"], "DECISION; cannot be admitted as frozen")
        self.assertNotIn("admission unknown", phase["position"])
        row = job_observation.shared_job_view(doc, dict(job_word="ACTIVE", acting_run=doc["jobs"][0], observation_state="available"))
        self.assertEqual(row["run_word"], "DECISION")
        commands = [action["command"] for action in row["next_actions"]]
        self.assertTrue(any(command.startswith("job cancel work:04D --reason <reason>")
                            and "; job create --project <project>" in command and "--review-profile <profile-of-another-provider> --template <template> --schedule" in command
                            for command in commands), commands)
        self.assertIn("--provider-diversity preferred in place of --review-profile", view["headline_reason"])
        self.assertIn("replace-run reuses this Run's frozen selection", view["headline_reason"])
        self.surfaces(doc, "04D", "DECISION", "never admitted: no other-provider worker",
                      ["Cannot be admitted as frozen", "implementer runs vendor anthropic", "job cancel work:04D", "job create --project <project>", "--review-profile"])
        # The scheduler's own refusal now says the same, not the conflated text.
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, review)
        self.assertIn("can never be admitted as frozen", caught.exception.message)
        self.assertFalse(caught.exception.durable)

    def test_transient_busy_reviewer_waits_and_then_is_queued(self):
        busy = [fixtures.job(name, stages=[fixtures.stage("review", "work:" + name, profile_name="review-codex")]) for name in ("busy-1", "busy-2")]
        review = self.shape(review_profiles=("review-codex",), extra=busy)
        held = [scheduler.reserve(self.jobs, self.attempting(self.jobs, name + "/review")) for name in ("busy-1", "busy-2")]
        self.assertEqual({one["worker_id"] for one in held}, {"review-codex-1", "review-codex-2"})
        # Eligible codex reviewers exist and are only busy: a wait, never a decision.
        self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, review)
        self.assertIn("every effective worker/principal capacity is reserved", caught.exception.message)
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        stage = self.stage_of(doc, "04D")
        self.assertEqual(stage["capacity_wait"]["state"], "WAITING")
        self.assertNotIn("admission_impossible", stage)
        self.assertEqual(tui.seen(doc, "04D")["headline"], "WAITING")
        run = next(one for one in doc["jobs"] if one["job_id"] == "04D")
        # The Run word no longer falls through to QUEUED for a capacity wait.
        self.assertEqual(job_observation.shared_job_view(doc, dict(job_word="ACTIVE", acting_run=run, observation_state="available"))["run_word"], "WAITING")
        scheduler.release(self.jobs, held[0]["assignment_id"], "completed")
        fresh = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertNotIn("admission_impossible", self.stage_of(fresh, "04D"))
        self.assertEqual(tui.seen(fresh, "04D")["headline"], "QUEUED")

    def test_mixed_provider_profiles_admit_the_other_provider(self):
        review = self.shape(review_profiles=("review-claude", "review-codex"))
        self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
        self.assertIn(scheduler.reserve(self.jobs, review)["worker_id"], ("review-codex-1", "review-codex-2"))

    def test_only_eligible_reviewer_removed_from_the_pool_is_a_decision(self):
        # Its account cannot be removed while a worker delivers it, so removal
        # means `pool remove-worker` first: a new generation without it. No
        # worker exists that could free up, so this is not QUEUED.
        review = self.shape(review_profiles=("review-codex",), reviewers=(("review-claude", "claude"), ("review-codex-1", "codex")))
        self.activate(self.pool_of((("review-claude", "claude"),)))
        impossible = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(impossible["filter"], "profile")
        self.assertIn("no review worker in the active pool carries its frozen profile (review-codex)", impossible["cause"])
        self.assertTrue(impossible["fixes"][0].startswith("pool add-worker"))
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertEqual(tui.seen(doc, "04D")["headline"], "DECISION")

    def test_only_eligible_reviewer_closed_or_retired_is_a_decision(self):
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import admission_drain
        from unittest import mock
        review = self.shape(review_profiles=("review-codex",), reviewers=(("review-claude", "claude"), ("review-codex-1", "codex")))
        owner = _Owner(fixtures.UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        admission_drain.close_worker(self.jobs, owner, operation_id="close", worker_id="review-codex-1", reason="maintenance")
        impossible = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(impossible["filter"], "closed-workers")
        self.assertTrue(impossible["fixes"][0].startswith("pool reopen-worker review-codex-1 --instance <instance>"))
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertEqual(tui.seen(doc, "04D")["headline"], "DECISION")
        # Retirement is permanent (it needs closure first): no reopen is offered.
        state = admission_drain.worker_state
        with mock.patch.object(admission_drain, "worker_state", lambda store, worker: dict(state(store, worker), retired=True)):
            retired = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(retired["filter"], "retired-workers")
        self.assertFalse(any("reopen" in fix for fix in retired["fixes"]))

    def test_only_eligible_reviewer_locked_is_a_decision_naming_the_unlock_in_every_surface(self):
        """02Y: a locked worker takes no new admission; when only locked
        workers fit, the Run is a DECISION naming the lock and its unlock."""
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import worker_lock
        review = self.shape(review_profiles=("review-codex",), reviewers=(("review-claude", "claude"), ("review-codex-1", "codex")))
        import shlex
        from unittest import mock
        from tests.tools import test_cli_help as cli
        owner = _Owner(fixtures.UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        # 02Y R2: a valid path with Unicode, a backslash and a space reaches every surface VERBATIM.
        selector = str(self.root) + "/zażółć \\ dir/instance.json"
        with mock.patch.object(worker_lock, "selector_of", lambda store: selector):
            worker_lock.lock(self.jobs, owner, operation_id="lock", worker_id="review-codex-1", reason="codex weekly limit")
            impossible = scheduler.admission_impossible(self.jobs, review)
            doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertEqual(impossible["filter"], "locked-workers")
        unlock = shlex.join(["baton-v12-stack", "pool", "unlock", "review-codex-1", "--instance", selector, "--request-id",
                             worker_lock.request_id("pool", "unlock", "review-codex-1", "lock")])
        self.assertEqual(impossible["fixes"], [unlock])
        # The printed fix is what the installed parsers take, as written.
        self.assertEqual(cli.invocation_problems(shlex.split(unlock)[1:], cli.installed_leaves()), [])
        self.assertEqual(shlex.split(unlock)[shlex.split(unlock).index("--instance") + 1], selector)
        self.assertNotIn("QUEUED", json.dumps(tui.seen(doc, "04D")))
        self.surfaces(doc, "04D", "DECISION", "eligible workers locked",
                      ["review-codex-1 locked: codex weekly limit", unlock])
        worker_lock.unlock(self.jobs, owner, operation_id="unlock", worker_id="review-codex-1")
        self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-codex-1")

    def test_each_alternative_fix_is_its_own_line_in_every_surface(self):
        """02Y R2: alternatives are never joined into one pasteable line (no
        `;` or `|` between two acts); each is shown and numbered separately."""
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import worker_lock
        from unittest import mock
        review = self.shape(review_profiles=("review-codex",))
        owner = _Owner(fixtures.UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        selector = str(self.root) + "/instance.json"
        with mock.patch.object(worker_lock, "selector_of", lambda store: selector):
            worker_lock.lock(self.jobs, owner, operation_id="lock-1", worker_id="review-codex-1", reason="limit one")
            worker_lock.lock(self.jobs, owner, operation_id="lock-2", worker_id="review-codex-2", reason="limit two")
            impossible = scheduler.admission_impossible(self.jobs, review)
            with self.assertRaises(ContractRefusal) as caught:
                scheduler.reserve(self.jobs, review)
            doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertEqual(len(impossible["fixes"]), 2)
        for fix in impossible["fixes"]:
            self.assertNotIn("; ", fix)
            self.assertNotIn(" | ", fix)
        # The reservation refusal lists the same alternatives, one per numbered line.
        self.assertIn("run exactly ONE of these:\n  1. " + impossible["fixes"][0] + "\n  2. " + impossible["fixes"][1],
                      caught.exception.message)
        job = next(one for one in doc["jobs"] if one["job_id"] == "04D")
        self.assertEqual(job_observation.impossible_commands(self.stage_of(doc, "04D")["admission_impossible"], job),
                         impossible["fixes"])
        published = self.surfaces(doc, "04D", "DECISION", "eligible workers locked", impossible["fixes"])
        snapshot = job_viewer.Snapshot(published, received_at=0)
        for line in job_viewer.render_list(snapshot, now=0, wall_now=tui.EPOCH):
            self.assertFalse(all(fix in line for fix in impossible["fixes"]), line)

    def test_a_command_wider_than_the_viewport_is_hard_wrapped_by_display_cells_and_rejoins_exactly(self):
        """02Y R3/R4: a quoted selector wider than the terminal, with double-width
        and combining characters, is never clipped: every painted line fits the
        terminal in DISPLAY CELLS, a note says it is one command, and the painted
        pieces joined with nothing are the command."""
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import worker_lock
        from unittest import mock
        review = self.shape(review_profiles=("review-codex",))
        owner = _Owner(fixtures.UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        selector = str(self.root) + "/" + "長いインスタンス名ｆｕｌｌ e\u0301 " * 6 + "/instance.json"
        with mock.patch.object(worker_lock, "selector_of", lambda store: selector):
            worker_lock.lock(self.jobs, owner, operation_id="lock-1", worker_id="review-codex-1", reason="limit one")
            worker_lock.lock(self.jobs, owner, operation_id="lock-2", worker_id="review-codex-2", reason="limit two")
            fixes = scheduler.admission_impossible(self.jobs, review)["fixes"]
            doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertTrue(all(job_tui.cells(fix) > 100 and len(fix) < job_tui.cells(fix) for fix in fixes))
        session = tui.Case.session(self, self.publish(doc))
        self.addCleanup(session.close)
        tui.read(session)
        while session.state.job_id != "04D":
            session.key("down")
        session.key("open")
        painted = session.frame(200, 100).lines
        self.assertTrue(all(job_tui.cells(line) <= 100 for line in painted),
                        [line for line in painted if job_tui.cells(line) > 100])
        self.assertIn(job_tui.OVERFLOW_NOTE[:40], "\n".join(painted))
        text = "".join(painted)
        for fix in fixes:
            self.assertIn(fix, text)  # the visible pieces, joined with nothing, are the command
        self.assertFalse(hasattr(job_tui, "leave"))
        self.assertEqual(job_tui.cells("長ｆe\u0301"), 5)
        # R5: the PAINTED window, not only the frame: what curses receives keeps
        # every visible cell of every line, combining marks included.
        window = _Window(200, 100)
        job_tui.paint(window, session.frame(200, 100), 100, _Terminal)
        self.assertEqual(window.rows[:len(painted)], list(painted))
        for fix in fixes:
            self.assertIn(fix, "".join(window.rows))
        marked = "e\u0301" * 100  # 100 cells, 200 code points
        window = _Window(1, 100)
        job_tui.paint(window, job_tui.Frame((marked + "TAIL",), None, None), 100, _Terminal)
        self.assertEqual(window.rows, [marked])

    def paused_pool(self):
        """05U: the 04D pool with the identities a release freezes: one account per reviewer."""
        accounts = {"impl-claude": ("anthropic", "claude-main"), "review-claude": ("anthropic", "claude-main"),
                    "review-codex-1": ("openai", "codex-one"), "review-codex-2": ("openai", "codex-two")}
        pool = self.pool_of((("review-claude", "claude"), ("review-codex-1", "codex"), ("review-codex-2", "codex")))
        for worker in pool["workers"]:
            vendor, account = accounts[worker["worker_id"]]
            worker["identity"] = {"vendor": vendor, "family": None, "model": None, "account": account,
                                  "worker": worker["worker_id"]}
        return pool

    def test_only_paused_reviewers_is_waiting_with_the_account_and_resume_in_every_surface(self):
        """05U: a Run whose only eligible workers are paused shows WAITING (not
        DECISION, not a silent QUEUED) with `account <A> is paused` and the
        exact resume command; reviewer diversity is respected throughout."""
        import shlex
        from unittest import mock
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import account_pause, worker_lock
        from tests.tools import test_cli_help as cli
        review = self.shape(review_profiles=("review-claude", "review-codex"))
        self.activate(self.paused_pool())
        owner = _Owner(fixtures.UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        # A valid selector with Unicode, a backslash and a space reaches every surface VERBATIM.
        selector = str(self.root) + "/zażółć \\ dir/instance.json"
        with mock.patch.object(worker_lock, "selector_of", lambda store: selector):
            account_pause.pause(self.jobs, owner, operation_id="pause-one", account="codex-one", reason="weekly limit")
            # Another eligible reviewer exists: scheduling uses it, and nothing waits on the pause.
            other = scheduler.capacity_wait(self.jobs, review)
            usable = account_pause.admissible(self.jobs, review, scheduler._eligible_workers(self.jobs, review, None)[2])
            account_pause.pause(self.jobs, owner, operation_id="pause-two", account="codex-two")
            # Both cross-vendor reviewers are paused. The unpaused same-vendor reviewer is
            # NOT used (required diversity), so the Run legitimately waits on the pauses.
            with self.assertRaises(ContractRefusal) as caught:
                scheduler.reserve(self.jobs, review)
            manager._defer(self.jobs, dict(review, act="admit"), dict(category=caught.exception.category,
                           code=caught.exception.code, message=caught.exception.message))
            doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertIsNone(other)
        self.assertEqual([one["worker_id"] for one in usable], ["review-codex-2"])
        resumes = [shlex.join(["baton-v12-stack", "account", "resume", account, "--instance", selector, "--request-id",
                               worker_lock.request_id("account", "resume", account, operation)])
                   for account, operation in (("codex-one", "pause-one"), ("codex-two", "pause-two"))]
        stage = self.stage_of(doc, "04D")
        self.assertEqual(stage["state"], "queued")
        self.assertEqual((stage["capacity_wait"]["state"], stage["capacity_wait"]["fixes"]), ("WAITING", resumes))
        self.assertEqual(stage["capacity_wait"]["workers"], ["review-codex-1", "review-codex-2"])
        self.assertFalse(stage.get("admission_impossible"))
        for resume in resumes:
            self.assertEqual(cli.invocation_problems(shlex.split(resume)[1:], cli.installed_leaves()), [])
            self.assertEqual(shlex.split(resume)[shlex.split(resume).index("--instance") + 1], selector)
        view = tui.seen(doc, "04D")
        self.assertEqual((view["headline"], view["headline_reason"]),
                         ("WAITING", "account codex-one is paused; account codex-two is paused"))
        self.assertNotIn("DECISION", json.dumps(view))
        self.assertNotIn("QUEUED", json.dumps(view))
        self.assertEqual(job_observation.decision_actions(next(one for one in doc["jobs"] if one["job_id"] == "04D"),
                                                          view["phases"]), [])
        self.surfaces(doc, "04D", "WAITING", "account codex-one is paused",
                      ["WAITING; account paused",
                       "account codex-one is paused (by fixture.owner at " + fixtures.NOW + ": weekly limit)",
                       "account codex-two is paused (by fixture.owner at " + fixtures.NOW + ")", *resumes])
        # Resuming one account is enough: the wait ends and the stage is admitted on it.
        account_pause.resume(self.jobs, owner, operation_id="resume-two", account="codex-two")
        fresh = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertIsNone(self.stage_of(fresh, "04D")["capacity_wait"])
        self.assertEqual(tui.seen(fresh, "04D")["headline"], "QUEUED")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-codex-2")

    def test_a_published_wait_without_a_command_says_so_and_a_busy_pool_keeps_its_wording(self):
        """05U: where the store names no installed instance the WAITING detail
        explains instead of printing a template; ordinary capacity is unchanged."""
        doc = tui.document(tui.queued_job("paused"), tui.queued_job("busy"))
        paused = doc["jobs"][0]["stages"][0]
        paused["capacity_wait"] = dict(state="WAITING", reason="account codex-one is paused", workers=["w"], fixes=[],
                                       detail="account codex-one is paused (by fixture.owner at " + fixtures.NOW + ")",
                                       paused=[dict(account="codex-one", at=fixtures.NOW, actor="fixture.owner", reason=None,
                                                    operation_id="p", resume=None)],
                                       causes=[dict(kind="account-paused", reason="account codex-one is paused", fix=None,
                                                    detail="account codex-one is paused (by fixture.owner at " + fixtures.NOW + ")")])
        doc["jobs"][1]["stages"][0]["capacity_wait"] = dict(state="WAITING", reason="Waiting for worker capacity", workers=["w"])
        view = tui.seen(doc, "paused")
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", "account codex-one is paused"))
        facts = view["phases"][0]["facts"]
        self.assertIn("Resume: no command is printed here; run `account resume` for the named account on this instance", facts)
        self.assertFalse(any("<" in fact for fact in facts), facts)
        busy = tui.seen(doc, "busy")
        self.assertEqual((busy["headline"], busy["headline_reason"]), ("WAITING", "Waiting for worker capacity"))
        self.assertEqual(busy["phases"][0]["position"], "WAITING; worker capacity")

    def test_a_wait_is_a_list_of_causes_and_each_cause_keeps_its_own_fix_in_every_surface(self):
        """05U round 2 (review item 7): WAITING is rendered from the
        observation's `causes`, one remedy per cause, so another owner's
        remedy (05J's temp-space reservation edits this same renderer) sits
        beside the account's resume and neither replaces the other. The
        second cause here is a STAND-IN for such a remedy: an unknown kind
        with its own command."""
        doc = tui.document(tui.queued_job("two"), tui.queued_job("busy"))
        resume = "baton-v12-stack account resume codex-one --instance /srv/i/instance.json --request-id 11111111-1111-5111-8111-111111111111"
        other = "baton-v12-stack pool drain-status --instance /srv/i/instance.json"
        stage = doc["jobs"][0]["stages"][0]
        stage["capacity_wait"] = dict(
            state="WAITING", reason="account codex-one is paused", workers=["w"], fixes=[resume, other],
            detail="account codex-one is paused (by fixture.owner at " + fixtures.NOW + ")",
            causes=[dict(kind="account-paused", reason="account codex-one is paused", fix=resume,
                         detail="account codex-one is paused (by fixture.owner at " + fixtures.NOW + ")"),
                    dict(kind="stand-in-remedy", reason="another resource is held", fix=other,
                         detail="another resource is held by Run 04Z"),
                    dict(kind="account-unresolved", reason="worker w has an unresolved credential mapping", fix=None,
                         detail="worker w maps credential reference odd, which is not resolved to a broker account")])
        doc["jobs"][1]["stages"][0]["capacity_wait"] = dict(state="WAITING", reason="Waiting for worker capacity", workers=["w"])
        self.assertEqual([(one["kind"], one["fix"]) for one in job_observation.wait_causes(stage)],
                         [("account-paused", resume), ("stand-in-remedy", other), ("account-unresolved", None)])
        view = tui.seen(doc, "two")
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", "account codex-one is paused"))
        self.assertEqual(view["phases"][0]["position"], "WAITING; account paused")
        facts = view["phases"][0]["facts"]
        at = facts.index("WAITING: account codex-one is paused (by fixture.owner at " + fixtures.NOW + ")")
        # Each cause, then ITS fix as its own verbatim command fact; a cause with no command says so.
        self.assertEqual(facts[at:at + 6], [
            "WAITING: account codex-one is paused (by fixture.owner at " + fixtures.NOW + ")", job_observation.COMMAND_FACT + resume,
            "WAITING: another resource is held by Run 04Z", job_observation.COMMAND_FACT + other,
            "WAITING: worker w maps credential reference odd, which is not resolved to a broker account",
            "Fix: no supported command is printed for this cause"])
        self.surfaces(doc, "two", "WAITING", "account codex-one is paused",
                      ["WAITING; account paused", "another resource is held by Run 04Z", resume, other])
        # Ordinary busy capacity is the one cause that names nothing and has no fix: its wording is unchanged.
        busy = doc["jobs"][1]["stages"][0]
        self.assertEqual(job_observation.wait_causes(busy),
                         [dict(kind="capacity", reason="Waiting for worker capacity", detail="Waiting for worker capacity", fix=None)])
        self.assertIsNone(job_observation.wait_reason(busy))
        self.assertEqual(job_observation.wait_facts(busy), ["WAITING: Waiting for worker capacity"])
        self.assertEqual(job_observation.wait_causes(dict(busy, capacity_wait=None)), [])

    def test_a_held_attempt_and_a_mixed_wait_say_waiting_with_the_resume_in_every_surface(self):
        """05U round 3 (rule U3). Two waits round 2 did not show: an attempt
        that takes no pool reservation, held on a phase that is NOT queued
        (the projection marks it with `attempt`), and busy capacity beside a
        paused account (a `capacity` cause first, then the account's)."""
        doc = tui.document(tui.running_job("judged"), tui.queued_job("mixed"), tui.running_job("moving"))
        resume = "baton-v12-stack account resume codex-one --instance /srv/i/instance.json --request-id 11111111-1111-5111-8111-111111111111"
        paused = "account codex-one is paused (by fixture.owner at " + fixtures.NOW + ")"
        held = "derived-result judgment on worker judge-a: " + paused
        judged = doc["jobs"][0]["stages"][0]
        judged["capacity_wait"] = dict(
            state="WAITING", reason="account codex-one is paused", workers=["judge-a"], fixes=[resume], detail=held,
            attempt=dict(attempt_id="judgment-1", role="derived-result judgment", worker_id="judge-a"),
            causes=[dict(kind="account-paused", reason="account codex-one is paused", fix=resume, detail=held)])
        busy = "every worker that could take it now and is not paused is busy (w)"
        mixed = doc["jobs"][1]["stages"][0]
        mixed["capacity_wait"] = dict(
            state="WAITING", reason="Waiting for worker capacity; account codex-one is paused", workers=["v", "w"], fixes=[resume],
            detail=busy + "; " + paused,
            causes=[dict(kind="capacity", reason="Waiting for worker capacity", fix=None, detail=busy),
                    dict(kind="account-paused", reason="account codex-one is paused", fix=resume, detail=paused)])
        # The held attempt: its phase is running by its own word, and the Run is WAITING with the resume.
        self.assertEqual(job_observation.attempt_wait(judged)["role"], "derived-result judgment")
        self.assertTrue(job_observation.waits_now(judged, "running"))
        view = tui.seen(doc, "judged")
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", "account codex-one is paused"))
        self.assertNotIn("WAITING", view["phases"][0]["position"])
        facts = view["phases"][0]["facts"]
        self.assertEqual(facts[facts.index("WAITING: " + held) + 1], job_observation.COMMAND_FACT + resume)
        self.surfaces(doc, "judged", "WAITING", "account codex-one is paused", [held, resume])
        # The mixed wait: capacity is its position, and the paused account is named with its own command.
        self.assertIsNone(job_observation.attempt_wait(mixed))
        view = tui.seen(doc, "mixed")
        self.assertEqual((view["headline"], view["headline_reason"]),
                         ("WAITING", "Waiting for worker capacity; account codex-one is paused"))
        self.assertEqual(view["phases"][0]["position"], "WAITING; worker capacity")
        facts = view["phases"][0]["facts"]
        at = facts.index("WAITING: " + busy)
        self.assertEqual(facts[at:at + 3], ["WAITING: " + busy, "WAITING: " + paused, job_observation.COMMAND_FACT + resume])
        self.surfaces(doc, "mixed", "WAITING", "Waiting for worker capacity", ["WAITING; worker capacity", paused, resume])
        # A Run nothing holds keeps its own word, and a running phase without the mark is not a wait.
        self.assertEqual(tui.seen(doc, "moving")["headline"], "IN PROGRESS")
        unmarked = dict(judged, capacity_wait={key: value for key, value in judged["capacity_wait"].items() if key != "attempt"})
        self.assertFalse(job_observation.waits_now(unmarked, "running"))

    def test_a_delivery_held_by_a_changed_mapping_says_so_in_every_surface(self):
        """05U round 4 (rule U4'). The durable diagnostic of a delivery the
        gate refused (the cause kind `account-changed`) is WAITING in status,
        the TUI and the viewer, with the expected and the actual identity, and
        with its repair command verbatim when one is proven."""
        doc = tui.document(tui.running_job("moved"), tui.running_job("repairable"))
        repair = "baton-v12-stack account add claude-one --instance /srv/i/instance.json --request-id 22222222-2222-5222-8222-222222222222"

        def changed(worker, now, tail, fix):
            reason = "worker " + worker + "'s account mapping changed"
            detail = ("pool worker on worker " + worker + ": admitted at " + fixtures.NOW + " on worker " + worker + " delivering broker "
                      "account claude-one, and worker " + worker + " now delivers " + now + "; nothing was delivered (refused before "
                      "the runtime start); " + tail)
            return reason, detail, dict(
                state="WAITING", reason=reason, detail=detail, workers=[worker], paused=[], fixes=[fix] if fix else [],
                attempt=dict(attempt_id="attempt-1", role="pool worker", worker_id=worker),
                causes=[dict(kind="account-changed", reason=reason, detail=detail, fix=fix,
                             expected=dict(worker_id=worker, accounts=["claude-one"], unresolved=[]),
                             actual=dict(worker_id=worker, accounts=[], unresolved=[]))])

        reason, detail, doc["jobs"][0]["stages"][0]["capacity_wait"] = changed(
            "w-a", "broker account codex-one", "no supported command points a credential reference at another broker account: make "
            "worker w-a deliver broker account claude-one again and this attempt continues", None)
        view = tui.seen(doc, "moved")
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", reason))
        facts = view["phases"][0]["facts"]
        self.assertEqual(facts[facts.index("WAITING: " + detail) + 1], "Fix: no supported command is printed for this cause")
        self.surfaces(doc, "moved", "WAITING", reason, ["delivering broker account claude-one", "now delivers broker account codex-one",
                                                        "nothing was delivered"])
        reason, detail, doc["jobs"][1]["stages"][0]["capacity_wait"] = changed(
            "w-b", "an unresolved credential mapping (reference claude-one)", "repair it with `" + repair + "`", repair)
        view = tui.seen(doc, "repairable")
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", reason))
        facts = view["phases"][0]["facts"]
        self.assertEqual(facts[facts.index("WAITING: " + detail) + 1], job_observation.COMMAND_FACT + repair)
        self.surfaces(doc, "repairable", "WAITING", reason, ["an unresolved credential mapping (reference claude-one)", repair])
        # A QUEUED phase held this way names the cause in its position too (the cause's own label, not "worker capacity").
        doc = tui.document(tui.queued_job("held"))
        reason, detail, doc["jobs"][0]["stages"][0]["capacity_wait"] = changed("w-c", "broker account codex-one", "restore it", None)
        view = tui.seen(doc, "held")
        self.assertEqual((view["headline"], view["phases"][0]["position"]), ("WAITING", "WAITING; account mapping changed"))

    def test_every_named_fix_parses_through_the_installed_parsers(self):
        """05B review: each command a decision or the creation refusal names
        is one the installed router and the leaf's own parser accept as
        written (required options, values, choices, J/R placement)."""
        from tests.tools import test_cli_help as cli
        from tools.creation_ports import DeploymentDerivation
        review = self.shape()
        impossible = scheduler.admission_impossible(self.jobs, review)
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        shown = job_observation.impossible_commands(impossible, next(one for one in doc["jobs"] if one["job_id"] == "04D"))
        commands = [*scheduler.fix_spellings(), *impossible["fixes"], *shown,
                    " ".join(DeploymentDerivation.add_reviewer_words())]
        self.assertGreaterEqual(len(commands), 10)
        leaves = cli.installed_leaves()
        run = "86cf0964-0dca-4b5a-89ff-3c91729a3464"
        for command in commands:
            with self.subTest(command=command):
                concrete = command.replace("<job>", "04D").replace("work:04D", "04D").replace("<run>", run)
                argv = cli.doc_argv(cli.placeholders_whole("baton-v12-stack " + concrete))
                self.assertEqual(argv[0:1], [concrete.split()[0]])
                self.assertEqual(cli.invocation_problems(argv, leaves), [], concrete)


class BoundWorkerWait(scheduling.PoolCase, tui.Case):
    """095 (owner Round 13, 2026-12-22): a Job waits for its sticky bound worker to keep context reuse. Status, the
    TUI list and Details, `job status` (`work_show._waiting`) and `job decisions` name that worker and what holds it
    -- busy only while that attempt is positively running, held while it has not started or has stopped without
    releasing the worker; the line goes once the Job is dispatched, and a Job waiting for any other reason shows no
    such line."""
    publish = WaitStates.publish
    surfaces = WaitStates.surfaces

    def two_jobs(self, runtime="running"):
        """Job B's design ran on the one implementer, which binds B's producer slot to it; Job A (unbound) then took
        that worker, so B's implementation is ready and held only by its bound worker. Job C, unbound, waits on the
        same worker for ordinary capacity. RUNTIME is A's recorded execution runtime (None: no observation)."""
        self.activate(scheduling.pool(workers=[scheduling.worker("impl", "implementation", "baton.impl", ["design", "implementation"])]))
        fixtures.admitted_submit(self.jobs, fixtures.submission(jobs=[
            fixtures.job("B", stages=[fixtures.stage("design", "work:B"), fixtures.stage("implementation", "work:B")]),
            fixtures.job("A", stages=[fixtures.stage("implementation", "work:A")]),
            fixtures.job("C", stages=[fixtures.stage("implementation", "work:C")])]))
        design = self.attempting(self.jobs, "B/design")
        self.assertEqual(scheduler.reserve(self.jobs, design)["worker_id"], "impl")
        scheduler.release(self.jobs, design["attempt_id"], "completed")
        held = scheduler.reserve(self.jobs, self.attempting(self.jobs, "A/implementation"))
        self.assertEqual(held["worker_id"], "impl")
        self.assertEqual(scheduler.role_assignment(self.jobs, "B", "implementation")["worker_id"], "impl")
        self.attempting(self.jobs, "C/implementation")
        # SIMULATED control plane: B's design finished (its claim and frozen result) and A's attempt has RUNTIME.
        self.ops = fixtures.FakeOperations()
        from baton_v12.job_manager.episodes import identities
        self.ops.committed("claim", identities(self.ops.authority_uuid, "B/design", 1)[0])
        self.ops.frozen("B/design", "completed")
        if runtime is not None:
            self.ops.observed("A/implementation", claimed_by=True, runtime={
                "attempt_id": held["assignment_id"], "runtime_id": "runtime-1", "execution_runtime": runtime,
                "cleanup": None, "assignment": None})
        self.since = next(row["reserved_at"] for row in scheduler.allocation_rows(self.jobs) if row["assignment_id"] == held["assignment_id"])
        return self.attempting(self.jobs, "B/implementation"), held

    def stage_of(self, doc, job_id, kind="implementation"):
        return next(stage for job in doc["jobs"] if job["job_id"] == job_id for stage in job["stages"] if stage["kind"] == kind)

    def decisions(self, doc, run, read=None):
        """`job decisions` of a live Run whose status read is DOC (or READ's answer): its `run` answer. The
        Authority's disposition and the Run's state readers are simulated; the wait comes from the status read
        `job status` lists it from."""
        import contextlib
        import io
        from types import SimpleNamespace
        from unittest import mock
        from tools import disposition_command, job_command, job_finish, work_show
        answer = dict(work=dict(work_id="work:" + run), owner_action=disposition_command.NO_CANDIDATE, due="")
        pin = SimpleNamespace(work_id="work:" + run, display_id=run, selected_run=run)
        selector = dict(authority_store="authority.sqlite3", authority_uuid=fixtures.UUID)
        out = io.StringIO()
        with mock.patch.object(disposition_command, "pending_answer", lambda taken: dict(answer, work=dict(answer["work"]))), \
                mock.patch.object(job_command, "runs_of", lambda *args, **kwargs: {"stage": [run]}), \
                mock.patch.object(job_command, "run_states", lambda *args, **kwargs: {run: (True, False, None)}), \
                mock.patch.object(job_finish, "run_state", lambda *args: (None, "phases that have not finished")), \
                mock.patch.object(job_finish, "correction_hold_of", lambda *args: None), \
                mock.patch.object(work_show, "_read", read or (lambda selected, runs, clock: doc)), contextlib.redirect_stdout(out):
            self.assertEqual(job_finish.decisions(pin, [], authority=None, selector=selector, clock=lambda: tui.NOW), 0)
        return json.loads(out.getvalue())["run"]

    def row(self, published, job_id, columns):
        """The TUI list row of JOB_ID at COLUMNS, its wrapped lines rejoined (the row wraps at spaces)."""
        session = tui.Case.session(self, published)
        self.addCleanup(session.close)
        tui.read(session)
        while session.state.job_id != job_id:
            session.key("down")
        painted = self.painted(session, 40, columns)
        lines = painted.lines[painted.selected:]
        block = [lines[0]] + list(__import__("itertools").takewhile(lambda one: one.startswith("    "), lines[1:]))
        self.assertTrue(all(len(one) <= columns for one in block), block)
        return block, " ".join(one.strip() for one in block)

    def line(self, state):
        return "waiting for its worker impl (" + state + ")"

    def test_a_job_waiting_for_its_running_bound_worker_names_it_in_every_surface_until_dispatched(self):
        waiting, held = self.two_jobs()
        line = self.line("busy with Run A, phase implementation, reserved at " + self.since)
        doc = status(self.jobs, self.ops, observed_at=tui.NOW)
        wait = self.stage_of(doc, "B")["capacity_wait"]
        self.assertEqual((wait["state"], wait["bound"]), ("WAITING", "impl"))
        # The status document carries facts; the words are the one reader's.
        self.assertEqual([(one["kind"], one["worker_id"], one["busy"]["job_id"], one["busy"]["phase"], one["busy"]["execution_runtime"], one["fix"])
                          for one in wait["causes"]], [("bound-worker", "impl", "A", "implementation", "running", None)])
        self.assertEqual(job_observation.wait_reason(self.stage_of(doc, "B")), line)
        # A read scoped to B (`job status B`) still reads what the worker runs for another Run, and its runtime.
        scoped = status(self.jobs, self.ops, observed_at=tui.NOW, job_ids=["B"])
        self.assertEqual(job_observation.wait_reason(scoped["jobs"][0]["stages"][1]), line)
        view = tui.seen(doc, "B")
        self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", line))
        phase = next(one for one in view["phases"] if one["kind"] == "implementation")
        self.assertEqual(phase["position"], "WAITING; for its bound worker")
        self.assertIn("WAITING: " + line, phase["facts"])
        self.assertFalse(any(fact.startswith("Fix:") for fact in phase["facts"]), phase["facts"])
        # The list row's words leave out the reservation time (owner round 4: it is in Details and `job status`).
        row_words = self.line("busy with Run A, phase implementation")
        self.assertEqual(job_observation.index_reason(view), row_words)
        published = self.surfaces(doc, "B", "WAITING", row_words, [line, "WAITING; for its bound worker"])
        # The TUI list row says those words whole on its sub-row (0AF), at a wide and an ordinary width.
        for columns in (220, 100):
            block, joined = self.row(published, "B", columns)
            self.assertTrue(block[0].rstrip().endswith(" WAITING"), block)
            self.assertEqual(block[1].strip(), row_words, block)
            self.assertNotIn("reserved at", joined)
        # `job status` and `job decisions` say the same words from the same document.
        from tools import work_show
        self.assertEqual([one["reason"] for one in work_show._waiting(doc, ["B"])], [line])
        self.assertEqual(self.decisions(doc, "B")["waiting"], [line])
        self.assertNotIn("waiting", self.decisions(doc, "C"))
        # The catalog names the busy Job by its display id.
        named = projection.bound_wait_names(next(job for job in doc["jobs"] if job["job_id"] == "B"), {"work:A": {"display_id": "0A1"}})
        self.assertEqual(tui.seen(dict(doc, jobs=[named]), "B")["headline_reason"], line.replace("Run A", "Job 0A1"))
        # A Job waiting for ordinary capacity on the same worker, with no binding, shows no such line.
        self.assertEqual(self.stage_of(doc, "C")["capacity_wait"], dict(state="WAITING", reason="Waiting for worker capacity", workers=["impl"]))
        self.assertEqual(work_show._waiting(doc, ["C"]), [])
        self.assertNotIn("waiting for its worker", json.dumps(tui.seen(doc, "C")))
        # Dispatched: A's attempt ends, B takes its bound worker, and the line is gone.
        scheduler.release(self.jobs, held["assignment_id"], "completed")
        self.assertEqual(scheduler.reserve(self.jobs, waiting)["worker_id"], "impl")
        fresh = status(self.jobs, self.ops, observed_at=tui.NOW)
        self.assertIsNone(self.stage_of(fresh, "B").get("capacity_wait"))
        self.assertNotIn("waiting for its worker", json.dumps(tui.seen(fresh, "B")))
        self.assertNotIn("bound-worker", json.dumps(fresh))

    def test_an_unstarted_stopped_or_unobserved_attempt_holds_the_worker_and_is_never_called_busy(self):
        for runtime, state in (("not-started", "that attempt has not started yet"),
                               ("start-requested", "that attempt's start is requested and it is not confirmed running yet"),
                               ("quiescent", "that attempt has stopped and the worker is not released yet"),
                               ("destroyed", "that attempt has stopped and the worker is not released yet"),
                               ("uncertain", "that attempt is not confirmed running (runtime uncertain)"),
                               (None, "that attempt is not confirmed running (runtime unknown)")):
            with self.subTest(runtime=runtime):
                self.setUp()
                self.two_jobs(runtime)
                line = self.line("held by Run A, phase implementation, reserved at " + self.since + "; " + state)
                for doc in (status(self.jobs, self.ops, observed_at=tui.NOW), status(self.jobs, self.ops, observed_at=tui.NOW, job_ids=["B"])):
                    view = tui.seen(doc, "B")
                    self.assertEqual((view["headline"], view["headline_reason"]), ("WAITING", line))
                    self.assertNotIn("busy with", json.dumps(view))

    def test_a_bound_job_waiting_for_another_reason_shows_no_bound_worker_line(self):
        waiting, held = self.two_jobs()
        # The bound worker's capacity needs recovery: no capacity wait is guessed, so no bound-worker line either.
        self.jobs._connection.execute("UPDATE stage_allocations SET allocation_state='recovery-required', recovery_required_at=? WHERE assignment_id=?",
                                      (fixtures.NOW, held["assignment_id"]))
        doc = status(self.jobs, self.ops, observed_at=tui.NOW)
        self.assertNotIn("waiting for its worker", json.dumps(tui.seen(doc, "B")))
        self.assertNotIn("bound-worker", json.dumps(doc))
        # A wait the scheduler already named (a paused account) is returned as it is.
        paused = dict(state="WAITING", reason="account a is paused", workers=["impl"], bound="impl",
                      causes=[dict(kind="account-paused", reason="account a is paused")])
        self.assertIs(projection.bound_worker_wait(read_snapshot.load(self.jobs), paused, {}), paused)

    def test_a_scoped_read_observes_the_holding_attempt_canonically_and_renders_only_its_own_run(self):
        """`job status B` reads again with the Run holding B's bound worker (A) loaded, so A's attempt is observed
        through the one canonical observation (its own offer's claim); the document still renders only B."""
        waiting, held = self.two_jobs()
        first = read_snapshot.load(self.jobs, ["B"])
        self.assertNotIn("A", first._status_scope[0])
        self.assertIn("A", read_snapshot.load(self.jobs, ["B"], ["A"])._status_scope[0])
        doc = status(self.jobs, self.ops, observed_at=tui.NOW, job_ids=["B"])
        self.assertEqual([job["job_id"] for job in doc["jobs"]], ["B"])
        self.assertIn("busy with Run A", job_observation.wait_reason(doc["jobs"][0]["stages"][1]))

    def test_a_foreign_claim_on_the_holding_attempt_is_never_busy_evidence(self):
        """Another store's offer holding the claim on A's derived attempt id, with a running runtime: the canonical
        observation refuses to bind it (`delegation._bound`), so neither the whole nor the scoped read calls the bound
        worker busy: both refuse the same way (contained per attempt where it holds a temp-space reservation, 05R)."""
        self.two_jobs(runtime=None)
        self.ops.observed("A/implementation", claimed_by="offer-of-another-store", runtime={
            "attempt_id": self.attempting(self.jobs, "A/implementation")["attempt_id"], "runtime_id": "runtime-x",
            "execution_runtime": "running", "cleanup": None, "assignment": None})
        for job_ids in (None, ["B"]):
            with self.assertRaises(ContractRefusal) as caught:
                status(self.jobs, self.ops, observed_at=tui.NOW, job_ids=job_ids)
            self.assertEqual(caught.exception.code, "operation-collision")
            self.assertIn("offer-of-another-store", caught.exception.message)

    def test_a_foreign_claim_on_the_holder_of_an_inactive_roles_worker_never_makes_job_status_b_unreadable(self):
        """B's review ran on `rev` (its slot stays bound there) and is finished, so B waits only for `impl`, held by
        A. C holds `rev` under another store's claim: the whole read refuses on C; the scoped read of B widens only to
        A (the holder of the worker B waits for), so it never loads C and stays readable."""
        from baton_v12.job_manager import episodes
        from baton_v12.job_manager.episodes import identities
        self.activate(scheduling.pool(workers=[scheduling.worker("impl", "implementation", "baton.impl", ["implementation"]),
                                               scheduling.worker("rev", "review", "baton.rev", ["review"])]))
        fixtures.admitted_submit(self.jobs, fixtures.submission(jobs=[
            fixtures.job("B", stages=[fixtures.stage("review", "work:B-review"), fixtures.stage("implementation", "work:B")]),
            fixtures.job("A", stages=[fixtures.stage("implementation", "work:A")]),
            fixtures.job("C", stages=[fixtures.stage("review", "work:C")])]))
        review = self.attempting(self.jobs, "B/review")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "rev")
        scheduler.release(self.jobs, review["attempt_id"], "completed")
        implementation = self.attempting(self.jobs, "B/implementation")
        self.assertEqual(scheduler.reserve(self.jobs, implementation)["worker_id"], "impl")
        scheduler.release(self.jobs, implementation["attempt_id"], "completed")
        episodes.open_next(self.jobs, "B/implementation", episodes.end_episode(
            self.jobs, episodes.live_of(self.jobs, "B/implementation"), "abandoned-after-restart", 1))
        self.assertEqual(scheduler.reserve(self.jobs, self.attempting(self.jobs, "A/implementation"))["worker_id"], "impl")
        self.assertEqual(scheduler.reserve(self.jobs, self.attempting(self.jobs, "C/review"))["worker_id"], "rev")
        self.assertEqual(scheduler.role_assignment(self.jobs, "B", "review")["worker_id"], "rev")
        # SIMULATED control plane: B's review finished; A runs; C's attempt is claimed by another store's offer.
        self.ops = fixtures.FakeOperations()
        self.ops.committed("claim", identities(self.ops.authority_uuid, "B/review", 1)[0])
        self.ops.frozen("B/review", "completed")
        self.ops.observed("A/implementation", claimed_by=True, runtime={
            "attempt_id": self.attempting(self.jobs, "A/implementation")["attempt_id"], "runtime_id": "runtime-1",
            "execution_runtime": "running", "cleanup": None, "assignment": None})
        self.ops.observed("C/review", claimed_by="offer-of-another-store")
        with self.assertRaises(ContractRefusal):
            status(self.jobs, self.ops, observed_at=tui.NOW)
        scoped = status(self.jobs, self.ops, observed_at=tui.NOW, job_ids=["B"])
        self.assertEqual([job["job_id"] for job in scoped["jobs"]], ["B"])
        self.assertIn("waiting for its worker impl (busy with Run A, phase implementation", job_observation.wait_reason(self.stage_of(scoped, "B")))
        widened = read_snapshot.load(self.jobs, ["B"], projection.unloaded_holders(scoped, read_snapshot.load(self.jobs, ["B"])))
        self.assertEqual({row["job_id"] for row in widened._connection.tables["jobs"]}, {"A", "B"})

    def test_an_unreadable_status_is_unknown_in_job_decisions_never_no_wait(self):
        self.two_jobs()
        said = self.decisions(None, "B", read=lambda selected, runs, clock: OSError("store unreadable"))["waiting"]
        self.assertEqual(len(said), 1)
        self.assertTrue(said[0].startswith("UNKNOWN: ") and "store unreadable" in said[0], said)


class InstalledBoundWorkerWait(scheduling.PoolCase):
    """095 round 4 (owner 2026-12-22): the INSTALLED scoped observer -- `job_status.read` over the real Job and
    control stores, `reading._ReadOnly` -- with A RUNNING ITS INTEGRATION on the worker B is bound to: `job status B`
    says what the whole read says. And a scoped read widens only to the Run holding the worker B actually waits for:
    a foreign claim on the holder of a worker B's INACTIVE role is bound to never makes B unreadable. Real Worker
    Manager acts (offer, acceptance, attempt record, claim, runtime observation); no FakeOperations."""

    def setUp(self):
        super().setUp()
        self.manager = self.control()
        self.acts = self.operations(control=self.manager)
        for work in ("work:A", "work:B", "work:B-review", "work:C"):
            self.session.open_work(work)
        self.activate(scheduling.pool(workers=[
            scheduling.worker("impl", "implementation", "baton.impl", ["implementation", "integration"]),
            scheduling.worker("rev", "review", "baton.rev", ["review"])]))

    def rebound(self, stage_id):
        """The stage's attempt reserves its worker (the Run's sticky binding), then ends; a fresh attempt waits."""
        from baton_v12.job_manager import episodes
        attempt = self.attempting(self.jobs, stage_id)
        held = scheduler.reserve(self.jobs, attempt)
        scheduler.release(self.jobs, attempt["attempt_id"], "completed")
        episodes.open_next(self.jobs, stage_id, episodes.end_episode(self.jobs, episodes.live_of(self.jobs, stage_id), "abandoned-after-restart", 1))
        return held["worker_id"]

    def running(self, stage_id, offer_id=None):
        """The stage's attempt reserves its worker and RUNS: the real offer (issued by the manager's own admit, or,
        with OFFER_ID, by another store naming the same attempt), its acceptance, attempt record and claim, and the
        observed running runtime axis."""
        from baton_v12.job_manager import submission as submitted
        from baton_v12.worker_manager.attempts import observe, record_attempt
        from baton_v12.worker_manager.offers import accept_offer, issue_offer, submit_claim
        attempt = self.attempting(self.jobs, stage_id)
        scheduler.reserve(self.jobs, attempt)
        job = submitted.job_of(self.jobs, attempt["job_id"])
        offer = offer_id or attempt["offer_id"]
        if offer_id is None:
            self.acts.admit(attempt, job)
        else:
            issue_offer(self.manager, self.acts.port, offer_id=offer, work_id=attempt["work_id"], runtime_attempt_id=attempt["attempt_id"],
                        input_digest=job["input_digest"], policy_digest=job["policy_digest"], profile_digest=attempt["profile_digest"],
                        profile_name=attempt["profile_name"], mint_bearer=self.mint)
            self.deliver(dict(bearer=self.minted[-1]))
        accept_offer(self.manager, self.acts.port, offer_id=offer, decision="accept", bearer=self.delivered[-1]["bearer"], now=fixtures.NOW,
                     runtime_attempt_id=attempt["attempt_id"], work_ref={"authority_uuid": fixtures.UUID, "work_id": attempt["work_id"]})
        record_attempt(self.manager, attempt_id=attempt["attempt_id"], adapter_name="acp", adapter_digest="sha256:" + "3" * 64,
                       profile_digest=attempt["profile_digest"], input_digest=job["input_digest"], policy_digest=job["policy_digest"])
        submit_claim(self.manager, self.acts.port, offer_id=offer)
        observe(self.manager, attempt_id=attempt["attempt_id"], axis="execution_runtime", value="running")
        return attempt

    def read(self, job_ids=None):
        from tools import job_status
        return job_status.read({"BATON_V12_JOB_STORE": self.job_path, "BATON_V12_CONTROL_STORE": self.control_path,
                                "BATON_V12_AUTHORITY_UUID": fixtures.UUID}, clock=lambda: fixtures.NOW, job_ids=job_ids)

    def waiting_reason(self, document, job_id="B"):
        job = next(one for one in document["jobs"] if one["job_id"] == job_id)
        return job_observation.job_view(document, job)["headline_reason"]

    def test_job_status_b_agrees_with_status_while_a_runs_its_integration_on_bs_bound_worker(self):
        fixtures.admitted_submit(self.jobs, fixtures.submission(jobs=[
            fixtures.job("B", stages=[fixtures.stage("implementation", "work:B")]),
            fixtures.job("A", stages=[fixtures.stage("integration", "work:A")])]))
        self.assertEqual(self.rebound("B/implementation"), "impl")
        self.running("A/integration")
        whole, scoped = self.read(), self.read(["B"])
        self.assertEqual([one["job_id"] for one in scoped["jobs"]], ["B"])
        self.assertIn("waiting for its worker impl (busy with Run A, phase integration, reserved at ", self.waiting_reason(whole))
        self.assertEqual(self.waiting_reason(scoped), self.waiting_reason(whole))
        stage = lambda document: next(one for one in document["jobs"] if one["job_id"] == "B")["stages"][0]["capacity_wait"]
        self.assertEqual(stage(scoped), stage(whole))
        self.assertEqual(stage(scoped)["causes"][0]["busy"]["execution_runtime"], "running")
