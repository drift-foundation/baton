"""CPU and RAM caps, independent of invocation time and RAM-plus-swap."""
from ..contracts import ContractRefusal
from ..worker_manager import boundaries

MEMBERS = ("cpu_millis", "memory_bytes")
DEFAULT = {"cpu_millis": 2000, "memory_bytes": 4 * 1024**3}
LEGACY = {"cpu_millis": 2000, "memory_bytes": 2 * 1024**3}
# Frozen fallback for admissions whose stage predates explicit profile bounds.
# Future default changes add a generation; never edit this historical entry.
GENERATION_3 = dict(DEFAULT)
# 084C3: A PHASE IS ANY STAGE KEY (owner 2026-12-21, no phase is special). A request or a launch names the key of a
# template's stage, or of an operation (publication, integration, research), each spelled as a template stage id; a
# key outside the Job's template is refused where the template is known (`templates.resolve`). At most one entry per
# stage of the largest template, plus those operations.
MAX_PHASES = 16


def phase(value, what="a phase resource cap's stage key"):
    """One stage key a resource cap or a launch names: a template stage id's spelling, nothing closed."""
    from . import templates
    return templates._slug(value, what)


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


# 099 (Drift 2026-12-22, owner: a team sets its own worker caps): THE ONE PARSER of the caps an owner types, shared by
# `pool add-worker` and `pool set-resources`. --cpus is a decimal CPU count (Docker's `--cpus`) held as integer
# millicpus; --memory a byte count with an optional binary unit (Docker's `--memory`: 8G is 8 GiB). Exact: a value
# finer than a millicpu or a fraction of a byte refuses rather than rounds.
_UNITS = {"": 1, "b": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}


def cpus_millis(text):
    import re
    found = re.fullmatch(r"([0-9]{1,7})(?:\.([0-9]{1,3}))?", str(text).strip())
    if found is None:
        raise ContractRefusal("integrity", "schema", f"--cpus is a CPU count such as 2, 1.5 or 0.25 (at most three "
                                                     f"decimals); this is {text!r}")
    return int(found.group(1)) * 1000 + int((found.group(2) or "").ljust(3, "0"))


def memory_bytes(text):
    import re
    found = re.fullmatch(r"([0-9]{1,16})\s*([bkmgt]?)(?:i?b)?", str(text).strip().lower())
    if found is None:
        raise ContractRefusal("integrity", "schema", f"--memory is a size such as 8G, 512M or a byte count (units "
                                                     f"K, M, G, T are binary: 8G is 8 GiB); this is {text!r}")
    return int(found.group(1)) * _UNITS[found.group(2)]


def parsed(cpus=None, memory=None, base=None):
    """`base` (default `DEFAULT`) with the members an owner named replaced, validated by `caps`."""
    held = dict(caps(DEFAULT if base is None else base))
    if cpus is not None:
        held["cpu_millis"] = cpus_millis(cpus)
    if memory is not None:
        held["memory_bytes"] = memory_bytes(memory)
    return caps(held)


def text(value):
    """`2 CPUs, 4 GiB`: one worker's or one attempt's caps in an owner's words, exact."""
    whole, fraction = divmod(value["cpu_millis"], 1000)
    cpus = str(whole) + ("." + str(fraction).rjust(3, "0").rstrip("0") if fraction else "")
    size = value["memory_bytes"]
    unit = next(((name, scale) for name, scale in (("TiB", 1024**4), ("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024))
                 if size % scale == 0), ("bytes", 1))
    return cpus + (" CPU" if value["cpu_millis"] == 1000 else " CPUs") + ", " + str(size // unit[1]) + " " + unit[0]


def requests(value):
    held = boundaries.document(value, "phase resource caps")
    if len(held) > MAX_PHASES:
        raise ContractRefusal("integrity", "limit", f"phase resource caps name at most {MAX_PHASES} stages")
    return {phase(kind): caps(entry, partial=True) for kind, entry in held.items()}


def merged(request, generation):
    """THE ONE MERGE of a phase's request over its generation's defaults, member by member (DESIGN HOST-4a)."""
    return dict(defaults(generation), **caps({} if request is None else request, partial=True))


def of_worker(worker):
    """099: a configured worker's OWN caps (its deployment's `resource_bounds`; `DEFAULT` for a deployment recording
    none): the ceiling a Job's phase on it runs within. The one reader, for creation and the pool commands alike."""
    return caps(worker["deployment"].get("resource_bounds", DEFAULT))


def _phase_request(limits, kind):
    """A Job's admitted request for phase `kind` from its execution limits: (request, generation)."""
    return limits["requested"].get("worker_resources", {}).get(kind, {}), limits["compatibility_generation"]


def resolve(request=None, ceiling=None, *, generation=3):
    fallback = defaults(generation)
    bound = caps(ceiling) if ceiling is not None else fallback
    effective = merged(request, generation)
    for key in MEMBERS:
        if effective[key] > bound[key]:
            raise ContractRefusal("integrity", "limit", f"worker {key} exceeds profile ceiling {bound[key]}")
    return effective


def admitted(limits, kind):
    """099: the caps every attempt of phase `kind` runs with, as a reader is owed them: the Job's admitted request for
    that phase over its generation's defaults (what `for_execution` resolves at launch, without re-checking a
    ceiling). `limits` is a Job's resolved execution limits; None when the Job carries none."""
    if type(limits) is not dict or type(limits.get("compatibility_generation")) is not int \
            or type(limits.get("requested")) is not dict:
        return None
    request, generation = _phase_request(limits, kind)
    return merged(request, generation)


def for_execution(limits, kind, ceiling=None):
    if limits is None:
        return resolve(ceiling=ceiling)
    requested, generation = _phase_request(limits, kind)
    return resolve(requested, ceiling, generation=generation)
