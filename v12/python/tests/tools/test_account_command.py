"""04S S2: the installed `account` noun over fixture broker roots and fake provider CLIs.

Never reads a real home, broker root or credential file and never contacts a
provider: the broker root, the instance and the provider CLIs are fixtures in
a case-owned temporary directory, and refresh uses a fake refresher.
"""
import contextlib
import functools
import io
import json
import shlex
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tools import account_command, broker_accounts, instance, stack_command
from tools.user_credentials import RunCeiling

# Job 0A9: every delivery names its Run's provider-turn ceiling (a required parameter); these cases deliver for one.
CEILING = RunCeiling.fixed(7200)
from tests.tools import test_broker_accounts as fixtures

# The real entry, with the fixture clock and fake refresher bound in; the
# installed router (`stack_command.cli`) still dispatches to it.
MAIN = account_command.main
SECRET = fixtures.SECRET
T0 = fixtures.T0


from tests.tools import assert_provider_cli_guarded, install_provider_cli_guard as setUpModule  # noqa: E402,F401  06Q


class NoLiveProviderCli(unittest.TestCase):
    def test_every_test_here_runs_behind_refusing_provider_cli_stand_ins(self):
        """06Q: no test in this module can reach a real `claude` or `codex` login."""
        assert_provider_cli_guarded(self)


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

    def test_an_unreadable_saved_login_is_never_replaced_by_add(self):
        """06Q: a login that cannot be read is not a lapse: `add` launches no login and
        names the fix, an explicit `account login --force` of exactly this instance."""
        path = self.broker_account("claude-team", fixtures.claude_doc(T0 + 86400))
        path.write_text("{not json")
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-9")
        self.assertEqual(code, 2)
        self.assertEqual(self.cli_calls(), [])
        self.assertIn("claude-team: cannot read saved login: not valid JSON; fix: `baton-v12-stack account login "
                      "claude-team --instance " + str(self.selector) + " --broker-root " + str(self.root) + " --force`", err)
        self.assertFalse(self.registry.exists())
        self.assertEqual(path.read_text(), "{not json")
        # `account login` without --force does not replace it either; with --force it does.
        code, out, err = self.account("login", "claude-team", "--instance", str(self.selector))
        self.assertEqual((code, self.cli_calls()), (1, []))
        self.assertIn("cannot read saved login: not valid JSON", out)
        code, out, err = self.account("login", "claude-team", "--instance", str(self.selector), "--force")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.cli_calls()), 1)

    def test_a_relogin_record_never_lets_add_replace_an_unreadable_login(self):
        """06Q review r3 C-d: the relogin record does not bypass source readability."""
        path = self.broker_account("claude-team", fixtures.claude_doc(T0 + 86400))
        path.write_text("{not json")
        Path(str(path) + ".broker-relogin").write_text("invalid_grant\n")
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-13")
        self.assertEqual((code, self.cli_calls()), (2, []))
        self.assertIn("claude-team: cannot read saved login: not valid JSON; fix: `", err)
        self.assertEqual(path.read_text(), "{not json")
        self.assertFalse(self.registry.exists())

    def test_a_login_that_cannot_be_inspected_is_never_replaced_by_add(self):
        """06Q review r2 C-d: a healthy login inside an unsearchable directory is UNREADABLE;
        `add` refuses with the modes fix and launches no login."""
        if os.geteuid() == 0:
            return  # root searches any directory; the decision itself is covered in test_broker_accounts
        path = self.broker_account("claude-team", fixtures.claude_doc(T0 + 86400))
        before = path.read_bytes()
        os.chmod(path.parent, 0o600)
        try:
            code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-10")
        finally:
            os.chmod(path.parent, 0o700)
        self.assertEqual(code, 2)
        self.assertEqual(self.cli_calls(), [])
        self.assertIn("cannot read saved login: cannot inspect " + str(path) + ": Permission denied; fix: `chmod 700 "
                      + str(path.parent) + " && chmod 600 " + str(path) + "`", err)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.registry.exists())

    def test_a_printed_forced_login_acts_only_on_the_root_it_was_decided_on(self):
        """06Q review r2 C-b: the fix printed for root B, run while the environment names root A,
        replaces B's unreadable login and never A's healthy same-named one."""
        healthy = self.broker_account("claude-team", fixtures.claude_doc(T0 + 86400))
        before = healthy.read_bytes()
        other = self.tmp / "broker B"
        (other / "claude-team").mkdir(parents=True, mode=0o700)
        (other / "claude-team" / ".credentials.json").write_text("{not json")
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-11",
                                      "--broker-root", str(other))
        self.assertEqual((code, self.cli_calls()), (2, []))
        printed = err.split("fix: `", 1)[1].split("`", 1)[0]
        argv = shlex.split(printed)
        self.assertEqual(argv[:3], ["baton-v12-stack", "account", "login"])
        self.assertEqual(argv[argv.index("--broker-root") + 1], str(other))
        code, out, err = self.account(*argv[2:])  # the environment still names root A
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.cli_calls()), 1)
        self.assertEqual(healthy.read_bytes(), before)
        self.assertEqual(json.loads((other / "claude-team" / ".credentials.json").read_text()), fixtures.claude_doc(T0 + 86400))
        # Once the instance's registry names root A, a fix for root B is refused, not applied to A.
        self.assertEqual(self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-12")[0], 0)
        code, out, err = self.account("login", "claude-team", "--instance", str(self.selector), "--broker-root", str(other), "--force")
        self.assertEqual(code, 2)
        self.assertIn("omit --broker-root", err)
        self.assertEqual(len(self.cli_calls()), 1)
        self.assertEqual(healthy.read_bytes(), before)

    def test_a_quoted_tilde_broker_root_is_refused_with_the_retry_that_works(self):
        """06I (owner): `~` is the shell's job. `add` would create a quoted `~/x` as a directory called `~`, so it is
        refused before anything is made. The printed retry is built only from valid inputs -- the root this instance's
        registry names, else the environment's unless it too is a quoted `~`, else Baton's default (created by the
        retry when absent) -- with the verb that was run, its account and options; a `login` of an account not under
        that root is the `add` that creates it. EVERY retry is RUN here as printed, through the installed router, and
        succeeds."""
        home = self.tmp / "home"
        default = home / ".config" / "baton" / "broker"
        here = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, here)

        def refused(*verb, **env):
            code, out, err = self.account(*verb, "--instance", str(self.selector), "--broker-root", "~/b",
                                          HOME=str(home), **env)
            self.assertEqual(code, 2, out + err)
            self.assertIn("never expands it", err)
            self.assertFalse((self.tmp / "~" / "b").exists())
            argv = shlex.split(err.split("or run `", 1)[1].split("`", 1)[0])
            self.assertEqual(argv[:2], ["baton-v12-stack", "account"])
            return argv

        def runs(argv, **env):
            code, out, err = self.account(*argv[2:], HOME=str(home), **env)
            self.assertEqual(code, 0, shlex.join(argv) + "\n" + out + err)

        # No registry, the environment's root a quoted `~` too, Baton's default root absent: a `login` of an account
        # nowhere is the `add` at the default root, with a fresh request id; run as printed, it creates and adds.
        self.assertFalse(default.exists())
        argv = refused("login", "claude-team", BATON_BROKER_ROOT="~/env")
        self.assertEqual(argv[1:4], ["account", "add", "claude-team"])
        self.assertEqual(argv[argv.index("--broker-root") + 1], str(default))
        self.assertIn("--request-id", argv)
        runs(argv, BATON_BROKER_ROOT="~/env")
        self.assertEqual(self.registered()["broker_root"], str(default))
        self.assertFalse((self.tmp / "~").exists())
        # `add` keeps its verb, with a fresh request id, not the one that was refused.
        argv = refused("add", "claude-two", "--request-id", "r-t1", BATON_BROKER_ROOT="")
        self.assertEqual(argv[1:4], ["account", "add", "claude-two"])
        self.assertNotEqual(argv[argv.index("--request-id") + 1], "r-t1")
        runs(argv, BATON_BROKER_ROOT="")

        # A registry on a NON-default root -- a full path that holds a directory called `~`, typed explicitly -- is the
        # root every retry names, whatever the environment says.
        self.registry.unlink()
        pool = self.tmp / "~" / "pool"
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-t2",
                                      "--broker-root", str(pool), HOME=str(home))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.registered()["broker_root"], str(pool))
        argv = refused("login", "claude-team", "--force", BATON_BROKER_ROOT=str(self.tmp / "elsewhere"))
        self.assertEqual(argv[1:4], ["account", "login", "claude-team"])
        self.assertIn("--force", argv)
        self.assertNotIn("--request-id", argv)
        self.assertEqual(argv[argv.index("--broker-root") + 1], str(pool))
        calls = len(self.cli_calls())
        renewed = self.tmp / "renewed-login.json"
        document = fixtures.claude_doc(T0 + 86400)
        document["claudeAiOauth"]["refreshToken"] += "-renewed"
        renewed.write_text(json.dumps(document))
        runs(argv, BATON_BROKER_ROOT=str(self.tmp / "elsewhere"), NEWDOC=str(renewed))
        self.assertEqual(len(self.cli_calls()), calls + 1)
        # A `login` of an account not yet under the registry's root: the retry is the `add` there.
        argv = refused("login", "claude-new")
        self.assertEqual(argv[1:4], ["account", "add", "claude-new"])
        self.assertEqual(argv[argv.index("--broker-root") + 1], str(pool))
        runs(argv)
        self.assertIn("claude-new", json.dumps(self.registered()))
        self.assertFalse(default.joinpath("claude-new").exists())

    def test_a_registry_rooted_under_a_symlink_takes_more_accounts_by_either_spelling(self):
        """06I review r3 (A2): a registry whose broker_root is spelled through a symlink (`/lib/...` for `/usr/lib/...`)
        holds its sources in that spelling. A typed --broker-root that is the same root by real path -- the link's
        spelling or the real one -- is that registry's root and is kept as the registry spells it, so adding a second
        and third account succeeds and the registry stays one root."""
        real = self.tmp / "usr-lib" / "demo-06i"
        real.mkdir(parents=True, mode=0o700)
        (self.tmp / "lib").symlink_to(self.tmp / "usr-lib")
        linked = self.tmp / "lib" / "demo-06i"
        code, out, err = self.account("add", "claude-one", "--instance", str(self.selector), "--request-id", "r-l1",
                                      "--broker-root", str(real))
        self.assertEqual(code, 0, out + err)
        # The registry as the base wrote it for a root named through the link: every path in the link's spelling.
        held = self.registry.read_text().replace(str(real), str(linked))
        self.registry.write_text(held)
        self.assertEqual(self.registered()["broker_root"], str(linked))
        for name, typed in (("claude-two", str(linked)), ("claude-three", str(real)), ("claude-four", None)):
            with self.subTest(typed=typed):
                code, out, err = self.account("add", name, "--instance", str(self.selector), "--request-id", "r-" + name,
                                              *(("--broker-root", typed) if typed else ()))
                self.assertEqual(code, 0, out + err)
                document = self.registered()
                self.assertEqual(document["broker_root"], str(linked))
                self.assertEqual({os.path.dirname(os.path.dirname(one["path"])) for one in document["sources"]}, {str(linked)})
                self.assertTrue((real / name).is_dir())
        code, out, err = self.account("check", "--instance", str(self.selector))
        self.assertEqual(code, 0, out + err)
        self.assertIn("4 accounts", out)

    def test_a_typed_broker_root_is_resolved_by_its_real_path(self):
        """06I (owner): a typed --broker-root is resolved once from where the command was typed, by its real path:
        `link/..` is the link target's parent, never the lexical one."""
        (self.tmp / "deep" / "sub").mkdir(parents=True)
        (self.tmp / "hop").symlink_to(self.tmp / "deep" / "sub")
        here = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, here)
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "r-rp",
                                      "--broker-root", "hop/../broker")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.registered()["broker_root"], str(self.tmp / "deep" / "broker"))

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
        self.assertIn("[claude-good] saved login present", out)
        self.assertIn("[claude-stale] LOGIN REQUIRED (refresh refused with invalid_grant); fix: "
                      "`baton-v12-stack account login claude-stale --instance " + str(self.selector)
                      + " --broker-root " + str(self.root) + "`", out)
        self.assertIn("2 accounts, 1 need attention", out)
        code, out, err = self.account("check", "codex-elsewhere", "--instance", str(self.selector))
        self.assertEqual(code, 2)
        self.assertIn("not registered with this instance: codex-elsewhere; add each with "
                      "`baton-v12-stack account add codex-elsewhere", err)
        code, out, err = self.account("list", "--instance", str(self.selector))
        self.assertEqual(code, 0, err)
        self.assertIn("[codex-elsewhere] saved login present; registered here no", out)
        self.assertIn("[claude-stale] LOGIN REQUIRED (refresh refused with invalid_grant); fix: "
                      "`baton-v12-stack account login claude-stale --instance " + str(self.selector)
                      + " --broker-root " + str(self.root) + "`; registered here yes", out)
        for word in ("expires", "EXPIRED", "age "):
            self.assertNotIn(word, out)
        self.assertIn("3 accounts, 2 registered here", out)

    def test_list_and_check_show_an_account_paused_for_this_instance_with_its_resume(self):
        """05U: `account list` and `account check` show a paused account with
        actor, time and the exact resume command; a pause is the operator's
        own choice, so it is never counted as a fault, and nothing in the
        broker root is written to show it."""
        import shlex
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import JobStore, account_pause, worker_lock
        self.broker_account("claude-good", fixtures.claude_doc(T0 + 86400))
        self.broker_account("codex-elsewhere", fixtures.codex_doc(T0 + 864000, T0 - 60))
        self.assertEqual(self.account("add", "claude-good", "--instance", str(self.selector), "--request-id", "a-1")[0], 0)
        code, clean, err = self.account("check", "--instance", str(self.selector))
        self.assertEqual(code, 0, err)
        # No Job store yet: nothing is paused and nothing is said about it.
        self.assertNotIn("PAUSED", clean + self.account("list", "--instance", str(self.selector))[1])
        place = Path(instance.layout(self.destination)["job_store"])
        place.parent.mkdir(parents=True, exist_ok=True)
        at = "2026-12-16T08:00:00.000Z"
        store = JobStore.open(str(place), authority_uuid="0" * 32, incarnation="pause-fixture", clock=lambda: at)
        try:
            owner = _Owner("0" * 32, "fixture.owner", "principal:owner", 0, (str(self.tmp),))
            account_pause.pause(store, owner, operation_id="p-1", account="claude-good", reason="conserve the subscription",
                                selector=str(self.selector))
        finally:
            store.close()
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        resume = shlex.join(["baton-v12-stack", "account", "resume", "claude-good", "--instance", str(self.selector),
                             "--request-id", worker_lock.request_id("account", "resume", "claude-good", "p-1")])
        said = ("PAUSED  [claude-good] for this instance since " + at + " by fixture.owner (conserve the subscription); "
                "workers: none yet; resume: `" + resume + "`")
        code, out, err = self.account("check", "--instance", str(self.selector))
        self.assertEqual(code, 0, err)  # still healthy: a pause is not a fault
        self.assertIn(said, out)
        self.assertIn("1 accounts, 0 need attention, 1 paused here", out)
        code, out, err = self.account("list", "--instance", str(self.selector))
        self.assertEqual(code, 0, err)
        self.assertIn("registered here yes; PAUSED for this instance since " + at + " by fixture.owner (conserve the subscription)", out)
        self.assertIn(said, out)
        self.assertIn("2 accounts, 1 registered here, 1 paused here", out)
        self.assertFalse(any("[codex-elsewhere]" in line and "PAUSED" in line for line in out.splitlines()))
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)
        # An unreadable Job store is said, with where a wait is still shown; never a silent "not paused".
        place.write_bytes(b"not a database")
        code, out, err = self.account("list", "--instance", str(self.selector))
        self.assertEqual(code, 0, err)
        self.assertIn("PAUSED unknown: this instance's Job store exists but could not be read", out)
        self.assertIn("`baton-v12-stack job list --instance " + str(self.selector) + "`", out)

    def test_pause_and_resume_are_listed_parsed_and_refused_with_a_runnable_command(self):
        """05U: the verbs are served by the installed router; a stand-in
        instance (no installed Job store) is refused with the command to rerun."""
        code, out, err = self.account("--help")
        self.assertEqual(code, 0, err)
        for verb in ("pause", "resume"):
            self.assertRegex(out, r"(?m)^\s+" + verb + r"\s+\S")
        code, out, err = self.account("pause", "not-an-account", "--instance", str(self.selector), "--request-id", "p-0")
        self.assertEqual(code, 2)
        self.assertIn("is not an account name", err)
        self.broker_account("claude-good", fixtures.claude_doc(T0 + 86400))
        self.assertEqual(self.account("add", "claude-good", "--instance", str(self.selector), "--request-id", "a-1")[0], 0)
        receipts = sorted((self.destination / "config" / "account-requests").iterdir())
        code, out, err = self.account("pause", "claude-good", "--instance", str(self.selector), "--request-id", "p-1")
        self.assertEqual(code, 2, out)
        self.assertTrue(err.startswith("refused: "), err)
        self.assertIn("Nothing was changed; no `account` command repairs an instance, so fix what it names and rerun "
                      "`baton-v12-stack account pause claude-good --instance " + str(self.selector) + " --request-id p-1`", err)
        # No file receipt is kept for a pause: the Job store journal is its receipt.
        self.assertEqual(sorted((self.destination / "config" / "account-requests").iterdir()), receipts)

    def test_a_request_id_the_job_store_journal_holds_is_refused_by_the_file_receipt_verbs(self):
        """05U round 2 (review item 5): ONE request-id namespace for every
        `account` verb. `pause` and `resume` keep theirs in the Job store
        journal; a fresh add, remove or refresh refuses such an id before it
        touches anything, and names its own command with a fresh id."""
        import shlex
        import uuid
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import JobStore, account_pause
        self.broker_account("claude-good", fixtures.claude_doc(T0 + 60))
        self.broker_account("claude-new", fixtures.claude_doc(T0 + 86400))
        code, added, err = self.account("add", "claude-good", "--instance", str(self.selector), "--request-id", "a-1")
        self.assertEqual(code, 0, err)
        place = Path(instance.layout(self.destination)["job_store"])
        place.parent.mkdir(parents=True, exist_ok=True)
        store = JobStore.open(str(place), authority_uuid="0" * 32, incarnation="pause-fixture", clock=lambda: "2026-12-16T08:00:00.000Z")
        try:
            owner = _Owner("0" * 32, "fixture.owner", "principal:owner", 0, (str(self.tmp),))
            account_pause.pause(store, owner, operation_id="p-1", account="claude-good", selector=str(self.selector))
        finally:
            store.close()
        registered, calls = self.registered(), self.cli_calls()
        receipts = sorted((self.destination / "config" / "account-requests").iterdir())
        refresher = fixtures.FakeRefresher()
        for argv in (("add", "claude-new"), ("remove", "claude-good"), ("refresh",), ("refresh", "claude-good")):
            with self.subTest(argv=argv):
                code, out, err = self.account(*argv, "--instance", str(self.selector), "--request-id", "p-1", refresher=refresher)
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn("request 'p-1' is already recorded in this instance's Job store journal (account.pause-control); "
                              "this `account " + argv[0] + "` needs its own id: rerun as `", err)
                self.assertIn("Nothing was changed.", err)
                words = shlex.split(err[err.index("rerun as `") + len("rerun as `"):].split("`")[0])
                self.assertEqual(words[:-1], ["baton-v12-stack", "account", *argv, "--instance", str(self.selector), "--request-id"])
                self.assertNotEqual(words[-1], "p-1")
                uuid.UUID(words[-1])
        # Nothing was changed, refreshed, logged in or receipted.
        self.assertEqual((self.registered(), self.cli_calls(), refresher.calls), (registered, calls, []))
        self.assertEqual(sorted((self.destination / "config" / "account-requests").iterdir()), receipts)
        # A kept file receipt still replays (the journal is asked about FRESH requests only), and a fresh id works.
        code, out, err = self.account("add", "claude-good", "--instance", str(self.selector), "--request-id", "a-1")
        self.assertEqual((code, out), (0, added + "replayed request a-1; nothing was changed\n"), err)
        self.assertEqual(self.account("add", "claude-new", "--instance", str(self.selector), "--request-id", "a-2")[0], 0)
        # A Job store that cannot be read cannot show the id unused: refused, never assumed.
        place.write_bytes(b"not a database")
        code, out, err = self.account("remove", "claude-new", "--instance", str(self.selector), "--request-id", "x-9")
        self.assertEqual(code, 2)
        self.assertIn("request 'x-9' cannot be shown unused: this instance's Job store", err)
        self.assertIn("No `account` command repairs a Job store", err)
        self.assertEqual(sorted(one["reference"] for one in self.registered()["sources"]), ["claude-good", "claude-new"])

    def test_a_worker_on_an_alias_of_the_account_counts_as_delivering_it(self):
        """05U round 2 (review item 2): a registry entry may name the broker
        account under another reference. The worker mapping follows the
        broker directory, so `remove` cannot strand a worker that delivers
        the account under an alias."""
        self.broker_account("claude-a", fixtures.claude_doc(T0 + 86400))
        self.assertEqual(self.account("add", "claude-a", "--instance", str(self.selector), "--request-id", "a-1")[0], 0)
        document = self.registered()
        document["sources"][0]["reference"] = "team-alias"
        self.registry.write_text(json.dumps(document))
        self.write_workers([{"worker_id": "impl-1", "deployment": {
            "credential_sources": str(self.registry),
            "credential_profile": {"claude": {"provider": "operator-file", "reference": "team-alias"}}}}])
        self.assertEqual(account_command.Context(str(self.selector)).workers_mapping("claude-a"), ["impl-1"])
        code, out, err = self.account("remove", "claude-a", "--instance", str(self.selector), "--request-id", "x-1")
        self.assertEqual(code, 2, out)
        self.assertIn("worker(s) impl-1 of this instance deliver claude-a", err)
        self.assertEqual(self.registered(), document)

    # -- 05U round 3 (rule U4): every refusal names a PROVEN remedy, or says plainly that none exists ----------

    def pool_worker(self, worker_id, reference, sources="registry", provider="operator-file"):
        return {"worker_id": worker_id, "deployment": {
            "credential_sources": str(self.registry) if sources == "registry" else sources,
            "credential_profile": {"claude": {"provider": provider, "reference": reference}}}}

    def mapping(self):
        """Each worker's accounts and unresolved references (owner ruling 2026-12-24: its `logins` are asserted where
        the shared-login listing is, `test_pool_apply`)."""
        from tools import account_identities
        return {worker: {key: value for key, value in one.items() if key != "logins"}
                for worker, one in account_identities.of_instance(str(self.selector)).items()}

    def test_the_remedy_an_unresolved_mapping_names_is_proven_by_running_it(self):
        """A worker selects `operator-file:claude-ghost`, which the one
        registry its instance's pool workers name does not hold. The remedy
        printed is `account add claude-ghost`; this runs exactly that command
        and the mapping resolves. (The login is the fixture's fake CLI.)"""
        import shlex
        from tests.tools import test_cli_help as cli
        self.write_workers([self.pool_worker("impl-1", "claude-ghost")])
        entry, = self.mapping()["impl-1"]["unresolved"]
        self.assertIn("does not exist yet, so it has no source operator-file:claude-ghost", entry["why"])
        self.assertIsNone(entry["advice"])
        words = shlex.split(entry["fix"])
        self.assertEqual(words[:6], ["baton-v12-stack", "account", "add", "claude-ghost", "--instance", str(self.selector)])
        self.assertEqual(cli.invocation_problems(words[1:], cli.installed_leaves()), [])
        code, out, err = self.account(*words[2:])
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.mapping()["impl-1"], dict(accounts=["claude-ghost"], unresolved=[]))

    def test_a_reference_that_goes_missing_again_is_repaired_by_a_fresh_request_each_time(self):
        """Round 4 (rule U4'; review blocker 6). The repair command's request
        id was derived from the worker and the reference only, so the SECOND
        time the same reference went missing the printed command replayed the
        receipt of the first repair and changed nothing. Each recurrence now
        names the first id of that repair with no kept receipt. The repair is
        run twice here, and the stale command is shown to replay.

        Also the durable diagnostic of a delivery (blocker 4): the attempt was
        admitted delivering claude-ghost; when the reference is gone the gate
        refuses before delivery, journals expected and actual identity with
        this repair, and clears it by itself once the repair is run."""
        import shlex
        from baton_v12.job_manager import JobStore, account_pause
        from tools import account_identities
        worker = self.pool_worker("impl-1", "claude-ghost")
        self.write_workers([worker])
        missing = lambda: self.mapping()["impl-1"]["unresolved"][0]["fix"]
        run = lambda command: self.account(*shlex.split(command)[2:])
        drop = self.registry.unlink  # by hand: the registry that named the reference is gone again
        first = missing()
        self.assertEqual(missing(), first)  # stable while the repair is owed
        self.assertEqual(run(first)[0], 0)
        self.assertEqual(self.mapping()["impl-1"], dict(accounts=["claude-ghost"], unresolved=[]))
        Path(instance.layout(self.destination)["job_store"]).parent.mkdir(parents=True, exist_ok=True)
        jobs = JobStore.open(instance.layout(self.destination)["job_store"], authority_uuid="0" * 32, incarnation="repair",
                             clock=lambda: "2026-09-02T00:00:00.000Z")
        self.addCleanup(jobs.close)
        gate = account_identities.gate(jobs, worker["deployment"], worker_id="impl-1", role="derived-result judgment", pooled=True)
        self.assertEqual(gate("attempt-1", job_id="job-1", ceiling=CEILING)["accounts"], ["claude-ghost"])
        freeze = lambda: account_pause.record_identities(jobs, self.mapping(), source="deployment")  # as a composing deployment does
        seen = [first]
        for recurrence in (1, 2):
            with self.subTest(recurrence=recurrence):
                drop()
                unresolved = missing()
                self.assertNotIn(unresolved, seen)
                freeze()
                self.assertEqual([one["fix"] for one in account_pause.unresolved(jobs).get("impl-1", [])] or
                                 [one["fix"] for one in account_pause.identities(jobs)["impl-1"]["unresolved"]], [unresolved])
                # THE DELIVERY IS REFUSED with a durable diagnostic that names exactly its repair. Job 06F: the attempt is
                # bound to a source and no registry names a broker root any more, so its repair names the admitted one.
                for _ in range(2):
                    with self.assertRaises(account_pause.Held) as caught:
                        gate("attempt-1", job_id="job-1", ceiling=CEILING)
                held, = account_pause.held_attempts(jobs)
                cause, = held["wait"]["causes"]
                repair = cause["fix"]
                self.assertEqual(shlex.split(repair)[:6], ["baton-v12-stack", "account", "add", "claude-ghost", "--broker-root",
                                                           os.path.realpath(self.root)])
                self.assertNotIn(repair, seen)
                self.assertIn("`" + repair + "` restores it", caught.exception.message)
                self.assertEqual((cause["kind"], cause["fix"], held["wait"]["fixes"]), ("account-changed", repair, [repair]))
                self.assertEqual((cause["expected"]["accounts"], cause["actual"]), (["claude-ghost"], dict(
                    worker_id="impl-1", accounts=[], unresolved=["claude-ghost"])))
                # 05U round 8 (P2): the command never travels inside the escaped prose; it is the cause's `fix` and
                # the `restore` exit's own `command`, which a reader prints verbatim.
                self.assertIn("nothing was delivered (refused before the runtime start); repair it with the restore command printed "
                              "for this cause", cause["detail"])
                self.assertNotIn(repair, cause["detail"])
                self.assertEqual([(one["label"], one["command"]) for one in cause["exits"]][:1], [("restore", repair)])
                # WHY IT MUST BE FRESH: every earlier repair command replays its own receipt and repairs nothing.
                for stale in seen:
                    code, out, err = run(stale)
                    self.assertEqual(code, 0)
                    self.assertIn("replayed request", out)
                with self.assertRaises(account_pause.Held) as caught:
                    gate("attempt-1", job_id="job-1", ceiling=CEILING)
                self.assertIn("`" + repair + "` restores it", caught.exception.message)
                # RUN AS PRINTED: it registers the reference again; the next ask clears the diagnostic and passes.
                code, out, err = run(repair)
                self.assertEqual((code, err), (0, ""), out)
                self.assertNotIn("replayed request", out)
                self.assertEqual(self.mapping()["impl-1"], dict(accounts=["claude-ghost"], unresolved=[]))
                # The registry change re-froze the mapping, so the scheduler's pause filter (which reads the journal,
                # never the file) stops holding this worker as unresolved without a restart.
                frozen = account_pause.identities(jobs)["impl-1"]
                self.assertEqual([login[0] for login in frozen.pop("logins")], ["claude-ghost"])  # owner ruling 2026-12-24
                self.assertEqual(frozen, dict(accounts=["claude-ghost"], unresolved=[]))
                self.assertEqual(account_pause.unresolved(jobs), {})
                self.assertEqual(gate("attempt-1", job_id="job-1", ceiling=CEILING)["accounts"], ["claude-ghost"])
                self.assertEqual(account_pause.held_attempts(jobs), [])
                self.assertFalse(account_pause.undelivered(jobs, "attempt-1"))
                seen.append(repair)
        self.assertEqual([one.get("cause") for one in account_pause._records(jobs, account_pause.WAIT_KIND)],
                         ["identity", "cleared", "identity", "cleared"])

    def test_a_reference_removed_between_the_gate_and_the_read_is_held_with_its_repair_and_continues(self):
        """Round 5 (A3, A4). The attempt was admitted delivering claude-ghost
        and its final gate passed; the reference is then removed from the
        registry, before the read that would deliver it. Round 4 let the
        reader's "names no source" refusal end the attempt's preparation for
        good. With a journalled selection it is that selection CHANGED: the
        delivery is held, the hold is journalled where it happens with the
        expected identity, nothing as the actual one, the proof, and the
        repair command proven to restore it; running that command lets the
        SAME attempt pass again and clears the diagnostic. Without a
        journalled selection the reader refuses as it always did."""
        import shlex
        from baton_v12.job_manager import JobStore, account_pause
        from tools import account_identities, user_credentials
        worker = self.pool_worker("impl-1", "claude-ghost")
        self.write_workers([worker])
        run = lambda command: self.account(*shlex.split(command)[2:])
        self.assertEqual(run(self.mapping()["impl-1"]["unresolved"][0]["fix"])[0], 0)
        # A second registered account, so removing one reference leaves a valid registry behind.
        self.assertEqual(self.account("add", "claude-other", "--instance", str(self.selector), "--request-id", "other-1")[0], 0)

        def forget(reference):
            document = json.loads(self.registry.read_text())
            document["sources"] = [one for one in document["sources"] if one["reference"] != reference]
            account_command._publish_private(self.registry, document)

        Path(instance.layout(self.destination)["job_store"]).parent.mkdir(parents=True, exist_ok=True)
        jobs = JobStore.open(instance.layout(self.destination)["job_store"], authority_uuid="0" * 32, incarnation="removed",
                             clock=lambda: "2026-09-02T00:00:00.000Z")
        self.addCleanup(jobs.close)
        account_pause.record_identities(jobs, self.mapping(), source="deployment")
        reader = user_credentials.UserCredentialSources(str(self.registry), max_bearer=4096, refresher=object())
        admit = account_identities.gate(jobs, worker["deployment"], worker_id="impl-1", role="recovery analysis", pooled=True)
        self.assertEqual(admit("attempt-1", job_id="job-1", ceiling=CEILING)["accounts"], ["claude-ghost"])
        provider = account_identities.delivery(reader, jobs, worker["deployment"], worker_id="impl-1", role="recovery analysis", pooled=True)
        bound = provider.for_attempt("attempt-1", ceiling=CEILING)  # THE FINAL GATE PASSES
        self.assertEqual(account_pause._records(jobs, account_pause.WAIT_KIND), [])
        forget("claude-ghost")                     # and the reference is removed after it
        repair = self.mapping()["impl-1"]["unresolved"][0]["fix"]
        self.assertEqual(shlex.split(repair)[:4], ["baton-v12-stack", "account", "add", "claude-ghost"])
        for resolve in (bound, bound.resolve_file):
            with self.assertRaises(account_pause.Held) as caught:
                resolve("operator-file", "claude-ghost")
        self.assertFalse(caught.exception.durable)  # a wait, never an ending
        self.assertIn("the credential source registry names no source for ", caught.exception.message)
        self.assertIn("; this hold is journalled and clears by itself when the mapping is restored", caught.exception.message)
        record, = account_pause._records(jobs, account_pause.WAIT_KIND)  # said once
        self.assertEqual((record["cause"], record["attempt_id"], record["job_id"], record["actual"], record["delivered"], record["proof"],
                          record["fix"], record["expected"]["accounts"], record["accounts"],
                          [one["reference"] for one in record["unresolved"]]),
                         ("identity", "attempt-1", "job-1", None, False, "refused at materialization, before any byte was delivered",
                          repair, ["claude-ghost"], [], ["claude-ghost"]))
        self.assertTrue(account_pause.undelivered(jobs, "attempt-1"))
        held, = account_pause.held_attempts(jobs)
        cause, = held["wait"]["causes"]
        self.assertEqual((held["attempt_id"], cause["kind"], cause["fix"], held["wait"]["fixes"]),
                         ("attempt-1", "account-changed", repair, [repair]))
        # 05U round 8 (P2): prose only in `detail`; the command is `fix` and the `restore` exit's own `command`.
        self.assertIn("nothing was delivered (refused at materialization, before any byte was delivered); repair it with the restore "
                      "command printed for this cause", cause["detail"])
        self.assertNotIn(repair, cause["detail"])
        self.assertEqual([(one["label"], one["command"]) for one in cause["exits"]][:1], [("restore", repair)])
        # WITHOUT A JOURNALLED SELECTION the reader's own refusal is unchanged.
        with self.assertRaises(user_credentials.SourceRefusal) as plain:
            reader.resolve_file("operator-file", "claude-ghost")
        self.assertNotIsInstance(plain.exception, user_credentials.SelectionChanged)
        # RUN AS PRINTED: the reference is registered again, and the next pass of the SAME attempt clears the wait.
        code, out, err = run(repair)
        self.assertEqual((code, err), (0, ""), out)
        self.assertNotIn("replayed request", out)
        provider.for_attempt("attempt-1", ceiling=CEILING)
        self.assertEqual([one.get("cause") for one in account_pause._records(jobs, account_pause.WAIT_KIND)], ["identity", "cleared"])
        self.assertEqual((account_pause.held_attempts(jobs), account_pause.undelivered(jobs, "attempt-1")), ([], False))
        # Job 06F: the reference is gone from a registry now on ANOTHER broker root, so `account add` would register
        # another source of the same name: it is not offered, the admitted source is said instead, and the two exits stand.
        document = json.loads(self.registry.read_text())
        source = os.path.realpath(self.root / "claude-ghost" / ".credentials.json")
        elsewhere = self.tmp / "elsewhere"
        moved = dict(document, broker_root=str(elsewhere), sources=[
            dict(one, path=one["path"].replace(str(self.root), str(elsewhere))) for one in document["sources"]
            if one["reference"] != "claude-ghost"])
        account_command._publish_private(self.registry, moved)
        with self.assertRaises(account_pause.Held) as caught:
            provider.for_attempt("attempt-1", ceiling=CEILING)
        wrong, = account_pause.held_attempts(jobs)[0]["wait"]["causes"]
        self.assertEqual((wrong["fix"], [one["label"] for one in wrong["exits"]], wrong["exits"][0]["command"]),
                         (None, ["restore", "cancel", "re-run"], None))
        self.assertIn("make worker impl-1 deliver broker account claude-ghost (admitted source " + source + ") again", wrong["detail"])
        account_command._publish_private(self.registry, document)
        provider.for_attempt("attempt-1", ceiling=CEILING)
        self.assertEqual(account_pause.held_attempts(jobs), [])
        self.assertEqual([one["attempt_id"] for one in account_pause._records(jobs, account_pause.ADMISSION_KIND)], ["attempt-1"])

    def test_no_command_is_offered_where_account_add_would_not_resolve_the_mapping(self):
        """The reviewer's case: the broker account is registered under ANOTHER
        reference, so `account add ACCOUNT` answers "already registered" and
        the worker's reference stays missing. No command is offered for it;
        the refusal says so and names what to do, and the claim is proven by
        running `account add`."""
        import shlex
        from tests.tools import test_cli_help as cli
        self.broker_account("claude-team", fixtures.claude_doc(T0 + 86400))
        self.assertEqual(self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "a-1")[0], 0)
        document = self.registered()
        document["sources"][0]["reference"] = "team-alias"
        self.registry.write_text(json.dumps(document))
        self.write_workers([self.pool_worker("impl-1", "claude-team")])
        entry, = self.mapping()["impl-1"]["unresolved"]
        self.assertIsNone(entry["fix"])
        self.assertIn("broker account claude-team is registered here under reference team-alias, so `account add claude-team` "
                      "answers already registered and changes nothing; no supported command adds a second reference: "
                      "remove the worker with `", entry["advice"])
        self.assertTrue(entry["advice"].endswith("and add it again on a registered account (reference team-alias)"))
        removal = shlex.split(entry["advice"][entry["advice"].index("remove the worker with `") + 24:].split("`")[0])
        self.assertEqual(removal[:6], ["baton-v12-stack", "pool", "remove-worker", "impl-1", "--instance", str(self.selector)])
        self.assertEqual(cli.invocation_problems(removal[1:], cli.installed_leaves()), [])
        # PROVEN: the command that is NOT offered really changes nothing, and now says under which reference.
        code, out, err = self.account("add", "claude-team", "--instance", str(self.selector), "--request-id", "a-2")
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("[claude-team] already registered in " + str(self.registry) + " under reference team-alias; nothing changed", out)
        self.assertEqual(self.registered(), document)
        self.assertEqual(self.mapping()["impl-1"]["unresolved"], [entry])
        # The other mappings `account add` cannot resolve, each said plainly with what to do instead.
        other = self.tmp / "other-registry.json"
        other.write_text("not a registry")
        analyst = dict(self.pool_worker("analyst-1", "claude-ghost", sources=str(self.tmp / "analyst-registry.json")))
        Path(instance.layout(self.destination)["deployment"]).write_text(json.dumps({
            "workers": [self.pool_worker("vaulted", "claude-vault", provider="vault"), self.pool_worker("labelled", "team label"),
                        self.pool_worker("nowhere", "claude-ghost", sources=None)],
            "analysis_worker": analyst,
            "result_judgment_workers": {"job-a": {"review": self.pool_worker("damaged", "claude-ghost", sources=str(other))}}}))
        found = self.mapping()
        self.assertEqual(sorted(found), ["analyst-1", "damaged", "labelled", "nowhere", "vaulted"])
        for worker_id, said in (
                ("vaulted", "`account add` registers only `operator-file` sources named claude-<label> or codex-<label>, and this "
                            "worker selects vault:claude-vault; no supported command registers that: remove the worker with `"),
                ("labelled", "this worker selects operator-file:team label; no supported command registers that: "),
                ("nowhere", "no `account` command resolves this (the worker names no credential registry): restore the registry, or "
                            "remove the worker with `"),
                # Beside the pool (a judge, the analyst): `pool remove-worker` does not apply, and that is said.
                ("damaged", "could not be read"),
                ("damaged", "worker damaged is not a pool worker, so correct its credential mapping in this instance's deployment "
                            "configuration and restart the stack"),
                ("analyst-1", "`account add` writes the one registry this instance's pool workers name, which is not the registry "
                              "this worker reads (" + str(self.tmp / "analyst-registry.json") + "); no supported command registers "
                              "claude-ghost there: worker analyst-1 is not a pool worker")):
            with self.subTest(worker=worker_id):
                one, = found[worker_id]["unresolved"]
                self.assertIsNone(one["fix"])
                self.assertIn(said, one["advice"])

    def test_an_inaccessible_job_store_path_is_never_read_as_an_absent_store(self):
        """The review's follow-up. ABSENT (nothing at the path) means nothing
        is journalled and nothing is paused. A path that cannot be examined,
        or that holds something other than a store file, may hide a store:
        a fresh request refuses, `list` says PAUSED unknown, and each says
        which of the two it is and what to do."""
        import shlex
        import uuid
        from tests.tools import test_cli_help as cli
        self.broker_account("claude-good", fixtures.claude_doc(T0 + 86400))
        place = Path(instance.layout(self.destination)["job_store"])
        self.assertFalse(os.path.lexists(place))
        self.assertIsNone(account_command._job_store(account_command.Context(str(self.selector)), write=False))
        self.assertEqual(self.account("add", "claude-good", "--instance", str(self.selector), "--request-id", "a-1")[0], 0)
        self.assertNotIn("PAUSED unknown", self.account("list", "--instance", str(self.selector))[1])
        parent, kept = place.parent, None
        if parent.exists():
            kept = parent.with_name(parent.name + ".kept")
            parent.rename(kept)

        def parent_is_a_file():
            parent.write_text("")
            return parent.unlink

        def a_directory():
            place.mkdir(parents=True)
            return lambda: (place.rmdir(), parent.rmdir())

        def a_link_to_nothing():
            parent.mkdir()
            place.symlink_to(parent / "nowhere")
            return lambda: (place.unlink(), parent.rmdir())

        for label, make, why in (("parent", parent_is_a_file, "NotADirectoryError: Not a directory"),
                                 ("directory", a_directory, "it is not a regular file"),
                                 ("link", a_link_to_nothing, "it is a link to nothing")):
            with self.subTest(path=label):
                undo = make()
                try:
                    inaccessible = ("this instance's Job store path " + str(place) + " is inaccessible (" + why + "); that is "
                                    "not an absent store, because one may exist there")
                    with self.assertRaises(account_command.StoreInaccessible) as caught:
                        account_command._job_store(account_command.Context(str(self.selector)), write=False)
                    self.assertEqual(str(caught.exception), inaccessible)
                    code, out, err = self.account("refresh", "claude-good", "--instance", str(self.selector), "--request-id", "x-1",
                                                  refresher=fixtures.FakeRefresher())
                    self.assertEqual((code, out), (2, ""), err)
                    self.assertIn("request 'x-1' cannot be shown unused: " + inaccessible + ", and it would keep the `account "
                                  "pause` and `account resume` requests. No `account` command changes file access: restore "
                                  "access to " + str(place) + ", then rerun `", err)
                    self.assertNotIn("exists but could not be read", err)
                    words = shlex.split(err[err.index("then rerun `") + len("then rerun `"):].split("`")[0])
                    self.assertEqual(words[:-1], ["baton-v12-stack", "account", "refresh", "claude-good", "--instance",
                                                  str(self.selector), "--request-id"])
                    uuid.UUID(words[-1])
                    self.assertEqual(cli.invocation_problems(words[1:], cli.installed_leaves()), [])
                    code, out, err = self.account("list", "--instance", str(self.selector))
                    self.assertIn("PAUSED unknown: " + inaccessible + ", so nothing can be said about pauses. No `account` "
                                  "command changes file access: restore access to " + str(place) + ", then rerun "
                                  "`baton-v12-stack account list --instance " + str(self.selector) + "`", out)
                finally:
                    undo()
        if kept is not None:
            kept.rename(parent)
        # Absent again: the same fresh request is served.
        code, out, err = self.account("refresh", "claude-good", "--instance", str(self.selector), "--request-id", "x-1",
                                      refresher=fixtures.FakeRefresher())
        self.assertEqual(code, 0, err)

    def test_check_without_registered_accounts_names_add(self):
        code, out, err = self.account("check", "--instance", str(self.selector))
        self.assertEqual(code, 2)
        self.assertIn("no account is registered with this instance", err)
        self.assertIn("baton-v12-stack account add 'claude-<label>' --instance " + str(self.selector), err)  # 080: a label template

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



class NextLogin(unittest.TestCase):
    """Owner ruling 2026-12-24: the one suggested name of another login of a subscription."""

    def test_the_first_free_numbered_name_within_the_57_character_label(self):
        root = tempfile.mkdtemp(prefix="next-login-")
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        self.assertEqual(account_command.next_login("claude-team", root), "claude-team-2")
        os.mkdir(os.path.join(root, "claude-team-2"))
        self.assertEqual(account_command.next_login("claude-team", root), "claude-team-3")
        self.assertEqual(account_command.next_login("claude-team-2", root), "claude-team-3")  # its own -N is replaced
        longest = "codex-" + "a" * 57
        named = account_command.next_login(longest, None)
        self.assertEqual((named, len(named) - len("codex-")), ("codex-" + "a" * 55 + "-2", 57))
        self.assertTrue(account_command.NAME.fullmatch(named))
        self.assertIsNone(account_command.next_login("not an account", root))


if __name__ == "__main__":
    unittest.main()
