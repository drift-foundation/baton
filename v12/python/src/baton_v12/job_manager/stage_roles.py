"""THE FROZEN STAGE LOOKUP (084A2, proposal 2.5): the one module that answers what a stage IS.

Every site that branched on a stage's kind word asks one of a few questions -- is this stage a producer, is it a
review, which lane runs it, which producer does this review judge, which stage delivers, which review delivers, is
there an owner approval after it, what runs next. This module answers each of them from the Job's frozen stage
records and nothing else, so a template whose roles are not `implementation` and `review` needs no edit at any site.

ONE FROZEN STAGE RECORD. `STAGE_FACTS` are always present: the stage `key` (the file's `id`, which the store's `kind`
column holds until 084S), its display `name`, its `role` (the team's word; it chooses no worker), its `kind`
(`produce` or `review`) and `depends_on` (stage keys). `OPTIONAL_FACTS` are present only when the template states
them: `tier`, `provider` (084B2a, owner rulings 2026-12-20/21), `approval` and `instructions`. A record names no
worker template: a worker is a provider account and serves any stage. The worker lane comes from the kind (`lane`).

WHERE THE RECORDS COME FROM. A Job reads the records its own retained resolution froze (`creation.resolution_of`,
through its retry lineage, `origin_job`): each resolved stage carries its record as its `stage` member, and each
submitted stage the same record. A resolution saved before 084A2 carries none and is read through the template it
pinned, which is the only source it ever had. A built-in's records are read from its packaged file
(`templates.BUILTINS`) in the order its Runs execute (`templates.TEMPLATES`), with the names its Runs show
(`templates.PHASE_NAMES`). A Job created from no template (a raw submission, a recovery) reads each submitted key
through `KEYED`, design-code/2's records -- the one built-in carrying every ordinary key -- which every other built-in
agrees with on role and kind (asserted below), with the dependencies it was submitted with. Schema 19 is unchanged.
"""

from types import MappingProxyType

from . import templates

STAGE_FACTS = ("key", "name", "role", "kind", "depends_on")
OPTIONAL_FACTS = ("tier", "provider", "approval", "instructions", "outputs")
PRODUCE, REVIEW = templates.KINDS
# THE PAIR'S MEMBER NAMES, as `episodes._stored_pair` and its journalled receipts have always spelled them: the
# producer slot and the review slot, whatever roles the two stages have.
PAIR_SLOTS = ("implementation", "review")
# THE TWO INTERNAL WORKER LANES, one per kind (the scheduler's and the store's lane names, DESIGN SCH-1c).
KIND_LANES = MappingProxyType(dict(zip(templates.KINDS, PAIR_SLOTS)))


def _record(held, *, name=None, approval=None):
    record = {"key": held["id"], "name": held["name"] if name is None else name, "role": held["role"],
              "kind": held["kind"], "depends_on": tuple(held["depends_on"])}
    for fact in OPTIONAL_FACTS:
        if fact in held:
            record[fact] = held[fact]
    if approval is not None:
        record["approval"] = approval
    return MappingProxyType(record)


def _runtime(version):
    """The records one built-in's Runs execute, in their order.

    design-code/1 is bridged until 084E (`templates._RUNTIME_BRIDGE`): its Runs execute implementation-review/3's two
    stages under the bridge's names, the design continuing inside the implementation assignment. Its file's owner
    approval follows the design review, so it rides on the runtime stage with that review's role and kind -- the
    review whose first accepted verdict today's `design_approval` asks the owner to approve."""
    held = templates.BUILTINS[templates.short_name(version)]
    by_key = {one["id"]: one for one in held["stages"]}
    order = [one["role"] for one in templates.TEMPLATES[version]["roles"]]
    if order == [one["id"] for one in held["stages"]]:
        return tuple(_record(by_key[key], name=templates.PHASE_NAMES[version][key]) for key in order)
    approving = [one for one in held["stages"] if "approval" in one]
    records = []
    for key in order:
        stage = dict(by_key[key], depends_on=order[:order.index(key)][-1:])
        moved = [one["approval"] for one in approving if (one["role"], one["kind"]) == (stage["role"], stage["kind"])]
        records.append(_record(stage, name=templates.PHASE_NAMES[version][key], approval=(moved or [None])[0]))
    return tuple(records)


TEMPLATE_STAGES = MappingProxyType({version: _runtime(version) for version in templates.TEMPLATES})
KEYED = MappingProxyType({one["key"]: one for one in TEMPLATE_STAGES[templates.DESIGN_CODE_2]})
# EVERY BUILT-IN AGREES WITH `KEYED` on each key's role and kind, so a Job read through `KEYED` is read as any
# built-in would read it.
for _stages in TEMPLATE_STAGES.values():
    for _one in _stages:
        assert (_one["role"], _one["kind"]) == (KEYED[_one["key"]]["role"], KEYED[_one["key"]]["kind"]), _one
del _stages, _one


def template_stages(version):
    """One registered template's frozen stage records, in execution order (refused for a version this build lacks).

    A registered declaration with no packaged file (a custom table-form declaration, SCH-1b) is read as a raw
    submission is: each role's stage key through `KEYED`, under the declaration's own names and dependencies."""
    definition = templates.template_of(version)
    if version in TEMPLATE_STAGES:
        return TEMPLATE_STAGES[version]
    kinds = {role["role"]: role["kind"] for role in definition["roles"]}
    return tuple(MappingProxyType(dict(key_stage(role["kind"]), name=templates._phase_of(version, role),
                                       depends_on=tuple(kinds[one] for one in role["depends_on"])))
                 for role in definition["roles"])


def file_stages(held):
    """084B2b: a checked template file's (`templates.check_file`'s answer) frozen stage records, in its file order -- what
    an up-front check (`template check --instance`, `template add`) reads of a template no Job has resolved yet.
    084B2d: each record freezes the stage's own OUTPUTS, its `produces` `[[output, max_bytes], ...]` -- the limits its
    Run is served under (`declared_outputs`) -- except a pinned file from a record frozen before them (sizes 0)."""
    return tuple(_record(dict(one, outputs=tuple(tuple(pair) for pair in one["produces"])))
                 if one.get("produces") and all(size >= 1 for _, size in one["produces"]) else _record(one)
                 for one in held["stages"])


def declared_outputs(stages, version=None):
    """084B2d: THE RUN'S OUTPUT DECLARATION -- what every worker of the Run is served (`job_task.with_outputs`),
    whatever outputs the worker's own manifest declares. Read from its frozen stage RECORDS: every output a stage's
    record freezes (`outputs`, a team template's), at the largest max_bytes a stage freezes for it
    (`templates.run_outputs`), as a result contract's output descriptors (`role_contract.declared_outputs`); records
    freezing none are a built-in Run's, whose frozen declaration is its pinned VERSION's packaged file
    (`templates.BUILTINS`), read by the same rule -- 084B2e (084B2d r2 1): EVERY built-in, `/1` and `/2` included, so
    every worker of any built-in Run declares one input identity and none declares a handoff its Run never delivers.
    For a bound version it is its contract's outputs (`role_contract.contract_for`, asserted in `templates`). None for
    a Run of no template (a raw submission): it is served each worker's installed declaration."""
    from . import role_contract
    held = [one["outputs"] for one in stages if "outputs" in one]
    if held:
        return role_contract.declared_outputs(templates.run_outputs({"stages": [{"produces": one} for one in held]}))
    if version in templates.TEMPLATES:
        return role_contract.declared_outputs(templates.run_outputs(templates.BUILTINS[templates.short_name(version)]))
    return None


def holds(store, job_id):
    """084B2d: whether STORE holds a Job JOB_ID (a `jobs` row) -- asked before reading frozen records a Job not yet
    submitted, or not this store's, does not have."""
    from ..records import read_rows
    return read_rows(store._connection, 'jobs', columns=('job_id',), equal=(('job_id', job_id),)).fetchone() is not None


def job_outputs(store, job_id):
    """084B2d: JOB_ID's Run output declaration (`declared_outputs` of its frozen records and pinned template, read as
    `job_stages` reads them), or None."""
    from . import creation, publication_recovery
    origin = origin_job(store, job_id)
    if origin is None:
        # 084B2e (r2 3): A PUBLICATION RECOVERY RUNS UNDER ITS ORIGINAL RUN'S OUTPUTS, the declaration its served task
        # is the original's under -- never its own review-sealed records', which would exclude every worker serving it.
        prior = publication_recovery.prior_job_of(store, job_id)
        if prior is not None:
            return job_outputs(store, prior)
        # A Job this store does not hold (a task composed ahead of its submission) freezes nothing yet.
        return declared_outputs(job_stages(store, job_id)) if holds(store, job_id) else None
    resolution = creation.resolution_of(store, origin)
    return declared_outputs(resolution_stages(resolution), resolution["template"]["version"])


def stage_outputs(record, outputs):
    """084B2d (084B2c r1 C-a): the outputs the stage of RECORD writes, `[{output, max_bytes}]` in Baton's order: its
    record's own frozen limits (`outputs`) -- THE STAGE'S LIMIT GOVERNS, never a larger one the Run's other stages or
    the worker declare -- else, for a record freezing none, the served manifest's OUTPUTS (descriptors) its kind
    writes (`role_contract.KIND_OUTPUTS`)."""
    from . import role_contract
    if "outputs" in record:
        return [{"output": name, "max_bytes": size} for name, size in record["outputs"]]
    written = role_contract.KIND_OUTPUTS[record["kind"]]
    return [{"output": one["name"], "max_bytes": one["constraints"]["max_bytes"]} for one in outputs
            if one["name"] in written]


def assigned_outputs(outputs, member):
    """084B2d (r1 2): the output descriptors OUTPUTS (a served manifest's, the Run's declaration at each output's
    largest limit) as ONE ASSIGNMENT is held to them: each output its stage MEMBER (`native_handoffs.delivered_stage`,
    the journalled assignment) produces at that stage's own `max_bytes` -- so a stage writing `findings` at 4 KiB is
    sealed at 4 KiB though a later stage writes it at 1 MiB. OUTPUTS unchanged for an attempt delivered no member."""
    if member is None:
        return [dict(one) for one in outputs]
    limits = {one["output"]: one["max_bytes"] for one in member["produces"]}
    return [dict(one, constraints=dict(one["constraints"], max_bytes=min(limits[one["name"]], one["constraints"]["max_bytes"])))
            if one["name"] in limits else dict(one) for one in outputs]


def stage_of(stages, key):
    """The record with KEY among STAGES, or `None`."""
    return next((one for one in stages if one["key"] == key), None)


def key_stage(key):
    """A stage key read without its Job: an ordinary key's built-in record, or an operation (publication,
    integration, research) that is no template stage -- its own lane, neither producer nor review."""
    return KEYED.get(key) or MappingProxyType({"key": key, "name": key, "role": key, "kind": None, "depends_on": ()})


def owned_record(value, what="a stage's frozen record"):
    """THE ONE OWNER of a frozen record carried in a document (a resolved or a submitted stage's `stage` member):
    exactly the facts, each text, `depends_on` a list of keys, `tier` a non-negative integer, `approval` one of the
    file's approvals. Answers the plain document."""
    from ..worker_manager import boundaries
    record = boundaries.document(value, what, required=STAGE_FACTS, optional=OPTIONAL_FACTS)
    for fact in ("key", "name", "role", "kind") + tuple(one for one in ("approval", "instructions") if one in record):
        boundaries.text(record[fact], f"{what}'s {fact}")
    # THE FILE'S OWN TIER AND PROVIDER CHECKS, so a frozen record never carries one a template file could not.
    if "tier" in record:
        templates.stage_tier(record["tier"], what)
    if "provider" in record:
        templates.stage_provider(record["provider"], what)
    if "outputs" in record:
        # THE FILE'S OWN `produces` CHECK, so a frozen record never carries outputs a template file could not.
        pairs = record["outputs"]
        if type(pairs) is not list or any(type(one) is not list or len(one) != 2 for one in pairs):
            templates._refuse(f"{what}'s outputs are a list of [output, max_bytes] pairs")
        record = dict(record, outputs=templates._declarations(
            [{"output": name, "max_bytes": size} for name, size in pairs], what))
    if record["kind"] not in templates.KINDS:
        templates._refuse(f"{what}'s kind is one of {', '.join(templates.KINDS)}; this is {record['kind']!r}")
    if "approval" in record and record["approval"] not in templates.APPROVALS:
        templates._refuse(f"{what}'s approval is one of {', '.join(templates.APPROVALS)}; this is "
                          f"{record['approval']!r}")
    if type(record["depends_on"]) is not list or len(record["depends_on"]) > templates.MAX_FILE_STAGES:
        templates._refuse(f"{what}'s depends_on is a list of at most {templates.MAX_FILE_STAGES} stage keys")
    for one in record["depends_on"]:
        boundaries.text(one, f"{what}'s dependency key")
    return {fact: (list(record[fact]) if fact == "depends_on" else [list(one) for one in record[fact]]
                   if fact == "outputs" else record[fact])
            for fact in STAGE_FACTS + OPTIONAL_FACTS if fact in record}


def _frozen_record(document):
    held = dict(document, depends_on=tuple(document["depends_on"]))
    if "outputs" in held:
        held["outputs"] = tuple(tuple(one) for one in held["outputs"])
    return MappingProxyType(held)


def carried(stages, what):
    """THE ONE ALL-OR-NONE RULE for stage documents (resolved or submitted) and their `stage` records: the frozen
    records in order when every stage carries one, `None` when none does (a document from before 084A2), refused when
    only some do."""
    held = [one.get("stage") if type(one) is dict else None for one in stages]
    if all(one is None for one in held):
        return None
    if any(one is None for one in held):
        templates._refuse(f"{what} carry a frozen stage record each, or (from before 084A2) none; these carry some. "
                          f"Re-resolve the request")
    return tuple(_frozen_record(one) for one in held)


def resolution_stages(resolution):
    """The records an owned resolution froze, in its stages' order; for one saved before 084A2 (no records), the
    records of the template it pinned."""
    held = carried(resolution["stages"], "a resolution's stages")
    return template_stages(resolution["template"]["version"]) if held is None else held


def origin_job(store, job_id):
    """The Job whose creation row holds JOB_ID's retained resolution: itself, or the root of its retry lineage
    (`fresh_attempts.prior_job_id`). `None` when none does, or when the lineage is circular."""
    from ..records import read_rows
    seen, held = set(), job_id
    while held not in seen:
        seen.add(held)
        if read_rows(store._connection, 'template_jobs', columns=('job_id',), equal=(('job_id', held),)).fetchone():
            return held
        prior = read_rows(store._connection, 'fresh_attempts', columns=('prior_job_id',),
                          equal=(('job_id', held),)).fetchone()
        if prior is None:
            return None
        held = prior[0]
    return None


def job_stages(store, job_id):
    """THE JOB'S frozen stage records: its retained resolution's (`resolution_stages`, via `origin_job`); else the
    records its submitted stages carry (a template resolution's submission admitted directly); else each submitted key
    read through `KEYED` with the same-Job dependencies it was submitted with."""
    from . import creation, submission
    origin = origin_job(store, job_id)
    if origin is not None:
        return resolution_stages(creation.resolution_of(store, origin))
    submitted = submission.submitted_stages(store, job_id)
    held = carried(submitted, f"Job {job_id}'s submitted stages")
    if held is not None:
        return held
    # 084B2e (084B2e r1 3): A PUBLICATION RECOVERY'S REVIEW IS ITS ORIGINAL'S DELIVERY REVIEW, and is held to that
    # review's frozen output limits (`publication_recovery.original_review`) -- never the larger limit another of the
    # original's reviews declares, which is all its served manifest says.
    from . import publication_recovery
    original = publication_recovery.original_review(store, job_id)
    limits = {} if original is None or "outputs" not in original else {"outputs": original["outputs"]}
    return tuple(MappingProxyType(dict(key_stage(one["kind"]), depends_on=tuple(
        gate["kind"] for gate in one["depends_on"] if gate["job_id"] == job_id),
        **(limits if key_stage(one["kind"])["kind"] == REVIEW else {})))
        for one in submitted)


def lane(stage):
    """The worker lane that runs STAGE, from its kind and never its role (DESIGN SCH-1c): a producer's
    `implementation`, a review's `review`; an operation (publication, integration, research), which is no template
    stage, is its own lane."""
    return KIND_LANES.get(stage["kind"], stage["role"])


def is_operation(key, operation, record=None):
    """Whether the stage keyed KEY is the internal OPERATION of that name (research, publication, integration) --
    that key with no template stage behind it. A template stage with the same key (Drift's producer `research`, a
    team's producer `publication`) is an ordinary template stage. RECORD is the stage's frozen record, None when it
    carries none."""
    return key == operation and (record is None or record["kind"] is None)


def is_research_operation(key, record=None):
    """084T (proposal 2.6, "internal operations are not roles"): whether the stage keyed KEY is the MANUAL research
    OPERATION (`is_operation`)."""
    return is_operation(key, "research", record)


def stage_of_document(document):
    """084S: what one submitted stage document IS: its frozen record when it carries one (`stage`), else its key's
    built-in record or operation (`key_stage`)."""
    return document.get("stage") or key_stage(document["kind"])


def is_producer(stage):
    return stage["kind"] == PRODUCE


def is_review(stage):
    return stage["kind"] == REVIEW


def approval_after(stage):
    """`"owner"` when the Run waits for the owner after STAGE succeeds, else `None`."""
    return stage.get("approval")


def pair(stages, review):
    """The producer REVIEW judges -- the one producer it depends on -- or `None`."""
    found = [one for one in stages if one["key"] in review["depends_on"] and is_producer(one)]
    return found[0] if len(found) == 1 else None


def delivering(stages):
    """The producer whose candidate is delivered: the last one."""
    return ([one for one in stages if is_producer(one)] or [None])[-1]


def delivery_review(stages):
    """The review of the delivering producer (a template's last stage; operations after it are no template stage)."""
    producer = delivering(stages)
    return next((one for one in reversed(stages) if is_review(one) and producer is not None
                 and pair(stages, one) == producer), None)


def approval_review(stages):
    """The review an owner approval follows when it is not the delivery review (design-code/2's design review),
    else `None`: the pair a Job corrects until that approval opens its continuation."""
    final = delivery_review(stages)
    return next((one for one in stages if is_review(one) and approval_after(one) and one is not final), None)


def next_stage(stages, stage):
    """The stage that runs after STAGE in the serial order, or `None` after the last."""
    at = [one["key"] for one in stages].index(stage["key"])
    return stages[at + 1] if at + 1 < len(stages) else None


def resolved(stage):
    """One record as the plain document a resolved or submitted stage carries in its `stage` member."""
    held = dict(stage, depends_on=list(stage["depends_on"]))
    if "outputs" in held:
        held["outputs"] = [list(one) for one in held["outputs"]]
    return owned_record(held)


def assignment_role(kind):
    """The role binding of a stage known only by its key (callers that hold no Job): its built-in role, today's
    answer (`design` for design-code/2's design, `review` for its design review). Not the lane (`lane`)."""
    return key_stage(kind)["role"]
