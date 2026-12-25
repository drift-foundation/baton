"""Provider-selected evidence basis; configuration never becomes participation."""
import hashlib
import json
from . import PolicyRefusal, _text
from . import codex

SCHEMA = "baton.model-attribution/1"
CONFIGURED_SCHEMA = "baton.model-attribution/2"
MAX_OUTPUT = 1 << 16


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate member")
        result[key] = value
    return result


def _terminals(raw):
    decoder = json.JSONDecoder(object_pairs_hook=_pairs,
        parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
    text = raw.decode("utf-8").strip()
    values = []
    while text:
        value, end = decoder.raw_decode(text)
        values.append(value)
        text = text[end:].lstrip()
    return values


def contributors(raw, sources, *, partial=False):
    if partial or type(raw) is not bytes or len(raw) > MAX_OUTPUT:
        return {}
    try:
        values = _terminals(raw)
        # One normal turn, one response repair and two inbox continuations must carry
        # genuine terminal participation evidence; configuration is not proof.
        if not 1 <= len(values) <= 4 or any(type(value) is not dict
                or value.get("type") != "result" or value.get("subtype") != "success"
                or value.get("is_error") is not False for value in values):
            return {}
        found = {}
        for value in values:
            for source in sources:
                field = source["field"]
                at = value
                for member in field.split("."):
                    at = at.get(member) if type(at) is dict else None
                if at is None:
                    continue
                if source["kind"] == "keys" and type(at) is dict:
                    names = list(at)
                elif source["kind"] == "value" and type(at) is str:
                    names = [at]
                else:
                    return {}
                for name in names:
                    _text(name, "reported contributor")
                    found.setdefault(name, set()).add(field)
        return {name: sorted(found[name]) for name in sorted(found)}
    except (ValueError, UnicodeError, RecursionError, KeyError, TypeError):
        return {}


RESUME_OUTCOMES = ("resumed", "not-attempted")


def _resume_shape(resume):
    """Job 05K: the claim's `resume` member, or None when it has none."""
    if resume is None:
        return True
    if type(resume) is not dict or resume.get("outcome") not in RESUME_OUTCOMES:
        return False
    return set(resume) == {"outcome"}


def _first_session(raw):
    values = _terminals(raw)
    return values[0].get("session_id") if values and type(values[0]) is dict else None


def _succeeded_in(value, requested):
    return (type(value) is dict and value.get("type") == "result" and value.get("subtype") == "success"
            and value.get("is_error") is False and value.get("session_id") == requested)


def _ledger_shape(ledger):
    return (type(ledger) is dict and ledger.get("outcome") in ("resumed", "fresh", "discarded", None)
            and (ledger.get("probe") is None or type(ledger.get("probe")) is dict))


def _claude_resume_valid(raw, resume, requested, phase, ledger):
    """Job 05K: a Claude resume claim bound to the manager's decision and to
    the worker's durable per-invocation ledger (review r3 F9).

    `requested` is the session this attempt was delivered to resume, whatever
    its stage (owner ruling 2026-12-24: a review resumes like any stage). An
    attempt delivered a fresh decision claims nothing (or that it did not
    attempt). One container per attempt (option C), so the retained
    stream holds this attempt's own invocations and nothing of another's.
    Resumed: the ledger settled `resumed` and the first result is a complete
    success in the requested session. Not attempted: the ledger dispatched no
    resume and the first invocation is a new session. A resume that was
    dispatched and failed claims nothing at all: its attempt is discarded."""
    if not _resume_shape(resume):
        return False
    if requested is None:
        return resume is None or resume["outcome"] == "not-attempted"
    if not _ledger_shape(ledger):
        return False
    if resume is None:
        # Job 0AE: a worker that made no resume claim and wrote no outcome line ran the fresh vector when the
        # host read its ledger as `fresh` (`reported` False): bound exactly as a not-attempted claim.
        if ledger["outcome"] != "fresh" or ledger.get("reported") is not False:
            return False
        resume = {"outcome": "not-attempted"}
    if raw is None:
        return True
    try:
        if resume["outcome"] == "resumed":
            return ledger["outcome"] == "resumed" and _succeeded_in(_terminals(raw)[0], requested)
        if resume["outcome"] == "not-attempted":
            return ledger["outcome"] == "fresh" and ledger["probe"] is None and _first_session(raw) != requested
        return False
    except (ValueError, UnicodeError, RecursionError, IndexError, KeyError, TypeError):
        return False


def _codex_resume_valid(invocation, requested, phase, delivery, ledger):
    """Job 05K: a Codex launch record's resume member bound to the manager's
    decision and the worker's ledger. `resumed_session` (the vector resumed)
    must be the requested session of an attempt (any stage's, owner ruling
    2026-12-24) whose ledger settled `resumed`; catch-up within its own fresh
    session is unaffected."""
    if type(invocation) is not dict or invocation.get("schema") != "baton.codex-launch/1":
        return True
    resumed = "resumed_session" in invocation
    if "probe" in invocation:
        return False
    if not resumed:
        return requested is None or (
            _ledger_shape(ledger) and ledger["outcome"] == "fresh" and ledger["probe"] is None)
    if requested is None or not _ledger_shape(ledger):
        return False
    return invocation["resumed_session"] == requested and ledger["outcome"] == "resumed"


# 084B3 (DESIGN SCH-1c; owner 2026-12-21): WHAT AN ASSIGNMENT RUNS is named by its assignment context's `stage`
# member, and these are the selection members it names, as (stage member, selection member). The tier map's entry
# states the model, the level and the identity the provider reports for it, and every reader -- the argv, the
# attribution judged against `reported_identity`, the commit trailers -- reads the assigned selection.
ASSIGNED_MEMBERS = (("model", "requested_model"), ("level", "reasoning_level"),
                    ("reported_identity", "reported_identity"))


def assigned_selection(selection, stage):
    """THE ONE RULE for the selection an assignment runs: `selection` (the worker's) with each member the
    assignment's `stage` member states, or `selection` unchanged when there is no stage or it states none. A stage
    naming another provider than the worker's is refused: a worker runs only its own provider's models."""
    if stage is None or selection is None:
        return selection
    if type(stage) is not dict or type(selection) is not dict:
        raise PolicyRefusal("an assignment's stage and its worker's selection are documents")
    if stage.get("provider") is not None and stage["provider"] != selection.get("provider"):
        raise PolicyRefusal("the assignment names provider " + str(stage["provider"]) + " and this worker runs "
                            + str(selection.get("provider")))
    held = dict(selection)
    for member, name in ASSIGNED_MEMBERS:
        if stage.get(member) is not None:
            held[name] = _text(stage[member], "the assignment's " + member)
    return held


def assigned(delivery, stage):
    """A provider delivery for the selection the assignment runs (`assigned_selection`), recomposed WHOLE by the one
    delivery composer (`provider_policy.delivery`): the command policy realizes the assigned model and level, the
    runtime profile names them, and both digests are this delivery's own, so the argv check, the launch and the
    attribution judgement all read one consistent document. `delivery` itself when the assignment states nothing
    new, so a delivery whose assignment repeats the worker's selection keeps its digest."""
    if delivery is None or stage is None:
        return delivery
    from . import adapter as composed_adapter, content_named, delivery as composed_delivery, digest
    contract = delivery["contract"]
    selection = assigned_selection(contract["selection"], stage)
    if selection == contract["selection"]:
        return delivery
    held = contract["adapter"]
    from . import adapter_options
    adapter = composed_adapter(selection, network=held.get("network"), **adapter_options(held))
    # 084B1c: the model pair the assignment runs, when it (or the worker) names one; a model-free worker's profile
    # names none until its assignment does.
    profile = dict(contract["runtime_profile"], **{key: selection[name] for key, name in
                                                   (("model", "requested_model"), ("reported_identity", "reported_identity"))
                                                   if name in selection})
    if "reasoning_level" in selection or "reasoning_level" in profile:
        profile["reasoning_level"] = selection.get("reasoning_level")
    # A CONTENT-NAMED PROFILE (`content_named`) IS RENAMED BY ITS NEW CONTENT, so its name never describes the
    # worker's model and level; a profile with a fixed name keeps it.
    held_profile = contract["runtime_profile"]
    prefix = str(held_profile.get("name", "")).rpartition("-")[0]
    if prefix and content_named(held_profile, prefix) == held_profile:
        profile = content_named(profile, prefix)
    return composed_delivery({"selection": selection, "adapter": adapter, "runtime_profile": profile},
                             adapter_digest=digest(adapter), profile_digest=digest(profile),
                             tool_policy_digest=delivery["tool_policy_digest"], **delivery["home_identity"],
                             attempt_id=delivery["attempt_id"])


def record(delivery, *, phase, evidenced_build, raw, partial=False,
           raw_digest=None, log_retained=True, invocation=None, resume=None):
    selected = delivery["contract"]["selection"]
    if selected["provider"] == "codex":
        return configured_record(delivery, phase=phase, evidenced_build=evidenced_build,
            raw=raw, partial=partial, raw_digest=raw_digest, log_retained=log_retained,
            invocation=invocation)
    sources = delivery["contract"]["adapter"]["participation_sources"]
    reported = contributors(raw, sources, partial=partial)
    if not log_retained:
        reported = {}
    if evidenced_build is not None:
        try:
            _text(evidenced_build, "evidenced build")
        except ValueError:
            evidenced_build = None
    each_turn_matched = bool(reported) and all(selected["reported_identity"] in
        contributors(json.dumps(value).encode(), sources) for value in _terminals(raw))
    outcome = ("missing" if not reported or evidenced_build is None else
               "matched" if each_turn_matched and evidenced_build == selected["cli_build"] else "conflicting")
    answer = {"schema": SCHEMA, "attempt_id": delivery["attempt_id"],
            "job_id": delivery["home_identity"]["job_id"], "phase": phase,
            "provider": selected["provider"], "selected_cli_build": selected["cli_build"],
            "evidenced_cli_build": evidenced_build, "requested_model": selected["requested_model"],
            "mapped_identity": selected["reported_identity"], "contributors": list(reported),
            "contributor_sources": reported, "outcome": outcome,
            "evidence": {"digest": raw_digest if raw_digest is not None else
                         ("sha256:" + hashlib.sha256(raw).hexdigest() if type(raw) is bytes else None),
                         "log": {"attempt_id": delivery["attempt_id"], "stream": "provider.stdout"}}}
    if resume is not None:
        answer["resume"] = resume
    if "service_tier" in selected:
        # REQUESTED IS NOT OBSERVED. No build has a declared source for the
        # tier a provider actually served, so nothing here reads one: not the
        # selection, not argv, not a configuration echo in the output.
        answer["service_tier"] = {"requested": selected["service_tier"], "observed": None, "outcome": "missing"}
    return answer


def validate(value, delivery, *, phase, raw, invocation_raw=None, resume=None, ledger=None):
    permitted = CONFIGURED_SCHEMA if delivery["contract"]["selection"]["provider"] == "codex" else SCHEMA
    if type(value) is not dict or value.get("schema") != permitted:
        raise PolicyRefusal("model-attribution-missing")
    if permitted == CONFIGURED_SCHEMA and value.get("invocation") is not None:
        from . import digest
        try:
            if (type(invocation_raw) is not bytes or len(invocation_raw) > MAX_OUTPUT
                    or digest(json.loads(invocation_raw, object_pairs_hook=_pairs)) != digest(value["invocation"])):
                raise ValueError("invocation receipt disagrees")
        except (ValueError, TypeError, UnicodeError, RecursionError) as failure:
            raise PolicyRefusal("model-attribution-invalid") from failure
    # Job 05K: `resume` is the session the manager decided this attempt
    # resumes (None for a fresh decision or an older attempt).
    claimed = value.get("resume") if permitted == SCHEMA else None
    if permitted == SCHEMA:
        try:
            whole = raw if type(raw) is bytes and len(raw) <= MAX_OUTPUT else None
            bound = _claude_resume_valid(whole, claimed, resume, phase, ledger)
        except (KeyError, TypeError):
            bound = False
    else:
        bound = _codex_resume_valid(value.get("invocation"), resume, phase, delivery, ledger)
    if not bound:
        raise PolicyRefusal("model-attribution-invalid")
    expected = record(delivery, phase=phase, evidenced_build=value.get("evidenced_cli_build"), raw=raw,
                      partial=raw is None, log_retained=raw is not None,
                      invocation=value.get("invocation") if permitted == CONFIGURED_SCHEMA else None,
                      resume=claimed)
    if value != expected:
        raise PolicyRefusal("model-attribution-invalid")
    return expected


def diagnostic(value):
    if value is None:
        return "Requested: not selected (account default)"
    if value.get("schema") == CONFIGURED_SCHEMA:
        return ("Requested: " + str(value["requested_model"]) + "; basis: configured-model; "
                + ("Configured model accepted" if acceptable(value) else "Configured model not accepted")
                + "; actual participation unknown; " + value["reroute_observation"]
                + ("; surface: Codex " + value["selected_cli_build"] + " exec --json stdout (complete framed invocation observation required; substantive judgment belongs to independent review)"
                   if value["selected_cli_build"] in codex.SUPPORTED_BUILDS and value["evidenced_cli_build"] == value["selected_cli_build"]
                   else "; surface: unqualified or unknown CLI build")
                + "; invocation: adapter-recorded, host-validated; CLI build selected: "
                + str(value["selected_cli_build"]) + "; CLI build evidenced: "
                + (value["evidenced_cli_build"] or "no evidence")
                + "; admitted image: " + (value["image_digest"] or "no evidence")
                + "; attribution: " + value["outcome"]
                + ("; Service tier requested: " + value["service_tier"]["requested"] + "; observed: no evidence"
                   if value.get("service_tier") else ""))
    reported = value.get("contributors", [])
    present = value.get("mapped_identity") in reported
    return ("Requested: " + value["requested_model"] + "; mapped identity: " + value["mapped_identity"]
            + "; Reported contributors: " + (", ".join(reported) or "no evidence")
            + "; Requested model reported: " + ("yes" if present else "no" if reported else "no evidence")
            + "; CLI build selected: " + value["selected_cli_build"]
            + "; CLI build evidenced: " + (value.get("evidenced_cli_build") or "no evidence")
            + "; attribution: " + value["outcome"]
            + ("; Service tier requested: " + value["service_tier"]["requested"] + "; observed: "
               + (value["service_tier"]["observed"] or "no evidence") if value.get("service_tier") else ""))


def acceptable(value):
    return ((value.get("schema") == SCHEMA and value.get("outcome") == "matched")
            or (value.get("schema") == CONFIGURED_SCHEMA and value.get("basis") == "configured-model"
                and value.get("outcome") == "configured-model-accepted"))


def invocation_record(delivery, phase, argv, environment, status, *, expected_home=None, evidenced_build=None):
    """Capture the actual adapter call vector, never infer it from stdout.

    Prompt content is represented by its exact UTF-8 digest/length. No prompt,
    credential, private HOME or scratch path is copied to ordinary metadata.
    This is adapter-recorded evidence, not independent host observation.
    """
    from . import digest, context_record
    from .conversation import carried
    if type(argv) is not list or not argv or any(type(x) is not str for x in argv):
        return None
    prompt = argv[-1].encode("utf-8")
    # 09S: `argv_digest` NAMES THE VECTOR THE PROCESS ACTUALLY RAN -- under the shared prompt transport (`carried`) a
    # prompt one argument cannot carry travels on stdin, with no prompt operand (Codex: `-`) -- as the context
    # receipt's does. `argv_prefix` stays the selected policy's prefix and the prompt its own digest and size.
    expected_home = delivery["contract"]["adapter"]["home"] if expected_home is None else expected_home
    return {"selection_digest": digest(delivery), "phase": phase, "evidenced_cli_build": evidenced_build,
            "argv_prefix": argv[:-1], "prompt_digest": "sha256:" + hashlib.sha256(prompt).hexdigest(),
            "prompt_bytes": len(prompt), "argv_digest": digest(carried(argv)[0]),
            "environment_policy": delivery["contract"]["adapter"]["environment_policy"],
            "environment_validated": (set(environment) == set(delivery["contract"]["adapter"]["environment_policy"])
                and environment.get("PATH") == delivery["contract"]["adapter"]["environment_policy"]["PATH"]
                and environment.get("HOME") == expected_home
                and ("CODEX_HOME" not in delivery["contract"]["adapter"]["environment_policy"]
                     or environment.get("CODEX_HOME") == expected_home + "/codex")),
            "context_label": context_record(delivery["contract"]["adapter"], phase),
            "status": status}


def configured_record(delivery, *, phase, evidenced_build, raw, partial, raw_digest,
                      log_retained, invocation):
    from . import argv, digest, context_record
    import re
    selected = delivery["contract"]["selection"]
    adapter = delivery["contract"]["adapter"]
    profile = delivery["contract"].get("runtime_profile", {})
    image = profile.get("image_digest")
    sha = lambda value: type(value) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None
    if type(evidenced_build) is not str or not evidenced_build:
        evidenced_build = None
    observed = codex.stream_outcome(raw, partial=partial) if log_retained else "unclassified"
    required = {"argv_prefix", "prompt_digest", "prompt_bytes", "argv_digest", "environment_policy",
                "environment_validated", "context_label", "status", "selection_digest", "phase", "evidenced_cli_build"}
    launch_record = isinstance(invocation, dict) and invocation.get("schema") == "baton.codex-launch/1"
    if launch_record:
        required.update(("schema", "attempt_id", "observation"))
        observed = invocation.get("observation")
        if invocation.get("attempt_id") != delivery["attempt_id"] or observed not in ("complete", "faulted", "rerouted", "unclassified"):
            observed = "unclassified"
    continuations_valid = True
    try:
        fresh_prefix = argv(adapter, selected, "")[:-1]
    except (ValueError, KeyError, TypeError):
        fresh_prefix = None
    expected_prefix = fresh_prefix
    if launch_record and "resumed_session" in invocation:
        # Job 05K: the attempt resumed its recorded provider thread; the
        # launch vector is the evidenced `exec resume` form of the policy argv.
        required.add("resumed_session")
        session = invocation.get("resumed_session")
        if fresh_prefix is not None and type(session) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,255}", session):
            expected_prefix = fresh_prefix[:2] + ["resume"] + fresh_prefix[2:] + [session]
        else:
            expected_prefix = None
    if launch_record and 'continuations' in invocation:
        required.update(('session_id', 'continuations'))
        try:
            continuations_valid = _continuations_valid(invocation, fresh_prefix)
        except (ValueError, KeyError, TypeError):
            continuations_valid = False
    valid = False
    try:
        valid = (type(invocation) is dict and set(invocation) == required
                 and continuations_valid
                 and invocation["selection_digest"] == digest(delivery) and invocation["phase"] == phase
                 and invocation["evidenced_cli_build"] == evidenced_build
                 and invocation["argv_prefix"] == expected_prefix
                 and sha(invocation["prompt_digest"]) and sha(invocation["argv_digest"])
                 and type(invocation["prompt_bytes"]) is int and invocation["prompt_bytes"] > 0
                 and invocation["environment_policy"] == adapter["environment_policy"]
                 and invocation["environment_validated"] is True
                 and invocation["context_label"] == context_record(adapter, phase)
                 and type(invocation["status"]) is int and invocation["status"] == 0
                 and sha(image) and delivery["adapter_digest"] == digest(adapter)
                 and delivery["profile_digest"] == digest(profile)
                 and profile["provider"] == "codex" and profile["model"] == selected["requested_model"]
                 and profile["cli_build"] == selected["cli_build"]
                 and adapter["participation_sources"] == [] and phase in ("implementation", "review", "design"))
    except (ValueError, KeyError, TypeError):
        pass
    if selected["cli_build"] not in codex.SUPPORTED_BUILDS or evidenced_build != selected["cli_build"]:
        observed = "unknown"
    outcome = ("faulted" if launch_record and (observed == "faulted" or invocation.get("status") != 0) else
               "incomplete" if launch_record and observed == "unclassified" else
               "rerouted" if observed == "rerouted" else
               "unqualified-build" if selected["cli_build"] not in codex.SUPPORTED_BUILDS else
               "conflicting" if evidenced_build not in (None, selected["cli_build"]) else
               "missing" if invocation is None or evidenced_build is None or not sha(image) or observed != "complete" else
               "conflicting" if not valid or evidenced_build != selected["cli_build"] else "configured-model-accepted")
    answer = {"schema": CONFIGURED_SCHEMA, "basis": "configured-model", "attempt_id": delivery["attempt_id"],
              "job_id": delivery["home_identity"]["job_id"], "phase": phase, "provider": "codex",
              "selected_cli_build": selected["cli_build"], "evidenced_cli_build": evidenced_build,
              "requested_model": selected["requested_model"], "image_digest": image,
              "selection_digest": digest(delivery), "contributors": [], "contributor_sources": {},
              "actual_participation": "unknown", "invocation": invocation, "outcome": outcome,
              "reroute_observation": "reroute observed" if observed == "rerouted" else
                  "no reroute observed" if observed == "complete" else "reroute observation incomplete",
              "evidence": {"digest": raw_digest if raw_digest is not None else
                  "sha256:" + hashlib.sha256(raw).hexdigest() if type(raw) is bytes else None,
                  "log": {"attempt_id": delivery["attempt_id"], "stream": "provider.stdout"}}}
    if launch_record:
        answer["evidence"] = {"digest": digest(invocation),
                              "log": {"attempt_id": delivery["attempt_id"], "stream": "provider.invocation"}}
    if "service_tier" in selected:
        answer["service_tier"] = {"requested": selected["service_tier"], "observed": None, "outcome": "missing"}
    return answer


def _continuations_valid(invocation, prefix):
    """Closed receipt chain for at most two same-session inbox continuations."""
    import re
    session = invocation.get('session_id')
    turns = invocation.get('continuations')
    if (type(session) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,255}', session)
            or type(turns) is not list or not 1 <= len(turns) <= 2):
        return False
    expected = prefix[:2] + ['resume'] + prefix[2:] + [session]
    keys = {'selection_digest', 'phase', 'evidenced_cli_build', 'argv_prefix', 'prompt_digest',
            'prompt_bytes', 'argv_digest', 'environment_policy', 'environment_validated', 'context_label', 'status', 'observation'}
    same = ('selection_digest', 'phase', 'evidenced_cli_build', 'environment_policy', 'environment_validated', 'context_label')
    for turn in turns:
        if (type(turn) is not dict or set(turn) != keys or turn['argv_prefix'] != expected
                or turn['status'] != 0 or type(turn['status']) is not int or turn['observation'] != 'complete'
                or any(turn[key] != invocation[key] for key in same)
                or type(turn['prompt_bytes']) is not int or turn['prompt_bytes'] <= 0
                or any(type(turn[key]) is not str or not re.fullmatch(r'sha256:[0-9a-f]{64}', turn[key]) for key in ('prompt_digest', 'argv_digest'))):
            return False
    return True
