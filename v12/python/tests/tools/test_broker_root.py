"""Job 049: a second instance on this box shares the broker root safely.

SIMULATED PROVIDER. `FakeTokenEndpoint` is a deterministic fake OAuth token
endpoint served through `HttpRefresher`'s injectable opener: every refresh
rotates the refresh token, and presenting a spent one is answered 400
invalid_grant AND recorded, so a test can prove no instance ever presented
one. No live endpoint, no Docker, no real home: every root, registry and
instance tree is a case-owned temporary directory holding FAKE logins.
"""

import base64
import contextlib
import fcntl
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

from tools import broker_accounts, broker_custody, creation_ports, credential_broker, provider_checks, user_credentials

ENDPOINT = "https://token.invalid/oauth/token"
CLIENT = "fixture-client"
LIFETIME = 28800
TOOLS = Path(credential_broker.__file__).resolve().parent


def _jwt(claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"e30.{body}.fixture-signature"


class Clock:
    def __init__(self, now):
        self.now = float(now)
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.now

    def advance(self, seconds):
        with self.lock:
            self.now += seconds


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class LockWaiters:
    """Which lock files a locker found HELD by another holder, observed in-process.

    Work 03Q: this used to scan `/proc/locks`, which the first confined
    (Landlock) verification boundary denied, so the suite failed inside it;
    the in-process observation needs no `/proc` at all. Every locker in these cases is a thread of this process calling
    `fcntl.flock`, so the same fact is observed at the call: a blocking lock
    request first tries LOCK_NB, and a BlockingIOError proves the lock was held
    by the other instance when this one asked for it -- it is queued behind
    that holder -- before the ordinary blocking request proceeds unchanged.
    """

    def __init__(self, flock):
        self._flock = flock
        self._condition = threading.Condition()
        self._contended = set()

    def flock(self, fd, operation):
        if operation & (fcntl.LOCK_NB | fcntl.LOCK_UN):
            return self._flock(fd, operation)
        try:
            return self._flock(fd, operation | fcntl.LOCK_NB)
        except BlockingIOError:
            held = os.fstat(fd if type(fd) is int else fd.fileno())
            with self._condition:
                self._contended.add((held.st_dev, held.st_ino))
                self._condition.notify_all()
        return self._flock(fd, operation)

    def forget(self):
        with self._condition:
            self._contended.clear()

    def blocked_on(self, lock_path, seconds=10.0):
        """True once some locker found `lock_path` held and queued behind it."""
        place = os.stat(lock_path)
        key = (place.st_dev, place.st_ino)
        with self._condition:
            if not self._condition.wait_for(lambda: key in self._contended, timeout=seconds):
                return False
            self._contended.discard(key)
            return True


WAITERS = LockWaiters(fcntl.flock)


def blocked_on(lock_path, seconds=10.0):
    return WAITERS.blocked_on(lock_path, seconds)


class FakeTokenEndpoint:
    """A rotating OAuth token endpoint. Thread-safe; never a live service."""

    def __init__(self, clock, kind):
        self.clock, self.kind = clock, kind
        self.lock = threading.Lock()
        self.serial = 0
        self.live = None
        self.issued = []
        self.access = {}
        self.rotations = 0
        self.spent_presented = []
        self.hold_first_until_waiter = None

    def issue(self):
        self.serial += 1
        now = self.clock()
        refresh = f"rt-fixture-{self.kind}-{self.serial}-not-a-live-token"
        access = (_jwt({"exp": int(now) + LIFETIME, "n": self.serial}) if self.kind == "codex"
                  else f"sk-ant-oat01-fixture-{self.serial}")
        self.live = refresh
        self.issued.append(refresh)
        self.access[access] = now + LIFETIME
        return access, refresh

    def open(self, request, timeout):
        assert request.full_url == ENDPOINT and request.get_method() == "POST"
        body = json.loads(request.data)
        assert body["grant_type"] == "refresh_token" and body["client_id"] == CLIENT
        if self.hold_first_until_waiter is not None:
            # Deterministic overlap: answer the first grant only once the other
            # instance is queued on the same account lock.
            waiter, self.hold_first_until_waiter = self.hold_first_until_waiter, None
            assert blocked_on(waiter), "the second instance never waited on the account lock"
        with self.lock:
            if body["refresh_token"] != self.live:
                self.spent_presented.append(body["refresh_token"])
                raise urllib.error.HTTPError(ENDPOINT, 400, "Bad Request", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
            self.rotations += 1
            access, refresh = self.issue()
        answer = {"access_token": access, "refresh_token": refresh, "expires_in": LIFETIME, "token_type": "Bearer"}
        if self.kind == "codex":
            answer["id_token"] = _jwt({"sub": "fixture"})
        return _Answer(json.dumps(answer).encode())

    def accepts(self, access):
        with self.lock:
            return access in self.access and self.access[access] > self.clock()


def _private(place, text):
    os.makedirs(os.path.dirname(place), mode=0o700, exist_ok=True)
    with open(os.open(place, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as stream:
        stream.write(text)


def _login(kind, access, refresh, now, *, account_id="fixture-account"):
    if kind == "claude":
        return {"claudeAiOauth": {"accessToken": access, "refreshToken": refresh, "expiresAt": int((now + 60) * 1000),
                                  "scopes": ["user:inference"]}}
    return {"tokens": {"id_token": _jwt({"sub": "fixture"}), "access_token": _jwt({"exp": int(now) + 60}),
                       "refresh_token": refresh, "account_id": account_id},
            "last_refresh": credential_broker._rfc3339(now)}


def _access_of(kind, delivered):
    document = json.loads(delivered)
    return document["claudeAiOauth"]["accessToken"] if kind == "claude" else document["tokens"]["access_token"]


def _previous_release():
    """A second copy of the broker module, as an older release (contract 1) would carry it."""
    spec = importlib.util.spec_from_file_location("credential_broker_previous_release", TOOLS / "credential_broker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.BROKER_CONTRACT_VERSION = 1
    module.BROKER_CONTRACT_COMPATIBLE = 1
    return module


class _SharedRoot(unittest.TestCase):
    kind = "claude"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="broker-root-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "broker")
        os.mkdir(self.root, 0o700)
        self.instances = os.path.join(self.tmp, "instances")
        os.mkdir(self.instances)
        self.clock = Clock(1800000000)
        for module in (credential_broker, user_credentials):
            patcher = mock.patch.object(module.time, "time", self.clock)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Lock contention is observed in-process, never from /proc/locks.
        patcher = mock.patch.object(fcntl, "flock", WAITERS.flock)
        patcher.start()
        self.addCleanup(patcher.stop)
        WAITERS.forget()
        environment = mock.patch.dict(os.environ, {broker_custody.INSTANCES_ROOT_ENV: self.instances,
                                                   "HOME": os.path.join(self.tmp, "home")})
        environment.start()
        self.addCleanup(environment.stop)
        # A developer shell's selectors must never reach a real root or instance.
        for name in ("BATON_BROKER_ROOT", "BATON_INSTANCE", "BATON_CREDENTIAL_SOURCES", "PROVIDER_CHECKS_CONFIG"):
            os.environ.pop(name, None)
        self.endpoint = FakeTokenEndpoint(self.clock, self.kind)
        access, refresh = self.endpoint.issue()
        self.account = f"{self.kind}-shared"
        self.file = ".credentials.json" if self.kind == "claude" else "auth.json"
        self.source = os.path.join(self.root, self.account, self.file)
        _private(self.source, json.dumps(_login(self.kind, access, refresh, self.clock())))
        os.chmod(os.path.dirname(self.source), 0o700)
        self.registries = {team: self.registry(team) for team in ("team-a", "team-b")}

    def registry(self, team, **extra):
        """One instance's own configuration: its registry names the SHARED root and the shared account."""
        place = os.path.join(self.instances, team, "config", "credential-sources.json")
        document = {"schema": user_credentials.SCHEMA, "broker_root": self.root, "sources": [{
            "provider": "operator-file", "reference": f"{self.kind}-{team}", "path": self.source,
            "format": f"{self.kind}-oauth-broker", "token_endpoint": ENDPOINT, "client_id": CLIENT}]}
        document.update(extra)
        _private(place, json.dumps(document))
        return place

    def reader(self, team):
        return user_credentials.UserCredentialSources(
            self.registries[team], max_bearer=4096,
            refresher=credential_broker.HttpRefresher(opener=self.endpoint.open))

    def deliver(self, team):
        # Owner ruling 2026-12-24: into a credential root that ends with the delivery, as an attempt that finished.
        from tests.tools.test_credential_broker import into_ended_root
        return into_ended_root(self.instances, lambda: self.reader(team).for_run(user_credentials.RunCeiling.fixed(user_credentials.MIN_WORKER_VALIDITY_SECONDS)).resolve_file("operator-file", f"{self.kind}-{team}"))

    def stale(self):
        self.clock.advance(LIFETIME - 60)

    def source_bytes(self):
        with open(self.source, "rb") as stream:
            return stream.read()

    def concurrently(self, **calls):
        results, failures = {}, {}
        WAITERS.forget()
        barrier = threading.Barrier(len(calls))

        def run(name, call):
            barrier.wait()
            try:
                results[name] = call()
            except BaseException as failure:            # noqa: BLE001 - reported below
                failures[name] = failure
        threads = [threading.Thread(target=run, args=item) for item in calls.items()]
        for one in threads:
            one.start()
        for one in threads:
            one.join(60)
        self.assertEqual(failures, {})
        return results

    def assert_working(self, delivered):
        access = _access_of(self.kind, delivered)
        self.assertTrue(self.endpoint.accepts(access))
        for token in self.endpoint.issued:
            self.assertNotIn(token.encode(), delivered if type(delivered) is bytes else delivered.encode())
        return access

    def run_tool(self, module, *argv, **kwargs):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = module.main(list(argv), **kwargs)
        text = out.getvalue()
        for token in self.endpoint.issued:
            self.assertNotIn(token, text)
        return code, text


class TwoInstancesOneRoot(_SharedRoot):
    """Requirement 1: two instance configurations on one root, one refresher per account."""

    def test_two_instances_rotate_once_and_neither_presents_a_spent_token(self):
        lock = self.source + ".broker-lock"
        for cycle in range(3):
            self.stale()
            before = self.endpoint.rotations
            os.close(os.open(lock, os.O_RDWR | os.O_CREAT, 0o600))
            self.endpoint.hold_first_until_waiter = lock
            results = self.concurrently(**{team: (lambda team=team: self.deliver(team)) for team in self.registries})
            self.assertEqual(self.endpoint.rotations - before, 1, f"cycle {cycle}")
            self.assertEqual({self.assert_working(one) for one in results.values()},
                             {_access_of(self.kind, results["team-a"])}, "both instances got the one rotated login")
            # Both instances keep working until the next refresh window, without refreshing again.
            self.clock.advance(1800)
            self.assertEqual({self.assert_working(self.deliver(team)) for team in self.registries},
                             {_access_of(self.kind, results["team-a"])})
            self.assertEqual(self.endpoint.rotations - before, 1)
        self.assertEqual(self.endpoint.spent_presented, [])
        self.assertIn(self.endpoint.live.encode(), self.source_bytes())
        self.assertEqual(json.loads(Path(self.root, credential_broker.CONTRACT_FILE).read_text()),
                         {"schema": credential_broker.CONTRACT_SCHEMA, "version": credential_broker.BROKER_CONTRACT_VERSION,
                          "compatible_with": credential_broker.BROKER_CONTRACT_COMPATIBLE})

    def test_an_operator_refresh_of_one_instance_and_a_delivery_of_the_other_rotate_once(self):
        self.stale()
        lock = self.source + ".broker-lock"
        os.close(os.open(lock, os.O_RDWR | os.O_CREAT, 0o600))
        self.endpoint.hold_first_until_waiter = lock
        refresher = credential_broker.HttpRefresher(opener=self.endpoint.open)
        results = self.concurrently(
            a=lambda: self.deliver("team-a"),
            b=lambda: self.run_tool(broker_accounts, "--root", self.root, "refresh", f"--{self.kind}-endpoint", ENDPOINT,
                                    f"--{self.kind}-client-id", CLIENT, refresher=refresher, clock=self.clock))
        self.assertEqual(results["b"][0], 0, results["b"][1])
        self.assertEqual(self.endpoint.rotations, 1)
        self.assertEqual(self.endpoint.spent_presented, [])
        self.assert_working(results["a"])
        self.assert_working(self.deliver("team-b"))


    def test_control_a_second_copy_in_another_root_presents_a_spent_token(self):
        """Control: the fake detects the defect this Job prevents (one account, two roots, two refreshers)."""
        copy = os.path.join(self.tmp, "second-root", self.account, self.file)
        _private(copy, self.source_bytes().decode())
        self.registries["team-b"] = self.registry("team-b", broker_root=os.path.dirname(os.path.dirname(copy)), sources=[{
            "provider": "operator-file", "reference": f"{self.kind}-team-b", "path": copy,
            "format": f"{self.kind}-oauth-broker", "token_endpoint": ENDPOINT, "client_id": CLIENT}])
        self.stale()
        self.assert_working(self.deliver("team-a"))
        with self.assertRaises(user_credentials.SourceRefusal):
            self.deliver("team-b")
        self.assertEqual(len(self.endpoint.spent_presented), 1)
        self.assertEqual([fault.path for fault in broker_custody.custody_faults(self.root)], [copy])


class TwoInstancesOneRootCodex(TwoInstancesOneRoot):
    kind = "codex"


class NoRefreshTokenLeavesTheBroker(unittest.TestCase):
    """Requirement 2, mechanically: only the broker's own modules name a refresh token."""

    ALLOWED = {"tools/credential_broker.py", "tools/broker_accounts.py", "tools/broker_custody.py",
               "src/baton_v12/contracts/secrets.py"}

    def test_only_the_broker_modules_read_a_refresh_token(self):
        python = TOOLS.parent
        found = set()
        for place in [*python.glob("tools/*.py"), *python.glob("src/**/*.py"), *(python.parent / "worker").glob("**/*.py")]:
            text = place.read_text(encoding="utf-8", errors="replace")
            if any(word in text for word in ("refreshToken", "refresh_token", "_read_locked_source")):
                found.add(str(place.relative_to(python)) if place.is_relative_to(python) else str(place))
        self.assertEqual(found, self.ALLOWED)


class ContractAcrossReleases(_SharedRoot):
    """Requirement 4: the root is a versioned contract that two releases share."""

    def stamp(self, version, compatible):
        _private(os.path.join(self.root, credential_broker.CONTRACT_FILE), json.dumps(
            {"schema": credential_broker.CONTRACT_SCHEMA, "version": version, "compatible_with": compatible}))
        with open(os.path.join(self.root, credential_broker.CONTRACT_FILE), "rb") as stream:
            return stream.read()

    def previous_deliver(self, previous):
        return previous.access_only(self.source, format=f"{self.kind}-oauth-broker",
                                    min_validity_seconds=user_credentials.MIN_WORKER_VALIDITY_SECONDS,
                                    refresher=previous.HttpRefresher(opener=self.endpoint.open),
                                    token_endpoint=ENDPOINT, client_id=CLIENT, root=self.root)

    def test_an_older_release_and_this_one_share_a_root(self):
        previous = _previous_release()
        self.assertEqual(previous.BROKER_CONTRACT_VERSION, credential_broker.BROKER_CONTRACT_VERSION - 1)
        self.stale()
        self.assert_working(self.deliver("team-a"))
        marker = self.stamp(credential_broker.BROKER_CONTRACT_VERSION, credential_broker.BROKER_CONTRACT_COMPATIBLE)
        lock = self.source + ".broker-lock"
        for cycle in range(2):
            self.stale()
            before = self.endpoint.rotations
            self.endpoint.hold_first_until_waiter = lock
            results = self.concurrently(new=lambda: self.deliver("team-a"), old=lambda: self.previous_deliver(previous))
            self.assertEqual(self.endpoint.rotations - before, 1, f"cycle {cycle}")
            self.assertEqual(self.assert_working(results["new"]), self.assert_working(results["old"]))
        self.assertEqual(self.endpoint.spent_presented, [])
        with open(os.path.join(self.root, credential_broker.CONTRACT_FILE), "rb") as stream:
            self.assertEqual(stream.read(), marker, "the older release never lowers the contract")

    def test_a_newer_incompatible_contract_is_refused_and_nothing_is_rewritten(self):
        newer = credential_broker.BROKER_CONTRACT_VERSION + 1
        marker = self.stamp(newer, newer)
        self.stale()
        before = self.source_bytes()
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            self.deliver("team-a")
        self.assertIn(f"requires broker contract {newer} or newer", str(caught.exception))
        # 061 review r4 (owner ruling 2026-12-17): THE RULING, NOT A SOURCE RECIPE. This refusal is read by a release
        # team's installed bundle, which has no checkout and no upgrade in place.
        ruling = ("No command upgrades a release installation in place (owner ruling 2026-12-17): a team moves to a later "
                  "release by exporting its Jobs and loading them into a fresh installation of that release (`job export`, "
                  "then `job load`; INSTALL.md, \"Move to a later release\").")
        self.assertIn(f"The fix is a release whose broker contract is at least {newer}. " + ruling, str(caught.exception))
        self.assertNotIn("just ", str(caught.exception))
        self.assertNotIn(" deploy ", str(caught.exception))
        self.assertNotIn(self.root, str(caught.exception))
        for argv in (("refresh",), ("login", self.account), ("status",), ("check",)):
            code, text = self.run_tool(broker_accounts, "--root", self.root, *argv, clock=self.clock)
            self.assertEqual(code, 2, text)
            self.assertIn("broker contract: REFUSED", text)
            self.assertIn(ruling, text)
            self.assertNotIn(" deploy ", text)
        code, text = self.run_tool(provider_checks, "--credential-sources", self.registries["team-b"])
        self.assertEqual(code, 1, text)
        self.assertIn("broker contract: REFUSED", text)
        self.assertEqual(self.source_bytes(), before)
        self.assertEqual(self.endpoint.rotations, 0)
        self.assertFalse(os.path.lexists(self.source + ".broker-inflight"))
        with open(os.path.join(self.root, credential_broker.CONTRACT_FILE), "rb") as stream:
            self.assertEqual(stream.read(), marker)

    def test_the_older_release_refuses_what_this_release_requires(self):
        previous = _previous_release()
        self.stamp(credential_broker.BROKER_CONTRACT_VERSION, credential_broker.BROKER_CONTRACT_VERSION)
        self.stale()
        before = self.source_bytes()
        with self.assertRaises(previous.ContractRefusal):
            self.previous_deliver(previous)
        self.assertEqual(self.source_bytes(), before)
        self.assert_working(self.deliver("team-a"))

    def test_a_damaged_contract_file_refuses(self):
        _private(os.path.join(self.root, credential_broker.CONTRACT_FILE), '{"version": "two"}')
        self.stale()
        before = self.source_bytes()
        with self.assertRaises(user_credentials.SourceRefusal):
            self.deliver("team-a")
        self.assertEqual(self.source_bytes(), before)

    def test_a_root_without_the_file_is_contract_one_and_a_refresh_stamps_it(self):
        marker = os.path.join(self.root, credential_broker.CONTRACT_FILE)
        self.assertEqual(credential_broker.read_contract(self.root), (1, 1))
        self.assert_working(self.deliver("team-a"))       # stale: refreshed, stamped
        os.unlink(marker)
        self.assert_working(self.deliver("team-a"))       # fresh: no write, so no stamp
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(credential_broker.read_contract(self.root), (1, 1))
        self.stale()
        self.assert_working(self.deliver("team-a"))
        self.assertEqual(credential_broker.read_contract(self.root),
                         (credential_broker.BROKER_CONTRACT_VERSION, credential_broker.BROKER_CONTRACT_COMPATIBLE))


class TheInstanceNamesItsRoot(_SharedRoot):
    """Requirement 5: the registry names the broker root; provider-checks prints it."""

    def test_provider_checks_prints_the_root_named_by_the_instance(self):
        team = os.path.join(self.instances, "team-a")
        os.makedirs(os.path.join(team, "instance"))
        deployment = os.path.join(team, "instance", "deployment.json")
        with open(deployment, "w") as stream:
            json.dump({"workers": [{"deployment": {"credential_sources": self.registries["team-a"]}}]}, stream)
        with open(os.path.join(team, "instance", "instance.json"), "w") as stream:
            json.dump({"deployment": deployment}, stream)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": os.path.join(self.tmp, "xdg"),
                                          "BATON_BROKER_ROOT": os.path.join(self.tmp, "not-this-root")}):
            code, text = self.run_tool(provider_checks, "--instance", os.path.join(team, "instance", "instance.json"))
        self.assertEqual(code, 0, text)
        self.assertIn(f"broker root: {self.root} (named by {self.registries['team-a']})", text)
        self.assertIn(f"broker contract: root 1 (compatible with 1); this release {credential_broker.BROKER_CONTRACT_VERSION}", text)
        self.assertIn(f"[{self.kind}/{self.account}] source {self.root}/{self.account} (broker, timing only)", text)

    def test_provider_checks_says_where_an_unnamed_root_came_from(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": os.path.join(self.tmp, "xdg"), "BATON_BROKER_ROOT": self.root}):
            code, text = self.run_tool(provider_checks)
        self.assertEqual(code, 0, text)
        self.assertIn(f"broker root: {self.root} ($BATON_BROKER_ROOT)", text)

    def test_a_brokered_source_outside_the_named_root_is_refused(self):
        other = os.path.join(self.tmp, "other-root", self.account, self.file)
        _private(other, self.source_bytes().decode())
        self.registries["team-b"] = self.registry("team-b", sources=[{
            "provider": "operator-file", "reference": f"{self.kind}-team-b", "path": other,
            "format": f"{self.kind}-oauth-broker", "token_endpoint": ENDPOINT, "client_id": CLIENT}])
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            self.deliver("team-b")
        self.assertIn("outside the registry's broker_root", str(caught.exception))
        self.assertNotIn(other, str(caught.exception))

    def test_one_registry_never_spans_two_roots(self):
        other = os.path.join(self.tmp, "other-root", f"{self.kind}-second", self.file)
        document = {"schema": user_credentials.SCHEMA, "sources": [
            {"provider": "operator-file", "reference": reference, "path": path, "format": f"{self.kind}-oauth-broker",
             "token_endpoint": ENDPOINT, "client_id": CLIENT} for reference, path in (("one", self.source), ("two", other))]}
        with self.assertRaises(user_credentials.SourceRefusal) as caught:
            user_credentials.held_registry(document)
        self.assertIn("more than one broker root", str(caught.exception))
        document["sources"].pop()
        self.assertNotIn("broker_root", user_credentials.held_registry(document)[0])


class SecondCopyGuard(_SharedRoot):
    """Requirement 3: a second copy in a known location is refused with its path and fix."""

    kind = "codex"

    def instance(self, name, *, deployment=None):
        place = os.path.join(self.instances, name)
        os.makedirs(os.path.join(place, "instance"), exist_ok=True)
        if deployment is not None:
            with open(os.path.join(place, "instance", "deployment.json"), "w") as stream:
                json.dump({"workers": [{"deployment": deployment}]}, stream)
        return place

    def faults(self):
        return broker_custody.custody_faults(self.root)

    def test_a_clean_box_has_no_faults_and_derivatives_are_not_copies(self):
        place = self.instance("team-a", deployment={
            "credential_sources": self.registries["team-a"],
            "credential_home": os.path.join(self.tmp, "a-state", "credentials"),
            "provider_home_root": os.path.join(self.tmp, "a-state", "job-work")})
        derivative = self.deliver("team-a")
        _private(os.path.join(self.tmp, "a-state", "job-work", "h1", "codex", "auth.json"), derivative.decode())
        _private(os.path.join(self.tmp, "a-state", "credentials", "credentials", "attempt-1", "codex"), derivative.decode())
        # Outside every known location: never crawled, never a fault.
        _private(os.path.join(self.tmp, "home", ".codex", "auth.json"), self.source_bytes().decode())
        # 061: a <project> link naming an installation kept at an older directory is not a second instance.
        os.symlink(place, os.path.join(self.instances, "acme"))
        self.assertEqual(self.faults(), [])
        code, text = self.run_tool(broker_accounts, "--root", self.root, "check")
        self.assertEqual(code, 0, text)
        self.assertIn("0 second copies found; nothing to do", text)

    def test_discovery_follows_no_retired_link_and_reports_what_it_did_not_read(self):
        """061 review r3 (N3, D): the scan read `I/instance/deployment.json` through an `instance` that links to
        `../current/instance`, globbed through a `config` like it, and compared an extra instance by a path
        resolved through the retired link. It takes the walk that validates the instances root now: a location behind a retired name
        is NOT read and is reported as not followed, never as clean, and an installation is scanned at its real
        directory, whatever that is called."""
        real = self.instance("20261201T000000Z", deployment={"credential_sources": self.registries["team-a"]})
        copy = os.path.join(real, "config", "20261101T000000Z", "auth.json")       # a real directory of any name is scanned
        _private(copy, self.source_bytes().decode())
        os.symlink("20261201T000000Z", os.path.join(self.instances, "current"))
        os.symlink("20261201T000000Z", os.path.join(self.instances, "acme"))        # the project link
        self.assertEqual([(fault.kind, fault.path) for fault in self.faults()], [("copy", copy)])
        broken = self.instance("broken")
        os.rmdir(os.path.join(broken, "instance"))
        os.symlink("../current/instance", os.path.join(broken, "instance"))
        os.symlink("../current/config", os.path.join(broken, "config"))
        opened = []
        real_open = os.open
        with mock.patch.object(os, "open", lambda path, *rest, **more: (opened.append(str(path)), real_open(path, *rest, **more))[1]):
            faults = self.faults()
        self.assertEqual(sorted((fault.kind, fault.path) for fault in faults),
                         sorted([("copy", copy), ("not followed", os.path.join(broken, "instance")),
                                 ("not followed", os.path.join(broken, "config"))]))
        self.assertEqual([path for path in opened if "/broken/" in path and "/broken/deployment.json" not in path], [])
        unread = [fault for fault in faults if fault.kind == "not followed"][0]
        self.assertIn("was NOT scanned for copies", unread.detail)
        self.assertNotIn("ln -s", unread.fix)            # rule B: no link names a directory by its path
        self.assertIn("rm -- " + os.path.join(broken, "config"), unread.fix)
        code, text = self.run_tool(broker_accounts, "--root", self.root, "check")
        self.assertEqual(code, 1, text)
        self.assertIn("CUSTODY not followed: " + os.path.join(broken, "instance") + ":", text)
        shutil.rmtree(broken)
        # An instance named explicitly: by its real path it is scanned, a timestamp directory included; by a
        # path through the retired link it is not followed.
        elsewhere = os.path.join(self.tmp, "elsewhere", "20261202T000000Z")
        stray = os.path.join(elsewhere, "config", "auth.json")
        _private(stray, self.source_bytes().decode())
        os.symlink("20261202T000000Z", os.path.join(self.tmp, "elsewhere", "current"))
        found = broker_custody.custody_faults(self.root, extra_instances=[elsewhere, real])    # `real` is not scanned twice
        self.assertEqual([(fault.kind, fault.path) for fault in found], [("copy", copy), ("copy", stray)])
        os.unlink(copy)
        found = broker_custody.custody_faults(self.root, extra_instances=[os.path.join(self.tmp, "elsewhere", "current")])
        self.assertEqual([(fault.kind, fault.path) for fault in found],
                         [("not followed", os.path.join(self.tmp, "elsewhere", "current"))])

    def test_an_instances_root_through_a_retired_name_is_not_scanned_and_says_so(self):
        """061 review r3 (N1): the root is resolved and validated once, by `tools.instance_name`. One that leads
        through `current` is refused there, so the scan reads nothing under it and reports that with the fix."""
        real = self.instance("20261201T000000Z")
        _private(os.path.join(real, "config", "auth.json"), self.source_bytes().decode())
        os.symlink("20261201T000000Z", os.path.join(self.instances, "current"))
        self.assertEqual([fault.kind for fault in self.faults()], ["copy"])
        for root in (self.instances + "/current/..", os.path.join(self.instances, "current"), "instances"):
            with self.subTest(root=root), mock.patch.dict(os.environ, {broker_custody.INSTANCES_ROOT_ENV: root}):
                (fault,) = self.faults()
                self.assertEqual((fault.kind, fault.path), ("not followed", root))
                self.assertIn("Its instances were NOT scanned", fault.detail)
                self.assertIn("export BATON_INSTANCES_ROOT=", fault.fix)
        # Reached through an ordinary link, the root is that link's real directory.
        os.symlink(self.instances, os.path.join(self.tmp, "alias"))
        with mock.patch.dict(os.environ, {broker_custody.INSTANCES_ROOT_ENV: os.path.join(self.tmp, "alias")}):
            self.assertEqual(str(broker_custody.instances_root()), self.instances)
            self.assertEqual([fault.kind for fault in self.faults()], ["copy"])

    def test_another_root_naming_the_same_account_is_refused_with_its_fix(self):
        other = os.path.join(self.tmp, "old-broker", self.account, "auth.json")
        _private(other, self.source_bytes().decode())
        registry = self.registry("team-b", broker_root=os.path.dirname(os.path.dirname(other)), sources=[{
            "provider": "operator-file", "reference": "codex-team-b", "path": other, "format": "codex-oauth-broker",
            "token_endpoint": ENDPOINT, "client_id": CLIENT}])
        (fault,) = self.faults()
        self.assertEqual((fault.kind, fault.path), ("second root", other))
        self.assertIn(f'in {registry} set "broker_root": "{self.root}" and "path": "{self.source}", then rm -- {other}', fault.fix)
        self.stale()
        refresher = credential_broker.HttpRefresher(opener=self.endpoint.open)
        code, text = self.run_tool(broker_accounts, "--root", self.root, "refresh", refresher=refresher, clock=self.clock)
        self.assertEqual(code, 1, text)
        self.assertIn(f"CUSTODY second root: {other}:", text)
        self.assertIn("refresh refused", text)
        self.assertEqual(self.endpoint.rotations, 0)
        code, text = self.run_tool(provider_checks, "--credential-sources", self.registries["team-a"])
        self.assertEqual(code, 1, text)
        self.assertIn(f"CUSTODY second root: {other}:", text)

    def test_the_same_account_under_another_name_is_found_by_its_account_id(self):
        other = os.path.join(self.tmp, "old-broker", "codex-renamed", "auth.json")
        document = json.loads(self.source_bytes())
        document["tokens"]["refresh_token"] = "rt-fixture-rotated-elsewhere"
        _private(other, json.dumps(document))
        self.registry("team-b", broker_root=os.path.dirname(os.path.dirname(other)), sources=[{
            "provider": "operator-file", "reference": "codex-team-b", "path": other, "format": "codex-oauth-broker",
            "token_endpoint": ENDPOINT, "client_id": CLIENT}])
        (fault,) = self.faults()
        self.assertEqual(fault.path, other)
        self.assertIn(f"names account {self.account} outside", fault.detail)

    def test_a_different_account_in_another_root_is_not_a_copy(self):
        other = os.path.join(self.tmp, "team-b-broker", "codex-team-b-own", "auth.json")
        _private(other, json.dumps(_login("codex", "a", "rt-fixture-other", self.clock(), account_id="other-account")))
        self.registry("team-b", broker_root=os.path.dirname(os.path.dirname(other)), sources=[{
            "provider": "operator-file", "reference": "codex-team-b", "path": other, "format": "codex-oauth-broker",
            "token_endpoint": ENDPOINT, "client_id": CLIENT}])
        self.assertEqual(self.faults(), [])

    def test_copied_logins_in_instance_locations_are_refused(self):
        self.instance("team-b", deployment={
            "credential_home": os.path.join(self.tmp, "b-state", "credentials"),
            "provider_home_root": os.path.join(self.tmp, "b-state", "job-work")})
        login = self.source_bytes().decode()
        copies = [os.path.join(self.instances, "team-b", "config", "auth.json"),
                  os.path.join(self.instances, "team-b", "config", "old", "auth.json"),
                  os.path.join(self.tmp, "b-state", "job-work", "h2", "codex", "auth.json"),
                  os.path.join(self.tmp, "b-state", "credentials", "credentials", "attempt-2", "codex")]
        for place in copies:
            _private(place, login)
        found = {one.path: one for one in self.faults()}
        self.assertEqual(sorted(found), sorted(copies))
        for place, fault in found.items():
            self.assertEqual(fault.kind, "copy")
            worker_home = place in copies[2:]
            self.assertEqual(fault.fix, ("after the attempt has ended, " if worker_home else "") + f"rm -- {place}")
        self.assertIn("whether its attempt has ended is not recorded here", found[copies[2]].detail)
        self.assertIn("its attempt has ended (no open credential lifecycle)", found[copies[3]].detail)
        code, text = self.run_tool(broker_accounts, "--root", self.root, "check")
        self.assertEqual(code, 1, text)
        self.assertIn("4 second copies found", text)
        self.assertNotIn(json.loads(login)["tokens"]["refresh_token"], text)

    def test_a_slot_copy_of_a_live_attempt_is_marked_live(self):
        home = os.path.join(self.tmp, "b-state", "credentials")
        self.instance("team-b", deployment={"credential_home": home})
        login = self.source_bytes().decode()
        for attempt, state in (("attempt-live", "live"), ("attempt-adopted", "adopted"), ("attempt-gone", "torn-down"),
                               ("attempt-odd", "unknown")):
            _private(os.path.join(home, "credentials", attempt, "codex"), login)
            _private(os.path.join(home, "credential-state", attempt + ".json"), json.dumps({"lifecycle_state": state}))
        found = {os.path.basename(os.path.dirname(one.path)): one for one in self.faults()}
        for attempt in ("attempt-live", "attempt-adopted"):
            self.assertIn("its attempt is STILL LIVE", found[attempt].detail)
        self.assertIn("its attempt has ended", found["attempt-gone"].detail)
        self.assertIn("is not recorded here", found["attempt-odd"].detail)
        for fault in found.values():
            self.assertTrue(fault.fix.startswith("after the attempt has ended, rm -- "), fault.fix)

    def test_a_plain_registry_entry_naming_a_login_is_a_second_refresher(self):
        loose = os.path.join(self.tmp, "elsewhere", "codex-loose", "auth.json")
        _private(loose, self.source_bytes().decode())
        registry = os.path.join(self.instances, "team-c", "config", "credential-sources.json")
        _private(registry, json.dumps({"schema": user_credentials.SCHEMA, "sources": [
            {"provider": "operator-file", "reference": "codex-c", "path": loose}]}))
        (fault,) = self.faults()
        self.assertEqual((fault.kind, fault.path), ("second root", loose))
        # 04S: the fix is the installed command, in an order that is not refused by this very fault.
        self.assertTrue(fault.fix.startswith(f"remove that entry from {registry} and rm -- {loose}; then "
                                             "`baton-v12-stack account add codex-loose --instance "
                                             "<instance.json> --request-id <new-uuid>`"), fault.fix)
        self.assertNotIn("just ", fault.fix)

    def test_an_instance_whose_destination_holds_its_deployment_is_scanned(self):
        """04S: a release team's destination holds instance.json and deployment.json directly."""
        home = os.path.join(self.tmp, "d-state", "credentials")
        place = os.path.join(self.instances, "team-d")
        os.makedirs(place)
        with open(os.path.join(place, "deployment.json"), "w") as stream:
            json.dump({"workers": [{"deployment": {"credential_home": home}}]}, stream)
        copy = os.path.join(home, "credentials", "attempt-x", "codex")
        _private(copy, self.source_bytes().decode())
        self.assertEqual([one.path for one in self.faults()], [copy])


class CreationRequestsPerInstance(unittest.TestCase):
    """Requirement 6 (cheap fix): retained creation operands are namespaced per instance."""

    def test_two_instances_retain_the_same_job_id_in_different_places(self):
        with tempfile.TemporaryDirectory() as state:
            environ = {"XDG_STATE_HOME": state}
            first = creation_ports.default_request_path("job", {"instance": "/i/a/instance.json"}, environ)
            second = creation_ports.default_request_path("job", {"instance": "/i/b/instance.json"}, environ)
            self.assertNotEqual(first.parent, second.parent)
            self.assertEqual(first.parent.parent, Path(state) / "baton-v12/creation-requests")
            self.assertEqual(first, creation_ports.default_request_path("job", {"instance": "/i/a/instance.json"}, environ))
            legacy = Path(state) / "baton-v12/creation-requests/job.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_text("{}")
            self.assertEqual(creation_ports.default_request_path("job", {"instance": "/i/a/instance.json"}, environ), legacy,
                             "a request retained before the upgrade is still found for its retry")


if __name__ == "__main__":
    unittest.main()
