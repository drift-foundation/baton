"""The ONE command a deployed v12 stack is, frozen into a bundle. W183883.

OWNER-PYINSTALLER-20260916.md selects PyInstaller one-folder: the application,
the Python interpreter, the dependency libraries and the package resources ship
together, so a running deployment does not read the development checkout and
work can continue in that checkout while Jobs run.

WHY THIS FILE EXISTS AT ALL. The stack's children are started as
`sys.executable -m tools.X`. In a frozen build `sys.executable` is THIS
application, not an interpreter, and `-m` means nothing to it -- so a bundle
whose supervisor kept that dispatch would start copies of itself with operands
it does not understand. The bundled command therefore exposes each child as a
SUBCOMMAND of itself, and `tools/stack.py` dispatches through
`bundled_argv` when it is frozen.

RUNNING FROM SOURCE IS THE SAME PROGRAM. Nothing here is conditional on being
frozen except where the argv must be: `python3 -m tools.stack_command serve ...`
and `<distro>/baton-v12-stack serve ...` reach the same code. That is what makes
the bundle checkable without a second implementation to keep in step.
"""
from tools import command_errors
import argparse
import os
from pathlib import Path
import sys

# The name the bundle is built under. `packaging/stack.spec` uses it, the
# instance records it, and `bundled_argv` looks for it beside the interpreter.
COMMAND = "baton-v12-stack"

# The children the supervisor starts are built by `bundled_argv` from a
# subcommand of COMMANDS (tools/stack.py `_child`): `scheduler serve`,
# `instance publish` and the publisher's `manager ... status` read. A frozen
# build cannot resolve `-m`, so that subcommand is the whole selection.


def frozen():
    """Is this process the bundled command rather than an interpreter?

    PyInstaller sets `sys.frozen` and `sys._MEIPASS`; both are read rather than
    one, because a bundle that set only the first would be some other tool's.
    07Z: asked of the one owner, `baton_v12.command_line.frozen`.
    """
    from baton_v12 import command_line
    return command_line.frozen()


def executable():
    """The command this process IS, when it is the bundled one."""
    return os.path.realpath(sys.executable)


def bundled_argv(subcommand, operands):
    """How to start one child, from whichever form this process is running in.

    THE ONE PLACE THE TWO FORMS DIFFER. Frozen, the child is this executable
    with a subcommand. From source, it is this interpreter with `-m`. Callers
    ask for a child by name and never decide which world they are in.
    """
    if subcommand not in COMMANDS:
        raise ValueError("no bundled subcommand named " + repr(subcommand))
    if frozen():
        return [executable(), subcommand] + list(operands)
    return [sys.executable or "python3", "-m", "tools.stack_command",
            subcommand] + list(operands)


def resources():
    """Where the bundle's own read-only material lives.

    `sys._MEIPASS` for a one-folder build is the folder itself. From source it
    is the distribution directory, so a caller that needs a packaged asset asks
    here instead of computing a path relative to a module file -- which is what
    makes checkout-relative discovery impossible to leave behind by accident.
    """
    if frozen():
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def _manager(operands):
    from tools import job_manager
    return job_manager.main(operands)


def _run_close(operands):
    from tools import job_command
    return job_command.run_main(["close", *operands])


def _view(operands):
    from tools import job_viewer
    return job_viewer.main(operands)


def _stack(subcommand):
    """The four `tools.stack` verbs, which take their verb LAST.

    `stack.main` parses `--root` as a top-level operand ahead of the
    subcommand -- a fact an earlier review established the hard way, when the
    reversed order was refused by argparse and the publisher exited at once.
    So the verb is appended rather than prepended, once, here.
    """
    def running(operands):
        from tools import stack

        # AND A VERB'S OWN OPTIONS COME AFTER IT. `monitor --interval` is the
        # monitor's, and argparse reads a subcommand's options only after the
        # subcommand -- so the instance selection (top-level) is split from
        # everything else rather than the whole list being appended to.
        head, operands = stack.selection(operands)
        return stack.main(head + [subcommand] + operands)
    # Round 5 (C-d): a printed command names its instance where this reads it (`command_errors.selecting`).
    running.selector_first = True
    return running


def lifecycle(operands, *, verb):
    """01L S6e: `instance start|stop|publish|repository|upgrade-runtime`.

    `repository` is read-only and asked of a deployment from wherever it is
    installed; `upgrade-runtime` (W386447) is the owner-run in-place runtime
    upgrade of a stopped instance, run from the NEW runtime."""
    return _stack(verb)(operands)


def _identity(operands):
    """What this build IS, so an instance can record it rather than assume it.

    A HOST-SPECIFIC DISTRIBUTION, said out loud. One-folder bundles are built
    for the platform they are built on; nothing here claims portability, and
    the identity is what an instance keeps so a later start can tell whether it
    is looking at the same distro.
    """
    if any(word in ("-h", "--help") for word in operands):
        print("usage: baton-v12-stack identity\n\nReport this runtime build and its resources; no operands.")
        return 0
    import hashlib
    import json
    import platform

    from tools import build_stamp, cli_renames, release_label

    stamp = build_stamp.stamped()
    said = {"command": COMMAND, "frozen": frozen(),
            # 07J: the VERSION file's content, embedded in the build stamp.
            "version": (stamp or {}).get("version"),
            # Job 04A: the release version, "staged <id>" or "dev build",
            # read from the `release.json` beside this executable.
            "release": release_label.stated(release_label.running()),
            # 01L S6e: the command spelling this runtime serves, so tooling
            # driving it across versions (a deployed justfile, a deploy, an
            # upgrade's drain and resume) asks rather than guesses.
            "cli_spelling": cli_renames.SPELLING,
            "build_stamp": stamp,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine()}
    # THE PACKAGED RESOURCES, PROVED RATHER THAN ASSUMED. `contracts.frozen`
    # reads its schema assets from disk at IMPORT time, so a bundle missing
    # them fails here rather than silently refusing every document later. The
    # native validator is reported the same way: `rpds` has no pure-Python
    # fallback, so "it imported" is the whole question.
    try:
        from baton_v12.contracts import frozen as assets
        # THE ONE INVENTORY, `frozen.REQUIRED_ASSETS`: what is reported here
        # is what `bootstrap` admits and what the packaging gate asserts.
        said["schema_assets"] = {name: len(held) for name, held
                                 in assets.REQUIRED_ASSETS.items()}
    except Exception as failure:                             # noqa: BLE001
        said["schema_assets"] = "%s: %s" % (type(failure).__name__, failure)
    try:
        # THE EXTENSION, NOT THE PACKAGE. A one-folder build freezes pure-Python
        # modules into the archive, so `rpds.__file__` names an `__init__.py`
        # that does not exist on disk -- the first real install refused this
        # bundle for reporting a validator that is not one of the files it
        # binds, which was true of the path and false of the bundle. What has
        # to have travelled is the compiled extension, and it is on disk.
        from rpds import rpds as native
        said["native_rpds"] = getattr(native, "__file__", "imported")
    except Exception as failure:                             # noqa: BLE001
        said["native_rpds"] = "%s: %s" % (type(failure).__name__, failure)
    if frozen():
        place = Path(executable())
        said["executable"] = str(place)
        said["resources"] = str(resources())
        try:
            said["sha256"] = hashlib.sha256(place.read_bytes()).hexdigest()
        except OSError as failure:
            said["sha256"] = None
            said["detail"] = "%s: %s" % (type(failure).__name__, failure)
    print(json.dumps(said, indent=2, sort_keys=True))
    return 0


def _pool_verbs(operands):
    """W202663 / W321608: compose and admit workers of an installed instance."""
    from tools import pool
    return pool.main(operands)



def _account(operands):
    from tools import account_command
    return account_command.main(operands)


def _catalog(operands):
    from tools import project_catalog
    return project_catalog.main(operands)


def _template(operands):
    """084A1 (SCH-1c): `template add|check|list|show`, a team's job templates as files."""
    from tools import template_command
    return template_command.main(operands)


def _mail(operands):
    """092 M1: `mail setup|send|list|show`, cross-team mail (v12/docs/MAIL.md)."""
    from tools import mail_command
    return mail_command.main(operands)


def _noun(name, fallback=None, own=None):
    """01L S6a: a new noun whose verbs the rename table owns.

    `fallback` serves a family that kept its other verbs (`pool`); `own` maps
    a verb with no old spelling to (purpose, function) (`run close`)."""
    own = own or {}

    def running(operands):
        from tools import cli_help, cli_renames
        verbs = cli_renames.nouns().get(name, {})
        if operands and operands[0] in own:
            return own[operands[0]][1](operands[1:])
        if len(operands) > 1 and " ".join(operands[:2]) in verbs:
            return cli_renames.call(verbs[" ".join(operands[:2])], operands[2:])
        if operands and operands[0] in verbs:
            return cli_renames.call(verbs[operands[0]], operands[1:])
        if fallback is not None:
            return fallback(operands)
        groups = {key.split(" ")[0] for key in verbs if " " in key}
        if operands and operands[0] in groups:
            inner = {key.split(" ", 1)[1]: row.purpose for key, row in verbs.items() if key.startswith(operands[0] + " ")}
            if len(operands) == 1 or operands[1] in ("-h", "--help"):
                print("usage: " + cli_renames.spelled([name, operands[0]]) + " VERB " + ("R" if name == "run" else "J") + " ...\n\n"
                      + cli_renames.GROUP_HELP[(name, operands[0])] + "\n\nVerbs:\n" + cli_help.listing(dict(sorted(inner.items())))
                      + "\n\nPut the verb first, then --help.")
                return 0
            raise command_errors.CommandRefusal(
                "no " + name + " " + operands[0] + " verb named " + repr(operands[1]) + "; "
                + cli_renames.spelled([name, operands[0]]) + " serves " + ", ".join(sorted(inner)))
        if not operands or operands[0] in ("-h", "--help"):
            print("usage: " + cli_renames.spelled([name]) + " VERB ...\n\n" + cli_renames.NOUN_HELP[name]
                  + "\n\nVerbs:\n" + cli_help.listing(dict(sorted({**{verb: row.purpose for verb, row in verbs.items()},
                                                                   **{verb: one[0] for verb, one in own.items()}}.items())))
                  + "\n\nPut the verb first, then --help.")
            return 0
        raise command_errors.CommandRefusal(
            "no " + name + " verb named " + repr(operands[0]) + "; " + cli_renames.spelled([name])
            + " serves " + ", ".join(sorted({*verbs, *own})))
    return running


_pool = _noun("pool", fallback=_pool_verbs)


COMMANDS = {
    # 04S S2: provider accounts of the instance, in the shared broker root.
    "account": _account,
    "catalog": _catalog,
    # 01L S6e: bootstrap, start, stop, publish, repository and
    # upgrade-runtime are `instance VERB` (tools/cli_renames.py).
    "status": _stack("status"),
    # THE INSTALLED MONITOR. `view` is the raw viewer over a named document;
    # `monitor` derives this instance's own snapshot, so an operator watching a
    # deployment names the instance rather than a path inside it.
    "monitor": _stack("monitor"),
    # W386308: THE READ-ONLY TERMINAL INTERFACE over the same snapshot `monitor`
    # derives; it reads and nothing else.
    "tui": _stack("tui"),
    "snapshot": _stack("snapshot"),
    "upgrade": _stack("upgrade"),
    # The one-time Run (Job) store and Authority store conversions are
    # `admin run-store` / `admin authority-store` (01L S6a).
    "manager": _manager, "view": _view,
    # 01L S6a: THE NEW NOUNS. Their verbs come from tools/cli_renames.py.
    "scheduler": _noun("scheduler"), "instance": _noun("instance"),
    "admin": _noun("admin"), "attempt": _noun("attempt"),
    # 01L S6b: THE JOB NOUN. The former `work`, `record` (W321688) and
    # `disposition` (W321689) families and the manager's Job-level verbs are
    # `job VERB J`; read-only verbs still take a read-only authority handle.
    "job": _noun("job"),
    "run": _noun("run", own={"close": ("Close a MANUAL Run that belongs to no Job (a research container).", _run_close)}),
    "identity": _identity,
    # W321608: THE POOL VERBS -- composing a worker document for THIS
    # instance and admitting one -- are installation tooling (OBS-0a), so an
    # operator holding the bundle reaches them without a checkout.
    "pool": _pool,
    # 084A1: job templates are files a team installs (DESIGN SCH-1c).
    "template": _template,
    # 092 M1: cross-team mail between the teams of one host.
    "mail": _mail,
}


COMMAND_HELP = {
    "account": "Log in, register, check and refresh this instance's provider accounts.",
    "catalog": "Inspect and maintain registered projects and teams.",
    "status": "Read durable Job status and service health.",
    "monitor": "Watch Job status in text.",
    "tui": "Browse Job status in the read-only terminal UI.",
    "snapshot": "Capture or verify an instance backup.",
    "upgrade": "Drain, stop and upgrade an instance forward.",
    "manager": "Submit and control Jobs, Runs and phases.",
    "view": "Render a retained status document.",
    "job": "Create, schedule, inspect, discuss, decide and close Jobs (J).",
    "run": "Start, settle, discuss and recover one Run (R); close a Run that belongs to no Job.",
    "identity": "Report this runtime build and its resources.",
    "pool": "Compose, check and admit configured workers; close, reopen, lock, unlock and retire them.",
    "scheduler": "Run and control the scheduler service.",
    "instance": "Instance execution lifecycle and credential cleanup.",
    "admin": "Store conversion, display IDs, recovery sets and writer qualification.",
    "attempt": "Read one attempt's logs and diagnostics.",
    "template": "Check, install, list and show job templates (JSON files).",
    "mail": "Set up this team's mailbox and send, list and show messages to other teams.",
}


def _version():
    """What this build IS, in one line, before anything else can fail.

    OWNER-VERSION-STAMP-20260916.md: `--version` must answer with the
    development checkout and the repository tool BOTH unavailable, without
    opening an instance store, reading a credential or starting a runtime. It
    reads one captured file beside the executable and prints a string.
    """
    print(version_line())
    return 0


def version_line(observe=True):
    """`baton 12.<release>.<patch> (<commit>)`: the VERSION file's content as
    the build stamp embedded it (07J), with the captured source commit.
    `--version` and the TUI header both print exactly this; the TUI passes
    `observe=False`, so from source it never runs the repository tool."""
    from baton_v12 import version as application
    from tools import build_stamp

    return application.stated(build_stamp.stamped(observe))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # BEFORE THE PARSER, because `--version` is not one of the subcommands and
    # must not be reachable only by arranging the rest of a command line
    # correctly.
    if argv and argv[0] in ("-V", "--version"):
        return _version()
    from tools import cli_help
    from tools import cli_renames
    parser = command_errors.ArgumentParser(
        prog=COMMAND, add_help=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Commands:\n" + cli_help.listing(COMMAND_HELP)
        + "\n\nRenamed (the old spelling is refused, naming the new one):\n"
        + cli_help.listing(cli_renames.top_level_moved()),
        description="The deployed v12 stack: one command, several subcommands.")
    parser.add_argument("subcommand", nargs="?", choices=sorted(COMMANDS))
    if not argv or argv[0] in ("-h", "--help"):
        parser.print_help()
        print("\nEvery operand after the subcommand is that subcommand's own.",
              file=sys.stdout)
        print("--debug before the subcommand enables unexpected-error tracebacks.", file=sys.stdout)
        print("--version (-V) says what this build is and needs nothing else.",
              file=sys.stdout)
        return 0
    # Job 078 (owner 2026-12-18, thin dispatcher): THE ONE READER OF --instance
    # on the owner's command line, before anything is dispatched. Everything
    # after this line (rename lookups included) is given the same words with
    # the selector replaced by its real path, never the words as typed.
    argv = selected(argv)
    # 082 (review r1): every command an owner below names completes with THIS selector, as the operator typed it.
    end = argv.index("--") if "--" in argv else len(argv)
    chosen = next((typed(word.split("=", 1)[1]) for word in argv[:end] if word.startswith(INSTANCE + "=")), None)
    resolved = []
    if chosen is None and not command_errors.flags_given(argv[:end], AUTHORITY_PAIR):
        # Review r2: with --instance omitted a verb runs on this command's own instance (`instance.own_selector`, 059),
        # so that is the selector its printed commands name; none (a source run) leaves the labelled blank.
        # J143 (review r1 C-a): read ONCE, here, before any store is opened (DB-1), and never for a command that
        # names its Authority by store and UUID: that pair is checked before any default (05O).
        chosen = _own()
        resolved.append(chosen)
    # 09K (round 3): THE ONE resolution of the default instance. The leaf that takes a selection is handed it as its
    # own selector operand (`command_line.OWN`, `command_errors.own_instance`, `job_finish.with_own_instance`); no
    # leaf resolves it. Asked only when a leaf takes it, so a selector combination is still refused before any
    # default (05O review R4) -- and read at most once (the value above when it was read).
    handed = None if chosen is not None and not resolved else [lambda: resolved[0] if resolved else _own()]
    from baton_v12 import command_line
    token, owned = command_line.SELECTED.set(chosen), command_line.OWN.set(handed)
    try:
        return _selected_main(argv)
    finally:
        command_line.OWN.reset(owned)
        command_line.SELECTED.reset(token)


# 05O: the Authority named by its store and UUID instead of --instance.
AUTHORITY_PAIR = ("--authority-store", "--authority-uuid")


def _own():
    """This command's own instance (`instance.own_selector`), or None: a release's or a source run's command."""
    from tools import instance
    try:
        return instance.own_selector()
    except (instance.InstanceRefusal, OSError, ValueError):
        return None


def _selected_main(argv):
    """`main` after the one selector is read: renames refused, then the subcommand dispatched."""
    from tools import cli_renames
    # 01L S6a: AN OLD SPELLING IS REFUSED WITH THE EXACT NEW ONE, never
    # served under its old name and never a dead end.
    said = cli_renames.refusal(argv)
    if said is None and not any(word in ("-h", "--help") for word in argv):
        # 035: `--request-id` is the one retry operand; a former one refuses.
        said = cli_renames.former_request(argv)
    if said is None:
        # 05A: a flag spelled with a former word refuses naming its new spelling.
        said = cli_renames.flag_refusal(argv)
    if said is not None:
        raise command_errors.CommandRefusal(said)
    if _renamed_leaf(argv):
        return _with_renamed_flags(argv)
    return _dispatch(argv)


INSTANCE = "--instance"


def _abbreviates(name):
    return len(name) > 2 and name != INSTANCE and INSTANCE.startswith(name)


def selected(argv):
    """Job 078: `argv` with its one `--instance` given as `--instance=<real path>`.

    Reads nothing but the words, then resolves the one selector (realpath of
    the path as typed: a project link and `..` resolve as the kernel does).
    Refused, with nothing run: the flag given more than once (in any spelling),
    an abbreviation of it (`--inst`, `--insta=PATH`) and the flag without a
    value. A word not starting with `--` is a value (`-` included). Each
    refusal carries its fix as argv exits: the same command with
    `--instance=PATH` once, at the END of its words (before any `--`), where
    every verb reads it; with no value, a template naming <instance.json>.
    Words after `--` are operands."""
    end = argv.index("--") if "--" in argv else len(argv)
    rest, values, short, missing, first, at = [], [], [], False, None, 0
    while at < len(argv):
        word = argv[at]
        name = word.split("=", 1)[0]
        if at >= end or not (name == INSTANCE or _abbreviates(name)):
            rest.append(word)
            at += 1
            continue
        if "=" in word:
            value, at = word.split("=", 1)[1], at + 1
        elif at + 1 < end and not argv[at + 1].startswith("--"):
            value, at = argv[at + 1], at + 2
        else:
            value, at = "", at + 1
        first = len(rest) if first is None else first
        if value:
            values.append(value)
        else:
            missing = True
        if name != INSTANCE:
            short.append(name)
    if first is None:
        return list(argv)
    if missing or short or len(values) > 1:
        _refuse_selector(argv, rest, first, values, short, missing)
    resolved = os.path.realpath(values[0])
    _TYPED[resolved] = values[0]
    return [*rest[:first], INSTANCE + "=" + resolved, *rest[first:]]


# 07Z: the one selector of this invocation as the operator typed it, by the real path `selected` handed on.
_TYPED = {}


def typed(selector):
    """The instance selector as the operator typed it, when `selected` resolved it to `selector`; else `selector`.
    Only what is PRINTED uses it: every read goes through the resolved path."""
    return _TYPED.get(selector, selector)


def _refuse_selector(argv, rest, first, values, short, missing):
    said = []
    if missing:
        said.append("--instance without its instance.json")
    if len(values) > 1:
        said.append("the instance " + str(len(values)) + " times (" + ", ".join(values) + ")")
    if short:
        said.append(", ".join(short) + ", an abbreviation of --instance (flags are never abbreviated)")
    refusal = command_errors.CommandRefusal(
        "`" + COMMAND + " " + argv[0] + "` was given " + "; and ".join(said)
        + "; give --instance once, spelled in full, naming the instance you mean. Nothing was run.")
    at = rest.index("--") if "--" in rest else len(rest)

    def command(value):
        return command_errors.installed_argv([*rest[:at], INSTANCE + "=" + value, *rest[at:]])
    distinct = list(dict.fromkeys(values))
    if distinct:
        refusal.exits = [dict(label="instance", command=command(one), text="run it on " + one + " only") for one in distinct]
    else:
        refusal.exits = [dict(label="instance", command=command("<instance.json>"), text="name the instance",
                              fill=["<instance.json>"])]
    raise refusal


def _dispatch(argv):
    subcommand, operands = argv[0], argv[1:]
    if subcommand not in COMMANDS:
        command_errors.diagnostic("refused: no subcommand named " + repr(subcommand)
              + "; this command serves " + ", ".join(sorted(COMMANDS)),
              file=sys.stderr)
        return 2
    given = _request_id(operands)
    if given is None:
        return COMMANDS[subcommand](operands)
    return _receipt_spelling(given, lambda: COMMANDS[subcommand](operands))


def _renamed_leaf(argv):
    from tools import cli_renames
    return bool(cli_renames._flag_rows(argv))


def _with_renamed_flags(argv):
    """05A: serve a leaf whose flags were renamed. The owning parser gets its
    wire spelling; everything it says is shown in the user's spelling."""
    import contextlib
    import io
    from tools import cli_renames
    wire = cli_renames.flag_wire(argv)
    if not any(word in ("-h", "--help") for word in argv):
        # A running command's output streams (e.g. `view --interval`); only
        # its refusal is respelled.
        try:
            return _dispatch(wire)
        except command_errors.CommandRefusal as refusal:
            respelled = command_errors.CommandRefusal(cli_renames.flag_text(argv, str(refusal)))
            # 07U: and the commands it carries as data, already in the owner's spelling, kept.
            respelled.exits = getattr(refusal, "exits", None)
            raise respelled from None
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return _dispatch(wire)
    finally:
        sys.stdout.write(cli_renames.flag_text(argv, out.getvalue()))
        sys.stderr.write(cli_renames.flag_text(argv, err.getvalue()))
        sys.stdout.flush()


def _request_id(operands):
    """The `--request-id` an acting command was given, or None (help and reads keep their output)."""
    if any(word in ("-h", "--help") for word in operands):
        return None
    for index, word in enumerate(operands):
        if word == "--request-id" and index + 1 < len(operands):
            return operands[index + 1]
        if word.startswith("--request-id="):
            return word.split("=", 1)[1]
    return None


def _receipt_spelling(given, act):
    """035: ONE RECEIPT FIELD NAME. The receipt an acting command prints names
    the caller's id `request_id`, as the operand is spelled. Display only: an
    owner's stored receipt keeps `operation_id`, an id the owner derived is
    never relabelled, and nested historical receipts are shown as recorded."""
    import contextlib
    import io
    import json
    held = io.StringIO()
    try:
        with contextlib.redirect_stdout(held):
            return act()
    finally:
        text = held.getvalue()
        try:
            shown = json.loads(text)
        except ValueError:
            shown = None
        if type(shown) is dict and shown.get("operation_id") == given and "request_id" not in shown:
            shown["request_id"] = shown.pop("operation_id")
            text = json.dumps(shown, sort_keys=True) + "\n"
        sys.stdout.write(text)
        sys.stdout.flush()


def cli(argv=None):
    """Installed/source executable boundary; main remains the Python dispatcher."""
    return command_errors.run(main, sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(cli())
