"""One trusted production composition for one v12 implementation worker.

W76207.  The persistent Job Manager intentionally knows how to derive WHEN an
offer, claim or launch is owed and knows nothing about HOW a deployment opens
an Authority, stages input, delivers credentials or starts an OCI runtime.
This module is that missing deployment half for the bootstrap worker only.

The public factory is ``tools.single_worker:factory``.  It reads one closed
configuration document from the absolute path named by
``BATON_V12_SINGLE_WORKER_CONFIG``.  The environment carries only that path:
the offer bearer is fresh process memory and provider credential bytes are
read lazily through ``tools.user_credentials`` from the private registry path
the document names.

This is deliberately not a pool.  One configuration fixes one Authority,
participant/principal, implementation Work input, profile, OCI adapter and
workspace policy.  Anything else refuses; worker choice and capacity belong
to W71877.
"""

import json
import os
import re
import stat
import subprocess
import threading
from datetime import datetime, timezone

from baton_v12.authority import Authority, Refusal, claim_signature
from baton_v12.worker_manager import source_boundary, tokens, workspaces
from baton_v12.contracts import (ContractRefusal, MESSAGE_LIMIT, check_manifest_structure,
                                 check_no_durable_secret, digest,
                                 digest_of_bytes, job_input_identity)
from baton_v12.contracts.errors import label_of
from baton_v12.job_manager import ManagerOperations, RefreshUnavailable
from baton_v12.worker_manager import (AuthorityPort, DISPOSITIONS,
                                      RETENTION_DISPOSITIONS, accept_offer,
                                      activate_assignment,
                                      attempt_preparation_failure_of,
                                      attempt_runtime_of,
                                      fence_pre_attach_abandonment,
                                      attempt_start_failure_of,
                                      authorize_cleanup, certify_profile,
                                      claimed_offers_for,
                                      configure_workspace_group,
                                      configured_workspace_group,
                                      decide_retention, label_context,
                                      load_manifest, observe,
                                      pin_boundary_identity,
                                      reconcile_runtime, record_attempt,
                                      refuse_runtime_preparation,
                                      request_freeze, request_intake,
                                      request_runtime_start, retain_manifest,
                                      boundary_identity_of)
from baton_v12.worker_manager import (ControlStore, attempts, boundaries,
                                      credentials, exchange, intake, launch,
                                      source_boundary, workspaces)
from baton_v12.worker_manager.oci import ENGINES, EnginePort, OciAdapter, _scratch_mount

from tools.user_credentials import SourceRefusal, UserCredentialSources
from tools import user_credentials

__all__ = ["CONFIG_ENV", "CONFIG_SCHEMA", "LAYOUT_CONFIG_SCHEMA",
           "factory", "operations_from",
           "worker_operations", "worker_preflight",
           "JudgmentExecution"]

CONFIG_ENV = "BATON_V12_SINGLE_WORKER_CONFIG"
# W81115 MOVED THIS TO `/2`, and its reason is kept because the rule is the
# same one applied twice. `/2` added one required member -- the frozen task
# document -- and adding a required member to a closed, version-named document
# is a NEW CONTRACT rather than a compatible reading of the old one. A `/1`
# document is refused by the equality test below rather than accepted with a
# task nobody named.
#
# W81857: SCHEMA `/3`, AND THE VERSION MOVED BECAUSE THE DOCUMENT DID AGAIN.
#
# `/3` carries three required members `/2` never had, and every one of them is
# a decision this deployment could not previously make because it had nothing
# to make it about: until now the composition started a container and stopped.
# `review_route` is where an answered, frozen, taken-into-custody result is
# handed on; `retention_policy_digest` and `retention_disposition` are what is
# decided about the untrusted bytes before that handoff. There is deliberately
# no fallback and no default for any of them -- a deployment that could end an
# attempt without saying where the result goes would be choosing a destination
# nobody named.
#
# W71917: SCHEMA `/4`, AND THE SOURCE MEMBER MEANS SOMETHING ELSE NOW.
#
# `/3`'s `input_source` was an ALREADY-STAGED directory this deployment
# measured and COPIED into the input root. `/4` replaces it with
# `nominated_source`: a directory this deployment validates and MOUNTS
# read-only, and never walks, copies, snapshots, enumerates or hashes.
#
# THE MEMBER IS RENAMED RATHER THAN REDEFINED, and that is the point of doing
# it at a version boundary. The two mean different things about the same host
# path -- one is material this manager took custody of, the other is material
# it agreed not to touch -- and a member that quietly changed meaning under one
# name is exactly how a deployment ends up believing a copy happened. A `/3`
# document naming `input_source` is refused by the member set below rather than
# read as a nomination.
#
# `workspace_capacity` ARRIVES WITH IT because the two are one decision. Once
# the source is not copied in, the writable workspace is the only place a
# checkout, a build cache, test artifacts, the output and the logs can live --
# so how large it needs to be stops being incidental and becomes something the
# deployment has to say. There is no default: a size inherited from whatever
# the host happened to have is not a deployment's decision.
#
# IT DECLARES A NEED AND DOES NOT IMPOSE A CEILING, and W71917 rules that the
# member says so. This factory proves the workspace's filesystem currently has
# the declared bytes free before it starts anything; the bind it then composes
# is ordinary and writable, so a worker can fill that filesystem afterwards.
# Naming the member `workspace_quota` over that mechanism is the defect the
# run7 review found, and a deployment reading its own configuration is exactly
# who the wrong name misleads.
CONFIG_SCHEMA = "baton.v12.single-worker-deployment/4"
CONTEXT_CONFIG_SCHEMA = "baton.v12.single-worker-deployment/5"
# W325695: AND THE ONE THAT SELECTS THE PRIVATE VERIFIER TOPOLOGY. `/4` and
# `/5` are untouched and remain supported, exactly as `/5` added
# `provider_context` beside `/4` -- so an existing configuration is explicitly
# legacy and keeps the descriptor environment it has today. `/6` carries ONE
# more member: the verifier-layout marker its image declares.
LAYOUT_CONFIG_SCHEMA = "baton.v12.single-worker-deployment/6"
PROVIDER_CONFIG_SCHEMA = "baton.v12.single-worker-deployment/7"
WRITER_CONFIG_SCHEMA = "baton.v12.single-worker-deployment/8"
WRITER_LAYOUT_CONFIG_SCHEMA = "baton.v12.single-worker-deployment/9"
MAX_CONFIG_BYTES = 1024 * 1024

# W81115: THE TWO NAMES THE CERTIFIED WORKLOAD FIXES, mirrored here rather than
# imported. `claude_agent` runs INSIDE the image, on its own interpreter and
# import path; a host composer that imported it would be reaching across the
# boundary the whole delivery exists to cross, and would take its
# provider-specific task parser with it. What keeps the two copies honest is
# not an import but a test: the receiving-end fixture drives the real worker
# entry over the root this deployment composes and asserts these names against
# the workload's own constants.
TASK_DOCUMENT = "task.json"
# W385331: THE NATIVE HANDOFF CONTEXT, delivered beside the task at one fixed
# name when the stage owner composes one. The worker reads it bounded and
# no-follow exactly as it reads the task; an attempt with none delivered has
# an input root byte for byte what it always was.
HANDOFF_DOCUMENT = "handoff.json"
# W103068's own one, and W385623 made it a NAME rather than a literal. A
# non-stage execution -- a derived-result judge, a retained-failure analyst --
# is delivered exactly one extra workload document beside the task, at one
# fixed path it reads bounded and no-follow. `judgment.json` is the accepted
# default and remains the byte-for-byte behaviour of every deployment that
# names nothing; a composer serving a DIFFERENT non-stage subject says so by
# naming the document, because a future analysis image reading
# `/input/judgment.json` for a verification failure would be reading a path
# that lies about what is in it.
WORKLOAD_DOCUMENT = "judgment.json"
# W385695: the pinned request a deterministic publication worker reads. One
# fixed name, spelled where the task and handoff names are.
PUBLICATION_DOCUMENT = "publication.json"
# Job 053: a fresh correction attempt's review findings, at the name the
# Worker Manager's resolver and the adapter both spell.
from baton_v12.worker_manager.provider_context import CORRECTION_DOCUMENT  # noqa: E402
from baton_v12.worker_manager.provider_context import CORRECTION_ATTACHMENTS_DOCUMENT  # noqa: E402
from baton_v12.worker_manager.session_continuity import DOCUMENT as RESUME_DOCUMENT  # noqa: E402
# The launch role of the deterministic publication worker. Spelled once here
# because this module's own preflight decides with it; it is the same word the
# Job manager's publication stage kind and lane carry.
PUBLICATION_ROLE = "publication"
SOURCE_DESTINATION = "source"
# THE WORKER'S OWN READ CEILING. `claude_agent._task` reads at most 1 MiB and
# a document wider than that is one it will never see whole, so this refuses it
# at configuration time rather than delivering material the receiving end
# cannot accept.
MAX_TASK_BYTES = 1024 * 1024

_MEMBERS = (
    "schema", "authority_store", "authority_uuid", "participant",
    "principal", "profile_name", "profile_digest", "policy_digest",
    "adapter_name", "adapter_digest", "engine", "image_digest", "network",
    "workspace_storage", "workspace_group", "launch_home",
    "credential_home", "credential_sources", "credential_slots",
    "credential_profile", "nominated_source", "workspace_capacity",
    "input_manifest", "task_document",
    "launch_contract", "launch_role", "review_route",
    "retention_policy_digest", "retention_disposition")
_DIGEST = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
_NETWORK = re.compile(r"\A[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\Z")


def _temp_space_ending(method):
    """05J: EVERY ENDING RECLAIMS, whichever one it is and however it ends.

    Wraps one of the worker composition's ending acts. When the act returns
    OR refuses, the attempt's temp space is settled (`_temp_space_settled`):
    idempotent, and state-guarded by the control store, so it removes nothing
    unless that attempt's writer is confirmed stopped or never started, and
    it never replaces the ending's own answer or refusal.

    Round 7: IT REMOVES NOTHING THE MANAGER HAS NOT DURABLY MEASURED. The
    settlement itself refuses to touch a stopped attempt's scratch until its
    final measurement (or its final unmeasurable strike) is a Job-store row,
    so an ending that refused -- on an unreadable tree, for one -- leaves
    the evidence exactly where it is for the replay. The settlement takes
    that final measurement itself when no ending did (a cancellation, an
    abandonment), but never within `TEMP_SPACE_MEASURE_SECONDS` of the last
    read of the same attempt: an ending that has just read and refused is
    not read a second time by its own `finally`."""
    import functools

    @functools.wraps(method)
    def ending(self, *arguments, **keywords):
        stage = keywords.get("stage", arguments[0] if arguments else None)
        attempt_id = keywords.get("attempt_id") or (stage["attempt_id"] if isinstance(stage, dict) else None)
        try:
            return method(self, *arguments, **keywords)
        finally:
            if attempt_id is not None:
                self._temp_space_settled(attempt_id)
    return ending


def _refuse(message, *, category="integrity", code="schema"):
    raise ContractRefusal(category, code, message)


def _text(value, what):
    if type(value) is not str or not value:
        _refuse(f"{what} is non-empty text; this is {type(value).__name__}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        _refuse(f"{what} is text this deployment can encode")
    return value


def _path(value, what):
    held = _text(value, what)
    if "\x00" in held or held.startswith("//") or not os.path.isabs(held) \
            or os.path.normpath(held) != held:
        _refuse(f"{what} is one absolute canonical path", code="path")
    return held


def _digest(value, what):
    held = _text(value, what)
    if not _DIGEST.match(held):
        _refuse(f"{what} is one lower-case sha256 digest", code="digest")
    return held


def _document(value, what, members):
    if type(value) is not dict:
        _refuse(f"{what} is one JSON object; this is {type(value).__name__}")
    missing = sorted(one for one in members if one not in value)
    extra = sorted(one for one in value if one not in members)
    if missing or extra:
        _refuse(f"{what} has exactly {', '.join(members)}"
                + (f"; missing {', '.join(missing)}" if missing else "")
                + (f"; unexpected {', '.join(extra)}" if extra else ""))
    return value


def _read(path):
    """Read one ordinary no-follow configuration file, bounded at the read."""
    place = _path(path, "the single-worker configuration path")
    try:
        handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as failure:
        _refuse(f"the single-worker configuration could not be opened "
                f"({type(failure).__name__})", code="path")
    try:
        found = os.fstat(handle)
        if not stat.S_ISREG(found.st_mode):
            _refuse("the single-worker configuration is one ordinary file",
                    code="path")
        pieces = []
        remaining = MAX_CONFIG_BYTES + 1
        while remaining:
            part = os.read(handle, remaining)
            if not part:
                break
            pieces.append(part)
            remaining -= len(part)
    finally:
        os.close(handle)
    raw = b"".join(pieces)
    if len(raw) > MAX_CONFIG_BYTES:
        _refuse(f"the single-worker configuration is wider than "
                f"{MAX_CONFIG_BYTES} bytes", code="limit")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as failure:
        _refuse(f"the single-worker configuration is one UTF-8 JSON "
                f"document ({type(failure).__name__})")


def layout_delivery(given, group, *, idle_proof=None):
    """The trusted verifier-layout selection this deployment delivers, or None.

    W325695. `None` IS THE EXPLICITLY LEGACY ANSWER and is what a `/4` or `/5`
    configuration gets: nothing is composed, nothing is materialized, no mount
    is added and the worker reads no document. A `/6` configuration naming its
    image's marker gets the compatible pair.

    THE IDENTITY IS NOT AN OPERAND. `workspaces.identity_for` mints it from the
    deployment's own configured group -- the same capability `oci.run_vector`
    composes into `--user` and the same one the four private roots are created
    under -- so the document cannot name an identity the container will not run
    as. The four digests are this configuration's own resolved identity, which
    `OciAdapter` then refuses to disagree with.

    MATERIALIZED UNDER THE MANAGER'S OWN LAUNCH HOME, which is manager-owned
    storage rather than an assignment root: a document mounted out of `inputs`
    would be one the input digest describes, and one out of `workspace` would
    be one the worker may WRITE -- so the worker could rewrite the document its
    own verifier roots are proved against.
    """
    marker = given.get("verifier_layout")
    if marker is None:
        return None
    # An explicit execution-policy selection authorizes one layout document per
    # supported policy for this worker; the delivered bytes are never replaced.
    coexisting = None
    if "execution_policy_selection" in given:
        from tools import pool_policy
        coexisting = list(pool_policy.selection(given)["supported"])
    return source_boundary.materialize_verifier_layout(
        given["launch_home"], coexisting=coexisting, idle_proof=idle_proof,
        document=source_boundary.compose_verifier_layout(
            marker=marker, identity=workspaces.identity_for(group),
            image_digest=given["image_digest"],
            profile_digest=given["profile_digest"],
            policy_digest=given["policy_digest"],
            adapter_digest=given["adapter_digest"]))


def _held(document, *, roles=("implementation",)):
    """Own and relate every static deployment choice before an offer exists."""
    said = document.get("schema") if type(document) is dict else None
    # W325695 review 2026-10-28T18-29-29Z: LAYOUT SELECTION IS INDEPENDENT OF
    # THE CONTEXT MODE, and my first cut conflated them. Treating `/6` as
    # contextual made `provider_context` a required member and sent every `/6`
    # deployment through the retained-implementation-only rule below -- so a
    # fresh `/6` configuration refused for a missing context it never selected,
    # and a review-role one refused outright. `/5` keeps its context rules
    # exactly; `/6` selects a verifier layout and says nothing about context.
    layout_selecting = said in (LAYOUT_CONFIG_SCHEMA, PROVIDER_CONFIG_SCHEMA, WRITER_CONFIG_SCHEMA, WRITER_LAYOUT_CONFIG_SCHEMA)
    # `/6` CARRIES BOTH MEMBERS, which is review 2026-10-28T18-40-44Z's
    # correction: my previous cut made context and layout MUTUALLY EXCLUSIVE,
    # so a valid retained-implementation context deployment that also selected
    # a layout refused both ways -- `/5` for an unexpected `verifier_layout`
    # and `/6` for an unexpected `provider_context`. A deployment may have
    # both, so `/6` is `/5` plus the layout, and WHICH OF THEM APPLIES IS
    # DECIDED BY THE VALUE rather than by the version: a `/6` naming a null
    # context is a fresh deployment, and one naming a context is held to
    # exactly the `/5` rules below. `/5` itself is unchanged -- its member is
    # still required and a null one still refuses there.
    given = dict(_document(
        document, "a single-worker configuration",
        _MEMBERS
        + (("provider_context",)
           if said in (CONTEXT_CONFIG_SCHEMA, LAYOUT_CONFIG_SCHEMA, PROVIDER_CONFIG_SCHEMA, WRITER_CONFIG_SCHEMA, WRITER_LAYOUT_CONFIG_SCHEMA) else ())
        + (("verifier_layout",) if layout_selecting else ())
        + (("provider_contract", "provider_home_root") if said in (PROVIDER_CONFIG_SCHEMA, WRITER_CONFIG_SCHEMA) else ())
        + (("writer_trust", "writer_instance") if said in (WRITER_CONFIG_SCHEMA, WRITER_LAYOUT_CONFIG_SCHEMA) else ())
        + (("execution_policy_selection",) if "execution_policy_selection" in document else ())
        + (("resource_bounds",) if "resource_bounds" in document else ())))
    from baton_v12.job_manager import worker_resources
    if "resource_bounds" in given:
        given["resource_bounds"] = worker_resources.caps(given["resource_bounds"])
    from tools import pool_policy
    pool_policy.selection(given)
    contextual = (said == CONTEXT_CONFIG_SCHEMA
                  or (layout_selecting
                      and given.get("provider_context") is not None))
    if given["schema"] not in (CONFIG_SCHEMA, CONTEXT_CONFIG_SCHEMA,
                               LAYOUT_CONFIG_SCHEMA, PROVIDER_CONFIG_SCHEMA, WRITER_CONFIG_SCHEMA, WRITER_LAYOUT_CONFIG_SCHEMA):
        _refuse(f"a single-worker configuration says {given['schema']!r}; "
                f"this deployment reads {CONFIG_SCHEMA!r}")
    # W325695: THE IMAGE'S OWN VERIFIER-LAYOUT MARKER, as the deployment
    # states it. ABSENT OR NULL IS EXPLICITLY LEGACY and costs nothing: no
    # layout is composed, no document is delivered and the worker takes the
    # descriptor path it takes today. A `/6` configuration naming a marker is
    # the compatible pair, and `source_boundary.compose_verifier_layout`
    # refuses a marker from another topology -- so a wrong one is refused
    # before any runtime starts rather than by a worker mid-run.
    if given.get("verifier_layout") is not None:
        if type(given["verifier_layout"]) is not dict:
            _refuse("the configuration's verifier_layout is the marker "
                    "document this deployment's image declares, or null for "
                    "an explicitly legacy deployment")
    for member in ("authority_store", "workspace_storage", "launch_home",
                   "credential_home", "nominated_source", "task_document"):
        given[member] = _path(given[member], f"the configuration's {member}")
    if given["credential_sources"] is not None:
        given["credential_sources"] = _path(
            given["credential_sources"],
            "the configuration's credential_sources")
    for member in ("authority_uuid", "participant", "principal",
                   "profile_name", "adapter_name", "engine", "network",
                   "launch_contract", "review_route",
                   "retention_disposition"):
        given[member] = _text(given[member],
                              f"the configuration's {member}")
    # 084B1c: A WORKER WITH NO ROLE names `launch_role: null`. It serves any template stage, each assignment in the
    # lane its stage's kind selects (`given_for_job`), so every rule below that a role decides is proved for each lane
    # it can be given (`launch_roles`).
    if given["launch_role"] is not None:
        given["launch_role"] = _text(given["launch_role"], "the configuration's launch_role")
    for member in ("profile_digest", "policy_digest", "adapter_digest",
                   "image_digest", "retention_policy_digest"):
        given[member] = _digest(given[member],
                                f"the configuration's {member}")
    if len(given["authority_uuid"]) != 32:
        _refuse("the configuration's authority_uuid is 32 characters")
    if given["engine"] not in ENGINES:
        _refuse(f"the configured engine is one of {', '.join(ENGINES)}",
                category="policy", code="denied")
    if not _NETWORK.match(given["network"]):
        _refuse("the configured network is one bounded OCI network name",
                category="policy", code="denied")
    group = given["workspace_group"]
    if type(group) is not int or type(group) is bool or group <= 0:
        _refuse("the configured workspace_group is one positive group id")
    manifest = check_manifest_structure(
        given["input_manifest"], "inputManifest",
        what="the configured bootstrap input manifest")
    given["input_manifest"] = manifest
    if manifest["runtime_profile_digest"] != given["profile_digest"]:
        _refuse("the bootstrap input manifest names another runtime profile",
                category="refused", code="precondition")
    if manifest["policy_digest"] != given["policy_digest"]:
        _refuse("the bootstrap input manifest names another policy",
                category="refused", code="precondition")
    if manifest["worker_image_digest"] != given["image_digest"]:
        _refuse("the bootstrap input manifest names another worker image",
                category="refused", code="precondition")
    if manifest["work_ref"]["authority_uuid"] != given["authority_uuid"]:
        _refuse("the bootstrap input manifest names another Authority",
                category="refused", code="precondition")
    if manifest["assignment_contract"] != given["launch_contract"]:
        _refuse("the bootstrap input manifest names another assignment "
                "contract", category="refused", code="precondition")
    if said in (PROVIDER_CONFIG_SCHEMA, WRITER_CONFIG_SCHEMA):
        from baton_v12 import provider_policy
        from baton_v12.worker_manager import provider_home
        if contextual or given["launch_role"] == PUBLICATION_ROLE:
            _refuse("provider policy /2 selects a fresh provider worker")
        binding = given["provider_contract"]
        try:
            if type(binding) is not dict or set(binding) != {"selection", "adapter", "runtime_profile"}:
                raise ValueError("provider contract members disagree")
            selected = provider_policy.selection(binding["selection"])
            provider_policy.validate_adapter(binding["adapter"], selected,
                adapter_digest=given["adapter_digest"],
                tool_policy_digest=manifest["tool_policy_digest"])
            for role in launch_roles(given):
                provider_policy.validate_execution(binding["adapter"], role, given.get("provider_context"))
            provider_policy.validate_credential_slots(binding["adapter"], given["credential_slots"], given["credential_profile"])
            profile = binding["runtime_profile"]
            from baton_v12.job_manager import worker_resources
            if profile.get("resource_bounds", worker_resources.DEFAULT) != given.get("resource_bounds", worker_resources.DEFAULT):
                raise ValueError("worker resource bounds disagree with its runtime profile")
            if (digest(profile) != given["profile_digest"]
                    or profile.get("schema") != "baton.single-implementation-runtime-profile/2"
                    # 084B1c: a worker may name no model; then its profile names none either.
                    or profile.get("model") != selected.get("requested_model")
                    or profile.get("provider") != selected["provider"]
                    or profile.get("reported_identity") != selected.get("reported_identity")
                    or profile.get("cli_build") != selected["cli_build"]
                    or profile.get("runtime_uid") != os.getuid()):
                raise ValueError("provider runtime profile or shared execution identity disagrees")
            root = os.path.join(os.path.dirname(given["workspace_storage"]), "job-work")
            if given["provider_home_root"] != root:
                raise ValueError("provider home root must derive from instance state")
            provider_home.check_placement(root, [given[key] for key in
                ("workspace_storage", "nominated_source", "launch_home", "credential_home")]
                + [os.path.expanduser("~/.claude"), os.path.expanduser("~/.codex")])
        except (ValueError, TypeError, KeyError) as failure:
            _refuse("provider contract refused: " + str(failure))
    # W81857: THE RETENTION DISPOSITION IS THE MANAGER'S OWN CLOSED
    # VOCABULARY, checked here rather than at the act. A configuration naming a
    # word `decide_retention` refuses would start a container, run a provider,
    # freeze and collect its result, and only then discover that nothing may be
    # decided about it -- which is the whole class of failure this preflight
    # exists to move to startup.
    if given["retention_disposition"] not in RETENTION_DISPOSITIONS:
        _refuse(f"the configured retention_disposition is one of "
                f"{', '.join(RETENTION_DISPOSITIONS)}",
                category="policy", code="denied")
    # W103083: WHICH ROLES THIS READING ADMITS, and the default is exactly the
    # rule that stood here. The bootstrap deployment launches one
    # implementation worker and nothing else, so `operations_from`, `factory`
    # and `observation_from` all read with the default and refuse `review` and
    # `integration` as they always did. A composer that serves three stages
    # over one Authority passes the roles it composes -- which is a widening
    # made at ONE call site by a caller that owns the composition, rather than
    # a second copy of this whole preflight with one word changed.
    if given["launch_role"] is not None and given["launch_role"] not in roles:
        _refuse(f"this deployment launches "
                f"{' or '.join(roles)} and this configuration names "
                f"{given['launch_role']!r}", category="policy", code="denied")
    if len(manifest["sources"]) != 1:
        _refuse("the bootstrap deployment accepts exactly one staged source",
                category="policy", code="denied")
    # W81115: AND ITS DESTINATION IS THE ONE THE WORKLOAD STAGES.
    #
    # The certified task contract fixes `source_root` to `source` and the
    # adapter copies exactly `/input/source`, so a manifest naming any other
    # destination composes a root the worker cannot use -- which is how this
    # deployment reached `running` with both fixed worker paths absent. The
    # check also reserves the task document's name from a source directory
    # that would collide with it.
    #
    # W71917 REPLACES THE COPY, NOT THIS RULE. Its ruled direct read-only mount
    # lands the same fixed path; what this pins is the path, which is the part
    # the worker fixes.
    if manifest["sources"][0]["destination"] != SOURCE_DESTINATION:
        _refuse(f"the bootstrap input manifest stages its source at "
                f"{manifest['sources'][0]['destination']!r} and the certified "
                f"workload reads exactly {SOURCE_DESTINATION!r}",
                category="policy", code="denied")
    # W71917: THE SOURCE IS NOMINATED, NOT STAGED, and the descriptor beside
    # it has to say so. `declared_profile` refuses a descriptor carrying no
    # boundary declaration, which is what a `/3` manifest for a COPIED source
    # is -- so a deployment that moved its configuration to `/4` and left its
    # frozen manifest describing a staging is refused here rather than
    # delivering a mount the manifest does not describe. The profile it
    # answers is bounded opaque text; this deployment carries it and reads
    # nothing into it, exactly as the manager does.
    given["source_profile"] = source_boundary.declared_profile(
        manifest["sources"][0])
    # AND THE NOMINATION IS PROVED BEFORE THE AUTHORITY IS OPENED, which is
    # where every other static check in this preflight already happens: a
    # source that is a link, is not a directory, or has a linked ancestor is a
    # configuration mistake, and finding it here means no attempt root exists
    # to leave partial. What it costs is one `lstat` and one `fstat` whatever
    # is inside the tree.
    given["source_nomination"] = source_boundary.nominate_source(
        given["nominated_source"])
    given["workspace_capacity"] = _capacity(given["workspace_capacity"])
    given["task_bytes"] = _task_bytes(given["task_document"],
                                      manifest["human_contract"])
    if type(given["credential_slots"]) is not list:
        _refuse("the configuration's credential_slots is one list")
    if type(given["credential_profile"]) is not dict:
        _refuse("the configuration's credential_profile is one object")
    if given["launch_role"] == PUBLICATION_ROLE:
        # W385695 / REC-9: THE DETERMINISTIC PUBLICATION WORKER HOLDS NO
        # CREDENTIAL, AND THAT IS A REFUSAL RATHER THAN A DEFAULT. The
        # contract's words are "no provider configuration, credential mount or
        # implementation instruction", so a publication worker configured
        # with a slot is refused here, before anything is opened -- and one
        # configured with none composes NO delivery, which `_credential`
        # already answers as "nothing to materialize, nothing to tear down".
        # Every other role keeps `resolved_delivery`'s own rule that an
        # assignment authorizing a credential names at least one slot.
        if given["credential_slots"] or given["credential_profile"]:
            _refuse("a deterministic publication worker declares no "
                    "credential slot and no credential profile; it invokes "
                    "no provider and is delivered no secret",
                    category="policy", code="denied")
        given["credential_resolution"] = None
    else:
        given["credential_resolution"] = credentials.resolved_delivery(
            given["credential_slots"], profile=given["credential_profile"])
    # W81857: THE PRODUCTION LAUNCH IS `/2`, and the preflight authors the
    # exact version this deployment will write. Proving `/1` and then writing
    # `/2` would be proving a document nothing composes.
    for role in launch_roles(given):
        launch.launch_document(session="single-worker-preflight",
                               contract=given["launch_contract"],
                               role=role,
                               transport=exchange.EXCHANGE_TRANSPORT)
    # W71917 RETIRED THE MEASUREMENT THAT STOOD HERE, and its absence is the
    # Work rather than a dropped check.
    #
    # `/3` called `workspaces.directory_manifest(input_source)` and compared it
    # with the manifest's declared `contentManifest`. That is a full no-follow
    # walk of the nominated tree -- every file opened, read whole and digested
    # -- performed by a manager that is ruled not to walk, copy, snapshot,
    # enumerate or hash the source at all. It also could not have kept its
    # promise: the tree it measured was measured before the container started,
    # and nothing bound the bytes the engine later mounted to the bytes this
    # walk read.
    #
    # WHAT REPLACES IT IS NOT A WEAKER VERSION OF IT. The declared
    # `contentManifest` for a nominated destination describes the empty
    # MOUNTPOINT this manager stages, which is a statement this manager can
    # keep; `_source_manifest` below holds the configuration to exactly that,
    # so a manifest still claiming to have measured somebody else's tree is
    # refused. Which revision the material actually is, is the worker's
    # question, answered against the base its own profile declares -- and it is
    # answered inside the container, over the tree that is really mounted.
    _source_manifest(manifest["sources"][0])
    if contextual:
        selected = _document(given["provider_context"], "required provider context", ("mode", "storage", "profile_digest"))
        if selected["mode"] != "required" or given["launch_role"] != "implementation" or given["retention_disposition"] != "retain":
            _refuse("required provider context is retained implementation only", category="policy", code="denied")
        given["provider_context"] = {"mode": "required", "storage": _path(selected["storage"], "context storage"), "profile_digest": _digest(selected["profile_digest"], "context profile")}
        _context_declaration(manifest["outputs"])
    elif any(one["name"] == "provider-context-receipt" for one in manifest["outputs"]):
        _context_declaration(manifest["outputs"])
        if given["launch_role"] == "implementation":
            _refuse("reserved context receipt requires context implementation deployment")
    return given


def launch_roles(given):
    """084B1c, 084L3: the roles a held deployment's adapter is composed to launch (`bootstrap.lanes_of`): an operation's
    its own; any other role, or none, its own and each internal lane's (`lane_given`) under the same adapter, whose
    label covers them (`provider_policy.launch_roles`: a design adapter's too)."""
    from tools.bootstrap import lanes_of
    return lanes_of(given["launch_role"])


def lane_given(given, lane):
    """084L3 (owner Round 12, 2026-12-22: "workers can fulfil any role"): THE CONFIGURATION a worker configured GIVEN
    serves an assignment in LANE under (a template stage's, `stage_lane`): its own when its role runs in that lane
    (`bootstrap.lane_role`), else the lane's role and the route that role hands its result on to
    (`pool.REVIEW_ROUTES`). A configured role restricts nothing. GIVEN is never written to."""
    from tools.bootstrap import lane_role
    role = lane_role(given.get("launch_role"), lane)
    if role == given.get("launch_role"):
        return given
    from tools.pool import REVIEW_ROUTES
    return dict(given, launch_role=role, review_route=REVIEW_ROUTES[role])


# The `contentManifest` of an empty tree, which is what this deployment stages
# at a nominated destination. Written as the four members rather than measured,
# because measuring an empty directory this deployment created to compare
# against a constant would be a walk performed to learn something already
# known.
EMPTY_TREE_DIGEST = digest([])


def _source_manifest(source):
    """Hold a nominated source descriptor to the empty tree it really stages.

    W71917. A nominated source is MOUNTED, so what this deployment puts in the
    input root at that destination is an empty mountpoint -- and the frozen
    manifest's `contentManifest` for it must describe exactly that. A manifest
    declaring 353 entries and eleven megabytes at a destination this manager
    stages nothing into is not a smaller mistake than a wrong digest: it is
    the whole staged-versus-nominated confusion, written into the document a
    result is later measured against.

    THIS IS NOT A MEASUREMENT OF THE NOMINATED TREE and cannot become one. It
    reads four numbers out of the configuration and compares them with
    constants; nothing under the nominated path is opened, and the check costs
    the same whatever is behind the mount.
    """
    content = source["content_manifest"]
    expected = {"entries": [], "entry_count": 0, "total_bytes": 0,
                "tree_digest": EMPTY_TREE_DIGEST}
    if content != expected:
        _refuse("the bootstrap input manifest declares content at a NOMINATED "
                "source destination; this deployment mounts that directory "
                "read-only and stages an empty mountpoint, so the declared "
                "contentManifest is the empty tree's or it describes material "
                "nobody staged", code="digest")
    return content


def _capacity(capacity):
    """The deployment's declared workspace capacity, owned then composed.

    ONE MEMBER AND NO MORE, read here so the refusal names the configuration
    member a deployment can fix, and then handed to the manager's own
    `workspace_capacity` -- which is what holds it to the floor above bounded
    scratch and to this build's ceiling. One rule, at its owner.

    THE ENTRY COUNT IS GONE RATHER THAN CARRIED, because W71917 rules that this
    document may not declare what nothing applies. `max_entries` was validated
    here, passed down, and then reached no mount, no runtime and no sweep; a
    deployment that set it was answering a question this delivery never asked.
    A closed member set makes the removal a refusal rather than a silent
    ignore, which is the point of removing it from the set rather than merely
    from the docstring.
    """
    given = _document(capacity, "the configuration's workspace_capacity",
                      ("max_bytes",))
    return source_boundary.workspace_capacity(given["max_bytes"])


def _task_bytes(place, contract):
    """The frozen workload document, READ ONCE and held as exact bytes.

    W81115. `single_worker` composed an input root carrying the two protocol
    manifests and the staged source and nothing else, while the certified
    worker opens `/input/task.json` before it does any provider work. The Job
    projection therefore reached `running` over a root the worker refuses, and
    no later operation could make the document appear.

    READ HERE, WHICH IS BEFORE ANYTHING EXISTS TO UNDO. This runs inside static
    configuration validation -- before the Authority is opened, before an offer
    is made, before an attempt or a workspace exists -- so every refusal below
    happens with no attempt root to leave partial and nothing to settle.

    HELD AS BYTES, AND THE PATH IS NEVER REOPENED. What this deployment
    delivers is decided once, here; a change to the configured path afterwards
    cannot change what a later composition publishes. That is also why the
    bytes rather than the path are what the constructed deployment carries.

    NO-FOLLOW, ORDINARY, BOUNDED, in that order and for three different
    reasons. A final symlink is a path this deployment did not choose;
    a directory, FIFO or device is not a document; and one byte past the
    worker's own ceiling is material the receiving end will never see whole.
    `O_NONBLOCK` so that opening a FIFO nobody has opened for writing answers
    rather than hanging the whole deployment before it starts.

    AND IT IS THE MANIFEST'S HUMAN CONTRACT, which is the approved decision
    this rests on. For THIS production profile the task document IS the input
    manifest's `human_contract` artifact, so the frozen manifest already
    carries its media type, its width and its digest -- and holding the bytes
    to them is what makes the delivery digest-bound rather than
    path-trusting. The locator stays provenance and is never read as a host
    path.

    WHAT IS DELIBERATELY NOT DONE HERE. The document's provider-specific
    schema is not parsed. `claude_agent` owns that vocabulary at the receiving
    end, and a host-side copy of it would be a second reader of one contract --
    which is exactly what the retired dogfood helpers were, and why they could
    not be reused: they follow the final symlink, parse on the host, and
    reserialize the object instead of delivering the bytes.
    """
    if type(contract) is not dict:
        _refuse("the bootstrap input manifest carries no human contract")
    if contract["media_type"] != "application/json":
        _refuse(f"this profile's task document is the input manifest's "
                f"human contract and that artifact is "
                f"{contract['media_type']!r} rather than 'application/json'",
                category="refused", code="precondition")
    if type(contract["bytes"]) is not int or type(contract["bytes"]) is bool \
            or contract["bytes"] > MAX_TASK_BYTES:
        _refuse(f"this profile's human-contract artifact is wider than the "
                f"{MAX_TASK_BYTES}-byte ceiling the workload reads",
                code="limit")
    try:
        handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                         | os.O_NONBLOCK)
    except OSError as failure:
        _refuse(f"the configured task document could not be opened "
                f"({type(failure).__name__})", code="path")
    try:
        found = os.fstat(handle)
        if not stat.S_ISREG(found.st_mode):
            _refuse("the configured task document is one ordinary file",
                    code="path")
        pieces = []
        remaining = MAX_TASK_BYTES + 1
        while remaining:
            part = os.read(handle, remaining)
            if not part:
                break
            pieces.append(part)
            remaining -= len(part)
    finally:
        os.close(handle)
    raw = b"".join(pieces)
    if len(raw) > MAX_TASK_BYTES:
        _refuse(f"the configured task document is wider than "
                f"{MAX_TASK_BYTES} bytes", code="limit")
    if len(raw) != contract["bytes"]:
        _refuse(f"the configured task document is {len(raw)} bytes and this "
                f"profile's human-contract artifact declares "
                f"{contract['bytes']}", code="digest")
    if digest_of_bytes(raw) != contract["content_digest"]:
        _refuse("the configured task document is not the content this "
                "profile's human-contract artifact names", code="digest")
    return raw


def _sayable(message, instead):
    """Own another component's diagnostic before it becomes a refusal's.

    Re-review 2026-09-03T18:49:20Z [P1]. `ContractRefusal` refuses to be
    CONSTRUCTED around a live bearer, so quoting a credential source's own
    text raised `integrity/secret-leak` out of this deployment's handler --
    which left the stage with no ending and the provider called again on every
    tick. The secret never reached a durable surface and the accepted ending
    was lost, which is its own defect.

    The shipped §13 rule decides, rather than a second copy of it here, and
    what replaces an unsayable diagnostic says why it was replaced.
    """
    try:
        check_no_durable_secret(message,
                                what="a credential source's own diagnostic")
    except ContractRefusal:
        return instead
    return message


def _now():
    moment = datetime.now(timezone.utc)
    return (moment.strftime("%Y-%m-%dT%H:%M:%S.")
            + f"{moment.microsecond // 1000:03d}Z")


def _bearer():
    import secrets
    return secrets.token_urlsafe(32)


def _engine_run(argv, *, seconds=None):
    finished = subprocess.run(argv, capture_output=True,
                              timeout=600 if seconds is None else seconds)
    return {"status": finished.returncode,
            "stdout": finished.stdout.decode("utf-8", "replace"),
            "stderr": finished.stderr.decode("utf-8", "replace")}


def _assignment(row):
    return {"work_ref": {"authority_uuid": row["authority_uuid"],
                         "work_id": row["work_id"]},
            "participant": row["participant"],
            "generation": row["claim_generation"]}


def _claim_facts(row):
    assignment = _assignment(row)
    decision = {"endpoint": row["participant"],
                "principal": row["claim_principal"],
                "effective_scope": row["claim_scope"],
                "role": row["claim_role"], "grant": row["claim_grant"],
                "policy_generation": row["claim_policy_generation"]}
    return {"assignment": assignment, "claim_event": row["claim_event_seq"],
            "decision": decision}


def _assignment_manifest(given, row, attempt_id, offer_id):
    manifest = given["input_manifest"]
    document = {
        "version": {"major": 1, "minor": 0},
        "manifest_id": "assignment-" + digest(attempt_id)[7:31],
        "created_at": row["accepted_at"], "extensions": {},
        "schema": "baton.worker-manifest/assignment",
        "assignment_ref": _assignment(row),
        "assignment_contract": manifest["assignment_contract"],
        "offer_id": offer_id, "runtime_attempt_id": attempt_id,
        "input_manifest_digest": manifest["manifest_digest"],
        "policy_digest": manifest["policy_digest"],
        "runtime_profile_digest": manifest["runtime_profile_digest"],
        "claim_receipt_digest": digest(_claim_facts(row)),
        "claim_event_seq": row["claim_event_seq"],
        "activated_at": row["decided_at"]}
    document["manifest_digest"] = digest(document)
    return check_manifest_structure(
        document, "assignmentManifest",
        what="the bootstrap assignment manifest")



def offered_job_input(control, offer_id, manifest, what):
    """02O: the Job input identity this execution's already-issued offer
    recorded when it names this manifest (an execution in flight across the
    projection change), else the current projection."""
    from baton_v12.worker_manager.offers import offer_input_digest
    return recorded_job_input(manifest, offer_input_digest(control, offer_id), what)


def recorded_job_input(manifest, input_digest, what="this single worker's configured input"):
    """02O: an offer recorded under the pre-02O Job input projection of this
    same manifest still matches; otherwise the current projection is expected."""
    from baton_v12.contracts.manifest import names_job_input
    if input_digest is not None and names_job_input(manifest, input_digest, what=what):
        return input_digest
    return job_input_identity(manifest, what=what)

class _AuthoritySession:
    """The exact Authority surface this implementation deployment carries.

    The core Session owns the lifecycle operations and gate discharge this worker needs.
    ``AuthorityPort`` also names conversational publication; this bootstrap
    does not run inquiry sessions, so that capability is an explicit
    typed refusal rather than a successful-looking no-op.
    """

    __slots__ = ("_session",)

    def __init__(self, session):
        self._session = session

    @property
    def participant(self):
        return self._session.participant

    def project_work(self, *arguments):
        return self._session.project_work(*arguments)

    def slot_holder(self, *arguments):
        return self._session.slot_holder(*arguments)

    def assignment_of(self, *arguments):
        return self._session.assignment_of(*arguments)

    def job_runs(self, *arguments):
        """05S round 4 (T1): the Job's Run selection, a read the core Session
        already carries. `run_replacement.acceptance` asks it before a
        verifier-directory refusal prints `job replace-run`."""
        return self._session.job_runs(*arguments)

    def cancel(self, *arguments):
        return self._session.cancel(*arguments)

    def end(self, *arguments):
        """W385695: the holder's own exact-expect release, forwarded.

        A deterministic publication ends because it FINISHED, and the Work it
        reused must return to `queued` for the independent reviewer -- which
        is the Authority's `end` and not its `cancel`: a cancellation fences
        the generation behind a quiescence gate, and there is nothing here to
        hold a gate for once the runtime is positively stopped and its result
        collected. Forwarded and not composed: the operands are the caller's
        and the session is this participant's own.
        """
        return self._session.end(*arguments)

    def claim(self, *arguments):
        return self._session.claim(*arguments)

    def settle_operation(self, *arguments):
        return self._session.settle_operation(*arguments)

    def satisfy_gate(self, operands):
        return self._session.satisfy_gate(operands)

    def route_fenced(self, operands):
        """W125189's act, forwarded like the pass and for the same reason.

        W122060. It is the DEPLOYMENT's transition rather than the Worker
        Manager's: `AuthorityPort` names the operations that manager performs
        and this is not one of them -- it moves a Work to the route its next
        role is served on, while the original runtime gate still holds. The
        manager has no business in that, and the port deliberately keeps the
        concrete Authority outside its import boundary.

        FORWARDED AND NOT COMPOSED. Every operand is the caller's, derived from
        committed records it owns: the original assignment, the cancellation
        this ending's own checkpoint fenced under, and the two routes. This
        carries them.
        """
        return self._session.route_fenced(operands)

    def publish_answer(self, *arguments):
        del arguments
        _refuse("the bootstrap implementation deployment carries no inquiry "
                "publication capability", category="refused",
                code="capability")

    def pass_work(self, *arguments):
        """W81857: the ONE lifecycle transition this deployment's ending makes.

        ADDED HERE RATHER THAN REACHED THROUGH THE PORT. `AuthorityPort` is the
        narrow capability the Worker Manager holds, and every operation on it
        is one that manager performs; a pass is the DEPLOYMENT's act -- it ends
        the assignment and moves the Work's Route in one authority
        transaction -- and widening the manager's port to carry it would give
        the manager an authority it has no operation for.

        The wrapper stays a wrapper: it forwards one exact operand document to
        the real session, exactly as the other lifecycle operations above do,
        and the answer is held to its shape at the one caller that reads it.
        """
        return self._session.pass_work(*arguments)


def _more_than_the_mountpoint(inputs, boundary):
    """Whether an uncomposed input root holds anything this deployment did not
    just establish.

    W71917 MADE "EMPTY" THE WRONG QUESTION. Before this Work, a root with no
    protocol pair and any entry at all was partial, and the test was one
    `os.listdir`. The boundary is now composed BEFORE the root is frozen --
    it has to be, because freezing closes the directory the mountpoint lives
    in -- so the ordinary pre-composition state is a root holding exactly one
    entry: the empty mountpoint. A rule that called that partial would refuse
    every first composition.

    SO THE QUESTION IS "ANYTHING ELSE", and the mountpoint is excluded by the
    name the composed boundary answers rather than by a constant, so a root
    holding a directory called `source` that this composition did not
    establish is not quietly forgiven.

    AND THE MOUNTPOINT ITSELF IS PROVED WITHOUT ENUMERATING IT. A directory on
    another filesystem than its parent is a live bind, and reading it would be
    reading the nominated source -- the one thing this deployment does not do.
    That case is refused on the DEVICE, before anything is listed. Only once
    it is provably this manager's own directory is it peeked at, and then for
    one entry rather than a walk: leftovers from the retired copied bootstrap
    are material whose provenance this composition cannot prove, and adopting
    them is exactly what the partial-root rule exists to stop.
    """
    for name in os.listdir(inputs):
        if name != os.path.basename(boundary.mountpoint):
            return True
    place = boundary.mountpoint
    if not os.path.isdir(place):
        return True
    if os.lstat(place).st_dev != os.lstat(inputs).st_dev:
        # A LIVE BIND, and this is where it is refused rather than read. It is
        # not an ordinary state -- the engine binds inside the container's own
        # mount namespace -- so a host-side one is somebody else's mount over
        # this manager's mountpoint.
        return True
    with os.scandir(place) as reading:
        for _entry in reading:
            return True
    return False


# W125032: WHAT AN AUTHORITY REFUSAL OF A CLAIM MEANS TO THIS MANAGER.
#
# `work/records/2026/09/finding-v12-composed-ending-consumer/findings/
# finding-concrete-claim-adapter/`, implementing the approved
# `finding-authority-refusal-containment/ALLOCATION-PROPOSAL-2026-09-09.md`.
#
# CLOSED, AND DERIVED FROM NOTHING THE SOURCE WROTE IN PROSE. `Refusal` carries
# an optional unstructured code and a durability flag, and the claim-raising
# sites set no code at all -- so reading the MESSAGE to decide whether this was
# a policy, a stale identity or a collision would be inventing a vocabulary the
# source does not have and cannot keep stable. These two shapes are the ones
# the source actually produces, and each maps onto a pair this manager already
# owns.
_CLAIM_REFUSED = ("refused", "precondition")
_CLAIM_AMBIGUOUS = ("ambiguous", "operation")
_CLAIM_UNKNOWN = ("integrity", "schema")

# AND THE DIAGNOSTIC FOR THE SHAPE THIS BUILD DOES NOT RECOGNISE IS STATIC.
# Copying an unknown source code into a closed manager vocabulary would put a
# value nobody owns where a reader expects one that is owned, and a malformed
# durability flag is not evidence of durability -- so neither is carried.
_UNKNOWN_CLAIM_SHAPE = ("the authority refused this claim with a code or "
                        "durability this build does not recognise; a source "
                        "shape it cannot read is not one it may classify")
_UNREADABLE_CLAIM_DIAGNOSTIC = ("the authority refused this claim and its own "
                                "diagnostic could not be carried safely")


def _claim_refusal(refusal):
    """One concrete Authority claim refusal, as this manager's own.

    THE MAPPING IS THE WHOLE OF IT and it reads three inert facts: whether the
    source named a code, whether it said the refusal was durable, and what it
    said. Nothing else is consulted and nothing is retried, disposed, retired
    or released here -- a mapping decides what a refusal MEANS, and what to do
    about it belongs to the scheduler that already reads the manager's own
    canonical receipt.

    `durable=False` ON EVERY ANSWER, including the ambiguous one. Durability is
    a statement about a MANAGER receipt, and a remotely durable failure is
    exactly the case where this manager has none -- so recording one would be
    this deployment asserting a local outcome it never wrote. `ambiguous` is
    the honest pair for that: leave the settlement to the existing public
    operation recovery.

    THE SOURCE'S OWN WORDS ARE BOUNDED BEFORE THEY ARE CARRIED, through the
    same `label_of` every other caller-supplied diagnostic in this
    distribution goes through, and a diagnostic that cannot be composed at all
    falls back to a static one rather than chaining a raw exception out of a
    refusal path.
    """
    code = getattr(refusal, "code", _UNKNOWN_CLAIM_SHAPE)
    durable = getattr(refusal, "durable", _UNKNOWN_CLAIM_SHAPE)
    # `is True` / `is False` AND NOT TRUTHINESS. `1 == True`, and a flag of
    # any other shape is a source this build was not written against rather
    # than a quiet yes.
    if code is None and durable is False:
        category, why, detail = _CLAIM_REFUSED + (_claim_detail(refusal),)
    elif code is None and durable is True:
        category, why, detail = _CLAIM_AMBIGUOUS + (_claim_detail(refusal),)
    else:
        category, why, detail = _CLAIM_UNKNOWN + (_UNKNOWN_CLAIM_SHAPE,)
    try:
        return ContractRefusal(category, why, detail)
    except AssertionError:
        # ONLY THE DIAGNOSTIC REJECTION, and review 2026-09-09T04-50-13Z is
        # right that the first cut said otherwise. `except BaseException` here
        # turned an injected `KeyboardInterrupt`, `MemoryError` or
        # `RuntimeError` at this constructor into an ordinary
        # `refused/precondition` result -- which is the broad catch this
        # boundary was written to avoid, one line away from the mapping that
        # avoids it.
        #
        # `AssertionError` IS THE WHOLE OF THE INTENDED REJECTION, and it is
        # the owner's own choice of type rather than this module's guess:
        # `ContractRefusal` classifies a message that is not text, not
        # encodable or too long as a defect at the RAISING SITE and says so
        # with an assertion. The pair is one of three constants here, so the
        # message is the only operand that can be rejected -- and the refusal
        # keeps its meaning while losing only the words it could not carry.
        return ContractRefusal(category, why, _UNREADABLE_CLAIM_DIAGNOSTIC)


def _claim_detail(refusal):
    """The source's own account of the refusal, bounded and encodable."""
    return (f"the authority refused this claim: "
            f"{label_of(getattr(refusal, 'message', None))}")


class _ManagerClaimSession(_AuthoritySession):
    """The session the MANAGER's port is given, and the only thing it changes.

    W125032. WHY THIS EXISTS AT ALL. One refused claim used to abort a whole
    serving sweep: `authority.errors.Refusal` is not a `ContractRefusal`, so
    the scheduler's per-stage handler did not contain it, and an ordinary
    wrong-route claim on one Job stopped every other Job in the same tick.

    WHY IT IS HERE AND NOT AT THE PORT OR THE SCHEDULER. `AuthorityPort` keeps
    the concrete Authority module graph outside its import boundary on purpose,
    and teaching the generic scheduler about one deployment's exception type
    would make every injected operation depend on it. This deployment already
    imports that Authority -- it opens the handle -- so the translation belongs
    exactly here, at the one seam that already knows both vocabularies.

    IT OVERRIDES ONE METHOD. Every other forwarder is inherited unchanged, so
    each keeps its own result and refusal identity, `satisfy_gate` included;
    a successful claim is returned exactly as the session answered it; and an
    exception that is not an Authority `Refusal` -- a programming error, a
    transport failure, an existing `ContractRefusal` -- travels out untouched,
    because a boundary that swallowed those would be hiding defects rather than
    containing refusals.

    `_AuthoritySession` IS STILL WHAT THE DEPLOYMENT HOLDS. The two wrap the
    SAME already-minted participant session, so nothing new is minted and no
    second capability exists; what differs is only which of them the manager's
    port was handed.
    """

    __slots__ = ()

    def claim(self, *arguments):
        try:
            return self._session.claim(*arguments)
        except Refusal as refusal:
            # `from None` DELIBERATELY. A chained cause would carry the source
            # exception -- and the diagnostic this boundary just decided not to
            # carry -- out through every reader of the refusal.
            raise _claim_refusal(refusal) from None


class _RecordedRuntime:
    """The runtime adapter a HISTORICAL ending is typed against.

    W122060. THE DRIVER TYPES ITS WHOLE ADAPTER SURFACE BEFORE IT DECIDES
    which ending it is performing, and it is right to: "a composite that finds
    out halfway through that it cannot finish has already stopped somebody's
    container". But a resumed ending is reached only once the runtime is
    destroyed and its two roots are gone, so there is nothing left to compose a
    real adapter over -- and composing one anyway would mean allocating
    directories this ending has already positively let go.

    SO THIS IS THE SHAPE AND EXPLICITLY NOT THE CAPABILITY. It answers the one
    identity the custody receipts bind -- the custodian image this deployment
    is configured with, which is a configured fact and not a claim about a
    container -- and every verb refuses. `_resumed_implementation` says it
    "grants no writer, mounts nothing, starts nothing, stops nothing, seals
    nothing, collects nothing, destroys nothing, asks no engine and asks no
    worker: the adapter is not touched", and this is that sentence made
    unfalsifiable from the deployment's side: a historical ending that reached
    any of these would refuse in this object's words rather than quietly
    performing an act over evidence somebody has already been given.
    """

    __slots__ = ("custodian_image_digest",)

    # THE UNION OF WHAT THE ACCEPTED ENDINGS TYPE, mirrored deliberately.
    # `review_driver.RUNTIME_ADAPTER` is the driver's own tuple and this is the
    # deployment's account of the same surface; a member added there and not
    # here refuses at `_typed` with the verb named, which is the failure this
    # composition wants rather than a silent absence.
    VERBS = ("stop", "list", "observe", "seal", "collect", "retain", "destroy",
             "normalize_directory", "prove_line_consumable",
             # W285465, review 2026-09-28T06-52-46Z: the ending's writer listing joins the
             # surface, as the REFUSING shape like every other verb here. A historical
             # resume performs no runtime act, so an inert adapter that ANSWERED this --
             # with an empty list, say -- would be fabricating the very observation the
             # ordinary ending exists to establish. It refuses in this object's words
             # instead, and the typing succeeds because the shape is present.
             "surviving_helpers")

    def __init__(self, image_digest):
        self.custodian_image_digest = image_digest

    @staticmethod
    def _refused(verb):
        def act(*arguments, **operands):
            del arguments, operands
            _refuse(f"a historical composed ending performs no runtime act "
                    f"and this one reached {verb!r}; the attempt's runtime was "
                    f"destroyed and its roots let go, so there is nothing for "
                    f"this to be about", category="refused", code="capability")
        return act

    def __getattr__(self, name):
        if name in _RecordedRuntime.VERBS:
            return _RecordedRuntime._refused(name)
        raise AttributeError(name)


# W61599: THE ACTIVITY INGESTION HELPER, AND THE ONE SLOT THAT ADMITS IT.
#
# WHY A MODULE-LEVEL REGISTRY RATHER THAN A FIELD ON A COMPOSITION. Two
# DISTINCT compositions can be built over the same control store in one
# process, and exclusion that lived on either of them would not see the other.
# Keying admission on the store a deployment actually HOLDS is what makes the
# rule stable across both factories and across recomposition.
#
# AND THE KEY CARRIES NO ATTEMPT. An earlier revision keyed it per
# `(store, attempt)` and did not exclude anything: a composition holding a
# blocked helper for attempt A left `(store, B)` free, so a replacement started
# a SECOND helper against the same store while the first was still unresolved.
# One slot per store identity is what actually forbids that.
_ACTIVITY_LOCK = threading.Lock()
_ACTIVITY_HELPERS = {}

# HOW MANY STORE IDENTITIES THIS PROCESS WILL ADMIT AT ONCE. Bounded for the
# reason every other limit in this path is: exceeding it means NO new helper,
# which fails toward no diagnostic rather than toward unbounded growth. It is
# deliberately distinct from the worker's own file bound.
MAX_ACTIVITY_ADMISSIONS = 64

# THE FINITE STOP, matching the worker's own publisher bound so neither side
# waits on the other.
ACTIVITY_STOP_SECONDS = 2


def _store_identity(control_store):
    """The FILE this deployment's held control store actually has open.

    ASKED OF THE HANDLE, NOT OF A CONFIGURATION. Neither factory is given a
    control-store path -- the caller opens the store and hands the handle over
    -- and the identity that matters is the one two compositions would actually
    collide on, which is the database file rather than the string somebody
    passed in. `ControlStore._path_of` asks SQLite the same question for the
    same reason.

    ANSWERS `None` FOR A STORE WITH NO FILE. An in-memory store names none, and
    an identity this module cannot establish is one it will not admit a helper
    under -- no diagnostic is the safe direction.
    """
    connection = getattr(control_store, "_connection", None)
    if connection is None:
        return None
    try:
        for row in connection.execute("PRAGMA database_list"):
            if row[1] == "main" and row[2]:
                return os.path.realpath(row[2])
    except Exception:                                      # noqa: BLE001
        return None
    return None


class _ActivityIngestion:
    """One off-loop reader of the optional activity document.

    W61599. WHAT THIS EXISTS TO KEEP OFF THE SERVING LOOP is a file read and a
    store write. The sweep is serial: a slow store on that thread delays every
    pass, stage and cleanup behind it, and a diagnostic that could do that
    would cost more than the count it publishes is worth.

    ITS STORE HANDLE IS ITS OWN AND IS OPENED ON ITS OWN THREAD, because a
    `sqlite3` connection belongs to the thread that opened it. It never shares
    the serving handle, and no other thread ever touches it.

    THE ENQUEUE IS A SLOT ASSIGNMENT. One request, newest wins, and it cannot
    block -- which is what makes calling it from the serving loop safe.
    """

    __slots__ = ("_identity", "_place", "_incarnation", "_clock", "_lock",
                 "_wake", "_stop", "_slot", "_thread", "_token")

    def __init__(self, identity, token, *, incarnation, clock):
        self._identity = identity
        self._token = token
        self._place = identity
        self._incarnation = incarnation
        self._clock = clock
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = False
        self._slot = None
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def enqueue(self, request):
        """Newest request wins. NEVER blocks and never raises at the caller."""
        with self._lock:
            self._slot = request
        self._wake.set()

    def stop(self, seconds=ACTIVITY_STOP_SECONDS):
        """Ask it to finish and WAIT A FINITE BOUND. Answers whether it did.

        A FALSE ANSWER IS NOT A FAILURE TO REPORT LATER AND FORGET. The slot
        stays occupied, the handle stays open, and the composition that called
        this reports the unresolved helper. Leaking a handle is the lesser
        fault; closing one under a live writer is a use-after-close, and this
        object is the only thing that may close its own.
        """
        with self._lock:
            self._stop = True
        self._wake.set()
        thread = self._thread
        if thread is None:
            return True
        thread.join(seconds)
        return not thread.is_alive()

    def _serve(self):
        store = None
        try:
            while True:
                self._wake.wait()
                with self._lock:
                    self._wake.clear()
                    request, self._slot = self._slot, None
                    stopping = self._stop
                if request is not None:
                    # THE HANDLE IS OPENED ON FIRST USE, ON THIS THREAD. A
                    # deployment that never serves an attempt never opens a
                    # second connection to its own control store, and one that
                    # does opens it exactly once -- on the thread that will
                    # close it, which is what `sqlite3` requires.
                    if store is None:
                        store = ControlStore.open(
                            self._place, incarnation=self._incarnation,
                            clock=self._clock)
                    self._ingest(store, request)
                if stopping:
                    return
        except BaseException:                              # noqa: BLE001
            # A HELPER THAT CANNOT OPEN ITS OWN HANDLE SIMPLY DOES NOT INGEST.
            # It is a diagnostic; nothing in this deployment branches on the
            # count, so the exit path below is the whole of the consequence.
            return
        finally:
            # THE OWNING THREAD CLOSES ITS OWN HANDLE DURING ITS OWN
            # FINALIZATION, and this is the only place that ever happens. A
            # timed-out `stop` never reaches here, which is exactly why it
            # leaves the handle open and the slot held.
            if store is not None:
                try:
                    store.close()
                except BaseException:                      # noqa: BLE001
                    pass
            self._release()

    def _release(self):
        with _ACTIVITY_LOCK:
            if _ACTIVITY_HELPERS.get(self._identity) is self._token:
                del _ACTIVITY_HELPERS[self._identity]

    @staticmethod
    def _ingest(store, request):
        """One activity document, read and recorded. NOTHING ELSE.

        EVERY IDENTITY IS THIS MANAGER'S. The event root is a LOCAL CAPABILITY
        composed by the deployment that made the delivery -- it is never read
        from the document and never supplied over the wire -- and the six
        compared fields are the manager's own: the attempt and the session
        travel in the request, the sequence, operation and operation id are
        derived by rule, and the command digest is read back from the command
        THIS MANAGER published into a namespace the container holds read-only.

        NO ADOPTION RUNS HERE. `launch.adopt` proves a delivery by authoring
        and comparing its canonical bytes, which is a write-path proof this
        diagnostic has no business performing.

        A REFUSAL INGESTS NOTHING. Absent, foreign, mis-bound, hostile or
        oversized material leaves the projection exactly as it was -- unknown,
        or at its last observed value -- because that is already what absence
        means here and a diagnostic must not be able to say more than it saw.
        """
        delivery = exchange.ExchangeDelivery(attempt_id=request["attempt_id"],
                                             root=os.path.realpath(request["root"]))
        try:
            expected = exchange.activity_identities(
                delivery, session=request["session"])
            if expected is None:
                return
            total = exchange.observed_activity(delivery, expected)
        except ContractRefusal:
            return
        except OSError:
            return
        if total is None or total <= 0:
            # ONLY A POSITIVE TOTAL IS RECORDED. A zero would read as
            # "observed, and empty", which is a different answer from "nothing
            # observed yet" and is not one this manager has evidence for.
            return
        try:
            attempts.observe_activity(store,
                                      attempt_id=request["attempt_id"],
                                      bytes_observed=total)
        except ContractRefusal:
            # THE OWNER'S OWN RULES DECIDE. A repeat is a no-op there and a
            # regression is refused there; neither is this reader's to
            # second-guess, and neither may reach the serving loop.
            return


def activity_ingestion(control_store, *, clock=None):
    """Admit ONE ingestion helper for the store this deployment holds, or none.

    W61599. THE SLOT IS ACQUIRED ATOMICALLY, WITHOUT WAITING, AND BEFORE THE
    HELPER STARTS. A composition that found it occupied starts NO helper and
    ingests nothing: the deployment composes and runs exactly as it would
    otherwise, and only the optional diagnostic is absent -- which is what
    "optional" has meant throughout this design.

    THE SLOT IS HELD UNTIL POSITIVE TERMINATION. An abandoned or timed-out stop
    leaves it occupied indefinitely, and that is the point rather than a leak:
    no successor may start while a predecessor may still be writing to the same
    store.

    CONSTRUCTION FAILURE RELEASES IT ONLY IF NO HELPER STARTED. Once the thread
    is running, the slot belongs to that thread and its own exit is what frees
    it.

    BOTH FACTORIES CALL THIS ONE FUNCTION. Neither has a copy, which is the
    whole reason the exclusion holds across distinct compositions.
    """
    identity = _store_identity(control_store)
    if identity is None:
        return None
    incarnation = getattr(control_store, "incarnation", None)
    if type(incarnation) is not str or not incarnation:
        return None
    token = object()
    with _ACTIVITY_LOCK:
        if identity in _ACTIVITY_HELPERS:
            return None
        if len(_ACTIVITY_HELPERS) >= MAX_ACTIVITY_ADMISSIONS:
            return None
        _ACTIVITY_HELPERS[identity] = token
    helper = _ActivityIngestion(identity, token, incarnation=incarnation,
                                clock=clock or getattr(control_store, "_now",
                                                       None) or _now)
    try:
        return helper.start()
    except BaseException:
        with _ACTIVITY_LOCK:
            if _ACTIVITY_HELPERS.get(identity) is token:
                del _ACTIVITY_HELPERS[identity]
        raise


def activity_release(helper, *, seconds=ACTIVITY_STOP_SECONDS):
    """Stop one helper and REFUSE if it did not resolve.

    Both factories unwind through this, so the staged path's collected refusal
    and the bootstrap path's `dispose` report the same fact in the same words.
    """
    if helper is None:
        return
    if not helper.stop(seconds):
        _refuse(f"this deployment's activity ingestion helper did not stop "
                f"within {seconds}s; its control store handle and its "
                f"admission are deliberately left held, because closing a "
                f"handle under a live writer is a use-after-close and no "
                f"successor may start while this one may still be writing",
                category="unavailable", code="transport")


class _UncooperativeAgent:
    """What this deployment has instead of a cooperative cancellation channel.

    W236087. `attempts.request_cancellation` asks the AGENT to wind down before
    it asks the runtime to stop, because a cooperative shutdown is the thing a
    kill does not give. This deployment's worker speaks through a durable FILE
    EXCHANGE and has no such channel: nothing here can reach a provider turn
    that is already in flight.

    SO IT SAYS SO, and the settlement travels back un-summarized -- which is
    exactly what `_order_quiescence` does with it. Two alternatives were both
    worse. Raising would have been accurate and then unhelpful: a throwing
    agent still lets the stop happen and is then RE-RAISED, so every ordinary
    cancellation would end in an exception whose meaning was "as expected".
    Returning a bare success would have been a deployment telling the manager
    that a worker had cooperated with an order it never received.
    """

    __slots__ = ("_given",)

    def __init__(self, given):
        self._given = given

    def cancel(self, command):
        held = boundaries.document(
            command, "a cancellation command",
            required=("attempt_id", "assignment", "runtime_id",
                      "operation_id"))
        return {"cooperative": False,
                "participant": self._given["participant"],
                "attempt_id": held["attempt_id"],
                "operation_id": held["operation_id"],
                "why": "this deployment's worker is driven through a durable "
                       "file exchange and carries no cooperative cancellation "
                       "channel; the runtime stop below is the whole of the "
                       "order this attempt receives"}


class _SingleWorker:
    """The launch capability; it receives no Authority bootstrap or path."""

    def __init__(self, given, control, port, *, credential_provider,
                 engine_run, session=None, clock=None, checkpoint=None,
                 stage=None, judgment_document=None,
                 workload_document_name=None,
                 execution_context=None, job_task=None, activity=None,
                 permission_policy=None,
                 lifetime_policy=None, worker_id=None, sessions=None):
        self.given = given
        # Job 05K: WHO DECIDES THIS WORKER'S SESSION RESUME -- its stage composition, or for a worker with none
        # (a MANUAL operation) the same decision on its own (`worker_operations`).
        self.sessions = stage if sessions is None else sessions
        self.worker_id = worker_id or getattr(stage, "worker_id", None)
        # W285464: THE PREPARATION OWNERSHIPS THIS COMPOSITION HOLDS, per attempt.
        # The capability lives for as long as this manager composition does, which is
        # what lets the act that opened a window continue it across ticks while a
        # second call -- one that cannot present the object -- is refused.
        self._preparations = {}
        # W61599: WHERE AN ACTIVITY REQUEST GOES, or `None` for a composition
        # that admitted no ingestion helper -- which is every composition whose
        # store already had one, and every focused verification that composed
        # none. A worker with no helper simply enqueues nothing; the optional
        # count is then absent, which is what an unobserved attempt has always
        # projected.
        self.activity = activity
        # W156162: THE ONE THING THIS WORKER LEARNS ABOUT A JOB, and it is a
        # CALLABLE rather than a store.
        #
        # A Job may configure the seconds one provider turn and one verification
        # command may take, and the launch delivery is what carries them into a
        # container -- so this composition has to be able to ask. Handing it the
        # Job store would make every launch composition a Job-store reader,
        # which is the separation the factory keeps; the pinned decision of
        # 2026-09-13T01:58:25Z is a narrow injected reader instead. It answers
        # one question over the factory's already-open owner and exposes no
        # write, no migration, no Authority session, no engine and no
        # credentials.
        #
        # `None` is a composition with no Job behind it -- the bootstrap
        # deployment and focused verification -- and those keep the legacy
        # launch shapes they already had.
        self.execution_context = execution_context
        # W363066: THIS WORKER'S WAY OF ASKING WHICH TASK A JOB WAS CREATED
        # WITH. Held exactly as `execution_context` is -- a narrow read-only
        # closure over the Job owner, never a cached answer -- and consulted
        # PER STAGE. The configured `given` is never mutated: `_for_job`
        # returns a fresh document, so one worker serving two Jobs cannot
        # carry one of them into the other.
        self.job_task = job_task
        self.permission_policy = permission_policy
        # W325959: the native sibling of permission_policy. It answers a
        # bounded token lifetime for THIS attempt's Job; None keeps the
        # acquisition default, which is what every pre-existing caller gets.
        self.lifetime_policy = lifetime_policy
        # W103083: THE TWO PLACES A STAGE DIFFERS, AND THERE ARE ONLY TWO.
        # What a worker MOUNTS and how its attempt ENDS are the whole of the
        # difference between an implementation, a review and an integration
        # stage; the offer, the claim, the attempt record, the assignment
        # activation, the input root, the retained manifest, the launch
        # document, the credential delivery, the boundary re-proof and the
        # runtime start are identical for all three. So those two are seams
        # and the rest is called unchanged -- which is the assembly boundary's
        # own rule that three deployment opinions over one security boundary
        # is what a second copy of this module would be.
        #
        # `None` IS THE BOOTSTRAP COMPOSITION, unchanged in every respect: it
        # composes its own roots and boundary and ends through the v11 pass
        # below.
        self.stage = stage
        self.judgment_document = judgment_document
        self._still_shown = {}                 # 06L round 5: matches Docker has not shown stopped, per attempt
        # W385623: AND THE NAME IT IS DELIVERED UNDER, defaulting to the
        # accepted one. Absence is exactly today's behaviour.
        self.workload_document_name = (workload_document_name
                                       or WORKLOAD_DOCUMENT)
        self.control = control
        self.port = port
        # W81857: THE SESSION, FOR THE ONE ACT THE PORT DOES NOT CARRY. It is
        # optional only so focused verification can compose a worker that
        # never reaches an ending; `_passed` refuses without it rather than
        # skipping the handoff, because an attempt whose result is frozen,
        # collected and retained and whose Work never moves is a stage that
        # looks finished and has not been handed to anybody.
        self.session = session
        self.group = configured_workspace_group(control)
        self.credential_home = credentials.CredentialHome(
            given["credential_home"])
        self.credential_provider = credential_provider
        self.engine = EnginePort(engine_run)
        self.clock = clock or _now
        self.checkpoint = checkpoint or (lambda _name: None)
        self.expected_offer = None

    def admit(self, perform, stage, job):
        """Bind the one admissible intent before its bearer can be minted."""
        self._matches(stage, job)
        execution = self._job_execution(stage)
        if execution is not None:
            from baton_v12.job_manager import worker_resources
            given = self._given_for(stage)
            worker_resources.for_execution(execution["execution_limits"], stage["kind"], given.get("resource_bounds", worker_resources.DEFAULT))
        if self.expected_offer is not None:
            _refuse("one single-worker offer delivery is already in progress",
                    category="refused", code="precondition")
        self.expected_offer = {
            "offer_id": stage["offer_id"],
            "runtime_attempt_id": stage["attempt_id"],
            "work_id": stage["work_id"],
            "participant": self.given["participant"]}
        try:
            return perform(stage, job)
        finally:
            self.expected_offer = None

    def delivered(self, issued):
        given = self.given
        manifest = given["input_manifest"]
        expected = self.expected_offer
        if expected is None:
            _refuse("an offer bearer arrived outside its one admission call",
                    category="refused", code="capability")
        for member, value in expected.items():
            if issued.get(member) != value:
                _refuse(f"the issued offer's {member} does not match this "
                        "single-worker deployment",
                        category="refused", code="precondition")
        accept_offer(
            self.control, self.port, offer_id=issued["offer_id"],
            decision="accept", bearer=issued["bearer"], now=self.clock(),
            runtime_attempt_id=issued["runtime_attempt_id"],
            work_ref=dict(manifest["work_ref"], work_id=expected["work_id"]))

    def _matches(self, stage, job):
        given = self._given_for(stage)
        manifest = given["input_manifest"]
        # W103083: THE KIND IS THE CONFIGURED ROLE. It read `implementation`
        # as a literal, which is the same value `_held` proves `launch_role`
        # to be for a bootstrap deployment -- so the bootstrap comparison is
        # unchanged and a composed reviewer is held to `review` by the one
        # member its own preflight already owns.
        # 084L (owner Round 12, 2026-12-22): A CONFIGURED ROLE RESTRICTS NOTHING (`_given_for`: the stage lane's
        # configuration, `lane_given`), through THE ONE ELIGIBILITY
        # (`scheduler.eligible`) with its actual provider (review r4 item 10: a stage naming a provider); the Run-wide
        # part was decided at reservation (`stage_execution.servable_workers`). An operation keeps its kind.
        from baton_v12.job_manager import scheduler, stage_roles
        held = getattr(getattr(self, "job_task", None), "stage_record", None)
        record = held(stage) if held is not None else stage_roles.key_stage(stage.get("kind"))
        if stage_roles.is_producer(record) or stage_roles.is_review(record):
            worker = scheduler.worker_shape({"worker_id": getattr(self, "worker_id", None),
                                             "role": given["launch_role"], "deployment": given})
            why = scheduler.eligible(worker, {"stages": [record], "workers": [], "bound": {}}, record)[1]
        else:
            why = None if stage_roles.assignment_role(stage.get("kind")) == given["launch_role"] else "an operation"
        if why is not None:
            _refuse(f"stage {stage.get('stage_id')!r} names kind "
                    f"{stage.get('kind')!r}; this single worker accepts "
                    f"only {given['launch_role']!r} ({why})", category="refused",
                    code="precondition")
        expected = {"work_id": manifest["work_ref"]["work_id"],
                    "profile_name": given["profile_name"],
                    "profile_digest": given["profile_digest"]}
        if stage.get("attempt_id") and self._rolled_forward(stage["attempt_id"]):
            # D-ag: an ENDED attempt admitted under an earlier release keeps the
            # profile it was admitted with; a rollout since changed this
            # worker's. Concluding it runs no provider, so only the role and
            # Work still have to match. A live attempt keeps the full check.
            expected = {key: expected[key] for key in ("work_id",) if key in expected}
        for member, value in expected.items():
            actual = stage.get(member)
            if actual != value:
                _refuse(f"stage {stage.get('stage_id')!r} names {member} "
                        f"{stage.get(member)!r}; this single worker accepts "
                        f"only {value!r}", category="refused",
                        code="precondition")
        # W202663: THE JOB'S INPUT IDENTITY, NOT THIS WORKER'S RUNTIME ONE.
        #
        # This compared `manifest_digest` -- the digest of the WHOLE manifest,
        # including the worker's own image -- against the ONE `input_digest` a
        # Job carries. Every worker serving a Job was therefore forced onto one
        # manifest, one image and, because a runtime runs its image's own
        # ENTRYPOINT, one PROGRAM. The supported recipes are three programs, so
        # an ordinary implementation/review/integration pool could not be
        # expressed: the refusal read "the Job names another bootstrap input"
        # and the composition it was refusing was correct.
        #
        # `launch.py`'s Job execution context had already ruled on this, and
        # carried `job_input_digest` and `runtime_input_digest` as two members
        # precisely because "requiring them equal would refuse the ordinary
        # case". This comparison had not been told. Owner ruling
        # 2026-09-18T22:01:51Z (W202663) classifies it as a gap in realizing the
        # provider-diverse architecture rather than a property of it.
        #
        # SO THE JOB-SCOPED PROJECTION IS WHAT IS COMPARED, and the check is
        # not weakened by one member: `job_input_identity` re-owns this
        # manifest and digests everything in it EXCEPT the worker-runtime axis,
        # so a worker that moved the Work, the sources, the outputs, the record
        # binding, the human contract or any shared policy is refused exactly
        # as before. What it may now differ in is its own image, toolchain,
        # runtime profile and credential policy -- which is the whole of what
        # the ruling makes separate.
        #
        # THE WORKER'S OWN IMAGE IS STILL BOUND, one rule up: `_held` refuses
        # unless `image_digest` equals this manifest's `worker_image_digest`.
        # That is what keeps "each worker selects its own image" from becoming
        # "any worker may run any image".
        identity = job_input_identity(
            manifest, what="this single worker's configured input")
        from baton_v12.contracts.manifest import names_job_input
        if not names_job_input(manifest, job.get("input_digest")):
            # W202663 REVIEW 206898 [R3]: A LEGACY JOB IS SAID OUT LOUD.
            #
            # This IS a semantic change and not a widening: the projection
            # differs from the whole digest even for one unchanged homogeneous
            # manifest, so every Job submitted before this correction refuses
            # here. Fail-closed is right -- a manager that quietly accepted the
            # old identity would be admitting a Job under a rule nobody chose,
            # and rewriting the retained submission would destroy provenance.
            # But refusing a migratable Job with the same four words as a Job
            # about someone else's input sends its operator looking for the
            # wrong fault, so the two are distinguished and neither is repaired
            # here.
            if job.get("input_digest") == manifest["manifest_digest"]:
                _refuse(f"this Job names the whole runtime manifest digest "
                        f"{manifest['manifest_digest']!r}, which identified a "
                        f"Job's input before its workers could select their "
                        f"own images; a Job now names that manifest's "
                        f"Job-scoped projection {identity!r}. Resubmit the Job "
                        f"against the projection -- the retained submission is "
                        f"evidence and is not rewritten for it",
                        category="refused", code="precondition")
            _refuse("the Job names another bootstrap input",
                    category="refused", code="precondition")
        if job.get("policy_digest") != given["policy_digest"]:
            _refuse("the Job names another bootstrap policy",
                    category="refused", code="precondition")

    def _claim(self, stage):
        found = claimed_offers_for(self.control, stage["attempt_id"])
        if len(found) != 1:
            _refuse(f"attempt {stage['attempt_id']!r} has {len(found)} "
                    "claimed offers; one launch requires exactly one",
                    category="refused", code="precondition")
        row = found[0]
        # W202663: THE OFFER CARRIES THE JOB'S INTENT, SO IT IS COMPARED AS ONE.
        #
        # `delegation.admit` mints this offer from "the Job's immutable input
        # and policy identities" -- its own words -- and this comparison read
        # that member as though it were the worker's runtime manifest digest.
        # It is the third site of the one conflation `_matches` above describes,
        # and it is the site that actually stops a heterogeneous pool: an offer
        # is minted per stage, so every stage's worker was required to hold the
        # single manifest the Job was submitted with.
        #
        # The projection is what is compared, exactly as at admission, and
        # nothing else about the offer moves: the offer id, the Authority, the
        # Work, the participant, the profile and the policy are still matched
        # whole.
        expected = {"offer_id": stage["offer_id"],
                    "authority_uuid": self.given["authority_uuid"],
                    "work_id": stage["work_id"],
                    "participant": self.given["participant"],
                    "profile_digest": self.given["profile_digest"],
                    # W363066: THE MANIFEST THIS STAGE IS ACTUALLY SERVED
                    # UNDER. The offer was issued for the Job's own submitted
                    # input identity, and comparing against the INSTALLED
                    # manifest would refuse a stage whose own task is
                    # delivered -- the stage refusing its own claim.
                    "input_digest": recorded_job_input(
                        self._given_for(stage)["input_manifest"],
                        row.get("input_digest")),
                    "policy_digest": self._given_for(stage)["policy_digest"]}
        if self._rolled_forward(stage["attempt_id"]):
            # D-ag: the offer an ENDED pre-rollout attempt was claimed under
            # names the profile, input and policy of that release. Ending it
            # runs no provider, so the offer's own identity, Authority, Work
            # and participant still have to match; the rolled axes do not.
            expected = {key: expected[key] for key in ("offer_id", "authority_uuid", "work_id", "participant")}
        for member, value in expected.items():
            if row.get(member) != value:
                _refuse(f"the claimed offer's {member} does not match this "
                        "stage", category="refused",
                        code="operation-collision")
        return row

    def _delivering(self, stage):
        """084B1c: is STAGE its Job's delivering producer, by the Job's frozen records (the reader's `delivering`),
        never by its key? A stage naming no Job, or a worker with no store-backed reader, has none."""
        held = getattr(getattr(self, "job_task", None), "delivering", None)
        return held is not None and bool(stage.get("job_id")) and held(stage)

    def _given_for(self, stage):
        """The HELD CONFIGURATION this stage is served under, whole.

        W363066 review 2026-10-26T20-28-59Z. `_for_job` answered the manifest
        and the task and I substituted them at `_claimed` and `_input` only --
        so `_matches` still compared the INSTALLED manifest and refused the
        composed Job as "another bootstrap input", and `_assignment_manifest`
        minted an assignment against the installed digest while `_input`
        published the per-Job one, which `compose_input_root` refuses as "two
        halves of two deliveries" AFTER `task.json` is on disk. Both were
        reproduced by the reviewer's probe against these functions.
        
        THE CORRECTION IS ONE DOCUMENT RATHER THAN TWO MEMBERS. Every
        stage-scoped operation in this class begins `given = self.given`, so
        every one of them now begins `given = self._given_for(stage)` and
        there is nothing left to remember to substitute: the match, the claim,
        the recorded attempt, the assignment, the input root, the launch
        context and the adapter identity all read ONE document.

        THE SHARED CONFIGURATION IS NEVER WRITTEN TO. This returns
        `self.given` itself when the stage has no own task -- the ordinary
        case and every Job that existed before this Work -- and a FRESH copy
        otherwise, so one worker serving two Jobs cannot carry one into the
        other.
        """
        return given_for_job(self.given, getattr(self, "job_task", None),
                             stage)

    def _for_job(self, stage):
        """The input manifest and task bytes THIS stage's Job is served under.

        W363066. `given` is the worker's installed configuration and is shared
        by every Job this worker serves, so the per-Job document is COMPOSED
        per stage from a fresh copy -- and `given` itself is never written to.
        A worker that cached one Job's task on itself would hand it to the
        next Job that asked.

        W370555: THE COMPOSITION MOVED OUT AND THE REASON IS A MEASURED
        DEFECT. `_Observation` reconstructs this same launch to adopt it, and
        it read `self.given` directly -- so a Job-bound delivery was
        re-authored against the INSTALLED manifest digest, `launch.adopt`
        refused the exact-byte comparison, and every Job-bound launch reported
        `unreadable (policy/denied)` on every status pass while serving
        continued normally. The rule now lives in `given_for_job` and both
        callers read it, because two copies of one rule is what produced that.
        """
        given = given_for_job(self.given, getattr(self, "job_task", None),
                              stage)
        return given["input_manifest"], given["task_bytes"]

    def _adapter_manifest(self, given, roots, stage, attempt_id):
        """The input identity an adapter over THIS attempt may describe.

        W363066 review 2026-10-26T20-45Z. Two kinds of caller build adapters
        and they know different things. A stage-scoped caller knows which Job
        it serves and `_given_for` has already composed that Job's document;
        an identification, adoption, cleanup or recovery caller holds an
        attempt and roots and nothing else. Both must describe the input the
        attempt was actually delivered, so both are answered here.

        AND A STAGE IS CHECKED RATHER THAN TRUSTED where an attempt is also
        named. `_given_for` resolves a per-Job task through the stage's
        `job_id`, so a stage document that reached this class without one --
        `refresh_runtime` is given `{"attempt_id": ...}` and nothing else --
        would resolve to the installed input SILENTLY, which is the same
        wrong answer by a different route. The recorded digest is the
        manager's own record of what the attempt was claimed against, so
        where there is one it decides, and a disagreement is a refusal that
        names both sides rather than a preference between them.
        """
        manifest = given["input_manifest"]
        if attempt_id is None:
            # The preflight and bootstrap compositions identify no attempt.
            return manifest
        recorded = attempts.recorded_input_of(self.control, attempt_id)
        if stage is None:
            return self._delivered_manifest(roots, attempt_id, recorded)
        if recorded is not None and recorded != manifest["manifest_digest"] and not self._rolled_forward(attempt_id):
            _refuse(f"attempt {attempt_id!r} was recorded against input "
                    f"{recorded!r} and the stage it is served under names "
                    f"{manifest['manifest_digest']!r}; an adapter will not "
                    f"describe an attempt with inputs it was not claimed "
                    f"against", category="integrity", code="digest")
        if recorded is not None and recorded != manifest["manifest_digest"]:
            # D-ag: an ENDED attempt started under an earlier release. The
            # stage is now composed with another input, but the attempt still
            # has to be described for settlement, cancellation and recovery:
            # describe what it was DELIVERED, proved off its own root, and
            # refuse if that cannot be proved. A live attempt still refuses.
            return self._delivered_manifest(roots, attempt_id, recorded)
        return manifest

    def _rolled_forward(self, attempt_id):
        if getattr(self, "control", None) is None:
            return False
        runtime = attempts.attempt_runtime_of(self.control, attempt_id)
        return runtime is not None and runtime["execution_runtime"] == "destroyed"

    def _delivered_manifest(self, roots, attempt_id, recorded):
        """The input manifest THIS ATTEMPT WAS COMPOSED WITH, with no stage.

        W363066 review 2026-10-26T20-45Z. `_given_for` needs a stage to know
        which Job it is serving, and the adapter callers that identify, adopt,
        clean up or recover an attempt have no stage: they hold an attempt id
        and two root paths. Answering those the INSTALLED manifest described
        an attempt that owns another input with inputs it was never given --
        wrong `outputs` and a wrong `input_manifest_digest` on the one adapter
        a recovery reconciles with.

        THE MANAGER'S OWN RECORD DECIDES WHICH CASE THIS IS, and the two are
        not interchangeable. `record_attempt` fixed `input_digest` from the
        document the stage was served under, so:

          nothing recorded, or the INSTALLED identity recorded, is the
          installed manifest -- no root is read, so an attempt whose root has
          already been removed is still reconcilable and every Job that
          existed before this Work behaves exactly as it did; and
          ANOTHER identity recorded means this attempt owns another input, and
          then the manifest is read back off the disk the runtime mounted and
          held to that record by `attempts.authorize_input_root` -- all four
          parts of the activated assignment, the runtime attempt id, and the
          recorded input digest. A self-consistent root composed for another
          attempt satisfies none of those, which is why this does not simply
          read the pair itself.

        A ROOT THAT CANNOT BE PROVED IS A REFUSAL RATHER THAN A SUBSTITUTION.
        For an attempt recorded against another input there is no second
        source for what it was delivered: a missing, partial or tampered root
        leaves the manager unable to say what the runtime mounted, and
        answering the installed manifest would be a confident wrong answer
        about exactly the attempt this correction exists for. The callers
        above this already contain a refusal -- `_naming` answers `None`,
        `refresh_runtime` reports it, the cleanup paths carry it into the
        ending they write -- so the refusal is bounded and named.

        `recorded` IS THE CALLER'S READ, passed rather than re-read, so the
        one decision above this and the proof below it are made against the
        same value.
        """
        installed = self.given["input_manifest"]
        if recorded is None or recorded == installed["manifest_digest"]:
            return installed
        delivered, _ = attempts.authorize_input_root(
            self.control, attempt_id=attempt_id, inputs=roots["inputs"])
        return delivered

    def _input(self, roots, assignment, boundary, stage=None):
        given = self._given_for(stage)
        manifest, task = given["input_manifest"], given["task_bytes"]
        try:
            held_input, held_assignment = workspaces.read_input_root(
                roots["inputs"])
        except ContractRefusal:
            if _more_than_the_mountpoint(roots["inputs"], boundary):
                # Review 2026-09-03T17:23:00Z [P1]: this raised
                # `refused/path`, which is not one of §9's closed pairs -- so
                # the one branch that finds incomplete material rejected its
                # own raising site with an `AssertionError` instead of the
                # typed refusal it meant.  `integrity/path` is the pair this
                # is: a root whose bytes this manager cannot account for.
                _refuse("the bootstrap input root is partial; restart refuses "
                        "rather than completing material whose provenance it "
                        "cannot prove", code="path")
            # W81115: THE WORKLOAD DOCUMENT FIRST, and the order is the
            # content. `compose_input_root` FREEZES the root when it finishes
            # -- 0555 on the directory -- so nothing can be added afterwards,
            # and the source copy walks a tree this deployment does not want
            # deciding whether the task name is still free. Publishing here
            # means the whole root is composed before the protocol pair
            # completes it, which is also W76207's rule: a death anywhere in
            # between leaves a partial root the next process refuses above
            # rather than repairs.
            self._published_task(roots["inputs"], content=task)
            if self.judgment_document is not None:
                self._published_task(roots["inputs"],
                                     name=self.workload_document_name,
                                     content=self.judgment_document)
            for name, content in self._review_response_files(stage).items():
                self._published_task(roots["inputs"], name=name, content=content)
            managed = self._managed_verification_document(stage)
            if managed is not None:
                self._published_task(roots["inputs"], name="managed-verification.json", content=managed)
            recovery = self._recovery_document(stage)
            if recovery is not None:
                self._published_task(roots["inputs"], name="recovery-review.json", content=recovery)
            correction, attachments = self._composed_correction(stage)
            for name, content in attachments.items():
                self._published_task(roots["inputs"], name=name, content=content)
            if correction is not None:
                self._published_task(roots["inputs"], name=CORRECTION_DOCUMENT, content=correction)
            resume = self._resume_document(stage)
            if resume is not None:
                self._published_task(roots["inputs"], name=RESUME_DOCUMENT, content=resume)
            publication = self._publication_document(stage)
            if publication is not None:
                self._published_task(roots["inputs"],
                                     name=PUBLICATION_DOCUMENT,
                                     content=publication)
            handoff = self._handoff_document(stage)
            if handoff is not None:
                self._published_task(roots["inputs"], name=HANDOFF_DOCUMENT,
                                     content=handoff)
            # W71917: THE MOUNTPOINT, NOT A COPY. What stood here walked the
            # nominated tree a second time and wrote every file into the input
            # root -- the ordinary copied bootstrap this Work retires. The
            # boundary was already composed before this method was reached, so
            # the empty directory the engine binds over exists; nothing is read
            # from the nominated source and nothing is written into the root
            # except the two protocol documents and the task.
            #
            # THE DESTINATION IS STILL PINNED, by the same rule the preflight
            # pins it with: the certified workload reads exactly one relative
            # path, and a manifest naming another would compose a root the
            # worker cannot use.
            if manifest["sources"][0]["destination"] \
                    != os.path.basename(boundary.mountpoint):
                _refuse("the bootstrap input manifest stages its source "
                        "somewhere other than the mountpoint this deployment "
                        "established")
            workspaces.compose_input_root(
                roots["inputs"], manifest, assignment,
                assignment=dict(assignment["assignment_ref"]),
                runtime_attempt_id=assignment["runtime_attempt_id"])
            return manifest
        if held_input != manifest or held_assignment != assignment:
            _refuse("the existing bootstrap input root is another delivery",
                    category="refused", code="precondition")
        # W81115: AND THE WORKLOAD DOCUMENT IS PROVED TOO, on every restart.
        #
        # `read_input_root` deliberately reads exactly the two PROTOCOL
        # documents -- that is the generic component's whole contract -- so a
        # matching manifest pair says nothing at all about the workload
        # material beside it. Inferring the task from `input.json` would be
        # this deployment concluding something the reader it called never
        # looked at.
        self._proved_task(roots["inputs"], content=task)
        if self.judgment_document is not None:
            self._proved_task(roots["inputs"],
                              name=self.workload_document_name,
                              content=self.judgment_document)
        for name, content in self._review_response_files(stage).items():
            self._proved_task(roots["inputs"], name=name, content=content)
        managed = self._managed_verification_document(stage)
        if managed is not None:
            self._proved_task(roots["inputs"], name="managed-verification.json", content=managed)
        recovery = self._recovery_document(stage)
        if recovery is not None:
            self._proved_task(roots["inputs"], name="recovery-review.json", content=recovery)
        # Job 05H: the attachments are proved BEFORE the findings are
        # replayed, so the journal decides what this root must hold.
        self._proved_correction_attachments(roots["inputs"], stage)
        correction = self._correction_document(stage)
        if correction is not None:
            self._proved_task(roots["inputs"], name=CORRECTION_DOCUMENT, content=correction)
        # Job 05K: a restart proves the decision this root was composed with;
        # a root composed before 05K has none and its attempt stays fresh.
        resume = self._resume_document(stage, compose=False)
        if resume is not None:
            self._proved_task(roots["inputs"], name=RESUME_DOCUMENT, content=resume)
        publication = self._publication_document(stage)
        if publication is not None:
            self._proved_task(roots["inputs"], name=PUBLICATION_DOCUMENT,
                              content=publication)
        handoff = self._handoff_document(stage)
        if handoff is not None:
            self._proved_task(roots["inputs"], name=HANDOFF_DOCUMENT,
                              content=handoff)
        return held_input

    def _review_response_files(self, stage):
        compose = getattr(self.stage, "review_response_files_for", None)
        return compose(stage) if compose is not None else {}

    def _managed_verification_document(self, stage):
        compose = getattr(self.stage, "managed_verification_document_for", None)
        return compose(stage) if compose is not None else None

    def _recovery_document(self, stage):
        compose = getattr(self.stage, "recovery_document_for", None)
        return compose(stage) if compose is not None else None

    def _correction_document(self, stage):
        """Job 053: a fresh correction attempt's review findings, or `None`.

        Asked only of a worker that serves no provider context; a restore is
        told the same findings through its bound feedback file instead."""
        if self.given.get("provider_context") is not None or stage is None:
            return None
        compose = getattr(self.stage, "correction_document_for", None)
        return compose(stage) if compose is not None else None

    def _resume_document(self, stage, *, compose=True):
        """Job 05K: the best-effort resume decision beside the task, or `None`.

        Asked of every provider-policy worker that serves no legacy provider
        context: every stage resumes its own session (owner ruling 2026-12-24). The first composition has the stage
        owner journal the decision under the attempt; every later read
        (restart proof, preparation record) replays only the recorded
        decision, so an input root frozen before 05K -- which has none -- is
        replayed as the fresh attempt it was, never re-decided or refused."""
        if stage is None or self.given.get("provider_context") is not None \
                or self._given_for(stage).get("provider_contract") is None:
            return None
        from baton_v12.worker_manager import session_continuity
        if compose:
            composer = getattr(self.sessions, "resume_document_for", None)
            if composer is None:
                return None
            # The decision is journalled (once) here and read back below, so
            # the first composition and every replay deliver the same bytes.
            if composer(stage, self._provider_delivery(stage), home_root=self.given["provider_home_root"],
                        excluded=self._home_exclusions()) is None:
                return None
        held = session_continuity.decision_of(self.control, stage["attempt_id"])
        return None if held is None else session_continuity.document_bytes(held)

    def _composed_correction(self, stage):
        """Job 05H: `(findings document or None, attachment files)` for a
        first composition.

        THE ATTACHMENTS ARE JOURNALLED FIRST. From 05H on an attempt's
        attachments are journalled before its findings
        (`correction-feedback.delivered`) and before a restore's binding, so
        findings or a binding with no attachments journal is a positive
        journal fact that the correction was composed before 05H -- the one
        case `_proved_correction_attachments` lets go unproved. And a
        findings document is never published without its index."""
        attachments = self._correction_attachment_files(stage)
        correction = self._correction_document(stage)
        if correction is not None \
                and CORRECTION_ATTACHMENTS_DOCUMENT not in attachments:
            _refuse("a correction's findings are never delivered without its "
                    "review attachments index; " + self._correction_exit(stage),
                    category="refused", code="precondition")
        return correction, attachments

    def _proved_correction_attachments(self, inputs, stage):
        """Job 05H: re-prove an existing root's review attachments.

        Whenever an attachments delivery is journalled for this attempt --
        or none is and nothing in the journal says the correction predates
        05H -- the index and every attachment must be on disk as delivered;
        a missing one refuses before launch and names the exit. Skipped only
        when the stage owner answers `None`: the journal proves the root was
        composed before 05H."""
        if stage is None:
            return
        prove = getattr(self.stage, "proved_correction_attachment_files_for",
                        None)
        expected = prove(stage) if prove is not None \
            else self._correction_attachment_files(stage)
        if expected is None:
            return
        for name in sorted(expected):
            if not os.path.lexists(os.path.join(inputs, name)):
                _refuse(f"the existing bootstrap input root lacks the "
                        f"delivered review attachment {name!r}; a correction "
                        f"never runs on part of its review; "
                        + self._correction_exit(stage), code="path")
        for name, content in expected.items():
            self._proved_task(inputs, name=name, content=content)

    def _correction_exit(self, stage):
        """Job 05H: the stage owner's filled-in exit, or the generic one."""
        from baton_v12.worker_manager import provider_context
        shape = getattr(self.stage, "correction_exit_for", None)
        return shape(stage) if shape is not None else provider_context.CORRECTION_EXIT

    def _correction_attachment_files(self, stage):
        """Job 05H: the governing review's attachments and their index, for
        a correction attempt whether or not it serves a provider context."""
        if stage is None:
            return {}
        compose = getattr(self.stage, "correction_attachment_files_for", None)
        return compose(stage) if compose is not None else {}

    def _publication_document(self, stage):
        """W385695: the pinned request a deterministic publication worker
        reads, or `None`.

        COMPOSED BY THE STAGE OWNER AND NEVER HERE, for `_handoff_document`'s
        reason: what an adoption is bounded by and which staged bytes it
        adopts are facts of the Job store's own committed records. The stage
        owner answers bytes; this publishes them at one fixed name beside the
        task, read-only, and re-proves them on every restart.

        `None` IS THE ANSWER FOR EVERY STAGE OWNER THAT HAS NO SUCH HOOK,
        which is every owner but the publication one: nothing is published
        and the input root is byte for byte what it always was.
        """
        compose = getattr(self.stage, "publication_document_for", None)
        return compose(stage) if compose is not None else None

    def _handoff_document(self, stage):
        """W385331: the native handoff context THIS attempt is delivered, or
        `None`.

        COMPOSED BY THE STAGE OWNER AND NEVER HERE. Which question a reviewer
        is answering, which answer a resumed implementer continues on, and
        which configured reviewer a request may be addressed to are facts of
        the Job store and the Authority -- owners this worker does not hold.
        The stage composition reads them through their public readers and
        answers bytes; this publishes them exactly as it publishes the task,
        at one fixed name beside it, read-only, re-proved on every restart.

        `None` IS THE ORDINARY ANSWER for every Job that existed before this
        slice and for every attempt with nothing to deliver: no document is
        published, nothing is recorded under the name, and the input root is
        byte for byte what it always was.
        """
        owner = getattr(self, "stage", None)
        if stage is not None and owner is None and manual_phase(self.job_task, stage) is not None:
            # 09Y (owner rule 2026-12-24, no special roles for stages): A MANUAL REPORT has no stage owner; its context
            # is composed by the stage's composer and journalled by the stage's delivery journal
            # (`native_handoffs.journalled_context`), so attribution reads it as a stage's.
            from baton_v12.job_manager import native_handoffs
            compose = getattr(self.job_task, "assignment_context", None)
            if compose is None:
                return None
            given = self._given_for(stage)
            return native_handoffs.journalled_context(self.control, stage.get("attempt_id"), lambda: compose(
                stage, role=given.get("launch_role"), control=self.control, given=given,
                outputs=self._for_job(stage)[0]["outputs"]))
        if stage is None or owner is None:
            return None
        compose = getattr(owner, "handoff_document_for", None)
        if compose is None:
            return None
        # 084B3: AND THE RUN'S OUTPUT DECLARATION, the outputs of the very manifest this stage is served
        # (`_for_job`), which the stage member narrows to what its kind writes.
        return compose(stage, outputs=self._for_job(stage)[0]["outputs"])

    def _published_task(self, inputs, *, name=TASK_DOCUMENT, content=None):
        """Install the held task bytes as the read-only workload document.

        NEVER FROM THE CONFIGURED PATH. The bytes were read once, at
        construction, and are what this publishes; reopening the path here
        would let material change between the proof and the delivery, which is
        the whole reason `_task_bytes` holds them.

        REFUSED RATHER THAN REPLACED when the name is taken, AND THE
        EXCLUSIVE CREATION IS BOTH DECISIONS AT ONCE. An input root carrying a
        task this composition did not write is material whose provenance it
        cannot prove, and W76207's rule for exactly that is to refuse and
        record one preparation ending rather than repair in place.

        THERE IS NO SECOND PATHNAME, and two reviews are why. The first cut
        checked the final name and finished with `os.replace`, which CLOBBERS,
        so a creator that won the interval between the check and the rename had
        its document silently replaced (review 2026-09-04T00:56:36Z [P1]). The
        second made that transition a no-clobber `os.link` -- and left the
        STAGING NAME as a mutable pathname between the proof and the
        publication, so a creator that unlinked it and put a symlink there had
        that symlink hard-linked at the final name, published, and reported as
        success (review 2026-09-04T01:06:30Z [P1]).

        Both defects are one defect: a name proved at one moment and used at
        another. Defending the interval a third time would be the same bet
        again, so the interval is GONE. The document is created directly at its
        final name with `O_CREAT | O_EXCL | O_NOFOLLOW`, which IS the
        no-clobber decision -- an existing file, directory or symlink at that
        name fails `EEXIST` and nothing is written -- and every act after it is
        on THE DESCRIPTOR THAT CREATION RETURNED. The bytes, the readback and
        the mode all reach the same inode, and there is no other pathname for
        anything to substitute.

        UNREADABLE UNTIL PROVED. Mode 0 at creation, and `fchmod` on that same
        descriptor only after the bytes have been read back and compared -- so
        the document becomes readable exactly when it becomes both complete and
        proved. What an interrupted composition leaves is an unreadable file
        inside a root with no protocol pair, which the partial-root rule
        refuses above and `_proved_task` would refuse for its mode.

        NOT `workspaces._write_read_only`, which is the same shape one
        component over. That one is the private owner of the two protocol
        documents, and publishing this through it would mean making a generic
        Worker Manager operation public to carry workload material -- the
        vocabulary boundary this Work is explicitly held to. It also stages,
        for a reason that is real where it lives: those documents are composed
        into a root a container may already be mounting. This one is written
        before the root is frozen and before any runtime exists, so nothing can
        observe the incomplete name, and removing the second pathname is worth
        more here than atomic appearance is.
        """
        held = self.given["task_bytes"] if content is None else content
        place = os.path.join(inputs, name)
        try:
            handle = os.open(place, os.O_RDWR | os.O_CREAT | os.O_EXCL
                             | os.O_NOFOLLOW | os.O_CLOEXEC, 0o000)
        except FileExistsError:
            _refuse(f"the bootstrap input root already carries "
                    f"{TASK_DOCUMENT!r}; a workload document this composition "
                    f"did not write is material whose provenance it cannot "
                    f"prove", code="path")
        except OSError as failure:
            _refuse(f"the bootstrap task document could not be created "
                    f"({type(failure).__name__})", code="path")
        try:
            written = 0
            while written < len(held):
                moved = os.write(handle, held[written:])
                if moved <= 0:
                    _refuse("the bootstrap task document could not be written "
                            "whole", code="limit")
                written += moved
            os.fsync(handle)
            os.lseek(handle, 0, os.SEEK_SET)
            if os.read(handle, len(held) + 1) != held:
                _refuse("the published bootstrap task document is not the "
                        "content this deployment holds", code="digest")
            os.fchmod(handle, 0o444)
        except BaseException:
            # THE NAME THIS OPERATION EXCLUSIVELY CREATED IS ITS OWN TO REMOVE,
            # and it is removed by name rather than proved first because the
            # exclusive creation is what established that the name was free:
            # nothing else has published under it in between without this
            # having already failed.
            os.close(handle)
            os.unlink(place)
            raise
        os.close(handle)
        return place

    def _proved_task(self, inputs, *, name=TASK_DOCUMENT, content=None):
        """The installed workload document, re-proved against the held bytes.

        The same three questions the configuration asked, asked again of what
        is actually on disk: a no-follow ordinary file, the exact bytes this
        deployment holds, and the read-only mode that says on disk what the
        delivery says in prose. A root whose protocol pair matches while its
        task has moved is a root the worker would read something else out of.
        """
        held = self.given["task_bytes"] if content is None else content
        place = os.path.join(inputs, name)
        try:
            handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                             | os.O_NONBLOCK)
        except OSError as failure:
            _refuse(f"the existing bootstrap input root carries no readable "
                    f"{TASK_DOCUMENT!r} ({type(failure).__name__})",
                    code="path")
        try:
            found = os.fstat(handle)
            if not stat.S_ISREG(found.st_mode):
                _refuse(f"the existing {TASK_DOCUMENT!r} is one ordinary file",
                        code="path")
            if stat.S_IMODE(found.st_mode) != 0o444:
                _refuse(f"the existing {TASK_DOCUMENT!r} is not the read-only "
                        f"document this deployment published", code="path")
            raw = os.read(handle, len(held) + 1)
        finally:
            os.close(handle)
        if raw != held:
            _refuse("the existing bootstrap input root carries another task "
                    "document", category="refused", code="precondition")
        return place

    def _attempt_scratch(self, attempt_id):
        """The attempt's own disk-backed scratch directory, allocated here.

        W202663, owner 2026-09-21T05:53:07Z ("I approve spare mount"). One
        directory per attempt in the assignment's own home on the workspace
        storage disk -- real storage, outside every checkout, seen by exactly
        this attempt at `oci.SCRATCH_TARGET`. The deployment-setup tests a
        verifier runs refuse a fixture root that is inside the checkout or on
        a memory filesystem, and Job2 measured that without this delivery the
        container holds no compliant place at all.

        ADOPTED, NEVER CREATED HERE. `workspaces.HOME_ENTRIES` provisions the
        entry with the home, because `compose_input_root` closes the home the
        moment composition ends and nothing can be created in it afterwards
        -- exactly the measured refusal a post-hoc mkdir met. A link or a
        non-directory standing at the name refuses. Nothing here deletes:
        retention follows the assignment home's own disposition.
        """
        place = os.path.join(self.given["workspace_storage"], attempt_id,
                             "scratch")
        try:
            held = os.lstat(place)
        except OSError as failure:
            _refuse(f"the attempt scratch at {place} cannot be adopted "
                    f"({type(failure).__name__}); the home provisions it and "
                    f"a home without it is not this manager's",
                    code="path")
        if stat.S_ISLNK(held.st_mode) or not stat.S_ISDIR(held.st_mode):
            _refuse(f"the attempt scratch at {place} is not an ordinary "
                    f"directory; links and special files are refused",
                    code="path")
        return place

    def _temp_owner(self):
        """05J: this composition's Job-store temp-space capability, or None."""
        factory = getattr(getattr(self, "execution_context", None), "temp_space", None)
        if factory is None:
            return None
        return factory(self.given["workspace_storage"])

    def temp_space_policy(self):
        """05J: the policy the scheduler reserves this worker's temp space
        under, or None for a composition handed no Job-store owner."""
        owner = self._temp_owner()
        return owner.policy if owner is not None else None

    def _temp_space(self, attempt_id, scratch):
        """05J: deliver this attempt's RESERVED temp space, for every role.

        The reservation is the Job store's: the scheduler wrote it with the
        allocation, and an attempt it did not admit (a judgment, an analysis,
        or one admitted before this build) is reserved here, as its own act,
        before any runtime exists -- after reclaiming what confirmed-ended
        attempts left. A shortage refuses naming the attempts that hold the
        space and the remedy. A composition handed no Job-store owner
        refuses, and so does an attempt whose reservation has already ended:
        there is no unreserved fallback.
        """
        from baton_v12.worker_manager import temp_space
        owner = self._temp_owner()
        if owner is None:
            _refuse(f"attempt {attempt_id} has no Job-store temp-space owner, so "
                    f"its disk TMPDIR cannot be reserved and it does not start. "
                    f"No supported command fixes this: the deployment composes "
                    f"its workers with `single_worker.job_execution_reader` over "
                    f"its Job store", category="refused", code="precondition")
        held = owner.reservation(attempt_id)
        if held is None:
            self._temp_space_swept()
            held = owner.reserve(attempt_id)
        elif not owner.live(attempt_id):
            _refuse(f"attempt {attempt_id}'s temp-space reservation has ended (its "
                    f"scheduler allocation was released, or its release is "
                    f"recorded), so its disk TMPDIR is not delivered again and it "
                    f"does not start. No supported command restarts an ended "
                    f"attempt: start a new Run", category="refused", code="precondition")
        return temp_space.deliver(self.given["workspace_storage"], scratch,
                                  attempt_id, held["bytes"], held["command"])

    def _verifier_refused(self, stage, refusal):
        """05S (review r5 finding 7): a missing or invalid verifier directory's
        refusal, COMPLETED with its exact exit before anything records it: the
        two installed commands that cancel this attempt's Run and re-run its
        Job, in the sentence and apart from it (`temp_space_fixes`), or why
        none can be printed. Any other refusal is answered as it is.

        Round 4 (T1), A PRINTED COMMAND IS ONE `job replace-run` WOULD ACCEPT,
        BY ITS OWN CHECKS: the pair is put in the sentence only when
        `run_replacement.acceptance` -- what that command itself refuses on --
        refuses nothing now. When it refuses, the sentence says that no
        supported command applies now and why, in that function's words; when
        it cannot be read, that no command is printed and why. NEITHER ANSWER
        IS RECORDED AS ONE: the journal takes the pair either way
        (`temp_space_ledger.verifier_refused`), every status read asks again
        (`projection.temp_space_exits_now`), and the sentence says so.

        Round 6 (owner 2026-12-17): ALL OF THAT IS A STAGE ATTEMPT'S. A
        failure analysis or a derived-result judgment is given up instead."""
        if getattr(refusal, "temp_space_new_run", False) is not True:
            return refusal
        if self.given.get("launch_role") == "integration":
            # rc.11 batch (owner option C, 2026-12-17): AN INTEGRATION ATTEMPT OR
            # ITS PREPARATION CHILD is ended by the owner, so it states 05R's
            # remedy (no supported command repairs the delivery), not a new Run.
            from baton_v12.worker_manager import temp_space
            return temp_space._for_integration(refusal)
        if self.judgment_document is not None:
            # Round 6 (owner 2026-12-17): AN ATTEMPT THAT IS NO PHASE OF A RUN
            # (a failure analysis, a derived-result judgment) IS GIVEN UP ON
            # ANY FAILURE, this one included. No command is composed for it,
            # none is promised and nothing is journalled: the plain cause is
            # its recorded failure, and the Run it is about is shown FAILED
            # with that cause and the exits every FAILED Run has.
            plain = ContractRefusal(refusal.category, refusal.code, getattr(refusal, "temp_space_cause", None) or refusal.message)
            plain.temp_space_fix, plain.temp_space_new_run = None, False
            return plain
        from baton_v12.worker_manager import temp_space
        owner = self._temp_owner()
        run = stage.get("job_id")
        leave = {} if owner is None else owner.new_run(run, stage["attempt_id"], self.session, stage.get("work_id"))
        fixes = tuple(leave[name] for name in ("cancel", "replace") if leave.get(name))
        # Round 5: a read that failed is said whether or not the pair could
        # still be composed; without the pair, status has nothing to evaluate
        # later, and the sentence says THAT instead of promising it.
        withheld = (f"{temp_space.VERIFIER_UNREAD} ({leave['unread']})" if leave.get("unread") else None if not fixes else
                    f"{temp_space.VERIFIER_NO_COMMAND}: {'; and '.join(leave['refusals'])}" if leave.get("refusals") else None)
        said = (f": run `{fixes[0]}` and, once the Run has ended, `{fixes[1]}`" if fixes else
                f" ({leave.get('note') or 'no command is printed: this composition has no Job store to name the Run from'})")
        if withheld is None:
            completed = ContractRefusal(refusal.category, refusal.code, refusal.message + said)
        else:
            again = temp_space.VERIFIER_AGAIN + (f": `{leave['status']}`" if leave.get("status") else "") if fixes else temp_space.VERIFIER_UNCOMPOSED
            said = said if fixes else f" (no command is printed: {temp_space.VERIFIER_UNCOMPOSED})"
            completed = ContractRefusal(refusal.category, refusal.code, f"{getattr(refusal, 'temp_space_cause', None) or refusal.message}. {withheld}. {again}")
        if owner is not None:
            # Structured, for status; best effort, as the sentence says it too.
            # Bound to this exact refusal, which is what the caller records as
            # the attempt's failure (`temp_space_ledger.verifier_refused`).
            # THE PAIR, whether or not it is in the sentence: a reader asks.
            owner.verifier_refused(stage["attempt_id"], completed.message, [
                dict(label="cancel", command=leave.get("cancel"), text="cancel this Run" + ("" if fixes else said)),
                dict(label="re-run", command=leave.get("replace"), text="then, once the Run has ended, re-run its Job")])
        completed.temp_space_fix, completed.temp_space_fixes = None, (fixes if withheld is None else ())
        if withheld is not None:
            completed.temp_space_new_run = False
        return completed

    def _temp_runtime(self, attempt_id):
        """05J: what the control store records of this attempt's runtime, as
        (execution_runtime or None when it has no record, whether it is
        POSITIVELY ENDED BEFORE ANY START: a recorded start or preparation
        failure, or a never-started attempt whose pre-launch settlement is
        complete). The one fact every temp-space ending is guarded by; age
        and a missing runtime id are never one."""
        state = attempt_runtime_of(self.control, attempt_id)
        if state is None:
            return None, False
        ended = (attempt_start_failure_of(self.control, attempt_id) is not None
                 or attempt_preparation_failure_of(self.control, attempt_id) is not None
                 or (state["execution_runtime"] == "not-started" and state["runtime_id"] is None
                     and state.get("cleanup") == "complete"))
        return state["execution_runtime"], ended

    # 05J: the runtime states in which no writer of this attempt can exist --
    # none was ever requested, or the engine's exact container was observed
    # stopped or gone. `start-requested`, `running` and `uncertain` are not.
    _TEMP_NO_WRITER = (None, "not-started", "quiescent", "destroyed")

    # 05J round 7b: the cleanup-axis values that are terminal (`attempts.TRANSITIONS`).
    _TEMP_SETTLED = ("complete", "retained", "failed")

    def _temp_space_ceased(self, attempt_id):
        """05J round 7: WHAT PROVES THIS ATTEMPT'S WRITER HAS POSITIVELY
        CEASED, as a sentence, or None while a writer may exist.

        Two proofs, and EITHER is enough to measure: the control store
        records the runtime quiescent or destroyed, or the ENGINE ITSELF
        answered a stop of this exact runtime with `quiescent` and the Job
        store holds that answer (`temp_space_ledger.stop_answered`). The
        second does not pass through runtime reconciliation, so a
        reconciliation that is refused or unreachable cannot keep the
        manager from its final measurement. A never-started attempt is not
        "ceased": it never had a writer and owes no measurement."""
        recorded, _failed = self._temp_runtime(attempt_id)
        if recorded in self._TEMP_STOPPED:
            return f"the control store records its runtime {recorded}"
        owner = self._temp_owner()
        confirmed = owner.stop(attempt_id)["confirmed"] if owner is not None and recorded is not None else None
        if confirmed is None:
            return None
        state = attempt_runtime_of(self.control, attempt_id)
        if state is not None and state["runtime_id"] == confirmed:
            return f"the engine observed runtime {confirmed} quiescent after its stop"
        return None

    def _temp_space_reclaimed(self, attempt_id):
        """05J: reclaim this attempt's temp space once it has no writer.

        IDEMPOTENT AND STATE-GUARDED, so every ending and every recovery path
        may call it. Nothing is removed unless the control store records the
        attempt's runtime as never requested, quiescent or destroyed (`None`
        is answered then: a writer may still exist). It judges nothing: the
        manager's measurement is the serving poll's and each gate's.

        Round 7, NO REMOVAL BEFORE THE DURABLE LAST WORD. For a runtime that
        ran and stopped, nothing is removed and nothing is released until
        the Job store holds its final measurement or its final unmeasurable
        strike (`concluded`), and no decision is still waiting for the store
        (`unrecorded`): the bytes are the evidence, and they stay until the
        manager has durably said what they were. This is read from the
        store, so it holds for a restarted manager and for a replayed
        ending exactly as for the first pass.

        THE SCRATCH IS EMPTIED AT SETTLEMENT (owner 2026-12-16, round 7b),
        IN THIS ORDER: the final measurement is durable (above); the
        attempt has settled, which is when its reservation is over (an
        attempt with a scheduler allocation once that allocation is
        released; one without once its runtime is confirmed stopped or gone
        AND its cleanup axis is terminal, or it ended before any start; 06L:
        a stopped JUDGMENT OR FAILURE ANALYSIS, identified by its own attempt
        (`temp_space_ledger.released_at_stop`), whatever its cleanup axis
        says); the WHOLE scratch is emptied (`temp_space.settle`:
        iterative, one held descriptor, no link followed, no mount
        crossed), whatever its content is called; and only then the release
        is journalled, saying what was actually removed and what the
        manager measured still there, and why.

        Round 8, rule X: THAT IS THE ONLY REMOVAL. Before settlement NOTHING
        is removed, by any name: a stopped attempt whose allocation is still
        held, or whose ending is still running, keeps every byte (the
        earlier removal of the manager's named temp roots is gone -- it
        went around the mount guard). Rule W: nothing is removed either
        while the store lacks the attempt's POSITIVE verdict -- `within`,
        or `over`/unmeasurable WITH its failure row (`owner.judged`) -- or
        while a decision or an engine answer still waits to be recorded.

        HONEST ACCOUNTING. `reclaimed` is True only for a scratch emptied
        without an obstacle, READ BACK EMPTY and measured at zero, and the
        reservation's hold ends only when that row is committed
        (`temp_space_ledger.live`). An emptying that failed leaves a
        remainder the ledger keeps open and counted, status lists with its
        path and reason, and the sweep empties again on later ticks and
        after a restart (`_temp_space_remainder`); an emptying that was
        interrupted, or whose release the store could not take, wrote no
        release, so the reservation stays whole and the next sweep runs it
        again. Answers whether the reservation is closed (None: nothing was
        done).
        """
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        owner = self._temp_owner()
        if owner is None:
            # No Job-store owner: `_temp_space` refused, so this composition
            # delivered no temp space and has none to reclaim.
            return None
        state, failed = self._temp_runtime(attempt_id)
        if state not in self._TEMP_NO_WRITER:
            return None
        owner.failure(attempt_id)       # a decision kept for the store is retried first,
        owner.stop(attempt_id)          # and so is an engine answer
        if owner.unrecorded(attempt_id):
            # A judged failure or an engine answer is not in the Job store
            # yet (a full disk): the evidence stays on disk.
            return None
        held = owner.reservation(attempt_id)
        if held is None:
            return None                 # nothing was delivered, so there is nothing to remove
        if owner.released(attempt_id) is not None:
            return owner.closed(attempt_id)     # what it left is the sweep's (`_temp_space_remainder`)
        if state in self._TEMP_STOPPED and not owner.judged(attempt_id):
            return None
        allocation = owner.allocation_state(attempt_id)
        # rc.11 batch C (merge review r1): decided by the OWNING attempt, whichever worker or port
        # sweeps. A stopped judgment or failure analysis is released at its stop (06L); every other
        # attempt with no allocation waits for its cleanup axis to be terminal (05J round 7b, 05R).
        if allocation is not None:
            over = allocation == "released"
        elif failed and _temp_never_launched(self.control, attempt_id, state):
            over = True                 # merge review r2: a recorded failure skips this only on PROVEN non-launch
        elif state not in ("quiescent", "destroyed"):
            over = False
        elif temp_space_ledger.released_at_stop(attempt_id):
            over = True
        else:
            recorded = attempt_runtime_of(self.control, attempt_id)
            over = recorded is not None and recorded.get("cleanup") in self._TEMP_SETTLED
        if not over:
            return None                 # not settled: nothing is removed before settlement
        final = owner.final(attempt_id)
        # Rule W: INTENT, then the effect, then its durable outcome (the
        # release). A store that cannot take the intent removes nothing.
        if owner.emptying_intended(attempt_id, temp_space.scratch_of(self.given["workspace_storage"],
                                                                     attempt_id)) is None:
            return None
        settled = temp_space.settle(self.given["workspace_storage"], attempt_id,
                                    None if final is None else final["total"])
        owner.read(attempt_id)          # pacing: the next emptying of a remainder is a later tick's
        owner.release(attempt_id, settled["whole"], settled["removed"], settled["retained"], settled["why"],
                      settled["scratch"])
        return settled["whole"]

    def _temp_space_remainder(self, owner, standing):
        """05J round 7b: EMPTY A SETTLED ATTEMPT'S SCRATCH AGAIN. Its release
        is journalled and left a remainder (`standing`: the bytes, None when
        unmeasured, the reason and the path) because an earlier emptying
        failed. The remainder is the Job store's, so this runs on later
        ticks and for a restarted manager alike; it is paced like every
        other walk (`TEMP_SPACE_MEASURE_SECONDS`). Nothing is touched while
        this control store records a possible writer.

        Round 8, THE ORDER IS REMOVE, VERIFY, COMMIT, CLOSE. A pass that
        changed anything -- bytes removed, or a different obstacle, so
        status always shows the CURRENT reason and the path -- is journalled
        first, and a pass the store could not take closes nothing: the hold
        stays and the next tick tries again, computing what was removed
        from the remainder the journal still states. The remainder closes
        only when the scratch was emptied without an obstacle and read back
        empty (`settled["whole"]`, never "zero bytes" alone) AND that pass
        is committed. Until then the bytes stay on the disk, counted, and
        are never reported as reclaimed."""
        import sqlite3
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        attempt_id, retained = standing["attempt_id"], standing["retained"]
        state, _failed = self._temp_runtime(attempt_id)
        if state not in self._TEMP_NO_WRITER or not owner.due(attempt_id):
            return None
        owner.read(attempt_id)
        try:
            settled = temp_space.settle(self.given["workspace_storage"], attempt_id, retained)
        except (ContractRefusal, OSError, sqlite3.Error):
            return None
        why = None if settled["why"] is None else settled["why"][:temp_space_ledger.MAX_WHY]
        if settled["removed"] or settled["retained"] != retained or why != standing["why"] \
                or settled["scratch"] != standing["scratch"]:
            if owner.emptied(attempt_id, settled["removed"], settled["retained"], why, settled["scratch"]) is None:
                return None             # not on record: nothing closes on an unrecorded removal
        if settled["whole"]:
            owner.remainder_ended(attempt_id, "the manager emptied its scratch and read it back empty")
        return settled

    def _temp_space_settled(self, attempt_id):
        """05J: `_temp_space_reclaimed` for an ending's `finally`: it never
        replaces the ending's own answer or refusal. What it could not do now
        the sweep does on the next reservation.

        Round 7: it first takes the FINAL MEASUREMENT of a stopped attempt
        that has none yet (`_temp_space_final`, paced: not within
        `TEMP_SPACE_MEASURE_SECONDS` of the attempt's last read). An attempt
        left without its durable last word keeps every byte."""
        import sqlite3
        try:
            self._temp_space_final(attempt_id, paced=True)
            return self._temp_space_reclaimed(attempt_id)
        except (ContractRefusal, OSError, sqlite3.Error):
            return None

    def _temp_space_swept(self):
        """05J: reclaim every reservation whose attempt has ended, WHICHEVER
        PATH ENDED IT. Run before each reservation (the scheduler's and this
        composition's own), so no ending path has to be remembered for the
        space to come back, and a stage waiting for space is never waiting on
        an ending nobody will repeat.

        The Job store names every reservation not yet reclaimed. One whose
        allocation is still live is its own ending's. One whose allocation is
        released, or that never had one, is reclaimed here once THIS control
        store records no possible writer; an attempt with no allocation and
        no confirmed stop is reclaimed only when its start is recorded failed
        (a not-started one may be about to start). A stopped attempt with no
        final measurement yet is measured here first (one read per sweep),
        and keeps its bytes until that is journalled. 06L (owner): a stopped
        JUDGMENT OR FAILURE ANALYSIS with no allocation is emptied and
        released once that measurement is durable, whatever its cleanup axis
        says; every other stopped attempt with no allocation (a direct
        integrator, a managed preparation child) keeps its bytes until its
        cleanup axis is terminal (05J round 7b, 05R). The owning attempt
        decides (`temp_space_ledger.released_at_stop`), never which worker or
        port runs this sweep.

        Round 7b: A REMAINDER IS EMPTIED AGAIN, AND CLOSED ONLY WHEN IT IS
        MEASURED GONE. Bytes a failed emptying left in a settled attempt's
        scratch stay on the ledger; each sweep (paced) empties that scratch
        again (`_temp_space_remainder`), after a restart too.
        Answers the attempt ids reclaimed."""
        owner = self._temp_owner()
        if owner is None:
            return []
        done = []
        for attempt_id, _held, allocation in owner.unreleased():
            if allocation in ("reserved", "recovery-required"):
                continue
            state, failed = self._temp_runtime(attempt_id)
            if state not in self._TEMP_NO_WRITER:
                continue
            if allocation is None and not (state in ("quiescent", "destroyed")
                                           or (failed and state == "not-started")):
                continue
            if self._temp_space_settled(attempt_id) is not None and owner.released(attempt_id) is not None:
                done.append(attempt_id)
        for standing in owner.remaining():
            self._temp_space_remainder(owner, standing)
        return done

    # The pacing identity of the whole per-tick sweep (no attempt has it).
    _TEMP_SWEEP = "sweep"

    def _temp_space_ticked(self):
        """05J round 7b: THE SWEEP, ON EVERY TICK OF THE SERVING LOOP, so a
        settled attempt's scratch is emptied when its settlement is on
        record -- not when some later stage happens to reserve -- and an
        emptying that failed is retried without anybody asking. Paced (one
        sweep per `TEMP_SPACE_MEASURE_SECONDS` for a Job store, whichever of
        its workers is asked first), and it never fails a tick: what it
        could not do it does on a later one. The unpaced sweep before each
        reservation is unchanged."""
        import sqlite3
        owner = self._temp_owner()
        if owner is None or not owner.due(self._TEMP_SWEEP):
            return []
        owner.read(self._TEMP_SWEEP)
        try:
            return self._temp_space_swept()
        except (ContractRefusal, OSError, sqlite3.Error):
            return []

    def _temp_space_read(self, owner, attempt_id, held, ceased):
        """05J round 7: ONE READ OF ONE ATTEMPT, EVERY RESULT JOURNALLED
        BEFORE ANYTHING ACTS ON IT. Answers the terminal failure, or None.

        - Unmeasurable: one STRIKE row. The count is the store's, so it
          survives a restart; the final strike records the terminal failure
          (source `manager-unmeasurable`, no fix command exists), and a
          final strike whose failure row was not written is retried here
          without another read. A strike the store cannot take fails the
          attempt closed at once: an unjournalled count is not a count.
        - Measured: the strike run is closed; over its reservation, the
          terminal failure row.
        - `ceased` (what proved the writer gone): the measurement is THE
          FINAL ONE and is journalled as such, after the failure row it may
          have caused. Nothing is published, removed or released before.

        Round 8, rule W: EVERY WRITE HERE MAY FAIL AND NONE OF THEM TURNS
        INTO SUCCESS. The failure is answered to the caller whether or not
        its row could be written (`owner.fail` keeps it); the final row is
        the verdict, and only one that says `within` lets anything through
        (`_temp_space_gate`); a verdict of `over` or a final strike whose
        failure row is missing still fails the attempt on every later read,
        and that read writes the row (`owner.failure`)."""
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        limit = temp_space_ledger.UNMEASURED_LIMIT
        if owner.strikes(attempt_id) >= limit:
            return owner.fail(attempt_id, *temp_space_ledger.judgment(held))
        owner.read(attempt_id)
        usage = temp_space.attempt_usage(self.given["workspace_storage"], attempt_id)
        if usage is None:
            polls = owner.strike(attempt_id)
            if polls is None:
                return owner.fail(
                    attempt_id, "manager-unmeasurable",
                    f"the manager could not measure attempt {attempt_id}'s temporary space and the Job store "
                    f"could not journal that read, so its reserved {temp_space.SETTING} of {held['bytes']} "
                    f"bytes cannot be held and it fails closed", None)
            if polls < limit:
                return None
            return owner.fail(attempt_id, *temp_space_ledger.judgment(held))
        if owner.cleared(attempt_id) is None:
            # Round 9 (A1, rule W): a reset the store could not take leaves
            # the prior state, an open strike run. Nothing is finalized or
            # failed on this read; the next read retries.
            return None
        failed = None
        if usage.total > held["bytes"]:
            failed = owner.fail(attempt_id, *temp_space_ledger.judgment(held, usage.total))
        if ceased is not None:
            owner.finalize(attempt_id, "over" if usage.total > held["bytes"] else "within",
                           usage.total, held["bytes"], ceased)
        return failed

    def _temp_space_judged(self, attempt_id, *, paced=False):
        """05J: THE MANAGER'S TERMINAL CAPACITY DECISION for one attempt: its
        recorded failure, a failure judged and recorded now, or None.

        THE MANAGER'S OWN MEASUREMENT IS THE ONLY SOURCE (owner 2026-12-16:
        the worker is not trusted to enforce or to report): the no-follow
        walk of the attempt's whole scratch against the reservation the Job
        store holds. The failure is a Job-store row (`temp_space_ledger.
        fail`), so it outlives the worker and its scratch and keeps the
        `temp-space` classification; its remedy is ONE complete command
        generated from the reservation's own manager-recorded command, or
        none. No worker text enters it.

        UNMEASURABLE IS NOT A WAY UNDER THE BOUND (owner 2026-12-16). A
        measurement that is uncertain judges nothing the first times (a walk
        can lose a race with an honest writer), and is counted IN THE JOB
        STORE (`_temp_space_read`); after `UNMEASURED_LIMIT` CONSECUTIVE
        uncertain measurements the attempt fails as a capacity failure whose
        cause is that its usage cannot be measured, exactly like an overage.
        A measurement that succeeds closes the run; while it is open the
        attempt is UNRESOLVED and every gate refuses (`_temp_space_gate`).

        A store that cannot take the row (a full disk) leaves the decision
        in a manager-owned marker on disk (`temp_space.pending_put`) and the
        bytes unreclaimed, so a restarted manager reads it back.

        `paced` is the serving loop's read, which asks on every tick: the
        tree walk is then made at most once per `TEMP_SPACE_MEASURE_SECONDS`
        for an attempt. Every gate measures unpaced.

        06M: A RECORDED FAILURE NEVER STOPS THE MEASUREMENT. The attempt is
        measured until its writer ceases whether or not it already failed;
        the first failure stays the answer.
        """
        from baton_v12.job_manager import temp_space_ledger
        owner = self._temp_owner()
        if owner is None:
            return None
        found = owner.failure(attempt_id)
        held = owner.reservation(attempt_id)
        if held is None:
            return found
        if owner.strikes(attempt_id) < temp_space_ledger.UNMEASURED_LIMIT and paced and not owner.due(attempt_id):
            return found
        judged = self._temp_space_read(owner, attempt_id, held, self._temp_space_ceased(attempt_id))
        return found or judged

    def _temp_space_final(self, attempt_id, *, paced=False):
        """05J round 7: THE FINAL MEASUREMENT of an attempt whose writer has
        positively ceased, taken once and journalled. Answers whether the
        attempt's temp space has its durable last word (the final
        measurement, or the final unmeasurable strike); False while it does
        not -- the runtime is not proved stopped, the tree could not be read
        this time, or the store could not take the row -- and then nothing
        of it is published, removed or released. An attempt with no
        reservation was delivered nothing and has nothing to conclude."""
        owner = self._temp_owner()
        if owner is None:
            return True
        held = owner.reservation(attempt_id)
        if held is None or owner.concluded(attempt_id):
            return True
        ceased = self._temp_space_ceased(attempt_id)
        if ceased is None or (paced and not owner.due(attempt_id)):
            return False
        self._temp_space_read(owner, attempt_id, held, ceased)
        return owner.concluded(attempt_id)

    # 05J: the runtime states that are a positive stop of an attached runtime.
    _TEMP_STOPPED = ("quiescent", "destroyed")

    def _temp_stop_adapter(self, attempt_id):
        """05J round 7: AN ADAPTER THAT CAN ONLY NAME AND STOP, composed from
        the deployment's own derivation of the attempt's roots (as `_naming`
        does) and from nothing that can refuse: no workspace is validated,
        allocated or adopted, and no credential or launch delivery is read.
        A stop takes the engine and the exact runtime id; an attempt whose
        workspace no longer validates is exactly one that must still stop."""
        home = os.path.join(self.given["workspace_storage"], attempt_id)
        return self._adapter({"inputs": os.path.join(home, "inputs"),
                              "workspace": os.path.join(home, "workspace")},
                             None, None, None, attempt_id=attempt_id)

    def _temp_reconcile(self, adapter, attempt_id):
        """05J: the stop's own runtime reconciliation (identify an unrecorded
        runtime before the stop, record the engine's answer after it). A
        composition whose runtimes another owner reconciles replaces this
        (`TempSpaceEnforcement`)."""
        reconcile_runtime(self.control, adapter, attempt_id=attempt_id)

    def _temp_space_stopped(self, attempt_id):
        """05J: ORDER THE EXACT CONTAINER STOPPED THROUGH THE ENGINE: the
        manager's stop of an attempt it judged failed on its temp space. The
        whole runtime, every process in it; nothing is asked of the worker.

        ANY RUNTIME NOT POSITIVELY STOPPED IS ORDERED STOPPED, whatever its
        axis says: `running` and `uncertain`, and equally `cancel-requested`,
        `stopping` and `start-requested`, each of which can name a container
        that still executes.

        Round 7, IT DEPENDS ON NOTHING ELSE SUCCEEDING. The adapter is
        composed without validating the workspace (`_temp_stop_adapter`).
        The engine's own answer is what is honoured: `ordered` is whether
        the ENGINE accepted the order, and `quiescent` is the engine's own
        observation of the exact runtime -- both journalled in the Job store
        (`stop_intended` before the engine is asked, `stop_answered` after),
        so they stand across a reconciliation that is refused or
        unreachable, and across a restart. Reconciliation into the control
        store is attempted afterwards and its failure is reported, never
        raised: it cannot un-order a stop or hide a confirmed one.

        A MISSING IDENTITY NEVER PROVES ABSENCE. An attempt whose start was
        requested and whose runtime identity is not recorded may have a
        container: the engine is asked to identify it by the assignment's
        labels (the reconciliation a restart would have made, which the gate
        has just refused), and it is stopped if found. Only an attempt for
        which no runtime was ever requested has no container.

        Answers {recorded, runtime_id, asked, accepted, confirmed, why}. The
        temp space is measured and reclaimed only once the stop is positive."""
        import sqlite3
        owner = self._temp_owner()
        report = {"recorded": None, "runtime_id": None, "asked": False, "accepted": False,
                  "confirmed": False, "why": None}
        state = attempt_runtime_of(self.control, attempt_id)
        if state is None or owner is None:
            return report
        notes = []

        def said(failure):
            return getattr(failure, "message", None) or str(failure) or type(failure).__name__

        adapter = None
        if state["execution_runtime"] not in self._TEMP_STOPPED \
                and (state["runtime_id"] is not None or state["execution_runtime"] != "not-started"):
            try:
                adapter = self._temp_stop_adapter(attempt_id)
            except ContractRefusal as refused:
                notes.append(f"no engine adapter could be composed ({said(refused)})")
        if adapter is not None and state["runtime_id"] is None:
            try:
                self._temp_reconcile(adapter, attempt_id)
            except (ContractRefusal, OSError, subprocess.TimeoutExpired, sqlite3.Error) as unknown:
                notes.append(f"the engine could not be asked to identify its runtime ({said(unknown)})")
            state = attempt_runtime_of(self.control, attempt_id)
        runtime_id = state["runtime_id"]
        # Round 8, rule W: WHAT THE ENGINE ANSWERED IS HONOURED AS ANSWERED,
        # in hand, whatever the journal could take: an accepted order is
        # reported accepted and a quiescent runtime is measured even when
        # both the row and its marker failed (`owner.stop_answered` keeps
        # the answer and retries its recording on every later read).
        accepted = quiescent = False
        if adapter is not None and runtime_id is not None and state["execution_runtime"] not in self._TEMP_STOPPED \
                and owner.stop(attempt_id)["confirmed"] != runtime_id:
            owner.stop_intended(attempt_id, runtime_id)
            report["asked"] = True
            try:
                answered = adapter.stop({"runtime_id": runtime_id, "operation_id": f"temp-space:{attempt_id}"})
            except (OSError, subprocess.TimeoutExpired) as unreachable:
                notes.append(f"the engine could not be reached ({said(unreachable)})")
            except ContractRefusal as refused:
                notes.append(f"the engine refused the stop ({said(refused)})")
            else:
                answered = answered if type(answered) is dict else {}
                accepted, quiescent = answered.get("ordered") is True, answered.get("state") == "quiescent"
                owner.stop_answered(attempt_id, runtime_id, accepted=accepted, quiescent=quiescent)
                if answered.get("ordered") is not True:
                    notes.append("the engine did not accept the stop order")
                try:
                    self._temp_reconcile(adapter, attempt_id)
                except (ContractRefusal, OSError, subprocess.TimeoutExpired, sqlite3.Error) as unreconciled:
                    notes.append(f"the control store could not reconcile the stop ({said(unreconciled)})")
            state = attempt_runtime_of(self.control, attempt_id)
        stop = owner.stop(attempt_id)
        ceased = self._temp_space_ceased(attempt_id)
        if ceased is None and quiescent:
            ceased = f"the engine answered the manager's stop of runtime {runtime_id} quiescent"
            held = owner.reservation(attempt_id)
            if held is not None and not owner.concluded(attempt_id):
                self._temp_space_read(owner, attempt_id, held, ceased)
        report.update(recorded=state["execution_runtime"], runtime_id=runtime_id,
                      accepted=runtime_id is not None and (accepted or stop["accepted"] == runtime_id),
                      confirmed=ceased is not None,
                      why="; ".join(notes) or None)
        if report["confirmed"]:
            # The read that judged it was of a live writer; this one, after
            # the stop, is the final measurement, and only then is anything
            # reclaimed.
            self._temp_space_final(attempt_id)
            self._temp_space_settled(attempt_id)
        return report

    def _temp_space_gate(self, attempt_id, what, *, measure=True, read=True, stage=None, ceased=None):
        """05J: NOTHING FURTHER IS LAUNCHED OR PUBLISHED FOR AN ATTEMPT THAT
        FAILED ITS TEMP SPACE. Asked, on the manager's own record and a fresh
        measurement, before any runtime start or restart, before any command
        is published and before a successful ending publishes anything.

        THE RECORD IS THE JOB STORE'S (round 7): the terminal row, a
        decision kept for the store, the strike count and the final
        measurement are all read from it on every ask, so a replayed ending
        and a restarted manager meet exactly what the first pass left.

        A STOPPED ATTEMPT IS HELD TO ITS FINAL MEASUREMENT. Once the writer
        has positively ceased, the gate takes the final measurement if the
        store has none (whatever `measure` says) and lets nothing through
        until it is journalled; `measure=False` only spares a LIVE runtime a
        read here (the ending's entry: the read is taken at the stop), and
        `read=False` is the caller that has JUST read (the ending's stop):
        the gate then asks the journal alone, so one moment is one strike.

        THE STOP COMES BEFORE THE REFUSAL: a caller that is refused here
        (a judgment or an analysis dispatches before it refreshes) may never
        reach the serving read, so this orders the exact container stopped
        itself, and only then refuses, saying what the engine actually
        answered.

        UNRESOLVED BLOCKS TOO: while the attempt's usage could not be
        measured, nothing is started or published for it; the refusal is
        not terminal and the next ask measures again.

        Round 8, rule W: A STOPPED ATTEMPT PASSES ONLY ON A POSITIVE DURABLE
        `within` (`owner.verdict`). "No failure row was found" lets nothing
        through: a verdict of `over` or a final strike fails the attempt
        even when its failure row could not be written (`owner.failure`
        derives it from the verdict and writes it), and with no verdict at
        all the gate holds.

        Blocker 3: A FAILED, STOPPED ATTEMPT NOBODY ELSE WILL END IS SETTLED
        HERE, by the caller that holds its `stage` (a judgment's or an
        analysis's dispatch and ending), before the refusal
        (`_temp_space_failure_settled`).

        `ceased` is a cessation the CALLER HOLDS IN HAND (the ending's own
        stop, answered `quiescent` by the engine): the gate holds the
        attempt to its final measurement on it even when neither the
        journal nor the control store could record that answer."""
        from baton_v12.job_manager import temp_space_ledger
        owner = self._temp_owner()
        if owner is None:
            return
        limit = temp_space_ledger.UNMEASURED_LIMIT
        failed = owner.failure(attempt_id)
        held = owner.reservation(attempt_id)
        if failed is None and held is not None:
            ceased = self._temp_space_ceased(attempt_id) or ceased
            if read and (owner.strikes(attempt_id) >= limit or (ceased is None and measure)
                         or (ceased is not None and owner.verdict(attempt_id) is None)):
                failed = self._temp_space_read(owner, attempt_id, held, ceased)
            elif not read:
                failed = owner.failure(attempt_id)
            if failed is None:
                # Round 9 (A1, rule W): a durable final verdict outranks an
                # open strike run, so a reset the store could not take when
                # that verdict was written is retried here (no measurement
                # is needed), and a final verdict is never reported as
                # "could not be measured".
                if 0 < owner.strikes(attempt_id) < limit and owner.verdict(attempt_id) in ("within", "over"):
                    owner.cleared(attempt_id)
                polls = owner.strikes(attempt_id)
                if polls and owner.verdict(attempt_id) is None and (measure or ceased is not None):
                    # 05R round 4 (G3a): the remedy travels as an exit too.
                    raise temp_space_ledger.refused(
                        "refused", "precondition",
                        f"attempt {attempt_id}'s temporary space could not be measured ({polls} of "
                        f"{limit} consecutive measurements before it fails closed), so "
                        f"{what} is held until the manager can measure it. No command is needed: the manager "
                        f"measures again when this is asked again",
                        temp_space_ledger.automatic_exits("no command is needed: the manager measures again when this is asked again"))
                if ceased is not None and owner.verdict(attempt_id) != "within":
                    raise temp_space_ledger.refused(
                        "refused", "precondition",
                        f"attempt {attempt_id}'s final temp-space measurement could not be recorded in the "
                        f"Job store, so {what} is held and its temporary space is kept as it is. No command "
                        f"is needed: the manager records it when this is asked again; if the Job store's "
                        f"disk is full, free space on it",
                        temp_space_ledger.automatic_exits("no command is needed: the manager records it when this is asked again; "
                                                          "if the Job store's disk is full, free space on it"))
        if failed is None:
            return
        import sqlite3
        try:
            report = self._temp_space_stopped(attempt_id)
        except (ContractRefusal, sqlite3.Error) as broken:
            report = {"recorded": None, "runtime_id": True, "asked": False, "accepted": False, "confirmed": False,
                      "why": getattr(broken, "message", None) or type(broken).__name__}
        recorded, why = report["recorded"], (f" ({report['why']})" if report["why"] else "")
        unsettled = self._temp_space_failure_settled(stage) if report["confirmed"] and stage is not None else None
        if report["confirmed"]:
            ceased = "its container is confirmed stopped" + (
                "" if unsettled is None else f"; its failure settlement did not finish ({unsettled}) and is "
                                             f"repeated when this is asked again")
        elif report["runtime_id"] is None and recorded in (None, "not-started"):
            ceased = (f"no runtime was ever requested for it (recorded {recorded}), so there is no container "
                      f"to stop")
        elif report["runtime_id"] is None:
            ceased = (f"no runtime identity is recorded for it while its start is {recorded}, so a container MAY "
                      f"exist and it was NOT stopped{why}; the next serving read asks the engine to identify "
                      f"and stop it")
        elif report["accepted"]:
            ceased = (f"its container was ordered stopped and the engine has not confirmed it (recorded "
                      f"{recorded}){why}; the next serving read asks again")
        else:
            ceased = f"its container could NOT be ordered stopped{why}; the next serving read orders it again"
        # 05R round 8: the command is written whole and handed to the refusal as its
        # `fix` exit; the constructor bounds the sentence (`contracts.errors._sentence`).
        from baton_v12.worker_manager import temp_space
        fix = "No supported command changes this" if failed["fix"] is None else f"To give the next Run more, run exactly: {failed['fix']}"
        raise ContractRefusal("refused", "precondition",
                f"attempt {attempt_id} ended on a terminal temp-space (capacity) failure, so {what} is "
                f"refused and no further provider turn is launched for it: {failed['detail']}; {ceased}. "
                f"Settle this Run and start a new one. {fix}",
                exits=None if failed["fix"] is None else temp_space._setting_exits(
                    failed["fix"], f"give the next Run more: raise the {temp_space.SETTING} setting"))

    # Why the failure settlement ends the attempt (its journalled intent says so).
    _TEMP_FAILURE_REASON = ("the manager ended this attempt: it failed on its temporary space (a terminal "
                            "capacity failure) and its container is confirmed stopped")

    def _temp_space_failure_settled(self, stage):
        """05J round 8 (blocker 3): THE RESTARTABLE FAILURE SETTLEMENT of a
        derived judgment or a failure analysis that failed on its temp
        space. Answers None when there is nothing (more) to do, else one
        sentence saying why it could not finish this time.

        WHY IT EXISTS. Such an attempt has no scheduler allocation and no
        orchestrated ending: its only driver is `poll`, which dispatches,
        and every dispatch of a failed attempt is refused -- so nothing
        ever moved its cleanup axis to a terminal state, its scratch was
        never emptied and its reservation was held for ever. A stage's
        attempt is ended by its own orchestrator and a bootstrap attempt by
        its serving loop; this composition (`judgment_document`) has
        neither, so the manager ends it here.

        WHAT IT REQUIRES: the terminal failure is a Job-store ROW (never a
        decision still waiting for the store), the attempt has no scheduler
        allocation, and its exact runtime is positively stopped.

        INTENT, EFFECT, OUTCOME (rule W). The intent is journalled first; a
        store that cannot take it ends nothing. The effect is the existing
        settlement of an exact STOPPED runtime
        (`settle_ended_attempt(retire_stopped=True)`, the act an owner's
        stopped-Run settlement performs), which is itself restartable: it
        commits its own intent, proves the runtime stopped and no writer
        left, retires the stopped container, returns the workspace token
        and settles the cleanup axis `retained`, keeping every exchange and
        output byte; replayed, it answers its committed result. (The fourth
        ending, `abandon_attempt`, is for a runtime that never answered and
        refuses here: a judgment's workspace token is still held by its
        start.) Its refusal is answered, never raised -- it must not
        replace the temp-space refusal the caller is about to make -- and
        the next ask runs it again, as does a restarted manager, which
        reads the intent and the control store and resumes. The outcome row
        is written once the control store records the cleanup terminal; the
        ending's own settlement then empties the scratch and releases the
        reservation (`_temp_space_reclaimed`), so the next admission fits.

        IT DOES NOT FENCE THE ASSIGNMENT AT THE AUTHORITY: the attempt is
        stopped and never runs again (a quiescent runtime has no way back),
        and ending the judgment's Work is its Job's cancellation, as before."""
        import sqlite3
        attempt_id = stage.get("attempt_id") if isinstance(stage, dict) else None
        owner = self._temp_owner()
        if owner is None or attempt_id is None or self.judgment_document is None:
            return None
        if owner.recorded_failure(attempt_id) is None or owner.allocation_state(attempt_id) is not None:
            return None
        state = attempt_runtime_of(self.control, attempt_id)
        if state is None or state["runtime_id"] is None or self._temp_space_ceased(attempt_id) is None:
            return None
        if state.get("cleanup") not in self._TEMP_SETTLED:
            if owner.settlement_intended(attempt_id, self._TEMP_FAILURE_REASON) is None:
                return "the Job store could not record its intent, so nothing was ended"
            try:
                self.settle_ended_attempt(stage=stage, retire_stopped=True)
            except (ContractRefusal, OSError, subprocess.TimeoutExpired, sqlite3.Error) as unfinished:
                return getattr(unfinished, "message", None) or str(unfinished) or type(unfinished).__name__
            state = attempt_runtime_of(self.control, attempt_id)
            if state is None or state.get("cleanup") not in self._TEMP_SETTLED:
                return "its cleanup is not recorded terminal yet"
        if owner.settlement(attempt_id)["settled"] is None:
            if owner.settlement_recorded(attempt_id, state["cleanup"]) is None:
                return "the Job store could not record its outcome yet"
        self._temp_space_settled(attempt_id)
        return None

    def temp_space_failure_refused(self, stage):
        """05J round 8: REFUSE, NAMING THE TEMP-SPACE FAILURE, for an attempt
        that has one -- asked by a judgment's or an analysis's `poll` once
        the attempt has settled, so the cause is not replaced by "no frozen
        result". An attempt without a recorded failure passes."""
        owner = self._temp_owner()
        if owner is not None and owner.failure(stage["attempt_id"]) is not None:
            self._temp_space_gate(stage["attempt_id"], "reading its result", measure=False, stage=stage)

    def _temp_space_enforced(self, attempt_id):
        """05J: THE MANAGER'S MEASUREMENT AND STOP DECISION, on the serving
        loop's runtime read -- and BEFORE that read asks the workspace or
        the engine anything of its own (round 7), so neither a workspace
        that no longer validates nor a reconciliation the recorder refuses
        can keep an attempt from being measured and stopped.

        A runtime that may still be writing is measured (paced) and, judged
        failed, ordered stopped (`_temp_space_stopped`); so is one that
        already carries the terminal row or a decision kept for the store,
        which is retried here first. A runtime that has positively ceased
        owes its FINAL measurement, taken here (paced) when no ending has
        taken it: an unresolved or unrecorded decision about a stopped
        attempt is retried on every serving read, not forgotten."""
        owner = self._temp_owner()
        if owner is None or owner.reservation(attempt_id) is None:
            return
        owner.failure(attempt_id)       # a decision kept for the store is written first
        owner.stop(attempt_id)          # an engine answer kept for the store is recorded here
        if self._temp_space_ceased(attempt_id) is not None:
            self._temp_space_final(attempt_id, paced=True)
            return
        # 06M: measured (paced) and, failed, stopped, each whatever the failure record says.
        if self._temp_space_judged(attempt_id, paced=True) is not None:
            self._temp_space_stopped(attempt_id)

    def _temp_space_ending_adapter(self, adapter, attempt_id):
        """05J: THE ENDING'S ADAPTER, MEASURING AT CESSATION. Every ending
        driver quiesces through `adapter.stop`. The moment that stop answers
        a positive `quiescent` -- no writer left -- and before the driver
        does anything else (seal, freeze, proposal, route, cleanup), the
        ENGINE'S ANSWER is journalled, the manager takes the attempt's FINAL
        measurement and journals it, and the gate asks the record. Over,
        unmeasured, unrecorded or already failed refuses out of the driver,
        so nothing built past the bound is published.

        Round 7: the measurement stands on the engine's own answer and does
        not wait for the control store's reconciliation, which stays the
        driver's own next step. Every other verb is the adapter's own."""
        worker = self

        class MeasuredAtCessation:
            def __getattr__(self, name):
                return getattr(adapter, name)

            def stop(self, request):
                stopped = adapter.stop(request)
                if type(stopped) is dict and stopped.get("state") == "quiescent":
                    worker._temp_space_at_cessation(attempt_id, request, stopped, adapter)
                return stopped

        return MeasuredAtCessation()

    def _temp_space_at_cessation(self, attempt_id, request, stopped, adapter):
        """05J round 7: what the ending does the moment the engine answers
        its stop `quiescent` (`_temp_space_ending_adapter`): journal the
        engine's answer, take and journal the final measurement, and only
        then tell the control store (best effort: the driver reconciles
        again itself, and raises what that finds) and ask the gate."""
        owner = self._temp_owner()
        if owner is None:
            return
        held = owner.reservation(attempt_id)
        runtime_id = request.get("runtime_id") if type(request) is dict else None
        answered = f"the engine answered the ending's stop of runtime {runtime_id} quiescent"
        if held is not None:
            if type(runtime_id) is str:
                owner.stop_answered(attempt_id, runtime_id, accepted=stopped.get("ordered") is True, quiescent=True)
            self._temp_space_read(owner, attempt_id, held, self._temp_space_ceased(attempt_id) or answered)
            try:
                reconcile_runtime(self.control, adapter, attempt_id=attempt_id)
            except (ContractRefusal, OSError, subprocess.TimeoutExpired):
                pass
        # Round 8, rule W: the engine's answer is IN HAND, so the gate holds
        # this ending to a durable `within` whether or not that answer, or
        # the measurement taken on it, could be recorded anywhere.
        self._temp_space_gate(attempt_id, "publishing its successful ending", measure=False, read=False,
                              ceased=answered)

    # 05S: what a recovery that could not end a never-started attempt says
    # is to be done. No command exists: the acts are the manager's own, and
    # it performs them again on its next tick and after a restart.
    _TEMP_UNSTARTED_NO_FIX = ("No supported command ends a never-started attempt or releases its reservation: "
                              "the manager repeats this recovery on its next tick and after a restart")

    def release_unstarted_temp_space(self, stage, *, reason):
        """05J (owner 2026-12-16): THE EXIT FOR A NEVER-STARTED ATTEMPT THAT
        HOLDS A RESERVATION NO ALLOCATION WILL END (a judgment or an analysis
        whose manager died between reserving and starting, and which nobody
        will start again).

        It reuses the existing pre-attachment acts and adds no proof of its
        own: `fence_unstarted_attempt` ends the assignment at the Authority,
        after which no start can commit, and `settle_unstarted_attempt`
        requires the positive never-started proof and moves the runtime axis
        to its terminal state. Only then is the reservation released (each
        act replays, and the release is idempotent). An attempt with a
        runtime identity, a start that may be in flight, or a refused fence
        keeps its reservation: neither age nor a missing runtime id alone
        releases anything. Answers the release document, or None when
        nothing was released.

        05S (review r5 finding 3), EVERY CUT REPLAYS. The fence commits its
        declaration -- the axis becomes `cancel-requested` -- before it
        reaches the Authority, and the settlement commits before it
        discharges the Authority's gate. A manager that died at either cut
        left `cancel-requested`, or `destroyed` with no runtime, with the
        Authority half not carried; resuming at the settlement alone left
        the assignment live for ever. So from those two states the DECLARED
        fence is carried again first (`refence_unstarted_attempt`: the same
        authority operation and reason, read off the declaration), then the
        settlement, which replays its record and its discharge. A
        `cancel-requested` attempt no pre-attach fence declared is settled
        anyway, so that the settlement's own refusal says what it lacks. An
        attempt that positively ended before any start (a recorded start or
        preparation failure, a completed pre-launch settlement) is not
        fenced: it is released as it is. EVERY REFUSAL IS THE CALLER'S: it
        is raised, never swallowed.

        THE ENDING'S OUTCOME IS ITS OWN ROW (`unstarted_carried`), not the
        release. A settled attempt (`destroyed`, no runtime) can have no
        writer, so 05J's settlement -- this act's own `finally`, or any
        worker's sweep -- releases its bytes on that evidence alone, and may
        do so while the Authority's gate discharge is still owed. So the
        exit is entered while the reservation is unreleased OR the intent
        has no carried row, and the carried row is written only once the
        fence, the settlement and the discharge have all answered."""
        attempt_id = stage["attempt_id"]
        owner = self._temp_owner()
        if owner is None or owner.reservation(attempt_id) is None:
            return None
        journal = owner.unstarted_of(attempt_id)
        owed = journal["intended"] is not None and journal["carried"] is None
        if journal["carried"] is None and owner.allocation_state(attempt_id) is None \
                and (owed or owner.released(attempt_id) is None):
            state = attempt_runtime_of(self.control, attempt_id)
            _recorded, ended = self._temp_runtime(attempt_id)
            if state is not None and state["runtime_id"] is None and not ended \
                    and state["execution_runtime"] in ("not-started", "cancel-requested", "destroyed"):
                axis, fenced = state["execution_runtime"], False
                # Rule W: INTENT, then the effects, then their durable outcome
                # (the carried row). A store that cannot take the intent ends
                # nothing.
                if owner.unstarted_intended(attempt_id, reason) is None:
                    _refuse(f"the Job store could not record the intent to end never-started attempt "
                            f"{attempt_id}, so nothing was fenced", category="refused", code="precondition")
                if axis == "not-started":
                    self.fence_unstarted_attempt(stage, reason=reason)
                    fenced = True
                elif axis in ("cancel-requested", "destroyed"):
                    fenced = self.refence_unstarted_attempt(stage) is not None
                if fenced or axis == "cancel-requested":
                    self.settle_unstarted_attempt(stage)
                if owner.unstarted_carried(attempt_id) is None:
                    _refuse(f"the Job store could not record that the ending of never-started attempt "
                            f"{attempt_id} was carried, so it is carried again", category="refused", code="precondition")
        self._temp_space_settled(attempt_id)
        return owner.released(attempt_id)

    def recover_unstarted_temp_space(self, stage, *, reason):
        """05S (review r5 finding 3): `release_unstarted_temp_space` AS A
        RECOVERY ACT, with its refusal made actionable. WHATEVER FAILS --
        the Authority's own `Refusal` (which is no `ContractRefusal`; 05S
        review r1, C-a), this manager's, a store, the disk, a fault -- is
        journalled for this attempt and raised again as one refusal naming
        the attempt, whether its reservation is KEPT (or was already closed
        on the settled attempt's own evidence), the cause in the refusing
        owner's own words, and the plain statement that no command exists
        (`_TEMP_UNSTARTED_NO_FIX`). Stale settlement and the deployment's
        per-tick recovery of judgments and analyses both come through here,
        so neither reports a recovery it did not finish."""
        attempt_id = stage["attempt_id"]
        try:
            return self.release_unstarted_temp_space(stage, reason=reason)
        except Exception as failure:                       # noqa: BLE001 -- journalled and re-raised as this recovery's refusal
            said = failure_cause(failure).rstrip(".")
            owner, kept = self._temp_owner(), True
            if owner is not None:
                # Durable, so status shows the held reservation and its cause.
                try:
                    owner.unstarted_refused(attempt_id, said)
                    # CLOSED, not merely released: a release that left a
                    # remainder is still held and counted by admission.
                    kept = not owner.closed(attempt_id)
                except Exception:                          # noqa: BLE001 -- the refusal below is raised either way
                    pass
            ours = isinstance(failure, ContractRefusal)
            refusal = ContractRefusal(
                failure.category if ours else "refused", failure.code if ours else "precondition",
                f"the recovery that ends never-started attempt {attempt_id} and releases its temp-space "
                f"reservation was refused ({said}), "
                + ("so the reservation is KEPT, held and counted until it succeeds. " if kept else
                   "so the attempt's ending is NOT complete; its reservation is already released, because "
                   "the settled attempt can have no writer. ")
                + self._TEMP_UNSTARTED_NO_FIX)
            refusal.temp_space_fix = None
            raise refusal from failure

    def _adapter(self, roots, delivery, orphan, launched, boundary=None,
                 scratch=None, stage=None, attempt_id=None):
        # W363066: THE DOCUMENT THIS STAGE IS SERVED UNDER when the caller
        # knows which stage it is, and WHAT THE ATTEMPT WAS COMPOSED WITH when
        # it does not. The recovery, identification, cleanup and abandonment
        # callers hold an attempt and roots and no stage, and the input
        # identity an adapter describes has to be the delivered one for all of
        # them -- see `_delivered_manifest`.
        given = self._given_for(stage)
        manifest = self._adapter_manifest(given, roots, stage, attempt_id)
        if stage is None and "execution_policy_selection" in given:
            from tools import pool_policy
            given = pool_policy.for_policy(given, manifest["policy_digest"])
        attempt_id = attempt_id or (stage["attempt_id"] if stage else None)
        return OciAdapter(
            given["engine"], self.engine,
            identity={"image_digest": given["image_digest"],
                      "profile_digest": given["profile_digest"],
                      "policy_digest": given["policy_digest"],
                      "adapter_digest": given["adapter_digest"]},
            assignment_roots=roots, posture="execution",
            writer_trust=given.get("writer_trust"), writer_instance=given.get("writer_instance"), control_store=self.control, attempt_id=attempt_id,
            # rc.11 batch (owner option C): an integration preparation child states 05R's verifier remedy.
            integration_start=self.given.get("launch_role") == "integration",
            # THE TWO ROOTS THIS MANAGER CREATED, unchanged by W71917. The
            # input root is still read-only at `/input` and the workspace
            # still writable at `/output`; what the nominated source adds is a
            # THIRD bind, composed by `oci` out of the typed boundary below
            # rather than named here, because a source this deployment could
            # name as a path would be the caller-selected locator the proof
            # exists to remove.
            mounts=[{"source": roots["inputs"], "target": "/input",
                     "writable": False},
                    {"source": roots["workspace"], "target": "/output",
                     "writable": True}],
            # W71917: `None` FOR THE ADAPTERS THAT ONLY IDENTIFY OR RECOVER.
            # `_naming` and `_recovered` build an adapter to ask the engine
            # what is already there; neither starts anything, so neither needs
            # -- or should hold -- a delivery over somebody else's tree.
            source_delivery=boundary,
            # 084B2d (r1 2): EACH ASSIGNMENT'S OWN LIMITS, its journalled stage member's, never the Run-wide maximum.
            outputs=self._assigned_outputs(manifest, attempt_id),
            input_manifest_digest=manifest["manifest_digest"],
            credential_delivery=delivery,
            credential_home=self.credential_home,
            credential_orphan=orphan,
            launch_delivery=launched, workspace_group=self.group,
            resource_bounds=given.get("resource_bounds", {"cpu_millis": 2000, "memory_bytes": 4 * 1024**3}),
            # W325695: THE SELECTED TOPOLOGY, or `None` for a legacy
            # deployment. The adapter binds it to its own resolved identity
            # and `run_vector` refuses a document naming another execution
            # identity or image, so the pair is proved before the engine.
            layout_delivery=layout_delivery(given, self.group),
            context_delivery=_context_mount(self.control, self.given, launched.attempt_id) if launched is not None else None,
            scratch_delivery=scratch,
            context_execution=self._context_grant(launched),
            provider_home_delivery=self._provider_mount(launched),
            network=given["network"], interactive=True)

    def _assigned_outputs(self, manifest, attempt_id):
        """084B2d (r1 2): the outputs an adapter over ATTEMPT_ID seals, at the limits its assignment was delivered
        (`stage_roles.assigned_outputs` over `native_handoffs.delivered_stage`); the manifest's for an attempt
        delivered none."""
        from baton_v12.job_manager import native_handoffs, stage_roles
        control = getattr(self, "control", None)
        member = (native_handoffs.delivered_stage(control, attempt_id)
                  if control is not None and attempt_id is not None else None)
        return stage_roles.assigned_outputs(manifest["outputs"], member)

    def _context_grant(self, launched):
        """The launch boundary's grant, for the vocabularies that earn one.

        W177936: a deterministic profile answers None -- the adapter's
        refusal stands exactly as before, and composed fixtures substitute
        the boundary explicitly. Candidate and production admissions mint
        the grant by re-asking the store, which is the second half of the
        gate the admission already journaled.
        """
        from baton_v12.worker_manager import provider_context

        given = self.given
        if launched is None or given.get("provider_context") is None:
            return None
        profile = provider_context.context_profile_of(
            self.control, given["provider_context"]["profile_digest"])
        if profile["qualification"] == "deterministic":
            return None
        return provider_context.prove_context_execution(
            self.control, launched.attempt_id)

    def _credential(self, attempt_id, state, roots, launched=None, *,
                    seconds=None, starting=False, ceiling=None):
        given = self.given
        if not given["credential_resolution"]:
            return None, None
        if state["execution_runtime"] == "not-started":
            # Job 05U (round 4, U2'): EVERY DELIVERY IS PROVEN. Nothing has been delivered to this attempt (the
            # control store holds no runtime for it, whatever launch intent exists), so the journalled account
            # selection is validated now and the materialization below is bound to exactly that selection.
            # `starting` is the launch path, the only one that goes on to start a runtime over this delivery.
            credential_provider = self._proved_provider(attempt_id, ceiling) if starting else None
            root = self.credential_home.volatile_root(attempt_id)
            if self.credential_home.read_state(attempt_id) is not None \
                    or os.path.lexists(root):
                self.credential_home.discard_orphan(attempt_id)
            if not starting:
                # Job 05U (round 5, owner ruling): A NEVER-STARTED ATTEMPT'S CLEANUP, RECOVERY OR ADAPTER
                # CONSTRUCTION MATERIALIZES NO CREDENTIAL. No runtime ever received one and none is started
                # here, so there is nothing a delivery could serve; minting one would read whatever account the
                # worker's reference resolves to NOW, without the selection proof. The adapter takes no delivery.
                return None, None
            contract = given.get("provider_contract")
            if contract is not None and contract["adapter"]["credential"]["mode"] in ("seeded-retained", "seeded-refreshed"):
                from baton_v12 import provider_policy
                from baton_v12.provider_policy.home import prepare
                mount = self._provider_mount(launched)
                if mount is None:
                    _refuse("seeded credential has no held provider home")
                rule = contract["adapter"]["credential"]
                slot = provider_policy.credential_slot(contract["selection"]["provider"])
                if [one["slot"] for one in given["credential_resolution"]] != [slot]:
                    _refuse("seeded provider credential resolution disagrees")
                delivery = None
                def initialize(receipt=True):
                    nonlocal delivery
                    if receipt and callable(getattr(credential_provider, "materializing_into_receipt", None)):
                        # Job 06F round 3: the home has written its `initializing` receipt; a hold now cannot be
                        # continued by restoring the mapping, so it offers only cancel and re-run.
                        credential_provider.materializing_into_receipt()
                    delivery = self.credential_home.materialize(
                        given["credential_resolution"], attempt_id=attempt_id,
                        workspace_group=self.group, credential_provider=credential_provider,
                        file_slots=[slot] if contract["selection"]["provider"] == "codex" else ())
                    home, unused, writable = mount.boundary()
                    source, target = delivery.mounts()[0]
                    prepare(home, credential_path=rule["path"], delivered=source, mode=rule["mode"])
                    return delivery
                try:
                    # Work 00H: a seeded-refreshed attempt on an already
                    # initialized retained home still materializes the CURRENT
                    # subscription credential and replaces only the leaf.
                    return mount.initialize_credential(
                        rule["path"], initialize,
                        refresh=(lambda: initialize(False)) if rule["mode"] == "seeded-refreshed" else None), None
                except BaseException as failure:
                    if delivery is not None:
                        self.credential_home.tear_down(delivery)
                    if isinstance(failure, (ValueError, OSError)) and not isinstance(failure, SourceRefusal):
                        _refuse("credential recovery required: retained credential initialization failed")
                    raise
            if contract is not None and contract["adapter"]["credential"]["mode"] == "mounted-readonly":
                from baton_v12.provider_policy.home import mountpoint
                mount = self._provider_mount(launched)
                home, unused, writable = mount.boundary()
                mountpoint(home, contract["adapter"]["credential"]["path"],
                           "/run/baton/credentials/claude", reconcile=True)
                mount.boundary()
            return (self.credential_home.materialize(
                given["credential_resolution"], attempt_id=attempt_id,
                workspace_group=self.group,
                credential_provider=credential_provider), None)
        recovered = self._recovered(attempt_id, state, roots, launched,
                                    seconds=seconds)
        if recovered is not None:
            return recovered, None
        # THE START OPERATION MAY HAVE COMMITTED BEFORE ITS ENGINE CALL. The
        # materializing process and its Delivery capability are then gone,
        # and no runtime id exists yet with which `adopt` could rebuild one.
        # The public orphan capability carries exactly that durable
        # uncertainty into reconciliation without opening bearer bytes or
        # pretending the delivery never existed.
        return None, credentials.OrphanTeardown(
            attempt_id, homes=[self.credential_home])

    def _ceiling(self, stage):
        """Job 0A9: the provider-turn ceiling of the Run this stage serves (`user_credentials.RunCeiling`, read through
        its Job owner), or None when this composition resolves no Job: a brokered or dedicated delivery then refuses."""
        reader = getattr(getattr(self, "execution_context", None), "ceiling", None)
        return None if reader is None or stage is None or not stage.get("job_id") else reader(stage["job_id"])

    def _proved_provider(self, attempt_id, ceiling):
        """Job 05U (round 4): the credential provider of THIS attempt's delivery.

        A provider composed with `for_attempt` (`account_identities.Delivery`)
        validates the attempt's journalled account selection against the
        mapping as it resolves now and answers a provider bound to it; it
        raises the ordinary `account_pause.Held` when the delivery waits. Any
        other provider is used as it is."""
        bound = getattr(self.credential_provider, "for_attempt", None)
        # Owner ruling 2026-12-24: named with the credential root it delivers into, so a lease this attempt left
        # behind (a crash between materialization and its runtime start) never blocks its own retry.
        holder = self.credential_home.volatile_root(attempt_id) if getattr(self, "credential_home", None) is not None else None
        # Job 0A9: EVERY delivery carries the Run's ceiling, a direct (bootstrap) provider's included.
        if bound is None:
            return user_credentials.for_run(self.credential_provider, ceiling)
        return bound(attempt_id, holder=holder, ceiling=ceiling)

    def _recovered(self, attempt_id, state, roots, launched=None, *,
                   seconds=None):
        """Adopt a published delivery only through the public LIVE proof.

        Review 2026-09-03T17:23:00Z [P1]: this read the lifecycle record and
        called `CredentialHome.adopt` with the runtime id taken OUT OF THAT
        SAME RECORD, so the one comparison it made was the record against
        itself. Bearer bytes were re-registered before anything proved the
        live container was the one the record names or that it holds the
        mount the record describes -- which is the exact boundary the
        credential recovery contract says must fail closed.

        `OciAdapter.recover_credentials` IS THAT BOUNDARY and it is composed
        rather than paraphrased: it derives this attempt's whole label set,
        identifies exactly one live runtime, compares the record's runtime id
        with the engine's answer, inspects what that runtime actually has
        mounted, and only then calls `adopt` itself. Ordinary
        `reconcile_runtime` performs none of those checks, which is why
        reaching it first was not the same thing.

        THE ADAPTER THAT ASKS CARRIES NO DELIVERY, because it has none yet --
        the delivery is what this returns. A disagreement raises, and the
        recovery operation's own bounded stop and cleanup ride out with the
        refusal untouched: nothing here re-registers a bearer, accepts output
        or repairs what disagreed.

        ABSENCE IS THE CALLER'S OTHER BRANCH rather than an ending here. The
        lifecycle record is written only once there is a runtime to name, so
        an attempt interrupted between the start journal and that publication
        has none, and the orphan teardown is what stands in for a delivery
        this process cannot hold.
        """
        if self.credential_home.read_state(attempt_id) is None:
            return None
        adapter = self._adapter(roots, None, None, launched,
                                attempt_id=attempt_id)
        recovery = {
            "attempt_id": attempt_id,
            # THE ASSIGNMENT ACTIVATION FIXED, out of the same atomic read the
            # branch above turns on -- not the claim row, which is where this
            # attempt came from rather than what its runtime labels were
            # composed out of.
            "assignment": state["assignment"],
            "context": label_context(self.control, attempt_id)}
        # W247941: THE ALLOWANCE REACHES THE PRE-CORE RECOVERY TOO. An
        # unbounded call passes no operand, byte for byte as before.
        answered = (adapter.recover_credentials(recovery) if seconds is None
                    else adapter.recover_credentials(recovery,
                                                     seconds=seconds))
        return answered.get("delivery")

    def start(self, stage, job):
        """Drive one claimed stage to a live runtime, or to ONE recorded end.

        THE ATTEMPT AND ITS ACTIVATION COME FIRST AND STAND ALONE. They are
        what makes an ending recordable at all -- the record is held against
        the assignment activation fixed -- so a refusal from either is the one
        preparation refusal this composition cannot settle, and it travels out
        as itself rather than being dressed as an ending nobody wrote.

        EVERY BOUNDARY AFTER THEM SETTLES THE SAME WAY, and re-review [P1] is
        why "the same way" now means every one of them. The first correction
        settled only from `not-started` and re-raised from `start-requested`,
        so a credential recovery that failed closed in the restart window left
        the stage claimed and was asked again on every tick -- an ordinary
        refusal is neither an ending nor a safe wait state, and the recovery's
        bounded stop had already changed the host by the time the next tick
        repeated it. `refuse_runtime_preparation` records from both live axes,
        and the refusal it raises carries the recovery's whole account.
        """
        self._matches(stage, job)
        row = self._claim(stage)
        unproved = None
        interrupted = getattr(self.stage, "resume_interrupted", None)
        if interrupted is not None:
            # Job 05K round 9 (review r8 item 4): AN ATTEMPT WHOSE RESUME WAS
            # DECIDED BY A MANAGER THAT DIED BEFORE STARTING IT IS ENDED HERE,
            # from its records and before anything is prepared again. Its
            # window has no writer left and would otherwise refuse every
            # start for good. An ordinary refusal, not a recorded failure:
            # the attempt has its own ending, and the next tick opens the
            # fresh successor.
            ended = interrupted(self, stage)
            if ended is not None and ended.get("held"):
                # Round 10 (review r9 B2, owner decision A): the writer is NOT
                # proved ended, so nothing is ended and the start goes on to
                # the window's owner, which refuses it. That refusal then
                # names the hold's two Run-pinned exits (never a dead end).
                unproved = ended["said"]
            elif ended is not None:
                raise ContractRefusal(
                    "refused", "precondition",
                    f"attempt {stage['attempt_id']!r} was decided to resume by a manager that ended before "
                    f"starting it (resume discarded: {ended['resume_discarded']}); it is ended and never "
                    f"started. Nothing to run: the next attempt of this stage runs fresh")
        # W363066: THE DOCUMENT THIS STAGE IS SERVED UNDER, so the recorded
        # attempt names the runtime input that is actually delivered.
        given = self._given_for(stage)
        attempt_id = stage["attempt_id"]
        self.checkpoint("claimed")
        record_attempt(
            self.control, attempt_id=attempt_id,
            adapter_name=given["adapter_name"],
            adapter_digest=given["adapter_digest"],
            profile_digest=given["profile_digest"],
            input_digest=given["input_manifest"]["manifest_digest"],
            policy_digest=given["policy_digest"],
            image_digest=given["image_digest"],
            toolchain_digest=given["input_manifest"]["toolchain_digest"])
        self.checkpoint("attempt")
        activate_assignment(self.control, self.port, attempt_id=attempt_id,
                            expect=_assignment(row))
        self.checkpoint("activation")
        # W285464 review 2026-09-27T17-26-12Z: THE WINDOW IS RELEASED WHEN THIS
        # WRITER RETURNS, success or refusal. An unfinished preparation window is held
        # because somebody may still be writing, and the one party that can say
        # otherwise is the writer itself: reaching this `finally` IS the cessation of
        # an in-process writer, not a deadline and not a label. A manager that DIES
        # mid-write runs no `finally`, so its window keeps standing and
        # `admit_preparation` reports it UNKNOWN -- which is the honest remainder.
        self._releasing = None
        from baton_v12.worker_manager.provider_home import HomePending
        from baton_v12.job_manager.account_pause import Held
        if self.given["credential_resolution"] and attempt_runtime_of(self.control, attempt_id)["execution_runtime"] == "not-started":
            # Job 05U (round 4): asked BEFORE anything is prepared, so a held delivery prepares nothing. An
            # ordinary refusal, like a pending provider home below: the stage stays claimed and is asked again.
            self._proved_provider(attempt_id, self._ceiling(stage))
        try:
          try:
            return self._prepared(stage, row, attempt_id)
          finally:
            self._released()
        except Held:
            raise  # the same hold, met where the credential is materialized: a wait, never a recorded ending
        except HomePending as failure:
            raise ContractRefusal("refused", "precondition", str(failure)) from failure
        except SourceRefusal as failure:
            refusal = ContractRefusal("policy", "denied", _sayable(
                str(failure),
                "the configured credential source refused, and its own "
                "diagnostic quoted a value the secret registry holds live, "
                "so it is not carried"))
        except ContractRefusal as failure:
            refusal = failure
        if unproved is not None:
            # The exits survive; the refusal they follow is what is cut, with
            # room left for the owner's own account of the recorded ending.
            room = max(MESSAGE_LIMIT - 1024 - len(unproved), 0)
            said = refusal.message if len(refusal.message) <= room else refusal.message[:max(room - 1, 0)] + "\u2026"
            refusal = ContractRefusal(refusal.category, refusal.code, said + unproved, durable=refusal.durable)
        # A START THAT ALREADY FAILED HAS ITS OWN ACCOUNT.
        # `request_runtime_start` journals the failed start, settles the axis
        # and re-raises -- so sending that refusal on to the preparation writer
        # got `already-terminal` back, and the sweep report then carried this
        # deployment's note about why it could not write a record instead of
        # the engine's reason for refusing. The owner's record already exists;
        # the original refusal is what an operator reads.
        started = attempt_start_failure_of(self.control, attempt_id)
        prepared = attempt_preparation_failure_of(self.control, attempt_id)
        if started is not None or prepared is not None:
            # 05R round 5 (item 9, G3a): AND THE REMEDY IS THE RECORD'S. The
            # ending that stands holds the structured exits its refusal
            # carried (`failure.exits`), so a launch asked again over it --
            # a manager that died between the record and its report -- raises
            # the SAME exits the first pass reported, whatever this pass met
            # on its way here. A record that holds none (a fault, or one
            # written before this member) leaves this refusal's own.
            raise recorded_remedy(refusal, started if started is not None else prepared)
        # ONE OWNER-RECORDED ENDING, and the raise is the report. The Worker
        # Manager identifies the runtime, journals the failed preparation and
        # re-raises this refusal with its own account appended, so the next
        # projection reads that record and the stage is exceptional rather than
        # claimed and polled.
        #
        # THE IDENTIFICATION RIDES THE SAME CALL, and re-review [P1] is why.
        # Doing it after the record had no second chance: the record makes the
        # stage exceptional and the control plane stops asking, so a crash or a
        # naming refusal in between orphaned the runtime permanently. Asking
        # the owner to reconcile before it records makes a crash leave the
        # stage CLAIMED, which the next tick drives through the same path
        # again -- and it covers every boundary that refuses after a start was
        # requested rather than only the one branch that noticed.
        refuse_runtime_preparation(self.control, attempt_id=attempt_id,
                                   refusal=refusal,
                                   adapter=self._naming(attempt_id))

    def _naming(self, attempt_id):
        """An adapter that can only IDENTIFY, for an attempt that may have one.

        A runtime can exist only where a start was requested, so nothing is
        asked of the engine for an attempt that never reached one. The adapter
        carries no credential delivery and no launch delivery -- what the owner
        does with it is `list` and `observe` -- so no bearer is reread and no
        launch bytes are needed to build it.

        WHY THE ROOTS ARE COMPOSED RATHER THAN ALLOCATED. This runs while a
        failure is already on its way out, and `assignment_workspace` is one of
        the boundaries that may have been what refused. The reconciliation
        needs an adapter, not a workspace; the paths are the deployment's own
        derivation, exactly as the preflight adapter's are.

        ANSWERS `None` RATHER THAN RAISING, for the same reason: an ending
        nobody could write because an adapter could not be built is the retry
        loop this whole path exists to stop.
        """
        try:
            if attempt_runtime_of(self.control,
                                  attempt_id)["execution_runtime"] \
                    == "not-started":
                return None
            home = os.path.join(self.given["workspace_storage"], attempt_id)
            return self._adapter({"inputs": os.path.join(home, "inputs"),
                                  "workspace": os.path.join(home, "workspace")},
                                 None, None, None, attempt_id=attempt_id)
        except ContractRefusal:
            return None

    def _recover_answered(self, stage, job, historical, selected):
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import answered_recovery, review_cycles
        attempt = historical["attempt_id"]
        deployment = self.stage.deployment
        allocation = scheduler.allocation_of(deployment.jobs, attempt)
        if (selected["job"] != stage["job_id"] or selected["episode"] != stage["episode"]
                or not allocation or allocation["stage_id"] != stage["stage_id"]
                or allocation["allocation_state"] != "reserved" or allocation["worker_id"] != self.stage.worker_id):
            answered_recovery.refuse("original worker reservation or episode changed")
        writer, line, roots = self._retained_implementation_roots(attempt, historical["assignment"], allocation)
        launched = self._adopted(stage)
        if launched is None:
            # Cleanup can remove the exchange before its local receipt commits.
            # Only the already frozen checkpoint can resume past that cut.
            checkpoint_id = line["current_checkpoint_id"]
            checkpoint = review_cycles.checkpoint_of(self.control, checkpoint_id) if checkpoint_id else None
            if (writer["state"] != "revoked" or not checkpoint or checkpoint["state"] != "frozen"
                    or checkpoint["writer_id"] != writer["writer_id"] or checkpoint["evidence"]["head"] != selected["head"]):
                answered_recovery.refuse("original exchange delivery is missing before checkpoint")
            terminal = historical["terminal"]
        else:
            view = exchange.observation(launched.exchange)
            if view["state"] != "answered" or view["foreign"] or view["unreadable"] or not view["terminal"]:
                answered_recovery.refuse("original answered exchange cannot be verified")
            terminal = view["terminal"]
            if terminal["manifest_digest"] != historical["terminal"]["manifest_digest"]:
                answered_recovery.refuse("answered exchange differs from the registered ending")
        adapter = self._retained_ending_adapter(stage, attempt, roots, launched)
        with answered_recovery.verified(self.control, adapter, deployment.profile, selected, terminal, writer, line):
            return self.stage.end(self, stage, job, dict(historical, terminal=terminal, adapter=adapter, roots=roots))

    def _retained_implementation_roots(self, attempt, assignment, allocation):
        from baton_v12.worker_manager import answered_recovery, review_cycles
        generation = assignment["generation"]
        writer = review_cycles.writer_for_attempt(self.control, attempt_id=attempt, generation=generation)
        if not writer or writer["worker_id"] != allocation["worker_id"]:
            answered_recovery.refuse("cannot identify original implementation writer")
        line = review_cycles._consumable_line(self.control, writer["line_id"])
        roots = dict(workspaces._revalidated_roots(self.given["workspace_storage"], attempt, "retained implementation ending", control=self.control))
        roots["workspace"] = line["line_path"]
        workspaces.require_prepared(self.control, attempt, roots, "retained implementation ending")
        return writer, line, roots

    def _retained_ending_adapter(self, stage, attempt, roots, launched):
        orphan = credentials.OrphanTeardown(attempt, homes=[self.credential_home]) if self.given["credential_resolution"] else None
        adapter = self._adapter(roots, None, orphan, launched, stage=stage, attempt_id=attempt)
        if launched is None:
            adapter.removed_launch_root = os.path.join(self.given["launch_home"], attempt)
        return adapter

    def _mounted(self, stage, attempt_id, *, checkpoint=True, writer=True):
        """This attempt's two roots and the mount custody composed over them.

        W103083. THE ALLOCATION HAPPENS FIRST FOR EVERY ROLE, and that is not
        an ordering convenience. A private line's writable root is the LINE,
        not a fresh directory, and a reviewer's read-only root is somebody
        else's frozen checkpoint -- but both of the accepted boundaries that
        compose those mounts ADOPT an attempt's roots rather than creating
        them, because creating is an allocation performed by something that
        only means to read. So this allocates the ordinary pair the way it
        always did, and the stage composition is then free to answer a
        different pair over it.

        WHAT A STAGE COMPOSITION MAY AND MAY NOT DO HERE. It answers `roots`
        and `boundary`, and everything downstream -- the durable pin, the
        input root, the retained manifest, the launch document, the credential
        delivery, the pre-start re-proof and the start -- runs over its answer
        unchanged. It cannot skip any of them, which is the point: a composer
        that wanted a line mounted writable had to be able to get one without
        also getting a second opinion about how a container is started.
        """
        given = self.given
        # W270664 F2: the store this worker acts through is the journal that says
        # whether a cleanup or removal owns these roots, so it is named here.
        # W285464 review 2026-09-27T16-13-26Z: OWNERSHIP FIRST, AND IT SPANS EVERY
        # WRITER. The allocation's own window closes when creation ends, so the
        # source mountpoint, the task publication, the protocol pair and the freeze
        # all used to run with nothing excluding a competing admission -- the
        # reviewer's probe admitted a real removal in the middle of
        # `compose_input_root`. This window opens before the first governed writer
        # and is closed by the completion record, so "admitted with no completion"
        # is exactly "a writer may still be finishing here".
        # THE EXECUTION IS THE ATTEMPT'S OWN RUNTIME IDENTITY, so a re-entry of THIS
        # execution continues its own window and another execution does not take it
        # over: review 2026-09-27T16-41-41Z is right that an ordinal anybody receives
        # is not authority to write, and that HOST-8 excludes a duplicate manager
        # rather than a second execution inside one.
        # THE OWNERSHIP IS A CAPABILITY THIS ACT HOLDS, not a name it repeats.
        # Review 2026-09-27T17-01-18Z: passing the attempt identity as an execution
        # made every re-entry for that attempt compare equal, so a second call was
        # admitted while the first writer could still finish. What continues a window
        # now is presenting the object the opening admission answered -- and this
        # composition holds it for exactly as long as it is preparing.
        held = self._preparations.get(attempt_id)
        # W236087, owner 2026-09-30T09:50:56Z: NO PREPARATION WINDOW OVER
        # PRESERVED, OFFERED MATERIAL.
        #
        # A preparation window says a writer may be running inside these roots,
        # and `admit_preparation` refuses to open one once the output is sealed
        # and the cleanup has not completed -- because the worker's material
        # stands offered for inspection and a preparation is a WRITER inside it.
        # THAT REFUSAL IS RIGHT. What was wrong is that an ending RE-ENTRY asked
        # for the window at all: its seal, collect and intake are already
        # journalled, and what it has left -- the retention decisions, the
        # Authority pass and the cleanup authorization -- writes nothing in
        # those roots. Measured: a review provider timed out, intake sealed its
        # output, the cleanup axis ended `pending`, and the manager was refused
        # every tick for 104 seconds and 58 sweeps until an operator
        # interrupted it.
        #
        # SO THE ROOTS ARE REVALIDATED INSTEAD. `assignment_workspace` takes the
        # same revalidation path it already takes for a live task: it PROVES the
        # pair and refuses missing or replaced material rather than repairing
        # it, and it writes nothing. `mount` still composes a boundary and a
        # LAUNCH still admits its window, because a container really is a writer.
        # AND THE CALLER'S INTENT DECIDES, NOT THE STATE ALONE. Review
        # 2026-09-30T11:24:20Z: my first cut skipped the window whenever the
        # material was offered, for EVERY caller of this shared helper -- so a
        # launch, a task publication or a credential writer reaching this state
        # would have lost the protection instead of being refused by it. Only a
        # RE-ENTRY THAT WRITES NOTHING passes `writer=False`, and the skip
        # needs both that and the offered state. Every other caller keeps the
        # admission and keeps the refusal.
        offered = not writer and workspaces.material_is_offered(
            self.control, attempt_id)
        preparing = None if offered else workspaces.admit_preparation(
            self.control, attempt_id,
            f"preparing attempt {attempt_id}'s roots", attempt_id,
            holding=held)
        if preparing is not None:
            self._preparations[attempt_id] = preparing
        # AND THE WINDOW IS RELEASED WHEN THIS WRITER RETURNS. W285464 review
        # 2026-09-27T17-26-12Z: an unfinished window is held because somebody may
        # still be writing, and the one party that can say otherwise is the writer
        # itself -- so the composition that opened it closes it on its way out unless
        # the completion already did. A process that DIES mid-write runs no `finally`,
        # which is why that case stays held and is reported UNKNOWN.
        # NOTHING TO RELEASE WHEN NOTHING WAS ADMITTED. `_released` reads this
        # to close a window whose writer returned without completing; a
        # revalidated ending opened no window, so there is no window to close.
        self._releasing = None if preparing is None else (attempt_id, preparing)
        roots = workspaces.assignment_workspace(
            self.group, given["workspace_storage"], attempt_id,
            control=self.control,
            preparing=None if preparing is None else preparing.ordinal)
        if checkpoint:
            self.checkpoint("workspace")
        if self.stage is not None:
            # W285465: THE ACTING PREPARATION'S OWN CAPABILITY GOES TO THE STAGE OWNER,
            # which is the producer hop the consumer's fresh positive reaches. This
            # composition holds `preparing` because it just admitted the window; the stage
            # forwards it and the adoption entry decides.
            composed = self.stage.mount(self, stage, roots, preparing=preparing)
            return composed["roots"], composed["boundary"]
        return roots, source_boundary.compose_source_boundary(
            given["source_nomination"], roots, given["workspace_capacity"])

    def _reserve_preparation(self, stage, attempt_id):
        from baton_v12.worker_manager import mount_reservations, writer_trust, provider_home
        from baton_v12.job_manager import scheduler
        config = writer_trust.load(self.given["writer_trust"])
        if mount_reservations.policy(self.control) is None:
            reserved = {row["attempt"] for row in mount_reservations.records(self.control)}
            from baton_v12.worker_manager import attempts
            for previous in attempts.runtime_recovery_inventory(self.control):
                if previous["attempt_id"] != attempt_id and previous["attempt_id"] not in reserved and previous["token"] and not previous["token"]["returned"]:
                    writer_trust.unknown()
        mount_reservations.enable(self.control, dict(path=self.given["writer_trust"], digest=digest(config), instance=self.given["writer_instance"]))
        if self.stage is None:
            writer_trust.unknown()
        jobs = self.stage.deployment.jobs
        for old in mount_reservations.records(self.control):
            allocation = scheduler.allocation_of(jobs, old["attempt"])
            if allocation and allocation["allocation_state"] == "released":
                mount_reservations.release(self.control, old["attempt"], allocation)
        paths = [os.path.join(self.given[key], attempt_id) for key in ("workspace_storage", "launch_home")]
        paths.append(self.credential_home.volatile_root(attempt_id))
        selected = self._provider_delivery(stage)
        if selected:
            paths.append(str(provider_home.location(self.given["provider_home_root"], selected["home_identity"]) / "home"))
        from baton_v12.worker_manager import review_cycles
        binding = self.stage.deployment.binding_for(stage["job_id"])
        from baton_v12.job_manager.creation import run_scope_of
        line_id = review_cycles.line_identity(self.given["authority_uuid"], binding["job_work_id"], run_id=run_scope_of(jobs, stage["job_id"]))
        paths.append(os.path.join(review_cycles._storage(self.control), review_cycles.LINE_HOME, line_id, "checkout"))
        # 084L: the role this assignment runs under (`_given_for`), so a stage worker's review is a review here.
        if self._given_for(stage)["launch_role"] == "review":
            recovered_line = self.stage._published_checkpoint_line(stage)
            if recovered_line is not None:
                paths.append(recovered_line["line_path"])
            from baton_v12.job_manager import retained_verification
            recovery = retained_verification.handoff_of(jobs, stage["job_id"])
            if recovery is not None:
                producer = recovery["producer"]
                writer = review_cycles.writer_for_attempt(self.control, attempt_id=producer["attempt_id"], generation=producer["generation"])
                if writer is None:
                    writer_trust.unknown()
                paths.append(review_cycles.line_of(self.control, writer["line_id"])["line_path"])
        writer_trust.governed(config, self.given["writer_instance"], paths)
        mounts = [dict(source=str(path), target=None, writable=True) for path in paths]
        mount_reservations.reserve(self.control, attempt_id, mounts, phase="preparation")
        from types import SimpleNamespace
        adapter = SimpleNamespace(engine=self.given["engine"], run=self.engine, writer_instance=self.given["writer_instance"])
        adapter._local_option_regions = lambda name, options: OciAdapter._local_option_regions(adapter, name, options)
        writer_trust.Proof(adapter, config).observe(paths)

    def _prepared(self, stage, row, attempt_id):
        """Compose the assignment's material and start or reconcile its runtime.

        Every refusal here has one recorded ending at the caller, so nothing in
        it repairs, completes or works around material it cannot account for.

        THE LAUNCH DELIVERY IS PROVED BEFORE ANY BEARER IS TOUCHED. Credential
        recovery rereads and REGISTERS bearer bytes; a launch document that
        refused afterwards left those registrations live with nothing holding
        the delivery, and the next tick registered them again. Proving the
        launch first means the only thing a launch refusal can unwind is a
        launch.

        AND THE UNWIND COVERS THE START ITSELF. Re-review 2026-09-03T19:24:19Z
        [P1]: the cleanup `try` used to end before `request_runtime_start`, and
        the provider's answer is UNTRUSTED -- one equal to this attempt's own
        durable identity is registered live and then makes every §13 walk over
        a row containing that identity refuse. The manager could no longer read
        its own attempt, so nothing could be settled, recorded or reported, and
        the delivery stayed on the host. The delivery's owner stays live across
        every pre-start boundary that follows materialization, so the colliding
        value is released -- after its bytes are proved gone -- before any
        durable state is read again.
        """
        given = self._given_for(stage)
        from baton_v12.worker_manager import mount_reservations
        if mount_reservations.policy(self.control) and not given.get("writer_trust"):
            _refuse("this instance requires the pinned writer-trust profile before preparation")
        if given.get("writer_trust") is not None and attempt_runtime_of(self.control, attempt_id)["execution_runtime"] == "not-started":
            self._reserve_preparation(stage, attempt_id)
        roots, boundary = self._mounted(stage, attempt_id)
        # W71917: THE BOUNDARY IS COMPOSED BEFORE THE INPUT ROOT IS FROZEN,
        # and the order is the content. `compose_source_boundary` establishes
        # the empty mountpoint inside `inputs`, and `compose_input_root` closes
        # that directory read-only when it finishes -- so a boundary composed
        # afterwards would have nowhere to put the mountpoint, and a deployment
        # that created it later would be writing into evidence a claim was
        # already made against.
        #
        # IT ALSO PROVES THE WORKSPACE HERE, which is before anything exists to
        # undo: a workspace on a memory filesystem, or one whose storage cannot
        # currently meet the declared capacity, is a preparation refusal with
        # no container started rather than a worker discovering it halfway
        # through a turn.
        #
        # W103083 MOVED THAT COMPOSITION INTO `_mounted` ABOVE and changed
        # nothing about it: the bootstrap branch is the same call with the
        # same operands, and the ordering rule this comment states is kept by
        # allocating and composing before the two lines below rather than by
        # where the call is spelled.
        # W71917: AND THE OBJECT IT PROVED IS PINNED DURABLY, immediately.
        #
        # The composition above pins the source's (device, inode) IN MEMORY,
        # which is enough for this incarnation and nothing at all for the next
        # one: a restarted manager recomposes the boundary from configuration,
        # so the pre-start comparison would compare a fresh reading with
        # itself. Run7 review [P1] is exactly that hole -- a directory replaced
        # while the manager was down is re-nominated and accepted.
        #
        # WRITE-ONCE, AND AN EXACT REPEAT IS NOT A WRITE, so every later
        # incarnation reaching this line for the same attempt either re-observes
        # the same object or is refused here rather than silently re-pinning
        # the replacement over the evidence that would have caught it.
        pin_boundary_identity(
            self.control, attempt_id=attempt_id,
            source=(boundary.device, boundary.inode),
            # W71917 THIRD REVIEW [P1]: BOTH ROOTS. The source was pinned and
            # the workspace was not, so a real directory created at the
            # workspace's pathname was adopted with nothing to compare it
            # against -- and the workspace is the half this assignment's answer
            # is collected out of.
            workspace=(boundary.workspace_device, boundary.workspace_inode))
        self.checkpoint("boundary")
        assignment = _assignment_manifest(given, row, attempt_id,
                                          stage["offer_id"])
        manifest = self._input(roots, assignment, boundary, stage)
        self.checkpoint("input")
        retain_manifest(self.control, manifest, "inputManifest")
        self.checkpoint("manifest")
        # W285464, amended TOK-7: THE HOST DURABLY RECORDS THAT ITS PREPARATION
        # FINISHED, after the last governed writer on this path and before the task
        # is admitted. `_input` is that last writer -- it publishes the task and the
        # protocol pair and freezes the root -- so the account is written here, with
        # the objects a task is about to be started over named by `device:inode`.
        #
        # A RESTART REACHES THIS LINE THROUGH THE SAME PATH and writes the same
        # operands at the same identity, so it replays rather than recording a
        # second preparation.
        workspaces.record_preparation(
            self.control, attempt_id, roots,
            (TASK_DOCUMENT,) + ((self.workload_document_name,)
                                if self.judgment_document is not None else ())
            + ((HANDOFF_DOCUMENT,)
               if self._handoff_document(stage) is not None else ())
            + tuple(self._review_response_files(stage))
            + (("managed-verification.json",) if self._managed_verification_document(stage) is not None else ())
            + (("recovery-review.json",) if self._recovery_document(stage) is not None else ())
            + ((CORRECTION_DOCUMENT,) if self._correction_document(stage) is not None else ())
            + ((RESUME_DOCUMENT,) if self._resume_document(stage, compose=False) is not None else ())
            + ((PUBLICATION_DOCUMENT,)
               if self._publication_document(stage) is not None else ()))
        self.checkpoint("prepared")
        state = attempt_runtime_of(self.control, attempt_id)
        fresh = state["execution_runtime"] == "not-started"
        if given.get("provider_context") is not None:
            if self.stage is None:
                _refuse("required provider context lacks its stage owner")
            self.stage.prepare_context(self, stage)
        launched = self._launch_document(stage, state)
        self.checkpoint("launch")
        delivery = None
        adapter = None
        try:
            delivery, orphan = self._credential(attempt_id, state, roots, launched, starting=True, ceiling=self._ceiling(stage))
            self.checkpoint("credential")
            # W71917: RE-PROVED IMMEDIATELY BEFORE THE START, and this is the
            # gate the ruling asks for. Everything between composition and here
            # -- the input root, the retained manifest, the launch document,
            # the credential delivery -- takes time a host is free to change
            # things in, and the two paths this delivery rests on are the two
            # a change would be worst at. A source re-pointed at another tree
            # resolves to the same characters and a different inode; a
            # workspace replaced with a link or moved aside is no longer the
            # one this manager holds custody of. Both refuse here, with no
            # runtime started.
            #
            # A RESTART REACHES THIS LINE THROUGH THE SAME PATH, which is why
            # there is one gate rather than two: `assignment_workspace`
            # answered the adopted roots, the boundary was composed over them
            # again, and this proves the topology a second incarnation is about
            # to start over is the one it just proved.
            boundary = source_boundary.adopt_source_boundary(
                boundary, roots,
                # READ UNCONDITIONALLY. A caller that has a pinned identity and
                # does not pass it gets the weaker in-memory gate, which after a
                # restart compares a fresh reading with another fresh reading.
                pinned=boundary_identity_of(self.control, attempt_id))
            self.checkpoint("adopted-boundary")
            # W202663: the per-attempt disk-backed scratch travels with the
            # START path only -- identification and recovery adapters compose
            # exactly what they composed before.
            scratch = self._attempt_scratch(attempt_id)
            # 05J: NO START AND NO RESTART for an attempt the manager judged
            # over its temp space.
            self._temp_space_gate(attempt_id, "starting or restarting its runtime")
            if fresh:
                # 05J: THE WORKER'S DISK TMPDIR IS RESERVED BEFORE IT EXISTS.
                # A restart over a started runtime keeps the reservation that
                # runtime already holds; it neither re-reserves nor rewrites.
                try:
                    self._temp_space(attempt_id, scratch)
                except ContractRefusal as refusal:
                    raise self._verifier_refused(stage, refusal) from refusal
            adapter = self._adapter(
                roots, delivery, orphan, launched, boundary,
                scratch=scratch, stage=stage,
                attempt_id=attempt_id)
            if fresh:
                # W285464, amended TOK-7: NO LAUNCH WHILE A HOST WRITER COULD STILL
                # FINISH, AND NOT OVER A REPLACED RESOURCE. The gate asks the
                # journal three things -- is any preparation writer still able to
                # complete, did the preparation finish at all, and are the inputs
                # and workspace the very objects it completed over -- and refuses
                # before any container is created. A deadline is not cessation, so
                # nothing here infers an ending from elapsed time.
                workspaces.require_prepared(
                    self.control, attempt_id, roots,
                    f"starting attempt {attempt_id}'s runtime")
                if given.get("provider_context") is not None:
                    self.stage.revalidate_context(self, stage)
                # W275774: THE GOVERNED START. The workspace object this
                # assignment mounts is the resource its start contends for, so
                # the start is reserved against it, the container is bound before
                # any effect, and the activation is admitted at the last moment.
                # W275774 review 18:33:48Z [P1]: THE ARGUED IDENTITY AT THE START.
                #
                # Overlap exclusion is decided at ACQUISITION -- the only moment it
                # matters, because that is when one resource is or is not already held.
                # So the start passes the control store and gets the identity carrying
                # the containment argument, which also proves it EQUALS the pinned
                # object. The endings below deliberately keep the pinned form: by then
                # the workspace may legitimately be gone, and an identity that refused
                # for a missing path would silently skip an attempt whose token is still
                # held. Equal at acquisition, stable afterwards.
                # W275774, MEASURED DEFECT OF MY OWN, 2026-09-26 claim 279322: THE
                # CONTROL-BOUND FORM IS WRONG FOR THIS DEPLOYMENT.
                #
                # `governed_workspace_identity` re-derives the writable root as
                # `<configured storage>/<attempt>/workspace` and requires it to equal the
                # PINNED object. That holds for the plain layout and NOT for a private
                # line: `workspaces.adopted_persistent_line` composes roots whose
                # `workspace` IS THE LINE HOME, so the pin records that object and the
                # re-derived path names a different directory. The equality check then
                # refused every implementation start with
                # "the resource a start reserved is not the resource this act would name".
                #
                # Measured, not reasoned: `test_oci`'s context-mount cases and
                # `test_stage_execution` failed with exactly that refusal, and I had
                # previously reported those as pre-existing WIP -- which review 21:33:35Z
                # was right to refuse as an unattributed claim.
                #
                # AND THE REPAIR IS THE ROOT, NOT A DOWNGRADE. Review 22:07:51Z refused
                # my first correction -- pins-only governance here -- because it dropped
                # the acquisition overlap argument for ORDINARY starts as well, to fix a
                # layout mismatch that only a private line has. What this passes instead
                # is the root it is about to mount: the containment owner proves that root
                # sits in one of the two sibling arrangements this build supports, the
                # equality against the PINNED object is unchanged, and the domain is still
                # the durable one every ending here resolves through.
                # W285464 review 2026-09-27T17-37-14Z: THE CONDITION TRAVELS INTO
                # THE ACQUISITION. `require_prepared` above is the early refusal and
                # reads the OBJECTS, which needs a filesystem and therefore cannot
                # happen under a lock; this governance re-asks the journal-only half
                # inside `tokens.acquire`'s own `BEGIN IMMEDIATE`, so a conflict that
                # arrives between the two is refused by the acquisition rather than
                # slipping through the gap. Same domain, same journal, same G1
                # endings -- only the eligibility is added.
                execution = self._job_execution(stage)
                permission, permission_eligible = (None, None) if self.permission_policy is None else self.permission_policy(self.control, stage, execution)
                # W325959: AND THE BOUNDED LIFETIME, when a caller resolved one.
                # `acquire` refuses seconds beside a permission, so a deployment
                # supplying both is a composition error rather than a silent
                # preference -- and neither being supplied keeps today's default.
                seconds = None if self.lifetime_policy is None else self.lifetime_policy(self.control, stage, execution)
                # 05S: THE SCRATCH'S MOUNT IS PROVED BEFORE THE START IS
                # JOURNALLED. A verifier directory lost since its delivery is
                # then this preparation's failure, which the printed cancel
                # ends completely; a refusal after the journalled start leaves
                # an attempt `replace-run` holds on. `run_vector` proves it again.
                # rc.11 batch (owner option C): not for an integration attempt or
                # its preparation child, whose start the OCI plan refuses (05R).
                try:
                    if self.given.get("launch_role") != "integration":
                        _scratch_mount(scratch)
                except ContractRefusal as refusal:
                    raise self._verifier_refused(stage, refusal) from refusal
                answer = request_runtime_start(
                    self.control, adapter, attempt_id=attempt_id,
                    inputs=roots["inputs"],
                    serialize=self._home_start_guard(stage),
                    govern=workspaces.prepared_workspace_governance(
                        self.control, attempt_id,
                        mounted=roots["workspace"], permission=permission,
                        permission_eligible=permission_eligible, seconds=seconds))
            else:
                answer = reconcile_runtime(self.control, adapter,
                                           attempt_id=attempt_id)
        except (SourceRefusal, ContractRefusal) as refusal:
            from baton_v12.job_manager.account_pause import Held
            if not (isinstance(refusal, Held) and delivery is None and adapter is None):
                self._unwound(adapter, delivery, launched, fresh)
                # 05J: a start that refused before any runtime existed leaves no
                # writer, so what was delivered for it is reclaimed (guarded by
                # the recorded runtime state; a start still in flight keeps it).
                self._temp_space_settled(attempt_id)
            # Job 05U (round 5, A3): A HELD DELIVERY KEEPS ITS LAUNCH DOCUMENT. The hold is a wait and the SAME
            # attempt is asked again, so this is the state a crash between the "launch" and "credential"
            # checkpoints leaves: a launch delivery, no credential, a runtime `not-started`. The next pass adopts
            # it (`_adopted`). Unwinding it here would leave the attempt's surviving log room in the way of the
            # second authoring (06E: which now reuses that room). No credential was materialized to end.
            # (int-r47 merge, 05U x 05J: the held attempt also keeps its temp space for that same next pass.)
            raise
        self.checkpoint("runtime")
        return answer

    def _released(self):
        """Close this composition's preparation window if it opened one.

        Called from the caller's own `finally`, so the writer has returned by the time
        this runs. If the preparation COMPLETED, its completion already closed the
        window and this records nothing; otherwise the release says the writer ended
        without finishing, which is a different fact from either.
        """
        naming = getattr(self, "_releasing", None)
        if naming is None:
            return
        attempt_id, holding = naming
        self._releasing = None
        self._preparations.pop(attempt_id, None)
        if workspaces.preparation_completed(self.control, attempt_id) is not None:
            return
        workspaces.release_preparation(
            self.control, holding,
            f"the composition preparing attempt {attempt_id} returned without "
            f"recording a completion, so its writer has ended")

    def _unwound(self, adapter, delivery, launched, fresh):
        """End what THIS attempt's pre-start composition still holds.

        BEFORE A START IS THE WHOLE CONDITION, and re-review [P1] corrected
        what it used to be. Ownership was read as "did this invocation author
        it", which left a launch document published by a process that crashed
        before its credential, adopted by the next one and then stranded by an
        ordinary provider refusal -- present forever, with no runtime that
        could ever have mounted it. What decides is the state the manager
        already proved: `not-started` says no runtime received either
        delivery, so both are this composition's to end. After a start was
        requested neither is: a container may hold the mount, and removing a
        mount source out from under one is the act the credential contract
        calls worse than leaving it.

        AN OWNER THAT ALREADY DECIDED IS NOT SECOND-GUESSED, and re-review
        2026-09-03T22:20:58Z [P1] is why this comes first. `fresh` is the axis
        as it stood BEFORE the start was requested, so a start that reached the
        engine, CREATED a container and then reported failure arrived here
        still called fresh -- and this removed the very mounts that container
        holds. `OciAdapter._undelivered` had already asked the engine, seen the
        live runtime and left both roots `unresolved` on purpose; it said so
        only in refusal prose, so nothing here could tell. It keeps that answer
        now, and an adapter carrying one has settled both mounts by whatever
        rule its own evidence supports. There is nothing left here to end.

        TWO CONDITIONS THIS IS NOT, because both were tried and each broke a
        rule pinned above. The execution AXIS skips the settled-`uncertain`
        path, where nothing was established and a colliding bearer must still
        be released. The attached runtime IDENTITY cannot even be read on that
        same path, because the attempt row carries the very value §13 is
        refusing over -- the read that would decide is blocked by the condition
        this teardown exists to clear. Neither is a fact about who decided;
        the settlement is.

        `None` IS THE ORDINARY CASE and keeps `fresh` as the whole rule: a
        refusal raised before the adapter existed, or before `start` reached
        the settlement, is one where no runtime owner decided anything and the
        deliveries are this composition's as before.

        THE CREDENTIAL FIRST, because its teardown is what proves the bytes
        gone and only then releases the registered value -- which is what lets
        the caller read durable state again when the provider's answer
        collided with it.
        """
        if adapter is not None and adapter.settlement is not None:
            return
        if not fresh:
            return
        if delivery is not None:
            self.credential_home.tear_down(delivery)
        if launched is not None:
            launch.discard(launched.root)

    # -- W81857: the durable file exchange -----------------------------------
    #
    # THREE ENTRY POINTS AND ONE RECONSTRUCTION. Every pass rebuilds this
    # attempt's launch and exchange delivery from durable state -- nothing is
    # carried in a field, and the process that started the container has no
    # standing the next one lacks. That is the whole point of the transport:
    # the manager's lifetime is not the container's, so a restarted manager
    # reaches exactly the same delivery by rereading exactly the same files.

    def for_snapshot(self, jobs, control):
        from copy import copy
        result = copy(self)
        result.control = control
        result.execution_context = _snapshot_reader(self.execution_context, jobs)
        result.job_task = _snapshot_reader(self.job_task, jobs)
        return result

    def observed_exchange(self, stage):
        """This attempt's exchange, as an observation that never raises.

        THE PROJECTION READS THIS FOR EVERY STAGE ON EVERY TICK, which is why
        a refusal here is caught and reported rather than propagated. The
        acceptance requires a faulted stage to leave every other stage
        observable; an adoption refusal that escaped would make one damaged
        launch root stop the sweep from observing anything at all.

        WHAT COMES BACK IS SAFE. The category and the code and nothing else --
        a refusal's prose is composed from values this deployment read,
        including values a worker wrote, and the exchange's durable-evidence
        rule does not stop applying because the value is on its way to a
        status document.
        """
        try:
            launched = self._adopted(stage)
            if launched is None or launched.exchange is None:
                return None
            from baton_v12.worker_manager import model_attribution
            return model_attribution.observed_exchange(self.control, stage["attempt_id"], exchange.observation(launched.exchange))
        except ContractRefusal as refusal:
            return {"transport": exchange.EXCHANGE_TRANSPORT,
                    "sequence_id": None, "command": None, "receipt": None,
                    "states": [], "terminal": None, "foreign": [],
                    "state": "unreadable",
                    "unreadable": {"category": refusal.category,
                                   "code": refusal.code}}

    def refresh_runtime(self, stage, *, enforce=True):
        """Ask the ENGINE what this attempt's attached runtime is now.

        05J: `enforce` is the SERVING read's (the default): an attempt the
        manager measures over its temp space is stopped here. A recovery
        observation passes False and stays an observation.

        W85500. THE SERVING LOOP'S ONE RUNTIME READ, and until this existed
        there was none after the start. `request_runtime_start` attaches a
        runtime and records it; `_prepared` reconciles only while a stage
        still projects `claimed`; and `ending` reconciles only after an
        `answered` terminal -- which an exceptional stage never reaches,
        correctly, because it owes no act. So a worker that wrote a faulted
        terminal and exited was projected `running` for as long as anybody
        looked, while the engine independently reported the exact runtime
        exited.

        WHAT IT MAY NOT DO is the whole boundary. `reconcile_runtime` lists by
        the complete immutable assignment labels, observes the exact attached
        identity even when the listing is empty, and records the answer. It
        starts nothing. This composition gives it a NAMING-ONLY adapter: no
        credential is read, resolved or registered, no launch document is
        authored or adopted, no command is published, no provider is invoked,
        and no workspace material is written.

        NOTHING TO REFRESH IS AN ANSWER, not a refusal. An attempt that never
        requested a runtime has nothing for an engine to be asked about.
        A failed preparation with a start already requested is different: a
        lost reply can leave a real runtime unidentified, so that failure still
        owes read-only identification. `None` reports genuinely unasked cases.

        AND IT NEVER MANUFACTURES QUIESCENCE. What comes back is whatever the
        reconciliation recorded. A stopped container is `quiescent` on the
        RUNTIME axis and says nothing whatever about the worker's answer; the
        ending stays gated on a correlated `answered` terminal.
        """
        attempt_id = stage["attempt_id"]
        state = attempt_runtime_of(self.control, attempt_id)
        if state is None:
            return None
        # 05J round 7: THE MANAGER'S MEASUREMENT AND STOP COME FIRST AND
        # STAND ALONE. They run before this read validates a workspace or
        # asks the engine to reconcile anything, so a refusal from either
        # cannot prevent them; and a refusal of THEIRS is raised only after
        # the observation below was still made.
        enforcement = None
        if enforce:
            try:
                self._temp_space_enforced(attempt_id)
            except Exception as failed:     # 06M: whatever its class, raised only after the observation below
                enforcement = failed
            state = attempt_runtime_of(self.control, attempt_id)
        answered = self._refreshed_runtime(attempt_id, state)
        if enforce:
            # 09S: A LAUNCH THE WORKER REFUSED OVER THE MAIL BOUND is held by the stage owner (`mail_refusal`), from
            # this attempt's own exchange observation, on the serving read that already follows a faulted worker.
            refused = getattr(getattr(self, "stage", None), "mail_refusal", None)
            if refused is not None:
                refused(stage, self.observed_exchange(stage))
        if enforcement is not None:
            raise enforcement
        return answered

    def _refreshed_runtime(self, attempt_id, state):
        """The observation half of `refresh_runtime` (its text is there)."""
        if self.judgment_document is not None and self._unreturned_start(attempt_id, state):
            return self._resolved_start(attempt_id)
        unidentified_failure = (state["runtime_id"] is None
                                and state["execution_runtime"] == "start-requested"
                                and attempt_preparation_failure_of(self.control, attempt_id) is not None)
        if state["runtime_id"] is None and not unidentified_failure:
            return None
        # A RUNTIME ALREADY AT THE END OF ITS AXIS IS NOT ASKED ABOUT AGAIN.
        # The transition table names nothing after `destroyed`, so an engine
        # answer could only be refused by the recorder -- and every sweep after
        # a cleanup would become a refusal this pass then has to contain.
        if state["execution_runtime"] == "destroyed":
            return None
        # W61599: THE ENQUEUE, AND IT IS A SLOT ASSIGNMENT. This hook is the
        # serving loop's one runtime read: it already runs per tick, it is
        # serving-only, and an attempt with a live runtime is exactly the
        # attempt whose container may be publishing a count. What happens here
        # is an assignment into a single slot -- no file is read, no store is
        # written, no launch is adopted, and nothing below can block.
        self._enqueue_activity(attempt_id)
        if unidentified_failure:
            # A lost launch reply plus failed identification still owes observation.
            # The exceptional stage will not launch again; name its exact runtime
            # without reopening host preparation or clearing the recorded failure.
            adapter = self._naming(attempt_id)
            if adapter is None:
                return None
        else:
            roots = workspaces.assignment_workspace(
                self.group, self.given["workspace_storage"], attempt_id,
                control=self.control)
            # Observation carries no credential or launch delivery.
            adapter = self._adapter(roots, None, None, None,
                                    attempt_id=attempt_id)
        # THE ENGINE'S OWN FAILURES, NAMED BY THE DEPLOYMENT THAT OWNS THEM.
        # Review 2026-09-04T19:08:40Z [P1]: the manager caught `OSError` and
        # then caught `Exception`, so it was deciding what an engine failure
        # is on behalf of every deployment -- and turning everything else into
        # report data `serve` discards on the next tick.
        #
        # THESE TWO ARE ONE OPERATIONAL FACT AND TWO PYTHON TYPES. The runner
        # is `subprocess.run`: an invocation that could not be made at all --
        # a missing engine binary -- arrives as `OSError`, and one that hit
        # its deadline arrives as `TimeoutExpired`, which is not an `OSError`
        # and used to reach the blanket branch. Both mean the question could
        # not be put, and neither says anything about whether the container is
        # still there.
        #
        # A DEAD DAEMON IS NOT ONE OF THEM, and review 2026-09-04T21:52:30Z
        # measured that through this exact composition. The CLI runs perfectly
        # well and answers NON-ZERO, so `OciAdapter.list` refuses it `policy /
        # denied` and the manager reports that category and code. It is
        # contained per stage like any other refusal and it records nothing on
        # the runtime axis, so the accepted boundary holds -- but it is not
        # `uncertain / engine-unreachable`, and this comment used to say it
        # was. Telling an unreachable daemon apart from an ordinary policy or
        # integrity refusal needs a typed adapter failure that does not exist
        # yet; wrapping every OCI `ContractRefusal` instead would report a
        # mislabelled runtime or a hand-edited listing as an unreachable
        # engine, which is a different fact entirely.
        #
        # NOTHING WIDER. A defect in this composition is not an unreachable
        # engine and must not be dressed as one; it escapes, and the manager
        # lets it.
        try:
            reconcile_runtime(self.control, adapter, attempt_id=attempt_id)
        except (OSError, subprocess.TimeoutExpired) as unreachable:
            raise RefreshUnavailable(unreachable) from unreachable
        # THE RECORDED AXIS, READ BACK, and not the reconciliation's own
        # answer document. That document reports what this call OBSERVED, in
        # one of several shapes depending on which branch it took; what the
        # sweep reports is the durable runtime axis, which is the same fact
        # every other reader sees and the one a restart reaches too. Reading
        # it back also means this answer cannot disagree with the projection
        # taken a moment later in the same tick.
        recorded = attempt_runtime_of(self.control, attempt_id)["execution_runtime"]
        if recorded == "destroyed":
            # Job 04C: a runtime removed outside the manager can never mount
            # its slot again; the credential ends on the observation.
            self._credential_converged(attempt_id)
        return {"execution_runtime": recorded}

    def _unreturned_start(self, attempt_id, state):
        """06L round 3 (review r2 item 9): whether this attempt's start was
        submitted and names no container -- `start-requested` (or a legacy
        `uncertain`) with no runtime id and its start journalled: Docker may
        have started it (round 4: whether or not its return was recorded, and
        whatever failure was recorded beside it, so every such start of a
        judgment or an analysis is resolved by `_resolved_start` alone)."""
        if state["runtime_id"] is None and state["execution_runtime"] == "cancel-requested":
            # Round 5: an ID-less cancellation of a submitted start (the
            # adapter's or the reconciler's multi-match refusal on a fresh
            # start, a failed preparation, a restart) is resolved here too,
            # until Docker's confirmation is recorded.
            return attempts._unconfirmed_cancel(self.control, attempt_id)
        if state["runtime_id"] is not None or state["execution_runtime"] not in ("start-requested", "uncertain"):
            return False
        row = attempts._require_attempt(self.control, attempt_id)
        return self.control.operation_record(attempts._start_operation_id(row)) is not None

    def _resolved_start(self, attempt_id):
        """06L round 3 (owner): AN UNRETURNED START OF A JUDGMENT OR AN ANALYSIS
        IS RESOLVED FROM DOCKER before anything else is done with it, and is
        never started a second time. Its container is looked for by this
        attempt's exact labels: one found is attached (and the start's
        return recorded), so its execution drives it like any other. None
        found: Docker is asked about the start's deterministic container
        name, and only Docker's own "no such container" records that this
        start started nothing (`destroyed`, with the cause as its start
        failure), so the one funnel gives it up. Any other answer records
        nothing: the runtime may run, and the next refresh asks again."""
        from baton_v12.worker_manager import integration_retirement, oci
        adapter = self._naming(attempt_id)
        if adapter is None:
            return None
        row = attempts._require_attempt(self.control, attempt_id)
        start = attempts._start_operation_id(row)
        cancelled = row["execution_runtime"] == "cancel-requested"
        try:
            plan = attempts._identify(self.control, adapter, attempt_id)
            if plan["decision"] == "uncertain" and plan.get("known_identity") is None:
                name = oci._runtime_name(start)
                seen, _value, _why = attempts._observed(adapter, name, store=self.control, attempt_id=attempt_id)
                if seen != "absent":
                    return None             # present under our name without our labels, or unknown: nothing is recorded
                integration_retirement._record_nothing_started(
                    self.control, attempt_id, f"Docker reports no container named {name}; this start started nothing")
                attempts._record_start_returned(self.control, attempt_id, start)
                if attempts.attempt_start_failure_of(self.control, attempt_id) is None:
                    attempts._record_start_failure(self.control, attempt_id, {
                        "kind": "refusal", "category": "refused", "code": "precondition",
                        "message": f"its start started nothing: its start names no container and Docker reports no "
                                   f"container named {name}"})
            elif plan["decision"] == "cancel" or (cancelled and plan["decision"] == "attached"):
                # 06L round 4 (owner): MORE THAN ONE EXACT MATCH MEANS A RUNTIME
                # MAY STILL RUN. Every match is stopped through the engine, and
                # nothing is recorded -- so this attempt stays one that may run,
                # and no sibling's failure ends its judging -- until Docker shows
                # each of them stopped or gone. Only then is the ambiguity
                # recorded (cancelled, with the matches named as its start
                # failure, and Docker's confirmation journalled), so the one
                # funnel gives it up. Round 5: EVERY path that resolved several
                # matches into an ID-less `cancel-requested` (a fresh start's
                # refusal, a failed preparation) reaches this loop the same way,
                # and a single match left for such a cancellation is stopped
                # here too rather than attached: only the journalled
                # confirmation ends it (`attempts._unconfirmed_cancel`).
                matches = list(plan.get("runtimes") or []) if plan["decision"] == "cancel" else [plan["runtime_id"]]
                shown = []
                for runtime_id in matches:        # every match is ordered stopped, whatever another answered
                    try:
                        answered = adapter.stop({"runtime_id": runtime_id, "operation_id": f"ambiguous-start:{attempt_id}"})
                    except ContractRefusal:
                        answered = None
                    shown.append(type(answered) is dict and answered.get("state") in ("quiescent", "absent"))
                self._still_shown[attempt_id] = [one for one, stopped in zip(matches, shown) if not stopped]
                if not all(shown):
                    return None             # not all shown stopped yet: stopped and asked again at the next refresh
                if not cancelled:
                    attempts._reconciled(self.control, attempt_id, plan)
                attempts._record_start_returned(self.control, attempt_id, start)
                if attempts.attempt_start_failure_of(self.control, attempt_id) is None:
                    attempts._record_start_failure(self.control, attempt_id, {
                        "kind": "refusal", "category": "refused", "code": "precondition",
                        "message": f"its start is ambiguous: {len(matches)} containers carry its labels ({', '.join(matches)}); "
                                   f"each was stopped through the engine and Docker shows each stopped or gone"})
                attempts._record_ambiguous_stopped(self.control, attempt_id)
            else:
                attempts._reconciled(self.control, attempt_id, plan)
                if attempt_runtime_of(self.control, attempt_id)["runtime_id"] is not None:
                    attempts._record_start_returned(self.control, attempt_id, start)
        except (OSError, subprocess.TimeoutExpired) as unreachable:
            raise RefreshUnavailable(unreachable) from unreachable
        return {"execution_runtime": attempt_runtime_of(self.control, attempt_id)["execution_runtime"]}

    def _enqueue_activity(self, attempt_id):
        """Hand one attempt to the ingestion helper. NEVER raises at the sweep.

        W61599. WHAT TRAVELS is the attempt, this manager's own session for it,
        and the LOCAL event root -- a capability composed by this deployment
        rather than read from any document. The remaining identities the helper
        compares are derived by rule or read from the command this manager
        itself published, off this thread.

        THE ROOT IS COMPOSED, NOT ADOPTED, and `_naming` records the same rule
        for the same reason: `launch.adopt` authors and compares canonical
        bytes, which is a proof this diagnostic has no business performing and
        which the design explicitly forbids on this path. `launch.materialize`
        puts one attempt's delivery at `<launch_home>/<attempt_id>` and
        `ExchangeDelivery` derives both namespaces from it; a root that names
        nothing simply yields no document to read.

        A HELPER THAT IS ABSENT IS NOT A FAILURE. It is a deployment whose
        store already admitted one, and the optional count is then absent.
        """
        if self.activity is None:
            return
        try:
            root = os.path.join(self.given["launch_home"], attempt_id)
            self.activity({"attempt_id": attempt_id, "root": root,
                           "session": self._session_of(attempt_id)})
        except BaseException:                              # noqa: BLE001
            # A DIAGNOSTIC MAY NOT STOP THE SWEEP. This hook exists to observe
            # the serving loop, and an observation that could end a pass would
            # be the defect it was added to remove.
            return

    def command(self, stage, job):
        """Publish THE ONE command sequence into this attempt's exchange.

        THIS IS THE ACT THE WHOLE WORK EXISTS FOR. Before it the container is
        up and has been asked for nothing -- which is the state W81857
        reproduced and which every health and elapsed-time signal reports as
        indistinguishable from useful execution. After it the command is a
        durable file, and neither this process nor the manager that restarts
        after it is needed for the container to act on it.

        IT IS SAFE TO CALL TWICE AND THAT IS NOT AN ACCIDENT. The document is
        authored from the attempt alone, so two managers compose identical
        bytes under an identical derived name; the publisher adopts an
        identical existing command and refuses a different one rather than
        replacing a command the worker may already have receipted.
        """
        self._matches(stage, job)
        attempt_id = stage["attempt_id"]
        # 05J: no command (so no provider turn) for a failed temp space.
        self._temp_space_gate(attempt_id, "publishing its command", stage=stage)
        launched = self._adopted(stage)
        if launched is None or launched.exchange is None:
            _refuse(f"attempt {attempt_id!r} has no exchange delivery to "
                    f"publish a command into; a command nothing mounts is a "
                    f"file no container will ever read",
                    category="refused", code="precondition")
        published = exchange.publish_command(
            launched.exchange,
            exchange.command_document(session=self._session_of(attempt_id),
                                      attempt_id=attempt_id))
        # THE HOST PATH STAYS HERE. What the control plane reports is whether
        # this call published the sequence and which command it is; where this
        # deployment keeps its launch home is a fact about the machine and not
        # about the stage, and a sweep report is read by whoever is watching
        # the service rather than by whoever provisioned it.
        return {"published": published["published"],
                "command_digest": published["command_digest"]}

    @_temp_space_ending
    def cancel_attempt(self, *, attempt_id, reason):
        """Stop an attempt that is STILL EXECUTING, through the accepted path.

        W236087, review 2026-09-22T07:03:13Z R2a. A bounded owner supervisor
        that reaches its deadline with a provider turn still running has
        nothing to drive: closing its admission gate stops the NEXT runtime and
        the ordinary ending path has nothing to finish while this one waits. So
        the runtime kept going and the run reported `held` with a container
        alive. Stopping it is the DEPLOYMENT's act, because the port, the agent
        and the adapter are this composition's -- an orchestrator that rebuilt
        them from this module's private state would be a second controller over
        one security boundary.

        `attempts.request_cancellation` IS the act, unchanged: it fences the
        exact participant and generation at the Authority FIRST and only then
        orders quiescence, because a runtime stopped before the fence is a
        worker torn out from under an assignment the authority still believes
        is executing. Nothing here re-implements any part of it.

        THE ADAPTER IS THE IDENTIFY/OBSERVE ONE. `reconcile` already builds it
        exactly this way for an attempt it did not start in this process, and
        `OciAdapter.stop` reads only the runtime id and the operation id out of
        its request -- no credential delivery, no launch document and no orphan
        belong to a stop, and composing them here would be inventing operands
        for an act that has none.

        ITS RETURN IS NOT ABSENCE, and the caller is owed that plainly: this
        answers what was ORDERED. Positive exclusion arrives through the
        ordinary ending and `intake.cleanup_of`, which is where the supervisor
        keeps looking.
        """
        boundaries.identity(attempt_id, "a runtime attempt id")
        roots = workspaces.assignment_workspace(
            self.group, self.given["workspace_storage"], attempt_id,
            control=self.control)
        return attempts.request_cancellation(
            self.control, self.port, _UncooperativeAgent(self.given),
            self._adapter(roots, None, None, None, attempt_id=attempt_id),
            attempt_id=attempt_id, reason=reason)

    @_temp_space_ending
    def fence_unstarted_attempt(self, stage, *, reason):
        """W383215: fence a CLAIMED attempt whose runtime never started.

        The two preparation acts the launch performs first -- the attempt
        record and the activation against the claimed offer's own assignment
        -- are performed or replayed here exactly as `launch` performs them,
        and then `intake.fence_pre_attach_abandonment` ends the assignment at
        the Authority. No credential is materialized, no workspace prepared,
        no runtime started. The answer is the fence, which for an attempt
        that has no runtime is also the end of what could execute.
        """
        boundaries.identity(stage["attempt_id"], "a runtime attempt id")
        row = self._claim(stage)
        attempt_id = stage["attempt_id"]
        if attempt_runtime_of(self.control, attempt_id) is None:
            given = self._given_for(stage)
            record_attempt(
                self.control, attempt_id=attempt_id,
                adapter_name=given["adapter_name"],
                adapter_digest=given["adapter_digest"],
                profile_digest=given["profile_digest"],
                input_digest=given["input_manifest"]["manifest_digest"],
                policy_digest=given["policy_digest"],
                image_digest=given["image_digest"],
                toolchain_digest=given["input_manifest"]["toolchain_digest"])
        activate_assignment(self.control, self.port, attempt_id=attempt_id,
                            expect=_assignment(row))
        return fence_pre_attach_abandonment(self.control, self.port,
                                            attempt_id=attempt_id,
                                            reason=reason)

    def retire_ceased_writer(self, stage):
        """Work 03U: the runtime owner retires a ceased started attempt's writer."""
        from baton_v12.worker_manager import review_cycles
        boundaries.identity(stage["attempt_id"], "a runtime attempt id")
        disposition = attempt_runtime_of(self.control, stage["attempt_id"]) and \
            review_cycles._attempt(self.control, stage["attempt_id"])["worker_disposition"]
        if self.stage.cancelled_unable(stage, disposition):
            _refuse(f"attempt {stage['attempt_id']!r} is the cancellation's held unable attempt; "
                    f"its writer is retired by the held-unable cancellation", category="refused", code="precondition")
        return review_cycles.retire_ceased_writer(self.control, attempt_id=stage["attempt_id"])

    def _assignment_ended(self, expect):
        """Work 03Q: POSITIVE evidence that this exact assignment generation ended.

        Only the Authority's own projection counts: a later generation was
        minted for the Work (`generation_counter` past it) or the generation is
        recorded fenced. An absent live assignment, a live one, a malformed
        member or a failed read is uncertain and answers False (fence instead).
        """
        projection = self.port.project_work(expect["work_ref"]["work_id"])
        if not isinstance(projection, dict):
            return False
        generation = expect["generation"]
        counter, fenced = projection.get("generation_counter"), projection.get("fenced_generations")
        if type(generation) is not int:
            return False
        if type(counter) is int and counter > generation:
            return True
        return isinstance(fenced, (list, tuple)) and generation in fenced

    @_temp_space_ending
    def settle_prelaunch_custody(self, stage, *, reason):
        """Work 03Q: end a never-started attempt of a cancelled Run through its owners.

        Its review attachment is released first (the fenced settlement refuses
        an attempt holding one). A fenced attempt then finishes through
        `settle_fenced_unstarted`. A not-started attempt whose exact
        assignment the Authority does not POSITIVELY show ended is fenced first
        (`fence_unstarted_attempt`), so the Authority ends it; only one whose
        generation the Authority shows superseded or fenced is finished by the
        runtime owner alone (`_assignment_ended`).
        """
        from baton_v12.worker_manager import intake
        boundaries.identity(stage["attempt_id"], "a runtime attempt id")
        attempt_id = stage["attempt_id"]
        runtime = attempt_runtime_of(self.control, attempt_id)
        if runtime is None:
            _refuse(f"attempt {attempt_id!r} has no runtime record", category="refused", code="precondition")
        expect = runtime["assignment"]
        released = intake.release_prelaunch_review(self.control, attempt_id=attempt_id) \
            if runtime["cleanup"] == "pending" else None
        if runtime["execution_runtime"] == "not-started":
            if self._assignment_ended(expect):
                finished = intake.finish_prelaunch_unfenced(self.control, attempt_id=attempt_id)
                self._credential_converged(attempt_id)
                return dict(released=released, finished=finished)
            # Absent, live or unreadable: uncertain, so the Authority fences it.
            self.fence_unstarted_attempt(stage, reason=reason)
        settled = intake.settle_fenced_unstarted(self.control, self.port, attempt_id=attempt_id)
        self._credential_converged(attempt_id)
        return dict(released=released, settled=settled)

    def refence_unstarted_attempt(self, stage):
        """05S: carry this attempt's ALREADY DECLARED pre-attach fence to the
        Authority again (`intake.replay_pre_attach_fence`), or None when it
        declared none. The resumed half of `fence_unstarted_attempt` after a
        crash between the declaration and the Authority's answer."""
        from baton_v12.worker_manager import intake
        boundaries.identity(stage["attempt_id"], "a runtime attempt id")
        return intake.replay_pre_attach_fence(self.control, self.port, attempt_id=stage["attempt_id"])

    @_temp_space_ending
    def settle_unstarted_attempt(self, stage):
        """Work 030: finish a pre-attach fence's ending through its owner."""
        from baton_v12.worker_manager import intake
        boundaries.identity(stage["attempt_id"], "a runtime attempt id")
        settled = intake.settle_fenced_unstarted(self.control, self.port, attempt_id=stage["attempt_id"])
        self._credential_converged(stage["attempt_id"])
        return settled

    def clean_up_cancelled(self, stage, *, reason, keep_gate=None):
        """06A (owner rule, review r1): A FENCED ATTEMPT'S CLEANUP FOLLOWS DOCKER'S ANSWER.

        Asked on every tick until it answers `released`, whatever was recorded
        before: Docker is asked which containers carry this attempt's labels.
        Docker not answering is `pending` (asked again next tick). A container
        listed is stopped and removed by its id (its custody settled through
        the stopped-runtime owner); none listed is the proof the runtime is
        gone, so the attempt's custody is settled (`destroyed` and the start
        failure recorded for a start that named no runtime, as 06L's reconciler
        records them) and its lane and token are given back. The Authority's
        lease ends before anything is removed: every removal owner below fences it at the Authority
        first (`abandon_attempt` replays the cancellation's fence; the
        failed-start ending refuses a live lease, which the cancellation pass
        fences). No recorded step (destroyed, an order, a membership) skips
        any of this; records only say what Docker answered.

        Answers None for an attempt that never asked Docker for anything
        (`not-started`): the pre-attach fence and its settlement own it.

        A HELD-UNABLE ATTEMPT (`stage.cancelled_unable`): 03U's retirement settles
        its custody, with its own safety checks. Docker is still
        asked: a running container listed is stopped by its id, and the answer
        is `released` only once that owner has settled the custody and given
        the token back; nothing here settles or removes in its place."""
        from baton_v12.worker_manager import integration_retirement
        attempt_id = boundaries.identity(stage["attempt_id"], "a runtime attempt id")
        state = attempt_runtime_of(self.control, attempt_id)
        if state is None or state["execution_runtime"] == "not-started":
            return None
        row = attempts._require_attempt(self.control, attempt_id)
        look = ["docker", "ps", "--all", "--filter", "label=baton.v12.runtime_attempt_id=" + attempt_id]
        if state["runtime_id"] is None and self.control.operation_record(attempts._start_operation_id(row)) is None:
            # NO START WAS EVER JOURNALLED (it is journalled before Docker is asked), so no
            # container can exist: released once the pre-start owners settled its custody,
            # None (theirs, nothing to ask Docker) until then.
            held = next((one["token"] for one in attempts.runtime_recovery_inventory(self.control)
                         if one["attempt_id"] == attempt_id), None)
            if state["cleanup"] in ("retained", "complete") and not (held and not held["returned"]):
                return {"attempt_id": attempt_id, "state": "released", "inspect": None, "acted": False}
            return None

        acted = []

        def answer(what, why=None, **more):
            return dict({"attempt_id": attempt_id, "state": what, "inspect": None if what == "released" else look},
                        **({} if why is None else {"why": why}), **more)

        adapter = self._naming(attempt_id)
        if adapter is None:
            return answer("pending", "no adapter can be composed to ask Docker about it yet")

        def listed():
            return [one["runtime_id"] for one in adapter.list({"labels": attempts._runtime_labels(row)})]

        def token():
            return next((one["token"] for one in attempts.runtime_recovery_inventory(self.control)
                         if one["attempt_id"] == attempt_id), None)

        def activation_answered():
            # A START WHOSE REPLY WAS LOST leaves its token's activation admitted and
            # unanswered. Docker answered for that container (listed, or listing nothing
            # under its labels), so the activation is settled `started` -- the strict
            # answer, whose release still needs the runtime's proven absence.
            held = token()
            if held and held["activating"] and held["container"] is not None and not held["returned"]:
                tokens.settle_activation(self.control, held, container=held["container"], started=True)
        from baton_v12.worker_manager import frozen_output_of
        frozen = frozen_output_of(self.control, attempt_id)
        unable = getattr(getattr(self, "stage", None), "cancelled_unable", None)
        if frozen is not None and unable is not None and unable(stage, frozen["disposition"]):
            try:
                for runtime_id in listed():
                    if attempts._observed(adapter, runtime_id)[0] == "running":
                        adapter.stop({"runtime_id": runtime_id, "operation_id": "cancel-cleanup:" + attempt_id})
                found = listed()
            except (ContractRefusal, OSError, subprocess.TimeoutExpired) as refused:
                return answer("pending", f"Docker has not answered for it yet ({refused})")
            current, held = attempt_runtime_of(self.control, attempt_id), token()
            if found or current["cleanup"] not in ("retained", "complete") or (held and not held["returned"]):
                return answer("pending", "its held-unable retirement settles its custody (03U)", deferred=True)
            return answer("released", acted=False)
        try:
            found = listed()
            if found:
                if state["runtime_id"] is None and len(found) == 1:
                    # THE LABELLED CONTAINER IS THIS ATTEMPT'S RUNTIME (06L): attached by the
                    # reconciler, and the start's return recorded, so its owner can settle it.
                    reconcile_runtime(self.control, adapter, attempt_id=attempt_id)
                current = attempt_runtime_of(self.control, attempt_id)
                if current["runtime_id"] is not None and not attempts.start_submission_returned(self.control, row):
                    attempts._record_start_returned(self.control, attempt_id, attempts._start_operation_id(row))
                activation_answered()
                if current["runtime_id"] in found and current["cleanup"] in ("pending", "blocked-on-intake"):
                    self._removed_cancelled(stage, attempt_id, adapter)
                    acted.append("removed")
                for runtime_id in found:
                    if runtime_id != current["runtime_id"]:
                        # ANOTHER CONTAINER UNDER THESE LABELS (an ambiguous start): stopped, then removed by its id.
                        adapter.stop({"runtime_id": runtime_id, "operation_id": "cancel-cleanup:" + attempt_id})
                        adapter.remove_stopped_writer(runtime_id)
                        acted.append("removed")
                found = listed()
                if found:
                    return answer("pending", f"Docker still lists container {', '.join(found)} under its labels")
            # DOCKER LISTS NOTHING UNDER THIS ATTEMPT'S LABELS: its runtime is gone.
            activation_answered()
            current = attempt_runtime_of(self.control, attempt_id)
            if current["execution_runtime"] != "destroyed":
                acted.append("recorded-absent")
                bound = token()
                if current["runtime_id"] is None and bound and bound["container"] is not None:
                    # ITS TOKEN BOUND A CONTAINER, which Docker no longer lists: that container is
                    # this attempt's runtime, attached and recorded `destroyed` on Docker's answer.
                    attempts._settled(self.control, attempts._require_attempt(self.control, attempt_id), bound["container"],
                                      "destroyed", "Docker lists no container under this cancelled attempt's labels")
                elif current["runtime_id"] is None:
                    integration_retirement._record_nothing_started(
                        self.control, attempt_id, "Docker lists no container labelled for this cancelled attempt")
                else:
                    integration_retirement._record_absent(self.control, attempt_id, current["runtime_id"])
            if not attempts.start_submission_returned(self.control, row):
                attempts._record_start_returned(self.control, attempt_id, attempts._start_operation_id(row))
            current, held = attempt_runtime_of(self.control, attempt_id), token()
            # THE CUSTODY, AND THE TOKEN WITH IT: a settled ending whose token is still held
            # (its activation was answered only now) is replayed, and the replay gives it back.
            if current["cleanup"] in ("pending", "blocked-on-intake") or (held and not held["returned"]):
                acted.append("settled")
                if current["runtime_id"] is None:
                    if attempts.attempt_start_failure_of(self.control, attempt_id) is None:
                        attempts._record_start_failure(self.control, attempt_id, {
                            "kind": "refusal", "category": "refused", "code": "precondition",
                            "message": "its Run was cancelled and Docker lists no container labelled for it"})
                    intake.authorize_failed_start_cleanup(
                        self.control, self.port, adapter, attempt_id=attempt_id,
                        retention_policy_digest=self.given["retention_policy_digest"])
                else:
                    self._removed_cancelled(stage, attempt_id, adapter)
            held = token()
            if (held and not held["returned"] and held["container"] is None and held.get("launch") is not None
                    and attempt_runtime_of(self.control, attempt_id)["cleanup"] in ("retained", "complete")):
                # 06A (D2): A JOURNALLED LAUNCH THAT NEVER BOUND A CONTAINER is concluded by
                # Docker's answer: the label query for this attempt listed nothing (above), so
                # its unbound workspace token is returned on exactly that evidence.
                current_token = tokens.token_of(self.control, held["domain"], held["generation"])
                tokens.returned(self.control, current_token, reclaiming=True, cessation={
                    "domain": held["domain"], "generation": held["generation"], "launch": held["launch"],
                    "container": None, "stopped": True, "helpers": [],
                    "absent": {"attempt_id": attempt_id, "listed": []}})
                acted.append("token-returned")
            self._credential_converged(attempt_id)
        except (ContractRefusal, OSError, subprocess.TimeoutExpired) as refused:
            return answer("pending", f"Docker has not answered for it yet, or its cleanup was refused ({refused})")
        current = attempt_runtime_of(self.control, attempt_id)
        if current["cleanup"] not in ("retained", "complete"):
            return answer("pending", "its custody is not settled yet")
        held = token()
        if held and not held["returned"]:
            return answer("pending", f"its workspace token generation {held['generation']} is not given back yet")
        # 09S: THE CANCELLATION'S FENCE INSTALLED `runtime-quiescence` and an attempt that never reached its ending
        # (a worker that faulted -- a launch refused over the mail bound, say) has no ending to carry its absence
        # proof across. Its runtime is now positively gone and its custody settled by the owner settlement above, so
        # that settlement's proof is carried here (`discharge_settled_quiescence_gate`), while the Work is held by
        # exactly this attempt's gate; `job replace-run` is then admitted as for any cancelled Run. KEEP_GATE, asked
        # only now (the runtime is gone), is the caller's own answer that the gate is still another owner's: a managed
        # apply whose target carries its publication is concluded by its own recovery (06A H3), whose fenced hand-off
        # needs the original gate.
        fixed = current["assignment"]
        if (fixed is not None and current["runtime_id"] is not None and current["execution_runtime"] == "destroyed"
                and not (keep_gate is not None and keep_gate()) and intake._holds_quiescence_gate(self.port.project_work(fixed["work_ref"]["work_id"]), fixed)):
            try:
                if intake.discharge_settled_quiescence_gate(self.control, self.port, attempt_id=attempt_id) is not None:
                    acted.append("gate-discharged")
            except ContractRefusal as refused:
                return answer("pending", f"its runtime-quiescence gate is not discharged yet ({refused})")
        return answer("released", acted=bool(acted))

    def _removed_cancelled(self, stage, attempt_id, adapter):
        """06A: THE ONE REMOVAL OWNER for a cancelled attempt's attached runtime.

        Docker is asked about the exact container: one still running is
        stopped (the cancellation's fence has ended its lease), and the stopped
        or already-absent container is then retired by its id through the
        stopped-runtime owner (`settle_ended_attempt(retire_stopped=True)`),
        which removes it, proves its absence and settles its custody retained
        (every output byte kept), giving its lane and token back. A replay
        answers what was committed."""
        runtime_id = attempt_runtime_of(self.control, attempt_id)["runtime_id"]
        if attempts._observed(adapter, runtime_id)[0] == "running":
            adapter.stop({"runtime_id": runtime_id, "operation_id": "cancel-cleanup:" + attempt_id})
        if attempt_runtime_of(self.control, attempt_id)["execution_runtime"] not in ("quiescent", "destroyed"):
            reconcile_runtime(self.control, adapter, attempt_id=attempt_id)      # the record says what Docker answers now
        self.settle_ended_attempt(stage=dict(stage), retire_stopped=True)

    def recover_failed_input(self, *, stage, selection, failure, authorization, profile, retention_policy_digest,
                             stage_class):
        from baton_v12.worker_manager import implementation_recovery
        attempt = stage['attempt_id']
        roots = workspaces.settlement_roots(self.control, attempt)
        try:
            adapter = self._retained_ending_adapter(stage, attempt, roots, self._adopted(stage))
            return implementation_recovery.prepare(self.control, selection=selection, failure=failure,
                authorization=authorization, profile=profile, adapter=adapter, retention_policy_digest=retention_policy_digest,
                stage_class=stage_class)
        finally:
            self._released()
            workspaces.release_adopted_workspace(roots)

    def _reconcile_stale_runtime(self, stage, attempt):
        """Owner ruling 2026-12-07: settlement checks the EXACT container first.

        An owner `docker stop`, `kill` or removal while this manager was down
        leaves the durable record saying `running`. Before the settlement gates
        read that record, the ENGINE is asked what the exact attached runtime
        is now and the record is reconciled -- observation only: nothing here
        stops, starts or removes anything. A container the engine still reports
        running, or one it cannot describe, holds with the actionable fact and
        the reservation intact.
        """
        state = attempt_runtime_of(self.control, attempt)
        if (state is None or state["runtime_id"] is None
                or state["execution_runtime"] not in ("running", "uncertain")):
            # 05J: A NEVER-STARTED OR ALREADY-STOPPED ATTEMPT has no writer,
            # so its temp space is reclaimed here too; one whose start may
            # still be in flight keeps it.
            if state is not None and state["runtime_id"] is None \
                    and state["execution_runtime"] in ("not-started", "cancel-requested", "destroyed"):
                # The owner-approved exit: a never-started attempt whose
                # reservation no allocation ends is fenced and settled by
                # the existing pre-attachment acts, then released. It is
                # never released on a missing runtime id alone.
                #
                # 05S (review r5 finding 3): `cancel-requested` and a
                # runtime-less `destroyed` are the states a crash inside that
                # exit leaves, so they RE-ENTER it rather than fall through;
                # and A REFUSAL IS SURFACED, not swallowed: the settlement
                # that asked is told the reservation is still held, why, and
                # that no command ends it (the manager repeats the recovery).
                self.recover_unstarted_temp_space(stage, reason="stale recovery of a never-started attempt")
            elif state is None or state["execution_runtime"] in ("quiescent", "destroyed"):
                self._temp_space_settled(attempt)
            return
        try:
            # 05J: OBSERVATION ONLY, as this method promises: no temp-space
            # stop is ordered from a stale reconciliation.
            self.refresh_runtime(stage, enforce=False)
        except ContractRefusal as failure:
            raise ContractRefusal(
                "refused", "precondition",
                f"settlement cannot reconcile runtime {state['runtime_id']!r}: the record "
                f"says {state['execution_runtime']!r} and the engine could not answer "
                f"({failure.message}); verify the engine is serving and what that exact "
                f"container is, then retry this exact settlement -- the reservation is kept")
        refreshed = attempt_runtime_of(self.control, attempt)["execution_runtime"]
        if refreshed == "running":
            raise ContractRefusal(
                "refused", "precondition",
                f"settlement found runtime {state['runtime_id']!r} still running; "
                f"settlement is not a way to stop work -- take MANUAL control, stop or "
                f"kill the exact container through the engine (docker stop "
                f"{state['runtime_id']}), then retry this exact settlement")
        if refreshed not in ("quiescent", "destroyed"):
            raise ContractRefusal(
                "refused", "precondition",
                f"settlement cannot reconcile runtime {state['runtime_id']!r}: the "
                f"record said {state['execution_runtime']!r} and the engine now answers "
                f"{refreshed!r}; verify the engine is serving and what that exact "
                f"container is, then retry this exact settlement -- the reservation is kept")
        # 05J: recovery reclaims the stopped writer's temp space too, after
        # its final measurement.
        self._temp_space_settled(attempt)

    @_temp_space_ending
    def settle_ended_attempt(self, *, stage, retire_stopped=False):
        """Recover this worker's original mounts; preserve all exchange/output bytes."""
        attempt = stage["attempt_id"]
        if retire_stopped:
            self._reconcile_stale_runtime(stage, attempt)
        launched = self._adopted(stage)
        roots = workspaces.settlement_roots(self.control, attempt) if retire_stopped else self._mounted(stage, attempt, checkpoint=False, writer=False)[0]
        try:
            orphan = credentials.OrphanTeardown(attempt, homes=[self.credential_home]) if retire_stopped and self.given["credential_resolution"] else None
            adapter = self._adapter(roots, None, orphan, launched, stage=stage, attempt_id=attempt)
            if retire_stopped and launched is not None and getattr(launched, "exchange", None) is not None:
                intake.retain_removal_terminal(self.control, attempt_id=attempt, observation=exchange.observation(launched.exchange))
            settled = intake.settle_ended_attempt(self.control, adapter, attempt_id=attempt, retire_stopped=retire_stopped)
            _settle_session(self.control, attempt)
            self._captured_turn(attempt)
            # Job 04C: THE CREDENTIAL ENDS WITH THE SETTLEMENT, on both branches.
            # The non-retiring branch settles a runtime already proved destroyed
            # and composed no credential ending, so owner Start and a cancelled
            # review's retirement left the slot (possibly a refresh-capable
            # login) and a `live` lifecycle record for good. The runtime is
            # positively absent here, so nothing can hold the mount; the
            # removal is unlink-and-prove and idempotent on every replay.
            self.credential_home.tear_down_orphan(attempt)
            return settled
        finally:
            self._released()
            workspaces.release_adopted_workspace(roots)

    def _captured_turn(self, attempt_id):
        """06R (DESIGN FILE-3/FILE-4): after this ending Docker has answered
        the runtime gone, so the turn's files become Baton's commit."""
        from tools import stage_execution
        profile = getattr(getattr(self.stage, "deployment", None), "profile", None)
        if profile is not None:
            stage_execution.capture_stopped_turn(
                self.control, profile, attempt_id,
                message="Files of a stopped turn retained by settlement")

    @_temp_space_ending
    def abandon_attempt(self, *, attempt_id, reason, stage, seconds=None,
                        reclaim=None):
        """The fourth ending, and THE ADOPTION WINDOW IT OPENS IS CLOSED BY
        THIS CALL, WHATEVER THE ENDING.

        W385695 (review 2026-11-24T01-52-00Z C4). A first abandonment's
        settlement closes the window `_abandon_attempt_over` opens on the
        attempt's roots. An exact REPLAY returns the committed answer before
        any settlement runs, and a call cut by a fault never reaches one --
        and either left the window standing, which holds the stopped
        execution `quiescence-unknown` for every later reader although no
        writer is left. The call returning IS that in-process writer's
        cessation, so the window is released here. The release is idempotent
        over a window the settlement already closed and does nothing for
        roots that carry no admission.
        """
        opened = []
        try:
            answered = self._abandon_attempt_over(
                opened, attempt_id=attempt_id, reason=reason, stage=stage,
                seconds=seconds, reclaim=reclaim)
            _settle_session(self.control, attempt_id)
            self._credential_converged(attempt_id)
            self._captured_turn(attempt_id)
            return answered
        finally:
            for roots in opened:
                workspaces.release_adopted_workspace(roots)

    def _abandon_attempt_over(self, opened, *, attempt_id, reason, stage,
                              seconds=None, reclaim=None):
        """W247941: the manager's FOURTH ending, reachable by its owner.

        THE COMPOSITION OWNS THIS AND AN ORCHESTRATOR CANNOT.
        `intake.abandon_attempt` needs the Authority port, a per-attempt
        adapter carrying the deliveries the START created, and the custody
        capability -- all three this composition's. A supervisor that rebuilt
        them from this module's private state would be a second controller over
        one security boundary, which is the rule `cancel_attempt` records.

        AND IT IS A DECLARATION, NOT AN OBSERVATION. `reason` is the caller's
        own account of why the attempt is over; nothing here reads a clock,
        counts a retry or measures silence. Calling the operation IS the
        declaration, so a caller that has not decided must not call this.

        REPLAY IS THE CORE'S. `intake.abandon_attempt` commits or replays its
        own intent before any external call and owns every eligibility check.
        This composes operands and nothing else -- it does not read a discharge
        or a cleanup to decide what to do, and it never synthesises an
        operation result.
        """
        boundaries.identity(attempt_id, "a runtime attempt id")
        reason = boundaries.text(reason, "an abandonment reason")
        # THE TYPE ANSWERS FIRST, AND THE REFUSAL TOUCHES NOTHING. A refusal
        # that formats with `(stage or {}).get(...)` raises `AttributeError`
        # on a string, a list or an int -- a refusal that crashes is not one.
        if type(stage) is not dict:
            # `integrity`/`schema` is the closed pair for a malformed
            # document; `refused`/`schema` is not one, and this build asserts
            # on an unclosed pairing rather than raising the refusal.
            _refuse(f"an abandonment takes the attempt's own stage document; "
                    f"this is a {type(stage).__name__}",
                    category="integrity", code="schema")
        if stage.get("attempt_id") != attempt_id:
            _refuse(f"an abandonment names the stage of attempt "
                    f"{attempt_id!r} and this one names "
                    f"{stage.get('attempt_id')!r}; the durable context is "
                    f"recovered from the attempt's own stage or this refuses "
                    f"before any effect",
                    category="refused", code="precondition")
        state = attempt_runtime_of(self.control, attempt_id)
        if state["runtime_id"] is None:
            _refuse(f"attempt {attempt_id!r} has no attached runtime; "
                    f"abandonment ends an attempt whose runtime STARTED and "
                    f"whose worker then never answered, and there is nothing "
                    f"here to end", category="refused", code="precondition")
        # ADOPTION DECIDES WHICH ROOT RECOVERY IS EVEN LEGAL, so it happens
        # first. `launch.adopt` answers None ONLY when the launch root does not
        # exist -- every other condition refuses -- so None means there is no
        # launch material, and a stage composition has nothing to answer about.
        launched = self._adopted(stage)
        if launched is not None and self.stage is not None:
            # THE STAGE'S OWN MOUNTS, recovered the way `ending` recovers them
            # for an attempt this process did not start: a private line is the
            # writable root for an implementation attempt, and a teardown over
            # the ordinary pair would remove the wrong tree.
            roots = self._mounted(stage, attempt_id, checkpoint=False)[0]
        else:
            # PROVED, NEVER ALLOCATED. Allocating a root in order to remove it
            # would be this call creating what it came to destroy, and a
            # refusal here is the core's own precondition failing early rather
            # than a state this call may work around.
            roots = workspaces.adopted_assignment_workspace(
                self.given["workspace_storage"], attempt_id,
                control=self.control)
        # A RETRY AFTER AN INTERRUPTED SETTLEMENT FINDS THE RUNTIME GONE, and
        # `_credential`'s live recovery cannot serve it: `recover_credentials`
        # adopts exactly ONE identified container and refuses every other
        # count, so a removal that journalled nothing left a retry that this
        # composition refused before the core was ever entered -- the one the
        # core explicitly supports, because "force-removal of an already
        # absent exact identity answers absent".
        #
        # SO THE ENGINE IS ASKED, AND ONLY A POSITIVE ABSENCE BRANCHES.
        # `observe` answers `absent` only when the engine says THIS EXACT
        # identity does not exist; anything it cannot read is `uncertain`, and
        # uncertainty takes the ordinary path. Nothing here catches a refusal
        # to decide this -- that was the fabrication this Work removed.
        #
        # AND THE ORPHAN IS `_credential`'S OWN ANSWER for a delivery this
        # process cannot hold, not a substitute invented here: the credential
        # lifecycle is then settled by cleanup discarding the orphaned root,
        # which is what the recovery refusal itself describes.
        opened.append(roots)
        if self._adapter(roots, None, None, launched,
                         attempt_id=attempt_id).observe(
                state["runtime_id"], seconds=seconds)["state"] == "absent":
            delivery = None
            orphan = (credentials.OrphanTeardown(
                attempt_id, homes=[self.credential_home])
                if self.given["credential_resolution"] else None)
        else:
            delivery, orphan = self._credential(attempt_id, state, roots,
                                                launched, seconds=seconds)
        adapter = self._adapter(roots, delivery, orphan, launched,
                                stage=stage, attempt_id=attempt_id)
        # W386766 (owner ruling 2026-11-28): BEFORE THE EXCHANGE IS REMOVED, KEEP ITS TERMINAL. The removal takes
        # the delivery with it, and its terminal was the only record of how the attempt ended. Retained only when
        # it is still readable and bound to this attempt; first write wins, so a replayed removal -- which finds
        # no launch material -- keeps what the first one retained.
        if launched is not None and getattr(launched, "exchange", None) is not None:
            try:
                observed = exchange.observation(launched.exchange)
            except ContractRefusal:
                observed = None
            intake.retain_removal_terminal(self.control, attempt_id=attempt_id, observation=observed)
        answered = intake.abandon_attempt(
            self.control, self.port, adapter, attempt_id=attempt_id,
            reason=reason,
            retention_policy_digest=self.given["retention_policy_digest"],
            # W275774 review 16:29:48Z [P1]: THE ABANDONED ENDING GOVERNS TOO, and
            # leaving it out was the exact defect I had warned about in the abstract
            # one claim earlier -- a governed start acquires a token that an
            # ungoverned ending cannot return. Abandonment is the case a resource
            # token exists for, a runtime whose worker never answered, so this is the
            # ending where a permanent hold would hurt most.
            govern=tokens.workspace_governance(),
            # ONE ALLOWANCE, READ AT EACH BOUNDARY. `seconds` may be a
            # callable answering what is left, so the observation above, the
            # removal, both custody acts and the discharge below all spend
            # from the same budget rather than each starting a fresh one.
            seconds=seconds,
            # AND THE RECLAMATION SPENDS THE TOTAL. The work allowance is net
            # of the caller's reserve; the margin exists for the reclamation a
            # timed-out act may still owe, so that is what may spend it.
            reclaim=reclaim)
        # AND THE GATE THIS ACT INSTALLED IS CARRIED, because nothing else
        # will. The fence and the authority's `runtime-quiescence:<generation>`
        # commit in one transaction, and an abandonment has no ordinary ending
        # anywhere in its future to discharge it -- so an operator declaration
        # would leave the Work gated forever. A REFUSAL HERE PROPAGATES: the
        # cleanup is committed and durable, and a retry replays it and then
        # discharges, which is better than an answer that hides an obligation
        # nobody holds a receipt for.
        self._discharged_abandonment(attempt_id, answered)
        return answered

    def _discharged_abandonment(self, attempt_id, answered):
        """W247941: the abandoned gate's discharge, on the accepted shape.

        `StageExecution._discharged` is the pattern and this is deliberately
        the same three steps in the same order: REPLAY a committed discharge
        before anything mutable is read, decide owedness from what THIS act
        FENCED rather than from today's projection -- a lost receipt leaves
        the gate already cleared, so the projection would say nothing is owed
        -- and only then perform the act.

        AND THE COMMITTED CLEANUP IS THE PRECONDITION, read from the durable
        record rather than inferred from the answer in hand. An interrupted
        settlement journals nothing, and this gate "is discharged on the
        abandonment this manager committed and never on the absence of one";
        asking the reader is how this composition knows which it is holding.
        """
        held = intake.abandoned_gate_discharge_of(self.control, attempt_id)
        if held is not None:
            return held
        if not (answered.get("fenced") or {}).get("gate"):
            return None
        digest = self.given["retention_policy_digest"]
        if intake.abandonment_cleanup_of(
                self.control, attempt_id=attempt_id,
                retention_policy_digest=digest) is None:
            return None
        return intake.discharge_abandoned_quiescence_gate(
            self.control, self.port, attempt_id=attempt_id,
            retention_policy_digest=digest)

    def _credential_converged(self, attempt_id):
        """Job 04C: end this attempt's credential once the STORE shows it ended.

        Every ending's own act normally tears the delivery down; this is the
        convergence for the ones that did not compose a delivery or an orphan
        (a configuration with no resolution any more, a runtime destroyed
        outside the manager, an ending replayed after a cut). The decision is
        `credential_sweep.ended` over the control store, never the record's own
        word; a runtime that may still hold the mount keeps its slot.
        """
        from tools import credential_sweep
        if credential_sweep.ended(self.control, attempt_id)[0]:
            self.credential_home.tear_down_orphan(attempt_id)

    def ending(self, stage, job):
        answered = self._ending(stage, job)
        self._credential_converged(stage["attempt_id"])
        return answered

    @_temp_space_ending
    def _ending(self, stage, job):
        """Drive ONE answered attempt through the already-ruled ending.

        THE ORDER IS THE RULING'S AND IS NOT AN IMPLEMENTATION CHOICE:

          1. positively quiesce and reconcile the exact runtime;
          2. record the worker's returned disposition;
          3. freeze the declared output for that disposition;
          4. collect it and record the intake receipt;
          5. decide every artifact's retention under the configured policy;
          6. end the exact Authority assignment by passing it to the
             configured review Route; and only then
          7. authorize runtime cleanup.

        `authorize_cleanup` REFUSES WHILE THE ASSIGNMENT IS LIVE, so cleaning
        up before the pass is not an implementation option. Conversely, ending
        the assignment before intake can quarantine the result if the
        collection races that ending. The pass therefore follows intake and
        retention and precedes cleanup, which is where W44657 put it.

        AND IT IS ASKED AGAIN UNTIL IT IS FINISHED. Review
        2026-09-04T03-43-45Z [P1]: the projection used to call a stage
        `completed` the moment its output was frozen, which is the THIRD of
        those seven steps -- so a process death after `request_freeze` left
        intake, retention, the Authority pass and cleanup owed forever while
        the board reported the Work done and its assignment stayed live. The
        stage now stays `answering` until the manager's own cleanup axis is
        terminal, and every step above replays: `stop` re-observes an already
        quiescent runtime, `observe` of the same disposition is a no-op, the
        freeze replays its immutable record, intake and retention replay their
        journalled operations, and the pass is effectively-once by identity. So
        this whole function is safe to re-enter at any boundary a crash can
        land on.

        THE WORKER'S TERMINAL IS A CLAIM AND NOT A SETTLEMENT. What it decides
        here is only that the ending is owed and which disposition to ask the
        freeze about; the freeze validates `/output/output.json` itself, the
        quiescence is a positive observation of the exact runtime, and intake
        measures the bytes rather than believing them. A container that
        published `answered` over an empty output root reaches a refusal from
        those owners, not a completed stage. Its `manifest_digest` is compared
        with the digest the freeze produced, below, so a terminal naming
        another envelope cannot ride a separately valid one.

        NO ABANDONMENT AND NO RETRY. A faulted, lost or incomplete exchange is
        REPORTED -- the projection reads it as `exceptional` -- and this
        composition does not end it. W44716's abandonment is the owner for a
        started attempt policy decides to end, and deciding that is not this
        vertical slice's.
        """
        self._matches(stage, job)
        row = self._claim(stage)
        attempt_id = stage["attempt_id"]
        # 05J: THE RECORD IS ASKED ON EVERY ENTRY, a replay and a recovery
        # included, before any branch: an attempt the manager recorded
        # failed on its temp space has no successful ending left to resume.
        # Round 7: AND A STOPPED ATTEMPT MUST HAVE ITS FINAL MEASUREMENT.
        # Every branch below that does not stop the runtime itself -- the
        # historical ending, the answered recovery, the cancelled-unable
        # ending -- runs over a runtime that has already ceased, so the
        # final measurement is required (and taken, if the store has none)
        # right here, before any of them can publish.
        self._temp_space_gate(attempt_id, "resuming or publishing its successful ending", measure=False, stage=stage)
        finish = getattr(self.stage, "resume_abandoned", None)
        if finish is not None:
            # Job 05K (design K): AN ATTEMPT WHOSE FAILED RESUME THIS MANAGER
            # ABANDONED IS FINISHED FROM ITS RECORDS, BEFORE ANY BRANCH BELOW.
            # That ending removes the exact runtime and its exchange delivery
            # and freezes nothing, so a re-entry after any cut has neither a
            # terminal to adopt nor a result to resume: what is left is the
            # abandonment record, and every act it still owes replays.
            dropped = finish(self, stage, _assignment(row))
            if dropped is not None:
                return dropped
        if manual_phase(getattr(self, "job_task", None), stage) is not None:
            from baton_v12.worker_manager import model_attribution
            hold = model_attribution.held(model_attribution.assessment_of(self.control, attempt_id))
            if hold is not None:
                return self._held_research_ending(stage, _assignment(row), hold)
        if self.stage is not None:
            historical = self.stage.historical(stage, _assignment(row))
            if historical is not None and self._delivering(stage):
                from baton_v12.worker_manager import answered_recovery
                selected = answered_recovery.requested(self.control, attempt_id)
                state = attempt_runtime_of(self.control, attempt_id)
                if historical["disposition"] == "unable" and state["cleanup"] in ("pending", "retained") and self.stage.cancelled_unable(stage, "unable"):
                    from baton_v12.job_manager import scheduler
                    allocation = scheduler.allocation_of(self.stage.deployment.jobs, attempt_id)
                    if (not allocation or allocation["allocation_state"] not in ("reserved", "released") or allocation["worker_id"] != self.stage.worker_id
                            or allocation["stage_id"] != stage["stage_id"] or allocation["episode"] != stage["episode"]):
                        answered_recovery.refuse("cancelled unable attempt no longer holds its original allocation")
                    _, _, roots = self._retained_implementation_roots(attempt_id, historical["assignment"], allocation)
                    launched = self._adopted(stage)
                    adapter = self._retained_ending_adapter(stage, attempt_id, roots, launched)
                    return self.stage.end(self, stage, job, dict(historical, adapter=adapter, roots=roots))
                if selected and state["cleanup"] in ("pending", "blocked-on-intake"):
                    return self._recover_answered(stage, job, historical, selected)
            if historical is not None:
                # W122060: THE ENDING AFTER THE CUSTODY IT EARNED, ENTERED
                # WITHOUT ANY OF THE LIVE EVIDENCE BELOW.
                #
                # Everything from here to the composed call is about an
                # attempt that still exists: the exchange delivery is adopted
                # and its terminal read, the roots the container was started
                # over are re-mounted, and this attempt's credential is
                # materialized. After the cleanup committed, none of those is
                # evidence -- the runtime is destroyed, the writer that made
                # the mount is revoked, and a credential is a secret
                # materialized for a container that is gone. What is still
                # owed is the gate discharge and the routing, and neither
                # needs a single one of them.
                #
                # AND THERE ARE NO ROOTS LEFT TO COMPOSE ONE OVER, which is
                # a measured fact rather than a caution: after the cleanup
                # this attempt's home holds `credential-state`, `credentials`
                # and `custody` at mode 0555, and `inputs` and `workspace` are
                # gone. `assignment_workspace` would try to create them and
                # refuse with a `PermissionError`; `adopted_assignment_
                # workspace` proves roots that no longer exist. An adapter
                # composed here could only be one composed over directories
                # this ending has already positively let go.
                #
                # SO THE DRIVER IS TYPED AGAINST AN ADAPTER THAT CANNOT ACT.
                # It is required to be SHAPED -- `_typed` runs before the
                # branch that decides which ending this is -- and the resumed
                # path then touches none of it. `_RecordedRuntime` makes that
                # a property of the object rather than a promise about the
                # code path: every verb refuses, so a historical ending that
                # somehow reached the engine, the seal, the collection or the
                # destroy would say so loudly instead of quietly acting.
                return self.stage.end(self, stage, job, dict(
                    historical,
                    adapter=_RecordedRuntime(self.given["image_digest"]),
                    roots=None))
        launched = self._adopted(stage)
        if launched is None or launched.exchange is None:
            _refuse(f"attempt {attempt_id!r} has no exchange delivery to end",
                    category="refused", code="precondition")
        view = exchange.observation(launched.exchange)
        terminal = view["terminal"]
        if terminal is None or terminal["ending"] != "answered":
            _refuse(f"attempt {attempt_id!r}'s exchange reports "
                    f"{view['state']!r}; only a correlated answered terminal "
                    f"authorizes the successful ending",
                    category="refused", code="precondition")
        # 05J: A SUCCESSFUL ENDING PUBLISHES NOTHING FOR AN ATTEMPT OVER ITS
        # TEMP SPACE. Measured here, which for a runtime already quiescent (a
        # re-entered ending) IS the measurement after cessation; a runtime
        # still up is measured again the moment its stop is confirmed, by
        # the adapter the ending is given below.
        self._temp_space_gate(attempt_id, "publishing its successful ending")
        disposition = terminal["disposition"]
        if disposition not in DISPOSITIONS:
            _refuse(f"attempt {attempt_id!r}'s worker answered disposition "
                    f"{disposition!r} and this manager knows "
                    f"{', '.join(DISPOSITIONS)}; a disposition nobody can name "
                    f"is not one to freeze an output under",
                    category="refused", code="precondition")
        state = attempt_runtime_of(self.control, attempt_id)
        runtime_id = state["runtime_id"]
        if runtime_id is None:
            _refuse(f"attempt {attempt_id!r} answered its command and this "
                    f"manager holds no runtime identity for it; a freeze takes "
                    f"a positively quiescent runtime and there is nothing here "
                    f"to observe", category="refused", code="precondition")
        # W103083: THE SAME ROOTS THE LAUNCH MOUNTED, derived the same way.
        # An ending seals, collects and retains the tree the container wrote,
        # and for a private line that tree is the LINE rather than a fresh
        # workspace -- so an ending that recomposed the ordinary pair here
        # would be taking custody of an empty directory beside the work.
        # `writer=False`: THIS RE-ENTRY WRITES NOTHING IN THOSE ROOTS. Its
        # seal, collect and intake are already journalled, and the retention
        # decisions, the Authority pass and the cleanup authorization touch the
        # journal rather than the tree. See `_mounted`.
        roots = self._mounted(stage, attempt_id, checkpoint=False,
                              writer=False)[0]
        delivery, orphan = self._credential(attempt_id, state, roots, launched)
        adapter = self._temp_space_ending_adapter(
            self._adapter(roots, delivery, orphan, launched, stage=stage, attempt_id=attempt_id), attempt_id)
        if self.stage is not None:
            # W103083: AND THE ENDING ITSELF IS THE STAGE'S. Everything above
            # is the part that is the same for all three roles -- the terminal
            # is correlated, the disposition is proved against this manager's
            # own vocabulary, the runtime identity is read and the adapter is
            # composed with this attempt's credential delivery. What differs is
            # what the ending DOES with them, and that belongs to the accepted
            # driver rather than to a second copy of it here.
            #
            # NOTHING BELOW RUNS FOR A COMPOSED STAGE. The v11 pass, in
            # particular, is the bootstrap deployment's own handoff; a composed
            # implementation ending publishes a proposal and freezes a
            # checkpoint instead, and doing both would end one assignment
            # twice.
            return self.stage.end(self, stage, job, {
                "attempt_id": attempt_id, "adapter": adapter, "roots": roots,
                "disposition": disposition, "terminal": terminal,
                "assignment": _assignment(row)})
        # QUIESCENCE IS ORDERED, NOT WAITED FOR. The container is started
        # INTERACTIVE so its idle PID 1 outlives the provider it ran, and
        # `reconcile_runtime` observes rather than stops.
        #
        # ONLY `quiescent`, AND `absent` IS NOT THE SAME PROOF: a runtime that
        # is merely GONE was never observed to have finished writing, so
        # freezing its output would seal bytes nobody watched the end of.
        stopped = adapter.stop({"runtime_id": runtime_id,
                               "operation_id": f"quiesce:{attempt_id}"})
        if stopped.get("state") != "quiescent":
            _refuse(f"attempt {attempt_id!r}'s runtime was ordered to stop and "
                    f"observed {stopped.get('state')!r}; a freeze takes a "
                    f"positively quiescent runtime, and an absent one is not "
                    f"the same proof because its writer was never seen to "
                    f"finish", category="refused", code="precondition")
        reconcile_runtime(self.control, adapter, attempt_id=attempt_id)
        # 05J: the adapter took and journalled the final measurement at the
        # confirmed stop and refused an attempt over its bound; within it,
        # the manager's own temp roots go now (the whole scratch is emptied
        # later, once the attempt has settled).
        self._temp_space_settled(attempt_id)
        observe(self.control, attempt_id=attempt_id, axis="worker_disposition",
                value=disposition)
        frozen = request_freeze(self.control, self.port, adapter,
                                attempt_id=attempt_id,
                                disposition=disposition)
        # W81857 review 2026-09-04T03-43-45Z [P1]: THE TERMINAL'S DIGEST IS
        # COMPARED, AND THIS IS THE VALUE TO COMPARE IT WITH.
        #
        # `manifest_digest` was carried and never enforced, so an answered
        # terminal naming another envelope drove the whole success ending
        # whenever a separately valid `/output/output.json` happened to exist --
        # which defeats the correlation the member was added to provide.
        #
        # IT IS THE SEALED RESULT'S `completion_manifest_digest`, NOT THE
        # FROZEN RESULT'S OWN `manifest_digest`. Those are two documents:
        # `manifest_digest` names the MANAGER's result manifest, and the
        # worker's terminal names the WORKER's completion envelope. Comparing
        # the terminal against the result manifest would refuse every honest
        # attempt, which the real-composition regression caught. `sealing`
        # opens `/output/output.json` itself, validates its shape against the
        # declarations and recomputes its digest over the bytes it read, and
        # records that digest in the sealed result -- so this compares the
        # worker's claim with this manager's own independent answer about the
        # same file.
        #
        # THE COMPARISON CANNOT HAPPEN EARLIER, because that answer does not
        # exist until the freeze commits.
        #
        # A MISMATCH REFUSES AND SETTLES NOTHING FURTHER. The freeze is durable
        # and replays; intake, retention, the Authority pass and cleanup do not
        # happen, so no result reaches review and no runtime is removed on the
        # strength of a correlation that failed. The stage stays `answering`
        # and the sweep reports the refusal every tick, which is an operator's
        # problem to look at rather than a silence.
        sealed = load_manifest(self.control, frozen["manifest_digest"],
                               "resultManifest")
        validated = (sealed or {}).get("completion_manifest_digest")
        if terminal["manifest_digest"] != validated:
            _refuse(f"attempt {attempt_id!r}'s worker answered completion "
                    f"manifest {terminal['manifest_digest']!r} and this "
                    f"manager validated {validated!r}; a terminal that names "
                    f"another envelope is not evidence about the output this "
                    f"manager froze",
                    category="refused", code="operation-collision")
        from baton_v12.worker_manager import model_attribution
        attribution_hold = model_attribution.held(model_attribution.assess(self.control, attempt_id, frozen))
        if attribution_hold is not None:
            return attribution_hold
        return self._retain_and_release(attempt_id, _assignment(row), adapter, frozen, disposition,
                                        route=self._given_for(stage)["review_route"])

    @_temp_space_ending
    def _held_research_ending(self, stage, assignment, hold):
        from baton_v12.job_manager import research

        attempt = stage["attempt_id"]
        frozen, cause = research.frozen_evidence(self.control, attempt)
        decision = self.job_task.research_decision(stage["job_id"], frozen, cause)
        if decision is None:
            return hold
        # The original freeze already proved the worker's terminal and stopped
        # writer. Re-enter from that evidence even after destroy removed the
        # launch/exchange but the cleanup receipt did not commit.
        roots = self._mounted(stage, attempt, checkpoint=False, writer=False)[0]
        launched = self._adopted(stage)
        orphan = (credentials.OrphanTeardown(attempt, homes=[self.credential_home])
                  if self.given["credential_resolution"] else None)
        adapter = self._adapter(roots, None, orphan, launched, stage=stage, attempt_id=attempt)
        state = attempt_runtime_of(self.control, attempt)
        observed = reconcile_runtime(self.control, adapter, attempt_id=attempt)
        if (not state["runtime_id"] or observed.get("runtime_id") != state["runtime_id"]
                or observed.get("observed") not in ("quiescent", "destroyed")):
            _refuse("owner-disposed research attempt still needs confirmed runtime cessation",
                    category="refused", code="precondition")
        self._temp_space_settled(attempt)
        return self._retain_and_release(attempt, assignment, adapter, frozen, None, owner_decision=decision,
                                        route=self._given_for(stage)["review_route"])

    def _retain_and_release(self, attempt_id, assignment, adapter, frozen, disposition, *, owner_decision=None,
                            route=None):
        receipt = request_intake(self.control, self.port, adapter,
                                 attempt_id=attempt_id)
        held = list(receipt["artifacts"])
        decided = decide_retention(
            self.control, self.port, adapter, attempt_id=attempt_id,
            artifact_ids=[one["artifact_id"] for one in held],
            disposition=self.given["retention_disposition"],
            retention_policy_digest=self.given["retention_policy_digest"])
        comment = None if owner_decision is None else (
            f"MANUAL research phase {owner_decision['phase']} finished by owner decision "
            f"{owner_decision['operation_id']}: {owner_decision['outcome']}; worker attribution remains held")
        passed = self._passed(attempt_id, assignment, comment=comment, route=route)
        # AND THE ENDING RETURNS WHAT THE START RESERVED. A governed start with an
        # ungoverned ending is worse than no governance: the workspace would stay
        # held for the life of the store.
        authorize_cleanup(
            self.control, self.port, adapter, attempt_id=attempt_id,
            retention_policy_digest=self.given["retention_policy_digest"],
            govern=tokens.workspace_governance())
        return {**({"disposition": disposition} if owner_decision is None else
                   {"owner_decision": owner_decision["operation_id"], "owner_outcome": owner_decision["outcome"]}),
                "manifest_digest": frozen["manifest_digest"],
                "result_id": frozen["result_id"],
                "receipt_digest": receipt["receipt_digest"],
                "artifacts": sorted(one["artifact_id"] for one in held),
                "retention": decided["disposition"],
                "review_route": passed["route"]}

    def handoff(self, *, expect, attempt_id, fence_operation_id, from_route,
                to_route=None):
        """Move this attempt's Work to the route its next role is served on.

        W122060, consuming W125189's accepted act. THE GATE IS STILL HOLDING
        WHEN THIS RUNS, and that is the whole point: `route_fenced` changes
        only the route, leaving the phase, the gate and the generation exactly
        as this ending's own fence left them, so the handoff commits while
        nothing can yet write. Discharging first would return the Work to
        `queued` on the route the FINISHED role is served on, and the
        participant that just ended could reclaim it before the next role was
        offered anything.

        IT IS NOT A PASS. `pass_work` ends a live assignment and is the
        bootstrap deployment's own handoff; this attempt's assignment was
        already ended by its checkpoint fence, and a pass would refuse. The two
        are different acts for different states, and this deployment now has
        both.

        THE OPERANDS COME FROM COMMITTED RECORDS AND THE ANSWER IS OWNED. The
        operation identity is derived from the assignment and the two routes,
        so a lost answer replays the Authority's own committed receipt rather
        than moving a route twice; a different generation carries a different
        signature and collides.
        """
        if self.session is None:
            _refuse("this deployment holds no Authority routing capability, "
                    "so a fenced attempt's Work cannot reach its next Route",
                    category="refused", code="capability")
        # THE TARGET IS THE CALLER'S WHEN IT HAS ONE. A correction sends the
        # Work back to the producer's own route rather than forward to this
        # worker's configured next one, and which of those applies is the
        # composition's decision about an answer -- not this worker's.
        route = self.given["review_route"] if to_route is None else to_route
        _text(route, "the next route")
        _text(from_route, "the original claim route")
        answered = self.session.route_fenced({
            "expect": dict(expect),
            "operation_id": f"route-fenced:{attempt_id}:{route}",
            "fence_operation_id": fence_operation_id,
            "from_route": from_route, "to_route": route})
        if type(answered) is not dict:
            _refuse(f"the authority answered the fenced handoff with "
                    f"{type(answered).__name__} and this deployment reads a "
                    f"document", category="refused", code="precondition")
        missing = sorted(one for one in HANDOFF_MEMBERS if one not in answered)
        if missing:
            _refuse(f"the fenced handoff answered without "
                    f"{', '.join(missing)}; a document missing the assignment "
                    f"it moved or the routes it moved between is not evidence "
                    f"this Work was handed on", category="refused",
                    code="precondition")
        if answered["assignment"] != expect:
            _refuse(f"the fenced handoff moved {answered['assignment']!r} and "
                    f"this attempt holds {expect!r}; an answer about another "
                    f"assignment is not evidence that this one moved",
                    category="refused", code="operation-collision")
        if answered["from_route"] != from_route \
                or answered["to_route"] != route:
            _refuse(f"the fenced handoff moved {answered['from_route']!r} to "
                    f"{answered['to_route']!r} and this deployment asked for "
                    f"{from_route!r} to {route!r}", category="refused",
                    code="operation-collision")
        # AND THE GATE IS STILL THERE, which is the property this ordering
        # exists to keep. An answer reporting a discharged Work would mean the
        # handoff had let somebody claim before the runtime was proved gone.
        if answered["phase"] != "block" or not answered["gate"]:
            _refuse(f"the fenced handoff left the Work {answered['phase']!r} "
                    f"with gate {answered['gate']!r}; a handoff moves the "
                    f"route and leaves the runtime gate exactly as the fence "
                    f"set it", category="refused", code="precondition")
        return {"route": route, "answer": answered}

    def _passed(self, attempt_id, expect, *, comment=None, route=None):
        """The authority's own answer to this deployment's pass, held to shape.

        WHAT IS KEPT IS WHAT THE AUTHORITY SAID, not what this deployment asked
        for. A route echo is not the proof and taking one as proof was a
        measured defect in the supervised composition: an answer ABOUT ANOTHER
        GENERATION that happened to echo the route was accepted as this
        attempt's pass, and cleanup then ran on the strength of a transition
        that ended somebody else's assignment. The ASSIGNMENT the authority
        says it ended is what is compared, and the route is checked beside it
        rather than instead of it.

        EFFECTIVELY ONCE BY IDENTITY. The operation id is derived from this
        attempt, so an exact replay replays the authority's own committed
        answer instead of passing a second time; a different generation carries
        a different signature and collides rather than silently reusing this
        one's pass.
        """
        if self.session is None:
            _refuse("this deployment holds no Authority pass capability, so "
                    "an ended attempt's Work cannot reach its review Route",
                    category="refused", code="capability")
        # 084L3: ROUTE, the stage's own (`_given_for`, `lane_given`: a worker serving another lane than its
        # configured role's hands on as that lane does); else this worker's configured one.
        route = self.given["review_route"] if route is None else route
        answered = self.session.pass_work({
            "expect": dict(expect), "operation_id": f"pass:{attempt_id}",
            "to_route": route, "comment": PASS_COMMENT if comment is None else comment})
        if type(answered) is not dict:
            _refuse(f"the authority answered the review pass with "
                    f"{type(answered).__name__} and this deployment reads a "
                    f"document", category="refused", code="precondition")
        missing = sorted(one for one in PASS_MEMBERS if one not in answered)
        if missing:
            _refuse(f"the review pass answered without {', '.join(missing)}; "
                    f"a document missing either the ended assignment or the "
                    f"route it moved the Work to is not evidence this "
                    f"assignment ended", category="refused",
                    code="precondition")
        if answered["assignment"] != expect:
            _refuse(f"the review pass ended {answered['assignment']!r} and "
                    f"this attempt holds {expect!r}; an answer about another "
                    f"assignment is not evidence that this one ended",
                    category="refused", code="operation-collision")
        if answered["route"] != route:
            _refuse(f"the assignment was passed to {answered['route']!r} and "
                    f"this deployment asked for {route!r}",
                    category="refused", code="precondition")
        if answered["cause"] != "pass" or answered["fenced"]:
            _refuse(f"the assignment ended {answered['cause']!r} with fenced "
                    f"{answered['fenced']!r}; the approved transition is an "
                    f"unfenced pass and nothing else is one",
                    category="refused", code="precondition")
        if answered["phase"] != "queued" or answered["gate"] is not None:
            _refuse(f"the assignment was passed into phase "
                    f"{answered['phase']!r} behind gate {answered['gate']!r}; "
                    f"the approved handoff leaves the Work queued and ungated "
                    f"for its review route to claim",
                    category="refused", code="precondition")
        return {"route": answered["route"], "cause": answered["cause"],
                "phase": answered["phase"], "gate": answered["gate"]}

    def _home_exclusions(self):
        given = self.given
        return [given[key] for key in ("workspace_storage", "nominated_source", "launch_home", "credential_home")]

    def _provider_delivery(self, stage):
        given = self._given_for(stage)
        if given.get("provider_contract") is None:
            return None
        from baton_v12 import provider_policy
        if not self.worker_id:
            _refuse("selected provider execution has no admitted worker identity")
        job = self._job_execution(stage)
        if job is None:
            _refuse("selected provider execution has no admitted Job")
        return provider_policy.delivery(given["provider_contract"],
            adapter_digest=given["adapter_digest"], profile_digest=given["profile_digest"],
            tool_policy_digest=given["input_manifest"]["tool_policy_digest"],
            authority_uuid=given["authority_uuid"], job_id=job["job_id"],
            worker_id=self.worker_id, attempt_id=stage["attempt_id"])

    def _home_start_guard(self, stage):
        """Job 05K (review r3 F4): the context this attempt's `start-requested`
        transition commits inside -- its per-Job provider HOME's lock, which a
        transcript carry holds while it checks that the runtime has not
        started -- or None for an attempt with no provider HOME."""
        selected = self._provider_delivery(stage) if stage is not None else None
        if selected is None:
            return None
        from baton_v12.worker_manager import provider_home
        return lambda: provider_home.start_guard(self.given["provider_home_root"], excluded=self._home_exclusions(),
                                                 **selected["home_identity"])

    def _hold_provider_home(self, stage):
        selected = self._provider_delivery(stage)
        if selected is None:
            return
        from baton_v12.worker_manager import provider_home, attempts, model_attribution
        model_attribution.select(self.control, selected, phase=self._given_for(stage)["launch_role"],
            logs_root=os.path.join(self.given["launch_home"], launch.LOG_DIRECTORY),
            home_root=self.given["provider_home_root"])
        # Job 05K: a same-vendor worker change carries the decided session
        # transcript into this HOME under the acquisition's own lock, which
        # launch admission also takes; best effort, a miss is a fresh turn.
        from baton_v12.worker_manager import session_continuity
        try:
            session_continuity.acquire_home(self.control, selected, home_root=self.given["provider_home_root"],
                excluded=self._home_exclusions(),
                previous_runtime=lambda holder: attempts.provider_home_cessation_of(self.control, holder))
        except provider_home.HomePending:
            raise
        except (ValueError, OSError) as failure:
            _refuse("provider home refused: " + str(failure))

    def _provider_mount(self, launched):
        if launched is None or self.given.get("provider_contract") is None:
            return None
        selected = launch.payload_of(launched.document).get("provider_selection")
        if selected is None:
            _refuse("selected provider execution has no delivered provider contract")
        from baton_v12.worker_manager import provider_home
        try:
            return provider_home.HomeMount(self.given["provider_home_root"],
                **selected["home_identity"], attempt_id=selected["attempt_id"],
                excluded=self._home_exclusions())
        except (ValueError, OSError) as failure:
            _refuse("provider home mount refused: " + str(failure))

    def _session_of(self, attempt_id):
        """The one container session identity this attempt's launch carries.

        DERIVED FROM THE ATTEMPT, so the process that publishes the command and
        the process that authored the launch document reach the same value
        without either remembering anything.
        """
        return "session-" + digest(attempt_id)[7:31]

    def _job_execution(self, stage):
        """This stage's Job execution context, or `None` when there is no Job.

        W156162. The Job half is RE-RESOLVED through its own owner every time,
        never read back out of the launch being checked -- adoption compares
        canonical bytes, and a Job half taken from disk would make the document
        prove itself.

        THE RUNTIME HALF IS THIS DEPLOYMENT'S OWN. The Job's submitted input and
        policy identities are the Job owner's; what this runtime was actually
        given is the configured manifest and policy this worker mounts and that
        `_claim` compares the claimed offer against. They are two facts and both
        are stated.
        """
        if self.execution_context is None or stage is None:
            return None
        # W156162: AND A COMPOSITION THAT RESOLVES JOBS WILL NOT COMPOSE A
        # LAUNCH FOR AN EXECUTION THAT NAMES NONE. An ordinary stage row always
        # carries its Job; a derived judgment's intent carries the Job its own
        # OWNING RESULT names. Answering `None` here would hand a Job-bound
        # deployment the image defaults under an execution that has an owner,
        # which is the legacy-delivery confusion this Work refuses everywhere
        # else.
        job_id = stage.get("job_id")
        if not job_id:
            _refuse("this execution names no Job and this deployment resolves "
                    "a Job's configured ceilings; a launch composed now would "
                    "state defaults nothing chose",
                    category="refused", code="precondition")
        given = self._given_for(stage)
        return self.execution_context(
            job_id=job_id, attempt_id=stage["attempt_id"],
            runtime_input_digest=given["input_manifest"]["manifest_digest"],
            runtime_policy_digest=given["policy_digest"])

    def _adopted(self, stage):
        """This attempt's launch and exchange delivery, from durable state.

        ADOPTION AND NOT MATERIALIZATION. A delivery that is absent here is one
        no container ever mounted, and authoring a replacement under a running
        container would turn lost durable evidence into state that looks valid
        -- which is the correction `_launch_document` records for the launch
        document and which applies with more force to a namespace the worker
        writes.
        """
        attempt_id = stage["attempt_id"]
        return launch.adopt(
            self.given["launch_home"], attempt_id=attempt_id,
            session=self._session_of(attempt_id),
            contract=self.given["launch_contract"],
            role=self._given_for(stage)["launch_role"],
            transport=exchange.EXCHANGE_TRANSPORT,
            job_execution=self._job_execution(stage),
            provider_context=_context_descriptor(self.control, self.given, attempt_id),
            provider_selection=self._provider_delivery(stage),
            workspace_group=self.group)

    def _launch_document(self, stage, state):
        """Adopt this attempt's exact launch delivery; author one ONLY before
        a start.

        Review 2026-09-03T18:16:57Z [P1]: this materialized whenever `adopt`
        answered absence, including after the start operation had committed.
        The launch owner says absence is ordinary only until a caller knows a
        runtime started, and that caller must then refuse -- and the pinned
        finding says contradictory or partial material refuses rather than
        being repaired. Authoring a fresh document under a container that may
        already hold the mount turns lost durable evidence into state that
        looks valid.

        AND EVERY REFUSAL FROM HERE IS SETTLED THE SAME WAY. Re-review
        2026-09-03T19:24:19Z [P1]: only the ABSENCE branch used to reach the
        identification, so contradictory or partial launch material -- which
        `adopt` refuses rather than answering `None` for -- ended the stage
        with the runtime still unnamed. Nothing is settled here at all now:
        the caller's one handler identifies the runtime and records the
        ending for every boundary alike.
        """
        given = self.given
        attempt_id = stage["attempt_id"]
        self._hold_provider_home(stage)
        launched = self._adopted(stage)
        if launched is not None:
            return launched
        if state["execution_runtime"] != "not-started":
            _refuse("this attempt's start was already requested and its launch "
                    "delivery is absent; a replacement authored now would be "
                    "mounted by nothing that exists and would claim evidence "
                    "this deployment does not have",
                    category="refused", code="precondition")
        # W81857: THE PRODUCTION LAUNCH SELECTS THE FILE EXCHANGE, and its two
        # namespaces are created here -- before the start, inside the same
        # attempt-private root, under a parent this manager closes read-only
        # once every entry exists. A namespace created after the start is one
        # nothing mounts, and there is no second chance at a mount table.
        return launch.materialize(
            given["launch_home"], attempt_id=attempt_id,
            session=self._session_of(attempt_id),
            contract=given["launch_contract"], role=self._given_for(stage)["launch_role"],
            transport=exchange.EXCHANGE_TRANSPORT,
            job_execution=self._job_execution(stage),
            provider_context=_context_descriptor(self.control, self.given, attempt_id),
            provider_selection=self._provider_delivery(stage),
            workspace_group=self.group)

# What this deployment says when it hands an implementation result on. The
# authority records it beside the transition, so it is written once here rather
# than composed at the call site.
PASS_COMMENT = ("the implementation worker answered, its declared output is "
                "frozen, collected and retained, and the candidate is ready "
                "for independent review")


def _temp_never_launched(control, attempt_id, state):
    """rc.11 batch C (merge review r2): WHETHER A FAILED ATTEMPT IS PROVEN NEVER
    TO HAVE LAUNCHED, so its recorded start or preparation failure alone ends
    its reservation (05J's shortcut). Proven only when no start was ever
    requested (`not-started`: `attempts.start_submission_returned`), or the
    start names no runtime and its non-launch is on record ("nothing started"
    from Docker's answer by name, or the signed non-submission:
    `integration_retirement._nothing_started`). A failure recorded after a
    runtime started or attached (`attempt_preparation_failure_of`; a failed
    start whose runtime `intake` recorded `destroyed` with its cleanup
    unfinished) is no such proof: its reservation follows the owning-attempt
    rule (`temp_space_ledger.released_at_stop`)."""
    if state == "not-started":
        return True
    if state != "destroyed":
        return False
    recorded = attempt_runtime_of(control, attempt_id)
    if recorded is None or recorded.get("runtime_id") is not None:
        return False
    from baton_v12.worker_manager import integration_retirement
    return integration_retirement._nothing_started(control, attempt_id)


def recorded_remedy(refusal, record):
    """05R (item 9; round 7, F6): A REFUSAL RAISED OVER A RECORDED ENDING
    CARRIES THAT RECORD'S REMEDY. The failed-start or failed-preparation
    record holds the structured exits its first refusal carried
    (`failure.exits`), so whoever refuses again over the record -- the
    attempt's own launch, or its parent's admission -- says the same exits,
    before and after a restart. A record that holds none leaves the refusal
    as it was raised. Answers the refusal."""
    exits = None if record is None else record["failure"].get("exits")
    if type(exits) is list and exits:
        refusal.exits = [dict(one) for one in exits]
    return refusal


# 05R: THE NAMES OF 05J'S MANAGER-SIDE TEMP-SPACE ENFORCEMENT, as `_SingleWorker`
# defines them. `TempSpaceEnforcement` below is given exactly these, unchanged.
_TEMP_SPACE_ENFORCEMENT = (
    "_attempt_scratch", "_temp_space", "_temp_runtime", "_TEMP_NO_WRITER", "_TEMP_SETTLED",
    "_temp_space_ceased", "_temp_space_reclaimed", "_temp_space_remainder", "_temp_space_settled",
    "_temp_space_swept", "_TEMP_SWEEP", "_temp_space_ticked", "_temp_space_read", "_temp_space_judged",
    "_temp_space_final", "_TEMP_STOPPED", "_temp_space_stopped", "_temp_space_gate", "_temp_space_enforced",
    "_temp_space_ending_adapter", "_temp_space_at_cessation")


class TempSpaceEnforcement:
    """05R: 05J'S MANAGER-SIDE TEMP-SPACE ENFORCEMENT FOR A COMPOSITION THAT
    IS NOT A `_SingleWorker` (the direct integration port).

    IT IS 05J'S CODE, NOT A COPY OF IT. Every method named in
    `_TEMP_SPACE_ENFORCEMENT` is the very function `_SingleWorker` runs -- the
    reservation and delivery, the journalled read and its strike count, the
    judgment, the stop of every runtime not positively stopped, the final
    measurement after cessation, the gate and the guarded settlement -- bound
    here to another composition's control store and workspace storage. A
    second implementation of any of them is how two roles drift apart, which
    is what the round-1 review of this Work found.

    WHAT THE COMPOSITION SUPPLIES, and nothing else is read from it:
    `control` (its Worker Manager store), `storage` (its workspace storage),
    `owner()` (its Job-store temp-space capability, `job_execution_reader(
    jobs).temp_space(storage)`), `stop_adapter(attempt_id)` (an adapter that
    can name and stop that attempt's runtime, composed without anything that
    can refuse), and `failure_settled(stage)` (what that composition does for
    a failed, confirmed-stopped attempt before the gate refuses; a sentence
    when it could not finish, else None)."""

    judgment_document = None

    def __init__(self, control, storage, owner, stop_adapter, failure_settled=None):
        self.control = control
        self.given = {"workspace_storage": storage}
        self._owner, self._stop_adapter, self._failure_settled = owner, stop_adapter, failure_settled

    def _temp_owner(self):
        return self._owner()

    def _temp_stop_adapter(self, attempt_id):
        return self._stop_adapter(attempt_id)

    def _temp_space_failure_settled(self, stage):
        return None if self._failure_settled is None else self._failure_settled(stage)

    def _temp_reconcile(self, adapter, attempt_id):
        """05R round 7 (K, owner): NO CONTAINER IDENTIFICATION OR RECONCILIATION
        OF ITS OWN. An integration start's container is found by its
        journalled name and its runtime recorded by 05L-D's reconciler and by
        nothing else (`IntegrationRuntimePort.reconcile_start`, on the same
        serving read, after its cancellation check). The stop names the exact
        runtime id that reconciler attached; a start it has not attached yet
        is stopped on the read after it has, and no container is ever looked
        for by its labels here."""


for _name in _TEMP_SPACE_ENFORCEMENT:
    setattr(TempSpaceEnforcement, _name, vars(_SingleWorker)[_name])
del _name

# THE CLOSED RESULT A PASS ANSWERS WITH. `AuthorityCore.pass_work` returns the
# ended assignment beside the new Route, and every member of it is read at
# `_passed` -- holding a document to the members it must carry is what makes
# that a comparison rather than a `get` that shrugs at an absence.
PASS_MEMBERS = ("assignment", "route", "cause", "phase", "gate", "fenced")

# W122060: AND THE CLOSED RESULT A FENCED HANDOFF ANSWERS WITH. W125189's act
# changes only the route and says so: it echoes the assignment it moved, the
# cancellation that authorized the move, both routes, and the phase and gate it
# left exactly as it found them.
HANDOFF_MEMBERS = ("assignment", "fence_operation_id", "from_route",
                   "to_route", "phase", "gate")


class _Operations(ManagerOperations):
    __slots__ = ("_dispose", "_worker")

    def __init__(self, *arguments, worker, dispose, **keywords):
        super().__init__(*arguments, **keywords)
        self._worker = worker
        self._dispose = dispose

    @property
    def temp_space(self):
        """05J: the scheduler reserves this worker's temp space under this."""
        return self._worker.temp_space_policy()

    def release_unstarted_temp_space(self, stage, *, reason):
        """05J: the owner-approved exit for a never-started attempt's
        allocation-less reservation (fence, settle, then release)."""
        return self._worker.release_unstarted_temp_space(stage, reason=reason)

    def recover_unstarted_temp_space(self, stage, *, reason):
        """05S: the same exit as a recovery act, whose refusal says the
        reservation is kept, why, and that no command ends it."""
        return self._worker.recover_unstarted_temp_space(stage, reason=reason)

    def temp_space_sweep(self):
        """05J: reclaim this worker's ended attempts' temp space (idempotent)."""
        return self._worker._temp_space_swept()

    def temp_space_tick(self):
        """05J round 7b: the same sweep on the serving loop's tick (paced)."""
        return self._worker._temp_space_ticked()

    def temp_space_failure_refused(self, stage):
        """05J round 8: refuse naming this attempt's temp-space failure, if it has one."""
        return self._worker.temp_space_failure_refused(stage)

    def admit(self, stage, job):
        return self._worker.admit(super().admit, stage, job)

    def settle_ended_attempt(self, *, stage, retire_stopped=False):
        return self._worker.settle_ended_attempt(stage=stage, retire_stopped=retire_stopped)

    def recover_failed_input(self, **arguments):
        return self._worker.recover_failed_input(**arguments)

    def cancel_attempt(self, *, attempt_id, reason):
        """W236087: the composed worker's own stop, reachable by its owner."""
        return self._worker.cancel_attempt(attempt_id=attempt_id,
                                           reason=reason)

    def fence_unstarted_attempt(self, stage, *, reason):
        """W383215: the composed worker's own pre-attach fence, likewise."""
        return self._worker.fence_unstarted_attempt(stage, reason=reason)

    def retire_ceased_writer(self, stage):
        """Work 03U: the composed worker's own ceased-writer retirement."""
        return self._worker.retire_ceased_writer(stage)

    def settle_prelaunch_custody(self, stage, *, reason):
        """Work 03Q: the composed worker's own pre-launch custody settlement."""
        return self._worker.settle_prelaunch_custody(stage, reason=reason)

    def settle_unstarted_attempt(self, stage):
        """Work 030: the composed worker's own unstarted settlement."""
        return self._worker.settle_unstarted_attempt(stage)

    def clean_up_cancelled(self, stage, job=None, *, reason, release_held=False, keep_gate=None):
        """06A: the composed worker's own Docker-driven cleanup of a fenced attempt.
        `release_held` is for a managed apply held for inspection; an ordinary worker holds none. `keep_gate` is the
        managed apply's own question whether its recovery still needs the runtime-quiescence gate."""
        del job, release_held
        return self._worker.clean_up_cancelled(stage, reason=reason, keep_gate=keep_gate)

    def abandon_attempt(self, *, attempt_id, reason, stage, seconds=None,
                        reclaim=None):
        """W247941: the composed worker's own FOURTH ending, likewise."""
        return self._worker.abandon_attempt(attempt_id=attempt_id,
                                            reason=reason, stage=stage,
                                            seconds=seconds, reclaim=reclaim)

    def close(self):
        dispose, self._dispose = self._dispose, None
        if dispose is not None:
            dispose()


def operations_from(document, job_store, control_store, *, engine_run=None,
                    credential_provider=None, clock=None, checkpoint=None, permission_policy=None,
                    lifetime_policy=None):
    """Build the exact manager operations from one already-read document.

    ``job_store`` is accepted because every factory has the same public shape.
    W83781 gave it one thing this deployment must read: the Authority the
    store is bound to, which is compared with the configured Authority before
    any durable side effect.  The two injectable capabilities are for focused
    verification.  The public ``factory`` supplies the real subprocess runner
    and private source reader.
    """
    given = _held(document)
    if given.get("provider_context") is not None:
        _refuse("bootstrap has no private-line context owner", category="policy", code="denied")
    # W83781: THE JOB STORE'S AUTHORITY BINDING IS COMPARED FIRST, before this
    # deployment configures anything.
    #
    # `job_store` used to be deleted here with a note that this deployment
    # needs no private Job-store read. That was true when a Job store knew
    # nothing about which Authority it belonged to; it is not true now. The
    # store's episode identities are derived in its Authority's namespace and
    # the containers those identities name carry that Authority as an
    # immutable label -- so a Job store bound to one Authority driven by a
    # configuration naming another would start runtimes labelled for an
    # Authority its own identities were never derived in.
    #
    # BEFORE ANY DURABLE SIDE EFFECT, and the ordering is the whole
    # correction. Everything below this line writes: the workspace group and
    # storage are configured on the control store, a profile is certified,
    # storage is allocated and an Authority is opened. A mismatch found after
    # any of those would have left this deployment half-configured against a
    # store it must not touch at all.
    held = getattr(job_store, "authority_uuid", None)
    if held != given["authority_uuid"]:
        _refuse(f"this Job store is bound to Authority {held!r} and this "
                f"configuration names {given['authority_uuid']!r}; a store's "
                f"episode identities are derived in its own Authority's "
                f"namespace, so driving it from another one would start "
                f"runtimes labelled for an Authority those identities were "
                f"never derived in", category="refused",
                code="operation-collision")
    provider = worker_preflight(given, control_store,
                                credential_provider=credential_provider,
                                engine_run=engine_run)
    authority = Authority.open(
        given["authority_store"],
        expected_authority_uuid=given["authority_uuid"])
    # W61599: THE BOOTSTRAP DEPLOYMENT'S OWN HELPER. A bootstrap composition
    # never reaches `StageExecution._closers`, so its teardown is the one hook
    # it already has -- `_Operations.close`'s single `dispose` hand-back. The
    # two factories share the ADMISSION and not the unwind: each constructs
    # exactly one helper and releases it through the hook it owns.
    helper = None
    try:
        helper = activity_ingestion(control_store, clock=clock)
        return worker_operations(given, control_store, authority, provider,
                                 engine_run=engine_run, clock=clock,
                                 checkpoint=checkpoint, permission_policy=permission_policy,
                                 lifetime_policy=lifetime_policy,
                                 dispose=_bootstrap_dispose(authority, helper),
                                 activity=None if helper is None
                                 else helper.enqueue,
                                 execution_context=job_execution_reader(
                                     job_store),
                                 # W363066: THE BOOTSTRAP DEPLOYMENT SERVES A
                                 # REQUESTED TASK TOO. This composition reads
                                 # the Job store for its execution context
                                 # already; the per-Job task is the same
                                 # store, read the same way, and a Job that
                                 # carries none -- every Job this path has
                                 # ever served -- is answered the installed
                                 # task exactly as before.
                                 job_task=job_task_reader(job_store))
    except BaseException:
        # PARTIAL CONSTRUCTION RELEASES WHAT IT ACQUIRED. A half-built
        # composition must not leave a slot occupied by a helper nobody will
        # ever stop -- and an over-bound stop here still refuses, because the
        # handle is then genuinely still held.
        try:
            activity_release(helper)
        finally:
            authority.dispose()
        raise


def _bootstrap_dispose(authority, helper):
    """The bootstrap deployment's ONE teardown point, with the helper on it.

    THE ORDER IS STOP-THEN-RELEASE, and the helper closes its OWN store handle
    as part of stopping. An over-bound stop is REPORTED rather than swallowed:
    the Authority is still released -- a diagnostic must not strand a lock --
    and the refusal is raised afterwards so `close` carries the fact out.
    """
    def dispose():
        try:
            activity_release(helper)
        finally:
            authority.dispose()

    return dispose


def given_for_job(given, reader, stage):
    """The configuration a stage's Job is served under. PURE; shares nothing.

    W370555. THE ONE ACCOUNT OF THIS RULE, read by the serving composition and
    by the read-only observation that re-authors the same launch to adopt it.
    It is a module function rather than a method on either of them because the
    defect this corrects was two copies of one rule disagreeing:
    `_SingleWorker._job_execution` composed the Job's own manifest while
    `_Observation._job_execution` named the installed one, so adoption's
    exact-byte comparison refused every Job-bound delivery and the projection
    reported `unreadable (policy/denied)` on every pass while serving was
    working normally. A reader that cannot reproduce the bytes reports every
    healthy stage as broken, which is worse than reporting nothing.

    `given` IS NEVER WRITTEN TO. The shared installed document is RETURNED
    ITSELF when the stage has no own task -- the ordinary case and every Job
    that predates the per-Job relation -- and a FRESH copy otherwise, so one
    worker serving two Jobs cannot carry one into the other. Callers compare
    identity (`is`) to tell the two apart and this keeps that true.

    `None` FROM THE READER IS THE INSTALLED DELIVERY, and three different Jobs
    give it: one submitted by hand, one created before the relation existed,
    and one created against a deployment that composes no per-Job task. All
    three deliver the installed task, which is the behaviour every Job had
    before W363066.

    A MISSING READER IS ALSO THE INSTALLED DELIVERY, because a composition
    built without one is asking an installed-delivery question:
    `test_single_worker`'s harness builds a worker with no store, port, engine
    or credential provider for exactly that, and an observation over a command
    that named no Job store has nothing to ask.

    AND THE MANIFEST AND THE TASK TRAVEL TOGETHER. `_task_bytes` proved the
    installed bytes against the installed manifest's own human contract, so a
    per-Job task beside the installed manifest is a pair that validator would
    never have accepted -- `_served_deployment`'s own sentence, and the reason
    this answers both or neither.

    An explicit execution-policy selection additionally authorizes the Job
    owner's recorded policy. Limits, role, profile and allocation remain their
    original selections; the installed document is never rewritten.
    """
    if stage is None:
        return given
    if reader is not None:
        from baton_v12.job_manager import research
        # 084B1c: THE MANUAL REPORT IS KEYED BY ITS TEMPLATE, never by a role word: a Job whose execution is a MANUAL
        # phase is served the report delivery, and a report-only worker serves nothing else.
        phase = manual_phase(reader, stage)
        if phase is not None:
            return research.delivery(given, phase["document"])
        if research.report_only(given):
            _refuse("research delivery has no selected phase", category="refused", code="precondition")
    from baton_v12.job_manager.scheduler import template_role
    if template_role(given.get("launch_role")) and (given.get("launch_role") is None or dict(stage or {}).get("kind")):
        # 084B1c, 084L3: A WORKER THAT TAKES TEMPLATE STAGES -- with no role, or any but an operation's -- serves this
        # assignment in the lane its stage's kind selects (`lane_given`), so every launch, claim and adoption below
        # reads the lane's role; an operand naming no stage key (an attempt adopted by id) its configured role's.
        given = lane_given(given, stage_lane(reader, stage))
    if reader is None:
        return given
    policy_reader = getattr(reader, "policy", None)
    if policy_reader is not None and "execution_policy_selection" in given:
        from tools import pool_policy
        given = pool_policy.for_policy(given, policy_reader(stage["job_id"]))
    held = reader(job_id=stage.get("job_id"))
    from tools import job_task as composer
    # 084B2d: the Run's own outputs, by the cap's rule (`stage_execution._served_deployment`), task or not.
    declared = getattr(reader, "outputs", None)
    outputs = composer.served_cap(given.get("launch_role"), None if declared is None else declared(stage.get("job_id")))
    if held is None:
        return composer.serving_outputs(given, outputs)

    # 07V: and this Job's own candidate cap (a supplied reader without one serves the installed declaration).
    capped = getattr(reader, "candidate_cap", None)
    manifest = composer.manifest_for(given["input_manifest"], held, composer.served_cap(
        given.get("launch_role"), None if capped is None else capped(stage.get("job_id"))), outputs)
    # W386365: AND THIS JOB'S OWN WORK, when it was created under one. The
    # installed manifest names the Work the pool was installed against; an
    # ordinary Job runs under a Work generated for it, and the Job owner's
    # record says which. Any other Job keeps the installed Work exactly.
    created = getattr(reader, "created_work", None)
    work_id = None if created is None else created(stage.get("job_id"))
    if work_id is not None:
        manifest = composer.manifest_on_work(manifest, work_id)
    return dict(given, input_manifest=manifest,
                task_bytes=composer.delivered_bytes(held))


def manual_phase(reader, stage):
    """084B1c: THE MANUAL PHASE this stage's Job executes (`manual.phase_for_execution`, the execution's own phase
    identity), or None: an ordinary Job's stage, whatever its key, or a reader that holds no Job store."""
    held = getattr(reader, "research", None)
    return None if held is None or stage is None or not stage.get("job_id") else held(stage["job_id"])


def stage_lane(reader, stage):
    """084B1c: THE LANE an offered STAGE runs in, from its Job's frozen stage record (`stage_roles.lane`, from the
    kind and never the role or key); a reader without the Job's records reads the key as a built-in or an operation
    (`stage_roles.key_stage`). A role-less worker serves only a template stage, so an operation's own lane
    (publication, integration, a MANUAL report) is refused here, before anything is claimed."""
    from baton_v12.job_manager import stage_roles
    held = getattr(reader, "stage_record", None)
    record = held(stage) if held is not None else stage_roles.key_stage(stage.get("kind"))
    from tools.bootstrap import serves
    if not serves(None, record):
        _refuse(f"stage {stage.get('stage_id')!r} is the {stage.get('kind')!r} operation, not a template stage; a "
                "worker with no role serves template stages only", category="refused", code="precondition")
    return stage_roles.lane(record)


def _snapshot_reader(reader, jobs):
    # Only a store-backed reader knows how to rebind itself. Supplied readers
    # remain the same delivery contract; replacing one changes launch identity.
    prepare = getattr(reader, 'for_snapshot', None)
    return reader if prepare is None else prepare(jobs)


def job_task_reader(job_store):
    """A NARROW, READ-ONLY reader for ONE Job's own task document.

    W363066, the same shape and the same reason as `job_execution_reader`
    below: the composition that serves a stage has to be able to ask which
    task the Job it is serving was created with, and handing a worker the Job
    store would make every launch composition -- including the read-only
    observation the projection runs on every tick -- a Job-store reader.

    `None` IS AN ORDINARY ANSWER, and three different Jobs give it: one
    submitted by hand, one created before the relation existed, and one
    created against a deployment that composes no per-Job task. All three
    deliver the installed task, which is the behaviour every Job had before
    this Work.

    IT IS A FUNCTION RATHER THAN A CACHED ANSWER, for `job_execution_reader`'s
    reason exactly: a value remembered from admission would be a second
    account of a fact the Job owner holds.
    """
    def reader(*, job_id):
        from baton_v12.job_manager import creation as job_creation

        source = task_source(job_id)
        return None if source is None else job_creation.job_task_of(job_store, source)

    def candidate_cap(job_id):
        """07V: the candidate cap the Job whose task this is was created with (`creation.job_candidate_cap_of`),
        None for its template's own -- the cap its served manifest declares (`given_for_job`, `stage_execution.
        _with_job_task`)."""
        from baton_v12.job_manager import creation as job_creation

        source = task_source(job_id)
        return None if source is None else job_creation.job_candidate_cap_of(job_store, source)

    def outputs(job_id):
        """084B2d: THE RUN'S OWN OUTPUTS (`stage_roles.job_outputs`, its frozen records' declaration), None for a Run
        freezing none -- what its served manifest declares (`given_for_job`, `stage_execution._served_deployment`),
        whatever the worker's own manifest declares. Read along the same lineage as its task (`task_source`); a Job
        with no task of its own (directly submitted stages) by its own frozen records (084B2d r1 EDGE). 084B2e: a
        PUBLICATION RECOVERY by its ORIGINAL Run's, along its task's lineage, as its admission serves it
        (`publication_recovery._bound`), so dispatch and admission agree.
        """
        from baton_v12.job_manager import stage_roles

        if job_id is None:
            return None
        return stage_roles.job_outputs(job_store, task_source(job_id) or job_id)

    def task_source(job_id):
        """The Job whose creation holds this Job's task: itself, or the lineage below; None for none."""
        from baton_v12.job_manager import creation as job_creation
        from baton_v12.job_manager import publication_recovery

        if job_id is None:
            return None
        if job_creation.job_task_of(job_store, job_id) is not None:
            return job_id
        # W385695 (review 2026-11-23T18-55-03Z R3): A PUBLICATION RECOVERY'S
        # TASK IS THE ORIGINAL JOB'S. The recovery Job is submitted by the
        # recovery owner and has no creation of its own, so the read above
        # answers `None` for it -- and the stage would be served the INSTALLED
        # task while its admission compared the original's, which is two
        # derivations of one delivery. The lineage is the recovery owner's
        # own committed record (the reservation, then the admission), read
        # and not inferred from the Job's name; an ordinary Job matches
        # neither and keeps the `None` it always had.
        prior = publication_recovery.prior_job_of(job_store, job_id)
        if prior is None:
            from baton_v12.job_manager import same_job_recovery
            nomination = same_job_recovery.review_nomination(job_store, job_id)
            prior = nomination['job_id'] if nomination else None
        return prior

    def created_work(job_id):
        """W386365: the Work generated for the creation behind this Job;
        `None` for every Job whose delivery names the installed Work."""
        from baton_v12.job_manager import creation as job_creation
        from baton_v12.job_manager import publication_recovery

        held = job_creation.job_work_of(job_store, job_id)
        if held is not None:
            return held
        # A PUBLICATION RECOVERY RUNS ON THE ORIGINAL JOB'S WORK, as it runs
        # the original Job's task: the same lineage, read the same way as
        # `reader` above.
        prior = publication_recovery.prior_job_of(job_store, job_id)
        if prior is None:
            from baton_v12.job_manager import same_job_recovery
            nomination = same_job_recovery.review_nomination(job_store, job_id)
            prior = nomination['job_id'] if nomination else None
        return None if prior is None else job_creation.job_work_of(job_store,
                                                                   prior)

    reader.for_snapshot = job_task_reader
    reader.created_work = created_work
    reader.candidate_cap = candidate_cap
    reader.outputs = outputs
    from baton_v12.job_manager import submission
    reader.policy = lambda job_id: submission.job_of(job_store, job_id)["policy_digest"]
    from baton_v12.job_manager import manual, research
    reader.research_decision = lambda job_id, frozen, cause: research.owner_disposition(job_store, job_id, frozen, cause)
    reader.research = lambda job_id: manual.phase_for_execution(job_store, job_id)
    # 09Y (owner rule 2026-12-24, no special roles for stages): the MANUAL report's assignment context, composed by
    # the template stage's own composer (`native_handoffs.assignment_context`) from the selection the stage's own
    # reader names (`stage_execution.assignment_selection`); the operation differs only by its frozen key. A MANUAL
    # report Job is never handoff-capable, so no Authority is read.
    def assignment_context(stage, *, role, control, given, outputs):
        from baton_v12.job_manager import native_handoffs
        from tools import stage_execution
        return native_handoffs.assignment_context(
            job_store, control, None, role=role, job_id=stage["job_id"], stage_id=stage["stage_id"],
            stage_key=stage.get("kind"), episode=stage["episode"], outputs=outputs,
            selection=stage_execution.assignment_selection(job_store, stage.get("attempt_id"), given))
    reader.assignment_context = assignment_context
    from baton_v12.job_manager import scheduler
    reader.stage_record = lambda stage: scheduler.stage_record(job_store, stage)
    reader.delivering = lambda stage: scheduler.delivers(job_store, stage)
    return reader


def job_execution_reader(job_store):
    """A NARROW, READ-ONLY reader over an already-open Job owner.

    W156162, pinned 2026-09-13T01:58:25Z. The launch delivery carries a Job's
    configured ceilings, so the composition that authors it has to be able to
    ask which Job it is serving. Handing a worker the Job store would make every
    launch composition -- including the read-only observation the projection
    runs on every tick -- a Job-store reader, which is the separation the
    factory keeps.

    SO WHAT IS HANDED OVER IS THIS ONE QUESTION. The closure holds the store the
    factory already opened and answers `job_execution_context` and nothing else:
    no write, no migration, no Authority session, no engine, no credentials, and
    no way to reach the store itself. A caller can learn what a Job configured;
    it cannot learn anything else and it cannot change anything.

    It is a FUNCTION rather than a cached answer on purpose: a fresh process
    must obtain the same expected context, and a value remembered from admission
    would be a second account of a fact the Job owner holds.
    """
    def reader(*, job_id, attempt_id, runtime_input_digest,
               runtime_policy_digest):
        from baton_v12.job_manager import submission as job_submission

        return job_submission.job_execution_context(
            job_store, job_id, attempt_id=attempt_id,
            runtime_input_digest=runtime_input_digest,
            runtime_policy_digest=runtime_policy_digest)

    reader.for_snapshot = job_execution_reader
    # Job 0A9: and THE RUN'S PROVIDER-TURN CEILING every credential delivery must outlive, through the same owner.
    reader.ceiling = lambda run: user_credentials.RunCeiling.of_run(job_store, run)
    # 05J: AND THE ONE TEMP-SPACE CAPABILITY over the same owner, bound to the
    # worker's own workspace storage by the composition that uses it.
    reader.temp_space = lambda storage: _TempSpaceOwner(job_store, storage)
    return reader


def effective_engine_run(engine_run=None):
    """The engine runner this module would ACTUALLY use, named publicly.

    W103068 review 2026-09-11T02-06-10Z [P1]. `worker_operations` resolves
    `engine_run or _engine_run` privately, so a composer that passed its own
    `engine_run` through to a second consumer passed `None` whenever the caller
    had supplied nothing -- and the production `factory` supplies nothing. The
    integration runtime port then refused for want of an engine capability, on
    the one entry point that is supposed to work by default.

    IT IS THE SAME EXPRESSION AND NOT A SECOND OPINION. Injected overrides and
    ordinary defaults converge here by construction, which is exactly what the
    pinned design requires: one boundary answers what this module runs
    containers with, and `worker_operations` below resolves through it.
    """
    return engine_run or _engine_run


def worker_preflight(given, control_store, *, credential_provider=None,
                     engine_run=None):
    """The half of a worker deployment that needs no Authority.

    W103083 needs three workers over one Authority and one control store, and
    copying this into a second composer would be a second deployment opinion
    over the same security boundary -- which is exactly what the assembly
    boundary forbids. So it is parameterized rather than duplicated, and split
    at the Authority: this half is everything the engine, image, network and
    workspace group can refuse, and the half below is everything that needs an
    open Authority. The bootstrap deployment runs this one first, because it
    has nothing else to ask.

    IT IS NOT READ-ONLY, and W103083's review 2026-09-07T14-12-42Z [P1] is
    what made that worth saying out loud. It CONFIGURES the control store's
    workspace group and storage, certifies a runtime profile and constructs a
    credential home -- so a composer with checks of its own must decide
    whether they belong before this or after it, and the pooled one puts every
    check it can answer without writing anything first. See
    `stage_execution.operations_from`.

    Answers the credential provider, because that is the one thing built here
    that the half below needs.
    """
    _context_preflight(given, control_store)
    provider = credential_provider
    # Publication is deterministic and its validated configuration forbids
    # credential slots. Do not construct a provider for that role.
    if provider is None and given["launch_role"] != PUBLICATION_ROLE:
        if given["credential_sources"] is None:
            _refuse("the production credential provider requires an absolute "
                    "credential_sources registry path", category="refused",
                    code="capability")
        provider = UserCredentialSources(
            given["credential_sources"], max_bearer=credentials.MAX_BEARER)
    # W275774, DESIGN HOST-8 as amended by owner 279031: ONE ACTIVE MANAGER, AND THE
    # REFUSAL HAPPENS BEFORE ANYTHING IS WRITTEN.
    #
    # FIRST, and review 21:26:24Z is why it moved. The guard used to be taken after the
    # two configuring acts below, so a duplicate manager committed configuration into the
    # database the ACTIVE manager owns before being refused. HOST-8 requires the refusal
    # before work is dispatched or a managed resource is mutated, and a configuration
    # written into another manager's store is exactly such a mutation.
    #
    # The root comes from the deployment's own configuration document rather than from the
    # store, which is what makes this possible at all: nothing needs to be recorded before
    # the instance can be named.
    #
    # THE DESCRIPTOR OUTLIVES THIS CALL on purpose: the guard is held by the process for
    # as long as it is a manager, and a second composition inside this same process
    # answers the guard it already holds rather than a second lock.
    workspaces.hold_manager_instance(control_store, given["workspace_storage"])
    configure_workspace_group(control_store, given["workspace_group"])
    workspaces.configure_workspace_storage(control_store,
                                           given["workspace_storage"])
    certify_profile(control_store, "runtime", given["profile_name"],
                    given["profile_digest"])
    group = configured_workspace_group(control_store)
    # W194457, owner decision 2026-09-17: PREFLIGHT STARTS NO CONTAINER, and
    # there is no longer anything for it to activate.
    #
    # An earlier cut of this Work observed the engine's host-side identity
    # here. It HUNG the suite: this function is reached by bootstrap
    # composition, by staged worker composition and by result-judgment
    # composition, and its `engine_run` DEFAULTS to
    # `effective_engine_run(None)` -- `subprocess.run` on the real argv -- so
    # an observation here is a container start acquired silently by three
    # composers that are not launching anything.
    #
    # The owner then superseded the measurement entirely: the supported
    # host/container mapping is TRUSTED deployment configuration, documented at
    # `workspaces.SUPPORTED_IDENTITY_MAPPING`. What preflight does about
    # identity is what it already did -- construct the adapter's static half,
    # which mints the identity from the configured workspace group and refuses
    # a root manager or an unconfigured group before admission. That is a
    # structural configuration check and it reaches no engine.
    credentials.CredentialHome(given["credential_home"])
    # Construct the adapter's static half now.  No runtime or assignment root
    # exists yet, so two distinct absent placeholders are used only to force
    # the engine, identity, network and workspace-group checks before admission.
    OciAdapter(
        given["engine"], EnginePort(effective_engine_run(engine_run)),
        identity={"image_digest": given["image_digest"],
                  "profile_digest": given["profile_digest"],
                  "policy_digest": given["policy_digest"],
                  "adapter_digest": given["adapter_digest"]},
        assignment_roots={"inputs": os.path.join(given["workspace_storage"],
                                                  ".preflight-input"),
                          "workspace": os.path.join(
                              given["workspace_storage"],
                              ".preflight-workspace")},
        posture="execution", workspace_group=group,
        # W325695: AND THE SELECTED TOPOLOGY, HERE TOO. This is the static
        # structural half, so a `/6` configuration whose marker names another
        # topology -- or whose resolved identity disagrees with the document
        # -- is refused BEFORE admission rather than at the first start.
        layout_delivery=layout_delivery(given, group, idle_proof=lambda: layout_idle_proof(given, control_store)),
        network=given["network"], interactive=True)
    return provider


def layout_idle_proof(given, control_store):
    """Work 03E: proof that no runtime may hold this worker's delivered layout.

    Asked only by the serving preflight, AFTER `hold_manager_instance`: no
    other manager serves this instance, so an attempt `attempts.execution_inert`
    settles cannot start or resume. A provider worker has its own launch home,
    so its own attempts (and any not yet bound to a participant) are asked; a
    shared launch home asks every attempt. Answers the proof as a dict, or the
    evidence that blocks it as a sentence.
    """
    from baton_v12.worker_manager import attempts
    from datetime import datetime, timezone
    scope = given.get("participant") if given.get("schema") == PROVIDER_CONFIG_SCHEMA else None
    try:
        blockers = attempts.execution_blockers(control_store, participant=scope)
    except Exception as failure:                             # noqa: BLE001
        return f"the attempts could not be read ({type(failure).__name__}), so nothing is proven idle"
    if blockers:
        shown = ", ".join(f"{one['attempt_id']} ({one['execution_runtime']})" for one in blockers[:5])
        return (f"{len(blockers)} attempt(s) are not proven inert: {shown}"
                + (" and more" if len(blockers) > 5 else ""))
    return {"actor": "worker-manager preflight for " + str(given.get("participant")),
            "basis": "no attempt " + ("of " + str(scope) + " " if scope else "")
                     + "is live, uncertain or able to start, under the manager instance lock",
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")}


def temp_space_source(job_store):
    """05J: the pool temp-space bytes and the command that changes them,
    RESOLVED NOW, from the installed instance this deployment's Job store
    belongs to (`temp_space_ledger.installed_setting`: the instance whose
    `db/` holds the store, its setting document, and a command composed from
    its real installed paths). A deployment that is not an installed instance
    gets the default size and NO command, and every refusal then says plainly
    that no supported command changes it rather than printing a placeholder.
    """
    from baton_v12.job_manager import temp_space_ledger
    return temp_space_ledger.installed_setting(job_store)


# 05J: when the serving loop last walked an attempt's temp roots, and how
# often it may (`_TempSpaceOwner.due`). PACING ONLY: nothing is decided from
# it, and losing it (a restart) costs one extra read. Every enforcement fact
# -- the strike count, a decision the store could not take, the stop, the
# final measurement -- is on disk (`temp_space_ledger`, `temp_space.pending_*`).
_TEMP_SPACE_MEASURED = {}
# 05J round 8: terminal failure decisions NEITHER the Job store NOR the marker on
# the workspace storage could take, by (store, attempt): the last resort, so the
# manager that judged does not forget before one of the two takes the record.
_TEMP_SPACE_UNWRITTEN = {}
TEMP_SPACE_MEASURE_SECONDS = 10.0
# 05J: consecutive uncertain measurements of one attempt that fail it closed
# (the ledger's own constant; kept here under its round-6 name).
TEMP_SPACE_UNMEASURED_POLLS = 3


class _TempSpaceOwner:
    """05J: the narrow Job-store capability a worker composition is handed
    for its attempts' temp space -- look up, reserve (an attempt the
    scheduler did not reserve), release, record and read a terminal capacity
    failure, and journal and read the enforcement facts -- and nothing else.

    Round 7: IT KEEPS NOTHING IN MEMORY THAT DECIDES ANYTHING. Each answer is
    read from the Job store (or, for a decision the store could not take,
    from the manager-owned marker on the workspace storage), so a second
    owner over a reopened store answers exactly what the first one left."""

    def __init__(self, job_store, storage):
        from baton_v12.worker_manager import temp_space
        self._jobs = job_store
        self._storage = storage
        self.policy = temp_space.Policy(
            storage, lambda: temp_space_source(job_store))

    def new_run(self, job_id, attempt_id, authority=None, work_id=None):
        """05S: the commands that cancel this attempt's Run and re-run its Job
        (`account_identities.cancel_exit`), or {"note"} saying why none can
        be composed.

        Round 4 (T1): AND WHETHER `job replace-run` WOULD ACCEPT THAT RUN NOW,
        asked of the command's own standing checks
        (`run_replacement.acceptance`) and of nothing else: beside the pair,
        "refusals" (that function's sentences; absent when it accepts) or
        "unread" (why it could not be asked: a failed read is not a refusal),
        and "status", the command that reads it again. The caller prints the
        pair only when neither is there.

        Round 5: EVERY READ HERE IS INSIDE ONE ISOLATION, the first included
        (the selector, the Run's Job, the acceptance). Whichever fails, the
        answer is "unread" with its cause and NOTHING IS RAISED, so the
        refusal this completes is still recorded. The pair is then composed
        from `work_id`, the Job the attempt's own stage names, reading
        nothing, so status can still evaluate it later; where that cannot be
        done either (no selector, no Job) the answer carries no pair."""
        from baton_v12.job_manager import account_pause, run_replacement, worker_lock
        from tools import account_identities, command_errors
        given = dict(job_id=job_id, attempt_id=attempt_id, worker_id=None, act="05S:replace-run",
                     reason="the verifier temp directory of " + attempt_id + " was missing or invalid")
        selector = leave = refusals = None
        try:
            selector = worker_lock.selector_of(self._jobs)
            leave = account_identities.cancel_exit(self._jobs, selector, **given)
            if not leave.get("replace"):
                return leave
            refusals = run_replacement.acceptance(self._jobs, authority, work_id=account_pause.job_of_run(self._jobs, job_id), run=job_id)["refusals"]
        except Exception as failure:                        # noqa: BLE001 -- unproved, so not printed; and not kept
            unread = failure_cause(failure)
            try:
                if leave is None:
                    leave = account_identities.cancel_exit(self._jobs, selector, job=work_id, **given) if selector and type(work_id) is str and work_id else {}
                if leave.get("replace"):
                    leave["status"] = command_errors.command_text(["status", "--instance", str(selector)])
            except Exception:                               # noqa: BLE001 -- no pair, and the answer says so
                leave = {}
            return dict({name: leave[name] for name in ("cancel", "replace", "status") if leave.get("replace")}, unread=unread)
        leave["status"] = command_errors.command_text(["status", "--instance", str(selector)])
        return dict(leave, refusals=refusals) if refusals else leave

    def reservation(self, attempt_id):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.reservation_of(self._jobs, attempt_id)

    def reserve(self, attempt_id):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.reserve(self._jobs, attempt_id, self.policy)

    def live(self, attempt_id):
        """Whether this attempt may still be DELIVERED its temp space (its
        allocation is live, or it has none and no release). The accounting
        hold lasts longer: until `closed`."""
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.active(self._jobs, attempt_id)

    def closed(self, attempt_id):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.closed(self._jobs, attempt_id)

    def allocation_state(self, attempt_id):
        from baton_v12.job_manager import scheduler
        found = scheduler.allocation_of(self._jobs, attempt_id)
        return None if found is None else found["allocation_state"]

    def release(self, attempt_id, reclaimed, removed=None, retained=None, why=None, scratch=None):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.release(self._jobs, attempt_id, reclaimed, removed, retained, why, scratch)

    def emptied(self, attempt_id, removed, retained, why=None, scratch=None):
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.emptied, attempt_id, removed, retained, why, scratch)

    def released(self, attempt_id):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.released(self._jobs, attempt_id)

    def unreleased(self):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.unreleased(self._jobs)

    def remainders(self):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.remainders(self._jobs)

    def remaining(self):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.remaining(self._jobs)

    def emptying_intended(self, attempt_id, scratch):
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.emptying_intended, attempt_id, scratch)

    def settlement(self, attempt_id):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.settlement_of(self._jobs, attempt_id)

    def settlement_intended(self, attempt_id, reason):
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.settlement_intended, attempt_id, reason)

    def settlement_recorded(self, attempt_id, cleanup):
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.settlement_recorded, attempt_id, cleanup)

    def remainder_ended(self, attempt_id, observed):
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.remainder_ended, attempt_id, observed)

    def unstarted_intended(self, attempt_id, reason):
        """05S: the unstarted recovery's intent; None when the store cannot take it."""
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.unstarted_intended, attempt_id, reason)

    def unstarted_refused(self, attempt_id, why):
        """05S: that the unstarted recovery was refused, and why (best effort:
        the refusal is raised to the caller whether or not this is recorded)."""
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.unstarted_refused, attempt_id, why)

    def unstarted_carried(self, attempt_id):
        """05S: the unstarted recovery's outcome; None when the store cannot take it."""
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.unstarted_carried, attempt_id)

    def verifier_refused(self, attempt_id, message, exits):
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.verifier_refused, attempt_id, message, exits)

    def unstarted_of(self, attempt_id):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.unstarted_of(self._jobs, attempt_id)

    def _key(self, attempt_id):
        return (getattr(self._jobs, "database", None) or id(self._jobs), attempt_id)

    def due(self, attempt_id):
        """Whether a paced measurement of this attempt is due (at most one
        tree walk per `TEMP_SPACE_MEASURE_SECONDS` since its last read)."""
        import time
        last = _TEMP_SPACE_MEASURED.get(self._key(attempt_id))
        return last is None or time.monotonic() - last >= TEMP_SPACE_MEASURE_SECONDS

    def read(self, attempt_id):
        """Note that this attempt is being read now (pacing only)."""
        import time
        if len(_TEMP_SPACE_MEASURED) > 4096:
            _TEMP_SPACE_MEASURED.clear()
        _TEMP_SPACE_MEASURED[self._key(attempt_id)] = time.monotonic()

    def _journalled(self, act, *operands, **named):
        """One journal write; None when the store cannot take it now (a full
        disk), which every caller treats as NOT recorded."""
        import sqlite3
        try:
            return act(self._jobs, *operands, **named)
        except (sqlite3.Error, OSError):
            return None

    def strikes(self, attempt_id):
        """The CONSECUTIVE unmeasurable reads of this attempt the Job store
        holds (so a restart resumes the count)."""
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.strikes(self._jobs, attempt_id)

    def strike(self, attempt_id):
        """Journal one more; the count it makes, or None when the store
        could not take it (the caller fails closed)."""
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.strike, attempt_id)

    def cleared(self, attempt_id):
        """A measurement succeeded: close the strike run. A run the store
        cannot close stays open, and the attempt unresolved."""
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.cleared, attempt_id)

    _STOP_KEPT = (("accepted", "stop-accepted"), ("confirmed", "stop-confirmed"))

    def stop(self, attempt_id):
        """The stop of this attempt: {intended, accepted, confirmed}, each
        the runtime id or None -- THE JOURNAL'S ROWS AND EVERY ENGINE ANSWER
        KEPT FOR IT (round 8, rule W). An answer the store could not take
        when it was given stands from its marker, and its row is written
        here, on whichever read comes first after the store takes writes
        again (a restarted manager's included)."""
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        found = self._journalled(temp_space_ledger.stop_of, attempt_id) \
            or {"intended": None, "accepted": None, "confirmed": None}
        for name, kind in self._STOP_KEPT:
            kept = temp_space.pending_of(self._storage, attempt_id, kind)
            if kept is None:
                continue
            runtime_id = kept.get("runtime_id")
            if found[name] is None and type(runtime_id) is str and runtime_id:
                found[name] = runtime_id
                if self._journalled(temp_space_ledger.stop_answered, attempt_id, runtime_id,
                                    accepted=name == "accepted", quiescent=name == "confirmed") is None:
                    continue            # still not recorded: the marker stays
            # Recorded now, already recorded, or a marker that could not even
            # hold the runtime id (the engine is simply asked again).
            temp_space.pending_cleared(self._storage, attempt_id, kind)
        return found

    def stop_intended(self, attempt_id, runtime_id):
        """Journal the stop BEFORE the engine is asked. A store that cannot
        take it does not hold the stop back: stopping is the one act that is
        safe unjournalled, and the engine's answer is journalled after."""
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.stop_intended, attempt_id, runtime_id)

    def stop_answered(self, attempt_id, runtime_id, *, accepted, quiescent):
        """Record what the ENGINE answered. Round 8, rule W: AN ANSWER THAT
        WAS RECEIVED IS NEVER LOST TO A FAILED WRITE. Each fact the journal
        could not take is kept in a manager-owned marker on the workspace
        storage (`temp_space.pending_put`), where `stop` reads it -- so it
        is honoured at once and by a restarted manager -- and its row is
        written by the first later read the store accepts."""
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        for (name, kind), true in zip(self._STOP_KEPT, (accepted, quiescent)):
            if true and self._journalled(temp_space_ledger.stop_answered, attempt_id, runtime_id,
                                         accepted=name == "accepted", quiescent=name == "confirmed") is None:
                temp_space.pending_put(self._storage, attempt_id, {"runtime_id": runtime_id}, kind)
        return self.stop(attempt_id)

    def finalize(self, attempt_id, outcome, total, held, ceased):
        from baton_v12.job_manager import temp_space_ledger
        return self._journalled(temp_space_ledger.finalize, attempt_id, outcome, total, held, ceased)

    def final(self, attempt_id):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.final_of(self._jobs, attempt_id)

    def concluded(self, attempt_id):
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.concluded(self._jobs, attempt_id)

    def verdict(self, attempt_id):
        """The DURABLE verdict: `within`, `over`, `unmeasurable` or None."""
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.verdict_of(self._jobs, attempt_id)

    def judged(self, attempt_id):
        """Whether the store holds this stopped attempt's COMPLETE last
        word: a final measurement that says `within`, or a verdict of `over`
        or unmeasurable TOGETHER WITH its failure row. Nothing is removed or
        released on less (round 8, rule W)."""
        from baton_v12.job_manager import temp_space_ledger
        verdict = temp_space_ledger.verdict_of(self._jobs, attempt_id)
        return verdict == "within" or (verdict is not None
                                       and temp_space_ledger.failure_of(self._jobs, attempt_id) is not None)

    def recorded_failure(self, attempt_id):
        """The terminal failure AS A JOB-STORE ROW, or None (a decision that
        still waits for the store is not one)."""
        from baton_v12.job_manager import temp_space_ledger
        return temp_space_ledger.failure_of(self._jobs, attempt_id)

    def unrecorded(self, attempt_id):
        """Whether a decision about this attempt, or an engine answer, still
        waits for the store (its marker is on disk, or -- when not even the
        marker could be written -- this process holds it)."""
        from baton_v12.worker_manager import temp_space
        return (temp_space.pending_of(self._storage, attempt_id) is not None
                or self._key(attempt_id) in _TEMP_SPACE_UNWRITTEN
                or any(temp_space.pending_of(self._storage, attempt_id, kind) is not None
                       for _name, kind in self._STOP_KEPT))

    def fail(self, attempt_id, source, detail, fix):
        """Record the terminal failure. A store that cannot take it now (a
        full disk) leaves the decision in the manager-owned marker on the
        workspace storage (`temp_space.pending_put`), never only in this
        process: `failure` reads it back, after a restart too, and writes
        the row as soon as the store takes it.

        Round 8, rule W: THE DECISION IS ANSWERED AND KEPT WHATEVER COULD BE
        WRITTEN. When neither the row nor the marker could be made, this
        process still holds it (`_TEMP_SPACE_UNWRITTEN`, the last resort
        under two durable media) so no later read of the same manager takes
        the attempt for unjudged; a restarted manager measures it again,
        and a stopped attempt passes only on a durable `within`."""
        import sqlite3
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        try:
            found = temp_space_ledger.fail(self._jobs, attempt_id, source, detail, fix)
        except (sqlite3.Error, OSError):
            found = temp_space_ledger.failure(attempt_id, source, detail, fix)
            if not temp_space.pending_put(self._storage, attempt_id, found):
                if len(_TEMP_SPACE_UNWRITTEN) > 4096:
                    _TEMP_SPACE_UNWRITTEN.clear()
                _TEMP_SPACE_UNWRITTEN[self._key(attempt_id)] = found
            return found
        temp_space.pending_cleared(self._storage, attempt_id)
        _TEMP_SPACE_UNWRITTEN.pop(self._key(attempt_id), None)
        return found

    def failure(self, attempt_id):
        """The terminal failure: the row; else a decision kept for the store
        (the marker), which is written now if the store takes it and stands
        either way. A marker that could hold no document (the disk was too
        full even for that) still fails the attempt, saying so.

        Round 8, rule W: ELSE THE FAILURE A DURABLE VERDICT OWES. A final
        measurement that says `over`, or a final strike, fails the attempt
        even when its failure row and its marker were both lost
        (`temp_space_ledger.owed_failure`): the failure is derived from the
        verdict, answered, and its row written here. So does a decision
        only this process still holds."""
        from baton_v12.job_manager import temp_space_ledger
        from baton_v12.worker_manager import temp_space
        found = temp_space_ledger.failure_of(self._jobs, attempt_id)
        if found is not None:
            temp_space.pending_cleared(self._storage, attempt_id)
            _TEMP_SPACE_UNWRITTEN.pop(self._key(attempt_id), None)
            return found
        pending = temp_space.pending_of(self._storage, attempt_id)
        if pending is None:
            pending = temp_space_ledger.owed_failure(self._jobs, attempt_id) \
                or _TEMP_SPACE_UNWRITTEN.get(self._key(attempt_id))
            if pending is None:
                return None
        try:
            pending = temp_space_ledger.failure(attempt_id, pending.get("source"), pending.get("detail"),
                                                pending.get("fix"))
        except ContractRefusal:
            pending = temp_space_ledger.failure(
                attempt_id, "manager-measured",
                f"the manager judged attempt {attempt_id} failed on its temporary space while neither the Job "
                f"store nor the marker document could be written (a full disk); only the marker was kept", None)
        return self.fail(attempt_id, pending["source"], pending["detail"], pending["fix"])


def worker_operations(given, control_store, authority, provider, *,
                      engine_run=None, clock=None, checkpoint=None,
                      dispose=None, stage=None, judgment_document=None,
                      workload_document_name=None,
                      execution_context=None, job_task=None, activity=None,
                      permission_policy=None,
                      lifetime_policy=None, worker_id=None, works=None, sessions=None):
    """The half that needs an Authority, over one the CALLER owns.

    `sessions` decides a provider-session resume for a worker that has no stage
    composition (a MANUAL operation's): every stage, an operation by its frozen
    stage key, takes the one decision path (owner ruling 2026-12-24). It
    defaults to `stage`.

    `works` is the Works this worker is composed to serve, when its composer
    knows them better than the installed manifest does (W386365): a pool whose
    Jobs were each created under their own Work serves none of them under the
    Work its manifests were installed against, so that one need not exist.
    `None` is every other caller, and proves the installed Work as before.

    `dispose` is what makes this reusable by a pool. A single-worker
    deployment hands its own `authority.dispose`, because it opened that
    handle and nobody else holds it; a pooled composer hands something that
    does NOT dispose, because one shared Authority released by the first
    worker to be torn down would take the other two with it.

    `stage` is what makes it reusable by a STAGE. It is the composition that
    answers what this worker mounts and how its attempt ends; `None` is the
    bootstrap deployment, which mounts its nominated source and ends through
    the configured v11 review Route. See `_SingleWorker.__init__`.
    """
    if given.get("provider_context") is not None and stage is None:
        _refuse("required provider context lacks its staged implementation owner")
    if authority.principal_of(given["participant"]) != given["principal"]:
        _refuse("the configured participant resolves to another principal",
                category="refused", code="capability")
    from baton_v12.job_manager import research
    if not research.report_only(given):
        for work_id in ([given["input_manifest"]["work_ref"]["work_id"]]
                        if works is None else works):
            projected = authority.project_work(work_id)
            if projected is None or projected["authority_uuid"] != given["authority_uuid"]:
                _refuse("the configured bootstrap Work is absent from this "
                        "Authority", category="refused", code="precondition")
    elif job_task is None:
        _refuse("a research worker requires its selected assignment reader")
    # ONE MINTED SESSION, TWO NARROW VIEWS OF IT. W125032: the deployment keeps
    # the plain forwarder for its own calls, and the manager's port is handed
    # the one that translates a concrete claim refusal into this manager's
    # closed vocabulary. Nothing new is minted and neither view widens the
    # other; see `_ManagerClaimSession`.
    minted = authority.session(given["participant"])
    session = _AuthoritySession(minted)
    port = AuthorityPort(_ManagerClaimSession(minted), claim_signature)
    # Authority bootstrap and the provider registry are deployment-side
    # capabilities.  The runtime composer gets neither path; it receives
    # only the already-minted restricted port and provider callable.
    runtime = {member: value for member, value in given.items()
               if member not in ("authority_store", "principal",
                                 "credential_sources")}
    worker = _SingleWorker(
        runtime, control_store, port, credential_provider=provider,
        engine_run=effective_engine_run(engine_run), session=session,
        clock=clock,
        checkpoint=checkpoint, stage=stage, worker_id=worker_id, sessions=sessions,
        judgment_document=judgment_document,
        workload_document_name=workload_document_name,
        execution_context=execution_context, job_task=job_task,
        permission_policy=permission_policy,
        lifetime_policy=lifetime_policy,
        # W61599: THE DEPLOYMENT'S ONE INGESTION HELPER, handed to every worker
        # it composes. The helper is per STORE and not per worker, so what a
        # worker receives is the enqueue and never the helper itself -- a
        # worker that could stop it would be a worker that could take the
        # diagnostic away from the deployment's other workers.
        activity=activity)
    return _Operations(
        control_store, port, mint_bearer=_bearer,
        deliver_bearer=worker.delivered, start_runtime=worker.start,
        # W81857: THE THREE EXCHANGE CAPABILITIES, supplied separately
        # because they are three different authorities. Reading is a pure
        # observation the projection performs on every tick for every
        # stage; publishing the command is the one act that commits this
        # attempt to a provider turn; ending it freezes, takes custody of
        # and hands on somebody's work.
        observe_exchange=worker.observed_exchange,
        dispatch_exchange=worker.command,
        conclude_attempt=worker.ending,
        # W85500: THE FOURTH, AND IT IS SERVING-ONLY. It records, so no
        # status surface gets it; the observation-only composition is
        # built without it for exactly that reason.
        refresh_runtime=worker.refresh_runtime,
        worker=worker,
        dispose=dispose if dispose is not None else authority.dispose)


def _judged_job(subject):
    """The Job that owns the result this judgment is about.

    W156162, review 2026-09-13T03:50:23Z. Read from the OWNER'S OWN SUBJECT --
    `Integration` composes it from the reconciled result account -- and not
    inferred from an ordinary stage allocation this execution does not have, nor
    taken from a carrier, which a judgment is never handed.
    """
    held = subject.get("job_id")
    if type(held) is not str or not held:
        _refuse("a derived judgment names the Job its own judged result "
                "belongs to; this subject names none",
                category="refused", code="precondition")
    return held


def failure_cause(failure):
    """05S review r1: one failure's cause, for a recovery's journal: a refusal's
    own words (this manager's or the Authority's), else the fault's type and text."""
    said = getattr(failure, "message", None)
    if type(said) is str and said:
        return said
    return f"{type(failure).__name__}: {failure}" if str(failure) else type(failure).__name__


def judgment_identity(given, subject, worker_id):
    """05S: THE ONE IDENTITY OF A JUDGMENT, from what was dispatched (`subject`,
    its `kind` included) and the judge configured to answer it. Derived, so a
    recovery can tell WHOSE reservation it looks at before composing anything;
    `JudgmentExecution` names its attempt and its offer by it."""
    return digest({"subject": subject, "worker_id": worker_id,
                   "participant": given["participant"],
                   "input": given["input_manifest"]["manifest_digest"],
                   "policy": given["policy_digest"],
                   "profile": given["profile_digest"]})[7:]


def judgment_failure(control, given, subject, attempt_id, jobs=None):
    """05S round 7 (owner 2026-12-17): WHY ONE DERIVED-RESULT JUDGMENT IS
    GIVEN UP, or None while it is not -- the judgment's reading of the one
    funnel (`failure_analysis.given_up`), with what a valid success of a
    judgment is (`JudgmentExecution.frozen_result`). READ ONLY, from the
    control store and accepted custody, so the manager's tick and a status
    reader get the same answer. `given` is the judge's configured deployment
    and `subject` what it was dispatched over, its kind included. 06L (owner
    2026-12-17): no exception -- a completed result held for its model
    attribution is no valid success either."""
    from baton_v12.job_manager import failure_analysis

    def valid(_frozen):
        found = claimed_offers_for(control, attempt_id)
        if len(found) != 1:
            _refuse(f"attempt {attempt_id!r} has {len(found)} claimed offers; a judgment is bound to exactly one",
                    category="refused", code="precondition")
        JudgmentExecution.frozen_result(control, given, subject, attempt_id, found[0])
    return failure_analysis.given_up(control, attempt_id, valid, jobs)


# 06L: the cleanup-axis values that are terminal (`attempts.TRANSITIONS`): an
# ending whose cleanup reached one of them has nothing left to drive.
ENDED_CLEANUP = ("complete", "retained", "failed")


def _unshown(operations, intent):
    """06L round 5: the wait of an ID-less start whose label matches Docker
    has not shown stopped, with the exact command that removes them."""
    running = (getattr(getattr(operations, "_worker", operations), "_still_shown", None) or {}).get(intent["attempt_id"])
    if not running:
        return ""
    return (f"; Docker has not shown every container carrying its labels stopped or gone yet (still running: "
            f"{', '.join(running)}); each is ordered stopped and Docker is asked again at the next poll, and "
            f"`docker rm -f {' '.join(running)}` removes them")


def _shown_ended(operations, intent, state):
    """06L round 5: Docker has shown this attempt's runtime stopped or gone --
    `quiescent` or `destroyed`, or an ID-less `cancel-requested` whose every
    label match Docker showed stopped or gone (journalled by
    `_resolved_start`) or whose start was never submitted. An ID-less
    `cancel-requested` by itself is never proof (`attempts._unconfirmed_cancel`)."""
    axis = state.get("execution_runtime")
    if axis in ("quiescent", "destroyed"):
        return True
    return (state.get("runtime_id") is None and axis == "cancel-requested"
            and not attempts._unconfirmed_cancel(operations.control, intent["attempt_id"]))


def unphased_ending(operations, intent, given_input, what, *, launch):
    """06L (owner 2026-12-17): THE ONE ENDING OF AN ATTEMPT THAT IS NO PHASE OF
    A RUN -- a failure analysis or a derived-result judgment -- polled by its
    execution. Answers None while it is a wait, and the attempt's runtime
    record once there is nothing left to drive. Whether the attempt is a
    valid success or is given up is never decided here: the one funnel
    (`failure_analysis.given_up`) reads that from the records, and it depends
    only on Docker having shown the runtime stopped or gone and on there being
    no valid success.

    DOCKER IS ASKED FIRST. A runtime it shows stopped or gone is never
    launched or commanded again -- after a restart too, whatever the ending
    left behind (an exchange already torn down, a cleanup pending or
    failed). Otherwise the attempt is launched (`launch`) and commanded, and
    a running runtime that has not answered is a wait. An answered one is
    concluded. EVERY OTHER ENDING of a stopped runtime -- nothing answered, an
    exchange ended faulted or lost, a conclusion that refused or did not
    settle -- is settled with the existing settlement of an exact stopped
    runtime (`settle_ended_attempt`: terminal retained, container retired,
    cleanup axis settled, scratch emptied). THAT IS CLEANUP, DRIVEN HERE AND
    REPORTED HERE: a settlement that cannot finish refuses naming why, is
    tried again at the next poll, and never postpones the give-up or the
    temp-space release (the sweep releases a stopped attempt's reservation
    once its final measurement is durable)."""
    import sqlite3
    operations.refresh_runtime(intent)
    view = operations.observe(intent)
    state = view["runtime"] or {}
    if state.get("cleanup") in ENDED_CLEANUP:
        return state
    ended = _shown_ended(operations, intent, state)
    failed = view["start_failure"] or view["preparation_failure"]
    if failed is None and not ended:
        if state.get("runtime_id") is None and state.get("execution_runtime") not in (None, "not-started"):
            # 06L round 3: A START WHOSE CONTAINER DOCKER HAS NOT IDENTIFIED YET
            # (its submitter died; `refresh_runtime` asked Docker above and could
            # not settle it) is a wait. It is never started a second time.
            return None
        launch()
        operations.dispatch(intent, given_input)
        operations.refresh_runtime(intent)
        view = operations.observe(intent)
        state = view["runtime"] or {}
        ended = _shown_ended(operations, intent, state)
    terminal = (view["exchange"] or {}).get("terminal")
    if failed is not None:
        if not ended:
            _refuse(f"{what} failed preparation or start: " + str(failed["failure"]["message"])
                    + (_unshown(operations, intent) if state.get("runtime_id") is None
                       else "; its runtime is not confirmed stopped yet"),
                    category="refused", code="precondition")
        cause = "it failed preparation or start: " + str(failed["failure"]["message"])
    elif terminal is None and not ended:
        return None
    elif terminal is None or terminal["ending"] != "answered":
        cause = "it did not answer its command (" + (
            "its runtime ended with no answer" if terminal is None else f"its exchange ended {terminal['ending']}") + ")"
    else:
        try:
            held = operations.conclude(intent, given_input)
            cause = "its answered ending did not settle" + (
                f" ({held['reason']})" if type(held) is dict and type(held.get("reason")) is str else "")
        except (ContractRefusal, OSError, subprocess.TimeoutExpired, sqlite3.Error) as refused:
            cause = "its answered ending refused: " + (getattr(refused, "message", None) or str(refused) or type(refused).__name__)
        operations.refresh_runtime(intent)
        state = operations.observe(intent)["runtime"] or {}
        if state.get("cleanup") in ENDED_CLEANUP:
            return state
        ended = _shown_ended(operations, intent, state)
    unfinished = "its runtime is not confirmed stopped yet"
    if ended:
        # 05J round 8: an attempt the manager ended on its temp space is settled by
        # that failure's own journalled settlement, and refused naming its cause.
        operations.temp_space_failure_refused(intent)
    if ended and state.get("runtime_id") is not None:
        try:
            operations.settle_ended_attempt(stage=intent, retire_stopped=True)
            return operations.observe(intent)["runtime"]
        except (ContractRefusal, OSError, subprocess.TimeoutExpired, sqlite3.Error) as failure:
            unfinished = "its cleanup is not settled yet: " + (getattr(failure, "message", None) or str(failure) or type(failure).__name__)
    elif ended:
        # NO RUNTIME WAS EVER ATTACHED: a refused preparation or start. Nothing
        # is left to settle; the funnel gives it up from the recorded failure.
        unfinished = None
    _refuse(f"{what} ended without a valid success: {cause}" + ("" if unfinished is None else "; " + unfinished),
            category="refused", code="precondition")


class JudgmentExecution:
    """One configured judge, using the ordinary worker lifecycle end to end.

    The intent identifies a separate Authority Work and execution, not a Job
    stage or pool allocation. Only frozen, collected output can answer it.
    """

    def __init__(self, given, control, authority, provider, *, worker_id,
                 subject, source, engine_run=None, clock=None,
                 execution_context=None, admission_gate=None):
        self.control = control
        # 05U: asked before this judgment's FRESH admission, and again before
        # its delivery (round 3, U2: a replay is bound to the admitted
        # identity). A judgment whose runtime started is never asked.
        self.admission_gate = admission_gate
        self.subject = dict(subject)
        self.given = dict(given, source_nomination=source_boundary.nominate_source(source))
        self.document = json.dumps(subject, sort_keys=True, separators=(",", ":")).encode()
        identity = judgment_identity(given, subject, worker_id)
        self.intent = {"stage_id": "judgment-" + identity,
                       "attempt_id": "judgment-" + identity,
                       "offer_id": "judgment-offer-" + identity,
                       "kind": "review", "work_id": given["input_manifest"]["work_ref"]["work_id"],
                       "profile_name": given["profile_name"],
                       "profile_digest": given["profile_digest"],
                       # W156162: THE JOB THIS JUDGMENT'S OWN SUBJECT NAMES. A
                       # derived judgment has no ordinary stage row and no pool
                       # allocation to read a Job from, and it is handed no
                       # carrier -- the owning Job is the one the RESULT this
                       # judgment is about belongs to, which is what
                       # `Integration`'s own subject states. It rides on the
                       # intent because the intent is what this execution's
                       # launch is composed from.
                       "job_id": _judged_job(subject)}
        # THE RETAINED INTENT, and it is what the launch states as the runtime
        # half: not the Job's submitted identities, but what THIS judge was
        # actually given -- the configured manifest this execution mounts and
        # the policy it runs under, which `_claim` compares its claimed offer
        # against. Two facts, both stated, neither invented.
        #
        # W202663: IT IS ALSO THE OPERAND `_matches` READS AS A JOB, and that
        # is why the projection appears in a document about a runtime. `poll`
        # hands this dictionary to `operations.admit` in the Job's place -- a
        # derived judgment has no stage row and no pool allocation to read a
        # real Job from -- so its `input_digest` is compared by the rule that
        # compares a JOB's. Left as the whole manifest digest it refused every
        # derived judgment against the judge's own configuration, which is the
        # one shape that cannot be a mismatch.
        #
        # THE RUNTIME HALF IS NOT LOST. `_claim` reads the same projection off
        # the offer this judgment mints for itself, and what the LAUNCH states
        # as the runtime input is composed separately, from
        # `given["input_manifest"]["manifest_digest"]`, where it always was.
        self.input = {"input_digest": offered_job_input(
                          control, self.intent["offer_id"],
                          given["input_manifest"],
                          "this derived judgment's configured input"),
                      "policy_digest": given["policy_digest"]}
        self.operations = worker_operations(
            self.given, control, authority, provider, engine_run=engine_run,
            dispose=lambda: None, judgment_document=self.document, clock=clock,
            execution_context=execution_context, worker_id=worker_id)

    def poll(self):
        operations, intent = self.operations, self.intent
        for act in ("admit", "claim"):
            if operations.receipt_of(operations.canonical_operation(act, intent["offer_id"])) is None:
                if act == "admit":
                    if self.admission_gate is not None:
                        # 05U: no new attempt on a paused account.
                        self.admission_gate(intent["attempt_id"], job_id=intent["job_id"])
                    operations.admit(intent, self.input)
                else:
                    operations.claim(intent)
        state = operations.observe(intent)["runtime"]
        if (state is None or state["cleanup"] not in ENDED_CLEANUP) and unphased_ending(
                operations, intent, self.input, "the derived-result judge", launch=lambda: self._launch(state)) is None:
            return None
        # 05J round 8: an attempt the manager ended on its temp space
        # (`_temp_space_failure_settled`) says so, not "no frozen result".
        operations.temp_space_failure_refused(intent)
        return self.result()

    def _launch(self, state):
        if state is None or state["runtime_id"] is None:
            if self.admission_gate is not None:
                # 05U round 3 (U2): nothing is delivered under an identity other than the admitted one.
                self.admission_gate(self.intent["attempt_id"], job_id=self.intent["job_id"])
            self.operations.launch(self.intent, self.input)

    def result(self):
        # Bind even on recovery, when the runtime and writable output are gone.
        row = self.operations._worker._claim(self.intent)
        return self.frozen_result(self.control, self.given, self.subject, self.intent["attempt_id"], row)

    @staticmethod
    def frozen_result(control, given, subject, attempt_id, row):
        """05S round 7: WHAT A VALID SUCCESS OF ONE JUDGMENT IS, read from the
        control store and accepted custody alone, so the serving poll and a
        status reader ask the same question (`judgment_failure`). `given` is
        the judge's configured deployment, `subject` what it was dispatched
        over and `row` its one claimed offer. Refuses unless the attempt
        froze a completed result in accepted custody whose report is a
        closed verdict about that subject; answers the adopted judgment."""
        from baton_v12.worker_manager import assignment_of, frozen_output_of
        from baton_v12.worker_manager.intake import intake_receipt_of

        fixed = assignment_of(control, attempt_id)
        frozen = frozen_output_of(control, attempt_id)
        receipt = intake_receipt_of(control, attempt_id)
        if frozen is None or frozen["disposition"] != "completed":
            _refuse("a judgment needs a completed frozen result in accepted custody",
                    category="refused", code="precondition")
        # 06L: the attribution hold is said first, as the reason this result was never taken into custody.
        from baton_v12.worker_manager import model_attribution
        attribution_hold = model_attribution.held(model_attribution.assess(control, attempt_id, frozen))
        if attribution_hold is not None:
            _refuse("its model attribution is held: " + attribution_hold["reason"], category="refused", code="precondition")
        if receipt is None or receipt["custody"] != "accepted":
            _refuse("a judgment needs a completed frozen result in accepted custody",
                    category="refused", code="precondition")
        result = load_manifest(control, frozen["manifest_digest"], "resultManifest")
        expected = {"work_ref": given["input_manifest"]["work_ref"],
                    "participant": given["participant"],
                    "generation": row["claim_generation"]}
        fixed_ref = {"work_ref": {"authority_uuid": fixed["authority_uuid"], "work_id": fixed["work_id"]},
                     "participant": fixed["participant"], "generation": fixed["generation"]}
        if (result is None or result["assignment_ref"] != expected
                or fixed_ref != _assignment(row)
                or result["result_id"] != frozen["result_id"]
                or receipt["assignment"] != fixed_ref
                or receipt["result_id"] != frozen["result_id"]
                or receipt["manifest_digest"] != frozen["manifest_digest"]):
            _refuse("the judgment result, custody and assignment disagree", code="digest")
        outputs = {one["name"]: one for one in result["outputs"]}
        namespace = "baton.checkpoint-review/1"
        for name in ("findings", "logs"):
            if (name not in outputs or outputs[name].get("status") != "present"
                    or outputs[name].get("artifact") is None or outputs[name].get("content_manifest") is None):
                _refuse("the judgment did not freeze both findings and logs")
            output = outputs[name]
            artifacts = [one for one in receipt["artifacts"] if one["artifact_id"] == output["artifact"]["artifact_id"]]
            if len(artifacts) != 1 or artifacts[0]["content_digest"] != output["content_manifest"]["tree_digest"]:
                _refuse("the judgment output and accepted custody disagree", code="digest")
        if any(namespace in (one.get("result_metadata") or {}) for name, one in outputs.items() if name != "findings"):
            _refuse("a judgment carries competing report claims")
        claim = (outputs["findings"].get("result_metadata") or {}).get(namespace)
        if type(claim) is not dict or set(claim) != {"verdict", "base", "head", "tree"}:
            _refuse("the frozen judgment report carries no closed review claim")
        if (claim["base"] != subject["source_base"]
                or claim["head"] != subject["candidate"]
                or claim["tree"] != subject["tree"]):
            _refuse("the frozen judgment describes another candidate", code="digest")
        if claim["verdict"] not in ("accepted", "rejected", "changes-requested"):
            _refuse("the frozen judgment carries an unknown verdict")
        # Read the report from accepted custody, never from the former writer
        # directory. Its bytes must still match the frozen content manifest.
        from urllib.parse import unquote, urlsplit
        artifact_id = outputs["findings"]["artifact"]["artifact_id"]
        artifact = next(one for one in receipt["artifacts"] if one["artifact_id"] == artifact_id)
        locator = urlsplit(artifact["custody_locator"])
        if locator.scheme != "file" or locator.netloc or locator.query or locator.fragment:
            _refuse("this judgment consumer reads local accepted report custody")
        entries = [one for one in outputs["findings"]["content_manifest"]["entries"] if one["path"] == "report.json"]
        if len(entries) != 1 or entries[0]["bytes"] > MAX_CONFIG_BYTES:
            _refuse("the frozen judgment has no bounded report.json")
        try:
            descriptor = os.open(os.path.join(unquote(locator.path), "report.json"), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            _refuse("the accepted judgment report is unavailable", code="path")
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                _refuse("the retained judgment report is not a regular file")
            raw = os.read(descriptor, entries[0]["bytes"] + 1)
        finally:
            os.close(descriptor)
        if len(raw) != entries[0]["bytes"] or digest_of_bytes(raw) != entries[0]["content_digest"]:
            _refuse("the retained judgment report differs from frozen custody", code="digest")
        try:
            report = json.loads(raw)
        except (ValueError, UnicodeError):
            _refuse("the retained judgment report is not JSON")
        if (type(report) is not dict or set(report) != {"schema", "verdict", "findings"}
                or report["schema"] != "baton.review-report/1"
                or report["verdict"] != claim["verdict"] or type(report["findings"]) is not str):
            _refuse("the retained judgment report and its frozen claim disagree")
        return {"subject": subject, "attempt_id": attempt_id,
                "assignment": fixed, "verdict": claim["verdict"],
                "result_id": frozen["result_id"],
                "result_digest": frozen["manifest_digest"],
                "receipt_digest": receipt["receipt_digest"]}


class _Observation:
    """W85500: the durable exchange reader, composed from NOTHING ELSE.

    WHAT IT IS FOR. `tools.job_manager status` could never report a worker's
    terminal, because `_ReadOnly` has no exchange read at all -- so the
    run6 faulted terminal sat on disk, correlated and readable, while the one
    command an operator runs printed `exchange: null`. The parser was not the
    problem; nothing had been given a way to look.

    WHAT IT DELIBERATELY IS NOT. `operations_from` configures the workspace
    group and storage on the control store, certifies a profile, constructs a
    credential home, opens an Authority and mints a session -- and hands back
    an object carrying mint, delivery, start, dispatch, ending and pass. This
    class does none of that and carries none of it. It reads immutable
    configuration, it reads the already-open control store, and it adopts
    launch material from disk.

    IT HOLDS NO CONTROL STORE WRITE AND NO ENGINE. There is no runtime refresh
    here on purpose: reconciling RECORDS what it saw, and a status command
    that recorded would be a read that mutates. Runtime freshness belongs to
    the serving loop.
    """

    def __init__(self, document, control_store, *, job_store=None,
                 roles=("implementation",), worker_id=None):
        self.worker_id = worker_id
        given = _held(document, roles=roles)
        # THE JOB STORE IS ACCEPTED AND NOT READ, exactly as `operations_from`
        # accepts it: every factory has the same public shape.
        #
        # AN EARLIER DRAFT OF THIS CLASS COMPARED THE STORE'S AUTHORITY
        # BINDING against the configured one, and that check has been removed
        # rather than kept. It was written while W83781's candidate was in
        # this checkout, and it reads `JobStore.authority_uuid` -- an
        # attribute W83781 introduces and which this Work's declared base does
        # not have. On this base `getattr` answers `None`, so the comparison
        # would have refused EVERY observation, including every correct one.
        #
        # THE ORDERING IS THE REASON IT STAYS OUT. W83781 is ordered behind
        # this Work rather than integrated over it, so a candidate here must
        # not depend on it. The binding belongs to that Work's boundary and
        # is its to enforce, in `operations_from` and in the store itself.
        #
        # W83781 IS NOW INTEGRATED OVER W85500, WHICH SUPERSEDES THE ORDERING
        # SENTENCE ABOVE AND NOT THE DECISION. The check still stays out, for
        # a reason that is now measurable rather than provisional:
        # `JobStore.open` REQUIRES the Authority operand and refuses a store
        # bound to another one without touching it, so by the time a store
        # reaches this factory its binding has already been proved against
        # what the operator named. What `operations_from` compares is a second
        # question -- the CONFIGURATION's Authority against the store's -- and
        # it compares it because everything after that line WRITES. This one
        # reads. A configuration naming another Authority reaches another
        # Authority's launch home, where this store's namespaced attempt ids
        # do not exist, so the answer is `exchange: null` rather than a
        # stranger's terminal. Refusing here as well is a design decision that
        # belongs to a pinned ruling and an independent review, not to a
        # rebase.
        # W156162, pinned 2026-09-13T01:58:25Z: THE STORE IS STILL NOT HELD,
        # AND ONE NARROW READ OVER IT NOW IS.
        #
        # The paragraph above is about an EXTRA Authority-mismatch REFUSAL in
        # observation, and it stands unchanged: that decision still belongs to a
        # pinned ruling and an independent review, and this composition still
        # does not make it. What it did not establish is a universal ban on
        # reading Job data -- `StageObservation` already holds the Job store and
        # asks `scheduler.allocation_of` about every observed attempt.
        #
        # WHY THIS ONE IS NEEDED. Adoption proves a launch delivery by
        # re-authoring it and comparing canonical bytes, and a Job-bound
        # delivery carries that Job's configured ceilings. An observation that
        # could not ask which Job it was looking at could not reproduce those
        # bytes, so every launch would be reported unreadable on every status
        # pass. The callable answers that one question over the read-only owner
        # the factory already opened: no write, no migration, no runtime
        # refresh, no serving factory, no Authority session, no engine and no
        # credentials.
        self.execution_context = (job_execution_reader(job_store)
                                  if job_store is not None else None)
        # W370555: AND THE JOB'S OWN TASK, over the same read-only owner, for
        # the same reason the execution reader is here. Adoption re-authors the
        # launch and compares canonical bytes, and a Job-bound delivery carries
        # that Job's COMPOSED input manifest -- so an observation that could
        # only name the installed one reproduced different bytes and reported
        # every Job-bound launch unreadable while serving was fine. This is the
        # one question that fixes it, asked through the narrow reader the
        # serving composition already uses: no write, no migration, no runtime
        # refresh, no serving factory, no Authority session, no engine, no
        # credentials.
        self.job_task = (job_task_reader(job_store)
                         if job_store is not None else None)
        self.given = given
        self.control = control_store
        self.launch_home = given["launch_home"]
        # THE SAME GROUP THE SERVING DEPLOYMENT READS, from the same store.
        # `launch.adopt` validates the delivery against it, so an observation
        # that skipped it would either refuse every real launch or -- worse --
        # accept one belonging to another group's workspace.
        self.group = configured_workspace_group(control_store)

    def for_snapshot(self, jobs, control):
        from copy import copy
        result = copy(self)
        result.control = control
        result.execution_context = _snapshot_reader(self.execution_context, jobs)
        result.job_task = _snapshot_reader(self.job_task, jobs)
        return result

    @staticmethod
    def _session_of(attempt_id):
        """The same derivation `_SingleWorker` uses, for the same reason.

        Derived from the attempt, so a process that authored nothing reaches
        the value the authoring process used without remembering anything.
        """
        return "session-" + digest(attempt_id)[7:31]

    def _job_execution(self, stage):
        """The same Job context the serving deployment composes, read-only.

        Identical inputs produce identical bytes, which is exactly what lets
        this observation adopt a delivery the serving composition materialized
        -- and what would otherwise report every Job-bound launch unreadable on
        every status pass.

        W370555: AND THE INPUT DIGEST IS THE JOB'S, WHICH IT WAS NOT. This read
        `self.given` directly while the serving composition read
        `_given_for(stage)`, so a Job created with its own task was re-authored
        here against the INSTALLED manifest digest. `launch.adopt` compares the
        canonical bytes exactly -- correctly -- so the delivery refused
        `policy/denied` and the projection reported every Job-bound stage
        `unreadable` forever, while the stage itself ran and completed. An
        operator reading status saw a failure that was not there.

        THE EXACT-BYTE CHECK IS NOT WEAKENED and nothing is adopted from the
        launch document being examined: the expected identity is composed from
        the Job owner's own record through `given_for_job`, the SAME account the
        serving path reads. A launch whose bytes really do disagree still
        refuses, which is what makes the readable ones worth anything.
        """
        if self.execution_context is None or stage is None:
            return None
        # THE SAME REFUSAL THE SERVING READER MAKES, for the same reason: two
        # compositions that disagreed about whether an unbound execution takes
        # the defaults would disagree about the BYTES, and this one exists to
        # reproduce them exactly.
        job_id = stage.get("job_id")
        if not job_id:
            _refuse("this execution names no Job and this observation "
                    "reproduces a Job-bound launch; there is nothing here to "
                    "resolve", category="refused", code="precondition")
        given = given_for_job(self.given, self.job_task, stage)
        return self.execution_context(
            job_id=job_id, attempt_id=stage["attempt_id"],
            runtime_input_digest=given["input_manifest"]["manifest_digest"],
            runtime_policy_digest=given["policy_digest"])

    def _provider_delivery(self, stage):
        given = given_for_job(self.given, self.job_task, stage)
        if given.get("provider_contract") is None:
            return None
        from baton_v12 import provider_policy
        job = self._job_execution(stage)
        try:
            return provider_policy.delivery(given["provider_contract"],
                adapter_digest=given["adapter_digest"], profile_digest=given["profile_digest"],
                tool_policy_digest=given["input_manifest"]["tool_policy_digest"],
                authority_uuid=given["authority_uuid"], job_id=job["job_id"],
                worker_id=self.worker_id, attempt_id=stage["attempt_id"])
        except (ValueError, TypeError, KeyError) as failure:
            _refuse("provider observation binding refused: " + str(failure))

    def exchange_delivery(self, stage):
        """Adopt the typed retained exchange; no output scan or serving setup."""
        attempt_id = stage["attempt_id"]
        launched = launch.adopt(
            self.launch_home, attempt_id=attempt_id,
            session=self._session_of(attempt_id),
            contract=self.given["launch_contract"],
            role=given_for_job(self.given, self.job_task, stage)["launch_role"],
            transport=exchange.EXCHANGE_TRANSPORT,
            job_execution=self._job_execution(stage),
            provider_context=_context_descriptor(self.control, self.given, attempt_id),
            provider_selection=self._provider_delivery(stage),
            workspace_group=self.group, read_only=True)
        return None if launched is None else launched.exchange

    def observe_exchange(self, stage):
        """The same reconstruction the serving deployment performs.

        NEVER RAISES, for the reason the serving one does not: the projection
        reads this for every stage on every pass, and one damaged launch root
        must not stop a status run from reporting anything at all. What comes
        back on a refusal is the category and the code and nothing else --
        a refusal's prose is composed from values a worker wrote.
        """
        try:
            delivery = self.exchange_delivery(stage)
            from baton_v12.worker_manager import model_attribution
            return model_attribution.observed_exchange(self.control, stage["attempt_id"], None if delivery is None else exchange.observation(delivery))
        except ContractRefusal as refusal:
            return {"transport": exchange.EXCHANGE_TRANSPORT,
                    "sequence_id": None, "command": None, "receipt": None,
                    "states": [], "terminal": None, "foreign": [],
                    "state": "unreadable",
                    "unreadable": {"category": refusal.category,
                                   "code": refusal.code}}


def observation_from(document, job_store, control_store):
    """Build the observation-only surface from one already-read document."""
    return _Observation(document, control_store, job_store=job_store)


def observing_factory(job_store, control_store):
    """The `status --observe` entry point, named the same way `factory` is."""
    place = os.environ.get(CONFIG_ENV)
    if place is None:
        _refuse(f"{CONFIG_ENV} names the required absolute deployment "
                "configuration path", category="refused", code="capability")
    return observation_from(_read(place), job_store, control_store)


def factory(job_store, control_store):
    place = os.environ.get(CONFIG_ENV)
    if place is None:
        _refuse(f"{CONFIG_ENV} names the required absolute deployment "
                "configuration path", category="refused", code="capability")
    return operations_from(_read(place), job_store, control_store)


def _context_declaration(outputs):
    chosen = [one for one in outputs if one["name"] == "provider-context-receipt"]
    if len(chosen) != 1:
        _refuse("required context receipt declaration is missing")
    one = chosen[0]
    limits = one["constraints"]
    if one["path"] != "provider-context-receipt" or one["required"] is not False or one["type"] != "directory-result" or limits["max_entries"] != 1 or limits["max_bytes"] != 16384 or limits["allowed_media_types"] != ["application/octet-stream"] or limits["link_policy"] != "forbid" or limits["validator_digest"] is not None:
        _refuse("required context receipt declaration disagrees with its bounded contract")


def _context_preflight(given, control):
    selected = given.get("provider_context")
    if selected is None:
        return
    from baton_v12.worker_manager import provider_context, context_delivery
    profile = provider_context.context_profile_of(control, selected["profile_digest"])
    storage = context_delivery.configured_context_storage(control)
    if storage.path != selected["storage"] or any(profile[key] != given[other] for key, other in (("runtime_profile_digest", "profile_digest"), ("adapter_digest", "adapter_digest"), ("image_digest", "image_digest"), ("retention_policy_digest", "retention_policy_digest"))):
        _refuse("required context configuration disagrees with its preconfigured owner")
    if profile["argv_policy_digest"] != digest(provider_context.ARGV_POLICY) or profile["environment_policy_digest"] != digest(provider_context.ENVIRONMENT_POLICY):
        _refuse("required context profile lacks the selected serving policy")
    for key in ("workspace_storage", "launch_home", "credential_home", "nominated_source", "task_document", "credential_sources"):
        other = given.get(key)
        if other and (os.path.commonpath([storage.path, other]) in (storage.path, other)):
            _refuse("context storage overlaps a configured execution root")


def _context_descriptor(control, given, attempt_id):
    from baton_v12.worker_manager import provider_context
    binding = provider_context.context_invocation_of(control, attempt_id)
    if (binding is None) != (given.get("provider_context") is None):
        _refuse("required context binding is missing or deployment was downgraded")
    if binding is not None and binding["profile_digest"] != given["provider_context"]["profile_digest"]:
        _refuse("required context binding changed profile")
    return binding


def _context_mount(control, given, attempt_id):
    if _context_descriptor(control, given, attempt_id) is None:
        return None
    from baton_v12.worker_manager import context_delivery
    storage = context_delivery.configured_context_storage(control)
    if storage.path != given["provider_context"]["storage"]:
        _refuse("required context storage changed")
    return context_delivery.context_mount_of(control, storage, attempt_id=attempt_id)


def _settle_session(control, attempt):
    """Job 05K: an ended attempt's provider-session record settles with it,
    resultless attempts included. Best effort by owner ruling: a record that
    cannot be written here is written by the next decision; it never holds or
    refuses the settlement."""
    from baton_v12.worker_manager import session_continuity
    try:
        session_continuity.settle(control, attempt)
    except (ContractRefusal, OSError, ValueError, KeyError, TypeError):
        pass


def settlement_delivery(document, job_store, control_store, stage, *, worker_id=None):
    """Typed exchange read for explicit retained settlement, including review roles.

    00K (owner ruling 2026-12-07): `design` is admitted beside the three
    ordinary roles. A design attempt runs on a design-role worker in the
    implementation allocation lane, and refusing that worker's configured
    `launch_role` here rejected every design settlement preview and removal
    while its reserved allocation held the worker. Design-review attempts run
    on review-role workers and were already admitted.
    """
    return _Observation(document, control_store, job_store=job_store,
                        roles=("implementation", "review", "integration", "design"), worker_id=worker_id).exchange_delivery(stage)
