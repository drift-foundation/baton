"""Worker CPU and RAM cap arithmetic shared by the Job manager and the dependency-free status readers.

Imports nothing, so `tools.job_observation` reads a Run's frozen caps without loading the manager package (08V, 09H);
`job_manager.worker_resources` re-exports it and owns the refusals, the parser and the ceiling.
"""

MEMBERS = ("cpu_millis", "memory_bytes")
DEFAULT = {"cpu_millis": 2000, "memory_bytes": 4 * 1024**3}
LEGACY = {"cpu_millis": 2000, "memory_bytes": 2 * 1024**3}
# Frozen fallback for admissions whose stage predates explicit profile bounds.
# Future default changes add a generation; never edit this historical entry.
GENERATION_3 = dict(DEFAULT)


def bounds(key):
    """(minimum, maximum) of one cap member."""
    return (6 * 1024**2 if key == "memory_bytes" else 1), (1000000 if key == "cpu_millis" else 2**53 - 1)


def invalid(held):
    """THE ONE MEMBER CHECK of a caps document's values: the first (key, minimum) out of bounds, else None. A member
    outside `MEMBERS` is the document reader's to refuse (`worker_resources.caps`)."""
    for key, number in held.items():
        minimum, maximum = bounds(key)
        if type(number) is not int or not minimum <= number <= maximum:
            return key, minimum
    return None


def defaults(generation):
    return dict(GENERATION_3 if generation >= 3 else LEGACY)


def over_defaults(request, generation):
    """THE ONE MERGE of a phase's checked REQUEST over its generation's defaults, member by member (DESIGN HOST-4a)."""
    return dict(defaults(generation), **request)


def text(value):
    """`2 CPUs, 4 GiB`: one worker's or one attempt's caps in an owner's words, exact."""
    whole, fraction = divmod(value["cpu_millis"], 1000)
    cpus = str(whole) + ("." + str(fraction).rjust(3, "0").rstrip("0") if fraction else "")
    size = value["memory_bytes"]
    unit = next(((name, scale) for name, scale in (("TiB", 1024**4), ("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024))
                 if size % scale == 0), ("bytes", 1))
    return cpus + (" CPU" if value["cpu_millis"] == 1000 else " CPUs") + ", " + str(size // unit[1]) + " " + unit[0]


def phase_request(limits, kind):
    """A Job's admitted request for phase `kind` from its execution limits: (request, generation)."""
    return limits["requested"].get("worker_resources", {}).get(kind, {}), limits["compatibility_generation"]


def admitted(limits, kind):
    """099: the caps every attempt of phase `kind` runs with, as a reader is owed them: the Job's admitted request for
    that phase over its generation's defaults (what `worker_resources.for_execution` resolves at launch, without
    re-checking a ceiling). `limits` is a Job's resolved execution limits; None when the Job carries none or its
    published request is malformed (a reader never fails on a malformed row)."""
    if type(limits) is not dict or type(limits.get("compatibility_generation")) is not int \
            or type(limits.get("requested")) is not dict or type(limits["requested"].get("worker_resources", {})) is not dict:
        return None
    request, generation = phase_request(limits, kind)
    if type(request) is not dict or not set(request) <= set(MEMBERS) or invalid(request) is not None:
        return None
    return over_defaults(request, generation)
