"""SCH-3b: the model catalog, a versioned data file (`model-catalog.json`).

It maps a model to its identity (vendor, family). Adding a model is an edit of the data file, never of this code. A
worker's identity is resolved when its pool is activated and frozen in that pool generation, so an edit takes effect
at the next activation and never rewrites a recorded one.

Matching: each entry's `pattern` is a glob tried in order against the worker's `--model` with any trailing `[...]`
suffix stripped (`claude-fable-5[1m]` is `claude-fable-5`); the first match wins. An unmatched model has no identity
(ranked as the same as any author).

05Q, 06D (owner 2026-12-18): a selection is a model at a reasoning level, spelled `model@level`
(`model@unknown` when it names none); the level is passed verbatim and never checked or defaulted (the CLI is the
authority). The release's `levels` facts are retained provider evidence, read by nothing that shows a selection.

084T (owner rulings 2026-12-21): THE CATALOG PLACES NO MODEL AT ANY TIER. Which `model@level` a provider runs at a
tier is the instance's TIER MAP (`TIER_MAP`, set by `pool set-tier`), frozen in each pool generation (`frozen`); any
model@level there is passed through as stated and this catalog gates none of it (`hint`). An overlay entry's `tier`
is no longer read. Tiers are non-negative ordered integers with no fixed maximum; tier 0 runs only when asked for.
`start_tier` is the tier a Job runs at when it names none (the release's is 1, an instance overlay may set its own);
a stage's own tier overrides it, up or down. `version` names the tier scale a tier record is compared under.
"""
import fnmatch
import json
import os
import re
import shlex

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
# 097 (owner 2026-12-22): the members of one listed choice (`choices`).
CHOICE = ("provider", "model", "level", "reported_identity", "strength", "cost")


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
    """05Q (review r4): the installed command a fix names, quoted (07Z: `baton_v12.command_line`, the one owner)."""
    from baton_v12 import command_line
    return shlex.quote(command_line.executable())


NO_SELECTOR = "Baton holds no instance path here"


def instance_line(words, selector, *, lacking=NO_SELECTOR):
    """05Q (review r4): one installed command line on an instance, quoted
    and runnable as printed when its selector (instance.json) is known.
    When it is not, NO PLACEHOLDER is printed: the line stops at
    `--instance` and the text says plainly that the complete command cannot
    be printed, why, and which path completes it."""
    from baton_v12 import command_line
    if selector:
        return "`" + command_line.text([*words, "--instance", selector]) + "`"
    return ("`" + command_line.text([*words, "--instance"]) + "` followed by the path of this instance's " + INSTANCE_FILE + " (no complete command can be "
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
    pattern, so they override or extend the release catalog (family,
    fitted_for, new models); its `kinds` and `start_tier`, when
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
                                "(05Q); an instance names the model@level of each tier in its tier map, it does not invent levels"),
                     ("version", "the tier scale's version is the release's"),
                     ("choices", "the listed model choices are the release's recommendation (097); an instance maps any "
                                 "model@level it likes with pool set-tier, listed or not"),
                     ("recommended_start", "the recommended start among the listed choices is the release's (097b); "
                                           "an instance maps any model@level it likes with pool set-tier")):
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
    """05Q, 084T: the effective start tier -- declared here or inherited from the release -- is a non-negative
    integer. It need not be a tier any map serves (owner 2026-12-21: readiness asks only whether the installed
    templates can run). `declared_in` is the file whose `start_tier` is in effect, `place` the file to correct."""
    start = merged.get("start_tier", 1)
    if type(start) is not int or start < 0:
        raise CatalogRefusal("the model catalog " + declared_in + " sets start_tier " + json.dumps(start) + ", which is "
                             "not a tier (a non-negative integer); set \"start_tier\" to one (e.g. 1) in " + place
                             + (", then run " + refresh_line(_overlay_destination(place)) if place != FILE else ""))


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
        # 084T: an entry's `tier` (an overlay written before the tier map) is no longer read; it stays admissible.
        tier = entry.get("tier") if type(entry) is dict else None
        if (type(entry) is not dict or type(entry.get("pattern")) is not str or type(entry.get("vendor")) is not str
                or type(entry.get("family")) is not str
                or not (tier is None or (type(tier) is int and tier >= 0))
                or type(entry.get("fitted_for", [])) is not list):
            raise CatalogRefusal("the model catalog " + place + " has a malformed entry " + json.dumps(entry, sort_keys=True)
                                 + "; each entry names pattern, vendor, family and an optional fitted_for list")
        model, at, level = entry["pattern"].rpartition("@")
        if at and not (model and level):
            raise CatalogRefusal("the model catalog " + place + " has entry pattern " + json.dumps(entry["pattern"])
                                 + ", which is not MODEL or MODEL@LEVEL (e.g. \"gpt-6.3-astra@high\"); correct it")
        if at and level == DEFAULT_LEVEL:
            raise CatalogRefusal("the model catalog " + place + " has entry pattern " + json.dumps(entry["pattern"])
                                 + ", but no pattern keys on \"default\": name the level itself (e.g. "
                                 + json.dumps(model + "@medium") + "), or " + json.dumps(model) + " for every level; "
                                 "correct it in " + place)
    if release:
        # 097 review r1: a choice's provider and level are spelled as `pool set-tier` takes them (the one slug).
        from ..provider_policy.assignment import is_slug
        levels = document.get("levels", [])
        if type(levels) is not list or any(
                type(fact) is not dict or set(fact) != {"provider", "pattern", "values", "default"}
                or type(fact["provider"]) is not str or type(fact["pattern"]) is not str
                or type(fact["values"]) is not list or not fact["values"]
                or any(type(one) is not str or not _LEVEL.fullmatch(one) for one in fact["values"])
                or fact["default"] not in fact["values"] for fact in levels):
            raise CatalogRefusal("the model catalog " + place + " has a malformed \"levels\" list; each fact names "
                                 "provider, a model pattern, its level values and its default; restore the release's")
        choices = document.get("choices", [])
        if type(choices) is not list or any(
                type(one) is not dict or set(one) != set(CHOICE) or any(type(one[key]) is not str or not one[key].strip()
                                                                        for key in CHOICE)
                or not is_slug(one["provider"]) or not is_slug(one["level"]) for one in choices):
            raise CatalogRefusal("the model catalog " + place + " has a malformed \"choices\" list; each choice names "
                                 "exactly " + ", ".join(CHOICE) + ", its provider and level each lowercase letters and "
                                 "digits in words joined by single hyphens (as pool set-tier takes them); restore the "
                                 "release's")
        # 097b: per provider, at most one listed choice is the recommended start (`MODEL@LEVEL`).
        starts = document.get("recommended_start", {})
        listed = {(one["provider"], spelled(one)) for one in choices}
        if type(starts) is not dict or any(type(pair) is not str or (provider, pair) not in listed
                                           for provider, pair in starts.items()):
            raise CatalogRefusal("the model catalog " + place + " has a malformed \"recommended_start\"; it maps a "
                                 "provider to one MODEL@LEVEL its \"choices\" list; restore the release's")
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


def spelled(entry):
    """`MODEL@LEVEL` of a tier map entry or a listed choice, its model as stated (any `[...]` suffix kept; `pair`
    strips it, for ranking)."""
    return entry["model"] + "@" + entry["level"]


def pair(provider, requested_model, level=None, catalog=None):
    """05Q: `model@level`, the name a worker is shown and ranked by;
    `model@unknown` when it names no level (06D)."""
    name = model_name(requested_model)
    return name + "@" + (level or "unknown") if name else None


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


def identity(provider, requested_model, account, worker_id, catalog=None, level=None):
    """A worker's SCH-3b identity. Vendor and family come from the catalog;
    an unmatched (or unselected) model leaves its family unknown (None), and
    its vendor falls back to the release's vendor for it. 05Q: the model
    member is `model@level`, so one model at two levels is two identities;
    06D: it is the selection's level as configured, catalogued or not.
    06D (owner 2026-12-18): a level is never checked against the catalog;
    the provider CLI is its authority and refuses it at start."""
    catalog = catalog or load()
    entry = resolve(provider, requested_model, catalog)
    return {"vendor": entry["vendor"] if entry else release_vendor(provider, requested_model, catalog),
            "family": entry["family"] if entry else None,
            "model": pair(provider, requested_model, level, catalog),
            "account": account, "worker": worker_id}


def unknown_model_fix(requested_model, destination=None, *, then=None):
    """The one sentence every unknown-model refusal ends with: the instance's
    catalog overlay entry to add (never the release file inside distro/), and
    the command that applies it."""
    name = model_name(requested_model) or str(requested_model)
    place = overlay_place(destination)
    return ("add an entry for " + repr(name) + " to this instance's model catalog overlay " + place
            + " (create it if absent: {\"schema\": \"" + SCHEMA + "\", \"models\": [{\"pattern\": \"" + name
            + "\", \"vendor\": \"<its provider's vendor>\", \"family\": \"<family>\", \"fitted_for\": []}]}; its entries "
            "override or extend the release catalog by pattern; vendor must be the release's for the worker's provider), "
            "then " + (then or "run " + refresh_line(destination)))


def resolve_pair(provider, requested_model, level=None, catalog=None):
    """084T: the entry identifying a worker's model, vendor-checked (`resolve`); the level places nothing any more.
    Kept for the composition checks of `tools.pool` and `tools.creation_ports` until 084B1b/084B2b retire them."""
    return resolve(provider, requested_model, catalog)


def start_tier(catalog=None):
    """05Q (owner 2026-12-16): the tier a Job runs at when it names none: the overlay's `start_tier`, else the
    release's (1)."""
    start = (catalog or load()).get("start_tier")
    return start if type(start) is int and start >= 0 else 1


def frozen(catalog, destination=None, tier_map=None):
    """05Q, 084T: what a pool generation freezes, so a reservation reads no file: the tier scale's version, the start
    tier, where the instance's overlay and selector are and -- 084T -- the instance's TIER MAP (`owned_tier_map`) with
    the tiers it serves (`tiers`). An empty or absent map freezes none: a generation without one runs each worker's
    own composed selection (084B1b makes the map mandatory)."""
    held = owned_tier_map(tier_map) if tier_map else {}
    return {"version": version(catalog), "start_tier": start_tier(catalog), "tiers": map_tiers(held),
            "instance": os.path.join(destination, INSTANCE_FILE) if destination else None,
            "overlay": overlay_path(destination) if destination else None,
            **({TIER_MAP: held} if held else {})}


def kinds(catalog=None):
    """The task kinds the catalog declares for fit (SCH-3c): empty today."""
    return list((catalog or load()).get("kinds") or [])


# -- 084 (O6, O11; owner 2026-12-21): the tier map ----------------------------
#
# A mandatory instance setting, kept in the pool settings under TIER_MAP and set per entry by `pool set-tier`: per
# provider, each tier it serves maps to one model@level and the identity the provider reports for that model. Any
# model@level is passed through as stated; this catalog gates nothing about it (`hint` at most names a vendor and
# family), and attribution checks against the entry's reported identity. A provider is an id: nothing here lists
# providers. Held as {provider: {str(tier): {"model", "level", "reported_identity"}}}. 084T: frozen in each pool
# generation (`frozen`) and read per assignment from there (`tier_selection`), never from the setting itself.
TIER_MAP = "tier_map"
TIER_ENTRY = ("model", "level", "reported_identity")


def set_tier_argv(provider="<provider>", tier="<tier>", pair="<model>@<level>", identity=None, selector="<instance>"):
    """THE ONE SPELLING of `pool set-tier` (without the installed executable): setting an entry, or -- PAIR None --
    removing one; an unknown word is a `<placeholder>`. A supplied identity is always attached to its flag
    (`--reported-identity=ID`), so any value parses as given."""
    words = ["pool", "set-tier", provider, str(tier)]
    if pair is None:
        return words + ["--remove", "--instance", selector]
    named = ["--reported-identity=" + identity] if identity else ["--reported-identity", "<identity>"]
    return words + [pair, *named, "--instance", selector]


def set_tier_text(**words):
    """`set_tier_argv` as one fix template, its `<placeholders>` left for the surface that prints it."""
    return " ".join(set_tier_argv(**words))


def owned_tier_map(value, what="a tier map"):
    """THE ONE OWNER of a tier map's shape (a pool generation's frozen one, the setting it is frozen from): provider
    ids, each tier a non-negative integer key, each entry exactly `TIER_ENTRY`, each a nonblank text. A refusal names
    the command that sets an entry. Answers a plain copy."""
    from .templates import _SLUG  # a provider id is a slug, as a template stage's `provider` (`templates.stage_provider`)
    fix = "set each entry with: " + set_tier_text()
    if type(value) is not dict:
        raise CatalogRefusal(what + " maps provider ids to tiers; " + fix)
    held = {}
    for provider, tiers in value.items():
        if type(provider) is not str or not _SLUG.match(provider) or type(tiers) is not dict or not tiers:
            raise CatalogRefusal(what + " names provider " + json.dumps(provider) + " with " + json.dumps(tiers)
                                 + "; a provider id maps one or more tiers to a model@level; " + fix)
        held[provider] = {}
        for tier, entry in tiers.items():
            if (type(tier) is not str or not tier.isdigit() or str(int(tier)) != tier or type(entry) is not dict
                    or set(entry) != set(TIER_ENTRY)
                    or any(type(entry[one]) is not str or not entry[one].strip() for one in TIER_ENTRY)):
                raise CatalogRefusal(what + " names " + provider + " tier " + json.dumps(tier) + " as "
                                     + json.dumps(entry, sort_keys=True) + "; each tier is a non-negative integer "
                                     "mapping exactly model, level and reported_identity; " + fix)
            held[provider][tier] = dict(entry)
    return held


def map_tiers(tier_map):
    """The tiers any provider of a tier map serves, ascending."""
    return sorted({int(tier) for tiers in (tier_map or {}).values() for tier in tiers})


def tier_selection(tier_map, provider, tier):
    """084T: THE SELECTION one assignment runs -- the provider selection's own members (`provider`,
    `requested_model`, `reasoning_level`, `reported_identity`) with its `tier` -- from the map's entry for `provider`
    at `tier`, or None when the map has none (`tier_entry`, the one capability question)."""
    served = serving_tier(tier_map, provider, tier)
    if served is None:
        return None
    entry = tier_entry(tier_map, provider, served)
    return {"provider": provider, "tier": served, "requested_model": entry["model"], "reasoning_level": entry["level"],
            "reported_identity": entry["reported_identity"]}


def serving_tier(tier_map, provider, tier):
    """084B2b (owner Round 13 decision 2, DESIGN *Tier per assignment*: a stage's tier is a FLOOR): the tier of
    `provider`'s map entry that serves a stage at `tier` -- `tier` itself when mapped, else the lowest mapped tier above
    it -- or None when the map has none at or above it. Which entry at or above the floor runs is an open owner
    decision (084L2); the nearest one is this build's interim answer, and the assignment records the tier it ran."""
    if type(tier) is not int:
        return None if tier_entry(tier_map, provider, tier) is None else tier
    found = sorted(int(one) for one in ((tier_map or {}).get(provider) or {}) if int(one) >= tier)
    return found[0] if found else None


def tier_entry(tier_map, provider, tier):
    """THE ONE capability question: the map's entry for `provider` at `tier` ({"model", "level",
    "reported_identity"}), or None when the map has none."""
    return ((tier_map or {}).get(provider) or {}).get(str(tier))


def tier_entries(tier_map):
    """Every entry as (provider, tier, entry), by provider then tier."""
    return [(provider, int(tier), entry) for provider in sorted(tier_map or {})
            for tier, entry in sorted((tier_map[provider] or {}).items(), key=lambda one: int(one[0]))]


def hint(requested_model, catalog):
    """`vendor/family` of the catalog entry a model matches, or None: a hint only, never a gate (owner 2026-12-21)."""
    entry = entry_of(requested_model, catalog)
    return entry["vendor"] + "/" + entry["family"] if entry else None


# -- 097 (owner 2026-12-22): the listed choices --------------------------------
#
# The release lists Baton's recommended model@level choices per provider (`choices` in the catalog document, checked
# by `_read`; 097b: `recommended_start` names at most one per provider) so a team need not hunt for one. A
# RECOMMENDATION ONLY: not an allow-list (ruling 2026-12-21 (1) stands), placing no choice at any tier; any model@level
# a team maps with `pool set-tier` is passed through, listed or not.


def choices(catalog=None):
    """The release's listed choices, grouped as [(provider, [choice, ...])] by provider in catalog order. An instance
    overlay lists none (`load` refuses `choices` in one)."""
    catalog = catalog or load()
    grouped = {}
    for one in catalog.get("release", catalog).get("choices") or []:
        grouped.setdefault(one["provider"], []).append(dict(one))
    return list(grouped.items())


def recommended_start(catalog, choice):
    """097b: whether this listed choice is its provider's recommended start (`recommended_start`)."""
    starts = catalog.get("release", catalog).get("recommended_start") or {}
    return starts.get(choice["provider"]) == spelled(choice)


def mapped_tiers(tier_map, choice):
    """The tiers at which a tier map runs exactly this choice for its provider -- every `TIER_ENTRY` member, so an entry
    with another reported identity is not this choice (097 review r1) -- ascending."""
    wanted = dict(zip(TIER_ENTRY, (choice["model"], choice["level"], choice["reported_identity"])))
    return [tier for provider, tier, entry in tier_entries(tier_map) if provider == choice["provider"] and entry == wanted]
