"""Read-only, exact-operation observations of the credential-free verifier.

Only admitted private-verifier requests and host-owned stream receipts are read.
Provider exchanges, worker output and arbitrary error prose are never inputs.
"""
import hashlib
import os
import stat

from ..contracts import ContractRefusal, digest
from . import private_verifier as contract
from .store import replayed_as_signed

SCHEMA = "baton.verifier-observation/1"
EXCERPT_BYTES = 2048
SETUP_CAUSES = frozenset(("tool-unavailable", "python-incompatible", "venv-absent", "venv-incomplete",
    "venv-stale", "venv-foreign", "venv-broken", "lock-invalid", "wheels-unavailable", "dependency-invalid",
    "scratch-not-disk", "scratch-unwritable", "scratch-noexec", "interpreter-probe-failed",
    "shebang-probe-failed", "setup-timed-out", "setup-unknown"))


def _storage(control, request, phase):
    kind = "private-verifier-storage/1"
    return replayed_as_signed(control, kind + ":" + digest(request).split(":")[-1] + ":" + phase,
                              kind, what="verifier diagnostic custody")


def _stream(receipt, *, count, truncated, name):
    answer = dict(output_name=name, availability="unavailable", excerpt=None, locator=None,
                  bytes=None, truncated=truncated, excerpt_truncated=False)
    if not isinstance(receipt, dict):
        return answer
    path, size = receipt.get("locator"), receipt.get("bytes")
    if type(path) is not str or not os.path.isabs(path) or os.path.realpath(path) != path or type(size) is not int or size < 0 or type(count) is not int or count < size:
        return answer
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                return answer
            hasher, excerpt, remaining = hashlib.sha256(), b"", size
            while remaining:
                block = source.read(min(65536, remaining))
                if not block:
                    return answer
                remaining -= len(block)
                hasher.update(block)
                excerpt += block[:max(0, EXCERPT_BYTES - len(excerpt))]
            if source.read(1) or "sha256:" + hasher.hexdigest() != receipt.get("digest"):
                return answer
    except OSError:
        return answer
    return dict(answer, availability="retained", excerpt=excerpt.decode("utf-8", "replace"),
                locator=path, bytes=size, truncated=count > size, excerpt_truncated=size > EXCERPT_BYTES)


def _report(control, wanted):
    identity = wanted["identity"]
    answer = dict(schema=SCHEMA, producer_attempt=identity["producer_attempt"], attempt_id=identity["attempt"],
        operation=identity["operation"], purpose=identity["purpose"], request_digest=digest(wanted),
        command=wanted["command"]["argv"], cwd=wanted["command"]["cwd"], outcome="unavailable",
        setup_cause=None, setup_step=None, prepare_exit_status=None, exit_status=None, timed_out=None, command_started=None, streams=[])
    service = contract.Service(control, resources=None, engine=None, custody=None)
    seen = service._result(wanted)
    if seen is None:
        return answer
    seen = contract.result(seen)
    runtime, lease = service._read(wanted, "runtime"), service._read(wanted, "lease")
    if runtime is None or lease is None:
        return answer
    contract.validate_binding(wanted, seen, runtime_id=runtime["id"], generation=lease["generation"], evidence_digest=seen["evidence"]["manifest_digest"])
    answer.update(exit_status=seen["exit_status"], timed_out=seen["timed_out"], command_started=seen["command_started"])
    if seen["cancelled"]:
        answer["outcome"] = "cancelled"
    elif seen["interrupted"]:
        answer["outcome"] = "interrupted"
    elif seen["context"] == "refused" and not seen["command_started"]:
        answer["outcome"] = "setup-failed"
    elif seen["timed_out"]:
        answer["outcome"] = "timed-out"
    elif seen["command_started"] and seen["exit_status"] is not None:
        answer["outcome"] = "command-failed" if seen["exit_status"] else "command-exited"
    else:
        answer["outcome"] = "not-run" if not seen["command_started"] else "unavailable"
    diagnostic = _storage(control, wanted, "setup-diagnostic")
    if (isinstance(diagnostic, dict) and diagnostic.get("schema") == "baton.verifier-setup-diagnostic/1"
            and diagnostic.get("request_digest") == digest(wanted) and diagnostic.get("job") == identity["job"]
            and diagnostic.get("phase") == identity["stage"] and diagnostic.get("command_started") is False
            and diagnostic.get("cause") in SETUP_CAUSES and answer["outcome"] == "setup-failed"):
        answer["setup_cause"] = diagnostic["cause"]
        if diagnostic.get("step") == "prepare-and-probe":
            answer["setup_step"] = diagnostic["step"]
        if type(diagnostic.get("prepare_exit_status")) is int:
            answer["prepare_exit_status"] = diagnostic["prepare_exit_status"]
    # A timed-out/uncertain exec can retain streams without proving command start.
    command_streams = _storage(control, wanted, "command-streams")
    phases = ("prepare", "command") if seen["command_started"] or command_streams is not None else ("prepare",)
    for phase in phases:
        locators = _storage(control, wanted, phase + "-stream-locators") or {}
        streams = _storage(control, wanted, phase + "-streams") or {}
        for stream in ("stdout", "stderr"):
            name = "verifier:" + identity["operation"] + ":" + phase + "-" + stream
            answer["streams"].append(_stream(locators.get(stream), count=streams.get(stream + "_bytes"),
                truncated=streams.get("truncated", seen["evidence"]["truncated"]), name=name))
    return answer


def reports(control, stage):
    """Historical operations remain separately attributed, never used as current facts."""
    attempts = {row["attempt_id"] for row in stage.get("episodes", [])}
    attempts.add(stage.get("attempt_id"))
    answers = []
    for operation in control.operation_ids("private-verifier-request"):
        wanted = replayed_as_signed(control, operation, "private-verifier-request", what="verifier request")
        if not isinstance(wanted, dict):
            continue
        identity = wanted.get("identity", {})
        if (identity.get("job") != stage["job_id"] or identity.get("stage") != stage["stage_id"]
                or identity.get("producer_attempt") not in attempts):
            continue
        try:
            wanted = contract.request(wanted)
            if contract.request_of(control, identity["operation"]) != wanted:
                continue
            answers.append(_report(control, wanted))
        except (ContractRefusal, KeyError, TypeError, ValueError):
            answers.append(dict(schema=SCHEMA, producer_attempt=identity.get("producer_attempt"),
                attempt_id=identity.get("attempt"), operation=identity.get("operation"), outcome="unavailable", streams=[]))
    return answers
