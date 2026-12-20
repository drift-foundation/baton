"""07Z: THE ONE renderer of an installed Baton command a human is told to run.

Every printed command is an argv first -- the installed executable and the
EXACT words -- and its text is `shlex.join` of that argv, so a paste splits
back into exactly those words. Nothing else spells the executable, quotes a
word or joins words into a command (`tests.manager.test_source_boundary`
scans for hand-built command text). A `<placeholder>` word is a word like
any other: quoted, so a shell never reads it as a redirection.

`tools.command_errors.installed_argv` (exits carried as data) and
`tools.pool.template` build on `argv`; prose naming a command inline uses
`text`.
"""
import re
import shlex
import sys
import uuid

COMMAND = "baton-v12-stack"


def frozen():
    """Is this process the bundled command (PyInstaller sets both) rather than an interpreter?"""
    return bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")


def executable(bundled=None):
    """The installed command a reader pastes: the running bundle itself when frozen, so a release user holding no
    checkout runs it as printed; from source, the installed command's name. `bundled` is the tools layer's own
    answer to `frozen` (`tools.stack_command.frozen`, which delegates here), passed so that one decision holds."""
    return sys.executable if (frozen() if bundled is None else bundled) else COMMAND


def argv(words, bundled=None):
    """The argv of the installed command with these exact words."""
    return [executable(bundled), *[str(word) for word in words]]


def text(words, bundled=None):
    """The one printed line of the installed command with these exact words."""
    return shlex.join(argv(words, bundled))


def own(words, command):
    """The printed line of `command` (an instance's own installed executable, by path) with these exact words."""
    return shlex.join([str(command), *[str(word) for word in words]])


def fresh_request_id():
    """THE ONE fresh `--request-id` a printed retry carries: a new UUID, an ordinary word, so the line runs as shown
    and two printed retries never share a receipt."""
    return str(uuid.uuid4())


_PLACEHOLDER = re.compile(r"<[^<>\s][^<>]*>")


def placeholder(word):
    """Does `word` hold a `<placeholder>` a template names for the operator to replace (`<new-uuid>`,
    `<release>/worker-context`) -- never a value to run with?"""
    return type(word) is str and _PLACEHOLDER.search(word) is not None
