"""Error presentation at the installed CLI boundary, not the Python API.

No output buffering: serving commands and monitors keep streaming normally.
The context is scoped to one invocation and restored even on an exception.
"""
import argparse
from contextvars import ContextVar
import json
import sys
import traceback

_ACTIVE = ContextVar('installed_command_errors', default=False)
MAX_DIAGNOSTIC = 2048


class CommandRefusal(Exception):
    """An invalid command line or another expected CLI precondition."""


def active():
    return _ACTIVE.get()


def _line(message):
    # A message can contain paths or multiline validator diagnostics. Escape
    # terminal controls as well as newlines, and bound the entire diagnostic.
    text = str(message)
    truncated = len(text) > MAX_DIAGNOSTIC
    text = ''.join(char if char.isprintable() else ascii(char)[1:-1] for char in text[:MAX_DIAGNOSTIC])
    return text[:MAX_DIAGNOSTIC - 3] + '...' if len(text) > MAX_DIAGNOSTIC or truncated else text


def diagnostic(message, *, file=None):
    """Preserve library streams; installed refusals always use one stderr line."""
    if active():
        print(_line(message), file=sys.stderr)
    else:
        print(message, file=file)


def refused(message, *, code):
    """ONE `refused: ` line on stderr, and the caller's exit code (07O D13).

    `code` is required: the commands that answer a refusal with 2 and those
    that answer it with 1 each keep their own. The answer document, when there
    is one, stays on stdout, so a scripted reader never parses a refusal out of
    the document it expected.
    """
    diagnostic("refused: " + message, file=sys.stderr)
    return code


def say(value, *, stream=None, ensure_ascii=True):
    """One answer, key-sorted and indented, on `stream` (stdout by default) (07O D13).

    The same input renders the same bytes twice, which makes the output
    comparable rather than merely readable. `ensure_ascii=False` keeps the
    non-ASCII text of the commands that already wrote it unescaped.
    """
    print(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=ensure_ascii), file=stream)
    return 0


def flags_given(words, flags):
    """The `flags` these words give, as `--flag VALUE` or `--flag=VALUE` (a set; words only, nothing parsed)."""
    return {flag for flag in flags if any(word == flag or word.startswith(flag + "=") for word in words)}


class ArgumentParser(argparse.ArgumentParser):
    """Job 078 (owner 2026-12-18): no flag is ever abbreviated. Subparsers
    (`add_parser`) are built with this class, so they refuse `--inst` too."""

    def __init__(self, *args, **kwargs):
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message):
        if active():
            raise CommandRefusal(message)
        super().error(message)

    def parse_known_args(self, args=None, namespace=None):
        """09K (owner 2026-12-23): the dispatcher's own instance, or a forwarded --instance, in this leaf's form."""
        if args is None:
            args = sys.argv[1:]
        return super().parse_known_args(own_instance(self, list(args)), namespace)


# 09K: the operands that select an instance (or name its Authority store); any given is the operator's choice.
# `--authority-uuid` alone is not one (beside a Run store, `--store`, it names that store's Authority), nor is a
# leaf's `--root` (an integration root) -- except the stack's own (`root_selects`), the alternative to --instance.
SELECTIONS = ("--instance", "--authority-store")
AUTHORITY_FORM = ("--authority-store", "--authority-uuid")


def own_instance(parser, args):
    """09K (owner 2026-12-23, PushCoin; copilot rule round 3): ARGS as this leaf PARSER takes its instance.

    The dispatcher resolved this command's own instance once (`command_line.OWN`); the first parser that takes a
    selection (`--instance`, or only `--authority-store`/`--authority-uuid`) and was given none takes it
    (`command_line.take_own`), as `--instance=<own>` or that instance's Authority pair. An `--instance` forwarded to a
    leaf that takes only the pair (`job record read J`, `job approve J`) is given in that form (`instance.authority_of`).
    A selection the operator gave -- a choice of a group --instance is in (`pool check --inputs`) included -- stands;
    a release's or a source run's command has no own instance, so ARGS stay as typed and the leaf refuses naming
    --instance. Help is never given a default."""
    words = args[:args.index("--")] if "--" in args else args
    if any(word in ("-h", "--help") for word in words):
        return args
    options = {flag for action in parser._actions for flag in action.option_strings}
    pair = [flag for flag in AUTHORITY_FORM if flag in options]
    if "--instance" not in options and "--authority-store" in pair and flags_given(words, ("--instance",)) \
            and not flags_given(words, AUTHORITY_FORM):
        return _authority_form(args, pair)
    if "--instance" not in options:
        pair = pair if "--authority-store" in pair else []
    stack_root = getattr(parser, "root_selects", False) and flags_given(words, ("--root",))
    # Round 4 (owner 2026-12-23): an operator's selector wins and the default is never injected beside it -- for a
    # leaf that takes the Authority pair, either half of it (`job list --authority-uuid U` is the operator's).
    chosen = SELECTIONS + (AUTHORITY_FORM if "--authority-store" in options else ())
    if not ("--instance" in options or pair) or flags_given(words, chosen) or stack_root or any(
            any("--instance" in one.option_strings for one in group._group_actions)
            and any(flags_given(words, one.option_strings) for one in group._group_actions)
            for group in parser._mutually_exclusive_groups):
        return args
    from baton_v12 import command_line
    own = command_line.take_own()
    if own is None:
        if pair and any(action.required for action in parser._actions if "--authority-store" in action.option_strings):
            # A leaf that takes its Authority only as the pair says which instance it needs, as every other does.
            parser.error("no instance named: give --instance <instance.json> (or --authority-store with --authority-uuid)")
        return args
    given = [*option("--instance", own, attached=True), *args]
    return given if "--instance" in options else _authority_form(given, pair)


def _authority_form(args, pair):
    """ARGS with their one --instance (before `--`) replaced by the PAIR operands of the instance it names."""
    from tools import cli_renames, instance
    end = args.index("--") if "--" in args else len(args)
    place, head = cli_renames._take(args[:end], "--instance")
    rest = head + args[end:]
    store, uuid = instance.authority_of(place)
    return [*(option("--authority-store", store, attached=True) if "--authority-store" in pair else ()),
            *(option("--authority-uuid", uuid, attached=True) if "--authority-uuid" in pair else ()), *rest]


# 035 (owner RULINGS 2026-12-13): ONE idempotency operand on every owner and
# operator command. The CLI spells it `--request-id`; the owners keep their
# parameter names and every stored identity, so this is spelling only. The
# former names are not aliases: each refuses, naming `--request-id`.
REQUEST_ID = "--request-id"
REQUEST_ID_HELP = ("a fresh UUID you generate; the same id with the same arguments replays the original result; "
                   "the same id with different arguments refuses")
RETIRED_REQUEST_OPERANDS = ("--operation", "--operation-id", "--request")


def installed_line(words):
    """04S: the installed command line of words ALREADY shell-quoted by the caller (the frozen launcher's and the
    tests' form). 07Z: no Baton source calls it -- a printed command is `command_text` of its exact words."""
    import shlex
    return " ".join([shlex.quote(installed_argv([])[0]), *words])


def installed_argv(words):
    """05L-D round 3: the argv of the installed command with these EXACT words.

    An owner command is carried as data (an argv), never read out of prose.
    Frozen, the running bundle's own executable, so a release user holding no
    checkout can run it as printed; from source, the installed command's name.
    The line every reader prints is `shlex.join` of this argv (`command_text`)."""
    from baton_v12 import command_line
    from tools import stack_command
    return command_line.argv(words, stack_command.frozen())


def command_text(words):
    """07Z: THE ONE printed line of an installed command named in prose -- `shlex.join(installed_argv(words))`,
    every word quoted by the one rule (a `<placeholder>` too), so a paste splits back into exactly these words."""
    import shlex
    return shlex.join(installed_argv(words))


def option(flag, value, *, attached=False):
    """09J: the words of option FLAG with VALUE, joined (`--project=-release`) when VALUE begins with "-": spelled
    apart, the installed parser reads such a value as an option. ATTACHED joins them always (one word, the spelling
    the own-instance default hands a leaf parser, whatever VALUE holds)."""
    value = str(value)
    return [flag + "=" + value] if attached or value.startswith("-") else [flag, value]


def named(argv, fill=()):
    """07Z: a command named INSIDE prose: its line in backticks, after the shared template label when it has words
    to fill (`fill`, as `pool.template` reports them) -- never said to run as shown when it does not. 082: THE ONE
    rendering is `baton_v12.command_line.named`."""
    from baton_v12 import command_line
    return command_line.named(argv, list(fill))


def shown(words):
    """`named` for an installed command of these exact words; its `<placeholder>` words are the fill (082: once each,
    `command_line.fill_of`)."""
    from baton_v12 import command_line
    return command_line.named(installed_argv(words))


def selecting(words, selector):
    """05L-D round 5 (C-d): the words of one installed command, naming its instance WHERE ITS PARSER READS IT.

    A stack verb (`status`, `monitor`, ...: `stack_command._stack`) reads
    `--instance` only ahead of the verb's own options, so there it follows the
    verb: `status --instance PATH --json`, never `status --json --instance
    PATH`, which the parser rejects. Every other command takes it last."""
    from tools import stack_command
    words = list(words)
    at = 1 if words and getattr(stack_command.COMMANDS.get(words[0]), "selector_first", False) else len(words)
    return [*words[:at], "--instance", selector, *words[at:]]


def relayed(error, message):
    """A `CommandRefusal` saying MESSAGE about ERROR (an owner's refusal) that KEEPS the commands ERROR carries as data,
    so the CLI prints them (`exit_lines`) as the owner gave them."""
    from baton_v12 import exits
    return exits.attach(CommandRefusal(message), exits.exits_of(error))


def completed_exits(error, selector, *, verb=None, request=None):
    """The exits a refusal carries, each Baton command completed for the SELECTED instance.

    The owners below a command cannot know which instance selector was used,
    so the Baton commands they carry start with the bare command name and name
    no instance. Here it is known. Each such argv gets the installed
    executable and `--instance`, as data; an engine command is left exactly as
    its owner gave it. A command that repeats THIS request (the same attempt
    verb) carries the request id the request was made under, so the repeat is
    the same operation; any other command derives its own."""
    from baton_v12.worker_manager.integration_retirement import BATON, _exit, _exits_of
    own = installed_argv([])[0]
    exits = []
    for one in _exits_of(error):
        argv = one["command"]
        if argv and argv[0] in (BATON, own):
            words = argv[1:]
            if request is not None and words[:2] == ["attempt", verb] and "--request-id" not in words:
                at = words.index("--instance") if "--instance" in words else len(words)
                words = [*words[:at], "--request-id", request, *words[at:]]
            if "--instance" not in words:
                words = selecting(words, str(selector))
            argv = installed_argv(words)
        exits.append(_exit(one["label"], argv, one["text"], one.get("fill")))
    return exits


def print_exits(error, stream=None):
    """R144 (owner rule 2026-12-21): print under a refusal shown anywhere the commands it carries (`exit_lines`), each
    whole on its own line -- the CLI's own refusal (`run`) and every report that shows a refusal itself."""
    for line in exit_lines(error):
        print(line, file=stream or sys.stderr)


def exit_lines(error):
    """The lines printed under a refusal for the commands it carries as data (`exits`).

    Per exit: what it does, in prose (one bounded line), then its command on
    its own line through the verbatim command renderer status uses. A command
    line is NEVER cut or escaped, whatever its length, because either would
    change what a paste runs; one that is not a single printable line is
    withheld and said to be. Round 4: a TEMPLATE (an exit carrying `fill`) is
    printed under the template label, which names the words to replace and
    never says the line runs as shown."""
    from baton_v12 import exits
    from tools import job_observation
    lines = []
    for one in exits.carried(error):
        if type(one) is not dict:
            continue
        lines.append(_line(str(one.get("label")) + ": " + str(one.get("text"))))
        argv = one.get("command")
        shown = job_observation.exit_command_text(argv)
        if argv:
            fill = one.get("fill")
            label = job_observation.template_label(fill) if type(fill) is list and fill else job_observation.COMMAND_FACT
            lines.append(label + shown if shown is not None
                         else "(this command is withheld: it is not one printable line)")
    return lines


def _request_word(value):
    """07Z: a `<placeholder>` (`<new-uuid>`) is a template's blank, never a request id: refused before any receipt."""
    from baton_v12 import command_line
    if command_line.placeholder(value):
        raise argparse.ArgumentTypeError(value + " is a placeholder, not a request id; use a fresh UUID, e.g. "
                                         + command_line.fresh_request_id())
    return value


class _RetiredOperand(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        parser.error("renamed: `" + option_string + "` is now `" + REQUEST_ID + "`; use `" + REQUEST_ID + " "
                     + str(values) + "` (" + REQUEST_ID_HELP + ")")


def request_id(parser, *, dest="request_id", required=False, retired=RETIRED_REQUEST_OPERANDS):
    """Add `--request-id` (stored under `dest`, the owner's own name) and refuse the retired spellings."""
    parser.add_argument(REQUEST_ID, dest=dest, required=required, metavar="ID", help=REQUEST_ID_HELP, type=_request_word)
    for old in retired:
        parser.add_argument(old, action=_RetiredOperand, dest="retired_" + old.lstrip("-").replace("-", "_"),
                            default=argparse.SUPPRESS, help=argparse.SUPPRESS)


# Explicit exception identities, not a suffix/name heuristic. Reading the MRO
# avoids importing every deployment component while handling an import failure.
_EXPECTED = {
    ('baton_v12.authority.errors', 'Refusal'),
    ('baton_v12.contracts.errors', 'ContractRefusal'),
    ('tools.instance', 'InstanceRefusal'),
    ('tools.fresh_attempt_ports', 'BindingRefusal'),
    ('tools.next_run_bindings', 'BindingRefusal'),
    ('tools.installed_worker', 'Unreadable'),
    ('tools.stack', 'StackRefusal'),
    ('tools.bootstrap', 'BootstrapRefusal'),
    ('tools.job_viewer', 'ViewerRefusal'),
    ('tools.runtime_upgrade', 'UpgradeRefusal'),
    ('tools.instance_maintenance', 'MaintenanceRefusal'),
    ('tools.job_store_conversion', 'ConversionRefusal'),
    ('tools.worker_visibility', 'VisibilityRefusal'),
    ('tools.user_credentials', 'SourceRefusal'),
}


def _expected(error):
    return isinstance(error, (CommandRefusal, OSError, ValueError)) or any(
        (cls.__module__, cls.__name__) in _EXPECTED for cls in type(error).__mro__)


def run(command, argv):
    """Return ordinary exit codes; never let an error reach the frozen launcher."""
    argv = list(argv)
    debug = bool(argv and argv[0] == '--debug')
    if debug:
        argv.pop(0)
    token = _ACTIVE.set(True)
    try:
        return command(argv)
    except SystemExit as exit:
        # argparse help and numeric command exits retain their original status.
        if exit.code is None or isinstance(exit.code, int):
            return exit.code
        diagnostic('refused: ' + str(exit.code))
        return 1
    except KeyboardInterrupt:
        diagnostic('error: KeyboardInterrupt: interrupted')
        if debug:
            traceback.print_exc(file=sys.stderr)
        return 130
    except Exception as error:
        if _expected(error):
            diagnostic('refused: ' + str(error))
            # 05L-D round 3: the commands a refusal carries as data, each whole on its own line.
            print_exits(error)
            # A refusal exits 1, as it always did before Work 018; a command
            # line the parser rejects keeps argparse's status 2.
            return 2 if isinstance(error, CommandRefusal) else 1
        diagnostic('error: ' + type(error).__name__ + ': ' + str(error))
        if debug:
            traceback.print_exc(file=sys.stderr)
        return 1
    finally:
        _ACTIVE.reset(token)
