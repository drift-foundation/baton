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
