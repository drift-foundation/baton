"""04S S2: the installed `account` noun over fixture broker roots and fake provider CLIs.

Never reads a real home, broker root or credential file and never contacts a
provider: the broker root, the instance and the provider CLIs are fixtures in
a case-owned temporary directory, and refresh uses a fake refresher.
"""
import contextlib
import functools
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tools import account_command, broker_accounts, instance, stack_command
from tests.tools import test_broker_accounts as fixtures

# The real entry, with the fixture clock and fake refresher bound in; the
# installed router (`stack_command.cli`) still dispatches to it.
MAIN = account_command.main
SECRET = fixtures.SECRET
T0 = fixtures.T0


class AccountCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="04s-account-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.root = self.tmp / "broker"
        self.root.mkdir(mode=0o700)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "cli.log"
        for name in ("claude", "codex"):
            (self.bin / name).write_text(fixtures.FAKE_CLI)
            (self.bin / name).chmod(0o755)
        self.newdoc = self.tmp / "new-login.json"
        self.newdoc.write_text(json.dumps(fixtures.claude_doc(T0 + 86400)))
        self.destination = self.tmp / "instances" / "team-a"
        self.destination.mkdir(parents=True)
        self.selector = self.destination / "instance.json"
        places = instance.layout(self.destination)
        document = {name: places[name] for name in ("destination", "command", "deployment", "job_store",
                                                    "control_store", "state", "logs", "repository")}
        document.update(schema=instance.SCHEMA, authority_uuid="0" * 32, identity={"stand-in": True},
                        runtime={"digest": "sha256:" + "0" * 64, "files": 1})
        self.selector.write_text(json.dumps(document))
        self.write_workers([])
        self.registry = self.destination / "config" / "credential-sources.json"

    def write_workers(self, workers):
        Path(instance.layout(self.destination)["deployment"]).write_text(json.dumps({"workers": workers}))

    def broker_account(self, name, document):
        directory = self.root / name
        directory.mkdir(mode=0o700)
        path = directory / broker_accounts.PROVIDERS[name.split("-")[0]]["file"]
        path.write_text(json.dumps(document))
        path.chmod(0o600)
        return path

    def env(self, **extra):
        values = {"BATON_BROKER_ROOT": str(self.root), "BATON_INSTANCES_ROOT": str(self.tmp / "instances"),
                  "PATH": f"{self.bin}:/usr/bin:/bin", "LOG": str(self.log), "VAR": "CLAUDE_CONFIG_DIR",
                  "FILE": ".credentials.json", "NEWDOC": str(self.newdoc)}
        values.update(extra)
        return mock.patch.dict(os.environ, values)

    def account(self, *argv, refresher=None, **env):
        """The installed router, as an operator runs it."""
        out, err = io.StringIO(), io.StringIO()
        served = functools.partial(MAIN, refresher=refresher, clock=lambda: float(T0))
        with self.env(**env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(account_command, "main", served):
            code = stack_command.cli(["account", *argv])
        said = out.getvalue() + err.getvalue()
        self.assertNotIn(SECRET, said)
        return code, out.getvalue(), err.getvalue()

    def cli_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def registered(self):
        return json.loads(self.registry.read_text())


class TheAccountNoun(AccountCase):
    def test_add_logs_a_new_account_in_registers_it_privately_and_replays(self):
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-1")
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(len(self.cli_calls()), 1)
        self.assertIn("registered in " + str(self.registry), out)
        self.assertEqual(self.registry.stat().st_mode & 0o777, 0o600)
        held = self.registered()
        self.assertEqual(held["broker_root"], str(self.root))
        [entry] = held["sources"]
        self.assertEqual((entry["provider"], entry["reference"], entry["path"], entry["format"]),
                         ("operator-file", "claude-team", str(self.root / "claude-team" / ".credentials.json"),
                          "claude-oauth-broker"))
        self.assertNotIn(SECRET, self.registry.read_text())
        receipts = list((self.destination / "config" / "account-requests").iterdir())
        self.assertEqual(len(receipts), 1)
        self.assertNotIn(SECRET, receipts[0].read_text())
        # The same id and arguments: the original answer, no second login.
        code, again, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-1")
        self.assertEqual(code, 0, err)
        self.assertIn("replayed request r-1; nothing was changed", again)
        self.assertEqual(len(self.cli_calls()), 1)
        # The same id with other arguments refuses.
        code, out, err = self.account("add", "claude-other", "--instance", str(self.selector), "--request-id", "r-1")
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("refused: request 'r-1' already names `account add`"), err)
        self.assertIn("use a fresh --request-id", err)

    def test_a_healthy_broker_account_is_registered_without_a_login(self):
        self.broker_account("codex-shared", fixtures.codex_doc(T0 + 864000, T0 - 60))
        code, out, err = self.account("add", "codex-shared", "--instance", str(self.selector), "--request-id", "r-2")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.cli_calls(), [])
        code, out, err = self.account("add", "codex-shared", "--instance", str(self.selector), "--request-id", "r-3")
        self.assertIn("already registered", out)

    def test_a_failed_login_registers_nothing_and_keeps_no_receipt(self):
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-4",
                                      FAIL="1")
        self.assertEqual(code, 2)
        self.assertIn("did not complete, so nothing was registered", err)
        self.assertIn("`claude` CLI is installed on PATH", err)
        self.assertFalse(self.registry.exists())
        self.assertFalse((self.destination / "config" / "account-requests").exists() and
                         any((self.destination / "config" / "account-requests").iterdir()))
        # The fix made, the same id succeeds.
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-4")
        self.assertEqual(code, 0, err)

    def test_check_names_each_fix_and_list_shows_registration(self):
        self.broker_account("claude-good", fixtures.claude_doc(T0 + 86400))
        stale = self.broker_account("claude-stale", fixtures.claude_doc(T0 + 86400))
        self.broker_account("codex-elsewhere", fixtures.codex_doc(T0 + 864000, T0 - 60))
        for name in ("claude-good", "claude-stale"):
            self.assertEqual(self.account("add", name, "--instance", str(self.selector), "--request-id", "a-" + name)[0], 0)
        Path(str(stale) + ".broker-relogin").write_text("invalid_grant\n")
        code, out, err = self.account("check", "--instance", str(self.selector))
        self.assertEqual(code, 1, err)
        self.assertIn("[claude-good] age", out)
        self.assertIn("[claude-stale] needs login (refresh refused with invalid_grant); fix: "
                      "`baton-v12-stack account login claude-stale --instance " + str(self.selector) + "`", out)
        self.assertIn("2 accounts, 1 need attention", out)
        code, out, err = self.account("check", "codex-elsewhere", "--instance", str(self.selector))
        self.assertEqual(code, 2)
        self.assertIn("not registered with this instance: codex-elsewhere; add each with "
                      "`baton-v12-stack account add codex-elsewhere", err)
        code, out, err = self.account("list", "--instance", str(self.selector))
        self.assertEqual(code, 0, err)
        self.assertIn("[codex-elsewhere]", out)
        self.assertIn("registered here no", out)
        self.assertIn("3 accounts, 2 registered here", out)

    def test_check_without_registered_accounts_names_add(self):
        code, out, err = self.account("check", "--instance", str(self.selector))
        self.assertEqual(code, 2)
        self.assertIn("no account is registered with this instance", err)
        self.assertIn("baton-v12-stack account add ACCOUNT --instance " + str(self.selector), err)

    def test_remove_refuses_while_a_worker_delivers_it_and_then_drops_the_entry(self):
        self.broker_account("claude-a", fixtures.claude_doc(T0 + 86400))
        self.broker_account("claude-b", fixtures.claude_doc(T0 + 86400))
        for name in ("claude-a", "claude-b"):
            self.account("add", name, "--instance", str(self.selector), "--request-id", "a-" + name)
        self.write_workers([{"worker_id": "impl-1", "deployment": {
            "credential_sources": str(self.registry),
            "credential_profile": {"claude": {"provider": "operator-file", "reference": "claude-a"}}}}])
        code, out, err = self.account("remove", "claude-a", "--instance", str(self.selector), "--request-id", "x-1")
        self.assertEqual(code, 2)
        self.assertIn("worker(s) impl-1 of this instance deliver claude-a", err)
        self.assertIn(" pool remove-worker impl-1 --instance " + str(self.selector), err)
        code, out, err = self.account("remove", "claude-b", "--instance", str(self.selector), "--request-id", "x-2")
        self.assertEqual(code, 0, err)
        self.assertEqual([one["reference"] for one in self.registered()["sources"]], ["claude-a"])
        self.assertTrue((self.root / "claude-b" / ".credentials.json").exists())
        self.write_workers([])
        self.assertEqual(self.account("remove", "claude-a", "--instance", str(self.selector), "--request-id", "x-3")[0], 0)
        self.assertFalse(self.registry.exists())

    def test_refresh_goes_through_the_broker_and_replays_without_refreshing(self):
        source = self.broker_account("claude-old", fixtures.claude_doc(T0 + 60))
        self.account("add", "claude-old", "--instance", str(self.selector), "--request-id", "a-1")
        refresher = fixtures.FakeRefresher()
        code, out, err = self.account("refresh", "--instance", str(self.selector), "--request-id", "f-1", refresher=refresher)
        self.assertEqual(code, 0, err)
        self.assertIn("[claude-old] refreshed", out)
        self.assertEqual(len(refresher.calls), 1)
        self.assertEqual(json.loads(source.read_text())["claudeAiOauth"]["refreshToken"], "rot-" + SECRET)
        code, out, err = self.account("refresh", "--instance", str(self.selector), "--request-id", "f-1", refresher=refresher)
        self.assertEqual(code, 0, err)
        self.assertIn("replayed request f-1", out)
        self.assertEqual(len(refresher.calls), 1)

    def test_login_takes_no_request_id_and_names_add_for_an_unknown_account(self):
        code, out, err = self.account("login", "claude-new", "--instance", str(self.selector))
        self.assertEqual(code, 2)
        self.assertIn("baton-v12-stack account add claude-new --instance", err)
        self.broker_account("claude-new", fixtures.claude_doc(T0 + 86400))
        code, out, err = self.account("login", "claude-new", "--instance", str(self.selector))
        self.assertEqual(code, 0, err)
        self.assertIn("healthy: no login needed", out)
        self.assertEqual(self.cli_calls(), [])
        self.newdoc.write_text(json.dumps(fixtures.claude_doc(T0 + 172800) | {"claudeAiOauth": dict(
            fixtures.claude_doc(T0 + 172800)["claudeAiOauth"], refreshToken="other-" + SECRET)}))
        code, out, err = self.account("login", "claude-new", "--instance", str(self.selector), "--force")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.cli_calls()), 1)
        code, out, err = self.account("login", "claude-new", "--instance", str(self.selector), "--request-id", "l-1")
        self.assertEqual(code, 2)

    def test_a_second_copy_refuses_every_writer_with_its_fix(self):
        self.broker_account("claude-a", fixtures.claude_doc(T0 + 86400))
        loose = self.destination / "config" / ".credentials.json"
        loose.parent.mkdir(parents=True)
        loose.write_text(json.dumps(fixtures.claude_doc(T0 + 86400)))
        code, out, err = self.account("add", "claude-a", "--instance", str(self.selector), "--request-id", "c-1")
        self.assertEqual(code, 2)
        self.assertIn("add refused: 1 second copy", err)
        self.assertIn("rm -- " + str(loose), err)
        self.assertFalse(self.registry.exists())

    def test_the_names_root_and_instance_are_refused_with_fixes(self):
        code, out, err = self.account("add", "gemini-x", "--instance", str(self.selector), "--request-id", "n-1")
        self.assertIn("is not an account name", err)
        self.broker_account("claude-a", fixtures.claude_doc(T0 + 86400))
        self.account("add", "claude-a", "--instance", str(self.selector), "--request-id", "n-2")
        code, out, err = self.account("add", "claude-b", "--instance", str(self.selector), "--request-id", "n-3",
                                      "--broker-root", str(self.tmp / "other"))
        self.assertEqual(code, 2)
        self.assertIn("uses the broker root " + str(self.root) + "; omit --broker-root", err)
        self.registry.chmod(0o644)
        code, out, err = self.account("list", "--instance", str(self.selector))
        self.assertIn("chmod 600 " + str(self.registry), err)
        code, out, err = self.account("list", "--instance", str(self.tmp / "missing" / "instance.json"))
        self.assertIn("instance bootstrap --inputs <inputs.json>", err)
        self.assertNotIn("just ", err)
        code, out, err = self.account("add", "claude-a", "--instance", str(self.selector))
        self.assertEqual(code, 2)
        self.assertIn("--request-id", err)


if __name__ == "__main__":
    unittest.main()
