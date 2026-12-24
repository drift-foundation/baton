"""Job-scoped publication order for main and owner Work-thread guidance.

Publication and its stable identity mapping share the Job journal transaction.
Only the closed projection below crosses into the worker's read-only exchange.
No worker holds either of the stores used by this library.
"""
import json

from ..contracts import ContractRefusal, digest
from ..contracts.errors import refuse as _refuse
from . import main_thread
from .store import job_signature

PUBLICATION = "worker-inbox.publication"
MAX_SEQUENCE = 2**63 - 1
MAX_ENTRIES = 128
MAX_BYTES = 65536
DELIVERY = "worker-inbox.delivery"
FETCHED = "worker-inbox.fetched"
REFUSED = "worker-inbox.refused"
MAX_REASON = 512
# 092 M3: a classified mail post (`mail.post_record`) reaches a worker as another team's message, never as owner
# guidance: this kind, with origin {kind: mail, work_id, thread, team, message_id}.
MAIL = "mail.message"


def sequence(value):
    if type(value) is not int or not 0 <= value <= MAX_SEQUENCE:
        _refuse("an inbox sequence is an integer from zero through 2**63 - 1")
    return value


def _entry(entry):
    # Authority envelopes, owner authentication and custody locators stay host
    # side. The conversational text is the same text main displays.
    body = entry["body"]
    if entry["kind"] == "owner.start-phase":
        body = body or "Start the selected phase using its normal role, inputs, process and output contract."
        body = "Owner Start for attempt " + entry["attempt_id"] + ": " + body
        if entry.get('candidate') is not None or entry.get('evidence'):
            body += "\nExact retained candidate, prepared correction and separate evidence (input only):\n" + json.dumps({key: entry[key] for key in ('candidate', 'evidence')}, sort_keys=True)
    if type(body) is dict:
        body = body["body"]
    kind = entry["kind"]
    if kind in (main_thread.RULING, main_thread.DECISION) and "supersedes" in entry:
        kind = main_thread.RULING
        body = {"text": body, "supersedes": entry["supersedes"]}
        if entry.get("withdrawal"):
            body["withdrawal"] = True
    result = {"message_id": entry["message_id"], "author": entry["author"],
              "kind": kind, "body": body, "phase": None if entry.get("phase") is None else entry["phase"].rsplit("/", 1)[-1]}
    if "origin" in entry:
        result["origin"] = entry["origin"]
    return result


def _work_posts(store, authority, job_id):
    # work_discussion is owner-authenticated at write time. Do not use
    # work_messages here: those are worker-authored requests and replies,
    # and must never be promoted to standing owner guidance.
    from .. import mail
    works = dict.fromkeys(row["work_id"] for row in main_thread._job(store, job_id))
    for work_id in works:
        for post in authority.work_discussion(work_id)["posts"]:
            identity = "work.post:" + digest({"work_id": work_id, "operation_id": post["operation_id"]})[7:]
            record = mail.post_record(post["thread"], post["body"])
            if record is not None:
                # 092 M3 (plan 3.2): only a post that is mail by the one classification -- a `mail-*` thread AND a
                # valid record line -- is another team's message; every other post stays owner guidance.
                # 09T: `position` is the post's Authority position (host side only: `_entry` never passes it on),
                # which the Run's mail cutoff is compared with (`mail_delivery.unhandled`).
                entry = dict(message_id=identity, author=post["author"], kind=MAIL, body=post["body"],
                             origin={"kind": "mail", "work_id": work_id, "thread": post["thread"],
                                     "team": record["team"], "message_id": record["message_id"]},
                             position=post["seq"])
            else:
                entry = dict(message_id=identity, author=post["author"], kind=main_thread.RULING, body=post["body"],
                             supersedes=[], origin={"kind": "work-thread", "work_id": work_id, "thread": post["thread"]})
            check_ruling_size(entry)
            yield entry


def inherited(store, authority, job_id):
    """The main-thread entries of the Run's bound predecessors (`run_lineage_in`), oldest Run first: guidance a
    replacement Run inherits. Read only."""
    from .job_control import run_lineage_in
    return [entry for prior in reversed(run_lineage_in(store._connection, job_id)[1:])
            for entry in main_thread.read(store, authority, prior)["entries"]]


def check_ruling_size(record):
    """Even a single heavily escaped ruling must fit the bounded exchange page."""
    entry = dict(_entry(record), sequence=MAX_SEQUENCE, status="superseded")
    page = {"entries": [entry], "last_sequence": MAX_SEQUENCE}
    envelope = {"attempt_id": "attempt-" + "f" * 64, "entry": entry}
    if max(len(json.dumps(document)) for document in (page, envelope)) > MAX_BYTES:
        _refuse("standing ruling exceeds the inbox byte bound")


def read(store, authority, job_id, *, after=0, limit=MAX_ENTRIES):
    """Publish newly visible main/Work entries and fetch one bounded page.

    The manager/library is the publisher, even with every service stopped.
    The transaction sequence orders first inbox publication, not timestamps
    or the display position in main. Concurrent and retried publications of
    the same identity replay the original record.
    """
    sequence(after)
    if type(limit) is not int or not 1 <= limit <= MAX_ENTRIES:
        _refuse("an inbox page holds between 1 and 128 entries")
    main = main_thread.read(store, authority, job_id)
    # Main retains its display order and identity. Newly observed Work posts
    # follow it; later reads cannot insert either source below a seen cursor.
    # Work posts have their own namespace, shared across attempts and Jobs of
    # the Work, while the publication identity and sequence remain Job-local.
    for entry in [*inherited(store, authority, job_id), *main["entries"], *_work_posts(store, authority, job_id)]:
        operands = {"job_id": job_id, "entry": _entry(entry)}
        if "position" in entry:
            operands["position"] = entry["position"]
        operation = PUBLICATION + ":" + digest({"job_id": job_id, "message_id": entry["message_id"]})[7:]

        def publish(connection, operands=operands):
            number = connection.execute("SELECT coalesce(max(rowid), 0) + 1 FROM operations").fetchone()[0]
            sequence(number)
            return dict(operands, sequence=number)

        identity = {"job_id": job_id, "message_id": entry["message_id"]}
        store.transact(operation, PUBLICATION, job_signature(PUBLICATION, identity), publish)
    records = main_thread._records(store, PUBLICATION, job_id)
    records.sort(key=lambda entry: entry["sequence"])
    latest = records[-1]["sequence"] if records else 0
    if after > latest:
        _refuse("the inbox cursor is beyond this Job's published sequence")
    result = {"entries": [], "last_sequence": after}
    for record in records:
        if record["sequence"] <= after:
            continue
        entry = dict(record["entry"], sequence=record["sequence"])
        proposed = {"entries": result["entries"] + [entry], "last_sequence": entry["sequence"]}
        if len(json.dumps(proposed).encode("utf-8")) > MAX_BYTES:
            break
        result = proposed
        if len(result["entries"]) == limit:
            break
    return result


def inherit_reviews(store, control, job_id):
    """Deliver sealed predecessor findings as attributed history, not verdicts."""
    from .job_control import run_lineage_in
    from ..worker_manager import review_cycles, intake, manifests, review_response
    ancestors = run_lineage_in(store._connection, job_id)[1:]
    if not ancestors:
        return
    attempts = {row[0] for prior in ancestors for row in store._connection.execute(
        "SELECT e.attempt_id FROM episodes e JOIN stages s ON s.stage_id=e.stage_id WHERE s.job_id=?", (prior,))}
    for row in control._connection.execute("SELECT verdict_id,json_extract(review_result, '$.attempt_id') FROM checkpoint_verdicts ORDER BY rowid"):
        if row[1] not in attempts:
            continue
        verdict = review_cycles.verdict_of(control, row[0])
        frozen = verdict['review_result']
        receipt = intake.intake_receipt_of(control, frozen['attempt_id'])
        manifest = manifests.load_manifest(control, frozen['manifest_digest'], 'resultManifest')
        if receipt is None or manifest is None or receipt['manifest_digest'] != frozen['manifest_digest']:
            _refuse('inherited review lacks its sealed report custody')
        findings = next((one for one in manifest['outputs'] if one['name'] == 'findings'), None)
        if findings is None or not findings.get('content_manifest'):
            _refuse('inherited review lacks its frozen findings manifest')
        artifact = next((one for one in receipt['artifacts'] if one['artifact_id'] == findings['artifact']['artifact_id']), None)
        report = next((one for one in findings['content_manifest']['entries'] if one['path'] == 'report.json'), None)
        if artifact is None or report is None or artifact['content_digest'] != findings['content_manifest']['tree_digest']:
            _refuse('inherited review report and accepted custody disagree')
        raw = review_response._read(dict(report, locator=artifact['custody_locator'].rstrip('/') + '/report.json'), 1048576)
        try:
            document = json.loads(raw)
        except (ValueError, UnicodeError):
            _refuse('inherited review report is not JSON')
        if (type(document) is not dict or document.get('schema') != 'baton.review-report/1'
                or document.get('verdict') != verdict['disposition'] or type(document.get('findings')) is not str):
            _refuse('inherited report disagrees with its recorded verdict')
        context = {key: verdict[key] for key in ('verdict_id', 'checkpoint_id', 'disposition', 'revision', 'base_object', 'head_object', 'tree_object')}
        context['attempt_id'] = frozen['attempt_id']
        # Chunking preserves every finding through the bounded paged inbox.
        text = json.dumps(context, sort_keys=True) + '\n' + document['findings']
        chunks = [text[index:index + 4000] for index in range(0, len(text), 4000)]
        for index, chunk in enumerate(chunks):
            message_id = 'inherited-review:' + verdict['verdict_id'] + ':' + str(index)
            entry = dict(message_id=message_id, author=verdict['reviewer_participant'], kind='review-history',
                         phase='review', body=f'Inherited review history ({index + 1}/{len(chunks)}):\n' + chunk)
            operands = dict(job_id=job_id, entry=entry)
            key = dict(job_id=job_id, message_id=message_id)
            def publish(connection, operands=operands):
                number = connection.execute('SELECT coalesce(max(rowid), 0) + 1 FROM operations').fetchone()[0]
                return dict(operands, sequence=sequence(number))
            store.transact(PUBLICATION + ':' + digest(key)[7:], PUBLICATION, job_signature(PUBLICATION, key), publish)


def fetched_of(store, job_id, attempt_id):
    records = main_thread._records(store, FETCHED, job_id)
    numbers = [one["last_sequence"] for one in records if one["attempt_id"] == attempt_id]
    return max(numbers) if numbers else None


def published(store, job_id, attempt_id, page):
    operands = {"job_id": job_id, "attempt_id": attempt_id,
                "sequences": [entry["sequence"] for entry in page["entries"]],
                "last_sequence": page["last_sequence"]}
    operation = DELIVERY + ":" + digest(operands)[7:]
    return store.transact(operation, DELIVERY, job_signature(DELIVERY, operands), lambda _: operands)


def record_fetched(store, job_id, attempt_id, evidence):
    """Validate untrusted evidence against this attempt's publication history."""
    if type(evidence) is not dict or set(evidence) != {"attempt_id", "last_sequence"}:
        _refuse("inbox evidence has exactly attempt_id and last_sequence")
    if evidence["attempt_id"] != attempt_id:
        _refuse("inbox evidence names a foreign attempt")
    last = sequence(evidence["last_sequence"])
    deliveries = [one for one in main_thread._records(store, DELIVERY, job_id) if one["attempt_id"] == attempt_id]
    if not any(last in [0, *one["sequences"]] for one in deliveries):
        _refuse("inbox evidence names a sequence not published to this attempt")
    previous = fetched_of(store, job_id, attempt_id)
    if previous is not None and last <= previous:
        return {"job_id": job_id, "attempt_id": attempt_id, "last_sequence": previous}
    operands = dict(evidence, job_id=job_id)
    operation = FETCHED + ":" + digest(operands)[7:]
    return store.transact(operation, FETCHED, job_signature(FETCHED, operands), lambda _: operands)


def phase_start(store, authority, job_id, attempt_id):
    """Freeze the first page once; retries cannot change delivered bytes."""
    if authority.authority_uuid != store.authority_uuid:
        _refuse("inbox stores belong to different Authorities")
    main_thread._job(store, job_id)
    operation = "worker-inbox.start:" + attempt_id
    old = store.operation_record(operation)
    if old is not None and old["state"] == "committed":
        record = json.loads(old["result"])
        if record["job_id"] != job_id:
            _refuse("phase-start inbox belongs to another Job")
        page = record["page"]
        published(store, job_id, attempt_id, page)
        return page
    page = read(store, authority, job_id)
    from . import owner_phase_start
    selected = owner_phase_start.for_attempt(store, job_id, attempt_id)
    if selected is not None:
        # A long pre-existing conversation must not push this attempt's own
        # instruction beyond the first page delivered before provider start.
        records = main_thread._records(store, PUBLICATION, job_id)
        target = next(one for one in records if one['entry']['message_id'] == selected['message_id'])
        page = read(store, authority, job_id, after=target['sequence'] - 1)
    operands = {"job_id": job_id, "attempt_id": attempt_id, "page": page}
    held = store.transact(operation, "worker-inbox.start",
                          job_signature("worker-inbox.start", {"job_id": job_id, "attempt_id": attempt_id}), lambda _: operands)
    published(store, job_id, attempt_id, held["page"])
    return held["page"]


def exchange_tick(store, authority, job_id, delivery):
    """Replay immutable publications before ingesting untrusted evidence."""
    from ..worker_manager import exchange
    initial = phase_start(store, authority, job_id, delivery.attempt_id)
    after = 0
    while True:
        page = read(store, authority, job_id, after=after)
        # Journal first: a crash before file publication is safely replayed.
        published(store, job_id, delivery.attempt_id, page)
        exchange.publish_inbox(delivery, page, initial=initial)
        if not page["entries"]:
            break
        after = page["last_sequence"]
    # W386413 R1: the acknowledgement is the least trusted input here, so its
    # refusal belongs to this attempt alone. Validation stays strict and the
    # cursor stays where it was; the refusal is journalled against the attempt
    # and the caller's sweep continues for every other attempt and Job.
    try:
        evidence = exchange.observed_inbox(delivery)
        if evidence is not None:
            record_fetched(store, job_id, delivery.attempt_id, evidence)
    except ContractRefusal as refusal:
        _refused(store, job_id, delivery.attempt_id, refusal)


def _refused(store, job_id, attempt_id, refusal):
    reason = str(refusal)[:MAX_REASON]
    operands = {"job_id": job_id, "attempt_id": attempt_id, "reason": reason}
    operation = REFUSED + ":" + digest(operands)[7:]
    return store.transact(operation, REFUSED, job_signature(REFUSED, operands), lambda _: operands)


def refused_of(store, job_id, attempt_id):
    """The most recently first-journalled acknowledgement refusal, or None."""
    reasons = [one["reason"] for one in main_thread._records(store, REFUSED, job_id) if one["attempt_id"] == attempt_id]
    return reasons[-1] if reasons else None
