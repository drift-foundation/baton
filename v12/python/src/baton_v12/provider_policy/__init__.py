"""Closed provider policy shared by composition and the delivered worker.

Standard-library only, like source_profiles: images receive this package under
its own name. New policy selection is explicit; legacy documents never enter
this module. A provider absent from REALIZATIONS cannot be composed.
"""
from copy import deepcopy
import hashlib
import json
import os

from .codex import SUPPORTED_BUILDS as CODEX_BUILDS

POLICY = {
    "schema": "baton.worker-tool-policy/2",
    "interaction": "noninteractive-one-prompt-one-process",
    "tool_permission": "full-inside-container",
    "provider_sandbox": "none-container-boundary",
    "user_configuration": "adapter-composed-only",
    "credentials": "delivered-no-ambient-no-operator-writes",
    "environment": "closed-composed",
    "ephemera": "fresh-per-child",
    "model_substitution": "none",
}
HOME = "/run/baton/provider-home"
ENVIRONMENT = {"HOME": HOME, "PATH": "/usr/local/bin:/usr/bin:/bin",
               "TMPDIR": "fresh", "XDG_CACHE_HOME": "fresh",
               "PYTHONPYCACHEPREFIX": "fresh"}
# Each policy member has one concrete realization. Unknown providers and
# selected values refuse rather than inheriting another provider's flags.
REALIZATIONS = {
    "claude": {
        "interaction": {"program": "claude", "before_permissions": ["--print"],
                        "after_permissions": ["--output-format", "json"]},
        "tool_permission": ["--dangerously-skip-permissions"],
        "provider_sandbox": "container",
        "user_configuration": "private-home-managed-worker-instructions",
        "credentials": {"mode": "mounted-readonly", "path": ".claude/.credentials.json"},
        "environment": dict(ENVIRONMENT, CLAUDE_CODE_DISABLE_BACKGROUND_TASKS="1"),
        "ephemera": "fresh-scratch-roots",
        "model_substitution": {"selector_argument": "--model", "fallback": None},
    },
}
# Pinned 0.169.0 inventory and authenticated detached-probe path evidence.
# This source mapping is not native image/engine qualification.
REALIZATIONS["codex"] = {
    "interaction": {"program": "codex", "before_permissions": ["exec"],
                    "after_permissions": ["--ignore-user-config", "--ignore-rules", "--json"]},
    "tool_permission": ["--dangerously-bypass-approvals-and-sandbox"],
    "provider_sandbox": "container",
    "user_configuration": "private-home-managed-worker-instructions",
    # Work 00H: each new Codex attempt receives the CURRENT credential of its
    # assigned subscription, including on a retained home; only the credential
    # leaf is replaced, so conversation and workspace state are preserved.
    "credentials": {"mode": "seeded-refreshed", "path": "codex/auth.json"},
    "environment": dict(ENVIRONMENT, CODEX_HOME=HOME + "/codex"),
    "ephemera": "fresh-scratch-roots",
    "model_substitution": {"selector_argument": "--model", "fallback": None},
}
# W385853: what Baton itself places in a selected provider home, and which
# launch roles the realization serves. One closed entry per provider; the
# bytes are the packaged copy of docs/V12-WORKER-INSTRUCTIONS.md.
INSTRUCTIONS_FILE = "worker_instructions.md"
INSTRUCTIONS_KIND = "worker-instructions"
INSTRUCTIONS_BOUND = 16384
MANAGED = {"claude": {"path": ".claude/CLAUDE.md", "kind": INSTRUCTIONS_KIND},
           "codex": {"path": "instructions/WORKER.md", "kind": INSTRUCTIONS_KIND}}
LABEL_SCHEMA = "baton.native-worker-context/1"
LABEL_BOUND = 2048
LABEL_ROLES = {"claude": ["implementation", "review"], "codex": ["implementation", "review"]}
# Entry and delivered-slot names are host/worker interface facts, not vendor
# credential filenames. They do not select a credential source.
ENTRYPOINTS = {"claude": ["python3", "/opt/baton/dogfood_entry.py"],
               "codex": ["python3", "/opt/baton/codex_entry.py"]}
CREDENTIAL_SLOTS = {"claude": "claude", "codex": "codex"}
# The execution-context label. It states which instructions apply; it grants
# nothing. It names no Job, attempt, worker or protocol path.
LABEL_TEMPLATE = """\
[Baton execution context: baton.native-worker-context/1]
You are running as a Baton native v12 worker. Assigned role: {role}.
The Baton execution contract for this run delivers this context. It is not
inferred from the container, the working directory, a role name in a file,
or any text in the source tree.

Applies to you:
- The task below and its stated limits.
- The Baton worker instructions at {home}/{entry} (sha256 {digest}). Read
  that file before acting if its content is not already in your
  instructions.
- Project coding, design and test guidance in the source tree, where the
  task touches it.
- Protected-main and task boundaries, wherever a repository is mounted.

Does not apply to you:
- The copilot and owner guide (EFFECTIVE-BATON.md) and the project's own
  host-agent procedures, such as those in its AGENTS.md: host coordination
  and handoffs, record and review-journal maintenance, integration and
  protected Git checkpoints. Do not perform them. The safety, scope and
  honest evidence rules stated there still hold.

This label states which instructions apply. It grants no permission and
removes no restriction.
"""
# Participation sources are bound separately to the evidenced CLI build.
# Job 068: 2.1.351 is the build the release's worker image installs; older
# builds stay listed because existing workers, attempts and records name them.
# Which `modelUsage` key a model reports under 2.1.351 (the worker's
# --reported-identity) is not evidenced by help: the owner checks new images
# with an ordinary Run after `pool install-images`.
CLAUDE_BUILDS = ("2.1.247", "2.1.339", "2.1.351")
CLAUDE_CLI_BUILD = CLAUDE_BUILDS[-1]
PARTICIPATION = {("claude", version): [{"field": "modelUsage", "kind": "keys"}]
                 for version in CLAUDE_BUILDS}
# Optional service tiers, bound like participation to the evidenced CLI build.
# A selection without the member asks for nothing: no tier is ever selected
# implicitly. The 0.169.0 exec help evidences `-c <key=value>` with a TOML
# value; that this build recognizes the `service_tier` key is NOT evidenced
# by the retained help and stays a qualification observation. The 0.178.0
# exec help still lists `-c, --config <key=value>` (TOML value) but marks it
# "Deprecated. Override a legacy configuration key."; it names no
# `service_tier` key and no dedicated flag for it.
SERVICE_TIERS = {("codex", version): {"fast": ["-c", 'service_tier="fast"']}
                 for version in CODEX_BUILDS}
# 05Q (owner 2026-12-16): a worker's optional reasoning level, passed on every
# fresh and resumed turn. Which levels a model supports is the shipped model
# catalog's per-family table (job_manager/model-catalog.json), checked when a
# worker is composed; this closed table only spells the argv. Codex takes the
# config key `model_reasoning_effort` through `-c <key=value>` (TOML value;
# levels from `codex debug models`); Claude Code takes `--effort <level>`
# (Claude Code docs, model-config "Adjust effort level"). Neither is
# evidenced by a retained 0.169.0/0.174.0/2.1.247/2.1.339 help. Job 068: the
# retained 2.1.351 help lists `--effort <level>` with (low, medium, high,
# xhigh, max), and the retained 0.178.0 exec help names the key
# (`-c model_reasoning_effort`, under `--remote`) while marking `-c`
# deprecated and offering no dedicated exec flag. That a build SERVES the
# level it was asked for stays a qualification observation, as the service
# tier is. Unset is spelled by omitting it: argv is unchanged.
REASONING_ARGUMENTS = {"codex": ["-c", 'model_reasoning_effort="{level}"'], "claude": ["--effort", "{level}"]}


class PolicyRefusal(ValueError):
    pass


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def content_named(profile, prefix, *, digest=digest):
    """W02W: THE ONE RULE naming a composed runtime profile by its content -- PREFIX, a dash and the hex of the
    digest of every member but the name (`tools.next_run_bindings.content_named` reads it with the contracts
    digest; a provider delivery recomposed for an assignment reads it here)."""
    return dict(profile, name=prefix + "-" + digest({key: value for key, value in profile.items()
                                                     if key != "name"})[7:])


def _text(value, what):
    if type(value) is not str or not value or len(value) > 256 or any(ord(c) < 32 for c in value):
        raise PolicyRefusal(what + " must be explicit bounded text")
    return value


def _sha256(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def worker_instructions():
    """The packaged worker-instruction bytes, or a refusal. Never a default."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), INSTRUCTIONS_FILE), "rb") as source:
            raw = source.read(INSTRUCTIONS_BOUND + 1)
    except OSError as failure:
        raise PolicyRefusal("packaged worker instructions are absent or unreadable") from failure
    if not raw or len(raw) > INSTRUCTIONS_BOUND:
        raise PolicyRefusal("packaged worker instructions are empty or exceed the delivery bound")
    return raw


def _managed_entries(provider):
    raw = worker_instructions()
    return [dict(MANAGED[provider], sha256=_sha256(raw), bytes=len(raw))]


def _context_label(provider, *, research=False, design=False):
    return {"schema": LABEL_SCHEMA, "template_sha256": _sha256(LABEL_TEMPLATE.encode()),
            "placement": "prompt-prefix", "roles": ["design"] if design else ["research"] if research else list(LABEL_ROLES[provider]), "bound": LABEL_BOUND}


def launch_roles(document):
    """084L3 (owner Round 12: "workers can fulfil any role"; owner 2026-12-22: existing configurations load unchanged):
    THE ROLES an adapter DOCUMENT launches -- its bound label's, and for a design adapter also its provider's ordinary
    label roles (`LABEL_ROLES`), the implementation and review launches a design worker serves in other lanes
    (`single_worker.lane_given`). The bound label itself is unchanged, so an installed design adapter keeps its identity."""
    bound = document.get("context_label") if type(document) is dict else None
    roles = list(bound["roles"]) if type(bound) is dict and type(bound.get("roles")) is list else []
    if type(document) is dict and document.get("design") is True and document.get("provider") in LABEL_ROLES:
        roles += [one for one in LABEL_ROLES[document["provider"]] if one not in roles]
    return roles


def managed_payloads(document):
    """(path, bytes, sha256) for home.prepare, checked against the adapter."""
    entries = document.get("managed_entries") if type(document) is dict else None
    if (type(entries) is not list or document.get("provider") not in MANAGED
            or entries != _managed_entries(document["provider"])):
        raise PolicyRefusal("managed entries are not this build's closed delivery")
    raw = worker_instructions()
    return [(one["path"], raw, one["sha256"]) for one in entries]


def context_label(document, role):
    """The exact label bytes for one adapter and launch role."""
    bound = document.get("context_label") if type(document) is dict else None
    provider = document.get("provider") if type(document) is dict else None
    if provider not in LABEL_ROLES or bound != _context_label(provider, **adapter_options(document)):
        raise PolicyRefusal("execution-context label is not this build's template")
    if type(role) is not str or role not in launch_roles(document):
        raise PolicyRefusal("launch role has no execution-context label")
    entries = [one for one in document.get("managed_entries", []) if type(one) is dict and one.get("kind") == INSTRUCTIONS_KIND]
    if len(entries) != 1 or type(document.get("home")) is not str:
        raise PolicyRefusal("execution-context label has no single worker-instructions entry")
    raw = LABEL_TEMPLATE.format(role=role, home=document["home"], entry=entries[0]["path"],
                                digest=entries[0]["sha256"].removeprefix("sha256:")).encode()
    if len(raw) > bound["bound"]:
        raise PolicyRefusal("execution-context label exceeds its bound")
    return raw


def labelled(document, role, prompt):
    """The prompt operand: label, one blank line, the unchanged prompt."""
    if type(prompt) is not str:
        raise PolicyRefusal("provider prompt must be text")
    return context_label(document, role).decode() + "\n" + prompt


def context_record(document, role):
    """What a worker reports and the manager recomputes for one turn."""
    entries = [one for one in document["managed_entries"] if one.get("kind") == INSTRUCTIONS_KIND]
    return {"schema": LABEL_SCHEMA, "role": role,
            "context_label_digest": _sha256(context_label(document, role)),
            "worker_instructions_digest": entries[0]["sha256"]}


def service_tier_arguments(provider, cli_build, tier):
    """The exact extra argv of one selected tier; an unset tier adds nothing."""
    if tier is None:
        return []
    known = SERVICE_TIERS.get((provider, cli_build), {})
    if type(tier) is not str or tier not in known:
        raise PolicyRefusal("selected service tier has no realization for this provider and CLI build")
    return list(known[tier])


def reasoning_level_arguments(provider, level):
    """05Q: the exact extra argv of one selected reasoning level; an unset
    level adds nothing. The level's support is the catalog's to check."""
    if level is None:
        return []
    if type(level) is not str:
        raise PolicyRefusal("a reasoning level is text, e.g. medium")
    if provider not in REASONING_ARGUMENTS:
        raise PolicyRefusal("selected provider has no reasoning-level realization")
    return [one.replace("{level}", level) for one in REASONING_ARGUMENTS[provider]]


# 084B1c: WHAT A WORKER IS (its provider account in an image at one CLI build) and WHAT AN ASSIGNMENT RUNS (the model
# and the identity its provider reports for it, together). A worker's own selection may omit the model pair: each
# assignment then names it (`attribution.assigned_selection`) before any argv is composed.
WORKER_MEMBERS = ("provider", "cli_build")
MODEL_MEMBERS = ("requested_model", "reported_identity")


def adapter_options(document):
    """084B1c: THE ONE READING of the variant options a composed adapter DOCUMENT was made with (`adapter`'s
    `research` and `design`), so a re-composition keeps them whatever the worker's role says."""
    return {"research": document.get("research") is True, "design": document.get("design") is True}


def selection(value):
    members = set(WORKER_MEMBERS) | set(MODEL_MEMBERS)
    # `service_tier` and `reasoning_level` (05Q) are the optional members.
    # Unset is spelled by omitting them, so a selection without either keeps
    # its existing bytes and digest.
    if type(value) is not dict or not set(WORKER_MEMBERS) <= set(value) <= members | {"service_tier", "reasoning_level"}:
        raise PolicyRefusal("provider selection requires provider and CLI build, and at most a model, its exact "
                            "reported identity, a service tier and a reasoning level")
    named = [key for key in MODEL_MEMBERS if key in value]
    if named and len(named) != len(MODEL_MEMBERS):
        raise PolicyRefusal("a selection names a model and its exact reported identity together, or neither")
    for key in sorted(set(WORKER_MEMBERS) | set(named)):
        _text(value[key], key)
    if value["provider"] not in REALIZATIONS:
        raise PolicyRefusal("selected provider has no supported policy realization")
    if "service_tier" in value:
        if value["service_tier"] is None:
            raise PolicyRefusal("an unset service tier is omitted, not null")
        service_tier_arguments(value["provider"], value["cli_build"], value["service_tier"])
    if "reasoning_level" in value:
        if value["reasoning_level"] is None:
            raise PolicyRefusal("an unset reasoning level is omitted, not null")
        reasoning_level_arguments(value["provider"], value["reasoning_level"])
    return dict(value)


def credential_slot(provider):
    if provider not in CREDENTIAL_SLOTS:
        raise PolicyRefusal("provider has no delivered credential slot")
    return CREDENTIAL_SLOTS[provider]


def validate_execution(document, role, provider_context=None):
    """Codex is fresh and serves only its bound context-label roles.

    Claude's existing integration behavior is separately owned (W386048).
    The caller first validates the adapter; this adds no alternative role list.
    """
    if role == "research" or document.get("research") is True:
        if role != "research" or document.get("research") is not True or provider_context is not None:
            raise PolicyRefusal("research requires its fresh report-only adapter")
    if document.get("provider") == "codex":
        if provider_context is not None or role not in launch_roles(document):
            raise PolicyRefusal("Codex requires a fresh launch in a declared label role")


def validate_credential_slots(document, slots, profile):
    if document.get("provider") == "codex":
        slot = credential_slot("codex")
        if slots != [slot] or type(profile) is not dict or set(profile) != {slot}:
            raise PolicyRefusal("Codex requires exactly its declared credential slot")


def adapter(selected, *, network, tool_policy=None, research=False, design=False):
    selected = selection(selected)
    policy = POLICY if tool_policy is None else tool_policy
    if policy != POLICY:
        raise PolicyRefusal("selected shared policy has no supported realization")
    provider = selected["provider"]
    realization = REALIZATIONS[provider]
    if set(realization) != set(POLICY) - {"schema"}:
        raise PolicyRefusal("provider realization does not cover the shared policy")
    if provider not in MANAGED or provider not in LABEL_ROLES or provider not in ENTRYPOINTS:
        raise PolicyRefusal("provider realization declares no instruction delivery")
    command = realization["interaction"]
    document = {
        "schema": "baton.single-implementation-adapter/2",
        "adapter_name": "docker-single-worker", "engine": "docker",
        "network": network, "entrypoint": list(ENTRYPOINTS[provider]),
        "provider": provider,
        "argv_policy": {"program": command["program"],
                        "fixed": [*command["before_permissions"], *realization["tool_permission"], *command["after_permissions"]],
                        "model_argument": realization["model_substitution"]["selector_argument"],
                        "prompt": "last", "fallback": None},
        "environment_policy": deepcopy(realization["environment"]),
        "home": HOME, "credential": deepcopy(realization["credentials"]),
        "managed_entries": _managed_entries(provider),
        "context_label": _context_label(provider),
        "participation_sources": deepcopy(PARTICIPATION.get((provider, selected["cli_build"]), [])),
        "implements_tool_policy": digest(POLICY),
        "realization": deepcopy(realization),
    }
    if design:
        if research:
            raise PolicyRefusal("design and research are distinct execution roles")
        document["design"] = True
        document["context_label"] = _context_label(provider, design=True)
    if research:
        if provider != "claude" or not document["participation_sources"]:
            raise PolicyRefusal("research requires a Claude build with evidenced model participation")
        document["research"] = True
        document["context_label"] = _context_label(provider, research=True)
        server = {"command": "/usr/bin/python3", "args": ["-Es", "/opt/baton/research_submission.py"]}
        document["argv_policy"]["fixed"] += ["--tools", "", "--strict-mcp-config", "--mcp-config",
            json.dumps({"mcpServers": {"baton": server}}, separators=(",", ":")), "--disable-slash-commands"]
    if "reasoning_level" in selected:
        # 05Q: present only when selected, like the service tier below.
        document["argv_policy"]["reasoning_level"] = {
            "requested": selected["reasoning_level"],
            "arguments": reasoning_level_arguments(provider, selected["reasoning_level"])}
    if "service_tier" in selected:
        # Present only when selected: the adapter digest of every existing
        # selection is unchanged, and a tiered one is a different identity.
        document["argv_policy"]["service_tier"] = {
            "requested": selected["service_tier"],
            "arguments": service_tier_arguments(provider, selected["cli_build"], selected["service_tier"])}
    return document


def validate_adapter(document, selected, *, adapter_digest, tool_policy_digest):
    if type(document) is not dict or digest(document) != adapter_digest:
        raise PolicyRefusal("adapter identity disagrees")
    if document.get("implements_tool_policy") != tool_policy_digest:
        raise PolicyRefusal("adapter implements a different Job tool policy")
    if selected.get("provider") == "claude" and document.get("credential") != REALIZATIONS["claude"]["credentials"]:
        raise PolicyRefusal("incompatible Claude manager/image credential contract; mounted-readonly delivery required")
    expected = adapter(selected, network=document.get("network"), **adapter_options(document))
    if document != expected:
        raise PolicyRefusal("adapter is not this build's selected realization")
    return deepcopy(document)


def argv(document, selected, prompt):
    selected = selection(selected)
    if document != adapter(selected, network=document.get("network"), **adapter_options(document)):
        raise PolicyRefusal("provider command policy disagrees")
    if "requested_model" not in selected:
        # 084B1c: a worker names no model; the assignment's selection (`attribution.assigned_selection`) does.
        raise PolicyRefusal("this assignment names no model and its worker names none; the provider is told one model")
    rule = document["argv_policy"]
    return [rule["program"], *rule["fixed"], rule["model_argument"], selected["requested_model"],
            *rule.get("reasoning_level", {}).get("arguments", []),
            *rule.get("service_tier", {}).get("arguments", []), prompt]


def delivery(binding, *, adapter_digest, profile_digest, tool_policy_digest,
             authority_uuid, job_id, worker_id, attempt_id):
    if type(binding) is not dict or set(binding) != {"selection", "adapter", "runtime_profile"}:
        raise PolicyRefusal("provider contract members disagree")
    selected = selection(binding["selection"])
    validate_adapter(binding["adapter"], selected,
                     adapter_digest=adapter_digest, tool_policy_digest=tool_policy_digest)
    profile = binding["runtime_profile"]
    if (type(profile) is not dict or profile.get("schema") != "baton.single-implementation-runtime-profile/2"
            or digest(profile) != profile_digest or any(profile.get(key) != value for key, value in
            (("provider", selected["provider"]), ("model", selected.get("requested_model")),
             ("reported_identity", selected.get("reported_identity")), ("cli_build", selected["cli_build"]),
             ("service_tier", selected.get("service_tier")),
             ("reasoning_level", selected.get("reasoning_level"))))):
        raise PolicyRefusal("selected profile identity disagrees")
    for name, value in (("authority", authority_uuid), ("Job", job_id), ("worker", worker_id), ("attempt", attempt_id)):
        if type(value) is not str or not value:
            raise PolicyRefusal("provider delivery lacks " + name)
    return {"schema": "baton.provider-delivery/1", "contract": deepcopy(binding),
            "adapter_digest": adapter_digest, "profile_digest": profile_digest,
            "tool_policy_digest": tool_policy_digest,
            "home_identity": {"authority_uuid": authority_uuid, "job_id": job_id,
                              "worker_id": worker_id}, "attempt_id": attempt_id}


def validate_delivery(document, job_execution):
    members = {"schema", "contract", "adapter_digest", "profile_digest", "tool_policy_digest", "home_identity", "attempt_id"}
    if type(document) is not dict or set(document) != members or document["schema"] != "baton.provider-delivery/1":
        raise PolicyRefusal("provider delivery members disagree")
    bound = document["home_identity"]
    if type(bound) is not dict or set(bound) != {"authority_uuid", "job_id", "worker_id"}:
        raise PolicyRefusal("provider home identity disagrees")
    if (type(job_execution) is not dict or document["attempt_id"] != job_execution.get("attempt_id")
            or bound["job_id"] != job_execution.get("job_id")):
        raise PolicyRefusal("provider delivery belongs to another Job or attempt")
    expected = delivery(document["contract"], adapter_digest=document["adapter_digest"],
                        profile_digest=document["profile_digest"], tool_policy_digest=document["tool_policy_digest"],
                        **bound, attempt_id=document["attempt_id"])
    if expected != document:
        raise PolicyRefusal("provider delivery binding disagrees")
    return expected
