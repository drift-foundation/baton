"""THE ONE exit facility (08I, 07O F5): the commands a refusal carries as data.

05L-D round 3 (owner ruling: COMMANDS AS DATA). An owner command is never
extracted from prose. A refusal that names commands carries them as `exits`:
`[{"label", "command", "text"}]`, where `command` is one ARGV (a list of exact
words, or None when no command can be given) and `text` is prose with no
command in it. Readers print each command verbatim on its own line and never
cut it; nothing reads a command back out of a message.

Round 4: A TEMPLATE SAYS IT IS ONE. A command the owner must complete first (a
reason only they have) carries `fill`: the placeholder words of its argv.
Readers print it under a template label that names those words, never under
the label that says a line runs exactly as shown.

Every exit is built by `exit` and every holder gets its exits by `attach` (or
`refusal`), each a fresh copy in the one shape;
`tests.manager.test_source_boundary` scans for exit dicts and `.exits =`
written anywhere else. Standard library only, with nothing imported at module
level: `tools.instance_name` loads this file under the ambient `python3`.
"""


def exit(label, command, text, fill=None):
    """One exit: its label, its command as an argv (or None), what it does in prose, and `fill` for a template."""
    one = {"label": label, "command": None if command is None else [str(word) for word in command], "text": text}
    if fill:
        one["fill"] = [str(word) for word in fill]
    return one


def _copy(one):
    return exit(one["label"], one["command"], one["text"], one.get("fill"))


def attach(holder, exits):
    """`holder` (a refusal, or any object that says a remedy), carrying a fresh copy of `exits` as its member."""
    holder.exits = [_copy(one) for one in exits]
    return holder


def refusal(category, code, message, exits):
    """A refusal carrying its commands as data (`exits`); the prose is whatever the caller wrote."""
    from .contracts import ContractRefusal
    return attach(ContractRefusal(category, code, message), exits)


def exits_of(error):
    """The exits an error carries as data, each a fresh copy; [] when it carries none."""
    held = getattr(error, "exits", None)
    return [_copy(one) for one in held] if type(held) is list else []
