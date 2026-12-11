"""Owner-attested delivery elsewhere, carried by the durable close rationale.

Like reviewed closure acceptance, this uses the existing rationale and operation
signature, so retained stores need no migration. It is a citation, not a review
or integration receipt, and does not establish a Job's canonical DONE.
"""
import json
import re

from .errors import Refusal
from .identity import check_opaque_id, check_text, check_work_id

OUTCOME = 'satisfied-elsewhere'
SCHEMA = 'baton.v12.satisfied-elsewhere/1'
MARKER = 'owner-satisfied-elsewhere: '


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
            raise Refusal('satisfied-elsewhere must cite another Work')
    elif kind == 'job':
        check_opaque_id(reference, 'a delivering Job identity')
    else:
        raise Refusal('delivering evidence kind must be main-commit, work or job')
    evidence = dict(schema=SCHEMA, kind=kind, reference=reference)
    return rationale + '\n\n' + MARKER + json.dumps(evidence, sort_keys=True, separators=(',', ':'))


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
