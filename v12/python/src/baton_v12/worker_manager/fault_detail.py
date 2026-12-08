"""Validate worker diagnostics before retention or display."""
import json

from .. import fault_detail as wire
from ..contracts import ContractRefusal, check_no_durable_secret
from ..fault_detail import DOCUMENT, MEMBERS, SCHEMA


def valid_detail(value, attempt):
    if not wire.valid_detail(value, attempt):
        return False
    try:
        check_no_durable_secret(value, what="worker fault detail")
    except ContractRefusal:
        return False
    return True


def sentence(value, attempt):
    if not valid_detail(value, attempt):
        return None
    label = "Baton refusal" if value.get("source") == "baton" else "provider/library message"
    reason = " [" + value["reason_code"] + "]" if "reason_code" in value else ""
    return (f"Recorded worker fault at {value['operation']}: {label}: {value['exception_type']}{reason}: "
            + json.dumps(value["detail"], ensure_ascii=False))
