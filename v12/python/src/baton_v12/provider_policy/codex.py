"""Exact-build Codex stdout interpretation shared by worker and host.

The supported builds share this observed JSONL frame format. Reroute negatives
are source-defined error items, not a claim that a live reroute was captured.

Job 068: 0.178.0 is the build the release's worker image installs. Its
`exec --help` keeps every option the adapter passes (retained fixture
tests/manager/fixtures/codex-0.178.0). No retained 0.178.0 turn exists: the
owner checks new images with an ordinary Run after `pool install-images`.
"""
import json
import re

CLI_BUILD = "0.178.0"
# Older builds stay supported: existing workers, attempts and records name them.
SUPPORTED_BUILDS = frozenset(("0.169.0", "0.174.0", CLI_BUILD))
MAX_OUTPUT = 1 << 16

def _members(pairs):
    value = {}
    for key, member in pairs:
        if key in value:
            raise ValueError("duplicate JSON member")
        value[key] = member
    return value


class _Object(dict):
    """A decoded member set that remembers which names were repeated."""
    repeated = frozenset()


def _recorded(pairs):
    value = _Object()
    repeated = set()
    for key, member in pairs:
        if key in value:
            repeated.add(key)
        value[key] = member
    value.repeated = frozenset(repeated)
    return value


# Work 02P: Codex 0.174.0 emits `web_search` items whose payload repeats the
# `id` member (`{"id":"item_14","type":"web_search","id":"exec-..."}`). The
# item payload is opaque activity, so a repeated member there is tolerated.
# The frame envelope and the members this classifier judges (`type`,
# `message`) stay unique: a repeat there could hide a fault or reroute.
_JUDGED_ITEM_MEMBERS = frozenset(("type", "message"))


def stream_outcome(raw, *, partial=False):
    """Recognize a bounded framed invocation, never substantive task success.

    Ordinary activity payloads are opaque; they need no success catalogue or
    matching item lifecycle. Structural framing, explicit faults and the
    supported reroute signal remain meaningful. A tool's exit/status is activity
    evidence for review, not the invocation's or candidate's verdict.
    """
    if partial is not False or type(raw) is not bytes or not raw or len(raw) > MAX_OUTPUT:
        return "unclassified"
    if raw.count(b"\n") > 1024:
        return "unclassified"
    observed = TurnObservation()
    observed.feed(raw)
    return observed.finish(True)


def completed_turn(raw, *, partial):
    return stream_outcome(raw, partial=partial) == "complete"

def _activity(event):
    kind = event.get("type")
    if type(kind) is not str or not kind:
        return "unclassified"
    if kind in ("error", "turn.failed"):
        return "faulted"
    elif kind.startswith(("thread.", "turn.")):
        # A second/misordered/unknown lifecycle boundary is not activity.
        return "unclassified"
    if kind.startswith("item."):
        item = event.get("item")
        if (not isinstance(item, dict) or type(item.get("id")) is not str
                or not item["id"] or type(item.get("type")) is not str
                or not item["type"]):
            return "unclassified"
        if item["type"] == "error":
            message = item.get("message")
            if type(message) is not str:
                return "unclassified"
            if re.fullmatch(r"model rerouted: .+ -> .+ \(HighRiskCyberActivity\)", message):
                return "rerouted"
            else:
                return "faulted"
    return "complete"

class TurnObservation:
    """Consume one frame at a time. Memory is bounded independently of turn length."""
    MAX_FRAME = 4 << 20

    def __init__(self):
        self.pending = bytearray()
        self.phase = "thread"
        self.outcome = "complete"

    def feed(self, chunk):
        for index, piece in enumerate(chunk.split(b"\n")):
            if index:
                self._line()
                self.pending.clear()
            if self.phase != "invalid":
                if len(self.pending) + len(piece) > self.MAX_FRAME:
                    self.phase = "invalid"
                else:
                    self.pending.extend(piece)

    def _line(self):
        if self.phase == "invalid":
            return
        try:
            event = json.loads(self.pending.decode("utf-8"), object_pairs_hook=_recorded,
                               parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            if not isinstance(event, dict) or event.repeated:
                raise ValueError()
            item = event.get("item")
            if isinstance(item, _Object) and item.repeated & _JUDGED_ITEM_MEMBERS:
                raise ValueError()
            if self.phase == "thread":
                if set(event) != {"type", "thread_id"} or event["type"] != "thread.started" or not isinstance(event["thread_id"], str) or not event["thread_id"]:
                    raise ValueError()
                self.phase = "start"
            elif self.phase == "start" and event == {"type": "turn.started"}:
                self.phase = "active"
            elif self.phase != "active":
                raise ValueError()
            elif event.get("type") == "turn.completed":
                usage = event.get("usage")
                if set(event) != {"type", "usage"} or not isinstance(usage, dict) or set(usage) != {"input_tokens","cached_input_tokens","cache_write_input_tokens","output_tokens","reasoning_output_tokens"} or any(type(n) is not int or n < 0 for n in usage.values()):
                    raise ValueError()
                self.phase = "ended"
            else:
                outcome = _activity(event)
                if outcome == "unclassified":
                    raise ValueError()
                if outcome == "rerouted" or (self.outcome == "complete" and outcome == "faulted"):
                    self.outcome = outcome
        except (ValueError, TypeError, RecursionError):
            self.phase = "invalid"

    def finish(self, eof):
        return self.outcome if eof and self.phase == "ended" and not self.pending else "unclassified"
