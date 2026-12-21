"""07O audit (round 2): every site of each duplicated intention, as `file: line, line, ...`.

Run from v12/python: `python3 -I <dossier>/sites.py > SITES.md`. Read-only. AST-based, so multiline
expressions, method spellings (`Path.replace`) and conditional openers (`x = A.open_readonly if r else A.open`)
are counted, and docstrings/comments never are. Each category names its excluded owner (the facility).
Classified categories print one sub-list per class; the class rule is stated with the category.
"""
import ast
import os
import re
import sys

ROOT = os.getcwd()
CURRENT = None   # the file being scanned (D4's table is per file)
FILES = []
for top in ("src", "tools"):
    for directory, subdirectories, names in os.walk(os.path.join(ROOT, top)):
        subdirectories[:] = sorted(one for one in subdirectories if one != "__pycache__" and not one.endswith(".egg-info"))
        FILES += [os.path.relpath(os.path.join(directory, one), ROOT) for one in sorted(names) if one.endswith(".py")]


def dotted(node):
    """`a.b.c` for a Name/Attribute chain, else ''."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def segment(text, node):
    return ast.get_source_segment(text, node) or ""


def statement_of(parents, node):
    while node is not None and not isinstance(node, ast.stmt):
        node = parents.get(node)
    return node


def call_named(node, *names):
    return isinstance(node, ast.Call) and dotted(node.func) in names


# Each returns [(line, class)] for one file; class "" when the category is not classified.
def d1_durable(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("replace", "rename"):
            name = dotted(node.func)
            if name in ("os.replace", "os.rename"):
                found.append((node.lineno, "os.replace/os.rename"))
            elif len(node.args) == 1 and not node.keywords and not isinstance(node.func.value, ast.Constant) \
                    and not isinstance(node.args[0], ast.Starred):
                found.append((node.lineno, "Path.replace/rename"))   # str.replace takes two operands (or one *pair)
    # A directory fsync: the innermost function holding both an O_DIRECTORY open and an fsync. A small one
    # (<= 15 lines) is a helper of its own; a larger one syncs its directory inline. O_DIRECTORY opens made only
    # to hold a dir_fd (openat-style safety, no fsync) are not this intention.
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            source = segment(text, node)
            directory = [one for one in ast.walk(node) if isinstance(one, ast.Attribute) and one.attr == "O_DIRECTORY"
                         and _innermost(parents, one) is node]
            small = node.end_lineno - node.lineno + 1 <= 15
            named = re.search(r"(fsync|sync)_?(directory|dir|parent)|durable_directory", node.name) is not None
            if named or (directory and "fsync(" in source and small):
                found.append((node.lineno, "directory fsync helper def"))
            elif directory and "fsync(" in source:
                found.append((directory[0].lineno, "directory fsync inline"))
    return found


def _innermost(parents, node):
    node = parents.get(node)
    while node is not None and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        node = parents.get(node)
    return node


STORES = {"Authority", "JobStore", "ControlStore"}


def d2_store_opening(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "open_readonly" and dotted(node.value) in STORES:
            above = parents.get(node)
            kind = ("called directly" if isinstance(above, ast.Call) and above.func is node
                    else "chosen by a flag (A.open_readonly if r else A.open)" if isinstance(above, ast.IfExp)
                    else "passed as a value")
            found.append((node.lineno, kind))
        elif isinstance(node, ast.Constant) and type(node.value) is str \
                and any(store + ".open_readonly(" in node.value for store in STORES):
            # Code in a string a spawned interpreter runs (`python3 -c script`): executed, so it is a site.
            found.append((node.lineno, "inside a spawned script string"))
    return found


def d3_sqlite(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if call_named(node, "sqlite3.connect"):
            source = segment(text, node)
            if node.args and isinstance(node.args[0], ast.Name):
                # `uri = "file:..." + "?mode=ro"; sqlite3.connect(uri, uri=True)`: the mode is in the assignment.
                scope = _innermost(parents, node) or tree
                source += " ".join(segment(text, one.value) for one in ast.walk(scope)
                                   if isinstance(one, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.args[0].id
                                                                          for t in one.targets))
            kind = ("read-only URI (mode=ro)" if "mode=ro" in source else "read-write URI (mode=rw)" if "mode=rw" in source
                    else "in-memory model" if ":memory:" in source else "writer (plain path)")
            found.append((node.lineno, kind))
    return found


# D4 is classified BY READING each site's consumer (round 3), not by a keyword rule: (file, line) -> class.
# A site not in this table prints as UNCLASSIFIED, so a new or moved site is never silently filed.
D4_DIGEST = "digest or byte-compared identity (bytes hashed, or compared byte-for-byte)"
D4_TRANSPORT = "transport (bytes delivered to a worker or channel, size-bounded; not hashed here)"
D4_SIZE = "size measurement only"
D4_STORED = "persisted document or embedded text (written, or put into prose/argv)"
D4_CLASSES = {
    D4_DIGEST: {
        "src/baton_v12/authority/identity.py": {204, 430},        # identity keys (canonical identity text)
        "src/baton_v12/authority/job_load.py": {26},              # jobs_sha256
        "src/baton_v12/contracts/validate.py": {136},
        "src/baton_v12/integration/git_profile.py": {593},        # git hash-object: the receipt's object id
        "src/baton_v12/integration/runtime.py": {1006},           # _payload: byte-compared at oci_delivery.py:420,764, runtime.py:1333
        "src/baton_v12/job_manager/native_handoffs.py": {1390},   # "re-proved as canonical, sorted, compact"
        "src/baton_v12/job_manager/research.py": {45},            # content_digest of the task body
        "src/baton_v12/job_manager/submission.py": {516},
        "src/baton_v12/provider_policy/__init__.py": {146},       # digest()
        "src/baton_v12/worker_manager/exchange.py": {407},        # "the DIGEST of these bytes" correlates documents
        "src/baton_v12/worker_manager/launch.py": {468, 477},     # _canonical byte-compared (:453); _digest
        "src/baton_v12/worker_manager/provider_context.py": {1006},
        "src/baton_v12/worker_manager/provider_home.py": {425},
        "src/baton_v12/worker_manager/source_boundary.py": {1148, 1263},  # 1263: two spellings would refuse their own delivery
        "tools/accepted_base.py": {69},                           # _canonical byte-compared (:256)
        "tools/dossier_command.py": {611, 910},                   # provenance digest
        "tools/integration_bundle.py": {1468},                    # digest_of_bytes
        "tools/job_cancellation.py": {54},                        # deployment_digest
        "tools/job_task.py": {289},                               # delivered_bytes: every digest over the task
        "tools/stage_execution.py": {5999},                       # subject.json byte-compared on re-dispatch
        "tools/stopped_settlement.py": {37},                      # deployment_digest
        "tools/worker_image.py": {270},                           # "a digest is the whole point here"
        "tools/worker_image_upgrade.py": {28},
    },
    D4_TRANSPORT: {
        "src/baton_v12/worker_manager/launch.py": {565},
        "src/baton_v12/worker_manager/worker_entry.py": {498},
        "tools/publication_worker.py": {317},
        "tools/single_worker.py": {7277},                         # judgment_document handed to the run
        "tools/stage_execution.py": {11148},
    },
    D4_SIZE: {
        "src/baton_v12/authority/messages.py": {261},             # bound check; the encoded body is returned for storage
        "src/baton_v12/worker_manager/review_response.py": {156},
        "src/baton_v12/worker_response.py": {150},
    },
    D4_STORED: {
        "src/baton_v12/authority/satisfied_elsewhere.py": {35},   # marker in rationale text
        "src/baton_v12/job_manager/job_archive.py": {645},        # published archive document
        "src/baton_v12/provider_policy/__init__.py": {338},       # --mcp-config argv operand
        "src/baton_v12/worker_manager/provider_home.py": {117},   # record file
        "tools/disposition_command.py": {188},                    # acceptance marker in text
        "tools/integration_bundle.py": {1633},                    # bundle request document
        "tools/job_manager.py": {1357},                           # warm status file
    },
}


def d4_compact_json(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if call_named(node, "json.dumps", "json.dump") and any(
                one.arg == "separators" and isinstance(one.value, ast.Tuple)
                and [getattr(e, "value", None) for e in one.value.elts] == [",", ":"] for one in node.keywords):
            kind = next((name for name, sites in D4_CLASSES.items() if node.lineno in sites.get(CURRENT, ())),
                        "UNCLASSIFIED (new site: read its consumer and add it to D4_CLASSES)")
            found.append((node.lineno, kind))
    return found


def d5_exits(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in ("_exit", "exit_of"):
            found.append((node.lineno, "own constructor def"))
        elif isinstance(node, ast.Dict) and {"label", "command"} <= {getattr(k, "value", None) for k in node.keys}:
            found.append((node.lineno, "inline dict"))
        elif isinstance(node, ast.Call) and dotted(node.func) == "dict" and {"label", "command"} <= {k.arg for k in node.keywords}:
            found.append((node.lineno, "inline dict"))
    return found


def d5b_attach(tree, text, parents):
    """Every assignment to `<x>.exits`, including inside a tuple target (`self.why, self.exits = ...`)."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = [one for t in node.targets for one in (t.elts if isinstance(t, ast.Tuple) else [t])]
            if any(isinstance(t, ast.Attribute) and t.attr == "exits" for t in targets):
                kind = ("tuple-target assignment" if any(isinstance(t, ast.Tuple) for t in node.targets)
                        else "attribute assignment")
                found.append((node.lineno, kind))
    return found


VERBS = {"ps", "rm", "inspect", "stop", "kill", "run", "create", "cp", "image", "save", "load", "build", "version",
         "start", "logs", "wait", "exec", "network", "volume", "container", "pull", "tag", "rmi"}


def engine_word(node):
    if isinstance(node, ast.Constant):
        return node.value == "docker"
    name = dotted(node)
    return name.split(".")[-1] in ("engine", "docker") or (isinstance(node, ast.Call) and dotted(node.func) in ("_engine", "oci._engine"))


def d6_engine(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) >= 2 and engine_word(node.elts[0]) \
                and isinstance(node.elts[1], ast.Constant) and node.elts[1].value in VERBS:
            source = segment(text, node)
            kind = ("find by label" if "label=" in source else "find by name" if "name=" in source else
                    "engine argv")
            found.append((node.lineno, kind))
        elif isinstance(node, ast.Call) and dotted(node.func).split(".")[-1] == "_docker":
            found.append((node.lineno, "engine argv (_docker helper)"))
    return found


def d7_spawn(tree, text, parents):
    return [(node.lineno, "") for node in ast.walk(tree)
            if call_named(node, "subprocess.run", "subprocess.Popen", "subprocess.check_output", "subprocess.check_call")]


CLOCKS = {"utc_now", "_utc_now", "utc_clock", "_utc_clock", "now", "_now", "clock", "_clock"}


def d8_instant(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "strftime" and node.args and isinstance(node.args[0], ast.Constant) \
                    and str(node.args[0].value).startswith("%Y-%m-%dT"):
                fmt = str(node.args[0].value)
                found.append((node.lineno, "strftime " + fmt))
            elif node.func.attr == "isoformat" and any(k.arg == "timespec" for k in node.keywords):
                [spec] = [k.value for k in node.keywords if k.arg == "timespec"]
                found.append((node.lineno, "isoformat timespec=" + str(getattr(spec, "value", "?"))))
        elif isinstance(node, ast.FunctionDef) and node.name in CLOCKS \
                and not [a for a in node.args.args + node.args.kwonlyargs if a.arg != "self"]:
            # A clock takes nothing (a method takes only self); `projection.now(run, exits)` is not one.
            found.append((node.lineno, "local clock def"))
    return found


def d9_file_digest(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.While)):
            body = segment(text, node)
            if ".update(" in body and (".read(" in body or "os.read(" in body):
                found.append((node.lineno, "hand read loop"))
        elif isinstance(node, ast.FunctionDef) and node.name in ("_sha256", "digest_file", "_digest", "_digest_fd") \
                and "file_digest" not in segment(text, node) \
                and any(word in segment(text, node) for word in ("open(", "os.read(", "read_bytes(")):
            found.append((node.lineno, "own digest-of-file def"))
    return found


LAYOUT = ("instance.json", "authority.sqlite3", "jobs.sqlite3", "control.sqlite3", "integration.sqlite3")


def d10_layout(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value in LAYOUT:
            found.append((node.lineno, "literal " + node.value))
        elif isinstance(node, ast.Attribute) and node.attr in ("FILENAME", "INSTANCE_FILE") \
                and dotted(node.value) in ("instance", "instance_name", "model_catalog"):
            found.append((node.lineno, "selector joined from " + dotted(node)))
        elif isinstance(node, ast.Name) and node.id in ("INSTANCE_FILE", "FILENAME") \
                and re.search(r"\b" + node.id + r" = [\"']instance\.json[\"']", text) is not None \
                and (isinstance(parents.get(node), ast.Call) and dotted(parents.get(node).func) in ("os.path.join", "Path")
                     or isinstance(parents.get(node), ast.BinOp) and isinstance(parents.get(node).op, ast.Div)):
            # a bare module constant joined into a path (`os.path.join(home, HOME, FILENAME)`, `root / FILENAME`)
            found.append((node.lineno, "selector joined from bare " + node.id))
    return found


def d11_shlex(tree, text, parents):
    return [(node.lineno, "") for node in ast.walk(tree) if call_named(node, "shlex.join", "shlex.quote")]


def d12_classes(tree, text, parents):
    return [(node.lineno, "") for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and ("Refusal" in node.name or node.name.startswith("Refused"))]


def d13_wrappers(tree, text, parents):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            source = segment(text, node)
            if node.name in ("_refuse", "refuse") and "raise ContractRefusal(" in source:
                found.append((node.lineno, "_refuse -> raise ContractRefusal"))
            elif node.name == "_refused" and "diagnostic(\"refused: \"" in source:
                codes = sorted({str(one.value.value) for one in ast.walk(node) if isinstance(one, ast.Return)
                                and isinstance(one.value, ast.Constant)})
                found.append((node.lineno, "CLI _refused: 'refused: ' line, exit " + "/".join(codes)))
            elif node.name == "_say" and "json.dump" in source:
                plain = len(node.args.args) <= 2 and "diagnostic(" not in source and "as_json" not in source
                found.append((node.lineno, "CLI _say: sorted JSON answer" if plain else
                              "CLI _say with more behaviour (human form, stream, request-id note): preserve"))
    return found


CATEGORIES = [
    ("D1", "durable file replacement and directory fsync", d1_durable, set()),
    ("D2", "store opened read-only by hand (any use of Authority/JobStore/ControlStore.open_readonly)", d2_store_opening,
     {"tools/instance.py", "src/baton_v12/job_manager/reading.py"}),
    ("D3", "sqlite3.connect, by mode", d3_sqlite, set()),
    ("D4", "compact JSON (separators=(',', ':')), by the consumer of its bytes (classified by reading: D4_CLASSES)",
     d4_compact_json, {"src/baton_v12/contracts/canonical.py"}),
    ("D5", "exit dict built outside integration_retirement._exit", d5_exits,
     {"src/baton_v12/worker_manager/integration_retirement.py"}),
    ("D5b", "exits attached by hand (`<refusal>.exits = ...`)", d5b_attach,
     {"src/baton_v12/worker_manager/integration_retirement.py"}),
    ("D6", "engine (docker) argv outside the oci engine port, by kind", d6_engine, {"src/baton_v12/worker_manager/oci.py"}),
    ("D7", "direct process spawn outside host_git", d7_spawn, {"src/baton_v12/host_git.py"}),
    ("D8", "UTC instant text and local clocks, by form", d8_instant, set()),
    ("D9", "file sha256 by hand (stdlib hashlib.file_digest exists; tools/release.py:_sha256 uses it)", d9_file_digest,
     set()),
    ("D10", "instance layout spelled by hand (selector filename, store filenames)", d10_layout, {"tools/instance.py"}),
    ("D11", "shlex.join/quote outside the renderer", d11_shlex,
     {"src/baton_v12/command_line.py", "tools/command_errors.py"}),
    ("D12", "per-module refusal exception classes", d12_classes, set()),
    ("D13", "refusal and answer helpers re-written per module, by shape", d13_wrappers, set()),
]


# Follow-up Jobs (PLAN.md): which categories each folds, whether its first slice CREATES the facility (one more
# touched file), and files another Job takes instead. Budget: every slice touches <= 20 files in total -- its callers,
# plus the scan's test file (`tests/manager/test_source_boundary.py`), plus the new facility module in the first slice
# when the Job creates one. So a first slice holds 20 minus its overhead, later ones <= 19.
BUDGET = 20
JOBS = [
    ("F1", ["D1"], True, set()),
    ("F2", ["D3"], True, set()),
    ("F3", ["D2"], False, set()),          # extends tools/instance.py, which is itself one of the touched files
    ("F4", ["D4:digest"], True, set()),   # only the digest class; "D:prefix" selects classes by prefix
    ("F5", ["D5", "D5b"], True, set()),
    ("F6", ["D6"], False, set()),          # builders go into oci.py, counted as one touched file
    ("F7", ["D7"], True, {"src/baton_v12/job_manager/run_replacement.py", "tools/creation_ports.py"}),  # -> F8a
    ("F9", ["D8"], True, set()),
    ("F10", ["D10"], True, set()),
    ("F11", ["D11"], False, set()),        # the renderer is src/baton_v12/command_line.py: one touched file
    ("F12", ["D12"], False, set()),
    ("F13", ["D13"], False, set()),        # refuse() goes into contracts/errors.py; refused/say into command_errors.py
    ("F14", ["D9"], False, set()),         # source_identity.digest_file exists
]
EXTRA = {"F1": ["tools/environment.py"],
         "F5": ["src/baton_v12/worker_manager/integration_retirement.py"],   # its re-export while callers migrate (exits.py is the created facility)   # writes in place with no replace: no D1 pattern finds it
         "F3": ["tools/instance.py"], "F6": ["src/baton_v12/worker_manager/oci.py"],
         "F11": ["src/baton_v12/command_line.py", "tools/command_errors.py"], "F12": [], "F13": ["src/baton_v12/contracts/errors.py", "tools/command_errors.py"],
         "F14": ["tools/source_identity.py"]}


def slices(job, files, creates):
    """Split `files` (callers, src first, then tools) into slices whose TOTAL touched files fit BUDGET: callers + the
    scan test file + the new facility (first slice only, when created) + facility files the Job edits (EXTRA, first
    slice)."""
    extra = [one for one in EXTRA.get(job, []) if one not in files]
    first_overhead = 1 + (1 if creates else 0) + len(extra)
    out, pending = [], []
    for group in ([f for f in files if f.startswith("src/")], [f for f in files if f.startswith("tools/")]):
        for one in group:
            room = BUDGET - (first_overhead if not out else 1)
            if len(pending) >= room:
                out.append(pending)
                pending = []
            pending.append(one)
    if pending:
        out.append(pending)
    return out, first_overhead


def main():
    trees = {}
    for one in FILES:
        with open(os.path.join(ROOT, one), encoding="utf-8") as handle:
            text = handle.read()
        tree = ast.parse(text)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        trees[one] = (tree, text, parents)
    global CURRENT
    found = {}
    for key, title, find, owners in CATEGORIES:
        hits = {}
        for one, (tree, text, parents) in trees.items():
            if one in owners:
                continue
            CURRENT = one
            for line, kind in find(tree, text, parents):
                hits.setdefault(kind, {}).setdefault(one, set()).add(line)
        found[key] = hits
    count = lambda hits: (sum(len(lines) for by in hits.values() for lines in by.values()),  # noqa: E731
                          len({one for by in hits.values() for one in by}))
    print("<!-- generated by 07O sites.py (round 3, AST) from v12/python at the audited tree; do not edit by hand -->")
    print("\n# Sites of each duplicated intention (07O)\n")
    print("THE ONE SOURCE OF COUNTS: FINDING.md and PLAN.md cite this table and the slices below; they copy no count.\n")
    print("| Category | Sites | Files |\n|---|---|---|")
    for key, title, _find, _owners in CATEGORIES:
        sites, files = count(found[key])
        print(f"| {key} {title} | {sites} | {files} |")
    print("\n## Slices of the follow-up Jobs\n")
    print(f"Each slice touches at most {BUDGET} files IN TOTAL: its callers, the scan test file, and in the first slice "
          "the facility module(s) the Job creates or edits. Paths without `tools/` are under `src/baton_v12/`.")
    for job, keys, creates, moved in JOBS:
        files = sorted({one for key in keys for kind, by in found[key.split(":")[0]].items()
                        if ":" not in key or kind.startswith(key.split(":")[1]) for one in by} - moved)
        parts, overhead = slices(job, files, creates)
        print(f"\n### {job} ({', '.join(keys)}): {len(files)} caller files, {len(parts)} slice(s)\n")
        for index, part in enumerate(parts):
            name = job + (chr(97 + index) if len(parts) > 1 else "")
            total = len(part) + (overhead if index == 0 else 1)
            print(f"- **{name}** ({len(part)} callers, {total} touched files): "
                  + ", ".join("`" + one.replace("src/baton_v12/", "") + "`" for one in part))
        if moved:
            print("\n  Moved to another Job: " + ", ".join("`" + one + "`" for one in sorted(moved)))
    for key, title, _find, owners in CATEGORIES:
        hits = found[key]
        total, files = count(hits)
        print(f"\n## {key}: {title}\n")
        print(f"Excluded owners: {', '.join(sorted(owners)) or 'none'}  ")
        print(f"Sites: {total} in {files} files")
        for kind in sorted(hits):
            by = hits[kind]
            if kind:
                print(f"\n### {key} {kind}: {sum(map(len, by.values()))} in {len(by)} files\n")
            else:
                print()
            for one in sorted(by):
                print(f"- {one}: {', '.join(map(str, sorted(by[one])))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
