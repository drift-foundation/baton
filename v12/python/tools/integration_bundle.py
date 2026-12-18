"""Materialize one immutable integration evidence bundle from public owners.

W112630, `work/records/2026/09/finding-v12-integration-worker-workload/
findings/finding-integration-evidence-bundle/`.

WHAT WAS MISSING, AND IT IS NOT A VERIFIER. Every fact this module publishes
already has an accepted owner: `admission.resolved_account` re-resolves the
fifteen-member eligibility account, `driver.ordinary_test_evidence` answers what
the candidate's own producer observed, `review_cycles.integration_checkpoint`
and `checkpoint_of` answer the accepted checkpoint, `audit_checkpoint`
re-validates its retained reference without consulting a mutable HEAD, and the
Authority answers the proposal and its three receipts. What did not exist is
anything that turns those answers into BYTES a runtime with no manager, no
store and no Authority can read. This is that, and it decides nothing.

IT IS A DEPLOYMENT TOOL AND NOT A COMPONENT, which is why it lives here. It
owns the deployment's read-only version-control reading, and `baton_v12`'s
generic core stays free of Git exactly as W71918 arranged.

WHY THE RUNNER ANSWERS BYTES. `checkpoint_profiles` takes a runner whose
streams are TEXT, because every answer it needs -- an object name, a status,
a NUL-separated path list -- is text. Candidate content is not: a reviewed file
may hold any byte sequence, and a text runner would have already destroyed it
by the time this module saw it. So this module takes its own runner contract,
and the two are deliberately different rather than one loosened to cover both.

AND WHY IT TAKES A DESCRIPTOR RATHER THAN A PATHNAME:

    runner(argv, *, directory) -> {"returncode", "stdout", "stderr"}

`argv` carries no repository pathname, and `directory` is an open directory
descriptor the command MUST run with as its working directory -- a deployment
reaches that with `os.fchdir` on this descriptor in the child it forks. The
descriptor is valid for the duration of the call only: a runner must not retain
it, close it, or use it afterwards, and this module closes it when extraction
ends.

THAT IS THE BINDING, and the version this replaced was not one. `-C <path>`
makes the kernel resolve a NAME on every invocation, so a rename between two
reads changes what the second one reads; review 2026-09-07T19:51:54Z [P1]
demonstrated exactly that, with a substitution restored before the check that
was supposed to catch it. A descriptor names ONE inode for as long as it is
open, and the name is no longer part of the command. What this module still
cannot do is audit an injected runner: the contract above is what a deployment
owes, and the post-extraction owner re-resolution answers a different question
-- whether the manager's own account still agrees -- rather than standing in
for it.

WHAT IS READ AND WHAT IS NEVER RUN. `rev-parse --verify`, `ls-tree` and
`cat-file` against the revalidated retained checkpoint, with
`--no-optional-locks` so no read incidentally refreshes an index. There is no
clone, fetch, checkout, reset, update-ref, stage, commit or write of any kind,
and no second pack decoder: a missing object refuses with the exact producer
gap it found. `cat-file blob` is the read, deliberately, because it answers the
OBJECT and applies no smudge filter, no end-of-line conversion and no external
diff driver -- `git show :path` and `git archive` all do.

AND THE PUBLICATION IS ATOMIC OR ABSENT. The bundle is composed under a
staging name and renamed into place; the destination never exists in a partial
state, an existing destination refuses rather than being appended to, and every
emitted file is read-only before the rename that makes it reachable.
"""

import json
import os
import shutil
import stat

from baton_v12 import host_git
from baton_v12.checkpoint_profiles import GIT_PROFILE
from baton_v12.contracts import (ContractRefusal, canonical_text, check_relative_path, digest,
                                 digest_of_bytes)
from baton_v12.contracts.errors import name_value
from baton_v12.integration import admission, driver, runtime
from baton_v12.job_manager.submission import job_rows, stages_of
from baton_v12.source_profiles.checkout import check_declared_base
from baton_v12.worker_manager import boundaries, launch as launch_module
from baton_v12.worker_manager.attempts import assignment_of
from baton_v12.worker_manager.output import frozen_output_of
from baton_v12.worker_manager.review_cycles import (audit_checkpoint,
                                                    checkpoint_of,
                                                    integration_checkpoint,
                                                    line_git, line_of, review_of,
                                                    verdict_of, writer_of)
from baton_v12.worker_manager.manifests import load_manifest
from baton_v12.worker_manager.source_boundary import nominate_source

__all__ = ["BLOB_DIRECTORY", "BUNDLE_SCHEMA", "ENVELOPE_DOCUMENT",
           "ENVELOPE_MEMBERS", "EVIDENCE_DIRECTORY", "EVIDENCE_DOCUMENTS",
           "FIXED_FILES", "INSTRUCTIONS_DOCUMENT", "MAX_BLOB_BYTES",
           "MAX_BUNDLE_FILES", "MAX_ENVELOPE_BYTES",
           "MAX_EVIDENCE_BYTES", "MAX_INSTRUCTION_BYTES", "MAX_PATHS",
           "published_preparation_request",
           "MODES", "OPERATIONS", "PATH_MEMBERS", "SIDE_MEMBERS",
           "compose_bundle", "content_vector", "entry_vector",
           "reviewed_path_table", "size_vector", "tree_vector"]


# THE LAYOUT, SPELLED A SECOND TIME AND HELD EQUAL BY CONFORMANCE.
# `v12/worker/integration_contract.py` is the owner a container reads; it
# imports no `baton_v12` package, so this module cannot import it and a manager
# that reached into the worker tree at runtime would be a packaging dependency
# nobody declared. `tests/tools/test_integration_bundle.py` asserts every
# constant below equals the worker contract's, which fails the moment either
# side moves.
BUNDLE_SCHEMA = "baton.integration-input/2"
ENVELOPE_DOCUMENT = "integration.json"
INSTRUCTIONS_DOCUMENT = "instructions.txt"
EVIDENCE_DIRECTORY = "evidence"
BLOB_DIRECTORY = "blobs"
ENVELOPE_MEMBERS = ("schema", "assignment_digest", "launch", "eligibility",
                    "checkpoint", "evidence", "instructions", "paths")
LAUNCH_MEMBERS = ("schema", "role", "digest")
EVIDENCE_DOCUMENTS = ("authority.json", "checkpoint.json", "job.json",
                      "proposal.json", "receipts.json", "result.json",
                      "review.json", "tests.json")
EVIDENCE_MEMBERS = ("name", "digest", "bytes")
PATH_MEMBERS = ("path", "operation", "base", "candidate")
SIDE_MEMBERS = ("object", "blob", "bytes", "mode")
OPERATIONS = ("add", "delete", "edit")
MODES = ("100644", "100755")

# W114085: the authority account's closed shapes, mirrored from the worker
# contract and held equal by the conformance case below.
AUTHORITY_DOCUMENT = "authority.json"
AUTHORITY_SCHEMA = "baton.integration-authority/1"
AUTHORITY_MEMBERS = ("schema", "scope", "review", "paths")
AUTHORITY_SCOPE_MEMBERS = ("job_id", "stage_id", "work_id", "scope_digest",
                           "test_scope")
AUTHORITY_REVIEW_MEMBERS = ("verdict_id", "attachment_id", "disposition",
                            "reviewer_participant", "result_id",
                            "result_digest", "documents")
AUTHORITY_OUTPUT_MEMBERS = ("output_name", "tree_digest", "bytes",
                            "entry_count", "files")
AUTHORITY_FILE_MEMBERS = ("path", "digest", "bytes", "text")
AUTHORITY_PATH_MEMBERS = ("path", "operation", "base_mode", "candidate_mode",
                          "requires", "authorized_by")
AUTHORITY_GRANT_MEMBERS = ("requirement", "kind", "entry")
REQUIREMENTS = ("executable-addition", "existing-test", "mode-change")
AUTHORITY_KINDS = ("job-test-scope",)

MAX_ENVELOPE_BYTES = 1024 * 1024
MAX_INSTRUCTION_BYTES = 64 * 1024
MAX_BLOB_BYTES = 64 * 1024 * 1024
MAX_EVIDENCE_BYTES = 1024 * 1024
MAX_REVIEW_OUTPUTS = 8
# HOW DEEP A COLLECTED REVIEWER OUTPUT MAY NEST.
MAX_REVIEW_DEPTH = 8
MAX_REVIEW_FILES = 32
MAX_REVIEW_BYTES = 1024 * 1024

# EVERY FILE ONE BUNDLE MAY HOLD, and `MAX_PATHS` DERIVED FROM IT rather than
# chosen. The publication manifest is one array with one entry per emitted
# file, and `contracts.canonical` freezes an array at 512 members -- so a
# bundle with more files than that cannot be measured, cannot be digested and
# must never be written. The first correction of the proposed 4096 stopped at
# 512 and got this wrong: review 2026-09-07T19:29:28Z [P1] published 513 files
# from 252 two-sided edits and only then refused, leaving a consumable
# destination and no digest. Nine files are fixed and an edit emits at most two
# blobs, so the ceiling is (512 - 9) // 2.
#
# W114085 ADDED THE EIGHTH PROJECTION AND SPENT NOTHING ELSE: ten files are
# fixed rather than nine, and the reviewer's documents travel INSIDE
# `authority.json` rather than as emitted files, so the accepted 251 stands.
MAX_BUNDLE_FILES = 512
FIXED_FILES = 2 + len(EVIDENCE_DOCUMENTS)
MAX_PATHS = (MAX_BUNDLE_FILES - FIXED_FILES) // 2

# THE MODES THE PUBLICATION EMITS. A bundle is immutable material: every file
# is unwritable and every directory is unwritable before the rename that makes
# any of it reachable, so "read-only" is a property of the bytes rather than a
# promise about how the mount was composed.
BUNDLE_FILE = 0o444
BUNDLE_DIR = 0o555
STAGING_DIR = 0o700
STAGING_FILE = 0o600

_RECEIPT_KINDS = ("verification", "review", "approval")


def _refuse(message, *, category="integrity", code="schema"):
    raise ContractRefusal(category, code, message)


def _denied(message):
    raise ContractRefusal("policy", "denied", message)


def _drifted(message):
    """What changed under this producer between two of its own reads."""
    raise ContractRefusal("runtime-observation", "identity-mismatch", message)


def _custody(repository, line):
    """The line directory, nominated and compared with the manager's row."""
    held = nominate_source(repository)
    if (held.device, held.inode) != (line["line_device"], line["line_inode"]):
        raise ContractRefusal(
            "runtime-observation", "identity-mismatch",
            f"the private line at {name_value(repository)} is not the "
            f"directory this manager recorded")
    return held


def _gap(message):
    """The producer gap a missing retained object is, and nothing else.

    A REFUSAL IS THE WHOLE ANSWER HERE. The parent finding is explicit that a
    missing object is not an invitation to fetch, unpack or decode: this
    deployment reads what its own line retained, and if that is gone an
    operator decides what happened to it.
    """
    raise ContractRefusal("refused", "precondition", message)


# -- the read-only version-control seam -------------------------------------


def _repository(place, what):
    if type(place) is not str or not place or not os.path.isabs(place):
        _refuse(f"{what} is an absolute non-empty path", category="integrity",
                code="path")
    if "\x00" in place or ".." in place.split("/") or ":" in place:
        _refuse(f"{what} is a canonical engine-safe path",
                category="integrity", code="path")
    if os.path.normpath(place) != place:
        _refuse(f"{what} has one canonical spelling", category="integrity",
                code="path")
    return place


# NO REPOSITORY OPERAND IN ANY VECTOR. Where the command runs is the
# descriptor's business, and a word that named the repository would put the
# pathname back into the one place this module removed it from.
# 07C: built by host_git (`here`): GIT_DIR=.git and GIT_WORK_TREE=. of the
# descriptor's repository, which `host_git.run_at` checks is a real `.git`.
_GIT = ("--no-optional-locks",)


def tree_vector(revision):
    """The tree one reviewed revision names."""
    return host_git.here(*_GIT, "rev-parse", "--verify",
                         f"{check_declared_base(revision)}^{{tree}}")


def entry_vector(tree, path):
    """One path's entry in one tree, or nothing at all."""
    return host_git.here(*_GIT, "ls-tree", "--full-tree", "-z", check_declared_base(tree),
                         "--", _relative(path))


def size_vector(name):
    return host_git.here(*_GIT, "cat-file", "-s", check_declared_base(name))


def content_vector(name):
    return host_git.here(*_GIT, "cat-file", "blob", check_declared_base(name))


def _run(runner, directory, argv, what):
    """One bounded read, with the runner's answer proved before it is used."""
    answer = runner(argv if isinstance(argv, host_git.Command) else tuple(argv), directory=directory)
    if type(answer) is not dict or set(answer) != {"returncode", "stdout",
                                                   "stderr"}:
        _refuse(f"the Git runner's {what} answer has the closed "
                f"command-result shape")
    if type(answer["returncode"]) is not int \
            or type(answer["returncode"]) is bool:
        _refuse(f"the Git runner's {what} status is an integer")
    for stream in ("stdout", "stderr"):
        if type(answer[stream]) is not bytes:
            _refuse(f"the Git runner's {what} streams are exact bytes; "
                    f"candidate content is not text and a decoded stream has "
                    f"already lost it")
    if answer["returncode"] != 0:
        detail = answer["stderr"].decode("utf-8", "replace").strip()[:240]
        _gap(f"the retained line cannot answer {what}" +
             (f": {detail}" if detail else ""))
    return answer["stdout"]


def _one_line(payload, what):
    text = payload.decode("utf-8", "strict").strip()
    if "\n" in text:
        _refuse(f"the Git runner answered more than one line for {what}")
    return text


# -- the reviewed path table ------------------------------------------------


def _relative(value, what="a reviewed path"):
    if type(value) is not str or not value:
        _refuse(f"{what} is non-empty text")
    if len(value) > 4096:
        _refuse(f"{what} is longer than the bound of 4096 bytes")
    if value.startswith("/"):
        _denied(f"{what} is relative to the target and not absolute")
    if "\x00" in value or "\\" in value:
        _refuse(f"{what} carries no NUL and no backslash")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        _denied(f"{what} has one canonical spelling with no empty, current or "
                f"parent component")
    if ".git" in parts:
        _denied(f"{what} reaches into version-control metadata, which no "
                f"reviewed candidate imports")
    return value


def _entry(runner, directory, tree, path, what):
    """One `ls-tree` row, or `None` when the tree does not carry the path."""
    payload = _run(runner, directory, entry_vector(tree, path),
                   f"the {what} entry for a reviewed path")
    if payload == b"":
        return None
    rows = [one for one in payload.split(b"\x00") if one]
    if len(rows) != 1:
        _refuse(f"the {what} tree answered {len(rows)} entries for one "
                f"reviewed path")
    try:
        head, named = rows[0].split(b"\t", 1)
        mode, kind, name = head.decode("utf-8").split(" ")
    except (ValueError, UnicodeDecodeError):
        _refuse(f"the {what} tree answered an entry this reader cannot parse")
    if named.decode("utf-8", "replace") != path:
        _refuse(f"the {what} tree answered an entry for another path")
    if kind != "blob" or mode not in MODES:
        _denied(f"reviewed path {name_value(path)} is a {kind} with mode "
                f"{mode} in the {what}; this slice imports regular files "
                f"only, and an unsupported kind refuses the whole proposal "
                f"rather than dropping a row")
    return {"object": check_declared_base(name), "mode": mode}


def _content(runner, directory, side, remaining, what):
    """One object's exact bytes, refused before allocation when oversized."""
    declared = _one_line(
        _run(runner, directory, size_vector(side["object"]),
             f"the size of the {what} object"), "an object size")
    if not declared.isdigit():
        _refuse(f"the Git runner answered a non-numeric size for the {what} "
                f"object")
    size = int(declared)
    if size > remaining:
        _refuse(f"the reviewed candidate needs more than the bound of "
                f"{MAX_BLOB_BYTES} blob bytes; an oversized proposal refuses "
                f"and is never truncated")
    payload = _run(runner, directory, content_vector(side["object"]),
                   f"the content of the {what} object")
    if len(payload) != size:
        _refuse(f"the {what} object's content is {len(payload)} bytes and it "
                f"declared {size}")
    return payload


def reviewed_path_table(runner, directory, evidence):
    """The sorted unique add/edit/delete table, read from retained objects.

    PUBLIC BECAUSE IT IS THE DEPLOYMENT'S OWN VERSION-CONTROL READING, and
    hiding it inside the composition would put the one part of this module that
    talks to Git behind a door no reviewer can open on its own.

    THE EVIDENCE IS THE AUTHORITY ON WHICH PATHS EXIST. This never asks Git for
    a diff and never discovers a path: it takes the accepted checkpoint's own
    sorted path set and asks, for each of those paths, what the two reviewed
    trees hold. A path the checkpoint names that neither tree carries is a
    producer disagreement and refuses -- inventing a side for it would be this
    module deciding what the reviewer approved.
    """
    if not callable(runner):
        boundaries.capability(runner, "the deployment's read-only Git runner")
    if type(directory) is not int or type(directory) is bool:
        _denied("the reviewed objects are read through an open directory "
                "descriptor; a pathname is resolved again on every use and "
                "that is the thing this boundary exists to stop")
    if not stat.S_ISDIR(os.fstat(directory).st_mode):
        _denied("the descriptor this producer reads through is a directory")
    if type(evidence) is not dict or set(evidence) != {
            "profile", "base", "head", "tree", "paths", "path_set_digest",
            "reference"}:
        _refuse("reviewed path evidence has the checkpoint profile's closed "
                "shape")
    if evidence["profile"] != GIT_PROFILE:
        _denied(f"this producer reads {name_value(GIT_PROFILE)} checkpoints "
                f"and the accepted evidence names "
                f"{name_value(evidence['profile'])}")
    paths = evidence["paths"]
    if type(paths) is not list:
        _refuse("a checkpoint's reviewed path set is an array")
    if len(paths) > MAX_PATHS:
        _refuse(f"the accepted checkpoint names {len(paths)} reviewed paths, "
                f"above the bound of {MAX_PATHS}")
    owned = [_relative(one) for one in paths]
    if owned != sorted(owned) or len(set(owned)) != len(owned):
        _refuse("a checkpoint's reviewed path set is sorted and unique")
    for path in owned:
        prefix = ""
        for part in path.split("/")[:-1]:
            prefix = part if not prefix else prefix + "/" + part
            if prefix in set(owned):
                _denied(f"the reviewed path set names both "
                        f"{name_value(prefix)} and a path beneath it; one name "
                        f"cannot be a file and a directory")
    if evidence["path_set_digest"] != digest(owned):
        _refuse("the accepted checkpoint's path-set digest is not the digest "
                "of its own paths")

    base_tree = _one_line(
        _run(runner, directory, tree_vector(evidence["base"]),
             "the reviewed base tree"), "a tree name")
    head_tree = _one_line(
        _run(runner, directory, tree_vector(evidence["head"]),
             "the reviewed candidate tree"), "a tree name")
    check_declared_base(base_tree)
    if check_declared_base(head_tree) != evidence["tree"]:
        _refuse(f"the retained candidate revision names tree "
                f"{name_value(head_tree)} and the accepted checkpoint recorded "
                f"{name_value(evidence['tree'])}")

    rows = []
    blobs = {}
    # WHAT HAS ALREADY BEEN READ, KEYED BY THE OBJECT NAME. Review
    # 2026-09-07T19:51:54Z [P2]: the remaining budget was charged BEFORE the
    # content address was known, so a blob two rows share was read a second
    # time and could refuse as oversized while adding nothing -- the producer
    # refusing input its own reader accepts. A version-control object name is
    # a content identity, so a second reference to one is answerable without a
    # second read and without a second charge.
    held = {}
    total = 0
    for path in owned:
        base = _entry(runner, directory, base_tree, path, "reviewed base")
        candidate = _entry(runner, directory, head_tree, path,
                           "reviewed candidate")
        if base is None and candidate is None:
            _gap(f"the accepted checkpoint names reviewed path "
                 f"{name_value(path)} and neither retained tree carries it")
        if base is not None and candidate is not None \
                and base["object"] == candidate["object"] \
                and base["mode"] == candidate["mode"]:
            _refuse(f"reviewed path {name_value(path)} is identical on both "
                    f"sides; a reviewed change that changes nothing is a "
                    f"disagreement between the checkpoint and its objects")
        row = {"path": path,
               "operation": ("edit" if base is not None and candidate is not None
                             else "add" if base is None else "delete")}
        for name, side in (("base", base), ("candidate", candidate)):
            if side is None:
                row[name] = None
                continue
            if side["object"] in held:
                address, measured = held[side["object"]]
            else:
                payload = _content(runner, directory, side,
                                   MAX_BLOB_BYTES - total, name)
                address = digest_of_bytes(payload).split(":", 1)[1]
                measured = len(payload)
                held[side["object"]] = (address, measured)
                if address not in blobs:
                    blobs[address] = payload
                    total += measured
                    if total > MAX_BLOB_BYTES:
                        _refuse(f"the reviewed candidate needs more than the "
                                f"bound of {MAX_BLOB_BYTES} blob bytes")
                elif blobs[address] != payload:
                    _refuse("two retained objects address one content and "
                            "hold different bytes")
            row[name] = {"object": side["object"], "blob": address,
                         "bytes": measured, "mode": side["mode"]}
        rows.append(row)
    return {"paths": rows, "blobs": blobs, "total_bytes": total}


# -- the accepted evidence --------------------------------------------------


def _authority_read(authority, name, what, *operands):
    boundaries.capability(getattr(authority, name, None),
                          f"the Authority's {name} read")
    return admission._authority_call(getattr(authority, name), what, *operands)


def _job_evidence(jobs, account):
    """The accepted Job that owns this Work's input, policy and test scope.

    SELECTED THE WAY ADMISSION SELECTS IT and then BOUND to what admission
    already resolved: the scope digest this composes must equal the one in the
    fifteen-member account, so a second reading of the Job store that drifted
    from the first refuses instead of quietly shipping a different scope.
    """
    matches = []
    for job in job_rows(jobs):
        for stage in stages_of(jobs, job["job_id"]):
            if stage["kind"] == "implementation" \
                    and stage["work_id"] == account["work_id"]:
                matches.append((job, stage))
    if len(matches) != 1:
        _refuse(f"Job {name_value(account['work_id'])} belongs to "
                f"{len(matches)} Run implementation stages; a bundle carries "
                f"one accepted test scope", category="refused",
                code="precondition")
    job, stage = matches[0]
    # THE ROW ANSWERS TEXT AND ADMISSION PARSES IT, so this parses it the same
    # way rather than assuming a list. The real Job store is what found this:
    # the first version of this reader treated the column as already-parsed and
    # refused every genuine Job, which is the same shape of mistake W112029
    # shipped against `integration_checkpoint` and the reason the real owners
    # drive this suite.
    try:
        parsed = json.loads(job["test_scope"])
    except (TypeError, ValueError):
        _refuse(f"Job {name_value(job['job_id'])} has no readable test scope")
    if type(parsed) is not list:
        _refuse("an accepted Job's test scope is an array")
    scope = [check_relative_path(one, "an accepted Job test-scope path")
             for one in parsed]
    if digest(scope) != account["scope_digest"]:
        _refuse("the Job store's test scope is not the scope this admission "
                "resolved; a bundle never carries a second scope")
    return {"job_id": job["job_id"], "submission_id": job["submission_id"],
            "input_digest": job["input_digest"],
            "policy_digest": job["policy_digest"],
            "test_scope": list(scope), "scope_digest": account["scope_digest"],
            "terminal_policy": job["terminal_policy"],
            "stage_id": stage["stage_id"], "work_id": stage["work_id"],
            "stage_kind": stage["kind"]}


def _accepted_evidence(manager, jobs, authority, *, line_id, proposal_id,
                       checkpoint_profile):
    """Every projection the bundle carries, from its own accepted owner.

    THIS IS THE RE-RESOLUTION, and it happens before one byte is written. The
    parent finding requires the producer to refuse disagreement rather than
    publish anything consumable, so the whole account is assembled, compared
    and only then materialized.
    """
    account = admission.resolved_account(manager, jobs, authority,
                                         line_id=line_id,
                                         proposal_id=proposal_id)
    tests = driver.ordinary_test_evidence(manager, authority, line_id=line_id,
                                          proposal_id=proposal_id)
    accepted = integration_checkpoint(manager, line_id)
    if accepted is None:
        _refuse(f"development line {name_value(line_id)} lost its accepted "
                f"integration checkpoint between two reads",
                category="refused", code="precondition")
    line = line_of(manager, line_id)
    checkpoint = checkpoint_of(manager, accepted["checkpoint_id"])
    writer = writer_of(manager, checkpoint["writer_id"])
    frozen = frozen_output_of(manager, writer["runtime_attempt_id"])
    if frozen is None:
        _refuse(f"the checkpoint writer "
                f"{name_value(writer['runtime_attempt_id'])} has no frozen "
                f"result", category="refused", code="precondition")
    result = load_manifest(manager, frozen["manifest_digest"], "resultManifest")

    # THE RETAINED REFERENCE, RE-VALIDATED WITHOUT A MUTABLE HEAD. This is the
    # one check that asks the version control whether the objects the manager
    # recorded are still the ones its own retained reference names.
    audited = audit_checkpoint(manager, accepted["checkpoint_id"],
                               checkpoint_profile)
    if audited != checkpoint["evidence"] \
            or audited != accepted["evidence"]:
        _refuse("the audited checkpoint evidence and the recorded checkpoint "
                "disagree")

    verdict = verdict_of(manager, accepted["verdict_id"])
    attachment = review_of(manager, verdict["attachment_id"])
    proposal = admission._proposal(authority, proposal_id)
    receipts = {kind: admission._receipt(authority, proposal, kind)
                for kind in _RECEIPT_KINDS}
    job = _job_evidence(jobs, account)

    return {
        "account": account,
        "line": line,
        "checkpoint": accepted,
        # W114085: THE TWO OWNER ANSWERS THE AUTHORITY ACCOUNT IS BUILT FROM,
        # returned rather than re-read. `_accepted_evidence` is the ONE
        # re-resolution this producer performs and it already holds both; a
        # second read of either would be a second account of one decision, and
        # the whole point of this function is that there is only one.
        "verdict": verdict,
        "attachment": attachment,
        "documents": {
            "checkpoint.json": {
                "checkpoint_id": checkpoint["checkpoint_id"],
                "line_id": checkpoint["line_id"],
                "writer_id": checkpoint["writer_id"],
                "state": checkpoint["state"],
                "revision": checkpoint["revision"],
                "profile_name": checkpoint["profile_name"],
                "checkpoint_digest": checkpoint["checkpoint_digest"],
                "path_set_digest": checkpoint["path_set_digest"],
                "reference_name": checkpoint["reference_name"],
                "evidence": checkpoint["evidence"]},
            "job.json": job,
            "proposal.json": proposal,
            "receipts.json": receipts,
            "result.json": {
                "result_id": frozen["result_id"],
                "disposition": frozen["disposition"],
                "manifest_digest": frozen["manifest_digest"],
                "assignment_ref": assignment_of(
                    manager, writer["runtime_attempt_id"]),
                "input_manifest_digest": result["input_manifest_digest"],
                "policy_digest": result["policy_digest"],
                "completion_manifest_digest":
                    result["completion_manifest_digest"]},
            "review.json": {
                "verdict_id": verdict["verdict_id"],
                "attachment_id": verdict["attachment_id"],
                "disposition": verdict["disposition"],
                "reviewer_participant": attachment["reviewer_participant"],
                "reviewer_principal": attachment["reviewer_principal"],
                "reviewer_worker_id": attachment["reviewer_worker_id"],
                "assignment_generation": attachment["assignment_generation"],
                "state": attachment["state"],
                "review_result": verdict["review_result"],
                "review_result_digest": verdict["review_result_digest"],
                "recorded_at": verdict["recorded_at"]},
            "tests.json": tests}}


def _held_directory(path, what):
    """One descriptor for `path`, walked from `/` a component at a time.

    W114085 review 2026-09-07T23:16:55Z [P1]. The first version compared the
    locator's LEXICAL prefix with the configured store and then handed the
    pathname to `workspaces.copied_manifest`, whose `_real` resolves the root
    with `realpath` before its own descriptor-safe walk begins. That walk is
    safe for DESCENDANTS and says nothing about the root or its ancestors, so
    a symlink anywhere above the custody directory was followed -- and the
    reviewer's probe published a bundle whose review files came from outside
    configured storage entirely.

    THE OWNER GAP, RECORDED RATHER THAN WORKED AROUND: no public capability in
    this build measures or copies a tree through a HELD directory identity.
    `directory_manifest` and `copied_manifest` both take a pathname and
    realpath it. Editing them is generic-core work this Work is not authorized
    to do, so this module walks and measures through its own descriptors, and
    a conformance case holds its measurement equal to `directory_manifest`'s
    on a tree with no links at all.

    `realpath` IS DELIBERATELY NOT USED. It resolves a link and hands back the
    target, which ACCEPTS the escape rather than refusing it.
    """
    if type(path) is not str or not path or not os.path.isabs(path) \
            or os.path.normpath(path) != path or path.startswith("//"):
        _refuse(f"{what} is one canonical absolute path",
                category="integrity", code="path")
    holder = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    opened = [holder]
    try:
        for name in [one for one in path.split("/") if one]:
            try:
                holder = os.open(name, os.O_PATH | os.O_DIRECTORY
                                 | os.O_NOFOLLOW, dir_fd=holder)
            except OSError as failed:
                _denied(f"{what} is not reachable without following a link "
                        f"({failed.errno}); {name!r} is a link, a file or "
                        f"absent")
            opened.append(holder)
        try:
            return os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=holder)
        except OSError as failed:
            _denied(f"{what} is not readable ({failed.errno})")
    finally:
        for one in opened:
            os.close(one)


def _measured_tree(holder, what, *, prefix="", entries=None, content=None,
                   depth=0, max_files=MAX_REVIEW_FILES, max_bytes=MAX_REVIEW_BYTES):
    """Every regular file under a HELD directory, measured as it is read.

    ONE PASS AND NO SECOND LOOK. The bytes that are digested are the bytes
    that are kept: there is no measure-then-reopen window for a replacement to
    land in, which is the shape `copied_manifest` exists to provide and the
    reason this does not measure with one call and read with another.

    THE SPELLING IS `directory_manifest`'S, deliberately: relative paths sorted
    bytewise, `digest_of_bytes` per file, and `digest(entries)` as the tree
    identity -- because the frozen review recorded its `content_digest` with
    that owner and a second spelling here would be a comparison that could
    never succeed.
    """
    entries = [] if entries is None else entries
    content = {} if content is None else content
    if depth > MAX_REVIEW_DEPTH:
        _refuse(f"{what} nests deeper than this contract measures")
    for name in sorted(os.listdir(holder)):
        held = os.stat(name, dir_fd=holder, follow_symlinks=False)
        relative = name if not prefix else f"{prefix}/{name}"
        if stat.S_ISDIR(held.st_mode):
            try:
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY
                                | os.O_NOFOLLOW, dir_fd=holder)
            except OSError as failed:
                _denied(f"{what} carries {relative!r}, which is not a "
                        f"directory this reader can enter without following a "
                        f"link ({failed.errno})")
            try:
                _measured_tree(child, what, prefix=relative, entries=entries,
                               content=content, depth=depth + 1, max_files=max_files, max_bytes=max_bytes)
            finally:
                os.close(child)
            continue
        if not stat.S_ISREG(held.st_mode):
            _denied(f"{what} carries {relative!r}, which is neither a "
                    f"directory nor a regular file; custody this producer "
                    f"cannot account for is not custody it publishes")
        if len(entries) >= max_files:
            _refuse(f"{what} holds more than the bound of "
                    f"{max_files} files")
        payload = _read_held(holder, name, relative, what, max_bytes=max_bytes)
        entries.append({"path": relative, "bytes": len(payload),
                        "content_digest": digest_of_bytes(payload)})
        content[relative] = payload
    entries.sort(key=lambda one: one["path"].encode("utf-8"))
    total = sum(one["bytes"] for one in entries)
    if total > max_bytes:
        _refuse(f"{what} holds {total} bytes, above the bound of "
                f"{max_bytes}")
    return {"entries": entries, "entry_count": len(entries),
            "total_bytes": total, "tree_digest": digest(entries),
            "content": content}


def retained_preparation_objects(manager, preparation):
    """Read exact object/candidate bytes through frozen, accepted custody."""
    from urllib.parse import urlsplit, unquote
    from baton_v12.worker_manager import frozen_output_of
    from baton_v12.worker_manager.intake import intake_receipt_of
    from baton_v12.worker_manager.manifests import load_manifest

    attempt = preparation["execution_attempt_id"]
    frozen = frozen_output_of(manager, attempt)
    intake = intake_receipt_of(manager, attempt)
    if frozen is None or intake is None or intake["custody"] != "accepted":
        _gap("the preparation has no frozen output in accepted custody")
    for key in ("result_id", "manifest_digest", "disposition"):
        if frozen[key] != preparation["collected"][key]:
            _drifted("the retained preparation collection changed")
    manifest = load_manifest(manager, frozen["manifest_digest"], "resultManifest")
    material = {}
    for name, expected in (("prepared-objects", preparation.get("objects")),
                           ("prepared-candidate", preparation["candidate"]),
                           ("preparation-report", preparation["collected"]["report"])):
        if expected is None:
            _gap(f"preparation {attempt} has no retained prepared-objects artifact; exact apply needs operator disposition of this older result, without automatic rerun or scratch recovery")
        outputs = [one for one in manifest["outputs"] if one["name"] == name]
        if len(outputs) != 1 or outputs[0]["artifact"] is None:
            _gap(f"the preparation declares no retained {name}")
        artifact = outputs[0]["artifact"]
        taken = [one for one in intake["artifacts"] if one["artifact_id"] == artifact["artifact_id"]]
        if len(taken) != 1 or any(artifact[key] != expected[key] or taken[0][key] != expected[key]
                                  for key in ("artifact_id", "content_digest", "bytes")):
            _drifted(f"the {name} artifact disagrees with accepted custody")
        locator = urlsplit(taken[0]["custody_locator"])
        if locator.scheme != "file" or locator.netloc or locator.query or locator.fragment:
            _gap("the preparation object consumer requires local accepted custody")
        holder = _held_directory(unquote(locator.path), name)
        try:
            measured = _measured_tree(holder, name, max_files=len(outputs[0]["content_manifest"]["entries"]), max_bytes=expected["bytes"])
        finally:
            os.close(holder)
        if measured["tree_digest"] != expected["content_digest"] or measured["total_bytes"] != expected["bytes"]:
            _drifted(f"the retained {name} bytes differ from their frozen identity")
        material[name] = measured["content"]
    if set(material["prepared-objects"]) != {"objects.bundle"} or set(material["preparation-report"]) != {"report.json"}:
        _drifted("the preparation object/report outputs have unexpected files")
    report = json.loads(material["preparation-report"]["report.json"])
    if report.get("derived_candidate") != preparation.get("derived_candidate"):
        _drifted("the retained report and adopted derived Git identity disagree")
    return {"bundle": material["prepared-objects"]["objects.bundle"],
            "candidate": material["prepared-candidate"], "derived": report["derived_candidate"]}


def compose_managed_apply_input(destination, *, manager, result, task, output_name):
    from baton_v12.integration import managed_execution
    from baton_v12.worker_manager.source_boundary import nominate_source

    preparation = result["prepared"]["preparation"]
    material = retained_preparation_objects(manager, preparation)
    request = managed_execution.adopt_apply_request({
        "schema": managed_execution.APPLY_REQUEST_SCHEMA, "purpose": "managed-apply", "job_id": result["job_id"],
        "managed_result_id": result["managed_result_id"], "task": task,
        "derived_proposal_id": result["derived_proposal_id"], "derived_result_id": result["derived_result_id"],
        "derived_result_digest": result["derived_result_digest"], "candidate": result["prepared"]["head"],
        "tree": result["prepared"]["tree"], "candidate_content_digest": result["content_digest"],
        "objects_digest": digest_of_bytes(material["bundle"]), "objects_bytes": len(material["bundle"]), "output_name": output_name})
    files = {"managed-apply.json": canonical_text(request).encode(), "objects.bundle": material["bundle"]}
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if os.path.lexists(destination):
        holder = _held_directory(destination, "the retained managed apply input")
        try:
            measured = _measured_tree(holder, "the retained managed apply input", max_files=2, max_bytes=sum(map(len, files.values())))
        finally:
            os.close(holder)
        if measured["content"] != files:
            _drifted("the immutable managed apply input differs from its retained owners")
    else:
        _publish(destination, _destination(destination), [([name], body) for name, body in files.items()])
    return {"request": request, "source": nominate_source(destination)}


def retained_apply_report(manager, request):
    from urllib.parse import unquote, urlsplit
    from baton_v12.worker_manager import frozen_output_of
    from baton_v12.worker_manager.intake import intake_receipt_of
    from baton_v12.worker_manager.manifests import load_manifest
    from baton_v12.integration import managed_execution
    from baton_v12.contracts import job_input_identity

    attempt = request["task"]["execution_attempt_id"]
    frozen, intake = frozen_output_of(manager, attempt), intake_receipt_of(manager, attempt)
    if frozen is None or intake is None or intake["custody"] != "accepted":
        _gap("the managed apply has no accepted frozen report")
    manifest = load_manifest(manager, frozen["manifest_digest"], "resultManifest")
    if any(intake[name] != frozen[name] for name in ("result_id", "manifest_digest")):
        _drifted("the managed apply collection names another frozen result than the "
                 "one custody accepted")
    if manifest["assignment_ref"] != request["task"]["assignment"]:
        _drifted("the managed apply collection names another fixed assignment")
    # W285465 review 2026-09-28T17-12-45Z: THE TWO INPUT IDENTITIES ARE NOT ONE, and this
    # comparison was written when they were. `input_manifest_digest` is the EXACT runtime
    # manifest this worker mounted; `task["input_digest"]` became the JOB PROJECTION when
    # this Work separated them (W202663), so comparing them made every honest managed apply
    # drift -- 197 propagated refusals from `ManagedApplyRuntime.end` in the reviewer's
    # trace, which is the whole stall.
    #
    # WHICH OWNER PROVES WHAT, corrected at review 2026-09-28T17-33-13Z because my first
    # wording claimed the runtime binding for this reader and it does not have it:
    #
    #   THE EXACT RUNTIME BINDING (R) IS THE OUTPUT OWNER'S. `output.record` compares the
    #   frozen result's runtime digest against the attempt's own immutable one, and THAT
    #   comparison is what binds this report to the runtime that produced it. This reader
    #   inherits that chain; it does not re-establish it.
    #
    #   `load_manifest` VALIDATES A DOCUMENT AGAINST ITS CONTENT KEY and refuses a document
    #   of another kind. That is content integrity, and a load that succeeds does NOT by
    #   itself establish that this digest is the INTENDED runtime manifest. An absent
    #   document is still a GAP rather than drift, for the same reason as before: there is
    #   nothing to compare, and saying "another input" about a missing document would name
    #   the wrong fault.
    #
    #   THIS READER'S OWN FACT IS THE JOB CORRESPONDENCE (J), derived from the owned
    #   document with the shipped rule and held against the task. J IS DELIBERATELY COARSER
    #   THAN R: a runtime-only change can leave J identical, which the tuner's
    #   same-Job/wrong-runtime probe demonstrates, so the Job-level negative is what this
    #   predicate keeps and the runtime-level one stays with its own owner. What is gone is
    #   only the false positive between two different facts.
    mounted = load_manifest(manager, manifest["input_manifest_digest"], "inputManifest")
    if mounted is None:
        _gap("the managed apply names an input manifest this manager does not retain")
    from baton_v12.contracts.manifest import names_job_input
    if not names_job_input(mounted, request["task"]["input_digest"]):
        _drifted("the managed apply collection names another Job input than the task it "
                 "was planned under")
    outputs = [one for one in manifest["outputs"] if one["name"] == request["output_name"] and one["artifact"] is not None]
    if len(outputs) != 1:
        _gap("the managed apply did not retain its declared report")
    output = outputs[0]
    artifacts = [one for one in intake["artifacts"] if one["artifact_id"] == output["artifact"]["artifact_id"]]
    if len(artifacts) != 1 or any(artifacts[0][name] != output["artifact"][name] for name in ("artifact_id", "content_digest", "bytes")):
        _drifted("the managed apply report differs from accepted custody")
    locator = urlsplit(artifacts[0]["custody_locator"])
    if locator.scheme != "file" or locator.netloc or locator.query or locator.fragment:
        _gap("the managed apply report requires local accepted custody")
    holder = _held_directory(unquote(locator.path), "the managed apply report")
    try:
        measured = _measured_tree(holder, "the managed apply report", max_files=1, max_bytes=output["artifact"]["bytes"])
    finally:
        os.close(holder)
    if measured["tree_digest"] != output["artifact"]["content_digest"] or set(measured["content"]) != {"managed-apply.json"}:
        _drifted("the managed apply report no longer matches its frozen artifact")
    report = boundaries.document(json.loads(measured["content"]["managed-apply.json"]), "the measured managed apply", required=managed_execution.APPLY_REPORT_MEMBERS)
    expected = {"schema": managed_execution.APPLY_REPORT_SCHEMA, "request_digest": digest(request), "candidate": request["candidate"],
                "tree": request["tree"], "harness_digest": request["task"]["harness_digest"], "command": ["python3", "harness.py"],
                "seconds": request["task"]["execution_limits"]["boundaries"]["host_verification"]["seconds"]}
    if any(report[name] != value for name, value in expected.items()) or type(report["unchanged"]) is not bool:
        _drifted("the managed apply report names another request, candidate, harness or command bound")
    if report["status"] is not None and type(report["status"]) is not int:
        _drifted("the managed apply report has no measured integer status")
    return report, {name: frozen[name] for name in ("result_id", "manifest_digest", "disposition")}


def _read_held(holder, name, relative, what, *, max_bytes=MAX_REVIEW_BYTES):
    """One regular file, proved on the descriptor that reads it."""
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=holder)
    except OSError as failed:
        _denied(f"{what} carries {relative!r}, which is not readable as an "
                f"ordinary file ({failed.errno})")
    try:
        held = os.fstat(handle)
        if not stat.S_ISREG(held.st_mode):
            _denied(f"{what} carries {relative!r}, which is not a regular "
                    f"file")
        if held.st_size > max_bytes:
            _refuse(f"{what} carries {relative!r} at {held.st_size} bytes, "
                    f"above the bound of {max_bytes}")
        os.set_blocking(handle, True)
        payload = b""
        while True:
            chunk = os.read(handle, 65536)
            if not chunk:
                break
            payload += chunk
            if len(payload) > max_bytes:
                _refuse(f"{what} carries {relative!r} above the bound of "
                        f"{max_bytes}")
        if len(payload) != held.st_size:
            _refuse(f"{what} carries {relative!r}, which changed size while "
                    f"it was read")
        return payload
    finally:
        os.close(handle)


def _review_documents(manager, verdict):
    """Every byte of the frozen independent review, out of manager custody.

    W114085. WHAT WAS MISSING AND WHY IT MATTERS. `review.json` carried the
    reviewer's frozen output REFERENCES -- an artifact id, a tree digest and a
    `file://` locator into manager custody -- and a container cannot read a
    host path. So the bundle asserted that an independent review existed and
    gave the runtime no way to read what it said, which is exactly the
    authority a scheduled existing-test change needs.

    THE LOCATOR IS CHECKED, NEVER TRUSTED, AND CONTAINMENT IS PHYSICAL. The
    configured store and the custody directory are each walked from `/` one
    component at a time with `O_NOFOLLOW`, so neither can be reached through a
    link; only then does lexical containment mean anything, because a
    link-free path that is lexically inside a link-free root IS inside it.
    Every byte is then read through the descriptor that walk produced.
    """
    from baton_v12.contracts.manifest import check_uri
    from baton_v12.worker_manager.workspaces import (
        configured_workspace_storage)

    frozen = verdict["review_result"]
    artifacts = frozen["artifacts"]
    if type(artifacts) is not list or len(artifacts) > MAX_REVIEW_OUTPUTS:
        _refuse(f"a frozen review carries at most {MAX_REVIEW_OUTPUTS} "
                f"collected outputs; this one carries {len(artifacts)}")
    storage = configured_workspace_storage(manager).place
    # THE STORE ITSELF, PROVED FIRST. A configured store reached through a
    # link is a store this deployment cannot hold anything to.
    os.close(_held_directory(storage, "the configured workspace store"))
    documents = []
    held = {}
    counted = 0
    measured = 0
    for artifact in sorted(artifacts, key=lambda one: one["output_name"]):
        name = artifact["output_name"]
        if type(name) is not str or not name or "/" in name \
                or name in (".", ".."):
            _refuse("a collected review output is named by one ordinary name")
        check_uri(artifact["locator"], f"review output {name}'s locator")
        if not artifact["locator"].startswith("file:///"):
            _gap(f"review output {name} is not held at a local custody path")
        place = artifact["locator"][len("file://"):]
        what = f"review output {name}'s custody directory"
        if os.path.normpath(place) != place \
                or not (place == storage
                        or place.startswith(storage.rstrip("/") + "/")):
            _gap(f"review output {name} is held at {name_value(place)}, which "
                 f"is not inside the workspace store this deployment "
                 f"configured; a public locator is not host access")
        holder = _held_directory(place, what)
        try:
            copied = _measured_tree(holder, what)
        finally:
            os.close(holder)
        if copied["tree_digest"] != artifact["content_digest"] \
                or copied["total_bytes"] != artifact["bytes"]:
            _drifted(f"review output {name} does not measure to the identity "
                     f"the frozen review recorded for it")
        counted += copied["entry_count"]
        measured += copied["total_bytes"]
        if counted > MAX_REVIEW_FILES or measured > MAX_REVIEW_BYTES:
            _refuse(f"this review materializes {counted} files and "
                    f"{measured} bytes, above the bounds of "
                    f"{MAX_REVIEW_FILES} and {MAX_REVIEW_BYTES}")
        files = []
        for entry in copied["entries"]:
            payload = copied["content"][entry["path"]]
            try:
                rendered = payload.decode("utf-8")
            except UnicodeDecodeError:
                # NOT WRAPPED INTO READABILITY. A reviewer's evaluation of a
                # test change is prose; a review document this producer cannot
                # decode is an operator's case, and encoding it would publish
                # something no runtime can actually read and evaluate.
                _gap(f"review file {name}/{entry['path']} is not UTF-8 text; "
                     f"this build carries the independent review's own words "
                     f"and does not encode material it cannot render")
            files.append({"path": entry["path"], "bytes": entry["bytes"],
                          "digest": _address(payload), "text": rendered})
            held[(name, entry["path"])] = payload
        documents.append({"output_name": name,
                          "tree_digest": copied["tree_digest"],
                          "bytes": copied["total_bytes"],
                          "entry_count": copied["entry_count"],
                          "files": files})
    return {"documents": documents, "content": held}


def _authority_account(job, verdict, attachment, review, table):
    """What the accepted records say about each row that needs saying-about.

    W114085. THE PRODUCER STATES; IT DOES NOT DECIDE. Every grant here names an
    accepted owner's own answer -- today the accepted Job's scheduled test
    scope, which `job_manager/documents` calls "the bounded test-change
    authority a later reviewer and integrator check a proposal against". The
    workload still decides the import.

    AND WHERE NO OWNER EXISTS, THIS REFUSES. A mode change and an executable
    addition have no accepted scope anywhere in this build: the Job carries
    `test_scope` and nothing else per-path. Publishing such a candidate would
    mean either shipping an unauthorized change or inventing the authority for
    it, so the bundle is not published and the gap is named exactly.
    """
    scope = list(job["test_scope"])
    rows = []
    for row in table:
        requires = _required_authority(row, scope)
        if not requires:
            continue
        grants = []
        for requirement in requires:
            entry = _grant(requirement, row["path"], scope)
            if entry is None:
                _gap(f"reviewed path {name_value(row['path'])} requires "
                     f"{requirement} authority and no accepted record in this "
                     f"build supplies it; the accepted Job carries a test "
                     f"scope and no mode or executable scope, so this "
                     f"candidate is refused rather than published without the "
                     f"authority it needs")
            grants.append({"requirement": requirement,
                           "kind": "job-test-scope", "entry": entry})
        rows.append({"path": row["path"], "operation": row["operation"],
                     "base_mode": row["base"]["mode"] if row["base"] else None,
                     "candidate_mode": (row["candidate"]["mode"]
                                        if row["candidate"] else None),
                     "requires": requires, "authorized_by": grants})
    return {"schema": AUTHORITY_SCHEMA,
            "scope": {"job_id": job["job_id"], "stage_id": job["stage_id"],
                      "work_id": job["work_id"],
                      "scope_digest": job["scope_digest"],
                      "test_scope": scope},
            "review": {"verdict_id": verdict["verdict_id"],
                       "attachment_id": verdict["attachment_id"],
                       "disposition": verdict["disposition"],
                       "reviewer_participant":
                           attachment["reviewer_participant"],
                       "result_id": verdict["review_result"]["result_id"],
                       "result_digest": verdict["review_result_digest"],
                       "documents": review["documents"]},
            "paths": rows}


def _within_scope(path, scope):
    """A scope entry is a directory, matched at a COMPONENT boundary."""
    return any(path == one or path.startswith(one.rstrip("/") + "/")
               for one in scope)


def _required_authority(row, scope):
    """What one reviewed row needs somebody to have decided, and nothing else.

    NO FILENAME IS INSPECTED. The accepted scope is the enumeration, so
    membership in it is both what makes a test change need authority and what
    supplies it; a heuristic over names would be this producer inventing the
    reviewed enumeration it is supposed to be carrying.
    """
    needs = set()
    base, candidate = row["base"], row["candidate"]
    if row["operation"] in ("edit", "delete") and _within_scope(row["path"],
                                                                scope):
        needs.add("existing-test")
    if base is not None and candidate is not None \
            and base["mode"] != candidate["mode"]:
        needs.add("mode-change")
    if base is None and candidate is not None \
            and candidate["mode"] == "100755":
        needs.add("executable-addition")
    return sorted(needs)


def _grant(requirement, path, scope):
    """The accepted entry that supplies one requirement, or None."""
    if requirement != "existing-test":
        return None
    for one in scope:
        if _within_scope(path, [one]):
            return one
    return None


def _checked_operands(*, integration_profile, assignment, launch,
                      instructions):
    """The three trusted deployment operands, proved against the account."""
    profile = boundaries.document(integration_profile,
                                  "the configured integration profile",
                                  required=runtime.PROFILE_MEMBERS)
    if profile["schema"] != runtime.PROFILE_SCHEMA:
        _refuse("the configured integration profile declares another schema")
    fixed = boundaries.document(assignment, "the composed integration "
                                "assignment",
                                required=runtime.ASSIGNMENT_MEMBERS)
    if fixed["schema"] != runtime.ASSIGNMENT_SCHEMA:
        _refuse("the composed integration assignment declares another schema")
    for member in ("profile_kind", "profile_version", "instructions_digest"):
        if fixed[member] != profile[member]:
            _refuse(f"the composed assignment's {member} is not the "
                    f"configured profile's; one runtime is launched under one "
                    f"profile")
    # AND THE TWO `profile_kind`s ARE DELIBERATELY NOT COMPARED. The
    # assignment's is the INTEGRATION profile's -- how this deployment
    # integrates one canonical target -- and the account's is the CHECKPOINT
    # profile's, which is how the candidate was produced. They are two
    # vocabularies owned by two components, and this finding's own rule is that
    # identities with different producers do not get collapsed into one member
    # merely because they are often spelled alike. Both travel in the envelope,
    # each under its own producer's name.
    held = boundaries.document(launch, "the expected worker launch",
                               required=launch_module.members_for(launch))
    if held["schema"] not in launch_module.SCHEMAS:
        _refuse("the expected worker launch declares another schema")
    boundaries.text(held["role"], "the expected launch's role")
    if type(instructions) is not bytes:
        _refuse("the profile's instruction bytes are exact bytes")
    if len(instructions) > MAX_INSTRUCTION_BYTES:
        _refuse(f"the profile's instructions are {len(instructions)} bytes, "
                f"above the bound of {MAX_INSTRUCTION_BYTES}")
    if digest_of_bytes(instructions) != profile["instructions_digest"]:
        _refuse("the supplied instruction bytes are not the ones the "
                "configured profile's digest names")
    return {"assignment_digest": runtime.assignment_digest(fixed),
            "launch": {"schema": held["schema"], "role": held["role"],
                       "digest": digest(held)}}


# -- atomic publication -----------------------------------------------------


def _destination(place):
    if type(place) is not str or not place or not os.path.isabs(place):
        _refuse("a bundle destination is one absolute path",
                category="integrity", code="path")
    if os.path.normpath(place) != place or place.endswith("/"):
        _refuse("a bundle destination has one canonical spelling",
                category="integrity", code="path")
    parent = os.path.dirname(place)
    if os.path.realpath(parent) != parent:
        _refuse(f"the bundle destination's parent {name_value(parent)} is "
                f"reached through a link; a publication root is canonical",
                category="integrity", code="path")
    if not os.path.isdir(parent):
        _refuse(f"the bundle destination's parent {name_value(parent)} is not "
                f"a directory this deployment owns", category="refused",
                code="precondition")
    if os.path.lexists(place):
        _refuse(f"{name_value(place)} already exists; an immutable bundle is "
                f"published once and never appended to",
                category="refused", code="operation-collision")
    staging = place + ".incomplete"
    if os.path.lexists(staging):
        _refuse(f"{name_value(staging)} already exists; a previous publication "
                f"stopped and an operator decides what happened to it",
                category="refused", code="operation-collision")
    return staging


def _discard(staging):
    for root, directories, _ in os.walk(staging):
        for one in directories:
            try:
                os.chmod(os.path.join(root, one), STAGING_DIR)
            except OSError:
                pass
    shutil.rmtree(staging, ignore_errors=True)


def _emit(staging, parts, payload):
    place = os.path.join(staging, *parts)
    handle = os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | os.O_NOFOLLOW, STAGING_FILE)
    try:
        written = 0
        while written < len(payload):
            written += os.write(handle, payload[written:])
        os.fsync(handle)
    finally:
        os.close(handle)
    return place


def _sync(place):
    handle = os.open(place, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _publish(place, staging, files):
    """Write, measure, digest -- and only then make any of it reachable.

    THE RENAME IS THE LAST ACT AND EVERY ANSWER PRECEDES IT. Review
    2026-09-07T19:29:28Z [P1]: this renamed first and digested second, so a
    manifest that could not be represented refused AFTER a complete, readable,
    consumable bundle existed at the destination -- and the caller got no
    digest, no nomination, and a retry that collided with the material the
    failed call had left behind. Everything that can refuse now refuses while
    the only thing on disk is a staging directory this function will remove.
    """
    if len(files) > MAX_BUNDLE_FILES:
        _refuse(f"this bundle would hold {len(files)} files and a publication "
                f"manifest is bounded at {MAX_BUNDLE_FILES}; a bundle whose "
                f"own manifest cannot be digested is not published")
    manifest = []
    os.mkdir(staging, STAGING_DIR)
    try:
        for name in (EVIDENCE_DIRECTORY, BLOB_DIRECTORY):
            os.mkdir(os.path.join(staging, name), STAGING_DIR)
        for parts, payload in files:
            _emit(staging, parts, payload)
        for root, directories, names in os.walk(staging):
            for one in names:
                os.chmod(os.path.join(root, one), BUNDLE_FILE)
            _sync(root)
            for one in directories:
                os.chmod(os.path.join(root, one), BUNDLE_DIR)
        os.chmod(staging, BUNDLE_DIR)
        # MEASURED OFF THE STAGED BYTES rather than off what was intended to be
        # written, because the manifest is the publication's identity and an
        # identity derived from the operands would agree with itself.
        manifest = _measured(staging)
        if len(manifest) != len(files):
            _refuse(f"the staged bundle holds {len(manifest)} files and "
                    f"{len(files)} were composed")
        answer = {"manifest": manifest, "bundle_digest": digest(manifest)}
        os.rename(staging, place)
    except BaseException:
        _discard(staging)
        raise
    _sync(os.path.dirname(place))
    return answer


def _measured(staging):
    """Every staged file, read back from its own descriptor."""
    manifest = []
    for root, _, names in os.walk(staging):
        for one in names:
            place = os.path.join(root, one)
            with open(place, "rb") as handle:
                payload = handle.read()
            manifest.append({"path": os.path.relpath(place, staging),
                             "bytes": len(payload),
                             "digest": digest_of_bytes(payload)})
    manifest.sort(key=lambda one: one["path"].encode("utf-8"))
    return manifest


def compose_bundle(destination, *, manager, jobs, authority,
                   checkpoint_profile, integration_profile, assignment,
                   launch, instructions, line_id, proposal_id, runner):
    """Publish one immutable bundle and answer what it measured.

    THE ORDER IS THE CONTRACT. Every accepted owner is re-resolved and every
    disagreement refuses BEFORE the destination is touched; the version-control
    reading happens next, because a missing object must also refuse before
    anything is written; and only then is the material staged and renamed into
    place. Nothing consumable exists at any earlier point.

    WHAT IT RETURNS, AND WHY IT IS THIS. W110774 needs two things at its final
    grant boundary: the measured identity of everything published, and the
    manager's own nomination of the directory it will bind. A path is not a
    capability, so this answers a `NominatedSource` rather than a string.
    """
    boundaries.capability(getattr(manager, "_connection", None),
                          "the Worker Manager store")
    boundaries.capability(getattr(jobs, "_connection", None), "the Job store")
    for method in ("freeze", "validate"):
        boundaries.capability(getattr(checkpoint_profile, method, None),
                              f"the checkpoint profile's {method} capability")
    resolved = _accepted_evidence(manager, jobs, authority, line_id=line_id,
                                  proposal_id=proposal_id,
                                  checkpoint_profile=checkpoint_profile)
    account = resolved["account"]
    operands = _checked_operands(integration_profile=integration_profile,
                                 assignment=assignment, launch=launch,
                                 instructions=instructions)

    # THE LINE'S OWN CUSTODY, PROVED BEFORE IT IS READ. A public locator is not
    # host access: the row's recorded directory identity is compared with what
    # is on disk now, so a line path re-pointed between the manager's record
    # and this read refuses instead of being cloned into a bundle.
    line = resolved["line"]
    workspace = _repository(line["line_path"], "the private line repository")
    proved = _custody(workspace, line)
    # 06O: the checkpoint's objects are read from Baton's own line repository
    # beside the recorded workspace; host Git never opens the worker's.
    repository = line_git(line["line_path"])
    owned = os.lstat(repository)

    # THE EXTRACTION IS BOUND TO ONE DIRECTORY, AND THE ACCOUNT IS RESOLVED
    # AGAIN AFTER IT. These are two different questions and the correction
    # history is why they are both here.
    #
    # Review 2026-09-07T19:29:28Z [P1]: the line was nominated once, before the
    # reads, and nothing looked again. Review 2026-09-07T19:51:54Z [P1]: the
    # answer to that -- nominating a second time -- is DETECTION and not the
    # binding the first review asked for, and a substitution restored before
    # the second look publishes with both measurements agreeing. I described
    # that check as if it closed the finding; it did not.
    #
    # So the reads now go through a DESCRIPTOR. It names one inode for as long
    # as it is open and the pathname is no longer part of any command, so
    # re-pointing the name cannot redirect a read. The second nomination and
    # the complete owner re-resolution below are KEPT, because they answer
    # whether the manager's own account still agrees -- which the binding does
    # not. W110774's grant check at the final start boundary remains separate.
    evidence = resolved["checkpoint"]["evidence"]
    directory = os.open(repository, os.O_RDONLY | os.O_DIRECTORY
                        | os.O_NOFOLLOW)
    try:
        opened = os.fstat(directory)
        # THE WINDOW BETWEEN PROVING AND OPENING, which this one does close:
        # the nomination answered about a name and this answers about the
        # descriptor every later read goes through, so a swap between the two
        # acts refuses here rather than being read from.
        if (opened.st_dev, opened.st_ino) != (owned.st_dev, owned.st_ino):
            _drifted("the directory this producer opened is not the one it "
                     "nominated")
        table = reviewed_path_table(runner, directory, evidence)
    finally:
        os.close(directory)
    again = _accepted_evidence(manager, jobs, authority, line_id=line_id,
                               proposal_id=proposal_id,
                               checkpoint_profile=checkpoint_profile)
    for name in ("account", "checkpoint", "line", "documents"):
        if again[name] != resolved[name]:
            _drifted(f"the accepted {name} changed while this bundle was "
                     f"being extracted")
    after = _custody(workspace, again["line"])
    if (after.device, after.inode) != (proved.device, proved.inode):
        _drifted(f"the private line at {name_value(repository)} was replaced "
                 f"while this bundle was being extracted")
    if digest([one["path"] for one in table["paths"]]) \
            != account["path_set_digest"]:
        _refuse("the composed path table is not the accepted path set")

    # W114085: THE REVIEW'S OWN BYTES AND THE AUTHORITY ACCOUNT, both composed
    # BEFORE anything is staged, so a candidate whose authority no accepted
    # record supplies refuses with nothing on disk. Nothing is copied to get
    # them: the custody tree is measured and read in one descriptor-bound
    # pass, so there is no scratch directory and no second look.
    review = _review_documents(manager, resolved["verdict"])
    authority = _authority_account(resolved["documents"]["job.json"],
                                   resolved["verdict"],
                                   resolved["attachment"], review,
                                   table["paths"])

    documents = dict(resolved["documents"])
    documents[AUTHORITY_DOCUMENT] = authority
    files = []
    references = []
    for name in EVIDENCE_DOCUMENTS:
        payload = _canonical(documents[name], f"evidence {name}")
        # THE BOUND THIS MODULE DECLARED AND DID NOT CHECK. Review
        # 2026-09-07T19:29:28Z: `MAX_EVIDENCE_BYTES` existed in both spellings
        # of the contract and no producer path enforced it.
        if len(payload) > MAX_EVIDENCE_BYTES:
            _refuse(f"evidence {name} is {len(payload)} bytes, above the bound "
                    f"of {MAX_EVIDENCE_BYTES}")
        references.append({"name": name, "digest": _address(payload),
                           "bytes": len(payload)})
        files.append(((EVIDENCE_DIRECTORY, name), payload))
    envelope = {"schema": BUNDLE_SCHEMA,
                "assignment_digest": operands["assignment_digest"],
                "launch": operands["launch"],
                "eligibility": dict(account),
                "checkpoint": dict(resolved["checkpoint"]),
                "evidence": references,
                "instructions": {"digest": _address(instructions),
                                 "bytes": len(instructions)},
                "paths": table["paths"]}
    body = _canonical(envelope, "the bundle envelope")
    if len(body) > MAX_ENVELOPE_BYTES:
        _refuse(f"the composed envelope is {len(body)} bytes, above the bound "
                f"of {MAX_ENVELOPE_BYTES}")
    files.append(((ENVELOPE_DOCUMENT,), body))
    files.append(((INSTRUCTIONS_DOCUMENT,), instructions))
    for address, payload in sorted(table["blobs"].items()):
        files.append(((BLOB_DIRECTORY, address), payload))

    envelope_digest = digest_of_bytes(body)
    staging = _destination(destination)
    published = _publish(destination, staging, files)
    return {"root": destination,
            "bundle_digest": published["bundle_digest"],
            "envelope_digest": envelope_digest,
            "manifest": published["manifest"],
            "source": nominate_source(destination),
            "path_count": len(table["paths"]),
            "blob_bytes": table["total_bytes"],
            # W156162 [P1]: AND WHICH JOB THIS BUNDLE PROVED OWNS THE WORK.
            # `_job_evidence` already resolved it -- the one Job whose
            # implementation stage carries admission's own `work_id`, bound to
            # the scope digest admission resolved -- and it was published inside
            # the bundle while every host caller had to take its caller's word
            # for which Job it was serving. Answering it here means a carrier
            # can be compared against the owner rather than against a label.
            "job_id": resolved["documents"]["job.json"]["job_id"],
            "eligibility": dict(account)}


def _canonical(document, what):
    from baton_v12.contracts.canonical import canonical_bytes

    try:
        return canonical_bytes(document)
    except ContractRefusal:
        raise
    except (TypeError, ValueError):
        _refuse(f"{what} is not one canonically representable document")


def _address(payload):
    return digest_of_bytes(payload).split(":", 1)[1]


# ---------------------------------------------------------------------------
# W161230 slice2, CHECKPOINT A.1: the PREPARATION input.
#
# The same publication discipline as `compose_bundle` -- staged, measured off
# the staged bytes, renamed into place, immutable afterwards -- for the input a
# managed preparation actually consumes.

PREPARATION_REQUEST_DOCUMENT = "preparation-request.json"
PREPARATION_SOURCE_DIRECTORY = "source"
# THE ONE EXPORTED OBJECT FILE. Spelled the same on both sides;
# a conformance case holds the two equal.
PREPARATION_OBJECTS = "objects.bundle"


def _preparation_tree_digest(measured):
    """`reconciliation_task.measure`'s tree digest, computed here.

    The consuming container imports no manager, so the digest it can reproduce
    is one built from the standard library alone. Every member below is that
    reader's: `path`, `content_digest`, `bytes`, sorted by path, canonicalised
    with sorted keys and no spaces.
    """
    entries = sorted(({"path": one["path"],
                       "content_digest": one["digest"],
                       "bytes": one["bytes"]} for one in measured),
                     key=lambda one: one["path"])
    body = json.dumps(entries, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return digest_of_bytes(body.encode("utf-8"))


def published_preparation_request(place):
    """The request a published input was composed over, READ BACK.

    W161230 review claim169283. THE BUNDLE IS THE DURABLE RECORD OF WHAT WAS
    ASKED, and it is the only one. `preparation_intent_of` persists the child
    Work and the request's DIGEST -- not the request document and not the
    target revision it pinned. So a resumed sweep that RECOMPOSED its operands
    from a newer canonical target would be refused by that digest forever and
    would never resume: the refusal would be correct and the orchestration
    would be stuck behind it.

    What a resumed sweep must do instead is RECOVER the request it already
    published and hold it to the digest the intent committed. This is that
    read: one bounded, no-follow read of the immutable document
    `compose_preparation_input` wrote, adopted through the request's own
    composer so what comes back has passed the same rules it did going in.

    ABSENCE IS AN ANSWER. A published input that is not there is not an empty
    request: it means this orchestration has nothing to recover, which a
    caller with a committed intent must treat as a missing durable record
    rather than as permission to compose a new one.
    """
    from baton_v12.integration import managed_execution

    holder = _held_directory(place, "a published preparation input")
    try:
        try:
            os.stat(PREPARATION_REQUEST_DOCUMENT, dir_fd=holder,
                    follow_symlinks=False)
        except OSError:
            return None
        payload = _read_held(holder, PREPARATION_REQUEST_DOCUMENT,
                             PREPARATION_REQUEST_DOCUMENT,
                             "a published preparation input")
    finally:
        os.close(holder)
    try:
        document = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as broken:
        _refuse(f"the published preparation request is not one readable "
                f"document: {broken}", category="integrity", code="schema")
    return managed_execution.adopt_preparation_request(document)


def compose_preparation_input(destination, *, request, runner, repository,
                              sources=None):
    """Publish the semantic request and the ACCEPTED IMMUTABLE OBJECTS.

    REVIEW claim168049 [P1]: the first form published already-constructed
    `combined`/`base`/`isolated` TREES, which put the merge on this side of the
    boundary. Selected composition sequence 5 allows only read-only identity
    and OBJECT EXPORT on the coordinator; the merge, the preparation and the
    harness execution belong at the worker. A container handed a finished
    combined tree cannot derive anything, cannot retain the target\'s own
    changes, and can never meet a conflict -- so its success would say nothing
    about where that content came from.

    SO WHAT TRAVELS IS OBJECTS, NOT ANSWERS. This runs ONE read-only export
    over the retained line -- a bundle carrying exactly the three accepted
    revisions and nothing else -- and the worker derives the states from it.
    The export names the revisions explicitly, so the objects a preparation can
    reach are bounded by what was accepted rather than by whatever the line
    happens to hold.

    `request` arrives WITHOUT its `input_digest`: that member is this
    function\'s answer, not its operand, because a caller that supplied one
    would be asserting a measurement it did not take.
    """
    if type(request) is not dict:
        _refuse("a preparation request is one document")
    if "input_digest" in request:
        _refuse("a preparation request's input digest is MEASURED here, not "
                "supplied; a caller that passed one would be asserting a "
                "measurement it did not take")
    source = request.get("source")
    if type(source) is not dict:
        _refuse("a preparation request names its source objects")
    revisions = [source.get(one) for one in ("base", "candidate",
                                             "target_revision")]
    for one in revisions:
        if type(one) is not str or len(one) != 40:
            _refuse(f"{name_value(one)} is not one full object name; a "
                    f"preparation exports an immutable snapshot")
    held = _repository(repository, "the private line repository")

    # THE EXPORT IS READ-ONLY WITH RESPECT TO THE RETAINED LINE, and that is
    # why it goes through a repository this function owns rather than through
    # the line itself. A bundle needs REFERENCES to carry, and the accepted
    # revisions are bare object names -- so naming them would either refuse
    # ("empty bundle") or require writing refs into somebody else\'s line.
    # Neither is acceptable: sequence 5 gives the coordinator a read and an
    # object export, not a write.
    #
    # So a private bare repository is created, the line is READ into it, the
    # three accepted names are pointed at THERE, and the bundle is built from
    # those refs alone -- which bounds the exported objects to exactly what
    # those three revisions reach.
    export = destination + ".objects"
    if os.path.lexists(export):
        _refuse(f"{name_value(export)} already exists; a previous export "
                f"stopped and an operator decides what happened to it",
                category="refused", code="operation-collision")
    os.mkdir(export, STAGING_DIR)
    try:
        # 07C: the export store is bare and Baton made it here.
        _run(runner, export, host_git.fresh("init", "--quiet", "--bare", export),
             "the private export store")
        _run(runner, export, host_git.bare(export, "fetch", "--quiet",
                                           held, "+refs/*:refs/line/*"),
             "reading the retained line")
        for name, revision in zip(("base", "candidate", "target"), revisions):
            _run(runner, export,
                 host_git.bare(export, "update-ref",
                               "refs/accepted/" + name, revision),
                 f"naming the accepted {name}")
        exported = _run(runner, export,
                        host_git.bare(export, "bundle", "create", "-",
                                      "refs/accepted/base", "refs/accepted/candidate",
                                      "refs/accepted/target"),
                        "the accepted object export")
    finally:
        shutil.rmtree(export, ignore_errors=True)
    if not exported:
        _gap("the retained line exported no objects for the accepted "
             "revisions")

    place = destination
    staging = _destination(place)
    os.mkdir(staging, STAGING_DIR)
    try:
        os.mkdir(os.path.join(staging, PREPARATION_SOURCE_DIRECTORY),
                 STAGING_DIR)
        _emit(staging, [PREPARATION_SOURCE_DIRECTORY, PREPARATION_OBJECTS],
              exported)
        for name, payload in sorted((sources or {}).items()):
            check_relative_path(name, "a preparation source artifact")
            if type(payload) is not bytes:
                _refuse(f"the source artifact {name_value(name)} is not bytes")
            parts = [PREPARATION_SOURCE_DIRECTORY] + name.split("/")
            for depth in range(1, len(parts)):
                holding = os.path.join(staging, *parts[:depth])
                if not os.path.isdir(holding):
                    os.mkdir(holding, STAGING_DIR)
            _emit(staging, parts, payload)
        # MEASURED FIRST, WITH NO REQUEST PRESENT. This is the whole
        # non-circularity: what `input_digest` describes is a tree the request
        # is not part of.
        #
        # AND IT IS MEASURED THE WAY THE CONSUMER MEASURES. The worker cannot
        # import `contracts.digest`, so an `input_digest` in this manager's own
        # manifest shape would be one neither side could check against the
        # other. `_preparation_tree_digest` is the worker's canonicalisation,
        # spelled here because the consumer is a container that imports no
        # manager -- and held equal to `reconciliation_task.measure` by a
        # conformance case rather than by this comment.
        sourced = _measured(os.path.join(staging,
                                         PREPARATION_SOURCE_DIRECTORY))
        input_digest = _preparation_tree_digest(sourced)
        composed = dict(request, input_digest=input_digest)
        _emit(staging, [PREPARATION_REQUEST_DOCUMENT],
              json.dumps(composed, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False)
              .encode("utf-8"))
        for root, directories, names in os.walk(staging):
            for one in names:
                os.chmod(os.path.join(root, one), BUNDLE_FILE)
            _sync(root)
            for one in directories:
                os.chmod(os.path.join(root, one), BUNDLE_DIR)
        os.chmod(staging, BUNDLE_DIR)
        manifest = _measured(staging)
        answer = {"manifest": manifest, "bundle_digest": digest(manifest),
                  "input_digest": input_digest, "request": composed,
                  "source_manifest": sourced}
        os.rename(staging, place)
    except BaseException:
        _discard(staging)
        raise
    _sync(os.path.dirname(place))
    return answer
