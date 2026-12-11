"""Bounded producer response evidence delivered through the review input mount."""
import json
import os
from contextlib import ExitStack
from urllib.parse import unquote, urlsplit

from .. import worker_response
from ..contracts import ContractRefusal, digest_of_bytes
from . import manifests, output, review_cycles, failure_cause

DOCUMENT = 'implementation-response.json'


def refuse(reason):
    raise ContractRefusal('refused', 'precondition', 'review response evidence: ' + reason)


def _read(artifact, limit):
    """Read sealed local custody, not the producer's mutable response room."""
    if type(artifact['bytes']) is not int or not 0 <= artifact['bytes'] <= limit:
        refuse('retained attachment exceeds its byte limit')
    locator = urlsplit(artifact['locator'])
    path = unquote(locator.path)
    if locator.scheme != 'file' or locator.netloc or locator.query or locator.fragment or not path.startswith('/'):
        refuse('retained evidence requires local absolute custody')
    parts = path.split('/')[1:]
    if any(part in ('', '.', '..') for part in parts):
        refuse('noncanonical custody path')
    try:
        with ExitStack() as stack:
            parent = stack.enter_context(worker_response.opened('/', os.O_RDONLY | os.O_DIRECTORY))
            for part in parts[:-1]:
                parent = stack.enter_context(worker_response.opened(part, os.O_RDONLY | os.O_DIRECTORY, parent))
            raw = worker_response._bytes(parent, parts[-1], limit)
    except (OSError, worker_response.Refusal) as error:
        refuse('retained evidence unreadable: ' + str(error))
    if len(raw) != artifact['bytes'] or digest_of_bytes(raw) != artifact['content_digest']:
        refuse('retained evidence differs from its recorded digest or size')
    return raw


def files_for(control, checkpoint_id, *, adoption=None):
    """Resolve only the writer of the exact checkpoint attached to this review.

    Historical results without a response claim retain their old delivery. A
    claimed proposal must be complete; missing or changed custody holds launch.
    An admitted owner adoption authorizes evidence from its exact failed producer,
    without changing that producer's disposition or granting a review verdict.
    No search of response rooms or other attempts supplies fallback evidence.
    """
    checkpoint = review_cycles.checkpoint_of(control, checkpoint_id)
    writer = review_cycles.writer_of(control, checkpoint['writer_id'])
    producer = writer['runtime_attempt_id']
    if adoption is not None:
        custody = adoption['custody']
        if (adoption['checkpoint_id'] != checkpoint_id
                or custody['producer']['writer_id'] != checkpoint['writer_id']
                or custody['producer']['runtime_attempt_id'] != producer
                or custody['line_id'] != checkpoint['line_id']
                or any(custody['evidence'][key] != checkpoint['evidence'][key] for key in ('base', 'head', 'tree'))
                or any(adoption['verification']['document'][key] != value for key, value in
                       dict(attempt_id=producer, base=checkpoint['evidence']['base'], head=checkpoint['evidence']['head']).items())):
            refuse('owner adoption does not bind this checkpoint and producer')

    cause_line = failure_cause.retained_cause_of(control, producer)

    def absent(reason):
        if adoption is None and not cause_line:
            return {}
        document = dict(schema='baton.review-response-evidence/1', checkpoint_id=checkpoint_id,
                        producer_attempt=producer, files={}, reason=reason, failure_cause=cause_line)
        return {DOCUMENT: (json.dumps(document, sort_keys=True) + '\n').encode()}

    frozen = output.frozen_output_of(control, producer)
    if frozen is None:
        # REC-9 can freeze a never-released producer after publication failed.
        # checkpoint_of authenticates and binds this recovery fence. There is
        # no original sealed response to deliver; do not read the mutable room
        # or substitute the publication worker's response for the producer's.
        fence = checkpoint.get('fence') or {}
        if (checkpoint.get('state') == 'frozen'
                and fence.get('intent', {}).get('kind') == review_cycles.RECOVERY_FENCE_KIND):
            return {}
        refuse('checkpoint producer has no frozen result')
    result = manifests.load_manifest(control, frozen['manifest_digest'], 'resultManifest')
    if result is None or result['result_id'] != frozen['result_id']:
        refuse('checkpoint producer has no matching retained manifest')
    claims = [one['result_metadata'][worker_response.SCHEMA] for one in result['outputs']
              if worker_response.SCHEMA in one.get('result_metadata', {})]
    if not claims:
        return absent('The adopted producer has no retained worker response claim.')
    # REC-8 explicitly checkpoints a released failed producer for review.
    # That owner-validated checkpoint permits delivery of its sealed evidence,
    # without promoting the failed execution to success. An ordinary failed
    # attempt without that frozen, fenced checkpoint still refuses.
    recovered = (checkpoint.get('state') == 'frozen' and checkpoint.get('fence') is not None
                 and writer.get('state') == 'revoked'
                 and writer.get('revocation_reason') in ('released', 'recovered'))
    if len(claims) != 1 or (frozen['disposition'] != 'completed' and not recovered and adoption is None):
        refuse('expected one completed producer response')
    claim = claims[0]
    evidence = {one['artifact']['artifact_id']: one['artifact'] for one in result['evidence']}
    if type(claim) is not dict or len(json.dumps(claim, ensure_ascii=False, separators=(',', ':')).encode()) > worker_response.MAX_MANIFEST_BYTES:
        refuse('response manifest exceeds its bound')
    # Sealing assigns these identities in sorted manifest-name order. Bind both
    # identity and digest; an unrelated evidence artifact is never substituted.
    artifacts = {}
    for index, (name, expected) in enumerate(sorted(claim.items())):
        artifact = evidence.get(f'{producer}:response-{index}')
        if artifact is None or artifact['content_digest'] != expected:
            refuse('missing or mismatched sealed response artifact: ' + name)
        artifacts[name] = artifact

    def read(name, limit):
        if name not in artifacts:
            refuse('response lists an attachment absent from its manifest: ' + name)
        return _read(artifacts[name], limit)

    # A yielded checkpoint's producer answered with a request or handoff, not a
    # proposal: there is no implementation evidence to deliver, and its review
    # (answering the question) must not be held for lack of it.
    try:
        declared = json.loads(read(worker_response.NAME, worker_response.MAX_REPLY_RESPONSE).decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        refuse('retained response is not JSON')
    if type(declared) is not dict or declared.get('outcome') != 'proposal':
        return absent('The adopted producer retained no proposal response; no implementation response evidence is delivered.')
    try:
        response, files = worker_response.collect_retained(read, ('proposal',))
        worker_response.validate_body(response, files)
    except worker_response.Refusal as error:
        refuse(str(error))
    if response['outcome'] != 'proposal' or worker_response.manifest(files) != claim:
        refuse('response manifest contains unlisted files or is not a proposal')
    if not response['attachments']:
        return absent('The adopted producer proposal declares no attachments.')
    delivered = {}
    paths = {}
    for index, (name, raw) in enumerate(sorted(files.items())):
        target = f'implementation-response-{index:03d}.bin'
        delivered[target] = raw
        paths[name] = {'path': '/input/' + target, 'digest': claim[name], 'bytes': len(raw)}
    document = {'schema': 'baton.review-response-evidence/1', 'checkpoint_id': checkpoint_id,
                'producer_attempt': producer, 'result_manifest_digest': frozen['manifest_digest'],
                'worker_response_manifest': claim, 'files': paths, 'failure_cause': cause_line}
    delivered[DOCUMENT] = (json.dumps(document, sort_keys=True) + '\n').encode()
    return delivered
