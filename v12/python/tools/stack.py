"""The persistent v12 stack's lifecycle: start, stop, status.

W183883. An operator runs the v12 scheduler and its read-only monitor BESIDE a
running v11, from `v12/justfile`. This module owns the parts a justfile recipe
should not: which processes are ours, where their state lives, how the child
reaches this distribution's package, and how the monitor's snapshot is
published.

WHAT IT IS NOT. It is not a scheduler. `job_manager serve` is the scheduler and
this starts exactly that, with the operator's own stores and the accepted
`tools.stage_execution:factory`. There is no dummy loop here, and a stack that
cannot be configured REFUSES rather than reporting a comfortable idle.

TWO OWNED PROCESSES, NOT ONE:

  manager    `job_manager serve`   -- the control loop, which reconciles
  publisher  this module           -- writes the status document the viewer reads

The publisher exists because `JOB-VIEWER.md` requires ATOMIC snapshot
publication and the viewer reads a DOCUMENT rather than a store. Putting it in
`start` rather than in `monitor` is what makes "stopping the monitor does not
stop scheduling" true: the monitor only ever reads a file.

OWNERSHIP IS PROVED, NOT ASSUMED, AND IT HAS FOUR ANSWERS. A pid file is a
claim, and pids are reused -- the recorded pid may be somebody else's process
by the time `stop` reads it. So every record carries the process's own start
time from `/proc/<pid>/stat`, and a process matches only when BOTH the pid and
that start time agree. Nothing is signalled on a pid alone.

  absent   there is no record: nobody claimed this role
  live     the pid exists and its start time agrees: ours, and running
  gone     POSITIVELY not ours any more -- no `/proc` entry, a start time that
           disagrees (the pid was reused), or state `Z` (exited, unreaped)
  unknown  we looked and could not tell: a record we cannot read or interpret,
           or a `/proc` read we were denied

REVIEW 2026-09-16T05-15-54Z [R2] IS WHY `unknown` EXISTS AS ITS OWN WORD. It
used to collapse into "not running", so an unreadable record let `start`
replace a manager that was still alive, and a denied `/proc` read was reported
as positive absence. Only `gone` licenses clearing a record, and only `live`
licenses a signal.

AND ADMISSION IS SERIALIZED. [R1]: the transition is read-decide-spawn-record,
and two starts both read absence, both spawned, and the second pair's records
erased the first pair's -- four processes, two of which nobody could ever stop
again. One exclusive lock over the WHOLE transition, taken by `start` and by
`stop`, is what makes "repeatable without duplicates" true under concurrency
rather than only in sequence.
"""
from tools import command_errors
import argparse
import contextlib
import datetime
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time

from tools import job_observation

SCHEMA = "baton.v12.stack/1"
ROOT_ENV = "BATON_V12_STACK_ROOT"
CONFIG_ENV = "BATON_V12_STAGE_EXECUTION_CONFIG"

# What `start` needs named before it will start anything. None is defaulted
# into the checkout: the external state root exists to keep runtime state out
# of the tree, and a default store would put it straight back.
REQUIRED = ("BATON_V12_JOB_STORE", "BATON_V12_CONTROL_STORE",
            "BATON_V12_AUTHORITY_UUID", CONFIG_ENV)

MANAGER = "manager"
PUBLISHER = "publisher"
PROCESSES = (MANAGER, PUBLISHER)

# The four ownership answers. See the module docstring.
ABSENT, LIVE, GONE, UNKNOWN = "absent", "live", "gone", "unknown"

# The status document this launcher will read, PINNED rather than imported.
# `baton_v12.job_manager.documents.STATUS_SCHEMA` is the one authority for this
# string; copying it keeps the lifecycle helper standard-library-only, so
# `just status` still answers on an installation too broken to import the
# package -- which is exactly when an operator needs it. The copy cannot drift
# silently: `tests/tools/test_stack.py` holds it equal to the original.
STATUS_SCHEMA = "baton.v12.job-status/9"
MANUAL_STATUS_SCHEMA = "baton.v12.job-status/10"

# What `job_manager serve` prints on stderr once its deployment has composed.
# REVIEW 2026-09-16T06-00-07Z [C3]: an observer's published snapshot is
# evidence about the OBSERVER. `observation_from` builds a reader from a held
# configuration; `operations_from` opens the Authority, mints and authorizes
# five sessions, runs three worker preflights, opens the integration store and
# activates the pool. A manager stopped before any of that coexists with an
# observer reading a valid empty store, so publication alone accepted a stack
# that had not initialized.
SERVING_ACKNOWLEDGEMENT = "serving initialization complete: incarnation="

STOP_GRACE_SECONDS = 10.0
PUBLISH_SECONDS = 5
# 04B: while a read is in flight, or a live runtime (or MANUAL Job, or a
# pending change) makes every document need a read, the publisher cycles at
# this floor instead of `PUBLISH_SECONDS`: a read that lands is published at
# once and the next one starts a floor later, so the published age stays
# about one read time rather than a read time plus a whole interval.
PUBLISH_FLOOR_SECONDS = 0.5
# How long `start` waits for POSITIVE acknowledgement that the stack came up.
# It has to cover a real composition: the manager opens the Job, control,
# Authority and integration stores, mints and authorizes five sessions,
# certifies each worker's profile and activates the pool before its first tick.
READY_SECONDS = 60.0
# How long a lifecycle operation waits for admission before refusing. Longer
# than a start's readiness wait would let two operators queue behind each other
# without knowing it; shorter would refuse an ordinary overlapping stop.
ADMISSION_SECONDS = 30.0
LOCK = "lifecycle.lock"

# This distribution, and the package directory `pyproject.toml` declares under
# `package-dir = {"" = "src"}`.
DISTRIBUTION = Path(__file__).resolve().parent.parent
PACKAGE_PATH = DISTRIBUTION / "src"


class StackRefusal(Exception):
    """An operator-facing refusal. Its text is the whole message."""


def state_root(environ=None):
    environ = os.environ if environ is None else environ
    chosen = environ.get(ROOT_ENV)
    if chosen:
        return Path(chosen)
    base = environ.get("XDG_STATE_HOME") or os.path.join(
        environ.get("HOME", "/tmp"), ".local", "state")
    return Path(base) / "baton-v12-stack"


def _record(root, name):
    return Path(root) / (name + ".json")


def snapshot_path(root):
    """The status document the publisher writes and the viewer reads."""
    return Path(root) / "status.json"


def log_path(root, name):
    return Path(root) / (name + ".log")


def _lifecycle(verb, root=None):
    """061 (review r2, R3): lifecycle `verb` as a command that runs from any directory and reaches THIS stack:
    the checkout's v12 justfile for a source run, the instance's own command for an installed one.

    07R (review r4): AN INSTALLED STACK IS NAMED BY ITS OWN INSTANCE, whoever runs the command -- the unpacked
    release CLI targeting it has no instance of its own. `root` is the stack root this refusal is about; the
    instance installed around it (its layout's `state`) decides, through `instance.lifecycle`."""
    from tools import cli_renames, instance, instance_name, stack_command
    spoken = cli_renames.spoken_by({"cli_spelling": cli_renames.SPELLING}, [verb])
    selector = None
    if root is not None:
        # 07Z (07R review r5): `--root state` names the root as typed. It is compared by its real path and printed
        # absolute WITHOUT collapsing `..` (which the kernel resolves after a symlink, not before).
        shown = os.path.join(os.getcwd(), str(root))
        real = os.path.realpath(root)
        held = instance.installed(os.path.dirname(real))
        if held is not None and os.path.realpath(instance.layout(held["destination"])["state"]) == real:
            selector = held
        elif stack_command.frozen():
            # A stack root no installed instance owns, from a release: the bundle's own command reaches it by --root.
            return command_errors.command_text([*spoken, "--root", shown])
    if selector is None and not stack_command.frozen():
        return instance_name.command([verb])
    if selector is None:
        try:
            selector = instance.read(instance.own_selector())
        except instance.InstanceRefusal:
            # 07Z: never a `just` line from a release: the installed command, its instance a placeholder.
            return command_errors.command_text([*spoken, "--instance", "<instance.json>"])
    # 07R: by the instance's channel, in the one place that decides it: a release instance has no justfile.
    return instance.lifecycle(instance.layout(selector["destination"]), verb, instance.channel(selector),
                              selector.get("identity"))


def lock_path(root):
    return Path(root) / LOCK


# -- the child's runtime ------------------------------------------------------


def child_environment(environ=None):
    """The environment a child of this stack actually needs to import.

    REVIEW 2026-09-16T05-15-54Z [R3]. The recipes ran a bare `python3 -m
    tools.job_manager` from `v12/python`, and `tools/job_manager.py` imports
    `baton_v12`, which lives under `src` because `pyproject.toml` declares
    `package-dir = {"" = "src"}`. So the documented child died at once on
    `ModuleNotFoundError: No module named \'baton_v12\'` -- and `start`, which
    only checked that the kernel had forked something, printed `started` and
    returned 0. `job_viewer` imports the same package, so `monitor` was broken
    for the identical reason.

    `DEPLOYMENT.md` states the prerequisite as `PYTHONPATH=src:.` throughout.
    It is built here ABSOLUTELY rather than relatively: a relative entry is
    resolved against whatever directory a child happens to run in, which is the
    same fault this module already refuses for a relative store. An operator's
    own PYTHONPATH is kept, after ours, rather than discarded.
    """
    prepared = dict(os.environ if environ is None else environ)
    wanted = [str(PACKAGE_PATH), str(DISTRIBUTION)]
    inherited = [part for part in (prepared.get("PYTHONPATH") or "").split(os.pathsep)
                 if part and part not in wanted]
    prepared["PYTHONPATH"] = os.pathsep.join(wanted + inherited)
    return prepared


# -- process identity --------------------------------------------------------


def _proc(pid):
    """(state, start time) for a pid, or why we cannot say.

    Answers `("absent", None)` only for a POSITIVE absence -- the kernel says
    there is no such process -- and `("unknown", None)` when the read was
    denied or the record made no sense. [R2]: those were one answer before, so
    a `/proc` this process may not read reported as "nobody is there".

    The comm field is parenthesised and may itself contain spaces and
    parentheses, so the split is anchored on the LAST ')'.
    """
    try:
        with open("/proc/%d/stat" % pid, "rb") as handle:
            raw = handle.read()
    except (FileNotFoundError, ProcessLookupError):
        return "absent", None
    except PermissionError:
        # 028/03Q: where `/proc` is denied (a stricter confinement). A DENIED
        # read consults the delivered narrow accounting reader, which answers
        # from the same kernel record; no answer remains "unknown", never
        # "absent", exactly as before.
        from tools import process_accounting
        answer = process_accounting.mediated("started %d" % pid)
        if answer and answer.get("absent") is True:
            return "absent", None
        if answer and type(answer.get("state")) is str and type(answer.get("started")) is int:
            return answer["state"], answer["started"]
        return "unknown", None
    except OSError:
        return "unknown", None
    tail = raw[raw.rfind(b")") + 2:].split()
    if len(tail) < 20:
        return "unknown", None
    try:
        return tail[0].decode(), int(tail[19])
    except (ValueError, UnicodeDecodeError):
        return "unknown", None


def started_at(pid):
    """The process's own start time, which is what identifies it beside a pid.

    Returns None when the process does not exist OR when we could not tell;
    only `_spawn` uses it, and there the two cases are the same one -- a child
    we just forked and can no longer identify is a child we will not record.
    """
    return _proc(pid)[1]


def ownership(record):
    """What we POSITIVELY know about the process a record names.

    One of ABSENT, LIVE, GONE, UNKNOWN. A TERMINATED-BUT-UNREAPED process
    still HAS a `/proc` entry with its original start time, so an identity
    match alone reports a zombie as running; state 'Z' is the difference
    between "still running" and "not yet reaped".
    """
    if record is None:
        return ABSENT
    if type(record) is not dict or record.get("unreadable"):
        return UNKNOWN
    pid, start = record.get("pid"), record.get("started_at")
    if type(pid) is not int or type(start) is not int or pid <= 0:
        # A record we cannot interpret is not the same as no record: something
        # claimed this role and we cannot say what happened to it.
        return UNKNOWN
    state, observed = _proc(pid)
    if state == "absent":
        return GONE
    if state == "unknown":
        return UNKNOWN
    if observed != start:
        # The pid exists and is somebody else's. Positively not ours.
        return GONE
    return GONE if state == "Z" else LIVE


def alive(record):
    """Is the process this record names still running, and still the same one?"""
    return ownership(record) == LIVE


def serving(root):
    """THE ONE "IS THIS STACK STOPPED" READ: [(process, its ownership)] of every supervisor under state `root` that
    is live or unverifiable (`UNKNOWN` is no proof of absence). Empty means stopped."""
    return [(name, held) for name in PROCESSES for held in (ownership(read_record(root, name)),) if held in (LIVE, UNKNOWN)]


def publisher_may_run(root):
    """04B: is a publisher possibly running for this root? Only a record
    positively ABSENT or GONE says no; an unverifiable one (`UNKNOWN`) is
    not proof of absence, so a viewer then reads the file (and shows it
    STALE if nobody is writing it) rather than reading the stores itself."""
    return ownership(read_record(root, "publisher")) not in (ABSENT, GONE)


def read_record(root, name):
    place = _record(root, name)
    try:
        value = json.loads(place.read_bytes())
    except FileNotFoundError:
        return None
    except (ValueError, OSError):
        # A record we cannot read is reported as unreadable rather than as an
        # absence: "nobody is running" and "we cannot tell" are different.
        return {"unreadable": True}
    if type(value) is not dict or value.get("schema") != SCHEMA:
        return {"unreadable": True}
    return value


def write_record(root, name, record):
    place = _record(root, name)
    temporary = place.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    os.replace(temporary, place)


def clear_record(root, name):
    try:
        _record(root, name).unlink()
    except FileNotFoundError:
        pass


# -- admission ----------------------------------------------------------------


@contextlib.contextmanager
def admission(root, *, wait=ADMISSION_SECONDS, sleep=time.sleep,
              monotonic=time.monotonic):
    """Exclusive admission for a whole ownership transition.

    REVIEW 2026-09-16T05-15-54Z [R1]. `start` read the records, decided, spawned
    and then wrote the records, with nothing covering the gap. Two starts both
    read absence, both spawned a manager and a publisher, and the second pair's
    records overwrote the first pair's: four live processes, two ownership
    records, and two processes no later `stop` could ever find. Repeating a
    start SEQUENTIALLY proved nothing about that.

    `stop` takes the same lock, so a stop cannot interleave with a start
    either -- otherwise a stop could clear a record for a process a start was
    at that moment replacing.

    An `flock` rather than a lock FILE, because a lock file is a claim with the
    same problem as a pid file: it outlives whatever wrote it. A kernel lock is
    released when the holder exits, however it exits, so an operator who kills
    a start does not have to know about a stale lock to run the next one.
    O_CLOEXEC so the lock never reaches a child we are about to spawn.
    """
    Path(root).mkdir(parents=True, exist_ok=True)
    handle = os.open(str(lock_path(root)),
                     os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        deadline = monotonic() + wait
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as failure:
                if failure.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if monotonic() >= deadline:
                    raise StackRefusal(
                        "another v12 stack lifecycle operation holds %s and "
                        "did not release it within %gs; nothing was started or "
                        "stopped. Run `%s` to see what is there."
                        % (lock_path(root), wait, _lifecycle("status", root)))
                sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        os.close(handle)


# -- configuration -----------------------------------------------------------


def configured(environ=None):
    """The operands `start` needs, or a refusal naming every missing one.

    Named all at once rather than one per attempt: an operator setting these up
    for the first time should see the whole list, not discover it four runs in.
    """
    environ = os.environ if environ is None else environ
    missing = [name for name in REQUIRED if not environ.get(name)]
    if missing:
        raise StackRefusal(
            "the v12 stack is not configured: set " + ", ".join(missing)
            + ", or name the installed instance, whose instance.json sets them all: `"
            + command_errors.command_text(command_errors.selecting(["status"], "<instance.json>"))
            + "` (the same --instance after start, stop or monitor). Nothing is defaulted "
              "into the checkout, because runtime state belongs outside it.")
    settings = {name: environ[name] for name in REQUIRED}
    for name in (CONFIG_ENV, "BATON_V12_JOB_STORE", "BATON_V12_CONTROL_STORE"):
        if not os.path.isabs(settings[name]):
            raise StackRefusal(name + " must be an absolute path; " + settings[name]
                               + " is relative, and a relative store resolves "
                                 "against whatever directory the recipe ran from")
    if not Path(settings[CONFIG_ENV]).is_file():
        raise StackRefusal("the stage-execution configuration named by " + CONFIG_ENV
                           + " does not exist: " + settings[CONFIG_ENV]
                           + ". A stack with no worker configuration is not an idle "
                             "stack, and reporting it as one would hide the gap.")
    return settings


# -- start -------------------------------------------------------------------


def _python():
    return sys.executable or "python3"


def incarnation():
    """A fresh incarnation for every manager process start.

    `DEPLOYMENT.md` requires one, and [C3] gives it a second job: it is what
    ties a serving acknowledgement in the log to THIS start rather than to a
    previous one that happened to leave a line behind.
    """
    return "v12-stack-%d-%d" % (os.getpid(), time.time_ns())


def _child(subcommand, operands):
    """One child's argv, in whichever form this process is running in.

    W183883, OWNER-PYINSTALLER-20260916.md. These used to be
    `sys.executable -m tools.X`, which is right for an interpreter and WRONG
    for a bundle: in a frozen build `sys.executable` is the application itself
    and `-m` means nothing to it, so a deployed supervisor would have started
    copies of itself with operands it does not understand. `stack_command`
    owns the one place the two forms differ.
    """
    from tools import stack_command
    return stack_command.bundled_argv(subcommand, operands)


def manager_argv(settings, named):
    # 01L S6a: the control loop is `scheduler serve` (formerly `manager ... serve`).
    return _child("scheduler", [
            "serve",
            "--store", settings["BATON_V12_JOB_STORE"],
            "--incarnation", named,
            "--authority-uuid", settings["BATON_V12_AUTHORITY_UUID"],
            "--control", settings["BATON_V12_CONTROL_STORE"],
            "--operations", "tools.stage_execution:factory"])


def publisher_argv(root):
    # `--root` is a TOP-LEVEL operand, so it precedes the subcommand. Found by
    # running the recipes rather than by reading them: argparse refused the
    # reversed order, the publisher exited at once, and `status` correctly
    # reported it stale while the manager ran. `stack_command` appends the verb
    # for this reason, so only the root is named here. 01L S6e: the
    # publisher is `instance publish`, the child of the same runtime.
    return _child("instance", ["publish", "--root", str(root)])


def _log_tail(root, name, lines=12):
    """The child's own last words, which are the concrete reason it failed."""
    try:
        text = log_path(root, name).read_text(errors="replace")
    except OSError:
        return "(no readable log at " + str(log_path(root, name)) + ")"
    kept = [one for one in text.splitlines() if one.strip()][-lines:]
    return "\n".join("    " + one for one in kept) if kept else "(its log is empty)"


def _spawn(root, name, argv, environ, extra=None):
    """Start one owned process detached from this shell, recording its identity.

    ONE RECORD WRITE, AND IT PUBLISHES THE WHOLE IDENTITY. REVIEW
    2026-09-16T06-35-51Z [D1]: the caller used to write the record a SECOND time
    to add the manager's incarnation, and only then registered the process for
    rollback -- so a failure in that second write escaped with the manager live
    and outside the unwind list. `extra` exists so there is no second write to
    fail rather than a second write that is guarded.

    [R1], last clause: a spawn that could not be RECORDED used to leave the
    process running and unowned, which is exactly the orphan the admission lock
    exists to prevent. The child is a `Popen` we own, so it can be stopped by
    object identity -- not by a bare pid, which is the thing this module refuses
    to signal anywhere else.
    """
    try:
        before = log_path(root, name).stat().st_size
    except OSError:
        before = 0
    log = open(log_path(root, name), "ab", buffering=0)
    try:
        child = subprocess.Popen(
            argv, cwd=str(DISTRIBUTION),
            env=child_environment(environ), stdin=subprocess.DEVNULL,
            stdout=log, stderr=log, start_new_session=True)
    finally:
        log.close()
    try:
        # Read the start time back from /proc rather than trusting the moment
        # of spawn: this is the value `ownership` and `stop` compare against.
        start = started_at(child.pid)
        if start is None:
            raise StackRefusal(
                name + " exited before it could be identified. Its log says:\n"
                + _log_tail(root, name))
        record = {"schema": SCHEMA, "name": name, "pid": child.pid,
                  "started_at": start, "argv": argv,
                  # WHERE THIS PROCESS'S OUTPUT BEGINS. [C3]: a serving
                  # acknowledgement is only this start's if it was written
                  # after this start opened the log.
                  "log_from": before,
                  "log": str(log_path(root, name))}
        record.update(extra or {})
        write_record(root, name, record)
    except BaseException:
        _reap(child)
        raise
    _ADMITTED.append(child)
    return record


# The children THIS process admitted. A detached stack outlives the command
# that started it, so a `Popen` dropped while its child still runs is the
# intended outcome rather than a leak -- but the interpreter cannot know that,
# and an abandoned handle also leaves an exited child unreaped. Holding them
# lets `_collect` reap the ones that have actually ended.
_ADMITTED = []


def _collect(pid):
    """Reap a child this process started, if it is one of ours and has ended.

    `waitpid` reaches our own children only, so a reused pid cannot be touched
    through it -- which is the same rule `_signal` keeps for the same reason.
    """
    for child in list(_ADMITTED):
        if child.pid == pid:
            if child.poll() is not None:
                _ADMITTED.remove(child)
            return
    try:
        os.waitpid(pid, os.WNOHANG)
    except (ChildProcessError, OSError):
        pass


def _reap(child):
    """Stop and collect a child we own but did not manage to record."""
    for act in (child.terminate, child.kill):
        try:
            act()
            child.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            continue
        except OSError:
            return
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _snapshot_mark(root):
    try:
        return snapshot_path(root).stat().st_mtime_ns
    except OSError:
        return None


def acknowledged(record):
    """Has the process this record names said its deployment composed?

    [C3]. `job_manager serve` prints one line on stderr after
    `_operations_from` returns and before it serves -- which is the only
    statement anywhere that a SERVING deployment initialized, because the
    observer that publishes snapshots composes nothing. The line must name THIS
    record's incarnation and must sit after the offset at which this start
    opened the log, so neither another manager's line nor a previous run's can
    answer for it.
    """
    named = record.get("incarnation")
    if type(named) is not str:
        return False
    try:
        with open(record["log"], "rb") as handle:
            handle.seek(record.get("log_from") or 0)
            written = handle.read()
    except OSError:
        return False
    wanted = (SERVING_ACKNOWLEDGEMENT + repr(named)).encode()
    return wanted in written


def _await_ready(root, mark, expecting, *, started, require_snapshot,
                 ready_seconds, sleep, monotonic, now=time.time):
    """A BOUNDED, POSITIVE acknowledgement that the stack actually came up.

    [R3]: reading a pid's start time immediately after `Popen` proves that the
    kernel forked, and nothing else. The documented child in fact died on
    `ModuleNotFoundError` and `start` reported both processes started and
    returned 0, while `status` reported the manager stale.

    TWO THINGS ARE REQUIRED, and each one answers a different failure:

      every owned process is still LIVE -- which catches an import failure, a
        refused operand and any other early exit; and

      the publisher has written a snapshot DURING this start -- which is the
        only evidence available here that the CONFIGURATION composes, because
        publishing means `job_manager status --observe` read the operator's
        Job and control stores through the real deployment document and
        `tools.stage_execution:observing_factory` held it.

    The second is compared against the mark taken before spawning, so a stale
    snapshot left by a previous run cannot be mistaken for this run's, and the
    document it writes must be valid and fresh BY ITS OWN `observed_at` -- a
    file copied into place is freshly written and stalely observed.

    AND A THIRD, ADDED BY [C3]. The first two are facts about processes and
    about the OBSERVER. `observation_from` builds a reader out of a held
    configuration and composes no deployment, so a manager that never
    initialized -- delayed, stopped, or still opening the Authority -- passed
    this gate while its publisher happily read an empty store. Every manager
    THIS start spawned must therefore have printed its own serving
    acknowledgement, naming this start's incarnation, after this start opened
    its log. A manager that was already running is not this start's to
    acknowledge; the start that admitted it proved it, and its record says so.
    """
    deadline = monotonic() + ready_seconds
    while True:
        for name in PROCESSES:
            record = read_record(root, name)
            held = ownership(record)
            if held != LIVE:
                raise StackRefusal(
                    name + " did not stay up (" + held + "). Its log says:\n"
                    + _log_tail(root, name))
        pending = [record for record in expecting if not acknowledged(record)]
        if not pending:
            if not require_snapshot:
                # Nothing was spawned, so nothing new is owed here: this is the
                # repeated-start path, which publishes no snapshot of its own.
                #
                # AN EXPLICIT OPERAND, NOT `mark is None`. That spelling was
                # wrong and a case caught it: a genuine FIRST start also has no
                # previous snapshot to mark, and would have skipped the
                # observation check entirely.
                return None
            current = _snapshot_mark(root)
            published = snapshot(root, now())
            if (current is not None and current != mark
                    and published["state"] == "fresh"):
                return current
        if monotonic() >= deadline:
            if pending:
                ours = [one["pid"] for one in started]
                inherited = [one for one in pending if one["pid"] not in ours]
                raise StackRefusal(
                    ", ".join(one["name"] for one in pending)
                    + " is running but never acknowledged that its deployment "
                      "composed within %gs, so this stack has NOT been shown "
                      "to have initialized. A published snapshot cannot answer "
                      "for it: the observer composes no deployment."
                    % ready_seconds
                    + ("" if not inherited else
                       " pid %d was ALREADY running when this start arrived, so "
                       "it is not this start's to take away; run `%s` and "
                       "then `%s` if it is stuck."
                       % (inherited[0]["pid"], _lifecycle("stop", root), _lifecycle("start", root)))
                    + " Its log says:\n" + _log_tail(root, pending[0]["name"]))
            raise StackRefusal(
                "every process is running and acknowledged, but no valid, "
                "freshly observed status snapshot was published within %gs, so "
                "this stack has not been shown to compose its observation. The "
                "publisher's log says:\n" % ready_seconds
                + _log_tail(root, PUBLISHER))
        sleep(0.1)


def _unwind(root, started, stream):
    """Take back exactly what this start put up, and say what it could not.

    TRUTHFUL OWNERSHIP DURING CLEANUP [R3]: a record is cleared only for a
    process this unwind positively stopped. One it could not stop keeps its
    record, so the next `stop` can still find it.
    """
    for record in started:
        name = record["name"]
        try:
            _take_back(root, record, stream)
        except BaseException as failure:                     # noqa: BLE001
            # [D1]: ONE PROCESS THAT CANNOT BE TAKEN BACK MUST NOT STOP THE
            # OTHERS BEING ACCOUNTED FOR. The record stays either way, so the
            # next stop can still find whatever this could not.
            print("could not unwind %s (%s: %s; record retained)"
                  % (name, type(failure).__name__, failure), file=stream)


def _take_back(root, record, stream):
    """Stop one process this start admitted, or say why its record stays."""
    name = record["name"]
    try:
        _signal(record, signal.SIGTERM)
    except StackRefusal as refusal:
        print("could not unwind %s: %s (record retained)" % (name, refusal),
              file=stream)
        return
    for _ in range(100):
        if ownership(record) != LIVE:
            break
        time.sleep(0.05)
    if ownership(record) == LIVE:
        try:
            _signal(record, signal.SIGKILL)
        except StackRefusal:
            pass
        deadline = time.monotonic() + 1
        while ownership(record) == LIVE and time.monotonic() < deadline:
            time.sleep(0.05)
    held = ownership(record)
    if held != GONE:
        # [C1]: ONLY A POSITIVE `gone` CLEARS A RECORD. This waited on LIVE and
        # cleared on anything else, so visibility that became `unknown` after
        # the signal -- a denied `/proc` read -- read as a process taken back.
        # The process may be running; the record stays.
        print("could not unwind %s pid %d (%s; record retained)"
              % (name, record["pid"], held), file=stream)
        return
    _collect(record["pid"])
    clear_record(root, name)


def start(root, environ=None, *, stream=sys.stdout, ready_seconds=None,
          sleep=time.sleep, monotonic=time.monotonic, selector=None):
    """`selector`: the instance as the operator typed it, printed as given (07Z)."""
    # Resolved here rather than bound as a default, so the module constant
    # stays the one place the bound lives.
    ready_seconds = READY_SECONDS if ready_seconds is None else ready_seconds
    environ = dict(os.environ if environ is None else environ)
    settings = configured(environ)
    from tools import bootstrap
    try:
        bootstrap.credential_preflight(json.loads(Path(settings[CONFIG_ENV]).read_bytes()))
    except (bootstrap.BootstrapRefusal, OSError, ValueError) as refusal:
        raise StackRefusal(str(refusal)) from None
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with admission(root, sleep=sleep, monotonic=monotonic):
        return _start_admitted(root, settings, environ, stream=stream,
                               ready_seconds=ready_seconds, sleep=sleep,
                               monotonic=monotonic, selector=selector)


def _start_admitted(root, settings, environ, *, stream, ready_seconds, sleep,
                    monotonic, selector=None):
    if (Path(settings[CONFIG_ENV]).parent / "runtime-upgrade.json").exists():
        raise StackRefusal("retry the pending runtime upgrade before starting this instance")
    if (Path(settings[CONFIG_ENV]).parent / "pool-policy-transition.json").exists():
        raise StackRefusal("retry the pending pool transition-policy before starting")
    if (Path(settings[CONFIG_ENV]).parent / "worker-image-upgrade.json").exists():
        raise StackRefusal("retry the pending pool upgrade-image before starting this instance")
    running = {name: read_record(root, name) for name in PROCESSES}
    held = {name: ownership(running[name]) for name in PROCESSES}

    unknown = [name for name in PROCESSES if held[name] == UNKNOWN]
    if unknown:
        # [R2]: NOT REPLACED, NOT SIGNALLED, AND THE EVIDENCE IS KEPT. A record
        # we cannot read may name a manager that is running right now; starting
        # a second one over it is how the first becomes unstoppable.
        raise StackRefusal(
            "ownership of " + ", ".join(unknown) + " cannot be established, so "
            "nothing was started: a process this stack owns may still be "
            "running. The record" + ("s are" if len(unknown) > 1 else " is")
            + " retained at " + ", ".join(str(_record(root, one)) for one in unknown)
            + ". Recover by reading " + ", ".join(str(log_path(root, one)) for one in unknown)
            + " and, once you have established that nothing is running, "
            "removing the retained record. Nothing here will remove it for "
            "you, and nothing here will signal a process it cannot identify.")

    # [D2]: LIVENESS IS NOT READINESS, FOR A MANAGER THIS START DID NOT SPAWN
    # EITHER. Both the fast return below and the publisher-replacement path
    # accepted a live manager on the reading that "the start that admitted it
    # proved it" -- which is false after an interrupted start, and false after
    # an unwind that deliberately RETAINED a live process it could not stop. A
    # live manager is reused only when its acknowledgement holds for that
    # identity NOW; otherwise it waits in the same bounded gate a fresh one
    # does, and is never killed and never duplicated.
    expecting = []
    if held[MANAGER] == LIVE and not acknowledged(running[MANAGER]):
        expecting.append(running[MANAGER])

    if all(held[name] == LIVE for name in PROCESSES):
        # REPEATABLE WITHOUT DUPLICATES. A second start is not an error and is
        # not a second manager; it reports the one that is already there --
        # once that one has been shown to have initialized. No new snapshot is
        # required, because this start published nothing.
        if expecting:
            _await_ready(root, None, expecting, started=[],
                         require_snapshot=False, ready_seconds=ready_seconds,
                         sleep=sleep, monotonic=monotonic)
            print("the manager that was already running has now acknowledged "
                  "that its deployment composed", file=stream)
        for name in PROCESSES:
            print("already running: %s pid %d" % (name, running[name]["pid"]),
                  file=stream)
        _started(root, selector, stream)
        return 0
    for name in PROCESSES:
        # Only a POSITIVELY gone process has its record cleared.
        if held[name] == GONE:
            clear_record(root, name)

    mark = _snapshot_mark(root)
    started = []
    try:
        if held[MANAGER] != LIVE:
            named = incarnation()
            # ONE OWNED TRANSACTION, and registered for rollback immediately.
            record = _spawn(root, MANAGER, manager_argv(settings, named),
                            environ, extra={"incarnation": named})
            started.append(record)
            expecting.append(record)
        if held[PUBLISHER] != LIVE:
            started.append(_spawn(root, PUBLISHER, publisher_argv(root), environ))
        _await_ready(root, mark, expecting, started=started,
                     require_snapshot=True, ready_seconds=ready_seconds,
                     sleep=sleep, monotonic=monotonic)
    except BaseException:
        # [C2]: EVERY FAILED ADMISSION UNWINDS, not only a refusal. This caught
        # `StackRefusal` alone, and `_spawn` also raises `OSError` from opening
        # the log, from `Popen` and from writing the record -- so a publisher
        # that failed after the manager was admitted escaped with the manager
        # still running and recorded. The ORIGINAL error is re-raised
        # unchanged: a cleanup problem must not replace the failure that caused
        # it, which is the rule `job_manager` already keeps for its own
        # releases.
        _unwind(root, started, stream)
        raise
    for record in started:
        print("started: %s pid %d" % (record["name"], record["pid"]), file=stream)
    # NOTHING IS WRITTEN HERE. [D1]: a `serving_acknowledged` flag used to be
    # published at this point, OUTSIDE the block that unwinds -- and it was a
    # CACHE of what the manager's own log already says, which is both a write
    # that can fail and a second place the truth can live. `acknowledged` reads
    # that log directly, so there is no post-spawn record write at all.
    print("ready: every manager this start ran acknowledged that its deployment "
          "composed, and the publisher wrote a valid, freshly observed snapshot",
          file=stream)
    _started(root, selector, stream)
    return 0


def _job_presence(document):
    """07Z: (Jobs not archived, Jobs archived) of a status document's Job rows (`job_rows`, one per Job, never Runs),
    or None when it carries none. 09K: `start` and `status` count with it. (Review r2: a Job row says archived=False;
    whether a Job is archived is the document's `works`/`work_archives`.)"""
    from baton_v12.job_manager import job_archive
    rows = document.get("job_rows")
    if type(rows) is not list:
        return None
    gone = job_archive._archived_works(document)
    archived = sum(1 for row in rows if type(row) is dict and (row.get("archived") or row.get("work_id") in gone))
    return len(rows) - archived, archived


def _started(root, selector, stream):
    """07Z: THE ONE closing summary of every successful start, a repeated one too: what is TRUE -- this start
    submitted nothing, and how many Jobs (`job_rows`, never Runs; archived ones apart) the published snapshot
    holds; the instance as the operator named it, never its resolved directory."""
    print(("instance: " + str(selector)) if selector else ("state root: " + str(root)), file=stream)
    published = snapshot(root, time.time())
    presence = _job_presence(published.get("document") or {})
    if presence is None:
        held = "Jobs present: " + (published["state"] if published["state"] in ("absent", "unreadable") else "unknown "
                                   "(this snapshot carries no Job rows)")
    else:
        count, archived = presence
        held = "%d Job%s present" % (count, "" if count == 1 else "s") + (" (%d archived)" % archived if archived else "")
    print("this start submitted no Job; " + held, file=stream)


# -- stop --------------------------------------------------------------------


def _signal(record, number):
    """Signal ONLY a process whose pid and start time both still match.

    This is where pid reuse would otherwise become someone else's problem --
    literally: a recorded pid that now belongs to an unrelated process must
    never be signalled.
    """
    if ownership(record) != LIVE:
        return False
    try:
        os.kill(record["pid"], number)
    except ProcessLookupError:
        return False
    except PermissionError:
        # It exists and is not ours to signal. Reported, never forced.
        raise StackRefusal("pid %d is not ours to signal" % record["pid"])
    return True


def runtime_boundary(root, *, now=None, held=None):
    """What stopping the SUPERVISORS does not tell you about execution.

    REVIEW 2026-09-16T05-15-54Z [R4]. `stop` inspected its own two records and
    then said the stack was stopped. The manager is a SUPERVISOR: the attempts
    it opened live in runtimes it does not own, and a manager that had to be
    KILLed cannot have reconciled anything on its way out. So supervisor exit
    is not evidence that execution finished, and it is not evidence that a
    restart is safe.

    The honest answer is read from the last published snapshot -- and when that
    snapshot is absent, unreadable or STALE, the answer is `unknown`, because a
    stale document describes a world the manager has since moved on from.
    """
    now = time.time() if now is None else now
    answer = snapshot(root, now) if held is None else held
    if answer["state"] == "absent":
        return {"state": UNKNOWN,
                "detail": "no snapshot was ever published under " + str(root)}
    if answer["state"] == "unreadable":
        return {"state": UNKNOWN, "detail": "the last snapshot at "
                + answer["path"] + " could not be read as a status document ("
                + str(answer.get("detail")) + ")"}
    if answer["state"] == "stale":
        return {"state": UNKNOWN,
                "observed_age_seconds": answer["observed_age_seconds"],
                "published_age_seconds": answer["published_age_seconds"],
                "detail": "the last snapshot was observed %.1fs ago and written "
                          "%.1fs ago" % (answer["observed_age_seconds"],
                                         answer["published_age_seconds"])}
    if not answer["canonical"]:
        # A partial observation cannot say what is NOT executing, which is the
        # only thing this line would be used for.
        return {"state": UNKNOWN,
                "observed_age_seconds": answer["observed_age_seconds"],
                "detail": "the last snapshot is not canonical, so it does not "
                          "describe every Job"}
    open_episodes, recorded_runtimes = 0, 0
    # Safe to walk: `_malformed` already refused every shape this traverses.
    for job in (answer["document"].get("jobs") or []):
        observed = job_observation.job_view(answer["document"], job)
        open_episodes += observed["open_admitted"]
        recorded_runtimes += observed["recorded_runtimes"]
    return {"state": "observed",
            "observed_age_seconds": answer["observed_age_seconds"],
            "published_age_seconds": answer["published_age_seconds"],
            "open_episodes": open_episodes,
            "recorded_runtimes": recorded_runtimes}


def _print_runtime_boundary(answer, stream):
    if answer["state"] == UNKNOWN:
        print("runtime   unknown: " + answer["detail"]
              + ", so what is still executing was NOT resolved here", file=stream)
        return
    print("runtime   %d admitted attempt(s) in nonterminal phases; %d recorded runtime(s), observed "
          "%.1fs ago" % (answer["open_episodes"], answer["recorded_runtimes"],
                         answer["observed_age_seconds"]), file=stream)
    if answer["open_episodes"]:
        print("          stopping a supervisor does not stop a runtime, and "
              "this is the last RECORDED answer rather than a fresh one",
              file=stream)


def stop(root, *, stream=sys.stdout, grace=STOP_GRACE_SECONDS, sleep=time.sleep,
         monotonic=time.monotonic, now=None):
    root = Path(root)
    with admission(root, sleep=sleep, monotonic=monotonic):
        return _stop_admitted(root, stream=stream, grace=grace, sleep=sleep,
                              monotonic=monotonic, now=now)


def _stop_admitted(root, *, stream, grace, sleep, monotonic, now):
    stopped, absent, unresolved = [], [], []
    for name in PROCESSES:
        record = read_record(root, name)
        held = ownership(record)
        if held == ABSENT:
            absent.append(name)
            continue
        if held == UNKNOWN:
            # [R2]/[R4]: the record stays, and this stop is NOT a success.
            print("unresolved ownership: %s (record retained at %s)"
                  % (name, _record(root, name)), file=stream)
            unresolved.append(name)
            continue
        if held == GONE:
            # Either it exited, or its pid now belongs to somebody else. The
            # record goes; nothing is signalled.
            clear_record(root, name)
            absent.append(name)
            continue
        try:
            _signal(record, signal.SIGTERM)
        except StackRefusal as refusal:
            print("unresolved: %s (%s; record retained)" % (name, refusal),
                  file=stream)
            unresolved.append(name)
            continue
        stopped.append((name, record))

    deadline = monotonic() + grace
    for name, record in stopped:
        while ownership(record) == LIVE and monotonic() < deadline:
            sleep(0.05)
        if ownership(record) == LIVE:
            try:
                _signal(record, signal.SIGKILL)
            except StackRefusal:
                pass
            while ownership(record) == LIVE and monotonic() < deadline + 1:
                sleep(0.05)
        held = ownership(record)
        if held == LIVE:
            # Truthful rather than optimistic: the record stays so a later stop
            # can find it again, AND this stop reports failure.
            print("did not stop: %s pid %d (record retained)"
                  % (name, record["pid"]), file=stream)
            unresolved.append(name)
            continue
        if held != GONE:
            # [C1]: `unknown` AFTER SIGNALLING IS NOT COMPLETION. This waited on
            # LIVE and then cleared the record for every other answer, so a
            # process whose visibility was lost was announced `stopped` while it
            # was still running, and the stop returned 0.
            print("unresolved: %s pid %d is %s after signalling (record "
                  "retained)" % (name, record["pid"], held), file=stream)
            unresolved.append(name)
            continue
        _collect(record["pid"])
        clear_record(root, name)
        print("stopped: %s pid %d" % (name, record["pid"]), file=stream)
    for name in absent:
        # REPEATED STOP IS NOT AN ERROR.
        print("not running: " + name, file=stream)
    _print_runtime_boundary(runtime_boundary(root, now=now), stream)
    print("stores and evidence retained under the configured paths", file=stream)
    if unresolved:
        print("unresolved: " + ", ".join(sorted(set(unresolved)))
              + "; this stack is NOT stopped", file=stream)
        return 1
    return 0


# -- status ------------------------------------------------------------------


def _instant(value):
    """A status document's own observation time, as a POSIX timestamp.

    None when it is not one. `observed_at` is the MANAGER'S wall clock -- when
    the store was read -- which is a different fact from when the file was
    written, and `JOB-VIEWER.md` draws that distinction because a document can
    be copied, restored or republished without being re-observed.
    """
    if type(value) is not str:
        return None
    try:
        held = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    if held.tzinfo is None:
        held = held.replace(tzinfo=datetime.timezone.utc)
    return held.timestamp()


def _malformed(document):
    """Why this is not a status document, or None.

    REVIEW 2026-09-16T06-00-07Z [C4]: `runtime_boundary` guarded the parse and
    then walked jobs, stages and episodes OUTSIDE that guard, so
    `{"jobs": [null]}` raised `AttributeError` out of a `stop` that had already
    signalled its processes. The viewer's own reader learned this in
    claim168169 for the same input. Everything this module traverses is checked
    HERE, before anything traverses it.
    """
    if type(document) is not dict:
        return "a status snapshot is one document, not " + type(document).__name__
    if document.get("schema") not in (STATUS_SCHEMA, MANUAL_STATUS_SCHEMA):
        return ("this launcher reads " + STATUS_SCHEMA + " and " + MANUAL_STATUS_SCHEMA + "; this is "
                + repr(document.get("schema")))
    if _instant(document.get("observed_at")) is None:
        return ("this document does not carry a readable observed_at: "
                + repr(document.get("observed_at")))
    jobs = document.get("jobs")
    if jobs is None:
        return None
    if type(jobs) is not list:
        return "this document's jobs are a list; this is " + type(jobs).__name__
    for job in jobs:
        if type(job) is not dict:
            return ("every Job in this document is a document; one is "
                    + type(job).__name__)
        problem = job_observation.lifecycle_problem(job)
        if problem:
            return problem
        stages = job.get("stages")
        if stages is None:
            continue
        if type(stages) is not list:
            return "a Job's stages are a list; one is " + type(stages).__name__
        for stage in stages:
            if type(stage) is not dict:
                return ("every stage is a document; one is "
                        + type(stage).__name__)
            episodes = stage.get("episodes")
            if episodes is None:
                continue
            if type(episodes) is not list:
                return ("a stage's episodes are a list; one is "
                        + type(episodes).__name__)
            for episode in episodes:
                if type(episode) is not dict:
                    return ("every episode is a document; one is "
                            + type(episode).__name__)
    return None


def snapshot(root, now):
    """The published document, validated before anything reads it.

    TWO AGES, NOT ONE. `observed` is how old the MANAGER'S reading of the store
    is; `published` is how old the file is. A document copied into place is
    freshly published and stalely observed, and reporting only the second would
    call it current. Either one being old makes the snapshot stale.
    """
    place = snapshot_path(root)
    try:
        with place.open("rb") as handle:
            raw = handle.read()
            published = now - os.fstat(handle.fileno()).st_mtime
    except FileNotFoundError:
        return {"state": "absent"}
    except OSError as failure:
        return {"state": "unreadable", "path": str(place),
                "detail": "%s: %s" % (type(failure).__name__, failure)}
    try:
        document = json.loads(raw)
    except ValueError:
        return {"state": "unreadable", "path": str(place),
                "published_age_seconds": round(published, 3),
                "detail": "this file is not one JSON document"}
    if isinstance(document, dict) and isinstance(document.get("archive_document"), dict):
        # 046: archived Jobs are published beside this document; read them back.
        from baton_v12.job_manager import job_archive
        try:
            document = job_archive.merge(document, job_archive.read_archive(place, document["archive_document"]))
        except ValueError as failure:
            return {"state": "unreadable", "path": str(place),
                    "published_age_seconds": round(published, 3),
                    "detail": str(failure)}
    problem = _malformed(document)
    if problem is not None:
        return {"state": "unreadable", "path": str(place),
                "published_age_seconds": round(published, 3),
                "detail": problem}
    observed = job_observation.observation_age(document["observed_at"], now)
    return {"state": "stale" if job_observation.stale_ages(observed, published) else "fresh",
            "path": str(place), "document": document,
            "canonical": bool(document.get("canonical")),
            "observed_age_seconds": round(observed, 3),
            "published_age_seconds": round(published, 3)}


def _reported(answer):
    """The snapshot answer without the document it carries."""
    return {name: value for name, value in answer.items() if name != "document"}


def observe(root, *, now=None, environ=None):
    """The whole machine-readable answer `status` prints."""
    return _status_observation(root, now=now, environ=environ)[0]


def _status_observation(root, *, now=None, environ=None):
    """Keep text and runtime reporting on one snapshot without changing JSON."""
    root = Path(root)
    now = time.time() if now is None else now
    processes = {}
    for name in PROCESSES:
        record = read_record(root, name)
        held = ownership(record)
        if held == ABSENT:
            processes[name] = {"state": "absent"}
        elif held == UNKNOWN:
            processes[name] = {
                "state": "unknown", "record": str(_record(root, name)),
                "detail": "ownership cannot be established; the record is "
                          "retained and nothing will be started over it"}
        elif held == LIVE:
            processes[name] = {"state": "running", "pid": record["pid"],
                               "log": record.get("log")}
            if name == MANAGER:
                # [C3]: a running manager is not necessarily an INITIALIZED
                # one, so the two facts are reported separately.
                processes[name]["serving"] = (
                    "acknowledged" if acknowledged(record)
                    else "unacknowledged: this manager has not said its "
                         "deployment composed")
        else:
            # The distinction that matters: the record claims a process that is
            # positively not there, which is not the same as no record at all.
            processes[name] = {"state": "stale", "pid": record.get("pid"),
                               "log": record.get("log")}
    published = snapshot(root, now)
    try:
        configured(environ)
        configuration = {"state": "configured"}
    except StackRefusal as refusal:
        configuration = {"state": "unconfigured", "detail": str(refusal)}
    return {"schema": SCHEMA, "root": str(root), "processes": processes,
            "snapshot": _reported(published), "configuration": configuration,
            "jobs": _jobs(published),
            "runtime": runtime_boundary(root, now=now, held=published)}, published


def _jobs(answer):
    """What the published document says about Jobs, or why it says nothing.

    `absent` is "nobody has published yet"; `unreadable` is "we looked and
    could not tell". Neither is reported as an empty pipeline. A STALE document
    still counts its Jobs -- how old the reading is belongs to the snapshot
    line, which says it.
    """
    if answer["state"] in ("absent", "unreadable"):
        return {"state": answer["state"], "detail": answer.get("detail")}
    # 09K (PushCoin): Jobs, never Runs -- 110 parked Jobs with no Run are 110 observed -- shown under the
    # document's own visibility filter; a document with no Job rows counts its Runs, as before.
    document = answer["document"]
    presence = _job_presence(document)
    if presence is None:
        count = len(document.get("jobs") or [])
    else:
        count = {"archived": presence[1], "all": sum(presence)}.get(document.get("archive_filter"), presence[0])
    return {"state": "observed", "count": count,
            "canonical": answer["canonical"]}


# Keep the standard-library-only launcher aligned with the published vocabulary.
_STATUS_STAGE_STATES = job_observation._STATUS_STAGE_STATES
_STATUS_FAULT_CODES = job_observation._STATUS_FAULT_CODES
_STATUS_ADAPTER_CODES = job_observation._STATUS_ADAPTER_CODES
_status_text = job_observation._status_text
_job_outcome = job_observation.job_outcome


def _print_job_outcomes(published, stream):
    if published["state"] in ("absent", "unreadable"):
        print("Jobs: unknown (snapshot " + published["state"] + ")", file=stream)
        return
    qualification = published["state"] + (", canonical" if published["canonical"] else ", noncanonical; outcomes unconfirmed")
    print("Jobs (" + qualification + "):", file=stream)
    from baton_v12.fault_detail import sentence as fault_sentence
    from baton_v12.job_manager import project_views
    print("Job visibility: " + published["document"].get("archive_filter", "visible"), file=stream)
    # 03L: one entry per Job, its current Run; earlier Runs are named under it.
    from baton_v12.job_manager import job_archive
    jobs, earlier = job_archive.current_runs(published["document"])
    if published["document"].get("project_filter"):
        print(project_views.filter_label(published["document"], published["document"]["project_filter"]), file=stream)
    # 05S review r1: what no listed stage carries -- temp space an ended attempt
    # left behind, and never-started attempts whose ending was refused.
    unattached = job_observation.temp_space_unattached_lines(published["document"]) + job_observation.temp_space_unstarted_lines(published["document"])
    for line in unattached:
        print("  " + line, file=stream)
    # 07D: an open Job whose host Runs all ended has no Run row; it is listed by its own (PARKED) row. 09K (PushCoin):
    # and so is every other Job with no Run row -- a parked Job that never had a Run (`job load` makes them), a
    # nomination not yet admitted -- exactly the rows the monitor and the TUI list (`work_views.backlog`).
    from baton_v12.job_manager import work_views
    parked = work_views.backlog(published["document"])
    for work in parked:
        seen = work_views.view(published["document"], work)
        print("Job " + (seen["work_display"] + " " if seen.get("work_display") else "") + seen["job_name"] + " | "
              + seen["project_name"] + " | " + seen["team_name"] + ": " + seen["headline"], file=stream)
        if work_views.mail_of(work):
            print("  Mail: " + work_views.mail_words(work_views.mail_of(work)), file=stream)
    if not jobs and not parked and published["document"].get("mail_filter"):
        # 09W: mail not read is never "no new mail".
        unknown = work_views.mail_unknown(published["document"])
        if unknown is not None:
            print("  Mail unknown: " + unknown + " (status without --for-us lists every Run)", file=stream)
        else:
            print("  No Jobs with new mail for us (status without --for-us lists every Job)", file=stream)
    elif not jobs and not parked:
        print("  No Jobs observed" + ("; not idle: the temp space listed above is not settled" if unattached
                                      else "; idle" if published["state"] == "fresh" and published["canonical"] else "; current workload unknown"), file=stream)
    works = work_views.works_by_id(published["document"])
    for job in jobs:
        observed = job_observation.job_view(published["document"], job, fault_sentence=fault_sentence, labels=project_views.labels(published["document"], job))
        # 081 (Drift 30, 35): the viewer's row facts -- the Job's display ID on every row, and a closed Job's
        # outcome (or PARKED) before its Run's word, with the Job's own state on the next line.
        from tools import job_viewer
        row = job_viewer.run_row(published["document"], job, observed)
        print("Job " + (row["display"] + " " if row["display"] else "") + observed["job_name"] + " | " + observed["project_name"]
              + " | " + observed["team_name"] + ": " + row["words"], file=stream)
        for line in row["detail"]:
            print("  " + line, file=stream)
        if earlier.get(job.get("job_id")):
            print("  " + job_archive.earlier_line(earlier[job["job_id"]]), file=stream)
        print("  Job age " + job_observation.job_age(job, published["document"].get("observed_at")), file=stream)
        if work_views.mail_of(works.get(job_archive.run_work(job))):
            print("  Mail: " + work_views.mail_words(work_views.mail_of(works[job_archive.run_work(job)])), file=stream)
        print("  " + observed["summary"], file=stream)
        if observed.get("workers"):
            print("  " + observed["workers"], file=stream)
        for one in observed["phases"]:
            # Workflow phase naming (verify-001): the phase is read under its
            # template's own name; the stage id stays beside it as the exact
            # identity an operator hands to commands.
            print("  " + str(one.get("phase_label") or one["stage_id"]) + " — "
                  + _status_text(one["stage_id"]) + ": " + one["position"], file=stream)
            print("    " + one["duration"] + "; " + one["timeout"], file=stream)
            if one["duration_note"]:
                print("    " + one["duration_note"], file=stream)
            for line in job_observation.attempt_lines(one) + one["facts"]:
                print("    " + line, file=stream)
            print("    operation " + one["operation"], file=stream)
            if one["model_attribution"]:
                print("    " + one["model_attribution"], file=stream)
            if one.get("worker_identity"):
                print("    " + one["worker_identity"], file=stream)
            print("    activity " + one["activity"] + ("; " + one["activity_when"] if one["activity_when"] else ""), file=stream)
            if one["reason"]:
                print("    " + one["reason"], file=stream)
        cancellation = job.get("cancellation")
        if type(cancellation) is dict:
            print("  Cancellation: " + _status_text(cancellation.get("trigger")) + "; shutdown " + _status_text(cancellation.get("shutdown")), file=stream)


def _print_mail(member, stream):
    """092 M4: THE one `mail` line by the counts, from the status document's instance `mail` member as the shared
    read composed it (`work_views.mail_member`); nothing without one, and no count where it says `unavailable`."""
    if not member:
        return
    from baton_v12 import mail
    words = ["team " + member["team"]] if member.get("team") else []
    if "for_us" in member:
        words += ["%d for us in %d Job%s" % (member["for_us"], member["jobs"], "" if member["jobs"] == 1 else "s"),
                  "%d waiting for other teams" % member["waiting"]]
        if member["held_unhandled"]:
            words.append("%d Run%s held by mail it never handled" % (member["held_unhandled"], "" if member["held_unhandled"] == 1 else "s"))
    words += ["%d %s" % (member[key], name) for key, name in (("waiting_intake", "waiting intake"), ("bad", "bad"),
                                                              ("unconfirmed", mail.SENDER_STATE[mail.OUTGOING])) if member.get(key)]
    if member.get("unavailable"):
        words.append(member["unavailable"])
    print("mail       " + "; ".join(words), file=stream)


def status(root, *, stream=sys.stdout, environ=None, now=None, reader=None, as_json=False, project=None, archive="visible", retired=None,
           for_us=False):
    answer, snapshot_read = _status_observation(root, now=now, environ=environ)
    if reader is not None:
        # 08B: a live read prints what the publisher would publish: each Job objective as its summary.
        from baton_v12.job_manager import job_archive
        document = job_archive.published(reader())
        snapshot_read = {"state": "fresh", "canonical": bool(document.get("canonical")), "document": document,
                         "observed_age_seconds": 0.0, "published_age_seconds": 0.0}
        answer["jobs"] = _jobs(snapshot_read)
        answer["runtime"] = runtime_boundary(root, now=now, held=snapshot_read)
    if project is not None:
        from baton_v12.job_manager import project_views
        try:
            snapshot_read["document"] = project_views.select(snapshot_read.get("document") or {}, project)
        except ValueError as exc:
            raise StackRefusal(str(exc)) from exc
        answer["jobs"] = _jobs(snapshot_read)
    from baton_v12.job_manager import job_archive
    if snapshot_read.get("document") is not None:
        snapshot_read["document"] = job_archive.select(snapshot_read["document"], archive)
        if for_us:
            # 092 M4 (owner 2026-12-23): only the Jobs with new mail for us.
            from baton_v12.job_manager import work_views
            snapshot_read["document"] = work_views.select_for_us(snapshot_read["document"])
        answer["jobs"] = _jobs(snapshot_read)
    if as_json:
        if snapshot_read["state"] in ("absent", "unreadable"):
            raise StackRefusal("no status document is available for export")
        print(json.dumps(snapshot_read["document"], sort_keys=True), file=stream)
        return 0
    if retired:
        print(retired, file=stream)             # 08D: a retired or awaiting instance says so first
    _print_job_outcomes(snapshot_read, stream)
    print("Services:", file=stream)
    for name in PROCESSES:
        one = answer["processes"][name]
        detail = "" if one.get("pid") is None else " pid %s" % one["pid"]
        print("%-10s %s%s" % (name, one["state"], detail), file=stream)
        if one["state"] == "unknown":
            print("           " + one["detail"] + " (" + one["record"] + ")",
                  file=stream)
    published = answer["snapshot"]
    if published["state"] == "absent":
        print("snapshot   absent (the publisher has not written one yet)", file=stream)
    elif published["state"] == "unreadable":
        print("snapshot   unreadable: " + str(published.get("detail")), file=stream)
    else:
        # BOTH AGES, because they answer different questions: how old the
        # manager's reading is, and how long since anything was written.
        print("snapshot   %s (observed %.1fs ago, written %.1fs ago)"
              % (published["state"], published["observed_age_seconds"],
                 published["published_age_seconds"]), file=stream)
    jobs = answer["jobs"]
    if jobs["state"] == "observed":
        print("jobs       %d observed (canonical=%s)" % (jobs["count"], jobs["canonical"]),
              file=stream)
    else:
        print("jobs       " + jobs["state"], file=stream)
    _print_mail((snapshot_read.get("document") or {}).get("mail"), stream)
    manager = answer["processes"][MANAGER]
    if manager.get("serving"):
        print("serving    " + manager["serving"], file=stream)
    _print_runtime_boundary(answer["runtime"], stream)
    if answer["configuration"]["state"] != "configured":
        print("configuration unconfigured: " + answer["configuration"]["detail"],
              file=stream)
    return 0


# -- the publisher ------------------------------------------------------------


# 047c: an UNCHANGED store is re-rendered, not re-read, but never for longer
# than this. The full read also refreshes what only files can move (a log
# finalized after quiescence, retained custody, provider-home evidence).
FULL_READ_SECONDS = 300.0
# The execution-runtime axis values no live process can advance: anything else
# is a runtime whose exchange files move without a store write.
QUIET_RUNTIMES = ("not-started", "quiescent", "destroyed")


def _utc_now():
    import datetime
    return (datetime.datetime.now(datetime.timezone.utc)
            .isoformat(timespec="milliseconds").replace("+00:00", "Z"))


class PublisherGate:
    """047c: the publisher's idle cycle, near-free on an unchanged store.

    THE MARK. One LONG-LIVED read-only SQLite connection per store (Job,
    control, Authority and, when configured, integration), each answering
    `PRAGMA data_version`, which moves whenever ANOTHER connection commits
    to that database -- and only then, so an idle store keeps it still. It
    compares only within one connection, so the connections are held for the
    gate's life; a store file REPLACED under the same path (a different
    device or inode) is reopened, and every (re)open bumps a generation in
    the mark so a fresh connection's counter can never equal a stale one.
    An unreadable store answers no mark: the full read runs.

    WHEN THE FULL READ IS SKIPPED. Every mark equals the one read just before
    the last full read, no attempt's runtime is live (`QUIET_RUNTIMES`), no
    Job is under manual control (its budgets are clock-evaluated inside the
    projection), and that full read is younger than `FULL_READ_SECONDS`.

    WHAT THE SKIP STILL REFRESHES (`render`): every value the read derives
    from the clock -- the document's observation instants, each live Job's
    control evaluation (deadlines, elapsed time, timing) re-read from the
    Job store's durable rows at the new instant, an unsettled cancellation's
    elapsed shutdown time, and every attempt token's `expired` (judged, or
    the clock at or past `expires_at`). The archive is not touched.
    """

    def __init__(self, *, clock=_utc_now, monotonic=time.monotonic,
                 full_read_seconds=FULL_READ_SECONDS):
        self._clock, self._monotonic = clock, monotonic
        self._full_read_seconds = full_read_seconds
        self._held = {}
        self._generation = 0
        self._jobs = None
        self._cached = None
        self.full_reads = 0
        self.renders = 0

    def close(self):
        for _identity, connection in self._held.values():
            connection.close()
        self._held = {}
        if self._jobs is not None:
            self._jobs[1].close()
            self._jobs = None

    def _connection(self, path):
        import sqlite3
        from urllib.parse import quote
        held = os.stat(path)
        identity = (held.st_dev, held.st_ino)
        found = self._held.get(path)
        if found is not None and found[0] == identity:
            return found[1]
        if found is not None:
            found[1].close()
        connection = sqlite3.connect("file:" + quote(str(path)) + "?mode=ro", uri=True,
                                     isolation_level=None, check_same_thread=False)
        self._held[path] = (identity, connection)
        self._generation += 1
        return connection

    def marks(self, paths, mail=None):
        """Every store's `(name, path, data_version)` plus the open generation, or None; 092 M4: with `mail`, the
        mailbox's mark (`mail_mark`) as one more `("mail", None, mark)`."""
        import sqlite3
        try:
            # `fetchall`, never `fetchone`: an unfinished statement would keep
            # a read transaction (and its snapshot) open on the held connection.
            found = tuple((name, path, self._connection(path).execute("PRAGMA data_version").fetchall()[0][0])
                          for name, path in paths)
        except (OSError, sqlite3.Error):
            self.close()
            return None
        return (self._generation, found + ((("mail", None, mail),) if mail is not None else ()))

    def _live(self, control):
        import sqlite3
        quiet = ", ".join("?" for _ in QUIET_RUNTIMES)
        try:
            return self._connection(control).execute(
                "SELECT 1 FROM attempts WHERE execution_runtime NOT IN (%s) LIMIT 1" % quiet,
                QUIET_RUNTIMES).fetchall() != []
        except (OSError, sqlite3.Error):
            return True

    def current(self, marks, settings):
        """The cached document is still the stores' as far as a re-render can
        tell: every mark equal, no Job under MANUAL control (its budgets are
        `manual.snapshot_in(now)`, which `render` does not recompute) and no
        live runtime (its exchange and activity files move without a store
        write). No age bound: `reusable` and `Publisher` each add their own."""
        held = self._cached
        if held is None or marks is None or marks != held["marks"]:
            return False
        if any(job.get("control_mode") == "MANUAL" for job in held["live"].get("jobs") or ()
               if isinstance(job, dict)):
            return False
        return not self._live(settings["BATON_V12_CONTROL_STORE"])

    def reusable(self, marks, settings):
        held = self._cached
        if held is None or self._monotonic() - held["at"] >= self._full_read_seconds:
            return False
        return self.current(marks, settings)

    def remember(self, marks, live):
        self.full_reads += 1
        self._cached = None if marks is None or not isinstance(live, dict) else {
            "marks": marks, "live": live, "at": self._monotonic(),
            "observed_at": live.get("observed_at")}

    def _job_store(self, settings):
        from baton_v12.job_manager import JobStore
        path = settings["BATON_V12_JOB_STORE"]
        held = os.stat(path)
        identity = (held.st_dev, held.st_ino)
        if self._jobs is None or self._jobs[0] != identity:
            if self._jobs is not None:
                self._jobs[1].close()
            self._jobs = (identity, JobStore.open_readonly(
                path, authority_uuid=settings["BATON_V12_AUTHORITY_UUID"],
                incarnation="v12-stack-publisher", clock=self._clock))
        return self._jobs[1]

    def render(self, settings):
        """The cached live document at THIS instant; the stores are not re-read."""
        from baton_v12.job_manager import job_control
        held = self._cached
        live, previous, now = held["live"], held["observed_at"], self._clock()
        _restamp(live, previous, now)
        held["observed_at"] = now
        store = self._job_store(settings)
        for job in live.get("jobs") or ():
            if isinstance(job, dict) and isinstance(job.get("job_id"), str):
                job["control"] = job_control.report(store, job["job_id"], now=now)
                _recount_cancellation(job.get("cancellation"), now)
        _rejudge_tokens(live, now)
        self.renders += 1
        return live


def _restamp(value, previous, now):
    """Every observation instant equal to the read's own becomes `now`."""
    if isinstance(value, dict):
        for key, one in value.items():
            if key in ("observed_at", "jobs_observed_at") and previous is not None and one == previous:
                value[key] = now
            else:
                _restamp(one, previous, now)
    elif isinstance(value, list):
        for one in value:
            _restamp(one, previous, now)


def _recount_cancellation(cancellation, now):
    """`cancellation.reported`'s clock half: an unsettled shutdown's elapsed time."""
    if not isinstance(cancellation, dict) or cancellation.get("shutdown") == "complete":
        return
    started, observed = _instant(cancellation.get("requested_at")), _instant(now)
    if started is None or observed is None:
        return
    elapsed = int(observed - started)
    if elapsed < 0:
        cancellation.update(shutdown="unknown-time", elapsed_seconds=None)
    else:
        cancellation.update(elapsed_seconds=elapsed, shutdown="unresolved" if elapsed >= cancellation.get("shutdown_bound_seconds", 0) else "within-bound")


def _rejudge_tokens(value, now):
    """`tokens.token_of`'s clock half: expired when judged or when `now >= expires_at`."""
    if isinstance(value, dict):
        expired, expires, judged = value.get("expired"), value.get("expires_at"), value.get("expiry_judged_at")
        if all(isinstance(one, dict) for one in (expired, expires, judged)) and expired.get("known") and expires.get("known"):
            ends, observed = _instant(expires.get("value")), _instant(now)
            if judged.get("value") is not None:
                expired["value"] = True
            elif ends is not None and observed is not None:
                expired["value"] = observed >= ends
        for one in value.values():
            _rejudge_tokens(one, now)
    elif isinstance(value, list):
        for one in value:
            _rejudge_tokens(one, now)


def publish_once(root, settings, *, runner=subprocess.run, environ=None, gate=None):
    """One status document, written atomically, by a read in THIS call.

    ATOMIC because `JOB-VIEWER.md` requires it: a viewer that reads a partially
    written document reports a torn snapshot as the pipeline's state. The
    temporary file is in the same directory so `os.replace` is a rename rather
    than a copy.

    048: the publisher's loop does not call this (`Publisher` runs the read
    as a background child); this is the one synchronous cycle a caller that
    wants the document now uses.
    """
    root = Path(root)
    command = _status_command(settings)
    if command is None:
        return False
    from baton_v12.job_manager import job_archive
    marks = None
    if gate is not None:
        # 047c: READ BEFORE THE READ, so a commit landing during it moves the
        # live mark past this one and the next cycle reads again.
        marks = _gate_marks(gate, settings)
        if gate.reusable(marks, settings):
            job_archive.write_live(snapshot_path(root), gate.render(settings))
            return True
    done = runner(command, cwd=str(DISTRIBUTION), env=child_environment(environ),
                  capture_output=True, text=True)
    return _land(root, done, gate, marks)


def _status_command(settings):
    """The observing status read's argv, or None (said) when the configuration is unreadable."""
    catalog_args = []
    config_path = settings.get(CONFIG_ENV)
    if config_path:
        try:
            authority_path = json.loads(Path(config_path).read_text()).get("authority_store")
            if authority_path is not None:
                catalog_args = ["--authority-store", authority_path]
            # 092 M4: the publisher's read is direct status's (`job_status.read`), its instance's mailbox included.
            catalog_args += ["--deployment", config_path]
        except (OSError, ValueError, KeyError) as exc:
            print("status catalog configuration unreadable: " + str(exc), file=sys.stderr)
            return None
    return _child("manager", [
        "--store", settings["BATON_V12_JOB_STORE"],
        "--incarnation", "v12-stack-publisher",
        "--authority-uuid", settings["BATON_V12_AUTHORITY_UUID"],
        "status",
        "--control", settings["BATON_V12_CONTROL_STORE"],
        "--observe", "tools.stage_execution:observing_factory"] + catalog_args)


def _land(root, done, gate, marks):
    """Publish one finished full read, derived at `marks` (read before it began)."""
    from baton_v12.job_manager import job_archive
    if done.returncode != 0:
        # [R3]: the publisher is where a configuration that does not compose
        # becomes visible, so its reason is written where `start` can read it.
        print("status refused (returncode %d):\n%s%s"
              % (done.returncode, done.stderr, done.stdout), file=sys.stderr)
        return False
    # 046: published COMPACT, and archived Jobs with their Runs and Job rows
    # go to the archive document beside it (`job_archive.publish`), so the
    # live document stays within the TUI's view bound however much history
    # accumulates. A reader that needs them reads that file explicitly.
    # 048 review: a read that did not answer one JSON object is a FAILED read:
    # the last good document stays, and the read is retried.
    try:
        document = json.loads(done.stdout)
    except ValueError as exc:
        document = exc
    if not isinstance(document, dict):
        print("status read answered no document (%s); the last one stays"
              % (document if isinstance(document, ValueError) else type(document).__name__),
              file=sys.stderr)
        return False
    if gate is not None and marks is not None:
        document["data_version"] = _published_mark(marks)
    live, _archived = job_archive.publish(snapshot_path(root), document)
    if gate is not None:
        gate.remember(marks, live)
    return True


def _die_with_parent():                                      # pragma: no cover - runs in the child
    """Best effort (Linux): a publisher killed outright takes its read with it."""
    try:
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG
    except (OSError, AttributeError):
        pass


class StatusRead:
    """048: one full status read running as a background child.

    Its output goes to unlinked temporary files, not pipes, so a document of
    any size never blocks the child while the publisher is between polls.
    """

    STOP_SECONDS = 2.0

    def __init__(self, command, *, cwd, env):
        import tempfile
        self._out, self._err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
        try:
            self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                            stdout=self._out, stderr=self._err,
                                            preexec_fn=_die_with_parent if sys.platform.startswith("linux") else None)
        except BaseException:
            self._close()
            raise
        self.args = command

    def done(self):
        return self.process.poll() is not None

    def result(self):
        """The finished read, as `subprocess.run(..., capture_output=True, text=True)` answers it."""
        returncode = self.process.wait()
        try:
            self._out.seek(0)
            self._err.seek(0)
            stdout = self._out.read().decode("utf-8", "replace")
            stderr = self._err.read().decode("utf-8", "replace")
        finally:
            self._close()
        return subprocess.CompletedProcess(self.args, returncode, stdout=stdout, stderr=stderr)

    def stop(self):
        """Terminate and REAP the child (killed if it outlives the grace): no orphan, no zombie."""
        try:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(self.STOP_SECONDS)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
        finally:
            self._close()

    def _close(self):
        self._out.close()
        self._err.close()


class _WarmRead:
    """04B: one request to the warm reader, answered when its line arrives."""

    def __init__(self, reader, place):
        self._reader, self._place = reader, place
        self.args = reader.args
        self._answer = None

    def done(self):
        if self._answer is None:
            self._answer = self._reader.answer()
        return self._answer is not None

    def result(self):
        answer = self._answer or "failed the reader gave no answer"
        if answer != "done":
            return subprocess.CompletedProcess(self.args, 1, stdout="", stderr=answer + "\n")
        try:
            text = Path(self._place).read_text(encoding="utf-8")
        except OSError as exc:
            return subprocess.CompletedProcess(self.args, 1, stdout="", stderr="the read's document is unreadable: %s\n" % exc)
        return subprocess.CompletedProcess(self.args, 0, stdout=text, stderr="")

    def stop(self):
        """A read stopped unanswered (hung, or the publisher is leaving) takes
        the reader down with it; the next request starts a new one."""
        if self._answer is None:
            self._reader.stop()


class WarmReader:
    """04B: the publisher's LONG-LIVED status reader, reused across cycles.

    A cold `status` child re-derives every ended attempt on every read (5-8 s
    on a copy of the live stores, 10-20 s observed live), so with a Run live
    -- when every cycle needs a read -- the document landed already old and
    aged past the stale rule before the next. One `job_manager status
    --serve-reads` process answers every read instead, keeping the
    version-proven memos `reading.WarmReads` describes, so an unchanged ended
    attempt is derived once and only live attempts are re-derived (~2 s).

    Each request names a file in this reader's own temporary room; the
    answer is one line on the reader's stdout (`done` or `failed ...`). A
    reader that EXITS (crash) answers its request as failed and the next
    request starts a new one; a reader that HANGS is stopped by the
    publisher's read bound (`Publisher`) and likewise replaced. `close`
    ends it (end of input, then terminate, then kill) and reaps it: no orphan.
    """

    STOP_SECONDS = 2.0

    def __init__(self, *, popen=subprocess.Popen):
        import tempfile
        self._popen = popen
        self._room = tempfile.mkdtemp(prefix="v12-status-reader-")
        self.process = None
        self.args = None
        self.started = 0

    def __call__(self, command, *, cwd, env):
        command = list(command) + ["--serve-reads"]
        if self.process is not None and (self.process.poll() is not None or self.args != command):
            self.stop()
        place = os.path.join(self._room, "read.json")
        try:
            os.unlink(place)
        except FileNotFoundError:
            pass
        for _attempt in (1, 2):
            if self.process is None:
                self.process = self._popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           text=True, bufsize=1,
                                           preexec_fn=_die_with_parent if sys.platform.startswith("linux") else None)
                self.args = command
                self.started += 1
            try:
                self.process.stdin.write("read " + place + "\n")
                self.process.stdin.flush()
                break
            except (BrokenPipeError, OSError, ValueError):
                self.stop()
        return _WarmRead(self, place)

    def answer(self):
        """The reader's answer line if one is ready, `failed ...` if it exited, else None."""
        import select
        process = self.process
        if process is None:
            return "failed the reader was stopped"
        ready, _, _ = select.select([process.stdout], [], [], 0)
        if ready:
            line = process.stdout.readline()
            if line:
                return line.strip()
        if process.poll() is not None:
            code = process.returncode
            self.stop()
            return "failed the reader exited (%s)" % code
        return None

    def stop(self):
        process, self.process = self.process, None
        if process is None:
            return
        try:
            if process.poll() is None:
                try:
                    process.stdin.close()
                except OSError:
                    pass
                try:
                    process.wait(self.STOP_SECONDS)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(self.STOP_SECONDS)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        finally:
            for stream in (process.stdin, process.stdout):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass

    def close(self):
        import shutil
        try:
            self.stop()
        finally:
            shutil.rmtree(self._room, ignore_errors=True)


class Publisher:
    """048: the publisher's cycle, which never waits on a full read.

    The full read (~8 s on a copy, ~20 s observed live) used to run inside
    the cycle, so no document was written for longer than the viewer's stale
    rule (`job_observation.STALE_SECONDS`). Now it runs as a background child
    (`StatusRead`) and every cycle returns at once:

    - AT MOST ONE READ AT A TIME. A cycle that needs a read (the gate refuses
      reuse) starts one only when none is running; its marks are read BEFORE
      it starts, and its document lands carrying them.
    - WHILE IT RUNS the cached document is re-rendered (`PublisherGate.render`)
      ONLY when `PublisherGate.current` holds -- every store's mark still
      equals the cached document's, no live runtime, no MANUAL Job: the
      backstop's case. A real change pending writes NOTHING, so the published
      age honestly grows until the document that includes the change lands.
    - A CHANGE DURING A READ (marks now differ from those the read began at)
      starts another read as soon as it lands.
    - NOTHING IS RE-RENDERED BEFORE THE FIRST DOCUMENT: a restarted publisher
      has no cached document, so it only starts its first read.
    - A READ THAT NEVER FINISHES is stopped after `FULL_READ_SECONDS` and
      started again, and a cached document whose content is older than two
      such periods is not re-rendered: a stuck reader shows as stale.
    - `close` stops a running read and reaps it.
    - 04B: reads go to ONE warm reader (`WarmReader`) by default. While a
      read is in flight or every document needs one (`eager`), the loop
      cycles at `PUBLISH_FLOOR_SECONDS`; a re-render is still written at
      most once per interval.
    """

    def __init__(self, root, settings, *, environ=None, gate=None, start=None,
                 interval=PUBLISH_SECONDS, floor=PUBLISH_FLOOR_SECONDS):
        self.root, self.settings, self.environ = Path(root), settings, environ
        self.gate = PublisherGate() if gate is None else gate
        self._reader = WarmReader() if start is None else None
        self._start = self._reader if start is None else start
        self.interval, self.floor = interval, floor
        self.eager = False
        self._written = None
        # 04B review: a failed read may be retried ONCE after the floor; every
        # other read starts no sooner than `interval` after the previous one.
        self._retry_failed = False
        self._was_retry = False
        self.read = None
        self._read_marks = self._read_at = None

    def _due(self):
        return (self._read_at is None or self._retry_failed
                or self.gate._monotonic() - self._read_at >= self.interval - 1e-9)

    def pause(self):
        """How long the loop sleeps before the next cycle."""
        return self.floor if self.read is not None or self.eager else self.interval

    def _rerender(self):
        """Write the cached document re-rendered now, at most once per interval."""
        from baton_v12.job_manager import job_archive
        now = self.gate._monotonic()
        if self._written is not None and now - self._written < self.interval - self.floor / 2:
            return
        job_archive.write_live(snapshot_path(self.root), self.gate.render(self.settings))
        self._written = now

    def cycle(self):
        gate = self.gate
        marks = _gate_marks(gate, self.settings)
        answer = self._cycle(gate, marks)
        # Every document needs a read (a live runtime, a MANUAL Job, a
        # pending change): cycle at the floor so the next read starts soon.
        self.eager = gate._cached is None or not gate.current(marks, self.settings)
        return answer

    def _cycle(self, gate, marks):
        if self.read is not None and not self.read.done() \
                and gate._monotonic() - self._read_at >= gate._full_read_seconds:
            # A read that never finishes must not be hidden behind re-renders.
            print("status read exceeded %.0f s; stopped and started again" % gate._full_read_seconds,
                  file=sys.stderr)
            self.read.stop()
            self.read = None
        retry = False
        if self.read is not None and self.read.done():
            finished, read_marks, self.read = self.read, self._read_marks, None
            landed = _land(self.root, finished.result(), gate, read_marks)
            if landed:
                self._written = gate._monotonic()
            if landed and marks == read_marks:
                # Nothing changed while it ran, so its document is the store
                # now: stamped at this instant rather than at the read's
                # start (its age would otherwise be the read's duration).
                # The next read waits for the next cycle.
                if self._restampable(marks):
                    self._written = None
                    self._rerender()
                return True
            # A change during the read, or a read that failed: read again --
            # a change when the next read is due, a failure once after the floor.
            retry = not landed
            if retry:
                self._retry_failed = not self._was_retry
                if self._restampable(marks):
                    self._rerender()
                return True
        if self.read is None:
            if not self._retry_failed and gate.reusable(marks, self.settings):
                self._rerender()
                return True
            if not self._due():
                # 04B review: live stores commit constantly, so "read again
                # now" would read back to back (a core). The next read starts
                # at the LATER of the previous read's start + `interval` and
                # its landing; the published age stays about one interval.
                if self._restampable(marks):
                    self._rerender()
                return True
            command = _status_command(self.settings)
            if command is None:
                return False
            self._was_retry, self._retry_failed = self._retry_failed, False
            self._read_marks, self._read_at = marks, gate._monotonic()
            self.read = self._start(command, cwd=str(DISTRIBUTION), env=child_environment(self.environ))
        if self._restampable(marks):
            self._rerender()
        return True

    def _restampable(self, marks):
        """`PublisherGate.current` (the same exclusions as a skipped read),
        and its content was read within two backstop periods."""
        gate, held = self.gate, self.gate._cached
        if held is None or gate._monotonic() - held["at"] >= 2 * gate._full_read_seconds:
            return False
        return gate.current(marks, self.settings)

    def close(self):
        try:
            if self.read is not None:
                self.read.stop()
                self.read = None
        finally:
            try:
                if self._reader is not None:
                    self._reader.close()
            finally:
                self.gate.close()


def _gate_marks(gate, settings):
    """047c: the publisher's marks -- every gated store's, and 092 M4 the mailbox's (`mail_mark`), so a mailbox-only
    change (a new intake, an entry received or confirmed) is read again like a store write, never re-rendered stale.
    The deployment configuration is read ONCE per cycle (`_configuration`) and both marks take that one document."""
    configuration = _configuration(settings.get(CONFIG_ENV))
    return gate.marks(_gated_stores(settings, configuration), mail=mail_mark(configuration))


def _configuration(config_path):
    """The deployment configuration a publisher cycle marks by, read through THE reader of an instance's
    `deployment.json` (`pool.read_configuration`); {} when there is none or it cannot be read."""
    if not config_path:
        return {}
    from tools import pool
    try:
        return pool.read_configuration(config_path)
    except pool.PoolRefusal:
        return {}


def mail_mark(configuration):
    """092 M4: the mailbox part of the instance `mail` member as the status read takes it
    (`mail_command.mailbox_state` of `job_status.instance_of`), as a number; None without an instance."""
    from tools import job_status, mail_command
    destination = job_status.instance_of(configuration)
    if destination is None:
        return None
    state = json.dumps(mail_command.mailbox_state(destination), sort_keys=True)
    return int(hashlib.sha256(state.encode("utf-8")).hexdigest()[:12], 16)


def _gated_stores(settings, configuration):
    """Every store the status read consults: Job, control, and the Authority
    and integration stores the deployment configuration (`_configuration`) names."""
    paths = [("jobs", settings["BATON_V12_JOB_STORE"]), ("control", settings["BATON_V12_CONTROL_STORE"])]
    paths += [(name.split("_")[0], configuration[name]) for name in ("authority_store", "integration_store")
              if isinstance(configuration.get(name), str)]
    return paths


def _published_mark(marks):
    """047c: the four-store mark a document was derived at, as `data_version`.

    Each store's `PRAGMA data_version` on the publisher's held connection and
    the connection generation; comparable only between documents of one
    publisher process (a restarted publisher opens new connections).
    """
    if marks is None:
        return None
    generation, found = marks
    return dict({"generation": generation}, **{name: version for name, _path, version in found})


def publish(root, *, environ=None, interval=PUBLISH_SECONDS, should_continue=None,
            sleep=time.sleep, gate=None, start=None, floor=PUBLISH_FLOOR_SECONDS):
    settings = configured(environ)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    running = [True]

    def stop_running(*_):
        running[0] = False

    if should_continue is None:
        for number in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(number, stop_running)
            except ValueError:                              # pragma: no cover
                pass
        should_continue = lambda: running[0]
    publisher = Publisher(root, settings, environ=environ, gate=gate, start=start, interval=interval, floor=floor)
    try:
        while should_continue():
            publisher.cycle()
            if not should_continue():
                break
            sleep(publisher.pause())
    finally:
        # 048: a running read is stopped and reaped before the publisher exits.
        publisher.close()
    return 0


# -- entry point --------------------------------------------------------------


def instance_settings(place, environ):
    """Everything an instance selector says, in the vocabulary this module reads.

    W183883, OWNER-INSTANCE-DESTINATION-20260916.md: the four exports and the
    global state-root default are superseded as the SELECTION interface. One
    file names the destination, and every store, log and process path is
    derived from it -- so an operator addresses a deployment by saying which one
    they mean, rather than by remembering four variables correctly.

    THE RUNTIME IS VERIFIED BEFORE ANYTHING IS DERIVED. `instance.verify`
    recomputes the whole one-folder manifest, because a distro whose native
    library or frozen schema assets had been replaced would otherwise fail
    inside a child this command had already started.
    """
    from tools import instance

    document = instance.read(place)
    instance.verify(document)
    prepared = dict(environ)
    prepared.update(instance.settings(document))
    return document, prepared


def monitor(root, *, interval, ticks, stream=sys.stdout, todo=False, environ=None, project=None, archive="visible"):
    """The read-only monitor, over the snapshot the PUBLISHER writes.

    W183883: an installed instance must be watchable without the development
    checkout. The recipe used to derive the snapshot path itself, from an
    environment variable, which is a second place for a fact `snapshot_path`
    already owns -- and it could not answer for an instance at all. This runs
    inside whichever form of the command was started, so `<destination>/distro/
    baton-v12-stack monitor --instance ...` and `python3 -m tools.stack monitor`
    watch the same document.

    IT READS AND NOTHING ELSE. Leaving the monitor does not stop scheduling;
    that is `stop`.

    W385263 (M386429): FOR AN INSTANCE IT READS THE SHARED DURABLE READER,
    like `status` and `tui`, so it needs no publisher, no snapshot file and no
    running service, and a retained export never wins over a newer durable
    fact (an owner receipt read as DONE stays DONE here too). Without an
    instance configuration it replays the snapshot file, as before.

    048/04B: an instance read takes the publisher's document whenever a
    publisher may be running (its process record, `publisher_may_run`), and
    shows it STALE honestly if it ages; it falls back to the in-process read,
    labelled, only when no publisher is running: that read costs 10-20 s and
    a core per interval.
    """
    from tools import job_viewer
    from baton_v12.job_manager import project_views, job_archive

    if environ is not None and any(environ.get(name) for name in REQUIRED):
        from tools import job_status
        return job_viewer.main(["--interval", str(interval), "--ticks", str(ticks)] + (["--todo"] if todo else []) + project_views.argv(project) + job_archive.argv(archive),
                               stream=stream, source=job_status.source(configured(environ), published=snapshot_path(root), publisher=lambda: publisher_may_run(root)))
    place = snapshot_path(root)
    if not place.exists():
        raise StackRefusal(
            "there is no snapshot at " + str(place) + " yet, so there is "
            "nothing to watch. Start this stack first, or ask it for `status` "
            "to see why it has not published one.")
    return job_viewer.main(["--status", str(place), "--interval", str(interval),
                            "--ticks", str(ticks)] + (["--todo"] if todo else []) + project_views.argv(project) + job_archive.argv(archive), stream=stream)


def tui(root, *, interval, environ=None, project=None, archive="visible", max_snapshot_bytes=None, retired=None):
    """W386308: the read-only terminal interface, over the same published snapshot.

    Like `monitor` it reads and nothing else; leaving it does not stop
    scheduling. Unlike `monitor` it does not need a snapshot to exist yet: it
    starts by saying nothing has been read and keeps looking.
    """
    from tools import job_tui, job_viewer
    limit_args = [] if max_snapshot_bytes is None else ["--max-snapshot-bytes", str(max_snapshot_bytes)]
    from baton_v12.job_manager import project_views, job_archive

    if environ is None or not any(environ.get(name) for name in REQUIRED):
        return job_tui.main(["--status", str(snapshot_path(root)), "--interval", str(interval)] + project_views.argv(project) + job_archive.argv(archive) + limit_args, **({"retired": retired} if retired else {}))
    from tools import job_status
    return job_tui.main(["--interval", str(interval)] + project_views.argv(project) + job_archive.argv(archive) + limit_args, **({"retired": retired} if retired else {}), source=job_status.source(configured(environ), published=snapshot_path(root), publisher=lambda: publisher_may_run(root), **({} if max_snapshot_bytes is None else {"max_snapshot_bytes": max_snapshot_bytes})))


def repository(document, *, stream=sys.stdout):
    """What this instance's repository IS, read and nothing else.

    W183883 review 2026-09-16T14-06-35Z. An installed deployment has a `repo/`
    of its own, and a configured `integration_target` that is the OWNER's
    selection -- a repository this Work may not create, clone or modify. What
    it can do is say, read-only, exactly what is there, so the owner's own
    preparation can be checked before a Job is ever submitted.

    NO REPOSITORY TOOL IS RUN AND NOTHING IS WRITTEN. The layout is read from
    the filesystem and `HEAD` from the file of that name. 07S: the declared
    bases include the instance's own, which its install document owns (the
    `/2` configuration carries bases only inside Job bindings), and the way a
    new project commit comes in is `instance repository update`.
    """
    from tools import bootstrap, instance as instances

    places = instances.layout(document["destination"])
    try:
        configured = json.loads(Path(document["deployment"]).read_bytes())
    except (OSError, ValueError) as failure:
        command_errors.diagnostic("refused: this instance's deployment document at "
              + document["deployment"] + " could not be read ("
              + type(failure).__name__ + "), so nothing was derived from it",
              file=stream)
        return 2

    reference = configured.get("integration_target_reference")
    # SORTED AFTER THE NONES ARE GONE: a `/1` document derives its single
    # binding and carries no `job_bindings`, so one side of this is routinely
    # absent and sorting a set holding None raises out of a reporter.
    named = {binding.get("line_declared_base")
             for binding in configured.get("job_bindings", [])
             if isinstance(binding, dict)}
    named.add(configured.get("line_declared_base"))
    unread = None
    try:
        named.add(json.loads(Path(places["install_inputs"]).read_bytes()).get("line_declared_base"))
    except (OSError, ValueError, AttributeError) as failure:
        # SAID, NOT SWALLOWED: the instance's own base is in this document, so without it the list is incomplete.
        unread = places["install_inputs"] + " could not be read (" + type(failure).__name__ + "), so the instance's own base is unknown"
    bases = sorted(one for one in named if isinstance(one, str) and one)
    workspace = _repository_place(configured.get("integration_workspace"),
                                  places)
    answers = [
        ("workspace", workspace),
        ("target", _repository_place(configured.get("integration_target"),
                                     places, owned=False)),
        ("reference", reference if reference is not None
         else "not configured -- a reconciled result is imported at exactly "
              "one explicitly configured reference"),
        ("declared bases", "; ".join(one for one in (", ".join(bases), unread) if one) or "none configured"),
    ]
    for name, said in answers:
        print("%-14s %s" % (name, said), file=stream)
    # WHAT RECONCILIATION WILL DO WITH IT, said here rather than discovered
    # when a result is ready to import. `reconciliation._prove_isolation` asks
    # the profile to resolve the workspace's own repository identity -- its
    # common directory -- and refuses a workspace that is not a repository, or
    # that is the same repository as the target or as a producer's line or
    # source. An empty directory is none of those things.
    selector = places["instance"]
    if "a repository" not in workspace:
        print("\nthis workspace is not a repository yet, so a reconciled "
              "result could not be prepared in it: isolation is proved before "
              "anything is written. An instance installed with "
              "`--repository-source <project checkout>` has one: "
              + bootstrap.fixed_form()[1], file=stream)
    print("\nnothing was run and nothing was written. To bring a new project "
          "commit into this instance and declare it: "
          + shlex.join(command_errors.installed_argv(["instance", "repository", "update", "--instance", selector]))
          + " (or add --commit <full id>)", file=stream)
    return 0


def _repository_place(named, places, *, owned=True):
    """One repository path, described from the filesystem alone."""
    if named is None:
        return ("not configured -- `instance bootstrap` derives "
                + places["repository"] + " when the input does not name one"
                if owned else "not configured")
    if type(named) is not str or not named:
        return "configured as " + repr(named) + ", which is not a path"
    said = [named]
    inside = os.path.realpath(places["destination"])
    held = os.path.realpath(named)
    within = held == inside or held.startswith(inside.rstrip("/") + "/")
    said.append("inside this instance" if within else "outside this instance")
    if not os.path.exists(named):
        said.append("ABSENT")
        return " -- ".join(said)
    if not os.path.isdir(named):
        said.append("not a directory")
        return " -- ".join(said)
    entries = sorted(os.listdir(named))
    if not entries:
        said.append("empty")
        return " -- ".join(said)
    # A WORK TREE CARRIES `.git`; A BARE REPOSITORY IS THE LAYOUT ITSELF.
    # Neither is proved by a name, so both are read from what is on disk.
    marker = os.path.join(named, ".git")
    root = marker if os.path.exists(marker) else named
    layout = all(os.path.exists(os.path.join(root, one))
                 for one in ("HEAD", "objects", "refs"))
    if not layout:
        said.append(str(len(entries)) + " entries, no repository layout")
        return " -- ".join(said)
    said.append("a repository" + (" (work tree)" if root is marker else " (bare)"))
    try:
        head = Path(root, "HEAD").read_text().strip()
    except OSError as failure:
        said.append("HEAD unreadable (" + type(failure).__name__ + ")")
        return " -- ".join(said)
    said.append("HEAD " + head)
    if head.startswith("ref: "):
        pointed = Path(root, head[5:].strip())
        if pointed.exists():
            try:
                said.append(pointed.read_text().strip()[:40])
            except OSError:                                  # pragma: no cover
                pass
        else:
            said.append("that reference has no file here (packed or unborn)")
    return " -- ".join(said)


def selection(argv):
    """(the `--instance`/`--root` words, every other word): the top-level selection of a stack verb.

    Job 078: taken from ANYWHERE before `--`, so `status --json --instance=I` (the
    installed dispatcher's printed fixes put --instance last) selects as
    `status --instance=I --json` does."""
    argv = list(argv)
    end = argv.index("--") if "--" in argv else len(argv)
    head, rest, at = [], [], 0
    while at < len(argv):
        word = argv[at]
        if at < end and word in ("--instance", "--root") and at + 1 < end:
            head += argv[at:at + 2]
            at += 2
            continue
        if at < end and word.startswith(("--instance=", "--root=")):
            head.append(word)
        else:
            rest.append(word)
        at += 1
    return head, rest


def _refused_with_exits(refusal, stream):
    """084L2: ONE `refused: ` diagnostic and, on the SAME stream (`command_errors.diagnostic`'s: stderr when installed),
    the commands the refusal carries (`command_errors.print_exits`), so redirecting stdout never separates a refusal
    from its remedies."""
    command_errors.diagnostic("refused: " + str(refusal), file=stream)
    command_errors.print_exits(refusal, sys.stderr if command_errors.active() else stream)


# 09K (owner 2026-12-23, PushCoin): the verbs that read one instance's Jobs; none ever reads a root it was not given.
READERS = ("status", "monitor", "tui")


# 09K (review r2): the verbs a NEW runtime runs on an instance it is not yet installed in: their remedy is this same
# command naming the instance, never the instance's own (older) command.
INSTALLING = ("upgrade", "upgrade-runtime")


def own_instance(verb, environ, operands=(), stream=None):
    """09K (owner 2026-12-23): a stack verb that reached its parser with neither --instance nor --root -- the dispatcher
    had no own instance to hand it (`command_line.OWN`; never resolved here). A source run of a lifecycle verb uses the
    source state root (`state_root`), and a source reader (`READERS`) the BATON_V12_STACK_ROOT the operator exported,
    which it says it reads (STREAM): None. Otherwise refused; the exit is the same command, every operand kept, run by
    the instance's OWN command (`instance.own_argv`: `verify` refuses any other executable) -- or, for `INSTALLING`,
    by this command naming the instance -- the instance a placeholder."""
    from baton_v12 import exits
    from tools import cli_renames, instance, stack_command
    if not stack_command.frozen() and (environ.get(ROOT_ENV) or verb not in READERS):
        if verb in READERS:
            print("state root: " + environ[ROOT_ENV] + " (" + ROOT_ENV + "; no --instance named)", file=stream or sys.stderr)
        return None
    # The parser's word for `admin run-store` is its former top-level spelling, which the installed spelling respells.
    words = [{"run-store": "job-store"}.get(verb, verb), *operands]
    if verb in INSTALLING:
        spoken = command_errors.selecting(cli_renames.spoken_by({"cli_spelling": cli_renames.SPELLING}, words), "<instance.json>")
        argv, fill, by = command_errors.installed_argv(spoken), "<instance.json>", "this command, naming the instance"
    else:
        argv, fill, by = instance.own_argv(instance.layout("<instance>"), words), "<instance>", "the instance's own command"
    raise exits.attach(StackRefusal(
        instance.NO_OWN.rstrip(".") + "; `" + verb + "` reads no other state root: run it with " + by + ", "
        + shlex.join(argv)), [exits.exit("run it on the instance", argv, "run " + verb + " with " + by, fill=[fill])])


def admin_main(argv, *, prog=None, verb, stream=None, environ=None):
    """`admin run-store|authority-store` (01L S6a; formerly top-level
    `job-store` / `authority-store`). `--instance`/`--root` may precede the step."""
    head, operands = selection(argv)
    prefix = prog.rsplit(" ", 1)[0] if prog else "baton-v12-stack admin"
    return main(head + [verb] + operands, stream=sys.stdout if stream is None else stream, environ=environ, prog=prefix)


def main(argv=None, *, stream=sys.stdout, environ=None, prog="stack", dispatched=True):
    parser = command_errors.ArgumentParser(
        prog=prog, description="Lifecycle for the persistent v12 stack.")
    parser.add_argument("--instance", default=None,
                        help="the instance.json a bootstrap emitted; it names "
                             "the destination and every path is derived from it "
                             "(default: this command's own instance)")
    parser.root_selects = True  # 09K: --root is this parser's alternative to --instance (`command_errors.own_instance`)
    parser.add_argument("--root", default=None,
                        help="an external state root instead of an instance; a source run "
                             "without either reads " + ROOT_ENV + " (start and stop: else the XDG state directory)")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "stop", "publish"):
        commands.add_parser(name)
    reading = commands.add_parser("status")
    reading.add_argument("--json", action="store_true", help="export the same durable Job read as JSON")
    reading.add_argument("--snapshot", action="store_true", help="explicitly read the publisher file for diagnostics/replay")
    reading.add_argument("--for-us", action="store_true",
                         help="only the Jobs with new mail for us (messages from other teams not answered yet), whatever their labels")
    showing = commands.add_parser("repository", help="show this instance's repositories and declared bases (read-only)")
    # 07S (owner ruling 2026-12-19): the one owner-run way an installed instance takes a new project commit.
    updating = showing.add_subparsers(dest="repository_step", required=False).add_parser(
        "update", help="bring the repository source's HEAD (or --commit) into this instance's repositories and "
                       "make it the declared base new Jobs start from")
    updating.add_argument("--commit", dest="revision", default=None, help="the full commit id to bring in; omitted, the source's HEAD")
    updating.add_argument("--source", default=None,
                          help="the project checkout to read from; omitted, the one recorded at bootstrap")
    upgrading = commands.add_parser(
        "upgrade-runtime",
        help="replace a STOPPED instance's runtime in place, keeping its "
             "stores, Jobs and configuration (W386447)")
    upgrading.add_argument("--worker-images", help="JSON selection of every provider worker and its replacement image")
    upgrading.add_argument("--distro", required=True,
                           help="the built one-folder runtime to install; run "
                                "this command from that runtime")
    backup = commands.add_parser("snapshot", help="consistent online backup of this instance's stores and configuration")
    backup.add_argument("--output", help="retained snapshot directory directly under ../snapshots")
    backup.add_argument("--include-data", action="store_true", help="also copy stopped, settled workspaces, mirrors and logs")
    backup.add_argument("--verify", metavar="SNAPSHOT", help="verify checksums and binding to this instance; never restore")
    release = commands.add_parser("upgrade", help="drain, stop, snapshot and upgrade forward in place")
    release.add_argument("--distro", required=True)
    release.add_argument("--worker-images", help="complete provider worker image selection JSON")
    release.add_argument("--wait-seconds", type=float, default=600)
    converting = commands.add_parser(
        "run-store",
        help="convert a STOPPED instance's Job store forward, once, from "
             "schema 17 to 18: convert, verify, cutover, show")
    steps = converting.add_subparsers(dest="step", required=True)
    conversion_help = {"convert": "Create a converted store beside the original.",
                       "verify": "Verify the retained converted store.",
                       "cutover": "Select the verified converted store.",
                       "show": "Show the conversion record."}
    step = steps.add_parser("convert", help=conversion_help["convert"])
    step.add_argument("--settled-status", required=True,
                      help="`status --json` written by the instance's current "
                           "build after `stop`")
    for name in ("verify", "cutover", "show"):
        steps.add_parser(name, help=conversion_help[name])
    authority_converting = commands.add_parser("authority-store", help="stopped Authority schema 7 to 9 conversion")
    authority_steps = authority_converting.add_subparsers(dest="step", required=True)
    authority_steps.add_parser("convert", help=conversion_help["convert"]).add_argument("--settled-status", required=True)
    for name in ("verify", "cutover", "show"):
        authority_steps.add_parser(name, help=conversion_help[name])
    watching = commands.add_parser("monitor")
    watching.add_argument("--todo", action="store_true", help="show open MANUAL Jobs")
    watching.add_argument("--snapshot", action="store_true", help="explicitly replay the publisher file instead of the durable read")
    watching.add_argument("--interval", type=float, default=5.0,
                          help="seconds between refreshes")
    watching.add_argument("--ticks", type=int, default=1000000,
                          help="bounded refreshes; Ctrl-C is the way out")
    terminal = commands.add_parser("tui")
    from tools import job_viewer
    job_viewer.snapshot_limit_argument(terminal)
    terminal.add_argument("--interval", type=float, default=5.0,
                          help="seconds between reads of the snapshot")
    from baton_v12.job_manager import project_views, job_archive
    for surface in (reading, watching, terminal):
        project_views.arguments(surface)
        job_archive.arguments(surface)
    from tools import cli_help
    # 09K (PushCoin): DISPATCHED, the installed command takes the selection after the verb (`_stack`, `selection`);
    # this module's own run (`__main__`, the source recipes) takes it before.
    cli_help.inherited_options(parser, after_verb=dispatched)
    taken = parser.parse_args(argv)
    environ = os.environ if environ is None else environ
    if not taken.instance and not taken.root:
        try:
            words = list(sys.argv[1:] if argv is None else argv)
            taken.instance = own_instance(taken.command, environ, words[words.index(taken.command) + 1:], sys.stderr)
        except StackRefusal as refusal:
            _refused_with_exits(refusal, stream)
            return 2
    if taken.command in ("snapshot", "upgrade"):
        from tools import instance_maintenance as maintenance
        from tools import instance as instances, runtime_upgrade
        from tools.fresh_attempt_ports import BindingRefusal
        import sqlite3
        if not taken.instance:
            command_errors.diagnostic("refused: " + taken.command + " requires --instance; retry with the absolute instance.json", file=stream)
            return 2
        try:
            if taken.command == "upgrade":
                import math
                if not math.isfinite(taken.wait_seconds) or taken.wait_seconds < 0:
                    raise maintenance.MaintenanceRefusal("--wait-seconds must be finite and nonnegative; retry upgrade --wait-seconds 600")
                return maintenance.upgrade(taken.instance, taken.distro, stream=stream,
                                           worker_images=taken.worker_images, wait_seconds=taken.wait_seconds)
            if taken.verify:
                maintenance.verify_snapshot(taken.instance, taken.verify)
                print("snapshot verified " + taken.verify, file=stream)
            else:
                maintenance.snapshot(taken.instance, stream=stream, output=taken.output, include_data=taken.include_data)
            return 0
        except (maintenance.MaintenanceRefusal, instances.InstanceRefusal, StackRefusal,
                runtime_upgrade.UpgradeRefusal, BindingRefusal, OSError, ValueError, sqlite3.Error) as refusal:
            if command_errors.exit_lines(refusal):
                _refused_with_exits(refusal, stream)  # 09I: the carried commands are the remedy, not a retry
                return 2
            command_errors.diagnostic("refused: " + str(refusal) + "; next: retry " + taken.command + " with the original --instance after correcting the named condition", file=stream)
            return 2
    if taken.command == "upgrade-runtime":
        # BEFORE `instance_settings`: that verifies the INSTALLED runtime is
        # the one running, which is exactly what an upgrade is not, and a
        # rerun after an interrupted upgrade must not be refused by it.
        from baton_v12.contracts import ContractRefusal
        from tools import instance as instances, runtime_upgrade, pool, installed_worker
        from tools.fresh_attempt_ports import BindingRefusal

        if not taken.instance:
            command_errors.diagnostic("refused: `instance upgrade-runtime` replaces an instance's runtime, "
                  "so it needs --instance", file=stream)
            return 2
        try:
            return runtime_upgrade.upgrade(taken.instance, taken.distro,
                                           stream=stream, worker_images=taken.worker_images)
        except (ContractRefusal, BindingRefusal, pool.PoolRefusal, installed_worker.Unreadable, OSError, ValueError, runtime_upgrade.UpgradeRefusal, instances.InstanceRefusal,
                StackRefusal) as refusal:
            # 0AD: a stale-image refusal carries its steps as exits, each printed whole on its own line.
            _refused_with_exits(refusal, stream)
            return 2
    if taken.command == "authority-store":
        from tools import authority_conversion, instance as instances
        import sqlite3
        if not taken.instance:
            command_errors.diagnostic("refused: `admin authority-store` requires --instance: " + command_errors.command_text(
                ["admin", "authority-store", "--instance", "<instance.json>", taken.step]), file=stream)
            return 2
        try:
            if taken.step == "convert":
                return authority_conversion.convert(taken.instance, taken.settled_status, stream=stream)
            return getattr(authority_conversion, taken.step)(taken.instance, stream=stream)
        except (authority_conversion.ConversionRefusal, instances.InstanceRefusal,
                StackRefusal, ValueError, OSError, sqlite3.Error) as refusal:
            _refused_with_exits(refusal, stream)
            return 2
    if taken.command == "run-store":
        # BEFORE `instance_settings`, for `upgrade-runtime`'s reason: the
        # converter is the NEW build, run before that build is installed.
        from baton_v12.contracts import ContractRefusal
        from tools import instance as instances, job_store_conversion as conversion

        if not taken.instance:
            command_errors.diagnostic("refused: `admin run-store` converts an instance's Run store, so it "
                  "needs --instance: " + command_errors.command_text(["admin", "run-store", "--instance",
                                                                       "<instance.json>", taken.step]), file=stream)
            return 2
        try:
            if taken.step == "convert":
                return conversion.convert(taken.instance, taken.settled_status,
                                          stream=stream)
            return getattr(conversion, taken.step)(taken.instance, stream=stream)
        except (conversion.ConversionRefusal, instances.InstanceRefusal,
                StackRefusal, ContractRefusal) as refusal:
            _refused_with_exits(refusal, stream)
            return 2
    try:
        if taken.instance:
            from tools import instance as instances

            document, environ = instance_settings(taken.instance, environ)
            root = Path(document["state"])
            if taken.command in ("start", "publish"):
                Path(document["logs"]).mkdir(parents=True, exist_ok=True)
        else:
            root = Path(taken.root) if taken.root else state_root(environ)
    except Exception as refusal:                             # noqa: BLE001
        from tools import instance as instances

        if not isinstance(refusal, instances.InstanceRefusal):
            raise
        command_errors.diagnostic("refused: " + str(refusal), file=stream)
        return 2
    try:
        if taken.command == "start":
            from tools import stack_command
            return start(root, environ, stream=stream,
                         selector=stack_command.typed(taken.instance) if taken.instance else None)
        if taken.command == "stop":
            return stop(root, stream=stream)
        if taken.command == "status":
            from tools import job_status
            reader = None
            if not taken.snapshot and any(environ.get(name) for name in REQUIRED):
                settings = configured(environ)
                reader = lambda: job_status.read(settings)
            return status(root, stream=stream, environ=environ, reader=reader, as_json=taken.json, project=taken.project, archive=taken.archive,
                          retired=instances.team_notice(document) if taken.instance else None, for_us=taken.for_us)
        if taken.command == "repository":
            if not taken.instance:
                command_errors.diagnostic("refused: `repository` reads an instance's own "
                      "configuration, so it needs --instance", file=stream)
                return 2
            if getattr(taken, "repository_step", None) == "update":
                from tools import repository_update
                source = taken.source and os.path.realpath(os.path.join(os.getcwd(), taken.source))
                try:
                    return repository_update.update(os.path.abspath(taken.instance), document["destination"],
                                                    revision=taken.revision, source=source, stream=stream)
                except repository_update.UpdateRefusal as refusal:
                    command_errors.diagnostic("refused: " + str(refusal), file=stream)
                    return 2
            return repository(document, stream=stream)
        if taken.command == "monitor":
            return monitor(root, interval=taken.interval, ticks=taken.ticks,
                           stream=stream, todo=taken.todo, project=taken.project, archive=taken.archive,
                           # THE INSTANCE MONITOR reads the shared durable read; a `--root` monitor and
                           # an explicit `--snapshot` replay the publisher file exactly as before.
                           environ=environ if taken.instance and not taken.snapshot else None)
        if taken.command == "tui":
            return tui(root, interval=taken.interval, environ=environ, retired=instances.team_notice(document) if taken.instance else None, **({"max_snapshot_bytes": taken.max_snapshot_bytes} if taken.max_snapshot_bytes != job_viewer.MAX_SNAPSHOT_BYTES else {}), **dict({"project": taken.project} if taken.project else {}, **({"archive": taken.archive} if taken.archive != "visible" else {})))
        return publish(root, environ=environ)
    except StackRefusal as refusal:
        command_errors.diagnostic("refused: " + str(refusal), file=stream)
        return 2


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main(dispatched=False))
