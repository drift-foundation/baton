"""W386365: an ordinary creation asked of an instance whose manager is serving.

A creation's effects belong to the one process that holds the manager-instance
guard. While a manager serves, that process is the manager, so the command
records what the operator asked and the manager performs it. Nothing here
derives, authorizes, binds or submits: `creation.create_template_job` still
does all of that, once, inside the guard.

One row per Job identity. An identical request finds its row; a different
request under the same identity is refused before any Job exists; a refused
request asked again with identical operands is queued again. A recorded UUID
retains its original intent even when the request was refused.
"""

from ..records import read_rows
import json

from ..contracts import ContractRefusal, canonical_text, digest
from ..contracts.errors import refuse as _refuse
from ..contracts.errors import name_value
from ..worker_manager import boundaries
from . import creation
from .schema import CREATION_REQUEST_STATES
from .store import job_signature

__all__ = ["ANSWER_KIND", "REQUEST_KIND", "REQUEST_SCHEMA", "attempt_status", "has_pending", "pending", "record", "request_id", "scheduled_for", "settle", "status"]

REQUEST_KIND = "template_job.request"
ANSWER_KIND = "template_job.request-answer"
REQUEST_SCHEMA = "baton.v12.template-job.creation-request/1"
# Where the serving manager finds the instance the operator named. They are
# the command's own operands, held to the instance again by the manager.
PLACE_MEMBERS = ("instance", "authority", "route")


def request_id(job_id, request_digest):
    """One request's stable name: the Job identity and the caller's intent."""
    return "creation-request-" + digest([boundaries.identity(job_id, "a Job id"), request_digest])[7:39]


def _snapshot(row):
    return {"schema": REQUEST_SCHEMA, "request_id": row["request_id"], "job_id": row["job_id"],
            "request_digest": row["request_digest"], "state": row["state"], "attempts": row["attempts"],
            "recorded_at": row["recorded_at"], "answered_at": row["answered_at"],
            "answer": None if row["answer"] is None else json.loads(row["answer"])}


def _current(store, row):
    result = _snapshot(row)
    result["acceptance"] = dict(schema="baton.v12.request-accepted/1", request_id=row["request_id"],
                                job_id=row["job_id"], request_digest=row["request_digest"],
                                authority_uuid=store.authority_uuid, at=row["recorded_at"])
    holds = [json.loads(item[0]) for item in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', 'template_job.request-hold'), ('state', 'committed'), ('result.job_id', row['job_id']),), order=('-rowid',), limit=1)]
    result["source"] = json.loads(row["document"]).get("source")
    result["hold"] = holds[0] if holds and row["state"] == "pending" else None
    return result


def hold(store, held, *, code, message, exits=None):
    """A changing eligibility observation beside the immutable acceptance, with the fix commands it names (0AK)."""
    kind = "template_job.request-hold"
    operands = dict(job_id=held["job_id"], request_id=held["request_id"], attempt=held["attempts"], code=code, message=message)
    if exits:
        operands["exits"] = exits
    def perform(connection):
        row = _row(connection, held["job_id"])
        if row is None or row["state"] != "pending" or row["attempts"] != held["attempts"]:
            _refuse("request is no longer pending")
        return dict(operands, at=store._now())
    return store.transact(kind + ":" + digest(operands)[7:], kind, job_signature(kind, operands), perform)


def _row(connection, job_id):
    return read_rows(connection, 'creation_requests', equal=(('job_id', job_id),)).fetchone()


def _place(place):
    taken = boundaries.document(place, "a creation request's instance operands", required=("instance", "authority"), optional=("route",))
    held = {"instance": boundaries.text(taken["instance"], "the instance root"),
            "authority": boundaries.text(taken["authority"], "the Authority store"), "route": taken.get("route")}
    if held["route"] is not None:
        boundaries.text(held["route"], "the first Work's route")
    return held


def record(store, request, place, *, source=None):
    """Record what was asked, or find it. Answers the request's snapshot.

    The row binds the UUID to the original intent in every state. A refused
    exact request can be queued again after its prerequisite is repaired;
    different intent requires a fresh UUID, even before Job reservation.

    `attempts` counts each requeue so late performers cannot settle another
    attempt. Historical replacement receipts remain readable.
    """
    intent = creation.intent_of(request)
    place = _place(place)
    if "work_route" in intent["request"] and intent["request"]["work_route"] != place["route"]:
        _refuse("the requested Work route differs from the creation's instance operands")
    named = request_id(intent["job_id"], intent["request_digest"])
    held = status(store, intent["job_id"])
    if held is not None and held["request_digest"] != intent["request_digest"]:
        _refuse(f"Job {name_value(intent['job_id'])} already has a recorded creation request for a DIFFERENT intent "
                f"({name_value(held['request_digest'])}; this one is {name_value(intent['request_digest'])}). Nothing was "
                f"recorded. Create the changed intent under another Job identity")
    if held is not None and source is not None and held.get("source") is not None and held["source"] != source:
        _refuse("the request has a different frozen source; repeat the original operands")
    if held is not None and held["state"] != "refused":
        if source is not None and held.get("source") is None and "source_base" in intent["request"]:
            # 0AK: a `--source-base ready` request takes its base ONCE, when its prerequisites are met.
            _bind_source(store, held, source)
        return attempt_status(store, intent["job_id"], named, held["attempts"], place=place)
    if held is not None and held.get("source") is not None:
        source = held["source"]
    attempt = 1 if held is None else held["attempts"] + 1
    document = canonical_text({"request": intent["request"], "place": place, **({"source": source} if source is not None else {})})

    def perform(connection):
        from .run_replacement import reservations
        if any(held['job_id'] == intent['job_id'] or held['submission_id'] == intent['submission_id'] for held in reservations(connection)):
            _refuse("identity is reserved by an explicit Run replacement")
        now = store._now()
        row = _row(connection, intent["job_id"])
        if row is not None and json.loads(row["document"])["place"] != place:
            _refuse("the UUID has different recorded instance operands or Work route; repeat the original operands")
        # Direct creations and incomplete reservations bind the UUID too.
        # Recheck inside this transaction before recording a queued request.
        made = connection.execute("SELECT request_digest FROM template_jobs WHERE job_id=?",
                                  (intent["job_id"],)).fetchone()
        if made is not None and made["request_digest"] != intent["request_digest"]:
            _refuse(f"Job {name_value(intent['job_id'])} is already the creation of a DIFFERENT request "
                    f"({name_value(made['request_digest'])}); nothing was recorded. Create the changed intent under "
                    f"another Job identity")
        if row is not None and json.loads(row["document"]).get("source") is not None:
            retained_source = json.loads(row["document"])["source"]
            if source is not None and source != retained_source:
                _refuse("the request has a different frozen source")
        if attempt == 1 and row is None:
            connection.execute("INSERT INTO creation_requests (request_id, job_id, request_digest, document, state, attempts, recorded_at) "
                               "VALUES (?,?,?,?,'pending',1,?)", (named, intent["job_id"], intent["request_digest"], document, now))
        elif (row is not None and row["state"] == "refused" and row["attempts"] == attempt - 1
              and row["request_id"] == named and row["request_digest"] == intent["request_digest"]):
            connection.execute("UPDATE creation_requests SET state='pending', attempts=?, document=?, recorded_at=?, answered_at=NULL, "
                               "answer=NULL WHERE request_id=?", (attempt, document, now, named))
        else:
            _refuse(f"the creation request for Job {name_value(intent['job_id'])} changed while it was being recorded; "
                    f"run the same command again")
        return {"request_id": named, "attempt": attempt, "recorded_at": now}

    store.transact(f"{REQUEST_KIND}:{named}:{attempt}", REQUEST_KIND,
                   job_signature(REQUEST_KIND, {"request_id": named, "attempt": attempt}), perform)
    return attempt_status(store, intent["job_id"], named, attempt, place=place)


def _bind_source(store, held, source):
    """0AK: freeze SOURCE into a pending request that recorded none, exactly once. A request already bound keeps its
    own source (a racing binder's is the one every later reader and replay uses)."""
    kind = "template_job.request-source"

    def perform(connection):
        row = _row(connection, held["job_id"])
        if row is None or row["request_id"] != held["request_id"]:
            _refuse("the creation request changed while its source was being taken; run the same command again")
        document = json.loads(row["document"])
        if document.get("source") is None:
            document["source"] = source
            connection.execute("UPDATE creation_requests SET document=? WHERE request_id=?",
                               (canonical_text(document), held["request_id"]))
        return dict(request_id=held["request_id"], source=document["source"])

    return store.transact(f"{kind}:{held['request_id']}", kind, job_signature(kind, {"request_id": held["request_id"]}), perform)


def attempt_status(store, job_id, named, attempt, *, place=None):
    """Read this submission attempt even if a retry has replaced its row."""
    row = _row(store._connection, job_id)
    if row is not None and (row["request_id"], row["attempts"]) == (named, attempt):
        if place is not None and json.loads(row["document"])["place"] != place:
            _refuse(f"creation request {name_value(named)} is pending with different instance operands or Work route; "
                    "repeat the recorded command")
        return _current(store, row)

    # An exact requeue (or a historical replacement) must not hide an earlier
    # attempt's immutable refusal receipt.
    signature = job_signature(ANSWER_KIND, {"request_id": named, "attempt": attempt, "state": "refused"})
    found, receipt = store.replay(f"{ANSWER_KIND}:{named}:{attempt}:refused", signature, kind=ANSWER_KIND)
    if found and receipt.get("answer"):
        # 084E1 (review r1 C-c): with the fix commands it recorded, as the current attempt's answer is raised.
        raise answered_refusal(receipt["answer"])
    _refuse(f"creation request {name_value(named)} attempt {attempt} is no longer current")


def answered_refusal(answer, message=None):
    """The refusal a recorded answer raises again: its category, code, words (or MESSAGE) and the fix commands it
    recorded (`exits`, as data)."""
    from .. import exits
    return exits.refusal(answer["category"], answer["code"], answer["message"] if message is None else message,
                         answer.get("exits") or [])



def status(store, job_id):
    """The one request recorded for this Job identity, or `None`. A reader."""
    boundaries.identity(job_id, "a Job id")
    row = _row(store._connection, job_id)
    return None if row is None else _current(store, row)


def pending(store):
    """Every request the serving manager has not answered, oldest first."""
    return [dict(_current(store, row), **json.loads(row["document"])) for row in read_rows(store._connection, 'creation_requests', equal=(('state', 'pending'),), order=('recorded_at', 'request_id'))]


def scheduled_for(store, work_id):
    """0AK: the pending `job schedule J --source-base ready` request of captured Work WORK_ID (its first Run not
    created yet, its hold saying why), or None. A reader."""
    return next((held for held in pending(store) if "source_base" in held["request"]
                 and (held["request"].get("capture") or {}).get("work_id") == work_id), None)


def has_pending(store):
    return store._connection.execute("SELECT 1 FROM creation_requests WHERE state='pending' LIMIT 1").fetchone() is not None


def settle(store, held, state, answer):
    """The answer to one attempt of one request, once per state.

    `created` may replace a `refused` answer to the SAME attempt: two
    performers of one request can race, the loser be refused as concurrent,
    and the winner then finish. A Job that exists is the outcome. Nothing
    replaces `created`.
    """
    if state not in CREATION_REQUEST_STATES or state == "pending" or type(answer) is not dict or not answer:
        _refuse("a creation request is answered created or refused, with the answer")
    named, attempt = held["request_id"], held["attempts"]
    encoded = canonical_text(answer)

    def perform(connection):
        now = store._now()
        replaceable = "('pending','refused')" if state == "created" else "('pending')"
        changed = connection.execute("UPDATE creation_requests SET state=?, answered_at=?, answer=? WHERE request_id=? AND attempts=? "
                                     f"AND state IN {replaceable}", (state, now, encoded, named, attempt)).rowcount
        if changed != 1:
            _refuse(f"creation request {name_value(named)} attempt {attempt} is not pending; it was answered once already")
        receipt = {"request_id": named, "attempt": attempt, "state": state, "answered_at": now}
        if state == "refused":
            receipt["answer"] = answer
        return receipt

    return store.transact(f"{ANSWER_KIND}:{named}:{attempt}:{state}", ANSWER_KIND,
                          job_signature(ANSWER_KIND, {"request_id": named, "attempt": attempt, "state": state}), perform)


def retained_request(store, job_id):
    """Read the original operands for recovery without requeueing or acting."""
    with store.read_snapshot():
        row = _row(store._connection, job_id)
        if row is None:
            return None
        document = json.loads(row["document"])
        request = document["request"]
        intent = creation.intent_of(request)
        if intent["request_digest"] != row["request_digest"] or intent["job_id"] != job_id:
            _refuse("retained request identity disagrees with its journal")
        return dict(request=request, place=document["place"], status=_snapshot(row))
