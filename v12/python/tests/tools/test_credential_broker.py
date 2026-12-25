"""Job 03B: one host-side refresher per provider account (owner option A).

SIMULATED PROVIDER. `RotatingProvider` is a deterministic fake of a provider's
OAuth token service with refresh-token rotation and reuse detection: a refresh
token works once, and presenting an already-rotated one revokes the whole token
family, which is how the deployed Runs died. No live provider is called.

The real reader (`UserCredentialSources.resolve_file`), the real broker and the
real Codex seeded-refreshed leaf replacement (`provider_policy.home.prepare`)
are exercised.
"""

import base64
import io
import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

from baton_v12.provider_policy import home as provider_home
from tools import credential_broker, user_credentials

T0 = 1800000000
ENDPOINT = "https://auth.invalid/oauth/token"
CLIENT = "fixture-client"
# Job 0A9: every delivery names the provider-turn ceiling it must outlive; these cases deliver for the floor's.
FLOOR = user_credentials.RunCeiling.fixed(user_credentials.MIN_WORKER_VALIDITY_SECONDS)


class Clock:
    def __init__(self):
        self.now = float(T0)
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.now

    def advance(self, seconds):
        with self.lock:
            self.now += seconds


def _jwt(claims):
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'none'})}.{part(claims)}.fixture-signature"


class RotatingProvider:
    """Fake token service. Thread-safe. Never a live endpoint."""

    def __init__(self, clock, *, kind, lifetime):
        self.clock, self.kind, self.lifetime = clock, kind, lifetime
        self.lock = threading.Lock()
        self.serial = 0
        self.live_refresh = None
        self.used_refresh = set()
        self.access = {}
        self.issued_refresh = []
        self.revoked = False
        self.refreshes = 0

    def _issue(self):
        self.serial += 1
        now = self.clock()
        refresh = f"rt-fixture-{self.kind}-{self.serial}-never-a-live-token"
        if self.kind == "codex":
            access = _jwt({"iat": int(now), "exp": int(now) + self.lifetime, "n": self.serial})
        else:
            access = f"sk-ant-oat01-fixture-{self.serial}"
        self.access[access] = now + self.lifetime
        self.live_refresh = refresh
        self.issued_refresh.append(refresh)
        return access, refresh

    def login(self):
        with self.lock:
            return self._issue()

    def refresh(self, *, token_endpoint, client_id, refresh_token, scope=None):
        with self.lock:
            assert token_endpoint == ENDPOINT and client_id == CLIENT
            if self.revoked or refresh_token != self.live_refresh:
                # Reuse of a rotated refresh token: the whole family is revoked.
                self.revoked = True
                raise credential_broker.BrokerRefusal("refresh token was revoked")
            self.used_refresh.add(refresh_token)
            self.refreshes += 1
            access, refresh = self._issue()
            answer = {"access_token": access, "refresh_token": refresh, "expires_in": self.lifetime}
            if self.kind == "codex":
                answer["id_token"] = _jwt({"sub": "fixture"})
            return answer

    def accepts(self, access):
        with self.lock:
            return not self.revoked and access in self.access and self.access[access] > self.clock()


def _claude_source(access, refresh, expires_at):
    return {"claudeAiOauth": {"accessToken": access, "refreshToken": refresh, "expiresAt": int(expires_at * 1000),
                              "scopes": ["user:inference", "user:profile"], "subscriptionType": "max"}}


def _codex_source(access, refresh, last_refresh):
    return {"OPENAI_API_KEY": None, "tokens": {"id_token": _jwt({"sub": "fixture"}), "access_token": access,
            "refresh_token": refresh, "account_id": "fixture-account"},
            "last_refresh": credential_broker._rfc3339(last_refresh)}


def _access_of(kind, delivered):
    document = json.loads(delivered)
    return document["claudeAiOauth"]["accessToken"] if kind == "claude" else document["tokens"]["access_token"]


def into_ended_root(parent, call, holder=None):
    """Owner ruling 2026-12-24: `call()` as a delivery into the credential root `holder` (the broker leases the token
    to it while it exists). With none, a root made under `parent` for this delivery alone and removed right after,
    as an attempt that ended. Shared by every test that delivers through the reader directly."""
    from baton_v12.worker_manager.credentials import DELIVERING_INTO
    ended = holder is None
    holder = tempfile.mkdtemp(prefix="holder-", dir=parent) if ended else holder
    entered = DELIVERING_INTO.set(holder)
    try:
        return call()
    finally:
        DELIVERING_INTO.reset(entered)
        if ended:
            os.rmdir(holder)


class _Account(unittest.TestCase):
    kind = None
    lifetime = None

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="broker-")
        self.addCleanup(self._clean)
        self.clock = Clock()
        self.provider = RotatingProvider(self.clock, kind=self.kind, lifetime=self.lifetime)
        access, refresh = self.provider.login()
        self.source = os.path.join(self.root, "account.json")
        document = (_claude_source(access, refresh, self.clock() + self.lifetime) if self.kind == "claude"
                    else _codex_source(access, refresh, self.clock()))
        self._private(self.source, json.dumps(document))
        self.registry = os.path.join(self.root, "registry.json")
        self._private(self.registry, json.dumps({"schema": user_credentials.SCHEMA, "sources": [{
            "provider": f"{self.kind}-subscription", "reference": "shared-account", "path": self.source,
            "format": f"{self.kind}-oauth-broker", "token_endpoint": ENDPOINT, "client_id": CLIENT}]}))
        patcher = mock.patch.object(credential_broker.time, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        user_time = mock.patch.object(user_credentials.time, "time", self.clock)
        user_time.start()
        self.addCleanup(user_time.stop)

    def _clean(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def _private(self, place, text):
        with open(os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            stream.write(text)

    def deliver(self, holder=None, ceiling=None):
        """One delivery into the credential root `holder`, else into one that ends at once (`into_ended_root`)."""
        reader = user_credentials.UserCredentialSources(self.registry, max_bearer=4096, refresher=self.provider.refresh)
        return into_ended_root(self.root, lambda: reader.for_run(ceiling or FLOOR).resolve_file(f"{self.kind}-subscription", "shared-account"), holder)

    def holder(self, name):
        place = os.path.join(self.root, name)
        os.mkdir(place, 0o700)
        return place

    def refresh_due(self):
        """Advance the clock just into the broker's refresh window of the stored token."""
        with open(self.source, "rb") as stream:
            document = json.loads(stream.read())
        shape = credential_broker._SHAPES[f"{self.kind}-oauth-broker"]
        self.clock.advance(shape.remaining(document, self.clock()) - user_credentials.MIN_WORKER_VALIDITY_SECONDS
                           - credential_broker.MIN_REFRESH_MARGIN_SECONDS + 60)

    def assert_no_refresh_token(self, delivered):
        for token in self.provider.issued_refresh:
            self.assertNotIn(token.encode(), delivered)


class _TwoRunsSurvive:
    """Mixin: two concurrent Runs on one account survive several refresh cycles."""

    cycles = 4

    def run_attempt(self, run, results, holder=None):
        delivered = self.deliver(holder)
        self.assert_no_refresh_token(delivered)
        results[run] = delivered

    def test_two_concurrent_runs_survive_several_refresh_cycles(self):
        homes = {run: os.path.join(self.root, f"home-{run}") for run in ("run-a", "run-b")}
        for place in homes.values():
            os.mkdir(place, 0o700)
        start = self.provider.refreshes
        for cycle in range(self.cycles):
            results = {}
            barrier = threading.Barrier(2)
            # Owner ruling 2026-12-24: each Run's attempt holds its credential root while it runs; it ends below,
            # before the token ages into the refresh window, so the next cycle's refresh revokes nobody's token.
            holders = {run: self.holder(f"root-{run}-{cycle}") for run in homes}

            def attempt(run):
                barrier.wait()
                self.run_attempt(run, results, holders[run])
            threads = [threading.Thread(target=attempt, args=(run,)) for run in homes]
            for one in threads:
                one.start()
            for one in threads:
                one.join()
            self.assertEqual(set(results), set(homes))
            for run, delivered in results.items():
                self.place_in_home(homes[run], delivered)
            # Both Runs keep working for the whole provider bound.
            for step in range(4):
                for run in homes:
                    self.assertTrue(self.provider.accepts(_access_of(self.kind, self.home_bytes(homes[run]))),
                                    f"{run} lost its credential in cycle {cycle}")
                self.clock.advance(1800)
            for place in holders.values():
                os.rmdir(place)  # the attempts end: their credential roots are torn down
            # Let the access token age into the broker's refresh window.
            self.clock.advance(self.lifetime - 7200 - credential_broker.MIN_REFRESH_MARGIN_SECONDS)
        self.assertFalse(self.provider.revoked)
        # One refresher: at most one refresh per cycle, never one per Run.
        self.assertGreaterEqual(self.provider.refreshes - start, self.cycles - 1)
        self.assertLessEqual(self.provider.refreshes - start, self.cycles)
        for place in homes.values():
            for folder, _, names in os.walk(place):
                for name in names:
                    with open(os.path.join(folder, name), "rb") as stream:
                        self.assert_no_refresh_token(stream.read())
        self.assertEqual(stat.S_IMODE(os.stat(self.source).st_mode), 0o600)
        # The source holds the one live refresh token and nothing else holds it.
        with open(self.source, "rb") as stream:
            self.assertIn(self.provider.live_refresh.encode(), stream.read())

    def test_simultaneous_stale_deliveries_refresh_once(self):
        self.clock.advance(self.lifetime - 60)
        start = self.provider.refreshes
        results = {}
        barrier = threading.Barrier(6)

        def attempt(run):
            barrier.wait()
            self.run_attempt(run, results)
        threads = [threading.Thread(target=attempt, args=(f"run-{n}",)) for n in range(6)]
        for one in threads:
            one.start()
        for one in threads:
            one.join()
        self.assertEqual(len(results), 6)
        self.assertEqual(self.provider.refreshes - start, 1)
        self.assertEqual(len({_access_of(self.kind, one) for one in results.values()}), 1)
        self.assertFalse(self.provider.revoked)

    def test_the_fake_models_the_defect_when_workers_refresh(self):
        """Control: two holders of one refresh token refreshing independently revoke the family."""
        with open(self.source, "rb") as stream:
            document = json.loads(stream.read())
        token = (document["claudeAiOauth"]["refreshToken"] if self.kind == "claude" else document["tokens"]["refresh_token"])
        self.provider.refresh(token_endpoint=ENDPOINT, client_id=CLIENT, refresh_token=token)
        with self.assertRaises(credential_broker.BrokerRefusal):
            self.provider.refresh(token_endpoint=ENDPOINT, client_id=CLIENT, refresh_token=token)
        self.assertTrue(self.provider.revoked)

    def test_a_failed_refresh_refuses_without_naming_a_token(self):
        self.clock.advance(self.lifetime)
        self.provider.revoked = True
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            self.deliver()
        for token in [*self.provider.issued_refresh, *self.provider.access]:
            self.assertNotIn(token, str(caught.exception))
        self.assertNotIn(self.root, str(caught.exception))

    def test_a_group_readable_source_is_refused(self):
        os.chmod(self.source, 0o640)
        with self.assertRaises(user_credentials.SourceRefusal):
            self.deliver()


class _LeasedLogin:
    """Owner ruling 2026-12-24: a refresh revokes the access token delivered before it, so every delivery leases the
    token to its credential root, and a delivery that would refresh the login waits while another lease is live."""

    def leases(self):
        with open(self.source + ".broker-leases", "rb") as stream:
            return json.loads(stream.read())

    def test_a_refresh_waits_while_another_holder_runs_and_goes_ahead_when_it_ends(self):
        first = self.holder("attempt-one")
        held = _access_of(self.kind, self.deliver(first))
        self.assertEqual(stat.S_IMODE(os.stat(self.source + ".broker-leases").st_mode), 0o600)
        lease, = self.leases().values()
        self.assertEqual((lease["holder"], lease["attempt"]), (first, "attempt-one"))
        self.refresh_due()
        start = self.provider.refreshes
        with self.assertRaises(user_credentials.LoginInUse) as caught:
            self.deliver(self.holder("attempt-two"))
        self.assertIn("is in use by attempt attempt-one; refreshing it now would revoke that token", str(caught.exception))
        self.assertNotIn(self.root, str(caught.exception))
        self.assertEqual((caught.exception.account, [one["attempt"] for one in caught.exception.holders]),
                         (os.path.basename(self.root), ["attempt-one"]))
        self.assertEqual(self.provider.refreshes, start)
        self.assertTrue(self.provider.accepts(held), "the running holder's token was revoked")
        asked = dict(format=f"{self.kind}-oauth-broker", token_endpoint=ENDPOINT, client_id=CLIENT,
                     min_validity_seconds=user_credentials.MIN_WORKER_VALIDITY_SECONDS)
        # The gate's read is the broker's own decision, and it changes nothing.
        before = self.leases()
        self.assertEqual([one["attempt"] for one in credential_broker.in_use(self.source, **asked)], ["attempt-one"])
        self.assertEqual(self.leases(), before)
        # An operator's refresh takes no lease and waits the same way.
        with self.assertRaises(credential_broker.LoginInUse):
            credential_broker.access_only(self.source, format=f"{self.kind}-oauth-broker", refresher=self.provider.refresh,
                                          min_validity_seconds=user_credentials.MIN_WORKER_VALIDITY_SECONDS,
                                          token_endpoint=ENDPOINT, client_id=CLIENT)
        # The holder ends (its credential root is torn down): the next delivery refreshes and takes its own lease.
        os.rmdir(first)
        fresh = _access_of(self.kind, self.deliver(os.path.join(self.root, "attempt-two")))
        self.assertNotEqual(fresh, held)
        self.assertEqual(self.provider.refreshes, start + 1)
        self.assertEqual([one["attempt"] for one in self.leases().values()], ["attempt-two"])
        for token in [*self.provider.issued_refresh, *self.provider.access]:
            with open(self.source + ".broker-leases") as stream:
                self.assertNotIn(token, stream.read())

    def asked(self, **given):
        return dict(format=f"{self.kind}-oauth-broker", token_endpoint=ENDPOINT, client_id=CLIENT,
                    min_validity_seconds=user_credentials.MIN_WORKER_VALIDITY_SECONDS, **given)

    def test_a_crashed_attempts_own_lease_never_blocks_its_retry(self):
        """Owner, round 4: a crash between materialization and the runtime start leaves the attempt's credential root
        and its lease. Its retry names that same root, so the gate and the delivery leave its own lease out."""
        root = self.holder("attempt-crashed")
        held = _access_of(self.kind, self.deliver(root))
        self.refresh_due()
        self.assertEqual([one["attempt"] for one in credential_broker.in_use(self.source, **self.asked())], ["attempt-crashed"])
        self.assertEqual(credential_broker.in_use(self.source, **self.asked(holder=root)), [])
        start = self.provider.refreshes
        retried = _access_of(self.kind, self.deliver(root))
        self.assertNotEqual(retried, held)
        self.assertEqual(self.provider.refreshes, start + 1)
        lease, = self.leases().values()
        self.assertEqual(lease["holder"], root)

    def test_the_gate_read_is_read_only_and_proves_the_directories_it_opened(self):
        """Owner, round 4: the peek creates and writes nothing (not even the lock of a login never delivered from),
        and asks the same directory proof a delivery asks."""
        listing = lambda: sorted(os.listdir(self.root))
        before = listing()
        seen = []
        self.assertEqual(credential_broker.in_use(self.source, **self.asked(proved=lambda *found: seen.append(found))), [])
        self.assertEqual((listing(), len(seen)), (before, 1))
        self.deliver(self.holder("attempt-one"))
        self.refresh_due()
        files = {name: os.stat(os.path.join(self.root, name)).st_mtime_ns for name in listing()}
        with open(self.source + ".broker-leases", "rb") as stream:
            leases = stream.read()

        def refuse(*found):
            raise user_credentials.SelectionChanged("another directory now")
        self.assertEqual(credential_broker.in_use(self.source, **self.asked(proved=refuse)), [])  # the delivery says why
        self.assertEqual(len(credential_broker.in_use(self.source, **self.asked())), 1)
        self.assertEqual({name: os.stat(os.path.join(self.root, name)).st_mtime_ns for name in listing()}, files)
        with open(self.source + ".broker-leases", "rb") as stream:
            self.assertEqual(stream.read(), leases)

    def test_a_delivery_that_needs_no_refresh_shares_the_token(self):
        first, second = self.holder("attempt-one"), self.holder("attempt-two")
        self.assertEqual(_access_of(self.kind, self.deliver(first)), _access_of(self.kind, self.deliver(second)))
        self.assertEqual(sorted(one["attempt"] for one in self.leases().values()), ["attempt-one", "attempt-two"])

    def test_a_crashed_holders_lease_is_void_once_its_token_expired(self):
        self.deliver(self.holder("attempt-crashed"))  # its root stays: the holder never ended
        self.clock.advance(self.lifetime + 60)
        start = self.provider.refreshes
        self.deliver(self.holder("attempt-next"))
        self.assertEqual(self.provider.refreshes, start + 1)
        self.assertEqual([one["attempt"] for one in self.leases().values()], ["attempt-next"])

    def test_an_unreadable_lease_file_names_its_fix(self):
        self._private(self.source + ".broker-leases", "not json")
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            self.deliver()
        self.assertIn("lease file account.json.broker-leases cannot be read; once every attempt delivered from this login "
                      "has ended, remove it", str(caught.exception))
        self.assertNotIn(self.root, str(caught.exception))


class _RefreshCrashSafety:
    """Mixin: a spent grant never leaves a used refresh token stored."""

    def test_a_malformed_answer_keeps_the_newest_refresh_token(self):
        self.clock.advance(self.lifetime)
        honest = self.provider.refresh

        def malformed(**kwargs):
            answer = honest(**kwargs)
            answer.pop("expires_in", None)
            answer["access_token"] = "not a token"
            return answer
        reader = user_credentials.UserCredentialSources(self.registry, max_bearer=4096, refresher=malformed)
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            reader.for_run(FLOOR).resolve_file(f"{self.kind}-subscription", "shared-account")
        for token in self.provider.issued_refresh:
            self.assertNotIn(token, str(caught.exception))
        with open(self.source, "rb") as stream:
            self.assertIn(self.provider.live_refresh.encode(), stream.read())
        self.assertEqual(stat.S_IMODE(os.stat(self.source).st_mode), 0o600)
        delivered = self.deliver()
        self.assertFalse(self.provider.revoked)
        self.assertTrue(self.provider.accepts(_access_of(self.kind, delivered)))
        self.assert_no_refresh_token(delivered)

    def test_a_refresh_stays_in_the_account_directory_it_opened(self):
        """Job 06F. The account directory is reached through a link that is moved while the refresh runs: the lock,
        marker and rotated login all stay where the login was read, and the other directory is never touched."""
        first, second, link = (os.path.join(self.root, one) for one in ("first", "second", "link"))
        for place in (first, second):
            os.mkdir(place, 0o700)
        os.rename(self.source, os.path.join(first, "login.json"))
        self._private(os.path.join(second, "login.json"), "another account, never read")
        os.symlink(first, link)

        def moved(**kwargs):
            os.unlink(link)
            os.symlink(second, link)
            return self.provider.refresh(**kwargs)

        self.clock.advance(self.lifetime)
        delivered = credential_broker.access_only(
            os.path.join(link, "login.json"), format=f"{self.kind}-oauth-broker", min_validity_seconds=7200, refresher=moved,
            token_endpoint=ENDPOINT, client_id=CLIENT, clock=self.clock)
        self.assertTrue(self.provider.accepts(_access_of(self.kind, delivered)))
        self.assertEqual(sorted(os.listdir(first)), ["login.json", "login.json.broker-lock"])
        with open(os.path.join(first, "login.json"), "rb") as stream:
            self.assertEqual(_access_of(self.kind, stream.read()), _access_of(self.kind, delivered))
        self.assertEqual(os.listdir(second), ["login.json"])
        with open(os.path.join(second, "login.json")) as stream:
            self.assertEqual(stream.read(), "another account, never read")

    def test_a_spent_grant_without_an_answer_demands_relogin(self):
        self.clock.advance(self.lifetime)
        honest = self.provider.refresh

        def lost(**kwargs):
            honest(**kwargs)
            raise credential_broker.RefreshUncertain("the account refresh got no answer (TimeoutError)")
        reader = user_credentials.UserCredentialSources(self.registry, max_bearer=4096, refresher=lost)
        for _ in range(2):
            with self.assertRaises(user_credentials.SourceRefusal) as caught:
                reader.for_run(FLOOR).resolve_file(f"{self.kind}-subscription", "shared-account")
            self.assertIn("re-login the broker source", str(caught.exception))
        # The spent token was never presented again.
        self.assertFalse(self.provider.revoked)

    def http_reader(self, status, body, *, spend):
        honest = self.provider.refresh

        def opener(request, timeout):
            if spend:
                # The backend commits the rotation, then the gateway fails.
                sent = json.loads(request.data)
                honest(token_endpoint=ENDPOINT, client_id=CLIENT, refresh_token=sent["refresh_token"])
            raise urllib.error.HTTPError(request.full_url, status, "fixture", {}, io.BytesIO(body))
        return user_credentials.UserCredentialSources(
            self.registry, max_bearer=4096, refresher=credential_broker.HttpRefresher(opener=opener))

    def test_a_gateway_5xx_after_rotation_keeps_the_marker(self):
        self.clock.advance(self.lifetime)
        for status in (502, 504, 302, 503):
            reader = self.http_reader(status, b"", spend=status == 503)
            with self.assertRaises(user_credentials.SourceRefusal) as caught:
                reader.for_run(FLOOR).resolve_file(f"{self.kind}-subscription", "shared-account")
            self.assertIn("re-login the broker source", str(caught.exception))
            self.assertTrue(os.path.lexists(self.source + ".broker-inflight"))
            if status != 503:
                # Fixture only: these grants were not spent; clear to probe the next status.
                os.unlink(self.source + ".broker-inflight")
        # The next ordinary delivery refuses too; the spent token is never reused.
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            self.deliver()
        self.assertIn("re-login the broker source", str(caught.exception))
        self.assertFalse(self.provider.revoked)

    def test_a_400_invalid_grant_is_definite_and_clears_the_marker(self):
        self.clock.advance(self.lifetime)
        reader = self.http_reader(400, b'{"error": "invalid_grant"}', spend=False)
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            reader.for_run(FLOOR).resolve_file(f"{self.kind}-subscription", "shared-account")
        self.assertNotIn("re-login", str(caught.exception))
        self.assertFalse(os.path.lexists(self.source + ".broker-inflight"))
        self.assertFalse(self.provider.revoked)
        self.assertTrue(self.provider.accepts(_access_of(self.kind, self.deliver())))

    def test_the_refresh_request_has_the_cli_shape(self):
        # 03O: the exact request; urllib's default "Python-urllib" User-Agent drew a live 403.
        self.clock.advance(self.lifetime)
        seen = []
        honest = self.provider.refresh

        class Answer(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def opener(request, timeout):
            seen.append(request)
            sent = json.loads(request.data)
            answer = honest(token_endpoint=ENDPOINT, client_id=CLIENT, refresh_token=sent["refresh_token"])
            return Answer(json.dumps(answer).encode())
        reader = user_credentials.UserCredentialSources(
            self.registry, max_bearer=4096, refresher=credential_broker.HttpRefresher(opener=opener))
        reader.for_run(FLOOR).resolve_file(f"{self.kind}-subscription", "shared-account")
        self.assertEqual(len(seen), 1)
        request = seen[0]
        self.assertEqual((request.full_url, request.get_method()), (ENDPOINT, "POST"))
        headers = {name.lower(): value for name, value in request.header_items()}
        self.assertEqual(headers, {"content-type": "application/json", "accept": "application/json",
                                   "user-agent": credential_broker.USER_AGENT})
        self.assertNotIn("python-urllib", credential_broker.USER_AGENT.lower())
        expected = {"grant_type", "refresh_token", "client_id"} | ({"scope"} if self.kind == "claude" else set())
        sent = json.loads(request.data)
        self.assertEqual(set(sent), expected)
        self.assertEqual((sent["grant_type"], sent["client_id"]), ("refresh_token", CLIENT))
        if self.kind == "claude":
            self.assertEqual(sent["scope"], "user:inference user:profile")

    def test_a_403_keeps_the_login_and_names_its_next_step(self):
        self.clock.advance(self.lifetime)
        reader = self.http_reader(403, b"<html>blocked</html>", spend=False)
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            reader.for_run(FLOOR).resolve_file(f"{self.kind}-subscription", "shared-account")
        message = str(caught.exception)
        self.assertIn("status 403", message)
        self.assertNotIn("re-login the broker source", message)
        self.assertIn("baton-v12-stack account refresh <account> --instance <instance.json> --request-id <new-uuid>", message)
        self.assertIn("baton-v12-stack account login <account> --instance <instance.json>", message)
        self.assertFalse(os.path.lexists(self.source + ".broker-inflight"))
        self.assertFalse(self.provider.revoked)
        self.assertTrue(self.provider.accepts(_access_of(self.kind, self.deliver())))

    def test_a_non_object_answer_keeps_the_marker(self):
        self.clock.advance(self.lifetime)
        reader = user_credentials.UserCredentialSources(self.registry, max_bearer=4096, refresher=lambda **kwargs: ["x"])
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            reader.for_run(FLOOR).resolve_file(f"{self.kind}-subscription", "shared-account")
        self.assertIn("re-login the broker source", str(caught.exception))
        self.assertTrue(os.path.lexists(self.source + ".broker-inflight"))


class _RunCeiling:
    """Job 0A9 (Drift, 2026-12-24; review r1): the delivered token must outlive the delivering Run's own provider-turn
    ceiling plus the broker margin (`credential_broker.required_seconds`, the one threshold) -- shorter or longer than
    7200, which applies only where no Run is known. A freshly refreshed token that still does not is refused before
    launch, naming the ceiling and the token's lifetime, with its exits as data."""

    CEILING = 14400

    def stored_remaining(self):
        with open(self.source, "rb") as stream:
            document = json.loads(stream.read())
        return credential_broker._SHAPES[f"{self.kind}-oauth-broker"].remaining(document, self.clock())

    def test_the_one_value_is_max_floor_ceiling_and_the_one_threshold_adds_the_margin(self):
        margin, floor = credential_broker.MIN_REFRESH_MARGIN_SECONDS, user_credentials.MIN_WORKER_VALIDITY_SECONDS
        for turn, expected in ((3600, floor), (floor, floor), (self.CEILING, self.CEILING)):
            ceiling = user_credentials.RunCeiling.fixed(turn)
            self.assertEqual(user_credentials.delivery_validity_seconds(ceiling), expected)
            self.assertEqual(credential_broker.required_seconds(expected), expected + margin)
            self.assertEqual(user_credentials.required_validity_seconds(ceiling), expected + margin)

    def test_a_delivery_without_a_ceiling_refuses_before_anything_is_read(self):
        """Owner rule (round 4): no silent default -- the unbound reader delivers no brokered credential."""
        start = self.provider.refreshes
        reader = user_credentials.UserCredentialSources(self.registry, max_bearer=4096, refresher=self.provider.refresh)
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            into_ended_root(self.root, lambda: reader.resolve_file(f"{self.kind}-subscription", "shared-account"))
        self.assertIn("names no Run provider-turn ceiling", str(caught.exception))
        self.assertEqual(self.provider.refreshes, start)
        self.assertFalse(os.path.exists(self.source + ".broker-leases"))

    def test_a_14400_second_run_is_never_delivered_a_token_that_cannot_outlive_it_with_the_margin(self):
        """Owner rule (round 4), the reader's path: four hours left is enough for the floor, not for 14400 + 1800."""
        self.clock.advance(self.stored_remaining() - self.CEILING)
        start = self.provider.refreshes
        short = _access_of(self.kind, self.deliver())
        self.assertEqual(self.provider.refreshes, start)
        delivered = self.deliver(ceiling=user_credentials.RunCeiling.fixed(self.CEILING))
        self.assertEqual(self.provider.refreshes, start + 1)
        self.assertNotEqual(_access_of(self.kind, delivered), short)
        self.assertTrue(self.provider.accepts(_access_of(self.kind, delivered)))
        self.assertGreaterEqual(self.stored_remaining(), credential_broker.required_seconds(self.CEILING))

    def test_a_refreshed_token_that_outlives_the_ceiling_but_not_the_margin_is_refused(self):
        self.refresh_due()
        ceiling = int(self.stored_remaining_after_refresh()) - credential_broker.MIN_REFRESH_MARGIN_SECONDS // 2
        with self.assertRaises(user_credentials.TooShortForTurn) as caught:
            self.deliver(ceiling=user_credentials.RunCeiling.fixed(ceiling))
        lived = int(self.stored_remaining())
        self.assertGreaterEqual(lived, ceiling)
        self.assertEqual((caught.exception.turn, caught.exception.lifetime, caught.exception.needed),
                         (ceiling, lived, credential_broker.required_seconds(ceiling)))
        self.assertEqual(caught.exception.longest_turn, lived - credential_broker.MIN_REFRESH_MARGIN_SECONDS)

    def stored_remaining_after_refresh(self):
        """What a freshly refreshed token lives (the fake provider's lifetime; Codex: capped by its age limit)."""
        return min(self.lifetime, credential_broker.CODEX_REFRESH_AGE_SECONDS) if self.kind == "codex" else self.lifetime

    def test_a_ceiling_the_refreshed_token_cannot_outlive_refuses_naming_both(self):
        self.refresh_due()
        start = self.provider.refreshes
        ceiling = self.lifetime + 3600
        with self.assertRaises(user_credentials.TooShortForTurn) as caught:
            self.deliver(ceiling=user_credentials.RunCeiling.fixed(ceiling))
        self.assertEqual(self.provider.refreshes, start + 1)
        said = str(caught.exception)
        lived = int(self.stored_remaining())
        self.assertIn(f"this Run's provider-turn ceiling is {ceiling} seconds", said)
        self.assertIn(f"freshly refreshed token lives {lived} seconds", said)
        self.assertIn("nothing was delivered and nothing was launched", said)
        self.assertNotIn(self.root, said)
        for token in [*self.provider.issued_refresh, *self.provider.access]:
            self.assertNotIn(token, said)
        with self.assertRaises(credential_broker.TooShort) as raw:
            credential_broker.access_only(self.source, format=f"{self.kind}-oauth-broker", refresher=self.provider.refresh,
                                          min_validity_seconds=ceiling, token_endpoint=ENDPOINT, client_id=CLIENT)
        self.assertEqual(raw.exception.needed, credential_broker.required_seconds(ceiling))
        self.assertLess(raw.exception.lifetime, ceiling)

    def too_short(self, ceiling):
        self.refresh_due()
        with self.assertRaises(user_credentials.TooShortForTurn) as caught:
            self.deliver(ceiling=user_credentials.RunCeiling.fixed(ceiling))
        return caught.exception

    def exits_for(self, short, selector="/i/instance.json"):
        from baton_v12.job_manager import account_pause, worker_lock
        from tools import account_identities
        with mock.patch.object(worker_lock, "selector_of", return_value=selector), \
                mock.patch.object(account_pause, "job_of_run", return_value="job-w"):
            return account_identities.too_short_exits(object(), "run-1", short)

    def test_the_recovery_is_cancel_supersede_schedule_lower_and_finish_as_data(self):
        """Review r2 (D, K): a Run keeps its ceiling and `job schedule` starts only a Job with no Run, so the exits
        are the D46 successor path with the lower ceiling, each built by the shared builders (`job_words`,
        `templates.schedule_words`)."""
        from baton_v12 import command_line
        from baton_v12.job_manager import job_words, templates
        from tools import account_identities
        short = self.too_short(self.lifetime + 3600)
        exits = self.exits_for(short)
        self.assertEqual([one["label"] for one in exits], ["cancel", "supersede", "schedule", "finish"])
        cancel, supersede, schedule, finish = exits
        self.assertEqual(cancel["command"][1:], job_words.cancel_run("job-w", "run-1", "/i/instance.json",
                                                                     reason=cancel["command"][-1]))
        self.assertNotIn("fill", cancel)
        self.assertEqual([supersede, finish], job_words.successor_exits("job-w", "/i/instance.json"))
        self.assertEqual(schedule["command"], command_line.argv([*templates.schedule_words("<new-job>", "/i/instance.json"),
                                                                 "--provider-turn-seconds", str(short.longest_turn)]))
        self.assertIn("<new-job>", schedule["fill"])
        self.assertEqual(short.longest_turn, short.lifetime - credential_broker.MIN_REFRESH_MARGIN_SECONDS)
        # Raised as a refusal carrying them, so every printer shows the commands.
        with mock.patch.object(account_identities, "too_short_exits", return_value=exits):
            refusal = account_identities.too_short_refusal(object(), "run-1", short)
        self.assertEqual(refusal.exits, exits)
        self.assertIn("nothing was delivered and nothing was launched", refusal.message)
        # No instance selector: only the cancel, said without a command.
        lone, = self.exits_for(short, selector=None)
        self.assertEqual((lone["label"], lone["command"]), ("cancel", None))

    def test_a_token_below_the_floor_plus_the_margin_fits_no_ceiling_and_the_advice_refreshes(self):
        """Round 5 (D): every ceiling needs max(7200, ceiling) + 1800, at least 9000 seconds. A token living 7200
        (review r4's case) or 8999 seconds fits no ceiling: the advice is the cancel and the command that actually
        refreshes, never a smaller ceiling. At 9000 the longest ceiling it outlives is the floor, 7200."""
        floor, margin = user_credentials.MIN_WORKER_VALIDITY_SECONDS, credential_broker.MIN_REFRESH_MARGIN_SECONDS
        run = user_credentials.RunCeiling.fixed(self.CEILING)

        def short(lifetime):
            return user_credentials.TooShortForTurn("acme:one", credential_broker.TooShort(
                lifetime, user_credentials.required_validity_seconds(run)), run)
        for lifetime in (floor, floor + margin - 1):
            self.assertIsNone(user_credentials.longest_turn(lifetime))
            cancel, refresh = self.exits_for(short(lifetime))
            self.assertEqual((cancel["label"], refresh["label"]), ("cancel", "refresh"))
            self.assertIn("no provider-turn ceiling fits", refresh["text"])
            self.assertIn(str(floor + margin) + " seconds even the shortest ceiling needs", refresh["text"])
            # Round 4 edge: a command that actually refreshes (`account login` skips a healthy saved login).
            self.assertEqual(refresh["command"][1:4], ["account", "refresh", "--instance"])
            self.assertIn("<new-uuid>", refresh["fill"])
        self.assertEqual(user_credentials.longest_turn(floor + margin), floor)
        exits = self.exits_for(short(floor + margin))
        self.assertEqual([one["label"] for one in exits], ["cancel", "supersede", "schedule", "finish"])
        self.assertEqual(exits[2]["command"][-2:], ["--provider-turn-seconds", str(floor)])
        self.assertEqual(user_credentials.required_validity_seconds(user_credentials.RunCeiling.fixed(floor)),
                         floor + margin)


class ClaudeBrokeredAccount(_RunCeiling, _TwoRunsSurvive, _LeasedLogin, _RefreshCrashSafety, _Account):
    """Claude: delivered per attempt, read-only, as the 01K access-only shape."""

    kind = "claude"
    lifetime = 8 * 3600

    def place_in_home(self, home, delivered):
        # Claude's consumer reads the delivered file as-is (mounted read-only).
        self.leaf = os.path.join(home, ".credentials.json")
        if os.path.exists(self.leaf):
            os.unlink(self.leaf)
        with open(os.open(self.leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(delivered)

    def home_bytes(self, home):
        with open(os.path.join(home, ".credentials.json"), "rb") as stream:
            return stream.read()

    def test_the_derivative_is_the_dedicated_worker_shape(self):
        document = json.loads(self.deliver())
        self.assertEqual(set(document), {"claudeAiOauth"})
        self.assertEqual(set(document["claudeAiOauth"]), {"accessToken", "expiresAt", "scopes"})
        self.assertGreater(document["claudeAiOauth"]["expiresAt"] / 1000, self.clock() + 7200)

    def test_03j_mounted_readonly_slot_resolution_delivers_the_access_only_document(self):
        # The Claude mounted-readonly start (single_worker._credential) and
        # CredentialHome.materialize call the PLAIN resolver for the claude
        # slot; the materialized slot is then mounted as .credentials.json.
        reader = user_credentials.UserCredentialSources(self.registry, max_bearer=4096, refresher=self.provider.refresh)
        delivered = reader.for_run(FLOOR)("claude-subscription", "shared-account")
        self.assertIs(type(delivered), str)
        self.assertLessEqual(len(delivered), 4096)
        self.assert_no_refresh_token(delivered.encode())
        document = json.loads(delivered)
        self.assertEqual(set(document["claudeAiOauth"]), {"accessToken", "expiresAt", "scopes"})
        self.assertTrue(self.provider.accepts(document["claudeAiOauth"]["accessToken"]))
        self.assertEqual(delivered.encode(), self.deliver())


class CodexBrokeredAccount(_RunCeiling, _TwoRunsSurvive, _LeasedLogin, _RefreshCrashSafety, _Account):
    """Codex: seeded-refreshed retained home; the leaf is replaced at 0600 per attempt."""

    kind = "codex"
    lifetime = 10 * 24 * 3600

    def place_in_home(self, home, delivered):
        staged = os.path.join(self.root, "delivered-" + os.path.basename(home))
        if os.path.exists(staged):
            os.unlink(staged)
        with open(os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640), "wb") as stream:
            stream.write(delivered)
        os.makedirs(os.path.join(home, "codex"), mode=0o700, exist_ok=True)
        os.makedirs(os.path.join(home, "sessions"), mode=0o700, exist_ok=True)
        conversation = os.path.join(home, "sessions", "kept.jsonl")
        if not os.path.exists(conversation):
            with open(conversation, "w") as stream:
                stream.write("{}\n")
        provider_home.prepare(home, credential_path="codex/auth.json", delivered=staged, mode="seeded-refreshed")
        leaf = os.path.join(home, "codex", "auth.json")
        self.assertEqual(stat.S_IMODE(os.stat(leaf).st_mode), 0o600)
        self.assertTrue(os.path.exists(conversation))

    def home_bytes(self, home):
        with open(os.path.join(home, "codex", "auth.json"), "rb") as stream:
            return stream.read()

    def test_03j_a_token_slot_is_refused_with_its_exit(self):
        reader = user_credentials.UserCredentialSources(self.registry, max_bearer=4096, refresher=self.provider.refresh)
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            reader("codex-subscription", "shared-account")
        self.assertIn("only as a subscription-login file", str(caught.exception))
        self.assertIn("select a worker", str(caught.exception))
        self.assertEqual(self.provider.refreshes, 0)

    def test_the_derivative_keeps_codex_shape_and_cannot_refresh(self):
        document = json.loads(self.deliver())
        self.assertEqual(document["tokens"]["refresh_token"], "")
        self.assertEqual(set(document["tokens"]), {"id_token", "access_token", "refresh_token", "account_id"})
        self.assertIn("last_refresh", document)

    def test_age_based_codex_refresh_is_preempted(self):
        # Access token still valid, but its last_refresh nears Codex's own
        # eight-day refresh age: the broker refreshes first.
        self.clock.advance(credential_broker.CODEX_REFRESH_AGE_SECONDS - 3600)
        start = self.provider.refreshes
        document = json.loads(self.deliver())
        self.assertEqual(self.provider.refreshes - start, 1)
        refreshed = credential_broker._instant(document["last_refresh"])
        self.assertEqual(refreshed, self.clock())


    def test_a_holder_keeps_its_lease_past_the_age_deadline_until_its_token_expires(self):
        """Review r2: the broker's eight-day age deadline is when IT refreshes; the delivered token works until its
        own `exp` (ten days here), so the holder's lease lasts that long and a refresh before it waits."""
        first = self.holder("attempt-one")
        held = _access_of(self.kind, self.deliver(first))
        lease, = self.leases().values()
        self.assertEqual(lease["expires_at"], T0 + self.lifetime)
        self.clock.advance(credential_broker.CODEX_REFRESH_AGE_SECONDS + 3600)  # day eight passed, token still valid
        start = self.provider.refreshes
        with self.assertRaises(user_credentials.LoginInUse):
            self.deliver(self.holder("attempt-two"))
        self.assertEqual(self.provider.refreshes, start)
        self.assertTrue(self.provider.accepts(held))
        os.rmdir(first)
        self.deliver(os.path.join(self.root, "attempt-two"))
        self.assertEqual(self.provider.refreshes, start + 1)


if __name__ == "__main__":
    unittest.main()
