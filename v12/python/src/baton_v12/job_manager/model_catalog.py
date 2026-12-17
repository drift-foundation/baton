"""SCH-3b/SCH-3c: the model catalog, a versioned data file (`model-catalog.json`).

It maps a worker's selected model to its identity (vendor, family) and its
cost tier. Adding a model or a tier is an edit of the data file, never of this
code. A worker's identity is resolved when its pool is activated and frozen in
that pool generation, so an edit takes effect at the next activation and never
rewrites a recorded one.

Matching: each entry's `pattern` is a glob tried in order against the worker's
`--model` with any trailing `[...]` suffix stripped (`claude-fable-5[1m]` is
`claude-fable-5`); the first match wins. An unmatched model has no identity
(ranked as the same as any author) and no tier.

05Q (owner 2026-12-16): A WORKER IS A MODEL AT A REASONING LEVEL. A worker
may name a level (`--reasoning-level`). Which levels a model supports, and
the provider's default, are IMMUTABLE PROVIDER/MODEL FACTS: the release
catalog's version-specific `levels` list, matched on the worker's provider
and model (never on a family an overlay could relabel). An omitted level IS
the provider's default for that model VERSION (shown `default` when the
release lists no levels for the model, which then accepts none). The pair is
spelled `model@level`. THE TIER FOLLOWS THE ACTUAL LEVEL (owner 2026-12-16,
round 3): "default" only means "resolve this model version's default level,
then look up model@that-level"; no pattern keys on `default` (refused on
load). The tier comes only from a catalog entry placing the pair, NEVER
from the level's rank or the model's version: a pattern
`MODEL-GLOB@LEVEL-GLOB` places the pairs both globs match, and a pattern
without `@` places the model at EVERY level (also a level the release does
not know). A pair no entry places is UNTIERED (shown with the overlay entry
that places it); an entry may carry `"tier": null` to give a model its
identity and no tier. Tiers are non-negative ordered integers with no fixed
maximum; tier 0 is reserved (an overlay may define it; used only when
explicitly asked). `start_tier` is the tier a Run starts at unless asked
otherwise: the release's is its everyday tier, an instance overlay may set
its own; it must be a tier the merged catalog places. `version` names the release catalog's tier
scale: a tier is only meaningful with the version it was recorded under.
"""
import fnmatch
import json
import os
import re
import shlex
import sys

SCHEMA = "baton.v12.model-catalog/1"
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model-catalog.json")
# SCH-3b's order of identity attributes, most to least distinguishing.
ORDER = ("vendor", "family", "model", "account", "worker")
_SUFFIX = re.compile(r"\[[^\]]*\]$")
_LEVEL = re.compile(r"[a-z][a-z0-9-]{0,31}")
# 05Q: how a pair is spelled when the release lists no levels for the model.
DEFAULT_LEVEL = "default"
# 05Q: the tier scale a record carries no version for: the rc.9 catalog
# (1 cheap and fast .. 4 premium), before the scale named its version.
LEGACY_VERSION = 1
# The tiers of that scale, for a pool generation that froze no catalog.
LEGACY_TIERS = (1, 2, 3, 4)
# The vendor rc.9 gave each provider: what a worker of a generation activated
# before 05C (no frozen identity) is compared by. A constant, so a
# reservation reads no catalog file for it (05Q review r2).
LEGACY_PROVIDER_VENDORS = {"claude": "anthropic", "codex": "openai"}
# 05C review R2: the instance-local overlay, relative to the instance's
# destination (beside deployment.json, never inside distro/).
OVERLAY = os.path.join("config", "model-catalog.json")
INSTANCE_FILE = "instance.json"


class CatalogRefusal(ValueError):
    pass


def overlay_path(destination):
    """An instance's own catalog overlay: outside its distro, so editing it
    never changes the installed runtime (05C review R2)."""
    return os.path.join(str(destination), OVERLAY)


def destination_of(configuration):
    """The instance destination a deployment configuration belongs to: the
    parent of its state root (`instance.layout`), or None."""
    root = configuration.get("state_root") if type(configuration) is dict else None
    return os.path.dirname(os.path.normpath(root)) if type(root) is str and root else None


def stack_command():
    """05Q (review r4): the installed command a fix names, as
    `tools.command_errors.installed_line` spells it: the running bundle's
    own executable when frozen, so a release user can run the line as
    printed; from source, the installed command's name."""
    frozen = bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")
    return shlex.quote(sys.executable) if frozen else "baton-v12-stack"


NO_SELECTOR = "Baton holds no instance path here"


def instance_line(words, selector, *, lacking=NO_SELECTOR):
    """05Q (review r4): one installed command line on an instance, quoted
    and runnable as printed when its selector (instance.json) is known.
    When it is not, NO PLACEHOLDER is printed: the line stops at
    `--instance` and the text says plainly that the complete command cannot
    be printed, why, and which path completes it."""
    command = stack_command() + " " + " ".join(words) + " --instance"
    if selector:
        return "`" + command + " " + shlex.quote(str(selector)) + "`"
    return ("`" + command + "` followed by the path of this instance's " + INSTANCE_FILE + " (no complete command can be "
            "printed: " + lacking + ")")


def overlay_place(destination=None, overlay=None):
    """The instance's catalog overlay as a fix names it: its path, or (no
    placeholder) where it is inside the instance's directory."""
    if overlay:
        return overlay
    return overlay_path(destination) if destination else OVERLAY + " inside this instance's directory"


def refresh_line(destination=None, *, selector=None):
    """05Q: the runnable command that re-derives an instance's pool after an
    overlay edit, quoted; the instance's own selector when it is known."""
    selector = selector or (os.path.join(str(destination), INSTANCE_FILE) if destination else None)
    return instance_line(["pool", "refresh"], selector)


def _overlay_destination(overlay):
    return os.path.dirname(os.path.dirname(overlay)) if type(overlay) is str else None


def load(path=None, *, overlay=None):
    """The catalog document, checked; a malformed file is a refusal naming it.

    With `overlay` (an instance's `config/model-catalog.json`), when that file
    exists its entries come first and replace release entries of the same
    pattern, so they override or extend the release catalog (tier, family,
    model, fitted_for, new models); its `kinds` and `start_tier`, when
    present, replace the release's. VENDOR IS NOT OVERRIDABLE (05C review
    round 2, owner-pinned): an overlay may not carry `providers`, and every
    entry that resolves a worker must name the vendor the release gives its
    provider (`resolve`). 05Q: nor `levels`, which are provider facts.
    """
    document = _read(path or FILE)
    if overlay is None or not os.path.lexists(overlay):
        _check_start(document, path or FILE, path or FILE)
        return document
    local = _read(overlay, release=False)
    destination = _overlay_destination(overlay)
    for key, why in (("providers", "a provider's vendor comes only from the release catalog (it decides required "
                                   "reviewer diversity)"),
                     ("levels", "the reasoning levels a model supports are provider facts shipped with the release "
                                "(05Q); an instance places pairs at tiers, it does not invent levels"),
                     ("version", "the tier scale's version is the release's")):
        if key in local:
            raise CatalogRefusal("the model catalog overlay " + overlay + " sets \"" + key + "\", but " + why + "; remove \""
                                 + key + "\" from " + overlay + ", then run " + refresh_line(destination))
    patterns = {entry["pattern"] for entry in local["models"]}
    merged = dict(document, models=local["models"] + [one for one in document["models"] if one["pattern"] not in patterns],
                  kinds=local.get("kinds", document.get("kinds", [])), overlay=overlay, overlay_patterns=sorted(patterns),
                  release=document)
    if "start_tier" in local:
        merged["start_tier"] = local["start_tier"]
    _check_start(merged, overlay if "start_tier" in local else path or FILE, overlay)
    return merged


def _check_start(merged, declared_in, place):
    """05Q: the effective start tier -- declared here or inherited from the
    release -- is a tier the MERGED catalog places a pair at (review r2: an
    overlay that re-places the release's start tier's pairs is refused, not
    left with a start no worker can have). `declared_in` is the file whose
    `start_tier` is in effect, `place` the file to correct."""
    tiers = placed_tiers(merged)
    if not tiers:
        # Review r3: a catalog that places no model at any tier can start
        # no Run and has no start tier to validate; it is refused, not kept.
        raise CatalogRefusal("the model catalog " + place + (" (with the release catalog)" if place != declared_in or
                                                              merged.get("overlay") else "")
                             + " places no model at any tier, so no Run could start; give at least one entry in "
                             + place + " an integer \"tier\" (e.g. the release's: \"tier\": 1)"
                             + (", then run " + refresh_line(_overlay_destination(place)) if place != FILE else ""))
    start = merged.get("start_tier", 1 if 1 in tiers else None)
    if type(start) is not int or start < 0 or start not in tiers:
        inherited = declared_in != place
        raise CatalogRefusal("the model catalog " + declared_in + (" sets start_tier " + json.dumps(start) if "start_tier" in merged
                                                                   else " names no start_tier")
                             + (", and with the overlay " + place + " that" if inherited else ", which") + " is not a tier "
                             "the catalog places a model at (" + ", ".join(str(one) for one in tiers) + "); set \"start_tier\" "
                             "to one of them in " + place + (", then run " + refresh_line(_overlay_destination(place))
                                                            if place != FILE else ""))


def for_instance(destination):
    """The catalog an instance resolves with: the release's plus its overlay."""
    return load(overlay=overlay_path(destination)) if destination else load()


def _read(place, release=True):
    try:
        with open(place, encoding="utf-8") as held:
            document = json.load(held)
    except (OSError, ValueError) as failure:
        raise CatalogRefusal("the model catalog " + place + " cannot be read (" + str(failure) + "); correct it, or restore the release's")
    if type(document) is not dict or document.get("schema") != SCHEMA or type(document.get("models")) is not list:
        raise CatalogRefusal("the model catalog " + place + " is not a " + SCHEMA + " document (it needs \"schema\": \""
                             + SCHEMA + "\" and a \"models\" list); correct it, or restore the release's")
    for entry in document["models"]:
        tier = entry.get("tier", 0) if type(entry) is dict else None
        if (type(entry) is not dict or type(entry.get("pattern")) is not str or type(entry.get("vendor")) is not str
                or type(entry.get("family")) is not str or "tier" not in entry
                or not (tier is None or (type(tier) is int and tier >= 0))
                or type(entry.get("fitted_for", [])) is not list):
            raise CatalogRefusal("the model catalog " + place + " has a malformed entry " + json.dumps(entry, sort_keys=True)
                                 + "; each entry names pattern, vendor, family, a tier (an integer from 0, or null for "
                                   "no tier) and an optional fitted_for list")
        model, at, level = entry["pattern"].rpartition("@")
        if at and not (model and level):
            raise CatalogRefusal("the model catalog " + place + " has entry pattern " + json.dumps(entry["pattern"])
                                 + ", which is not MODEL or MODEL@LEVEL (e.g. \"gpt-6.3-astra@high\"); correct it")
        if at and level == DEFAULT_LEVEL:
            raise CatalogRefusal("the model catalog " + place + " has entry pattern " + json.dumps(entry["pattern"])
                                 + ", but a tier follows the actual level and no pattern keys on \"default\": name the "
                                 "level itself (e.g. " + json.dumps(model + "@medium") + "), or " + json.dumps(model)
                                 + " to place the model at every level; correct it in " + place)
    if release:
        levels = document.get("levels", [])
        if type(levels) is not list or any(
                type(fact) is not dict or set(fact) != {"provider", "pattern", "values", "default"}
                or type(fact["provider"]) is not str or type(fact["pattern"]) is not str
                or type(fact["values"]) is not list or not fact["values"]
                or any(type(one) is not str or not _LEVEL.fullmatch(one) for one in fact["values"])
                or fact["default"] not in fact["values"] for fact in levels):
            raise CatalogRefusal("the model catalog " + place + " has a malformed \"levels\" list; each fact names "
                                 "provider, a model pattern, its level values and its default; restore the release's")
        if type(document.get("version", LEGACY_VERSION)) is not int:
            raise CatalogRefusal("the model catalog " + place + " has a non-integer version; restore the release's")
    return document


def model_name(requested_model):
    """The model a catalog pattern is matched against: `[...]` suffix stripped."""
    return _SUFFIX.sub("", requested_model.strip()) if type(requested_model) is str else None


def _parts(pattern):
    """`(model glob, level glob or None)` of one entry pattern (05Q)."""
    model, at, level = pattern.rpartition("@")
    return (model, level) if at else (pattern, None)


def entry_of(requested_model, catalog=None):
    """The entry giving a model its identity (vendor, family): the first
    whose model glob matches, whatever level it places."""
    name = model_name(requested_model)
    if not name:
        return None
    for entry in (catalog or load())["models"]:
        if fnmatch.fnmatchcase(name, _parts(entry["pattern"])[0]):
            return entry
    return None


def version(catalog=None):
    """05Q: the release catalog's tier-scale version (rc.9's is 1)."""
    catalog = catalog or load()
    return catalog.get("release", catalog).get("version", LEGACY_VERSION)


def capability(provider, requested_model, catalog=None):
    """05Q: the release's `{"values", "default"}` level fact for this
    provider's model, or None (the model takes no level). Version-specific:
    first fact whose provider and model glob match."""
    catalog = catalog or load()
    name = model_name(requested_model)
    if not name:
        return None
    for fact in catalog.get("release", catalog).get("levels") or []:
        if (provider is None or fact["provider"] == provider) and fnmatch.fnmatchcase(name, fact["pattern"]):
            return fact
    return None


def actual_level(provider, requested_model, level=None, catalog=None):
    """05Q: the level a worker actually runs at: its own, else this model
    version's default from the release's facts; None when the release
    lists no levels for the model (its default is not known)."""
    if level is not None:
        return level
    fact = capability(provider, requested_model, catalog)
    return fact["default"] if fact else None


def resolved_level(provider, requested_model, level=None, catalog=None):
    """05Q: `actual_level` as it is shown (`default` when not known)."""
    return actual_level(provider, requested_model, level, catalog) or DEFAULT_LEVEL


def pattern_of(provider, requested_model, level=None, catalog=None):
    """05Q: the overlay pattern that places exactly this worker's pair:
    `model@level`, or the bare model when its level is not known (no
    pattern keys on `default`)."""
    name = model_name(requested_model)
    actual = actual_level(provider, requested_model, level, catalog)
    return name + "@" + actual if name and actual else name


def pair(provider, requested_model, level=None, catalog=None):
    """05Q: `model@level`, the name a worker is shown and ranked by."""
    name = model_name(requested_model)
    return name + "@" + resolved_level(provider, requested_model, level, catalog) if name else None


def check_level(provider, requested_model, level, catalog=None, *, retry=None):
    """05Q: refuse a level the shipped facts do not list for this provider's
    model, naming the levels it supports; never asks a provider. `retry`
    maps a valid level (None: omit it) to the complete command to rerun."""
    if level is None:
        return None
    catalog = catalog or load()
    fact = capability(provider, requested_model, catalog)
    name = model_name(requested_model) or str(requested_model)
    if fact is None:
        raise CatalogRefusal("reasoning level " + repr(level) + " cannot be set for " + str(provider) + " model " + repr(name)
                             + ": the release catalog lists no reasoning levels for it, so only the provider's default "
                               "level is known; omit --reasoning-level" + (": " + retry(None) if retry else "")
                             + " (no other fix exists in this release)")
    if type(level) is not str or level not in fact["values"]:
        raise CatalogRefusal(str(provider) + " model " + repr(name) + " has no reasoning level " + repr(level) + "; it supports "
                             + ", ".join(fact["values"]) + " (default " + fact["default"] + "), so name one, e.g. "
                             + (retry(fact["default"]) if retry else "--reasoning-level " + fact["default"]))
    return level


def vendor_of_provider(provider, catalog=None):
    catalog = catalog or load()
    return catalog.get("release", catalog).get("providers", {}).get(provider) if type(provider) is str else None


def release_vendor(provider, requested_model, catalog=None):
    """The vendor the RELEASE catalog gives a worker: its provider's, else
    (an unmapped provider) the first release entry its model matches; None
    when the release knows neither. No overlay can change it."""
    release = (catalog or load()).get("release") or catalog or load()
    entry = entry_of(requested_model, release)
    return vendor_of_provider(provider, release) or (entry["vendor"] if entry else None)


def resolve(provider, requested_model, catalog=None):
    """The catalog entry for a worker, or None for an unknown model; refused
    when the entry names a vendor other than the release's for this worker
    (an overlay relabelling or a catch-all cannot move a worker across
    vendors, so required diversity cannot be weakened)."""
    catalog = catalog or load()
    entry = entry_of(requested_model, catalog)
    if entry is None:
        return None
    return _same_vendor(entry, provider, requested_model, catalog)


def _same_vendor(entry, provider, requested_model, catalog):
    vendor = release_vendor(provider, requested_model, catalog)
    if entry["vendor"] != vendor:
        overlaid = entry["pattern"] in catalog.get("overlay_patterns", ())
        place = catalog["overlay"] if overlaid else "the release catalog"
        raise CatalogRefusal("model catalog entry " + json.dumps(entry, sort_keys=True) + " in " + place + " gives model "
                             + repr(model_name(requested_model)) + " vendor " + repr(entry["vendor"]) + ", but its "
                             "provider " + repr(provider) + " is vendor " + repr(vendor) + " in the release catalog, "
                             "and vendor is not overridable; " + (
                                 "correct that entry's vendor to " + json.dumps(vendor) + " (or narrow its pattern so "
                                 "it does not match this model) in " + place + ", then run "
                                 + refresh_line(_overlay_destination(catalog.get("overlay"))) if overlaid else
                                 "name a model of vendor " + json.dumps(vendor) + " with --model when composing this "
                                 "worker (no command can be printed here: which model to use instead is the owner's "
                                 "choice, and this check does not hold the worker's other operands)"))
    return entry


def identity(provider, requested_model, account, worker_id, catalog=None, level=None, *, recompose=None):
    """A worker's SCH-3b identity. Vendor and family come from the catalog;
    an unmatched (or unselected) model leaves family and model unknown (None),
    and its vendor falls back to the release's vendor for it. 05Q: the model
    member is `model@level`, so one model at two levels is two identities;
    a level the shipped facts do not list is refused, known model or not."""
    catalog = catalog or load()
    check_level(provider, requested_model, level, catalog,
                retry=recompose or (lambda good: recompose_line(worker_id, requested_model, good)))
    entry = resolve(provider, requested_model, catalog)
    if entry is not None:
        resolve_pair(provider, requested_model, level, catalog)
    return {"vendor": entry["vendor"] if entry else release_vendor(provider, requested_model, catalog),
            "family": entry["family"] if entry else None,
            "model": pair(provider, requested_model, level, catalog) if entry else None,
            "account": account, "worker": worker_id}


ADDED_ROLES = ("implementation", "review")  # the roles `pool add-worker` composes


def recompose_line(worker_id, requested_model, level, *, destination=None, role=None, account=None, reported=None):
    """05Q: how to recompose a worker at a valid level (None: the provider's
    default). Review r3: a COMPLETE command pair (remove, then add again,
    every operand quoted) only when Baton holds every operand and the role
    is one `pool add-worker` composes; otherwise it says exactly which
    operand is unavailable, or that the role is composed another way, and
    prints no command with holes."""
    said = "--reasoning-level " + shlex.quote(level) if level else "no --reasoning-level"
    missing = [name for name, value in (("the instance selector (--instance)", destination), ("its role (--role)", role),
                                        ("its one account (--account)", account),
                                        ("its reported identity (--reported-identity)", reported)) if not value]
    if role and role not in ADDED_ROLES:
        return ("recompose this " + str(role) + " worker with " + said + " (no complete command can be printed: `baton-v12-stack "
                "pool add-worker` composes only " + " and ".join(ADDED_ROLES) + " workers, and a " + str(role) + " worker "
                "is composed with `baton-v12-stack pool compose-worker`, whose operands its document does not record; run "
                "your own compose-worker command line again with " + said + " and --into a new file, then remove the "
                "worker and add that file with --worker)")
    if missing:
        return ("recompose worker " + str(worker_id) + " with " + said + " (no complete command can be printed: this check "
                "does not hold " + ", ".join(missing) + "; remove the worker with `baton-v12-stack pool remove-worker` and "
                "add it again with `baton-v12-stack pool add-worker`, naming its own operands and " + said + ")")
    selector = shlex.quote(os.path.join(str(destination), INSTANCE_FILE))
    return ("`" + stack_command() + " pool remove-worker " + shlex.quote(str(worker_id)) + " --instance " + selector
            + " --request-id \"$(uuidgen)\"`, then `" + stack_command() + " pool add-worker " + shlex.quote(str(worker_id))
            + " --instance " + selector + " --request-id \"$(uuidgen)\" --role " + shlex.quote(str(role)) + " --account "
            + shlex.quote(str(account)) + " --model " + shlex.quote(str(model_name(requested_model)))
            + " --reported-identity " + shlex.quote(str(reported))
            + (" --reasoning-level " + shlex.quote(level) if level else "") + "`")


def unknown_model_fix(requested_model, destination=None, *, then=None):
    """The one sentence every unknown-model refusal ends with: the instance's
    catalog overlay entry to add (never the release file inside distro/), and
    the command that applies it."""
    name = model_name(requested_model) or str(requested_model)
    place = overlay_place(destination)
    return ("add an entry for " + repr(name) + " to this instance's model catalog overlay " + place
            + " (create it if absent: {\"schema\": \"" + SCHEMA + "\", \"models\": [{\"pattern\": \"" + name
            + "\", \"vendor\": \"<its provider's vendor>\", \"family\": \"<family>\", \"tier\": 2, \"fitted_for\": []}]}; its entries "
            "override or extend the release catalog by pattern; a bare pattern places the model at every reasoning level; "
            "vendor must be the release's for the worker's provider), then " + (then or "run " + refresh_line(destination)))


def pair_entry(provider, requested_model, level=None, catalog=None):
    """05Q: the first entry placing `model@level` at a tier, or None. The
    level is the ACTUAL one: an omitted level is this model version's
    default from the release's facts. A `MODEL@LEVEL` pattern places the
    pairs both globs match (never a level the release does not know); a
    bare `MODEL` pattern places the model at every level; an entry with a
    null tier places nothing. Nothing is derived from a level's rank or a
    model's version, and nothing keys on "default"."""
    catalog = catalog or load()
    name = model_name(requested_model)
    if not name:
        return None
    actual = actual_level(provider, requested_model, level, catalog)
    for entry in catalog["models"]:
        model, places = _parts(entry["pattern"])
        if entry.get("tier") is not None and fnmatch.fnmatchcase(name, model) and (
                places is None or (actual is not None and fnmatch.fnmatchcase(actual, places))):
            return entry
    return None


def resolve_pair(provider, requested_model, level=None, catalog=None):
    """The entry tiering a worker's pair, vendor-checked like `resolve`."""
    catalog = catalog or load()
    entry = pair_entry(provider, requested_model, level, catalog)
    return _same_vendor(entry, provider, requested_model, catalog) if entry is not None else None


def tier_of(requested_model, catalog=None, level=None, provider=None):
    """SCH-3c: the cost tier of a worker's model at its level (05Q), or None
    when the catalog places no such pair (never picked by tier)."""
    entry = pair_entry(provider, requested_model, level, catalog)
    return entry["tier"] if entry else None


def unknown_pair_fix(provider, requested_model, level, destination=None, catalog=None, *, then=None):
    """05Q: the overlay entry that places an untiered `model@level` pair,
    and the command that applies it."""
    catalog = catalog or load()
    entry = entry_of(requested_model, catalog)
    name = pair(provider, requested_model, level, catalog)
    pattern = pattern_of(provider, requested_model, level, catalog)
    place = overlay_place(destination)
    vendor = entry["vendor"] if entry else release_vendor(provider, requested_model, catalog)
    # The written tier is the catalog's start tier, a starting value to
    # change: Baton never applies it; the pair stays untiered until added.
    return ("place " + name + " at a tier in this instance's model catalog overlay " + place + " (create it if absent, "
            "{\"schema\": \"" + SCHEMA + "\", \"models\": []}): add {\"pattern\": \"" + pattern + "\", \"vendor\": \""
            + str(vendor) + "\", \"family\": \"" + (entry["family"] if entry else name.split("@")[0]) + "\", \"tier\": "
            + str(start_tier(catalog)) + ", \"fitted_for\": []} to its \"models\", with the tier you choose (tiers placed: "
            + ", ".join(str(one) for one in placed_tiers(catalog)) + "), then " + (then or "run " + refresh_line(destination)))


def placed_tiers(catalog=None):
    """05Q: the tiers the catalog places any pair at, ascending."""
    return sorted({entry["tier"] for entry in (catalog or load())["models"] if entry.get("tier") is not None})


def top_tier(catalog=None):
    """The catalog's highest tier: the upper bound of a Job's `--tier`."""
    return max(placed_tiers(catalog), default=1)


def start_tier(catalog=None):
    """05Q (owner 2026-12-16): the tier a Run starts at unless its Job or the
    instance asks otherwise: the overlay's `start_tier`, else the release's
    everyday tier (validated on load to be a tier the merged catalog places)."""
    start = (catalog or load()).get("start_tier")
    return start if type(start) is int and start >= 0 else 1


def frozen(catalog, destination=None):
    """05Q: what a pool generation freezes of its catalog, so a reservation
    reads no catalog file: the tier scale's version, the start tier, the
    placed tiers and where the instance's overlay and selector are."""
    return {"version": version(catalog), "start_tier": start_tier(catalog), "tiers": placed_tiers(catalog),
            "instance": os.path.join(destination, INSTANCE_FILE) if destination else None,
            "overlay": overlay_path(destination) if destination else None}


def kinds(catalog=None):
    """The task kinds the catalog declares for fit (SCH-3c): empty today."""
    return list((catalog or load()).get("kinds") or [])
