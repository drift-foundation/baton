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
"""
import fnmatch
import json
import os
import re

SCHEMA = "baton.v12.model-catalog/1"
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model-catalog.json")
# SCH-3b's order of identity attributes, most to least distinguishing.
ORDER = ("vendor", "family", "model", "account", "worker")
_SUFFIX = re.compile(r"\[[^\]]*\]$")
# 05C review R2: the instance-local overlay, relative to the instance's
# destination (beside deployment.json, never inside distro/).
OVERLAY = os.path.join("config", "model-catalog.json")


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


def load(path=None, *, overlay=None):
    """The catalog document, checked; a malformed file is a refusal naming it.

    With `overlay` (an instance's `config/model-catalog.json`), when that file
    exists its entries come first and replace release entries of the same
    pattern, so they override or extend the release catalog (tier, family,
    model, fitted_for, new models); its `kinds`, when present, replace the
    release's. VENDOR IS NOT OVERRIDABLE (05C review round 2, owner-pinned):
    an overlay may not carry `providers`, and every entry that resolves a
    worker must name the vendor the release gives its provider (`resolve`).
    """
    document = _read(path or FILE)
    if overlay is None or not os.path.lexists(overlay):
        return document
    local = _read(overlay)
    if "providers" in local:
        raise CatalogRefusal("the model catalog overlay " + overlay + " sets \"providers\", but a provider's vendor comes "
                             "only from the release catalog (it decides required reviewer diversity); remove "
                             "\"providers\" from " + overlay + ", then run `baton-v12-stack pool refresh --instance "
                             "<instance.json>`")
    patterns = {entry["pattern"] for entry in local["models"]}
    return dict(document, models=local["models"] + [one for one in document["models"] if one["pattern"] not in patterns],
                kinds=local.get("kinds", document.get("kinds", [])), overlay=overlay, overlay_patterns=sorted(patterns),
                release=document)


def for_instance(destination):
    """The catalog an instance resolves with: the release's plus its overlay."""
    return load(overlay=overlay_path(destination)) if destination else load()


def _read(place):
    try:
        with open(place, encoding="utf-8") as held:
            document = json.load(held)
    except (OSError, ValueError) as failure:
        raise CatalogRefusal("the model catalog " + place + " cannot be read (" + str(failure) + "); correct it, or restore the release's")
    if type(document) is not dict or document.get("schema") != SCHEMA or type(document.get("models")) is not list:
        raise CatalogRefusal("the model catalog " + place + " is not a " + SCHEMA + " document (it needs \"schema\": \""
                             + SCHEMA + "\" and a \"models\" list); correct it, or restore the release's")
    for entry in document["models"]:
        if (type(entry) is not dict or type(entry.get("pattern")) is not str or type(entry.get("vendor")) is not str
                or type(entry.get("family")) is not str or type(entry.get("tier")) is not int or entry["tier"] < 1
                or type(entry.get("fitted_for", [])) is not list):
            raise CatalogRefusal("the model catalog " + place + " has a malformed entry " + json.dumps(entry, sort_keys=True)
                                 + "; each entry names pattern, vendor, family, a tier from 1 and an optional fitted_for list")
    return document


def model_name(requested_model):
    """The model a catalog pattern is matched against: `[...]` suffix stripped."""
    return _SUFFIX.sub("", requested_model.strip()) if type(requested_model) is str else None


def entry_of(requested_model, catalog=None):
    name = model_name(requested_model)
    if not name:
        return None
    for entry in (catalog or load())["models"]:
        if fnmatch.fnmatchcase(name, entry["pattern"]):
            return entry
    return None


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
    vendor = release_vendor(provider, requested_model, catalog)
    if entry["vendor"] != vendor:
        place = (catalog["overlay"] if entry["pattern"] in catalog.get("overlay_patterns", ()) else "the release catalog")
        raise CatalogRefusal("model catalog entry " + json.dumps(entry, sort_keys=True) + " in " + place + " gives model "
                             + repr(model_name(requested_model)) + " vendor " + repr(entry["vendor"]) + ", but its "
                             "provider " + repr(provider) + " is vendor " + repr(vendor) + " in the release catalog, "
                             "and vendor is not overridable; " + (
                                 "correct that entry's vendor to " + json.dumps(vendor) + " (or narrow its pattern so "
                                 "it does not match this model) in " + place + ", then run `baton-v12-stack pool refresh "
                                 "--instance <instance.json>`" if place != "the release catalog" else
                                 "compose this worker for a model of vendor " + json.dumps(vendor) + ": `baton-v12-stack pool "
                                 "add-worker <worker-id> --instance <instance.json> --request-id <new-uuid> --role <role> "
                                 "--account <account> --model <model> --reported-identity <identity>`"))
    return entry


def identity(provider, requested_model, account, worker_id, catalog=None):
    """A worker's SCH-3b identity. Vendor and family come from the catalog;
    an unmatched (or unselected) model leaves family and model unknown (None),
    and its vendor falls back to the release's vendor for it."""
    catalog = catalog or load()
    entry = resolve(provider, requested_model, catalog)
    return {"vendor": entry["vendor"] if entry else release_vendor(provider, requested_model, catalog),
            "family": entry["family"] if entry else None,
            "model": model_name(requested_model) if entry else None,
            "account": account, "worker": worker_id}


def unknown_model_fix(requested_model, destination=None, *, then=None):
    """The one sentence every unknown-model refusal ends with: the instance's
    catalog overlay entry to add (never the release file inside distro/), and
    the command that applies it."""
    name = model_name(requested_model) or str(requested_model)
    place = overlay_path(destination) if destination else os.path.join("<instance>", OVERLAY)
    return ("add an entry for " + repr(name) + " to this instance's model catalog overlay " + place
            + " (create it if absent: {\"schema\": \"" + SCHEMA + "\", \"models\": [{\"pattern\": \"" + name
            + "\", \"vendor\": \"<its provider's vendor>\", \"family\": \"<family>\", \"tier\": 2, \"fitted_for\": []}]}; its entries "
            "override or extend the release catalog by pattern; vendor must be the release's for the worker's provider), then " + (then or "rerun this command"))


def tier_of(requested_model, catalog=None):
    """SCH-3c: the cost tier of a worker's model, or None when the catalog
    does not know it (such a worker is never picked by tier)."""
    entry = entry_of(requested_model, catalog)
    return entry["tier"] if entry else None


def top_tier(catalog=None):
    """The catalog's highest tier: the upper bound of a Job's `--tier`."""
    return max((entry["tier"] for entry in (catalog or load())["models"]), default=1)


def kinds(catalog=None):
    """The task kinds the catalog declares for fit (SCH-3c): empty today."""
    return list((catalog or load()).get("kinds") or [])
