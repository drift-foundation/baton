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
import contextvars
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


# 05L-D round 4: a command the owner must complete first is a TEMPLATE; its label names the words to replace and never
# says the line runs as shown (`tools.job_observation` reads it from here: one definition).
TEMPLATE_FACT = "Template, not runnable as shown; first replace "


def template_label(fill):
    """The label of a template command line: it names each placeholder word the owner replaces."""
    return TEMPLATE_FACT + " and ".join(str(word) for word in fill) + ": "


def fill_of(words):
    """Each `<placeholder>` word a template leaves for the owner, once, in order."""
    return list(dict.fromkeys(str(word) for word in words if placeholder(str(word))))


def named(argv, fill=None):
    """THE ONE rendering of a command named INSIDE prose: its line in backticks, after the template label when it has
    words to fill (`fill`, default: its own `<placeholder>` words) -- never said to run as shown when it does not."""
    fill = fill_of(argv) if fill is None else list(fill)
    return (template_label(fill) if fill else "") + "`" + shlex.join([str(word) for word in argv]) + "`"


def inline(words, bundled=None):
    """082: `named` for the installed command with these exact words."""
    return named(argv(words, bundled))


def operand(flag, value):
    """082: prose naming one option with its value (`--from 'a b.json'`), quoted by the one rule."""
    return shlex.join([str(flag), str(value)])


# 082: the selector word when no instance is known -- a template blank (`placeholder`), quoted like any word.
INSTANCE = "<instance.json>"
# 082 (review r1): the instance selector of THIS installed invocation, as the operator typed it. Set by the one reader
# of `--instance` (`tools.stack_command.main`) for the invocation's duration, so an owner below the CLI that names a
# command completes it with the operator's own instance; None outside an invocation (a serving thread), where the
# command stays a labelled template.
SELECTED = contextvars.ContextVar("baton_v12_selected_instance", default=None)


# 09K (owner 2026-12-23; copilot rule, round 3): THIS installed invocation's OWN instance -- the instance.json of the
# instance whose distro holds the running command -- resolved ONCE by the dispatcher (`tools.stack_command.main`) when
# the operator named no selection, and handed to exactly one leaf: the first selector-taking parser
# (`tools.command_errors.own_instance`) or the `job` router (`tools.job_finish.with_own_instance`), via `take_own`.
# None from a release's or a source run's command, whose leaves then refuse naming --instance.
OWN = contextvars.ContextVar("baton_v12_own_instance", default=None)


def take_own():
    """The dispatcher's own instance for the one leaf that takes it, then None (`OWN` holds the dispatcher's one
    resolver, asked here: the instance is read only when a leaf takes it)."""
    held = OWN.get()
    return held.pop()() if held else None


def instance(given=None):
    """THE ONE effective selector of a printed command: the caller's, else this invocation's (`SELECTED`), else the
    `<instance.json>` blank."""
    return given or SELECTED.get() or INSTANCE


def filled(words, **operands):
    """082: the exact words of one command-table entry (a tuple of words, each a `str.format` template). `{instance}`
    is the caller's selector, else this invocation's (`SELECTED`), else the `<instance.json>` blank; `{request_id}` is
    always a fresh request id, so the printed retry runs as shown and two printed retries never share a receipt. An
    option's value that starts with `-` is attached (`--phase=-review`), so the parser reads it as that value.
    09A: a TEMPLATE (a refusal journalled on every tick) may pass `request_id="<request-id>"`, a placeholder the
    owner fills; nothing else replaces the fresh id."""
    held = operands.get("request_id")
    operands = dict(operands, request_id=held if placeholder(held) else fresh_request_id(),
                    instance=instance(operands.get("instance")))
    done = []
    for word in words:
        value = word.format(**operands)
        if value.startswith("-") and word != value and done and done[-1].startswith("--") and "=" not in done[-1]:
            done[-1] += "=" + value
        else:
            done.append(value)
    return done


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
