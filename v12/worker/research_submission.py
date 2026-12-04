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
                        "unable": {"type": "string"}}, "oneOf": [{"required": ["findings"]}, {"required": ["unable"]}],
                        "additionalProperties": False}}


def publish(directory, name, data):
    """Publish complete bytes once. Identical retries succeed."""
    try:
        current = channel._bytes(directory, name, len(data))
    except FileNotFoundError:
        pass
    else:
        if current != data:
            raise ValueError("the attempt already has different submission bytes")
        return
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
    if type(arguments) is not dict or set(arguments) not in ({"findings"}, {"unable"}):
        raise ValueError("provide exactly one of findings and unable")
    kind, text = next(iter(arguments.items()))
    if type(text) is not str or not text.strip() or len(text.encode()) > MAX_FINDINGS:
        raise ValueError("submission text must be nonempty UTF-8 within 64 KiB")
    findings = kind == "findings"
    references = ["attachments/" + REPORT] if findings else []
    response = {"schema": channel.SCHEMA, "outcome": "research" if findings else "unable",
                "body": {} if findings else {"reason": text}, "attachments": references}
    raw = json.dumps(response, ensure_ascii=False).encode()
    if len(raw) > channel.MAX_RESPONSE:
        raise ValueError("response exceeds its encoded byte limit")
    with channel.opened(channel.ROOT, os.O_RDONLY | os.O_DIRECTORY) as root:
        fcntl.flock(root, fcntl.LOCK_EX)
        try:
            current = channel._bytes(root, channel.NAME, channel.MAX_RESPONSE)
        except FileNotFoundError:
            current = None
        if current is not None and current != raw:
            raise ValueError("the attempt already has a different response")
        if findings:
            with channel.opened("attachments", os.O_RDONLY | os.O_DIRECTORY, root) as directory:
                publish(directory, REPORT, text.encode())
        publish(root, channel.NAME, raw)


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
                result = {"tools": [TOOL]}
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
