"""Immutable model selection and attribution, owned beside frozen results.

No current deployment defaults can upgrade a missing producer record. Legacy
attempts have no selected contract and take their original ending unchanged.
"""
from ..contracts import ContractRefusal, digest, digest_of_bytes
from .. import provider_policy
from ..provider_policy import attribution
from .store import manager_signature, replayed_as_signed
from . import attempts, attempt_logs, image_receipts


def _id(kind, attempt):
    return kind + ":" + digest(attempt)[7:]


def _read(control, kind, attempt):
    operation = _id(kind, attempt)
    row = control.operation_record(operation)
    if row is None:
        return None
    if row["kind"] != kind or row["state"] != "committed":
        raise ContractRefusal("integrity", "schema", "model attribution owner record disagrees")
    return control.replay(operation, row["signature"], kind=kind)[1]


def _present(control, kind, attempt):
    """Whether the journal HAS this owner record. EXISTENCE, read apart from
    the value (review r11 item 9): `_read` answers a committed result, and a
    committed JSON `null` is a present record, not an absent one."""
    row = control.operation_record(_id(kind, attempt))
    if row is not None and (row["kind"] != kind or row["state"] != "committed"):
        raise ContractRefusal("integrity", "schema", "model attribution owner record disagrees")
    return row is not None


def _write(control, kind, attempt, value):
    return control.transact(_id(kind, attempt), kind, manager_signature(kind, value), lambda connection: value)


def select(control, delivery, *, phase, logs_root, home_root=None):
    attempt = delivery["attempt_id"]
    row = attempts.attempt_runtime_of(control, attempt)
    if row is None or row["execution_runtime"] not in ("not-started", "start-requested"):
        previous = _read(control, "provider.selection", attempt)
        if previous != {"delivery": delivery, "phase": phase, "logs_root": logs_root, "home_root": home_root}:
            raise ContractRefusal("integrity", "schema", "model selection cannot change after runtime start")
        return previous
    return _write(control, "provider.selection", attempt,
                  {"delivery": delivery, "phase": phase, "logs_root": logs_root, "home_root": home_root})


def selection_of(control, attempt):
    """The provider selection recorded for ATTEMPT before its runtime start, its delivery's selection being the one
    the attempt's assignment ran (084B3, `attribution.assigned`): the worker's, with what the attempt's journalled
    assignment context names. So the argv, the attribution judged against the reported identity and the commit
    trailers read one selection. `None` for an attempt with no recorded selection."""
    held = _read(control, "provider.selection", attempt)
    if held is None:
        return None
    from ..job_manager import native_handoffs
    return dict(held, delivery=attribution.assigned(held["delivery"], native_handoffs.delivered_selection(control, attempt)))


def turn_attribution(selection, *, job, run):
    """06O: who a captured turn is by, from Baton's records and nothing else.

    Baton-Job is the Work, Baton-Run the Run; vendor, the official vendor
    model id come from the provider selection and the release catalog. 06D
    (owner 2026-12-18): the level is exactly the one Baton passed (the
    selection's), never a catalog default; none passed is unknown. No
    worker name, no account."""
    from ..job_manager import model_catalog
    selection = selection or {}
    provider, requested = selection.get("provider"), selection.get("requested_model")
    try:
        vendor = model_catalog.release_vendor(provider, requested)
    except model_catalog.CatalogRefusal:
        vendor = None
    return {"job": job, "run": run, "vendor": vendor,
            "model": model_catalog.model_name(requested), "level": selection.get("reasoning_level")}


def recorded_turn_attribution(control, attempt):
    """06O rule C: `turn_attribution` from this attempt's records alone -- the
    provider selection recorded before its runtime start, its Work, its Run --
    plus the worker's recap from the result Baton sealed, quoted in the
    message. A member is unknown only when those records lack it: an attempt
    with no recorded provider selection (one from before selection records, or
    one that ended before its runtime start was requested), or a model the
    release catalog does not place (vendor and level)."""
    from ..job_manager.failure_analysis import turn_recap
    delivery = (selection_of(control, attempt) or {}).get("delivery") or {}
    row = attempts._attempt_row(control, attempt) or {}
    held = turn_attribution((delivery.get("contract") or {}).get("selection"), job=row.get("work_id"),
                            run=(delivery.get("home_identity") or {}).get("job_id"))
    return dict(held, summary=turn_recap(control, attempt))


def assessment_of(control, attempt):
    return _accepted(control, _read(control, "provider.attribution", attempt))


# 08A (PushCoin D50, review r1): THE ONE WORDING for an attempt whose model use
# is not assessed yet, owned here and carried as text through the status
# document (`model_identity.text`, the `model_attribution` line); no reader
# spells it again. The host reads the provider's report only from the result
# the Run hands in, so before an assessment it says what the attempt's own
# record shows -- never "missing" or "no evidence" -- and never claims a turn
# did or did not report.
AWAITING = {"not-started": ("pending", "pending: the provider has not started"),
            "running": ("pending", "pending: read when the Run hands in its result"),
            "handed-in": ("pending", "pending: result handed in, awaiting assessment"),
            "ended": ("unconfirmed", "unconfirmed: the Run ended without handing in a result")}


def awaiting(row):
    """08A: `(confirmation, text)` for an attempt with no frozen assessment, from its attempt row (None: no
    attempt yet). A handed-in result is awaiting assessment; a runtime not yet started has not run the provider;
    a running one is read when it hands its result in; an ended one with no result will never be assessed."""
    row = row or {}
    if row.get("output") in ("freeze-requested", "frozen", "sealed"):
        return AWAITING["handed-in"]
    runtime = row.get("execution_runtime", "not-started")
    if runtime in ("not-started", "start-requested"):
        return AWAITING["not-started"]
    return AWAITING["running" if runtime == "running" else "ended"]


def reported_identity(account, row=None, *, selected=True):
    """05C (SCH-3b): `{"confirmation": "reported", "reported": [...]}` when the
    provider reported the models that ran and they matched the selection; with
    no frozen assessment yet, 08A's `{"confirmation": ..., "text": ...}` from
    `awaiting(row)` (an attempt that started with no provider selection recorded
    never gets one: unconfirmed); else `{"confirmation": "unconfirmed"}`. A read
    of the frozen assessment and the attempt row."""
    if account is None:
        if not selected and awaiting(row) != AWAITING["not-started"]:
            return {"confirmation": "unconfirmed"}
        confirmation, text = awaiting(row)
        return {"confirmation": confirmation, "text": text}
    value = account.get("attribution") if type(account) is dict else None
    reported = value.get("contributors") if type(value) is dict else None
    if account is not None and account.get("outcome") == "matched" and type(reported) is list and reported:
        return {"confirmation": "reported", "reported": sorted(str(one) for one in reported)}
    return {"confirmation": "unconfirmed"}


# Work 02P (owner ruling 2026-12-12). Only these holds say "the provider ran
# and its result is frozen, but its model use is not confirmed". The owner
# may accept such a result explicitly; nothing accepts it automatically.
ACCEPTABLE_CAUSES = ("model-attribution-incomplete", "model-attribution-missing")
ACCEPTED_OUTCOME = "owner-accepted-unconfirmed"
# Work 033: a provider that refused for its usage or rate limit did no work either.
_LIMIT = ("usage limit", "rate limit", "rate_limit", "limit reached", "429", "quota")
_AUTHENTICATION = ("authenticate", "authentication", "oauth", "unauthorized", "401", "invalid api key", "token revoked",
                   # Work 038: Codex's revoked-refresh terminal and its 401 refresh status.
                   "refresh token", "token_revoke", "access token could not be refreshed", "sign in again", "log out")
# Work 038: a provider that rejected its login is a CREDENTIAL fault, not an
# attribution question. Its recovery is a new attempt, whose launch re-seeds
# only the retained home's credential leaf from the CURRENT configured source.
CREDENTIAL = "credential"


def _kind(text):
    lowered = text.lower()
    return (CREDENTIAL if any(word in lowered for word in _AUTHENTICATION)
            else "limit" if any(word in lowered for word in _LIMIT) else "error")


def _terminal(value, provider):
    """The provider-authored failure text of one terminal stream record, or None."""
    if type(value) is not dict:
        return None
    if provider == "codex":
        # Codex 0.169 ends a failed turn with `turn.failed` carrying `error.message`.
        error = value.get("error")
        if value.get("type") == "turn.failed" and type(error) is dict and type(error.get("message")) is str:
            return error["message"]
        return None
    if value.get("type") == "result" and value.get("is_error") is True:
        return str(value.get("result") or value.get("subtype") or "")
    return None


def provider_failure(control, attempt):
    """The provider invocation's own failure, read from its retained terminal.

    A turn whose terminal says `is_error: true` (Claude) or `turn.failed`
    (Codex, Work 038) did not do the work; holding it as an attribution
    question hides the real cause. Read-only and derived: the frozen
    assessment is never rewritten.

    047b: an ENDED runtime's answer is derived once per control-store change
    (`attempts._ended_memo`); a live one's log still moves and is read fresh.
    """
    from .attempts import _ended_memo
    return _ended_memo(control, attempt, "model_attribution.provider_failure", lambda store: _provider_failure(store, attempt))


def _provider_failure(control, attempt):
    selected = selection_of(control, attempt)
    if selected is None:
        return None
    provider = selected["delivery"]["contract"]["selection"]["provider"]
    raw = attempt_logs.complete_record(attempt_logs.AttemptLogs(root=selected["logs_root"], attempt_id=attempt),
                                       "provider.stdout", limit=attribution.MAX_OUTPUT)
    if type(raw) is not bytes:
        return None
    import json
    for line in raw.splitlines():
        try:
            value = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            continue
        text = _terminal(value, provider)
        if text is not None:
            from ..fault_detail import safe_detail
            return {"kind": _kind(text), "detail": safe_detail(text)[:200]}
    return _declared_timeout(control, attempt)


def _declared_timeout(control, attempt):
    """Work 03V: a provider turn CUT at its bound wrote no terminal record.

    The worker's own typed declaration (`failure_cause`) says so instead:
    ending `provider-failed`, reason `timeout`, and the bound it ran under.
    That is a provider failure (DESIGN owner ruling 2026-12-12: shown as a
    provider failure to retry, never acceptable work), not an attribution
    question. An unknown or unreadable declaration answers None.
    """
    from . import failure_cause
    try:
        held = failure_cause.declaration_of(failure_cause.attempt_failure_cause_of(control, attempt))
    except ContractRefusal:
        return None
    if held is None:
        return None
    def member(name):
        value = held.get(name)
        try:
            return failure_cause.decode(value) if isinstance(value, dict) else (False, None)
        except ContractRefusal:
            return (False, None)
    ending, reason, bound, status = (member(name) for name in ("declared_ending", "failure_reason", "seconds_bound", "provider_status"))
    if ending != (True, "provider-failed"):
        return None
    if reason != (True, "timeout"):
        # Job 086 (D44): A PROVIDER A SIGNAL ENDED is a provider failure too, named
        # by its exit (`provider exited 143 (SIGTERM)`), never an attribution question.
        exited = failure_cause.provider_exit_text(status[1]) if status[0] else None
        return None if exited is None else {"kind": exited, "detail": exited}
    at = str(bound[1]) + "s" if bound[0] and type(bound[1]) is int else "its bound"
    return {"kind": "timeout", "detail": "provider timed out at " + at}


def acceptance_of(control, attempt):
    return _read(control, "provider.attribution-acceptance", attempt)


def hold_refusal(control, attempt):
    """Why this attempt's frozen hold is not acceptable, or None when it is.

    The control-store half of `owner_settlement.acceptance_admissible`.
    """
    failure = provider_failure(control, attempt)
    if failure is not None:
        return "provider failure: " + failure["kind"] + " is not acceptable work; retry the phase"
    account = _read(control, "provider.attribution", attempt)
    if (account is None or account["outcome"] != "held" or account["cause"] not in ACCEPTABLE_CAUSES
            or selection_of(control, attempt) is None):
        return "no held unconfirmed model attribution to accept for this attempt"
    from . import frozen_output_of
    frozen = frozen_output_of(control, attempt)
    # An `unable` result is not work to review; accepting its attribution
    # would not move it anywhere, so the action is neither offered nor taken.
    if frozen is None or frozen.get("disposition") == "unable":
        return "no held unconfirmed model attribution to accept for this attempt (the result is unable)"
    return None


def acceptable_hold(control, attempt):
    """The hold an owner may accept, or None. A provider failure never is."""
    return _read(control, "provider.attribution", attempt) if hold_refusal(control, attempt) is None else None


def accept_unconfirmed(control, attempt, *, operation_id, actor):
    """Owner acceptance of a held result whose model use is unconfirmed.

    Replay-safe: the same operation answers its original record. The provider
    and participant stay those proven by the admitted configuration; only the
    actual model is recorded as unconfirmed.
    """
    previous = acceptance_of(control, attempt)
    if previous is not None:
        if previous["operation_id"] != operation_id:
            raise ContractRefusal("refused", "precondition", "attribution already owner-accepted by operation " + previous["operation_id"])
        return previous
    failure = provider_failure(control, attempt)
    if failure is not None:
        raise ContractRefusal("refused", "precondition", "provider failure: " + failure["kind"]
                              + " is not acceptable work; retry the phase")
    account = acceptable_hold(control, attempt)
    if account is None:
        raise ContractRefusal("refused", "precondition", "no held unconfirmed model attribution to accept for this attempt")
    selected = selection_of(control, attempt)["delivery"]
    chosen = selected["contract"]["selection"]
    value = {"schema": "baton.attribution-acceptance/1", "attempt_id": attempt, "job_id": account["job_id"],
             "result_id": account["result_id"], "manifest_digest": account["manifest_digest"],
             "assessment_digest": digest(account), "held_cause": account["cause"],
             "provider": chosen["provider"], "participant": selected["home_identity"]["worker_id"],
             "requested_model": chosen["requested_model"], "basis": "configured-model",
             "actual_model": "unconfirmed", "decision": "owner-accepted",
             "operation_id": operation_id, "actor": actor}
    return _write(control, "provider.attribution-acceptance", attempt, value)


def accepted_producer(control, attempt, account):
    """Matched, or owner-accepted unconfirmed (Work 02P) with the provider and
    participant still those proven by the admitted configuration."""
    if account is None:
        return False
    if account["outcome"] == "matched":
        return True
    if account["outcome"] != ACCEPTED_OUTCOME:
        return False
    selected = selection_of(control, attempt)
    accepted = account["owner_acceptance"]
    return (selected is not None and accepted["attempt_id"] == attempt
            and accepted["provider"] == selected["delivery"]["contract"]["selection"]["provider"]
            and accepted["participant"] == selected["delivery"]["home_identity"]["worker_id"]
            and accepted["requested_model"] == selected["delivery"]["contract"]["selection"]["requested_model"])


def _accepted(control, account):
    if account is None or account["outcome"] != "held":
        return account
    accepted = acceptance_of(control, account["attempt_id"])
    if accepted is None or accepted["assessment_digest"] != digest(account):
        return account
    return dict(account, outcome=ACCEPTED_OUTCOME, owner_acceptance=accepted)


JUDGMENT_KIND = "provider.attribution-judgment"
JUDGMENT_SCHEMA = "baton.attribution-judgment/1"


def _claimed(outputs):
    """Everything a result's outputs say about attribution: every claim and
    every execution-context label of a present output, in order. The whole
    of what a judgement reads FROM THE OUTPUTS."""
    claims = [value if type(value) is dict and value.get("schema") == key else None for one in outputs if one.get("status") == "present"
              for key, value in one.get("result_metadata", {}).items()
              if key.startswith("baton.model-attribution/")]
    labels = [one["result_metadata"][provider_policy.LABEL_SCHEMA]
              for one in outputs if one.get("status") == "present"
              and provider_policy.LABEL_SCHEMA in one.get("result_metadata", {})]
    return claims, labels


def _outputs_binding(outputs):
    claims, labels = _claimed(outputs)
    return digest({"claims": claims, "labels": labels})


def _judged(control, attempt, selected, outputs, evidence=None):
    """The host's judgement of one result's outputs: `(accepted,
    expected_label, label_cause, cause)`. Reads only. `outputs` are the
    frozen result's, or (round 9, `prejudge`) the worker envelope's.
    `evidence`, when given, is filled with the digest of every piece of
    evidence this judgement read (round 10)."""
    claims, labels = _claimed(outputs)
    claim = claims[0] if len(claims) == 1 else None
    compact, raw = _source(selected, attempt, claim)
    # W385853: the execution-context label the worker says it prefixed is
    # recomputed from the admitted adapter and launch role. It is judged
    # first: a turn that ran under the wrong or no label is held for that.
    try:
        expected_label = provider_policy.context_record(selected["delivery"]["contract"]["adapter"], selected["phase"])
    except (ValueError, KeyError, TypeError, IndexError):
        expected_label = None
    label_cause = ("context-label-missing" if len(labels) != 1 else
                   None if expected_label is not None and labels[0] == expected_label else "context-label-mismatch")
    cause = "model-attribution-missing"
    accepted = None
    receipt = _invocation_receipt(selected, attempt)
    validating = claim is not None and (bool(receipt) if compact else raw is not None)
    requested, ledger = (_requested(control, attempt), _binding(control, attempt)) if validating or evidence is not None else (None, None)
    if evidence is not None:
        evidence.update(outputs=digest({"claims": claims, "labels": labels}),
                        stdout=digest_of_bytes(raw) if type(raw) is bytes else None,
                        invocation=digest_of_bytes(receipt) if type(receipt) is bytes else None,
                        requested=requested, ledger=digest(ledger) if ledger is not None else None)
    if validating:
        try:
            accepted = attribution.validate(claim, selected["delivery"], phase=selected["phase"], raw=raw,
                invocation_raw=receipt, resume=requested, ledger=ledger)
            cause = None if attribution.acceptable(accepted) else "model-attribution-" + accepted["outcome"]
        except ValueError:
            cause = "model-attribution-invalid"
    return accepted, expected_label, label_cause, cause


JUDGMENT_MEMBERS = ("schema", "attempt_id", "selection_digest", "evidence", "attribution", "expected_label", "label_cause", "cause")
EVIDENCE_MEMBERS = ("outputs", "stdout", "invocation", "requested", "ledger")


def judgment_of(control, attempt):
    """The attribution judgement committed for this attempt before its
    answer was observed (`prejudge`), or None when none is.

    VERIFIED ON EVERY READ (round 11, review r10 security follow-up). The
    journal's replay binds a record's signature, not its result bytes, and
    this record's readers decide on result members (`cause`, `attribution`).
    So the result must equal the operands it was signed with
    (`replayed_as_signed`), be this attempt's whole document, and agree with
    itself: a judgement that rejects nothing carries the accepted
    attribution and the label it expected, and one that carries an accepted
    attribution rejects nothing for it. A record that fails any of these is
    refused; it is never read as an acceptance.

    NONE ONLY WHEN THE JOURNAL HAS NO SUCH RECORD (round 12, review r11 item
    9). Existence is the row's, not its value's: every present record is
    verified, and one whose result is `null` is refused like any other
    result that is not what was signed or not a judgement."""
    if not _present(control, JUDGMENT_KIND, attempt):
        return None
    held = replayed_as_signed(control, _id(JUDGMENT_KIND, attempt), JUDGMENT_KIND, what="a model attribution judgement")
    evidence = held.get("evidence") if type(held) is dict else None
    if (type(held) is not dict or set(held) != set(JUDGMENT_MEMBERS) or held["schema"] != JUDGMENT_SCHEMA
            or held["attempt_id"] != attempt or type(held["selection_digest"]) is not str
            or type(evidence) is not dict or set(evidence) != set(EVIDENCE_MEMBERS) or type(evidence["outputs"]) is not str
            or not all(held[name] is None or type(held[name]) is str for name in ("label_cause", "cause"))):
        raise ContractRefusal("integrity", "schema", "model attribution judgement record disagrees")
    accepted = held["attribution"]
    try:
        acceptable = type(accepted) is dict and bool(attribution.acceptable(accepted))
    except (ValueError, KeyError, TypeError):
        acceptable = False
    if (held["cause"] is None) != acceptable or (held["label_cause"] is None and type(held["expected_label"]) is not dict):
        raise ContractRefusal(
            "integrity", "schema",
            "model attribution judgement record disagrees with itself: what it accepts and what it rejects do not agree")
    return held


def prejudge(control, attempt, outputs):
    """Round 10 (review r9 B4, owner decision B): THE ONE JUDGEMENT of a
    proved resume's model attribution, COMMITTED before anything of the
    worker's answer is observed, and None when the attempt has no provider
    selection. It replaces round 9's read-only pre-check, which judged once
    for the discard decision and again (`assess`) for the recorded outcome,
    so a provider log that read differently the second time turned an
    accepted turn into a hold.

    ONE RECORD, REPLAYED. The first call judges the worker envelope's
    outputs and journals the judgement; every later call -- a re-entered
    ending, a restarted manager -- answers that record and reads no evidence
    again. Both consumers read it: `session_continuity.abandon_rejected`
    (discard, or go on) and `assess` (the recorded outcome).

    THE COMMIT IS THE STEP (round 11, review r10 item 9). A judgement that
    cannot be journalled RAISES: nothing here turns a failed commit into "no
    judgement", because the caller would then observe the answer without
    one. The caller's step fails and is asked again.

    EVIDENCE-BOUND. The record carries the digest of everything it read: the
    claims and labels of the outputs, the provider's own output and
    invocation receipt, the resume it was decided for and the worker's
    ledger binding, and the admitted selection. `assess` uses it only for a
    frozen result that carries exactly those claims and labels under that
    selection, and refuses any other (`_committed_judgment`).

    NOT JUDGED HERE: the launched-image receipt. It is about the container,
    not the turn; `assess` reads it and a hold for it stays a hold, as it
    does for the fresh attempt that would follow in the same image."""
    selected = selection_of(control, attempt)
    if selected is None:
        return None
    held = judgment_of(control, attempt)
    if held is not None:
        return held
    evidence = {}
    accepted, expected_label, label_cause, cause = _judged(control, attempt, selected, outputs, evidence)
    _write(control, JUDGMENT_KIND, attempt, {
        "schema": JUDGMENT_SCHEMA, "attempt_id": attempt, "selection_digest": digest(selected["delivery"]),
        "evidence": evidence, "attribution": accepted, "expected_label": expected_label,
        "label_cause": label_cause, "cause": cause})
    return _required_judgment(control, attempt, "is not in the journal after its commit")


def _required_judgment(control, attempt, missing):
    """This attempt's committed, verified judgement; a missing one is
    REFUSED, never answered as None (round 12, review r11 item 9)."""
    held = judgment_of(control, attempt)
    if held is None:
        raise ContractRefusal(
            "integrity", "schema",
            f"the model attribution judgement of attempt {attempt} {missing}; this attempt has no committed "
            f"judgement, and nothing is decided for it without one")
    return held


def rejection_of(control, attempt):
    """The cause this attempt's committed judgement rejects the turn for;
    None when it accepts it. A missing judgement is REFUSED (round 12): no
    judgement is never read as "rejects nothing"."""
    held = _required_judgment(control, attempt, "is asked for and is not in the journal")
    return held["label_cause"] or held["cause"]


def _proved_resume(control, attempt):
    """Whether this attempt was decided to resume and its settled session
    record says the resumed turn is proved: exactly the attempts
    `session_continuity.abandon_rejected` judges before their answer."""
    from . import session_continuity
    if _requested(control, attempt) is None:
        return False
    settled = session_continuity.settled_of(control, attempt)
    return settled is not None and settled["outcome"] == "resumed"


def _committed_judgment(control, attempt, selected, outputs):
    """The committed judgement OF THIS RESULT, or None for an attempt that
    is judged with its frozen result (every attempt but a proved resume,
    and a proved resume the owner recovers after its runtime is gone).
    None is only ever a GENUINELY ABSENT record (`judgment_of`): a present
    one is verified and used or refused, under answered recovery too.

    Round 11 (review r10 item 9): NEVER A SECOND JUDGEMENT. A proved resume
    is judged before its answer is observed and that judgement is the
    recorded outcome, so one with no committed judgement, or with one made
    under another selection or over other claims and labels than these
    frozen outputs carry, is REFUSED here. It is not judged again, and
    nothing unverified becomes `matched`."""
    held = judgment_of(control, attempt)
    if held is None:
        # The owner-selected answered recovery ends an attempt whose runtime is
        # gone; that ending has no step before the observation (a recovered
        # answer cannot be discarded), so it is judged once, with its result.
        from . import answered_recovery
        if _proved_resume(control, attempt) and answered_recovery.selection(control, attempt) is None:
            raise ContractRefusal(
                "integrity", "schema",
                "a proved resume's model attribution is judged, and the judgement committed, before its answer "
                "is observed; this attempt has no committed judgement and is not judged a second time")
        return None
    if held["selection_digest"] != digest(selected["delivery"]) or held["evidence"]["outputs"] != _outputs_binding(outputs):
        raise ContractRefusal(
            "integrity", "digest",
            "the model attribution judgement committed before this answer was observed is of another selection or "
            "of other claims and labels than this frozen result carries; it is not used for it and not made again")
    return held


def assess(control, attempt, frozen=None):
    from . import frozen_output_of, load_manifest
    selected = selection_of(control, attempt)
    if selected is None:
        return None
    frozen = frozen if frozen is not None else frozen_output_of(control, attempt)
    if frozen is None:
        raise ContractRefusal("integrity", "schema", "attribution requires a frozen producer result")
    result = load_manifest(control, frozen["manifest_digest"], "resultManifest")
    # Round 10 (review r9 B4): a judgement committed before this answer was
    # observed (`prejudge`, for a proved resume) IS the judgement recorded
    # here; no evidence is read a second time. Every other attempt is judged
    # now, once, over its frozen result.
    try:
        judgment = _committed_judgment(control, attempt, selected, result["outputs"])
    except ContractRefusal as refused:
        # Named for the composition, which adds the owner's exits to it. This
        # refusal is found AFTER the observation and the freeze, so neither
        # it nor what the composition adds says nothing was observed.
        refused.unjudged = True
        raise
    if judgment is not None:
        accepted, expected_label, label_cause, cause = (judgment["attribution"], judgment["expected_label"],
                                                        judgment["label_cause"], judgment["cause"])
    else:
        accepted, expected_label, label_cause, cause = _judged(control, attempt, selected, result["outputs"])
    image_receipt, image_cause = image_receipts.evidence(control, attempt, selected)
    cause = label_cause or cause or image_cause
    _settle_session(control, attempt)
    account = {"attempt_id": attempt, "job_id": selected["delivery"]["home_identity"]["job_id"],
               "result_id": frozen["result_id"], "manifest_digest": frozen["manifest_digest"],
               "selection_digest": digest(selected["delivery"]), "attribution": accepted,
               "context_label": expected_label if label_cause is None else None,
               "outcome": "matched" if cause is None else "held", "cause": cause}
    if image_receipts.required(selected):
        account["launched_image"] = image_receipt
        account["launched_image_receipt"] = image_receipts.reference(attempt, image_receipt)
    previous = _read(control, "provider.attribution", attempt)
    if previous is not None and previous != account:
        # The frozen decision is not silently upgraded after a log is replaced.
        raise ContractRefusal("integrity", "digest", "retained model attribution evidence changed")
    return _accepted(control, previous or _write(control, "provider.attribution", attempt, account))


def held(account):
    if account is None or account["outcome"] in ("matched", ACCEPTED_OUTCOME):
        return None
    return {"attempt_id": account["attempt_id"], "outcome": "held",
            "reason": account["cause"], "held_reason": account["cause"],
            "cleaned_up": False, "result_id": account["result_id"],
            "manifest_digest": account["manifest_digest"], "model_attribution": account,
            "published": None, "checkpoint_id": None, "verdict_id": None}


def bind_ending(control, attempt, answer):
    account = assessment_of(control, attempt)
    if selection_of(control, attempt) is None:
        return answer
    if account is None or account["outcome"] not in ("matched", ACCEPTED_OUTCOME):
        raise ContractRefusal("integrity", "schema", "ending lacks matched attribution")
    selected = selection_of(control, attempt)
    if image_receipts.required(selected):
        receipt, cause = image_receipts.evidence(control, attempt, selected)
        if cause is not None or receipt != account.get("launched_image"):
            raise ContractRefusal("integrity", "digest", "launched-image binding changed before ending")
    binding = {"attempt_id": attempt, "result_id": account["result_id"],
               "manifest_digest": account["manifest_digest"], "assessment_digest": digest(_read(control, "provider.attribution", attempt)),
               **({"owner_acceptance": account["owner_acceptance"]["operation_id"]} if "owner_acceptance" in account else {}),
               "checkpoint_id": answer.get("checkpoint_id"), "verdict_id": answer.get("verdict_id")}
    _write(control, "provider.attribution-ending", attempt, binding)
    return dict(answer, model_attribution={**account, **binding})


def recovery_evidence(control, attempt, *, candidate, tree_digest, result_digest, claim):
    """Read the ORIGINAL producer's evidence; inspection has no write effect."""
    selected = selection_of(control, attempt)
    if selected is None:
        return None
    compact, raw = _source(selected, attempt, claim)
    if claim is None or (raw is None and not compact):
        raise ContractRefusal("refused", "precondition", "model-attribution-missing: original producer")
    try:
        checked = attribution.validate(claim, selected["delivery"], phase=selected["phase"], raw=raw,
                invocation_raw=_invocation_receipt(selected, attempt), resume=_requested(control, attempt), ledger=_binding(control, attempt))
    except ValueError as failure:
        raise ContractRefusal("integrity", "digest", "model-attribution-invalid: original producer") from failure
    if not attribution.acceptable(checked):
        raise ContractRefusal("refused", "precondition", "model-attribution-" + checked["outcome"] + ": original producer")
    image_receipt, image_cause = image_receipts.evidence(control, attempt, selected)
    if image_cause is not None:
        raise ContractRefusal("refused", "precondition", image_cause + ": original producer")
    return {**({"launched_image": image_receipt, "launched_image_receipt": image_receipts.reference(attempt, image_receipt)} if image_receipts.required(selected) else {}),
            "attempt_id": attempt, "job_id": selected["delivery"]["home_identity"]["job_id"],
            "candidate": candidate, "tree_digest": tree_digest, "result_digest": result_digest,
            "selection_digest": digest(selected["delivery"]), "attribution": checked}


def bind_recovery(control, binding):
    if binding is not None:
        # One original attempt has one retained candidate. A retry cannot
        # substitute either evidence or candidate under the admitted record.
        return _write(control, "provider.recovery-attribution", binding["attempt_id"], binding)
    return None


def require_recovery(control, binding):
    if binding is None:
        raise ContractRefusal("integrity", "schema", "model-attribution-missing: recovery binding")
    previous = _read(control, "provider.recovery-attribution", binding["attempt_id"])
    if previous != binding:
        raise ContractRefusal("integrity", "digest", "original producer recovery binding disagrees")
    selected = selection_of(control, binding["attempt_id"])
    if image_receipts.required(selected):
        receipt, cause = image_receipts.evidence(control, binding["attempt_id"], selected)
        if cause is not None or receipt != binding.get("launched_image"):
            raise ContractRefusal("integrity", "digest", "original producer launched-image binding changed")
    return binding


def diagnostic_of(control, attempt):
    selected = selection_of(control, attempt)
    if selected is None:
        return attribution.diagnostic(None)
    account = assessment_of(control, attempt)
    value = account.get("attribution") if account else None
    waiting = awaiting(attempts._attempt_row(control, attempt))[1] if account is None else None
    from . import provider_home
    state = provider_home.status_of(selected.get("home_root"), selected["delivery"]["home_identity"])
    try:
        label = provider_policy.context_record(selected["delivery"]["contract"]["adapter"], selected["phase"])
        context = ("; Native worker role: " + label["role"] + "; context label: " + label["context_label_digest"]
                   + "; worker instructions: " + label["worker_instructions_digest"]
                   + "; label reported: " + (waiting if account is None else
                                             "yes" if account.get("context_label") == label else "no"))
    except (ValueError, KeyError, TypeError, IndexError):
        context = "; Native worker role: unlabelled"
    image_text = ""
    if image_receipts.required(selected):
        receipt, cause = image_receipts.evidence(control, attempt, selected)
        observation = receipt.get("observation") if isinstance(receipt, dict) else None
        observed = observation.get("image_id") if isinstance(observation, dict) else None
        requested = selected["delivery"]["contract"]["selection"]["requested_model"]
        selection_text = f"Requested: {requested}; basis: configured-model; actual participation unknown"
        hold = (account or {}).get("cause") or cause
        if account is not None and account["outcome"] == ACCEPTED_OUTCOME:
            diagnostic = _accepted_text(account)
        elif account is None and cause not in ("launched-image-refused", "launched-image-invalid"):
            diagnostic = "Model attribution " + waiting + ". " + selection_text
        elif hold:
            diagnostic = f"Model attribution held: {hold}. " + selection_text + "; host acceptance: held"
        else:
            diagnostic = attribution.diagnostic(value) + "; host acceptance: matched"
        image_text = "; engine-observed image: " + (observed or "unknown")
        if receipt is not None or account is not None:
            image_text += "; launched-image binding: " + (cause or "matched")
        if isinstance(receipt, dict):
            image_text += "; image receipt: " + image_receipts.reference(attempt, receipt)["operation_id"]
    elif account is None:
        # 08A (D50): no assessment yet is not an attribution found missing; say what the attempt's record shows.
        diagnostic = ("Model attribution " + waiting + ". Requested: "
                      + str(selected["delivery"]["contract"]["selection"]["requested_model"]))
    else:
        if value is None:
            value = attribution.record(selected["delivery"], phase=selected["phase"], evidenced_build=None, raw=None)
        diagnostic = attribution.diagnostic(value)
        if account is not None and account["outcome"] == ACCEPTED_OUTCOME:
            diagnostic = _accepted_text(account) + "; " + diagnostic
    failure = provider_failure(control, attempt)
    if failure is not None:
        # A failed invocation has no acceptable work to attribute. Keep the
        # frozen assessment for recovery, but do not project it as another
        # hold (or an acceptance) beside the provider's actual failure.
        requested = selected["delivery"]["contract"]["selection"]["requested_model"]
        diagnostic = "Provider failure: " + failure["kind"] + " (" + failure["detail"] + "); Requested: " + requested
    return diagnostic + image_text + context + "; Provider home: " + state["state"] + "; worker: " + state["worker_id"] + "; holder: " + (state["holder"] or "unknown")


def _accepted_text(account):
    accepted = account["owner_acceptance"]
    return ("Model attribution owner-accepted unconfirmed (operation " + accepted["operation_id"] + "; held: "
            + accepted["held_cause"] + "). Requested: " + accepted["requested_model"]
            + "; basis: configured-model; actual model: unconfirmed; provider: " + accepted["provider"]
            + "; participant: " + accepted["participant"])


def observed_exchange(control, attempt, document):
    if document is None:
        return None
    return dict(document, model_attribution=diagnostic_of(control, attempt))


def _requested(control, attempt):
    """Job 05K: the session the manager decided this attempt resumes, which
    every resume receipt and probe in its attribution is bound to."""
    # The decision journal shares this module's operation id scheme, so the
    # one owner-record reader here answers it.
    from . import session_continuity
    return session_continuity.requested_of(control, attempt)


def _binding(control, attempt):
    """Job 05K: the worker's durable per-invocation ledger for a resumed or
    fallen-back attempt, which the attribution's resume claim is bound to
    (review r2 F9); None when no resume was decided. An unreadable ledger
    binds nothing, and a resume claim then cannot be verified."""
    from . import session_continuity
    if _requested(control, attempt) is None:
        return None
    try:
        return session_continuity.attribution_binding(control, attempt)
    except (ContractRefusal, OSError, ValueError, KeyError, TypeError):
        return {"outcome": None, "complete": False, "probe": None}


def _settle_session(control, attempt):
    """Job 05K: the attempt's provider-session record settles with its result.
    Best effort by owner ruling: a record that cannot be written now is
    written by the next settlement or decision, and never holds anything."""
    from . import session_continuity
    try:
        session_continuity.settle(control, attempt)
    except (ContractRefusal, OSError, ValueError, KeyError, TypeError):
        pass


def _invocation_receipt(selected, attempt):
    if selected["delivery"]["contract"]["selection"]["provider"] != "codex":
        return None
    return attempt_logs.complete_record(attempt_logs.AttemptLogs(root=selected["logs_root"], attempt_id=attempt),
                                        "provider.invocation", limit=attribution.MAX_OUTPUT)


def _source(selected, attempt, claim):
    invocation = claim.get("invocation") if isinstance(claim, dict) else None
    if (selected["delivery"]["contract"]["selection"]["provider"] == "codex"
            and isinstance(invocation, dict) and invocation.get("schema") == "baton.codex-launch/1"):
        return True, None
    # Historical Codex records and Claude still require their original evidence.
    return False, attempt_logs.complete_record(
        attempt_logs.AttemptLogs(root=selected["logs_root"], attempt_id=attempt),
        "provider.stdout", limit=attribution.MAX_OUTPUT)
