"""The shared provider-facing response contract. All paths are attempt-local."""
import json
import os
import stat
from contextlib import ExitStack, contextmanager
import hashlib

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
            + '. For unable, provide {"reason":"..."} as body.\n')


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


def _attachment(parent, path, limit):
    if type(path) is not str or len(path) > 512 or "\\" in path:
        raise Refusal("invalid attachment path")
    parts = path.split("/")
    if parts[0] != "attachments" or len(parts) < 2 or len(parts) > 16 or any(
            part in ("", ".", "..") or not part.isprintable() for part in parts):
        raise Refusal("expected a canonical relative path beneath attachments/")
    with ExitStack() as stack:
        for part in parts[:-1]:
            parent = stack.enter_context(opened(part, os.O_RDONLY | os.O_DIRECTORY, parent))
        return _bytes(parent, parts[-1], limit)


def collect(root, outcomes):
    """Read each named file once. Return the exact bytes used for validation and custody."""
    files = {}
    try:
        with opened(root, os.O_RDONLY | os.O_DIRECTORY) as parent:
            raw = _bytes(parent, NAME, MAX_RESPONSE, retain_prefix=True)
            files[NAME] = raw
            decoded = raw.decode("utf-8")
            if not decoded.strip():
                raise Refusal("empty response", "empty")
            response = json.loads(decoded, object_pairs_hook=_members, parse_constant=_constant)
            if type(response) is not dict or set(response) != {"schema", "outcome", "body", "attachments"}:
                raise Refusal("expected schema, outcome, body and attachments")
            if response["schema"] != SCHEMA or response["outcome"] not in (*outcomes, "unable"):
                raise Refusal("unsupported schema or outcome for this turn")
            body = response["body"]
            if type(body) is not dict:
                raise Refusal("body must be an object")
            if response["outcome"] == "unable" and (set(body) != {"reason"} or type(body["reason"]) is not str or not body["reason"].strip()):
                raise Refusal("unable requires a reason")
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
            for path in names:
                try:
                    data = _attachment(parent, path, min(MAX_FILE, remaining))
                except FileNotFoundError as error:
                    raise Refusal(f"referenced attachment {path} is missing", "attachment-missing") from error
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


def manifest(files):
    return {name: "sha256:" + hashlib.sha256(data).hexdigest()
            for name, data in sorted(files.items())}
