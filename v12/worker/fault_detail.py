"""Bounded fault detail. Kept byte-identical at worker and host boundaries.

Only diagnostic words survive; arbitrary operands, paths, identifiers, quoted
values and credential-bearing clauses are redacted. This intentionally loses
prose rather than claiming a general-purpose secret detector can preserve it.
No exception __str__, repr, property, traceback or chained exception is evaluated.
"""
import re

SCHEMA = "baton.worker-exchange.fault-detail/1"
DOCUMENT = "fault-detail.json"
WORDS = frozenset("a an the is was were not no one of for from to in on with and or at before after cannot must may failed failure missing invalid unsupported unexpected denied permission file directory output input manifest publication response result object bytes size exceeds limit read write open close serialize serialization JSON completion provider returned required declared answer work operation context unavailable error None No argument type iterable serializable attribute module named import decode encode encoding character codec string integer expected found too many values unpack unpacking NoneType".split())
TYPES = frozenset("Exception ImportError ModuleNotFoundError RuntimeError ValueError TypeError KeyError IndexError AttributeError OSError IOError FileNotFoundError PermissionError IsADirectoryError NotADirectoryError UnicodeError UnicodeDecodeError UnicodeEncodeError OverflowError AssertionError TimeoutError WorkerFault AdapterDeclarationRefusal".split())
MEMBERS = ("schema", "session", "attempt_id", "sequence_id", "command_digest", "operation", "operation_id", "fault_code", "exception_type", "detail")


def safe_detail(value):
    if type(value) is not str:
        return "[redacted]"
    # Drop credential clauses, quoted/structured operands and URLs before
    # token selection, including ordinary-word passwords. Bound work as well
    # as output. No environment or credential file reads are needed.
    value = value[:4096]
    value = re.sub(r"(?is)(?:authorization|bearer|password|passwd|secret|token|api[_ -]?key|credential|-----BEGIN).*", " [redacted]", value)
    value = re.sub(r"(?s)(['\"]).*?\1|https?://\S+|[\[{].*?[\]}]", " [redacted] ", value)
    parts = []
    for word in value.split()[:80]:
        word = word.strip(".,:;()")
        kept = word if word in WORDS else "[redacted]"
        if kept != "[redacted]" or not parts or parts[-1] != kept:
            parts.append(kept)
    while len(" ".join(parts)) > 512:
        parts.pop()
    return " ".join(parts) or "[redacted]"


def exception_detail(failure):
    kind = type(failure).__name__
    kind = kind if kind in TYPES else "Exception"
    # BaseException's descriptor bypasses a subclass's custom args property.
    args = BaseException.args.__get__(failure)
    detail = safe_detail(args[0]) if type(args) is tuple and args else "[redacted]"
    return kind, detail


def valid_detail(value, attempt):
    if type(value) is not dict or set(value) != set(MEMBERS):
        return False
    if any(type(value[k]) is not str for k in MEMBERS):
        return False
    if any(not value[k] or len(value[k]) > 512 for k in MEMBERS):
        return False
    return (value["schema"] == SCHEMA and value["attempt_id"] == attempt
            and re.fullmatch(r"sequence-[0-9a-f]{32}", value["sequence_id"]) is not None
            and re.fullmatch(r"sha256:[0-9a-f]{64}", value["command_digest"]) is not None
            and value["operation"] in ("describe", "work")
            and value["operation_id"] == value["operation"] + ":" + attempt
            and value["fault_code"] in ("agent", "answer", "entitlement", "exchange", "input", "launch", "output", "protocol", "replay", "session")
            and value["exception_type"] in TYPES and len(value["detail"]) <= 512
            and safe_detail(value["detail"]) == value["detail"])


def sentence(value, attempt):
    if not valid_detail(value, attempt):
        return None
    return "Recorded worker fault at " + value["operation"] + ": " + value["exception_type"] + ": " + value["detail"]
