"""Builds, certified releases and deploys of the v12 runtime. Job 04A.

v12/docs/RELEASING.md, "Installation and releases", is the target this implements:

    <root>/staged/snapshots/<ts>-baton-<sha8>/   `just build <sha>`: every build
        distro/            the frozen one-folder runtime (release.json: "staged <id>",
                           worker-images.json: each provider's image record, 04T)
        worker-context/    the worker image build inputs, pinned by CONTEXT.json (04T)
        BUILD.json         commit, tree, identity, runtime digest, store schema
                           versions, broker contract version, worker images and context
        INSTALL.md, docs/  the user documentation the commit ships (04Z, SHIPPED_DOCS)
        build.log, SHA256SUMS
    <root>/releases/<version>/                   `just release <version>`, read-only
        baton-<version>-linux-x86_64.tar.gz      distro/, worker-context/, INSTALL.md, docs/;
                                                 sorted entries, fixed mtimes
        MANIFEST.json, evidence.json, SHA256SUMS
    <root>/releases/current -> <version>         the highest certified version
    <root>/evidence/<tree>.json                  one green `just test-all` of that tree
    <root>/evidence/runs/<tree>-<ts>/            that run's log, ledger and source identity

<root> is BATON_RELEASE_ROOT, or --root, or ~/opt/baton; a relative one is resolved once, at entry, against
--where (the directory the command was typed in), never against this process's own directory.

THE PROTECTED REPOSITORY IS ONLY READ. Every Git command against it is a read
(`rev-parse`, `status`, `merge-base`, `show`, `clone` FROM it). A build clones it
into a disposable directory under <root>/work and checks the commit out THERE.
`release` never tags: it prints the `git tag` command for the owner to run.

EVERY REFUSAL NAMES ITS FIX: the exact command that clears it.
"""
import argparse
import ast
import datetime
import functools
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile

from tools import build_stamp, instance, instance_name, release_label, worker_image_context, worker_image_install

BUILD_SCHEMA = "baton.v12.staged-build/1"
MANIFEST_SCHEMA = "baton.v12.release-manifest/1"
EVIDENCE_SCHEMA = "baton.v12.batch-evidence/2"
ROOT_ENV = "BATON_RELEASE_ROOT"
# 061 (owner 2026-12-15): an instance is named by its project, at
# <instances root>/<project>/instance, and upgraded in place. `tools.instance_name`
# owns the naming; the `current` link of the retired timestamp-and-promote
# convention selects nothing.
INSTANCES_ENV = instance_name.INSTANCES_ENV
RETIRED_LINK = instance_name.RETIRED_LINK
PLATFORM = "linux-x86_64"
COMMAND = "baton-v12-stack"
MAIN = "main"

# THE FULL BATCH a release is certified by is every group in the certified
# commit's own `tools/parallel_test.py` GROUPS (owner ruling 2026-12-15), read
# from that commit, so a new group cannot be silently left out -- except the
# groups the same file declares in SELECTED_ONLY_GROUPS, which `test-all` does
# not run either (owner ruling 2026-12-15, 04G: separately selected
# qualification such as `verifier-qualification`).
PARALLEL_TEST = "v12/python/tools/parallel_test.py"

# What a release declares it serves, read from the BUILT commit's own source by
# `ast` (never imported, so a build of another commit cannot run code here).
STORE_SOURCES = {
    "authority_store": ("v12/python/src/baton_v12/authority/schema.py", "SCHEMA_VERSION"),
    "job_store": ("v12/python/src/baton_v12/job_manager/schema.py", "SCHEMA_VERSION"),
    "control_store": ("v12/python/src/baton_v12/worker_manager/schema.py", "SCHEMA_VERSION"),
    "integration_store": ("v12/python/src/baton_v12/integration/schema.py", "SCHEMA_VERSION"),
}
BROKER_SOURCE = ("v12/python/tools/broker_contract.py", "BROKER_CONTRACT_VERSION")
# The stores whose format changes need a one-time converter; the other two are
# migrated in place when the new runtime opens them. 061 (owner ruling
# 2026-12-17): no upgrade in place crosses such a conversion, so `just deploy`
# refuses it and names the ruled path (job export, job load; Job 06C).
CONVERTERS = {"authority_store": "tools.authority_conversion (authority-store)",
              "job_store": "tools.job_store_conversion (job-store)"}
# Job 015: store steps the NEW runtime's `instance upgrade-runtime` performs
# in place, so `just deploy` runs them with no separate conversion.
# 05N: and 11 -> 12 (the progress status table), the same way.
IN_PLACE_STEPS = {"authority_store": ((10, 11), (11, 12))}
WORKER_IMAGES = (("codex", "worker/Dockerfile.codex"), ("claude", "worker/Dockerfile.claude"))
# 04T: what a release archive carries beside the runtime. `pool install-images`
# builds WORKER_CONTEXT; INSTALL.md is the commit's own installation guide.
WORKER_CONTEXT = "worker-context"
INSTALL = "INSTALL.md"
DOCS = "docs"
ARCHIVED = ("distro", WORKER_CONTEXT, INSTALL, DOCS)
# 04Z: A RELEASE IS SELF-CONTAINED. The user documentation it ships, as (page in
# the commit, place in the archive). Read from the BUILT commit's own copy of
# this file by `ast`, like STORE_SOURCES; `just build` copies these pages and
# rewrites their relative links to the archive's layout, and `just release`
# refuses a page whose link leaves the archive or that names Baton's source tree
# (`check_docs`). INSTALL.md lists them for the user, the copilot guide first.
SHIPPED_DOCS = (
    ("v12/INSTALL.md", "INSTALL.md"),
    ("v12/docs/EFFECTIVE-BATON.md", "docs/EFFECTIVE-BATON.md"),
    ("v12/docs/effective_baton/README.md", "docs/effective_baton/README.md"),
    # 085: the pages the index links (a Job's brief, and redoing work in a new Job).
    ("v12/docs/effective_baton/write-a-job.md", "docs/effective_baton/write-a-job.md"),
    ("v12/docs/effective_baton/redo-work.md", "docs/effective_baton/redo-work.md"),
    ("v12/docs/effective_baton/queue-work.md", "docs/effective_baton/queue-work.md"),
    ("v12/docs/effective_baton/choose-pool-capacity.md", "docs/effective_baton/choose-pool-capacity.md"),
    ("v12/docs/effective_baton/take-manual-control.md", "docs/effective_baton/take-manual-control.md"),
    ("v12/docs/effective_baton/finish-and-archive.md", "docs/effective_baton/finish-and-archive.md"),
    ("v12/README.md", "docs/README.md"),
    ("v12/docs/BROKER-ACCOUNTS.md", "docs/BROKER-ACCOUNTS.md"),
    # 06C: the Job export file's page and its JSON Schema, for a team writing an importer.
    ("v12/docs/JOB-EXPORT.md", "docs/JOB-EXPORT.md"),
    ("v12/docs/job-export.schema.json", "docs/job-export.schema.json"),
    ("docs/V12-WORKER-INSTRUCTIONS.md", "docs/V12-WORKER-INSTRUCTIONS.md"),
)
# Shipped byte for byte: the instruction text every worker adapter embeds (its
# digest is part of each adapter), so its links are never rewritten. It is checked
# like every other page (051): it is project-neutral, for any project's workers.
VERBATIM_DOCS = ("docs/V12-WORKER-INSTRUCTIONS.md",)
SHIPPED_DOCS_SOURCE = "v12/python/tools/release.py"
LINK = re.compile(r"(\]\()([^)\s]+)(\))")
# What a release user must never be pointed at: this machine's or the developer's
# paths, a clone or checkout of Baton, a path into the source tree, source recipes.
HOST_PATHS = (
    ("a home directory path", re.compile(r"/home/")),
    ("a source directory path", re.compile(r"~/src\b")),
    ("a clone of Baton", re.compile(r"(?i)\bgit clone\b[^\n]*\bbaton\b|\b(clone|checkout) of (the )?baton\b|"
                                    r"\bbaton (clone|checkout|source tree)\b|\bfrom a clone\b")),
    ("a path into Baton's source tree", re.compile(
        r"(?<![\w./-])(v12/|python/(tools|src|tests)/|src/baton_v12\b|tools/[a-z_]+\.py\b|"
        r"tests/(tools|manager|job_manager|integration|authority|scenarios)/|-m tools\.|PYTHONPATH=)")),
    ("a source-only recipe", re.compile(r"\bjust (setup|build|release|deploy|releases|channel|test[a-z-]*|"
                                        r"bootstrap|promote|batch-evidence)\b")),
)
# A commit's own worker-context writer; a commit without it predates 04T.
CONTEXT_WRITER = "v12/python/tools/worker_image_context.py"

# 07J (owner 2026-12-19): a NEW release is numeric, 12.<release>.<patch>, no
# leading zeros (`NEW`); there are no more rc cuts. The 12.0.0-rc.N releases
# already made stay readable as history (`VERSION` orders and lists both) and
# are never renamed. Matched WHOLE (`fullmatch`): a trailing space is not a version.
NEW = re.compile(r"12\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
VERSION = re.compile(r"12\.(?:0\.0-rc\.(0|[1-9][0-9]*)|(0|[1-9][0-9]*)\.(0|[1-9][0-9]*))")
SCHEME = "12.<release>.<patch>"


class ReleaseRefusal(Exception):
    """An operator-facing refusal; its text names the fix."""


# -- small helpers ---------------------------------------------------------


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _stamp(now):
    return now.strftime("%Y%m%dT%H%M%SZ")


def _sha256(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=1, sort_keys=True) + "\n")


def _read_json(path, what):
    try:
        held = json.loads(Path(path).read_bytes())
    except (OSError, ValueError) as failure:
        raise ReleaseRefusal(what + " " + str(path) + " cannot be read (" + type(failure).__name__ + ")")
    if type(held) is not dict:
        raise ReleaseRefusal(what + " " + str(path) + " is not one JSON object")
    return held


def root(chosen=None, environ=None, where=None):
    """The release root: `--root`, else BATON_RELEASE_ROOT, else ~/opt/baton.

    061 round 6b (owner 2026-12-17: expand early, pass full paths): A ROOT THAT WAS TYPED IS RESOLVED ONCE, HERE,
    to its full real path, a relative one against `where`, the directory the command was typed in. A recipe runs
    this tool from v12/python, so a relative root resolved in the process's own directory named another
    directory than the operator's shell did. Every later step is handed the path this answers. Nothing expands a
    `~`: an unquoted one was the shell's, and a quoted one is a directory called `~`."""
    environ = os.environ if environ is None else environ
    typed = chosen or environ.get(ROOT_ENV)
    if not typed:
        return Path(os.path.abspath(os.path.join(os.path.expanduser("~"), "opt", "baton")))
    return Path(os.path.realpath(os.path.join(os.getcwd() if where is None else where, typed)))


def layout(base):
    base = Path(base)
    return {"root": base, "staged": base / "staged" / "snapshots", "releases": base / "releases",
            "evidence": base / "evidence", "work": base / "work", "images": base / "worker-images"}


def version_key(version):
    """Ordering: 12.0.0-rc.1 < 12.0.0-rc.13 < 12.0.0 < 12.<release>.<patch>; None for anything else."""
    found = VERSION.fullmatch(version) if type(version) is str else None
    if not found:
        return None
    if found.group(1) is not None:
        return (0, 0, 0, int(found.group(1)))
    return (int(found.group(2)), int(found.group(3)), 1, 0)


def _run(argv, *, cwd=None, env=None, timeout=3600, log=None):
    """One command; its output is returned (and appended to `log`)."""
    try:
        done = subprocess.run([str(a) for a in argv], cwd=cwd, env=env, capture_output=True,
                              text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as failure:
        return subprocess.CompletedProcess(argv, 127, "", type(failure).__name__ + ": " + str(failure))
    if log is not None:
        with open(log, "a") as writing:
            writing.write("$ " + shlex.join([str(a) for a in argv]) + "\n" + done.stdout + done.stderr)
    return done


def _distro_env():
    """A frozen runtime's child environment, as `instance_maintenance._command` builds it."""
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    if "LD_LIBRARY_PATH_ORIG" in environment:
        environment["LD_LIBRARY_PATH"] = environment["LD_LIBRARY_PATH_ORIG"]
    return environment


def _git(repository, *operands, run=_run, exact=False):
    """A READ of a repository; None when it cannot be answered. `exact`: the output unstripped."""
    done = run(["git", "-C", str(repository), *operands], timeout=120)
    return (done.stdout if exact else done.stdout.strip()) if done.returncode == 0 else None


def _commit(repository, sha, run=_run):
    commit = _git(repository, "rev-parse", "--verify", "--quiet", sha + "^{commit}", run=run)
    if not commit:
        raise ReleaseRefusal(
            repr(sha) + " is not a commit in " + str(repository) + ". Name one that exists; "
            "list recent ones with: git -C " + shlex.quote(str(repository)) + " log --oneline -10 " + MAIN)
    return commit


def _version_at(repository, commit, run=_run):
    """07J: the release version is v12/python/VERSION in the commit being released (`build_stamp.one_line`);
    a missing, malformed or rc one refuses, naming the fix."""
    raw = _git(repository, "show", commit + ":" + build_stamp.VERSION_FILE, run=run, exact=True)
    held = build_stamp.one_line(raw)
    if held is None or not NEW.fullmatch(held):
        said = ("has no " + build_stamp.VERSION_FILE if raw is None else "has " + build_stamp.VERSION_FILE + " "
                + repr(raw) + ", which is not one line " + SCHEME + (" (a new release is numeric; there are no more "
                "rc releases)" if held is not None and VERSION.fullmatch(held) else ""))
        raise ReleaseRefusal("commit " + commit[:12] + " " + said + "; nothing was released. Write the version ("
                             + SCHEME + ") as the one line of " + build_stamp.VERSION_FILE + ", commit it on main, "
                             "and rerun " + _just("release"))
    return held


def _constant(path, name):
    """A literal module-level constant read from source by `ast`; None when absent."""
    try:
        tree = ast.parse(Path(path).read_text())
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            try:
                return ast.literal_eval(node.value)
            except ValueError:
                return None
    return None


def declared(checkout):
    """Store schema versions and broker contract version a source tree declares."""
    checkout = Path(checkout)
    schemas = {store: _constant(checkout / source, name) for store, (source, name) in STORE_SOURCES.items()}
    return schemas, _constant(checkout / BROKER_SOURCE[0], BROKER_SOURCE[1])


def _sums(directory, names):
    lines = ["%s  %s\n" % (_sha256(Path(directory) / name), name) for name in sorted(names)]
    (Path(directory) / "SHA256SUMS").write_text("".join(lines))


def verify_sums(directory):
    """Every line of SHA256SUMS holds; the names it covers are returned."""
    directory = Path(directory)
    try:
        lines = (directory / "SHA256SUMS").read_text().splitlines()
    except OSError:
        raise ReleaseRefusal(str(directory) + " has no SHA256SUMS")
    covered = []
    for line in lines:
        digest, _, name = line.partition("  ")
        if not name or "/" in name or name.startswith("."):
            raise ReleaseRefusal(str(directory / "SHA256SUMS") + " has a malformed line " + repr(line))
        place = directory / name
        if not place.is_file() or _sha256(place) != digest:
            raise ReleaseRefusal(
                str(place) + " does not match its SHA256SUMS entry; the copy is damaged. Rebuild it with "
                "the command that made it (" + _just("build", _fill("<sha>")) + ", or " + _just("release")
                + " into a fresh root) and deploy that.")
        covered.append(name)
    return covered


def _make_readonly(directory):
    for place in sorted(Path(directory).rglob("*"), reverse=True):
        if not place.is_symlink():
            os.chmod(place, 0o555 if place.is_dir() else 0o444)
    os.chmod(directory, 0o555)


# -- `just build <sha>` ----------------------------------------------------


def staged_builds(base):
    """Every staged build under the root, newest first, as (id, BUILD.json)."""
    staged = layout(base)["staged"]
    found = []
    if staged.is_dir():
        for place in sorted(staged.iterdir(), reverse=True):
            if place.name.startswith(".") or not (place / "BUILD.json").is_file():
                continue
            try:
                found.append((place.name, _read_json(place / "BUILD.json", "build record")))
            except ReleaseRefusal:
                continue
    return found


def _owner_umask(function):
    """Run `function` (and every child it starts) under umask 022, then restore.

    The clone, the build and the full `test-all` create directories that
    Baton's own path checks require to be owner-controlled; under a caller's
    umask 0002 they come out group-writable and hundreds of tests refuse
    (owner's first `just release`, 2026-12-15). Setting it beats refusing.
    """
    @functools.wraps(function)
    def guarded(*args, **kwargs):
        previous = os.umask(0o022)
        try:
            return function(*args, **kwargs)
        finally:
            os.umask(previous)
    return guarded


def _doc_target(page, target):
    """(file, anchor) of a relative link `target` written in `page`, both repository-relative; None for others."""
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("#"):
        return None
    path, _, anchor = target.partition("#")
    return os.path.normpath(os.path.join(os.path.dirname(page), path)), anchor


def ship_docs(checkout, into, shipped=None):
    """04Z: the commit's shipped pages under `into`, links rewritten to the archive; {archive path: sha256}.

    A link to another shipped page is rewritten to that page's place in the
    archive; any other relative link is rewritten to `source-tree-only/<its page
    in the commit>`, which no archive holds, so `check_docs` refuses it by name. A page listed but missing refuses, naming it.
    """
    checkout, into = Path(checkout), Path(into)
    shipped = SHIPPED_DOCS if shipped is None else shipped
    places = dict(shipped)
    written = {}
    for page, place in shipped:
        try:
            text = (checkout / page).read_text()
        except OSError as failure:
            raise ReleaseRefusal("the shipped page " + page + " cannot be read from the commit (" + type(failure).__name__
                                 + "); add it, or drop it from SHIPPED_DOCS in " + SHIPPED_DOCS_SOURCE)

        def moved(found, page=page, place=place):
            target = _doc_target(page, found.group(2))
            if target is None:
                return found.group(0)
            if target[0] not in places:
                # Not shipped: named by its place in the source tree, which no archive holds.
                return found.group(1) + "source-tree-only/" + target[0] + found.group(3)
            rewritten = os.path.relpath(places[target[0]], os.path.dirname(place) or ".")
            return found.group(1) + rewritten + ("#" + target[1] if target[1] else "") + found.group(3)
        if place not in VERBATIM_DOCS:
            text = LINK.sub(moved, text)
        (into / place).parent.mkdir(parents=True, exist_ok=True)
        (into / place).write_text(text)
        written[place] = _sha256(into / place)
    return written


def check_docs(root):
    """04Z: every problem of the shipped documentation under `root` (an unpacked or staged release), as text.

    Every relative link of INSTALL.md and every page under docs/ must name a file
    inside `root`; no page may name a host path, a clone of Baton, a path into the
    source tree or a source-only recipe.
    """
    root = Path(root).resolve()
    pages = ([root / INSTALL] if (root / INSTALL).is_file() else []) + sorted((root / DOCS).rglob("*.md"))
    problems = []
    for page in pages:
        name = page.relative_to(root).as_posix()
        for number, line in enumerate(page.read_text().splitlines(), 1):
            for found in LINK.finditer(line):
                target = _doc_target(name, found.group(2))
                if target is None:
                    continue
                place = (root / target[0]).resolve()
                if not place.is_relative_to(root) or not place.is_file():
                    problems.append(name + ":" + str(number) + ": the link (" + found.group(2)
                                    + ") does not resolve to a file inside the release")
            for what, pattern in HOST_PATHS:
                found = pattern.search(line)
                if found:
                    problems.append(name + ":" + str(number) + ": names " + what + " (" + repr(found.group(0))
                                    + "); a release user never needs Baton's source tree")
    return problems


def _refuse_docs(root, commit):
    problems = check_docs(root)
    if problems:
        raise ReleaseRefusal(
            "the release documentation is not self-contained: " + "; ".join(problems[:20])
            + ("; and " + str(len(problems) - 20) + " more" if len(problems) > 20 else "")
            + ". Fix those pages in the commit (each shipped page is listed in SHIPPED_DOCS in "
            + SHIPPED_DOCS_SOURCE + "), commit to main and rerun the release; nothing was released from "
            + commit[:8] + ".")


@_owner_umask
def build(sha, *, base, repository, stream, run=_run, now=_now, images=True):
    """Build exactly `sha` into <root>/staged/snapshots/<ts>-baton-<sha8>/."""
    repository = Path(repository)
    commit = _commit(repository, sha, run=run)
    tree = _git(repository, "rev-parse", commit + "^{tree}", run=run)
    commit_time = int(_git(repository, "show", "-s", "--format=%ct", commit, run=run) or 0)
    places = layout(base)
    build_id = _stamp(now()) + "-baton-" + commit[:8]
    target = places["staged"] / build_id
    if os.path.lexists(target):
        raise ReleaseRefusal(str(target) + " already exists; rerun " + _just("build", _fill("<sha>")) + " in a second")
    places["work"].mkdir(parents=True, exist_ok=True)
    places["staged"].mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="build-" + commit[:8] + "-", dir=places["work"]))
    log = work / "build.log"
    try:
        # A DISPOSABLE CLONE, checked out there. The protected repository is
        # only read; `--no-hardlinks` shares no object file with it.
        clone = _clone(repository, commit, work, log, run=run)
        out = work / "out"
        done = run(["just", "--justfile", str(clone / "v12" / "justfile"), "build", str(out)], log=log, timeout=3600)
        distro = out / "out" / "distro"
        if done.returncode != 0 or not (distro / COMMAND).is_file():
            raise ReleaseRefusal("the bundle build of " + commit[:8] + " failed; see " + str(log)
                                 + ". " + _just("setup") + " prepares the build environment; then rerun `" + _just("build", _fill("<sha>")) + "`.")
        said = _identity(distro / COMMAND, run=run)
        stamp = said.get("build_stamp") or {}
        if said.get("frozen") is not True or stamp.get("commit") != commit or stamp.get("dirty") is not False:
            raise ReleaseRefusal("the bundle built from " + commit[:8] + " does not say it is a clean frozen build "
                                 "of that commit (build_stamp " + json.dumps(stamp, sort_keys=True)[:300]
                                 + "); see " + str(log) + " and rerun `" + _just("build", _fill("<sha>")) + "`.")
        schemas, broker = declared(clone)
        context, images_record = _worker_images(clone, commit, work, log, run=run, images=images)
        # The runtime carries its worker-image record beside itself, bound by the runtime digest.
        if images_record is not None:
            _write_json(distro / worker_image_install.RECORD, images_record)
        release_label.write(distro, release_label.staged(build_id, commit))
        runtime = instance.manifest(distro)
        record = {"schema": BUILD_SCHEMA, "id": build_id, "commit": commit, "tree": tree,
                  "commit_time": commit_time, "built_at": now().isoformat(timespec="seconds"),
                  "identity": said, "runtime": {"files": runtime["files"], "digest": runtime["digest"]},
                  "store_schema_versions": schemas, "broker_contract_version": broker,
                  "worker_images": images_record["providers"] if images else None,
                  "worker_context": None if images_record is None
                  else {"context_sha256": images_record["context_sha256"]}}
        assembling = Path(tempfile.mkdtemp(prefix="." + build_id + ".partial-", dir=places["staged"]))
        os.rename(distro, assembling / "distro")
        if context is not None:
            os.rename(context, assembling / WORKER_CONTEXT)
        sums = ["BUILD.json", "build.log"]
        # 04Z: the commit's own shipped pages, when it declares them; before 04Z only INSTALL.md.
        shipped = _constant(clone / SHIPPED_DOCS_SOURCE, "SHIPPED_DOCS")
        if shipped:
            record["docs"] = ship_docs(clone, assembling, [tuple(one) for one in shipped])
            sums.append(INSTALL)
            del record["docs"][INSTALL]
        elif (clone / "v12" / INSTALL).is_file():
            shutil.copyfile(clone / "v12" / INSTALL, assembling / INSTALL)
            sums.append(INSTALL)
        shutil.copyfile(log, assembling / "build.log")
        _write_json(assembling / "BUILD.json", record)
        _sums(assembling, sums)
        os.chmod(assembling, 0o755)
        os.rename(assembling, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("staged   " + build_id + " at " + str(target), file=stream)
    print("runtime  " + record["runtime"]["digest"][:16] + "; store schemas "
          + json.dumps(schemas, sort_keys=True) + "; broker contract " + str(broker), file=stream)
    print("next     " + _form("deploy") + "   (a release: "
          + _just("release") + " with main at " + commit[:12] + ")", file=stream)
    return target


def _worker_images(clone, commit, work, log, *, run=_run, images=True):
    """(context directory, worker-images record) of one build. 04T.

    THE COMMIT WRITES ITS OWN CONTEXT: its `tools.worker_image_context` runs in
    the disposable clone (fetching the locked wheels), so no code of the built
    commit runs in this process. THE IMAGES ARE BUILT BY THE ONE OWNER,
    `worker_image_install.install`, from that context -- exactly as an
    installation's `pool install-images` builds them. Without images the record
    still states each provider's CLI build and marker, with no reference or digest.

    A COMMIT FROM BEFORE 04T has no context writer. Without images it builds
    runtime-only, (None, None): no context and no record, and `release` will not
    reuse such a build. With images it is refused by name, never as a network fault.
    """
    context = work / WORKER_CONTEXT
    retry = ("rerun " + _just("build", _fill("<sha>")) + " (or build without images, from v12/python: python3 -m "
             "tools.release build --no-images <sha>)")
    if not (clone / CONTEXT_WRITER).is_file():
        if not images:
            return None, None
        raise ReleaseRefusal("commit " + commit[:8] + " predates the worker-context (04T): it has no "
                             + CONTEXT_WRITER + ", so its worker images cannot be built here; build it with that "
                             "commit's release tool, or build its runtime only: python3 -m tools.release build "
                             "--no-images " + commit)
    done = run([sys.executable, "-B", "-m", "tools.worker_image_context", str(clone), str(context)],
               cwd=str(clone / "v12" / "python"), log=log, timeout=3600)
    try:
        if done.returncode != 0:
            raise worker_image_context.ContextRefusal("exit " + str(done.returncode))
        manifest = worker_image_context.verify(context)
        identity = worker_image_context.digest(context / "CONTEXT.json")
        declared = worker_image_install.facts(context, manifest)
    except worker_image_context.ContextRefusal as failure:
        raise ReleaseRefusal("writing the worker-context of " + commit[:8] + " failed (" + str(failure) + "); see "
                             + str(log) + ". It fetches the locked wheels, so check the network and "
                             "python/requirements.lock, then rerun `" + _just("build", _fill("<sha>")) + "`.")
    providers = {provider: dict(reference=None, digest=None, **facts) for provider, facts in declared.items()}
    if images:
        state = work / "image-state"
        try:
            providers = worker_image_install.install(context, state, run=run, rerun=_just("build", _fill("<sha>")))["providers"]
        except (worker_image_install.InstallRefusal, worker_image_context.ContextRefusal) as failure:
            raise ReleaseRefusal("the worker image build failed: " + str(failure) + ". Fix it and " + retry + ".")
        finally:
            for one in sorted(state.glob("*.log")) if state.is_dir() else ():
                with open(log, "a") as writing:
                    writing.write(one.read_text(errors="replace"))
    # 0AD: and the context's own file pins, so the installed runtime judges what each worker image carries
    # (`installed_worker.runtime_pins`, `pool check`) without the context the release unpacked beside it.
    from tools import installed_worker
    return context, {"schema": worker_image_install.SCHEMA, "context_sha256": identity, "providers": providers,
                     "context_files": manifest["files"],
                     "context_layouts": {provider: installed_worker.layout(context, provider)
                                         for provider in manifest["providers"]}}


def _identity(command, run=_run):
    done = run([str(command), "identity"], env=_distro_env(), timeout=120)
    try:
        said = json.loads(done.stdout) if done.returncode == 0 else None
    except ValueError:
        said = None
    if type(said) is not dict:
        raise ReleaseRefusal(str(command) + " identity did not answer with one document: "
                             + (done.stderr or done.stdout)[-400:]
                             + ". Rebuild the runtime with `" + _just("build", _fill("<sha>")) + "`.")
    return said


def verify_staged(directory):
    """A staged build's record, its checksums and its runtime digest, verified."""
    directory = Path(directory)
    verify_sums(directory)
    record = _read_json(directory / "BUILD.json", "build record")
    if record.get("schema") != BUILD_SCHEMA:
        raise ReleaseRefusal(str(directory / "BUILD.json") + " is not a " + BUILD_SCHEMA + " record; rebuild it "
                             "with " + _just("build", _fill("<sha>")))
    held = instance.manifest(directory / "distro")
    if held["digest"] != record["runtime"]["digest"]:
        raise ReleaseRefusal(str(directory / "distro") + " no longer digests as BUILD.json records; it was "
                             "changed after the build. Rebuild commit " + str(record.get("commit")) + " with `" + _just("build", _fill("<sha>")) + "`.")
    for place, digest in (record.get("docs") or {}).items():
        if not (directory / place).is_file() or _sha256(directory / place) != digest:
            raise ReleaseRefusal(str(directory / place) + " is not the page BUILD.json records; it was changed after "
                                 "the build. Rebuild commit " + str(record.get("commit")) + " with `" + _just("build", _fill("<sha>")) + "`.")
    if record.get("worker_context") is not None:
        try:
            worker_image_context.verify(directory / WORKER_CONTEXT)
            context = worker_image_context.digest(directory / WORKER_CONTEXT / "CONTEXT.json")
        except (worker_image_context.ContextRefusal, OSError) as failure:
            context = str(failure)
        if context != record["worker_context"]["context_sha256"]:
            raise ReleaseRefusal(str(directory / WORKER_CONTEXT) + " is not the worker-context BUILD.json records ("
                                 + context[:200] + "); rebuild commit " + str(record.get("commit")) + " with `" + _just("build", _fill("<sha>")) + "`.")
    return record


# -- batch evidence ----------------------------------------------------------
#
# A release is certified by ONE full `just test-all` run (owner ruling
# 2026-12-15): every group the tested commit's `tools/parallel_test.py`
# declares in GROUPS and not in SELECTED_ONLY_GROUPS, with no skip outside its
# OPTIONAL_SKIPS. `test-all`
# writes LOG, LOG.summary.json (the accounted ledger) and the source identity
# before (LOG.source.json) and after (LOG.source-after.json) the run, and
# prints the before identity into the log header. The evidence binds all four
# by SHA-256, and binds the run to the HEAD that identity names -- never to
# wherever the checkout happens to be when the evidence is recorded.

HEADER = re.compile(r"^\[test-all\] source HEAD ([0-9a-f]{40}) changed-files (\d+) consumed-input-files (\d+) "
                    r"content-digest ([0-9a-f]+)\b")
UNCHANGED = re.compile(r"^\[test-all\] source unchanged during the run \(content-digest ([0-9a-f]+)\)$")
FINISHED = re.compile(r"^\[test-all\] finished \S+ exit (\d+)$")
OUTCOMES = ("passed", "optional_skipped", "required_skipped", "failed", "errors", "unaccounted", "duplicates")


def _fix_batch(commit):
    return ("rerun the full suite on exactly " + (commit or "<commit>") + ": with main checked out clean at it, "
            + _just("release", "--retest") + " (it runs the full test-all suite in a disposable clone "
            "and records the evidence)")


def _suite_module(checkout):
    """The TESTED commit's own runner module: its GROUPS, OPTIONAL_SKIPS and group map."""
    import importlib.util

    place = Path(checkout) / "v12" / "python" / "tools" / "parallel_test.py"
    spec = importlib.util.spec_from_file_location("baton_release_tested_parallel_test", place)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (OSError, SyntaxError) as failure:
        raise ReleaseRefusal(str(place) + " cannot be read (" + type(failure).__name__ + "); name the checkout "
                             "the suite ran in: " + _just("batch-evidence", _fill("<log>"), _fill("<checkout>")))
    return module


def _declared(tree, name):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            try:
                return tuple(ast.literal_eval(node.value))
            except ValueError:
                return None
    return None


def declared_groups(text):
    """The REQUIRED groups a commit's `tools/parallel_test.py` declares (read by
    `ast`): GROUPS without SELECTED_ONLY_GROUPS, which `test-all` does not run.
    A commit that declares no selected-only set requires every group."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    groups = _declared(tree, "GROUPS")
    if groups is None:
        return None
    selected_only = _declared(tree, "SELECTED_ONLY_GROUPS") or ()
    return tuple(name for name in groups if name not in selected_only)


def required_groups(module):
    """The same REQUIRED groups, from an imported runner module."""
    selected_only = tuple(getattr(module, "SELECTED_ONLY_GROUPS", ()))
    return [name for name in module.GROUPS if name not in selected_only]


def _module_of_id(module, test_id):
    if "(" in test_id and test_id.endswith(")"):
        test_id = test_id[test_id.index("(") + 1:-1] + ".x"
    return module.module_of(test_id)


def _source(path):
    held = _read_json(path, "source identity")
    return {"head": held.get("head"), "changed_count": held.get("changed_count"),
            "content_digest": held.get("content_digest"), "file": str(path), "sha256": _sha256(path)}


def _group_rows(module, ledger, optional):
    """Per group: collected/started/passed counts and every non-pass outcome, from the ledger's ids."""
    groups = {name: {"collected": 0, "started": 0, **{k: 0 for k in OUTCOMES}, "fixture_skips": 0,
                     "fixture_errors": 0} for name in required_groups(module)}

    def bucket(one):
        name = module.group_of(_module_of_id(module, one), module.GROUP_MODULES, module.GROUP_PACKAGES)
        return groups.setdefault(name, {"collected": 0, "started": 0, **{k: 0 for k in OUTCOMES},
                                        "fixture_skips": 0, "fixture_errors": 0})
    for one in ledger.get("collected", []):
        bucket(one)["collected"] += 1
    for one in ledger.get("executed", []):
        bucket(one)["started"] += 1
    for key in OUTCOMES:
        for one in ledger.get(key, []):
            bucket(one)[key] += 1
    for one in ledger.get("fixture_skipped", {}):
        if one not in optional:
            bucket(one)["fixture_skips"] += 1
    for one in ledger.get("fixture_errors", {}):
        bucket(one)["fixture_errors"] += 1
    for row in groups.values():
        row["passed_group"] = (row["collected"] > 0 and row["passed"] + row["optional_skipped"] == row["collected"]
                               and all(row[k] == 0 for k in ("required_skipped", "failed", "errors", "unaccounted",
                                                             "duplicates", "fixture_skips", "fixture_errors")))
    return groups


def record_evidence(log, checkout, *, base, stream, output=None, run=_run, now=_now):
    """Write <root>/evidence/<tree>.json from one `just test-all` run's log, ledger and source identity."""
    log, checkout = Path(log).resolve(), Path(checkout).resolve()
    stem = str(log)[:-4] if str(log).endswith(".log") else str(log)
    summary, before, after = Path(stem + ".summary.json"), Path(stem + ".source.json"), Path(stem + ".source-after.json")
    head = _git(checkout, "rev-parse", "HEAD", run=run)
    if not head:
        raise ReleaseRefusal(str(checkout) + " is not a Git checkout; name the checkout the suite ran in: "
                             + _just("batch-evidence", _fill("<log>"), _fill("<checkout>")))
    for place in (log, summary, before, after):
        if not place.is_file():
            raise ReleaseRefusal(str(place) + " is missing; it is written by a complete test-all run (" + _just("test-all", _fill("<log>")) + "). "
                                 + _fix_batch(head))
    text = log.read_text(errors="replace").splitlines()
    header = next((HEADER.match(line) for line in text if HEADER.match(line)), None)
    unchanged = next((UNCHANGED.match(line) for line in text if UNCHANGED.match(line)), None)
    finished = next((FINISHED.match(line) for line in reversed(text) if FINISHED.match(line)), None)
    if header is None:
        raise ReleaseRefusal(str(log) + " carries no `[test-all] source HEAD` identity header, so what it tested is "
                             "unknown; " + _fix_batch(head))
    ran = header.group(1)
    identity_before, identity_after = _source(before), _source(after)
    if (identity_before["head"], identity_before["changed_count"], identity_before["content_digest"]) \
            != (ran, int(header.group(2)), header.group(4)):
        raise ReleaseRefusal(str(before) + " does not agree with the identity header of " + str(log)
                             + "; they are not one run. " + _fix_batch(ran))
    if ran != head:
        raise ReleaseRefusal("the suite in " + str(log) + " ran on " + ran + " and " + str(checkout) + " is now at "
                             + head + "; evidence certifies what was tested, not where the checkout moved. Record "
                             "it with the checkout at " + ran + " (git -C " + shlex.quote(str(checkout))
                             + " checkout --detach " + ran + "), or " + _fix_batch(head))
    if identity_before["changed_count"] != 0:
        raise ReleaseRefusal(str(log) + " ran with " + str(identity_before["changed_count"]) + " changed files under "
                             "v12, so it tested no commit's tree; commit them in that disposable checkout and "
                             + _fix_batch(ran))
    if identity_after["head"] != ran or identity_after["content_digest"] != identity_before["content_digest"] \
            or unchanged is None or unchanged.group(1) != identity_before["content_digest"]:
        raise ReleaseRefusal("the source changed during the run in " + str(log) + " (before " + str(
            identity_before["content_digest"])[:16] + ", after " + str(identity_after["content_digest"])[:16]
                             + "); " + _fix_batch(ran))
    tree = _git(checkout, "rev-parse", ran + "^{tree}", run=run)
    ledger = _read_json(summary, "test-all ledger")
    module = _suite_module(checkout)
    optional = dict(module.OPTIONAL_SKIPS)
    groups = _group_rows(module, ledger, optional)
    outside = sorted(one for one, why in (ledger.get("optional_skipped") or {}).items()
                     if one not in optional and not str(why).startswith("not started: "))
    required = required_groups(module)
    green = (ledger.get("ok") is True and finished is not None and finished.group(1) == "0" and not outside
             and all(groups.get(g, {}).get("passed_group") for g in required))
    document = {"schema": EVIDENCE_SCHEMA, "tree": tree, "commit": ran, "checkout": str(checkout),
                "recorded_at": now().isoformat(timespec="seconds"),
                "log": {"file": str(log), "sha256": _sha256(log)},
                "summary": {"file": str(summary), "sha256": _sha256(summary)},
                "source_before": identity_before, "source_after": identity_after,
                "exit": int(finished.group(1)) if finished else None, "ledger_ok": ledger.get("ok") is True,
                "required_groups": required, "groups": groups,
                "optional_skips": {one: optional.get(one, why) for one, why
                                   in sorted((ledger.get("optional_skipped") or {}).items())},
                "skips_outside_optional": outside, "green": green}
    target = Path(output) if output else layout(base)["evidence"] / (tree + ".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_json(target, document)
    for group in required:
        row = groups.get(group) or {}
        print("%-15s %s collected %s started %s passed %s optional %s" % (
            group, "OK  " if row.get("passed_group") else "FAIL", row.get("collected"), row.get("started"),
            row.get("passed"), row.get("optional_skipped")), file=stream)
    print(("green" if green else "NOT green") + " test-all of " + ran[:12] + " (tree " + tree + ") recorded at "
          + str(target), file=stream)
    return target if green else None


def check_evidence(path, tree, commit=None, groups=None):
    """The evidence certifies exactly `tree`: a whole green test-all whose files are unchanged."""
    fix = _fix_batch(commit)
    if not Path(path).is_file():
        raise ReleaseRefusal("no test-all evidence is recorded for tree " + tree + " (" + str(path) + "); " + fix)
    held = _read_json(path, "batch evidence")
    if held.get("schema") != EVIDENCE_SCHEMA or held.get("tree") != tree:
        raise ReleaseRefusal(str(path) + " is not " + EVIDENCE_SCHEMA + " evidence for tree " + tree + "; " + fix)
    before, after = held.get("source_before") or {}, held.get("source_after") or {}
    if before.get("changed_count") != 0 or before.get("content_digest") != after.get("content_digest") \
            or before.get("head") != held.get("commit") or after.get("head") != held.get("commit"):
        raise ReleaseRefusal(str(path) + " does not record one clean, unchanged run of " + str(held.get("commit"))
                             + "; " + fix)
    if not held.get("green") or held.get("exit") != 0 or not held.get("ledger_ok") \
            or held.get("skips_outside_optional"):
        raise ReleaseRefusal(str(path) + " records a test-all that is not green (a failure, an error or a skip "
                             "outside OPTIONAL_SKIPS); " + fix)
    rows = held.get("groups") if type(held.get("groups")) is dict else {}
    for group in groups or held.get("required_groups") or ():
        if not (rows.get(group) or {}).get("passed_group"):
            raise ReleaseRefusal(str(path) + " does not record group " + group + " green; " + fix)
    for name in ("log", "summary", "source_before", "source_after"):
        entry = held.get(name) or {}
        place = entry.get("file")
        if not place or not Path(place).is_file() or _sha256(place) != entry.get("sha256"):
            raise ReleaseRefusal(str(path) + " names the " + name + " file " + str(place) + ", which is missing or "
                                 "changed since it was recorded; " + fix)
    return held


# -- `just release <version>` ----------------------------------------------------


def _deterministic_tar(members, target, mtime):
    """`members` ({archive name: path}, each a tree or a file) as a gzip tar: entries
    sorted by name, fixed mtimes, no owners."""
    entries = []
    for top, root in members.items():
        root = Path(root)
        entries.append((top, root))
        if root.is_dir() and not root.is_symlink():
            entries += [(top + "/" + p.relative_to(root).as_posix(), p) for p in root.rglob("*")]
    with open(target, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as packed, \
            tarfile.open(fileobj=packed, mode="w", format=tarfile.GNU_FORMAT) as archive:
        for name, place in sorted(entries, key=lambda entry: entry[0]):
            info = tarfile.TarInfo(name)
            info.mtime, info.uid, info.gid, info.uname, info.gname = mtime, 0, 0, "", ""
            mode = os.lstat(place).st_mode
            if place.is_symlink():
                info.type, info.linkname, info.mode = tarfile.SYMTYPE, os.readlink(place), 0o777
                archive.addfile(info)
            elif place.is_dir():
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                archive.addfile(info)
            else:
                info.mode = 0o755 if mode & 0o111 else 0o644
                info.size = place.stat().st_size
                with open(place, "rb") as reading:
                    archive.addfile(info, reading)


def _main_checks(repository, commit, run=_run):
    quoted = shlex.quote(str(repository))
    branch = _git(repository, "symbolic-ref", "--quiet", "--short", "HEAD", run=run)
    if branch != MAIN:
        raise ReleaseRefusal(str(repository) + " is on " + repr(branch) + ", not " + MAIN + "; a release is cut "
                             "from a clean " + MAIN + ": git -C " + quoted + " switch " + MAIN)
    changed = _git(repository, "status", "--porcelain", "--untracked-files=normal", run=run)
    if changed is None or changed:
        raise ReleaseRefusal(str(repository) + " has uncommitted or untracked changes on " + MAIN + "; commit or "
                             "remove them (git -C " + quoted + " status) and rerun the release")
    if run(["git", "-C", str(repository), "merge-base", "--is-ancestor", commit, MAIN], timeout=120).returncode != 0:
        raise ReleaseRefusal(commit + " is not on " + MAIN + "; merge it to " + MAIN + " first (git -C " + quoted
                             + " merge --ff-only " + commit + "), then rerun " + _just("release"))


def _tag_command(repository, version, commit):
    return ("git -C " + shlex.quote(str(repository)) + " tag -a v" + version + " " + commit
            + " -m " + shlex.quote("Baton " + version))


def _clone(repository, commit, into, log, run=_run):
    """A disposable clone of the repository with `commit` checked out THERE; the source is only read."""
    clone = Path(into) / "repo"
    for argv in (["git", "clone", "--quiet", "--no-hardlinks", "--no-checkout", str(repository), str(clone)],
                 ["git", "-C", str(clone), "checkout", "--quiet", "--detach", commit]):
        done = run(argv, log=log, timeout=1800)
        if done.returncode != 0:
            raise ReleaseRefusal("preparing a disposable clone failed (" + shlex.join(argv) + "): "
                                 + (done.stderr or done.stdout)[-800:] + "; see " + str(log)
                                 + ". Fix the cause and rerun the same command.")
    return clone


@_owner_umask
def certify(commit, tree, *, base, repository, stream, run=_run, retest=False, now=_now):
    """Green test-all evidence for exactly `tree`: reused when valid, else run in a disposable clone."""
    places = layout(base)
    groups = declared_groups(_git(repository, "show", commit + ":" + PARALLEL_TEST, run=run) or "")
    if not groups:
        raise ReleaseRefusal(commit[:8] + " declares no test GROUPS in " + PARALLEL_TEST + "; a release needs the "
                             "full suite. Release a commit that has it.")
    path = places["evidence"] / (tree + ".json")
    if path.is_file() and not retest:
        try:
            proof = check_evidence(path, tree, commit, groups)
            print("reusing  green test-all evidence " + str(path) + " for tree " + tree[:12]
                  + " (logs unchanged; `--retest` reruns it)", file=stream)
            return path, proof
        except ReleaseRefusal as stale:
            print("rerun    the recorded evidence does not certify this tree: " + str(stale)[:300], file=stream)
    runs = places["evidence"] / "runs" / (tree + "-" + _stamp(now()))
    runs.mkdir(parents=True, exist_ok=True)
    places["work"].mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="test-all-" + commit[:8] + "-", dir=places["work"]))
    try:
        clone = _clone(repository, commit, work, runs / "clone.log", run=run)
        log = runs / "test-all.log"
        print("testing  the full test-all suite on " + commit[:12] + " in a disposable clone; log " + str(log), file=stream)
        done = run(["just", "--justfile", str(clone / "v12" / "justfile"), "test-all", str(log)],
                   cwd=str(clone / "v12"), timeout=24 * 3600)
        if not log.is_file():
            raise ReleaseRefusal("test-all wrote no log (" + (done.stderr or done.stdout)[-600:].strip() + "); its "
                                 "prerequisites are in v12/python/TESTING.md section 2. Fix them and rerun the same "
                                 "release command.")
        recorded = record_evidence(log, clone, base=base, stream=stream, output=path, run=run, now=now)
        if recorded is None:
            raise ReleaseRefusal("the full test-all of " + commit[:12] + " is not green (see " + str(log) + " and "
                                 + str(path) + "); nothing was released. Fix it on main, commit, and rerun `" + _just("release") + "`.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return path, check_evidence(path, tree, commit, groups)


@_owner_umask
def release(*, base, repository, stream, run=_run, retest=False, images=True, now=_now):
    """`just release`: the clean main HEAD, tested in full, built, certified read-only, as the version its
    v12/python/VERSION names (07J, owner 2026-12-19 10:25: the version lives ONLY there; nothing is typed).

    In order: refuse unless `main` is checked out clean and committed; read and say the version; reuse or
    run a full `just test-all` of exactly that tree and record its evidence;
    build it (or reuse its staged build); package and checksum it into
    releases/<version>/; print the `git tag` command. Never tags or pushes.
    """
    repository = Path(repository)
    commit = _commit(repository, "HEAD", run=run)
    _main_checks(repository, commit, run=run)
    # 07J (owner 2026-12-19 10:25): the version is the released commit's VERSION file, and nothing else.
    version = _version_at(repository, commit, run=run)
    # 07J item 5 (owner 10:30): DISPLAY ONLY -- the newest release already in the root, never a check on the jump.
    existing = releases_in(base)
    print("releasing " + version + " from " + commit + (" (newest release: " + existing[-1][0] + ")" if existing
                                                        else " (first release)"), file=stream)
    tree = _git(repository, "rev-parse", commit + "^{tree}", run=run)
    places = layout(base)
    target = places["releases"] / version
    if os.path.lexists(target):
        held = _read_json(target / "MANIFEST.json", "release manifest")
        if held.get("commit") == commit:
            verify_sums(target)
            print("released " + version + " already, from " + commit + " at " + str(target), file=stream)
            print("tag it (owner): " + _tag_command(repository, version, commit), file=stream)
            return target
        raise ReleaseRefusal(version + " is already released from " + str(held.get("commit")) + "; a version is "
                             "cut once. Edit " + build_stamp.VERSION_FILE + " to the next version (" + SCHEME
                             + "; a re-cut bumps the patch), commit it on main, then run " + _just("release"))
    evidence_path, proof = certify(commit, tree, base=base, repository=repository, stream=stream, run=run,
                                   retest=retest, now=now)
    candidates = [i for i, r in staged_builds(base) if r.get("commit") == commit]
    build_id = None
    for candidate in candidates:
        try:
            record = verify_staged(places["staged"] / candidate)
        except ReleaseRefusal:
            continue
        stamp = (record.get("identity") or {}).get("build_stamp") or {}
        # A build from before 04T carries no worker-context, so a release cannot ship one: rebuild.
        # 07J: and it embeds this version, so the released executable prints it (a pre-07J build does not).
        if record.get("tree") == tree and stamp.get("commit") == commit and stamp.get("dirty") is False \
                and stamp.get("version") == version \
                and record.get("worker_context") is not None and record.get("docs") is not None:
            build_id = candidate
            print("reusing  staged build " + build_id, file=stream)
            break
    if build_id is None:
        build_id = build(commit, base=base, repository=repository, stream=stream, run=run, now=now,
                         images=images).name
        record = verify_staged(places["staged"] / build_id)
        if record.get("worker_context") is None:
            raise ReleaseRefusal("commit " + commit[:8] + " predates the worker-context (04T), so a release of it "
                                 "cannot ship worker images; release a commit that has " + CONTEXT_WRITER
                                 + ", or build this one with that commit's release tool")
    stamp = (record.get("identity") or {}).get("build_stamp") or {}
    if stamp.get("version") != version:
        raise ReleaseRefusal("staged build " + build_id + " embeds version " + repr(stamp.get("version")) + ", not "
                             + repr(version) + ", so its --version would not print the release; nothing was released. "
                             "Rebuild this commit with " + _just("build", _fill("<sha>")) + " and rerun "
                             + _just("release"))
    places["releases"].mkdir(parents=True, exist_ok=True)
    places["work"].mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="release-" + version + "-", dir=places["work"]))
    assembling = Path(tempfile.mkdtemp(prefix="." + version + ".partial-", dir=places["releases"]))
    try:
        distro = work / "distro"
        shutil.copytree(places["staged"] / build_id / "distro", distro, symlinks=True)
        release_label.write(distro, release_label.released(version, commit))
        runtime = instance.manifest(distro)
        archive = "baton-" + version + "-" + PLATFORM + ".tar.gz"
        staged = places["staged"] / build_id
        members = {"distro": distro, WORKER_CONTEXT: staged / WORKER_CONTEXT}
        if (staged / INSTALL).is_file():
            members[INSTALL] = staged / INSTALL
        if (staged / DOCS).is_dir():
            members[DOCS] = staged / DOCS
        # 04Z: certification refuses documentation that leaves the archive or names the source tree.
        _refuse_docs(staged, commit)
        _deterministic_tar(members, assembling / archive, int(record.get("commit_time") or 0))
        shutil.copyfile(evidence_path, assembling / "evidence.json")
        manifest = {
            "schema": MANIFEST_SCHEMA, "version": version, "commit": commit, "tree": tree, "platform": PLATFORM,
            "archive": archive, "archive_sha256": _sha256(assembling / archive),
            "staged_build": build_id,
            "runtime": {"files": runtime["files"], "digest": runtime["digest"]},
            "identity": {"release": version, "version": (record.get("identity") or {}).get("version"),
                         "build_stamp": stamp},
            "certifying_evidence": {
                "file": "evidence.json", "sha256": _sha256(assembling / "evidence.json"), "tree": proof["tree"],
                "recorded_at": proof.get("recorded_at"), "groups": {
                    g: proof["groups"][g] for g in proof["required_groups"]},
                "log": proof["log"], "summary": proof["summary"], "source_before": proof["source_before"],
                "source_after": proof["source_after"], "optional_skips": proof["optional_skips"]},
            "broker_contract_version": record.get("broker_contract_version"),
            "store_schema_versions": record.get("store_schema_versions"),
            "worker_images": record.get("worker_images"),
            "worker_context": dict(record["worker_context"], directory=WORKER_CONTEXT),
        }
        _write_json(assembling / "MANIFEST.json", manifest)
        _sums(assembling, [archive, "MANIFEST.json", "evidence.json"])
        _make_readonly(assembling)
        os.rename(assembling, target)
    except BaseException:
        if assembling.exists():
            for place in [assembling] + list(assembling.rglob("*")):
                if not place.is_symlink():
                    os.chmod(place, 0o755 if place.is_dir() else 0o644)
            shutil.rmtree(assembling, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _point_current(places["releases"])
    print("released " + version + " from " + commit + " (staged " + build_id + ") at " + str(target), file=stream)
    print("runtime  " + manifest["runtime"]["digest"][:16] + "; archive sha256 " + manifest["archive_sha256"][:16],
          file=stream)
    print("tag it (owner): " + _tag_command(repository, version, commit), file=stream)
    return target


def releases_in(base):
    """Certified versions, ascending, as (version, MANIFEST.json)."""
    found = []
    directory = layout(base)["releases"]
    if directory.is_dir():
        for place in directory.iterdir():
            if place.is_symlink() or version_key(place.name) is None:
                continue
            try:
                found.append((place.name, _read_json(place / "MANIFEST.json", "release manifest")))
            except ReleaseRefusal:
                continue
    return sorted(found, key=lambda item: version_key(item[0]))


def _point_current(directory):
    versions = [v for v, _ in releases_in(directory.parent)]
    if not versions:
        return
    link = directory / "current"
    if os.path.lexists(link) and not link.is_symlink():
        return
    temporary = directory / (".current-" + str(os.getpid()))
    if os.path.lexists(temporary):
        os.unlink(temporary)
    os.symlink(versions[-1], temporary)
    os.replace(temporary, link)


# -- `just deploy <instance> <version|staged-id>` -------------------------------


def store_versions(document):
    """Each store's recorded schema_version, read-only; None when it cannot be read."""
    places = instance.layout(document["destination"])
    held = {}
    for store in STORE_SOURCES:
        path = Path(places[store])
        value = None
        if path.is_file():
            try:
                connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)
                try:
                    row = connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                finally:
                    connection.close()
                value = int(row[0]) if row else None
            except (sqlite3.Error, ValueError, TypeError):
                value = None
        held[store] = value
    return held


def compatibility(stores, serves):
    """How a build serving `serves` relates to stores at `stores`.

    ("ok" | "converts" | "too-old", detail): "converts" needs a one-time
    converter, which no deploy runs (061); "too-old" cannot open the stores at all.
    """
    older, converts = [], []
    for store, version in sorted(stores.items()):
        wanted = (serves or {}).get(store)
        if version is None or wanted is None:
            continue
        steps = [(one, one + 1) for one in range(min(version, wanted), max(version, wanted))]
        in_place = bool(steps) and all(step in IN_PLACE_STEPS.get(store, ()) for step in steps)
        if version > wanted:
            older.append("%s is at schema %d, written by a newer runtime's %s, and this build serves %d" % (
                store, version, "in-place upgrade-runtime step" if in_place or store not in CONVERTERS
                else CONVERTERS[store], wanted))
        elif version < wanted and store in CONVERTERS and not in_place:
            converts.append("%s %d -> %d by %s" % (store, version, wanted, CONVERTERS[store]))
    if older:
        return "too-old", "; ".join(older)
    if converts:
        return "converts", "; ".join(converts)
    return "ok", ""


def _just(*words):
    """One source recipe as a command that runs from the repository root or any other directory: the v12
    justfile by absolute path (061 review r2, R3). Every `just` line this module prints is made here or by
    `_form`. ITS WORDS ARE THIS MODULE'S OWN (round 7, owner 2026-12-17): a literal or a word to fill in
    (`_fill`), never what the operator typed and never a value read from disk, so a printed command is the
    recipe's fixed form and no retry is rebuilt. tests/tools/test_deploy.py holds every call to that."""
    return instance_name.command(words)


def _form(recipe):
    """The fixed form of a recipe that takes a project (`instance_name.FORMS`)."""
    return instance_name.form(recipe)[1]


def _fill(text):
    """A word of a printed command that the operator replaces (`<version>`): printed bare. Only this module's own
    literals are ever one; whatever the operator typed is an operand and is printed quoted."""
    return instance_name.Blank(text)


def instances_root(environ=None):
    try:
        return Path(instance_name.instances_root(environ))
    except instance_name.Refusal as refusal:
        raise ReleaseRefusal(str(refusal)) from refusal


def select_instance(chosen, environ=None, *, verb="deploy"):
    """The validated selection of an instance: its instance.json, its project and the word that names it again.

    061: `tools.instance_name` owns the rule. `chosen` is a project name under the validated instances root and
    nothing else, never a path; its refusal says what is wrong and prints the fixed form of recipe `verb`."""
    try:
        return instance_name.select(chosen, verb, environ)
    except instance_name.Refusal as refusal:
        raise ReleaseRefusal(str(refusal)) from refusal


def resolve_instance(chosen, environ=None, **named):
    """The instance.json `chosen` selects (see `select_instance`)."""
    return Path(select_instance(chosen, environ, **named).place)


def _target(base, chosen):
    places = layout(base)
    if version_key(chosen) is not None and (places["releases"] / chosen / "MANIFEST.json").is_file():
        directory = places["releases"] / chosen
        verify_sums(directory)
        held = _read_json(directory / "MANIFEST.json", "release manifest")
        if held.get("schema") != MANIFEST_SCHEMA or held.get("version") != chosen \
                or _sha256(directory / held["archive"]) != held.get("archive_sha256"):
            raise ReleaseRefusal(str(directory) + " is not a consistent release; re-release it into a fresh root: "
                                 "BATON_RELEASE_ROOT=<fresh root> " + _just("release") + " with main at "
                                 + str(held.get("commit")))
        return {"kind": "release", "name": chosen, "directory": directory, "commit": held["commit"],
                "runtime": held["runtime"], "label": chosen, "serves": held.get("store_schema_versions"),
                "archive": directory / held["archive"]}
    directory = places["staged"] / chosen
    if not chosen.startswith(".") and "/" not in chosen and (directory / "BUILD.json").is_file():
        held = verify_staged(directory)
        return {"kind": "staged", "name": chosen, "directory": directory, "commit": held["commit"],
                "runtime": held["runtime"], "label": "staged " + chosen,
                "serves": held.get("store_schema_versions"), "distro": directory / "distro"}
    raise ReleaseRefusal("there is no release or staged build named " + repr(chosen) + " under " + str(base)
                         + "; list what exists with: " + _just("releases"))


def _unpack(target, into):
    """The target's runtime under `into`/distro, verified against its record."""
    distro = Path(into) / "distro"
    if target["kind"] == "release":
        with tarfile.open(target["archive"], "r:gz") as archive:
            for member in archive.getmembers():
                top = member.name.split("/")[0]
                if top not in ARCHIVED or (top == INSTALL and not (member.name == INSTALL and member.isfile())):
                    raise ReleaseRefusal(str(target["archive"]) + " carries " + member.name + " outside "
                                         + ", ".join(ARCHIVED) + "; "
                                         "re-release it into a fresh root: BATON_RELEASE_ROOT=<fresh root> "
                                         + _just("release") + " for version " + target["name"] + ", with main at " + target["commit"])
            archive.extractall(into, filter="data")
    else:
        shutil.copytree(target["distro"], distro, symlinks=True)
    held = instance.manifest(distro)
    if held["digest"] != target["runtime"]["digest"]:
        raise ReleaseRefusal("the unpacked runtime does not digest as " + target["name"] + " records; nothing was "
                             "stopped. Rebuild commit " + target["commit"] + " (" + _just("build", _fill("<sha>")) + ") and deploy again.")
    return distro


def _shown(argv):
    """A command line as an owner types it: `<placeholders>` left for them to fill, unquoted."""
    return re.sub(r"'(<[^'<>]*>[^' ]*)'", r"\1", shlex.join([str(a) for a in argv]))


def _by_hand(place, unpack, distro, context, build, rows, spoken_old, spoken_new):
    """04X: the exact commands of a worker-image runtime upgrade, numbered, as an owner runs them."""
    plan = "<plan.json>"
    common = ["--instance", str(place)]
    lines = (([unpack] if unpack else []) + build + [
        "write " + plan + ": " + json.dumps({"source": context, "workers": rows}, sort_keys=True),
        _shown(spoken_old(["stop", *common])),
        _shown(spoken_new([distro + "/" + COMMAND, "upgrade-runtime", *common, "--distro", distro,
                           "--worker-images", plan])),
        _form("start")])
    return " ".join("(" + str(n) + ") " + line for n, line in enumerate(lines, 1))


def _worker_plan(document, place, target, distro, coming, recorded, *, base, stream, run, retry, spoken, read_image=None):
    """04X: the `--worker-images` plan this deploy passes, or None when no worker's adapter or worker code changes.

    Before anything stops, the target build's own `provider_policy` (the one its
    worker-context installs into images) is asked, by the same probe that
    qualifies an image (`adapter_policy_upgrade.IMAGE_PROBE`), which adapter it
    realizes for each installed provider worker's stored selection. When any
    differs from the stored one, the target runtime builds its release's worker
    images (`pool install-images`) and every provider worker moves from its
    current pin to them at its same CLI build. 0AD: so does a worker whose
    image's Baton files are not the target's worker-context (a stale image,
    `installed_worker.stale`, read by `read_image`). A resumed upgrade passes the
    selection its intent recorded, unchanged.
    """
    from tools import adapter_policy_upgrade as policy, pool
    plan_place = Path(distro).parent / "worker-images-plan.json"
    if recorded is not None:
        held = recorded.get("workers")
        if not held:
            return None
        _write_json(plan_place, held["request"])
        return plan_place
    old_command = document["command"]
    status = shlex.join(spoken(document["identity"], [old_command, "status", "--instance", str(place)]))
    if not os.path.lexists(document["deployment"]):
        return None
    try:
        deployment = pool.read_configuration(document["deployment"])
        workers = policy.provider_workers(deployment)
    except (pool.PoolRefusal, KeyError, TypeError, AttributeError) as unreadable:
        raise ReleaseRefusal("this instance's worker deployment cannot be read (" + type(unreadable).__name__ + ": "
                             + str(unreadable)[:300] + "); nothing was stopped. See: " + status + " ; then " + retry)
    if not workers:
        return None
    context = Path(distro).parent / WORKER_CONTEXT
    if target["kind"] == "staged":
        context = target["directory"] / WORKER_CONTEXT
    if target["kind"] == "release":
        unpack, new_distro, new_context = ("tar -xzf " + shlex.quote(str(target["archive"])) + " -C <dir>",
                                           "<dir>/distro", "<dir>/" + WORKER_CONTEXT)
    else:
        unpack, new_distro, new_context = None, str(target["directory"] / "distro"), str(context)
    state = layout(base)["images"]

    def by_hand(build, rows, source=new_context):
        return _by_hand(place, unpack, new_distro, source, build, rows,
                        lambda argv: spoken(document["identity"], [old_command, *argv]),
                        lambda argv: spoken(coming, argv))

    def rows(image):
        return [dict(worker=w["worker_id"], from_image=w["deployment"]["image_digest"],
                     image=image(w["deployment"]["provider_contract"]["selection"]["provider"]),
                     cli_build=w["deployment"]["provider_contract"]["selection"]["cli_build"]) for w in workers]
    if not (context / "CONTEXT.json").is_file():
        commit = target["commit"]
        build = ["in <that checkout> of " + commit + ", in v12/: " + " && ".join(
            "docker build -f " + dockerfile + " --iidfile <" + provider + ".iid> ." for provider, dockerfile
            in WORKER_IMAGES)]
        raise ReleaseRefusal(
            target["label"] + " carries no " + WORKER_CONTEXT + " (commit " + commit[:8] + " predates 04T), so "
            "whether it realizes the stored adapters of " + ", ".join(w["worker_id"] for w in workers) + " cannot "
            "be checked before stopping; nothing was stopped. Deploy a build that carries one ("
            + _just("build", _fill("<sha>")) + " of a commit after 04T, then " + _form("deploy") + "), or "
            "upgrade by hand with that commit's worker images: "
            + by_hand(build, rows(lambda provider: "<image ID in " + provider + ".iid>"),
                      source="<that checkout>/v12"))
    root = context / "python" / "src" / "baton_v12"
    answers = {}

    def realize(operand):
        if operand in answers:
            return answers[operand]
        done = run([sys.executable, "-I", "-B", "-c", policy.probe(root), operand], timeout=600)
        if done.returncode != 0:
            raise ReleaseRefusal(
                target["label"] + "'s provider policy refuses a stored worker selection " + operand[:300] + " ("
                + (done.stderr or done.stdout)[-400:].strip() + "); nothing was stopped. Select a provider build "
                "it supports for that worker on the installed runtime (pool upgrade-image), then " + retry)
        answers[operand] = done.stdout.strip()
        return answers[operand]
    changed = policy.changed_adapters(deployment, realize)
    # 0AD (field defect 2026-12-24): AND WHAT EACH IMAGE CARRIES. A release changed worker code its images COPY with
    # every adapter unchanged, and the instances kept the previous release's images under the new host. Each worker image's Baton
    # files are judged against the target's worker-context (`installed_worker.stale`: release and team images
    # alike, by their files); a stale one is replaced exactly as a changed adapter is.
    from tools import installed_worker, worker_image_upgrade
    try:
        stale = installed_worker.stale(deployment, context, read=read_image)
    except installed_worker.Unreadable as failure:
        raise ReleaseRefusal(
            "a worker image cannot be read to compare its worker code with " + target["label"] + "'s ("
            + str(failure)[:300] + "); nothing was stopped. Restore that image, or switch its worker to a current "
            "one (pool upgrade-image), then " + retry) from failure
    moved = changed + [row["worker_id"] for row in stale if row["worker_id"] not in changed]
    if not moved:
        print("adapters unchanged for every worker under " + target["label"]
              + "; every worker image carries its worker code", file=stream)
        return None
    if changed:
        print("adapters change under " + target["label"] + " for " + ", ".join(changed), file=stream)
    if stale:
        print("stale worker images under " + target["label"] + ": " + worker_image_upgrade.stale_named(stale),
              file=stream)
    print("building " + target["label"] + "'s worker images for " + ", ".join(moved) + "; every provider worker ("
          + ", ".join(w["worker_id"] for w in workers) + ") moves to them, a worker on a team image too (rebuild "
          "that image on the new reference and switch back with pool upgrade-image)", file=stream)
    identity = worker_image_context.digest(context / "CONTEXT.json")
    state = state / identity[:16]
    install = [str(Path(distro) / COMMAND), "pool", worker_image_install.VERB, "--request-id", "<new-uuid>",
               "--state", str(state), "--context", str(context)]
    shown = _shown([new_distro + "/" + COMMAND, *install[1:-1], new_context])
    import uuid
    install[install.index("<new-uuid>")] = "deploy-" + str(uuid.uuid4())
    done = run(install, env=_distro_env(), timeout=7200)
    if done.stdout:
        stream.write(done.stdout)
    try:
        record = worker_image_install.read(state / worker_image_install.RECORD) if done.returncode == 0 else None
        if record is None:
            raise worker_image_install.InstallRefusal((done.stderr or done.stdout)[-600:].strip())
        selected = policy.plan(deployment, record, context)
    except (worker_image_install.InstallRefusal, policy.UpgradeRefusal) as failure:
        raise ReleaseRefusal(
            "building " + target["label"] + "'s worker images for " + ", ".join(moved) + " failed (" + str(failure)
            + "); nothing was stopped. Its build logs are " + str(state) + "/<provider>.log. Retry with "
            + retry + ", or upgrade by hand: " + by_hand([shown], rows(
                lambda provider: "<" + provider + " digest in " + str(state / worker_image_install.RECORD) + ">")))
    # BEFORE ANY STOP, the same per-image qualification `prepare` makes after
    # it: a missing (pruned) image, another installed tree, another CLI build
    # or another in-image adapter refuses here, with the stack still serving.
    try:
        policy.qualify_plan(deployment, selected, {w["worker_id"]: realize(policy.probe_operand(w)) for w in workers})
    except (policy.UpgradeRefusal, pool.PoolRefusal, installed_worker.Unreadable, OSError, ValueError) as failure:
        raise ReleaseRefusal(
            "the worker images built for " + target["label"] + " do not qualify (" + str(failure)[:600]
            + "); nothing was stopped. Rebuild them in a fresh state directory and retry: move "
            + shlex.quote(str(state)) + " aside (mv " + shlex.quote(str(state)) + " " + shlex.quote(str(state) + ".refused")
            + ") and rerun " + retry + ", or upgrade by hand: " + by_hand([shown], rows(
                lambda provider: "<" + provider + " digest in " + str(state / worker_image_install.RECORD) + ">")))
    _write_json(plan_place, selected)
    print("worker images " + ", ".join(sorted({r["image"][:19] for r in selected["workers"]}))
          + " for " + str(len(selected["workers"])) + " workers", file=stream)
    return plan_place


def deploy(chosen_instance, chosen, *, base, stream, run=_run, environ=None, read_image=None):
    """Replace one instance's runtime with a release or staged build. `read_image` reads one worker image's Baton
    files (`installed_worker.installed` from the engine by default)."""
    # 061 round 7 (owner 2026-12-17): EVERY COMMAND BELOW IS THE RECIPE'S FIXED FORM, its words left to fill in.
    # Nothing the operator typed is put back into one, so there is no retry to get wrong.
    place = Path(select_instance(chosen_instance, environ, verb="deploy").place)
    document = instance.read(place)
    retry = _form("deploy")
    target = _target(base, chosen)
    channel = instance.channel(document)
    if target["kind"] == "staged" and channel == "release":
        raise ReleaseRefusal(str(place) + " is a release-channel instance and " + chosen + " is a staged build. "
                             "Certify it first and deploy the version: with main at " + target["commit"]
                             + ", " + _just("release") + " && " + _form("deploy"))
    from tools import bootstrap, cli_renames, runtime_upgrade

    # 01L S6d: AN INTERRUPTED UPGRADE IS FINISHED, NOT STATUS-READ. A runtime
    # swapped in before the selector was republished leaves the stack stopped,
    # `runtime-upgrade.json` behind and a selector `status` refuses to verify;
    # so a rerun resumes that recorded upgrade from the runtime it records,
    # and any other target is refused naming the exact command that finishes it.
    intent_place = Path(document["destination"]) / runtime_upgrade.INTENT
    resuming = intent_place.exists()
    recorded = None
    if resuming:
        try:
            recorded = json.loads(intent_place.read_text())
            to = recorded["to"]["runtime"]["digest"]
            if type(to) is not str:
                raise TypeError("the recorded target digest is not text")
            if recorded.get("workers") is not None and type(recorded["workers"].get("request")) is not dict:
                raise TypeError("the recorded worker image selection is not one object")
        except (OSError, ValueError, TypeError, KeyError) as unreadable:
            raise ReleaseRefusal(
                str(intent_place) + " is not a runtime upgrade intent this deploy can read ("
                + type(unreadable).__name__ + ": " + str(unreadable) + "); nothing was stopped or changed. "
                "If an upgrade was interrupted, finish it with the runtime that wrote it: "
                + shlex.join(["<distro>/" + COMMAND, "instance", "upgrade-runtime", "--instance", str(place),
                              "--distro", "<distro>"])
                + "; if none was, move the file aside (mv " + shlex.quote(str(intent_place)) + " "
                + shlex.quote(str(intent_place) + ".unreadable") + ") and rerun " + retry) from unreadable
        if to != target["runtime"]["digest"]:
            raise ReleaseRefusal(
                str(intent_place) + " records an interrupted runtime upgrade to runtime " + to[:16] + ", and "
                + chosen + " is runtime " + target["runtime"]["digest"][:16] + "; nothing was stopped or changed. "
                "Finish the recorded one first, with the version or staged build of that runtime: "
                + _form("deploy")
                + ", or run that runtime's own "
                + shlex.join(["<distro>/" + COMMAND, "instance", "upgrade-runtime", "--instance", str(place),
                              "--distro", "<distro>"]) + " and then " + _form("start"))
        print("resuming the runtime upgrade recorded at " + str(intent_place)
              + "; the stack stays stopped until it is finished", file=stream)
    elif document["runtime"]["digest"] == target["runtime"]["digest"]:
        print("unchanged " + str(place.parent) + " already runs " + target["label"], file=stream)
        return 0
    stores = store_versions(document)
    verdict, detail = compatibility(stores, target["serves"])
    if verdict == "too-old":
        newer = [v for v, m in releases_in(base) if compatibility(stores, m.get("store_schema_versions"))[0] != "too-old"]
        fix = ("deploy a version that serves them, which " + newer[-1] + " does: " + _form("deploy")
               if newer else "deploy a build of a newer commit: " + _just("build", _fill("<sha>")) + " && "
               + _form("deploy"))
        raise ReleaseRefusal(chosen + " is older than this instance's stores (" + detail + "); no converter "
                             "goes back. Nothing was stopped; " + fix)
    if verdict == "converts":
        # 061 (owner ruling 2026-12-17): NO UPGRADE IN PLACE CROSSES A STORE CONVERSION, and none is offered. This
        # used to print the new runtime's `upgrade`, which never reached its snapshot (review r3).
        raise ReleaseRefusal(chosen + " needs a one-time store conversion (" + detail + "), and no upgrade in place "
                             "crosses one (owner ruling 2026-12-17). Nothing was stopped or changed. This instance's "
                             "Jobs move to a fresh instance of " + chosen + " by `job export` and `job load` (INSTALL.md, "
                             "\"Move to a later release\"); otherwise it stays on a version that serves its "
                             "stores. Those are marked deployable in: " + _just("releases"))
    old_command = document["command"]
    common = ["--instance", str(place)]

    # 01L S6e: EACH RUNTIME IS ADDRESSED IN THE SPELLING IT SERVES. The
    # installed one by the identity the selector recorded for exactly these
    # runtime bytes; the target by asking it, before anything stops.
    def spoken(identity, argv):
        return [argv[0], *cli_renames.spoken_by(identity, argv[1:])]
    # A resumed upgrade has already found the stack settled and stopped it;
    # `runtime_upgrade` rechecks both under its own lock.
    done = run([old_command, "status", *common, "--json"], env=_distro_env(), timeout=600) if not resuming else None
    try:
        status = None if resuming or done.returncode != 0 else json.loads(done.stdout)
    except ValueError:
        status = None
    if status is None and not resuming:
        raise ReleaseRefusal("this instance's own status read failed, so whether anything is executing is unknown; "
                             "nothing was stopped. See: " + shlex.join([old_command, "status", *common])
                             + " ; then " + retry + ". " + (done.stderr or "")[-400:])
    executing = runtime_upgrade.unresolved(status) if not resuming else []
    if executing:
        raise ReleaseRefusal("not settled: " + "; ".join(executing[:8]) + ". A runtime is replaced only while "
                             "nothing is executing; nothing was stopped. Drain admissions and let the attempts "
                             "end: " + shlex.join(spoken(document["identity"], [old_command, "manager", "drain-admissions",
                                                   *common, "--operation-id", "deploy-" + chosen, "--reason",
                                                   "deploy " + chosen])) + " ; then " + retry)
    layout(base)["work"].mkdir(parents=True, exist_ok=True)
    unpacked = Path(tempfile.mkdtemp(prefix="deploy-", dir=layout(base)["work"]))
    try:
        distro = _unpack(target, unpacked)
        print("verified " + target["name"] + " runtime " + target["runtime"]["digest"][:16], file=stream)
        coming = _identity(distro / COMMAND, run=run)
        # 04X: BEFORE ANYTHING STOPS, a changed worker adapter selects the
        # release's own worker images, passed to upgrade-runtime as its plan.
        plan = _worker_plan(document, place, target, distro, coming, recorded, base=base, stream=stream, run=run,
                            retry=retry, spoken=spoken, read_image=read_image)
        images = ["--worker-images", str(plan)] if plan is not None else []
        steps = ((() if resuming else (("stop", spoken(document["identity"], [old_command, "stop", *common])),))
                 + (("upgrade-runtime", spoken(coming, [str(distro / COMMAND), "upgrade-runtime", *common,
                                                     "--distro", str(distro), *images])),
                 ("start", spoken(coming, [old_command, "start", *common]))))
        for name, argv in steps:
            done = run(argv, env=_distro_env(), timeout=1800)
            if done.stdout:
                stream.write(done.stdout)
            if done.returncode != 0:
                after = retry + " after the stop succeeds"
                if name == "upgrade-runtime":
                    # The old runtime is still the installed one unless the
                    # upgrade got past its swap; start whatever is installed.
                    restarted = run(spoken(instance.read(place)["identity"], [old_command, "start", *common]),
                                    env=_distro_env(), timeout=1800)
                    archive = target.get("archive") or target.get("distro")
                    unpack = ("tar -xzf " + shlex.quote(str(archive)) + " -C <dir> && " if target["kind"] == "release"
                              else "cp -a " + shlex.quote(str(archive)) + " <dir>/distro && ")
                    by_hand = (unpack + _shown(spoken(instance.read(place)["identity"], [old_command, "stop", *common]))
                               + " && " + _shown(spoken(coming, ["<dir>/distro/" + COMMAND, "upgrade-runtime", *common,
                                                                 "--distro", "<dir>/distro",
                                                                 *(["--worker-images", "<plan.json>"] if images else [])])))
                    if images:
                        by_hand += (" with <plan.json> holding this deploy's selection: "
                                    + json.dumps(json.loads(Path(plan).read_text()), sort_keys=True))
                    if "adapter is not this build's selected realization" in (done.stderr or "") + (done.stdout or ""):
                        by_hand += (" with --worker-images <plan.json> selecting the target's worker images for every "
                                    "provider worker (pool install-images from its worker-context, then the plan "
                                    "{source, workers: [{worker, from_image, image, cli_build}]})")
                    after = ("the installed runtime was started again. The cause is above; "
                             "to run the failing step by hand and read it in full: " + by_hand + " ; then `" + _form("start") + "`. Or, once it is resolved, rerun " + retry
                             if restarted.returncode == 0 else
                             "restarting the installed runtime also failed (" + (restarted.stderr or "")[-300:].strip()
                             + "); the stack is stopped. " + retry + " resumes a recorded upgrade, or start it: "
                             + _form("start"))
                elif name == "start":
                    after = ("the new runtime is installed and the stack is stopped; start it with "
                             + _form("start") + " or rerun " + retry)
                raise ReleaseRefusal(name + " failed (" + (done.stderr or done.stdout)[-600:].strip() + "); " + after)
            print(name + " done", file=stream)
    finally:
        shutil.rmtree(unpacked, ignore_errors=True)
    installed = instance.read(place)
    said = _identity(installed["command"], run=run)
    stamp = said.get("build_stamp") or {}
    if installed["runtime"]["digest"] != target["runtime"]["digest"] or said.get("release") != target["label"] \
            or stamp.get("commit") != target["commit"]:
        raise ReleaseRefusal("after deploy the instance reports release " + repr(said.get("release")) + ", commit "
                             + str(stamp.get("commit")) + " and runtime " + installed["runtime"]["digest"][:16]
                             + "; expected " + target["label"] + ", " + target["commit"] + ", "
                             + target["runtime"]["digest"][:16] + ". Deploy again, or roll back by deploying the previous version: " + retry)
    # AND THE DEPLOYED JUSTFILE DRIVES THE RUNTIME NOW INSTALLED, whichever
    # way this deploy went (a rollback to a runtime older than 01L S6e too).
    bootstrap.rewrite_justfile(instance.layout(installed["destination"]), said, stream)
    print("deployed " + target["label"] + " (" + target["commit"][:8] + ") to " + str(place.parent), file=stream)
    return 0


def set_channel(chosen_instance, channel, *, stream, environ=None):
    # 061: THE PROJECT NAME IS CHECKED FIRST, whatever else is wrong with the request.
    place = Path(select_instance(chosen_instance, environ, verb="channel").place)
    if channel not in instance.CHANNELS:
        raise ReleaseRefusal(repr(channel) + " is not a channel; use one of " + ", ".join(instance.CHANNELS) + ": " + _form("channel"))
    document = instance.read(place)
    if document.get("channel") != channel:
        instance.publish(place, dict(document, channel=channel))
    print(str(place) + " channel " + channel, file=stream)
    return 0


# -- `just releases` -------------------------------------------------------------


def instances_in(environ=None):
    """(name, instance.json, the directory it is kept at, its project or None) of each installation. 061: found
    by `tools.instance_name`'s one walk, so the listing follows no retired link either. The name is the project,
    or for an installation no project names yet the directory it is kept at."""
    return _instances_under(instances_root(environ))


def _instances_under(root):
    return [(project or directory, Path(place), directory, project)
            for project, place, directory in instance_name.installations(str(root))]


def listing(*, base, environ=None):
    versions = releases_in(base)
    staged = staged_builds(base)
    runtimes = {m["runtime"]["digest"]: v for v, m in versions}
    runtimes.update({r["runtime"]["digest"]: "staged " + i for i, r in staged if type(r.get("runtime")) is dict})
    instances = []
    homes = instances_root(environ)                  # 061 N1: resolved and validated once; every path below is built on it
    for name, place, directory, project in _instances_under(homes):
        try:
            document = instance.read(place)
        except instance.InstanceRefusal as refusal:
            instances.append({"name": name, "project": project, "directory": directory, "instance": str(place),
                              "error": str(refusal)})
            continue
        stores = store_versions(document)
        stamp = (document.get("identity") or {}).get("build_stamp") or {}
        instances.append({
            "name": name, "project": project, "directory": directory, "instance": str(place),
            "channel": instance.channel(document),
            "runs": runtimes.get(document["runtime"]["digest"]) or "dev build " + str(stamp.get("commit"))[:8],
            "stores": stores,
            "compatibility": {v: compatibility(stores, m.get("store_schema_versions"))[0] for v, m in versions}})
    return {"root": str(base),
            "instances_root": str(homes),
            "releases": [{"version": v, "commit": m.get("commit"), "tree": m.get("tree"),
                          "broker_contract_version": m.get("broker_contract_version"),
                          "store_schema_versions": m.get("store_schema_versions")} for v, m in versions],
            "staged": [{"id": i, "commit": r.get("commit"), "built_at": r.get("built_at"),
                        "store_schema_versions": r.get("store_schema_versions")} for i, r in staged],
            "current": os.readlink(layout(base)["releases"] / "current")
            if (layout(base)["releases"] / "current").is_symlink() else None,
            "instances": instances,
            # 061: every retired instance link still on disk. No recipe follows one.
            "retired_links": instance_name.retired_links(str(homes))}


def show(found, stream):
    print("release root " + found["root"] + (" (current -> " + found["current"] + ")" if found["current"] else ""),
          file=stream)
    print("RELEASES", file=stream)
    for row in found["releases"] or [{"version": "(none)"}]:
        print("  %-16s %s  broker contract %s  stores %s" % (
            row["version"], str(row.get("commit"))[:8], row.get("broker_contract_version"),
            json.dumps(row.get("store_schema_versions"), sort_keys=True)), file=stream)
    print("STAGED", file=stream)
    for row in found["staged"][:10] or [{"id": "(none)"}]:
        print("  " + row["id"], file=stream)
    print("INSTANCES", file=stream)
    for row in found["instances"] or [{"name": "(none)"}]:
        kept = " (kept at " + row["directory"] + ")" if row.get("directory") not in (None, row["name"]) else ""
        if "error" in row:
            print("  %s%s  unreadable: %s" % (row["name"], kept, row["error"][:200]), file=stream)
            continue
        if "runs" not in row:
            print("  " + row["name"], file=stream)
            continue
        print("  %s%s  channel %s  runs %s  stores %s" % (
            row["name"], kept, row["channel"], row["runs"],
            json.dumps(row["stores"], sort_keys=True)), file=stream)
        for version, verdict in row["compatibility"].items():
            print("      %-16s %s" % (version, {"ok": "deployable", "converts": "needs a store conversion (not in place)",
                                               "too-old": "older than its stores"}[verdict]), file=stream)
        if row.get("project") is None:
            # 061: a directory under any other name is not a name any recipe takes, and that is what is said.
            print("      " + ": ".join(part for part in instance_name.unnamed(row["directory"], found["instances_root"]) if part),
                  file=stream)
    for link in found.get("retired_links") or ():
        # 061 review r2: REMOVED ONLY AFTER A SEARCH THAT RAN AND FOUND NOTHING. `a || rm` also removed the
        # link when the search itself failed, with its users unknown.
        print("  retired: " + link + " is followed by no recipe (061): instances are named by project and upgraded in "
              "place.\n    this lists the running processes that still name it, and removes it only when the search "
              "ran and found none:\n      " + instance_name.removal(link), file=stream)


# -- command line ----------------------------------------------------------------


TYPED = ("the version comes from v12/python/VERSION; edit it and commit, then run ")


def _release_usage(message):
    """07J: a `release` command line the parser cannot read (e.g. `-1.0.0`, read as an option) refuses with the
    runnable fix rather than bare usage."""
    raise ReleaseRefusal("the release command line was not understood (" + message + "); " + TYPED + _just("release"))


def main(argv=None, *, stream=sys.stdout, run=_run, environ=None):
    parser = argparse.ArgumentParser(prog="release", description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("--root", default=None, help="release root; default $" + ROOT_ENV + " or ~/opt/baton")
    verbs = parser.add_subparsers(dest="verb", required=True)
    making = verbs.add_parser("build", allow_abbrev=False)
    making.add_argument("sha")
    making.add_argument("--repository", default=None)
    making.add_argument("--no-images", action="store_true", help="skip the worker image builds")
    certifying = verbs.add_parser("release", allow_abbrev=False)
    certifying.error = _release_usage
    # An unknown flag after `release` is reported by the top-level parser; it refuses the same way.
    words = list(sys.argv[1:] if argv is None else argv)
    if "release" in words:
        parser.error = _release_usage
    # 07J: NO version operand. A leading non-flag word is collected only to be refused (`TYPED`).
    certifying.add_argument("typed", nargs="*", help=argparse.SUPPRESS)
    certifying.add_argument("--repository", default=None)
    certifying.add_argument("--retest", action="store_true", help="rerun test-all even if green evidence exists")
    certifying.add_argument("--no-images", action="store_true", help="skip the worker image builds")
    deploying = verbs.add_parser("deploy", allow_abbrev=False)
    deploying.add_argument("instance")
    deploying.add_argument("target")
    channelling = verbs.add_parser("channel", allow_abbrev=False)
    channelling.add_argument("instance")
    channelling.add_argument("channel")
    recording = verbs.add_parser("evidence", allow_abbrev=False)
    recording.add_argument("log", help="the log of a full test-all run; its ledger and source identity sit beside it")
    recording.add_argument("checkout")
    recording.add_argument("--output", default=None)
    listing_ = verbs.add_parser("releases", allow_abbrev=False)
    listing_.add_argument("--json", action="store_true")
    for naming in (making, certifying, deploying, channelling, recording, listing_):
        # 061 round 6b: the recipe passes where the operator typed the command, and a relative release root is
        # resolved there, once.
        naming.add_argument("--where", default=None, help="the directory the command was typed in")
    try:
        taken = parser.parse_args(argv)
    except ReleaseRefusal as refusal:
        print("refused: " + str(refusal), file=sys.stderr)
        return 2
    base = root(taken.root, environ, taken.where)
    from tools import build_stamp

    def repository():
        found = taken.repository or build_stamp.checkout()
        if not found:
            raise ReleaseRefusal("no repository containing v12/justfile was found; name it with --repository")
        # 06I: a relative --repository is resolved once, against where the command was typed (--where), by its real
        # path, so `link/..` cannot name another repository.
        return Path(os.path.realpath(os.path.join(taken.where or os.getcwd(), found)))
    try:
        if taken.verb == "build":
            build(taken.sha, base=base, repository=repository(), stream=stream, run=run, images=not taken.no_images)
        elif taken.verb == "release":
            if taken.typed:
                raise ReleaseRefusal(repr(" ".join(taken.typed)) + " was typed, but " + TYPED + _just("release"))
            release(base=base, repository=repository(), stream=stream, run=run,
                    retest=taken.retest, images=not taken.no_images)
        elif taken.verb == "deploy":
            deploy(taken.instance, taken.target, base=base, stream=stream, run=run, environ=environ)
        elif taken.verb == "evidence":
            if record_evidence(taken.log, taken.checkout, base=base, stream=stream, output=taken.output,
                               run=run) is None:
                return 1
        elif taken.verb == "releases":
            found = listing(base=base, environ=environ)
            if taken.json:
                print(json.dumps(found, indent=1, sort_keys=True), file=stream)
            else:
                show(found, stream)
        elif taken.verb == "channel":
            set_channel(taken.instance, taken.channel, stream=stream, environ=environ)
    except (ReleaseRefusal, instance.InstanceRefusal) as refusal:
        print("refused: " + str(refusal), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main())
