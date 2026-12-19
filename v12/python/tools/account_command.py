"""04S S2 (owner approval 2026-12-15): the installed `account` noun.

A team holding only a release bundle logs provider accounts into the shared
credential broker, registers them with its instance and checks them, with
installed commands only. Nothing here is a second owner of anything:

  login           `broker_accounts.login_one` (empty private staging, the broker's
                  shape check, install under the broker lock);
  refresh         `broker_accounts.cmd_refresh` -> `credential_broker.access_only`;
  saved login     `broker_accounts.Account.login_state` / `login_words` (long-term login only, never a value);
  custody         `broker_custody.custody_faults`;
  contract        `credential_broker.check_contract`;
  the registry    validated by `user_credentials.held_registry` and read through
                  `user_credentials._proved_read`; `add` and `remove` are its ONE
                  writer (DESIGN SEC-6): the amended document is proved whole,
                  then published atomically 0600.

No output, receipt or refusal carries credential contents: paths, modes,
account names and the public endpoint identities only.

`--request-id` (035): `add`, `remove` and `refresh` keep a receipt under
`<destination>/config/account-requests/`, holding the selection, exit code and
printed lines of a request that succeeded (exit 0). The same id with the same
arguments prints that original result and changes nothing; the same id with
different arguments refuses. A refused or unsuccessful request keeps no
receipt, so its id may be retried once the named fix is made. The interactive
`login` takes none (owner 2026-12-15).

Job 05U (owner 2026-12-16): `pause` and `resume` stop and restore this ONE
instance's use of an account for new attempts. They are instance scheduling
state in the instance's Job store journal (`job_manager.account_pause`), which
is their receipt: the same id with the same arguments prints the original
result, the same id with other arguments refuses. They never open the broker
root, the registry's lock or any credential, and are safe while the stack
serves.
"""
import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace

from tools import command_errors

PROG = "baton-v12-stack account"
REGISTRY = "credential-sources.json"
RECEIPTS = "account-requests"
RECEIPT_SCHEMA = "baton.v12.account-request/1"
NAME = re.compile(r"(?:claude|codex)-[A-Za-z0-9_.-]{1,57}", re.ASCII)
VERBS = {
    "list": "Every account in the instance's broker root: timing, needs-login and whether it is registered here.",
    "check": "Read-only: broker contract, custody guard and timing of this instance's registered accounts.",
    "add": "Register an account with this instance, logging it in first only when the broker needs it.",
    "login": "Interactive provider login of one account that needs it (or --force); no --request-id.",
    "refresh": "Refresh this instance's accounts whose access token would not outlive the delivery threshold.",
    "remove": "Drop an account from this instance's registry; the broker root is untouched.",
    "pause": "Stop this instance admitting new attempts on the account's workers; running attempts finish.",
    "resume": "End this instance's pause of the account; its workers take new attempts again.",
}
PAUSE_VERBS = ("pause", "resume")


class AccountRefusal(command_errors.CommandRefusal):
    """An expected `account` precondition; the message names its fix."""


def _line(*words):
    return "`" + command_errors.installed_line(list(words)) + "`"


def _fresh():
    return "<new-uuid>"


# -- the instance, its registry and its broker root ---------------------------


class Selected:
    """05U: the instance alone. `pause` and `resume` start from this, so a
    damaged registry cannot stop a resume or a replay; only a FRESH pause loads
    the registry (through `Context`)."""

    def __init__(self, selector_path):
        from tools import instance

        self.selector = os.path.realpath(selector_path)                # 06I: a typed path, by its real path
        held = instance.read(self.selector)
        self.destination = Path(held["destination"])
        self.deployment = held["deployment"]


class Context(Selected):
    def __init__(self, selector_path, broker_root=None, request=None):
        from tools import broker_custody

        super().__init__(selector_path)
        self.request = request          # the parsed request, so a refusal's retry is the verb that was run
        named = broker_custody.instance_registries(self.selector)
        if len(named) > 1:
            raise AccountRefusal(
                "this instance's workers name " + str(len(named)) + " credential registries (" + ", ".join(named)
                + "), and `account` manages one; recompose the workers onto one with `pool compose-worker "
                "--credential-sources <one of them>`. Nothing was changed.")
        self.registry = Path(named[0]) if named else self.destination / "config" / REGISTRY
        self.document = self._read_registry()
        self.root = self._root(broker_root)

    def _read_registry(self):
        from tools import user_credentials

        if not os.path.lexists(self.registry):
            return None
        raw = self._proved(user_credentials._proved_read, self.registry, limit=user_credentials.MAX_REGISTRY_BYTES,
                           what="credential source registry " + str(self.registry))
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise AccountRefusal("the credential registry " + str(self.registry) + " is not one JSON document; "
                                 "move it aside and re-add each account with "
                                 + _line("account", "add", "ACCOUNT", "--instance", self.selector, "--request-id", _fresh())
                                 + ". Nothing was changed.")
        self._proved(user_credentials.held_registry, document)
        return document

    def _proved(self, call, *args, **kwargs):
        from tools import user_credentials

        try:
            return call(*args, **kwargs)
        except user_credentials.SourceRefusal as refusal:
            raise AccountRefusal(str(refusal) + " (" + str(self.registry) + "; a mode problem is fixed with "
                                 "`chmod 600 " + str(self.registry) + "`). Nothing was changed.")

    def _root(self, named):
        from tools import provider_checks

        held = self._held_root()
        if named:
            # 06I (owner): `~` is the shell's job. A --broker-root that BEGINS with `~` is one the shell did not expand
            # (it was quoted), and `add` would create a directory called `~` where the command ran: refused, with the
            # request that works. A full path that merely holds a directory called `~` is explicit and taken as typed.
            if named.startswith("~"):
                raise AccountRefusal("--broker-root " + named + " begins with a ~ your shell did not expand (it was quoted); "
                                     "Baton never expands it. Type it unquoted, or " + self._retry(held)
                                     + ". Nothing was changed.")
            named = os.path.realpath(named)
            if held is not None and named != os.path.realpath(held):
                raise AccountRefusal("this instance's registry " + str(self.registry) + " uses the broker root " + held
                                     + "; omit --broker-root (one instance uses one root). Nothing was changed.")
            # 06I review r3 (A2): the same root by real path is the registry's root, kept as the registry spells it,
            # so the root written back and the sources already registered under it never disagree.
            return Path(held) if held is not None else Path(named)
        if held is not None:
            return Path(held)
        return Path(os.path.realpath(provider_checks.broker_root()))

    def _retry(self, held):
        """06I: the refused request as it will work, built only from valid inputs: the root this instance's registry
        names (a full path), else BATON_BROKER_ROOT unless it too begins with a quoted `~`, else Baton's default; the
        same verb, account and options -- except a `login` of an account not yet under that root, whose one working
        step is the `add` that creates it (and logs it in). A registry whose root is not a full path has no retry
        that works, and says what to repair instead."""
        import shlex
        from tools import broker_accounts

        args = self.request
        if held is not None and not os.path.isabs(held):
            return ("first repair this instance's registry " + str(self.registry) + ": it names the broker root " + held
                    + ", which is not a full path; set its \"broker_root\" to the full path of the root, then rerun")
        root = held
        if root is None:
            typed = os.environ.get(broker_accounts.ROOT_ENV) or ""
            root = str(broker_accounts.default_root() if not typed or typed.startswith("~") else os.path.realpath(typed))
        verb = args.verb
        if verb == "login" and not os.path.isdir(os.path.join(root, args.account)):
            verb = "add"
        words = ["account", verb, args.account, "--instance", self.selector, "--broker-root", root,
                 *(("--force",) if verb == "login" and getattr(args, "force", False) else ()),
                 *(("--request-id", _uuid()) if verb == "add" else ())]
        return "run `" + command_errors.installed_line([shlex.quote(word) for word in words]) + "`"

    def _held_root(self):
        from tools import credential_broker

        if self.document is None:
            return None
        if "broker_root" in self.document:
            return self.document["broker_root"]
        for entry in self.document["sources"]:
            if entry.get("format") in credential_broker.BROKER_FORMATS:
                return credential_broker.root_of_source(entry["path"]) or os.path.dirname(os.path.dirname(entry["path"]))
        return None

    def registered(self):
        """{account name: entry} of this instance's brokered sources in its root."""
        from tools import credential_broker

        found = {}
        for entry in (self.document or {}).get("sources", ()):
            if entry.get("format") in credential_broker.BROKER_FORMATS:
                found[os.path.basename(os.path.dirname(entry["path"]))] = entry
        return found

    def account(self, name):
        from tools import broker_accounts

        return broker_accounts.Account(self.root / name)

    def custody(self):
        from tools import broker_custody

        return [str(one) for one in broker_custody.custody_faults(
            self.root, extra_instances=[str(self.destination), str(self.destination.parent)])]

    def contract(self):
        """(usable, line) for the root, which may not exist yet."""
        from tools import credential_broker

        try:
            version, compatible = credential_broker.check_contract(str(self.root))
        except credential_broker.ContractRefusal as refusal:
            return False, "broker contract: REFUSED at " + str(self.root) + ": " + str(refusal)
        return True, ("broker contract: root " + str(version) + " (compatible with " + str(compatible)
                      + "); this release " + str(credential_broker.BROKER_CONTRACT_VERSION))

    def workers_mapping(self, name):
        try:
            document = json.loads(Path(self.deployment).read_bytes())
        except (OSError, ValueError):
            return []
        from tools import credential_broker

        # 05U round 2: the account's own name and every ALIAS reference whose source lives in its directory.
        names = {name} | {entry.get("reference") for entry in (self.document or {}).get("sources", ())
                          if entry.get("format") in credential_broker.BROKER_FORMATS
                          and os.path.basename(os.path.dirname(str(entry.get("path")))) == name}
        found = []
        for worker in document.get("workers") or ():
            profile = ((worker or {}).get("deployment") or {}).get("credential_profile") or {}
            if any(type(one) is dict and one.get("reference") in names for one in profile.values()):
                found.append(worker.get("worker_id"))
        return sorted(str(one) for one in found)


def _name(name):
    if type(name) is not str or not NAME.fullmatch(name):
        raise AccountRefusal(repr(name) + " is not an account name: an account is the broker directory "
                             "`claude-<label>` or `codex-<label>` (letters, digits, `.`, `_`, `-`; at most 64). "
                             "Nothing was changed.")
    return name


def _clean_or_refuse(context, verb):
    usable, line = context.contract()
    if not usable:
        raise AccountRefusal(line)
    faults = context.custody()
    if faults:
        raise AccountRefusal(verb + " refused: " + str(len(faults)) + " second copy of a broker account was found; "
                             "fix each and rerun: " + " | ".join(faults))


# -- the registry's one writer -----------------------------------------------


@contextlib.contextmanager
def _registry_lock(place):
    place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = os.open(str(place) + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)


def _publish_private(place, document):
    """Atomic 0600 replacement, fsynced, beside its final name."""
    body = (json.dumps(document, indent=1, sort_keys=True) + "\n").encode("utf-8")
    temporary = str(place) + ".partial-" + str(os.getpid())
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.write(handle, body)
        os.fsync(handle)
    finally:
        os.close(handle)
    try:
        os.replace(temporary, place)
    except OSError:
        os.unlink(temporary)
        raise
    directory = os.open(str(place.parent), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _entry(root, name):
    from tools import broker_accounts

    spec = broker_accounts.PROVIDERS[name.split("-", 1)[0]]
    return {"provider": "operator-file", "reference": name, "path": str(root / name / spec["file"]),
            "format": spec["format"], "token_endpoint": spec["endpoint"], "client_id": spec["client_id"]}


def _amended(context, document):
    """Prove the whole amended registry with its own validator before it is written."""
    from tools import user_credentials

    try:
        user_credentials.held_registry(document)
    except user_credentials.SourceRefusal as refusal:
        raise AccountRefusal("the amended registry would be refused (" + str(refusal) + "); it was not written. "
                             "Nothing was changed.")
    return document


# -- receipts (035) -----------------------------------------------------------


class Receipts:
    def __init__(self, context, request_id, selection, *, directory=RECEIPTS, noun="account"):
        if type(request_id) is not str or not request_id.strip() or len(request_id) > 256:
            raise AccountRefusal("--request-id is " + command_errors.REQUEST_ID_HELP + "; this is " + repr(request_id))
        self.noun = noun
        self.place = context.destination / "config" / directory / (hashlib.sha256(request_id.encode()).hexdigest() + ".json")
        self.request_id = request_id
        self.selection = selection

    def held(self):
        """The kept receipt document of this id, {} when unreadable, None when there is none."""
        if not os.path.lexists(self.place):
            return None
        try:
            found = json.loads(self.place.read_bytes())
        except (OSError, ValueError):
            return {}
        return found if type(found) is dict else {}

    def replayed(self, stream):
        if not os.path.lexists(self.place):
            return None
        try:
            held = json.loads(self.place.read_bytes())
        except (OSError, ValueError):
            raise AccountRefusal("the receipt of request " + repr(self.request_id) + " at " + str(self.place)
                                 + " is unreadable; use a fresh --request-id. Nothing was changed.")
        if held.get("selection") != self.selection:
            raise AccountRefusal("request " + repr(self.request_id) + " already names `" + self.noun + " "
                                 + held.get("selection", {}).get("verb", "?") + "` with other arguments ("
                                 + json.dumps(held.get("selection"), sort_keys=True) + "); use a fresh --request-id. "
                                 "Nothing was changed.")
        for line in held["lines"]:
            print(line, file=stream)
        print("replayed request " + self.request_id + "; nothing was changed", file=stream)
        return held["code"]

    def keep(self, code, lines):
        self.place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        document = {"schema": RECEIPT_SCHEMA, "request_id": self.request_id, "selection": self.selection,
                    "code": code, "lines": lines}
        try:
            _publish_new(self.place, document)
        except FileExistsError:
            pass  # a concurrent identical request kept it first


def _publish_new(place, document):
    temporary = str(place) + ".partial-" + str(os.getpid())
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.write(handle, (json.dumps(document, indent=1, sort_keys=True) + "\n").encode("utf-8"))
        os.fsync(handle)
    finally:
        os.close(handle)
    try:
        os.link(temporary, place)
    finally:
        os.unlink(temporary)


class _Tee(io.TextIOBase):
    """Print as it happens (a login is interactive) and keep each line for the receipt."""

    def __init__(self, stream):
        self.stream, self.text = stream, []

    def write(self, text):
        self.stream.write(text)
        self.stream.flush()
        self.text.append(text)
        return len(text)

    def lines(self):
        return "".join(self.text).splitlines()


# -- verbs --------------------------------------------------------------------


def cmd_list(context, args, stream, now):
    from tools import broker_accounts

    print("broker root: " + str(context.root) + "; registry: " + str(context.registry)
          + ("" if context.document is not None else " (none yet)"), file=stream)
    usable, line = context.contract()
    print(line, file=stream)
    try:
        accounts = broker_accounts.accounts_at(context.root, [])
    except OSError:
        accounts = []
    registered = context.registered()
    paused, problem = paused_here(context)
    for account in accounts:
        print("[" + account.name + "] " + account.login_words(selector=context.selector)[1]
              + "; registered here " + ("yes" if account.name in registered else "no")
              + ("; " + _paused_words(paused[account.name]) if account.name in paused else ""), file=stream)
    _paused_lines(context, paused, problem, stream, shown={one.name for one in accounts})
    if not accounts:
        print("no accounts under " + str(context.root) + "; add one with "
              + _line("account", "add", "claude-<label>", "--instance", context.selector, "--request-id", _fresh()),
              file=stream)
    print(str(len(accounts)) + " accounts, " + str(sum(one.name in registered for one in accounts))
          + " registered here" + (", " + str(len(paused)) + " paused here" if paused else ""), file=stream)
    return 0 if usable else 1


def _paused_lines(context, paused, problem, stream, shown=None):
    """05U: one `PAUSED` line per paused account with its workers and exact resume command. A pause is the
    operator's own choice, so it is shown and never counted as a fault. `list` names the pause on the account's
    own line too; an account paused here but absent from the root still gets its line."""
    if problem:
        print(problem, file=stream)
    for name, one in sorted(paused.items()):
        print("PAUSED  [" + name + "] " + _paused_words(one).removeprefix("PAUSED ") + "; workers: "
              + (", ".join(one["workers"]) or "none yet") + "; resume: `" + _resume_words(context, one) + "`", file=stream)


def cmd_check(context, args, stream, now):
    registered = context.registered()
    if not registered:
        raise AccountRefusal("no account is registered with this instance (" + str(context.registry) + "); add one with "
                             + _line("account", "add", "ACCOUNT", "--instance", context.selector, "--request-id", _fresh()))
    unknown = sorted(set(args.accounts) - set(registered))
    if unknown:
        raise AccountRefusal("not registered with this instance: " + ", ".join(unknown) + "; add each with "
                             + _line("account", "add", unknown[0], "--instance", context.selector, "--request-id", _fresh()))
    print("broker root: " + str(context.root) + " (registry " + str(context.registry) + ")", file=stream)
    usable, line = context.contract()
    print(line, file=stream)
    attention = 0 if usable else 1
    for fault in context.custody():
        print("CUSTODY " + fault, file=stream)
        attention += 1
    failed = 0
    names = sorted(args.accounts or registered)
    for name in names:
        account = context.account(name)
        state, words = account.login_words(selector=context.selector)
        if state:
            failed += 1
            print("[" + name + "] " + words, file=stream)
        else:
            print("[" + name + "] " + words
                  + ("" if account.modes_ok() else "; MODES NOT PRIVATE: fix `chmod 700 " + str(account.dir)
                     + " && chmod 600 " + account.source + "`"), file=stream)
            failed += not account.modes_ok()
    paused, problem = paused_here(context)
    _paused_lines(context, paused, problem, stream)
    print(str(len(names)) + " accounts, " + str(failed) + " need attention"
          + (", " + str(len(paused)) + " paused here" if paused else "")
          + (", " + str(attention) + " broker custody/contract findings" if attention else ""), file=stream)
    return 1 if failed or attention else 0


def cmd_add(context, args, stream, now):
    from tools import broker_accounts

    name = args.account
    registered = context.registered()
    _clean_or_refuse(context, "add")
    account = context.account(name)
    # 06Q: ONE decision. A login that cannot be inspected is never replaced; only a lapse is logged in.
    state, why = account.login_state()
    if state not in (None, broker_accounts.REQUIRED):
        raise AccountRefusal(name + ": cannot read saved login: " + why + "; " + account.login_fix(state, selector=context.selector)
                             + "; then rerun the same command. Nothing was registered.")
    if state == broker_accounts.REQUIRED:
        if not os.path.isdir(context.root):
            os.makedirs(context.root, mode=0o700, exist_ok=True)
        print("[" + name + "] login (" + why + "): " + account.spec["env"] + "=<staging> "
              + " ".join(account.spec["login"]), file=stream, flush=True)
        try:
            with contextlib.redirect_stdout(stream):
                done = broker_accounts.login_one(account)
        except OSError as failure:
            done = False
            print("[" + name + "] login could not start (" + type(failure).__name__ + ")", file=stream)
        if not done:
            raise AccountRefusal(
                "the " + account.provider + " login of " + name + " did not complete, so nothing was registered; "
                "make sure the `" + account.spec["login"][0] + "` CLI is installed on PATH and rerun the same command "
                "(the same --request-id is reusable: a refused request keeps no receipt)")
    elif name in registered:
        # Round 3 (U4): say under which reference, so nobody reads this as "reference NAME now resolves".
        under = registered[name].get("reference")
        print("[" + name + "] already registered in " + str(context.registry)
              + ("" if under == name else " under reference " + str(under)) + "; nothing changed", file=stream)
        return 0
    with _registry_lock(context.registry):
        document = context._read_registry() or {"schema": "baton.user-credential-sources/1", "sources": []}
        sources = [one for one in document["sources"] if one.get("reference") != name]
        entry = _entry(context.root, name)
        if len(sources) != len(document["sources"]):
            print("[" + name + "] registry entry replaced", file=stream)
        amended = _amended(context, dict(document, broker_root=str(context.root), sources=sources + [entry]))
        if amended != document:
            _publish_private(context.registry, amended)
            print("[" + name + "] registered in " + str(context.registry) + " (0600): " + entry["path"], file=stream)
        else:
            print("[" + name + "] already registered in " + str(context.registry) + "; nothing changed", file=stream)
    return 0


def cmd_remove(context, args, stream, now):
    name = args.account
    if name not in context.registered():
        print("[" + name + "] is not registered with this instance; nothing changed", file=stream)
        return 0
    workers = context.workers_mapping(name)
    if workers:
        raise AccountRefusal(
            "worker(s) " + ", ".join(workers) + " of this instance deliver " + name + "; remove each first with "
            + _line("pool", "remove-worker", workers[0], "--instance", context.selector, "--request-id", _fresh())
            + " (or add its replacement under another account with `pool add-worker`), then rerun. Nothing was "
            "changed.")
    with _registry_lock(context.registry):
        document = context._read_registry()
        sources = [one for one in document["sources"] if one.get("reference") != name]
        if sources:
            _publish_private(context.registry, _amended(context, dict(document, sources=sources)))
        else:
            os.unlink(context.registry)
    print("[" + name + "] removed from " + str(context.registry) + "; the broker root " + str(context.root)
          + " is untouched", file=stream)
    return 0


def cmd_refresh(context, args, stream, now, refresher=None, opener=None, clock=None):
    from tools import broker_accounts

    registered = context.registered()
    if not registered:
        raise AccountRefusal("no account is registered with this instance; add one with "
                             + _line("account", "add", "ACCOUNT", "--instance", context.selector, "--request-id", _fresh()))
    unknown = sorted(set(args.accounts) - set(registered))
    if unknown:
        raise AccountRefusal("not registered with this instance: " + ", ".join(unknown) + "; add each with "
                             + _line("account", "add", unknown[0], "--instance", context.selector, "--request-id", _fresh()))
    _clean_or_refuse(context, "refresh")
    accounts = [context.account(name) for name in sorted(args.accounts or registered)]
    options = SimpleNamespace(**{f"{provider}_{what}": None for provider in broker_accounts.PROVIDERS
                                 for what in ("endpoint", "client_id")})
    with contextlib.redirect_stdout(stream):
        return broker_accounts.cmd_refresh(accounts, options, now, refresher, opener, clock)


def cmd_login(context, args, stream, now):
    from tools import broker_accounts

    name = args.account
    account = context.account(name)
    if not os.path.isdir(account.dir):
        raise AccountRefusal(name + " is not an account under " + str(context.root) + "; add it (it logs in) with "
                             + _line("account", "add", name, "--instance", context.selector, "--request-id", _fresh()))
    _clean_or_refuse(context, "login")
    with contextlib.redirect_stdout(stream):
        return broker_accounts.cmd_login([account], SimpleNamespace(force=name if args.force else None,
                                                                    selector=context.selector), now)


# -- pause and resume (05U) ---------------------------------------------------


class StoreInaccessible(AccountRefusal):
    """Round 3 (U4): the Job store PATH cannot be examined, or holds something
    that is not a store file. That is not an absent store: one may be there."""

    def __init__(self, place, why):
        self.place, self.why = place, why
        super().__init__("this instance's Job store path " + str(place) + " is inaccessible (" + why + "); that is not "
                         "an absent store, because one may exist there")


def _job_store(context, *, write, clock=None):
    """This instance's Job store, or None when the instance HAS NONE YET.

    ABSENT IS PROVEN, NOT ASSUMED (round 3, U4). None is answered only when
    the path does not exist. A path that cannot be examined (permission, a
    parent that is not a directory), a dangling link, or anything that is not
    a regular file raises `StoreInaccessible`, so no caller reads "cannot
    look" as "nothing journalled and nothing paused"."""
    import stat

    from baton_v12.job_manager import JobStore
    from tools import instance, stage_execution

    held = instance.read(context.selector)
    place = instance.layout(held["destination"])["job_store"]
    try:
        found = os.stat(place)
    except FileNotFoundError:
        if os.path.lexists(place):
            raise StoreInaccessible(place, "it is a link to nothing")
        return None
    except OSError as failure:
        raise StoreInaccessible(place, type(failure).__name__ + ": " + str(failure.strerror or failure))
    if not stat.S_ISREG(found.st_mode):
        raise StoreInaccessible(place, "it is not a regular file")
    return (JobStore.open if write else JobStore.open_readonly)(
        place, authority_uuid=held["authority_uuid"], incarnation="account-pause", clock=clock or stage_execution._now)


def paused_here(context):
    """({account: published pause}, problem or None), read-only. No Job store means nothing is paused."""
    from baton_v12.job_manager import account_pause

    try:
        store = _job_store(context, write=False)
        if store is None:
            return {}, None
        try:
            return {one["account"]: one for one in account_pause.report(store, context.selector)["accounts"]}, None
        finally:
            store.close()
    except StoreInaccessible as failure:
        return {}, ("PAUSED unknown: " + str(failure) + ", so nothing can be said about pauses. No `account` command "
                    "changes file access: restore access to " + str(failure.place) + ", then rerun "
                    + _line("account", "list", "--instance", context.selector))
    except Exception as failure:                             # noqa: BLE001
        return {}, ("PAUSED unknown: this instance's Job store exists but could not be read (" + str(failure) + "); a "
                    "Run's status names any paused account it waits on: " + _line("job", "list", "--instance", context.selector))


def _paused_words(one):
    return ("PAUSED for this instance since " + str(one["at"]) + " by " + str(one["actor"])
            + (" (" + str(one["reason"]) + ")" if one.get("reason") else ""))


def _resume_words(context, one):
    return one.get("resume") or command_errors.installed_line(
        ["account", "resume", one["account"], "--instance", context.selector, "--request-id", _uuid()])


def _uuid():
    import uuid
    return str(uuid.uuid4())


def _requested(context, args, request_id):
    import shlex
    return "`" + command_errors.installed_line([shlex.quote(word) for word in (
        "account", args.verb, args.account, "--instance", context.selector,
        *(("--reason", args.reason) if getattr(args, "reason", None) else ()), "--request-id", request_id)]) + "`"


def _fresh_pause(context, args, store):
    """What only a FRESH pause needs: the registry (is the account this
    instance's?) and every configured worker's canonical broker account,
    resolved here and frozen in the journal before the pause is recorded.
    A mapping that cannot be resolved refuses the pause: the worker might
    deliver this account under an alias and escape it."""
    from baton_v12.job_manager import account_pause
    from tools import account_identities

    name = args.account
    if name not in Context(context.selector).registered():
        raise AccountRefusal(
            name + " is not registered with this instance, so no worker here delivers it and there is nothing "
            "to pause; see this instance's accounts with " + _line("account", "list", "--instance", context.selector)
            + ". Nothing was changed.")
    try:
        mapping = account_identities.of_instance(context.selector)
    except command_errors.CommandRefusal as refusal:
        raise AccountRefusal(str(refusal) + " " + _requested(context, args, args.request_id) + ". Nothing was changed.")
    unresolved = [(worker_id, entry) for worker_id, one in sorted(mapping.items()) for entry in one["unresolved"]]
    if unresolved:
        # Round 3 (U4): EVERY unresolved mapping is named here with ITS OWN
        # remedy: the command proven to resolve it, or the plain statement
        # that no supported command does and what to do instead.
        raise AccountRefusal(
            str(len(unresolved)) + " credential mapping" + (" does" if len(unresolved) == 1 else "s do") + " not resolve to a "
            "broker account, so a worker could deliver " + name + " and escape the pause: " + "; ".join(
                "worker " + worker_id + " maps credential reference " + repr(entry["reference"]) + " (" + entry["why"] + "): "
                + ("register it with `" + entry["fix"] + "`" if entry["fix"] else str(entry["advice"]))
                for worker_id, entry in unresolved)
            + ". Then rerun " + _requested(context, args, args.request_id) + ". Nothing was changed.")
    account_pause.record_identities(store, mapping, source="account pause")


def _refrozen(context):
    """Round 4 (U4'): A REGISTRY CHANGE RE-FREEZES the canonical accounts this
    instance's workers deliver, in its Job store journal.

    The scheduler's pause filter reads the frozen mapping, never a file. So
    without this a worker held because its mapping was unresolved stayed held,
    still naming a repair command already spent, until the stack restarted or
    another account was paused. One journalled act, safe while the stack is
    serving, written only when a mapping actually differs. Best effort: the
    registry change is already made and receipted, an instance without a Job
    store schedules nothing, and a serving deployment freezes again whenever
    it composes."""
    from baton_v12.job_manager import account_pause
    from tools import account_identities

    try:
        store = _job_store(context, write=True)
        if store is None:
            return
        try:
            account_pause.record_identities(store, account_identities.of_instance(context.selector), source="account registry change")
        finally:
            store.close()
    except Exception:                                        # noqa: BLE001
        return


def cmd_pause(context, args, stream, now, clock=None):
    """`account pause` / `account resume`: one journalled act in this instance's Job store."""
    from baton_v12.authority import Refusal
    from baton_v12.contracts import ContractRefusal
    from baton_v12.job_manager import account_pause
    from tools import instance, project_catalog

    name, verb = args.account, args.verb
    if type(args.request_id) is not str or not args.request_id.strip() or len(args.request_id) > 256:
        raise AccountRefusal("--request-id is " + command_errors.REQUEST_ID_HELP + "; rerun as "
                             + _requested(context, args, _uuid()) + ". Nothing was changed.")
    # Round 2: ONE request-id namespace for every `account` verb. An id that
    # already names a file-receipt verb (add, remove, refresh) is not reused here.
    filed = Receipts(context, args.request_id, None).held()
    if filed is not None:
        raise AccountRefusal("request " + repr(args.request_id) + " already names `account "
                             + str((filed.get("selection") or {}).get("verb", "?")) + "`; this " + verb + " needs its own id: "
                             "rerun as " + _requested(context, args, _uuid()) + ". Nothing was changed.")
    try:
        held = instance.read(context.selector)
        instance.verify(held)
        owner = project_catalog._authenticate(held, context.selector)
        store = _job_store(context, write=True, clock=clock)
        if store is None:
            raise AccountRefusal(
                "this instance has no Job store yet (" + instance.layout(held["destination"])["job_store"] + "), so it "
                "schedules nothing and there is nothing to " + verb + "; finish installing it with its release's "
                "`instance bootstrap`, then rerun " + _requested(context, args, args.request_id) + ". Nothing was changed.")
        try:
            replayed = store.operation_record(args.request_id) is not None
            if verb == "pause" and not replayed:
                _fresh_pause(context, args, store)
            if verb == "pause":
                record = account_pause.pause(store, owner, operation_id=args.request_id, account=name,
                                             reason=args.reason, selector=context.selector)
            else:
                record = account_pause.resume(store, owner, operation_id=args.request_id, account=name,
                                              selector=context.selector)
        finally:
            store.close()
    except StoreInaccessible as failure:
        raise AccountRefusal(str(failure) + ", so nothing was " + verb + "d. No `account` command changes file access: "
                             "restore access to " + str(failure.place) + ", then rerun "
                             + _requested(context, args, args.request_id) + ". Nothing was changed.")
    except ContractRefusal as refusal:
        if refusal.code != "operation-collision":
            raise AccountRefusal(str(refusal.message) + ". Nothing was changed; no `account` command repairs this, so "
                                 "fix what it names and rerun " + _requested(context, args, args.request_id))
        raise AccountRefusal("request " + repr(args.request_id) + " already recorded a different act; this " + verb
                             + " needs its own id: rerun as " + _requested(context, args, _uuid()) + ". Nothing was changed.")
    except (Refusal, instance.InstanceRefusal) as refusal:
        raise AccountRefusal(str(refusal) + " Nothing was changed; no `account` command repairs an instance, so fix "
                             "what it names and rerun " + _requested(context, args, args.request_id))
    actor = (record.get("actor") or {}).get("participant")
    workers = ", ".join(record["workers"]) or "none yet (a worker added on it later is covered)"
    if verb == "pause" and record["changed"]:
        print("[" + name + "] paused for this instance at " + record["at"] + " by " + str(actor)
              + (" (" + record["reason"] + ")" if record.get("reason") else "") + "; workers: " + workers, file=stream)
        print("no new attempt is admitted on those workers; " + str(len(record["running"])) + " running attempt(s) finish "
              "normally" + "".join("; " + str(one["run"]) + " " + str(one["phase"]) + " on " + str(one["worker_id"])
                                   for one in record["running"]), file=stream)
        print("the broker root and other instances are untouched; resume with `" + record["resume"] + "`", file=stream)
    elif verb == "pause":
        current = record["current"]
        print("[" + name + "] already " + _paused_words(current) + "; nothing changed; resume with `"
              + _resume_words(context, current) + "`", file=stream)
    elif record["changed"]:
        print("[" + name + "] resumed for this instance at " + record["at"] + " by " + str(actor) + " (it was paused since "
              + str(record["ended"]["at"]) + " by " + str(record["ended"]["actor"]) + "); workers: " + workers
              + " take new attempts again", file=stream)
    else:
        print("[" + name + "] is not paused for this instance; nothing changed", file=stream)
    if replayed:
        print("replayed request " + args.request_id + "; nothing was changed", file=stream)
    return 0


def _unjournalled(context, args):
    """Round 2: the other direction of the one request-id namespace. A FRESH
    file-receipt request (add, remove, refresh) refuses an id this instance's
    Job store journal already recorded (`account pause` / `account resume`
    keep theirs there). An instance with no Job store has journalled nothing.
    A Job store that cannot be read refuses too: the id cannot be shown unused."""
    import shlex

    words = ["account", args.verb, *([args.account] if hasattr(args, "account") else sorted(args.accounts)),
             "--instance", context.selector,
             *(("--broker-root", args.broker_root) if getattr(args, "broker_root", None) else ())]
    rerun = "`" + command_errors.installed_line([shlex.quote(word) for word in (*words, "--request-id", _uuid())]) + "`"
    from baton_v12.contracts import ContractRefusal
    from baton_v12.worker_manager import boundaries

    try:
        boundaries.identity(args.request_id, "an operation identity")
    except ContractRefusal:
        return  # not a journal identity at all: no journalled request can hold it
    try:
        store = _job_store(context, write=False)
        if store is None:
            return
        try:
            found = store.operation_record(args.request_id)
        finally:
            store.close()
    except StoreInaccessible as failure:
        raise AccountRefusal("request " + repr(args.request_id) + " cannot be shown unused: " + str(failure) + ", and it "
                             "would keep the `account pause` and `account resume` requests. No `account` command changes "
                             "file access: restore access to " + str(failure.place) + ", then rerun " + rerun
                             + ". Nothing was changed.")
    except Exception as failure:                             # noqa: BLE001
        raise AccountRefusal("request " + repr(args.request_id) + " cannot be shown unused: this instance's Job store, "
                             "which keeps the `account pause` and `account resume` requests, exists but could not be "
                             "read (" + str(failure) + "). No `account` command repairs a Job store; once it reads again "
                             "rerun " + rerun + ". Nothing was changed.")
    if found is not None:
        raise AccountRefusal("request " + repr(args.request_id) + " is already recorded in this instance's Job store "
                             "journal (" + str(found["kind"]) + "); this `account " + args.verb + "` needs its own id: "
                             "rerun as " + rerun + ". Nothing was changed.")


# -- the parser and the entry -------------------------------------------------


def parser():
    held = command_errors.ArgumentParser(
        prog=PROG, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Provider accounts of this instance, in the shared credential broker root. "
                    "ACCOUNT is the broker directory claude-<label> or codex-<label>. "
                    "No output carries credential contents. Put the verb first, then --help.")
    verbs = held.add_subparsers(dest="verb", required=True, metavar="VERB")
    for verb, purpose in VERBS.items():
        one = verbs.add_parser(verb, help=purpose, description=purpose,
                               usage="%(prog)s" + (" ACCOUNT" if verb in ("add", "login", "remove", *PAUSE_VERBS) else
                                                   " [ACCOUNT ...]" if verb in ("check", "refresh") else "")
                               + " --instance I" + (" [--broker-root P]" if verb in ("add", "login") else "")
                               + (" [--force]" if verb == "login" else "")
                               + (" [--reason TEXT]" if verb == "pause" else "")
                               + (" --request-id ID" if verb in ("add", "remove", "refresh", *PAUSE_VERBS) else ""))
        if verb in ("add", "login", "remove", *PAUSE_VERBS):
            one.add_argument("account", metavar="ACCOUNT")
        elif verb in ("check", "refresh"):
            one.add_argument("accounts", metavar="ACCOUNT", nargs="*")
        one.add_argument("--instance", required=True, metavar="I", help="the instance's instance.json")
        if verb in ("add", "login"):
            one.add_argument("--broker-root", default=None, metavar="P",
                             help="the broker root; when this instance has a registry it must be the root that "
                                  "registry names (default: that root, else $BATON_BROKER_ROOT, else ~/.config/baton/broker)")
        if verb == "login":
            one.add_argument("--force", action="store_true", help="log this account in again even if it is healthy")
        if verb == "pause":
            one.add_argument("--reason", default=None, metavar="TEXT", help="optional free text recorded with the pause")
        if verb in ("add", "remove", "refresh", *PAUSE_VERBS):
            command_errors.request_id(one, required=True)
    return held


def main(argv=None, *, stream=None, refresher=None, opener=None, clock=None):
    stream = stream or sys.stdout
    args = parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    for name in ([args.account] if hasattr(args, "account") else getattr(args, "accounts", [])):
        _name(name)
    now = (clock or time.time)()
    if args.verb in PAUSE_VERBS:
        # 05U: the Job store journal is this request's receipt and replay; the registry is not loaded.
        return cmd_pause(Selected(args.instance), args, stream, now)
    context = Context(args.instance, getattr(args, "broker_root", None), request=args)
    verbs = {"list": cmd_list, "check": cmd_check, "add": cmd_add, "remove": cmd_remove, "login": cmd_login,
             "refresh": lambda *a: cmd_refresh(*a, refresher=refresher, opener=opener, clock=clock)}
    if not hasattr(args, "request_id"):
        return verbs[args.verb](context, args, stream, now)
    selection = {"verb": args.verb, "instance": context.selector,
                 "accounts": [args.account] if hasattr(args, "account") else sorted(args.accounts),
                 "broker_root": getattr(args, "broker_root", None)}
    receipts = Receipts(context, args.request_id, selection)
    replayed = receipts.replayed(stream)
    if replayed is not None:
        return replayed
    _unjournalled(context, args)
    tee = _Tee(stream)
    code = verbs[args.verb](context, args, tee, now)
    if code == 0 and args.verb in ("add", "remove"):
        _refrozen(context)
    if code == 0:
        receipts.keep(code, tee.lines())
    return code
