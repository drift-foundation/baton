"""05R: a delivered attempt scratch, for a case that composes an execution start.

An execution start with no scratch delivery is refused at the OCI boundary for
every role (`oci.MISSING_SCRATCH`), so a fixture that composes one delivers
one, as every deployment does. The cases served here are about something else
(mount spelling, credentials, labels, the integration binds), so they share
ONE process-wide directory shaped like the manager's delivery: a real
directory holding the verifier's temp directory. It is a LABELLED STAND-IN for
`temp_space.deliver`'s output at the OCI boundary only, which reads nothing
else of it; the delivery, the reservation and the worker's own proofs are
driven by `test_worker_temp_space` and `test_oci`'s scratch classes.

`run_vector` and `Adapter` are the product's own, given this delivery when a
case names an execution posture and no scratch of its own. A case ABOUT the
missing delivery calls `oci.run_vector` / `oci.OciAdapter` directly.

`delivered` is NOT a stand-in: it is the manager's own `temp_space.deliver`
over a per-case, disk-backed `<storage>/<attempt>/scratch`, for the cases that
start a REAL container (the Docker engine gates), whose bind source the
engine resolves and the container user must be able to use.
"""
import atexit
import os
import shutil
import tempfile

from baton_v12.worker_manager import oci, temp_space

_PLACE = []


def place():
    """The process-wide delivered scratch directory (canonical)."""
    if not _PLACE:
        made = os.path.realpath(tempfile.mkdtemp(prefix="v12-05r-scratch-"))
        for directory in temp_space.VERIFIER_DIRECTORIES:
            os.mkdir(os.path.join(made, directory), 0o700)
        atexit.register(shutil.rmtree, made, ignore_errors=True)
        _PLACE.append(made)
    return _PLACE[0]


def delivered(case, attempt_id="attempt-1"):
    """THE MANAGER'S OWN DELIVERY for one attempt of `case`, made once and
    answered again: every adapter a case builds for that attempt (the one
    that starts and the ones that later observe, stop or destroy) names the
    same scratch, as one deployment's adapters do.

    Real storage whatever the case's own roots are on: `temp_space.deliver`
    refuses a scratch on a memory filesystem, and several engine fixtures
    keep their roots under `tempfile`'s default. The directory is 0700 and
    this process's, like the entry `workspaces.HOME_ENTRIES` provisions; it
    goes away with the case (`disk_roots.disk_backed_under`)."""
    from . import disk_roots
    held = case.__dict__.setdefault("_scratch_fixture_delivered", {})
    if attempt_id not in held:
        storage = disk_roots.disk_backed_under(case)
        scratch = os.path.join(storage, attempt_id, "scratch")
        os.makedirs(scratch, mode=0o700)
        os.chmod(scratch, 0o700)
        temp_space.deliver(storage, scratch, attempt_id, temp_space.MIN_BYTES, None)
        held[attempt_id] = scratch
    return held[attempt_id]


def operands(scratch=None):
    """The `--mount` values an execution vector carries for `scratch`: the
    scratch and (07X) each verifier directory at its fixed target."""
    scratch = os.path.realpath(scratch or place())
    return [f"type=bind,source={scratch},target={oci.SCRATCH_TARGET},readonly=false"] + [
        f"type=bind,source={os.path.join(scratch, directory)},target={target},readonly=false"
        for directory, target in zip(temp_space.VERIFIER_DIRECTORIES, oci.VERIFIER_TARGETS, strict=True)]


def without(argv, scratch=None):
    """`argv` less exactly the scratch `--mount` pairs, which must all be
    present: for a case that compares the rest of a vector word for word."""
    kept, wanted, found = [], operands(scratch), []
    index = 0
    while index < len(argv):
        if argv[index] == "--mount" and index + 1 < len(argv) and argv[index + 1] in wanted:
            found.append(argv[index + 1])
            index += 2
            continue
        kept.append(argv[index])
        index += 1
    if found != wanted:
        raise AssertionError(f"the vector carries {found}, not the scratch and verifier binds {wanted}")
    return kept


def run_vector(engine, **given):
    """`oci.run_vector`, delivering the fixture scratch to an execution start
    that names none."""
    if given.get("posture") == "execution" and "scratch_delivered" not in given:
        given["scratch_delivered"] = place()
    return oci.run_vector(engine, **given)


class Adapter(oci.OciAdapter):
    """`oci.OciAdapter`, delivering the fixture scratch to an execution
    adapter that names none."""

    def __init__(self, *held, **given):
        if given.get("posture") == "execution" and "scratch_delivery" not in given:
            given["scratch_delivery"] = place()
        super().__init__(*held, **given)
