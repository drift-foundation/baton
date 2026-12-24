"""Worker fault detail wire contract, mirrored in the manager."""
import json
import re
import sys
import unicodedata

SCHEMA = "baton.worker-exchange.fault-detail/1"
DOCUMENT = "fault-detail.json"
MAX_DETAIL = 2048
MAX_TYPE = 128
MASK = "[redacted]"
REFUSAL_MODULES = {
    "WorkerFault": "baton_worker", "TaskRefusal": "claude_agent",
    "DeclarationRefusal": "claude_agent", "WorkloadRefusal": "integration_workload",
    "BundleRefusal": "integration_contract", "PreparationRefusal": "reconciliation_task",
    "AdapterDeclarationRefusal": "adapter_refusal",
    # 05J: an operator (capacity) fault, never a provider or library one.
    "TempSpaceRefusal": "claude_agent",
}
LINE_HEAD_MOVED = "line-head-moved"
ENTRY_NOT_ANCESTOR = "entry-not-ancestor"
INVALID_RESPONSE = "invalid-provider-response"
CONTEXT_LABEL = "context-label-invalid"
CONTEXT_RECEIPT = "context-receipt-invalid"
ATTRIBUTION = "provider-attribution-invalid"
TEMP_SPACE = "temp-space"
# 09S: a launch carrying mail whose complete prompt is over its bound (`provider_policy.conversation.too_long`).
MAIL_PROMPT = "mail-prompt-too-long"
REASONS = frozenset((ENTRY_NOT_ANCESTOR, LINE_HEAD_MOVED, INVALID_RESPONSE, CONTEXT_LABEL, CONTEXT_RECEIPT, ATTRIBUTION, TEMP_SPACE, MAIL_PROMPT))
# The refusal classes allowed to carry a reason code, and the one code a
# temp-space refusal carries.
REASONED = ("TaskRefusal", "TempSpaceRefusal")
MEMBERS = ("schema", "session", "attempt_id", "sequence_id", "command_digest", "operation", "operation_id", "fault_code", "exception_type", "detail")


def single_line(text):
    return "".join(" " if char.isspace() and char != " " else char
                   for char in text if char.isspace() or unicodedata.category(char) not in ("Cc", "Cf", "Cs"))


def bounded(text, limit):
    return text.encode("utf-8")[:limit].decode("utf-8", "ignore")


# Mask complete operands before truncating, including a PEM whose end was lost.
_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*KEY-----.*?(?:-----END [A-Z0-9 ]*KEY-----|\Z)", re.S)
_URL = re.compile(r"(\b[a-z][a-z0-9+.\-]*://)[^/@\s?#]+:[^/@\s?#]*@", re.I)
_OPERAND = r"""(?:"(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$)|[^\s,;]+)"""
_AUTH = re.compile(r"\b(authorization\s*[:=]\s*)(?:(?:basic|bearer|digest)\s+)?" + _OPERAND, re.I)
_BEARER = re.compile(r"\b(bearer\s+)" + _OPERAND, re.I)
_KEY = re.compile(r"\bsk-[a-z0-9_-]+", re.I)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_ASSIGNMENT = re.compile(r"\b((?:password|passwd|secret|token|api[_-]?key)\s*=\s*)" + _OPERAND, re.I)


def mask_values(text, values):
    """Replace exact credential bytes, including values with no recognizable shape."""
    raw = text.encode("utf-8", "surrogatepass")
    for value in sorted(values, key=len, reverse=True):
        if value:
            raw = raw.replace(value, MASK.encode("ascii"))
    # A very short credential might be part of the marker itself, or a
    # replacement might form another credential across its boundary.
    if any(value and value in raw for value in values):
        return ""
    return raw.decode("utf-8", "replace")


def unchanged(text):
    return text


def safe_detail(value, *, mask_exact=unchanged):
    if type(value) is not str:
        return MASK
    text = mask_exact(value)
    # Strip controls before recognizing shapes: a control must not split a
    # prefix and then disappear on display. Mask once more after normalization.
    text = single_line(text)
    text = mask_exact(text)
    return bounded(mask_exact(mask_shapes(text)), MAX_DETAIL)


def mask_shapes(text):
    text = _PEM.sub(MASK, text)
    text = _URL.sub(r"\1" + MASK + "@", text)
    text = _AUTH.sub(r"\1" + MASK, text)
    text = _BEARER.sub(r"\1" + MASK, text)
    text = _KEY.sub(MASK, text)
    text = _ASSIGNMENT.sub(r"\1" + MASK, text)
    return _JWT.sub(MASK, text)


def baton_refusal(failure):
    cls = type(failure)
    module = REFUSAL_MODULES.get(cls.__name__)
    if module is None:
        return False
    defining = sys.modules.get(module)
    if defining is None and module == "baton_worker":
        defining = sys.modules.get("__main__")
    return getattr(defining, cls.__name__, None) is cls


def exception_detail(failure, *, mask_exact=unchanged):
    kind = bounded(single_line(mask_exact(type(failure).__name__)), MAX_TYPE)
    if not kind.isidentifier():
        kind = "Exception"
    try:
        message = str(failure)
    except Exception:
        message = "[exception message unavailable]"
    return kind, safe_detail(message, mask_exact=mask_exact)


def reason_member(failure):
    # Read only the exception's own storage, without invoking a property.
    code = BaseException.__dict__["__dict__"].__get__(failure).get("reason_code")
    if baton_refusal(failure) and type(failure).__name__ in REASONED and type(code) is str and code in REASONS \
            and (type(failure).__name__ == "TaskRefusal") == (code != TEMP_SPACE):
        return {"reason_code": code}
    return {}


def valid_detail(value, attempt):
    if type(value) is not dict or not set(MEMBERS) <= set(value) <= set(MEMBERS) | {"reason_code", "source"}:
        return False
    if "reason_code" in value and (type(value["reason_code"]) is not str or value["reason_code"] not in REASONS):
        return False
    if any(type(value[k]) is not str for k in MEMBERS):
        return False
    source = value.get("source")
    if "source" in value and source not in ("baton", "library"):
        return False
    if source == "baton" and value["exception_type"] not in REFUSAL_MODULES:
        return False
    if any(not value[k] or len(value[k]) > 512 for k in MEMBERS if k != "detail"):
        return False
    return (value["schema"] == SCHEMA and value["attempt_id"] == attempt
            and re.fullmatch(r"sequence-[0-9a-f]{32}", value["sequence_id"]) is not None
            and re.fullmatch(r"sha256:[0-9a-f]{64}", value["command_digest"]) is not None
            and value["operation"] in ("describe", "work")
            and value["operation_id"] == value["operation"] + ":" + attempt
            and value["fault_code"] in ("agent", "answer", "entitlement", "exchange", "input", "launch", "output", "protocol", "replay", "session")
            and value["exception_type"].isidentifier()
            and bounded(single_line(value["exception_type"]), MAX_TYPE) == value["exception_type"]
            and ("reason_code" not in value or (value["exception_type"] in REASONED
                and (value["exception_type"] == "TaskRefusal") == (value["reason_code"] != TEMP_SPACE)
                and source == "baton" and value["operation"] == "work" and value["fault_code"] == "agent"))
            and len(value["detail"].encode("utf-8", "surrogatepass")) <= MAX_DETAIL
            and safe_detail(value["detail"]) == value["detail"])


def format_sentence(value):
    source = value.get("source")
    # Before source was recorded these were the only two Baton types on the wire.
    if source is None and value["exception_type"] in ("WorkerFault", "AdapterDeclarationRefusal"):
        source = "baton"
    label = "Baton refusal" if source == "baton" else "provider/library message"
    reason = " [" + value["reason_code"] + "]" if "reason_code" in value else ""
    return (f"Recorded worker fault at {value['operation']}: {label}: {value['exception_type']}{reason}: "
            + json.dumps(value["detail"], ensure_ascii=False))


def sentence(value, attempt):
    return format_sentence(value) if valid_detail(value, attempt) else None
