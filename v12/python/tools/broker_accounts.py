"""Job 03D: operate the credential broker's account sources (status, refresh, login).

Safe to rerun at any time. Accounts are the subdirectories of the broker root
named `claude-*` or `codex-*`; the prefix names the provider. The root defaults
to ~/.config/baton/broker and is overridden by BATON_BROKER_ROOT or --root, so
several instances on different roots never share anything.

  status   timing only: age, expiry (Claude) or last refresh (Codex), whether
           the broker's in-flight marker is present and whether modes are
           private. Launches no CLI and refreshes nothing.
  refresh  refreshes ONLY accounts whose access token would not outlive the
           broker's delivery threshold, through `credential_broker.access_only`
           itself: the same lock, in-flight marker and atomic 0600 write-back.
           Fresh accounts are not opened for writing.
  check    the root's broker contract and the custody guard (Job 049): any
           second copy of an account's login in the known instance locations
           is named with its path and the command that removes it.
  login    runs the provider's interactive login ONLY for accounts that need
           it (source missing, in-flight marker present, or a recorded
           invalid_grant refusal), or for one `--force` account. The marker is
           cleared only after a successful new login.

No output names a token value. See docs/BROKER-ACCOUNTS.md.
"""

import argparse
import fcntl
import os
from pathlib import Path
import stat
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import broker_custody, credential_broker  # noqa: E402
from tools.provider_checks import render_token, token_times  # noqa: E402
from tools.user_credentials import MIN_WORKER_VALIDITY_SECONDS  # noqa: E402

ROOT_ENV = "BATON_BROKER_ROOT"
DEFAULT_ROOT = "~/.config/baton/broker"
# The broker refreshes on delivery when less than this remains; refresh here uses the same bound.
THRESHOLD_SECONDS = MIN_WORKER_VALIDITY_SECONDS + credential_broker.MIN_REFRESH_MARGIN_SECONDS

# Verified from the installed CLIs (03B rollout notes); overridable by flags.
PROVIDERS = {
    "claude": {"file": ".credentials.json", "format": credential_broker.CLAUDE_FORMAT,
               "endpoint": "https://platform.claude.com/v1/oauth/token",
               "client_id": "9d1c250a-e61b-44d9-88ed-5944d1962f5e",
               "env": "CLAUDE_CONFIG_DIR", "login": ("claude", "auth", "login")},
    "codex": {"file": "auth.json", "format": credential_broker.CODEX_FORMAT,
              "endpoint": "https://auth.openai.com/oauth/token",
              "client_id": "app_EMoamEEZ73f0CkXaXp7hrann",
              "env": "CODEX_HOME", "login": ("codex", "login", "--device-auth")},
}


class Account:
    def __init__(self, directory):
        self.dir = directory
        self.name = directory.name
        self.provider = self.name.split("-", 1)[0]
        self.spec = PROVIDERS[self.provider]
        self.source = str(directory / self.spec["file"])
        self.marker = self.source + ".broker-inflight"
        # Our own record of a definite invalid_grant refusal (the broker clears its marker on any 4xx).
        self.relogin = self.source + ".broker-relogin"

    def login_reason(self):
        if not os.path.lexists(self.source):
            return "source missing"
        if os.path.lexists(self.marker) and self._marker_survives_lock():
            return "in-flight marker present (RELOGIN)"
        if os.path.lexists(self.relogin):
            return "refresh refused with invalid_grant"
        return None

    def _marker_survives_lock(self):
        """A marker seen without the broker lock may belong to a refresh still in progress
        (another instance holds the lock). Wait for that lock, then look again: only a
        marker that outlives its holder means the grant may have been spent (RELOGIN)."""
        try:
            lock = os.open(self.source + ".broker-lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        except OSError:
            return True
        try:
            fcntl.flock(lock, fcntl.LOCK_SH)
            return os.path.lexists(self.marker)
        finally:
            os.close(lock)

    def modes_ok(self):
        try:
            directory = os.lstat(self.dir)
            source = os.lstat(self.source)
        except OSError:
            return False
        return (stat.S_ISDIR(directory.st_mode) and stat.S_IMODE(directory.st_mode) == 0o700
                and stat.S_ISREG(source.st_mode) and stat.S_IMODE(source.st_mode) == 0o600
                and source.st_uid == os.geteuid())

    def remaining(self, now):
        """Seconds the access token stays deliverable, per the broker's own shape; None if unreadable."""
        try:
            document = credential_broker._parse(credential_broker._read_locked_source(self.source))
            return credential_broker._SHAPES[self.spec["format"]].remaining(document, now)
        except credential_broker.BrokerRefusal:
            return None


def root_of(args):
    return Path(args.root or os.environ.get(ROOT_ENV) or DEFAULT_ROOT).expanduser()


def accounts_at(root, names):
    found = sorted((Account(entry) for entry in root.iterdir() if entry.is_dir() and not entry.is_symlink()
                    and entry.name.split("-", 1)[0] in PROVIDERS and "-" in entry.name), key=lambda one: one.name)
    if names:
        known = {one.name for one in found}
        unknown = [name for name in names if name not in known]
        if unknown:
            raise LookupError("unknown account(s): " + ", ".join(unknown))
        found = [one for one in found if one.name in names]
    return found


def yes(flag):
    return "yes" if flag else "no"


def cmd_status(accounts, args, now):
    for account in accounts:
        lines = render_token(None, token_times(account.provider, account.dir), now) if os.path.lexists(account.source) else []
        timing = lines[0].removeprefix("Token: ") if lines else "credential unavailable"
        print(f"[{account.name}] {timing}; marker {yes(os.path.lexists(account.marker))}; "
              f"modes ok {yes(account.modes_ok())}" + (f"; needs login: {account.login_reason()}" if account.login_reason() else ""))
    return 0


def recording_opener(account):
    def opener(request, timeout):
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as failure:
            if 400 <= failure.code <= 499 and b"invalid_grant" in (failure.read(65536) or b""):
                record_relogin(account)
            raise
    return opener


def record_relogin(account):
    handle = os.open(account.relogin, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.write(handle, b"invalid_grant: re-login with `baton-v12-stack account login <account> --instance <instance.json>`\n")
        os.fsync(handle)
    finally:
        os.close(handle)
    credential_broker._fsync_directory(str(account.dir))


def cmd_refresh(accounts, args, now, refresher=None, opener=None, clock=None):
    failed = changed = 0
    for account in accounts:
        reason = account.login_reason()
        if reason:
            print(f"[{account.name}] skipped: needs login ({reason})")
            failed += 1
            continue
        remaining = account.remaining(now)
        if remaining is None:
            print(f"[{account.name}] skipped: source unreadable or not private (see status)")
            failed += 1
            continue
        if remaining >= THRESHOLD_SECONDS:
            print(f"[{account.name}] fresh: unchanged")
            continue
        chosen = refresher or credential_broker.HttpRefresher(opener=opener or recording_opener(account))
        endpoint = getattr(args, f"{account.provider}_endpoint") or account.spec["endpoint"]
        client = getattr(args, f"{account.provider}_client_id") or account.spec["client_id"]
        try:
            # The broker's own path: lock, re-read, marker, atomic write-back. It re-checks under
            # the lock, so a concurrent instance that refreshed first leaves nothing to do.
            credential_broker.access_only(account.source, format=account.spec["format"],
                                          min_validity_seconds=MIN_WORKER_VALIDITY_SECONDS, refresher=chosen,
                                          token_endpoint=endpoint, client_id=client, clock=clock,
                                          root=str(account.dir.parent))
        except credential_broker.BrokerRefusal as refusal:
            print(f"[{account.name}] refresh failed: {refusal}")
            failed += 1
            continue
        changed += 1
        print(f"[{account.name}] refreshed")
    print(f"{len(accounts)} accounts, {changed} refreshed, {failed} need attention" + ("" if changed or failed else "; nothing changed"))
    return 1 if failed else 0


def old_refresh_token(account, shape):
    try:
        return shape.refresh_token(credential_broker._parse(credential_broker._read_locked_source(account.source)))
    except credential_broker.BrokerRefusal:
        return None


def login_one(account):
    """Log in into an EMPTY private staging directory, validate, then install under the broker lock.

    The CLI never sees the old source (whose refresh token may be spent), and a
    login that leaves nothing new behind changes nothing: markers stay.
    """
    os.makedirs(account.dir, mode=0o700, exist_ok=True)
    os.chmod(account.dir, 0o700)
    shape = credential_broker._SHAPES[account.spec["format"]]
    # Same filesystem as the source; mkdtemp is 0700 and its name is not an account name.
    staging = tempfile.mkdtemp(prefix=".login-" + account.name + "-", dir=account.dir.parent)
    try:
        environment = dict(os.environ, **{account.spec["env"]: staging})
        try:
            code = subprocess.call(list(account.spec["login"]), env=environment)
        except OSError as failure:
            print(f"[{account.name}] login could not start ({type(failure).__name__}); markers kept")
            return False
        staged = os.path.join(staging, account.spec["file"])
        if code != 0 or not os.path.isfile(staged) or os.path.islink(staged):
            print(f"[{account.name}] login produced no new login (exit {code}); markers kept")
            return False
        os.chmod(staged, 0o600)
        try:
            document = credential_broker._parse(credential_broker._read_locked_source(staged))
            shape.derivative(document)  # the broker's shape check: access and refresh present
            new_token = shape.refresh_token(document)
        except credential_broker.BrokerRefusal:
            print(f"[{account.name}] the new login is not a usable broker source; markers kept")
            return False
        lock = os.open(account.source + ".broker-lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if new_token == old_refresh_token(account, shape):
                print(f"[{account.name}] the login carries the old refresh token; markers kept")
                return False
            try:
                credential_broker.stamp_contract(str(account.dir.parent))
            except (credential_broker.BrokerRefusal, OSError) as refusal:
                print(f"[{account.name}] the broker root contract could not be recorded ({refusal or type(refusal).__name__}); markers kept")
                return False
            credential_broker._write_source(account.source, document)  # atomic, 0600, fsynced
            for leftover in (account.marker, account.relogin):
                if os.path.lexists(leftover):
                    os.unlink(leftover)
            credential_broker._fsync_directory(str(account.dir))
        finally:
            os.close(lock)
        print(f"[{account.name}] logged in; source installed 0600; markers cleared")
        return True
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def cmd_login(accounts, args, now):
    if args.force and args.force not in {one.name for one in accounts}:
        print(f"unknown account: {args.force}", file=sys.stderr)
        return 2
    failed = done = 0
    for account in accounts:
        reason = "forced" if account.name == args.force else account.login_reason()
        if not reason:
            print(f"[{account.name}] healthy: no login needed")
            continue
        print(f"[{account.name}] login ({reason}): {account.spec['env']}=<staging> {' '.join(account.spec['login'])}", flush=True)
        if login_one(account):
            done += 1
        else:
            failed += 1
    print(f"{len(accounts)} accounts, {done} logged in, {failed} failed" + ("" if done or failed else "; nothing changed"))
    return 1 if failed else 0


def contract_line(root):
    """The root's contract, or the refusal (with its fix) when this release must not touch it."""
    try:
        version, compatible = credential_broker.check_contract(str(root))
    except credential_broker.ContractRefusal as refusal:
        return False, f"broker contract: REFUSED at {root}: {refusal}"
    return True, (f"broker contract: root {version} (compatible with {compatible}); "
                  f"this release {credential_broker.BROKER_CONTRACT_VERSION}")


def custody_lines(root):
    return [f"CUSTODY {fault}" for fault in broker_custody.custody_faults(root)]


def main(argv=None, *, refresher=None, opener=None, clock=None):
    parser = argparse.ArgumentParser(prog="broker-accounts", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", help=f"broker root (default ${ROOT_ENV} or {DEFAULT_ROOT})")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status").add_argument("accounts", nargs="*")
    sub.add_parser("check").add_argument("accounts", nargs="*")
    refresh = sub.add_parser("refresh")
    refresh.add_argument("accounts", nargs="*")
    for provider in PROVIDERS:
        refresh.add_argument(f"--{provider}-endpoint")
        refresh.add_argument(f"--{provider}-client-id")
    login = sub.add_parser("login")
    login.add_argument("accounts", nargs="*")
    login.add_argument("--force", metavar="ACCOUNT", help="re-log this one account even if healthy")
    args = parser.parse_args(argv)
    root = root_of(args)
    try:
        accounts = accounts_at(root, args.accounts)
    except LookupError as failure:
        print(str(failure), file=sys.stderr)
        return 2
    except OSError:
        print(f"broker root unavailable: {root}", file=sys.stderr)
        return 2
    print(f"broker root: {root} ({len(accounts)} accounts)", flush=True)
    # Job 049: a root written by a newer, incompatible contract is never touched.
    usable, line = contract_line(root)
    print(line, flush=True)
    if not usable:
        return 2
    # Job 049: one refresh-capable login per account. A second copy is a second
    # refresher, so refresh and login refuse while one exists.
    faults = custody_lines(root)
    for fault in faults:
        print(fault, flush=True)
    if args.command == "check":
        print(f"{len(faults)} second copies found" + ("" if faults else "; nothing to do"))
        return 1 if faults else 0
    if faults and args.command in ("refresh", "login"):
        print(f"{args.command} refused: remove every second copy above first (each line names its fix)", file=sys.stderr)
        return 1
    now = (clock or time.time)()
    if args.command == "status":
        return cmd_status(accounts, args, now) or (1 if faults else 0)
    if args.command == "refresh":
        return cmd_refresh(accounts, args, now, refresher, opener, clock)
    return cmd_login(accounts, args, now)


if __name__ == "__main__":
    raise SystemExit(main())
