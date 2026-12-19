"""Trusted read-only Git proof adapter for ordinary owner dispositions.

The composition supplies this capability, never an owner-supplied proof document.
Only a single-parent application is supported; merges refuse without a receipt.
One owner commit may land several reviewed candidates at once (04D): every path
this candidate touched must end in the reviewed result, other paths the commit
changed are listed in the receipt as other content, and a reviewed change that
was lost or altered refuses naming the path and the fix.
"""
import difflib
import hashlib
import os
import re
import subprocess

from ..contracts import ContractRefusal, digest
from ..worker_manager import review_cycles

_OBJECT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _git(repository, *argv):
    """One read-only Git read of LITERAL objects (M386429).

    Replacement refs (`refs/replace/*`) would let a repository report another
    commit's tree for an existing commit, so an immutable receipt is read with
    replacement disabled twice over: the `--no-replace-objects` option and
    `GIT_NO_REPLACE_OBJECTS`. Every inherited `GIT_*` variable is dropped first,
    so no ambient directory, index or object-store override reaches the read.

    07C: built and run by host_git with the repository's KIND named (`_argv`);
    a repository that is not that kind answers None, never another repository.
    """
    from .. import host_git
    try:
        done = host_git.run(_argv(repository, "--no-replace-objects", *argv), extra=host_git.READ,
                            capture_output=True, timeout=60)
    except host_git.Refused:
        return None
    return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else None


class _Line(str):
    """07C: Baton's line repository (a worktree repository Baton made). Every
    other repository here is the owner's target, which may be bare."""


def _argv(repository, *argv):
    from .. import host_git
    return (host_git.worktree if type(repository) is _Line else host_git.owner)(repository, *argv)


def target_commit(repository, commit):
    """The full commit and tree of an EXISTING target commit, read-only, or a refusal."""
    if not isinstance(repository, str) or not os.path.isabs(repository):
        _refuse("the target repository is an absolute path")
    if type(commit) is not str or not re.fullmatch(r"[0-9a-f]{7,64}", commit):
        _refuse("the target commit is a hexadecimal commit name")
    full = _git(repository, "rev-parse", "--verify", "--quiet", commit + "^{commit}")
    if not full or not _OBJECT.fullmatch(full):
        _refuse(f"commit {commit} does not exist in the target repository {repository}")
    tree = _git(repository, "rev-parse", "--verify", "--quiet", full + "^{tree}")
    if not tree or not _OBJECT.fullmatch(tree):
        _refuse(f"the tree of commit {full} cannot be read in {repository}")
    return {"commit": full, "tree": tree}


class GitProofAdapter:
    name = "git-ordinary-integration/1"

    def __init__(self, control, *, repository=None):
        self.control = control
        self.repository = repository

    def prove(self, verdict, target):
        if set(target) == {"commit", "tree"}:
            held = target_commit(self.repository, target["commit"])
            if held != target or held["tree"] != verdict["tree_object"]:
                _refuse("this form records exact-tree integrations only")
            return {"adapter": self.name, "verdict_id": verdict["verdict_id"],
                    "candidate": verdict["head_object"], "target": dict(target),
                    "evidence": {"method": "exact-tree", "repository": os.path.realpath(self.repository)}}
        if set(target) != {"repository", "reference", "revision"}:
            _refuse("Git target selects repository, reference and revision; proof is not an operand")
        repository, reference = target["repository"], target["reference"]
        held = target_commit(repository, target["revision"])
        if not isinstance(reference, str) or not reference.startswith("refs/heads/") or _git(repository, "check-ref-format", reference) is None:
            _refuse("the selected target reference is a full branch reference")
        # 059 (rc.7 field evidence): the branch LISTS the revision when the
        # revision is reachable from its tip, read in the target repository
        # itself; an owner's main moves on after the landing commit, and
        # requiring the tip refused a candidate main does contain.
        listed = _git(repository, "rev-parse", "--verify", reference)
        if not listed or _git(repository, "merge-base", "--is-ancestor", held["commit"], listed) is None:
            _refuse("the selected target reference " + reference + " in " + repository + " does not list the target revision "
                    + held["commit"] + "; name a commit on that branch")
        eligible = review_cycles.integration_checkpoint(self.control, verdict["line_id"])
        if eligible is None or any(eligible[key] != verdict[key] for key in ("line_id", "checkpoint_id", "verdict_id")):
            _refuse("retained evidence does not bind the current accepted verdict")
        evidence = eligible["evidence"]
        if any(evidence[key] != verdict[field] for key, field in (("base", "base_object"), ("head", "head_object"), ("tree", "tree_object"))):
            _refuse("retained evidence differs from the accepted candidate")
        line = review_cycles.line_of(self.control, verdict["line_id"])
        source = _Line(review_cycles.line_git(line["line_path"]))
        from ..checkpoint_profiles import GIT_PROFILE
        if evidence["profile"] != GIT_PROFILE:
            _refuse("the Git adapter requires retained Git evidence")
        if _git(source, "rev-parse", "--verify", evidence["reference"]) != evidence["head"]:
            # 07H: the candidate's bytes are gone; the command names the owner's completion as the exit.
            refusal = ContractRefusal("refused", "precondition", "the retained candidate reference is unavailable or changed")
            refusal.candidate_missing = True
            raise refusal
        base = target_commit(source, evidence["base"])
        candidate = target_commit(source, evidence["head"])
        if candidate["tree"] != evidence["tree"]:
            _refuse("the retained candidate tree differs")
        if _git(source, "merge-base", "--is-ancestor", base["commit"], candidate["commit"]) is None:
            _refuse("the reviewed candidate does not descend from its base")
        before, after = _content(source, base["commit"]), _content(source, candidate["commit"])
        touched = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
        if touched != evidence["paths"] or digest(touched) != evidence["path_set_digest"]:
            _refuse("the retained reviewed path set differs")
        if held["commit"] == candidate["commit"]:
            return {"adapter": self.name, "verdict_id": verdict["verdict_id"],
                    "candidate": candidate["commit"], "target": dict(target),
                    "evidence": {"method": "exact-tree", "base": base["commit"], "candidate_tree": candidate["tree"],
                                 "target_tree": held["tree"], "checkpoint_digest": eligible["checkpoint_digest"]}}
        actual = _content(repository, held["commit"])
        # Even an exact candidate tree could have dropped intervening edits.
        # Native proof always reconstructs from the immediate target parent.
        parents = _parents(repository, held["commit"])
        if len(parents) != 1:
            _refuse("advanced integration requires one unambiguous target parent")
        parent = parents[0]
        _linear_base(repository, parent, base["commit"])
        prior = _content(repository, parent)
        merged = []
        for path in touched:
            if prior.get(path) != before.get(path):
                # Intervening history reached this path: only the strict
                # reconstruction of the reviewed delta over the parent is
                # accepted (owner correction 2026-12-01), never a same-commit merge.
                if actual.get(path) != _disjoint_text(source, repository, before.get(path), after.get(path), prior.get(path), path):
                    _refuse(f"reviewed path {path} does not end in the reviewed delta applied over the target parent; "
                            f"commit the accepted candidate's reviewed change for {path} in its own commit on the selected branch and record that revision")
                continue
            if actual.get(path) == after.get(path):
                continue
            if path not in after:
                _refuse(f"the accepted candidate deletes {path} but the target commit still carries it; "
                        f"commit the reviewed deletion of {path} on the selected branch and record that revision")
            if path not in actual:
                _refuse(f"reviewed path {path} is missing from the target commit; "
                        f"commit the accepted candidate's content for {path} on the selected branch and record that revision")
            if path not in before:
                _refuse(f"the accepted candidate adds {path} and the target commit altered its content; "
                        f"commit the accepted candidate's exact bytes for {path} on the selected branch and record that revision")
            # Another reviewed change landed in the same owner commit on this
            # path; accept only a provable disjoint merge of the reviewed delta.
            _embedded_text(source, repository, before[path], after[path], actual[path], path)
            merged.append(path)
        reviewed_paths = set(touched)
        others = sorted(path for path in prior.keys() | actual.keys()
                        if path not in reviewed_paths and prior.get(path) != actual.get(path))
        method = "exact-tree" if actual == after else "reviewed-delta"
        evidence = {"method": method, "base": base["commit"], "candidate_tree": candidate["tree"],
                    "target_tree": held["tree"], "parent": parent, "checkpoint_digest": eligible["checkpoint_digest"]}
        if merged or others:
            evidence["merged_paths"] = merged
            evidence["other_content"] = others
        return {"adapter": self.name, "verdict_id": verdict["verdict_id"],
                "candidate": verdict["head_object"], "target": dict(target),
                "evidence": evidence}


def _disjoint_text(source, repository, before, after, prior, path):
    """Reconstruct exact context-anchored edits, without Git apply or writes.

    Three lines of context are retained around each reviewed change (or all
    available lines at an edge). Each whole preimage must occur exactly once
    in both inputs and survive in an equal block of the intervening delta.
    This deliberately refuses edits to that context, even if a merge could
    resolve them. Byte lines preserve CRLF and missing final newlines.
    """
    def refuse():
        _refuse("changed preimage cannot prove disjoint text on reviewed path " + path)

    base, reviewed, advanced = _text_lines(source, repository, before, after, prior, refuse)
    result = _merged_lines(base, reviewed, advanced, refuse)
    data = b"".join(result)
    oid = hashlib.new("sha1" if len(prior[1]) == 40 else "sha256", b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
    return prior[0], oid


def _embedded_text(source, repository, before, after, actual, path):
    """Prove the reviewed changes survive intact inside a same-commit merge.

    `actual` is this reviewed path's content in the owner commit, carrying
    other accepted content next to the reviewed delta. Removing the reviewed
    edits (each reviewed postimage with its unchanged context located exactly
    once, inside an equal block of the candidate/target alignment) and
    replaying them must reproduce `actual` exactly: a three-way merge of the
    reviewed delta with provably disjoint other content, under the same
    strictness `_disjoint_text` applies to intervening edits.
    """
    def refuse():
        _refuse(f"the reviewed changes on {path} were altered or cannot be proven intact next to the target commit's other content; "
                f"commit the accepted candidate's reviewed change for {path} in its own commit on the selected branch and record that revision")

    base, reviewed, held = _text_lines(source, repository, before, after, actual, refuse)
    insertions = _pure_insertions(base, reviewed)
    if insertions is None:
        # Any reviewed replacement or deletion: the strict located-context proof only.
        carried = _merged_lines(reviewed, base, held, refuse)
        if _merged_lines(base, reviewed, carried, refuse) != held:
            refuse()
        return
    _inserted_intact(base, insertions, held, path)


def _pure_insertions(base, reviewed):
    """[(base index, inserted lines)] when every reviewed edit only inserts, else None."""
    found = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, base, reviewed, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag != "insert":
            return None
        found.append((i1, reviewed[j1:j2]))
    return found


def _inserted_intact(base, insertions, held, path):
    """04D round 2: prove pure-insertion reviewed blocks intact among other insertions.

    The owner's batch commit may put another candidate's lines between a
    reviewed block and its anchoring context (d97dca02c: another section
    before the reviewed append), so the located-context proof cannot apply.
    Accepted only when ALL hold: each reviewed block occurs in `held` exactly
    once and contiguously; the blocks keep their reviewed order; removing them
    leaves only additions over base -- every base line survives, in order, and
    each block sits after all of its preceding base lines and before all of
    its following ones.
    """
    named = f"the reviewed changes on {path} were altered or cannot be proven intact: "
    fix = (f"; commit the accepted candidate's reviewed change for {path} in its own commit on the selected branch "
           "and record that revision")
    spans, previous = [], 0
    for index, (anchor, block) in enumerate(insertions):
        at = [i for i in range(len(held) - len(block) + 1) if held[i:i + len(block)] == block]
        if not at:
            _refuse(named + f"reviewed insertion {index + 1} does not occur intact in the target commit" + fix)
        if len(at) > 1:
            _refuse(named + f"reviewed insertion {index + 1} occurs more than once in the target commit" + fix)
        if at[0] < previous:
            _refuse(named + f"reviewed insertion {index + 1} is out of order in the target commit" + fix)
        spans.append((at[0], at[0] + len(block)))
        previous = at[0] + len(block)
    # The base lines each gap between reviewed blocks must still carry, in order.
    anchors = [anchor for anchor, _ in insertions] + [len(base)]
    cursor, start = 0, 0
    for (begin, end), anchor in zip(spans + [(len(held), len(held))], anchors):
        expected, gap = base[start:anchor], iter(held[cursor:begin])
        if not all(line in gap for line in expected):
            # The base lines are absent from this gap: removed, or the block sits on the wrong side of them.
            whole = iter(held)
            if all(line in whole for line in base):
                _refuse(named + f"a reviewed insertion is out of order: it does not sit between its preceding and following base lines" + fix)
            _refuse(named + f"a base line was removed or reordered in the target commit; only additions over base are provable" + fix)
        cursor, start = end, anchor


def _text_lines(source, repository, before, after, third, refuse):
    """Three same-mode regular text files as exact byte lines, or `refuse`.

    `before` and `after` live in the evidence repository; `third` in the target.
    """
    if not before or not after or not third or before[0] not in ("100644", "100755") or not before[0] == after[0] == third[0]:
        refuse()
    blobs = (_raw(source, "blob", before[1]), _raw(source, "blob", after[1]), _raw(repository, "blob", third[1]))
    for blob in blobs:
        if b"\0" in blob:
            refuse()
        try:
            blob.decode("utf-8")
        except UnicodeDecodeError:
            refuse()
    # Split only on LF: Python splitlines also treats CR and other bytes as
    # boundaries, which would change the meaning of a Git text line.
    def lines(blob):
        pieces = blob.split(b"\n")
        return [piece + b"\n" for piece in pieces[:-1]] + ([pieces[-1]] if pieces[-1] else [])

    return [lines(blob) for blob in blobs]


def _merged_lines(base, reviewed, advanced, refuse):
    """Apply the exact base-to-reviewed edits onto advanced, or `refuse`."""
    equal = difflib.SequenceMatcher(None, base, advanced, autojunk=False).get_matching_blocks()
    edits = []
    for group in difflib.SequenceMatcher(None, base, reviewed, autojunk=False).get_grouped_opcodes(3):
        start, end = group[0][1], group[-1][2]
        fragment = base[start:end]
        if not fragment or not any(tag == "equal" and a < b for tag, a, b, _, _ in group):
            refuse()
        def locations(haystack):
            return [i for i in range(len(haystack) - len(fragment) + 1) if haystack[i:i + len(fragment)] == fragment]
        original, located = locations(base), locations(advanced)
        if original != [start] or len(located) != 1:
            refuse()
        at = located[0]
        if not any(a <= start and end <= a + size and at == b + start - a for a, b, size in equal):
            refuse()
        edits.append((at, at + len(fragment), reviewed[group[0][3]:group[-1][4]]))
    result, cursor = [], 0
    for start, end, replacement in edits:
        if start < cursor:
            refuse()
        result.extend(advanced[cursor:start])
        result.extend(replacement)
        cursor = end
    result.extend(advanced[cursor:])
    return result


def _raw(repository, kind, oid):
    """Read and hash literal bytes; absence/corruption never becomes proof."""
    import hashlib
    if not isinstance(oid, str) or not _OBJECT.fullmatch(oid):
        _refuse("invalid immutable object identity")
    from .. import host_git
    try:
        result = host_git.run(_argv(repository, "--no-replace-objects", "cat-file", kind, oid), extra=host_git.READ,
                              capture_output=True, timeout=60)
    except host_git.Refused:
        result = None
    data = result.stdout if result is not None else b""
    hashed = hashlib.new("sha1" if len(oid) == 40 else "sha256", kind.encode() + b" " + str(len(data)).encode() + b"\0" + data).hexdigest()
    if result is None or result.returncode or hashed != oid:
        _refuse("required immutable object evidence is unavailable or corrupt")
    return data


def _parents(repository, commit):
    body = _raw(repository, "commit", commit)
    return [line[7:].decode("ascii") for line in body.split(b"\n\n", 1)[0].splitlines() if line.startswith(b"parent ")]


def _linear_base(repository, revision, base):
    # Bound work and refuse merges, roots, or unavailable ancestry, never guess.
    for _ in range(10000):
        if revision == base:
            return
        parents = _parents(repository, revision)
        if len(parents) != 1:
            _refuse("unsupported or ambiguous intervening history")
        revision = parents[0]
    _refuse("intervening history exceeds the proof bound")


def _content(repository, revision):
    commit = _raw(repository, "commit", revision)
    tree = commit.split(b"\n", 1)[0]
    if not tree.startswith(b"tree "):
        _refuse("commit has no tree")
    entries = {}

    def walk(oid, prefix, depth):
        if depth > 100:
            _refuse("tree depth exceeds proof bound")
        raw = _raw(repository, "tree", oid)
        if not raw and prefix:
            _refuse("unsupported empty subtree")
        names = set()
        width = len(oid) // 2
        while raw:
            header, separator, rest = raw.partition(b"\0")
            if not separator or len(rest) < width:
                _refuse("malformed tree evidence")
            mode, name = header.split(b" ", 1)
            try:
                name = name.decode("utf-8")
            except UnicodeDecodeError:
                _refuse("unsupported non-UTF-8 tree path")
            if not name or name in (".", "..") or "/" in name:
                _refuse("noncanonical tree path")
            if name in names:
                _refuse("duplicate tree entry")
            names.add(name)
            child, raw = rest[:width].hex(), rest[width:]
            path = prefix + name
            if mode == b"40000":
                walk(child, path + "/", depth + 1)
            elif mode in (b"100644", b"100755", b"120000"):
                _raw(repository, "blob", child)
                if path in entries:
                    _refuse("duplicate tree path")
                entries[path] = (mode.decode(), child)
            else:
                _refuse("unsupported tree entry")
    walk(tree[5:].decode("ascii"), "", 0)
    return entries
