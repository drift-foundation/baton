"""Job 03D: operate the credential broker's account sources (status, refresh, login).

Safe to rerun at any time. Accounts are the subdirectories of the broker root
named `claude-*` or `codex-*`; the prefix names the provider. The root defaults
to ~/.config/baton/broker and is overridden by BATON_BROKER_ROOT or --root, so
several instances on different roots never share anything.

  status   the long-term saved login only (present, or why a login is
           required; never the short-lived access token, which the broker
           refreshes at delivery), whether the broker's in-flight marker is
           present and whether modes are private. Launches no CLI and
           refreshes nothing.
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
import json
import os
from pathlib import Path
import re
import shlex
import stat
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# 0AO: `baton_v12.command_line` (stdlib-only) renders the printed option; from a checkout it lives under src/.
sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

from tools import broker_custody, credential_broker  # noqa: E402
from tools.user_credentials import (MIN_WORKER_VALIDITY_SECONDS, RunCeiling, delivery_validity_seconds,  # noqa: E402
                                    required_validity_seconds)

ROOT_ENV = "BATON_BROKER_ROOT"
DEFAULT_ROOT = "~/.config/baton/broker"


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


# 06Q: the long-term login decision's two non-present answers.
REQUIRED = "required"
UNREADABLE = "unreadable"
# 06Q round 4: the check names one provider and the account directory's prefix another.
MISMATCH = "mismatch"


def _present(path):
    """06Q: whether `path` exists; an inspection failure other than absence raises."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


class Account:
    def __init__(self, directory, provider=None):
        self.dir = Path(directory)
        self.name = self.dir.name
        prefix = self.name.split("-", 1)[0] if "-" in self.name else None
        self.provider = provider or prefix
        # A `claude-x` directory checked as codex (or the reverse) is never decided or fixed:
        # its other provider's file is not this account's login (06Q round 4).
        self.mismatch = prefix if prefix in PROVIDERS and prefix != self.provider else None
        self.spec = PROVIDERS[self.provider]
        self.source = str(self.dir / self.spec["file"])
        self.marker = self.source + ".broker-inflight"
        # Our own record of a definite invalid_grant refusal (the broker clears its marker on any 4xx).
        self.relogin = self.source + ".broker-relogin"

    def login_state(self, broker=True, *, locked=False):
        """06Q: THE long-term login decision every surface asks: (None, None) when a login is
        saved; (REQUIRED, why) only when a lapse is established; (UNREADABLE, cause) when the
        login cannot be inspected or parsed -- a directory that cannot be searched, a file or
        lock that cannot be opened -- which is never taken for a lapse, and which no in-flight
        marker or relogin record bypasses: the source is read first. `self.failure` keeps
        what made it UNREADABLE, for `login_fix`. `locked`: the caller holds the broker lock
        exclusively (`login_one`), so a marker present now has outlived every holder.
        (MISMATCH, why): the check named another provider than the directory's prefix.

        The short-lived access token is refreshed at delivery and never consulted. Whether a
        saved refresh token is still accepted is known only to the provider, so it is not
        guessed; a surviving in-flight marker and a recorded invalid_grant are known.
        A Codex API key alone is a login for an interactive home only: the broker refreshes
        ChatGPT tokens and refuses a source without them (`credential_broker._Codex.tokens`)."""
        self.failure = None
        if self.mismatch:
            return MISMATCH, ("checked as " + self.provider + " but " + self.name + " is a " + self.mismatch
                              + " account; its " + self.spec["file"] + " is not this account's login")
        try:
            if not _present(self.source):
                return REQUIRED, "no saved login"
            with open(self.source, encoding="utf-8") as handle:
                data = json.load(handle)
            if _present(self.marker) and (locked or self._marker_survives_lock()):
                return REQUIRED, "in-flight marker present (RELOGIN)"
            if _present(self.relogin):
                return REQUIRED, "refresh refused with invalid_grant"
        except OSError as failure:
            self.failure = failure
            return UNREADABLE, "cannot inspect " + (failure.filename or self.source) + ": " + (failure.strerror or type(failure).__name__)
        except ValueError as failure:
            self.failure = failure
            return UNREADABLE, "not valid JSON"
        if not isinstance(data, dict):
            self.failure = ValueError("not a JSON object")
            return UNREADABLE, "not a JSON object"
        holder = data.get("claudeAiOauth" if self.provider == "claude" else "tokens")
        token = holder.get("refreshToken" if self.provider == "claude" else "refresh_token") if isinstance(holder, dict) else None
        if isinstance(token, str) and token:
            return None, None
        if self.provider == "codex" and isinstance(data.get("OPENAI_API_KEY"), str) and data["OPENAI_API_KEY"]:
            return (REQUIRED, "API key only; the broker needs a ChatGPT login with a refresh token") if broker else (None, None)
        return REQUIRED, "no refresh token"

    def login_reason(self):
        """Why a login is required, only when a lapse is established (see `login_state`)."""
        state, why = self.login_state()
        return why if state == REQUIRED else None

    def login_fix(self, state, *, selector=None, broker=True):
        """06Q: THE fix for `state`, labelled: "fix: `...`", "inspect: `...`" or "no fix command: why".

        NO PRINTED FIX EVER REPLACES A HEALTHY LOGIN. A login that could not be inspected
        is fixed by its modes (or inspected), never by a login; only content that was read
        and cannot be parsed is replaced, by an explicit `--force` naming exactly this one
        account in exactly this account's root (the root this decision was made on). A
        broker account is logged in through the broker's staged login, never the bare
        provider CLI in the source: `account login --instance I --broker-root R` (refused
        unless I's root is R), otherwise this module with `--root R`. An interactive home
        gets the provider's own login with this home's config."""
        import shlex
        if state == MISMATCH or self.mismatch:
            return ("no fix command: name provider " + self.mismatch + " for " + os.path.abspath(self.dir)
                    + " in the check's configuration, then check again")
        failure = getattr(self, "failure", None)
        if state == UNREADABLE and isinstance(failure, PermissionError):
            if (failure.filename or "").endswith(".broker-lock"):
                files = [failure.filename]
            else:
                files = [self.source]
            return ("fix: `chmod 700 " + shlex.quote(os.path.abspath(self.dir)) + " && chmod 600 "
                    + " ".join(shlex.quote(os.path.abspath(one)) for one in files) + "`")
        if state == UNREADABLE and isinstance(failure, OSError):
            return "inspect: `ls -la " + shlex.quote(os.path.abspath(self.dir)) + "`"
        force = state == UNREADABLE
        if not broker:
            return "fix: `" + self.spec["env"] + "=" + shlex.quote(os.path.abspath(self.dir)) + " " + shlex.join(self.spec["login"]) + "`"
        root = os.path.abspath(self.dir.parent)
        if selector is not None:
            from tools import command_errors
            return "fix: `" + shlex.join(command_errors.installed_argv(
                ["account", "login", self.name, "--instance", str(selector), "--broker-root", root, *(["--force"] if force else [])])) + "`"
        name, rename = self.name, ""
        if name.split("-", 1)[0] not in PROVIDERS or "-" not in name:
            # `login` finds accounts by their provider prefix only; never rename onto an existing one.
            name = self.provider + "-" + name
            target = os.path.join(root, name)
            if os.path.lexists(target):
                return ("no fix command: renaming " + os.path.abspath(self.dir) + " to " + target + " would land on "
                        "the existing account " + name + "; rename it to an unused " + self.provider + "-<label> "
                        "under " + root + " yourself, then check again")
            rename = ("test ! -e " + shlex.quote(target) + " && test ! -L " + shlex.quote(target) + " && mv -T "
                      + shlex.quote(os.path.abspath(self.dir)) + " " + shlex.quote(target) + " && ")
        return "fix: `" + rename + shlex.join([sys.executable, os.path.abspath(__file__), "--root", root, "login", name,
                                               *(["--force", name] if force else [])]) + "`"

    def login_words(self, *, selector=None, broker=True):
        """06Q: (state, the one status text every surface prints for this account's long-term login)."""
        state, why = self.login_state(broker)
        if state is None:
            return None, "saved login present"
        head = ("LOGIN REQUIRED (" + why + ")" if state == REQUIRED else "PROVIDER MISMATCH (" + why + ")"
                if state == MISMATCH else "cannot read saved login: " + why)
        return state, head + "; " + self.login_fix(state, selector=selector, broker=broker)

    def _marker_survives_lock(self):
        """A marker seen without the broker lock may belong to a refresh still in progress
        (another instance holds the lock). Wait for that lock, then look again: only a
        marker that outlives its holder means the grant may have been spent (RELOGIN).
        A lock that cannot be opened proves nothing: its OSError reaches the caller (06Q)."""
        lock = os.open(self.source + ".broker-lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_SH)
            return _present(self.marker)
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


def default_root():
    """Baton's own default broker root, spelled from the home directory (never by expanding a typed `~`)."""
    return Path.home() / ".config" / "baton" / "broker"


def root_of(args):
    """06I (owner): `~` is the shell's job and Baton never expands it. A typed --root or BATON_BROKER_ROOT is
    taken as typed -- a quoted `~` is a directory called `~` -- and resolved once, here, to its real path from the
    directory the command was run in. Only Baton's own default is spelled from the home directory."""
    typed = args.root or os.environ.get(ROOT_ENV)
    if not typed:
        return default_root()
    return Path(os.path.realpath(typed))


def tilde_note(path):
    """06I: what a refusal adds when a typed path holds a `~` the shell did not expand ("" otherwise)."""
    if "~" not in Path(path).parts:
        return ""
    return "; a quoted ~ is taken literally (Baton never expands it) -- type it unquoted so your shell expands it, or give the full path"


ACCOUNT_NAME = re.compile(r"(claude|codex)-[A-Za-z0-9._-]+\Z")


def created(root, names, *, login=True):
    """06I: the steps, as argument lists, that make `names` exist under broker root `root` before a retry runs: the
    root itself (`mkdir -p -m 700`) when absent, each missing account directory (`mkdir -m 700`), and -- with `login`
    -- that account's login by this tool. Nothing for what already exists."""
    steps = [] if Path(root).is_dir() else [["mkdir", "-p", "-m", "700", str(root)]]
    missing = [name for name in names if not (Path(root) / name).is_dir()]
    steps += [["mkdir", "-m", "700", str(Path(root) / name)] for name in missing]
    if missing and login:
        steps.append(["python3", str(Path(__file__).resolve()), "--root", str(root), "login", *missing])
    return steps


def request_words(args, turn=None):
    """The request that was run -- its verb, accounts and options -- as words, `--provider-turn-seconds` as `turn`
    when given (Job 0A9), for a printed retry."""
    request = [args.command, *args.accounts]
    for provider in PROVIDERS:
        for option in ("endpoint", "client_id"):
            value = getattr(args, provider + "_" + option, None)
            request += ["--" + provider + "-" + option.replace("_", "-"), value] if value else []
    turn = turn if turn is not None else getattr(args, "provider_turn_seconds", None)
    return request + (["--provider-turn-seconds", str(turn)] if turn is not None else [])


def root_fix(root, args):
    """A broker root that cannot be read. 06I: the retry printed is the request that was run -- its verb, accounts
    and options -- against Baton's default root by full path, built only from valid inputs and RUNNABLE AS PRINTED:
    what it needs and is missing is created first, in the same line (the default root `mkdir -m 700`; a named account
    not under it, `mkdir -m 700` and logged in before any other verb; a `login` is split into the pieces that each run,
    see below). A name that is no account name, or a default root that exists and still cannot be read, has no retry."""
    words = ["broker root unavailable: " + str(root), tilde_note(root)]
    default = default_root()
    if default == Path(root) and os.path.lexists(default):
        # Baton's default root exists and still cannot be read: nothing to create, so no retry is printed.
        return "".join(words + ["; no retry: Baton's default root exists but cannot be read -- fix its permissions, "
                                "or name an existing broker root by its full path with --root"])
    named = list(dict.fromkeys([*args.accounts, *([args.force] if getattr(args, "force", None) else [])]))
    invalid = [name for name in named if not ACCOUNT_NAME.match(name) or name in (".", "..")]
    if invalid:
        return "".join(words + ["; no retry: " + ", ".join(invalid) + " is no account name (claude-<label> or codex-<label>)"])
    tool = ["python3", str(Path(__file__).resolve()), "--root", str(default)]
    request = request_words(args)
    force = getattr(args, "force", None)
    if args.command != "login":
        steps = created(default, named, login=True)
        steps.append([*tool, *request])
    else:
        # 06I review r3 (A3): a `login` retry is the login it asked for, in pieces that each run: every named account
        # missing from the root is created and logged in (a new account has no login to force); a named account already
        # there is logged in as asked; a forced one already there is forced on its own (`login --force X` acts on X
        # only, so `login A --force B` could never run as one request).
        missing = [name for name in named if not (default / name).is_dir()]
        steps = created(default, named, login=True)
        rest = [name for name in args.accounts if name not in missing and name != force]
        if rest or not (args.accounts or force):
            steps.append([*tool, "login", *rest])
        if force and force not in missing:
            steps.append([*tool, "login", force, "--force", force])
    return "".join(words + ["; fix (Baton's default root): " + " && ".join(shlex.join(step) for step in steps)])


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
        print(f"[{account.name}] {account.login_words()[1]}"
              + f"; marker {yes(os.path.lexists(account.marker))}; modes ok {yes(account.modes_ok())}")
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


def cmd_refresh(accounts, args, now, refresher=None, opener=None, clock=None, *, ceiling):
    """`ceiling` (Job 0A9, required): the provider-turn ceiling (`RunCeiling`) each token is refreshed to outlive."""
    failed = changed = 0
    print(f"refreshing for a {ceiling.seconds()}-second provider turn ({ceiling.said})")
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
        if remaining >= required_validity_seconds(ceiling):
            print(f"[{account.name}] fresh: unchanged")
            continue
        chosen = refresher or credential_broker.HttpRefresher(opener=opener or recording_opener(account))
        endpoint = getattr(args, f"{account.provider}_endpoint") or account.spec["endpoint"]
        client = getattr(args, f"{account.provider}_client_id") or account.spec["client_id"]
        try:
            # The broker's own path: lock, re-read, marker, atomic write-back. It re-checks under
            # the lock, so a concurrent instance that refreshed first leaves nothing to do.
            credential_broker.access_only(account.source, format=account.spec["format"],
                                          min_validity_seconds=delivery_validity_seconds(ceiling), refresher=chosen,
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


def login_one(account, *, force=False):
    """Log in into an EMPTY private staging directory, validate, then install under the broker lock.

    The CLI never sees the old source (whose refresh token may be spent), and a
    login that leaves nothing new behind changes nothing: markers stay.

    06Q round 4: THIS is the one place a login is replaced, so the rule that no fix replaces
    a healthy login is enforced HERE, under the broker lock, immediately before writing:
    eligibility is decided again from scratch. Without `force` (an explicit `--force` of
    exactly this account) the source is replaced only when that decision is REQUIRED; a
    login that became healthy meanwhile (a concurrent login) is kept, and a source that
    cannot be read is never replaced. Even forced, a source that cannot be inspected or
    whose provider disagrees with the account is refused.
    """
    if account.mismatch:
        print(f"[{account.name}] not logged in: {account.login_words()[1]}")
        return False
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
            state, why = account.login_state(locked=True)
            if (state != REQUIRED and not force) or isinstance(account.failure, OSError) or state == MISMATCH:
                said = "it now holds a healthy login, which was kept" if state is None else "its login is not replaced: " + why
                print(f"[{account.name}] not installed: {said}; markers kept")
                return False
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
    if args.force:
        # 06Q: a forced login replaces exactly the one account it names, never any other.
        accounts = [one for one in accounts if one.name == args.force]
    failed = done = 0
    for account in accounts:
        state, why = (None, None) if account.name == args.force else account.login_state()
        if account.name == args.force:
            reason = "forced"
        elif state not in (None, REQUIRED):
            # 06Q: a login that cannot be read, or another provider's, is never replaced unasked.
            print(f"[{account.name}] {account.login_words(selector=getattr(args, 'selector', None))[1]}")
            failed += 1
            continue
        elif state is None:
            print(f"[{account.name}] healthy: no login needed")
            continue
        else:
            reason = why
        print(f"[{account.name}] login ({reason}): {account.spec['env']}=<staging> {' '.join(account.spec['login'])}", flush=True)
        if login_one(account, force=account.name == args.force):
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
    parser = argparse.ArgumentParser(prog="broker-accounts", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("--root", help=f"broker root (default ${ROOT_ENV} or {DEFAULT_ROOT})")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", allow_abbrev=False).add_argument("accounts", nargs="*")
    sub.add_parser("check", allow_abbrev=False).add_argument("accounts", nargs="*")
    refresh = sub.add_parser("refresh", allow_abbrev=False)
    refresh.add_argument("accounts", nargs="*")
    for provider in PROVIDERS:
        refresh.add_argument(f"--{provider}-endpoint")
        refresh.add_argument(f"--{provider}-client-id")
    # Job 0A9: this standalone, stdlib-only tool delivers nothing (each delivery re-checks against its own Run's
    # ceiling); an unstated ceiling refreshes to the delivery floor and says so.
    refresh.add_argument("--provider-turn-seconds", type=int, default=None,
                         help="the provider-turn ceiling each token must outlive (default: the delivery floor, "
                              f"{MIN_WORKER_VALIDITY_SECONDS})")
    login = sub.add_parser("login", allow_abbrev=False)
    login.add_argument("accounts", nargs="*")
    login.add_argument("--force", metavar="ACCOUNT", help="re-log this one account even if healthy")
    args = parser.parse_args(argv)
    root = root_of(args)
    if getattr(args, "provider_turn_seconds", None) is not None and args.provider_turn_seconds <= 0:
        # Job 0A9 (round 5): a ceiling is a positive number of seconds; the retry states the floor.
        # 0AO: the option is rendered by the one operand renderer, the retry from its argv.
        from baton_v12 import command_line
        print("refresh refused: " + command_line.operand("--provider-turn-seconds", args.provider_turn_seconds)
              + " is no provider-turn ceiling (a positive number of seconds); nothing was refreshed; fix: `" + shlex.join(
                  [sys.executable, os.path.abspath(__file__), "--root", str(root),
                   *request_words(args, MIN_WORKER_VALIDITY_SECONDS)]) + "`", file=sys.stderr)
        return 2
    try:
        accounts = accounts_at(root, args.accounts)
    except LookupError as failure:
        print(str(failure), file=sys.stderr)
        return 2
    except OSError:
        print(root_fix(root, args), file=sys.stderr)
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
        return cmd_refresh(accounts, args, now, refresher, opener, clock,
                           ceiling=RunCeiling.fixed(MIN_WORKER_VALIDITY_SECONDS) if args.provider_turn_seconds is None
                           else RunCeiling.fixed(args.provider_turn_seconds))
    return cmd_login(accounts, args, now)


if __name__ == "__main__":
    raise SystemExit(main())
