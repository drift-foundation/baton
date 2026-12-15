"""Compare a worker image's Python distributions with `requirements.lock`.

Job 03A. Run 162ffca4 found a worker unable to account the required `scans`
group because its image installed `python3-jsonschema` from apt, unpinned,
while `v12/python/requirements.lock` pins jsonschema 4.26.0 and its closure.
Nothing compared the two: the verifier only digests the lock file.

So every `worker/Dockerfile*` runs this module as a build step after its
install, and the build fails naming each package with its expected and
installed version. The test runner (`tools/parallel_test.py`) and the verifier
preparation reuse `compare` and `describe`, so all three say the same thing.

Standard library only, and importing nothing of Baton's: it runs in the
reference image, which carries no third-party package and no `baton_v12`.

Commands:
  runtime LOCK          print the lock's runtime section (pip `-r` input)
  check LOCK            the visible distributions must be exactly the lock's
                        runtime set; anything else installed must be pinned at
                        its locked version
  check --none          no third-party distribution may be installed at all
  wheels LOCK DIRECTORY every locked distribution has exactly one wheel there,
                        at its locked version and hash, and nothing else
"""

import hashlib
import importlib.metadata
import os
import re
import sys

WORKER_RECIPE = "Dockerfile.claude v12` from the repository root (`Dockerfile.codex` for Codex)"
VERIFIER_RECIPE = ("Dockerfile.verifier --build-arg VERIFIER_BASE=<base whose wheels are the locked set> v12`"
                   " from the repository root")
RUNTIME = "runtime"
_ENTRY = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)((?:\s+--hash=sha256:[0-9a-f]{64})+)")
_SECTION = re.compile(r"#\s*---\s*([A-Za-z]+)")


class LockError(ValueError):
    """The lock itself cannot be read as a hash-pinned requirements file."""


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(text):
    """{normalized name: {"name", "version", "hashes", "section", "lines"}}."""
    entries, section, held = {}, None, ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not held:
            heading = _SECTION.match(stripped)
            if heading:
                section = heading[1].lower()
                continue
            if not stripped or stripped.startswith("#"):
                continue
        held = (held + " " + stripped).strip()
        if held.endswith("\\"):
            held = held[:-1].rstrip()
            continue
        match = _ENTRY.fullmatch(held)
        if not match:
            raise LockError(f"unsupported lock line: {held[:120]}")
        name = normalize(match[1])
        if name in entries:
            raise LockError(f"{match[1]} is pinned twice")
        entries[name] = {"name": match[1], "version": match[2],
                         "hashes": re.findall(r"sha256:([0-9a-f]{64})", match[3]),
                         "section": section}
        held = ""
    if held:
        raise LockError("the lock ends inside a continuation")
    if not entries:
        raise LockError("the lock pins nothing")
    return entries


def runtime_requirements(text):
    """The runtime section as a pip `--require-hashes` requirements file."""
    entries = parse_lock(text)
    lines = [f"{one['name']}=={one['version']} " + " ".join(f"--hash=sha256:{h}" for h in one["hashes"])
             for one in entries.values() if one["section"] == RUNTIME]
    if not lines:
        raise LockError("the lock has no `# --- runtime` section")
    return "\n".join(lines) + "\n"


def installed(path=None):
    """{normalized name: [versions]} for every distribution visible on `path`."""
    found = {}
    for one in importlib.metadata.distributions(**({} if path is None else {"path": path})):
        name = one.metadata["Name"]
        if name:
            found.setdefault(normalize(name), []).append(one.version)
    return {name: sorted(set(versions)) for name, versions in found.items()}


def compare(locked, actual, required):
    """Every mismatch as (name, expected or None, installed or None), by name.

    `locked` is {name: version} for everything the lock pins, `actual` is
    {name: [versions]} and `required` the names that must be installed. A
    required name absent is missing; an installed name the lock pins at another
    version (or installed twice) is a wrong version; an installed name the lock
    does not pin at all is extra.
    """
    locked = {normalize(k): v for k, v in locked.items()}
    actual = {normalize(k): sorted({v} if isinstance(v, str) else set(v)) for k, v in actual.items()}
    found = []
    for name in sorted(set(locked) | set(actual)):
        versions = actual.get(name, [])
        expected = locked.get(name)
        if not versions:
            if name in {normalize(one) for one in required}:
                found.append((name, expected, None))
        elif expected is None or versions != [expected]:
            found.append((name, expected, " and ".join(versions)))
    return found


def describe(mismatches):
    parts = []
    for name, expected, actual in mismatches:
        if expected is None:
            parts.append(f"{name} not in requirements.lock, installed {actual}")
        elif actual is None:
            parts.append(f"{name} expected {expected}, not installed")
        else:
            parts.append(f"{name} expected {expected}, installed {actual}")
    return "; ".join(parts)


def message(mismatches, recipe=WORKER_RECIPE):
    """The runner's and the verifier's one sentence for a mismatched image."""
    return ("worker image dependencies differ from requirements.lock: " + describe(mismatches)
            + "; rebuild the image with `docker build -t <tag> -f v12/worker/" + recipe
            + "; its `dependency_lock.py` build step refuses an image that differs")


def check(lock_text, actual=None):
    """The image's mismatches against the lock's runtime set."""
    entries = parse_lock(lock_text)
    required = [name for name, one in entries.items() if one["section"] == RUNTIME]
    if not required:
        raise LockError("the lock has no `# --- runtime` section")
    return compare({n: one["version"] for n, one in entries.items()},
                   installed() if actual is None else actual, required)


def wheels(lock_text, directory):
    """The offline wheel set's mismatches against the whole lock."""
    entries = parse_lock(lock_text)
    actual, wrong = {}, []
    for file in sorted(os.listdir(directory)):
        path = os.path.join(directory, file)
        parts = file[:-len(".whl")].split("-") if file.endswith(".whl") else []
        if len(parts) < 5 or os.path.islink(path) or not os.path.isfile(path):
            wrong.append((file, None, "not a wheel file"))
            continue
        name, version = normalize(parts[0]), parts[1]
        actual.setdefault(name, []).append(version)
        pinned = entries.get(name)
        if pinned and version == pinned["version"]:
            with open(path, "rb") as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
            if digest not in pinned["hashes"]:
                wrong.append((name, f"{version} sha256:{pinned['hashes'][0][:16]}…",
                              f"{version} sha256:{digest[:16]}…"))
    found = compare({n: one["version"] for n, one in entries.items()}, actual, list(entries))
    return sorted(found + wrong, key=lambda one: one[0])


def main(argv, out=sys.stdout, err=sys.stderr):
    try:
        if argv[:1] == ["runtime"] and len(argv) == 2:
            with open(argv[1], encoding="utf-8") as handle:
                out.write(runtime_requirements(handle.read()))
            return 0
        if argv == ["check", "--none"]:
            found = compare({}, installed(), [])
            subject = "the image must carry no third-party Python distribution"
        elif argv[:1] == ["check"] and len(argv) == 2:
            with open(argv[1], encoding="utf-8") as handle:
                found = check(handle.read())
            subject = "installed Python distributions differ from requirements.lock"
        elif argv[:1] == ["wheels"] and len(argv) == 3:
            with open(argv[1], encoding="utf-8") as handle:
                found = wheels(handle.read(), argv[2])
            subject = f"the wheels in {argv[2]} differ from requirements.lock"
        else:
            print("usage: dependency_lock.py runtime LOCK | check LOCK | check --none | wheels LOCK DIRECTORY",
                  file=err)
            return 2
    except (OSError, LockError) as failure:
        print(f"dependency_lock: {failure}", file=err)
        return 2
    if found:
        print(f"image build refused: {subject}: {describe(found)}", file=err)
        return 1
    print(f"dependency_lock: {' '.join(argv)}: OK", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
