"""Compose W239528's single-implementation packet bindings.

WHAT IT GRANTS: nothing. It opens no store, mints no session, reads no
credential, starts no runtime, performs no Git operation and enables nothing.
It writes JSON into a run directory. Running the packet is a separate,
owner-selected act performed by `baseline.py`.

WHAT IS DIFFERENT FROM THE RESUME JOB'S COMPOSER, and each difference is the
split ruling rather than a simplification:

  * ONE SUBMITTED STAGE, AND NO REVIEW STAGE. W239533 reviews this proposal in
    its own run, against its own independently bound task document; a review
    container started here would be that Job's workload arriving inside this
    one.

    THE DEPLOYMENT STILL CONFIGURES A REVIEW WORKER, and that is the manager's
    rule rather than this composer's preference. `stage_execution._held_workers`
    refuses a configuration naming no review worker in as many words -- "a Job
    that cannot be produced or independently reviewed serves nothing" -- and
    that invariant is about what a deployment is CAPABLE of, not about what one
    submission asks for. Deleting the worker to make this Job look smaller
    would be relaxing an independence rule to pass a validator, so the
    configured reviewer stays, with its own participant and principal, and
    three separate things keep it from ever running here: the submission
    declares one stage, `baseline.KINDS` is closed over `implementation`, and
    the workload evidence reports any other kind as a shortfall. What this run
    establishes is therefore stronger than "no reviewer existed" -- it is "a
    reviewer was configured and available, and this run started exactly one
    container anyway".
  * ONE IMPLEMENTER INVOCATION. A second would be a correction, and a
    correction needs a review to correct against.
  * THE FIXTURE CARRIES NO REVIEW MATERIAL. W236087's fixture shipped
    `ACCEPTANCE.md` and `REVIEW-FEEDBACK.md` beside the subject file, and its
    live implementation agent read the acceptance document out of the tree and
    graded itself against it. This tree carries the subject and the operator's
    record of the selection, and nothing that describes judging.
  * THE PROPOSAL OUTPUT IS REQUIRED. `IMPLEMENTATION_OUTPUTS` is exactly
    `("proposal",)`, and this run exists to establish that one turn produced
    one. An optional declaration would let a turn that published nothing answer
    the declaration honestly and still be counted as having run.

THE ONE VALUE IT CANNOT COMPUTE is `line_declared_base`: the declared base is a
commit object in the installed target, and creating it is an operator act this
implementer's deployment prohibits. It is an OPERAND here rather than a
placeholder in the output, so a packet is either complete or was never written.

THE MANIFEST IS THE PUBLISHED CONFORMANCE VECTOR, not a document written to
pass this build's rules -- `tests/manager/input_roots.py` gives the reason and
this follows it. What is substituted into it are the identities this deployment
is accountable for, and each is the digest of a document emitted beside the
packet rather than opaque hex:

    runtime profile   profile.runtime.json   -> profile_digest
    execution policy  policy.json            -> policy_digest
    adapter identity  adapter.json           -> adapter_digest

Naming them this way is what makes them reviewable: an owner can read what was
proposed instead of being asked to approve a hash.
"""

import argparse
import hashlib
import json
import os
import re
import sys

__all__ = ["CONTEXT_STATE_PATH", "BOUNDS", "TASK_INSTRUCTIONS",
           "FIXTURE_DOCUMENTS", "compose", "write", "preflight", "main"]

# The conversation-specific state file the accepted `/2` profile resolves from
# the committed admission's canonical UUID. No globbing, no directory
# substitution; `provider_context._profile` refuses anything else.
CONTEXT_STATE_PATH = ".claude/projects/-output/{conversation_id}.jsonl"

# The proposed bounds. ONE implementer invocation, and no review or correction
# member at all: `baseline.held_packet` reads exactly these names, so a packet
# carrying a zeroed review count is refused rather than silently tolerated.
# THE BACKSTOP IS 300 SECONDS AND THE NUMBER IS ARGUED. Owner pass 243171
# asked for "a shorter justified baseline timeout as a backstop", after a run
# that spent 443 seconds of 900 discovering that nothing was happening.
#
# WHAT IT HAS TO COVER: one provider turn at its own declared ceiling
# (`turn_seconds`, 180), plus the launch, the exchange, the ending's nine
# journalled steps and the publication. WHAT IT NO LONGER HAS TO COVER: a run
# that has stopped moving, which `baseline.STALLED_TICKS` now detects in six
# seconds. The bound stopped being the detector, so it can be the backstop it
# was always meant to be.
#
# MEASURED AGAINST THE TWO REAL RUNS: the expired-credential provider answered
# in 31 ms and its corrected path settles in seconds; the successful provider
# took 18.3 seconds and its run reached its terminal state well inside a
# minute. 300 leaves two minutes of headroom over a FULL-LENGTH 180-second
# provider turn, which neither real run came close to using.
BOUNDS = {"turn_seconds": 180, "total_seconds": 300, "cleanup_seconds": 60,
          "implementer_invocations": 1, "retry": False}

# THE REQUIREMENTS, AND ONLY THE REQUIREMENTS.
#
# `claude_agent` composes the implementation prompt from this one string:
# `_prompt` gives it to the implementation role as "you are working in a
# private copy of the source tree... Edit files here directly".
#
# W236087's live run failed exactly here. Its task document was a four-stage
# SCRIPT -- IMPLEMENTATION, FIRST REVIEW, CORRECTION, FINAL REVIEW -- including
# the finding the first review was to return. Handed to the implementation role
# as work to do, the agent did all four inside one provider turn, answered with
# "Verdict: accept", and committed its own history to the private line on the
# way; `ClaudeAgent._unmoved` refused to adopt a history it did not write and
# the turn faulted with nothing published. `DIAGNOSIS-239528.md` carries the
# evidence.
#
# So this says what the CHANGE must achieve, says that judging is not this
# stage, and says who owns the commit. The last part is not decoration: the
# provider edits and verifies, and a provider that commits takes the turn's
# only publishable account away from the adapter that is accountable for it.
TASK_INSTRUCTIONS = (
    "Change harness.py so that running it prints READY followed by a newline, "
    "and nothing else. It currently prints `before`. Change only harness.py. "
    "Run `python3 harness.py` yourself and make sure it exits 0.\n\n"
    "SCOPE. Implementing this change is your whole stage. Do not review, "
    "assess or grade your own work, and do not write a verdict, a decision or "
    "a report of any kind: an independent reviewer with its own separate run "
    "does that, and a proposal that arrived with its own approval attached "
    "would have no independent review at all.\n\n"
    "EDIT THE FILES; DO NOT COMMIT THEM. You are working in a private "
    "repository checkout, and the worker that launched you authors exactly one "
    "commit per turn and publishes it as your proposal. Leave your change in "
    "the working tree. Do not run `git commit`, `git add`, `git checkout`, "
    "`git branch`, `git stash` or any other command that moves HEAD or writes "
    "history: a turn whose history moved cannot be given an account of and is "
    "refused, so committing your own work is how it gets thrown away.\n\n"
    "Make the change, verify it, and stop there.")

# WHAT THE FIXTURE REPOSITORY CARRIES. `harness.py` is the subject and `TASK.md`
# is the operator's committed record of the selection. There is deliberately no
# acceptance or review-feedback document: this Job has no reviewer, and the one
# live run that shipped those documents had its implementation agent read them
# out of the tree and grade itself against them.
FIXTURE_DOCUMENTS = ("harness.py", "TASK.md")

# WHY `none` IS REFUSED HERE. `oci.py` passes the selected value straight to
# `--network`. A production Claude provider reaches an external API; there is
# no local provider or proxy in this packet, so a `none` network is a
# deployment that cannot answer the question the run exists to ask. Selecting
# a bounded network authorizes no call -- the owner still selects the live
# command separately -- but a packet that could never work is not a packet.
REFUSED_NETWORKS = ("none",)


class BindingRefusal(Exception):
    """This program refuses rather than emitting a document it cannot hold."""


def _refuse(message):
    raise BindingRefusal(message)


# 06D: a level is passed, shown and trailed byte for byte, so it is spelled as
# one token: lowercase words of letters and digits joined by single hyphens.
LEVEL = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


# 06D: what a provider worker's selection must name (kind -> key), each said in words.
CHOICE = {"provider": "provider", "identity": "reported_identity", "model": "requested_model", "level": "reasoning_level"}
CHOICE_WORDS = {"provider": "provider", "identity": "reported identity", "model": "model", "level": "reasoning level"}


def provider_choice(role, selection, refusing=BindingRefusal):
    """06D, 09Y (DESIGN SCH-3c, owner rulings 2026-12-20/21, Job 084 item 1): THE ONE CHECK of a worker's selection.
    A worker is a provider account in an image: every role but publication names its provider, and nothing else of
    CHOICE -- the tier map names the model@level and reported identity each assignment runs, so a model, level or
    identity an older worker records is history, neither required nor read here. `deployment_identities` runs it
    for every caller naming the worker's role -- the installed pool's composer (`pool compose-worker`/`add-worker`);
    add-worker `--worker` and `pool check` call it directly. The next-run candidate harness names no role. The
    refusal (a `refusing`) carries `missing`, so the refused command prints itself completed."""
    if role == "publication":
        return
    if str((selection or {}).get(CHOICE["provider"]) or "").strip():
        return
    refusal = refusing("every " + str(role) + " worker names its provider, and this one names none. Nothing was "
                       "changed.")
    refusal.missing = ["provider"]
    raise refusal


def choice_problem(selection):
    """06D: THE ONE role-independent check of a selection's provider, reported identity, model and level (09Y: a
    tier-map entry's, `pool set-tier`): `(missing kinds of CHOICE, level diagnostic or None)`.
    A blank value names nothing; a named level is checked whatever else is missing, so a caller can name every
    correction at once."""
    missing = [kind for kind in CHOICE if not str((selection or {}).get(CHOICE[kind]) or "").strip()]
    if "level" in missing or LEVEL.fullmatch(str(selection["reasoning_level"])):
        return missing, None
    return missing, ("reasoning level " + repr(selection["reasoning_level"]) + " is not lowercase letters and digits in "
                     "words joined by single hyphens (e.g. high, x-high), the one spelling Baton passes, shows and trails")


def _sha256(path):
    reading = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            reading.update(block)
    return reading.hexdigest()


def _tree(root):
    found = {}
    for base, dirs, names in os.walk(root):
        dirs[:] = [one for one in sorted(dirs) if one != "__pycache__"]
        for name in sorted(names):
            whole = os.path.join(base, name)
            found[os.path.relpath(whole, root)] = _sha256(whole)
    return found


def _write(place, document):
    with open(place, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return place


def _base_object(value):
    if type(value) is not str or len(value) != 40 \
            or any(one not in "0123456789abcdef" for one in value):
        _refuse(f"the declared base is one full lower-case object name; this "
                f"is {value!r}. Create the fixture repository first and pass "
                f"its HEAD.")
    return value


def _network(value):
    if type(value) is not str or not value:
        _refuse("the provider network is one non-empty engine network name")
    if value in REFUSED_NETWORKS:
        _refuse(f"{value!r} is refused for a provider deployment: the worker "
                f"reaches an external Claude API and this packet composes no "
                f"local provider or proxy, so a container with that network "
                f"could never answer the question this run exists to ask. "
                f"Select the bounded egress network your deployment provides.")
    return value


def _job_identity(value, *, derived):
    """One Job identity, and it is this packet's own.

    Derived as `job-<run_id>` when the caller names none, so a fresh run
    identity is a fresh Job identity without the operator having to remember
    that they are two different things. A caller may name one explicitly --
    an operator reusing a store may need an identity that does not follow the
    run name -- and it is checked the same way either way.

    `job-a` IS REFUSED BY NAME. It is the fixture identity every earlier
    packet this composer wrote carried, and the one already recorded in the
    W236087 instance's Job store; composing it again is the collision review
    2026-09-22T15:32:51Z reproduced.
    """
    held = ("job-" + value) if derived else value
    if type(held) is not str or not held or len(held) > 96:
        _refuse(f"the Job identity is one non-empty name of at most 96 "
                f"characters; this is {held!r}")
    if any(one not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for one in held):
        _refuse(f"the Job identity {held!r} is lower-case letters, digits, "
                f"'-' and '_'; it is a durable identity, not a title")
    if held == "job-a":
        _refuse("'job-a' is the fixture Job identity and is already recorded "
                "in the W236087 instance's Job store. One Job identity names "
                "one pipeline, so composing it again is a submission this "
                "packet could not make. Derive it from a fresh run_id, or "
                "name an identity the selected store does not hold.")
    return held


def _evidence(value):
    if type(value) is not str or len(value) != 71 \
            or not value.startswith("sha256:"):
        _refuse("the evidence digest is one sha256 digest of retained "
                "evidence")
    if set(value[7:]) == {"0"}:
        _refuse("an all-zero evidence digest is a sentinel, not retained "
                "evidence. Name the digest of the accepted evidence this "
                "candidate profile rests on, or do not compose a packet.")
    return value


BOUND_MEMBERS = ("record_binding", "retention_policy_digest",
                 "credential_policy_digest", "role_instructions_digest",
                 "toolchain_digest", "mount_policy_digest",
                 "network_policy_digest", "resource_policy_digest",
                 "tool_policy_digest", "manifest_id", "created_at")


def toolchain_digest(image_reference, image_digest, cli_build):
    from baton_v12.contracts import digest
    return digest({"schema": "baton.worker-toolchain/1", "image_reference": image_reference,
                   "image_digest": image_digest, "cli_build": cli_build})


def deployment_bounds(*, identities, provider_network, image_reference,
                      image_digest, cli_build, credential_profile,
                      template_version, role):
    """The Job-wide bounds and per-worker identities a deployment is actually
    under, each the digest of the PRODUCT DOCUMENT that governs it.

    W321608 (review 2026-11-19T06-06-42Z): the template's specimen digests
    travelled into every composed deployment as if they were this run's
    provenance. `contracts.manifest` says what each member is; this binds
    each to the document that already decides it in this build, composed
    from the same operator selections `deployment_identities` takes:

      credential_policy_digest  the credential profile (the ruling) -- the
                                slot-to-provider mapping the operator named;
      tool_policy_digest        the provider's argv and environment policy
                                (`provider_context`), which the adapter
                                document already embeds;
      network_policy_digest     the engine and the one approved network;
      resource_policy_digest    the scratch and workspace bounds the runtime
                                profile declares;
      mount_policy_digest       how the nominated source lands: the
                                destination and the source-boundary
                                consumption the worker's manifest declares;
      toolchain_digest          what travels with the image: its reference,
                                digest and CLI build;
      role_instructions_digest  the role's own declaration in the selected
                                template -- what it consumes and produces --
                                since this build carries no other document
                                that tells one role something different.

    Nothing here is a grant and nothing is read from disk; what a build
    cannot derive from a selected document it must be told, and that is the
    record binding, which the caller names.
    """
    from baton_v12.contracts import digest
    from baton_v12.job_manager import templates
    from baton_v12.worker_manager import provider_context as context
    from baton_v12.worker_manager import source_boundary
    from tools import single_worker

    from baton_v12.job_manager import research
    held = research.template() if template_version == research.TEMPLATE else templates.template_of(template_version)
    declared = [one for one in held["roles"] if one["kind"] == role]
    if len(declared) != 1:
        _refuse(f"template {template_version!r} declares no role {role!r}")
    profile = identities["runtime_profile"]
    return {
        "credential_policy_digest": digest(
            {"schema": "baton.worker-credential-policy/1",
             "profile": {slot: dict(credential_profile[slot])
                         for slot in sorted(credential_profile)}}),
        "tool_policy_digest": (identities["adapter"]["implements_tool_policy"]
            if identities["adapter"]["schema"] == "baton.single-implementation-adapter/2"
            else digest({"schema": "baton.worker-tool-policy/1",
                         "argv_policy": dict(context.ARGV_POLICY),
                         "environment_policy": dict(context.ENVIRONMENT_POLICY)})),
        "network_policy_digest": digest(
            {"schema": "baton.worker-network-policy/1",
             "engine": "docker", "network": provider_network}),
        "resource_policy_digest": digest(
            {"schema": "baton.worker-resource-policy/1",
             **({"resource_bounds": dict(profile["resource_bounds"])} if "resource_bounds" in profile else {}),
             "scratch": dict(profile["scratch"]),
             "workspace_min_bytes": profile["workspace_min_bytes"]}),
        "mount_policy_digest": digest(
            {"schema": "baton.worker-mount-policy/1",
             "source_destination": single_worker.SOURCE_DESTINATION,
             "consumption": source_boundary.source_consumption("git-line")}),
        "toolchain_digest": toolchain_digest(image_reference, image_digest, cli_build),
        "role_instructions_digest": digest(
            {"schema": "baton.worker-role-instructions/1",
             "template": template_version,
             "role": _plain(declared[0])}),
    }


def _plain(value):
    """A frozen template declaration as plain containers, for digesting."""
    if isinstance(value, dict) or type(value).__name__ == "mappingproxy":
        return {str(name): _plain(value[name]) for name in sorted(value)}
    if isinstance(value, (list, tuple)):
        return [_plain(one) for one in value]
    return value


def content_named(profile, prefix):
    """W02W: a composed runtime profile is NAMED BY ITS CONTENT.

    A certification is keyed by kind and name (`offers.certify_profile` records
    `profile.certify:{kind}:{name}`) and binds the name to ONE digest, so a fixed
    name such as `claude-fresh-implementation` composed twice with different
    bounds, image or credentials collides with the first certification and the
    manager refuses to start. The derivation is the one `pool upgrade-image`
    already gives every upgraded profile (and impl-claude carries): the prefix,
    a dash, and the hex of the digest of every member but the name.
    """
    from baton_v12 import provider_policy
    from baton_v12.contracts import digest
    return provider_policy.content_named(profile, prefix, digest=digest)


def execution_policy(turn_seconds, verification_seconds, implementer_invocations):
    """The policy document shared by composition and explicit pool transitions."""
    return {
        "schema": "baton.single-implementation-execution-policy/1",
        "provider_turn_seconds": turn_seconds,
        "verification_command_seconds": verification_seconds,
        "automatic_retry": False,
        "implementer_invocations": implementer_invocations,
        "note": "the caps the admission gate enforces; W239528"}


def deployment_identities(*, image_reference, image_digest, cli_build,
                          provider_network, runtime_uid, turn_seconds,
                          verification_seconds, implementer_invocations,
                          contextual, role=None, provider_selection=None, research=False, design=False):
    """The three identities a deployment is accountable for, as THIS build
    composes them: the runtime profile, the execution policy and the adapter,
    each with its digest. W321608: factored out verbatim so the installed
    stack's `pool compose-worker` composes a worker from the same product-owned
    documents the standard next-run packet does, rather than from a reviewed
    deployment somebody has to keep around. Nothing here is read from the
    environment except what the caller passes.
    """
    from baton_v12.contracts import digest
    from baton_v12.worker_manager import provider_context as context
    from baton_v12.worker_manager import source_boundary

    if role is not None:
        provider_choice(role, provider_selection)
    # -- the three identities this deployment is accountable for ------------
    runtime_profile = {
        "schema": "baton.single-implementation-runtime-profile/1",
        "name": "claude-context-implementation" if contextual else "claude-fresh-implementation",
        "engine": "docker", "network": provider_network,
        "image_reference": image_reference, "image_digest": image_digest,
        "cli_build": cli_build, "model": "opus",
        "runtime_uid": os.getuid() if runtime_uid is None else runtime_uid,
        "resource_bounds": {"cpu_millis": 2000, "memory_bytes": 4 * 1024**3},
        "scratch": {"tmp_bytes": 64 * 1024 * 1024,
                    "shm_bytes": 16 * 1024 * 1024},
        "workspace_min_bytes": source_boundary.MIN_WORKSPACE_BYTES + 1,
        "note": "one bounded managed implementation; W239528"}
    policy = execution_policy(turn_seconds, verification_seconds, implementer_invocations)
    adapter = {
        "schema": "baton.single-implementation-adapter/1",
        "adapter_name": "docker-single-worker",
        "engine": "docker", "network": provider_network,
        "entrypoint": ["python3", "/opt/baton/dogfood_entry.py"],
        "argv_policy": dict(context.ARGV_POLICY),
        "environment_policy": dict(context.ENVIRONMENT_POLICY)}
    if provider_selection is not None:
        from baton_v12 import provider_policy
        if contextual:
            _refuse("provider policy /2 does not change the context-reuse path")
        selected = provider_policy.selection(provider_selection)
        if selected["cli_build"] != cli_build:
            _refuse("provider selection and runtime CLI build disagree")
        runtime_profile = dict(runtime_profile,
            schema="baton.single-implementation-runtime-profile/2",
            name=selected["provider"] + "-fresh-implementation",
            provider=selected["provider"])
        # 084B1c, 09Y: the model pair when the selection names one (a worker composed before 09Y); a model-free
        # worker's profile names none until its assignment does (`attribution.assigned`).
        runtime_profile.pop("model")
        if "requested_model" in selected:
            runtime_profile.update(model=selected["requested_model"], reported_identity=selected["reported_identity"])
        if "service_tier" in selected:
            runtime_profile["service_tier"] = selected["service_tier"]
        if "reasoning_level" in selected:
            runtime_profile["reasoning_level"] = selected["reasoning_level"]
        adapter = provider_policy.adapter(selected, network=provider_network, research=research, design=design)
    runtime_profile = content_named(runtime_profile, runtime_profile.get("provider") or "claude")
    profile_digest = digest(runtime_profile)
    policy_digest = digest(policy)
    adapter_digest = digest(adapter)
    return {"runtime_profile": runtime_profile, "policy": policy,
            "adapter": adapter, "profile_digest": profile_digest,
            "policy_digest": policy_digest, "adapter_digest": adapter_digest}


def composed_outputs(specimen, declared=None):
    """The output declaration a composed worker manifest carries (`input_manifest`), from the vector's first output
    SPECIMEN and the selected template's DECLARED descriptors (`pool._declared_outputs`; None for a baseline one).
    084B2e: one function, so a fixture pool declares exactly what the composer writes."""
    # W385331 (M385374, the composer gap; review 2026-11-20T23-15-20Z C2): A
    # SELECTED TEMPLATE'S OWN DECLARATION, when the composer names one.
    # `declared` is the selected role contract's `outputs` -- complete output
    # descriptors, the contract's own types, media and limits, every one
    # optional -- and they are written VERBATIM: the generic specimen above is
    # the legacy single declaration's and describes nothing else. Absent, the
    # document is byte for byte what it always was.
    if declared is not None:
        return [dict(one) for one in declared]
    held = dict(specimen)
    # ONE DECLARED RESULT, AND IT IS REQUIRED. `IMPLEMENTATION_OUTPUTS` is
    # exactly `("proposal",)`. `findings` and `logs` are the REVIEW turn's
    # outputs and this Job runs no review turn, so declaring them would be
    # declaring the next Job's half of a shared workload.
    return [dict(held, name="proposal", type="git-change-proposal", path="proposal", required=True)]


def input_manifest(vectors, *, authority_uuid, work_id, policy_digest,
                   profile_digest, image_digest, task_bytes, artifact_id,
                   contextual, bound=None, declared=None):
    """The frozen input manifest, from the published conformance vector, bound
    to one Authority, Work, policy, profile, image and task artifact, and
    resealed. Moved verbatim from `compose` (W321608) for the same reason as
    `deployment_identities`.
    """
    from baton_v12.contracts import digest, digest_of_bytes
    from baton_v12.worker_manager import source_boundary
    from tools import single_worker

    # -- the input manifest, from the published vector ----------------------
    if vectors is None:
        # W321608: THE INSTALLED RESOURCE, when no vector file is named --
        # the same document, shipped beside the schema assets.
        from baton_v12.contracts import frozen
        manifest = frozen.input_manifest_template()
    else:
        with open(vectors, "r", encoding="utf-8") as handle:
            corpus = json.loads(handle.read())
        manifest = dict(next(
            one["document"] for one in corpus["valid"]
            if one["document"].get("schema") == "baton.worker-manifest/input"))
    manifest["work_ref"] = {"authority_uuid": authority_uuid,
                            "work_id": work_id}
    manifest["policy_digest"] = policy_digest
    manifest["runtime_profile_digest"] = profile_digest
    manifest["worker_image_digest"] = image_digest
    manifest["human_contract"] = {
        "artifact_id": artifact_id,
        "media_type": "application/json",
        "bytes": len(task_bytes),
        "content_digest": digest_of_bytes(task_bytes),
        "locator": "artifact://contracts/" + artifact_id}
    source = dict(manifest["sources"][0])
    source["destination"] = single_worker.SOURCE_DESTINATION
    # THE EMPTY MOUNTPOINT'S MANIFEST, NOT THE SOURCE'S. `/4` nominates and
    # mounts; it does not walk, copy or hash the nominated tree, so the frozen
    # manifest declares the empty directory the read-only bind lands on.
    source["content_manifest"] = {"entries": [], "entry_count": 0,
                                  "total_bytes": 0,
                                  "tree_digest": single_worker.EMPTY_TREE_DIGEST}
    source["consumption"] = source_boundary.source_consumption("git-line")
    manifest["sources"] = [source]
    manifest["outputs"] = composed_outputs(manifest["outputs"][0], declared)
    # AND THE RESERVED RECEIPT DECLARATION the contextual worker answers.
    if contextual:
        manifest["outputs"].append({
            "name": "provider-context-receipt", "type": "directory-result",
            "path": "provider-context-receipt", "required": False,
            "constraints": {"max_bytes": 16384, "max_entries": 1,
                            "allowed_media_types": ["application/octet-stream"],
                            "link_policy": "forbid", "validator_digest": None}})
    # W321608 (review 2026-11-19T06-06-42Z): THE PROVENANCE MEMBERS A CALLER
    # BINDS. The template carries specimen values for the record binding, the
    # retention and policy identities, the credential profile, the role
    # instructions, the toolchain and the manifest's own id and clock; a
    # composer that knows the actual deployment hands them here, and only
    # these names are accepted. Absent, the document is exactly what it was.
    for name, value in (bound or {}).items():
        if name not in BOUND_MEMBERS:
            _refuse(f"{name!r} is not a provenance member this composer binds; "
                    f"the bound members are {', '.join(BOUND_MEMBERS)}")
        manifest[name] = value
    manifest.pop("manifest_digest", None)
    manifest["manifest_digest"] = digest(manifest)
    return manifest


def compose(*, instance, run_root, source_root, base, image_reference,
            image_digest, cli_build, manager_source, supervisor_path,
            vectors, participants, credential_sources, credential_profile,
            evidence_digest, provider_network, run_id, work, claim, note,
            code_boundary=None, bounds=None, places=None, job_id=None,
            context_mode="contextual", task_instructions=None, verification=None, verification_seconds=None, runtime_uid=None, workspace_group=None, admission=None):
    """Every document this packet needs, composed and internally consistent.

    Returns a mapping of filename to document. Nothing is written here and
    nothing is validated here: `write` does both, in that order, so a
    composition the manager would refuse never reaches the disk.
    """
    from baton_v12.contracts import digest, digest_of_bytes, job_input_identity
    from baton_v12.worker_manager import provider_context as context
    from baton_v12.worker_manager import source_boundary
    from tools import single_worker, stage_execution

    if context_mode not in ("contextual", "fresh"):
        _refuse("context_mode must explicitly name contextual or fresh")
    contextual = context_mode == "contextual"
    if not contextual and (not isinstance(task_instructions, str) or not task_instructions.strip()):
        _refuse("fresh mode requires explicit task_instructions")
    if not contextual and (not isinstance(verification, list) or not verification or any(not isinstance(one, str) or not one for one in verification)):
        _refuse("fresh mode requires an explicit verification argv")
    resolved_verification = (900 if contextual else 30) if verification_seconds is None else verification_seconds
    if type(resolved_verification) is not int or not 1 <= resolved_verification <= 86400:
        _refuse("verification_seconds must be an integer between 1 and 86400")
    if contextual and resolved_verification != 900:
        _refuse("contextual verification limits are unchanged")
    for value in (runtime_uid, workspace_group):
        if value is not None and (type(value) is not int or value <= 0):
            _refuse('explicit execution uid/group must be positive integers')
    _base_object(base)
    _network(provider_network)
    _evidence(evidence_digest)
    # THE CODE TREE, BOUND ONCE. `stage_execution` infers this from its own
    # `__file__` when nobody says, and for a relocated manager source that
    # inference answers the run root's PARENT -- so the run's own stores get
    # classified as living inside the code tree and composition refuses a
    # deployment this composer had just validated under a different boundary.
    code_boundary = manager_source if code_boundary is None else code_boundary
    if not os.path.isabs(code_boundary) \
            or os.path.normpath(code_boundary) != code_boundary:
        _refuse(f"the code boundary is one absolute canonical directory; this "
                f"is {code_boundary!r}")
    held = os.path.realpath(manager_source)
    whole = os.path.realpath(code_boundary)
    if os.path.commonpath([whole, held]) != whole:
        _refuse(f"the code boundary {code_boundary!r} does not contain the "
                f"manager source {manager_source!r}, so it would not protect "
                f"the code the run imports")
    # THE JOB IDENTITY IS COMPOSED, NOT A CONSTANT. Review
    # 2026-09-22T15:32:51Z R2 reproduced this through the public submission
    # API: every packet this composer wrote named `job-a`, so two packets with
    # different `run_id`s still collided in one Job store --
    # "'job-a' is already recorded by another submission; one Job identity
    # names one pipeline". A run identity is not a Job identity, and saying
    # "select a fresh run_id" did not make the documented instance reuse
    # executable. It is derived from `run_id` by default so the two move
    # together, and `baseline.survey` refuses a collision before any owner act
    # rather than at submission, which is after a one-run grant has committed.
    job_id = _job_identity(run_id if job_id is None else job_id,
                           derived=job_id is None)
    bounds = dict(BOUNDS if bounds is None else bounds)
    # THE COMPOSER REFUSES THE OTHER JOB'S WORKLOAD. A caller passing a review
    # count or a correction count is describing W236087's run; composing it
    # here under this Job's name is how a baseline quietly becomes something
    # else, so it is named and refused rather than ignored.
    intruding = sorted({"review_invocations", "corrections"} & set(bounds))
    if intruding:
        _refuse(f"these bounds name {', '.join(intruding)}; W239528 drives one "
                f"implementation container and its review is a separate Job")
    if bounds.get("implementer_invocations") != 1:
        _refuse(f"this packet drives ONE implementation container; these "
                f"bounds declare "
                f"{bounds.get('implementer_invocations')!r}")

    # THE FOUR DIRECTORIES THIS RUN OWNS, derived under its own root. A
    # deterministic composition proof drives these documents over an already
    # configured workspace storage, so the caller may name them instead --
    # overriding WHERE they are, never what they are for.
    derived = {name: os.path.join(run_root, name) for name in
               ("workspaces", "launch", "credentials", "private-contexts",
                "deployment-state")}
    if places is not None:
        unknown = sorted(set(places) - set(derived))
        if unknown:
            _refuse(f"a run directory override names {', '.join(unknown)}, "
                    f"which this composition does not place")
        derived.update(places)
    places = derived

    identities = deployment_identities(
        image_reference=image_reference, image_digest=image_digest,
        cli_build=cli_build, provider_network=provider_network,
        runtime_uid=runtime_uid, turn_seconds=bounds["turn_seconds"],
        verification_seconds=resolved_verification,
        implementer_invocations=bounds["implementer_invocations"],
        contextual=contextual)
    runtime_profile, policy, adapter = (identities["runtime_profile"],
                                        identities["policy"],
                                        identities["adapter"])
    profile_digest, policy_digest, adapter_digest = (
        identities["profile_digest"], identities["policy_digest"],
        identities["adapter_digest"])

    # -- the frozen task the workload reads at /input/task.json -------------
    task = {"schema": "baton.dogfood-task/2",
            "task_id": run_id,
            "instructions": TASK_INSTRUCTIONS if contextual else task_instructions,
            "source_root": single_worker.SOURCE_DESTINATION,
            "source_profile": "git-line",
            "declared_base": base,
            "verification": ["python3", "harness.py"] if contextual else verification}
    task_bytes = json.dumps(task, sort_keys=True).encode("utf-8")

    manifest = input_manifest(
        vectors, authority_uuid=instance["authority_uuid"],
        work_id=participants["work_id"], policy_digest=policy_digest,
        profile_digest=profile_digest, image_digest=image_digest,
        task_bytes=task_bytes, artifact_id=run_id + "-task",
        contextual=contextual)

    # -- the candidate context profile, `/2` --------------------------------
    context_profile = {
        "schema": context.SESSION_PROFILE_SCHEMA,
        "qualification": "candidate",
        "evidence_digest": evidence_digest,
        "cli_build": cli_build,
        "image_digest": image_digest,
        "adapter_digest": adapter_digest,
        "runtime_profile_digest": profile_digest,
        "argv_policy_digest": digest(context.ARGV_POLICY),
        "environment_policy_digest": digest(context.ENVIRONMENT_POLICY),
        "layout_version": "claude-context-layout/2",
        "model": "opus", "reported_model": "opus",
        "cwd": "/output",
        "state_paths": [CONTEXT_STATE_PATH],
        "max_entries": 4096, "max_bytes": 64 * 1024 * 1024,
        "retention_policy_digest": instance["retention_policy_digest"]}
    context_digest = digest(context_profile)

    # -- the worker deployments ----------------------------------------------
    # `review_route` is where an answered, frozen, taken-into-custody result is
    # HANDED ON. The implementation worker's is `rview` for the reason this Job
    # runs no review turn: the retained proposal travels to the review route
    # and WAITS there for W239533's own run, rather than being consumed by a
    # container this Job started.
    #
    # THE REVIEW WORKER IS CONFIGURED AND NEVER ADMITTED. The manager's own
    # validator requires it -- see the module docstring -- and independence is
    # enforced on the configuration: `_independent` refuses a deployment whose
    # two roles share a participant or a principal, before anything is opened.
    def worker(role, *, participant, principal, review_route, contextual):
        deployment = {
            "schema": (single_worker.CONTEXT_CONFIG_SCHEMA if contextual
                       else single_worker.CONFIG_SCHEMA),
            "authority_store": instance["authority_store"],
            "authority_uuid": instance["authority_uuid"],
            "participant": participant, "principal": principal,
            "profile_name": runtime_profile["name"],
            "profile_digest": profile_digest,
            "policy_digest": policy_digest,
            "adapter_name": adapter["adapter_name"],
            "adapter_digest": adapter_digest,
            "engine": "docker", "image_digest": image_digest,
            "network": provider_network,
            "workspace_storage": places["workspaces"],
            "workspace_group": os.getgid() if workspace_group is None else workspace_group,
            "launch_home": os.path.join(places["launch"], role),
            "credential_home": os.path.join(places["credentials"], role),
            "credential_sources": credential_sources,
            "credential_slots": sorted(credential_profile),
            "credential_profile": dict(credential_profile),
            "nominated_source": source_root,
            "workspace_capacity": {
                "max_bytes": source_boundary.MIN_WORKSPACE_BYTES + 1},
            "input_manifest": manifest,
            "task_document": os.path.join(run_root, "task.json"),
            "launch_contract": "v12-assignment-1",
            "launch_role": role,
            "review_route": review_route,
            "retention_policy_digest": instance["retention_policy_digest"],
            "retention_disposition": "retain"}
        if contextual:
            deployment["provider_context"] = {
                "mode": "required", "storage": places["private-contexts"],
                "profile_digest": context_digest}
        return {"worker_id": f"{role}-worker", "role": role,
                "deployment": deployment}

    deployment = {
        "schema": stage_execution.CONFIG_SCHEMA,
        "authority_store": instance["authority_store"],
        "authority_uuid": instance["authority_uuid"],
        "integration_store": instance["integration_store"],
        "state_root": places["deployment-state"],
        "pool_generation": 1, "policy_generation": 1,
        "line_declared_base": base,
        "canonical_target_id": base,
        "job_work_id": participants["work_id"],
        "review_work_id": participants["work_id"],
        "checkpoint_profile": "git",
        "integration_profile": dict(instance["integration_profile"]),
        "receipt_participants": dict(participants["receipts"]),
        "retention_policy_digest": instance["retention_policy_digest"],
        "retention_disposition": "retain",
        "workers": [
            worker("implementation",
                   participant=participants["implementation"],
                   principal=participants["implementation_principal"],
                   review_route="rview", contextual=contextual),
            worker("review", participant=participants["review"],
                   principal=participants["review_principal"],
                   review_route="integration", contextual=False)]}

    submission = {
        "schema": "baton.v12.job-submission/2",
        "submission_id": run_id + "-submission",
        "jobs": [{
            "job_id": job_id,
            "input_digest": job_input_identity(manifest),
            "policy_digest": policy_digest,
            "test_scope": [],
            "terminal_policy": "report-and-hold",
            # THE DECLARED PER-TURN CEILING LIVES HERE, which is the only
            # place it is a bound rather than a number in a manifest.
            "execution_limits": {
                "provider_turn_seconds": bounds["turn_seconds"],
                **({} if contextual else {"verification_command_seconds": resolved_verification})},
            # ONE STAGE. No review stage and therefore no dependency: what
            # depends on this proposal is another Job's submission.
            "stages": [
                {"kind": "implementation", "work_id": participants["work_id"],
                 "profile_name": runtime_profile["name"],
                 "profile_digest": profile_digest, "depends_on": []}]}]}

    packet = {
        "schema": "baton.single-implementation-packet/1" if contextual else "baton.single-implementation-packet/2",
        "run_id": run_id, "work": work, "claim": claim, "note": note,
        "worker_image": {"reference": image_reference,
                         "config_digest": image_digest,
                         "worker_files": dict(participants["worker_files"])},
        "manager_runtime": {
            "path": instance["runtime_path"],
            "executable_sha256": _sha256(os.path.join(
                instance["runtime_path"], "baton-v12-stack")),
            "build_commit": instance["build_commit"]},
        "manager_source": {"path": manager_source,
                           "packages": ["baton_v12", "tools"],
                           "file_count": len(_tree(manager_source)),
                           "files": _tree(manager_source)},
        "supervisor": {"path": supervisor_path,
                       "sha256": _sha256(supervisor_path)},
        "code_boundary": code_boundary,
        "deployment": {
            "config_path": os.path.join(run_root, "deployment.json"),
            "config_sha256": None,
            "job_store": instance["job_store"],
            "control_store": instance["control_store"],
            "authority_store": instance["authority_store"],
            "authority_uuid": instance["authority_uuid"],
            "state_root": places["deployment-state"]},
        "context": {
            "storage_path": places["private-contexts"],
            "excluded_roots": [source_root, places["workspaces"]],
            "runtime_uid": os.getuid() if runtime_uid is None else runtime_uid,
            "profile_path": os.path.join(run_root, "context-profile.json"),
            "profile_sha256": None,
            "profile_digest": context_digest,
            "job_id": job_id},
        "submission": {"path": os.path.join(run_root, "submission.json"),
                       "sha256": None, "job_id": job_id},
        "fixture": {"source_root": source_root,
                    "files": dict(participants["fixture_files"])},
        "bounds": bounds,
        "outcome_path": os.path.join(run_root, "outcome.json")}

    if admission is not None:
        if admission.get("source_commit") != base:
            _refuse("admission source commit must be the packet base")
        packet["submission"]["admission"] = dict(admission)

    if not contextual:
        packet["context"] = {"mode": "fresh"}
    documents = {"runtime-profile.json": runtime_profile,
            "policy.json": policy,
            "adapter.json": adapter,
            "task.json": task,
            "context-profile.json": context_profile,
            "deployment.json": deployment,
            "submission.json": submission,
            "PACKET.json": packet}
    if not contextual:
        del documents["context-profile.json"]
    return documents


def preflight(authority, documents, participants):
    """Is the Authority actually prepared for this deployment?

    `bootstrap._compose` creates NO Work, route handler or grant for a zero-Job
    installation, and neither this composer nor `baseline.prepare` provisions
    them. A participant string in a configuration is not a registered
    participant, so without this the first thing to discover the gap is the
    composed deployment, at the point where it resolves principals and mints
    sessions.

    THIS ASKS AND WRITES NOTHING. It takes an already-open Authority handle and
    answers the list of exact missing preparations, in this module's own words.
    It grants nothing: provisioning is an owner act.

    WHAT IT CANNOT ASK. `Authority` exposes no public reader for a route's
    handlers, so route registration is reported as unverifiable here rather
    than assumed. `capabilities_of` answers which capability NAMES a principal
    holds in any scope, not whether a grant is effective in this Work's scope;
    a missing name is conclusive, a present one is not, and this says so.

    BOTH CONFIGURED PARTICIPANTS ARE ASKED ABOUT, including the review one
    this Job never launches. The deployment resolves principals for every
    worker it configures, so an unresolvable review principal refuses the
    composition whether or not a review container is ever started; discovering
    that at composition time would be discovering it after the owner acts had
    already committed.
    """
    work_id = participants["work_id"]
    missing = []
    try:
        authority.project_work(work_id)
    except Exception as failure:                             # noqa: BLE001
        missing.append(
            f"Work {work_id!r} does not exist or is unreadable "
            f"({type(failure).__name__}); create it on the implementation "
            f"route with the assignment contract the launch documents name")
        return missing
    who = participants["implementation"]
    named = {"implementation": who, "review": participants["review"]}
    for role, holder in sorted(named.items()):
        try:
            authority.principal_of(holder)
        except Exception as failure:                         # noqa: BLE001
            missing.append(f"the {role} participant {holder!r} resolves to no "
                           f"principal ({type(failure).__name__})")
    for holder, capability in sorted(
            ((participants["receipts"]["verification"], "verify"),
             (participants["receipts"]["review"], "review"),
             (participants["receipts"]["approval"], "approve"),
             (documents["deployment.json"]["integration_profile"]
              ["integrator_participant"], "integrate"))):
        try:
            held = authority.capabilities_of(holder)
        except Exception:                                    # noqa: BLE001
            held = []
        if capability not in (held or []):
            missing.append(f"participant {holder!r} holds no {capability!r} "
                           f"capability anywhere; grant it in this Work's "
                           f"scope")
    missing.append(
        "UNVERIFIABLE HERE: this Authority exposes no public reader for a "
        f"route's handlers, so `impl` handler registration for {who!r} must be "
        "asserted by the operator's own preparation rather than proved by "
        "this preflight. This Job submits no review stage, so `rview` handler "
        "registration is not a prerequisite of running it.")
    return missing


def write(run_root, documents, *, checkout=None):
    """Hold the composition against the MANAGER'S validator, then publish.

    `stage_execution.held_configuration` is the same function the serving
    deployment and `tools.bootstrap` both run, so a worker document missing its
    adapter, profile, credentials, workload, workspace or launch members is
    refused by name here rather than discovered with a container started.

    IT HOLDS AGAINST THE PACKET'S OWN CODE BOUNDARY. Passing a different one
    here is what lets a packet pass preparation and refuse at composition.
    `checkout` remains an operand only so a caller can prove the disagreement;
    it defaults to the bound value.
    """
    from tools import stage_execution

    try:
        os.makedirs(run_root, exist_ok=documents["PACKET.json"]["schema"] != "baton.single-implementation-packet/2")
    except FileExistsError:
        _refuse("fresh packet destination already exists; preserve it and choose a new run identity")
    # THE OPERANDS THE VALIDATOR READS FROM DISK COME FIRST. `_task_bytes`
    # opens the configured task document and compares it with the manifest's
    # human contract, and the workspace/launch/credential roots are checked as
    # directories -- so holding the composition before they exist would refuse
    # for the fixture's own reason rather than the deployment's.
    places = {}
    for name in ("runtime-profile.json", "policy.json", "adapter.json",
                 "context-profile.json"):
        if name in documents:
            places[name] = _write(os.path.join(run_root, name), documents[name])
    # THE TASK IS WRITTEN AS THE EXACT BYTES THE MANIFEST DECLARES. Its
    # `human_contract` carries their length and digest and `_task_bytes`
    # compares both, so a pretty-printed copy of the same object is a
    # different document as far as the launch boundary is concerned.
    places["task.json"] = os.path.join(run_root, "task.json")
    with open(places["task.json"], "wb") as handle:
        handle.write(json.dumps(documents["task.json"],
                                sort_keys=True).encode("utf-8"))
    for one in documents["deployment.json"]["workers"]:
        for member in ("workspace_storage", "launch_home", "credential_home"):
            os.makedirs(one["deployment"][member], mode=0o700, exist_ok=True)
    os.makedirs(documents["deployment.json"]["state_root"], mode=0o700,
                exist_ok=True)
    if "context-profile.json" in documents:
        os.makedirs(documents["PACKET.json"]["context"]["storage_path"],
                    mode=0o700, exist_ok=True)

    stage_execution.held_configuration(
        documents["deployment.json"],
        checkout=(documents["PACKET.json"]["code_boundary"]
                  if checkout is None else checkout))
    for name in ("deployment.json", "submission.json"):
        places[name] = _write(os.path.join(run_root, name), documents[name])

    # THE PACKET'S OWN DIGESTS, TAKEN FROM WHAT WAS JUST WRITTEN. Composing
    # them earlier would have been hashing a document that did not exist yet.
    packet = documents["PACKET.json"]
    packet["deployment"]["config_sha256"] = _sha256(places["deployment.json"])
    if "context-profile.json" in documents:
        packet["context"]["profile_sha256"] = _sha256(places["context-profile.json"])
    packet["submission"]["sha256"] = _sha256(places["submission.json"])
    places["PACKET.json"] = _write(os.path.join(run_root, "PACKET.json"),
                                   packet)
    if packet["schema"] == "baton.single-implementation-packet/2":
        deployment = packet["deployment"]
        commands = {
            "schema": "baton.single-implementation-commands/1",
            "environment": {"PYTHONPATH": os.pathsep.join([os.path.join(packet["manager_source"]["path"], "src"), packet["manager_source"]["path"]]), "PYTHONDONTWRITEBYTECODE": "1", "BATON_V12_STAGE_EXECUTION_CONFIG": deployment["config_path"]},
            "start": [sys.executable, "-B", "-m", "tools.authoring_enforcement", "--packet", places["PACKET.json"]],
            "status": [sys.executable, "-B", "-m", "tools.stack_command", "manager", "--store", deployment["job_store"], "--incarnation", packet["run_id"] + "-read", "--authority-uuid", deployment["authority_uuid"], "status", "--control", deployment["control_store"], "--observe", "tools.stage_execution:observing_factory"],
            "outcome": packet["outcome_path"],
            "submission_owner": "start; do not also submit manually",
            "termination": "SIGINT/SIGTERM requests this supervisor's bounded cancellation/accounting; a held outcome is not cessation proof"}
        places["commands.json"] = _write(os.path.join(run_root, "commands.json"), commands)
    return places


def main(argv=None, *, stream=None):
    stream = sys.stdout if stream is None else stream
    parser = argparse.ArgumentParser(
        prog="baseline_bindings",
        description="Compose the single-implementation packet's per-Job "
                    "bindings. Grants nothing and runs nothing.", allow_abbrev=False)
    parser.add_argument("--selections", required=True,
                        help="the JSON document naming every owner selection")
    parser.add_argument("--base", required=True,
                        help="the fixture repository's HEAD")
    parser.add_argument("--run-root", required=True)
    taken = parser.parse_args(argv)

    with open(taken.selections, "r", encoding="utf-8") as handle:
        selections = json.load(handle)
    documents = compose(base=taken.base, run_root=taken.run_root,
                        **selections["compose"])
    # NO `checkout` OPERAND HERE. The packet's own bound boundary is what the
    # runtime will use, so validating against anything else would reproduce
    # exactly the disagreement this composition exists to avoid.
    places = write(taken.run_root, documents)
    print(json.dumps({name: _sha256(place)
                      for name, place in sorted(places.items())},
                     indent=2, sort_keys=True), file=stream)
    return 0


if __name__ == "__main__":                                   # pragma: no cover
    sys.exit(main())
