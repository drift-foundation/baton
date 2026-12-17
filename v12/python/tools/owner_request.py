"""One request id, one complete owner command (Job 05Q; owner ruling 2026-12-16).

THE ONE RULE for `job create`, `job revise` and `job replace-run`. After the
owner is authenticated, and BEFORE the command journals anything or checks any
current state (the model catalog and its scale, the selected project, whether
the Job is still parked, the Run selection), the request id is matched in ONE
Authority transaction against the command's FULL canonical argument set: the
command itself, every argument and every omitted one.

  * the id is bound to exactly this command and these arguments: the original
    result is returned, whatever became of the Job since;
  * it is bound to another command or to other arguments, or another
    command's act is journalled under it: refused, and nothing is written;
  * it is new: the command checks current state (only a NEW action is
    checked) and binds the id to its arguments in one Authority transaction
    with its own Authority act (`bound`), so of two different requests under
    one id the second is refused and has written nothing.

The Authority owns the binding (`Authority.owner_request`,
`Authority.bind_owner_request`); this module only renders its answers and
knows what a build before bindings journalled for each command (`earlier`).
"""
from baton_v12.contracts import ContractRefusal

FRESH = 'or use a fresh --request-id (e.g. "$(uuidgen)") for this one'


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _shown(value):
    if type(value) is list:
        return "[" + ", ".join(str(one) for one in value) + "]"
    text = str(value)
    return text if type(value) is int else repr(text if len(text) <= 60 else text[:57] + "...")


def differences(recorded, given, flags):
    """How this command's arguments differ from the recorded ones, argument
    by argument (only arguments `recorded` names: a build before bindings
    did not record every one)."""
    said = []
    for key in sorted(recorded, key=lambda one: list(flags).index(one) if one in flags else len(flags)):
        was, now = recorded[key], given.get(key)
        if was == now:
            continue
        flag = flags.get(key, "--" + key.replace("_", "-"))
        said.append(flag + " (" + ("not named when recorded" if was is None else "recorded " + _shown(was)) + ", this command "
                    + ("omits it" if now is None else "names " + _shown(now)) + ")")
    return said


def _differs(request_id, verb, recorded_verb, recorded, given, flags, *, build=""):
    if recorded_verb != verb:
        _refuse("request id " + request_id + " is already bound to `" + str(recorded_verb) + "`" + build + ", and this command is `"
                + verb + "`; one request id names one request. Repeat that command as first given to replay its result, " + FRESH)
    _refuse("request id " + request_id + " is already bound to `" + verb + "`" + build + " with other arguments: "
            + ("; ".join(differences(recorded, given, flags)) or "another owner made it")
            + ". The same id with different arguments refuses: repeat it as first given to replay the original result, " + FRESH)


def _answer(found, *, request_id, verb, arguments, flags, earlier):
    if found["state"] == "bound":
        return dict(found["binding"], earlier=False)
    if found["state"] == "differs":
        binding = found["binding"]
        _differs(request_id, verb, binding["verb"], binding["arguments"], arguments, flags)
    # No binding. A build before bindings may have journalled this request
    # (`earlier` knows what its command wrote, in the Authority's `acts` and
    # in the Job store); an act that is not its command's is another's.
    acts = found.get("acts") or {}
    held = earlier(acts) if earlier is not None else None
    if held is None:
        if acts:
            kinds = sorted({str(one.get("kind")) for one in acts.values()})
            _refuse("request id " + request_id + " was already used by another command (it journalled " + ", ".join(kinds)
                    + "), and this command is `" + verb + "`; one request id names one request. Repeat that command as "
                    "first given to replay its result, " + FRESH)
        return None
    if held["verb"] != verb or differences(held["arguments"], arguments, flags):
        _differs(request_id, verb, held["verb"], held["arguments"], arguments, flags, build=" by an earlier build")
    return dict(held, earlier=True, attached=None)


def matched(authority, owner, *, request_id, verb, arguments, flags, earlier=None):
    """What this request id already is, read in one Authority transaction:
    None for a new id; else the request it is bound to -- its `verb`,
    `arguments`, what it proved when bound (`attached`) and `earlier` (a
    build before bindings journalled it; `completed` says whether its act
    was performed). Refuses, having written nothing, when the id means
    another command or other arguments."""
    found = authority.owner_request(owner, request_id=request_id, verb=verb, arguments=arguments)
    return _answer(found, request_id=request_id, verb=verb, arguments=arguments, flags=flags, earlier=earlier)


def bound(authority, owner, *, request_id, verb, arguments, flags, earlier=None, attached=None, act=None):
    """Bind a new request id to its complete arguments and perform the
    command's own Authority act, in ONE Authority transaction. Returns
    `(request, created, value)`: `created` False when the id was bound to
    exactly this request meanwhile (the act was performed with it); a
    different request bound meanwhile refuses here and nothing was written."""
    found = authority.bind_owner_request(owner, request_id=request_id, verb=verb, arguments=arguments, attached=attached, act=act)
    held = _answer(found, request_id=request_id, verb=verb, arguments=arguments, flags=flags, earlier=earlier)
    if held is None or held["earlier"]:
        # Only an Authority act journalled under this id between the match
        # and the binding answers so: this command lost the id to it.
        _refuse("request id " + request_id + " was used by another command while this one was being checked; nothing of this "
                "command was recorded. Repeat that command as first given to replay its result, " + FRESH)
    return held, found["created"], found.get("value")
