"""Job 04C: ended attempts leave no credential slot, and no slot holds a refresh token.

Three things are proved here, all against real owners and synthetic fixture
credentials (no live provider, no engine, no instance):

  * the slot writer (`CredentialHome.materialize`) refuses any login that
    carries a refresh token, whichever reader produced it -- including the
    plain-source whole-file path of `UserCredentialSources` -- and the broker's
    access-only derivatives pass and reach the slot without one;
  * the store-backed sweep (`tools.credential_sweep`) removes exactly the slots
    and lifecycle records of attempts the control store shows ended, keeps a
    live one, and is idempotent across a restart;
  * every single-worker ending path ends the credential once its owner has
    ended the attempt (settlement with and without retirement, abandonment,
    the ordinary ending, the pre-launch settlements, and an observed
    destruction), and keeps it while the store says the runtime may hold it.
    These cases stub the composition's engine-facing internals and keep the
    real control store, the real decision and the real teardown.
"""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from baton_v12.contracts import ContractRefusal, forget_secret, live_secret
from baton_v12.contracts.secrets import forget_file_secret
from baton_v12.worker_manager import ControlStore, attempts, credentials
from tests.manager import test_attempts, test_credentials
from tests.tools import test_credential_broker as broker_fixtures
from tools import credential_broker, credential_sweep, single_worker, user_credentials

PROFILE = test_credentials.PROFILE
CLAUDE_LOGIN = {"claudeAiOauth": {"accessToken": "sk-ant-oat01-fixture-access", "refreshToken": "rt-fixture-not-live",
                                  "expiresAt": 4102444800000, "scopes": ["user:inference"]}}
CODEX_LOGIN = {"OPENAI_API_KEY": None, "tokens": {"id_token": "x.y.z", "access_token": "a.b.c",
               "refresh_token": "rt-fixture-not-live", "account_id": "fixture-account"},
               "last_refresh": "2026-12-12T00:00:00Z"}


def _no_refresh(case, raw):
    document = json.loads(raw)
    oauth, tokens = document.get("claudeAiOauth") or {}, document.get("tokens") or {}
    case.assertFalse(oauth.get("refreshToken"))
    case.assertFalse(tokens.get("refresh_token"))
    case.assertNotIn("rt-fixture", raw.decode() if type(raw) is bytes else raw)


class ASlotNeverHoldsARefreshToken(test_credentials.CredentialCase):

    def _materialize(self, answer, attempt, *, file_slot=False):
        return self.home().materialize(
            credentials.resolved_delivery(["api"], profile=PROFILE), attempt_id=attempt,
            workspace_group=self.group, credential_provider=lambda *args: answer,
            file_slots=["api"] if file_slot else ())

    def test_a_refresh_capable_login_is_refused_before_any_byte_reaches_a_slot(self):
        for name, answer, file_slot in (("claude-text", json.dumps(CLAUDE_LOGIN), False),
                                        ("claude-file", json.dumps(CLAUDE_LOGIN).encode(), True),
                                        ("codex-file", json.dumps(CODEX_LOGIN).encode(), True),
                                        ("generic", json.dumps({"access_token": "a", "refresh_token": "r"}), False)):
            with self.subTest(name=name):
                with self.assertRaises(ContractRefusal) as refused:
                    self._materialize(answer, "refresh-" + name, file_slot=file_slot)
                self.assertEqual(refused.exception.code, "precondition")
                self.assertIn("brokered source", str(refused.exception))
                self.assertNotIn("rt-fixture", str(refused.exception))
                self.assertFalse(os.path.lexists(self.home().volatile_root("refresh-" + name)))
                self.assertFalse(live_secret(answer if type(answer) is str else answer.decode()))

    def test_access_only_derivatives_from_the_broker_reach_the_slot_without_a_refresh_token(self):
        clock = broker_fixtures.Clock()
        root = tempfile.mkdtemp(prefix="v12-04c-broker-")
        self.addCleanup(shutil.rmtree, root, True)
        for kind in ("claude", "codex"):
            with self.subTest(kind=kind):
                provider = broker_fixtures.RotatingProvider(clock, kind=kind, lifetime=8 * 3600)
                access, refresh = provider.login()
                account = os.path.join(root, kind + "-fixture")
                os.makedirs(account, mode=0o700)
                source = os.path.join(account, ".credentials.json" if kind == "claude" else "auth.json")
                document = (broker_fixtures._claude_source(access, refresh, clock() + 8 * 3600) if kind == "claude"
                            else broker_fixtures._codex_source(access, refresh, clock()))
                with open(os.open(source, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as writing:
                    json.dump(document, writing)
                derivative = credential_broker.access_only(
                    source, format=credential_broker.CLAUDE_FORMAT if kind == "claude" else credential_broker.CODEX_FORMAT,
                    min_validity_seconds=3600, refresher=provider.refresh, token_endpoint=broker_fixtures.ENDPOINT,
                    client_id=broker_fixtures.CLIENT, clock=clock)
                answer = derivative.decode() if kind == "claude" else derivative
                delivered = self._materialize(answer, "access-" + kind, file_slot=kind == "codex")
                with open(delivered.mounts()[0][0], "rb") as reading:
                    _no_refresh(self, reading.read())
                self.home().tear_down(delivered)
                forget_file_secret(derivative) if kind == "codex" else forget_secret(answer)

    def test_the_plain_source_whole_file_path_cannot_deliver_a_login(self):
        """The 2026-12-12 shape: a registry naming a provider login as a PLAIN source."""
        place = tempfile.mkdtemp(prefix="v12-04c-plain-")
        self.addCleanup(shutil.rmtree, place, True)
        login = os.path.join(place, "login.json")
        with open(os.open(login, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as writing:
            json.dump(CLAUDE_LOGIN, writing)
        registry = os.path.join(place, "credential-sources.json")
        with open(os.open(registry, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as writing:
            json.dump({"schema": user_credentials.SCHEMA,
                       "sources": [{"path": login, **PROFILE["api"]}]}, writing)
        reader = user_credentials.UserCredentialSources(registry, max_bearer=credentials.MAX_BEARER)
        for file_slot in (False, True):
            with self.subTest(file_slot=file_slot):
                with self.assertRaises(ContractRefusal):
                    self.home().materialize(credentials.resolved_delivery(["api"], profile=PROFILE),
                                            attempt_id=f"plain-{int(file_slot)}", workspace_group=self.group,
                                            credential_provider=reader, file_slots=["api"] if file_slot else ())
                self.assertFalse(os.path.lexists(self.home().volatile_root(f"plain-{int(file_slot)}")))

    def test_an_opaque_token_or_an_access_only_shape_still_delivers(self):
        for name, answer in (("token", test_credentials.BEARER),
                             ("claude-access", json.dumps({"claudeAiOauth": {"accessToken": "sk-ant-oat01-x",
                                                                            "expiresAt": 1, "scopes": []}})),
                             ("codex-empty", json.dumps(dict(CODEX_LOGIN, tokens=dict(CODEX_LOGIN["tokens"], refresh_token=""))))):
            with self.subTest(name=name):
                delivered = self._materialize(answer, "ok-" + name)
                self.home().tear_down(delivered)


class _StoreCase(test_attempts.AttemptCase):
    """A real control store and a real credential home holding delivered slots."""

    def setUp(self):
        super().setUp()
        self.place = os.path.join(self._root.name, "state", "credentials")
        os.makedirs(self.place)
        self.home = credentials.CredentialHome(self.place)
        self.values = []
        self.addCleanup(self._quiet)

    def _quiet(self):
        for value in self.values:
            while live_secret(value):
                forget_secret(value)

    def delivered(self, attempt_id, *, state=None, cleanup=None):
        if attempts.attempt_runtime_of(self.store, attempt_id) is None:
            self.recorded(attempt_id)
        value = f"bearer-{attempt_id}-" + "0" * 32
        self.values.append(value)
        delivery = self.home.materialize(credentials.resolved_delivery(["api"], profile=PROFILE),
                                         attempt_id=attempt_id, workspace_group=self.group,
                                         credential_provider=lambda *args: value)
        self.home.written_state(attempt_id, delivery.record(runtime_id="runtime-" + attempt_id))
        for one in state or ():
            attempts.observe(self.store, attempt_id=attempt_id, axis="execution_runtime", value=one)
        if cleanup is not None:
            attempts.observe(self.store, attempt_id=attempt_id, axis="cleanup", value=cleanup)
        return delivery

    def assert_kept(self, attempt_id):
        self.assertTrue(os.path.isdir(self.home.volatile_root(attempt_id)), attempt_id)
        self.assertTrue(os.path.isfile(self.home.state_path(attempt_id)), attempt_id)

    def assert_ended(self, attempt_id):
        # tear_down_orphan ends the lifecycle by removing both locations.
        self.assertFalse(os.path.lexists(self.home.volatile_root(attempt_id)), attempt_id)
        self.assertFalse(os.path.lexists(self.home.state_path(attempt_id)), attempt_id)
        self.assertIsNone(self.home.read_state(attempt_id))


class TheSweepRemovesOnlyWhatTheStoreShowsEnded(_StoreCase):

    def test_live_kept_ended_removed_and_the_answer_is_paths_only(self):
        self.delivered("attempt-live", state=["running"])
        self.delivered("attempt-ended", state=["running", "destroyed"])
        self.delivered("attempt-unstarted-settled", cleanup="complete")
        self.delivered("attempt-unstarted-pending")
        self.delivered("attempt-uncertain", state=["running", "uncertain"])
        self.delivered("attempt-quiescent", state=["running", "quiescent"])
        # A material whose attempt the store never knew is not evidence of an ending.
        stranger = credentials.CredentialHome(self.place)
        self.values.append("bearer-stranger-" + "1" * 32)
        unknown = stranger.materialize(credentials.resolved_delivery(["api"], profile=PROFILE), attempt_id="attempt-unknown",
                             workspace_group=self.group, credential_provider=lambda *args: self.values[-1])
        stranger.written_state("attempt-unknown", unknown.record(runtime_id="runtime-attempt-unknown"))
        report = credential_sweep.sweep(self.store, [self.place, self.home])
        self.assertEqual(sorted(report["removed"]), sorted([
            self.home.volatile_root("attempt-ended"), self.home.state_path("attempt-ended"),
            self.home.volatile_root("attempt-unstarted-settled"), self.home.state_path("attempt-unstarted-settled")]))
        self.assertEqual(report["failed"], [])
        for gone in ("attempt-ended", "attempt-unstarted-settled"):
            self.assert_ended(gone)
        for kept in ("attempt-live", "attempt-unstarted-pending", "attempt-uncertain", "attempt-quiescent", "attempt-unknown"):
            self.assert_kept(kept)
            self.assertIn(self.home.volatile_root(kept), [one["path"] for one in report["kept"]])
        text = json.dumps(report)
        for value in self.values:
            self.assertNotIn(value, text)

    def test_a_record_left_without_its_root_is_ended_too(self):
        delivery = self.delivered("attempt-half", state=["running", "destroyed"])
        for source, _target in delivery.mounts():
            os.remove(source)
        os.rmdir(delivery.root)
        report = credential_sweep.sweep(self.store, [self.place])
        self.assertEqual(report["removed"], [self.home.state_path("attempt-half")])
        self.assert_ended("attempt-half")

    def test_a_second_sweep_and_a_restarted_manager_remove_nothing_more(self):
        self.delivered("attempt-live", state=["running"])
        self.delivered("attempt-ended", state=["running", "destroyed"])
        first = credential_sweep.sweep(self.store, [self.place])
        self.assertEqual(len(first["removed"]), 2)
        self.assertEqual(credential_sweep.sweep(self.store, [self.place])["removed"], [])
        # A restart reads the same durable store under a new incarnation.
        with ControlStore.open_readonly(self.path, incarnation="manager-2", clock=lambda: test_attempts.NOW) as again:
            restarted = credential_sweep.sweep(again, [self.place])
        self.assertEqual(restarted["removed"], [])
        self.assert_kept("attempt-live")
        # The live attempt ends later; the next pass removes it and only it.
        attempts.observe(self.store, attempt_id="attempt-live", axis="execution_runtime", value="destroyed")
        self.assertEqual(sorted(credential_sweep.sweep(self.store, [self.place])["removed"]),
                         sorted([self.home.volatile_root("attempt-live"), self.home.state_path("attempt-live")]))

    def test_the_serving_pass_reports_removals_and_never_stops_serving(self):
        self.delivered("attempt-ended", state=["running", "destroyed"])
        lines = []

        class Stream:
            def write(self, text):
                lines.append(text)

            def flush(self):
                pass
        configuration = {"workers": [{"worker_id": "w1", "deployment": {"credential_home": self.place}},
                                     {"worker_id": "w2", "deployment": {"credential_home": self.place}}]}
        self.assertEqual(credential_sweep.configured_homes(configuration), [self.place])
        report = credential_sweep.serving_sweep(self.store, configuration, stream=Stream())
        self.assertEqual(len(report["removed"]), 2)
        self.assertIn("credential sweep removed " + self.home.volatile_root("attempt-ended"), "".join(lines))
        self.assertIsNone(credential_sweep.serving_sweep(self.store, {}, stream=Stream()))
        with mock.patch.object(credential_sweep, "sweep", side_effect=OSError("denied")):
            self.assertIsNone(credential_sweep.serving_sweep(self.store, configuration, stream=Stream()))
        self.assertIn("instance credential-sweep", "".join(lines))


class TheOwnerCommandNamesItsEffect(_StoreCase):

    def test_the_command_removes_ended_slots_and_prints_paths_only(self):
        import io
        from tools import credential_sweep, instance
        self.delivered("attempt-live", state=["running"])
        self.delivered("attempt-ended", state=["running", "destroyed"])
        deployment = os.path.join(self._root.name, "deployment.json")
        with open(deployment, "w") as writing:
            json.dump({"workers": [], "result_judgment_workers": {"judge": {"w": {"deployment": {"credential_home": self.place}}}}}, writing)
        stream = io.StringIO()
        with mock.patch.object(instance, "read", return_value={"deployment": deployment, "control_store": self.path}):
            code = credential_sweep.main(["--instance", "/instance.json"], stream=stream, command="credential-sweep")
        self.assertEqual(code, 0)
        report = json.loads(stream.getvalue())
        self.assertEqual(sorted(report["removed"]), sorted([self.home.volatile_root("attempt-ended"),
                                                            self.home.state_path("attempt-ended")]))
        self.assertEqual({one["attempt_id"] for one in report["kept"]}, {"attempt-live"})
        for value in self.values:
            self.assertNotIn(value, stream.getvalue())


class EveryEndingPathEndsTheCredential(_StoreCase):
    """The single-worker endings, composed over a real store, home and teardown."""

    def worker(self):
        worker = single_worker._SingleWorker.__new__(single_worker._SingleWorker)
        # Job 074: the members `__init__` always assigns, at its defaults (the
        # bootstrap composition: no stage seam, no judgment document).
        worker.stage = None
        worker.judgment_document = None
        worker._still_shown = {}
        worker.control = self.store
        worker.credential_home = self.home
        worker.port = self.port
        worker.given = {"credential_resolution": [{"slot": "api"}], "workspace_storage": self.storage,
                        "retention_policy_digest": "sha256:" + "3" * 64}
        worker._adopted = lambda stage: None
        worker._mounted = lambda *args, **kwargs: ({"workspace": self.storage}, None)
        worker._adapter = lambda *args, **kwargs: object()
        worker._released = lambda: None
        worker._reconcile_stale_runtime = lambda stage, attempt: None
        return worker

    def ends(self, attempt_id, value="destroyed"):
        def act(*args, **kwargs):
            attempts.observe(self.store, attempt_id=attempt_id, axis="execution_runtime", value=value)
            return {"ended": attempt_id}
        return act

    def test_owner_settlement_without_retirement_ends_the_credential(self):
        self.delivered("attempt-settled", state=["running"])
        with mock.patch.object(single_worker.intake, "settle_ended_attempt", side_effect=self.ends("attempt-settled")), \
                mock.patch.object(single_worker.workspaces, "release_adopted_workspace"):
            self.worker().settle_ended_attempt(stage={"attempt_id": "attempt-settled"})
            self.assert_ended("attempt-settled")
            # A replayed settlement finds nothing and still answers.
            self.worker().settle_ended_attempt(stage={"attempt_id": "attempt-settled"})

    def test_owner_settlement_with_retirement_ends_the_credential(self):
        self.delivered("attempt-retired", state=["running", "quiescent"])
        with mock.patch.object(single_worker.intake, "settle_ended_attempt", side_effect=self.ends("attempt-retired")), \
                mock.patch.object(single_worker.workspaces, "settlement_roots", return_value={"workspace": self.storage}), \
                mock.patch.object(single_worker.workspaces, "release_adopted_workspace"):
            self.worker().settle_ended_attempt(stage={"attempt_id": "attempt-retired"}, retire_stopped=True)
        self.assert_ended("attempt-retired")

    def test_a_refused_settlement_keeps_the_slot(self):
        self.delivered("attempt-refused", state=["running"])
        refusal = ContractRefusal("refused", "precondition", "settlement exact runtime termination is unproved: running")
        with mock.patch.object(single_worker.intake, "settle_ended_attempt", side_effect=refusal), \
                mock.patch.object(single_worker.workspaces, "release_adopted_workspace"):
            with self.assertRaises(ContractRefusal):
                self.worker().settle_ended_attempt(stage={"attempt_id": "attempt-refused"})
        self.assert_kept("attempt-refused")

    def test_abandonment_and_cancellation_end_the_credential(self):
        self.delivered("attempt-abandoned", state=["running"])
        worker = self.worker()
        worker._abandon_attempt_over = lambda opened, **kwargs: self.ends("attempt-abandoned")()
        worker.abandon_attempt(attempt_id="attempt-abandoned", reason="owner", stage={"attempt_id": "attempt-abandoned"})
        self.assert_ended("attempt-abandoned")

    def test_the_ordinary_ending_ends_it_and_a_held_ending_keeps_it(self):
        self.delivered("attempt-ending", state=["running"])
        worker = self.worker()
        worker._ending = lambda stage, job: {"state": "held"}
        worker.ending({"attempt_id": "attempt-ending"}, None)
        self.assert_kept("attempt-ending")
        worker._ending = lambda stage, job: self.ends("attempt-ending")()
        worker.ending({"attempt_id": "attempt-ending"}, None)
        self.assert_ended("attempt-ending")

    def test_a_start_failure_after_delivery_is_ended_by_the_prelaunch_settlements(self):
        self.delivered("attempt-unstarted")
        self.delivered("attempt-fenced")
        worker = self.worker()

        def settled(attempt_id):
            def act(*args, **kwargs):
                attempts.observe(self.store, attempt_id=attempt_id, axis="cleanup", value="complete")
                return {"settled": attempt_id}
            return act
        with mock.patch.object(single_worker.intake, "settle_fenced_unstarted", side_effect=settled("attempt-unstarted")):
            worker.settle_unstarted_attempt({"attempt_id": "attempt-unstarted"})
        self.assert_ended("attempt-unstarted")
        worker._assignment_ended = lambda expect: False
        worker.fence_unstarted_attempt = lambda stage, reason: None
        runtime = dict(attempts.attempt_runtime_of(self.store, "attempt-fenced"), assignment={})
        with mock.patch.object(single_worker, "attempt_runtime_of", return_value=runtime), \
                mock.patch("baton_v12.worker_manager.intake.release_prelaunch_review", return_value=None), \
                mock.patch.object(single_worker.intake, "settle_fenced_unstarted", side_effect=settled("attempt-fenced")):
            worker.settle_prelaunch_custody({"attempt_id": "attempt-fenced"}, reason="cancelled")
        self.assert_ended("attempt-fenced")

    def test_a_runtime_observed_destroyed_ends_it_and_a_running_one_keeps_it(self):
        self.delivered("attempt-observed", state=["running"])
        worker = self.worker()
        worker._enqueue_activity = lambda attempt_id: None
        worker.group = None
        recorded = dict(attempts.attempt_runtime_of(self.store, "attempt-observed"), runtime_id="runtime-attempt-observed")
        reads = lambda store, attempt_id: dict(recorded, execution_runtime=attempts.attempt_runtime_of(
            store, attempt_id)["execution_runtime"])
        with mock.patch.object(single_worker, "attempt_runtime_of", side_effect=reads), \
                mock.patch.object(single_worker.workspaces, "assignment_workspace", return_value={}), \
                mock.patch.object(single_worker, "reconcile_runtime", return_value={}):
            self.assertEqual(worker.refresh_runtime({"attempt_id": "attempt-observed"}), {"execution_runtime": "running"})
            self.assert_kept("attempt-observed")
        with mock.patch.object(single_worker, "attempt_runtime_of", side_effect=reads), \
                mock.patch.object(single_worker.workspaces, "assignment_workspace", return_value={}), \
                mock.patch.object(single_worker, "reconcile_runtime", side_effect=lambda *a, **k: self.ends("attempt-observed")()):
            self.assertEqual(worker.refresh_runtime({"attempt_id": "attempt-observed"}), {"execution_runtime": "destroyed"})
        self.assert_ended("attempt-observed")


if __name__ == "__main__":
    unittest.main()
