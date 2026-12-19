"""What a built runtime says it is: a release version, a staged build, or a dev build.

Job 04A. `just build <sha>` writes `release.json` beside the bundled executable
naming the staged build; `just release` replaces it inside the certified archive
with the version. `identity` reads it from beside ITSELF, so an installed runtime
answers without a checkout, a release root or a network:

    12.<release>.<patch>     a certified release (v12/python/VERSION; legacy 12.0.0-rc.N)
    staged <id>              a staged build (`~/opt/baton/staged/snapshots/<id>/`)
    dev build                anything else: a source run or a plain `just build OUT`

Standard library only, and nothing here runs a command.
"""
import json
import os
from pathlib import Path

FILENAME = "release.json"
SCHEMA = "baton.v12.release-label/1"
DEV = "dev build"


def staged(build_id, commit):
    return {"schema": SCHEMA, "kind": "staged", "id": build_id, "commit": commit}


def released(version, commit):
    return {"schema": SCHEMA, "kind": "release", "version": version, "commit": commit}


def read(distro):
    """The label a runtime directory carries, or None."""
    try:
        held = json.loads((Path(distro) / FILENAME).read_bytes())
    except (OSError, ValueError):
        return None
    return held if type(held) is dict and held.get("schema") == SCHEMA else None


def stated(label):
    """The one-line answer `identity` gives for a label (or its absence)."""
    if type(label) is dict and label.get("kind") == "release" and label.get("version"):
        return str(label["version"])
    if type(label) is dict and label.get("kind") == "staged" and label.get("id"):
        return "staged " + str(label["id"])
    return DEV


def running():
    """The label of the runtime THIS process is; None from source."""
    from tools import stack_command

    if not stack_command.frozen():
        return None
    return read(os.path.dirname(stack_command.executable()))


def write(distro, label):
    place = Path(distro) / FILENAME
    if os.path.lexists(place):
        place.unlink()
    place.write_text(json.dumps(label, indent=1, sort_keys=True) + "\n")
    os.chmod(place, 0o644)
    return place
