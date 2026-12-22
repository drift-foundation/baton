"""Owner-attested delivery elsewhere, carried by the durable close rationale.

Like reviewed closure acceptance, this uses the existing rationale and operation
signature, so retained stores need no migration. It is a citation, not a review
or integration receipt, and does not establish a Job's canonical DONE.
"""
import json
import re

from .errors import Refusal
from .identity import check_opaque_id, check_participant, check_text, check_work_id

OUTCOME = 'satisfied-elsewhere'
SCHEMA = 'baton.v12.satisfied-elsewhere/1'
MARKER = 'owner-satisfied-elsewhere: '
# 08X (owner ruling 2026-12-21, option a): a Job that never had a Run has no commit, Job or Run to cite, so the
# owner's own statement is the evidence: its reference is the stating owner participant, its prose the message.
OWNER_STATEMENT = 'owner-statement'
KINDS = ('main-commit', 'work', 'job', OWNER_STATEMENT)


def compose(rationale, kind, reference, work_id):
    check_text(rationale, 'a rationale')
    if not rationale.strip() or MARKER in rationale:
        raise Refusal('satisfied-elsewhere requires nonblank rationale without its reserved evidence marker')
    check_text(reference, 'a delivering reference')
    if kind == 'main-commit':
        if re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', reference) is None:
            raise Refusal('main-commit evidence requires a full lowercase Git commit hash')
    elif kind == 'work':
        check_work_id(reference)
        if reference == work_id:
            raise Refusal('satisfied-elsewhere must cite another Job')
    elif kind == 'job':
        check_opaque_id(reference, 'a delivering Job identity')
    elif kind == OWNER_STATEMENT:
        check_participant(reference, what='the stating owner participant')
    else:
        raise Refusal('delivering evidence kind must be ' + ', '.join(KINDS[:-1]) + ' or ' + KINDS[-1])
    evidence = dict(schema=SCHEMA, kind=kind, reference=reference)
    return rationale + '\n\n' + MARKER + json.dumps(evidence, sort_keys=True, separators=(',', ':'))


def attributed(kind, reference, actor):
    """08X: THE ONE attribution rule -- an owner statement is the CLOSING participant's own word, never attributed to
    anybody else. Checked by `Core.close` and, before any Run is ended, by `job close`'s operand checks."""
    if kind == OWNER_STATEMENT and reference != actor:
        raise Refusal("an owner statement is the closing participant's own; this one names " + repr(reference)
                      + " and " + repr(actor) + " closes")


def parse(stored, work_id):
    """Validate the canonical envelope; never infer delivery from ordinary prose."""
    check_text(stored, 'a satisfied-elsewhere rationale')
    prose, separator, encoded = stored.partition('\n\n' + MARKER)
    try:
        evidence = json.loads(encoded)
    except ValueError:
        evidence = None
    if not separator or type(evidence) is not dict or set(evidence) != {'schema', 'kind', 'reference'} or evidence['schema'] != SCHEMA:
        raise Refusal('satisfied-elsewhere requires typed delivering evidence and rationale')
    if compose(prose, evidence['kind'], evidence['reference'], work_id) != stored:
        raise Refusal('satisfied-elsewhere evidence must use its canonical representation')
    return prose, evidence
