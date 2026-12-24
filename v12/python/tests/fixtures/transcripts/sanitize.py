"""Sanitize one REAL provider transcript into a maintained test fixture (owner ruling 2026-12-24).

The transcript proof (`baton_v12.worker_manager.provider_home`, "THE TRANSCRIPT PROOF RULE") reads
provider output, so it is tested against captured real output: the files beside this tool.
This keeps every record type, member name, the structure and the session links of the real
transcript, and replaces every other value (strings with `x`s of the same length up to 12,
numbers with 0); a short identifier word under a member in KEEP stays. It holds no credential
policy: the proof filters no secrets (a transcript never leaves its provider account), and this
tool only keeps a fixture free of the captured session's content.

REFRESH these fixtures whenever a release's worker CLI build changes (the Claude or Codex CLI in
the worker image): capture one finished session of each provider from a per-Job HOME, run

    python3 -I sanitize.py SOURCE.jsonl OUT.jsonl NEW_SESSION_ID OLD_SESSION_ID

with the fixture's session id (Claude 11111111-2222-4333-8444-555555555555, Codex
66666666-7777-4888-8999-aaaaaaaaaaaa; the Codex OUT name is `rollout-<time>-<id>.jsonl`), check
the output by eye for anything that is not a type, a name or a session link, and run the
provider-resume tests. A refusal then is a provider format change to review, not a fixture to
hand-edit.
"""
import json
import re
import sys

KEEP = {"type", "role", "subtype", "stop_reason", "kind", "status", "level", "name", "model", "originator", "source",
        "phase", "effort"}


def walk(value, key=None, sid=None, new_sid=None):
    if isinstance(value, dict):
        return {name: walk(below, name, sid, new_sid) for name, below in value.items()}
    if isinstance(value, list):
        return [walk(below, key, sid, new_sid) for below in value]
    if isinstance(value, str):
        if value == sid:
            return new_sid
        if key in KEEP and len(value) <= 64 and re.fullmatch(r"[A-Za-z0-9_:\-]+", value):
            return value
        return "x" * min(len(value), 12) if value else ""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return 0
    return value


def main(argv):
    source, target, new_sid, old_sid = argv
    with open(source, "rb") as reader, open(target, "w", encoding="utf-8") as out:
        for line in reader:
            out.write(json.dumps(walk(json.loads(line), sid=old_sid, new_sid=new_sid), separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
