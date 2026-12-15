"""Error presentation at the installed CLI boundary, not the Python API.

No output buffering: serving commands and monitors keep streaming normally.
The context is scoped to one invocation and restored even on an exception.
"""
import argparse
from contextvars import ContextVar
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


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        if active():
            raise CommandRefusal(message)
        super().error(message)


# 035 (owner RULINGS 2026-12-13): ONE idempotency operand on every owner and
# operator command. The CLI spells it `--request-id`; the owners keep their
# parameter names and every stored identity, so this is spelling only. The
# former names are not aliases: each refuses, naming `--request-id`.
REQUEST_ID = "--request-id"
REQUEST_ID_HELP = ("a fresh UUID you generate; the same id with the same arguments replays the original result; "
                   "the same id with different arguments refuses")
RETIRED_REQUEST_OPERANDS = ("--operation", "--operation-id", "--request")


def installed_line(words):
    """04S: the installed command line a refusal names as its fix.

    Frozen, the running bundle's own executable, so a release user holding no
    checkout can run it as printed; from source, the installed command's name.
    Placeholder words such as `<inputs.json>` are kept as written."""
    import shlex
    from tools import stack_command
    command = shlex.quote(sys.executable) if stack_command.frozen() else "baton-v12-stack"
    return " ".join([command, *words])


class _RetiredOperand(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        parser.error("renamed: `" + option_string + "` is now `" + REQUEST_ID + "`; use `" + REQUEST_ID + " "
                     + str(values) + "` (" + REQUEST_ID_HELP + ")")


def request_id(parser, *, dest="request_id", required=False, retired=RETIRED_REQUEST_OPERANDS):
    """Add `--request-id` (stored under `dest`, the owner's own name) and refuse the retired spellings."""
    parser.add_argument(REQUEST_ID, dest=dest, required=required, metavar="ID", help=REQUEST_ID_HELP)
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
            # A refusal exits 1, as it always did before Work 018; a command
            # line the parser rejects keeps argparse's status 2.
            return 2 if isinstance(error, CommandRefusal) else 1
        diagnostic('error: ' + type(error).__name__ + ': ' + str(error))
        if debug:
            traceback.print_exc(file=sys.stderr)
        return 1
    finally:
        _ACTIVE.reset(token)
