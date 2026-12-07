"""Explicit role eligibility. Absent choices retain exact-profile semantics."""
from ..contracts import ContractRefusal
from ..worker_manager import boundaries

MEMBERS = ("eligible_profiles", "provider_diversity", "resource_bounds")


def own(value):
    answer = {}
    if "resource_bounds" in value:
        from .worker_resources import caps
        answer["resource_bounds"] = caps(value["resource_bounds"])
    if "eligible_profiles" in value:
        entries = value["eligible_profiles"]
        if type(entries) is not list or not entries:
            raise ContractRefusal("integrity", "schema", "eligible_profiles must be nonempty")
        profiles = []
        for entry in entries:
            entry = boundaries.document(entry, "eligible profile", required=("profile_name", "profile_digest"))
            profiles.append({key: boundaries.text(item, key) for key, item in entry.items()})
        if len({(p["profile_name"], p["profile_digest"]) for p in profiles}) != len(profiles):
            raise ContractRefusal("integrity", "schema", "duplicate eligible profile")
        answer["eligible_profiles"] = sorted(profiles, key=lambda p: (p["profile_name"], p["profile_digest"]))
    if "provider_diversity" in value:
        if value["provider_diversity"] not in ("preferred", "required"):
            raise ContractRefusal("integrity", "schema", "provider_diversity must be preferred or required")
        answer["provider_diversity"] = value["provider_diversity"]
    return answer


def matches(stage, name, digest):
    profiles = stage.get("eligible_profiles", [stage])
    return any((p["profile_name"], p["profile_digest"]) == (name, digest) for p in profiles)


def selected(stage, worker):
    if not matches(stage, worker["profile_name"], worker["profile_digest"]):
        raise ContractRefusal("policy", "profile-uncertified", "selected worker is outside frozen eligible profiles")
    return dict(stage, profile_name=worker["profile_name"], profile_digest=worker["profile_digest"])
