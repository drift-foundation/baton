"""Durably retain client identity and exact operands before first dispatch."""
import json
import os
from pathlib import Path
import tempfile
from baton_v12.contracts import ContractRefusal


def publish_new(path, payload, *, mode=None, directory_mode=0o777, prefix=".publish-"):
    """Durably publish the bytes `payload` as the NEW file `path`, never replacing one: written beside it under a
    fresh name, fsynced, given `mode` (when named), linked in, and the directory fsynced. True when it was created;
    False when `path` already existed, left exactly as it was (084A1: the one non-replacing publisher of `retain` and
    `template add`)."""
    path = Path(path).absolute()
    path.parent.mkdir(mode=directory_mode, parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=prefix, dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        try:
            os.link(temporary, path)
            created = True
        except FileExistsError:
            created = False
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        os.unlink(temporary)
    return created


def retain(path, document):
    path = Path(path).absolute()
    if not publish_new(path, json.dumps(document, sort_keys=True).encode("utf-8"), prefix=".request-"):
        if json.loads(path.read_text()) != document:
            raise ContractRefusal("refused", "precondition", "request file retains different operands; repeat original request")
    return document
