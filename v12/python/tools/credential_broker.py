"""Job 03B: ONE host-side refresher per provider subscription account.

THE DEFECT THIS CLOSES. Several workers share one subscription account. Each
used to receive a copy of the account's whole OAuth login, refresh token
included, and each copy's provider CLI refreshed on its own. Providers rotate
refresh tokens and treat a second use of a rotated one as reuse, so the first
worker to refresh revoked every other copy, and running Runs died with
"refresh token was revoked" / "OAuth token revoked".

THE RULE (owner option A). The broker is the ONLY refresher of an account.

  - The account's full login (refresh token included) lives in ONE dedicated,
    private host source that only this broker writes. It must not also be the
    file an interactive host CLI uses: that CLI would be a second refresher.
  - Every read and every refresh happens under an exclusive lock on that
    source, so two concurrent Runs on one account see one refresh, never two.
    The source is re-read under the lock, so the second caller observes the
    first caller's rotation instead of reusing a rotated refresh token.
  - Workers receive an ACCESS-ONLY derivative. The refresh token never leaves
    this module; the delivered document cannot refresh, so no worker can rotate
    or revoke anything.
  - A derivative is delivered only when its access token stays valid longer
    than the minimum worker validity (the provider bound plus a margin). The
    broker refreshes first when it would not, and refuses when it cannot.

ONE LOGIN, LEASED (owner ruling 2026-12-24). A refresh grant also revokes the
access token delivered before it, so a second worker's delivery that refreshed
the login killed the first worker mid-run. Every delivery therefore takes a
LEASE in the login's own account directory (`<source>.broker-leases`, under the
same exclusive lock): the holder (the credential root the token is delivered
into, which names the instance and the attempt) and the delivered token's
expiry. A lease is live while its holder's credential root exists and the token
has not expired, so an ended holder (its root torn down) or a crashed one (its
token expired) never blocks for ever. A delivery that would REFRESH the login
is refused (`LoginInUse`, naming each holder) while any other live lease
exists; one that needs no refresh shares the current token. The leases live
with the login, so every instance on the broker root, every judge and every
preparation child is seen. Separate logins of one subscription refresh
independently and never wait for each other.

STANDARD LIBRARY ONLY, like `user_credentials`, which is its one caller.
No refusal names a path, a token or a response body.
"""

import base64
import datetime
import fcntl
import json
import os
import stat
import time
import urllib.request

try:
    from tools.broker_contract import BROKER_CONTRACT_VERSION
except ImportError:                                        # run as a script
    from broker_contract import BROKER_CONTRACT_VERSION

__all__ = ["BROKER_CONTRACT_COMPATIBLE", "BROKER_CONTRACT_VERSION", "BROKER_FORMATS", "BrokerRefusal",
           "ContractRefusal", "HttpRefresher", "LoginInUse", "NO_LEASE", "RELOGIN", "RefreshUncertain", "MIN_REFRESH_MARGIN_SECONDS",
           "access_only", "check_contract", "in_use", "read_contract", "root_of_source", "stamp_contract"]

CLAUDE_FORMAT = "claude-oauth-broker"
CODEX_FORMAT = "codex-oauth-broker"
BROKER_FORMATS = (CLAUDE_FORMAT, CODEX_FORMAT)

# Refresh when less than (minimum worker validity + this margin) remains, so a
# derivative handed out now outlives the provider bound with room to spare.
MIN_REFRESH_MARGIN_SECONDS = 1800


def required_seconds(min_validity_seconds):
    """Job 0A9: THE ONE THRESHOLD a delivered access token must outlive -- the minimum validity plus the margin. The
    broker refreshes below it, refuses a freshly refreshed token still below it, and `account refresh` uses it."""
    return min_validity_seconds + MIN_REFRESH_MARGIN_SECONDS

# Codex refreshes on its own once `last_refresh` is older than eight days
# (codex-rs login: TOKEN_REFRESH_INTERVAL). A derivative must never reach that
# age while a worker holds it, or the worker would try to refresh.
CODEX_REFRESH_AGE_SECONDS = 8 * 24 * 3600

# THE BROKER ROOT IS A VERSIONED CONTRACT (Job 049; docs/BROKER-ACCOUNTS.md,
# "The broker root contract"). Several instances, possibly of different
# releases, share one root, so its source shapes, lock and in-flight protocol
# and refresh semantics are versioned. The root's `broker-contract.json`
# records the newest contract that wrote it (`version`) and the oldest contract
# whose implementations may still share it (`compatible_with`). A root without
# the file is contract 1 (03B/03D, before the file existed).
#   1  03B/03D: <account>/<source>, `.broker-lock` flock, `.broker-inflight`,
#      `.broker-relogin`, refresh semantics below.
#   2  049: adds the root file and an instance registry's named `broker_root`.
#      Nothing an implementation of 1 reads or writes changed: compatible with 1.
# BROKER_CONTRACT_VERSION (2) is imported from `tools.broker_contract`, its one
# literal (Job 04A), which a release build reads to record in MANIFEST.json.
# The oldest contract this release's writes stay correct for.
BROKER_CONTRACT_COMPATIBLE = 1
CONTRACT_FILE = "broker-contract.json"
CONTRACT_SCHEMA = "baton.broker-root-contract/1"
ACCOUNT_PREFIXES = ("claude-", "codex-")

MAX_SOURCE_BYTES = 1048576
MAX_RESPONSE_BYTES = 65536
_PRIVATE = 0o077


class BrokerRefusal(Exception):
    """A broker outcome; its text names no path, token or response body."""


class ContractRefusal(BrokerRefusal):
    """The broker root follows a contract this release does not implement; nothing was written."""


class LoginInUse(BrokerRefusal):
    """A delivery that would refresh a login another live lease holds (owner ruling 2026-12-24). `holders` is
    `[{"holder", "attempt", "expires_at"}]`, each live lease that keeps the login from being refreshed now."""

    def __init__(self, account, holders):
        self.account, self.holders = account, holders
        super().__init__(f"login {account} is in use by " + ", ".join(holder_said(one) for one in holders)
                         + "; refreshing it now would revoke that token, so this delivery waits until it ends")


def holder_said(lease):
    """'attempt A' of one lease (never its path: no refusal names one), or 'an unattributed delivery'."""
    return f"attempt {lease['attempt']}" if lease.get("attempt") else "an unattributed delivery"


class TooShort(BrokerRefusal):
    """Job 0A9: a freshly refreshed access token that still does not outlive `required_seconds` of the delivery's
    minimum validity. `lifetime` is the seconds the refreshed token lives, `needed` that threshold; nothing is
    delivered."""

    def __init__(self, lifetime, needed):
        self.lifetime, self.needed = lifetime, needed
        super().__init__(f"the freshly refreshed access token lives {lifetime} seconds, less than the {needed} seconds "
                         f"this delivery needs; nothing was delivered")


class RefreshUncertain(BrokerRefusal):
    """The grant may have been spent: no answer was read (timeout, transport)."""


USER_AGENT = "baton-credential-broker/12"
RELOGIN = ("re-login the broker source: a refresh grant may have been spent without its "
           "answer being stored, so the stored refresh token may already be used; replace "
           "the source with a fresh login, then remove its .broker-inflight marker")


def _refuse(message):
    raise BrokerRefusal(message)


def _lock_path(place):
    return place + ".broker-lock"


def _inflight_path(place):
    return place + ".broker-inflight"


def _leases_path(place):
    return place + ".broker-leases"


# `access_only(..., holder=NO_LEASE)`: a read that delivers nothing (an operator's `account refresh`) takes no lease.
NO_LEASE = object()


def _read_leases(place, *, dir_fd=None):
    """{key: {"holder", "attempt", "expires_at"}} of one login, {} when none was ever taken. A lease file this broker
    cannot read is refused with its fix (it holds no secret: removing it only forgets who holds the login)."""
    try:
        handle = os.open(_leases_path(place), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
    except FileNotFoundError:
        return {}
    try:
        raw = os.read(handle, MAX_SOURCE_BYTES + 1)
    finally:
        os.close(handle)
    try:
        leases = json.loads(raw.decode("utf-8"))
        if type(leases) is not dict or not all(type(one) is dict and type(one.get("expires_at")) in (int, float)
                                               for one in leases.values()):
            raise ValueError("not a lease document")
    except (UnicodeError, ValueError, RecursionError):
        raise BrokerRefusal("the login's lease file " + os.path.basename(_leases_path(place)) + " cannot be read; once every "
                            "attempt delivered from this login has ended, remove it from the account directory (it records "
                            "only who holds the login) and retry") from None
    return leases


def _live(leases, now):
    """The leases still held: the token not expired and the holder's credential root still present."""
    return {key: one for key, one in leases.items()
            if one["expires_at"] > now and (not one.get("holder") or os.path.lexists(one["holder"]))}


def _write_leases(place, leases, *, dir_fd=None):
    if leases or _present(_leases_path(place), dir_fd=dir_fd):
        _write_source(_leases_path(place), leases, dir_fd=dir_fd)


# Job 06F: `dir_fd`, here and below, is the account directory (or broker root) `access_only` opened once; `place`
# is then a name in it, so no link moved meanwhile can lead any step to another directory.
def _mark_inflight(place, *, dir_fd=None):
    handle = os.open(_inflight_path(place), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)
    _fsync_parent(place, dir_fd)


def _clear_inflight(place, *, dir_fd=None):
    os.unlink(_inflight_path(place), dir_fd=dir_fd)
    _fsync_parent(place, dir_fd)


def _present(place, *, dir_fd=None):
    try:
        os.stat(place, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _fsync_parent(place, dir_fd):
    if dir_fd is None:
        _fsync_directory(os.path.dirname(place))
    else:
        os.fsync(dir_fd)


def _fsync_directory(directory):
    parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def _read_locked_source(place, *, dir_fd=None):
    try:
        handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError as failure:
        raise BrokerRefusal(f"the broker source could not be opened ({type(failure).__name__})") from None
    try:
        found = os.fstat(handle)
        if not stat.S_ISREG(found.st_mode) or found.st_uid != os.geteuid() or stat.S_IMODE(found.st_mode) & _PRIVATE:
            _refuse("the broker source must be an ordinary private file owned by this user")
        chunks = []
        total = 0
        while step := os.read(handle, MAX_SOURCE_BYTES + 1 - total):
            chunks.append(step)
            total += len(step)
            if total > MAX_SOURCE_BYTES:
                _refuse("the broker source exceeds 1048576 bytes")
        return b"".join(chunks)
    finally:
        os.close(handle)


def _write_source(place, document, *, dir_fd=None):
    """Atomic same-directory replacement at mode 0600; the old file is whole until rename."""
    payload = json.dumps(document, indent=2).encode("utf-8")
    directory = os.path.dirname(place)
    temporary = os.path.join(directory, "." + os.path.basename(place) + ".broker-" + os.urandom(8).hex())
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
    try:
        try:
            os.fchmod(handle, 0o600)
            view = memoryview(payload)
            while view:
                view = view[os.write(handle, view):]
            os.fsync(handle)
        finally:
            os.close(handle)
        os.replace(temporary, place, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        try:
            os.unlink(temporary, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        raise
    _fsync_parent(place, dir_fd)


def _unique(pairs):
    document = {}
    for key, value in pairs:
        if key in document:
            raise ValueError("duplicate member")
        document[key] = value
    return document


def _parse(raw):
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (UnicodeError, ValueError, RecursionError):
        raise BrokerRefusal("the broker source is not unambiguous UTF-8 JSON") from None
    if type(document) is not dict:
        _refuse("the broker source is one JSON object")
    return document


def _text(value, what):
    if type(value) is not str or not value or not value.isascii() or any(ord(one) < 0x21 or ord(one) == 0x7F for one in value):
        _refuse(f"the broker source {what} is not a usable token")
    return value


def _jwt_claim(token, name):
    try:
        body = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (IndexError, ValueError, TypeError):
        raise BrokerRefusal("the codex access token is not a readable JWT") from None
    value = claims.get(name) if type(claims) is dict else None
    if type(value) is not int or type(value) is bool:
        _refuse(f"the codex access token carries no integer {name} claim")
    return value


def _instant(text):
    if type(text) is not str:
        _refuse("the codex source last_refresh is not an instant")
    try:
        moment = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise BrokerRefusal("the codex source last_refresh is not an instant") from None
    if moment.tzinfo is None:
        _refuse("the codex source last_refresh carries no zone")
    return moment.timestamp()


def _rfc3339(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# -- the root contract -----------------------------------------------------------


def root_of_source(place):
    """The broker root of a source at <root>/<claude-*|codex-*>/<file>; None for any other layout."""
    account = os.path.dirname(place)
    if not os.path.basename(account).startswith(ACCOUNT_PREFIXES):
        return None
    return os.path.dirname(account)


def read_contract(root, *, dir_fd=None):
    """(version, compatible_with) of a root; (1, 1) when it has no contract file. Never writes."""
    try:
        handle = os.open(os.path.join(root, CONTRACT_FILE), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=dir_fd)
    except FileNotFoundError:
        return 1, 1
    except OSError as failure:
        raise ContractRefusal(f"the broker root contract file could not be opened ({type(failure).__name__})") from None
    try:
        raw = os.read(handle, 4097)
    finally:
        os.close(handle)
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique) if len(raw) <= 4096 else None
    except (UnicodeError, ValueError, RecursionError):
        document = None
    version = document.get("version") if type(document) is dict else None
    compatible = document.get("compatible_with") if type(document) is dict else None
    if (type(document) is not dict or document.get("schema") != CONTRACT_SCHEMA or type(version) is not int
            or type(compatible) is not int or not 1 <= compatible <= version):
        raise ContractRefusal("the broker root contract file is not a baton.broker-root-contract/1 document; "
                              "restore it from another instance's root or remove it only if every instance on "
                              "this root runs broker contract 1")
    return version, compatible


def _contract_fix(compatible):
    # 061 (review r4; owner ruling 2026-12-17): THE RULING, NOT AN UPGRADE COMMAND. This is read by a release
    # team's installed bundle, which has no checkout and no in-place upgrade; it used to print the source `deploy`.
    return (f"the broker root requires broker contract {compatible} or newer and this release implements "
            f"{BROKER_CONTRACT_VERSION}; nothing was read or written. The fix is a release whose broker contract is "
            f"at least {compatible}. No command upgrades a release installation in place (owner ruling 2026-12-17): "
            "a team moves to a later release by exporting its Jobs and loading them into a fresh installation of "
            "that release (`job export`, then `job load`; INSTALL.md, \"Move to a later release\"). Do "
            "not move or copy the instance directory to make the new one; its records hold absolute paths")


def check_contract(root, *, dir_fd=None):
    """Refuse a root written by a newer, incompatible contract; answer (version, compatible_with)."""
    version, compatible = read_contract(root, dir_fd=dir_fd)
    if compatible > BROKER_CONTRACT_VERSION:
        raise ContractRefusal(_contract_fix(compatible))
    return version, compatible


def stamp_contract(root, *, dir_fd=None):
    """Record this release's contract in the root before it writes a source there.

    Only ever raises `version` (and `compatible_with` to at least this release's
    floor); an incompatible root is refused and left untouched. Atomic 0600
    replacement under the root's own lock, so concurrent stampers serialize.
    """
    place = os.path.join(root, CONTRACT_FILE)
    lock = os.open(place + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        version, compatible = check_contract(root, dir_fd=dir_fd)
        absent = not _present(place, dir_fd=dir_fd)
        if absent or version < BROKER_CONTRACT_VERSION or compatible < BROKER_CONTRACT_COMPATIBLE:
            _write_source(place, {"schema": CONTRACT_SCHEMA, "version": max(version, BROKER_CONTRACT_VERSION),
                                  "compatible_with": max(compatible, BROKER_CONTRACT_COMPATIBLE)}, dir_fd=dir_fd)
    finally:
        os.close(lock)


# -- provider shapes -----------------------------------------------------------


class _Claude:
    """`.credentials.json`: claudeAiOauth{accessToken, refreshToken, expiresAt (ms), scopes}.

    The derivative is exactly the dedicated-worker shape Claude workers already
    run on (01K): accessToken, expiresAt and scopes, with no refresh token.
    """

    @staticmethod
    def oauth(document):
        oauth = document.get("claudeAiOauth")
        if type(oauth) is not dict:
            _refuse("the claude broker source carries no claudeAiOauth login")
        _text(oauth.get("accessToken"), "access token")
        _text(oauth.get("refreshToken"), "refresh token")
        if type(oauth.get("expiresAt")) is not int or type(oauth.get("expiresAt")) is bool:
            _refuse("the claude broker source carries no integer expiresAt")
        scopes = oauth.get("scopes")
        if type(scopes) is not list or not scopes or any(type(one) is not str for one in scopes):
            _refuse("the claude broker source carries no scopes")
        return oauth

    @classmethod
    def remaining(cls, document, now):
        return cls.expires_at(document) - now

    @classmethod
    def expires_at(cls, document):
        """When the delivered access token itself stops working (a lease's end)."""
        return cls.oauth(document)["expiresAt"] / 1000

    @classmethod
    def refresh_token(cls, document):
        return cls.oauth(document)["refreshToken"]

    @classmethod
    def request_scope(cls, document):
        # Claude Code's own refresh names the stored scopes, space-separated.
        return " ".join(cls.oauth(document)["scopes"])

    @classmethod
    def with_refresh_token(cls, document, token):
        return dict(document, claudeAiOauth=dict(cls.oauth(document), refreshToken=token))

    @classmethod
    def rotated(cls, document, answer, now):
        oauth = dict(cls.oauth(document))
        oauth["accessToken"] = _text(answer.get("access_token"), "refreshed access token")
        # A provider that does not rotate keeps the old refresh token valid.
        if answer.get("refresh_token") is not None:
            oauth["refreshToken"] = _text(answer["refresh_token"], "refreshed refresh token")
        lifetime = answer.get("expires_in")
        if type(lifetime) is not int or type(lifetime) is bool or lifetime <= 0:
            _refuse("the claude refresh answer carries no positive expires_in")
        oauth["expiresAt"] = int((now + lifetime) * 1000)
        if type(answer.get("scope")) is str and answer["scope"].split():
            oauth["scopes"] = answer["scope"].split()
        return dict(document, claudeAiOauth=oauth)

    @classmethod
    def derivative(cls, document):
        oauth = cls.oauth(document)
        return {"claudeAiOauth": {"accessToken": oauth["accessToken"], "expiresAt": oauth["expiresAt"],
                                  "scopes": list(oauth["scopes"])}}


class _Codex:
    """`auth.json`: tokens{id_token, access_token, refresh_token, account_id}, last_refresh.

    Codex's token record requires a `refresh_token` member, so the derivative
    keeps the member and empties it. `last_refresh` is the broker's own, so the
    CLI's age-based refresh never fires while a worker holds the derivative.
    """

    @staticmethod
    def tokens(document):
        tokens = document.get("tokens")
        if type(tokens) is not dict:
            _refuse("the codex broker source carries no ChatGPT tokens")
        _text(tokens.get("access_token"), "access token")
        _text(tokens.get("refresh_token"), "refresh token")
        _text(tokens.get("id_token"), "id token")
        return tokens

    @classmethod
    def remaining(cls, document, now):
        expiry = cls.expires_at(document) - now
        age_limit = _instant(document.get("last_refresh")) + CODEX_REFRESH_AGE_SECONDS - now
        return min(expiry, age_limit)

    @classmethod
    def expires_at(cls, document):
        """When the delivered access token itself stops working (its JWT `exp`), not the broker's earlier age-based
        refresh deadline: a holder keeps using its token past that deadline, so its lease does too."""
        return _jwt_claim(cls.tokens(document)["access_token"], "exp")

    @classmethod
    def refresh_token(cls, document):
        return cls.tokens(document)["refresh_token"]

    @staticmethod
    def request_scope(document):
        # The codex refresh that works today sends no scope; keep it unchanged.
        return None

    @classmethod
    def with_refresh_token(cls, document, token):
        return dict(document, tokens=dict(cls.tokens(document), refresh_token=token))

    @classmethod
    def rotated(cls, document, answer, now):
        tokens = dict(cls.tokens(document))
        tokens["access_token"] = _text(answer.get("access_token"), "refreshed access token")
        if answer.get("id_token") is not None:
            tokens["id_token"] = _text(answer["id_token"], "refreshed id token")
        if answer.get("refresh_token") is not None:
            tokens["refresh_token"] = _text(answer["refresh_token"], "refreshed refresh token")
        return dict(document, tokens=tokens, last_refresh=_rfc3339(now))

    @classmethod
    def derivative(cls, document):
        tokens = dict(cls.tokens(document), refresh_token="")
        return dict(document, tokens=tokens)


_SHAPES = {CLAUDE_FORMAT: _Claude, CODEX_FORMAT: _Codex}


# -- the refresh capability ------------------------------------------------------


class HttpRefresher:
    """The production refresh: one standard OAuth 2.0 refresh_token grant.

    The token endpoint and client id are the operator's registry entry, not
    constants of this module. Called only by the broker, under the source lock.
    """

    def __init__(self, *, timeout=30, opener=None):
        self.timeout = timeout
        self.opener = opener or urllib.request.urlopen

    def __call__(self, *, token_endpoint, client_id, refresh_token, scope=None):
        try:
            from tools import user_credentials
        except ImportError:                                # run as a script
            import user_credentials
        if isinstance(user_credentials.examine("endpoint", token_endpoint, "a broker token endpoint"), user_credentials.Hold):
            # Job 06F round 5 (class A): examined by the one examination, so one that does not parse is refused here
            # instead of raising in the request below.
            _refuse("a broker token endpoint is an https URL")
        fields = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id}
        if scope is not None:
            fields["scope"] = scope
        body = json.dumps(fields).encode("utf-8")
        # An explicit User-Agent: urllib's default "Python-urllib/x.y" is refused
        # (403) by bot filtering in front of the Claude token endpoint.
        request = urllib.request.Request(token_endpoint, data=body, method="POST",
                                         headers={"Content-Type": "application/json", "Accept": "application/json",
                                                  "User-Agent": USER_AGENT})
        try:
            with self.opener(request, timeout=self.timeout) as answer:
                raw = answer.read(MAX_RESPONSE_BYTES + 1)
        except OSError as failure:
            status = getattr(failure, "code", None)
            if type(status) is int and 400 <= status <= 499:
                # A provider-authored rejection (invalid_grant/invalid_client,
                # 429, ...): the grant was not spent.
                raise BrokerRefusal(f"the account refresh was rejected ({type(failure).__name__}, status {status}); "
                                    f"the stored login was kept: re-check with `baton-v12-stack account refresh <account> "
                                    f"--instance <instance.json> --request-id <new-uuid>`, and if it is refused again, "
                                    f"`baton-v12-stack account login <account> --instance <instance.json>`") from None
            if type(status) is int:
                # 5xx and any other status may follow a committed rotation.
                raise RefreshUncertain(f"the account refresh failed without a definite answer (status {status})") from None
            raise RefreshUncertain(f"the account refresh got no answer ({type(failure).__name__})") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RefreshUncertain("the account refresh answer is too large")
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            raise RefreshUncertain("the account refresh answer is not JSON") from None
        if type(document) is not dict:
            raise RefreshUncertain("the account refresh answer is not one JSON object")
        return document


# -- the broker -------------------------------------------------------------------


def access_only(place, *, format, min_validity_seconds, refresher, token_endpoint, client_id, clock=None, root=None,
                proved=None, holder=NO_LEASE, peek=False):
    """The access-only derivative of ONE account's source, refreshing it first if needed.

    Under an exclusive lock on the source's sibling lock file: re-read the
    source, refresh it when the access token would not outlive
    `min_validity_seconds + MIN_REFRESH_MARGIN_SECONDS`, write the rotated
    source back atomically at 0600, and return the derivative's bytes. The
    returned document never carries a refresh token.

    CRASH SAFETY. Only a provider-authored 4xx rejection (HttpRefresher's
    plain BrokerRefusal) is definite and clears the marker; 5xx, other
    statuses and transport failures are RefreshUncertain. A durable `.broker-inflight` marker brackets each grant. The
    newest refresh token is stored before the rest of the answer is validated;
    a grant whose answer could not be stored (crash, timeout, unreadable or
    unusable answer) leaves the marker, and every later delivery refuses with
    RELOGIN until the operator replaces the source and removes the marker.

    THE ROOT CONTRACT (Job 049). `root` is the instance registry's named
    broker root, else the root of a <root>/<account>/<file> source. A root
    whose contract this release does not implement is refused before the
    source is opened; a refresh stamps this release's contract first.

    ONE OPEN (Job 06F). The broker root and the account directory in it are
    opened once, and the contract, lock, marker, source and every write go
    through those descriptors, so a path that leads elsewhere a moment later
    changes nothing. `proved`, when given, is asked with the two directories
    actually opened (each a descriptor, or the `OSError` its open raised; the
    root None when there is none) before the contract is read or anything in
    the account directory is read or created; it examines them and may refuse.

    THE LEASE (owner ruling 2026-12-24). `holder` is the credential root the
    derivative is delivered into (None: a delivery that names none, leased
    until its token expires); `NO_LEASE` only for a read that delivers
    nothing. A refresh is refused with `LoginInUse` while another live lease
    exists; every delivery records its own lease. `peek` answers that decision
    (the live holders a delivery would wait for now, [] when none) and does
    nothing else (`in_use`).
    """
    clock = (lambda: time.time()) if clock is None else clock
    root = root_of_source(place) if root is None else root
    directory, name = os.path.split(place)
    opened = []

    def hold(path, dir_fd=None):
        opened.append(os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=dir_fd))
        return opened[-1]

    try:
        root_fd = account_fd = failed = None
        try:
            root_fd = None if root is None else hold(root)
            within = root is not None and os.path.dirname(directory) == os.fspath(root)
            account_fd = hold(os.path.basename(directory), root_fd) if within else hold(directory)
        except OSError as failure:
            # A root that could not be opened has no account directory either: the failure stands for both.
            failed = failure
        # Round 3 (C-b): the directories actually opened are proven BEFORE the root's contract is asked, so a root
        # put in place of the admitted one is the hold it is, whatever its contract says.
        if proved is not None:
            proved(failed if root is not None and root_fd is None else root_fd, failed if account_fd is None else account_fd)
        if failed is not None:
            raise failed
        if root_fd is not None:
            check_contract(".", dir_fd=root_fd)
        return _derived(name, account_fd, root_fd, format=format, min_validity_seconds=min_validity_seconds, refresher=refresher,
                        token_endpoint=token_endpoint, client_id=client_id, clock=clock, holder=holder, peek=peek)
    finally:
        for handle in opened:
            os.close(handle)


def _derived(place, dir_fd, root_fd, *, format, min_validity_seconds, refresher, token_endpoint, client_id, clock,
             holder=NO_LEASE, peek=False):
    """`access_only` of the source named `place` in the account directory held open as `dir_fd`."""
    shape = _SHAPES.get(format)
    if shape is None:
        _refuse("unsupported broker credential format")
    if type(min_validity_seconds) is not int or min_validity_seconds <= 0:
        _refuse("a broker minimum validity is a positive whole number of seconds")
    if peek:
        # READ-ONLY (owner, round 4): an existing lock is shared, and a login never delivered from has no lock and no
        # lease, so nothing is created here.
        try:
            lock = os.open(_lock_path(place), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
        except FileNotFoundError:
            return []
    else:
        lock = os.open(_lock_path(place), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
    try:
        fcntl.flock(lock, fcntl.LOCK_SH if peek else fcntl.LOCK_EX)
        if _present(_inflight_path(place), dir_fd=dir_fd):
            # A previous refresh ended between the grant and storing its answer.
            _refuse(RELOGIN)
        document = _parse(_read_locked_source(place, dir_fd=dir_fd))
        now = clock()
        # A peek names the asking holder (or none) only to leave its own lease out; it takes none.
        key = (holder if holder is not NO_LEASE else None) if peek else (
            None if holder is NO_LEASE else (holder or "unattributed-" + os.urandom(8).hex()))
        leases = _live(_read_leases(place, dir_fd=dir_fd), now)
        # THE ONE DECISION (owner ruling 2026-12-24): a refresh is due, and the live holders other than this one that
        # it would revoke. `peek` (`in_use`) answers it; a delivery acts on it.
        needed = required_seconds(min_validity_seconds)
        due = shape.remaining(document, now) < needed
        blocking = [one for name, one in sorted(leases.items()) if name != key] if due else []
        if peek:
            return blocking
        if blocking:
            # A refresh would revoke the token a live holder is using. Wait, never revoke.
            raise LoginInUse(_account_of(place, dir_fd), blocking)
        if due:
            # THE GRANT SPENDS THE STORED REFRESH TOKEN. The marker is durable
            # before the request and cleared only once the newest refresh token
            # is durable (or the provider definitely refused), so a crash in
            # between ends in RELOGIN instead of a reuse revocation.
            if root_fd is not None:
                try:
                    stamp_contract(".", dir_fd=root_fd)
                except OSError as failure:
                    raise BrokerRefusal(f"the broker root contract could not be recorded ({type(failure).__name__}); "
                                        f"nothing was refreshed") from None
            _mark_inflight(place, dir_fd=dir_fd)
            try:
                answer = refresher(token_endpoint=token_endpoint, client_id=client_id,
                                   refresh_token=shape.refresh_token(document), scope=shape.request_scope(document))
            except RefreshUncertain:
                raise BrokerRefusal(RELOGIN) from None
            except BrokerRefusal:
                _clear_inflight(place, dir_fd=dir_fd)
                raise
            # STORE THE NEWEST REFRESH TOKEN FIRST, before any validation of the
            # rest of the answer can refuse.
            if type(answer) is not dict:
                # Not an answer this broker can store: the grant may be spent.
                raise BrokerRefusal(RELOGIN)
            rotated_token = answer.get("refresh_token")
            if rotated_token is not None:
                try:
                    _text(rotated_token, "refreshed refresh token")
                except BrokerRefusal:
                    # Unusable rotation: the stored token may be spent.
                    raise BrokerRefusal(RELOGIN) from None
                document = shape.with_refresh_token(document, rotated_token)
                _write_source(place, document, dir_fd=dir_fd)
            _clear_inflight(place, dir_fd=dir_fd)
            now = clock()
            document = shape.rotated(document, answer, now)
            _write_source(place, document, dir_fd=dir_fd)
            if shape.remaining(document, now) < needed:
                raise TooShort(int(shape.remaining(document, now)), needed)
        derivative = shape.derivative(document)
        if key is not None:
            # THE LEASE IS RECORDED BEFORE THE DERIVATIVE LEAVES THIS LOCK, so no later refresh can miss it.
            leases[key] = dict(holder=holder or None, attempt=os.path.basename(holder) if holder else None,
                               expires_at=int(shape.expires_at(document)))
        _write_leases(place, leases, dir_fd=dir_fd)
    finally:
        os.close(lock)
    return json.dumps(derivative, indent=2).encode("utf-8")


def _account_of(place, dir_fd):
    """The account directory's name, for what a refusal says (`place` is a name in the directory `dir_fd` holds)."""
    directory = os.path.dirname(place)
    if directory:
        return os.path.basename(directory)
    try:
        return os.path.basename(os.readlink(f"/proc/self/fd/{dir_fd}")) if dir_fd is not None else "the login"
    except OSError:
        return "the login"


def in_use(place, *, format, min_validity_seconds, token_endpoint, client_id, root=None, clock=None, holder=None,
           proved=None):
    """Owner ruling 2026-12-24: the live leases a delivery from this login into `holder` (the credential root the
    asking attempt delivers into; its own surviving lease, e.g. after a crash before its runtime started, never blocks
    it) would wait for NOW: a refresh is due and another holder's token is live. [] when it could go ahead. The
    broker's own decision (`access_only(peek=True)`: the same opened directories, the caller's `proved` directory
    proof, the contract, marker, shared lock and source read), and READ-ONLY: it creates and writes nothing. Read
    for the admission gate, so a waiting attempt is shown before its delivery is tried; the delivery decides again
    under the exclusive lock. A login this read refuses answers [] (the delivery then says what is wrong)."""
    try:
        return access_only(place, format=format, min_validity_seconds=min_validity_seconds, refresher=None,
                           token_endpoint=token_endpoint, client_id=client_id, clock=clock, root=root, peek=True,
                           holder=holder or NO_LEASE, proved=proved)
    except Exception:                                    # noqa: BLE001 - the delivery itself says what is wrong
        return []
