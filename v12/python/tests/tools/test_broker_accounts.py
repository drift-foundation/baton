"""Job 03D broker-accounts over fixture roots, fake CLIs and fake refreshers only.

Never reads a real home or credential file, never contacts a provider.
"""
import base64
import contextlib
import io
import json
import fcntl
import os
from pathlib import Path
import shlex
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from tools import broker_accounts, credential_broker

T0 = 1800000000
SECRET = "SECRET-token-value"
FAKE_CLI = """#!/bin/sh
home="$(printenv $VAR)"
printf '%s|%s|%s|%s\\n' "$0 $*" "$VAR" "$home" "$(ls -A "$home")" >> "$LOG"
[ -n "$FAIL" ] && exit 3
[ -n "$NEWDOC" ] && cp "$NEWDOC" "$home/$FILE" && chmod 0644 "$home/$FILE"
exit 0
"""


def jwt(claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"h.{body}.s"


def claude_doc(expires):
    return {"claudeAiOauth": {"accessToken": SECRET + "-a", "refreshToken": SECRET + "-r",
                              "expiresAt": int(expires * 1000), "scopes": ["user:inference"]}}


def codex_doc(exp, refreshed):
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(refreshed))
    return {"tokens": {"access_token": jwt({"exp": int(exp)}), "refresh_token": SECRET + "-r",
                       "id_token": jwt({"exp": int(exp)}), "account_id": "acct"}, "last_refresh": stamp}


from tests.tools import assert_provider_cli_guarded, install_provider_cli_guard as setUpModule  # noqa: E402,F401  06Q


class NoLiveProviderCli(unittest.TestCase):
    def test_every_test_here_runs_behind_refusing_provider_cli_stand_ins(self):
        """06Q: no test in this module can reach a real `claude` or `codex` login."""
        assert_provider_cli_guarded(self)


class FakeRefresher:
    def __init__(self, delay=0):
        self.calls = []
        self.delay = delay

    def __call__(self, *, token_endpoint, client_id, refresh_token, scope=None):
        self.calls.append((token_endpoint, client_id))
        time.sleep(self.delay)
        return {"access_token": jwt({"exp": T0 + 864000}), "refresh_token": "rot-" + SECRET, "expires_in": 28800,
                "id_token": jwt({"exp": T0 + 864000})}


class BrokerAccountsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="broker-accounts-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.root = self.tmp / "root"
        self.root.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "cli.log"
        for name in ("claude", "codex"):
            path = self.bin / name
            path.write_text(FAKE_CLI)
            path.chmod(0o755)
        self.clock = lambda: float(T0)

    def account(self, name, document=None):
        directory = self.root / name
        directory.mkdir(mode=0o700)
        directory.chmod(0o700)
        if document is not None:
            path = directory / broker_accounts.PROVIDERS[name.split("-")[0]]["file"]
            path.write_text(json.dumps(document))
            path.chmod(0o600)
            return path
        return directory

    def run_tool(self, *argv, env=None, **kwargs):
        out = io.StringIO()
        # Job 049: the custody guard scans only this case's own (empty) instances root.
        environment = {"BATON_BROKER_ROOT": str(self.root), "PATH": f"{self.bin}:/usr/bin:/bin", "LOG": str(self.log),
                       "BATON_INSTANCES_ROOT": str(self.tmp / "instances")}
        environment.update(env or {})
        with mock.patch.dict(os.environ, environment), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = broker_accounts.main(list(argv), clock=self.clock, **kwargs)
        text = out.getvalue()
        self.assertNotIn(SECRET, text)
        return code, text

    def cli_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_status_launches_nothing_and_reports_timing(self):
        self.account("claude-a", claude_doc(T0 + 3600))
        self.account("codex-b", codex_doc(T0 + 864000, T0 - 60))
        self.account("claude-missing")
        (self.root / "other-dir").mkdir()
        with mock.patch("subprocess.call", side_effect=AssertionError("launched")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("launched")):
            code, text = self.run_tool("status", env={"FILE": ".credentials.json"})
        self.assertEqual(code, 0)
        self.assertEqual(self.cli_calls(), [])
        self.assertIn("(3 accounts)", text)
        self.assertIn("[claude-a]", text)
        # 06Q: the long-term login only; the access token's age and expiry are never shown.
        self.assertIn("[claude-a] saved login present; marker no; modes ok yes", text)
        self.assertIn("[codex-b] saved login present; marker no; modes ok yes", text)
        for word in ("expires", "EXPIRED", "age ", "refresh"):
            self.assertNotIn(word, text)
        self.assertIn("[claude-missing] LOGIN REQUIRED (no saved login); fix: `" + shlex.join(
            [sys.executable, str(Path(broker_accounts.__file__).resolve()), "--root", str(self.root), "login", "claude-missing"])
            + "`; marker no; modes ok no", text)
        self.assertNotIn("other-dir", text)

    def test_refresh_touches_only_expired_account(self):
        expired = self.account("claude-old", claude_doc(T0 + 60))
        fresh = self.account("claude-new", claude_doc(T0 + 86400))
        fresh_codex = self.account("codex-new", codex_doc(T0 + 864000, T0 - 60))
        before = fresh.read_bytes(), fresh_codex.read_bytes()
        refresher = FakeRefresher()
        code, text = self.run_tool("refresh", "--claude-endpoint", "https://fixture.invalid/t", refresher=refresher)
        self.assertEqual(code, 0, text)
        self.assertEqual(refresher.calls, [("https://fixture.invalid/t", broker_accounts.PROVIDERS["claude"]["client_id"])])
        self.assertEqual((fresh.read_bytes(), fresh_codex.read_bytes()), before)
        self.assertFalse(os.path.exists(str(fresh) + ".broker-lock"))
        rotated = json.loads(expired.read_text())["claudeAiOauth"]
        self.assertEqual(rotated["refreshToken"], "rot-" + SECRET)
        self.assertEqual(expired.stat().st_mode & 0o777, 0o600)
        self.assertFalse(os.path.exists(str(expired) + ".broker-inflight"))
        self.assertIn("[claude-old] refreshed", text)
        # Rerun: nothing left to do.
        code, text = self.run_tool("refresh", refresher=refresher)
        self.assertEqual(len(refresher.calls), 1)
        self.assertIn("nothing changed", text)

    def test_stale_codex_last_refresh_is_refreshed(self):
        source = self.account("codex-old", codex_doc(T0 + 864000, T0 - 8 * 86400))
        refresher = FakeRefresher()
        code, text = self.run_tool("refresh", refresher=refresher)
        self.assertEqual(code, 0, text)
        self.assertEqual(refresher.calls[0][1], broker_accounts.PROVIDERS["codex"]["client_id"])
        self.assertEqual(json.loads(source.read_text())["tokens"]["refresh_token"], "rot-" + SECRET)

    def test_refresh_skips_marked_and_records_invalid_grant(self):
        marked = self.account("claude-marked", claude_doc(T0 + 60))
        Path(str(marked) + ".broker-inflight").touch()
        rejected = self.account("codex-rejected", codex_doc(T0 + 60, T0))
        def opener(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 400, "Bad", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
        with mock.patch("urllib.request.urlopen", opener):
            code, text = self.run_tool("refresh")
        self.assertEqual(code, 1)
        self.assertIn("[claude-marked] skipped: needs login", text)
        self.assertTrue(os.path.exists(str(rejected) + ".broker-relogin"))
        code, text = self.run_tool("status")
        self.assertIn("[codex-rejected] LOGIN REQUIRED (refresh refused with invalid_grant); fix: `", text)
        self.assertIn("[claude-marked] LOGIN REQUIRED (in-flight marker present (RELOGIN)); fix: `", text)

    def login_env(self, provider, document):
        path = self.tmp / f"newdoc-{provider}-{len(list(self.tmp.iterdir()))}"
        path.write_text(document if isinstance(document, str) else json.dumps(document))
        var, name = ("CLAUDE_CONFIG_DIR", ".credentials.json") if provider == "claude" else ("CODEX_HOME", "auth.json")
        return {"VAR": var, "FILE": name, "NEWDOC": str(path)}

    def new_claude(self):
        return dict(claude_doc(T0 + 86400), claudeAiOauth=dict(claude_doc(T0 + 86400)["claudeAiOauth"], refreshToken="new-" + SECRET))

    def test_login_runs_exact_argv_in_empty_staging_only_where_needed(self):
        self.account("claude-ok", claude_doc(T0 + 86400))
        missing = self.account("claude-gone")
        marked = self.account("codex-marked", codex_doc(T0 + 864000, T0))
        Path(str(marked) + ".broker-inflight").touch()
        Path(str(marked) + ".broker-relogin").touch()
        missing.chmod(0o755)
        code, text = self.run_tool("login", "claude-gone", "claude-ok", env=self.login_env("claude", self.new_claude()))
        self.assertEqual(code, 0, text)
        fresh_codex = dict(codex_doc(T0 + 864000, T0), tokens=dict(codex_doc(T0 + 864000, T0)["tokens"], refresh_token="new-" + SECRET))
        code, text = self.run_tool("login", "codex-marked", env=self.login_env("codex", fresh_codex))
        self.assertEqual(code, 0, text)
        calls = [line.split("|") for line in self.cli_calls()]
        self.assertEqual([(one[0], one[1]) for one in calls], [
            (f"{self.bin}/claude auth login", "CLAUDE_CONFIG_DIR"), (f"{self.bin}/codex login --device-auth", "CODEX_HOME")])
        for _, _, home, listing in calls:
            # A fresh, empty staging directory: never the account directory or the old source.
            self.assertEqual(listing, "")
            self.assertTrue(Path(home).name.startswith(".login-"))
            self.assertFalse(Path(home).exists())
        self.assertEqual(missing.stat().st_mode & 0o777, 0o700)
        self.assertEqual((missing / ".credentials.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(marked.read_text())["tokens"]["refresh_token"], "new-" + SECRET)
        self.assertEqual(marked.stat().st_mode & 0o777, 0o600)
        self.assertFalse(os.path.exists(str(marked) + ".broker-inflight"))
        self.assertFalse(os.path.exists(str(marked) + ".broker-relogin"))
        code, text = self.run_tool("login", env=self.login_env("claude", self.new_claude()))
        self.assertEqual(code, 0)
        self.assertEqual(len(self.cli_calls()), 2)
        self.assertIn("nothing changed", text)

    def assert_kept(self, source, before, text):
        self.assertIn("markers kept", text)
        self.assertEqual(source.read_bytes(), before)
        self.assertTrue(Path(str(source) + ".broker-inflight").exists())
        self.assertTrue(Path(str(source) + ".broker-relogin").exists())
        self.assertEqual([one for one in self.root.iterdir() if one.name.startswith(".login-")], [])

    def test_failed_old_or_malformed_login_keeps_markers_and_source(self):
        source = self.account("claude-m", claude_doc(T0 + 86400))
        Path(str(source) + ".broker-inflight").touch()
        Path(str(source) + ".broker-relogin").touch()
        before = source.read_bytes()
        cases = [dict(self.login_env("claude", self.new_claude()), FAIL="1"),
                 self.login_env("claude", claude_doc(T0 + 99999)),  # exit 0, rewrites the OLD login
                 self.login_env("claude", "{not json"),
                 self.login_env("claude", {"claudeAiOauth": {"accessToken": "x"}}),
                 {"VAR": "CLAUDE_CONFIG_DIR", "FILE": ".credentials.json"}]  # exit 0, writes nothing
        for env in cases:
            code, text = self.run_tool("login", env=env)
            self.assertEqual(code, 1, text)
            self.assert_kept(source, before, text)
        code, text = self.run_tool("login", env=self.login_env("claude", self.new_claude()))
        self.assertEqual(code, 0, text)
        self.assertFalse(Path(str(source) + ".broker-inflight").exists())
        self.assertFalse(Path(str(source) + ".broker-relogin").exists())

    def test_force_relogs_one_healthy_account(self):
        self.account("claude-h", claude_doc(T0 + 86400))
        self.account("claude-other", claude_doc(T0 + 86400))
        code, text = self.run_tool("login", "--force", "claude-h", env=self.login_env("claude", self.new_claude()))
        self.assertEqual(code, 0, text)
        self.assertEqual(len(self.cli_calls()), 1)
        # 06Q: a forced login selects exactly the account it names.
        self.assertNotIn("claude-other", text.split("\n", 2)[2])

    def test_a_forced_login_never_selects_another_account_needing_login(self):
        """06Q review r2 item 2: `login --force A` used to log in every account needing it."""
        self.account("claude-a", {"not": "a login"})
        (self.root / "codex-b").mkdir(mode=0o700)
        code, text = self.run_tool("login", "--force", "claude-a", env=self.login_env("claude", self.new_claude()))
        self.assertEqual(code, 0, text)
        self.assertEqual(len(self.cli_calls()), 1)
        self.assertIn("[claude-a] logged in", text)
        self.assertNotIn("codex-b", text)
        self.assertFalse((self.root / "codex-b" / "auth.json").exists())

    def test_a_login_that_cannot_be_inspected_is_never_a_lapse(self):
        """06Q review r2 item 4 and lock concern: an unsearchable directory or an unopenable lock is
        UNREADABLE with a modes fix or an inspection, never LOGIN REQUIRED or a login command."""
        source = self.account("claude-a", claude_doc(T0 + 86400))
        account = broker_accounts.Account(self.root / "claude-a")
        if os.geteuid() != 0:
            os.chmod(self.root / "claude-a", 0o600)
            try:
                state, words = account.login_words()
            finally:
                os.chmod(self.root / "claude-a", 0o700)
            self.assertEqual(state, broker_accounts.UNREADABLE)
            self.assertEqual(words, "cannot read saved login: cannot inspect " + str(source) + ": Permission denied; fix: `chmod 700 "
                             + str(self.root / "claude-a") + " && chmod 600 " + str(source) + "`")
            code, text = self.run_tool("login")
            self.assertEqual(self.cli_calls(), [])
        Path(str(source) + ".broker-inflight").touch()
        os.mkdir(str(source) + ".broker-lock")
        state, words = account.login_words()
        self.assertEqual(state, broker_accounts.UNREADABLE)
        self.assertIn("cannot inspect " + str(source) + ".broker-lock: Is a directory; inspect: `ls -la " + str(self.root / "claude-a") + "`", words)
        self.assertNotIn("login", words.split(";", 1)[1])

    def test_a_relogin_record_never_bypasses_an_unreadable_source(self):
        """06Q review r3 C-d: an unparseable source with a relogin record is UNREADABLE, so a
        plain `login` launches nothing and leaves it; only `--force` of that account replaces it."""
        source = self.account("claude-a")
        Path(source).joinpath(".credentials.json").write_text("{not json")
        Path(str(source / ".credentials.json") + ".broker-relogin").write_text("invalid_grant\n")
        self.assertEqual(broker_accounts.Account(source).login_state(), (broker_accounts.UNREADABLE, "not valid JSON"))
        code, text = self.run_tool("login", env=self.login_env("claude", self.new_claude()))
        self.assertEqual((code, self.cli_calls()), (1, []))
        self.assertIn("[claude-a] cannot read saved login: not valid JSON; fix: `", text)
        self.assertEqual((source / ".credentials.json").read_text(), "{not json")
        code, text = self.run_tool("login", "claude-a", "--force", "claude-a", env=self.login_env("claude", self.new_claude()))
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads((source / ".credentials.json").read_text()), self.new_claude())

    def test_the_replacement_itself_keeps_a_login_that_became_healthy_meanwhile(self):
        """06Q review r3: eligibility is decided again under the broker lock right before writing,
        so a login completed concurrently (here, during the interactive login) is kept."""
        directory = self.account("claude-a")
        account = broker_accounts.Account(directory)
        self.assertEqual(account.login_state()[0], broker_accounts.REQUIRED)
        healthy = claude_doc(T0 + 86400)

        def concurrent_login(argv, env):
            (Path(env["CLAUDE_CONFIG_DIR"]) / ".credentials.json").write_text(json.dumps(self.new_claude()))
            (directory / ".credentials.json").write_text(json.dumps(healthy))  # the other login landed
            return 0

        out = io.StringIO()
        with mock.patch("subprocess.call", concurrent_login), contextlib.redirect_stdout(out):
            self.assertFalse(broker_accounts.login_one(account))
        self.assertIn("not installed: it now holds a healthy login, which was kept", out.getvalue())
        self.assertEqual(json.loads((directory / ".credentials.json").read_text()), healthy)
        # Unforced, an unreadable source is never replaced either; forced, even a healthy one is.
        def login_only(argv, env):
            (Path(env["CLAUDE_CONFIG_DIR"]) / ".credentials.json").write_text(json.dumps(self.new_claude()))
            return 0

        (directory / ".credentials.json").write_text("{not json")
        with mock.patch("subprocess.call", login_only), contextlib.redirect_stdout(out):
            self.assertFalse(broker_accounts.login_one(account))
        self.assertEqual((directory / ".credentials.json").read_text(), "{not json")
        (directory / ".credentials.json").write_text(json.dumps(healthy))
        with mock.patch("subprocess.call", login_only), contextlib.redirect_stdout(out):
            self.assertTrue(broker_accounts.login_one(account, force=True))
        self.assertEqual(json.loads((directory / ".credentials.json").read_text()), self.new_claude())

    def test_a_provider_that_disagrees_with_the_prefix_is_refused_without_a_fix(self):
        """06Q review r3: a codex check of `claude-a` never yields a command, and its login is never replaced."""
        directory = self.account("claude-a", claude_doc(T0 + 86400)).parent
        (directory / "auth.json").write_text("{bad")
        before = (directory / ".credentials.json").read_bytes()
        account = broker_accounts.Account(directory, "codex")
        state, words = account.login_words()
        self.assertEqual(state, broker_accounts.MISMATCH)
        self.assertTrue(words.startswith("PROVIDER MISMATCH (checked as codex but claude-a is a claude account"), words)
        self.assertIn("no fix command: name provider claude for " + str(directory), words)
        self.assertNotIn("`", words)
        self.assertNotIn("`", account.login_fix(broker_accounts.REQUIRED, broker=False))
        with mock.patch("subprocess.call", side_effect=AssertionError("launched")), contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(broker_accounts.login_one(account, force=True))
        self.assertEqual((directory / ".credentials.json").read_bytes(), before)

    def test_a_rename_fix_never_lands_on_an_existing_account(self):
        """06Q review r2 concern: an unprefixed source is renamed only to an unused name."""
        self.account("claude-a", claude_doc(T0 + 86400))
        (self.root / "a").mkdir(mode=0o700)
        words = broker_accounts.Account(self.root / "a", "claude").login_words()[1]
        self.assertTrue(words.startswith("LOGIN REQUIRED (no saved login); no fix command: renaming " + str(self.root / "a")
                                         + " to " + str(self.root / "claude-a") + " would land on the existing account claude-a"), words)
        self.assertNotIn("mv ", words)
        (self.root / "b").mkdir(mode=0o700)
        words = broker_accounts.Account(self.root / "b", "claude").login_words()[1]
        self.assertIn("fix: `test ! -e " + str(self.root / "claude-b") + " && test ! -L " + str(self.root / "claude-b")
                      + " && mv -T " + str(self.root / "b") + " " + str(self.root / "claude-b") + " && ", words)

    def test_env_root_honoured_and_roots_independent(self):
        other = self.tmp / "other-root"
        other.mkdir()
        (other / "claude-x").mkdir(mode=0o700)
        self.account("claude-here", claude_doc(T0 + 86400))
        code, text = self.run_tool("status", env={"BATON_BROKER_ROOT": str(other)})
        self.assertIn(f"broker root: {other} (1 accounts)", text)
        self.assertIn("[claude-x]", text)
        self.assertNotIn("claude-here", text)
        code, text = self.run_tool("--root", str(self.root), "status", env={"BATON_BROKER_ROOT": str(other)})
        self.assertIn("[claude-here]", text)

    def test_marker_of_a_refresh_in_progress_is_not_a_relogin(self):
        # Batch 2026-12-13 race: a second instance saw the first one's in-flight marker
        # outside the broker lock and reported "needs login" for a healthy account.
        source = self.account("claude-busy", claude_doc(T0 + 86400))
        account = broker_accounts.accounts_at(self.root, [])[0]
        lock = os.open(str(source) + ".broker-lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        Path(str(source) + ".broker-inflight").write_text("")
        def finish():
            time.sleep(0.2)
            os.unlink(str(source) + ".broker-inflight")
            fcntl.flock(lock, fcntl.LOCK_UN)
        holder = threading.Thread(target=finish)
        holder.start()
        try:
            self.assertIsNone(account.login_reason())
        finally:
            holder.join()
            os.close(lock)
        # A marker that outlives its lock holder still means RELOGIN.
        Path(str(source) + ".broker-inflight").write_text("")
        self.assertEqual(account.login_reason(), "in-flight marker present (RELOGIN)")

    def test_same_root_instances_serialize_through_broker_lock(self):
        source = self.account("claude-race", claude_doc(T0 + 60))
        refresher = FakeRefresher(delay=0.3)
        clock = mock.Mock(side_effect=lambda: float(T0))
        results = []
        def one():
            results.append(broker_accounts.cmd_refresh(
                broker_accounts.accounts_at(self.root, []), mock.Mock(claude_endpoint=None, claude_client_id=None),
                T0, refresher=refresher, clock=clock))
        with contextlib.redirect_stdout(io.StringIO()):
            threads = [threading.Thread(target=one) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(refresher.calls), 1)
        self.assertEqual(results, [0, 0])
        self.assertEqual(json.loads(source.read_text())["claudeAiOauth"]["refreshToken"], "rot-" + SECRET)


if __name__ == "__main__":
    unittest.main()
