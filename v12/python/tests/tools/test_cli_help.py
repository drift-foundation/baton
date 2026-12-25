"""Installed help follows real dispatch and parser trees; no instance or build."""
import argparse
import ast
import contextlib
import importlib
import inspect
import io
import os
import re
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

from tools import stack_command
from tests.tools import release_fixture
from tests.tools import test_command_refusals as parsers


def capture(module):
    held = []

    def stop(parser, *args, **kwargs):
        held.append(parser)
        raise parsers.Captured

    with mock.patch.object(argparse.ArgumentParser, 'parse_known_args', stop):
        try:
            module.main([])
        except parsers.Captured:
            pass
    if len(held) != 1:
        raise AssertionError((module.__name__, held))
    return held[0]


def early_verbs(module):
    """Read argv[0] dispatch tests, including imported COMMANDS collections.

    Deliberately independent of the help maps: adding a branch/table entry to
    the dispatcher must change the expected set even if help is untouched.
    Unknown dispatch expressions fail closed instead of silently disappearing.
    """
    tree = ast.parse(textwrap.dedent(inspect.getsource(module.main)))
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == 'tools':
            imported.update({alias.asname or alias.name: importlib.import_module('tools.' + alias.name) for alias in node.names})
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare) or ast.unparse(node.left) != 'argv[0]':
            continue
        for op, value in zip(node.ops, node.comparators):
            if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
                values = getattr(imported[value.value.id], value.attr)
            else:
                values = ast.literal_eval(value)
            if isinstance(op, ast.Eq):
                values = [values]
            elif not isinstance(op, ast.In):
                raise AssertionError(ast.unparse(node))
            found.update(values)
    return {verb for verb in found if not verb.startswith('-')}


def trees(parser, path=(), ancestors=()):
    """All parser nodes, including nested verbs and aliases, with inherited options."""
    yield path, parser, ancestors
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                yield from trees(child, (*path, name), (*ancestors, parser))


def verbs(parser):
    found = set()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            found.update(action.choices)
        elif not action.option_strings and action.choices:
            found.update(action.choices)
    return found


class InstalledHelp(unittest.TestCase):
    def help(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli([*argv, '--help'])
        self.assertEqual(code, 0, (argv, err.getvalue()))
        self.assertEqual(err.getvalue(), '', argv)
        return out.getvalue()

    def assert_purpose(self, text, verb):
        self.assertRegex(text, r'(?m)^[ \t]*' + re.escape(verb) + r'(?:[ \t]+\([^\n]+\))?(?:[ \t]{2,}|\n[ \t]{20,})\S', verb)

    def test_every_dispatched_verb_has_a_parent_purpose(self):
        top = self.help([])
        for verb in stack_command.COMMANDS:
            with self.subTest(family='stack', verb=verb):
                self.assert_purpose(top, verb)
        # 01L S6b: `work`, `disposition` and `record` verbs are `job` verbs,
        # checked with the other table nouns below.
        families = {('manager',): 'job_manager', ('pool',): 'pool',
                    ('catalog',): 'project_catalog', ('attempt', 'logs'): 'attempt_logs_command',
                    ('account',): 'account_command'}
        for family, name in families.items():
            module = importlib.import_module('tools.' + name)
            parser = capture(module)
            expected = verbs(parser) | set(getattr(module, "VERBS", {}))
            if family in (('manager',), ('work',)):
                expected |= early_verbs(module)
            from tools import cli_renames
            expected -= cli_renames.moved(family[0])
            for verb in expected:
                with self.subTest(family=family, verb=verb):
                    self.assert_purpose(self.help(list(family)), verb)
        # 01L S6a: every verb of every new noun has a purpose in that noun's help.
        from tools import cli_renames
        for noun, table in cli_renames.nouns().items():
            for verb in table:
                with self.subTest(noun=noun, verb=verb):
                    self.assert_purpose(self.help([noun]), verb)
                    if ' ' in verb:
                        self.assert_purpose(self.help([noun, verb.split(' ')[0]]), verb.split(' ', 1)[1])
        # These families share stack's parser; their children are actual parsers.
        stack = capture(importlib.import_module('tools.stack'))
        for path, parser, ancestors in trees(stack):
            if path and path[0] in ('run-store', 'authority-store'):
                for verb in verbs(parser):
                    with self.subTest(path=path, verb=verb):
                        self.assert_purpose(self.help(['admin', *path]), verb)
        for prefix, name in ((['run', 'thread'], 'job_thread'),):
            for path, parser, ancestors in trees(capture(importlib.import_module('tools.' + name))):
                if name == 'prerequisite_command' and path != ('prerequisite',):
                    continue
                for verb in verbs(parser):
                    self.assert_purpose(self.help(prefix + list(path)), verb)

    def test_all_parser_operands_are_visible_in_installed_leaf_help(self):
        from tools import cli_renames
        for name, (prefix, extra) in parsers.MODULES.items():
            parser = capture(importlib.import_module('tools.' + name))
            for path, child, ancestors in trees(parser):
                if any(isinstance(action, argparse._SubParsersAction) for action in child._actions):
                    continue
                selected = prefix + list(path)
                if name == 'stack' and path and path[0] in ('run-store', 'authority-store'):
                    selected = ['admin', *path]
                if name == 'job_manager':
                    selected = ['manager', '--store', '/unused/jobs', '--incarnation', 'help', '--authority-uuid', '0' * 32, *path]
                if name == 'prerequisite_command' and path == ('mark-done',):
                    selected = ['manager', 'mark-done']
                # Positional command choices share a single parser.
                commands = next((a.choices for a in child._actions if not a.option_strings and a.choices), None)
                variants = [selected + [verb] for verb in commands] if commands else [selected]
                # A moved verb is checked against its new owner's parser below. 09I: so is a module mapped under
                # its new spelling (084E1 `run approval`/`run approve`), whose wire `--job` the installed leaf shows
                # as R (`test_renamed_leaves_show_their_owning_parser_operands`).
                variants = [argv for argv in variants if cli_renames.match(argv) is None
                            and not any(tuple(argv[:len(row.new)]) == row.new for row in cli_renames.RENAMES if row.new)]
                for argv in variants:
                    with self.subTest(module=name, argv=argv):
                        help_text = self.help(argv)
                        for owner in (*ancestors, child):
                            for action in owner._actions:
                                for option in action.option_strings:
                                    if action.help == argparse.SUPPRESS:
                                        # 035: a retired operand is refused, not offered.
                                        self.assertNotIn(option + ' ', help_text, (argv, option))
                                        continue
                                    self.assertIn(cli_renames.flag_text(argv, option), help_text, (argv, option))
                                if not action.option_strings and not isinstance(action, argparse._SubParsersAction):
                                    self.assertIn(action.metavar or action.dest if not action.choices else str(next(iter(action.choices))), help_text)

    def test_renamed_leaves_show_their_owning_parser_operands(self):
        """01L S6a: each new spelling's help shows every operand its handler parses."""
        from tools import cli_renames
        for row in cli_renames.RENAMES:
            parser = parsers.handler_parser(row)
            if parser is None:      # a document reader with no argparse tree (attempt diagnostics)
                self.assertIn('usage: ' + cli_renames.spelled(row.new), self.help(list(row.new)))
                continue
            for path, child, ancestors in trees(parser):
                if any(isinstance(action, argparse._SubParsersAction) for action in child._actions):
                    continue
                argv = list(row.new) + list(path)
                with self.subTest(argv=argv):
                    help_text = self.help(argv)
                    for owner in (*ancestors, child):
                        for action in owner._actions:
                            for option in action.option_strings:
                                if action.help == argparse.SUPPRESS:
                                    self.assertNotIn(option + ' ', help_text, (argv, option))
                                    continue
                                self.assertIn(cli_renames.flag_text(argv, option), help_text, (argv, option))

    def test_option_selected_forms_show_both_parsers(self):
        from tools import owner_phase_start, manual_job, job_manager
        manual = capture(manual_job)
        ordinary = capture(job_manager)
        nodes = {path: parser for path, parser, _ in trees(manual)}
        ordinary_create = next(parser for path, parser, _ in trees(ordinary) if path == ('create',))
        cases = [('start-phase', [capture(owner_phase_start), nodes[('start-phase',)]], ['--request-id', 'op']),
                 ('create', [ordinary_create, nodes[('create',)]], ['--mode', 'manual'])]
        for verb, forms, selector in cases:
            for selection in ([], selector, [selector[0] + '=' + selector[1]]):
                with self.subTest(verb=verb, selection=selection):
                    # S6b: ordinary and MANUAL creation are `job create --schedule`.
                    from tools import job_command
                    text = self.help(['job', 'create', *selection] if verb == 'create' else ['run', verb, *selection])
                    hidden = job_command._SUPPLIED[('job', 'create')] if verb == 'create' else {'--job'}
                    for parser in forms:
                        for action in parser._actions:
                            for option in action.option_strings:
                                if option not in hidden and action.help != argparse.SUPPRESS:
                                    from tools import cli_renames  # 05A: shown in the user's spelling
                                    self.assertIn(cli_renames.flag_text(['job', verb] if verb == 'create' else ['run', verb], option), text)

    def test_every_top_level_command_answers_help_without_an_instance(self):
        for verb in stack_command.COMMANDS:
            with self.subTest(verb=verb):
                result = subprocess.run([sys.executable, '-B', '-m', 'tools.stack_command', verb, '--help'],
                                        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, (verb, result.stderr))
                self.assertTrue(result.stdout.strip(), verb)
                self.assertEqual(result.stderr, '', verb)

    def test_document_readers_and_thread_help(self):
        from tools import attempt_diagnostics
        stream = io.StringIO()
        self.assertEqual(attempt_diagnostics.main(['--help'], stream=stream), 0)
        self.assertIn('<status-document.json>', stream.getvalue())
        self.assertIn('no operands', self.help(['identity']))
        text = self.help(['run', 'thread', 'read'])
        self.assertIn('while services run or are stopped', text)
        self.assertNotIn('with services stopped', text)

    def test_drift_guard_rejects_an_undocumented_dispatch(self):
        from tools import work_command, job_manager, admission_control
        self.assertIn('open-thread', early_verbs(work_command))
        self.assertIn('label-work', verbs(capture(work_command)))
        with mock.patch.object(admission_control, 'COMMANDS', (*admission_control.COMMANDS, 'undocumented-fixture-verb')):
            self.assertIn('undocumented-fixture-verb', early_verbs(job_manager))
            with self.assertRaises(AssertionError):
                self.assert_purpose(self.help(['manager']), 'undocumented-fixture-verb')
        with mock.patch.dict(stack_command.COMMANDS, {'undocumented-fixture-verb': lambda argv: 0}):
            with self.assertRaises(AssertionError):
                self.assert_purpose(self.help([]), 'undocumented-fixture-verb')


# 01L S6d: EVERY QUOTED `baton-v12-stack ...` COMMAND IN THE MAINTAINED DOCS
# PARSES THROUGH THE INSTALLED ROUTER. A command is the executable named
# directly, or through a shell variable ("$stack", $S, ${stack}) that the same
# document assigns a path ending in baton-v12-stack. A quote that is
# deliberately not current carries a marker ON ITS OWN LINE -- `<!-- historical -->`
# or `<!-- refused-example -->` in prose, `# historical` or `# refused-example`
# at the end of a code line -- and a marker exempts only a line that the router
# really refuses or does not serve; it never exempts a fence or a block.
V12 = Path(__file__).resolve().parents[3]
DOC_MARKER = re.compile(r"(<!--\s*(historical|refused-example)\s*-->|#\s*(historical|refused-example)\s*$)")
ASSIGNED = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=[\"']?[^\"'\s]*baton-v12-stack[\"']?\s*$")


def doc_invocation(names):
    """The pattern of the command word: the executable, or a variable naming it."""
    alternatives = [r"[^\s`\"']*baton-v12-stack"]
    for name in sorted(names):
        alternatives.append(r"\$\{?" + name + r"\}?")
    return re.compile(r"(?:^|(?<=[\s`(]))[\"']?(?:" + "|".join(alternatives) + r")[\"']?(?=\s|$|`)")


def doc_quotes(path):
    """(line number, text, marked) of each quoted installed command in one document."""
    lines = path.read_text().splitlines()
    invoked = doc_invocation({m.group(1) for m in map(ASSIGNED.match, lines) if m})
    fence = False
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.lstrip().startswith("```"):
            fence = not fence
            index += 1
            continue
        text, last = line, index
        if fence:
            while text.rstrip().endswith("\\") and last + 1 < len(lines):
                last += 1
                text = text.rstrip()[:-1] + " " + lines[last]
            # 07R: from the command word on -- a chain such as `sha256sum ... && tar ... -C "$dir" && "$baton" ...`
            # names other variables before it, which are not the command.
            found = invoked.search(text)
            if found and not ASSIGNED.match(text):
                yield index + 1, text[found.start():], bool(DOC_MARKER.search(text))
        else:
            for quoted in re.findall(r"`([^`]+)`", line):
                found = invoked.search(quoted)
                if found and not ASSIGNED.match(quoted):
                    yield index + 1, quoted[found.start():], bool(DOC_MARKER.search(line))
        index = last + 1


def stack_nouns():
    """Every first word the router serves or refuses by name: installed nouns and retired ones."""
    from tools import cli_renames
    return {leaf[0] for leaf in installed_leaves()} | {row.old[0] for row in cli_renames.RENAMES if row.old}


VARIABLE_COMMAND = re.compile(r"(?:^|[\s`(;|&])(?:\$\s+)?[\"']?\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?[\"']?\s+([a-z][a-z-]*)")


def unassigned_invocations(path, nouns):
    """(line number, variable, text) of each `"$X" noun ...` whose X this document never assigns the stack.

    A command through a shell variable is checked only when the document says
    what the variable names; one it cannot resolve fails rather than going unchecked."""
    lines = path.read_text().splitlines()
    assigned = {m.group(1) for m in map(ASSIGNED.match, lines) if m}
    for number, line in enumerate(lines, 1):
        for found in VARIABLE_COMMAND.finditer(line):
            if found.group(2) in nouns and found.group(1) not in assigned:
                yield number, found.group(1), line.strip()


def doc_argv(text, invoked=None):
    """The operands after the command word, up to a shell operator or comment."""
    import shlex
    invoked = invoked or doc_invocation(re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", text))
    found = invoked.search(text)
    tail = text[found.end():] if found else ""
    try:
        words = shlex.split(tail, comments=True)
    except ValueError:
        words = tail.split()
    argv = []
    for word in words:
        if word in (";", "|", "&&", "||") or word.startswith((">", "|", "2>")):
            break
        argv.append(word)
    return argv


def placeholders_whole(text):
    """`<accepted head commit>` is one placeholder operand, not three words."""
    return re.sub(r"<[^<>`]*>", lambda found: found.group(0).replace(" ", "_"), text)


def doc_bare_refusals(path):
    """(line number, quote, marked) of each bare backticked prose quote that
    starts with a refused (renamed) spelling and lacks the command word.

    04M: `manager take-manual-control` in prose misleads exactly like the same
    words after `baton-v12-stack`. A quote counts when its first word is a
    family the rename table moved verbs out of, and the router refuses it. A
    line that also names the new spelling documents the rename itself (the
    DESIGN and COMMAND-REFUSALS tables) and is not a stale quote: only a table
    row (a line starting with `|`) whose own backticked quote is the whole new
    command, so prose and a longer verb (`job cancel` in `job cancel-status`)
    never exempt it; anything else needs an explicit marker."""
    import shlex
    from tools import cli_renames
    families = {row.old[0] for row in cli_renames.RENAMES if len(row.old) >= 2}
    invoked = doc_invocation(set())
    fence = False
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        for quoted in re.findall(r"`([^`]+)`", line):
            if invoked.search(quoted):
                continue
            try:
                words = shlex.split(quoted)
            except ValueError:
                words = quoted.split()
            if len(words) < 2 or words[0] not in families or cli_renames.refusal(words) is None:
                continue
            found = cli_renames.match(words)
            if found is not None and line.lstrip().startswith("|") and renamed_to(found, line):
                continue
            yield number, quoted, bool(DOC_MARKER.search(line))


def renamed_to(found, line):
    """True when one backticked quote on `line` starts with the whole new
    command of `found`, ending at a word boundary (`job schedule J`, never
    `job cancel-status` for `job cancel`)."""
    new = " ".join(found[0].new)
    return any(quoted == new or quoted.startswith(new + " ") for quoted in re.findall(r"`([^`]+)`", line))


def installed_leaves():
    """Each installed leaf's command words, from the entry-point inventory."""
    import json
    leaves = set()
    for entry in json.loads((V12 / "python" / "tests" / "fixtures" / "command-entry-points.json").read_text()):
        words, at = [], 0
        while at < len(entry["argv"]):
            if entry["argv"][at].startswith("-"):
                at += 2
                continue
            words.append(entry["argv"][at])
            at += 1
        leaves.add(tuple(words))
    return leaves


def doc_problem(argv, leaves):
    """None when `argv` is served by the installed router as written."""
    from tools import cli_renames
    if argv[:1] == ["--debug"]:
        argv = argv[1:]
    if not argv or argv[0] in ("identity", "--version", "-V", "--help", "-h") or argv[0].startswith("<"):
        return None
    said = cli_renames.refusal(argv)
    if said is not None:
        return said
    if argv[0] not in stack_command.COMMANDS:
        return "no subcommand named " + repr(argv[0])
    if argv[0] == "manager":
        words, at = [], 1
        while at < len(argv):
            if argv[at].startswith("-"):
                at += 2
                continue
            words.append(argv[at])
            at += 1
        words = ["manager"] + words[:1]
    else:
        words = []
        for word in argv:
            if word.startswith(("-", "<", "[", "…")) or word in ("...", "VERB"):
                break
            words.append(word)
    if len(words) <= 1:
        return None
    for leaf in leaves:
        if tuple(words[:len(leaf)]) == leaf or (len(words) < len(leaf) and leaf[:len(words)] == tuple(words)):
            return None
    return "no installed command " + " ".join(words)


class TheItemComesFirstInUsage(unittest.TestCase):
    """035 review: the router takes J or R only directly after the verb, so
    every positional-J/R leaf's usage line prints it there; a usage line
    copied as written must not be refused for J/R's position."""

    def test_every_positional_item_leaf_prints_it_right_after_the_verb(self):
        from tools import cli_renames
        leaves = {row.new: row.slot for row in cli_renames.RENAMES if row.slot and row.purpose is not None}
        leaves[('run', 'close')] = 'R'
        self.assertGreater(len(leaves), 40)
        for new, slot in sorted(leaves.items()):
            with self.subTest(leaf=new):
                text = InstalledHelp.help(self, list(new))
                usage = next(line for line in text.splitlines() if line.startswith('usage: '))
                item = 'R' if slot in ('R', 'R?') else 'J'
                if slot in ('R?', 'work?'):
                    item = '[' + item + ']'
                self.assertTrue(usage.startswith('usage: ' + cli_renames.spelled(list(new)) + ' ' + item + ' '), usage)
                # Nowhere else: the item is printed once, first.
                words = ' '.join(text[text.index('usage: '):].split('\n\n')[0].split()).split(' ')
                self.assertEqual(words.count(item), 1, usage)


class EveryDocumentedCommandIsInstalled(unittest.TestCase):
    """01L S6d: a maintained doc quoting `baton-v12-stack ...` quotes a command
    the installed router serves as written: never a refused (renamed) or
    unknown spelling, unless the quote is marked historical."""

    def documents(self):
        """04M: every maintained page under v12/, recursively; development
        records (work/) and build output are not maintained documentation."""
        # 04Z: and every page a release ships, wherever it lives in the source tree.
        from tools import release
        shipped = {(V12.parent / page).resolve() for page, _ in release.SHIPPED_DOCS}
        return sorted({path for path in V12.rglob("*.md")
                       if not {"work", "build", "__pycache__"} & set(path.relative_to(V12).parts[:-1])} | shipped)

    def test_every_quoted_command_parses_through_the_router(self):
        leaves = installed_leaves()
        problems, seen = [], 0
        for document in self.documents():
            for number, text, marked in doc_quotes(document):
                seen += 1
                why = "; ".join(invocation_problems(doc_argv(placeholders_whole(text)), leaves)) or None
                if why is not None and not marked:
                    problems.append("%s:%d: %s :: %s" % (os.path.relpath(document, V12), number, why, text.strip()))
                elif why is None and marked:
                    problems.append("%s:%d: marked, yet the router serves it as written :: %s"
                                    % (os.path.relpath(document, V12), number, text.strip()))
        self.assertGreater(seen, 50)
        nouns = stack_nouns()
        for document in self.documents():
            for number, name, text in unassigned_invocations(document, nouns):
                problems.append("%s:%d: $%s invokes a stack noun but this document never assigns %s a path ending in "
                                "baton-v12-stack, so the command cannot be checked :: %s"
                                % (os.path.relpath(document, V12), number, name, name, text))
        self.assertEqual(problems, [], "\n".join(problems))

    def test_no_bare_quote_names_a_refused_spelling(self):
        problems = ["%s:%d: %s" % (os.path.relpath(document, V12), number, quoted)
                    for document in self.documents() for number, quoted, marked in doc_bare_refusals(document)
                    if not marked]
        self.assertEqual(problems, [], "\n".join(problems))

    def test_the_scan_reaches_nested_and_top_level_pages(self):
        found = {os.path.relpath(path, V12) for path in self.documents()}
        for page in ("README.md", "INSTALL.md", "docs/effective_baton/README.md", "docs/EFFECTIVE-BATON.md"):
            self.assertIn(page, found)
        # 04Z: the scan covers every page the release ships (the archive's copies differ only in links).
        from tools import release
        for page, _ in release.SHIPPED_DOCS:
            self.assertIn(os.path.relpath(V12.parent / page, V12), found)
        self.assertFalse([one for one in found if one.startswith(("work/", "python/build/"))])

    def test_the_bare_check_flags_old_spellings_and_honours_markers_and_rename_lines(self):
        import tempfile
        with tempfile.TemporaryDirectory() as held:
            page = Path(held) / "page.md"
            page.write_text("Use `manager take-manual-control` now.\n"
                            "Formerly `manager mark-done` <!-- historical -->\n"
                            "| `manager start-work` | `job schedule J` |\n"
                            "Use `job take-manual-control J` and `manager archive-work`.\n"
                            "```\n`manager mark-done`\n```\n"
                            "Prose naming `manager cancel-job` beside `job cancel J` is still stale.\n"
                            "| `manager cancel-job` | `job cancel-status J` |\n"
                            "| `manager cancel-job` | see job cancel J |\n"
                            "| `manager cancel-job` | `job cancel J` |\n")
            self.assertEqual(list(doc_bare_refusals(page)),
                             [(1, "manager take-manual-control", False), (2, "manager mark-done", True),
                              (4, "manager archive-work", False), (8, "manager cancel-job", False), (9, "manager cancel-job", False),
                              (10, "manager cancel-job", False)])

    def test_the_check_refuses_operands_the_installed_parser_does_not_take(self):
        """04M round 2: each guide quote the review found fails as it stood,
        and its J/R-first form with the required operands passes."""
        leaves = installed_leaves()

        def why(text):
            return "; ".join(problem.split(":")[0] for problem in invocation_problems(doc_argv(placeholders_whole(text)), leaves))
        stood = {
            "baton-v12-stack job status --instance I J": "J must directly follow the verb",
            "baton-v12-stack job prerequisite add --instance I --request-id K --requires J2 J": "J must directly follow the verb",
            "baton-v12-stack run thread ruling --instance I --request-id K --body B R": "R must directly follow the verb",
            "baton-v12-stack run settle-attempt --instance I --phase review --attempt A --request-id K R": "R must directly follow the verb",
            "baton-v12-stack run start-phase --instance I --phase review --request-id K2 R": "R must directly follow the verb",
            "baton-v12-stack job replace-run --instance I --expect-run R --request-id K3 --reason W J": "J must directly follow the verb",
            "baton-v12-stack job open-host-run --instance I --request-id K --statement S J": "J must directly follow the verb",
            "baton-v12-stack scheduler drain --instance I --reason upgrade": "missing required --request-id",
            "baton-v12-stack scheduler resume --instance I": "missing required --request-id; missing required --epoch",
            "baton-v12-stack scheduler resume --instance I --request-id K": "missing required --epoch",
            "baton-v12-stack run thread ruling R --instance I --request-id K --standing --body B": "the handler refuses --standing",
            "baton-v12-stack job status J": "missing required --instance",
            "baton-v12-stack scheduler drain --instance I --operation-id K": "no option --operation-id; missing required --request-id",
            "baton-v12-stack job status J --instance I --job J": "no option --job",
            "baton-v12-stack job status J K --instance I": "takes no positional K",
            "baton-v12-stack status --instance I --archive some": "--archive some is not {all,archived,visible}",
            "baton-v12-stack attempt diagnostics A": "positional A is <status-document.json>",
        }
        fixed = [
            "baton-v12-stack job status J --instance I",
            "baton-v12-stack job prerequisite add J --instance I --request-id K --requires J2",
            "baton-v12-stack run thread ruling R --instance I --request-id K --body 'Reject malformed input.'",
            "baton-v12-stack run settle-attempt R --instance I --phase review --attempt A --request-id K",
            "baton-v12-stack run start-phase R --instance I --phase review --request-id K2",
            "baton-v12-stack job replace-run J --instance I --expect-run R --request-id K3 --reason 'base was wrong'",
            "baton-v12-stack job open-host-run J --instance I --request-id K --statement 'Hand migration'",
            "baton-v12-stack scheduler drain --instance I --request-id K --reason upgrade",
            "baton-v12-stack scheduler resume --instance I --epoch E --request-id K2  # E from drain-status",
            "baton-v12-stack job cancel J --run R --instance I",
            "baton-v12-stack job record-integration <J> --run <R> --instance I --candidate <accepted head commit>",
            "baton-v12-stack pool close-worker worker-id --instance I --request-id K",
            "baton-v12-stack pool compose-worker",
        ]
        for text, expected in stood.items():
            self.assertEqual(why(text), expected, text)
        self.assertIn("--archive", "".join(usage_of(("status",))[1]))
        for text in fixed:
            self.assertEqual(why(text), "", text)

    def test_the_check_refuses_old_and_unknown_spellings_and_honours_markers(self):
        leaves = installed_leaves()
        self.assertIn("is now `instance start`", doc_problem(doc_argv("baton-v12-stack start --instance I"), leaves))
        self.assertIn("is now `run start-phase R`",
                      doc_problem(doc_argv('"$D/baton-v12-stack" manager start-phase --instance I --job R'), leaves))
        self.assertEqual(doc_problem(doc_argv("baton-v12-stack job nonsense J"), leaves), "no installed command job nonsense J")
        self.assertIsNone(doc_problem(doc_argv("baton-v12-stack admin run-store --instance I convert"), leaves))
        self.assertIsNone(doc_problem(doc_argv("baton-v12-stack run settle-stopped --document r.json > x"), leaves))
        self.assertEqual(doc_argv('"$stack" manager create --instance "$i"', doc_invocation({"stack"}))[:2],
                         ["manager", "create"])
        import tempfile
        with tempfile.TemporaryDirectory() as held:
            page = Path(held) / "page.md"
            page.write_text('`baton-v12-stack start` <!-- historical -->\n```\nstack="$D/distro/baton-v12-stack"\n'
                            '$ baton-v12-stack stop  # refused-example\n"$stack" instance stop \\\n  --instance I\n'
                            '$stack job list\n$other job list\n```\n`${stack} run close R`\n')
            # 01L S8 review note: a variable the page never assigns the stack is not skipped.
            nouns = stack_nouns()
            self.assertEqual([(number, name) for number, name, _ in unassigned_invocations(page, nouns)], [(8, "other")])
            loose = Path(held) / "loose.md"
            loose.write_text('```sh\n"$X" manager create --instance I\n$ $Y job list\necho "$X" done\n```\nrun `${Z} run close R`\n')
            self.assertEqual([(number, name) for number, name, _ in unassigned_invocations(loose, nouns)],
                             [(2, "X"), (3, "Y"), (6, "Z")])
            self.assertEqual([(text, marked) for _, text, marked in doc_quotes(page)],
                             [("baton-v12-stack start", True), ("baton-v12-stack stop  # refused-example", True),   # from the command word
                              ('"$stack" instance stop    --instance I', False), ("$stack job list", False),
                              ("${stack} run close R", False)])


def design_installed_quotes():
    """(row, quote) of each installed command DESIGN §15's third column names.

    A quote the cell introduces as `target`, `no` (an absent verb) or a cell
    that opens "Not installed"/"Pending" is not an installed claim; option-only
    fragments (`--schedule`) and words that are not commands are skipped."""
    text = (V12 / "docs" / "DESIGN.md").read_text().splitlines()
    head = next(i for i, line in enumerate(text) if line.startswith("| Former command(s)"))
    found = []
    for line in text[head + 2:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        installed = cells[2]
        if installed.startswith(("Not installed", "Pending")):
            continue
        for match in re.finditer(r"`([^`]+)`", installed):
            before = installed[:match.start()].rstrip().lower()
            quote = match.group(1)
            # 04S: a multi-word quote naming a noun the router does not serve is
            # an installed claim that is false, not a fragment to skip.
            if before.endswith(("target", " no", "no")) or quote.startswith("-") \
                    or (" " not in quote and quote not in stack_command.COMMANDS):
                continue
            found.append((cells[0], quote))
    return found


def installed_help(words):
    """The installed `--help` text of `words`."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            stack_command.main(list(words) + ["--help"])
        except SystemExit:
            pass
    return out.getvalue()


def usage_blocks(words):
    """(required option groups, positionals) of each `usage:` form `words`
    prints: a leaf selected by an option shows one form per owning parser.
    A group of mutually exclusive required options is one set."""
    said = installed_help(words)
    blocks = []
    for chunk in said.split("usage:")[1:]:
        tokens = chunk.split("\n\n")[0].replace("\n", " ").split()
        while tokens and (tokens[0] in ("baton-v12-stack", "stack") or tokens[0] in words):
            tokens = tokens[1:]
        required, positionals, depth, group, at = [], [], 0, None, 0
        while at < len(tokens):
            raw = tokens[at]
            if raw.startswith("(") and depth == 0:
                group = set()
            depth += raw.count("[") + raw.count("(")
            token = raw.strip("[]()")
            if token.startswith("--"):
                if group is not None:
                    if depth == 1:
                        group.add(token)
                elif depth == 0:
                    required.append({token})
                if not raw.endswith(("]", ")")) and at + 1 < len(tokens) and re.match(r"[\[(]?[A-Z{]", tokens[at + 1]):
                    at += 1
                    depth += tokens[at].count("[") + tokens[at].count("(") - tokens[at].count("]") - tokens[at].count(")")
            elif token and token not in ("...", "|", "-h"):
                positionals.append(token)
            depth -= raw.count("]") + raw.count(")")
            if group is not None and depth <= 0:
                if group:
                    required.append(group)
                group, depth = None, 0
            at += 1
        blocks.append((required, positionals))
    return blocks or [([], [])]


def usage_of(words):
    """(positional names, option names) from the installed help of `words`."""
    return usage_blocks(words)[0][1], set(re.findall(r"--[a-z][a-z0-9-]*", installed_help(words)))


PLACEHOLDER = {"J": ("J",), "R": ("R",), "A": ("A", "ATTEMPT")}


def _admission_rows():
    from tools import cli_renames
    return {row.new: dict(row.extra)["command"] for row in cli_renames.RENAMES
            if row.handler == "tools.admission_control:main" and row.extra}


def handler_rules():
    """04M: operands a leaf's parser shows as optional yet its handler requires
    after parsing, and options its handler refuses on that leaf. Help alone
    does not say these; ThePinnedHandlerRulesHold checks each one against the
    handler, so the table cannot drift from what the command does."""
    required, refused = {}, {}
    for leaf, command in _admission_rows().items():
        if command != "drain-status":
            required[leaf] = [{"--request-id"}]
    required[("scheduler", "resume")].append({"--epoch"})
    for action in ("note", "ruling", "withdraw", "read"):
        refused[("run", "thread", action)] = {"--standing"}
    return required, refused


def invocation_problems(argv, leaves, complete=True):
    """Why `argv` (the operands after the command word) is not what the
    installed parser serves ([] if it is): the router's spelling, then the
    leaf's options, required options, positionals with their metavars and
    choices, J or R directly after the verb, and the handler rules. DESIGN's
    table quotes show a leaf's shape, not a whole invocation: `complete=False`
    skips only the required-option check."""
    from tools import cli_renames
    why = doc_problem(argv, leaves)
    if why is not None:
        return [why]
    if argv[:1] == ["--debug"]:
        argv = argv[1:]
    if any(word in ("-h", "--help", "...", "VERB") or "…" in word for word in argv):
        return []
    leading = []
    for word in argv:
        if word.startswith("-") or not any(leaf[:len(leading) + 1] == tuple(leading + [word]) for leaf in leaves):
            break
        leading.append(word)
    leaf = tuple(leading)
    # A bare leaf names the command in prose; manager rows are served by
    # their own parsers behind one dispatch and are checked by doc_problem.
    if leaf not in leaves or leaf[0] == "manager" or len(argv) == len(leaf):
        return []
    said = installed_help(leaf)
    options = set(re.findall(r"--[a-z][a-z0-9-]*", said))
    valued = set(re.findall(r"(--[a-z][a-z0-9-]*)[ =](?:[A-Z][A-Z0-9_]*|\{)", said))
    choices = {name: set(held.split(",")) for name, held in re.findall(r"(--[a-z][a-z0-9-]*)[ =]\{([^{}\s]+)\}", said)}
    rest, problems, given, have, at = argv[len(leaf):], [], [], set(), 0
    while at < len(rest):
        word = rest[at]
        if word.startswith("--"):
            name, value = word.split("=")[0], word.partition("=")[2] or None
            have.add(name)
            if name in valued and value is None and at + 1 < len(rest):
                at += 1
                value = rest[at]
            if name not in options:
                problems.append("no option " + name)
                if value is None and at + 1 < len(rest) and not rest[at + 1].startswith("-"):
                    at += 1  # an unknown option's operand is not a positional
            elif name in choices and value is not None and value not in choices[name] and not value.startswith(("$", "<")):
                problems.append(name + " " + value + " is not {" + ",".join(sorted(choices[name])) + "}")
        elif not word.startswith("-"):
            given.append(word)
        at += 1
    row = next((row for row in cli_renames.RENAMES if row.new == leaf), None)
    if row is not None and row.new[0] in ("job", "run") and row.slot is not None and given and rest[0].startswith("-"):
        problems.append(("J" if row.new[0] == "job" else "R") + " must directly follow the verb: "
                        + " ".join(leaf) + " " + ("J" if row.new[0] == "job" else "R") + " ...")
    required, refused = handler_rules()
    problems += ["the handler refuses " + name for name in sorted(refused.get(leaf, set()) & have)]
    best = None
    for groups, positionals in usage_blocks(leaf):
        why, opaque = [], False
        for index, word in enumerate(given):
            held = positionals[index] if index < len(positionals) else None
            if held is None and word.startswith("$"):
                opaque = True  # an unquoted shell variable expands to operands
            elif held is None:
                why.append("takes no positional " + word)
            elif word in PLACEHOLDER and held not in PLACEHOLDER[word]:
                why.append("positional " + word + " is " + held)
            elif held.startswith("{") and not set(word.split("|")) <= set(held.strip("{}").split(",")):
                why.append(word + " is not " + held)
        if complete and not opaque:
            why += ["missing required " + "|".join(sorted(group))
                    for group in groups + required.get(leaf, []) if not group & have]
        if not why:
            return problems
        if best is None or len(why) < len(best):
            best = why
    return problems + best


def quote_problems(row, quote, leaves):
    """Why DESIGN's installed `quote` is not what its parser takes ([] if it is)."""
    return [row + " :: " + quote + " :: " + why for why in invocation_problems(quote.split(), leaves, complete=False)]


def just_recipes(justfile):
    """{recipe: (required count, most or None when variadic)} from a justfile's headers."""
    recipes = {}
    for line in justfile.read_text().splitlines():
        found = re.match(r"^([a-z][a-z0-9-]*)((?:\s+[$*+]?[A-Za-z_][A-Za-z0-9_]*(?:=(?:\"[^\"]*\"|'[^']*'|\S+))?)*)\s*:(?!=)", line)
        if not found:
            continue
        params = found.group(2).split()
        required = sum(1 for param in params if "=" not in param and not param.startswith("*"))
        variadic = any(param.startswith(("*", "+")) for param in params)
        recipes[found.group(1)] = (required, None if variadic else len(params))
    return recipes


def just_quotes(path):
    """(line number, words after `just`) of each `just RECIPE ...` the page quotes."""
    fence = False
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        texts = [line.split(" #")[0]] if fence else re.findall(r"`([^`]+)`", line)
        for text in texts:
            found = re.match(r"^\s*just\s+(.*)$", text.replace("\\|", "|"))
            if found:
                yield number, found.group(1).split()


class TheReadmeQuotesJustRecipes(unittest.TestCase):
    """04M: v12/docs/RELEASING.md (the developer page that took v12/README.md's
    source recipes in 04Z) quotes the source checkout's recipes as v12/justfile
    declares them: the recipe exists, and a quote with operands gives at least
    the required ones and no more than the recipe takes. A bare `just NAME`
    names the recipe in prose."""

    def test_every_just_quote_names_a_recipe_with_its_operands(self):
        recipes = just_recipes(V12 / "justfile")
        self.assertEqual(recipes["bootstrap"], (1, 4))
        self.assertEqual(recipes["release"], (0, None))      # 07J: no version operand; it is v12/python/VERSION
        self.assertGreater(len(list(just_quotes(V12 / "docs" / "RELEASING.md"))), 10)
        problems = just_problems(V12 / "docs" / "RELEASING.md", recipes)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_the_check_flags_an_unknown_recipe_and_extra_operands(self):
        import tempfile
        recipes = just_recipes(V12 / "justfile")
        with tempfile.TemporaryDirectory() as held:
            page = Path(held) / "README.md"
            page.write_text("`just nonsense x`, `just bootstrap a b c d e`, `just deploy`, `just channel <i> dev\\|release`\n"
                            "```sh\njust release 12.0.0 --retest   # ok\njust build a b\n```\n")
            self.assertEqual(just_problems(page, recipes),
                             ["README.md:1: no recipe nonsense", "README.md:1: just bootstrap takes 1..4 operands, not 5",
                              "README.md:4: just build takes 0..1 operands, not 2"])


class TheDocsNameInstancesByProject(unittest.TestCase):
    """061 (owner 2026-12-12, 2026-12-15, 2026-12-17): an instance is installed straight into
    ~/baton-instances/<project>/instance and upgraded in place with `just deploy`. No page teaches the retired
    timestamp directory, `just promote` or the `current` link; a page may name them only to say they are retired."""

    PAGES = sorted({V12 / "INSTALL.md", V12 / "README.md", V12 / "python" / "DEPLOYMENT.md",
                    V12 / "python" / "TESTING.md", *(V12 / "docs").rglob("*.md"),
                    # The one page outside v12/ a release ships, declared in CONSUMED_INPUTS.
                    V12.parent / "docs" / "V12-WORKER-INSTRUCTIONS.md"})
    OLD = re.compile(r"just promote|baton-instances/(?:<ts>|<team>-<ts>|current\b|[0-9]{8}T[0-9]{6}Z)|current -> instance")
    PROJECT = re.compile(r"baton-instances\}?/(?:<project>|<other-project>|\$PROJECT)/instance\b")

    def test_the_retired_convention_is_named_only_as_retired(self):
        self.assertGreater(len(self.PAGES), 20)
        problems, named = [], 0
        for page in self.PAGES:
            # A fenced command belongs to the paragraph that introduces it.
            for paragraph in page.read_text().replace(":\n\n```", ":\n```").split("\n\n"):
                if self.OLD.search(paragraph):
                    named += 1
                    if "retired" not in paragraph:
                        problems.append(page.name + ": " + self.OLD.search(paragraph).group(0) + " :: " + paragraph[:120])
        self.assertEqual(problems, [], "\n".join(problems))
        self.assertGreaterEqual(named, 2, "the legacy case is no longer documented")

    def test_the_check_flags_the_old_forms(self):
        for text in ("run `just promote TIMESTAMP` after bootstrap", "S=~/baton-instances/<ts>/instance/distro/x",
                     "--destination ~/baton-instances/<team>-<ts>/instance", "just --justfile ~/baton-instances/current/instance/justfile status",
                     "baton-instances/20261206T232154Z/instance", "{instance/, current -> instance}"):
            self.assertIsNotNone(self.OLD.search(text), text)
        for text in ("~/opt/baton/releases/current -> <version>", "staged/snapshots/<ts>-baton-<sha8>/",
                     "~/baton-instances/<project>/instance", "ln -s -- 20261206T232154Z \"$HOME/baton-instances/<project>\""):
            self.assertIsNone(self.OLD.search(text), text)

    def test_every_install_example_is_the_project_path(self):
        """A fresh bootstrap goes to <project>/instance: every instance path a page shows is that path, and every
        `just bootstrap` destination is the project's name (rule B: a recipe takes no path)."""
        stack = (V12 / "docs" / "STACK.md").read_text()
        assigned = [line for page in ("docs/STACK.md", "docs/RELEASING.md", "docs/BROKER-ACCOUNTS.md", "INSTALL.md")
                    for line in (V12 / page).read_text().splitlines()
                    if re.match(r"^(INSTANCE|instance_dir|S|I)=", line)]
        self.assertGreaterEqual(len(assigned), 8)
        for line in assigned:
            self.assertTrue(self.PROJECT.search(line) or line.startswith('S="$INSTANCE/')
                            or line in ('INSTANCE=$(just instance "$PROJECT") &&', 'INSTANCE=$(just instance "<project>")',
                                        'instance_dir="$instances_dir/$project/instance"       # where this one is installed'), line)
        # Review r5 (follow-up): where a page says where the project is installed, it honors BATON_INSTANCES_ROOT,
        # as the recipe beside it does.
        self.assertEqual(stack.count('INSTANCE="${BATON_INSTANCES_ROOT:-$HOME/baton-instances}/$PROJECT/instance"    # where it is installed\n'), 3)
        self.assertNotIn('"$HOME/baton-instances/', stack)
        installs = [line.split() for line in stack.splitlines() if line.startswith("just bootstrap ")]
        installs = [words for words in installs if len(words) > 3 and not words[3].startswith("#")]
        self.assertGreaterEqual(len(installs), 6)
        for words in installs:
            self.assertEqual(words[3], '"$PROJECT"', " ".join(words))
        self.assertEqual(stack.count('PROJECT="<project>"'), 3)
        self.assertIn('just bootstrap /abs/inputs.json "<project>" /abs/staged-build/distro\n', (V12 / "docs" / "RELEASING.md").read_text())
        for page in ("docs/STACK.md", "docs/RELEASING.md", "docs/QUICKSTART.md", "README.md", "INSTALL.md"):
            for line in (V12 / page).read_text().splitlines():
                found = re.match(r"^(?:cd v12 && )?just (deploy|channel|start|stop|status|monitor) (\S+)", line)
                self.assertTrue(found is None or "/" not in found.group(2), page + ": a source recipe is shown a path: " + line)
        self.assertNotIn("/srv/baton-v12", stack)
        # Round 6 (owner 2026-12-17): THE DESTINATION IS THE FOLDER, and the project's name places the installation
        # in it. No page shows `--destination` an instance directory, or a path with the project in it; the
        # installed command is shown `--project`, and each page that shows an install states the rule.
        pages = ("docs/STACK.md", "docs/RELEASING.md", "docs/BROKER-ACCOUNTS.md", "docs/DESIGN.md", "README.md", "INSTALL.md")
        destinations = [found for page in pages for found in re.findall(r"--destination[ =](\"\S+?\"|[^\s`,;)\"]+)", (V12 / page).read_text())]
        self.assertGreaterEqual(len(destinations), 5)
        for found in destinations:
            self.assertNotRegex(found, r"instance\b|<project>|\$PROJECT|\$project\b", found)
        self.assertEqual(sorted(set(destinations)), ['"$instances_dir"', "/srv/baton-instances", "<folder>"])
        for page in ("README.md", "INSTALL.md", "docs/BROKER-ACCOUNTS.md"):
            self.assertRegex((V12 / page).read_text(), r"--project (<project>|\"\$project\")", page)
        for page in ("docs/STACK.md", "docs/RELEASING.md", "docs/DESIGN.md", "INSTALL.md"):
            self.assertIn("`<destination>/<project>/instance`", (V12 / page).read_text(), page)
        # Round 8 (review r7): EVERY PATH A PAGE SHOWS UNDER THE DESTINATION HAS THE PROJECT AND `instance` IN IT. The
        # lock, the repositories, a worker's storage and the instance's own files were shown directly under
        # `<destination>`, which is the folder; a path so named is refused, since bootstrap prepares the other.
        shown = [(page, found) for page in pages + ("docs/PROVIDER-CHECKS.md", "docs/QUICKSTART.md")
                 for found in re.findall(r"<destination>/[^`\s|)]*", (V12 / page).read_text())]
        self.assertGreaterEqual(len(shown), 15)
        for page, found in shown:
            self.assertTrue(found.startswith("<destination>/<project>/instance"), page + ": " + found)
        for path in ("/.bootstrap.lock", "/state/…", "/repo/target.git", "/repo/workspace", "/repo/source-<worker_id>", "/workers/<worker_id>/storage"):
            self.assertIn("`<destination>/<project>/instance" + path + "`", stack.replace("\n", " "), path)
        self.assertIn("**Nothing expands a `~`**", stack)
        self.assertIn("**Every path you type is resolved once**", stack)
        named = [found for page in ("docs/RELEASING.md", "docs/BROKER-ACCOUNTS.md", "README.md")
                 for found in re.findall(r"just bootstrap \S+ (\S+)", (V12 / page).read_text())]
        self.assertEqual(named, ['"<project>"'])

    def test_an_upgrade_is_a_snapshot_and_just_deploy_in_place(self):
        recipes = just_recipes(V12 / "justfile")
        self.assertEqual(recipes["deploy"], (2, 2))
        self.assertEqual(recipes["instance"], (1, 1))          # the check alone: it prints the instance's directory
        self.assertEqual(recipes["promote"], (0, None))        # kept only to refuse, naming the project form
        for page in ("docs/STACK.md", "docs/RELEASING.md"):
            text = (V12 / page).read_text()
            # Guarded: a failed snapshot never reaches the deploy (run in test_deploy).
            # Round 8 (review r7, item 2 and C-a): THE NAME IS CHECKED FIRST, by the recipe that makes the deploy's
            # own check and prints the instance's real path; then the snapshot; then the deploy. Nothing in the
            # block reads the instances root, so both recipes read the one in the environment, and the page says
            # to export it (run in test_deploy, against the real recipe).
            self.assertIn('snapshots/$(date -u +%F)-pre-$VERSION" &&\njust deploy "$PROJECT" "$VERSION"\n', text, page)
            self.assertIn('\nINSTANCE=$(just instance "$PROJECT") &&\n"$INSTANCE/distro/baton-v12-stack" snapshot --instance "$INSTANCE/instance.json" \\\n', text, page)
            self.assertIn("export BATON_INSTANCES_ROOT=/absolute/path", text, page)
            self.assertNotIn("realpath", text, page)
            self.assertNotIn('BATON_INSTANCES_ROOT="$ROOT"', text, page)
            self.assertEqual([words for _, words in just_quotes(V12 / page) if "current" in " ".join(words)], [], page)
        stack = (V12 / "docs" / "STACK.md").read_text()
        quoted = [words for _, words in just_quotes(V12 / "docs" / "STACK.md") if words[0] in ("deploy", "channel", "releases", "promote")]
        self.assertGreaterEqual(len(quoted), 8)
        for words in quoted:
            least, most = recipes[words[0]]
            self.assertTrue(len(words) == 1 or least <= len(words) - 1 <= (most if most is not None else 99), words)
        self.assertIn("### Name the installation by its project", stack)
        self.assertIn("#### Upgrade in place: `just deploy`", stack)
        self.assertIn('ln -s -- 20261206T232154Z "${BATON_INSTANCES_ROOT:-$HOME/baton-instances}/<project>"', stack)
        self.assertIn("No command restores a snapshot yet", stack)
        self.assertIn("keeps no `-wal` or `-shm` file, so\nthere is none to restore", stack)
        # Review r2 (item 2): a shipped page may not name a source recipe, and the installed `upgrade` it named
        # in round 2 cannot run as written (it needs the new and the old executable at once, and its snapshot
        # is not named -pre-<version>). So the shipped pages say plainly that they give NO upgrade command
        # and name neither that one nor a bare `instance upgrade-runtime`. Round 4: the owner ruled on decision C
        # (2026-12-17): no command upgrades a release installation in place; a team moves to a later release by
        # `job export` and `job load` (Job 06C). The pages say that instead of "decision pending", and (06C, built)
        # point at INSTALL.md's "Move to a later release", which gives both commands.
        for page in (V12 / "docs" / "BROKER-ACCOUNTS.md", V12 / "INSTALL.md", V12 / "README.md"):
            shipped = page.read_text()
            self.assertNotIn("upgrade-runtime", shipped, page.name)
            self.assertNotIn("baton-v12-stack upgrade ", shipped, page.name)
        broker = (V12 / "docs" / "BROKER-ACCOUNTS.md").read_text()
        flat = lambda text: " ".join(text.split())                                      # noqa: E731
        ruled = ("(owner ruling 2026-12-17). A team moves to a later release by exporting its Jobs and loading them "
                 "into a fresh installation of that release (`job export`, then `job load`; ")
        # 07R (Drift 7): the broker page is written for any team and carries no ruling date.
        self.assertIn("**This page gives no upgrade command.** No command upgrades a release installation in place. "
                      + ruled.split(". ", 1)[1] + "INSTALL.md, \"Move to a later release\").", flat(broker))
        install = flat((V12 / "INSTALL.md").read_text())
        self.assertIn("This guide gives no command that upgrades it in place " + ruled + "see \"Move to a later release\" below).",
                      install)
        self.assertIn("## Move to a later release", install)
        for command in ('"$release_dir/distro/baton-v12-stack" job export --instance "$old_instance_dir/instance.json" \\', '"$baton" job load --instance "$selector" --input'):
            self.assertIn(command, install)
        for page in (V12 / "docs" / "BROKER-ACCOUNTS.md", V12 / "INSTALL.md", V12 / "docs" / "STACK.md"):
            self.assertNotIn("decision pending", page.read_text(), page.name)
        # Review r3: the packaged converting `upgrade` could not reach its own snapshot. The guide no longer
        # prescribes it and says what the owner ruled instead.
        self.assertNotIn("Store conversion: the new runtime's `upgrade`", stack)
        self.assertNotIn('baton-v12-stack" upgrade ', stack)
        self.assertNotIn("--worker-images \"$PLAN\"", stack)
        self.assertIn("#### A release that needs a store conversion", stack)
        self.assertIn("(#a-release-that-needs-a-store-conversion)", stack)
        self.assertIn("No upgrade in place crosses a store conversion, and this guide gives no command for one (owner "
                      "ruling 2026-12-17).", flat(stack))
        self.assertIn("`job export`, then `job load` (Job 06C). Export on the old instance, install the new version fresh and "
                      "load there ([INSTALL.md](../INSTALL.md#move-to-a-later-release)).", flat(stack))
        # Rule B (owner 2026-12-17): the guide states that a recipe takes the project name and never a path, the
        # one link a recipe follows, and the safe link removal.
        self.assertIn("**No recipe takes a path** (owner ruling 2026-12-17). A word with a `/` in it is refused as it "
                      "stands, and so is `..`: nothing in it is tidied, resolved or followed.", flat(stack))
        self.assertIn("An instance kept under another directory is selected by pointing `BATON_INSTANCES_ROOT` at the "
                      "directory that holds its project directory, and then by its project name.", flat(stack))
        self.assertIn("**This is the one link a recipe follows**: a link directly under the instances root, under a "
                      "project name, whose target is exactly the name of a timestamp directory beside it that holds an "
                      "installation.", flat(stack))
        self.assertNotIn("a path through the project link", flat(stack))
        self.assertNotIn("has a slash", flat(stack) + flat((V12 / "docs" / "RELEASING.md").read_text()))
        self.assertNotIn("selector before it follows any link", flat(stack))
        self.assertIn('pgrep -af -- "$LINK/"; [ $? -eq 1 ] && [ -L "$LINK" ] && rm -- "$LINK"', stack)
        self.assertNotIn("|| rm", stack)
        self.assertIn("`BATON_INSTANCES_ROOT` must be absolute as you typed it.", stack)
        # Review r3 (N1, N4): the guide states the project name, the validated root and that nothing names `current`.
        from tools import instance_name
        for page in (stack, (V12 / "docs" / "DESIGN.md").read_text()):
            self.assertIn("`" + instance_name.NAME.pattern + "`", page)
        self.assertIn("lowercase letters, digits, `.`, `_` and `-`", flat((V12 / "INSTALL.md").read_text()))
        self.assertIn("The root is resolved once to its real path, one component at a time, before anything under it "
                      "is read", flat(stack))
        # Round 7 (owner 2026-12-17: "we don't need rename feature, we can just say 'invalid name and explain why'"):
        # no page offers a rename or a migration of an installation, the guide states the one sentence a refusal
        # says with the pattern the code holds, and that a refusal prints the fixed form and nothing that was typed.
        self.assertIn("`current` is not a project name, and neither is a timestamp (`20261206T232154Z`); a real directory "
                      "named `current` is refused too, like any other invalid name.", flat(stack))
        self.assertIn("`invalid project name '<word>': <why> (a project name is one directory name matching "
                      + instance_name.PATTERN + ", not 'current')`", flat(stack))
        self.assertEqual(instance_name.invalid("Acme"), "invalid project name 'Acme': it does not start with a lowercase letter or a digit "
                         "(a project name is one directory name matching " + instance_name.PATTERN + ", not 'current')")
        self.assertIn("Nothing you typed is put back into a printed command", flat(stack))
        self.assertIn("Nothing renames or moves an installation (owner ruling 2026-12-17).", flat(stack))
        for page in ("docs/STACK.md", "docs/RELEASING.md", "docs/DESIGN.md", "INSTALL.md", "README.md", "docs/QUICKSTART.md", "docs/BROKER-ACCOUNTS.md"):
            text = (V12 / page).read_text()
            for gone in ("mv -- ", "ln -s -- <project>", "Rename it", "renamed installation", "to run instead", "is not refused again", "prints both exports"):
                self.assertNotIn(gone, text, page)
        self.assertIn("the whole word, and is not `current`. There is no path selector", flat((V12 / "docs" / "DESIGN.md").read_text()))
        self.assertNotIn("may point at a real\ndirectory that has such a name", stack)
        self.assertNotIn("### Select the current installation", stack)


def just_problems(path, recipes):
    problems = []
    for number, words in just_quotes(path):
        if words[0] not in recipes:
            problems.append("%s:%d: no recipe %s" % (path.name, number, words[0]))
            continue
        least, most = recipes[words[0]]
        given = [word for word in words[1:] if not (word.startswith("[") and word.endswith("]"))]
        if given and (len(given) < least or (most is not None and len(given) > most)):
            problems.append("%s:%d: just %s takes %d..%s operands, not %d" % (path.name, number, words[0], least, most, len(given)))
    return problems


class TheInstallGuideBuildsTheTeamImage(unittest.TestCase):
    """07K: a team starting from the release bundle alone finds, in INSTALL.md, how to build its own worker image
    on the release's provider image and switch its workers to it, and that a second instance reuses the broker.
    Every quoted command's verbs and flags are checked against the parser by EveryDocumentedCommandIsInstalled."""

    def test_the_guide_switches_workers_with_the_installed_command(self):
        guide = V12 / "INSTALL.md"
        text = guide.read_text()
        flat = " ".join(text.split())
        self.assertIn("## A team's own worker image (toolchain)", text)
        self.assertLess(text.index("## Add workers"), text.index("## A team's own worker image (toolchain)"))
        self.assertIn('docker build --build-arg BASE="$base_ref"', text)
        self.assertIn("ARG BASE\nFROM ${BASE}\n", text)
        quotes = [doc_argv(placeholders_whole(quoted)) for _, quoted, _ in doc_quotes(guide)]
        upgrades = [argv for argv in quotes if argv[:2] == ["pool", "upgrade-image"]]
        self.assertEqual(len(upgrades), 1, quotes)
        # The bundle ships no source checkout: the adapter comparison reads the release's own worker-context,
        # recorded in the plan (07T) and passed on from it.
        self.assertIn('plan_build=$cli_build plan_source="$release_dir/worker-context"', text)
        self.assertIn('"$plan_build" "$plan_source" >> "$plan.new"', text)
        self.assertIn('--source "$source"', text)
        leaves = installed_leaves()
        self.assertEqual(invocation_problems(upgrades[0], leaves), [])
        self.assertIn("A second instance on the same machine, run by the same user, reuses that existing broker: "
                      "never recreate it, move it or copy it.", flat)
        self.assertIn("The broker holds provider accounts and their logins only, and it is shared: instances that share "
                      "an account share its usage limits and credits, while models, reasoning levels, workers and the "
                      "tier map (`pool set-tier`, below) are set per instance.", flat)

    def test_the_stack_guide_points_at_the_one_set_of_instructions(self):
        stack = (V12 / "docs" / "STACK.md").read_text()
        section = stack.split("#### A team's own worker image (toolchain)\n", 1)[1].split("\n#### ", 1)[0]
        self.assertIn("(../INSTALL.md#a-teams-own-worker-image-toolchain)", section)
        for gone in ("```", "FROM ", "--source \"", "SOURCE_CHECKOUT", "baton-v12-worker:"):
            self.assertNotIn(gone, section)
        self.assertIn("\n## A team's own worker image (toolchain)\n", (V12 / "INSTALL.md").read_text())

    # SIMULATED `pool upgrade-image`: the rules of worker_image_upgrade.upgrade (316-337) that decide a replay. A
    # pending selection other than this one refuses (exit 2); with none pending, a worker already on the image is
    # `unchanged`, one not on --from-image refuses; otherwise the selection is made pending, then applied and
    # cleared. A switch made or found `unchanged` writes its plan markers through the REAL `mark_plans` (07T r4: the
    # CLI alone writes them). INTERRUPT=<where>:<worker> stops once: `during` leaves the selection pending (the
    # command is killed), `after` kills the pasted block after the switch; `check:` kills `pool check`.
    STAND_IN = r'''#!/usr/bin/env python3
import json, os, signal, sys
from tools.worker_image_upgrade import mark_plans
state = os.environ["STAND_IN_STATE"]
held = json.load(open(state + "/state.json"))
def save():
    json.dump(held, open(state + "/state.json", "w"))
    workers = [{"worker_id": w, "deployment": {"image_digest": i}} for w, i in sorted(held["current"].items())]
    json.dump({"workers": workers}, open(state + "/instance/deployment.json", "w"))
def interrupt(where):
    path = state + "/interrupt"
    if os.path.exists(path) and open(path).read() == where:
        os.unlink(path)
        return True
    return False
argv = sys.argv[1:]
open(state + "/calls", "a").write(" ".join(argv[:2]) + "\n")
if argv[:2] == ["pool", "check"]:
    sys.exit(130 if interrupt("check:") else 0)
words = dict(zip(argv[2::2], argv[3::2]))
worker, selection = words["--worker-id"], [words[k] for k in ("--worker-id", "--from-image", "--image", "--cli-build", "--source")]
chosen = dict(zip(("worker", "from_image", "image", "cli_build", "source"), selection))
if held["pending"] is not None:
    if held["pending"] != selection:
        print("refused: another image upgrade is pending; retry its exact selection", file=sys.stderr)
        sys.exit(2)
else:
    if held["current"][worker] == words["--image"]:
        mark_plans(state + "/instance", chosen)
        print("unchanged  worker already configured for selected image and CLI build")
        sys.exit(0)
    if held["current"][worker] != words["--from-image"]:
        print("refused: current worker image differs from --from-image", file=sys.stderr)
        sys.exit(2)
    held["pending"] = selection
    save()
    if interrupt("during:" + worker):
        sys.exit(130)
held["current"][worker], held["pending"] = words["--image"], None
save()
mark_plans(state + "/instance", chosen)
open(state + "/switched", "a").write(worker + "\n")
if interrupt("after:" + worker):
    os.kill(os.getppid(), signal.SIGKILL)
'''

    WORKERS = ("claude-team-impl", "claude-team-middle", "claude-team-review")
    OLD, NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64

    def pool(self, top, workers):
        """The instance's deployment.json: `workers` of provider claude, plus a codex worker and a worker with no
        provider contract, which a claude switch never names."""
        import json
        claude = {"provider_contract": {"selection": {"provider": "claude"}}}
        rows = [{"worker_id": w, "deployment": dict(claude, image_digest=self.OLD)} for w in workers]
        rows += [{"worker_id": "codex-team-review", "deployment": {"image_digest": self.OLD,
                                                                   "provider_contract": {"selection": {"provider": "codex"}}}},
                 {"worker_id": "team-integration", "deployment": {"image_digest": self.OLD}}]
        (top / "instance" / "deployment.json").write_text(json.dumps({"workers": rows}))

    def paste(self, top, *, build=0, building=True, workers=WORKERS, image=NEW):
        """INSTALL.md's blocks (the pool holding WORKERS), PASTED into bash: docker is a recording stand-in, the
        installed command is STAND_IN, python3 is real. Returns (exit, calls since the last paste).

        07R (D6): the guide builds, then the team runs its own check (a placeholder command, not pasted here), then
        switches. `building` pastes the variables, the build and, only when it succeeded, the switch; a replay
        (`building=False`) pastes the variables and the switch again, as the guide says."""
        text = (V12 / "INSTALL.md").read_text().split("## A team's own worker image (toolchain)\n", 1)[1]
        blocks = re.findall(r"```sh\n(.*?)```", text.split("\n## ", 1)[0], re.S)
        self.assertEqual(len(blocks), 4)
        self.assertIn("docker build", blocks[1])
        self.assertIn('--user "$runtime_uid:$group" --group-add "$group"', blocks[2])
        self.assertIn("for worker in $workers; do", blocks[3])
        switch = blocks[3]
        # 08A (D47): the block reads the pool, so the pool is what holds `workers` (a later one joins it there).
        self.pool(top, workers)
        if building:
            switch = blocks[1] + "[ $? -eq 0 ] || exit 1\n" + switch
        (top / "bin").mkdir(exist_ok=True)
        (top / "bin" / "docker").write_text("#!/bin/sh\necho \"docker $*\" >> '%s/calls'\ncase \"$1\" in build) exit %d;; "
                                            "image) echo %s;; esac\n" % (top, build, image))
        (top / "bin" / "baton-v12-stack").write_text(self.STAND_IN.replace("#!/usr/bin/env python3", "#!" + sys.executable, 1))
        for name in ("docker", "baton-v12-stack"):
            (top / "bin" / name).chmod(0o755)
        setup = ('project=acme; image_state="%s/images"; instance_dir="%s/instance"; selector="$instance_dir/instance.json"; '
                 'release_dir="%s/release"; baton="%s/bin/baton-v12-stack"; team_dir="$HOME/baton/$project"\n'
                 % (top, top, top, top))
        done = subprocess.run(["bash"], input=setup + blocks[0] + switch, text=True, capture_output=True, timeout=60,
                              env={"HOME": str(top / "home"), "STAND_IN_STATE": str(top),
                                   "PYTHONPATH": os.pathsep.join(str(V12 / "python" / one) for one in ("", "src")),
                                   "PATH": str(top / "bin") + os.pathsep + os.environ["PATH"]})
        calls = (top / "calls").read_text().splitlines() if (top / "calls").exists() else []
        (top / "calls").unlink(missing_ok=True)
        return done.returncode, calls, done.stderr

    def instance(self, top):
        import json
        (top / "images").mkdir()
        (top / "images" / "worker-images.json").write_text(json.dumps(
            {"providers": {"claude": {"reference": "baton-v12-worker:claude-0", "cli_build": "2.1.0"}}}))
        (top / "instance").mkdir()
        (top / "state.json").write_text(json.dumps({"current": {w: self.OLD for w in self.WORKERS}, "pending": None}))
        # 07T: the plan is recorded under the instance, where `pool check` reads it.
        return top / "instance" / "config" / "image-switches" / "claude-1.plan"

    def test_07R_the_check_runs_each_tool_as_the_instance_runtime_uid_with_the_workspace_group(self):
        """07R (Drift 31/32, P10): a Run runs as the instance's recorded runtime uid with the workspace group, not
        the image's USER 65532; the guide's check, pasted, reads both from the instance and runs the tool that way."""
        import json
        import tempfile
        text = (V12 / "INSTALL.md").read_text().split("## A team's own worker image (toolchain)\n", 1)[1]
        check = re.findall(r"```sh\n(.*?)```", text.split("\n## ", 1)[0], re.S)[2]
        self.assertNotIn("65532", check)
        self.assertIn("USER 65532:65532", text)                       # the image's own final USER stays
        flat = " ".join(text.split())
        self.assertIn("a file left `0600` by 65532 is unreadable to it", flat)
        # Review r3 (rule: the gate environment exactly as the code delivers it), each name from its source.
        self.assertIn("`env -i` drops the image's own `ENV`", flat)
        self.assertIn("Nothing else: no `ENV` the image sets reaches it", flat)
        worker = (V12 / "worker" / "verification_isolation.py").read_text()      # the names, from their source
        for variable in ("MOUNTINFO_VARIABLE", "ACCOUNTING_VARIABLE"):
            self.assertIn("`" + re.search(variable + r' = "([A-Z_]+)"', worker).group(1) + "`", flat)
        self.assertIn('"PATH": "/usr/local/bin:/usr/bin:/bin"', (V12 / "worker" / "claude_agent.py").read_text())
        for said in ("PATH=/usr/local/bin:/usr/bin:/bin", "`PYTHONPATH` only when"):
            self.assertIn(said, flat)
        with tempfile.TemporaryDirectory() as held:
            top = Path(held)
            (top / "instance").mkdir()
            (top / "bin").mkdir()
            profile = {"provider_contract": {"runtime_profile": {"runtime_uid": 1000}}}
            (top / "instance" / "deployment.json").write_text(json.dumps({"workers": [
                {"worker_id": w, "deployment": profile} for w in ("impl", "review")]}))
            (top / "instance" / "install-inputs.json").write_text(json.dumps({"workers": [
                {"worker_id": w, "deployment": {"workspace_group": 4242}} for w in ("impl", "review")]}))
            (top / "bin" / "docker").write_text("#!/bin/sh\necho \"docker $*\" >> '%s/calls'\n" % top)
            (top / "bin" / "docker").chmod(0o755)
            done = subprocess.run(["bash", "-e"], input='instance_dir="%s/instance"; team_image=team:1\n' % top + check,
                                  text=True, capture_output=True, timeout=60,
                                  env={"PATH": str(top / "bin") + os.pathsep + os.environ["PATH"]})
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual((top / "calls").read_text().splitlines(),
                             ["docker run --rm --read-only --tmpfs /tmp:exec --user 1000:4242 --group-add 4242 "
                              "--entrypoint /usr/bin/env team:1 -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/tmp "
                              "TMPDIR=/tmp make --version"])

    def test_a_failed_build_or_refused_switch_stops_before_pool_check(self):
        """Review r1 C1, C2: the directory is the project's; a failure never reaches `pool check`."""
        import tempfile
        with tempfile.TemporaryDirectory() as held:
            top = Path(held)
            plan = self.instance(top)
            code, calls, _ = self.paste(top, build=1)
            self.assertNotEqual(code, 0)
            self.assertFalse(plan.exists())
            self.assertEqual([one.split()[:2] for one in calls], [["docker", "build"]])
            self.assertEqual(plan.parent, top / "instance" / "config" / "image-switches")
            (top / "state.json").write_text((top / "state.json").read_text().replace(self.OLD, "sha256:" + "c" * 64, 1))
            code, calls, said = self.paste(top)
            self.assertEqual(code, 2, said)
            self.assertNotIn("pool check", calls)
            self.assertFalse((top / "switched").exists())

    def test_an_interruption_at_every_position_replays_to_exit_0_switching_each_worker_once(self):
        """Review r1/r2 C3: the operands are recorded once; a replay resumes at the first unfinished worker, never
        re-sends a finished one while another's selection is pending. Interrupted during each worker's switch
        (selection pending), after each switch before its marker, and during `pool check`."""
        import json
        import tempfile
        positions = [("during:" + w) for w in self.WORKERS] + [("after:" + w) for w in self.WORKERS] + ["check:"]
        for where in positions:
            with self.subTest(where=where), tempfile.TemporaryDirectory() as held:
                top = Path(held)
                plan = self.instance(top)
                (top / "interrupt").write_text(where)
                code, calls, said = self.paste(top)
                self.assertNotEqual(code, 0, said)
                self.assertFalse((top / "interrupt").exists(), "the interruption never fired")
                if where != "check:":
                    self.assertNotIn("pool check", calls)
                recorded = plan.read_text()
                # The interrupted switch already published or left pending the new image: a reread would differ.
                code, calls, said = self.paste(top, building=False)
                self.assertEqual(code, 0, said)
                self.assertEqual(plan.read_text(), recorded)
                self.assertFalse([one for one in calls if one.startswith("docker")], calls)
                self.assertEqual(calls[-1], "pool check")
                state = json.loads((top / "state.json").read_text())
                self.assertEqual((state["current"], state["pending"]), ({w: self.NEW for w in self.WORKERS}, None))
                self.assertEqual(sorted((top / "switched").read_text().split()), sorted(self.WORKERS))
                self.assertEqual(recorded, "".join("%s %s %s 2.1.0 %s/release/worker-context\n" % (w, self.OLD, self.NEW, top)
                                                   for w in self.WORKERS))
                for w in self.WORKERS:
                    self.assertTrue(Path(str(plan) + "." + w + ".done").exists(), w)
                # A third paste changes nothing and switches nothing.
                code, calls, _ = self.paste(top, building=False)
                self.assertEqual((code, calls), (0, ["pool check"]))
                self.assertEqual(sorted((top / "switched").read_text().split()), sorted(self.WORKERS))

    def test_07T_a_worker_added_later_joins_the_existing_plan(self):
        """07T (Drift 20): a later worker needs no new team tag. Pasting the same block once it is in the pool
        appends its line (its current image read then, the plan's image, build and source kept), leaves the recorded
        lines and the finished workers alone, and switches only it. The worker inspection is not repeated."""
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as held:
            top = Path(held)
            plan = self.instance(top)
            code, calls, said = self.paste(top, workers=self.WORKERS[:2])
            self.assertEqual(code, 0, said)
            first = plan.read_text()
            self.assertEqual(len(first.splitlines()), 2)
            self.assertEqual(sorted((top / "switched").read_text().split()), sorted(self.WORKERS[:2]))
            # The team image tag now names another image and the shell another CLI build (review r1 item 2): a
            # joining worker still takes the plan's recorded image, build and worker-context.
            images = top / "images" / "worker-images.json"
            images.write_text(images.read_text().replace('"2.1.0"', '"2.9.9"'))
            code, calls, said = self.paste(top, building=False, image="sha256:" + "d" * 64)
            self.assertEqual(code, 0, said)
            self.assertFalse([one for one in calls if one.startswith("docker")], calls)
            self.assertEqual(plan.read_text(), first + "%s %s %s 2.1.0 %s/release/worker-context\n"
                             % (self.WORKERS[2], self.OLD, self.NEW, top))
            self.assertEqual(calls, ["pool upgrade-image", "pool check"])
            self.assertEqual(sorted((top / "switched").read_text().split()), sorted(self.WORKERS))
            state = json.loads((top / "state.json").read_text())
            self.assertEqual(state["current"], {w: self.NEW for w in self.WORKERS})

    def test_the_stand_in_refuses_a_replay_that_ignores_the_markers(self):
        """The repro of review r2: without the markers, a replay re-sends worker one while worker two's selection
        is pending, and the command refuses it (exit 2). The stand-in must reproduce that to prove the fix."""
        import tempfile
        with tempfile.TemporaryDirectory() as held:
            top = Path(held)
            plan = self.instance(top)
            (top / "interrupt").write_text("during:" + self.WORKERS[1])
            self.assertNotEqual(self.paste(top)[0], 0)
            Path(str(plan) + "." + self.WORKERS[0] + ".done").unlink()
            code, calls, said = self.paste(top, building=False)
            self.assertEqual(code, 2, said)
            self.assertIn("another image upgrade is pending", said)

    def test_08A_the_switch_takes_every_worker_of_its_provider_from_the_pool(self):
        """08A (PushCoin D47): the block names no worker; pasted as is, it plans and switches every worker of
        `$provider` in the instance's deployment.json, and no worker of another provider or with no provider."""
        import tempfile
        text = (V12 / "INSTALL.md").read_text().split("## A team's own worker image (toolchain)\n", 1)[1]
        switch = re.findall(r"```sh\n(.*?)```", text.split("\n## ", 1)[0], re.S)[3]
        for name in self.WORKERS + ("codex-team-review",):
            self.assertNotIn(name, switch)
        # Review r1 EDGE: a worker re-added under a removed worker's name would be skipped by the old marker.
        self.assertIn("A worker removed and added again under the same name is a new worker that the plan's marker "
                      "would skip: switch it with a new `team_tag`.", " ".join(text.split()))
        with tempfile.TemporaryDirectory() as held:
            top = Path(held)
            plan = self.instance(top)
            code, calls, said = self.paste(top)
            self.assertEqual(code, 0, said)
            self.assertEqual([one.split()[0] for one in plan.read_text().splitlines()], list(self.WORKERS))
            self.assertEqual(calls[-1 - len(self.WORKERS):], ["pool upgrade-image"] * len(self.WORKERS) + ["pool check"])
            self.assertEqual(sorted((top / "switched").read_text().split()), sorted(self.WORKERS))

    def test_08A_a_pool_without_the_provider_stops_before_any_switch(self):
        """08A: a provider with no worker in the pool stops the block, naming the provider, before a plan is
        written or `pool check` runs (an empty plan would switch nothing and still report the pool checked)."""
        import tempfile
        with tempfile.TemporaryDirectory() as held:
            top = Path(held)
            plan = self.instance(top)
            code, calls, said = self.paste(top, workers=())
            self.assertNotEqual(code, 0)
            self.assertIn("the pool has no claude worker", said)
            self.assertFalse(plan.exists())
            self.assertEqual([one for one in calls if not one.startswith("docker")], [])


class TheInstallGuideSaysWhyTheProjectNameChanges(unittest.TestCase):
    """08A (PushCoin D48): "Move to a later release" says why a fresh install takes a new project name, and the
    reason is the installer's own: the old instance keeps its directory, and `instance bootstrap` refuses a
    destination that already holds a runtime, in the words the guide quotes."""

    QUOTED = "there is already a runtime at ...; nothing here upgrades a deployment in place"

    def test_the_guide_quotes_the_refusal_the_installer_prints_for_a_taken_name(self):
        import tempfile
        from tools import bootstrap, instance
        section = (V12 / "INSTALL.md").read_text().split("## Move to a later release\n", 1)[1].split("\n## ", 1)[0]
        flat = " ".join(section.split())
        self.assertIn("The old name is still taken", flat)
        self.assertIn('("' + self.QUOTED + '")', flat)
        self.assertIn("Baton has no command that retires an instance", flat)
        with tempfile.TemporaryDirectory() as held:
            destination = os.path.join(os.path.realpath(held), "pushcoin", "instance")
            places = instance.layout(destination)
            os.makedirs(places["distro"])
            with self.assertRaises(bootstrap.BootstrapRefusal) as refused:
                bootstrap.custody(places, destination)
        before, after = self.QUOTED.split(" ...")
        said = str(refused.exception)
        self.assertTrue(said.startswith(before + " " + places["distro"] + after), said)


class TheInstallGuideNamesTheCreationReplyIds(unittest.TestCase):
    """08A (PushCoin D49, D50): "Register the project and create the first Run" names which member of the creation
    reply is the Job ID and which the first Run's (the reply is unchanged: `work_id` is the Job, `job_id` the Run;
    tests/tools/test_release_onboarding.py drives `job status` with each), and says what status shows before the
    provider's first turn reports, in the producer's one wording."""

    def section(self):
        text = (V12 / "INSTALL.md").read_text().split("## Register the project and create the first Run\n", 1)[1]
        return " ".join(text.split("\n## ", 1)[0].split())

    def test_the_guide_says_work_id_is_the_job_and_job_id_the_first_run(self):
        flat = self.section()
        self.assertIn("its `work_id` is the Job ID (`<8 hex>-W<n>`, the `J` that `job` commands take", flat)
        self.assertIn("its `job_id` is the UUID of the Job's first Run", flat)
        self.assertNotIn("names no separate Run ID", flat)
        created = (V12 / "python" / "src" / "baton_v12" / "job_manager" / "creation.py").read_text()
        self.assertIn('answer = documents.template_job_created(\n        job_id=operands["job_id"], work_id=operands["work_id"],', created)

    def test_the_guide_says_attribution_is_pending_until_assessed_in_the_producers_words(self):
        """08A (D50, review r1): each pending reason the guide lists is the producer's own text."""
        from baton_v12.worker_manager import model_attribution
        flat = self.section()
        self.assertIn("status shows its model attribution and reported identity as `pending: ...`", flat)
        reasons = "; ".join(model_attribution.AWAITING[state][1][len("pending: "):] for state in ("not-started", "running", "handed-in"))
        self.assertIn("(" + reasons + "). That is expected, not a fault.", flat)
        self.assertNotIn("no turn reported", flat)

    def test_a_pending_creation_reply_names_only_the_run(self):
        """Review r1 EDGE: a serving manager's pending reply carries `job_id` alone (tools/job_manager.py)."""
        flat = self.section()
        self.assertIn("replies `\"state\": \"pending\"` with `job_id` alone", flat)
        source = (V12 / "python" / "tools" / "job_manager.py").read_text()
        self.assertIn('json.dump({"schema": PENDING_SCHEMA, "state": "pending",\n               "request_id": held["request_id"], "job_id": held["job_id"],', source)


class TheFinishPageWorksOneIntegrationSequence(unittest.TestCase):
    """08A (PushCoin D52): finish-and-archive.md works one sequence -- candidate diff, one commit per Job,
    record-integration, finish -- for two Jobs from one base, the second with --reference refs/heads/main, owner
    edits as a separate commit, then `instance repository update`; `job integrated` and `job mark-done` are marked
    low-level there and in their help."""

    def test_the_page_orders_the_sequence_for_two_jobs_from_one_base(self):
        flat = " ".join((V12 / "docs" / "effective_baton" / "finish-and-archive.md").read_text().split())
        steps = ["job candidate 0AB --instance I --diff /tmp/0AB.diff", "git -C /srv/project write-tree",
                 "git -C /srv/project commit -m 'First change (0AB)'", "job record-integration 0AB --instance I --candidate <0AB head>",
                 "job candidate 0AC --instance I --diff /tmp/0AC.diff",
                 "git -C /srv/project commit -m 'Second change (0AC)'",
                 "--repository /srv/project --reference refs/heads/main",
                 "Each `job record-integration` above closed its Job `satisfying` and archived it",
                 "An edit of your own (a fix-up, a rename, a merge resolution) is a separate commit after it",
                 "instance repository update --instance I", "`job integrated` and `job mark-done` are low-level"]
        at = [flat.index(one) for one in steps]
        self.assertEqual(at, sorted(at))
        self.assertNotIn("0AB --instance I --candidate <0AB head> --commit <the new main commit> --repository /srv/project "
                         "--reference", flat)       # the first Job, still on its base, needs no --reference

    def test_help_marks_integrated_and_mark_done_low_level(self):
        from tools import cli_renames
        purposes = {row.new: row.purpose for row in cli_renames.RENAMES if row.purpose}
        for verb in (("job", "integrated"), ("job", "mark-done")):
            self.assertTrue(purposes[verb].startswith("Low-level: "), purposes[verb])
            self.assertIn("`job record-integration`, which closes and archives the Job", purposes[verb])
        self.assertIn("base, head, tree, author", purposes[("job", "candidate")])


class TheHowToPagesNameTheirFlags(unittest.TestCase):
    """07T (Drift 6): each effective_baton how-to page spells the commands it describes in full, with their flags,
    instead of deferring to `--help`. Every full quote parses completely through the router
    (EveryDocumentedCommandIsInstalled), and every `noun verb` a page names is spelled in full on some page."""

    def test_every_how_to_page_quotes_its_commands_with_their_flags(self):
        leaves, nouns = installed_leaves(), stack_nouns()
        pages = sorted(page for page in (V12 / "docs" / "effective_baton").glob("*.md") if page.name != "README.md")
        self.assertGreaterEqual(len(pages), 4)
        full, named = {}, []
        for page in pages:
            # A `--help` quote defers to the parser: it names no flag the page describes.
            quotes = [argv for argv in (doc_argv(placeholders_whole(quoted)) for _, quoted, _ in doc_quotes(page))
                      if "--help" not in argv]
            self.assertTrue(quotes, page.name + " quotes no full command")
            for argv in quotes:
                self.assertEqual(invocation_problems(argv, leaves), [], (page.name, argv))
                self.assertTrue([word for word in argv if word.startswith("--")], (page.name, argv))
                full.setdefault(tuple(argv[:2]), page.name)
            named += [(page.name, tuple(words[:2])) for words in map(str.split, re.findall(r"`([^`]+)`", page.read_text()))
                      if len(words) > 1 and words[0] in nouns]
        self.assertEqual([one for one in named if one[1] not in full], [])
        self.assertIn(("job", "schedule"), full)


class LivingDocsStateNoReleaseVersion(unittest.TestCase):
    """07K (owner rule 2026-12-19): a living page states no concrete Baton version (`12.0.0`, `rc.13`):
    one goes stale with the next patch, which must change only the VERSION file. A page says "this release" or the
    placeholder `12.<release>.<patch>`. Only a marked history section keeps its versions: the lines between
    `<!-- version-history: begin -->` and `<!-- version-history: end -->`, on a page listed in MARKED."""

    MARKED = {"docs/RELEASING.md"}
    # A release has no rc form (owner): any `-rc` suffix or `rc.<n>`, concrete or placeholder, is a version too.
    VERSION = re.compile(r"(?<![\d.])12\.\d+\.\d+(?!\d)|-rc\b|(?<![\w.])rc\.(?:\d|<)")
    BEGIN, END = "<!-- version-history: begin -->", "<!-- version-history: end -->"

    def pages(self):
        from tools import release
        living = {V12 / "INSTALL.md", V12 / "README.md", *(V12 / "docs").rglob("*.md")}
        living |= {(V12.parent / page).resolve() for page, _ in release.SHIPPED_DOCS}
        return sorted(living)

    def problems(self, name, text):
        """(problems, versions kept in marked sections) of one page."""
        problems, kept, inside = [], 0, False
        for number, line in enumerate(text.splitlines(), 1):
            if line.strip() in (self.BEGIN, self.END):
                if name not in self.MARKED:
                    problems.append("%s:%d: a version-history marker on a page not listed in MARKED" % (name, number))
                elif inside == (line.strip() == self.BEGIN):
                    problems.append("%s:%d: unbalanced version-history marker" % (name, number))
                inside = line.strip() == self.BEGIN
                continue
            for found in self.VERSION.finditer(line):
                if inside and name in self.MARKED:
                    kept += 1
                else:
                    problems.append("%s:%d: %s" % (name, number, found.group(0)))
        if inside:
            problems.append(name + ": a version-history section is never ended")
        return problems, kept

    def test_no_living_page_names_a_concrete_version_outside_its_history(self):
        pages = self.pages()
        self.assertGreater(len(pages), 20)
        problems, kept = [], {}
        for page in pages:
            name = os.path.relpath(page, V12)
            found, kept[name] = self.problems(name, page.read_text())
            problems += found
        self.assertEqual(problems, [], "\n".join(problems))
        # The exemption is real and used: RELEASING.md keeps its release history, and only there.
        self.assertGreater(kept["docs/RELEASING.md"], 0)
        releasing = (V12 / "docs" / "RELEASING.md").read_text()
        self.assertEqual((releasing.count(self.BEGIN), releasing.count(self.END)), (1, 1))
        self.assertIn(self.BEGIN + "\n## Release history\n", releasing)
        # INSTALL's move note tells the open-after-integration case by its behaviour, so INSTALL keeps no history.
        install = (V12 / "INSTALL.md").read_text()
        self.assertNotIn(self.BEGIN, install)
        self.assertIn("still\nshows a Job open after `job record-integration` recorded its commit", install)

    def test_the_scan_flags_concrete_versions_and_spares_placeholders(self):
        for text in ("baton 12.0.0 (3c0dd082)", "VERSION=" + release_fixture.EXAMPLES[0], "the rc.13 batch", "12.0.0-rc.11", "v12.3.1.",
                     "12.<release>.<patch>-rc.<n>", "a `-rc` build", "rc.<n>"):
            self.assertIsNotNone(self.VERSION.search(text), text)
        for text in ("baton 12.<release>.<patch>", "release-<version>", "2026-12-18", "no release-candidate suffix",
                     "baton-v12-stack", "Node.js 18", "python3.12", "192.12.0.1", "src.rc.1x", "~/.bashrc", "--rcfile"):
            self.assertIsNone(self.VERSION.search(text), text)

    def test_only_a_marked_history_section_keeps_a_version(self):
        history = self.BEGIN + "\n## Release history\n- `12.0.0-rc.1` was cut.\n" + self.END + "\n"
        self.assertEqual(self.problems("docs/RELEASING.md", "Versions look like `12.<release>.<patch>`.\n" + history), ([], 2))
        said, _ = self.problems("docs/RELEASING.md", "Versions look like `12.0.0-rc.1`.\n" + history)
        self.assertEqual(said, ["docs/RELEASING.md:1: 12.0.0", "docs/RELEASING.md:1: -rc"])
        said, _ = self.problems("docs/RELEASING.md", history + "Deploy `VERSION=%s`.\n" % release_fixture.EXAMPLES[0])
        self.assertEqual(said, ["docs/RELEASING.md:5: " + release_fixture.EXAMPLES[0]])
        said, _ = self.problems("docs/RELEASING.md", self.BEGIN + "\n- rc.13\n")
        self.assertEqual(said, ["docs/RELEASING.md: a version-history section is never ended"])
        said, _ = self.problems("docs/STACK.md", history)
        self.assertEqual(len(said), 4, said)
        self.assertIn("docs/STACK.md:3: 12.0.0", said)


class ThePinnedHandlerRulesHold(unittest.TestCase):
    """04M round 2: each handler rule the docs check applies is what the
    handler does, so the table cannot claim a rule the command lacks."""

    def test_admission_controls_refuse_without_a_request_id(self):
        from unittest import mock
        from tools import admission_control
        required, _ = handler_rules()
        self.assertIn(("scheduler", "drain"), required)
        self.assertNotIn(("scheduler", "drain-status"), required)
        for leaf, command in _admission_rows().items():
            if leaf not in required:
                continue
            out = io.StringIO()
            with mock.patch.object(admission_control.instance, "read", return_value={"destination": "/nonexistent"}), \
                    mock.patch.object(admission_control.instance, "verify"), \
                    mock.patch.object(admission_control.instance, "layout", return_value={}):
                code = admission_control.main(["--instance", "I"], stream=out, command=command)
            self.assertEqual(code, 2, leaf)
            self.assertIn("supply --request-id", out.getvalue(), leaf)
        self.assertIn({"--epoch"}, required[("scheduler", "resume")])
        self.assertIn('raise ValueError("resume requires the observed --epoch")', inspect.getsource(admission_control.main))

    def test_thread_actions_other_than_answer_refuse_standing(self):
        from tools import job_thread
        _, refused = handler_rules()
        for (_, _, action), names in refused.items():
            self.assertEqual(names, {"--standing"})
            with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
                job_thread.main([action, "--instance", "I", "--job", "R", "--request-id", "K", "--body", "B", "--standing"])
            self.assertIn("--standing applies to a targeted answer", said.getvalue())


class TheDesignTableNamesInstalledCommands(unittest.TestCase):
    """01L S6d review: every command DESIGN §15 states as installed is served by
    the installed parser with the positionals and options the row shows."""

    def test_every_installed_quote_matches_its_parser(self):
        leaves = installed_leaves()
        quotes = design_installed_quotes()
        self.assertGreater(len(quotes), 80)
        problems = [problem for row, quote in quotes for problem in quote_problems(row, quote, leaves)]
        self.assertEqual(problems, [], "\n".join(problems))

    def test_the_check_catches_a_positional_the_parser_does_not_take(self):
        self.assertEqual(usage_of(("attempt", "logs", "locators"))[0], [])
        self.assertEqual(usage_of(("job", "replace-run"))[0], ["J"])
        self.assertIn("--attempt", usage_of(("attempt", "logs"))[1])
        leaves = installed_leaves()
        # The two rows the round-1 review found are caught as they stood.
        self.assertIn("takes no positional A", " ".join(quote_problems("logs", "attempt logs locators A", leaves)))
        self.assertIn("positional A is <status-document.json>",
                      " ".join(quote_problems("diagnostics", "attempt diagnostics A", leaves)))
        self.assertIn("no option --expect-job", " ".join(quote_problems("x", "job replace-run J --expect-job R", leaves)))
        self.assertEqual(quote_problems("ok", "attempt logs --logs L --attempt A read", leaves), [])


# 05A (owner ruling 2026-12-16): user vocabulary is Job and Run only.
FORMER = re.compile(r"\bWorks?\b|\barchive-work\b|\brestore-work\b|\bstart-work\b")
# The modules whose refusals an owner reads straight from a command, and the
# Authority, whose refusals every Job verb relays.
REFUSING = ("tools/cli_renames.py", "tools/stack_command.py", "tools/instance.py", "tools/job_command.py",
            "tools/job_finish.py", "tools/job_archive_command.py", "tools/disposition_command.py",
            "tools/manual_job.py", "tools/job_manager.py", "tools/start_work.py", "tools/host_phase.py",
            "tools/dossier_command.py", "tools/owner_phase_start.py", "tools/integration_bundle.py",
            "tools/runtime_upgrade.py", "tools/item_selector.py", "tools/job_integration_command.py",
            "tools/job_cancellation.py", "tools/job_capture_command.py")
_REFUSERS = {"_refuse", "refuse", "InstanceRefusal", "CommandRefusal", "ContractRefusal", "Refusal",
             "diagnostic", "error", "_refused", "print"}


class TheUserVocabularyIsJobAndRun(unittest.TestCase):
    """A scan over the installed `--help` of every command and the refusal
    catalogs finds no former word. Allowed: a renamed (refused) spelling where
    a listing names it beside its new one; persisted ids are values (e.g.
    `9f4c835e-W12`, an evidence kind `work`), never these words."""

    def test_installed_help_says_job_and_run(self):
        import json
        from tools import cli_renames
        moved = {word for row in cli_renames.RENAMES for word in row.old}
        inventory = json.loads((V12 / "python" / "tests" / "fixtures" / "command-entry-points.json").read_text())
        found = []
        for words in [entry["argv"] for entry in inventory] + [[noun] for noun in stack_command.COMMANDS] + [[]]:
            for line in installed_help(words).splitlines():
                hits = FORMER.findall(line)
                listed = "Renamed:" in line or line.split()[:1] and line.split()[0] in moved
                if hits and not (listed and set(hits) <= moved):
                    found.append(" ".join(words) + ": " + line.strip())
        self.assertEqual(sorted(set(found)), [])

    def test_every_rename_and_flag_refusal_names_only_job_and_run(self):
        from tools import cli_renames
        run = "11111111-1111-4111-8111-111111111111"
        for row in cli_renames.RENAMES:
            if not row.old:
                continue
            argv = [*row.old, *([row.flag, "0AB"] if row.flag else []), "--instance", "/missing/i.json", "--request-id", "op-1"]
            said = cli_renames.refusal(argv) or ""
            with self.subTest(old=row.old):
                self.assertTrue(said, argv)
                # The refused spelling is quoted once; the fix it names is the new vocabulary.
                self.assertEqual(FORMER.findall(said.split("` is now `", 1)[-1]), [], said)
        for leaf, old, new, _, _ in cli_renames.FLAGS:
            said = cli_renames.flag_refusal([*leaf, run, old, "x"])
            self.assertIn("is now `" + new + "`", said)
            self.assertEqual(FORMER.findall(said), [], said)

    def test_the_refusal_catalogs_say_job_and_run(self):
        found = []
        pages = [V12 / "python" / name for name in REFUSING] + sorted((V12 / "python" / "src" / "baton_v12" / "authority").glob("*.py"))
        for page in pages:
            for node in ast.walk(ast.parse(page.read_text())):
                if not isinstance(node, ast.Call):
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
                if name not in _REFUSERS:
                    continue
                for held in ast.walk(node):
                    if isinstance(held, ast.Constant) and type(held.value) is str and FORMER.search(held.value):
                        found.append(page.name + ":" + str(held.lineno) + ": " + held.value.strip()[:80])
        self.assertEqual(found, [])


class EveryPrintedRecipeRunsFromTheRepositoryRoot(unittest.TestCase):
    """061 review r2 (R3): every `just ...` line a tool prints runs from the repository root.

    The repository root has its own justfile (v11's `start`, `stop` and `status`, and no `deploy`, `releases`
    or `setup`), so a bare `just deploy ...` printed by a v12 tool is a dead end there, and a bare `just stop`
    reaches another product. One function makes every such line, `tools.instance_name.command`, naming the
    v12 justfile by absolute path; this reads all of `tools/`, finds every recipe handed to it, asks `just
    --show` for each FROM THE REPOSITORY ROOT, and holds the remaining bare mentions to a named list."""

    TOOLS = V12 / "python" / "tools"
    JUSTFILE = V12 / "justfile"
    MAKERS = ("_just", "command", "_lifecycle")
    # Bare `just <recipe>` text that is not a line for the operator to run where they stand, and why.
    BARE = {
        ("bootstrap.py", "bootstrap"): "a comment inside the DEPLOYED justfile's own text",
        ("bootstrap.py", "status"): "printed and written as `cd <destination> && just status`: the directory is given",
        ("bootstrap.py", "stop"): "a comment inside the DEPLOYED justfile's own text",
        ("instance_name.py", "promote"): "names the retired recipe it refuses; no line to run",
        ("instance_name.py", "bootstrap"): "names the recipe whose DESTINATION it refuses; the line to run follows it, by absolute justfile",
        # 07Z: the product package is read too; cost_tier names `instance stop`/`instance start` now, never `just`.
    }
    PACKAGE = V12 / "python" / "src" / "baton_v12"

    def setUp(self):
        import shutil
        self.just = shutil.which("just")
        if self.just is None:
            raise AssertionError("`just` is not on PATH; this case asks `just --show` for every printed recipe.")
        self.root = V12.parent                      # the repository root: only the directory the lines are run in
        self.recipes = set(just_recipes(self.JUSTFILE)) | set(just_recipes(V12 / "python" / "justfile"))

    def constants(self, tree):
        """Every string constant that is not a docstring."""
        docs = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body \
                    and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                docs.add(id(node.body[0].value))
        return [node for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and type(node.value) is str and id(node) not in docs]

    def test_no_tool_prints_a_bare_recipe_line(self):
        bare = re.compile(r"(?<![\w./-])just (?!--justfile\b)([a-z][a-z-]*)\b")
        found = {}
        pages = [(page.name, page) for page in sorted(self.TOOLS.glob("*.py"))]
        pages += [(str(page.relative_to(self.PACKAGE)), page) for page in sorted(self.PACKAGE.rglob("*.py"))]
        self.assertGreater(len(pages), 150)
        for name, page in pages:
            for node in self.constants(ast.parse(page.read_text())):
                for match in bare.finditer(node.value):
                    if match.group(1) in self.recipes:
                        found.setdefault((name, match.group(1)), node.lineno)
        self.assertEqual(sorted(found), sorted(self.BARE), found)

    def test_the_authority_store_names_the_source_deploy_as_a_line_that_runs_from_the_root(self):
        """Review r3 (dead end): a store this build cannot open said `just deploy INSTANCE <version>`, which the
        repository root's own justfile does not have. The package knows no checkout, so it prints the same line
        the one maker prints from an installed bundle, and both of its refusals carry it."""
        from baton_v12.authority import store
        from tools import instance_name
        with mock.patch.object(instance_name, "source_justfile", return_value=None):
            self.assertEqual(store.SOURCE_DEPLOY, instance_name.command(["deploy", instance_name.PROJECT, instance_name.Blank("<version>")]))
        source = (self.PACKAGE / "authority" / "store.py").read_text()
        # 07Z: printed once, by `_upgrade_fix`, which both refusals use -- and only on a source run.
        self.assertEqual(source.count("{SOURCE_DEPLOY}"), 1)
        self.assertEqual(source.count("_upgrade_fix("), 3)
        self.assertNotIn("just deploy", source)
        line = store.SOURCE_DEPLOY.replace(instance_name.CHECKOUT, str(V12.parent)).replace(" deploy ", " --show deploy ")
        done = subprocess.run(["bash", "-c", line.split(" <")[0]], capture_output=True, text=True, timeout=60, cwd=str(self.root))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("deploy INSTANCE TARGET", done.stdout)

    def test_every_recipe_a_tool_prints_is_shown_from_the_repository_root(self):
        from tools import instance_name
        named = set(instance_name.VERBS) | {"bootstrap", "releases"}
        for page in sorted(self.TOOLS.glob("*.py")):
            tree = ast.parse(page.read_text())
            # A maker is the module's own top-level function of that name, or `instance_name`'s (imported under
            # that name, or as `maker`): a nested helper
            # that happens to be called `command` (an installed line's, in job_cancellation) makes no recipe line.
            own = {one.name for one in tree.body if isinstance(one, ast.FunctionDef)}
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if not ((isinstance(func, ast.Name) and func.id in self.MAKERS and func.id in own)
                        or (isinstance(func, ast.Attribute) and func.attr in self.MAKERS and getattr(func.value, "id", None) in ("instance_name", "maker"))):
                    continue
                words = node.args[0].elts if node.args and isinstance(node.args[0], (ast.List, ast.Tuple)) else node.args
                if words and isinstance(words[0], ast.Constant) and type(words[0].value) is str:
                    named.add(words[0].value)
        # The makers are really used: the release tool alone prints all of these.
        self.assertLessEqual({"build", "deploy", "release", "releases", "setup", "start", "channel", "batch-evidence",
                              "test-all", "test-group", "stop", "status"}, named)
        self.assertTrue(str(self.JUSTFILE).startswith("/"))
        self.assertEqual(instance_name.command(["releases"]), "just --justfile " + str(self.JUSTFILE) + " releases")
        for recipe in sorted(named):
            line = instance_name.command(["--show", recipe])
            self.assertTrue(line.startswith("just --justfile " + str(self.JUSTFILE) + " "), line)
            done = subprocess.run(["bash", "-c", line], capture_output=True, text=True, timeout=60, cwd=str(self.root))
            self.assertEqual(done.returncode, 0, (recipe, done.stderr))
            self.assertIn(recipe, done.stdout)

    def test_an_installed_bundle_prints_the_path_to_fill_in(self):
        """A frozen bundle has no checkout beside it, so the same maker prints the justfile as a placeholder
        rather than a bare recipe that would reach whichever justfile is nearest."""
        from tools import instance_name
        with mock.patch.object(instance_name, "source_justfile", return_value=None):
            self.assertEqual(instance_name.command(["deploy", instance_name.PROJECT, instance_name.Blank("<version>")]),
                             "just --justfile <baton-checkout>/v12/justfile deploy <project> <version>")
            # Only the maker's own fill-in words are bare; the same text from an operator is an operand, and quoted.
            self.assertEqual(instance_name.command(["deploy", "<project>", "my<dev>.json"]),
                             "just --justfile <baton-checkout>/v12/justfile deploy '<project>' 'my<dev>.json'")
