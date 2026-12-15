"""Installed help follows real dispatch and parser trees; no instance or build."""
import argparse
import ast
import contextlib
import importlib
import inspect
import io
import re
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

from tools import stack_command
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
                    ('catalog',): 'project_catalog', ('attempt', 'logs'): 'attempt_logs_command'}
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
                # A moved verb is checked against its new owner's parser below.
                variants = [argv for argv in variants if cli_renames.match(argv) is None]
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
                                    self.assertIn(option, help_text, (argv, option))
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
                                self.assertIn(option, help_text, (argv, option))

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
                                    self.assertIn(option, text)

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
            if invoked.search(text) and not ASSIGNED.match(text):
                yield index + 1, text, bool(DOC_MARKER.search(text))
        else:
            for quoted in re.findall(r"`([^`]+)`", line):
                if invoked.search(quoted) and not ASSIGNED.match(quoted):
                    yield index + 1, quoted, bool(DOC_MARKER.search(line))
        index = last + 1


def stack_nouns():
    """Every first word the router serves or refuses by name: installed nouns and retired ones."""
    from tools import cli_renames
    return {leaf[0] for leaf in installed_leaves()} | {row.old[0] for row in cli_renames.RENAMES}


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
        return sorted((V12 / "docs").glob("*.md")) + sorted((V12 / "python").glob("*.md"))

    def test_every_quoted_command_parses_through_the_router(self):
        leaves = installed_leaves()
        problems, seen = [], 0
        for document in self.documents():
            for number, text, marked in doc_quotes(document):
                seen += 1
                why = doc_problem(doc_argv(text), leaves)
                if why is not None and not marked:
                    problems.append("%s:%d: %s :: %s" % (document.relative_to(V12), number, why, text.strip()))
                elif why is None and marked:
                    problems.append("%s:%d: marked, yet the router serves it as written :: %s"
                                    % (document.relative_to(V12), number, text.strip()))
        self.assertGreater(seen, 50)
        nouns = stack_nouns()
        for document in self.documents():
            for number, name, text in unassigned_invocations(document, nouns):
                problems.append("%s:%d: $%s invokes a stack noun but this document never assigns %s a path ending in "
                                "baton-v12-stack, so the command cannot be checked :: %s"
                                % (document.relative_to(V12), number, name, name, text))
        self.assertEqual(problems, [], "\n".join(problems))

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
                             [("baton-v12-stack start", True), ("$ baton-v12-stack stop  # refused-example", True),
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
            if before.endswith(("target", " no", "no")) or quote.split()[0] not in stack_command.COMMANDS:
                continue
            found.append((cells[0], quote))
    return found


def usage_of(words):
    """(positional names, option names) from the installed help of `words`."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            stack_command.main(list(words) + ["--help"])
        except SystemExit:
            pass
    said = out.getvalue()
    usage = said[said.index("usage:"):].split("\n\n")[0].replace("\n", " ") if "usage:" in said else "usage:"
    tokens = usage.split()[1:]
    while tokens and (tokens[0] in ("baton-v12-stack", "stack") or tokens[0] in words):
        tokens = tokens[1:]
    tokens = [token for token in tokens if token != "|"]
    positionals, at = [], 0
    while at < len(tokens):
        token = tokens[at].strip("[]")
        if token.startswith("-"):
            if at + 1 < len(tokens) and not tokens[at + 1].lstrip("[").startswith("-") \
                    and (tokens[at + 1].strip("[]").isupper() or tokens[at + 1].startswith("{")) \
                    and not tokens[at].endswith("]"):
                at += 1
        elif token and token != "...":
            positionals.append(token)
        at += 1
    return positionals, set(re.findall(r"--[a-z][a-z0-9-]*", said))


PLACEHOLDER = {"J": ("J",), "R": ("R",), "A": ("A", "ATTEMPT")}


def quote_problems(row, quote, leaves):
    """Why DESIGN's installed `quote` is not what its parser takes ([] if it is)."""
    argv = quote.split()
    why = doc_problem(argv, leaves)
    if why is not None:
        return [row + " :: " + quote + " :: " + why]
    leading = []
    for word in argv:
        if word.startswith("-") or not any(leaf[:len(leading) + 1] == tuple(leading + [word]) for leaf in leaves):
            break
        leading.append(word)
    leaf = tuple(leading) or (argv[0],)
    positionals, options = usage_of(leaf)
    problems, given, at = [], [], len(leaf)
    while at < len(argv):
        word = argv[at]
        if word.startswith("--"):
            if word not in options:
                problems.append(row + " :: " + quote + " :: no option " + word)
            if at + 1 < len(argv) and not argv[at + 1].startswith("-") and argv[at + 1].isupper():
                at += 1
        else:
            given.append(word.strip("[]"))
        at += 1
    for index, word in enumerate(given):
        held = positionals[index] if index < len(positionals) else None
        if held is None:
            problems.append(row + " :: " + quote + " :: takes no positional " + word)
        elif word in PLACEHOLDER and held not in PLACEHOLDER[word]:
            problems.append(row + " :: " + quote + " :: positional " + word + " is " + held)
        elif held.startswith("{") and not set(word.split("|")) <= set(held.strip("{}").split(",")):
            problems.append(row + " :: " + quote + " :: " + word + " is not " + held)
    return problems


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
