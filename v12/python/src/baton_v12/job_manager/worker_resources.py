"""CPU and RAM caps, independent of invocation time and RAM-plus-swap."""
from ..contracts import ContractRefusal
from ..worker_manager import boundaries

MEMBERS = ("cpu_millis", "memory_bytes")
DEFAULT = {"cpu_millis": 2000, "memory_bytes": 4 * 1024**3}
LEGACY = {"cpu_millis": 2000, "memory_bytes": 2 * 1024**3}
# Frozen fallback for admissions whose stage predates explicit profile bounds.
# Future default changes add a generation; never edit this historical entry.
GENERATION_3 = dict(DEFAULT)
KINDS = ("implementation", "review", "integration", "research", "design", "design-review", "publication")


def defaults(generation):
    return dict(GENERATION_3 if generation >= 3 else LEGACY)


def caps(value, *, partial=False):
    held = boundaries.document(value, "worker resource caps", **{"optional" if partial else "required": MEMBERS})
    for key, number in held.items():
        minimum = 6 * 1024**2 if key == "memory_bytes" else 1
        maximum = 1000000 if key == "cpu_millis" else 2**53 - 1
        if type(number) is not int or not minimum <= number <= maximum:
            raise ContractRefusal("integrity", "schema", f"{key} must be a positive bounded integer (minimum {minimum})")
    return dict(held)


def requests(value):
    held = boundaries.document(value, "phase resource caps", optional=KINDS)
    return {kind: caps(entry, partial=True) for kind, entry in held.items()}


def resolve(request=None, ceiling=None, *, generation=3):
    fallback = defaults(generation)
    bound = caps(ceiling) if ceiling is not None else fallback
    effective = dict(fallback, **caps({} if request is None else request, partial=True))
    for key in MEMBERS:
        if effective[key] > bound[key]:
            raise ContractRefusal("integrity", "limit", f"worker {key} exceeds profile ceiling {bound[key]}")
    return effective


def for_execution(limits, kind, ceiling=None):
    if limits is None:
        return resolve(ceiling=ceiling)
    requested = limits["requested"].get("worker_resources", {}).get(kind, {})
    return resolve(requested, ceiling, generation=limits["compatibility_generation"])
