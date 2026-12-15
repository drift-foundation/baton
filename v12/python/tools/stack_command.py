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

# Every child the supervisor starts, and the module that owns each one. A
# frozen build cannot resolve `-m`, so this is the table that replaces it.
# The children the supervisor starts. `manager` is `job_manager`, whose OWN
# verb (`serve` or `status`) is one of its operands -- naming the subcommand
# after one of those verbs would have made the other one read as a lie.
CHILDREN = ("manager", "publish", "view", "logs")


def frozen():
    """Is this process the bundled command rather than an interpreter?

    PyInstaller sets `sys.frozen` and `sys._MEIPASS`; both are read rather than
    one, because a bundle that set only the first would be some other tool's.
    """
    return bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")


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


def _view(operands):
    from tools import job_viewer
    return job_viewer.main(operands)


def _logs(operands):
    """W198667: one attempt's retained raw output, from the DEPLOYED command.

    Review 2026-09-18T02-31-51Z [5]: the module advertised a
    `baton-attempt-logs` program that nothing installed, and it lives outside
    the packaged `src` tree so a console script could not reach it either. An
    operator reading evidence after an incident has the DEPLOYED bundle, not a
    checkout -- so the supported invocation is this bundle's own subcommand,
    which is the same surface `status` and `monitor` are reached by.
    """
    from tools import attempt_logs_command
    return attempt_logs_command.main(operands)


def _attempt_diagnostics(operands):
    """W333486: the READ-ONLY attempt diagnostic report, from this bundle.

    Served here for the reason `logs`, `record` and `disposition` are: an
    operator reading evidence after an incident holds the DEPLOYED bundle and
    not a checkout, so the supported invocation is this bundle's own
    subcommand. The report itself opens no store and spawns nothing.

    AND A SOURCE-LEVEL ENTRY IS NOT A DEPLOYED ONE. This table is the source
    of truth for what the command serves; an installed bundle built before
    this entry existed does not carry it until it is rebuilt, which this Work
    does not do.
    """
    from tools import attempt_diagnostics
    return attempt_diagnostics.main(operands)


def _stack(subcommand):
    """The four `tools.stack` verbs, which take their verb LAST.

    `stack.main` parses `--root` as a top-level operand ahead of the
    subcommand -- a fact an earlier review established the hard way, when the
    reversed order was refused by argparse and the publisher exited at once.
    So the verb is appended rather than prepended, once, here.
    """
    def running(operands):
        from tools import stack

        operands = list(operands)
        head = []
        # AND A VERB'S OWN OPTIONS COME AFTER IT. `monitor --interval` is the
        # monitor's, and argparse reads a subcommand's options only after the
        # subcommand -- so the instance selection (top-level) is split from
        # everything else rather than the whole list being appended to.
        while operands:
            if operands[0] in ("--instance", "--root") and len(operands) > 1:
                head += operands[:2]
                operands = operands[2:]
                continue
            if operands[0].startswith(("--instance=", "--root=")):
                head.append(operands[0])
                operands = operands[1:]
                continue
            break
        return stack.main(head + [subcommand] + operands)
    return running


def _bootstrap(operands):
    from tools import bootstrap
    return bootstrap.main(operands)


def _record(operands):
    """W321688: the canonical dossier binding and the recovery set.

    READ-ONLY BY DEFAULT and part of the installed command for the reason
    `logs` is: the question "where does this Work's record live, and is the
    evidence it cites still intact" is asked OF A DEPLOYMENT, by an operator
    holding the bundle rather than a checkout. The pilot assessment found no
    such verb here at all, which is why standing a new v12 Work up had no
    supported way to say where its record is.
    """
    from tools import dossier_command
    return dossier_command.main(operands)


def _disposition(operands):
    """W321689: the owner's disposition and the delivery's closure.

    PART OF THE INSTALLED COMMAND for the reason `record` is, one step further
    on. The question `record` answers is where a Work's record lives; this one
    answers what the HUMAN owes on it -- is a reviewed candidate waiting for a
    decision, was it approved, was the approved result actually integrated and
    by whom -- and the pilot assessment found no such verb anywhere in this
    table. An owner holding the deployed bundle could reach `Session.approve`
    and `Session.close` only by writing Python against the package.
    """
    from tools import disposition_command
    return disposition_command.main(operands)


def _work(operands):
    """W29401: this deployment's Work LABELS -- plain cross-cutting values.

    PART OF THE INSTALLED COMMAND for the reason `record` and `disposition`
    are: W29400's label API has been accepted authority behaviour, and this
    table exposed none of it -- so "which Work here carries this label", and
    every mutation of one, was reachable only by writing Python against the
    package. W29401 was parked because v12 had no CLI; this is the Work-label
    part of that remainder.

    AND IT IS ITS OWN VOCABULARY. `work label-work` is not v11's `baton
    label`, which binds a THREAD to a Work, and not the Worker Manager's OCI
    runtime labels, which are container execution identity. The spelling of
    the verb is what keeps the three apart at this table.
    """
    from tools import work_command
    return work_command.main(operands)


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

    from baton_v12 import version as application
    from tools import build_stamp, release_label

    said = {"command": COMMAND, "frozen": frozen(),
            "version": application.VERSION,
            # Job 04A: the release version, "staged <id>" or "dev build",
            # read from the `release.json` beside this executable.
            "release": release_label.stated(release_label.running()),
            "build_stamp": build_stamp.stamped(),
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


def _pool(operands):
    """W202663 / W321608: compose and admit workers of an installed instance."""
    from tools import pool
    return pool.main(operands)


def _catalog(operands):
    from tools import project_catalog
    return project_catalog.main(operands)


def _writer_preflight(operands):
    from tools import writer_preflight
    return writer_preflight.main(operands)


COMMANDS = {
    "writer-preflight": _writer_preflight,
    "catalog": _catalog,
    "bootstrap": _bootstrap,
    "start": _stack("start"), "stop": _stack("stop"),
    "status": _stack("status"), "publish": _stack("publish"),
    # THE INSTALLED MONITOR. `view` is the raw viewer over a named document;
    # `monitor` derives this instance's own snapshot, so an operator watching a
    # deployment names the instance rather than a path inside it.
    "monitor": _stack("monitor"),
    # W386308: THE READ-ONLY TERMINAL INTERFACE over the same snapshot `monitor`
    # derives; it reads and nothing else.
    "tui": _stack("tui"),
    # READ-ONLY, and part of the installed command because the question --
    # "what is this deployment's repository, actually?" -- is asked of a
    # deployment, from wherever it is installed.
    "repository": _stack("repository"),
    # W386447: THE OWNER-RUN IN-PLACE RUNTIME UPGRADE of a stopped instance,
    # run from the NEW runtime: `upgrade-runtime --instance X --distro D`.
    "upgrade-runtime": _stack("upgrade-runtime"),
    "snapshot": _stack("snapshot"),
    "upgrade": _stack("upgrade"),
    # THE ONE-TIME JOB STORE CONVERSION (schema 16 -> 17) of a stopped
    # instance, run from the NEW runtime before `upgrade-runtime`:
    # `job-store --instance X convert|verify|cutover|show`.
    "job-store": _stack("job-store"),
    "authority-store": _stack("authority-store"),
    "manager": _manager, "view": _view, "logs": _logs,
    # THE CANONICAL RECORD SURFACE. W321688; read-only verbs take a read-only
    # authority handle, so asking a serving deployment where a record lives
    # takes no write lock on it.
    "record": _record,
    # THE OWNER'S OWN SURFACE. W321689; `pending` is read-only like `record
    # read`, and the three acts open the authority writably and perform every
    # durable transition through a participant-bound session.
    "disposition": _disposition,
    # W29401: THE WORK-LABEL SURFACE. `labels` and `list` are read-only like
    # `record read` and take a read-only authority handle; the two mutations
    # perform every durable act through a participant-bound session.
    "work": _work,
    "identity": _identity,
    # W321608: THE POOL VERBS -- composing a worker document for THIS
    # instance and admitting one -- are installation tooling (OBS-0a), so an
    # operator holding the bundle reaches them without a checkout.
    "pool": _pool,
    # W333486: READ-ONLY, and a pure projection over one status document.
    "attempt-diagnostics": _attempt_diagnostics,
}


COMMAND_HELP = {
    "writer-preflight": "Qualify a selected writer-trust manifest.",
    "catalog": "Inspect and maintain registered projects and teams.",
    "bootstrap": "Install or validate an instance from explicit inputs.",
    "start": "Start instance services.",
    "stop": "Stop instance services.",
    "status": "Read durable Job status and service health.",
    "publish": "Publish status snapshots.",
    "monitor": "Watch Job status in text.",
    "tui": "Browse Job status in the read-only terminal UI.",
    "repository": "Show the instance repository.",
    "upgrade-runtime": "Replace a stopped instance runtime.",
    "snapshot": "Capture or verify an instance backup.",
    "upgrade": "Drain, stop and upgrade an instance forward.",
    "job-store": "Convert, verify or inspect the Job store.",
    "authority-store": "Convert, verify or inspect the Authority store.",
    "manager": "Submit and control Jobs, Runs and phases.",
    "view": "Render a retained status document.",
    "logs": "Read retained attempt logs.",
    "record": "Bind and inspect Work records and recovery evidence.",
    "disposition": "Record owner acceptance, integration and closure.",
    "work": "Inspect Works, discussions, prerequisites, labels and tags.",
    "identity": "Report this runtime build and its resources.",
    "pool": "Compose, check and admit configured workers.",
    "attempt-diagnostics": "Report diagnostics from a retained status document.",
}


def _version():
    """What this build IS, in one line, before anything else can fail.

    OWNER-VERSION-STAMP-20260916.md: `--version` must answer with the
    development checkout and the repository tool BOTH unavailable, without
    opening an instance store, reading a credential or starting a runtime. It
    reads one captured file beside the executable and prints a string.
    """
    from baton_v12 import version as application
    from tools import build_stamp

    print(application.stated(build_stamp.stamped()))
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # BEFORE THE PARSER, because `--version` is not one of the subcommands and
    # must not be reachable only by arranging the rest of a command line
    # correctly.
    if argv and argv[0] in ("-V", "--version"):
        return _version()
    from tools import cli_help
    parser = command_errors.ArgumentParser(
        prog=COMMAND, add_help=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Commands:\n" + cli_help.listing(COMMAND_HELP),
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
    subcommand, operands = argv[0], argv[1:]
    if subcommand not in COMMANDS:
        command_errors.diagnostic("refused: no subcommand named " + repr(subcommand)
              + "; this command serves " + ", ".join(sorted(COMMANDS)),
              file=sys.stderr)
        return 2
    return COMMANDS[subcommand](operands)


def cli(argv=None):
    """Installed/source executable boundary; main remains the Python dispatcher."""
    return command_errors.run(main, sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(cli())
