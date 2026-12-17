"""One request id, one complete owner request (Job 05Q; owner ruling 2026-12-16).

An owner command (`job create`, `job revise`, `job replace-run`) carries
operands no single transition takes: a starting tier, a task kind, a project
that was named or left to the default, an expected Run. Each transition binds
only the operands IT takes, so one request id could be repeated with another
tier, without its project or by another command and replay somebody else's
receipt. `Core.bind_request` closed that for commands about an existing Work;
this is the same journal rule for the owner's commands, with what they need
beyond it:

  * THE OWNER IS AUTHENTICATED HERE, in the transaction that answers;
  * the request is matched on its FULL canonical argument set -- the command,
    every argument and every omitted one, spelled as `None` -- before the
    command journals anything or checks any current state;
  * a Job that does not exist yet (`job create`) can be bound, because the
    binding and the act that creates it commit in ONE transaction;
  * a refused act leaves no binding, so an ordinary refusal still writes
    nothing and the id stays unused.

`match` reads and writes nothing. `bind` is the only writer: a new id is bound
to its arguments and `act` runs inside the same transaction, so two different
requests under one id cannot both succeed -- the second finds the first's
binding and is answered `differs`. The document is opaque to this authority,
which compares it and never interprets it; a difference is ANSWERED, not
refused, so the command can say what the id already means.
"""
import json

from .catalog import _owner, _uuid
from .errors import Refusal
from .identity import own, signature_of

KIND = 'owner-request'
SCHEMA = 'baton.v12.owner-request/1'
# Where an owner command's own acts are journalled for a request id: the bare
# id (capture, objective revision and every other owner act that takes it) and
# the Run replacement's election.
ACTS = ('{request_id}', 'run-replacement:{request_id}')


def identity(request_id):
    return 'owner-request:' + request_id


def _request(core, owner, request_id, verb, arguments):
    actor = _owner(core, owner)
    _uuid(request_id)
    if type(verb) is not str or not verb.strip():
        raise Refusal('an owner request names the command it is a request for')
    document = own(arguments, what='an owner request')
    if type(document) is not dict:
        raise Refusal('an owner request carries its arguments as one document')
    return actor, document, signature_of(KIND, dict(verb=verb, arguments=document, actor=actor))


def _said(signature):
    """The kind and operands an act was journalled with (its signature)."""
    try:
        document = json.loads(signature)
    except ValueError:
        document = None
    if type(document) is not dict:
        return dict(kind=None, operands=None)
    return dict(kind=document.get('kind'), operands=document.get('operands'))


def _state(core, request_id, signature):
    row = core._store.operation_row(identity(request_id))
    if row is not None:
        if row['state'] != 'committed':
            # A binding is only ever committed; a retired identity is dead.
            raise Refusal('this request id was retired; use a fresh request id')
        return dict(state='bound' if row['signature'] == signature else 'differs', binding=json.loads(row['result']))
    acts = {}
    for spelling in ACTS:
        act = core._store.operation_row(spelling.format(request_id=request_id))
        if act is not None:
            acts[spelling.format(request_id='ID')] = dict(_said(act['signature']), state=act['state'])
    # An act without a binding is a request of a build before bindings, or
    # another command's: the caller, which knows what its command used to
    # journal, decides whether these arguments are that request.
    return dict(state='earlier', acts=acts) if acts else dict(state='new')


def match(core, owner, *, request_id, verb, arguments):
    """What this request id already means, in ONE read snapshot.

    `new`: nothing is journalled under it. `bound`: it is bound to exactly
    this command and these arguments (`binding`). `differs`: it is bound to
    another command or other arguments (`binding` says which). `earlier`: an
    act is journalled under it without a binding (`acts`)."""
    _, _, signature = _request(core, owner, request_id, verb, arguments)
    return core._store.read_snapshot(lambda: _state(core, request_id, signature))


def bind(core, owner, *, request_id, verb, arguments, attached=None, act=None):
    """Bind a NEW request id to its complete arguments and perform `act`, in
    ONE write transaction; anything else is answered as `match` answers it
    and nothing is written.

    `attached` is what the command proved about current state before binding
    (not compared: an exact retry reads it back instead of asking again).
    `act` is the command's own Authority act under this id. Its refusal
    leaves no binding unless the act itself kept what it wrote (a durable
    refusal), and is raised after the transaction ends."""
    actor, document, signature = _request(core, owner, request_id, verb, arguments)
    attached = None if attached is None else own(attached, what='what an owner request proved')
    at = core._now()

    def body():
        found = _state(core, request_id, signature)
        if found['state'] != 'new':
            return dict(found, created=False)
        binding = dict(schema=SCHEMA, kind=KIND, request_id=request_id, verb=verb, arguments=document,
                       attached=attached, actor=actor, at=at)

        def both():
            core._store._record(identity(request_id), signature, 'committed', binding, None, at)
            return None if act is None else act()
        attempt = core._store._savepoint(both)
        if attempt['ok']:
            return dict(state='bound', binding=binding, created=True, value=attempt['value'])
        if not attempt['refusal'].durable:
            core._store._db.execute('ROLLBACK TO ' + attempt['name'])
        core._store._db.execute('RELEASE ' + attempt['name'])
        return dict(state='refused', refusal=attempt['refusal'])

    outcome = core._store.transact(body)
    if outcome['state'] == 'refused':
        raise outcome['refusal']
    return outcome
