"""THE ASSIGNMENT CONTEXT'S `stage` MEMBER: one contract for the host that composes it and the image that reads it.

084B3 (proposal 2.3; DESIGN SCH-1c). What differs per assignment -- the stage it runs, the outputs it writes, the
selection it runs and whether its checkpoint delivers -- travels in the attempt's assignment context beside the
Job's shared task. The host composes the member (`job_manager.native_handoffs.assignment_stage`); the worker image
reads it (`claude_agent`). Both read this module, which the image receives with the rest of `provider_policy`, so
the member set, the kinds, the checkpoint dispositions and the stage-key grammar are written once. Standard library
only, like the rest of the package. (`baton_worker`, which ships in images without this package, holds a launch's
phase keys only to bounded text and leaves their grammar to the manager that composed them.)

The kinds and dispositions are Baton's; a stage's `role` is the team's own word and decides nothing. A stage key is a
template stage id: a slug of lowercase letters, digits and single hyphens (DESIGN SCH-1c; `templates` validates the
file), so a launch names any stage a team template declares, never a fixed phase vocabulary.
"""
import re

from . import PolicyRefusal, _text

STAGE_MEMBERS = ("key", "name", "role", "kind", "instructions", "produces", "tier", "provider", "model", "level",
                 "reported_identity", "checkpoint")
PRODUCE, REVIEW = "produce", "review"
KINDS = (PRODUCE, REVIEW)
INTERMEDIATE, DELIVERING = "intermediate", "delivering"
CHECKPOINTS = (INTERMEDIATE, DELIVERING)
# An intermediate checkpoint's verification record: not run, and why.
INTERMEDIATE_REASON = "intermediate checkpoint"
MAX_INSTRUCTIONS = 4096
# THE MANUAL REPORT OPERATION'S OWN CONTRACT (`job_manager.research.TASK`): an internal operation is keyed by its own
# identity, never by a stage's role word, and it carries no `stage` member (09Y: its selection is `operation`).
REPORT_TASK_SCHEMA = "baton.v12.research-task/1"
# A STAGE'S OUTPUT CAPS ARE THE SERVED MANIFEST'S OWN, whatever cap the Job was created with (07V): any positive JSON
# integer, held here only to its type.
MAX_OUTPUT_BYTES = 2 ** 53 - 1
# THE ONE SLUG GRAMMAR (R144, review r1 K): a template's stage ids and names (`job_manager.templates`, which reads
# these) and a launch's stage key. Here, because the image receives this package and not `job_manager`.
# 084E1 (DESIGN SCH-2n amendment): THE NEXT ASSIGNMENT AN OWNER APPROVAL BINDS, its members as the host's approval
# document carries them (`job_manager.design_approval`) and the worker's prompt reads them (`claude_agent`): the stage
# key, its role, tier, the worker its slot binds, that worker's provider and `model@level`, the work and test scope
# and the verification argv.
APPROVAL_ASSIGNMENT = ("stage", "role", "tier", "worker", "provider", "model", "scope", "verification")
SLUG_LIMIT = 48
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def is_slug(value, minimum=1):
    """Whether VALUE is a slug of MINIMUM to `SLUG_LIMIT` lowercase letters, digits and single hyphens."""
    return type(value) is str and minimum <= len(value) <= SLUG_LIMIT and SLUG.match(value) is not None


def is_stage_key(value):
    """Whether VALUE is a stage key by its grammar (a template stage id, or an operation's own key)."""
    return is_slug(value)


# 09Y (owner ruling 2026-12-24): THE MANUAL REPORT OPERATION'S SELECTION. The operation carries no `stage` member, but
# it runs the tier map's entry for its worker's provider at the Job's tier, delivered as the assignment context's
# `operation` member: these members, each by the stage member's own rule (`_selection_members`).
OPERATION_MEMBERS = ("tier", "provider", "model", "level", "reported_identity")


def _selection_members(member):
    """The selection members of a `stage` or `operation` member: each provider text by the provider selection's own
    text rule (so any value a selection admits is admitted here), the tier a non-negative integer."""
    for name in ("provider", "model", "level", "reported_identity"):
        if member[name] is not None:
            _text(member[name], "the assignment's " + name)
    if member["tier"] is not None and (type(member["tier"]) is not int or member["tier"] < 0):
        raise PolicyRefusal("the assignment's tier is a non-negative integer")


def check_operation(operation):
    """The one validator of an `operation` member: exactly `OPERATION_MEMBERS`. Answers it or raises
    `PolicyRefusal`."""
    if type(operation) is not dict or set(operation) != set(OPERATION_MEMBERS):
        raise PolicyRefusal("the assignment's operation is exactly " + ", ".join(OPERATION_MEMBERS))
    _selection_members(operation)
    return operation


def check_stage(stage):
    """The one validator of a `stage` member: exactly `STAGE_MEMBERS`, each member's own rule. Answers the member or
    raises `PolicyRefusal` naming the member at fault."""
    if type(stage) is not dict or set(stage) != set(STAGE_MEMBERS):
        raise PolicyRefusal("the assignment's stage is exactly " + ", ".join(STAGE_MEMBERS))
    if not is_stage_key(stage["key"]):
        raise PolicyRefusal("the assignment's stage key is a slug of lowercase letters, digits and single hyphens")
    for member in ("name", "role"):
        _text(stage[member], "the assignment's stage " + member)
    if stage["kind"] not in KINDS:
        raise PolicyRefusal("the assignment's stage kind is " + " or ".join(KINDS))
    if stage["checkpoint"] not in (CHECKPOINTS if stage["kind"] == PRODUCE else (None,)):
        raise PolicyRefusal("the assignment's checkpoint is intermediate or delivering for a producer, none for a "
                            "review")
    if stage["instructions"] is not None and (type(stage["instructions"]) is not str or not stage["instructions"]
                                              or len(stage["instructions"].encode("utf-8")) > MAX_INSTRUCTIONS):
        raise PolicyRefusal(f"the stage's instructions are non-empty text of at most {MAX_INSTRUCTIONS} bytes")
    _selection_members(stage)
    produces = stage["produces"]
    if type(produces) is not list or not produces or any(
            type(one) is not dict or set(one) != {"output", "max_bytes"} or type(one["output"]) is not str
            or type(one["max_bytes"]) is not int or not 1 <= one["max_bytes"] <= MAX_OUTPUT_BYTES
            for one in produces):
        raise PolicyRefusal("the stage's outputs are a non-empty list of {output, max_bytes}")
    return stage
