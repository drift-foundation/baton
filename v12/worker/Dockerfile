# The v12 OCI reference worker image.
#
# W6633. Every line here is a decision the acceptance names, so each carries
# the reason rather than the setting alone.
#
# THE BASE IS PINNED BY DIGEST, not by tag. `python:3.13-slim` is a name
# somebody moves; a worker built from a moved tag is a worker nobody can say
# the contents of afterwards, which makes the image digest the manager records
# a description of something else. The digest below is the one this recipe was
# built and reviewed against, and changing it is a reviewed change.
# Resolved 2026-08-24 from `docker manifest inspect -v python:3.13-slim`
# on this host: docker.io/library/python:3.13-slim at the index digest
# below. Recorded rather than described, so a reviewer can re-resolve it.
FROM python@sha256:8fef26df932191825664e4957ff488c96dfe64918327634a357a55facbc994d3

# NO BUILD TOOLCHAIN, NO PACKAGE MANAGER STATE, NO NETWORK CLIENT. The worker
# runs one Python program; anything else in the image is something a
# compromised worker can use.
#
# The two files ARE the program. Nothing from `baton_v12` is copied in: a
# worker that could import the manager is a worker one bug away from holding
# the manager's capabilities, and the absence is enforced by a case rather than
# by this comment.
COPY baton_worker.py /opt/baton/baton_worker.py
COPY fault_detail.py /opt/baton/fault_detail.py
COPY worker_inbox.py /opt/baton/worker_inbox.py
COPY scripted_agent.py /opt/baton/scripted_agent.py

# AND THE FROZEN CONTRACT, AS DATA. W19784 review [P0]: the worker read the
# manager's two `/input/` documents by picking out the members it wanted, so a
# false self-digest or an extra top-level member -- a second identity alias,
# which the ruling rejected -- reached the agent.
#
# This is a DATA file, not code, and it is not `baton_v12`. The rule above is
# that the worker must not be able to import the manager; a schema document is
# the contract both sides are held to, and shipping it is what lets the worker
# derive the closed member sets instead of carrying a hand-typed second copy
# of them. `test_frozen` proves this copy is byte-identical to the other four,
# so there is one contract with five identical copies rather than five
# contracts. The image gains no library and no import path it did not have.
COPY worker-control-1.0.schema.json /opt/baton/worker-control-1.0.schema.json

# Job 03A: THIS IMAGE NEEDS NO THIRD-PARTY PYTHON PACKAGE, so its locked set is
# empty. The base's own pip is removed (no package manager state) and the build
# fails naming any distribution still installed. The build context is
# `v12/worker`, which cannot reach the lock; `check --none` needs none.
COPY dependency_lock.py /opt/baton-image/dependency_lock.py
RUN python3 -m pip uninstall --yes --disable-pip-version-check \
       --root-user-action=ignore pip
RUN ["python3", "/opt/baton-image/dependency_lock.py", "check", "--none"]

# A FIXED NON-ROOT USER, by numeric id so it does not depend on a passwd entry
# the base image might change. 65532 is the conventional "nonroot" id and is
# the same one the adapter's `--user` restriction names -- two places agreeing
# because they were written from one decision, and a case asserts they agree.
USER 65532:65532

# No shell form, so there is no shell in the process tree and nothing to
# interpret a signal or a metacharacter on the worker's behalf. The manager
# starts every worker with `--init` (Job 063), so PID 1 is Docker's own init,
# which forwards `docker stop`'s SIGTERM to this Python process; Python as PID 1
# would ignore it and be killed only when the stop timeout ran out.
ENTRYPOINT ["python3", "/opt/baton/baton_worker.py"]

# Deterministic bytes: no `.pyc` written at run time, unbuffered streams so a
# frame is never left in a buffer when the process is stopped, and the module
# path is explicit rather than inherited from a working directory.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/baton \
    PYTHONHASHSEED=0

# EVERYTHING THE MANAGER SAYS ARRIVES IN ONE MOUNTED DOCUMENT, never in this
# image and never in the environment (W26291).
#
# `/run/baton/launch.json` is bind-mounted read-only by the adapter and carries
# `schema`, `session`, `contract` and `role`. The path is a constant of the
# contract at both ends, so there is no locator variable here either -- an
# image that could be told where to look is an image a container can be pointed
# at wrongly.
#
# There is deliberately NO `ENV BATON_WORKER_*` OF ANY KIND, and the reason is
# now stronger than it was. It used to be that an image carrying a session
# identity would be an image every container built from it shares one identity
# with, and that an image defaulting to a posture would run as `execution` when
# the manager forgot to say. Both are still true, and the superseding ruling
# adds the rest: that transport is retired with no fallback, the worker does
# not read those names at all, and consent/execution is not a runtime axis --
# so there is no posture for an image to default to.
#
# A container started without a readable launch document cannot correlate
# anything it says, so it exits non-zero WITHOUT a frame and the Worker Manager
# settles its already identified operation from the engine.
#
# There is also no `VOLUME`, no `EXPOSE` and no `HEALTHCHECK`: the worker has
# no network, its writable workspace is a mount the manager names per
# assignment, and its health is observed by the adapter through the engine
# rather than announced by the container.
