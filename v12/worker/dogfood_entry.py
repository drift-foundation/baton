"""The dogfood image's entrypoint: W6633's worker, this image's agent.

W39357. One line of composition, in a file, rather than a shell incantation in
the recipe -- so the injection is an artefact a reviewer can read and a case
can import, and so `ENTRYPOINT` stays exec-form with no shell in the process
tree.

WHAT IT DOES NOT DO is the whole point. It does not reimplement `main`, does
not wrap it, does not read the launch document, and does not touch the
framing: `baton_worker.main(agent=...)` is the documented seam and this uses
exactly that. A dogfood image that had its own serve loop would be a second
worker-entry implementation nobody reviewed.

W202663 (owner 227095): PID 1 REAPS NOW, AND ONLY PID 1 CHANGED. Job2's
producer killed a background test run and the orphans it left reparented to
PID 1 -- this file, which never called `wait` -- so ~498 zombies sat in the
composed 512-PID cgroup and every later `fork` failed, which broke the
authoritative verification capture. Job 063: the manager now starts every
container with `--init`, so PID 1 is Docker's own init, which forwards
`docker stop`'s SIGTERM here and reaps orphans itself; this file is its one
child. (Whether this supervisor is still needed is a later Job.) It is a MINIMAL SUPERVISOR --
fork the unchanged worker, forward the stop signals, reap every child the
kernel hands us, exit with the worker's own ending -- and the worker itself
runs exactly the line it always ran, one process down.

AND THE LOG ROOM IS AN EXPLICIT DELIVERY, set here for the same incident's
other half. `claude_agent._log_room` used to open the fixed `/run/baton/logs`
for ANY importer, so nested adapter code run by the provider's own shell
reached the real attempt room and declared failures into the real sidecars.
The room now travels as `BATON_ATTEMPT_LOG_ROOM`, set in the WORKER's process
by this entry -- the one process the manager launched to own that room. The
adapter composes both children's environments member by member and never
forwards this name, so nothing the provider starts, and nothing a nested test
constructs, holds a room at all.
"""

import os
import signal
import sys

import baton_worker
from baton_worker import main
from claude_agent import ClaudeAgent, ROOM_VARIABLE

# The same fixed room `attempt_log_format.TARGET` names. Spelled here rather
# than imported so this file needs nothing the accepted images did not carry;
# `claude_agent` refuses to open anything the variable does not name. The
# MOVED spelling (owner 2026-09-21T05:54:40Z): the legacy `/run/baton/logs`
# is a disposable decoy now, so old-byte nested writers cannot reach the
# authoritative room this entry hands its own adapter.
ROOM_TARGET = "/run/baton/attempt-logs"


def supervised(run=None):
    """Run the worker one process down and reap everything else.

    `run` IS THE SAME SEAM `main(agent=...)` IS: the documented injection
    point that lets a case prove the SUPERVISION -- the reaping, the status,
    the forwarding -- without a provider or a container. `None` means the
    production line below, exactly as `agent is None` means the scripted
    default in the worker itself.

    THE WINDOW IS NAMED RATHER THAN HIDDEN: a stop signal arriving between
    the handler installation below and the fork has no worker to forward to
    and is dropped. The engine's stop escalates to SIGKILL after its grace
    period, so the container still ends; what is lost in that microsecond
    window is only the graceful form.
    """
    held = {"worker": None}

    def forward(number, _frame):
        target = held["worker"]
        if target is not None:
            os.kill(target, number)

    for one in (signal.SIGTERM, signal.SIGINT):
        signal.signal(one, forward)
    worker = os.fork()
    if worker == 0:
        # THE WORKER, EXACTLY AS BEFORE. Inherited stdin/stdout carry the
        # worker-entry conversation unchanged; the inherited handlers are put
        # back so a forwarded stop means to this process what it always did.
        for one in (signal.SIGTERM, signal.SIGINT):
            signal.signal(one, signal.SIG_DFL)
        os.environ[ROOM_VARIABLE] = ROOM_TARGET
        os._exit(_production() if run is None else run())
    held["worker"] = worker
    while True:
        try:
            ended, status = os.wait()
        except InterruptedError:
            # A forwarded signal interrupted the wait; the worker it was
            # forwarded to is still ours to collect.
            continue
        except ChildProcessError:
            # No child left at all. The loop below returns on the worker's
            # own ending, so this arrives only if the worker was already
            # collected some way this module did not write; saying "worker
            # gone, ending unknown" honestly is exiting nonzero.
            return 1
        if ended != worker:
            # AN ORPHAN, REAPED. This branch is the whole correction.
            continue
        # THE WORKER HAS ENDED; collect whatever already reparented to us
        # before answering, so the ending this returns is also the moment
        # nothing of ours is left uncollected. As PID 1 the kernel would
        # clean up behind the return anyway; outside one -- which is where
        # the cases prove these semantics -- it would not.
        while True:
            try:
                if os.waitpid(-1, os.WNOHANG) == (0, 0):
                    break
            except ChildProcessError:
                break
        if os.WIFSIGNALED(status):
            # The shell convention the engine already reads: a death by
            # signal N is exit 128+N, not a success and not a bare 1.
            return 128 + os.WTERMSIG(status)
        return os.WEXITSTATUS(status)


def _production(place=None, read=None, build=None, command_root=None,
                event_root=None):
    """The production line: THE ADAPTER IS BUILT ONLY IF THE LAUNCH VALIDATES,
    AND THE WORKER STILL OWNS THE REFUSAL.

    W376586 review 2026-10-28T22-29-20Z, P1: this read
    `main(agent=ClaudeAgent())`, so Python evaluated the constructor before
    `main` was entered and long before anything read the launch -- and the
    amendment requires an unsupported, unwrapped or wrong-profile
    file-exchange launch to refuse BEFORE adapter construction.

    W376586 review 2026-10-28T23-07-14Z: MY FIRST CORRECTION THEN SWALLOWED
    THE REFUSAL. It caught `WorkerFault` and returned 2 before `main`, so a
    correlatable rejected launch lost the bounded stderr sentence `serve`
    emits, lost `_WorkerCapture`, and was misreported as uncorrelatable. The
    comment claiming `serve` would have reached the same ending was simply
    false: `serve` answers 3 with one bounded explanation for exactly those
    documents, which is W197661's whole subject -- an operator gets a sentence
    rather than a silent container.

    SO THIS DECIDES ONE THING AND REPORTS NOTHING. It reads and validates the
    delivery to answer "may an adapter be constructed?", and then calls `main`
    on EVERY path. A valid delivery gets the real adapter; a rejected one gets
    `agent=None`, and `serve` -- which re-reads the document as the
    authoritative owner -- performs its own validation, its own capture, its
    own latch, its own bounded diagnostic and its own status. Nothing here
    formats a second diagnostic and nothing here chooses an exit code.

    AND NO ADAPTER IS CONSTRUCTED ON THE REJECTED PATH, which is the property
    the first correction was for: `agent=None` reaches `serve`, and `serve`
    resolves the reference default only after the delivery has validated and
    only when it is not latched -- so every refusal returns with nothing built.

    `place`, `read`, `build` and the two exchange roots are the seams a case
    drives: they let a test prove the ORDER and the REPORTING without a
    provider, a container or the image's fixed paths. They are the same
    operands `main` already takes.
    """
    reader = baton_worker.read_launch if read is None else read
    make = ClaudeAgent if build is None else build
    where = baton_worker.LAUNCH_DOCUMENT if place is None else place
    agent = None
    try:
        baton_worker.launched(reader(where), where)
    except (baton_worker.Uncorrelated, baton_worker.WorkerFault):
        # NOT HANDLED HERE, ONLY NOTED: the adapter is not built. `main` is
        # entered regardless and the worker reports and settles this document
        # exactly as it does for every other caller.
        pass
    else:
        agent = make()
    held = {} if command_root is None else {"command_root": command_root}
    if event_root is not None:
        held["event_root"] = event_root
    return main(agent=agent, place=where, **held)


if __name__ == "__main__":
    sys.exit(supervised())
