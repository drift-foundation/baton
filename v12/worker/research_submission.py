"""Local stdio submission tool for Baton research workers."""
import fcntl
import json
import os
import secrets
import sys

import worker_response as channel

REPORT = "report.txt"
MAX_FINDINGS = 65536
TOOL = {"name": "submit", "description": "Submit research findings, or explain inability to complete the research.",
        "inputSchema": {"type": "object", "properties": {"findings": {"type": "string"},
                        "unable": {"type": "object", "description": "Required category, one-line reason, failing step and test_ids", "properties": {"category": {"enum": list(channel.CAUSE_CATEGORIES)}, "reason": {"type": "string"}, "step": {"type": "string"}, "test_ids": {"type": "array", "items": {"type": "string"}}}, "required": ["category", "reason", "step", "test_ids"], "additionalProperties": False}, "inbox_catchup": {"type": "object"}}, "oneOf": [{"required": ["findings"]}, {"required": ["unable"]}],
                        "additionalProperties": False}}


INBOX_TOOL = {"name": "inbox", "description": "Read this Job's inbox or standing ruling history; page until empty.",
              "inputSchema": {"type": "object", "properties": {"after": {"type": "integer", "minimum": 0},
                              "rulings": {"type": "boolean"}}, "additionalProperties": False}}


def publish(directory, name, data, *, replace=False):
    """Publish complete bytes; only a reserved catch-up may replace a submission."""
    try:
        current = channel._bytes(directory, name, channel.MAX_FILE if replace else len(data))
    except FileNotFoundError:
        pass
    else:
        if current == data:
            return
        if not replace:
            raise ValueError("the attempt already has different submission bytes")
    temporary = ".submit-" + secrets.token_hex(16)
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), 0o440)
            os.fsync(stream.fileno())
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass
    os.fsync(directory)


def submit(arguments):
    import worker_inbox
    if type(arguments) is not dict or set(arguments) - {'inbox_catchup'} not in ({"findings"}, {"unable"}):
        raise ValueError("provide exactly one of findings and unable, with optional inbox_catchup")
    kind = 'findings' if 'findings' in arguments else 'unable'
    text = arguments[kind]
    if kind == 'unable' and not channel.valid_cause(text):
        raise ValueError("unable requires category, one-line reason, step and test_ids")
    catchup = arguments.get('inbox_catchup')
    if 'inbox_catchup' in arguments and (type(catchup) is not dict or len(json.dumps(catchup).encode()) > worker_inbox.MAX_BYTES):
        raise ValueError('inbox_catchup must be a bounded JSON object')
    if kind == "findings" and (type(text) is not str or not text.strip() or len(text.encode()) > MAX_FINDINGS):
        raise ValueError("submission text must be nonempty UTF-8 within 64 KiB")
    findings = kind == "findings"
    references = ["attachments/" + REPORT] if findings else []
    if catchup is not None:
        references.append(worker_inbox.CATCHUP_ATTACHMENT)
    response = {"schema": channel.SCHEMA, "outcome": "research" if findings else "unable",
                "body": {} if findings else text, "attachments": references}
    raw = json.dumps(response, ensure_ascii=False).encode()
    if len(raw) > channel.MAX_RESPONSE:
        raise ValueError("response exceeds its encoded byte limit")
    with channel.opened(channel.ROOT, os.O_RDONLY | os.O_DIRECTORY) as root:
        fcntl.flock(root, fcntl.LOCK_EX)
        try:
            current = channel._bytes(root, channel.NAME, channel.MAX_RESPONSE)
        except FileNotFoundError:
            current = None
        replace = worker_inbox.catchup_spent(channel.ROOT)
        if current is not None and current != raw and not replace:
            raise ValueError("the attempt already has a different response")
        if findings or catchup is not None:
            with channel.opened("attachments", os.O_RDONLY | os.O_DIRECTORY, root) as directory:
                if findings:
                    publish(directory, REPORT, text.encode(), replace=replace)
                if catchup is not None:
                    publish(directory, 'inbox-catchup.json', json.dumps(catchup).encode(), replace=replace)
        publish(root, channel.NAME, raw, replace=replace)


def serve(source, destination):
    while line := source.readline(512 * 1024 + 1):
        if len(line) > 512 * 1024:
            return 1
        request_id = None
        try:
            message = json.loads(line)
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                raise ValueError
            if "id" not in message:
                continue
            request_id = message["id"]
            method = message.get("method")
            if method == "initialize":
                versions = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
                version = message["params"]["protocolVersion"]
                result = {"protocolVersion": version if version in versions else versions[-1],
                          "capabilities": {"tools": {}}, "serverInfo": {"name": "baton-research", "version": "1"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [TOOL, INBOX_TOOL]}
            elif method == "tools/call" and message["params"]["name"] == INBOX_TOOL["name"]:
                import worker_inbox
                arguments = message['params']['arguments']
                if (type(arguments) is not dict or not set(arguments) <= {'after', 'rulings'}
                        or type(arguments.get('rulings', False)) is not bool):
                    raise ValueError('invalid inbox operands')
                page = (worker_inbox.rulings if arguments.get('rulings', False) else worker_inbox.fetch)(arguments.get('after', 0))
                result = {"content": [{"type": "text", "text": json.dumps(page)}]}
            elif method == "tools/call" and message["params"]["name"] == TOOL["name"]:
                try:
                    submit(message["params"]["arguments"])
                    result = {"content": [{"type": "text", "text": "Submitted."}]}
                except (OSError, ValueError) as failure:
                    result = {"isError": True, "content": [{"type": "text", "text": str(failure)}]}
            else:
                raise KeyError
            reply = {"result": result}
        except (ValueError, TypeError, KeyError, RecursionError):
            reply = {"error": {"code": -32600, "message": "Invalid or unsupported research submission request"}}
        print(json.dumps({"jsonrpc": "2.0", "id": request_id, **reply}), file=destination, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(serve(sys.stdin.buffer, sys.stdout))
