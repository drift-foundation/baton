"""Validate worker diagnostics before retention or display."""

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
    return wire.format_sentence(value)
