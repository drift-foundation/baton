"""Read-only, Run-local review rounds from retained owner records (04N)."""
import json
import os
import sqlite3

from ..contracts import ContractRefusal
from ..records import read_rows
from ..worker_manager import review_cycles
from . import episodes, native_handoffs


# What a store that cannot answer for its corrections gathers: every Job reads
# unknown ('?'), never zero and never a failed status read.
UNAVAILABLE = "unavailable"


def corrections(store):
    """Every committed correction, gathered in ONE pass for a status build:
    {job_id: {verdict_id: corrected_at}}, or UNAVAILABLE."""
    held = {}
    try:
        for row in read_rows(store._connection, "operations", equal=(("kind", episodes.CORRECT_KIND), ("state", "committed"))):
            correction = json.loads(row["result"])
            held.setdefault(correction["job_id"], {}).setdefault(correction["verdict_id"], correction["corrected_at"])
    except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
        return UNAVAILABLE
    return held


def review_rounds(store, control, job_id, stages, *, gathered=None):
    """Count distinct returned reviews/findings since the last acceptance.

    A correction is the consequence of a verdict, not another review round.
    Finding continuations likewise do not count again. No inherited Run history
    or policy allowance is a count. Missing/refused evidence stays unknown.

    A store that cannot answer (`sqlite3.Error`) is unknown too: this Job
    reads '?' and the status read goes on. `gathered` is `corrections(store)`,
    taken once per status build; without it this Job's are gathered alone.
    """
    if control is None:
        return None
    try:
        events = {}
        accepted = []
        for stage in stages:
            for episode in stage["episodes"]:
                attempt = episode["attempt_id"]
                if stage["kind"] in ("review", "design-review"):
                    for verdict in review_cycles.verdicts_for_attempt(control, attempt):
                        if verdict["disposition"] == "accepted":
                            accepted.append(verdict["recorded_at"])
                        elif verdict["disposition"] == "changes-requested":
                            events[verdict["verdict_id"]] = verdict["recorded_at"]
                yielded = native_handoffs.yield_of(store, stage["stage_id"], episode["episode"])
                if yielded and yielded["kind"] == "finding-request":
                    operation = store.operation_record(native_handoffs.yield_operation_id(stage["stage_id"], episode["episode"]))
                    events[yielded["message_id"]] = operation["settled_at"]
        # A committed correction remains evidence even if its historical review
        # attachment is unavailable. Use the same verdict identity to deduplicate.
        if gathered is None:
            gathered = {}
            for row in read_rows(store._connection, "operations", equal=(("kind", episodes.CORRECT_KIND), ("state", "committed"), ("result.job_id", job_id))):
                correction = json.loads(row["result"])
                if correction["job_id"] == job_id:
                    gathered.setdefault(job_id, {}).setdefault(correction["verdict_id"], correction["corrected_at"])
        if gathered == UNAVAILABLE:
            return None
        for verdict_id, corrected_at in gathered.get(job_id, {}).items():
            events.setdefault(verdict_id, corrected_at)
        boundary = max(accepted, default="")
        if boundary and any(when == boundary for when in events.values()):
            return None  # timestamp precision cannot order these decisions
        return sum(when > boundary for when in events.values())
    except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
        return None


SUPERSESSIONS = ("correction", "owner-continue")


def superseded_attempts(store, control, job_id, stages):
    """Job 055: why each superseded implementation attempt of one Run ended.

    A correction round ends its implementation episode `superseded-by-
    correction`; the owner's continue after a correction hold (`run
    start-phase --phase implementation`) ends it `owner-started`. Neither is
    a failure, and an attempt row that only had the failure-cause shape read
    "no specific diagnostic recorded" for every one of 04R's 25 rounds. Each
    entry names the changes-requested verdict that superseded the attempt,
    the review attempt that returned it and that verdict's retained findings
    (from the Worker Manager's typed verdict reader; `None` when `control` is
    absent or cannot prove it). A read; a store that cannot answer gives [].
    """
    from . import correction_hold
    by_kind = {stage["kind"]: stage for stage in stages
               if stage.get("job_id") == job_id and stage.get("kind") in ("implementation", "review")}
    if "implementation" not in by_kind:
        return []
    implementation = {one["episode"]: one for one in by_kind["implementation"]["episodes"]}
    reviews = by_kind.get("review", {}).get("episodes", [])

    def verdict_facts(verdict_id, review_attempt=None, findings=None):
        verdict = None
        if control is not None:
            try:
                verdict = review_cycles.verdict_of(control, verdict_id)
            except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
                verdict = None
        if verdict is not None:
            review_attempt = verdict["review_result"]["attempt_id"]
            held = correction_hold._findings(verdict)
            findings = held["locator"] if held else None
        review = next((one for one in reviews if one["attempt_id"] == review_attempt), None)
        return {"verdict_id": verdict_id, "review_attempt_id": review_attempt,
                "review_episode": review["episode"] if review else None,
                "findings": findings}

    found = []
    try:
        for row in read_rows(store._connection, "operations", equal=(("kind", episodes.CORRECT_KIND), ("state", "committed"))):
            correction = json.loads(row["result"])
            ended = implementation.get((correction.get("ended") or {}).get("implementation"))
            if correction.get("job_id") != job_id or ended is None \
                    or ended["ended_state"] != episodes.CORRECTION_ENDING:
                continue
            review = next((one for one in reviews if one["episode"] == correction["ended"].get("review")), None)
            found.append(dict(attempt_id=ended["attempt_id"], episode=ended["episode"], by="correction", hold_reason=None,
                              checkpoint_id=correction["checkpoint_id"],
                              **verdict_facts(correction["verdict_id"], review["attempt_id"] if review else None)))
        from .owner_phase_start import ENDING as OWNER_STARTED
        for held in correction_hold.holds_of(store, job_id):
            bound = (held.get("bound") or {}).get("implementation") or {}
            ended = implementation.get(bound.get("episode"))
            if ended is None or ended["attempt_id"] != bound.get("attempt_id") \
                    or ended["ended_state"] != OWNER_STARTED:
                continue
            verdict = held.get("verdict") or {}
            found.append(dict(attempt_id=ended["attempt_id"], episode=ended["episode"], by="owner-continue",
                              hold_reason=held.get("reason"), checkpoint_id=verdict.get("checkpoint_id"),
                              **verdict_facts(verdict.get("verdict_id"), verdict.get("attempt_id"),
                                              (verdict.get("findings") or {}).get("locator"))))
    except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
        return []
    return sorted(found, key=lambda one: one["episode"])


# 094 (owner 2026-12-22): THE RECORDED EXCHANGE of one Run -- what each
# attempt handed in -- read from the records that already hold it, for the
# one composer (`tools.job_observation.run_rounds`) behind the TUI Details and
# `job rounds`. Nothing is stored for it:
#   * an implementer's report is its sealed result's `baton.git-proposal/1`
#     recap (`failure_analysis.turn_recap`) and the files its retained worker
#     response lists (`review_response._claimed_files`, read from custody);
#   * a reviewer's verdicts are `review_cycles.verdicts_for_attempt`, each
#     one's findings the `findings.txt` (the prose `claude_agent._review`
#     writes) in the directory its `findings` artifact locator names, and the
#     attachments those findings cite are its own retained response's files,
#     read by the same reader. Which phase reviews which is `stage_roles`'.
# A file that is missing or unreadable is said, with its path; it never fails
# the read. An attempt whose records refuse says so on that attempt alone.
FINDINGS_FILE = "findings.txt"
FINDINGS_REPORT = "report.json"
MAX_SHOWN_BYTES = 4 * 1024 * 1024


def _text_file(path):
    """`{path, text, problem}` of one retained text file: its whole text, or
    `text` None and the problem in plain words."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_SHOWN_BYTES + 1)
    except FileNotFoundError:
        return {"path": path, "text": None, "problem": "the file is missing"}
    except OSError as error:
        return {"path": path, "text": None, "problem": "the file cannot be read (" + (error.strerror or type(error).__name__) + ")"}
    if len(raw) > MAX_SHOWN_BYTES:
        return {"path": path, "text": None, "problem": "the file is larger than %d MiB; open it directly" % (MAX_SHOWN_BYTES >> 20)}
    return {"path": path, "text": raw.decode("utf-8", errors="replace"), "problem": None}


def findings_text(locator):
    """A verdict's findings: `findings.txt` in its retained `findings` directory,
    else the `findings` member of the `report.json` beside it."""
    from urllib.parse import unquote, urlsplit
    if not isinstance(locator, str) or not locator:
        return {"path": None, "text": None, "problem": "no findings are retained with this verdict"}
    place = urlsplit(locator)
    if place.scheme != "file" or place.netloc:
        return {"path": locator, "text": None, "problem": "the findings are not in local custody"}
    folder = unquote(place.path)
    held = _text_file(os.path.join(folder, FINDINGS_FILE))
    if held["text"] is not None or held["problem"] != "the file is missing":
        return held
    report = _text_file(os.path.join(folder, FINDINGS_REPORT))
    try:
        findings = json.loads(report["text"])["findings"] if report["text"] is not None else None
    except (ValueError, TypeError, KeyError):
        findings = None
    return dict(report, text=findings, problem=None) if isinstance(findings, str) else held


def _response(control, attempt_id, review=False):
    """What one attempt handed in: `{recap, files, problem}`, or None when it sealed no result. `recap` is the
    implementer's `baton.git-proposal/1` recap; `files` every file its retained worker response lists (for a
    review, the attachments its findings cite), each read from sealed custody through the one reader
    (`review_response._claimed_files`) and each with its own problem, so one unreadable file hides no other. A
    REVIEW's problems name the review's recovery (`review_response.refuse_review`), not an implementation's."""
    from .. import worker_response
    from ..worker_manager import manifests, output, review_response
    from .failure_analysis import turn_recap
    frozen = output.frozen_output_of(control, attempt_id)
    if frozen is None:
        return None
    held = {"recap": turn_recap(control, attempt_id), "files": [], "problem": None}
    result = manifests.load_manifest(control, frozen["manifest_digest"], "resultManifest")
    if result is None or not any(worker_response.SCHEMA in (one.get("result_metadata") or {}) for one in result["outputs"]):
        return held
    try:
        claim, read = review_response._claimed_files(result, attempt_id, review_response.refuse_review if review else None)
    except ContractRefusal as refusal:
        held["problem"] = refusal.message
        return held
    for name in sorted(claim):
        if name == worker_response.NAME:
            continue
        try:
            held["files"].append({"name": name, "text": read(name, worker_response.MAX_FILE).decode("utf-8", errors="replace"), "problem": None})
        except ContractRefusal as refusal:
            held["files"].append({"name": name, "text": None, "problem": refusal.message})
    return held


def _reviewed_attempt(control, checkpoint_id):
    """The producer attempt whose checkpoint a verdict judged: the checkpoint's writer's attempt, or None."""
    from ..worker_manager import review_cycles
    try:
        checkpoint = review_cycles.checkpoint_of(control, checkpoint_id)
        return review_cycles.writer_of(control, checkpoint["writer_id"])["runtime_attempt_id"]
    except (ContractRefusal, KeyError, TypeError):
        return None


def _verdicts(control, attempt_id):
    from ..worker_manager import review_cycles
    from .correction_hold import _findings
    found = []
    for verdict in review_cycles.verdicts_for_attempt(control, attempt_id):
        locator = (_findings(verdict) or {}).get("locator")
        found.append({"verdict_id": verdict["verdict_id"], "disposition": verdict["disposition"],
                      "recorded_at": verdict["recorded_at"], "reviewed_attempt": _reviewed_attempt(control, verdict.get("checkpoint_id")),
                      "findings": findings_text(locator)})
    return found


def _stage_records(store, job_id):
    """The Run's frozen stage records (`stage_roles.job_stages`), or () when they cannot be read: each stage is
    then read by its key alone (`stage_roles.key_stage`)."""
    from . import stage_roles
    try:
        return stage_roles.job_stages(store, job_id)
    except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError):
        return ()


def exchange(store, control, job_id):
    """`{job_id, stages: [{stage_id, kind, review, producer, judges, attempts: [...]}]}`: every attempt of every phase of one
    Run, oldest first, with what it handed in (`report`; a reviewer's also its `verdicts`; `problem` when its
    records refuse). `review`, `producer` and `judges` (the key of the producer a review judges) are `stage_roles`'
    answers. 09R: each attempt's `yielded` (it handed the phase off, `native_handoffs.yield_of`) and `delivered`, the
    mail message ids its launch delivery carried (`mail_delivery.launch_delivered`; None when unreadable). 09W: and
    `published`, the mail published into its inbox exchange during its turn (`mail_delivery.published_to`), and
    `handled`, the mail its catch-up attachment marked handled (`mail_delivery.handled_by`); None when unreadable."""
    from . import mail_delivery, native_handoffs, stage_roles
    from .episodes import episodes_of
    from .scheduler import stage_record
    from .submission import stages_of
    records = _stage_records(store, job_id)
    try:
        publications = mail_delivery.mail_publications(store, job_id)
    except (sqlite3.Error, ContractRefusal, ValueError, TypeError, KeyError):
        publications = None     # unreadable, never a guess: no publication or handling is claimed
    stages = []
    for stage in stages_of(store, job_id):
        record = stage_record(store, stage, records)
        review = stage_roles.is_review(record)
        judged = stage_roles.pair(records or stage_roles.KEYED.values(), record) if review else None
        attempts = []
        for row in episodes_of(store, stage["stage_id"]):
            attempt = {"attempt_id": row["attempt_id"], "episode": row["episode"], "opened_at": row["opened_at"],
                       "ended_at": row["ended_at"], "ending": row["ended_state"], "problem": None, "delivered": None,
                       "published": None, "handled": None,
                       "yielded": native_handoffs.yield_of(store, stage["stage_id"], row["episode"]) is not None}
            try:
                attempt["delivered"] = mail_delivery.launch_delivered(control, row["attempt_id"]) if row["attempt_id"] else []
            except (sqlite3.Error, ContractRefusal, ValueError, TypeError, KeyError):
                pass        # unreadable, never a guess: no delivery is claimed
            try:
                if publications is not None and row["attempt_id"]:
                    attempt["published"] = mail_delivery.published_to(store, job_id, row["attempt_id"], publications)
                    attempt["handled"] = mail_delivery.handled_by(control, row["attempt_id"], publications)
            except (sqlite3.Error, ContractRefusal, ValueError, TypeError, KeyError):
                attempt["published"] = attempt["handled"] = None
            try:
                if review:
                    attempt["verdicts"] = _verdicts(control, row["attempt_id"])
                attempt["report"] = _response(control, row["attempt_id"], review)
            except (sqlite3.Error, ContractRefusal, KeyError, TypeError, ValueError) as error:
                attempt["problem"] = getattr(error, "message", None) or str(error) or type(error).__name__
            attempts.append(attempt)
        stages.append({"stage_id": stage["stage_id"], "kind": stage["kind"], "review": review,
                       "producer": stage_roles.is_producer(record),
                       "judges": judged["key"] if judged else None, "attempts": attempts})
    return {"job_id": job_id, "stages": stages}
