"""Job 03D broker-accounts over fixture roots, fake CLIs and fake refreshers only.

Never reads a real home or credential file, never contacts a provider.
"""
import argparse
import base64
import contextlib
import io
import json
import fcntl
import os
from pathlib import Path
import shlex
import subprocess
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

    def in_directory(self, where):
        here = os.getcwd()
        os.chdir(where)
        self.addCleanup(os.chdir, here)

    def test_a_quoted_tilde_root_is_taken_literally_and_the_refusal_prints_a_fix_that_runs(self):
        """06I (owner): `~` is the shell's job; Baton never expands it. A quoted `~` in --root or BATON_BROKER_ROOT is
        a directory called `~` under where the command ran -- never the home directory, even when one exists there."""
        home = self.tmp / "home"
        (home / "brk" / "claude-home").mkdir(parents=True)
        (home / ".config" / "baton" / "broker").mkdir(parents=True)
        typed = self.tmp / "typed"
        typed.mkdir()
        self.in_directory(typed)
        for argv, env in ((("--root", "~/brk", "status"), {}), (("status",), {"BATON_BROKER_ROOT": "~/brk"})):
            with self.subTest(argv=argv, env=env):
                code, text = self.run_tool(*argv, env={"HOME": str(home), **env})
                self.assertEqual(code, 2, text)
                self.assertIn("broker root unavailable: " + str(typed / "~" / "brk"), text)
                self.assertIn("a quoted ~ is taken literally", text)
                self.assertNotIn("claude-home", text)
                fix = text.split("fix (Baton's default root): ", 1)[1].splitlines()[0]
                self.assertEqual(shlex.split(fix)[-1:], ["status"])                     # the verb that was run
                # RUN AS PRINTED, in the environment that was refused (its BATON_BROKER_ROOT included): it works.
                done = subprocess.run(["bash", "-c", fix], capture_output=True, text=True, timeout=60, cwd="/",
                                      env={"HOME": str(home), "PATH": f"{self.bin}:{Path(sys.executable).parent}:/usr/bin:/bin",
                                           "BATON_INSTANCES_ROOT": str(self.tmp / "instances"), **env})
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn("broker root: " + str(home / ".config" / "baton" / "broker") + " (0 accounts)", done.stdout,
                              done.stdout + done.stderr)
        # Used as typed: a directory that really is called `~` is the root.
        (typed / "~" / "brk" / "claude-lit").mkdir(parents=True, mode=0o700)
        code, text = self.run_tool("--root", "~/brk", "status", env={"HOME": str(home)})
        self.assertIn("broker root: " + str(typed / "~" / "brk") + " (1 accounts)", text)
        self.assertIn("[claude-lit]", text)

    def test_the_custody_scan_takes_a_quoted_tilde_root_literally(self):
        """06I: `broker_custody.custody_faults` never expands `~`: a root named `~/...` is a directory called `~`."""
        from tools import broker_custody
        home = self.tmp / "home"
        (home / "brk").mkdir(parents=True)
        self.in_directory(self.tmp)
        seen = []
        with mock.patch.dict(os.environ, {"HOME": str(home), "BATON_INSTANCES_ROOT": str(self.tmp / "instances")}), \
                mock.patch.object(broker_custody, "_shared_accounts", lambda root: seen.append(root) or {}):
            broker_custody.custody_faults("~/brk")
        self.assertEqual(seen, [str(self.tmp / "~" / "brk")])

    def test_the_default_root_is_spelled_from_home_and_a_relative_root_from_where_it_ran(self):
        home = self.tmp / "home"
        self.in_directory(self.tmp)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            os.environ.pop("BATON_BROKER_ROOT", None)
            self.assertEqual(broker_accounts.root_of(argparse.Namespace(root=None)), home / ".config" / "baton" / "broker")
            self.assertEqual(broker_accounts.root_of(argparse.Namespace(root="rel/x")), self.tmp / "rel" / "x")
            # By its real path: `hop/..` is the link target's parent, never the lexical one.
            (self.tmp / "deep" / "sub").mkdir(parents=True)
            (self.tmp / "hop").symlink_to(self.tmp / "deep" / "sub")
            self.assertEqual(broker_accounts.root_of(argparse.Namespace(root="hop/../x")), self.tmp / "deep" / "x")
            os.environ["BATON_BROKER_ROOT"] = "hop/../y"
            self.assertEqual(broker_accounts.root_of(argparse.Namespace(root=None)), self.tmp / "deep" / "y")

    def run_printed(self, fix, home, *, renewed=False, **env):
        """06I: RUN a printed retry AS PRINTED through bash, `python3` being this interpreter and the provider CLIs
        this module's fakes (a login installs a healthy fixture document)."""
        shadow = self.tmp / "interpreter"
        if not shadow.exists():
            shadow.mkdir()
            (shadow / "python3").symlink_to(sys.executable)
        document = self.tmp / "new-login.json"
        login = claude_doc(T0 + 10 ** 9)
        login["claudeAiOauth"]["refreshToken"] += "-renewed" if renewed else ""
        document.write_text(json.dumps(login))
        return subprocess.run(["bash", "-c", fix], capture_output=True, text=True, timeout=60, cwd="/",
                              env={"HOME": str(home), "PATH": f"{shadow}:{self.bin}:/usr/bin:/bin", "LOG": str(self.log),
                                   "VAR": "CLAUDE_CONFIG_DIR", "FILE": ".credentials.json", "NEWDOC": str(document),
                                   "BATON_INSTANCES_ROOT": str(self.tmp / "instances"), **env})

    def test_every_refused_root_retry_runs_as_printed_or_none_is_printed(self):
        """06I (owner): the retry keeps the verb, accounts and options, against Baton's default root by full path, and
        is built only from what works: a default root that is absent is created first, a named account missing from
        it is created and logged in before any other verb. Each one is RUN here AS PRINTED, to exit 0. A name that is
        no account name, or a default root that exists and cannot be read, has no retry."""
        home = self.tmp / "home"
        default = home / ".config" / "baton" / "broker"
        nowhere = self.tmp / "nowhere"
        tool = ["python3", str(Path(broker_accounts.__file__).resolve()), "--root", str(default)]
        for request, expected, last, renewed in (
                (["status"], "(0 accounts)", ["status"], False),
                (["status", "claude-a"], "[claude-a] saved login present", ["status", "claude-a"], False),
                # A `login` is the login asked for, in pieces that each run (06I review r3, A3): new accounts are
                # created and logged in -- nothing to force -- and `--force B` of one already there is its own step.
                (["login", "claude-b", "--force", "claude-b"], "[claude-b] logged in", ["login", "claude-b"], False),
                (["login", "claude-c", "--force", "claude-d"], "[claude-d] logged in", ["login", "claude-c", "claude-d"], False),
                (["login", "claude-e", "--force", "claude-a"], "[claude-a] logged in", ["login", "claude-a", "--force", "claude-a"], True),
                (["login", "claude-a", "claude-e"], "[claude-a] healthy: no login needed", ["login", "claude-a", "claude-e"], False),
                (["login"], "accounts", ["login"], False),
                (["check"], "nothing to do", ["check"], False)):
            with self.subTest(request=request):
                code, text = self.run_tool("--root", str(nowhere), *request, env={"HOME": str(home)})
                self.assertEqual(code, 2, text)
                fix = text.split("fix (Baton's default root): ", 1)[1].splitlines()[0]
                self.assertEqual(shlex.split(fix.rsplit(" && ", 1)[-1]), [*tool, *last])
                done = self.run_printed(fix, home, renewed=renewed)
                self.assertEqual(done.returncode, 0, fix + "\n" + done.stdout + done.stderr)
                self.assertIn(expected, done.stdout)
                self.assertEqual(default.stat().st_mode & 0o777, 0o700)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            said = broker_accounts.root_fix(nowhere, argparse.Namespace(command="status", accounts=["bad", "claude-a"]))
            self.assertIn("no retry: bad is no account name (claude-<label> or codex-<label>)", said)
            __import__("shutil").rmtree(default)
            default.write_text("")                                                   # exists, cannot be read as a root
            code, text = self.run_tool("status", env={"HOME": str(home), "BATON_BROKER_ROOT": ""})
            self.assertEqual(code, 2, text)
            self.assertIn("no retry: Baton's default root exists but cannot be read", text)
            self.assertNotIn("fix (Baton's default root)", text)

    def test_every_printed_login_fix_runs_as_printed(self):
        """06I review r2 (S2): each `fix: `...`` an account prints is RUN here AS PRINTED, and exits 0 -- a broker
        login, a forced login of unparseable content, a rename onto an unused prefixed name, a modes fix, and an
        interactive home's own provider login (the provider CLIs are this module's fakes)."""
        home = self.tmp / "home"
        home.mkdir()

        def ran(account, state=None, **options):
            state = account.login_state()[0] if state is None else state
            words = account.login_fix(state, **options)
            self.assertTrue(words.startswith("fix: `"), words)
            fix = words[len("fix: `"):-1]
            done = self.run_printed(fix, home,
                                    BATON_BROKER_ROOT=str(self.tmp / "elsewhere"))
            self.assertEqual(done.returncode, 0, fix + "\n" + done.stdout + done.stderr)
            return fix

        self.account("claude-missing")
        ran(broker_accounts.Account(self.root / "claude-missing"))
        self.assertIn("saved login present", broker_accounts.Account(self.root / "claude-missing").login_words()[1])
        (self.account("claude-bad").joinpath(".credentials.json")).write_text("{bad")
        self.assertIn("--force", ran(broker_accounts.Account(self.root / "claude-bad")))
        self.assertIn("saved login present", broker_accounts.Account(self.root / "claude-bad").login_words()[1])
        (self.root / "b").mkdir(mode=0o700)
        self.assertIn("mv -T", ran(broker_accounts.Account(self.root / "b", "claude")))
        self.assertIn("saved login present", broker_accounts.Account(self.root / "claude-b").login_words()[1])
        interactive = self.tmp / "interactive home"
        interactive.mkdir()
        ran(broker_accounts.Account(interactive, "claude"), broker_accounts.REQUIRED, broker=False)
        self.assertTrue((interactive / ".credentials.json").is_file())
        if os.geteuid() != 0:                                 # root searches any directory
            closed = self.account("claude-closed", claude_doc(T0 + 86400))
            os.chmod(closed.parent, 0o600)
            self.addCleanup(os.chmod, closed.parent, 0o700)
            account = broker_accounts.Account(closed.parent)
            self.assertEqual(account.login_state()[0], broker_accounts.UNREADABLE)
            self.assertTrue(ran(account).startswith("chmod 700 "))
            self.assertIsNone(broker_accounts.Account(closed.parent).login_state()[0])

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

    def test_a_14400_second_refresh_leaves_the_login_outliving_it_with_the_margin(self):
        """Job 0A9 (owner rule, round 4), the refresh path: the ceiling is a required parameter of `cmd_refresh`; an
        access token with 12000 seconds left is fresh for this build's 7200-second default and refreshed for 14400."""
        source = self.account("claude-team", claude_doc(T0 + 12000))
        refresher = FakeRefresher()
        code, text = self.run_tool("refresh", refresher=refresher)
        self.assertEqual((code, refresher.calls), (0, []), text)
        self.assertIn("refreshing for a 7200-second provider turn", text)
        self.assertIn("[claude-team] fresh: unchanged", text)
        code, text = self.run_tool("refresh", "--provider-turn-seconds", "14400", refresher=refresher)
        self.assertEqual((code, len(refresher.calls)), (0, 1), text)
        self.assertIn("[claude-team] refreshed", text)
        expires = json.loads(source.read_text())["claudeAiOauth"]["expiresAt"] / 1000
        self.assertGreaterEqual(expires - T0, credential_broker.required_seconds(14400))

    def test_a_ceiling_of_zero_or_less_is_refused_with_the_exact_retry(self):
        """Job 0A9 (round 5): a ceiling is a positive number of seconds. Zero or less refreshes nothing and prints
        the same request -- root, verb, accounts and options -- stating the 7200-second floor."""
        self.account("claude-team", claude_doc(T0 + 100))
        refresher = FakeRefresher()
        for stated in ("0", "-5"):
            code, text = self.run_tool("refresh", "claude-team", "--claude-endpoint", "https://fixture.invalid/t",
                                       "--provider-turn-seconds", stated, refresher=refresher)
            self.assertEqual((code, refresher.calls), (2, []), text)
            self.assertIn("--provider-turn-seconds " + stated + " is no provider-turn ceiling", text)
            fix = shlex.split(text.split("fix: `", 1)[1].split("`", 1)[0])
            self.assertEqual(fix[1:], [str(Path(broker_accounts.__file__).resolve()), "--root", str(self.root.resolve()),
                                       "refresh", "claude-team", "--claude-endpoint", "https://fixture.invalid/t",
                                       "--provider-turn-seconds", str(broker_accounts.MIN_WORKER_VALIDITY_SECONDS)])
        code, text = self.run_tool(*fix[2:], refresher=refresher)
        self.assertEqual((code, len(refresher.calls)), (0, 1), text)
        self.assertIn("refreshing for a 7200-second provider turn", text)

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
                T0, refresher=refresher, clock=clock,
                ceiling=__import__("tools.user_credentials", fromlist=["RunCeiling"]).RunCeiling.fixed(7200)))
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
