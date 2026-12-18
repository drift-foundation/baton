"""The integration workload: an accepted bundle, one provider turn, and proof.

W110935, `work/records/2026/09/finding-v12-integration-worker-workload/`.

WHAT THIS OWNS. Everything between an integration assignment arriving on a
mounted namespace and an `baton.v12.integration-result/1` document being
composed for it: the correlation that proves this bundle is THIS runtime's,
the whole-path preflight that runs before any target is touched, the one
provider turn taken through `ClaudeAgent.invoke_provider`, this module's OWN
read-back of every scheduled path's bytes and modes, and the conservative
ending. `integration_contract` owns the bundle's shape and this consumes it;
`integration_entry` composes this with the durable files and publishes what it
answers.

WHAT IT DELIBERATELY DOES NOT DO. It never writes into the target. The PROVIDER
performs the import -- that is the whole point of a model-driven workload, and
a host-side copier in this file wearing the provider's name would be a
different capability with the same result document. It also never repairs: no
mode change to make a target writable, no candidate redesign, no conflict
resolution, no version-control mutation of any kind.

THE FOUR THINGS A REVIEWER SHOULD CHECK FIRST, because they are the pinned
decisions this file implements rather than choices it made:

  THE BUNDLE IDENTITY IS THE PRODUCER'S `bundle_digest`, which is the canonical
  digest of the measured whole-file manifest -- one entry per emitted file --
  and NOT `envelope_digest`, which covers `integration.json` alone. It is
  MEASURED here by walking the mounted bundle, because a number a bundle
  states about itself is a claim and this comparison exists to test claims.

  THE CORRELATION SET IS COMPLETE BEFORE THE PROVIDER STARTS. An internally
  consistent bundle has proved nothing about being this runtime's bundle,
  which is why `read_bundle` deliberately answers no verdict: the assignment
  digest, the launch digest, the instruction digest, the accepted path set,
  the scheduled test scope, the frozen review and the expected target revision
  are all compared here.

  THE PREFLIGHT IS WHOLE AND PRECEDES EVERY WRITE, so a later invalid row
  cannot follow an earlier successful one.

  THE ENDING IS CONSERVATIVE. `refused` is published ONLY when no provider was
  started -- which is the one thing this workload can positively establish
  about a mutation-free refusal. Once a provider has had writable work,
  anything short of a verified complete import is `held`; unchanged final
  bytes do not establish absence of mutation, because restoration is not
  absence.

  AND `integrated` REQUIRES THE SCHEDULED VERIFICATION TO HAVE PASSED HERE.
  Review 2026-09-07T22:48:26Z [P1] found this file publishing `integrated`
  over a report whose verification had failed, had not finished, or was
  absent, and copying that member through unchanged. The command now comes
  from the accepted evidence, this runtime RUNS it over the imported target,
  and the status published is its own observation. A report is corroboration
  and never the measurement.

NOTHING THE PROVIDER WROTE REACHES A MANAGER-VISIBLE RESULT. Review [P1] found
two channels where it did -- the report's `verification.argv` and its
out-of-scope path strings -- and the rule is now uniform: every path in a
result is rendered from the validated accepted table, every command is the
accepted one, every reason is from this module's closed vocabularies, and
anything else crosses as a COUNT. The provider's own report stays inside its
private evidence boundary.

WHAT IS NOT CLAIMED. These checks are not a kernel-enforced per-path write
allowlist. The provider runs with the granted target mount and may leave
descendants after its leader exits, so this file proves what it OBSERVED about
the scheduled paths and one bounded version-control witness -- not whole-
repository equivalence and not runtime quiescence. The manager owns positive
quiescence before settlement.

TWO CAPABILITIES ARE SPELLED HERE THAT THE CONTRACT DOES NOT EXPOSE, and the
duplication is deliberate rather than unnoticed. `integration_contract` has no
public whole-bundle measurement and no public bounded no-follow file reader --
its `_read_exact` and `_descend` are private -- and it owns no canonical JSON
serializer, which the manifest digest and the accepted path-set digest are both
taken over. Reaching around an accepted module's own boundary into its private
helpers would bind this file to bytes that boundary does not promise, and
editing that accepted file is not this Work's authority. So both are
implemented here, under the same rules, and held equal to their owners by
conformance cases in `tests/manager/test_integration_worker.py` rather than by
this paragraph. The gap is recorded in the dossier's FINDING.
"""

import json
import os
import stat
import subprocess

import fault_detail
import integration_contract as contract
import worker_response


# -- what a launch must be for this workload --------------------------------

# THE ROLE THIS RUNTIME IS LAUNCHED UNDER, by equality. A container that is
# some other kind of worker is not one this file may drive a target from.
INTEGRATION_ROLE = "integrator"

# THE `/1` FORM AND NOTHING ELSE. `/2` selects the ordinary file-exchange
# transport, and this workload runs ONCE from durable files: it consumes no
# command frames and writes no worker terminal. A launch claiming that
# transport is refused rather than silently ignored, because a manager
# expecting an exchange and a container that will never speak one is exactly
# the silent disagreement the versioned document replaced.
LAUNCH_SCHEMA = "baton.worker-launch/1"
# W156162: and the version that may carry this Job's own ceilings. A `/3`
# delivery states its transport explicitly and states it as null here, because
# this workload consumes no exchange channel.
JOB_LAUNCH_SCHEMA = "baton.worker-launch/3"
LAUNCH_MEMBERS = ("schema", "session", "contract", "role")
JOB_LAUNCH_MEMBERS = LAUNCH_MEMBERS + ("transport", "job_execution")


# -- the two closed vocabularies --------------------------------------------
#
# THEY ARE THIS MODULE'S OWN WORDS. Nothing the provider writes reaches a
# manager-visible document through them: a reason here is chosen by this file
# from these tuples, and the provider's prose has no member anywhere.

# PUBLISHED ONLY WHEN NO PROVIDER WAS STARTED. Every one of these is decided
# before `invoke_provider`, so a refusal carries the positive fact that this
# runtime performed no work at all -- which is what makes `refused` honest.
REFUSAL_REASONS = ("launch-uncorrelated", "assignment-uncorrelated",
                   "bundle-unreadable", "bundle-uncorrelated",
                   "instructions-uncorrelated", "evidence-uncorrelated",
                   "scope-unauthorized", "review-unaccepted",
                   "target-unavailable", "target-drift", "target-unwritable",
                   "path-unsupported", "result-published", "result-unreadable",
                   "verification-unavailable", "workload-failed")

# AND EVERYTHING AFTER THE PROVIDER HAD WRITABLE WORK, short of a verified
# complete import.
HOLD_REASONS = ("provider-failed", "report-missing", "report-unreadable",
                "report-foreign", "report-outside-scope", "report-inconsistent",
                "import-incomplete", "verification-failed",
                "verification-mutated",
                "repository-mutated", "provider-uncertain", "result-oversized")


# -- bounds ------------------------------------------------------------------

# THE BUNDLE IS TWO LEVELS DEEP AND NO MORE: the root, then `evidence` and
# `blobs`. A deeper tree is not a bundle this producer publishes, and walking
# one would be walking material nobody composed.
MAX_BUNDLE_DEPTH = 1

# THE WHOLE COMPOSED PROMPT. The instructions are bounded at 64 KiB by the
# contract and the rendered table is bounded by its 251 rows, so this is a
# ceiling on the sum rather than a new limit on either.
MAX_PROMPT_BYTES = 512 * 1024

# HOW MUCH OF THIS MODULE'S OWN PROSE TRAVELS in one refusal or hold.
MAX_OBSERVED = 400

# HOW MANY PATHS A REFUSAL OR HOLD NAMES. The complete table is in the bundle
# the manager composed; a detail document is an account, not a copy of it.
MAX_NAMED_PATHS = 16

# CANONICAL JSON'S TWO FROZEN LIMITS, in the owner's own values.
MAX_MEMBERS = 512
MAX_DEPTH = 64
MAX_SAFE_INTEGER = 2 ** 53 - 1

# THE VERSION-CONTROL READ'S CEILING. A `rev-parse` that has not answered in a
# minute is not going to.
REVISION_SECONDS = 60

# THE SCHEDULED VERIFICATION'S CEILING, and the shape of the command this
# runtime will execute. The command comes from the accepted evidence and is
# bounded here because it is still text this runtime did not author.
VERIFICATION_SECONDS = 1800
MAX_VERIFICATION_ARGV = 64
MAX_VERIFICATION_WORD = 4096

# THE TWO REVIEWED REGULAR FILE MODES, in the filesystem's spelling. The
# version-control mode in the reviewed table is what selects between them; a
# bundle file's own custody mode never does.
FILE_MODES = {"100644": 0o644, "100755": 0o755}

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class WorkloadRefusal(Exception):
    """Something no result can be composed for, with no operand bytes in it."""


class _Refused(Exception):
    """A pre-provider refusal, on its way to becoming a `refused` result."""

    def __init__(self, reason, observed, detail=None):
        super().__init__(observed)
        self.reason = reason
        self.observed = observed
        self.detail = detail or {}


class _Held(Exception):
    """An ending after the provider had writable work."""

    def __init__(self, reason, observed, detail=None):
        super().__init__(observed)
        self.reason = reason
        self.observed = observed
        self.detail = detail or {}


def _refuse(reason, observed, detail=None):
    raise _Refused(reason, observed, detail)


def _hold(reason, observed, detail=None):
    raise _Held(reason, observed, detail)


# -- canonical JSON, restricted to what this file digests --------------------


def canonical_text(value):
    """RFC 8785 canonical text, for the documents this workload digests.

    THE SAME RULES AS `baton_v12.contracts.canonical`, which this worker
    cannot import, and a conformance case holds the two spellings equal over
    real documents rather than over this comment. Exact built-in types tested
    with `type(x) is T`: a `dict` subclass, an `IntEnum` or a `bool` where an
    integer is meant would each serialize as something other than what the
    caller meant, and a digest over "something else" is the one failure a
    canonical form exists to prevent.
    """
    return _canonical(value, 0)


def _canonical(value, depth):
    if depth > MAX_DEPTH:
        raise WorkloadRefusal("this document nests deeper than the frozen "
                              "canonical limit")
    if value is None:
        return "null"
    kind = type(value)
    # `bool` BEFORE `int`, because `True` is an `int` in Python and `1` is not
    # `true`; the other order gives two documents one digest.
    if kind is bool:
        return "true" if value else "false"
    if kind is int:
        if value < 0 or value > MAX_SAFE_INTEGER:
            raise WorkloadRefusal("canonical JSON here admits only "
                                  "non-negative JSON-safe integers")
        return str(value)
    if kind is str:
        _no_lone_surrogate(value)
        return json.dumps(value, ensure_ascii=False)
    if kind is list:
        if len(value) > MAX_MEMBERS:
            raise WorkloadRefusal("this array is above the frozen canonical "
                                  "limit")
        return "[" + ",".join(_canonical(one, depth + 1)
                              for one in value) + "]"
    if kind is dict:
        if len(value) > MAX_MEMBERS:
            raise WorkloadRefusal("this object is above the frozen canonical "
                                  "limit")
        names = []
        for name in value:
            if type(name) is not str:
                raise WorkloadRefusal("canonical JSON names members with text")
            _no_lone_surrogate(name)
            names.append(name)
        # THE UTF-16 CODE-UNIT ORDER, big-endian so comparing bytes compares
        # code units. Sorting by code POINT differs above the BMP.
        names.sort(key=lambda one: one.encode("utf-16-be"))
        return "{" + ",".join(f"{json.dumps(one, ensure_ascii=False)}:"
                              f"{_canonical(value[one], depth + 1)}"
                              for one in names) + "}"
    raise WorkloadRefusal("canonical JSON has no representation for this "
                          "value; a digest over something else is not a "
                          "digest over the document")


def _no_lone_surrogate(text):
    try:
        text.encode("utf-16-be")
    except UnicodeEncodeError:
        raise WorkloadRefusal("this text carries a lone UTF-16 surrogate; "
                              "invalid Unicode fails rather than being "
                              "repaired into a digestible document") from None


def canonical_digest(value):
    """The identity every digest in this campaign is taken as."""
    from hashlib import sha256

    return "sha256:" + sha256(
        canonical_text(value).encode("utf-8")).hexdigest()


# -- bounded, no-follow reading ----------------------------------------------


def _read_file(holder, name, *, limit, what):
    """One regular file's whole bytes, proved on the descriptor that reads it.

    NO-FOLLOW so a link at a fixed name is refused rather than resolved,
    NON-BLOCKING so a FIFO cannot stop this program inside `open` before the
    type is asked, REGULAR proved by `fstat` on the descriptor a racing
    replacement cannot have changed, and BOUNDED -- an oversized input refuses
    and is never truncated.
    """
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=holder)
    except OSError as failed:
        raise WorkloadRefusal(f"{what} is not readable as an ordinary file "
                              f"({failed.errno})") from None
    try:
        held = os.fstat(handle)
        if not stat.S_ISREG(held.st_mode):
            raise WorkloadRefusal(f"{what} is not a regular file")
        if held.st_size > limit:
            raise WorkloadRefusal(f"{what} is {held.st_size} bytes, above the "
                                  f"bound of {limit}")
        os.set_blocking(handle, True)
        payload = b""
        while True:
            chunk = os.read(handle, 65536)
            if not chunk:
                break
            payload += chunk
            if len(payload) > limit:
                raise WorkloadRefusal(f"{what} grew past the bound of {limit}")
        if len(payload) != held.st_size:
            raise WorkloadRefusal(f"{what} changed size while it was read")
        return payload
    finally:
        os.close(handle)


# -- the bundle's own measured identity --------------------------------------


def measure_bundle(root):
    """Walk the mounted bundle and recompute the producer's whole manifest.

    WHY THIS IS MEASURED AND NOT READ. `bundle_digest` is the canonical digest
    of one entry per EMITTED FILE, and the envelope cannot carry it -- a
    document cannot state a digest taken over itself. So the only way to hold
    the provider's reported bundle identity to anything is to compute the same
    manifest from the same bytes, which is also the only check that notices a
    file the envelope never named sitting in the mounted bundle.

    EVERY COMPONENT IS PROVED. The root is the contract's own descriptor-bound
    walk, each child is opened relative to its parent's descriptor, and
    anything that is neither a directory nor a regular file refuses the whole
    measurement rather than being skipped -- a skipped entry is a file in the
    bundle that no digest covers.
    """
    held = contract.open_bundle_root(root)
    manifest = []
    try:
        _measured(held, "", 0, manifest)
    finally:
        os.close(held)
    if len(manifest) < contract.FIXED_FILES:
        raise WorkloadRefusal(f"this bundle holds {len(manifest)} files and "
                              f"every bundle has at least "
                              f"{contract.FIXED_FILES}")
    manifest.sort(key=lambda one: one["path"].encode("utf-8"))
    return {"manifest": manifest, "bundle_digest": canonical_digest(manifest)}


def _measured(holder, prefix, depth, manifest):
    for name in sorted(os.listdir(holder)):
        if name in (".", "..") or "/" in name:
            raise WorkloadRefusal("a bundle component is one ordinary name")
        place = name if not prefix else f"{prefix}/{name}"
        held = os.stat(name, dir_fd=holder, follow_symlinks=False)
        if stat.S_ISDIR(held.st_mode):
            if depth >= MAX_BUNDLE_DEPTH:
                raise WorkloadRefusal(f"the bundle nests deeper at {place!r} "
                                      f"than a published bundle does")
            try:
                child = os.open(name, _DIRECTORY, dir_fd=holder)
            except OSError as failed:
                raise WorkloadRefusal(f"{place!r} is not a directory this "
                                      f"reader can open without following a "
                                      f"link ({failed.errno})") from None
            try:
                _measured(child, place, depth + 1, manifest)
            finally:
                os.close(child)
            continue
        if not stat.S_ISREG(held.st_mode):
            raise WorkloadRefusal(f"{place!r} is neither a directory nor a "
                                  f"regular file; a bundle carries no link, "
                                  f"device or FIFO")
        payload = _read_file(holder, name, limit=contract.MAX_BLOB_BYTES,
                             what=f"bundle file {place!r}")
        manifest.append({"path": place, "bytes": len(payload),
                         "digest": "sha256:" + contract.sha256_hex(payload)})
        if len(manifest) > contract.MAX_BUNDLE_FILES:
            raise WorkloadRefusal(f"this bundle holds more than the bound of "
                                  f"{contract.MAX_BUNDLE_FILES} files")


# -- the target, read and never written --------------------------------------


def revision_argv(target_root):
    """The one read-only version-control query this workload makes.

    `--no-optional-locks` because a read must not write an index refresh into
    a tree this workload is about to prove unchanged. Nothing here clones,
    fetches, checks out, resets, stages or commits, and there is no fallback
    that would.
    """
    return ["git", "--no-optional-locks", "-C", target_root, "rev-parse",
            "HEAD"]


def revision_environment():
    """A composed environment, so no ambient configuration decides this read.

    The two configuration files are pointed at `/dev/null` so no `include`,
    alias or filter an operator happens to have set can change what a revision
    query answers or make it touch the network.
    """
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0"}


def git_revision(target_root, *, run=None, environment=None):
    """The target's current revision, through one bounded READ-ONLY query.

    05R (review r1, finding 4): `environment` is the composer the attempt's
    delivered temp space answered (`delivered_temp`), so this Git child gets
    the guarded disk `TMPDIR` like every other child of this file; the
    integration always passes it, after its temp-space preflight."""
    runner = subprocess.run if run is None else run
    composed = revision_environment()
    if environment is not None:
        composed = environment(composed)
    try:
        done = runner(revision_argv(target_root), capture_output=True,
                      timeout=REVISION_SECONDS, env=composed)
    except (OSError, subprocess.SubprocessError):
        _refuse("target-unavailable",
                "the target's current revision could not be read")
    if done.returncode != 0:
        _refuse("target-unavailable",
                "the target is not a version-controlled tree this runtime can "
                "read a revision from")
    # THE PROGRAM'S OWN OUTPUT AND NOT ITS PROSE: one line, and it has to look
    # like a revision before it is compared with one.
    found = (done.stdout or b"").decode("utf-8", "replace").strip()
    if not found or len(found) > 200 or any(one not in "0123456789abcdef"
                                            for one in found):
        _refuse("target-unavailable",
                "the target's revision reader did not answer one revision")
    return found


def accepted_verification(evidence):
    """The command this integration must run, from the accepted evidence.

    W110935 review 2026-09-07T22:48:26Z [P1]. The ending used to publish
    whatever `verification` the provider's report happened to carry, and to
    publish `integrated` whatever that member said -- so an import followed by
    a failed, unfinished or entirely absent verification was reported as a
    completed integration, and the reviewer's probe demonstrated all three.
    The report is a claim; this is the command, and the status is this
    workload's own observation of running it.

    WHERE THE COMMAND COMES FROM. `tests.json` is
    `driver.ordinary_test_evidence`, whose observation records the exact argv
    the accepted candidate's own producer ran, cross-bound by
    `checkpoint_id` to the checkpoint this bundle carries -- and that binding
    is already correlated before this is read.

    AND WHAT IS DELIBERATELY NOT TAKEN FROM IT: the observation's `status`.
    That is the historical run, which a reviewer may have accepted while
    failing; this integration's own outcome is decided by running the command
    HERE, over the imported target, in this turn.
    """
    observation = (evidence.get("tests.json") or {}).get("observation")
    if type(observation) is not dict:
        _refuse("verification-unavailable",
                "this bundle carries no ordinary-test observation, so there "
                "is no accepted command for this integration to run")
    argv = observation.get("argv")
    if type(argv) is not list or not argv or len(argv) > MAX_VERIFICATION_ARGV:
        _refuse("verification-unavailable",
                "the accepted observation names no bounded verification "
                "command")
    for one in argv:
        if type(one) is not str or not one or "\x00" in one \
                or len(one) > MAX_VERIFICATION_WORD:
            _refuse("verification-unavailable",
                    "the accepted verification command carries a word this "
                    "runtime will not execute")
    return list(argv)


def delivered_temp(agent, what):
    """05R: THE AGENT'S DELIVERED DISK TEMP SPACE, OR A REFUSAL -- NEVER NEITHER.

    Every child this file starts (Git, the accepted verification, the managed
    apply's post-import command) is given the environment this composes:
    `TMPDIR` on the attempt's reserved disk temp space. The proofs are the
    adapter's (`claude_agent.delivered_temp`, which is 05J's delivery); this
    only refuses an agent that has none, because a child started without it
    would write the 64 MiB tmpfs `/tmp` unaccounted. Nothing here enforces
    the bound: the manager measures the attempt and stops its container."""
    deliver = getattr(agent, "delivered_temp", None)
    if not callable(deliver):
        raise WorkloadRefusal(
            f"the {what} has no delivered temp space: its agent carries no "
            f"`delivered_temp`, so its children would have no disk TMPDIR, "
            f"and none is started. No supported command fixes this: the "
            f"integration image composes its agent from "
            f"`claude_agent.ClaudeAgent`")
    return deliver(what)


def _temp_space_refusal(failed):
    """Whether `failed` is a temp-space refusal: the adapter's own closed
    reason code (`fault_detail.TEMP_SPACE`), or this file's missing seam."""
    return (getattr(failed, "reason_code", None) == fault_detail.TEMP_SPACE
            or (type(failed) is WorkloadRefusal and "delivered temp space" in str(failed)))


def _temp_space_said(failed):
    """The refusal's own sentence, masked and bounded for a manager document."""
    return fault_detail.safe_detail(str(failed))


def run_verification(target_root, argv, *, agent, run=None, seconds=None):
    """Run the accepted command over the imported target and observe it.

    05R: ON THE ATTEMPT'S DELIVERED TEMP SPACE. `agent` is required and its
    `delivered_temp` composes the child's disk `TMPDIR`; a temp-space
    refusal (no delivery) is answered as an
    unobserved status whose `temp_space` member carries the complete sentence
    with its fix, and the caller holds the integration on it.

    BOTH STREAMS ON `/dev/null`, which is `claude_agent._ran`'s rule and is
    not this file's to relax: this is code out of the candidate a provider
    just imported, running as the same uid with the same mounts readable, and
    W39357's review found exactly that command's output carrying a bearer into
    a host-visible document. What crosses this boundary is an integer.

    THE ENVIRONMENT IS COMPOSED, NEVER INHERITED, for the same reason the
    provider's is: a variable this process happens to hold must not decide how
    the candidate's own tests behave.
    """
    runner = subprocess.run if run is None else run
    try:
        bound = VERIFICATION_SECONDS if seconds is None else seconds
        _private, environment = delivered_temp(agent, "integration verification")
        done = runner(list(argv), cwd=target_root, timeout=bound,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                      env=environment({"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                                       "HOME": target_root,
                                       "PYTHONDONTWRITEBYTECODE": "1"}))
    except subprocess.TimeoutExpired:
        return {"argv": list(argv), "status": None,
                "why": f"the verification did not finish within "
                       f"{VERIFICATION_SECONDS if seconds is None else seconds}s"}
    except (OSError, subprocess.SubprocessError) as failed:
        return {"argv": list(argv), "status": None,
                "why": f"the verification could not be started "
                       f"({type(failed).__name__})"}
    except Exception as failed:
        if not _temp_space_refusal(failed):
            raise
        return {"argv": list(argv), "status": None, "temp_space": _temp_space_said(failed),
                "why": "the attempt's temp space refused the verification"}
    status = getattr(done, "returncode", None)
    if type(status) is bool or type(status) is not int:
        return {"argv": list(argv), "status": None,
                "why": "the verification did not answer an exit status"}
    return {"argv": list(argv), "status": status, "why": None}


def run_managed_verification(repository, command, seconds, environment):
    """Bound the private command; encode an observed signal as shell status 128+N.

    05R: `environment` is the delivered temp space's own composer (see
    `delivered_temp`) and is required, so the command cannot be started with
    no disk `TMPDIR`."""
    import signal

    process = subprocess.Popen(command, cwd=repository, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                               env=environment({"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": repository, "PYTHONDONTWRITEBYTECODE": "1"}))
    try:
        status = process.wait(timeout=seconds)
        return status if status >= 0 else 128 - status
    except subprocess.TimeoutExpired:
        for action, grace in ((signal.SIGTERM, 2), (signal.SIGKILL, 2)):
            try:
                os.killpg(process.pid, action)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                continue
            # The leader exiting does not prove its descendants exited.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if process.returncode == 0:
                raise WorkloadRefusal("the verification exceeded its deadline despite a zero termination status")
            return process.returncode if process.returncode >= 0 else 128 - process.returncode
        raise WorkloadRefusal("the managed verification could not be terminated; runtime cleanup is required")


def managed_apply(root, launch, scratch, environment):
    """Verify the already approved candidate in private storage; write no target.

    05R: `scratch` is a directory on the attempt's delivered disk temp space
    and `environment` its composer (`delivered_temp`), so the materialized
    candidate, every Git child and the post-import command write the disk the
    manager reserved and measures, never the tmpfs `/tmp`."""
    request, objects = contract.read_managed_apply(root)
    execution = launch.get("job_execution") or {}
    task = request["task"]
    limits = execution.get("execution_limits")
    if execution.get("job_id") != request["job_id"] or limits != task.get("execution_limits"):
        raise WorkloadRefusal("the managed apply request differs from its sealed Job execution")
    if task.get("phase") != "apply" or task.get("orchestration_id") != request["managed_result_id"] or task.get("commands") != ["post-import"]:
        raise WorkloadRefusal("the managed apply task has another purpose")
    seconds = (limits.get("boundaries", {}).get("host_verification") or {}).get("seconds")
    if type(seconds) is not int or seconds < 1:
        raise WorkloadRefusal("the managed apply has no resolved former-host verification bound")
    os.makedirs(scratch, mode=0o700, exist_ok=False)
    bundle = os.path.join(scratch, "objects.bundle")
    with open(bundle, "xb") as stream:
        stream.write(objects)
    repository = os.path.join(scratch, "candidate")

    def git(*words):
        done = subprocess.run(["git", "--no-replace-objects", "-C", repository, *words], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=seconds, env=environment({"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GIT_CONFIG_NOSYSTEM": "1", "HOME": scratch}))
        if done.returncode:
            raise WorkloadRefusal("the managed apply could not prove or materialize its exact Git content")
        return done.stdout

    os.mkdir(repository, 0o700)
    git("init", "--quiet")
    git("fetch", "--quiet", bundle, "refs/baton/prepared/candidate:refs/baton/prepared/candidate")
    head = git("rev-parse", "--verify", "refs/baton/prepared/candidate^{commit}").decode().strip()
    tree = git("rev-parse", "--verify", head + "^{tree}").decode().strip()
    if (head, tree) != (request["candidate"], request["tree"]):
        raise WorkloadRefusal("the managed apply objects name different candidate bytes or modes")
    rows = git("ls-tree", "-rz", "--full-tree", head).split(b"\0")
    expected_files = {}
    for row in rows:
        if not row:
            continue
        metadata, path = row.split(b"\t", 1)
        mode, kind, _object = metadata.split()
        if mode not in (b"100644", b"100755") or kind != b"blob":
            raise WorkloadRefusal("a managed apply materializes only regular Git files")
        contract.check_bundle_path(path.decode("utf-8"))
        content = git("cat-file", "blob", _object.decode())
        expected_files[path.decode("utf-8")] = (mode == b"100755", len(content), contract.sha256_hex(content))
    git("checkout", "--quiet", "--detach", head)
    with open(os.path.join(repository, "harness.py"), "rb") as stream:
        harness = stream.read(contract.MAX_BLOB_BYTES + 1)
    measured = "sha256:" + contract.sha256_hex(harness)
    if measured != task["harness_digest"]:
        raise WorkloadRefusal("the managed apply candidate carries a different pinned harness")
    command = ["python3", "harness.py"]
    status = run_managed_verification(repository, command, seconds, environment)
    # A clean status can describe another revision, or hide changed bytes via
    # index flags and ignore rules. Compare identities AND the actual files.
    unchanged = False
    try:
        identities_match = (git("rev-parse", "--verify", "HEAD^{commit}").decode().strip() == head
                            and git("rev-parse", "--verify", "HEAD^{tree}").decode().strip() == tree
                            and git("write-tree").decode().strip() == tree)
        actual_files = {}
        def walk_error(error):
            raise error
        for directory, directories, files in os.walk(repository, onerror=walk_error, followlinks=False):
            if directory == repository:
                directories[:] = [name for name in directories if name != ".git"]
            if any(os.path.islink(os.path.join(directory, name)) for name in directories):
                raise OSError("the verified checkout contains a directory link")
            for name in files:
                path = os.path.join(directory, name)
                relative = os.path.relpath(path, repository)
                expected = expected_files.get(relative)
                if expected is None:
                    raise OSError("the verified checkout contains an unexpected file")
                handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(handle, "rb") as stream:
                    held = os.fstat(stream.fileno())
                    if not stat.S_ISREG(held.st_mode) or held.st_size != expected[1]:
                        raise OSError("the verified checkout changed a file type or size")
                    content = stream.read(expected[1] + 1)
                actual_files[relative] = (bool(held.st_mode & stat.S_IXUSR), len(content), contract.sha256_hex(content))
        unchanged = identities_match and actual_files == expected_files and not git("status", "--porcelain", "--untracked-files=all")
    except (OSError, WorkloadRefusal, subprocess.TimeoutExpired):
        # The command did run. Keep its measured status when the subsequent
        # checkout proof fails, so the retained failure can settle honestly.
        unchanged = False
    return request, {"schema": contract.APPLY_REPORT_SCHEMA, "request_digest": canonical_digest(request),
                     "candidate": head, "tree": tree, "harness_digest": measured, "command": command,
                     "seconds": seconds, "status": status, "tag": None, "unchanged": unchanged}


def _target_state(holder, path, *, limit):
    """What is at one scheduled path right now: kind, digest, mode, writable.

    NOTHING IS RESOLVED THROUGH A LINK. Every component is opened relative to
    its parent's descriptor with `O_NOFOLLOW`, so a link planted anywhere on
    the way to a scheduled path cannot make this reader answer about some
    other file.
    """
    parts = path.split("/")
    opened = []
    try:
        for name in parts[:-1]:
            try:
                holder = os.open(name, _DIRECTORY, dir_fd=holder)
            except OSError:
                # THE DEEPEST EXISTING ANCESTOR IS WHAT THE QUESTION IS ABOUT.
                # An addition whose directory does not exist yet is ordinary --
                # the provider creates it -- so what has to be already writable
                # is the last directory that DOES exist. An entry of another
                # type at that name is not a missing directory.
                try:
                    os.stat(name, dir_fd=holder, follow_symlinks=False)
                except OSError:
                    return {"kind": "absent", "digest": None, "mode": None,
                            "writable": _owner_writable(os.fstat(holder))}
                return {"kind": "other", "digest": None, "mode": None,
                        "writable": False}
            opened.append(holder)
        try:
            held = os.stat(parts[-1], dir_fd=holder, follow_symlinks=False)
        except OSError:
            return {"kind": "absent", "digest": None, "mode": None,
                    "writable": _owner_writable(os.fstat(holder))}
        if not stat.S_ISREG(held.st_mode):
            return {"kind": "other", "digest": None, "mode": None,
                    "writable": False}
        if held.st_size > limit:
            return {"kind": "oversized", "digest": None,
                    "mode": stat.S_IMODE(held.st_mode), "writable": False}
        payload = _read_file(holder, parts[-1], limit=limit,
                             what="a scheduled target path")
        return {"kind": "regular", "digest": contract.sha256_hex(payload),
                "mode": stat.S_IMODE(held.st_mode),
                "writable": _owner_writable(held)
                            and _owner_writable(os.fstat(holder))}
    finally:
        for one in opened:
            os.close(one)


def _owner_writable(held):
    """ALREADY owner-writable, and never made so.

    Repository policy is explicit that a read-only target refuses the whole
    import for exact operator repair: no `chmod`, no `install`, no privileged
    replacement and no ACL workaround. So this asks the question and the
    caller's only move on a `False` is to refuse.
    """
    return held.st_uid == os.geteuid() and bool(held.st_mode & stat.S_IWUSR)


def _repository_witness(holder):
    """One BOUNDED account of the target's version-control metadata.

    NOT A PROOF OF ANYTHING ABOUT THE WHOLE REPOSITORY, and it is named a
    witness for that reason. `.git` is the one place this candidate may never
    touch -- `check_bundle_path` refuses a path that reaches into it -- so its
    own identity, and that of `index` and `HEAD`, are recorded before the
    provider and compared after. A change is `held`; it is never repaired and
    never explained away.
    """
    found = {}
    try:
        held = os.stat(".git", dir_fd=holder, follow_symlinks=False)
    except OSError:
        return found
    found[".git"] = (stat.S_IFMT(held.st_mode), held.st_ino)
    if not stat.S_ISDIR(held.st_mode):
        return found
    try:
        inside = os.open(".git", _DIRECTORY, dir_fd=holder)
    except OSError:
        return found
    try:
        for name in ("index", "HEAD"):
            try:
                one = os.stat(name, dir_fd=inside, follow_symlinks=False)
            except OSError:
                continue
            found[f".git/{name}"] = (stat.S_IFMT(one.st_mode), one.st_ino,
                                     one.st_size, one.st_mtime_ns)
    finally:
        os.close(inside)
    return found


# -- correlation -------------------------------------------------------------


def launch_job(document):
    """Which Job this launch says it is serving, or `None` for no Job.

    W156162 [P1], review 2026-09-13T03:27:43Z. The carrier states a Job and the
    BUNDLE proves one, and until these were compared a container could be handed
    one Job's ceilings over another Job's evidence, test scope and receipts --
    with the launch digest sealed into the bundle, which proves only that the
    bytes travelled together.
    """
    if type(document) is not dict \
            or document.get("schema") != JOB_LAUNCH_SCHEMA:
        return None
    return (document.get("job_execution") or {}).get("job_id")


def correlate_launch_job(document, scope):
    """Refuse a carrier whose Job is not the one the bundle proved.

    THE CONTAINER ASKS THIS FOR ITSELF. The host compares the same two facts
    before it starts anything, and this side is the untrusted one: it holds a
    bundle it verified and a launch it verified, and whether they are about the
    same Job is a third question neither verification answers.

    A LAUNCH WITH NO JOB CORRELATES WITH ANYTHING, because it claims nothing --
    that is `/1` and `/2` and it is the ordinary case. What is refused is a
    delivery that NAMES a Job and names a different one from the evidence it was
    delivered with.
    """
    named = launch_job(document)
    if named is None:
        return None
    owner = (scope or {}).get("job_id")
    if named != owner:
        _refuse("launch-uncorrelated",
                f"this launch carries Job {named!r} and the bundle's own "
                f"accepted scope belongs to {owner!r}; a container does not "
                f"run one Job's ceilings over another Job's evidence")
    return named


def launch_verification_seconds(document):
    """The imported-target verification bound this launch carries, or `None`.

    W156162. `None` is a launch with no Job behind it, which keeps
    `VERIFICATION_SECONDS`. A `/3` delivery states the Job's own bound, and
    `baton_worker.launched` has already proved the whole configuration -- the
    complete boundary set, the seal, the units, the range -- before this reads
    one number out of it.

    THE BOUND THIS WORKLOAD USES IS `integration_verification`, which is its
    own boundary with its own default. It is not the ordinary worker's, and it
    is emphatically not the Git or engine timers, which this Work leaves exactly
    where they are.
    """
    if type(document) is not dict \
            or document.get("schema") != JOB_LAUNCH_SCHEMA:
        return None
    held = (document.get("job_execution") or {}).get("execution_limits") or {}
    one = (held.get("boundaries") or {}).get("integration_verification") or {}
    seconds = one.get("seconds")
    if type(seconds) is not int or type(seconds) is bool:
        # A JOB-BOUND DELIVERY DOES NOT FALL BACK. The entry refuses an
        # incomplete configuration; reaching here with one would mean this
        # workload silently giving a configured Job its own default, which is
        # the defect the ordinary adapter's own bound already refuses.
        _refuse("launch-uncorrelated",
                "this launch carries a Job execution context and names no "
                "usable integration verification bound; a configured Job does "
                "not fall back to this workload's own default")
    return seconds


def checked_launch(document):
    """This container's own launch document, held to what a bundle can name."""
    if type(document) is not dict:
        _refuse("launch-uncorrelated",
                "the launch document is not a document")
    # W156162: `/3` IS READ HERE TOO, and only `/3`. This workload still
    # consumes no exchange transport, so a `/3` delivery must state that by
    # carrying a null one -- which is exactly why that version states its
    # transport explicitly rather than leaving it to be inferred.
    if document.get("schema") == JOB_LAUNCH_SCHEMA:
        if set(document) != set(JOB_LAUNCH_MEMBERS):
            _refuse("launch-uncorrelated",
                    f"the launch document is not the "
                    f"{JOB_LAUNCH_SCHEMA} form this workload runs under")
        if document.get("transport") is not None:
            _refuse("launch-uncorrelated",
                    "this workload runs once from durable files and consumes "
                    "no exchange transport; a launch selecting one is not its")
        if document["role"] != INTEGRATION_ROLE:
            _refuse("launch-uncorrelated",
                    f"this container was launched under another role and only "
                    f"{INTEGRATION_ROLE!r} integrates a canonical target")
        for name in LAUNCH_MEMBERS:
            if type(document[name]) is not str or not document[name]:
                _refuse("launch-uncorrelated",
                        f"the launch document's {name} is not bounded "
                        f"non-empty text")
        return document
    if set(document) != set(LAUNCH_MEMBERS):
        _refuse("launch-uncorrelated",
                "the launch document is not the four-member "
                f"{LAUNCH_SCHEMA} form this workload runs under")
    if document["schema"] != LAUNCH_SCHEMA:
        _refuse("launch-uncorrelated",
                "this workload runs once from durable files and consumes no "
                "exchange transport; a launch from another generation is not "
                "one to read the recognised parts out of")
    if document["role"] != INTEGRATION_ROLE:
        _refuse("launch-uncorrelated",
                f"this container was launched under another role and only "
                f"{INTEGRATION_ROLE!r} integrates a canonical target")
    for name in LAUNCH_MEMBERS:
        if type(document[name]) is not str or not document[name]:
            _refuse("launch-uncorrelated",
                    f"the launch document's {name} is not bounded non-empty "
                    f"text")
    return document


def checked_assignment(document):
    """The assignment this runtime was launched under, re-owned before use.

    Raised rather than refused: without a whole assignment there is no attempt,
    lease, target, entry or fence to compose a result document ABOUT, so this
    is the case the entry hands back to the Worker Manager rather than one it
    can answer in the delivery.
    """
    if type(document) is not dict \
            or set(document) != set(contract.ASSIGNMENT_MEMBERS):
        raise WorkloadRefusal("an integration assignment carries exactly its "
                              "closed members")
    if document["schema"] != contract.ASSIGNMENT_SCHEMA:
        raise WorkloadRefusal("the integration assignment declares another "
                              "schema")
    for name in ("canonical_target_id", "entry_id", "lease_id", "attempt_id",
                 "integrator_participant", "profile_kind",
                 "instructions_digest"):
        if type(document[name]) is not str or not document[name]:
            raise WorkloadRefusal(f"an assignment's {name} is durable text")
    for name in ("fence", "profile_version"):
        value = document[name]
        if type(value) is bool or type(value) is not int or value < 1:
            raise WorkloadRefusal(f"an assignment's {name} counts from one")
    if document["target_access"] != "writable":
        raise WorkloadRefusal("an integration runtime that cannot write the "
                              "target cannot perform the integration it was "
                              "launched for")
    return document


def _correlated(taken, measured, assignment, launch):
    """Every account that has to agree before a provider is started."""
    envelope = taken["envelope"]
    if envelope["assignment_digest"] != canonical_digest(assignment):
        _refuse("assignment-uncorrelated",
                "this bundle was composed for another assignment; an "
                "internally consistent bundle has proved nothing about being "
                "this runtime's")
    expected = envelope["launch"]
    if expected["schema"] != launch["schema"] \
            or expected["role"] != launch["role"] \
            or expected["digest"] != canonical_digest(launch):
        _refuse("launch-uncorrelated",
                "this bundle names another launch than the one this container "
                "was started with")
    instructions = taken["instructions"]
    if "sha256:" + contract.sha256_hex(instructions) \
            != assignment["instructions_digest"]:
        _refuse("instructions-uncorrelated",
                "the instruction bytes in this bundle are not the ones the "
                "assignment's profile names")
    try:
        instructions.decode("utf-8")
    except UnicodeDecodeError:
        _refuse("instructions-uncorrelated",
                "the profile's instruction bytes are not valid UTF-8")

    eligibility = envelope["eligibility"]
    checkpoint = envelope["checkpoint"]
    evidence = taken["evidence"]
    _correlated_evidence(envelope, eligibility, checkpoint, evidence)
    authority = _authorized_scope(envelope["paths"], evidence)
    if canonical_digest([one["path"] for one in envelope["paths"]]) \
            != eligibility["path_set_digest"]:
        _refuse("bundle-uncorrelated",
                "the envelope's path table is not the accepted path set")
    if eligibility["path_set_digest"] \
            != checkpoint["evidence"]["path_set_digest"]:
        _refuse("evidence-uncorrelated",
                "the eligibility account and the accepted checkpoint name "
                "different path sets")
    return {"envelope": envelope, "eligibility": eligibility,
            "checkpoint": checkpoint, "instructions": instructions,
            "authority": authority,
            "bundle_digest": measured["bundle_digest"]}


def _correlated_evidence(envelope, eligibility, checkpoint, evidence):
    """The seven projections, bound to the account they are evidence FOR.

    A PROJECTION IS EVIDENCE ONLY WHEN IT IS ABOUT THIS CANDIDATE. Each of
    these is one producer's answer, and a bundle that carried an unrelated but
    internally valid document for one of them would read back cleanly and be
    about something else entirely.
    """
    for name, member, expected in (
            ("checkpoint.json", "checkpoint_id", checkpoint["checkpoint_id"]),
            ("checkpoint.json", "path_set_digest",
             checkpoint["evidence"]["path_set_digest"]),
            ("review.json", "verdict_id", checkpoint["verdict_id"]),
            ("job.json", "work_id", eligibility["work_id"]),
            ("job.json", "scope_digest", eligibility["scope_digest"]),
            ("tests.json", "checkpoint_id", checkpoint["checkpoint_id"])):
        document = evidence.get(name)
        if type(document) is not dict or member not in document:
            _refuse("evidence-uncorrelated",
                    f"evidence {name} records no {member}")
        if document[member] != expected:
            _refuse("evidence-uncorrelated",
                    f"evidence {name} names a {member} the accepted account "
                    f"does not")
    if checkpoint["checkpoint_id"] != eligibility["checkpoint_id"] \
            or checkpoint["verdict_id"] != eligibility["verdict_id"] \
            or checkpoint["checkpoint_digest"] \
            != eligibility["checkpoint_digest"]:
        _refuse("evidence-uncorrelated",
                "the envelope's checkpoint and its eligibility account "
                "disagree about which checkpoint was accepted")
    if [one["name"] for one in envelope["evidence"]] \
            != list(contract.EVIDENCE_DOCUMENTS):
        _refuse("evidence-uncorrelated",
                "the envelope does not name the closed evidence set")


def _authorized_scope(rows, evidence):
    """The AUTHORITY ACCOUNT, consumed rather than re-derived.

    W114085 delivered the producer half: `authority.json` names, per reviewed
    row that needs authority, what it requires and which accepted record
    supplies it, and carries the frozen review's OWN DOCUMENTS so the
    requirement can be evaluated against what the review actually said.
    `integration_contract.read_bundle` has already refused a bundle whose
    account does not describe its own path table, or that claims a grant of a
    kind no accepted owner supplies -- which is where a mode change or an
    executable addition fails closed.

    WHAT THIS ADDS ON TOP, AND WHY IT IS NOT THE SAME CHECK TWICE. The
    contract answers internal consistency; this answers whether this RUNTIME
    should proceed on it: that the frozen review accepted the candidate, that
    the account is about the Job admission resolved, and that a row requiring
    an existing-test decision has review material to have decided it. A
    consumer that took the producer's account as its own verdict would be
    trusting a document instead of reading it.

    THE FILENAME PREDICATE IS GONE. Review 2026-09-07T22:48:26Z [P1]: "a
    filename heuristic cannot stand in for that reviewed enumeration". It
    guessed which paths were tests and then checked prefix membership, which
    is neither the accepted scope's enumeration nor the review's evaluation.
    The accepted Job's scope is the enumeration and the account carries it.
    """
    review = evidence.get("review.json")
    if type(review) is not dict or "disposition" not in review:
        _refuse("review-unaccepted",
                "this bundle carries no frozen independent review disposition")
    if review["disposition"] != "accepted":
        _refuse("review-unaccepted",
                "the frozen independent review did not accept this candidate")
    account = evidence.get(contract.AUTHORITY_DOCUMENT)
    if type(account) is not dict:
        _refuse("scope-unauthorized",
                "this bundle carries no authority account; absent and empty "
                "are not one claim")
    if account["review"]["disposition"] != review["disposition"] \
            or account["review"]["verdict_id"] != review["verdict_id"]:
        _refuse("evidence-uncorrelated",
                "the authority account and the frozen review projection "
                "describe different decisions")
    job = evidence.get("job.json")
    if type(job) is not dict \
            or account["scope"]["scope_digest"] != job.get("scope_digest") \
            or account["scope"]["work_id"] != job.get("work_id"):
        _refuse("scope-unauthorized",
                "the authority account is not about the accepted Job this "
                "admission resolved")
    # AND A DECISION NEEDS SOMETHING TO HAVE DECIDED IT. An account that
    # grants an existing-test change while carrying no review document at all
    # is a scope entry standing in for the reviewed evaluation it is supposed
    # to be evidence of.
    if any("existing-test" in one["requires"] for one in account["paths"]) \
            and not any(document["files"]
                        for document in account["review"]["documents"]):
        _refuse("review-unaccepted",
                "this candidate changes an existing test and the frozen "
                "review carries no document this runtime can evaluate it "
                "against")
    return account


# -- the whole preflight, before any target is touched -----------------------


def preflight(holder, rows):
    """Every scheduled path proved BEFORE any of them is written.

    THE WHOLE SET OR NONE OF IT. A row-at-a-time check that wrote as it went
    would let a later invalid member follow an earlier successful write, and a
    partially imported candidate is not the reviewed one. So this answers the
    complete before-state and refuses the whole proposal on the first row it
    cannot account for.

    WHAT IT PROVES PER ROW: the relative-path shape; the declared base side's
    exact bytes and mode where one exists; the absence of a path an `add`
    would create; that the entry is a regular file rather than a link, a
    directory or a device; and that the runtime ALREADY has owner write on
    what it must change. It never establishes that access itself.
    """
    before = {}
    for row in rows:
        path = contract.check_bundle_path(row["path"], "a scheduled path")
        base, candidate = row["base"], row["candidate"]
        declared = [one["bytes"] for one in (base, candidate)
                    if one is not None]
        state = _target_state(holder, path, limit=max(max(declared), 1))
        before[path] = state
        if row["operation"] == "add":
            if state["kind"] != "absent":
                _refuse("target-drift",
                        "an addition names a path the target already carries",
                        {"paths": [path]})
            if not state["writable"]:
                _refuse("target-unwritable",
                        "the directory an addition lands in is not already "
                        "writable by this runtime, and this workload never "
                        "makes a target writable",
                        {"paths": [path]})
            continue
        if state["kind"] == "other":
            _refuse("path-unsupported",
                    "a scheduled path is not a regular file in the target; no "
                    "link, directory or special file is imported by this "
                    "slice", {"paths": [path]})
        if state["kind"] != "regular" or state["digest"] != base["blob"]:
            _refuse("target-drift",
                    "a scheduled path does not carry the exact reviewed base "
                    "bytes", {"paths": [path]})
        if state["mode"] != FILE_MODES[base["mode"]]:
            _refuse("target-drift",
                    "a scheduled path is not at the reviewed base mode; a "
                    "mode this candidate did not review is not one it imports "
                    "over", {"paths": [path]})
        if not state["writable"]:
            _refuse("target-unwritable",
                    "a scheduled path or its directory is not already "
                    "writable by this runtime; a read-only target is repaired "
                    "by an operator and never here", {"paths": [path]})
    return before


# -- the provider's instruction document -------------------------------------


def compose_prompt(*, instructions, bundle_root, target_root, report_place,
                   assignment, assignment_digest, bundle_digest, rows,
                   authority=None, scope=(), documents=(),
                   verification=None):
    """The one prompt this workload hands a provider.

    EVERY PATH IS RENDERED FROM THE VALIDATED TABLE and nothing else. The
    provider never names a path this document then repeats, which is what
    keeps a report from being able to widen its own scope by describing one.

    NO CREDENTIAL AND NO SESSION APPEARS HERE. The launch document carries this
    container's live control-API session and is deliberately not part of the
    prompt; the bundle carries the launch's DIGEST for exactly that reason.
    """
    lines = [instructions.decode("utf-8").rstrip("\n"), "",
             "-- this runtime's exact operands --", "",
             f"The approved evidence bundle is mounted read-only at "
             f"{bundle_root}.",
             f"Its measured identity is {bundle_digest}.",
             f"The assignment it answers is {assignment_digest}.",
             f"The candidate blobs are under {bundle_root}/"
             f"{contract.BLOB_DIRECTORY}/, named by the content address each "
             f"path row declares.",
             f"The target is {target_root} and it is the only tree you may "
             f"change.",
             worker_response.instruction("integration"),
             f"Use the bounded {contract.REPORT_SCHEMA} report as the body.",
             f"This integration is attempt {assignment['attempt_id']} of "
             f"target {assignment['canonical_target_id']}, entry "
             f"{assignment['entry_id']}, fence {assignment['fence']}.", "",
             "Import exactly these paths and no others:"]
    for row in rows:
        base = row["base"]
        candidate = row["candidate"]
        lines.append(
            f"  {row['operation']} {row['path']}"
            + (f" from base {base['blob']} mode {base['mode']}"
               if base else "")
            + (f" to candidate {candidate['blob']} mode {candidate['mode']}"
               if candidate else ""))
    # W110935 review 2026-09-07T22:48:26Z [P1]: the prompt did not require the
    # provider to inspect the accepted decision and the frozen review before
    # importing, so "the model evaluates the scheduled scope" was a sentence in
    # a finding with nothing behind it. The account and the review's own
    # documents are named here, from the validated projection only.
    if authority is not None:
        # THE WHOLE CANDIDATE, NOT THE POPULATED ROWS. Review
        # 2026-09-08T00:01:58Z [P1]: this instructed evaluation of "every row
        # below that requires authority" and rendered only those rows, so an
        # existing test changed OUTSIDE the accepted scope produced no row and
        # no instruction to identify it -- and the scope enumerates GRANTS,
        # not every existing test a candidate touches. An empty account is not
        # permission, and it now says so.
        lines += ["",
                  f"Before importing anything, read the accepted authority "
                  f"account at {bundle_root}/{contract.EVIDENCE_DIRECTORY}/"
                  f"{contract.AUTHORITY_DOCUMENT} and the independent review "
                  f"documents it carries.",
                  "",
                  "EVALUATE THE WHOLE CANDIDATE, not only the rows listed as "
                  "requiring authority. For EVERY path in the table above, "
                  "decide for yourself whether it is an EXISTING TEST. For "
                  "each one that is:",
                  "  - establish that the accepted scheduled scope below "
                  "names it, and",
                  "  - read the frozen independent review's own documents and "
                  "establish that the review actually evaluated that change.",
                  "An existing test the scheduled scope does not name, or one "
                  "the review did not evaluate, is NOT authorized however "
                  "ordinary its content looks. An EMPTY authority account is "
                  "not permission for anything: it means no row was "
                  "pre-granted, not that nothing needs deciding. Stop and "
                  "report a refusal rather than importing such a change.",
                  "",
                  "The accepted scheduled test scope is:"]
        lines += [f"  {one}" for one in scope] or ["  (the accepted Job "
                                                   "scheduled no test change "
                                                   "at all)"]
        lines += ["", "The frozen independent review's documents are:"]
        lines += [f"  {one['output_name']}/{entry['path']}"
                  for one in documents for entry in one["files"]] \
            or ["  (none, so no existing-test change can be evaluated and "
                "any such change must be refused)"]
        if authority:
            lines += ["", "These rows were pre-granted by the accepted "
                          "records, and still require your evaluation above:"]
            for row in authority:
                lines.append(f"  {row['path']} requires "
                             f"{', '.join(row['requires'])}")
    if verification is not None:
        lines += ["", f"After importing, the scheduled verification "
                      f"{' '.join(verification)} is run over the target by "
                      f"this runtime and must exit zero; run it yourself "
                      f"first if you want to know before reporting."]
    lines += ["",
              "Do not change version-control state in any way. Do not repair "
              "permissions, redesign the candidate, resolve a conflict, or "
              "touch a path outside this table. If any of that is required, "
              "stop and report a refusal with its code."]
    prompt = "\n".join(lines) + "\n"
    if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
        _refuse("bundle-uncorrelated",
                "the composed instruction document is above this workload's "
                "bound")
    return prompt


# -- the provider's report ---------------------------------------------------


def _report(place, expected, rows, response_manifest):
    """The bounded report, read from private scratch and held to this turn."""
    try:
        document, files = worker_response.collect(os.path.dirname(place), ("integration",))
        response_manifest.update(worker_response.manifest(files))
    except worker_response.Refusal as failed:
        response_manifest.update(worker_response.manifest(failed.files))
        _hold("report-missing" if failed.state == "missing" else "report-unreadable", str(failed))
    if document["outcome"] == "unable":
        _hold("provider-failed", f"{worker_response.PATH}: provider declared unable: {document['body']['reason']}")
    payload = json.dumps(document["body"]).encode()
    try:
        taken = contract.check_report(payload)
    except contract.BundleRefusal as failed:
        _hold("report-unreadable", str(failed))
    if taken["assignment_digest"] != expected["assignment_digest"] \
            or taken["bundle_digest"] != expected["bundle_digest"]:
        _hold("report-foreign",
              "the report names another assignment or another bundle than the "
              "one this runtime measured")
    scheduled = {row["path"] for row in rows}
    outside = sorted(set(taken["paths"]) - scheduled)
    if outside:
        # THE COUNT AND NOT THE PATHS. Review 2026-09-07T22:48:26Z [P1]: this
        # copied the provider's own out-of-scope path strings into a
        # manager-visible detail, and the reviewer's canary rode one straight
        # through into the parsed result. A path OUTSIDE the accepted table is
        # by definition not a value this runtime can render from the table, so
        # what crosses is how many there were.
        _hold("report-outside-scope",
              "the provider reports changing paths the accepted table does "
              "not name", {"path_count": len(outside)})
    return taken


# -- the ending --------------------------------------------------------------


def _verified(holder, rows):
    """This module's OWN read-back of every scheduled path.

    THE PROVIDER'S REPORT IS A CLAIM AND THIS IS THE MEASUREMENT. `integrated`
    is composed from what is actually on disk -- exact candidate bytes and the
    reviewed mode for every edit and add, and absence for every delete -- and
    never from a report agreeing with itself.
    """
    imported, missed, states = [], [], {}
    for row in rows:
        path = row["path"]
        candidate = row["candidate"]
        state = _target_state(holder, path,
                              limit=max(candidate["bytes"] if candidate else 1,
                                        1))
        states[path] = state
        if candidate is None:
            (imported if state["kind"] == "absent" else missed).append(path)
            continue
        if state["kind"] == "regular" \
                and state["digest"] == candidate["blob"] \
                and state["mode"] == FILE_MODES[candidate["mode"]]:
            imported.append(path)
        else:
            missed.append(path)
    return sorted(imported), sorted(missed), states


def _moved(before, after):
    """Which scheduled paths are not where the preflight recorded them.

    THE PREFLIGHT'S BEFORE-STATE IS EVIDENCE AND NOT BOOKKEEPING. An operator
    reading a hold needs to know whether an incomplete import left the target
    untouched or half-moved, and "the same paths that are not the candidate"
    and "the paths that moved" are two different numbers.
    """
    def summary(state):
        return (state["kind"], state["digest"], state["mode"])

    return sorted(path for path, state in after.items()
                  if path in before and summary(state) != summary(before[path]))


def _result(assignment, outcome, detail):
    return {"schema": contract.RESULT_SCHEMA,
            "attempt_id": assignment["attempt_id"],
            "lease_id": assignment["lease_id"],
            "canonical_target_id": assignment["canonical_target_id"],
            "entry_id": assignment["entry_id"],
            "fence": assignment["fence"],
            "outcome": outcome, "detail": detail}


def _account(reason, observed, detail, vocabulary):
    if reason not in vocabulary:
        raise WorkloadRefusal(f"{reason!r} is not one of this workload's "
                              f"closed words")
    return {"reason": reason,
            "detail": dict(detail or {}, observed=observed[:MAX_OBSERVED])}


def refused_result(assignment, reason, observed, detail=None):
    """The ending of a turn that started NO provider, which is what makes it
    a refusal rather than an uncertainty."""
    return _result(assignment, "refused",
                   _account(reason, observed, detail, REFUSAL_REASONS))


def held_result(assignment, reason, observed, detail=None):
    """The conservative ending. A failure after writable work was available is
    held, and unchanged final bytes do not turn it into a refusal: restoration
    of bytes is not absence of mutation."""
    return _result(assignment, "held",
                   _account(reason, observed, detail, HOLD_REASONS))


def integrate(*, agent, assignment, launch, bundle_root, target_root, scratch,
              result_root=None, revision=None, verify=None):
    checked_assignment(assignment)
    response_manifest = {}
    fallback = dict(held_result(assignment, "result-oversized", "the integration account exceeds the result size limit"),
                    schema=contract.RESPONSE_RESULT_SCHEMA, response_manifest=response_manifest)
    # Reserve room for the actual assignment identities as well as the manifest.
    overhead = len(result_payload(fallback)) - len(result_payload(response_manifest))
    if overhead + worker_response.MAX_MANIFEST_BYTES > contract.MAX_RESULT_BYTES:
        return dict(refused_result(assignment, "workload-failed", "assignment leaves insufficient room for response evidence"),
                    schema=contract.RESPONSE_RESULT_SCHEMA, response_manifest=response_manifest)
    result = _integrate(agent=agent, fixed=assignment, launch=launch,
                        bundle_root=bundle_root, target_root=target_root, scratch=scratch,
                        result_root=result_root, revision=revision, verify=verify,
                        response_manifest=response_manifest)
    result.update(schema=contract.RESPONSE_RESULT_SCHEMA, response_manifest=response_manifest)
    if len(result_payload(result)) > contract.MAX_RESULT_BYTES:
        return fallback
    return result


def _integrate(*, agent, fixed, launch, bundle_root, target_root, scratch,
               result_root, revision, verify, response_manifest):
    """One integration, from an accepted bundle to one composed result.

    THE ORDER IS THE CONTRACT: correlate, preflight the whole path set, take
    exactly one provider turn, read the target back independently, and only
    then compose an outcome. Nothing writes into the target from this file at
    any point.
    """
    started = False
    try:
        checked_launch(launch)
        try:
            taken = contract.read_bundle(bundle_root)
        except contract.BundleRefusal as failed:
            _refuse("bundle-unreadable", str(failed))
        try:
            measured = measure_bundle(bundle_root)
        except (WorkloadRefusal, OSError) as failed:
            _refuse("bundle-unreadable", str(failed))
        correlated = _correlated(taken, measured, fixed, launch)
        # W156162 [P1]: AND WHETHER THE CARRIER AND THE EVIDENCE ARE ABOUT THE
        # SAME JOB. Both halves have been proved individually by this point;
        # this is the question neither proof answers, and it is asked BEFORE any
        # provider turn, import or verification runs.
        correlate_launch_job(launch, correlated["authority"]["scope"])
        rows = correlated["envelope"]["paths"]
        # RESOLVED BEFORE THE PROVIDER IS STARTED, so a bundle with no
        # accepted verification command refuses without a turn rather than
        # after one.
        accepted = accepted_verification(taken["evidence"])

        # 05R (review r1, finding 4): THE TEMP SPACE IS PREFLIGHTED BEFORE ANY
        # CHILD OF THIS INTEGRATION -- the target's Git revision read just
        # below, the provider and the verification -- while this is still a
        # refusal. A missing or invalid delivery, or an agent with no
        # delivery seam, ends the integration here with the whole sentence
        # and its fix (see the handler below) and no child; and the composer
        # it answers gives that Git child the guarded disk `TMPDIR`.
        _private, guarded = delivered_temp(agent, "integration preflight")

        try:
            holder = os.open(target_root, _DIRECTORY)
        except OSError:
            _refuse("target-unavailable",
                    "the canonical target is not a directory this runtime can "
                    "open without following a link")
        try:
            found = (git_revision(target_root, environment=guarded)
                     if revision is None else revision(target_root))
            if found != correlated["eligibility"]["expected_target_revision"]:
                _refuse("target-drift",
                        "the target is not at the revision this candidate was "
                        "reviewed against")
            try:
                before = preflight(holder, rows)
            except WorkloadRefusal as failed:
                # A SCHEDULED PATH THIS RUNTIME CANNOT EVEN READ is a refusal
                # like any other preflight answer, and not a case with no
                # result: nothing has been written, and saying so in the
                # delivery is more use to an operator than an exit status.
                _refuse("target-unavailable", str(failed))
            witness = _repository_witness(holder)
            report_place = os.path.join(worker_response.ROOT, worker_response.NAME)
            if result_root is not None \
                    and existing_result(result_root) is not None:
                # THE WINDOW BETWEEN CORRELATION AND THE TURN, closed on the
                # same rule the entry opens with: one integration answers once
                # and a terminal result never earns a second provider turn.
                _refuse("result-published",
                        "this attempt already carries a terminal result")
            prompt = compose_prompt(
                instructions=correlated["instructions"],
                bundle_root=bundle_root, target_root=target_root,
                report_place=report_place, assignment=fixed,
                assignment_digest=correlated["envelope"]["assignment_digest"],
                bundle_digest=correlated["bundle_digest"], rows=rows,
                authority=correlated["authority"]["paths"],
                scope=correlated["authority"]["scope"]["test_scope"],
                documents=correlated["authority"]["review"]["documents"],
                verification=accepted)

            started = True
            # W156162 [P1]: THE PROVED LAUNCH GOES WITH THE TURN. `checked_launch`
            # ran over this document above and `launch_verification_seconds`
            # already reads its imported-verification bound from it; the
            # provider bound lives in the same document and was reaching
            # nothing, so an integrator whose Job configured a provider ceiling
            # ran under the image default.
            answer = agent.invoke_provider(prompt=prompt, room=target_root,
                                           seen=launch, outcomes=("integration",))
            if type(answer) is not dict or "ok" not in answer:
                _hold("provider-uncertain",
                      "the provider turn did not answer this deployment's "
                      "closed document")
            if not answer["ok"]:
                # A FAILED TURN IS NOT A REFUSAL. The provider held writable
                # work, and its own word for why it stopped is this module's
                # closed vocabulary rather than the provider's prose.
                _hold("provider-failed",
                      f"the provider turn did not complete "
                      f"({answer.get('failure_reason')})"
                      + (": " + answer["response_error"] if answer.get("response_error") else ""))
            report = _report(report_place,
                             {"assignment_digest":
                                  correlated["envelope"]["assignment_digest"],
                              "bundle_digest": correlated["bundle_digest"]},
                             rows, response_manifest)
            if _repository_witness(holder) != witness:
                _hold("repository-mutated",
                      "the target's version-control metadata moved during "
                      "this turn, and no candidate imports it")
            imported, missed, after = _verified(holder, rows)
            if missed:
                # THE PATHS HERE ARE THE ACCEPTED TABLE'S OWN, rendered from
                # the rows this runtime validated and never from the report.
                _hold("import-incomplete",
                      "the target is not the approved candidate at every "
                      "scheduled path after a turn that had writable work",
                      {"paths": missed[:MAX_NAMED_PATHS],
                       "imported": len(imported), "missing": len(missed),
                       "moved": len(_moved(before, after))})
            if report["outcome"] != "imported":
                _hold("provider-uncertain",
                      "every scheduled path carries the approved candidate "
                      "and the provider's own report does not claim an import")
            # AND THE REPORT MUST BE CONSISTENT WITH WHAT IT CLAIMS. Review
            # 2026-09-07T22:48:26Z [P1] published `integrated` over a report
            # that still said `preflight` and named no imported path: a
            # provider that claims an import while describing a turn that
            # never reached one is not corroborating anything.
            if report["phase"] != "verification" \
                    or report["paths"] != sorted(row["path"] for row in rows):
                _hold("report-inconsistent",
                      "the provider's report claims an import and does not "
                      "describe one: its phase or its changed-path list is "
                      "not the completed turn the target shows")
            # THE SCHEDULED VERIFICATION IS RUN HERE, and its status is this
            # runtime's own observation rather than a member of the report.
            # W156162: THE JOB'S OWN IMPORTED-VERIFICATION BOUND, when the
            # delivery carries one. An injected verifier is a test seam and
            # keeps its own signature.
            observed = (run_verification(
                target_root, accepted, agent=agent,
                seconds=launch_verification_seconds(launch))
                if verify is None else verify(target_root, accepted))
            if observed["status"] != 0:
                # 05R: a temp-space refusal travels WHOLE in the detail, with
                # its fix, because `observed` is cut at `MAX_OBSERVED`.
                _hold("verification-failed",
                      f"the accepted verification did not complete "
                      f"successfully over the imported target "
                      f"({observed['why'] or 'exit ' + str(observed['status'])})",
                      dict({"status": observed["status"]},
                           **({"temp_space": observed["temp_space"]} if observed.get("temp_space") else {})))
            # AND THE IMPORT IS OBSERVED AGAIN, AFTER IT. Review
            # 2026-09-08T00:01:58Z [P1]: the verifier executes candidate code
            # with writable target access, so its exit 0 says nothing about
            # whether the candidate this runtime measured BEFORE it is still
            # there. Four probes overwrote, chmodded, deleted and altered the
            # witness and every one published `integrated` off the earlier
            # observation. The success this composes is the state after
            # everything this runtime ran, and a mismatch is held rather than
            # repaired.
            if _repository_witness(holder) != witness:
                _hold("verification-mutated",
                      "the target's version-control metadata moved while the "
                      "accepted verification ran")
            settled, unsettled, _ = _verified(holder, rows)
            if unsettled or settled != imported:
                _hold("verification-mutated",
                      "the imported candidate is not what this runtime "
                      "measured once the accepted verification had run",
                      {"paths": unsettled[:MAX_NAMED_PATHS],
                       "imported": len(settled),
                       "missing": len(unsettled)})
            return _integrated_result(fixed, settled,
                                      {"argv": observed["argv"],
                                       "status": observed["status"]})
        finally:
            os.close(holder)
    except _Refused as failed:
        return refused_result(fixed, failed.reason, failed.observed,
                              failed.detail)
    except _Held as failed:
        return held_result(fixed, failed.reason, failed.observed,
                           failed.detail)
    except Exception as failed:
        # AN UNEXPECTED FAILURE IS CLASSIFIED BY WHERE IT HAPPENED, which is
        # the same conservative rule stated once more: before the turn nothing
        # of this runtime's had written anything, and after it nobody can say
        # that. The type name travels and the message does not, because an
        # exception string is how a credential reaches a manager document.
        if _temp_space_refusal(failed):
            # 05R: A TEMP-SPACE REFUSAL IS THE ONE MESSAGE THAT TRAVELS, and
            # whole: the adapter composes it from the manager's own delivery
            # (sizes, the setting, the complete fix first), never from a
            # child's output, and it crosses masked and bounded by
            # `fault_detail.safe_detail`. It goes in the detail because
            # `observed` is cut at `MAX_OBSERVED`. After writable work it is a
            # hold; before any provider, a refusal.
            detail = {"temp_space": _temp_space_said(failed)}
            if started:
                return held_result(fixed, "provider-uncertain",
                                   "the attempt's temp space refused this turn "
                                   "after the provider had writable work", detail)
            return refused_result(fixed, "workload-failed",
                                  "the attempt's temp space refused this "
                                  "integration before any provider was started", detail)
        where = f"an unexpected {type(failed).__name__}"
        if started:
            return held_result(fixed, "provider-uncertain",
                               f"{where} ended this turn after the provider "
                               f"had writable work")
        return refused_result(fixed, "workload-failed",
                              f"{where} ended this turn before any provider "
                              f"was started")


def _integrated_result(assignment, imported, verification):
    """`integrated`, or a hold when its own account will not fit the delivery.

    THE RESULT IS BOUNDED AT 64 KiB by the manager's reader, and a candidate
    with enough long paths can compose an account above it. Truncating the
    imported-path list would publish a smaller claim than what happened, so
    the ending becomes a hold that says exactly that and carries the path
    count and the accepted path-set identity instead. The target IS imported
    in that case; what the deployment lost is the ability to record it in one
    bounded document, and that is an operator's to see rather than this file's
    to round off.
    """
    document = _result(assignment, "integrated",
                       {"imported_paths": imported,
                        "verification": verification})
    if len(result_payload(document)) <= contract.MAX_RESULT_BYTES:
        return document
    return held_result(assignment, "result-oversized",
                       "every scheduled path carries the approved candidate "
                       "and the account of it is above the delivery's bound",
                       {"path_count": len(imported),
                        "path_set_digest": canonical_digest(imported)})


# -- the delivery ------------------------------------------------------------


def result_payload(document):
    """The exact bytes the manager reads back, in its own spelling."""
    return json.dumps(document, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def existing_result(result_root):
    """The terminal result this attempt already carries, or `None`.

    ONE INTEGRATION ANSWERS ONCE. A published result means the provider turn
    already happened, whatever this incarnation believes; running a second one
    over a terminal answer is how an attempt integrates twice.

    `None` MEANS ONE THING ONLY: this runtime opened the result namespace,
    found it to be its own directory, and found no result file inside it.

    Review 2026-09-07T22:48:26Z [P2]: every `OSError` used to answer `None`,
    so a namespace that was a symlink, was not readable, or was not a
    directory at all reported "no prior result" -- and the entry's own
    documented rule, that an unreadable namespace is not permission to start
    work, could never fire because its exception branch never saw those
    errors. The reviewer's probe put a correlated held result behind a
    symlinked namespace and watched a second writable provider turn happen
    over it. So a namespace this runtime cannot prove RAISES, and the callers
    treat that as a refusal rather than as an absence.
    """
    try:
        holder = os.open(result_root, _DIRECTORY)
    except OSError as failed:
        raise WorkloadRefusal(
            f"the integration result namespace is not a directory this "
            f"runtime can open without following a link ({failed.errno}); "
            f"whether this attempt has already answered is exactly the "
            f"question that just went unanswered") from None
    try:
        try:
            os.stat(contract.RESULT_DOCUMENT, dir_fd=holder,
                    follow_symlinks=False)
        except FileNotFoundError:
            # THE ONE ORDINARY ABSENCE: a namespace this runtime proved, with
            # no result in it yet. Every other error is a namespace it could
            # not ask.
            return None
        except OSError as failed:
            raise WorkloadRefusal(
                f"the published integration result could not be examined "
                f"({failed.errno})") from None
        return _read_file(holder, contract.RESULT_DOCUMENT,
                          limit=contract.MAX_RESULT_BYTES,
                          what="the published integration result")
    finally:
        os.close(holder)


def publish_result(result_root, document):
    """Publish the one result ATOMICALLY, or lose the race and say so.

    THE STEPS ARE THE MANAGER'S OWN, deliberately rather than by imitation: a
    UNIQUE no-follow staging name so a process that died mid-publication wedges
    nothing; the complete bounded write, every byte of it, because `os.write`
    may write fewer and report nothing; the mode established on the DESCRIPTOR
    rather than requested through a umask; `fsync` on the file; NO-CLOBBER
    `link` into the fixed name, which fails closed on a racing winner instead
    of replacing it; `fsync` on the directory; and removal of the staging name
    whichever way this ends. A manager reading this namespace mid-publication
    sees a staging name, which is not the fixed name and is therefore not a
    result.
    """
    payload = result_payload(document)
    if len(payload) > contract.MAX_RESULT_BYTES:
        raise WorkloadRefusal(f"this integration result is {len(payload)} "
                              f"bytes and the manager reads at most "
                              f"{contract.MAX_RESULT_BYTES}")
    holder = os.open(result_root, _DIRECTORY)
    try:
        staged = f".{contract.RESULT_DOCUMENT}.{os.getpid()}." \
                 f"{os.urandom(8).hex()}.publishing"
        handle = os.open(staged,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o000, dir_fd=holder)
        try:
            try:
                written = 0
                while written < len(payload):
                    step = os.write(handle, payload[written:])
                    if type(step) is not int or step <= 0:
                        raise WorkloadRefusal(
                            f"writing the integration result made no progress "
                            f"after {written} of {len(payload)} bytes")
                    written += step
                os.fchmod(handle, 0o444)
                os.fsync(handle)
            finally:
                os.close(handle)
            try:
                os.link(staged, contract.RESULT_DOCUMENT, src_dir_fd=holder,
                        dst_dir_fd=holder)
                published = True
            except FileExistsError:
                published = False
            os.fsync(holder)
        finally:
            try:
                os.unlink(staged, dir_fd=holder)
            except OSError:
                pass
    finally:
        os.close(holder)
    return {"published": published,
            "place": os.path.join(result_root, contract.RESULT_DOCUMENT)}
