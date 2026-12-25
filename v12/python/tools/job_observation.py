"""Shared, read-only interpretation of /9 execution and /10 MANUAL lifecycle facts."""
import datetime
import json
import math
import re
import shlex

# 082: the one renderer's template label; pure text, no I/O.
import baton_v12.command_line as command_line

from baton_v12.episode_endings import CORRECTION_ENDINGS  # 08V: one definition, no manager-package import
from baton_v12.worker_caps import admitted as _admitted_caps, text as _caps_text  # 09H: 099's caps, dependency-free
from baton_v12.status_words import INTEGRATE  # 0AM: the one spelling, shared with the manager and owner commands

UNKNOWN = "unknown"
TERMINAL_STATES = ("changes-requested", "completed", "exceptional", "cancelled")
OPERATOR_ACTION_STATES = ("changes-requested",)
HELD_STATES = ("blocked", "queued")
STALE_SECONDS = 30.0


def stale_ages(*ages):
    """Absent/invalid required age is unknown, never fresh."""
    return any(age is None or not math.isfinite(age) or age < 0 or age >= STALE_SECONDS for age in ages)


def observation_age(observed_at, now):
    try:
        return now - _instant(observed_at)
    except (ValueError, TypeError, OverflowError):
        return None


_STATUS_STAGE_STATES = ("blocked", "queued", "offered", "claimed", "starting",
                        "waiting", "running", "reviewing", "integrating", "answering",
                        "changes-requested", "completed", "exceptional", "cancelled",
                        "awaiting-answer", "answered", "correcting")
_STATUS_ADAPTER_CODES = ("declaration-set-invalid", "declaration-name-unsupported",
                         "role-output-missing", "other-role-output-required")
_STATUS_FAULT_CODES = ("agent", "answer", "entitlement", "exchange", "input",
                       "launch", "output", "protocol", "replay", "session")


def _status_text(value):
    # Identifiers remain one line even in a damaged publication.
    return json.dumps(value if type(value) is str and value else "unknown",
                      ensure_ascii=True)[1:-1]


COMMAND_FACT = "Run exactly as shown: "
PENDING_ACTION = "Pending action: "     # 094: the label of each owner act a Run's first phase carries (`owner_facts`)
FIX_FACT_PREFIX = "Fix (alternative "
# 05L-D round 4: a command the owner must complete first is a TEMPLATE, and its
# label says so and names the words to replace. It is still one verbatim line.
# 082: defined once, in the one renderer (`baton_v12.command_line`).
TEMPLATE_FACT = command_line.TEMPLATE_FACT
template_label = command_line.template_label


def is_command_fact(fact):
    """A fact ending in one verbatim command: renderers never wrap or cut it."""
    return type(fact) is str and (fact.startswith(COMMAND_FACT) or fact.startswith(FIX_FACT_PREFIX) or fact.startswith(TEMPLATE_FACT))


def split_command_fact(fact):
    """(label, command) of a command fact."""
    if fact.startswith(COMMAND_FACT):
        return COMMAND_FACT.rstrip(), fact[len(COMMAND_FACT):]
    if fact.startswith(TEMPLATE_FACT):
        label, _, command = fact.partition(": ")
        return label + ":", command
    label, _, command = fact.partition("): ")
    return label + "):", command


def _command_text(value):
    """02Y R2: a printed shell command, VERBATIM -- never escaped, because
    escaping would change what a paste runs. A value that is not one printable
    line is withheld instead (None)."""
    if type(value) is not str or not value or any(ord(char) < 32 or 127 <= ord(char) < 160 for char in value):
        return None
    return value


def is_argv(value):
    """Whether VALUE is an exit's command: a non-empty list of words."""
    return type(value) is list and bool(value) and all(type(word) is str for word in value)


def argv_text(argv):
    """R144: THE ONE printed line of an exit's argv (`shlex.join`, then `_command_text`'s verbatim rule), or None
    when it is not an argv or not one printable line."""
    return _command_text(shlex.join(argv)) if is_argv(argv) else None


def exit_command_text(command):
    """R144 (owner rule 2026-12-21: every place that shows a refusal or a decision prints its exit commands): THE ONE
    printed line of an exit's `command`, whichever shape its owner published -- an argv (`argv_text`), or a line an
    older owner journalled whole (a credential hold's, a cost tier nomination's), verbatim -- or None when it names
    none or is not one printable line. Every status, TUI and CLI reader of exits prints through it."""
    return argv_text(command) if type(command) is list else _command_text(command)


def lifecycle_problem(job):
    if job.get("owner_closure") and job.get("control_mode") == "MANUAL" and job.get("lifecycle") == "closed":
        return None
    if _mapping(job.get("owner_closure")).get("completed") and job.get("lifecycle") == "closed":
        return None  # 07H: an owner completion closes an ordinary Run without manual control
    if "mode" not in job and "lifecycle" not in job:
        return None
    if job.get("mode") != "MANUAL" or job.get("lifecycle") not in ("open", "closed"):
        return "the published Run mode or owner lifecycle is unknown"
    if not isinstance(job.get("stages"), list):
        return "a MANUAL Run must publish its planned phases"
    return None


def control_indicator(job):
    """Phase control is independent of execution and outcome."""
    return "M" if job.get("mode") == "MANUAL" or job.get("control_mode") == "MANUAL" else " "


def worker_identity_text(identity):
    """05C (SCH-3b): `Worker identity: vendor/family/model · account A · worker W
    · reported M` (or `· unconfirmed`; 08A: the producer's own `text`, e.g. `· pending: the provider has not
    started`, while no assessment exists), or None without an allocated worker."""
    identity = _mapping(identity)
    if not identity:
        return None
    named = "/".join(str(identity.get(key) or "unknown") for key in ("vendor", "family", "model"))
    reported = identity.get("reported")
    return ("Worker identity: " + named + " · account " + str(identity.get("account") or "unknown") + " · worker "
            + str(identity.get("worker") or "unknown") + " · "
            + ("reported " + ", ".join(str(one) for one in reported) if identity.get("confirmation") == "reported" and reported
               else str(identity["text"]) if identity.get("text") else "unconfirmed"))


def approval_headline(approval):
    """084E1 (DESIGN SCH-2n amendment): "Awaiting owner approval: NAME", the approved stage's frozen display name."""
    return "Awaiting owner approval: " + _status_text(approval.get("name") or approval.get("stage") or "unknown stage")


_TIER_REASONS = {"start": "the Run's starting tier", "owner": "the owner's --tier", "design": "the approved design's tier",
                 "sticky": "the bound worker's tier",
                 "review-floor": "at least the reviewed attempt's tier",
                 "re-picked": "re-picked: the bound reviewer was below the reviewed attempt's tier"}


# 05Q (owner 2026-12-16): the names of the model catalog v2 tier scale. Tier
# numbers are open-ended; an unnamed tier is shown by number alone.
# Tier 0 is reserved: an instance overlay may define it, and it is used only
# when a Job or the instance's start tier explicitly asks.
TIER_NAMES = {0: "reserved", 1: "everyday", 2: "strong", 3: "hard"}
CATALOG_VERSION = 2  # the tier scale the names above belong to
UNTIERED_TEXT = "untiered: tier selection not applied"
_BASIS = {"configured": "configured level", "provider-default": "provider default level"}


def _scale(value, version):
    """`2 strong`, or `4 (catalog v1)` for a tier recorded on another scale."""
    version = version if type(version) is int else 1
    if version != CATALOG_VERSION:
        return str(value) + " (catalog v" + str(version) + ")"
    return str(value) + (" " + TIER_NAMES[value] if value in TIER_NAMES else "")


def attempt_tier_text(record):
    """05C (SCH-3c): `cost tier N (why)` of one attempt, or None (untiered).
    05Q: with its tier's scale, and the attempt's frozen model@level and
    whether that level was configured or the provider's default; the
    provider never confirms a level, so it is said to be requested."""
    record = _mapping(record)
    if record.get("untiered") is True:
        # 05Q (review r4): said per attempt, also when the Run's other
        # phases or attempts recorded tiers.
        return UNTIERED_TEXT + (" (" + record["basis"] + ")" if isinstance(record.get("basis"), str) else "")
    if type(record.get("tier")) is not int:
        return None
    why = _TIER_REASONS.get(record.get("reason"), str(record.get("reason")))
    if record.get("floor_basis") == "start-tier":
        # 05Q (review r3): said as it happened. The reviewed attempt's tier
        # was of another catalog version (or it had none), so nothing was
        # compared: the floor is the instance's start tier.
        why = (("re-picked: the bound reviewer was below " if record.get("reason") == "re-picked" else "at least ")
               + "the instance's start tier " + _scale(record.get("floor"), record.get("catalog_version"))
               + ", the fallback floor: the reviewed attempt's tier is of another catalog version or it has none")
    elif record.get("reason") in ("review-floor", "re-picked") and type(record.get("floor")) is int:
        why += " " + _scale(record["floor"], record.get("catalog_version"))
    said = "cost tier " + _scale(record["tier"], record.get("catalog_version")) + " (" + why + ")"
    if isinstance(record.get("model"), str):
        said += (" on " + record["model"] + " (" + _BASIS.get(record.get("level_basis"), "level")
                 + ", requested; not confirmed by the provider)")
    return said


def _seconds_text(milliseconds):
    seconds = int(milliseconds) // 1000
    return (str(seconds // 60) + "m " + str(seconds % 60) + "s") if seconds >= 60 else str(seconds) + "s"


def provider_session_text(record):
    """Job 05K: one attempt's conversation from its settled record (or, while
    it runs, its decision): `context resumed …`, `context fresh (why) …`,
    `context resume requested …`, `WARNING: context not resumed: transcript
    unproved: <check> (<why>)` when a resume was possible but did not happen
    (owner ruling 2026-12-24), or,
    for a resumed attempt whose turn was not
    proved, `resume discarded: why` (its line is restored and its fresh
    successor is the next attempt row), then the attempt's cost, elapsed time,
    turns and tokens, each marked incomplete or unavailable when it was not
    measured whole. None when the attempt has no label (before 05K)."""
    record = _mapping(record)
    outcome = record.get("outcome")
    if outcome not in ("resumed", "fresh", "requested", "discarded"):
        return None
    short = lambda value: _status_text(value)[:12] if type(value) is str else "unknown"
    if outcome == "resumed":
        text = "context resumed session " + short(record.get("session_id"))
    elif outcome == "requested":
        text = "context resume requested (session " + short(record.get("requested")) + ")"
    elif outcome == "discarded":
        text = "resume discarded: " + _status_text(record.get("reason") or "the resumed turn failed")[:200] \
            + " (session " + short(record.get("requested")) + ")"
    elif type(record.get("warning")) is str:
        # Owner ruling 2026-12-24: a resume was possible but did not happen -- not a routine fresh start.
        text = "WARNING: " + _status_text(record["warning"])[:40] + ": " + _status_text(record.get("reason") or "unknown")[:200]
    else:
        text = "context fresh (" + _status_text(record.get("reason") or "unknown")[:200] + ")"
    # A record settled before the owner ruling of 2026-12-24 (a session is never copied to another worker) may still
    # name the worker its transcript was carried from; nothing decides a carry any more.
    if outcome != "fresh" and type(record.get("carried_from")) is str:
        text += " (carried from worker " + _status_text(record["carried_from"]) + ")"
    if outcome == "requested":
        return text
    spent = [_session_cost(record), _session_time(record) or "time unavailable"]
    if type(record.get("turns")) is int:
        spent.append(str(record["turns"]) + " turns")
    usage = _mapping(record.get("usage"))
    names = (("input_tokens", "in"), ("cached_input_tokens", "cached in"), ("output_tokens", "out"),
             ("reasoning_output_tokens", "reasoning"), ("cache_read_input_tokens", "cache read"),
             ("cache_creation_input_tokens", "cache write"))
    tokens = [label + " " + format(usage[name], ",") for name, label in names if type(usage.get(name)) is int]
    usage_state = record.get("usage_state")
    spent.append(("tokens " + ", ".join(tokens) + (" (incomplete)" if usage_state == "incomplete" else ""))
                 if tokens else "tokens " + ("incomplete" if usage_state == "incomplete" else "unavailable"))
    return text + "; " + "; ".join(spent)


def _marked(state, value):
    return value if state == "measured" else "at least " + value + " (incomplete)" if state == "incomplete" else value


def _session_cost(record):
    """One attempt's cost from its provider-session record (`$1.23`, marked when incomplete)."""
    cost, cost_state = record.get("cost_microusd"), record.get("cost_state")
    return (_marked(cost_state, "$" + format(cost / 1000000, ".2f")) if type(cost) is int
            else "cost " + ("incomplete" if cost_state == "incomplete" else "unavailable"))


def _session_time(record):
    """One attempt's measured provider time from its provider-session record, or None."""
    elapsed = record.get("elapsed_ms")
    return _marked(record.get("elapsed_state"), _seconds_text(elapsed)) if type(elapsed) is int else None


def tier_cell(job):
    """05C: the index's TIER cell; blank for an untiered Run (before 05C, or
    not started), so an index with no tiered Run has no TIER column. 083
    (owner 2026-12-20): only the Job's tier number -- tiers are per Job (066)
    and its phases may run different workers, so no worker's model is named
    here; the Job detail lists each phase's worker (`phase_workers`)."""
    tier = _mapping(job.get("cost_tier"))
    # 05Q (review r3): tier selection was not applied (no worker of the
    # phase runs a catalogued model) -- said, never a blank cell.
    if type(tier.get("current")) is not int:
        return "untiered" if isinstance(tier.get("untiered"), str) else ""
    return str(tier["current"])


TIER_LEGEND = ("TIER: the Job's cost tier (1 everyday, 2 strong, 3 hard; an instance's catalog may add higher "
               "tiers, or the reserved tier 0, used only when asked; the Job detail names each phase's worker); "
               "untiered: tier selection not applied, no worker of the phase runs a model "
               "the catalog knows (the Job detail gives the overlay commands); blank: not started, or reserved before "
               "cost tiers")


def phase_worker_text(stage):
    """083 (owner 2026-12-20): the worker that last served one phase,
    `provider model@level` (the configured identity; the provider never
    confirms a level), from the status's `served_by` (kept after that
    attempt ended), or None before any worker was allocated."""
    stage = _mapping(stage)
    identity = _mapping(stage.get("served_by") or stage.get("worker_identity"))
    provider = identity.get("provider") or identity.get("vendor")
    if not provider and not identity.get("model"):
        return None
    return _status_text(provider or "unknown provider") + " " + _status_text(identity.get("model") or "unknown model")


def phase_workers(phases):
    """083: the Job detail's line naming, per phase (by its shared
    `phase_label`), the worker that served it; None when no phase has had
    one. The one composer the TUI detail, the viewer and `status` print."""
    served = [str(phase.get("phase_label") or phase.get("stage_id")) + " " + phase["served_by"]
              for phase in phases if isinstance(phase.get("served_by"), str)]
    return ("Workers: " + "; ".join(served)) if served else None


def _rows_text(value):
    return [str(one) for one in value] if isinstance(value, list) and value else ["none named"]


def tier_summary(job):
    """05C: the Run's tier history and the Job's task kind for the detail summary."""
    tier = _mapping(job.get("cost_tier"))
    said = ""
    if isinstance(tier.get("untiered"), str):
        said += ("; " + tier["untiered"] + " (" + str(tier.get("reason")) + ": " + ", ".join(_rows_text(tier.get("workers")))
                 + ")"
                 + (" to attempt(s) " + ", ".join(_rows_text(tier.get("untiered_attempts"))) + " of phase(s) "
                    + ", ".join(_rows_text(tier.get("phases"))) if type(tier.get("current")) is int else "")
                 + "; fix: " + str(tier.get("fix")))
    if type(tier.get("current")) is int:
        version = tier.get("catalog_version")
        # 083: the Job's tier, never beside one phase's worker (`phase_workers` names each).
        said += ("; cost tier " + _scale(tier["current"], version) + " (started at " + _scale(tier.get("start"), version)
                 + ", " + str(tier.get("start_reason")) + ")")
        if tier.get("no_progress_rounds"):
            # Owner ruling 2026-12-17: shown, never acted on; the owner nominates a higher tier
            # (its commands are verbatim facts of the detail: `nomination_facts`).
            said += "; " + str(tier["no_progress_rounds"]) + " no-progress round(s)" + (
                ", tier " + str(tier["nominated_tier"]) + " only by the owner's nomination"
                if type(tier.get("nominated_tier")) is int else "")
    if isinstance(job.get("fit"), str):
        said += "; task kind " + job["fit"]
    return said


def nomination_facts(job):
    """06K (owner ruling 2026-12-17): a Run with no-progress rounds below a
    placed higher tier: what the owner may do, then each exit's complete
    command as its own verbatim fact (never wrapped or cut). [] otherwise."""
    tier = _mapping(job.get("cost_tier"))
    exits = [one for one in _rows(tier.get("nominate")) if isinstance(one.get("label"), str) and isinstance(one.get("text"), str)]
    if not exits or type(job.get("cancellation")) is dict:
        return []
    return (["No progress: " + str(tier.get("no_progress_rounds")) + " round(s) at cost tier " + str(tier.get("current"))
             + "; tiers above it run only when the owner nominates one (tier " + str(tier.get("nominated_tier")) + ")"]
            + exit_facts(shown_exits(exits)))


def decision_actions(job, phases):
    """Single external-action classifier for all views and future escalation users.

    The exhaustive positive/negative inventory is DECISION-STATUS.md. Inputs
    are canonical read fields; diagnostic prose never determines membership.
    Terminal headlines and concurrent progress take precedence in _job_headline.
    """
    if job.get("successful_done") or job.get("owner_closure") or job.get("superseded") or job.get("lifecycle") == "closed" or integration_receipt(job) or integration_declined(job):
        return []
    actions = []
    job_id = shlex.quote(str(job.get("job_id", "unknown")))
    # 01L S6c: Run-level acts name the Run (R) first.
    common = " " + job_id + " --instance <instance>"
    # 01L S6b: Job-level acts name the Job (J); they pin its current Run.
    cancel = "job cancel " + shlex.quote(str(run_work_id(job) or "<job>")) + " --instance <instance> --reason <reason>"
    def add(phase, reason, command, verbatim=False, decisive=False, fill=None):
        action = dict(phase=phase, reason=reason, command=command)
        if verbatim:
            # 02Y R2: one complete, concrete command shown on its own line, never wrapped.
            action["verbatim"] = True
        if fill:
            # 09L (review r2 8): a template's words to replace, so it is printed as one (`command_line.template_label`).
            action["fill"] = list(fill)
        if decisive:
            # 07F: the Run's own recovery decision; DECISION whatever its other phases do.
            action["decisive"] = True
        if action not in actions:
            actions.append(action)

    def review_replacement():
        # 03P: a failed review keeps its review attachment, which no Start replaces.
        # With nothing else owed, the supported exit is ending and replacing the Run.
        failed_review, review_stage = next(((phase, stage) for stage, phase in zip(_rows(job.get("stages")), phases)
                                            if frozen_kind_is(stage, "review") and phase["state"] == "exceptional"), (None, None))
        if failed_review is not None and not actions and not job.get("replacement"):
            work = shlex.quote(str(review_stage.get("work_id") or "<job>"))
            replace = ("job replace-run " + work + " --instance <instance> --expect-run " + job_id
                       + " --request-id <fresh-uuid> --reason <reason>")
            if type(job.get("cancellation")) is not dict:
                add(failed_review["stage_id"], "Review failed and still holds its review attachment, which no Start replaces; cancel the Run, then replace it",
                    cancel + "; " + replace)
            elif _mapping(job.get("cancellation")).get("shutdown") == "complete":
                add(failed_review["stage_id"], "Review failed and the Run is cancelled; replace the Run", replace)
        # SCH-2h: a host-managed Run is progressed by host phases; its worker
        # phases' Start is no owner decision.
        return [one for one in actions if not (_mapping(job.get("host")).get("managed") and one["reason"] == "Owner Start required")]

    if _mapping(job.get("cancellation")).get("shutdown") == "complete":
        # Settled cancellation retires old phase actions. A recorded review
        # failure still has its independent replacement exit (03P).
        return review_replacement()

    for question in _rows(job.get("owner_questions")):
        if question.get("state") == "open" and question.get("kind") == "escalation" and question.get("destination"):
            phase = str(question.get("phase", "unknown"))
            add(phase, _status_text(question.get("question")), "run thread answer" + common
                + " --request " + shlex.quote(str(question.get("request_id", "unknown")))
                + " --phase " + shlex.quote(phase) + " --checkpoint " + shlex.quote(str(question.get("checkpoint_id", "<request-checkpoint>"))) + " --body <answer>")
    # Recovery records are immutable; the projection supplies the latest decision
    # per failure/attempt, so an old hold cannot outlive an approval or denial.
    def flag(name, value):
        return " --" + name + "=" + shlex.quote(str(value if value is not None else "<" + name + ">"))

    def flags(names, values):
        return "".join(flag(option, values.get(member)) for option, member in names)

    def repeated(name, values):
        return "".join(flag(name, word) for word in values) if isinstance(values, (list, tuple)) and values else flag(name, None)

    for record in _rows(job.get("owner_decisions")):
        if record.get("state") not in ("pending", "held"):
            continue
        phase = str(record.get("phase", "unknown"))
        decision = _mapping(record.get("decision"))
        expected = _mapping(record.get("expected")) or _mapping(decision.get("expected"))
        stores = " --store <job-store> --authority-uuid <authority-uuid> --incarnation <reader-id> --control <control-store> --authority <authority-store> --instance <instance> --participant <owner-participant>"
        # The command shows the approval form, not an approval recommendation.
        # The owner may substitute --deny or --hold after inspecting the facts.
        choice = " --decision-id <new-decision-id> --approve"
        profile = flags((("profile", "profile"), ("profile-digest", "profile_digest")), decision)
        reason = " (choose --approve, --deny or --hold; approval command shown)"
        if record.get("kind") == "recovery":
            selector = " --failure " + shlex.quote(str(record["failure_key"]))
            operands = flags((("expect-failure-digest", "failure_digest"), ("expect-candidate-base", "candidate_base"),
                              ("expect-candidate-head", "candidate_head"), ("expect-candidate-digest", "candidate_content_digest")), expected)
            if expected.get("report_digest") is not None:
                operands += flag("expect-report-digest", expected["report_digest"])
            correction = _mapping(decision.get("correction"))
            operands += repeated("original-verification", expected.get("original_argv")) + repeated("corrected-verification", correction.get("argv"))
            operands += flag("context-digest", correction.get("context_digest")) + profile + repeated("stage", decision.get("stages"))
            lineage = _mapping(decision.get("lineage"))
            if lineage:
                operands += flags((("prior-successor", "successor_job_id"), ("prior-verification-attempt", "verification_attempt_id"),
                                   ("prior-verification-digest", "verification_result_digest")), lineage)
            add(phase, "Owner recovery decision required" + reason, "run recovery-item" + stores + selector
                + "; run recovery-decide" + stores + selector + choice + operands, decisive=True)
        elif record.get("kind") == "publication":
            selector = " --stage " + shlex.quote(phase) + " --episode " + str(record["episode"])
            operands = flag("expect-attempt", record["attempt_id"]) + flags((("expect-selection-digest", "selection_digest"),
                ("expect-candidate-base", "candidate_base"), ("expect-candidate-head", "candidate_head"),
                ("expect-output-digest", "output_tree_digest"), ("expect-output-bytes", "output_total_bytes"),
                ("expect-producer-status", "producer_status"), ("context-digest", "verification_context_digest")), expected)
            operands += repeated("producer-verification", expected.get("producer_argv")) + flag("declaration-digest", decision.get("declaration_digest"))
            operands += profile + repeated("stage-word", decision.get("stages"))
            add(phase, "Owner publication decision required" + reason, "run publication-inspect " + job_id + stores + selector
                + "; run publication-decide " + job_id + stores + selector + choice + operands)
    mail = _mapping(job.get("mail"))
    if mail and type(job.get("cancellation")) is not dict:
        # 092 M3: THE RUN'S CROSS-TEAM MAIL HOLDS, each exit the projection published (`mail_delivery`, argv data)
        # its own verbatim action. A launch held on a conversation too long for one phase input (its current
        # attempt was refused before its runtime started), and (plan 3.3) messages the Run never handled, which
        # hold it before INTEGRATE.
        launch = _mapping(mail.get("held"))  # the projection publishes it only while its attempt is current

        def _count(value):
            return str(value) if type(value) is int and type(value) is not bool else "unknown"
        sets = []
        if launch:
            sets.append((_status_text(launch.get("stage_id", "mail")), _status_text(launch.get("reason")) + ": the prompt with the whole "
                         "conversation is " + _count(launch.get("bytes")) + " bytes, over its "
                         + _count(launch.get("limit")) + "-byte bound; close the thread with a summary and "
                         "cancel this Run, then replace it or finish the Job"
                         + ("" if not launch.get("note") else " (" + _status_text(launch["note"]) + ")"), launch.get("exits")))
        waiting = _rows(mail.get("unhandled"))
        if waiting:
            pending = _mapping(mail.get("replacement"))
            sets.append(("mail", "held before " + INTEGRATE + ": message " + ", ".join(
                _status_text(one.get("message_id")) + " from " + _status_text(one.get("team")) for one in waiting)
                + " arrived during the Run and was not handled; " + (
                    "replacement Run " + _status_text(pending.get("run_id")) + " is " + _status_text(pending.get("state"))
                    + " (its first attempt is delivered the mail at launch); until it supersedes this Run, settle the "
                    "message" if pending else
                    "settle the message, or replace the Run where offered (its first attempt is delivered the mail at "
                    "launch)"), mail.get("exits")))
        elif _mapping(mail.get("replacement")):
            # 09T: A REPLACEMENT IN PROGRESS HOLDS AN ACCEPTED RUN by itself (`run_replacement.pending`, the predicate
            # integration refuses on): its mail settled, it is still not READY until the replacement supersedes it.
            pending = _mapping(mail["replacement"])
            sets.append(("replacement", "replacement Run " + _status_text(pending.get("run_id")) + " is "
                         + _status_text(pending.get("state")) + "; integration refuses this Run while its replacement "
                         "stands (once admitted, the replacement supersedes it)" + (
                             "" if pending.get("admitted") else
                             "; to integrate this Run instead, withdraw the replacement"), pending.get("exits")))
        for phase, reason, held_exits in sets:
            published = [one for one in shown_exits(held_exits) if one["command"]]
            for index, one in enumerate(published, 1):
                add(phase, reason + " (exit " + str(index) + " of " + str(len(published)) + ": " + one["label"] + ")",
                    one["command"], verbatim=True, decisive=True, fill=one.get("fill"))
    held = _mapping(job.get("correction_hold"))
    if held and type(job.get("cancellation")) is not dict:
        # Job 054: A RUN HELD ON ITS CORRECTION-ROUND ALLOWANCE, or on an
        # unchanged resubmission. The record names the rounds, the repeated
        # finding by its last verdict and the owner's three exits.
        verdict = _mapping(held.get("verdict"))
        findings = _mapping(verdict.get("findings"))
        candidate = _mapping(held.get("candidate"))
        why = ("implementation resubmitted the rejected candidate unchanged (head "
               + _status_text(candidate.get("head")) + ")"
               if held.get("reason") == "identical-resubmission" else "correction-round allowance exhausted")
        phase = _status_text(_mapping(_mapping(held.get("bound")).get("implementation")).get("stage_id", "implementation"))
        def count(value):
            return str(value) if type(value) is int and type(value) is not bool else "unknown"
        summary = ("Correction HOLD: " + why + "; rounds used " + count(held.get("used")) + " of "
                   + count(held.get("allowance")) + " (" + _status_text(held.get("origin")) + "); last verdict "
                   + _status_text(verdict.get("verdict_id")) + " changes-requested on checkpoint "
                   + _status_text(verdict.get("checkpoint_id")) + "; findings " + _status_text(findings.get("locator"))
                   + "; continue one round, revise the direction, or cancel")
        # 08W (r1): each exit is its own verbatim action -- the record's own published command
        # (`correction_hold.commands`), its held producer stage from the record -- never one chained line.
        exits = correction_hold_exits(job)
        for index, (label, command) in enumerate(exits, 1):
            add(phase, (summary if index == 1 else "Correction HOLD") + " (exit " + str(index) + " of " + str(len(exits)) + ": " + label + ")",
                command, verbatim=True)
        if not exits:
            add(phase, summary, "no command is printed; the hold publishes none")
    uncertain = _mapping(job.get("review_uncertainty"))
    if uncertain and type(job.get("cancellation")) is not dict:
        # 09V: the Run's review uncertainty item held for the owner (`review_uncertainty.held_of`). Each
        # structured exit it publishes (another round, re-review with owner verification, cancel, the read-only
        # item) is its own verbatim action, read by the one exits reader (`shown_exits`).
        phase = _status_text(uncertain.get("stage_id", "review"))
        published = [one for one in shown_exits(uncertain.get("exits")) if one["command"]]
        for index, one in enumerate(published, 1):
            # The explanation once, on the first exit; the others name only their place (as a correction hold's).
            add(phase, (UNCERTAINTY_HELD if index == 1 else "Review uncertain") + " (exit " + str(index) + " of "
                + str(len(published)) + ": " + one["label"] + ")", one["command"], verbatim=True, decisive=True, fill=one.get("fill"))
        if not published:
            add(phase, UNCERTAINTY_HELD, "no command is printed; the item publishes none", decisive=True)
    approval = _mapping(job.get("design_approval"))
    if approval and approval.get("launched") is None:
        receipt = _mapping(approval.get("receipt"))
        if not receipt or receipt.get("epoch") != approval.get("epoch"):
            # 084E1 (DESIGN SCH-2n amendment): keyed by the approved stage. The owner writes the approval document,
            # reads it, then approves exactly it: each structured exit the record publishes
            # (`design_approval.approval_exits`, an argv) is its own verbatim action, never one chained line.
            # Read by the one exits reader (`shown_exits`, review r1 K).
            published = [(one["label"], one["command"]) for one in shown_exits(approval.get("exits")) if one["command"]]
            for index, (label, command) in enumerate(published, 1):
                add(_status_text(approval.get("stage", "design")), approval_headline(approval) + " (step " + str(index)
                    + " of " + str(len(published)) + ": " + label + ")", command, verbatim=True)
            if not published:
                add(_status_text(approval.get("stage", "design")), approval_headline(approval),
                    "no command is printed; the approval record publishes none")
    for stage, phase in zip(_rows(job.get("stages")), phases):
        identity = phase["stage_id"]
        kind = shlex.quote(identity.removeprefix(str(job.get("job_id")) + "/") if job.get("mode") == "MANUAL" else str(stage.get("kind", identity)))
        stop = (phase["live_attempt"] or {}).get("stop")
        settled = _mapping(stage.get("settlement")).get("attempt_id") == stage.get("attempt_id") and bool(stage.get("settlement"))
        if stop == "stopped" and not settled and settled_removal(stage) is None:
            add(identity, "Stopped attempt needs settlement", "run settle-attempt" + common + " --phase " + kind
                + " --attempt " + shlex.quote(str(stage.get("attempt_id"))) + " --request-id <stable-operation-id>")
        target = _mapping(stage.get("integration_hold"))
        if target.get("state") == "blocked" and target.get("attempt_id") == stage.get("attempt_id") and stage.get("attempt_id"):
            detail = _mapping(target.get("detail"))
            add(identity, "Integration target requires human inspection: " + _status_text(detail.get("next_action", "Inspect the retained target block and lease before deciding recovery"))
                + "; " + "; ".join(key + "=" + _status_text(value) for key, value in {**target, **detail}.items()
                                  if key in ("canonical_target_id", "entry_id", "lease_id", "publication_id", "attempt_id")),
                "baton-v12-stack status --instance <instance>")
        refused = preparation_refusal(stage) if phase["state"] == "exceptional" else None
        unproved = resume_hold_exits(stage, "writer-unproved") if refused is not None and phase["live_attempt"] else []
        unjudged = resume_hold_exits(stage, "judgement-refused") if phase["live_attempt"] and type(job.get("cancellation")) is not dict else []
        for index, one in enumerate(unjudged, 1):
            # 05K round 11 (review r10 item 9): an ending stopped at a proved resume's attribution judgement. It is
            # asked again on every tick; the owner's exits are the two complete Run-pinned commands, each verbatim.
            add(identity, "Resume held: this attempt's ending is refused at its model attribution judgement, so nothing of its "
                "result is accepted; the manager asks again on every tick, or cancel this Run, then re-run the Job (step "
                + str(index) + " of " + str(len(unjudged)) + ": " + one["label"] + ")", one["command"], verbatim=True)
        if unproved and type(job.get("cancellation")) is not dict:
            # 05K round 10 (review r9 B2, owner decision A): a decided resume held because its preparing manager
            # is not proved ended. Nothing is taken over; the owner's exits are the two complete Run-pinned
            # commands the hold journalled, each its own verbatim action, in order.
            for index, one in enumerate(unproved, 1):
                add(identity, "Resume held: the manager process that was preparing this attempt is not proved ended, so it is "
                    "neither started nor ended; cancel this Run, then re-run the Job (step " + str(index) + " of "
                    + str(len(unproved)) + ": " + one["label"] + ")", one["command"], verbatim=True)
        elif (refused is not None and phase["live_attempt"] and frozen_kind_is(stage, "produce")
                and not stage.get("owner_start_pending") and type(job.get("cancellation")) is not dict):
            # Work 030: nothing ran, so the owner either answers (the same line
            # retries from its last frozen checkpoint) or cancels the Job.
            add(identity, refused + "; correct the cause, then answer to retry from the line's checkpoint, or cancel the Run",
                "run start-phase" + common + " --phase " + kind + " --request-id <stable-operation-id> --body <answer>"
                + "; " + cancel)
        if phase["state"] in TERMINAL_STATES:
            continue
        impossible = admission_impossible(stage, phase)
        if impossible and type(job.get("cancellation")) is not dict:
            # 05B (owner 2026-12-16): a ready phase no worker can ever take as
            # frozen is an owner decision naming its cause and exits, never QUEUED.
            fixes = impossible_commands(impossible, job)
            exits = shown_exits(impossible.get("exits"))
            # 06K review r2: SEPARATE exits, never one chained action: each command is its own verbatim action (in
            # order), and an exit with no command is said with why none is printed. R144: and the 05B fixes after them.
            for index, one in enumerate(exits, 1):
                step = impossible_reason(impossible) + " (exit " + str(index) + " of " + str(len(exits)) + ": " + one["text"] + ")"
                if one["command"]:
                    add(identity, step, one["command"], verbatim=True, fill=one.get("fill"))
                else:
                    add(identity, step, "no command is printed; the exit says why")
            if not impossible.get("alternatives") and (fixes or not exits):
                # 05B templates keep their placeholder spelling (a separate Job). 09L: a decision whose commands are
                # all exits (above, each its own action) adds no empty fix line.
                add(identity, impossible_reason(impossible), "; ".join(fixes))
            elif not fixes and not exits:
                # 02Y R3: no command can be printed (e.g. no installed instance names
                # this store); the DECISION and its cause stay, with the explanation only.
                add(identity, impossible_reason(impossible), "no command is printed; the reason says why")
            for index, fix in enumerate(fixes if impossible.get("alternatives") else (), 1):
                # Each alternative is its own action: never two pasteable acts on one line.
                add(identity, impossible_reason(impossible) + (f" (alternative {index} of {len(fixes)}; run exactly one)"
                                                               if len(fixes) > 1 else ""), fix, verbatim=True)
        hold = _owner_hold(stage)
        failed_provider = hold and _mapping(stage.get("runtime")).get("provider_failure")
        if failed_provider and phase["live_attempt"] and not _owner_decision(stage, job):
            # Work 033: a provider failure is no work; Start settles a stopped
            # runtime as non-work and retries, so it is the one command named.
            # A runtime not yet stopped offers nothing Start would refuse.
            if _mapping(stage.get("runtime")).get("execution_runtime") in ("quiescent", "destroyed"):
                add(identity, hold + "; " + _hold_action(stage, job), "run start-phase" + common + " --phase " + kind + " --request-id <stable-operation-id>")
        elif hold and phase["live_attempt"] and not _owner_decision(stage, job):
            add(identity, hold + "; " + _hold_action(stage, job), "run settle-attempt" + common + " --phase " + kind + " --attempt " + shlex.quote(str(stage.get("attempt_id"))) + " --request-id <stable-operation-id>"
                + (" --accept-unconfirmed-attribution" if _acceptable_hold(stage, job) else ""))
        elif phase["live_attempt"] and held_ending(stage):
            # 02K: A HELD ENDING NAMES ITS REASON AND THE OWNER'S ACTION.
            add(identity, held_ending(stage) + "; " + _held_ending_action(stage),
                "run settle-attempt" + common + " --phase " + kind + " --attempt " + shlex.quote(str(stage.get("attempt_id"))) + " --request-id <stable-operation-id>"
                + ("" if _held_code(stage).startswith("cleanup/") else "; run start-phase" + common + " --phase " + kind + " --request-id <stable-operation-id>"))
        closed = [gate for gate in _rows(stage.get("gates")) if gate.get("open") is False]
        manual = any(gate.get("state") == "manual-control" for gate in closed)
        unselected = (job.get("mode") == "MANUAL" and job.get("lifecycle") == "open"
                      and phase["state"] in HELD_STATES and not stage.get("selected_at"))
        # Do not propose Start for a dependent phase whose prerequisite is shut,
        # or for a Start already queued with the serving manager.
        if phase["state"] in (*HELD_STATES, "awaiting-answer", "answered") and not _mapping(job.get("budget")).get("expired") and (manual or unselected or stage.get("owner_start_required") is True) and not stage.get("owner_start_pending") and all(gate.get("state") == "manual-control" for gate in closed):
            add(identity, "Owner Start required", "run start-phase" + common + " --phase " + kind + " --request-id <stable-operation-id>")
    return review_replacement()


def correction_hold_exits(job):
    """08W: the held Run's published hold exits (`correction_hold.commands`) as (label, command), in order;
    [] for a Run with no correction hold, or whose cancellation was requested (the hold no longer waits for the owner)."""
    if type(_mapping(job).get("cancellation")) is dict:
        return []
    return [(_status_text(one.get("action")), one["command"])
            for one in _rows(_mapping(_mapping(job).get("correction_hold")).get("commands")) if type(one.get("command")) is str]


# 05S round 6: what a FAILED Run says when the analysis of its failure was given up.
ANALYSIS_FAILED = "failure reason unknown (analysis failed: %s)"


# 06A (H3): a cancelled Run whose cleanup needs attention; what each leftover holds and its commands.
CLEANUP_ATTENTION = "CANCELLED -- cleanup needs attention"


def cleanup_leftovers(job):
    """The cancelled Run's leftovers when its cleanup needs attention, else []."""
    cleanup = _mapping(_mapping(job.get("cancellation")).get("cleanup"))
    if cleanup.get("state") != "needs-attention":
        return []
    return [one for one in _rows(cleanup.get("leftovers")) if type(one) is dict]


def _leftover(one):
    what = ("" if one.get("phase") is None else _status_text(one.get("phase")) + " ") + "worker " + _status_text(one.get("attempt_id"))
    return what[0].upper() + what[1:] + " still holds " + ", ".join(_status_text(hold) for hold in (one.get("holds") if type(one.get("holds")) is list else []))


def cleanup_facts(job):
    """Per leftover: what it holds, then each supported command that clears it, verbatim (a command is its own fact)."""
    facts = []
    for one in cleanup_leftovers(job):
        facts.append("Cleanup needs attention: " + _leftover(one))
        facts.extend(exit_facts(shown_exits(one.get("exits"))))
    return facts


def _job_headline(job, phases, display=None, owed=None, recovery=(), exits=None, observed_at=None):
    completed = _mapping(job.get("owner_closure"))
    if completed.get("completed"):
        # 07H (owner rulings 2026-12-17/18): the owner's completion is the Run's final disposition, with their message.
        return COMPLETED, ("Completed by the owner " + _status_text(_mapping(completed.get("recorded_by")).get("participant")) + " at "
                           + _status_text(completed.get("recorded_at")) + "; message: " + json.dumps(completed.get("comment"), ensure_ascii=True))
    if job.get("successful_done"):
        return "DONE", "owner marked successful"
    superseded = _mapping(job.get("superseded"))
    if superseded:
        # 03F2: the replaced Run's final disposition names its successor.
        return "SUPERSEDED", ("superseded by Run " + _status_text(superseded.get("superseded_by")) + "; replaced by "
                              + _status_text(_mapping(superseded.get("requested_by")).get("participant")) + "; superseded recorded by manager "
                              + _status_text(_mapping(superseded.get("recorded_by")).get("manager_incarnation")) + " at " + _status_text(superseded.get("recorded_at")))
    stages = _rows(job.get("stages"))
    states = [phase["state"] for phase in phases]
    manual_open = job.get("mode") == "MANUAL" and job.get("lifecycle") == "open"
    host = _mapping(job.get("host"))
    if host.get("closure"):
        return "CLOSED", ("Host Run closed by " + _status_text(host["closure"]["recorded_by"]) + " at "
                          + _status_text(host["closure"]["recorded_at"]) + "; comment: " + json.dumps(host["closure"]["comment"], ensure_ascii=True))
    if job.get("mode") == "MANUAL" and job.get("lifecycle") == "closed":
        finished = states.count("completed")
        failed = states.count("exceptional")
        unselected = sum(not stage.get("selected_at") and state in HELD_STATES for stage, state in zip(stages, states))
        summary = f"{finished} finished · {failed} failed · {unselected} never selected"
        unknown = len(states) - finished - failed - unselected
        return "CLOSED", summary + (f" · {unknown} unknown" if unknown else "")
    integrated = integration_receipt(job)
    if integrated is not None:
        # M386422: DONE comes only from the owner's recorded integration of
        # this Job's accepted candidate; the phase evidence and the verdict
        # stay readable beside it.
        return DONE, ("Integrated as " + _status_text(integrated["target"].get("revision", integrated["target"].get("commit"))) + " from accepted candidate "
                      + _status_text(integrated["candidate"]["head_object"]) + "; recorded by "
                      + _status_text(integrated["recorded_by"]["participant"]) + " at " + _status_text(integrated["recorded_at"]) + ".")
    declined = integration_declined(job)
    if declined is not None:
        # W386746 (owner ruling 2026-11-28): the owner's FINAL decision not to
        # integrate. It names the declined candidate and the owner's reason; the
        # accepted review, its verdict and the candidate's results stay in the
        # phase rows exactly as before.
        # The owner's words come before the long checkpoint name, so a one-line
        # surface cut to its width (the TUI) still shows the candidate and reason.
        return NOT_INTEGRATED, ("Owner declined to integrate accepted candidate "
                                + _status_text(declined["candidate"]["head_object"]) + "; reason: "
                                + json.dumps(declined["reason"], ensure_ascii=True) + "; checkpoint "
                                + _status_text(declined["candidate"]["checkpoint_id"]) + "; recorded by "
                                + _status_text(declined["recorded_by"]["participant"]) + " at "
                                + _status_text(declined["recorded_at"]) + ".")
    # 03F: A REFUSED REPLACEMENT IS AN OWNER DECISION ON THE PREDECESSOR'S ROW:
    # its successor Run has no row of its own until it is admitted.
    replacement = _mapping(job.get("replacement"))
    if replacement.get("state") == "refused":
        return "REPLACEMENT REFUSED", ("Replacement Run " + _status_text(replacement.get("run_id")) + " was refused admission: "
                                       + _status_text(_mapping(replacement.get("refusal")).get("message")) + ". Next: "
                                       + _status_text(replacement.get("next_action")) + ".")
    # W386766 (owner ruling 2026-11-28): A RECORDED FAILURE KEEPS FAILED, with any cancellation shown on its
    # own line. A legacy removal records no ending at all, so once the Job's cancellation has completed it is
    # not a failure this view can claim: that Job reads CANCELLED below.
    cancelled = type(job.get("cancellation")) is dict and job["cancellation"].get("shutdown") == "complete"

    def failed(stage, phase):
        if _retired_cancelled_hold(stage, job):
            return False
        if phase["state"] != "exceptional":
            return False
        removal = settled_removal(stage)
        # W386766 review R1: A RETAINED ENDING IS A RECORDED FAILURE, whatever the cancellation target history
        # (`ceased` puts a stop word on the attempt, `ended-before-request` does not); it keeps FAILED.
        if removal is not None and removal["terminal"] is not None:
            return True
        if (_mapping(stage.get("integration_hold")).get("state") == "blocked"
                and _mapping(stage.get("integration_hold")).get("attempt_id") == stage.get("attempt_id") and stage.get("attempt_id")):
            # Canonical integration target holds use exceptional as a scheduling
            # fence, not a terminal failure. The read excludes earlier failures.
            return False
        if (phase["live_attempt"] or {}).get("stop"):
            return False
        if stage.get("attempt_id") and _mapping(_mapping(job.get("mail")).get("held")).get("attempt_id") == stage["attempt_id"]:
            # 092 M3: a launch held on a conversation too long for one phase input is the owner's DECISION (its
            # exits close the thread or finish the Job), not a failure: nothing ran.
            return False
        return not (cancelled and removal is not None and removal["terminal"] is None)
    if any(failed(stage, phase) for stage, phase in zip(stages, phases)):
        # The cancellation is shown separately, on the reason line every surface prints.
        if type(job.get("cancellation")) is dict:
            held = job["cancellation"]
            return "FAILED", ("Cancellation also recorded: " + _status_text(held.get("trigger")) + "; shutdown "
                              + _status_text(held.get("shutdown")) + ".")
        # 05U round 3 (U3): a failure stays FAILED, and says when what it is owed next (its recovery analysis)
        # is held by a paused account.
        # 05S round 6 (owner 2026-12-17): a failure whose analysis was GIVEN UP says that its reason is
        # unknown, and why the analysis failed. Its exits are the ones this failed Run already has.
        unknown = next((ANALYSIS_FAILED % _status_text(_mapping(record.get("item")).get("why")) for record in _rows(job.get("owner_decisions"))
                        if record.get("kind") == "recovery" and _mapping(record.get("item")).get("outcome") in ("analysis-failed", "analysis-cancelled")), "")
        # And a Run whose derived result's judgment was given up says that: the cause is the stage's own.
        unknown = unknown or next((_status_text(stage["judgment_failed"]) for stage in stages if type(stage.get("judgment_failed")) is str), "")
        # 08W (D55): a FAILED headline always carries its reason: failing that, each failed phase's own recorded one.
        recorded = "; ".join(phase["stage_id"] + ": " + phase["reason"] for stage, phase in zip(stages, phases) if failed(stage, phase) and phase["reason"])
        return "FAILED", (unknown or next(("WAITING: " + wait_reason(stage) for stage in stages if attempt_wait(stage) and wait_reason(stage)), "")
                          or recorded or "failure recorded; no cause is published")
    if "correcting" in states:
        # 08V: a recorded correction ending is Baton's own transition to the next round, not a hold.
        return "WAITING", correction_pending(job)
    dependencies = job.get("work_dependencies")
    if dependencies and not dependencies["open"] and not job.get("cancellation"):
        observation = dependencies.get("observation") or {}
        return "BLOCKED", dependencies["state"] + "; observed " + str(observation.get("observed_at", "unknown"))
    actions = decision_actions(job, phases) if owed is None else owed
    held_phases = {action["phase"] for action in actions}
    moving = any(phase["execution_position"] in ("in progress", "admitted") and phase["stage_id"] not in held_phases for phase in phases)
    # 07F: a recovery decision of this Run (`row_decisions`, or a pending or held `kind=recovery` owner
    # decision) is DECISION whatever its other phases do. A
    # phase's own pending action while ANOTHER phase is admitted or running keeps the Run moving
    # (M386388); that action stays in the Run's detail.
    owed = list(recovery) + [action for action in actions if action.get("decisive") or not moving]
    if owed and not job.get("owner_closure"):
        return "DECISION", "; ".join(action["phase"] + ": " + action["reason"] for action in owed)
    questions = _rows(job.get("owner_questions"))
    if questions and not moving and not job.get("cancellation") and all(one.get("state") != "open" for one in questions):
        return "ANSWER RECORDED", "; ".join(_status_text(one.get("phase")) + ": " + _status_text(one.get("question")) for one in questions) + "; awaiting delivery"
    if type(job.get("cancellation")) is dict:
        # W386732: A CANCELLATION IS CANCELLED ONLY ONCE ITS SHUTDOWN IS COMPLETE. The published report's own
        # `shutdown` decides: `complete` means every target settled (M386700 after settlement: implementation
        # ended-before-request, review retired-before-admission). Anything else -- pending cleanup, unresolved,
        # within-bound, absent or unreadable -- is still a request. A failure or owner decision answered above
        # keeps priority while shutdown is pending. Completed shutdown owes no
        # owner action; recorded failures above keep their precedence.
        # 06A (H2/H3): `complete` is the final check over current facts (nothing left: no container,
        # custody, token, lease, entry or capacity). Once the manager has run the cleanup and something
        # is left, it needs attention, and each leftover's commands are printed where detail opens.
        if job["cancellation"].get("shutdown") == "complete":
            return "CANCELLED", "Cancellation shutdown complete: every target has settled and nothing further is admitted."
        left = cleanup_leftovers(job)
        if left:
            return CLEANUP_ATTENTION, "; ".join(_leftover(one) for one in left) + "; run the commands shown for each."
        return "CANCELLATION REQUESTED", ""
    # 05U round 3 (U3): AN ATTEMPT HELD BY A PAUSED ACCOUNT IS WAITING, whatever its phase's own word is (a
    # judgment or an integration preparation inside an admitted phase): nothing of it runs until the resume.
    # Another phase that is genuinely in progress keeps IN PROGRESS; the wait is still named on its own phase.
    held_waits = [stage for stage in stages if attempt_wait(stage) and wait_reason(stage)]
    if held_waits and not any(phase["execution_position"] == "in progress" and not attempt_wait(stage) for stage, phase in zip(stages, phases)):
        return "WAITING", wait_reason(held_waits[0])
    if moving:
        # Job 086 (D44): a running phase whose ending is refused says why, first cause first.
        caused = next((reason for reason in map(first_cause_reason, stages) if reason), "")
        return ("IN PROGRESS", caused) if any(phase["execution_position"] == "in progress" for phase in phases) else ("ADMITTED", caused)
    if host.get("managed") and not job.get("owner_closure") and job.get("lifecycle") != "closed":
        # SCH-2h: host-managed removes ONLY "Owner Start required". HOST is the
        # headline only once no failure, other owner decision or cancellation
        # remains and nothing is running; those keep priority above and stay counted.
        return HOST, host_label(host)[0]
    approval = job.get('design_approval')
    if isinstance(approval, dict) and approval.get('launched') is None:
        receipt = approval.get('receipt')
        if receipt is None or receipt['epoch'] != approval['epoch']:
            return approval_headline(approval), "Approval epoch " + str(approval['epoch']) + "; reviewed revision " + str((receipt or approval).get('design', {}).get('head', (receipt or approval).get('design', {}).get('head_object', 'unknown')))
        # 05U round 2: an approved design whose code phase waits on a named cause says so, not just "pending".
        named = [reason for stage, phase in zip(stages, phases) if waits_now(stage, phase["state"]) for reason in [wait_reason(stage)] if reason]
        if named:
            return "WAITING", named[0]
        return "Approved", "Pending the approved continuation at epoch " + str(approval['epoch'])
    if manual_open and _mapping(job.get("budget")).get("expired") is True:
        return "BUDGET EXHAUSTED", "The Run wall budget has expired; further phase starts are refused."
    if any(phase["execution_position"] == "in progress" for phase in phases):
        return "IN PROGRESS", ""
    if any(phase["execution_position"] == "admitted" for phase in phases):
        return "ADMITTED", ""
    # W386395: NOTHING IS RUNNING OR ABOUT TO, and a review froze without a
    # usable report. Failure, an owner decision, cancellation, an expired
    # budget and genuine activity elsewhere have all been answered above.
    # The hold is the frozen review's, not its runtime's: when that attempt
    # later stops, its row says `stopped` and the Job stays BLOCKED.
    # W306793 (00E): an observed agent exit under a stale running word is not
    # progress. 0AN (owner 2026-12-24): with no recorded refusal it is HANDOFF
    # while Baton records the phase's end, however long; a recorded refusal is
    # BLOCKED naming it.
    held_reasons, handoffs = [], []
    for word, sentence, _exited in admitted_holds(job, phases, exits, observed_at):
        shown = held_reasons if word == "BLOCKED" else handoffs
        if sentence not in shown:
            shown.append(sentence)
    if held_reasons:
        return "BLOCKED", "; ".join(held_reasons)
    if handoffs:
        return HANDOFF, "; ".join(handoffs)
    # W306793 (00E review R4): a stale running word whose current attempt has
    # no positive running evidence is not progress -- genuine activity
    # elsewhere was answered above. No exit is observed and nothing recorded
    # says what happens next, so the Job is honestly UNKNOWN, named by phase.
    waits = [stage for stage, phase in zip(stages, phases) if waits_now(stage, phase["state"])]
    if waits:
        # 05U: a named cause (a paused account) is said; busy capacity keeps its wording.
        return "WAITING", next((reason for reason in map(wait_reason, waits) if reason), "Waiting for worker capacity")
    if manual_open and not host.get("run") and all(state in ("completed", "blocked", "queued") for state in states):
        if blocked := _externally_blocked(stages):
            return "BLOCKED", blocked
        if not any(stage.get("selected_at") and state != "completed" for stage, state in zip(stages, states)):
            reason = ""
            if states and all(state == "completed" for state in states):
                reason = "The planned phase finished." if len(states) == 1 else f"All {len(states)} planned phases finished."
            return "AWAITING ASSIGNMENT", reason
    # 07F: a queued phase on a committed capacity reservation is admitted (the pooled reservation commits
    # before its offer receipt); a released or recovery-required allocation is not.
    reserved = [phase["stage_id"] for phase in phases if phase["state"] == "queued" and phase["admission"] == "admitted"
                and _mapping(phase.get("live_allocation")).get("allocation_state") == "reserved"]
    if reserved:
        return "ADMITTED", "; ".join(one + ": capacity reserved; offer not yet recorded" for one in reserved)
    if any(state == "queued" and (not manual_open or stage.get("selected_at")) for stage, state in zip(stages, states)):
        # 08V: a queued successor of a correction ending says the correction is pending admission.
        corrected = any(one["ended_state"] in CORRECTION_ENDINGS for stage, state in zip(stages, states) if state == "queued"
                        for one in _ended_episodes(stage)[-1:])
        return "QUEUED", correction_pending(job) if corrected else ""
    # 07F: UNKNOWN comes last and always says why, by phase.
    unconfirmed = []
    for phase in phases:
        if (phase["admission"] == "admitted"
                and phase["execution_position"].startswith("not confirmed running")):
            sentence = phase["stage_id"] + ": " + phase["reason"]
        elif phase["state"] == UNKNOWN and phase["reason"]:
            sentence = phase["stage_id"] + ": " + phase["reason"]
        elif (str(phase["execution_position"]).startswith("unknown (reported state:")
              and _POSITIONS.get(phase["state"]) in ("admitted", "in progress")):
            sentence = phase["stage_id"] + ": reported " + _status_text(phase["state"]) + "; admission evidence missing"
        else:
            continue
        if sentence not in unconfirmed:
            unconfirmed.append(sentence)
    if unconfirmed:
        return "UNKNOWN", "; ".join(unconfirmed)
    if states and all(state == "completed" for state in states):
        # W385263 (owner 2026-11-26): ALL PHASES COMPLETE, with the review
        # verdict beside it only when one durable verdict is bound to this
        # Job's own review attempt and candidate checkpoint. It is still not a
        # final Job outcome and closes nothing: closure is an explicit act, and
        # MANUAL Jobs were answered above by their own owner-close rules.
        verdict = review_verdict(job)
        if verdict is not None and verdict["disposition"] == "accepted" and verdict.get("importable") is True:
            # M386422: the exact current, retained and importable candidate
            # has its matching accepted verdict, and every higher-priority
            # hold was answered above.
            # 07A: the command that writes the candidate's exact bytes is named here.
            return READY_FOR_INTEGRATION, ("Accepted candidate " + _status_text(verdict.get("head_object")) + " on "
                                           + _status_text(verdict["checkpoint_id"]) + "; write its diff with `"
                                           + candidate_command(display) + "`; record the target commit once it is integrated.")
        if verdict is not None and verdict.get("retained_evidence_fault"):
            # 00G: this Job's retained response evidence is damaged; the
            # candidate is not importable until it is restored or replaced.
            return (ALL_PHASES_COMPLETE + " · REVIEW " + verdict["disposition"].upper().replace("-", " "),
                    "Retained evidence fault on candidate " + _status_text(verdict["checkpoint_id"]) + ": " + _status_text(verdict["retained_evidence_fault"]))
        if verdict is not None:
            return (ALL_PHASES_COMPLETE + " · REVIEW " + verdict["disposition"].upper().replace("-", " "),
                    "Review verdict recorded for this Run's review attempt on its candidate " + _status_text(verdict["checkpoint_id"]) + "; Run closure has not been recorded.")
        return ALL_PHASES_COMPLETE, "No review verdict is recorded for this Run's review attempt and candidate checkpoint; Run closure has not been recorded."
    if "changes-requested" in states:
        # 08V: an automatic correction is Baton's own transition (WAITING); an owner-paced Run's next phase is the owner's start.
        return ("CHANGES REQUESTED", "awaiting the owner's next phase start") if manual_open else ("WAITING", correction_pending(job))
    if "awaiting-answer" in states:
        return "WAITING FOR AN ANSWER", ""
    if "answered" in states:
        return "ANSWERED — HELD", ""
    if blocked := _externally_blocked(stages):
        return "BLOCKED", blocked
    return "UNKNOWN", "no rule places its phase states (" + (", ".join(sorted({_status_text(state) for state in states})) or "none recorded") + ")"


ALL_PHASES_COMPLETE = "ALL PHASES COMPLETE"
COMPLETED = "COMPLETED"
READY_FOR_INTEGRATION = INTEGRATE  # owner 2026-12-24 (0AM): the status word; its detail is unchanged


def job_display(document, job):
    """The Job's display ID (else its full ID) for a Run row, from the snapshot's Jobs; None when unknown."""
    work = next((stage.get("work_id") for stage in _rows(_mapping(job).get("stages")) if type(stage.get("work_id")) is str), None)
    held = next((one for one in _rows(_mapping(document).get("works")) if one.get("work_id") == work), None) if work else None
    return (held or {}).get("display_id") or work


def candidate_command(display):
    """07A: the read-only owner command that writes an INTEGRATE candidate's exact diff."""
    return "baton-v12-stack job candidate " + (_status_text(display) if display else "J") + " --diff <file>"
DONE = "DONE"


def integration_receipt(job):
    """M386422: the owner's integration receipt for this ordinary Job, or None."""
    job = _mapping(job)
    if job.get("mode") == "MANUAL":
        return None
    receipt = job.get("integration")
    if type(receipt) is not dict or receipt.get("job_id") != job.get("job_id"):
        return None
    target, candidate, actor = (_mapping(receipt.get(name)) for name in ("target", "candidate", "recorded_by"))
    if not all(type(value) is str and value for value in (target.get("revision", target.get("commit")), candidate.get("head_object"),
                                                         actor.get("participant"), receipt.get("recorded_at"))):
        return None
    return receipt
NOT_INTEGRATED = "NOT INTEGRATED"
HOST = "HOST"  # SCH-2h: a MANUAL Run progressed by host phases


def integration_declined(job):
    """W386746: the owner's final decision not to integrate this Job's accepted candidate, or None."""
    job = _mapping(job)
    if job.get("mode") == "MANUAL":
        return None
    receipt = job.get("integration_declined")
    if type(receipt) is not dict or receipt.get("job_id") != job.get("job_id"):
        return None
    candidate, actor = (_mapping(receipt.get(name)) for name in ("candidate", "recorded_by"))
    if not all(type(value) is str and value for value in (candidate.get("head_object"), candidate.get("checkpoint_id"),
                                                         receipt.get("reason"), actor.get("participant"),
                                                         receipt.get("recorded_at"))):
        return None
    return receipt


_VERDICT_DISPOSITIONS = ("accepted", "changes-requested", "rejected")


def review_verdict(job):
    """W385263: the one published verdict bound to this Job's review attempt.

    The product decides the match (`review_verdicts.matching`: the attempt's
    own attachment, a verdict proved against its act, on the line's current
    checkpoint) and publishes it on the review stage as `review_verdict`.
    This reader accepts it only on the Job's ONE review stage, only when it
    names that stage's current attempt, and only with a known disposition.
    Anything else -- no review stage, two, an absent or null member, another
    attempt, a damaged shape -- is no verdict, so it can never read as
    REVIEW ACCEPTED. 084B2c (review r1 3): that stage is the one the Job publishes as its delivery review
    (`delivery_review`, by its frozen records), whatever its key; a document without one names `review`.
    """
    key = _mapping(job).get("delivery_review", "review")
    reviews = [stage for stage in _rows(_mapping(job).get("stages")) if stage.get("kind") == key]
    if len(reviews) != 1:
        return None
    stage = reviews[0]
    verdict = stage.get("review_verdict")
    if type(verdict) is not dict or verdict.get("disposition") not in _VERDICT_DISPOSITIONS:
        return None
    attempt = stage.get("attempt_id")
    if type(attempt) is not str or not attempt or verdict.get("attempt_id") != attempt:
        return None
    checkpoint = verdict.get("checkpoint_id")
    if type(checkpoint) is not str or not checkpoint:
        return None
    return verdict


def _externally_blocked(stages):
    """Follow closed gates backwards from external blockers to their dependents.
    08V: the BLOCKED reason, "waiting on <gate> (<state>)" for each external gate, or "" when not blocked."""
    owned = {stage["stage_id"] for stage in stages if isinstance(stage.get("stage_id"), str) and stage["stage_id"]}
    if len(owned) != len(stages):
        return ""
    dependents = {}
    pending = []
    unfinished = set()
    external = []
    for stage in stages:
        if stage.get("state") == "completed":
            continue
        if stage.get("state") != "blocked":
            return ""
        identity = stage["stage_id"]
        unfinished.add(identity)
        for gate in _rows(stage.get("gates")):
            dependency = gate.get("stage_id")
            if gate.get("open") is False and isinstance(dependency, str) and dependency:
                if dependency in owned:
                    dependents.setdefault(dependency, []).append(identity)
                else:
                    pending.append(identity)
                    if _gate_text(gate) not in external:
                        external.append(_gate_text(gate))
    reached = set()
    while pending:
        identity = pending.pop()
        if identity not in reached:
            reached.add(identity)
            pending.extend(dependents.get(identity, ()))
    return "waiting on " + ", ".join(external) if unfinished and reached == unfinished else ""


def _job_outcome(job):
    return job_view({}, job)["headline"]


def _elapsed(started, ended, observed_at):
    """Elapsed time FROM KNOWN SOURCE TIMES ONLY.

    The wall clock is not a source time. A stage whose start nobody recorded
    has an unknown elapsed, and saying `unknown` is the correct answer -- the
    alternative is measuring how long THIS PROGRAM has been looking and
    printing it as how long the JOB has been running.
    """
    finish = ended or observed_at
    if not started or not finish:
        return None
    try:
        seconds = _instant(finish) - _instant(started)
        return seconds if math.isfinite(seconds) and seconds >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def _instant(value):
    """One recorded instant, parsed strictly."""
    if type(value) is not str:
        raise ValueError("not an instant")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    instant = datetime.datetime.fromisoformat(text)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=datetime.timezone.utc)
    return instant.timestamp()


def _duration(seconds):
    if seconds is None:
        return UNKNOWN
    seconds = int(seconds)
    if seconds < 60:
        return str(seconds) + "s"
    if seconds < 3600:
        return str(seconds // 60) + "m" + str(seconds % 60).zfill(2) + "s"
    return str(seconds // 3600) + "h" + str((seconds % 3600) // 60).zfill(2) + "m"


# HOW A BYTE COUNT IS SPELLED. Whole units only: an operator reading this is
# asking "is it moving", and a third decimal place answers a question nobody
# asked while making two figures harder to compare at a glance.
_ACTIVITY_UNITS = (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10))


# THE DOMAIN AN ACTIVITY COUNT MAY BE IN, and it is the producer's own.
#
# REVIEW 2026-09-15T14-42-20Z [R2]: this had no ceiling, and a status document
# carrying `bytes_observed: 10**400` -- valid JSON, far inside the 4 MiB input
# bound -- reached a float division and raised `OverflowError`. That escaped
# `refresh`'s last-good-snapshot handler and `main`, which catches only
# `ViewerRefusal`, so the ordinary command could die on a document the previous
# constant-`unknown` rendering displayed without complaint.
#
# THE BOUND IS CHECKED BEFORE ANY CONVERSION, because the conversion is what
# fails. A count outside it is `unknown` -- this view refuses to render a number
# it cannot hold, exactly as it refuses every other value it cannot account for.
# The trusted producer's own parser already excludes such a value, so this is
# about malformed CONSUMER input rather than an emission anybody has seen.
MAX_ACTIVITY_BYTES = 2 ** 53 - 1

# How much of a recorded instant may reach a line. The document is the
# manager's, but a malformed one must not decide this program's line width.
MAX_INSTANT_TEXT = 32


def _bytes_seen(count):
    for unit, size in _ACTIVITY_UNITS:
        if count >= size:
            return "{:.2f} {}".format(count / size, unit)
    return str(count) + " B"


def _activity(stage, state, observed_at):
    """W61599's count, rendered with the ONE distinction that matters.

    THE INSTANT IS THE MANAGER'S RECEIPT TIME, NOT THE PROVIDER'S. Owner ruling
    M174788 is explicit that an update admitted while the operation was live may
    ARRIVE AFTER COMPLETION, so the instant says when this manager recorded an
    observation and never that the provider is still working.

    SO A RELATIVE AGE IS ONLY HONEST WHILE THE STAGE IS LIVE. "4s ago" beside
    `completed` invites an operator to read a finished attempt as a running one,
    and it gets WORSE with time: the apparent freshness improves as the clock
    moves while nothing is running. A terminal stage therefore shows the
    absolute instant and the word `last`, which cannot be misread as now.

    Known zero is an observed empty count, not an absent observation.
    The activity must name the stage current attempt; foreign bytes are unknown.

    NOTHING BRANCHES ON THIS. It is a diagnostic under approver ruling M61707:
    a count is not proof of useful work, a quiet model call leaves it unchanged,
    and no refresh, refusal, ordering or selection in this program reads it.
    """
    runtime = stage.get("runtime") if type(stage.get("runtime")) is dict else {}
    held = runtime.get("activity") if type(runtime.get("activity")) is dict \
        else {}
    if type(stage.get("attempt_id")) is not str or not stage["attempt_id"] or held.get("attempt_id") != stage["attempt_id"]:
        return UNKNOWN, None
    count = held.get("bytes_observed")
    if type(count) is not int or type(count) is bool \
            or not 0 <= count <= MAX_ACTIVITY_BYTES:
        return UNKNOWN, None
    seen = _bytes_seen(count)
    instant = held.get("observed_at")
    if state in TERMINAL_STATES:
        # HISTORICAL, AND SAID SO. No age, because there is nothing for an age
        # to be measured against that an operator should read as liveness.
        return seen, "last at " + (instant[:MAX_INSTANT_TEXT]
                                   if type(instant) is str else UNKNOWN)
    age = _elapsed(instant, None, observed_at)
    return seen, ("observed " + _duration(age) + " ago" if age is not None
                  else "observed at " + UNKNOWN)


def _live_episode(stage):
    """The CURRENT episode, or None. A stage between an ending and its
    replacement genuinely has none, and naming the ended one would report a
    finished attempt as the live one."""
    live = stage.get("episode")
    if live is None:
        return None
    for one in _rows(stage.get("episodes")):
        if one.get("episode") == live:
            return one
    return None


def job_age(job, observed_at):
    control = job.get("control") if type(job.get("control")) is dict else {}
    held = control.get("job") if type(control.get("job")) is dict else {}
    origin = job.get("created_at") or held.get("origin")
    return _duration(_elapsed(origin, None, observed_at))


# W385431: HOW A DURATION IS LABELLED, and the single distinction the label
# carries.
#
# THE DEFECT, measured on every shared surface: a provider invocation that had
# RECORDED ITS OWN END still printed `running 15s`. The worker runs its own
# verification command AFTER the provider process exits, so that figure is
# frozen while the stage is genuinely still open -- and the word beside it said
# two untrue things at once: that a provider turn was in progress, and that the
# number was current. It got worse with time, exactly as a relative activity
# age beside a terminal stage does.
#
# SO THE LABEL FOLLOWS THE INVOCATION AND NOTHING ELSE. `running` is said only
# while no ending is recorded; a recorded ending reads `provider ran`, past
# tense, naming the PROVIDER rather than the stage. Neither phrase says the
# stage or the Job ended, completed, succeeded or was accepted -- those are
# other owners' facts, and the state, timeout, reason and activity axes beside
# this one report them.
_INVOCATION_LABELS = {"active": "running ", "ended": "provider ran "}


def stage_timing(stage, job, observed_at):
    """Interpret only attributed process facts and original admitted deadlines.

    `running`/`running_seconds` are the MEASURE and `duration` is what a
    surface prints: an active invocation is `running 30s` and a recorded ended
    one is `provider ran 15s`, which is the same measure with an honest label.
    `duration_note` is the one sentence an ended invocation under a stage that
    has NOT ended owes an operator, and `None` everywhere else.
    """
    state = stage.get("state")
    # Preserve the existing control-limit selection. This predicate is not
    # evidence of non-admission or of execution never having started.
    held_without_timing = (state in HELD_STATES and not stage.get("runtime") and not stage.get("exchange")
                           and not stage.get("receipts")
                           and not any(one.get("ended_at") for one in _rows(stage.get("episodes")))
                           and (not stage.get("attempt_id") or state == "blocked"))
    result = {"running": UNKNOWN, "running_seconds": None,
              "started_at": None, "ended_at": None, "scope": "provider-process",
              "job_age": job_age(job or {}, observed_at), "deadlines": [],
              "limiting": [], "remaining_seconds": None, "complete": False,
              "timeout": "timeout unknown", "observed_at": observed_at,
              # No invocation is attributed until one is, and an unattributed,
              # malformed, foreign-attempt or future invocation keeps the
              # qualification it already had rather than gaining a label that
              # would read as a measurement.
              "invocation": None, "invocation_valid": False, "duration_note": None,
              "duration": "duration unknown"}
    try:
        clock = _instant(observed_at)
    except (ValueError, TypeError, OverflowError):
        return result
    exchange = stage.get("exchange") if type(stage.get("exchange")) is dict else {}
    invocation = exchange.get("invocation")
    command = exchange.get("command") if type(exchange.get("command")) is dict else {}
    provider = None
    if type(invocation) is dict and type(stage.get("attempt_id")) is str and stage.get("attempt_id") and invocation.get("attempt_id") == stage["attempt_id"] and invocation.get("scope") == "provider-process" and invocation.get("operation") == "work" and type(invocation.get("command_digest")) is str and invocation.get("command_digest") and invocation.get("command_digest") == command.get("command_digest") and type(invocation.get("sequence_id")) is str and invocation.get("sequence_id") and invocation.get("sequence_id") == command.get("sequence_id"):
        try:
            start = _instant(invocation.get("started_at"))
            deadline = _instant(invocation.get("deadline_at"))
            end = None if invocation.get("ended_at") is None else _instant(invocation["ended_at"])
            if start > clock or deadline < start or (end is not None and not start <= end <= clock):
                raise ValueError("invalid invocation chronology")
            result.update(invocation_valid=True, started_at=invocation["started_at"])
            if end is not None or state not in TERMINAL_STATES:
                seconds = (clock if end is None else end) - start
                recorded = "active" if end is None else "ended"
                result.update(running=_duration(seconds), running_seconds=seconds,
                              started_at=invocation["started_at"], ended_at=invocation.get("ended_at"),
                              invocation=recorded,
                              duration=_INVOCATION_LABELS[recorded] + _duration(seconds))
                if recorded == "ended" and state not in TERMINAL_STATES:
                    # THE ONE CASE AN OPERATOR CANNOT READ OFF THE OTHER
                    # COLUMNS: the process ended and the stage did not, so the
                    # figure is frozen and the stage is still open. Said in
                    # words, because a non-terminal state beside a past-tense
                    # label is exactly the pair that invites "so which is it".
                    blocker = outstanding_refusals(stage)
                    result["duration_note"] = ("provider invocation ended after "
                                               + _duration(seconds) + "; "
                                               + ("; ".join(blocker) if blocker
                                                  else "this stage has not ended"))
            # Once this process ended, its deadline no longer limits the stage.
            provider = {"origin": invocation["started_at"], "deadline_at": invocation["deadline_at"]} if end is None else {}
        except (ValueError, TypeError, OverflowError):
            pass
    if state in TERMINAL_STATES:
        result["timeout"] = "timeout not applicable (stage ended)"
        return result
    control = (job or {}).get("control")
    trusted = False
    if type(control) is dict and control.get("timing") == "trusted":
        try:
            age = clock - _instant(control.get("observed_at"))
            trusted = 0 <= age < STALE_SECONDS
        except (ValueError, TypeError, OverflowError):
            pass
    control = control if trusted else {}
    stages = control.get("stages") if type(control.get("stages")) is list else []
    stage_control = next((one for one in stages if type(one) is dict and one.get("stage_id") == stage.get("stage_id")), {})
    missing = []
    limits = [("Run", control.get("job"))]
    if not held_without_timing:
        limits.append(("stage", stage_control))
        if provider != {} and invocation is not None:
            limits.append(("provider", provider))
    for name, held in limits:
        try:
            origin = _instant(held.get("origin"))
            deadline = _instant(held.get("deadline_at"))
            if origin > clock or deadline < origin:
                raise ValueError("invalid deadline chronology")
        except (AttributeError, ValueError, TypeError, OverflowError):
            missing.append(name)
            continue
        result["deadlines"].append({"cause": name, "deadline_at": held["deadline_at"],
                                    "remaining_seconds": max(0.0, deadline - clock),
                                    "reached": deadline <= clock})
    if result["deadlines"]:
        first = min(_instant(one["deadline_at"]) for one in result["deadlines"])
        names = [one["cause"] for one in result["deadlines"] if _instant(one["deadline_at"]) == first]
        remaining = max(0.0, first - clock)
        result.update(limiting=names, remaining_seconds=remaining, complete=not missing)
        label = "/".join(names)
        result["timeout"] = (label + " deadline reached; cessation unconfirmed" if first <= clock
                             else label + " timeout in " + _duration(remaining))
        if missing:
            result["timeout"] += "; " + "/".join(missing) + " timing unknown (earliest known only)"
    return result


def _display_stage(stage):
    """04Q: a scheduling fence is not itself a Run failure between episodes.

    Pre-04Q, every exceptional stage read FAILED; it still does whenever the
    stage carries failure evidence the existing reason code recognises (a
    recorded result reason, removal, preparation refusal, exchange fault,
    worker-declared ending or role-adapter failure) or a refused act or failed
    ending. Only without such evidence: the latest, well-formed ending
    superseded-by-correction reads as a correction pending admission (WAITING, 08V), and a partial or unknown
    ending reads UNKNOWN. An older correction never hides a successor's
    failure. The published scheduling document is kept intact.

    08W (D55): the same rule holds for a CURRENT attempt. Its stage reads
    exceptional while the manager's observations disagree -- at an
    implementation -> review handoff the agent's exit is already observed and
    the exchange's answer not yet read -- and nothing records a failure: with
    the exit observed (or the runtime uncertain), no faulted or lost exchange, no temp-space failure and no other failure evidence it
    reads UNKNOWN, saying its ending is not recorded yet, never FAILED.
    """
    stage = _mapping(stage)
    live = type(stage.get("attempt_id")) is str and bool(stage["attempt_id"])
    if stage.get("state") != "exceptional" or (not live and (stage.get("attempt_id") is not None or stage.get("episode") is not None)):
        return stage
    if live and (_mapping(stage.get("integration_hold")).get("state") == "blocked"
                 or not (observed_agent_exit(stage) or _mapping(stage.get("runtime")).get("execution_runtime") == "uncertain")
                 or _mapping(stage.get("exchange")).get("state") in ("faulted", "lost", "unreadable")):
        # Only an unrecorded ending is not a failure: the agent's exit observed (the handoff window) or its runtime
        # uncertain, its exchange neither faulted nor lost; every recorded cause (`_recorded_cause`) is failure
        # evidence below. An integration target hold is a fence with its own owner decision.
        return stage
    history = stage.get("episodes")
    latest = history[-1] if type(history) is list and history else None
    valid = (type(latest) is dict and type(latest.get("episode")) is int and latest["episode"] > 0
             and type(latest.get("attempt_id")) is str and bool(latest["attempt_id"]))
    ending = latest.get("ended_state") if valid else None
    if (_failure_evidence(stage)
            or any(one.get("state") == "refused" for one in _rows(stage.get("receipts")))
            or ending in ("claim-refused", "declined", "expired", "settlement-expired")):
        return stage
    if ending in CORRECTION_ENDINGS:
        return dict(stage, state="correcting")
    return dict(stage, state=UNKNOWN, ending_unrecorded=live)


_NO_FAILURE_CAUSE = "failed: stage ended exceptionally; cause unknown"


def _failure_evidence(stage):
    """True when the pre-04Q exceptional reading stands: its reason names a
    recorded cause, the exchange recorded a faulted ending, or the stage
    publishes no episode history or an empty one: no episode ever ran, so no
    correction can be underway and its exceptional state is the only fact
    (the pre-04Q FAILED rule)."""
    exchange = stage.get("exchange")
    terminal = exchange.get("terminal") if type(exchange) is dict else None
    return ("episodes" not in stage or stage.get("episodes") == []
            or (type(terminal) is dict and terminal.get("ending") == "faulted")
            or _ordinary_reason(stage, "exceptional") != _NO_FAILURE_CAUSE)


def phase_name(stage, job, kind=None):
    """The phase's `{name, origin}` (verify-001): the template's own display name, else the name the stage
    identity declares, else the role (`kind`, the row's own kind word when given)."""
    phase = stage.get("phase") if type(stage.get("phase")) is dict else None
    if phase and phase.get("name") and phase.get("origin") == "template":
        return {"name": _status_text(phase.get("name")), "origin": "template"}
    named = _declared_phase_name(stage, job)
    if named is not None:
        return {"name": named, "origin": "stage"}
    return {"name": _status_text(stage.get("kind")) if kind is None else kind, "origin": "role"}


def _declared_phase_name(stage, job):
    """A stage's own declared phase name, or None when it has none.

    W386361's rule, moved from the TUI so every surface words one label: a
    MANUAL phase is named by its stage identity's suffix (a foreign or
    unprefixed identity is shown whole), and a suffix that merely respells the
    role -- or an unusable identity -- names nothing.
    """
    kind = stage.get("kind")
    name = stage.get("stage_id")
    if not isinstance(name, str):
        return None
    job_id = (job or {}).get("job_id")
    if isinstance(job_id, str) and name.startswith(job_id + "/"):
        name = name[len(job_id) + 1:]
    if name and name != "unknown" and name != kind:
        return name
    return None


def _stage_line(stage, observed_at, job=None, *, fault_sentence=None, canonical=False):
    stage = _display_stage(stage)
    interpreted = _attempts(stage, job, canonical=canonical)
    # W102482 (00A): every admitted attempt carries its own recorded causes.
    # The A1 contract stands: a reserved identity without admission evidence
    # is not an attempt and stays off the attempt surfaces. An ended
    # (non-live) attempt always answers, including with the explicit absence.
    # The live attempt answers only on a failed stage: W385424 pins that a
    # declaration explains nothing on a successful or unrelated stage, and a
    # cause is an explanation of a failure, not a progress report.
    for one in interpreted["attempts"]:
        if one["admission"] != "admitted":
            continue
        superseded = None if one["live"] else superseded_line(job, one)
        if superseded is not None:
            # Job 055: a superseded attempt did not fail; it reads why it
            # ended, never the failure-cause shape.
            one["superseded"], one["causes"] = True, [superseded]
        elif not one["live"] or stage.get("state") == "exceptional":
            one["causes"] = attempt_cause_lines(stage, one["attempt_id"], fault_sentence)
    state = stage.get("state")
    state = state if state in _STATUS_STAGE_STATES else UNKNOWN
    timing_stage = stage
    if interpreted["admission"] != "admitted":
        timing_stage = dict(stage, exchange=dict(_mapping(stage.get("exchange")), invocation=None))
    timing = stage_timing(timing_stage, job, observed_at)
    held = {
        "timing": timing,
        # THE MEASURE AND THE LABELLED LINE ARE TWO KEYS. `running` is the
        # bare figure for a caller that compares durations; `duration` is what
        # every shared surface PRINTS, and it is the only one of the two that
        # says whether the invocation is still in a turn. See
        # `_INVOCATION_LABELS`.
        "running": timing["running"],
        "duration": timing["duration"],
        "duration_note": timing["duration_note"],
        "invocation": timing["invocation"],
        "timeout": timing["timeout"],
        "stage_id": _status_text(stage.get("stage_id")),
        "kind": _status_text(stage.get("kind")),
        "state": state,
        # THE EXACT IDENTITIES WHEN THEY ARE KNOWN, and `unknown` when they are
        # not. An operator chasing a stuck Job needs the attempt id to give to
        # anybody else, and a blank space is not an answer.
        "work_id": stage.get("work_id") or UNKNOWN,
        "attempt_id": stage.get("attempt_id") or UNKNOWN,
        "offer_id": stage.get("offer_id") or UNKNOWN,
        "episode": stage.get("episode") if stage.get("episode") is not None
                   else UNKNOWN,
        "elapsed": timing["running"],
        "started_at": timing["started_at"] or UNKNOWN,
        # ACTIVITY COMES FROM THE SNAPSHOT AND FROM NOWHERE ELSE. W61599's
        # producer puts it on the attempt, `delegation` observes it and
        # `projection` publishes it at `runtime.activity`; this reads that and
        # never infers liveness from an empty stream or from the fact that
        # polling returned. See `_activity`.
        "activity": _activity(stage, state, observed_at)[0],
        # R1, review 2026-09-15T14-42-20Z: THE TIMING IS ITS OWN LINE.
        #
        # The count and the instant together are wider than the ordinary
        # 100-column list, and the whole-line cut took the end of the timestamp
        # AND the entire stage id with it -- on ordinary valid counts, in the
        # renderer the plain CLI uses, which offers no width operand. An
        # operator chasing a stuck Job needs that identity to give to somebody
        # else, so the fixed-width columns keep it and the variable-width fact
        # moves to a continuation line, exactly as `reason` already does.
        "activity_when": _activity(stage, state, observed_at)[1],
        "reason": _reason(stage, state).removeprefix("failed: stage ended exceptionally; "),
        "operation": reported_operation(stage),
        "model_attribution": ((stage.get("runtime") or {}).get("model_attribution", "Requested: not selected (account default)")
                              if type(stage.get("runtime")) is dict else None),
        "worker_identity": " · ".join(one for one in (worker_identity_text(stage.get("worker_identity")),
                                                      attempt_tier_text(stage.get("attempt_tier")),
                                                      _live_session_text(stage)) if one) or None,
        "corrections": stage.get("corrections", 0),
    }
    # REVIEW claim168071 [P2]: `projection.status` supplies these and the view
    # ignored them, so a document carrying a known worker and assignment
    # rendered neither. An operator asking "which worker is this on" was being
    # shown an absence the document did not report.
    runtime = stage.get("runtime") if type(stage.get("runtime")) is dict else {}
    assignment = (runtime.get("assignment")
                  if type(runtime.get("assignment")) is dict else {})
    held.update({
        "runtime_id": runtime.get("runtime_id") or UNKNOWN,
        "execution_runtime": runtime.get("execution_runtime") or UNKNOWN,
        "assignment_work": assignment.get("work_ref") or UNKNOWN,
        "assignment_participant": assignment.get("participant") or UNKNOWN,
        "assignment_generation": (assignment.get("generation")
                                  if assignment.get("generation") is not None
                                  else UNKNOWN),
    })
    held.update(_allocated(interpreted["live_allocation"]))
    held.update(interpreted)
    held["dependencies"] = [_gate_text(gate) for gate in _rows(stage.get("gates"))]
    held["role"] = held["kind"]
    # Workflow phase naming (verify-001): the row's phase is the TEMPLATE'S
    # OWN DISPLAY NAME when the Job was admitted under a registered template;
    # a MANUAL phase keeps the distinct name its stage identity declares
    # (W386361, "<name> · <role>"); and a stage with neither is the
    # role-derived label it always was, honestly marked "(role)" rather than
    # relabelled. The raw kind stays in `role`/`kind`: it is the identity
    # every command operand (`--phase <kind>`) still takes.
    held["phase"] = phase_name(stage, job, held["kind"])
    held["phase_label"] = {"template": held["phase"]["name"], "stage": held["phase"]["name"] + " · " + held["kind"],
                           "role": held["kind"] + " (role)"}[held["phase"]["origin"]]
    position = _position(stage, held)
    served = phase_worker_text(stage)
    if served:
        held["served_by"] = served  # 083: `phase_workers` names it under this phase's label
    held["position"] = position + "; admission " + held["admission"]
    held["row_position"] = _row_position(position, stage, held, job)
    held["facts"] = _facts(stage, held, observed_at)
    recorded = recorded_worker_fault(stage, fault_sentence) if fault_sentence else None
    if recorded:
        held["facts"].append(recorded)
    history = git_turn_range(stage)
    if history:
        held["facts"].append("Git turn " + history["entry"] + ".." + history["head"])
        if history["provider"] != history["entry"]:
            held["facts"].append("Agent commits " + history["entry"] + ".." + history["provider"])
        if history["head"] != history["provider"]:
            held["facts"].append("Worker commit for remaining edits " + history["head"])
    held["facts"].extend(deferral_lines(stage))
    # 05L-D rounds 2 and 3 (item 8): each exit of an integration start's reason, from data: its command verbatim on its own line.
    held["facts"].extend(refresh_facts(stage))
    held["facts"].extend(resume_held_facts(stage))
    if waits_now(stage, state):
        # MERGE POINT (05U, 05J): WAITING is rendered from A LIST OF CAUSES,
        # each with its own fix (`wait_causes`). Another remedy adds its cause
        # to `capacity_wait["causes"]` and its label to `WAIT_LABELS`; nothing
        # here joins or drops one cause's fix for another's.
        causes = wait_causes(stage)
        if state == "queued":
            held["position"] = held["row_position"] = "WAITING; " + WAIT_LABELS.get(causes[0]["kind"], "worker capacity")
        # Round 3 (U3): a held attempt of a phase that is not queued (its
        # analysis, judgment or preparation) keeps the phase's own position
        # and adds the wait's reason and facts.
        if wait_reason(stage) and (state == "queued" or not held.get("reason")):
            held["reason"] = wait_reason(stage)
        held["facts"].extend(wait_facts(stage))
        if "temp_space" in stage["capacity_wait"]:
            # 05J: the remedy is the manager's own command, verbatim and on
            # its own line, or the explicit statement that there is none.
            held["facts"].extend(temp_space_remedy_lines(stage["capacity_wait"].get("remedies"), "Optional remedy"))
    elif admission_impossible(stage) and not (job and type(job.get("cancellation")) is dict):
        # 05B: not QUEUED and not "admission unknown": nothing can free up.
        held["position"] = held["row_position"] = "DECISION; cannot be admitted as frozen"
        held["reason"] = impossible_reason(stage["admission_impossible"])
        held["facts"].append("DECISION: " + impossible_reason(stage["admission_impossible"]))
        fixes = impossible_commands(stage["admission_impossible"], job or {})
        # 06K review r2, R144: each exit its own prose fact, then its command verbatim on its own line; then the fixes.
        exits = shown_exits(stage["admission_impossible"].get("exits"))
        held["facts"].extend(exit_facts(exits))
        if not stage["admission_impossible"].get("alternatives") and (fixes or not exits):
            held["facts"].append("Fix: " + "; ".join(fixes))
        elif not fixes and not exits:
            held["facts"].append("Fix: no command is printed; the reason says why")
        else:
            held["facts"].extend((COMMAND_FACT if len(fixes) == 1 else f"Fix (alternative {index} of {len(fixes)}; run exactly one): ") + fix
                                 for index, fix in enumerate(fixes, 1))
    failed = _mapping(stage.get("temp_space_failure"))
    if failed:
        # 05J: the manager's own record; terminal for the attempt.
        held["facts"].append("Temp space: FAILED (capacity, " + _status_text(failed.get("source")) + "): "
                             + _status_text(failed.get("detail")))
        held["facts"].extend(temp_space_remedy_lines([failed.get("fix")], "Remedy for the next Run"))
        # 05R: a failed integration attempt's exit: prose, then its command verbatim on its own line
        # (round 6: read and printed by the one reader of exits, `shown_exits` / `exit_facts`).
        # Batch rc.11: only the integration stage's exits are 05R's (`projection` sets no others here).
        if stage.get("kind") == "integration":
            held["facts"].extend(exit_facts(shown_exits(stage.get("temp_space_exits"))))
    held["facts"].extend(temp_space_enforcement_lines(stage.get("temp_space_enforcement"), bool(failed)))
    if stage.get("temp_space_exits") and not (failed and stage.get("kind") == "integration"):
        # 05S: the attempt ended on a missing or invalid verifier directory.
        held["facts"].append("Temp space: this attempt did not start because its verifier temp directory was missing or invalid")
        held["facts"].extend(exit_facts(shown_exits(stage["temp_space_exits"])))
    if stage.get("temp_space_assessment") == "unavailable" and state == "queued":
        # 05S: one bounded line (the 100-column list keeps every stage row
        # whole): every read-only status now says this of each ready stage.
        held["facts"].append("Temp space: assessment unavailable to this reader (no installed policy); decided at admission")
    held["verifier_details"] = verifier_detail_lines(stage)
    if job and job.get("mode") == "MANUAL":
        if job.get("lifecycle") == "closed" and not stage.get("selected_at"):
            held["position"] = held["row_position"] = "never selected; Run closed"
        elif state == "queued":
            if _mapping(job.get("budget")).get("expired") is True:
                held["position"] = held["row_position"] = "admission fenced; Run wall budget exhausted"
            else:
                held["facts"].append("Selection recorded; waiting for admission" if stage.get("selected_at") else "Ready for explicit start")
        phase_cancellation = _mapping(stage.get("execution_cancellation"))
        if phase_cancellation:
            held["facts"].append("Phase cancellation: " + _status_text(phase_cancellation.get("trigger")))

        if state == "completed":
            held["facts"].append("Phase COMPLETED")
        if isinstance(stage.get("result"), dict):
            result = stage["result"]
            decision = _owner_decision(stage, job)
            if decision:
                actor = _mapping(decision.get("actor"))
                frozen = _mapping(decision.get("frozen"))
                held["reason"] = "Worker hold at freeze: " + _status_text(decision.get("held_cause"))
                held["facts"].extend([
                    "Owner decision: " + _status_text(decision.get("outcome")) + " by " + _status_text(actor.get("participant"))
                    + " (" + _status_text(actor.get("principal")) + ") at " + _status_text(decision.get("recorded_at")),
                    "Frozen result: " + _status_text(frozen.get("result_id")) + " at " + _status_text(frozen.get("frozen_at")),
                    "Frozen manifest: " + _status_text(frozen.get("manifest_digest"))])
            if result.get("reason"):
                held["facts"].append("Settlement reason: " + _status_text(result["reason"]))
            if result.get("attempt_id"):
                held["facts"].append("Retained result for attempt " + _status_text(result["attempt_id"]))
            if result.get("locator"):
                held["facts"].append("Retained findings: " + _status_text(result["locator"]))
    if held["execution_position"] == "admitted":
        held["facts"].append("reported phase state: " + state)
    return held


# THE SCHEDULER'S OWN COLUMNS. Review claim168169 [P2]: `_allocation` looked
# for `allocation_id`/`name`/`root`/`capacity_id`, none of which the scheduler
# publishes -- so a really reserved worker displayed `unknown`, and my fixture
# invented an `allocation_id` and therefore passed while missing the actual
# shape. These names are `stage_allocations`' own.
#
# AND THE WORKER IS NOT THE ASSIGNMENT. A stage can be reserved on a worker
# before any runtime exists, so the scheduler's reservation and the runtime's
# fixed assignment are different facts at different times and are shown
# separately rather than folded into one line.
ALLOCATION_FIELDS = (("allocation_assignment", "assignment_id"),
                     ("allocation_worker", "worker_id"),
                     ("allocation_participant", "participant"),
                     ("allocation_lane", "lane"),
                     ("allocation_generation", "generation"),
                     ("allocation_state", "allocation_state"),
                     ("allocation_selection", "selection_outcome"))


def _allocated(held):
    taken = {}
    for label, member in ALLOCATION_FIELDS:
        value = held.get(member) if type(held) is dict else None
        taken[label] = UNKNOWN if value is None or value == "" else str(value)
    return taken


# W385424: THE WORKER'S OWN DECLARED ENDING, as the diagnostic producer
# publishes it. Every name and value below is mirrored BY VALUE from
# `baton_v12.worker_manager.failure_cause`, for the reason this whole module
# imports nothing: it is the shared interpretation of a document, and a
# dependency on the producer would make it a reader of its own subject.
# `tests/tools/test_job_observation.py` holds the mirror against the owner.
#
# A DECLARATION IS NOT A CESSATION, AND THIS RENDERING SAYS SO IN WORDS. It
# reports what the worker DECLARED and what this manager SEALED of it; it
# never says a container died, a candidate is good, verification passed or
# anybody reviewed anything. The exchange fault and the manager's own
# cancellation facts keep their place ahead of it and are not replaced.
_DECLARATION_MEMBER = "worker_declaration"
# ONLY `unable` SPEAKS HERE. `cancelled` is the manager's own act and its
# facts are reported by the cancellation axis; `completed` and `plan-rejected`
# are not failures and have no business explaining one.
_DECLARED_UNABLE = "unable"
_DECLARED_ENDINGS = {
    "provider-failed": "the provider did not finish",
    "verification-failed": "its own verification command failed",
    "no-candidate": "it produced no candidate",
    "candidate": "it produced a candidate",
    "yielded": "it yielded a checkpoint",
}
_DECLARED_FAILURE_REASONS = {
    "timeout": "provider timed out",
    "start-error": "provider would not start",
    "api-error": "provider reported an api error",
    "unclassified": "provider failure unclassified",
}
_DECLARED_BOUND_SOURCES = ("job-default", "job-selected", "unstated",
                           "worker-default")
# The widest a declared provider bound or exit status may be before this view
# declines to render it. The producer already bounds both; this is what a
# CONSUMER must survive, exactly as MAX_ACTIVITY_BYTES is.
MAX_DECLARED_SECONDS = 7 * 24 * 60 * 60
DECLARED_STATUS_RANGE = (-256, 65535)


def _declared_fact(held, name):
    """One wrapped producer leaf as its value, or `None`.

    THE ONE SHAPE, READ THE WAY ITS OWNER WRITES IT: `{"known": true,
    "value": ...}` or `{"known": false, ...}`. A bare scalar, a missing
    member or a non-boolean `known` is not an established fact and answers
    `None` -- this view never reads an unknown as a known.
    """
    if type(held) is not dict:
        return None
    wrapper = held.get(name)
    if type(wrapper) is not dict or wrapper.get("known") is not True:
        return None
    return wrapper.get("value")


def _declared_word(held, name, owned):
    value = _declared_fact(held, name)
    return value if type(value) is str and value in owned else None


def _declared_number(held, name, low, high):
    value = _declared_fact(held, name)
    if type(value) is not int or type(value) is bool or not low <= value <= high:
        return None
    return value


def _declared_ending(stage, attempt=None):
    """What the worker said about its own ending, in bounded words, or `None`.

    `None` keeps `cause unknown` exactly as it was: no frozen result, a
    disposition this view does not speak for, evidence that did not bind, or
    a producer that carries no declaration at all are all "nobody established
    this", and inventing a sentence for them is the thing this model refuses
    everywhere else. W102482: an explicit `attempt` asks the same question of
    another attempt's binding; the default stays the stage's current one.
    """
    diagnostic = _diagnostic(stage, stage.get("attempt_id") if attempt is None else attempt)
    if not diagnostic:
        return None
    held = diagnostic.get(_DECLARATION_MEMBER)
    if _declared_fact(held, "disposition") != _DECLARED_UNABLE:
        return None
    said = "worker declared unable"
    cause = _declared_fact(held, "failure_cause")
    if type(cause) is str and cause:
        return said + ": " + _status_text(cause)
    ending = _declared_word(held, "declared_ending", _DECLARED_ENDINGS)
    if ending is None:
        return said + "; its declared ending is unknown"
    said = said + ": " + _DECLARED_ENDINGS[ending]
    reason = _declared_word(held, "failure_reason", _DECLARED_FAILURE_REASONS)
    if reason is not None:
        said = said + " (" + _DECLARED_FAILURE_REASONS[reason] + ")"
    # Job 086 (D44): HOW THE PROVIDER EXITED, before its bound, so a turn a signal
    # ended reads as that; the signal's name is the manager's published failure.
    exited = _declared_number(held, "provider_status", -256, 65535)
    if exited:
        failure = _mapping(stage.get("runtime")).get("provider_failure")
        # Only the SAME exit's text: a retried attempt's failure never names an earlier one's status.
        said = said + "; " + (_status_text(failure) if type(failure) is str and failure.startswith("provider exited " + str(exited) + " (")
                              else "provider exited " + str(exited))
    bound = _declared_number(held, "seconds_bound", 1, MAX_DECLARED_SECONDS)
    if bound is not None:
        source = _declared_word(held, "seconds_bound_source",
                                _DECLARED_BOUND_SOURCES)
        limit = (" at a " + _duration(bound) + " provider bound"
                 if reason == "timeout" else
                 "; configured provider bound " + _duration(bound))
        said = (said + limit
                + ("" if source is None else " (" + source + ")"))
    attempted = _declared_fact(held, "verification_attempted")
    if attempted is False:
        return said + "; verification not attempted"
    if attempted is True:
        status = _declared_number(held, "verification_status",
                                  DECLARED_STATUS_RANGE[0],
                                  DECLARED_STATUS_RANGE[1])
        return (said + "; verification "
                + ("status unknown" if status is None
                   else "ended " + str(status)))
    return said + "; whether verification ran is unknown"


def _gate_text(gate):
    """One closed gate, named by the fact that actually decides it.

    W385625 (review note M1): the gate list carries TWO document shapes and
    this reader only knew one. A `stage.dependency-gate` is decided by another
    stage's state, so it is named by that stage and that state. A
    `stage.recovery-gate` has no predecessor stage and no state -- what it
    waits on is a validated retained-candidate execution handoff -- so
    reading it through the dependency members rendered `unknown (unknown)`,
    which told an operator nothing while the status document beside it carried
    the truthful reason all along. A recovery gate is named by its Job and its
    own closed reason.
    """
    if gate.get("reason") is not None and gate.get("stage_id") is None:
        return (_status_text(gate.get("job_id")) + " (" +
                _status_text(gate.get("reason")) + ")")
    return (_status_text(gate.get("stage_id")) + " (" +
            _status_text(gate.get("state")) + ")")


def _owner_decision(stage, job):
    if job.get("mode") == "MANUAL" and stage.get("state") in ("completed", "exceptional"):
        return _mapping(_mapping(stage.get("result")).get("owner_decision"))
    return {}


def _owner_hold(stage):
    hold = _mapping(stage.get("runtime")).get("model_attribution_hold")
    if hold in ("model-attribution-missing", "model-attribution-conflicting", "model-attribution-invalid",
                "model-attribution-faulted", "model-attribution-incomplete", "model-attribution-rerouted",
                "model-attribution-unqualified-build", "context-label-missing", "context-label-mismatch",
                "launched-image-refused", "launched-image-missing", "launched-image-invalid", "launched-image-mismatch"):
        # Work 02P: a provider that failed its own invocation is shown as that
        # failure, never as an attribution question.
        return _provider_failure_text(stage, live=False) or hold
    return None


def first_cause_reason(stage):
    """Job 086 (D44): a stage whose provider failed and whose ending is refused
    or held, as ONE reason led by that first cause -- what `job status` prints
    beside its headline -- or "". The one composition; every view reuses it."""
    lead = _provider_failure_text(stage)
    refused = outstanding_refusals(stage) if lead else []
    if not refused:
        return ""
    rest = [one[len(lead) + 2:] if one.startswith(lead + "; ") else one for one in refused]
    return lead + "; " + "; ".join(rest) + _kept_work_text(stage)


def _kept_work_text(stage):
    """Job 086 (D44): where an unable turn's partial work is kept, as "; ..." or ""."""
    kept = _mapping(_mapping(stage.get("runtime")).get("kept_work"))
    places = [label + _status_text(kept[key]) for key, label in (("patch", "collected patch "), ("repository", "Baton's commit at HEAD of "))
              if type(kept.get(key)) is str and kept[key]]
    return "; partial work kept: " + ", and ".join(places) if places else ""


def _provider_failure_text(stage, *, live=True):
    """Job 086 (D44): this attempt's provider failure as every view shows it, with
    the instant its provider process ended when the exchange recorded one, or "".

    The attribution owner's published failure first; with `live`, else the
    exchange's own exit, which a worker publishes the moment its provider ended
    -- the one first cause there is while nothing has frozen. A RELABEL of an
    attribution hold passes `live=False`: only the owner's failure replaces it."""
    exchange = _mapping(stage.get("exchange"))
    failure = _mapping(stage.get("runtime")).get("provider_failure") or (exchange.get("provider_exit") if live else None)
    if not failure:
        return ""
    ended = _mapping(exchange.get("invocation")).get("ended_at")
    return ("provider failure: " + _status_text(failure)
            + (" at " + _status_text(ended) if type(ended) is str and ended else ""))


def _acceptable_hold(stage, job=None):
    # A cancelled Job is never offered acceptance: its endings are fenced.
    if job is not None and job.get("cancellation"):
        return False
    return (_mapping(stage.get("runtime")).get("model_attribution_acceptance") == "available"
            and not _mapping(stage.get("runtime")).get("provider_failure"))




def _retired_cancelled_hold(stage, job):
    runtime = _mapping(stage.get("runtime"))
    allocation = _mapping(stage.get("allocation"))
    diagnostic = _diagnostic(stage, stage.get("attempt_id"))
    declaration = _mapping(diagnostic.get("worker_declaration"))
    return (bool(_owner_hold(stage)) and stage.get("state") == "exceptional"
            and _mapping(job.get("cancellation")).get("shutdown") == "complete"
            and runtime.get("execution_runtime") == "destroyed"
            and allocation.get("allocation_state") == "released"
            and allocation.get("assignment_id") == stage.get("attempt_id")
            and _declared_fact(declaration, "disposition") == "unable")


def _hold_action(stage, job=None):
    """Name supported owner operations without treating settlement as acceptance."""
    if _acceptable_hold(stage, job):
        # 02P: name only the action this state accepts; nothing it would refuse.
        return ("owner settle-attempt --accept-unconfirmed-attribution accepts this result with the requested model "
                "recorded and the actual model unconfirmed")
    if _mapping(stage.get("runtime")).get("provider_failure") == "credential":
        # Work 038: the provider rejected its login. The new attempt Start
        # launches re-seeds ONLY the retained home's credential leaf from the
        # current configured source (00H), keeping conversation state.
        return ("credential fault, not acceptable work; re-login the configured provider source on the host if it is stale, "
                "then owner start-phase settles the stopped runtime, re-seeds the retained provider credential from the current source and retries the phase"
                if _mapping(stage.get("runtime")).get("execution_runtime") in ("quiescent", "destroyed")
                else "credential fault, not acceptable work; the runtime has not stopped, so it is not settled or re-seeded yet")
    if _mapping(stage.get("runtime")).get("provider_failure"):
        return ("not acceptable work; owner start-phase settles the stopped runtime as non-work and retries the phase"
                if _mapping(stage.get("runtime")).get("execution_runtime") in ("quiescent", "destroyed")
                else "not acceptable work; the runtime has not stopped, so it is not settled yet")
    declaration = _mapping(_diagnostic(stage, stage.get("attempt_id")).get("worker_declaration"))
    if _declared_fact(declaration, "disposition") != "unable":
        return "owner action needed"
    allocation = _mapping(stage.get("allocation"))
    settlement = _mapping(stage.get("settlement"))
    if (frozen_kind_is(stage, "review")
            and settlement.get("attempt_id") == stage.get("attempt_id")
            and settlement.get("episode") == stage.get("episode")
            and settlement.get("worker_id") == allocation.get("worker_id")
            and allocation.get("assignment_id") == stage.get("attempt_id")
            and _mapping(stage.get("runtime")).get("execution_runtime") == "destroyed"
            and allocation.get("allocation_state") == "released"):
        return "runtime settled; owner start-phase can request a fresh review of the same candidate (admission gates still apply)"
    return "owner cancel-job retires this result; to retry, settle-attempt then start-phase (admission gates still apply)"


def review_report_sentence(observation):
    """Unknown evidence never supplies a sentence; historical evidence is classified upstream."""
    if not isinstance(observation, dict) or observation.get("known") is not True:
        return ""
    state = observation.get("value")
    wording = {"missing": "review report missing", "empty": "review report empty",
               "malformed": "review report malformed", "unable": "reviewer declared unable",
               "attachment-missing": "response attachment missing", "unclassified": "no usable report"}
    if not isinstance(state, str) or state not in wording:
        return ""
    sentence = "Review held: " + wording[state]
    diagnostic = observation.get("diagnostic")
    if isinstance(diagnostic, str) and diagnostic:
        sentence += " (" + "".join(ch if ch.isprintable() else " " for ch in diagnostic[:512]) + ")"
    return sentence


def frozen_kind_is(stage, kind):
    """084B2c (review r2 rule): whether a published STAGE's frozen kind (`stage_kind`: `produce`, `review`, None for an
    operation) is KIND -- never its key's spelling. Only a document from a build before `stage_kind` was published is
    read by the built-in keys of that kind."""
    stage = _mapping(stage)
    if "stage_kind" in stage:
        return stage["stage_kind"] == kind
    return stage.get("kind") in {"review": ("review", "design-review"), "produce": ("implementation", "design")}[kind]


def held_review(stage, state):
    """The sentence for a review whose current attempt froze without a usable
    report, or `""`. W386395.

    A review stage reads `answering` both while its worker is still working --
    verification may run after the provider turn -- and after the attempt has
    frozen its result. Only the second is a hold, and only the attempt-bound
    evidence says which: the worker's declaration for THIS attempt must carry a
    known frozen result (`frozen_at`) and a known report state the sentence
    owner classifies. Unknown, unbound or `not-read` evidence never makes a
    phase held.
    """
    if not frozen_kind_is(stage, "review") or state != "answering":
        return ""
    declared = _mapping(_diagnostic(stage, stage.get("attempt_id")).get(_DECLARATION_MEMBER))
    if not declared or _declared_fact(declared, "frozen_at") is None:
        return ""
    return review_report_sentence(declared.get("review_report"))


# W306793 (00E, owner ruling 2026-12-09): AN OBSERVED AGENT EXIT ENDS "RUNNING".
#
# Once this control plane has observed the current attempt's agent exit --
# status zero, nonzero or termination by a signal; the number is deliberately
# not read, because exit zero alone can never mark anything DONE -- that exact
# attempt no longer counts as running, whatever a stale `running`/`answering`
# phase state beside it still spells. The published runtime axis is the
# observation: `quiescent` is an exit seen BEFORE the runtime is destroyed,
# `destroyed` and `absent` after. PROGRESS is reported only while some current
# attempt is confirmed running; what happens next comes from the recorded
# outcomes and holds (an outstanding refusal of an owed act, a pending
# settlement, a waiting review), never from the stale word.
AGENT_EXIT_RUNTIMES = ("quiescent", "destroyed", "absent")

# The phase states a stale snapshot can still spell while the agent has
# already exited; an observed exit overrides exactly these. They are the
# states `_POSITIONS` reads as `in progress`.
_EXIT_STALE_STATES = ("running", "reviewing", "integrating", "answering")


def observed_agent_exit(stage):
    """Whether the CURRENT attempt's agent exit has been observed.

    The published runtime is the current attempt's record, so a later
    attempt's live runtime never inherits a predecessor's exit, and a prior
    attempt's exit never holds its successor. No runtime observation, or an
    axis outside the exit vocabulary (`running`, `uncertain`, ...), is not an
    observed exit: this never reads an absence or an uncertainty as one.
    """
    stage = _mapping(stage)
    if type(stage.get("attempt_id")) is not str or not stage["attempt_id"]:
        return False
    return _mapping(stage.get("runtime")).get("execution_runtime") in AGENT_EXIT_RUNTIMES


# W306793 (00E review R4): THE AXIS WORDS THAT ARE POSITIVE EVIDENCE the
# current attempt's agent is alive right now: observed running, or observed
# running with a stop requested and no exit seen yet. `not-started`,
# `start-requested` and `uncertain`, a missing member and a missing runtime
# observation are NOT evidence of progress -- and they are not exits either
# (`observed_agent_exit` never reads them as one): they read as "not
# confirmed running".
CONFIRMED_RUNNING_RUNTIMES = ("running", "cancel-requested", "stopping")


def confirmed_running(stage):
    """Whether the CURRENT attempt's agent is positively observed running.

    The published runtime is the current attempt's record (see
    `observed_agent_exit`), so another attempt's runtime never confirms this
    one. PROGRESS is reported only on this positive evidence, exactly as the
    producer's own projection says the running word only beside a live
    runtime.
    """
    stage = _mapping(stage)
    if type(stage.get("attempt_id")) is not str or not stage["attempt_id"]:
        return False
    return _mapping(stage.get("runtime")).get("execution_runtime") in CONFIRMED_RUNNING_RUNTIMES


def worker_states(document):
    """03T: the shared busy/idle/held/unavailable reading of every published
    worker, as `(worker, state)` pairs in the snapshot's own order.

    The compact header counts and the workers page both present exactly this
    classification, so the two surfaces cannot disagree. Bindings and closures
    are separate overlapping facts. UNKNOWN worker *safety* can result from
    another worker's runtime, so it is not an activity/health fact. Absent or
    unavailable admission control classifies nobody.
    """
    held = document.get("admission_control")
    if not held or "unavailable" in held:
        return []
    stages = {stage.get("attempt_id"): stage for job in document.get("jobs", [])
              for stage in job.get("stages", []) if stage.get("attempt_id")}
    unstarted = set(held["safety"].get("held_unstarted", []))
    classified = []
    for worker in held["workers"]:
        allocations = worker["allocations"]
        attempts = [stages.get(row["assignment_id"], {}) for row in allocations]
        unavailable = (worker.get("runtime_revision") is None
                       or "owner evidence changed during observation" in worker.get("blockers", [])
                       or any(row["allocation_state"] == "recovery-required" for row in allocations))
        if unavailable:
            state = "unavailable"
        elif any(confirmed_running(stage) for stage in attempts):
            state = "busy"
        elif any(row["assignment_id"] not in unstarted and
                 _mapping(stage.get("runtime")).get("execution_runtime") in (None, "uncertain")
                 for row, stage in zip(allocations, attempts)):
            state = "unavailable"
        else:
            state = "held" if allocations else "idle"
        classified.append((worker, state))
    return classified


# 03T: the operator's role words over the published pool facts. The lane says
# which stages the scheduler offers a worker; a worker whose eligibility is
# design alone is the design capacity the owner asked to see separately.
_WORKER_ROLES = {"implementation": "implementer", "review": "reviewer",
                 "publication": "publication"}
_ROLE_ORDER = ("implementer", "reviewer", "design", "publication")
_ROLE_PLURALS = {"implementer": "implementers", "reviewer": "reviewers",
                 "design": "design", "publication": "publication"}


def worker_role(worker):
    """The published worker's role word, or None when its snapshot carries no
    pool facts (an earlier producer's document renders as before)."""
    pool = _mapping(worker.get("pool"))
    kinds = pool.get("eligible_kinds")
    if type(kinds) is list and kinds and all(kind == "design" for kind in kinds):
        return "design"
    return _WORKER_ROLES.get(pool.get("lane"))


def role_breakdown(classified):
    """' · implementers 3/6 busy · …' over the roles the snapshot names, in a
    fixed order; '' when no published worker carries pool facts."""
    totals, busy = {}, {}
    for worker, state in classified:
        role = worker_role(worker)
        if role is None:
            continue
        totals[role] = totals.get(role, 0) + 1
        if state == "busy":
            busy[role] = busy.get(role, 0) + 1
    return "".join(" · " + _ROLE_PLURALS[role] + " " + str(busy.get(role, 0)) + "/"
                   + str(totals[role]) + " busy" for role in _ROLE_ORDER if role in totals)


def worker_header(document):
    """The one-line worker summary with the per-role breakdown, or None when
    the document publishes no admission control."""
    held = document.get("admission_control")
    if not held or "unavailable" in held:
        return None
    workers = held["workers"]
    classified = worker_states(document)
    counts = dict(busy=0, idle=0, held=0, unavailable=0)
    for _worker, state in classified:
        counts[state] += 1
    line = "Workers " + str(len(workers)) + "".join(" · " + key + " " + str(value) for key, value in counts.items())
    line += " · bound " + str(sum(bool(worker["outstanding_bindings"]) for worker in workers))
    line += " · draining " + str(sum(bool(worker["closed"]) for worker in workers))
    locked = sum(bool(worker.get("locked")) for worker in workers)
    if locked:
        line += " · LOCKED " + str(locked)
    paused = sum(bool(worker.get("paused")) for worker in workers)
    if paused:
        line += " · PAUSED " + str(paused)
    return line


def worker_role_line(document):
    """03T: 'Roles: implementers 3/6 busy · …' on its own line, so the counts
    are never clipped off the end of the worker line at ordinary widths; None
    when no published worker carries pool facts."""
    breakdown = role_breakdown(worker_states(document))
    return "Roles: " + breakdown[3:] if breakdown else None


def admission_header(document, lines):
    """Bounded worker presentation of the existing instance-wide observations.

    Bindings and closures overlap activity counts. Keep the detailed CLI
    summary and the authoritative safety answers intact.
    """
    worker_line = worker_header(document)
    if worker_line is None:
        return lines
    workers = document["admission_control"]["workers"]
    # Summary's first two lines are admission and safety; its next N lines
    # are the per-worker CLI detail. Pending request detail remains visible.
    admission, rest = lines[0].split("; ", 1)
    roles = worker_role_line(document)
    return ([admission + "; " + lines[1] + "; " + rest, worker_line] + ([roles] if roles else [])
            + lines[2 + len(workers):])


def worker_rows(document, observed_at=None):
    """03T: the workers page — one bounded row per published worker, every
    value from the status snapshot the Job list already reads.

    `seconds` is the time in the CURRENT state, measured only from a recorded
    instant the worker entered it, and `basis` names that instant:

    - busy: `running` — the live allocation's `running_since` (the recorded
      observation row that began the current running stretch);
    - held: `reservation` while the attempt never started (reservation is the
      recorded instant it became held), `runtime` once it ran and stopped (the
      allocation's `execution_runtime_since` of the stopped value); a stopped
      attempt with no such row keeps `reservation`, which the page words as
      "since reservation" rather than as time held;
    - idle: `release` (the worker's `last_released_at`), else `activation`
      (its pool generation's `activated_at`);
    - unavailable, or no recorded instant: `seconds` None, an unknown time —
      never a wall-clock guess.

    The bound Job is the Work's compact display ID (`work_display`) beside its
    Run UUID (`job_id`); an idle worker with an outstanding role binding joins
    that binding's Run to its Work through the same snapshot, `bound` True.
    """
    observed_at = observed_at if observed_at is not None else document.get("observed_at")
    displays = {work.get("work_id"): work.get("display_id")
                for work in document.get("works", []) if isinstance(work, dict)}
    jobs = {job.get("job_id"): job for job in document.get("jobs", []) if isinstance(job, dict)}
    stage_jobs = {}
    for job in jobs.values():
        for stage in job.get("stages", []):
            if isinstance(stage, dict) and stage.get("stage_id"):
                stage_jobs[stage["stage_id"]] = (job, stage)

    def display_of(job):
        held = next((one.get("work_id") for one in _rows(_mapping(job).get("stages"))
                     if isinstance(one, dict) and one.get("work_id")), None)
        return displays.get(held)

    rows = []
    for worker, state in worker_states(document):
        pool = _mapping(worker.get("pool"))
        allocations = [_mapping(one) for one in _rows(worker.get("allocations"))]
        live = None
        if state == "busy":
            live = next((one for one in allocations
                         if confirmed_running(stage_jobs.get(one.get("stage_id"), (None, {}))[1])), None)
        live = live or (allocations[0] if allocations else None)
        binding = next((_mapping(one) for one in _rows(worker.get("outstanding_bindings"))), None)
        job_id = stage_id = stage_kind = work_display = None
        stage = {}
        bound = False
        if live is not None:
            stage_id = live.get("stage_id")
            job, stage = stage_jobs.get(stage_id, (None, {}))
            if job is not None:
                job_id, stage_kind, work_display = job.get("job_id"), stage.get("kind"), display_of(job)
        elif binding is not None:
            job_id, stage_kind, bound = binding.get("job_id"), binding.get("role"), True
            work_display = display_of(jobs.get(job_id))
        runtime = _mapping(_mapping(stage).get("runtime"))
        since = basis = None
        # The entry instants travel on the live allocation (the status read's
        # bounded `execution_entry_instants`), never on the hot runtime read.
        entry = live or {}
        if state == "busy":
            since, basis = entry.get("running_since"), "running"
        elif state == "held":
            if runtime.get("execution_runtime") in (None, "not-started", "start-requested") \
                    or not entry.get("execution_runtime_since"):
                since, basis = live.get("reserved_at"), "reservation"
            else:
                since, basis = entry.get("execution_runtime_since"), "runtime"
        elif state == "idle":
            if worker.get("last_released_at"):
                since, basis = worker["last_released_at"], "release"
            else:
                since, basis = pool.get("activated_at"), "activation"
        seconds = _elapsed(since, None, observed_at)
        rows.append(dict(worker_id=worker.get("worker_id"), role=worker_role(worker),
                         provider=pool.get("provider"), participant=pool.get("participant"),
                         profile=pool.get("profile_name"), state=state,
                         draining=bool(worker.get("closed")), locked=lock_words(worker), paused=pause_words(worker), shared_login=login_words(worker),
                         since=since if seconds is not None else None,
                         basis=basis if seconds is not None else None, seconds=seconds,
                         work_display=work_display, job_id=job_id, stage_id=stage_id,
                         stage_kind=stage_kind, bound=bound))
    return rows


BOUND_WORKER = "bound-worker"  # 095: the cause of a phase waiting for its bound worker (`projection.bound_worker_wait`)
# The detail position of a WAITING phase, by the kind of its first cause.
WAIT_LABELS = {"capacity": "worker capacity", "account-paused": "account paused", "account-unresolved": "account paused",
               "account-changed": "account mapping changed", "login-in-use": "login in use", BOUND_WORKER: "for its bound worker"}


def _wait_exits(exits):
    """05U round 8 (P2): a credential hold's exits `[{label, command, text}]`, read by the one reader (`shown_exits`)."""
    return shown_exits(exits)


def wait_causes(stage):
    """THE LIST OF CAUSES of a WAITING stage: [{kind, reason, detail, fix}], each with its own remedy (a credential
    hold adds `exits`, 05U round 8).

    The scheduler's observation publishes `causes` when it can name them (05U:
    one per paused account with its exact `account resume`, one per worker
    held by an unresolved credential mapping). An observation without the
    member is ordinary busy capacity: one `capacity` cause that has no fix.
    [] when the stage is not WAITING."""
    wait = _mapping(_mapping(stage).get("capacity_wait"))
    if wait.get("state") != "WAITING":
        return []
    found = [dict(kind=BOUND_WORKER, reason=bound_wait_text(one), detail=bound_wait_text(one), fix=None)
             if one.get("kind") == BOUND_WORKER else
             dict(kind=_status_text(one.get("kind")), reason=_status_text(one.get("reason")),
                  detail=_status_text(one.get("detail") or one.get("reason")), fix=_command_text(one.get("fix")),
                  **({"exits": _wait_exits(one["exits"])} if _wait_exits(one.get("exits")) else {}))
             for one in (wait.get("causes") if type(wait.get("causes")) is list else []) if isinstance(one, dict)]
    return found or [dict(kind="capacity", reason=_status_text(wait.get("reason")), detail=_status_text(wait.get("reason")), fix=None)]


def bound_wait_text(cause, *, at=True):
    """095 (owner Round 13): THE ONE SENTENCE of a phase waiting for its bound worker, from the cause's facts. What
    holds the worker is said with the busy/held reading the workers page uses (`confirmed_running`,
    `observed_agent_exit`) on that attempt's recorded execution runtime: busy only while it is positively running."""
    busy = _mapping(_mapping(cause).get("busy"))
    named = ("Job " + _status_text(busy["display_id"]) if busy.get("display_id")
             else "Run " + _status_text(busy["job_id"]) if busy.get("job_id") else "an unknown Run")
    # The reservation instant, named as one (the workers page's busy time counts from the running entry instead);
    # AT False leaves it out, for the TUI list row (owner round 4: the time is for `job status` and Details).
    where = (named + ", phase " + _status_text(busy.get("phase") or UNKNOWN)
             + (", reserved at " + _status_text(busy.get("since") or UNKNOWN) if at else ""))
    held = dict(attempt_id=busy.get("attempt_id"), runtime=dict(execution_runtime=busy.get("execution_runtime")))
    if confirmed_running(held):
        state = "busy with " + where
    elif observed_agent_exit(held):
        state = "held by " + where + "; that attempt has stopped and the worker is not released yet"
    elif busy.get("execution_runtime") == "not-started":
        state = "held by " + where + "; that attempt has not started yet"
    elif busy.get("execution_runtime") == "start-requested":
        state = "held by " + where + "; that attempt's start is requested and it is not confirmed running yet"
    else:
        state = ("held by " + where + "; that attempt is not confirmed running (runtime "
                 + _status_text(busy.get("execution_runtime") or UNKNOWN) + ")")
    return "waiting for its worker " + _status_text(_mapping(cause).get("worker_id") or UNKNOWN) + " (" + state + ")"


def attempt_wait(stage):
    """05U round 3: the held attempt a WAITING names (`{attempt_id, role, worker_id}`), or None.

    The projection marks the wait of an execution that takes no pool
    reservation (a recovery analysis, a derived-result judgment, an
    integration preparation) with its `attempt`; such a wait is shown whatever
    the phase's own state is."""
    wait = _mapping(_mapping(stage).get("capacity_wait"))
    return wait["attempt"] if wait.get("state") == "WAITING" and isinstance(wait.get("attempt"), dict) else None


def waits_now(stage, state):
    """A phase WAITS when it is ready and unallocated (queued), or when an attempt of it is held (`attempt_wait`)."""
    return _mapping(_mapping(stage).get("capacity_wait")).get("state") == "WAITING" and (state == "queued" or attempt_wait(stage) is not None)


def wait_reason(stage):
    """The named causes of a WAITING stage in one line ('account A is paused'), or None for busy capacity."""
    wait = _mapping(_mapping(stage).get("capacity_wait"))
    causes = [cause for cause in wait_causes(stage) if cause["kind"] != "capacity"]
    if not causes:
        return None
    # The observation's own bounded reason when it gave one, else each cause's; a bound worker's is always its own (095).
    if wait.get("reason") and not any(cause["kind"] == BOUND_WORKER for cause in causes):
        return _status_text(wait.get("reason"))
    return "; ".join(cause["reason"] for cause in causes)


RESUME_HOLDS = {
    "writer-unproved": "Resume held: the manager process that was preparing this attempt is not proved ended, so the attempt is "
                       "neither started nor ended and nothing of it is taken over",
    "judgement-refused": "Resume held: this attempt's ending is refused at its model attribution judgement, so nothing of its "
                         "result is accepted; the manager asks again on every tick",
}


def _resume_exits(row):
    """Job 05K round 11: one resume label's exits as a reader prints them. They are published AS DATA in the shape
    every refusal's exits have (05L-D): `command` is an argv, joined here by the shell's own quoting rule through the
    verbatim command renderer, or None when the exit names none; `label` and `text` are prose, escaped."""
    return shown_exits(row.get("exits"))


def resume_held_facts(stage):
    """Job 05K: a discarded resume not ended yet (a writer's line not restored, or a review not ended), with the owner's exits as a credential hold
    prints them. [] for every other stage; the deferral above says what refused. Rounds 10 and 11: and a resume
    held for another named reason (`RESUME_HOLDS`), with its exits the same way."""
    facts = []
    for row in _rows(_mapping(stage).get("provider_sessions")):
        exits = _resume_exits(row)
        if exits:
            facts.append(RESUME_HOLDS.get(row.get("hold"), "Resume discarded: the discarded attempt is not ended yet (a "
                                                           "writer's line not restored, or a review not ended), so no fresh "
                                                           "attempt is started; the manager retries on every tick"))
            facts.extend(exit_facts(exits))
    return facts


def resume_hold_exits(stage, hold):
    """05K rounds 10 and 11: the exits that carry a command of the CURRENT attempt's resume hold `hold`, in order
    (`cancel`, then `re-run`); [] for every other stage and for a hold that could print no command."""
    row = _session_of(stage, _mapping(stage).get("attempt_id"))
    return [one for one in _resume_exits(row) if one["command"]] if row.get("hold") == hold else []


def bound_waits(job):
    """095: `[[reason, row words]]` of a Run's phases waiting for their bound worker (`bound_wait_text`), in phase
    order: the index row says such a reason in its row words, without the reservation time and never cut
    (`index_reason`)."""
    return [[bound_wait_text(cause), bound_wait_text(cause, at=False)] for stage in _rows(_mapping(job).get("stages"))
            for cause in _rows(_mapping(_mapping(stage).get("capacity_wait")).get("causes"))
            if cause.get("kind") == BOUND_WORKER and wait_causes(stage)]


def wait_facts(stage):
    """One 'WAITING: <detail>' fact per cause, each followed by ITS fix verbatim as its own command fact (or, for a
    credential hold, by each of its exits: a prose fact and its command fact)."""
    facts = []
    for cause in wait_causes(stage):
        facts.append("WAITING: " + cause["detail"])
        if cause.get("exits"):
            # 05U round 8 (P2): a credential hold prints EVERY exit: what it is in prose, then its command on its
            # own line, verbatim. A command is never inside the prose above, which is escaped.
            facts.extend(exit_facts(cause["exits"]))
        elif cause["fix"]:
            facts.append(COMMAND_FACT + cause["fix"])
        elif cause["kind"] == "account-paused":
            facts.append("Resume: no command is printed here; run `account resume` for the named account on this instance")
        elif cause["kind"] not in ("capacity", BOUND_WORKER):
            # 095: a phase waiting for its bound worker keeps its context; the wait is the accepted behaviour.
            facts.append("Fix: no supported command is printed for this cause")
    return facts


def pause_words(worker):
    """05U: ('PAUSED (account A) [reason] · by P at T', verbatim resume command or None) per pause holding this worker."""
    return [("PAUSED (account " + _status_text(one.get("account")) + ")"
             + (" " + _status_text(one.get("reason")) if one.get("reason") else "")
             + " · by " + _status_text(one.get("actor")) + " at " + _status_text(one.get("at")),
             _command_text(one.get("resume")))
            for one in _rows(_mapping(worker).get("paused")) if isinstance(one, dict)]


def login_words(worker):
    """Owner ruling 2026-12-24: 'shares login A with workers W, X: they wait for each other at a refresh' per broker login this worker
    shares with another (the status document's `shared_login`)."""
    return ["shares login " + _status_text(one.get("account")) + " with workers "
            + ", ".join(_status_text(other) for other in (one.get("workers") if type(one.get("workers")) is list else ())
                        if other != _mapping(worker).get("worker_id"))
            + ": they wait for each other when a refresh is due; add a login per worker (account add)"
            for one in _rows(_mapping(worker).get("shared_login")) if isinstance(one, dict)]


def lock_words(worker):
    """02Y: ('LOCKED (account A) reason · by P at T', verbatim unlock command or None) per lock holding this worker.
    The description is escaped to one line; the command is never altered (R2)."""
    return [("LOCKED " + ("(account " + _status_text(one.get("target")) + ") " if one.get("scope") == "account" else "")
             + _status_text(one.get("reason")) + " · by " + _status_text(one.get("actor")) + " at " + _status_text(one.get("at")),
             _command_text(one.get("unlock")))
            for one in _rows(_mapping(worker).get("locked")) if isinstance(one, dict)]


def _recorded_runtime_word(stage):
    """The recorded runtime axis for a sentence, `not observed` when absent."""
    axis = _mapping(_mapping(stage).get("runtime")).get("execution_runtime")
    return _status_text(axis) if type(axis) is str and axis else "not observed"


def _held_code(stage):
    stage = _mapping(stage)
    return next((str(row.get("code")) for row in _rows(stage.get("deferral"))
                 if row.get("outstanding") is True and row.get("attempt_id") == stage.get("attempt_id")
                 and row.get("act") == "conclude" and row.get("category") == "held"), "")


def _held_ending_action(stage):
    """02K (owner rule 012): a held ending is an owner DECISION. The ending is
    retried on every tick; what the owner chooses is named, and nothing is
    closed, failed or relabelled automatically."""
    code = _held_code(stage)
    if code.startswith("cleanup/"):
        return "owner settle-attempt settles the runtime; the ending then completes with its verdict"
    if code.startswith("verdict/"):
        return ("reviewer verdict " + code.split("/", 1)[1] + " is recorded; owner decides: settle-attempt then start-phase "
                "re-runs the phase, or cancel-job closes the Run")
    return ("owner investigates; the ending is retried each tick; settle-attempt then start-phase re-runs the phase "
            "(admission gates still apply), or cancel-job closes the Run")


def held_ending(stage):
    """02K: the one-line held-ending blocker of this stage's current attempt, or ""."""
    return next((one for one in outstanding_refusals(stage) if one.startswith("ending held (")), "")


def _provider_deferral(stage, row):
    """Present this attempt's attribution deferral as its provider failure.

    The recorded row stays intact; foreign attempts and other blockers keep
    their own reasons. Match the typed code, never the free-text message.
    """
    runtime = _mapping(stage.get("runtime"))
    cause = runtime.get("model_attribution_hold")
    if (runtime.get("provider_failure") and cause and row.get("act") == "conclude"
            and stage.get("attempt_id") and row.get("attempt_id") == stage.get("attempt_id")
            and row.get("code") in (cause, "attribution/" + cause)):
        return _provider_failure_text(stage, live=False)
    return None


def _deferral_text(stage, row):
    """A deferral row's reason as the deferral lines and wait reasons show it.

    Job 086 (D44): THE FIRST CAUSE LEADS. A refused conclude of the attempt whose
    provider failed says so first, so a later refusal of the same ending (the
    preparation bound, in the field) never stands in its place."""
    provider = _provider_deferral(stage, row)
    if provider:
        return provider
    message = _status_text(row.get("message"))
    if row.get("act") != "conclude" or not stage.get("attempt_id") or row.get("attempt_id") != stage.get("attempt_id"):
        return message
    lead = _provider_failure_text(stage)
    return lead + "; " + message if lead else message


def outstanding_refusals(stage):
    """The published outstanding reasons this stage's CURRENT attempt's owed
    acts did not happen (W197661's deferral axis), as bounded sentences.

    Only a row that is `outstanding` and bound to the current attempt speaks:
    a retained historical refusal, another attempt's row or a damaged shape
    explains nothing about this attempt. The message is the other layer's own
    recorded refusal, quoted within the same bounds every other foreign
    sentence here honors.
    """
    stage = _mapping(stage)
    attempt = stage.get("attempt_id")
    if type(attempt) is not str or not attempt:
        return []
    sentences = []
    for row in _rows(stage.get("deferral")):
        if row.get("outstanding") is not True or row.get("attempt_id") != attempt:
            continue
        act, message = row.get("act"), row.get("message")
        if type(act) is not str or not act or type(message) is not str or not message:
            continue
        provider = _provider_deferral(stage, row)
        if provider:
            sentences.append(provider)
            continue
        text = "".join(ch if ch.isprintable() else " " for ch in message[:512])
        if row.get("category") == "held" and act == "conclude":
            # 02K: A HELD ENDING IS THE STAGE'S BLOCKER, named as one: the
            # attempt finished and its ending refused to settle, for this
            # recorded category/code and detail. Its sentence keeps this
            # prefix (`held_ending`); `first_cause_reason` leads it.
            sentences.append("ending held (" + _status_text(row.get("code")) + "): " + text)
            continue
        # Job 086 (D44): THE FIRST CAUSE LEADS. A refused conclude of an attempt
        # whose provider failed says so first, so a later refusal of the same
        # ending (the preparation bound, in the field) never stands in its place.
        lead = _provider_failure_text(stage) if act == "conclude" else ""
        sentences.append((lead + "; " if lead else "") + _status_text(act) + " refused: " + text)
    return sentences


# The deferral axis's name for "the runtime could not be asked about" (`job_manager.manager.REFRESH_ACT`).
REFRESH_ACT = "refresh"


def refresh_exits(stage):
    """05L-D round 3: THE EXITS OF AN INTEGRATION START'S OUTSTANDING REASON, FROM DATA: `[{label, command, text}]`.

    09A: and of every other outstanding reason of the current attempt that journalled its exits (a refused
    conclude names its cancel and replace commands); `projection` publishes exits only for such a row.

    The reason is the reconciler's own refusal (a legacy start, a foreign
    holder of the start's name, an engine that did not answer). Its commands
    are published as the row's `exits`: each an argv the refusal itself
    carried and the manager journalled whole. NOTHING IS READ OUT OF THE
    REASON'S PROSE: a backtick, a quote or an engine's own words inside a
    message can never become a command here, and a reason cut by its store's
    bound loses no command. `command` is the argv joined by the shell's own
    quoting rule, through the verbatim command renderer (`_command_text`), or
    None when the exit names none; `text` and `label` are prose, escaped.
    """
    stage = _mapping(stage)
    attempt, exits = stage.get("attempt_id"), []
    for row in _rows(stage.get("deferral")):
        if row.get("outstanding") is not True or row.get("attempt_id") != attempt:
            continue
        shown_exits(row.get("exits"), exits)
    return exits


def shown_exits(held, exits=None):
    """Round 6 (05R, 05L-D): THE ONE STATUS READER OF A LIST OF EXITS, whoever raised them.

    An integration start's outstanding reason (`refresh_exits`) and a
    temp-space failure's exit (`temp_space_exits`) are the same structure
    built by the same constructor (`integration_retirement._exit`:
    `{label, command, text}` and `fill`, `command` an argv), so they are read
    here by the same rule and printed by `exit_facts`: the argv joined by the
    shell's own quoting, through the verbatim command renderer, or None when
    the exit names no command. Appends to `exits` (each distinct exit once)
    and answers it."""
    exits = [] if exits is None else exits
    for one in (held if type(held) is list else []):
        if not isinstance(one, dict):
            continue
        command = exit_command_text(one.get("command"))
        shown = dict(label=_status_text(one.get("label")), command=command, text=_status_text(one.get("text")))
        fill = one.get("fill")
        if type(fill) is list and fill and all(type(word) is str for word in fill):
            shown["fill"] = [_status_text(word) for word in fill]
        if shown not in exits:
            exits.append(shown)
    return exits


def command_fact(command, fill=None):
    """THE ONE fact line of a printed command: a template (`fill`, its words to replace) under its template label,
    else the line that runs exactly as shown."""
    return (template_label(fill) if fill else COMMAND_FACT) + command


def exit_facts(shown):
    """What a reader prints for `shown_exits`: each exit's prose, then its command VERBATIM on its own line."""
    facts = []
    for one in shown:
        facts.append("Exit (" + one["label"] + "): " + one["text"])
        if one["command"]:
            facts.append(command_fact(one["command"], one.get("fill")))
    return facts


def refresh_commands(stage):
    """Every command of `refresh_exits` that runs as shown, verbatim, in order (a template is not one)."""
    return [one["command"] for one in refresh_exits(stage) if one["command"] and not one.get("fill")]


def refresh_facts(stage):
    """What a reader prints for `refresh_exits`: each exit's prose, then its command VERBATIM on its own line."""
    return exit_facts(refresh_exits(stage))


_IMPOSSIBLE_SHORT = {"provider-diversity": "no other-provider worker",
                     "profile": "no worker has the frozen profile",
                     "independence": "no independent worker",
                     "nominated-provider": "nominated provider has no worker",
                     "answer-destination": "addressed reviewer not eligible",
                     "bound-worker": "bound worker left the pool",
                     "closed-workers": "eligible workers closed",
                     "retired-workers": "eligible workers retired",
                     "locked-worker": "bound worker locked",
                     "locked-workers": "eligible workers locked",
                     "temp-space": "worker temp space is short"}


def admission_impossible(stage, phase=None):
    """05B: the projection's typed `admission_impossible` for a still-ready phase, or None."""
    found = _mapping(stage.get("admission_impossible"))
    state = (phase or {}).get("state", stage.get("state"))
    if state != "queued" or found.get("state") != "DECISION" or type(found.get("cause")) is not str:
        return None
    return found


def impossible_reason(impossible):
    advice = impossible.get("advice")
    return ("Cannot be admitted as frozen: " + _status_text(impossible.get("cause")) + "; it will never be admitted until the owner decides"
            + ("; " + advice if type(advice) is str and advice else ""))


def temp_space_enforcement_lines(enforced, failed):
    """05J round 7: what the manager's enforcement journal says of one
    attempt, one fact per line: measurements it could not take yet, a stop
    it ordered and has not seen confirmed, and bytes the emptying of its
    scratch at settlement could not remove -- which are never shown as
    reclaimed."""
    enforced, lines = _mapping(enforced), []
    if not enforced:
        return lines
    polls = enforced.get("unmeasured")
    if type(polls) is int and polls and not failed:
        lines.append(f"Temp space: UNRESOLVED; {polls} of 3 consecutive measurements could not be taken. Nothing "
                     f"is started or published for this attempt until the manager measures it (no command is "
                     f"needed; the third failure ends the attempt)")
    stop = _mapping(enforced.get("stop"))
    if stop.get("intended") and not stop.get("confirmed") and enforced.get("final") is None:
        lines.append("Temp space: stop of runtime " + _status_text(stop.get("intended")) + " ordered by the manager; "
                     # Round 9 (A2, rule W): status reads only the journal, so it never asserts a refusal it cannot know.
                     + ("the engine accepted the order" if stop.get("accepted") else "whether the engine accepted the order is not recorded in the Job store yet (an answer the store could not take is kept by the manager and recorded on its next read)")
                     + "; not confirmed stopped yet (the serving read asks again)")
    if enforced.get("remainder"):
        lines.append(_temp_space_remainder_line("this attempt's scratch", enforced))
    # Round 8: and EVERY OTHER open remainder -- an earlier attempt of this
    # stage, or an attempt no stage owns (a judgment, an analysis).
    for one in enforced.get("remainders") or ():
        one = _mapping(one)
        lines.append(_temp_space_remainder_line(
            ("earlier attempt " if one.get("of") == "earlier" else "attempt ") + _status_text(one.get("attempt_id"))
            + ("'s scratch" if one.get("of") == "earlier" else "'s scratch (not this stage's attempt)"), one))
    return lines


def temp_space_unattached_lines(document):
    """05J round 9 (A7): the open remainders a status document carries at
    its top level (`temp_space_remainders`: no selected stage carries them),
    one actionable line each, printed before the Job list."""
    return [_temp_space_remainder_line("attempt " + _status_text(one.get("attempt_id")) + "'s scratch (no selected Job)", one)
            for one in map(_mapping, _rows(_mapping(document).get("temp_space_remainders")))]


def temp_space_unstarted_lines(document):
    """05S (review r5 finding 3): the refused recoveries of never-started
    attempts a status document carries at its top level
    (`temp_space_unstarted`), one line each, printed before the Job list:
    which attempt, the bytes its reservation still holds (or that they are
    already released while its ending is not complete), why the manager set
    out to end it, why that was refused NOW, and -- explicitly -- that no
    command exists and the manager repeats the recovery itself."""
    lines = []
    for one in map(_mapping, _rows(_mapping(document).get("temp_space_unstarted"))):
        held, released = one.get("bytes"), one.get("released") is True
        lines.append("Temp space: attempt " + _status_text(one.get("attempt_id")) + " is not recorded as started and "
                     + ("its ending is not complete" if released else
                        "still holds " + (f"its {held}-byte reservation" if type(held) is int else "its reservation"))
                     + "; the manager's recovery " + ("" if one.get("reason") is None else "(" + _status_text(one.get("reason")) + ") ")
                     + "was refused: "
                     + _status_text(one.get("why")) + _unattributed_text(one.get("unattributed"))
                     + (". Its reservation is already released (a settled attempt can have no writer). "
                        if released else ". NOT released: the reservation stays held and counted. ")
                     + "No supported command ends a never-started attempt or releases its reservation; "
                       "the manager repeats this recovery on its next tick and after a restart")
    return lines


def _unattributed_text(unattributed):
    """05S round 4 (T2): every retained dispatch nobody could identify, each
    with its path and its own cause, as the tail of the cause of a held
    reservation they are NOT attributed to. '' when there is none."""
    found = [one for one in map(_mapping, _rows(unattributed))]
    if not found:
        return ""
    return (" -- the %d unidentified dispatch%s, attributed to no attempt: " % (len(found), "" if len(found) == 1 else "es")
            + "; ".join("[%d] %s: %s" % (at, _status_text(one.get("place")), _status_text(one.get("cause"))) for at, one in enumerate(found, 1)))


def temp_space_notices(document):
    """05S round 3 (S3): every top-level temp-space notice of a status
    document, for a reader with a BOUNDED area (the TUI's list), each as
    {"kind" (`remainder` or `unstarted`), "whole" (the complete line `job
    status` and the detached viewer print), "brief" (the same notice with
    what tells it from its neighbours FIRST: which attempt, in a short form
    of its id, whether the ledger still counts its reservation (`held`) or
    records it closed with the ending owed, and the current cause)}. A brief
    may be cut by its reader; it is never the only place its notice is
    printed (`whole`)."""
    held = _mapping(document)
    found = [{"kind": "remainder", "whole": line, "brief": line[len("Temp space: "):] if line.startswith("Temp space: ") else line}
             for line in temp_space_unattached_lines(held)]
    rows = [one for one in map(_mapping, _rows(held.get("temp_space_unstarted")))]
    for one, line in zip(rows, temp_space_unstarted_lines(held)):
        attempt = _status_text(one.get("attempt_id"))
        kind, _dash, rest = attempt.partition("-")
        short = attempt if len(rest) <= 12 else kind + "-" + rest[:12] + "…"
        found.append({"kind": "unstarted", "whole": line,
                      "brief": short + (" released, ending owed" if one.get("released") is True else " held")
                      + "; refused: " + _status_text(one.get("why")) + _unattributed_text(one.get("unattributed"))})
    return found


def _temp_space_remainder_line(whose, held):
    """One open remainder, as the one line an operator can act on: what is
    left, THE DIRECTORY IT IS IN (absolute, as the manager derives it), the
    reason it is still there NOW, and that it is not reclaimed."""
    kept, why, scratch = held.get("retained"), held.get("why"), held.get("scratch")
    place = _status_text(scratch) if type(scratch) is str and scratch else None
    return ("Temp space: " + ("entries that occupy no bytes remain" if kept == 0 and type(kept) is int
                              else f"{kept} bytes remain" if type(kept) is int else "an unmeasured amount remains")
            + f" in {whose}" + (f", {place}," if place else "") + " after settlement: emptying it did not finish"
            + (" (" + _status_text(why) + ")" if type(why) is str and why else "")
            + ". NOT reclaimed: its reservation stays held and counted, and the manager empties that directory "
              "again on its next ticks and after a restart. No Baton command removes what is left; if this "
              "persists, remove the contents of "
            + (place if place else "that attempt's scratch directory under the instance's workspace storage")
            + " by hand, and the manager records it empty on its next tick")


def temp_space_remedy_lines(remedies, label):
    """05J: each manager-generated remedy as its own verbatim command fact,
    or the one explicit line that none exists."""
    shown = [one for one in (_command_text(each) for each in (remedies if type(remedies) is list else [])) if one]
    if not shown:
        return [label + ": none; no supported command changes this"]
    return [label + ":"] + [COMMAND_FACT + one for one in shown]


def impossible_commands(impossible, job):
    """The scheduler's fix spellings with this Run's Job and Run substituted, one
    entry per alternative. A concrete command (02Y) is shown verbatim; a 05B
    template keeps its placeholders."""
    work = shlex.quote(str(run_work_id(job) or "<job>"))
    run = shlex.quote(str(job.get("job_id", "<run>")))
    fixes = []
    for fix in (impossible.get("fixes") if type(impossible.get("fixes")) is list else []):
        shown = _command_text(fix)
        if shown is None:
            continue
        fixes.append(shown if impossible.get("alternatives") else shown.replace("<job>", work).replace("<run>", run))
    return fixes


def deferral_lines(stage):
    """Outstanding acts, including older episodes still owing settlement.

    Retained settled rows are history, not current reasons. An unreadable axis
    remains visible. No free-text message determines a state or owner action.
    """
    lines = []
    for row in _rows(stage.get("deferral")):
        if row.get("outstanding") is not True:
            if row.get("code") == "unreadable":
                lines.append("Deferrals unavailable: " + _status_text(row.get("message")))
            continue
        lines.append("Deferral: " + _status_text(row.get("act")) + ": " + _deferral_text(stage, row)
                     + " [attempt " + _status_text(row.get("attempt_id")) + "; episode " + str(row.get("episode")) + "]")
    return lines


def index_reason(observed):
    """A bounded one-line reason; full messages and commands stay in detail."""
    reasons = observed.get("wait_reasons", [])
    if observed.get("headline") == HOST and reasons and str(observed.get("progress", "")).startswith("host/"):
        # 05N (owner 2026-12-16): a MANUAL host Run's row drops ONLY the open
        # phase's name ("implementation (host)"), which its host/<phase>
        # column already says; the latest host note after it stays. A finished
        # outcome or a planned-phase summary is not a duplicate and stays.
        name, mark, rest = reasons[0].partition(" (host)")
        first = rest[len(" · "):] if mark and not any(one in name for one in ";·") and rest[:3] in ("", " · ") else reasons[0]
        reasons = ([first] if first else []) + reasons[1:]
    if not reasons and observed.get("headline") == UNKNOWN.upper():
        # 007: an UNKNOWN row says why, the explanation FIRST and then the phase, so truncation keeps the explanation.
        reasons = [("claimed by own offer, admit receipt " + admit_receipt_word(phase["live_attempt"]) if _mapping(phase.get("live_attempt")).get("claim_held")
                    else "admission evidence missing") + " · " + _status_text(phase["stage_id"])
                   for phase in observed.get("phases", ()) if missing_admission(phase)] or (
            [observed["headline_reason"]] if observed.get("headline_reason") else [])
    if not reasons and observed.get("headline") == INTEGRATE:
        # 0AM (owner 2026-12-24): the status word is compact; its detail -- the accepted candidate and the command that
        # writes its diff -- is the row's reason as the model gives it, uncut; the view's sub-row fits it to the width (0AF).
        return "" if observed.get("closed_settled") else _status_text(observed.get("headline_reason"))
    if not reasons or observed.get("closed_settled"):
        return ""
    text = reasons[0]
    row = dict((one[0], one[1]) for one in observed.get("bound_waits", ()))
    if text in row:
        # 095: a phase waiting for its bound worker names the worker and the Job and phase holding it; the time is
        # in Details and `job status`. The row wraps rather than cut it.
        return row[text]
    if text in observed.get("exit_holds", ()):
        # 0AN: an exited agent's sentence is short and whole; the row wraps rather than cut it.
        return text
    return text if len(text) <= 48 else text[:47] + "…"


HANDOFF = "HANDOFF"


def exit_instants(document):
    """0AN: attempt id -> the recorded instant its agent's exit was first observed, from the snapshot's live
    allocations (`execution_entry_instants`, `exited_since`). An attempt with no live allocation or no
    recorded row is absent: its exit's age is unknown, never guessed."""
    held = _mapping(_mapping(document).get("admission_control"))
    return {row["assignment_id"]: row["exited_since"]
            for worker in _rows(held.get("workers")) for row in _rows(worker.get("allocations"))
            if type(row.get("assignment_id")) is str and type(row.get("exited_since")) is str}


def admitted_holds(job, phases, exits, observed_at):
    """`(word, sentence, exited)` for each admitted phase's hold, in phase order: a frozen review's (BLOCKED),
    else its agent's observed exit (`exit_hold`, `exited` True). The headline and the row's sub-row both read
    this one selection."""
    holds = []
    for stage, phase in zip(_rows(_mapping(job).get("stages")), phases):
        if phase["admission"] != "admitted":
            continue
        sentence = held_review(stage, phase["state"])
        if sentence:
            holds.append(("BLOCKED", sentence, False))
            continue
        word, sentence = exit_hold(stage, job, _mapping(exits).get(stage.get("attempt_id")), observed_at)
        if sentence:
            holds.append((word, sentence, True))
    return holds


def exit_hold(stage, job=None, exited_at=None, observed_at=None):
    """W306793 (00E), 0AN (owner 2026-12-24): `(word, sentence)` for a phase whose agent's observed exit a
    stale running word cannot override, or `("", "")`.

    A recorded outstanding refusal of the owed act is BLOCKED, naming it. With none it is HANDOFF, always --
    a HANDOFF that stays is itself the alarm, no timer turns it into another word -- naming the phase and
    how long ago the agent exited (`_elapsed` from the exit's recorded instant to the snapshot's one instant),
    which is left out when either is not known.
    """
    stage = _mapping(stage)
    if stage.get("state") not in _EXIT_STALE_STATES or not observed_agent_exit(stage):
        return "", ""
    refused = outstanding_refusals(stage)
    if refused:
        return "BLOCKED", _status_text(stage.get("stage_id")) + ": agent exit observed; " + "; ".join(refused)
    seconds = _elapsed(exited_at, None, observed_at)
    ago = "" if seconds is None else " " + str(int(seconds) // 60) + " min ago"
    return HANDOFF, phase_name(stage, job)["name"] + ": agent exited" + ago + "; recording its hand-in"


LEGACY_REMOVAL = "Stopped — runtime removed by settlement. Original ending unknown."


def declared_removal(stage, attempt=None):
    """W386766: the published settlement-removal record of this stage's CURRENT attempt, or None.

    It may be only a DECLARATION (review 2026-11-28T06-17-31Z R2): see `settled_removal` for a confirmed one.
    `terminal` is None when the product recorded no ending before the removal (a legacy removal, or nothing
    attempt-bound was readable); otherwise it holds the facts retained from the attempt's own exchange.
    W102482: an explicit `attempt` reads the record only when it names that attempt;
    a non-current attempt's record is the one the producer retained for it in
    `attempt_cause_history`, never the current attempt's slot.
    """
    attempt = _mapping(stage).get("attempt_id") if attempt is None else attempt
    if type(attempt) is not str or not attempt:
        return None
    removal = _mapping(stage).get("removal")
    if _mapping(removal).get("attempt_id") != attempt:
        removal = _attempt_record(stage, attempt).get("removal")
    if type(removal) is not dict or removal.get("attempt_id") != attempt:
        return None
    if type(removal.get("reason")) is not str or not removal["reason"]:
        return None
    terminal = removal.get("terminal")
    if terminal is not None and (type(terminal) is not dict or type(terminal.get("ending")) is not str):
        return None
    return removal


def settled_removal(stage):
    """A CONFIRMED settlement removal, or None: the producer's `removed` is true and the published runtime is
    `destroyed`. Only this one may be read as "Runtime removed by settlement"."""
    removal = declared_removal(stage)
    runtime = _mapping(_mapping(stage).get("runtime"))
    if removal is None or removal.get("removed") is not True or runtime.get("execution_runtime") != "destroyed":
        return None
    return removal


def _unconfirmed_removal(stage):
    """A declared removal not yet confirmed, in this view's words, or ""; the recorded state is shown as read."""
    removal = declared_removal(stage)
    if removal is None or settled_removal(stage) is not None:
        return ""
    runtime = _mapping(_mapping(stage).get("runtime"))

    def recorded(name):
        # The published runtime first: it is the attempt's current record. The removal's copy answers only a
        # member the runtime publication does not carry (`cleanup`).
        value = runtime.get(name) if type(runtime.get(name)) is str and runtime.get(name) else removal.get(name)
        return _status_text(value) if type(value) is str and value else UNKNOWN
    return ("settlement removal declared, not confirmed: runtime " + recorded("execution_runtime")
            + ", cleanup " + recorded("cleanup"))


def _removal_ending(terminal):
    """The retained ending in this view's words: only what the terminal recorded."""
    ending, fault = terminal.get("ending"), terminal.get("fault_code")
    if ending == "faulted":
        text = fault + " fault" if fault in _STATUS_FAULT_CODES else "fault, cause unknown"
        adapter = _mapping(terminal.get("adapter_failure"))
        if fault == "agent" and adapter.get("component") == "role-adapter" and adapter.get("code") in _STATUS_ADAPTER_CODES:
            text = "agent fault; " + adapter["code"]
    elif ending == "answered":
        text = "answered " + (_status_text(terminal["disposition"]) if type(terminal.get("disposition")) is str else "with no disposition")
    else:
        text = "ending " + _status_text(ending)
    answered = [one for one in terminal.get("answered") or [] if type(one) is str and one] if type(terminal.get("answered")) is list else []
    if answered:
        text += " after " + ", ".join(_status_text(one) for one in answered)
    if terminal.get("manifest_digest") is None:
        text += " (no manifest)"
    return text


def removal_sentence(stage):
    """W386766 (owner wording): the row's account of a settlement removal, or None."""
    removal = settled_removal(stage)
    if removal is None:
        return None
    if removal["terminal"] is None:
        return LEGACY_REMOVAL
    return ("Stopped — " + _removal_ending(removal["terminal"]) + ". Runtime removed by settlement: "
            + json.dumps(removal["reason"], ensure_ascii=True) + ".")


def git_turn_range(stage):
    diagnostic = _diagnostic(stage, stage.get("attempt_id"))
    history = _mapping(_mapping(diagnostic.get("worker_declaration")).get("git_range"))
    keys = ("entry", "provider", "head")
    if all(isinstance(history.get(k), str) and len(history[k]) in (40, 64)
           and all(c in "0123456789abcdef" for c in history[k]) for k in keys):
        return {k: history[k] for k in keys}
    return None


def recorded_worker_fault(stage, sentence, attempt=None):
    attempt = stage.get("attempt_id") if attempt is None else attempt
    if type(attempt) is not str or not attempt:
        return None
    diagnostic = _diagnostic(stage, attempt)
    detail = diagnostic.get("worker_fault") if diagnostic.get("unavailable") is not True else None
    runtime_id = _mapping(_mapping(diagnostic.get("execution")).get("runtime_id"))
    # W102482 P2: a recorded fault is held against ITS OWN attempt's runtime.
    # The stage's `runtime` member names the CURRENT attempt's runtime, so
    # comparing an older attempt's fault with it dropped every retained fault
    # whose attempt ran in a different container -- which is all of them.
    own = (_mapping(stage.get("runtime")).get("runtime_id")
           if attempt == stage.get("attempt_id")
           else _attempt_record(stage, attempt).get("runtime_id"))
    if runtime_id.get("known") is True and runtime_id.get("value") != own:
        detail = None
    if detail is None:
        removal = declared_removal(stage, attempt)
        terminal = _mapping(_mapping(removal).get("terminal"))
        detail = terminal.get("fault_detail") if terminal.get("ending") == "faulted" else None
        if type(detail) is dict and detail.get("fault_code") != terminal.get("fault_code"):
            detail = None
    if detail is None:
        exchange = _mapping(stage.get("exchange"))
        terminal = _mapping(exchange.get("terminal"))
        detail = exchange.get("fault_detail") if exchange.get("state") == "faulted" and terminal.get("ending") == "faulted" else None
        if type(detail) is dict and detail.get("fault_code") != terminal.get("fault_code"):
            detail = None
    return sentence(detail, attempt)


def preparation_refusal(stage):
    """Work 030: the exact attempt's recorded refusal before its runtime started, in this view's words, or None.

    Read from the attempt's own failure-cause document: a recorded preparation
    failure with no failed start, which is the runtime owner's positive
    never-started ending. Absent or unknown members answer None.
    """
    diagnostic = _diagnostic(stage, stage.get("attempt_id"))
    if _declared_fact(diagnostic, "preparation_failure_recorded") is not True or _declared_fact(diagnostic, "start_failure_recorded") is not False:
        return None
    pair = "/".join(_status_text(one) for one in (_declared_fact(diagnostic, "preparation_failure_category"),
                                                   _declared_fact(diagnostic, "preparation_failure_code")) if type(one) is str)
    message = _declared_fact(diagnostic, "preparation_failure_message")
    return ("preparation refused before the runtime started" + (" (" + pair + ")" if pair else "")
            + (": " + _status_text(message) if type(message) is str and message else ""))


def _recorded_cause(stage):
    """08W r2: the current attempt's recorded failure the other reason rules do not word -- its runtime start
    recorded failed, or the manager's temp-space failure -- as one sentence, or ""."""
    causes = []
    if _declared_fact(_diagnostic(stage, stage.get("attempt_id")), "start_failure_recorded") is True:
        causes.append("runtime start failed")
    failed = _mapping(stage.get("temp_space_failure"))
    if failed:
        causes.append("temp space FAILED (capacity, " + _status_text(failed.get("source")) + "): " + _status_text(failed.get("detail")))
    return "; ".join(causes)


def _reason(stage, state):
    # W386766 R2: an interrupted removal keeps the ordinary account of the attempt and says where it stopped.
    reason, pending = _ordinary_reason(stage, state), _unconfirmed_removal(stage)
    return reason + ("; " if reason else "") + pending if pending else reason


def _ordinary_reason(stage, state):
    if state == "correcting":
        return "Recorded correction ending; awaiting successor attempt."
    if state == UNKNOWN and stage.get("ending_unrecorded") is True:
        # 08W: a current attempt read exceptional with no failure recorded (`_display_stage`).
        return ("no failure is recorded: this attempt's ending is not recorded yet (runtime "
                + _recorded_runtime_word(stage) + ")")
    result = _mapping(stage.get("result"))
    if state == "exceptional" and result.get("reason"):
        return "phase failed: " + _status_text(result["reason"])
    diagnostic = _diagnostic(stage, stage.get("attempt_id"))
    report = (review_report_sentence(_mapping(diagnostic.get("worker_declaration")).get("review_report"))
              if frozen_kind_is(stage, "review") and state == "answering" else "")
    hold = _owner_hold(stage)
    if hold:
        # Kept work before the action, so a width-truncated row keeps the patch path longest.
        return "held: " + hold + _kept_work_text(stage) + "; " + _hold_action(stage) + ("; " + report if report else "")
    if report:
        return report
    if frozen_kind_is(stage, "review") and state == "answering" and _declared_fact(
            _mapping(diagnostic.get("worker_declaration")), "review_report") == "not-read":
        declared = _declared_ending(stage)
        if declared:
            return declared
    if state in _EXIT_STALE_STATES and observed_agent_exit(stage):
        # W306793 (00E): the exit is the fact, and the recorded outstanding
        # refusal -- when one is published -- is what happens next.
        refused = outstanding_refusals(stage)
        return "agent exit observed; " + ("; ".join(refused) if refused
                                          else "this phase has not ended")
    if (state in _EXIT_STALE_STATES and type(stage.get("attempt_id")) is str
            and stage["attempt_id"] and not confirmed_running(stage)):
        # W306793 (00E review R4): no positive running evidence and no
        # observed exit; the recorded axis is reported as read.
        return "agent not confirmed running; runtime " + _recorded_runtime_word(stage)
    if state == "exceptional" and removal_sentence(stage) is not None:
        return removal_sentence(stage)
    if state == "exceptional" and preparation_refusal(stage) is not None:
        return "failed: " + preparation_refusal(stage) + "; the line is unchanged"
    if state == "exceptional" and _recorded_cause(stage):
        # 08W r2: a recorded start or temp-space failure is the reason, and (through `_failure_evidence`) the
        # same fact that classifies the attempt FAILED.
        return _recorded_cause(stage)
    if state == "exceptional":
        exchange = stage.get("exchange")
        terminal = exchange.get("terminal") if type(exchange) is dict else None
        fault = terminal.get("fault_code") if type(terminal) is dict and terminal.get("ending") == "faulted" else None
        # W385424: THE WORKER'S DECLARATION REPLACES `cause unknown` AND
        # NOTHING ELSE. A recorded fault code and a role-adapter failure are
        # facts other owners established about this ending; they keep their
        # place and the declaration is reported after them.
        declared = _declared_ending(stage)
        detail = fault + " fault; " if fault in _STATUS_FAULT_CODES else ""
        detail = detail + (declared if declared is not None else "cause unknown")
        adapter = terminal.get("adapter_failure") if type(terminal) is dict else None
        if fault == "agent" and type(adapter) is dict and adapter.get("component") == "role-adapter" and adapter.get("code") in _STATUS_ADAPTER_CODES:
            detail = "agent fault; " + adapter["code"] + ("" if declared is None else "; " + declared)
        return "failed: stage ended exceptionally; " + detail + _kept_work_text(stage)
    if state in OPERATOR_ACTION_STATES:
        return "operator action: changes requested"
    gates = stage.get("gates")
    closed = [one for one in gates if isinstance(one, dict) and one.get("open") is False] if type(gates) is list else []
    if closed:
        named = ", ".join(_gate_text(one) for one in closed[:3])
        more = "" if len(closed) <= 3 else " and " + str(len(closed) - 3) + " more"
        return "held: waiting on " + named + more
    if state == "blocked":
        return "held: blocker unknown"
    return ""


def reported_operation(stage):
    exchange = stage.get("exchange")
    states = exchange.get("states") if type(exchange) is dict else None
    if type(states) is not list:
        return UNKNOWN
    reported = [one for one in states if type(one) is dict and one.get("operation") in ("describe", "work") and one.get("state") in ("dispatched", "answered", "faulted")]
    if not reported:
        return UNKNOWN
    # Report the ordered operation facts, not a guessed current provider tool.
    return ", ".join(one["operation"] + " " + one["state"] for one in reported) + " (reported; attempt association unverified)"


stage_view = _stage_line
job_outcome = _job_outcome


# A1: evidence belongs to an episode/attempt pair, never to a phase by proximity.
def _mapping(value):
    return value if type(value) is dict else {}


def _rows(value):
    return [row for row in value if type(row) is dict] if type(value) is list else []


def _attempt_record(stage, attempt):
    """W102482 (00A): the published retained-cause record of ONE attempt.

    `attempt_cause_history` is where the producer keeps every NON-CURRENT
    attempt's retained `diagnostics` and `removal` beside that attempt's own
    `runtime_id`; the current attempt's travel in their own stage members.
    """
    return next((row for row in _rows(_mapping(stage).get("attempt_cause_history"))
                 if row.get("attempt_id") == attempt), {})


def _diagnostic(stage, attempt):
    if type(attempt) is not str or not attempt:
        return {}
    diagnostic = _mapping(stage.get("attempt_diagnostics"))
    if diagnostic.get("attempt_id") != attempt:
        diagnostic = _mapping(_attempt_record(stage, attempt).get("diagnostics"))
    if diagnostic.get("attempt_id") != attempt or diagnostic.get("schema") != "baton.v12.attempt-failure-cause/1":
        return {}
    return diagnostic


def _stop_word(target, diagnostic):
    state = target.get("state")
    if state == "ceased":
        return "stopped"
    if state == "fenced-unstarted":
        return "cancelled before start"
    cause = _mapping(diagnostic.get("cause"))
    if _declared_fact(cause, "outcome") in ("ceased-absent", "ceased-quiescent", "held-attachment-unresolved"):
        return "stopped"
    if state in ("pending", "awaiting-offer-lapse", "ordered", "order-failed", "ending-in-progress", "held-unknown"):
        return "stopping (" + state + ")"
    return ""


def _session_of(stage, attempt):
    """Job 05K: one attempt's published resume label, or {}."""
    return next((row for row in _rows(_mapping(stage).get("provider_sessions"))
                 if row.get("attempt_id") == attempt), {})


def _live_session_text(stage):
    attempt = _mapping(stage).get("attempt_id")
    return provider_session_text(_session_of(stage, attempt)) if type(attempt) is str and attempt else None


def missing_admission(phase):
    """007: a non-terminal phase reported past admission with no published admission fact (its row says
    `unknown (reported state: S) · admission unknown`)."""
    return (phase.get("admission") == UNKNOWN and phase.get("state") not in TERMINAL_STATES
            and str(phase.get("execution_position")).startswith("unknown (reported state:"))


def admit_receipt_word(live):
    """007: what this snapshot says of the live attempt's admit receipt beside its claim: `absent` only when
    it has none; `refused` for a refused one; otherwise `unsuccessful` (present, not committed)."""
    admits = [one for one in _rows(_mapping(live).get("receipts")) if one.get("act") == "admit"]
    if not admits:
        return "absent"
    return "refused" if any(one.get("state") == "refused" for one in admits) else "unsuccessful"


def claim_admits(stage, rows, canonical):
    """007 RULE 1: whether the stage's published `claim` is evidence that its current episode was admitted.

    Only when ALL hold: the snapshot is canonical; exactly one episode row names the stage's current
    episode and attempt, and no other row names either (contradictory or duplicate rows are ambiguous
    history, never evidence); it is the only open row in the stage's whole episode history; that row is open (`ended_state` and `ended_at` present and null); and the
    stage's `offer_id`, the claim's `offer_id` and that row's `offer_id` are one non-empty identity.
    The viewer reports it as a detail fact and an index reason; it does not change the headline."""
    stage, claim = _mapping(stage), _mapping(_mapping(stage).get("claim"))
    number, identity = stage.get("episode"), stage.get("attempt_id")
    if canonical is not True or type(number) is not int or number <= 0 or type(identity) is not str or not identity:
        return False
    rows = _rows(rows)
    named = [row for row in rows if row.get("episode") == number or row.get("attempt_id") == identity]
    # A stage has at most one open episode (`episodes.py` `live_episode`); a row not stated ended counts as open.
    opened = [row for row in rows if row.get("ended_state") is None]
    if len(named) != 1 or len(opened) != 1 or opened[0] is not named[0]:
        return False
    row = named[0]
    offer = row.get("offer_id")
    return (type(row.get("episode")) is int and row["episode"] == number and row.get("attempt_id") == identity
            and "ended_state" in row and row["ended_state"] is None and "ended_at" in row and row["ended_at"] is None
            and type(claim.get("episode")) is int and claim["episode"] == number and claim.get("attempt_id") == identity
            and type(offer) is str and bool(offer) and stage.get("offer_id") == offer and claim.get("offer_id") == offer)


def _attempts(stage, job, *, canonical=False):
    attempts = []
    # 007: the Worker Manager's claim of the current episode by its own offer (RULE 1); a fact, not admission.
    held_claim = claim_admits(stage, stage.get("episodes"), canonical)
    live = None
    allocations = _rows(stage.get("allocations")) + [_mapping(stage.get("allocation"))]
    target_stage = stage.get("stage_id")
    cancellation = _mapping(job).get("cancellation")
    if _mapping(job).get("mode") == "MANUAL":
        execution = stage.get("execution_job_id")
        target_stage = execution + "/research" if type(execution) is str and execution and stage.get("kind") == "research" else None
        cancellation = stage.get("execution_cancellation")
    targets = _rows(_mapping(cancellation).get("targets")) if target_stage else []
    for row in _rows(stage.get("episodes")):
        number, identity = row.get("episode"), row.get("attempt_id")
        valid = type(number) is int and number > 0 and type(identity) is str and bool(identity)
        current = valid and type(stage.get("episode")) is int and number == stage.get("episode") and identity == stage.get("attempt_id")
        allocation = next((one for one in allocations if valid and type(one.get("episode")) is int and one.get("episode") == number and one.get("assignment_id") == identity), {})
        target = next((one for one in targets if valid and one.get("stage_id") == target_stage and type(one.get("episode")) is int and one.get("episode") == number and one.get("attempt_id") == identity), {})
        receipts = [one for one in _rows(stage.get("receipts")) if current and type(one.get("episode")) is int and one.get("episode") == number]
        offered = any(one.get("act") == "admit" and one.get("state") in ("performed", "adopted") and _mapping(one.get("detail")).get("canonical_state") == "committed" for one in receipts)
        claimed = any(one.get("act") == "claim" and _mapping(_mapping(one.get("detail")).get("result")).get("state") == "claimed" for one in receipts)
        admission = "admitted" if allocation or offered or claimed else UNKNOWN
        if target.get("state") == "retired-before-admission":
            admission = "not admitted"
        attempt = {"episode": number, "attempt_id": identity, "admission": admission,
                   "live": current, "allocation": allocation, "receipts": receipts,
                   "offered": offered, "claim_held": current and held_claim, "ending": row.get("ended_state"), "ended_at": row.get("ended_at"),
                   "stop": _stop_word(target, _diagnostic(stage, identity) if current else {})}
        # 05Q (review r2): an earlier attempt's own tier record (its tier
        # scale, model@level and level basis), as the projection kept it.
        tiered = attempt_tier_text(stage.get("attempt_tier") if current else
                                   _mapping(stage.get("attempt_tiers")).get(identity) if valid else None)
        if tiered:
            attempt["tier"] = tiered
        cursor = _mapping(_mapping(stage.get("inbox_delivery")).get("attempts")).get(identity) if valid else None
        if type(cursor) is int and 0 <= cursor < 2**63:
            attempt["inbox_delivery"] = cursor
        refused = _mapping(_mapping(stage.get("inbox_delivery")).get("refused")).get(identity) if valid else None
        if type(refused) is str and refused:
            attempt["inbox_refused"] = _status_text(refused[:512])
        context = provider_session_text(_session_of(stage, identity)) if valid else None
        if context:
            attempt["context"] = context
        attempts.append(attempt)
        if current:
            live = attempt
    return {"attempts": attempts, "live_attempt": live,
            "admission": live["admission"] if live else UNKNOWN,
            "live_allocation": live["allocation"] if live else {},
            "attempt_count": sum(one["admission"] == "admitted" for one in attempts)}


_POSITIONS = {"offered": "admitted", "claimed": "admitted", "starting": "admitted", "waiting": "admitted",
              "running": "in progress", "reviewing": "in progress", "integrating": "in progress", "answering": "in progress",
              "awaiting-answer": "waiting for an answer", "answered": "answered — held",
              "changes-requested": "changes requested", "completed": "done", "exceptional": "failed",
              "cancelled": "cancelled"}


def _position(stage, held):
    state = stage.get("state")
    if state == "correcting":
        position = "correcting"
    elif state == "blocked":
        closed = [_gate_text(one) for one in _rows(stage.get("gates")) if one.get("open") is False]
        position = "planned — waiting on " + (", ".join(closed) or UNKNOWN)
    elif state == "queued":
        position = "ready"
    elif type(state) is str and state in _POSITIONS:
        # 07F: positive running evidence of the current attempt is running, admission evidence or not.
        running = _POSITIONS[state] == "in progress" and confirmed_running(stage)
        position = _POSITIONS[state] if held["admission"] == "admitted" or running else "unknown (reported state: " + state + ")"
    else:
        position = UNKNOWN
    held["plan_position"] = position if state in HELD_STATES else UNKNOWN
    if held["live_attempt"] and state not in TERMINAL_STATES + HELD_STATES and _owner_hold(stage):
        position = _status_text(state) + " — held for owner"
    elif held["admission"] == "admitted" and held_review(stage, state):
        # W386395: a frozen review without a usable report is not progress.
        position = "held"
    if position == "in progress" and observed_agent_exit(stage):
        # W306793 (00E): the observed exit of this attempt's agent overrides
        # the stale running word; the reason line says what is recorded to
        # happen next. Cancellation stop words below keep their place.
        position = "agent exited"
    elif position == "in progress" and not confirmed_running(stage):
        # W306793 (00E review R4): PROGRESS requires positive running evidence
        # for the current attempt. `uncertain`, `not-started`,
        # `start-requested` and a missing observation are no such evidence,
        # and they are not observed exits either.
        position = "not confirmed running"
    if state == "exceptional" and held["admission"] == "admitted" and settled_removal(stage) is not None:
        position = "stopped"        # W386766: a settlement removal; the reason line says what is known
    stop = (held["live_attempt"] or {}).get("stop")
    if held["admission"] == "admitted" and stop and type(state) is str and state in _POSITIONS:
        position = position + " — " + stop if stop.startswith("stopping") and state != "exceptional" else stop
    held["execution_position"] = position if state not in HELD_STATES else UNKNOWN
    return position


def _row_position(position, stage, held, job):
    if held["admission"] == "not admitted":
        return position + " · not admitted"
    if position == "in progress" and stage.get("state") == "running":
        return "running"
    if position == "admitted" and stage.get("state") in ("offered", "claimed"):
        return "admitted · waiting for worker to start"
    if stage.get("state") == "blocked" and position == held["plan_position"]:
        gates = [gate for gate in _rows(stage.get("gates")) if gate.get("open") is False]
        if gates:
            prefix = str(_mapping(job).get("job_id")) + "/"
            names = [gate["stage_id"].removeprefix(prefix) if isinstance(gate.get("stage_id"), str) and gate["stage_id"] else _gate_text(gate)
                     for gate in gates]
            return "waiting for " + ", ".join(names)
    if position == UNKNOWN or position.startswith("unknown (reported state:"):
        return position + (" · admitted" if held["admission"] == "admitted" else " · admission unknown")
    return position


# Ending vocabulary of the published offer settlement result.
_CLAIM_ENDINGS = ("declined", "expired", "abandoned-after-restart", "claim-refused", "settlement-expired")


def attempt_log_lines(stage):
    """Current attempt paths from the published snapshot only; no log I/O."""
    logs = _mapping(_diagnostic(stage, stage.get("attempt_id")).get("log_files"))
    if not logs:
        return []
    root = _declared_fact(logs, "root")
    if type(root) is not str:
        return ["Raw log paths unavailable (no retained absolute log locator)"]
    lines = ["Log root: " + visible_line(root)]
    for stream in _rows(logs.get("streams")):
        name, state = _declared_fact(stream, "stream"), _declared_fact(stream, "state")
        path, follow = _declared_fact(stream, "path"), _declared_fact(stream, "follow")
        lines.append("Log " + _status_text(name) + ": " + _status_text(state)
                     + (" — " + visible_line(path) if type(path) is str else ""))
        if type(follow) is str:
            lines.append("Follow: " + visible_line(follow))
    return lines


def _facts(stage, held, observed_at):
    facts = ["result recorded: " + _status_text(artifact.get("output_name")) for artifact in _rows(stage.get("artifacts"))]
    facts.extend(attempt_log_lines(stage))
    for entry in _rows(stage.get("owner_start_history")):
        selection = _mapping(entry.get("selection"))
        if selection.get("stage_id") != stage.get("stage_id"):
            continue
        withdrawal = _mapping(entry.get("withdrawal"))
        facts.append("Owner Start " + _status_text(selection.get("operation_id")) + ": " + _status_text(entry.get("state")))
        retired = _mapping(entry.get("retirement"))
        if retired:
            facts.append("Retired by " + ("cancellation" if retired.get("trigger") == "operator" else "deadline expiry") + " at "
                         + _status_text(retired.get("requested_at")) + "; reason: " + json.dumps(retired.get("reason"), ensure_ascii=True))
        if withdrawal:
            facts.append("Withdrawal " + _status_text(withdrawal.get("operation_id")) + " by "
                         + _status_text(_mapping(withdrawal.get("actor")).get("participant")) + " at "
                         + _status_text(withdrawal.get("recorded_at")) + "; reason: " + json.dumps(withdrawal.get("reason"), ensure_ascii=True))
            if withdrawal.get("unresolved"):
                facts.append("Withdrawal held: " + _status_text(withdrawal["unresolved"].get("reason")))
        for queued in _rows(entry.get("answers")):
            refusal = _mapping(_mapping(queued.get("answer")).get("refusal"))
            if refusal:
                facts.append("Start request refusal: " + _status_text(refusal.get("message")))
        for refusal in _rows(entry.get("refusals")):
            facts.append("Original Start failure: " + _status_text(refusal.get("message")))
    live = held["live_attempt"]
    if live:
        if live["offered"]:
            facts.append("offered")
        if live.get("claim_held") and not any(receipt.get("act") == "claim" for receipt in live["receipts"]):
            word = admit_receipt_word(live)
            facts.append("claimed by its own offer (Worker Manager)" + ("" if live["offered"] else "; admit receipt " + word + (" from this snapshot" if word == "absent" else "")))
        for receipt in live["receipts"]:
            if receipt.get("act") == "admit" and receipt.get("state") == "refused":
                facts.append("offer refused")
            if receipt.get("act") == "claim":
                result = _mapping(_mapping(receipt.get("detail")).get("result")).get("state")
                facts.append("claimed" if result == "claimed" else "claim not obtained: " + (_status_text(result) if result in _CLAIM_ENDINGS else UNKNOWN))
    if held["admission"] != "admitted":
        return facts
    if held["live_allocation"]:
        facts.append("reserved on " + held["allocation_worker"])
    runtime = _mapping(stage.get("runtime"))
    for key in ("runtime_id", "execution_runtime"):
        if key in runtime and runtime[key] is not None:
            facts.append("runtime recorded: " + _status_text(runtime[key]) if type(runtime[key]) is str and runtime[key] else "runtime unknown")
    diagnostic = _diagnostic(stage, stage.get("attempt_id"))
    if _declared_fact(diagnostic, "start_failure_recorded") is True:
        facts.append("runtime start failed")
    exchange = _mapping(stage.get("exchange"))
    receipt = _mapping(exchange.get("receipt"))
    if "accepted_at" in receipt:
        try:
            _instant(receipt["accepted_at"])
            facts.append("command accepted (reported) at " + _status_text(receipt["accepted_at"]))
        except (ValueError, TypeError, OverflowError):
            facts.append("command acceptance unknown")
    if held["timing"]["invocation_valid"]:
        facts.extend(("execution started", "provider started at " + _status_text(held["started_at"])))
    elif exchange.get("invocation") is not None:
        facts.append("execution start unknown; invocation evidence unknown")
    return facts


# Job 055: the episode endings that supersede an attempt rather than fail it.
SUPERSEDED_ENDINGS = CORRECTION_ENDINGS + ("owner-started",)


def superseded_line(job, attempt):
    """Why a superseded attempt ended, from the Run's published
    `superseded_attempts`, or None for an attempt that was not superseded.

    Job 055: 04R's 25 superseded implementation attempts each read "no
    specific diagnostic recorded"; a correction (or the owner's continue
    after a correction hold) ended them, and that is what the row says, with
    the review attempt whose changes-requested verdict did it and where its
    findings are retained.
    """
    ending = attempt.get("ending")
    if ending not in SUPERSEDED_ENDINGS:
        return None
    recorded = next((one for one in _rows(_mapping(job).get("superseded_attempts"))
                     if one.get("attempt_id") == attempt.get("attempt_id")), None)
    if recorded is None:
        return ("superseded by correction; its verdict is not published" if ending == "superseded-by-correction"
                else "superseded by owner start-phase")
    if recorded.get("by") == "owner-continue":
        head = "superseded by owner continue after correction hold (" + _status_text(recorded.get("hold_reason")) + ")"
    else:
        head = "superseded by correction"
    review = recorded.get("review_episode")
    return (head + ": review attempt " + (str(review) if type(review) is int else "unknown") + " changes-requested; verdict "
            + _status_text(recorded.get("verdict_id")) + "; findings "
            + (_status_text(recorded["findings"]) if recorded.get("findings") else "unavailable"))


# W102482 (00A): the one sentence for an attempt none of the retained,
# attempt-bound records explains. One spelling, so a reader can grep for it.
NO_RECORDED_CAUSE = "no specific diagnostic recorded"


def attempt_cause_lines(stage, attempt, fault_sentence=None):
    """Every recorded cause bound to ONE attempt, each line naming its source.

    W102482 (00A): only evidence the published document already retains for
    this exact attempt is read -- the composed attempt diagnostic (the worker
    fault detail and the worker's own declared ending with its verification
    exit status), the live attempt's exchange terminal (a fault or adapter
    refusal code), the terminal a settlement removal retained, and recorded
    credential-free verifier operations (their command and exit status).
    Nothing is parsed out of logs and no cause is inferred; the command of the
    worker's OWN verification and a failing test id are reported only when a
    record carries them. New producer declarations carry a bounded redacted
    cause; older ones retain the explicit absence sentence.
    An attempt no attempt-bound record explains reads the one explicit absence.
    """
    if type(attempt) is not str or not attempt:
        return [NO_RECORDED_CAUSE]
    lines = []
    fault = recorded_worker_fault(stage, fault_sentence, attempt) if fault_sentence else None
    if fault:
        lines.append(fault)     # the sentence already names its recorded source
    declared = _declared_ending(stage, attempt)
    if declared:
        held = _mapping(_diagnostic(stage, attempt).get(_DECLARATION_MEMBER))
        said = "worker declaration: " + declared
        if _declared_fact(held, "verification_attempted") is True and not _declared_fact(held, "failure_cause"):
            said += "; its verification command and a failing test ID are not recorded"
        lines.append(said)
        raw_logs = _declared_fact(held, "raw_logs")
        if type(raw_logs) is str and raw_logs:
            lines.append(visible_line(raw_logs))
    if attempt == stage.get("attempt_id"):
        terminal = _mapping(_mapping(stage.get("exchange")).get("terminal"))
        if terminal.get("ending") == "faulted":
            fault_code = terminal.get("fault_code")
            text = fault_code + " fault" if fault_code in _STATUS_FAULT_CODES else "fault, cause unknown"
            adapter = _mapping(terminal.get("adapter_failure"))
            if fault_code == "agent" and adapter.get("component") == "role-adapter" and adapter.get("code") in _STATUS_ADAPTER_CODES:
                text = "agent fault; " + adapter["code"]
            lines.append("exchange terminal: " + text)
    removal = declared_removal(stage, attempt)
    if removal is not None and type(removal.get("terminal")) is dict:
        lines.append("settlement removal retained: " + _removal_ending(removal["terminal"]))
    for report in _rows(stage.get("verifier_diagnostics")):
        if report.get("schema") != "baton.verifier-observation/1" or report.get("producer_attempt") != attempt:
            continue
        outcome = report.get("outcome")
        status = report.get("exit_status")
        status = str(status) if type(status) is int and type(status) is not bool \
            and DECLARED_STATUS_RANGE[0] <= status <= DECLARED_STATUS_RANGE[1] else UNKNOWN
        if outcome in ("command-failed", "command-exited"):
            said = "exit status " + status + ("; no failing test ID recorded" if outcome == "command-failed" else "")
        elif outcome == "setup-failed":
            said = "setup failed before command launch: " + _status_text(report.get("setup_cause"))
        else:
            said = "outcome " + _status_text(outcome)
        command = ("command " + json.dumps(report["command"], ensure_ascii=True)) if report.get("command") else "command not recorded"
        lines.append("private verifier " + _status_text(report.get("operation")) + ": " + said + "; " + command)
    return lines or [NO_RECORDED_CAUSE]


def attempt_lines(held, *, detail=False):
    """Shared words; renderers choose indentation, not evidence or positions."""
    lines = []
    for attempt in held["attempts"]:
        if attempt["admission"] != "admitted":
            if detail and attempt["admission"] == UNKNOWN:
                lines.append("reserved identity — admission unknown")
            continue
        line = "attempt " + str(attempt["episode"]) + " " + _status_text(attempt["attempt_id"])
        if attempt["stop"]:
            line += " — " + attempt["stop"]
        lines.append(line)
        if "context" in attempt:
            lines.append("  " + attempt["context"])
        if "inbox_delivery" in attempt:
            lines.append("  inbox sequence " + str(attempt["inbox_delivery"]) + " — delivery only; comprehension and action unknown")
        if "inbox_refused" in attempt:
            lines.append("  inbox acknowledgement refused: " + attempt["inbox_refused"] + " — fetch cursor unchanged")
        if not attempt["live"]:
            allocation = attempt["allocation"]
            lines.append("  worker " + _status_text(allocation.get("worker_id")) + "; participant " + _status_text(allocation.get("participant"))
                         + "; allocation " + _status_text(allocation.get("allocation_state")) + "; release reason " + _status_text(allocation.get("release_reason")))
            if attempt.get("tier"):
                lines.append("  " + _status_text(attempt["tier"]))
            lines.append("  " + ("ending " + _status_text(attempt["ending"]) + " at " + _status_text(attempt["ended_at"]) if attempt["ending"] else "no ending recorded"))
            # W102482 (00A): the attempt's own recorded causes, then the
            # unchanged admission that everything else is unknown.
            lines.extend("  " + cause for cause in attempt.get("causes") or ())
            if not attempt.get("superseded"):
                lines.append("  other facts unknown")
        else:
            lines.extend("  " + cause for cause in attempt.get("causes") or ())
    return lines


def run_work_id(job):
    """The Job (code: Work) a Run belongs to, from the Run's own published facts."""
    job = _mapping(job)
    receipt = _mapping(_mapping(job.get("project_binding")).get("receipt"))
    for stage in _rows(job.get("stages")):
        if stage.get("work_id"):
            return stage["work_id"]
    return _mapping(job.get("host")).get("work_id") or receipt.get("work_id") or _mapping(job.get("superseded")).get("work_id")


def job_identity_lines(document, job):
    """04H: a Run's detail leads with its Job: display id, name and the full
    objective with its revision, joined by Work id from the same document the
    list reads. Renderers wrap; nothing here is truncated."""
    work_id = run_work_id(job)
    if not work_id:
        return ["Job: none (this Run belongs to no Job); objective unavailable"]
    work = next((one for one in _rows(_mapping(document).get("works")) if one.get("work_id") == work_id), None)
    if work is None:
        return ["Job " + _status_text(work_id), "Objective unavailable (Job not in this snapshot)"]
    head = "Job " + (_status_text(work["display_id"]) + " · " if work.get("display_id") else "") + _status_text(work.get("display_name"))
    captured = _mapping(_mapping(work.get("project_binding")).get("receipt"))
    objective = work.get("objective")
    if not isinstance(objective, str) or not objective.strip():
        objective = captured.get("objective")
    revision = work.get("objective_revision")
    if revision is None:
        revision = captured.get("objective_revision", work.get("revision"))
    if not isinstance(objective, str) or not objective.strip():
        return [head, "Full Job ID: " + _status_text(work_id), "Objective unavailable (not recorded on this Job)"]
    first, *rest = visible_paragraphs(objective)
    return [head, "Full Job ID: " + _status_text(work_id),
            "Objective (revision " + (str(revision) if type(revision) is int else "unknown") + "): " + first, *rest]


def progress_line(work, observed_at):
    """05N: the Job's current progress status for Details, whole (renderers
    wrap): author, the attesting owner when another participant is the
    author, age at the snapshot's own observation time, and the text. None
    when the Job has no status."""
    held = _mapping(_mapping(work).get("progress"))
    if not held.get("body"):
        return None
    who = _status_text(held.get("author") or "unknown author")
    if held.get("attested_by"):
        who += ", attested by " + _status_text(held["attested_by"])
    age = _elapsed(held.get("recorded_at"), None, observed_at)
    when = (_duration(age) + " ago") if age is not None else "age unknown"
    return "Progress (" + who + ", " + when + "): " + visible_line(" ".join(str(held["body"]).split("\n")))


def labels_line(labels):
    """05N (owner addition): the Job's live labels on one line, or None."""
    held = [str(one) for one in labels or () if isinstance(one, str) and one]
    return ("Labels: " + ", ".join(held)) if held else None


def visible_line(line):
    """One line of authored text, safe for a terminal: tabs expanded and every
    non-printable character shown as its visible escape, never executed."""
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in str(line).expandtabs(4))


def wrapped(line, width, indent=""):
    """Wrap one terminal-safe line at spaces (long words are split), losing no
    character; an empty line stays one empty line."""
    width = max(len(indent) + 1, width)
    lead = line[:len(line) - len(line.lstrip(" "))]
    result, current = [], lead
    for index, word in enumerate(line[len(lead):].split(" ")):
        candidate = current + word if index == 0 else current + " " + word
        if len(candidate) <= width or not current.strip():
            current = candidate
        else:
            result.append(current)
            current = indent + word
        while len(current) > width:
            result.append(current[:width])
            current = indent + current[width:]
    result.append(current)
    return result


def visible_paragraphs(text):
    """Authored text as terminal-safe lines, one per line of the original, so
    paragraph breaks survive; renderers wrap each line and truncate nothing."""
    return [visible_line(one) for one in str(text).split("\n")]


def tui_job_headline(headline):
    """Presentation only: never feed this spelling into state or label matching.
    A closed Job's evidence after ` · ` (a commit) keeps its own case (05A)."""
    word, dot, evidence = headline.partition(" · ")
    if dot and word.upper() in _CLOSED_WORDS and evidence == evidence.lower():
        return word.upper() + dot + evidence
    return headline.upper().replace("IN PROGRESS", "PROGRESS")


# Closing outcome -> the one index word a closed Work shows (owner, 2026-12-11).
CLOSED_WORK_WORDS = {"satisfying": "DONE", "satisfied-elsewhere": "SATISFIED",
                     "cancelled": "CANCELLED", "rejected": "REJECTED",
                     "non-satisfying": "UNSATISFIED"}
_CLOSED_WORDS = {word + archived for word in (*CLOSED_WORK_WORDS.values(), "CLOSED") for archived in ("", " ARCHIVED")}


def closed_job_word(work):
    """S5 (OBS-J1): a closed Job's one index word from its closing outcome,
    or None while the Job is open. Run-level history stays in detail."""
    work = _mapping(work)
    if work.get("status") != "closed":
        return None
    return CLOSED_WORK_WORDS.get(work.get("outcome"), "CLOSED")




def run_live(job, observed):
    """05A: True when the Run is still executing: a cancellation not shut down,
    an open host phase, or a live or admitted attempt."""
    job, observed = _mapping(job), _mapping(observed)
    cancellation = job.get("cancellation")
    if cancellation is not None and _mapping(cancellation).get("shutdown") != "complete":
        return True
    for phase in _rows(observed.get("phases")):
        if phase.get("kind") == "host":
            if phase.get("state") == "open":
                return True
        elif _mapping(phase.get("live_attempt")).get("live") or phase.get("execution_position") in ("in progress", "admitted"):
            return True
    return False


def run_owes(job, observed):
    """05A review: True when a closed Job's Run still owes the owner something
    the close does not settle: an outstanding owner decision (recovery,
    publication, settlement, a held correction, an open question) or an
    uncertain ending (a worker phase neither ended nor held). An accepted
    candidate's integration decision is moot once the Job is closed, so a
    INTEGRATE headline alone owes nothing."""
    job, observed = _mapping(job), _mapping(observed)
    phases = [phase for phase in _rows(observed.get("phases")) if phase.get("kind") != "host"]
    if any(phase.get("state") not in TERMINAL_STATES + HELD_STATES for phase in phases):
        return True
    return bool(decision_actions(job, phases))


def closed_job_evidence(work, job):
    """05A: the evidence a closed Job's row shows beside its outcome: the
    satisfied-elsewhere citation, else the commit its Run was integrated at
    (8 characters of a commit), or None."""
    work = _mapping(work)
    if work.get("status") != "closed":
        return None
    evidence = _mapping(work.get("delivery_evidence"))
    # 08X: an owner statement has no artifact to show; the row says whose word it is.
    cited = ("owner statement (" + str(evidence.get("reference")) + ")" if evidence.get("kind") == "owner-statement"
             else evidence.get("reference"))
    receipt = integration_receipt(job)
    target = _mapping(receipt.get("target")) if receipt else {}
    value = cited if type(cited) is str and cited else target.get("revision", target.get("commit"))
    if type(value) is not str or not value:
        return None
    commit = len(value) in (40, 64) and all(char in "0123456789abcdef" for char in value)
    return value[:8] if commit else value


def closed_marks(work, job, observed):
    """The closed-Job members a list row carries: its one word, its evidence,
    and whether the Run is settled enough for them to stand alone.

    05A (owner ruling 2026-12-16): a closed Job's row shows only the Job's
    outcome and its evidence (`SATISFIED · ef0e36a4`); a Run candidate's
    disposition (declined, not integrated, integrated) belongs in the Job
    detail under its Run. A Run still executing, or still owing an owner
    decision or an uncertain ending, keeps its headline in the row (review R1;
    05A review)."""
    closed = closed_row(work, job)
    return dict(closed, closed_settled=bool(closed["closed_word"]) and not run_live(job, observed) and not run_owes(job, observed))


def closed_row(work, job):
    """08X: THE ONE construction of a closed Job's row words: its one word and, beside it, its evidence."""
    word = closed_job_word(work)
    return {"closed_word": word, "closed_evidence": closed_job_evidence(work, job) if word else None}


def closed_index_word(observed, archived=False):
    """`SATISFIED · ef0e36a4` (with ` ARCHIVED` after the word when archived)."""
    word = observed["closed_word"] + (" ARCHIVED" if archived else "")
    return word + (" · " + observed["closed_evidence"] if observed.get("closed_evidence") else "")


def index_status(record, observed):
    """Index words only; preserve full observations and explanations for detail."""
    if observed.get("job_state") and observed.get("kind") != "work":
        # 07F: an open Job's state (PARKED) leads, and its Run's own word follows unchanged.
        words, reason = index_status(record, dict(observed, job_state=None))
        return observed["job_state"] + " · " + words, reason
    if observed.get("kind") != "work" and observed.get("closed_word"):
        # S5: a closed Job's row says its outcome in one word once its Run has
        # settled; a Run still live, held or uncertain keeps its own headline
        # and reason after the Job's word (review R1).
        if observed.get("closed_settled"):
            return closed_index_word(observed, record.get("archived")), ""
        words, reason = index_status(record, dict(observed, closed_word=None))
        return observed["closed_word"] + " · " + words, reason
    if observed.get("kind") == "work" and record.get("status") == "closed":
        # 08X (review r2): a closed Job with no Run says its outcome and its evidence -- an owner statement among them --
        # exactly as a closed Job's row with a settled Run does (`closed_row`, `closed_index_word`).
        return closed_index_word(closed_row(record, {}), record.get("archived")), ""
    if observed.get("kind") == "work" and record.get("archived"):
        # 03H: an archived Job says so, like its Runs.
        words, reason = index_status(dict(record, archived=False), observed)
        return words + " ARCHIVED", reason
    if observed.get("kind") == "work" and record.get("phase") == "parked":
        return "PARKED", ""
    if observed.get("kind") == "work":
        return "NOMINATED" if record.get("job_id") else str(record.get("phase", "unknown")).upper(), ""
    headline = observed["headline"]
    # Verdicts belong in detail; keep the established lifecycle spelling.
    if headline.startswith(ALL_PHASES_COMPLETE + " · REVIEW "):
        headline = ALL_PHASES_COMPLETE
    if record.get("owner_closure") and headline not in ("FAILED", "DONE", "NOT INTEGRATED", COMPLETED):
        # 07F: the owner's Run closure is said beside the Run's own word, never in its place.
        headline = "CLOSED · " + headline
    words = [headline]
    if record.get("archived"):
        words.append("ARCHIVED")
    return " ".join(words), observed["headline_reason"]


_PHASE_SHORT = {"implementation": "impl", "review": "review", "design": "design", "design-review": "d-review", "integration": "integ", "research": "research"}


def run_progress(job):
    """The progress cell, "<phase>/<attempt>/<round>" (owner rulings
    2026-12-15, 04W): the phase currently ACTIVE (a live attempt that has
    not ended; a phase queued or blocked between rounds is not), otherwise the LAST phase that finished. A phase that has not started is
    never shown, so a Run with nothing started shows an empty cell. A host
    Run shows "host/<phase>" for its open host phase, or "host". "?" marks
    only a contradiction or damage: two phases active at once, an attempt
    that contradicts its episodes, a missing round count or a damaged kind."""
    if not isinstance(job, dict):
        return progress_cell("?", "?", "?")
    stages = _rows(job.get("stages"))
    host = _mapping(job.get("host"))
    started = [stage for stage in stages if _phase_started(stage)]
    # ACTIVE means a live attempt (episode and attempt_id set) on a phase that
    # has not ended; running first, then one waiting (on an answer, or held
    # with its attempt). A phase queued or blocked between rounds has no live
    # attempt and is not active: the last finished phase shows instead.
    # 08V: a current attempt whose episode row records an ending has ended, and is not active either.
    live = [stage for stage in started if stage.get("episode") is not None and stage.get("attempt_id") is not None
            and stage.get("state") not in TERMINAL_STATES and not any(one.get("ended_state") for one in _rows(stage.get("episodes"))
                                                                     if one.get("episode") == stage["episode"] and one.get("attempt_id") == stage["attempt_id"])]
    # 08V: a queued or blocked attempt of a phase that already ended one is between rounds (STACK.md), not active.
    active = ([stage for stage in live if stage.get("state") not in HELD_STATES + ("awaiting-answer", "answered")]
              or [stage for stage in live if stage.get("state") not in HELD_STATES or not _ended_episodes(stage)])
    if host.get("managed") and len(active) != 1:
        return _host_progress(host)
    if len(active) > 1:
        return progress_cell("?", "?", _rounds(job))
    if not active:
        active = [stage for stage in started if stage.get("state") in TERMINAL_STATES][-1:]
    between = not active and sorted((stage for stage in started if _ended_episodes(stage)), key=_last_ended)[-1:]
    if between:
        # 08V: between rounds the last finished phase is the last whose attempt ended, numbered by that attempt.
        ended = _ended_episodes(between[0])[-1].get("episode")
        return progress_cell(_progress_phase(between[0]), ended if type(ended) is int and ended > 0 else "?", _rounds(job))
    if not active:
        return ""
    stage = active[0]
    number = stage.get("episode")
    attempt = stage.get("attempt_id")
    history = _rows(stage.get("episodes"))
    if number is None and attempt is None and history and stage.get("state") in TERMINAL_STATES:
        # A finished phase's attempt is its last recorded episode.
        number = history[-1].get("episode") if type(history[-1].get("episode")) is int and history[-1]["episode"] > 0 else "?"
    elif not (type(number) is int and number > 0 and isinstance(attempt, str) and attempt
              and any(one.get("episode") == number and one.get("attempt_id") == attempt for one in history)):
        number = "?"
    return progress_cell(_progress_phase(stage), number, _rounds(job))


PROGRESS_PHASE_WIDTH = 12


def _ended_episodes(stage):
    """08V: the stage's episode rows that record an ending, in order."""
    return [one for one in _rows(_mapping(stage).get("episodes")) if one.get("ended_state")]


def _last_ended(stage):
    """08V: when the stage's last recorded ending happened (an unreadable instant sorts first)."""
    age = observation_age(_ended_episodes(stage)[-1].get("ended_at"), 0.0)
    return -age if age is not None else -math.inf


def open_admitted(phase):
    """08V: a phase's admitted attempts a correction (or an owner start) has not superseded."""
    return sum(one["admission"] == "admitted" and one["ending"] not in SUPERSEDED_ENDINGS for one in phase["attempts"])


def correction_pending(job):
    """08V: the reason a Run between a changes-requested verdict and its correction's admission gives."""
    rounds = _rounds(job)
    if rounds == 0:
        # A clarification continuation ends its pair the same way without consuming a review round.
        return "continuation pending admission"
    return "correction " + ("round " + str(rounds) + " " if rounds != "?" else "") + "pending admission"


def _progress_phase(stage):
    """The progress cell's phase: the template phase name the Job recorded
    (verify-001; "Design review", "Code implementation"), else the role's
    short code. The attempt and round counters stay independent of it."""
    phase = stage.get("phase")
    if type(phase) is dict and phase.get("origin") == "template" and isinstance(phase.get("name"), str) and phase["name"].strip():
        name = _status_text(phase["name"])
        # The index keeps the cell short (owner, 001): at most PROGRESS_PHASE_WIDTH
        # characters of the name, cut with "…"; the detail shows it whole.
        return name if len(name) <= PROGRESS_PHASE_WIDTH else name[:PROGRESS_PHASE_WIDTH] + "…"
    kind = stage.get("kind")
    # A damaged field degrades to '?', never raises (a dict kind is unhashable).
    return _PHASE_SHORT.get(kind, "?") if isinstance(kind, str) else "?"


def _phase_started(stage):
    """A phase has started once an attempt of it was launched."""
    return bool(_rows(stage.get("episodes"))) or stage.get("episode") is not None or stage.get("attempt_id") is not None


def _rounds(job):
    rounds = job.get("review_rounds")
    return rounds if type(rounds) is int and rounds >= 0 else "?"


PROGRESS_LEGEND = ("phase/attempt/round: the active phase, else the last finished; that phase's attempt number (every worker launch: "
                   "retries, restarts, start-phase and corrections); review rounds that requested changes")


def progress_cell(phase, attempt, rounds):
    """The one place the progress cell is worded (PROGRESS_LEGEND): a phase's
    recorded template name or its role's short code, its attempt number and its change-request rounds ("?" where
    damaged). A host Run's cell is host_cell's."""
    return f"{phase}/{attempt}/{rounds}"


def host_cell(phase=None):
    """A host Run's cell: "host/<phase>" for an open host phase, else "host"."""
    return "host" if phase is None else "host/" + phase


def _host_progress(host):
    """04W: "host", or "host/<phase>" while a host phase is open."""
    current = next((one for one in _rows(host.get("phases")) if one.get("phase") == host.get("current")), {})
    name = current.get("phase")
    if host.get("closure") or current.get("state") != "open":
        return host_cell()
    if not isinstance(name, str) or not name:
        return host_cell("?")
    return host_cell(_PHASE_SHORT.get(name, name))


def earlier_run_progress(runs):
    return ["Earlier Run " + str(run.get("job_id")) + (": " + run_progress(run) if run_progress(run) else "") for run in runs]


def job_view(document, job, *, labels=None, fault_sentence=None, row=None):
    """Interpret one Job without I/O; callers supply shared project display labels.
    07F: `headline` is `run_word` (`row`: the Job row acting on this Run, else looked up)."""
    phases = [stage_view(stage, _mapping(document).get("observed_at"), job, fault_sentence=fault_sentence,
                         canonical=_mapping(document).get("canonical") is True)
              for stage in _rows(_mapping(job).get("stages"))]
    count = sum(open_admitted(phase) for phase in phases if phase["state"] in _STATUS_STAGE_STATES and phase["state"] not in TERMINAL_STATES)
    if _mapping(job.get("cancellation")).get("shutdown") == "complete":
        count = 0
    headline, reason = run_word(document, job, phases, row=row)
    actions = decision_actions(job, phases)
    if phases:
        for action in actions:
            if action.get("verbatim"):
                # The command is its own fact, so no wrapping splits it (02Y R2).
                phases[0]["facts"].extend([PENDING_ACTION + action["phase"] + ": " + action["reason"],
                                           command_fact(action["command"], action.get("fill"))])
            else:
                phases[0]["facts"].append(PENDING_ACTION + action["phase"] + ": " + action["reason"] + "; " + action["command"])
        phases[0]["facts"].extend(nomination_facts(job))
        phases[0]["facts"].extend(cleanup_facts(job))
        # 05U: a later phase waiting on a paused account is named where detail opens, with its resume.
        for stage, phase in list(zip(_rows(job.get("stages")), phases))[1:]:
            if waits_now(stage, phase["state"]) and wait_reason(stage) and type(job.get("cancellation")) is not dict:
                phases[0]["facts"].extend([str(phase["stage_id"]) + ": " + fact if at == 0 else fact
                                           for at, fact in enumerate(wait_facts(stage))])
    wait_reasons = [action["reason"] for action in actions if action["reason"] == "Owner Start required"]
    if type(job.get("cancellation")) is not dict:
        # 05B: the bounded index reason for a phase that can never be admitted.
        wait_reasons[:0] = ["never admitted: " + _IMPOSSIBLE_SHORT.get(_mapping(stage.get("admission_impossible")).get("filter"), "owner decision needed")
                            for stage in _rows(job.get("stages")) if admission_impossible(stage)]
        # 05U: and the paused account a ready phase is waiting on.
        wait_reasons[:0] = [reason for reason in map(wait_reason, _rows(job.get("stages"))) if reason]
    host = _mapping(job.get("host"))
    if headline == HOST:
        wait_reasons = [host_label(host)[1]]
    for stage in _rows(job.get("stages")):
        for row in _rows(stage.get("deferral")):
            if row.get("outstanding") is True:
                wait_reasons.append(_status_text(row.get("act")) + ": " + _deferral_text(stage, row))
    exited = []
    if headline in (HANDOFF, "BLOCKED"):
        # 0AN: the exit the headline selected (its current attempt's) is the row's reason, whole, ahead of any
        # other attempt's note.
        exited = [sentence for word, sentence, exit in admitted_holds(job, phases, exit_instants(document), _mapping(document).get("observed_at"))
                  if exit and word == headline and sentence in reason]
        wait_reasons[:0] = [one for one in exited if one not in wait_reasons]
    if headline == "WAITING" and not wait_reasons:
        # 08V: the headline's own reason first (a correction pending admission); capacity only when none.
        wait_reasons.append(reason or "Waiting for worker capacity")
    label = ""
    progress = run_progress(job)
    summary = (progress + (" (? = unknown)" if "?" in progress else "") + "; " if progress else "") + str(count) + " admitted attempt(s) in nonterminal phases" + tier_summary(job)
    if job.get("mode") == "MANUAL":
        budget = _mapping(job.get("budget"))
        charged, limit = budget.get("charged_seconds"), budget.get("limit_seconds")
        if type(charged) is int and type(limit) is int:
            summary += f"; Run wall budget {charged}/{limit}s charged"
        if job.get("closed_at"):
            summary += "; closed at " + _status_text(job["closed_at"])
        label = "MANUAL OPEN   " if job.get("lifecycle") == "open" else "MANUAL · "
    if not label and job.get("control_mode") == "MANUAL":
        label = "MANUAL · "
    if host.get("managed"):
        phases.extend(_host_phase_view(job, one) for one in host["phases"])
    closure = job.get("owner_closure")
    if closure and not closure.get("completed"):
        label = "MANUAL · CLOSED · "
        reason = ("Owner closure by " + _status_text(closure["recorded_by"]["participant"]) + " at "
                  + _status_text(closure["recorded_at"]) + "; comment: " + json.dumps(closure["comment"], ensure_ascii=True)
                  + ("; " + reason if reason else ""))
    return {**{key: _status_text(value) for key, value in _mapping(labels).items()}, "headline": headline, "labelled_headline": label + headline + (" · ARCHIVED" if job.get("archived") else ""), "headline_reason": reason, "wait_reasons": wait_reasons, "exit_holds": exited, "bound_waits": bound_waits(job) if type(job.get("cancellation")) is not dict else [], "phases": phases, "open_admitted": count,
            "review_verdict": review_verdict(job), "integration": integration_receipt(job),
            "integration_declined": integration_declined(job),
            "recorded_runtimes": sum(stage.get("runtime") is not None for stage in _rows(_mapping(job).get("stages"))),
            "progress": progress, "tier": tier_cell(job), "summary": summary, "workers": phase_workers(phases)}


def host_label(host):
    """(headline reason, short reason) for a host-managed Run; never DECISION."""
    phases = {one['phase']: one for one in host['phases']}
    latest = host.get('latest_note')
    said = '' if latest is None else ('; latest ' + latest['kind'] + ' (' + latest['author'] + ', ' + latest['recorded_at'] + '): ' + latest['body'])
    current = phases.get(host.get('current'))
    if current is None:
        planned = [one['phase'] for one in host['phases']]
        statement = (host.get('run') or {}).get('statement')
        short = 'host-managed; no phase started' if not planned else 'planned: ' + ', '.join(one + ' (host)' for one in planned)
        reason = short + ('; Run: ' + statement if statement else '') + said
        return reason, short
    name = current['phase'] + ' (host)'
    if current['state'] == 'open':
        short = name
        reason = name + ' open since ' + current['started_at'] + ' by ' + current['started_by'] + ': ' + current['statement']
    else:
        done = current['finish']
        short = name + ' finished ' + done['outcome']
        reason = (short + ' at ' + done['recorded_at'] + ' by ' + done['actor'] + '; evidence: ' + ', '.join(done['evidence']))
    others = [one for one in host['phases'] if one is not current]
    if others:
        reason += '; other host phases: ' + '; '.join(_host_brief(one) for one in others)
    if latest is not None:
        short += ' · ' + latest['body'].splitlines()[0] if latest['body'].strip() else ''
    return reason + said, short


def _host_brief(phase):
    text = phase['phase'] + ' (host) ' + phase['state']
    if phase['started_by']:
        text += ' by ' + phase['started_by']
    if phase['finish']:
        text += ' ' + phase['finish']['outcome'] + ', evidence ' + ', '.join(phase['finish']['evidence'])
    return text


def _host_phase_view(job, phase):
    """SCH-2h: one host phase as a phase row; no attempt, allocation or worker."""
    finish = _mapping(phase.get("finish"))
    state = {"planned": "planned", "open": "in progress on host", "finished": "finished " + _status_text(finish.get("outcome"))}[phase["state"]]
    notes = phase.get("notes") or []
    reason = (notes[-1]["kind"] + ": " + notes[-1]["body"]) if notes else phase["statement"]
    if finish:
        reason = "finished: " + finish["note"] + "; evidence: " + ", ".join(finish["evidence"])
    return {"stage_id": str(job.get("job_id")) + "/" + phase["phase"], "kind": "host", "role": "host", "state": phase["state"],
            # A host phase's name is the owner's own declared one; "(host)"
            # says where it runs, not that the name was derived.
            "phase": {"name": phase["phase"], "origin": "host"},
            "phase_label": phase["phase"] + " (host)",
            "position": state, "row_position": state, "execution_position": "host", "reason": reason,
            "facts": ["Host phase: " + phase["statement"], "Declared by " + phase["declared_by"] + " at " + phase["declared_at"]]
            + (["Started by " + phase["started_by"] + " at " + phase["started_at"]] if phase["started_at"] else [])
            + [one["kind"] + " " + one["recorded_at"] + " " + one["author"] + ": " + one["body"] for one in notes]
            + (["Finished " + finish["outcome"] + " by " + finish["actor"] + " at " + finish["recorded_at"] + ": " + finish["note"]]
               + ["Evidence: " + one for one in finish["evidence"]] if finish else [])
            + ["Job thread " + one["thread"] + " through post " + str(one["through"]) for one in phase.get("threads", [])],
            "attempt_count": 0, "attempt_id": "none (host)", "episode": "none (host)", "admission": "none (host)", "live_attempt": None,
            "duration": "started " + (phase["started_at"] or "not yet"), "timeout": "no worker limit", "activity": "host",
            "operation": "host phase", "model_attribution": None, "worker_identity": None, "verifier_details": [], "attempts": [],
            "duration_note": None, "activity_when": None, "invocation": None, "corrections": 0, "dependencies": [],
            "work_id": _mapping(job.get("host")).get("work_id") or UNKNOWN}


def verifier_detail_lines(stage):
    """Shared detail wording for recorded credential-free verifier operations."""
    lines = []
    for report in _rows(stage.get("verifier_diagnostics")):
        if report.get("schema") != "baton.verifier-observation/1":
            lines.append("Verifier evidence unavailable (unsupported observation)")
            continue
        current = report.get("producer_attempt") == stage.get("attempt_id")
        lines.append("Verifier " + _status_text(report.get("operation")) + " [" + ("current" if current else "historical")
                     + "] producer " + _status_text(report.get("producer_attempt")) + "; attempt " + _status_text(report.get("attempt_id")))
        outcome = report.get("outcome")
        if outcome == "setup-failed":
            lines.append("Setup failed before command launch; check " + _status_text(report.get("setup_step") or "unavailable") + ": " + _status_text(report.get("setup_cause") or "unavailable"))
            if type(report.get("prepare_exit_status")) is int:
                lines.append("Setup exit code " + str(report["prepare_exit_status"]))
        elif outcome == "timed-out":
            lines.append("Verifier timeout recorded; recorded command_started: " + str(report.get("command_started")))
        elif outcome in ("command-failed", "command-exited"):
            lines.append("Command " + ("failed" if outcome == "command-failed" else "exited") + "; exit code " + str(report.get("exit_status")))
        elif outcome in ("cancelled", "interrupted"):
            lines.append("Verifier " + outcome + " (recorded); recorded command_started: " + str(report.get("command_started")))
        elif outcome == "not-run":
            lines.append("Command not run (recorded)")
        else:
            lines.append("Verifier outcome unavailable; no conclusion about command execution")
        if outcome != "timed-out" and report.get("timed_out") is True:
            lines.append("Verifier timeout recorded")
        if report.get("command"):
            lines.append("Approved command: " + json.dumps(report["command"], ensure_ascii=True) + "; cwd " + _status_text(report.get("cwd")))
        for stream in _rows(report.get("streams")):
            name = _status_text(stream.get("output_name"))
            if stream.get("availability") != "retained":
                lines.append(name + ": unavailable (missing or unverified retained evidence)")
                continue
            lines.append(name + ": " + _status_text(stream.get("locator"))
                         + (" [retained output truncated]" if stream.get("truncated") else ""))
            # Quote control characters so child text cannot spoof terminal rows.
            lines.append("  excerpt: " + json.dumps(stream.get("excerpt"), ensure_ascii=True)
                         + (" [excerpt truncated at 2048 bytes]" if stream.get("excerpt_truncated") else ""))
    return lines


def pending_decision_settlement(stage):
    """Recorded ended-attempt custody, not an inference from diagnostic prose.

    Released never-started attempts have no runtime to settle. Missing runtime
    evidence is not positive settlement evidence and stays visible in detail.
    """
    runtime = _mapping(stage.get('runtime'))
    execution = runtime.get('execution_runtime')
    return bool(stage.get('attempt_id')) and (
        _mapping(stage.get('allocation')).get('allocation_state') == 'reserved'
        or execution in ('uncertain', 'running')
        or (execution not in (None, 'not-started') and runtime.get('cleanup') not in ('complete', 'retained')))



def answered_recovery_pending(row, stage):
    runtime = _mapping(stage.get('runtime'))
    ending = _mapping(_mapping(row.get('recovery_endings')).get(stage.get('attempt_id')))
    intent = _mapping(ending.get('intent'))
    return (frozen_kind_is(stage, 'produce') and not ending.get('settlement')
            and intent.get('attempt_id') == stage.get('attempt_id') and intent.get('disposition') == 'completed'
            and runtime.get('execution_runtime') == 'destroyed' and runtime.get('cleanup') == 'pending'
            and _mapping(stage.get('allocation')).get('allocation_state') == 'reserved')


def _owner_action(installed, words, **action):
    """05L round 9 (A6), rule L4: ONE OWNER ACTION WITH ITS COMPLETE INSTALLED COMMAND.

    `installed` is the reader's own renderer (`tools.job_status`): the helper
    every installed remedy is printed with, completed with the selector of the
    instance this status was read from. This module imports nothing of the
    product and knows no instance, so a document projected without a reader's
    renderer prints NO command and says so, never a template to fill in.
    """
    if installed is None:
        return dict(action, reason=action['reason'] + ' (no command is printed: this status was read without an installed instance, so none can name it)')
    return dict(action, command=installed(words))


def recovery_actions(row, run, phases, *, installed=None, managed_integration=False):
    """Recovery commands from typed current-attempt evidence only.

    Inspection of uncertain runtime evidence is deliberately a separate step:
    only the preview can supply the exact removal digest and eligibility.
    """
    actions = decision_actions(run, phases)
    common = ' ' + shlex.quote(str(run['job_id'])) + ' --instance <instance>'
    on_job = ' ' + shlex.quote(str(run_work_id(run) or '<job>')) + ' --instance <instance>'
    for stage in _rows(run.get('stages')):
        attempt = stage.get('attempt_id')
        if not attempt:
            continue
        diagnostic = _diagnostic(stage, attempt)
        declaration = _mapping(diagnostic.get(_DECLARATION_MEMBER))
        ending = _declared_fact(declaration, 'declared_ending')
        runtime = _mapping(stage.get('runtime'))
        phase = shlex.quote(str(stage.get('kind', stage['stage_id'])))
        # 05L-D round 4 (C-d): a managed integration's remaining templates below name
        # the real selector too, when the reader knows its instance.
        managed = stage.get('kind') == 'integration' and managed_integration is True
        target = (common if not managed or installed is None
                  else ' ' + shlex.quote(str(run['job_id'])) + ' --instance ' + shlex.quote(shlex.split(installed([]))[-1])) + ' --phase ' + phase
        exact = target + ' --attempt ' + shlex.quote(attempt)
        evidence = _mapping(_mapping(row.get('credential_recovery')).get(attempt))
        if (answered_recovery_pending(row, stage) or evidence.get('state') == 'initializing' or runtime.get('execution_runtime') == 'uncertain'
                or _mapping(stage.get('allocation')).get('allocation_state') == 'recovery-required'
                or ending in ('verification-failed', 'provider-failed') or runtime.get('provider_failure')):
            actions = [action for action in actions if action.get('phase') != stage['stage_id']]
        if answered_recovery_pending(row, stage):
            intent = row['recovery_endings'][attempt]['intent']
            actions.append(dict(phase=stage['stage_id'], reason='Answered implementation ending pending after runtime loss; select the retained Git head',
                command='run recover-answered' + common + ' --episode ' + str(stage['episode'])
                        + ' --attempt ' + shlex.quote(attempt) + ' --manifest ' + shlex.quote(intent['terminal_manifest_digest'])
                        + ' --head <retained-head>'))
        elif evidence.get('state') == 'initializing':
            receipt = shlex.quote(str(evidence.get('receipt_id', '<receipt-unavailable>')))
            actions.append(dict(phase=stage['stage_id'], reason='Failed credential initialization; explicit withdrawal, no automatic retry',
                command='run credential-recovery-withdraw --control <control-store> --attempt ' + shlex.quote(attempt)
                        + ' --receipt ' + receipt + ' --decision <owner-decision-id>'))
        elif (stage.get('kind') == 'integration' and managed_integration is not True and 'runtime_id' in runtime
                and runtime.get('cleanup') == 'pending'
                and (runtime.get('execution_runtime') == 'uncertain'
                     or _mapping(stage.get('allocation')).get('allocation_state') == 'recovery-required'
                     or (runtime.get('execution_runtime') == 'destroyed' and runtime.get('runtime_id') is None))):
            # 05L-D (owner ruling 2026-12-17): A DIRECT INTEGRATION IS SETTLED FROM
            # DOCKER'S ANSWER for its start's journalled container name, by the
            # serving manager on its tick. It is never sent to a removal preview
            # and no owner confirms an absence. What status offers is the one
            # complete installed command that does the pending step now: the
            # reconciler's own command while the runtime is not settled, the integration's
            # own ending once it is recorded stopped, absent or never started.
            if runtime.get('execution_runtime') in ('quiescent', 'destroyed'):
                actions.append(_owner_action(installed, ['attempt', 'end-integration', '--attempt', shlex.quote(attempt)], phase=stage['stage_id'],
                                             reason=('Integration start started nothing' if runtime.get('runtime_id') is None
                                                     else 'Integration runtime recorded ' + ('stopped' if runtime.get('execution_runtime') == 'quiescent' else 'absent'))
                                                    + '; end the attempt to retire and release it'))
            else:
                actions.append(_owner_action(installed, ['attempt', 'resolve-start', '--attempt', shlex.quote(attempt)], phase=stage['stage_id'],
                                             reason="Integration runtime is not settled yet; the serving manager settles it from Docker's answer for its container name on its next tick, and this command does it now"))
        elif managed and (runtime.get('execution_runtime') == 'uncertain' or _mapping(stage.get('allocation')).get('allocation_state') == 'recovery-required'):
            # 05L-D round 4 (C-d): WHAT WORKS FOR A MANAGED INTEGRATION depends on whether
            # its phase attempt names a runtime (`owner_settlement._managed_recovery`,
            # the same rule). The previewed removal recovers neither case, so it is
            # never offered. Every command is the installed one, complete for this instance.
            if runtime.get('runtime_id') is not None:
                # Round 5 (C-d): the renderer puts `--instance` ahead of `--json`, where status reads it (`command_errors.selecting`).
                actions.append(_owner_action(installed, ['status', '--json'], phase=stage['stage_id'],
                                             reason="Managed integration apply is held for recovery and no supported command recovers it; the serving manager's next "
                                                    'tick asks Docker about its runtime and a running apply goes on, and one that stopped without an '
                                                    'answer needs human inspection on the host. This command only reads the record'))
            else:
                actions.append(_owner_action(installed, ['job', 'cancel', shlex.quote(str(run_work_id(run) or run['job_id'])), '--reason', '<why>'],
                                             phase=stage['stage_id'], template=['<why>'],
                                             reason='Managed integration preparation is held for recovery and no supported command recovers it (the '
                                                    "phase's recorded reason says what the manager found). Cancelling ends this Job; the serving "
                                                    'manager then stops and removes its integration workers through Docker and releases the held '
                                                    'integration capacity, and status prints a command for anything it could not clean up'))
        elif (runtime.get('execution_runtime') == 'destroyed' and runtime.get('cleanup') == 'pending'
                and ending is None and _mapping(stage.get('allocation')).get('allocation_state') == 'recovery-required'):
            actions.append(dict(phase=stage['stage_id'], blocked_dependency='reported pre-existing gap pending owner capture',
                reason='Admitted inspection only; destroyed runtime has no validated terminal exchange for settlement',
                command='status --instance <instance> --json'))
        elif runtime.get('execution_runtime') == 'uncertain' or _mapping(stage.get('allocation')).get('allocation_state') == 'recovery-required':
            # 03Y (fixed): a stopped sealed review with pending cleanup is
            # removed by the previewed settlement removal through its owner.
            actions.append(dict(phase=stage['stage_id'], reason=('Stopped sealed review with pending cleanup; preview, then run the admitted settlement removal'
                                        if frozen_kind_is(stage, 'review') and _mapping(row.get('recovery_outputs')).get(attempt) == 'sealed' and runtime.get('cleanup') == 'pending'
                                        else 'Runtime evidence uncertain; inspect exact attempt before choosing removal'),
                                command='run settlement-preview' + exact))
        elif (runtime.get('execution_runtime') in ('quiescent', 'destroyed') and pending_decision_settlement(stage)
                and any(item.get('act') == 'conclude' and item.get('outstanding') is True
                        and item.get('attempt_id') == attempt and item.get('category') == 'refused' for item in _rows(stage.get('deferral')))):
            actions = [action for action in actions if action.get('phase') != stage['stage_id']]
            actions.append(dict(phase=stage['stage_id'], reason='Finishing step refused; settle stopped custody and re-evaluate the retained ending',
                                command='run settle-attempt' + exact + ' --request-id <uuid>'))
        elif (_declared_fact(diagnostic, 'preparation_failure_recorded') is True and runtime.get('execution_runtime') == 'not-started'
                and not any(action.get('phase') == stage['stage_id'] for action in actions)):
            # 030 owns this recovery (answer resumes from the line's
            # checkpoint, cancel completes) when the stage already offers it;
            # otherwise cancellation is supported on this admitted Run.
            actions.append(dict(phase=stage['stage_id'], reason='Preparation failed before launch; owner may cancel',
                                command='job cancel' + on_job + ' --reason <text>'))
        elif ending in ('verification-failed', 'provider-failed') or runtime.get('provider_failure'):
            # The verification recovery owner requires an explicit settlement
            # receipt even when the runtime was already retained by cleanup.
            settle = ending == 'verification-failed' or pending_decision_settlement(stage)
            command = ('run settle-attempt' + exact + ' --request-id <uuid>; ' if settle else '')
            command += 'run start-phase' + target + ' --request-id <uuid> --body <answer>'
            actions.append(dict(phase=stage['stage_id'], reason='Provider failure: ' + str(runtime['provider_failure']) if runtime.get('provider_failure') else ending or 'Failure before launch', command=command))
    return actions


def referenced_run(document, summary):
    """040: a Job row carries a Run SUMMARY referencing `jobs`; the full Run
    is read from the document's `jobs` by id (one copy per document). A row
    carrying a full Run (no `reference`) is answered as is. Mirrors
    `work_views.run_document`; this module stays import-free of the product."""
    if not isinstance(summary, dict):
        return None
    if summary.get('reference') != 'jobs':
        return summary
    return next((run for run in _rows(_mapping(document).get('jobs')) if run.get('job_id') == summary.get('job_id')), None)


def job_row(document, job):
    """07F: the Job row (`work_views.job_projection`) whose acting Run is `job`, or None. Read from
    this document each time; nothing is kept between reads."""
    run_id = _mapping(job).get("job_id")
    return next((row for row in _rows(_mapping(document).get("job_rows"))
                 if run_id is not None and _mapping(row.get("acting_run")).get("job_id") == run_id), None)


def run_actions(row, run, phases, *, installed=None, managed_integration=False):
    """(decisions, actions) owed to the owner for this Run: `decisions`, the stages whose worker asked
    the owner (unable, awaiting an answer, a held ending), whose actions are exactly the three owner
    choices; otherwise the recovery actions from typed attempt evidence and the Job row's recovery
    records. An unreadable ending withdraws every act on its attempt and offers inspection only."""
    row = _mapping(row)
    stages = _rows(run.get('stages'))
    decisions = []
    for stage in stages:
        attempt = stage.get('attempt_id')
        declaration = _mapping(_diagnostic(stage, attempt).get(_DECLARATION_MEMBER))
        ending = _declared_fact(declaration, 'declared_ending')
        provider = _mapping(stage.get('runtime')).get('provider_failure')
        # Provider/verification faults have their own recovery, rather than
        # silently becoming the worker's explicit unable decision.
        unable = (_declared_fact(declaration, 'disposition') == 'unable'
                  and ending != 'verification-failed' and not provider
                  and (ending != 'provider-failed' or _declared_fact(declaration, 'failure_cause') is not None))
        special_recovery = (answered_recovery_pending(row, stage) or provider or _mapping(stage.get('allocation')).get('allocation_state') == 'recovery-required'
                            or _mapping(stage.get('runtime')).get('execution_runtime') == 'uncertain'
                            or any(_mapping(item.get('evidence')).get('attempt_id') == attempt for item in _rows(row.get('review_uncertainty'))))
        if not special_recovery and (unable or stage.get('state') == 'awaiting-answer' or held_ending(stage)):
            decisions.append(stage)
    common = ' ' + shlex.quote(str(run['job_id'])) + ' --instance <instance>'
    on_job = ' ' + shlex.quote(str(run_work_id(run) or '<job>')) + ' --instance <instance>'
    if decisions:
        # Exactly the three owner choices. The original phase/Run identifiers
        # occur only in detail and commands, never in the index words.
        stage = decisions[0]
        phase = str(stage.get('kind', stage['stage_id']))
        prerequisite = ('run settle-attempt' + common + ' --phase ' + shlex.quote(phase)
                        + ' --attempt ' + shlex.quote(str(stage['attempt_id'])) + ' --request-id <uuid>; '
                        if pending_decision_settlement(stage) else '')
        actions = [dict(choice='answer', command=(prerequisite.removesuffix('; ') if _held_code(stage).startswith('cleanup/') and prerequisite
                        else prerequisite + 'run start-phase' + common + ' --phase ' + shlex.quote(phase) + ' --request-id <uuid> --body <answer>')),
                   dict(choice='success', command=prerequisite + 'job mark-done' + on_job + ' --request-id <uuid> --reason <text>'),
                   dict(choice='failed', command='job cancel' + on_job + ' --reason <text>')]
    else:
        actions = recovery_actions(row, run, phases, installed=installed, managed_integration=managed_integration)
    for stage in stages:
        attempt = stage.get('attempt_id')
        recorded_ending = _mapping(_mapping(row.get('recovery_endings')).get(attempt)) if attempt else {}
        if recorded_ending.get('availability') == 'unavailable':
            # An unreadable ending is not "no ending": choices that would
            # settle or act on this attempt are withdrawn; only inspection.
            actions = [action for action in actions if action.get('phase') != stage['stage_id'] and attempt not in str(action.get('command', ''))]
            actions.append(dict(phase=stage['stage_id'], choice='inspect',
                                reason='Ending record unavailable (' + str(recorded_ending.get('reason', 'unreadable')) + '); inspect the exact attempt',
                                command='status --instance <instance> --json'))
    # 03Z: an accepted review interrupted at cleanup is no longer a blocked
    # dependency: `settle-attempt` settles its custody and the serving
    # manager then commits the accepted ending from that owner settlement.
    return decisions, actions


def row_decisions(row, run):
    """07F: the owner decisions only the Job row records (`work_views.job_projection`), as
    `[{phase, reason}]`: an unreadable ending record, an answered implementation ending pending after
    runtime loss, a failed credential initialization, a delivered review uncertainty item. They are
    the row's own recovery choices `run_actions` offers; typed attempt evidence is the headline's."""
    row = _mapping(row)
    owed = []
    for stage in _rows(_mapping(run).get('stages')):
        attempt = stage.get('attempt_id')
        if not attempt:
            continue
        ending = _mapping(_mapping(row.get('recovery_endings')).get(attempt))
        if ending.get('availability') == 'unavailable':
            owed.append(dict(phase=str(stage.get('stage_id')), reason='Ending record unavailable (' + _status_text(ending.get('reason', 'unreadable')) + '); inspect the exact attempt'))
        elif answered_recovery_pending(row, stage):
            owed.append(dict(phase=str(stage.get('stage_id')), reason='Answered implementation ending pending after runtime loss; select the retained Git head'))
        elif _mapping(_mapping(row.get('credential_recovery')).get(attempt)).get('state') == 'initializing':
            owed.append(dict(phase=str(stage.get('stage_id')), reason='Failed credential initialization; explicit withdrawal, no automatic retry'))
    if not _mapping(run).get('review_uncertainty'):  # 09V: a Run publishing its held item says it in its own exits
        for item in own_uncertainty(row, run):
            owed.append(dict(phase=_status_text(item.get('stage_id', 'review')), reason=UNCERTAINTY_HELD))
    return owed


# 09V: what a held review uncertainty item asks of the owner; its exits follow it (`decision_actions`).
UNCERTAINTY_HELD = ('Review uncertain, held for the owner: no automatic acceptance or retry; start another round with '
                    'a ruling, re-review the candidate with owner verification, or cancel')


def own_uncertainty(row, run):
    """07F: the row's review uncertainty items of THIS Run still held for the owner; a predecessor's never count for
    it, and 09V: neither does one the owner's Start or cancel answered (`state` answered)."""
    run_id = _mapping(run).get('job_id')
    return [item for item in _rows(_mapping(row).get('review_uncertainty'))
            if item.get('job_id') == run_id and item.get('state') != 'answered']


def run_word(document, job, phases, *, row=None):
    """07F (release 14.0): THE ONE derivation of a Run's word, `(word, reason)`. The TUI and viewer rows,
    `stack status`, `status --json`'s `run_word` (`shared_job_view`), the installed `job status` and
    `job cancel` (all reading through the one `job_status.read`) get it from `job_view`,
    which calls this; none derives or rewrites it. Its inputs are the read document, the Run and the
    acting Job row (`job_row`).

    Precedence, strict and per Run, first match wins (`_job_headline` is the ordered chain):
      1. terminal or decision: the Run's final disposition (COMPLETED, DONE, SUPERSEDED, CLOSED, declined,
         replacement refused), FAILED, a correction pending admission (WAITING), a closed prerequisite (BLOCKED), DECISION, ANSWER
         RECORDED, CANCELLED and CANCELLATION REQUESTED. FAILED comes first (DESIGN failure-first rule); a
         pending or held `kind=recovery` decision, and one only the Job row records (`row_decisions`), is
         otherwise DECISION whatever this Run's other phases do; a phase's own owner
         action while ANOTHER phase is admitted or running keeps the Run moving (M386388), the action
         staying in its detail;
      2. confirmed running (IN PROGRESS) of a phase whose attempt is not itself held; positive runtime
         evidence wins over missing admission evidence;
      3. hold of an attempt (WAITING: a paused account or a changed account mapping), over any admission;
      4. admission (ADMITTED: an admitted phase, or a queued one on a committed reservation);
      5. HOST, design approval, budget, a frozen review or exited agent with a recorded refusal (BLOCKED),
         an exited agent with none (HANDOFF), a capacity wait
         (WAITING), AWAITING ASSIGNMENT;
      6. QUEUED;
      7. UNKNOWN, always with a reason naming the phase (unconfirmed running, admission evidence missing);
      then the completed and answered words, and UNKNOWN with its reason when nothing places the Run.
    Nothing is stored."""
    if row is None:
        row = job_row(document, job)
    word, reason = _job_headline(job, phases, display=job_display(document, job), owed=decision_actions(job, phases),
                                 recovery=row_decisions(row, job), exits=exit_instants(document),
                                 observed_at=_mapping(document).get("observed_at"))
    return word, reason


def shared_job_view(document, row, *, now=None, installed=None, managed_integration=False):
    """Job index presentation over the shared join; old Run wire facts stay intact.

    Commands are owner choices, never effects of observing. A read carries the
    evidence timestamp so refresh and offline clients can apply the same age
    rule without converting an old observation into current running evidence.
    07F: `run_word`/`run_reason` are `run_word`'s, for every row with a Run.
    """
    run = referenced_run(document, row.get('acting_run'))
    word = row.get('job_word')
    result = dict(job_word=word, run_word=None, run_reason=None, next_actions=[], causes=[],
                  evidence_state=row.get('observation_state', 'unavailable'))
    if not isinstance(run, dict):
        if word != 'ACTIVE':
            return result
        return dict(result, run_word='UNKNOWN', run_reason='the acting Run is not in this observation', evidence_state='unavailable')
    observed = job_view(document, run, row=row)
    result.update(run_word=observed['headline'], run_reason=observed['headline_reason'])
    if word != 'ACTIVE':
        return result
    if now is not None and stale_ages(observation_age(document.get('observed_at'), now)):
        result['evidence_state'] = 'stale'
    for stage in _rows(run.get('stages')):
        attempt = stage.get('attempt_id')
        if attempt:
            result['causes'].append(dict(run_id=run['job_id'], stage_id=stage['stage_id'], attempt_id=attempt,
                                        recorded=attempt_cause_lines(stage, attempt) + ([str(_declared_fact(_diagnostic(stage, attempt), 'preparation_failure_message'))]
                                            if _declared_fact(_diagnostic(stage, attempt), 'preparation_failure_recorded') is True else []) + ([_mapping(stage.get('runtime'))['model_attribution']]
                                            if _mapping(stage.get('runtime')).get('provider_failure') and _mapping(stage.get('runtime')).get('model_attribution') else []),
                                        refusals=outstanding_refusals(stage),
                                        **({'commands': refresh_commands(stage), 'exits': refresh_exits(stage)} if refresh_exits(stage) else {})))
    result['next_actions'] = run_actions(row, run, observed['phases'], installed=installed, managed_integration=managed_integration)[1]
    return result


def project_jobs(document, *, now=None, installed=None, managed_integration=False):
    """Annotate Job rows without mutating the original snapshot or Run records.

    05L round 9: `installed` renders an owner command complete for the instance
    the reader read (`_owner_action`); `managed_integration` is the deployment's
    own word on who ends its integration attempts. A document with no Job rows (a read with no
    Authority catalog) is returned as it is."""
    if 'job_rows' not in document:
        return document
    return dict(document, job_rows=[dict(row, **shared_job_view(document, row, now=now, installed=installed, managed_integration=managed_integration))
                                    for row in document.get('job_rows', [])])


# 094 (owner 2026-12-22): THE IMPLEMENTER/REVIEWER EXCHANGE IN PLAIN WORDS.
# `run_rounds` is the one composer of a Run's rounds: the status read's own
# phase words (state, time, worker) and what each attempt handed in, as the
# recorded exchange holds it (`job_status.read_rounds`, from
# `run_progress.exchange`). `rounds_lines` is the one renderer: the TUI
# Details (wrapped to the screen) and `job rounds` print its lines, whole.
ROUNDS_SCHEMA = "baton.job-rounds/1"
_ENDING_WORDS = {
    "superseded-by-correction": "replaced by a correction round",
    "owner-started": "replaced when the owner started the phase again",
    "resume-discarded": "its resumed turn was discarded; a fresh attempt followed",
    "abandoned-after-restart": "abandoned after a restart",
    "abandoned-after-exclusion": "abandoned by the owner",
    "claim-refused": "never started (its claim was refused)",
    "declined": "never started (declined)",
    "expired": "never started (its offer expired)",
    "settlement-expired": "never started (its settlement expired)"}
_STATE_WORDS = {"completed": "finished", "answering": "handing in its result", "exceptional": "stopped",
                "cancelled": "cancelled", "failed": "failed", "running": "running", "queued": "waiting to start",
                "blocked": "waiting for an earlier phase"}


def _plain(word):
    return str(word).replace("-", " ").replace("_", " ")


def _attempt_outcome(recorded, stage, reviewer):
    verdicts = recorded.get("verdicts") or []
    if reviewer and verdicts:
        return _plain(verdicts[-1]["disposition"])
    ending = recorded.get("ending")
    if ending:
        return _ENDING_WORDS.get(ending, _plain(ending))
    if recorded.get("attempt_id") == stage.get("attempt_id"):
        state = stage.get("state")
        return _STATE_WORDS.get(state, _plain(state or UNKNOWN))
    return "no ending recorded"


def _round_attempt(stage, made, recorded, round_number, executed=None):
    """One attempt of round ROUND_NUMBER. `duration` is only the measured provider time (an attempt opens when its
    phase is submitted, so its opened-to-ended span can include waiting for an earlier phase); `opened_at` and
    `ended_at` are the recorded instants, named as such. 09R (DESIGN: facts bound to the exact attempt): `worker` is
    the worker its own provider-session record names, `execution` its own provider invocation's `{started_at,
    ended_at}` (`executed`, by attempt id, from `stage_timing`'s attributed invocation), each None without that
    evidence; `delivered` the mail its launch delivery carried; 09W: `published` the mail published to it during its
    turn and `handled` the mail its catch-up marked handled."""
    reviewer = bool(made.get("review"))
    session = _session_of(stage, recorded.get("attempt_id"))
    timing = (executed or {}).get(recorded.get("attempt_id")) or {}
    ran = timing.get("running") if timing.get("running") not in (None, UNKNOWN) else None
    held = {"round": round_number, "phase": made.get("stage_id"), "kind": made.get("kind"),
            "role": "Review" if reviewer else "Implementer" if made.get("producer") else _plain(made.get("kind")).capitalize(),
            "attempt": recorded.get("attempt_id"), "episode": recorded.get("episode"),
            "opened_at": recorded.get("opened_at"), "ended_at": recorded.get("ended_at"),
            "worker": session.get("worker_id"), "yielded": bool(recorded.get("yielded")),
            "execution": _execution(stage, recorded, timing),
            "delivered": recorded.get("delivered"), "published": recorded.get("published"), "handled": recorded.get("handled"),
            "duration": (_session_time(session) if session else None) or ran or "time not measured",
            "cost": _session_cost(session) if session else None,
            "outcome": _attempt_outcome(recorded, stage, reviewer), "problem": recorded.get("problem"),
            "report": recorded.get("report")}
    if reviewer:
        held["verdicts"] = [dict(one) for one in recorded.get("verdicts") or []]
    return held


def _execution(stage, recorded, timing):
    """09R (owner 2026-12-23): an attempt's evidenced execution interval, `{started_at, ended_at, running}`, or None
    without an attributed invocation start. It ends when `attempt_ended_at` says the attempt ended (its instant
    may be unrecorded: `ended_at` None); only an attempt that has not ended is `running`."""
    if not timing.get("started_at"):
        return None
    ended, end = attempt_ended_at(stage, recorded, timing)
    return {"started_at": timing["started_at"], "ended_at": end, "running": not ended}


def attempt_ended_at(stage, recorded, timing=None):
    """09U (owner 2026-12-24): THE one reading of when an attempt of any kind ended, `(ended, instant)`: its
    provider invocation's end, else its terminal record -- its episode's recorded end or ending, or, for the
    stage's current attempt, the stage's terminal state, its exchange's terminal record (any ending, e.g.
    answered with disposition completed) or its observed agent exit (`observed_agent_exit`: runtime quiescent,
    destroyed or absent). A terminal record without an instant ends the attempt with `instant` None; only an
    attempt with none of these has not ended."""
    stage, recorded = _mapping(stage), _mapping(recorded)
    end = _mapping(timing).get("ended_at") or recorded.get("ended_at")
    if end is not None or recorded.get("ending") is not None:
        return True, end
    if stage.get("attempt_id") != recorded.get("attempt_id") or recorded.get("attempt_id") is None:
        return False, None
    return (stage.get("state") in TERMINAL_STATES or type(_mapping(stage.get("exchange")).get("terminal")) is dict
            or observed_agent_exit(stage)), None


def _review_round(review, producers):
    """The round a review attempt belongs to: that of the producer attempt its verdict judged (the reviewed
    checkpoint's writer); with no verdict naming one, the producer attempt opened last before it."""
    judged = [one.get("reviewed_attempt") for one in review.get("verdicts") or [] if one.get("reviewed_attempt")]
    for index, one in enumerate(producers):
        if judged and one.get("attempt_id") == judged[-1]:
            return index + 1
    return max([index + 1 for index, one in enumerate(producers) if str(one.get("opened_at")) <= str(review.get("opened_at"))] or [1])


def run_rounds(document, job, recorded, *, seen=None, unavailable=None, work=None):
    """094: one Run's rounds (schema `baton.job-rounds/1`). `recorded` is the
    Run's recorded exchange (`run_progress.exchange`), or None with
    `unavailable` saying why it could not be read; `seen` is the Run's
    `job_view` when the caller has it; `work` the Job's display id when the
    caller knows it. Every phase keeps its head facts; each exchange (a
    producer phase and the review that judges it, `stage_roles`' pairing as
    the exchange records it) numbers its rounds by the producer's attempts,
    and a review attempt belongs to the round of the attempt it judged. Pure."""
    seen = seen or job_view(document, job)
    stages = {stage.get("stage_id"): stage for stage in _rows(_mapping(job).get("stages"))}
    # 09R: the one attempt per phase whose provider invocation is attributed (`stage_timing`), by attempt id.
    executed = {phase["attempt_id"]: phase["timing"] for phase in seen.get("phases", [])
                if _mapping(phase.get("timing")).get("invocation_valid") and type(phase.get("attempt_id")) is str}
    taken = {one["stage_id"]: one for one in _rows(_mapping(recorded).get("stages"))}
    exchanges, placed = [], {}
    for checked in taken.values():
        made = next((one for one in taken.values() if checked.get("judges") is not None and one.get("kind") == checked["judges"]), None)
        if not checked.get("review") or made is None or made["stage_id"] in placed:
            continue
        rounds = {}
        for index, one in enumerate(made["attempts"]):
            rounds.setdefault(index + 1, []).append(_round_attempt(stages.get(made["stage_id"], made), made, one, index + 1, executed))
        for one in checked["attempts"]:
            number = _review_round(one, made["attempts"])
            rounds.setdefault(number, []).append(_round_attempt(stages.get(checked["stage_id"], checked), checked, one, number, executed))
        members = [made["stage_id"], checked["stage_id"]]
        exchanges.append({"phases": members, "rounds": [{"round": number, "attempts": sorted(
            rounds[number], key=lambda one: (one["phase"] == checked["stage_id"], str(one["opened_at"])))} for number in sorted(rounds)]})
        placed.update((member, len(exchanges) - 1) for member in members)
    for stage_id, made in taken.items():
        if stage_id not in placed and made["attempts"]:
            exchanges.append({"phases": [stage_id], "rounds": [
                {"round": index + 1, "attempts": [_round_attempt(stages.get(stage_id, made), made, one, index + 1, executed)]}
                for index, one in enumerate(made["attempts"])]})
            placed[stage_id] = len(exchanges) - 1
    phases = []
    for phase in seen.get("phases", []):
        stage_id = phase.get("stage_id")
        story = exchanges[placed[stage_id]] if stage_id in placed else {"rounds": []}
        mine = [one["round"] for one in story["rounds"] for attempt in one["attempts"] if attempt["phase"] == stage_id]
        phases.append({"phase": stage_id, "label": phase.get("phase_label") or phase.get("kind"), "kind": phase.get("kind"),
                       # The read model's own words for where the phase is (held, stopped, awaiting design approval, ...).
                       "state": str(phase.get("row_position") or _STATE_WORDS.get(phase.get("state"), _plain(phase.get("state") or UNKNOWN))),
                       "round": max(mine) if mine else None, "elapsed": phase.get("duration"),
                       "worker": phase.get("served_by"), "exchange": placed.get(stage_id),
                       "caps": phase_caps(job, phase.get("kind"))})
    return {"schema": ROUNDS_SCHEMA, "run": _mapping(job).get("job_id"), "job": work or seen.get("work_display") or seen.get("work_id"),
            "phases": phases, "exchanges": exchanges if recorded is not None else [],
            "unavailable": None if recorded is not None else (unavailable or "the recorded exchange was not read")}


def phase_caps(job, kind):
    """099: `2 CPUs, 4 GiB`, the caps every attempt of the Run's phase `kind` runs with (frozen at the Job's admission,
    `worker_caps.admitted`), or None when the Run's published document carries no execution limits."""
    # A host phase (appended after a manual takeover) runs on no worker (review r1); 09H r1: a template stage KEYED
    # `host` is a published stage of the Run with a frozen kind, and shows its caps.
    if kind == "host" and not any(stage.get("kind") == kind and stage.get("stage_kind") is not None
                                  for stage in _rows(_mapping(job).get("stages"))):
        return None
    # 09H: read through the dependency-free `worker_caps` (08V), None for a malformed published row.
    held = _admitted_caps(_mapping(job).get("execution_limits"), kind)
    return None if held is None else _caps_text(held)


def owner_facts(facts):
    """094: the facts a phase owes the owner, in order -- each pending action, each verbatim command and the
    fact that introduces a command (a no-progress nomination, a paused account's wait) -- for the plain Details."""
    facts = list(facts)
    return [fact for at, fact in enumerate(facts)
            if is_command_fact(fact) or str(fact).startswith(PENDING_ACTION) or (at + 1 < len(facts) and is_command_fact(facts[at + 1]))]


def phase_head(phase):
    """094: a phase's head line: where it is (the read model's row words), round N, elapsed, worker (provider model@level)."""
    words = [phase["state"]]
    if phase.get("round"):
        words.append("round " + str(phase["round"]))
    if phase.get("elapsed") and phase["elapsed"] != "duration unknown":
        words.append(str(phase["elapsed"]))
    if phase.get("worker"):
        words.append(str(phase["worker"]))
    if phase.get("caps"):
        words.append("caps " + str(phase["caps"]))
    return " · ".join(words)


def _file_lines(label, held):
    """A retained text whole, line by line, or its absence in plain words with its path."""
    if held.get("text") is not None:
        return [(1, label + ":")] + [(2, line) for line in held["text"].rstrip("\n").split("\n")]
    return [(1, label + " not shown: " + str(held.get("problem") or "not recorded")
             + ((" — " + str(held["path"])) if held.get("path") else ""))]


def _attempt_lines(attempt, *, findings=None):
    """One attempt's lines; 09R: `findings(verdict)`, when given, takes each verdict's readable findings out of
    these lines (the Details number them as sections of their own, `attempt_sections`)."""
    facts = [one for one in (attempt.get("duration"), attempt.get("cost"), attempt.get("outcome")) if one]
    lines = [(0, attempt["role"] + ": " + ", ".join(facts))]
    if attempt.get("problem"):
        lines.append((1, "Its records could not be read: " + str(attempt["problem"])))
    report = attempt.get("report")
    if "verdicts" in attempt:
        if not attempt["verdicts"] and not attempt.get("problem"):
            lines.append((1, "No verdict is recorded for this review."))
        for verdict in attempt["verdicts"]:
            lines.append((1, "Verdict: " + _plain(verdict["disposition"]) + " (" + str(verdict.get("recorded_at")) + ")"))
            held = verdict.get("findings") or {}
            if findings is None or held.get("text") is None:
                lines.extend(_file_lines("Findings", held))
            else:
                findings(verdict)
    elif report is None:
        if not attempt.get("problem"):
            lines.append((1, "No report: this attempt handed in no result."))
        return lines
    else:
        lines.extend(_file_lines("Report", {"text": report["recap"]} if report.get("recap") is not None
                                 else {"problem": "the result carries no report"}))
    if findings is not None:
        return lines
    return lines + attachment_lines(attempt)


def attachment_lines(attempt):
    """`[(depth, text)]`: each file the attempt's retained response lists, whole, then why any could not be read."""
    report = attempt.get("report") or {}
    lines = [line for one in report.get("files") or [] for line in _file_lines(str(one["name"]), one)]
    if report.get("problem"):
        lines.append((1, "Its attached files could not be read: " + str(report["problem"])))
    return lines


# 09R: where one finding of a review's prose starts: a numbered item (`1.`, `2)`, `F3`, `Finding 4`), a bullet or a
# Markdown heading, optionally bold. Prose with none of them is one unnumbered block: no count is claimed for it.
_FINDING_START = re.compile(r"\s*(?:#{1,6}\s+)?(?:\*\*)?(?:(?:F|Finding\s*)\d+\b|\d+[.)](?:\s|$)|[-*•]\s)", re.IGNORECASE)


def finding_blocks(text):
    """09R (owner 2026-12-23): a review's findings prose as `[(number, [line, ...])]`, one block per marked finding,
    each line whole and in order; text before the first finding, or prose marking none ("Accepted. No findings."),
    is an unnumbered block (number None)."""
    lines = str(text).rstrip("\n").split("\n")
    starts = [at for at, line in enumerate(lines) if _FINDING_START.match(line)]
    if not starts:
        return [(None, lines)] if any(line.strip() for line in lines) else []
    blocks, number = [], 0
    if starts[0] > 0:
        blocks.append((None, lines[:starts[0]]))
    for index, at in enumerate(starts):
        number += 1
        blocks.append((number, lines[at:starts[index + 1] if index + 1 < len(starts) else len(lines)]))
    trimmed = []
    for number, block in blocks:
        while block and not block[-1].strip():
            block = block[:-1]
        if block:
            trimmed.append((number, block))
    return trimmed


def finding_count(attempt):
    """09R: how many marked findings an attempt's verdicts carry (`finding_blocks`), or None when none is readable
    or none is marked (prose is no count)."""
    texts = [(one.get("findings") or {}).get("text") for one in attempt.get("verdicts") or []]
    count = sum(1 for one in texts if isinstance(one, str) for number, _ in finding_blocks(one) if number)
    return count or None


def attempt_sections(attempt):
    """09R: what one attempt handed in as the Details Result sections `[(title, [(depth, text)])]`: its line with
    its report or verdicts (`rounds_lines`' words), each finding numbered as a section of its own, then each
    attached file -- the places a reader jumps between."""
    numbered = []
    head = _attempt_lines(attempt, findings=numbered.append)
    sections = [("Result", head)]
    for verdict in numbered:
        for number, block in finding_blocks(verdict["findings"]["text"]):
            sections.append(("Finding %d" % number if number else "Findings", [(1, line) for line in block]))
    for depth, text in attachment_lines(attempt):
        if depth == 1:          # each file's own first line (`_file_lines`) or the unread-files line opens a section
            sections.append(("Attachments" if text.startswith("Its attached files") else text.split(" not shown:")[0].rstrip(":"), []))
        sections[-1][1].append((depth, text))
    return sections


def rounds_lines(rounds, phase=None):
    """094: `[(depth, text)]`, every round of the exchange `phase` belongs to (every
    exchange when None), in order: each attempt's line (time, cost, outcome), then
    what it handed in, whole. Callers indent by depth and wrap; nothing is cut."""
    if rounds.get("unavailable"):
        return [(0, "Rounds not shown: " + rounds["unavailable"])]
    exchanges = rounds["exchanges"]
    if phase is not None:
        exchanges = [one for one in exchanges if phase in one["phases"]]
    lines = []
    for exchange in exchanges:
        for one in exchange["rounds"]:
            lines.append((0, "Round " + str(one["round"])))
            lines.extend((depth + 1, text) for attempt in one["attempts"] for depth, text in _attempt_lines(attempt))
    return lines or [(0, "Nothing handed in is recorded for this phase; d shows its diagnostics.")]
