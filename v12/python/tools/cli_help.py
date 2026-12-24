"""Help-only formatting for delegated commands and inherited parser operands."""
import argparse
from contextlib import redirect_stdout
import io


def listing(purposes):
    return "\n".join("  " + name + "  " + purpose for name, purpose in purposes.items())


def form(title, command, argv):
    """Render an existing parser's help without dispatching an operation."""
    output = io.StringIO()
    with redirect_stdout(output):
        try:
            command(argv)
        except SystemExit as stopped:
            if stopped.code != 0:
                raise
    return title + "\n" + output.getvalue()


def inherited_options(parser, ancestors=(), *, after_verb=False):
    """Show ancestor operands in leaf help without changing parsing or defaults.

    09K (PushCoin): AFTER_VERB is a parser whose command takes them after its verb (the stack verbs:
    `baton-v12-stack tui --instance I`, `stack.selection`), and the heading says so with the leaf's own verb."""
    options = [action for action in parser._actions if action.option_strings and action.dest != "help"]
    if ancestors:
        formatter = argparse.HelpFormatter(parser.prog)
        formatter.start_section("Options after the verb (inherited from its parent; e.g. `" + parser.prog.split()[-1] + " "
                                + ancestors[0].option_strings[0] + " " + str(ancestors[0].metavar or ancestors[0].dest.upper())
                                + "`)" if after_verb else "Options before the verb (inherited from its parent)")
        formatter.add_arguments(ancestors)
        formatter.end_section()
        parser.epilog = (parser.epilog or "") + "\n" + formatter.format_help()
        parser.formatter_class = argparse.RawDescriptionHelpFormatter
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in set(action.choices.values()):
                inherited_options(child, (*ancestors, *options), after_verb=after_verb)
