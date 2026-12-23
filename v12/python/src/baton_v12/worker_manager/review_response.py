"""Bounded producer response evidence delivered through the review input mount."""
import json
import os
import stat
from contextlib import ExitStack
from urllib.parse import unquote, urlsplit

from .. import worker_response
from ..contracts import ContractRefusal, digest, digest_of_bytes, errors
from . import manifests, output, review_cycles, failure_cause

DOCUMENT = 'implementation-response.json'


RESTORE = 'restore the named digest from backup to its recorded custody locator'


def _start_phase(phase):
    """Job 09C: the owner's `run start-phase` for PHASE, rendered from its argv by the one renderer
    (`command_line.inline`) as a template naming the words the owner replaces."""
    from .. import command_line
    return command_line.inline(['run', 'start-phase', '<run>', '--instance', command_line.instance(), '--phase', phase,
                                '--request-id', '<request-id>'])


def refuse(reason):
    errors.refuse('review response evidence: ' + reason
        + '; fix: ' + RESTORE + ' and retry. '
          'If the original evidence cannot be recovered, select a fresh implementation with '
        + _start_phase('implementation')
        + '; retain logs, ledger and source identity in /baton/out/attachments, '
          'then obtain a new independent review. Do not rewrite the accepted manifest.')


def refuse_review(reason):
    """094: the same custody refusal for a REVIEW's own retained response (the attachments its findings cite):
    its recovery is the review, never a fresh implementation."""
    errors.refuse('review attachment evidence: ' + reason + '; fix: ' + RESTORE + ', or rerun the review with '
                  + _start_phase('review'))


def _custody_parts(artifact, refused=None):
    refuse = refused or globals()['refuse']
    locator = urlsplit(artifact['locator'])
    path = unquote(locator.path)
    if locator.scheme != 'file' or locator.netloc or locator.query or locator.fragment or not path.startswith('/'):
        refuse('retained evidence requires local absolute custody')
    parts = path.split('/')[1:]
    if any(part in ('', '.', '..') for part in parts):
        refuse('noncanonical custody path')
    return parts


def _read(artifact, limit, refused=None):
    """Read sealed local custody, not the producer's mutable response room. REFUSED says a failure in place of
    `refuse` (`refuse_review` for a review's own response)."""
    refuse = refused or globals()['refuse']
    if type(artifact['bytes']) is not int or not 0 <= artifact['bytes'] <= limit:
        refuse('retained attachment exceeds its byte limit')
    parts = _custody_parts(artifact, refused)
    try:
        with ExitStack() as stack:
            parent = stack.enter_context(worker_response.opened('/', os.O_PATH | os.O_DIRECTORY))
            for part in parts[:-1]:
                parent = stack.enter_context(worker_response.opened(part, os.O_PATH | os.O_DIRECTORY, parent))
            raw = worker_response._bytes(parent, parts[-1], limit)
    except (OSError, worker_response.Refusal) as error:
        refuse('retained evidence unreadable at ' + artifact['locator'] + ' for ' + artifact['content_digest'] + ': ' + str(error))
    if len(raw) != artifact['bytes'] or digest_of_bytes(raw) != artifact['content_digest']:
        refuse('retained evidence differs from its recorded digest or size at ' + artifact['locator'] + ' for ' + artifact['content_digest'])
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
    claim, read = _claimed_files(result, producer)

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
    # A frozen checkpoint always carries sealed candidate evidence; any other
    # reader states the candidate as absent rather than inventing one.
    candidate = checkpoint.get('evidence')
    delivered = {}
    paths = {}
    for index, (name, raw) in enumerate(sorted(files.items())):
        target = f'implementation-response-{index:03d}.bin'
        delivered[target] = raw
        paths[name] = {'path': '/input/' + target, 'digest': claim[name], 'bytes': len(raw)}
    document = {'schema': 'baton.review-response-evidence/1', 'checkpoint_id': checkpoint_id,
                'producer_attempt': producer, 'result_manifest_digest': frozen['manifest_digest'],
                'candidate_digest': None if candidate is None else digest(candidate), 'candidate': candidate,
                'worker_response_manifest': claim, 'files': paths, 'failure_cause': cause_line}
    delivered[DOCUMENT] = (json.dumps(document, sort_keys=True) + '\n').encode()
    return delivered


def _claimed_files(result, producer, refused=None):
    refuse = refused or globals()['refuse']
    claims = [one['result_metadata'][worker_response.SCHEMA] for one in result['outputs']
              if worker_response.SCHEMA in one.get('result_metadata', {})]
    if len(claims) != 1:
        refuse('expected exactly one retained response manifest for ' + producer)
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
        return _read(artifacts[name], limit, refused)

    return claim, read


def retained_for_checkpoint(control, checkpoint_id):
    """Re-read digest-addressed custody through the exact checkpoint's writer.

    No mutable response room, process cache, or newest-attempt fallback. Old
    checkpoints without a worker-response claim retain their existing semantics.
    This reads evidence only; it cannot authorize adoption or a new review.
    A producer with no frozen result sealed no response, so there is no retained
    evidence to revalidate: that is absent ({}), never a refusal and never a
    read of the mutable response room. This cannot fail open: response bytes
    are sealed only as evidence of a frozen result (sealing), and frozen output
    rows are never removed, so "no frozen result" means nothing was ever
    retained for this producer. Reviewer delivery (files_for) still refuses
    such a checkpoint, so no reviewer received unsealed response evidence for
    it. A frozen result that exists is always checked in full below.
    Callers: record_verdict (accepted) and integration eligibility/import.
    Status, TUI and publisher reads use custody_fault instead: no byte reads.
    """
    checkpoint = review_cycles.checkpoint_of(control, checkpoint_id)
    writer = review_cycles.writer_of(control, checkpoint['writer_id'])
    producer = writer['runtime_attempt_id']
    frozen = output.frozen_output_of(control, producer)
    if frozen is None:
        return {}
    result = manifests.load_manifest(control, frozen['manifest_digest'], 'resultManifest')
    if result is None or result['result_id'] != frozen['result_id']:
        refuse('checkpoint producer has no matching retained manifest: ' + producer)
    if not any(worker_response.SCHEMA in one.get('result_metadata', {}) for one in result['outputs']):
        return {}
    claim, read = _claimed_files(result, producer)
    try:
        response, files = worker_response.collect_retained(read, ('proposal', 'request', 'reply', 'review', 'research', 'integration'))
        worker_response.validate_body(response, files)
    except worker_response.Refusal as error:
        refuse(str(error))
    if worker_response.manifest(files) != claim:
        refuse('response manifest contains unlisted or misbound files for ' + producer)
    return files


def custody_fault(control, checkpoint_id):
    """A read-path summary of retained response custody: None or one fault line.

    Metadata only (a no-follow walk and fstat of each sealed artifact): it never
    reads or digests evidence bytes and never raises a refusal, so one damaged
    Job cannot fail an instance status document. The full byte revalidation is
    retained_for_checkpoint, on the verdict and integration paths.
    """
    try:
        checkpoint = review_cycles.checkpoint_of(control, checkpoint_id)
        producer = review_cycles.writer_of(control, checkpoint['writer_id'])['runtime_attempt_id']
        frozen = output.frozen_output_of(control, producer)
        if frozen is None:
            return None
        result = manifests.load_manifest(control, frozen['manifest_digest'], 'resultManifest')
        if result is None or result['result_id'] != frozen['result_id']:
            refuse('checkpoint producer has no matching retained manifest: ' + producer)
        if not any(worker_response.SCHEMA in one.get('result_metadata', {}) for one in result['outputs']):
            return None
        claim, _ = _claimed_files(result, producer)
        evidence = {one['artifact']['artifact_id']: one['artifact'] for one in result['evidence']}
        for index, name in enumerate(sorted(claim)):
            artifact = evidence[f'{producer}:response-{index}']
            parts = _custody_parts(artifact)
            try:
                with ExitStack() as stack:
                    parent = stack.enter_context(worker_response.opened('/', os.O_PATH | os.O_DIRECTORY))
                    for part in parts[:-1]:
                        parent = stack.enter_context(worker_response.opened(part, os.O_PATH | os.O_DIRECTORY, parent))
                    info = os.fstat(stack.enter_context(worker_response.opened(parts[-1], os.O_PATH, parent)))
            except OSError as error:
                refuse('retained evidence unreadable at ' + artifact['locator'] + ' for ' + artifact['content_digest'] + ': ' + str(error))
            if not stat.S_ISREG(info.st_mode) or info.st_size != artifact['bytes']:
                refuse('retained evidence differs from its recorded digest or size at ' + artifact['locator'] + ' for ' + artifact['content_digest'])
    except ContractRefusal as error:
        return str(error)
    return None


def read_digest(control, checkpoint_id, content_digest):
    """Retrieve retained bytes by digest, scoped to the reviewed candidate."""
    files = retained_for_checkpoint(control, checkpoint_id)
    for name, measured in worker_response.manifest(files).items():
        if measured == content_digest:
            return files[name]
    refuse('digest ' + str(content_digest) + ' is not bound to checkpoint ' + checkpoint_id)
