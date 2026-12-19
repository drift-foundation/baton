"""The shared provider-facing response contract. All paths are attempt-local."""
import json
import os
import re
import stat
from contextlib import ExitStack, contextmanager, nullcontext
import hashlib

try:
    from . import fault_detail
except ImportError:  # the worker image installs these as top-level modules
    import fault_detail

ROOT = "/baton/out"
NAME = "response.json"
PATH = ROOT + "/" + NAME
SCHEMA = "baton.worker-response/1"
INSTRUCTION = ("Write your response to /baton/out/response.json. State the outcome in JSON. "
               "List each attachment relative to /baton/out/, including the attachments/ prefix. "
               "For example, if you write /baton/out/attachments/notes.md, "
               'put "attachments": ["attachments/notes.md"] in response.json. '
               'If you have no files, use "attachments": []. '
               "Do not embed file contents in JSON.")
MAX_RESPONSE = 128 * 1024
MAX_REPLY_RESPONSE = 2 * 1024 * 1024
MAX_FILE = 1024 * 1024
MAX_TOTAL = 4 * MAX_FILE
MAX_ENTRIES = 100
MAX_MANIFEST_BYTES = 60 * 1024


class Refusal(ValueError):
    def __init__(self, reason, state="malformed"):
        self.files = {}
        self.state = state
        super().__init__(f"{PATH}: {reason}")


def instruction(*outcomes):
    return (INSTRUCTION.replace("/baton/out/response.json", PATH) + '\nUse exactly {"schema":"' + SCHEMA
            + '","outcome":"...","body":{},"attachments":[]}. '
            + "Choose outcome from " + ", ".join((*outcomes, "unable"))
            + '. For unable, body must contain category (dependency/tooling, environment/resource, test-failure, or other), reason (one line), step (the failing command or step, or unknown), and test_ids (known failing IDs, otherwise []).\n'
            + preflight_instruction(outcomes))


@contextmanager
def opened(path, flags, parent=None):
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _bytes(parent, name, limit, *, retain_prefix=False):
    with opened(name, os.O_RDONLY | os.O_NONBLOCK, parent) as fd:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Refusal("expected a regular file with one link", "unclassified")
        if info.st_size > limit:
            failure = Refusal(f"{name} exceeds its {limit}-byte limit")
            if retain_prefix:
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    failure.files[NAME + ".prefix"] = stream.read(limit)
            raise failure
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise Refusal("file size changed during collection")
        return data


def _members(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Refusal("duplicate JSON member")
    return obj


def _constant(value):
    raise Refusal("non-finite JSON number")


def _attachment_parts(path):
    if type(path) is not str or len(path) > 512 or "\\" in path:
        raise Refusal("invalid attachment path")
    parts = path.split("/")
    if parts[0] != "attachments" or len(parts) < 2 or len(parts) > 16 or any(
            part in ("", ".", "..") or not part.isprintable() for part in parts):
        raise Refusal("expected a canonical relative path beneath attachments/")
    return parts


def _attachment(parent, path, limit):
    parts = _attachment_parts(path)
    with ExitStack() as stack:
        for part in parts[:-1]:
            parent = stack.enter_context(opened(part, os.O_RDONLY | os.O_DIRECTORY, parent))
        return _bytes(parent, parts[-1], limit)


def collect(root, outcomes):
    """Read each named file once. Return the exact bytes used for validation and custody."""
    return _collect(root, outcomes)


def collect_retained(read, outcomes):
    """Apply the same closed contract and bounds to manager-retained bytes.

    read(name, limit) must return bounded bytes or raise Refusal. It is called
    only for response.json and the canonical names that response declares.
    """
    return _collect("retained response", outcomes, read)


def _collect(root, outcomes, read=None):
    files = {}
    try:
        with (opened(root, os.O_RDONLY | os.O_DIRECTORY) if read is None else nullcontext()) as parent:
            limit = MAX_REPLY_RESPONSE if "reply" in outcomes else MAX_RESPONSE
            raw = _bytes(parent, NAME, limit, retain_prefix=True) if read is None else read(NAME, limit)
            files[NAME] = raw
            decoded = raw.decode("utf-8")
            if not decoded.strip():
                raise Refusal("empty response", "empty")
            response = json.loads(decoded, object_pairs_hook=_members, parse_constant=_constant)
            if type(response) is not dict or set(response) != {"schema", "outcome", "body", "attachments"}:
                raise Refusal("expected schema, outcome, body and attachments")
            if response["schema"] != SCHEMA or response["outcome"] not in (*outcomes, "unable"):
                raise Refusal("unsupported schema or outcome for this turn")
            if response["outcome"] != "reply" and len(raw) > MAX_RESPONSE:
                raise Refusal(f"{NAME} exceeds its {MAX_RESPONSE}-byte limit")
            body = response["body"]
            if type(body) is not dict:
                raise Refusal("body must be an object")
            if response["outcome"] == "unable":
                legacy = read is not None and set(body) == {"reason"} and type(body["reason"]) is str and bool(body["reason"].strip())
                if not legacy and not valid_cause(body):
                    raise Refusal("unable requires category, one-line reason, step and test_ids")
            names = response["attachments"]
            if type(names) is not list or len(names) > MAX_ENTRIES:
                raise Refusal(f"attachments must list at most {MAX_ENTRIES} files")
            if any(type(name) is not str for name in names):
                raise Refusal("invalid attachment path")
            # Digests have fixed-width ASCII encodings. Measure the wire keys
            # before reading files so even a refusal has a bounded manifest.
            digest_shape = "sha256:" + "0" * 64
            manifest_shape = dict.fromkeys([NAME, *names], digest_shape)
            encoded = json.dumps(manifest_shape, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(encoded) > MAX_MANIFEST_BYTES:
                raise Refusal(f"encoded response manifest exceeds {MAX_MANIFEST_BYTES} bytes")
            remaining = MAX_TOTAL
            for index, path in enumerate(names):
                try:
                    if read is None:
                        data = _attachment(parent, path, min(MAX_FILE, remaining))
                    else:
                        _attachment_parts(path)
                        data = read(path, min(MAX_FILE, remaining))
                except FileNotFoundError as error:
                    raise Refusal(f"attachments[{index}] supplied {path!r}: file is missing; write it beneath {root}/ or remove this reference", "attachment-missing") from error
                except Refusal as error:
                    hint = f"use 'attachments/{path}'" if "/" not in path else "use a canonical relative path beneath attachments/ to a regular file"
                    raise Refusal(f"attachments[{index}] supplied {path!r}: {str(error).removeprefix(PATH + ": ")}; {hint}", error.state) from error
                if path in files:
                    raise Refusal("duplicate attachment reference")
                files[path] = data
                remaining -= len(data)
            return response, files
    except Refusal as error:
        error.files.update(files)
        raise
    except FileNotFoundError as error:
        raise Refusal("response file is missing", "missing") from error
    except OSError as error:
        failure = Refusal("response or attachment unreadable", "unclassified")
        failure.files = files
        raise failure from error
    except (ValueError, RecursionError) as error:
        failure = Refusal("expected bounded UTF-8 JSON")
        failure.files = files
        raise failure from error


# Job 05H: a findings text may cite its supporting files only as delivered
# attachments. A citation is `attachments/` and the path after it, up to
# whitespace, a quote or a bracket; trailing sentence punctuation is not part
# of the name.
_CITATION = re.compile(r"(?<![\w./-])attachments/[^\s'\"`()<>\[\]{},;]+")


def cited_attachments(text):
    """The attachment names a findings text cites, in order, once each."""
    cited = []
    for match in _CITATION.findall(text if type(text) is str else ""):
        name = match.rstrip(".:!?/")
        if name != "attachments" and name not in cited:
            cited.append(name)
    return cited


def check_citations(response):
    """Refuse a review whose findings cite an attachment the response does
    not deliver, with the fix the reviewer can make in its repair turn."""
    body = response.get("body")
    findings = body.get("findings") if type(body) is dict else None
    listed = response.get("attachments") or []
    missing = [name for name in cited_attachments(findings) if name not in listed]
    if missing:
        raise Refusal("body: findings cite " + ", ".join(repr(name) for name in missing[:5])
                      + (f" and {len(missing) - 5} more" if len(missing) > 5 else "")
                      + ", which response.json does not list in attachments; write each cited file beneath "
                      + ROOT + "/attachments/ and list it in \"attachments\", or remove the citation from findings",
                      "attachment-missing")


def manifest(files):
    return {name: "sha256:" + hashlib.sha256(data).hexdigest()
            for name, data in sorted(files.items())}


def preflight_instruction(outcomes):
    if outcomes == ("research",):
        return "Before ending the turn, use mcp__baton__submit and correct any reported error.\n"
    return ("Before ending the turn, run `python3 /opt/baton/worker_response.py --check "
            + " ".join(outcomes) + "`; correct any errors and rerun until it passes. "
            "This checks current response bytes only; final settlement remains authoritative.\n")


def validate_body(response, files):
    """Reuse the phase owners' production validators, without executing a phase."""
    outcome, body = response["outcome"], response["body"]
    raw = json.dumps(body).encode()
    if outcome == "unable":
        return
    if outcome == "proposal":
        if body:
            raise Refusal("body supplied a nonempty object; proposal requires {}; put evidence in attachments")
    elif outcome in ("request", "reply", "review"):
        import claude_agent
        try:
            if outcome == "request":
                claude_agent._request_body(raw)
            elif outcome == "reply":
                claude_agent._reply_body(raw)
            else:
                report, state = claude_agent._review_body(raw)
                if report is None:
                    raise Refusal(f"body: invalid review body ({state}); use the delivered review schema, verdict and nonempty findings text")
                check_citations(response)
        except claude_agent.TaskRefusal as error:
            raise Refusal(str(error)) from error
    elif outcome == "integration":
        import integration_contract
        try:
            integration_contract.check_report(raw)
        except integration_contract.BundleRefusal as error:
            raise Refusal(f"body: {error}") from error
    elif outcome == "research":
        validate_research(response, files)
    else:
        raise Refusal("unsupported phase")


def validate_research(response, files):
    names = response['attachments']
    allowed = {'attachments/report.txt', 'attachments/inbox-catchup.json', 'attachments/inbox-exit.json'}
    if response["body"] or 'attachments/report.txt' not in names or not set(names) <= allowed:
        raise Refusal("research requires empty body, attachments/report.txt and only optional inbox evidence")
    answer = files["attachments/report.txt"]
    try:
        valid = len(answer) <= 65536 and answer.decode("utf-8").strip()
    except UnicodeDecodeError:
        valid = False
    if not valid:
        raise Refusal("research requires bounded nonempty UTF-8 findings")


def preflight(root, outcomes):
    response, files = collect(root, outcomes)
    try:
        validate_body(response, files)
    except Refusal as failure:
        failure.files.update(files)
        raise
    return response


REPAIR_NAME = ".response-repair.json"


def repair_spent(root):
    return os.path.lexists(os.path.join(root, REPAIR_NAME))


def reserve_repair(root, error):
    """Persist intent before dispatch; exclusive creation bounds replay too."""
    with opened(root, os.O_RDONLY | os.O_DIRECTORY) as parent:
        with opened(REPAIR_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL, parent) as fd:
            data = json.dumps({"schema": "baton.response-repair/1", "error": error}).encode()
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(data)
                stream.flush()
                os.fsync(fd)
        os.fsync(parent)


def repair_instruction(error):
    return ("\nYour provider turn ended without a valid final phase response. "
            "This is your only repair turn on the same attempt and candidate. "
            "Preserve the work and repair the response using the original phase contract above. "
            "The actual response preflight error is:\n" + error + "\n"
            "Write the corrected response and finish this turn.\n")


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Read-only response preflight; no submission or settlement.", allow_abbrev=False)
    parser.add_argument("--check", nargs="+", required=True,
                        choices=("proposal", "request", "reply", "review", "research", "integration"),
                        help="allowed outcomes from this turn's delivered instruction")
    parser.add_argument("--root", default=ROOT, help="response directory (default: /baton/out)")
    args = parser.parse_args(argv)
    try:
        response = preflight(args.root, tuple(args.check))
    except (Refusal, OSError, ValueError, TypeError) as error:
        print(f"INVALID: {error}")
        return 1
    print(f"VALID: {response['outcome']} response; current bytes only, final settlement remains authoritative")
    return 0



CAUSE_CATEGORIES = ("dependency/tooling", "environment/resource", "test-failure", "other")
CAUSE_TEXT_BYTES = 2048


def valid_cause(value):
    if type(value) is not dict or set(value) != {"category", "reason", "step", "test_ids"}:
        return False
    if type(value["category"]) is not str or value["category"] not in CAUSE_CATEGORIES:
        return False
    texts = [value["reason"], value["step"]]
    if type(value["test_ids"]) is not list or len(value["test_ids"]) > 20:
        return False
    texts += value["test_ids"]
    return all(type(one) is str and one.strip() and len(one.encode("utf-8", "surrogatepass")) <= CAUSE_TEXT_BYTES
               and fault_detail.single_line(one) == one for one in texts)


def safe_cause(value, *, mask_exact=fault_detail.unchanged):
    if not valid_cause(value):
        return None
    return {"category": value["category"],
            "reason": fault_detail.safe_detail(value["reason"], mask_exact=mask_exact) or "...",
            "step": fault_detail.safe_detail(value["step"], mask_exact=mask_exact) or "...",
            "test_ids": [fault_detail.safe_detail(one, mask_exact=mask_exact) or "..." for one in value["test_ids"]]}


def cause_line(value):
    cause = safe_cause(value)
    if cause is None:
        return None
    def short(text, limit):
        return text if len(text) <= limit else text[:limit - 3] + "..."
    # Full fields remain in the sealed result; summaries respect the existing
    # 512-character diagnostic leaf bound, including an explicit truncation.
    return (cause["category"] + ": " + short(cause["reason"], 180)
            + "; step: " + short(cause["step"], 120)
            + ("; tests: " + short(", ".join(cause["test_ids"]), 140) if cause["test_ids"] else ""))


if __name__ == "__main__":
    raise SystemExit(main())
