"""Job 049: each provider account has exactly ONE refresh-capable login, in the broker root.

Several instances on one machine share one broker root and its accounts. A
second copy of an account's login anywhere else is a second refresher: the
first refresh on either side spends the token the other still holds, and the
provider revokes the family. This module finds such copies in a NARROW, FIXED
set of known locations and answers each with the copy's path and the exact fix.
It never crawls a home directory and never prints a credential value.

KNOWN LOCATIONS. The instances root is `~/baton-instances` (BATON_INSTANCES_ROOT
overrides it), resolved and validated once by `tools.instance_name`. Its
instance directories are its immediate, non-symlink subdirectories `I`; an
instance named explicitly (`--instance`) is added even when it lives elsewhere.
Each location under `I` is reached by that module's one walk (Job 061, review
r3 N3), so the scan follows nothing a recipe may not: a location behind the
retired `current` link or a link named like a timestamp is NOT read, and is
reported as its own fault instead of passing for clean. For each:

  registries   every `credential_sources` registry named by a worker of
               `I/instance/deployment.json`, and `I/config/credential-sources.json`
  loose copies `I/config/{auth.json,.credentials.json}` and
               `I/config/*/{auth.json,.credentials.json}`
  worker homes `<credential_home>/credentials/*/*` and
               `<provider_home_root>/*/*/{auth.json,.credentials.json}`, both named
               by the same deployment's workers

FAULTS.
  second root  a registry names a brokered source outside the shared root for
               an account the shared root also holds (same account directory
               name, same Codex account_id, or the same refresh token), or a
               registry names a plain (unbrokered) provider login file
  copy         a file in a loose-copy or worker-home location that can refresh
               (it carries a non-empty refresh token); access-only derivatives
               carry none and are never faults. A worker-home copy's fix is
               "after the attempt has ended, rm -- <path>"; a credential slot
               says whether its attempt is still live, from the manager's
               read-only `credential-state/<attempt>.json` lifecycle record
  not followed a known location that leads through a retired name, or an
               instances root that is not valid; nothing behind it was read
"""

import glob
import json
import os
import shlex
from pathlib import Path

try:
    from . import credential_broker, instance_name, user_credentials
except ImportError:                                        # run as a script
    import credential_broker
    import instance_name
    import user_credentials

__all__ = ["INSTANCES_ROOT_ENV", "Fault", "custody_faults", "instance_registries", "instances_root", "refresh_capable"]

INSTANCES_ROOT_ENV = "BATON_INSTANCES_ROOT"
DEFAULT_INSTANCES_ROOT = "~/baton-instances"
FILES = (".credentials.json", "auth.json")
MAX_BYTES = 1048576


class Fault:
    """One copy: where it is, what it is, and the command that removes it."""

    def __init__(self, path, kind, detail, fix):
        self.path, self.kind, self.detail, self.fix = str(path), kind, detail, fix

    def __str__(self):
        return f"{self.kind}: {self.path}: {self.detail}; fix: {self.fix}"


def instances_root():
    """The validated real instances root (`instance_name.instances_root`); raises its Refusal for one that is not."""
    return Path(instance_name.instances_root())


def _json(path):
    """A small JSON document read without following a final symlink; None when unreadable."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        raw = os.read(handle, MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(handle)
    if len(raw) > MAX_BYTES:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        return None


def _login_identity(document):
    """(provider, refresh token, account id) of a provider login document; refresh None when it cannot refresh."""
    if type(document) is not dict:
        return None
    oauth = document.get("claudeAiOauth")
    if type(oauth) is dict:
        token = oauth.get("refreshToken")
        return "claude", token if type(token) is str and token else None, None
    tokens = document.get("tokens")
    if type(tokens) is dict:
        token = tokens.get("refresh_token")
        account = tokens.get("account_id")
        return "codex", token if type(token) is str and token else None, account if type(account) is str and account else None
    return None


def refresh_capable(path):
    """The provider of a refresh-capable login at `path`, else None. Never returns a token."""
    identity = _login_identity(_json(path))
    return identity[0] if identity and identity[1] else None


def _deployment_of(instance_dir, unfollowed):
    # 04S: a release team's destination holds its deployment directly
    # (`I/deployment.json`); an installation under `I/instance/` is read first.
    for parts in (("instance", "deployment.json"), ("deployment.json",)):
        place, met = instance_name.inside(instance_dir, parts)
        if place is None:
            unfollowed.add(met)
            continue
        document = _json(place)
        if type(document) is dict:
            return document
    return None


def _workers(deployment):
    workers = deployment.get("workers") if deployment else None
    return [one.get("deployment") for one in workers or () if type(one) is dict and type(one.get("deployment")) is dict]


def instance_registries(instance_json):
    """The credential-source registries named by one instance's deployment (via its instance.json)."""
    document = _json(instance_json)
    deployment = _json(document["deployment"]) if type(document) is dict and type(document.get("deployment")) is str else None
    return sorted({one["credential_sources"] for one in _workers(deployment if type(deployment) is dict else None)
                   if type(one.get("credential_sources")) is str})


def _instance_dirs(root, extra, unfollowed):
    """The real instance directories: the immediate real subdirectories of real `root` (None: none), and each
    `extra` one by its real path. 061 N3: neither is reached through a retired link."""
    found = []
    try:
        found = sorted(str(one) for one in Path(root).iterdir() if one.is_dir() and not one.is_symlink()) if root else []
    except OSError:
        pass
    for one in extra:
        real = instance_name.real_directory(os.path.join(os.getcwd(), one)) if one else None
        if one and real is None:
            unfollowed.add(str(one))
        elif one and real not in found:
            found.append(real)
    return found


def _locations(instance_dir, unfollowed):
    """(registries, copy candidates) of one instance directory; fixed globs only."""
    deployment = _deployment_of(instance_dir, unfollowed)
    workers = _workers(deployment)
    registries = {one["credential_sources"] for one in workers if type(one.get("credential_sources")) is str}
    config, met = instance_name.inside(instance_dir, ("config",))
    candidates = []
    homes = {}
    if config is None:
        unfollowed.add(met)
    else:
        if os.path.isfile(os.path.join(config, "credential-sources.json")):
            registries.add(os.path.join(config, "credential-sources.json"))
        try:
            below = sorted(os.listdir(config))
        except OSError:
            below = []
        for name in FILES:
            candidates.append(os.path.join(config, name))
            for entry in below:
                # A real directory is scanned whatever its name; only a link is something to follow or not.
                under = os.path.join(config, entry)
                place, met = (instance_name.inside(config, (entry, name)) if os.path.islink(under)
                              else instance_name.inside(under, (name,)))
                if place is None:
                    unfollowed.add(met)
                else:
                    candidates.append(place)
    for worker in workers:
        if type(worker.get("credential_home")) is str:
            for one in glob.glob(os.path.join(glob.escape(worker["credential_home"]), "credentials", "*", "*")):
                candidates.append(one)
                homes[one] = ("slot", worker["credential_home"])
        if type(worker.get("provider_home_root")) is str:
            for name in FILES:
                for one in glob.glob(os.path.join(glob.escape(worker["provider_home_root"]), "*", "*", name)):
                    candidates.append(one)
                    homes[one] = ("home", None)
    return (sorted(registries), sorted(set(one for one in candidates if os.path.isfile(one) and not os.path.islink(one))),
            homes)


def _slot_live(path, credential_home):
    """Whether a credential slot's attempt still holds its delivery, read-only.

    The manager keeps `<credential_home>/credential-state/<attempt>.json` from
    materialization until proved teardown, with `lifecycle_state` live or
    adopted while the attempt holds the delivery. Only that one small JSON
    document is read; no store is opened. None when it cannot be told.
    """
    attempt = os.path.basename(os.path.dirname(path))
    record = os.path.join(credential_home, "credential-state", attempt + ".json")
    if not os.path.lexists(record):
        return False
    document = _json(record)
    state = document.get("lifecycle_state") if type(document) is dict else None
    if state in ("live", "adopted"):
        return True
    return False if state == "torn-down" else None


def _shared_accounts(root):
    """Per account directory of the shared root: its name, refresh token and Codex account id."""
    accounts = {}
    try:
        entries = sorted(one for one in Path(root).iterdir() if one.is_dir() and not one.is_symlink()
                         and one.name.startswith(credential_broker.ACCOUNT_PREFIXES))
    except OSError:
        return accounts
    for entry in entries:
        for name in FILES:
            identity = _login_identity(_json(entry / name))
            if identity:
                accounts[entry.name] = identity
    return accounts


def _registry_entries(place):
    document = _json(place)
    sources = document.get("sources") if type(document) is dict else None
    return [one for one in sources or () if type(one) is dict and type(one.get("path")) is str]


def _same_account(name, identity, accounts):
    if name in accounts:
        return name
    if identity:
        for account, (provider, token, account_id) in accounts.items():
            if identity[0] == provider and ((identity[1] and identity[1] == token) or (identity[2] and identity[2] == account_id)):
                return account
    return None


def custody_faults(root, *, instances=None, extra_instances=()):
    """Every second copy of a shared-root account found in the known locations (see the module text)."""
    root = os.path.realpath(str(root))                  # 06I: never `~`-expanded; callers pass a full root
    accounts = _shared_accounts(root)
    faults, seen, unfollowed = [], set(), set()
    try:
        homes_root = str(instances_root()) if instances is None else instance_name.real_directory(os.path.join(os.getcwd(), str(instances)))
        if homes_root is None:
            unfollowed.add(str(instances))
    except instance_name.Refusal as refusal:
        homes_root = None
        faults.append(Fault(os.environ.get(INSTANCES_ROOT_ENV) or DEFAULT_INSTANCES_ROOT, "not followed",
                            refusal.why + " Its instances were NOT scanned",
                            "; ".join(text + ": " + line for text, line in refusal.printed())))
    for instance_dir in _instance_dirs(homes_root, extra_instances, unfollowed):
        registries, candidates, homes = _locations(instance_dir, unfollowed)
        for registry in registries:
            for entry in _registry_entries(registry):
                path = entry["path"]
                real = os.path.realpath(path)
                if real.startswith(root.rstrip("/") + "/") or real in seen:
                    continue
                identity = _login_identity(_json(path))
                brokered = entry.get("format") in credential_broker.BROKER_FORMATS
                account = _same_account(os.path.basename(os.path.dirname(path)), identity, accounts) if brokered else None
                if brokered and account:
                    seen.add(real)
                    target = os.path.join(root, account, os.path.basename(path))
                    faults.append(Fault(path, "second root",
                                        f"registry {registry} names account {account} outside the shared broker "
                                        f"root {root}, so it has two refreshers",
                                        f"in {registry} set \"broker_root\": \"{root}\" and \"path\": \"{target}\", "
                                        f"then rm -- {path}"))
                elif not brokered and os.path.basename(path) in FILES and identity and identity[1]:
                    seen.add(real)
                    label = os.path.basename(os.path.dirname(path))
                    account = label if label.startswith(identity[0] + "-") else f"{identity[0]}-{label.lstrip('.') or 'account'}"
                    faults.append(Fault(path, "second root",
                                        f"registry {registry} names a refresh-capable {identity[0]} login as a "
                                        f"plain source, so its workers can refresh it",
                                        f"remove that entry from {registry} and rm -- {path}; then "
                                        f"`baton-v12-stack account add {account} --instance <instance.json> "
                                        f"--request-id <new-uuid>` logs it in under {root} and registers it brokered"))
        for candidate in candidates:
            real = os.path.realpath(candidate)
            if real.startswith(root.rstrip("/") + "/") or real in seen:
                continue
            provider = refresh_capable(candidate)
            if provider:
                seen.add(real)
                detail = (f"a refresh-capable {provider} login inside instance {instance_dir}; only the "
                          f"broker root {root} may hold one")
                fix = f"rm -- {candidate}"
                where = homes.get(candidate)
                if where:
                    live = _slot_live(candidate, where[1]) if where[0] == "slot" else None
                    detail += ("; its attempt is STILL LIVE (credential lifecycle open)" if live
                               else "; its attempt has ended (no open credential lifecycle)" if live is False
                               else "; whether its attempt has ended is not recorded here")
                    fix = f"after the attempt has ended, rm -- {candidate}"
                faults.append(Fault(candidate, "copy", detail, fix))
    for met in sorted(unfollowed):
        # 061 N3: NOT FOLLOWED AND NOT CLEAN. What is behind a retired name was not read, so it is not reported
        # as free of copies; the installation there is scanned at its real directory.
        faults.append(Fault(met, "not followed",
                            "this known location leads through a retired name (`current` or a timestamp), which "
                            "nothing follows (061), so what is behind it was NOT scanned for copies",
                            "once nothing uses this path, remove it: rm -- " + shlex.quote(met)))
    return faults
