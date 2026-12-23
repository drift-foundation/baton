"""W361910 / DESIGN SCH-1a: the reusable ordinary Job template, and nothing
that reads one out of a file.

WHAT WAS MISSING, measured rather than asserted. `submission.submit` reaches
`documents.read_submission`, which requires a fully normalized
`baton.v12.job-submission/{1,2}` document: per Job an `input_digest`, a
`policy_digest`, a `test_scope` and a `terminal_policy`, and per stage a
`kind`, a `work_id`, a `profile_name`, a `profile_digest` and a `depends_on`
list that resolves inside the submission and carries no cycle. Every one of
those is required, closed and refused when wrong -- and until this module
there was nothing in the package that could PRODUCE one. So ordinary creation
was operator-authored, and `v12/w144813-submission.example.json` is what that
looks like: six `null` members a human fills in by hand, every one of which
`boundaries.text` refuses exactly as written.

AND HAND-AUTHORING GETS A REAL THING WRONG. `test_review_driver`'s
`one_work_submission` says it in its own docstring: the package's default
fixture names TWO Works across one Job's implementation and review stages,
"which the generic parser admits and the line provider can never attach,
because a line is one `(authority_uuid, work_id)` pair and its reviewer is an
assignment of that same Work". A generic document parser cannot refuse that --
two Works is a legitimate shape for some other submission -- so the only place
it can be refused is a template that knows what one development line is. This
module is that place, and both stages of a resolved Job name ONE Work.

WHAT A TEMPLATE IS HERE, AND WHAT IT IS NOT. It is a FROZEN, VERSIONED
definition: the stages an ordinary Job owes, their roles, the dependency
between them, which result each one consumes and produces, the
completion/correction/failure rules, and the single override the request may
state. 084A1 (DESIGN SCH-1c, superseding "not a general workflow framework"):
templates are FILES -- the six built-ins ship as files beside this module and a
team installs its own with `template add` -- all read by one validator,
`check_file`. It is still NOT a per-Job manifest: `resolve` takes a request
and a deployment configuration and nothing that could introduce a stage.

THE THREE DOCUMENTS, AND WHO OWNS EACH MEMBER.

  * a REQUEST is the caller's: the template selection, the task, the source,
    the TWO scopes, the acceptance criteria and the permitted overrides. It is
    owned member by member, exactly as a submission is. The scopes are two
    because the selected WORK scope and the bounded TEST-CHANGE scope are
    different authorities with different readers, and the first form of this
    module copied one into the other -- see `_scope`.
  * a CONFIGURATION is the DEPLOYMENT's: which template a bare request means,
    and which runtime profile each role's workers were installed with. SCH-1a
    rules that "Deployment supplies workers, credentials and capacity; these
    are not operator-authored per-Job manifests", and a profile digest is the
    deployment's half of that -- `scheduler.reserve` matches a stage's
    `(lane, profile_name, profile_digest)` against the installed pool, so an
    operator who typed one would be configuring the pool from a Job.
  * a RESOLUTION is this build's own answer, and it carries the normalized
    submission inside it. `resolve` runs that submission through
    `documents.owned_submission` BEFORE answering, so a resolution this build
    composed and the real consumer would refuse is a refusal here rather than
    a document somebody submits later.

THE EXACT VERSION IS IN THE ANSWER AND SO IS WHERE IT CAME FROM. 084B2b (owner
rulings 2026-12-19/21): every request names its template; there is no default,
configured or built in, and a request naming none is refused naming
`--template`. A new resolution's origin is therefore always `request`; the
vocabulary keeps `configured-default` only so a resolution saved before 07U
(and its replay, `creation._legacy_replay`) is still read as it was recorded.

A RESOLUTION IS SPENDABLE ONLY WHILE THIS BUILD STILL PRODUCES IT, and that is
`submission_for_admission` rather than a promise in a document. The first form
of this module claimed that pinning the template version and the compatibility
generation in the answer made the answer stable; review
2026-10-26T17-46-15Z proved what it actually made stable was the PROSE. A
submission carries only what a Job REQUESTED, `submission._job` stamps the
generation at admission from the same constant `resolve` read, and nothing
joined the two -- so a default change between the two acts left a saved
resolution reporting 3600 for a Job the store admitted at 7200, through
byte-identical submissions, with nothing refusing. Consumption therefore
re-derives the resolution from its own preserved request and refuses unless the
result is these exact bytes: a moved default, an edited member and a changed
template declaration are all one refusal, each naming its own reason.

A REGISTERED TEMPLATE CANNOT BE WRITTEN TO EITHER. The table is deeply frozen
and `template_of` hands back that frozen declaration, because the same review
showed one supported lookup was enough to change what every later resolution
of a version delivered. Detaching the ANSWER was never the property that
mattered.

WHAT THIS SLICE DOES NOT CLAIM. It performs no admission, opens no store,
takes no lock and reaches no CLI: `submission.submit` still owns uniqueness
and atomicity and `fresh_attempt.admit` still owns retry, both untouched. The
manager-owned admission that consumes a resolution, and the thin command that
requests it, are W361912's.
"""

import os
import re
from types import MappingProxyType

from . import (documents, execution_limits, fresh_attempt, job_control,
               review_driver, role_contract)
from ..contracts import ContractRefusal, check_relative_path, digest, own
from ..contracts.errors import name_value
from ..contracts.secrets import check_no_durable_secret
from ..provider_policy.assignment import SLUG as _SLUG, SLUG_LIMIT, is_slug
from ..worker_manager import boundaries

__all__ = ["ACCEPTANCE_LIMIT", "CANDIDATE_OUTPUT", "CONFIGURATION_MEMBERS",
           "CONFIGURATION_SCHEMA", "IMPLEMENTATION_REVIEW",
           "MAX_ACCEPTANCE", "MAX_STATEMENT", "OVERRIDE_MEMBERS",
           "PROFILE_MEMBERS", "REQUEST_MEMBERS", "REQUEST_OPTIONAL",
           "REQUEST_SCHEMA", "RESOLUTION_MEMBERS", "RESOLUTION_SCHEMA",
           "LIMITS_MEMBERS", "RESOLVED_STAGE_MEMBERS",
           "RESOLVED_TASK_MEMBERS", "ROLE_MEMBERS", "RULE_MEMBERS",
           "SELECTION_MEMBERS", "SELECTION_ORIGINS", "SOURCE_MEMBERS",
           "SCOPE_MEMBERS", "TASK_MEMBERS", "TASK_OPTIONAL", "TEMPLATES",
           "IMPLEMENTATION_REVIEW_2", "IMPLEMENTATION_REVIEW_3", "IMPLEMENTATION_REVIEW_4",
           "check_template", "owned_resolution", "PHASE_NAMES", "phase_names",
           "resolution_digest",
           "resolve", "submission_for_admission", "submission_id_for",
           "template_document", "template_of", "run_template", "handoff_capable",
           # 084A1
           "BUILTINS", "BUILTIN_FILES", "FILE_SCHEMA", "INSTALLED_DIRECTORY", "MAX_FILE_BYTES", "builtin_bytes",
           "check_file", "file_name", "requested_version", "file_of_bytes", "installable", "installed_templates",
           "reserved_name", "run_outputs", "versioned", "written_outputs"]

# The two documents a caller hands in and the one this build answers with.
# Each version is IN its name, for the reason `documents` gives for the
# submission's: a control plane that reads an unrecognised document as its own
# turns an old operator into a wrong one.
REQUEST_SCHEMA = "baton.v12.job-template-request/1"
CONFIGURATION_SCHEMA = "baton.v12.job-template-configuration/1"
RESOLUTION_SCHEMA = "baton.v12.job-template-resolution/1"

# THE SIX BUILT-IN VERSIONS (084A1, DESIGN SCH-1c). Each is a FILE now -- `templates/<name>-<n>.json` beside this
# module, packaged with the release and loaded by the one validator below -- and these names are their exact
# versions. A second revision is a second file rather than an edit to one, the same shape
# `execution_limits.GENERATIONS` uses: an edited entry is the reinterpretation the structure exists to prevent.
IMPLEMENTATION_REVIEW = "baton.v12.job-template.implementation-review/1"
# The versions bound to a role contract are `role_contract`'s own spellings, so there is one of each.
IMPLEMENTATION_REVIEW_2 = role_contract.BASELINE_TEMPLATE
IMPLEMENTATION_REVIEW_3 = role_contract.HANDOFF_TEMPLATE
IMPLEMENTATION_REVIEW_4 = role_contract.PROPOSAL100M_TEMPLATE
DESIGN_CODE = role_contract.DESIGN_TEMPLATE
DESIGN_CODE_2 = role_contract.DESIGN_TEMPLATE_2

# WHICH DECLARED OUTPUT CARRIES THE CANDIDATE, spelled here and held to its
# owners by a case rather than by this sentence. `v12/worker/claude_agent.py`
# declares `IMPLEMENTATION_OUTPUTS = ("proposal",)` and nothing from
# `baton_v12` travels into that image; `tools/authoring_baseline.py` spells it
# `PROPOSAL_OUTPUT` and `tools` is not importable from the package. The review
# half needs no such spelling: `review_driver` owns `FINDINGS_OUTPUT` and
# `LOGS_OUTPUT` in this package, and those are imported rather than copied.
CANDIDATE_OUTPUT = "proposal"

# Where a template selection came from, as a closed vocabulary of two. 084B2b: `resolve` answers only `request`;
# `configured-default` is read on a resolution saved before 07U, never produced.
SELECTION_ORIGINS = ("request", "configured-default")

# What a role declaration carries. Closed, and asserted against every
# registered template at import, so a table entry that grows a member nobody
# resolves fails the build rather than being half-read.
ROLE_MEMBERS = ("role", "kind", "depends_on", "consumes", "produces")
#
# AND ONE OPTIONAL MEMBER, `phase`: THE WORKFLOW AUTHOR'S OWN NAME FOR THE
# STAGE (SCH-1b). It is display text rather than an identity: the stage keeps
# its persisted `kind` and `stage_id`. A registered version's names live in
# `PHASE_NAMES` (read from its file's stage names), OUTSIDE its frozen
# declaration, because SCH-2n keeps every existing registered version
# byte-identical and a saved resolution of it admissible; a custom declaration
# may carry them on its roles instead. Either way every role has exactly one name.
ROLE_OPTIONAL = ("phase",)
# A phase name is a label, not a sentence: refused at load above this length.
PHASE_NAME_LIMIT = 40

# And what a template declaration carries. Same rule, one level up.
TEMPLATE_MEMBERS = ("version", "terminal_policy", "permitted_overrides",
                    "roles", "completion", "correction", "failure")

# -- the request -------------------------------------------------------------

REQUEST_MEMBERS = ("schema", "task", "source", "scope", "acceptance")
# `template` is optional in the SHAPE only so its absence is refused in its own words (084B2b: no default template,
# `resolve`); `overrides` absent is an empty
# selection. Both are OPTIONAL rather than nullable, for the reason
# `documents._job` gives: an absent member and a present null are different
# intents, and only one of them is a document somebody wrote on purpose.
# W383217: and `control`, the finite control profile the request selects. It
# is not an OVERRIDE -- the frozen templates permit none such and are not
# edited -- it is a selection the request makes visibly, recorded in the
# resolution and carried into a /3 submission.
REQUEST_OPTIONAL = ("template", "overrides", "control")

TASK_MEMBERS = ("job_id", "work_id", "statement")
# Derived from the Job id when omitted, exactly as `fresh_attempt.admit`
# derives it, so no operator has to invent a name.
TASK_OPTIONAL = ("submission_id",)
# And what a RESOLVED task carries: the optional member is resolved, so in an
# answer it is present rather than optional.
RESOLVED_TASK_MEMBERS = TASK_MEMBERS + TASK_OPTIONAL

SOURCE_MEMBERS = ("input_digest", "policy_digest")
# R3: the two scopes a request selects, and they are closed. `work` is what
# the task covers and `tests` is the bounded test-change authority that
# becomes the submission's `test_scope`; see `_scope`.
SCOPE_MEMBERS = ("work", "tests")

# R4: the closed shapes of the ANSWER, stated because `owned_resolution`
# dereferences every one of them. A resolution is a document of documents, and
# owning only its top level proved it was JSON data with the right member names
# and nothing whatever about what those members are.
SELECTION_MEMBERS = ("version", "origin", "permitted_overrides")
RULE_MEMBERS = ("completion", "correction", "failure")
LIMITS_MEMBERS = ("units", "scope", "compatibility_generation", "requested",
                  "boundaries")
RESOLVED_STAGE_MEMBERS = ("role", "kind", "stage_id", "work_id",
                          "profile_name", "profile_digest", "depends_on",
                          "consumes", "produces")
OVERRIDE_MEMBERS = ("execution_limits",)
PROFILE_MEMBERS = ("profile_name", "profile_digest")

# Bounds on the prose a request carries into a durable record. The statement
# and the criteria are the only free text here, and free text with no bound is
# an unbounded durable write from one call -- the rule `documents.MAX_JOBS`
# states, applied to the members that are words rather than identities.
# 08B (owner 2026-12-20): 32 KiB, so a team's full brief travels in the Job
# itself; the same bound holds at capture, revise, load and every request.
MAX_STATEMENT = 32768
MAX_ACCEPTANCE = 32
ACCEPTANCE_LIMIT = 1024
# 085 (Drift request 2026-12-20): the one advice every over-limit refusal of a Job's text gives. A bound is reached
# by a brief, not a requirement, so the exit is a pointer rather than more or longer criteria. 08B (owner
# 2026-12-20): the objective holds the whole brief up to MAX_STATEMENT; only a longer one goes to a file.
BRIEF_IN_REPOSITORY = (f"keep each acceptance criterion to one line and put the detail in the objective, which holds "
                       f"a whole brief of up to {MAX_STATEMENT} characters (32 KiB); a longer brief goes into a file in "
                       f"the project repository that the objective names: commit it and run `instance repository "
                       f"update` before creating the Job, since the worker sees only the Job's source commit "
                       f"(docs/effective_baton/write-a-job.md)")

CONFIGURATION_MEMBERS = ("schema", "profiles")
# 084B2b: a configuration names no default template -- every request names its own.
# 084B2d (084B2d r1 5): `keyed`, the table's PROVENANCE -- `"stage"` for one written per stage key (creation's derived
# table, `_configuration_of`); absent, a table read by kind for a built-in and by role for a team template (`_stages`).
CONFIGURATION_OPTIONAL = ("keyed",)
PER_STAGE = "stage"

RESOLUTION_MEMBERS = ("schema", "template", "task", "source", "scope",
                      "acceptance", "overrides", "stages", "rules",
                      "execution_limits", "submission")
# W383217: present exactly when the request selected a control profile.
RESOLUTION_OPTIONAL = ("control",)
CONTROL_SELECTION_MEMBERS = ("profile", "resolved")


# THE ONE SENTINEL THIS MODULE NEEDS, and why `None` cannot be it. An absent
# `overrides` member and a present `overrides: null` are different intents --
# the same distinction `documents._job` keeps for the submission's own optional
# member -- so "nothing was stated" needs a value no document can carry.
_ABSENT = object()


def _refuse(message):
    raise ContractRefusal("integrity", "schema", message)


def _exactly(value, members, what):
    """One exact declaration with EXACTLY these members, and nothing owned.

    `boundaries._members`' rule, applied to this build's own table: a missing
    member is named and an extra one is refused rather than ignored, because
    an unresolved member in a frozen declaration is a resolution somebody
    believes happens.
    """
    # A FROZEN TABLE ENTRY IS A `MappingProxyType`, so both spellings are
    # admitted: the registered declaration is a proxy and a case driving a
    # fault writes an ordinary dict. Neither is `own`ed -- see the docstring
    # below `check_template`.
    if type(value) not in (dict, MappingProxyType):
        _refuse(f"{what} is one declaration; this is {name_value(value)}")
    missing = [member for member in members if member not in value]
    if missing:
        _refuse(f"{what} needs {', '.join(missing)}")
    extra = sorted(member for member in value if member not in members)
    if extra:
        _refuse(f"{what} also carries {', '.join(extra)}, which this build "
                f"does not resolve; an unresolved member in a frozen "
                f"declaration is a rule somebody believes applies")
    return dict(value)


def _entries(value, what):
    """One declared sequence, as a list, from either spelling.

    The table writes tuples and a case driving a fault writes whichever it
    finds convenient; what matters is that neither a string nor a mapping is
    silently iterated as a sequence of its characters or its keys.
    """
    if type(value) not in (tuple, list):
        _refuse(f"{what} is a declared sequence; this is "
                f"{name_value(value)}")
    return list(value)


def _phase_name(phase, version, owner, taken):
    """SCH-1b's ONE check of a display name, for a declaration's role and a template file's stage alike: text,
    nonblank, at most `PHASE_NAME_LIMIT` characters and unique in its template. `owner` says who carries it ("role
    'review'"); `taken` maps each name already used to its owner and gains this one."""
    # BLANK FIRST, the empty string included: `boundaries.text` would refuse "" without SCH-1b's remedy.
    if type(phase) is str and not phase.strip():
        _refuse(f"template {name_value(version)}'s {owner} names a blank phase; the phase name is what every status "
                f"surface shows for this stage, so give it a nonblank display name (for example 'Design review')")
    phase = boundaries.text(phase, f"template {version}'s {owner}'s phase name")
    if len(phase) > PHASE_NAME_LIMIT:
        _refuse(f"template {name_value(version)}'s {owner} names a {len(phase)}-character phase; a phase name is a "
                f"short label every status surface shows, so shorten it to at most {PHASE_NAME_LIMIT} characters (for "
                f"example 'Design review')")
    if phase in taken:
        _refuse(f"template {name_value(version)} names the phase {name_value(phase)} on both its {taken[phase]} and "
                f"{owner}; two phases may share a worker role or provider but never a name, so give each phase its "
                f"own display name (for example 'Design review' and 'Code review')")
    taken[phase] = owner
    return phase


def check_template(definition):
    """One table entry, held to the shape every resolution depends on.

    THE RULE IS CHECKED AT IMPORT FOR EVERY REGISTERED TEMPLATE, which is why
    it is a function rather than a paragraph: `documents` asserts its own
    vocabulary relationships the same way, and an entry that cannot be
    resolved should fail where it is written rather than on the first request
    that selects it.

    WHAT "DEPENDENCY/RESULT MISMATCH" MEANS, and it is two faults rather than
    one. A role may gate on a role this template does not carry -- a gate
    nothing in the Job can ever open, which is `documents._resolvable`'s
    refusal one level up. And a role may CONSUME a result no role it depends
    on PRODUCES -- which is the worse of the two, because the dependency graph
    is satisfiable and the stage still cannot do its work. An independent
    review that is eligible and has no candidate to read is exactly the shape
    this template exists to make impossible.

    AND IT IS NOT `boundaries.document`, deliberately. That owner exists to
    ADOPT a document crossing a trust boundary, and `own` is how it does it --
    which refuses a tuple, because a tuple is not JSON data. A template
    declaration is not a crossing document: it is this build's own frozen
    source, its sequences are tuples precisely so nothing can append to the
    table every later Job resolves against, and the right check for it is the
    one `documents` performs on its own vocabularies.
    """
    taken = _exactly(definition, TEMPLATE_MEMBERS, "a job template")
    version = boundaries.text(taken["version"], "a template version")
    if taken["terminal_policy"] not in documents.TERMINAL_POLICIES:
        _refuse(f"template {name_value(version)} names the terminal policy "
                f"{name_value(taken['terminal_policy'])}, which is not one of "
                f"{', '.join(documents.TERMINAL_POLICIES)}")
    for one in _entries(taken["permitted_overrides"],
                        f"template {version}'s permitted overrides"):
        if one not in OVERRIDE_MEMBERS:
            _refuse(f"template {name_value(version)} permits the override "
                    f"{name_value(one)}, and this build resolves "
                    f"{', '.join(OVERRIDE_MEMBERS)}; an override nothing "
                    f"applies is a selection a request would be told it made")
    roles = _entries(taken["roles"], f"template {version}'s roles")
    if not roles:
        _refuse(f"template {name_value(version)} carries no role; a Job with "
                f"no stage is not a workflow")
    if len(roles) > documents.MAX_STAGES:
        _refuse(f"template {name_value(version)} carries {len(roles)} roles "
                f"and a Job admits {documents.MAX_STAGES} stages")
    named = {}
    phases = {}
    for one in roles:
        role = _exactly(one, ROLE_MEMBERS + tuple(member for member in ("resource_limits",) + ROLE_OPTIONAL if isinstance(one, (dict, MappingProxyType)) and member in one),
                        f"a role of template {version}")
        if "resource_limits" in role:
            from .worker_resources import caps
            value = role["resource_limits"]
            caps(dict(value) if type(value) is MappingProxyType else value, partial=True)
        name = boundaries.text(role["role"], "a template role name")
        # THE PHASE NAME IS THE AUTHOR'S, AND IT IS HELD TO TWO RULES AT LOAD.
        # It exists and is nonblank, because a blank name is a phase an owner
        # cannot read anywhere it is shown; and it is distinct within the
        # template, because two phases MAY share a worker role or provider --
        # the design-to-code workflow's two reviews already do -- so the
        # display name is the only member that tells an owner which one is
        # running. A registered version's name comes from `PHASE_NAMES`.
        # Every refusal says the fix, because a template load is where an
        # author can still apply it.
        phase = (role["phase"] if "phase" in role
                 else PHASE_NAMES.get(version, {}).get(name))
        if phase is None:
            _refuse(f"template {name_value(version)}'s role "
                    f"{name_value(name)} names no phase; the phase name is "
                    f"what every status surface shows for this stage, so give "
                    f"the role a `phase` display name (for example "
                    f"'Design review')")
        _phase_name(phase, version, f"role {name_value(name)}", phases)
        for member in ("depends_on", "consumes", "produces"):
            role[member] = _entries(
                role[member], f"template {version}'s role {name}'s {member}")
        if name in named:
            _refuse(f"template {name_value(version)} names the role "
                    f"{name_value(name)} twice; one role naming two stages is "
                    f"the conflict this table refuses rather than resolves")
        if role["kind"] not in documents.STAGE_KINDS:
            _refuse(f"template {name_value(version)}'s role "
                    f"{name_value(name)} names the stage kind "
                    f"{name_value(role['kind'])}, which is not one of "
                    f"{', '.join(documents.STAGE_KINDS)}")
        # W385695 / DESIGN REC-9: AND THE FOURTH KIND IS NOT A TEMPLATE'S.
        # `publication` is in the one closed stage vocabulary -- the
        # projection and the scheduler carry it -- and it is reachable only
        # through the `/4` recovery generation the output-publication-recovery
        # owner admits. A template that could name it would be an ORDINARY
        # creation composing a recovery stage, which is exactly the misuse
        # the generation split exists to prevent.
        if role["kind"] == documents.PUBLICATION_STAGE:
            raise ContractRefusal(
                "refused", "precondition",
                f"template {name_value(version)}'s role {name_value(name)} "
                f"names the {name_value(documents.PUBLICATION_STAGE)} stage "
                f"kind, which is admitted only by "
                f"{name_value(documents.SUBMISSION_RECOVERY_SCHEMA)} through "
                f"the output-publication-recovery owner; an ordinary "
                f"template's stages are "
                f"{', '.join(documents.ORDINARY_STAGE_KINDS)}")
        named[name] = role
    # ONE STAGE OF EACH KIND, because that is what a stage identity IS.
    # `documents.stage_id` derives it from the Job and the kind, so two roles
    # on one kind would be two stages this build cannot tell apart -- and
    # `documents._job` refuses the submission rather than the template, which
    # is the wrong place to discover it.
    kinds = [role["kind"] for role in named.values()]
    if len(set(kinds)) != len(kinds):
        _refuse(f"template {name_value(version)} carries two roles of one "
                f"stage kind; a stage is identified by its Job and its kind, "
                f"so the two would resolve to one stage identity")
    for name, role in named.items():
        missing = [one for one in role["depends_on"] if one not in named]
        if missing:
            _refuse(f"template {name_value(version)}'s role "
                    f"{name_value(name)} gates on "
                    f"{', '.join(name_value(one) for one in missing)}, which "
                    f"it does not carry; a gate nothing in the Job can open "
                    f"is never eligible")
        if name in role["depends_on"]:
            _refuse(f"template {name_value(version)}'s role "
                    f"{name_value(name)} gates on itself")
        supplied = set()
        for upstream in role["depends_on"]:
            supplied |= set(named[upstream]["produces"])
        unsupplied = sorted(set(role["consumes"]) - supplied)
        if unsupplied:
            _refuse(f"template {name_value(version)}'s role "
                    f"{name_value(name)} consumes "
                    f"{', '.join(name_value(one) for one in unsupplied)}, "
                    f"which no role it depends on produces; a stage that is "
                    f"eligible and has no result to read cannot do its work, "
                    f"and a satisfiable dependency graph does not say it can")
    return taken


def _frozen(value):
    """One authored declaration, deeply immutable.

    Every mapping becomes a `MappingProxyType` and every sequence a tuple, at
    every depth, so there is no member of a registered template that any
    caller can assign to. A proxy is a VIEW, so the dictionaries it is a view
    of are built fresh here and the only name that ever held them is deleted
    below -- which is what makes this a freeze rather than a wrapper somebody
    can reach around.
    """
    if type(value) is dict:
        return MappingProxyType({name: _frozen(member)
                                 for name, member in value.items()})
    if type(value) in (tuple, list):
        return tuple(_frozen(one) for one in value)
    return value


# 07U (owner ruling 2026-12-19): an operator names a template by its short name (`--template
# implementation-review/4`); the exact version is this prefix plus that name. An exact version is taken as is.
TEMPLATE_PREFIX = "baton.v12.job-template."


def version_named(name, also=()):
    """The exact version an operator's `--template` names: its short name completed, else the words as given (an
    unknown one is refused by `template_of` in its own words). `also`: versions beyond `TEMPLATES` a caller composes
    for (080: the publication worker's recovery template)."""
    return TEMPLATE_PREFIX + name if type(name) is str and TEMPLATE_PREFIX + name in (*TEMPLATES, *also) else name


def short_name(version):
    """The name an operator types for `version` (`implementation-review/4`)."""
    return version[len(TEMPLATE_PREFIX):] if version.startswith(TEMPLATE_PREFIX) else version


def _detached(value):
    if type(value) is MappingProxyType or type(value) is dict:
        return {name: _detached(member) for name, member in value.items()}
    if type(value) in (tuple, list):
        return [_detached(one) for one in value]
    return value


# -- 084A1 / DESIGN SCH-1c: templates are files ---------------------------------
#
# A TEMPLATE IS A FILE a team writes and installs (`template add FILE --instance I`), and the six built-ins ship as
# files of the same format beside this module. ONE VALIDATOR, `check_file`, reads every one of them: the built-ins at
# import, `template check` and `template add`, and (later Jobs) every creation naming a template. A file names each
# stage's id (its stage key), display name, role (the team's word: any slug, no reserved word; it chooses no worker),
# kind (`produce` or `review`, the two behaviours Baton implements), dependencies, consumed outputs and the outputs the
# stage itself writes, in Baton's order; optionally its `tier` and `provider` (084B2a, owner rulings 2026-12-20/21: a
# worker is a provider account and serves any stage, so a file names no worker), an owner approval after it, frozen
# instructions and resource limits. Completion, correction and failure are derived from the kinds, never written.
#
# WHAT THIS SLICE CHANGES AND WHAT IT DOES NOT. The registered declarations below (`TEMPLATES`) are DERIVED from the
# built-in files and are byte-identical to the former hand-written table (the pinned digests in
# test_proposal_output_limit and test_design_approval), so every existing Job and Run reads exactly as before, schema
# 19 included. Installed team templates are validated and listed here; no creation resolves one yet.
FILE_SCHEMA = "baton.v12.job-template/1"
FILE_MEMBERS = ("schema", "template", "stages")
STAGE_MEMBERS = ("id", "name", "role", "kind", "depends_on", "consumes", "produces")
STAGE_OPTIONAL = ("tier", "provider", "approval", "instructions", "resource_limits")
DECLARATION_MEMBERS = ("output",)
DECLARATION_OPTIONAL = ("max_bytes",)
KINDS = ("produce", "review")
PRODUCE, REVIEW = KINDS
APPROVALS = ("owner",)
MAX_FILE_BYTES = 65536
MAX_FILE_STAGES = 8
MAX_INSTRUCTIONS_BYTES = 4096
NAME_MINIMUM = 2
_VERSIONED = re.compile("(" + _SLUG.pattern.removesuffix(r"\Z") + r")/([1-9][0-9]*)\Z")
BUILTIN_DIRECTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
BUILTIN_FILES = ("implementation-review-1.json", "implementation-review-2.json", "implementation-review-3.json",
                 "implementation-review-4.json", "design-code-1.json", "design-code-2.json")
# Where `template add` installs a team's file, immutable, inside its instance.
INSTALLED_DIRECTORY = os.path.join("config", "templates")
_ORDER = ", ".join(role_contract.OUTPUT_ORDER)


def file_name(name):
    """The file one `NAME/N` is kept in: `NAME-N.json` (the built-ins' and an instance's spelling)."""
    return name.replace("/", "-") + ".json"


def file_of_bytes(payload, *, what="a job template file"):
    """One template file's JSON document, from at most `MAX_FILE_BYTES` of UTF-8, duplicate keys refused (the one
    strict reader, `role_contract.document_of_bytes`)."""
    return role_contract.document_of_bytes(payload, MAX_FILE_BYTES, what=what)


def _slug(value, what, *, minimum=1):
    if not is_slug(value, minimum):
        _refuse(f"{what} is a slug of {minimum}-{SLUG_LIMIT} lowercase letters, digits and single hyphens (for "
                f"example 'design-review'); this is {name_value(value)}. Rename it")
    return value


def versioned(value, what):
    """`NAME/N` -> (NAME, N), or a refusal naming the spelling."""
    held = _VERSIONED.match(value) if type(value) is str else None
    if held is None or not NAME_MINIMUM <= len(held.group(1)) <= SLUG_LIMIT:
        _refuse(f"{what} is NAME/N -- NAME a slug of {NAME_MINIMUM}-{SLUG_LIMIT} lowercase letters, digits and single "
                f"hyphens, N a positive integer (for example 'drift-staged/1'); this is {name_value(value)}. "
                f"Write it that way")
    return held.group(1), int(held.group(2))


def _list(value, what):
    if type(value) is not list:
        _refuse(f"{what} is a JSON list; this is {name_value(value)}. Write it as [...]")
    return value


def _declarations(value, where):
    """A stage's `produces`, the outputs it writes: [[output, max_bytes], ...] in Baton's order, each name once,
    max_bytes defaulted."""
    held = []
    for one in _list(value, f"{where}'s produces"):
        entry = boundaries.document(one, f"an entry of {where}'s produces", required=DECLARATION_MEMBERS,
                                    optional=DECLARATION_OPTIONAL)
        output = entry["output"]
        if output not in role_contract.OUTPUT_ORDER:
            _refuse(f"{where} produces {name_value(output)}, which is not one of Baton's outputs ({_ORDER}). "
                    f"Use those names")
        size = entry.get("max_bytes", role_contract.MAX_OUTPUT_BYTES)
        if type(size) is not int or not 1 <= size <= role_contract.MAX_DECLARED_BYTES:
            _refuse(f"{where}'s {output} max_bytes is an integer from 1 to {role_contract.MAX_DECLARED_BYTES} "
                    f"(100 MiB); this is {name_value(size)}. Set it in that range, or omit it for "
                    f"{role_contract.MAX_OUTPUT_BYTES} (1 MiB)")
        if output in _output_names(held):
            _refuse(f"{where} produces {name_value(output)} twice. Declare each output once")
        held.append([output, size])
    names = _output_names(held)
    if names != [name for name in role_contract.OUTPUT_ORDER if name in names]:
        _refuse(f"{where}'s produces lists {', '.join(names)}, out of Baton's order. Reorder it as "
                f"{', '.join(name for name in role_contract.OUTPUT_ORDER if name in names)} (the order is "
                f"{_ORDER})")
    return held


def _output_names(declarations):
    """The output names of normalized [[output, max_bytes], ...] declarations, in their order."""
    return [name for name, _ in declarations]


def written_outputs(stage):
    """The outputs a checked file stage WRITES, in Baton's order: its `produces` names -- what a later stage may
    consume and what its derived declaration produces."""
    return tuple(_output_names(stage["produces"]))


def stage_tier(value, where):
    """THE ONE CHECK of a stage's `tier` (a template file's stage and a frozen record alike): a non-negative integer,
    or a refusal naming the fix."""
    if type(value) is not int or value < 0:
        _refuse(f"{where}'s tier is a non-negative integer (for example 2); this is {name_value(value)}. Write a "
                f"tier number, or remove it to run at the Job's default tier")
    return value


def stage_provider(value, where):
    """THE ONE CHECK of a stage's `provider` (a template file's stage and a frozen record alike): any slug; nothing
    lists providers, so a further provider needs only its adapter."""
    return _slug(value, f"{where}'s provider")


def run_outputs(held):
    """THE RUN'S OUTPUT DECLARATION for a checked file: the union of its stages' outputs, in Baton's order, each at the
    largest max_bytes a stage declares for it (each stage's own cap travels with its stage). For every built-in it is
    the former declaration, its role contract's outputs and caps (asserted at import)."""
    caps = {}
    for stage in held["stages"]:
        for name, size in stage["produces"]:
            caps[name] = max(size, caps.get(name, 0))
    return [[name, caps[name]] for name in role_contract.OUTPUT_ORDER if name in caps]


def reserved_name(name):
    """Is NAME a built-in template's name, which no installed template may take (`installable`, `template check`)?"""
    return name in {one["name"] for one in BUILTINS.values()}


def _stage(value, index, earlier, names, template):
    what = f"template {template}"
    where = f"{what}'s stage {index + 1}"
    taken = boundaries.document(value, where, required=STAGE_MEMBERS, optional=STAGE_OPTIONAL)
    key = _slug(taken["id"], f"{where}'s id")
    where = f"{what}'s stage {name_value(key)}"
    if key in earlier:
        _refuse(f"{what} has two stages with the id {name_value(key)}. Give each stage its own id")
    name = _phase_name(taken["name"], template, f"stage {name_value(key)}", names)
    role = _slug(taken["role"], f"{where}'s role")
    if taken["kind"] not in KINDS:
        _refuse(f"{where}'s kind is one of {', '.join(KINDS)} (a worker changes files, or judges a candidate); "
                f"this is {name_value(taken['kind'])}. Use one of them")
    depends = _list(taken["depends_on"], f"{where}'s depends_on")
    for one in depends:
        if type(one) is not str:
            _refuse(f"{where}'s depends_on lists stage ids; {name_value(one)} is not one. Write the id of an earlier "
                    f"stage as a string")
        if one == key:
            _refuse(f"{where} depends on itself. Remove {name_value(key)} from its depends_on")
        if one not in earlier:
            _refuse(f"{where} depends on {name_value(one)}, which is no earlier stage. Name an earlier stage's id, "
                    f"and list stages in the order they run")
    if len(set(depends)) != len(depends):
        _refuse(f"{where} names a dependency twice. Name each once")
    consumes = _list(taken["consumes"], f"{where}'s consumes")
    for one in consumes:
        # What a dependency makes available is what it writes, and each kind writes only its own outputs.
        if not any(one in written_outputs(earlier[up]) for up in depends):
            _refuse(f"{where} consumes {name_value(one)}, which no stage it depends on writes (a produce stage writes "
                    f"{', '.join(role_contract.KIND_OUTPUTS['produce'])}; a review "
                    f"{', '.join(role_contract.KIND_OUTPUTS['review'])}). Depend on the stage that writes it, or "
                    f"remove it from consumes")
    if len(set(consumes)) != len(consumes):
        _refuse(f"{where} consumes an output twice. Name each once")
    produces = _declarations(taken["produces"], where)
    kind = taken["kind"]
    written = _output_names(produces)
    foreign = [one for one in written if one not in role_contract.KIND_OUTPUTS[kind]]
    if foreign:
        _refuse(f"{where} is a {kind} stage and produces {', '.join(foreign)}, which another kind writes (a produce "
                f"stage writes {', '.join(role_contract.KIND_OUTPUTS['produce'])}; a review "
                f"{', '.join(role_contract.KIND_OUTPUTS['review'])}). Remove {', '.join(foreign)} from its produces")
    owed = [one for one in role_contract.KIND_OWES[kind] if one not in written]
    if owed:
        _refuse(f"{where} is a {kind} stage and does not produce {', '.join(owed)}, which that kind writes. Add "
                f"{', '.join(owed)} to its produces")
    held = {"id": key, "name": name, "role": role, "kind": kind, "depends_on": list(depends),
            "consumes": list(consumes), "produces": produces}
    # 084B2a (owner rulings 2026-12-20/21): THE STAGE'S OWN TIER AND PROVIDER, each optional. A tier is any
    # non-negative integer (what it means is the instance's tier map, read up front with an instance); a provider is
    # any slug -- nothing here lists providers, so a further provider needs only its adapter.
    if "tier" in taken:
        held["tier"] = stage_tier(taken["tier"], where)
    if "provider" in taken:
        held["provider"] = stage_provider(taken["provider"], where)
    if "approval" in taken:
        if taken["approval"] not in APPROVALS:
            _refuse(f"{where}'s approval is {', '.join(name_value(one) for one in APPROVALS)}, or omitted; this is "
                    f"{name_value(taken['approval'])}. Write \"approval\": \"owner\" or remove it")
        held["approval"] = taken["approval"]
    if "instructions" in taken:
        text = taken["instructions"]
        if type(text) is not str or not text.strip() or len(text.encode("utf-8")) > MAX_INSTRUCTIONS_BYTES:
            _refuse(f"{where}'s instructions are nonblank text of at most {MAX_INSTRUCTIONS_BYTES} UTF-8 bytes. "
                    f"Shorten them, or remove the member")
        held["instructions"] = text
    if "resource_limits" in taken:
        from .worker_resources import caps
        caps(taken["resource_limits"], partial=True)
        held["resource_limits"] = taken["resource_limits"]
    return held


def _shape(document, what):
    """Every rule of a template file that needs nothing outside it (DESIGN SCH-1c, Validation)."""
    # A FRACTIONAL TIER (`2.5`) is refused as a tier, naming the fix, before the JSON owner refuses it as a float.
    stages = document.get("stages") if type(document) is dict else None
    for index, one in enumerate(stages if type(stages) is list else ()):
        if type(one) is dict and type(one.get("tier")) is float:
            key = one.get("id")
            stage_tier(one["tier"], f"template {document.get('template')}'s stage "
                                    f"{name_value(key) if type(key) is str else index + 1}")
    taken = boundaries.document(own(document, what=what), what, required=FILE_MEMBERS)
    if taken["schema"] != FILE_SCHEMA:
        _refuse(f"{what} is {name_value(FILE_SCHEMA)}; this says {name_value(taken['schema'])}. Set \"schema\" "
                f"to {name_value(FILE_SCHEMA)}")
    template = taken["template"]
    name, number = versioned(template, f"{what}'s template")
    what = f"template {template}"
    stages = _list(taken["stages"], f"{what}'s stages")
    if not 1 <= len(stages) <= MAX_FILE_STAGES:
        _refuse(f"{what} has {len(stages)} stages and a template has 1-{MAX_FILE_STAGES}. Split or merge stages")
    held, names = {}, {}
    for index, one in enumerate(stages):
        stage = _stage(one, index, held, names, template)
        held[stage["id"]] = stage
    order = list(held.values())
    # SERIAL: stages run one at a time, so each stage must (transitively) follow the one listed before it.
    ancestors = {}
    for stage in order:
        ancestors[stage["id"]] = set(stage["depends_on"]).union(*(ancestors[up] for up in stage["depends_on"]))
    for before, stage in zip(order, order[1:]):
        if before["id"] not in ancestors[stage["id"]]:
            _refuse(f"{what}'s stage {name_value(stage['id'])} does not depend on {name_value(before['id'])}, so the "
                    f"two could run at once, and stages run one at a time. Add {name_value(before['id'])} to its "
                    f"depends_on")
    # EACH REVIEW JUDGES EXACTLY ONE PRODUCER'S CANDIDATE, and a producer has at most one review (S2 is later).
    reviewed = {}
    for stage in order:
        if stage["kind"] != "review":
            continue
        producers = [up for up in stage["depends_on"] if held[up]["kind"] == "produce"]
        if role_contract.CANDIDATE_OUTPUT not in stage["consumes"] or len(producers) != 1:
            _refuse(f"{what}'s review stage {name_value(stage['id'])} must consume "
                    f"{name_value(role_contract.CANDIDATE_OUTPUT)} from exactly one producer it depends on; it "
                    f"depends on {len(producers)} producer(s) and consumes {', '.join(stage['consumes']) or 'nothing'}. "
                    f"Name the one producing stage it judges in depends_on and {name_value(role_contract.CANDIDATE_OUTPUT)} "
                    f"in consumes")
        if producers[0] in reviewed:
            _refuse(f"{what}'s producer {name_value(producers[0])} has two reviews, {name_value(reviewed[producers[0]])} "
                    f"and {name_value(stage['id'])}; several reviews of one producer are a later slice (S2). Keep one "
                    f"review per producer")
        reviewed[producers[0]] = stage["id"]
    producers = [stage for stage in order if stage["kind"] == "produce"]
    last = order[-1]
    if not producers or last["kind"] != "review" or reviewed.get(producers[-1]["id"]) != last["id"]:
        _refuse(f"{what}'s last stage {name_value(last['id'])} is not the delivery review. The last stage is the review "
                f"of the last producer{' (' + name_value(producers[-1]['id']) + ')' if producers else ''}, so every "
                f"other stage finishes before it: end the template with that review")
    approvals = [stage["id"] for stage in order if "approval" in stage]
    if len(approvals) > 1:
        _refuse(f"{what} asks for owner approval after {', '.join(name_value(one) for one in approvals)}; a template "
                f"has at most one approval. Keep one")
    if approvals and approvals[0] == last["id"]:
        _refuse(f"{what} asks for owner approval after its last stage {name_value(last['id'])}; delivery is the owner's "
                f"integration already. Move the approval to an earlier stage, or remove it")
    # THE PAIRED OUTPUTS: a template's producers write `handoff` exactly when its reviews write `response`.
    handoff, response = role_contract.PAIRED_OUTPUTS
    paired = {stage["id"]: (handoff if stage["kind"] == PRODUCE else response) in written_outputs(stage)
              for stage in order}
    if len(set(paired.values())) != 1:
        without = [key for key, has in paired.items() if not has]
        _refuse(f"{what}'s producers write {name_value(handoff)} exactly when its reviews write {name_value(response)}, "
                f"and {', '.join(name_value(one) for one in without)} do(es) not. Add {name_value(handoff)} to every "
                f"producer's and {name_value(response)} to every review's produces, or remove both everywhere")
    # 084L2 (owner Round 13 decision 1): a delivery review on a producer's provider is the Run's question, not the
    # file's -- another provider is preferred, and required only under `--provider-diversity required`, which the
    # binding sets (`cost_tier.binding_sets`) refuse up front when no set meets it.
    return {"template": template, "version": TEMPLATE_PREFIX + template, "name": name, "number": number,
            "digest": digest(taken), "stages": order}


def check_file(document, *, what="a job template file"):
    """ONE template file, checked by every rule that needs nothing outside it (DESIGN SCH-1c), or a refusal naming the
    fix. Answers the normalized file: its `template`, exact `version`, `name`, `number`, `digest` (of its canonical
    JSON) and `stages` (each `produces` an [[output, max_bytes], ...] list, and `tier`/`provider` when stated)."""
    return _shape(document, what)


def installable(held, installed):
    """`template add`'s identity rule: a built-in's name is refused; an installed `NAME/N` with the same digest is
    `True` (a no-op), with another digest refused naming the next free version after N; else `False` (install it)."""
    if reserved_name(held["name"]):
        _refuse(f"{held['name']} is a built-in template name. Name your template something of your own (for example "
                f"'team-{held['name']}/1')")
    same = installed.get(held["template"])
    if same is None:
        return False
    if same["digest"] == held["digest"]:
        return True
    # THE NEXT FREE VERSION AFTER THIS ONE: `/1` conflicting with `/2` free names `/2`, whatever later ones exist.
    following = held["number"] + 1
    while held["name"] + "/" + str(following) in installed:
        following += 1
    _refuse(f"{held['template']} is installed with other content ({same['digest']}); an installed template never "
            f"changes. Set \"template\" to {name_value(held['name'] + '/' + str(following))} and add it again")


def installed_templates(destination):
    """`NAME/N` -> the checked template (with its `path`) of every file installed under `<destination>/config/
    templates/`, each checked as `template add` checked it (a file not named for its template refuses)."""
    place = os.path.join(str(destination), INSTALLED_DIRECTORY)
    try:
        names = sorted(os.listdir(place))
    except FileNotFoundError:
        return {}
    held = {}
    for one in names:
        if one.startswith("."):
            continue
        path = os.path.join(place, one)
        with open(path, "rb") as reading:
            payload = reading.read(MAX_FILE_BYTES + 1)
        checked = check_file(file_of_bytes(payload, what=f"the installed template file {path}"),
                             what=f"the installed template file {path}")
        if file_name(checked["template"]) != one:
            _refuse(f"{path} holds {checked['template']}, not the template its name says. Move it out of {place}")
        held[checked["template"]] = dict(checked, path=path)
    return held


def builtin_bytes(name):
    """The packaged file of built-in `NAME/N`, exactly as shipped."""
    with open(os.path.join(BUILTIN_DIRECTORY, file_name(name)), "rb") as reading:
        return reading.read(MAX_FILE_BYTES + 1)


def _declaration(held):
    """A built-in file as the frozen declaration `resolve` and every reader already read: its stages as roles keyed
    by stage id (a built-in's stage ids are today's kind words, so no stage id moves), each producing its own kind's
    outputs (`role_contract.KIND_OUTPUTS`), and the three rules derived from the kinds -- completion on the delivery
    review, correction repeating the last producer and that review, failure held."""
    order = held["stages"]
    last = order[-1]
    producer = [one for one in order if one["kind"] == "produce"][-1]
    roles = []
    for one in order:
        role = {"role": one["id"], "kind": one["id"], "depends_on": tuple(one["depends_on"]),
                "consumes": tuple(one["consumes"]),
                "produces": written_outputs(one)}
        if "resource_limits" in one:
            role["resource_limits"] = dict(one["resource_limits"])
        roles.append(role)
    return {
        "version": held["version"],
        # ONE TERMINAL POLICY, from the vocabulary that has one member (W71830: a wedged Job is reported and
        # contained), and THE ONE OVERRIDE an ordinary request may state, `execution_limits` (SCH-1a).
        "terminal_policy": documents.TERMINAL_POLICIES[0],
        "permitted_overrides": ("execution_limits",),
        "roles": tuple(roles),
        # REV-1/REV-4: the delivery review's accepted verdict, read from its one findings output, delivers the
        # reviewed candidate.
        "completion": {"outcome": review_driver.VERDICT_OUTCOMES[0], "deciding_role": last["id"],
                       "verdict_output": review_driver.FINDINGS_OUTPUT, "delivers": CANDIDATE_OUTPUT},
        # REV-3: routine repairs iterate on the same line, the producer and then its review.
        "correction": {"outcome": review_driver.VERDICT_OUTCOMES[1],
                       "episode_ending": documents.CORRECTION_ENDINGS[0], "repeats": (producer["id"], last["id"])},
        # REC-7's supported repeat, named by its owning operation; naming it is not performing it.
        "failure": {"outcome": review_driver.VERDICT_OUTCOMES[2], "terminal_policy": documents.TERMINAL_POLICIES[0],
                    "stage_state": "exceptional", "recovery_operation": fresh_attempt.ADMIT_KIND},
    }


# THE BUILT-INS, read and checked at import: a file the validator refuses fails the build where it ships.
BUILTINS = {}
for _file in BUILTIN_FILES:
    with open(os.path.join(BUILTIN_DIRECTORY, _file), "rb") as _reading:
        _held = check_file(file_of_bytes(_reading.read(MAX_FILE_BYTES + 1), what=f"the built-in template {_file}"),
                           what=f"the built-in template {_file}")
    assert file_name(_held["template"]) == _file, _file
    BUILTINS[_held["template"]] = _held
BUILTINS = _frozen(BUILTINS)
del _file, _reading, _held

# THE ONE BRIDGE, until 084E and 084A2. design-code/1's file is its approved target -- two explicit producer/
# reviewer pairs on the implementation and review roles, named Design, Design review, Implementation and Review (owner
# O4). Its Runs still continue the approved design inside one implementation assignment (`design_approval`,
# `episodes._stored_pair(design=True)`), and its workers' role contract has the two roles. So until the approval is a
# field (084E) and the lanes come from the file (084A2), a design-code/1 Run keeps its former declaration --
# implementation-review/3's graph under its own version -- and its former names, and nothing admitted, installed or
# pinned moves. The golden test lists this as the file's one intended difference.
_RUNTIME_BRIDGE = {DESIGN_CODE: (IMPLEMENTATION_REVIEW_3, {"implementation": "Design and code", "review": "Review"})}

_AUTHORED = {}
_NAMES = {}
for _held in BUILTINS.values():
    _source, _named = _RUNTIME_BRIDGE.get(_held["version"], (None, None))
    if _source is None:
        _AUTHORED[_held["version"]] = _declaration(_held)
        _NAMES[_held["version"]] = {one["id"]: one["name"] for one in _held["stages"]}
    else:
        _AUTHORED[_held["version"]] = dict(_declaration(BUILTINS[short_name(_source)]), version=_held["version"])
        _NAMES[_held["version"]] = _named
del _held, _source, _named

# THE REGISTERED VERSIONS' PHASE NAMES (SCH-1b), keyed by version and role: each built-in file's stage names. Held
# beside the frozen table rather than inside it, so no registered declaration's bytes move (SCH-2n).
PHASE_NAMES = MappingProxyType({version: MappingProxyType(names) for version, names in _NAMES.items()})
del _NAMES

TEMPLATES = _frozen(_AUTHORED)
# THE AUTHORED DICTIONARIES BECOME UNREACHABLE BY NAME. `_frozen` copied every
# mapping into a fresh one, so after this statement no name in this module
# refers to a mutable member of a registered template.
del _AUTHORED

for _version, _definition in TEMPLATES.items():
    # The key and the entry's own `version` are held together, because a table
    # whose key says one revision and whose body says another is one nobody
    # could pin a resolution to.
    assert _version == _definition["version"], _version
    check_template(_definition)
del _version, _definition
# EVERY REGISTERED VERSION IS NAMED, AND ONLY REGISTERED ROLES ARE: a name for
# a role no template has is a table entry nobody reads.
assert set(PHASE_NAMES) == set(TEMPLATES), set(PHASE_NAMES) ^ set(TEMPLATES)
for _version, _names in PHASE_NAMES.items():
    assert set(_names) == {one["role"] for one in TEMPLATES[_version]["roles"]}, _version
    assert not any("phase" in one for one in TEMPLATES[_version]["roles"]), _version
del _version, _names

# W371294: THE DESCRIPTOR AND THE REGISTRY, HELD TOGETHER AT IMPORT.
#
# The binding lives in `role_contract` and the graph lives here, so these are
# the two places that could disagree -- and a disagreement would mean a
# descriptor describing outputs some other template's roles produce. Each
# assertion below is one such drift, failing where it is written rather than
# at the first Job that selects `/2`.
#
# `/1` CARRIES NO CONTRACT, asserted rather than assumed: that absence IS the
# preserved legacy path, and a descriptor that acquired `/1` would reinterpret
# every Job already resolved against it.
assert role_contract.contract_for(IMPLEMENTATION_REVIEW) is None
assert set(role_contract.TEMPLATE_CONTRACTS) <= set(TEMPLATES)
# W385694: `/3` and `/4` are handoff-capable. Asserted in both directions, so a
# descriptor binding that drifted onto an older revision would fail here rather
# than let an already admitted `/1` or `/2` Job yield a handoff its consumers
# have no branch for.
assert role_contract.is_handoff_capable(IMPLEMENTATION_REVIEW_3)
assert role_contract.is_handoff_capable(IMPLEMENTATION_REVIEW_4)
assert not any(role_contract.is_handoff_capable(_one) for _one in
               (IMPLEMENTATION_REVIEW, IMPLEMENTATION_REVIEW_2))

for _version in role_contract.TEMPLATE_CONTRACTS:
    _contract = role_contract.contract_for(_version)
    # The descriptor names the template it describes, and that template is
    # the one it is registered under.
    assert _contract["template"] == _version, _version
    _declared = {one["name"] for one in _contract["outputs"]}
    _produced = {one for _role in TEMPLATES[_version]["roles"]
                 for one in _role["produces"]}
    # EVERY PRODUCED OUTPUT IS DECLARED AND EVERY DECLARED OUTPUT IS
    # PRODUCED. One direction alone is not enough: an undeclared output is a
    # result with no concrete contract, and a declared output no role
    # produces is a contract about something this workflow never makes.
    assert _declared == _produced, (_declared, _produced)
    # And the candidate output this table already names is the one the
    # descriptor declares for it -- the same cross-check this module's
    # `CANDIDATE_OUTPUT` comment describes against the worker image's copy,
    # applied to the descriptor's.
    assert role_contract.CANDIDATE_OUTPUT == CANDIDATE_OUTPUT
    for _role in TEMPLATES[_version]["roles"]:
        _named = [one for one in _contract["roles"]
                  if one["role"] == _role["role"]]
        assert len(_named) == 1, _role["role"]
        assert set(_named[0]["produces"]) == set(_role["produces"]), _role
        assert set(one["output"] for one in _named[0]["consumes"]) == set(
            _role["consumes"]), _role
del _version, _contract, _declared, _produced, _role, _named

# 084A1/084B2a: EACH BUILT-IN FILE'S RUN OUTPUT DECLARATION (the union of what its stages write) IS THE FORMER ONE --
# names, order and caps equal to its bound role contract's outputs (or, for `/1`, which is bound to none, the legacy
# one-output-each declaration at the legacy cap) -- and each file role is one of the contract's roles.
for _held in BUILTINS.values():
    _caps = role_contract.declared_caps(_held["version"]) or [
        [one, role_contract.MAX_OUTPUT_BYTES] for one in role_contract.OUTPUT_ORDER[:3]]
    _contract = role_contract.contract_for(_held["version"])
    assert _detached(run_outputs(_held)) == _caps, _held["template"]
    for _each in _held["stages"]:
        assert _contract is None or _each["role"] in {one["role"] for one in _contract["roles"]}, _each
del _held, _caps, _contract, _each


def template_of(version):
    """One template this build carries, selected by its exact version.

    An unknown version REFUSES and names what this build holds. Guessing the
    nearest one would resolve a Job under a workflow nobody selected, which is
    the whole reason the version is in the name.

    WHAT COMES BACK CANNOT BE WRITTEN TO, at any depth. Review
    2026-10-26T17-46-15Z R2: this answered with the registered dictionary
    itself, so inspecting a template was indistinguishable from being able to
    edit one -- and the reviewer's probe assigned through this return value
    and changed what the NEXT resolution of the same version delivered. The
    table is `_frozen` now, so this hands back the real declaration and
    assigning to any member of it raises rather than succeeding quietly. A
    caller that wants a mutable copy can make one, and a copy changes nothing.
    """
    boundaries.text(version, "a job template version")
    if version not in TEMPLATES:
        _refuse(f"this build carries the job templates "
                f"{', '.join(name_value(one) for one in sorted(TEMPLATES))}; "
                f"{name_value(version)} is not one of them. A template this "
                f"build does not hold is a workflow it cannot resolve, and "
                f"resolving the nearest one would run a Job under stages, "
                f"gates and rules nobody selected")
    return TEMPLATES[version]


def run_template(version, installed=None):
    """084B2c: THE DEFINITION A RUN ON `version` IS RESOLVED AND DISPATCHED FROM: a built-in's (`template_of`), else
    INSTALLED's -- a team template's checked file (`installed_templates`, as `template add` installed it), read as a
    built-in file is read (`_declaration`), deeply immutable. Without one an unknown version refuses in `template_of`'s
    words."""
    if installed is None or version in TEMPLATES:
        return template_of(version)
    if short_name(installed["version"]) != short_name(version):
        _refuse(f"the installed template file holds {name_value(installed['version'])}, not {name_value(version)}; "
                f"name the template it installs")
    return _frozen(_declaration(installed))


def handoff_capable(resolution):
    """084B2c: whether a Run's own resolution declares the native handoff -- a stage producing `handoff` (a template
    file's producers write it exactly when its reviews write `response`, `check_file`). For every built-in it is
    `role_contract.is_handoff_capable` of its version (asserted below)."""
    return role_contract.HANDOFF_OUTPUT in {name for one in resolution["stages"] for name in one["produces"]}


def schedule_words(job, selector="<instance>", *, source_commit="<commit>", run_id=None):
    """THE ONE `job schedule J` command a hint names (080, review r1 K/C-e): every operand it requires, its template
    (07U: refused without one) included; `run_id`, given, names a new Run id."""
    return ["job", "schedule", str(job), "--instance", str(selector), "--task", "<task>", "--acceptance", "<criterion>",
            "--job-scope", "<path>", "--source-commit", source_commit, "--template", "<template>",
            *(["--run-id", run_id] if run_id else []), "--request-file", "<new-file>"]


def add_worker_words(role, selector="<instance.json>", *, template="<template>", worker_id="<worker-id>",
                     request_id="<new-uuid>", document="<document>"):
    """THE ONE `pool add-worker` command adding a new worker (080, review r3 K: every printer -- the pool commands,
    the scheduler's fix forms -- builds it here): an implementation or review worker names its account, model, level
    and reported identity; any other role is a precomposed `--worker <document>`; every one names its template
    (07U), the Job's own when known. Each operand the operator chooses is a placeholder."""
    chosen = (["--role", role, "--account", "<account>", "--model", "<model>", "--reasoning-level", "<level>",
               "--reported-identity", "<identity>"] if role in ("implementation", "review") else ["--worker", document])
    return ["pool", "add-worker", worker_id, "--instance", str(selector), "--request-id", request_id, *chosen,
            "--template", short_name(template)]


def phase_names(version):
    """Stage kind -> a template's phase display name, `{}` when unregistered.

    Describes the TEMPLATE as this build registers it, for resolution and
    inspection. It is NOT how a Job's phases are named on status surfaces:
    those read the names the Job's own retained resolution recorded
    (`projection`), so a registry change never relabels an admitted Job.
    """
    if type(version) is not str or version not in TEMPLATES:
        return {}
    return {role["kind"]: _phase_of(version, role)
            for role in TEMPLATES[version]["roles"]}


def _phase_of(version, role):
    return role["phase"] if "phase" in role else PHASE_NAMES[version][role["role"]]


def template_document(version):
    """One registered template as plain JSON data, detached.

    THE FROZEN DECLARATION IS NOT JSON. `MappingProxyType` is what makes
    `template_of`'s answer unwritable, and it is also something
    `json.dumps`, `copy.deepcopy` and `contracts.own` all refuse -- so an
    inspection surface that only answered proxies would be immutable and
    unusable. This answers the same declaration as exact built-in documents
    and lists: serializable, copyable, freely mutable, and connected to
    nothing. Mutating it changes no later resolution, which is the property
    review 2026-10-26T17-46-15Z R2 requires of every supported way of looking
    at a template.
    """
    return _detached(template_of(version))


def submission_id_for(job_id):
    """The submission identity a request that states none resolves to.

    `fresh_attempt.admit`'s own derivation, spelled the same way, so the two
    ways a Job identity reaches this store derive one name rather than two.
    """
    return f"sub-{boundaries.identity(job_id, 'a Job id')}"


def requested_version(request):
    """084B2b (owner rulings 2026-12-19/21): THE ONE RULE that a request names its template -- there is no default,
    configured or built in. The version it names (as text), or the refusal naming `--template`."""
    if "template" not in request:
        _refuse("a job template request names its template: run the command with --template NAME/N (`template list` "
                "names them); there is no default template. Nothing was resolved")
    return boundaries.text(request["template"], "a job template version")


def resolve(request, *, configuration=None, installed=None):
    """One request, resolved against one frozen template and one deployment.

    084B2c: INSTALLED is the checked file of the team template the request names (`run_template`); a built-in is
    resolved from this build's own table, as before.

    Answers a `baton.v12.job-template-resolution/1` document whose
    `submission` member is a normalized submission this build has already run
    through `documents.owned_submission`. Nothing is written, nothing is
    locked and no store is opened: admission is `submission.submit`'s and the
    operation that reaches it is W361912's.
    """
    # THE SECRET CHECK IS FIRST, which is `check_no_durable_secret`'s own rule
    # for wherever both apply. A request carries prose an operator pasted and
    # this answer is composed to be recorded, so a credential in it has to be
    # refused AS one rather than as whatever structural fault is also present.
    from . import verification_profiles
    if isinstance(request, dict) and request.get("schema") == verification_profiles.REQUEST_SCHEMA:
        return verification_profiles.resolve_template(request, configuration, installed=installed)
    check_no_durable_secret(request, "a job template request")
    taken = boundaries.document(request, "a job template request",
                                required=REQUEST_MEMBERS,
                                optional=REQUEST_OPTIONAL)
    if taken["schema"] != REQUEST_SCHEMA:
        _refuse(f"a job template request is {name_value(REQUEST_SCHEMA)}; "
                f"this is {name_value(taken['schema'])}")
    held = _configuration(configuration)
    version = requested_version(taken)
    origin = SELECTION_ORIGINS[0]
    definition = run_template(version, installed)
    from . import stage_roles
    builtin = version in TEMPLATES or installed is None
    records = stage_roles.template_stages(version) if builtin else stage_roles.file_stages(installed)

    task = _task(taken["task"])
    source = _source(taken["source"])
    scope = _scope(taken["scope"], task["job_id"])
    acceptance = _acceptance(taken["acceptance"])
    # `taken.get` WOULD HAVE READ A PRESENT NULL AS AN ABSENT MEMBER, which
    # is the distinction this contract keeps everywhere else -- including one
    # level down, where `execution_limits: null` is refused as "neither". A
    # request that wrote `overrides: null` stated something, and reading it as
    # silence would answer a resolution it did not ask for.
    overrides = _overrides(taken["overrides"] if "overrides" in taken
                           else _ABSENT, definition)
    # W383217: THE CONTROL SELECTION, owned by its owner; a present null is
    # refused there as "neither", like the override member one line up.
    control = (job_control.owned_control(taken["control"])
               if "control" in taken else None)
    job_control.require_ordinary_profile(control)
    stages = _stages(definition, task, held["profiles"], records,
                     by_key=True if held["per_stage"] else None if builtin else False)
    from . import worker_resources
    limits = dict(overrides.get("execution_limits", {}))
    requested = limits.get("worker_resources", {})
    unknown = set(requested) - {stage["kind"] for stage in stages}
    if unknown:
        _refuse("resource requests name phases outside this template: " + ", ".join(sorted(unknown)))
    effective = {}
    for stage, role in zip(stages, definition["roles"]):
        selection = dict(role.get("resource_limits", {}))
        selection.update(requested.get(stage["kind"], {}))
        effective[stage["kind"]] = worker_resources.resolve(selection, stage.get("resource_bounds"))
    limits["worker_resources"] = effective
    submission = _submission(definition, task, source, scope, stages,
                             dict(overrides, execution_limits=limits), control)
    answer = {
        "schema": RESOLUTION_SCHEMA,
        "template": {"version": definition["version"], "origin": origin,
                     "permitted_overrides":
                         list(definition["permitted_overrides"])},
        # THE REQUEST'S OWN FOUR, PRESERVED EXACTLY. The submission has
        # nowhere to carry a statement or an acceptance criterion -- it names
        # Jobs, identities, stages, profiles, scope and policy, and SHOULD
        # not grow prose members -- so what the Work was asked for and what it
        # will be judged against live here, in the document a later admission
        # records. This leaf ENFORCES nothing with either, which is the same
        # split `documents._job` states for the test scope it stores.
        "task": task,
        "source": source,
        # BOTH SCOPES, SEPARATELY NAMED. Only `tests` reaches the
        # submission; `work` is the selected scope a reviewer and an
        # integrator read a proposal against, and it is resolved intent here
        # rather than a grant of anything.
        "scope": {"work": list(scope["work"]),
                  "tests": list(scope["tests"])},
        "acceptance": list(acceptance),
        # The selections the request actually made, beside the permitted set
        # above. WHERE each resolved ceiling came from is not restated here:
        # `execution_limits.resolved` already reports `job` or `compatibility`
        # per boundary, and a second account of one fact is the one that goes
        # stale.
        "overrides": overrides,
        "stages": stages,
        "rules": {"completion": _rule(definition["completion"]),
                  "correction": _rule(definition["correction"]),
                  "failure": _rule(definition["failure"])},
        # RESOLVED THROUGH THE GENERATION THIS BUILD WOULD ADMIT THIS JOB
        # UNDER, read at call time, and the generation is IN the answer.
        #
        # AND THAT PIN IS DESCRIPTIVE, WHICH IS THE WHOLE OF R1. Review
        # 2026-10-26T17-46-15Z: the submission carries only what a Job
        # REQUESTED, and `submission._job` stamps the generation at SUBMIT
        # time from this same constant -- so a default change between resolving
        # and admitting leaves a saved resolution reporting 3600 for a Job the
        # store admitted at 7200, with byte-identical submissions and no
        # refusal anywhere. I had asserted the opposite, and the submission
        # alone preserves NOTHING about these numbers. What closes it is
        # `submission_for_admission` below: a consumer cannot take the
        # document out of a resolution this build would no longer produce.
        "execution_limits": execution_limits.resolved(
            execution_limits.admission_requested(limits, control),
            execution_limits.CURRENT_GENERATION),
        "submission": submission,
    }
    if control is not None:
        answer["control"] = {"profile": control["profile"],
                             "resolved": job_control.resolved(
                                 control["profile"])}
    # OWNED ON THE WAY OUT, as the thing it is: an exact built-in document a
    # caller cannot reach back into and this module cannot leak a live
    # reference out of. It also proves the whole answer is within the frozen
    # structural bounds, which is what makes `resolution_digest` able to
    # exist at all.
    return own(answer, what="a job template resolution")


def _rule(held):
    """One rule document, copied into built-in lists.

    The table's sequences are tuples so nobody can append to them through an
    answer; `own` refuses a tuple, so the copy is not optional.
    """
    return {name: (list(value) if type(value) is tuple else value)
            for name, value in held.items()}


def _configuration(configuration):
    """The deployment's half, owned, with this build's answers for absences.

    A caller that supplies NONE gets no profiles -- which resolves nothing, because every role needs one and the
    refusal below names the role. That is deliberate: a resolution with an
    invented profile digest would be admitted by `documents` and matched
    against the installed pool by `scheduler.reserve`, where it would fail as
    "no eligible worker" long after the operator could tell why.
    """
    if configuration is None:
        configuration = {"schema": CONFIGURATION_SCHEMA, "profiles": {}}
    taken = boundaries.document(configuration, "a job template configuration",
                                required=CONFIGURATION_MEMBERS,
                                optional=CONFIGURATION_OPTIONAL)
    if taken["schema"] != CONFIGURATION_SCHEMA:
        _refuse(f"a job template configuration is "
                f"{name_value(CONFIGURATION_SCHEMA)}; this is "
                f"{name_value(taken['schema'])}")
    # The profile table is keyed by STAGE KIND, closed to the kinds this build
    # knows. It is deliberately not keyed by template role: a deployment
    # configures its installed workers once and several template revisions
    # read the same table, so an entry for a kind the SELECTED template does
    # not carry is a legitimate configuration rather than an error. What is
    # not legitimate is a key that is not a stage kind at all.
    profiles = profile_table(taken["profiles"], "a job template configuration's profiles")
    if "keyed" in taken and taken["keyed"] != PER_STAGE:
        _refuse(f"a job template configuration's keyed is {name_value(PER_STAGE)} (a table written per stage key) or "
                f"absent; this is {name_value(taken['keyed'])}. Fix: remove keyed, or key every profile by its stage key "
                f"and state keyed {name_value(PER_STAGE)}")
    return {"profiles": {kind: _profile(kind, profiles[kind])
                         for kind in profiles}, "per_stage": "keyed" in taken}


def profile_table(value, what):
    """084B2c: THE ONE RULE for a profile table's keys: each a stage kind, or a team template's role (its workers'
    profiles are read by the stage's role, `_stages`) -- any stage key a template file admits (`documents.stage_key`)."""
    taken = boundaries.document(value, what)
    for kind in taken:
        documents.stage_key(kind, f"{what}' stage", recorded=True)
    return taken


def _profile(kind, entry):
    taken = boundaries.document(entry, f"the {kind} runtime profile",
                                required=PROFILE_MEMBERS, optional=("eligible_profiles", "provider_diversity", "resource_bounds"))
    from .profile_choices import own as choices
    return {**choices(taken), "profile_name": boundaries.text(taken["profile_name"],
                                            "a requested profile name"),
            "profile_digest": boundaries.text(taken["profile_digest"],
                                              "a requested profile digest")}


def statement_over(length, what="a task statement"):
    """08B: the one refusal text for a statement or Job objective over `MAX_STATEMENT`. A request id
    (and a retained request file) is bound to its operands, so the shortened text is a NEW request."""
    return (f"{what} is at most {MAX_STATEMENT} characters and this is {length}; "
            f"shorten it to {MAX_STATEMENT} characters or fewer and run the command again with a new "
            f"request id (and a new --request-file where the command takes one); {BRIEF_IN_REPOSITORY}")


def check_statement(statement):
    """08B: a task statement within `MAX_STATEMENT`, refused before anything retains it."""
    if len(statement) > MAX_STATEMENT:
        _refuse(statement_over(len(statement)))
    return statement


def _task(entry):
    taken = boundaries.document(entry, "a job template request's task",
                                required=TASK_MEMBERS,
                                optional=TASK_OPTIONAL)
    job_id = boundaries.identity(taken["job_id"], "a Job id")
    # ONE WORK FOR THE WHOLE JOB, which is the fact a generic parser cannot
    # enforce and a hand-authored document gets wrong. A development line is
    # one `(authority_uuid, work_id)` pair and the independent reviewer is an
    # assignment of that same Work, so a Job whose stages named two Works
    # would parse and never attach.
    work_id = boundaries.text(taken["work_id"], "the Work a Job runs under")
    statement = check_statement(boundaries.text(taken["statement"], "a task statement"))
    return {"job_id": job_id, "work_id": work_id,
            "submission_id": (boundaries.identity(taken["submission_id"],
                                                  "a submission id")
                              if "submission_id" in taken
                              else submission_id_for(job_id)),
            "statement": statement}


def _source(entry):
    """The Job's immutable input identity, which is what SOURCE means here.

    `documents._job` requires an `input_digest` and a `policy_digest` per Job
    and `integration.admission` correlates a producing worker's own runtime
    manifest against them. Neither is computed here: this module walks no
    tree, opens no store and reaches no manifest -- the digests are facts a
    source profile and a policy already established, and inventing either
    would put a syntactically valid placeholder where a reader expects
    evidence.
    """
    taken = boundaries.document(entry, "a job template request's source",
                                required=SOURCE_MEMBERS)
    return {"input_digest": boundaries.text(taken["input_digest"],
                                            "a Job's input digest"),
            "policy_digest": boundaries.text(taken["policy_digest"],
                                             "a Job's policy digest")}


def _scope(value, job_id):
    """TWO SCOPES, AND THEY ARE NOT THE SAME AUTHORITY.

    Review 2026-10-26T17-46-15Z R3: the first form took `scope` as a single
    list, called it test-change paths and copied it wholesale into the
    submission's `test_scope` -- so a request that selected the PRODUCT paths
    its task covers was answered with a Job granting test-change authority
    over those product paths, and the selected work scope existed nowhere in
    the resolution at all.

    They are different facts with different owners. `work` is what the task
    covers: the selected scope SCH-1/SCH-1a carry, which a reviewer and an
    integrator read a proposal against. `tests` is the narrower thing
    `documents._job` means by `test_scope` -- "the bounded test-change scope
    the Work was accepted with", which AGENTS.md makes the case-specific
    authority for editing tests. One of them reaches the submission and the
    other does not, so conflating them silently widened or narrowed whichever
    the caller actually meant.

    NEITHER IS ENFORCED HERE and both are preserved exactly, which is the same
    split `documents._job` states for the scope it stores: what a reviewer and
    an integrator do with either is W361912's and the integrator's.

    `work` is NON-EMPTY -- a task that covers nothing is not a task -- and
    `tests` MAY be empty, because a Work that changes no test is the ordinary
    case and is exactly what an empty `test_scope` says. Both are held to
    `check_relative_path`, which is `documents._paths`' own rule reached
    rather than restated.
    """
    taken = boundaries.document(value, "a job template request's scope",
                                required=SCOPE_MEMBERS)
    return {"work": _paths(taken["work"], job_id, "work-scope",
                           empty=False),
            "tests": _paths(taken["tests"], job_id, "test-scope",
                            empty=True)}


def _paths(value, job_id, what, *, empty):
    if type(value) is not list:
        _refuse(f"a job template request's {what} is a list of "
                f"repository-relative paths; this is {name_value(value)}")
    if value == [] and not empty:
        _refuse(f"a job template request's {what} is a non-empty list of "
                f"repository-relative paths; a task that covers no path has "
                f"no selected scope for a reviewer or an integrator to read a "
                f"proposal against. The TEST scope is the one that may be "
                f"empty, and it is a separate member")
    if len(value) > documents.MAX_JOBS:
        _refuse(f"a job template request's {what} names {len(value)} paths "
                f"and a Job admits {documents.MAX_JOBS}")
    held = [check_relative_path(one, f"a {what} path") for one in value]
    if len(set(held)) != len(held):
        _refuse(f"Job {name_value(job_id)}'s {what} names a path more than "
                f"once; one authority set has one spelling")
    return held


def _acceptance(value):
    """The acceptance criteria, preserved and enforced by nothing here.

    REV-2 gives an independent reviewer "a frozen candidate, selected
    requirement and test contract"; this is the selected requirement, carried
    where the resolution can be recorded with it. It is prose and it is
    bounded, for the reason every other bound in this package exists.
    """
    if type(value) is not list or value == []:
        _refuse(f"a job template request's acceptance is a non-empty list of "
                f"criteria; this is {name_value(value)}. A Job with nothing "
                f"to be judged against cannot be independently reviewed, "
                f"which is the stage this template's second role is")
    if len(value) > MAX_ACCEPTANCE:
        _refuse(f"a job template request states {len(value)} acceptance "
                f"criteria and this build admits {MAX_ACCEPTANCE}; "
                f"{BRIEF_IN_REPOSITORY}")
    held = []
    for one in value:
        criterion = boundaries.text(one, "an acceptance criterion")
        if len(criterion) > ACCEPTANCE_LIMIT:
            _refuse(f"an acceptance criterion is at most {ACCEPTANCE_LIMIT} "
                    f"characters and this is {len(criterion)}; "
                    f"{BRIEF_IN_REPOSITORY}")
        held.append(criterion)
    if len(set(held)) != len(held):
        _refuse("a job template request states one acceptance criterion more "
                "than once; a duplicated requirement is one a reviewer could "
                "read as two")
    return held


def _overrides(value, definition):
    """The request's explicit overrides, held to the template's permitted set.

    AN ABSENT MEMBER AND AN EMPTY OBJECT BOTH RESOLVE TO THE PRESERVED
    DEFAULTS, and a FORBIDDEN one refuses rather than being dropped. Dropping
    it would hand back a resolution the caller believes carries a choice it
    does not -- which is the same defect `boundaries._members` refuses extra
    members for, at the one place a caller is actively trying to change
    behaviour.
    """
    permitted = definition["permitted_overrides"]
    if value is _ABSENT:
        return {}
    if type(value) is not dict:
        _refuse(f"a job template request's overrides are an object of "
                f"explicit selections, omitted entirely when the request "
                f"makes none; this is {name_value(value)}")
    # THE REFUSAL NAMES WHAT THIS TEMPLATE PERMITS, which `_members`' generic
    # one does not. A caller stating a forbidden override is actively trying
    # to change behaviour, and "that member is not named" sends them looking
    # for a spelling mistake when the answer is that the stage set, the
    # dependency, the terminal policy and the output contracts are the
    # template's and no request moves them.
    forbidden = sorted(one for one in value if one not in permitted)
    if forbidden:
        _refuse(f"template {name_value(definition['version'])} permits the "
                f"overrides {', '.join(name_value(one) for one in permitted)} "
                f"and this request states "
                f"{', '.join(name_value(one) for one in forbidden)}; the "
                f"stages, the gates, the terminal policy and the result "
                f"contracts are the template's, and a request that could "
                f"move them would be the operator-authored per-Job manifest "
                f"this creation path exists to remove")
    taken = boundaries.document(value, "a job template request's overrides",
                                optional=permitted)
    held = {}
    if "execution_limits" in taken:
        # `None` HERE IS NOT AN OMITTED OVERRIDE, which is the correction
        # `documents._job` already carries for the submission's own member:
        # `owned_execution_limits(None)` is an internal convenience for a Job
        # that stated nothing, and calling it for a member the request really
        # carries would admit `execution_limits: null` and preserve that null
        # as a selection.
        if taken["execution_limits"] is None:
            _refuse(f"a request's execution_limits override is an object of "
                    f"settings, omitted entirely when the request configures "
                    f"nothing; this is {name_value(None)}, which is neither")
        held["execution_limits"] = execution_limits.owned_execution_limits(
            taken["execution_limits"])
    return held


def _stages(definition, task, profiles, frozen, *, by_key):
    """The template's roles, resolved into this Job's stages.

    Every member here is either the template's or the deployment's. The
    request supplies none of them: it named a task, and which stages that task
    owes, which gates them and which worker profile each one requests is what
    selecting a template MEANS.
    """
    from . import stage_roles
    job_id = task["job_id"]
    held = []
    # 084B2c (review r3 1, owner round 4): EACH STAGE'S OWN PROFILE, keyed by its stage key (`creation_ports` derives
    # one lane per stage, `_configuration_of` writes one per stage), so stages sharing a role label are frozen each with
    # its own. 084B2d (084B2c r4 EDGE, 084B2d r1 5): BY_KEY is the table's stated provenance, never inferred from which
    # keys it happens to name: True for a table written per stage key (`keyed: stage`), answered by key; False for any
    # other team-template table, answered by each stage's role -- so a review keyed `implementation` after a producer
    # `make` of role `implementation` takes the review's profile, whatever else the table names; None for a built-in's
    # (keyed by kind), its key where named, else its role (a `design-review` stage's `review`): a built-in's keys and
    # roles are fixed, so the fallback cannot cross stages. The worker LANE is `stage_roles.lane`, from the kind.
    for role, record in zip(definition["roles"], frozen):
        kind = role["kind"]
        profile_kind = (record["key"] if by_key or (by_key is None and record["key"] in profiles)
                        else record["role"])
        if profile_kind not in profiles:
            _refuse(f"template {name_value(definition['version'])} carries a "
                    f"{kind} stage and this deployment configures no {kind} "
                    f"runtime profile; the profile a stage requests is "
                    f"matched against the installed pool, so an operator "
                    f"cannot supply one and a Job must not invent one")
        profile = profiles[profile_kind]
        held.append({
            **{key: profile[key] for key in ("eligible_profiles", "provider_diversity", "resource_bounds") if key in profile},
            "role": role["role"],
            "kind": kind,
            # THE AUTHOR'S PHASE NAME TRAVELS WITH THE RESOLVED STAGE, so a
            # recorded resolution says what each stage is CALLED as well as
            # what it is, and observation reads it back from the Job's own
            # record. It reaches no submission member: the stage keeps its
            # persisted identity (`stage_id` is still the Job and the kind).
            # 084B2c: the record's name -- a built-in's `_phase_of`, a team template's own stage name.
            "phase": record["name"],
            "stage_id": documents.stage_id(job_id, kind),
            # ONE WORK, EVERY STAGE. See `_task`.
            "work_id": task["work_id"],
            "profile_name": profile["profile_name"],
            "profile_digest": profile["profile_digest"],
            # THE GATES ARE THE RECORD'S DEPENDENCIES (084A2): one translation of a declaration's dependencies to
            # stage keys, `stage_roles.template_stages`, and every stage key is the store's `kind`.
            "depends_on": [{"job_id": job_id, "kind": one} for one in record["depends_on"]],
            "consumes": list(role["consumes"]),
            "produces": list(role["produces"]),
            # 084A2: THE FROZEN STAGE RECORD (`stage_roles`) -- key, name, role, kind, dependencies and any tier,
            # provider, approval and instructions, and (084B2d) a template file's own output limits (`outputs`, the
            # `produces` sizes the names above drop) -- so the resolution itself states what each stage is. Optional
            # on read (`owned_resolution`).
            "stage": stage_roles.resolved(record),
        })
    return held


def _submission(definition, task, source, scope, stages, overrides,
                control=None):
    """The normalized submission, PROVED BY ITS REAL OWNER before it is
    answered.

    `documents.owned_submission` is the contract `submission.submit` reaches,
    so running the composed document through it here is what makes "this
    resolution is submittable" a fact rather than an intention -- and a defect
    in this composition surfaces at the request that caused it rather than at
    whatever later call tried to submit it. It is also what returns the
    document in THIS BUILD'S member order, which is the identity a
    resubmission is compared against.

    ONE JOB PER REQUEST. A request names one task, and bundling several into
    one submission would make one caller's refusal another caller's -- which
    is the atomicity `submission._unclaimed` keeps for the document it is
    given, not a property this module should quietly widen.
    """
    entry = {"job_id": task["job_id"],
             "input_digest": source["input_digest"],
             "policy_digest": source["policy_digest"],
             # THE TEST HALF ONLY. R3: the product paths a task covers are
             # not a grant to change tests at those paths, and copying the
             # whole selected scope here was exactly that grant.
             "test_scope": list(scope["tests"]),
             "terminal_policy": definition["terminal_policy"],
             "stages": [{**{key: stage[key] for key in ("eligible_profiles", "provider_diversity", "resource_bounds") if key in stage}, "kind": stage["kind"], "work_id": stage["work_id"],
                         "profile_name": stage["profile_name"],
                         "profile_digest": stage["profile_digest"],
                         "depends_on": [dict(gate)
                                        for gate in stage["depends_on"]],
                         # 084A2: the submitted stage carries the same frozen record its resolved stage does.
                         "stage": dict(stage["stage"])}
                        for stage in stages]}
    # New resolutions materialize per-phase resource caps into /2 limits.
    # Historical /1 submissions still read and replay without rewriting.
    if "execution_limits" in overrides:
        entry["execution_limits"] = dict(overrides["execution_limits"])
        schema = documents.SUBMISSION_SCHEMA
    else:
        schema = documents.SUBMISSION_SCHEMAS[0]
    # W383217: a selected control profile needs the version that names the
    # member, for the same one-intent-one-identity reason.
    if control is not None:
        entry["control"] = dict(control)
        schema = documents.SUBMISSION_CONTROL_SCHEMA
    document = {"schema": schema, "submission_id": task["submission_id"],
                "jobs": [entry]}
    owned = documents.owned_submission(document)
    _agrees(definition, task, stages, owned)
    return owned


def _agrees(definition, task, stages, owned):
    """The normalized document still encodes the template's declared graph.

    WHY THIS IS CHECKED AFTER NORMALIZATION RATHER THAN TRUSTED BEFORE IT.
    `owned_submission` is a separately owned contract with its own refusals,
    its own member order and its own bounds, and this module's whole claim is
    that a resolved template produces a submittable document -- so the claim
    is made against the document that actually came back, not against the one
    that went in. A mismatch here is this module's defect, surfaced before a
    caller can record it.
    """
    entry = owned["jobs"][0]
    declared = {documents.stage_id(task["job_id"], stage["kind"]):
                sorted(documents.stage_id(gate["job_id"], gate["kind"])
                       for gate in stage["depends_on"])
                for stage in stages}
    resolved = {documents.stage_id(entry["job_id"], stage["kind"]):
                sorted(documents.stage_id(gate["job_id"], gate["kind"])
                       for gate in stage["depends_on"])
                for stage in entry["stages"]}
    if declared != resolved:
        _refuse(f"template {name_value(definition['version'])} declares the "
                f"stage dependencies {declared} and the normalized submission "
                f"carries {resolved}; a resolution whose document does not "
                f"encode the selected template's own graph is this build's "
                f"defect and is refused rather than answered")
    for stage in stages:
        if stage["work_id"] != task["work_id"]:
            _refuse(f"stage {name_value(stage['stage_id'])} resolved onto a "
                    f"Work other than the task's; one Job is one development "
                    f"line and its reviewer is an assignment of that same "
                    f"Work")


def owned_resolution(resolution):
    """One resolution, proved MEMBER BY MEMBER AND DEPTH BY DEPTH.

    Review 2026-10-26T18-08-59Z R4, and the defect was mine in the verb I
    added for R1. `submission_for_admission` owned the TOP LEVEL and then read
    straight through it -- `taken["template"].get("origin")`,
    `resolution["task"]["job_id"]`, `resolution["scope"]["work"]`,
    `stage["profile_name"]`, `list(resolution["acceptance"])`,
    `dict(resolution["overrides"][name])`. Seven ordinary JSON-shaped
    resolutions therefore left `AttributeError`, `KeyError` and `TypeError`
    at the one surface whose entire purpose is to be the CHECKED DOOR a later
    manager and CLI reach: a consumer asking "is this resolution spendable"
    was handed an internal fault instead of the contract refusal it can act
    on.

    WHY A TOP-LEVEL OWNER WAS NOT ENOUGH, said plainly, because it looked like
    it was. `boundaries.document` proves this document is exact built-in JSON
    data with exactly the members this build names, and that is a real and
    load-bearing fact -- after it, every nested value is data rather than
    behaviour and `type(x) is dict` means what it says. What it does NOT prove
    is anything about the SHAPE of those values, and a resolution is a
    document of documents. So the closed contract has to be stated at every
    level that is later dereferenced, which is what this does.

    AND IT CATCHES NOTHING. The reviewer asked for unexpected programmer
    faults to stay visible, so there is no `except Exception` anywhere here:
    every refusal below is a shape this build decided to refuse, and anything
    else still escapes as the defect it is.

    This is the counterpart to `documents.owned_submission`, and it is public
    for the same reason: a consumer holding a retained resolution can prove it
    without consuming it.
    """
    from . import verification_profiles
    if isinstance(resolution, dict) and resolution.get("schema") == verification_profiles.RESOLUTION_SCHEMA:
        return verification_profiles.owned_resolution(resolution)
    taken = boundaries.document(resolution, "a job template resolution",
                                required=RESOLUTION_MEMBERS,
                                optional=RESOLUTION_OPTIONAL)
    if "control" in taken:
        selection = boundaries.document(taken["control"],
                                        "a resolution's control selection",
                                        required=CONTROL_SELECTION_MEMBERS)
        job_control.owned_control({"profile": selection["profile"]})
        boundaries.document(selection["resolved"],
                            "a resolution's resolved control")
    if taken["schema"] != RESOLUTION_SCHEMA:
        _refuse(f"a job template resolution is "
                f"{name_value(RESOLUTION_SCHEMA)}; this is "
                f"{name_value(taken['schema'])}")
    selection = boundaries.document(taken["template"],
                                    "a resolution's template selection",
                                    required=SELECTION_MEMBERS)
    boundaries.text(selection["version"], "a job template version")
    # THE ORIGIN IS A CLOSED VOCABULARY AND IS CHECKED HERE. It is the one
    # member the re-derivation below cannot compare -- see `_without_origin`
    # -- so without this it would be the one member of a resolution nothing
    # held to anything.
    if selection["origin"] not in SELECTION_ORIGINS:
        _refuse(f"a resolution's template selection came from one of "
                f"{', '.join(name_value(one) for one in SELECTION_ORIGINS)}; "
                f"this is {name_value(selection['origin'])}")
    for one in _members(selection["permitted_overrides"],
                        "a resolution's permitted overrides"):
        boundaries.text(one, "a permitted override name")
    task = boundaries.document(taken["task"], "a resolution's task",
                               required=RESOLVED_TASK_MEMBERS)
    for member in RESOLVED_TASK_MEMBERS:
        boundaries.text(task[member], f"a resolution's task {member}")
    source = boundaries.document(taken["source"], "a resolution's source",
                                 required=SOURCE_MEMBERS)
    for member in SOURCE_MEMBERS:
        boundaries.text(source[member], f"a resolution's {member}")
    scope = boundaries.document(taken["scope"], "a resolution's scope",
                                required=SCOPE_MEMBERS)
    for member in SCOPE_MEMBERS:
        for one in _members(scope[member], f"a resolution's {member} scope"):
            boundaries.text(one, f"a {member}-scope path")
    for one in _members(taken["acceptance"], "a resolution's acceptance",
                        empty=False):
        boundaries.text(one, "an acceptance criterion")
    # THE OVERRIDES ARE A DOCUMENT OF DOCUMENTS and are held to the names this
    # build resolves. `resolve` applies the per-setting rules again on the
    # re-derivation; what this owns is the shape `_request_of` copies.
    overrides = boundaries.document(taken["overrides"],
                                    "a resolution's overrides",
                                    optional=OVERRIDE_MEMBERS)
    for member in overrides:
        boundaries.document(overrides[member],
                            f"a resolution's {member} override")
    stages = _members(taken["stages"], "a resolution's stages", empty=False)
    if len(stages) > documents.MAX_STAGES:
        _refuse(f"a resolution carries {len(stages)} stages and a Job admits "
                f"{documents.MAX_STAGES}")
    from . import stage_roles
    for one in stages:
        # `phase` IS OPTIONAL HERE AND ONLY HERE: every resolution this build
        # composes carries it, and a resolution saved before phase names
        # existed is still owned, admitted and read honestly without one --
        # the observation surfaces label such a stage role-derived instead.
        stage = boundaries.document(one, "a resolved stage",
                                    required=RESOLVED_STAGE_MEMBERS, optional=("phase", "stage", "eligible_profiles", "provider_diversity", "resource_bounds"))
        if "phase" in stage:
            boundaries.text(stage["phase"], "a resolved stage's phase name")
        if "stage" in stage:
            stage_roles.owned_record(stage["stage"], "a resolved stage's frozen record")
        # 084B2c: a stage carrying its frozen record is keyed by its template's stage key (`documents.stage_key`).
        if "stage" in stage:
            documents.stage_key(stage["kind"], "a resolved stage's kind", recorded=True)
        elif stage["kind"] not in documents.STAGE_KINDS:
            _refuse(f"a resolved stage's kind is one of "
                    f"{', '.join(documents.STAGE_KINDS)}; this is "
                    f"{name_value(stage['kind'])}")
        for member in ("role", "stage_id", "work_id", "profile_name",
                       "profile_digest"):
            boundaries.text(stage[member], f"a resolved stage's {member}")
        for member in ("consumes", "produces"):
            for named in _members(stage[member],
                                  f"a resolved stage's {member}"):
                boundaries.text(named, f"a {member} result name")
        for gate in _members(stage["depends_on"],
                             "a resolved stage's dependencies"):
            held = boundaries.document(gate, "a resolved stage's dependency",
                                       required=documents.DEPENDENCY_MEMBERS)
            boundaries.identity(held["job_id"], "a depended-on Job id")
            if "stage" in stage:
                documents.stage_key(held["kind"], "a dependency's stage key", recorded=True)
            elif held["kind"] not in documents.STAGE_KINDS:
                _refuse(f"a dependency names a stage kind out of "
                        f"{', '.join(documents.STAGE_KINDS)}; this is "
                        f"{name_value(held['kind'])}")
    rules = boundaries.document(taken["rules"], "a resolution's rules",
                                required=RULE_MEMBERS)
    for member in RULE_MEMBERS:
        boundaries.document(rules[member], f"a resolution's {member} rule")
    limits = boundaries.document(taken["execution_limits"],
                                 "a resolution's execution limits",
                                 required=LIMITS_MEMBERS)
    execution_limits.owned_generation(limits["compatibility_generation"])
    for member in ("units", "scope"):
        boundaries.text(limits[member], f"a resolution's limit {member}")
    boundaries.document(limits["requested"],
                        "a resolution's requested limits")
    for member, boundary in boundaries.document(
            limits["boundaries"], "a resolution's limit boundaries").items():
        boundaries.document(boundary, f"a resolution's {member} boundary",
                            required=("seconds", "origin", "setting",
                                      "default_seconds"))
    # THE SUBMISSION IS OWNED BY THE CONTRACT THAT REALLY TAKES IT, here
    # rather than at the end, so a malformed document member refuses as the
    # submission it claims to be instead of surviving until something tried
    # to read it.
    submission = documents.owned_submission(taken["submission"])
    # 084A2: EVERY STAGE CARRIES ITS FROZEN RECORD OR NONE DOES, in the resolved stages and in the submitted ones
    # alike. None is a resolution saved before records existed; some, or one copy without the other, is an
    # incomplete one, refused rather than read as partly legacy.
    resolved_records = stage_roles.carried(stages, "a resolution's stages") is not None
    submitted = [one for entry in submission["jobs"] for one in entry["stages"]]
    if (stage_roles.carried(submitted, "a resolution's submitted stages") is not None) != resolved_records:
        _refuse("a resolution's resolved and submitted stages both carry their frozen stage records, or (saved before "
                "084A2) neither does; this one carries them in one copy only. Re-resolve the request")
    return taken


def _members(value, what, *, empty=True):
    """One list, as a list, and never a string iterated as its characters."""
    if type(value) is not list:
        _refuse(f"{what} is a list; this is {name_value(value)}")
    if value == [] and not empty:
        _refuse(f"{what} is a non-empty list")
    if len(value) > documents.MAX_JOBS:
        _refuse(f"{what} carries {len(value)} entries and this build admits "
                f"{documents.MAX_JOBS}")
    return value


def submission_for_admission(resolution, *, generation=None):
    """THE CONSUMPTION CONTRACT: the submission this resolution authorizes.

    Review 2026-10-26T17-46-15Z R1. A resolution reports effective ceilings
    resolved under the compatibility generation that was current when it was
    composed, and `submission._job` stamps a Job's generation from that same
    constant at SUBMIT time. Nothing carried the first fact to the second, so
    a default change between the two acts left a saved resolution describing a
    Job that does not exist: it said 3600 and the store answered 7200, through
    a byte-identical submission, with nothing refusing.

    SO THIS IS WHERE A RESOLUTION IS SPENT. It answers the normalized
    submission, and it REFUSES rather than preserving, because preserving
    would mean handing an admitted generation to `submission.submit` -- and
    that is the manager admission W361912 owns, not something a resolver may
    reach into. A refusal names both generations and the act that clears it,
    which is re-resolving the request; nothing about the Job or the store is
    touched either way.

    `generation` is the generation the CONSUMER will admit under. It defaults
    to this build's current one, which is literally what `submission._job`
    writes -- so the default compares the resolution against the real
    consumption boundary rather than against a restatement of it. A consumer
    that reads the admitting generation from its own owner passes that
    instead, and is then held to its own fact.

    AND THE CHECK IS NOT ONLY ABOUT LIMITS. A resolution is consumable when
    this build, NOW, resolves its own preserved request to these exact bytes.
    That re-derivation is reconstructed from the resolution itself -- the
    pinned version, the task, the source, both scopes, the acceptance, the
    overrides, and the profiles its stages name -- so a changed registry, an
    edited member and a moved default are one refusal with one reason each,
    rather than three checks somebody has to remember to write.

    WHAT IT DOES NOT CLAIM, and this is a boundary rather than a gap. The
    re-derivation can only disagree about what is DERIVED: the stages, the
    rules, the effective limits and the submission. The members a resolution
    merely PRESERVES -- the acceptance criteria, the task statement and the
    selected work scope -- reach nothing derived, so a resolution carrying
    different ones is a resolution of a DIFFERENT REQUEST that this build
    produces perfectly well, and consuming it is correct. What binds one
    consumer to one exact set of bytes is `resolution_digest`, which is why
    that exists and why a handoff records it. This verb answers "would this
    build still produce this", not "has anybody edited this".

    Nor is the submission member removed. It is the resolved intent and it is
    what the digest binds, and a caller that reads it directly is INSPECTING a
    document. In the generation case those bytes are identical to a fresh
    resolution's, so submitting them directly still records a correct Job --
    the wrong act is then recording the stale resolution as the description of
    it, and this verb is what a consumer that intends to do both goes through.
    """
    # OWNED FIRST, AND EVERYTHING BELOW READS ONLY THE OWNED DOCUMENT. R4:
    # `_request_of` and `_configuration_of` dereference nested members, and
    # before this they did it to whatever the caller handed in.
    from . import verification_profiles
    if isinstance(resolution, dict) and resolution.get("schema") == verification_profiles.RESOLUTION_SCHEMA:
        return submission_for_admission(verification_profiles.legacy_resolution(resolution), generation=generation)
    taken = owned_resolution(resolution)
    pinned = taken["execution_limits"]["compatibility_generation"]
    admitting = (execution_limits.CURRENT_GENERATION if generation is None
                 else execution_limits.owned_generation(generation))
    if pinned != admitting:
        _refuse(f"this resolution reports the ceilings of compatibility "
                f"generation {pinned} and the Job would be admitted under "
                f"generation {admitting}; a resolution that describes a Job "
                f"the store would configure differently is refused rather "
                f"than consumed, and re-resolving the request answers for "
                f"generation {admitting}. Nothing has been submitted")
    again = resolve(_request_of(taken), configuration=_configuration_of(taken), installed=_pinned_file(taken))
    # THE SELECTION ORIGIN IS THE ONE LEGITIMATE DIFFERENCE. The re-derivation
    # names the pinned version explicitly, because consuming a resolution must
    # not depend on what a deployment's default happens to be now -- so its
    # origin is `request` where the original may have been
    # `configured-default`, and that one member is excluded rather than
    # ignored.
    expected = _phases_as_saved(_without_origin(again), taken)
    found = _without_origin(taken)
    differing = sorted(member for member
                       in RESOLUTION_MEMBERS + RESOLUTION_OPTIONAL
                       if expected.get(member) != found.get(member))
    if differing:
        _refuse(f"this build resolves this resolution's own request to a "
                f"different {', '.join(differing)}; a resolution is spendable "
                f"only while this build still produces it, and one that has "
                f"been edited or whose template has moved is refused rather "
                f"than consumed. Nothing has been submitted")
    # OWNED AGAIN BY THE CONTRACT THAT REALLY TAKES IT, so what this hands a
    # consumer is a document `submission.submit` has already agreed to rather
    # than a member read out of a dictionary.
    return documents.owned_submission(taken["submission"])


def _phases_as_saved(expected, saved):
    """The re-derivation, without the phase names (and, 084A2, the frozen `stage` records, resolved and submitted) a
    SAVED stage never had.

    SCH-2n: a resolution saved before phase names existed stays admissible.
    Its stages lack the display-only `phase` member this build now adds, and
    that absence is the one difference forgiven -- a saved stage that DOES
    carry a name must still match the re-derived one exactly, so an edited
    name is refused like any other edit.
    """
    stages = expected.get("stages")
    held = saved.get("stages")
    if type(stages) is not list or type(held) is not list or len(stages) != len(held):
        return expected
    answer = dict(expected, stages=[
        {key: value for key, value in one.items() if key not in ("phase", "stage") or key in old}
        for one, old in zip(stages, held)])
    # 084A2: A RESOLUTION SAVED BEFORE FROZEN RECORDS carries them in neither copy (`owned_resolution` holds the two
    # together), so its re-derivation is compared without them in the submitted stages too.
    if not any("stage" in old for old in held):
        answer["submission"] = dict(expected["submission"], jobs=[
            dict(entry, stages=[{key: value for key, value in one.items() if key != "stage"}
                                for one in entry["stages"]])
            for entry in expected["submission"]["jobs"]])
    return answer


def _pinned_file(resolution):
    """084B2c: the team template a saved resolution of one froze, as its checked file (`run_template` reads it): an
    installed template never changes (`installable`), and its Run's resolution pins every stage it is -- record,
    consumes, produces -- and each stage's effective resources, which resolving again reproduces. None for a built-in
    (or a resolution saved before frozen records), which this build's own table resolves. 084B2d (084B2c r1 C-a): each
    stage produces at its record's own frozen limits (`outputs`), so a replacement Run is served the original's; a
    record frozen before them pins sizes 0, which freeze none again (`stage_roles.file_stages`)."""
    version = resolution["template"]["version"]
    if version in TEMPLATES or any("stage" not in one for one in resolution["stages"]):
        return None
    entry = resolution["submission"]["jobs"][0]
    resources = (entry.get(documents.JOB_LIMIT_MEMBER) or {}).get("worker_resources") or {}
    stages = []
    for one in resolution["stages"]:
        stage = {("id" if fact == "key" else fact): value for fact, value in one["stage"].items() if fact != "outputs"}
        limits = dict(map(tuple, one["stage"].get("outputs") or ()))
        stage.update(consumes=list(one["consumes"]), produces=[[name, limits.get(name, 0)] for name in one["produces"]])
        if one["kind"] in resources:
            stage["resource_limits"] = dict(resources[one["kind"]])
        stages.append(stage)
    return {"version": version, "stages": stages}


def _without_origin(resolution):
    held = dict(resolution)
    held["template"] = {name: value
                        for name, value in resolution["template"].items()
                        if name != "origin"}
    return held


def _request_of(resolution):
    """The request this resolution preserved, spelled as a request again.

    TAKES AN `owned_resolution` DOCUMENT, never a caller's. Every subscript
    below is safe because that owner has already proved the shape; handing
    this a raw document is how R4's `KeyError('job_id')` happened.

    EVERY MEMBER COMES OUT OF THE RESOLUTION and none is defaulted: the
    template is named explicitly rather than left to a configured default, and
    the submission id is stated rather than re-derived, so a re-derivation
    reproduces the original selections instead of today's.
    """
    task = resolution["task"]
    held = {"schema": REQUEST_SCHEMA,
            "template": resolution["template"]["version"],
            "task": {"job_id": task["job_id"], "work_id": task["work_id"],
                     "statement": task["statement"],
                     "submission_id": task["submission_id"]},
            "source": dict(resolution["source"]),
            "scope": {"work": list(resolution["scope"]["work"]),
                      "tests": list(resolution["scope"]["tests"])},
            "acceptance": list(resolution["acceptance"])}
    # PRESENT ONLY WHEN THE RESOLUTION RECORDS ONE, because an absent override
    # and an empty one resolve to the same effective limits and must not
    # resolve to different documents.
    if resolution["overrides"]:
        held["overrides"] = {name: dict(value) for name, value
                             in resolution["overrides"].items()}
    if "control" in resolution:
        held["control"] = {"profile": resolution["control"]["profile"]}
    return held


def _configuration_of(resolution):
    """The deployment half, read back off the stages that recorded it.

    TAKES AN `owned_resolution` DOCUMENT, for the same reason as above:
    `stage["profile_name"]` on an unproved stage was R4's
    `KeyError('profile_name')`.

    A resolution names the profile each of its stages requested, which is
    exactly what a configuration supplies -- so re-deriving needs nothing a
    caller has to still have lying around, and a resolution is checkable by
    anybody holding it.
    """
    # 084B2c (review r3 1): keyed by each stage's own key (its `kind`), as `_stages` reads it first.
    return {"schema": CONFIGURATION_SCHEMA, "keyed": PER_STAGE,
            "profiles": {stage["kind"]:
                         {**{key: stage[key] for key in ("eligible_profiles", "provider_diversity", "resource_bounds") if key in stage}, "profile_name": stage["profile_name"],
                          "profile_digest": stage["profile_digest"]}
                         for stage in resolution["stages"]}}


def resolution_digest(resolution):
    """The durable identity of one resolved intent.

    The canonical digest of the whole answer -- selection, origin, preserved
    request, resolved stages, rules, effective limits and submission -- so a
    later admission can bind the exact resolution it consumed. It is NOT the
    submission's identity: `documents.submission_signature` is that, and the
    two are different facts, because two resolutions that differ only in a
    preserved acceptance criterion carry one submission.
    """
    return digest(own(resolution, what="a job template resolution"))
